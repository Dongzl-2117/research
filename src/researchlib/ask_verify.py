"""写完以后，由模型拿原文把整篇逐句对一遍，只改对不上的那几句。

规则核对（ask_quotes.review）看得出数字、原话、式子，看不出谁对谁、谁比谁大、有没有把「可能」写成定论。12-23 用真的
DeepSeek 写了六篇逐句对原文，三篇各错一处：2021 年 2 月写的「上季度」成了「2021 年四季度」，8 月的市值写成 11 月的，
「ChatGPT 对 Meta 的威胁比对谷歌大」写成「ChatGPT 的威胁比谷歌大」。从头改的那一步（ask_style.EDIT）要管的事太多，
没有看出来，所以另问一次，只管对不对。

给它的是整篇，每句前面写着编号，规则挑出来的毛病写在那一句后面；它只交回要改的几句。交回来的一句一句放回去，
丢了原话、添了对不上的数的不用。改了哪几句、为什么，记在 stats.verify。
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from researchlib import ask_quotes
from researchlib.ask_quotes import FIXED_HEADING, HEADING, NEXT_HEADING, VERDICT

# 交回来的句子可能把编号、写在后面的毛病一起抄了。毛病里自己也有括号，一直去到句末。
_LABEL = re.compile(r"^\s*<\d{1,3}>\s*|（程序查到：.*$")


def numbered(answer: str, issues: list[dict]) -> tuple[str, list[dict]]:
    """整篇每句前面写上编号。返回 (编了号的整篇, 各句在哪里)，后一样和 ask_quotes.review 的毛病同一个样子。

    小标题只有规则挑出毛病的才编号；读者自己的那几行、「改过的说法」「接着问」不编号，也就不改。
    """
    flagged = {(issue["line"], issue["start"]): issue["problems"] for issue in issues}
    units: list[dict] = []
    out: list[str] = []
    section = ""
    for at, line in enumerate(answer.split("\n")):
        heading = HEADING.match(line)
        if heading:
            section = heading[2]
        quiet = section in (NEXT_HEADING, FIXED_HEADING) or VERDICT.match(line) or ask_quotes.is_rule(line)
        if not line.strip() or quiet or (heading and (at, 0) not in flagged):
            out.append(line)
            continue
        spans = [(0, len(line))] if heading or ask_quotes.is_row(line) else ask_quotes.sentences(line)
        pieces = []
        for start, end in spans:
            problems = flagged.get((at, start), [])
            units.append({"line": at, "start": start, "end": end, "sentence": line[start:end], "problems": problems})
            told = f"（程序查到：{'；'.join(problems)}）" if problems else ""
            pieces.append(f"<{len(units)}> {line[start:end].strip()}{told}")
        out.append(" ".join(pieces))
    return "\n".join(out), units


def parse(text: str, count: int) -> dict[int, tuple[str, str]] | None:
    """模型交回来的 {编号: (改好的整句, 哪里不对)}。不是 JSON 是 None，没有要改的是空的。"""
    data = ask_quotes.reply_object(text)
    if data is None:
        return None
    found: dict[int, tuple[str, str]] = {}
    for key, value in data.items():
        if not str(key).isdigit() or not 1 <= int(key) <= count:
            continue
        fixed, why = (value.get("改"), value.get("错")) if isinstance(value, dict) else (value, "")
        if isinstance(fixed, str):
            clean = _LABEL.sub("", ask_quotes.normalize(fixed)).strip().replace("\n", " ")
            found[int(key)] = (clean, str(why or "").strip())
    return found


def _keeps(old: str, new: str) -> bool:
    """改好的这一句留住了原话和出处，长短也差不多。整句删掉的也行。"""
    if not new:
        return True
    before, after = ask_quotes.marks(old), ask_quotes.marks(new)
    if before and not after:
        return False
    if sum(bool(mark["say"]) for mark in after) < sum(bool(mark["say"]) for mark in before):
        return False
    return len(ask_quotes.plain(new)) <= 1.6 * len(ask_quotes.plain(old)) + 30


def apply(
    answer: str, units: list[dict], fixes: dict[int, tuple[str, str]], passages: list[dict], authors: Iterable[str],
    *, given: str = "",
) -> tuple[str, list[dict]]:
    """改好的句子一句一句放回去，从后往前放，前面的位置不变。放回去以后规则挑出来的毛病变多了的不用。

    返回 (回答, 改了的几句)，每句 {"was", "now", "why"}。
    """
    if not fixes:
        return answer, []
    names, evidence = list(authors), ask_quotes.Evidence(passages)

    def wrong(text: str) -> int:
        _text, issues = ask_quotes.review(text, passages, names, given=given, evidence=evidence)
        return sum(len(issue["wrong"]) for issue in issues)

    log: list[dict] = []
    left = wrong(answer)
    for index in sorted(fixes, reverse=True):
        new, why = fixes[index]
        old = units[index - 1]["sentence"].strip()
        if not _keeps(old, new):
            continue
        # 原话先换成库里的原字，不然多一个标点也算对不上。
        new, _counts = ask_quotes.settle(new, passages)
        changed, count = ask_quotes.apply_fixes(answer, units, {index: new})
        if not count or (after := wrong(changed)) > left:
            continue
        answer, left = changed, after
        log.append({"was": ask_quotes.numbered(old)[:300], "now": ask_quotes.numbered(new)[:300], "why": why[:200]})
    return answer, log[::-1]
