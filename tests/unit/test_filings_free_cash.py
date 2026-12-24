"""问自由现金流、公司自己没报的，摆算它用的两样。公司和数字都是编的。"""

import pytest

from researchlib.filings import free_cash, metric
from researchlib.filings.topic import TOLD, about

BOOKS = ("四、季度财务报表 › 合并现金流量表", "\n".join((
    "（人民币千元）", "一、经营活动产生的现金流量：", "销售商品、提供劳务收到的现金：2026年 5,600；2025年 4,900",
    "经营活动产生的现金流量净额：2026年 900；2025年 1,300", "二、投资活动产生的现金流量：",
    "收回投资收到的现金：2026年 70；2025年 40",
    "购建固定资产、无形资产和其他长期资产支付的现金：2026年 820；2025年 310")))
CAME = "2026年第三季度，经营活动所得现金净额为人民币17亿元，主要由于门店卖得多了。"


def told(*chunks: tuple[str, str], why: bool = False):
    rows = [{"ord": at, "heading": heading, "body": body} for at, (heading, body) in enumerate(chunks)]
    return free_cash.instead(rows, longer=False, why=why)


def lines(said) -> list[tuple[int, str]]:
    """摆在第几段的哪几句，表格的行只留项目名。"""
    return [(at, line.partition("：2")[0]) for at, line in ((said.at, said.near), *said.more)]


def test_the_two_rows_come_from_the_cash_flow_statement():
    parent = (BOOKS[0].replace("合并", "母公司"), BOOKS[1])
    review = ("管理层讨论与分析 › 现金流", "经营活动产生的现金流量净额：2026年 900；2025年 1,300；同比增减 -30.8%")
    said = told(review, parent, BOOKS)
    assert lines(said) == [
        (2, "经营活动产生的现金流量净额"), (2, "购建固定资产、无形资产和其他长期资产支付的现金")]
    assert said.score == TOLD


@pytest.mark.parametrize(("spent", "shown"), [
    ("投资活动所得现金净额为人民币86亿元，部分被购买物业、设备及无形资产人民币29亿元所抵销。", 2),
    ("我们继续投资未来，本季度的资本开支约为人民币36亿元。", 2),
    ("投资活动所得现金净额为人民币51亿元，部分被资本支出及若干其他投资所抵销。", 1),  # 没说资本支出花掉多少
    ("截至2026年9月30日，已签约未支付的资本承担为人民币16亿元。", 1),
])
def test_an_announcement_without_the_statement_says_it_in_words(spent, shown):
    """港股的业绩公告不附现金流量表，或者只有三行合计。"""
    said = told(("经营活动所得现金净额", CAME), ("投资活动所得现金净额", spent))
    assert [at for at, _line in lines(said)] == [0, 1][:shown] and said.near == CAME


def test_a_company_that_says_nothing_about_cash_shows_nothing():
    assert told(("业务回顾", "新开门店 12 家。")) is None
    only = "公司于本季度继续产生正向经营现金流及扣除资本开支后的正向经营现金流。"  # 没说是多少，也只有这一句
    assert lines(told(("业务回顾", only))) == [(0, only)]


def test_why_it_fell_is_told_after_the_two_rows():
    reason = "经营活动产生的现金流量净额较上年同期下降30.8%，主要系采购支出增加，原材料价格上涨。"
    said = told(BOOKS, ("主要会计数据变动的原因", reason), why=True)
    assert said.explained and said.more[-1] == (1, reason) and len(said.more) == 2
    plain = told(BOOKS, why=True)
    assert not plain.explained and len(plain.more) == 1


@pytest.mark.parametrize(("words", "only"), [
    ("自由现金流", True), ("FCF", True), ("现金流", False), ("经营现金流", False), ("自由现金流 毛利率", False)])
def test_only_free_cash_flow_asked_alone_is_replaced(words, only):
    groups = about([(1.0, names) for _said, names in metric.asked(words)])
    assert free_cash.asked(groups) == only
