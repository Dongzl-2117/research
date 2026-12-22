"""两个数写法不一样、意思一样的认得出来，差了的、说的是别的东西的认得出不一样（ask_numbers）。"""

from decimal import Decimal

import pytest

from researchlib import ask_numbers
from researchlib.citecheck import passage_numbers, unmatched_numbers
from researchlib.financial_evidence import numbers


def _found(claim: str, source: str) -> bool:
    """正文这一句里的每个数，资料里是不是都有。"""
    pairs, bare = passage_numbers({"text": source}), ask_numbers.unmarked(source)
    claimed = unmatched_numbers(claim, set())
    assert claimed, claim
    hundred = ask_numbers.per_hundred(claim)
    return all(
        ask_numbers.same(number, claim, pairs, bare, hundred=hundred)
        for number in claimed if not (number.value == 100 and number.unit == "元")
    )


@pytest.mark.parametrize(("claim", "source"), [
    # 价钱省了「元」。
    ("一只卖到 129 元", "新款定价 129，比上一代高"),
    ("薪资只给到 9000 元", "别家给一万二，他们薪资只给到 9000，"),
    ("4.9 元包邮", "4.9 包邮的纸巾"),
    ("新增采购 3493 亿美元", "其中 3493 亿不能取消"),
    # 百分之几讲成每 100 元几元，几百个百分点讲成几倍。
    ("每收 100 元，剩下 32 元毛利", "毛利率 32.4%"),
    ("每收 100 元，剩下 32.4 元毛利", "毛利率 32.4%"),
    ("收入是原来的 3 倍", "收入同比增长 204.4%"),
    ("收入是原来的 3 倍多", "收入同比增长 238%"),
    ("占了 30%多", "占比 36.2%"),
    ("利润涨了 350%", "利润增长 3.5 倍"),
    # 去了零头、四舍五入。
    ("市值 1750 亿元", "市值 1749 亿元"),
    ("比最高点低 58%", "较最高点下跌 58.2%"),
    ("一年卖出 30 多亿元", "全年收入 38.1 亿元"),
    ("开店花掉近 70 亿元", "资本开支 68.2 亿元"),
    ("一年约 20 亿元", "一年 19.3 亿元"),
    ("150 元左右开始买", "148 元买了一些"),
])
def test_the_same_number_written_another_way_is_found(claim, source):
    assert _found(claim, source)


@pytest.mark.parametrize(("claim", "source"), [
    ("一只卖到 129 元", "库存 129 天"),
    ("一只卖到 129 元", "一共签了 129 名艺术家"),
    ("一只卖到 2021 元", "2021 年上市"),
    ("一只卖到 129 元", "上一代 119，再上一代 99"),
    ("剩下 32 元毛利", "毛利率 32.4%"),
    ("每收 100 元，剩下 35 元毛利", "毛利率 32.4%"),
    ("市值 1700 亿元", "市值 1749 亿元"),
    ("比最高点低 58%", "较最高点下跌 52.4%"),
    ("亏损 21 亿元", "亏损 21 亿美元"),
    ("一年卖出 30 多亿元", "全年收入 48.1 亿元"),
    ("开店花掉近 70 亿元", "资本开支 48.2 亿元"),
    ("收入涨到 5 倍", "收入同比增长 204.4%"),
])
def test_a_different_number_or_a_different_thing_is_not(claim, source):
    assert not _found(claim, source)


def test_prices_without_a_unit_are_told_from_counts_and_years():
    text = "2019 年签了 350 名艺术家，库存 28 天。标准款 99，周边 4.9 包邮，10:30 开售，第 12 页，占 20%，薪资 9,000。"
    assert ask_numbers.unmarked(text) == {Decimal("99"), Decimal("4.9"), Decimal("9000")}
    assert ask_numbers.unmarked("") == frozenset()


def test_cells_take_the_unit_from_their_heading_or_from_their_row():
    assert ask_numbers.with_units("| 2025 年 | 187.1 | 70% |", "| 年份 | 收入（亿元） | 毛利率 |") == (
        "| 2025 年 | 187.1亿元 | 70% |"
    )
    # 单位写在这一行的开头。写着字的格子不动。
    assert ask_numbers.with_units("| 收入（亿元） | 45.0 | 约 187.1 | 没公布 |", "| | 2021 | 2025 | 2026 |") == (
        "| 收入（亿元） | 45.0亿元 | 约 187.1亿元 | 没公布 |"
    )
    # 写在左上角：几年的表，和「每收 100 元」的表。左上角空着的不从别的列借。
    assert ask_numbers.with_units("| 甲 | 45.0 | 187.1 |", "| 收入（亿元） | 2021 年 | 2025 年 |") == (
        "| 甲 | 45.0亿元 | 187.1亿元 |"
    )
    assert ask_numbers.with_units("| 甲 | 89 | −2 |", "| 每卖 100 美元 | 进货 | 剩下 |") == "| 甲 | 89美元 | −2美元 |"
    assert ask_numbers.with_units("| 甲 | 45.0 | 70 |", "| | 收入（亿元） | 毛利率 |") == "| 甲 | 45.0亿元 | 70 |"
    plain = "| 门店 | 45 | 187 |"
    assert ask_numbers.with_units(plain, "| | 2021 | 2025 |") == plain
    assert ask_numbers.with_units("| 多出来的一格 | 1 | 2 | 3 |", "| 甲 |") == "| 多出来的一格 | 1 | 2 | 3 |"


@pytest.mark.parametrize(("claim", "formula", "found"), [
    ("一年要花 650 美元", "65/0.1=650", True),
    ("收入的 58%", "(382-160)/382=0.581", True),
    ("一年涨 4.6%", "25/23.9=1.046", True),
    ("投进去 333 亿元", "333-256=77", True),
    # 括号里先算出来的那一步。
    ("一天少卖 222 亿元", "(382-160)/382=58.1%", True),
    ("一年多出 38 亿元", "100-12=88；88-50=38", True),
    ("回报率 23%", "77/333=0.231", True),
    ("回报率 32%", "77/333=0.231", False),
    ("一年要花 750 美元", "65/0.1=650", False),
])
def test_numbers_taken_from_a_sum_beside_them(claim, formula, found):
    [number] = unmatched_numbers(claim, set())
    assert ask_numbers.from_sum(number, claim, formula) is found


@pytest.mark.parametrize("formula", [
    "20%-12%=8个百分点", "20%-12%=8", "20%-12%=8%", "100-32.4=67.6", "1400亿/1070万=1.31万", "2^10=1024",
    "500万*0.44=220万", "38.2/6≈6.4", "1749亿/45.4亿=38.5", "100-12=88；88-9=79",
])
def test_right_sums_have_nothing_to_report(formula):
    assert ask_numbers.sum_problem(formula) == ""


@pytest.mark.parametrize(("formula", "told"), [
    ("20%-12%=9个百分点", "算错了"), ("65/0.1=750", "左边等于 650"), ("收入除以人数=3", "看不懂"), ("65/0", "看不懂"),
    ("100-12=88；88-9=70", "88-9=70"),
])
def test_wrong_sums_say_what_is_wrong(formula, told):
    assert told in ask_numbers.sum_problem(formula)


@pytest.mark.parametrize(("row", "total"), [
    ("| 甲 | 27元 | 42元 | | 31元 |", 100), ("| 乙 | 27元 | 42元 | 54元 | -23元 |", 100),
    ("| 丙 | 27元 | 42元 | 0元 | 9元 |", 78),
    ("| 丁 | 89元 | 11% | 9% | 2元 |", None), ("| 戊 | 没公布 | 42元 | 0元 | 9元 |", None),
])
def test_rows_that_split_a_hundred_are_added_up(row, total):
    assert ask_numbers.hundred_total(row, "| 每收 100 元 | 房租 | 水电 | 工资 | 剩下 |") == total
    assert ask_numbers.hundred_total(row, "| 门店 | 房租 | 水电 | 工资 | 剩下 |") is None


def test_shares_of_a_hundred_are_rounded_to_whole_yuan():
    [number] = list(numbers("9元"))
    assert ask_numbers.same(number, "9元", {(Decimal("9.4"), "%")}, hundred=True)
    assert not ask_numbers.same(number, "9元", {(Decimal("9.6"), "%")}, hundred=True)
    assert ask_numbers.from_sum(number, "9元", "2.45/26=0.094", hundred=True)
    assert not ask_numbers.from_sum(number, "9元", "2.6/26=0.1", hundred=True)
