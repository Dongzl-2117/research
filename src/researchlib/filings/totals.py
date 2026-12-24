"""港股报表里没写名字的合计行，切段落时配上名字。

腾讯的资产负债表，「流动资产」底下列了十来样，最后一行只印着「708,144」，没有「流动资产合计」几个字；美团、小米、快手、
泡泡玛特、中国移动都这么印。看着原件认得出来，切成段落就不知道是什么了，搜「流动比率」「流动资产合计」也搜不到。

只认加得上的：上面挨着的几行，每一列加起来都正好等于它。名字写在〔〕里（「〔流动资产合计〕：……」），是程序配的，
公司没写；文章页上的表照原件空着。
"""

from __future__ import annotations

import re
from collections.abc import Sequence

Row = tuple[str, ...]
Values = list[float | None]

_AMOUNT = re.compile(r"([（(]?)\s*([-–—－−]?)\s*(\d[\d,]*+(?:\.(\d++))?)\s*[)）]?")
_NOTHING = re.compile(r"[-–—－−\s]+")  # 一道横杠，是零
_NOTE_COLUMN = re.compile(r"附?注(?:编号)?|notes?", re.I)
_TOTAL = re.compile(r"小计|合计|总计|总[额值]|净[额值]$|^总")
_NOT_A_THING = re.compile(r"应占|[下以]列|[以如]下|^其中")  # 「下列人士应占：」底下几行加起来，是上面那一行的利润
_ASIDE = re.compile(r"[（(][^（）()]*+[）)]|[¹²³⁴⁵⁶⁷⁸⁹⁰⁽⁾*＊†#]")
_LONGEST = 14  # 比这还长的小标题不拿来起名字，只写「合计」


def named(columns: Row, rows: Sequence[Row]) -> tuple[Row, ...]:
    """没写名字的合计行，第一格写上「〔流动资产合计〕」，别的行原样。"""
    if all(row[0].strip() or not any(row[1:]) for row in rows):
        return tuple(rows)
    names = _names(columns, rows)
    return tuple((f"〔{names[at]}〕", *row[1:]) if at in names else row for at, row in enumerate(rows))


def _names(columns: Row, rows: Sequence[Row]) -> dict[int, str]:
    """{没写名字的合计在第几行: 名字}。"""
    kept = [index for index in range(1, len(columns)) if not _NOTE_COLUMN.fullmatch(columns[index].strip())]
    table = [[_value(row[index]) for index in kept] for row in rows]
    starts: dict[int, int] = {}  # {核过的合计在第几行: 从第几行管起，连它的小标题}
    found = {}
    for at, row in enumerate(rows):
        bare = not row[0].strip()
        if not any(table[at]) or not bare and not _TOTAL.search(row[0]):
            continue
        added = _added(table, starts, at, [_last_digit(row[index]) for index in kept])
        if added is None:
            continue
        first, one_group = added
        headed = _headed(table, first)
        starts[at] = first - headed
        if bare:
            found[at] = _name(rows[first - 1][0] if headed and one_group else "", rows[first:at])
    return found


def _value(cell: str) -> float | None:
    """格子里的数。空着的、写着字的不是数。"""
    if match := _AMOUNT.fullmatch(cell.strip()):
        number = float(match[3].replace(",", ""))
        return -number if match[1] or match[2] else number
    return 0.0 if cell and _NOTHING.fullmatch(cell) else None


def _last_digit(cell: str) -> float:
    """这个数写到哪一位：「3,876.3」是 0.1。"""
    match = _AMOUNT.fullmatch(cell.strip())
    return 10.0 ** -len(match[4] or "") if match else 1.0


def _filled(values: Values) -> bool:
    return any(value is not None for value in values)


def _headed(table: Sequence[Values], at: int) -> bool:
    """上一行是小标题，没有数。"""
    return at > 0 and not _filled(table[at - 1])


def _added(
        table: Sequence[Values], starts: dict[int, int], at: int, digits: Sequence[float]) -> tuple[int, bool] | None:
    """从第几行加到 at 的上一行，每一列都正好等于 at 这一行；中间没有别的小标题，是一组的。加不上的是 None。

    往上碰到核过的合计，拿它当一行，它底下的不再加一遍。只有一行的，要紧跟在小标题下面：不然和上一行一样的数都成了合计。
    """
    total = [0.0] * len(digits)
    count, index, one_group = 0, at - 1, True
    while index >= 0:
        if not _filled(table[index]):
            index, one_group = index - 1, False
            continue
        total = [so_far + (value or 0.0) for so_far, value in zip(total, table[index], strict=True)]
        count, first = count + 1, starts.get(index, index)
        if (count > 1 or _headed(table, first)) and all(
                value is None or abs(so_far - value) < 0.6 * digit
                for so_far, value, digit in zip(total, table[at], digits, strict=True)):
            while first and _filled(table[first - 1]) and not any(table[first - 1]):  # 上面还有几行都是横杠的
                first -= 1
            return first, one_group
        index = first - 1
    return None


def _name(title: str, added: Sequence[Row]) -> str:
    """「流动资产」底下几行加起来的，是「流动资产合计」。"""
    name = _ASIDE.sub("", _ASIDE.sub("", title)).strip("：:-－–— ")
    if not name or len(name) > _LONGEST or _NOT_A_THING.search(name):
        return "净额" if any(row[0].startswith("减") for row in added) else "合计"
    return name if _TOTAL.search(name) else f"{name}合计"
