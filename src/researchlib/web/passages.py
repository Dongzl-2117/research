"""一段原文在页面上怎么摆：搜索结果的每一条、AI 挑出来的每一段都用它。先摆哪几句由 readable 定，这里只排成 HTML。

公司财报的表格在段落里一行写成一句「会员费收入：2026年 5,907；2025年 5,323」，几行连着在手机上是一片数字，
这里照原来的列排回一张小表，一个字不改。美股财报里程序配的中文〔会员费〕颜色浅一点，看得出哪些是原文。
"""

from __future__ import annotations

import re

from markupsafe import Markup, escape

from researchlib import filings, readable
from researchlib.ask_quotes import squash
from researchlib.present_text import polish_display_text

# 小标题比这长的多半是一整段正文（飞书笔记把一段话标成标题），不跟在文章名后面。
HEADING_CHARS = 40


# 手机上摆得下的列数，再多的左右滑着看。
_COLUMNS = 3
_GLOSS = re.compile(r"〔[^〔〕]{1,40}〕")
# 列名「2026年8月30日止52周」在手机上要折成两三行：折在这几处，不把「52周」拆开。
_FOLD = re.compile(r"(?<=[年月止])(?=\d)")


def words(shown: readable.Shown) -> Markup:
    """排好的几行原文。收着的带 rest，展开才看得见；表名带 unit。"""
    out, at = Markup(""), 0
    while at < len(shown.lines):
        if rows := _rows(shown.lines[at:]) if shown.filing else []:
            out += _table(rows)
            at += len(rows)
            continue
        line = shown.lines[at]
        looks = {look for _text, look in line}
        tag = '<p class="rest">' if looks == {"rest"} else '<p class="unit">' if looks == {"name"} else "<p>"
        out += Markup(tag) + (_glossed(_line(line)) if shown.filing else _line(line)) + Markup("</p>")
        at += 1
    return out


def _rows(lines) -> list[tuple[tuple, filings.Row]]:
    """从这一行起，同一张表的几行：列名一样，夹在中间的小标题（「流动资产：」）也算。凑不成表的是空的。"""
    rows: list[tuple[tuple, filings.Row]] = []
    names = None
    for line in lines:
        row = filings.row("".join(text for text, _look in line))
        if row is None or row.values and names is not None and row.names != names:
            break
        names = row.names if row.values else names
        rows.append((line, row))
    while rows and not rows[-1][1].values:
        rows.pop()
    cells = [len(row.values) for _line, row in rows if row.values]
    return rows if len(cells) > 1 or cells and cells[0] > 1 else []


def _table(rows: list[tuple[tuple, filings.Row]]) -> Markup:
    names = next(row.names for _line, row in rows if row.values)
    head, body = Markup(""), Markup("")
    if any(names):
        folded = (Markup(_FOLD.sub("<wbr>", _glossed(escape(name)))) for name in names)
        cells = Markup("").join(Markup('<th scope="col">{}</th>').format(name) for name in folded)
        head = Markup("<thead><tr><td></td>{}</tr></thead>").format(cells)
    hidden = [all(look == "rest" for _text, look in line) for line, _row in rows]
    for (line, row), rest in zip(rows, hidden, strict=True):
        label = _glossed(escape(row.label))
        if any(look == "key" for _text, look in line):
            label = Markup("<mark>{}</mark>").format(label)
        cells = Markup("").join(Markup("<td>{}</td>").format(value) for value in row.values)
        body += Markup('<tr{}><th scope="row"{}>{}</th>{}</tr>').format(
            Markup(' class="rest"') if rest and not all(hidden) else "",
            "" if row.values else Markup(' colspan="{}"').format(len(names) + 1), label, cells,
        )
    wide = Markup(' tabindex="0" role="region" aria-label="数据表，可左右滑动"') if len(names) > _COLUMNS else ""
    return Markup('<div class="figures{}"{}><table>{}<tbody>{}</tbody></table></div>').format(
        " rest" if all(hidden) else "", wide, head, body
    )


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


def heading(text: str | None, title: str) -> str:
    """跟在文章名后面的小标题。太长的、和文章名一样的、只是文章名截短了的（「青石洗衣不请店员，...」）不写。"""
    shown = polish_display_text(text or "").strip()
    start = shown.rstrip(".… ")
    same = shown == title or start != shown and squash(title).startswith(squash(start))
    return "" if len(shown) > HEADING_CHARS or same else shown
