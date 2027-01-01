"""美股财报只留值得读的章节，写成文章正文。规则写在标题上，和公司无关。

10-K 按「Item 几」分，留业务介绍、管理层讨论、三张合并报表和十来条附注；10-Q 没有业务介绍，别的一样；20-F 是
外国公司的年报，对应 Item 4、Item 5 和后面的报表；6-K 里附的是业绩新闻稿，默认全留。
年报的风险因素有几十页，一条风险一句话、下面一两页解释：只留那一句（_each_risk）。
有的公司不按 Item 排（英特尔、摩根大通把管理层讨论、报表单独成章），所以认的是章名，不是编号。
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal
from itertools import pairwise

from researchlib.filings.folded import folds
from researchlib.filings.glossary import column_zh, label_zh, unit_zh
from researchlib.filings.pdf import Block, Table
from researchlib.filings.sec_html import CURRENCY, UNIT_LINE, Read, Tags
from researchlib.filings.select import Picked, article_md

KEEP, DROP = "留", "不留"

_LEAD = re.compile(  # 「PART II」「Item 7.」，20-F 小节的「D.」
    r"(?:PART\s+[IV]{1,3}\b[\s.,:–—-]*)?"
    r"(?:ITEMS?\s*\d{1,2}[A-C]?(?:\s*(?:and|,)\s*\d{1,2}[A-C]?)*\b[\s.:–—-]*|(?-i:[A-F])\.\s*(?=[A-Z\[]))?", re.I)
_CONTINUED = re.compile(r"\s*[(（—–-]*\s*\bcontinued\b\s*[)）]?\s*$", re.I)


def _any(*words: str) -> str:
    return "(?:" + "|".join(words) + ")"


# 章名 → 这一章怎么挑。先写的先认。
_CHAPTERS: tuple[tuple[str, re.Pattern], ...] = (
    ("risks", re.compile(r"(?:the |our )?risk factors$", re.I)),
    ("drop", re.compile(_any(
        "unresolved staff", "risk factors", "cybersecurity", "properties$", "legal proceedings", "mine safety",
        "market for (?:the )?registrant", r"\[?reserved", "quantitative and qualitative",
        "selected (?:condensed |consolidated |consolidating )*(?:financial data|statements?|balance|cash|schedule)",
        "changes in and disagreements", "controls and procedures", "other information$", "disclosure regarding foreign",
        "directors,? ", "executive compensation", "security ownership", "certain relationships", "principal account",
        r"exhibits?\b", "form 10-[kq] (?:summary|cross)", "signatures?$", "unregistered sales", "defaults upon",
        "report of independent", "reports? of management", "management[’']s (?:annual )?report", "index to",
        "table of contents", "available information", "glossary", "key information$", "identity of directors",
        "offer statistics", "major shareholders", "the offer and listing", "additional information$",
        "description of securities", "purchases of equity securities", r"schedule i\b",
        "supplemental financial (?:data|information)$", "selected quarterly", "risk and security$",
        "corporate governance$", "supervisory board", "remuneration", "sustainability statements$",
        "(?:other )?appendices$", "key terms$", "other key information$", "financial information$"), re.I)),
    ("mda", re.compile(_any(
        "management[’']s discussion and analysis", "operating and financial reviews? and prospects",
        "operating results$", "financial performance$"), re.I)),
    ("statements", re.compile(_any(
        r"(?:unaudited |condensed |consolidated |interim )*financial statements\b"
        r"(?!.*\b(?:schedules?|exhibits?|allocation|other financial)\b)"), re.I)),
    ("business", re.compile(_any(
        r"(?:our |description of (?:the |our )?)?business(?: descriptions?| overview| and properties)?$",
        "our strategy$", "general development", "fundamentals of our business", "information on the company"), re.I)),
)

_STATEMENT = re.compile(
    r"(?!selected|.*\banalysis\b)(?:the |[A-Z][\w.&’', ]{0,80} )?(?:unaudited |condensed |interim |consolidated ){1,4}"
    r"(?:statements? of |balance sheets?|income statements?|cash flows? statements?)", re.I)
_STATEMENT_OUT = re.compile(r"equity|deficit|stockholders|shareholders|shareowners|parent", re.I)
_COMPREHENSIVE = re.compile(r"comprehensive (?:income|loss)\b", re.I)
_INCOME = re.compile(
    r"statements? of (?:consolidated )?(?:operations|income|earnings|profit|loss)|income statements?", re.I)
_NOTES = re.compile(  # 前面有时写着公司名：「INTUIT INC. NOTES TO CONSOLIDATED FINANCIAL STATEMENTS」
    r"(?:(?!see\b|the\b|refer\b)[A-Z][\w.&’', ]{0,60} )??notes? to (?:the )?"
    r"(?:unaudited |condensed |interim |consolidated )*(?:financial statements|consolidated)", re.I)
# IBM 的附注编的是字母：「NOTE A. SIGNIFICANT ACCOUNTING POLICIES」。
_NOTE = re.compile(
    r"(?:note\s*)?[(（]?(\d{1,2})[)）]?\s*[.:–—-]*\s*(?=[A-Z])|note\s+(?P<letter>[A-Z])[.:]\s*(?=[A-Z])", re.I)

# 附注里只要这些：收入怎么来的、分部、周转、折旧的家底、报表各行的明细、花在哪（回购、并购）。
_NOTE_IN = re.compile(_any(
    r"\brevenues?\b", r"\bsales\b", "segment", "geographic", "inventor(?:y|ies)", "receivables?", "unearned",
    "deferred (?:revenue|income)", "contract (?:balances|liabilit)", "goodwill", "intangible", "property", "equipment",
    "capitalized", "content assets", "balance sheet (?:components|details)",
    "financial statement (?:details|components)", "supplement(?:al|ary)", "other (?:current )?(?:assets|liabilities)",
    "accrued", "restructuring", "acquisitions?", "business combinations?", "divestitures?",
    "(?:share|stock)(?:holders|owners)?[’']? ?(?:repurchase|equity)", "repurchase", "^equity$",
    "equity (?:method )?investments?", "long-term investments", "strategic investments", "subsequent events?",
    "cost of (?:revenues?|sales)", "expenses by nature", "research and development", "advertising", "warranty",
    "insurance (?:claims|reserves|losses)", "unpaid losses", "loans?$", "interest income and interest expense"), re.I)
_NOTE_OUT = re.compile(_any(
    "significant accounting", "basis of presentation", "(?:share|stock|equity)-based", "compensation",
    "earnings per share", "net income per share", "fair value", "derivative", "hedg", "income tax", "leases?$", "legal",
    "contingenc", "commitments", "litigation", "related part", "pension", "benefit plans?",
    "recent(?:ly)? .{0,12}accounting", "variable interest"), re.I)

# 业务介绍、管理层讨论里面不要的小节。
_INSIDE_OUT = {
    "business": re.compile(_any(
        "available information", "executive officers", "corporate information", "website", "intellectual property",
        "patents", "trademarks", "government(?:al)? regulation", "^regulation", "regulatory", "laws and regulations",
        "environmental (?:matters|regulation|compliance)", "forward-looking", "organi[sz]ational structure",
        "property,? plants?", "legal proceedings", "^insurance$", "enforceability", "holding foreign companies",
        "permissions? required", "cash and asset flows"), re.I),
    "mda": re.compile(_any(
        "critical accounting", "(?:recent|new)(?:ly)? .{0,24}accounting",
        "accounting (?:pronouncements|standards|guidance)", "accounting and reporting developments",
        "forward-looking", "safe harbor", "off-balance", "risk management$",
        "quantitative and qualitative", "market risk", "(?:use|definition)s? of non-gaap", "about non-gaap",
        "holding company structure", "directors", "trend information$", "tabular disclosure", "obligor group"), re.I),
    "statements": re.compile(_any(
        "report of independent", "critical audit", "basis for opinion", "opinions? on", "schedule",
        "(?:share|stock)(?:holders|owners)[’'] equity statements?"), re.I),
    # 开头那几条是后面的提要，写的一样；持有股票的风险（投票权、股价波动、不分红）、协议控制的架构，讲的不是生意。
    "risks": re.compile(_any(
        r"\bsummary\b", "forward-looking", r"\bownership of\b", "(?:stock|share) ownership", "corporate structure",
        r"\bclass structure\b",
        r"\b(?:our|the) (?:\w+ ){0,3}(?:securities|shares|stock|ADSs?|notes)$"), re.I),
    "release": re.compile(_any(
        "^about ", "safe harbor", "forward-looking", "conference call",
        "(?:investor|media|press) (?:and media )?(?:contact|relation|inquir)", "for (?:more|further)",
        "non-gaap (?:financial )?measures?$", "use of non-gaap", "exchange rate", "webcast"), re.I),
}


# 没写 Item 几也一定是一章结束的：审计报告、签字页、附件目录。别的（「Legal Proceedings」「Available Information」）
# 在按 Item 排的财报里、在附注里，多半只是一个小标题。
_ENDS = re.compile(_any(
    "report of independent", "reports? of management", "management[’']s (?:annual )?report", "signatures?$",
    r"exhibits?\b", "index to", "glossary", "form 10-[kq] (?:summary|cross)", r"schedule i\b",
    "supplemental financial (?:data|information)$", "selected quarterly"), re.I)
_MEANS = re.compile("glossary", re.I)
_BY_ITEMS = 6  # 标题里有这么多个「Item 几」的，章按 Item 分


def _title(text: str) -> str:
    """去掉「PART II」「Item 7.」和末尾的「(Continued)」、句号、冒号。"""
    return _CONTINUED.sub("", text[_LEAD.match(text).end():]).strip(" .:")


def _is_numbered(text: str) -> bool:
    return len(_title(text)) < len(text.strip()) and re.match(r"\s*(?:PART|ITEM)", text, re.I) is not None


def _chapter(text: str, whole: bool) -> str | None:
    """这个标题是哪一章的开头：business、mda、statements、drop。不是章名返回 None。"""
    title, numbered = _title(text), _is_numbered(text)
    if not title:
        return None
    for name, pattern in _CHAPTERS:
        if match := pattern.match(title):
            # 没写 Item 的，得整行就是章名：「Risk Factors」是，「Risk factors that affect iPhone demand」不是。
            if numbered or len(title) <= match.end() + 60 and not whole and title[:1].isupper() and (
                    name != "business" or match.end() == len(title)):
                return name
    return "drop" if numbered and re.match(r"\s*ITEM", text, re.I) else None


@dataclass
class _Inside:
    level: int
    state: str


@dataclass
class _Over:
    level: int
    chapter: str  # 是一章的开头就写哪一章
    look: tuple[bool, bool]  # 全大写没有，加粗没有


def _nested(path: list[_Over], block: Block, chapter: str) -> Block:
    """标题按字号、粗细、大小写分，一份里能有十几级，正文只写得下 6 级。照谁套着谁重排：最外面的第 2 级，套一层加
    一级。chapter：这个标题是一章的开头。它归前面同一章的「Item 8」管；前面讲的是别的一章，从头排。"""
    if chapter and not (path and path[0].level == 2 < block.level and path[0].chapter == chapter):
        path.clear()
    look = (block.text.upper() == block.text, block.bold)
    # 报表名的级别是按名字定的：后面印得和它一样的标题（新闻稿里的「RECONCILIATION OF NON-GAAP MEASURES」）不归它管。
    while path and (path[-1].level >= block.level or path[-1].chapter == "statements" and path[-1].level == 3
                    and path[-1].look == look):
        path.pop()
    path.append(_Over(block.level, chapter, look))
    return replace(block, level=min(len(path) + 1, 6))


def choose(blocks: list[Block], whole: bool) -> Picked:
    """每一块留不留。whole 是业绩新闻稿，默认全留。留下的标题下面没有内容的，在 tidy 里去掉。"""
    chapter = "release" if whole else "drop"
    stack: list[_Inside] = []
    path: list[_Over] = []
    notes = numbered = False  # 到附注了没有，附注开始编号了没有
    opened = False  # 上一个标题就是经营讨论的章名
    picked = Picked([])
    blocks, statements = _name_statements(_whole_titles(blocks), whole)
    titles = [block.text for block in blocks if block.kind == "h"]
    by_items = sum(_ITEM.match(text) is not None for text in titles) >= _BY_ITEMS
    # 综合收益表一般只比利润表多几行汇率、浮盈，不留；两张合成一张的（拼多多、台积电）留着。
    two = any(block.kind == "h" and (id(block) in statements or _STATEMENT.match(_title(block.text)))
              and _INCOME.search(block.text) and not _COMPREHENSIVE.search(block.text) for block in blocks)
    unnamed = not any(_chapter(text, whole) == "mda" for text in titles)
    yearly = _yearly(blocks)
    every: list[Block] = []  # 整份，没留下的标着 left
    risks, before, level = [], 0, 0  # 讲风险的那一章，从 every 的第几块起，章名是第几级
    for block in blocks:
        size = sum(len(c) for row in block.table.rows for c in row) if block.kind == "t" else len(block.text)
        picked.total += size
        if block.kind == "h":
            found, begins = _chapter(block.text, whole), ""
            title = _title(block.text)
            if unnamed and chapter == "drop" and _MDA_BEGINS.match(title):
                found = "mda"
            if _ITEM.match(block.text) and len(title) == 1:
                found = None  # 丰田在 4.A 里引了一行「Item 4. A. 4. The important events …」，后面照旧
            local = False  # 只是一个小标题：它底下的不要，后面的照旧
            if found in ("drop", "business") and (by_items or notes) and not (
                    _is_numbered(block.text) or _ENDS.match(title)):
                found, local = None, found == "drop" and chapter != "risks"
            if found == "drop" and by_items and chapter == "mda" and _MEANS.match(title) and opened:
                found, local = None, True  # 经营讨论开头先解释几个叫法（爱彼迎），后面接着讲
            if found == "risks" and not (yearly and (
                    _is_numbered(block.text) or chapter == "drop" or not by_items and chapter != "risks")):
                found = "drop" if _is_numbered(block.text) else None
            if chapter == "risks" and not found and not by_items and block.level <= level:
                found = "drop"  # 不按 Item 排的，下一个一样大的标题就是下一章（阿斯麦的「Information security」）
            if _NOTES.match(title):
                found, notes, numbered = "statements", True, False
            elif (note := _NOTE.match(title)) and (
                    notes or chapter == "statements" and (note[1] or note["letter"].upper()) in ("1", "A")):
                notes = numbered = True  # 有的公司不写「Notes to …」，报表后面直接是「NOTE 1.」
            elif id(block) in statements or (
                    _STATEMENT.match(title) and not (notes and numbered) and (chapter != "mda" or block.level <= 3)):
                found, notes = "statements", False  # 附注一条条开始以后再写着报表名的，是附注里的小标题
            if found and (found != "statements" or not notes or _NOTES.match(title)):
                stack.clear()
                chapter = begins = found
                if found == "risks":  # 台积电的「Risk Factors」和它下面的小标题印得一样大
                    risks, before, level = [], len(every), block.level
                    block = replace(block, level=2)
                state = DROP if found == "drop" or found == "statements" and (
                    _STATEMENT_OUT.search(title) or two and _COMPREHENSIVE.search(title)) else KEEP
                stack.append(_Inside(0, state))
            else:
                while stack and stack[-1].level >= block.level:
                    stack.pop()
                above = stack[-1].state if stack else (DROP if chapter == "drop" else KEEP)
                stack.append(_Inside(block.level, DROP if local else _state(title, block, chapter, above, notes)))
            state, opened = stack[-1].state, begins == "mda"
            picked.titles.append([state == KEEP, block.level, block.page, block.text, 0])
            # 审计报告夹在「Item 8」和报表中间，报表照样归「Item 8」管
            block = replace(block, level=2) if begins == "drop" else _nested(path, block, begins)
        else:
            state = stack[-1].state if stack else (DROP if chapter == "drop" else KEEP)
            if picked.titles:
                picked.titles[-1][4] += size
        if state == KEEP and chapter == "risks":
            risks.append(block)
        elif state == KEEP:
            picked.kept += size
        every.append(replace(block, left=state != KEEP or chapter == "risks"))
    risks = _each_risk(risks)
    every[before:before] = risks  # 一条一句的在前，这一章的全文折在后面
    picked.kept += sum(len(block.text) for block in risks)
    picked.every = [replace(block, at=at) for at, block in enumerate(every)]
    picked.blocks = [block for block in picked.every if not block.left]
    return picked


_FORM = re.compile(r"\bform\s+(10-[KQ]|20-F|40-F|6-K)\b", re.I)


def _yearly(blocks: list[Block]) -> bool:
    """封面上写的是年报（10-K、20-F）。季报里的风险因素是把年报的再印一遍，或者只说没有变化。"""
    form = next((said[1] for block in blocks if block.kind != "t" and (said := _FORM.search(block.text))), "")
    return form.upper() in {"10-K", "20-F", "40-F"}


_FEW_RISKS = 5  # 一家公司少说也有十来条，认出来的比这还少，是印法不一样
_BARE = 100  # 「We may experience supply problems.」只是个题目，怎么伤到它写在后面那一句
_STOP = re.compile(r"(?<=[a-z)%\d][.!?])[”\"’)]?\s+(?=[“\"(]?[A-Z])")


def _each_risk(blocks: list[Block]) -> list[Block]:
    """一条风险一句话：多半自成一段、加粗，也有加粗了写在段首的（微软）。下面解释的不留。
    都没有的：小标题就是那一条，留它下面头一句（亚马逊）；再没有，是自成一段的一句，后面跟着一长段（英特尔）。"""
    blocks = [one for block in blocks for one in (_in_columns(block) if block.kind == "t" else [block])]
    marked = _told_in(blocks, lambda at: blocks[at].bold and _is_risk(blocks[at].text) or blocks[at].lead > 0)
    if sum(block.kind == "p" for block in marked) >= _FEW_RISKS:
        return marked
    under = _told_in(blocks, lambda at: at > 1 and blocks[at - 1].kind == "h")
    alone = _told_in(blocks, lambda at: (
        _is_risk(blocks[at].text) and not _STOP.search(blocks[at].text) and at + 1 < len(blocks)
        and blocks[at + 1].kind == "p" and _STOP.search(blocks[at + 1].text) is not None))
    return max(under, alone, key=lambda some: sum(block.kind == "p" for block in some))


def _told_in(blocks: list[Block], is_risk: Callable[[int], bool]) -> list[Block]:
    """is_risk 说第几块是一条风险。分组的小标题留下，一条风险底下解释时用的小标题不留。"""
    risks = [block.kind == "p" and is_risk(at) for at, block in enumerate(blocks)]
    kept: list[Block] = []
    over, told = 0, False  # 留下的最近一个小标题是第几级，它下面说过风险没有
    for at, block in enumerate(blocks):
        after = blocks[at + 1] if at + 1 < len(blocks) else None
        if block.kind == "h":
            if told and block.level > over and after is not None and after.kind != "h" and not risks[at + 1]:
                continue
            kept.append(block)
            over, told = block.level, False
        elif risks[at]:
            told = True
            whole = block.bold or not _STOP.search(block.text)
            end = len(block.text) if whole else block.lead or _STOP.search(block.text).start()
            if end < _BARE and not whole:
                more = _STOP.search(block.text, end + 2)
                end = more.start() if more else len(block.text)
            text = block.text[:end]
            if end < _BARE and after is not None and after.kind == "p" and not risks[at + 1]:
                stop = _STOP.search(after.text)
                text += " " + (after.text[:stop.start()] if stop else after.text)
            kept.append(replace(block, text=text, lead=0))
    return kept


def _in_columns(block: Block) -> list[Block]:
    """排成几栏、读成一张表的（阿斯麦）：一格是题目，它下面那一格是解释。"""
    return [one for row, below in pairwise(block.table.rows) for title, told in zip(row, below, strict=True)
            if _is_risk(title) and len(title) < 250 < len(told)
            for one in (Block("p", block.page, title, bold=True), Block("p", block.page, told))]


def _is_risk(text: str) -> bool:
    return 25 <= len(text) <= 700 and text[0] not in "•●○■▪–—-*(" and text[-1] not in ":;,"


def _state(title: str, block: Block, chapter: str, above: str, notes: bool) -> str:
    if chapter == "drop":
        return DROP
    if notes and (note := _NOTE.match(title)) and (block.level <= 3 or note["letter"]):
        name = title[note.end():]
        return KEEP if _NOTE_IN.search(name) and not _NOTE_OUT.search(name) else DROP
    if above == DROP:
        return DROP
    return DROP if _INSIDE_OUT.get(chapter) and _INSIDE_OUT[chapter].search(title) else KEEP


# 摩根大通的季报没有一个标题写着「管理层讨论」，从这几个开始。
_MDA_BEGINS = re.compile(r"introduction$|executive overview$|consolidated results of operations$", re.I)
_ITEM = re.compile(r"\s*(?:PART\s+[IV]+[\s.,–—-]*)?ITEM\s*\d", re.I)
_NUMBER_ONLY = re.compile(r"(?:PART\s+[IV]+[\s.,–—-]*)?ITEM\s*\d{1,2}[A-C]?[\s.:–—-]*", re.I)


# 整行就是一张报表的名字，前面有时有公司名：「Consolidated Statements of Income」「STATEMENT OF CASH FLOWS」。
_STATEMENT_NAME = re.compile(
    r"(?:[A-Z][\w.&’', ]{0,60}? )??(?P<name>(?:(?:unaudited|condensed|interim|consolidated)\s++)*+"
    r"(?:balance sheets?|income statements?|cash flows? statements?|statements? of (?:(?:consolidated|changes in|other"
    r"|comprehensive|operations|income|earnings|cash|flows?|profit|loss|or|and|financial|position|condition|equity|redeemable"
    r"|noncontrolling|interests?|investment|(?:share|stock)(?:holders|owners)|\(loss|\(deficit)\b[’')]*+[\s,/]*+)++))"
    r"(?P<rest>\s*(?:[(—–-]|(?:for|as of|at|years?|(?:three|six|nine|twelve) months|[a-z]+ \d{1,2})\b).*)?", re.I)
_ZH_STATEMENT = {
    "Consolidated Balance Sheets": "〔合并资产负债表〕",
    "Consolidated Statements of Income": "〔合并利润表〕",
    "Consolidated Statements of Cash Flows": "〔合并现金流量表〕",
}


def _name_statements(blocks: list[Block], whole: bool) -> tuple[list[Block], set[int]]:
    """每张报表前面都要有写着它名字的标题，挑章节才认得出来。各家印法不一样：名字印成普通的一行（康卡斯特）、印在表头第一格里
    （万事达、财捷），有的没印。凭官方标签找到头一张主表，从那里到附注为止一张张看，缺的补上。新闻稿（whole）没有标签，
    从头一张自己写着报表名的看起。返回块和报表标题（按 id）。"""
    tables = [i for i, block in enumerate(blocks) if block.kind == "t" and (
        getattr(block.table, "statement", "") or whole and _STATEMENT_NAME.fullmatch(block.table.rows[0][0]))]
    if not tables:
        return blocks, set()
    first = tables[0]
    while first and blocks[first - 1].kind != "t" and tables[0] - first < 6:  # 头一张表前面的公司名、报表名、单位
        first -= 1
    last = next((i for i in range(tables[0], len(blocks)) if blocks[i].kind == "h" and (
        _NOTES.match(_title(blocks[i].text)) or _NOTE.match(_title(blocks[i].text)))), len(blocks))
    out, heads, named = blocks[:first], set(), False
    for block in blocks[first:last]:
        if block.kind != "t":
            title, short = _title(block.text), len(block.text) <= 120 and not block.text.endswith(".")
            is_name = short and (_STATEMENT_NAME.fullmatch(title) or block.kind == "h" and _STATEMENT.match(title))
            if block.kind == "p" and short and (is_name or _NOTES.match(title)):
                block = replace(block, kind="h", level=3)
            if is_name:
                named = True
                heads.add(id(block))
            out.append(block)
            continue
        table = block.table
        said = _STATEMENT_NAME.fullmatch(table.rows[0][0])
        title = said["name"].strip() if said else ""
        if not said and not named:
            title = _ZH_STATEMENT.get(getattr(table, "statement", ""), "")
        if title:
            at = len(out)
            while at and _says_unit(out[at - 1]):
                at -= 1
            out.insert(at, Block("h", block.page, title, 3, bold=True))
            heads.add(id(out[at]))
        if said:
            corner = (said["rest"] or "").strip()
            block = replace(block, table=replace(table, rows=[[corner, *table.rows[0][1:]], *table.rows[1:]]))
        named = False
        out.append(block)
    return out + blocks[last:], heads


def _whole_titles(blocks: list[Block]) -> list[Block]:
    """「Item 7.」单独一行、章名在下一行的，接成一行。这一章每页头上又印一遍编号的（微软的「Item 1A」），去掉。"""
    out: list[Block] = []
    number = ""  # 正在读的是第几章
    for block in blocks:
        prev = out[-1] if out else None
        if block.kind == "p" and _RISKS_PLAIN.fullmatch(block.text):
            block = replace(block, kind="h", level=3)
        if prev is not None and prev.kind == "h" and _NUMBER_ONLY.fullmatch(prev.text) and block.kind in "hp":
            if block.kind == "h" and _number(block.text) == number:
                out[-1] = block  # 页眉底下就是写全了的章名
                continue
            if 3 <= len(block.text) <= 160:
                out[-1] = replace(prev, text=f"{prev.text} {block.text}")
                continue
        if block.kind == "h" and (said := _number(block.text)):
            if said == number and _NUMBER_ONLY.fullmatch(block.text):
                continue
            number = said
        out.append(block)
    return out


_RISKS_PLAIN = re.compile(r"D\.\s*Risk Factors", re.I)  # 20-F 的 Item 3 里，有的没加粗（Sea）


def _number(text: str) -> str:
    said = re.match(r"\s*(?:PART\s+[IV]+[\s.,–—-]*)?ITEM\s*(\d{1,2}[A-K]?)\b(?!\s*(?:,|and\b))", text, re.I)
    return said[1].upper() if said else ""


# ---------------------------------------------------------------- 收拾

_SEE_NOTES = re.compile(
    r"(?:\(?unaudited\)?|(?:see|the) accompanying (?:unaudited )?notes?\b.{0,120}"
    r"|.{0,40}notes? (?:to .{0,60})?are an integral part.{0,80})\.?", re.I)


def tidy(blocks: list[Block]) -> list[Block]:
    """「(In millions)」写进表头；「See accompanying notes」去掉；下面没有内容的标题去掉。"""
    out: list[Block] = []
    for block in blocks:
        if block.kind != "t" and _SEE_NOTES.fullmatch(block.text.strip()):
            continue
        if block.kind == "t" and _right_half(block.table):
            continue
        if block.kind == "t":
            units: list[str] = []
            while len(units) < 2 and out and _says_unit(out[-1]):
                units.insert(0, out.pop().text)
            above = out[-1].text if out and out[-1].kind != "t" else ""
            block = replace(block, table=_captioned(block.table, units, above))
        out.append(block)
    return _no_empty_titles(out)


def _right_half(table: Table) -> bool:
    """太宽的表拆成两页印，后一页只有数、没有行名：「Table continued from previous page」。不知道是什么的数不收。"""
    first = [row[0] for row in table.rows[table.header_rows:]]
    return (re.search(r"continued from previous page", table.rows[0][0], re.I) is not None
            and sum(not re.search(r"[A-Za-z]", name) for name in first) >= 0.8 * len(first))


def _no_empty_titles(blocks: list[Block]) -> list[Block]:
    kept: list[Block] = []
    for block in reversed(blocks):
        if block.kind == "h" and (not kept or kept[-1].kind == "h" and kept[-1].level <= block.level):
            if not (kept and _STATEMENT.match(block.text)) or any(
                    pattern.match(kept[-1].text) for pattern in (_STATEMENT, _NOTES, _NOTE)):
                continue
            kept[-1] = replace(kept[-1], kind="p")  # 报表名下一行是公司名（威瑞森）、日期（Spotify），印得一样大
        kept.append(block)
    return kept[::-1]


def _says_unit(block: Block) -> bool:
    return block.kind != "t" and len(block.text) <= 200 and UNIT_LINE.match(block.text.strip()) is not None


_AUDITED = re.compile(
    r"(?:un)?audited|(?:as )?(?:adjusted|restated|recast)|(?:table )?continued(?: (?:on next|from previous) page)?",
    re.I)


_FOOTNOTE = re.compile(r"\d{1,2}|[a-z]")  # 「Fab(1)」
_OR_LOSS = re.compile(r"\((loss(?:es)?|deficit|benefits?|expenses?|gains?|credits?|charges?|used(?: in)?)\)", re.I)


def _corner(text: str) -> list[str]:
    """「(In millions, except per share amounts) (Unaudited)」→ ["In millions, except per share amounts"]。括号里还套着
    括号的（「(Amounts in thousands of Renminbi (“RMB”))」）只去外面一层；「NET INCOME (LOSS)」是一个名字，不拆。"""
    pieces, depth = [""], 0
    for char in _OR_LOSS.sub(r"（\1）", text.replace("（", "(").replace("）", ")")):
        inside = depth
        depth = max(depth + (char == "(") - (char == ")"), 0)
        if char in "()" and not (inside and depth):
            pieces.append("")
        else:
            pieces[-1] += char
    said = [piece.strip(" .;:").replace("（", "(").replace("）", ")") for piece in pieces]
    return [piece for piece in said if piece and not _AUDITED.fullmatch(piece) and not _FOOTNOTE.fullmatch(piece)]


def _captioned(table: Table, units: list[str], above: str) -> Table:
    """单位写进表头第一格，后面跟上中文：「In millions〔百万美元〕」。above 是表前面那一段，单位有时写在那里。"""
    rows = [list(row) for row in table.rows]
    if not table.header_rows:
        rows.insert(0, [""] * len(rows[0]))
    said = list(dict.fromkeys(piece for text in (rows[0][0], *units) for piece in _corner(text)))
    cells = " ".join(cell for row in rows[1:] for cell in row[1:])
    zh = getattr(table, "unit", "") or unit_zh("; ".join(said), cells) or unit_zh(above, cells)
    rows[0][0] = "; ".join(said) + (f"〔{zh}〕" if zh else "")
    return replace(table, rows=rows, header_rows=1) if any(rows[0]) else table


_EXHIBIT = re.compile(r"Exhibit\s+99[.\d]*", re.I)
_RELEASE_TITLE = re.compile(
    r"\b(?:announces?|reports?|releases?)\b.*\b(?:results|earnings|net income|net sales|revenues?)\b", re.I)


def _untitled(blocks: list[Block]) -> list[Block]:
    """新闻稿自己的大标题当成一段话：文章另有标题，留着它，每一段的章节都要带上这一长句。"""
    blocks = [block for block in blocks if block.kind == "t" or not _EXHIBIT.fullmatch(block.text.strip())]
    heads = [i for i, block in enumerate(blocks) if block.kind == "h"][:5]
    at = next((i for i in heads if _RELEASE_TITLE.search(blocks[i].text)), None)
    return blocks if at is None else [*blocks[:at], replace(blocks[at], kind="p"), *blocks[at + 1:]]


def sec_article(read: Read, *, whole: bool, url: str = "") -> tuple[str, Picked]:
    picked = choose(_untitled(read.filing.blocks) if whole else read.filing.blocks, whole)
    picked.blocks = tidy(picked.blocks)
    links = {page: url + link for page, link in read.links.items()} if url else {}

    def write(blocks: list[Block]) -> str:
        return article_md(blocks, url, links)

    # 自己留下了、底下一个字没留的标题，正文里没有它：跟着底下的一起折起来
    stays = {block.at for block in picked.blocks}
    left = [replace(block, left=True) for block in picked.every
            if block.left or block.kind == "h" and block.at not in stays]
    picked.folds = folds(sorted([*picked.blocks, *left], key=lambda block: block.at), tidy, write)
    return write(picked.blocks), picked


# ---------------------------------------------------------------- 列表里那一句

_REVENUE = ("Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax",
            "RevenueFromContractWithCustomerIncludingAssessedTax", "SalesRevenueNet", "Revenue",
            "RevenueFromContractsWithCustomers")
_PROFIT = ("NetIncomeLoss", "ProfitLossAttributableToOwnersOfParent", "ProfitLoss")


def headline(tags: Tags, blocks: list[Block], whole: bool = False) -> str:
    """「截至2026年6月27日的三个月，收入 1,065.94 亿美元，同比增长 13.4%；净利润……」，从官方标签里取。
    新闻稿（whole）没有标签，从利润表里取。"""
    revenue, profit = (_facts(tags, names) for names in (_REVENUE, _PROFIT))
    if not revenue:
        revenue, profit = _stated(blocks)
    if not revenue:
        return ""
    last = max(end for _start, end in revenue)
    ends = [days for days in revenue if days[1] == last]
    # 年报里一整年的，季报和业绩公告里最近一季的（同一天结束的还有前九个月、全年的）。
    lasting = 365 if _annual(ends) and not whole else 91
    start, end = min(ends, key=lambda days: abs((days[1] - days[0]).days - lasting))
    said = [_change(what, facts, start, end) for what, facts in (("收入", revenue), ("净利润", profit))]
    long = (end - start).days + 1
    lasted = "一年" if long > 340 else next(
        (zh for zh, least, most in (("三个月", 88, 100), ("六个月", 178, 186), ("九个月", 269, 277))
         if least <= long <= most), f"{round(long / 7)} 周")
    return f"截至{end.year}年{end.month}月{end.day}日的{lasted}，{'；'.join(piece for piece in said if piece)}。"


def _annual(ends: list[tuple[date, date]]) -> bool:
    return any((end - start).days > 340 for start, end in ends)


def _facts(tags: Tags, names: tuple[str, ...]) -> dict[tuple[date, date], tuple[Decimal, str]]:
    """整个公司的这一项：{(起, 止): (多少, 币种)}。几个标签都有的，先列的先用。"""
    found: dict[tuple[date, date], tuple[Decimal, str]] = {}
    for name in names:
        for _head, _row, tag, text in tags.seen:
            period = tags.periods.get(tag.context)
            if tag.name.rpartition(":")[2] != name or period is None or not period.whole or period.start is None:
                continue
            digits = re.search(r"\d[\d,]*(?:\.\d+)?", text)
            if digits and tag.unit in tags.units:
                value = Decimal(digits[0].replace(",", "")) * 10 ** tag.scale
                found.setdefault((period.start, period.end), (-value if tag.minus else value, tags.units[tag.unit]))
    return found


_COLUMN = re.compile(
    r"(20\d\d)年(\d{1,2})月(\d{1,2})日止(?:(三|六|九|十二)个月|(\d{1,2})周|(季度|年度))"
    rf"(?:\s+({'|'.join(CURRENCY.values())}))?")
_MONTHS = {"三": 91, "六": 182, "九": 274, "十二": 365, "季度": 91, "年度": 365}
# 「Q3 2026」「3Q26 Amount」。只有新闻稿走到这里，几家的财年都按日历年走。
_QUARTER_COLUMN = re.compile(r"(20\d\d)年第([一二三四])季度")
_UNIT = re.compile(r"(千|百万|十亿)")
_TOTAL_REVENUE = re.compile(r"净?(?:销售)?收入(?:合计)?")


def _stated(blocks: list[Block]) -> tuple[dict, dict]:
    """头一张既有收入又有净利润的表：{(起, 止): (多少, 币种)} 两份。人民币和折成美元的都列着的取前面那种。"""
    for block in blocks:
        if block.kind != "t" or not block.table.header_rows:
            continue
        head, *rows = block.table.rows
        lines: dict[str, list[str]] = {}
        for row in rows:
            zh = label_zh(row[0])
            what = "收入" if _TOTAL_REVENUE.fullmatch(zh) else zh if zh == "净利润" else ""
            if what and any(row[1:]) and (what not in lines or zh.endswith("合计")):
                lines[what] = row
        found = tuple(_columns(head, lines[what]) for what in ("收入", "净利润")) if len(lines) == 2 else ()
        if all(found) and found:
            return found
    return {}, {}


def _columns(head: list[str], row: list[str]) -> dict[tuple[date, date], tuple[Decimal, str]]:
    unit = head[0].rpartition("〔")[2]
    many = _UNIT.search(unit)
    if not many:  # 不知道单位的不报：占收入几成的那张表也有收入和净利润两行
        return {}
    scale = {"千": 10**3, "百万": 10**6, "十亿": 10**9}[many[1]]
    of_table = next((code for code, name in CURRENCY.items() if name in unit), "")
    names = {name: code for code, name in CURRENCY.items()}
    found: dict[tuple[date, date], tuple[Decimal, str]] = {}
    for name, text in zip(head[1:], row[1:], strict=False):
        named, digits = column_zh(name, head[0]), re.search(r"\d[\d,]*(?:\.\d+)?", text)
        column, quarter = _COLUMN.match(named), _QUARTER_COLUMN.match(named)
        if not digits or "%" in text or not (column or quarter) or "变动" in named:
            continue
        if column:
            end = date(int(column[1]), int(column[2]), int(column[3]))
            days = int(column[5]) * 7 if column[5] else _MONTHS[column[4] or column[6]]
            side = column[7] or ""
        else:
            month = 3 * "一二三四".index(quarter[2]) + 1
            start = date(int(quarter[1]), month, 1)
            end = date(start.year + (month == 10), (month + 2) % 12 + 1, 1) - timedelta(days=1)
            days, side = (end - start).days + 1, ""
        value = Decimal(digits[0].replace(",", "")) * scale
        if currency := names.get(side, of_table):  # 不知道币种的不报
            found.setdefault((end - timedelta(days=days - 1), end),
                             (-value if text.strip().startswith("(") else value, currency))
    return found


def _change(what: str, facts: dict, start: date, end: date) -> str:
    if (start, end) not in facts:
        return ""
    value, currency = facts[start, end]
    before = next((past for (began, ended), (past, _unit) in facts.items()
                   if 350 <= (end - ended).days <= 380 and abs((ended - began).days - (end - start).days) <= 8), None)
    if what == "净利润" and value < 0:
        what, value, before = "净亏损", -value, -before if before is not None and before < 0 else None
    said = f"{what} {_amount(value)}{'元' if currency == 'CNY' else CURRENCY.get(currency, currency)}"
    if before and before > 0:
        rate = (value / before - 1) * 100
        said += f"，同比{'增长' if rate >= 0 else '下降'} {abs(rate):.1f}%"
    return said


def _amount(value: Decimal) -> str:
    return f"{value / 10**8:,.2f} 亿" if value >= 10**8 else f"{value / 10**4:,.0f} 万"
