"""分批读资料时，每批交回最该读的几条（ask_style.SIFT）。这里认出来、排成一队，前面的先交给排原文的那一步（ask_arrange）。

二百多段资料一次读不完，也用不着读完：以前把各批摘录下来的事实都交给写的那一步，写出来是流水账。

纯文字，不连库、不调模型。
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence

# 每批最多挑几条，写进 SIFT。五六批挑出四五十条，放不下时排在后面的去掉。要讲的分成几样的（ask_forms.Form.steps）
# 不看这个数，一样一样挑：以前只嘱咐「每样先挑一条」，讲管理层和文化的、讲短处的还是让讲怎么赚钱的挤掉。「讲懂开市客」
# 6 条时一条都没有（#95），8 条时只剩一段员工守则（#97），10 条时读到了「热狗四十年不涨价」，那一批满了，没挑（#100）。
PICKS = 10
# 一样一批地读时（shares），这一批先挑的那一样最多几条。
FIRST_PICKS = 5
# 一条资料的题头（编号、标题、作者、日期）和「它讲清楚了」那一行大约占多少字。
HEAD_CHARS = 120

NOTHING = "无"

_REF = re.compile(r"[\[【](\d{1,3})[\]】]")
_BULLET = re.compile(r"^(?:[-*•·]|\d{1,2}[.、)）])\s*")
# 「# 对手照着做卡在哪里」：下面几条是为这一样挑的。
_STEP = re.compile(r"^#+\s*(\S.*)$")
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


def steps(text: str) -> dict[int, str]:
    """{编号: 为哪一样挑的}，照上面那行「# 对手照着做卡在哪里」。没分样的是空的。"""
    step, out = "", {}
    for line in (text or "").replace("**", "").split("\n"):
        if head := _STEP.match(line.strip()):
            step = head[1].strip(_EDGE)
        elif step:
            for number in _leading(_BULLET.sub("", line.strip(), count=1)):
                out.setdefault(number, step)
    return out


def checked(text: str, batch: list[dict]) -> str | None:
    """ask._read_batches 用：只留编号在这一批里的几行，和它们上面写着哪一样的那行；「无」是读了没有相关的，
    None 是没读到。"""
    picks = parse(text, (item["n"] for item in batch))
    if picks is None:
        # 每一样下面都写着「无」的，是读了没有值得挑的。
        lines = [line.strip(_EDGE + "「」") for line in (text or "").split("\n") if line.strip()]
        kept = [line for line in lines if not _STEP.match(line)]
        return NOTHING if kept and set(kept) == {NOTHING} else None
    meant, out, step = steps(text), [], ""
    for number, why in picks.items():
        if (named := meant.get(number, "")) != step:
            step = named
            out.append(f"# {step}")
        out.append(f"[{number}] {why}".strip())
    return "\n".join(out) or NOTHING


def shares(orders: Sequence[Sequence[int]], sizes: Mapping[int, int], limit: int) -> list[list[int]]:
    """一样一批：几样轮流从自己最可能讲到的取起，取到一批放不下为止。返回每一样取到的编号；谁都没取的不在里面。

    按日期分批时，讲管理层和文化的散在六七批里，每批都和一堆讲怎么赚钱的放在一起。「讲懂开市客」那次，讲它能涨价时
    为什么不涨的两段都读到了，那一批一共只挑了三条，没有它们；别的批里也没有，页面上用了季报里的一段英文（#104）。
    """
    taken: set[int] = set()
    out: list[list[int]] = [[] for _order in orders]
    room = [limit] * len(orders)
    queues = {index: iter(order) for index, order in enumerate(orders)}
    while queues:
        for index, queue in list(queues.items()):
            number = next((number for number in queue if number not in taken), None)
            if number is None or (out[index] and sizes[number] > room[index]):
                del queues[index]
                continue
            taken.add(number)
            room[index] -= sizes[number]
            out[index].append(number)
    return out


def in_turns(groups: Iterable[Iterable[int]]) -> list[int]:
    """几组轮流取，每组里照原来的先后，重复的只留第一次。"""
    queues = [queue for group in groups if (queue := list(group))]
    out: dict[int, None] = {}
    while queues:
        for queue in queues:
            out.setdefault(queue.pop(0))
        queues = [queue for queue in queues if queue]
    return list(out)


def ranked(
    readings: Iterable[dict[int, str]], by_number: dict[int, dict], *, by_author: bool = False,
    meant: dict[int, str] | None = None,
) -> list[int]:
    """挑出来的排成一队：几批轮流取（一批是一段时间，前后都有）；找几位作者的分歧时按作者轮流取。

    meant 是哪一条为哪一样挑的（steps）：几样轮流取，放不下的时候每一样都去掉后面的，不会整样没有。
    """
    order = in_turns(readings)
    if meant:
        by_step: dict[str, list[int]] = {}
        for number in order:
            by_step.setdefault(meant.get(number, ""), []).append(number)
        return in_turns(by_step.values())
    if by_author:
        authors: dict[str, list[int]] = {}
        for number in order:
            authors.setdefault(by_number[number].get("author") or "", []).append(number)
        order = in_turns(authors.values())
    return order
