"""美国证监会的财报是网页：读成和 PDF 那条路一样的块（标题、段落、表格），后面切段、上网页共用。

表格是真的 <table>，不用按字的位置去猜行和列，难处在别的地方：

- 一个数拆在三格里：「$」「201,183」「)」，格子之间还夹着只管留白的空列。
- 列名横跨几格，分两三行写：「Three Months Ended」下面才是日期。
- 标题没有 <h2>，只是一行加粗的字；项目编号、列表的圆点常常排在一张没有框的表里。
- 整份是一张长网页，翻页是一根带 page-break 的横线，页眉、页脚、页码混在正文里。

三张报表和附注里的数都带着官方标签（iXBRL）：是哪一期的、按百万还是按千列、是不是美元。拿它核列名写的日期，补单位。
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from functools import cache, lru_cache
from html.parser import HTMLParser
from itertools import pairwise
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
    row: bool = False      # 从没有框的表里来的一行
    tag: _Tag | None = None  # 格子里那个数的官方标签


_MARKED = re.compile(r"^(\(\w{1,3}\)|[•●○■▪])(?=[^\s,;.)%])")  # 注的编号、列表的圆点和后面的字之间，网页上靠缩进隔开


# 注号、「th」「TM」才写成角标。整段字都标了靠上对齐的不算。
_MARK = re.compile(r"[\s\d()\[\],*†‡]{1,12}|\s*\(?[a-z]{1,2}\)?\s*|\s*(?:TM|SM)\s*")
_INVISIBLE = str.maketrans("\u2010\u2011", "--", "\u200b\u200c\u200d\u2060\ufeff\xad")


def _para(pieces: list[_Text]) -> _Para:
    text = "".join(p.text.translate(_RAISED) if p.style.raised and _MARK.fullmatch(p.text) else p.text for p in pieces)
    text = re.sub(r"\s+", " ", text.translate(_INVISIBLE)).strip()
    text = _MARKED.sub(r"\1 ", text)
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
                 weights["linked"] >= 0.9 * total, max(sizes, key=sizes.get), tag=tag)


# ---------------------------------------------------------------- 官方标签


class Period(NamedTuple):
    start: date | None  # 某一天的数没有起
    end: date
    whole: bool  # 整个公司的；分部、地区、某一类产品的另外标着


CURRENCY = {"USD": "美元", "CNY": "人民币", "TWD": "新台币", "EUR": "欧元"}
_TIMES = {3: "千", 6: "百万", 9: "十亿"}


class Tags:
    """文件开头那张对照表：标签里的编号是哪一期、什么单位。"""

    def __init__(self, root: _Node | None = None) -> None:
        self.periods: dict[str, Period] = {}
        self.units: dict[str, str] = {}
        self.seen: list[tuple[str, _Tag, str]] = []  # 表里每个带标签的数：(列名, 标签, 印着的字)
        for node in _all(root) if root else ():
            kind, name = node.tag.rpartition(":")[2], node.attrs.get("id", "")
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

    def unit(self, tags: list[_Tag]) -> str:
        """这张表里的金额是什么单位，差不多全一样才说。每股多少、多少股不算金额。"""
        money = Counter((self.units[tag.unit], tag.scale) for tag in tags if tag.unit in self.units)
        if not money:
            return ""
        (currency, scale), count = money.most_common(1)[0]
        if count < 0.9 * money.total() or currency not in CURRENCY or scale not in _TIMES:
            return ""
        return f"人民币{_TIMES[scale]}元" if currency == "CNY" else _TIMES[scale] + CURRENCY[currency]

    def dated(self) -> tuple[int, int]:
        """列名写着哪一期、又带着标签的数有几个，其中期间对不上的几个。"""
        said = [agrees(head, self.periods[tag.context]) for head, tag, _text in self.seen
                if tag.context in self.periods]
        return sum(one is not None for one in said), sum(one is False for one in said)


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
        ("three|3", "twelve|thirteen|sixteen|seventeen|12|13|14|16|17", "quarters?", 75, 125),
        ("six|6", "twenty-four|twenty-six|24|26|27|28", "half", 160, 200),
        ("nine|9", "thirty-six|thirty-nine|36|39|40", "_", 245, 290),
        ("twelve|12", "fifty-two|fifty-three|52|53", r"years?\s+ended", 345, 385)))


def agrees(head: str, period: Period) -> bool | None:
    """列名说的期间和官方标签一样不一样。列名看不出是哪一年的返回 None。"""
    years = {int(year) for year in re.findall(r"(?<!\d)(?:19|20)\d\d(?!\d)", head)}
    if len(years) != 1:
        return None
    start, end, _whole = period
    year = years.pop()
    months = {_MONTH_NAMES[word] for word in re.findall(r"[a-z]+", head.lower()) if word in _MONTH_NAMES}
    # 财年结束在 1 月头几天的，照样叫上一年；财年叫法比日历早一年的（2026 财年 2026 年 1 月底结束）年份一样。
    ends = {end.year} | ({end.year - 1} if end.month == 1 and end.day <= 10 and not months else set())
    if year not in ends or len(months) == 1 and end.month not in months and not (
            end.day <= 7 and (end - timedelta(days=7)).month in months):
        return False
    said = [(low, high) for pattern, low, high in _LENGTHS if pattern.search(head)]
    if start is None or len(said) != 1:
        return True
    return said[0][0] <= (end - start).days <= said[0][1]


# ---------------------------------------------------------------- 从上往下读


class _Flow:
    """把树摊平：一段段字、一张张表，翻页的地方页码加一。"""

    def __init__(self, tags: Tags | None = None) -> None:
        self.items: list = []  # _Para 或 Table
        self.page = 1
        self.tags = tags or Tags()
        self._line: list[_Text] = []

    def flush(self) -> None:
        if self._line:
            para = _para(self._line)
            self._line = []
            if para.text:
                para.page = para.last_page = self.page
                self.items.append(para)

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
            if before:
                self.turn()
            if kid.tag == "br":
                if blank:
                    self.flush()
                self._line.append(_Text(" ", style))
                blank = True
            elif kid.tag == "table":
                self.flush()
                if _is_frame(kid):
                    self._unwrap(kid, _styled(kid, style))
                    continue
                for item in _read_table(kid, _styled(kid, style), self.page, self.tags):
                    item.page = item.last_page = self.page
                    self.items.append(item)
            elif kid.tag == "hr" or kid.tag in _BLOCK:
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
_YEAR = re.compile(r"(?:19|20)\d\d\s*(?:[⁰¹²³⁴-⁹⁽⁾ᵃ-ᶻ*†‡]+|\(\w\))?")


def is_figure(text: str) -> bool:
    """「$201,183」「(4.2)%」「—」「$—」「N/A」。"""
    if text in _DASHES:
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
    """格子里另有两行以上的表，或者整张表只有一格、里面排着好几段的，是拿来当框的。"""
    inside = list(_all(table))
    if any(node.tag == "table" and sum(kid.tag == "tr" for kid in _all(node)) > 1 for node in inside):
        return True
    cells = [node for node in inside if node.tag in _CELL]
    return len(cells) == 1 and sum(kid.tag in ("p", "div", "table") for kid in _all(cells[0])) > 3


def _row_cells(row: _Node):
    for kid in row.kids:
        if isinstance(kid, str):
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
    """单独一个年份，后面顶多带个注号：多半是列名。"""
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
    r"[(（]?(?:for\s+)?(?:the\s+)?(?:three|six|nine|twelve|thirteen|\d{1,2}|(?:twenty|thirty|fifty)-\w+)[\s-]+(?:months?|weeks?)",
    r"(?:for\s+)?(?:the\s+)?(?:(?:first|second|third|fourth|fiscal)\s+)?(?:years?|quarters?)\b",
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


def _stacked(rows: list[list[_Cell]], data: list[int]) -> list[tuple[list[list[_Cell]], int]]:
    """一张表里上下叠着几段，中间又印一遍列名（三个月的一段、九个月的一段）：拆成几张，不然后一段全挂在前一段的期间下。
    返回 [(这一段的行, 第几行开始有数)]。"""
    starts = [i for i in range(data[0] + 1, data[-1]) if _all_names(rows[i]) and not _all_names(rows[i - 1])]
    out = []
    names: list[list[_Cell]] = []  # 前一段一列一个的那几行列名
    for start, end in pairwise([0, *starts, len(rows)]):
        part = rows[start:end]
        first = next((i for i, at in enumerate(range(start, end)) if at in data), None)
        if first is None:  # 只有列名没有数
            continue
        heads = part[:first]
        columns = [row for row in heads if sum(cell.start > 0 for cell in row) > 1]
        if start and not columns:  # 只写了「Nine Months Ended」：年份照前一段的
            part, first = [*heads, *names, *part[first:]], first + len(names)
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
    named = all(cell.para.bold for cell in rows[0]) and not all(cell.para.bold for row in rows for cell in row)
    return Table(table, 0, 0, page, header_rows=1 if named else 0, ruled=True)


def _placed(row: list[_Cell], spans: list[list[int]]) -> list[str]:
    line = [""] * len(spans)
    for cell in row:
        at = (_over(cell, spans) or [_nearest(cell, spans)])[0]
        line[at] = f"{line[at]} {cell.text}".strip()
    return line


@dataclass
class WebTable(Table):
    unit: str = ""  # 官方标签写的单位：「百万美元」


def _under_names(rows: list[list[_Cell]], at: int, left: int) -> bool:
    """列名底下、第一行数上面的小标题：「Net sales:」。有的只占项目名那一列，有的横跨整张表。"""
    row = rows[at]
    if not any(cell.end > left for cell in row):
        return True
    return (len(row) == 1 and row[0].start == 0 and not UNIT_LINE.match(row[0].text)
            and any(cell.start >= left for above in rows[:at] for cell in above))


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
    for row in rows[:depth]:  # 有列名、底下一个数都没有的列：旁边那列自己有列名，这个就单成一列，不并过去
        named = {at for cell in row for at in _over(cell, spans)}
        spans += [[cell.start, cell.end] for cell in row
                  if cell.start >= spans[0][1] and not _over(cell, spans) and _named(cell, spans)[0] in named]
        spans.sort()
    names: list[list[str]] = [[] for _ in spans]
    for row in rows[:depth]:
        for cell in row:
            over = _named(cell, spans)
            if over[0] == 0 and len(over) > 1:
                over = [0]  # 横跨整张表的一行：表名、单位
            for at in over:
                if not names[at] or names[at][-1] != cell.text:
                    names[at].append(cell.text)
    table = [_placed(row, spans) for row in rows[depth:]]
    head = [" ".join(name) for name in names]
    tagged = [(cell, _over(cell, spans)) for row in rows[depth:] for cell in row if cell.para.tag]
    tags.seen += [(f"{head[0]} {head[at[0]]}", cell.para.tag, cell.text) for cell, at in tagged if at]
    unit = tags.unit([cell.para.tag for cell, _at in tagged])
    if not any(names):
        return WebTable(table, 0, 0, page, header_rows=0, ruled=True, unit=unit)
    return WebTable([head, *table], 0, 0, page, header_rows=1, ruled=True, unit=unit)


# 单独一行说单位的：「(In millions, except per share data)」「(in thousands)」「RMB in millions」。
UNIT_LINE = re.compile(
    r"[(（]?\s*(?:all\s+)?(?:(?:dollars?|amounts?|figures|tabular|shares?|U\.?S\.?|RMB|NT\$|US\$|\$|€|euros?)[\w\s.,$&’']{0,40}?)?"
    r"\b(?:in|expressed in)\s+(?:\w+\s+){0,4}?(?:millions|thousands|billions)\b(?:U\.S\.|[^.]){0,160}[)）]?\.?$", re.I)

# ---------------------------------------------------------------- 页眉页脚


def _drop_furniture(items: list, pages: int) -> tuple[list, dict[int, int], Counter]:
    """每页头尾重复的几行去掉（页码换成 #）。返回剩下的、{第几页: 印在上面的页码}、去掉了哪些。"""
    by_page: dict[int, list[int]] = {}
    for index, item in enumerate(items):
        by_page.setdefault(item.page, []).append(index)
    seen: Counter = Counter()
    ends: list[tuple[int, str]] = []
    for found in by_page.values():
        edge = dict.fromkeys([*found[:4], *found[-3:]])
        for index in edge:
            item = items[index]
            if isinstance(item, _Para) and len(item.text) <= 120:
                key = re.sub(r"\d+|\b[ivxl]+\b", "#", item.text.lower())
                ends.append((index, key))
        seen.update({key for index, key in ends if items[index].page == items[found[0]].page})
    need = max(3, 0.2 * pages)
    gone: dict[int, str] = {}
    kept: set[str] = set()
    for index, key in ends:
        if seen[key] < need:
            continue
        text = items[index].text
        if _SECTION_HEAD.match(text) and key not in kept:
            kept.add(key)  # 「Notes to Consolidated Financial Statements」每页都印：头一次的留着
            continue
        gone[index] = key
    shifts = Counter()
    for index in gone:
        if number := re.search(r"(?<![\d,.])(\d{1,3})(?![\d,.])\D*$", items[index].text):
            shifts[items[index].page - int(number[1])] += 1
    shift = shifts.most_common(1)[0][0] if shifts else 0
    labels = {page: page - shift if page > shift else page for page in range(1, pages + 1)}
    return [item for index, item in enumerate(items) if index not in gone], labels, Counter(gone.values())


_SECTION_HEAD = re.compile(
    r"(?:notes?\s+to\s+(?:the\s+)?(?:condensed\s+|unaudited\s+|interim\s+)*consolidated|(?:condensed\s+|unaudited\s+)*consolidated\s+"
    r"(?:statements?|balance))\b(?!.*\bcontinued\b)", re.I)

# ---------------------------------------------------------------- 标题

_ITEM = re.compile(r"(?:PART\s+[IV]{1,3}\b|ITEM\s*\d{1,2}[A-C]?\b)", re.I)
_NOTE = re.compile(r"(?:NOTE\s*\d{1,2}\b|\d{1,2}\s*[.–—-]\s+[A-Z]|\(\d{1,2}\)\s+[A-Z])", re.I)


def _is_title(para: _Para) -> bool:
    text = para.text
    if not 2 <= len(text) <= 180 or para.linked or not re.search(r"[A-Za-z]{2}", text):
        return False
    if _ITEM.match(text) and len(text) <= 160:
        return True
    if re.search(r"[;,:]$|[a-z)”\"]\.$", text) and not re.search(r"\b(?:Inc|Co|Corp|Ltd|U\.S)\.$", text):
        return False
    if text[0] in "•●○■▪–—-*(" and not _NOTE.match(text):
        return False
    caps = text.upper() == text and len(text) >= 6
    return para.bold or caps and len(text) <= 120 or para.italic and len(text) <= 100


def _rank_titles(items: list) -> None:
    """字越大、越粗的级别越高。「Item 7.」固定是第 2 级，报表和附注的大标题第 3 级，往下按样子排。"""
    looks: Counter = Counter()
    titles = [item for item in items if isinstance(item, _Para) and _is_title(item)]

    def look(para: _Para) -> tuple:
        caps = para.text.upper() == para.text
        return (-round(para.size), not para.bold, not caps, para.italic)

    for para in titles:
        if not (_ITEM.match(para.text) or _SECTION_HEAD.match(para.text) or _NOTE.match(para.text)):
            looks[look(para)] += 1
    order = {key: place for place, key in enumerate(sorted(looks))}
    for para in titles:
        if _ITEM.match(para.text):
            para.level = 2
        elif _SECTION_HEAD.match(para.text) or _NOTE.match(para.text):
            para.level = 3
        else:
            para.level = min(4 + order[look(para)], 6)


# ---------------------------------------------------------------- 接段落


def _goes_on(prev: _Para, para: _Para) -> bool:
    """一句话被翻页切成两截：前一截没有句号，后一截小写开头。"""
    return (not prev.level and not para.level and not prev.row and not para.row and para.page > prev.last_page
            and len(prev.text) > 60 and not re.search(r"[.!?:;][”\")]?$", prev.text)
            and re.match(r"[a-z$(\d]", para.text) is not None)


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
    items, labels, dropped = _drop_furniture(flow.items, pages)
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
            blocks.append(Block(kind, page, item.text, item.level, bold=item.bold, last_page=last))
    return Read(Filing(pages, blocks, dropped=dropped), {labels.get(p, p): t for p, t in raw.items()}, links, tags)


# 附件的网页前面还有几行登记信息，浏览器照样显示：「EX-99.1 2 tm2331044d1_ex99-1.htm EXHIBIT 99.1」。
_OPENING = re.compile(r"<html\b", re.I)


def _decode(payload: bytes) -> str:
    try:
        return payload.decode("utf-8")
    except UnicodeDecodeError:
        return payload.decode("cp1252", "replace")
