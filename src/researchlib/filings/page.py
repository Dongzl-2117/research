"""财报的阅读页：把一块块正文排成在手机上读得下去的网页。

字和数照库里的原样，一个不改，这里只管怎么摆：

- 列名在正文里是几层合成一层写的（「截至6月30日止六个月 2026年 （人民币百万元）」），照原件分回几层；每一列都有的
  期间、单位提到表的上面写一遍，不在每个列名里重复。
- 小标题那几行横着通栏，合计加粗，附注那一列收窄，数靠右对齐不折行。表比屏幕宽才左右滑，行名留在原处；整句话的
  「变动原因」一列写到这一行的下面。
- 页码印在下一块的右上角，不单占一行。
- 条目缩进，注释用小字。
- 标题分几级是转换时定的（``ranks.ranked``），这里照着排大小、列目录。
- 没放进正文的章节（``folded``）折成一行，放在它原来的地方，目录里也列着；点开才取，和正文排得一样。
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from html import escape
from itertools import groupby

from researchlib.filings import totals
from researchlib.filings.article import (
    _AMOUNT_CELL,
    _MARKED,
    _NOTE_COLUMN,
    Part,
    _headings,
    _names_again,
    _opened,
    _rows_zh,
    _title_zh,
    is_english,
    parse,
    table_lines,
)
from researchlib.filings.passages import Chinese
from researchlib.filings.select import title_only

# ---- 标题和目录 --------------------------------------------------------------------------------

_NO_NAMES: Mapping[str, str] = {}
_DEEPEST = 4  # 分到第几级为止，再往下的看着一样大


@dataclass(frozen=True)
class Heading:
    """目录里的一条。"""

    anchor: str
    text: str
    zh: str
    depth: int  # 1 是章
    fold: int = -1  # 折起来的第几处；正文里的是 -1


def _depths(parts: Sequence[Part]) -> Callable[[int], int]:
    """转换时定的级别 → 在这一篇里算第几级。正文里用到的几种从 1 排起。

    只有一种级别的：十来个（网易、哔哩哔哩的季报，标题都一样大）就是一章一个；几十个一样大的、投资者问答里
    一问一个的，哪个都不是章，都算第 2 级。
    """
    heads = [part for part in parts if part.kind == "h"]
    used = sorted({part.level for part in heads})
    alike = len(used) == 1 and (len(heads) > 24 or any(part.text.endswith(("？", "?", "。")) for part in heads))
    return lambda level: min(sum(one < level for one in used) + 1 + alike, _DEEPEST)


def outline(parts: Sequence[Part]) -> dict[int, int]:
    """每个标题在第几级，{第几块: 级}。"""
    depth = _depths(parts)
    return {index: depth(part.level) for index, part in enumerate(parts) if part.kind == "h"}


def anchor(index: int, fold: int = -1) -> str:
    return f"s{index}" if fold < 0 else f"f{fold}-s{index}"


def _heading_zh(text: str, names: Mapping[str, str]) -> str:
    """英文标题的中文：先看网站的词表，词表没有的用整份译的时候配的。"""
    return "".join(_title_zh(text)) or names.get(text, "")


def contents(
    parts: Sequence[Part], folds: Sequence[Mapping] = (), names: Mapping[str, str] = _NO_NAMES,
) -> list[Heading]:
    """目录。跨页重印的「（续）」不再列一遍。折起来的章节（folds，``filing_folds`` 的行）夹在原来的地方：章、节一条一条
    列，再往下的一处一条。"""
    english = is_english(list(parts))
    depths = _depths(parts)
    found: list[Heading] = []
    path: dict[int, str] = {}
    waiting = _by_place(folds)
    full = _in_full(parts, folds)

    def put(number: int) -> None:
        for fold in waiting.pop(number, ()):
            titles = [(at, text, depths(level)) for at, level, text in fold["titles"]]
            if titles and titles[0][2] > 2 and len(titles) > 1:
                at, text, depth = titles[0]
                titles = [(at, f"{text}，等 {len(titles)} 项", depth)]
            more = "（全文）" if fold["ord"] in full else ""
            found.extend(Heading(anchor(at, fold["ord"]), text, (_heading_zh(text, names) if english else "") + more,
                                 depth, fold["ord"]) for at, text, depth in titles)

    number = 0
    for index, part in enumerate(parts):
        if part.kind == "page":
            continue
        put(number)
        number += 1
        if part.kind != "h":
            continue
        text, depth = part.text, depths(part.level)
        plain = title_only(text)
        if plain != text and path.get(depth) == plain:
            continue
        path = {level: title for level, title in path.items() if level < depth} | {depth: plain}
        found.append(Heading(anchor(index), text, _heading_zh(text, names) if english else "", depth))
    put(number)
    return found


def _in_full(parts: Sequence[Part], folds: Sequence[Mapping]) -> set[int]:
    """正文里只摘了几句的一章（美股的风险因素，一条一句），全文折在这几句后面，章名一样：是哪几处。"""
    said = {part.text for part in parts if part.kind == "h"}
    return {fold["ord"] for fold in folds if len(fold["titles"]) == 1 and fold["titles"][0][2] in said}


def _by_place(folds: Sequence[Mapping]) -> dict[int, list[Mapping]]:
    """接在正文第几块后面 → 折起来的几处。"""
    found: dict[int, list[Mapping]] = {}
    for fold in folds:
        found.setdefault(fold["after"], []).append(fold)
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
_LABEL = (7.0, 10.5)  # 行名那一列至少几个字宽：放得下整张表的、要左右滑的。行名都短的（「战略风险」）照最长的那个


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
    """写字的列至少留多宽，免得挤成一个字一行：long 十三个字，mid 六个字，short（「境外法人」）不折行。一格折两三行
    就写完的（「21.3%（2025年上半年：21.9%）」）用 mid，手机上少一张要左右滑的表。"""
    if kind != "text":
        return kind
    longest = max((_size(row[at]) for row in part.rows if at < len(row)), default=0.0)
    return "long" if wordy and longest >= 24 else "mid" if longest >= 6 else "short" if longest >= 2 else kind


_SERIAL = re.compile(r"\d{1,3}")


def _numbered(part: Part, kinds: Sequence[str]) -> bool:
    """头一列只是「序号」：左右滑的时候留在左边的该是后面那一列（股东、客户的名称）。"""
    marks = [row[0] for row in part.rows if row and row[0]]
    return (len(kinds) > 1 and kinds[0] in {"long", "mid", "short"} and any(map(_SERIAL.fullmatch, marks))
            and re.match(r"序\s?号", part.columns[0]) is not None
            and all(_SERIAL.fullmatch(mark) or _SUM.search(mark) for mark in marks))


def _alone(row: Sequence[str]) -> str:
    """行名后面只有一格、写着一句长话的，那句话。"""
    filled = [cell for cell in row[1:] if cell]
    return filled[0] if len(filled) == 1 and row[0] and _size(filled[0]) >= 16 else ""


def _fit(part: Part, kinds: Sequence[str], english: bool) -> tuple[float, float]:
    """手机上这张表用多大的字、行名那一列至少几个字宽。能整张放下就不用左右滑，放不下的字号写 0。"""
    rows = [row for row in part.rows if not _alone(row)]
    named = 1 if "name" in kinds else 0  # 头一列是序号的，行名在它后面那一列
    # 英文的行名底下还配着中文，不照它自己的长短
    name = _LABEL[1] if english else max((_size(row[named]) for row in rows if any(row[1:])), default=_LABEL[1])
    used, wide = (min(max(round(name + 0.3, 1), 4.0), width) for width in _LABEL)
    label = used
    used += 3.0 * named
    for at, kind in enumerate(kinds[named:], named + 1):
        cells = [row[at] for row in rows if at < len(row)]
        widest = max((_size(cell) if _NUMBER.fullmatch(cell) else min(_size(cell), 9.0) for cell in cells), default=0.0)
        used += 0.8 + (13.0 if kind == "long" else max(min(widest, 6.0), 1.8) if kind in {"text", "mid", "short"}
                       else max(widest, 2.6))
    size = next((size for size in _SIZES if used * size <= _SCREEN), None)
    return (size, label) if size else (0, wide)


def _group_names(part: Part, named: set[int]) -> set[int]:
    """一连四行以上都空着，是 A 股照模板列着、这家没有的项目（「存货」「固定资产」「1至2年」），标了号的才算小标题。"""
    kept, run = set(), []
    for number, row in enumerate([*part.rows, ("", "0")]):
        if not any(row[1:]):
            run.append(number)
            continue
        kept |= {at for at in run if at in named and (
            len(run) < 4 or _MARKED.search(part.rows[at][0]) or at == run[-1] and part.rows[at][0][:1].isdigit())}
        run = []
    return kept


def _table(
    index: int, part: Part, marked: set[tuple[int, int]], english: bool, page: str, names_zh: Mapping[str, str],
) -> str:
    width = max([len(part.columns), *(len(row) for row in part.rows)])
    zh = [said or names_zh.get(row[0], "") for said, row in zip(_rows_zh(part), part.rows, strict=True)
          ] if english else []
    kinds = _kinds(part, width)
    wordy = _wordy(part, kinds)
    # A 股的「变动原因」一列全是整句话，挤在最右边一格要折成十几行，写到这一行的下面。
    said = width - 1 if width > 2 and wordy == [width - 1] and _WHY.search(part.columns[-1]) else 0
    shown = replace(part, columns=part.columns[:said], rows=[row[:said] for row in part.rows]) if said else part
    kinds = [_roomy(shown, at, kind, at in wordy and width > 2)
             for at, kind in enumerate(kinds[:-1] if said else kinds, 1)]
    if numbered := _numbered(shown, kinds):
        kinds[0] = "name"
    size, label_width = _fit(shown, kinds, english)
    head, note = _thead(shown, kinds, english, roomy=size == 0)
    lines = table_lines(part)
    group = _group_names(part, {number for (number, _line), heads in zip(lines, _headings(part, lines), strict=True)
                                if heads})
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
        if numbered and label and not _SERIAL.fullmatch(label) and not any(cells[1:2]):
            cells = ["", label, *cells[2:]]  # 「合计」写在序号那一列的，挪到名称那一列
        body.append(_row(cells, kinds, added, f"{kind} has-why".strip() if why else kind, mark))
        if why:
            body.append(f'<tr{_of("why", mark)}><td colspan="{len(kinds) + 1}"><div>{escape(why)}</div></td></tr>')
    if said:
        note = [*note, f"每行下面写着{part.columns[said]}"]
    plain = " is-numbered has-names" if numbered else "" if part.rows and any(
        _AMOUNT_CELL.fullmatch(row[0]) for row in part.rows if row) else " has-names"
    caption = f'<p class="ft-note">{page}{escape("，".join(note))}</p>' if note or page else ""
    small = f"; --size: {size}px" if size and size != _SIZES[0] else ""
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
        style = "num" if tag == "td" and column in {"text", "mid", "short"} and _NUMBER.fullmatch(text) else column
        if style == "num" and _size(text) > 9 and not _NUMBER.fullmatch(text):
            style = "num words"  # 数的那一列里夹着一句话，折行
        cells.append(f"<{tag}{_of(style if style != 'text' else '')}>{escape(text)}</{tag}>")
    return f"<tr{_of(kind, mark)}>{''.join(cells)}</tr>"


def _name_room(name: str) -> str:
    """底下空着、只写着「否」的列，名字有十几个字（「宣告发放现金股利或利润」）：留出宽来，三四行写完，别一行一个字。"""
    room = min(_size(name) / 3, 5.0) + 0.9
    return f' style="min-width: {room:.1f}em"' if room > 2.9 else ""


def _thead(part: Part, kinds: Sequence[str], english: bool, *, roomy: bool) -> tuple[str, list[str]]:
    """表头几行，和提到表上面写的几句。``roomy`` 是反正要左右滑的表，列名长的列放宽一点。"""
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
            room = _name_room(head.text) if roomy and not english and style in {"", "num"} else ""
            line += f"<th{_of(style)}{span}{room}>{_dated(head.text)}</th>"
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


def _paragraph(text: str, quoted: bool, page: str, chinese: str = "") -> str:
    """一段字。条目缩进，注释用小字。英文财报配了中文的，中文在上，官方的英文小一号跟在下面。"""
    if chinese:
        return (_paragraph(chinese, quoted, page).replace("<p", '<p lang="zh-CN"', 1)
                + f'<p class="filing-en{" is-quoted" * quoted}">{escape(text)}</p>')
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


def to_html(
    parts: list[Part], marked: set[tuple[int, int]] = frozenset(), folds: Sequence[Mapping] = (), base: str = "",
    chinese: Chinese = Chinese(),  # noqa: B008 空的，不会改
) -> str:
    """网页正文。marked 是要标出来的块和行。英文财报的标题、行名后面用浅色小字写上中文，方便扫读；官方的字原样；
    chinese 是整份译的时候配好的中文（``passages.shown``），正文有中文的摆在英文上面。
    folds 是折起来的章节，``base`` 后面接第几处就是它的地址。"""
    english = is_english(parts)
    waiting, full = _by_place(folds), _in_full(parts, folds)
    out: list[str] = []
    for number, piece in enumerate(_blocks_html(parts, marked, english, _depths(parts), chinese=chinese)):
        out += [_folded(fold, base, english, full) for fold in waiting.pop(number, ())]
        out.append(piece)
    out += [_folded(fold, base, english, full) for left in waiting.values() for fold in left]
    return "\n".join(out)


def _blocks_html(
    parts: list[Part], marked: set[tuple[int, int]], english: bool, depths: Callable[[int], int], fold: int = -1,
    chinese: Chinese = Chinese(),  # noqa: B008
) -> list[str]:
    """一块一段网页，页码写在每一页头一块的右上角。"""
    out: list[str] = []
    page = ""
    for index, part in enumerate(parts):
        if part.kind == "page":
            page = _page_mark(part)
            continue
        if part.kind == "h":
            zh = _heading_zh(part.text, chinese.names) if english else ""
            tag = f"h{depths(part.level) + 1}"
            out.append(f'<{tag} id="{anchor(index, fold)}">{page}{escape(part.text)}{_added(zh)}</{tag}>')
        elif part.kind == "p":
            out.append(_paragraph(part.text, (index, -1) in marked, page, chinese.texts.get(index, "")))
        else:
            out.append(_table(index, part, marked, english, page, chinese.names))
        page = ""
    return out


def fold_html(parts: Sequence[Part], fold: int, inside: list[Part]) -> str:
    """折起来的第 fold 处点开以后的内容，标题的大小接着整篇（parts）排。只有一个标题打头的，折着的那一行写的就是它。"""
    blocks = _blocks_html(inside, frozenset(), is_english(list(parts)), _depths(parts), fold)
    levels = [part.level for part in inside if part.kind == "h"]
    if blocks and blocks[0].startswith("<h") and levels.count(min(levels)) == 1:
        blocks[0] = blocks[0].replace(" ", ' class="is-named" ', 1)
    return "\n".join(blocks)


def fold_name(fold: Mapping) -> str:
    """折起来的一行写什么：头一节的名字，几节的写上一共几节；没有标题的写头一句。"""
    titles = [text for _at, _level, text in fold["titles"]]
    if titles:
        return titles[0] if len(titles) == 1 else f"{titles[0]}，等 {len(titles)} 节"
    first = next((part for part in parse(fold["opening"]) if part.kind != "page"), None)
    if first is None or first.kind != "p":
        return "一张表"
    return first.text if len(first.text) <= 24 else f"{first.text[:22].rstrip('，、；：（“')}……"


def pages_of(fold: Mapping) -> str:
    first, last = fold["first_page"], fold["last_page"]
    return f"第 {first} 页" if first == last else f"第 {first}–{last} 页"


def _folded(fold: Mapping, base: str, english: bool, full: set[int]) -> str:
    name = fold_name(fold)
    zh = "".join(_title_zh(fold["titles"][0][2])) if english and fold["titles"] else ""
    href = f"{base}{fold['ord']}"
    return (f'<details class="fold" id="f{fold["ord"]}" data-from="{escape(href)}"><summary><span>{escape(name)}'
            f'{_added(zh)}</span> <small>{"全文，" if fold["ord"] in full else ""}{pages_of(fold)}</small></summary>'
            f'<p><a href="{escape(href)}">在新的一页打开</a></p></details>')
