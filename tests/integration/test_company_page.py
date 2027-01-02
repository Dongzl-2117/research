"""新版公司页：写好的一份存进来、页面排出来、出处跟着文章走。真实数据库，内容是编的。"""

import json
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from researchlib import embeddings
from researchlib.company_page import cli, edit, store
from researchlib.ingest.model import ParsedDoc
from researchlib.ingest.store import store_documents
from researchlib.sources import load_sources
from researchlib.web.app import create_app

AT = datetime(2026, 3, 1, 9, tzinfo=ZoneInfo("Asia/Hong_Kong"))


@pytest.fixture
def article(conn, settings):
    source = next(item for item in load_sources(settings.sources_path) if item.id == "fangwei-mp")
    doc = ParsedDoc(external_id="p1", title="盲盒的账", published_at=AT, raw_meta={}, image_refs=[],
                    body_md="泡泡玛特的收入从门店和网上来，靠会员复购赚钱，毛利率六成多。" * 3)
    report = store_documents(conn, source=source, docs=[doc], data_dir=settings.data_dir, archive_files=1,
                             images_in_archive=0, errors=[])
    assert not report.errors, report.errors
    conn.commit()
    return conn.execute("SELECT id FROM articles WHERE title = '盲盒的账'").fetchone()["id"]


def _company(conn) -> int:
    return conn.execute("SELECT id FROM companies WHERE name_zh = '泡泡玛特'").fetchone()["id"]


def _page(company_id, article_id, **more):
    link = f"/articles/{article_id}?chunk=0"
    return {
        "company_id": company_id,
        "lead": [f"收入来自[门店和网上]({link})。"],
        "sections": [
            {"kind": "blocks", "title": "公司分析", "items": [{
                "key": "biz", "title": "商业模式",
                "parts": [{"head": "复购", "paras": [f"靠会员<复购>赚钱[]({link})，毛利率六成多[]({link})。"]}],
                "filings": [{"title": "门店", "article_id": article_id, "chunk": 0, "name": "2025 年年报",
                             "text": "门店继续增加。", "note": "和作者的说法一致。"}],
                "quotes": [{"title": "盲盒的账", "author": "方伟", "date": "2026-03-01", "url": link,
                            "why": "说明复购", "paras": ["作者原话一段。"]}]}]},
            {"kind": "voices", "title": "作者观点", "items": [{"author": "方伟", "paras": ["他看好复购。"]}]},
            {"kind": "picks", "title": "精选文章", "items": [{"title": "商业模式", "articles": [
                {"article_id": article_id, "title": "盲盒的账", "author": "方伟", "month": "2026-03",
                 "note": "讲利润。"}]}]},
            {"kind": "years", "title": "历年业绩", "unit": "亿元", "columns": ["2024", "2025"],
             "rows": [{"name": "营业收入", "values": ["130", "200"], "kind": "hd"}],
             "notes": [{"head": "2025 年", "paras": ["门店增加。"]}]},
        ],
        **more,
    }


def _run(settings, tmp_path, page, *more):
    path = tmp_path / "page.json"
    path.write_text(json.dumps(page, ensure_ascii=False), encoding="utf-8")
    return cli.main(["--import", str(path), *more], settings)


def test_draft_stays_hidden_until_promoted(conn, settings, article, tmp_path):
    company_id = _company(conn)
    client = TestClient(create_app(settings))
    assert _run(settings, tmp_path, _page(company_id, article)) == 0
    conn.rollback()
    row = store.latest(conn, company_id, status=None)
    assert row["status"] == "draft" and store.latest(conn, company_id) is None
    conn.rollback()

    assert cli.main(["--promote", str(row["id"])], settings) == 0
    html = client.get(f"/companies/{company_id}?tab=overview").text
    assert f'data-page="{row["id"]}"' in html
    for words in ("公司分析", "作者观点", "精选文章", "历年业绩", "财报原文", "作者原文", "作者原话一段。", "130"):
        assert words in html
    # 同一段的两处出处是同一个号；正文里的尖括号照字显示。
    block = html.split('<div class="topic-b">')[1].split('class="fqs"')[0]
    assert block.count(">1</a></sup>") == 2 and "&lt;复购&gt;" in block
    assert 'title="盲盒的账"' in block

    assert cli.main(["--withdraw", str(row["id"])], settings) == 0
    assert "data-page=" not in client.get(f"/companies/{company_id}?tab=overview").text


def test_missing_blocks_leave_no_trace(conn, settings, article, tmp_path):
    company_id = _company(conn)
    page = _page(company_id, article)
    page["sections"] = page["sections"][:1]
    block = page["sections"][0]["items"][0]
    del block["filings"], block["quotes"]
    assert _run(settings, tmp_path, page, "--publish") == 0
    html = TestClient(create_app(settings)).get(f"/companies/{company_id}?tab=overview").text
    assert "商业模式" in html
    for words in ("作者观点", "精选文章", "历年业绩", "财报原文", "作者原文"):
        assert words not in html


def test_lost_citation_is_refused(conn, settings, article, tmp_path, capsys):
    company_id = _company(conn)
    page = _page(company_id, article, lead=[f"找不到[](/articles/{article}?chunk=77)。"])
    assert _run(settings, tmp_path, page, "--publish") == 1
    assert "找不到" in capsys.readouterr().err
    assert store.latest(conn, company_id, status=None) is None


def test_citation_follows_the_passage(conn, settings, article, tmp_path):
    company_id = _company(conn)
    assert _run(settings, tmp_path, _page(company_id, article), "--publish") == 0
    conn.execute("UPDATE article_chunks SET ord = 5 WHERE article_id = %s AND ord = 0", (article,))
    conn.commit()
    places = store.current(conn, store.latest(conn, company_id))
    assert places[f"/articles/{article}?chunk=0"]["url"].startswith(f"/articles/{article}?chunk=5")


def test_material_reads_the_library(conn, settings, article):
    """找资料的几条 SQL 在真库上跑得通；没收财报的公司没有财报的话，也没有几年的数。"""
    from researchlib.company_page import material
    from researchlib.sources import enabled_sources

    company = conn.execute("SELECT * FROM companies WHERE name_zh = '泡泡玛特'").fetchone()
    found = material.gather(conn, company, enabled_sources(load_sources(settings.sources_path)), today=AT.date(),
                            zone="Asia/Hong_Kong")
    assert found.report.items[0]["article_id"] == article
    assert (found.filed, found.table, found.said) == ([], "", [])
    item = {**found.report.items[0], "ord": 0}
    conn.execute("UPDATE article_chunks SET body = repeat('会员复购', 100) WHERE article_id = %s", (article,))
    assert material.originals(conn, [item])["A1"]["paras"][0][0] == 0


def test_promoting_drops_notes_about_the_page(conn, settings, article, tmp_path):
    company_id = _company(conn)
    assert _run(settings, tmp_path, _page(company_id, article)) == 0
    conn.rollback()
    row = store.latest(conn, company_id, status=None)
    body = row["body"]
    block = next(item for section in body["sections"] for item in section.get("items", []) if item.get("filings"))
    block["filings"][0]["note"] = "分析页把它归入固定成本。"
    page_id = store.save(conn, company_id, 1, status="draft", model="假模型", body=body, cited=row["cited"])
    assert cli.main(["--promote", str(page_id)], settings) == 0
    conn.rollback()
    kept = store.get(conn, page_id)["body"]
    assert [one["note"] for section in kept["sections"] for item in section.get("items", [])
            for one in item.get("filings", [])][0] == ""


def test_a_page_is_checked_against_the_rest_of_the_library(conn, settings, article, tmp_path, monkeypatch):
    """库里别处讲同一件事的一段找得到，改好的存成新的一份，出处多了那一段；核过的不再核。"""
    source = next(item for item in load_sources(settings.sources_path) if item.id == "fangwei-mp")
    docs = [ParsedDoc(external_id="p2", title="毛利率到了七成", published_at=AT.replace(month=9), raw_meta={},
                      image_refs=[], body_md="泡泡玛特 2026 年上半年的毛利率升到七成，靠的是海外门店。" * 3),
            ParsedDoc(external_id="p3", title="开店", published_at=AT, raw_meta={}, image_refs=[],
                      body_md="泡泡玛特的机器人商店搬进了机场，补货的人一周来两次。" * 3)]
    store_documents(conn, source=source, docs=docs, data_dir=settings.data_dir, archive_files=1, images_in_archive=0,
                    errors=[])
    conn.commit()
    # 讲毛利率的挨在一起，别的离得远。
    embeddings.use_embedder(
        lambda texts: [[1.0, 0.1] + [0.0] * 1022 if "毛利率" in one else [0.0, 1.0] + [0.0] * 1022 for one in texts],
        model="synthetic")
    try:
        assert embeddings.ensure_schema(conn)
        conn.commit()
        embeddings.backfill(conn)
        conn.commit()
        company_id = _company(conn)
        assert _run(settings, tmp_path, _page(company_id, article), "--publish") == 0
        first = store.latest(conn, company_id)
        conn.rollback()
        asked = []

        def chat(_settings, messages, **_kwargs):
            said = messages[1]["content"]
            asked.append(said)
            if "S1\n" in said:
                return json.dumps({"all": [{"s": 1, "ok": True, "new": ""}]}), "假模型"
            line = next(one for one in said.split("\n") if "毛利率六成多[" in one and one.startswith("S"))
            number = int(said[:said.index("毛利率到了七成")].rsplit("[", 1)[1].split("]")[0])
            return json.dumps({"all": [{"s": int(line[1]), "bad": {
                "kind": "情形变了", "by": [number], "quote": "2026 年上半年的毛利率升到七成", "why": "又升了",
                "calc": "", "new": f"靠会员<复购>赚钱[1]，毛利率 2026 年上半年升到七成[{number}]。"}}]}), "假模型"

        monkeypatch.setattr("researchlib.company_page.write.chat", chat)
        monkeypatch.setattr(cli, "ensure_llm", lambda _: None)
        monkeypatch.setattr(cli, "_short_of_money", lambda: "")
        # 没读过的不许直接换上页面；存成草稿的，再跑一遍也不重新花钱
        with pytest.raises(SystemExit):
            cli.main(["--check", "--publish"], settings)
        for _ in range(2):
            assert cli.main(["--check"], settings) == 0
            conn.rollback()
            assert store.latest(conn, company_id)["id"] == first["id"] and len(asked) == 2
        draft = store.latest(conn, company_id, status="draft")
        conn.rollback()
        assert cli.main(["--promote", str(draft["id"])], settings) == 0
        row = store.latest(conn, company_id)
        assert row["id"] != first["id"] and row["stats"]["checked"]["from"] == first["id"]
        para = row["body"]["sections"][0]["items"][0]["parts"][0]["paras"][0]
        assert "毛利率 2026 年上半年升到七成[](/articles/" in para
        assert [one["title"] for one in row["cited"]] == ["盲盒的账", "毛利率到了七成"]
        assert len(asked) == 2
        conn.rollback()
        assert cli.main(["--check"], settings) == 0
        assert len(asked) == 2
    finally:
        embeddings.use_embedder(None)


def test_edit_changes_one_sentence_and_keeps_the_old_page(conn, settings, article, tmp_path, capsys):
    company_id = _company(conn)
    assert _run(settings, tmp_path, _page(company_id, article), "--publish") == 0
    first = store.latest(conn, company_id)
    # 文章重切过：改法里写现在的块号，旧的出处照样认得
    conn.execute("UPDATE article_chunks SET ord = 5 WHERE article_id = %s AND ord = 0", (article,))
    conn.commit()
    fixes = {str(company_id): [
        [f"，毛利率六成多[{article}#5]。", f"，毛利率 2025 年是 66%[{article}#5][https://example.com/a]。"],
        ["作者原话一段", "不该改原文"], ["页面上没有的一句", "随便"]]}
    path = tmp_path / "fixes.json"
    path.write_text(json.dumps(fixes, ensure_ascii=False), encoding="utf-8")
    assert cli.main(["--edit", str(path)], settings) == 1
    assert store.latest(conn, company_id)["id"] == first["id"]
    assert cli.main(["--edit", str(path), "--publish"], settings) == 1
    assert "对上 1/3 句" in capsys.readouterr().out
    row = store.latest(conn, company_id)
    item = row["body"]["sections"][0]["items"][0]
    old = f"[](/articles/{article}?chunk=0)"
    assert item["parts"][0]["paras"] == [f"靠会员<复购>赚钱{old}，毛利率 2025 年是 66%{old}[](https://example.com/a)。"]
    assert item["quotes"][0]["paras"] == ["作者原话一段。"]
    assert row["id"] != first["id"] and row["stats"]["edited"] == {"from": first["id"], "sentences": 1}
    assert edit.by_hand(conn, company_id) == {"靠会员<复购>赚钱，毛利率2025年是66%。"}
    # 程序后来自己改的一份，stats 是抄过去的：它改的句子不算手工改的
    body = json.loads(json.dumps(row["body"], ensure_ascii=False).replace("66%", "67%"))
    store.save(conn, company_id, row["version"], status="ok", body=body, cited=row["cited"], stats=row["stats"])
    assert edit.by_hand(conn, company_id) == {"靠会员<复购>赚钱，毛利率2025年是66%。"}
    assert store.current(conn, row)[f"/articles/{article}?chunk=0"]["url"].startswith(f"/articles/{article}?chunk=5")
