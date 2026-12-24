"""照苹果报告的写法给一家公司写报告：读资料记笔记、定提纲、一节一节写、写开头、逐节核、拼起来。

1. 读（READ）：资料分几批同时读，每批交回笔记：哪一段讲出了什么、归到哪一样、多要紧。几百段原文压成几百行笔记，
   定提纲的那一步才看得全。
2. 提纲（OUTLINE）：看全部笔记和利润表，照苹果报告的骨架定几节、每节几段、每段讲哪一步道理、用哪几条资料。
3. 写（SECTION）：一节交给一次请求，只给它这一节用到的资料（带前后文）、整份提纲、利润表和苹果报告。几节同时写。
   一口气写七八节，写到哪一节都想把记得的事实带上，结果一句一件事（问库 12-23 试过）。
4. 通读（REVIEW）：几节分头写，同一个数、同一个例子常在两三节里各讲一遍（12-24 拼多多第一稿）。拼起来交给模型通读，
   它交回要改的句子：重复的删掉或者改成「第三节讲过」，一句一件事的段落改顺，没有分歧的地方去掉作者名。
5. 开头（OPENING）：通读过的各节交给它写开头两段。
6. 核：先由程序逐句核数字、引语、作者、日期（citecheck），再把这一节、它引到的资料和程序查出的毛病交给模型（VERIFY），
   它交回要改的那几句，程序照原句找到了才换；找不到的不换。破折号程序直接换成逗号。改完再核一遍，剩下的记进 stats。
7. 拼：出处照第一次出现的先后重新编号，cited 记着每一条是哪篇文章的哪一段、当时的原话。

每一步交回来的都记进 work，写坏了看得出坏在哪一步。用量按步记，最后算钱（非高峰价，llm_cost.dollars）。
"""

from __future__ import annotations

import json
import logging
import re
import time
from collections import defaultdict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

from researchlib import ask_gather
from researchlib.citecheck import check_answer
from researchlib.company_report import prompts
from researchlib.company_report.material import Material, block
from researchlib.config import Settings
from researchlib.llm import LLMError, chat, first_json_object
from researchlib.llm_cost import dollars

logger = logging.getLogger(__name__)

# 一批读多少字（正文加题头）。DeepSeek 上下文 100 万 token，一批太大会漏读后半截。
READ_CHARS = 70_000
# 同时发几个请求。
WORKERS = 6
# 一节交给写的那一步最多这么多字的资料（不含前后文），前后文另补这么多。
SECTION_CHARS = 60_000
CONTEXT_CHARS = 24_000
# 各步的思考强度和输出上限。读和核只要找得准，写和定提纲用最深的思考。
EFFORT = {"read": "high", "outline": "max", "section": "max", "review": "max", "opening": "max", "verify": "high"}
MAX_TOKENS = {
    "read": 32_768, "outline": 65_536, "section": 65_536, "review": 65_536, "opening": 32_768, "verify": 32_768,
}
# 程序核出的毛病里，这几种在报告里不算毛病：自己推出来的道理本来就不带出处。
IGNORED = ("这句没有标注出处",)
_DASH = re.compile(r"\s*——\s*")
_NOT_BUT = re.compile(r"不是[^。！？；\n]{1,40}?[，,]?\s*而是")
_REF = re.compile(r"\[(\d{1,3})\]")
_HEADING = re.compile(r"^(#{2,3})\s*(.+?)\s*$", re.M)
# 出处写在句号后面的（「……。[3][4]」）挪到句号前面：程序核对按句号切句，写在后面会算到下一句头上。
_REFS_AFTER_END = re.compile(r"([。！？；])((?:\[\d{1,3}\])+)")
_SECTION_START = re.compile(r"^## ", re.M)
# 汉字和数字、字母之间的空格：几个人分头写，有的空有的不空，统一不空。
_CJK = r"\u4e00-\u9fff，。；：、！？（）「」《》"
# 汉字和汉字、标点之间的空格也去掉（通读、核的那一步删句子时常留下「。 下一句」）。
_SPACE = re.compile(rf"(?<=[{_CJK}]) +(?=[{_CJK}0-9A-Za-z])|(?<=[0-9A-Za-z%\]]) +(?=[{_CJK}])")
# 几个人分头写，引号有的用「」有的用“”：统一成「」，套在「」里的用『』。
_CURLY = re.compile(r"“([^“”\n]*)”")
# 照搬了资料作者的自称：报告里出现就像是报告自己知道的。引号里的不算。
_FIRST_PERSON = re.compile(r"笔者|小编|我们|据我|我(?:认为|觉得|判断|了解|看来|估计)")
_QUOTED_SPAN = re.compile(r"「[^「」\n]*」|『[^『』\n]*』")
FIRST_PERSON = "照搬了资料作者的自称：写明是谁说的（如「乘风破浪了解到」），别写成报告自己的话"
# 「第七节讲过」「第二节会具体讲」这样指路的话。
_POINTER = re.compile(
    r"(?:在|见)?第[一二三四五六七八九十]{1,2}节(?:里|中)?(?:已经|已)?"
    r"(?:讲过|讲到过|提过|会具体讲|会讲到|会讲|再讲|细讲|展开)"
)
_SENTENCE = re.compile(r"[^。！？\n]+[。！？]?")
# 一句去掉指路的话、出处和标点以后不到这么多字，就是只为指路的一句。
POINTER_ONLY_CHARS = 14
POINTER_ONLY = "只为指路的一句：删掉，或者把要用的道理直接写进来"
# 开头的一句和某一节的一句，相同的两字组占到这么多，就算照抄。
ECHO_SHARE = 0.6
ECHO_MIN_CHARS = 16
# 一节里的一句和前面几节（或者这一节前面）的一句，相同的两字组占到这么多，就交给核的那一步看是不是又讲了一遍。
# 拿拼多多第二、三稿量的：又讲一遍的在 0.48 到 0.58，换了件事的在 0.44 以下。
REPEAT_SHARE = 0.45


class ReportFailed(Exception):
    """半路停了。work、stats 里是停之前做完的。"""

    def __init__(self, message: str, work: dict, stats: dict):
        super().__init__(message)
        self.work = work
        self.stats = stats


def build(
    settings: Settings,
    material: Material,
    *,
    widen: Callable[[list[dict], int], None] | None = None,
    log: Callable[[str], None] = logger.info,
) -> dict:
    """写一份。返回 {"body", "cited", "stats", "work", "model"}。

    widen(items, 字数) 给一节的资料补前后文（ask_gather.widen）。
    """
    name = material.company["name_zh"]
    usage: dict[str, dict] = defaultdict(dict)
    work: dict = {"material": material.stats}
    stats: dict = {"timing": {}}
    models: set[str] = set()

    def ask(step: str, messages: list[dict], *, json_object: bool) -> str:
        started = time.monotonic()
        text, model = chat(
            replace(settings, llm_effort=EFFORT[step]),
            messages,
            max_tokens=MAX_TOKENS[step],
            usage=usage[step],
            json_object=json_object,
        )
        models.add(model)
        stats["timing"][step] = round(stats["timing"].get(step, 0) + time.monotonic() - started, 1)
        return text

    def finish() -> None:
        stats["usage"] = {step: dict(value) for step, value in usage.items()}
        stats["dollars"] = round(_dollars(usage), 4)

    try:
        everything = material.by_number()
        notes = read(ask, name, material, log)
        work["notes"] = notes
        log(f"读完：{len(notes)} 条笔记")
        outline = plan(ask, name, material, notes)
        work["outline"] = outline
        log(f"提纲：{len(outline['sections'])} 节")
        drafts = _parallel(
            lambda section: write_section(ask, name, material, outline, section, widen),
            outline["sections"],
        )
        work["drafts"] = [draft["text"] for draft in drafts]
        log("各节写完")
        reviewed = review(ask, name, [draft["text"] for draft in drafts])
        work["review"] = reviewed["log"]
        log(f"通读改了 {len(reviewed['log']['applied'])} 处")
        drafts = [{**draft, "text": text} for draft, text in zip(drafts, reviewed["sections"], strict=True)]
        # 核的时候也给前后文：写的那一步看得到前后文，标的出处可能落在前后文里。
        evidence = {**everything, **{item["n"]: item for draft in drafts for item in draft["items"]}}
        # 各节同时核，每节对着通读以后的前面几节查又讲了一遍的句子。
        earlier = [draft["text"] for draft in drafts]
        checked = _parallel(
            lambda pair: verify(ask, pair[1]["text"], evidence,
                                more=lambda text, k=pair[0]: repeats(text, earlier[:k])),
            list(enumerate(drafts)),
        )
        work["verify"] = [item["log"] for item in checked]
        sections = [item["text"] for item in checked]
        opening = write_opening(ask, name, sections)
        opening = verify(ask, opening, evidence, more=lambda text: echoes(text, sections))
        work["verify"].insert(0, opening["log"])
        body = "\n\n".join([opening["text"], *sections])
        body, cited = renumber(body, everything)
        stats["left"] = [flag for item in [opening, *checked] for flag in item["left"]]
        stats["sections"] = [match.group(2) for match in _HEADING.finditer(body) if match.group(1) == "##"]
        stats["chars"] = len(_REF.sub("", body))
        stats["cited"] = len(cited)
    except (LLMError, ValueError, KeyError, TypeError) as exc:
        finish()
        raise ReportFailed(str(exc), work, stats) from exc
    finish()
    return {"body": body, "cited": cited, "stats": stats, "work": work, "model": "、".join(sorted(models))}


# —— 1. 读 ——


def batches(items: list[dict], limit: int = READ_CHARS) -> list[list[dict]]:
    """照编号分，一批不超过 limit 个字。"""
    out: list[list[dict]] = []
    current: list[dict] = []
    used = 0
    for item in items:
        size = len(block(item, context=False)) + 2
        if current and used + size > limit:
            out.append(current)
            current, used = [], 0
        current.append(item)
        used += size
    if current:
        out.append(current)
    return out


def read(ask, name: str, material: Material, log) -> list[dict]:
    system = prompts.READ.format(name=name, topics="、".join(prompts.TOPICS))
    parts = batches(material.items)
    known = {item["n"] for item in material.items}

    def one(part: list[dict]) -> list[dict]:
        text = "\n\n".join(block(item, context=False) for item in part)
        messages = [{"role": "system", "content": system}, {"role": "user", "content": text}]
        for attempt in range(2):
            try:
                return parse_notes(ask("read", messages, json_object=True), {item["n"] for item in part})
            except ValueError:
                # 交回来的读不出 JSON（多半是想太久、只交回半截）：再问一次，还不行这一批就算了，别的批照用。
                log(f"第 {part[0]['n']} 条起的一批读不出笔记（第 {attempt + 1} 次）")
        return []

    notes = [note for group in _parallel(one, parts) for note in group]
    log(f"读了 {len(parts)} 批")
    return sorted((note for note in notes if note["n"] in known), key=lambda note: note["n"])


def parse_notes(reply: str, allowed: set[int]) -> list[dict]:
    """模型交回的笔记。编号不在这一批里的、没写讲了什么的不要；分量不认识的当 1。"""
    data = first_json_object(reply)
    out = []
    for raw in (data.get("notes") or []) if isinstance(data, dict) else []:
        if not isinstance(raw, dict):
            continue
        try:
            number = int(raw.get("n"))
        except (TypeError, ValueError):
            continue
        point = str(raw.get("point") or "").strip()
        if number not in allowed or not point:
            continue
        weight = raw.get("weight")
        out.append({
            "n": number,
            "topic": str(raw.get("topic") or "其他").strip()[:20] or "其他",
            "point": point[:300],
            "weight": weight if weight in (1, 2, 3) else 1,
        })
    return out


# —— 2. 提纲 ——


def notes_text(notes: list[dict], items: dict[int, dict]) -> str:
    """照归到哪一样分组，组里照编号。"""
    by_topic: dict[str, list[dict]] = defaultdict(list)
    for note in notes:
        by_topic[note["topic"]].append(note)
    blocks = []
    for topic, group in sorted(by_topic.items(), key=lambda pair: -len(pair[1])):
        lines = [f"## {topic}"]
        for note in group:
            item = items[note["n"]]
            lines.append(f"[{note['n']}] {item['author']} {item['date']}｜{note['point']}｜{note['weight']}")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def books_text(material: Material) -> str:
    if not material.books:
        return "（没有收这家公司的财报，只用作者文章里的数。）"
    return "利润表（公司自己公布的）\n\n" + "\n\n".join(block(item, context=False) for item in material.books)


def plan(ask, name: str, material: Material, notes: list[dict]) -> dict:
    everything = material.by_number()
    content = "\n\n".join([notes_text(notes, everything), books_text(material), prompts.example()])
    reply = ask(
        "outline",
        [{"role": "system", "content": prompts.OUTLINE.format(name=name)}, {"role": "user", "content": content}],
        json_object=True,
    )
    return parse_outline(reply, set(everything))


def parse_outline(reply: str, allowed: set[int]) -> dict:
    """提纲。没有一节、某一节没有一段的抛 ValueError；编号不在资料里的去掉。"""
    data = first_json_object(reply)
    sections = []
    for raw in (data.get("sections") or []) if isinstance(data, dict) else []:
        heading = str((raw or {}).get("heading") or "").strip().lstrip("#").strip()
        parts = []
        for part in (raw or {}).get("parts") or []:
            if not isinstance(part, dict):
                continue
            use = [int(n) for n in part.get("use") or [] if str(n).isdigit() and int(n) in allowed]
            argument = str(part.get("argument") or "").strip()
            if argument:
                subheading = str(part.get("subheading") or "").strip()
                parts.append({"subheading": subheading, "argument": argument, "use": use})
        if heading and parts:
            sections.append({"heading": heading, "parts": parts})
    if not sections:
        raise ValueError("提纲里一节也没有")
    return {"sections": sections, "opening": str(data.get("opening") or "").strip()}


def outline_text(outline: dict, mine: str = "") -> str:
    lines = ["提纲"]
    for section in outline["sections"]:
        mark = "（你写这一节）" if section["heading"] == mine else ""
        lines.append(f"\n## {section['heading']}{mark}")
        for part in section["parts"]:
            head = f"### {part['subheading']}\n" if part["subheading"] else ""
            use = "".join(f"[{n}]" for n in part["use"])
            lines.append(f"{head}- {part['argument']} {use}".rstrip())
    if outline.get("opening"):
        lines.append(f"\n开头：{outline['opening']}")
    return "\n".join(lines)


# —— 3. 写 ——


def section_items(material: Material, section: dict, limit: int = SECTION_CHARS) -> list[dict]:
    """这一节要用的资料，照提纲里的先后，到 limit 个字为止。利润表另给，不算在这里。"""
    everything = {item["n"]: item for item in material.items}
    wanted = list(dict.fromkeys(n for part in section["parts"] for n in part["use"] if n in everything))
    out, used = [], 0
    for number in wanted:
        item = everything[number]
        if out and used + len(item["text"]) > limit:
            break
        out.append(dict(item))
        used += len(item["text"])
    return sorted(out, key=lambda item: item["n"])


def write_section(ask, name: str, material: Material, outline: dict, section: dict, widen) -> dict:
    """写一节。返回 {"text", "items"}：写好的这一节，和交给它的资料（补过前后文的）。"""
    items = section_items(material, section)
    if widen is not None and items:
        widen(items, CONTEXT_CHARS)
    content = "\n\n".join([
        outline_text(outline, section["heading"]),
        "这一节的资料\n\n" + ("\n\n".join(block(item) for item in items) or "（提纲没给这一节列资料）"),
        books_text(material),
        prompts.example(),
    ])
    system = prompts.SECTION.format(name=name, heading=section["heading"])
    text = ask("section", [{"role": "system", "content": system}, {"role": "user", "content": content}],
               json_object=False)
    return {"text": _with_heading(tidy(text), section["heading"]), "items": items}


def write_opening(ask, name: str, sections: list[str]) -> str:
    content = "\n\n".join(["各节", *sections, prompts.example()])
    text = ask(
        "opening",
        [{"role": "system", "content": prompts.OPENING.format(name=name)}, {"role": "user", "content": content}],
        json_object=False,
    )
    return _HEADING.sub("", tidy(text)).strip()


def tidy(text: str) -> str:
    """去掉模型常加的代码块围栏、多余的空行；破折号换成逗号；句号后面的出处挪到句号前面；再 polish。"""
    text = re.sub(r"^```(?:markdown)?\s*|\s*```$", "", (text or "").strip())
    text = _DASH.sub("，", text)
    text = _REFS_AFTER_END.sub(r"\2\1", text)
    text = polish(text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def polish(text: str) -> str:
    """汉字和数字、字母、标点之间不空格；“”换成「」。页面上显示以前写成的报告也过一遍。"""
    text = _SPACE.sub("", text)

    def quote(match: re.Match) -> str:
        before = text[text.rfind("\n", 0, match.start()) + 1 : match.start()]
        inside = before.count("「") > before.count("」")
        return f"『{match.group(1)}』" if inside else f"「{match.group(1)}」"

    return _CURLY.sub(quote, text)


def _with_heading(text: str, heading: str) -> str:
    first = text.split("\n", 1)[0]
    if first.startswith("## "):
        return text
    return f"## {heading}\n\n{text}"


# —— 4. 通读 ——


def review(ask, name: str, sections: list[str]) -> dict:
    """拼起来通读一遍。返回 {"sections", "log"}：改过的各节（和传进来的一样多、一样的先后），改了什么。

    改完拆不回原来那么多节（模型把小标题也改了），就当没改。
    """
    whole = "\n\n".join(sections)
    reply = ask(
        "review",
        [{"role": "system", "content": prompts.REVIEW.format(name=name)}, {"role": "user", "content": whole}],
        json_object=True,
    )
    fixes = parse_fixes(reply)
    fixed, applied, missed = apply_fixes(whole, fixes)
    parts = split_sections(fixed)
    if len(parts) != len(sections):
        return {"sections": sections, "log": {"applied": [], "missed": fixes, "undone": "拆不回原来的几节"}}
    return {"sections": [tidy(part) for part in parts], "log": {"applied": applied, "missed": missed}}


def split_sections(text: str) -> list[str]:
    """按「## 」开头的行切成几节，每节带着自己的标题。"""
    starts = [match.start() for match in _SECTION_START.finditer(text)]
    if not starts:
        return [text.strip()] if text.strip() else []
    return [text[start:end].strip() for start, end in zip(starts, [*starts[1:], len(text)], strict=True)]


# —— 6. 核 ——


def problems(text: str, everything: dict[int, dict]) -> list[dict]:
    """程序查出来的：数字、引语、作者、日期对不上的句子，和不许用的句式。"""
    cited = [everything[n] for n in sorted({int(n) for n in _REF.findall(text)}) if n in everything]
    authors = {item["author"] for item in everything.values() if item.get("author")}
    flags = []
    for flag in check_answer(text, cited, authors):
        kept = [problem for problem in flag["problems"] if problem not in IGNORED]
        if kept:
            flags.append({**flag, "problems": kept})
    for match in _NOT_BUT.finditer(text):
        sentence = _sentence_at(text, match.start())
        flags.append({"sentence": sentence, "refs": [], "problems": ["用了「不是……而是」句式"]})
    for sentence in pointer_only(text):
        flags.append({"sentence": sentence, "refs": [], "problems": [POINTER_ONLY]})
    for sentence in first_person(text):
        flags.append({"sentence": sentence, "refs": [int(n) for n in _REF.findall(sentence)],
                      "problems": [FIRST_PERSON]})
    return flags


def first_person(text: str) -> list[str]:
    """引号外面写着「笔者」「我们」的句子。"""
    out = []
    for line in text.splitlines():
        if line.startswith("#"):
            continue
        for match in _SENTENCE.finditer(line):
            sentence = match.group(0).strip()
            if _FIRST_PERSON.search(_QUOTED_SPAN.sub("", sentence)):
                out.append(sentence)
    return out


def _bare(sentence: str) -> str:
    """只留汉字、字母和数字，比两句像不像、数一句有几个字用。"""
    return re.sub(r"[^\u4e00-\u9fff0-9A-Za-z]", "", _REF.sub("", sentence))


def pointer_only(text: str) -> list[str]:
    """去掉「第七节讲过」以后几乎什么也没说的句子。标题行不算。"""
    out = []
    for line in text.splitlines():
        if line.startswith("#"):
            continue
        for match in _SENTENCE.finditer(line):
            sentence = match.group(0).strip()
            if _POINTER.search(sentence) and len(_bare(_POINTER.sub("", sentence))) < POINTER_ONLY_CHARS:
                out.append(sentence)
    return out


def _pairs(text: str) -> set[str]:
    return {text[i : i + 2] for i in range(len(text) - 1)}


def _sentences(section: str) -> list[tuple[str, set[str]]]:
    """一节里够长的句子和它的两字组。标题行不算。"""
    out = []
    for line in section.splitlines():
        if line.startswith("#"):
            continue
        for match in _SENTENCE.finditer(line):
            sentence = match.group(0).strip()
            bare = _bare(sentence)
            if len(bare) >= ECHO_MIN_CHARS:
                out.append((sentence, _pairs(bare)))
    return out


def _heading(section: str) -> str:
    return section.split("\n", 1)[0].lstrip("# ").strip()


def _flag(sentence: str, problem: str) -> dict:
    return {"sentence": sentence, "refs": [int(n) for n in _REF.findall(sentence)], "problems": [problem]}


def echoes(opening: str, sections: list[str]) -> list[dict]:
    """开头里照抄某一节的句子：两字组有 ECHO_SHARE 以上和那一节的某一句相同。"""
    others = [(_heading(section), pairs) for section in sections for _, pairs in _sentences(section)]
    flags = []
    for sentence, pairs in _sentences(opening):
        for heading, theirs in others:
            if len(pairs & theirs) >= ECHO_SHARE * len(pairs):
                flags.append(_flag(sentence, f"和「{heading}」里的一句几乎一样：换成总起来说的一句，或者删掉"))
                break
    return flags


def repeats(section: str, earlier: list[str]) -> list[dict]:
    """这一节里又讲了一遍的句子：和前面几节或者这一节前面的一句，两字组有 REPEAT_SHARE 以上相同。"""
    others = [(f"「{_heading(text)}」", pairs) for text in earlier for _, pairs in _sentences(text)]
    flags = []
    for sentence, pairs in _sentences(section):
        for where, theirs in others:
            if len(pairs & theirs) >= REPEAT_SHARE * len(pairs):
                flags.append(_flag(sentence, f"{where}已经讲过差不多的一句：只是重复就删掉；"
                                             "这里要接着它往下讲的，只留往下讲的那半句"))
                break
        others.append(("这一节前面", pairs))
    return flags


def _sentence_at(text: str, at: int) -> str:
    start = max(text.rfind(mark, 0, at) for mark in "。！？\n") + 1
    ends = [found for mark in "。！？\n" if (found := text.find(mark, at)) >= 0]
    return text[start : (min(ends) + 1 if ends else len(text))].strip()


def verify(ask, text: str, everything: dict[int, dict], more: Callable[[str], list[dict]] | None = None) -> dict:
    """核一节。返回 {"text", "left", "log"}：改好的、改完还剩的毛病、这一步做了什么。

    more 是这一节另外要查的（开头查有没有照抄各节），和 problems 查出来的一起交给模型。
    """
    def found(current: str) -> list[dict]:
        return problems(current, everything) + (more(current) if more else [])

    before = found(text)
    numbers = sorted({int(n) for n in _REF.findall(text)} & set(everything))
    material = "\n\n".join(block(everything[n]) for n in numbers) or "（这一节没有引资料）"
    flagged = "\n".join(
        f"- 「{flag['sentence'][:80]}」：{'；'.join(flag['problems'])}" for flag in before
    ) or "（程序没查出毛病）"
    content = f"这一节\n\n{text}\n\n程序查出来的\n{flagged}\n\n引到的资料\n\n{material}"
    reply = ask(
        "verify",
        [{"role": "system", "content": prompts.VERIFY.format()}, {"role": "user", "content": content}],
        json_object=True,
    )
    fixed, applied, missed = apply_fixes(text, parse_fixes(reply))
    fixed = tidy(fixed)
    left = found(fixed)
    return {
        "text": fixed,
        "left": left,
        "log": {"found": before, "applied": applied, "missed": missed, "fine": _fine(reply), "left": left},
    }


def parse_fixes(reply: str) -> list[dict]:
    try:
        data = first_json_object(reply)
    except (ValueError, json.JSONDecodeError):
        return []
    out = []
    for raw in (data.get("fixes") or []) if isinstance(data, dict) else []:
        if isinstance(raw, dict) and str(raw.get("old") or "").strip():
            out.append({"old": str(raw["old"]).strip(), "new": str(raw.get("new") or "").strip(),
                        "why": str(raw.get("why") or "").strip()})
    return out


def _fine(reply: str) -> list[dict]:
    try:
        data = first_json_object(reply)
    except (ValueError, json.JSONDecodeError):
        return []
    return [item for item in (data.get("fine") or []) if isinstance(item, dict)] if isinstance(data, dict) else []


def apply_fixes(text: str, fixes: list[dict]) -> tuple[str, list[dict], list[dict]]:
    """照原句找到了才换，找不到的记进 missed。删掉一句时连它后面的空格一起去掉。"""
    applied, missed = [], []
    for fix in fixes:
        old = fix["old"]
        if old not in text:
            missed.append(fix)
            continue
        text = text.replace(old, fix["new"], 1)
        applied.append(fix)
    text = re.sub(r"[ \t]+\n", "\n", text)
    return text, applied, missed


# —— 7. 拼 ——


def renumber(body: str, everything: dict[int, dict]) -> tuple[str, list[dict]]:
    """出处照第一次出现的先后编成 1、2、3，资料里没有的编号去掉。同一句里重复的只留一个。"""
    order: dict[int, int] = {}

    def swap(match: re.Match) -> str:
        number = int(match.group(1))
        if number not in everything:
            return ""
        order.setdefault(number, len(order) + 1)
        return f"[{order[number]}]"

    body = _REF.sub(swap, body)
    body = re.sub(r"(\[\d{1,3}\])(?:\1)+", r"\1", body)
    cited = []
    for number, new in order.items():
        item = everything[number]
        cited.append({
            "n": new,
            "article_id": item["article_id"],
            "ord": item["ord"],
            "lang": item.get("lang") or "",
            "url": item["url"],
            "author": item["author"],
            "source": item["source"],
            "title": item["title"],
            "date": item["date"],
            "official": bool(item.get("official")),
            "text": item["text"],
        })
    return body, cited


def _parallel(function, values: list) -> list:
    if not values:
        return []
    with ThreadPoolExecutor(max_workers=min(WORKERS, len(values))) as pool:
        return list(pool.map(function, values))


def _dollars(usage: dict[str, dict]) -> float:
    total = 0.0
    for value in usage.values():
        total += dollars(int(value.get("prompt") or 0), int(value.get("completion") or 0))
    return total


def widener(conn, sources) -> Callable[[list[dict], int], None]:
    """给一节的资料补前后文。ask_gather.widen 要一条数据库连接，几节同时写时共用它，所以加锁。"""
    import threading

    lock = threading.Lock()

    def widen(items: list[dict], extra: int) -> None:
        with lock:
            ask_gather.widen(conn, sources, items, extra)

    return widen
