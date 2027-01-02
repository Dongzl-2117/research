"""每晚照新资料改公司页：没有新资料不调模型，看过的不看第二遍，改过的存成新的一份。真实数据库，内容是编的。"""

import json
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from researchlib import embeddings, health
from researchlib.company_page import cli, keep_up, page_spend, store
from researchlib.ingest.model import ParsedDoc
from researchlib.ingest.store import store_documents
from researchlib.llm import LLMError
from researchlib.sources import load_sources

AT = datetime(2026, 3, 1, 9, tzinfo=ZoneInfo("Asia/Hong_Kong"))
OLD = "泡泡玛特的毛利率六成多，靠会员复购赚钱，门店一年多开了一百家。"
NEW = "泡泡玛特 2026 年上半年的毛利率升到七成，靠的是海外门店卖得更贵。"


def _add(conn, settings, number: str, title: str, text: str, company_id: int | None = None) -> int:
    """存一篇；给了 company_id 就当作者对这家下过判断。"""
    source = next(one for one in load_sources(settings.sources_path) if one.id == "fangwei-mp")
    store_documents(conn, source=source, data_dir=settings.data_dir, archive_files=1, images_in_archive=0, errors=[],
                    docs=[ParsedDoc(external_id=number, title=title, published_at=AT, raw_meta={}, image_refs=[],
                                    body_md=text)])
    article = conn.execute("SELECT id FROM articles WHERE title = %s", (title,)).fetchone()["id"]
    if company_id:
        conn.execute(
            """
            INSERT INTO company_views
              (article_id, company_id, content_hash, prompt_version, judgment, stance, chunk_ord)
            SELECT id, %s, content_hash, 1, '毛利率又升了', 'positive', 0 FROM articles WHERE id = %s
            """, (company_id, article))
    conn.commit()
    return article


@pytest.fixture
def page(conn, settings, monkeypatch):
    """泡泡玛特有一份页面，引的是旧的一篇。模型换成 asked 里记着的假的。"""
    article = _add(conn, settings, "p1", "盲盒的账", OLD)
    company_id = conn.execute("SELECT id FROM companies WHERE name_zh = '泡泡玛特'").fetchone()["id"]
    body = {"lead": ["它卖盲盒。"], "sections": [{"kind": "blocks", "title": "公司分析", "items": [
        {"key": "biz", "title": "商业模式", "parts": [
            {"head": "", "paras": [f"毛利率六成多[](/articles/{article}?chunk=0)。"]}]}]}]}
    store.save(conn, company_id, 1, status="ok", body=body, cited=store.cite(conn, body)[0], model="假模型",
               stats={"edited": {"from": 1}})
    embeddings.use_embedder(lambda texts: [[1.0, *[0.0] * 1023] for _ in texts], model="synthetic")
    monkeypatch.setattr(cli, "ensure_llm", lambda _: None)
    monkeypatch.setattr(cli, "_short_of_money", lambda: "")
    monkeypatch.setattr(embeddings, "configure", lambda _settings: None)
    yield company_id
    embeddings.use_embedder(None)


def _model(monkeypatch, *, new: bool = True, ok: bool = True) -> list[str]:
    asked: list[str] = []

    def chat(_settings, messages, *, usage, **_kwargs):
        said = messages[1]["content"]
        usage.update(prompt=1000, completion=100)
        if "页面上：" in said:
            asked.append("sift")
            return json.dumps({"new": [{"n": 1, "kind": "新数", "what": "七成"}] if new else []}), "假模型"
        if "要改的" in said:
            asked.append("review")
            return json.dumps({"all": [{"e": 1, "ok": ok, "why": "没用"}]}), "假模型"
        asked.append("amend")
        return json.dumps({"edits": [{
            "do": "换", "s": 2, "to": 2, "by": [2], "quote": "毛利率升到七成", "why": "又升了", "calc": "",
            "new": "毛利率 2026 年上半年升到七成[2]。"}], "unused": []}), "假模型"

    monkeypatch.setattr("researchlib.company_page.write.chat", chat)
    return asked


def _seen(conn) -> list[tuple]:
    conn.rollback()
    return [(row["article_id"], row["result"]) for row in conn.execute(
        "SELECT article_id, result FROM company_page_news ORDER BY article_id").fetchall()]


def test_only_what_changed_is_rewritten_once(conn, settings, page, monkeypatch):
    asked = _model(monkeypatch)
    assert cli.main(["--refresh"], settings) == 0 and asked == []
    first = store.latest(conn, page)
    article = _add(conn, settings, "p2", "毛利率到了七成", NEW, page)
    assert cli.main(["--refresh"], settings) == 0
    assert asked == ["sift", "amend", "review"] and _seen(conn) == [(article, "used")]
    row = store.latest(conn, page)
    assert row["body"]["sections"][0]["items"][0]["parts"][0]["paras"] == [
        f"毛利率 2026 年上半年升到七成[](/articles/{article}?chunk=0)。"]
    assert row["stats"]["refreshed"]["from"] == first["id"] and "edited" not in row["stats"]
    assert [one["title"] for one in row["cited"]] == ["毛利率到了七成"]
    conn.rollback()
    assert cli.main(["--refresh"], settings) == 0 and len(asked) == 3
    tasks = health.summary(settings.data_dir, "Asia/Hong_Kong")["tasks"]
    entry = next(one for one in tasks if one["task"] == page_spend.TASK)
    assert entry["spent_usd"] > 0 and entry["limit_usd"] == page_spend.MONTHLY


def test_what_is_already_on_the_page_costs_one_look(conn, settings, page, monkeypatch):
    article = _add(conn, settings, "p2", "毛利率到了七成", NEW, page)
    asked = _model(monkeypatch, new=False)
    assert cli.main(["--refresh"], settings) == 0
    assert asked == ["sift"] and _seen(conn) == [(article, "same")]
    assert conn.execute("SELECT count(*) AS n FROM company_pages").fetchone()["n"] == 1


def test_a_change_turned_down_leaves_the_page_alone(conn, settings, page, monkeypatch):
    article = _add(conn, settings, "p2", "毛利率到了七成", NEW, page)
    _model(monkeypatch, ok=False)
    assert cli.main(["--refresh"], settings) == 0
    assert _seen(conn) == [(article, "left")]
    assert conn.execute("SELECT count(*) AS n FROM company_pages").fetchone()["n"] == 1


def test_a_night_without_the_service_is_made_up_later(conn, settings, page, monkeypatch):
    _add(conn, settings, "p2", "毛利率到了七成", NEW, page)

    def chat(*_args, **_kwargs):
        raise LLMError("连不上 DeepSeek 接口：断了")

    monkeypatch.setattr("researchlib.company_page.write.chat", chat)
    assert cli.main(["--refresh"], settings) == 3 and _seen(conn) == []
    asked = _model(monkeypatch)
    assert cli.main(["--refresh"], settings) == 0 and len(asked) == 3


def test_the_monthly_limit_holds_everything_back(conn, settings, page, monkeypatch):
    _add(conn, settings, "p2", "毛利率到了七成", NEW, page)
    asked = _model(monkeypatch)
    page_spend.note(settings, page_spend.MONTHLY)
    assert cli.main(["--refresh"], settings) == 0 and asked == [] and _seen(conn) == []
    assert (health.read_status(settings.data_dir, page_spend.TASK) or {})["waiting"] == 1


def test_authors_who_wrote_enough_can_be_added(conn, settings, page):
    sources = load_sources(settings.sources_path)
    said = ["泡泡玛特靠会员复购。", "泡泡玛特的乐园一年接待几十万人。", "拉布布的二手价跌了一半。",
            "泡泡玛特把工厂搬去越南。"]
    for number, text in enumerate(said):
        assert keep_up.writers(conn, page, sources) == {}
        _add(conn, settings, f"w{number}", f"第{number}篇", text, page)
    assert keep_up.writers(conn, page, sources) == {"方伟": 4}
