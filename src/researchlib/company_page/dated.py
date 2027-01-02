"""旧文章里的情形被写成现在的：查出来，照新资料改，查不到新的补上年份。

2027-01-02 在 MiniMax 那一页看到的：把线性注意力写成现在的优势，其实两个月后的 M2 已经改回全注意力。逐句核（verify）只对
着引到的那几段看，旧文章确实这么说，所以放过去了。

程序先挑：一句话引的全是一年以前的资料，句子里又没写年份。再连同近一年的资料交给模型判断。写新页面时最后做一遍；已经摆着的
页面用 research-company-page --redate。
"""

from __future__ import annotations

import copy
import re
from collections.abc import Callable, Iterator, Mapping
from datetime import date, timedelta

from researchlib.citecheck import _evidence_numbers, unmatched_numbers
from researchlib.company_page import prompts, store
from researchlib.company_report import write as report
from researchlib.company_report.material import block

# 一年以前的，新资料讲了不一样的才改；两年以前的，会变的事查不到新情况也要补上年份。
OLD_DAYS, ANCIENT_DAYS = 365, 730
# 给模型看的近一年资料，新的在前，最多这么多字。
RECENT_CHARS = 60_000
# 写了年份、或者摆明在讲从前的，读者不会当成现在。
_TIMED = re.compile(r"(?:19|20)\d\d|当时|当年|起初|早期|创业初|上市前|后来")
_SENTENCE = re.compile(r"[^。！？；]+(?:[。！？；](?:\u2060?\[\d{1,4}\])*|$)")
_REF = re.compile(r"\[(\d{1,4})\]")
_YEAR = re.compile(r"(?:19|20)\d\d")


def _slots(body: Mapping) -> Iterator[tuple[list[str], int]]:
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


def stale(text: str, items: Mapping[int, dict], before: str) -> list[str]:
    """一段里引的全是 before 以前的资料、又没写年份的句子。"""
    found = []
    for sentence in _SENTENCE.findall(text):
        dates = [items[int(n)]["date"] for n in _REF.findall(sentence) if int(n) in items]
        if dates and max(dates) < before and not _TIMED.search(_REF.sub("", sentence)):
            found.append(sentence.strip())
    return found


def refresh(
    ask: Callable[..., str], name: str, body: Mapping, sources: Mapping[str, dict], recent: list[dict],
    *, today: date, table: str = "",
) -> dict:
    """改好的一份。返回 {"body", "asked", "applied", "refused"}。

    sources 是正文里的地址 → 引的那一段（date、title、text……）；recent 是这家公司的资料，这里只用近一年的。
    """
    before = (today - timedelta(days=OLD_DAYS)).isoformat()
    body = copy.deepcopy(dict(body))
    items: dict[int, dict] = {}
    url_of: dict[int, str] = {}
    number_of: dict[str, int] = {}

    def add(url: str, item: Mapping) -> int:
        if url not in number_of:
            number = len(number_of) + 1
            number_of[url], url_of[number], items[number] = number, url, {**item, "n": number}
        return number_of[url]

    def numbered(match: re.Match) -> str:
        url = match[2]
        return f"{match[1]}[{add(url, sources[url])}]" if url in sources else match[0]

    slots = list(_slots(body))
    texts = [store.LINK.sub(numbered, paras[at]) for paras, at in slots]
    untouched = list(texts)
    ancient = (today - timedelta(days=ANCIENT_DAYS)).isoformat()
    asked = {at: found for at, text in enumerate(texts) if (found := stale(text, items, before))}
    nothing = {"body": body, "asked": 0, "applied": [], "refused": []}
    if not asked:
        return nothing
    old = sorted({int(n) for found in asked.values() for one in found for n in _REF.findall(one)} & set(items))
    flat = [one for found in asked.values() for one in found]
    groups = [("甲组", [one for one in flat if not stale(one, items, ancient)]),
              ("乙组", [one for one in flat if stale(one, items, ancient)])]
    used, fresh = 0, []
    for item in sorted(recent, key=lambda one: one["date"], reverse=True):
        if item["date"] < before or used + len(item["text"]) > RECENT_CHARS:
            continue
        used += len(item["text"])
        fresh.append(add(f"/articles/{item['article_id']}?chunk={item['ord']}", item))
    reply = ask(
        "redate",
        [{"role": "system", "content": prompts.REDATE.format(name=name, today=today.isoformat())},
         {"role": "user", "content": "\n\n".join([
             "这一页\n\n" + "\n\n".join(texts),
             *(f"{group}\n\n" + ("\n".join(f"- {one}" for one in ones) or "没有") for group, ones in groups),
             "这些句子引的旧资料\n\n" + "\n\n".join(block(items[n], context=False) for n in old),
             "近一年的资料\n\n" + "\n\n".join(block(items[n], context=False) for n in dict.fromkeys(fresh)),
             table])}],
        json_object=True)
    applied, refused = [], []
    for fix in report.parse_fixes(reply):
        at = next((at for at, text in enumerate(texts) if fix["old"] in text), None)
        new = report.tidy(fix["new"])
        why = "页面上没有这一句" if at is None else _wrong(fix["old"], new, texts[at], items, table)
        if why:
            refused.append({**fix, "refused": why})
            continue
        texts[at] = re.sub(r"[；，：]$", "。", texts[at].replace(fix["old"], new, 1).strip())
        applied.append({**fix, "new": new})

    def linked(match: re.Match) -> str:
        number = int(match[1])
        return f"[]({url_of[number]})" if number in url_of else match[0]

    for (paras, at), text, first in zip(slots, texts, untouched, strict=True):
        if text != first:
            paras[at] = _spaced(_REF.sub(linked, text))
    return {"body": body, "asked": sum(map(len, asked.values())), "applied": applied, "refused": refused}


def _spaced(text: str) -> str:
    from researchlib.company_page.write import spaced

    return spaced(text)


def _wrong(old: str, new: str, paragraph: str, items: Mapping[int, dict], table: str) -> str:
    """改好的一句哪里不对，不采用；没毛病是空的。"""
    if not new:
        return "" if len(paragraph.replace(old, "").strip()) >= 20 else "删了这一段就空了"
    numbers = [int(n) for n in _REF.findall(new)]
    if not numbers or any(n not in items for n in numbers):
        return "没标出处，或者编号不在资料里"
    cited = [items[n] for n in numbers]
    evidence = "\n".join([old, table, *(f"{one['date']}\n{one.get('title') or ''}\n{one['text']}" for one in cited)])
    bare = _REF.sub("", new)
    if lost := [year for year in _YEAR.findall(bare) if year not in evidence and year not in paragraph]:
        return f"年份在出处里找不到：{'、'.join(lost)}"
    if lost := unmatched_numbers(bare, _evidence_numbers(evidence)):
        return f"有 {len(lost)} 个数在出处里找不到"
    return ""
