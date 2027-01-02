"""港股年报里的合并现金流量表：只取这一两页，认出每一行、每一年的数，再用表自己的加减核一遍。

业绩公告里多半没有这张表，登全的是三四个月后的年报。一份年报两三百页，这张表的样子却都一样：左边是项目，右边一列一年，
数靠右对齐。所以不走通用的表格转换，照数的右边对列、照列上面的年份认是哪一年。中英文并排的，只留中文。

认得对不对不看标题像不像：经营、投资、融资三项加起来要等于现金的净变动，净变动加年初要等于年末。加不拢的整份不要。
纯文字，不连库、不调模型。
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import NamedTuple

from researchlib.filings import NotWanted, ledger, pdf
from researchlib.filings.select import page_mark
from researchlib.filings.text import plain

_TITLE = re.compile(r"[现現]金流[量动動]?(?:表|報表|报表)|STATEMENTS?\s*OF\s*CASH\s*FLOW", re.I)
_PARTS = tuple(re.compile(f"{one}[资資]?[活業业][动動务務]") for one in (
    "(?:[經经][營营]|[業业][務务])", "投", "(?:融|[籌筹]|[財财][務务])"))
_PARENT = re.compile("母公司|附表[IⅠ一]")  # 母公司自己的那张，单独也加得拢
# 接在后面的一页，写着母公司的也可能是「支付予母公司股东的股息」。
_PARENT_NEXT = re.compile("母公司(?:的?[现現]金流|[简簡][明要])|附表[IⅠ一]")
_FIGURES = re.compile(r"\d{1,3}(?:,\d{3})+")
_AMOUNT = re.compile(r"[(（]?\d{1,3}(?:,\d{3})*(?:\.\d+)?[)）]?|[(（]?\d+(?:\.\d+)?[)）]?|[-–—－]+")
_ENOUGH = 8  # 一页上至少这么多个带千分号的数
_LONGEST = 5  # 一张表最多几页
_HAN = re.compile("[一-鿿]")
_YEAR = re.compile(r"(?<!\d)20\d\d(?!\d)")
_DIGITS = dict(zip("零〇○一二三四五六七八九", "0001234" "56789", strict=True))
_YEAR_IN_WORDS = re.compile("二[零〇○][零〇○一二三四五六七八九]{2}")
_DOLLARS = re.compile(r"美元|US\s?\$|USD", re.I)
_YUAN = re.compile(r"人民[币幣]|RMB|港[币幣元]|HK\s?\$", re.I)
_UNITS = (
    (1e6, re.compile(r"百[万萬]|million|[’']?000,000|RMB[’']?M|HK\$M|\$m", re.I)),
    (1e3, re.compile(r"千|thousand|[’']000", re.I)))
_COUNTED = re.compile("以?[百]?[千万萬][元]?[计計列]|(?:人民[币幣]|美|港)[百]?[千万萬]元")
_ASIDE = 6  # 资产负债表、利润表在它前面几页
_HOLDS = (
    ("CNY", re.compile("人民[币幣]|RMB", re.I)),
    ("HKD", re.compile(r"港[币幣元]|HK\s?\$|HKD", re.I)),
    ("USD", _DOLLARS))

_SHOWN = re.compile(
    r"以(?:百[万萬]|千)?(?:人民[币幣]|港[币幣元]|美元)[^。，；]{0,12}(?:呈列|列[报報示賬账]|呈[报報]|[为為][单單]位)")

_HEAD = re.compile(
    r"(?<!\d)20\d\d(?!\d)|二[零〇○]|附[注註]|Notes?$|人民[币幣]|美元|港[币幣元]|RMB|US\$|HK\$|[（(][经經]重列|[现現]金流量表",
    re.I)
_NOISE = re.compile(r"[（(][^（）()]*[)）]|[╱／/]")
_OPERATING = re.compile(r"(?:经营|^业务)(?:活动|业务)?.{0,16}(?:净额|现金净?流[入出量]|净现金)")
_INVESTING = re.compile(r"投资(?:活动|业务)?.{0,16}(?:净额|现金净?流[入出量]|净现金)")
_FINANCING = re.compile(r"(?:[融筹]资|^财务)(?:活动|业务)?.{0,16}(?:净额|现金净?流[入出量]|净现金)")
_CHANGE = re.compile(r"现金.{0,40}(?:增加|减少|变动)|(?:增加|减少).{0,30}现金")
_OPENS = re.compile(r"[活業业][动動务務](?:所得|所用|[产產]生)?[的之]?[现現]金流[量动動]?$")
_NOTE = re.compile(r"[\d.,、()（）a-zA-Z及]{1,8}")  # 附注号：「36(a)」「47(b),47(c)」
_NET = ("淨額", "净额")
_BEGAN = re.compile(r"(?:年|期)初|1月1日|4月1日|6月1日|7月1日|承前")
_ENDED = re.compile(r"(?:年|期)[末终]|年底|年结|12月31日|3月31日|5月31日|6月30日|结转")
_RATES = re.compile(r"汇率|汇兑|外汇|换算")
_BOUGHT = re.compile(
    r"(?:购[买建置入]|添置|收购|增[加添]|支付|预付|就)[^；：]{0,24}(?:固定资产|物业|设备|厂房|不动产|在建工程)|(?:物业|厂房|设备|固定资产)[^；：]{0,16}付款"
    r"|(?:购[买建置入]|添置)非流动资产|^为[^；：]{0,12}在建工程|^资本(?:性)?(?:开支|支出)")
_NOT_BOUGHT = re.compile("处置|出售|所得|公司|投资物业|应付|应计|未付|政府补[助贴]|退[还回]|折旧|减值|按金")


class Found(NamedTuple):
    """表上的一行。values：{哪一年: 整元}，一道横杠的是 0，没印的没有。"""

    name: str
    values: dict[int, float]
    page: int
    part: int  # 经营 0、投资 1、融资 2、后面的 3


class Totals(NamedTuple):
    """一年的几个数，整元。capex 是买物业、厂房和设备花的，正数；没有那一行的是 None。"""

    cash: float
    capex: float | None


@dataclass
class Book:
    """一张合并现金流量表。"""

    years: list[int]
    currency: str
    unit: float
    rows: list[Found]
    pages: list[int]
    totals: dict[int, Totals] = field(default_factory=dict)  # 加得拢的几年

    @property
    def detailed(self) -> bool:
        return any(one.capex is not None for one in self.totals.values())


def where(texts: Sequence[str]) -> list[list[int]]:
    """各页的字 → 像这张表的几处，各在第几页（从 1 数），数多的在前。几年的摘要、附注也有差不多的，是不是它
    由 read 拿加减来定。"""
    found: list[tuple[int, list[int]]] = []
    at = 0
    while at < len(texts):
        here = _tight(texts[at])
        opens = _PARTS[0].search(here) and not _PARENT.search(here) and len(_FIGURES.findall(here)) >= _ENOUGH
        # 有一页的标题是图，字里没有：看下一页的「（续）」。
        if not opens or not any(map(_titled, texts[at:at + 2])):
            at += 1
            continue
        run = [at]
        for after in range(at + 1, min(at + _LONGEST, len(texts))):
            if _PARENT_NEXT.search(_tight(texts[after])) or len(_FIGURES.findall(texts[after])) < _ENOUGH // 2 or not (
                    _titled(texts[after]) or any(part.search(_tight(texts[after])) for part in _PARTS[1:])):
                break
            run.append(after)
        whole = _tight("".join(texts[one] for one in run))
        if all(part.search(whole) for part in _PARTS):
            found.append((sum(len(_FIGURES.findall(texts[one])) for one in run), [one + 1 for one in run]))
        at += 1 if len(run) == 1 else len(run) - 1
    return [run for _, run in sorted(found, key=lambda one: -one[0])]


def _tight(text: str) -> str:
    return re.sub(r"\s", "", text)


def _titled(text: str) -> bool:
    return bool(_TITLE.search(_tight(text)))


def read(source) -> Book | None:
    """一份年报（路径或 bytes）里的合并现金流量表。认不出、加不拢的是 None。"""
    document = pdf.open_pdf(source)
    try:
        texts = [page.get_textpage().get_text_range() for page in document]
        found = []
        for run in where(texts):
            before = "".join(texts[max(run[0] - 1 - _ASIDE, 0):run[0] - 1])
            book = _book([(one, pdf.to_lines(pdf.read_page(document, one - 1).chars, one)) for one in run], before,
                         _usual(texts))
            if book and book.totals:
                found.append(book)
    finally:
        document.close()
    # 每一年都加得拢的先要；几年的摘要也加得拢，行少、没有买设备那一行。
    return max(found, key=lambda one: (len(one.totals) == len(one.years), one.detailed, len(one.rows)), default=None)


class _Column(NamedTuple):
    right: float
    year: int


def _usual(texts: Sequence[str]) -> str:
    """整份年报说报表用哪种钱列示的。表上只写「百万元」的（香港交易所）照这个。"""
    said = Counter(name for text in texts for shown in _SHOWN.findall(_tight(text))
                   for name, holds in _HOLDS if holds.search(shown))
    return next((name for name, _ in said.most_common(1)), "")


def _book(printed, before: str = "", usual: str = "") -> Book | None:
    """before 是前几页的字：这一页没写单位的（哔哩哔哩 2021 年），和前面的资产负债表一样。哪里都没写的不要。"""
    head = ""
    rows: list[Found] = []
    years: list[int] = []
    part = 0
    unit = currency = None
    for number, lines in printed:
        columns, first, top = _columns(lines)
        if not columns:
            continue
        head = plain(" ".join(line.text for line in lines[:first]))
        if unit is None:
            unit = _unit(head) or _unit("".join(_COUNTED.findall(before)[-1:]))
            near = plain(" ".join(top)) or head
            currency = next((name for name, said in _HOLDS if said.search(near)),
                            next((name for name, said in _HOLDS if said.search(head)), ""))
        for column in columns:
            if column.year not in years:
                years.append(column.year)
        for name, values in _entries(lines[_under_heads(lines, first):], columns):
            part = _moved(name, part)
            rows.append(Found(name, {year: value * (unit or 1) for year, value in values.items()}, number, part))
    if not rows or not unit:
        return None
    book = Book(sorted(years, reverse=True), currency or usual or "CNY", unit, rows, [number for number, _ in printed])
    book.totals = _totals(book)
    return book


def _unit(text: str) -> float:
    return next((size for size, said in _UNITS if said.search(text)), 0.0)


def _moved(name: str, part: int) -> int:
    """读到哪一类活动了。"""
    # 奇瑞：「投资活动的其他收入」是经营活动里的一项调整。
    if re.match("投资活动(?!的?其他|.{0,2}[收亏])", name):
        return max(part, 1)
    if re.match("(?:[融筹]资|财务)活动", name):
        return max(part, 2)
    return 3 if part == 2 and _CHANGE.search(name) and not re.search("[融筹]资|存款|受限", name) else part


def _amount(text: str) -> float | None:
    text = re.sub(r"[\s*^#†]", "", text)
    if not _AMOUNT.fullmatch(text):
        return None
    if not (digits := re.sub(r"[^\d.]", "", text)):
        return 0.0
    return -float(digits) if text[0] in "(（" else float(digits)


def _big(text: str) -> bool:
    return bool(_FIGURES.search(text)) and _amount(text) is not None


def _columns(lines) -> tuple[list[_Column], int, list[str]]:
    """一页上有哪几列数，各是哪一年：（列, 第几行起是表, 列上面写的字）。附注那一列、折成美元给人看的那一列不要。"""
    rights = sorted(seg.x1 for line in lines for seg in line.segs if _big(seg.text))
    groups: list[list[float]] = []
    for right in rights:
        if groups and right - groups[-1][-1] <= 7:
            groups[-1].append(right)
        else:
            groups.append([right])
    groups = [group for group in groups if len(group) >= max(2, max(map(len, groups)) // 4)]
    if not groups:
        return [], 0, []
    edges = [group[len(group) // 2] for group in groups]
    first = next(at for at, line in enumerate(lines) if any(
        _big(seg.text) and _near(seg.x1, edges) is not None for seg in line.segs))
    dated = [[(seg.x0, seg.x1, int(said)) for seg in line.segs if len(seg.text) <= 14 and (said := _year(seg.text))]
             for line in lines[:first]]
    # 一行写着两年的是列名；只有一个年份的，是页眉「2025年度报告」，或者只有一列。
    named = [one for here in dated if len(here) > 1 for one in here] or [one for here in dated for one in here]
    if not named:
        return [], 0, []
    found: list[tuple[_Column, str]] = []
    for at, edge in enumerate(edges):
        left = edges[at - 1] + 4 if at else edge - 90
        over = " ".join(seg.text for line in lines[:first] for seg in line.segs if seg.x1 <= edge + 14 and seg.x1 > left
                        and seg.x0 > left - 30)
        year = min(named, key=lambda one: (max(0, one[0] - edge, edge - 40 - one[1]), abs(one[1] - edge)))[2]
        found.append((_Column(edge, year), over))
    kept = []
    for column, over in found:
        twin = any(other.year == column.year and other is not column for other, _ in found)
        if twin and _DOLLARS.search(over) and not _YUAN.search(over):
            continue
        if any(column.year == one.year for one in kept):
            return [], 0, []
        kept.append(column)
    return kept, first, [over for column, over in found if column in kept]


def _under_heads(lines, first: int) -> int:
    """表头底下的第一行：头一行数上面的「投资活动现金流量」也是表里的。"""
    return next((at + 1 for at in range(first - 1, -1, -1) if _HEAD.search(lines[at].text)), first)


def _near(right: float, edges: Sequence[float]) -> int | None:
    at = min(range(len(edges)), key=lambda one: abs(edges[one] - right))
    return at if abs(edges[at] - right) <= 7 else None


def _year(text: str) -> str:
    if found := _YEAR.search(text):
        return found[0]
    if found := _YEAR_IN_WORDS.search(text):
        return "".join({"二": "2"}.get(one) or _DIGITS[one] for one in found[0])
    return ""


def _entries(lines, columns: Sequence[_Column]) -> list[tuple[str, dict[int, float]]]:
    """一行一行的项目。名字折成几行的接起来：往里缩的一行，是上面那一项没说完的。"""
    edges = [column.right for column in columns]
    found: list[tuple[list[str], dict[int, float]]] = []
    start = 0.0  # 正在写的这一项从哪里起
    last = None
    for line in lines:
        values: dict[int, float] = {}
        words = []
        for seg in line.segs:
            amount = _amount(seg.text)
            at = _near(seg.x1, edges) if amount is not None else None
            if at is not None:
                values[columns[at].year] = amount
            elif seg.x1 < edges[0] - 25 and not (amount is not None and words) and not _NOTE.fullmatch(seg.text):
                words.append(seg)
        said, at = _chinese(words)
        if not said and not values:
            continue
        # 「融资活动所得现金」折到下一行的「净额」，不往里缩。
        hangs = (
            found and last is not None and line.base - last <= 2.2 * line.size + 4
            and (not said or 3 < at - start < 30 or said in _NET) and not (values and found[-1][1])
            and (not _ends(found[-1][0]) or said.startswith(_NET)))
        if hangs:
            found[-1][0].append(said)
            found[-1][1].update(values)
        else:
            found.append(([said], values))
            start = at
        last = line.base
    out = []
    under = ""
    for name, values in ((plain("".join(name)), values) for name, values in found):
        # 阿里：「购置：」下面两行各是一样东西。
        if not values and re.fullmatch("(?:购[买置建入]|收购|添置)[：:]?", name):
            under = name.rstrip("：:")
        elif values and re.match("处置|出售|支付|为", name) or not values:
            under = ""
        out.append((under + name if under and values else name, values))
    return out


def _ends(name: Sequence[str]) -> bool:
    """是一块的小标题，下面往里缩的是另外的项目。"""
    return name[-1].endswith(("：", ":")) or bool(_OPENS.search(name[-1]))


def _chinese(words) -> tuple[str, float]:
    """一行里的中文和它从哪里起。中英文并排的不要英文；整行没有中文的是空的。"""
    text, at = "", 0.0
    for seg in words:
        if not _HAN.search(seg.text):
            continue
        first = next(index for index, char in enumerate(seg.chars) if _HAN.match(char.c) or char.c in "（(「")
        told = re.sub(r"(?<=[一-鿿）)]) ?[A-Z][A-Za-z’'/(),\- ]{6,}[^一-鿿]*$", "", pdf.join_chars(seg.chars[first:]))
        text, at = text + told, at if text else seg.chars[first].x0
    return text, at


# ---------------------------------------------------------------- 自己核自己


def _totals(book: Book) -> dict[int, Totals]:
    """{哪一年: 数}。三类活动加起来对不上净变动、净变动对不上年初年末的那一年，没有。"""
    out = {}
    # 分几行写的加起来：京东另有「为在建工程支付的现金」，香港交易所买总部大楼单列一行。
    bought = [row.values for row in book.rows if _spent(row)]
    for year in book.years:
        cash = _adds_up(book, year)
        if cash is not None:
            spent = [values[year] for values in bought if year in values]
            out[year] = Totals(cash, abs(sum(spent)) if spent else None)
    return out


def _spent(row: Found) -> bool:
    name = _bare(row.name)
    return bool(row.part == 1 and row.values and _BOUGHT.search(name) and not _NOT_BOUGHT.search(name))


def _bare(name: str) -> str:
    return _NOISE.sub("", name)


def _adds_up(book: Book, year: int) -> float | None:
    rows = [(row, _bare(row.name), row.values[year]) for row in book.rows if year in row.values]
    slack = 3.5 * book.unit
    began = [value for _, name, value in rows if _BEGAN.search(name)]
    ended = [value for _, name, value in rows if _ENDED.search(name) and not _BEGAN.search(name)]
    change = [value for row, name, value in rows if row.part >= 2 and _CHANGE.search(name) and not _BEGAN.search(name)]
    rates = [0.0, *(value for _, name, value in rows if _RATES.search(name))]
    sums = [*change, *(moved - rate for moved in change for rate in rates), *(e - b for e in ended for b in began),
            *(e - b - rate for e in ended for b in began for rate in rates)]
    operating = [value for _, name, value in rows if _OPERATING.search(name)]
    investing = [value for _, name, value in rows if _INVESTING.search(name)]
    financing = [value for _, name, value in rows if _FINANCING.search(name)]
    for one in operating:
        for two in investing:
            for three in financing:
                if any(abs(one + two + three - whole) <= slack for whole in sums):
                    return one
    return None


# ---------------------------------------------------------------- 存成一篇，再读回来

_HEADS = ("经营活动", "投资活动", "融资活动", "现金的变动")
_MONEY = {"CNY": "人民币{}元", "USD": "{}美元", "HKD": "{}港元"}
_SIZES = {1e6: "百万", 1e3: "千", 1.0: ""}


def convert(source, url: str = "") -> tuple[str, int]:
    """一份年报 → (这张表的正文, 总页数)。"""
    book = read(source)
    if book is None:
        raise NotWanted("现金流量表认不出来，或者几项加起来对不上")
    document = pdf.open_pdf(source)
    try:
        return body(book, url), len(document)
    finally:
        document.close()


def body(book: Book, url: str = "") -> str:
    """数照原件印的写。没有数的只留一块里的小标题（「调整项目：」）：页眉和「附注为报表的组成部分」不要。"""
    years = [year for year in book.years if year in book.totals]
    money = _MONEY[book.currency].format(_SIZES[book.unit])
    out = ["## 合并现金流量表"]
    for part, head in enumerate(_HEADS):
        out.append(f"### {head}")
        for page in book.pages:
            rows = [row for row in book.rows if (row.part, row.page) == (part, page) and (
                row.values.keys() & set(years) or row.name.endswith("："))]
            while rows and not rows[-1].values:
                rows.pop()
            if not rows:
                continue
            table = [[money, *(f"{year}年" for year in years)], ["---"] * (len(years) + 1)]
            table += [
                [row.name or "合计", *(_printed(row.values.get(year), book.unit) for year in years)] for row in rows]
            out.append(page_mark(page, url and f"{url}#page={page}"))
            out.append("\n".join(f"| {' | '.join(line)} |" for line in table))
    return "\n\n".join(out)


def _printed(value: float | None, unit: float) -> str:
    if value is None:
        return ""
    text = f"{abs(value) / unit:,.2f}".rstrip("0").rstrip(".") if value else "–"
    return f"({text})" if value < 0 else text


class Spot(NamedTuple):
    """一个数在这一篇的第几段。"""

    value: float
    at: int


def figures(chunks: Sequence[Mapping]) -> dict:
    """存好的一篇 → {"currency": 哪种钱, "years": {"2025": {"cash": [整元, 第几段], "capex": […]}}}。重新加一遍，
    加不拢的年份没有。"""
    rows: list[Found] = []
    unit, currency = 0.0, ""
    for line in ledger.lines(chunks):
        part = next((at for at, head in enumerate(_HEADS) if (chunks[line.at]["heading"] or "").endswith(head)), None)
        if part is None:
            continue
        unit = unit or ledger.unit("", line.name)
        currency = currency or ledger.currency(line.name)
        values = {int(name[:4]): amount * unit for name, value in zip(line.cells.names, line.cells.values, strict=True)
                  if (amount := _amount(value)) is not None}
        rows.append(Found(line.cells.label, values, line.at, part))  # page 这里写的是第几段
    book = Book(sorted({year for row in rows for year in row.values}, reverse=True), currency, unit or 1.0, rows, [])
    found = {}
    for year, one in _totals(book).items():
        paid = next((row.page for row in book.rows if row.part == 1 and year in row.values and _spent(row)), 0)
        came = next(row.page for row in book.rows
                    if row.values.get(year) == one.cash and _OPERATING.search(_bare(row.name)))
        found[str(year)] = {"cash": Spot(one.cash, came)} | (
            {} if one.capex is None else {"capex": Spot(one.capex, paid)})
    return {"currency": currency, "years": found}
