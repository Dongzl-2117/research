"""到港交所、巨潮、美国证监会查财报名单：认报告期、去掉不是正文的、一期只留一份。列表是编的，不联网。"""

import json
import re
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

import sec_pages
from researchlib.company_seed import SEEDS
from researchlib.filings.notices import (
    HALF,
    HONG_KONG,
    OPEN,
    QUARTER,
    YEAR,
    Company,
    ListingError,
    _titled,
    cn_period,
    exhibit,
    hk_period,
    list_notices,
    load_companies,
    load_since,
    release_candidates,
    release_head,
    release_period,
)
from researchlib.mentions import CompanyMatcher, mentions_for_document

ROOT = Path(__file__).resolve().parents[2]
TODAY = date(2026, 12, 23)
HK = Company("示例网络", "hk", "09001", "1234", date(2026, 1, 1))
CN = Company("示例酒业", "cn", "600001", "gssh0600001", date(2026, 1, 1))
US = Company("示例电子", "us", "EXMP", "1", date(2026, 1, 1), year_end=9)
ABROAD = Company("示例商城", "us", "EXAM", "2", date(2026, 1, 1), release=r"^ex\d+_6k\.htm$")

ANNOUNCEMENT = "公告及通告 - [季度業績]"


@pytest.mark.parametrize("title, category, expected", [
    ("截至二零二六年九月三十日止三個月及九個月業績公佈", ANNOUNCEMENT, (date(2026, 9, 30), QUARTER, False)),
    ("二零二六年第三季度業績公告", ANNOUNCEMENT, (date(2026, 9, 30), QUARTER, False)),
    ("2026年首3季度業績", ANNOUNCEMENT, (date(2026, 9, 30), QUARTER, False)),
    ("2026年九月底止季度業績", ANNOUNCEMENT, (date(2026, 9, 30), QUARTER, False)),
    ("截至2025年12月31日止年度業績公告", "公告及通告 - [末期業績]", (date(2025, 12, 31), YEAR, False)),
    ("2025年第四季度及全年業績公告", ANNOUNCEMENT, (date(2025, 12, 31), QUARTER, True)),
    ("截至2026年6月30日止三個月及六個月中期業績公告", "公告及通告 - [中期業績]", (date(2026, 6, 30), HALF, True)),
    # 有的公司年中的业绩公告归在「中期/半年度报告」类下。
    ("2026年第二季度及中期業績公告", "財務報表 - [中期/半年度報告]", (date(2026, 6, 30), HALF, True)),
    ("截至2026年5月31日止年度的年度業績公告", "公告及通告 - [末期業績]", (date(2026, 5, 31), YEAR, False)),
    # 类别是公司自己选的，选错了照标题。
    ("截至2026年6月30日止六個月之中期業績公告", "公告及通告 - [末期業績]", (date(2026, 6, 30), HALF, False)),
    ("1. 截至2026年6月30日止六個月之中期業績公告 2. 有關行動計劃實施情況", "公告及通告 - [中期業績]",
     (date(2026, 6, 30), HALF, False)),
    # 业绩公告后面带着另一件事的补充公告：它本身还是业绩公告。
    ("截至2026年6月30日止六個月之中期業績公告及授出獎勵之補充公告", "公告及通告 - [中期業績]",
     (date(2026, 6, 30), HALF, False)),
])
def test_hong_kong_titles(title, category, expected):
    assert hk_period(title, category, TODAY) == expected


@pytest.mark.parametrize("title, kind, published, expected", [
    ("二零二六/二七年財政年度中期業績公佈", "中期業績", date(2026, 11, 19), (date(2026, 9, 30), HALF, False)),
    ("二零二六/ 二七年財政年度第一季業績公佈", "季度業績", date(2026, 8, 13), (date(2026, 6, 30), QUARTER, False)),
    ("二零二五/二六年財政年度第三季業績公佈", "季度業績", date(2026, 2, 12), (date(2025, 12, 31), QUARTER, False)),
    ("二零二五/ 二六年財政年度全年業績公佈", "末期業績", date(2026, 5, 22), (date(2026, 3, 31), YEAR, False)),
    ("二零二一/二二年財政年度全年業績公佈", "末期業績", date(2026, 5, 22), None),  # 财年和发布时间对不上
])
def test_a_title_that_names_only_the_fiscal_year_is_dated_by_when_it_came_out(title, kind, published, expected):
    assert hk_period(title, f"公告及通告 - [{kind}]", published) == expected


@pytest.mark.parametrize("title, category", [
    ("董事會會議召開日期", "公告及通告 - [董事會召開日期]"),
    ("截至二零二六年六月三十日止六個月的中期股息", "公告及通告 - [中期業績 / 股息或分派(公告表格)]"),
    ("澄清公告 - 二零二六年中期業績", "公告及通告 - [中期業績]"),
    ("中期報告 2026", "財務報表/環境、社會及管治資料 - [中期/半年度報告]"),
    ("有關2025年年報之補充公告", "公告及通告 - [末期業績 / 股份計劃]"),
    ("截至二零二五年十二月三十一日止年度的年報 之補充資料", "公告及通告 - [末期業績]"),
    ("截至2025年12月31日止年度業績公告之澄清公告", "公告及通告 - [末期業績]"),
    ("業績公告", ANNOUNCEMENT),  # 认不出哪一期
    ("持續關連交易", "公告及通告 - [持續關連交易]"),
])
def test_other_hong_kong_notices_are_not_filings(title, category):
    assert hk_period(title, category, TODAY) is None


@pytest.mark.parametrize("title, expected", [
    ("示例酒业2025年年度报告", (date(2025, 12, 31), YEAR, False)),
    ("2026年半年度报告", (date(2026, 6, 30), HALF, False)),
    ("2026年第三季度报告", (date(2026, 9, 30), QUARTER, False)),
    ("2026年一季度报告全文", (date(2026, 3, 31), QUARTER, False)),
    ("2026年第一季度报告正文", (date(2026, 3, 31), QUARTER, True)),
    ("2025年年度报告（更正后）", (date(2025, 12, 31), YEAR, False)),
    ("2025年年度报告摘要", None),
    ("2025年年度报告（英文版）", None),
    ("港股公告：2025年年报", None),
    ("关于2025年年度报告的更正公告", None),
    ("2025年度审计报告", None),
])
def test_mainland_titles(title, expected):
    assert cn_period(title) == expected


def _hk_row(title: str, category: str, at: str, link: str) -> dict:
    return {"TITLE": title, "LONG_TEXT": category, "DATE_TIME": at, "FILE_LINK": link}


def _hk_site(rows: list[dict], seen: list[str] | None = None):
    def get(url: str, form: dict | None) -> bytes:
        assert form is None and url.startswith("https://www1.hkexnews.hk/")
        if seen is not None:
            seen.append(url)
        return json.dumps({"result": json.dumps(rows if "t1code=10000" in url else [])}).encode()
    return get


def test_what_was_filed_under_an_older_code_is_listed_too():
    """有赞从创业板转到主板，换了代码：旧代码的公告要按「已经摘掉的」查。"""
    seen: list[str] = []
    moved = replace(HK, before="567")
    rows = [_hk_row("二零二六年第三季度業績公告", ANNOUNCEMENT, "18/11/2026 16:30", "/listedco/gem/a.pdf")]

    def get(url: str, form: dict | None) -> bytes:
        return _hk_site(rows if "stockId=567" in url else [], seen)(url, form)
    assert [n.external_id for n in list_notices(moved, get, TODAY).notices] == ["09001:2026-09-30:Q"]
    assert [("stockId=567" in url, "category=1&" in url) for url in seen] == [(False, False)] * 2 + [(True, True)] * 2


def test_hong_kong_listing_keeps_the_last_version_of_each_period():
    seen: list[str] = []
    listing = list_notices(HK, _hk_site([
        _hk_row("二零二六年第三季度業績公告", ANNOUNCEMENT, "18/11/2026 16:30", "/listedco/a.pdf"),
        _hk_row("二零二六年第三季度業績公告（修訂版）", ANNOUNCEMENT, "19/11/2026 08:00", "/listedco/b.pdf"),
        _hk_row("截至二零二六年六月三十日止六個月中期業績公告", "[中期業績]", "20/08/2026 12:01", "/listedco/c.pdf"),
        _hk_row("董事會會議召開日期", "公告及通告 - [董事會召開日期]", "01/08/2026 12:00", "/listedco/d.pdf"),
        _hk_row("季度業績", ANNOUNCEMENT, "02/05/2026 12:00", "/listedco/e.pdf"),
        _hk_row("二零二六年第一季度業績公告", ANNOUNCEMENT, "03/05/2026 12:00", "/listedco/f.htm"),
    ], seen), TODAY)
    assert [(n.external_id, n.title, n.url) for n in listing.notices] == [
        ("09001:2026-09-30:Q", "示例网络2026年第三季度业绩公告", "https://www1.hkexnews.hk/listedco/b.pdf"),
        ("09001:2026-06-30:H1", "示例网络2026年中期业绩公告", "https://www1.hkexnews.hk/listedco/c.pdf"),
    ]
    assert listing.notices[0].published_at == datetime(2026, 11, 19, 8, 0, tzinfo=HONG_KONG)
    assert listing.notices[0].official_title == "二零二六年第三季度業績公告（修訂版）"
    assert listing.unknown == ["季度業績", "二零二六年第一季度業績公告（不是 PDF）"]
    assert all("stockId=1234" in url and "fromDate=20260101" in url and "toDate=20261223" in url for url in seen)
    assert len(seen) == 2


def test_a_cancelled_notice_gives_way_to_the_one_that_replaced_it():
    listing = list_notices(HK, _hk_site([
        _hk_row("截至二零二六年六月三十日止六個月業績公告", "公告及通告 - [中期業績]",
                "20/08/2026 12:05", "/listedco/b.pdf"),
        _hk_row("截至二零二六年六月三十日止年度業績公告", "(取消 - 標題已被取代及更換) 公告及通告 - [末期業績]",
                "20/08/2026 12:01", "/listedco/a.pdf"),
    ]), TODAY)
    assert [n.external_id for n in listing.notices] == ["09001:2026-06-30:H1"]
    assert listing.unknown == []


def test_company_whose_year_ends_in_march_is_not_given_calendar_quarters():
    march = Company("示例商城", "hk", "09002", "5678", date(2026, 1, 1), year_end=3)
    listing = list_notices(march, _hk_site([
        _hk_row("截至2026年3月31日止季度及2026財年業績公告", "公告及通告 - [末期業績]", "14/05/2026 18:00", "/a.pdf"),
        _hk_row("2026年九月底止季度業績", ANNOUNCEMENT, "20/11/2026 18:00", "/b.pdf"),
    ]), TODAY)
    assert [n.title for n in listing.notices] == [
        "示例商城截至2026年9月底的季度业绩公告", "示例商城截至2026年3月底的季度及2026财年业绩公告"]


def test_a_year_can_end_in_any_month():
    """新东方的财年 5 月底结束，每一季都不落在 3、6、9、12 月。"""
    rows = [
        _hk_row("截至2026年5月31日止年度的年度業績公告", "公告及通告 - [末期業績]", "21/08/2026 19:49", "/a.pdf"),
        _hk_row("截至2026年8月31日止第一季度的業績公告", ANNOUNCEMENT, "28/10/2026 18:00", "/b.pdf"),
        _hk_row("截至2025年11月30日止六個月的中期業績公告", "公告及通告 - [中期業績]", "28/01/2026 17:51", "/c.pdf"),
    ]
    may = Company("示例教育", "hk", "09003", "5679", date(2026, 1, 1), year_end=5)
    titles = [f"示例教育{label}业绩公告" for label in ("截至2026年8月底的季度", "2026财年", "截至2025年11月底的半年")]
    assert [n.title for n in list_notices(may, _hk_site(rows), TODAY).notices] == titles
    # 还不知道它的财年几月结束时，也写不出「5 月是第几季度」这种错的
    unknown = Company("示例教育", "hk", "09003", "5679", date(2026, 1, 1))
    assert [n.title for n in list_notices(unknown, _hk_site(rows), TODAY).notices] == titles


def _cn_site(pages: list[list[dict]]):
    def get(url: str, form: dict | None) -> bytes:
        assert url.startswith("https://www.cninfo.com.cn/") and form["stock"].startswith("600001,")
        number = int(form["pageNum"])
        return json.dumps({"announcements": pages[number - 1] if number <= len(pages) else None}).encode()
    return get


def _cn_row(title: str, link: str, at: datetime) -> dict:
    return {"announcementTitle": title, "adjunctUrl": link, "announcementTime": at.timestamp() * 1000}


def test_mainland_listing_prefers_the_full_text_and_reads_every_page():
    # 巨潮的时间是当天零点（北京时间）。
    april, october = datetime(2026, 4, 27, 16, tzinfo=UTC), datetime(2026, 10, 28, 16, tzinfo=UTC)
    filler = [_cn_row("2026年第一季度报告摘要", f"x{i}.PDF", april) for i in range(28)]
    listing = list_notices(CN, _cn_site([
        [_cn_row("2026年第三季度报告", "finalpage/q3.PDF", october),
         _cn_row("2026年第一季度报告正文", "finalpage/short.PDF", october), *filler],
        [_cn_row("2026年第一季度报告全文", "finalpage/full.PDF", april),
         _cn_row("示例酒业<em>2025年年度报告</em>", "finalpage/y.PDF", april)],
    ]), TODAY)
    assert {(n.external_id, n.title, n.url.rsplit("/", 1)[-1]) for n in listing.notices} == {
        ("600001:2026-09-30:Q", "示例酒业2026年第三季度报告", "q3.PDF"),
        ("600001:2026-03-31:Q", "示例酒业2026年第一季度报告", "full.PDF"),
        ("600001:2025-12-31:FY", "示例酒业2025年年度报告", "y.PDF"),
    }
    assert listing.notices[0].external_id == "600001:2026-09-30:Q"
    assert all(n.url.startswith("https://static.cninfo.com.cn/finalpage/") for n in listing.notices)


# ---- 美国证监会 ----------------------------------------------------------------------------


def _directory(company: Company, *rows: dict, older: dict[str, list[dict]] | None = None):
    def get(url: str, form: dict | None) -> bytes:
        assert form is None and url.startswith("https://data.sec.gov/submissions/")
        name = url.rsplit("/", 1)[-1]
        if name == f"CIK{int(company.org):010d}.json":
            return sec_pages.directory(list(rows), older=tuple(older or {}))
        page = json.loads(sec_pages.directory((older or {})[name]))
        return json.dumps(page["filings"]["recent"]).encode()  # 更早的几页没有外面那一层
    return get


def test_american_reports_are_named_by_the_companys_own_fiscal_year():
    filed = sec_pages.filed
    listing = list_notices(US, _directory(
        US, filed("10-K", "2026-09-26", "2026-10-30", "exmp-20260926.htm", number=9),
        filed("4", "2026-10-15", "2026-10-17", "form4.xml", number=8),
        filed("8-K", "2026-07-30", "2026-07-30", "exmp-8k.htm", number=7),
        filed("10-Q", "2026-06-27", "2026-07-31", "exmp-20260627.htm", number=6),
        filed("10-K/A", "2025-09-27", "2026-01-20", "exmp-10ka.htm", number=5),
        older={"CIK0000000001-submissions-001.json": [
            filed("10-Q", "2025-12-27", "2026-01-30", "exmp-20251227.htm", number=4),
            filed("10-K", "2025-09-27", "2025-10-31", "exmp-20250927.htm", number=3)]},
    ), TODAY)
    assert [(n.external_id, n.title, n.whole) for n in listing.notices] == [
        ("EXMP:2026-09-26:FY", "示例电子2026财年年度报告（截至2026年9月）", False),
        ("EXMP:2026-06-27:Q", "示例电子2026财年第三季度报告（截至2026年6月）", False),
        ("EXMP:2025-12-27:Q", "示例电子2026财年第一季度报告（截至2025年12月）", False),
    ]
    assert listing.notices[0].url == (
        "https://www.sec.gov/Archives/edgar/data/1/000000000126000009/exmp-20260926.htm")
    assert listing.notices[0].published_at == datetime(2026, 10, 30, 20, 5, tzinfo=UTC)
    assert listing.unknown == [] and listing.notices[0].index == ""


def test_a_quarter_that_ends_in_the_first_days_of_a_month_belongs_to_the_month_before():
    company = Company("示例饮料", "us", "EXDR", "3", date(2026, 1, 1))
    listing = list_notices(company, _directory(
        company, sec_pages.filed("10-Q", "2026-10-02", "2026-10-28", "exdr.htm")), TODAY)
    assert listing.notices[0].title == "示例饮料2026年第三季度报告"


def test_foreign_companies_have_quarterly_releases_instead():
    """6-K 什么都报：只要主文件名字对、又够大的。目录里写着季末的用它，写的是发布日的取发布前最近的一个季末。"""
    filed = sec_pages.filed
    listing = list_notices(ABROAD, _directory(
        ABROAD, filed("6-K", "2026-11-19", "2026-11-19", "ex7_6k.htm", number=7),
        filed("6-K", "2026-11-12", "2026-11-12", "ex6_6k.htm", size=40_000, number=6),
        filed("6-K", "2026-10-09", "2026-10-09", "notice.htm", number=5),
        filed("6-K", "2026-06-30", "2026-08-25", "ex4_6k.htm", number=4),
        filed("20-F", "2025-12-31", "2026-04-16", "ex-20251231.htm", number=3),
        filed("6-K", "2026-03-18", "2026-03-18", "ex2_6k.htm", number=2),
    ), TODAY)
    assert [(n.external_id, n.title, n.whole) for n in listing.notices] == [
        ("EXAM:2026-09-30:Q", "示例商城2026年第三季度业绩公告", True),
        ("EXAM:2026-06-30:Q", "示例商城2026年第二季度业绩公告", True),
        ("EXAM:2025-12-31:FY", "示例商城2025年年度报告", False),
        ("EXAM:2025-12-31:Q", "示例商城2025年第四季度及全年业绩公告", True),
    ]
    assert listing.notices[0].index == (
        "https://www.sec.gov/Archives/edgar/data/2/000000000126000007/0000000001-26-000007-index.htm")


@pytest.mark.parametrize("text, expected", [
    ("Example Holdings Announces Third Quarter 2026 Unaudited Financial Results", date(2026, 9, 30)),
    ("Announces Fourth Quarter 2025 and Fiscal Year 2025 Unaudited Financial Results", date(2025, 12, 31)),
    ("Announces Fourth Quarter and Fiscal Year 2025 Unaudited Financial Results", date(2025, 12, 31)),
    ("reports €7.5 billion total net sales in Q3 2026", date(2026, 9, 30)),
    ("3Q26 Quarterly Management Report", date(2026, 9, 30)),
    ("results for the first quarter of 2026", date(2026, 3, 31)),
    ("announced revenue for the third quarter ended September 30, 2026", date(2026, 9, 30)),
    ("reports €9.7 billion of 2025 fourth-quarter net sales", date(2025, 12, 31)),
    # 财年不按日历年走的写着截至哪天；表里去年同期排在前面
    ("Results for the Second Fiscal Quarter Ended August 31, 2026 (second quarter of 2027)", date(2026, 8, 31)),
    ("For the nine months ended September 27, 2025, and nine months ended October 2, 2026", date(2026, 9, 30)),
    ("the quarter ended soon after", None),
    ("Notice of Annual General Meeting", None),
])
def test_the_quarter_a_release_says_it_is_about(text, expected):
    assert release_period(text) == expected


@pytest.mark.parametrize(("lines", "expected"), [
    # 只写着截至哪天的：几个日期取最晚的，去年同期常排在前面。
    (["Interim report", "For the three and nine-month periods ended 30 September 2025 and three and nine-month periods "
      "ended 30 September 2026"], (date(2026, 9, 30), False)),
    (["Results for the half-year ended 30 June 2026"], (date(2026, 6, 30), False)),
    (["Example plc reports results for the Second Fiscal Quarter Ended August 31, 2026"], (date(2026, 8, 31), True)),
    (["Example plc", "Announces 3Q26 net income of $312 million"], (date(2026, 9, 30), True)),
    # 英国公司每份 6-K 的封面上都写着「for the period ended」，回购公告也一样。
    (["Report of Foreign Private Issuer", "for the period ended 30 November 2026", "Transaction in Own Shares"],
     (None, False)),
])
def test_what_the_first_lines_of_a_6k_say(lines, expected):
    body = "".join(f"<p>{line}</p>" for line in lines)
    page = f"<html><head><title>Q1 2026</title><style>.q2 {{}}</style></head><body>{body}</body></html>"
    assert release_head(page.encode()) == expected


def test_a_press_release_is_known_by_its_first_lines():
    assert release_head(sec_pages.release()) == (date(2026, 9, 30), True)


def test_which_6ks_are_worth_opening():
    """没有季报、文件名又看不出是哪份的外国公司：近四个月里够大的网页，新的在前。"""
    rows = [
        sec_pages.filed("6-K", "2026-11-19", "2026-11-19", "results.htm", number=5),
        sec_pages.filed("6-K", "2026-12-10", "2026-12-10", "later.htm", size=70_000, number=6),
        sec_pages.filed("6-K", "2026-12-01", "2026-12-01", "vote.htm", size=20_000, number=7),
        sec_pages.filed("6-K", "2026-07-20", "2026-07-20", "older.htm", number=3),
        sec_pages.filed("20-F", "2025-12-31", "2026-11-01", "annual.htm", number=4),
        sec_pages.filed("6-K", "2026-11-20", "2026-11-20", "slides.pdf", number=8),
    ]
    company = replace(ABROAD, release=OPEN)
    found = release_candidates(company, lambda _url, _form: sec_pages.directory(rows), TODAY)
    assert [notice.url.rsplit("/", 1)[-1] for notice in found] == ["later.htm", "results.htm"]
    # 每天列名单时，6-K 一份都不认；写了文件名的（拼多多）照文件名认。
    listed = list_notices(company, lambda _url, _form: sec_pages.directory(rows), TODAY)
    assert [notice.span for notice in listed.notices] == [YEAR]


def test_the_release_is_exhibit_99_1():
    base = "https://www.sec.gov/Archives/edgar/data/2/000000000126000007/0000000001-26-000007-index.htm"
    rows = [("ex7_6k.htm", "6-K"), ("ex7_ex99-1.htm", "EX-99.1"), ("ex7_ex99-2.htm", "EX-99.2")]
    assert exhibit(sec_pages.exhibits(*rows), base) == "https://www.sec.gov/Archives/edgar/data/1/x/ex7_ex99-1.htm"
    assert exhibit(sec_pages.exhibits(rows[0]), base) == ""  # 有的公司季报就写在主文件里
    # 99.1 只有几句话（宣布派息），报告在后面的附件里：取最大的那个。
    short = [("ex7_ex99-1.htm", "EX-99.1", 9_000), ("ex7_ex99-2.htm", "EX-99.2", 900_000),
             ("ex7_ex99-3.htm", "EX-99.3", 50_000)]
    assert exhibit(sec_pages.exhibits(rows[0], *short), base).endswith("/ex7_ex99-2.htm")
    assert exhibit(sec_pages.exhibits(rows[0], short[0]), base).endswith("/ex7_ex99-1.htm")
    with pytest.raises(ListingError):
        exhibit(b"<html>busy</html>", base)


@pytest.mark.parametrize("payload", [b"<html>busy</html>", b"[]", b'{"filings": {"recent": {"form": ["10-K"]}}}'])
def test_a_page_that_is_not_the_directory_is_an_error(payload):
    with pytest.raises(ListingError):
        list_notices(US, lambda url, form: payload, TODAY)


@pytest.mark.parametrize("payload", [b"<html>busy</html>", b'{"result": "not json"}', b'{"result": [1, 2]}', b"[]"])
def test_a_page_that_is_not_the_listing_is_an_error_not_an_empty_list(payload):
    with pytest.raises(ListingError):
        list_notices(HK, lambda url, form: payload, TODAY)


def test_an_empty_listing_is_fine():
    assert list_notices(HK, lambda url, form: b'{"result": "[]"}', TODAY).notices == []
    assert list_notices(CN, lambda url, form: b'{"announcements": null}', TODAY).notices == []


# ---- 要抓哪些公司 ----------------------------------------------------------------------------


def test_companies_in_the_config_are_all_readable():
    companies = load_companies(ROOT / "config" / "filings.yaml")
    assert len(companies) >= 60
    codes = {"hk": r"\d{5}", "cn": r"\d{6}", "us": r"[A-Z.]{1,5}"}
    assert all(re.fullmatch(codes[company.market], company.code) for company in companies)
    assert next(company for company in companies if company.name == "阿里巴巴").year_end == 3
    assert {company.name for company in companies if company.release} == {
        "拼多多", "台积电", "阿斯麦", "Spotify", "Arm", "唯品会", "瑞幸咖啡", "霸王茶姬", "亚朵", "逸仙电商", "法拉利",
    }


def test_every_filing_lands_on_its_own_company_page():
    """标题里的公司名要认得出来，不然财报挂不到公司页。"""
    seeds = [{**seed._asdict(), "id": number} for number, seed in enumerate(SEEDS)]
    matcher, names = CompanyMatcher(seeds), {row["id"]: row["name_zh"] for row in seeds}
    for company in load_companies(ROOT / "config" / "filings.yaml"):
        title = _titled(company, "2026年中期业绩公告")
        if company.market == "us":
            row = sec_pages.filed("10-K", "2026-09-30", "2026-10-30", "x.htm")
            title = list_notices(company, _directory(company, row), TODAY).notices[0].title
        found = mentions_for_document(matcher, title, "Net sales increased 5%.")
        assert [(names[number], depth) for number, depth, _times in found] == [(company.name, "title")]


def test_bad_config_is_refused(tmp_path):
    path = tmp_path / "filings.yaml"
    path.write_text("since: 2026-01-01\ncompanies:\n  - {name: 甲, market: jp, code: '1', org: x}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="甲"):
        load_companies(path)
    row = "  - {name: 甲, market: hk, code: '00001', org: x}\n"
    path.write_text("since: 2026-01-01\ncompanies:\n" + row * 2, encoding="utf-8")
    with pytest.raises(ValueError, match="重复"):
        load_companies(path)


def test_annual_reports_go_back_further_than_the_quarters(tmp_path):
    path = tmp_path / "filings.yaml"
    path.write_text(
        "since: 2021-01-01\nquarters_since: 2026-01-01\ncompanies:\n"
        "  - {name: 甲, market: hk, code: '00001', org: '1'}\n"
        "  - {name: 乙, market: hk, code: '00002', org: '2', quarters_since: 2021-01-01}\n", encoding="utf-8")
    recent, every = load_companies(path)
    assert load_since(path) == (date(2021, 1, 1), date(2026, 1, 1))
    site = _hk_site([
        _hk_row("2026年中期業績公告", "中期業績", "20/08/2026 16:30", "/a.pdf"),
        _hk_row("2025年中期業績公告", "中期業績", "20/08/2025 16:30", "/b.pdf"),
        _hk_row("2022年度業績公告", "末期業績", "20/03/2023 16:30", "/c.pdf"),
    ])
    years = ["甲2026年中期业绩公告", "甲2022年全年业绩公告"]
    assert [notice.title for notice in list_notices(recent, site, TODAY).notices] == years
    assert len(list_notices(every, site, TODAY).notices) == 3


def test_a_year_told_only_in_the_fourth_quarter_results_goes_back_as_far_as_the_annual_reports():
    company = replace(HK, since=date(2021, 1, 1), quarters=date(2026, 1, 1))
    site = _hk_site([
        _hk_row("2023年第四季度及全年業績公告", "季度業績", "20/03/2024 16:30", "/a.pdf"),
        _hk_row("2023年第三季度業績公告", "季度業績", "20/11/2023 16:30", "/b.pdf"),
        _hk_row("2022年第四季度及全年業績公告", "季度業績", "20/03/2023 16:30", "/c.pdf"),
        _hk_row("2022年度業績公告", "末期業績", "20/03/2023 16:30", "/d.pdf"),
    ])
    assert [notice.url.rsplit("/", 1)[1] for notice in list_notices(company, site, TODAY).notices] == ["a.pdf", "d.pdf"]
