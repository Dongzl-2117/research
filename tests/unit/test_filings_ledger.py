"""从三张报表里认出收入、毛利、净利润、经营现金流、资本开支：哪一期、几个月、什么单位。公司和数字都是编的。"""

from datetime import date

import pytest

from filing_samples import ANNUAL, CN_INCOME, CN_QUARTER, HK_INCOME, QUARTER, US_INCOME, US_QUARTER, reader
from researchlib.filings.ledger import CAPEX, CASH, GOODS, GROSS, NET, REVENUE, Column, Period, column, unit

STUB = Period(date(2026, 1, 31), "FY", "us", 2025, 4)  # 2025 财年到 2026 年 1 月


def figures(period, *parts) -> dict:
    """{哪一样: {几个月: [各年，百万元]}}"""
    return {
        item: {months: [cell and round(cell.value / 1e6, 2) for cell in cells] for months, cells in spans.items()}
        for item, spans in reader(period, *parts).ledger().figures.items()}


@pytest.mark.parametrize(("name", "above", "period", "where"), [
    ("2026年9月30日止三个月", "", QUARTER, Column(3, 0)),
    ("2025年9月30日止九个月", "", QUARTER, Column(9, 1)),
    ("2025年", "截至9月30日止九个月", QUARTER, Column(9, 1)),
    ("2026年前三季度（1-9月）", "", CN_QUARTER, Column(9, 0)),
    ("2026年第三季度", "", QUARTER, Column(3, 0)),
    ("2026年第二季度", "", QUARTER, None),  # 上一季的
    ("2026年6月30日止三个月", "", QUARTER, None),
    ("2025年12月31日", "", QUARTER, None),
    ("本报告期", "", CN_QUARTER, Column(3, 0)),
    ("年初至报告期末", "", CN_QUARTER, Column(9, 0)),
    ("2025年", "", STUB, Column(12, 0)),  # 只写年份的，说的是财年
    ("2026年1月31日止年度", "", STUB, Column(12, 0)),
    ("2024年", "", ANNUAL, Column(12, 1)),
    ("母公司 2026年", "", QUARTER, None),
])
def test_which_period_a_column_is(name, above, period, where):
    assert column(name, above, period) == where


@pytest.mark.parametrize(("texts", "size"), [
    (("营业收入（千元）", "2026年", "人民币元"), 1e3),
    (("收入", "人民币元", "以百万计"), 1e6),
    (("营业收入（元）", "2026年"), 1),
    (("Net sales", "2026", "in billions"), 1e9),
    (("股份（百万股）", "2026年"), 0),
    (("收入", "2026年"), 0),
])
def test_the_unit_is_the_nearest_one_written(texts, size):
    assert unit(*texts) == size


def test_a_hong_kong_quarter():
    found = figures(QUARTER, HK_INCOME)
    assert found == {REVENUE: {3: [1000, 800]}, GROSS: {3: [400, 360]}, NET: {3: [150, 180]}}


def test_a_mainland_quarter_takes_revenue_not_the_one_with_interest_and_works_out_gross_profit():
    found = figures(CN_QUARTER, CN_INCOME, ("主要财务数据 › 主要会计数据", "\n".join((
        "（单位：元）",
        "营业收入（元）：本报告期 1,000,000,000.00；本报告期比上年同期增减 -4.00%；"
        "年初至报告期末 2,950,000,000.00；年初至报告期末比上年同期增减 19.92%",
        "归属于上市公司股东的净利润（元）：本报告期 210,000,000.00；本报告期比上年同期增减 -8.00%；"
        "年初至报告期末 690,000,000.00；年初至报告期末比上年同期增减 7.81%"))))
    assert found[REVENUE] == {9: [2950, 2460], 3: [1000]}
    assert found[GROSS] == {9: [1180, 1060]}
    assert found[NET] == {9: [690, 640], 3: [210]}


def test_the_growth_a_company_writes_beside_the_figure_is_kept():
    table = ("主要财务数据", "（单位：元）\n营业收入（元）：本报告期 1,000,000,000.00；本报告期比上年同期增减 -4.00%；"
                       "年初至报告期末 2,950,000,000.00；年初至报告期末比上年同期增减 19.92%")
    cells = reader(CN_QUARTER, CN_INCOME, table).ledger().figures[REVENUE][3]
    assert [(cell.value, cell.at, cell.grew) for cell in cells] == [(1e9, 1, -4.0)]


def test_an_american_quarter():
    ledger = reader(US_QUARTER, US_INCOME).ledger()
    assert ledger.currency == "USD"
    assert figures(US_QUARTER, US_INCOME) == {
        REVENUE: {3: [5000, 4000]}, GROSS: {3: [3000, 2500]}, NET: {3: [1800, 1600]}}


def test_a_later_column_is_for_as_many_months_as_the_one_before_it():
    """中国移动的季报，后面那一列只写「2025年」。"""
    income = (HK_INCOME[0], HK_INCOME[1].replace("（截至9月30日止三个月，", "（").replace(
        "2026年", "截至9月30日止九个月 2026年"))
    assert figures(QUARTER, income)[REVENUE] == {9: [1000, 800]}


def test_losses_of_companies_it_holds_shares_in_are_not_its_own():
    income = (HK_INCOME[0], HK_INCOME[1].replace(
        "所得税开支", "应占股权投资的亏损，归属于本公司：2026年 (3)；2025年 (4)\n所得税开支"))
    assert figures(QUARTER, income)[NET] == {3: [150, 180]}


def test_a_business_it_got_rid_of_is_not_the_whole_profit():
    """地平线：「终止经营业务利润（本公司权益持有人应占）」排在全部的利润前面。"""
    income = (HK_INCOME[0], HK_INCOME[1].replace(
        "期内盈利", "终止经营业务利润╱（亏损）（本公司权益持有人应占）：2026年 30；2025年 (4)\n期内盈利"))
    assert figures(QUARTER, income)[NET] == {3: [150, 180]}


def test_membership_shops_keep_what_was_sold_apart_from_the_fees():
    income = ("Consolidated Statements of Income〔利润表〕", "\n".join((
        "（Three months ended September 30,; in millions〔百万美元〕）",
        "Net sales〔销售收入〕：2026年9月30日止三个月 $980；2025年9月30日止三个月 $880",
        "Membership fees：2026年9月30日止三个月 20；2025年9月30日止三个月 18",
        "Total revenue〔收入合计〕：2026年9月30日止三个月 1,000；2025年9月30日止三个月 898",
        "Merchandise costs〔销售成本〕：2026年9月30日止三个月 870；2025年9月30日止三个月 780",
        "Net income〔净利润〕：2026年9月30日止三个月 $30；2025年9月30日止三个月 $27")))
    found = figures(US_QUARTER, income)
    assert found[REVENUE] == {3: [1000, 898]}
    assert found[GOODS] == {3: [980, 880]}
    assert found[GROSS] == {3: [110, 100]}


def test_cash_and_spending_come_from_the_group_statement_not_the_parent_companys():
    flows = "\n".join((
        "（截至12月31日止年度，人民币百万元）", "经营活动所得现金流量净额：2025年 {}；2024年 {}",
        "购买物业、厂房及设备：2025年 ({})；2024年 ({})", "出售物业、厂房及设备所得款项：2025年 5；2024年 6"))
    income = (HK_INCOME[0], HK_INCOME[1].replace("9月30日止三个月", "12月31日止年度").replace(
        "2025年", "2024年").replace("2026年", "2025年"))
    found = figures(
        ANNUAL, income, ("财务报表 › 母公司现金流量表", flows.format(1, 2, 3, 4)),
        ("财务报表 › 合并现金流量表", flows.format(300, 250, 110, 90)))
    assert (found[CASH], found[CAPEX]) == ({12: [300, 250]}, {12: [110, 90]})


def test_spending_written_only_in_a_sentence():
    said = ("业务回顾", "截至2026年9月30日止季度，资本性支出为人民币50亿元，较2025年同期的人民币40亿元，同比增加25%。")
    assert figures(QUARTER, HK_INCOME, said)[CAPEX] == {3: [5000, 4000]}


@pytest.mark.parametrize("name", ["", "〔资本开支合计〕："])
def test_spending_in_a_digest_whose_total_has_no_name(name):
    """香港交易所的摘要表，「资本开支：」下面两项，合计那一行没写名字。段落里 totals 给它配上〔〕，照样认得。"""
    digest = ("主要财务数据", "\n".join((
        "（截至9月30日止三个月，人民币百万元）", "资本开支：", "办公楼：2026年 30；2025年 10",
        "其他：2026年 20；2025年 25", f"{name}2026年 50；2025年 35", "基本每股盈利：2026年 1.20；2025年 1.00")))
    assert figures(QUARTER, HK_INCOME, digest)[CAPEX] == {3: [50, 35]}


@pytest.mark.parametrize("name", ["", "〔合计〕：", "〔收入合计〕："])
def test_revenue_whose_total_has_no_name(name):
    """腾讯、中国移动：「收入：」下面分几项，合计那一行没写名字。"""
    income = (HK_INCOME[0], HK_INCOME[1].replace("收入：2026年 1,000；2025年 800", "\n".join((
        "收入：", "增值服务：2026年 700；2025年 500", "广告：2026年 300；2025年 300",
        f"{name}2026年 1,000；2025年 800"))))
    assert "增值服务" in income[1] and figures(QUARTER, income)[REVENUE] == {3: [1000, 800]}


def test_a_statement_without_a_unit_is_read_against_one_that_has_it():
    bare = (HK_INCOME[0], HK_INCOME[1].replace("，人民币百万元", ""))
    digest = ("财务摘要", "（人民币百万元）\n收入：2026年第三季度 1,000；2025年第三季度 800")
    assert figures(QUARTER, digest, bare)[NET] == {3: [150, 180]}


def test_a_statement_without_a_unit_is_read_by_its_net_profit_when_revenue_is_nowhere_else():
    """禾赛科技：利润表上没写单位，收入别处也没有，净利润在现金流量表上又写了一遍。"""
    bare = (HK_INCOME[0], HK_INCOME[1].replace("，人民币百万元", "").replace("：2026年 160", "：2026年 1,160"))
    cash = ("简明现金流量表", "（截至9月30日止三个月，人民币百万元）\n期内溢利：2026年 1,160；2025年 190")
    assert figures(QUARTER, bare, cash)[REVENUE] == {3: [1000, 800]}


def test_a_statement_without_a_unit_is_read_against_what_the_company_says():
    """禾赛科技：哪张表里都比不出来，话里写着「净收入为人民币1,000.4百万元」。"""
    bare = (HK_INCOME[0], HK_INCOME[1].replace("，人民币百万元", "").replace("：2026年 1,000", "：2026年 1,000,400"))
    said = ("业绩摘要", "2026年第三季度净收入为人民币1,000.4百万元，较上年增加25%。")
    assert figures(QUARTER, said, bare)[REVENUE] == {3: [1000.4, 0.8]}


def test_the_statement_in_the_chapter_of_statements_is_the_whole_companys():
    """丰田的管理层讨论里有一张不含金融业务的利润表，行和合并的那张一样齐。"""
    part = ("管理层讨论与分析 › 合并利润表", HK_INCOME[1].replace("2026年 1,000", "2026年 900"))
    assert figures(QUARTER, part, ("财务报表 › 合并利润表", HK_INCOME[1]))[REVENUE] == {3: [1000, 800]}


def test_a_group_that_names_itself_in_the_line_of_its_own_profit():
    """百胜中国：「净利润—包括非控股权益」「净利润—百胜中国控股有限公司」。"""
    income = ("合并利润表", """（截至12月31日止年度，百万美元）
总收入：2025年 11,797；2024年 11,303
管理费用：2025年 581；2024年 568
所得税：2025年 (369)；2024年 (356)
净利润—包括非控股权益：2025年 1,004；2024年 980
净利润—非控股权益：2025年 75；2024年 69
净利润—晨光餐饮控股有限公司 $：2025年 929；2024年 911""")
    assert figures(ANNUAL, income) == {REVENUE: {12: [11797, 11303]}, NET: {12: [929, 911]}}


def _owners(first: str, second: str) -> dict:
    return figures(ANNUAL, ("CONSOLIDATED STATEMENT OF INCOME〔合并利润表〕", f"""〔单位：百万日元〕
Total sales revenues〔收入合计〕：2025年 50,684；2024年 48,036
Cost of products sold〔销售成本〕：2025年 39,141；2024年 35,510
Cost of financial services：2025年 3,079；2024年 2,948
Income tax expense〔所得税〕：2025年 1,167；2024年 1,624
Net income〔净利润〕：2025年 3,985；2024年 4,789
Net income attributable to：
Example Motor Corporation：2025年 {first}；2024年 {second}
Non-controlling interests〔少数股东损益〕：2025年 137；2024年 24
Net income〔净利润〕：2025年 3,985；2024年 4,789"""))


def test_owners_named_only_by_the_company_and_costs_without_a_total():
    """丰田。两样成本分开写、没有合计的，不拿一样去减。"""
    assert _owners("3,848", "4,765") == {REVENUE: {12: [50684, 48036]}, NET: {12: [3848, 4765]}}
    assert _owners("4,765", "2,848")[NET] == {12: [3985, 4789]}  # 数和列名错开了一格的，照净利润


def test_yen_is_not_taken_for_dollars():
    income = ("合并利润表", """（截至12月31日止年度）
收入：2025年 Yen in millions 1,000；2024年 Yen in millions 800
管理费用：2025年 Yen in millions 5；2024年 Yen in millions 5
所得税：2025年 Yen in millions 9；2024年 Yen in millions 9
净利润：2025年 Yen in millions 100；2024年 Yen in millions 90""")
    assert reader(ANNUAL, income).ledger().currency == "JPY"


def test_row_names_in_english_and_chinese_side_by_side():
    """有赞的年报。归公司股东的那几行另成一张小表，「应占」写在小表上面。"""
    income = ("综合损益表", """（截至2025年12月31日止年度，人民币千元）
REVENUE 收益：Notes 5；2025年 1,442,291；2024年 1,448,376
Cost of sales 销售成本：2025年 (464,086)；2024年 (446,231)
Gross profit 毛利：2025年 978,205；2024年 1,002,145
Adjusted profit for the year 本年度溢利：2025年 999,999；2024年 999,999
Income tax (expense)/credit 所得税（开支）╱ 抵免：2025年 (10,184)；2024年 2,150
PROFIT/(LOSS) FOR THE YEAR 本年度溢利╱（亏损）：2025年 (165,849)；2024年 (50,475)
Attributable to: 以下人士应占：
（人民币千元）
Owners of the parent 母公司拥有人：2025年 (176,621)；2024年 7,429
Non-controlling interests 非控股权益：2025年 10,772；2024年 (57,904)""")
    assert figures(ANNUAL, income) == {
        REVENUE: {12: [1442.29, 1448.38]}, GROSS: {12: [978.21, 1002.14]}, NET: {12: [-176.62, 7.43]}}


def _income(*rows: str, heading: str = "综合损益表", name: str = "（截至12月31日止年度，人民币百万元）"):
    return heading, "\n".join((name, *rows))


def test_other_words_for_revenue_and_for_a_loss():
    """东方甄选写「总营收」，知乎写「净（亏损）╱收入」，小鹏的亏损没写成负数。"""
    costs = ("管理费用：2025年 5；2024年 5", "所得税开支：2025年 9；2024年 9")
    school = _income("总营收：2025年 4,392；2024年 6,526", "总营收成本：2025年 (2,988)；2024年 (4,834)", *costs,
                     "年内溢利：2025年 6；2024年 1,720", "年内溢利及全面收入总额：2025年 6；2024年 1,720",
                     heading="综合损益及其他全面收入表")
    assert figures(ANNUAL, school) == {
        REVENUE: {12: [4392, 6526]}, GROSS: {12: [1404, 1692]}, NET: {12: [6, 1720]}}
    forum = _income("收入总额：2025年 3,599；2024年 4,199", *costs, "净（亏损）╱收入：2025年 (172)；2024年 (840)")
    assert figures(ANNUAL, forum) == {REVENUE: {12: [3599, 4199]}, NET: {12: [-172, -840]}}
    car = _income("收入：2025年 197；2024年 183", *costs, "净亏损：2025年 13；2024年 5")
    assert figures(ANNUAL, car)[NET] == {12: [-13, -5]}


def test_the_discontinued_business_is_not_the_company():
    rows = ("总营收：2025年 {}；2024年 800", "管理费用：2025年 5；2024年 5", "所得税开支：2025年 9；2024年 9",
            "年内溢利：2025年 {}；2024年 70")
    sold = _income(*(row.format(298) for row in rows), heading="综合财务报表附注 › 8. 已终止经营业务")
    own = _income(*(row.format(600) for row in rows), heading="财务摘要")
    assert figures(ANNUAL, sold, own)[REVENUE] == {12: [600, 800]}


def test_the_year_that_starts_in_the_same_passage_as_the_end_of_the_quarter():
    """蔚来全年的利润表，头几行和季度那张表的末几行切在一段里。"""
    def rows(three: str, scale: int) -> list[str]:
        return [f"收入总额：{three} {197 * scale}", f"管理费用：{three} {5 * scale}",
                f"所得税开支：{three} {2 * scale}", f"净亏损：{three} ({71 * scale})"]
    quarter = _income(*rows("2025年12月31日", 1), name="（截至下列日期止三个月，人民币百万元）")
    shares = "（接上表：截至下列日期止三个月，人民币百万元）\n每股净亏损：2025年12月31日 (3.45)"
    year = [f"{row}；2024年 {at}" for row, at in zip(rows("2025年", 3), (500, 5, 5, "(200)"), strict=True)]
    mixed = (quarter[0], f"{shares}\n（截至12月31日止年度，人民币百万元）\n" + "\n".join(year[:2]))
    rest = (quarter[0], "（接上表：截至12月31日止年度，人民币百万元）\n" + "\n".join(year[2:]))
    found = figures(ANNUAL, quarter, mixed, rest)
    assert found[REVENUE][12] == [591, 500] and found[NET][12] == [-213, -200]


def test_holders_of_something_else_are_not_the_owners():
    """京东：「归属于夹层权益股东的净利润」折了行，只剩「股东的净利润」，几百万。零跑只有一行，和全面亏损写在一起。"""
    head = ("收入：2025年 10,847；2024年 10,462", "管理费用：2025年 5；2024年 5", "所得税开支：2025年 9；2024年 9")
    shop = _income(*head, "净利润：2025年 2,326；2024年 969", "股东的净利润：2025年 —；2024年 8",
                   "归属于本公司普通股股东的净利润：2025年 2,417；2024年 1,038")
    assert figures(ANNUAL, shop)[NET] == {12: [2417, 1038]}
    car = _income(*head, "本公司权益持有人应占年内亏损及全面亏损总额：2025年 (5,109)；2024年 (2,846)")
    assert figures(ANNUAL, car)[NET] == {12: [-5109, -2846]}


def test_cash_after_interest_and_tax_goes_first():
    """滴滴：「Cash generated from (used in) operations」还没付利息和税。"""
    flows = ("财务报表 › 现金流量表", """（Year ended December 31, in millions）
Cash generated from (used in) operations：2025年 8,508；2024年 4,978
Net cash flows generated from (used in) operating activities〔经营活动现金流〕：2025年 9,816；2024年 6,455""")
    assert figures(ANNUAL, flows)[CASH] == {12: [9816, 6455]}
