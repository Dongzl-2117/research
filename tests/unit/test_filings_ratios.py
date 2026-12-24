"""问净利率、负债率，公司自己没报的，摆算它用的两行。公司和数字都是编的。"""

import pytest

from researchlib.filings import metric, plain, ratios
from researchlib.filings.topic import TOLD, about

INCOME = ("财务报表 › 利润表", "\n".join((
    "（In millions〔百万美元〕）", "Net sales〔净销售收入〕：2026年 $900；2025年 $800",
    "Membership fees〔会员费〕：2026年 100；2025年 90", "Total revenue〔收入合计〕：2026年 1,000；2025年 890",
    "Merchandise costs〔营业成本〕：2026年 600；2025年 560", "Operating income〔经营利润〕：2026年 250；2025年 190",
    "Provision for income taxes〔所得税〕：2026年 50；2025年 40", "NET INCOME〔净利润〕：2026年 $200；2025年 $150")))
SHEET = ("财务报表 › 资产负债表", "\n".join((
    "（In millions〔百万美元〕）", "Total current assets〔流动资产合计〕：2026年 400；2025年 300",
    "Total assets〔资产合计〕：2026年 2,000；2025年 1,700", "Total liabilities〔负债合计〕：2026年 1,200；2025年 1,000",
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
    ("资产负债率", ["Total assets〔资产合计〕", "Total liabilities〔负债合计〕"]),
])
def test_the_two_rows_behind_a_ratio(ratio, shown):
    """收入有好几行的取合计；「负债和股东权益总计」不是负债。"""
    said = told(ratio, INCOME, SHEET)
    assert lines(said) == shown and said.score == TOLD and not said.explained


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


@pytest.mark.parametrize(("ratio", "said", "reported"), [
    ("净利率", "应占净溢利为18亿元，净利率为11.9%。", True),
    ("净利率", "Net income margin：2026年 6.3%；2025年 6.2%", True),
    ("净利率", "净利率(%)：本报告期 16.7；上年同期 10.4", True),
    ("净利率", "净溢利率：2026年 （百分比） 25.1；2025年 （百分比） 21.0；变幅 （百分点） ▲4.1", True),
    ("经营利润率", "2026年第三季度的经营利润率为负2.4%。", True),
    ("经营利润率", "经营利润率的提升主要由于销售费用减少。收入增长 5%。", False),
    ("资产负债率", "资产负债率（%）：本报告期末 66.06；上年度末 64.43", True),
])
def test_whether_the_company_reports_it(ratio, said, reported):
    assert ratios.told(ratio, said) == reported


@pytest.mark.parametrize(("words", "ratio"), [
    ("净利率", "净利率"), ("净利润率", "净利率"), ("经营利润率", "经营利润率"), ("负债率", "资产负债率"),
    ("资产负债率", "资产负债率"), ("毛利率", ""), ("净利率 毛利率", ""), ("净利润", ""),
])
def test_only_a_ratio_asked_alone_is_replaced(words, ratio):
    assert ratios.asked(about([(1.0, names) for _said, names in metric.asked(words)])) == ratio


def test_interest_bearing_debt_ratio_asks_for_the_debts():
    """「有息负债率」里也有「负债率」三个字，问的是借款。"""
    assert plain.reported("伊利财报 有息负债率").split() == ["伊利财报", "有息负债"]
