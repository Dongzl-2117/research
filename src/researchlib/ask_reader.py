"""写完先请一位没读过资料的读者读一遍：哪句读不懂，哪一步接不上，哪笔账算不拢，记下来交给改稿的那一步。

12-23 写的「讲懂开市客这门生意」（回答 73），逐句对原文都对得上，有两处却读不下去。「它自己只取 3% 的净利，对手的进货价
就不止它这 3%」，作者原来讲的是对手进货贵出来的比 3% 还多，照开市客的价钱卖，卖一件亏一件，压成一句谁也看不懂。
卖货那本账 12% 减 9% 正好是净利 3%，后面又说七成利润来自会员费，会员费算在哪里没有讲。写的和改的手边都摆着资料，
自己省掉了什么自己看得懂，所以觉得没有问题。

所以另问一次：只给文章，不给资料，也不给出处，它卡住的地方就是读者会卡住的地方。它只管指出来，怎么改由看得到资料的
那一步定（ask_style.EDIT）。记下了什么在 stats.reader。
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


def notes(stuck: list[tuple[str, str]]) -> str:
    """写给改稿的人看的几行：原句的开头，卡在哪里。"""
    return "\n".join(
        f"- 「{sentence[:LEAD_CHARS]}{'……' if len(sentence) > LEAD_CHARS else ''}」：{why}" for sentence, why in stuck
    )
