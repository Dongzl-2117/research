"""给一家公司写公司页：读资料记笔记、定提纲、一块一块写、通读、写作者观点和历年说明、挑原文和文章、写开头、逐句核。

读、核、改句子这几步和公司研究报告是同一套（company_report.write），这里换了骨架：六块公司分析、几块业务分析，哪一块
资料撑不起就不写（Zhilin 2027-01-01：「某个环节没有的可以不写 不需要强加」）。

财报原文和作者原文由模型挑位置，字由程序从库里取：财报的话逐字找得到才用（in_their_words.checked），英文的配中文；
作者原文照段号取。存的样子见 store.py。
"""

from __future__ import annotations

import logging
import re
import time
from collections import defaultdict
from collections.abc import Callable, Mapping
from dataclasses import replace
from datetime import date, datetime

from researchlib.citecheck import _evidence_numbers, unmatched_numbers
from researchlib.company_page import dated, prompts, store
from researchlib.company_page.material import Gathered
from researchlib.company_report import prompts as report_prompts
from researchlib.company_report import write as report
from researchlib.company_report.material import block
from researchlib.company_report.write import ReportFailed
from researchlib.config import Settings
from researchlib.filings import in_their_words
from researchlib.llm import EmptyReply, LLMError, chat, first_json_object
from researchlib.llm_batch import transient
from researchlib.textutil import SHANGHAI

logger = logging.getLogger(__name__)

EFFORT = {"read": "high", "outline": "max", "section": "high", "review": "high", "voices": "high", "years": "high",
          "filed": "high", "originals": "high", "picks": "high", "lead": "high", "verify": "high", "redate": "high"}
MAX_TOKENS = {"read": 32_768, "picks": 32_768, "lead": 32_768, "verify": 32_768}
# 一块至少用到这么多段不同的资料、写出这么多字，少了不摆。
LEAST_PASSAGES = 3
LEAST_CHARS = 300
MOST_LINES = 6
# 作者观点：笔记不到这么多条的作者不写，最多写几位，一位给多少条笔记的原文。
VOICE_NOTES, VOICES, VOICE_PASSAGES = 4, 4, 18
# 挑财报原文时给模型多少字。
FILED_CHARS = 60_000
# 作者原文一处最短、最长多少字。
ORIGINAL_CHARS = (200, 3200)
LEAST_PICKS = 3
# DeepSeek 不收某段文字时的报错。读资料时对半拆开再问，只丢不收的那一段；没有笔记的段落后面几步都不会用。
REFUSED = "Content Exists Risk"
_CJK = "\u4e00-\u9fff"
_GAP = re.compile(rf"(?<=[{_CJK}])(?=[0-9A-Za-z])|(?<=[0-9A-Za-z%])(?=[{_CJK}])")
_QUOTE = re.compile(r"(「[^「」]*」|『[^『』]*』|\]\([^)]*\))")
_REFS = re.compile(r"(?:\[\d{1,4}\])+")


def build(
    settings: Settings, name: str, gathered: Gathered, *,
    originals: Callable[[list[dict]], dict[str, dict]], widen: Callable[[list[dict], int], None] | None = None,
    log: Callable[[str], None] = logger.info,
) -> dict:
    """写一份。返回 {"body", "stats", "work", "model"}。originals 从库里取原文的候选（material.originals）。"""
    asker = Asker(settings, log)
    ask, usage = asker.ask, asker.usage
    work: dict = {"material": {**gathered.report.stats, "filed": len(gathered.filed)}}
    stats: dict = {}
    example = prompts.example()

    def say(step: str, system: str, *parts: str, json_object: bool = False) -> str:
        return ask(step, [{"role": "system", "content": system}, {"role": "user", "content": "\n\n".join(parts)}],
                   json_object=json_object)

    def finish() -> None:
        stats.update(asker.stats())

    try:
        everything = gathered.by_number()
        books = report.books_text(gathered.report)
        notes = read(say, name, [*gathered.report.items, *gathered.filed], log)
        work["notes"] = notes
        log(f"读完：{len(notes)} 条笔记")
        outline = parse_outline(
            say("outline", prompts.OUTLINE.format(name=name, blocks=prompts.blocks_text()),
                report.notes_text(notes, everything), books, example, json_object=True), set(everything))
        work["outline"] = outline
        log(f"提纲：{'、'.join(one['title'] for one in outline)}")
        drafts = report._parallel(
            lambda one: _section(say, name, gathered, outline, one, widen, books, example), outline)
        work["drafts"] = [draft["text"] for draft in drafts]
        reviewed = report.review(ask, name, [draft["text"] for draft in drafts])
        work["review"] = reviewed["log"]
        log(f"各块写完，通读改了 {len(reviewed['log']['applied'])} 处")
        evidence = {**everything, **{item["n"]: item for draft in drafts for item in draft["items"]}}
        texts = reviewed["sections"]
        checked = report._parallel(
            lambda pair: report.verify(ask, pair[1], evidence,
                                       more=lambda text, at=pair[0]: report.repeats(text, texts[:at])),
            list(enumerate(texts)))
        written = [{**one, "text": done["text"], "planned": one["parts"], "parts": parts(done["text"])}
                   for one, done in zip(outline, checked, strict=True)]
        written = [one for one in written if sum(map(len, _paras(one["parts"]))) >= LEAST_CHARS]
        if not written:
            raise ValueError("没有一块写得成")
        logs = [done["log"] for done in checked]
        left = [flag for done in checked for flag in done["left"]]

        whole = "\n\n".join(one["text"] for one in written)
        keys = "\n".join(f"{one['key']}＝{one['title']}" for one in written)

        def voices() -> list[dict]:
            text = _voices(say, name, gathered, notes, everything, example)
            return _verified("作者观点", text) if text else []

        def years() -> list[dict]:
            if not gathered.table:
                return []
            lately = [note for note in notes if everything[note["n"]]["official"] or note["weight"] == 3]
            text = say("years", prompts.YEARS.format(name=name), gathered.table, "公司说的原因\n\n" + ("\n".join(
                gathered.said) or "没有单独摘出来的，看下面的笔记"), report.notes_text(lately, everything), example)
            return _verified("历年业绩", report.tidy(text))

        def _verified(title: str, text: str) -> list[dict]:
            done = report.verify(ask, text, evidence)
            logs.append({"title": title, **done["log"]})
            left.extend(done["left"])
            return [one for one in parts(done["text"]) if one["head"] and one["paras"]]

        def lead() -> list[str]:
            text = report.tidy(say("lead", prompts.LEAD.format(name=name), whole, gathered.table or books, example))
            done = report.verify(ask, text, evidence,
                                 more=lambda text: report.echoes(text, [one["text"] for one in written]))
            logs.append({"title": "开头", **done["log"]})
            left.extend(done["left"])
            return _paras(parts(done["text"]))

        spare = {"voices": [], "years": [], "filed": {}, "originals": {}, "picks": []}
        jobs = {
            "voices": voices, "years": years, "lead": lead,
            "filed": lambda: _filed(settings, say, name, gathered, notes, whole, keys, usage),
            "originals": lambda: _originals(say, name, originals, notes, everything, written, whole, keys),
            "picks": lambda: _picks(say, name, gathered.reading),
        }

        def run(key: str):
            """附带的几样有一样没成，整页照写，记下来少了哪样；开头不能少。"""
            try:
                return jobs[key]()
            except (LLMError, ValueError, KeyError, TypeError) as exc:
                if key not in spare or getattr(exc, "fatal", False):
                    raise
                stats.setdefault("missing", {})[key] = str(exc)[:300]
                return spare[key]

        made = dict(zip(jobs, report._parallel(run, list(jobs)), strict=True))
        work["verify"] = logs
        body = assemble(made, written, everything)
        try:
            done = redate(asker, name, body, gathered, {}, today=datetime.now(SHANGHAI).date())
            body, work["redate"] = done.pop("body"), done
            stats["redated"] = {"asked": done["asked"]}
            log(f"查旧情形：看了 {done['asked']} 句，改了 {len(done['applied'])} 句")
        except (LLMError, ValueError, KeyError, TypeError) as exc:
            if getattr(exc, "fatal", False):
                raise
            stats.setdefault("missing", {})["redate"] = str(exc)[:300]
        store.check(body)
        stats.update(
            left=left, blocks=[one["title"] for one in written], chars=sum(map(len, store.paragraphs(body))),
            dropped=[one["title"] for one in outline if one["key"] not in {done["key"] for done in written}],
            voices=[one["head"] for one in made["voices"]], picks=sum(len(one["articles"]) for one in made["picks"]),
            filed=sum(map(len, made["filed"].values())), originals=sum(map(len, made["originals"].values())))
    except (LLMError, ValueError, KeyError, TypeError) as exc:
        finish()
        raise ReportFailed(str(exc), work, stats) from exc
    finish()
    return {"body": body, "stats": stats, "work": work, "model": "、".join(sorted(asker.models))}


class Asker:
    """问模型，记下用量和用时。一页要问几十次：偶尔一次交回空的、连不上，再问一次，别让整页白写。"""

    def __init__(self, settings: Settings, log: Callable[[str], None]) -> None:
        self.settings, self.log = settings, log
        self.usage: dict[str, dict] = defaultdict(dict)
        self.timing: dict[str, float] = {}
        self.models: set[str] = set()

    def ask(self, step: str, messages: list[dict], *, json_object: bool) -> str:
        started = time.monotonic()
        for left in (1, 0):
            try:
                text, model = chat(replace(self.settings, llm_effort=EFFORT[step]), messages, usage=self.usage[step],
                                   max_tokens=MAX_TOKENS.get(step, 65_536), json_object=json_object)
                break
            except LLMError as exc:
                if not left or not (isinstance(exc, EmptyReply) or transient(exc)):
                    raise
                self.log(f"{step}：{exc}，再问一次")
        self.models.add(model)
        self.timing[step] = round(self.timing.get(step, 0) + time.monotonic() - started, 1)
        return text

    def stats(self) -> dict:
        return {"timing": self.timing, "usage": {step: dict(value) for step, value in self.usage.items()},
                "dollars": round(report._dollars(self.usage), 4)}


def redate(
    asker: Asker, name: str, body: dict, gathered: Gathered, sources: Mapping[str, dict], *, today: date,
) -> dict:
    """旧文章里的情形写成现在的，改掉（dated.py）。接口不收近一年资料里某一段的，不带那些资料再问一次。"""
    known = {**{f"/articles/{one['article_id']}?chunk={one['ord']}": one for one in gathered.by_number().values()},
             **sources}
    recent = [*gathered.report.items, *gathered.filed]
    try:
        return dated.refresh(asker.ask, name, body, known, recent, today=today, table=gathered.table)
    except LLMError as exc:
        if REFUSED not in str(exc):
            raise
        return dated.refresh(asker.ask, name, body, known, [], today=today, table=gathered.table)


def read(say, name: str, items: list[dict], log) -> list[dict]:
    system = prompts.READ.format(name=name, topics="、".join(report_prompts.TOPICS))

    def one(part: list[dict]) -> list[dict]:
        text = "\n\n".join(block(item, context=False) for item in part)
        for attempt in range(2):
            try:
                return report.parse_notes(say("read", system, text, json_object=True), {item["n"] for item in part})
            except LLMError as exc:
                if REFUSED not in str(exc):
                    raise
                if len(part) == 1:
                    log(f"接口不收第 {part[0]['n']} 段，这段不用")
                    return []
                middle = len(part) // 2
                return one(part[:middle]) + one(part[middle:])
            except ValueError:
                log(f"第 {part[0]['n']} 条起的一批读不出笔记（第 {attempt + 1} 次）")
        return []

    return sorted((note for group in report._parallel(one, report.batches(items)) for note in group),
                  key=lambda note: note["n"])


def parse_outline(reply: str, allowed: set[int]) -> list[dict]:
    """提纲的几块，公司分析照定好的先后在前：{"key", "title", "line", "parts"}。资料不到 LEAST_PASSAGES 段的块不要。"""
    data = first_json_object(reply)
    if not isinstance(data, Mapping):
        raise ValueError("提纲不是 JSON 对象")
    asked = {str(one.get("key")): one for one in data.get("blocks") or [] if isinstance(one, Mapping)}
    found = [_planned(asked[key], key, title, allowed) for key, title, _ in prompts.BLOCKS if key in asked]
    lines = [one for one in data.get("lines") or [] if isinstance(one, Mapping) and str(one.get("title") or "").strip()]
    found += [_planned(one, f"line-{at}", str(one["title"]).strip().lstrip("# "), allowed, line=True)
              for at, one in enumerate(lines[:MOST_LINES], start=1)]
    found = [one for one in found if len({n for part in one["parts"] for n in part["use"]}) >= LEAST_PASSAGES]
    if not found:
        raise ValueError("提纲里没有一块撑得起来")
    return found


def _planned(raw: Mapping, key: str, title: str, allowed: set[int], *, line: bool = False) -> dict:
    planned = []
    for part in raw.get("parts") or []:
        argument = str(part.get("argument") or "").strip() if isinstance(part, Mapping) else ""
        if argument:
            use = [int(n) for n in part.get("use") or [] if str(n).isdigit() and int(n) in allowed]
            planned.append({"subheading": str(part.get("head") or "").strip(), "argument": argument, "use": use})
    return {"key": key, "title": title, "line": line, "parts": planned}


def _section(say, name, gathered: Gathered, outline, one, widen, books: str, example: str) -> dict:
    everything = gathered.by_number()
    wanted = dict.fromkeys(n for part in one["parts"] for n in part["use"])
    items, used = [], 0
    for number in wanted:
        item = dict(everything[number])
        if items and used + len(item["text"]) > report.SECTION_CHARS:
            break
        items.append(item)
        used += len(item["text"])
    items.sort(key=lambda item: item["n"])
    authored = [item for item in items if not item["official"]]
    if widen is not None and authored:
        widen(authored, report.CONTEXT_CHARS)
    plan = report.outline_text({"sections": [{"heading": each["title"], "parts": each["parts"]} for each in outline]},
                               one["title"])
    text = say("section", prompts.SECTION.format(name=name, title=one["title"]), plan,
               "这一块的资料\n\n" + "\n\n".join(block(item) for item in items), books, gathered.table, example)
    return {"text": report._with_heading(report.tidy(text), one["title"]), "items": items}


def _voices(say, name, gathered: Gathered, notes, everything, example: str) -> str:
    mine: dict[str, list[dict]] = defaultdict(list)
    for note in notes:
        item = everything[note["n"]]
        if not item["official"] and item["author"]:
            mine[item["author"]].append(note)
    chosen = sorted((name_ for name_, own in mine.items() if len(own) >= VOICE_NOTES), key=lambda one: -len(mine[one]))
    texts = []
    for author in chosen[:VOICES]:
        own = mine[author]
        lines = "\n".join(f"[{note['n']}] {everything[note['n']]['date']}｜{note['topic']}｜{note['point']}"
                          for note in own)
        best = sorted(own, key=lambda note: (-note["weight"], -note["n"]))[:VOICE_PASSAGES]
        passages = "\n\n".join(block(everything[n], context=False) for n in sorted({note["n"] for note in best}))
        texts.append(f"# {author}\n\n笔记\n{lines}\n\n原文\n\n{passages}")
    if not texts:
        return ""
    return report.tidy(say("voices", prompts.VOICES.format(name=name), *texts, example))


def _filed(settings, say, name, gathered: Gathered, notes, whole: str, keys: str, usage) -> dict[str, list[dict]]:
    """每块下面的财报原文：{块的键: [...]}。"""
    weights = {note["n"]: note["weight"] for note in notes if note["n"] in gathered.passages}
    numbers, used = [], 0
    for number in sorted(weights, key=lambda n: (-weights[n], n)):
        size = len(gathered.passages[number].text)
        if used + size <= FILED_CHARS:
            numbers.append(number)
            used += size
    passages = [gathered.passages[number] for number in sorted(numbers)]
    if not passages:
        return {}
    system = prompts.FILED.format(name=name, copying=in_their_words.COPYING)
    reply = say("filed", system, keys, whole, in_their_words._paper(passages, settings.display_timezone),
                json_object=True)
    picked = in_their_words.checked(reply, passages)
    notes_of = {(str(one.get("thesis")), " ".join(str(one.get("name") or "").split())): str(one.get("note") or "")
                for one in (first_json_object(reply).get("words") or []) if isinstance(one, Mapping)}
    words = [one for one in picked.words if one["about"]]
    about = f"这几处是{name}在财报里的原话，摆在讲它的公司分析下面。"
    wrong = in_their_words.in_chinese(settings, about, words, usage["zh"])
    if wrong:
        logger.info("%s：%s", name, "；".join(wrong))
    out: dict[str, list[dict]] = defaultdict(list)
    papers = {one.filing.id: one.filing for one in passages}
    for one in words:
        text = one["zh"] or one["said"]
        if in_their_words.is_english(text) or len(out[one["about"]]) >= 3:
            continue
        note = notes_of.get((one["about"], one["name"]), "")
        if unmatched_numbers(note, _evidence_numbers(f"{whole}\n{one['text']}\n{text}")):
            note = ""  # 说明里的数在分析和这段财报里都找不到，只摆原话
        out[one["about"]].append({
            "title": one["name"], "article_id": one["article_id"], "chunk": one["ord"],
            "name": in_their_words.filing_brief.report(papers[one["article_id"]], name),
            "text": in_their_words._tidy(text), "note": store.useful_note(spaced(report.tidy(note)))})
    return out


def _originals(say, name, fetch, notes, everything, written, whole: str, keys: str) -> dict[str, list[dict]]:
    weights = {note["n"]: note["weight"] for note in notes}
    wanted: list[int] = []
    for one in written:
        own = [n for n in dict.fromkeys(n for part in one["planned"] for n in part["use"])
               if not everything[n]["official"]]
        wanted += sorted(own, key=lambda n: -weights.get(n, 0))[:4]
    candidates = fetch([everything[n] for n in dict.fromkeys(wanted)])
    if not candidates:
        return {}
    listed = "\n\n".join(
        f"{key} 《{one['item']['title']}》 {one['item']['author']} {one['item']['date']}\n"
        + "\n".join(f"({at}) {text}" for at, (_, text) in enumerate(one["paras"], start=1))
        for key, one in candidates.items())
    reply = say("originals", prompts.ORIGINALS.format(name=name), keys, whole, listed, json_object=True)
    return chosen_originals(first_json_object(reply), candidates, {one["key"] for one in written})


def chosen_originals(data, candidates: Mapping[str, dict], keys: set[str]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = defaultdict(list)
    taken: set[int] = set()
    for one in (data.get("picks") or []) if isinstance(data, Mapping) else []:
        found = candidates.get(str(one.get("text"))) if isinstance(one, Mapping) else None
        first, last = (one.get("from"), one.get("to")) if found else (None, None)
        key = str(one.get("block")) if found else ""
        if key not in keys or type(first) is not int or type(last) is not int or len(out[key]) >= 2:
            continue
        paras = found["paras"][max(first, 1) - 1:last]
        item = found["item"]
        size = sum(len(text) for _, text in paras)
        if not ORIGINAL_CHARS[0] <= size <= ORIGINAL_CHARS[1] or item["article_id"] in taken:
            continue
        taken.add(item["article_id"])
        start, end = paras[0][0], paras[-1][0]
        out[key].append({
            "title": item["title"], "author": item["author"], "date": item["date"],
            "url": f"/articles/{item['article_id']}?chunk={start}" + (f"&to={end}" if end > start else ""),
            "why": str(one.get("why") or "").strip(), "paras": [text for _, text in paras]})
    return out


def _picks(say, name, reading: list[dict]) -> list[dict]:
    if len(reading) < LEAST_PICKS:
        return []
    lines = "\n".join(f"{one['id']}｜{one['author']}｜{one['month']}｜{one['title']}｜{one['summary'][:260]}"
                      for one in reading)
    reply = say("picks", prompts.PICKS.format(name=name), lines, json_object=True)
    return chosen_picks(first_json_object(reply), reading)


def chosen_picks(data, reading: list[dict]) -> list[dict]:
    known = {one["id"]: one for one in reading}
    groups, taken = [], set()
    for group in (data.get("groups") or []) if isinstance(data, Mapping) else []:
        articles = []
        for one in group.get("articles") or []:
            number = one.get("id")
            if number in known and number not in taken:
                taken.add(number)
                found = known[number]
                articles.append({"article_id": number, "title": found["title"], "author": found["author"],
                                 "month": found["month"], "note": spaced(report.tidy(str(one.get("note") or "")))})
        if articles and str(group.get("title") or "").strip():
            groups.append({"title": str(group["title"]).strip(), "articles": articles})
    return groups if len(taken) >= LEAST_PICKS else []


def parts(text: str) -> list[dict]:
    """「### 小标题」分开的几件事：[{"head", "paras"}]。没有小标题的 head 是空的。"""
    found = [{"head": "", "paras": []}]
    for line in text.split("\n"):
        line = line.strip()
        if line.startswith("## ") or not line:
            continue
        if line.startswith("#"):
            found.append({"head": line.lstrip("# ").strip(), "paras": []})
        else:
            found[-1]["paras"].append(line)
    return [one for one in found if one["paras"]]


def _paras(found: list[dict]) -> list[str]:
    return [text for one in found for text in one["paras"]]


def spaced(text: str) -> str:
    """汉字和数字、字母之间空一格，和手写的两份一样。引号里的原话、链接不动。"""
    return "".join(piece if at % 2 else _GAP.sub(" ", piece) for at, piece in enumerate(_QUOTE.split(text)))


def linked(text: str, everything: Mapping[int, dict]) -> str:
    """[12][40] 换成链接；资料里没有的编号去掉。一处最多留三个。"""
    def swap(match: re.Match) -> str:
        numbers = dict.fromkeys(int(n) for n in re.findall(r"\d+", match.group(0)))
        return "".join(f"[](/articles/{everything[n]['article_id']}?chunk={everything[n]['ord']})"
                       for n in [n for n in numbers if n in everything][:3])

    return re.sub("[；，：]$", "。", spaced(_REFS.sub(swap, text)))


def assemble(made: Mapping, written: list[dict], everything: Mapping[int, dict]) -> dict:
    """拼成存的样子（store.py）。空的栏不要。"""
    def shown(found: list[dict]) -> list[dict]:
        return [{"head": spaced(one["head"]), "paras": [linked(text, everything) for text in one["paras"]]}
                for one in found]

    def blocks(title: str, line: bool) -> dict:
        items = []
        for one in written:
            if one["line"] == line:
                extra = {"filings": made["filed"].get(one["key"]), "quotes": made["originals"].get(one["key"])}
                items.append({"key": one["key"], "title": one["title"], "parts": shown(one["parts"]),
                              **{key: value for key, value in extra.items() if value}})
        return {"kind": "blocks", "title": title, "items": items}

    sections = [
        blocks("公司分析", False),
        {"kind": "voices", "title": "作者观点",
         "items": [{"author": one["head"], "paras": one["paras"]} for one in shown(made["voices"])]},
        {"kind": "picks", "title": "精选文章", "items": made["picks"]},
        blocks("业务分析", True),
        {"kind": "years", "title": "历年业绩", "notes": shown(made["years"])},
    ]
    return {"lead": [linked(text, everything) for text in made["lead"]],
            "sections": [one for one in sections if one.get("items") or one.get("notes")]}
