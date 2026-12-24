"""公司的钱从哪几块来：几行加起来正好是收入的那张表。公司和数字都是编的。"""

from datetime import date

from filing_samples import CN_INCOME, HK_INCOME, QUARTER, reader
from researchlib.filings import split
from researchlib.filings.ledger import Period
from researchlib.filings.split import BUSINESS, REGION


def read(period, *parts) -> dict[str, dict[str, tuple]]:
    """{按什么分: {哪一块: （这一期, 上年同期, 同比, 毛利率）}}，百万元。"""
    book = reader(period, *parts)
    return {
        one.by: {
            part.name: (round(part.value / 1e6), part.last and round(part.last / 1e6),
                        part.grew and round(part.grew, 1), part.margin)
            for part in one.parts}
        for one in split.read(book, book.ledger())}


def table(*rows: str, heading: str = "管理层讨论 › 收入") -> tuple:
    return heading, "\n".join(("（截至9月30日止三个月，人民币百万元）", *rows))


def test_rows_that_add_up_to_revenue():
    found = read(QUARTER, HK_INCOME, table(
        "雨伞：2026年 700；2025年 500；同比变动 40%", "雨衣：2026年 250；2025年 250；同比变动 —",
        "其他：2026年 50；2025年 50；同比变动 —", "收入总额：2026年 1,000；2025年 800；同比变动 25%"))
    assert found == {BUSINESS: {
        "雨伞": (700, 500, 40.0, None), "雨衣": (250, 250, 0.0, None), "其他": (50, 50, 0.0, None)}}


def test_costs_that_happen_to_add_up_are_not_revenue():
    assert read(QUARTER, HK_INCOME, table(
        "员工成本：2026年 600；2025年 500", "折旧费用：2026年 400；2025年 300")) == {}


def test_products_beat_a_split_into_goods_and_services():
    goods = table("商品收入：2026年 900；2025年 700", "服务收入：2026年 100；2025年 100")
    lines = table("雨伞：2026年 700；2025年 500", "雨衣：2026年 300；2025年 300", heading="附注 › 收入")
    assert list(read(QUARTER, HK_INCOME, goods, lines)[BUSINESS]) == ["雨伞", "雨衣"]


def test_brands_beat_shoes_and_clothes():
    kinds = table("鞋类：2026年 613；2025年 500", "服装：2026年 338；2025年 260", "配饰：2026年 49；2025年 40")
    brands = table(
        "晴天：2026年 571；2025年 560", "阵雨：2026年 292；2025年 200", "所有其他品牌：2026年 137；2025年 40",
        heading="收入概况")
    assert list(read(QUARTER, HK_INCOME, kinds, brands)[BUSINESS]) == ["晴天", "阵雨", "所有其他品牌"]
    assert list(read(QUARTER, HK_INCOME, kinds)[BUSINESS]) == ["鞋类", "服装", "配饰"]


def test_places_are_told_from_businesses():
    found = read(QUARTER, HK_INCOME, table(
        "雨伞：2026年 700；2025年 500", "雨衣：2026年 300；2025年 300"), table(
        "中国内地：2026年 600；2025年 600", "海外：2026年 400；2025年 200", heading="附注 › 收入 › 地区资料"))
    assert list(found[REGION]) == ["中国内地", "海外"]
    assert list(found[BUSINESS]) == ["雨伞", "雨衣"]


def test_north_and_south_are_places():
    found = read(QUARTER, HK_INCOME, table("北部：2026年 480；2025年 400", "南部：2026年 520；2025年 400"))
    assert list(found) == [REGION]


def test_mainland_tables_carry_the_growth_and_margin_and_leave_out_the_other_business():
    """「分产品」只分到主营业务收入，差的是其他业务。A 股半年报的列名不写年份。"""
    income = (CN_INCOME[0], CN_INCOME[1].replace("前三季度（1-9月）", "半年度"))
    period = Period.of("示例雨伞2026年半年度报告", date(2026, 6, 30), "H1", "cn")
    found = read(period, income, ("二、经营情况讨论 › 主营业务分产品情况", "\n".join((
        "（单位：百万元）", "分产品：",
        "雨伞：营业收入 2,000；营业成本 1,000；毛利率（%） 50.00；营业收入比上年增减（%） 25.00",
        "雨衣：营业收入 800；营业成本 600；毛利率（%） 25.00；营业收入比上年增减（%） -5.00"))))
    assert found[BUSINESS] == {"雨伞": (2000, None, 25.0, 50.0), "雨衣": (800, None, -5.0, 25.0)}


def test_businesses_written_across_the_top():
    years = {2026: {"雨具": "800", "维修": "200", "总计": "1,000"}, 2025: {"雨具": "700", "维修": "100", "总计": "800"}}
    rows = [
        "收入：" + "；".join(f"截至{year}年9月30日止三个月 {name} {sold}" for name, sold in parts.items())
        for year, parts in years.items()]
    found = read(QUARTER, HK_INCOME, ("财务资料 › 分部资料", "\n".join(("（人民币百万元）", *rows))))
    assert found[BUSINESS] == {"雨具": (800, 700, 14.3, None), "维修": (200, 100, 100.0, None)}


def test_a_table_too_wide_for_one_page_is_joined_and_checked_against_its_own_total():
    """分部的口径和利润表差一点（1,010 和 1,000），总部和合计排在下一张。"""
    columns = "截至2026年9月30日止三个月 {} {}"
    first = "收入：" + "；".join((columns.format("雨具", 700), columns.format("维修", 290)))
    second = "收入：" + "；".join((columns.format("总部", 20), columns.format("合计", "1,010")))
    upper, lower = ("分部业绩", f"（人民币百万元）\n{first}"), ("分部业绩", f"（接上表：人民币百万元）\n{second}")
    found = read(QUARTER, HK_INCOME, upper, lower)[BUSINESS]
    assert {name: part[0] for name, part in found.items()} == {"雨具": 700, "维修": 290, "总部": 20}
    assert read(QUARTER, HK_INCOME, upper, ("别的一节", lower[1])) == {}
