"""只写「抖音」、没写「字节跳动」的文章挂到字节跳动下面；以前进库的先不为它花钱读。"""

import json
from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from researchlib import views as views_mod
from researchlib.ingest.model import ParsedDoc
from researchlib.ingest.store import store_documents
from researchlib.llm_cost import load_db_rows
from researchlib.mentions import rebuild_article
from researchlib.sources import load_sources
from researchlib.web.app import create_app

SHANGHAI = ZoneInfo("Asia/Shanghai")
BEFORE = datetime(2026, 12, 20, 9, 0, tzinfo=SHANGHAI)
AFTER = datetime(2027, 1, 5, 9, 0, tzinfo=SHANGHAI)
BODY = "抖音的商家越来越多。\n\n抖音的退货率也高。\n\n抖音靠流量赚钱，货是别人的。\n"


def _store(conn, settings, external_id, title, body, came):
    """存一篇方伟公众号的文章，算它在 came 那一天进的库。"""
    source = next(one for one in load_sources(settings.sources_path) if one.id == "fangwei-mp")
    doc = ParsedDoc(external_id=external_id, title=title, published_at=came, body_md=body, raw_meta={}, image_refs=[])
    store_documents(
        conn, source=source, docs=[doc], data_dir=settings.data_dir, archive_files=1, images_in_archive=0, errors=[],
    )
    row = conn.execute(
        "UPDATE articles SET created_at = %s WHERE external_id = %s RETURNING id", (came, external_id)
    ).fetchone()
    conn.commit()
    return int(row["id"])


def _company(conn, name):
    return int(conn.execute("SELECT id FROM companies WHERE name_zh = %s", (name,)).fetchone()["id"])


def _tag(conn, article_id, company_id):
    return conn.execute(
        "SELECT depth, hit_count, by_product FROM article_mentions WHERE article_id = %s AND company_id = %s",
        (article_id, company_id),
    ).fetchone()


def test_an_article_on_douyin_hangs_under_its_company_and_waits(conn, settings):
    company = _company(conn, "字节跳动")
    old = _store(conn, settings, "product-old", "抖音电商还能长几年", BODY, BEFORE)
    assert dict(_tag(conn, old, company)) == {"depth": "title", "hit_count": 4, "by_product": True}
    # 重算一遍还是这样；读问题时「抖音」不等于字节跳动，那是另一处的事。
    rebuild_article(conn, old)
    conn.commit()
    assert _tag(conn, old, company)["by_product"] is True

    # 公司页的文章列表里有它，摘出来的一句写着抖音。
    with TestClient(create_app(settings)) as client:
        page = client.get(f"/companies/{company}?tab=articles").text
    assert "抖音电商还能长几年" in page and "<mark>抖音</mark>" in page

    # 以前进库的：夜里不挑、不算进等着读的、估费用也不算；新进库的照常。
    def waiting(article_ids):
        rows = views_mod.pending_articles(conn, [company], ["fangwei-mp"], 20, article_ids=article_ids)
        return {row["id"] for row in rows}

    before = views_mod.count_pending(conn, company, ["fangwei-mp"])
    assert waiting([old]) == set()
    new = _store(conn, settings, "product-new", "抖音电商明年怎么走", BODY, AFTER)
    assert waiting([old, new]) == {new}
    assert views_mod.count_pending(conn, company, ["fangwei-mp"]) == before + 1
    assert [load_db_rows(conn, article_ids=[article_id])[0]["deep_n"] for article_id in (old, new)] == [0, 1]


def test_an_old_article_read_for_another_company_is_read_for_this_one_too(conn, settings, monkeypatch):
    """为美团要读的一篇，标题里写着抖音：一起问，提示里写明抖音是谁的。没写出来的不为它再问一遍。"""
    company, other = _company(conn, "字节跳动"), _company(conn, "美团")
    title = "抖音外卖和美团"
    said = "美团的骑手最多。\n\n美团的商家最多。\n\n抖音有流量。\n\n抖音没有骑手。\n\n"
    body = said + "这条街上开了二十家店。\n\n" * 90
    article_id = _store(conn, settings, "product-both", title, body, BEFORE)
    assert _tag(conn, article_id, company)["by_product"] is True
    assert {row["id"] for row in views_mod.pending_articles(
        conn, [company, other], ["fangwei-mp"], 20, article_ids=[article_id])} == {article_id}
    companies = views_mod.pending_companies(conn, article_id)
    assert {row["id"] for row in companies} == {company, other}

    asked = []
    view = {"about": True, "judgment": "作者认为美团的骑手最多", "stance": "positive", "quote": "美团的骑手最多"}

    def chat(_settings, messages, **_kwargs):
        asked.append(messages[-1]["content"])
        return json.dumps({"美团": view}, ensure_ascii=False), "grok-test"

    monkeypatch.setattr(views_mod, "chat", chat)
    row = conn.execute(views_mod._ARTICLE_SQL, (article_id,)).fetchone()
    assert views_mod.extract_article(conn, settings, row, "方伟", companies) == 1
    [text] = asked
    assert "（抖音是字节跳动的。作者说它们的生意怎么样，就是在说这家公司。）" in text

    # 新进库的，标题写着、正文又说到的，没写出来就当场再问一遍。
    conn.execute("UPDATE articles SET created_at = %s WHERE id = %s", (AFTER, article_id))
    conn.commit()
    asked.clear()
    assert views_mod.extract_article(conn, settings, row, "方伟", companies) == 1
    assert len(asked) == 2 and "指定的公司：字节跳动" in asked[1]
