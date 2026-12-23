"""同一个人的几种叫法。

方伟写段永平多半写「阿段」（八百多块），网友问他写「段总」（一千一百块）；贝佐斯、贝索斯是两种译法，各有五百块；
阿尔特曼有三种写法。只按读者打的那几个字找，剩下的都找不到。这里只收在库里数过、指的就是这个人的：「大道」还是
「大道至简」，「老黄」还是「老黄历」，不收。
"""

from __future__ import annotations

import re

CALLED: tuple[tuple[str, ...], ...] = (
    ("段永平", "阿段", "段总", "大道无形我有型"),
    ("巴菲特", "老巴", "巴老", "Buffett"),
    ("芒格", "Munger"),
    ("贝索斯", "贝佐斯", "Bezos"),
    ("扎克伯格", "小扎", "Zuckerberg"),
    ("阿尔特曼", "奥尔特曼", "奥特曼", "Altman"),
    ("帕伯莱", "帕布莱", "Pabrai"),
    ("马化腾", "小马哥"),
    ("雷军", "雷总"),
)

_NAMES = {name.lower(): names for names in CALLED for name in names}
_NAMED = re.compile(
    "|".join(
        rf"(?<![A-Za-z]){re.escape(name)}(?![A-Za-z])" if name.isascii() else re.escape(name)
        for name in sorted(_NAMES, key=len, reverse=True)
    ),
    re.IGNORECASE,
)


def named(text: str) -> list[tuple[int, int, list[str]]]:
    """text 里写到的人：从哪到哪，这个人的几种叫法，读者写的那种在最前。"""
    found = []
    for match in _NAMED.finditer(text):
        names = _NAMES[match.group().lower()]
        said = next(name for name in names if name.lower() == match.group().lower())
        found.append((match.start(), match.end(), [said, *(name for name in names if name != said)]))
    return found
