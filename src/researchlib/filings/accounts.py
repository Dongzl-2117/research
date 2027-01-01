"""从一份财报的各段里认出公司自己的账：合并利润表是哪几段，这一期收了多少、赚了多少写在哪一段。

纯文字，不连库、不调模型。问库讲一家公司时带上利润表（ask_books），问的、搜的就是财报时先给看主要数字
（ask_gather._read_filing、filings.asked.opening）。
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass

from researchlib.filings import NAME_ROW

# 写在题头上，告诉排原文的模型这一段是什么：讲一家公司的账时带上的利润表；问的就是财报时，它自己报的收入和利润。
STATEMENT = "公司自己的利润表"
FIGURES = "这一期的主要数字"
# 一张利润表切成几段的，最多接着取到第几段。按美国准则编的又列季度、又列九个月、又折成美元，要十段。
PIECES = 12
# 利润表的几行。港股、A 股和按美国准则编的叫法不同，银行没有营业成本和毛利。
_ROWS = {
    "收入": re.compile(r"(?:营业总?|净营业|营运|总|净|净销售)?收[入益](?:总额|净额|合计)?|净?营业总?额(?:总额)?"
                     r"|总?营收(?:总额)?"
                     r"|(?:来自|源自)?(?:与)?客户合[同约](?:的|之)?收[入益]"),
    "成本": re.compile(r"总?(?:营业|销售|收入|销货|营收)总?成本(?:总额|合计)?|产品和分销成本"),
    "毛利": re.compile(r"毛(?:利润?|损|亏)(?:总额)?"),
    "销售": re.compile(r"(?:销售|经销|分销|营销|市场)[^：；]{0,12}(?:费用|开支|行政|推广|营销)"),
    "管理": re.compile(r"管理费用|业务及管理费|[^：；]{0,8}行政[^：；]{0,8}(?:费用|开支)|[^：；]{0,8}一般及行政"),
    "研发": re.compile(r"[^：；]{0,4}研[发究][^：；]{0,8}|(?:产品开发|技术)[^：；]{0,6}(?:费用|开支)"),
    "税": re.compile(r"所得税[^：；]{0,12}|税项[^：；]{0,6}"),
    # 有的公司只写「母公司拥有人应占期内溢利」「归属母公司的净利润」，有的和综合收益写在一行；「净（亏损）收益」是利润，
    # 「净收益」是收入。
    "利润": re.compile(
        r"(?:(?!经调整)\S{0,8}(?:拥有人|持有人|股东)应占|归属(?:母公司|于\S{2,12}(?:股东|所有者))的)?"
        r"(?:年内|年度|全年|期内|期间|本年度?|本期间?)?净?(?:利润|溢利|盈利|亏损)"
        r"(?:以?及(?:其他)?(?:综合|全面)(?:收益|亏损|溢利|开支)?(?:总额)?)?|净亏损收[益入]"),
}
_LOSS = re.compile(r"[（(]亏损[）)][╱／/]?(?=收[益入]$)")
_OR_LOSS = re.compile(r"(?<=净)收[益入]\s?[╱／/]?\s?[（(]净?亏损[）)]$")  # 「净收益╱（亏损）」是利润
# 英文财报的行名后面配了中文：「Total net sales〔净销售收入合计〕」，看中文的。
_ADDED = re.compile(r"〔([^〕]+)〕$")
# 百胜中国：「净利润—包括非控股权益」。
_WITH_MINORITY = re.compile(r"(?<=利润)[—–－-]+(?:包括|含)(?:非控股|非控制性|少数股东)权益$")
# 有赞的年报中英文写在一格：「Gross profit 毛利」。英文里写着经调整、某某准则的不动，去掉就成了另一个数。
_ENGLISH_FIRST = re.compile(
    r"^(?=[^一-鿿]*(?:revenue|sales|cost|profit|loss|income|tax))(?![^一-鿿]*(?:adjusted|gaap|ifrs|ebit))"
    r"[a-z][^一-鿿]*\s[“（(]*(?=[一-鿿])", re.I)
_ORDER = re.compile(r"^(?:[一二三四五六七八九十]{1,3}、|[（(][一二三四五六七八九十]{1,3}[）)]|\d{1,2}[.．、])")
# 「期内溢利╱（亏损）」「净利润（净亏损以“－”号填列）」「产品研发*」只看主名。
_ASIDE = re.compile(r"[（(][^（）()]{0,40}[）)]|[╱／/*＊†¹²³⁴⁵⁶⁷⁸⁹⁰⁽⁾]")
_STATEMENT = re.compile(r"(?:利润|损益|收益|全面收入|亏损|营运报|经营报|经营状况|经营业绩)表")
# 母公司自己的表；附注里单给要卖掉的那块业务列的一张（东方甄选 2022 财年）。
_PARENT = re.compile(r"母公司[^›]{0,6}表|终止经营")
_GOES_ON = re.compile(r"^(?:〔第 \d{1,4} 页〕\s*)?（接上表")
_NEXT_PAGE = re.compile(r"[（(]续[）)]\s*$")
# 美股有的按周数、按几个季度写：「2026年2月15日止12周」「2026年6月28日止三个季度」。
_QUARTER = re.compile(r"(?:三|3)\s?个月|季度|(?<!\d)1[2-7]\s?周")
_LONGER = re.compile(
    r"年度|财年|全年|半年|一年|(?:六|九|十二|6|9|12)\s?个月|[两三四]个季度|(?<!\d)(?:2[4-8]|3[69]|40|5[23])\s?周")


def item(line: str) -> str:
    """表格的一行去掉序号、括注以后的主名。没有数的行、写的是占比的行（「收入：2026年 100%」）是空的。"""
    # 列名里自己带着冒号的：「营业总收入：年初至报告期末单位：万元 28,000」。
    label, sep, value = line.split("；", 1)[0].replace("单位：", "单位").rpartition("：")
    if not sep or not re.search(r"\d[^%％]*$", value):
        return ""
    if added := _ADDED.search(label):
        label = added[1]
    label = _ENGLISH_FIRST.sub("", label)
    # 「减:所得税费用」「其中：营业收入」取最后一截；「归属于本公司普通股股东」换了一行才写「的净利润」。
    # 只写「的利润」的，上一行是「除所得税支出之前」，不是净利润。
    name = _ORDER.sub("", re.sub("^的(?=净)", "", re.split(r"[:：]", label)[-1].strip()))
    name = _WITH_MINORITY.sub("", name)
    return _ASIDE.sub("", _OR_LOSS.sub("利润", _LOSS.sub("亏损", name))).strip()


def rows(text: str) -> set[str]:
    """这一段里有利润表的哪几行。一行写成「行名：2026年 43,507；2025年 38,544」，没有数的行不算。"""
    names = [name for line in (text or "").split("\n") if (name := item(line))]
    return {row for row, pattern in _ROWS.items() if any(pattern.fullmatch(name) for name in names)}


def _named(heading: str) -> bool:
    """章节标题写着是公司自己的利润表。"""
    return bool(_STATEMENT.search(_ASIDE.sub("", heading))) and not _PARENT.search(heading)


def _a_quarter(text: str) -> bool:
    """写着是一个季度的，没有全年、半年的。"""
    return _QUARTER.search(text) is not None and _LONGER.search(text) is None


def _begins(body: str) -> str:
    """接着上一张表的一段，里面又起了一张新表的，从新表的表名起；没有新表的是空的。蔚来全年的利润表，头几行和季度那张表
    的末几行切在一段里。"""
    if not _GOES_ON.match(body):
        return body
    rest = body.split("\n")
    starts = [at for at, line in enumerate(rest) if NAME_ROW.fullmatch(line) and not line.startswith("（接上表")]
    return "\n".join(rest[starts[-1]:]) if starts else ""


def statement(chunks: list[dict]) -> list[dict]:
    """一份财报的各段（按先后）里，合并利润表是哪几段，从开头到写着净利润的那一段。没有是空的。

    行最齐的那张算。章节标题写着「利润表」「综合损益表」的优先；一份公告里又有一季的、又有全年的，要全年的。都一样的
    取「财务报表」那一章里的（丰田的管理层讨论里有一张不含金融业务的利润表），再取前面的。财务摘要那种只有几行的不算。
    """
    best: tuple[float, list[dict]] = (0, [])
    for at, first in enumerate(chunks):
        heading = first["heading"] or ""
        body = _begins(first["body"])
        if not body or _NEXT_PAGE.search(heading) or _PARENT.search(heading):
            continue
        run, found = [first], rows(body)
        for later in chunks[at + 1:at + PIECES]:
            following = _NEXT_PAGE.sub("", later["heading"] or "") == heading != later["heading"]
            if {"税", "利润"} <= found or not (following or _GOES_ON.match(later["body"])):
                break
            run.append(later)
            found |= rows(later["body"])
        named = _named(heading)
        score = len(found) + 2 * named - 2 * _a_quarter(body) + 0.5 * heading.startswith("财务报表 ›")
        if "利润" in found and len(found) + named >= 4 and score > best[0]:
            best = (score, run)
    return best[1]


# 用文字报的：「净收入为人民币279亿元」「股东应占利润为人民币1,062亿元」。每股收益、其他收益、利润率不算。
_NUMBER = r"(\d[\d,.]*+)\s?(?:亿|百万|万元|千元|million|billion)"
_HERE = rf"(?!率)(?:(?!\.\s)[^。；\n]){{0,90}}?{_NUMBER}"
_THERE = rf"(?:(?!\.\s)[^。；\n]){{0,200}}?{_NUMBER}"
# 「经调整净利润」「非公认会计准则净利润」不是利润表上的那个数。
_ADJUSTED = re.compile(r"(?:经调整|非[^，。；]{0,14}准则|[Nn]on-GAAP|[Aa]djusted)[^，。；]{0,20}$")
_WORDS = {
    "收入": re.compile(rf"(?<![其利投综每凭][他息资合股证])(?:收入|收益|营业额){_HERE}|\b[Rr]evenues?\b{_THERE}"),
    "利润": re.compile(
        rf"(?<!经营)(?<!营业)(?<!营运)(?<!毛)(?<!税前)(?:利润|溢利|盈利|亏损){_HERE}"
        rf"|\b[Nn]et (?:income|earnings|loss)\b{_THERE}"),
}
# 先报收入、隔着费用再报利润，切成了几段：隔这么多段以内算一处。用文字报的，近处没有可以再远一点。
APART, WORDS_APART = 2, 8
_OWNERS = re.compile(
    r"^(?!.*(?:综合|全面|每股|调整|准则|per share|GAAP)).*(?:股东|拥有人|持有人|所有者|归属|应占|[Aa]ttributable)")
# 从表里摘给读者先看的，每样最多几行。港股的利润分全部股东的和本公司股东的，美股的收入分商品的和合计。
_TOLD = {"收入": 2, "毛利": 1, "经营利润": 1, "利润": 2}
_OPERATING = re.compile(r"(?:经营|营业|营运)(?:业务)?(?:利润|溢利|盈利|亏损)")
_KIND = re.compile(
    r"收[入益]|营收|营业总?额|成本|毛利|利润|溢利|盈利|亏损|股东|[持拥]有人|所有者|应占|归属|税|attributable", re.I)
_THIS_PERIOD = re.compile("本报告期|年初至")  # A 股的季报头一格是这一季的，利润表上只有年初到现在的
# 照美国准则编的，联营公司的损益写在税后：「扣除所得税及权益法核算的投资损益前的利润」。
_BEFORE_TAX = re.compile(r"利润总额|(?:除?(?:所得)?税前|扣?除(?:所得)?税[^：]{0,30}前)的?(?:利润|溢利|盈利|亏损)")


# 问的是收入、利润：每份财报都报在最前面（figures）。
TOTALS = re.compile(r"(?:归母)?(?:总|净)?(?:营收|营业收入|收入|利润|盈利|溢利|业绩)")


@dataclass(frozen=True)
class Report:
    """公司自己报这一期收了多少、赚了多少的一处。at 是在第几段（一段，或者挨着的两段），lines 是写着的那几行。"""

    at: tuple[int, ...]
    lines: tuple[str, ...]


@dataclass(frozen=True)
class _Said:
    """报收入或者报利润的一行、一句，和里面的数。"""

    at: int
    name: str
    text: str
    values: tuple[str, ...]
    table: bool


def figures(chunks: Sequence[Mapping], *, longer: bool = False) -> list[Report]:
    """一份财报的各段（按先后）里，公司自己报这一期收了多少、赚了多少的几处，先给读者看的在前。

    先找利润表前面的摘要：最早把收入、利润都报出来的一段或者挨着的两段，数要和合并利润表对得上，四舍五入成几亿的也算。
    光看字面分不出来：「核心AI新业务收入超过110亿元」是一块业务的，附注里还有联营公司的、担保人的。
    摘要是用文字报的，利润表也算一处；没有摘要的，只有利润表。没认出利润表的，摘要照字面找。

    longer：要的是一整年、半年的。京东、网易把第四季度和全年写在一份公告里，摘要先报第四季度：只和利润表上不是一个季度的
    那几列对，对不上的照旧。
    """
    run = statement(chunks)
    if longer and run and (whole := _pair(_before(chunks, run), numbers(chunks, run, longer=True))):
        return [_report(chunks, whole)]
    return _figures(chunks, run, numbers(chunks, run) if run else {})


def _figures(chunks: Sequence[Mapping], run: Sequence[Mapping], exact: Mapping[str, set[str]]) -> list[Report]:
    """run 是合并利润表（statement），exact 是它写着的收入和利润（numbers）。"""
    start = _where(chunks, run)
    booked = [said for at, chunk in enumerate(run, start) for said in _reported(at, chunk["body"]) if said.table]
    itself = [next((said for said in booked if said.name == name), None) for name in _WORDS]
    before = _pair(_before(chunks, run), exact)
    found = [before] if before else []
    if all(itself) and not (before and all(said.table for said in before)):
        found.append(itself)
    return [_report(chunks, pair) for pair in found]


def _where(chunks: Sequence[Mapping], run: Sequence[Mapping]) -> int:
    """利润表（run）从第几段开始，没有的是总段数。"""
    return next((at for at, chunk in enumerate(chunks) if run and chunk is run[0]), len(chunks))


def _before(chunks: Sequence[Mapping], run: Sequence[Mapping]) -> Iterable[_Said]:
    """利润表前面，报收入、报利润的每一行、每一句。"""
    return (said for at, chunk in enumerate(chunks[:_where(chunks, run)]) for said in _reported(at, chunk["body"]))


def numbers(chunks: Sequence[Mapping], run: Sequence[Mapping], *, longer: bool = False) -> dict[str, set[str]]:
    """合并利润表里写着的收入和利润。季度的、半年的常常各有一张，都算；归公司股东的利润也算，摘要里报的多半是它。
    longer：一个季度的那几列、那几张表不要。"""
    found: dict[str, set[str]] = {name: set() for name in _WORDS}
    quarter = False
    for chunk in chunks:
        if not _GOES_ON.match(chunk["body"]):
            quarter = _a_quarter(chunk["body"])
        if any(chunk is one for one in run) or _named(chunk["heading"] or "") and not (longer and quarter):
            for line in chunk["body"].split("\n"):
                for name in rows(line) & _WORDS.keys() | ({"利润"} if _OWNERS.search(item(line)) else set()):
                    found[name].update(_values(
                        "；".join(cell for cell in line.split("；") if not _a_quarter(cell)) if longer else line))
    # 利润表自己没写收入合计是哪一行的，别处认到的不能拿来核。
    named = set().union(*(rows(chunk["body"]) for chunk in run))
    return {name: values for name, values in found.items() if name in named}


def kinds(line: str) -> frozenset[str]:
    """表格的这一行记的是收入、成本、毛利、经营利润、税前利润、所得税（「税」），还是净利润（「利润」）。"""
    if not _KIND.search(line) or not (name := item(line)):
        return frozenset()
    found = {kind for kind in ("收入", "成本", "毛利", "税", "利润") if _ROWS[kind].fullmatch(name)}
    if not found and _OWNERS.search(name):
        found.add("利润")
    early = {"经营利润": _OPERATING, "税前利润": _BEFORE_TAX}
    return frozenset(found | {kind for kind, pattern in early.items() if pattern.fullmatch(name)})


def booked(chunks: Sequence[Mapping]) -> dict[str, list[tuple[str, ...]]]:
    """收入、成本、毛利、经营利润、税前利润、所得税、净利润（kinds），合并利润表和「主要会计数据」这样的摘要里各行写着哪几个数，一行一组。
    摘要里的和利润表对得上才收。"""
    run = statement(chunks)
    exact = numbers(chunks, run) if run else {}
    found: dict[str, list[tuple[str, ...]]] = {}
    for chunk in chunks:
        own = any(chunk is one for one in run) or bool(run) and _named(chunk["heading"] or "")
        for line in chunk["body"].split("\n"):
            for kind in kinds(line):
                values = _values(line)
                # 「收入：核心本地商业 78,282,468；新业务 37,273,467；合计 115,555,935」一列是一块业务，头一格对不上。
                first = values if _THIS_PERIOD.search(line) else values[:1]
                if own or any(_same(one, two) for one in first for two in exact.get(kind, ())):
                    found.setdefault(kind, []).append(values)
    # 腾讯的利润表，收入合计那一行没有名字；台积电的公告没有利润表。
    for line in (line for report in _figures(chunks, run, exact) for line in report.lines):
        for kind in kinds(line):
            found.setdefault(kind, []).append(_values(line))
        if not item(line):
            for kind, pattern in _WORDS.items():
                found.setdefault(kind, []).extend((match[1] or match[2],) for match in pattern.finditer(line))
    return {kind: every for kind, every in found.items() if every}


def told(kind: str, body: str) -> list[tuple[str, str]]:
    """用话报收入、报利润的每一处：(数, 后面写的单位)。"""
    return [
        (match[1] or match[2], re.sub(r".*\d[\d,.]*", "", match[0], flags=re.S))
        for line in body.split("\n") if not rows(line) for match in _WORDS[kind].finditer(line)
        if not _ADJUSTED.search(line, 0, match.start())]


def _reported(at: int, body: str) -> list[_Said]:
    found = []
    for line in body.split("\n"):
        if named := rows(line) & _WORDS.keys():
            found += [_Said(at, name, line, _values(line), True) for name in named]
        else:
            found += [
                _Said(at, name, match[0], (match[1] or match[2],), False)
                for name, pattern in _WORDS.items() for match in pattern.finditer(line)
                if not _ADJUSTED.search(line, 0, match.start())
            ]
    return found


def _values(line: str) -> tuple[str, ...]:
    return tuple(cell.rpartition("：")[2].rpartition(" ")[2] for cell in line.split("；"))


def _pair(reported: Iterable[_Said], booked: Mapping[str, Collection[str]]) -> list[_Said] | None:
    """最早挨着的一对收入和利润。booked 是利润表里的数，有就要对得上（腾讯的利润表，收入合计那一行没有名字）。"""
    seen: dict[str, list[_Said]] = {name: [] for name in _WORDS}
    for said in reported:
        exact = booked.get(said.name)
        if exact and not any(_same(one, two) for one in said.values for two in exact):
            continue
        near = [one for name, others in seen.items() if name != said.name for one in others if _beside(one, said)]
        if near:
            # 同一段里的最好，一段里先报的是合计、后面是各块业务。
            here = [one for one in near if one.at == said.at] or [one for one in near if said.at - one.at <= APART]
            other = (here or [one for one in near if one.at == near[-1].at])[0]
            return sorted((other, said), key=lambda one: one.name != "收入")
        seen[said.name].append(said)
    return None


def _beside(one: _Said, two: _Said) -> bool:
    """是不是一起报的：都在表里、同一期的（腾讯的摘要先列第四季度、再列全年），或者都是用文字报的。不在一段里的，
    先报收入：好未来的年报上一段收在今年的利润上，下一段从去年的收入讲起。"""
    return (
        one.table == two.table
        and two.at - one.at <= (APART if one.table else WORDS_APART)
        and (not one.table or _period(one.text) == _period(two.text))
        and (one.at == two.at or one.name == "收入")
    )


def _period(line: str) -> str:
    """表格这一行头一格是哪一期的。"""
    return line.split("；", 1)[0].rpartition("：")[2].rpartition(" ")[0]


def _same(one: str, two: str) -> bool:
    """是不是同一个数，位数少的是另一个四舍五入来的：「279亿」和表里的「27,860,652」千元。只有一位数的、占比的不比。"""
    if "%" in one + two:
        return False
    short, long = sorted((re.sub(r"\D", "", value).lstrip("0") for value in (one, two)), key=len)
    return len(short) > 1 and int(short) == int(int(long) / 10 ** (len(long) - len(short)) + 0.5)


def _report(chunks: Sequence[Mapping], pair: Sequence[_Said]) -> Report:
    at = sorted({said.at for said in pair})
    if not all(said.table for said in pair):
        return Report(tuple(at), tuple(said.text for said in sorted(pair, key=lambda said: said.at)))
    at = range(at[0], at[-1] + 1)  # 收入、净利润隔着一段的（超威半导体），经营利润在中间那一段
    lines: dict[str, list[str]] = {name: [] for name in _TOLD}
    for number in at:
        for line in chunks[number]["body"].split("\n"):
            for name in rows(line) | ({"经营利润"} if _OPERATING.fullmatch(item(line)) else set()):
                kept = lines.get(name)
                if kept is None or len(kept) == _TOLD[name] or line in kept or _period(line) != _period(pair[0].text):
                    continue
                kept.append(line)
    return Report(tuple(at), tuple(line for found in lines.values() for line in found))
