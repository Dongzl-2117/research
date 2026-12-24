"""一份财报里，公司的收入分成哪几块：各块多少、上年同期多少、毛利率多少，写在第几段。公司页「钱从哪几块业务来」用。

一份财报里挨着的几行数很多，认的办法是加起来：几行加起来正好是利润表上的收入，行名又不是成本、利润、资产，那就是它。
A 股「分产品」只加到主营业务收入，差的是其他业务，有这个小标题的允许差一成。美团、百度、海尔把各块写在列名上，沃尔玛一块
写一节，一样认。按业务分的、按地区分的各取一张：先要分得细的。

纯文字，不连库、不调模型。
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass

from researchlib.filings import accounts, regions
from researchlib.filings.ledger import GOODS, QUARTER, REVENUE, YEAR, Column, Ledger, Line, Reader, digits

BUSINESS, REGION = "business", "region"
MOST = 14  # 一张表最多认几块
# 加起来差不到万分之六，是四舍五入。「分产品」下面最多差一成，差的是没分的其他业务。
CLOSE, LOOSE = 6e-4, 0.9
# 分部之间互相卖的占到收入这么多，各块的比例就看不出生意了（海尔的物流和采购），有别的分法就不要它。
OFFSET = 0.15
OWN_TOTAL = 0.05  # 摩根大通按分部报的收入有自己的口径，和利润表差 2%，也认

_BY_INDUSTRY = re.compile("行业")
_TOTAL = re.compile(
    r"^(?:合计|小计|总计|总额|总(?!部)|集团$)|(?:合计|小计|总计|总额)$|\b(?:sub)?total\b|consolidated", re.I)
# 可以是负的：分部之间互相卖的、没分到哪一块的、套期的。
_NEGATIVE = re.compile(
    r"抵[销消]|扺销|内部|分部间|未分配|调整|套期|其[他它]"
    r"|eliminat|inter-?segment|hedg|corporate|unallocated|reconcil|other", re.I)
_NOT_SALES = re.compile(
    r"成本|费用|开支|支出|利润|溢利|盈利|亏损|资产|负债|现金|存货|应[收付]|权益|借款|税[项费金]|所得税|员工|门店|数量|客户数"
    r"|每股|\bcosts?\b|expense|profit|income \(?loss|(?:operating|net) income|per (?:\w+ )?share|\bassets\b|liabilit"
    r"|\bcash\b|inventor|payable|receivable|equity|\bdebt\b|\btax", re.I)
_NOT_HERE = re.compile(
    r"资产负债表|财务状况表|现金流|应[收付]|客户集中|前[五5]|供应商"
    r"|balance sheet|cash flow|concentration|payable|receivable", re.I)
_SALES = re.compile(r"收[入益]|营业额|销售|revenue|\bsales\b", re.I)
_SEGMENT = re.compile(r"(?:\bsegment|分部)$", re.I)
# 不说明生意的分法：主营和其他、什么时候确认的、直销还是经销、可报告的和不可报告的。
_PLAIN = re.compile(
    r"(?:主营|其他|非主营)(?:业务)?(?:收入)?|与主营业务.*|营业收入扣除.*|租赁收入|客户(?:之间)?合[同约].*收入|其他来源收入"
    r"|(?:non-?)?reportable segments?|unallocated revenues?", re.I)
_WHEN = re.compile(r"时[点段间]|\bpoint in time\b|over time|transferred", re.I)
_CHANNEL = re.compile(
    r"直销|直接(?:经营)?销售|经销|分销|批发|代理|线上|线下|渠道|电子商务|自营|加盟"
    r"|wholesale|\bdirect\b|channel|retail", re.I)
# 只分成「产品、服务」「鞋、服装、配件」「利息、非利息收入」的，有别的分法就不要它：安踏按品牌分，摩根大通按业务分。
_KINDS_OF_GOODS = re.compile(
    r"(?:net )?(?:products?|services?|subscriptions?|商品|产品|服务|销售商品|提供劳务)(?: and (?:other|services?))?"
    r"(?: (?:sales|revenues?))?"
    r"|(?:商品|产品|服务)(?:及其他)?(?:收入|销售)?"
    r"|鞋类?|服[装饰]|配[饰件]|器材(?:及配件)?|footwear|apparel|accessories"
    r"|(?:net |non-?)?interest (?:income|revenue)|noninterest revenue|非?利息(?:净)?收入|净利息收入", re.I)
_AREA = re.compile(
    r"片区|大区|地区$|区域$|^[东南西北]部$|[东南西北中]亚|非洲|澳大利亚|新西兰|mainland|hong kong|geographic", re.I)
_REST = re.compile(r"^(?:其[他它]|未分[配摊]|others?\b)", re.I)
_MARK = re.compile(r"〔[^〕]*+〕|[⁰¹²³⁴⁵⁶⁷⁸⁹⁽⁾ᵃᵇᶜᵈᵉ*＊†#]++|[（(](?:附?注\S{0,6}|\d{1,2}|[a-z])[）)]")
_ORDER = re.compile(
    r"^(?:其中\s*[：:]?\s*|[-－—–•·\s]+|\d{1,2}[、.．]\s*|[（(][一二三四五六七八九十\d]{1,2}[）)]\s*|[一二三四五六七八九十]、\s*)+")
# A 股「分产品」那张表的列名不写年份，说的就是这一期。
_THIS_REVENUE = re.compile(r"^(?:主营业务|营业)?收入(?:[（(].{1,6}[）)])?$|^营业额$")
_REVENUE_GREW = re.compile(r"^(?:主营业务|营业)?收入比上年(?:同期)?(?:增减|增长|变动)")
_MARGIN = re.compile(r"^(?:20\d\d年?\s)?毛利率(?!比)")


@dataclass(frozen=True)
class Part:
    """一块。name 是原件上的行名，去掉了注号；value 是整元；last 是上年同期；grew 是同比（%）；margin 是毛利率（%）。"""

    name: str
    value: float
    at: int
    last: float | None = None
    grew: float | None = None
    margin: float | None = None


@dataclass(frozen=True)
class Split:
    """收入的一种分法。by 是 business 或 region；months 是几个月的收入；whole 是整个公司这几个月的收入。"""

    by: str
    months: int
    whole: float
    parts: tuple[Part, ...]


def read(reader: Reader, ledger: Ledger) -> list[Split]:
    """最多两种：按业务分的一种，按地区分的一种。"""
    best: dict[str, tuple[tuple, Split]] = {}
    spans = ledger.figures.get(REVENUE, {})
    own = 12 if 12 in spans and reader.period.span == YEAR else min(spans, default=0)
    for months, series in spans.items():
        wholes = [series[0].value] if series[0] else []
        if goods := ledger.figures.get(GOODS, {}).get(months):  # 开市客按品类分的是商品销售额，不含会员费
            wholes.append(goods[0].value)
        for whole in wholes:
            for split, industry, close in _every(reader, Column(months, 0), whole):
                worth = _worth(split, own, industry, close)
                if split.by not in best or worth > best[split.by][0]:
                    best[split.by] = worth, split
    return [split for _, split in best.values()]


def _every(reader: Reader, column: Column, whole: float) -> Iterator[tuple[Split, bool, bool]]:
    """认得出的每一处。后两样：小标题写的是不是分行业，加得正不正好。"""
    for group in _groups(reader.lines):
        values = [_value(reader, line, column) for line in group]
        for leaves in (True, False):
            for found, close in _windows(group, values, whole, leaves):
                if split := _down(reader, found, column, whole):
                    yield split, _BY_INDUSTRY.search(group[0].section) is not None, close
    for split in (*_across(reader, column, whole), _apart(reader, column, whole)):
        if split:
            yield split, False, True


def _groups(lines: Sequence[Line]) -> Iterator[list[Line]]:
    """一张张表：头一列一样、挨着的几行。A 股一张表里「分行业：」「分产品：」「分地区：」各是一组。小米把一个分部的
    几块写在下一节，挨着的也算一张。"""
    group: list[Line] = []
    for line in lines:
        last = group[-1] if group else line
        if line.cells.names[0] != last.cells.names[0] or line.at - last.at > 1 or line.section != last.section:
            yield group
            group = []
        group.append(line)
    if group:
        yield group


def _windows(
    group: Sequence[Line], values: Sequence[float | None], whole: float, leaves: bool,
) -> Iterator[tuple[list[tuple[Line, float]], bool]]:
    """这一组里加起来是 whole 的连着的几行，小计、合计不算进去。一行是下面几行的合计的（「其中：」），leaves 要下面
    几行，不然要这一行。第二样是加得正不正好。"""
    for start in range(len(group)):
        kept: list[tuple[Line, float]] = []
        total, at = 0.0, start
        while at < len(group):
            line, value = group[at], values[at]
            at += 1
            if value is None:
                if re.fullmatch(r"\W*", "".join(line.cells.values)):  # 都是横杠
                    continue
                break
            name = bare(line.cells.label)  # 没写名字的合计行，配的「〔合计〕」去掉以后是空的
            if not value or not name or _TOTAL.search(name) or _sums_up(kept, value):
                if kept or not value:
                    continue
                break
            if value < 0 and not _NEGATIVE.search(line.cells.label):
                break
            below = _below(values, at, value)
            if below and leaves:
                continue
            at += below
            kept.append((line, value))
            total += value
            if len(kept) > MOST or total > whole * 1.6:
                break
            if len(kept) > 1 and abs(total / whole - 1) <= CLOSE:
                yield kept, True
                break
        else:
            if group[0].section and len(kept) > 1 and LOOSE <= total / whole <= 1:
                yield kept, False


def _below(values: Sequence[float | None], at: int, value: float) -> int:
    """从 at 起的几行加起来正好是 value，是几行。没有是 0。"""
    total = 0.0
    for number, one in enumerate(values[at:at + MOST], 1):
        if one is None:
            return 0
        total += one
        if number > 1 and abs(total - value) <= CLOSE * abs(value):
            return number
    return 0


def _sums_up(kept: Sequence[tuple[Line, float]], value: float) -> bool:
    """这一行是上面几行的小计：谷歌的「Google advertising」。"""
    total = 0.0
    for number, (_, one) in enumerate(reversed(kept), 1):
        total += one
        if number > 1 and abs(total - value) <= CLOSE * abs(value):
            return True
    return False


def _value(reader: Reader, line: Line, column: Column) -> float | None:
    if figure := reader.cells(line).get(column):
        return figure.value
    named = _in_column(reader, line, _THIS_REVENUE, column)
    return reader.money(line, *named) if named else None


def _in_column(reader: Reader, line: Line, wanted: re.Pattern, column: Column) -> tuple[str, str] | None:
    if reader.period.span == QUARTER or column.months != reader.period.months:
        return None
    return next((one for one in zip(line.cells.names, line.cells.values, strict=True) if wanted.search(one[0])), None)


def _down(reader: Reader, found: Sequence[tuple[Line, float]], column: Column, whole: float) -> Split | None:
    """一行一块的。"""
    parts = []
    for line, value in found:
        cells = reader.cells(line)
        last, now = cells.get(Column(column.months, 1)), cells.get(column)
        grew, margin = _in_column(reader, line, _REVENUE_GREW, column), _in_column(reader, line, _MARGIN, column)
        parts.append(Part(
            bare(line.cells.label), value, line.at, last.value if last else None,
            now.grew if now and now.grew is not None else digits(grew[1]) if grew else None,
            digits(margin[1]) if margin else None))
    first = found[0][0]
    before = next((line for line in reversed(reader.lines) if (line.at, line.text) < (first.at, first.text)), first)
    around = "\n".join((first.section, first.under, first.above, *first.cells.names, before.cells.label))
    if any(accounts.kinds(line.text) for line, _ in found):
        return None
    if not _SALES.search(around + "\n".join(part.name for part in parts)):
        return None
    return _made(reader, column.months, whole, parts)


def _across(reader: Reader, column: Column, whole: float) -> Iterator[Split | None]:
    """各块写在列名上的：「总收入：截至2025年12月31日止年度 核心本地商业 260,826,094；…… 新业务 104,028,652；……
    总计 364,854,746」。上年的在同一行，或者在下一张表同名的那一行。"""
    now, then = [], []
    for line, back, cells in _wide(reader, column.months):
        pieces = {name: amount for name, amount in cells.items() if name and not _TOTAL.search(name) and amount}
        if back == 1:
            then.append((line, pieces))
        elif back == 0 and len(pieces) > 1 and _adds_up(sum(pieces.values()), whole, cells):
            now.append((line, pieces))
    for line, pieces in now:
        before = next((
            old for one, old in then
            if one.cells.label == line.cells.label and len(old.keys() & pieces.keys()) > 1), {})
        yield _made(reader, column.months, sum(pieces.values()), [
            Part(name, amount, line.at, before.get(name)) for name, amount in pieces.items()])


def _wide(reader: Reader, months: int) -> Iterator[tuple[Line, int, dict[str, float]]]:
    """收入那一行，今年、去年的各一份：{列名: 多少}。列太多、一张表排成上下两张的（摩根大通），接成一行。"""
    open_: dict[int, tuple[Line, dict[str, float]]] = {}
    for line in reader.lines:
        label = line.cells.label
        if not _SALES.search(label) or _NOT_SALES.search(label):
            continue
        for back, names in reader.columns(line, months).items():
            shared = _shared([name for name, _ in names])
            cells = {
                bare(re.sub(r"(?<=[^\x00-\x7f]) (?=[^\x00-\x7f])", "", " ".join(name.split(" ")[shared:]))): amount
                for name, amount in names}
            if back in open_:
                first, begun = open_.pop(back)
                if first.cells.label == label and line.at - first.at <= 3 and not begun.keys() & cells.keys() \
                        and reader.chunks[first.at]["heading"] == reader.chunks[line.at]["heading"]:
                    line, cells = first, begun | cells
                else:
                    yield first, back, begun
            if any(map(_TOTAL.search, cells)):
                yield line, back, cells
            else:
                open_[back] = line, cells
    for back, (line, cells) in open_.items():
        yield line, back, cells


def _adds_up(added: float, whole: float, cells: Mapping[str, float]) -> bool:
    """加起来是公司的收入。口径差一点的，要加起来是这一行自己的合计。"""
    return abs(added / whole - 1) <= CLOSE or abs(added / whole - 1) <= OWN_TOTAL and any(
        abs(added / amount - 1) <= CLOSE for name, amount in cells.items() if _TOTAL.search(name) and amount)


def _apart(reader: Reader, column: Column, whole: float) -> Split | None:
    """一块写一节的：沃尔玛「Walmart U.S. Segment」「Walmart International Segment」下面各有一行 Net sales。"""
    sections: dict[str, dict[str, Line]] = {}
    for line in reader.lines:
        parent, _, own = (reader.chunks[line.at]["heading"] or "").rpartition(" › ")
        if _SEGMENT.search(own) and "收入" in accounts.kinds(line.text):
            sections.setdefault(parent, {}).setdefault(_SEGMENT.sub("", own).strip(), line)
    for rows in sections.values():
        found = {name: (line, _value(reader, line, column)) for name, line in rows.items()}
        if len(found) > 1 and all(value for _, value in found.values()) and abs(
                sum(value for _, value in found.values()) / whole - 1) <= CLOSE:
            back = Column(column.months, 1)
            return _made(reader, column.months, whole, [
                Part(name, value, line.at, last.value if (last := reader.cells(line).get(back)) else None)
                for name, (line, value) in found.items()])
    return None


def _shared(names: Sequence[str]) -> int:
    """这几个列名开头有几个词是一样的。"""
    words = [name.split(" ") for name in names]
    return next((at for at, column in enumerate(zip(*words, strict=False)) if len(set(column)) > 1), 0)


def _made(reader: Reader, months: int, whole: float, parts: Sequence[Part]) -> Split | None:
    """认清是按什么分的。不是收入、不说明生意的分法是 None。"""
    names = [part.name for part in parts]
    if (
        len(names) < 2 or not all(names) or len(set(names)) < len(names) or any(map(_NOT_SALES.search, names))
        or any(map(_WHEN.search, names)) or all(map(_PLAIN.fullmatch, names))
        or _NOT_HERE.search(reader.chunks[parts[0].at]["heading"] or "")
    ):
        return None
    places, channels = sum(map(_is_place, names)), sum(bool(_CHANNEL.search(name)) for name in names)
    if places < len(names) / 2 <= places + channels:
        return None
    grown = tuple(
        Part(part.name, part.value, part.at, part.last, (part.value / part.last - 1) * 100, part.margin)
        if part.last and part.last > 0 and part.value > 0 else part for part in parts)
    return Split(REGION if places >= len(names) / 2 else BUSINESS, months, whole, grown)


def _is_place(name: str) -> bool:
    return bool(regions.place_of(name) or _AREA.search(name))


def _worth(split: Split, own: int, industry: bool, close: bool) -> tuple:
    """同一种分法有好几张表的，先要哪一张：说这一期的（年报一整年，季报单独一季），不是笼统的「产品、服务」，没有掺着别的分法，
    有同比，分得细，有毛利率，写在前面。"""
    names = [part.name for part in split.parts]
    mixed = sum(_is_place(name) != (split.by == REGION) and not _REST.search(name) for name in names)
    return (
        split.months == own, not all(map(_KINDS_OF_GOODS.fullmatch, names)), not industry,
        min(part.value for part in split.parts) >= -OFFSET * split.whole, -mixed,
        sum(part.grew is not None for part in split.parts) >= len(names) / 2, min(len(names), 9),
        sum(part.margin is not None for part in split.parts), close, -split.parts[0].at)


def bare(label: str) -> str:
    """去掉注号、序号、配的中文。"""
    return _ORDER.sub("", _MARK.sub("", label)).strip(" ：:")
