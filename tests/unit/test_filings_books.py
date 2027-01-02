"""公司的财报簿：几份财报合起来，几年的数并排。公司和数字都是编的。"""

from dataclasses import replace
from datetime import date

import pytest

from filing_samples import (
    ANNUAL,
    CN_INCOME,
    HK_INCOME,
    QUARTER,
    annual,
    chunks,
    filing,
    quarter,
    series,
)
from researchlib.filings import books, sections
from researchlib.filings.books import Filing, latest, measure, newest, period_name, yearly
from researchlib.filings.ledger import CASH, GOODS, GROSS, NET, REVENUE, YEAR, Period, Reader
from researchlib.filings.names import chinese, item
from researchlib.filings.split import BUSINESS, REGION, Part, Split

META = {"period_end": "2026-09-30", "period": "Q", "market": "hk"}
DISCUSSION = ("管理层讨论及分析 › 收入", """（截至9月30日止三个月，人民币百万元）
雨伞：2026年 700；2025年 500；同比变动 40%
雨衣：2026年 300；2025年 300；同比变动 —
雨伞的收入同比增长40%，主要由于新开了两百家店。
研发开支由人民币6,000万元增加至人民币1.2亿元，主要由于增聘了工程师。""")


def stored(title: str, meta: dict, *parts: tuple[str, str], number: int = 9) -> Filing:
    """认出来、存进库、再读出来的样子。"""
    body = measure(title, meta, chunks(*parts))
    return books._filing({
        "id": number, "title": title, "company_id": 7, "published_at": None, "created_at": None,
        "raw_meta": meta, "body": body})


def test_what_is_read_from_a_filing_comes_back_from_the_database():
    one = stored("示例雨伞2026年第三季度业绩公告", META, HK_INCOME, DISCUSSION)
    assert (one.own, one.currency) == (3, "CNY")
    assert one.cell(REVENUE, 3).value == 1e9
    assert round(one.cell(NET, 3).grew, 2) == -16.67
    assert one.margin(3) == 40
    assert one.margin(3, 1) == 45
    assert [part.name for part in one.split(BUSINESS).parts] == ["雨伞", "雨衣"]
    assert one.split(REGION) is None
    assert one.why["雨伞"].text == "主要由于新开了两百家店。"
    assert [pull.name for pull in one.pulls] == ["毛利率", "研发开支"]
    assert one.why_item["研发开支"].text == "主要由于增聘了工程师。"
    assert one.why_net is None
    assert one.places == {"discussion": 1, "split": 1, "income": 0}


def test_a_filing_that_could_not_be_read_is_empty_but_still_there():
    one = books._filing({
        "id": 9, "title": "示例雨伞2026年第三季度业绩公告", "company_id": 7, "published_at": None,
        "created_at": None, "raw_meta": META,
        "body": None})
    assert (one.own, one.spans, one.pulls, one.cell(REVENUE, 3)) == (0, (), [], None)


def test_the_growth_is_counted_from_the_two_years_in_the_same_filing():
    one = filing(1, "2026年第三季度业绩公告", date(2026, 9, 30), figures={
        REVENUE: {3: [(1e9, 1, 24.9), (8e8, 1, None)]}, NET: {3: [(1e8, 2, 30.0), (-5e7, 2, None)]}})
    assert one.cell(REVENUE, 3).grew == 25
    assert one.cell(NET, 3).grew == 30  # 去年亏着，留公司自己写的
    assert one.cell(NET, 3).last == -5e7
    assert one.cell(NET, 3, 2) is None
    assert one.cell(CASH, 3) is None


def test_a_membership_store_counts_its_margin_on_what_it_sold():
    one = filing(1, "2026财年年报", date(2026, 8, 31), "FY", market="us", figures={
        REVENUE: {12: series(1, 1020, 920)}, GOODS: {12: series(1, 1000, 900)}, GROSS: {12: series(2, 110, 99)}})
    assert (one.margin(12), one.margin(12, 1)) == (11, 11)


def test_which_months_stand_for_a_filing():
    spans = {3: series(1, 10), 9: series(1, 30), 12: series(1, 40)}
    third = filing(1, "2026年第三季度报告", date(2026, 9, 30), figures={REVENUE: spans}, market="us")
    assert (third.own, third.so_far) == (3, 9)
    year = filing(1, "2025年年度报告", date(2025, 12, 31), "FY", figures={REVENUE: spans})
    assert year.own == 12


# —— 几年并排 ——

def test_years_side_by_side():
    filings = [annual(3, 2025, (120, 100), (30, 20), gross=(60, 45)), annual(2, 2024, (99, 80), (21, 16), cash=(25,))]
    found = yearly(filings)
    assert [year.name for year in found] == ["2025年", "2024年", "2023年"]
    first, second, third = found
    assert (first.figures[REVENUE].value, round(first.figures[REVENUE].grew, 6), first.margin) == (120e8, 20, 50)
    # 2024 年的收入，两份年报写的不一样，用后发的（追溯调整过的）；同比拿当年的年报算。
    assert (second.figures[REVENUE].value, second.figures[REVENUE].article_id) == (100e8, 3)
    assert round(second.figures[REVENUE].grew, 2) == 23.75
    assert second.margin == 45
    assert second.figures[CASH].article_id == 2  # 后发的那份没写，用前一份的
    assert third.figures[REVENUE].value == 80e8


def test_years_stop_where_the_revenue_does_and_never_mix_currencies():
    assert yearly([]) == []
    assert [year.name for year in yearly([annual(3, 2025, (120, 100), (30, 20))], most=1)] == ["2025年"]
    mixed = [annual(3, 2025, (120,), (30,), currency="USD"), annual(2, 2024, (700, 600), (150, 120))]
    assert [year.name for year in yearly(mixed)] == ["2025年"]


def test_a_financial_year_that_ends_in_september():
    one = filing(1, "2026财年年报", date(2026, 9, 26), "FY", market="us", figures={
        REVENUE: {12: series(1, 416, 391)}, NET: {12: series(2, 112, 94)}})
    assert [(year.name, year.end) for year in yearly([one])] == [
        ("2026财年", date(2026, 9, 26)), ("2025财年", date(2025, 9, 26))]


def test_the_year_so_far_only_when_it_is_newer_than_the_last_annual_report():
    year = annual(1, 2025, (120, 100), (30, 20))
    third = filing(2, "2026年第三季度业绩公告", date(2026, 9, 30), figures={
        REVENUE: {3: series(1, 40, 30), 9: series(1, 100, 90)}, NET: {3: series(2, 9, 8), 9: series(2, 25, 22)}})
    found = latest([third, year])
    assert (found.name, found.months, found.figures[REVENUE].value) == ("2026年前三季度", 9, 100e8)
    assert latest([year]) is None
    assert latest([annual(3, 2026, (140, 120), (36, 30)), third, year]) is None


def test_a_year_told_in_the_fourth_quarter_results_is_a_year():
    """有的公司不另发年报公告，全年的数写在「第四季度及全年业绩公告」里；滚动十二个月的不是一年。"""
    fourth = filing(1, "2025年第四季度及全年业绩公告", date(2025, 12, 31), figures={
        REVENUE: {3: series(1, 30, 28), 12: series(1, 120, 100)}, NET: {3: series(2, 9, 8), 12: series(2, 30, 20)}})
    rolling = filing(2, "2026年第三季度报告", date(2026, 9, 30), figures={REVENUE: {12: series(1, 130, 110)}})
    assert [(year.name, year.figures[REVENUE].value) for year in yearly([rolling, fourth])] == [
        ("2025年", 120e8), ("2024年", 100e8)]
    assert latest([fourth]) is None


def test_periods_are_called_what_the_company_calls_them():
    named = {
        ("2026年中期报告", date(2026, 6, 30), "H1", 6): "2026年上半年",
        ("2026年第三季度业绩公告", date(2026, 9, 30), "Q", 3): "2026年第三季度",
        ("2026年第三季度业绩公告", date(2026, 9, 30), "Q", 9): "2026年前三季度",
        ("2025年年度报告", date(2025, 12, 31), "FY", 12): "2025年",
        ("2026财年年报", date(2026, 9, 26), "FY", 12): "2026财年",
        ("截至2026年9月底的季度业绩公告", date(2026, 9, 30), "Q", 3): "截至2026年9月底的季度",
    }
    assert {key: period_name(filing(1, *key[:3]), key[3]) for key in named} == named


def test_the_newest_filing_of_each_company():
    old, new = quarter(1, date(2026, 6, 30), (9, 8), (2, 1)), quarter(2, date(2026, 9, 30), (10, 8), (2, 1))
    assert newest([new, old]) == {7: new}


# —— 这份没写、别的几份里有的 ——

HALF = {REVENUE: {6: series(1, 60, 50)}, GROSS: {6: series(1, 30, 24)}}
THIRD = {REVENUE: {3: [(40e8, 1, 33.33)], 9: series(1, 100, 80)}, GROSS: {9: series(1, 54, 41)}}


def of_third(figures: dict, half: dict) -> Filing:
    third = filing(2, "2026年第三季度报告", date(2026, 9, 30), figures=figures, market="cn")
    return books._with_quarter(third, [third, filing(1, "2026年半年度报告", date(2026, 6, 30), "H1", figures=half)])


def test_gross_profit_of_the_third_quarter_is_nine_months_less_six():
    """单季只写了收入和同比：毛利 54 减 30，去年 41 减 24。"""
    found = of_third(THIRD, HALF)
    assert [cell[0] for cell in found.figures[GROSS][3]] == [24e8, 17e8]
    assert (found.margin(3), round(found.margin(3, 1), 1)) == (60, 56.7)


def test_nothing_is_derived_when_the_half_year_was_restated():
    assert 3 not in of_third(THIRD, HALF | {REVENUE: {6: series(1, 63, 50)}}).figures[GROSS]


def test_a_part_without_last_year_takes_it_from_last_years_filing():
    then = filing(1, "2025年半年度报告", date(2025, 6, 30), "H1", figures={REVENUE: {6: series(1, 50)}}, splits=[
        Split(BUSINESS, 6, 50e8, (Part("雨伞", 40e8, 3), Part("系列雨衣", 10e8, 3)))])
    now = filing(2, "2026年半年度报告", date(2026, 6, 30), "H1", figures={REVENUE: {6: series(1, 60, 50)}}, splits=[
        Split(BUSINESS, 6, 60e8, (Part("雨伞", 46e8, 3), Part("其他系列雨衣", 14e8, 3)))])
    assert [part.last for part in books._with_last_year(now, [now, then]).splits[0].parts] == [40e8, 10e8]
    moved = replace(then, splits=[replace(then.splits[0], whole=55e8)])  # 追溯调整过，对不上
    assert [part.last for part in books._with_last_year(now, [now, moved]).splits[0].parts] == [None, None]


# —— 名字、几节在哪 ——

def test_names_on_the_page():
    assert chinese("Online stores") == "线上自营"
    assert chinese("雨伞╱雨衣") == "雨伞/雨衣"
    assert chinese("Umbrellas") == "Umbrellas"  # 没配过的照原文
    assert item("Research and development〔研发费用〕") == "研发费用"
    assert item("其他收益╱（亏损）净额") == "其他收益"
    assert item("其他（亏损）╱收益，净额") == "其他收益"
    assert item("（亏损）╱收益净额") == "收益"
    assert item("Provision for taxes") == "所得税"


def test_where_the_statements_are():
    book = Reader(chunks(
        ("财务摘要", "收入增长25%。"), HK_INCOME, ("财务资料 › 母公司现金流量表", "略"),
        ("财务资料 › 综合现金流量表", "略"), ("财务资料 › 综合财务状况表", "略")), QUARTER)
    assert sections.find(book, []) == {"digest": 0, "income": 1, "balance": 4, "cash": 3}


def test_annual_reports_use_the_whole_year():
    """一份年报的利润表里只有一整年的：说这一期用十二个月的。"""
    body = HK_INCOME[1].replace("截至9月30日止三个月", "截至12月31日止年度")
    body = body.replace("2025年", "2024年").replace("2026年", "2025年")
    meta = {"period_end": "2025-12-31", "period": "FY", "market": "hk"}
    one = stored("示例雨伞2025年年度报告", meta, (HK_INCOME[0], body))
    assert (one.period, one.own, one.cell(REVENUE, 12).value) == (ANNUAL, 12, 1e9)


def test_the_third_quarter_report_of_a_mainland_company_explains_the_year_so_far():
    """利润表只有前三季度的，净利润没跟着收入走，讲的是前三季度。"""
    one = stored("示例雨伞2026年第三季度报告", META | {"market": "cn"}, CN_INCOME)
    assert (one.bridge.months, [pull.name for pull in one.pulls]) == (9, ["毛利率", "销售费用"])


def _net(*rows: str) -> dict:
    period = Period(date(2025, 12, 31), YEAR, "hk", 2025, 4)
    table = ("（截至12月31日止年度，人民币千元）", "收入：2025年 2,000,000；2024年 1,800,000",
             "营业成本：2025年 (900,000)；2024年 (800,000)", "毛利：2025年 1,100,000；2024年 1,000,000",
             "所得税费用：2025年 (80,000)；2024年 (60,000)", "净利润：2025年 400,000；2024年 300,000", *rows)
    return Reader([{"heading": "合并利润表", "body": "\n".join(table)}], period).ledger().figures[NET]


def test_a_minority_heading_does_not_hide_the_company_s_own_line():
    """「归属于非控制性权益的净亏损：」底下隔一行就是归公司股东的，那一行自己写全了，照收；少数股东那一行不收。"""
    found = _net("归属于非控制性权益的净亏损：", "优先股股东的净亏损：2025年 30,000；2024年 20,000",
                 "归属于示例集团股东的净利润：2025年 430,000；2024年 320,000")
    assert [cell.value for cell in found[12]] == [4.3e8, 3.2e8]
    found = _net("可赎回少数股东：", "归属于少数股东的净利润：2025年 30,000；2024年 20,000")
    assert [cell.value for cell in found[12]] == [4e8, 3e8]


def _told(heading: str, body: str, market: str = "hk", span: str = "Q"):
    end = date(2026, 9, 30) if span == "Q" else date(2026, 12, 31)
    return Reader([{"heading": heading, "body": body}], Period(end, span, market, 2026, (end.month + 2) // 3)).ledger()


def test_figures_written_only_in_sentences():
    """没有利润表的季度公告，收入和净利润从话里取：上年同期、同比、亏损都认。"""
    found = _told("财务", "2026年第三季度的收入为人民币317.0亿元，同比增长63.0%，主要得益于交付量增加。\n"
                  "2026年第三季度的本公司权益持有人应占净亏损为人民币3.9亿元，而2025年同期为盈利人民币1.3亿元。").figures
    assert found[REVENUE][3][0].value == pytest.approx(317e8) and found[REVENUE][3][0].grew == 63
    assert [cell.value for cell in found[NET][3]] == pytest.approx([-3.9e8, 1.3e8])

    book = _told("RESULTS", "• Net revenues〔收入〕 of Euro 1,896 million, up 7% versus prior year\n"
                 "• Net profit〔净利润〕 of Euro 431 million and diluted EPS at Euro 2.44", "us")
    assert (book.currency, book.figures[REVENUE][3][0].value, book.figures[REVENUE][3][0].grew) == ("EUR", 1.896e9, 7)

    year = _told(
        "2026财年摘要", "• 总收入为人民币2,749.0百万元（393.1百万美元），而2025年为人民币3,598.9百万元。", span=YEAR)
    assert [cell.value for cell in year.figures[REVENUE][12]] == pytest.approx([2.749e9, 3.5989e9])


@pytest.mark.parametrize("sentence", [
    "• 游戏及相关增值服务净收入为人民币233亿元，同比增加11.8%。",  # 一块业务的
    "非公认会计准则下归属于公司股东的净利润为人民币95亿元。",
    "2026年第二季度的收入为人民币272.9亿元。",  # 别的季度
    "2025年第三季度的收入为人民币194.5亿元。",
])
def test_sentences_about_something_else_are_left_alone(sentence):
    assert not _told("财务", sentence).figures
