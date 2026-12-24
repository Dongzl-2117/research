"""整个公司的收入、利润为什么变，公司没有一句话说清的：哪几项变得最多，公司各怎么解释。

12-24 拿 62 家各问一遍「净利润为什么变」，一半的公司只报了变多少。原因写在前面各项下面：腾讯这一季盈利只多 0.8%，要看
「一般及行政开支同比增长 29% 至人民币 441 亿元，主要由于研发开支增加，以升级 Hy 系列模型」。收入也是，小米、理想、苹果把
原因写在各块业务下面。这里从公司自己写了原因的几项里，挑让它变得最多的几项；一个字不改，只挑哪几句。

纯文字，不连库、不调模型。
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from typing import NamedTuple

from researchlib import readable
from researchlib.filings import NAME_ROW, Row, row, topic
from researchlib.filings.topic import Told

MOST = 3  # 最多几项
_LISTED = 3  # 原因一条一条列的，最多几条
_UNITS = {
    "千万": 1e7, "百万": 1e6, "亿": 1e8, "万": 1e4, "千": 1e3, "": 1.0, "billion": 1e9, "bn": 1e9, "million": 1e6}
_MONEY = re.compile(
    r"(?<![\d.,/])(?:(?P<sum>\d[\d,]*+(?:\.\d+)?+)\s?(?P<unit>千万|百万|亿|万(?=元)|千(?=元)|billion|million|bn\b)"
    r"(?!\s?(?:股|辆|台|部|人|名|家|户|套|个|users|subscri|units|shares))"
    r"|(?P<long>\d{1,3}(?:,\d{3}){2,})(?=元)"
    r"|(?<=[$€¥])\s?(?P<bare>\d[\d,]*+(?:\.\d+)?+)(?!\s?(?:billion|million|bn\b|per\b)|\d))", re.I)
# 折成美元的：「人民币 62 亿元（9 亿 2800 万美元）」「RMB31.9 billion (US$4.8 billion)」。
_CONVERTED = re.compile(r"[（(][^（）()]{0,24}(?:US\$|美元)[^（）()]{0,16}[）)]")
_GLOSS = re.compile("〔[^〕]*+〕")
_RATE = re.compile(r"(?<![\d.,])(\d[\d,]*+(?:\.\d+)?+)\s?[%％]")
_UP = r"(?:增[加长至多]|上[升涨]|提[升高]|扩大|\bincreas\w*|\bup\b|\bgrew\b|\bgrown?th\b|\brose\b|\bhigher\b)"
_DOWN = r"(?:减[少至]|下[降跌滑]|降[低至]|收窄|\bdecreas\w*|\bdown\b|\bdeclin\w*|\bfell\b|\blower\b)"
_TURN = re.compile(rf"(?P<up>{_UP})|(?P<down>{_DOWN})", re.I)
_CHANGED = re.compile(rf"{_UP}|{_DOWN}|变[动化]|波动|转[为正盈亏]|\bchang", re.I)
# 「increased $726 million, or 2%」「增加人民币 30 亿元」：写的就是变了多少。
_BY = re.compile(
    rf"(?:{_UP}|{_DOWN})(?<!至)了?(?:\s(?:by|of))?(?:\s(?:approximately|about))?(?:\s?[\d.]+\s?[%％],? or)?"
    r"\s?(?:约|近|超过)?\s?(?:人民币|港币|港元|RMB|US)?\s?[$€¥]?\s?$", re.I)
# 「由 A 增至 B」先写旧的。
_FROM = re.compile(
    r"(?:由(?!于)|从)[^，,。；;]*$"
    r"|\bfrom (?:(?:a|net|income|loss|of|approximately|about) )*(?:RMB|US)?\s?[$€¥]?\s?$", re.I)
# 和去年同期比的、和上一季比的。「上一季度和去年同期分别为 P 和 A」两样都写着，取后一个。
_BOTH = re.compile("上一?季度?和(?:去年|上年)同期")
_ON_LAST = re.compile(r"环比|按季|sequential|(?:prior|previous|preceding) quarter", re.I)
_ON_YEAR = re.compile(
    r"同比|按年|去年|上年|prior[- ]year|year[- ]over[- ]year|year (?:ago|earlier)|same (?:period|quarter)", re.I)
_PERIOD = re.compile(r"(20\d\d)年(?:(同期)|(?:第?([一二三四])季|(\d{1,2})月))")
_YEAR = re.compile(r"(?<!\d)20\d\d(?!\d)")
# 「由于上述原因，我们录得溢利」没说原因，「广告营业额（净营业额总额的主要驱动因素）」也没有。
_NO_REASON = re.compile("[由基]于(?:上述|以上|前述)[^，,。]{0,6}|综上所述|驱动因素|as a result of the foregoing", re.I)
# 利润表上的一项：收入、成本、费用、收益、税。现金流、存货、应付款不是；经调整的和原来那个数重一遍。
_ITEM = re.compile(
    r"收入|收益|营业额|销售额|成本|毛利|费用|开支|亏损|损失|盈利|溢利|利润|减值|税|公允价值|补助"
    r"|\b(?:revenues?|sales|costs?|expenses?|income|loss(?:es)?|earnings|profit|margin|gains?|tax(?:es)?"
    r"|administrative|marketing|development|amortization|impairment|interest|OI&E)\b", re.I)
_NOT_ITEM = re.compile(
    r"现金|应[收付交]|预[收付]|待摊|存货|借款|存款|资本[性开]|股息|派息|订单|交易[总额]|经调整|非[^，。；]{0,14}准则|市场规模"
    r"|零售总额|出货|交付|每股|综合(?:收益|亏损)|递延(?!所得税费用)|(?<!法)资产(?!减值|处置|报废)|负债(?!的?公允)"
    r"|分部[间之]"
    r"|\b(?:cash|receivables?|payables?|inventor|capital expenditure|dividend|repurchase|adjusted|non-gaap|backlog"
    r"|orders|per share|unpaid|intersegment)", re.I)
# 卖了多少的：问收入的只看这些；问利润的不看，一块业务多卖了，多赚没多赚看不出来。
_SALES = re.compile(r"收入|营业额|销售额|收益|\b(?:revenues?|sales)\b", re.I)
_NOT_SALES = re.compile(
    r"成本|费用|开支|毛|利润|溢利|盈利|亏损|税|公允价值|补助|处置|(?<!净)利息收入|(?:其他|投资|外|财务)(?:净)?收[入益]"
    r"|\b(?:costs?|expenses?|income|profit|margin|loss(?:es)?|marketing|gains?)\b", re.I)
_ALL_SALES = re.compile("营业总?收入(?:变动)?")  # 整个公司的，问利润的也看
# 赚进来的、花出去的。一笔钱算赚的还是花的，看它前面最近写着哪一样：「由……的亏损 9,620 万元变为……的收益 10 亿元」。
_OUT = r"成本|费用|开支|支出|税|亏损|损失|减值|\bcosts?(?: of (?:goods|products?|sales|revenues?|services)\b)?" \
    r"|\b(?:expenses?|tax(?:es)?|loss(?:es)?|impairment|amortization|marketing|development|administrative)\b"
_IN = r"(?:收益|溢利|利润)[╱/]?[（(](?:亏损|损失|支出)[）)]|收[入益]|营业额|销售额|溢利|利润|盈利|毛利|利得|抵免" \
    r"|\b(?:income|gains?) \((?:expense|loss(?:es)?)\)|\b(?:revenues?|sales|income|gains?|profit|benefit|earnings)\b"
_WAY = re.compile(rf"(?P<out>{_OUT})|(?P<in>{_IN})", re.I)
_LOST = re.compile("损失|亏损|减值")  # A 股的利润表，这几行亏了的写负数
# 卖得多，成本也多，说明不了多赚少赚：看毛利；没报毛利的，看成本占收入几成。
_MARGIN = re.compile(r"毛利率?|\bmargin\b", re.I)
_COST = re.compile(
    r"(?:营业|销售|收入)成本|\bcosts? of (?:\w+ ){0,2}(?:goods|products?|sales|revenues?|services)\b", re.I)
_OF_SALES = re.compile(
    r"占(?:总|净|营业)?(?:收入|营业额|销售额)|percent(?:age)? of (?:total |net )*(?:revenues?|sales)", re.I)
_BY_QUARTER = re.compile(
    r"(?<![首前])[一二三四本止的]季|三个月|\b(?:three (?:and (?:six|nine) )?months|quarter|Q[1-4])\b", re.I)
_BY_LONGER = re.compile(
    r"[六九]个月|[首前]三季|[上下]半年|半年度|中期|全年|年度"
    r"|\b(?:six|nine|twelve) months\b|\bfiscal (?:year )?20|\bYTD\b", re.I)
# 「$575 million in the third quarter and $1.4 billion in the first nine months of 2026」：两笔是一季的、九个月的。
_TWO_SPANS = re.compile(
    r"[^.;$]{0,30}\bquarter\b[^.;$]{0,20}\$[\d.,]+ (?:b|m)illion[^.;$]{0,30}\b(?:six|nine) months\b", re.I)
_EACH_SPAN = re.compile(r"\bthree and (?:six|nine) months\b", re.I)  # 「for the three and nine months …, respectively」
_GREW_IN = re.compile(
    r"(?:\w+ )?(?:driven by|due to|attributable to) (?:growth|(?:an )?increases?|strength) in (.{3,60})")
_PLAIN_LABEL = re.compile(
    r"(?:total |net |other )*(?:revenues?|sales|others?|income|total)|其[他它]|[合总]计|(?:总|营业)?收入", re.I)
_OVERALL = re.compile(
    r"consolidated|overview|summary|results of operations|firmwide|company"
    r"|合并|综合|整体|总体|概[况要]|集团|公司", re.I)
_THING_ENDS = re.compile(r"\s(?:was|were|of|increased|decreased|in|for)\s|[由为较达增减]|同比|按年")
_WHEN = re.compile(
    r"20\d\d|\d+月\d+日|截至|止|[一二三四六九]个月|第[一二三四]季度?|[上下]半年|年度?|同期|本集团|我们|报告期内|[^\w]")
_SUM = re.compile(r"[$€¥]?[-(（]?[$€¥]?\d[\d,]*+(?:\.\d+)?+[)）]?")  # 表里的一格是一笔钱
_GROWN = re.compile("增减|变动|增[长幅]")
_SHARE = re.compile("[%％]|百分|占|率")
_DATED = re.compile(r"(20\d\d)(?:年(\d{1,2})月(?:\d{1,2}日)?)?")
_BEFORE = re.compile("上期|上年|同期|去年|期初|年初(?!至)")
_ELSEWHERE = re.compile(
    r"现金|流动[资性]|财务资源|应[收付]|存货|资本[性开]|股息|市场回顾|市场环境|展望|风险|附注|liquidity|cash flow"
    r"|capital resources|outlook|risk|(?:^|› )notes?\b|non-gaap|critical accounting", re.I)


class Mover(NamedTuple):
    """一项：叫什么，让利润（问收入的，让收入）多了多少钱，少了的是负数，先摆哪几句，各在第几段。held：自己没写金额、从上面的
    表里取的，是表里的哪一行。"""

    name: str
    by: float
    said: tuple[tuple[int, str], ...]
    held: str = ""


class _Held(NamedTuple):
    """上面的表里的一行：在第几段，这一行，最近一期是多少钱，多了多少。"""

    at: int
    line: str
    latest: float
    by: float


def beside(
    chunks: Sequence[Mapping], total: Told, why: str, *, sales: bool, itself: Callable[[str], bool],
) -> tuple[tuple[int, str], ...]:
    """公司报了 total 这个数以后接着摆什么，第几段的哪一句：让它变得最多的几项，公司各怎么说的，照先后排。

    why 是 total 那里讲原因的一句，只说了是哪几项带动的，没有是空的。itself 看一句话报的是不是还是这个数：别处讲了它
    为什么变的（安踏写在「股东应占溢利率上升 3.6 个百分点，主要归因于」），就摆那一句。sales：问的是收入。"""
    span = _span(total.near, chunks[total.at]["heading"] or "", chunks[total.at].get("title") or "")
    whole = _whole(chunks[total.at], total.near)
    every = [one for one in _whole_company(chunks, told(chunks)) if _same(span, _span(
        *(said for _at, said in one.said if not row(said)), chunks[one.said[-1][0]]["heading"] or ""))]
    own = [one for one in every if itself(one.held) or any(itself(said) for _at, said in one.said)]
    first = ((total.at, why),) if why else own[0].said[-1:] if own else ()
    if first and not by_items(first[0][1], chunks if sales else ()):
        return first
    moved = [one for one in every if one not in own
             and (_is_sales(one.name) == sales or not sales and _ALL_SALES.fullmatch(one.name))]
    most = max((abs(one.by) for one in moved if sales or not _ALL_SALES.fullmatch(one.name)), default=0.0)
    if abs(whole) * 2 >= most:
        moved = [one for one in moved if one.by * whole >= 0]
    kept: dict[str, Mover] = {}
    for one in sorted(moved, key=lambda one: -abs(one.by)):
        kept.setdefault(_subject(one.name), one)
    most_moved = sorted(list(kept.values())[:MOST], key=every.index)
    return tuple(dict.fromkeys((*(first if most_moved or not why else ()), *(
        said for one in most_moved for said in one.said))))


def _whole(chunk: Mapping, near: str) -> float:
    """整个公司的这个数，写着它的这一句、这一行说多了多少。看不出来的是 0。"""
    if not (cells := row(near)) or not cells.values:
        found = _moved(_plain(near), 0)
        return found[1] if found else 0.0
    unit = 1e6
    for line in readable.tidy(chunk["body"]):
        if NAME_ROW.fullmatch(line):
            unit = _table_unit(line, unit)
        if near in line:
            break
    return _by_row(cells, unit)[1]


class _Rows:
    """财报的表里各行。用得着了才认：多数公司的话里写着金额。"""

    def __init__(self, chunks: Sequence[Mapping]):
        self._chunks = chunks
        self._read = 0
        self._held: dict[str, _Held] = {}

    def heading(self, held: _Held) -> str:
        return self._chunks[held.at]["heading"] or ""

    def above(self, at: int) -> dict[str, _Held]:
        """到第 at 段为止，各行最近一次写着多少。"""
        for number in range(self._read, at + 1):
            if _ELSEWHERE.search(self._chunks[number]["heading"] or ""):
                continue
            unit = 1e6
            for line in readable.tidy(self._chunks[number]["body"]):
                if NAME_ROW.fullmatch(line):
                    unit = _table_unit(line, unit)
                elif (cells := row(line)) and cells.values and (found := _by_row(cells, unit))[1]:
                    label = _plain(cells.label).casefold()
                    # 同一个名字又有一张各占几成的表，写着「23；21」，没有百分号，不算。
                    if label not in self._held or abs(found[0]) * 50 >= abs(self._held[label].latest):
                        self._held[label] = _Held(number, line, *found)
        self._read = max(self._read, at + 1)
        return self._held


def told(chunks: Sequence[Mapping]) -> Iterator[Mover]:
    """公司写了变了多少、又写了为什么的各项，按先后。"""
    rows = _Rows(chunks)
    year = max((int(year) for chunk in chunks[:1] for year in _YEAR.findall(chunk.get("title") or "")), default=0)
    for at, chunk in enumerate(chunks):
        if _ELSEWHERE.search(chunk["heading"] or "") or not topic.CAUSE.search(chunk["body"]):
            continue
        lines = readable.tidy(chunk["body"])
        by_line: dict[int, list[str]] = {}
        for one in readable.units(lines):
            by_line.setdefault(one.line, []).append(one.of(lines))
        unit = 1e6
        for number, line in enumerate(lines):
            if NAME_ROW.fullmatch(line):
                unit = _table_unit(line, unit)
            elif (cells := row(line)) is None:
                if topic.CAUSE.search(line):
                    for one in _in_words(at, by_line.get(number, ()), rows, year):
                        yield one._replace(said=(*one.said, *_listed(at, one.said[-1][1], lines[number + 1:])))
            elif cells.reasoned and is_item(cells.label) and not _COST.search(cells.label):
                if by := _by_row(cells, unit)[1]:
                    yield Mover(cells.label, by * _way(cells.label, cells.values), ((at, line),))


def _whole_company(chunks: Sequence[Mapping], every: Iterable[Mover]) -> list[Mover]:
    """去掉说的是一块业务、一个地区，话里却没写是哪一块的：耐克每个地区各讲一遍「Footwear revenues decreased 26%」，
    摩根大通每块业务各讲一遍「Noninterest expense was」，单拿出来会当成整个公司的。"""
    every = list(every)
    parts = _parts(chunk["heading"] or "" for chunk in chunks)
    of = [parts.get(chunks[one.said[-1][0]]["heading"] or "", "") for one in every]
    told_of: dict[str, set[str]] = {}
    for one, part in zip(every, of, strict=True):
        told_of.setdefault(_thing(one), set()).add(part)
    return [one for one, part in zip(every, of, strict=True)
            if not part or len(told_of[_thing(one)]) == 1 or _named(part, " ".join(said for _at, said in one.said))]


def _parts(headings: Iterable[str]) -> dict[str, str]:
    """一块业务、一个地区各讲一遍的那几节，各是讲哪一块的：「GREATER CHINA › FIRST QUARTER OF FISCAL 2027 …」。"""
    under: dict[tuple[str, str], dict[str, str]] = {}
    for heading in headings:
        above, _sep, last = heading.rpartition("›")
        before, _sep, part = above.rpartition("›")
        if _YEAR.search(part):  # 微软反过来写：「Three Months Ended September 30, 2026 … › Agents and Infra」
            before, part, last = above, last, ""
        if part.strip() and not _YEAR.search(part) and not _OVERALL.search(part) and not _ITEM.search(part):
            under.setdefault((before, last), {})[heading] = _GLOSS.sub("", part).strip()
    return {heading: part for one in under.values() if len(set(one.values())) > 1 for heading, part in one.items()}


def _named(part: str, said: str) -> bool:
    """话里写着是这一块的，也有写简称的：「EUROPE, MIDDLE EAST & AFRICA」写 EMEA。"""
    short = "".join(re.findall(r"\b[A-Za-z]", part)).upper()
    return part.casefold() in said.casefold() or len(short) > 1 and re.search(rf"\b{short}\b", said) is not None


def _thing(one: Mover) -> str:
    """说的是什么：「• Footwear revenues decreased 26%」是「footwearrevenues」。"""
    name = row(one.held).label if one.held else one.name
    return re.sub(r"\W|^the", "", _THING_ENDS.split(name.casefold())[0])


def _listed(at: int, why: str, below: Sequence[str]) -> list[tuple[int, str]]:
    """「The increase in research and development expenses was primarily due to:」，原因一条一条列在下面。"""
    if not why.rstrip().endswith((":", "：")):
        return []
    return [(at, line) for line in below[:_LISTED] if re.match(r"\s*[+\-–−•·‧(（①②③]", line)]


def reason(said: str) -> bool:
    """说了为什么。"""
    return topic.CAUSE.search(_NO_REASON.sub("", said)) is not None


def before_why(said: str) -> str:
    """讲原因以前的那半句。"""
    because = topic.CAUSE.search(_NO_REASON.sub(lambda one: "　" * len(one[0]), said))
    return said[:because.start()] if because else said


def with_sums(said: str) -> bool:
    """原因里写着多少钱。"""
    return _MONEY.search(said, len(before_why(said))) is not None


def by_items(said: str, chunks: Iterable[Mapping]) -> bool:
    """说的原因只是哪几项带动的：「主要由于直播业务的收入减少」；只说了是哪一块业务，那一块后面另有一节讲的也算：微软写
    「driven by growth in Agents and Infra」。"""
    why = _GLOSS.sub("", said[len(before_why(said)):]).strip(" .。")
    return _ITEM.search(why) is not None or (only := _GREW_IN.fullmatch(why)) is not None and any(
        _GLOSS.sub("", (chunk["heading"] or "").rpartition("›")[2]).strip() == only[1] for chunk in chunks)


def since_last(said: str, year: int = 0) -> bool:
    """只和上一季比：「环比」，或者两期在同一年里（「由 2026 年第二季度的……至 2026 年第三季度的」）。year 是这一份财报的
    那一年：「较 2026 年第二季度有所增加」。"""
    if _ON_LAST.search(said) or _ON_YEAR.search(said):
        return _ON_YEAR.search(said) is None
    periods = set(_PERIOD.findall(said))
    return (len(periods) > 1 or f"较{year}年" in said) and len({one[0] for one in periods}) == 1


def _why_on_year(before: str, year: int) -> bool:
    """这句的原因说的是和去年比的。「同比增长 5%，环比增长 23%，主要得益于季节性因素」说的是最后那个。"""
    compared = [part for part in re.split("[，,；;]", before) if _ON_LAST.search(part) or _ON_YEAR.search(part)]
    return not since_last(before, year) and not any(since_last(part) for part in compared[-1:])


def _in_words(at: int, sentences: Sequence[str], rows: _Rows, year: int) -> Iterator[Mover]:
    """一段话里的各项：报了变多少的一句起头，到下一项为止，里面头一句讲原因的。rows 是上面的表里的各行。"""
    name, by, first, why, held_in = "", 0.0, (), "", ""
    clauses = [(said, clause) for said in sentences for clause in _clauses(said)]
    for said, clause in (*clauses, ("", "")):
        plain = _NO_REASON.sub("", _plain(clause))
        because = topic.CAUSE.search(plain)
        before = plain[:because.start()] if because else plain
        found = _moved(before, year)
        opens, line = ((at, said),), ""
        if not found and (why or not name) and (held := _in_rows(before, rows, at, year)):
            found, line = (before, held[1]), held[0].line
            if not _RATE.search(before):
                opens = ((held[0].at, line), *opens)
        if found or _MONEY.search(before) or not said:  # 换了一项，认不出变了多少的也算
            if why:
                yield Mover(name, by, tuple(dict.fromkeys((*first, (at, why)))), held_in)
            (name, by), first, why, held_in = found or ("", 0.0), opens, "", line
        if not name or why or not because or not _why_on_year(before, year):
            continue
        if _COST.search(name):
            shares = [_float(rate) for one in (first[-1][1], before) if _OF_SALES.search(one) for rate in _shares(one)]
            if not _OF_SALES.search(before) or len(shares) < 2:
                continue
        if found or _CHANGED.search(plain) or len(_RATE.findall(before)) > 1:
            why = said


def _clauses(said: str) -> list[str]:
    """一句话里隔着分号报了几项的，拆开：「收益 297 亿元，增长 16.0%；毛利为 181 亿元，增长 17.1%」。"""
    parts = said.split("；")
    return parts if all(map(_MONEY.search, parts)) else [said]


def _moved(said: str, year: int) -> tuple[str, float] | None:
    """这一句报的是哪一项、让利润多了多少。只和上一季比的、说的不是利润表上一项的，是 None。"""
    sums = list(_MONEY.finditer(said))
    if not sums or since_last(said, year):
        return None
    name = said[:sums[0].start()]
    if not is_item(name):
        return None
    if by := next((one for one in sums if _BY.search(said, 0, one.start())), None):
        turn = list(_TURN.finditer(said, 0, by.start()))[-1]
        return name, _amount(by) * (1 if turn["up"] else -1) * _way(name)
    if _TWO_SPANS.match(said, sums[0].end()) or _EACH_SPAN.search(name) and "respectively" in said:
        sums = sums[::2]
    amounts = [_amount(one) * _way(said[:one.start()]) * _sign(said, one) for one in sums]
    if len(amounts) > 1:
        years = list(dict.fromkeys(_YEAR.findall(said)))[:2]
        older_first = _FROM.search(name) is not None or len(years) > 1 and years == sorted(years)
        new, old = (amounts[1], amounts[0]) if older_first else (
            amounts[0], amounts[-1] if _BOTH.search(said) and len(amounts) > 2 else amounts[1])
        return name, new - old
    # 「较去年减少 20.1%，较上季增加 3.7%」取和去年比的；「占收入比率下降 0.3 个百分点，总额增加 10.8%」取挨着的那个词。
    on_year = _ON_YEAR.search(said)
    rate = _RATE.search(said, on_year.start() if on_year else 0) or _RATE.search(said)
    turns = list(_TURN.finditer(said))
    if not rate or not turns:
        return None
    turn = ([one for one in turns if one.end() <= rate.start()] or turns[::-1])[-1]
    share = _float(rate[1]) / 100 * (1 if turn["up"] else -1)
    if share == -1 or share < -1 and amounts[0] > 0:  # 「利润总额 -23.53 亿元，同比减少 163.18%」是由盈转亏
        return None
    return name, amounts[0] - amounts[0] / (1 + share)


def _in_rows(said: str, rows: _Rows, at: int, year: int) -> tuple[_Held, float] | None:
    """没写多少钱的，看上面的表：「iPhone net sales increased during 2026 compared to 2025」，表里有 iPhone 一行。
    说的是毛利率的，按它的收入算差了多少。"""
    if not _CHANGED.search(said) or _MONEY.search(said) or not is_item(said) or since_last(said, year):
        return None
    folded, held_in = said.casefold(), rows.above(at)
    found = [(folded.find(label), -len(label), label) for label in held_in
             if len(label) > 1 and label in folded
             and (not _PLAIN_LABEL.fullmatch(label) or folded.startswith(f"{label}变动"))]
    if not found:
        return None
    held = held_in[min(found)[2]]
    if _MARGIN.search(said):
        rates = [_float(rate) for rate in _RATE.findall(said)]
        if len(rates) > 1:
            return held, abs(held.latest) * (rates[1] - rates[0]) / 100
        if not _MARGIN.search(rows.heading(held)):
            return None
    turn = _TURN.search(said)
    return held, (held.by if turn is None else abs(held.by) * (1 if turn["up"] else -1)) * _way(said)


def _way(before: str, values: Sequence[str] = ()) -> int:
    """这一笔是赚的还是花的：1、-1。before 是它前面的字，values 是表格里这一行的各格。"""
    if values and _LOST.search(before) and any(value.startswith(("-", "(", "（")) for value in values):
        return 1
    last = max(_WAY.finditer(before), key=lambda one: one.end(), default=None)
    return -1 if last and last["out"] else 1


def is_item(name: str) -> bool:
    """说的是利润表上的一项。"""
    return _ITEM.search(name) is not None and not _NOT_ITEM.search(name)


def _is_sales(name: str) -> bool:
    return _SALES.search(name) is not None and not _NOT_SALES.search(name)


def _span(*texts: str) -> str:
    """说的是一季的还是更长的，看先写着哪一样：「半年度利润总额……主要系二季度主力车型处于过渡期」是半年的。自己没写的看
    标题，再看是哪一份财报。"""
    for text in texts:
        found = [(at.start(), span) for span, pattern in (("季", _BY_QUARTER), ("年", _BY_LONGER))
                 if (at := pattern.search(text))]
        if found:
            return min(found)[1]
    return ""


def _same(span: str, other: str) -> bool:
    return not span or not other or span == other


def _subject(name: str) -> str:
    """是哪一项：去掉哪一期、谁的，「2026 年第三季度，直播业务收入为」和「我们的直播业务收入由」是一样的。"""
    kept = _WHEN.sub("", name).replace("的", "")
    return re.split("由|为|达|较|同比|增|减|下降|上升", kept)[0].casefold()[:24]


def _plain(said: str) -> str:
    """去掉配的中文、折成美元的数。"""
    return _CONVERTED.sub("", _GLOSS.sub("", said))


def _amount(found: re.Match) -> float:
    if found["bare"]:  # 「Net sales increased 13% to $74,355」：不写单位的，按百万写
        return _float(found["bare"]) * 1e6
    return _float(found["long"]) if found["long"] else _float(found["sum"]) * _UNITS[found["unit"].casefold()]


def _sign(said: str, found: re.Match) -> int:
    """「利润总额 -23.53 亿元」。"""
    return -1 if re.search(r"(?<![\d.])[-–−][$€¥]?$", said[max(0, found.start() - 3):found.start()]) else 1


def _float(number: str) -> float:
    return float(number.replace(",", ""))


def _shares(said: str) -> list[str]:
    """「占收入百分比由 74.0% 同比减少 6.6 个百分点至 67.4%」里的几个。"""
    return _RATE.findall(said[_OF_SALES.search(said).start():])


def _table_unit(name: str, before: float) -> float:
    found = re.search(r"(千万|百万|亿|万|千)?\s?(?:人民币|美|港|欧|日|新?台币)?元", name)
    return _UNITS[found[1] or ""] if found else before


def _by_row(cells: Row, unit: float) -> tuple[float, float]:
    """表里这一行：最近一期是多少钱，比上一年同样长的一期多了多少。看不出来的是 0。"""
    names = [name.partition("_")[2] if name.startswith("单位") else name for name in cells.names]
    unit = _table_unit(" ".join(names), unit)
    sums = {name: (-1 if re.match(r"[$€¥]?[-(（]", value) else 1) * _float(value.strip("-()（）$€¥")) * unit
            for name, value in zip(names, cells.values, strict=True)
            if _SUM.fullmatch(value) and not _GROWN.search(name) and not _SHARE.search(name)}
    if not sums:
        return 0.0, 0.0
    # 按周算的财年，两年的日子差几天、差一个月：「2026年1月31日」「2025年2月1日」。
    dated = [(int(at[1]), int(at[2] or 0), _DATED.sub("", name, count=1), value)
             for name, value in sums.items() if (at := _DATED.search(name))]
    pairs = [(year, value, value - old) for year, month, rest, value in dated for before, then, other, old in dated
             if before == year - 1 and other == rest and abs(month - then) <= 1]
    if pairs:
        latest = max(year for year, _value, _by in pairs)
        return next((value, by) for year, value, by in pairs if year == latest)
    # A 股的季报一季一格、年初到现在一格，说为什么变的都是年初到现在的。
    name, value = next((one for one in sums.items() if "年初至" in one[0]), next(iter(sums.items())))
    for other, rate in zip(names, cells.values, strict=True):  # 「本报告期」「本报告期比上年同期增减（%）」
        if other != name and other.startswith(name) and _GROWN.search(other):
            found = re.fullmatch(r"(-?[\d,]+(?:\.\d+)?)\s?[%％]?", rate)
            share = _float(found[1]) / 100 if found else -1.0
            return value, value - value / (1 + share) if share > -1 else 0.0
    before = next((old for other, old in sums.items() if other != name and _BEFORE.search(other)), None)
    return value, value - before if before is not None and not _BEFORE.search(name) else 0.0
