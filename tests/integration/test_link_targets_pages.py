"""会员源里的跳转链接问过以后：原文页、译文页和接口都换成它去的地方，库里有的在站内打开。"""

import json
from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from researchlib import link_targets
from researchlib.ingest.model import ParsedDoc
from researchlib.ingest.store import store_documents
from researchlib.sources import load_sources
from researchlib.web.app import create_app

LEADS = {"post": "https://stratechery.com/2015/a-framework/", "report": "https://example.com/report",
         "gone": "", "busy": None, "old": "https://stratechery.com/2014/not-archived/"}
LINKS = {name: f"https://stratechery.passport.online/c/AW{name}.sig" for name in LEADS}


def _store(conn, settings):
    def doc(external_id, title, body, day):
        return ParsedDoc(external_id=external_id, title=title, body_md=body, image_refs=[],
                         raw_meta={"language": "en", "parent": external_id.rsplit("/", 1)[0]},
                         published_at=datetime(2016, 6, day, 8, 0, tzinfo=ZoneInfo("Asia/Shanghai")))

    source = {one.id: one for one in load_sources(settings.sources_path)}["stratechery"]
    later = "Builds on [the framework]({post}), [a report]({report}), [a dead page]({gone}) and [a busy one]({busy})."
    docs = [doc("2015/a-framework", "A Framework", "The framework itself is described here at some length.", 1),
            doc("2016/an-older-one", "An Older One", "Only [a missing post]({old}) here.".format(**LINKS), 2),
            doc("2016/a-follow-up", "A Follow-Up", later.format(**LINKS), 3)]
    store_documents(conn, source=source, docs=docs, data_dir=settings.data_dir, archive_files=3, images_in_archive=0,
                    errors=[])
    ids = {row["external_id"]: row["id"] for row in conn.execute("SELECT id, external_id FROM articles").fetchall()}
    conn.execute(
        "INSERT INTO article_translations (article_id, content_hash, body_html, body_text, complete, provenance)"
        " SELECT id, content_hash, %s, '', true, %s FROM articles WHERE id = %s",
        (f'<p>接着讲<a href="{LINKS["post"]}">那个框架</a>。</p>', json.dumps({}), ids["2016/a-follow-up"]))
    conn.commit()
    return ids


def test_links_are_asked_once_and_the_pages_use_the_answers(conn, settings):
    ids = _store(conn, settings)
    names, asked = {link: name for name, link in LINKS.items()}, []

    def answer(link):
        asked.append(names[link])
        return LEADS[names[link]]

    report = link_targets.refresh(conn, 300, 0, ask=answer)
    assert asked == ["post", "report", "gone", "busy", "old"]  # 新文章里的先问
    assert (report.found, report.empty, report.silent, report.left) == (3, 1, 1, 0)
    stored = conn.execute("SELECT link, target FROM link_targets").fetchall()
    assert len(stored) == 4 and not any("passport.online" in row["link"] for row in stored)
    # 没答上来的下次再问，问过的不再问。
    asked.clear()
    assert link_targets.refresh(conn, 300, 0, ask=answer).silent == 1 and asked == ["busy"]

    article, framework = ids["2016/a-follow-up"], ids["2015/a-framework"]
    with TestClient(create_app(settings)) as client:
        page, zh = (client.get(f"/articles/{article}{tail}").text for tail in ("/original", "/zh"))
        md = client.get(f"/api/v1/articles/{article}.md").text
        older = client.get(f"/articles/{ids['2016/an-older-one']}").text
    for shown in (page, zh):
        assert f'href="/articles/{framework}"' in shown and LINKS["post"] not in shown
    assert 'href="https://example.com/report"' in page and LINKS["report"] not in page
    assert LINKS["gone"] in page and LINKS["busy"] in page
    assert f"[the framework]({settings.public_base_url}/articles/{framework})" in md
    assert "[a report](https://example.com/report)" in md
    assert 'href="https://stratechery.com/2014/not-archived/"' in older and LINKS["old"] not in older


def test_it_stops_when_the_site_does_not_answer(conn, settings):
    _store(conn, settings)
    conn.execute("UPDATE articles SET body_md = %s WHERE external_id = '2016/a-follow-up'",
                 (" ".join(f"[{n}](https://stratechery.passport.online/c/AW{n}.sig)" for n in range(20)),))
    conn.commit()
    asked = []
    report = link_targets.refresh(conn, 300, 0, ask=lambda link: asked.append(link))
    assert len(asked) == 5 and report.silent == 5 and report.left == 16
    assert conn.execute("SELECT count(*) AS n FROM link_targets").fetchone()["n"] == 0
    assert link_targets.refresh(conn, 3, 0, ask=lambda link: "https://example.com/").found == 3
