"""写完以后，由模型拿原文把整篇逐句对一遍，只改对不上的那几句。

规则核对（ask_quotes.review）看得出数字、原话、式子，看不出谁对谁、谁比谁大、有没有把「可能」写成定论。12-23 用真的
DeepSeek 写了六篇逐句对原文，三篇各错一处：2021 年 2 月写的「上季度」成了「2021 年四季度」，8 月的市值写成 11 月的，
「ChatGPT 对 Meta 的威胁比对谷歌大」写成「ChatGPT 的威胁比谷歌大」。从头改的那一步（ask_style.EDIT）要管的事太多，
没有看出来，所以另问一次，只管对不对。

给它的是整篇，每句前面写着编号，规则挑出来的写在那一句后面；它只交回要改的几句。交回来的一句一句放回去，
丢了原话、添了对不上的数的不用。改了哪几句、为什么，记在 stats.verify。

规则只比字面，也会冤枉人：12-23 写泡泡玛特那篇，「每收 100 元剩 32 元毛利」和资料里的「毛利率 32.4%」是一回事，规则说
找不到，模型照着改，一句好懂的话成了一串指标。所以数字、作者、日期这几样（issue["doubt"]），让模型对着资料看，真对不上
才改；它说对得上的（settled），后面按规则改的那一步和列给读者看的都不再提。式子算错、写法不合要求的，规则说了算。

出处标错了一条的，它会把对的话删掉：同一篇里「2018 年停止合作」标在第 86 条，写着这件事的是第 90 条，它没见过那一条，
就把这半句删了。所以一句里有几个字标着的资料没写、别的一条写着，就把那一条也附上，句子后面写「也看第 90 条」。

一篇引到三四十条资料，四到六万字。以前一次最多给 4 万字，资料照时间排，最近的十几条正好截掉，等于没核（回答 73 引到
47 条，少给了 14 条）。现在引得多的分几份同时对（parts），每份都看得到整篇，只对自己那几段。
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from itertools import groupby

from researchlib import ask_quotes
from researchlib.ask_quotes import FIXED_HEADING, HEADING, NEXT_HEADING, VERDICT

# 交回来的句子可能把编号、写在后面的毛病一起抄了。毛病里自己也有括号，一直去到句末。
_LABEL = re.compile(r"^\s*<\d{1,3}>\s*|（也看第 \d+ 条）|（程序(?:查到|要求)：.*$")


def numbered(answer: str, issues: list[dict], evidence: ask_quotes.Evidence) -> tuple[str, list[dict]]:
    """整篇每句前面写上编号。返回 (编了号的整篇, 各句在哪里)，后一样和 ask_quotes.review 的毛病同一个样子，
    另有 also：这句的根据可能在哪一条没标的资料里，没有是 None。

    小标题只有规则挑出毛病的才编号；读者自己的那几行、「改过的说法」「接着问」不编号，也就不改。
    规则拿不准的写「程序查到」，由模型对着资料判断；说了算的写「程序要求」，照着改。
    """
    flagged = {(issue["line"], issue["start"]): issue for issue in issues}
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
        whole = bool(heading or ask_quotes.is_row(line))
        spans = [(0, len(line))] if whole else ask_quotes.sentences(line)
        pieces = []
        for start, end in spans:
            issue = flagged.get((at, start), {})
            doubt = issue.get("doubt", [])
            # 自己和后面都没标出处的是承接的话；表格一行里几格各有出处，不猜。
            also = evidence.elsewhere(ask_quotes.plain(line[start:end]), ask_quotes.cited(line)) if (
                not whole and ask_quotes.cited(line[start:])
            ) else None
            units.append({
                "line": at, "start": start, "end": end, "sentence": line[start:end], "doubt": doubt, "also": also,
            })
            certain = [problem for problem in issue.get("problems", []) if problem not in doubt]
            told = "".join(
                f"（程序{verb}：{'；'.join(problems)}）"
                for verb, problems in (("查到", doubt), ("要求", certain)) if problems
            )
            look = f"（也看第 {also} 条）" if also is not None else ""
            pieces.append(f"<{len(units)}> {line[start:end].strip()}{look}{told}")
        out.append(" ".join(pieces))
    return "\n".join(out), units


def parts(units: list[dict], sizes: Mapping[int, int], most: int) -> list[tuple[range, set[int]]]:
    """一次对不完的分几份，每份附上的资料加起来不超过 most 字，一段话不拆开；最后剩一小份的并进前一份。
    sizes 是每条资料多少字。返回 [(第几句到第几句, 要附上的资料)]。
    """
    def chars(refs: set[int]) -> int:
        return sum(sizes[n] for n in refs)

    found: list[tuple[range, set[int]]] = []
    first, refs = 1, set()
    for _line, group in groupby(enumerate(units, start=1), key=lambda pair: pair[1]["line"]):
        told = list(group)
        need = {n for _number, unit in told for n in (*ask_quotes.cited(unit["sentence"]), unit["also"]) if n in sizes}
        if refs and chars(refs | need) > most:
            found.append((range(first, told[0][0]), refs))
            first, refs = told[0][0], set()
        refs = refs | need
    if found and chars(refs) < most / 3:
        among, before = found.pop()
        first, refs = among[0], before | refs
    return [*found, (range(first, len(units) + 1), refs)] if units else []


def parse(text: str, count: int) -> tuple[dict[int, tuple[str, str]], dict[int, str]] | None:
    """模型交回来的：({编号: (改好的整句, 哪里不对)}, {编号: 规则挑错了、其实对得上，资料原来怎么写的})。

    不是 JSON 是 None，没有要改的两样都是空的。
    """
    data = ask_quotes.reply_object(text)
    if data is None:
        return None
    fixes: dict[int, tuple[str, str]] = {}
    fine: dict[int, str] = {}
    for key, value in data.items():
        if not str(key).isdigit() or not 1 <= int(key) <= count:
            continue
        told = value if isinstance(value, dict) else {"改": value}
        fixed, match = told.get("改"), told.get("对得上")
        if isinstance(match, str) and match.strip():
            fine[int(key)] = match.strip()
        if isinstance(fixed, str):
            clean = _LABEL.sub("", ask_quotes.normalize(fixed)).strip().replace("\n", " ")
            fixes[int(key)] = (clean, str(told.get("错") or "").strip())
    return fixes, fine


def settled(units: list[dict], fixes: dict[int, tuple[str, str]], fine: dict[int, str]) -> tuple[set[str], list[dict]]:
    """规则挑了出来、模型对着资料说对得上的几句。返回 (这几句去掉标记的字, 记下来的 [{"sentence", "doubt", "why"}])。"""
    texts: set[str] = set()
    log: list[dict] = []
    for index, why in sorted(fine.items()):
        unit = units[index - 1]
        if not unit["doubt"]:
            continue
        # 同一句还改了别的地方的，改好的那一句也算。
        texts |= {ask_quotes.plain(text).strip() for text in (unit["sentence"], fixes.get(index, ("", ""))[0]) if text}
        sentence = ask_quotes.numbered(unit["sentence"]).strip()
        log.append({"sentence": sentence[:300], "doubt": unit["doubt"], "why": why[:200]})
    return texts, log


def unsettled(issues: list[dict], texts: set[str]) -> list[dict]:
    """去掉模型说对得上的（settled 的第一样），剩下要管的几句。"""
    left: list[dict] = []
    for issue in issues:
        if issue["doubt"] and ask_quotes.plain(issue["sentence"]).strip() in texts:
            kept = {key: [p for p in issue[key] if p not in issue["doubt"]] for key in ("problems", "wrong")}
            issue = {**issue, **kept, "doubt": []}
        if issue["problems"]:
            left.append(issue)
    return left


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
    *, given: str = "", evidence: ask_quotes.Evidence | None = None,
) -> tuple[str, list[dict]]:
    """改好的句子一句一句放回去，从后往前放，前面的位置不变。放回去以后规则挑出来的毛病变多了的不用。

    返回 (回答, 改了的几句)，每句 {"was", "now", "why"}。
    """
    if not fixes:
        return answer, []
    names, evidence = list(authors), evidence or ask_quotes.Evidence(passages)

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
