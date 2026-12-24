"""招股书、投资者问答从抓取到搜索：公告列表、PDF、转换结果都是编的，数据库是真的。"""

import json
from dataclasses import replace
from datetime import date

import pytest
from fastapi.testclient import TestClient

from researchlib.filings import NotWanted, convert, crawl, disclosures, papers
from researchlib.filings.notices import Company
from researchlib.filings.papers import KINDS, PROSPECTUS, RELATIONS
from researchlib.retrieval import search_fragments
from researchlib.sources import authored_sources, enabled_sources, load_sources
from researchlib.web.app import create_app
from researchlib.web.queries import Scope

SOURCE = "company-disclosures"
TODAY = date(2026, 12, 23)
TOYS = Company("泡泡玛特", "hk", "09992", "1000068054", date(2026, 1, 1))
BATTERY = Company("宁德时代", "cn", "300750", "GD165627", date(2026, 1, 1))
BOOK = """## 业务

### 概览

[〔第 128 页〕](https://example.org/book.pdf#page=128)

我们是潮流玩具公司，靠盲盒复购赚钱：顾客为了集齐一套会反复买，机器人商店租金低，一台几个月就回本。

### 我们的价值观

我们尊重设计师，不赚快钱，一个形象至少养三年再判断值不值得做下去。
"""
TALK = """### 经营性现金流为什么下降？

[〔第 2 页〕](https://example.org/talk.pdf#page=2)

公司把付给供应商的账期缩短到六十天以内，钱付得更早，所以经营性现金流净额下降，和销售回款没有关系。
"""


class Site:
    """假的港交所和巨潮，记着查了谁的列表、取了哪几份。"""

    def __init__(self):
        self.talks = {f"122500000{n}": f"2026年{month}月20日投资者关系活动记录表" for n, month in ((2, 10), (1, 8))}
        self.listed: list[str] = []
        self.asked: list[str] = []
        self.down = False
        self.slides: set[str] = set()
        self.broken: set[str] = set()

    def get(self, url: str, form: dict | None) -> bytes:
        if self.down:
            raise crawl.DownloadError("HTTP 503")
        if "titleSearchServlet" in url:
            self.listed.append(PROSPECTUS)
            return json.dumps({"result": json.dumps([{
                "TITLE": "全球發售", "LONG_TEXT": "上市文件 - [發售以供認購]", "DATE_TIME": "01/12/2020 06:20",
                "FILE_LINK": "/listedco/book.pdf"}])}).encode()
        if "hisAnnouncement" in url:
            self.listed.append(RELATIONS)
            return json.dumps({"announcements": [
                {"announcementTitle": title, "announcementId": number, "adjunctUrl": f"finalpage/{number}.PDF",
                 "announcementTime": 1792497600000 - 5_184_000_000 * (number == "1225000001")}
                for number, title in self.talks.items()]}).encode()
        self.asked.append(url.rsplit("/", 1)[-1])
        return b"%PDF-1.7 " + url.encode()

    def runner(self, kind: papers.Kind, payload: bytes, url: str) -> papers.Text:
        name = url.rsplit("/", 1)[-1]
        if name in self.slides:
            raise NotWanted("附的是演示稿，字散在图上")
        if name in self.broken:
            raise convert.ConvertError("转换超过 300 秒")
        body = BOOK if kind.name == PROSPECTUS else TALK.replace("第 2 页", f"第 {name[9]} 页")
        return papers.Text(body, 600, kind.lead(body))

    def crawl(self, conn, **options) -> crawl.Report:
        self.listed, self.asked = [], []
        return disclosures.crawl(
            conn, SOURCE, [TOYS, BATTERY], get=self.get, runner=self.runner, today=TODAY, pause=0,
            say=lambda _line: None, **options)


@pytest.fixture
def site(conn):
    conn.execute("DELETE FROM app_state WHERE key = %s", (disclosures.FAILURES_KEY,))
    conn.commit()
    return Site()


def _stored(conn) -> dict[str, dict]:
    rows = conn.execute("SELECT * FROM articles WHERE source_id = %s", (SOURCE,)).fetchall()
    return {row["external_id"]: row for row in rows}


def test_new_papers_are_stored_and_a_prospectus_is_looked_for_only_once(conn, site):
    report = site.crawl(conn)
    assert report.saved == [
        "泡泡玛特招股书（2020年12月）", "宁德时代投资者问答（2026年10月20日）", "宁德时代投资者问答（2026年8月20日）"]
    assert not report.needs_a_look and report.companies == 2
    book = _stored(conn)["09992:prospectus"]
    assert book["raw_meta"]["url"] == "https://www1.hkexnews.hk/listedco/book.pdf"
    assert book["raw_meta"]["paper"] == PROSPECTUS and "period_end" not in book["raw_meta"]
    assert book["raw_meta"]["lead"].startswith("我们是潮流玩具公司")
    attached = conn.execute(
        "SELECT c.name_zh, m.depth FROM article_mentions m JOIN companies c ON c.id = m.company_id"
        " WHERE m.article_id = %s", (book["id"],)).fetchall()
    assert [(row["name_zh"], row["depth"]) for row in attached] == [("泡泡玛特", "title")]
    # 没有报表，不认数。
    assert conn.execute("SELECT 1 FROM filing_ledger WHERE article_id = %s", (book["id"],)).fetchone() is None
    again = site.crawl(conn)
    assert site.listed == [RELATIONS] and site.asked == [] and again.saved == []
    site.talks["1225000003"] = "2026年10月21日投资者关系活动记录表"
    assert site.crawl(conn).saved == ["宁德时代投资者问答（2026年10月20日）"]


def test_only_the_kind_whose_converter_changed_is_converted_again(conn, site):
    site.crawl(conn)
    newer = replace(KINDS[PROSPECTUS], version=KINDS[PROSPECTUS].version + 1)
    kinds = [newer, KINDS[RELATIONS]]
    assert site.crawl(conn, kinds=kinds).updated == [] and site.asked == []  # 没写 --redo
    report = site.crawl(conn, kinds=kinds, redo=True)
    assert site.asked == ["book.pdf"] and report.unchanged == 1  # 字没变，版本记上了
    assert _stored(conn)["09992:prospectus"]["raw_meta"]["converter"] == newer.version
    assert site.crawl(conn, kinds=kinds, redo=True).unchanged == 0 and site.asked == []


def test_slides_are_put_aside_and_failures_are_tried_three_times(conn, site):
    site.slides, site.broken = {"1225000001.PDF"}, {"book.pdf"}
    first = site.crawl(conn)
    assert first.refused == ["宁德时代投资者问答（2026年8月20日）：附的是演示稿，字散在图上"]
    assert first.failed == ["泡泡玛特招股书（2020年12月）：转换超过 300 秒"] and not first.needs_a_look
    site.crawl(conn)
    assert not site.crawl(conn).needs_a_look and site.asked == ["book.pdf"]
    fourth = site.crawl(conn)
    assert (fourth.given_up, site.asked, fourth.needs_a_look) == (2, [], False)
    # 转换程序改过，以前没转成的自己再试一遍。
    site.broken = set()
    newer = replace(KINDS[PROSPECTUS], version=KINDS[PROSPECTUS].version + 1)
    assert site.crawl(conn, kinds=[newer]).saved == ["泡泡玛特招股书（2020年12月）"]
    site.slides = set()
    assert site.crawl(conn, retry_failed=True).saved == ["宁德时代投资者问答（2026年8月20日）"]


def test_a_site_that_is_down_or_looks_different_is_reported(conn, site):
    site.down = True
    report = site.crawl(conn)
    assert report.needs_a_look and report.unlisted == 2
    site.down = False
    site.talks = {f"122500000{n}": f"2026年10月{n}日投资者关系活动记录表" for n in range(1, 6)}
    site.slides = {f"{number}.PDF" for number in site.talks}
    assert not site.crawl(conn, limit=2).needs_a_look  # 还没做完，说不准
    changed = site.crawl(conn)
    assert changed.needs_a_look and changed.stuck == ["relations：最近登的 5 份一份也没收成"]


def test_they_are_found_by_what_the_company_says_and_do_not_pass_for_reports(conn, site, settings):
    site.crawl(conn)
    sources = enabled_sources(load_sources(settings.sources_path))
    assert SOURCE not in {source.id for source in authored_sources(sources)}
    scope = Scope(source_ids=[source.id for source in sources])
    found = search_fragments(conn, "泡泡玛特怎么赚钱", scope, sources)
    assert any("靠盲盒复购赚钱" in block.body for fragment in found.fragments for block in fragment.blocks)
    with TestClient(create_app(settings)) as client:
        page = client.get(f"/articles/{_stored(conn)['09992:prospectus']['id']}").text
        shelf = client.get("/filings").text
        search = client.get("/search", params={"q": "宁德时代 经营性现金流为什么下降"}).text
    assert "泡泡玛特招股书（2020年12月）" in page and "不赚快钱" in page
    assert "招股书" not in shelf.split("<main", 1)[1]
    assert "账期缩短到六十天以内" in search
