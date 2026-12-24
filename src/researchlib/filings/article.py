"""财报文章的正文：读回一块块，切成检索用的段落，写成网页。

正文是 ``select.article_md`` 写的，只有四种块：标题、页码、段落、表格。别的来源用的清洗、改错字、排版规则
在这里都不用，官方文件一个字也不改。

切段和网页读的是同一份块，每一段记着自己盖住哪几块、表格的哪几行：从问库、检索点进来，直接标出那几行，
不用拿段落的字去页面上找（表格的数字在网页上分在一格一格里，按字面找不着）。

表格在段落里一行写成一句「存货：2025年 5,472,839；2024年 1,524,521」，不写成竖线隔开的一串：
检索卡片只摘几十个字，问库引用的也是单独一段，看得到这个数是哪一年的、哪个分部的，才不会认错。
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, replace
from html import escape
from itertools import pairwise

from researchlib.chunks import MAX_CHARS, MAX_CHUNKS, TARGET_CHARS, _split_long
from researchlib.filings import totals
from researchlib.filings.glossary import (
    annotated,
    chapter_zh,
    column_zh,
    declared,
    half_below,
    label_zh,
    rate_zh,
    scaled,
)
from researchlib.filings.select import BIG_TITLE, RANK, STATEMENT, leads, style_of, title_only

_PAGE = re.compile(r"\[〔第 (\d+) 页〕\]\((\S*)\)|〔第 (\d+) 页〕")
_HEADING = re.compile(r"(#{2,6}) (.+)")
# 「附注 16」这一列是翻到后面哪一条附注，切进段落里是噪音；网页上照样有。
_NOTE_COLUMN = re.compile(r"附注[一二三四五六七八九十]{0,3}(?:编号|号)?|注释|Notes?")
_NOTE_WORD = re.compile(r"(?:^|\s)附注(?=\s|$)")  # 附注那一列是空的，这两个字并进了旁边的列名：「2025年 附注」
# 「（未经审核）」「（经审核）」每个数后面跟一遍太啰嗦，段落里不写；网页的表头照旧有。
_AUDITED = re.compile(r"\s*[（(]?(?:未经|经)审[核计][)）]?")
_PLAIN_NAME = re.compile(r"项\s*目|科\s*目|名称|类别")
# 带千分位、小数点、百分号的数。光是「1」「2025」的多半是序号、年份
_AMOUNT_CELL = re.compile(r"[（(]?[-－–—+]?(?:\d{1,3}(?:,\d{3})++(?:\.\d++)?|\d++\.\d++|\d++(?=[%％]))[)）]?[%％]?")
_TOTAL = re.compile(r"小计|合计|总计|总额|净额$|^总|^本集团$")
# 段末这么写的多半是后面那张表的说明，和表放在一起。
_INTRODUCES = re.compile(r"[：:]$|如下(?:表)?(?:所示)?[。.]?$|(?:下|附)表(?:列|载|概述|显示).{0,40}$")
# 表前面单独一行写着的那一年：「截至2024年12月31日止年度（经重列）」「(b) 2024年度及2024年12月31日分部信息列示如下：」
_WHEN = (
    r"(?:截至|于|於)?(?:19|20)\d\d年"
    r"(?:度|\d{1,2}月\d{1,2}日|\d{1,2}[-－–—至]\d{1,2}月|第?[一二三四1-4]季度|半年度|上半年)?"
    r"(?:止(?:[^，。：:；;]{0,6}?(?:个月|季度|年度)(?:期间)?))?")
_PERIOD = re.compile(
    rf"(?:[(（][0-9a-z一二三四五六七八九十]{{1,3}}[)）]\s*)?"
    rf"({_WHEN}(?:[及和]{_WHEN})?(?:\s*[（(][^（()）]{{2,6}}[)）])?)")
_DATED = re.compile(r"(?:19|20)\d\d|本[期年]|上[期年]|期[末初]|年[末初]|去年|同期")
_SHORT_TAIL = 80
_HEADING_CHARS = 200


@dataclass(frozen=True)
class Part:
    kind: str  # h 标题，page 页码，p 段落，t 表格
    text: str = ""  # 标题和段落的字；表格是表头第一格里的说明（单位、期间）
    level: int = 0
    page: int = 0
    url: str = ""
    columns: tuple[str, ...] = ()
    rows: tuple[tuple[str, ...], ...] = ()


@dataclass(frozen=True)
class Chunk:
    heading: str
    text: str
    # 盖住哪几块：(第几块, 表格第几行)，不是表格的行号是 -1。
    spots: tuple[tuple[int, int], ...]


def _cells(line: str) -> tuple[str, ...]:
    return tuple(cell.strip() for cell in line.strip()[1:-1].split("|"))


def _caption(first: str) -> str:
    """表头第一格是「项目（截至6月30日止六个月，人民币千元）」：取括号里的。没有括号就是它自己。

    整格都是括号的，几个都要：「（人民币百万元）（未经审核，截至以下日期止三个月）」。
    """
    asides: list[str] = []
    rest = first
    while rest.endswith("）") and (start := _opened(rest)) >= 0:
        asides.insert(0, rest[start + 1:-1])
        rest = rest[:start].rstrip()
    if asides:
        return asides[-1] if rest else "，".join(asides)
    return "" if _PLAIN_NAME.fullmatch(first) else first


def _opened(text: str) -> int:
    """最后那个后括号是从哪里括起的，没有是 -1。"""
    depth = 0
    for index in range(len(text) - 1, -1, -1):
        depth += (text[index] == "）") - (text[index] == "（")
        if depth == 0:
            return index
    return -1


def parse(body_md: str) -> list[Part]:
    parts: list[Part] = []
    page = 0
    for block in re.split(r"\n{2,}", (body_md or "").strip()):
        block = block.strip()
        if not block:
            continue
        if match := _PAGE.fullmatch(block):
            page = int(match[1] or match[3])
            parts.append(Part("page", page=page, url=match[2] or ""))
        elif match := _HEADING.fullmatch(block):
            parts.append(Part("h", match[2].strip(), level=len(match[1]), page=page))
        elif block.startswith("| ") and block.count("\n") >= 2:
            lines = block.split("\n")
            head = _cells(lines[0])
            rows = tuple(_cells(line) for line in lines[2:])
            caption = "" if any(_AMOUNT_CELL.fullmatch(row[0]) for row in rows) else _caption(head[0])
            parts.append(Part("t", caption, page=page, columns=head, rows=rows))
        else:
            parts.append(Part("p", block, page=page))
    return parts


# 列名里的数只有哪一年、几月；还写着别的数的、只有一道横杠的，是格子里的内容：「$—」「—*」「7.0 years」「87 %」。
_PERIODS = re.compile(r"(?:19|20)\d\d年?|\d{1,2}(?:[-–至]\d{1,2})?[月日]")
_VALUE = re.compile(r"\d|^[$¥€£\s]*[-—–－]+[\s*]*$")
# 第一格空着、别的格都是字的一行：写的是期间、比什么、数的是什么，才算列名；「人民币 | 固定利率」不算。
_NAMING = re.compile(
    r"报告期|[上本][年期]|同期|期[末初]|年[末初]|(?:19|20)\d\d年|增减|变动|变化|数量|金额|比例|占比|余额|种类|[调重][整述列]")


def _could_name(row: tuple[str, ...]) -> bool:
    """除了第一格有字，又没有一格是数、是横杠。"""
    return any(row[1:]) and not any(
        _NUMBER.fullmatch(cell) or _VALUE.search(_PERIODS.sub("", cell)) for cell in row[1:] if cell)


def _names_again(names: tuple[str, ...], rows: tuple[tuple[str, ...], ...], at: int) -> tuple[tuple[str, ...], int]:
    """表格中间又写了一遍的列名，占了几行：「分产品 | 营业收入 | 营业成本」，或者换成「2025年末 | 2024年末」。

    三季报的主要指标，上半张是「本报告期 | 比上年同期增减 | 年初至报告期末 | 比上年同期增减」，总资产那半张只有
    「本报告期末 | 上年度末 | 比上年度末增减」。少了一列，靠下面的数认：哪几列有名字，数就在哪几列。
    两层的（「上年度末」底下分「调整前 | 调整后」）合成一层。
    """
    row = rows[at]
    if not names or not row:
        return (), 0
    # 「股东名称（全称）」下半张写成「股东名称」
    same = bool(row[0]) and re.search(rf"(?:^|\s){re.escape(row[0])}(?:[（〔]|$)", names[0]) is not None
    if len(row) == 2:  # 「债券代码 | 244675.SH」，一只写完又是「债券代码 | 244851.SH」
        return (row, 1) if same and row[1] and not _AMOUNT_CELL.fullmatch(row[1]) else ((), 0)
    if not _could_name(row):
        return (), 0
    values = [cell for cell in row[1:] if cell]
    if len(values) >= 2 and all(cell == name for cell, name in zip(row[1:], names[1:], strict=False) if cell):
        return row, 1
    depth = 1
    for line in rows[at + 1:at + 3]:
        if line[0] not in ("", row[0]) or not _could_name(line):
            break
        depth += 1
    below = next((line for line in rows[at + depth:at + depth + 3] if any(line[1:])), ())
    filled = [index for index, cell in enumerate(below) if index and cell]
    if sum(1 for index in filled if _NUMBER.fullmatch(below[index])) < 2:
        return (), 0
    new = _one_level(rows[at:at + depth])
    if depth == 1 and len(values) == sum(1 for name in names[1:] if name) and all(len(cell) <= 24 for cell in values):
        return row, 1
    told = [new[index] for index in filled if new[index]]
    naming = sum(1 for name in told if _NAMING.search(name))
    if len(told) < len(filled) or not same and (row[0] or 2 * naming < len(told)):
        return (), 0
    return new, depth


def _one_level(rows: tuple[tuple[str, ...], ...]) -> tuple[str, ...]:
    """几层列名合成一层：上一层的「上年度末」盖住几列，只写在头一列。"""
    levels = [list(row) for row in rows]
    for upper, lower in pairwise(levels):
        over = ""
        for index in range(1, len(upper)):
            over = upper[index] or over
            if lower[index]:
                upper[index] = over
    return tuple(" ".join(dict.fromkeys(cell for cell in column if cell)) for column in zip(*levels, strict=True))


def table_lines(part: Part) -> list[tuple[int, str]]:
    """表格一行写成一句：[(第几行, 「存货：2025年 5,472,839；2024年 1,524,521」)]。

    没有数的行（「流动资产」）只写行名。
    """
    names = part.columns
    lines: list[tuple[int, str]] = []
    skip = 0
    for number, row in enumerate(part.rows):
        if skip:
            skip -= 1
            continue
        again, depth = _names_again(names, part.rows, number)
        if depth:
            names, skip = again, depth - 1
            continue
        label = row[0].rstrip("：:").strip() if row else ""
        values = []
        if names and names[0] and _AMOUNT_CELL.fullmatch(label):
            # 没有项目名、第一列就是数的表：「成品酒 | 半成品酒」「报告期投资额（元） | 上年同期投资额（元）」
            label, values = "", [f"{names[0]} {label}"]
        for index, value in enumerate(row[1:], 1):
            name = _AUDITED.sub("", names[index]).strip() if index < len(names) else ""
            if value and not _NOTE_COLUMN.fullmatch(name):
                name = _NOTE_WORD.sub("", name).strip()
                values.append(f"{name} {value}" if name else value)
        line = (f"{label}：" if label else "") + "；".join(values)
        if line:
            lines.append((number, line))
    return lines


def plain_text(parts: list[Part]) -> str:
    """整篇的纯文字：提及、列表摘录、接口用。表格一行一句，页码不写。"""
    lines: list[str] = []
    for part in parts:
        if part.kind in {"h", "p"}:
            lines.append(part.text)
        elif part.kind == "t":
            if part.text:
                lines.append(f"（{part.text}）")
            lines += [line for _number, line in table_lines(part)]
    return "\n".join(lines)


_AMOUNT = re.compile(r"\d[\d,，.]*\s*(?:%|％|亿|万|百万|千)")
_SAYS = re.compile(r"[为增减升降跌达]|实现|录得|持平|扭亏|亏损")
_TOPLINE = re.compile(
    r"营业(?:总)?收入|营运收入|总收[入益]|收入总额|净收入|收入同比|实现(?:全年)?收入|收入.{0,8}人民币|净利润|溢利")
_EARNED = re.compile(r"收入|收益|营收|净利|溢利|盈利|亏损")
_NOT_OURS = re.compile(r"全球|全国|行业|市场规模|国际旅游")
_LEAD_MARK = re.compile(
    r"^(?:[•●■◆▪➢‧·–—-]|[(（][0-9一二三四五六七八九十]{1,3}[)）]"
    r"|\d{1,2}[、.．]|[一二三四五六七八九十]{1,3}、|注[:：])\s*")
_REVENUE_ROW = re.compile(r"(?:营业(?:总)?收入|收入|总收入)(?:（[^）]*）)?：")


def lead(parts: list[Part], limit: int = 180) -> str:
    """列表里那一句摘录：正文里第一句说自己收入、利润多少、变了多少的话。

    开头几段是交易所的免责声明、公司名、股份代号，取正文开头一句的老办法拿到的都是这些。A 股季报常常只有表格，
    就用「营业收入」那一行。都没有就返回空串，列表里只留标题。
    """
    def clip(text: str) -> str:
        return text if len(text) <= limit else text[: limit - 1] + "…"

    sentences = [
        _LEAD_MARK.sub("", sentence.strip())
        for part in parts if part.kind == "p" for sentence in re.split(r"(?<=[。；;])", part.text)
    ]
    for about, other in ((_TOPLINE, _NOT_OURS), (_EARNED, _NOT_OURS)):
        for sentence in sentences:
            if (len(sentence) >= 16 and sentence[-1] in "。；;" and about.search(sentence[:50])
                    and not other.search(sentence[:30]) and _AMOUNT.search(sentence) and _SAYS.search(sentence)):
                return clip(sentence[:-1] + "。")
    for part in parts:
        for _number, line in table_lines(part) if part.kind == "t" else ():
            if _REVENUE_ROW.match(line) and line.count("；"):
                return clip(f"{line}（{part.text}）" if part.text else line)
    return ""


# 英文一个意思要用两三倍的字符写，一段放得长一些。
_ENGLISH_SIZE = (1000, 1600)
_SENTENCE = re.compile(r"(?<=[.!?;])\s+(?=[A-Z(“\"•])")


def is_english(parts: list[Part]) -> bool:
    """美股财报：标题和段落几乎全是英文。台积电的年报里写着自己的中文名。"""
    said = " ".join(part.text for part in parts if part.kind in {"h", "p"})
    return len(re.findall(r"[a-z]", said)) > 20 * len(re.findall(r"[一-鿿]", said))


_ITEM = re.compile(r"^(?:PART\s+[IV]+\W+)?ITEMS?\s*\d+[A-C]?\W+", re.I)
_NOTE_NUMBER = re.compile(r"^(?:NOTE\s*)?\(?\d{1,2}\)?\W+", re.I)


def _title_zh(title: str) -> tuple[str, str]:
    """英文标题的中文：(是几大章之一的, 是小标题的)，认不出都是空的。"""
    title = _ITEM.sub("", title)
    if chapter := chapter_zh(title):
        return chapter, ""
    zh = label_zh(_NOTE_NUMBER.sub("", title))
    # 业务介绍里的「Research and Development」讲的是研发这件事，利润表里的才是费用。
    return "", zh if re.search(r"expense|cost", title, re.I) else zh.removesuffix("费用")


def _rows_zh(part: Part) -> list[str]:
    """表里每一行行名的中文，认不出是空的。"""
    found, group, half = [], "", None
    for row in part.rows:
        titled = not any(row[1:])
        if titled:
            group = row[0]
        cells = zip(part.columns[1:], row[1:], strict=False)
        found.append(rate_zh(label_zh(row[0], group, half), f"{part.text} {group}", cells))
        half = half_below(row[0], half, titled=titled)
    return found


_CHAPTER_LEVEL = 2  # 「## Item 2」：正文里最大的一级标题


def _bilingual(parts: list[Part]) -> list[Part]:
    """英文财报切段用的那一份：几大章写成中文，小标题、行名后面配上中文，列名里的日期换成中文。"""
    out = []
    for part in parts:
        if part.kind == "h":
            chapter, zh = _title_zh(part.text)
            title = _ITEM.sub("", part.text)
            part = replace(part, text=chapter or (f"{title}〔{zh}〕" if zh else title))
        elif part.kind == "t":
            rows = tuple((f"{row[0].rstrip(':')}〔{zh}〕", *row[1:]) if zh else row
                         for row, zh in zip(part.rows, _rows_zh(part), strict=True))
            part = replace(part, columns=tuple(column_zh(name, part.text) for name in part.columns), rows=rows)
        out.append(part)
    return out


def _in_units(parts: list[Part]) -> list[Part]:
    """一章的标题上、标题底下写着「(amounts in millions, except …)」的，这一章正文里只写了数的金额都配上「百万美元」。

    底下先是一张表的，那一行说的是表，不管正文。附注的总标题和各条附注一样大，管到下一大章为止。
    """
    out: list[Part] = []
    scale, until = "", 0
    for index, part in enumerate(parts):
        if part.kind == "h":
            if part.level <= until:
                scale = ""
            if part.level <= _CHAPTER_LEVEL and (told := declared(part.text)):
                scale, until = told, part.level
        elif part.kind == "p" and part.text.startswith("(") and (told := declared(part.text)):
            near = [other for other in parts[index + 1:index + 6] if other.kind != "page"]
            following = next((other.kind for other in near if other.kind != "p" or len(other.text) > 60), "")
            over = next((other for other in reversed(out) if other.kind != "page"), None)
            if following != "t" and over is not None and over.kind == "h":
                scale, until = told, min(over.level, _CHAPTER_LEVEL)
        elif part.kind == "p" and scale:
            part = replace(part, text=scaled(part.text, scale))
        out.append(part)
    return out


def _sentences(text: str, most: int) -> list[str]:
    """英文长段落在句号后面切开。"""
    pieces = [""]
    for sentence in _SENTENCE.split(text) if len(text) > most else [text]:
        if pieces[-1] and len(pieces[-1]) + len(sentence) > most:
            pieces.append("")
        pieces[-1] = f"{pieces[-1]} {sentence}".strip()
    return [cut for piece in pieces for cut in _split_long(piece)] if len(pieces[0]) > 2 * most else pieces


class _Packer:
    """在一节里把字装成几百字一段。每段开头写着在原件第几页。"""

    def __init__(self, target: int = TARGET_CHARS, most: int = MAX_CHARS) -> None:
        self.target, self.most = target, most
        self.found: list[Chunk] = []
        self.heading = ""
        self.page = 0
        self._section_start = 0
        self._reset()

    def _reset(self) -> None:
        self.lines: list[str] = []
        self.spots: list[tuple[int, int]] = []
        self.size = 0
        self._shown = 0
        self._own: list[tuple[str, bool]] = []  # (这一行, 是不是接上表的表名)

    def section(self, heading: str) -> None:
        self.flush()
        self.heading = heading
        self._section_start = len(self.found)

    def fits(self, text: str) -> bool:
        return not self.lines or self.size + len(text) <= self.most

    def fits_with(self, texts: list[str]) -> bool:
        """这几行放不放得进同一段：加到最后一行以前就装满了的，放不进。"""
        before = self.size + sum(map(len, texts[:-1]))
        return not self.lines or before < self.target and before + len(texts[-1]) <= self.most

    def add(self, text: str, spot: tuple[int, int] | None, *, repeated: bool = False) -> None:
        if self.page != self._shown and self.page:
            self.lines.append(f"〔第 {self.page} 页〕")
            self._own.append((self.lines[-1], False))
            self._shown = self.page
        self.lines.append(text)
        self._own.append((text, repeated))
        self.size += len(text)
        if spot is not None and spot not in self.spots:
            self.spots.append(spot)

    def full(self) -> bool:
        return self.size >= self.target

    def flush(self) -> None:
        if not self.lines or not self.spots:
            self._reset()
            return
        text = "\n".join(self.lines)
        body = sum(len(line) for line, repeated in self._own if not repeated and not line.startswith("〔第 "))
        if body < _SHORT_TAIL and len(self.found) > self._section_start:
            # 一节的最后只剩一两行：并回上一段，表名不用再写一遍。
            last = self.found.pop()
            tail = [line for line, repeated in self._own if not repeated]
            if tail and tail[0].startswith("〔第 ") and tail[0] == _last_page_line(last.text):
                tail = tail[1:]
            self.found.append(Chunk(last.heading, "\n".join([last.text, *tail]), (*last.spots, *self.spots)))
        else:
            self.found.append(Chunk(self.heading, text, tuple(self.spots)))
        self._reset()


def _last_page_line(text: str) -> str:
    return next((line for line in reversed(text.split("\n")) if line.startswith("〔第 ")), "")


def _table_name(caption: str, group: str, *, again: bool) -> str:
    said = "，".join(piece for piece in (caption, f"“{group}”之下" if again and group else "") if piece)
    if again:
        return f"（接上表：{said}）" if said else "（接上表）"
    if re.fullmatch(r"〔[^〔〕]+〕", said):  # 英文财报的表头第一格是空的，只有配上的单位
        return f"〔单位：{said[1:-1]}〕"
    return f"（{said}）" if said else ""


def _period_above(parts: list[Part], index: int) -> str:
    """分部表的列名是「智能家居业务｜楼宇科技｜合计」，讲的是哪一年只写在表前面那一行。"""
    if _DATED.search(" ".join((parts[index].text, *parts[index].columns))):
        return ""
    above = next((parts[at] for at in range(index - 1, -1, -1) if parts[at].kind != "page"), None)
    match = _PERIOD.match(above.text) if above is not None and above.kind == "p" else None
    if match is None or match.end() < len(above.text) and not _INTRODUCES.search(above.text):
        return ""
    return _AUDITED.sub("", match[1]) if len(set(re.findall(r"(?:19|20)\d\d", match[1]))) == 1 else ""


# A 股报表的模板里，一般公司没有的那几行。
_NOT_OURS = re.compile(
    "拆[入出]资金|结算备付金|应收分?保|退保金|中央银行借款|已赚保费|原保险合同|数据资源|^(?:永续债|其中：优先股)$"
    "|终止经营净利润|终止确认收益|受益计划变动额")
_MARKED = re.compile(r"[：:]\s*$|^\s*[（(]?[一二三四五六七八九十]+[）)、]")


def _headings(part: Part, lines: list[tuple[int, str]]) -> list[bool]:
    """哪几行是小标题（「分产品：」）。A 股的报表照模板把「拆出资金」「应收保费」都列上，没有数，写出来和小标题一个样：
    这种表里，原来就带冒号、带「一、」「（一）」的才是。"""
    rows = [(part.rows[number], line) for number, line in lines]
    bare = [row[0] if line.endswith("：") and not any(row[1:]) else "" for row, line in rows]
    marked = [_MARKED.search(name) is not None for name in bare]
    return marked if any(marked) and any(map(_NOT_OURS.search, bare)) else [bool(name) for name in bare]


def _pack_table(packer: _Packer, index: int, part: Part, period: str = "") -> None:
    """一行一句。装满了从下一行另起一段，开头写明接的是哪张表、哪一年的、在哪个小标题下面。"""
    group: list[str] = []
    after_label = False
    named = again = False
    lines = list(table_lines(part))
    heading = _headings(part, lines)
    for at, (number, line) in enumerate(lines):
        row = part.rows[number]
        heads = heading[at]
        if heads and not after_label:
            group = []  # 上一个小标题管到这里
            below = next((n for n in range(at, len(lines)) if not heading[n]), None)
            if below is not None and not packer.fits_with([text for _number, text in lines[at:below + 1]]):
                packer.flush()  # 小标题不留在一段的末尾，和它底下的第一行放在一起
                named = False
        for piece in _split_long(line):
            if not packer.fits(piece):
                packer.flush()
                named = False
            if not named:
                when = "" if any(period in line for line in packer.lines) else period
                said = "，".join(piece for piece in (when, part.text) if piece)
                if name := _table_name(said, " › ".join(group), again=again):
                    packer.add(name, None, repeated=again)
                named = again = True
            packer.add(piece, (index, number))
            if packer.full():
                packer.flush()
                named = False
        if heads:
            group.append(line[:-1])
            after_label = True
        else:
            after_label = False
            if _TOTAL.search(row[0]):
                group = []  # 到了合计，后面的行不归这个小标题管


def _led(parts: list[Part], index: int) -> Part | None:
    """这个标题后面没有字、紧跟着同级的小标题（「现货分部」「业绩分析」）：它管着的那个小标题。"""
    below = next((part for part in parts[index + 1:] if part.kind != "page"), None)
    return below if below is not None and below.kind == "h" and below.level <= parts[index].level else None


@dataclass(frozen=True)
class _Over:
    """段落上面的一级标题。"""

    level: float
    text: str
    leads: bool = False  # 和下一级印得一样大，靠编号、靠紧挨着认出来的
    until: int = 0  # 带编号的，同一串编号的下一条是第几块：到那里为止的标题都在它里面
    within: bool = False  # 没编号的，在带编号的那一条里面


# 单独成一章的标题：「业务回顾」「财务摘要」「合并利润表」。
_CHAPTER = re.compile(
    r"摘要|概[要览]$|回顾|展望|前景|讨论[与及和]分析|(?:主席|董事长)报告|审计报告$|致辞|(?:致|给)(?:全体)?股东"
    r"|财务(?:报表|资料)(?:的?附注)?$|人力资源$")
_FIGURE = re.compile(r"图\s?\d")  # 图的名字，底下的字不归它管


def _alone(item: _Over) -> bool:
    """没有编号、也不是一章的名字：封面上的一行、一张图里的大字，印得再大也管不到后面的章。
    跨页重印的「合并资产负债表（续）」也管不到后面的利润表。"""
    if STATEMENT.search(item.text):
        return title_only(item.text) != item.text
    return not item.leads and style_of(item.text)[0] == "plain" and not _CHAPTER.search(item.text)


class _Counting:
    """带编号的标题接着哪一条往下数。

    小标题常常和上一级印得一样大，甚至更大，光看字号会挂错地方，编号不会：「4. 收入」里分了「销售商品」「提供劳务」
    两个没编号的，后面的「5. 其他收益」接着 4 往下数，和 4 平级，不归「提供劳务」管；5 还没来，这两个就都在 4 里面。
    """

    def __init__(self, parts: list[Part]) -> None:
        heads = [(index, self._place(part.text)) for index, part in enumerate(parts)
                 if part.kind == "h" and not _FIGURE.match(part.text)]
        self._at = {index: at for index, at in heads if at}
        self._over: dict[tuple, list[_Over]] = {}  # {(第几级, 编号的写法): 上一条上面是哪几级}
        self._from: dict[int, tuple] = {}  # 接着前面那一条往下数的
        self.until: dict[int, int] = {}  # 下一条是第几块
        last: dict[tuple, tuple[int, int]] = {}  # {(第几级, 编号的写法): (是第几块, 数到几)}
        ends = []  # 分了小标题的那一条的下一条
        plain = chapter = 0  # 前面最近一个没编号的标题、最近一章，是第几块
        for index, at in heads:
            if not at:
                plain, title = index, parts[index].text
                if _CHAPTER.search(title) or STATEMENT.search(title):
                    chapter = index
                if title.endswith("附注") or BIG_TITLE.fullmatch(title) and parts[index].level == 2:
                    last = {}  # 另起一章：前面「一、公司债券」那一串到头了，「审计报告」后面的「二、」不接它
                continue
            place, number = at
            before, count = last.get(place, (index, number))
            # A 股的附注是挑着留的，「22、在建工程」后面就是「48、管理费用」。缺了几条，就不知道前一条到哪里为止。
            if count < number and (number <= count + 2 or before > chapter):
                self._from[index] = place
                self.until[before] = index if number == count + 1 else 0
                if plain > before:
                    ends.append(index)
            last = {other: seen for other, seen in last.items() if other[0] < place[0]} | {place: (index, number)}
        # 「1）家用空调」「2）暖通设备」都分了小标题，最后一条「3）生活电器」也分：到它上一级的下一条为止。
        for index in ends:
            over = [until for other, until in self.until.items()
                    if other < index < until and self._at[other][0][0] < self._at[index][0][0]]
            if index not in self.until and over:
                self.until[index] = min(over)

    @staticmethod
    def _place(title: str) -> tuple[tuple[float, str], int] | None:
        style, number, _title = style_of(title)
        if style == "n.n":  # 「3.11.5」是「3.11」底下的第 5 条
            *above, last = re.match(r"[\d.]+", title)[0].strip(".").split(".")
            return (RANK[style] + 0.1 * len(above), ".".join(above)), int(last)
        return ((RANK[style], style), number) if style != "plain" else None

    def over(self, index: int, path: list[_Over]) -> list[_Over]:
        """第 index 块这个带编号的标题上面的几级：接着前面那一条往下数的，和那一条一样。"""
        return self._over.get(self._from.get(index), path)

    def note(self, index: int, path: list[_Over]) -> None:
        self._over[self._at[index][0]] = path


def _over_number(path: list[_Over], title: str, level: float) -> list[_Over]:
    """带编号的标题上面还剩哪几级：「14. 应付账款」来了，「13. 应收账款」和它底下的都到头了；
    报表后面的「（五）项目注释」不归报表管；「（五）」和「7、预付款项」印得一样大，照样是它的上一级。
    「（三）资产情况」里的「食品行业经营性信息分析」，后面从 1 数起的几条归它管。"""
    out = []
    first = style_of(title)[1] == 1
    for item in path:
        plain = style_of(item.text)[0] == "plain"
        if not leads(item.text, title) or plain and (
                item.level >= level and not (item.within and first) or STATEMENT.search(item.text)):
            break
        out.append(item if item.level < level else replace(item, level=level - 0.5, leads=True))
    return out


def make_chunks(parts: list[Part], *, chapters: bool = False) -> list[Chunk]:
    """chapters：正文是照章挑出来的（年报、招股书，见 papers），第二级标题一定是章名，每一段都写上它在哪一章。"""
    if not is_english(parts):
        parts = [
            replace(part, rows=totals.named(part.columns, part.rows)) if part.kind == "t" else part for part in parts]
        return _make_chunks(parts, _Packer(), _split_long, chapter=chapters)
    packer = _Packer(*_ENGLISH_SIZE)
    parts = _bilingual(_in_units(parts))
    chunks = _make_chunks(parts, packer, lambda text: _sentences(text, packer.most), chapter=True)
    return [replace(chunk, text=annotated(chunk.text)) for chunk in chunks]


def _make_chunks(
        parts: list[Part], packer: _Packer, cut: Callable[[str], list[str]], *, chapter: bool = False) -> list[Chunk]:
    """chapter：小标题隔着几级，也写上它在哪一大章（英文财报的小标题多，光看「Cayman Islands」不知道在讲什么）。"""
    path: list[_Over] = []
    counting = _Counting([] if chapter else parts)
    times = Counter(part.text for part in parts if part.kind == "h")
    led = None
    for index, part in enumerate(parts):
        if part.kind == "h":
            here = _Over(part.level, part.text, until=counting.until.get(index, 0))
            below = _led(parts, index)
            numbered = style_of(part.text)[0] != "plain"
            again = next((at for at, item in enumerate(path) if title_only(item.text) == title_only(part.text)), None)
            if again is not None:  # 「合并利润表（续）」：和前一页那半张归同一级管
                here = replace(path[again], text=part.text)
                path = path[:again]
            elif below is not None and (numbered or times[below.text] > 1):
                here = replace(here, level=below.level - 0.5, leads=True)  # 排在小标题上面半级
            elif not numbered and part is not led and times[part.text] == 1:
                # 几个分部底下都有的那几节（「业绩分析」）归前面的分部管；只出现一次的标题说不准，不写
                path = [item for item in path if not item.leads or item.until > index or item.level + 0.5 < part.level]
                if _FIGURE.match(part.text):
                    here = replace(here, level=9)
                elif not chapter and (_CHAPTER.search(part.text) or STATEMENT.search(part.text)):
                    path = [item for item in path if not _alone(item)]
            led = below
            if numbered and again is None:
                path = _over_number(counting.over(index, path), part.text, here.level)
                if not chapter:
                    counting.note(index, path)
            elif inside := max((item.level for item in path if item.until > index), default=0):
                here = replace(
                    here, level=max(here.level, inside + 0.1 + here.level / 100), within=not _FIGURE.match(part.text))
            path = [item for item in path if item.level < here.level] + [here]
            names = [item for item in path[:-2] if item.leads][-1:] + path[-2:]  # 分部的名字隔着一级也写上
            if chapter and path[0] not in names and path[0].level == 2:
                names.insert(0, path[0])
            packer.section(" › ".join(item.text for item in names)[:_HEADING_CHARS])
        elif part.kind == "page":
            packer.page = part.page
        elif part.kind == "p":
            following = next((p for p in parts[index + 1:index + 3] if p.kind != "page"), None)
            if (following is not None and following.kind == "t" and packer.size > packer.target // 2
                    and len(part.text) <= 200 and _INTRODUCES.search(part.text)):
                packer.flush()
            for piece in cut(part.text):
                if not packer.fits(piece):
                    packer.flush()
                packer.add(piece, (index, -1))
                if packer.full():
                    packer.flush()
        else:
            _pack_table(packer, index, part, _period_above(parts, index))
        if len(packer.found) >= MAX_CHUNKS:
            break
    packer.flush()
    return packer.found[:MAX_CHUNKS]


def spots_of(parts: list[Part], bodies: list[str]) -> set[tuple[int, int]]:
    """库里这几段的字盖住网页上哪几块、哪几行。切法改过、对不上的段不标。"""
    wanted = set(bodies)
    return {spot for chunk in make_chunks(parts) if chunk.text in wanted for spot in chunk.spots}


# ---- 网页 --------------------------------------------------------------------------------------

_NUMBER = re.compile(
    r"(?:(?:US|HK|NT)?\$|[€£¥]|RMB)?\s?[（(]?[-－–—+]?(?:US\$|\$)?[\d,.]+[)）]?(?:%|％|倍|个百分点)?[)）]?|[-－–—]|不适用|N/?[AM]\.?",
    re.I)


def _added(zh: str) -> str:
    """英文标题、行名后面的中文：浅色小字，一看就是配上去的。"""
    return f' <small class="filing-zh" lang="zh-CN">{escape(zh)}</small>' if zh else ""


_UNIT_ZH = re.compile(r"〔([^〕]+)〕$")  # 表头第一格末尾配的单位：「In millions〔百万美元〕」


def _table_html(index: int, part: Part, marked: set[tuple[int, int]], english: bool) -> str:
    width = max([len(part.columns), *(len(row) for row in part.rows)])
    names = _rows_zh(part) if english else []

    def cell(tag: str, text: str, zh: str = "") -> str:
        number = ' class="num"' if tag == "td" and _NUMBER.fullmatch(text) else ""
        return f"<{tag}{number}>{escape(text)}{_added(zh)}</{tag}>"

    head = ""
    if any(part.columns):
        first, *rest = part.columns
        unit = _UNIT_ZH.search(first) if english else None
        names_of = [(first[:unit.start()], unit[1]) if unit else (first, ""), *((text, "") for text in rest)]
        head = "<thead><tr>" + "".join(cell("th", text, zh) for text, zh in names_of) + "</tr></thead>"
    body = []
    for number, row in enumerate(part.rows):
        quoted = ' class="is-quoted"' if (index, number) in marked else ""
        cells = "".join(
            cell("td", row[i] if i < len(row) else "", names[number] if names and i == 0 else "") for i in range(width))
        body.append(f"<tr{quoted}>{cells}</tr>")
    return f"<table>{head}<tbody>{''.join(body)}</tbody></table>"


def to_html(parts: list[Part], marked: set[tuple[int, int]] = frozenset()) -> str:
    """网页正文。marked 是要标出来的块和行。目录由页面上的 article.js 按标题建。英文财报的标题、行名后面用浅色小字
    写上中文，方便扫读；官方的字原样。"""
    out: list[str] = []
    english = is_english(parts)
    for index, part in enumerate(parts):
        if part.kind == "h":
            zh = "".join(_title_zh(part.text)) if english else ""
            out.append(f"<h{part.level}>{escape(part.text)}{_added(zh)}</h{part.level}>")
        elif part.kind == "page":
            label = f"第 {part.page} 页"
            if part.url.startswith("https://"):
                label = (f'<a href="{escape(part.url)}" target="_blank" rel="noopener noreferrer"'
                         f' title="官方原件第 {part.page} 页">{label}</a>')
            out.append(f'<p class="filing-page">{label}</p>')
        elif part.kind == "p":
            quoted = ' class="is-quoted"' if (index, -1) in marked else ""
            out.append(f"<p{quoted}>{escape(part.text)}</p>")
        else:
            out.append(_table_html(index, part, marked, english))
    return "\n".join(out)
