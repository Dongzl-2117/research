"""英文文章的金额，摘要和判断里换算差了十倍的，存进去以前照原文改对。文章是编的。"""

import json
from datetime import datetime
from zoneinfo import ZoneInfo

from researchlib import digest as digest_mod
from researchlib import views as views_mod
from researchlib.ingest.model import ParsedDoc
from researchlib.ingest.store import store_documents
from researchlib.sources import load_sources

BODY = """Tencent sells games, and the region is the whole story this quarter.

Revenue from games reached $25.5 billion, up from $18 billion. Tencent will raise prices again next year,
because the players who stayed are the ones who pay, and nobody else has the same catalogue.

""" + "A studio takes years to build, and the good ones only want to work with whoever already has the players. " * 80
QUOTE = "the players who stayed are the ones who pay"


def test_a_tenfold_slip_never_reaches_the_page(conn, settings, monkeypatch):
    sources = {source.id: source for source in load_sources(settings.sources_path)}
    doc = ParsedDoc(external_id="amounts-1", title="Tencent’s Region", body_md=BODY, raw_meta={}, image_refs=[],
                    published_at=datetime(2026, 5, 3, 9, 0, tzinfo=ZoneInfo("Asia/Shanghai")))
    store_documents(conn, source=sources["stratechery"], docs=[doc], data_dir=settings.data_dir, archive_files=1,
                    images_in_archive=0, errors=[])
    article = conn.execute(
        "SELECT id, title, body_text, content_hash, published_at, source_id FROM articles"
        " WHERE external_id = 'amounts-1'"
    ).fetchone()
    company = conn.execute("SELECT id FROM companies WHERE name_zh = '腾讯'").fetchone()["id"]

    said = {"summary": "腾讯游戏收入 25.5 亿美元。", "points": ["收入从 180 亿美元涨到 25.5 亿美元"], "tags": []}
    monkeypatch.setattr(digest_mod, "chat", lambda *_a, **_k: (json.dumps(said, ensure_ascii=False), "grok-test"))
    digest_mod.digest_article(conn, settings, article, "Ben Thompson")
    row = conn.execute(
        "SELECT summary, points FROM article_digests WHERE article_id = %s", (article["id"],)
    ).fetchone()
    assert (row["summary"], row["points"]) == ("腾讯游戏收入 255 亿美元。", ["收入从 180 亿美元涨到 255 亿美元"])

    reply = {"judgment": "腾讯明年还能涨价", "mechanism": "收入 25.5 亿美元，留下的都是肯付钱的", "stance": "正面",
             "risks": ["25.5 亿美元的盘子难再翻倍"], "falsifiers": [], "metrics": ["季度收入 25.5 亿美元"],
             "quote": QUOTE,
             "angles": [{"judgment": "游戏收入到了 25.5 亿美元", "stance": "neutral",
                         "quote": "Revenue from games reached $25.5 billion"}]}
    answer = json.dumps({"腾讯": reply}, ensure_ascii=False)
    monkeypatch.setattr(views_mod, "chat", lambda *_a, **_k: (answer, "grok-test"))
    views_mod.extract_article(conn, settings, article, "Ben Thompson", [{"id": company, "name_zh": "腾讯"}])
    row = conn.execute("SELECT * FROM company_views WHERE article_id = %s", (article["id"],)).fetchone()
    assert row["judgment"] == "腾讯明年还能涨价" and row["mechanism"] == "收入 255 亿美元，留下的都是肯付钱的"
    assert (row["risks"], row["metrics"]) == (["255 亿美元的盘子难再翻倍"], ["季度收入 255 亿美元"])
    assert [(angle["judgment"], angle["quote"]) for angle in row["angles"]] == [
        ("游戏收入到了 255 亿美元", "Revenue from games reached $25.5 billion")]
    assert row["quote"] == QUOTE
