"""到港交所、巨潮查财报名单：认报告期、去掉不是正文的、一期只留一份。列表是编的，不联网。"""

import json
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from researchlib.filings.notices import (
    HALF,
    HONG_KONG,
    QUARTER,
    YEAR,
    Company,
    ListingError,
    cn_period,
    hk_period,
    list_notices,
    load_companies,
)

ROOT = Path(__file__).resolve().parents[2]
TODAY = date(2026, 12, 23)
HK = Company("示例网络", "hk", "09001", "1234", date(2026, 1, 1))
CN = Company("示例酒业", "cn", "600001", "gssh0600001", date(2026, 1, 1))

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
])
def test_hong_kong_titles(title, category, expected):
    assert hk_period(title, category) == expected


@pytest.mark.parametrize("title, category", [
    ("董事會會議召開日期", "公告及通告 - [董事會召開日期]"),
    ("截至二零二六年六月三十日止六個月的中期股息", "公告及通告 - [中期業績 / 股息或分派(公告表格)]"),
    ("澄清公告 - 二零二六年中期業績", "公告及通告 - [中期業績]"),
    ("中期報告 2026", "財務報表/環境、社會及管治資料 - [中期/半年度報告]"),
    ("業績公告", ANNOUNCEMENT),  # 认不出哪一期
    ("持續關連交易", "公告及通告 - [持續關連交易]"),
])
def test_other_hong_kong_notices_are_not_filings(title, category):
    assert hk_period(title, category) is None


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


def test_company_whose_year_ends_in_march_is_not_given_calendar_quarters():
    march = Company("示例商城", "hk", "09002", "5678", date(2026, 1, 1), year_end=3)
    listing = list_notices(march, _hk_site([
        _hk_row("截至2026年3月31日止季度及2026財年業績公告", "公告及通告 - [末期業績]", "14/05/2026 18:00", "/a.pdf"),
        _hk_row("2026年九月底止季度業績", ANNOUNCEMENT, "20/11/2026 18:00", "/b.pdf"),
    ]), TODAY)
    assert [n.title for n in listing.notices] == [
        "示例商城截至2026年9月底的季度业绩公告", "示例商城截至2026年3月底的季度及2026财年业绩公告"]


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
    assert len(companies) >= 30
    assert {company.market for company in companies} == {"hk", "cn"}
    assert all(len(company.code) == (5 if company.market == "hk" else 6) for company in companies)
    assert next(company for company in companies if company.name == "阿里巴巴").year_end == 3


def test_bad_config_is_refused(tmp_path):
    path = tmp_path / "filings.yaml"
    path.write_text("since: 2026-01-01\ncompanies:\n  - {name: 甲, market: us, code: '1', org: x}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="甲"):
        load_companies(path)
    row = "  - {name: 甲, market: hk, code: '00001', org: x}\n"
    path.write_text("since: 2026-01-01\ncompanies:\n" + row * 2, encoding="utf-8")
    with pytest.raises(ValueError, match="重复"):
        load_companies(path)
