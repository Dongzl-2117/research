"""请 AI 读之前，问到的上市公司没有财报就现去取：名录、公告、文件和模型的答复都是编的，数据库是真的。"""

import json
import threading
from datetime import date, datetime
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

import arranging
import sec_pages
from researchlib import ask as ask_module
from researchlib import ask_forms, companies, retrieval, views
from researchlib.config import Settings
from researchlib.filings import convert, crawl, directory, notices, on_request
from researchlib.ingest.model import ParsedDoc
from researchlib.ingest.store import store_documents
from researchlib.llm import LLMError
from researchlib.mentions import mentions_stale, rebuild_all
from researchlib.sources import enabled_sources, load_sources
from researchlib.web import ask_home, queries, search_pages
from researchlib.web.app import create_app
from researchlib.web.queries import Scope

SOURCE = "company-filings"
HONG_KONG = ZoneInfo("Asia/Hong_Kong")
# 当成 2026 年 12 月 23 日在问：去年的全年业绩和今年的中报都有了。
TODAY = date(2026, 12, 23)
LAST, THIS = 2025, 2026
SNOW = {"written": "示例雪城", "name": "示例雪城", "english": "Example Snow Group", "brand": "Exsnow", "market": "港股",
        "code": "2999", "ordinary": []}
WHOLE, HALF = f"示例雪集团{LAST}年全年业绩公告", f"示例雪集团{THIS}年中期业绩公告"


def said(*found: dict) -> str:
    return json.dumps({"companies": list(found)}, ensure_ascii=False)


class Sites:
    """假的巨潮名录、披露易和美国证监会。记着要过哪些地址；hold 没放开以前，文件下不下来。"""

    def __init__(self):
        self.asked: list[str] = []
        self.hold: threading.Event | None = None
        self.down = False
        self.filed = [
            self.notice(f"{LAST}年年度業績公告", "末期業績", f"26/03/{THIS} 16:30", "whole.pdf"),
            self.notice(f"截至{THIS}年6月30日止六個月中期業績公告", "中期業績", f"20/08/{THIS} 16:30", "half.pdf"),
        ]

    @staticmethod
    def notice(title: str, kind: str, at: str, link: str) -> dict:
        return {"TITLE": title, "LONG_TEXT": f"公告及通告 - [{kind}]", "DATE_TIME": at,
                "FILE_LINK": f"/listedco/{link}"}

    def get(self, url: str, form: dict | None = None, **_options) -> bytes:
        if self.down:
            raise crawl.DownloadError("HTTP 503")
        if url == directory.SEARCH:
            self.asked.append(form["keyWord"])
            row = {"zwjc": "示例雪集团", "code": "02999", "category": "港股", "delisted": "false", "orgId": "gshk2999"}
            return json.dumps([row] if form["keyWord"] in {"示例雪集团", "02999"} else []).encode()
        if url.startswith(directory.HKEX_STOCKS):
            code = parse_qs(urlsplit(url).query)["name"][0]
            return f"callback({json.dumps({'stockInfo': [{'stockId': 7001, 'code': code}]})});".encode()
        if "titleSearchServlet" in url:
            return json.dumps({"result": json.dumps(self.filed if "t1code=10000" in url else [])}).encode()
        self.asked.append(url.rsplit("/", 1)[-1])
        if self.hold is not None:
            self.hold.wait(20)
        return b"%PDF-1.7 " + url.encode()

    def runner(self, payload: bytes, market: str, *, whole: bool, url: str) -> convert.Result:
        said, year, sales = {
            "whole.pdf": ("的商业模式是向加盟商卖食材和设备，加盟费只占很小一部分", LAST, "24,828,866"),
            "half.pdf": ("在东南亚新开了三千家门店，国内门店加密以后单店销售略有下降", THIS, "14,874,839"),
        }.get(url.rsplit("/", 1)[-1], ("第三季度的门店数接着增加", THIS, "6,016,222"))
        body = f"""## 业务回顾

[〔第 1 页〕]({url}#page=1)

本集团{said}。

## 综合损益表

| （人民币千元） | {year}年 | {year - 1}年 |
| --- | --- | --- |
| 收入 | {sales} | 11,524,521 |
| 销售成本 | (10,174,800) | (7,900,500) |
| 毛利 | 4,700,039 | 3,624,021 |
| 期内利润 | 2,718,222 | 2,109,333 |
"""
        return convert.Result(body, 40, (), 1.0, (120, 0, 0, 0))


@pytest.fixture
def site(conn, monkeypatch):
    fake = Sites()
    monkeypatch.setattr(on_request, "http_get", fake.get)
    monkeypatch.setattr(on_request, "bring", replace_defaults(on_request.bring, runner=fake.runner, today=TODAY))
    yield fake
    if fake.hold is not None:
        fake.hold.set()
    conn.rollback()
    conn.execute("DELETE FROM articles")
    conn.execute("DELETE FROM companies WHERE asked_at IS NOT NULL")
    conn.execute("UPDATE companies SET listing = NULL")
    conn.commit()


def replace_defaults(function, **fixed):
    def call(*args, **options):
        return function(*args, **{**fixed, **options})
    return call


@pytest.fixture
def model(monkeypatch):
    for module in (ask_home, search_pages):
        monkeypatch.setattr(module, "llm_configured", lambda _settings: True)
    made = arranging.use(monkeypatch)
    made.companies = said(SNOW)
    return made


def _article(conn, settings, name: str, text: str, source_id: str = "fangwei-mp") -> int:
    source = next(item for item in load_sources(settings.sources_path) if item.id == source_id)
    doc = ParsedDoc(external_id=name, title=name, published_at=datetime(LAST, 9, 1, 9, tzinfo=HONG_KONG),
                    body_md=text, raw_meta={}, image_refs=[])
    report = store_documents(conn, source=source, docs=[doc], data_dir=settings.data_dir, archive_files=1,
                             images_in_archive=0, errors=[])
    assert not report.errors, report.errors
    return conn.execute("SELECT id FROM articles WHERE external_id = %s", (name,)).fetchone()["id"]


def _bring(conn, settings, question: str, model, **options) -> dict:
    sources = enabled_sources(load_sources(settings.sources_path))
    scope = options.pop("scope", None) or Scope(source_ids=[source.id for source in sources])
    form = options.pop("form", None) or ask_forms.clean("free", {"question": question})
    return on_request.bring(conn, settings, form, scope, sources, ask=model, **options)


def _titles(conn) -> list[str]:
    return [row["title"] for row in conn.execute(
        "SELECT title FROM articles WHERE source_id = %s ORDER BY title", (SOURCE,)).fetchall()]


def _company(conn, name: str) -> dict | None:
    return conn.execute("SELECT * FROM companies WHERE name_zh = %s", (name,)).fetchone()


# —— 公司表里没有的 ——


def test_a_company_not_in_the_library_is_fetched_once(conn, settings, site, model):
    article = _article(conn, settings, "奶茶这门生意", "示例雪城卖的是原料，门店是加盟商开的。" * 5)
    rebuild_all(conn)
    events = []
    report = _bring(conn, settings, "示例雪城靠什么赚钱", model, say=events.append)
    assert report["companies"] == ["示例雪城"] and report["failed"] == [] and report["seconds"] >= 0
    assert sorted(report["saved"]) == [WHOLE, HALF] == _titles(conn)
    assert events == [{"stage": "fetching", "companies": ["示例雪城"]}]
    assert model.asked == ["问题：示例雪城靠什么赚钱"]
    row = _company(conn, "示例雪集团")
    assert (row["ticker"], row["market"], row["name_en"]) == ("02999.HK", "HK", "Example Snow Group")
    assert row["aliases"] == ["示例雪城", "Exsnow"] and row["asked_at"] is not None and not row["seeded"]
    assert row["listing"] == {"market": "hk", "code": "02999", "org": "7001", "year_end": 12, "release": ""}
    # 早就写到它的文章也挂上了，财报和文章一起按公司找得到；别的公司的提及不用整库重算。
    mentioned = {item["article_id"] for item in conn.execute(
        "SELECT article_id FROM article_mentions WHERE company_id = %s", (row["id"],)).fetchall()}
    assert article in mentioned and len(mentioned) == 3 and not mentions_stale(conn)

    site.asked.clear()
    assert _bring(conn, settings, "示例雪城靠什么赚钱", model) == {} and site.asked == []
    # 换了个公司表里没有的写法：认出是同一家，不再下载。
    model.companies = said({**SNOW, "written": "示例雪铺", "name": "示例雪铺"})
    again = _bring(conn, settings, "示例雪铺靠什么赚钱", model)
    assert again["saved"] == again["failed"] == [] and "whole.pdf" not in site.asked


def test_the_daily_job_looks_after_it_from_then_on(conn, settings, site, model):
    _bring(conn, settings, "示例雪城靠什么赚钱", model)
    listed = crawl.listed_companies(conn, crawl.Since(date(LAST - 4, 1, 1), date(LAST, 1, 1)))
    assert [(one.name, one.market, one.code, one.org, one.since, one.quarters) for one in listed] == [
        ("示例雪集团", "hk", "02999", "7001", date(LAST - 4, 1, 1), date(LAST, 1, 1))]
    site.filed.append(site.notice(f"{THIS}年第三季度業績公告", "季度業績", f"18/11/{THIS} 16:30", "q.pdf"))
    report = crawl.crawl(conn, SOURCE, listed, get=site.get, runner=site.runner, today=TODAY, pause=0,
                         say=lambda _line: None)
    assert report.saved == [f"示例雪集团{THIS}年第三季度业绩公告"] and not report.failed


def test_it_stays_out_of_the_company_list_and_of_paid_work(conn, settings, site, model):
    article = _article(conn, settings, "示例雪城这门生意", "示例雪城卖的是原料，利润在供应链上。" * 20)
    _bring(conn, settings, "示例雪城靠什么赚钱", model)
    row = _company(conn, "示例雪集团")
    assert "示例雪集团" not in {one["name_zh"] for one in queries.list_companies(conn, ["fangwei-mp", SOURCE])}
    assert "示例雪集团" not in {one["name_zh"] for one in views.mentioned_companies(conn, ["fangwei-mp"])}
    assert views.pending_companies(conn, article) == []
    with TestClient(create_app(settings)) as client:
        assert client.get(f"/companies/{row['id']}").status_code == 200
        found = client.get("/api/v1/search", params={"q": "示例雪城 毛利"}).json()["items"]
    assert {WHOLE, HALF} <= {one["title"] for one in found}


def test_a_seed_added_later_takes_over_the_same_row(conn, settings, site, model, monkeypatch):
    """以后把它写进公司种子：同一行接着用，应用照样起得来。"""
    _bring(conn, settings, "示例雪城靠什么赚钱", model)
    before = _company(conn, "示例雪集团")["id"]
    seed = companies.SEEDS[0]._replace(name_zh="示例雪城", ticker="02999.HK", name_en="Example Snow", aliases=())
    monkeypatch.setattr(companies, "SEEDS", [*companies.SEEDS, seed])
    monkeypatch.setattr(companies, "validate_seed", lambda: None)
    companies.seed_companies(conn)
    row = _company(conn, "示例雪城")
    assert (row["id"], row["seeded"], row["asked_at"]) == (before, True, None)
    assert row["listing"]["code"] == "02999" and _company(conn, "示例雪集团") is None
    conn.execute("DELETE FROM companies WHERE id = %s", (before,))
    conn.commit()


# —— 公司表里有、没有财报的 ——


def test_a_company_in_the_table_needs_no_model(conn, settings, site, model):
    """「讲懂药明生物这门生意」：填的就是公司表里的一家，代码也有。"""
    form = ask_forms.clean("explain", {"company": "药明生物"})
    report = _bring(conn, settings, "", model, form=form)
    assert report["saved"] and model.asked == []
    row = _company(conn, "药明生物")
    assert row["asked_at"] is None and row["listing"]["code"] == "02269"
    assert all(title.startswith("药明生物") for title in _titles(conn))
    assert _bring(conn, settings, "", model, form=form) == {}


# —— 在美国上市的外国公司 ——

THIRD = "示例控股2026年第三季度业绩公告"


@pytest.fixture
def abroad(conn, model):
    """没有季报：年报之后最近一季的业绩，附在某一份 6-K 里，后面又发过别的。"""
    fake = sec_pages.Abroad()
    fake.file("2026-04-20", b"<html>annual</html>", form="20-F", reported="2025-12-31")
    fake.file("2026-11-19", sec_pages.release())
    fake.file("2026-12-10", b"<html><body>Example Holdings Announces Results of Annual General Meeting</body></html>")
    model.companies = said({"written": "示例控股", "name": "示例控股", "english": "Example Holdings Inc.",
                            "brand": "Exam", "market": "美股", "code": "EXAM", "ordinary": []})
    yield fake
    conn.rollback()
    conn.execute("DELETE FROM articles")
    conn.execute("DELETE FROM companies WHERE asked_at IS NOT NULL")
    conn.commit()


def _converted(payload, _market, **options):
    if b"annual" in payload:
        return convert.Result("## 财务报表\n\n收入 1,000", 0, (), 1.0, (40, 0, 0, 0))
    return convert.convert_web(payload, **options)


def _ask_abroad(conn, settings, abroad, model) -> dict:
    return _bring(conn, settings, "示例控股靠什么赚钱", model, get=abroad.get, runner=_converted, today=TODAY)


def test_a_foreign_company_brings_the_latest_quarter_from_a_press_release(conn, settings, abroad, model):
    report = _ask_abroad(conn, settings, abroad, model)
    assert report["failed"] == [] and sorted(report["saved"]) == ["示例控股2025年年度报告", THIRD] == _titles(conn)
    row = _company(conn, "示例控股")
    assert (row["ticker"], row["listing"]["release"]) == ("EXAM.US", notices.OPEN)
    body = conn.execute("SELECT body_md FROM articles WHERE title = %s", (THIRD,)).fetchone()["body_md"]
    assert "118,021,430" in body


def test_the_daily_job_looks_for_the_next_quarter_too(conn, settings, abroad, model, monkeypatch):
    _ask_abroad(conn, settings, abroad, model)
    listed = crawl.listed_companies(conn, crawl.Since(date(2025, 1, 1), date(2025, 1, 1)))

    def nightly(today: date, **options) -> crawl.Report:
        abroad.opened.clear()
        return crawl.crawl(conn, SOURCE, listed, get=abroad.get, runner=_converted, today=today, pause=0,
                           say=lambda _line: None, **options)

    quiet = nightly(TODAY)
    assert (quiet.saved, quiet.updated, quiet.failed) == ([], [], [])
    assert abroad.opened == [3]  # 上一份业绩和它以前的打开看过了，不再看
    abroad.file("2027-02-25", sec_pages.release(nth="fourth", ended="December 31"))
    found = nightly(date(2027, 3, 1))
    assert found.saved == ["示例控股2026年第四季度及全年业绩公告"] and found.failed == []
    assert nightly(date(2027, 3, 2)).saved == [] and abroad.opened == []
    # 转换程序改过以后，新闻稿照库里记的地址重转，不用再找一遍。
    monkeypatch.setattr(convert, "VERSION", convert.VERSION + 1)
    again = nightly(date(2027, 3, 3), redo=True)
    assert sorted(abroad.opened) == [1, 2, 4] and again.failed == [] and again.saved == []
    versions = conn.execute("SELECT DISTINCT raw_meta->>'converter' AS v FROM articles").fetchall()
    assert [one["v"] for one in versions] == [str(convert.VERSION)]


def test_a_quarter_that_cannot_be_stored_does_not_stop_the_night(conn, settings, abroad, model, monkeypatch):
    _ask_abroad(conn, settings, abroad, model)
    listed = crawl.listed_companies(conn, crawl.Since(date(2025, 1, 1), date(2025, 1, 1)))
    abroad.file("2027-02-25", sec_pages.release(nth="fourth", ended="December 31"))
    abroad.file("2027-04-20", b"<html>annual</html>", form="20-F", reported="2026-12-31")
    store = crawl.save

    def broken(conn, source_id, item, matcher):
        if "季度" in item.notice.title:
            conn.execute("SELECT 1 / 0")
        return store(conn, source_id, item, matcher)

    monkeypatch.setattr(crawl, "save", broken)
    report = crawl.crawl(conn, SOURCE, listed, get=abroad.get, runner=_converted, today=date(2027, 4, 21), pause=0,
                         say=lambda _line: None)
    assert report.saved == ["示例控股2026年年度报告"] and not report.needs_a_look
    assert len(report.failed) == 1 and report.failed[0].startswith("示例控股 最近一季的业绩：")
    conn.execute("DELETE FROM app_state WHERE key = %s", (crawl.FAILURES_KEY,))
    conn.commit()


# —— 不取的，取不到的 ——


@pytest.mark.parametrize(("question", "asked"), [
    ("方伟怎么看示例雪城", 0), ("最近在聊什么", 0), ("大家对示例雪城的看法", 1)])
def test_questions_about_what_the_authors_think_need_no_filings(conn, settings, site, model, question, asked):
    assert _bring(conn, settings, question, model) == {} and site.asked == [] and len(model.asked) == asked


def test_a_limited_range_needs_no_filings(conn, settings, site, model):
    article = _article(conn, settings, "示例雪城", "示例雪城卖的是原料。" * 9)
    everything = [source.id for source in enabled_sources(load_sources(settings.sources_path))]
    for scope in (Scope(source_ids=everything, article_id=article), Scope(source_ids=["fangwei-mp"]),
                  Scope(source_ids=everything, date_from=date(LAST, 1, 1))):
        assert _bring(conn, settings, "示例雪城靠什么赚钱", model, scope=scope) == {}
    assert model.asked == [] and site.asked == []


def test_what_could_not_be_fetched_is_not_tried_again_at_once(conn, settings, site, model):
    site.down = True
    first = _bring(conn, settings, "示例雪城靠什么赚钱", model)
    assert first["saved"] == [] and first["failed"] == ["示例雪城：HTTP 503"]
    site.down = False
    events = []
    second = _bring(conn, settings, "示例雪城靠什么赚钱", model, say=events.append)
    assert second["failed"] == ["示例雪城：刚试过，没取到"] and events == [] and site.asked == []
    # 过了这一阵再问，照样去取。
    on_request._FAILED.clear()
    assert len(_bring(conn, settings, "示例雪城靠什么赚钱", model)["saved"]) == 2


def test_a_wrong_name_from_the_model_fetches_nothing(conn, settings, site, model):
    """代码是它记错了的，名录上那家的名字和问的一点不像：不取。"""
    model.companies = said({**SNOW, "written": "某某茶馆", "name": "某某茶馆"})
    report = _bring(conn, settings, "某某茶馆靠什么赚钱", model)
    assert report["failed"] == ["某某茶馆：名录里没对上"] and _titles(conn) == []
    assert conn.execute("SELECT count(*) AS n FROM companies WHERE asked_at IS NOT NULL").fetchone()["n"] == 0


def test_a_failing_model_does_not_stop_the_answer(conn, settings, site):
    def broken(*_args, **_options):
        raise LLMError("DeepSeek 接口返回 500")
    report = _bring(conn, settings, "示例雪城靠什么赚钱", broken)
    assert report == {"failed": ["没认出问的是哪家公司：DeepSeek 接口返回 500"]} and site.asked == []


def test_a_slow_site_goes_on_behind_the_answer(conn, settings, site, model):
    site.hold = threading.Event()
    report = _bring(conn, settings, "示例雪城靠什么赚钱", model, within=0.5)
    assert report["saved"] == [] and report["failed"][0].endswith("秒内没取完，接着在后台取")
    waiting = list(on_request._RUNNING.values())
    site.hold.set()
    assert sorted(waiting[0].result(timeout=20)["saved"]) == [WHOLE, HALF] == _titles(conn)


# —— 页面上 ——


def test_from_a_search_without_results_to_the_filings(conn, settings, site, model, monkeypatch):
    """库里没有人写过它：搜索页上给一个按钮，按了去取财报，读完的那一页写的是「讲懂它」。"""
    stages = []
    write = ask_module._Progress._write
    monkeypatch.setattr(ask_module._Progress, "_write",
                        lambda self, text: (stages.append(dict(self.state)), write(self, text))[1])
    monkeypatch.setattr(retrieval, "semantic_candidates", lambda conn, query, scope, rows, **_options: (rows, {}))

    def arrange(text):
        number = next(n for n in arranging.numbers(text) if any("卖食材" in one for one in arranging.block(text, n)[1]))
        return arranging.page(
            ("钱从加盟商那里来", [arranging.pick(text, number, "卖食材")]), lead=f"它把食材卖给加盟商[{number}]。")

    model.arrange = arrange
    with TestClient(create_app(settings)) as client:
        before = client.get("/search", params={"q": "示例雪城"}).text
        limited = client.get("/search", params={"q": "示例雪城", "from": f"{LAST}-01-01"}).text
        opinion = client.get("/search", params={"q": "方伟怎么看示例雪城"}).text
        assert model.asked == [] and site.asked == []  # 打开网页不调模型，也不去取
        made = client.post("/ask", data={"q": "示例雪城"}, follow_redirects=False)
        page = client.get(made.headers["location"]).text
        after = client.get("/search", params={"q": "示例雪城"}).text
    assert "没有找到「示例雪城」" in before and "如为上市公司，下载财报并用 AI 分析" in before
    assert "没有找到" in limited and "上市公司" not in limited and "上市公司" not in opinion
    row = conn.execute("SELECT question, scope, status, stats FROM llm_answers").fetchone()
    assert row["status"] == "done" and row["question"] == "讲懂示例雪城这门生意"
    assert row["scope"]["form"] == {"id": "explain", "slots": {"company": "示例雪城"}}
    assert sorted(row["stats"]["filings"]["saved"]) == [WHOLE, HALF] and row["stats"]["expand_s"] < 5
    assert stages[:2] == [{"stage": "fetching", "companies": ["示例雪城"]}, {"stage": "finding"}]
    assert "向加盟商卖食材" in page and WHOLE in page
    # 作者一篇都没写过它：只搜它的名字，列出来的是刚取的两份财报；读过的那一次给一个链接。
    assert "查看 AI 整理" in after and "没有找到" not in after and WHOLE in after and HALF in after


def test_while_it_is_being_fetched_the_page_says_so(conn, settings):
    form = ask_forms.clean("free", {"question": "示例雪城靠什么赚钱"})
    state = {"stage": "fetching", "companies": ["示例雪城", "示例酒业"]}
    with TestClient(create_app(settings)) as client:
        row = conn.execute(
            "INSERT INTO llm_answers (question, scope, answer, citations, model, status, terms, stats)"
            " VALUES ('示例雪城靠什么赚钱', %s, '', '[]', '', 'running', '[]', %s) RETURNING id",
            (Jsonb({"form": form}), Jsonb({"progress": state, "version": ask_forms.VERSION})),
        ).fetchone()
        conn.commit()
        waiting = client.get(f"/ask/{row['id']}").text
    assert "库内没有示例雪城、示例酒业的财报，正在从官方网站下载最近的年报和季报" in waiting


def test_nothing_found_and_nothing_fetched_is_said_plainly(conn, settings, site, model, monkeypatch):
    monkeypatch.setattr(retrieval, "semantic_candidates", lambda conn, query, scope, rows, **_options: (rows, {}))
    site.down = True
    with TestClient(create_app(settings)) as client:
        made = client.post("/api/v1/ask", json={"question": "示例雪城靠什么赚钱", "wait": True}).json()
    assert (made["status"], made["error"]) == ("error", "没有找到相关原文，财报下载失败。")
    saved = conn.execute("SELECT stats FROM llm_answers").fetchone()["stats"]
    assert saved["filings"]["failed"] == ["示例雪城：HTTP 503"]


def test_the_daily_command_reads_both_lists(conn, settings, site, model, monkeypatch, capsys):
    """每晚的命令查的是配置里的加上问到才添的，同一家只查一遍。"""
    _bring(conn, settings, "示例雪城靠什么赚钱", model)
    seen = []
    monkeypatch.setattr(Settings, "from_env", classmethod(lambda _cls: settings))
    monkeypatch.setattr(crawl, "crawl",
                        lambda _conn, _source, listed, **_options: seen.extend(listed) or crawl.Report())
    assert crawl.main(["--list-only"]) == 0
    names = [company.name for company in seen]
    assert names.count("示例雪集团") == 1 and "腾讯" in names and len(names) == len(set(names))
