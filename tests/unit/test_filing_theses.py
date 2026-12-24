"""论点下面配的那一行财报：说到哪块业务、哪样数才配，拿不准的不配。公司和数字都是编的。"""

from dataclasses import replace
from datetime import date

import pytest

from filing_samples import annual, filing, quarter, regions, series, split
from researchlib.filings.causes import Why
from researchlib.filings.ledger import CAPEX, GROSS, NET, REVENUE
from researchlib.web.filing_theses import match

LINES = split(("雨伞", 6, 5), ("云服务", 2, 1), ("营销服务", 1.5, 1.2), ("其他", 0.5, 0.4))
PLACES = regions(("中国内地", 6, 6), ("欧洲", 3, 2), ("其他国家", 1, 0.5))
YEARS = [
    annual(3, 2025, (120, 100), (30, 20), gross=(60, 45), cash=(40, 30)),
    annual(2, 2024, (100, 80), (20, 16), gross=(45, 34), cash=(30, 22)),
    annual(1, 2023, (80, 70), (16, 15), gross=(34, 30), cash=(22, 20))]


def third(**more):
    more = {"splits": [LINES, PLACES]} | more
    return quarter(5, date(2026, 9, 30), (10, 8), (1.5, 1.8), **more)


def line(title: str, judgment: str = "", filings=None, company: str = "示例雨伞") -> str:
    thesis = {"title": title, "judgment": judgment}
    match([thesis], [third(), *YEARS] if filings is None else filings, company)
    return thesis.get("filing", {}).get("text", "")


@pytest.mark.parametrize(("title", "text"), [
    ("雨伞业务见顶", "雨伞占收入 60%，同比 +20%"),
    ("云业务是增长最快的主业", "云服务占收入 20%，同比 +100%"),
    ("广告是最赚钱的业务", "营销服务占收入 15%，同比 +25%"),  # 财报里叫营销服务
    ("出海打开空间", "海外占收入 40%，同比 +60%"),
    ("收入过度依赖单一品类", "雨伞占收入 60%，同比 +20%"),
    ("提价权最强", "毛利率 2023年 42.5% → 2024年 45.0% → 2025年 50.0%"),
    ("净利润增长靠降本", "净利润同比 2023年 +6.7% → 2024年 +25% → 2025年 +50% → 2026年第三季度 −17%"),
    ("缺钱，迟早要融资", "经营现金流 2023年 22.0 → 2024年 30.0 → 2025年 40.0 亿元"),
])
def test_a_thesis_gets_the_figure_it_talks_about(title, text):
    assert line(title) == text


@pytest.mark.parametrize("title", [
    "管理层值得信任", "门店服务体验好", "智能产品布局", "全球品牌投资", "现金流可测", "其他业务待观察",
])
def test_words_every_company_uses_match_nothing(title):
    assert line(title, filings=[third()]) == ""


def test_the_name_of_the_company_itself_does_not_count():
    """「京东物流」里的「京东」哪条都有。"""
    own = third(splits=[split(("示例物流", 6, 5), ("示例零售", 4, 3))])
    assert line("示例的护城河在品牌", filings=[own], company="示例") == ""
    assert line("物流成本压不下来", filings=[own], company="示例") == "示例物流占收入 60%，同比 +20%"


def test_the_judgment_is_read_only_when_the_title_is_about_the_whole_company():
    assert line("护城河稳固", "靠提价权维持毛利率").startswith("毛利率 ")
    assert line("组织文化", "靠提价权维持毛利率") == ""


def test_one_line_of_business_is_not_measured_by_the_whole_company():
    """「直播电商增长乏力」：拿整家公司的收入对不上它。"""
    assert line("增长乏力") != ""
    assert line("直播电商增长乏力") == ""


def test_the_worst_is_over_is_checked_by_single_quarters():
    ends = (date(2025, 12, 31), date(2026, 3, 31), date(2026, 6, 30))
    before = [
        quarter(n, end, (sold, 10), (1, 1)) for n, end, sold in zip((9, 8, 7), ends, (11.2, 11.1, 10.8), strict=True)]
    assert line("基本面见底逐季改善", filings=[third(), *before]) == (
        "收入同比 2025年第四季度 +12% → 2026年第一季度 +11% → 2026年第二季度 +8.0% → 2026年第三季度 +25%")


def test_losses_are_shown_as_amounts():
    years = [annual(3, 2025, (120, 100), (-5, -20)), annual(2, 2024, (100, 80), (-20, -30))]
    assert line("扭亏在望", filings=years) == "净利润 2023年 −30.0 → 2024年 −20.0 → 2025年 −5.0 亿元"


def test_cash_is_what_is_left_after_capital_spending():
    years = [replace(one, figures={**one.figures, CAPEX: {12: series(5, 10, 10)}}) for one in YEARS]
    assert line("自由现金流充沛", filings=years) == (
        "经营现金流减资本开支 2023年 12.0 → 2024年 20.0 → 2025年 30.0 亿元")


def test_a_foreign_company_and_china():
    foreign = quarter(5, date(2026, 9, 30), (10, 8), (1.5, 1.8), currency="USD", market="us", splits=[
        regions(("United States", 7, 6), ("Greater China", 2, 2.5), ("Europe", 1, 1))])
    assert line("中国市场品牌稀释", filings=[foreign]) == "大中华区占收入 20%，同比 −20%"
    assert line("中国市场品牌稀释", filings=[third()]) == ""  # 本来就是中国公司


def test_a_part_that_vanished_without_a_word_is_left_out():
    """星巴克中国 −44%：店转成了合资，收入改了记法。"""
    gone = split(("雨伞", 6, 12), ("雨衣", 4, 3))
    assert line("雨伞业务见顶", filings=[third(splits=[gone])]) == ""
    told = third(splits=[gone], why={"雨伞": Why(3, "主要由于退出了两个国家。")})
    assert line("雨伞业务见顶", filings=[told]) == "雨伞占收入 60%，同比 −50%"


def test_parts_that_mostly_sell_to_each_other_show_the_amount():
    inside = split(("雨伞", 8, 7), ("伞骨代工", 5, 4), ("分部间抵销", -3, -3))
    assert line("代工亏损拖累", filings=[third(splits=[inside])]) == (
        "伞骨代工收入 5.00 亿元（含卖给自家别的部门的），同比 +25%")


def test_one_figure_is_used_once_and_the_title_comes_first():
    theses = [{"title": "护城河稳固", "judgment": "毛利率高"}, {"title": "提价权最强", "judgment": ""}]
    match(theses, YEARS, "示例雨伞")
    assert "filing" not in theses[0]
    assert theses[1]["filing"]["text"].startswith("毛利率 ")


def test_no_filings_no_line():
    assert line("提价权最强", filings=[]) == ""
    only = filing(1, "2025年年度报告", date(2025, 12, 31), "FY", figures={
        REVENUE: {12: series(1, 10)}, GROSS: {12: series(1, 4)}, NET: {12: series(1, 1)}})
    assert line("提价权最强", filings=[only]) == ""  # 只有一年的，看不出变化
