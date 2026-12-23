"""公司财报：从官方披露网站下载原件，转成文字入库。做法、数字和怎么加公司见 docs/filings.md。"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence

# 段落里写在原件第几页的那一行（article._Packer）。
PAGE_ROW = re.compile(r"〔第 \d+ 页〕")
# 表格的行上面写着哪一期、什么单位的那一行（article._table_name）。
NAME_ROW = re.compile(r"（.+）|〔单位：.+〕")
# 财报的文章在 raw_meta.format 里写这个词。切段、提及、清洗、网页看到它就走 filings 自己那一套。
FORMAT = "filing"


def is_filing(raw_meta: Mapping | None) -> bool:
    return (raw_meta or {}).get("format") == FORMAT


_TITLE = re.compile(r"(?P<company>.+?) ?(?:截至)?20\d\d")
_YEAR = re.compile(r"20\d\d")
_WORD = re.compile(r"[a-z]{2,}")
_STOP = re.compile(r"[a-z)%\d][.!?][”\")]?(?:\s|$)")


def title_parts(title: str) -> tuple[str, tuple[int, ...]] | None:
    """「泡泡玛特2025年全年业绩公告」→（泡泡玛特, (2025,)）：是哪家的、哪一年的。标题是 notices 按报告期统一写的。
    「微软2027财年第一季度报告（截至2026年9月）」两个年份都算，问 2026 年、问 2027 财年的都找得到。"""
    match = _TITLE.match(title or "")
    return (match["company"], tuple(dict.fromkeys(map(int, _YEAR.findall(title))))) if match else None


def has_sentence(body: str) -> bool:
    """这段里有没有成句的说明，还是只有表格。表格一行写成「收入：2026年 12；2025年 10」，不带句号。
    英文的看不带「：」「；」的那几行里有没有句子。"""
    if "。" in body:
        return True
    return any(
        "：" not in line and "；" not in line and _STOP.search(line) is not None and len(_WORD.findall(line)) >= 5
        for line in body.split("\n"))


def name_above(lines: Sequence[str], at: int) -> int | None:
    """只摘出表格的几行时，它们的表名在第几行：「（截至6月30日止六个月，人民币千元）」。段落里每张表的行前面都写着。

    at 是摘出来的第一行。它是成句的话、自己就是表名、上面没有表名的，是 None。
    """
    for number in range(at, -1, -1):
        if NAME_ROW.fullmatch(lines[number]):
            return number if number < at else None
        if has_sentence(lines[number]):
            return None
    return None
