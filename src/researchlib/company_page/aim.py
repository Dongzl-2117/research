"""出处对准：一句话标的是这一段，写着它的却是隔壁那一段，就改标隔壁那一段。不调模型。

写页面时模型看到的每一段都带着上文下文，编号只有中间这一段的，话从下文来的也标成了这一段。读者点开，底色标着的那段里
没有这句话。2027-01-02 量腾讯一页：386 处里有 37 处偏了一两段。照字面比就认得出来：一句话的两字组合（少见的算得重）在
隔壁那一段里的，比在标着的这一段里多出一截。

句子里的数只写在标着的这一段里的，这一段不丢：隔壁那一段也写着别的数，两段都标；没有，就不动。
"""

from __future__ import annotations

import copy
import math
import re
from collections import Counter
from collections.abc import Callable, Mapping

from researchlib.company_page.crosscheck import REF, SENTENCE, Key, Numbered, mark, slots

BESIDE = 2  # 前后看几段
# 隔壁那一段要写着这句话的这么多，还要比标着的这一段多这么多。标着的这一段已经写着 HELD 这么多的不动：财报里挨着的两段
# 常用一样的词讲两件事（新房、存量房的交易额）。
ENOUGH, BETTER, HELD = 0.4, 0.25, 0.55
# 句子里的数，年份另算：年份常是文章发表的那一年，哪一段碰巧写着都行。
_FIGURE = re.compile(r"\d[\d,]*(?:\.\d+)?")
_YEAR = re.compile(r"(?:19|20)\d\d")
_RUN = re.compile(r"(?:\[\d{1,4}\])+")
# 几段（文章, 块号） → 每一段连同前后 BESIDE 段。
Beside = Callable[[set[Key]], dict[Key, dict]]


def aim(body: Mapping, sources: Mapping[str, dict], beside: Beside) -> tuple[dict, dict[str, dict], list[dict]]:
    """(对准的一份, 补上新标的那几段的 sources, 改了哪几处)。"""
    body = copy.deepcopy(dict(body))
    numbered = Numbered()
    places = list(slots(body))
    texts = [mark(paras[at], sources, numbered) for paras, at in places]
    near = beside({_key(item) for item in numbered.items.values()})
    pairs = {key: _pairs(item["text"]) for key, item in near.items()}
    pairs |= {_key(item): _pairs(item["text"]) for item in numbered.items.values()}
    spread = Counter(pair for one in pairs.values() for pair in one)
    worth = {pair: math.log((len(pairs) + 1) / (count + 0.5)) for pair, count in spread.items()}
    rare = math.log((len(pairs) + 1) / 0.5)
    sources, moves = dict(sources), []

    def fits(said: set[str], key: Key) -> float:
        whole = sum(worth.get(pair, rare) for pair in said)
        return sum(worth[pair] for pair in said if pair in pairs[key]) / whole if whole else 0.0

    def better(part: str, said: set[str], number: int, others: set[Key]) -> list[int]:
        at = _key(numbered.items[number])
        found = [(fits(said, key), key) for step in range(-BESIDE, BESIDE + 1)
                 if step and (key := (at[0], at[1] + step)) in near]
        score, key = max(found, default=(0.0, at))
        has = fits(said, at)
        if score < ENOUGH or has >= HELD or score - has < BETTER or key in others:
            return [number]
        ours, theirs = _figures(numbered.items[number]["text"]), _figures(near[key]["text"])
        wrote = {one for one in _figures(part) if not _YEAR.fullmatch(one)}
        lost = wrote & ours - theirs
        if lost and not wrote & theirs - ours:
            return [number]
        if (moved := numbered.found(near[key])) is None:
            return [number]
        sources[numbered.url[moved]] = numbered.items[moved]
        return [number, moved] if lost else [moved]

    def sentence(match: re.Match) -> str:
        text, out, last = match[0], [], 0
        for run in _RUN.finditer(text):
            part = text[last:run.start()]
            numbers = [int(n) for n in REF.findall(run[0])]
            keys = {_key(numbered.items[n]) for n in numbers if n in numbered.items}
            said = _pairs(part)
            now = [to for n in numbers
                   for to in (better(part, said, n, keys) if said and n in numbered.items else [n])]
            if now != numbers:
                moves.append({"said": part, "was": [numbered.url.get(n) for n in numbers],
                              "now": [numbered.url.get(n) for n in now]})
            out += [part, *(f"[{n}]" for n in dict.fromkeys(now))]
            last = run.end()
        return "".join([*out, text[last:]])

    for (paras, at), text in zip(places, texts, strict=True):
        if (done := SENTENCE.sub(sentence, text)) != text:
            paras[at] = numbered.linked(done)
    return body, sources, moves


def _key(item: Mapping) -> Key:
    return item["article_id"], item["ord"]


def _figures(text: str) -> set[str]:
    """一位数的不算：「2 家」「3 年」哪一段都有。"""
    return {bare for one in _FIGURE.findall(text) if len(bare := one.replace(",", "")) > 1}


def _pairs(text: str) -> set[str]:
    plain = re.sub(r"[\W_]+", "", text).lower()
    return {plain[at:at + 2] for at in range(len(plain) - 1)}
