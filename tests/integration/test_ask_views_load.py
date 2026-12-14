"""问库的「已整理的判断」从库里读：只读这次范围里看得见的判断，原句核对过的块号才认。"""

import json
import os
from datetime import date

from researchlib import ask_views
from researchlib import views as views_mod
from researchlib.seed import load_sample
from researchlib.sources import enabled_sources, load_sources
from researchlib.web.queries import Scope


def _setup(conn, settings, monkeypatch):
    os.environ["ALLOW_SAMPLE_SEED"] = "1"
    load_sample(conn, settings)
    company = conn.execute("SELECT id, name_zh FROM companies WHERE name_zh = '腾讯'").fetchone()
    article = conn.execute(
        "SELECT id, title, body_text, content_hash, published_at, source_id FROM articles WHERE external_id = %s",
        ("sample:tencent-ads",),
    ).fetchone()
    reply = json.dumps(
        {
            "腾讯": {
                "about": True,
                "judgment": "腾讯的广告还有提价空间，视频号是新的库存。",
                "mechanism": "视频号把内容和交易接起来。",
                "stance": "正面",
                "risks": [],
                "falsifiers": ["广告加载率见顶"],
                "metrics": ["视频号广告收入"],
                "quote": "腾讯视频号和腾讯金融科技各写一层",
            }
        },
        ensure_ascii=False,
    )
    monkeypatch.setattr(views_mod, "chat", lambda _s, _m, **_k: (reply, "grok-test"))
    assert views_mod.extract_article(conn, settings, article, "方伟", [company]) == 1
    sources = enabled_sources(load_sources(settings.sources_path))
    return company, article, sources


def test_load_companies_reads_recent_views_in_scope(conn, settings, monkeypatch):
    company, article, sources = _setup(conn, settings, monkeypatch)
    by_id = {source.id: source for source in sources}
    scope = Scope(source_ids=[source.id for source in sources])
    found = ask_views.load_companies(conn, [company["id"]], scope, by_id, settings)
    assert [item["name"] for item in found] == ["腾讯"]
    view = found[0]["views"][0]
    assert view["article_id"] == article["id"] and view["author"] == "方伟"
    assert view["stance_label"] == "看好" and view["falsifiers"] == ["广告加载率见顶"]
    # 原句核对过，块号可以用来对上资料。
    saved = conn.execute(
        "SELECT chunk_ord FROM company_views WHERE article_id = %s AND company_id = %s",
        (article["id"], company["id"]),
    ).fetchone()
    assert view["chunk"] == saved["chunk_ord"] is not None
    passages = [{"n": 4, "article_id": article["id"], "ord": saved["chunk_ord"], "lang": ""}]
    text, info = ask_views.build_block(found, passages)
    assert "见资料 [4]" in text and info["exact"] == 1

    # 范围外的不读：日期在这篇之后、来源里没有这篇的来源。
    later = Scope(source_ids=scope.source_ids, date_from=date(2030, 1, 1))
    assert ask_views.load_companies(conn, [company["id"]], later, by_id, settings)[0]["views"] == []
    others = [source.id for source in sources if source.id != article["source_id"]]
    narrowed = Scope(source_ids=others)
    assert ask_views.load_companies(conn, [company["id"]], narrowed, by_id, settings)[0]["views"] == []
