"""美股公司在两份财报之间自己登的 8-K、6-K → 讲事情的那几段。原文是英文，留下的一个字不动。

英伟达换掉又请回黄仁勋、谷歌增发 800 亿美元、超威拿股份换 OpenAI 的订单、星巴克关店裁人，哪天、什么条件，第一手的只有
这几份。港股、A 股的在 ``updates``、``updates_cn``，收什么、摆在哪里是一样的。

8-K 照规则分条目：5.02 是换人，2.05 是关店裁员，1.01 是签了要紧的合同；目录里写着这一份有哪几条，只有业绩、发债、投票
结果的不用打开（``worth_opening``）。打开以后再挑（``wanted``）：换人只要换一把手、管钱的、管经营的；发债、每季照发的股息、
高管卖股票的安排、换会计主管、走到哪一步的手续不要。6-K 没有条目，照题目挑。

再剪（``told``）：新闻稿从题目起，到「关于某某公司」、前瞻性陈述、联系人为止；主文件里只留条目底下说事的几段：高通给亚马逊
的认股权证多少股、什么价、买满多少才给，新闻稿里没有，只写在这里。
"""

from __future__ import annotations

import re
import textwrap
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import NamedTuple

from researchlib.filings import NotWanted, sec_html
from researchlib.filings.pdf import Block, table_md

REPORT = "8-K"
FORMS = (REPORT, "6-K")
# 主文件和几个附件接成一份交给转换程序：每个附件前面写一行，是第几号附件。
SEAM = re.compile(rb"\n<!--exhibit (99[.\d]*)-->\n")


def seam(number: str) -> bytes:
    return f"\n<!--exhibit {number}-->\n".encode()


# ---------------------------------------------------------------- 挑哪几份

# 句末。「Netflix, Inc.」「No. 1」「U.S.」后面的不是。
_SENTENCES = re.compile(
    r"(?<=[.!?”])(?<!\bInc\.)(?<!\bCorp\.)(?<!\bCo\.)(?<!\bLtd\.)(?<!\bNo\.)(?<!\bMr\.)(?<!\bMs\.)(?<!\bMrs\.)(?<!\bDr\.)(?<!\bJr\.)(?<!\b[A-Z]\.)(?<!\b[ap]\.m\.)\s+(?=[“\"]?[A-Z])")

# 业绩、贷款发债、股东权利、章程、投票结果、提名的截止日、附件：光这几条的不用打开。
_ROUTINE = frozenset({"2.02", "2.03", "3.03", "5.03", "5.07", "5.08", "9.01"})
_RESULTS, _LISTING, _PEOPLE = "2.02", "3.01", "5.02"


def worth_opening(form: str, items: str) -> bool:
    """光看目录要不要取下来。items 是目录里写的条目：「5.02,9.01」。更正版（8-K/A）不看。"""
    return form in FORMS and (form != REPORT or bool({one.strip() for one in items.split(",")} - _ROUTINE - {""}))


# 一把手、管钱的、管经营的、董事长。「Vice President」不算。
_TOP = re.compile(
    r"\bchief (?:executive|financial|operating) officer|\bC[EFO]O(?:s|[’']s)?\b|(?<!vice )(?<!vice-)\bpresident\b"
    r"|\bexecutive chair|\bchair(?:man|woman|person)?\b(?! of the (?:audit|compensation|nominating|human|risk))", re.I)
_MOVES = re.compile(
    r"\b(?:succe(?:ed|ssor)|appoint|elect|transition|step(?:ping|s)? down|resign|retire|depart|reinstat|named|terminat"
    r"|will become|will cease|elimination|leadership changes|names|becomes)", re.I)
# 开头就在说待遇、早就公布过的，整条不看。
_NOT_NEWS = re.compile(
    r"previously announced|(?:letter|employment|offer) agreement|amendment|compensation|incentive|bonus"
    r"|equity awards?|board of directors[^.]{0,80}(?:approved|adopted)|^.{0,60}\bas announced by"
    r"|^.{0,90}, a (?:member|director) of", re.I)
# 这一句说的只是进、出董事会。
_ON_THE_BOARD = re.compile(
    r"general counsel|as a (?:member|director)|to serve as a member|not (?:to )?stand|size of the board|to its board"
    r"|to (?:the )?board of directors|board appointment|director retirement", re.I)
_BOOKS = re.compile(r"\b(?:chief|principal) accounting officer|\bcontroller\b", re.I)
# 创始人不当董事长了，写的是「不再参选董事」。
_LEAVES_THE_CHAIR = re.compile(r"chair\w* of the board until", re.I)
# 给一把手的奖励，看的是生意做到多大：博通的看人工智能收入，特斯拉的是为了留人。
_TIED = re.compile(r"\bAI(?:-related)? revenue|\binterim award", re.I)


def _new_top(blocks: Sequence[Block], headline: str) -> bool:
    """换了一把手、管钱的、管经营的、董事长。先看头一段说的是不是这件事，再把头三句逐句看：头一句说董事，第二句才说到创
    始人的也有。"""
    text = _text(blocks)
    if _LEAVES_THE_CHAIR.search(text) or _TIED.search(text):
        return True
    said = next((one.text for one in blocks if one.kind == "p" and len(one.text) >= 80), text)[:420]
    top, books = _TOP.search(said), _BOOKS.search(said)
    if books and (not top or books.start() < top.start()):
        return False
    lines = [headline] if _NOT_NEWS.search(said) else [headline, said, *_SENTENCES.split(text)[:3]]
    return any(_TOP.search(one) and _MOVES.search(one) and not (_NOT_NEWS.search(one) or _ON_THE_BOARD.search(one))
               for one in lines)


# 借钱的、发优先股的。
_DEBT = re.compile(
    r"aggregate principal amount|senior (?:unsecured )?notes|notes due|credit (?:agreement|facilit)|term loan"
    r"|tender offer|bond offering|officers[’'] certificate|debt securities|subordinated notes|bridge commitment"
    r"|underwriting agreement|pricing agreement|depositary shares|\bto redeem\b", re.I)
# 靠增发股票、发可转债筹一大笔钱的要。
_EQUITY = re.compile(
    r"equity capital raise|equity distribution|common stock offering|convertible (?:senior notes|preferred)", re.I)
_SMALL = re.compile(
    r"(?<!special )(?:cash )?dividend of \$|quarterly (?:cash )?dividend|10b5-1|prospectus"
    r"|selling (?:security|stock)holders?|indemnification agreement|letter to shareholders|settlement"
    r"|correct an error|principal executive offices|mini-tender|not to nominate|nominat(?:ed|ion) (?:to|of|for|by)"
    r"|to nominate|resignation policy|consent of|pro forma|non-gaap|\bpresentation|slides|financial results"
    r"|company update|stress test|directors? of the board|completed the issuance and sale"
    r"|consistent with the previously announced", re.I)
# 整段里写着：照新的分部口径把以前的数重列一遍；改一改早先那份合同。
_FOLLOWS = re.compile(r"\brecast\b|to update historical|\bamendment no\.", re.I)
# 授权再回购多少钱，和股息写在一起的也要；重分业务，写在演示稿里的也要。
_BUYS_BACK = re.compile(
    r"authoriz\w+[^.]{0,80}repurchase|reauthoriz\w+[^.]{0,40}repurchase"
    r"|change in (?:reportable|operating) segments", re.I)


def wanted(said: Mapping[str, Sequence[Block]], headline: str) -> bool:
    """这一份说的是不是公司的大事。said：8-K 的条目 → 它底下写了什么；headline：附的新闻稿的题目。"""
    if _PEOPLE in said and _new_top(said[_PEOPLE], headline):
        return True
    # 只说「见附件」的不看：7.01 多半是这样。
    told = {item: _text(blocks) for item, blocks in said.items()
            if item not in _ROUTINE and item != _PEOPLE and not (_PEOPLE in said and item == "7.01")
            and any(one.kind != "h" for one in _facts(blocks, people=False))}
    if _LISTING in told:
        return True
    if not told and (_PEOPLE in said or not headline):
        return False
    opening = " ".join((headline, *(text[:420] for text in told.values())))
    if _EQUITY.search(opening) or _BUYS_BACK.search(opening):
        return True
    return not (_DEBT.search(opening) or _SMALL.search(opening) or any(map(_FOLLOWS.search, told.values())))


# ---------------------------------------------------------------- 拆开

_ITEM = re.compile(r"^\W*item\s*(\d)\s*\.\s*(\d\d)\b[\s.:–—-]*(.*)$", re.I | re.S)
_FORM_8K = re.compile(r"\bform\s+8\s*-\s*k\b", re.I)
_SIGNED = re.compile(r"^\W*signatures?\W*$|^pursuant to the requirements? of the securities exchange act", re.I)
# 6-K 封面最后几行，和签名那一块。
_COVER = re.compile(r"form 20-f\b.{0,12}form 40-f|^indicate by check mark|rule 101\(b\)", re.I)
_SIGNATURE = re.compile(r"/s/|^date\s*:|^(?:by|name|title)\s*:", re.I)


class Filed(NamedTuple):
    """取下来的一份。items：8-K 的条目 → 它底下的块；titles：条目叫什么；said：6-K 写的；exhibits：附件，按编号。"""

    items: dict[str, list[Block]]
    titles: dict[str, str]
    said: list[Block]
    exhibits: dict[str, list[Block]]


def _read(page: bytes) -> list[Block]:
    return [one for one in sec_html.read(page).filing.blocks if one.kind == "t" or one.text.strip()]


def split(payload: bytes) -> Filed:
    page, *more = SEAM.split(payload)
    blocks = _read(page)
    exhibits = {number.decode(): _read(text) for number, text in zip(more[::2], more[1::2], strict=True)}
    items: dict[str, list[Block]] = {}
    titles: dict[str, str] = {}
    under: list[Block] | None = None
    for block in blocks:
        head = _ITEM.match(block.text) if block.kind != "t" else None
        if head:
            under = items.setdefault(item := f"{head[1]}.{head[2]}", [])
            titles.setdefault(item, head[3].strip(" ."))
        elif block.kind != "t" and _SIGNED.search(block.text):
            under = None
        elif under is not None:
            under.append(block)
    if items:
        return Filed(items, titles, [], exhibits)
    if any(_FORM_8K.search(one.text) for one in blocks[:30]):
        raise ValueError("8-K 里一条也没认出来")  # 网页换了样子，不能当成不是大事
    cover = max((at for at, one in enumerate(blocks) if one.kind != "t" and _COVER.search(one.text)), default=-1)
    said = [one for one in blocks[cover + 1:]
            if not (_SIGNED.search(one.text) or _SIGNATURE.search(one.text)) if one.kind != "t" or not _signature(one)]
    return Filed({}, {}, said, exhibits)


def _signature(block: Block) -> bool:
    return any(_SIGNATURE.search(cell) for row in block.table.rows for cell in row if cell)


def _text(blocks: Iterable[Block]) -> str:
    return " ".join(one.text for one in blocks if one.kind != "t")


# ---------------------------------------------------------------- 新闻稿

# 题目上面的：第几号附件、「新闻稿」、联系人的电话邮箱、公司地址。
_ABOVE = re.compile(
    r"^\W*(?:exhibit|ex-)\s*99|^\W*(?:press|news) release\W*$|\bimmediate release|^\W*newsroom|contacts?\W*$"
    r"|^contacts?\b|@|\bwww\.|^[\d\s().+/-]{7,}$"
    r"|^\d+ [A-Z][\w ]{2,40}\b(?:blvd|boulevard|street|st|avenue|ave|drive|road|way)\b|\b[A-Z]{2} \d{5}\b"
    r"|\b(?:communications|relations|media|investor contact)$|^\W*\d*\W*$|^document$|^partners,$|^team,$"
    r"|\|\s*microsoft corporate blogs|^(?:brian|thank you)$|^on we go", re.I)
_MONTH = r"(?:Jan|Feb|Mar|Apr|May|June?|July?|Aug|Sept?|Oct|Nov|Dec)[a-z]*\.?"
_DATE = re.compile(rf"^\W*{_MONTH} \d{{1,2}}, 20\d\d\W*$", re.I)
# 正文头一段：「SANTA CLARA, Calif. — Oct. 6, 2025 — AMD (NASDAQ: AMD) today announced …」。
_DATELINE = re.compile(
    rf"^[A-Z][^.!?]{{2,60}}.{{0,60}}?(?:{_MONTH} \d{{1,2}}, 20\d\d"
    r"|\((?:business wire|globe newswire|pr\s?newswire)\))", re.I)
_NAME_ONLY = re.compile(r"^(?!.* and )[\w&.,’' ]{2,60}\b(?:inc|corp|corporation|company|ltd|limited|co)\b\.?$", re.I)
# 从这里往后都是套话。
_OVER = re.compile(
    r"^\W*(?:about (?!how|why|what)|cautionary|forward[- ]looking|safe harbor"
    r"|(?:disclosure|note|statement)s? (?:regarding|about|on) forward|for (?:further|more) information"
    r"|(?:media|investors?|press|analysts?|ir|pr)\s+(?:contacts?|relations|inquiries)|contacts?\b"
    r"|(?:investor )?(?:conference call|webcast)|event livestream|additional information (?:and|about|regarding)"
    r"|(?:important|further) (?:additional )?information|(?:99|10|104)\.\d* |no offer"
    r"|participants in the solicitation|notes? to editors?|source\b|use of non-gaap|non-gaap|end\s*\W*$)"
    r"|^\W*#(?:\s?#)+\W*$|^\W*(?:-30-|# # #)\W*$", re.I)
_FORWARD = re.compile(
    r"^.{0,160}\b(?:contains?|includes?|constitutes?|are|make|made)\b.{0,60}forward-looking"
    r"|not historical facts?.{0,40}forward-looking|private securities litigation reform act", re.I)
# 夹在中间的套话，这一句不要：前瞻性陈述、没有登记不得销售、谁念过什么学位。
_EMPTY = re.compile(
    r"risks (?:and|,) uncertaint\w+.{0,60}(?:that|which|and)|based on (?:the )?current expectations"
    r"|disclaims? any (?:duty|obligation)|undertakes? (?:any|no) (?:duty|obligation)"
    r"|(?:not been|will not be|been or will be).{0,40} registered under|neither an offer"
    r"|(?:not|nor) (?:constitute|shall there be|be) .{0,20}(?:offer|sale)|offer to sell or|securities laws of"
    r"|all information herein|webcast|conference call|teleconference|press conference|will report .{0,60}\bresults"
    r"|book-?running|co-managers|company law|record date for .{0,80}(?:ads|adr|depositary)|pursuant to the amended re"
    r"|convening of the 20\d\d agm|intends? to file an amendment|over-?allotment|^[^$]*option counterpart"
    r"|this activity could|right of payment|redemption|initial purchasers"
    r"|(?:earned|holds?|received|has) (?:both )?(?:a|an|his|her|their) .{0,20}"
    r"(?:bachelor|master|degree|mba|b\.[as]\.|m\.[as]\.|ph\.?d|doctor)"
    r"|(?:is|serves as) a member of the board of directors of|readers are (?:urged|cautioned)", re.I)
# 「某某公司（NYSE: JPM）是一家领先的……」：公司的自我介绍，新闻稿到这里就完了。
_WHO_WE_ARE = re.compile(r"\((?:nyse|nasdaq)[^()]{0,20}\) is (?:an?|the|one of)\b", re.I)
_ADVISERS = re.compile(
    r"\b(?:financial|legal) advis[eo]rs?\b|serv(?:ed|ing) as legal counsel|acted as counsel|dedicated website", re.I)
LONG = 220


# 没写完的一行，下一行接着是题目：「Broadcom Inc. Commences Offers to Purchase for Cash Certain of its」。
_UNFINISHED = re.compile(r"(?:[,;:–—-]|\b(?:its|of|the|and|to|for|with|a|an|in|on|by|from|series))$", re.I)
_LETTER = re.compile(r"^\W*(?:dear|to our|fellow)\b[^.]{0,20}\b(?:share|stock)(?:holder|owner)s?", re.I)


def _prose(blocks: Sequence[Block]) -> bool:
    """写成一段一段的。幻灯片、满是表的业绩新闻稿不是。"""
    said = sum(len(one.text) for one in blocks if one.kind == "p" and len(one.text) >= 150)
    tables = sum(len(cell or "") for one in blocks if one.kind == "t" for row in one.table.rows for cell in row)
    return said >= 0.6 * (tables + sum(len(one.text) for one in blocks if one.kind != "t") or 1)


# 摩根大通的新闻稿整页是一段：抬头、题目、正文连着。
_ONE_PAGE = re.compile(
    r"\bnews release: (?:for )?immediate(?: release)?\s+(.{20,300}?)\s+"
    rf"((?-i:(?:St\. )?(?:[A-Z]\w+ )?[A-Z]\w+, ){_MONTH} \d+, 20\d\d.*)", re.I | re.S)
_REACH = re.compile(r"^(?:investor|media) contacts?: .{0,160}?(?:\S+@\S+\s*)+", re.I)


def _pages(blocks: Sequence[Block]) -> list[Block]:
    out: list[Block] = []
    for block in blocks:
        page = _ONE_PAGE.search(block.text) if block.kind == "p" else None
        if page:
            out += [replace(block, kind="h", text=page[1].rstrip("."), level=1), replace(block, text=page[2])]
        elif block.kind == "p":
            out.append(replace(block, text=_REACH.sub("", block.text)))
        else:
            out.append(block)
    return out


def _is_title(block: Block) -> bool:
    text = block.text
    return len(text) >= (15 if block.kind == "h" else 30) and not (len(text) > 60 and re.search(r"[.!?]$", text))


def release(blocks: Sequence[Block]) -> tuple[str, list[Block]]:
    """新闻稿、给员工的信 →（题目，题目以下讲事情的几段）。幻灯片、给股东的信 → 空的。"""
    if not _prose(blocks) or any(_LETTER.search(one.text) for one in blocks[:12] if one.kind != "t"):
        return "", []
    blocks = _pages(blocks)
    body = next((at for at, one in enumerate(blocks) if one.kind == "p" and not _ABOVE.search(one.text[:80]) and (
        _DATELINE.search(one.text) or len(one.text) >= LONG)), len(blocks))
    # 地址、联系人摆在题目上面：先看它们底下有没有题目。
    above = [at for at, one in enumerate(blocks[:body]) if one.kind != "t" and _ABOVE.search(one.text)]
    after = above[-1] + 1 if above else 0
    for start in dict.fromkeys((after, 0)):
        top = [one for one in blocks[start:body] if one.kind != "t" and not _ABOVE.search(one.text)
               and not _DATE.search(one.text) and not _NAME_ONLY.search(one.text)]
        if (named := next((at for at, one in enumerate(top) if _is_title(one)), None)) is not None:
            break
    else:
        return "", _kept(blocks[body:])
    head, below = top[named], top[named + 1:]
    title = head.text
    while below and below[0].kind == "h" and (below[0].level == head.level and len(title) <= 68
                                              or _UNFINISHED.search(title) or below[0].text[:1].islower()):
        title = f"{title} {below.pop(0).text}"
    return re.sub(r"^(?:subject|re)\s*:\s*", "", re.sub(r"\s+", " ", title), flags=re.I).strip(), [
        *(replace(one, kind="p", level=0) for one in below), *_kept(blocks[body:])]


# 整节不要的：合同里讲手续的，发股票时讲承销商、对冲、存托股份怎么存的，谁当的顾问。
_LEGAL = re.compile(
    r"^\W*(?:treatment of|representations?\b|effect on capital|description of .{0,60}not complete"
    r"|board composition|quorum|restrictions on transfer|registration (?:rights|statement)"
    r"|separation and distribution|(?:financial )?advis[eo]rs|separation agreement|ancillary agreements"
    r"|compensation|governance|capped call|underwriters?$|placement agent"
    r"|terms of (?:the )?depositary shares|equity distribution agreement|(?:accounting|tax) consequences"
    r"|.{0,60}\b(?:offer letter|letter agreement|severance|holding requirement"
    r"|(?:consulting|employment|transition) agreement))", re.I)


def _sections(blocks: Iterable[Block]) -> list[Block]:
    kept: list[Block] = []
    dropped: int | None = None
    for block in blocks:
        if block.kind == "h" and (dropped is None or block.level <= dropped):
            dropped = block.level if _LEGAL.search(block.text) else None
        if dropped is None:
            kept.append(block)
    return kept


def _kept(blocks: Sequence[Block]) -> list[Block]:
    kept: list[Block] = []
    for block in _sections(blocks):
        text = block.text.strip()
        if block.kind == "t" and kept and any(_ABOVE.search(cell) for cell in block.table.rows[0] if cell):
            break
        if block.kind != "t":
            if kept and (_OVER.search(text) and (block.kind == "h" or len(text) <= 160) or _FORWARD.search(text)):
                break
            if _FORWARD.search(text) or _ABOVE.search(text) and len(text) < 80:
                continue
            if block.kind == "p":
                lines = _SENTENCES.split(text)
                ends = next((at for at, one in enumerate(lines) if _WHO_WE_ARE.search(one)), None)
                said = [one for one in lines[:ends] if not (_EMPTY.search(one) or _ADVISERS.search(one))]
                if said:
                    kept.append(replace(block, text=" ".join(said)))
                if ends is not None:
                    break
                continue
        kept.append(block)
    return _with_text(kept)


def _with_text(blocks: Sequence[Block]) -> list[Block]:
    """底下什么都没留下的小标题不要。"""
    kept: list[Block] = []
    for block in reversed(blocks):
        if block.kind != "h" or kept and (kept[-1].kind != "h" or kept[-1].level > block.level):
            kept.append(block)
    return kept[::-1]


# ---------------------------------------------------------------- 主文件里条目底下的

_BULLET = re.compile(r"^\s*(?:[•●◦▪■○‣·∙–-]|\(cid:\d+\))\s*")

_ASIDE = re.compile(
    r"shall not be treated as filed|exhibit furnished|investor presentation|pursuant to an indenture"
    r"|customary (?:closing )?conditions, including|ancillary agreements|obligation to consummate|merger sub\b"
    r"|\bholdco merger|supplement the risks described|other risks discussed"
    r"|incorporated (?:herein|into|in (?:this|its)|by reference)|qualified in (?:its|their) entirety"
    r"|(?:attached|furnished|filed|included)(?: hereto| herewith)?(?: with this [^.]{0,40})?"
    r" as (?:part of )?Exhibits?\b|deemed (?:to be )?[“\"]?filed|section 4\(a\)\(2\)|regulation [DS]\b"
    r"|exempt(?:ion)?s? from (?:the )?registration|registration (?:rights|statement|requirements)|prospectus"
    r"|validity of|shelf|contains? (?:certain |other |various )*customary"
    r"|customary (?:representations|indemnif|events of default)|not (?:constitute|be) an offer|indemnif"
    r"|family relationship|item 404|arrangements? or understandings?|forward-looking|were made (?:only|solely)"
    r"|should not rely|not (?:as a result of|due to) any disagreement|certificates? of designation|deposit agreement"
    r"|depositary receipts|secretary of state of|right to accelerate|terminat\w+ of (?:services?|employment)"
    r"|family of|conference call|webcast|(?:issued|made) a (?:joint )?(?:press release|post)"
    r"|posted (?:on|to) (?:its|the)\b", re.I)
# 「预计 2027 年上半年完成，以惯常的交割条件为前提，包括拿到监管批准」：什么时候完成别处没有，留着。
_CLOSES = re.compile(r"\bexpected to (?:close|occur|be completed)\b.{0,80}?\b20\d\d\b", re.I)
# 换人的条目里说待遇的。
_PAY = re.compile(
    r"base salary|annual (?:cash )?(?:incentive|bonus)|target (?:annual |cash )?(?:bonus|award|incentive)"
    r"|equity awards?|restricted stock|performance[- ](?:based |vesting )?(?:share|stock|restricted)|stock options?"
    r"|sign-on|severance|relocation|offer letter|letter agreement|employment (?:agreement|letter)|at[- ]will|clawback"
    r"|non-?compet|benefit (?:plans?|programs?)|perquisite|COBRA|\bRSUs?\b|\bPSUs?\b|compensation"
    r"|separation (?:agreement|plan)|retirement plan|retention|recoupment|\bvesting\b|\bawards\b", re.I)
# 只剩编号的、列着哪几只债券换了交易所的、脚注。
_LETTERED = re.compile(
    r"^\W*(?:[a-f]|\d+)?\W*$|^[\d.]+% .{0,30}notes due 20\d\d\b.{0,20}$|^title of each class|^[¹²³⁴⁵⁶⁷⁸⁹]", re.I)


# 什么情形可以解约，一列两千字；要的只是解约金多少。
_ENDS = re.compile(r"^\W*termination\b", re.I)
_MONEY = re.compile(r"\$\s?\d")


def _facts(blocks: Sequence[Block], *, people: bool) -> list[Block]:
    """条目底下说事的几段，套话按句拿掉。"""
    kept: list[Block] = []
    fees_only = listed = False
    for block in _sections(blocks):
        text = block.text.strip()
        if block.kind != "t" and _OVER.search(text) and len(text) <= 160:
            break
        if block.kind == "h":
            fees_only = bool(_ENDS.search(text))
        # 引出下面几条的那一段不要，那几条也不要。
        listed = listed and block.kind == "p" and bool(_BULLET.match(text))
        if block.kind != "p" or listed:
            kept += [block] if not listed else []
            continue
        # 换人的头一句总留着：「某某以录用信里写的正当理由辞职」。
        said = [one for at, one in enumerate(_SENTENCES.split(text))
                if not (_ASIDE.search(one) and not _CLOSES.search(one) or _EMPTY.search(one) or _FORWARD.search(one)
                        or people and _PAY.search(one) and (at or kept) or fees_only and not _MONEY.search(one))]
        if said and not _LETTERED.match(text := " ".join(said)):
            kept.append(replace(block, text=re.sub(r"^\([a-f]\)\s+", "", text)))
        else:
            listed = block.text.rstrip().endswith(":")
    return _with_text(kept)


# ---------------------------------------------------------------- 一份转成文字

_SLIDES = re.compile(r"presentation|slides|reconciliation", re.I)
_REPORTED = re.compile(r"results|prepared remarks|letter", re.I)


def _named(filed: Filed) -> list[str]:
    """条目里提到的附件，按提到的先后。演示稿、对账表不算；一起发业绩的，业绩新闻稿、给股东的信也不算。"""
    found: dict[str, None] = {}
    left_out: set[str] = set()
    for item, blocks in filed.items.items():
        for sentence in _SENTENCES.split(_text(blocks)):
            numbers = re.findall(r"\b(99(?:\.\d+)?)\b", sentence) if "Exhibit" in sentence else []
            if _SLIDES.search(sentence) or _RESULTS in filed.items and _REPORTED.search(sentence):
                left_out.update(numbers)
            elif item not in _ROUTINE:
                found.update(dict.fromkeys(numbers))
    return [number for number in found if number in filed.exhibits and number not in left_out]


def told(filed: Filed) -> tuple[str, list[Block]]:
    """（题目，讲事情的几段）。新闻稿在前，主文件里写的条件在后，写过的不再写一遍。不是大事的抛 ``NotWanted``。"""
    if not filed.items:
        title, kept = release(filed.said)
        if not title or _SMALL_6K.search(title) or not kept:
            raise NotWanted("不是公司的大事")
        return title, kept
    releases = [release(filed.exhibits[number]) for number in _named(filed)]
    # 发可转债先登「拟发行」，定了价再登一篇，说的是同一件事：留定了价的。
    if any(re.search(r"\bpricing\b", title, re.I) for title, _ in releases):
        releases = [one for one in releases if not re.search(r"\bproposed\b", one[0], re.I)]
    headline = next((title for title, kept in releases if title and kept), "")
    if not wanted(filed.items, headline):
        raise NotWanted("不是公司的大事")
    out: list[Block] = []
    for title, kept in releases:
        if out and title:
            out.append(Block("h", 1, title, 2))
        out += kept
    in_release = _text(out) + " ".join(title for title, _ in releases)
    for item, blocks in filed.items.items():
        if item in _ROUTINE or item == _PEOPLE and in_release:
            continue
        facts = _with_text([one for one in _facts(blocks, people=item == _PEOPLE and not _TIED.search(_text(blocks)))
                            if one.kind != "p" or not in_release or _new(one.text, in_release)])
        if out and any(one.kind != "h" for one in facts):
            out.append(Block("h", 1, filed.titles[item] or f"Item {item}", 2))
        out += facts
    if not any(one.kind != "h" for one in out):
        raise NotWanted("剪完套话什么也不剩")
    return headline, out


# 6-K 没有条目，照题目挑：每月收入、股东大会、股息、子公司的手续不要。
_SMALL_6K = re.compile(
    r"revenue report|shareholders[’'] meeting|dividend|treasurer|shareholdings|subsidiary of|IFRS"
    r"|financial statements|financial results|quarter|submission period|annual report|annual general meeting|\bAGM\b"
    r"|share buyback|repurchase|voting|remuneration|supervisory board|independent director|director representative"
    r"|exhibit|\breport\b|notes? due|notes offering", re.I)

_NUMBER = re.compile(r"\d[\d,.]*\d|\d")
_TERMS = re.compile(r"\$\s?\d|\d\s?%|\bpercent\b|\d shares\b", re.I)


def _numbers(text: str) -> set[str]:
    # 日期、股票面值不算。
    dateless = re.sub(rf"{_MONTH} \d+(?:, 20\d\d)?|\$?0\.\d+ par value|par value (?:of )?\$?0\.\d+", "", text)
    return {one.replace(",", "").rstrip("0").rstrip(".") for one in _NUMBER.findall(dateless)}


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z]{5,}", text.lower()))


def _new(text: str, told: str) -> bool:
    """新闻稿没写的条件：这一段里的钱数、股数、百分比新闻稿里找不到，或者大半的字都是新的。

    亚马逊给 OpenAI 的 350 亿美元要等上市或者做出通用人工智能才付，英伟达在 OpenAI 付不出租金时替它补差价，都只写在
    主文件里。
    """
    words = _words(text)
    return bool(_TERMS.search(text) and _numbers(text) - _numbers(told)
                or len(text) >= 200 and len(words - _words(told)) >= 0.65 * len(words))


def markdown(headline: str, blocks: Sequence[Block]) -> str:
    """写成平常的英文文章：题目是二级标题，一条一条的写成列表。"""
    parts: list[str] = [f"## {headline}"] if headline else []
    listed = False
    for block in blocks:
        text = re.sub(r"\s+", " ", block.text).strip()
        bullet = block.kind == "p" and _BULLET.match(text)
        if bullet:
            line = f"- {text[bullet.end():]}"
            if listed:
                parts[-1] += f"\n{line}"
            else:
                parts.append(line)
        elif block.kind == "t":
            parts.append(table_md(block.table))
        elif block.kind == "h":
            parts.append(f"{'##' if block.level <= 2 else '###'} {text}")
        else:
            # 台积电的董事会决议原件是「1.Approved …」，补上空格才认得出是一条一条的。
            text = re.sub(r"^(\d{1,2}[.)])(?=[A-Z])", r"\1 ", text)
            parts.append({"#": "＃", "|": "｜"}.get(text[:1], text[:1]) + text[1:])
        listed = bool(bullet)
    return "\n\n".join(one for one in parts if one) + "\n"


def lead(body_md: str) -> str:
    """列表里标题底下那一句，配上中文以前先摆英文的：新闻稿的题目，没有新闻稿的是正文头一句。"""
    first = next((one for one in body_md.strip().split("\n\n") if not one.startswith("### ")), "").split("\n", 1)[0]
    said = first[3:] if first.startswith("## ") else _SENTENCES.split(first.removeprefix("- "))[0]
    return textwrap.shorten(said, 300, placeholder="…")


def convert(source, url: str = "") -> tuple[str, int]:
    """主文件和附件接成的一份 → 正文、几页（网页没有页，写 0）。"""
    return markdown(*told(split(Path(source).read_bytes()))), 0
