"""写好的一页对着全库核：每一句都去找库里别处讲同一件事的段落，一起交给模型看。

逐块写、逐块核（report.verify）只看引到的那几段。作者自己算错的数、只写了开头的官司、旧文章里的情形，引到的那一段确实那么
说，都放过去了：2027-01-02 手工查出 42 处，一处也没拦住。能证明它错的那一段多半就在库里，写的时候没看见。

一句话找五样：引的那一段前后挨着的、这家公司的财报和公告、写着同一年的财报、比引的资料新的、别的作者讲的，按意思近不近挑（``finder``）。模型报出来的，
程序先核引语、编号和数，再让模型复核一遍改得对不对，两关都过了才换；程序没核过的，复核时有一次机会改好。写新页面时最后做一遍；已经摆着的用
research-company-page --check。
"""

from __future__ import annotations

import ast
import copy
import operator
import re
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta

from researchlib.citecheck import _evidence_numbers, unmatched_numbers
from researchlib.company_page import prompts, store
from researchlib.company_report import write as report
from researchlib.company_report.material import block
from researchlib.llm import REFUSED, LLMError, first_json_object

TOGETHER = 8  # 一次最多核几句。一段不拆开
RECHECK_TOGETHER = 10
CLIP = 1100  # 引的那一段给这么多字
ASIDE = 520  # 别处找来的，只给讲得最像的那一截
RECENT = timedelta(days=730)  # 这么近的资料，情形没变就不补年份
# 一句话：引号里的句号不算完。
SENTENCE = re.compile(r"(?:「[^」]*+」|[^。！？；「])++(?:[。！？；](?:\u2060?\[\d{1,4}\])*+|$)")
REF = re.compile(r"\[(\d{1,4})\]")
YEAR = re.compile(r"(?:19|20)\d\d")
Key = tuple[int, int]


@dataclass
class Sentence:
    """页面上的一句。at 是第几段，cited 是它引的、near 是别处找来的资料编号。"""

    at: int
    text: str
    cited: list[int]
    near: list[int] = field(default_factory=list)

    @property
    def bare(self) -> str:
        return REF.sub("", self.text)


# (几句话, 每句引的是哪几篇哪几块、最近一份的日期) → 每句找来的几段。
Finder = Callable[[Sequence[str], Sequence[tuple[set[Key], str]]], list[list[dict]]]


def slots(body: Mapping) -> Iterator[tuple[list[str], int]]:
    """store.paragraphs 说的每一段放在哪个列表的第几个，改的时候原地换。"""
    lists = [body.get("lead") or []]
    for section in body.get("sections") or []:
        if section["kind"] == "blocks":
            lists += [part["paras"] for item in section["items"] for part in item["parts"]]
        elif section["kind"] == "voices":
            lists += [item["paras"] for item in section["items"]]
        elif section["kind"] == "years":
            lists += [note["paras"] for note in section["notes"]]
    for paras in lists:
        for at in range(len(paras)):
            yield paras, at


class Numbered:
    """资料编号：同一篇的同一块一个号。"""

    def __init__(self) -> None:
        self.items: dict[int, dict] = {}
        self.url: dict[int, str] = {}
        self._of: dict[str, int] = {}

    def add(self, url: str, item: Mapping) -> int:
        if url not in self._of:
            number = len(self._of) + 1
            self._of[url], self.url[number], self.items[number] = number, url, {**item, "n": number}
        return self._of[url]

    def found(self, item: Mapping) -> int | None:
        """从库里找来的一段的编号。文章重切过，页面上同一个地址指的是别的段落时没有编号，不用它。"""
        number = self.add(f"/articles/{item['article_id']}?chunk={item['ord']}", item)
        return number if self.items[number]["ord"] == item["ord"] else None

    def linked(self, text: str) -> str:
        """编号换回页面上的链接。"""
        return REF.sub(lambda m: f"[]({self.url[int(m[1])]})" if int(m[1]) in self.url else m[0], text)


def mark(text: str, sources: Mapping[str, dict], numbered: Numbered) -> str:
    """页面上的链接换成 [编号]，不认识的留着。"""
    return store.LINK.sub(
        lambda m: f"{m[1]}[{numbered.add(m[2], sources[m[2]])}]" if m[2] in sources else m[0], text)


def sentences(text: str, at: int) -> list[Sentence]:
    found = []
    for one in SENTENCE.findall(text):
        if cited := [int(n) for n in REF.findall(one)]:
            found.append(Sentence(at, one.strip(), cited))
    return found


def check(
    ask: Callable[..., str], name: str, body: Mapping, sources: Mapping[str, dict], find: Finder, *,
    today: date, table: str = "",
) -> dict:
    """核好、改好的一份。返回 {"body", "asked", "applied", "refused"}。sources 是正文里的地址 → 引的那一段。"""
    body = copy.deepcopy(dict(body))
    numbered = Numbered()
    places = list(slots(body))
    texts = [mark(paras[at], sources, numbered) for paras, at in places]
    untouched = list(texts)
    every = [one for at, text in enumerate(texts) for one in sentences(text, at)]
    for one, found in zip(every, find([one.bare for one in every], [_about(one, numbered.items) for one in every]),
                          strict=True):
        one.near = [number for item in found if (number := numbered.found(item)) is not None]
    fixes = [fix for fixes in report._parallel(
        lambda part: _look(ask, name, part, texts, numbered.items, today, table), batches(every)) for fix in fixes]
    sound = [fix for fix in fixes if not fix.get("refused")]
    parts = [sound[at:at + RECHECK_TOGETHER] for at in range(0, len(sound), RECHECK_TOGETHER)]
    report._parallel(lambda part: _again(ask, name, part, texts, numbered.items, today, table), parts)
    applied, refused = [], []
    for fix in fixes:
        at = fix.pop("at")
        fix.pop("near")
        if not fix.get("refused") and fix["old"] not in texts[at]:
            fix["refused"] = "这一句已经换过了"
        if fix.get("refused"):
            refused.append(fix)
            continue
        texts[at] = texts[at].replace(fix["old"], fix["new"], 1).strip()
        applied.append(fix)
    for (paras, at), text, first in zip(places, texts, untouched, strict=True):
        if text != first:
            paras[at] = _spaced(numbered.linked(text))
    return {"body": body, "asked": len(every), "applied": applied, "refused": refused}


def _about(one: Sentence, items: Mapping[int, dict]) -> tuple[set[Key], str]:
    cited = [items[n] for n in one.cited if n in items]
    return {(item["article_id"], item["ord"]) for item in cited}, max((item["date"] for item in cited), default="")


def batches(every: Sequence[Sentence]) -> list[list[Sentence]]:
    """连着的几段一批，一段里的句子不拆开：前面写明了年份的，要一起看才知道。"""
    out: list[list[Sentence]] = []
    for at in dict.fromkeys(one.at for one in every):
        here = [one for one in every if one.at == at]
        if out and len(out[-1]) + len(here) <= TOGETHER:
            out[-1] += here
        else:
            out.append(here)
    return out


def _look(ask, name: str, part: list[Sentence], texts: list[str], items: Mapping[int, dict], today: date,
          table: str) -> list[dict]:
    lines: list[str] = []
    for number, one in enumerate(part, 1):
        if number == 1 or part[number - 2].at != one.at:
            lines.append(f"\n【一段】{REF.sub('', texts[one.at])}")
        lines.append(f"S{number}：{one.text}\n  另有：{_marks(one.near)}")
    try:
        reply = ask("check", [
            {"role": "system", "content": prompts.CROSSCHECK.format(name=name, today=today.isoformat())},
            {"role": "user", "content": "\n\n".join([
                "历年业绩表（照财报算的）\n" + (table or "没有"), "句子\n" + "\n".join(lines), _shown(part, items)])},
        ], json_object=True)
    except LLMError as exc:
        if REFUSED not in str(exc):
            raise
        # 接口不收里面某一段：对半拆开再问，只有一句的那一句不核。
        half = len(part) // 2
        return [fix for some in (part[:half], part[half:]) if half
                for fix in _look(ask, name, some, texts, items, today, table)]
    out = []
    for raw in _answers(reply):
        bad, number = raw.get("bad"), raw.get("s")
        if not isinstance(bad, Mapping) or type(number) is not int or not 1 <= number <= len(part):
            continue
        one = part[number - 1]
        fix = {"at": one.at, "old": one.text, "new": report.tidy(str(bad.get("new") or "")).strip(),
               "kind": str(bad.get("kind") or ""), "why": str(bad.get("why") or ""), "calc": str(bad.get("calc") or ""),
               "quote": str(bad.get("quote") or ""), "by": [n for n in bad.get("by") or [] if n in items],
               "cited": one.cited, "near": one.near}
        if refused := _pointless(fix, items, today):
            fix["refused"] = refused
        elif flaw := _unsound(fix, items, table, texts[one.at]):
            fix["flaw"] = flaw
        out.append(fix)
    return out


def _again(ask, name: str, part: list[dict], texts: list[str], items: Mapping[int, dict], today: date,
           table: str) -> None:
    """复核一遍：不该换的记上 refused，没改好的换成复核时写的。"""
    lines, used = [], []
    near: dict[int, list[str]] = {}
    for number, fix in enumerate(part, 1):
        used += [*fix["cited"], *fix["by"], *map(int, REF.findall(fix["new"]))]
        for n in fix["near"]:
            near.setdefault(n, []).append(REF.sub("", fix["old"]))
        lines.append("\n".join([
            f"S{number}", f"  所在的一段：{REF.sub('', texts[fix['at']])}", f"  原句：{fix['old']}",
            f"  改成：{fix['new']}",
            f"  毛病：{fix['kind']}。{fix['why']}", f"  凭这一句：「{fix['quote']}」{_marks(fix['by'])}",
            *([f"  程序没核过：{fix['flaw']}"] if fix.get("flaw") else [])]))
    whole = [_clipped(items[n], CLIP) for n in dict.fromkeys(used) if n in items]
    shown = "资料\n\n" + "\n\n".join(block(one, context=False) for one in [
        *whole, *(_clipped(items[n], ASIDE, said) for n, said in near.items() if n not in used)])
    try:
        reply = ask("recheck", [
            {"role": "system", "content": prompts.RECHECK.format(name=name, today=today.isoformat())},
            {"role": "user", "content": "\n\n".join([
                "历年业绩表（照财报算的）\n" + (table or "没有"), "要改的\n\n" + "\n\n".join(lines), shown])},
        ], json_object=True)
    except LLMError as exc:
        if REFUSED not in str(exc):
            raise
        reply = ""
    said = {raw.get("s"): raw for raw in _answers(reply)}
    missed = []
    for number, fix in enumerate(part, 1):
        raw = said.get(number)
        if raw is None:
            missed.append(fix)
            continue
        if raw.get("ok") is not True:
            fix["refused"] = "复核不换：" + str(raw.get("why") or "没有说为什么")
            continue
        better = report.tidy(str(raw.get("new") or "")).strip()
        tried = {**fix, "new": better or fix["new"], "calc": str(raw.get("calc") or fix["calc"]),
                 "quote": str(raw.get("quote") or fix["quote"])}
        if wrong := _unsound(tried, items, table, texts[fix["at"]]):
            fix["refused"] = wrong  # 复核嫌第一稿没改好、自己又写不对的，也不退回第一稿
        else:
            fix.update(new=tried["new"], calc=tried["calc"], quote=tried["quote"])
    if len(part) == 1 and missed:
        part[0]["refused"] = "复核没有答"
    elif missed:
        # 整批没答（接口不收里面某一段、交回来的不成样子）或者漏了几处：拆小了再问。
        half = (len(missed) + 1) // 2
        for some in (missed[:half], missed[half:]):
            if some:
                _again(ask, name, some, texts, items, today, table)


def _marks(numbers: Iterable[int]) -> str:
    return "".join(f"[{n}]" for n in numbers)


def _answers(reply: str) -> list[dict]:
    try:
        data = first_json_object(reply)
    except ValueError:
        return []
    found = data.get("all") if isinstance(data, dict) else None
    return [one for one in found if isinstance(one, dict)] if isinstance(found, list) else []


def _shown(part: list[Sentence], items: Mapping[int, dict]) -> str:
    """这几句引的和找来的资料。引的整段给，别处找来的只给最像的一截。"""
    cited = dict.fromkeys(n for one in part for n in one.cited if n in items)
    near: dict[int, list[str]] = {}
    for one in part:
        for n in one.near:
            if n not in cited:
                near.setdefault(n, []).append(one.bare)
    shown = [_clipped(items[n], CLIP) for n in cited]
    shown += [_clipped(items[n], ASIDE, said) for n, said in near.items()]
    return "资料\n\n" + "\n\n".join(block(one, context=False) for one in shown)


def _clipped(item: Mapping, most: int, said: Iterable[str] = ()) -> dict:
    """太长的只留一截：和 said 这几句用字最像的那几行，前后连着。"""
    text = item["text"]
    if len(text) <= most:
        return dict(item)
    pairs = {one[at:at + 2] for one in said for at in range(len(one) - 1)}
    lines = [one for one in re.split(r"(?<=[。！？；\n])", text) if one.strip()]
    worth = [sum(line[at:at + 2] in pairs for at in range(len(line) - 1)) for line in lines]
    best, chosen = -1, text[:most]
    for first in range(len(lines)):
        size = score = 0
        last = first
        while last < len(lines) and (size + len(lines[last]) <= most or last == first):
            size, score, last = size + len(lines[last]), score + worth[last], last + 1
        if score > best:
            best, chosen = score, "".join(lines[first:last])[:most]
    return {**item, "text": chosen}


def _squash(text: str) -> str:
    return re.sub(r"[\s「」“”\"'‘’]", "", text)


def _pointless(fix: Mapping, items: Mapping[int, dict], today: date) -> str:
    """说情形变了、又拿不出更新的资料，引的还是近两年的：只会补一个年份，满页都是「2025 年认为」。"""
    if fix["kind"] != "情形变了":
        return ""
    newest = max((items[n]["date"] for n in fix["cited"] if n in items), default="")
    proof = {*fix["by"], *map(int, REF.findall(fix["new"]))}
    if newest < (today - RECENT).isoformat() or any(items[n]["date"] > newest for n in proof if n in items):
        return ""
    return "资料还近，也没有更新的说它变了"


def _unsound(fix: Mapping, items: Mapping[int, dict], table: str, paragraph: str) -> str:
    """改好的一句哪里站不住，不采用；没毛病是空的。"""
    new, old = fix["new"], fix["old"]
    numbers = [int(n) for n in REF.findall(new)]
    if not new or not numbers or any(n not in items for n in numbers):
        return "没标出处，或者编号不在资料里"
    if REF.sub("", new) == REF.sub("", old):
        return "没有改"
    used = [items[n] for n in dict.fromkeys([*numbers, *fix["cited"], *fix["by"]]) if n in items]
    proof = "\n".join([table, paragraph, *(one["text"] for one in used)])
    if _squash(fix["quote"]) not in _squash(proof):
        return "引的那一句资料里找不到"
    evidence = "\n".join([proof, *(f"{one['date']}\n{one.get('title') or ''}" for one in used)])
    bare = REF.sub("", new)
    # 新写上去的年份，要在标的、凭的那几段里：同一段别的句子、业绩表里有这一年不算。
    told = "\n".join(f"{one['date']}\n{one.get('title') or ''}\n{one['text']}" for one in used)
    had = set(YEAR.findall(old))
    if lost := [year for year in YEAR.findall(bare) if year not in (evidence if year in had else told)]:
        return f"年份在出处里找不到：{'、'.join(lost)}"
    known = _evidence_numbers(evidence)
    lost = unmatched_numbers(bare, known)
    made = worked_out(fix["calc"], evidence) if lost else []
    if [one for one in lost if not any(abs(float(one.value) - value * size) <= 0.006 * abs(value * size)
                                       for value in made for size in (1, 100, 1e4, 1e6, 1e8))]:
        return "有数在出处里找不到，也没写怎么算的"
    return ""


_OPERATORS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
              ast.Pow: operator.pow}


def worked_out(calc: str, evidence: str) -> list[float]:
    """算式的得数：程序自己算一遍，里面的数都要在资料里，和写的得数也要对得上。"""
    out = []
    plain = evidence.replace(",", "")
    for one in re.split(r"[；;\n]", calc.replace(",", "").replace("×", "*").replace("÷", "/").replace("%", "/100")):
        left, _, right = one.partition("=")
        if not right or len(left) > 120:
            continue
        operands = [float(n) for n in re.findall(r"\d+(?:\.\d+)?", left)]
        if any(n > 31 and n != 100 and not re.search(rf"(?<![\d.]){re.escape(f'{n:g}')}0*(?!\d)", plain)
               for n in operands):
            continue
        try:
            value = _value(ast.parse(left.strip().replace("^", "**"), mode="eval").body)
            told = _value(ast.parse(right.strip().replace("^", "**"), mode="eval").body)
        except (ValueError, SyntaxError, ZeroDivisionError, OverflowError, TypeError):
            continue
        if abs(value - told) <= 0.02 * abs(value) + 1e-9:
            out.append(value)
    return out


def _value(node: ast.AST) -> float:
    if isinstance(node, ast.Constant) and isinstance(node.value, int | float):
        return float(node.value)
    if isinstance(node, ast.BinOp) and type(node.op) in _OPERATORS:
        left, right = _value(node.left), _value(node.right)
        if isinstance(node.op, ast.Pow) and (abs(right) > 50 or left < 0):
            raise ValueError("不算这种")
        return float(_OPERATORS[type(node.op)](left, right))
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return -_value(node.operand)
    raise ValueError("不是算式")


def _spaced(text: str) -> str:
    from researchlib.company_page.write import spaced

    return spaced(text)
