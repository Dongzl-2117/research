"""深市公司的「投资者关系活动记录表」→ 一问一答。

原件是一张大表：前几行是活动类别、参加的人、时间、地点，最后一格从头写到尾的是谈了什么，写不下的接到后面几页。
参加的人动辄几百个真名，不收；留下管理层介绍经营的那几段，和每一个问题连着回答。问题写成小标题，
切段以后问题跟着回答走，搜得到。各家怎么标问题不一样，照样子认（``_split``），和是哪家公司无关。不调模型。
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field

from researchlib.filings import QUESTION, NotWanted, pdf
from researchlib.filings.article import parse
from researchlib.filings.pdf import Block, Filing, join_text
from researchlib.filings.select import article_md

# 管理层自己先讲的那一段的小标题；问题的结尾，太长截断了的也算。
INTRO = "管理层介绍"
ASKS = ("？", "?", "……")
_NUMERALS = "一二三四五六七八九十"

# ---------------------------------------------------------------- 哪些是谈话内容

# 表里不是谈话内容的几行：活动类别、参加的人、时间、地点、接待的人、附件、日期、有没有涉及重大信息。
_ASIDE = re.compile(
    r"(?:投资者关系)?活动类别|(?:活动)?(?:参与|参加|与会|来访|参会)|(?:活动|会议|调研)?(?:时间|地点|日期|形式|方式)"
    r"|(?:上市)?公司(?:的)?(?:接待|参与|参会|出席)|接待人|附件|关于本次活动|(?:本次)?活动(?:过程中)?(?:所使用|是否)|是否涉及"
    r"|风险提示|备注|证券代码|编号")
_PEOPLE = re.compile(
    r"(?:活动)?(?:参与|参加|与会|来访|参会)|(?:上市)?公司(?:的)?(?:接待|参与|参会|出席)|接待人")
_CONTENT = re.compile(
    r"(?:投资者关系)?(?:活动|交流|会议|调研|沟通)*(?:的)?主要(?:内容|问题)"
    r"|(?:交流|问答|活动|谈论)(?:的)?内容|问答")
# 名单从这一行开始：「附件：参会机构名单」「附：……接入人员名单（包括使用手机号码或昵称参会）」「附件2」。
# 往后都不收，直到又问起问题来。
_ROLL = re.compile(
    r"(?:附件?\s*[一二三\d]*\s*[：:、]?\s*)?[^。？?]{0,40}"
    r"(?:名单|名录|信息表|人员姓名|(?:参会|与会|参加|参与|人员)(?:机构|人员|单位|明细|者))[^。？?]{0,30}"
    r"|附件?\s*[一二三\d]*\s*[：:]?|调研结束")
_HOUSE = re.compile(
    r"基金|证券|资管|资产|投资|资本|保险|银行|人寿|养老|信托|私募|理财|Capital|Asset|Securities|Management|Fund")
_PHONE = re.compile(r"(?<!\d)1\d{2}(?:\*{2,}\d{2,4}|\d{8})(?!\d)")


def _names_only(text: str) -> bool:
    """一串机构和人名：「甲乙投资王小明；丙丁证券李四；……」，或者一串遮了几位的手机号。"""
    if len(_PHONE.findall(text)) >= 2:
        return True
    marks = len(re.findall(r"[、；;，,]", text))
    crowded = marks >= 6 and marks * 14 >= len(text) and len(_HOUSE.findall(text)) * 3 >= marks
    return crowded and not re.search("[。？?]", text)


@dataclass
class _Piece:
    """谈话内容的一截：一段、一个小标题，或者表里的一格（几段挤在一起）。"""

    page: int
    text: str
    bold: bool = False
    cell: bool = False


def _pieces(blocks: Iterable[Block]) -> list[_Piece]:
    found: list[_Piece] = []
    started = False  # 那张大表开始了没有，前面是公司名和编号
    inside = False   # 表里没写行名的一格跟着上一行走：谈话内容接着收，名单接着不收
    roll = False     # 正在一串名单里
    for block in blocks:
        if block.kind != "t":
            text = block.text.strip()
            if not started or not text:
                continue
            if _ROLL.fullmatch(text):
                roll = True
            elif roll and _talks(text):
                roll = False
            if not roll and not _names_only(text):
                found.append(_Piece(block.page, text, block.kind == "h"))
            continue
        for row in block.table.rows:
            label, rest = row[0].strip(), " ".join(cell.strip() for cell in row[1:] if cell.strip())
            if label and len(label) <= 40 and _ASIDE.match(label):
                started, inside, roll = True, False, bool(_PEOPLE.match(label))
            elif label and len(label) <= 40 and _CONTENT.search(label):
                started, inside, roll = True, True, False
            elif roll and not _talks(f"{label} {rest}"):  # 名单里「姓名、机构名称」那张表
                continue
            elif label:  # 内容写在头一列的：「一、业绩解读：……」
                started, inside, roll = True, True, False
                rest = f"{label} {rest}".strip()
            if inside and rest and not _names_only(rest):
                found.append(_Piece(block.page, rest, cell=True))
    return _joined(found)


_ENDED = re.compile(r"[。！？?!；;：:…”）)】]$")


def _joined(pieces: list[_Piece]) -> list[_Piece]:
    """写到页底断开的那一段接上，加粗的问题断成两截的也接上。"""
    out: list[_Piece] = []
    for piece in pieces:
        last = out[-1] if out else None
        if last is not None and piece.page != last.page and not _ENDED.search(last.text) and not _begins(piece.text):
            asking = last.bold and _begins(last.text) and (piece.bold or re.search("[？?]", piece.text[:200]))
            if asking or last.bold == piece.bold or last.bold and len(piece.text) <= 4:
                last.text = join_text(last.text, piece.text)
                if len(piece.text) > 4:  # 后半截里可能连着回答，不能再当成整段加粗的
                    last.bold, last.cell = last.bold and piece.bold, last.cell or piece.cell
                continue
        out.append(piece)
    return out


# ---------------------------------------------------------------- 哪里是问题

_SAID = re.compile(
    rf"(?:问题\s*(?:[{_NUMERALS}百]{{1,4}}|\d{{1,3}})\s*[：:、.．]|(?<![A-Za-z])Q\s*\d{{0,3}}\s*[：:、.．]"
    r"|(?<![访提回疑学请])问\s*\d{0,3}\s*[：:]|提问\s*\d{0,3}\s*[：:])\s*")
_ANSWER = re.compile(
    r"(?:(?<![回问解])答(?:复)?\s*\d{0,3}\s*[：:]|(?<![A-Za-z])A\s*\d{0,3}\s*[：:、.．]"
    r"|(?:公司)?(?:回复|回答)\s*[：:])\s*")
# 「3.2025年空调业务占多少？」：点后面是数字的，写在一段开头才认。
_COUNTED = re.compile(r"(?:(?<![\d第A-Za-z（(.．])(\d{1,3})\s*(?:、|[.．](?!\d))|^(\d{1,3})[.．](?=\d))\s*")
_SENTENCE = r"(?:^|(?<=[。？?！!；;…）)”\"：:]))\s*"
_LETTERED = re.compile(rf"(?<!第)[（(]([{_NUMERALS}]{{1,3}})[)）]\s*、?\s*")
_SPELT = re.compile(rf"{_SENTENCE}([{_NUMERALS}]{{1,3}})、\s*")
# 没写问号的问题：「请介绍……」「公司如何做好市值管理」「几月份分红」「2024年毛利率变动情况及主要原因」。
_ASKS = re.compile(
    r"^(?:请|想|对于|关于)|多少|怎么|怎样|如何|何时|哪些|哪个|什么|为何|是否|能否|几[月季年个家]"
    r"|(?:吗|呢|情况|计划|规划|展望|进展|影响|原因|预期)[。]?$")


def _marks(text: str) -> bool:
    """这一截里有没有写明是问题的地方。"""
    return bool(_SAID.search(text) or _COUNTED.match(text) and re.search("[？?]", text))


def _begins(text: str) -> bool:
    """这一截是不是另起的一条：前面写着「问题三：」「8、」「（二）」。"""
    return any(pattern.match(text) for pattern in (_SAID, _COUNTED, _LETTERED, _SPELT))


def _talks(text: str) -> bool:
    """名单念完了，又说起话来。"""
    return bool(_marks(text) or re.search("[？?]|问答|回复", text))


def _number(text: str) -> int:
    if text.isdigit():
        return int(text)
    tens, ten, ones = text.partition("十")
    if not ten:
        return _NUMERALS.index(text) + 1 if len(text) == 1 else 0
    return (_NUMERALS.index(tens) + 1 if tens else 1) * 10 + (_NUMERALS.index(ones) + 1 if ones else 0)


@dataclass
class Exchange:
    """一个问题和它的回答。没人问、管理层自己讲的几段，asked 是 False，question 写的是那一节的标题，没有标题是空的。"""

    question: str
    page: int
    asked: bool = True
    answer: list[_Piece] = field(default_factory=list)

    @property
    def said(self) -> str:
        return "".join(piece.text for piece in self.answer)


def _asked(piece: _Piece, text: str) -> int:
    """问题到第几个字为止，后面接着就是回答。没写「答：」时，连着几句都是问句的算同一个问题。"""
    if answer := _ANSWER.search(text):
        return answer.start()
    if piece.bold:
        return len(text)
    end = 0
    for mark in re.finditer(r"[？?]+[）)”\"]?", text):
        if end and re.search(r"[。！!]", text[end:mark.start()]):
            break
        end = mark.end()
    if not piece.cell and len(text) - end <= (30 if end else 200):  # 「怎么这么慢？上次的资料都过期了」单独一段
        return len(text)
    if end:
        return end
    stop = re.search(r"[。！!]", text)
    return stop.end() if stop else len(text)


_TITLED = re.compile(rf"[（(]?[{_NUMERALS}]{{1,3}}[)）、]\s*")


def _title(piece: _Piece) -> str | None:
    """这一段是不是一节的标题：「二、投资者互动交流」「（二）销售方面」，加粗的短句。"""
    text = piece.text
    if piece.cell or len(text) > 45 or re.search(r"[。；;？?]", text) or not (piece.bold or _TITLED.match(text)):
        return None
    return _TITLED.sub("", text, count=1).strip("：: ")


def _split(pieces: list[_Piece]) -> list[Exchange]:
    """照这一份自己标问题的写法拆：写明「问题一：」「Q1：」「问：」的照它拆，没写的照编号，编号要一个接一个。"""
    whole = "\n".join(piece.text for piece in pieces)
    if len(_SAID.findall(whole)) >= 2:
        style = _SAID
    else:
        style = max((_COUNTED, _LETTERED, _SPELT), key=lambda pattern: sum(
            1 for piece in pieces for mark in pattern.finditer(piece.text) if _is_question(piece, mark)))
    found = [Exchange("", pieces[0].page if pieces else 1, asked=False)]
    last = 0
    for at, piece in enumerate(pieces):
        greeted = at + 1 < len(pieces) and bool(_GREETING.match(pieces[at + 1].text))
        cuts = []
        for mark in style.finditer(piece.text):
            if style is not _SAID:
                number = _number(mark.group(mark.lastindex))
                again = number == 1 and last > 1 and bool(found[-1].answer)
                # 有的编号漏了、写重了：单独起一段的，隔一两个也认。
                follows = last < number <= last + (3 if mark.start() == 0 and not piece.cell else 1)
                if not follows and not again or not (_is_question(piece, mark) or greeted and mark.start() == 0):
                    continue
                last = number
            cuts.append(mark)
        if not cuts and (title := _title(piece)) is not None:
            mark = None if style is _SAID else style.match(piece.text)
            number = _number(mark.group(mark.lastindex)) if mark else 0
            # 一问一答里加粗的小标题是回答的一部分；「二、投资者互动交流」和接着问题编号的是新的一节，里面的编号从头数。
            if found[-1].asked and not _SPELT.match(piece.text) and number != last + 1:
                found[-1].answer.append(_Piece(piece.page, title, bold=True))
            else:
                found.append(Exchange(title, piece.page, asked=False))
                last = number
            continue
        bounds = [*(mark.start() for mark in cuts), len(piece.text)]
        if head := piece.text[:bounds[0]].strip():
            _answer(found[-1], piece, head)
        for mark, end in zip(cuts, bounds[1:], strict=True):
            text = piece.text[mark.end():end].strip()
            cut = _asked(piece, text)
            if found[-1].asked and not found[-1].answer:  # 连着问了两个，一起答的
                found[-1].question += text[:cut].strip()
            else:
                found.append(Exchange(text[:cut].strip(), piece.page))
            if rest := text[cut:].strip():
                _answer(found[-1], piece, rest)
    return found


# 回答投资者留言的开头。上一段没写问号，也是投资者写来的。
_GREETING = re.compile(r"(?:尊敬的)?(?:各位)?投资者[，,：:]?\s*(?:您好|你好)")


def _is_question(piece: _Piece, mark: re.Match) -> bool:
    """编了号的这一条是不是问题：不远处有问号；或者单独一行的一句「请介绍……情况。」。"""
    text = piece.text[mark.end():]
    if answer := _ANSWER.search(text):
        text = text[:answer.start()]
    if asked := re.search("[？?]", text):
        return asked.start() <= 400
    alone = not piece.cell and mark.start() == 0 and len(text) <= 120
    return alone and bool(_ASKS.match(text))


# 表里几段挤成一段，下一节的标题留在了上一段末尾：「……同比增长14.5%。二、问答环节」。
_DANGLING = re.compile(
    rf"(?:^|(?<=[。；;！!]))\s*(?:[{_NUMERALS}]{{1,3}}、|[（(][{_NUMERALS}]{{1,3}}[)）])[^。？?！!；;：:，,]{{0,24}}$")


def _answer(exchange: Exchange, piece: _Piece, text: str) -> None:
    text = _ANSWER.sub("", text, count=1) if _ANSWER.match(text) else text
    text = _DANGLING.sub("", text.strip()).strip()
    if text and not _HOLLOW.fullmatch(text):
        exchange.answer.append(_Piece(piece.page, text))


# ---------------------------------------------------------------- 留哪些

_THANKS = r"(?:再次)?(?:非常)?(?:感谢|谢谢)(?:您|大家|各位)?"
_COURTESY = re.compile(
    rf"(?:尊敬的)?(?:投资者)?[，,]?您好[！!，,。]?|{_THANKS}[^。！!]{{0,24}}[。！!]?$"
    r"|(?:具体|相关|有关)?[^。；]{0,30}(?:请|敬请)(?:您)?(?:持续|继续|及时)?(?:关注|参阅|参见|查阅|留意)"
    r"[^。；]{0,60}(?:公告|报告|披露|信息)[^。；]{0,20}[。]?")
# 整段只有一句客套的不收。
_HOLLOW = re.compile(
    rf"(?:(?:尊敬的)?(?:各位)?投资者?[，,：:]?\s*)?(?:您好|你好)[！!，,。]?|{_THANKS}[^。！!]{{0,16}}[。！!]?")
_LEAST = 8


def _worth(exchange: Exchange) -> bool:
    """「感谢您的关注，请以公司公告为准」这样没回答什么的不收。"""
    left = exchange.said
    for part in re.split(r"(?<=[。！!])", left):
        if _COURTESY.fullmatch(part.strip()):
            left = left.replace(part, "")
    return len(_COURTESY.sub("", left)) >= _LEAST


HEAD = 60  # 小标题最多写这么长；问得长的，整个问题另写一段
_POLITE = re.compile(
    r"^(?:(?:尊敬的)?[^\s，,。？?]{0,8}?[，,]?(?:您好|你好|好)[，,！!。]\s*|[^，,。？?]{0,8}(?:董事长|总经理|总|董秘)[，,]\s*)?"
    r"(?:(?:麻烦|想)?(?:请问|问)(?:一下|下)?[，,：:]?)?\s*")


def _headline(question: str) -> str:
    """问题收成一行小标题：去掉开头的客套，太长的留到能断开的地方。"""
    text = _POLITE.sub("", question)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= HEAD:
        return text
    parts = re.split(r"(?<=[？?。；;])", text)
    asked = [part for part in parts if re.search("[？?]", part)]
    short = next((part.strip() for part in asked if 8 <= len(part.strip()) <= HEAD), "")
    if short:
        return short
    return re.sub(r"[，,、；;：:][^，,、；;：:]*$", "", text[:HEAD]) + "……"


def exchanges(filing: Filing) -> list[Exchange]:
    """这一份里值得收的一问一答，前面可能有管理层自己讲的几节。演示稿、扫描件不是记录表。"""
    if not any("活动类别" in cell for block in filing.blocks if block.kind == "t" for row in block.table.rows
               for cell in row):
        raise NotWanted("没有「投资者关系活动类别」那张表")
    found = [one for one in _split(_pieces(filing.blocks)) if one.answer and _worth(one)]
    said = [piece.text for one in found for piece in one.answer]
    if not found:
        raise NotWanted("没认出谈了什么")
    if not any(one.asked for one in found) and sum(len(text) < 20 for text in said) * 2 > len(said):
        raise NotWanted("附的是演示稿，字散在图上")
    return found


# 小标题和正文挤在一格里：「一、公司经营情况介绍2026年第三季度，……」。有的还写着是谁介绍的。
_OPENING = re.compile(
    r"^[一二三]、\s*(?:管理层|[^，。：]{1,4}(?:女士|先生))?(?:介绍)?公司(?:经营)?情况(?:介绍|说明)?(?=[^，。：；\s])")


def blocks_of(found: list[Exchange]) -> list[Block]:
    """写成文章的段落：问题是小标题，回答跟在下面。"""
    out: list[Block] = []
    for one in found:
        if one.answer and not one.asked:
            one.answer[0].text = _OPENING.sub("", one.answer[0].text)
        title = _headline(one.question) if one.asked else one.question or INTRO
        out.append(Block("h", one.page, title, 3, bold=True, last_page=one.page))
        if one.asked and len(one.question) > HEAD:
            out.append(Block("p", one.page, f"{QUESTION}{one.question}", last_page=one.page))
        for piece in one.answer:
            out.append(Block("h" if piece.bold else "p", piece.page, piece.text, 4 if piece.bold else 0,
                             bold=piece.bold, last_page=piece.page))
    return out


def convert(source, url: str = "") -> tuple[str, int]:
    """一份记录表 → (正文, 总页数)。"""
    filing = pdf.convert(source)
    return article_md(blocks_of(exchanges(filing)), url), filing.pages


def lead(body_md: str) -> str:
    """问了什么。一个问题也没有的（管理层自己讲的），是头一句话。"""
    parts = parse(body_md)
    asked = [part.text for part in parts if part.kind == "h" and part.text.endswith(ASKS)]
    return "".join(asked) or next((part.text for part in parts if part.kind == "p"), "").partition("。")[0]
