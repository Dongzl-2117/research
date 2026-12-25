"""一段原文在页面上怎么摆：搜索结果的每一条、AI 挑出来的每一段都用它。先摆哪几句由 readable 定，这里只排成 HTML。

公司财报的表格在段落里一行写成一句「会员费收入：2026年 5,907；2025年 5,323」，文章里的（多半在图片里）写成
「门店租金 | 12% | 8%」，几行连着在手机上是一片数字，这里照原来的列排回一张小表，一个字不改。
美股财报里程序配的中文〔会员费〕颜色浅一点，看得出哪些是原文。
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from itertools import groupby

from markupsafe import Markup, escape

from researchlib import filings, grids, readable
from researchlib.ask_quotes import squash
from researchlib.cited import letters
from researchlib.filings.breadcrumb import innermost
from researchlib.present_text import polish_display_text
from researchlib.quote_blocks import OWN, Credit

# 小标题比这长的多半是一整段正文（飞书笔记把一段话标成标题），不跟在文章名后面。
HEADING_CHARS = 40


# 手机上摆得下的列数，再多的左右滑着看。
_COLUMNS = 3
# 格子里的字比这多，是一句话；比 _WRAPPED 多的折行。按汉字算。
_SENTENCE = 24
_WRAPPED = 6
_GLOSS = re.compile(r"〔[^〔〕]{1,40}〕")
# 列名「2026年8月30日止52周」在手机上要折成两三行：折在这几处，不把「52周」拆开。
_FOLD = re.compile(r"(?<=[年月止])(?=\d)")
# 几列共用的那一段列名写着哪一期（「2026年」「本期发生额」）。英文的不拆：「Term loans」「Consumer credit」拆开不成话。
_SHARED = re.compile(r"[一-鿿\d]")


def words(shown: readable.Shown, credit: Credit = OWN) -> Markup:
    """排好的几行原文。收着的带 rest，展开才看得见；表名带 unit。

    作者整段引来的几行（credit.lines）和文章页一样排成引用。引出它的那一句（「CFO 在电话会上说：」）没摆出来的也摆出来：
    收着的字里有，就在原处；切在上一段里的，添在最前面。
    """
    lines, cited = _led(shown.lines, credit)
    out, at = Markup(""), 0
    found = [] if shown.filing else grids.grids(["".join(text for text, _look in line) for line in lines])
    drawn = {grid.first: grid for grid in found}
    while at < len(lines):
        if rows := _rows(lines[at:]) if shown.filing else []:
            out += _table(rows)
            at += len(rows)
            continue
        if grid := drawn.get(at):
            out += _grid(lines[at:grid.last + 1], grid.head)
            at = grid.last + 1
            continue
        if at in cited:
            end = next(end for end in range(at, len(lines) + 1) if end not in cited or end in drawn)
            tag = Markup("<blockquote>") if any(map(_open, lines[at:end])) else Markup('<blockquote class="rest">')
            out += tag + Markup("").join(map(_paragraph, lines[at:end])) + Markup("</blockquote>")
            at = end
            continue
        out += _paragraph(lines[at], glossed=shown.filing)
        at += 1
    return out


def _open(line) -> bool:
    return any(look != "rest" for _text, look in line)


def _paragraph(line, glossed: bool = False) -> Markup:
    looks = {look for _text, look in line}
    tag = '<p class="rest">' if looks == {"rest"} else '<p class="unit">' if looks == {"name"} else "<p>"
    return Markup(tag) + (_glossed(_line(line)) if glossed else _line(line)) + Markup("</p>")


def _led(lines, credit: Credit) -> tuple[Sequence, frozenset[int]]:
    """引出这段话的那一句也摆出来：（几行, 哪几行是引的）。"""
    wanted = letters(credit.lead)
    if not wanted:
        return lines, credit.lines
    for at, line in enumerate(lines):
        text = "".join(piece for piece, _look in line)
        if not _open(line) and letters(text).endswith(wanted):
            start, left = len(text), len(wanted)
            while left > 0:
                start -= 1
                left -= len(letters(text[start]))
            cuts = [(text[:start], "rest"), (text[start:], "")]
            return (*lines[:at], tuple(cut for cut in cuts if cut[0].strip()), *lines[at + 1 :]), credit.lines
    return (((credit.lead, ""),), *lines), frozenset(at + 1 for at in credit.lines)


def _rows(lines) -> list[tuple[tuple, filings.Row]]:
    """从这一行起，同一张表的几行：列名一样，或者只少几格；夹在中间的小标题（「流动资产：」）也算。凑不成表的是空的。"""
    rows: list[tuple[tuple, filings.Row]] = []
    names: tuple[str, ...] = ()
    for line in lines:
        row = filings.row("".join(text for text, _look in line))
        if row is None:
            break
        if row.values:
            wide = max(names, row.names, key=len)
            every = [row, *(one for _line, one in rows if one.values and wide != names)]
            if any(filings.places(one.names, wide) is None for one in every):
                break
            names = wide
        rows.append((line, row))
    while rows and not rows[-1][1].values:
        rows.pop()
    cells = [len(row.values) for _line, row in rows if row.values]
    return rows if len(cells) > 1 or cells and cells[0] > 1 else []


def _table(rows: list[tuple[tuple, filings.Row]]) -> Markup:
    """几行一张小表。先摆的只有一行、列又多的，竖过来摆，展开才是原来的样子：横着摆，手机上只看得到前两列，
    「国外」卖了多少要往右拉才有。"""
    seen = [(line, row) for line, row in rows if any(look != "rest" for _text, look in line)]
    shown = [row.names for _line, row in seen if row.values]
    if len(shown) != 1 or len(shown[0]) <= _COLUMNS or not all(shown[0]):
        return _level(rows)
    if sum(bool(row.values) for _line, row in rows) == 1:
        return _upright(seen)
    whole = [(tuple((text, "rest") for text, _look in line), row) for line, row in rows]
    return _upright(seen, " cut") + _level(whole)


def _upright(rows: list[tuple[tuple, filings.Row]], look: str = "") -> Markup:
    """「收入：2026年 国内 300；2026年 海外 200」：一个地方一行。几期都列了的，一期一列。"""
    names, values = next((row.names, row.values) for _line, row in rows if row.values)
    split = [name.partition(" ")[::2] for name in names]
    periods, places = (list(dict.fromkeys(part)) for part in zip(*split, strict=True))
    cells = dict(zip(split, values, strict=True))
    if all(places) and len(cells) == len(names) == len(periods) * len(places) and all(
            re.search(r"\d", period) for period in periods):
        lines = [(place, [cells[period, place] for period in periods]) for place in places]
        head = Markup("").join(Markup('<th scope="col">{}</th>').format(_folded(period)) for period in periods)
        head = Markup("<thead><tr><td></td>{}</tr></thead>").format(head)
    else:  # 列名有重的（「变动」一列是金额、一列是百分比），一列一行照着摆。
        lines, head = [(name, [value]) for name, value in zip(names, values, strict=True)], Markup("")
    body = Markup("").join(
        Markup('<tr><th scope="row" colspan="{}">{}</th></tr>').format(len(lines[0][1]) + 1, _label(line, row))
        for line, row in rows)
    for name, numbers in lines:
        body += Markup('<tr><th scope="row">{}</th>{}</tr>').format(
            _glossed(escape(name)), Markup("").join(Markup("<td>{}</td>").format(number) for number in numbers))
    body += Markup("").join(_because(row.why, len(lines[0][1]) + 1) for _line, row in rows if row.why)
    return Markup('<div class="figures{}"><table>{}<tbody>{}</tbody></table></div>').format(look, head, body)


def _label(line, row: filings.Row) -> Markup:
    label = _glossed(escape(row.label))
    return Markup("<mark>{}</mark>").format(label) if any(look == "key" for _text, look in line) else label


def _folded(name: str) -> Markup:
    return Markup(_FOLD.sub("<wbr>", _glossed(escape(name))))


def _head(names: Sequence[str]) -> Markup:
    """列名。挨着的几列是同一期的（「2026年 金额」「2026年 占比」），「2026年」在上面只写一遍：每列都写全，
    手机上光列名就占五六行。"""
    split = [name.partition(" ")[::2] for name in names]
    keys = [first if rest and _SHARED.search(first) else at for at, (first, rest) in enumerate(split)]
    runs = [(key, [at for at, _key in run]) for key, run in groupby(enumerate(keys), key=lambda one: one[1])]
    shared = any(len(columns) > 1 for _key, columns in runs)
    above, below = Markup(""), Markup("")
    for key, columns in runs:
        if len(columns) == 1:
            deep = Markup(' rowspan="2"') if shared else ""
            above += Markup('<th scope="col"{}>{}</th>').format(deep, _folded(names[columns[0]]))
            continue
        above += Markup('<th scope="colgroup" colspan="{}"><span>{}</span></th>').format(len(columns), _folded(key))
        below += Markup("").join(Markup('<th scope="col">{}</th>').format(_folded(split[at][1])) for at in columns)
    if not shared:
        return Markup("<thead><tr><td></td>{}</tr></thead>").format(above)
    return Markup('<thead><tr><td rowspan="2"></td>{}</tr><tr>{}</tr></thead>').format(above, below)


def _because(why: str, columns: int, look: str = "") -> Markup:
    """公司写的为什么变，在它那几个数下面另起一行：放在最后一列，要往右滑才看得到。"""
    name, _space, text = why.partition(" ")
    return Markup('<tr class="why{}"><td colspan="{}"><span>{}</span> {}</td></tr>').format(look, columns, name, text)


def _level(rows: list[tuple[tuple, filings.Row]]) -> Markup:
    """一行一个项目。写着为什么变的（told），手机上一行拆成一段，列名写在每个数前面，和原因一起不用左右滑着读。

    那一格没说什么的（「无重大变化」「不适用」），照原来的样子是最后一列，不另起一行。
    """
    names = max((row.names for _line, row in rows if row.values), key=len)
    told = any(row.reasoned for _line, row in rows)
    unsaid = next((row.why.partition(" ")[0] for _line, row in rows if row.why and not row.reasoned), None)
    names += (unsaid,) if unsaid else ()
    head, body = _head(names) if any(names) else Markup(""), Markup("")
    hidden = [all(look == "rest" for _text, look in line) for line, _row in rows]
    for (line, row), rest in zip(rows, hidden, strict=True):
        there = dict(zip(filings.places(row.names, names) or (), row.values, strict=True)) if row.values else {}
        if row.why and not row.reasoned:
            there[len(names) - 1] = row.why.partition(" ")[2]
        cells = Markup("").join(
            Markup("<td{}>{}</td>").format(
                Markup(' data-name="{}"').format(name) if told and name and at in there else "", there.get(at, ""))
            for at, name in enumerate(names if there else ()))
        look = " rest" if rest and not all(hidden) else ""
        body += Markup('<tr{}><th scope="row"{}>{}</th>{}</tr>').format(
            Markup(' class="rest"') if look else "",
            "" if row.values else Markup(' colspan="{}"').format(len(names) + 1), _label(line, row), cells,
        )
        body += _because(row.why, len(names) + 1, look) if row.reasoned else ""
    wide = Markup(' tabindex="0" role="region" aria-label="数据表，可左右滑动"') if len(names) > _COLUMNS else ""
    return Markup('<div class="figures{}{}"{}><table>{}<tbody>{}</tbody></table></div>').format(
        " told" if told else "", " rest" if all(hidden) else "", wide, head, body
    )


def _grid(lines, head: bool) -> Markup:
    """文章里的表格。格子里写着整句话的（told），手机上一行拆成一段：列名写在每一格前面，不用左右滑着读。"""
    rows = [grids.cells("".join(text for text, _look in line)) for line in lines]
    hidden = [all(look == "rest" for _text, look in line) for line in lines]
    names, body = rows[0] if head else ("",) * len(rows[0]), rows[int(head):]
    told = any(grids.width(cell) > _SENTENCE for row in rows for cell in row[1:])
    # 多半是数的列靠右对齐，写着字的靠左；数和几个字的不折行。
    kinds = [" text" if grids.worded([row[at] for row in body]) else "" for at in range(len(rows[0]))]

    def look(at: int, text: str) -> Markup:
        long = grids.width(text) > _WRAPPED and not grids.number(text)
        found = (kinds[at] + (" wrap" if long else "")).strip()
        return Markup(' class="{}"').format(found) if found else Markup("")

    def value(at: int, text: str) -> Markup:
        name = Markup(' data-name="{}"').format(names[at]) if told and names[at] and text else Markup("")
        return Markup("<td{}{}>{}</td>").format(look(at, text), name, text)

    out = Markup("")
    if head:
        columns = Markup("").join(
            Markup('<th scope="col"{}>{}</th>').format(look(at, name), name) for at, name in enumerate(names) if at)
        out = Markup("<thead><tr><td>{}</td>{}</tr></thead>").format(names[0], columns)
    out += Markup("<tbody>")
    for line, row, rest in zip(lines[int(head):], body, hidden[int(head):], strict=True):
        label = escape(row[0])
        if any(look == "key" for _text, look in line):
            label = Markup("<mark>{}</mark>").format(label)
        values = Markup("").join(value(at, text) for at, text in enumerate(row) if at)
        out += Markup('<tr{}><th scope="row">{}</th>{}</tr>').format(
            Markup(' class="rest"') if rest and not all(hidden) else "", label, values)
    wide = Markup(' tabindex="0" role="region" aria-label="数据表，可左右滑动"') if len(rows[0]) > _COLUMNS + 1 else ""
    return Markup('<div class="figures drawn{}{}"{}><table>{}</tbody></table></div>').format(
        " told" if told else "", " rest" if all(hidden) else "", wide, out)


def _glossed(html: Markup) -> Markup:
    return Markup(_GLOSS.sub(lambda match: f'<span class="gloss">{match[0]}</span>', html))


def _line(line) -> Markup:
    """一行。从半句上开始的，前面写省略号（「3.……」是一条的头，不写）；收着的字前面断在半句上的，逗号换成省略号。
    展开以后照原样。"""
    out = []
    for at, (text, look) in enumerate(line):
        if at == 1 and look != "rest" and line[0][1] == "rest" and not (
            readable.finished(line[0][0]) or readable.counted(text)
        ):
            out.append(Markup('<span class="cut">……</span>'))
        tail = ""
        if look != "rest" and at + 1 == len(line) - 1 and line[-1][1] == "rest" and not readable.finished(text):
            kept = text.rstrip(" ，,；;：:、")
            text, tail = kept, text[len(kept):]
        if look == "key":
            out.append(Markup("<mark>{}</mark>").format(text))
        elif look == "rest" and len(line) > 1:
            out.append(Markup('<span class="rest">{}</span>').format(text))
        else:
            out.append(escape(text))
        if tail:
            out.append(Markup('<span class="cut">……</span><span class="rest">{}</span>').format(tail))
    return Markup("").join(out)


def heading(text: str | None, title: str, *, filing: bool = False) -> str:
    """跟在文章名后面的小标题。太长的、和文章名一样的、只是文章名截短了的（「青石洗衣不请店员，...」）不写。
    filing：公司财报里的，写它在哪一节，英文的换成中文（filings.breadcrumb）。"""
    shown = polish_display_text(text or "").strip()
    if filing:
        shown = innermost(shown, HEADING_CHARS)
    start = shown.rstrip(".… ")
    same = shown == title or start != shown and squash(title).startswith(squash(start))
    return "" if len(shown) > HEADING_CHARS or same else shown
