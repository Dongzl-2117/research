"""一份财报里整个公司的几样大数：收入、毛利、归公司股东的净利润、经营活动现金流、资本开支，这一期多少、上年同期多少，
写在第几段。财报区的列表、公司页的几年对照、研究报告的附表都从这里取，几处的数才对得上。

先读合并利润表和现金流量表，再到「主要会计数据」这样的摘要里补它们没列的那几期。一个数也不估：毛利没有单列一行的，用收入减
营业成本；公司没写的就空着。每个数先看列名写的是哪一期、几个月，再看单位。母公司的、折成美元的、上一季的，都不要。

纯文字，不连库、不调模型。
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date
from itertools import islice
from typing import NamedTuple

from researchlib.filings import NAME_ROW, Row, accounts, row, title_years

REVENUE, GROSS, NET, CASH, CAPEX = "revenue", "gross", "net", "cash", "capex"
# 开市客、沃尔玛的收入里有会员费，毛利是拿商品销售额减进货成本算的。有这一样的，毛利率除以它，不除以收入。
GOODS = "goods"
YEAR, HALF, QUARTER = "FY", "H1", "Q"
# 两处写的是同一个数：一处四舍五入到百万，差不到万分之五。
SAME = 5e-4

_YEAR_OF = re.compile(r"(?<!\d)(20\d\d)(?!\d)")
_DAY_OF = re.compile(r"(\d{1,2})月(\d{1,2})日")
_TO = r"\s?[-–—－至~]\s?"
# 列名、表名里写的是几个月。先认长的：「前三季度（1-9月）」里也有「三季度」，「半年度」里也有「年度」。
_SPANS = (
    (9, re.compile(rf"(?:九|(?<!\d)9)\s?个月|三个季度|前三季|(?<!\d)1{_TO}9\s?月|(?<!\d)(?:3[69]|40)\s?周")),
    (6, re.compile(rf"(?:六|(?<!\d)6)\s?个月|两个季度|半年|(?<!\d)1{_TO}6\s?月|(?<!\d)2[4-8]\s?周")),
    (12, re.compile(rf"(?:十二|(?<!\d)12)\s?个月|年度|财年|全年|一年|四个季度|(?<!\d)5[23]\s?周|(?<!\d)1{_TO}12\s?月")),
    (3, re.compile(
        rf"(?:三|(?<!\d)3)\s?个月|季度?|(?<!\d)(?:1{_TO}3|4{_TO}6|7{_TO}9|10{_TO}12)\s?月|(?<!\d)1[2-7]\s?周")),
)
_WHICH_QUARTER = re.compile(r"第?([一二三四])季")
_LAST_MONTH = re.compile(rf"(?<!\d)\d{{1,2}}{_TO}(\d{{1,2}})\s?月")
_THIS = re.compile(r"^(?:本(?:报告)?[期年]|年初至)")
_BEFORE = re.compile(r"^上(?:年|期|一年)|^去年")
_SO_FAR = re.compile("年初至")
# 合并报表旁边常常并排着母公司自己的一列。
_PARENT_ONLY = re.compile(r"(?:^|\s)(?:母?公司|本公司|本行|本银行)(?=\s|$)")
# 公司自己写的同比增减，跟在这一期的数后面。
_CHANGE = re.compile(r"增减|变[动幅化]|同比|环比|change|\b[YQ]oQ?Y?\b|inc\.? ?\(dec", re.I)
_NOT_CHANGE = re.compile(r"环比|QoQ|额|金额|原因|说明|基点|bps", re.I)

_UNITS = tuple((size, re.compile(words, re.I)) for size, words in (
    (1e9, r"十亿|\bbillions?\b"), (1e8, "亿"), (1e6, r"百万|\bmillions?\b"), (1e4, "万"),
    (1e3, r"千|\bthousands?\b")))
# 表上面的话里说的一笔钱：「收入为人民币279亿元」，不是单位。
_AMOUNT = re.compile(r"\d[\d,.]*+\s?(?:[十百千]?[万亿]|[百千]万|billion|million|thousand)", re.I)
_NOT_MONEY = re.compile(r"[百千]?万?股|[百千]万?(?:吨|辆|台|人|件|平方米)|每股\S{0,8}|元/股|per share|shares?", re.I)
_IN_YUAN = re.compile(r"[（(][^（）()]*元[）)]|单位[：:]?元")
_YUAN = re.compile(r"元|\bdollars?\b", re.I)
_DOLLARS = re.compile(r"美元|US\s?\$|USD", re.I)
_CURRENCIES = (
    ("TWD", re.compile(r"新[台臺]币|NT\s?\$|New Taiwan", re.I)), ("HKD", re.compile(r"港[元币幣]|HK\s?\$|HKD", re.I)),
    ("EUR", re.compile(r"欧元|€|\beuros?\b|\bEUR\b", re.I)), ("CNY", re.compile(r"人民币|RMB|CNY|Renminbi", re.I)),
    ("JPY", re.compile(r"日[元圆]|\byen\b|\bJPY\b", re.I)),
    ("USD", re.compile(r"美元|US\s?\$|USD|\$|dollars?", re.I)),
)

SHEET = re.compile(r"资产负债表|财务状况表|balance sheets?|statements? of financial (?:position|condition)", re.I)
_CASH_HEADING = re.compile(r"现金流|cash flow", re.I)
_CONTINUED = re.compile(r"\s*(?:（续）|\(continued\))$", re.I)
_ALL_OWED = re.compile(r"负债(?:总额|合计|总计|总值)|总负债|\btotal liabilities\b", re.I)
ALL_ASSETS = re.compile(r"资产(?:总[计额值]|合计)|总资产|\btotal assets\b", re.I)
_CASH_STATEMENT = re.compile(r"现金流量表|statements? of cash flow", re.I)
_PARENT_STATEMENT = re.compile("母公司[^›]{0,6}表")
_CASH = re.compile(
    r"经营(?:活动|业务)?[^；：]{0,16}现金[^；：]{0,12}(?:净额|净流[入出]|流[入出]净额)|经营活动[^；：]{0,6}净现金流?[入出]?"
    r"|cash (?:flows? )?[^；：]{0,40}\b(?:operating activities|operations)\b", re.I)
# 同一张表里还有一行差不多的，先要合计：台积电的「Cash generated from operations」还没交税，超威半导体卖掉的业务
# 单列一行。
_ROUGHLY = re.compile(r"^cash generated from (?:\(used in\) )?operations|continuing|持续经营", re.I)
_NOT_CASH = re.compile(
    r"每股|投资活动|筹资|融资|终止经营|非现金|准则|除税|变动前|比[例率]|占"
    r"|discontinued|per share|before|adjust|non-?cash", re.I)
_CAPEX = re.compile(
    r"购[建买置][^；：]{0,24}(?:固定资产|物业|设备|厂房|不动产)"
    r"|(?:purchases?|additions?|acquisitions?|payments?(?: for (?:the )?(?:acquisition|purchase)s?)?"
    r"|investments?|expenditures?)"
    r"(?: of| to| in| for| related to) (?:\w+,? ){0,5}(?:property|premises|fixed assets)|^capital expenditures?", re.I)
# 台积电：「Acquisitions of：」下面一行一样。
_CAPEX_UNDER = re.compile(r"^(?:acquisitions?|purchases?) of$", re.I)
_PLANT = re.compile(r"^property, plant and equipment", re.I)
_NOT_CAPEX = re.compile(
    r"处置|出售|预付|应付|未付|承诺|承担|proceeds|accrued|unpaid|included in|not yet paid|non-?cash|减值", re.I)
# 现金流量表里没有的，看「资本开支」那张表：有的合计写在行名上，有的行名是「合计」、小标题或者章节名是「资本开支」。
_CAPEX_ELSEWHERE = re.compile(
    r"^(?:减[：:])?(?:总)?资本(?:性)?(?:开支|支出)(?:总额|合计)?(?:，经扣除\S{0,16})?(?:\d|\([a-z]\))?$")
# 表里也没有的，看写在话里的：阿里巴巴「截至2026年9月30日止季度，资本性支出为人民币504.77亿元，较2025年同期的
# 人民币315.01亿元」。
_CAPEX_SAID = re.compile(r"资本(?:性)?(?:开支|支出)为?人民币([\d,.]+)\s?(亿|百万)元")
_CAPEX_BEFORE = re.compile(r"同期的?人民币([\d,.]+)\s?(亿|百万)元")
_GREW = re.compile(r"^，同比(增[长加]|下降|减少)([\d.]+)%")
# 表里没有收入的（零跑、网易的季度公告只有话，法拉利的表拆散了），看公司写的那一句：「2026年第三季度的收入为
# 人民币317.0亿元，较2025年同期的人民币194.5亿元增加63.0%」
# 「Net revenues of Euro 1,896 million, up 7% versus prior year」。从句首认起，
# 「游戏及相关增值服务净收入」这种一块业务的、「非公认会计准则下」的都不在句首，认不上。
_SAID = re.compile(
    r"^[•\s]*(?P<when>20\d\d年[^，。；]{0,6}?的)?(?:(?P<revenue>[净总]?收入)|(?:本公司权益持有人应占|归属于公司股东的)?"
    r"(?P<net>净?(?:利润|亏损)))为人民币(?P<amount>\(?[\d,.]+\)?)(?P<size>亿|百万)元")
_SAID_IN_ENGLISH = re.compile(
    r"^[•\s]*Net (?:(?P<revenue>revenues)|(?P<net>profit))(?:〔[^〕]*〕)? (?P<when>for Q[1-4] 20\d\d )?"
    r"(?:of|were|was) Euro (?P<amount>[\d,.]+) (?P<size>million)")
_SAID_BEFORE = re.compile(
    r"[，（][而较](20\d\d)年(?:同期)?(?:则?为|的)?(?P<net>净?(?:利润|盈利|亏损))?人民币(?P<amount>\(?[\d,.]+\)?)(?P<size>亿|百万)元")
_SAID_GREW = re.compile(r"^(?:（[^）]*）)?(?:，同比(增[长加]|下降|减少)([\d.]+)%|, (up|down) ([\d.]+)%)")
_A_YEAR = re.compile(r"全年|年度|财年")
_OWNED = re.compile(r"归属|归于|应占|股东|权益持有人|拥有人|所有者|attributable to|applicable to", re.I)
_NOT_OWNED = re.compile(
    r"非控|少数|优先|综合|全面|每股|扣除非经常|调整|准则|联营|合营|权益法|股权投资|附属|终止经营"
    r"|discontinued|non-?controlling|preferred|comprehensive|per (?:ordinary |common |diluted |basic )*share|adjusted"
    r"|GAAP|equity method", re.I)
_MINORITY = re.compile(r"非控[股制]?(?:性)?|少数|non-?controlling", re.I)
# 百胜中国：「净利润—百胜中国控股有限公司」。
_ITS_OWN = re.compile(r"净?(?:利润|溢利|亏损)[—–－-]+[^—–－-]{2,30}公司\s?\$?")
_ONLY_LOSS = re.compile(r"(?:(?!利润|溢利|盈利|收[益入]|[╱／/（(〔]|每股).)*亏损")
# 零跑 2022 年：净利润只有一行，和全面亏损写在一起：「本公司权益持有人应占年内亏损及全面亏损总额」。
_ONE_LINE = re.compile(r"应占[^，。；]{0,6}(?:利润|溢利|亏损)及(?:其他)?(?:全面|综合)")
_WHOSE = re.compile(r"(?:应占|归属于?|attributable to)[:：]?$", re.I)
_ATTRIBUTABLE = re.compile(r"\battributable to$", re.I)
# 丰田卖车的成本、金融服务的成本分两行写，没有合计：只减一行，毛利就多了。
_ANOTHER_COST = re.compile(r"^costs? of (?:financial|finance|other)\b", re.I)
_EARNED = re.compile(r"利润|溢利|盈利|亏损|收益|net (?:income|loss|earnings|profit)|earnings", re.I)
_TOTAL = re.compile(r"(?:合计|总计|总额|〔[^〔〕]*〕)?")  # 没写名字的合计行，名字是 totals 配的：「〔资本开支合计〕」
_SECTION = re.compile(
    r"^(?:[一二三四五六七八九十]、)?(?:主营业务)?[分按](?:不同|经营)?(?:行业|产品|业务|品种|类别|分部|地[区域理]|区域|销售模式|渠道|服务)")
_GOODS = re.compile(r"net sales\b(?:〔[^〕]*〕)?$", re.I)


@dataclass(frozen=True)
class Period:
    """一份财报说的是哪一段日子。end：最后一天；span：FY、H1、Q；market：cn、hk、us；year、quarter：标题上写的哪一年、第几季。
    露露乐蒙的2025财年到2026年1月，表里只写「2025年」「第三季度」的，说的是它自己的财年。"""

    end: date
    span: str
    market: str
    year: int
    quarter: int

    @classmethod
    def of(cls, title: str, end: date, span: str, market: str) -> Period:
        named = _WHICH_QUARTER.search(title)
        quarter = {YEAR: 4, HALF: 2}.get(span) or (_nth(named[1]) if named else (end.month + 2) // 3)
        return cls(end, span, market, next(iter(title_years(title)), end.year), quarter)

    @property
    def months(self) -> int:
        """没写几个月的，说的是几个月：A 股季报的三张表都是年初到现在的。"""
        return {YEAR: 12, HALF: 6}.get(self.span) or (self.end.month if self.market == "cn" else 3)


class Column(NamedTuple):
    """一列记的是哪一段日子。months：几个月；back：0 是这一期，1 是上年同期，2 是再上一年。"""

    months: int
    back: int


@dataclass(frozen=True)
class Figure:
    """一个数。value 是整元；at 是在第几段（各段里的序号）；grew 是公司自己写在旁边的同比增减，单位 %。"""

    value: float
    at: int
    grew: float | None = None


@dataclass(frozen=True)
class Ledger:
    """currency：哪种钱。figures：{哪一样: {几个月: (这一期, 上年同期, 再上一年…)}}，缺的是 None。"""

    currency: str
    figures: Mapping[str, Mapping[int, tuple[Figure | None, ...]]]


class Line(NamedTuple):
    """表格的一行。at：在第几段。"""

    at: int
    text: str
    cells: Row
    name: str  # 表名：「（截至12月31日止年度，人民币百万元）」
    above: str  # 表名、这一段里数前面的那几行、章节名，认几个月、什么单位用
    under: str  # 上面那个没有数的小标题：「收入：」「下列人士应占：」
    section: str  # 按什么分的小标题，管到下一个：「分产品：」下面还有「一、主营业务：」


def span_of(text: str) -> int:
    """写着几个月，没写是 0。"""
    return next((months for months, pattern in _SPANS if pattern.search(text)), 0)


def column(name: str, above: str, period: Period, said: int = 0) -> Column | None:
    """列名写的是哪一期、几个月。不是这份财报这一期、也不是往年同期的，是 None。

    above 是表名和它上面的几行：列名常常只写「2025年」，几个月写在表名里。said：同一行前面那一列写的几个月。
    """
    if _PARENT_ONLY.search(name):
        return None
    months = span_of(name) or said
    years = _YEAR_OF.findall(name)
    if not years:
        if _THIS.search(name):
            now = 3 if period.span == QUARTER and name.startswith("本报告期") and "末" not in name else period.months
            return Column(period.end.month if _SO_FAR.search(name) else months or now, 0)
        return Column(months or period.months, 1) if _BEFORE.search(name) else None
    year = int(years[0])
    quarter = _WHICH_QUARTER.search(name) if "前三季" not in name else None
    if day := _DAY_OF.search(name):
        back = _years_back(year, int(day[1]), int(day[2]), period.end)
    elif month := _LAST_MONTH.search(name):
        back = period.end.year - year if int(month[1]) == period.end.month else None
    else:
        back = period.year - year if not quarter or _nth(quarter[1]) == period.quarter else None
    if back is None or not 0 <= back <= 9:
        return None
    return Column(months or span_of(above) or period.months, back)


def _nth(quarter: str) -> int:
    return "一二三四".index(quarter) + 1


def _years_back(year: int, month: int, day: int, end: date) -> int | None:
    """这一天是报告期最后一天的几年前。按周算的公司，每年差几天。"""
    for back in range(10):
        try:
            then = date(end.year - back, end.month, min(end.day, 28 if end.month == 2 else 30))
            if abs((date(year, month, day) - then).days) <= 20:
                return back
        except ValueError:
            return None
    return None


def number(value: str) -> float | None:
    """「(1,970.4)」是负的；写着百分号的、一道横杠的不是钱。"""
    return None if re.search("[%％]", value) else digits(value)


def digits(value: str) -> float | None:
    bare = re.sub(r"[（(]注\d*[）)]|[^\d.]", "", value)
    if bare.count(".") > 1 or not bare.strip("."):
        return None
    return -float(bare) if re.match(r"[^\d]*[(（\-－−–]", value) else float(bare)


def unit(label: str, *texts: str) -> float:
    """这一行的数是几元一个。先看行名（「营业收入（千元）」「营业收入（元）」），再看列名、表名、表上面的几行里头一个写着
    千、百万、亿的。列名只写着「人民币元」的，表名常常另写「以百万计」，所以光一个「元」最后才算。都没写是 0。"""
    said = [_NOT_MONEY.sub("", text) for text in (label, *texts)]
    for at, text in enumerate(said):
        if size := next((size for size, pattern in _UNITS if pattern.search(text)), 0.0):
            return size
        if at == 0 and _IN_YUAN.search(text):
            return 1.0
    return 1.0 if any(map(_YUAN.search, said)) else 0.0


def currency(*texts: str) -> str:
    return next((code for text in texts for code, pattern in _CURRENCIES if pattern.search(text)), "")


def lines(chunks: Sequence[Mapping]) -> Iterator[Line]:
    """各段里表格的各行。"""
    title, name, under, section, fresh, whose = "", "", "", "", False, ""
    for at, chunk in enumerate(chunks):
        said: list[str] = []
        for text in chunk["body"].split("\n"):
            cells = row(text)
            if cells and cells.values:
                yield Line(at, text, cells, name, "\n".join((name, *said, chunk["heading"] or "")), under, section)
            elif NAME_ROW.fullmatch(text):
                # 表名有两行的（百度：「以百万计」一行，「截至以下日期止三个月」一行）都算；接着上一段排的，开头那几行
                # 还算。
                if text.startswith("（接上表"):
                    name = f"{title}\n{text}"
                else:
                    title = name = f"{title}\n{text}" if fresh else text
                    under, section = whose, ""
            elif cells:
                under = cells.label
                section = under if _SECTION.search(under) else section
            else:
                said.append(_AMOUNT.sub("", text))
            fresh = bool(NAME_ROW.fullmatch(text))
            if not fresh:  # 有赞的「Attributable to: 以下人士应占：」单成一段，管着下面那张小表
                whose = cells.label if cells and not cells.values and _WHOSE.search(cells.label) else ""


def _on_cash(lines: Iterable[Line], chunks: Sequence[Mapping]) -> list[Line]:
    """讲现金流的几行：现金流量表在前（「财务报表」那一章里的先看），管理层讨论里摘出来的几行在后。母公司自己的那张不算。"""
    def heading(line: Line) -> str:
        return chunks[line.at]["heading"] or ""

    return sorted(
        (line for line in lines if _CASH_HEADING.search(heading(line)) and not _PARENT_STATEMENT.search(heading(line))),
        key=lambda line: (not _CASH_STATEMENT.search(heading(line)), not heading(line).startswith("财务报表 ›")))


def on_sheet(chunks: Sequence[Mapping]) -> list[Line]:
    """合并资产负债表上的各行。翻了页的接着，母公司自己的那张、附注和管理层讨论里摘出来的几行不算。"""
    tables: dict[str, list[Line]] = {}
    for line in lines(chunks):
        heading = (chunks[line.at]["heading"] or "").split(" › ")[-1]
        if SHEET.search(heading) and not _PARENT_STATEMENT.search(heading):
            tables.setdefault(_CONTINUED.sub("", heading), []).append(line)
    return next((table for table in tables.values() if any(_ALL_OWED.search(line.cells.label) for line in table)), [])


def behind_free_cash(chunks: Sequence[Mapping]) -> tuple[Line, ...]:
    """公司没报自由现金流的，算它用的两行：现金流量表上的经营活动现金流、资本开支。缺一行的，是空的。"""
    books = _on_cash(lines(chunks), chunks)
    for roughly in (False, True):
        for at, line in enumerate(books):
            if Reader._is_cash(line, roughly):
                spent = next(filter(Reader._is_capex, books[at + 1:]), None)
                return (line, spent) if spent else ()
    return ()


class Reader:
    """读一份财报。chunks 是它的各段，按先后。"""

    def __init__(self, chunks: Sequence[Mapping], period: Period) -> None:
        self.chunks, self.period = chunks, period
        self.lines = list(lines(chunks))
        statement = set(self._statement())
        self.income = [line for line in self.lines if line.at in statement]
        self.cash = _on_cash((line for line in self.lines if line.at not in statement), chunks)
        statement.update(line.at for line in self.cash)
        self.rest = [line for line in self.lines if line.at not in statement]
        self.found = ""
        self.size = self._implied()

    def _statement(self) -> Iterator[int]:
        """利润表是哪几段。accounts.statement 收在净利润那一行，归公司股东的那几行在它后面，接着取同一节的几段。
        台积电、阿斯麦的季度公告没有利润表，拿头一张又有收入、又有净利润的小表，切成两段的两段都要。"""
        run = accounts.statement(list(self.chunks))
        if not run:
            kinds: dict[int, set[str]] = {}
            for line in self.lines:
                kinds.setdefault(line.at, set()).update(accounts.kinds(line.text))
            for at, here in kinds.items():
                if "收入" in here and "利润" in here | kinds.get(at + 1, set()):
                    yield from (at, at + 1)
                    return
            return
        first = next(at for at, chunk in enumerate(self.chunks) if chunk is run[0])
        heading = _unnumbered(self.chunks[first])
        for at in range(first, min(first + len(run) + 4, len(self.chunks))):
            if at >= first + len(run) and _unnumbered(self.chunks[at]) != heading:
                break
            yield at

    def _implied(self) -> float:
        """利润表上没写单位的（比亚迪2025年年报、哔哩哔哩的公告）：同一个收入在别的表里写着单位，一比就知道。收入比不出来的
        的，拿净利润比；表里都比不出来的（禾赛科技），看写在话里的「净收入为人民币3,027.6百万元」。"""
        for kind in ("收入", "利润"):
            booked = [
                amount for line in self.income if kind in accounts.kinds(line.text)
                for value in line.cells.values if (amount := number(value)) and abs(amount) >= 1000]
            for line in (*self.rest, *self.cash) if booked else ():
                if kind in accounts.kinds(line.text) and (size := unit(line.cells.label, line.name, line.above)):
                    for value in line.cells.values:
                        for amount in booked if (known := number(value)) else ():
                            for guess in (1.0, 1e3, 1e4, 1e6, 1e8):
                                if _same(amount * guess, known * size):
                                    return guess
            for said in self._told(kind) if booked else ():
                for amount in booked:
                    for guess in (1.0, 1e3, 1e4, 1e6, 1e8):
                        if _same(amount * guess, said):
                            return guess
        return 0.0

    def _told(self, kind: str) -> Iterator[float]:
        """用话报的收入、净利润，头几处，整元。写得不到四位数的，凑巧对上的多，不算。"""
        found = (said for chunk in self.chunks for said in accounts.told(kind, chunk["body"]))
        for amount, scale in islice(found, 4):
            if len(re.sub(r"\D", "", amount)) >= 4 and (size := unit(scale)):
                yield abs(float(amount.replace(",", "").rstrip("."))) * size

    def ledger(self) -> Ledger:
        figures = self._income()
        figures[CASH] = next((found for lines in (self.cash, self.rest) for roughly in (False, True) if (
            found := self._pick(lines, lambda line, roughly=roughly: self._is_cash(line, roughly)))), {})
        figures[CAPEX] = (
            self._pick(self.cash, self._is_capex, positive=True)
            or self._pick([*self.rest, *self.cash], self._is_capex_table, positive=True) or self._capex_said())
        for item, wanted in ((REVENUE, self._is_revenue), (NET, self._is_owned), (CASH, self._is_cash)):
            self._extend(figures[item], wanted)
        if not figures[REVENUE]:
            for item, cells in self._said().items():
                figures[item] = figures[item] or cells
        shaped = {item: _shaped(cells) for item, cells in figures.items()}
        return Ledger(self.found or self._most_said(), {item: values for item, values in shaped.items() if values})

    def _most_said(self) -> str:
        """表里没写是哪种钱的（香港交易所只写「百万元」），看整份财报里说得最多的是哪一种。"""
        if self.period.market != "hk":
            return "CNY" if self.period.market == "cn" else "USD"
        text = "\n".join(chunk["body"] for chunk in self.chunks)
        return max(_CURRENCIES, key=lambda one: len(one[1].findall(text)))[0]

    def cells(self, line: Line, *, positive: bool = False) -> dict[Column, Figure]:
        """这一行里各期的数。"""
        names, values = line.cells.names, line.cells.values
        local = any(name and not _DOLLARS.search(name) and currency(name) for name in names)
        found: dict[Column, Figure] = {}
        latest: Column | None = None
        said = 0  # 「截至9月30日止九个月 2026年」后面那一列只写「2025年」的，也是九个月
        for name, value in zip(names, values, strict=True):
            said = span_of(name) or said
            if latest and _CHANGE.search(name) and not _NOT_CHANGE.search(name):
                now, grew = latest._replace(back=0), digits(value)
                if grew is not None and now in found and found[now].grew is None:
                    found[now] = Figure(found[now].value, line.at, grew)
                continue
            if local and _DOLLARS.search(name):
                continue
            where = column(name, line.above, self.period, said)
            if where is None or where in found or (worth := self.money(line, name, value)) is None:
                continue
            self.found = self.found or currency(line.cells.label, name, line.name, line.above)
            found[where] = Figure(abs(worth) if positive else worth, line.at)
            latest = where
        return found

    def columns(self, line: Line, months: int) -> dict[int, list[tuple[str, float]]]:
        """这一行里同一期有好几列的（一列是一块业务）：{0 是这一期、1 是上年同期: [（列名, 整元）]}。哪一期可以只写在
        表名、或者表名上面那一行。"""
        found: dict[int, list[tuple[str, float]]] = {}
        dated = next((text for text in reversed(f"{line.above}\n{line.name}".split("\n")) if _YEAR_OF.search(text)), "")
        for name, value in zip(line.cells.names, line.cells.values, strict=True):
            where = None if _CHANGE.search(name) or _DOLLARS.search(name) and self.found != "USD" else column(
                name if _YEAR_OF.search(name) else dated, line.above, self.period)
            if where and where.months == months and (amount := self.money(line, name, value)) is not None:
                found.setdefault(where.back, []).append((name, amount))
        return {back: names for back, names in found.items() if len(names) > 1}

    def money(self, line: Line, name: str, value: str) -> float | None:
        """这一格是多少，整元。name 是列名。不是钱的、没写单位的是 None。"""
        amount, size = number(value), unit(line.cells.label, name, line.name, line.above) or self.size
        return None if amount is None or not size else amount * size

    def _income(self) -> dict[str, dict[Column, Figure]]:
        """收入、毛利、归公司股东的净利润。"""
        kinds: dict[str, list[Line]] = {}
        for line in self.income:
            for kind in accounts.kinds(line.text):
                kinds.setdefault(kind, []).append(line)
        apart = any(_ANOTHER_COST.search(line.cells.label) for line in self.income)
        revenue = self._revenue(kinds.get("收入", []))
        cost = self._first(line for line in kinds.get("成本", []) if "营业总成本" not in line.cells.label)
        goods: dict[Column, Figure] = {}
        if any(re.search(r"\bmembership", line.cells.label, re.I) for line in self.income):
            goods = self._first(line for line in self.income if _GOODS.match(line.cells.label))
        gross = self._first(kinds.get("毛利", [])) or ({} if apart else _less(goods or revenue, cost))
        whole = self._first(
            (line for line in kinds.get("利润", []) if not _OWNED.search(line.cells.label)), self._earned)
        start = next((line.at for line in kinds.get("利润", [])), 0)
        after = [line for line in self.income if line.at >= start]
        # 丰田那几行底下又合计了一次净利润，所以先看谁在前。
        owned = _near(self._first(
            (line for line in after if self._is_owned(line) or self._is_first_owner(line)), self._earned), whole)
        owned = owned or next((cells for line in after if self._is_owned(line)
                               if (cells := self._earned(line)) and not _a_sliver(cells, whole)), {})
        if not whole and not owned:
            owned = self._first((line for line in self.income if _ONE_LINE.search(line.cells.label)), self._earned)
        return {REVENUE: revenue, GOODS: goods, GROSS: gross, NET: {**whole, **owned}}

    def _revenue(self, named: list[Line]) -> dict[Column, Figure]:
        """A 股要「营业收入」，不要含着利息收入的「营业总收入」。别家有好几行都叫收入的（商品的、合计的），要最大的。"""
        if self.period.market == "cn":
            return self._first(filter(self._is_revenue, named)) or self._first(named)
        if not named:  # 腾讯、中国移动：「收入：」下面分几项，合计那一行没有名字
            named = [
                line for line in self.income
                if _TOTAL.fullmatch(line.cells.label) and re.search(r"收[入益]|revenue", line.under, re.I)]
        every = [cells for line in named if (cells := self.cells(line))]
        return max(every, key=lambda cells: max(figure.value for figure in cells.values()), default={})

    def _is_revenue(self, line: Line) -> bool:
        if self.period.market == "cn":
            return accounts.item(line.text) == "营业收入"
        return "收入" in accounts.kinds(line.text)

    def _is_owned(self, line: Line) -> bool:
        """归公司股东的净利润。有的写在一行，有的小标题写「下列人士应占：」，下面一行「本公司权益持有人」；京东小标题写
        「归属于本公司普通股股东：」，下面一行「的净利润」。"""
        label, heads = line.cells.label, _OWNED.search(line.under) is not None
        # 自己就写全了的（「归属于微博股东的净利润」），上面那个小标题说的是少数股东，也管不着它。
        whole = _OWNED.search(label) and _EARNED.search(label)
        if _NOT_OWNED.search(label) or heads and _NOT_OWNED.search(
                _MINORITY.sub("", line.under) if whole else line.under):
            return False
        if _OWNED.search(label):
            return heads or whole is not None
        return heads and "利润" in accounts.kinds(line.text) or _ITS_OWN.fullmatch(label) is not None

    @staticmethod
    def _is_first_owner(line: Line) -> bool:
        """小标题写「Net income attributable to:」，下面一行只写公司名（丰田）、「Equity holders of the Company」
        （滴滴）。"""
        return bool(_ATTRIBUTABLE.search(line.under) and not _NOT_OWNED.search(line.under)
                    and not _NOT_OWNED.search(line.cells.label))

    @staticmethod
    def _is_cash(line: Line, roughly: bool = False) -> bool:
        label = line.cells.label
        return bool(_CASH.search(label)) and not _NOT_CASH.search(label) and (roughly or not _ROUGHLY.search(label))

    @staticmethod
    def _is_capex(line: Line) -> bool:
        label = line.cells.label
        listed = _CAPEX_UNDER.search(line.under) and _PLANT.search(label)
        return bool(listed or _CAPEX.search(label)) and not _NOT_CAPEX.search(label)

    def _is_capex_table(self, line: Line) -> bool:
        label, title = line.cells.label, (self.chunks[line.at]["heading"] or "").rpartition("›")[2].strip()
        return bool(
            _CAPEX_ELSEWHERE.search(label)
            or _TOTAL.fullmatch(label) and (_CAPEX_ELSEWHERE.search(line.under) or _CAPEX_ELSEWHERE.search(title)))

    def _capex_said(self) -> dict[Column, Figure]:
        """一句话里写着的资本开支。"""
        found: dict[Column, Figure] = {}
        for at, chunk in enumerate(self.chunks):
            for sentence in re.split(r"(?<=[。；])|\n", chunk["body"]):
                if not (said := _CAPEX_SAID.search(sentence)):
                    continue
                before = sentence[:said.start()]
                where = column(before, "", self.period) if _YEAR_OF.search(before) else Column(self.period.months, 0)
                if where is None or where in found:
                    continue
                grew = _GREW.search(sentence[said.end():])
                percent = None if grew is None else float(grew[2]) * (1 if grew[1][0] == "增" else -1)
                found[where] = Figure(_worth(*said.groups()), at, percent)
                if then := _CAPEX_BEFORE.search(sentence, said.end()):
                    found.setdefault(where._replace(back=where.back + 1), Figure(_worth(*then.groups()), at))
        return found

    def _said(self) -> dict[str, dict[Column, Figure]]:
        """话里写着的收入、归公司股东的净利润，头一处的。哪一段日子看这一句和小标题，都没写的季报算这一季。"""
        found: dict[str, dict[Column, Figure]] = {REVENUE: {}, NET: {}}
        for at, chunk in enumerate(self.chunks):
            heading = (chunk["heading"] or "").rpartition("›")[2]
            for sentence in re.split(r"(?<=[。；])|\n", chunk["body"]):
                if not (said := _SAID.search(sentence) or _SAID_IN_ENGLISH.search(sentence)):
                    continue
                cells = found[REVENUE if said["revenue"] else NET]
                months = self._months_said(said["when"] or heading)
                if not months or Column(months, 0) in cells:
                    continue
                lost = "亏损" in (said["net"] or "")
                worth = digits(said["amount"]) * _worth("1", said["size"])
                rest = sentence[said.end():]
                grew = _SAID_GREW.search(rest)
                percent = None if grew is None else float(grew[2] or grew[4]) * (
                    1 if (grew[1] or grew[3])[0] in "增u" else -1)
                cells[Column(months, 0)] = Figure(-abs(worth) if lost else worth, at, percent)
                self.found = self.found or currency(said[0])
                if (then := _SAID_BEFORE.search(rest)) and int(then[1]) == self.period.year - 1:
                    before = digits(then["amount"]) * _worth("1", then["size"])
                    lost = "亏损" in then["net"] if then["net"] else lost
                    cells[Column(months, 1)] = Figure(-abs(before) if lost else before, at)
        return found

    def _months_said(self, text: str) -> int:
        """「2026年第三季度的」「2025财年摘要」说的是这一期的几个月。别的年份、别的季度的是 0。"""
        years = _YEAR_OF.findall(text)
        if years and int(years[0]) != self.period.year:
            return 0
        if quarter := _WHICH_QUARTER.search(text):
            return 3 if _nth(quarter[1]) == self.period.quarter else 0
        if _A_YEAR.search(text):
            return 12 if self.period.span == YEAR else 0
        return 3 if self.period.span == QUARTER else 0

    def _first(self, lines: Iterable[Line], read=None) -> dict[Column, Figure]:
        return next((cells for line in lines if (cells := (read or self.cells)(line))), {})

    def _earned(self, line: Line) -> dict[Column, Figure]:
        """净利润那一行的数。小鹏的「净亏损：1.34」没写成负数：行名只说亏损、数又全是正的，是亏了这么多。"""
        cells = self.cells(line)
        if _ONLY_LOSS.fullmatch(line.cells.label) and all(figure.value >= 0 for figure in cells.values()):
            return {where: replace(figure, value=-figure.value) for where, figure in cells.items()}
        return cells

    def _pick(self, lines: Iterable[Line], wanted, *, positive: bool = False) -> dict[Column, Figure]:
        """头一行写着它的。同一份里又有一处写着别的几个月的，也收。"""
        found: dict[Column, Figure] = {}
        for line in lines:
            if wanted(line):
                for where, figure in self.cells(line, positive=positive).items():
                    found.setdefault(where, figure)
        return found

    def _extend(self, found: dict[Column, Figure], wanted) -> None:
        """别处的表里又写着它、这一期的数也一样的，把它多列的那几期补上：A 股「主要会计数据」里的单季和前年，年报里的
        五年摘要。"""
        for line in self.rest if found else ():
            if wanted(line):
                cells = self.cells(line)
                if any(where.back == 0 and where in found and _same(figure.value, found[where].value)
                       for where, figure in cells.items()):
                    for where, figure in cells.items():
                        found.setdefault(where, figure)


def _worth(amount: str, size: str) -> float:
    return float(amount.replace(",", "")) * {"亿": 1e8, "百万": 1e6, "million": 1e6}[size]


def _unnumbered(chunk: Mapping) -> str:
    return re.sub(r"[（(]续[）)]\s*$", "", chunk["heading"] or "")


def _same(one: float, two: float) -> bool:
    return abs(one - two) <= SAME * max(abs(one), abs(two))


def _near(owned: dict[Column, Figure], whole: Mapping[Column, Figure]) -> dict[Column, Figure]:
    """归公司股东的和净利润差得远的，是这一行的数和列名错开了（台积电 2020 年年报），不要。"""
    far = any(abs(figure.value - whole[where].value) > 0.3 * abs(whole[where].value)
              for where, figure in owned.items() if where in whole)
    return {} if far else owned


def _a_sliver(owned: dict[Column, Figure], whole: Mapping[Column, Figure]) -> bool:
    """还不到净利润的一成：京东头一行「股东的净利润」是夹层权益的股东，不是公司的。"""
    return all(abs(figure.value) < 0.1 * abs(whole[where].value) for where, figure in owned.items() if where in whole)


def _less(revenue: Mapping[Column, Figure], cost: Mapping[Column, Figure]) -> dict[Column, Figure]:
    """收入减营业成本。成本有写成正数的，有写成负数的。"""
    return {
        where: Figure(figure.value - abs(cost[where].value), figure.at)
        for where, figure in revenue.items() if where in cost}


def _shaped(cells: Mapping[Column, Figure]) -> dict[int, tuple[Figure | None, ...]]:
    """按几个月分开，从这一期往回排。没有这一期的不要。"""
    out: dict[int, tuple[Figure | None, ...]] = {}
    for months in sorted({where.months for where in cells}, reverse=True):
        backs = {where.back: figure for where, figure in cells.items() if where.months == months}
        if 0 in backs:
            out[months] = tuple(backs.get(back) for back in range(max(backs) + 1))
    return out
