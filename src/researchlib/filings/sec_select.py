"""美股财报只留值得读的章节，写成文章正文。规则写在标题上，和公司无关。

10-K 按「Item 几」分，留业务介绍、管理层讨论、三张合并报表和十来条附注；10-Q 没有业务介绍，别的一样；20-F 是
外国公司的年报，对应 Item 4、Item 5 和后面的报表；6-K 里附的是业绩新闻稿，默认全留。
有的公司不按 Item 排（英特尔、摩根大通把管理层讨论、报表单独成章），所以认的是章名，不是编号。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal

from researchlib.filings.glossary import column_zh, label_zh, unit_zh
from researchlib.filings.pdf import Block, Table
from researchlib.filings.sec_html import CURRENCY, UNIT_LINE, Read, Tags
from researchlib.filings.select import Picked, article_md

KEEP, DROP = "留", "不留"

_LEAD = re.compile(
    r"(?:PART\s+[IV]{1,3}\b[\s.,:–—-]*)?"
    r"(?:ITEMS?\s*\d{1,2}[A-C]?(?:\s*(?:and|,)\s*\d{1,2}[A-C]?)*\b[\s.:–—-]*)?", re.I)
_CONTINUED = re.compile(r"\s*[(（—–-]*\s*\bcontinued\b\s*[)）]?\s*$", re.I)


def _any(*words: str) -> str:
    return "(?:" + "|".join(words) + ")"


# 章名 → 这一章怎么挑。先写的先认。
_CHAPTERS: tuple[tuple[str, re.Pattern], ...] = (
    ("drop", re.compile(_any(
        "unresolved staff", "risk factors", "cybersecurity", "properties$", "legal proceedings", "mine safety",
        "market for (?:the )?registrant", r"\[?reserved", "selected financial data", "quantitative and qualitative",
        "changes in and disagreements", "controls and procedures", "other information$", "disclosure regarding foreign",
        "directors,? ", "executive compensation", "security ownership", "certain relationships", "principal account",
        r"exhibits?\b", "form 10-k (?:summary|cross)", "signatures?$", "unregistered sales", "defaults upon",
        "report of independent", "reports? of management", "management[’']s (?:annual )?report", "index to",
        "table of contents", "available information", "glossary", "key information$", "identity of directors",
        "offer statistics", "major shareholders", "the offer and listing", "additional information$",
        "description of securities", "purchases of equity securities", r"schedule i\b",
        "supplemental financial (?:data|information)$", "selected quarterly"), re.I)),
    ("mda", re.compile(_any(
        "management[’']s discussion and analysis", "operating and financial review and prospects",
        "operating results$"), re.I)),
    ("statements", re.compile(_any(
        r"(?:unaudited |condensed |consolidated |interim )*financial statements\b(?!.*\b(?:schedules?|exhibits?)\b)",
        "financial information$"), re.I)),
    ("business", re.compile(_any(
        "(?:our |description of )?business$", "general development", "fundamentals of our business",
        "information on the company"), re.I)),
)

_STATEMENT = re.compile(
    r"(?:the |[A-Z][\w.&’' ]{0,40} )?(?:unaudited |condensed |interim |consolidated ){1,4}"
    r"(?:statements? of |balance sheets?|income statements?|cash flows? statements?)", re.I)
_STATEMENT_OUT = re.compile(
    r"equity|deficit|stockholders|shareholders|shareowners|comprehensive (?:income|loss)\s*(?:\(|$)|parent", re.I)
_NOTES = re.compile(
    r"notes? to (?:the )?(?:unaudited |condensed |interim |consolidated )*(?:financial statements|consolidated)", re.I)
_NOTE = re.compile(r"(?:note\s*)?[(（]?(\d{1,2})[)）]?\s*[.:–—-]*\s*(?=[A-Z])", re.I)

# 附注里只要这些：收入怎么来的、分部、周转、折旧的家底、报表各行的明细、花在哪（回购、并购）。
_NOTE_IN = re.compile(_any(
    r"\brevenues?\b", r"\bsales\b", "segment", "geographic", "inventor(?:y|ies)", "receivables?", "unearned",
    "deferred (?:revenue|income)", "contract (?:balances|liabilit)", "goodwill", "intangible", "property", "equipment",
    "capitalized", "content assets", "balance sheet (?:components|details)",
    "financial statement (?:details|components)", "supplement(?:al|ary)", "other (?:current )?(?:assets|liabilities)",
    "accrued", "restructuring", "acquisitions?", "business combinations?", "divestitures?",
    "(?:share|stock)(?:holders|owners)?[’']? ?(?:repurchase|equity)", "repurchase",
    "equity (?:method )?investments?", "long-term investments", "strategic investments", "subsequent events?",
    "cost of (?:revenues?|sales)", "research and development", "advertising", "warranty",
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
        "accounting (?:pronouncements|standards|guidance)", "forward-looking", "safe harbor", "off-balance",
        "quantitative and qualitative", "market risk", "(?:use|definition)s? of non-gaap", "about non-gaap",
        "holding company structure", "directors", "trend information$", "tabular disclosure"), re.I),
    "statements": re.compile(_any(
        "report of independent", "critical audit", "basis for opinion", "opinions? on", "schedule",
        "(?:share|stock)(?:holders|owners)[’'] equity statements?", "comprehensive income statements?"), re.I),
    "release": re.compile(_any(
        "^about ", "safe harbor", "forward-looking", "conference call",
        "(?:investor|media|press) (?:and media )?(?:contact|relation|inquir)", "for (?:more|further)",
        "non-gaap (?:financial )?measures?$", "use of non-gaap", "exchange rate", "webcast"), re.I),
}


def _title(text: str) -> str:
    """去掉「PART II」「Item 7.」和末尾的「(Continued)」。"""
    return _CONTINUED.sub("", text[_LEAD.match(text).end():]).strip()


def _chapter(text: str, whole: bool) -> str | None:
    """这个标题是哪一章的开头：business、mda、statements、drop。不是章名返回 None。"""
    title = _title(text)
    numbered = len(title) < len(text.strip()) and re.match(r"\s*(?:PART|ITEM)", text, re.I) is not None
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


def choose(blocks: list[Block], whole: bool) -> Picked:
    """每一块留不留。whole 是业绩新闻稿，默认全留。留下的标题下面没有内容的，在 tidy 里去掉。"""
    chapter = "release" if whole else "drop"
    stack: list[_Inside] = []
    notes = False
    picked = Picked([])
    for block in _whole_titles(blocks):
        size = sum(len(c) for row in block.table.rows for c in row) if block.kind == "t" else len(block.text)
        picked.total += size
        if block.kind == "h":
            found = _chapter(block.text, whole)
            title = _title(block.text)
            if _NOTES.match(title):
                found, notes = "statements", True
            elif _STATEMENT.match(title) and (chapter != "mda" or block.level <= 3):
                found, notes = "statements", False
            if found and (found != "statements" or not notes or _NOTES.match(title)):
                stack.clear()
                chapter = found
                state = DROP if found == "drop" or found == "statements" and _STATEMENT_OUT.search(title) else KEEP
                stack.append(_Inside(0, state))
            else:
                while stack and stack[-1].level >= block.level:
                    stack.pop()
                above = stack[-1].state if stack else (DROP if chapter == "drop" else KEEP)
                stack.append(_Inside(block.level, _state(title, block, chapter, above, notes)))
            state = stack[-1].state
            picked.titles.append([state == KEEP, block.level, block.page, block.text, 0])
        else:
            state = stack[-1].state if stack else (DROP if chapter == "drop" else KEEP)
            if picked.titles:
                picked.titles[-1][4] += size
        if state == KEEP:
            picked.blocks.append(block)
            picked.kept += size
    return picked


def _state(title: str, block: Block, chapter: str, above: str, notes: bool) -> str:
    if chapter == "drop":
        return DROP
    if notes and _NOTE.match(title) and block.level <= 3:
        name = title[_NOTE.match(title).end():]
        return KEEP if _NOTE_IN.search(name) and not _NOTE_OUT.search(name) else DROP
    if above == DROP:
        return DROP
    return DROP if _INSIDE_OUT.get(chapter) and _INSIDE_OUT[chapter].search(title) else KEEP


_NUMBER_ONLY = re.compile(r"(?:PART\s+[IV]+[\s.,–—-]*)?ITEM\s*\d{1,2}[A-C]?[\s.:–—-]*", re.I)


def _whole_titles(blocks: list[Block]) -> list[Block]:
    """「Item 7.」单独一行、章名在下一行的，接成一行。"""
    out: list[Block] = []
    for block in blocks:
        prev = out[-1] if out else None
        if (prev is not None and prev.kind == "h" and _NUMBER_ONLY.fullmatch(prev.text)
                and block.kind in "hp" and 3 <= len(block.text) <= 160):
            out[-1] = replace(prev, text=f"{prev.text} {block.text}")
        else:
            out.append(block)
    return out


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
        if block.kind == "t":
            units: list[str] = []
            while len(units) < 2 and out and _says_unit(out[-1]):
                units.insert(0, out.pop().text)
            above = out[-1].text if out and out[-1].kind != "t" else ""
            block = replace(block, table=_captioned(block.table, units, above))
        out.append(block)
    return _no_empty_titles(out)


def _no_empty_titles(blocks: list[Block]) -> list[Block]:
    kept: list[Block] = []
    for block in reversed(blocks):
        if block.kind == "h" and (not kept or kept[-1].kind == "h" and kept[-1].level <= block.level):
            continue
        kept.append(block)
    return kept[::-1]


def _says_unit(block: Block) -> bool:
    return block.kind != "t" and len(block.text) <= 200 and UNIT_LINE.match(block.text.strip()) is not None


_AUDITED = re.compile(r"(?:un)?audited|(?:as )?(?:adjusted|restated|recast)|continued", re.I)


def _corner(text: str) -> list[str]:
    """「(In millions, except per share amounts) (Unaudited)」→ ["In millions, except per share amounts"]。括号里还套着
    括号的（「(Amounts in thousands of Renminbi (“RMB”))」）只去外面一层。"""
    pieces, depth = [""], 0
    for char in text.replace("（", "(").replace("）", ")"):
        inside = depth
        depth = max(depth + (char == "(") - (char == ")"), 0)
        if char in "()" and not (inside and depth):
            pieces.append("")
        else:
            pieces[-1] += char
    said = [piece.strip(" .;") for piece in pieces]
    return [piece for piece in said if piece and not _AUDITED.fullmatch(piece)]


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
_RELEASE_TITLE = re.compile(r"\b(?:announces?|reports?|releases?)\b.*\b(?:results|earnings)\b", re.I)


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
    return article_md(picked.blocks, url, links), picked


# ---------------------------------------------------------------- 列表里那一句

_REVENUE = ("Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax",
            "RevenueFromContractWithCustomerIncludingAssessedTax", "SalesRevenueNet", "Revenue")
_PROFIT = ("NetIncomeLoss", "ProfitLossAttributableToOwnersOfParent", "ProfitLoss")


def headline(tags: Tags, blocks: list[Block]) -> str:
    """「截至2026年6月27日的三个月，收入 1,065.94 亿美元，同比增长 13.4%；净利润……」，从官方标签里取。
    新闻稿没有标签，从利润表里取。"""
    revenue, profit = (_facts(tags, names) for names in (_REVENUE, _PROFIT))
    if not revenue:
        revenue, profit = _stated(blocks)
    if not revenue:
        return ""
    last = max(end for _start, end in revenue)
    ends = [days for days in revenue if days[1] == last]
    # 年报里一整年的，季报里最近一季的（同一天结束的还有前九个月的）。
    start, end = min(ends, key=lambda days: abs((days[1] - days[0]).days - (365 if _annual(ends) else 91)))
    said = [_change(what, facts, start, end) for what, facts in (("收入", revenue), ("净利润", profit))]
    long = (end - start).days + 1
    lasted = "一年" if long > 340 else "三个月" if 88 <= long <= 100 else f"{round(long / 7)} 周"
    return f"截至{end.year}年{end.month}月{end.day}日的{lasted}，{'；'.join(piece for piece in said if piece)}。"


def _annual(ends: list[tuple[date, date]]) -> bool:
    return any((end - start).days > 340 for start, end in ends)


def _facts(tags: Tags, names: tuple[str, ...]) -> dict[tuple[date, date], tuple[Decimal, str]]:
    """整个公司的这一项：{(起, 止): (多少, 币种)}。几个标签都有的，先列的先用。"""
    found: dict[tuple[date, date], tuple[Decimal, str]] = {}
    for name in names:
        for _head, tag, text in tags.seen:
            period = tags.periods.get(tag.context)
            if tag.name.rpartition(":")[2] != name or period is None or not period.whole or period.start is None:
                continue
            digits = re.search(r"\d[\d,]*(?:\.\d+)?", text)
            if digits and tag.unit in tags.units:
                value = Decimal(digits[0].replace(",", "")) * 10 ** tag.scale
                found.setdefault((period.start, period.end), (-value if tag.minus else value, tags.units[tag.unit]))
    return found


_COLUMN = re.compile(
    r"(20\d\d)年(\d{1,2})月(\d{1,2})日止(?:(三|六|九|十二)个月|(\d{1,2})周|(季度|年度))(?:\s+(人民币|美元|新台币|欧元))?")
_MONTHS = {"三": 91, "六": 182, "九": 274, "十二": 365, "季度": 91, "年度": 365}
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
        if len(lines) == 2:
            return tuple(_columns(head, lines[what]) for what in ("收入", "净利润"))
    return {}, {}


def _columns(head: list[str], row: list[str]) -> dict[tuple[date, date], tuple[Decimal, str]]:
    unit = head[0].rpartition("〔")[2]
    many = _UNIT.search(unit)
    scale = {"千": 10**3, "百万": 10**6, "十亿": 10**9}[many[1]] if many else 1
    of_table = next((code for code, name in CURRENCY.items() if name in unit), "")
    names = {name: code for code, name in CURRENCY.items()}
    found: dict[tuple[date, date], tuple[Decimal, str]] = {}
    for name, text in zip(head[1:], row[1:], strict=False):
        column, digits = _COLUMN.match(column_zh(name)), re.search(r"\d[\d,]*(?:\.\d+)?", text)
        if not column or not digits:
            continue
        end = date(int(column[1]), int(column[2]), int(column[3]))
        days = int(column[5]) * 7 if column[5] else _MONTHS[column[4] or column[6]]
        value = Decimal(digits[0].replace(",", "")) * scale
        found.setdefault((end - timedelta(days=days - 1), end),
                         (-value if text.strip().startswith("(") else value, names.get(column[7] or "", of_table)))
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
