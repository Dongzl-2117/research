"""美股公司在两份财报中间登的 8-K 从抓取到公司页：公开目录、公告、附件、模型的回答都是编的，转换和数据库是真的。"""

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

import sec_pages
from researchlib.filings import FORMAT, NotWanted, crawl, disclosures, headlines, in_their_words, papers
from researchlib.filings.convert import ConvertError
from researchlib.filings.library import store
from researchlib.filings.notices import Company
from researchlib.filings.papers import EIGHT_K, KINDS
from researchlib.mentions import CompanyMatcher, load_company_rows
from researchlib.translate.service import list_pending_english
from researchlib.web.app import create_app

SOURCE = "company-disclosures"
KIND = KINDS[EIGHT_K]
CHIPS = Company("英特尔", "us", "INTC", "1", datetime(2026, 1, 1).date())
TODAY = datetime.now(UTC).date()
SOLD, LEFT, OLD = TODAY - timedelta(days=9), TODAY - timedelta(days=3), TODAY - timedelta(days=200)
HEADLINE = {"title": "英伟达 50 亿美元入股", "said": "每股 23.28 美元，买 2.15 亿股，签了协议，要等监管部门批准。"}
COVER = "<html><body><p>FORM 8-K</p><p>CURRENT REPORT</p>"
SIGNED = "<p><b>SIGNATURE</b></p><p>/s/ Mary Major</p></body></html>"
STAKE = f"""{COVER}<p><b>Item 8.01. Other Events.</b></p>
<p>On that day the company issued a press release announcing the investment. A copy is attached hereto as Exhibit
99.1.</p>
{SIGNED}"""
NEWS = """<html><body><p>Exhibit 99.1</p><p><b>NVIDIA to Invest $5 Billion in Sample Chipmaker</b></p>
<p>SANTA CLARA, Calif. — DAY — NVIDIA will invest $5 billion in the common stock of the chipmaker at a purchase price
of $23.28 a share, or about 215 million shares. The investment is subject to regulatory approval, and the two companies
will design processors for data centers together.</p>
<p><b>About NVIDIA</b></p><p>NVIDIA makes chips.</p></body></html>"""
CLOSED = f"""{COVER}<p><b>Item 2.05. Costs Associated with Exit or Disposal Activities.</b></p>
<p>The company decided to close its plant in Springfield and expects charges of about $120 million, of which $70 million
will be paid in cash.</p>{SIGNED}"""
BOARD = f"""{COVER}<p><b>Item 5.02. Appointment of Certain Officers.</b></p>
<p>The Board of Directors elected Mary Major to serve as a member of the Board, effective immediately.</p>{SIGNED}"""


class Site:
    """假的美国证监会：一份入股、一份半年前的关厂，中间几份进董事会的。"""

    def __init__(self):
        self.pages = {"stake.htm": STAKE, "closed.htm": CLOSED,
                      "news.htm": NEWS.replace("DAY", f"{SOLD:%B} {SOLD.day}, {SOLD.year}")}
        self.asked: list[str] = []
        self.rows = [sec_pages.filed("8-K", str(SOLD), str(SOLD), "stake.htm", number=8, items="8.01,9.01",
                                     at=f"{SOLD + timedelta(days=1)}T01:30:00.000Z"),
                     sec_pages.filed("8-K", str(OLD), str(OLD), "closed.htm", number=1, items="2.05")]
        for number in range(5):
            name = f"board-{number}.htm"
            self.pages[name] = BOARD
            self.rows.append(sec_pages.filed("8-K", str(LEFT), str(LEFT), name, number=20 + number, items="5.02"))

    def get(self, url: str, form: dict | None) -> bytes:
        name = url.rsplit("/", 1)[-1]
        if name.startswith("CIK"):
            return sec_pages.directory(self.rows)
        self.asked.append(name)
        if name.endswith("-index.htm"):
            return sec_pages.exhibits(("main.htm", "8-K"), ("news.htm", "EX-99.1"))
        if name not in self.pages:
            raise crawl.DownloadError("HTTP 404")
        return self.pages[name].encode()

    def crawl(self, conn, *, kind: papers.Kind = KIND, **options) -> crawl.Report:
        self.asked = []
        return disclosures.crawl(conn, SOURCE, [CHIPS], kinds=[kind], get=self.get, today=TODAY, pause=0,
                                 say=lambda _line: None, **options)


@pytest.fixture
def site(conn, tmp_path, monkeypatch) -> Site:
    conn.execute("DELETE FROM app_state WHERE key = %s", (disclosures.FAILURES_KEY,))
    conn.commit()

    def here(kind: papers.Kind, payload: bytes, url: str) -> papers.Text:
        """和 ``papers.run`` 一样转，不另开进程。"""
        (tmp_path / "filing").write_bytes(payload)
        try:
            body, pages = kind.convert(str(tmp_path / "filing"), url)
        except NotWanted:
            raise
        except ValueError as exc:
            raise ConvertError(str(exc)) from exc
        return papers.Text(body, pages, kind.lead(body))

    monkeypatch.setitem(disclosures.crawl.__kwdefaults__, "runner", here)
    return Site()


def day(when) -> str:
    return f"{when.year}年{when.month}月{when.day}日"


def stored(conn) -> dict[str, dict]:
    rows = conn.execute("SELECT * FROM articles WHERE source_id = %s", (SOURCE,)).fetchall()
    return {row["title"]: row for row in rows}


def test_big_news_is_kept_and_what_is_sifted_out_is_no_alarm(conn, site):
    """最近五份都是进董事会的，一份也没收，不算网站换了样子；看过的不再下载。目录里的钟点是世界时，标题写美国的那一天。"""
    report = site.crawl(conn)
    assert report.saved == [f"英特尔公告（{day(SOLD)}）", f"英特尔公告（{day(OLD)}）"]
    assert len(report.refused) == 5 and not report.needs_a_look
    row = stored(conn)[report.saved[0]]
    assert row["external_id"] == "INTC:8-k:000000000126000008"
    assert row["body_md"].startswith("## NVIDIA to Invest $5 Billion in Sample Chipmaker\n\nSANTA CLARA, Calif. — ")
    assert "About NVIDIA" not in row["body_md"]
    meta = row["raw_meta"]
    assert (meta["paper"], meta["format"], meta["market"], meta["time_known"]) == (EIGHT_K, "markdown", "us", True)
    assert meta["lead"] == "NVIDIA to Invest $5 Billion in Sample Chipmaker"
    assert site.crawl(conn).saved == [] and site.asked == []


def test_the_company_is_not_asked_again_for_its_own_words(conn, site):
    """「公司自述」「公司说」挑一遍要花钱：公告不讲生意，来一份不重挑。重挑的时候看后来有没有变，读得到。"""
    site.crawl(conn)
    company = conn.execute("SELECT id FROM companies WHERE name_zh = '英特尔'").fetchone()["id"]
    assert in_their_words.of_company(conn, company) == []
    assert {one.filing.kind for one in in_their_words.since_the_year(conn, company)} == {EIGHT_K}


def test_a_site_that_changed_its_pages_is_an_alarm(conn, site):
    """8-K 里一条也认不出来的是转换出错，不当成「不是大事」；最近几份都这样，要有人看。"""
    site.pages = {name: page.replace("Item ", "Section ") for name, page in site.pages.items()}
    site.crawl(conn)
    site.crawl(conn)
    report = site.crawl(conn)
    assert report.saved == [] and report.refused == [] and report.needs_a_look


def test_only_new_ones_are_translated(conn, site):
    site.crawl(conn)
    assert list_pending_english(conn, source_id=SOURCE) == [stored(conn)[f"英特尔公告（{day(SOLD)}）"]["id"]]


@pytest.fixture
def answering(monkeypatch, settings):
    """假的模型：回什么写在 replies 里，记着问了几次。"""
    replies = dict(HEADLINE)
    asked: list[str] = []

    def chat(_settings, messages, *, usage, **_options):
        asked.append(messages[1]["content"])
        usage["prompt"] = usage.get("prompt", 0) + 900
        return json.dumps(replies, ensure_ascii=False), "m"

    monkeypatch.setattr(headlines, "chat", chat)
    monkeypatch.setattr(headlines, "llm_configured", lambda _settings: True)
    monkeypatch.setattr(headlines.Settings, "from_env", staticmethod(lambda: settings))
    return replies, asked


def test_a_chinese_headline_is_added_and_survives_a_new_converter(conn, site, answering, settings, capsys):
    """标题里写着英伟达，公告还是只挂在英特尔下面；转换程序改了重转，中文标题接着用，不再问模型。"""
    site.crawl(conn)
    old = stored(conn)[f"英特尔公告（{day(OLD)}）"]["id"]
    assert headlines.main(["--dry-run"]) == 0 and answering[1] == []
    assert headlines.main(["--limit", "1"]) == 0 and len(answering[1]) == 1
    assert "写好 1 份" in capsys.readouterr().out
    title = f"英特尔公告（{day(SOLD)}，{HEADLINE['title']}）"
    row = stored(conn)[title]
    assert (row["raw_meta"]["lead"], row["raw_meta"]["headline"]) == (HEADLINE["said"], HEADLINE)
    attached = conn.execute(
        "SELECT c.name_zh FROM article_mentions m JOIN companies c ON c.id = m.company_id WHERE m.article_id = %s",
        (row["id"],)).fetchall()
    assert [one["name_zh"] for one in attached] == ["英特尔"]
    site.pages["news.htm"] = site.pages["news.htm"].replace("together", "side by side")
    report = site.crawl(conn, kind=replace(KIND, version=KIND.version + 1), redo=True)
    assert report.updated == [title] and "side by side" in stored(conn)[title]["body_md"]
    assert stored(conn)[title]["raw_meta"]["headline"] == HEADLINE
    assert [job["id"] for job in headlines.waiting(conn, 9)] == [old]

    ids = {row["name_zh"]: row["id"] for row in conn.execute("SELECT id, name_zh FROM companies").fetchall()}
    for name, code in (("英特尔", "INTC"), ("英伟达", "NVDA")):  # 收了财报的才有「财报」一页
        store(conn, "company-filings", CompanyMatcher(load_company_rows(conn)), external_id=f"{code}:FY",
              title=f"{name}2025年年度报告", body_md="## Business\n\nThe company designs processors.\n",
              published_at=datetime(2026, 1, 30, tzinfo=UTC),
              meta={"format": FORMAT, "company": name, "code": code, "market": "us", "period_end": "2025-12-31",
                    "period": "FY"})
    conn.commit()
    with TestClient(create_app(settings)) as client:
        mine, theirs = (client.get(f"/companies/{ids[name]}?tab=filings").text for name in ("英特尔", "英伟达"))
        page = client.get(f"/articles/{row['id']}").text
        found = client.get("/api/v1/search", params={"q": "英特尔 公告", "level": "passage"}).json()["passages"]
    news = mine[mine.index('id="news-h"'):]
    assert HEADLINE["title"] in news and HEADLINE["said"] in news and str(SOLD) in news and str(OLD) in news
    assert str(SOLD + timedelta(days=1)) not in news  # 香港是第二天早上收到的
    assert HEADLINE["title"] not in theirs
    assert "公司登在美国证监会的公告" in page and "逐字稿" not in page and "这件事是什么，为什么这么做？" in page
    assert [one["article_id"] for one in found[:2]] == [row["id"], old]  # 搜「某某 公告」，新的在前


def test_a_headline_with_a_made_up_number_waits_a_day(conn, site, answering, capsys):
    site.crawl(conn)
    answering[0]["title"] = "英伟达 60 亿美元入股"
    assert headlines.main(["--limit", "1"]) == 0 and len(answering[1]) == 2  # 指出毛病，重写一次
    assert "没写成 1 份" in capsys.readouterr().out
    assert f"英特尔公告（{day(SOLD)}）" in stored(conn)  # 照旧摆英文
    assert [job["title"] for job in headlines.waiting(conn, 9)] == [f"英特尔公告（{day(OLD)}）"]
    # 点名的照样重写；--show 只印不存。
    answering[0].update(HEADLINE)
    one = stored(conn)[f"英特尔公告（{day(SOLD)}）"]["id"]
    assert headlines.main(["--article-id", str(one), "--show"]) == 0
    assert HEADLINE["said"] in capsys.readouterr().out and f"英特尔公告（{day(SOLD)}）" in stored(conn)
    assert headlines.main(["--article-id", str(one)]) == 0
    assert f"英特尔公告（{day(SOLD)}，{HEADLINE['title']}）" in stored(conn)


def test_without_a_contact_address_the_american_ones_are_not_asked(conn, site, settings, monkeypatch, capsys):
    """美国证监会要自动取件的报一个联系邮箱。没设的话只跳过美股，别的照查。"""
    from researchlib import config

    seen = []
    monkeypatch.setattr(config.Settings, "from_env", staticmethod(lambda: replace(settings, sec_contact_email="")))
    monkeypatch.setattr(disclosures, "companies_to_ask", lambda *_args: [])
    monkeypatch.setattr(disclosures, "crawl",
                        lambda *_args, kinds, **_options: seen.extend(kinds) or crawl.Report("公司披露"))
    assert disclosures.main(["--list-only"]) == 0
    assert "美股的公告这次不查" in capsys.readouterr().out
    assert [kind.name for kind in seen] == [name for name in KINDS if name != EIGHT_K]
    assert disclosures.main(["--list-only", "--paper", EIGHT_K]) == 0 and len(seen) == len(KINDS) - 1
    monkeypatch.undo()
    assert disclosures.crawl(conn, SOURCE, [CHIPS], kinds=[], get=site.get, today=TODAY, pause=0).companies == 0
