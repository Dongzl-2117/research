"""从收入到净利润：净利润没跟着收入一起涨跌，是哪几项闹的，各多少钱。

腾讯 2026 年第三季度收入多 7.5%，净利润只多 0.8%。利润表从毛利往下一行行加：一般及行政开支多 29%，比跟着收入涨多花了
73 亿元，是最大的一项。公司怎么解释这一项，再到讨论里找（causes.of_items）。

一行行加到净利润，这一期和上年同期两栏都正好对上，才算读对了；对不上的整份不讲。正的负的先看怎么写（带括号的是花出去的），
没写括号的看名字，到下一个合计对不上，就试着翻一两行。

纯文字，不连库、不调模型。
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from itertools import combinations
from typing import NamedTuple

from researchlib.filings import accounts
from researchlib.filings.ledger import GROSS, NET, REVENUE, Column, Ledger, Line, Reader

MARGIN = "毛利率"
MINORITY = "少数股东分走的"
# 对得上：四舍五入到百万，十来行加起来，差不到收入的万分之四。
CLOSE = 4e-4
STILL = 0.02  # 比去年多了少了不到这么多，算没动

_PREFIX = re.compile(
    r"^(?:[一二三四五六七八九十]+、|[（(][一二三四五六七八九十]+[）)]|[加减][：:]|其中[：:]|\d+[.．、])\s*")
_PART_OF = re.compile(r"^\s*(?:其中|包括|including\b|of which\b)", re.I)
_COST = re.compile(
    r"成本|费用|开支|支出|税|亏损|损失|减值|折旧|摊销|\bcosts?\b|expenses?|\btax|provision|impairment"
    r"|amortization|depreciation|development|administrative|marketing|fulfillment|infrastructure|benefits"
    r"|restructuring|losses and", re.I)
_GAIN = re.compile(
    r"收益|溢利|盈利|利得|收入|“?[-－—–]”?号填列|\bincome \(|gains?|earnings|\bincome\b(?! tax)", re.I)
_WHOSE = re.compile("(?:联营|合营)[^：:]{0,8}$")
_EARNED = re.compile("[（(]?(?:盈利|溢利|亏损|利润|收益)")
_FINANCE_IN = re.compile("(?:财务|融资)收[入益]")
_FINANCE_OUT = re.compile("(?:财务|融资)(?:成本|费用|开支|支出)")
# 几行加起来的，没有名字的也是。
_SUM = re.compile(r"^$|^total\b|(?:总额|合计|总计|小计)(?:[，,]?净额|[（(]净额[）)])?$|(?:总额|合计|总计)〕$", re.I)
_SALES_COST = re.compile(
    r"^(?:营业|销售|收入)成本|^costs? of (?:sales|goods|products?|revenues?|services|merchandise)", re.I)
_CHINA_SHAPE = re.compile(r"营业总收入|^[一二]、营业收入|^(?:其中|减)[：:]\s*营业成本")
# A 股的利润表各家一样，只认这几行；「其中：」下面的利息费用、对联营企业的投资收益，已经算在上一行里。
_CHINA = re.compile(
    r"(?:营业|其他业务)成本|利息支出|手续费及佣金支出|赔付支出|提取保险|营业?税金及附加|税金及附加|业务及管理费|(?:销售|管理|研发)费用"
    r"|财务[（(]?(?:费用|收入)|其他收益|投资[（(]?[收损]|净敞口|公允价值变动|(?:信用|资产|其他资产)减值|资产处置|汇兑|营业外[收支]|所得税")


class Item(NamedTuple):
    """一项。name：利润表上的行名；now、last：这一期、上年同期让利润多了多少整元（花出去的是负数）；at：在第几段。
    毛利率这一项，now、last 是毛利。"""

    name: str
    now: float
    last: float
    at: int


@dataclass(frozen=True)
class Bridge:
    """months：几个月的；revenue、net：这一期、上年同期的收入和净利润；items：从收入到净利润的各项，加起来正好是净利润。"""

    months: int
    revenue: tuple[float, float]
    net: tuple[float, float]
    items: tuple[Item, ...]

    @property
    def scale(self) -> float:
        """收入是上年同期的几倍。上年亏着的，不按收入放大，直接比。"""
        return self.revenue[0] / self.revenue[1] if self.net[1] > 0 else 1.0

    @property
    def pull(self) -> float:
        """净利润比跟着收入一起涨跌多了多少，少了是负数。"""
        return self.net[0] - self.net[1] * self.scale

    def pulled(self, item: Item) -> float:
        return item.now - item.last * self.scale

    def most(self, count: int, least: float) -> list[Item]:
        """让净利润没跟着收入走的头几项：往同一头拉、至少拉了那一截的 least 的，拉得多的在前。和去年差不多的（折旧还是
        1,420 亿元）不算，它没动。"""
        same = [
            item for item in self.items
            if self.pulled(item) * self.pull > 0 and abs(self.pulled(item)) >= abs(self.pull) * least
            and (item.name == MARGIN or abs(item.now - item.last) >= abs(item.last) * STILL)]
        return sorted(same, key=lambda item: -abs(self.pulled(item)))[:count]


@dataclass
class _Row:
    label: str
    now: float
    last: float
    at: int = 0

    def close(self, now: float, last: float, within: float) -> bool:
        return abs(self.now - now) <= within and abs(self.last - last) <= within


def read(reader: Reader, ledger: Ledger, months: int) -> Bridge | None:
    """这几个月的。利润表上没有这几个月的、加不到净利润的是 None。"""
    sold, owned = (_two(ledger, item, months) for item in (REVENUE, NET))
    if sold is None or owned is None or min(sold) <= 0:
        return None
    rows = [row for line in reader.income if (row := _row(reader, line, months))]
    within = abs(sold[0]) * CLOSE
    # 海尔智家在香港发的季度公告，利润表是 A 股的样子。
    china = any(_CHINA_SHAPE.search(row.label) for row in rows)
    gross = _two(ledger, GROSS, months)
    start, after = _start(rows, sold, gross, within, china)
    for end in range(after, len(rows)) if start else ():
        # 「应占联营公司溢利」也叫溢利，加不到它那里去，接着往下找。
        if "利润" not in accounts.kinds(rows[end].label + "：1"):
            continue
        signed = _signed(rows[after:end], start, rows[end], within, china)
        if signed is None:
            continue
        if not rows[end].close(*owned, within):
            signed.append(_Row(MINORITY, owned[0] - rows[end].now, owned[1] - rows[end].last, rows[end].at))
        return Bridge(months, sold, owned, _whole(signed, start, gross is not None))
    return None


def _start(
    rows: Sequence[_Row], sold: tuple[float, float], gross: tuple[float, float] | None, within: float, china: bool,
) -> tuple[_Row | None, int]:
    """从哪一行加起，它下面是第几行。写着毛利的从毛利加起，成本不用再算。A 股没有毛利那一行，从营业总收入加起，里面还有
    利息收入，成本也是连着它们减的。"""
    for at, row in enumerate(rows):
        if gross and "毛利" in accounts.kinds(row.label + "：1") and row.close(*gross, within):
            return _Row(MARGIN, row.now, row.last, row.at), at + 1
    if china:
        for at, row in enumerate(rows):
            if "营业总收入" in row.label:
                return row, at + 1
    last = max((at for at, row in enumerate(rows) if row.close(*sold, within)), default=-1)
    return (rows[last], last + 1) if last >= 0 else (None, 0)


def _whole(signed: list[_Row], start: _Row, gross: bool) -> tuple[Item, ...]:
    """从收入加起的，成本和收入合成毛利一项；银行、伯克希尔没有毛利，各项成本照列。"""
    if start.label == MARGIN:
        signed = [start, *signed]
    elif costs := [row for row in signed if gross and _SALES_COST.search(_bare(row.label))]:
        left = (start.now + sum(row.now for row in costs), start.last + sum(row.last for row in costs))
        signed = [_Row(MARGIN, *left, costs[0].at), *(row for row in signed if row not in costs)]
    return tuple(Item(_bare(row.label), row.now, row.last, row.at) for row in _netted(signed))


def _netted(rows: Sequence[_Row]) -> Iterator[_Row]:
    """挨着的「财务收入」「财务成本」合成一项：公司讲的是两样相抵以后的。"""
    before: _Row | None = None
    for row in rows:
        if before and _FINANCE_IN.fullmatch(_bare(before.label)) and _FINANCE_OUT.fullmatch(_bare(row.label)):
            both = (before.now + row.now, before.last + row.last)
            yield _Row(f"{row.label[:2]}{'成本' if max(both) <= 0 else '收支'}净额", *both, row.at)
            before = None
            continue
        if before:
            yield before
        before = row
    if before:
        yield before


def _signed(rows: Sequence[_Row], start: _Row, end: _Row, within: float, china: bool) -> list[_Row] | None:
    """各项让利润多了（正）、少了（负）多少。从 start 加起，遇到合计核一次，最后要正好是净利润。"""
    now, last = start.now, start.last
    settled: list[_Row] = []
    pending: list[_Row] = []
    for row in (*rows, end):
        if row is end or not _known(row, china):
            fixed = _fit(pending, (now, last), row, within)
            if fixed is not None:  # 是个合计
                now, last = now + sum(one.now for one in fixed), last + sum(one.last for one in fixed)
                settled += fixed
                pending = []
                continue
            if row is end:
                return None
        if china:
            if _known(row, china):
                pending.append(_guess(row))
        elif not _PART_OF.search(row.label) and not _SUM.search(_bare(row.label)):
            # 「融资收入－净额」是上面的融资收入、融资开支两行加起来的，只留它。
            pending = [*pending[:len(pending) - _adds(row, pending)], _guess(row)]
    return settled


def _known(row: _Row, china: bool) -> bool:
    return china and _CHINA.match(_PREFIX.sub("", row.label)) is not None


def spent(name: str) -> bool:
    """这一项是花出去的（成本、费用、税），还是赚进来的（收益、收入）。"""
    return _COST.search(name) is not None and _GAIN.search(name) is None


def _guess(row: _Row) -> _Row:
    turned = spent(row.label) and row.now >= 0 and row.last >= 0
    return _Row(row.label, -row.now if turned else row.now, -row.last if turned else row.last, row.at)


def _fit(pending: Sequence[_Row], before: tuple[float, float], whole: _Row, within: float) -> list[_Row] | None:
    """前面加到 before，再加上 pending 这几行，正好是 whole。对不上的，试着把一两行反过来。"""
    for flips in range(min(len(pending), 3) + 1):
        for turned in combinations(range(len(pending)), flips):
            rows = [_Row(row.label, -row.now, -row.last, row.at) if at in turned else row
                    for at, row in enumerate(pending)]
            if whole.close(before[0] + sum(row.now for row in rows), before[1] + sum(row.last for row in rows), within):
                return rows
    return None


def _adds(row: _Row, pending: Sequence[_Row]) -> int:
    """这一行是上面挨着的几行加起来的，是几行。不是的是 0。"""
    near = 2e-3 * max(abs(row.now), abs(row.last))
    now = last = 0.0
    for count, one in enumerate(reversed(pending), 1):
        now, last = now + one.now, last + one.last
        if count > 1 and (row.close(now, last, near) or row.close(-now, -last, near)):
            return count
    return 0


def _row(reader: Reader, line: Line, months: int) -> _Row | None:
    """这一行这一期、上年同期的数。只写了一期的（一次性的），另一期是 0。"""
    cells = reader.cells(line)
    now, last = (cells.get(Column(months, back)) for back in (0, 1))
    if now is None and last is None:
        return None
    label = line.cells.label
    if _WHOSE.search(line.under) and _EARNED.match(label):  # 「分占联营公司及合营公司」下面一行「盈利╱（亏损）净额」
        label = line.under + label
    return _Row(label, now.value if now else 0.0, last.value if last else 0.0, line.at)


def _two(ledger: Ledger, item: str, months: int) -> tuple[float, float] | None:
    series = ledger.figures.get(item, {}).get(months, ())
    return (series[0].value, series[1].value) if len(series) > 1 and series[0] and series[1] else None


def _bare(label: str) -> str:
    return re.sub(r"[（(][^（）()]*号填列[）)]", "", _PREFIX.sub("", label)).strip()


