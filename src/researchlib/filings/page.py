"""财报的阅读页：把一块块正文排成在手机上读得下去的网页。

字和数照库里的原样，一个不改，这里只管怎么摆：

- 列名在正文里是几层合成一层写的（「截至6月30日止六个月 2026年 （人民币百万元）」），照原件分回几层；每一列都有的
  期间、单位提到表的上面写一遍，不在每个列名里重复。
- 小标题那几行横着通栏，合计加粗，附注那一列收窄，数靠右对齐不折行。表比屏幕宽才左右滑，行名留在原处；整句话的
  「变动原因」一列写到这一行的下面。
- 页码印在下一块的右上角，不单占一行。
- 条目缩进，注释用小字。
- 标题分几级是转换时定的（``ranks.ranked``），这里照着排大小、列目录。
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from html import escape
from itertools import groupby

from researchlib.filings import totals
from researchlib.filings.article import (
    _AMOUNT_CELL,
    _NOTE_COLUMN,
    Part,
    _headings,
    _names_again,
    _opened,
    _rows_zh,
    _title_zh,
    is_english,
    table_lines,
)
from researchlib.filings.select import title_only

# ---- 标题和目录 --------------------------------------------------------------------------------

_DEEPEST = 4  # 分到第几级为止，再往下的看着一样大


@dataclass(frozen=True)
class Heading:
    """目录里的一条。"""

    anchor: str
    text: str
    zh: str
    depth: int  # 1 是章


def outline(parts: Sequence[Part]) -> dict[int, int]:
    """每个标题在第几级，{第几块: 级}。正文里用到的几种级别从 1 排起。

    只有一种级别的：十来个（网易、哔哩哔哩的季报，标题都一样大）就是一章一个；几十个一样大的、投资者问答里
    一问一个的，哪个都不是章，都算第 2 级。
    """
    heads = [part for part in parts if part.kind == "h"]
    used = sorted({part.level for part in heads})
    alike = len(used) == 1 and (len(heads) > 24 or any(part.text.endswith(("？", "?", "。")) for part in heads))
    return {index: min(used.index(part.level) + 1 + alike, _DEEPEST)
            for index, part in enumerate(parts) if part.kind == "h"}


def anchor(index: int) -> str:
    return f"s{index}"


def contents(parts: Sequence[Part]) -> list[Heading]:
    """目录。跨页重印的「（续）」不再列一遍。"""
    english = is_english(list(parts))
    found: list[Heading] = []
    path: dict[int, str] = {}
    for index, depth in outline(parts).items():
        text = parts[index].text
        plain = title_only(text)
        if plain != text and path.get(depth) == plain:
            continue
        path = {level: title for level, title in path.items() if level < depth} | {depth: plain}
        found.append(Heading(anchor(index), text, "".join(_title_zh(text)) if english else "", depth))
    return found


# ---- 表格：列名 --------------------------------------------------------------------------------

_LEANS = re.compile(r"^(?:截至|截止|于|於)$|[及和与、╱/－–—-]$")  # 后面还有半句，和下一截连着
_UNIT = re.compile(
    r"[（(]?(?:以|单位[:：]?|所有金额以)?(?:人民币|港币|美元|港元|RMB|US\$|HK\$)?(?:千|百万|万|亿|十亿)?(?:元|美元|港元|股)?计?[)）]?")
_LATIN = re.compile(r"[A-Za-z]")
_HAN = re.compile(r"[一-鿿]")
_ENGLISH_WHEN = re.compile(
    r"\b(?:months?|quarters?|years?|weeks?|ended|ending|as of|"
    r"jan|feb|mar|apr|may|june?|july?|aug|sept?|oct|nov|dec|january|february|march|april|august|september|october|november"
    r"|december)\b", re.I)
_ENGLISH_LEAF = re.compile(r"(?:19|20)\d\d|\$|%|change", re.I)


@dataclass
class _Head:
    """表头里的一格，下面还分几格的带着下一层。"""

    text: str
    span: int = 1
    below: list[_Head] = field(default_factory=list)

    @property
    def depth(self) -> int:
        return 1 + max((head.depth for head in self.below), default=0)


def _pieces(name: str) -> list[str]:
    """列名拆回几层。括号里的空格不拆；「截至」「SSV及」后面还有半句；英文的词连着，在日期、年份前后才拆得开。"""
    if not _HAN.search(name):
        return name.split()
    out: list[str] = []
    for word in name.split():
        if out and (_unclosed(out[-1]) or _LEANS.search(out[-1])
                    or _LATIN.search(out[-1][-1]) and _LATIN.match(word)):
            out[-1] = f"{out[-1]} {word}"
        else:
            out.append(word)
    return out


def _unclosed(text: str) -> bool:
    return text.count("（") + text.count("(") > text.count("）") + text.count(")")


def _shared(names: Sequence[list[str]]) -> int:
    """开头几截是大家都有的，每一个后面至少还剩一截。"""
    most = min(len(name) for name in names) - 1
    count = next((at for at in range(most) if len({name[at] for name in names}) > 1), max(most, 0))
    if count and not any(_HAN.search(word) for word in names[0]):
        # 英文：「Interest income｜Interest expense」不拆；「Three Months Ended Sep 27, 2025」不从日期中间拆开
        while count and re.fullmatch(r"[A-Z][a-z]{2,8}\.?|[A-Z]{3,9}|of|the|to|and|for|on|in|at", names[0][count - 1]) \
                and any(re.match(r"\d{1,2},?$", name[count]) for name in names):
            count -= 1
        said = " ".join(names[0][:count])
        if not (_ENGLISH_WHEN.search(said) or all(_ENGLISH_LEAF.match(name[count]) for name in names)):
            return 0
    return count


def _grown(names: Sequence[list[str]]) -> list[_Head]:
    """挨着的几列开头一样的，合成一格，底下再分。"""
    out: list[_Head] = []
    for first, group in groupby(names, key=lambda name: name[0] if name else ""):
        same = list(group)
        count = _shared(same) if first and len(same) > 1 else 0
        if count:
            out.append(_Head(" ".join(same[0][:count]), len(same), _grown([name[count:] for name in same])))
        else:
            out += [_Head(" ".join(name)) for name in same]
    return out


def _rows_of(heads: Sequence[_Head]) -> list[list[tuple[_Head, int]]]:
    """一层一行：[(哪一格, 往下占几行)]。"""
    depth = max((head.depth for head in heads), default=1)
    rows: list[list[tuple[_Head, int]]] = [[] for _ in range(depth)]

    def put(head: _Head, at: int) -> None:
        rows[at].append((head, 1 if head.below else depth - at))
        for below in head.below:
            put(below, at + 1)

    for head in heads:
        put(head, 0)
    return rows


def _split_corner(first: str) -> tuple[str, list[str]]:
    """表头第一格：「负债和股东权益（单位：人民币千元）」拆成名字和括号里的几句。整格是一句说明的，名字空着。"""
    asides: list[str] = []
    rest = first.strip()
    while rest.endswith("）") and (start := _opened(rest)) >= 0:
        asides.insert(0, rest[start + 1:-1])
        rest = rest[:start].rstrip()
    return ("" if re.fullmatch(r"项\s*目|科\s*目", rest) else rest), asides


@dataclass
class _Columns:
    corner: str  # 表头第一格
    said: list[str]  # 提到表上面写的：期间、单位、说明
    heads: list[_Head]  # 第一列以外的列名


def _columns(columns: Sequence[str]) -> _Columns:
    corner, said = _split_corner(columns[0] if columns else "")
    names = [_pieces(name) for name in columns[1:]]
    values = [at for at, name in enumerate(names) if name and not _NOTE_COLUMN.fullmatch(" ".join(name))]
    amounts = [at for at in values if not _CHANGE.search(" ".join(names[at]))]
    if len(amounts) > 1:
        count = _shared([names[at] for at in amounts])
        if count and any(_HAN.search(word) for word in names[amounts[0]]):
            over = names[amounts[0]][:count]
            said.insert(0, " ".join(over))
            for at in values:
                if names[at][:count] == over and len(names[at]) > count:
                    names[at] = names[at][count:]
        # 单位：几列数都写着同一个的，写一遍；「变动（%）」有自己的。
        ends = {names[at][-1] for at in amounts}
        if len(ends) == 1 and _unit(unit := ends.pop()) and all(len(names[at]) > 1 for at in amounts):
            if not any(unit.strip("（）()") in piece for piece in said):
                said.append(unit.strip("（）()"))
            for at in amounts:
                names[at] = names[at][:-1]
    return _Columns(corner, said, _grown(names))


_CHANGE = re.compile(r"变[动幅化]|增[减长幅]|同比|环比")  # 比出来的那几列，期间和单位是自己的


def _unit(text: str) -> bool:
    return bool(re.search(r"[元股计]|RMB|\$", text)) and _UNIT.fullmatch(text) is not None


# ---- 表格：每一行 ------------------------------------------------------------------------------

_NUMBER = re.compile(
    r"(?:(?:US|HK|NT)?\$|[€£¥]|RMB)?\s?[（(]?[-－–—+▲▼]?\s?(?:US\$|\$)?[\d,.]+[)）]?(?:%|％|倍|个百分点)?[)）]?"
    r"|[-－–—]|不适用|N/?[AM]\.?|NM",
    re.I)
_UNIT_ZH = re.compile(r"〔([^〕]+)〕$")  # 英文表头第一格末尾配的单位：「In millions〔百万美元〕」
_SCREEN = 350  # 手机合上时正文多宽，像素
_SIZES = (13.5, 12.5, 11.8)  # 手机上表里的字号：小一点就放得下整张表的，用小的，省得左右滑
_LABEL = (7.0, 10.5)  # 行名那一列至少几个字宽：放得下整张表的、要左右滑的


# 加粗的几行：合计，和利润表、现金流量表上算出来的几个结果。「其他收益净额」「按总额基准确认收益」是普通的一行。
_SUM = re.compile(
    r"(?:小计|合计|总计|总额)(?:净额)?(?:[（(⁽〔╱/，].*)?$|^总(?!部|经理|裁)|^(?:资产净[额值]|净资产)"
    r"|(?:活动|业务).{0,12}现金(?:流量|流[入出])?净额|^[一二三四五六七八九十]+、"
    r"|^(?:(?:经营|营业|(?:除|扣除)?(?:所得)?税[前后]|年内|年度|期内|本年度?|本期|经调整)*"
    r"(?:利润|[溢盈]利)(?:净额)?|(?:经调整)?净(?:利润?|[溢盈]利)|毛利|本集团)(?:[（(⁽╱/].*)?$")


def _added(zh: str) -> str:
    """英文标题、行名后面的中文：浅色小字，一看就是配上去的。"""
    return f' <small class="filing-zh" lang="zh-CN">{escape(zh)}</small>' if zh else ""


def _size(text: str) -> float:
    """这几个字排出来多宽，按一个汉字算 1。"""
    return sum(0.56 if char.isascii() else 1.0 for char in text)


def _kinds(part: Part, width: int) -> list[str]:
    """每一列放的是什么：num 数，note 附注号，text 字。写字的列怎么留宽见 ``_roomy``。"""
    kinds = []
    for at in range(1, width):
        name = part.columns[at] if at < len(part.columns) else ""
        cells = [row[at] for row in part.rows if at < len(row) and row[at]]
        if _NOTE_COLUMN.fullmatch(name.strip()):
            kinds.append("note")
        elif 2 * sum(1 for cell in cells if _NUMBER.fullmatch(cell)) >= len(cells) and cells:
            kinds.append("num")
        else:
            kinds.append("text")
    return kinds


_WHY = re.compile(r"原因|说明|备注|理由|索引")


def _wordy(part: Part, kinds: Sequence[str]) -> list[int]:
    """写着整句话的那几列。"""
    found = []
    for at, kind in enumerate(kinds, 1):
        sizes = [_size(row[at]) for row in part.rows if at < len(row) and row[at]]
        if kind == "text" and sizes and (sum(sizes) >= 12 * len(sizes) or max(sizes) >= 30):
            found.append(at)
    return found


def _roomy(part: Part, at: int, kind: str, wordy: bool) -> str:
    """写字的列至少留多宽，免得挤成一个字一行：long 十三个字，mid 六个字。一格折两三行就写完的（「21.3%（2025年
    上半年：21.9%）」）用 mid，手机上少一张要左右滑的表。"""
    if kind != "text":
        return kind
    longest = max((_size(row[at]) for row in part.rows if at < len(row)), default=0.0)
    return "long" if wordy and longest >= 24 else "mid" if longest >= 6 else kind


def _alone(row: Sequence[str]) -> str:
    """行名后面只有一格、写着一句长话的，那句话。"""
    filled = [cell for cell in row[1:] if cell]
    return filled[0] if len(filled) == 1 and row[0] and _size(filled[0]) >= 16 else ""


def _fit(part: Part, kinds: Sequence[str]) -> tuple[float, float]:
    """手机上这张表用多大的字、行名那一列至少几个字宽。能整张放下就不用左右滑。"""
    used = _LABEL[0]
    rows = [row for row in part.rows if not _alone(row)]
    for at, kind in enumerate(kinds, 1):
        cells = [row[at] for row in rows if at < len(row)]
        widest = max((_size(cell) if _NUMBER.fullmatch(cell) else min(_size(cell), 9.0) for cell in cells), default=0.0)
        used += (min(widest, 6.0) if kind in {"text", "mid"} else 13.0 if kind == "long" else max(widest, 2.6)) + 0.8
    size = next((size for size in _SIZES if used * size <= _SCREEN), None)
    return (size, _LABEL[0]) if size else (_SIZES[0], _LABEL[1])


def _table(index: int, part: Part, marked: set[tuple[int, int]], english: bool, page: str) -> str:
    width = max([len(part.columns), *(len(row) for row in part.rows)])
    zh = _rows_zh(part) if english else []
    kinds = _kinds(part, width)
    wordy = _wordy(part, kinds)
    # A 股的「变动原因」一列全是整句话，挤在最右边一格要折成十几行，写到这一行的下面。
    said = width - 1 if width > 2 and wordy == [width - 1] and _WHY.search(part.columns[-1]) else 0
    shown = replace(part, columns=part.columns[:said], rows=[row[:said] for row in part.rows]) if said else part
    kinds = [_roomy(shown, at, kind, at in wordy and width > 2)
             for at, kind in enumerate(kinds[:-1] if said else kinds, 1)]
    head, note = _thead(shown, kinds, english)
    lines = table_lines(part)
    group = {number for (number, _line), heads in zip(lines, _headings(part, lines), strict=True) if heads}
    named = totals.named(part.columns, part.rows) if not english else part.rows
    body = []
    names, skip = part.columns, 0
    for number, row in enumerate(part.rows):
        mark = "is-quoted" if (index, number) in marked else ""
        label = row[0] if row else ""
        added = _added(zh[number] if zh else named[number][0].strip("〔〕") if named[number][0] != label else "")
        if skip:
            skip -= 1
        elif (again := _names_again(names, part.rows, number))[1]:
            names, skip = again[0], again[1] - 1
            body.append(_row(shown.rows[number], kinds, added, "again", mark, tag="th"))
            continue
        if width > 1 and not any(row[1:]):
            kind = "head" if number in group else "nil"  # nil：A 股照模板列着、这家没有的那几行
            body.append(f"<tr{_of(kind, mark)}>"
                        f'<td colspan="{len(kinds) + 1}"><span>{escape(label)}{added}</span></td></tr>')
            continue
        kind = "sum" if _SUM.search(zh[number] if zh else label) or added and not label else ""
        cells = shown.rows[number]
        why = row[said] if said and said < len(row) else ""
        if not why and (alone := _alone(cells)):  # 「上述股东关联关系的说明｜（1）…」：一行只有一句长话，也写到下面
            cells, why = cells[:1], alone
        body.append(_row(cells, kinds, added, f"{kind} has-why".strip() if why else kind, mark))
        if why:
            body.append(f'<tr{_of("why", mark)}><td colspan="{len(kinds) + 1}"><div>{escape(why)}</div></td></tr>')
    if said:
        note = [*note, f"每行下面写着{part.columns[said]}"]
    size, label_width = _fit(shown, kinds)
    plain = "" if part.rows and any(_AMOUNT_CELL.fullmatch(row[0]) for row in part.rows if row) else " has-names"
    caption = f'<p class="ft-note">{page}{escape("，".join(note))}</p>' if note or page else ""
    small = f"; --size: {size}px" if size != _SIZES[0] else ""
    return (f'<div class="ft{plain}" style="--label: {label_width}em{small}">{caption}<div class="ft-scroll">'
            f"<table>{head}<tbody>{''.join(body)}</tbody></table></div></div>")


def _of(*names: str) -> str:
    """ class="…"，没有就不写。"""
    said = " ".join(filter(None, names))
    return f' class="{said}"' if said else ""


def _row(row: Sequence[str], kinds: Sequence[str], added: str, kind: str, mark: str, tag: str = "td") -> str:
    cells = [f"<{tag}>{escape(row[0]) if row else ''}{added}</{tag}>"]
    for at, column in enumerate(kinds, 1):
        text = row[at] if at < len(row) else ""
        style = "num" if tag == "td" and column in {"text", "mid"} and _NUMBER.fullmatch(text) else column
        if style == "num" and _size(text) > 9 and not _NUMBER.fullmatch(text):
            style = "num words"  # 数的那一列里夹着一句话，折行
        cells.append(f"<{tag}{_of(style if style != 'text' else '')}>{escape(text)}</{tag}>")
    return f"<tr{_of(kind, mark)}>{''.join(cells)}</tr>"


def _thead(part: Part, kinds: Sequence[str], english: bool) -> tuple[str, list[str]]:
    """表头几行，和提到表上面写的几句。"""
    if not any(part.columns):
        return "", []
    first = part.columns[0]
    unit = _UNIT_ZH.search(first) if english else None
    if unit:
        first = first[:unit.start()]
    found = _columns((first, *part.columns[1:]))
    if any(_AMOUNT_CELL.fullmatch(row[0]) for row in part.rows if row):  # 第一列就是数，它的名字留在列名里
        found.corner, found.said = part.columns[0], []
    rows = _rows_of(found.heads) if found.heads else [[]]
    down = f' rowspan="{len(rows)}"' if len(rows) > 1 else ""
    corner = f"<th{down}>{escape(found.corner)}{_added(unit[1]) if unit else ''}</th>"
    styles = iter(kinds)
    leaves = {id(head): next(styles, "text") for head in _leaves(found.heads)}
    out = []
    for at, cells in enumerate(rows):
        line = "" if at else corner
        for head, deep in cells:
            style = "over" if head.below else leaves[id(head)].replace("text", "")
            span = (f' colspan="{head.span}"' if head.span > 1 else "") + (f' rowspan="{deep}"' if deep > 1 else "")
            line += f"<th{_of(style)}{span}>{_dated(head.text)}</th>"
        out.append(f"<tr>{line}</tr>")
    return f"<thead>{''.join(out)}</thead>", found.said


def _dated(name: str) -> str:
    """列名在哪儿折行：日期只在「2026年」后面折，不折成「2026年9／月30日」；末尾的「（人民币百万元）」整个换到下一行。"""
    said = re.sub(r"(?:19|20)\d\d年|(?<=年)\d{1,2}月(?:\d{1,2}日)?|(?<=\s)(?:人民币|美元|港[元币])[千百万亿]*元?$",
                  r'<span class="nw">\g<0></span>', escape(name))
    return re.sub(r"(?<=\s)（[^（）]+）$", r'<span class="whole">\g<0></span>', said)


def _leaves(heads: Sequence[_Head]) -> list[_Head]:
    """最底下一层的列名，从左到右，一列一个。"""
    return [leaf for head in heads for leaf in (_leaves(head.below) if head.below else [head])]


# ---- 段落 --------------------------------------------------------------------------------------

_POINT = re.compile(r"([•●■◆▪➢►‧·]|[–—－-](?=\s*\D)|[(（]?(?:\d{1,2}|[a-zA-Z]|[ivx]{1,4})[)）])\s*(?=\S)")
_FINE = re.compile(r"[*＊#^†‡§△¹²³⁴⁵⁶⁷⁸⁹⁽]|(?:附?注|备注|说明)\s*\d*\s*[:：]|Note:")


def _paragraph(text: str, quoted: bool, page: str) -> str:
    """一段字。条目缩进，注释用小字。"""
    kind = "fine" if _FINE.match(text) else ""
    inner = escape(text)
    if mark := _POINT.match(text):
        bullet = len(mark[1]) == 1
        kind = "point" + ("" if bullet and mark[1] in "•●■◆▪➢►‧·" else " is-deep" if bullet else " is-numbered")
        inner = f"<span>{escape(mark[1])}</span>{escape(text[mark.end():])}"
    return f"<p{_of(kind, 'is-quoted' if quoted else '')}>{page}{inner}</p>"


# ---- 整篇 --------------------------------------------------------------------------------------


def _page_mark(part: Part) -> str:
    label = f"第 {part.page} 页"
    if part.url.startswith("https://"):
        return (f'<a class="filing-page" href="{escape(part.url)}" target="_blank" rel="noopener noreferrer"'
                f' title="官方原件第 {part.page} 页">{label}</a>')
    return f'<span class="filing-page">{label}</span>'


def to_html(parts: list[Part], marked: set[tuple[int, int]] = frozenset()) -> str:
    """网页正文。marked 是要标出来的块和行。英文财报的标题、行名后面用浅色小字写上中文，方便扫读；官方的字原样。"""
    out: list[str] = []
    english = is_english(parts)
    depths = outline(parts)
    page = ""  # 新的一页从下一块开始，页码写在那一块的右上角
    for index, part in enumerate(parts):
        if part.kind == "page":
            page = _page_mark(part)
            continue
        if part.kind == "h":
            zh = "".join(_title_zh(part.text)) if english else ""
            tag = f"h{depths[index] + 1}"
            out.append(f'<{tag} id="{anchor(index)}">{page}{escape(part.text)}{_added(zh)}</{tag}>')
        elif part.kind == "p":
            out.append(_paragraph(part.text, (index, -1) in marked, page))
        else:
            out.append(_table(index, part, marked, english, page))
        page = ""
    return "\n".join(out)
