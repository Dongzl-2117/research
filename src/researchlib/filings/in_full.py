"""业绩电话会、访谈的逐字稿全文译过，摘出来的几句再译的时候照着它。

译全文的读过前后文：英伟达「What we provided here in Q4 is our bottom」，它写的是「我们给出的第4季度毛利率就是底部」；只
给几句话再译一遍，四次里有两次写成「我们给出的第四季度就是底部」（12-25）。点开看到的也是这一份，说法对得上。
"""

from __future__ import annotations

import html as html_lib
import re
from collections.abc import Mapping, Sequence

from researchlib.config import Settings
from researchlib.translate.qa import pairs_for_review

_TAG = re.compile(r"<[^>]+>")
_SPACE = re.compile(r"\s+")
_NOT_A_LETTER = re.compile(r"[\W_]+")
# 原话一句一句地找在哪一段，这么短的（Yes, that's right.）别处也有，不拿它找。
LEAST = 20
# 长过这么多字的，多半是没逐段对上、整篇算一段的，不给。
MOST = 1500
_SENTENCE = re.compile(r"(?<=[.?!])\s+|……")


def _text(html: str) -> str:
    return _SPACE.sub(" ", html_lib.unescape(_TAG.sub(" ", html))).strip()


def _letters(text: str) -> str:
    return _NOT_A_LETTER.sub("", text).lower()


def near(conn, settings: Settings, words: Sequence[Mapping]) -> dict[int, str]:
    """{第几处: 它所在的那几段的译稿}，照对照页上摆的一段对一段取。没译过的、原文后来改过的、没逐段对上的，没有。"""
    found: dict[int, str] = {}
    for row in conn.execute(
        "SELECT a.id FROM articles a JOIN article_translations t ON t.article_id = a.id AND t.lang = 'zh'"
        " WHERE a.id = ANY(%s) AND t.content_hash = a.content_hash AND t.body_html <> ''",
        (sorted({one["article_id"] for one in words}),),
    ).fetchall():
        pairs = [(_letters(_text(pair.en)), _text(pair.zh))
                 for pair in pairs_for_review(conn, settings, row["id"]) if pair.zh]
        for at, one in enumerate(words, start=1):
            if one["article_id"] != row["id"]:
                continue
            said = [part for part in map(_letters, _SENTENCE.split(one["said"])) if len(part) >= LEAST]
            chinese = " ".join(text for english, text in pairs if any(part in english for part in said))
            if 0 < len(chinese) <= MOST:
                found[at] = chinese
    return found
