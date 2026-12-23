"""照提纲一节一节写（ask._by_sections）：提纲怎么拆，每一节给写的人看什么，写好怎么拼。

一个人一口气写七八节，手边是整份提纲和几十条资料，写到哪一节都想把记得的事实带上，结果一句一件事
（12-23 的「讲懂开市客」，回答 80、91、93）。提纲已经定好每一节用哪几件事，就一节交给一个人写，只给它这一节用到的
几条资料；别的几节讲什么从提纲里看得到，不会讲重。几节同时写，也比一口气写完快。

只有文字，不连库、不调模型。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from researchlib import ask_numbers, ask_quotes

_HEADING = re.compile(r"^##(?!#)[ \t]*(.+?)[ \t]*$", re.M)
_LEFT_OUT = re.compile(r"^[ \t]*(?:[-*][ \t]*)?\**不讲的\**[：:]", re.M)
_NEXT = "接着问"

OPENING = """这篇文章几个人同时写，一人写一节，照的是上面同一份提纲。你写开头：没有小标题的那一段，和写法里说
放在它下面的那张表。提纲里「开头」写着讲哪几件事。后面几节要讲的道理，这里点到就停。
只输出这一部分，不写小标题，不写「## 接着问」。"""

SECTION = """这篇文章几个人同时写，一人写一节，照的是上面同一份提纲。你写「{heading}」这一节，第一行是「## {heading}」，
下面是正文，提纲说这一节放表格的，放在里面。{length}原话放一两处。
{before}别的几节列的事有人在写，这里一件也不讲，要用到的时候当读者已经知道。这一节的问题答完就停。
只输出这一节{last}。"""
# 开头那段和它下面的表大约占这么多字，剩下的几节平分。
OPENING_CHARS = 300


@dataclass(frozen=True)
class Part:
    """提纲里的一节。heading 空着的是开头。"""

    heading: str
    plan: str


def told(plan: str) -> str:
    """提纲里要讲的部分：末尾「不讲的」那几行不算，那里标的资料不给写的人。"""
    left_out = _LEFT_OUT.search(plan)
    if not left_out:
        return plan
    after = _HEADING.search(plan, left_out.end())
    return plan[: left_out.start()] + (plan[after.start() :] if after else "")


def split(plan: str) -> list[Part]:
    """提纲拆成开头和几节，照原来的先后。一节也拆不出来是空的。"""
    plan = told(plan)
    found = list(_HEADING.finditer(plan))
    if not found:
        return []
    parts = [Part("", plan[: found[0].start()].strip())]
    for index, heading in enumerate(found):
        end = found[index + 1].start() if index + 1 < len(found) else len(plan)
        parts.append(Part(heading[1].rstrip("# \t"), plan[heading.end() : end].strip()))
    return parts


def uses(part: Part, passages: list[dict]) -> list[dict]:
    """这一节用到的几条资料。开头要把整件事说完，下面那张表也从各节里来，全给；提纲里没标编号的那一节也全给。
    算「每收 100 元」那笔账的一节，提纲没标也给公司自己的利润表（ask_books）。"""
    cited = set(ask_quotes.cited(part.plan)) if part.heading else set()
    counts = ask_numbers.per_hundred(f"{part.heading}\n{part.plan}")
    used = [item for item in passages if item["n"] in cited or (counts and item.get("books"))]
    return used if cited else passages


def instruction(parts: list[Part], index: int, size: tuple[int, int] = (0, 0)) -> str:
    """跟在资料后面的话：这个人写哪一节，写多长，前一节讲到哪里。size 是整篇最少、最多多少字（ask_forms.size）。"""
    part = parts[index]
    if not part.heading:
        return OPENING
    before = parts[index - 1]
    lead = f"前面那一节是「{before.heading}」" if before.heading else "前面是文章的开头"
    asked = re.search(r"^[ \t]*(?:[-*][ \t]*)?\**接下去\**[：:][ \t]*(.+)$", before.plan, re.M)
    if asked:
        lead += f"，读者读完在想：{asked[1].strip()}"
    least, most = (max(0, chars - OPENING_CHARS) // (len(parts) - 1) // 10 * 10 for chars in size)
    values = {
        "{heading}": part.heading,
        # 篇幅跟着资料走的几种（400 到 1800 字），平分下来的下限没有意义，只说上限。
        "{length}": (f"写 {least} 到 {most} 字，" if least >= 150 else f"最多 {most} 字，") if most else "",
        "{before}": f"{lead}。从这里接着讲。",
        "{last}": "，和写法里说的「## 接着问」那三行" if index == len(parts) - 1 else "，不写「## 接着问」",
    }
    return re.sub(r"\{[a-z]+\}", lambda match: values[match.group()], SECTION)


def fitted(text: str, parts: list[Part], index: int) -> str:
    """交回来的一节只留它该写的：开头不带小标题，一节只有它自己的小标题，「接着问」只跟在最后一节后面。"""
    text = text.strip()
    found = list(_HEADING.finditer(text))
    part = parts[index]
    if not part.heading:
        return (text[: found[0].start()] if found else text).strip()
    asks = next((item for item in found if item[1].startswith(_NEXT)), None)
    follow = text[asks.start() :].strip() if asks and index == len(parts) - 1 else ""
    body = text[: asks.start()] if asks else text
    own = [item for item in found if item is not asks and item.start() < len(body)]
    if own:
        # 前面的开场白、后面替别人写的几节都不要。
        body = body[own[0].end() : own[1].start() if len(own) > 1 else len(body)]
    if not body.strip():
        return ""
    return "\n\n".join(piece for piece in (f"## {part.heading}", body.strip(), follow) if piece)
