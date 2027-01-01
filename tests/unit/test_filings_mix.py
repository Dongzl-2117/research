"""收入从哪几块业务来：认得出问法，照分好的几块到原文里把那几行找回来。公司和数字都是编的。"""

from dataclasses import replace

import pytest

from filing_samples import HK_INCOME, QUARTER, US_INCOME, chunks, reader, split
from researchlib.filings import mix
from researchlib.filings.split import BUSINESS
from researchlib.filings.split import read as read_splits

UNIT = "（截至9月30日止三个月，人民币百万元）"


def told(*parts: tuple[str, str]) -> list[tuple[int, str]]:
    book = reader(QUARTER, *parts)
    by_business, = (one for one in read_splits(book, book.ledger()) if one.by == BUSINESS)
    return mix.told(chunks(*parts), by_business)


@pytest.mark.parametrize("words", [
    "收入构成", "业务收入构成是什么样的", "各业务收入占比", "分业务的营收", "哪块业务最赚钱", "哪个板块最大",
    "钱从哪来", "收入主要来自哪里", "靠什么业务赚钱", "revenue mix", "revenue by segment",
    "还有什么收入", "有哪些收入", "收入都有哪些", "收入有哪几块", "有什么收入来源",
    " 收入占比", " 业务收入占比", " 营收比重", " 其他业务收入"])
def test_asking_where_the_money_comes_from(words):
    assert mix.mentioned(words)


@pytest.mark.parametrize("words", [
    "收入", "收入为什么下降", "云业务收入", "怎么赚钱", "主要业务", "现金流来源", "成本构成",
    "收入有什么变化", "收入有多少", "还有什么收入增长点", "有什么业务",
    # 说了是哪一块的，问的是这一块占几成。
    "云业务收入占比", "服务收入占比", "海外收入占比"])
def test_asking_for_something_else(words):
    assert not mix.mentioned(words)


@pytest.mark.parametrize(("words", "left"), [
    ("收入构成 占比多少", ""), ("各业务的收入分别是多少", ""), ("云业务 收入构成", "云"),
    ("海外 收入来源", "海外")])
def test_what_else_was_asked(words, left):
    rest = mix.besides(words)
    assert len(rest) == len(words) and rest.strip() == left


def test_the_rows_come_in_the_order_written_with_the_total_after_them():
    """占不到百分之一的「其他」不列。"""
    rows = ("雨衣：2026年 250；2025年 250", "雨伞：2026年 700；2025年 500", "伞套：2026年 46；2025年 46")
    total = "收入总额：2026年 1,000；2025年 800"
    body = "\n".join((UNIT, *rows, "其他：2026年 4；2025年 4", total))
    assert told(HK_INCOME, ("管理层讨论 › 收入", body)) == [(1, line) for line in (*rows, total)]


def test_businesses_written_across_the_top_are_one_row():
    def row(year: int, *sold: str) -> str:
        names = ("雨具", "维修", "总计")
        return "收入：" + "；".join(
            f"截至{year}年9月30日止三个月 {name} {one}" for name, one in zip(names, sold, strict=True))

    now, last = row(2026, "800", "200", "1,000"), row(2025, "700", "100", "800")
    assert told(HK_INCOME, ("财务资料 › 分部资料", f"（人民币百万元）\n{now}\n{last}")) == [(1, now)]


def test_each_business_in_a_section_of_its_own():
    """美股的写法：一块业务一节，行名都是 Net sales，说的是哪一块写在标题里。"""
    rows = ["Net sales〔收入〕：2026年9月30日止三个月 $3,500；2025年9月30日止三个月 $2,900",
            "Net sales〔收入〕：2026年9月30日止三个月 $1,500；2025年9月30日止三个月 $1,100"]
    parts = [US_INCOME] + [
        (f"Results by Segment › {name}", f"（in millions〔百万美元〕）\n{line}")
        for name, line in zip(("Umbrellas", "Raincoats"), rows, strict=True)]
    found = split(("Umbrellas", 35, 29), ("Raincoats", 15, 11))
    found = replace(found, parts=tuple(replace(part, at=at) for at, part in enumerate(found.parts, 1)))
    assert mix.told(chunks(*parts), found) == [*enumerate(rows, 1)]


def test_a_business_that_is_nowhere_in_the_text_gives_nothing():
    found = split(("雨伞", 7, 5), ("雨衣", 3, 3))  # 在第 10、11 段
    parts = [("封面", "示例雨伞")] * 10 + [
        ("收入", f"{UNIT}\n雨伞：2026年 700；2025年 500"), ("收入", f"{UNIT}\n别的：2026年 9；2025年 8")]
    assert mix.told(chunks(*parts), found) == []


def test_one_business_with_nearly_all_the_sales_tells_nothing():
    assert mix.tells(split(("雨伞", 7, 5), ("雨衣", 3, 3)))
    assert not mix.tells(split(("雨伞", 99, 90), ("其他", 1, 1))) and not mix.tells(None)
    # 问的就是还有哪几块，小的一块也要看。
    assert mix.tells(split(("雨伞", 98, 90), ("其他", 2, 1)), asked=True)
    assert not mix.tells(split(("雨伞", 100, 90)), asked=True) and not mix.tells(None, asked=True)
