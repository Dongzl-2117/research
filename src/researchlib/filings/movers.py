"""整个公司的收入、利润为什么变，公司没有一句话说清的：哪几项变得最多，公司各怎么解释。

12-24 拿 62 家各问一遍「净利润为什么变」，一半的公司只报了变多少。原因写在前面各项下面：腾讯这一季盈利只多 0.8%，要看
「一般及行政开支同比增长 29% 至人民币 441 亿元，主要由于研发开支增加，以升级 Hy 系列模型」。收入也是，小米、理想、苹果把
原因写在各块业务下面。这里从公司自己写了原因的几项里，挑让它变得最多的几项；一个字不改，只挑哪几句。

纯文字，不连库、不调模型。
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import replace
from functools import cached_property
from itertools import chain
from typing import NamedTuple

from researchlib import readable
from researchlib.filings import NAME_ROW, Row, accounts, metric, row, topic
from researchlib.filings.bridge import Item
from researchlib.filings.topic import Told

MOST = 3  # 最多几项
_LEAST = 0.05  # 一项还不到整个公司变的二十分之一，说明不了
_ENOUGH = 0.2  # 几项加起来还不到五分之一，当不了整个公司的原因
_HALF = 0.5
_ALIKE = 0.01  # 话里写「$21.0 billion」，表里是 209.8 亿
_BETWEEN = 2  # 经营利润和净利润中间最多摆几行
_LISTED = 3  # 原因一条一条列的，最多几条
_UNITS = {
    "十亿": 1e9, "千万": 1e7, "百万": 1e6, "亿": 1e8, "万": 1e4, "千": 1e3, "": 1.0, "billion": 1e9, "bn": 1e9,
    "million": 1e6, "thousand": 1e3}
# 表名、列名、行名里写的单位：「（未经审核，人民币千元）」「（以百万计）」「（in thousands）」。
_IN_MANY = re.compile(
    r"(十亿|千万|百万|亿|万|千)(?:\s?(?:人民币|美|港|欧|日|新?台币)?元|股?计)|\b(billion|million|thousand)s\b", re.I)
_IN_ONES = re.compile(r"元(?!\s?[/／])")
_MONEY = re.compile(
    r"(?<![\d.,/])(?:(?P<sum>\d[\d,]*+(?:\.\d+)?+)\s?(?P<unit>千万|百万|亿|万(?=元)|千(?=元)|billion|million|bn\b)"
    r"(?!\s?(?:股|辆|台|部|人|名|家|户|套|个|users|subscri|units|shares))"
    r"|(?P<long>\d{1,3}(?:,\d{3}){2,}(?:\.\d+)?)(?=元)"
    r"|(?<=[$€¥])\s?(?P<bare>\d[\d,]*+(?:\.\d+)?+)(?!\s?(?:billion|million|bn\b|per\b)|\d))", re.I)
# 折成美元的：「人民币 62 亿元（9 亿 2800 万美元）」「RMB31.9 billion (US$4.8 billion)」。
_CONVERTED = re.compile(r"[（(][^（）()]{0,24}(?:US\$|美元)[^（）()]{0,16}[）)]")
_GLOSS = re.compile("〔[^〕]*+〕")
_RATE = re.compile(r"(?<![\d.,])(\d[\d,]*+(?:\.\d+)?+)\s?[%％]")
_UP = r"(?:增[加长至多]|上[升涨]|提[升高]|扩大|\bincreas\w*|\bup\b|\bgrew\b|\bgrown?th\b|\brose\b|\bhigher\b)"
_DOWN = r"(?:减[少至]|下[降跌滑]|降[低至]|收窄|\bdecreas\w*|\bdown\b|\bdeclin\w*|\bfell\b|\blower\b)"
_TURN = re.compile(rf"(?P<up>{_UP})|(?P<down>{_DOWN})", re.I)
_CHANGED = re.compile(rf"{_UP}|{_DOWN}|变[动化]|波动|转[为正盈亏]|\bchang", re.I)
# 写的就是变了多少：「increased $726 million, or 2%」「增加人民币 30 亿元」「The increase in sales of €4.4 billion」。
_BY = re.compile(
    rf"(?:{_UP}|{_DOWN})(?<!至)了?(?:\s(?:by|of))?(?:\s(?:approximately|about))?(?:\s?[\d.]+\s?[%％],? or)?"
    r"\s?(?:约|近|超过)?\s?(?:人民币|港币|港元|RMB|US)?\s?[$€¥]?\s?$"
    r"|\b(?:in|de)creases? in (?:[a-z][\w’'&/-]*\s){1,8}of (?:approximately |about )?(?:RMB|US)?\s?[$€¥]?\s?$", re.I)
# 「由 A 增至 B」先写旧的。
_FROM = re.compile(
    r"(?:由(?!于)|从)[^，,。；;]*$"
    r"|\bfrom (?:(?:a|net|income|loss|of|approximately|about) )*(?:RMB|US)?\s?[$€¥]?\s?$", re.I)
# 和去年同期比的、和上一季比的。「上一季度和去年同期分别为 P 和 A」两样都写着，取后一个。
_BOTH = re.compile("上一?季度?和(?:去年|上年)同期")
_WAS_LAST = re.compile(r"上一?季度?为[^\d，,。]{0,8}$")  # 「而上季度为人民币 6.26 亿元，去年同期为 49 亿元」
_ON_LAST = re.compile(r"环比|按季|sequential|(?:prior|previous|preceding) quarter", re.I)
_ON_YEAR = re.compile(
    r"同比|按年|去年|上年|prior[- ]year|year[- ]over[- ]year|year (?:ago|earlier)|same (?:period|quarter)", re.I)
_PERIOD = re.compile(r"(20\d\d)年(?:(同期)|(?:第?([一二三四])季|(\d{1,2})月))")
_YEAR = re.compile(r"(?<!\d)20\d\d(?!\d)")
_ENDED = re.compile(r"截至\s?20\d\d")  # 「2027财年第一季度报告（截至2026年11月）」：话里写的是 2026
# 「由于上述原因，我们录得溢利」没说原因，「广告营业额（净营业额总额的主要驱动因素）」也没有。
_NO_REASON = re.compile(
    "[由基]于(?:上述|以上|前述)[^，,。]{0,6}|综上所述|驱动因素|as a result of the foregoing"
    "|(?:primarily )?(?:due to|driven by|as a result of) the (?:factors|reasons|items|changes)"
    " (?:described|discussed|noted) above"
    r"|attributable to the (?:in|de)crease \((?:in|de)crease\)", re.I)
# 利润表上的一项：收入、成本、费用、收益、税。现金流、存货、应付款不是；经调整的和原来那个数重一遍。
_ITEM = re.compile(
    r"收入|收益|营业额|销售额|成本|毛利|费用|开支|支出|管理费|亏损|损失|盈利|溢利|利润|减值|税|公允价值|补助"
    r"|\b(?:revenues?|sales|costs?|expenses?|income|loss(?:es)?|earnings|profit|margin|gains?|tax(?:es)?"
    r"|administrative|marketing|development|amortization|impairment|interest|OI&E)\b", re.I)
_NOT_ITEM = re.compile(
    r"现金|应[收付交]|预[收付]|待摊|存货|借款|存款|资本[性开支]|股息|派息|订单|交易[总额]|经调整|非[^，。；]{0,14}准则|市场规模"
    r"|零售总额|出货|交付|每股|综合(?:收益|亏损)|递延(?!所得税费用)|(?<!法)资产(?!减值|处置|报废)|负债(?!的?公允)"
    r"|分部[间之]"
    r"|\b(?:cash|receivables?|payables?|inventor|capital expenditure|dividend|repurchase|adjusted|non-gaap|backlog"
    r"|orders|per (?:\w+ )?share|unpaid|intersegment)", re.I)
_ADJUSTED = re.compile(r"经调整|扣除股[权份]|非[^，。；]{0,14}准则|\bnon-GAAP|\badjusted", re.I)
# 卖了多少的：问收入的只看这些；问利润的不看，一块业务多卖了，多赚没多赚看不出来。
_SALES = re.compile(r"收入|营业额|销售额|收益|\b(?:revenues?|sales)\b", re.I)
_NOT_SALES = re.compile(
    r"成本|费用|开支|毛|利润|溢利|盈利|亏损|税|公允价值|补助|处置|(?<!净)利息收入|(?:其他|投资|融资|外|财务)(?:净)?收[入益]"
    r"|\b(?:costs?|expenses?|income|profit|margin|loss(?:es)?|marketing|gains?)\b", re.I)
_ALL_SALES = re.compile("营业总?收入(?:变动)?")  # 整个公司的，问利润的也看
# 赚进来的、花出去的。一笔钱算赚的还是花的，看它前面最近写着哪一样：「由……的亏损 9,620 万元变为……的收益 10 亿元」。
_OUT = r"成本|费用|开支|支出|税|亏损|损失|减值" \
    r"|\bcosts?(?: of (?:\w+ ){0,5}?(?:goods|products?|sales|revenues?|services)\b)?" \
    r"|\b(?:expenses?|tax(?:es)?|loss(?:es)?|impairment|amortization|marketing|development|administrative)\b"
_IN = r"(?:溢利|利润|收益)[及和或]亏损|收[入益]|营业额|销售额|溢利|利润|盈利|毛利|利得|抵免|[转冲]回" \
    r"|\b(?:income|gains?) and expenses\b" \
    r"|\b(?:revenues?|sales|income|gains?|profit|benefit|earnings)\b"
_WAY = re.compile(rf"(?P<out>{_OUT})|(?P<in>{_IN})", re.I)
# 括号里的是反过来的那一样、怎么写的：「其他收益／（亏损）」「财务费用率为 1.0%（费用为“+”，收益为“-”）」。
_ASIDE = re.compile(r"[（(][^（）()]*+[）)]")
# A 股的利润表，这几行亏了的写负数。「信用减值损失/（转回）」反过来，写负数的是转回来的。
_LOST = re.compile("(?:损失|亏损|减值(?!损失))(?![╱/／]?[（(](?:收[益入]|溢利|利得|[转冲]回))")
# 卖得多，成本也多，说明不了多赚少赚：看毛利；没报毛利的，看成本占收入几成。
_MARGIN = re.compile(r"毛利率?|(?:利润|溢利)率|\bmargin\b", re.I)
_COST = re.compile(
    r"(?:营业|销售|收入)成本|\bcosts? of (?:\w+ ){0,5}?(?:goods|products?|sales|revenues?|services)\b", re.I)
_OF_SALES = re.compile(
    r"占(?:总|净|营业)?(?:收入|营业额|销售额)|percent(?:age)? of (?:total |net )*(?:revenues?|sales)", re.I)
_RATIO_ROW = re.compile(r"(?:率|百分比|比[例重])$|\b(?:margin|percentage|rate)$")
_GROSS = re.compile(r"毛利(?!率)|\bgross profit\b(?! rate| margin| percent)", re.I)
_RATIO = re.compile("(?:费用|开支|成本)率")
_PROFIT = re.compile(r"利润|溢利|盈利|毛利|\b(?:earnings|income|profit)\b", re.I)
_PROFIT_RATE = re.compile(r"(?:毛利|净利|利润|溢利)率|\bgross (?:profit )?(?:margin|rate)\b", re.I)
# 和去年比的。「lower than the U.S. federal statutory rate」是和法定税率比。
_TAX_RATE = re.compile(
    r"^(?!.*(?:法定|\bstatutory\b)).*(?:(?:实际|有效)(?:所得)?税率|\beffective (?:income )?tax rate)", re.I)
# 表下面解释一列是怎么算的：「“Price/mix” refers to the change in net operating revenues caused by factors such as」。
_DEFINED = re.compile(r"(?:refers? to|defined as|calculated|represents? the (?:percent(?:age)? )?change)\b", re.I)
_POINTS = re.compile(r"(\d[\d.]*+)\s?(?:个?百分点|(?:percentage|(?P<basis>basis)) points?)", re.I)
_AS_SHARE = re.compile(rf"(?:\bas an? )?(?:{_OF_SALES.pattern})", re.I)  # 「costs as a percentage of revenues」是花的
# 读者问的是哪一边：「毛利率为什么下降」「存货为什么涨这么多」。「放缓」「变慢」「变化」看不出是哪一边。
_ASKED_UP = re.compile(
    r"上[升涨]|增(?![值持发幅速])|提[升高]|回升|扩大|改善|走[高强]|变[高多大好长]|[拉延]长|涨(?![跌价])|新高")
_ASKED_DOWN = re.compile(
    r"下[降滑跌]|减(?![值持])|降[低了]|回落|缩[小水短]|恶化|走[低弱]|变[低少小差短]|(?<!涨)跌(?!价)|掉了|新低")
_ASKED_PACE = re.compile("增[速幅]|增长率|放[缓慢]|减速")
_OPENING = re.compile(r"\s(?:in|of)\s[a-z\s]{0,40}", re.I)  # 「The decrease in cost of revenues was primarily due to」
_PARTS = re.compile(r"([，；;。]|,(?!\d)|\.\s)")
# 「相比 2025 年同期净利润为 199 亿元」报的还是这个数。
_THEN = re.compile(r"相比|同期|去年|上年|(?<!\d)20\d\d(?!\d)|\bcompared (?:to|with)\b|\bprior[- ]year\b", re.I)
_BY_RATE = re.compile(r"变[动化](?:幅度|比例)?为?\s?([-–−])?\s?\d[\d.]*+\s?[%％]")  # 「同比变动-55.69%」
_EARNED = re.compile(r"(?P<lost>亏损|损失|\bloss(?:es)?\b)|利润|溢利|盈利|收益|\b(?:income|earnings|profit)\b", re.I)
_BY_QUARTER = re.compile(
    r"(?<![首前])[一二三四本止的]季|三个月|\b(?:three (?:and (?:six|nine) )?months|quarter|Q[1-4])\b", re.I)
_BY_LONGER = re.compile(
    r"[六九]个月|[首前]三季|[上下]半年|半年度|中期(?!简明|合并|财务)|全年|年度|(?<!\d)1\s?[-–—~至]\s?(?:[69]|12)月"
    r"|\b(?:six|nine|twelve)[- ]months?\b|\b(?:two|three) quarters\b|\bfiscal (?:year )?20|\bYTD\b", re.I)
# 年报里、四季度和全年一起报的那一份里，「2025 年」是一整年；别的几份里不是。
_BY_YEAR = re.compile(
    r"(?<!\d)20\d\d年(?![第前首上下同初中末底\d]|[一二三四]季)|\b(?:in|for|during) 20\d\d\b", re.I)
_YEARLY = re.compile(r"(?<!半)年度|全年|第四季")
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
_SEGMENT = re.compile(r"\bsegment\s*$|分部\s*$", re.I)
_THING_ENDS = re.compile(r"\s(?:was|were|of|increased|decreased|in|for)\s|[由为较达增减]|同比|按年")
_CALLED = re.compile(r"^.*?[（(][“\"]([^”\"]{2,12})[”\"][)）]")  # 「Research and development (“R&D”) expenses」
_VERB = re.compile(r"\s(?:as an? percent(?:age)? of|(?:in|de)creased|declined|grew|rose|was|were)\b", re.I)
_WHEN = re.compile(
    r"20\d\d|\d+月\d+日|截至|止|[一二三四六九]个月|第[一二三四]季度?|[上下]半年|年度?|同期|本集团|我们|报告期内|[^\w]")
_BEFORE_ELSE = re.compile(r"前(?:利润|溢利|盈利|亏损)|\bbefore\b", re.I)  # 「投资收益前亏损」是合计
_SUM = re.compile(r"[$€¥]?[-(（]?[$€¥]?\d[\d,]*+(?:\.\d+)?+[)）]?")  # 表里的一格是一笔钱
_GROWN = re.compile("增减|变动|增[长幅]")
_SHARE = re.compile("[%％]|百分|占|率")
_DATED = re.compile(r"(20\d\d)(?:年(\d{1,2})月(?:\d{1,2}日)?)?")
# 「2024年（经重列）」「2024年 调整后」和没重列过的「2025年」是同样长的一期。
_RESTATED = re.compile(r"\s*(?:[（(](?:经?重[列述]|restated)[）)]|调整后)?", re.I)
_SO_FAR = "年初至"  # A 股的季报一季一格、年初到现在一格，说为什么变的都是年初到现在的
_NOTED = re.compile(r"[（(]注\s?\d")  # 「-37.68%（注1）」：原因写在表下面的注里
_BEFORE = re.compile("上期|上年|同期|去年|期初|年初(?!至)")
_ELSEWHERE = re.compile(
    r"现金|流动[资性]|财务资源|应[收付]|存货|资本[性开]|股息(?![^›]*›)|市场回顾|市场环境|展望|风险|附注|liquidity"
    r"|cash flow|capital resources|outlook|risk|(?:^|› )notes?\b|non-gaap|critical accounting", re.I)


# 利润表上的一项（小标题的两个数都是 0）、这一期的收入、要一季的还是更长的（_span）→ 公司讲它为什么变的几句，在第几段。
SaidOf = Callable[[Item, float, str], Sequence[tuple[int, str]]]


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


class _Below(NamedTuple):
    """利润表上经营利润、净利润两行，中间夹着让净利润往这一边变得最多的一两行，各和把它加进去的那行合计。"""

    operating: _Held
    between: tuple[tuple[_Held, _Held | None], ...]
    net: _Held

    @property
    def lines(self) -> tuple[tuple[int, str], ...]:
        return tuple((one.at, one.line) for one in (self.operating, *(held for held, _sum in self.between), self.net))


def beside(
    chunks: Sequence[Mapping], total: Told, why: str, *, sales: bool, itself: Callable[[str], bool],
    own: Callable[[str], str], said_of: SaidOf,
) -> tuple[tuple[int, str], ...]:
    """公司报了 total 这个数以后接着摆什么，第几段的哪一句：让它变得最多的几项，公司各怎么说的，照先后排。

    why 是 total 那里讲原因的一句，只说了是哪几项带动的，没有是空的。itself 看一句话报的是不是还是这个数：别处讲了它
    为什么变的（安踏写在「股东应占溢利率上升 3.6 个百分点，主要归因于」），就摆那一句。own 取一句话里报它的那一截。
    sales：问的是收入。said_of 见 SaidOf。"""
    title = chunks[total.at].get("title") or ""
    yearly = _YEARLY.search(title) is not None
    span = _span(total.near, chunks[total.at]["heading"] or "", title, yearly=yearly)
    rows = _Rows(chunks, span)
    whole = _whole(chunks, total, own, rows)
    # 只看讲原因以前的半句：年报写「driven by growth in revenue, partially offset by a … charge in the first quarter」。
    every = [one for one in _whole_company(chunks, told(chunks, rows)) if not _of_before(one, title) and _same(
        span, _span(*(before_why(said) for _at, said in one.said if not row(said)),
                    chunks[one.said[-1][0]]["heading"] or "", yearly=yearly))]
    again = [one for one in every if itself(one.held) or any(itself(said) for _at, said in one.said)]
    first = ((total.at, why),) if why else again[0].said[-1:] if again else ()
    if first and not by_items(first[0][1], chunks if sales else ()):
        return first
    below = None if sales else rows.below(whole)
    between = [] if below is None else [
        *below.lines,
        *(said for both in below.between for said in _said_of_row(*both, below, every, rows, said_of))]
    if below and below.operating.by / whole < _ENOUGH:
        return tuple(dict.fromkeys((*first, *between)))
    others = [one for one in every if one not in again]
    moved = [one for one in others if _is_sales(one.name) == sales]
    most = max((abs(one.by) for one in moved), default=0.0)
    if abs(whole) * 2 >= most:
        moved = [one for one in moved if one.by * whole >= 0]
    if not sales and not any(_GROSS.search(one.name) for one in moved):  # 多卖的钱里，扣掉成本才是多赚的
        moved += [one._replace(by=one.by * rows.margin) for one in rows.all_sales(others) if one.by * whole >= 0]
    kept = _largest(one for one in moved if abs(one.by) >= abs(whole) * _LEAST)
    if whole and not any(one.by * whole > 0 for one in kept):  # 说的都是反着来的，没说清它为什么变
        kept = []
    told_of = sum(abs(one.by) for one in kept)
    if not sales and told_of < abs(whole) * _HALF:
        # 各项费用没说原因，说了的加起来也不到一半：看哪一块多卖了、少卖了。
        sold = [one for one in others if _is_sales(one.name) and one.by * whole > 0 and abs(one.by) >= abs(whole)]
        kept = _largest([*sold, *(kept if told_of >= abs(whole) * _ENOUGH else ())])
    order = {one.said: at for at, one in enumerate(every)}
    most_moved = sorted(kept[:MOST - len(below.between if below else ())], key=lambda one: order[one.said])
    return tuple(dict.fromkeys((*(first if most_moved or not why else ()), *between, *(
        said for one in most_moved for said in one.said))))


def _said_of_row(
    held: _Held, total: _Held | None, below: _Below, every: Sequence[Mover], rows: _Rows, said_of: SaidOf,
) -> Sequence[tuple[int, str]]:
    """公司讲利润表上这一行为什么变的几句。没单独讲它的，看讲把它加进去的那行合计（total）的、讲它上面那个小标题的。"""
    for one in (held, total, rows.under(below.operating, held)):
        if one is None:
            continue
        by = _to_profit(one)
        # 说的就是这一行，或者多了少了的钱一样。
        about = next((each for each in every if each.held == one.line or abs(each.by - by) <= abs(by) * _ALIKE), None)
        item = Item(_plain(row(one.line).label), one.latest, one.latest - one.by, one.at)
        if said := [said for said in about.said if row(said[1]) is None] if about else said_of(
                item, rows.sales[0], rows.span):
            return said
    return ()


def _of_before(one: Mover, title: str) -> bool:
    """说的是更早一年的：拼多多、英特尔的年报里，2025 年比 2024 年、2024 年比 2023 年各讲一遍。title 是财报的标题。"""
    years = {int(year) for _at, said in one.said if not row(said) for year in _YEAR.findall(before_why(said))}
    ended = _ENDED.search(title) or _YEAR.search(title)
    return bool(years and ended) and max(years) < int(ended[0][-4:]) - (len(years) == 1)


def _largest(every: Iterable[Mover]) -> list[Mover]:
    """变得最多的几项，同一项讲了几遍的只要一遍。"""
    kept: dict[str, Mover] = {}
    for one in sorted(every, key=lambda one: -abs(one.by)):
        kept.setdefault(_subject(one.name), one)
    return list(kept.values())[:MOST]


def _whole(chunks: Sequence[Mapping], total: Told, own: Callable[[str], str], rows: _Rows) -> float:
    """整个公司的这个数多了多少。total 那一句没写去年是多少的，看表里报它的那一行。看不出来的是 0。own 见 beside()。"""
    said = topic.around(chunks, total)
    if not ((cells := row(said)) and cells.values):
        if (found := _moved(_own(_plain(own(total.near) or total.near)), 0)) and found[1]:
            return found[1]
    unsure = 0.0
    # 先看 total 就在的那一行：问利润，同一张表里营业利润涨了，净利润跌了。
    for at, wanted in ((total.at, said.__eq__), *((at, own) for at in (total.at, *range(len(chunks))))):
        unit = None
        for line in rows.lines(at):
            if NAME_ROW.fullmatch(line):
                unit = _unit(line) or unit
            elif (cells := row(line)) and cells.values and wanted(line) and (by := _by_row(cells, unit, rows.span)[1]):
                if _unit_of(cells, unit) and by * unsure >= 0:
                    return by
                unsure = unsure or by  # 这张表没写单位，别处写了的更准，方向得一样
    return unsure


class _Rows:
    """财报的表里各行。用得着了才认：多数公司的话里写着金额。"""

    def __init__(self, chunks: Sequence[Mapping], span: str = ""):
        """span：要一季的还是更长的（_span）。"""
        self._chunks = chunks
        self.span = span
        self._read = 0
        self._held: dict[str, _Held] = {}
        self._lines: dict[int, list[str]] = {}

    def lines(self, at: int) -> list[str]:
        """第 at 段的各行。一份财报要翻几遍，排一次就够。"""
        if at not in self._lines:
            self._lines[at] = readable.tidy(self._chunks[at]["body"])
        return self._lines[at]

    @cached_property
    def statement(self) -> dict[str, _Held]:
        """利润表的各行。先写话、最后才附报表的（理想、蔚来），一项变了多少在下面。"""
        run = accounts.statement(list(self._chunks))
        return self._kept(at for at, chunk in enumerate(self._chunks) if any(chunk is one for one in run))

    def _of(self, kind: str) -> list[_Held]:
        return [held for held in self.statement.values() if kind in accounts.kinds(held.line)]

    @cached_property
    def sales(self) -> tuple[float, float]:
        """最近一期一共收入多少，多了多少。"""
        return next(((abs(held.latest), held.by) for held in self._of("收入")), (0.0, 0.0))

    @cached_property
    def margin(self) -> float:
        """收入里扣掉营业成本还剩几成。没写成本的当全是。"""
        costs = [abs(held.latest) for held in self._of("成本")]
        return max(1 - min(costs) / self.sales[0], 0.0) if costs and self.sales[0] else 1.0

    def of_cost(self, by: float) -> float:
        """营业成本占收入的比例变了，让利润多了多少。by 是说的那一项让利润多了多少，和利润表上的营业成本对不上是 0。"""
        cost = min(self._of("成本"), key=lambda one: abs(one.latest), default=None)
        return _beyond(cost, *self.sales) if cost and abs(abs(cost.by) - abs(by)) <= abs(by) * _LEAST else 0.0

    @cached_property
    def taxed(self) -> tuple[_Held, float] | None:
        """利润表上所得税那一行，税率变了让利润多了多少。"""
        tax, before = (next(iter(self._of(kind)), None) for kind in ("税", "税前利润"))
        by = _beyond(tax, before.latest, before.by) if tax and before else 0.0
        return (tax, by) if by else None

    def all_sales(self, every: Sequence[Mover]) -> list[Mover]:
        """说整个公司的收入的那一项，没有是空的。没叫「营业收入」的，看变了多少和利润表上的对不对得上。"""
        return ([one for one in every if _ALL_SALES.fullmatch(one.name)] or [
            one for one in every if _is_sales(one.name) and one.by and (
                abs(one.by - self.sales[1]) <= abs(one.by) * _LEAST)])[:1]

    def below(self, whole: float) -> _Below | None:
        """净利润变了 whole，多半不是经营利润带动的：谷歌这一季经营利润涨了三成，净利润跌了四分之一，亏在手里的股票上。
        别的情形是 None。"""
        every = list(self.statement.values())
        kinds = [accounts.kinds(one.line) for one in every]
        first = next((at for at, kind in enumerate(kinds) if "经营利润" in kind), len(every))
        last = next((at for at in range(first + 1, len(every)) if "利润" in kinds[at]), 0)
        if not last or not whole:
            return None
        operating, net = every[first], every[last]
        if net.by * whole <= 0 or abs(whole - operating.by) < abs(whole - net.by) or (
                net.by - operating.by) / net.by < _HALF:
            return None
        own = [one for one, kind in zip(every[first + 1:last], kinds[first + 1:last], strict=True)
               if not kind - {"税"} and not _BEFORE_ELSE.search(_plain(row(one.line).label))]
        moved = [both for both in _apart(operating, own).items() if _to_profit(both[0]) / whole >= _ENOUGH]
        most = sorted(moved, key=lambda both: -abs(both[0].by))[:_BETWEEN]
        return _Below(operating, tuple(both for both in moved if both in most), net) if most else None

    def under(self, operating: _Held, held: _Held) -> _Held | None:
        """经营利润往下，held 在哪个小标题下面：「其他收入/（费用）：」，没有是 None。"""
        above = None
        for number in range(operating.at, held.at + 1):
            for line in self.lines(number):
                if number == held.at and line == held.line:
                    return above
                if (cells := row(line)) and not cells.values:
                    above = _Held(number, line, 0.0, 0.0)
                elif cells and accounts.kinds(line):  # 「经营利润」「税前利润」：小标题管到这里
                    above = None
        return None

    def heading(self, held: _Held) -> str:
        return self._chunks[held.at]["heading"] or ""

    def above(self, at: int) -> dict[str, _Held]:
        """到第 at 段为止，各行最近一次写着多少。"""
        self._kept((number for number in range(self._read, at + 1)
                    if not _ELSEWHERE.search(self._chunks[number]["heading"] or "")), self._held)
        self._read = max(self._read, at + 1)
        return self._held

    def _kept(self, numbers: Iterable[int], held: dict[str, _Held] | None = None) -> dict[str, _Held]:
        held = {} if held is None else held
        for number in numbers:
            unit = None
            for line in self.lines(number):
                if NAME_ROW.fullmatch(line):
                    unit = _unit(line) or unit
                elif (cells := row(line)) and cells.values and (found := _by_row(cells, unit, self.span))[1]:
                    label = _plain(cells.label).casefold()
                    # 不是钱的不算：「股东应占溢利率」一行写着「16.9；22.0」，没有百分号；同一个名字又有一张表写各占
                    # 几成，「23；21」。
                    if not _RATIO_ROW.search(label) and (
                            label not in held or abs(found[0]) * 50 >= abs(held[label].latest)):
                        held[label] = _Held(number, line, *found)
        return held


def _apart(operating: _Held, below: Sequence[_Held]) -> dict[_Held, _Held | None]:
    """去掉合计：「融资收入」「融资开支」下面又写「融资收入－净额」，「Total non-operating income」。
    {一项: 把它加进去的那行合计，没有是 None}。"""
    kept: dict[_Held, _Held | None] = {}
    run: list[tuple[float, tuple[_Held, ...]]] = [(operating.latest, ())]  # 还没加起来的：多少钱，是哪几项
    for one in below:
        for many in range(2, len(run) + 1):
            if abs(abs(sum(latest for latest, _parts in run[-many:])) - abs(one.latest)) <= abs(one.latest) * 0.001:
                parts = tuple(part for _latest, parts in run[-many:] for part in parts)
                kept |= {part: kept[part] or one for part in parts}
                run[-many:] = [(one.latest, parts)]
                break
        else:
            run.append((one.latest, (one,)))
            kept[one] = None
    return kept


def _to_profit(held: _Held) -> float:
    """表里的一行让利润多了多少。花的钱写成负数的，少了就是多赚。"""
    return held.by if held.latest < 0 else held.by * _way(_plain(row(held.line).label))


def _beyond(spent: _Held, base: float, grown: float) -> float:
    """一项花的钱，跟着 base（收入、税前利润）一起变以外，让利润多了多少。base 这一期是多少，grown 是多了多少。"""
    now, before = abs(spent.latest), abs(spent.latest - spent.by)
    return before * base / (base - grown) - now if base > 0 and base > grown else 0.0


def told(chunks: Sequence[Mapping], rows: _Rows) -> Iterator[Mover]:
    """公司写了变了多少、又写了为什么的各项，按先后。rows 是它的表里各行。"""
    year = year_of(chunks)
    for at, chunk in enumerate(chunks):
        if _ELSEWHERE.search(chunk["heading"] or "") or not topic.CAUSE.search(chunk["body"]):
            continue
        lines = rows.lines(at)
        by_line: dict[int, list[str]] = {}
        for one in readable.units(lines):
            by_line.setdefault(one.line, []).append(one.of(lines))
        unit = None
        for number, line in enumerate(lines):
            if NAME_ROW.fullmatch(line):
                unit = _unit(line) or unit
            elif (cells := row(line)) is None:
                if topic.CAUSE.search(line):
                    for one in _in_words(at, by_line.get(number, ()), rows, year):
                        yield one._replace(said=(*one.said, *_listed(at, one.said[-1][1], lines[number + 1:])))
            elif cells.reasoned and is_item(cells.label) and not _COST.search(cells.label):
                if by := _by_row(cells, unit, rows.span)[1]:
                    yield Mover(cells.label, by * _way(cells.label, cells.values), ((at, line),))


def year_of(chunks: Sequence[Mapping]) -> int:
    """这份财报说的是哪一年，标题上写着的。"""
    return max((int(year) for chunk in chunks[:1] for year in _YEAR.findall(chunk.get("title") or "")), default=0)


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
        # 微软反过来写：「Three Months Ended September 30, 2026 … › Agents and Infra」。沃尔玛一块业务一节：「Results of
        # Operations › Walmart U.S. Segment」。
        if _YEAR.search(part) or _SEGMENT.search(last):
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


def asked_way(text: str) -> int:
    """读者问的是往哪边变：「毛利率为什么下降」是 -1，「存货为什么涨这么多」是 1，没说、两边都说了的是 0。"""
    if _ASKED_PACE.search(text):
        return 0
    return (_ASKED_UP.search(text) is not None) - (_ASKED_DOWN.search(text) is not None)


def way(chunks: Sequence[Mapping], told: Told, forms: Sequence[Sequence[str]]) -> int:
    """told 那一句、表里的那一行说它往哪边变了：多了是 1，少了是 -1，没说、没变、看不出来是 0。forms 是问的几样各有哪些
    叫法。"""
    if (cells := row(topic.around(chunks, told))) and cells.values:
        return _way_in_row(cells, [form.casefold() for each in forms for form in each if form], spent=True) or 0
    return way_in_words(told.near, forms)


def way_in_words(said: str, forms: Sequence[Sequence[str]]) -> int:
    """一句话说它往哪边变了。和上一季比的不算。"""
    said = _plain(said)
    folded = said.casefold()
    at = max((min((found for form in each if (found := folded.find(form.casefold())) >= 0), default=0)
              for each in forms), default=0)
    opens = max(_TURN.finditer(said, 0, at), key=lambda one: one.end(), default=None)
    if opens and _OPENING.fullmatch(said, opens.end(), at):
        return 1 if opens["up"] else -1
    own = _own(said[at:])
    if since_last(own):
        return 0
    if turned := _turned(own):
        return turned
    before = before_why(own)
    if _ON_YEAR.search(before) or len(set(_YEAR.findall(said[:at] + before))) > 1:
        for pattern, number in ((_RATE, lambda one: _float(one[1])), (_MONEY, _amount)):
            if len(found := _numbers(pattern, before)) > 1:
                return _sign_of(_newer(said, before[:found[0].start()], [number(one) for one in found]))
    return 0


def way_of_whole(chunks: Sequence[Mapping], total: Told, own: Callable[[str], str]) -> int:
    """整个公司的收入、利润往哪边变了，亏得多了是 -1。own 取一句话里、一行里报它的那一截，没报的是空的。total 那一句
    没写去年是多少的，看表里报它的那一行。"""
    whole = topic.around(chunks, total)
    if (cells := row(whole)) is None or not cells.values:
        said = _own(_plain(own(total.near)))
        if not since_last(said) and (by := _turned(said) * _earned(_TURN.split(said)[0])):
            return by
        if (found := _moved(said, 0)) and found[1]:
            return _sign_of(found[1])
    for line in chain([whole], (line for chunk in chunks for line in readable.tidy(chunk["body"]))):
        if (cells := row(line)) and cells.values and own(line):
            if (turn := _way_in_row(cells, [_plain(cells.label).casefold()])) is not None:
                # 亏了写成负数的，数大了就是好了。「营业利润（亏损以“-”号填列）」是赚的。
                lost = 1 if any(value.startswith(("-", "(", "（")) for value in cells.values) else _earned(
                    _ASIDE.sub("", cells.label))
                return turn * lost
    return 0


def _earned(name: str) -> int:
    """「净亏损」是 -1，别的是 1。"""
    last = max(_EARNED.finditer(name), key=lambda one: one.end(), default=None)
    return -1 if last and last["lost"] else 1


def _own(said: str) -> str:
    """一句话里接着又报了别的一项的，到那里为止：「净利润同比增长 31.05%，扣非净利润减少 1.5 亿元」。"""
    parts = _PARTS.split(said)  # 奇数的几截是标点
    items = [at for at in range(0, len(parts), 2) if _ITEM.search(parts[at]) or _NOT_ITEM.search(parts[at])]
    other = (at for at in items[1:] if not topic.CAUSE.search(parts[at]) and not _THEN.search(parts[at]))
    return "".join(parts[:next(other, len(parts))])


def _turned(said: str) -> int:
    """从说到它的地方往后，头一个增、减。讲原因的话里的不算，只和上一季比的不算。"""
    explained = False
    for part in _PARTS.split(said)[::2]:
        because = topic.CAUSE.search(part)
        head = part[:because.start()] if because else part
        on_year = _ON_YEAR.search(head) is not None
        if (on_year or not explained and not _ON_LAST.search(head)) and (turn := _TURN.search(head)):
            return 1 if turn["up"] else -1
        if changed := _BY_RATE.search(head):
            return -1 if changed[1] else 1
        explained = explained or because is not None
    return 0


def _way_in_row(cells: Row, forms: Sequence[str], *, spent: bool = False) -> int | None:
    """表里这一行往哪边变了，看不出来的是 None，两边都答得上的是 0。一季的、年初到现在的都有的，看公司讲原因讲的是哪一期
    （_by_row）。forms 在行名里，或者在列名里（「毛利率比上年同期增减 -4.04%」）。spent：整行都是负数的是花出去的钱，
    「(4,643,910)」比「(4,541,891)」多。"""
    here = any(form in _plain(cells.label).casefold() for form in forms)
    if spent and all(_signed(value) <= 0 for value in cells.values if _SUM.fullmatch(value)):
        cells = replace(cells, values=tuple(
            value.strip("-()（）") if _SUM.fullmatch(value) else value for value in cells.values))
    if here:
        # 毛利率这样的，一格是百分之几：「2026 39.3%；2025 36.8%」。
        values = [re.sub(r"\s?[%％]$", "", value) for value in cells.values]
        spans = _spans({name: _signed(value) for name, value in zip(cells.names, values, strict=True)
                        if _SUM.fullmatch(value) and not _GROWN.search(name) and not _SHARE.search(name)})
        if spans:
            return _sign_of(_first_span(spans, _span(*cells.names))[2]) or None
    turns, noted = {}, set()
    for name, value in zip(cells.names, cells.values, strict=True):
        if not _GROWN.search(name) or _ON_LAST.search(name) or not (
                here or any(form in name.casefold() for form in forms)):
            continue
        if turn := _TURN.search(value):
            turns[name] = 1 if turn["up"] else -1
        elif number := re.search(r"([-–−(（▼])?\s?\d", value):
            turns[name] = -1 if number[1] else 1
        if name in turns and _NOTED.search(value):
            noted.add(turns[name])
    if noted:  # 「本报告期 -37.68%（注1）；年初至报告期末 7.25%」：讲了原因的是跌的那一期；两期都讲了的，哪一边都答得上
        return sum(noted)
    if turns:
        return next((turn for name, turn in turns.items() if _SO_FAR in name), next(iter(turns.values())))
    return _sign_of(_by_row(cells, 1.0)[1]) or None if here else None


def _sign_of(by: float) -> int:
    return (by > 0) - (by < 0)


def since_last(said: str, year: int = 0) -> bool:
    """只和上一季比：「环比」；两期在同一年里（「由 2026 年第二季度的……至 2026 年第三季度的」）；跨年挨着的两季
    （「由 2025 年第四季度的……至 2026 年第一季度的」）。year 是这一份财报的那一年：「较 2026 年第二季度有所增加」。"""
    if _ON_LAST.search(said) or _ON_YEAR.search(said):
        return _ON_YEAR.search(said) is None
    periods = set(_PERIOD.findall(said))
    if len({one[0] for one in periods}) == 1:
        return len(periods) > 1 or f"较{year}年" in said
    quarters = sorted(int(at) * 4 + "一二三四".index(quarter) for at, _same, quarter, _month in periods if quarter)
    return len(periods) == len(quarters) == 2 and quarters[1] - quarters[0] == 1


def _why_on_year(before: str, year: int) -> bool:
    """这句的原因说的是和去年比的。「同比增长 5%，环比增长 23%，主要得益于季节性因素」说的是最后那个。"""
    compared = [part for part in re.split("[，,；;]", before) if _ON_LAST.search(part) or _ON_YEAR.search(part)]
    return not since_last(before, year) and not any(since_last(part) for part in compared[-1:])


def _in_words(at: int, sentences: Sequence[str], rows: _Rows, year: int) -> Iterator[Mover]:
    """一段话里的各项：报了变多少的一句起头，到下一项为止，里面头一句讲原因的。rows 是上面的表里的各行。

    一季的、年初到现在的各写一句，原因合着写的（特斯拉「These increases were primarily due to」），两期都是这个原因。"""
    now, also, why = None, [], ""  # 正在说的一项；它的另一期
    clauses = [(said, clause) for said in sentences for clause in _clauses(said)]
    for said, clause in (*clauses, ("", "")):
        plain = _NO_REASON.sub("", _plain(clause))
        because = topic.CAUSE.search(plain)
        before = plain[:because.start()] if because else plain
        found = _moved(before, year)
        if now and not why and not found and _ADJUSTED.search(before) and _MONEY.search(before):
            continue  # 「扣除股权激励费用，经调整研发费用为 17 亿元」夹在中间，说的还是研发费用
        opens, line = ((at, said),), ""
        if not found and (why or not now):
            if held := _in_rows(before, rows, at, year):
                found, line = (before, held[1]), held[0].line
                if not _RATE.search(before):
                    opens = ((held[0].at, line), *opens)
            elif by_share := _by_share(before, rows, year):
                found = before, by_share
        if found or _MONEY.search(before) or not said:  # 换了一项，认不出变了多少的也算
            if why:
                yield from (one._replace(said=tuple(dict.fromkeys((*one.said, (at, why))))) for one in (*also, now))
            new = Mover(*found, opens, line) if found else None
            again = now and new and not why and not because and _subject(now.name) == _subject(new.name)
            now, also, why = new, [*also, now] if again else [], ""
        if not now or why or not because or not _why_on_year(before, year):
            continue
        if _COST.search(now.name):
            share = _cost_share((now.said[-1][1], before))
            effect, also = rows.sales[0] * -share / 100 if share else rows.of_cost(now.by), []
            if not (share and _OF_SALES.search(before)) and effect * now.by <= 0:
                continue
            now = now._replace(by=effect or now.by)
        if found or _CHANGED.search(plain) or len(_RATE.findall(before)) > 1:
            why = said


def _clauses(said: str) -> list[str]:
    """一句话里隔着分号报了几项的，拆开：「收益 297 亿元，增长 16.0%；毛利为 181 亿元，增长 17.1%」。"""
    parts = said.rstrip("； ").split("；")
    return parts if all(map(_MONEY.search, parts)) else [said]


def _moved(said: str, year: int) -> tuple[str, float] | None:
    """这一句报的是哪一项、让利润多了多少。只和上一季比的、说的不是利润表上一项的，是 None。"""
    sums = _numbers(_MONEY, said)
    if not sums or since_last(said, year):
        return None
    name = said[:sums[0].start()]
    if not is_item(name):
        return None
    if len(sums) > 1 and "分别" in said[sums[1].end():] and is_item(said[sums[0].end():sums[1].start()]):
        sums = sums[:1]  # 「营业收入 697 亿元，净利润 46.8 亿元，较 2025 年同期分别下降 10.13% 和 12.31%」
    if by := next((one for one in sums if _BY.search(said, 0, one.start())), None):
        turn = list(_TURN.finditer(said, 0, by.start()))[-1]
        return name, _amount(by) * (1 if turn["up"] else -1) * _way(name)
    if _TWO_SPANS.match(said, sums[0].end()) or _EACH_SPAN.search(name) and "respectively" in said:
        sums = sums[::2]
    amounts = [_amount(one) * _way(said[:one.start()]) * _sign(said, one) for one in sums]
    if len(amounts) > 1:
        return name, _newer(said, name, amounts)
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


def _numbers(pattern: re.Pattern, said: str) -> list[re.Match]:
    """一句话里的几个数，上一季的不要。"""
    return [one for one in pattern.finditer(said) if not _WAS_LAST.search(said, 0, one.start())]


def _newer(said: str, name: str, numbers: Sequence[float]) -> float:
    """写着两期的，最近一期比去年多了多少。「由 A 增至 B」先写旧的。name 是头一个数前面的字。"""
    years = list(dict.fromkeys(_YEAR.findall(said)))[:2]
    older_first = _FROM.search(name) is not None or len(years) > 1 and years == sorted(years)
    new, old = (numbers[1], numbers[0]) if older_first else (
        numbers[0], numbers[-1] if _BOTH.search(said) and len(numbers) > 2 else numbers[1])
    return new - old


def _in_rows(said: str, rows: _Rows, at: int, year: int) -> tuple[_Held, float] | None:
    """没写多少钱的，看上面的表：「iPhone net sales increased during 2026 compared to 2025」，表里有 iPhone 一行。
    说的是毛利率的，按它的收入算差了多少。"""
    if not _CHANGED.search(said) or _MONEY.search(said) or _DEFINED.search(said) or not is_item(said) or since_last(
            said, year):
        return None
    held = _said_of(said, rows.above(at)) or _said_of(said, rows.statement)
    if held is None:  # 「The Company’s effective tax rate for 2024 was higher compared to 2023 due primarily to」
        return rows.taxed if _TAX_RATE.search(said) and _TURN.search(said) else None
    if _MARGIN.search(said):
        if points := _points(said):
            # 「期内溢利率上升 1.0 个百分点」对上的是期内溢利那一行，比例是占收入的几成。
            # 一块业务的（「车辆毛利率」），它的收入有多少不知道，按对上的那一行算，只会少算。
            by = _by_share(said, rows, year) if _PROFIT.search(row(held.line).label) else 0.0
            return held, by or abs(held.latest) * points[1] / 100
        if not _MARGIN.search(rows.heading(held)):
            return None
    turn = _TURN.search(said)
    return held, (held.by if turn is None else abs(held.by) * (1 if turn["up"] else -1)) * _way(said)


def _said_of(said: str, held_in: Mapping[str, _Held]) -> _Held | None:
    """这句话说的是表里的哪一行：最早提到的，一样早的取名字长的。「RL costs and expenses」是一块业务的，不算。"""
    folded = said.casefold()
    found = [(at, -len(label), label) for label in held_in if len(label) > 1 and (at := folded.find(label)) >= 0
             and (not _PLAIN_LABEL.fullmatch(label) or folded.startswith(f"{label}变动"))
             and not (label.isascii() and metric.of_a_part(said, at, at + len(label)))]
    return held_in[min(found)[2]] if found else None


def _by_share(said: str, rows: _Rows, year: int) -> float:
    """没写多少钱、写了占收入几成的，按收入算让利润多了多少：「管理费用率为 4.0%，较同期增加 0.8 个百分点」。"""
    margin = _PROFIT_RATE.search(said)
    if margin and metric.of_a_part(said, *margin.span()) or not (
            margin or _OF_SALES.search(said) or _RATIO.search(said)) or not is_item(said) or since_last(said, year):
        return 0.0
    name, by = _points(said) or ("", 0.0)
    return rows.sales[0] * by / 100 * _way(name)


def _points(said: str) -> tuple[str, float] | None:
    """一个比例叫什么、多了几个百分点：「毛利率由 40.0% 升至 42.0%」「毛利率上升 2.0 个百分点」是 2.0，没写是 None。"""
    points, rates = _POINTS.search(said), list(_RATE.finditer(said))
    if points and (turns := list(_TURN.finditer(said, 0, points.start()))):
        name = said[:min(one.start() for one in (turns[-1], *rates))]
        return name, _float(points[1]) / (100 if points["basis"] else 1) * (1 if turns[-1]["up"] else -1)
    if len(rates) > 1:
        name = said[:rates[0].start()]
        return name, _newer(said, name, [_float(rate[1]) for rate in rates])
    return None


def _way(before: str, values: Sequence[str] = ()) -> int:
    """这一笔是赚的还是花的：1、-1。before 是它前面的字，values 是表格里这一行的各格。"""
    if values and _LOST.search(before) and any(value.startswith(("-", "(", "（")) for value in values):
        return 1
    last = max(_WAY.finditer(_AS_SHARE.sub("", _ASIDE.sub("", before))), key=lambda one: one.end(), default=None)
    return -1 if last and last["out"] else 1


def is_item(name: str) -> bool:
    """说的是利润表上的一项。"""
    return _ITEM.search(name) is not None and not _NOT_ITEM.search(name)


def _is_sales(name: str) -> bool:
    return _SALES.search(name) is not None and not _NOT_SALES.search(name)


def _span(*texts: str, yearly: bool = False) -> str:
    """说的是一季的还是更长的，看先写着哪一样：「半年度利润总额……主要系二季度主力车型处于过渡期」是半年的。自己没写的看
    标题，再看是哪一份财报。yearly：是一份报了全年的（_YEARLY）。"""
    for text in texts:
        found = [(at.start(), span) for span, pattern in (
            ("季", _BY_QUARTER), ("年", _BY_LONGER), *((("年", _BY_YEAR),) if yearly else ()))
                 if (at := pattern.search(text))]
        if found:
            return min(found)[1]
    return ""


def _same(span: str, other: str) -> bool:
    return not span or not other or span == other


def too_long(span: str, *texts: str) -> bool:
    """要一季的，说的是年初到现在的、一整年的。span 见 _span。"""
    return span == "季" and _span(*texts) == "年"


def quarterly(*texts: str) -> bool:
    """写明了是一季的。"""
    return _span(*texts) == "季"


def _subject(name: str) -> str:
    """是哪一项：去掉哪一期、谁的，「2026 年第三季度，直播业务收入为」和「我们的直播业务收入由」是一样的。"""
    kept = _WHEN.sub("", _VERB.split(_CALLED.sub(r"\1", name))[0]).replace("的", "")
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


def _cost_share(sentences: Iterable[str]) -> float:
    """成本占收入的比例多了几个百分点：「占收入百分比由 74.0% 同比减少 6.6 个百分点至 67.4%」是 -6.6。没写两期是 0。"""
    for said in sentences:
        if found := _OF_SALES.search(said):
            said = said[found.start():]
            if len(rates := list(_RATE.finditer(said))) > 1:
                return _newer(said, said[:rates[0].start()], [_float(rate[1]) for rate in rates])
    return 0.0


def _unit(text: str) -> float | None:
    """写着的是元、千元还是百万元，没写是 None。"""
    if many := _IN_MANY.search(text):
        return _UNITS[(many[1] or many[2]).casefold()]
    return 1.0 if _IN_ONES.search(text) else None


def _unit_of(cells: Row, table: float | None) -> float | None:
    """表里这一行的单位：先看行名（「营业收入（元）」），再看列名、表名（table）。列名里的「人民币」「美元」只说是哪种钱。
    都没写的是 None。"""
    of_row = _unit(" ".join(re.findall(r"[（(]([^（）()]*+)[)）]", cells.label)))
    names = " ".join(cells.names)
    of_column = _unit(names) if _IN_MANY.search(names) or not table and "（元）" in names else None
    return of_row or of_column or table


def _spans(sums: Mapping[str, float]) -> list[tuple[str, float, float]]:
    """列名写着日子的，最近一年的每一期（一季的、年初到现在的）叫什么、是多少，比上一年同样长的一期多了多少。"""
    # 按周算的财年，两年的日子差几天、差一个月：「2026年1月31日」「2025年2月1日」。
    dated = [(int(at[1]), int(at[2] or 0), _RESTATED.sub("", _DATED.sub("", name, count=1)), value)
             for name, value in sums.items() if (at := _DATED.search(name))]
    pairs = [(year, rest, value, value - old)
             for year, month, rest, value in dated for before, then, other, old in dated
             if before == year - 1 and other == rest and abs(month - then) <= 1]
    latest = max((pair[0] for pair in pairs), default=0)
    return [pair[1:] for pair in pairs if pair[0] == latest]


def _first_span(spans: Sequence[tuple[str, float, float]], span: str) -> tuple[str, float, float]:
    """几期里要的那一期（_span），没有的是头一期。"""
    return min(spans, key=lambda one: _span(one[0]) != span)


def _signed(value: str) -> float:
    """表里的一格：「(1,234)」是负的。"""
    return (-1 if re.match(r"[$€¥]?[-(（]", value) else 1) * _float(value.strip("-()（）$€¥"))


def _by_row(cells: Row, table: float | None, span: str = "") -> tuple[float, float]:
    """表里这一行：最近一期是多少钱，比上一年同样长的一期多了多少。看不出来的是 0。table 是表名写的单位；span 是要一季的
    还是更长的（_span），一行里两种都有时才看。"""
    names = [name.partition("_")[2] if name.startswith("单位") else name for name in cells.names]
    unit = _unit_of(cells, table) or 1e6  # 没写的多半是百万
    sums = {name: _signed(value) * unit for name, value in zip(names, cells.values, strict=True)
            if _SUM.fullmatch(value) and not _GROWN.search(name) and not _SHARE.search(name)}
    if not sums:
        return 0.0, 0.0
    if spans := _spans(sums):
        return _first_span(spans, span)[1:]
    name, value = next((one for one in sums.items() if _SO_FAR in one[0]), next(iter(sums.items())))
    for other, rate in zip(names, cells.values, strict=True):  # 「本报告期」「本报告期比上年同期增减（%）」
        if other != name and other.startswith(name) and _GROWN.search(other):
            found = re.fullmatch(r"(-?[\d,]+(?:\.\d+)?)\s?[%％]?", rate)
            share = _float(found[1]) / 100 * (-1 if value < 0 else 1) if found else -1.0  # 亏着的，涨的是比去年少亏了
            return value, value - value / (1 + share) if share > -1 else 0.0
    before = next((old for other, old in sums.items() if other != name and _BEFORE.search(other)), None)
    return value, value - before if before is not None and not _BEFORE.search(name) else 0.0
