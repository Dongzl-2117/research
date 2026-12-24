"""每块业务的收入多了、少了，公司自己说为什么：从财报的话里挑出讲原因的那一句。

收入表上只有「智能手机 456 亿元，少 0.8%」，生意怎么了写在后面的讨论里：「智能手机收入由……减少 0.8% 至……，主要是
由于智能手机出货量减少，惟部分被智能手机 ASP 上升所抵销」。表上已经有的数不用再摆一遍，只留「主要是由于」往后的半句；
腾讯那样先报数、下一句才讲原因的，摆下一句。话里的数和表上这一块的对不上就不要：可能说的是另一段时间、毛利，或者重名的
另一样。利润表上的一项（of_items）、净利润（of_net）为什么变，也这样找，数和利润表上的对。

纯文字，不连库、不调模型。
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from typing import NamedTuple

from researchlib import readable
from researchlib.filings import NAME_ROW, Row, ledger, movers, row, topic
from researchlib.filings.bridge import MARGIN, Bridge, Item
from researchlib.filings.glossary import as_filed
from researchlib.filings.split import Part, Split, bare

NET_PROFIT = "净利润"
_ENOUGH = 0.2
_SAME_NAME = 0.6  # 话里写着的名字和利润表上的行名，至少有这么多是一样的
# 报完数以后，往后看几句找原因；再往后讲的多半是别的事。
_NEXT = 3
_ELSEWHERE = re.compile(
    r"现金|流动[资性]|财务资源|应[收付]|存货|资本[性开]|股息|展望|风险|附注|liquidity|cash flow|capital resources"
    r"|outlook|risk|(?:^|› )notes?\b|non-gaap|critical accounting", re.I)
_SALES = re.compile(r"收入|(?<!综合)收益|营业额|销售额|销售(?=较|同比|增|减)|\brevenues?\b|\bsales\b", re.I)
_NOT_SALES = re.compile(
    r"成本|费用|开支|毛利|利润|溢利|盈利|亏损|分部业绩|现金|应[收付]|递延|经调整"
    r"|\b(?:costs?|expenses?|income|profit|margin|loss(?:es)?|earnings|adjusted|backlog|deferred)\b", re.I)
_MARGIN = re.compile(r"毛利率|gross (?:profit )?margin|gross profit (?:rate|as a percentage of)", re.I)
_GROSS = re.compile(r"(?:整体|总)?毛利(?:润|总?额)?(?!率)|gross profit\b(?! (?:margin|rate|as a))", re.I)
# 讲毛利为什么多了，这样的才也说明毛利率：「由于收入增加」说明不了。
_OF_MARGIN = re.compile(
    r"成本|毛利率|效率|利用率|结构|组合|占比|折旧|[单售]价|价格|\b(?:costs?|margins?|mix|pric(?:e|es|ing))\b", re.I)
_SALES_COST = re.compile(
    r"(?:(?:in|de)creases? in )?(?:(?:营业|销售|收入)成本|(?:total )?costs? of (?:sales|goods|revenues?))", re.I)
# 「销售成本占收入百分比减少主要由于……」：说的就是毛利率。
_SHARE = re.compile(r"占(?:总?收入|收益|营业额)的?(?:百分比|比例|比重)|\bas a percentage of ", re.I)
# 一块业务、一个地区的毛利率，不是整个公司的。
_ONE_PART = re.compile(r"分部|业务|产品|服务|汽车|车辆|手机|segment|products?\b|services?\b", re.I)
_RATIO = re.compile("率|占比|比例")
_NET = re.compile(
    r"净[利亏][润损]|(?:期内|年内|股东应占|持有人应占|归属[^，。]{0,16}的)(?:溢利|盈利|利润)|利润总额"
    r"|\bnet (?:income|earnings|loss)\b", re.I)
_NOT_NET = re.compile(r"率|扣除非|扣非|经调整|准则|每股|分部|non-gaap|adjusted|per share|noncontrolling", re.I)
# 比两处的名字时不看的字。
_NAME_NOISE = re.compile(r"[（(][^（）()]*[）)]|净额|净值|合计|总额|[╱/⁽⁾¹²³⁴*]|本(?:集团|公司)的?|我们的?")
_SMALL_WORDS = {"the", "and", "our", "net", "total", "for", "from", "other", "expense", "income"}
# 收进来的和花出去的，名字里别的字一样也是两项：Interest income、Interest expense。所得税（income tax）不算。
_IN_OR_OUT = re.compile(r"\b(income|expense)s?\b(?! tax)", re.I)
# 话里用缩写的。
_ALSO = tuple((re.compile(full, re.I), re.compile(short)) for full, short in (
    ("^research and development", r"\bR&D\b"), ("general and administrative", r"\bSG&A\b"),
    (r"^other income \(expense\)", r"\bOI&E, net\b")))
# 投资赚了亏了多少，写的是「primarily related to」「is primarily from」「included $4.1 billion of net losses from」。
_FROM = re.compile(
    r"(?:is |are |was |were )?(?:primarily|mainly|largely) (?:related to|from)|\bincluded (?:a )?\$", re.I)
# 没讲为什么变，写着里头一笔大钱是从哪来的：「In Q3 2025, we recognized a $5.5 billion pre-tax gain in interest and
# other, net related to the sale of 51% of Altera」。
_CAME = re.compile(
    r"\b(?:from (?!(?:dis)?continu|(?:about |approximately )?(?:RMB|US\$|[$€¥\d])|Q\d|[a-z]+ \d|the (?:same|prior))"
    r"|(?:related|relating) to\b|associated with\b|for an? (?!total))", re.I)
_LED_TO = re.compile(
    r"\bresulting in (?:an? )?[$€¥]?$|\b(?:related to|associated with) [^$€¥.;,]{1,60} of [$€¥]?$", re.I)
_TAX_ITSELF = re.compile(
    r"(?<!unrecognized )\btax (?:benefit|expense|charge|provision)|\bprovision for (?:income )?tax", re.I)
# 去年的还是今年的，这一句里得写着；「These charges consisted of ……」的，看上一句。
_WHEN = re.compile(r"20\d\d|\bQ[1-4]\b|(?:prior|current|last|same)[- ](?:year|quarter|period)|年|季|期", re.I)
_YEAR = re.compile(r"(?<!\d)20\d\d(?!\d)")
_THESE = re.compile(r"(?:these|this|such) ", re.I)
_LINK = re.compile(r"^(?:in addition|additionally|accordingly|as a result|此外|另外|因此)[,，]\s?", re.I)
# 不是花了多少、赚了多少：账上还剩多少的（「an allowance for credit losses of $165 million」），表下面的脚注。
_BALANCE = re.compile(r"\ballowance for|^\W*(?:at|as of) [a-z]+ \d|^[（(⁽]", re.I)
_NEAR = 60  # 那笔钱前后这么多字里写着是哪一项
_TAX = re.compile(r"所得税|税[项费]|\btax", re.I)
_TAX_RATE = re.compile(r"(?:实际|有效)(?:所得)?税率|\beffective (?:income )?tax rate", re.I)
_RATE_TURNED = re.compile(
    r"\btax rate (?:for [^,.;]{1,40} )?(?:was (?:lower|higher)|(?:in|de)creased)\b[^,.;]{0,24}\bcompared (?:to|with)\b"
    r"(?! the (?:U\.S\. |federal )*statutory)[^.;]*(?:due|related|attributable) to\b", re.I)
_BULLET = re.compile(r"^[\s•·‧‒–—－+\-]+")
_ITEM_END = re.compile(r"\s?[;；,，](?:\s?(?:and|以及|及))?$")
# 不写「由于」，直接列是哪几笔的：「较上年同期增加18,457万元，变动主要包括：1）公司完成股权处置，……；2）……」「其中(1)受
# 汇率波动，2026年上半年汇兑损失7.2亿元，而2025年上半年汇兑收益1.2亿元；及(2)……」。只留头一条，它最大。
_MADE_OF = re.compile(r"变动主要(?:包括|为)[:：]?\s?")
_OF_THEM = re.compile(r"^其中[，,:：]?\s?")
# 上交所半年报、年报的格式，表下面一项一行：「财务费用变动原因说明：汇率变动导致汇兑损失增加。」几项挤在一行里的也有。
_STATED = re.compile(
    r"(?:^|(?<=[。；;]))\s*(?:[（(]?\d{1,2}[)）.、]\s*)?([^。；;：:]{2,40}?)(?:变动|增加|减少)?(?:主要)?原因(?:说明)?[:：]"
    r"\s*([^。]+。?)")
_FIRST = re.compile(r"^[（(]?1[)）、]\s?")
_REST = re.compile(r"\s?[;；](?:\s?[及和以]*\s?[（(]?2[)）、].*)?$")
_APART = re.compile(r"(\d[\d.]*+)个百分点")
_HALF = 0.5  # 「其中……」那一笔，这一期和上年同期差的至少有这一项变了的一半
_POINTS = re.compile(r"(\d[\d.]*+) percentage points?\b")
# 「各种因素，没有一项是重大的」等于没说。
_NOTHING = re.compile(r"none of which|various factors", re.I)
_UP = re.compile(r"增[加长至多]|上[升涨]|提[升高]|\bincreas|\bup\b|\bgrew\b|\bgrow|\brose\b|\bhigher\b", re.I)
_DOWN = re.compile(r"减[少至]|下[降跌滑]|降[低至]|\bdecreas|\bdown\b|\bdeclin|\bfell\b|\blower\b", re.I)
_RATE = re.compile(r"(?<![\d.,])(\d[\d,]*+(?:\.\d+)?+)\s?[%％]")
_MONEY = re.compile(
    r"(?<![\d.,/])(\d[\d,]*+(?:\.\d+)?+)\)?\s?(千万|百万|亿|万(?=元)|千(?=元)|billion|million)"
    r"|(?<=[$€¥])\s?(\d[\d,]*+(?:\.\d+)?+)(?!\s?(?:billion|million)|[\d%])", re.I)
_UNITS = {"千万": 1e7, "百万": 1e6, "亿": 1e8, "万": 1e4, "千": 1e3, "billion": 1e9, "million": 1e6}
# 折成美元的不是表上的那个数。
_CONVERTED = re.compile(r"[（(][^（）()]{0,24}(?:US\$|美元)[^（）()]{0,16}[）)]")
# 原因从哪个字起：「主要是由于」「driven by」起头的从它起，「受……所驱动」的从这半句开头起。
_LEADS = re.compile(
    r"(?:此乃|乃|其)?(?:主要|部分)?(?:[是系为因乃]\s?)?(?:由于|因为|得益于?|归因于|受[惠益]于?|反映了?|来自|主要[是因系为受])"
    r"|(?:primarily |mainly |largely |partially |principally )*"
    r"(?:due to|driven by|because|reflect\w*|attributable to|as a result of|resulting from|led by)"
    r"|(?:primarily|mainly|largely) (?:related to|(?:came )?from)", re.I)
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
    r"^[\W_]*(?:(?:该|其|按年|按季|同比|及|的|有关|上述|收入|销售|整体|金额|占收入的?(?:百分比|比例|比重))*"
    r"(?:增[加长幅]|减少|下降|上升|变动)|主要"
    r"|(?:the|these|this|such) (?:\w+ ){0,4}(?:increases?|decreases?|growth|declines?|changes?)\b)", re.I)
# 「销售成本为191亿元，环比减少3%，主要是由于……，同比增长4%，主要是由于……」：要和去年比的那一半。
_BOTH = re.compile(r"^([^，]{2,60}，)环比[^；。]*?，(同比(?:增|减|上|下)[^，；。]{1,20}，[^；。]*。?)")
_FILLER = re.compile(r"[\W_]|^the\b", re.I)
_WORDY = re.compile(r"(?:分部|业务|产品|收入|销售额?|及相关服务|net|revenues?|sales|segments?|products?)+$", re.I)
# 「其他」这种名字哪里都有，后面紧跟着写收入的才是它。
_VAGUE = re.compile(r"(?:其[他它].{0,3}|(?:all)?others?(?:revenues?)?|服务|产品|services?|products?)", re.I)
_ITS_SALES = re.compile(r"(?:业务|产品|服务|分部|营业|净|net|operating)*(?:收[入益]|销售|revenue|sales)")
# 英文的名字和 revenue 之间可以有的字。
_BETWEEN = re.compile(
    r"(?:and|segment|business(?:es)?|comparable|operating|products?|services?|solutions?|net|total)*"
    r"(?:(?:had|recorded|saw|reported|posted|achieved|generated).*)?")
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
    every = list(_on_year(chunks))
    keys = {part.name: _keys(part.name) for part in split.parts if part.value > 0}
    found: dict[str, tuple[int, Why]] = {}
    for at, said in enumerate(every):
        head = _head(said.text)
        part = _about(head, split.parts, keys)
        if part is None or not (sure := _agrees(head, part)):
            continue
        for number, later in enumerate(every[at:at + 1 + _NEXT], at):
            told_of = part if later is said else _about(_head(later.text), split.parts, keys)
            if (later.at, later.heading) != (said.at, said.heading) or told_of not in (part, None):
                break
            if why := _listed(every, number, _why(later.text, itself=told_of is part)) or _next(every, at, later):
                rank = sure * 2 + (later is said)
                if part.name not in found or rank > found[part.name][0]:
                    found[part.name] = rank, Why(later.at, _OF_THEM.sub("", _ITEM_END.sub("", why)))
                break
            if later is not said and _NOT_SALES.search(later.text):  # 讲到成本、利润去了
                break
    return {name: why for name, (_, why) in found.items()}


def of_items(
    chunks: Sequence[Mapping], bridge: Bridge, items: Iterable[Item], year: int, splits: Iterable[Split] = (),
) -> dict[str, Why]:
    """{利润表上的哪一项: 公司说它为什么多了少了}。话里的数要和利润表上这一项的对得上：「研发开支增加 42%」有一块业务
    的，有年初到现在的，有和上一季比的。没讲为什么的，看税率差在哪、里头一笔大钱是从哪来的；毛利率看哪一块业务拉得最多。
    year：这份财报说的是哪一年。splits：收入分几块。"""
    every = list(_on_year(chunks))
    rows = [(at, line) for at, line in _reasoned_rows(chunks) if not _RATIO.search(line.label)]
    span = "季" if bridge.months == 3 else "年"
    found = {
        item.name: why for item in bridge.items
        if (why := _stated(rows, item, bridge) or _goodwill(chunks, rows, item))}
    for item in items:
        if item.name in found:
            continue
        rates = _tax_rates(every, item, year, span)
        if told := _told(every, item, bridge, year, rates):
            found[item.name] = told[1]
            continue
        for at in (*_of_points(every, rates), *_inside(every, item, year, span)):
            if since := _dated(every, at):  # 看不出是今年的还是去年的，摆出来会认错
                found[item.name] = Why(every[at].at, _LINK.sub("", _ITEM_END.sub("", since)))
                break
        if item.name == MARGIN and (at := _of_a_part(every, item, bridge, year, splits)) is not None:
            found[item.name] = Why(every[at].at, every[at].text)
    return found


def _stated(rows: Sequence[tuple[int, Row]], item: Item, bridge: Bridge) -> Why | None:
    """写明了是哪一项的那几行里，名字和这一项最像的。只写这笔钱是怎么来的（「形成原因说明」），排在写为什么变的后面。
    毛利率看毛利那一行：两样一起高、一起低，又讲到价格、成本、结构的。"""
    name = item.name
    if name == MARGIN:
        sold, sold_last = bridge.revenue
        if (item.now > item.last) != (item.now * sold_last > item.last * sold):
            return None
        name, rows = "毛利", [(at, line) for at, line in rows if _OF_MARGIN.search(line.why)]
    alike, _changed, number = max(
        ((_same_row(name, line.label), not line.why.startswith("形成"), -number)
         for number, (_at, line) in enumerate(rows)), default=(0.0, False, 0))
    return Why(rows[-number][0], _spoken(rows[-number][1])) if alike > _SAME_NAME else None


def _same_row(name: str, label: str) -> float:
    """表里的行名和利润表上的像几成。「资产减值」就是「资产减值损失」；「信用减值损失」和它、「其他综合收益」和「其他收益」，
    是两样。"""
    short = _NAME_NOISE.sub("", label).strip()
    mine, its = _pieces(name), _pieces(label)
    return 1.0 if len(short) > 2 and name.startswith(short) else len(mine & its) / max(len(mine), len(its), 1)


def _goodwill(chunks: Sequence[Mapping], rows: Sequence[tuple[int, Row]], item: Item) -> Why | None:
    """资产减值损失没讲原因的，看商誉。伊利只在资产负债那一节写着「商誉减少原因：本期计提澳优乳业商誉减值所致」：少的
    那一截够这一项变了的一半，减的就是它。"""
    told = next(((at, line) for at, line in rows if line.label == "商誉" and "减值" in line.why), None)
    if told is None or not item.name.startswith("资产减值"):
        return None
    for line in ledger.lines(chunks):
        sums = [
            amount * ledger.unit(line.cells.label, name, line.name, line.above)
            for name, value in zip(line.cells.names, line.cells.values, strict=True)
            if "比例" not in name and (amount := ledger.number(value))] if line.cells.label == "商誉" else []
        if len(sums) == 2 and abs(sums[0] - sums[1]) >= abs(item.now - item.last) * _HALF:
            return Why(told[0], _spoken(told[1]))
    return None


def _spoken(line: Row) -> str:
    """写着原因的那一格，去掉列名和它后面的一格（「是否具有可持续性 否」）。"""
    return _ITEM_END.sub("", line.why.partition(" ")[2].partition("；是否")[0].strip())


class Spoken(NamedTuple):
    """一份财报拆成一句一句：every 去掉了配的中文，拿来认；printed 照原样，拿来摆。一句对一句，对不上的是空的。"""

    every: Sequence[_Said]
    printed: Sequence[_Said]

    @classmethod
    def of(cls, chunks: Sequence[Mapping]) -> Spoken:
        every, printed = (list(_sentences(chunks, plain)) for plain in (as_filed, str))
        return cls(every, printed) if len(every) == len(printed) else cls((), ())


def sentences(spoken: Spoken, item: Item, sales: float, year: int, span: str) -> list[tuple[int, str]]:
    """公司讲利润表上的一项为什么变的整句，照原样，各在第几段：报数的那一句、讲原因的那一句。话里的数和这一项的对不上
    不要。没讲为什么的，是里头一笔大钱从哪来的（_inside），所得税是税率变了多少的那一句。

    item 的两个数都是 0 的是个小标题，找它下面几行合着讲的那一句。sales：这一期的收入。span：要一季的还是更长的。"""
    every, printed = spoken
    if not (item.now or item.last):
        found = [at for at, said in enumerate(every) if _of_group(said, item.name, year, span)][:1]
    else:
        rates = _tax_rates(every, item, year, span)
        found = _why_sentences(every, item, sales, year, rates) or sorted(_inside(every, item, year, span)[:2]) or [
            *rates[:1], *_of_points(every, rates)[:1]]
    return [(printed[at].at, printed[at].text) for at in dict.fromkeys(found)]


def _why_sentences(every: Sequence[_Said], item: Item, sales: float, year: int, rates: Sequence[int]) -> Sequence[int]:
    """报这一项的那一句，讲它为什么变的那一句。"""
    told = _told(every, item, Bridge(0, (sales, sales), (0.0, 0.0), ()), year, rates, least=2)
    if told is None:
        return ()
    at, why = told
    return at, next((number for number in range(at, len(every)) if why.text in every[number].text), at)


def _of_group(said: _Said, name: str, year: int, span: str) -> bool:
    """「其他收入/（费用）的环比及同比波动主要由于上市公司股票投资公允价值变动」：一个小标题下面的几行，合着讲一遍。"""
    head = _head(said.text)
    return movers.reason(said.text) and not movers.since_last(head, year) and not movers.too_long(
        span, said.text, said.heading) and _alike(
        name, _WHOSE.sub("", head)[:len(name) + _BEFORE]) >= _SAME_NAME


def _tax_rates(every: Sequence[_Said], item: Item, year: int, span: str) -> list[int]:
    """这一项是所得税的，报税率这一期是多少、上年同期是多少的那几句；没写多少，写着比去年高了低了、为什么的也算。"""
    if not _TAX.search(item.name):
        return []
    return [
        at for at, said in enumerate(every) if _TAX_RATE.search(said.text)
        and (len(_RATE.findall(said.text)) > 1 or _RATE_TURNED.search(said.text))
        and not movers.since_last(_head(said.text), year) and not movers.too_long(span, said.text, said.heading)]


def _of_points(every: Sequence[_Said], rates: Sequence[int]) -> list[int]:
    """报完税率，下面一条条列着各差几个百分点的，差得多的在前。"""
    points = {
        number: max(map(float, _POINTS.findall(every[number].text)), default=0.0) for at in rates[:1]
        for number in range(at + 1, len(every))
        if (every[number].at, every[number].heading) == (every[at].at, every[at].heading)}
    return sorted((number for number in points if points[number]), key=lambda number: -points[number])


def _inside(every: Sequence[_Said], item: Item, year: int, span: str) -> list[int]:
    """写着这一项里头一笔大钱是从哪来的：要一季的，写明是一季的在前；再看哪一笔大。这笔钱至少有它变了的两成。"""
    found: dict[tuple[bool, float], int] = {}  # 同一笔钱讲了几遍的，取头一遍
    for at in range(len(every)):
        text = _CONVERTED.sub("", every[at].text)
        told, heading = _dated(every, at) or text, every[at].heading
        if _NOT_NET.search(text) or _BALANCE.search(text) or movers.too_long(span, told, heading):
            continue
        years = {int(one) for one in _YEAR.findall(told)}
        if years and years.isdisjoint((year - 1, year, year + 1)):  # 年报里还讲前年和大前年
            continue
        if _written(text, item.now) and _written(text, item.last):  # 报的是这一项自己，不是它里头的一笔
            continue
        opens = told[:-len(every[at].text)] if _THESE.match(text) else ""
        sums = [_amount(one)[0] for one in _MONEY.finditer(text) if (
            _CAME.search(text, one.end()) or _LED_TO.search(text, 0, one.start())) and _is_in(
            opens + text[max(one.start() - _NEAR, 0):one.end() + _NEAR], item)]
        if sums and max(sums) >= abs(item.now - item.last) * _ENOUGH:
            found.setdefault((span == "季" and movers.quarterly(told, heading), max(sums)), at)
    return [found[most] for most in sorted(found, reverse=True)]


def _is_in(near: str, item: Item) -> bool:
    """那笔钱前后写着的是不是这一项。所得税的叫法多：tax benefit、tax charge、provision for income taxes。"""
    return bool(_TAX_ITSELF.search(near)) if _TAX.search(item.name) else _alike(item.name, near) >= _SAME_NAME


def _dated(every: Sequence[_Said], at: int) -> str:
    """这一句，写着是哪一年的。「These charges consisted of ……」的年份在上一句，两句一起；看不出是哪一年的是空的。"""
    said, before = every[at], every[at - 1] if at else None
    if before and _THESE.match(said.text) and (before.at, before.heading) == (said.at, said.heading) and (
            _WHEN.search(before.text)):
        return f"{_BULLET.sub('', before.text)} {said.text}"
    return _BULLET.sub("", said.text) if _WHEN.search(said.text) else ""


def of_net(chunks: Sequence[Mapping], bridge: Bridge, year: int) -> Why | None:
    """哪一项都没单独讲原因的，看公司直接说净利润为什么变的那一句：携程把去年同期卖投资赚的钱写在净利润那一句里。"""
    for at, line in _reasoned_rows(chunks):
        if _NET.search(line.label) and not _NOT_NET.search(line.label):
            return Why(at, _spoken(line))
    told = _told(list(_on_year(chunks)), Item(NET_PROFIT, *bridge.net, 0), bridge, year)
    return told and told[1]


def _told(
    every: Sequence[_Said], item: Item, bridge: Bridge, year: int, rates: Sequence[int] = (), least: int = 1,
) -> tuple[int, Why] | None:
    """报这一项的是第几句，公司说它为什么变。rates：报税率的那几句，后面常常接着讲税为什么多了。least：对得上几成才要，
    见 _reports。"""
    best, found = least - 1, None
    for at, said in enumerate(every):
        sure = _reports(said, item, bridge, year) or 2 * (at in rates)
        if sure > best and (why := _explained(every, at, item, bridge)):
            best, found = sure, (at, why)
    return found


def _explained(every: Sequence[_Said], at: int, item: Item, bridge: Bridge) -> Why | None:
    """报了这一项的那一句，和后面几句里，讲原因的头一句。

    讲的是去年那笔的（「The net gain of $1.1 billion in Q2 2025 is primarily from ……」），接着往下找讲今年的；没有，
    才用它，整句留下：只留原因，会当成今年的。
    """
    said, of_last, until, moved = every[at], None, at + _NEXT, abs(item.now - item.last)
    opens = _head(said.text) if item.name == MARGIN else ""
    by_cost, by_gross = (opens and not _MARGIN.search(opens) and way.search(opens) for way in (_SALES_COST, _GROSS))
    for number in range(at, len(every)):
        later = every[number]
        if number > until or (later.at, later.heading) != (said.at, said.heading):
            break
        head = _head(later.text, item.name)
        if number == at + 1 and item.name not in (MARGIN, NET_PROFIT) and (why := _one_of_them(later.text, moved)):
            return Why(later.at, why)
        still = later is said or _STILL.match(later.text) or _alike(item.name, head) >= _SAME_NAME or any(
            _written(head, value) for value in (item.now, item.last)) or (
            by_cost and _SALES_COST.search(head) and (_SHARE.search(head) or _SALES_COST.match(_WHOSE.sub("", head))))
        if still and (why := _why_item(every, number, item)):
            if by_gross and not _MARGIN.search(head) and not _OF_MARGIN.search(why):
                continue
            if by_cost and not _SHARE.search(head) and not _MARGIN.search(head):
                # 讲的是成本的钱数为什么多了少了，后面讲它占收入几成的更说明毛利率。
                of_last = of_last or (Why(later.at, why) if _against(item, bridge) else None)
                continue
            if not _only_last(head, item):
                return Why(later.at, why)
            of_last, until = of_last or Why(later.at, later.text), number + _NEXT
        elif not still and not of_last and _MONEY.search(head):  # 换了一项
            break
    return of_last


def _against(item: Item, bridge: Bridge) -> bool:
    """成本多了、毛利率低了，或者反过来。两样一起多的，成本为什么多说明不了毛利率。"""
    sold, sold_last = bridge.revenue
    return (sold - item.now > sold_last - item.last) == (item.now * sold_last < item.last * sold)


def _one_of_them(said: str, moved: float) -> str:
    """报完数，下一句「其中」有一笔这一期、上年同期各是多少，这一项变了多少，多半就是它。"""
    if not (opens := _OF_THEM.match(said)):
        return ""
    first = _REST.sub("", _FIRST.sub("", said[opens.end():]))
    sums = [_amount(one)[0] for one in _MONEY.finditer(_CONVERTED.sub("", first))]
    return first if len(sums) == 2 and abs(sums[0] - sums[1]) >= moved * _HALF else ""


def _written(said: str, value: float) -> bool:
    """这一句里写着这个数。"""
    return any(abs(one - abs(value)) <= max(step, abs(value) * 0.005)
               for one, step in (_amount(found) for found in _MONEY.finditer(said)))


def _only_last(head: str, item: Item) -> bool:
    """报数的这半句只写了去年的数，也没说涨跌。"""
    return _written(head, item.last) and not _written(head, item.now) and not (
        _RATE.search(head) or _UP.search(head) or _DOWN.search(head))


def _why_item(every: Sequence[_Said], number: int, item: Item) -> str:
    """讲利润表上一项的这一句里，讲原因的字。没讲的、说的是和上一季比的，是空的。"""
    name = _named_first(every[number].text, item.name)
    said = every[number].text[name:]
    because = topic.CAUSE.search(said)
    if because is None or not movers.reason(said):
        if made := _MADE_OF.search(said):
            return _REST.sub("", _FIRST.sub("", said[made.end():]))
        because = _FROM.search(said)
        told = max((_amount(found)[0] for found in _MONEY.finditer(said)), default=0.0)
        # 「also included $14 million of costs」：这么点钱，不是它变了的原因。
        if because is None or told < abs(item.now - item.last) * _ENOUGH:
            return ""
        return said[because.start():].strip()
    if _by_last_quarter(said[:because.start()]):
        return ""
    why = _ITEM_END.sub("", _listed(every, number, _from_lead(said, because)))
    return "" if _NOTHING.search(why) else why


def _named_first(said: str, name: str) -> int:
    """这一句拿这一项的名字起头的，名字有几个字。「Net gain resulting from divestiture of certain operations was
    $536.3 million, due to ……」：名字里的 resulting from 不是在讲原因。"""
    plain = as_filed(name).strip()
    return len(plain) if plain and said.casefold().startswith(plain.casefold()) else 0


def _listed(every: Sequence[_Said], number: int, why: str) -> str:
    """「primarily due to:」，原因一条一条列在下面：取头一条，它最大。头一条自己又往下分的（「an increase in head office
    costs of $88.5 million, comprised of:」），再往下取一层，那里才写着钱花在哪。"""
    while why.endswith((":", "：")):
        at, number = every[number].at, number + 1
        if number >= len(every) or every[number].at != at:
            return ""
        why = _ITEM_END.sub("", _BULLET.sub("", every[number].text))
    return why


def _reasoned_rows(chunks: Sequence[Mapping]) -> Iterator[tuple[int, Row]]:
    """A 股写明了是哪一项为什么变的：一行一项、最后一格写着变动原因的表，「财务费用变动原因说明：……」这样的一行。"""
    for at, chunk in enumerate(chunks):
        body, elsewhere = chunk["body"], _ELSEWHERE.search(chunk["heading"] or "")
        if "原因说明" not in body and (elsewhere or "原因" not in body and "说明" not in body):
            continue
        for line in readable.tidy(body):
            stated = [Row(label, why=f"说明 {why}") for label, why in _STATED.findall(line)]
            for one in stated or (() if elsewhere else (row(line),)):
                if one and one.reasoned:
                    yield at, one


def _reports(said: _Said, item: Item, bridge: Bridge, year: int) -> int:
    """这一句报的是不是这一项。名字像，去年今年的数都对得上（或者涨跌的幅度对得上）是 3，只对得上今年的是 2；没写数，
    写在句首、涨跌对得上是 1。只和上一季比的是 0。"""
    head = _head(said.text, item.name)
    if movers.since_last(head, year):
        return 0
    figure = _FIGURE.search(head)
    named = head[:figure.start()] if figure else head
    if item.name == MARGIN:
        return _reports_margin(said, head, named, item, bridge)
    if _alike(item.name, named) < _SAME_NAME or item.name == NET_PROFIT and _NOT_NET.search(named):
        return 0
    # 「Other income (expense), net included $272 million of net gains」
    if _FROM.match(named[-9:] + "$") and _plain(named).startswith(_plain(as_filed(item.name))):
        return 1
    return _matches(head, item.now, item.last) or 3 * _shares(head, named, item, bridge) or (
        1 if not figure and _alike(item.name, _WHOSE.sub("", named)[:len(item.name) + _BEFORE]) >= _SAME_NAME
        and _turned(head, abs(item.now) - abs(item.last)) else 0)


def _shares(head: str, named: str, item: Item, bridge: Bridge) -> bool:
    """「前三季度财务费用率为0.7%，较2025年同期增加0.8个百分点」：报的是它占收入几成，这一期的、差几个百分点的都对得上。
    搜索那边认不出收入的，收入是 0。"""
    if not all(bridge.revenue):
        return False
    now, last = (100 * abs(one) / sold for one, sold in zip((item.now, item.last), bridge.revenue, strict=True))
    apart = now - last if item.now * item.last > 0 else now + last
    rates = [float(rate.replace(",", "")) for rate in _RATE.findall(head)]
    points = [float(point) for point in _APART.findall(head)]
    return f"{as_filed(item.name)}率" in named and any(abs(rate - now) <= 0.06 for rate in rates) and any(
        abs(point - abs(apart)) <= 0.11 for point in points)


def _reports_margin(said: _Said, head: str, named: str, item: Item, bridge: Bridge) -> int:
    """毛利率：写着今年的毛利率的，或者讲整个公司的毛利、成本的。一个数也没写的（「The decrease in gross margin was due
    to ……」），标题是一块业务的、说的是另一段时间的不算。"""
    now, last = (100 * gross / sold for gross, sold in zip((item.now, item.last), bridge.revenue, strict=True))
    quarter, part = movers.quarterly(said.text, said.heading), _ONE_PART.search(said.heading)
    long = movers.too_long("季", said.text, said.heading)
    bare = named == head and not part and not (long if bridge.months == 3 else quarter)
    if _MARGIN.search(named) and not _ONE_PART.search(named):
        rates = _RATE.findall(head)
        near = [any(abs(float(rate.replace(",", "")) - margin) <= (0.11 if "." in rate else 0.5) for rate in rates)
                for margin in (now, last)]
        # 只写「54%」的，两年的都要对上。
        fine = any("." in rate and abs(float(rate.replace(",", "")) - now) <= 0.11 for rate in rates)
        return 3 if all(near) else 2 if fine else 1 if bare and _turned(head, now - last) else 0
    named = _WHOSE.sub("", named)
    if _GROSS.match(named):
        return 1 if (item.now > item.last) == (now > last) and _matches(head, item.now, item.last) == 3 else 0
    if _SALES_COST.match(named):
        cost, cost_last = (sold - gross for gross, sold in zip((item.now, item.last), bridge.revenue, strict=True))
        return 1 if _matches(head, cost, cost_last) == 3 or bare and _turned(head, cost - cost_last) else 0
    return 0


def _of_a_part(
    every: Sequence[_Said], item: Item, bridge: Bridge, year: int, splits: Iterable[Split],
) -> int | None:
    """小米不讲整个公司的毛利率为什么低了，一块业务一块业务地讲：是第几句，要把毛利率拉得最多的那一块。"""
    up = item.now * bridge.revenue[1] > item.last * bridge.revenue[0]
    most, found = 0.0, None
    for one in (one for one in splits if one.months == bridge.months):
        keys = {part.name: _keys(part.name) for part in one.parts if part.value > 0}
        for at, said in enumerate(every):
            head = _head(said.text)
            margin, rates = _MARGIN.search(head), [float(rate.replace(",", "")) for rate in _RATE.findall(head)]
            if margin is None or len(rates) != 2 or not movers.reason(said.text) or movers.since_last(head, year) or (
                    not _turned(head, 1 if up else -1)):
                continue
            name = _plain(_WHOSE.sub("", head[:margin.start()]))
            for part in one.parts:
                pulled = part.value * abs(rates[0] - rates[1])
                if pulled > most and any(name.startswith(key) for key in keys.get(part.name, ())):
                    most, found = pulled, at
    return found


def _matches(head: str, now: float, last: float) -> int:
    """话里的数和利润表上的对得上几个。"""
    rates = [float(rate.replace(",", "")) for rate in _RATE.findall(head)]
    grew = abs(now / last - 1) * 100 if last else 0.0
    if _written(head, now) and _written(head, last) or grew >= 1 and any(abs(rate - grew) <= 0.6 for rate in rates) or (
            abs(now - last) >= 0.02 * abs(last) and _written(head, now - last)):
        return 3
    return 2 if _written(head, now) else 0


def _turned(head: str, more: float) -> bool:
    turn = (_UP.search(head) is not None) - (_DOWN.search(head) is not None)
    return turn != 0 and turn * more > 0


def _alike(name: str, said: str) -> float:
    """利润表上的行名，话里写着几成。各家自己两处的写法也不一样：「销售及营销开支」「销售及推广开支」。"""
    if name == NET_PROFIT:
        return 1.0 if _NET.search(said) else 0.0
    ways = [{way.casefold() for way in _IN_OR_OUT.findall(as_filed(text))} for text in (name, said)]
    if len(ways[0]) == len(ways[1]) == 1 and ways[0] != ways[1]:
        return 0.0
    if any(full.search(name) and short.search(said) for full, short in _ALSO):
        return 1.0
    want = _pieces(name)
    if want <= {"operating"}:  # 「Total operating expenses」，哪一句里都有 operating
        whole = _plain(as_filed(name)).removeprefix("total")
        return 1.0 if whole and whole in _plain(said) else 0.0
    return len(want & _pieces(said)) / len(want)


def _pieces(text: str) -> set[str]:
    plain = _NAME_NOISE.sub("", as_filed(text))
    words = {word.casefold().rstrip("s") for word in re.findall(r"[A-Za-z&]{3,}", plain)}
    return words - _SMALL_WORDS or {
        run[at:at + 2] for run in re.findall("[\u4e00-\u9fff]+", plain) for at in range(len(run) - 1)}


def _next(every: Sequence[_Said], at: int, later: _Said) -> str:
    """「2026年第三季与2025年第三季的比较」这种一段讲一块的：先报数，紧接着就讲怎么来的，不一定写「由于」。"""
    follows = at + 1 < len(every) and later is every[at + 1]
    return later.text if follows and _COMPARED.search(later.heading) and not _NOT_SALES.search(later.text) else ""


def _on_year(chunks: Sequence[Mapping]) -> Iterator[_Said]:
    """一句一句的；环比、同比各讲一遍原因的，只留同比的。"""
    for said in _sentences(chunks):
        both = _BOTH.match(said.text)
        yield said._replace(text=both[1] + both[2]) if both and movers.reason(both[2]) else said


def _sentences(chunks: Sequence[Mapping], plain: Callable[[str], str] = as_filed) -> Iterator[_Said]:
    for at, chunk in enumerate(chunks):
        if _ELSEWHERE.search(chunk["heading"] or ""):
            continue
        lines = readable.tidy(plain(chunk["body"]))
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


def _head(said: str, name: str = "") -> str:
    """报数的那半句，讲原因以前的。name：说的是利润表上哪一项。"""
    start = _named_first(said, name)
    return _CONVERTED.sub("", said[:start] + movers.before_why(said[start:]))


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
            else 0 <= said.find(key) <= _BEFORE and not _narrower(said.partition(key)[2], keys))]
    return max(hits, key=lambda hit: hit[0], default=(0, None))[1]


def _narrower(after: str, keys: Mapping[str, tuple[str, ...]]) -> bool:
    """名字和 revenue 之间还夹着别的词，说的是这一块里的一样：「Parks & Experiences merchandise, food and beverage
    revenue」是乐园里卖的商品和餐饮。夹着的是另一块的名字不算（「Hyperscale and AI Clouds revenue both grew」）。"""
    sales = re.search("revenue|sales", after)
    between = after[:sales.start()] if sales else ""
    if not between.isascii():
        return False
    for key in sorted((key for names in keys.values() for key in names), key=len, reverse=True):
        between = between.replace(key, "")
    return _BETWEEN.fullmatch(between) is None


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
    if not itself and _NOT_SALES.search(head) or _by_last_quarter(head):
        return ""
    if not itself and not _STILL.match(said):
        return said if _SALES.search(said) else ""
    return _from_lead(said, because)


def _by_last_quarter(head: str) -> bool:
    """讲原因以前的半句，最后说的是和上一季比。"""
    compared = [clause for clause in re.split("[，,；;]", head) if _ON_LAST.search(clause) or _ON_YEAR.search(clause)]
    return bool(compared and _ON_LAST.search(compared[-1]) and not _ON_YEAR.search(compared[-1]))


def _from_lead(said: str, because: re.Match) -> str:
    """从「主要是由于」起；「受……所驱动」的从这半句开头起。"""
    leads = _LEADS.search(said)
    if leads and leads.start() <= because.end():
        return said[leads.start():].strip()
    clause = max((at.end() for at in _CLAUSE.finditer(said, 0, because.start())), default=0)
    return said[clause:].strip()
