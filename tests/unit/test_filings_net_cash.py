"""问净现金，公司自己没报的，摆手上有多少、借了多少。公司和数字都是编的。"""

import pytest

from researchlib.filings import metric, net_cash
from researchlib.filings.topic import TOLD

SHEET = "财务报表 › 合并资产负债表"


def chunk(heading: str, *lines: str) -> dict:
    return {"ord": 0, "heading": heading, "body": "\n".join(lines)}


def sheet(*names: str) -> dict:
    """一张资产负债表：各行两期都有数，自己带着「：」的照原样。"""
    rows = (name if "：" in name else f"{name}：2026年 {at + 11}；2025年 {at + 21}" for at, name in enumerate(names))
    return chunk(SHEET, "（人民币百万元）", *rows, "负债合计：2026年 700；2025年 600")


def shown(*chunks: dict) -> list[str]:
    told = net_cash.instead(chunks, longer=False)
    assert told.score == TOLD
    return [line.partition("：2")[0] for line in (told.near, *(line for _at, line in told.more))]


def test_what_is_at_hand_and_then_what_is_borrowed():
    assert shown(sheet(
        "流动资产：", "货币资金", "交易性金融资产", "应收账款", "流动资产合计", "长期股权投资", "资产总计",
        "短期借款", "应付账款", "长期借款", "租赁负债")) == ["货币资金", "交易性金融资产", "短期借款", "长期借款"]


def test_long_term_assets_may_come_first():
    """港股的表先列非流动资产：「非流动资产总额」后面还有现金。总额以后的「吸收存款」是欠别人的。"""
    assert shown(sheet(
        "非流动资产：", "长期投资", "定期存款", "非流动资产总额", "流动资产：", "定期存款－即期部分",
        "现金及等同现金项目", "流动资产总额", "资产总额", "吸收存款及同业存放", "借款",
    )) == ["定期存款", "定期存款－即期部分", "现金及等同现金项目", "借款"]


@pytest.mark.parametrize("name", [
    "拆出资金", "买入返售金融资产", "现金及现金等价物", "现金及银行结余", "现金、现金等价物及受限制现金", "短期投资",
    "短期理财投资", "初步为期三个月以上及一年以内的定期存款", "Cash and cash equivalents〔现金及现金等价物〕",
    "Short-term investments in U.S. Treasury Bills", "Marketable debt securities〔可流通债券〕",
    "Marketable securities〔短期投资〕", "Marketable securities〔长期有价证券〕",
])
def test_the_names_companies_give_what_they_hold(name):
    assert shown(sheet("货币资金", name, "资产总计", "短期借款")) == ["货币资金", name, "短期借款"]


@pytest.mark.parametrize("name", [
    "受限制现金", "受限制之银行存款", "质押存款", "已抵押银行存款", "长期投资", "短期股权投资", "其他流动资产",
    "Restricted cash〔受限资金〕", "Equity investments〔长期投资〕", "定期存款：2026年 -；2025年 -",
])
def test_what_cannot_be_taken_out_is_not_at_hand(name):
    assert shown(sheet("货币资金", name, "资产总计", "短期借款")) == ["货币资金", "短期借款"]


@pytest.mark.parametrize("said", [
    "截至2026年9月30日，现金及现金等价物、定期存款及短期投资合计为人民币300亿元。",
    "截至2026年9月30日，现金储备为人民币300亿元。",
    "Cash, cash equivalents and short-term investments were $30 billion as of September 30, 2026.",
])
def test_a_total_the_company_adds_up_itself_comes_first(said):
    owed = sheet("现金及现金等价物", "短期投资", "资产总额", "借款")
    assert shown(chunk("流动性", said), owed) == [said, "借款"]


def test_cash_alone_is_not_the_total():
    """「降至 124 亿元，主要因为购买理财」说的只是现金：理财那一行在表上。"""
    said = "截至2026年9月30日，现金及现金等价物降至人民币124亿元，主要由于购买短期投资。"
    owed = sheet("现金及现金等价物", "短期投资", "资产总额", "借款")
    assert shown(chunk("流动性", said), owed) == ["现金及现金等价物", "短期投资", "借款"]


def test_nothing_without_a_balance_sheet_or_for_a_bank():
    assert net_cash.instead([chunk("业绩", "本季收入为人民币90亿元。")], longer=False) is None
    bank = sheet("现金及存放中央银行款项", "拆出资金", "资产总计", "向中央银行借款", "客户存款", "应付债券")
    assert net_cash.instead([bank], longer=False) is None


def test_only_when_nothing_else_is_asked():
    asked = (1.0, metric.names("净现金"))
    assert net_cash.asked([asked])
    assert not net_cash.asked([asked, (1.0, ["海外"])])
    assert not net_cash.asked([(1.0, list(metric.DEBT))])
