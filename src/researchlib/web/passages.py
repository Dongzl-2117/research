"""一段原文在页面上怎么摆：搜索结果的每一条、AI 挑出来的每一段都用它。先摆哪几句由 readable 定，这里只排成 HTML。"""

from __future__ import annotations

from markupsafe import Markup, escape

from researchlib import readable
from researchlib.present_text import polish_display_text

# 小标题比这长的多半是一整段正文（飞书笔记把一段话标成标题），不跟在文章名后面。
HEADING_CHARS = 40


def words(shown: readable.Shown) -> Markup:
    """排好的几行原文。收着的带 rest，展开才看得见；表名带 unit。"""
    out = Markup("")
    for line in shown.lines:
        looks = {look for _text, look in line}
        tag = '<p class="rest">' if looks == {"rest"} else '<p class="unit">' if looks == {"name"} else "<p>"
        out += Markup(tag) + _line(line) + Markup("</p>")
    return out


def _line(line) -> Markup:
    """一行。收着的字前面断在半句上的，逗号换成省略号，展开以后照原样。"""
    out = []
    for at, (text, look) in enumerate(line):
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
    """跟在文章名后面的小标题。太长的、和文章名一样的不写。"""
    shown = polish_display_text(text or "").strip()
    return "" if len(shown) > HEADING_CHARS or shown == title else shown
