"""写完先请一位没读过资料的读者读一遍：哪句读不懂，哪一步接不上，哪笔账算不拢，记下来交给改稿的那一步。

12-23 写的「讲懂开市客这门生意」（回答 73），逐句对原文都对得上，有两处却读不下去。「它自己只取 3% 的净利，对手的进货价
就不止它这 3%」，作者原来讲的是对手进货贵出来的比 3% 还多，照开市客的价钱卖，卖一件亏一件，压成一句谁也看不懂。
卖货那本账 12% 减 9% 正好是净利 3%，后面又说七成利润来自会员费，会员费算在哪里没有讲。写的和改的手边都摆着资料，
自己省掉了什么自己看得懂，所以觉得没有问题。

所以另问一次：只给文章，不给资料，也不给出处，它卡住的地方就是读者会卡住的地方。它只管指出来，怎么改由看得到资料的
那一步定（ask_style.EDIT）。记下了什么在 stats.reader。

有两种毛病不用问，程序数得出来（crowded、scattered）：一段里堆了十几个数，读完一个也记不住；一段几十个字，一句一件事，
哪件也没讲完。和读者记下的一起交给改稿的那一步（asks）。
"""

from __future__ import annotations

import re

from researchlib import ask_quotes
from researchlib.ask_quotes import HEADING, NEXT_HEADING, VERDICT

# 一篇最多记这么多处，每处最多这么多字。
MOST = 12
NOTE_CHARS = 160
# 给改稿的人看原句的开头，找得到是哪一句就行。
LEAD_CHARS = 60
# 一段里有这么多个数，读者读完一个也记不住。12-23 的「讲懂泡泡玛特」（回答 79）海外和现在的价钱两段各有 18 个，
# 示例里除了算账的那两段，最多 7 个。
CROWD = 9
# 一段不到这么多字，每句平均不到 SHORT 个字，说的又是两处以上资料里的事，多半是一句一件事排在一起。
# 同一天写的「讲懂开市客」（80）22 段里有 12 段这样，读着散；「讲懂泡泡玛特」一段也没有。
THIN = 130
SHORT = 33
_WHEN = re.compile(r"(?:19|20)\d\d\s*年|(?:19|20)\d\d(?=\s*[到至~-])|\d{1,2}\s*[月日]")
_NUMBER = re.compile(r"(?<![A-Za-z\d.])\d[\d,]*(?:\.\d+)?")
# 「数字来自[1][2]。」去掉标记只剩半句，读者会问来自哪里。
_SOURCE_ONLY = re.compile(r"[^，。；]{0,12}(?:来自|出自|来源|见)[：:。]*")


def numbered(answer: str) -> tuple[str, list[str]]:
    """读者看到的样子：标记和只写出处的句子去掉，每句前面写上编号，「接着问」不要。返回 (文章, 各句)。"""
    out: list[str] = []
    said: list[str] = []
    for line in answer.split("\n"):
        heading = HEADING.match(line)
        if heading and heading[2] == NEXT_HEADING:
            break
        if heading or not line.strip() or ask_quotes.is_rule(line) or VERDICT.match(line):
            out.append(line)
            continue
        spans = [(0, len(line))] if ask_quotes.is_row(line) else ask_quotes.sentences(line)
        pieces = []
        for start, end in spans:
            text = ask_quotes.plain(line[start:end]).strip()
            if _SOURCE_ONLY.fullmatch(text):
                continue
            said.append(text)
            pieces.append(f"<{len(said)}> {text}")
        out.append(" ".join(pieces))
    return "\n".join(out).strip(), said


def parse(text: str, count: int) -> dict[int, str] | None:
    """它交回来的 {第几句: 卡在哪里}，先写的更要紧，照原来的先后。不是 JSON 是 None。"""
    data = ask_quotes.reply_object(text)
    if data is None:
        return None
    found = {
        int(key): " ".join(value.split())[:NOTE_CHARS]
        for key, value in data.items()
        if str(key).isdigit() and 1 <= int(key) <= count and isinstance(value, str) and value.strip()
    }
    return dict(list(found.items())[:MOST])


def _paragraphs(answer: str) -> list[tuple[str, int, int, int]]:
    """每段是什么（标记去掉）、有几个数、几句话、标了几处资料。日期和式子不算数，表格、小标题、「接着问」不算段。"""
    out = []
    for line in answer.split("\n"):
        heading = HEADING.match(line)
        if heading and heading[2] == NEXT_HEADING:
            break
        if heading or not line.strip() or ask_quotes.is_row(line) or ask_quotes.is_rule(line) or VERDICT.match(line):
            continue
        text = ask_quotes.plain(line).strip()
        numbers = len(_NUMBER.findall(_WHEN.sub("", text)))
        out.append((text, numbers, len(ask_quotes.sentences(line)), len(set(ask_quotes.cited(line)))))
    return out


def crowded(answer: str) -> list[tuple[str, str]]:
    """数堆得太多的几段：[(这一段, 有几个数)]，照文章里的先后。"""
    return [(text, f"有 {numbers} 个数") for text, numbers, _said, _refs in _paragraphs(answer) if numbers >= CROWD]


def scattered(answer: str) -> list[tuple[str, str]]:
    """一句一件事、哪件也没讲完的几段：[(这一段, 多少字里有几句话)]，照文章里的先后。开头那段有自己的写法，不算。"""
    return [
        (text, f"{len(text)} 个字里 {said} 句话，出自 {refs} 处资料")
        for text, numbers, said, refs in _paragraphs(answer)[1:]
        if numbers < CROWD and refs > 1 and said > 2 and len(text) < min(THIN, SHORT * said)
    ]


def asks(draft: str, stuck: list[tuple[str, str]]) -> str:
    """附在稿子后面、写给改稿的人看的：读者卡住的地方，和程序数出来的两种段落。都没有是空字符串。"""
    parts = (
        ("读者卡住的地方：", stuck),
        (
            "数太多的几段，读完一个也记不住。每段留最说明问题的三四个，和算完一笔账要用的，只为报数写的半句都删掉：",
            crowded(draft),
        ),
        (
            "一句一件事的几段，几件事排在一起，哪件也没讲完。每段挑最要紧的一件，照资料把它为什么这样、带来什么结果讲完，"
            "讲到一百多字；别的并进讲同一件事的段，并不进的删掉：",
            scattered(draft),
        ),
    )
    return "".join(f"{what}\n\n{notes(found)}\n\n\n" for what, found in parts if found)


def notes(stuck: list[tuple[str, str]]) -> str:
    """写给改稿的人看的几行：原句的开头，卡在哪里。"""
    return "\n".join(
        f"- 「{sentence[:LEAD_CHARS]}{'……' if len(sentence) > LEAD_CHARS else ''}」：{why}" for sentence, why in stuck
    )
