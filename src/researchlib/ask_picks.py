"""分批读资料时每批交回两份东西（ask_style.PICK）：最该读的几条，和写文章用得上的事实。这里认出来、排先后，
再拼成写文章那一步的材料。

二百多段资料，写文章的那一步读不完，也用不着读完。以前给它的是各批摘录加引得最多的几段，摘录里全是数字和日期，
写出来就是流水账（docs/llm.md「写法怎么定的」）。现在挑出来的几条整段给，前后文补长，事实只占最后几千字，
一共不超过 ask.WRITE_CHARS。

纯文字，不连库、不调模型。
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass

# 每批最多挑几条、记几件事，写进 PICK。六七批挑出三四十条，放不下时排在后面的去掉。
PICKS = 6
FACTS = 10
# 写文章那一步的地方怎么分：事实最多占两成；剩下的一半给挑出来的几条，一半给它们的前后文。
FACT_SHARE = 0.2
BODY_SHARE = 0.5
# 挑出来的不到这么多条，再拿事实里引得最多的补上。
ENOUGH = 8
# 一条资料的题头（编号、标题、作者、日期）和「它讲清楚了」那一行大约占多少字。
HEAD_CHARS = 120

NOTHING = "无"

_REF = re.compile(r"[\[【](\d{1,3})[\]】]")
_BULLET = re.compile(r"^(?:[-*•·]|\d{1,2}[.、)）])\s*")
_MARKUP = re.compile(r"[#*「」【】\s]")
_EDGE = " 。；;：:，,"


@dataclass(frozen=True)
class Reading:
    """一批读完交回来的：picks 是（编号，它讲清楚了什么），最该读的在前；facts 一行一件事，带编号。"""

    picks: tuple[tuple[int, str], ...] = ()
    facts: tuple[str, ...] = ()


def _section(line: str) -> str:
    """这一行是不是「该读的」「用得上的事实」那两行题头。"""
    text = _MARKUP.sub("", line).strip(_EDGE)
    if _REF.search(line) or len(text) > 14:
        return ""
    if "该读的" in text:
        return "picks"
    return "facts" if "事实" in text else ""


def _leading(body: str) -> list[int]:
    """行首连着写的几个编号：「[12][13] 两条接着讲……」。"""
    numbers = []
    while found := _REF.match(body):
        numbers.append(int(found[1]))
        body = body[found.end():].lstrip(_EDGE + "、")
    return numbers


def parse(text: str, allowed: Iterable[int]) -> Reading | None:
    """认不出一条带编号的内容（没标出处、编号全错）是 None，当这一批没读到；答「无」的是空的 Reading。

    题头漏写了也认：编号在行首的是挑出来的，在行尾的是事实。
    """
    text = (text or "").strip()
    if text.lstrip("「 ").startswith(NOTHING) and len(text) < 60 and not _REF.search(text):
        return Reading()
    numbers = set(allowed)
    section = ""
    picks: dict[int, str] = {}
    facts: dict[str, None] = {}
    for line in text.split("\n"):
        line = line.replace("**", "").strip()
        if not line:
            continue
        if named := _section(line):
            section = named
            continue
        body = _BULLET.sub("", line, count=1)
        refs = [int(number) for number in _REF.findall(body)]
        leading = _leading(body)
        if section == "picks" or (not section and leading):
            why = _REF.sub("", body).strip(_EDGE)
            for number in leading or refs:
                if number in numbers:
                    picks.setdefault(number, why)
        elif refs and numbers.issuperset(refs):
            facts.setdefault(f"- {body}")
    if not picks and not facts:
        return None
    return Reading(tuple(picks.items()), tuple(facts))


def checked(text: str, batch: list[dict]) -> str | None:
    """ask._read_batches 用：只留编号在这一批里的几行；「无」是读了没有相关的，None 是没读到。"""
    reading = parse(text, (item["n"] for item in batch))
    if reading is None:
        return None
    if not (reading.picks or reading.facts):
        return NOTHING
    lines = ["该读的", *(f"[{number}] {why}".strip() for number, why in reading.picks)] if reading.picks else []
    if reading.facts:
        lines += ["用得上的事实", *reading.facts]
    return "\n".join(lines)


def in_turns(groups: Iterable[list[int]]) -> list[int]:
    """几组轮流取，每组里照原来的先后，重复的只留第一次。"""
    queues = [list(group) for group in groups if group]
    out: dict[int, None] = {}
    while queues:
        for queue in queues:
            out.setdefault(queue.pop(0))
        queues = [queue for queue in queues if queue]
    return list(out)


def ranked(readings: list[Reading], by_number: dict[int, dict], *, by_author: bool = False) -> list[int]:
    """挑出来的排成一队：几批轮流取（一批是一段时间，前后都有）；写几位作者的分歧时按作者轮流取。"""
    order = in_turns([number for number, _why in reading.picks if number in by_number] for reading in readings)
    if by_author:
        authors: dict[str, list[int]] = {}
        for number in order:
            authors.setdefault(by_number[number].get("author") or "", []).append(number)
        order = in_turns(authors.values())
    if len(order) < ENOUGH:
        times = Counter(int(number) for reading in readings for line in reading.facts for number in _REF.findall(line))
        order += [number for number, _count in times.most_common() if number in by_number and number not in order]
        order = order[:ENOUGH]
    return order


def _facts(readings: list[Reading], room: int) -> list[str]:
    """几批的事实轮流取，放不下时每批都留下前面几件；摆出来时一批的还在一起，读得出时间先后。"""
    rows = [list(reading.facts) for reading in readings]
    kept: set[str] = set()
    for index in range(max(map(len, rows), default=0)):
        for row in rows:
            if index < len(row) and row[index] not in kept and len(row[index]) < room:
                kept.add(row[index])
                room -= len(row[index]) + 1
    return [line for line in dict.fromkeys(line for row in rows for line in row) if line in kept]


def dossier(
    notes: list[str | None],
    passages: list[dict],
    room: int,
    *,
    show: Callable[[list[dict]], str],
    widen: Callable[[list[dict], int], None],
    by_author: bool = False,
) -> tuple[str, dict]:
    """写文章那一步的材料，不超过 room 个字；另交回挑了几条、放进去的是哪几条、几件事实，记进 stats.picks。

    show 把几条资料排成给模型看的样子；widen 把这几条的前后文换成更长的，一共不超过给的字数，排在前面的先补。
    公司自己的利润表（ask_books）不用挑，一定放进去，也不补前后文。
    """
    by_number = {int(item["n"]): item for item in passages}
    readings = [reading for note in notes if note and (reading := parse(note, by_number))]
    facts = _facts(readings, int(room * FACT_SHARE))
    tail = ""
    if facts:
        tail = "\n\n下面几行是从别的资料里记下的事实，原文没有附上，用到时照编号标出处：\n" + "\n".join(facts)
    lead = "\n\n资料很多，已经挑过一遍。下面几条讲得最透，附上全文，每条后面写着它讲清楚了什么：\n\n"
    books = [item for item in passages if item.get("books")]
    left = room - len(tail) - len(lead) - sum(len(item["text"]) + HEAD_CHARS for item in books)
    reasons = {number: why for reading in readings for number, why in reading.picks}
    order = [n for n in ranked(readings, by_number, by_author=by_author) if not by_number[n].get("books")]
    chosen: list[dict] = []
    used = 0
    for number in order:
        cost = len(by_number[number]["text"]) + HEAD_CHARS
        if used + cost <= left * BODY_SHARE or (not chosen and cost <= left):
            used += cost
            chosen.append(by_number[number])
    counts = {"picked": len(order), "given": [item["n"] for item in chosen], "facts": len(facts)}
    if books:
        counts["books"] = [item["n"] for item in books]
    if chosen:
        widen(chosen, left - used)
    elif not books:
        return tail or "\n\n资料：\n（没有可用的资料）", counts
    blocks = []
    for item in sorted([*chosen, *books], key=lambda item: item["n"]):
        why = reasons.get(int(item["n"]))
        blocks.append(show([item]) + (f"\n（它讲清楚了：{why[:60]}）" if why else ""))
    return lead + "\n\n".join(blocks) + tail, counts
