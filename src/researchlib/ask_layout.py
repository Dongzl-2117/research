"""把一篇回答排成「批注本」：中间一栏是讲解，作者的原话摆在旁边，和正文里那一处并排。

模型写的是 Markdown 加三种标记（ask_quotes.MARK）。这里按 ask_forms 里约定的写法认出各部分：开头一段、对照表、
时期图、几位作者左右对着写的争论点、在原话上逐句批的那几行、末尾三个可以接着问的问题。认不出的照普通段落排，
不报错，也不丢字。

出处的三种样子：
- [12「原话」]：前面那半句画线，原话摆在旁边（宽屏），窄屏点一下在下面展开。
- [12]：前面那半句画虚线，点开是那一段里最相关的一句；公司财报的，是写着这几个数的几格（ask_sources）。
- [算：…]：画虚线，点开是算式。

以前的回答（### 结论、句首的【事实】、整行加粗当小标题、只有 [n]）走同一条路：标签去掉，「结论」当开头一段。
写到一半的回答也走这里，末尾没写完的标记先不显示。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from markupsafe import Markup, escape

from researchlib import ask_figures, ask_numbers, ask_quotes, ask_sources
from researchlib.ask_quotes import MARK, VERDICT

# 画线的那半句至少这么多个字，不够就往前多带半句（「就不赚钱」带上「翻台率上不去」）。
PHRASE_MIN = 6
PHRASE_MAX = 36
_LEANING = ("就", "才", "也", "还", "又", "却", "都", "是", "并", "而", "然后", "所以", "因此", "再", "由此")

# 标记先换成私用区的字，跟着 Markdown 走完排版和清理，再换成 HTML。原文里不会有这几个字，有也先去掉。
_OPEN, _SHUT, _END = "\ue000", "\ue001", "\ue002"
_BLOCK = "\ue003"
_PRIVATE = re.compile("[\ue000-\ue00f]")
_PLACED = re.compile(f"([{_OPEN}{_SHUT}])(\\d+){_END}")
_PLACED_BLOCK = re.compile(f"<p>{_BLOCK}(\\d+){_END}</p>")

_HEADING = re.compile(r"^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$")
# 以前的回答没有「## 」，小标题是整行加粗：「**供应链：运营强，拉不开产品差距**」。
_BOLD_LINE = re.compile(r"^\s{0,3}\*\*([^*]{2,48})\*\*\s*$")
# 开头那一段前面写的「结论：」，加粗的、不加粗的都有。
_CONCLUSION = re.compile(r"^\s*(?:\*\*结论\*\*\s*[：:]|\*\*结论\s*[：:]\s*\*\*|结论\s*[：:])\s*")
_LINE_HEAD = re.compile(r"^\s*(?:(?:[-*+]|\d{1,3}[.)、])\s+|>\s*)*")
_LABEL = re.compile(r"(^|[。！？]|[-*+]\s+)\s*【(?:事实|观点|推断)[^】\n]{0,24}】\s*")
_EDGE = set("，。；：！？,;!?|*`\n")
_TAIL = "，。；：！？、,;:!? "
_RULE = re.compile(r"^\s{0,3}(?:-{3,}|\*{3,}|_{3,})\s*$")
# 中文挨着字母、数字的地方空一格，和站里别处一样。模型有时空、有时不空。
_JOINT = re.compile(r"(?<=[一-鿿])(?=[A-Za-z0-9])|(?<=[A-Za-z0-9%])(?=[一-鿿])")
_TIMES = re.compile(r"(约|近|不到|低于|超过|高于)?\s*(\d+(?:\.\d+)?)\s*倍")
_MONTH = re.compile(r"(?:(\d{4})\s*年\s*)?(\d{1,2})\s*月|(\d{4})\s*年")
# 「2025 年 8 月到 2025 年 12 月」：同一年的，后面那个年份不写。
_SAME_YEAR = re.compile(r"((\d{4})\s*年\s*\d{1,2}\s*月\s*[到至]\s*)\2\s*年\s*")


@dataclass
class Section:
    id: str
    title: str
    html: Markup = Markup("")
    # 看法怎么变的，这段时期在想的事（时期图上的名字），写在日期旁边。
    about: str = ""
    # 几位作者左右对着写的：[{"name", "html"}]。html 是对着写之前的几段，after 是写完以后的几段。
    voices: list[dict] = field(default_factory=list)
    after: Markup = Markup("")
    # 「改过的说法」单独排大字。
    fixed: bool = False


@dataclass
class Layout:
    # 逐句批改：[{"text", "ok", "note"}]
    claim: list[dict] = field(default_factory=list)
    lead: Markup = Markup("")
    # 开头那张对照表或时期图
    figure: Markup = Markup("")
    # 第一个小标题之前、开头一段之后的几段
    intro: Markup = Markup("")
    sections: list[Section] = field(default_factory=list)
    next: list[str] = field(default_factory=list)
    # 旁边摆了几处原话、正文里画了几处线：页面上那句说明按这个写。
    quotes: int = 0
    marks: int = 0

    @property
    def toc(self) -> list[Section]:
        named = [section for section in self.sections if section.title]
        return named if len(named) >= 3 else []

    @property
    def empty(self) -> bool:
        return not (self.claim or self.lead or self.figure or self.intro or self.sections)

    def _parts(self) -> list[dict]:
        """连着的几节放在一栏里；左右对着写的那一节单独占满宽。"""
        parts: list[dict] = []
        for section in self.sections:
            faced = bool(section.voices)
            if faced or not parts or parts[-1]["faced"]:
                parts.append({"faced": faced, "sections": []})
            parts[-1]["sections"].append(vars(section))
        return parts

    def as_dict(self) -> dict:
        """模板用的样子。换成普通的 dict、list，出页面前遮订阅地址那一步（output_safety）才走得进去。"""
        return {
            "claim": self.claim,
            "lead": self.lead,
            "figure": self.figure,
            "intro": self.intro,
            "parts": self._parts(),
            # 小标题是起止日期的，目录里写这段时期在想的事：一串日期看不出哪一节讲什么。
            "toc": [
                {"id": item.id, "title": item.about if item.about and _MONTH.match(item.title) else item.title}
                for item in self.toc
            ],
            "next": self.next,
            "quotes": self.quotes,
            "marks": self.marks,
            "empty": self.empty,
        }


def build(answer: str | None, citations: list[dict] | None, form: dict | None = None) -> Layout:
    """citations 是展示用的出处（有 n、url、author、date、text、title）。form 是现成的问法，自由提问是 None。"""
    page = _Writer(citations or [])
    kind = (form or {}).get("id") or ""
    head, sections = _split(_lines(answer))
    out = Layout()
    if not any(line.strip() for line in head) and sections and sections[0][0] == "结论":
        # 以前的回答：「结论」就是开头一段。
        head = sections.pop(0)[1]
    if kind == "critique":
        out.claim, head = _verdicts(head)
    blocks = _blocks(head)
    if blocks and blocks[0][0] == "text" and _is_lead(blocks[0][1]):
        out.lead = page.text(blocks.pop(0)[1])
    told: list[list[str]] = []
    if blocks and blocks[0][0] == "table" and kind in ("compare", "change"):
        rows = blocks.pop(0)[1]
        first = form["slots"].get("a", "") if kind == "compare" else ""
        periods = _periods(rows) if kind == "change" else []
        # 一段时期正好一节的，图上的名字点了到那一节。
        told = periods if len(periods) == sum(title != ask_quotes.NEXT_HEADING for title, _lines in sections) else []
        out.figure = _turns(periods, linked=bool(told)) if periods else page.table(rows, first=first)
    elif blocks and blocks[0][0] == "table" and (ring := page.ring(blocks[0][1])):
        blocks.pop(0)
        out.figure = ring
    out.intro = page.blocks(blocks)
    for title, lines in sections:
        if title == ask_quotes.NEXT_HEADING:
            out.next = _questions(lines)
            continue
        title = _SAME_YEAR.sub(r"\1", title)
        section = Section(f"s{len(out.sections) + 1}", title, fixed=title == ask_quotes.FIXED_HEADING)
        parts = _voices(lines) if kind == "debate" else None
        if parts:
            before, voices, after = parts
            section.html = page.blocks(_blocks(before))
            section.voices = [{"name": name, "html": page.blocks(_blocks(body), aside=False)} for name, body in voices]
            section.after = page.blocks(_blocks(after), aside=False)
        else:
            section.html = page.blocks(_blocks(lines), aside=not section.fixed)
        out.sections.append(section)
    for section, period in zip(out.sections, told, strict=False):
        section.about = period[1]
    out.quotes = page.beside + len(page.asides)
    out.marks = len(page.notes)
    return out


def opening(answer: str | None, limit: int = 90) -> str:
    """列表里跟在题目下面的那一两句：开头一段，去掉标记，到句号为止。"""
    head, sections = _split(_lines(answer))
    if not any(line.strip() for line in head) and sections:
        head = sections[0][1]
    lines = [line for line in head if not VERDICT.match(line)]
    blocks = [block for kind, block in _blocks(lines) if kind == "text"]
    if not blocks:
        return ""
    text = " ".join(_LABEL.sub(r"\1", line).strip() for line in blocks[0])
    text = " ".join(_plain(_LINE_HEAD.sub("", text)).split())
    if len(text) <= limit:
        return text
    cut = max(text.rfind(mark, 0, limit) for mark in "。！？")
    return text[: cut + 1] if cut >= limit // 3 else text[:limit].rstrip("，、；：") + "……"


# —— 认出各部分 ——


def _lines(answer: str | None) -> list[str]:
    text = ask_quotes.finished_part(_PRIVATE.sub("", answer or "")).replace("\r\n", "\n")
    return ask_quotes.outside(text, lambda part: _JOINT.sub(" ", part)).split("\n")


def _split(lines: list[str]) -> tuple[list[str], list[tuple[str, list[str]]]]:
    """按小标题分节。有「## 」就按它分，没有就按「### 」或整行加粗的（以前的回答）。
    「# 」是模型写的题目，页面上已经有了。"""
    levels = {len(match[1]) for line in lines if (match := _HEADING.match(line))}
    level = next((n for n in (2, 3, 4) if n in levels), 0)
    bold = not level and sum(bool(_BOLD_LINE.match(line)) for line in lines) >= 2
    head: list[str] = []
    sections: list[tuple[str, list[str]]] = []
    for line in lines:
        match = _HEADING.match(line)
        if match and len(match[1]) == 1:
            continue
        if match and len(match[1]) == level:
            sections.append((_plain(match[2]), []))
        elif bold and (match := _BOLD_LINE.match(line)):
            sections.append((_plain(match[1]), []))
        else:
            (sections[-1][1] if sections else head).append(line)
    first = next((at for at, line in enumerate(head) if line.strip()), None)
    if first is not None:
        head[first] = _CONCLUSION.sub("", head[first])
    return head, sections


def _plain(text: str) -> str:
    return re.sub(r"[*`]", "", MARK.sub("", text)).strip()


def _blocks(lines: list[str]) -> list[tuple[str, list[str]]]:
    """空行隔开的一块一块：("table", 几行) 或 ("text", 几行)。表格紧跟在段落后面、没空行的也分开。"""
    out: list[tuple[str, list[str]]] = []
    fence = False
    for line in lines:
        if line.lstrip().startswith(("```", "~~~")):
            fence = not fence
        kind = "table" if not fence and line.lstrip().startswith("|") else "text"
        if not line.strip() and not fence:
            out.append(("", []))
        elif out and out[-1][0] == kind:
            out[-1][1].append(line)
        else:
            out.append((kind, [line]))
    merged: list[tuple[str, list[str]]] = []
    for kind, block in out:
        if not kind:
            continue
        # 列表的几项、一项里的几段之间空了一行的还算一块，交给 Markdown 自己认。
        if kind == "text" and merged and merged[-1][0] == "text" and _listed(block) and _listed(merged[-1][1]):
            merged[-1][1].extend(["", *block])
        else:
            merged.append((kind, block))
    return merged


def _listed(lines: list[str]) -> bool:
    return bool(re.match(r"\s*(?:[-*+]|\d{1,3}[.)])\s+\S|\s{2,}\S", lines[0]))


def _is_lead(lines: list[str]) -> bool:
    text = "".join(lines)
    return not _listed(lines) and not text.lstrip().startswith((">", "```", "~~~", "#")) and len(_plain(text)) <= 320


def _verdicts(lines: list[str]) -> tuple[list[dict], list[str]]:
    claim: list[dict] = []
    rest: list[str] = []
    for line in lines:
        match = VERDICT.match(line)
        if not match or any(kept.strip() for kept in rest):
            rest.append(line)
            continue
        said, _, note = match[2].partition("｜")
        if not note:
            said, _, note = match[2].partition("|")
        claim.append({"text": _plain(said), "ok": match[1] == "站得住", "note": _plain(note)})
    return claim, rest


def _voices(lines: list[str]) -> tuple[list[str], list[tuple[str, list[str]]], list[str]] | None:
    """「### 作者名」起一栏，单独一行「---」收尾。只有一位的不分栏，照普通小标题排。"""
    before: list[str] = []
    voices: list[tuple[str, list[str]]] = []
    after: list[str] = []
    closed = False
    for line in lines:
        match = _HEADING.match(line)
        if closed:
            after.append(line)
        elif match and len(match[1]) >= 3:
            voices.append((_plain(match[2]), []))
        elif voices and _RULE.match(line):
            closed = True
        else:
            (voices[-1][1] if voices else before).append(line)
    return (before, voices, after) if len(voices) >= 2 else None


def _questions(lines: list[str]) -> list[str]:
    found = [_plain(_LINE_HEAD.sub("", line)) for line in lines if line.strip()]
    return [question for question in found if 2 <= len(question) <= 80][:4]


# —— 时期图 ——


def _periods(rows: list[str]) -> list[list[str]]:
    """「| 时间 | 在想的事 | 当时的做法 | 当时的估值 |」，一行一段时期。不到两段的、少了列的画不成图，是空的。"""
    cells = [[_plain(cell) for cell in row] for row in _cells(rows)]
    if len(cells) < 3 or len(cells[0]) < 3:
        return []
    return [row + [""] * (4 - len(row)) for row in cells[1:] if any(row)][:6]


def _turns(periods: list[list[str]], *, linked: bool = False) -> Markup:
    """几段时期画成一段一段：宽窄是时间长短，柱子是当时的市盈率。linked：名字点了到讲那段时期的一节。"""
    months = _spans([row[0] for row in periods])
    floor = 0.5 / len(periods)
    shares = [max(floor, count / sum(months)) for count in months]
    values = [[(about, float(value)) for about, value in _TIMES.findall(row[3]) if float(value)][:3] for row in periods]
    top = max((value for found in values for _about, value in found), default=0)
    # 一多半时期没写估值的，剩下的一两处孤零零地看不出名堂，不写。
    priced = 2 * sum(bool(row[3]) for row in periods) >= len(periods)
    out = []
    for index, (when, thought, did, worth, *_rest) in enumerate(periods):
        bars = Markup("").join(
            Markup('<span class="pe" style="left:{}%;height:{}px"><b>{}{:g} 倍</b></span>').format(
                round(100 * place / len(values[index])), max(5, round(value / top * 124)), about and f"{about} ", value)
            for place, (about, value) in enumerate(values[index])
        )
        now = " now" if index == len(periods) - 1 else ""
        name = Markup('<a href="#s{}">{}</a>').format(index + 1, thought) if linked and thought else thought
        said = Markup("<span>{}</span>").format(worth) if worth and priced and not values[index] else ""
        out.append(Markup('<li class="turn{}">{}<b>{}</b><span>{}</span><span>{}</span>{}</li>').format(
            now, bars, name, _SAME_YEAR.sub(r"\1", when), did, said))
    columns = " ".join(f"{share / sum(shares) * 100:.4g}fr" for share in shares)
    note = Markup("<figcaption>灰柱是当时的市盈率，横向按时间长短画。</figcaption>") if top else ""
    return Markup('<figure class="turns{}"><ol style="grid-template-columns:{}">{}</ol>{}</figure>').format(
        "" if top else " flat", columns, Markup("").join(out), note)


def _spans(labels: list[str]) -> list[int]:
    """每段时期有几个月。只写了起点的，算到下一段的起点；认不出的都按一样长。"""
    ranges: list[tuple[int, int | None] | None] = []
    for label in labels:
        year = None
        found = []
        for match in _MONTH.finditer(label):
            if match[3]:
                year = int(match[3])
                found.append(year * 12)
            elif match[1] or year:
                year = int(match[1]) if match[1] else year
                found.append(year * 12 + min(12, max(1, int(match[2]))) - 1)
        ranges.append((found[0], found[-1] if len(found) > 1 else None) if found else None)
    if any(item is None for item in ranges):
        return [1] * len(labels)
    counts = []
    for index, (start, end) in enumerate(ranges):
        if end is None:
            following = ranges[index + 1][0] if index + 1 < len(ranges) else start + 1
            end = following - 1
        counts.append(max(1, end - start + 1))
    return counts


def _cells(rows: list[str]) -> list[list[str]]:
    out = []
    for row in rows:
        cells = [cell.strip() for cell in row.strip().strip("|").split("|")]
        if cells and all(re.fullmatch(r":?-{2,}:?|-", cell) for cell in cells):
            continue
        out.append(cells)
    return out


def _even(rows: list[str]) -> list[list[str]]:
    """分好格，每行补成一样长。"""
    cells = _cells(rows)
    width = max((len(row) for row in cells), default=0)
    return [row + [""] * (width - len(row)) for row in cells]


def _bare(rows: list[str]) -> list[list[str]]:
    """去掉标记的格子，画图用。"""
    return _even([_plain(row) for row in rows])


# —— 正文和出处 ——


def beside(answer: str | None, citations: list[dict] | None, key: str) -> Markup:
    """写在文章页那一句旁边的短回答：只有几段字，原话跟在那一段下面，只有编号的出处点开才看。

    key 区分同一页上的几条，不然几条里的第一处出处会用同一个编号。
    """
    head, sections = _split(_lines(answer))
    lines = head + [line for title, rest in sections for line in ("", title, "", *rest)]
    return _Writer(citations or [], key).blocks(_blocks(lines), aside=False)


class _Writer:
    """一篇回答里的出处按出现的先后编号，各画各的线。"""

    def __init__(self, citations: list[dict], key: str = "") -> None:
        self.key = key
        self.by_number = {int(item["n"]): item for item in citations if item.get("n") is not None}
        self.notes: list[Markup] = []
        self.asides: list[Markup] = []
        self.shown: set[str] = set()
        self.beside = 0

    def blocks(self, blocks: list[tuple[str, list[str]]], *, aside: bool = True) -> Markup:
        return Markup("").join(
            self.table(lines) if kind == "table" else self.text(lines, aside=aside) for kind, lines in blocks
        )

    def text(self, lines: list[str], *, aside: bool = True) -> Markup:
        """几行 Markdown。aside 为假时原话不放旁边，跟在这一段下面（左右对着写的两栏旁边没有地方）。"""
        marked: list[str] = []
        below: list[int] = []
        for line in lines:
            line, added = self._mark(_LABEL.sub(r"\1", line), aside=aside)
            marked.append(line)
            below += added
        marked += [part for number in below for part in ("", f"{_BLOCK}{number}{_END}")]
        return self._place(_markdown("\n".join(marked)))

    def table(self, rows: list[str], *, first: str = "") -> Markup:
        """第一行是表头，每行第一格是这一行说的事。格子里的出处都收在点开的小框里。

        first 是题目里先写的那一家：两家对照时它在左边，模型写反了就换过来。能画成图的（ask_figures）表收在图下面。
        """
        cells = self._cells(rows)
        if not cells:
            return Markup("")
        width = len(cells[0])
        if first and width == 3 and _plain(cells[0][2]) == first:
            cells = [[row[0], row[2], row[1]] for row in cells]
        head = Markup("").join(Markup('<th scope="col">{}</th>').format(self._cell(text)) for text in cells[0])
        body = Markup("").join(
            Markup('<tr><th scope="row">{}</th>{}</tr>').format(
                self._cell(row[0]), Markup("").join(Markup("<td>{}</td>").format(self._cell(text)) for text in row[1:]))
            for row in cells[1:]
        )
        # 两家对照时第一家的数加重。几个季度、几年并排的（表头里有数字）没有主次，不加重。
        even = width > 3 or any(re.search(r"\d", _plain(text)) for text in cells[0][1:])
        table = Markup(
            '<div class="duo-wrap"><table class="duo{}{}"><thead><tr>{}</tr></thead><tbody>{}</tbody></table></div>'
        ).format(" wide" if width > 3 else "", " even" if even else "", head, body)
        plain = _bare(rows)
        # 格子里只有标记、星号的，去掉以后可能一行都不剩。
        drawn = plain and (ask_figures.split(plain) or ask_figures.lines(plain))
        if not drawn:
            return table
        return Markup('<div class="fig">{}<details><summary>看表</summary>{}</details></div>').format(drawn, table)

    def ring(self, rows: list[str]) -> Markup | None:
        """开头那张表画成一圈，表头不是「一圈」的是 None。"""
        plain = _bare(rows)
        if not ask_figures.is_ring(plain):
            return None
        cells = self._cells(rows)
        return ask_figures.ring(plain, lambda row, column: self._cell(cells[row][column]))

    def _cells(self, rows: list[str]) -> list[list[str]]:
        """标记换成占位的字，分好格，每行一样长。先换标记再分格：原话里可能有竖线。"""
        return _even([self._mark(row, fold=True, header=rows[0])[0] for row in rows])

    def _cell(self, text: str) -> Markup:
        html = _markdown(text)
        if html.startswith("<p>") and html.count("<p>") == 1 and html.endswith("</p>"):
            html = html[3:-4]
        return self._place(html)

    def _mark(
        self, line: str, *, aside: bool = True, fold: bool = False, header: str = "",
    ) -> tuple[str, list[int]]:
        """一行里的标记换成占位的字，前面那半句画上线。返回 (这一行, 要放在段落下面的几处原话)。header 是表格的表头。"""
        groups = self._groups(line)
        if not groups:
            return MARK.sub("", line), []
        out: list[str] = []
        below: list[int] = []
        last = 0
        start = _LINE_HEAD.match(line).end()
        for begin, end, entries in groups:
            piece = line[last:begin]
            offset = max(0, start - last)
            end = _past_blank(line, end)
            if not entries:
                out.append(piece)
                last = end
                continue
            body = piece.rstrip(_TAIL)
            tail = piece[len(body):].strip(" ")
            cut = _phrase_start(body, offset)
            phrase = body[cut:]
            self._look_up(entries, *_covers(line, last, begin, header))
            says = [entry for entry in entries if entry["say"]]
            if says and not aside and not fold:
                for entry in says:
                    self.asides.append(self._source(entry, phrase, tag="src"))
                    below.append(len(self.asides) - 1)
                entries = [entry for entry in entries if not entry["say"]]
            if entries:
                number = self._note(entries, phrase, fold=fold or not aside)
                out.append(f"{body[:cut]}{_OPEN}{number}{_END}{phrase}{_SHUT}{number}{_END}{tail}")
            else:
                out.append(piece)
            last = end
        out.append(line[last:])
        return "".join(out), below

    def _groups(self, line: str) -> list[tuple[int, int, list[dict]]]:
        """连着写的几个标记（[3][5「原话」]）算一处，中间多写的逗号跟着收掉。"""
        groups: list[tuple[int, int, list[dict]]] = []
        for match in MARK.finditer(line):
            entry = self._entry(match)
            entries = [entry] if entry else []
            if groups and not line[groups[-1][1]:match.start()].strip(" ，、,；;"):
                begin, _end, earlier = groups[-1]
                groups[-1] = (begin, match.end(), [*earlier, *entries])
            else:
                groups.append((match.start(), match.end(), entries))
        return groups

    def _entry(self, match: re.Match) -> dict | None:
        if match["sum"]:
            return {"sum": match["sum"], "say": "", "item": None}
        item = self.by_number.get(int(match["n"]))
        return {"sum": "", "say": match["say"] or "", "item": item} if item else None

    @staticmethod
    def _look_up(entries: list[dict], said: str, before: str) -> None:
        """这一处标着公司财报的，找出这几个数写在哪几格，记在 entry["cells"]。旁边式子里的数也找。"""
        filed = [entry for entry in entries if entry["item"] and entry["item"].get("official") and not entry["say"]]
        if not filed:
            return
        coin = next((name for name in ("美元", "港元") if name in before), "元")
        sums = " ".join(re.sub(r"\d[\d,.]*", rf"\g<0>亿{coin} ", entry["sum"]) for entry in entries if entry["sum"])
        cells = ask_sources.filing_cells(f"{said} {sums}", before, [entry["item"] for entry in filed])
        for entry in filed:
            entry["cells"] = cells.get(int(entry["item"]["n"]))

    def _note(self, entries: list[dict], phrase: str, *, fold: bool) -> int:
        number = len(self.notes)
        says = [entry["say"] for entry in entries if entry["say"] and entry["say"] not in self.shown]
        beside = bool(says) and not fold
        # 有原话的排在前面。
        entries = sorted(entries, key=lambda entry: not entry["say"])
        inside = Markup("").join(self._source(entry, phrase) for entry in entries)
        if beside:
            self.shown.update(says)
            self.beside += 1
            tag = Markup(' data-n="{}"').format(self.beside)
        else:
            tag = Markup("")
        name = f"{self.key}r{number + 1}"
        head = Markup('<label class="q{}" for="{}"{}>').format("" if beside else " f", name, tag)
        tail = Markup(
            '</label><input class="t" type="checkbox" id="{}" aria-label="显示第 {} 处出处">'
            '<span class="note{}"{}>{}</span>'
        ).format(name, number + 1, "" if beside else " fold", tag, inside)
        self.notes.append((head, tail))
        return number

    def _source(self, entry: dict, phrase: str, *, tag: str = "") -> Markup:
        if entry["sum"]:
            return Markup('<span class="say sum">{}</span>').format(_formula(entry["sum"]))
        item, cells = entry["item"], entry.get("cells")
        if cells:
            rows = Markup("").join(Markup("<span>{}</span>").format(row) for row in cells["rows"])
            say = Markup('<span class="say rows">{}</span>').format(rows)
            by = ask_sources.origin(item, unit=cells["unit"])
        else:
            said = entry["say"] or ask_sources.closest(phrase, item)
            say = Markup('<span class="say">{}</span>').format(said) if said else ""
            by = ask_sources.origin(item, titled=not said)
        if item.get("withheld") or not item.get("url"):
            return Markup("<span{}>{}<small>{}</small></span>").format(_class(tag), say, by)
        return Markup('<a{} href="{}">{}<small>{}</small></a>').format(_class(tag), item["url"], say, by)

    def _place(self, html: str) -> Markup:
        def put(match: re.Match) -> str:
            head, tail = self.notes[int(match[2])]
            return str(head if match[1] == _OPEN else tail)

        html = _PLACED_BLOCK.sub(lambda match: str(self.asides[int(match[1])]), html)
        return Markup(_PLACED.sub(put, html))


def _class(name: str) -> Markup:
    return Markup(' class="{}"').format(name) if name else Markup("")


def _phrase_start(text: str, floor: int) -> int:
    """画线从哪里起：标记前面最近的标点后面。太短、或者开头是「就」「才」这种接着上半句说的，再往前带半句。
    括号里的标点不算。"""
    index = edge = len(text)
    for _attempt in range(3):
        depth = 0
        start = edge
        while start > floor:
            char = text[start - 1]
            if char in "）)":
                depth += 1
            elif char in "（(":
                if not depth:
                    break
                depth -= 1
            elif char == _END or (not depth and char in _EDGE and not _between_digits(text, start - 1)):
                break
            start -= 1
        if edge != len(text) and len(text) - start > PHRASE_MAX:
            break
        index = start
        phrase = text[index:].strip()
        if index <= floor or text[index - 1] not in "，,":
            break
        if len(ask_quotes.squash(phrase)) >= PHRASE_MIN and not phrase.startswith(_LEANING):
            break
        edge = index - 1
    while index < len(text) and text[index].isspace():
        index += 1
    return index


def _covers(line: str, last: int, begin: int, header: str) -> tuple[str, str]:
    """begin 那一处标记管的字：上一处标记（last）以后的。连同这一行前面的字一起交回，看得出说的是哪一年。
    表格里是这一格，补上表头写的单位，前面写着这一列的名字。
    """
    before = MARK.sub("", line[:begin])
    if not header:
        return MARK.sub("", line[last:begin]), before
    at, names = before.count("|"), MARK.sub("", header).split("|")
    cell = ask_numbers.with_units(MARK.sub("", line), MARK.sub("", header)).split("|")[at]
    return cell, f"{names[at] if at < len(names) else ''} {cell}"


def _past_blank(line: str, at: int) -> int:
    """标记后面多打的空格不要（「。[12] 顾客」），不然句子中间空一块。后面接着字母、数字的留着。"""
    end = at
    while end < len(line) and line[end] == " ":
        end += 1
    return at if end < len(line) and line[end].isascii() and line[end].isalnum() else end


def _between_digits(text: str, index: int) -> bool:
    return 0 < index < len(text) - 1 and text[index] in ",." and text[index - 1].isdigit() and text[index + 1].isdigit()


_SIGNS = {"*": "×", "×": "×", "·": "×", "/": "÷", "÷": "÷", "+": "+", "-": "−", "−": "−", "=": "=", "≈": "≈"}


def _formula(text: str) -> str:
    """「65/0.1=650」写成「65 ÷ 0.1 = 650」。"""
    return re.sub(r"\s*([*×·/÷+\-−=≈])\s*", lambda match: f" {_SIGNS[match[1]]} ", text.strip()).strip()


def _markdown(text: str) -> str:
    import markdown

    from researchlib.render import sanitize_html
    from researchlib.snippets import _separate_lists
    from researchlib.textutil import escape_times

    renderer = markdown.Markdown(extensions=["sane_lists", "fenced_code"])
    renderer.preprocessors.deregister("html_block")
    renderer.inlinePatterns.deregister("html")
    return sanitize_html(renderer.convert(_separate_lists(escape_times(text)))).strip()


def heading(form: dict | None, question: str) -> Markup:
    """题目：现成的问法把填的字画出来，自由提问就是那句话。"""
    from researchlib import ask_forms

    if form is None or form["id"] == "free":
        return escape(question)

    def fill(text: str) -> Markup:
        # 短的不从中间折行。11 个字宽在手机上也放得下。
        wide = sum(1 if char > "\u2e7f" else 0.55 for char in text)
        kept = text.rstrip()
        return Markup('<span class="fill{}">{}</span>{}').format(" short" if wide <= 11 else "", kept, text[len(kept):])

    return Markup("").join(fill(text) if name else escape(text) for text, name in ask_forms.parts(form))
