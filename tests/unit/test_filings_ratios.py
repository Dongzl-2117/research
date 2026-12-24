"""问净利率、周转天数、净资产收益率、流动比率，公司自己没报的，摆算它用的几行。公司和数字都是编的。"""

import pytest

from researchlib.filings import metric, plain, ratios
from researchlib.filings.topic import TOLD, about

INCOME = ("财务报表 › 利润表", "\n".join((
    "（In millions〔百万美元〕）", "Net sales〔净销售收入〕：2026年 $900；2025年 $800",
    "Membership fees〔会员费〕：2026年 100；2025年 90", "Total revenue〔收入合计〕：2026年 1,000；2025年 890",
    "Merchandise costs〔营业成本〕：2026年 600；2025年 560", "Operating income〔经营利润〕：2026年 250；2025年 190",
    "INCOME BEFORE INCOME TAXES〔税前利润〕：2026年 250；2025年 190",
    "Provision for income taxes〔所得税〕：2026年 50；2025年 40", "NET INCOME〔净利润〕：2026年 $200；2025年 $150")))
SHEET = ("财务报表 › 资产负债表", "\n".join((
    "（In millions〔百万美元〕）", "Receivables, net〔应收账款净额〕：2026年 80；2025年 70",
    "Merchandise inventories〔存货〕：2026年 120；2025年 90",
    "Total current assets〔流动资产合计〕：2026年 400；2025年 300",
    "Total assets〔资产合计〕：2026年 2,000；2025年 1,700", "Accounts payable〔应付账款〕：2026年 150；2025年 110",
    "Total current liabilities〔流动负债合计〕：2026年 350；2025年 280",
    "Total liabilities〔负债合计〕：2026年 1,200；2025年 1,000",
    "Total stockholders' equity〔股东权益合计〕：2026年 800；2025年 700",
    "Total liabilities and stockholders' equity〔负债和股东权益总计〕：2026年 2,000；2025年 1,700")))


def told(ratio: str, *chunks: tuple[str, str], why: bool = False):
    rows = [{"ord": at, "heading": heading, "body": body} for at, (heading, body) in enumerate(chunks)]
    return ratios.instead(rows, ratio, longer=False, why=why)


def lines(said) -> list[str]:
    return [line.partition("：2")[0] for line in (said.near, *(line for _at, line in said.more))]


@pytest.mark.parametrize(("ratio", "shown"), [
    ("净利率", ["Total revenue〔收入合计〕", "NET INCOME〔净利润〕"]),
    ("经营利润率", ["Total revenue〔收入合计〕", "Operating income〔经营利润〕"]),
    ("有效税率", ["INCOME BEFORE INCOME TAXES〔税前利润〕", "Provision for income taxes〔所得税〕"]),
    ("资产负债率", ["Total assets〔资产合计〕", "Total liabilities〔负债合计〕"]),
    ("净资产收益率", ["NET INCOME〔净利润〕", "Total stockholders' equity〔股东权益合计〕"]),
    ("总资产周转率", ["Total revenue〔收入合计〕", "Total assets〔资产合计〕"]),
    ("存货周转天数", ["Merchandise costs〔营业成本〕", "Merchandise inventories〔存货〕"]),
    ("应收账款周转天数", ["Total revenue〔收入合计〕", "Receivables, net〔应收账款净额〕"]),
    ("应付账款周转天数", ["Merchandise costs〔营业成本〕", "Accounts payable〔应付账款〕"]),
    ("流动比率", ["Total current assets〔流动资产合计〕", "Total current liabilities〔流动负债合计〕"]),
    ("营运资金", ["Total current assets〔流动资产合计〕", "Total current liabilities〔流动负债合计〕"]),
    ("现金转换周期", ["Total revenue〔收入合计〕", "Merchandise costs〔营业成本〕", "Receivables, net〔应收账款净额〕",
                 "Merchandise inventories〔存货〕", "Accounts payable〔应付账款〕"]),
])
def test_the_rows_behind_a_ratio(ratio, shown):
    """收入有好几行的取合计；「负债和股东权益总计」不是负债。先利润表，再资产负债表，照表里的先后。"""
    said = told(ratio, INCOME, SHEET)
    assert sorted(lines(said)) == sorted(shown) and said.score == TOLD and not said.explained
    assert [at for at, _line in said.more] == sorted(at for at, _line in said.more)


def test_the_two_ways_to_name_a_subtotal():
    """有的写「流动资产合计」，有的写「总流动资产」；没写名字、入库时补上的写在括号里。"""
    for assets, owed in (("总流动资产", "总流动负债"), ("〔流动资产合计〕", "〔流动负债合计〕")):
        sheet = SHEET[1].replace("Total current assets〔流动资产合计〕", assets)
        sheet = sheet.replace("Total current liabilities〔流动负债合计〕", owed)
        assert lines(told("流动比率", (SHEET[0], sheet))) == [assets, owed], assets


def test_a_company_without_inventories_still_has_a_quick_ratio():
    """没有存货的，速动比率就是流动比率；存货周转天数没有就是没有。"""
    bare = (SHEET[0], "\n".join(line for line in SHEET[1].split("\n") if "存货" not in line))
    assert "Merchandise inventories〔存货〕" in lines(told("速动比率", INCOME, SHEET))
    assert lines(told("速动比率", INCOME, bare)) == [
        "Total current assets〔流动资产合计〕", "Total current liabilities〔流动负债合计〕"]
    assert told("存货周转天数", INCOME, bare) is None


@pytest.mark.parametrize(("rows", "shown"), [
    (["本公司股东应占权益总值：2026年 900", "非控股权益：2026年 60", "权益总值：2026年 960"],
     "本公司股东应占权益总值"),
    (["归属于母公司所有者权益合计：2026年 900", "少数股东权益：2026年 60", "所有者权益合计：2026年 960"],
     "归属于母公司所有者权益合计"),
    (["某某集团股东权益总额：2026年 900", "非控制性权益：2026年 60", "股东权益总额：2026年 960"],
     "某某集团股东权益总额"),
    (["非控制性权益：2026年 60", "权益总额：2026年 960"], "权益总额"),
    (["Total shareholders' deficit：2026年 (900)", "Total deficit：2026年 (890)"], "Total shareholders' deficit"),
])
def test_return_on_equity_takes_what_belongs_to_the_owners(rows, shown):
    """归公司股东的那一行先要；没有单独写的，用权益合计。"""
    sheet = ("合并资产负债表", "\n".join(("（人民币百万元）", "负债合计：2026年 500", *rows)))
    income = ("合并利润表", "\n".join((
        "（人民币百万元）", "收入：2026年 1,000", "营业成本：2026年 600", "所得税：2026年 50", "净利润：2026年 200")))
    assert shown in lines(told("净资产收益率", income, sheet))


def test_the_cost_row_leaves_the_other_expenses_out():
    """A 股利润表上「营业总成本」里还有各项费用，存货周转看的是「营业成本」。"""
    income = ("合并利润表", "\n".join((
        "（人民币元）", "一、营业总收入：2026年 1,000", "二、营业总成本：2026年 900", "其中：营业成本：2026年 600",
        "减：所得税费用：2026年 20", "五、净利润：2026年 80")))
    sheet = ("合并资产负债表", "（人民币元）\n存货：2026年 120\n负债合计：2026年 500")
    assert lines(told("存货周转天数", income, sheet)) == ["其中：营业成本", "存货"]


def test_a_sheet_without_total_liabilities_shows_equity():
    """美股一半不写负债合计，只写流动负债合计、股东权益合计：资产减去股东权益就是。"""
    sheet = SHEET[1].replace("Total liabilities〔负债合计〕", "Total current liabilities〔流动负债合计〕")
    assert lines(told("资产负债率", (SHEET[0], sheet))) == [
        "Total assets〔资产合计〕", "Total stockholders' equity〔股东权益合计〕"]


def test_the_summary_is_used_when_the_statement_leaves_the_total_unnamed():
    """腾讯的利润表，收入合计那一行没有名字；摘要里有。"""
    summary = ("财务摘要", "（人民币百万元）\n收入：2026年 5,000；2025年 4,000\n毛利：2026年 2,000；2025年 1,500\n"
               "期内盈利：2026年 900；2025年 700")
    books = ("合并利润表", "（人民币百万元）\n收入：\n游戏：2026年 3,000；2025年 2,500\n"
             "广告：2026年 2,000；2025年 1,500\n2026年 5,000；2025年 4,000\n收入成本：2026年 3,000；2025年 2,500\n"
             "毛利：2026年 2,000；2025年 1,500\n所得税开支：2026年 300；2025年 200\n期内盈利：2026年 900；2025年 700")
    said = told("净利率", summary, books)
    assert lines(said) == ["收入", "期内盈利"] and said.at == 0
    assert told("经营利润率", summary, books) is None  # 没有经营利润这一行


def test_why_it_changed_is_told_after_the_two_rows():
    reason = "2026年净利润为200百万美元，同比增长33%，主要由于会员费涨价。"
    said = told("净利率", INCOME, ("经营回顾", reason), why=True)
    assert said.explained and lines(said)[2] == reason
    assert not told("净利率", INCOME, why=True).explained
    # 公司报了净资产收益率、没说为什么变的，接着摆的也是净利润为什么变（retrieval._rating）。
    chunks = [{"ord": at, "heading": heading, "body": body} for at, (heading, body) in enumerate(
        (INCOME, ("经营回顾", reason)))]
    assert ratios.because(chunks, "净资产收益率", longer=False) == ((1, reason),)
    assert ratios.because(chunks, "流动比率", longer=False) == ()


@pytest.mark.parametrize(("ratio", "said", "reported"), [
    ("净利率", "应占净溢利为18亿元，净利率为11.9%。", True),
    ("净利率", "Net income margin：2026年 6.3%；2025年 6.2%", True),
    ("净利率", "净利率(%)：本报告期 16.7；上年同期 10.4", True),
    ("净利率", "净溢利率：2026年 （百分比） 25.1；2025年 （百分比） 21.0；变幅 （百分点） ▲4.1", True),
    ("经营利润率", "2026年第三季度的经营利润率为负2.4%。", True),
    ("经营利润率", "经营利润率的提升主要由于销售费用减少。收入增长 5%。", False),
    ("资产负债率", "资产负债率（%）：本报告期末 66.06；上年度末 64.43", True),
    ("净资产收益率", "Return on common equity：2026年 17%；2025年 16%", True),
    ("存货周转天数", "存货周转天数从2025年的123天增加到201天。", True),
    ("存货周转天数", "平均存货周转期（天）（附注4）：2026年 65；2025年 61", True),
    ("存货周转天数", "存货周转天数增加，主要由于2026年提前备货。", False),
    ("流动比率", "流动比率：本报告期末 1.52；上年度末 1.47", True),
    ("营运资金", "2026年6月30日，本集团的营运资金为人民币 12.3 亿元。", True),
    ("营运资金", "流动资产净值：2026年 13,470；2025年 14,888", True),
    ("营运资金", "营运资金变动：2026年 (5,131)；2025年 1,204", False),
    ("营运资金", "Changes in working capital of $1,234 million reduced cash flows.", False),
])
def test_whether_the_company_reports_it(ratio, said, reported):
    assert ratios.told(ratio, said) == reported


@pytest.mark.parametrize(("words", "ratio"), [
    ("净利率", "净利率"), ("净利润率", "净利率"), ("经营利润率", "经营利润率"), ("负债率", "资产负债率"),
    ("资产负债率", "资产负债率"), ("毛利率", ""), ("净利率 毛利率", ""), ("净利润", ""), ("ROE", "净资产收益率"),
    ("存货周转", "存货周转天数"), ("库存周转天数", "存货周转天数"), ("应收账款", ""),
    ("应收账款周转", "应收账款周转天数"),
    ("回款周期", "应收账款周转天数"), ("短期偿债能力", "流动比率"), ("营运资本", "营运资金"), ("税负", "有效税率"),
])
def test_only_a_ratio_asked_alone_is_replaced(words, ratio):
    assert ratios.asked(about([(1.0, names) for _said, names in metric.asked(words)])) == ratio


def test_interest_bearing_debt_ratio_asks_for_the_debts():
    """「有息负债率」里也有「负债率」三个字，问的是借款。"""
    assert plain.reported("伊利财报 有息负债率").split() == ["伊利财报", "有息负债"]
