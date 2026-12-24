"""公司研究报告从找资料到接口读回：真实数据库，文章和模型都是编的。"""

import json
import re
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from researchlib.company_report import cli
from researchlib.company_report import write as report_write
from researchlib.company_report.material import gather
from researchlib.ingest.model import ParsedDoc
from researchlib.ingest.store import store_documents
from researchlib.sources import enabled_sources, load_sources
from researchlib.web.app import create_app

HONG_KONG = ZoneInfo("Asia/Hong_Kong")


def _article(conn, settings, name, body, *, at):
    source = next(item for item in load_sources(settings.sources_path) if item.id == "fangwei-mp")
    doc = ParsedDoc(external_id=name, title=name, published_at=at, body_md=body, raw_meta={}, image_refs=[])
    report = store_documents(conn, source=source, docs=[doc], data_dir=settings.data_dir, archive_files=1,
                             images_in_archive=0, errors=[])
    assert not report.errors, report.errors
    conn.commit()


@pytest.fixture
def library(conn, settings):
    money = "泡泡玛特的商业模式靠会员复购，怎么赚钱：毛利率六成多，收入从门店和网上来。"
    _article(conn, settings, "盲盒的账", money * 3,
             at=datetime(2025, 3, 1, 9, tzinfo=HONG_KONG))
    _article(conn, settings, "王宁这个人", "泡泡玛特的创始人王宁和管理层很少说话，企业文化是把设计师放在前面。" * 3,
             at=datetime(2026, 9, 1, 9, tzinfo=HONG_KONG))
    return conn


def _company_id(conn) -> int:
    return conn.execute("SELECT id FROM companies WHERE name_zh = '泡泡玛特'").fetchone()["id"]


class _Model:
    def __init__(self):
        self.steps = []

    def __call__(self, settings, messages, *, usage=None, json_object=False, **_options):
        system, content = messages[0]["content"], messages[1]["content"]
        numbers = sorted({int(n) for n in re.findall(r"^\[(\d+)\]", content, re.M)})
        if usage is not None:
            usage["prompt"] = usage.get("prompt", 0) + len(content)
            usage["completion"] = usage.get("completion", 0) + 50
        if system.startswith("你替一位认真做投资的读者读资料"):
            self.steps.append("read")
            return json.dumps({"notes": [{"n": n, "topic": "商业模式", "point": "讲了钱", "weight": 3}
                                         for n in numbers]}), "fake"
        if system.startswith("下面是讲"):
            self.steps.append("outline")
            return json.dumps({"sections": [{"heading": "一、商业模式", "parts": [
                {"argument": "会员复购", "use": numbers}]}]}), "fake"
        if system.startswith("你和几位同事"):
            self.steps.append("section")
            return f"## 一、商业模式\n\n泡泡玛特靠会员复购赚钱[{numbers[0]}]。", "fake"
        if "你是最后通读的编辑" in system:
            self.steps.append("review")
            return json.dumps({"fixes": []}), "fake"
        if system.startswith("下面是一份讲懂"):
            self.steps.append("opening")
            # 开头照抄各节里的那一句，出处编号跟着。
            return re.search(r"泡泡玛特靠会员复购赚钱\[\d+\]。", content).group(0), "fake"
        self.steps.append("verify")
        return json.dumps({"fixes": []}), "fake"


def test_material_finds_the_articles_and_numbers_them_by_date(library, settings):
    sources = enabled_sources(load_sources(settings.sources_path))
    company = library.execute("SELECT * FROM companies WHERE name_zh = '泡泡玛特'").fetchone()
    material = gather(library, company, sources, today=datetime(2026, 12, 24).date(), zone="Asia/Shanghai")
    titles = [item["title"] for item in material.items]
    assert titles == ["盲盒的账", "王宁这个人"]
    assert [item["n"] for item in material.items] == [1, 2]
    assert "管理层" in material.items[1]["facets"] and material.stats["passages"] == 2


def test_cli_writes_a_draft_the_api_shows_after_promote(library, settings, monkeypatch, capsys):
    model = _Model()
    monkeypatch.setattr(report_write, "chat", model)
    monkeypatch.setattr(cli, "ensure_llm", lambda _settings: None)
    assert cli.main(["--company", "泡泡玛特"], settings=settings) == 0
    assert {"read", "outline", "section", "review", "opening", "verify"} <= set(model.steps)
    company_id = _company_id(library)
    with TestClient(create_app(settings)) as client:
        assert client.get(f"/api/v1/companies/{company_id}/report").status_code == 404
        draft = client.get(f"/api/v1/companies/{company_id}/report?status=any&work=1").json()
        assert draft["status"] == "draft" and draft["body"].startswith("泡泡玛特靠会员复购赚钱[1]。")
        assert draft["cited"][0]["url"].startswith("https://investment.zldong.com/articles/")
        assert draft["work"]["outline"]["sections"][0]["heading"] == "一、商业模式"
        assert draft["stats"]["dollars"] > 0
        assert cli.main(["--promote", str(draft["id"])], settings=settings) == 0
        shown = client.get(f"/api/v1/companies/{company_id}/report").json()
        assert shown["id"] == draft["id"] and "work" not in shown
        assert client.get(f"/api/v1/companies/{company_id}/report?status=bad").status_code == 400
    assert cli.main(["--show", str(draft["id"])], settings=settings) == 0
    assert "泡泡玛特靠会员复购赚钱[1]" in capsys.readouterr().out


def test_dry_run_never_calls_the_model(library, settings, monkeypatch, capsys):
    def no_model(*_args, **_options):
        raise AssertionError("dry-run 不许调模型")

    monkeypatch.setattr(report_write, "chat", no_model)
    assert cli.main(["--company", "泡泡玛特", "--dry-run"], settings=settings) == 0
    out = capsys.readouterr().out
    assert "资料 2 段" in out and "美元" in out
    assert library.execute("SELECT count(*) AS n FROM company_reports").fetchone()["n"] == 0


def test_failed_run_is_kept_with_its_work(library, settings, monkeypatch):
    def outline_breaks(settings, messages, **_options):
        if messages[0]["content"].startswith("下面是讲"):
            return json.dumps({"sections": []}), "fake"
        return json.dumps({"notes": [{"n": 1, "topic": "商业模式", "point": "讲了", "weight": 2}]}), "fake"

    monkeypatch.setattr(report_write, "chat", outline_breaks)
    monkeypatch.setattr(cli, "ensure_llm", lambda _settings: None)
    assert cli.main(["--company", "泡泡玛特"], settings=settings) == 1
    row = library.execute("SELECT status, error, work FROM company_reports").fetchone()
    assert row["status"] == "failed" and "提纲" in row["error"] and row["work"]["notes"][0]["n"] == 1


def test_pending_writes_each_company_once_and_stops_when_deploy_is_waiting(library, settings, monkeypatch, capsys):
    from researchlib.health import DEPLOY_WAITING, STATUS_DIR

    monkeypatch.setattr(report_write, "chat", _Model())
    monkeypatch.setattr(cli, "ensure_llm", lambda _settings: None)
    waiting = settings.data_dir / STATUS_DIR / DEPLOY_WAITING
    waiting.parent.mkdir(parents=True, exist_ok=True)
    waiting.write_text("abc1234def\n", encoding="utf-8")
    assert cli.main(["--pending", "--min-deep", "1"], settings=settings) == 0
    assert "自动上线在等 abc1234" in capsys.readouterr().out
    assert library.execute("SELECT count(*) AS n FROM company_reports").fetchone()["n"] == 0

    waiting.unlink()
    assert cli.main(["--pending", "--min-deep", "1", "--publish"], settings=settings) == 0
    rows = library.execute("SELECT company_id, status, version FROM company_reports").fetchall()
    assert [(row["company_id"], row["status"], row["version"]) for row in rows] == [
        (_company_id(library), "ok", cli.VERSION)
    ]
    capsys.readouterr()
    assert cli.main(["--pending", "--min-deep", "1"], settings=settings) == 0
    assert "还没有第" in capsys.readouterr().out
    assert library.execute("SELECT count(*) AS n FROM company_reports").fetchone()["n"] == 1


def test_pending_skips_companies_with_too_little_material(library, settings, monkeypatch, capsys):
    def no_model(*_args, **_options):
        raise AssertionError("资料不够的不许调模型")

    monkeypatch.setattr(report_write, "chat", no_model)
    monkeypatch.setattr(cli, "ensure_llm", lambda _settings: None)
    assert cli.main(["--pending", "--min-deep", "1", "--min-passages", "3"], settings=settings) == 0
    assert "资料不到 3 段，跳过" in capsys.readouterr().out


def _publish(conn, company_id: int, article_id: int) -> int:
    from researchlib.company_report import store

    cited = [{"n": 1, "article_id": article_id, "ord": 0, "author": "方伟", "date": "2025-03-01", "title": "盲盒的账",
              "text": "泡泡玛特的商业模式靠会员复购", "url": f"/articles/{article_id}?chunk=0"}]
    body = ("泡泡玛特靠会员复购赚钱[1]。\n\n## 一、商业模式\n\n会员一再回来买[1]。"
            "\n\n## 二、估值\n\n资料里没有说到市值。")
    return store.save(conn, company_id, cli.VERSION, status="ok", model="fake", body=body, cited=cited)


def test_company_page_opens_on_the_report_once_one_is_published(library, settings):
    company_id = _company_id(library)
    article_id = library.execute("SELECT id FROM articles WHERE title = '盲盒的账'").fetchone()["id"]
    with TestClient(create_app(settings)) as client:
        before = client.get(f"/companies/{company_id}").text
        assert 'class="report-layout"' not in before and ">报告<" not in before
        report_id = _publish(library, company_id, article_id)
        page = client.get(f"/companies/{company_id}").text
        assert f'data-report="{report_id}"' in page and "report.css" in page
        tabs = re.search(r'<nav class="tabs".*?</nav>', page, re.S).group(0)
        labels = re.findall(r">(报告|概览|判断|文章|财报)<", tabs)
        assert labels[0] == "报告" and 'aria-current="page">报告<' in tabs
        assert f'href="/companies/{company_id}?tab=overview"' in tabs or "概览" not in labels
        cite = rf'<a class="cite" href="/articles/{article_id}\?chunk=0" title="方伟 2025-03-01《盲盒的账》">'
        assert re.search(cite, page)
        assert '<h2 id="r-1">一、商业模式</h2>' in page and 'href="#r-2">二、估值<' in page
        # 带着筛文章的参数来的旧链接照旧去文章那一页。
        assert 'data-report=' not in client.get(f"/companies/{company_id}?tab=articles").text
        assert 'data-report=' not in client.get(f"/companies/{company_id}?depth=whole").text
