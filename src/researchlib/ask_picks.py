"""分批读资料时，每批交回最该读的几条（ask_style.SIFT）。这里认出来、排成一队，前面的先交给排原文的那一步（ask_arrange）。

二百多段资料一次读不完，也用不着读完：以前把各批摘录下来的事实都交给写的那一步，写出来是流水账。

纯文字，不连库、不调模型。
"""

from __future__ import annotations

import re
from collections.abc import Iterable

# 每批最多挑几条，写进 SIFT。五六批挑出四五十条，放不下时排在后面的去掉。给少了讲管理层和文化的、讲短处的让讲怎么赚钱的
# 挤掉：「讲懂开市客」6 条时一条都没有（#95），8 条时只剩一段员工守则（#97）。
PICKS = 10
# 一条资料的题头（编号、标题、作者、日期）和「它讲清楚了」那一行大约占多少字。
HEAD_CHARS = 120

NOTHING = "无"

_REF = re.compile(r"[\[【](\d{1,3})[\]】]")
_BULLET = re.compile(r"^(?:[-*•·]|\d{1,2}[.、)）])\s*")
_EDGE = " 。；;：:，,、"


def _leading(body: str) -> list[int]:
    """行首连着写的几个编号：「[12][13] 两条接着讲……」。"""
    numbers = []
    while found := _REF.match(body):
        numbers.append(int(found[1]))
        body = body[found.end():].lstrip(_EDGE)
    return numbers


def parse(text: str, allowed: Iterable[int]) -> dict[int, str] | None:
    """{编号: 它讲清楚了什么}，最该读的在前。一条带编号的都没有（没标、编号全错）是 None，当这一批没读到；
    答「无」的是空的。编号该写在行首，一条都没写在行首的，行尾的也认。"""
    text = (text or "").strip()
    if text.lstrip("「 ").startswith(NOTHING) and len(text) < 60 and not _REF.search(text):
        return {}
    numbers = set(allowed)
    picks: dict[int, str] = {}
    loose: dict[int, str] = {}
    for line in text.replace("**", "").split("\n"):
        body = _BULLET.sub("", line.strip(), count=1)
        why = _REF.sub("", body).strip(_EDGE)
        leading = _leading(body)
        for number in leading or map(int, _REF.findall(body)):
            if number in numbers:
                (picks if leading else loose).setdefault(number, why)
    return picks or loose or None


def checked(text: str, batch: list[dict]) -> str | None:
    """ask._read_batches 用：只留编号在这一批里的几行；「无」是读了没有相关的，None 是没读到。"""
    picks = parse(text, (item["n"] for item in batch))
    if picks is None:
        return None
    return "\n".join(f"[{number}] {why}".strip() for number, why in picks.items()) or NOTHING


def in_turns(groups: Iterable[Iterable[int]]) -> list[int]:
    """几组轮流取，每组里照原来的先后，重复的只留第一次。"""
    queues = [queue for group in groups if (queue := list(group))]
    out: dict[int, None] = {}
    while queues:
        for queue in queues:
            out.setdefault(queue.pop(0))
        queues = [queue for queue in queues if queue]
    return list(out)


def ranked(readings: Iterable[dict[int, str]], by_number: dict[int, dict], *, by_author: bool = False) -> list[int]:
    """挑出来的排成一队：几批轮流取（一批是一段时间，前后都有）；找几位作者的分歧时按作者轮流取。"""
    order = in_turns(readings)
    if by_author:
        authors: dict[str, list[int]] = {}
        for number in order:
            authors.setdefault(by_number[number].get("author") or "", []).append(number)
        order = in_turns(authors.values())
    return order
