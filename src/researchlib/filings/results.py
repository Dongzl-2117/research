"""只问整个公司的收入、利润为什么变的（「腾讯财报 净利润为什么下降」）：公司自己在哪一句报这个数、讲了原因。

「收入」「利润」一份财报里写几十处：其他收入、一块业务的收入、联营公司的利润。12-24 拿 62 家各问一遍收入为什么变，小米、
京东、农夫山泉给的是「其他收入」；问净利润，10 家一段都摆不出，港股写的是「期内盈利」「应占溢利」。光看字认不准，所以
拿数对：写着的数和利润表上的一样，或者是那一行里两个数差多少、差百分之几，才算整个公司的。

一半的公司只报了这个数、没说为什么，原因写在下面各项里：接着摆变得最多的几项（movers）。

纯文字，不连库、不调模型。
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from functools import cache, cached_property
from typing import NamedTuple

from researchlib import readable
from researchlib.filings import causes, metric, movers, row, title_parts, topic
from researchlib.filings.accounts import booked, kinds
from researchlib.filings.bridge import Item
from researchlib.filings.topic import Groups, Told

# 各家怎么写。
_REVENUE = (
    "收入", "营业收入", "营业总收入", "总收入", "净收入", "营运收入", "营收", "营业额", "净营业额", "总营业额",
    "净销售额", "收益", "revenue", "net revenue", "net sales", "net operating revenue",
)
_LOST = ("利润", "溢利", "盈利", "亏损", "（亏损）╱溢利", "（亏损）╱利润")
_NET = (
    "净利润", "归母净利润", "纯利", "净溢利", "净盈利", "净亏损", "净（亏损）╱利润", "净（亏损）╱溢利",
    *(when + what for when in ("期内", "期间", "年内", "年度", "应占") for what in _LOST),
    "net income", "net earnings", "net loss", "net profit", "net (loss) income", "net income (loss)",
)
_PROFIT = (*_NET, *metric.names("经营利润"), "利润总额")
_COST = (
    "营业成本", "销售成本", "收入成本", "cost of revenue", "cost of revenues", "costs of revenues", "cost of sales",
    "cost of goods sold", "cost of products sold",
)
_GROSS = ("毛利", "毛利润", "gross profit")
_TAX = metric.names("所得税")
_ASKED = {
    **dict.fromkeys(("收入", "营收", "营业收入", "总收入", "总营收", "净收入"), _REVENUE),
    **dict.fromkeys(("净利润", "归母净利润", "净盈利", "净溢利"), _NET),
    **dict.fromkeys(("利润", "盈利", "溢利"), _PROFIT),
    **dict.fromkeys(("营业成本", "销售成本", "收入成本"), _COST),
    **dict.fromkeys(("所得税", "所得税费用", "所得税开支"), _TAX),
}
# 和利润表的哪几行对（accounts.kinds）。
_KINDS = {
    frozenset(_REVENUE): frozenset(("收入",)), frozenset(_NET): frozenset(("利润",)),
    frozenset(_PROFIT): frozenset(("利润", "经营利润", "税前利润")),
    frozenset(_COST): frozenset(("成本",)), frozenset(_GROSS): frozenset(("毛利",)),
    frozenset(_TAX): frozenset(("税",)),
}

# 一笔钱、变了百分之几。年份、日期、第几季度不算。
_NUMBER = re.compile(
    r"(?<![\d.,])(?:(?P<rate>\d[\d.]*+)\s?[%％]"
    r"|(?P<sum>\d[\d,.]*+)\s?(?:[百千]?万|亿|千元|元|billion|million|bn\b)|(?<=[$¥€])\s?(?P<paid>\d[\d,.]*+)"
    r"|(?P<long>\d{1,3}(?:,\d{3})++))", re.I)
# 后面写的是多了多少、少了多少：「increased $726 million」「增加人民币 30 亿元」。写到「至」的是一共多少。
_BY = re.compile(
    r"(?:\b(?:in|de)creased?(?: by| of)?|\b(?:up|down)|增[加长]了?|减少了?|下降了?|上升了?)"
    r"(?:\s?\d[\d.]*+\s?[%％],? or)?[^\d至到;；。]{0,12}$", re.I)
# 一句话说到这里为止；后面写着原因、写着其中包括什么的，那里的数是别的东西的：「primarily due to the growth in … of
# $1,057 million」「included an after-tax gain of approximately $3.1 billion」。
_ENDS = re.compile(
    r"[。；;]|\.\s|主要[是因系由受]|由于|得益|归因|所致|其中|包[括含]"
    rf"|\b(?:due to|driven by|because|primarily|{topic.ATTRIBUTED} to|as a result|reflect|includ(?:ed?|es|ing)\b)",
    re.I)
# 这个百分之几不是涨了几成：「净利率为 18%」「占收入百分比由 65.0% 减少至 60.0%」。
_NOT_GROWTH = re.compile(r"(?:率|占|比[重例]|\bmargin\b|percent(?:age)? of)[^，,。；;]*$", re.I)
# 前面写着这个的，说的是别的：「cost of revenues」「as a percentage of total net sales」「占收入」；「net cash generated
# from operating activities was RMB121,929 million, as compared to net income of RMB112,434 million」讲的是现金。
_OF_ELSE = re.compile(
    r"(?:(?:\b(?:costs?|percent(?:age)?|portion|majority|share|sources?|part|components?|timing)|[%％])\s+of"
    r"|\bcompared (?:to|with))\s+(?:our\s|total\s|consolidated\s|net\s|the\s|an?\s)*+$", re.I)
# 后面跟着这个的也是：「净利润率」「收入成本」「net income per share」「net losses on derivatives」。
_ELSE = re.compile(
    r"率|成本|确认|分成|来源|结构|构成|占比|[^，。；]{0,6}百分比"
    r"|(?:e?s)?(?:\s\(loss(?:es)?\))?(?:〔[^〕]*+〕)?\s(?:margin|per\b|on\b|recogni"
    r"|attributable to (?:the )?(?:redeemable )?non-?controlling)", re.I)
_TO_SALES = re.compile(
    r"占(?:总|净|营业)?(?:收入|营业额|销售额)"
    r"|(?:〔[^〕]*+〕)?\sas a percent(?:age)? of (?:our |total |net )*(?:revenues?|sales)", re.I)
# 「经调整净利润」「Non-GAAP net income」不是利润表上的那个数。
_ADJUSTED = re.compile(r"(?:经调整|非[^，。；]{0,14}准则|\bnon-GAAP|\badjusted)[^，。；]{0,20}$", re.I)
# 写着去年同期是多少：「净亏损为人民币 0.328 亿元，而 2025 年第三季度的净亏损为人民币 34.805 亿元」。
_THEN = re.compile(r"同期|\bcompared (?:to|with)\b|(?<!\d)(20\d\d)(?!\d)(?=.*(?<!\d)20\d\d(?!\d)(?<!\1))", re.I)
# 写着毛利率是多少：「毛利率为 60.9%」，A 股分行业的表「酒类：……；毛利率（%） 91.23」。
MARGIN = re.compile(
    r"毛利率(?:[（(]%[）)]\s?-?\d|[^。；\n]{0,40}?\d[\d.]*+\s?[%％个])"
    r"|\bgross (?:margin|profit)[^.;\n]{0,90}?\d[\d.]*+\s?%", re.I)


def names(groups: Groups) -> tuple[str, ...]:
    """只问了整个公司的收入、利润的（「净利润为什么下降」），各家怎么写：腾讯写「期内盈利」，泡泡玛特写「收益」。
    问的是别的，是空的。"""
    return _ASKED.get(groups[0][1][0], ()) if len(groups) == 1 else ()


def net(names: Sequence[str]) -> Sequence[str]:
    """问的是「利润」的，净利润各家怎么写：它和经营利润常常一个涨、一个跌。names 见 names()，问的是别的，是空的。"""
    return _NET if names == _PROFIT else ()


def instead(groups: Groups) -> tuple[Sequence[str], ...]:
    """只问了毛利率，公司没报的，改找哪几样：京东、阿里、美团、谷歌只写营业成本多少、占收入几成、为什么变，网易还写毛利。
    问的是别的，是空的。"""
    return (_COST, _GROSS) if len(groups) == 1 and groups[0][1][0] == "毛利率" else ()


def shares_out(line: str) -> bool:
    """这一行写着成本占收入几成，减一下就是毛利率。"""
    share = _TO_SALES.search(line)
    return share is not None and re.search(r"\d\s?[%％]", line[share.end():]) is not None


def costing(chunks: Sequence[Mapping], every: Sequence[Sequence[str]], *, longer: bool, why: bool) -> Told | None:
    """没报毛利率的，一份财报里讲营业成本、毛利的，从哪一句看起。every 见 instead()。讲了原因的先要。"""
    books = booked(chunks)
    found = [one for names in every if (one := _reported(chunks, Results.of(names, chunks, books), longer, why))]
    return max((one.told() for one in found), key=lambda one: (one.explained, one.score), default=None)


def way(chunks: Sequence[Mapping], told: Told, names: Sequence[str]) -> int:
    """整个公司的这个数往哪边变了：多了是 1，少了、亏得多了是 -1，看不出来是 0。told 是报它的那一句。"""
    return _way(chunks, told, Results.of(names, chunks, booked(chunks)))


def _way(chunks: Sequence[Mapping], told: Told, results: Results) -> int:
    if results.kinds & {"收入", "利润"}:
        return movers.way_of_whole(chunks, told, results.own)
    return movers.way(chunks, told, [results.forms])


def margin_way(told: Told) -> int:
    """没报毛利率的，往哪边变看成本占收入几成：占得多了，毛利率就低了。told 见 costing()。"""
    said = " ".join((told.near, *(line for _at, line in told.more)))
    share = _TO_SALES.search(said)
    return -movers.way_in_words(said[share.start():], [[share[0]]]) if share else 0


def telling(chunks: Sequence[Mapping], names: Sequence[str], *, longer: bool, why: bool) -> Told | None:
    """一份财报里讲整个公司的收入、利润，从哪一句看起。chunks 是它的各段，按先后；names 见 names()。没有是 None。

    longer：要的是一整年、半年的。why：问的是为什么，讲了原因的先摆。没有一句话说清的，或者只说了是哪几项带动的
    （「主要由于直播业务的收入减少」），这个数后面接着摆变得最多的几项（movers）。"""
    found = reported(chunks, names, longer=longer, why=why)
    return found and found.told()


def reported(chunks: Sequence[Mapping], names: Sequence[str], *, longer: bool, why: bool) -> Reported | None:
    """同 telling()，先只找报这个数的那一句，后面接着摆哪几项用到了再找。"""
    return _reported(chunks, Results.of(names, chunks, booked(chunks)), longer, why)


def _reported(chunks: Sequence[Mapping], results: Results, longer: bool, why: bool) -> Reported | None:
    # 问收入，一样好的先摆原因里写着各多少钱的：开市客「increased $8,377, … comparable sales of $7,218」。
    stated = sorted(_stated(chunks, results, longer), key=lambda one: (
        -one.told.score, "收入" in results.kinds and not movers.with_sums(one.why)))
    if not stated:
        return None
    if not why:  # 「销售成本占收入百分比减少主要由于……」讲了原因，没写是多少，不先摆它
        first = next((one for one in stated if results.written(one.told.near)), stated[0])
        return Reported(chunks, results, first.told, None)
    best = stated[0].told.score
    first = next((one for one in stated if one.why and one.told.score >= best - 0.4), stated[0])
    return Reported(chunks, results, first.told._replace(score=best), first.why)


class Reported(NamedTuple):
    """一份财报里报整个公司这个数的那一句（total）。why 是讲了原因的那一句，没讲的是空的；没问为什么的是 None。"""

    chunks: Sequence[Mapping]
    results: Results
    total: Told
    why: str | None

    def way(self) -> int:
        """同 way()。"""
        return _way(self.chunks, self.total, self.results)

    def told(self) -> Told:
        """total 和后面接着摆的几句。没说清原因的要把整份财报翻一遍，找是哪几项带动的。"""
        total, sales = self.total, "收入" in self.results.kinds
        if self.why is None:
            return total
        if not self.results.kinds & {"收入", "利润"}:  # 成本、毛利、所得税下面不再分哪几项带动的
            together = _together(self.results, self.chunks[total.at], total.near)
            return total._replace(more=tuple((total.at, said) for said in together))
        if total.more or self.why and not movers.by_items(self.why, self.chunks if sales else ()):
            return total
        spoken = cache(lambda: causes.Spoken.of(self.chunks))  # 整份拆成一句一句的，用到了才拆，几项共用

        def said_of(item: Item, sold: float, span: str) -> list[tuple[int, str]]:
            return causes.sentences(spoken(), item, sold, movers.year_of(self.chunks), span)

        more = movers.beside(
            self.chunks, total, self.why, sales=sales, itself=self.results.itself, own=self.results.own,
            said_of=said_of)
        return total._replace(explained=bool(self.why or more), more=more)


def _together(results: Results, chunk: Mapping, near: str) -> list[str]:
    """写着 near 的那一段话里，报这个数的、讲它为什么变的几句：「销售成本由 703 亿元增加至 779 亿元，占收入百分比由
    74.0% 减少至 67.4%。金额的增加主要由于……。销售成本占收入百分比减少主要由于……」。表里的一行没有。"""
    line = next((line for line in readable.tidy(chunk["body"]) if near in line), "")
    if row(line):
        return []
    said: list[str] = []
    for one in (unit.of([line]) for unit in readable.units([line])):
        if results.itself(one) or said and movers.reason(one) and results.same(one):
            said.append(one)
    return said[:4]


class _Stated(NamedTuple):
    """报了整个公司这个数的一处。why 是讲了原因的那一句，没讲的是空的。"""

    told: Told
    why: str


def _stated(chunks: Sequence[Mapping], results: Results, longer: bool) -> Iterable[_Stated]:
    """一段里最好的一处，和讲了原因的里面最好的一处。"""
    words = [results.forms]
    for at, chunk in enumerate(chunks):
        folded = chunk["body"].casefold()
        if not any(form in folded for form in results.forms):
            continue
        heading = chunk["heading"] or ""
        back = 0.2 * (topic.BACK.search(heading) is not None) + 0.3 * (topic.AROUND.search(heading) is not None)
        lines = readable.tidy(chunk["body"])
        said: dict[bool, _Stated] = {}
        for line, starts, unit, end, _more in topic.windows(lines, words):
            worth, why = _worth(results, line, starts, unit, end, heading, lines[:unit.line])
            if not worth:
                continue
            if longer and topic.of_a_quarter(heading, lines[:unit.line], line, unit.start, end):
                worth -= 0.35
            if notes := topic.noted(chunks, at, line):
                worth, why = worth + 0.11, notes[0][1]
            told = Told(at, line[unit.start:unit.end], round(1 + worth - back, 2), bool(why), notes)
            if told.explained not in said or told.score > said[told.explained].told.score:
                said[told.explained] = _Stated(told, why)
        yield from said.values()


def _worth(
    results: Results, line: str, starts: int, unit: readable.Unit, end: int, heading: str, above: Sequence[str],
) -> tuple[float, str]:
    """从 unit 这一句到 end 有多像在讲它，讲了为什么变的那一句。不是讲它的是 0。above 是同一段里上面几行。"""
    if (cells := row(line)) and cells.values:
        told = results.in_table(line, cells.values)
        in_flows = metric.FLOWS.search(heading) is not None  # 现金流量表头一行也是净利润
        # 一样的数，专门讲它的那一节先摆：旁边写着变了多少、税率多少。
        worth = 0.36 + 0.11 * cells.reasoned - 0.1 * in_flows + 0.02 * results.titled(heading)
        return worth * told, line * (told and cells.reasoned)
    said = line[unit.start:unit.end]
    explains = topic.CHANGE.search(said) is not None and movers.reason(said)
    found = None if topic.footnote(line) else results.at(
        line, unit.start, unit.end, above, explains and results.titled(heading))
    if found is None:
        return 0.0, ""
    at, to = found
    up_front, on_last = topic.up_front(line[starts:at]), movers.since_last(said)
    # 「相比2024年同期净利润为22亿元……。环比下降主要是由于」：说的是和去年比，后面那句的原因是和上一季比的，不算。
    why = said if movers.reason(line[to:unit.end]) else next(
        (one for one in (part.of([line]) for part in readable.units([line]) if unit.end <= part.start < end)
         if movers.reason(one) and results.same(one) and (on_last or not movers.since_last(one))), "")
    changed = topic.CHANGE.search(said) is not None and not on_last
    # 没写增减、写着去年同期是多少的，也比报表里的一行好读：「所得税费用为19亿元，去年同期为13亿元」。只写了这一期是
    # 多少的，不如那一行。
    told = 0.04 + (0.16 if changed else 0.1 * (_THEN.search(said) is not None)) + 0.1 * bool(why) + 0.1 * (why == said)
    return 0.3 * up_front + told * (0.5 + 0.5 * up_front), why


@dataclass(frozen=True)
class Results(metric.Metric):
    """kinds：认得的是利润表的哪几行（accounts.kinds）。booked：那几行各写着哪几个数。who：公司叫什么。"""

    kinds: frozenset[str] = frozenset()
    booked: tuple[tuple[str, ...], ...] = ()
    who: str = ""

    @classmethod
    def of(
        cls, forms: Sequence[str], chunks: Sequence[Mapping], books: Mapping[str, Sequence[tuple[str, ...]]],
    ) -> Results:
        """forms 是 names() 给的叫法，chunks 是这一份财报的各段，books 是利润表各行写着的数（accounts.booked）。"""
        wanted = _KINDS[frozenset(forms)]
        title = title_parts(chunks[0].get("title") or "") if chunks else None
        return cls(
            forms, metric.apart(forms, (chunk["heading"] or "" for chunk in chunks)), wanted,
            tuple(values for kind in sorted(wanted) for values in books.get(kind, ())), title[0] if title else "")

    def in_table(self, line: str, values: Iterable[str]) -> bool:
        """表格的这一行就是利润表上的那一行。"""
        return bool(self.kinds & kinds(line)) and any(_digits(value) in self._written for value in values)

    def titled(self, heading: str) -> bool:
        """这一节讲的就是它：「Results of Operations › Cost of Sales〔销售成本〕」。"""
        title = re.sub("〔[^〕]*+〕", "", heading.rpartition("›")[2]).strip().casefold()
        return title in self.forms and not metric.under_a_part(heading, self.apart)

    def at(self, line: str, start: int, stop: int, above: Sequence[str], titled: bool) -> tuple[int, int] | None:
        """line[start:stop] 这一句里头一处说整个公司的它，从哪到哪，没有是 None。

        报了数的，要和利润表对得上；没报数的（「净收入减少，主要由于」），看前面最近说的是不是整个公司的，前面也没说的看
        这一节讲的是不是它（titled）。above 是同一段里上面几行。"""
        whole: bool | None = None
        for at, to in self._said(line, 0, stop):
            told = self._told_at(line, at, to)
            whole = whole if told is None else told
            if at < start:
                continue
            if whole is None:
                whole = next((last for one in reversed(above) if (last := self._last(one)) is not None), titled)
            if whole and (told or not self._explains(line, at)):
                return at, to
        return None

    def itself(self, line: str) -> bool:
        """这一句、这一行报的就是整个公司的这个数。"""
        if (cells := row(line)) and cells.values:
            return self.in_table(line, cells.values)
        return next((self._told_at(line, at, to) for at, to in self._said(line, 0, len(line))), None) is True

    def own(self, line: str) -> str:
        """一行、一句话里报整个公司这个数的那一截，没报的是空的：「第三季度，实现营业总收入 368.71 亿元，……净利润 39.96
        亿元，同比下降」不要前面收入那几个数，前面没写数的（「2026 年第三季度净亏损为」）连着哪一期一起要。"""
        if (cells := row(line)) and cells.values:
            return line if self.in_table(line, cells.values) else ""
        at = next((at for at, to in self._said(line, 0, len(line)) if self._told_at(line, at, to)), None)
        return "" if at is None else line[max((one.end() for one in _NUMBER.finditer(line, 0, at)), default=0):]

    def written(self, line: str) -> bool:
        """这一句、这一行写着整个公司的这个数是多少。"""
        return self.itself(line) and (row(line) is not None or _NUMBER.search(line) is not None)

    def same(self, line: str) -> bool:
        """接着上一句讲原因的，还是在说它：「减少主要由于」「占收入百分比减少主要由于」。「分部经营溢利大幅改善，主要受……
        带动」说的是另一项。"""
        before = movers.before_why(line)
        said = [self._told_at(line, at, to) for at, to in self._said(line, 0, len(before))]
        return said[0] is not False if said else not movers.is_item(_TO_SALES.sub("", before))

    def _last(self, line: str) -> bool | None:
        """这一行里最后说的是不是整个公司的。没说到的是 None。"""
        if (cells := row(line)) and cells.values:
            return self.in_table(line, cells.values) if self.kinds & kinds(line) else None
        told = [told for at, to in self._said(line, 0, len(line)) if (told := self._told_at(line, at, to)) is not None]
        return told[-1] if told else None

    def _told_at(self, line: str, at: int, to: int) -> bool | None:
        """line[at:to] 说的是不是整个公司的。没写数、也没写着是谁的，是 None。"""
        if self._explains(line, at) or _OF_ELSE.search(line, 0, at) or _ADJUSTED.search(line, 0, at):
            return False
        if "成本" in self.kinds and _TO_SALES.match(line, to):  # 「营业成本占收入的比例由 60.7% 增加至 61.9%，主要受」
            return not metric.of_a_part(line, at, to, self.who)
        if _ELSE.match(line, to):
            return False
        stop = _ENDS.search(line, to)
        numbers = list(_NUMBER.finditer(line, to, stop.start() if stop else len(line)))
        sums = [(_digits(one["sum"] or one["paid"] or one["long"]), _BY.search(line, to, one.start()) is not None)
                for one in numbers if not one["rate"]]
        if any(len(digits) > 2 and self._books(digits) for digits, by in sums if not by):
            return True
        if metric.of_a_part(line, at, to, self.who):
            return False
        rates = [one["rate"] for one in numbers if one["rate"] and not _NOT_GROWTH.search(line, to, one.start())]
        if any(self._differs(digits) for digits, by in sums if by):
            # 差得一样多，前面写的总数对不上的，是一块业务碰巧：「revenue was $17.3 billion, down $1.2 billion」。
            whole, by = sums[0]
            return by or len(whole) < 2 or self._books(whole)
        if any(self._books(digits) for digits, by in sums if not by):
            # 两位数的常常碰巧对上：摩根大通一块业务的「Net income was $8.2 billion, up 20%」，涨了几成也要对得上。
            return not rates or any(self._grown(digits, rate) for digits, _by in sums for rate in rates)
        if any(map(self._changed, rates)):
            return not any(not by and len(digits) > 1 for digits, by in sums)
        return False if numbers else None

    @cached_property
    def _written(self) -> frozenset[str]:
        return frozenset(digits for values in self._sums for value in values if len(digits := _digits(value)) > 1)

    @cached_property
    def _sums(self) -> tuple[tuple[str, ...], ...]:
        """每一行里是钱的那几格。每股多少元的也叫「期内溢利」，不算。"""
        return tuple(tuple(value for value in values if not re.search("[%％元仙]", value)) for values in self.booked)

    @cached_property
    def _pairs(self) -> tuple[tuple[float, float], ...]:
        """一行里两个数差多少、差百分之几。"""
        found = set()
        for values in self._sums:
            numbers = [number for value in values if (number := _number(value))]
            found |= {(abs(new - old), abs(new - old) / abs(old) * 100)
                      for new in numbers for old in numbers if new != old}
        return tuple(found)

    def _grown(self, digits: str, rate: str) -> bool:
        """同一行里，写着的是这个数，比另一个多了或者少了这么多，或者那一行就写着百分之几。"""
        for values in self.booked:
            numbers = [_number(value) for value in values]
            for new in (_number(value) for value in values if _rounds(_digits(value), digits)):
                if any(_near(abs(old), rate) or old and _near(abs(new / old - 1) * 100, rate) for old in numbers):
                    return True
        return False

    def _books(self, digits: str) -> bool:
        return any(_rounds(one, digits) for one in self._written)

    def _differs(self, digits: str) -> bool:
        return any(_rounds(f"{by:.4f}".replace(".", "").lstrip("0"), digits, 1) for by, _rate in self._pairs)

    def _changed(self, rate: str) -> bool:
        """两个数算出来差这么多，或者那一行就写着：A 股的季报里，归母净利润只写同比 31.05%，不写去年的数。"""
        return rate in self._rates or any(_near(changed, rate) for _by, changed in self._pairs)

    @cached_property
    def _rates(self) -> frozenset[str]:
        return frozenset(found[1] for values in self.booked for value in values
                         if (found := re.fullmatch(r"[^\d.,]*(\d{1,3}\.\d+)\s?[%％]?[)）]?", value)))


def _near(changed: float, rate: str) -> bool:
    """写着的百分之几就是算出来的这个数，四舍五入过。"""
    return abs(changed - float(rate)) <= 0.6 * 10 ** -len(rate.partition(".")[2])


def _digits(value: str) -> str:
    return re.sub(r"\D", "", value).lstrip("0")


def _number(value: str) -> float:
    found = re.search(r"\d[\d,]*(?:\.\d+)?", value)
    return float(found[0].replace(",", "")) * (-1 if re.search(r"[(（-]", value) else 1) if found else 0.0


def _rounds(exact: str, short: str, slack: int = 0) -> bool:
    """short 是 exact 四舍五入来的：「279亿」和「27,860,652」千元。一位数的不比。"""
    if not 1 < len(short) <= len(exact):
        return False
    return abs(int(short) - int(int(exact) / 10 ** (len(exact) - len(short)) + 0.5)) <= slack
