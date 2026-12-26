"""问的是公司哪一期的数，写那一期的文章是什么时候登的。公司是编的。"""

from datetime import UTC, date, datetime

import pytest

from researchlib.filings.asked import asked
from researchlib.filings.that_time import Window, window

TODAY = date(2026, 12, 23)
HK = [("示例2026年第三季度业绩公告", date(2026, 9, 30)), ("示例2026年第二季度及中期业绩公告", date(2026, 6, 30)),
      ("示例2026年第一季度业绩公告", date(2026, 3, 31)), ("示例2025年第四季度及全年业绩公告", date(2025, 12, 31)),
      ("示例2025年第三季度业绩公告", date(2025, 9, 30))]
US = [("示例2027财年第一季度报告（截至2026年10月）", date(2026, 10, 25)),
      ("示例2026财年年度报告（截至2026年7月）", date(2026, 7, 26))]


@pytest.mark.parametrize(("text", "filings", "since", "until"), [
    # 三季度结束以后的一年里写「三季度」，说的才是它。没说哪一年的是最近那一次。
    (" 三季度 财报", HK, date(2026, 10, 1), date(2027, 9, 30)),
    (" 2025年三季度 财报", HK, date(2025, 10, 1), date(2026, 9, 30)),
    (" 最近一季 财报", HK, date(2026, 10, 1), date(2027, 9, 30)),
    (" 业绩怎么样", HK, date(2026, 10, 1), date(2027, 9, 30)),
    (" 最近一季 财报", US, date(2026, 10, 26), date(2027, 10, 25)),
    # 问一整年的，那一年里跟着一份份季报写的也算。
    (" 去年 财报", HK, date(2025, 3, 31), date(2026, 12, 31)),
    # 没收它的财报，照自然年：四季度还没过完，最近一期是三季度。
    (" 三季度 财报", [], date(2026, 10, 1), date(2027, 9, 30)),
    (" 上半年 财报", [], date(2026, 7, 1), date(2027, 6, 30)),
    (" 最近一季 财报", [], date(2026, 10, 1), date(2027, 9, 30)),
    (" 2022年 财报", HK, date(2022, 3, 31), date(2023, 12, 31)),
])
def test_when_the_articles_about_a_period_were_written(text, filings, since, until):
    found = window(asked(text, TODAY), filings, TODAY)
    assert (found.since, found.until) == (since, until)


@pytest.mark.parametrize("text", [" 财报", " 年报", " 历年财报", " 近三年财报", " 毛利率"])
def test_no_particular_time(text):
    assert window(asked(text, TODAY), HK, TODAY) is None


def test_a_year_written_out_counts_whenever_it_was_written():
    """「这 4 年的利润：2022：627.17 亿元」是 2026 年写的，说的也有 2022 年。说了第几季度的，写着年份不够。"""
    def written(day: int, month: int, year: int) -> datetime:
        return datetime(year, month, day, tzinfo=UTC)

    whole = window(asked(" 2022年 财报", TODAY), HK, TODAY)
    assert whole.covers(written(1, 5, 2023), "净利润") and not whole.covers(written(1, 5, 2026), "净利润")
    assert whole.covers(written(1, 5, 2026), "2022：627 亿元") and whole.covers(None, "22 年的净利润")
    assert not whole.covers(written(1, 5, 2026), "120220 件") and not whole.covers(None, "净利润")
    quarter = window(asked(" 2025年三季度 财报", TODAY), HK, TODAY)
    assert not quarter.covers(written(1, 12, 2026), "2025 年") and quarter.covers(written(1, 12, 2025), "")
    # 登的日子照北京时间算。
    assert quarter.covers(datetime(2025, 9, 30, 17, tzinfo=UTC), "")


def test_how_far_from_that_time_something_was_written():
    """去年这时候写的，比 2016 年写的近。那时候写的是 0，哪天写的不知道当成最远。"""
    quarter = window(asked(" 三季度 财报", TODAY), HK, TODAY)
    last_year, long_ago, later, then = (quarter.years_off(datetime(year, 11, 1, 12, tzinfo=UTC))
                                        for year in (2025, 2016, 2028, 2026))
    assert then == 0 and 0.8 < last_year < 1 < later < 1.2 and long_ago > 9
    assert quarter.years_off(None) > long_ago


def test_two_companies_asked_together():
    one = Window(date(2026, 10, 1), date(2027, 9, 30))
    two = Window(date(2026, 8, 1), date(2027, 7, 31), frozenset({2026}))
    assert one.joined(two) == Window(date(2026, 8, 1), date(2027, 9, 30), frozenset({2026}))
