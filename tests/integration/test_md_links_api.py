"""指向库里别篇的链接：文章页连到站内那一篇，.md 接口给站内完整地址。相对 .md 的、写着完整网址的都算。"""

import json
from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from researchlib.ingest.model import ParsedDoc
from researchlib.ingest.store import store_documents
from researchlib.sources import load_sources
from researchlib.web.app import create_app

SHANGHAI = ZoneInfo("Asia/Shanghai")


def _doc(external_id: str, title: str, body: str, day: int) -> ParsedDoc:
    return ParsedDoc(
        external_id=external_id,
        title=title,
        published_at=datetime(2016, 6, day, 8, 0, tzinfo=SHANGHAI),
        body_md=body,
        raw_meta={"language": "en", "parent": external_id.rsplit("/", 1)[0]},
        image_refs=[],
    )


def test_cross_links_reach_the_archived_post(conn, settings):
    sources = {source.id: source for source in load_sources(settings.sources_path)}
    store_documents(
        conn,
        source=sources["stratechery"],
        docs=[
            _doc("2015/a-framework", "A Framework", "The framework itself is described here at some length.", 1),
            _doc(
                "2016/a-follow-up",
                "A Follow-Up",
                "This builds on [the framework](../2015/a-framework.md) and on [a missing post](../2014/gone.md).",
                2,
            ),
        ],
        data_dir=settings.data_dir,
        archive_files=2,
        images_in_archive=0,
        errors=[],
    )
    conn.commit()
    ids = {row["external_id"]: row["id"] for row in conn.execute("SELECT id, external_id FROM articles").fetchall()}
    target, follow_up = ids["2015/a-framework"], ids["2016/a-follow-up"]
    with TestClient(create_app(settings)) as client:
        page = client.get(f"/articles/{follow_up}").text
        md = client.get(f"/api/v1/articles/{follow_up}.md").text
    assert f'href="/articles/{target}"' in page
    assert page.count("未收录") == 1
    assert f"[the framework]({settings.public_base_url}/articles/{target})" in md
    assert "a missing post" in md and "../2014/gone.md" not in md


def test_full_addresses_reach_the_article_in_the_library(conn, settings):
    """Stratechery 写着官网完整网址的、晚点写着微信地址的：库里有那一篇，原文页、译文页和接口都连到站内。"""
    sources = {source.id: source for source in load_sources(settings.sources_path)}
    english = "This builds on [the framework](https://stratechery.com/2015/a-framework/) and [a missing post](https://stratechery.com/2014/gone/)."

    def store(source, docs):
        store_documents(conn, source=sources[source], docs=docs, data_dir=settings.data_dir, archive_files=len(docs),
                        images_in_archive=0, errors=[])

    store("stratechery", [
        _doc("2015/a-framework", "A Framework", "The framework itself is described here at some length.", 1),
        _doc("2016/a-follow-up", "A Follow-Up", english, 2),
    ])
    first, second, gone = "a1" * 16, "b2" * 16, "c3" * 16
    wechat = "https://mp.weixin.qq.com/s?__biz=MzU=&mid=22&idx=1&sn={}&chksm=fd97"

    def report(sn, title, body, day):
        head = f"# {title}\n\n- 作者：某报\n- sn：`{sn}`\n- 原链接：{wechat.format(sn)}\n\n"
        return ParsedDoc(external_id=f"articles/{sn}.md", title=title, body_md=head + body, raw_meta={}, image_refs=[],
                         published_at=datetime(2026, 6, day, 8, 0, tzinfo=SHANGHAI))

    store("latepost", [
        report(first, "头一篇", "仓库里的拣货员一天走两万步。", 1),
        report(second, "后一篇", f"上次写过[拣货员]({wechat.format(first)})，也写过[骑手]({wechat.format(gone)})。", 2),
    ])
    ids = {row["external_id"]: row["id"] for row in conn.execute("SELECT id, external_id FROM articles").fetchall()}
    target, follow_up = ids["2015/a-framework"], ids["2016/a-follow-up"]
    chinese = '<p>这篇接着讲<a href="https://stratechery.com/2015/a-framework/">那个框架</a>。</p>'
    conn.execute(
        "INSERT INTO article_translations (article_id, content_hash, body_html, body_text, complete, provenance)"
        " SELECT id, content_hash, %s, '', true, %s FROM articles WHERE id = %s",
        (chinese, json.dumps({}), follow_up))
    conn.commit()
    earlier, later = ids[f"articles/{first}.md"], ids[f"articles/{second}.md"]
    with TestClient(create_app(settings)) as client:
        page, zh = (client.get(f"/articles/{follow_up}{tail}").text for tail in ("/original", "/zh"))
        md = client.get(f"/api/v1/articles/{follow_up}.md").text
        report_page = client.get(f"/articles/{later}").text
        report_md = client.get(f"/api/v1/articles/{later}.md").text
    for shown in (page, zh):
        assert f'href="/articles/{target}"' in shown and "2015/a-framework/" not in shown
    assert "https://stratechery.com/2014/gone/" in page and "未收录" not in page
    assert f"[the framework]({settings.public_base_url}/articles/{target})" in md
    assert "[a missing post](https://stratechery.com/2014/gone/)" in md
    assert f'href="/articles/{earlier}"' in report_page and gone in report_page
    assert f"[拣货员]({settings.public_base_url}/articles/{earlier})" in report_md and gone in report_md
