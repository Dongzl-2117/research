"""读自己排出来的 HTML 用的解析器：和标准库 ``html.parser.HTMLParser`` 发一样的事件，快几倍。

标准库那一种为了读得了各种写坏的网页，一个字符一个字符地往前挪。对照页读的是清洗过的正文，写法规整：标签名是字母数字，
属性都带双引号，实体都有分号。一篇长文核验、切段、配对要读一千多次，时间一半花在这里。

规整的用一条正则一次切好；碰到任何一处不在这几种写法里的（注释、没收尾的标签、单引号、光写着一个 ``&``），整段交给标准库
重读，结果和以前一样。``tests/unit/test_translate_markup.py`` 拿两边逐个事件比。
"""

from __future__ import annotations

import re
from html import unescape
from html.parser import HTMLParser

_ATTRIBUTE = r'\s+[a-zA-Z_][-\w:.]*+(?:="[^"]*+")?+'
PIECE = re.compile(
    rf"<([a-zA-Z][a-zA-Z0-9]*+)((?:{_ATTRIBUTE})*+)\s*+(/?)>"  # 1 标签名，2 属性，3 自己收尾
    r"|</([a-zA-Z][a-zA-Z0-9]*+)\s*+>"  # 4
    r"|([^<&]++)"  # 5
    r"|&(?:([a-zA-Z][a-zA-Z0-9]*+)|#([0-9]++|[xX][0-9a-fA-F]++));",  # 6 有名字的实体，7 数字的
    re.ASCII,
)
_WHOLE = re.compile(rf"(?:{re.sub(r'(?<!\\)\((?!\?)', '(?:', PIECE.pattern)})*+", re.ASCII)
_ATTRIBUTES = re.compile(r'([a-zA-Z_][-\w:.]*+)(?:="([^"]*+)")?+', re.ASCII)
# 里面的字不当标签读的几种标签，照标准库的规矩来。
_RAW = re.compile(r"<(?:script|style|textarea|title|xmp|iframe|noembed|noframes|plaintext)\b", re.I)


def plain_markup(text: str) -> bool:
    """写法都认得，能用 PIECE 切。"""
    return _WHOLE.fullmatch(text) is not None and _RAW.search(text) is None


def attributes(text: str) -> list[tuple[str, str | None]]:
    """标签里的属性，和 ``handle_starttag`` 收到的一样。"""
    return [
        (match[1].lower(), unescape(value) if (value := match[2]) else value) for match in _ATTRIBUTES.finditer(text)
    ]


class Markup(HTMLParser):
    """``HTMLParser`` 换成它就行。一次 ``feed`` 整段 HTML；分几次喂的，照标准库读。"""

    def __init__(self, *, convert_charrefs: bool = True) -> None:
        super().__init__(convert_charrefs=convert_charrefs)
        self._tag: str | None = None

    def get_starttag_text(self) -> str | None:
        return self._tag if self._tag is not None else super().get_starttag_text()

    def feed(self, data: str) -> None:
        if self.rawdata or not plain_markup(data):
            self._tag = None
            super().feed(data)
            return
        words: list[str] = []  # 要把实体换成字的，连着的字和实体合成一截
        for match in PIECE.finditer(data):
            kind = match.lastindex
            if kind == 5 or kind > 5 and self.convert_charrefs:
                if self.convert_charrefs:
                    words.append(match[0])
                else:
                    self.handle_data(match[0])
                continue
            if words:
                self.handle_data(unescape("".join(words)))
                words.clear()
            if kind == 4:
                self.handle_endtag(match[4].lower())
            elif kind == 6:
                self.handle_entityref(match[6])
            elif kind == 7:
                self.handle_charref(match[7])
            else:
                self._tag = match[0]
                handle = self.handle_startendtag if match[3] else self.handle_starttag
                handle(match[1].lower(), attributes(match[2]))
        if words:
            self.handle_data(unescape("".join(words)))
