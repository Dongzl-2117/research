"""问的是公司哪一期的数、哪一份财报（「腾讯三季度赚了多少」「拼多多去年净利润」「英伟达最近一季数据中心收入」），写那一期的
文章是什么时候登的。

2022 年的文章里也写着「三季度」「净利润」，字字都对得上，说的是另一年。一期结束以后的一年里写「三季度」，说的才是它。
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from researchlib.filings.asked import Asked, yearly

_SHANGHAI = ZoneInfo("Asia/Shanghai")
_A_YEAR = timedelta(days=365)
# 一季度结束到年底还有这么久：问「2025年」的，那一年里跟着一份份季报写的也算。
_AFTER_THE_FIRST_QUARTER = timedelta(days=275)
# 一期结束以后，最早这么多天有人登财报。
_SOONEST = timedelta(days=14)
# 自然年的几期，标题照 notices 的写法，好拿 Asked.fits 去对。
_QUARTERS = (("第四季度及全年", 12, 31), ("第三季度", 9, 30), ("第二季度及中期", 6, 30), ("第一季度", 3, 31))
_YEARS_BACK = 15


@dataclass(frozen=True)
class Window:
    """写那一期的文章，是 since 到 until 登的。years 是读者写明了的那几年，没说是第几季度才有。"""

    since: date
    until: date
    years: frozenset[int] = frozenset()

    def covers(self, published: datetime | None, text: str) -> bool:
        """这一段说的多半就是那一期。别的时候登的，写着那一年也算：「这 4 年的利润：2022：627.17 亿元」。"""
        if published is not None and self.since <= published.astimezone(_SHANGHAI).date() <= self.until:
            return True
        return any(re.search(rf"(?<!\d)(?:{year}(?!\d)|{year % 100:02d}\s?年)", text) for year in self.years)

    def years_off(self, published: datetime | None) -> float:
        """不是那时候登的，隔了几年：早了、晚了都算。哪天登的不知道，当成隔得很远。"""
        if published is None:
            return math.inf
        day = published.astimezone(_SHANGHAI).date()
        return max((self.since - day).days, (day - self.until).days, 0) / 365

    def joined(self, other: Window) -> Window:
        """几家公司一起问的，哪一家的都算。"""
        return Window(min(self.since, other.since), max(self.until, other.until), self.years | other.years)


def window(found: Asked | None, filings: Iterable[tuple[str, date]], today: date) -> Window | None:
    """found 是怎么问的（asked），没说是什么时候的、要好几期的是 None。

    filings 是问到的那家公司的几份财报（标题, 报告期最后一天），新的在前。没收它的财报、收了的里面没有那一期的，照
    自然年算。
    """
    if found is None or not found.timely:
        return None
    fits = _fitting(found, filings) or _fitting(found, _calendar(today))
    if not fits:
        return None
    if not found.years:
        fits = fits[:1]
    ends = [end for _title, end in fits]
    since = min(ends) + timedelta(days=1)
    if found.years and not found.periods and (whole := [end for title, end in fits if yearly(title)]):
        since = min(since, min(whole) - _AFTER_THE_FIRST_QUARTER)
    return Window(since, max(ends) + _A_YEAR, frozenset() if found.periods else found.years)


def _fitting(found: Asked, filings: Iterable[tuple[str, date]]) -> Sequence[tuple[str, date]]:
    return [(title, end) for title, end in filings if found.fits(title)]


def _calendar(today: date) -> Iterable[tuple[str, date]]:
    for year in range(today.year, today.year - _YEARS_BACK, -1):
        for name, month, day in _QUARTERS:
            if (end := date(year, month, day)) + _SOONEST <= today:
                yield f"某某{year}年{name}业绩公告", end
