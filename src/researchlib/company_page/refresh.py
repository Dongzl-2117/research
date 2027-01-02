"""新资料进来以后，只改公司页上受影响的那几句。

从头写一家约 0.35 到 0.55 美元，大部分段落没变。这里分三步，钱只花在真有新东西的地方：

1. 筛（``sift``）：几家公司的新资料合成一次问，每段配上页面上讲得最像的几句（拿本机算的向量找，不花钱），问哪几段
   讲了页面上没有的。多数没有，到此为止。
2. 改（``amend``）：有新东西的公司，给整页（句子编了号）和那几段原文，交回改哪几句、接在哪句后面、另起哪一段。没提到的
   一个字不动。
3. 复核（``review``）：先由程序核数、核引语、核出处（``crosscheck.unsound``），再请模型对着原文看一遍改得对不对。两关都
   过了才换。

这个文件不连库。从库里取新资料在 news.py，存和记账在 cli.py。
"""

from __future__ import annotations

import copy
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from itertools import pairwise

from researchlib.company_page import prompts, store
from researchlib.company_page.crosscheck import REF, SENTENCE, Numbered, mark, unsound
from researchlib.company_page.write import spaced
from researchlib.company_report import write as report
from researchlib.company_report.material import block
from researchlib.llm import REFUSED, LLMError, first_json_object

# 筛的时候一次最多给多少字，每段配页面上几句。
SIFT_CHARS, NEAREST = 40_000, 8
# 一段常讲好几件事：拆成这么长的几截，各找各的最像的句子。整段一个向量，讲得少的那件事找不到它在页面上的那一句。
PIECE = 200
# 一份财报、一场电话会最多取几段。
PER_PAPER = 12
# 改的时候一次最多给多少字的新资料。再多的分几次，后一次看得见前一次改过的页面。
AMEND_CHARS = 40_000
# 另起一块要用到几段不同的资料、写多少字（和从头写时一样）。
LEAST_PASSAGES, LEAST_CHARS = 3, 300
# 精选文章最多几篇。
MOST_PICKS = 14
KINDS = ("换", "接", "段", "块", "作者", "精选")
# 「作者观点」最多摆几位。
MOST_VOICES = 6


@dataclass
class Line:
    """页面上的一句。slot 是第几段，label 是它在哪一块。"""

    slot: int
    label: str
    text: str


@dataclass
class Page:
    """排成一句一行的页面。places 是每一段在 body 里的位置，texts 是出处换成编号以后的每一段。"""

    body: dict
    numbered: Numbered
    places: list[tuple[list[str], int]]
    labels: list[str]
    texts: list[str]
    lines: list[Line] = field(default_factory=list)


def slots(body: Mapping) -> list[tuple[list[str], int, str]]:
    """每一段放在哪个列表的第几个，在哪一块。先后和 store.paragraphs 一样。"""
    lists = [(body.get("lead") or [], "开头")]
    for section in body.get("sections") or []:
        kind = section["kind"]
        if kind == "blocks":
            lists += [(part["paras"], f"{item['title']}{'／' + part['head'] if part.get('head') else ''}")
                      for item in section["items"] for part in item["parts"]]
        elif kind == "voices":
            lists += [(item["paras"], f"作者观点／{item['author']}") for item in section["items"]]
        elif kind == "years":
            lists += [(note["paras"], f"历年业绩／{note['head']}") for note in section["notes"]]
    return [(paras, at, label) for paras, label in lists for at in range(len(paras))]


def lay_out(body: Mapping, sources: Mapping[str, dict]) -> Page:
    """sources 是正文里的地址 → 引的那一段（store.passages）。"""
    body = copy.deepcopy(dict(body))
    numbered = Numbered()
    places, labels, texts = [], [], []
    for paras, at, label in slots(body):
        places.append((paras, at))
        labels.append(label)
        texts.append(mark(paras[at], sources, numbered))
    page = Page(body, numbered, places, labels, texts)
    page.lines = [Line(at, labels[at], one.strip()) for at, text in enumerate(texts)
                  for one in SENTENCE.findall(text) if one.strip()]
    return page


def bare(text: str) -> str:
    return REF.sub("", text).replace("\u2060", "")


# —— 一、筛 ——


@dataclass
class Asked:
    """拿去筛的一段：哪家公司的，页面上讲得最像的几句。"""

    company: str
    item: dict
    near: list[Line]


def nearest(items: Sequence[dict], lines: Sequence[Line], embed: Callable[[list[str]], list[list[float]]],
            most: int = NEAREST) -> list[tuple[float, list[Line]]]:
    """每段资料和页面上最像的一句有多近，连同最像的几句，照页面的先后排。embed 是本机的向量服务，不花钱。"""
    import numpy

    if not items or not lines:
        return [(0.0, []) for _ in items]

    def vectors(texts: list[str]):
        made = numpy.asarray([one for at in range(0, len(texts), 32) for one in embed(texts[at:at + 32])],
                             dtype="float32")
        return made / numpy.linalg.norm(made, axis=1, keepdims=True)

    cut = [_pieces(one["text"]) for one in items]
    near = vectors([piece for pieces in cut for piece in pieces]) @ vectors([bare(one.text) for one in lines]).T
    ends = numpy.cumsum([0, *map(len, cut)])
    close = [near[start:end].max(axis=0) for start, end in pairwise(ends)]
    return [(float(row.max()), [lines[at] for at in sorted((-row).argsort()[:most])]) for row in close]


def _pieces(text: str) -> list[str]:
    """照句子拆成 PIECE 字上下的几截。"""
    out = [""]
    for one in SENTENCE.findall(text):
        if out[-1] and len(out[-1]) + len(one) > PIECE:
            out.append("")
        out[-1] += one
    return [one for one in out if one.strip()] or [text]


def pair(company: str, items: Sequence[dict], lines: Sequence[Line], embed) -> list[Asked]:
    """拿去筛的几段。一份财报上百段，讲为什么变的和公告都要，别的只取和页面讲的事最近的 PER_PAPER 段。"""
    found = list(zip(items, nearest(items, lines, embed), strict=True))
    ranks: dict[int, int] = {}
    spare = set()
    for at, (item, _) in sorted(enumerate(found), key=lambda one: -one[1][1][0]):
        if item["official"] and not item.get("why") and not item.get("notice"):
            ranks[item["article_id"]] = ranks.get(item["article_id"], 0) + 1
            if ranks[item["article_id"]] > PER_PAPER:
                spare.add(at)
    return [Asked(company, item, near) for at, (item, (_, near)) in enumerate(found) if at not in spare]


def batches(asked: Sequence[Asked], limit: int = SIFT_CHARS) -> list[list[Asked]]:
    """同一家公司的挨着，凑满 limit 字一批。"""
    out: list[list[Asked]] = []
    size = 0
    for one in asked:
        chars = len(one.item["text"]) + sum(len(line.text) for line in one.near)
        if not out or size + chars > limit:
            out.append([])
            size = 0
        out[-1].append(one)
        size += chars
    return out


def sift(ask: Callable[..., str], asked: Sequence[Asked]) -> dict[int, dict]:
    """{第几段: {"kind"}}，只有讲了页面上没有的。"""
    found: dict[int, dict] = {}
    at = 0
    for part in batches(asked):
        shown, company = [], ""
        for number, one in enumerate(part, 1):
            if one.company != company:
                company = one.company
                shown.append(f"# {company}")
            heading = f"｜{one.item['heading']}" if one.item.get("heading") else ""
            about = f"（讲{one.item['why']}为什么变）" if one.item.get("why") else ""
            shown.append(f"N{number} {one.item['author']}｜{one.item['date']}｜《{one.item['title']}》{heading}{about}"
                         f"\n{one.item['text']}\n页面上：\n" + "\n".join(f"- {bare(line.text)}" for line in one.near))
        try:
            data = first_json_object(ask("sift", [{"role": "system", "content": prompts.SIFT},
                                                  {"role": "user", "content": "\n\n".join(shown)}], json_object=True))
        except (LLMError, ValueError) as exc:
            if isinstance(exc, LLMError) and REFUSED not in str(exc):
                raise
            # 接口不收里面某一段、交回来的读不成：对半拆开再问，只剩一段的那一段不管它。
            half = len(part) // 2
            if half:
                found |= {at + n: one for n, one in sift(ask, part[:half]).items()}
                found |= {at + half + n: one for n, one in sift(ask, part[half:]).items()}
            at += len(part)
            continue
        for raw in (data.get("new") or []) if isinstance(data, Mapping) else []:
            number = raw.get("n") if isinstance(raw, Mapping) else None
            if type(number) is int and 1 <= number <= len(part):
                found[at + number - 1] = {"kind": str(raw.get("kind") or "")}
        at += len(part)
    return found


# —— 二、改 ——


def amend(ask: Callable[..., str], name: str, page: Page, fresh: Sequence[dict], *, today: date, table: str = "",
          by_hand: Collection[str] = (), authors: Mapping[str, int] | None = None) -> dict:
    """照几段新资料改页面，改在 page 上。返回 {"applied", "refused", "left"}。

    fresh 是筛出来的几段（news 的样子）；by_hand 是手工和原文对过的句子；
    left 是模型说没用上的几段和为什么；authors 是写得够多、可以进「作者观点」的作者 → 几篇。"""
    applied, refused, left = [], [], []
    for part in _parts(fresh):
        numbers = {page.numbered.found(item): item for item in part}
        numbers.pop(None, None)
        ops, unused = _edits(ask, name, page, numbers, today, table, by_hand, authors or {})
        left += [{"article_id": numbers[n]["article_id"], "ord": numbers[n]["ord"], "why": why}
                 for n, why in unused.items() if n in numbers]
        for op in ops:
            if flaw := check(op, page, table):
                op["flaw"] = flaw
        kept = review(ask, name, page, ops, today, table)
        done, bad = put(page, kept)
        applied += done
        refused += [*(op for op in ops if op.get("refused") and op not in bad), *bad]
    return {"applied": applied, "refused": refused, "left": left}


def _parts(fresh: Sequence[dict]) -> list[list[dict]]:
    out: list[list[dict]] = []
    size = 0
    for one in fresh:
        if not out or size + len(one["text"]) > AMEND_CHARS:
            out.append([])
            size = 0
        out[-1].append(one)
        size += len(one["text"])
    return out


def shown(page: Page, by_hand: Collection[str] = ()) -> str:
    """整页，一句一行，编成 S1、S2；一段一个 P。"""
    out, slot, label = [], -1, ""
    for number, line in enumerate(page.lines, 1):
        if line.label != label:
            label = line.label
            out.append(f"\n## {label}")
        if line.slot != slot:
            slot = line.slot
            out.append(f"P{slot + 1}（{len(bare(page.texts[slot]))} 字）")
        hand = "（核过）" if store.plain(bare(line.text)) in by_hand else ""
        out.append(f"S{number} {line.text}{hand}")
    return "\n".join(out)


def _edits(
    ask, name, page: Page, fresh: Mapping[int, dict], today: date, table: str, by_hand, authors: Mapping[str, int]
) -> tuple[list[dict], dict]:
    picks = [f"{one['article_id']}｜{one['author']}｜{one['month']}｜{one['title']}｜{one['note']}｜{group['title']}"
             for section in page.body["sections"] if section["kind"] == "picks"
             for group in section["items"] for one in group["articles"]]
    have = {item["key"] for section in page.body["sections"] if section["kind"] == "blocks"
            for item in section["items"] if item.get("key")}
    missing = "、".join(f"{key}＝{title}" for key, title, _ in prompts.BLOCKS if key not in have) or "没有"
    voices = [item["author"] for section in page.body["sections"] if section["kind"] == "voices"
              for item in section["items"]]
    others = "、".join(f"{author}（{many} 篇）" for author, many in authors.items()
                      if author not in voices and len(voices) < MOST_VOICES
                      and any(item["author"] == author for item in fresh.values())) or "没有"
    news = "\n\n".join(block({**item, "n": n}, context=False) for n, item in fresh.items())
    reply = ask("amend", [
        {"role": "system", "content": prompts.AMEND.format(name=name, today=today.isoformat())},
        {"role": "user", "content": "\n\n".join([
            "现在的页面\n" + shown(page, by_hand), "页面上还没有的块：" + missing,
            "「作者观点」里还没有、可以添的作者：" + others,
            "精选文章（编号｜作者｜月份｜篇名｜说明｜哪一组）\n" + ("\n".join(picks) or "没有"),
            "历年业绩表（照财报算的，页面上就有）\n" + (table or "没有"), "新资料\n\n" + news])},
    ], json_object=True)
    data = first_json_object(reply)
    data = data if isinstance(data, Mapping) else {}
    ops = [op for raw in data.get("edits") or [] if isinstance(raw, Mapping) and (op := _op(raw, page, fresh))]
    unused = {one["n"]: str(one.get("why") or "") for one in data.get("unused") or []
              if isinstance(one, Mapping) and type(one.get("n")) is int}
    return ops, unused


def _op(raw: Mapping, page: Page, fresh: Mapping[int, dict]) -> dict | None:
    """模型交回的一处，样子不对的不要。"""
    do, at = raw.get("do"), raw.get("s")
    if do not in KINDS:
        return None
    op = {"do": do, "why": str(raw.get("why") or ""), "quote": str(raw.get("quote") or ""),
          "calc": str(raw.get("calc") or ""), "by": [n for n in raw.get("by") or [] if n in page.numbered.items],
          "new": "\n".join(report.tidy(one).strip() for one in str(raw.get("new") or "").split("\n") if one.strip())}
    if do in ("换", "接", "段"):
        to = raw.get("to") if do == "换" and type(raw.get("to")) is int else at
        if type(at) is not int or not 1 <= at <= to <= len(page.lines):
            return None
        first, last = page.lines[at - 1], page.lines[to - 1]
        if first.slot != last.slot:
            return None
        op.update(s=at, to=to, slot=first.slot, label=first.label,
                  old="".join(one.text for one in page.lines[at - 1:to]))
    elif do in ("块", "作者"):
        op.update(key=str(raw.get("key") or "").strip(), old="", slot=None)
    else:
        if not op["by"] or op["by"][0] not in fresh:
            return None
        op.update(article_id=fresh[op["by"][0]]["article_id"], group=str(raw.get("group") or "").strip(),
                  drop=raw.get("drop"), old="", slot=None)
    return op


def check(op: Mapping, page: Page, table: str) -> str:
    """程序查得出的毛病。没有是空的。"""
    items = page.numbered.items
    if op["do"] == "精选":
        return "" if op["group"] and 6 <= len(op["new"]) <= 60 else "说明太短或者太长"
    if op["do"] == "块":
        if op["key"] not in {key for key, _, _ in prompts.BLOCKS} or any(
                item.get("key") == op["key"] for section in page.body["sections"] if section["kind"] == "blocks"
                for item in section["items"]):
            return "没有这一块，或者页面上已经有了"
        if len({int(n) for n in REF.findall(op["new"])}) < LEAST_PASSAGES or len(bare(op["new"])) < LEAST_CHARS:
            return "撑不起一块"
    if not op["by"]:
        return "没说凭哪一段"
    if op["do"] == "作者" and op["key"] not in {items[n]["author"] for n in op["by"]}:
        return "凭的不是这位作者的文章"
    around = "" if op["slot"] is None else page.texts[op["slot"]]
    cited = [int(n) for n in REF.findall(op["old"])]
    gone = set(cited) - {int(n) for n in REF.findall(op["new"])}
    if gone and max(_day(items.get(n)) for n in gone) > max(_day(items[n]) for n in op["by"]):
        return "拿旧资料换掉了更新的说法"
    return unsound({**op, "kind": "新资料", "cited": cited}, items, table, around)


def _day(item: Mapping | None) -> str:
    """哪天的，没有日期是空的。"""
    day = str((item or {}).get("date") or "")
    return day if day[:1].isdigit() else ""


# —— 三、复核 ——


def review(ask, name: str, page: Page, ops: list[dict], today: date, table: str) -> list[dict]:
    """过了两关的几处。没过的记上 refused。"""
    wanted = [op for op in ops if op["do"] != "精选"]
    for op in ops:
        if op["do"] == "精选" and op.get("flaw"):
            op["refused"] = op["flaw"]
    if wanted:
        _reviewed(ask, name, page, wanted, today, table)
    return [op for op in ops if not op.get("refused")]


def _reviewed(ask, name, page: Page, ops: list[dict], today: date, table: str) -> None:
    items = page.numbered.items
    lines, used = [], []
    for number, op in enumerate(ops, 1):
        used += [*op["by"], *map(int, REF.findall(op["new"]))]
        where = (f"新的一块「{op['key']}」" if op["do"] in ("块", "作者") else
                 f"在「{op['label']}」这一段：{bare(page.texts[op['slot']])}")
        what = {"换": f"原来：{op['old']}\n  换成：{op['new']}", "接": f"接在「{bare(op['old'])}」后面：{op['new']}",
                "段": f"这一段后面另起一段：{op['new']}"}.get(op["do"], f"正文：{op['new']}")
        lines.append(f"E{number} {where}\n  {what}\n  凭：「{op['quote']}」{''.join(f'[{n}]' for n in op['by'])}"
                     + (f"\n  程序没核过：{op['flaw']}" if op.get("flaw") else ""))
    reply = ask("review", [
        {"role": "system", "content": prompts.REVIEW_NEWS.format(name=name, today=today.isoformat())},
        {"role": "user", "content": "\n\n".join([
            "历年业绩表（照财报算的）\n" + (table or "没有"), "页面\n" + shown(page), "要改的\n\n" + "\n\n".join(lines),
            "资料\n\n" + "\n\n".join(block(items[n], context=False) for n in dict.fromkeys(used) if n in items)])},
    ], json_object=True)
    data = first_json_object(reply)
    said = {raw.get("e"): raw for raw in (data.get("all") or []) if isinstance(raw, Mapping)} \
        if isinstance(data, Mapping) else {}
    for number, op in enumerate(ops, 1):
        raw = said.get(number)
        if raw is None or raw.get("ok") is not True:
            op["refused"] = "复核不换：" + str((raw or {}).get("why") or "没有答")
            continue
        tried = {**op, "new": report.tidy(str(raw.get("new") or "")).strip() or op["new"],
                 "quote": str(raw.get("quote") or "") or op["quote"], "calc": str(raw.get("calc") or "") or op["calc"]}
        if flaw := check(tried, page, table):
            op["refused"] = flaw
        else:
            op.update(new=tried["new"], quote=tried["quote"], calc=tried["calc"])


# —— 四、放上去 ——


def put(page: Page, ops: Sequence[dict]) -> tuple[list[dict], list[dict]]:
    """改在 page 上。返回 (改了的, 放不上去的)。"""
    done, bad = [], []
    paragraphs: list[dict] = []
    for op in ops:
        op["articles"] = sorted({page.numbered.items[n]["article_id"] for n in op["by"]})
        # 编号放上去以后会重排，凭的是哪几段另记一份，事后好核。
        op["from"] = [f"{one['article_id']}#{one['ord']}" for one in (page.numbered.items[n] for n in op["by"])]
        if op["do"] in ("换", "接"):
            text = page.texts[op["slot"]]
            first, last = page.lines[op["s"] - 1].text, page.lines[op["to"] - 1].text
            start = text.find(first)
            end = text.find(last, start) + len(last) if start >= 0 and last in text[start:] else -1
            if end < 0:
                op["refused"] = "这一句已经换过了"
                bad.append(op)
                continue
            page.texts[op["slot"]] = (text[:start] + op["new"] + text[end:] if op["do"] == "换"
                                      else text[:end] + op["new"] + text[end:])
        elif op["do"] == "段":
            paragraphs.append(op)
        elif op["do"] == "块":
            _add_block(page, op)
        elif op["do"] == "作者":
            _add_voice(page, op)
        elif not _add_pick(page, op):
            op["refused"] = "精选文章已经有它，或者满了"
            bad.append(op)
            continue
        done.append(op)
    for (paras, at), text in zip(page.places, page.texts, strict=True):
        paras[at] = spaced(page.numbered.linked(text))
    for op in reversed(sorted(paragraphs, key=lambda one: one["slot"])):
        paras, at = page.places[op["slot"]]
        paras.insert(at + 1, spaced(page.numbered.linked(op["new"])))
    if done:
        sources = {url: page.numbered.items[n] for n, url in page.numbered.url.items()}
        again = lay_out(page.body, sources)
        page.body, page.places, page.labels, page.texts, page.lines = (
            again.body, again.places, again.labels, again.texts, again.lines)
        # 编号沿用原来的那一套，后一批资料接着编。
        keep = page.numbered
        page.numbered = again.numbered
        for n, url in keep.url.items():
            page.numbered.add(url, keep.items[n])
    return done, bad


def _add_block(page: Page, op: Mapping) -> None:
    from researchlib.company_page.write import parts

    title = next(title for key, title, _ in prompts.BLOCKS if key == op["key"])
    item = {"key": op["key"], "title": title, "parts": [
        {"head": one["head"], "paras": [spaced(page.numbered.linked(text)) for text in one["paras"]]}
        for one in parts(op["new"])]}
    order = [key for key, _, _ in prompts.BLOCKS]
    section = next(
        (one for one in page.body["sections"] if one["kind"] == "blocks" and one["title"] == "公司分析"), None)
    if section is None:
        page.body["sections"].insert(0, {"kind": "blocks", "title": "公司分析", "items": [item]})
        return
    at = sum(order.index(one["key"]) < order.index(op["key"]) for one in section["items"] if one.get("key") in order)
    section["items"].insert(at, item)


def _add_voice(page: Page, op: Mapping) -> None:
    made = {"author": op["key"], "paras": [spaced(page.numbered.linked(one)) for one in op["new"].split("\n")]}
    section = next((one for one in page.body["sections"] if one["kind"] == "voices"), None)
    if section is not None:
        section["items"].append(made)
        return
    first = [one["title"] for one in page.body["sections"]][:1] == ["公司分析"]
    page.body["sections"].insert(int(first), {"kind": "voices", "title": "作者观点", "items": [made]})


def _add_pick(page: Page, op: Mapping) -> bool:
    section = next((one for one in page.body["sections"] if one["kind"] == "picks"), None)
    if section is None:
        return False
    item = next(item for item in page.numbered.items.values() if item["article_id"] == op["article_id"])
    every = [one["article_id"] for group in section["items"] for one in group["articles"]]
    if op["article_id"] in every:
        return False
    if op["drop"] in every:
        for group in section["items"]:
            group["articles"] = [one for one in group["articles"] if one["article_id"] != op["drop"]]
    elif len(every) >= MOST_PICKS:
        return False
    made = {"article_id": op["article_id"], "title": " ".join(item["title"].split())[:80], "author": item["author"],
            "month": item["date"][:7], "note": spaced(op["new"])}
    group = next((one for one in section["items"] if one["title"] == op["group"]), None)
    if group is None:
        section["items"].append({"title": op["group"], "articles": [made]})
    else:
        group["articles"].append(made)
    section["items"] = [one for one in section["items"] if one["articles"]]
    return True
