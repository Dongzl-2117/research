"""写完先请一位没读过资料的读者读一遍：哪句读不懂，哪一步接不上，哪笔账算不拢，记下来交给改稿的那一步。

12-23 写的「讲懂开市客这门生意」（回答 73），逐句对原文都对得上，有两处却读不下去。「它自己只取 3% 的净利，对手的进货价
就不止它这 3%」，作者原来讲的是对手进货贵出来的比 3% 还多，照开市客的价钱卖，卖一件亏一件，压成一句谁也看不懂。
卖货那本账 12% 减 9% 正好是净利 3%，后面又说七成利润来自会员费，会员费算在哪里没有讲。写的和改的手边都摆着资料，
自己省掉了什么自己看得懂，所以觉得没有问题。

所以另问一次：只给文章，不给资料，也不给出处，它卡住的地方就是读者会卡住的地方。它只管指出来，怎么改由看得到资料的
那一步定（ask_style.EDIT）。记下了什么在 stats.reader。

有四种毛病不用问，程序数得出来：一段里堆了十几个数，读完一个也记不住（crowded）；一段几十个字，一句一件事，哪件也没讲完
（scattered）；前面讲过的一句，后面又讲一遍（repeated）；账是拿一笔不合常理的税凑平的（taxed）。和读者记下的一起交给
改稿的那一步（asks）。

改稿的那一步会偷懒：告诉它哪几段数太多，它把一段拆成五段，每段一句话，数是不多了，读着更散（87）。所以改完由程序把
一两句就断开的段并回去（joined）。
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
# 比这长的，排着 MANY 件以上、出自三处以上资料的也算：「开市客和山姆」（88）10 段里有 7 段这样，最长的一段 16 句，
# 报完销售额报净利润，报完净利润报会员数。几篇示例里一段也没有。
THIN = 130
SHORT = 33
MANY = 5
# 两句话里接连四个字（一个英文词、一个数算一个字）都一样的地方占到一半，讲的就是同一件事；两三个数也一样的，少一些也算。
# 12-23 的「方伟对泡泡玛特的看法怎么变的」（85）最后一节把中报那几个数、检验对错的那个办法各又写了一遍。量过当天写的
# 44 稿，报出来的 9 处都是真的重复。不到 RUNS 截的短句不比。
SAME = 0.5
RUNS = 14
# 不到 STUB 个字的段，和挨着的并成一段，并起来不超过 FULL 个字。写的规矩是一段 100 到 250 字。87 改完 27 段里有 13 段
# 不到 STUB 个字，别的稿子最多两段。
STUB = 70
FULL = 280
# 税占扣税以前利润的多少还算平常。美国和内地的公司多在两成到两成五，有优惠的低到一成出头。
# 12-23 的「讲懂开市客」（91）毛利率、费用率、净利率取自三处约数，减出来的税占到 36%，它实际交的是四分之一。
TAX_SHARE = (0.1, 0.32)
_WHEN = re.compile(r"(?:19|20)\d\d\s*年|(?:19|20)\d\d(?=\s*[到至~-])|\d{1,2}\s*[月日]")
_NUMBER = re.compile(r"(?<![A-Za-z\d.])\d[\d,]*(?:\.\d+)?")
_LETTER = re.compile(r"[A-Za-z]+|\d+(?:\.\d+)?|[\u3400-\u9fff]")
_LISTED = re.compile(r"\s*(?:[-*•]|\d{1,2}[.、)）])\s")
_YUAN = re.compile(r"(?:约\s*)?(\d+(?:\.\d+)?)\s*元?")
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
        if numbers < CROWD and refs > 1 and said > 2 and len(text) < SHORT * said
        and (len(text) < THIN or said >= MANY and refs > 2)
    ]


def joined(answer: str) -> str:
    """一两句话就断开的几段并成一段，字和标记都不动。只并同一节里挨着的正文；开头那段、分点的几行不动。"""
    out: list[str] = []
    last = 0  # 上一块是正文的有多少字，不是正文是 0。
    opened = False
    for block in answer.split("\n\n"):
        body = not (
            "\n" in block or HEADING.match(block) or ask_quotes.is_row(block) or ask_quotes.is_rule(block)
            or VERDICT.match(block) or _LISTED.match(block) or not block.strip()
        )
        chars = len(ask_quotes.plain(block).strip()) if body and opened else 0
        if last and chars and min(last, chars) < STUB and last + chars <= FULL:
            out[-1] = out[-1].rstrip() + block.strip()
            last += chars
            continue
        out.append(block)
        last, opened = chars, opened or body
    return "\n\n".join(out)


def _shape(text: str) -> tuple[set[tuple[str, ...]], set[str]]:
    """一句话里接连四个字的各截，和写到的数。日期不算：同一个月的两件事不是一件事。"""
    text = _WHEN.sub("", text)
    letters = _LETTER.findall(text)
    return set(zip(letters, letters[1:], letters[2:], letters[3:], strict=False)), set(_NUMBER.findall(text))


def repeated(answer: str) -> list[tuple[str, str]]:
    """前面讲过、后面又讲一遍的几句：[(后面这一句, 前面哪一句写过)]。开头那段本来就是全篇的缩写，不算。"""
    found: list[tuple[str, str]] = []
    before: list[tuple[str, set, set]] = []
    for paragraph, *_counts in _paragraphs(answer)[1:]:
        for start, end in ask_quotes.sentences(paragraph):
            text = paragraph[start:end].strip()
            runs, numbers = _shape(text)
            if len(runs) < RUNS:
                continue
            for was, their_runs, their_numbers in before:
                same = len(runs & their_runs) / min(len(runs), len(their_runs))
                if same >= SAME - 0.1 * min(len(numbers & their_numbers), 2):
                    found.append((text, f"前面写过「{was[:LEAD_CHARS]}」"))
                    break
            before.append((text, runs, numbers))
    return found


def taxed(answer: str) -> list[tuple[str, str]]:
    """「每收 100 元」那张表里，税是拿别的几格减出来的、占得又不合常理的几行：[(这一行, 税占多少)]。

    税从资料里取、写着出处的，和拿两个数相除算出来的，占多少都不算。
    """
    found: list[tuple[str, str]] = []
    for head, *rows in ask_quotes.accounts(answer):
        column = next((at for at, name in enumerate(head) if "税" in name), 0)
        for cells in rows if 0 < column < len(head) - 1 else []:
            sums = [mark["sum"] for mark in ask_quotes.marks(cells[column]) if mark["sum"]]
            tax, left = (_YUAN.fullmatch(ask_quotes.plain(cells[at]).strip()) for at in (column, -1))
            if not sums or re.search(r"[/÷]", sums[0]) or not tax or not left:
                continue
            share = float(tax[1]) / max(float(tax[1]) + float(left[1]), 0.01)
            if not TAX_SHARE[0] <= share <= TAX_SHARE[1]:
                row = "，".join(ask_quotes.plain(cell).strip() for cell in cells)
                found.append((row, f"税 {tax[1]} 元，占扣税以前利润的 {share:.0%}"))
    return found


def asks(draft: str, stuck: list[tuple[str, str]]) -> str:
    """附在稿子后面、写给改稿的人看的：读者卡住的地方，和程序数出来的四种。都没有是空字符串。"""
    parts = (
        ("读者卡住的地方：", stuck),
        (
            "「每收 100 元」那张表里，税是拿别的几格减出来的，占得不合常理。公司一般交扣税以前利润的一成半到两成五，"
            "差得远，是毛利率、费用率、净利率不是同一处、同一年的数。从资料里换一套对得上的重算，表和正文里照它算的几句"
            "一起改；换不了就去掉税那一格，只算到扣税以前，最后一格的表头写成「扣税以前剩下」：",
            taxed(draft),
        ),
        (
            "数太多的几段，读完一个也记不住。每段留最说明问题的三四个，和算完一笔账要用的，只为报数写的半句都删掉。"
            "一段还是一段，不拆成几段；一件事后来怎样了，要留着：",
            crowded(draft),
        ),
        (
            "一句一件事的几段，几件事排在一起，哪件也没讲完。每段挑最要紧的一两件，照资料把它为什么这样、带来什么结果讲完，"
            "讲到一百多字；别的并进讲同一件事的段，并不进的删掉：",
            scattered(draft),
        ),
        (
            "又讲一遍的几句，前面已经写过。只留讲得最全的那一处，别处删掉，删了接不上的，换成那一节自己要讲、前面没讲过的：",
            repeated(draft),
        ),
    )
    return "".join(f"{what}\n\n{notes(found)}\n\n\n" for what, found in parts if found)


def notes(stuck: list[tuple[str, str]]) -> str:
    """写给改稿的人看的几行：原句的开头，卡在哪里。"""
    return "\n".join(
        f"- 「{sentence[:LEAD_CHARS]}{'……' if len(sentence) > LEAD_CHARS else ''}」：{why}" for sentence, why in stuck
    )
