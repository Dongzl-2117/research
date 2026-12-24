"""每块业务的收入多了、少了，公司自己说为什么：从财报的话里挑出讲原因的那一句。

收入表上只有「智能手机 456 亿元，少 0.8%」，生意怎么了写在后面的讨论里：「智能手机收入由……减少 0.8% 至……，主要是
由于智能手机出货量减少，惟部分被智能手机 ASP 上升所抵销」。表上已经有的数不用再摆一遍，只留「主要是由于」往后的半句；
腾讯那样先报数、下一句才讲原因的，摆下一句。话里的数和表上这一块的对不上就不要：可能说的是另一段时间、毛利，或者重名的
另一样。净利润为什么变，拿 results 认出来的那几句。

纯文字，不连库、不调模型。
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping, Sequence
from typing import NamedTuple

from researchlib import readable
from researchlib.filings import NAME_ROW, movers, results, row, topic
from researchlib.filings.glossary import as_filed
from researchlib.filings.split import Part, Split, bare

MOST = 2  # 净利润最多摆几条
_ENOUGH = 0.2  # 一项让利润多赚少赚的钱，至少占到这么多才算是它的原因
_PROFIT = results.names([(1.0, ("净利润",))])  # 各家怎么写它
# 报完数以后，往后看几句找原因；再往后讲的多半是别的事。
_NEXT = 3
_ELSEWHERE = re.compile(
    r"现金|流动[资性]|财务资源|应[收付]|存货|资本[性开]|股息|展望|风险|附注|liquidity|cash flow|capital resources"
    r"|outlook|risk|(?:^|› )notes?\b|non-gaap|critical accounting", re.I)
_SALES = re.compile(r"收入|(?<!综合)收益|营业额|销售额|销售(?=较|同比|增|减)|\brevenues?\b|\bsales\b", re.I)
_NOT_SALES = re.compile(
    r"成本|费用|开支|毛利|利润|溢利|盈利|亏损|分部业绩|现金|应[收付]|递延|经调整"
    r"|\b(?:costs?|expenses?|income|profit|margin|loss(?:es)?|earnings|adjusted|backlog|deferred)\b", re.I)
# 卖得多了不说明赚得多：毛利、费用、投资收益才是原因。
_SALES_ONLY = re.compile(
    r"^(?!.*(?:成本|费用|开支|毛利|利润|溢利|其他|投资|公允|财务)).*(?:收入|营业额|销售额)"
    r"|^(?!.*(?:cost|expense|income|profit|margin|gain|loss|tax)).*\b(?:revenues?|sales)\b", re.I)
# 单独一季的财报里，也讲年初到现在的。
_LONGER = re.compile(r"[六九]个月|[首前]三季|[上下]半年|\b(?:six|nine) months\b", re.I)
_THREE = re.compile(r"三个月|第[一二三四]季|\bthree\b|\bquarter\b|\bQ[1-4]\b", re.I)
_NAMED = re.compile(
    r"由|为|较|占|同比|按年|增|减|下降|上升|人民币| (?:was|were|increased|decreased|of|in|for|as)\b|[$€¥(（]")
_STOP = re.compile(r"[。！？]|[.!?](?=\s|$)")
_TWO_PROFITS = re.compile(r"扣非|扣除非经常|经调整|非国际|non-gaap|adjusted", re.I)
_UP = re.compile(r"增[加长至多]|上[升涨]|提[升高]|\bincreas|\bup\b|\bgrew\b|\bgrow|\brose\b|\bhigher\b", re.I)
_DOWN = re.compile(r"减[少至]|下[降跌滑]|降[低至]|\bdecreas|\bdown\b|\bdeclin|\bfell\b|\blower\b", re.I)
_RATE = re.compile(r"(?<![\d.,])(\d[\d,]*+(?:\.\d+)?+)\s?[%％]")
_MONEY = re.compile(
    r"(?<![\d.,/])(\d[\d,]*+(?:\.\d+)?+)\s?(千万|百万|亿|万(?=元)|千(?=元)|billion|million)"
    r"|(?<=[$€¥])\s?(\d[\d,]*+(?:\.\d+)?+)(?!\s?(?:billion|million)|[\d%])", re.I)
_UNITS = {"千万": 1e7, "百万": 1e6, "亿": 1e8, "万": 1e4, "千": 1e3, "billion": 1e9, "million": 1e6}
# 折成美元的不是表上的那个数。
_CONVERTED = re.compile(r"[（(][^（）()]{0,24}(?:US\$|美元)[^（）()]{0,16}[）)]")
# 原因从哪个字起：「主要是由于」「driven by」起头的从它起，「受……所驱动」的从这半句开头起。
_LEADS = re.compile(
    r"(?:此乃|乃|其)?(?:主要|部分)?(?:[是系为因乃]\s?)?(?:由于|因为|得益于?|归因于|受[惠益]于?|反映了?|来自|主要[是因系为受])"
    r"|(?:primarily |mainly |largely |partially |principally )*"
    r"(?:due to|driven by|because|reflect\w*|attributable to|as a result of|resulting from|led by)", re.I)
_CLAUSE = re.compile(r"[，；。]|(?<=[a-z\d%)]), ")
_ON_LAST = re.compile(r"环比|按季|较上一?季|\bsequential|(?:prior|previous|preceding) quarter", re.I)
_ON_YEAR = re.compile(r"同比|按年|去年|上年|year", re.I)
# 句首的「2026年第三季度，我们的」「Net sales for the」：名字在它后面。
_WHOSE = re.compile(
    r"^(?:截至[^，]{1,16}(?:止[^，]{1,6})?[，,]|20\d\d年(?:第[一二三四]季度?|[上下]半年|前三季度)?[，,]?|报告期内[，,]?|本季度?[，,]?"
    r"|其中[，,]?|于|来自|我们的?|本集团的?|本公司的?|公司的?|[•·‧‒–—－-]\s*|(?:our|the) "
    r"|(?:total |net )*(?:sales|revenues?) (?:in|for|from|of) )+", re.I)
# 「按年增加主要由于……」「The increase was driven by ……」：说的还是上一句那块业务，只留原因。
_STILL = re.compile(
    r"^[\W_]*(?:(?:该|其|按年|按季|同比|及|的|有关|上述|收入|销售|整体)*(?:增[加长幅]|减少|下降|上升|变动)|主要"
    r"|(?:the|these|this|such) (?:\w+ ){0,4}(?:increases?|decreases?|growth|declines?|changes?)\b)", re.I)
_FILLER = re.compile(r"[\W_]|^the\b", re.I)
_WORDY = re.compile(r"(?:分部|业务|产品|收入|销售额?|及相关服务|net|revenues?|sales|segments?|products?)+$", re.I)
# 「其他」这种名字哪里都有，后面紧跟着写收入的才是它。
_VAGUE = re.compile(r"(?:其[他它].{0,3}|(?:all)?others?(?:revenues?)?|服务|产品|services?|products?)", re.I)
_ITS_SALES = re.compile(r"(?:业务|产品|服务|分部|营业|净|net|operating)*(?:收[入益]|销售|revenue|sales)")
# 几块都叫「Intel Products ……」的，话里只写「DCAI revenue was」。
_SHORT = re.compile(r" ([A-Z]{3,})$")
_FIGURE = re.compile(r"\d[\d,.]*+\s?(?:[%％亿]|百万|billion|million)|[$€¥]\s?\d", re.I)
_COMPARED = re.compile("的比较$|compared (?:to|with)", re.I)
_ENDED = re.compile(r"[。！？.!?；;:：]$")
# 名字前面最多还能有几个字。
_BEFORE = 6


class Why(NamedTuple):
    """一条原因：在第几段，讲原因的那半句（或者整句），原字。"""

    at: int
    text: str


class _Said(NamedTuple):
    at: int
    heading: str
    text: str


def of_parts(chunks: Sequence[Mapping], split: Split) -> dict[str, Why]:
    """{这一块叫什么: 为什么}。公司没讲的没有。"""
    every = list(_sentences(chunks))
    keys = {part.name: _keys(part.name) for part in split.parts if part.value > 0}
    found: dict[str, tuple[int, Why]] = {}
    for at, said in enumerate(every):
        head = _head(said.text)
        part = _about(head, split.parts, keys)
        if part is None or not (sure := _agrees(head, part)):
            continue
        for later in every[at:at + 1 + _NEXT]:
            told_of = part if later is said else _about(_head(later.text), split.parts, keys)
            if (later.at, later.heading) != (said.at, said.heading) or told_of not in (part, None):
                break
            if why := _why(later.text, itself=told_of is part) or _next(every, at, later):
                rank = sure * 2 + (later is said)
                if part.name not in found or rank > found[part.name][0]:
                    found[part.name] = rank, Why(later.at, why)
                break
            if later is not said and _NOT_SALES.search(later.text):  # 讲到成本、利润去了
                break
    return {name: why for name, (_, why) in found.items()}


def of_profit(chunks: Sequence[Mapping], title: str, pull: float, *, months: int) -> list[Why]:
    """净利润为什么没跟着收入走，公司自己说的头一两条。pull：和收入一起涨跌的话，该赚多少；比它多赚（负数是少赚）的钱。

    公司直接说净利润为什么变的，就摆那一句；没有的，看哪几项费用、收益让它多赚少赚得最多，摆公司怎么解释那几项。
    months：说的是几个月的利润。"""
    chunks = [dict(chunk, title=title) for chunk in chunks]
    told = results.telling(chunks, _PROFIT, longer=months > 3, why=True)
    if told is None:
        return []
    if not told.more and (why := _itself(_whole(chunks, told.at, told.near))):
        return [Why(told.at, why)]
    moved: dict[str, Why] = {}
    for one in sorted(movers.told(chunks), key=lambda one: -abs(one.by)):
        if one.by * pull <= 0 or abs(one.by) < abs(pull) * _ENOUGH or _SALES_ONLY.search(one.name):
            continue
        name, at = _item(one), one.said[-1][0]
        said = _whole(chunks, at, one.said[-1][1])
        if name not in moved and not (months == 3 and _LONGER.search(said) and not _THREE.search(said)):
            if why := _explained(name, said, apart=len(one.said) > 1):
                moved[name] = Why(at, why)
    return list(moved.values())[:MOST]


def _whole(chunks: Sequence[Mapping], at: int, said: str) -> str:
    """摘出来的一截补成一整句。"""
    line = next((line for line in readable.tidy(chunks[at]["body"]) if said in line), said)
    end = line.index(said) + len(said)
    if row(line) is None and not _ENDED.search(said.rstrip()):
        stop = _STOP.search(line, end)
        end = stop.end() if stop else len(line)
    return as_filed(line[line.index(said):end]).strip()


def _itself(said: str) -> str:
    """讲净利润的这一句（表格的话是写着原因的那一格）里，讲原因的那半句。"""
    if cells := row(said):
        return cells.why.partition(" ")[2] if cells.reasoned else ""
    # 「归母净利润增长31%，扣非净利润减少1.5亿元，主要系……」：原因说的是后一样，整句留下。
    return (said if _TWO_PROFITS.search(movers.before_why(said)) else _why(said, itself=True)).strip()


def _explained(name: str, said: str, *, apart: bool) -> str:
    """公司怎么解释这一项。apart：报数和讲原因是两句，后一句没写是哪一项的（「增加主要是由于服务器折旧」），补上名字。"""
    if cells := row(said):
        return f"{cells.label}：{cells.why.partition(' ')[2]}" if cells.reasoned else ""
    if apart and _STILL.match(said):
        return f"{name}：{said}" if name and len(name) <= 40 and not re.search(r"\d", name) else ""
    return said


def _item(one: movers.Mover) -> str:
    """「2026年第三季度研发开支为人民币」是「研发开支」。"""
    line = row(one.held or one.said[0][1])
    name = _WHOSE.sub("", as_filed(line.label if line else one.name))
    return _NAMED.split(name)[0].strip(" ：:，,")


def _next(every: Sequence[_Said], at: int, later: _Said) -> str:
    """「2026年第三季与2025年第三季的比较」这种一段讲一块的：先报数，紧接着就讲怎么来的，不一定写「由于」。"""
    follows = at + 1 < len(every) and later is every[at + 1]
    return later.text if follows and _COMPARED.search(later.heading) and not _NOT_SALES.search(later.text) else ""


def _sentences(chunks: Sequence[Mapping]) -> Iterator[_Said]:
    for at, chunk in enumerate(chunks):
        if _ELSEWHERE.search(chunk["heading"] or ""):
            continue
        lines = readable.tidy(as_filed(chunk["body"]))
        words = [number for number, line in enumerate(lines) if row(line) is None and not NAME_ROW.fullmatch(line)]
        kept, line = "", -1
        for unit in readable.units(lines):
            if unit.line not in words:
                continue
            # 太长的一句，units 在逗号处分成了几截，接回去。
            kept, line = (kept if unit.line == line else "") + unit.of(lines), unit.line
            if _ENDED.search(kept.rstrip()) or unit.end >= len(lines[line]):
                yield _Said(at, chunk["heading"] or "", kept.strip())
                kept = ""


def _keys(name: str) -> tuple[str, ...]:
    """话里可能怎么叫这一块，长的在前。"""
    plain = bare(name)
    short = _SHORT.search(plain)
    names = (_WORDY.sub("", plain).strip() or plain, *(short.groups() if short else ()))
    return tuple(_plain(one) for one in names)


def _plain(text: str) -> str:
    return _FILLER.sub("", text).casefold()


def _head(said: str) -> str:
    """报数的那半句，讲原因以前的。"""
    return _CONVERTED.sub("", movers.before_why(said))


def _about(head: str, parts: Sequence[Part], keys: Mapping[str, tuple[str, ...]]) -> Part | None:
    """这一句报的是哪一块的收入：名字写在句首、数的前面。几块都对得上的，要名字最长的。"""
    figure = _FIGURE.search(head)
    before = head[:figure.start()] if figure else head
    if not _SALES.search(before) or _NOT_SALES.search(before):
        return None
    said = _plain(_WHOSE.sub("", before))
    hits = [
        (len(key), part) for part in parts for key in keys.get(part.name, ())
        if (said.startswith(key) and _ITS_SALES.match(said, len(key)) if _VAGUE.fullmatch(key)
            else 0 <= said.find(key) <= _BEFORE)]
    return max(hits, key=lambda hit: hit[0], default=(0, None))[1]


def _agrees(head: str, part: Part) -> int:
    """话里的数和表上这一块的对得上是 2；话里没写数、涨跌的方向一样是 1；对不上是 0。"""
    if part.last is None and part.grew is None:
        return 0
    grew = part.grew if part.grew is not None else (part.value / part.last - 1) * 100 if part.last else 0.0
    rates = [float(rate.replace(",", "")) for rate in _RATE.findall(head)]
    sums = [_amount(found) for found in _MONEY.finditer(head)]
    if not rates and not sums:
        turn = (_UP.search(head) is not None) - (_DOWN.search(head) is not None)
        return 1 if turn and turn * grew > 0 else 0
    change = abs(part.value - part.last) if part.last is not None else None
    if rates:
        return 2 if any(abs(rate - abs(grew)) <= 0.6 for rate in rates) else 0
    near = [part.value, *([part.last, change] if part.last is not None else [])]
    return 2 if any(abs(one - value) <= max(step, value * 0.005) for one, step in sums for value in near) else 0


def _amount(found: re.Match) -> tuple[float, float]:
    """多少整元，写到哪一位（差一位以内算一样）。"""
    number, unit = (found[3], 1e6) if found[3] else (found[1], _UNITS[found[2].casefold()])
    _, _, decimals = number.partition(".")
    return float(number.replace(",", "")) * unit, unit / 10 ** len(decimals)


def _why(said: str, *, itself: bool) -> str:
    """讲原因的字。itself：就是报数的那一句。没讲原因、说的是利润和成本的，是空的。"""
    because = topic.CAUSE.search(said)
    if because is None or not movers.reason(said):
        return ""
    head = said[:because.start()]
    if not itself and _NOT_SALES.search(head):
        return ""
    compared = [clause for clause in re.split("[，,；;]", head) if _ON_LAST.search(clause) or _ON_YEAR.search(clause)]
    if compared and _ON_LAST.search(compared[-1]) and not _ON_YEAR.search(compared[-1]):  # 说的是和上一季比
        return ""
    if not itself and not _STILL.match(said):
        return said if _SALES.search(said) else ""
    leads = _LEADS.search(said)
    if leads and leads.start() <= because.end():
        return said[leads.start():].strip()
    clause = max((at.end() for at in _CLAUSE.finditer(said, 0, because.start())), default=0)
    return said[clause:].strip()
