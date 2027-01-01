"""美国证监会的财报是网页：读成和 PDF 那条路一样的块（标题、段落、表格），后面切段、上网页共用。

表格是真的 <table>，不用按字的位置去猜行和列，难处在别的地方：

- 一个数拆在三格里：「$」「201,183」「)」，格子之间还夹着只管留白的空列。
- 列名横跨几格，分两三行写：「Three Months Ended」下面才是日期。
- 标题没有 <h2>，只是一行加粗的字；项目编号、列表的圆点常常排在一张没有框的表里。
- 整份是一张长网页，翻页是一根带 page-break 的横线，页眉、页脚、页码混在正文里。
- 也有照着印刷版面排的（阿斯麦、台积电的年报）：一页一个定死大小的框，每一行字单独写着离框顶多远，段落要自己接。

三张报表和附注里的数都带着官方标签（iXBRL）：是哪一期的、按百万还是按千列、是不是美元。拿它核列名写的日期，补单位。
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from functools import cache, cached_property, lru_cache
from html.parser import HTMLParser
from itertools import pairwise, takewhile
from typing import NamedTuple
from urllib.parse import quote

from researchlib.filings.pdf import Block, Filing, Table

_VOID = frozenset("area base br col embed hr img input link meta param source track wbr".split())
_BLOCK = frozenset(
    "address article aside blockquote body center dd div dl dt fieldset footer form h1 h2 h3 h4 h5 h6 header html li"
    " main nav ol p pre section ul".split())
_SKIP = frozenset("head script style title ix:header ix:hidden noscript template".split())
_CELL = ("td", "th")
_INLINE = frozenset("a b em font i small span strong u".split())

_DEEPEST = 500  # 一层套一层最多到这么深。标签忘了关的网页会越套越深，再往里就当并排的读

# ---------------------------------------------------------------- 读成一棵树


class _Node:
    __slots__ = ("tag", "attrs", "kids")

    def __init__(self, tag: str, attrs: dict) -> None:
        self.tag, self.attrs, self.kids = tag, attrs, []


class _Reader(HTMLParser):
    """标签没配好对也读得下去：没关的 <p>、<td> 到下一个同类的地方就算关了，多出来的结束标签不许关到格子外面去。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _Node("root", {})
        self._open = [self.root]

    def _add(self, tag: str, attrs: list) -> _Node:
        node = _Node(tag, {name: value or "" for name, value in attrs})
        self._open[-1].kids.append(node)
        return node

    def _close(self, tags: tuple, stop: tuple) -> None:
        for depth in range(len(self._open) - 1, 0, -1):
            if self._open[depth].tag in tags:
                del self._open[depth:]
                return
            if self._open[depth].tag in stop:
                return

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag == "p":
            self._close(("p",), (*_CELL, "table", "div", "li"))
        elif tag in _CELL:
            self._close(_CELL, ("tr", "table"))
        elif tag == "tr":
            self._close(("tr",), ("table",))
        elif tag == "li":
            self._close(("li",), ("ul", "ol", *_CELL, "table"))
        node = self._add(tag, attrs)
        if tag not in _VOID and len(self._open) < _DEEPEST:
            self._open.append(node)

    def handle_startendtag(self, tag: str, attrs: list) -> None:
        self._add(tag, attrs)

    def handle_endtag(self, tag: str) -> None:
        inside = tag not in (*_CELL, "tr", "tbody", "thead", "tfoot", "table")
        for depth in range(len(self._open) - 1, 0, -1):
            here = self._open[depth].tag
            if here == tag:
                del self._open[depth:]
                return
            if here == "table" or inside and here in _CELL:
                return

    def handle_data(self, data: str) -> None:
        self._open[-1].kids.append(data)


# ---------------------------------------------------------------- 字的样子


class _Style(NamedTuple):
    bold: bool = False
    italic: bool = False
    underline: bool = False
    raised: bool = False
    linked: bool = False
    size: float = 10.0


_FONT_SIZES = {"1": 7.5, "2": 10.0, "3": 12.0, "4": 13.5, "5": 18.0, "6": 24.0, "7": 36.0}
_RAISED = str.maketrans(
    "0123456789()+-abcdefghijklmnoprstuvwxyz", "⁰¹²³⁴⁵⁶⁷⁸⁹⁽⁾⁺⁻ᵃᵇᶜᵈᵉᶠᵍʰⁱʲᵏˡᵐⁿᵒᵖʳˢᵗᵘᵛʷˣʸᶻ")


@lru_cache(maxsize=8192)
def _css(text: str) -> dict[str, str]:
    out = {}
    for piece in text.split(";"):
        name, _, value = piece.partition(":")
        if value:
            out[name.strip().lower()] = value.strip().lower()
    return out


def _hidden(node: _Node) -> bool:
    if node.tag in _SKIP:
        return True
    style = node.attrs.get("style")
    if not style:
        return False
    css = _css(style)
    return css.get("display") == "none" or css.get("visibility") == "hidden"


def _length(value: str, base: float) -> float | None:
    """CSS 的长度换成点。"""
    match = re.fullmatch(r"(-?[\d.]+)(pt|px|em|rem|%|in)?", value)
    if match is None or match[1].count(".") > 1 or not re.search(r"\d", match[1]):
        return None
    number, unit = float(match[1]), match[2]
    return number * {"px": 0.75, "em": base, "rem": 12.0, "%": base / 100, "in": 72.0}.get(unit, 1.0)


def _styled(node: _Node, style: _Style) -> _Style:
    tag, css = node.tag, _css(node.attrs.get("style") or "")
    new = {}
    if tag in ("b", "strong", "h1", "h2", "h3", "h4", "h5", "h6"):
        new["bold"] = True
    elif tag in ("i", "em"):
        new["italic"] = True
    elif tag == "u":
        new["underline"] = True
    elif tag == "sup":
        new["raised"] = True
    elif tag == "a" and node.attrs.get("href", "").startswith("#"):
        new["linked"] = True
    elif tag == "font" and node.attrs.get("size") in _FONT_SIZES:
        new["size"] = _FONT_SIZES[node.attrs["size"]]
    if css:
        if short := css.get("font"):  # 「font: bold 10pt Times New Roman」
            new["bold"], new["italic"] = re.search(r"\bbold|\b[6-9]00\b", short) is not None, "italic" in short
            if size := re.search(r"[\d.]+(?:pt|px|em|rem|%|in)", short):
                new["size"] = _length(size[0], style.size) or style.size
        if weight := css.get("font-weight"):
            new["bold"] = weight in ("bold", "bolder") or weight.isdigit() and int(weight) >= 600
        if slant := css.get("font-style"):
            new["italic"] = slant in ("italic", "oblique")
        if line := css.get("text-decoration") or css.get("text-decoration-line"):
            new["underline"] = "underline" in line
        size = _length(css.get("font-size", ""), style.size)
        if size:
            new["size"] = size
        if tag in _INLINE:  # 一行、一格写的 vertical-align: top 是靠上对齐
            # Workiva 的角标：position:relative;top:-3.5pt。相对字号写的 vertical-align:super 也是。
            shift = _length(css.get("top", ""), 1.0) if css.get("position") == "relative" else None
            if css.get("vertical-align") in ("super", "top") or shift is not None and shift < -1:
                new["raised"] = True
    return style._replace(**new) if new else style


def _breaks(node: _Node) -> tuple[bool, bool]:
    """这个元素前面、后面是不是翻页。"""
    style = node.attrs.get("style")
    if not style or "break" not in style.lower():
        return False, False
    css = _css(style)
    paged = ("always", "page", "left", "right")
    return ((css.get("page-break-before") or css.get("break-before")) in paged,
            (css.get("page-break-after") or css.get("break-after")) in paged)


def _is_sheet(node: _Node) -> bool:
    """印刷版面的一页：高和宽都定死、装不下就切掉的大框。"""
    style = node.attrs.get("style") or ""
    if "overflow" not in style:
        return False
    css = _css(style)
    sides = [_length(css.get(side, ""), 1.0) or 0 for side in ("height", "width")]
    return css.get("overflow") == "hidden" and css.get("position") == "relative" and min(sides) >= 400


class _Place(NamedTuple):
    """印刷版面里的一行：在哪个框里，离框顶多远，行高多少。"""

    box: _Node
    top: float
    height: float


def _place(node: _Node, box: _Node) -> _Place | None:
    """不是定死位置的一行字返回 None。"""
    style = node.attrs.get("style") or ""
    if "line-height" not in style or "position" not in style:
        return None
    css = _css(style)
    height = _length(css.get("line-height", ""), 10.0)
    if not height or not css.get("position", "").startswith(("var(", "absolute")):
        return None
    if any(kid.tag in _BLOCK or kid.tag == "table" for kid in _all(node)):
        return None
    return _Place(box, _length(css.get("top", ""), 10.0) or 0.0, height)


class _Tag(NamedTuple):
    """一个数的官方标签。"""

    name: str     # us-gaap:NetIncomeLoss
    context: str  # 期间的编号
    unit: str     # 单位的编号
    scale: int    # 乘 10 的几次方
    minus: bool   # 印的是正数，其实是负的


def _tag(node: _Node) -> _Tag | None:
    if node.tag.rpartition(":")[2] != "nonfraction":
        return None
    scale = node.attrs.get("scale", "")
    return _Tag(node.attrs.get("name", ""), node.attrs.get("contextref", ""), node.attrs.get("unitref", ""),
                int(scale) if re.fullmatch(r"-?\d{1,2}", scale) else 0, node.attrs.get("sign") == "-")


@dataclass(slots=True)
class _Text:
    text: str
    style: _Style
    tag: _Tag | None = None


@dataclass(slots=True)
class _Para:
    """一段字，或者表格里的一格。"""

    text: str
    bold: bool = False
    italic: bool = False   # 斜体或者带下划线
    linked: bool = False   # 整段是跳到页内别处的链接，目录里才这样
    size: float = 10.0
    page: int = 0
    last_page: int = 0
    level: int = 0         # 是标题就写第几级
    lead: int = 0          # 段首加粗的那一整句有几个字，整段都加粗的不算
    row: bool = False      # 从没有框的表里来的一行
    tag: _Tag | None = None  # 格子里那个数的官方标签


# 注的编号、列表的圆点、「ITEM 4.」和后面的字之间，网页上靠缩进隔开
_MARKED = re.compile(r"^(\(\w{1,3}\)|[•●○■▪]|ITEM\s*\d{1,2}[A-K]?\.)(?=[^\s,;.)%])", re.I)


# 注号、「th」「TM」才写成角标。整段字都标了靠上对齐的不算。
_MARK = re.compile(r"[\s\d()\[\],*†‡]{1,12}|\s*\(?[a-z]{1,2}\)?\s*|\s*(?:TM|SM)\s*")
_INVISIBLE = str.maketrans("\u2010\u2011", "--", "\u200b\u200c\u200d\u2060\ufeff\xad")


def _said(pieces: Iterable[_Text]) -> str:
    text = "".join(p.text.translate(_RAISED) if p.style.raised and _MARK.fullmatch(p.text) else p.text for p in pieces)
    text = re.sub(r"\s+", " ", text.translate(_INVISIBLE)).strip()
    return _MARKED.sub(r"\1 ", text)


def _lead(pieces: list[_Text], text: str) -> int:
    """「We may not be able to… Our business…」：段首加粗的是不是一整句，是的话有几个字。"""
    bold = _said(takewhile(lambda piece: piece.style.bold or not piece.text.strip(), pieces))
    return len(bold) if len(bold) < len(text) and _SENTENCE.fullmatch(bold) and text.startswith(bold) else 0


_SENTENCE = re.compile(r"[A-Z].{24,}[a-z)%][.!?][”\"’)]?")


def _para(pieces: list[_Text]) -> _Para:
    text = _said(pieces)
    weights: Counter = Counter()
    total = 0
    for piece in pieces:
        size = sum(c.isalnum() for c in piece.text)
        if not size or piece.style.raised:
            continue
        total += size
        weights["bold"] += size * piece.style.bold
        weights["italic"] += size * (piece.style.italic or piece.style.underline)
        weights["linked"] += size * piece.style.linked
        weights[piece.style.size] += size
    tag = next((p.tag for p in pieces if p.tag and p.text.strip()), None)
    if not total:
        return _Para(text, tag=tag)
    sizes = {key: count for key, count in weights.items() if isinstance(key, float)}
    return _Para(text, weights["bold"] >= 0.9 * total, weights["italic"] >= 0.9 * total,
                 weights["linked"] >= 0.9 * total, max(sizes, key=sizes.get), lead=_lead(pieces, text), tag=tag)


# ---------------------------------------------------------------- 官方标签


class Period(NamedTuple):
    start: date | None  # 某一天的数没有起
    end: date
    whole: bool  # 整个公司的；分部、地区、某一类产品的另外标着


class Seen(NamedTuple):
    """表里一个带官方标签的数。"""

    head: str  # 列名，前面接着表头第一格的话
    row: str   # 行名
    tag: _Tag
    text: str  # 印着的字


CURRENCY = {"USD": "美元", "CNY": "人民币", "TWD": "新台币", "EUR": "欧元", "HKD": "港元", "GBP": "英镑", "JPY": "日元",
            "CHF": "瑞士法郎", "DKK": "丹麦克朗", "SEK": "瑞典克朗", "CAD": "加元", "AUD": "澳元", "SGD": "新加坡元",
            "BRL": "雷亚尔"}
_TIMES = {3: "千", 6: "百万", 9: "十亿"}
# 期初余额印在这一期的列里，标签上写的是前一天。
_OPENING_ROW = re.compile(r"\b(?:beginning|opening|start of)\b|^balances?\b", re.I)
# 往后几年要付的租金、到期的债，标签写的是报告日；按哪年放出去的贷款分列的，列名是放款那年。都核不了。
# 股东会、董事会哪天决议的，也不是数的期间。
_OTHER_YEARS = re.compile(
    r"\b(?:thereafter|remainder|remaining|origination|vintage|(?:resolution|record|payment|declaration) date)\b", re.I)
# 「2022 Plan」「2021 RSAs」：年份是名字的一部分。
_NAMED_AFTER = re.compile(
    r"\b(?:19|20)\d\d\s+(?:RSAs?|RSUs?|PSUs?|(?:\w+\s+){0,3}?(?:plans?|programs?|awards?|grants?))\b", re.I)
# 权益变动表：列名是「Nine Months Ended September 30, 2026 Additional Paid-in Capital」，里面一季一季往下写。
_EQUITY_COLUMN = re.compile(
    r"\b(?:equity|deficit|capital|retained|accumulated|non-?controlling"
    r"|(?:common|preferred|treasury) (?:stock|shares?))\b", re.I)
# 一年的列里按季分行：「First Quarter」。
_QUARTER_ROW = re.compile(r"(?:.*:\s*)?(?:(?:first|second|third|fourth)\s+(?:fiscal\s+)?quarter|q[1-4])\b", re.I)

# 一年的列底下再分四列：「Year Ended December 31, 2019 (1) First Quarter」。
_QUARTER_COLUMN = re.compile(r"\b(first|second|third|fourth)\s+(?:fiscal\s+)?quarter\W*$", re.I)
_NTH = {"first": 0, "second": 1, "third": 2, "fourth": 3}


_FISCAL_SAID = re.compile(r"\bfiscal(?:\s+year)?\s+(20\d\d)\b", re.I)


class Tags:
    """文件开头那张对照表：标签里的编号是哪一期、什么单位。"""

    def __init__(self, root: _Node | None = None) -> None:
        self.root = root
        self.periods: dict[str, Period] = {}
        self.units: dict[str, str] = {}
        self.seen: list[Seen] = []
        self.printed: dict[str, set] = {}  # 印着的数 → 它的标签说的币种和按多少列，不是金额的记成 None
        self.year_end = 12  # 财年在几月结束
        self.fiscal = 0  # 文件自己说这是哪个财年
        for node in _all(root) if root else ():
            kind, name = node.tag.rpartition(":")[2], node.attrs.get("id", "")
            if (said := node.attrs.get("name")) in {"dei:CurrentFiscalYearEndDate", "dei:DocumentFiscalYearFocus"}:
                words = "".join(k for k in node.kids if isinstance(k, str)).strip()
                if said.endswith("EndDate"):
                    self.year_end = _month_of(words) or self.year_end
                elif re.fullmatch(r"20\d\d", words):
                    self.fiscal = int(words)
            if kind == "context":
                said = {kid.tag.rpartition(":")[2]: "".join(k for k in kid.kids if isinstance(k, str))
                        for kid in _all(node)}
                if end := _day(said.get("enddate") or said.get("instant") or ""):
                    self.periods[name] = Period(
                        _day(said.get("startdate") or ""), end, not {"explicitmember", "typedmember"} & said.keys())
            elif kind == "unit":
                measures = ["".join(k for k in kid.kids if isinstance(k, str)).strip()
                            for kid in _all(node) if kid.tag.endswith("measure")]
                if len(measures) == 1 and measures[0].lower().startswith("iso4217:"):
                    self.units[name] = measures[0][8:].upper()

    def money(self, tag: _Tag) -> tuple[str, int] | None:
        """一个金额是什么币种、按多少列的：("USD", 6)。每股多少、多少股不算金额。"""
        currency = self.units.get(tag.unit, "")
        return (currency, tag.scale) if currency in CURRENCY and tag.scale in _TIMES else None

    def unit(self, tags: list[_Tag]) -> str:
        """这张表里的金额是什么单位：「百万美元」。差不多全一样才说。"""
        return _most(Counter(self.money(tag) for tag in tags if tag.unit in self.units))

    def implied(self, table: Table) -> str:
        """管理层讨论里的表没有标签，常常也不写单位（写在这一章的开头）。里面的数在别的表里带着标签的，单位照那边的。"""
        said = [self.printed.get(_digits(cell), set()) for row in table.rows[table.header_rows:] for cell in row[1:]]
        sure = Counter(next(iter(units)) for units in said if len(units) == 1)
        return _most(sure) if sure.total() >= 2 else ""

    def dated(self) -> tuple[int, int]:
        """列名写着哪一期、又带着标签的数有几个，其中期间对不上的几个。"""
        said = [self.agrees(one) for one in self.seen]
        return sum(one is not None for one in said), sum(one is False for one in said)

    def agrees(self, one: Seen) -> bool | None:
        """这个数的列名说的期间和它的标签一样不一样，看不出的返回 None。"""
        period = self.periods.get(one.tag.context)
        if period is None or _OTHER_YEARS.search(one.head):
            return None
        one = one._replace(head=_NAMED_AFTER.sub(" ", one.head))
        if (said := self._same(one.head, period)) is not False:
            return said
        if self._part_of(one, period):
            return True
        if period.start is not None:
            return self._quarter_of(one, period)
        year, months = _years(one.head).pop(), _months(one.head)
        if (year, max(months, default=0)) > (self.reported.year, self.reported.month) and year > period.end.year or (
                months and (year, min(months)) > (self.reported.year, self.reported.month)):
            return None  # 比报告日还晚：往后几年的付款表
        after = period.end + timedelta(days=1)
        if months == {after.month} and year == after.year and re.search(rf"\b{after.day}\b", one.head):
            return True  # 「January 1, 2025」
        opening = _OPENING_ROW.search(one.row) or (  # 「At January 1」
            _months(one.row) == {after.month} and re.search(rf"\b{after.day}\b", one.row))
        if not opening and not any(pattern.search(one.head) for pattern, _low, _high in _LENGTHS):
            return False
        return any(other.start == after and self._same(one.head, other) for other in self.periods.values())

    def _same(self, head: str, period: Period) -> bool | None:
        return agrees(head, period, self.year_end, self.early)

    def _part_of(self, one: Seen, period: Period) -> bool:
        """权益变动表里的一行：标签说的那一段在列名说的那一段里面。"""
        return _EQUITY_COLUMN.search(one.head) is not None and any(
            whole.start and whole.start <= (period.start or period.end) and period.end <= whole.end
            and self._same(one.head, whole) for whole in self.periods.values())

    def _quarter_of(self, one: Seen, period: Period) -> bool:
        """列名是一整年、行名是「First Quarter」：标签说的那一季在不在那一年里。两样都写在列名上的（亚马逊 2020 年报：
        「Year Ended December 31, 2019 First Quarter」），再看是不是那一年的第几季。"""
        column = _QUARTER_COLUMN.search(one.head)
        if not column and not _QUARTER_ROW.match(one.row):
            return False
        head = one.head[:column.start()] if column else one.head
        return any(
            year.start and year.start <= period.start and period.end <= year.end and self._same(head, year)
            and (not column or round((period.start - year.start).days / 91) == _NTH[column[1].lower()])
            for year in self.periods.values())

    @cached_property
    def early(self) -> bool:
        """财年按开始那年叫：文件自己写的财年比结束那年早一年。只有年初结束的财年才有这种叫法，别的是标错了。
        这一格也有填错的（赛富时），拿只写着年份的列名对：一整年的数，写的是哪一年。"""
        if self.year_end > 5 or self.fiscal != fiscal_year(self.reported, self.year_end) - 1:
            return False
        said: Counter = Counter()
        for one in self.seen:
            period, years = self.periods.get(one.tag.context), _years(one.head)
            if (period and period.start and (period.end - period.start).days > 340 and len(years) == 1
                    and not _months(one.head)):
                said[years.pop() - fiscal_year(period.end, self.year_end)] += 1
        if not said:  # 丰田的列名都写着月日，封面标的财年早一年，正文自己说「fiscal 2025」：标错了
            year = fiscal_year(self.reported, self.year_end)
            words = Counter(map(int, _FISCAL_SAID.findall(self.words)))
            return words[year] < 10 or words[year] <= words[year - 1]
        return said[-1] >= said[0]

    @cached_property
    def words(self) -> str:
        nodes = _all(self.root) if self.root else ()
        return " ".join(kid for node in nodes for kid in node.kids if isinstance(kid, str))

    @property
    def called(self) -> int:
        """公司管这一年叫哪个财年。文件里没写的是 0。"""
        return fiscal_year(self.reported, self.year_end) - self.early if self.fiscal and self.reported else 0

    @cached_property
    def reported(self) -> date | None:
        """这份财报截到哪一天：表里的数标得最多的那一天。只标了封面、表里一个数都没标的没有。"""
        ends = Counter(self.periods[one.tag.context].end for one in self.seen if one.tag.context in self.periods)
        return ends.most_common(1)[0][0] if ends else None


def _most(units: Counter) -> str:
    """差不多全一样的那个单位。人民币的列旁边又折成美元列一遍的，币种写在列名上，按占多数的那种说。"""
    if not units or (most := units.most_common(1)[0][0]) is None:
        return ""
    currency, scale = most
    if sum(count for unit, count in units.items() if unit and unit[1] == scale) < 0.9 * units.total():
        return ""
    return f"人民币{_TIMES[scale]}元" if currency == "CNY" else _TIMES[scale] + CURRENCY[currency]


def _digits(text: str) -> str:
    """「$(4,352)」→「4,352」。四位以下的到处都有，凑巧一样的多，返回空的。"""
    digits = "".join(re.findall(r"[\d,.]+", text)).strip(",.")
    return digits if sum(c.isdigit() for c in digits) >= 4 else ""


def _all(node: _Node):
    """这个元素里面的每一个元素。"""
    waiting = [kid for kid in reversed(node.kids) if isinstance(kid, _Node)]
    while waiting:
        here = waiting.pop()
        yield here
        waiting.extend(kid for kid in reversed(here.kids) if isinstance(kid, _Node))


def _day(text: str) -> date | None:
    try:
        return date.fromisoformat(text.strip()[:10])
    except ValueError:
        return None


_MONTH_NAMES = {name: number for number, names in enumerate((
    "january jan", "february feb", "march mar", "april apr", "may", "june jun", "july jul", "august aug",
    "september sept sep", "october oct", "november nov", "december dec"), 1) for name in names.split()}
_LENGTHS = tuple(  # 列名说的多长 → 天数在哪两个数之间
    (re.compile(rf"\b(?:(?:{months})[\s-]+months?|(?:{weeks})[\s-]+weeks?|{other})\b", re.I), low, high)
    for months, weeks, other, low, high in (
        ("three|3", "twelve|thirteen|sixteen|seventeen|12|13|14|16|17",
         "(?<!two )(?<!two fiscal )(?<!three )(?<!three fiscal )quarters?", 75, 125),
        ("six|6", "twenty-four|twenty-six|24|26|27|28", "half|two (?:fiscal )?quarters", 160, 200),
        ("nine|9", "thirty-six|thirty-nine|36|39|40", "three (?:fiscal )?quarters", 245, 290),
        ("twelve|12", "fifty-two|fifty-three|52|53", r"years?\s+ended", 345, 385)))


def _years(head: str) -> set[int]:
    return {int(year) for year in re.findall(r"(?<!\d)(?:19|20)\d\d(?!\d)", head)}


def _months(head: str) -> set[int]:
    return {_MONTH_NAMES[word] for word in re.findall(r"[a-z]+", head.lower()) if word in _MONTH_NAMES}


def _month_of(text: str) -> int | None:
    """「--09-27」「12/31」「December 27」是几月。"""
    if found := _months(text):
        return found.pop()
    match = re.search(r"(\d{1,2})[-/]\d{1,2}", text)
    return int(match[1]) if match and 1 <= int(match[1]) <= 12 else None


def fiscal_year(end: date, year_end: int) -> int:
    """这一天在哪个财年里，按财年结束那年叫。落在月头几天的算上个月。"""
    day = end - timedelta(days=7) if end.day <= 7 else end
    return day.year + (day.month > year_end)


def agrees(head: str, period: Period, year_end: int = 12, early: bool = False) -> bool | None:
    """列名说的期间和官方标签一样不一样。列名看不出是哪一年的返回 None。year_end 是财年在几月结束，early 是按开始那年叫
    （塔吉特 2026 年 1 月结束的叫 2025 财年）。"""
    years = _years(head)
    if len(years) != 1:
        return None
    start, end, _whole = period
    months = _months(head)
    # 财年结束在 1 月头几天的，照样叫上一年。只写年份的多半说的是财年：2025 年 12 月那一季算 2026 财年的。
    ends = {end.year}
    if not months:
        ends |= {end.year + (end.month > year_end)} | ({end.year - 1} if end.month == 1 and end.day <= 10 else set())
        if early:
            ends = {fiscal_year(end, year_end) - 1}
    if years.isdisjoint(ends) or len(months) == 1 and end.month not in months and not (
            end.day <= 7 and (end - timedelta(days=7)).month in months):
        return False
    said = [(low, high) for pattern, low, high in _LENGTHS if pattern.search(head)]
    if start is None or len(said) != 1:
        return True
    return said[0][0] <= (end - start).days <= said[0][1]


# ---------------------------------------------------------------- 从上往下读


_RULE = re.compile(r"[-—–―_=*\s]{3,}")  # 画成一条线的「——————」


def _flows(node: _Node) -> bool:
    """写成块、其实接在一行里的：「<span>•</span><div style="display:inline">…」。"""
    style = node.attrs.get("style") or ""
    return "inline" in style and _css(style).get("display") == "inline"


def _same_para(last: _Place, above: _Para, place: _Place, said: _Para) -> bool:
    """印刷版面里的两行是不是一段。行距是行高的 1.2 倍左右，另起一段的多空出半行。"""
    down = place.top - last.top
    if place.box is not last.box or re.match(r"[•●○■▪]", said.text):
        return False
    if said.bold and (said.text[0] in "(（" or said.text.isupper() != above.text.isupper()):
        return False  # 公司名、报表名、单位各占一行的大标题
    if abs(down) <= 0.3 * place.height:  # 同一行的：圆点、编号和后面的字
        return len(above.text) <= 4
    return (0 < down <= 1.4 * max(place.height, last.height)
            and (above.bold, round(above.size)) == (said.bold, round(said.size)))


_BREAK = "\u2028"  # <br>。接成一段时是一个空格
_STATEMENT_LINE = re.compile(
    r"(?:(?:unaudited|condensed|interim|consolidated)\s++)++(?:balance sheets?|statements? of \w[\w\s/()’'-]*+)"
    r"(?<!\band)(?<!\bof)", re.I)


def _run_in(pieces: list[_Text]) -> list[list[_Text]]:
    """「BORROWINGS. Consolidated total borrowings were…」：全大写、加粗的小标题后面紧跟着正文（通用电气整份这样写），
    分成标题和正文两段，标题去掉句号。没有这样的小标题返回空的。"""
    at = next((i for i, piece in enumerate(pieces) if piece.text.strip() and not piece.style.bold), 0)
    title = "".join(piece.text for piece in pieces[:at]).strip()
    rest = sum(len(piece.text) for piece in pieces[at:])
    if not (title.endswith(".") and title.upper() == title and 6 <= len(title) <= 160 and rest > 40):
        return []
    return [[_Text(title[:-1], pieces[0].style)], pieces[at:]]


def _lines(pieces: list[_Text]) -> list[list[_Text]]:
    """「公司名<br>报表名<br>（单位）」写在一段里：分成几行，报表名才认得出是标题。别的 <br> 只是换行。"""
    if parts := _run_in(pieces):
        return parts
    lines: list[list[_Text]] = [[]]
    for piece in pieces:
        if piece.text == _BREAK:
            lines.append([])
        else:
            lines[-1].append(piece)
    if len(lines) > 1 and any(_STATEMENT_LINE.fullmatch(_para(line).text) for line in lines):
        return lines
    return [pieces]


class _Flow:
    """把树摊平：一段段字、一张张表，翻页的地方页码加一。"""

    def __init__(self, tags: Tags | None = None) -> None:
        self.items: list = []  # _Para 或 Table
        self.page = 1
        self.tags = tags or Tags()
        self._line: list[_Text] = []
        self._last: tuple[_Place, _Para] | None = None  # 印刷版面里刚读完、还没结束的那一行

    def flush(self) -> None:
        self._last = None
        for pieces in _lines(self._line) if self._line else ():
            para = _para(pieces)
            if para.text and not _RULE.fullmatch(para.text):
                para.page = para.last_page = self.page
                self.items.append(para)
        self._line = []

    def _set_line(self, node: _Node, style: _Style, place: _Place) -> None:
        """印刷版面里的一行：和上一行挨着、字的样子一样的，接成一段。"""
        before, self._line = self._line, []
        self.read(node, style)
        here, self._line = self._line, before
        said = _para(here)
        if not said.text:
            return
        if self._last is None or not _same_para(*self._last, place, said):
            self.flush()
        self._line += [_Text(" ", style), *here]
        self._last = place, said

    def turn(self) -> None:
        self.flush()
        self.page += 1

    def read(self, node: _Node, style: _Style, tag: _Tag | None = None) -> None:
        blank = False  # 连着两个 <br> 是另起一段
        for kid in node.kids:
            if isinstance(kid, str):
                if kid.strip():
                    blank = False
                self._line.append(_Text(kid, style, tag))
                continue
            if _hidden(kid):
                continue
            before, after = _breaks(kid)
            if before or self.items and _is_sheet(kid):
                self.turn()
            if kid.tag == "br":
                if blank:
                    self.flush()
                self._line.append(_Text(_BREAK, style))
                blank = True
            elif kid.tag == "table":
                self.flush()
                if _is_frame(kid):
                    self._unwrap(kid, _styled(kid, style))
                    continue
                for item in _read_table(kid, _styled(kid, style), self.page, self.tags):
                    item.page = item.last_page = self.page
                    self.items.append(item)
            elif place := kid.tag in _BLOCK and _place(kid, node):
                self._set_line(kid, _styled(kid, style), place)
            elif kid.tag == "hr" or kid.tag in _BLOCK and not _flows(kid):
                self.flush()
                self.read(kid, _styled(kid, style))
                self.flush()
            else:
                self.read(kid, _styled(kid, style), _tag(kid) or tag)
            if after:
                self.turn()

    def _unwrap(self, node: _Node, style: _Style) -> None:
        """只当框用的表：里面是整页的字和真正的表，一格一格照着往下读。"""
        for kid in node.kids:
            if isinstance(kid, str) or _hidden(kid):
                continue
            if kid.tag in _CELL:
                self.read(kid, _styled(kid, style))
                self.flush()
            else:
                self._unwrap(kid, _styled(kid, style))


# ---------------------------------------------------------------- 表格


@dataclass(slots=True)
class _Cell:
    start: int
    end: int
    para: _Para

    @property
    def text(self) -> str:
        return self.para.text


_MONEY = r"(?:US|NT|HK|C|A|S)?\$|[€£¥₩]|RMB|Rmb|CNY|USD"
_PREFIX = re.compile(rf"(?:{_MONEY})?\s*[(（]?|[-–−+]")
_SUFFIX = re.compile(r"[)）]?\s*(?:%|bps|bp|pts?\.?|pp|x|X)?\s*[)）]?\s*[⁰¹²³⁴-⁹⁽⁾ᵃ-ᶻ*]*")
_DASHES = frozenset(("—", "–", "-", "−", "--", "N/A", "n/a", "NM", "nm", "N/M", "n/m", "*", "**", "Nil", "nil"))
_LONE = re.compile(r"[-–−—+]|\*+")  # 自己就能当一个数的记号
_DECORATION = re.compile(rf"{_MONEY}|[\s()（）%+\-–—−*⁰¹²³⁴-⁹⁽⁾ᵃ-ᶻ]|(?:bps|bp|pts?\.?|pp|[xX])$")
_PLAIN_FIGURE = re.compile(r"(?:\d{1,3}(?:,\d{3})+|\d+)?(?:\.\d+)?")
_YEAR = re.compile(  # 「2025」「2027-2028」「2026 US$」
    r"(?:19|20)\d\d(?:\s*[-–—]\s*(?:19|20)\d\d)?\s*(?:RMB|(?:US|NT|HK)?\$|€)?\s*(?:[⁰¹²³⁴-⁹⁽⁾ᵃ-ᶻ*†‡]+|\(\w\))?")


_RANGE = re.compile(r"(\S*\d\S*)\s*(?:-|–|—|to)\s*(\S*\d\S*)")


def is_figure(text: str) -> bool:
    """「$201,183」「(4.2)%」「—」「$—」「N/A」，区间「3.93% - 4.11%」也算。"""
    if text in _DASHES:
        return True
    if (ends := _RANGE.fullmatch(text)) and all(is_figure(end) for end in ends.groups()):
        return True
    bare = _DECORATION.sub("", text)
    if not bare:
        return re.search(r"[—–−-]", text) is not None
    return _PLAIN_FIGURE.fullmatch(bare) is not None


def _cells_of(table: _Node, style: _Style) -> list[list[_Cell]]:
    """每行有字的格子，和它们占第几列到第几列。跨行的格子把下面几行的位置占着。"""
    rows: list[list[_Cell]] = []
    held: dict[int, int] = {}  # 第几列还被上面跨行的格子占几行

    def visit(node: _Node, style: _Style) -> None:
        for kid in node.kids:
            if isinstance(kid, str) or _hidden(kid):
                continue
            if kid.tag != "tr":
                if kid.tag in ("tbody", "thead", "tfoot") or kid.tag.startswith("ix:"):
                    visit(kid, _styled(kid, style))
                continue
            here, at = [], 0
            taken = {col for col, left in held.items() if left > 0}
            row_style = _styled(kid, style)
            for cell in _row_cells(kid):
                while at in taken:
                    at += 1
                wide, tall = _span(cell, "colspan"), _span(cell, "rowspan")
                flow = _Flow()
                flow.read(cell, _styled(cell, row_style))
                flow.flush()
                if flow.items:
                    here.append(_Cell(at, at + wide, _joined(flow.items)))
                if tall > 1:
                    held.update({col: tall for col in range(at, at + wide)})
                at += wide
            for col in list(held):
                held[col] -= 1
                if held[col] <= 0:
                    del held[col]
            rows.append(here)

    visit(table, style)
    return rows


def _is_frame(table: _Node) -> bool:
    """格子里另有两行以上的表，或者整张表只有一格有字、里面排着好几段的，是拿来当框的。"""
    inside = list(_all(table))
    if any(node.tag == "table" and sum(kid.tag == "tr" for kid in _all(node)) > 1 for node in inside):
        return True
    cells = [node for node in inside if node.tag in _CELL and _has_text(node)]
    return len(cells) == 1 and sum(kid.tag in ("p", "div", "table") for kid in _all(cells[0])) > 3


def _has_text(node: _Node) -> bool:
    return any(isinstance(kid, str) and kid.strip() for part in (node, *_all(node)) for kid in part.kids)


def _row_cells(row: _Node):
    """一行里的格子。藏起来的（「display:none」）浏览器不给它留位置，算进去的话，列名就和底下的数错开了。"""
    for kid in row.kids:
        if isinstance(kid, str) or _hidden(kid):
            continue
        if kid.tag in _CELL:
            yield kid
        elif kid.tag.startswith("ix:"):
            yield from _row_cells(kid)


def _span(cell: _Node, name: str) -> int:
    value = cell.attrs.get(name, "").strip()
    return min(max(int(value), 1), 200) if value.isdigit() else 1


def _joined(items: list) -> _Para:
    """一格里有几行字（或者套着一张小表），接成一段。"""
    paras = [item if isinstance(item, _Para) else _Para(" ".join(c for row in item.rows for c in row if c))
             for item in items]
    first = paras[0]
    if len(paras) == 1:
        return first
    return replace(first, text=" ".join(p.text for p in paras), bold=all(p.bold for p in paras),
                   italic=all(p.italic for p in paras), linked=all(p.linked for p in paras))


def _whole(rows: list[list[_Cell]]) -> list[list[_Cell]]:
    """「$」「(4,352」「)」「%」拼回一个数。

    单独一格的「-」「*」多半是「没有」「不适用」，自己就是那一列的数：粘到旁边的数上，会凭空多出一个负号，两列还会并成
    一列。拆开写的正负号要看上下：那一列没有别的东西，上面又有一格同时盖着它和旁边那个数，才粘。"""
    cells = [cell for row in rows for cell in row]

    @cache
    def belongs(start: int, end: int, left: int, right: int) -> bool:
        """第 start 到 end 列只放记号，归 left 到 right 列的那个数。"""
        if any(cell.start < end and start < cell.end and not (cell.start < right and left < cell.end)
               and not _LONE.fullmatch(cell.text) for cell in cells):
            return False
        low, high = min(start, left), max(end, right)
        return any(0 < cell.start <= low and high <= cell.end <= cell.start + 6 for cell in cells)

    out: list[list[_Cell]] = []
    for row in rows:
        line: list[_Cell] = []
        for cell in row:
            prev = line[-1] if line else None
            if prev is None:
                line.append(cell)
                continue
            after = is_figure(prev.text) and not _dated(prev.text) and _SUFFIX.fullmatch(cell.text) is not None
            before = _PREFIX.fullmatch(prev.text) is not None and is_figure(cell.text)
            if after and _LONE.fullmatch(cell.text):
                after = prev.end == cell.start and belongs(cell.start, cell.end, prev.start, prev.end)
            if before and _LONE.fullmatch(prev.text):
                before = prev.end == cell.start and belongs(prev.start, prev.end, cell.start, cell.end)
            if after or before:
                para = prev.para if after else cell.para
                line[-1] = _Cell(prev.start, cell.end, replace(para, text=prev.text + cell.text))
            else:
                line.append(cell)
        out.append(line)
    return out


def _values(row: list[_Cell]) -> list[_Cell]:
    """一行里的数。最左边那一格是项目名，「2026」「10」也算名字。"""
    return [cell for at, cell in enumerate(row) if (at or cell.start) and is_figure(cell.text)]


def _dated(text: str) -> bool:
    """单独一个年份（「2027-2028」也算），后面顶多带币种、注号：多半是列名。"""
    return _YEAR.fullmatch(text) is not None


def _union(cells) -> list[list[int]]:
    """左右有重叠的格子算同一列：[[起, 止]]。"""
    spans: list[list[int]] = []
    for start, end in sorted((cell.start, cell.end) for cell in cells):
        if spans and start < spans[-1][1]:
            spans[-1][1] = max(spans[-1][1], end)
        else:
            spans.append([start, end])
    return spans


def _over(cell: _Cell, spans: list[list[int]]) -> list[int]:
    return [i for i, (start, end) in enumerate(spans) if cell.start < end and start < cell.end]


def _nearest(cell: _Cell, spans: list[list[int]], first: int = 0) -> int:
    """离哪一列最近，从第 first 列看起。"""
    middle = (cell.start + cell.end) / 2
    return min(range(first, len(spans)), key=lambda i: abs((spans[i][0] + spans[i][1]) / 2 - middle))


def _named(cell: _Cell, spans: list[list[int]]) -> list[int]:
    """一格列名管哪几列。底下没有对着的，归最近的那一列；在项目名右边的，不归项目名那一列。"""
    return _over(cell, spans) or [_nearest(cell, spans, int(len(spans) > 1 and cell.start >= spans[0][1]))]


_ITEM_ROW = re.compile(r"(?:PART|ITEM|NOTE)\b", re.I)


def _read_table(node: _Node, style: _Style, page: int, tags: Tags) -> list:
    """一张 <table>：真的表格返回一个 Table，只是拿来排版的返回一段段字，目录返回空。"""
    rows = _whole([row for row in _cells_of(node, style) if row])
    if not rows:
        return []
    links = sum(any(cell.para.linked for cell in row) for row in rows)
    if len(rows) >= 4 and links >= 0.5 * len(rows):
        return []  # 目录：每行都跳到页内别处
    data = [i for i, row in enumerate(rows) if any(not _dated(cell.text) for cell in _values(row))]
    if not data:
        return _layout(rows) if max(map(len, rows)) <= 2 else [_words_only(rows, page)]
    if len(rows) >= 4 and sum(bool(_ITEM_ROW.match(row[0].text)) for row in rows) >= 0.5 * len(rows):
        return []  # 没做链接的目录
    return [_figures_table(part, first, page, tags) for part, first in _stacked(rows, data)]


_MONTH = r"(?:jan|feb|mar|apr|may|june?|july?|aug|sept?|oct|nov|dec)[a-z]*\.?"
_SPAN_NAME = re.compile("|".join((  # 列名里说期间的
    r"[(（]?(?:for\s+)?(?:the\s+)?(?:first\s+)?"
    r"(?:three|six|nine|twelve|thirteen|\d{1,2}|(?:twenty|thirty|fifty)-\w+)[\s-]+(?:months?|weeks?)",
    r"(?:for\s+)?(?:the\s+)?(?:(?:first|second|third|fourth|two|three|fiscal)\s+)*(?:years?|quarters?)\b",
    rf"(?:as\s+)?(?:of|at)\s+{_MONTH}", rf"{_MONTH}\s+(?:\d{{1,2}}|(?:19|20)\d\d)\b", r"[1-4]q|q[1-4]",
    r"(?:fiscal\s+(?:year\s+)?|fy\s*)?(?:19|20)\d\d\b")), re.I)
_OTHER_NAME = re.compile(  # 和期间并排的别的列名
    r"[$%]?\s*(?:notes?|change|total|(?:in|de)crease|variance|(?:un)?audited|percent|amounts?|rmb|us\$|nt\$|%)", re.I)


def _all_names(row: list[_Cell]) -> bool:
    """这一行全是列名，没有项目名也没有数：「June 30, 2026 | June 30, 2025 | Change」。"""
    said = [cell for cell in row if not UNIT_LINE.match(cell.text)]
    if not any(_SPAN_NAME.match(cell.text) for cell in said) or not any(cell.start for cell in said):
        return False
    return all(len(cell.text) <= 80 and (_SPAN_NAME.match(cell.text) or cell.start and _OTHER_NAME.match(cell.text))
               for cell in said)


_PERIOD_WORD = re.compile(
    rf"\b(?:as|of|at|for|the|and|ended|ending|fiscal|years?|quarters?|months?|weeks?|(?:un)?audited|first|second|third|fourth"
    rf"|two|three|six|nine|twelve|(?:thir|four)teen|(?:twenty|thirty|forty|fifty)-\w+|{_MONTH}|\d{{1,2}}|(?:19|20)\d\d)(?!\w)",
    re.I)


def _is_period(text: str) -> bool:
    """整句只说是哪一期：「2024」「December 31, 2024 (in millions)」「Two Quarters Ended」。"""
    bare = re.sub(r"[(（][^)）]*[)）]", " ", text).strip()
    bare = re.sub(r"^as of (?:or|and) (?=for\b)", "", bare, flags=re.I)
    return (len(text) <= 90 and _SPAN_NAME.match(bare) is not None
            and re.search(r"\d|\bended\b", bare, re.I) is not None
            and re.search(r"\w", _PERIOD_WORD.sub(" ", bare)) is None)


_LASTED = re.compile(r"\bended\b", re.I)


def _titled(row: list[_Cell]) -> bool:
    """项目名那一列写着这一段是哪一期。"""
    return row[0].start == 0 and _is_period(row[0].text)


def _stacked(rows: list[list[_Cell]], data: list[int]) -> list[tuple[list[list[_Cell]], int]]:
    """一张表里上下叠着几段，拆成几张，不然后一段全挂在前一段的期间下。两种叠法：中间又印一遍列名（三个月的一段、
    九个月的一段）；列名只印一遍，每段头上单独一行写着「2025」「December 31, 2024」。
    返回 [(这一段的行, 第几行开始有数)]。"""
    figures = set(data)
    titled = any(_titled(row) for row in rows[:data[0]])
    starts: list[int] = []
    for i in range(data[0] + 1, data[-1]):
        if i in figures or not (_all_names(rows[i]) or titled and _titled(rows[i])):
            continue
        if figures.isdisjoint(range(starts[-1] if starts else 0, i)):  # 列名分几行写的，接着上一行
            continue
        while i - 1 not in figures and rows[i - 1][0].start > 0:  # 上面还有一行管几列的大列名
            i -= 1
        starts.append(i)
    out = []
    names: list[list[_Cell]] = []  # 前面那段一列一个的那几行列名
    for start, end in pairwise([0, *starts, len(rows)]):
        part = rows[start:end]
        first = next((i for i, at in enumerate(range(start, end)) if at in figures), None)
        if first is None:  # 只有列名没有数
            continue
        columns = [row for row in part[:first] if sum(cell.start > 0 for cell in row) > 1]
        if start and not columns:  # 只写了「Nine Months Ended」「2024」：别的列名照前一段的
            top = next((i for i, row in enumerate(part[:first]) if not (_all_names(row) or _titled(row))), first)
            said = " ".join(row[0].text for row in part[:top])
            kept = [[cell for cell in row if cell.start or not _is_period(cell.text) or not (
                re.search(r"\d", cell.text) or _LASTED.search(said))] for row in names]
            kept = [row for row in kept if row]
            # 管着几列的大列名放在前一段的列名上面，写在项目名那一列的放在下面。
            above = all(cell.start for row in part[:top] for cell in row)
            part = [*part[:top], *kept, *part[top:]] if above else [*kept, *part]
            first += len(kept)
        else:
            names = columns
        out.append((part, first))
    return out


def _layout(rows: list[list[_Cell]]) -> list[_Para]:
    """「•｜一句话」「Item 7.｜标题」：一行接成一段。"""
    out = []
    for row in rows:
        first = row[0].para
        text = " ".join(cell.text for cell in row)
        both = [cell.para for cell in row if any(c.isalnum() for c in cell.text)] or [first]
        out.append(replace(first, text=text, bold=all(p.bold for p in both), italic=all(p.italic for p in both),
                           linked=any(p.linked for p in both), row=True))
    return out


def _words_only(rows: list[list[_Cell]], page: int) -> Table:
    """三列以上、没有数的表：「地点｜用途｜归属」。"""
    spans = _union(cell for row in rows if len(row) > 1 for cell in row)
    if len(spans) < max(map(len, rows)):  # 有格子横跨几列：按格子最多的那一行分列
        widest = max(rows, key=len)
        spans = [[cell.start, cell.end] for cell in widest]
    table = [_placed(row, spans) for row in rows]
    bold = all(cell.para.bold for cell in rows[0]) and not all(cell.para.bold for row in rows for cell in row)
    told = [any(re.search(r"\d", cell.text) for cell in row) for row in rows]
    if bold or len(rows[0]) > 1 and not told[0] and sum(told) > 0.5 * len(rows):
        table[0] = [""] * len(spans)
        for cell in rows[0]:  # 横跨几列的，几列都写上
            for at in _over(cell, spans) or [_nearest(cell, spans)]:
                table[0][at] = f"{table[0][at]} {cell.text}".strip()
        return Table(table, 0, 0, page, header_rows=1, ruled=True)
    return Table(table, 0, 0, page, header_rows=0, ruled=True)


def _placed(row: list[_Cell], spans: list[list[int]]) -> list[str]:
    line = [""] * len(spans)
    for cell in row:
        at = (_over(cell, spans) or [_nearest(cell, spans)])[0]
        line[at] = f"{line[at]} {cell.text}".strip()
    return line


@dataclass
class WebTable(Table):
    unit: str = ""  # 官方标签写的单位：「百万美元」
    nameless: list = field(default_factory=list)  # 数字列都没有名字的表：[(第几列, 带标签的数)]
    statement: str = ""  # 三张主表里的哪一张


# 三张主表各有几项别的表里凑不齐的（后一种写法是按国际准则记账的外国公司用的）。
# 报表叫什么名字、名字印在哪儿，各家不一样。
_STATEMENTS = (
    ("Consolidated Balance Sheets", ({"Assets"}, {"LiabilitiesAndStockholdersEquity", "EquityAndLiabilities"})),
    ("Consolidated Statements of Cash Flows", tuple(
        {f"NetCashProvidedByUsedIn{kind}Activities", f"NetCashProvidedByUsedIn{kind}ActivitiesContinuingOperations",
         f"CashFlowsFromUsedIn{kind}Activities"} for kind in ("Operating", "Financing"))),
    ("Consolidated Statements of Income", (
        {"IncomeTaxExpenseBenefit", "IncomeTaxExpenseContinuingOperations"},
        {"NetIncomeLoss", "ProfitLoss", "NetIncomeLossAvailableToCommonStockholdersBasic"},
        {"EarningsPerShareBasic", "EarningsPerShareBasicAndDiluted", "BasicEarningsLossPerShare",
         "BasicAndDilutedEarningsLossPerShare", "IncomeLossFromContinuingOperationsPerBasicShare"})),
)


def _statement(cells: list[_Cell], tags: Tags) -> str:
    """这张表是哪一张主表。分部的、母公司单独的不算，管理层讨论里几行的小结（迪士尼）也不算。"""
    said = {cell.para.tag.name.rpartition(":")[2] for cell in cells
            if (period := tags.periods.get(cell.para.tag.context)) and period.whole}
    return "" if len(said) < 10 else next((name for name, needs in _STATEMENTS if all(said & one for one in needs)), "")


def _under_names(rows: list[list[_Cell]], at: int, left: int) -> bool:
    """列名底下、第一行数上面的小标题：「Net sales:」。有的只占项目名那一列，有的横跨整张表。写着是哪一期的算列名。"""
    row = rows[at]
    if _titled(row) or len(row) == 1 and UNIT_LINE.match(row[0].text):
        return False
    if not any(cell.end > left for cell in row):
        return True
    return (len(row) == 1 and row[0].start == 0
            and any(cell.start >= left for above in rows[:at] for cell in above))


def _heads(row: list[_Cell], spans: list[list[int]]) -> list[_Cell]:
    """这一行里项目名那一列右边的列名。"""
    return [cell for cell in row if cell.start >= spans[0][1]]


def _shifted(row: list[_Cell], spans: list[list[int]]) -> bool:
    """这一行列名和底下的数左右错开了，可是个数一样：有的网页列名那一行少几个留白的格子。按先后一一对应。"""
    heads = _heads(row, spans)
    if len(heads) != len(spans) - 1 or len(heads) < 2:
        return False
    over = [_over(cell, spans) for cell in heads]
    return any(len(found) != 1 for found in over) or len({found[0] for found in over}) < len(over)


def _aligned(rows: list[list[_Cell]], spans: list[list[int]]) -> list[list[tuple[_Cell, list[int]]]]:
    """每一行列名各管哪几列。照位置看；错开的按先后数。底下一行的列名几个一组重复的（「2025｜2026｜2025｜2026」），
    上面个数能整除的，一格管一组。"""
    columns = list(range(1, len(spans)))
    below: dict[int, str] = {}  # 第几列底下最近的一行写着什么
    out = []
    for row in reversed(rows):
        heads = _heads(row, spans)
        line = {id(cell): _named(cell, spans) for cell in row}
        if _shifted(row, spans):
            line |= {id(cell): [at] for cell, at in zip(heads, columns, strict=True)}
        elif 1 < len(heads) < len(columns) and len(columns) % len(heads) == 0:
            size = len(columns) // len(heads)
            names = [below.get(at, "") for at in columns]
            if all(names) and len(set(names[:size])) == size and names == names[:size] * len(heads):
                line |= {id(cell): columns[size * k:size * (k + 1)] for k, cell in enumerate(heads)}
        for cell in row:
            for at in line[id(cell)]:
                below.setdefault(at, cell.text)
        out.append([(cell, line[id(cell)]) for cell in row])
    return out[::-1]


def _figures_table(rows: list[list[_Cell]], first: int, page: int, tags: Tags) -> Table:
    """数字列按数排在哪几格定；别的字落在哪列底下、哪列上面，照位置放。"""
    body = rows[first:]
    spans = _union(cell for row in body for cell in _values(row))
    left = spans[0][0]
    # 数字列之间、之后单独的文字列：「到期日」「第几级」。
    words = _union(cell for row in body for cell in row if cell.start >= left and not _over(cell, spans))
    spans = sorted(spans + words)
    # 项目名那一列右边、数字列左边还有一列字的（「附注」「币种」），一半以上的行都有才单成一列。
    before = [[c for c in row if c.end <= left] for row in body]
    second = [row[1] for row in before if len(row) > 1]
    if len(second) >= 0.5 * len(body):
        spans = [[0, min(c.start for c in second)], *_union(second)[:1], *spans]
    else:
        # 列名常常比数宽一格（「$」那一格），项目名那一列只算到有字的地方，不然头一列的列名归了它。
        ends = [row[0].end for row in body if len(row) > 1 and row[0].end <= left]
        spans = [[0, max(ends, default=left)], *spans]
    depth = first
    while depth and _under_names(rows, depth - 1, left):
        depth -= 1
    if not depth:  # 没有列名。最上面单独说单位的一行还是放在表头
        depth = next((i for i, row in enumerate(rows[:first]) if not UNIT_LINE.match(row[0].text)), first)
    slipped = any(_shifted(row, spans) for row in rows[:depth])
    for row in rows[:0 if slipped else depth]:  # 有列名、底下一个数都没有的列：旁边那列自己有列名，就单成一列，不并过去
        named = {at for cell in row for at in _over(cell, spans)}
        spans += [[cell.start, cell.end] for cell in row
                  if cell.start >= spans[0][1] and not _over(cell, spans) and _named(cell, spans)[0] in named]
        spans.sort()
    names: list[list[str]] = [[] for _ in spans]
    # 「(in millions, except percentages)」横着写在几列上面，是整张表的单位。
    # 几列各写各的（「in units｜in € millions」）留在原处。
    one_unit = len({cell.text for row in rows[:depth] for cell in row
                    if UNIT_LINE.match(cell.text) or _UNIT_CELL.match(cell.text)}) == 1
    for line in _aligned(rows[:depth], spans):
        for at, (cell, over) in enumerate(line):
            if over[0] == 0 and len(over) > 1 and at and _is_period(cell.text):
                over = over[1:]  # 麦当劳头一个年份的格子往左伸进项目名那一列，那一列自己另有一格「In millions」
            if over[0] == 0 and len(over) > 1 or one_unit and UNIT_LINE.match(cell.text):
                over = [0]  # 横跨整张表的一行：表名、单位
            for at in over:
                if not names[at] or names[at][-1] != cell.text:
                    names[at].append(cell.text)
    table = [_placed(row, spans) for row in rows[depth:]]
    head = [" ".join(name) for name in names]
    under, group = [], ""  # 每一行连着它上面的小标题：「Balances at beginning of year: Gross liabilities」
    for line in table:
        group = group if any(line[1:]) else line[0]
        under.append(f"{group} {line[0]}".strip())
    tagged = [(name, cell, _over(cell, spans))
              for row, name in zip(rows[depth:], under, strict=True) for cell in row if cell.para.tag]
    seen = [(at[0], Seen(f"{head[0]} {head[at[0]]}", name, cell.para.tag, cell.text))
            for name, cell, at in tagged if at]
    tags.seen += [one for _at, one in seen]
    for _name, cell, _at in tagged:
        if digits := _digits(cell.text):
            tags.printed.setdefault(digits, set()).add(tags.money(cell.para.tag))
    cells = [cell for _name, cell, _at in tagged]
    rows, named = ([head, *table], 1) if any(names) else (table, 0)
    return WebTable(rows, 0, 0, page, header_rows=named, ruled=True, unit=tags.unit([cell.para.tag for cell in cells]),
                    nameless=[] if any(names[1:]) else seen, statement=_statement(cells, tags))


def _name_columns(items: list, tags: Tags) -> None:
    """列名只在上一张表印了一遍：「毛利」下面紧挨着「毛利率」，2025 年的分部下面紧挨着 2024 年的。列数一样就照用，
    官方标签说的期间和它对不上的不用。"""
    for above, table in pairwise(items):
        if not (isinstance(above, WebTable) and isinstance(table, WebTable) and above.header_rows):
            continue
        head = above.rows[0]
        told = table.rows[0] if table.header_rows else [""] * len(table.rows[0])
        if len(head) != len(told) or len(head) < 3 or any(told[1:]) or not all(head[1:]):
            continue
        corner = told[0] or head[0]
        named = [one._replace(head=f"{corner} {head[at]}") for at, one in table.nameless]
        if any(tags.agrees(one) is False for one in named):
            continue
        table.rows = [[corner, *head[1:]], *table.rows[table.header_rows:]]
        table.header_rows = 1
        tags.seen += named


def _heads_apart(items: list, tags: Tags) -> list:
    """列名单独做成一张小表、紧挨着放在数的上面（丰田的利润表）：「附注｜2024 年｜2025 年｜2026 年」。最后一行一格管
    一列，而且官方标签说的期间对得上，才接回去。再上面几行（「Yen in millions」）是整张表的。"""
    out: list = []
    for item in items:
        above = out[-1] if out else None
        if (isinstance(item, WebTable) and item.nameless and type(above) is Table and not above.header_rows
                and len(above.rows) <= 3 and len(above.rows[-1]) == len(item.rows[0]) - 1):
            names = above.rows[-1]
            corner = " ".join(cell for row in above.rows[:-1] for cell in row if cell)
            named = [one._replace(head=f"{corner} {names[at - 1]}") for at, one in item.nameless if at]
            agreed = [tags.agrees(one) for one in named]
            if all(_SPAN_NAME.match(name) or _OTHER_NAME.match(name) for name in names) and True in agreed and (
                    False not in agreed):
                out[-1] = replace(item, rows=[[corner, *names], *item.rows], header_rows=1, nameless=[])
                tags.seen += named
                continue
        out.append(item)
    return out


# 单独一行说单位的：「(In millions, except per share data)」「(in thousands)」「(Unit: NT$ million)」。
UNIT_LINE = re.compile(
    r"[(（]?\s*(?:all\s+)?(?:(?:dollars?|amounts?|figures|tabular|shares?|U\.?S\.?|RMB|NT\$|US\$|\$|€|euros?)[\w\s.,$&’']{0,40}?)?"
    r"\b(?:in|expressed in)\s+(?:[\w€$£]+\s+){0,4}?(?:millions|thousands|billions)\b(?:U\.S\.|[^.]){0,160}[)）]?\.?$"
    r"|[(（]?\s*units?:[^.]{0,40}\b(?:million|thousand|billion)s?\b[^.]{0,60}[)）]?\.?$", re.I)

_UNIT_CELL = re.compile(r"[(（]?in\s+(?:units|%|percent)", re.I)

# ---------------------------------------------------------------- 页眉页脚


def _line_of(item: _Para | Table) -> str:
    """一段字，或者排成一两行小表的「52｜JPMorgan Chase & Co./2025 Form 10-K」。"""
    if isinstance(item, _Para):
        return item.text
    return " ".join(cell for row in item.rows for cell in row if cell) if len(item.rows) - item.header_rows <= 2 else ""


def _drop_furniture(items: list, pages: int) -> tuple[list, dict[int, int], Counter]:
    """每页头尾重复的几行去掉（页码换成 #）。返回剩下的、{第几页: 印在上面的页码}、去掉了哪些。"""
    by_page: dict[int, list[int]] = {}
    for index, item in enumerate(items):
        by_page.setdefault(item.page, []).append(index)
    lines: dict[int, str] = {}  # 第几块 → 写着什么
    for index, item in enumerate(items):
        said = _line_of(item)
        # 「(In millions)」每页都印在表的上面，那是表的单位，留着。
        if said and len(said) <= 120 and not UNIT_LINE.match(said):
            lines[index] = re.sub(r"\d+|\b[ivxl]+\b", "#", said.lower())
    keys: dict[int, str] = {}  # 每页头四行、末三行的
    seen: dict[str, set[int]] = {}
    for page, found in by_page.items():
        for index in {*found[:4], *found[-3:]} & lines.keys():
            keys[index] = lines[index]
            seen.setdefault(keys[index], set()).add(page)
    gone = {index: key for index, key in keys.items() if len(seen[key]) >= max(3, 0.2 * pages)}
    gone |= _partly_repeated(by_page.values(), keys, gone, items, Counter(lines.values()))
    kept: set[str] = set()
    for index, key in sorted(gone.items()):  # 章名每页都印的，头一次的留着
        text = _line_of(items[index])
        if key not in kept and _SECTION_HEAD.match(text) and not re.search(r"\bcontinued\b", text, re.I):
            kept.add(key)
            del gone[index]
    shifts = Counter()
    for index in gone:
        if number := re.search(r"(?<![\d,.])(\d{1,3})(?![\d,.])\D*$", _line_of(items[index])):
            shifts[items[index].page - int(number[1])] += 1
    shift = shifts.most_common(1)[0][0] if shifts else 0
    labels = {page: page - shift if page > shift else page for page in range(1, pages + 1)}
    for page, found in by_page.items():  # 每章写法不一样、凑不够次数的页脚：「Our Strategy | 5」
        left = [index for index in found if index not in gone]
        for index in {left[0], left[-1]} if left else ():
            if re.fullmatch(rf"[A-Za-z ,&’'.-]{{0,80}}\b{labels[page]}", _line_of(items[index])):
                gone[index] = lines.get(index, "#")
    return [item for index, item in enumerate(items) if index not in gone], labels, Counter(gone.values())


def _partly_repeated(by_page, keys: dict[int, str], gone: dict[int, str], items: list,
                     times: Counter) -> dict[int, str]:
    """只在一截里印的：「Notes to Consolidated Financial Statements (Continued)」，有的只印在双数页上。那一截三成以上的
    页上都是最外面一行，而且多半就在最外面的才算：每页都有的小标题（「Operating margin」）碰巧也会排在页头。
    times 是每种写法一共出现几次。"""
    more: dict[int, str] = {}
    for _ in range(4):
        outside: dict[str, dict[int, int]] = {}
        for found in by_page:
            for side in (found[:4], found[:-4:-1]):
                index = next((at for at in side if at not in gone and at not in more), None)
                if index in keys:
                    outside.setdefault(keys[index], {})[items[index].page] = index
        new = {index: key for key, at in outside.items() for index in at.values()
               if len(at) >= max(5, 0.3 * (max(at) - min(at) + 1), 0.7 * times[key])}
        if not new:
            break
        more |= new
    first = {key: index for index, key in sorted(more.items(), reverse=True)}
    # 头一次的多半是真标题，留着：「(27) Business segment data」。写着接上页的、只有页码的不留。
    keep = {index for key, index in first.items()
            if re.search(r"[a-z]{4}", key) and not re.search(r"\bcontinued\b", key)}
    return {index: key for index, key in more.items() if index not in keep}


_SECTION_HEAD = re.compile(
    r"(?:notes?\s+to\s+(?:the\s+)?(?:(?:condensed|unaudited|interim)\s+)*consolidated"
    r"|(?:(?:condensed|unaudited|interim)\s+)*consolidated\s+(?:condensed\s+)?(?:statements?|balance)"
    r"(?!.*\s(?:analysis|changes$))"  # 摩根大通有一节「Consolidated balance sheets analysis」，是管理层讨论里的
    r"|(?:item\s*\d[a-c]?[\s.:–—-]*)?management[’']s\s+discussion\s+and\s+analysis)\b(?!.*\bcontinued\b)", re.I)

# ---------------------------------------------------------------- 标题

_ITEM = re.compile(r"(?:PART\s+[IV]{1,3}\b|ITEM\s*\d{1,2}[A-C]?\b)", re.I)
_NOTE = re.compile(  # 「NOTE 5: Inventories」「5. Inventories」「(5) Inventories」，迪士尼印成「5.Inventories」
    r"(?:NOTE\s*\d{1,2}\b|\d{1,2}\s*[.–—-]\s+[A-Z]|\(\d{1,2}\)\s+[A-Z]|\d{1,2}\.(?=[A-Z][a-z]))", re.I)
_PART = re.compile(r"[A-F]\.\s*(?=[A-Z\[][a-zA-Z])")  # 20-F 每个 Item 下面分的「B. Liquidity and Capital Resources」


def _is_title(para: _Para, large: set[float]) -> bool:
    """加粗、全大写、斜体的短行是标题；有的公司标题不加粗，只把字放大（英特尔）。large 是比正文大、又很少用的字号。"""
    text = para.text
    if para.linked or not re.search(r"[A-Za-z]{2}", text):
        return False
    if _ITEM.match(text) and (len(text) <= 160 or len(text) <= 300 and not text.endswith(".")):
        return True  # 章名后面有时跟着一长句单位说明
    if not 2 <= len(text) <= 180:
        return False
    if re.search(r"[;,:]$|[a-z)”\"]\.$", text) and not re.search(r"\b(?:Inc|Co|Corp|Ltd|U\.S)\.$", text):
        return False
    if text[0] in "•●○■▪–—-*(" and not _NOTE.match(text):
        return False
    caps = text.upper() == text and len(text) >= 6
    return (para.bold or caps and len(text) <= 120 or para.italic and len(text) <= 100
            or para.size in large and len(text) <= 120 and text[0].isupper())


def _rank_titles(items: list) -> None:
    """字越大、越粗的级别越高。「Item 7.」固定是第 2 级，它分的「B.」、报表和附注的大标题第 3 级，往下按样子排。"""
    looks: Counter = Counter()
    sizes: Counter = Counter()
    for item in items:
        if isinstance(item, _Para):
            sizes[item.size] += len(item.text)
    body = max(sizes, key=sizes.get, default=10.0)
    large = {size for size, count in sizes.items() if size >= 1.1 * body and count <= 0.05 * sizes.total()}
    titles = [item for item in items if isinstance(item, _Para) and _is_title(item, large)]

    def look(para: _Para) -> tuple:
        # 一样大的，全大写的管着加粗的（微软、摩根大通）。「BNSF」「COVID-19」是简称，不算全大写。
        caps = para.text.upper() == para.text and re.search(r"[A-Z]{6}", para.text) is not None
        return (-round(para.size), not caps, not para.bold, para.italic)

    for para in titles:
        if not any(rule.match(para.text) for rule in (_ITEM, _SECTION_HEAD, _NOTE, _PART)):
            looks[look(para)] += 1
    order = {key: place for place, key in enumerate(sorted(looks))}
    for para in titles:
        if _ITEM.match(para.text):
            para.level = 2
        elif any(rule.match(para.text) for rule in (_SECTION_HEAD, _NOTE, _PART)):
            para.level = 3
        else:
            para.level = 4 + order[look(para)]  # 写成正文时最多到第 6 级，这里不封顶：谁套着谁靠它分


# ---------------------------------------------------------------- 接段落


# 话停在这样的词上，后面一定还有：「preferred stock in | Anthropic and …」。「…; and」后面是另起一行的下一条，不算
_LEFT_HANGING = re.compile(
    r"(?:,|[^;] (?:and|or)|\b(?:in|the|of|to|for|with|by|an?|our|from|on|at|as|is|are|was|were|that|which|its|their"
    r"|we|between|including|under|over|into|than))$")


def _goes_on(prev: _Para, para: _Para) -> bool:
    """一句话被翻页切成两截：前一截没有句号，后一截小写开头；停在「in」「the」、逗号上的，后一截从一个名字起头也是。"""
    return (not prev.level and not para.level and not prev.row and not para.row and para.page > prev.last_page
            and len(prev.text) > 60 and not re.search(r"[.!?:;][”\")]?$", prev.text)
            and (re.match(r"[a-z$(\d]", para.text) is not None
                 or _LEFT_HANGING.search(prev.text) is not None and re.match(r"[A-Z]", para.text) is not None))


def _join(items: list) -> list:
    out: list = []
    for item in items:
        prev = out[-1] if out else None
        if isinstance(item, _Para) and isinstance(prev, _Para) and _goes_on(prev, item):
            out[-1] = replace(prev, text=f"{prev.text} {item.text}", last_page=item.page)
        elif (isinstance(item, Table) and isinstance(prev, Table) and item.page == (prev.last_page or prev.page) + 1
              and len(item.rows[0]) == len(prev.rows[0]) and (not item.header_rows or item.rows[0] == prev.rows[0])):
            prev.rows += item.rows[item.header_rows:]
            prev.last_page = item.page
        else:
            out.append(item)
    return out


# ---------------------------------------------------------------- 整份


@dataclass
class Read:
    """读出来的一份：块，和原件上每页的字（拿来对数、做链接）。"""

    filing: Filing
    raw: dict[int, str] = field(default_factory=dict)
    links: dict[int, str] = field(default_factory=dict)  # {第几页: 链接后面接的「#:~:text=…」}
    tags: Tags = field(default_factory=Tags)


def _page_links(items: list, whole: str, labels: dict[int, int]) -> dict[int, str]:
    """点页码要跳到原件的那一页。网页没有页码可以跳，用浏览器的「跳到这几个字」：取这一页头一段开头几个词，
    全文只出现一次的才用。"""
    links: dict[int, str] = {}
    for item in items:
        page = labels.get(item.page, item.page)
        if page in links or not isinstance(item, _Para):
            continue
        words = item.text.split(" ")
        for count in range(4, min(len(words), 14) + 1):
            said = " ".join(words[:count])
            if whole.count(said) == 1:
                links[page] = "#:~:text=" + quote(said, safe="").replace("-", "%2D")
                break
    return links


def read(payload: bytes | str) -> Read:
    """payload 是下载回来的网页。"""
    text = payload if isinstance(payload, str) else _decode(payload)
    if opening := _OPENING.search(text):
        text = text[opening.start():]
    reader = _Reader()
    reader.feed(text)
    reader.close()
    tags = Tags(reader.root)
    flow = _Flow(tags)
    flow.read(reader.root, _Style())
    flow.flush()
    pages = flow.page
    raw: dict[int, str] = {}
    for item in flow.items:
        said = item.text if isinstance(item, _Para) else "\n".join(c for row in item.rows for c in row if c)
        raw[item.page] = raw.get(item.page, "") + said + "\n"
    for item in flow.items:
        if isinstance(item, WebTable) and not item.unit:
            item.unit = tags.implied(item)
    items, labels, dropped = _drop_furniture(_heads_apart(flow.items, tags), pages)
    _name_columns(items, tags)
    _rank_titles(items)
    items = _join(items)
    whole = re.sub(r"\s+", " ", " ".join(raw.values()))
    links = _page_links(items, whole, labels)
    blocks = []
    for item in items:
        page, last = labels.get(item.page, item.page), labels.get(item.last_page or item.page, item.page)
        if isinstance(item, Table):
            item.page = page
            blocks.append(Block("t", page, table=item, last_page=last))
        else:
            kind = "h" if item.level else "p"
            blocks.append(Block(kind, page, item.text, item.level, bold=item.bold, lead=item.lead, last_page=last))
    printed: dict[int, str] = {}  # 封面、目录和正文头几页的页码会撞上，接在一起
    for number, text in raw.items():
        printed[labels.get(number, number)] = printed.get(labels.get(number, number), "") + text
    return Read(Filing(pages, blocks, dropped=dropped), printed, links, tags)


# 附件的网页前面还有几行登记信息，浏览器照样显示：「EX-99.1 2 tm2331044d1_ex99-1.htm EXHIBIT 99.1」。
_OPENING = re.compile(r"<html\b", re.I)


def _decode(payload: bytes) -> str:
    try:
        return payload.decode("utf-8")
    except UnicodeDecodeError:
        return payload.decode("cp1252", "replace")
