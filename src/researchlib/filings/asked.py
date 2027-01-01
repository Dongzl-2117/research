"""问的是财报这份文件：「腾讯 财报」「苹果年报」「茅台三季报」「分析一下拼多多最近的财报」。

财报正文里不写「财报」「年报」这几个字，按字面、按意思都排不到它，第一页全是作者写的财报点评（12-23 在线上看到的）。
认出来以后直接按公司和报告期去拿：搜索页把这几份列在最前面，请 AI 读的把它读全（retrieval.asked_filings）。
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import NamedTuple

from researchlib import readable
from researchlib.filings import ANNUAL, CALL, PROSPECTUS, RELATIONS, TALK, UPDATE, metric, row, series, title_parts
from researchlib.filings.accounts import TOTALS, Report, figures


def _short(letter: str, number: str) -> str:
    """「Q3」「2026Q3」「3Q26」，「H1」「1H26」。"""
    return rf"(?<![a-z]){letter}{number}(?!\d)|(?<!\d){number}{letter}(?![a-z])"


def _quarter(number: str, before: str = "") -> str:
    """「一季度」「三季报」。「最近一季」「上一季」说的是离现在多远，「近三季」是三个季度，都没说第几季度；「一季报」前面
    写着什么都是。before：前面还不能写哪几个字。"""
    return rf"[{number}]季报|(?<![近新上下这每那去{before}])(?<![近新]的)[{number}]季"


# 财报这份文件的叫法。「财报季」「今年报税」「业绩会」不是。「业绩」前面写着哪一期、刚公布的，和「业绩怎么样」这样问的
# 才算；只写了公司名和「业绩」的，先补成「业绩怎么样」（how_it_went）。
_HOW_IS_IT = (r"业绩(?:现在|目前|到底|究竟)?"
              r"(?:怎么样|怎样|如何|咋样|好吗|好不好|不错吗|还?行吗|还好吗)[\s了啊呢?？!！。]*+$")
_NOUN = re.compile(
    r"财报(?!季)|财务报[告表](?!准则)|(?<![今明去前本])年报(?![税名考])|半?年度报告|半年报|(?<!集)中报(?![道告])|中期报告"
    r"|(?:第?[一二三四1-4])?季(?:报|度报告)|业绩(?:公告|报告|快报)"
    r"|(?:(?<=[季年度期近新次])|(?<=[季年度期近新次]的)|(?<=[公发]布的)|(?<=披露的)|(?<=出炉的)|(?<=刚[出发]的)"
    r"|(?<=[qh][1-4])|(?<=[qh][1-4]\s)|(?<=[1-4][qh]\d\d)|(?<=20\d\d)|(?<=20\d\d\s))业绩(?!会|说明|交流|电话)"
    rf"|(?={_HOW_IS_IT})业绩"
    r"|(?<![a-z\d])(?:10-?[kq]|20-?f|earnings(?! call)|(?:annual|quarterly) reports?)(?![a-z\d])", re.I)
# 财报以外的几种文件（filings.series 的后一项），读者怎么叫。后三种都是管理层当面答的：美股的登电话会的逐字稿，深市公司
# 登「投资者关系活动记录表」。「业绩会超预期吗」不是要看业绩会。
_PAPERS = {kind: re.compile(
    rf"(?:{names})(?:\s?(?:纪要|记录|实录|逐字稿|文字稿|问答(?:环节)?))?(?:里[面头]?|当中|[中上](?![心国概市涨海升调]))?",
    re.I) for kind, names in (
    (PROSPECTUS, r"招股(?:说明)?书|招股(?:文件|章程)|(?<![a-z])prospectus(?![a-z])"),
    (CALL, r"(?:业绩|财报|分析师)?电话会议?|分析师会议?|(?:业绩|财报)(?:会议|发布会)"
           r"|业绩会(?=\W|$|[里上中说讲提问的纪记实逐文])|(?<![a-z])(?:earnings|conference) calls?(?![a-z])"),
    (RELATIONS, r"投资者(?:问答|交流会?|沟通会?|关系(?:活动)?(?:记录表?)?)|业绩(?:说明|交流)会"
                r"|(?:机构)?调研(?=\s?(?:纪要|记录|问答))"),
    (TALK, r"管理层访谈"),
    (UPDATE, r"(?<!业绩)公告"),  # 「业绩公告」是财报
)}
# 财报自己的正文里不写、只有别人才这么叫的几个词。在财报里找原文时不算检索词。
OUTSIDE_WORDS = frozenset(("财报", "年报", "半年报", "中报", "季报"))
_INSIDE = re.compile(r"((?:财|年|中|季)报)(?:里[面头]?|当中|中(?![心国概])|上(?![市涨海升调]))")
_ANNUAL = r"(?<!半)年度|全年|财年业绩|年报（"  # 最后一个是港股年报里讲生意的几章（papers）
# 问题里写的是哪一期 → 标题里怎么写。标题是 notices 按报告期统一写的：港股年中的写「第二季度及中期」，年底的写
# 「第四季度及全年」，财年不跟着自然年走的写「截至2026年9月底的季度」；A 股没有第二、第四季度的报告。
_PERIODS = tuple((re.compile(said, re.I), re.compile(title)) for said, title in (
    (r"半年|中报|中期|" + _short("h", "1"), r"半年|中期"),
    (_quarter("一1首", before="前") + "|" + _short("q", "1"), r"[一首]季度|年3月底的季度"),
    (_quarter("二2") + "|" + _short("q", "2"), r"二季度|年6月底的季度|半年度|中期"),
    (_quarter("三3") + "|" + _short("q", "3"), r"三季度|年9月底的季度"),
    (_quarter("四4") + "|" + _short("q", "4"), r"四季度|年12月底的季度|" + _ANNUAL),
    (r"(?<![半今明去前])年报|(?<!半)年度|全年|10-?k|20-?f|annual|fy", _ANNUAL),
))
_QUARTERLY = re.compile(r"季报|季度(?:报告|业绩)|10-?q|quarterly", re.I)
_ANNUAL_TITLE = re.compile(_ANNUAL)
# 标题写的是哪一年到第几季度。公告的标题打头是哪天登的，不算。
_TITLED = re.compile(r"(20\d\d)年(?:第?([首一二三四])季度|(中期|半年度)|(?:全年|年度))")
_YEAR = re.compile(
    r"(?<![\d近去这前])(?:20)?(\d\d)\s*(?:财年|年|(?=[qh][1-4]))|(?<!\d)20(\d\d)(?!\d)|(?<=[1-4][qh])(\d\d)(?!\d)"
    r"|(?<=fy)(\d\d)(?!\d)", re.I)
_FISCAL = re.compile(r"(?<!\d)(?:20)?\d\d\s?财年|\bfy\s?(?:20)?\d\d(?!\d)", re.I)
_MONTH = re.compile(r"(?<!\d)(1[0-2]|[1-9])\s?月")
_RELATIVE = {"今年": 0, "去年": -1, "前年": -2}
# 一季报最早四月中才登，五月前说「今年」的，要的是最近那一份：过了元旦问「今年赚了多少」，报着今年的数的一份都还没有。
_FIRST_REPORTS = 5
# 刚登出来的，就是最近的那一份：「拼多多刚发的财报」「美团刚公布的业绩」。
_JUST = r"刚刚?(?:[发公]布|披露|发(?![展现生力货行])|出(?:[来炉]|(?![现生海口货])))了?"
_LATEST = re.compile(rf"最新|最近|近期|latest|{_JUST}|上一?个?财?季|{_HOW_IS_IT}", re.I)
_SEVERAL = re.compile(r"历年|历次|每年|逐年|[这近去](?:[几两三四五]|\d{1,2})\s?个?[年份期季场次]|所有|全部|以来")
# 「一年赚多少」「每年卖多少辆」「年收入」要的是整年的数。「一年前」「第一年」「一年比一年」「今年收入」不是。
_A_YEAR = re.compile(
    r"(?:(?:过去|最近|[近上])的?|每)?(?<![第头哪有某这那比又十\d])一整?年(?![\d前来级期比又一四]|内(?!容))(?:下来)?|每年"
    r"|(?<![^\W的])年(?=[总净毛]?(?:收入|营收|营业额|销售额|经营|利|盈利|销量|产量|产能|分红|[赚挣亏入卖销]))")
# 除了公司名、期间和上面那些叫法，只剩这些的，要的就是文件本身。
_FILLER = re.compile(
    r"第?[一二三四1-4]季度?|[上这那近首前每][一二两几三四五1-5]?个?[年份期季篇次]度?|[近去]?[几两三四五\d]{1,2}个?[年季]度?"
    rf"|{_JUST}|最新|最近|近期|目前|过去|历[年次]|逐年|所有|全部|以来|[上下]半年|半年度?|年度|全年|季度|中期|截至|\d{{1,2}}月底?|的|了|和|与|及"
    r"|原[文件版]|全文|正文|官方|公布|发布|披露|公告|报告|看看|[看找查]|我[要想]|帮我|请|在哪里?|链接|地址|下载|pdf|latest|(?<![a-z])fy(?![a-z])"
    r"|(?<!\S)(?:[这那该]家?)?公司(?![债法治章])|"  # 「苹果公司财报」「美团这家公司的财报」：公司名已经换成空格了
    + _short("[qh]", "[1-4]"), re.I)
# 再去掉这些就什么都不剩的，问的是整份财报讲了什么，没问里面具体哪一块。
_AT_LARGE = re.compile(
    r"分析|解读|总结|概括|梳理|整理|归纳|介绍|点评|评价|一下|什么|哪些|哪里|怎么|怎样|如何|咋|好不好|不错|好(?=吗)|还?行(?=吗)"
    r"|[要重亮看]点|核心|主要|关键|重要"
    r"|内容(?!成本|支出|开支|投入|投资|收入)|信息|情况|数据|表现|变化|不同|区别|差别|对比|比较|值得|注意|关注|留意|地方|问题|简单|详细|具体|全面|大概|结合|文章|作者"
    r"|[讲说写读懂啥样最给把从到这那个份你我他它们是没吗呢吧啊里]|有(?!息)|(?<![长短定预分周])期")


# 只问这几样的，要的也是这一期的总数。
_TOTALS = re.compile(TOTALS.pattern + r"|同比|环比|增[长速]|涨跌|多少", re.I)
# 「收入为什么变」「利润怎么少了这么多」：问的是总数怎么变的。
_MOVED = re.compile(r"为(?:何|啥)?|原因|变动?|上升|回升|下[降滑跌]|增加|减少|[涨跌升降增减多少高低快慢了么]")
_CLAUSES = re.compile(r"[，,。；;？?！!]")
# 「财报后为什么大跌」问的是那几天的事，不是要看这份文件。
_AROUND_IT = re.compile(r"(?:财报|[年中季]报|业绩)(?:发布|公布|披露|出来)?[之以]?[前后]")

# 「白酒年报」「各家三季报」「科技巨头财报」：写在「年报」前面的是一类公司，不是哪一家。「毛利率提高的三季报」也不是。
_A_KIND = re.compile(
    r".*(?:企业|行业|板块|个股|概念股|厂商|平台|巨头|龙头|大厂|[车酒药险乳房国央民外]企|率|利润|收入|费用|成本)|[一二两三几各每多哪这那]家"
    r"|[美港]股|a股|中概股?|白酒|啤酒|饮料|食品|乳业|餐饮|茶饮|奶茶|咖啡|消费|零售|超市|服装|运动|体育|用品|品牌|奢侈品|美妆|化妆品|珠宝"
    r"|家电|手机|智能|汽车|新能源车?|电动车?|造车|新势力|电池|锂电池?|光伏|风电|储能|煤炭|石油|电力|银行|保险|券商|房?地产|物业"
    r"|物流|快递|航空|酒店|旅游|医药|创新药|cxo|医疗|器械|电商|互联网|科技|软件|saas|云计算?|芯片|半导体|存储|大?模型|ai|人工智能"
    r"|算力|游戏|视频|社交|广告|传媒|教育|运营商|通信|制造业?|工业|机器人|军工|同行|友商|对手|竞争|头部|上市|国内|国外|海外|国产|中国"
    r"|美国|全球|外资|优秀|优质|传统|老牌|大型|其他|别的|七姐妹|[好坏差大小老新]"
    r"|提[高升]|上升|下[降滑]|增[长加]|减少|改善|恶化", re.I)

_NOT_A_NAME = re.compile(r"[不很更最较够太还挺]\s*$")  # 「不理想的财报」
_ENDS = " 的?？!！。"


@dataclass(frozen=True)
class Asked:
    """bare：除了哪一期和财报的叫法，没说别的，要的就是这份文件。every：这样搜、又没说要最近的，对得上的几份都列。
    whole：问的是整份讲了什么，没问里面具体哪一块。
    totals：先要看这一期收了多少、赚了多少。整份讲了什么、收入和利润为什么变，还有「财报讲了什么，毛利率为什么变」这样一句里
    有一半问整份的，都是。several：要的是好几年、好几期。around：说的是出财报前后的事。
    part：问的是里面哪一块，和问题一样长，别的字换成空格。longer：要的是一整年、半年的，不是其中一个季度的。
    month：说了截至哪个月的（「截至2026年6月底的季度」「2026年9月季报」），没说的是 0。latest：要最近那一份。
    fiscal：说的是哪个财年（「2026财年」）。"""

    periods: tuple[re.Pattern, ...] = ()
    years: frozenset[int] = field(default_factory=frozenset)
    bare: bool = False
    every: bool = False
    whole: bool = False
    totals: bool = False
    several: bool = False
    around: bool = False
    part: str = ""
    longer: bool = False
    month: int = 0
    latest: bool = False
    fiscal: bool = False

    @property
    def dated(self) -> bool:
        """说了是哪一期、哪一年的。"""
        return bool(self.periods or self.years)

    @property
    def timely(self) -> bool:
        """问的是某一个时候的事：说了哪一年、第几季度、上半年，或者最近一期。光说「年报」是在说哪一种文件。"""
        return not self.several and bool(
            self.latest or self.years or any(period.pattern not in ("", "季度", _ANNUAL) for period in self.periods))

    def fits(self, title: str) -> bool:
        parts = title_parts(title)
        # 开市客截至 2026 年 11 月的那一季是「2027财年第一季度」，问「2026财年」的不要它。打头的是财年。
        if parts is None:
            return False
        of = period(title)  # 「安踏体育公告（2026年1月20日，2025年第四季度及全年……）」说的是 2025 年
        if self.years and not self.years.intersection((of[0],) if of else parts[1][:1] if self.fiscal else parts[1]):
            return False
        return not self.periods or any(pattern.search(title) for pattern in self.periods)

    def one(self, filings: Sequence[tuple[str, date]]) -> int | None:
        """打开哪一份：filings 是这家公司的几份（标题, 报告期最后一天），新的在前；交回第几份。

        没说哪一期的（「腾讯财报」）、要好几期的、那一年有好几份又没说哪一份的（「腾讯 2024」），是 None。说了第几季度、
        年报，没说哪一年的，是最近的那一份。
        """
        fits = [place for place, (_title, end) in enumerate(filings)
                if end.month == self.month and (not self.years or end.year in self.years)]
        if not fits:
            fits = [place for place, (title, _end) in enumerate(filings) if self.fits(title)]
            if self.periods and self.years:
                # 标题上有两个年份的，打头的要对得上：苹果截至 2025 年底的那一季是「2026财年第一季度」。
                fits = [place for place in fits if self.years.intersection(title_parts(filings[place][0])[1][:1])]
            elif self.every and not self.periods and (not self.years or len(fits) > 1):
                return None
        if self.several or not fits:
            return None
        # 同一期发过两份的（第四季度业绩公告和年报）：说的是哪个季度，打开写着季度的；说的是年报、中报，打开另一份。
        same = [place for place in fits if filings[place][1] == filings[fits[0]][1]]
        return next((place for place in same if ("季度" in filings[place][0]) != self.longer), same[0])

    def reading(self, articles: Iterable[dict], most: int) -> list[dict]:
        """对得上的这几份（新的在前）里，请 AI 读哪几份：最近那一份；写了年份、要好几期的多读几份。

        一共最多 most 份，问到几家公司的平分。
        """
        queues: dict[str, list[dict]] = {}
        for article in articles:
            queues.setdefault(title_parts(article["title"])[0], []).append(article)
        each = max(1, most // max(1, len(queues)))
        return [article for queue in queues.values() for article in self._of_one(queue)[:each]][:most]

    def _of_one(self, articles: list[dict]) -> list[dict]:
        if not (self.several or self.years):
            return articles[:1]
        if self.periods:
            return articles
        # 年报写了全年，它前面那几期不用再读。比年报新的，要好几年的只读最近一期，写了今年的都读。
        annual = [place for place, article in enumerate(articles) if yearly(article["title"])]
        newer = articles[:annual[0]] if annual else articles
        return (newer[:1] if self.several and annual else newer) + [articles[place] for place in annual]


def by_year(text: str) -> list[tuple[int, int]]:
    """问一整年的数的（「一年赚多少」），「一年」写在哪几处。text 是公司名已经换成空格的问题。"""
    return [found.span() for found in _A_YEAR.finditer(text)]


def apart(text: str) -> str:
    """「财报里营销服务收入怎么样」：「里」和后面的话断开，不然切出来的是「里营」。"""
    return _INSIDE.sub(r"\1 ", text)


def asked(text: str, today: date) -> Asked | None:
    """text 是公司名已经换成空格的问题。没提到财报的是 None。"""
    if not _NOUN.search(text):
        return None
    periods = tuple(title for said, title in _PERIODS if said.search(text))
    if not periods and _QUARTERLY.search(text):
        periods = (re.compile("季度"),)
    elif not periods and "季" in text:
        periods = (re.compile(""),)  # 「最近几个季度的财报」：哪一期都算，一期一期读
    years = {2000 + int(next(filter(None, match.groups()))) for match in _YEAR.finditer(text)}
    unreported = "今年" in text and today.month < _FIRST_REPORTS
    years |= {today.year + back for word, back in _RELATIVE.items() if word in text and (back or not unreported)}
    rest = _besides(text)
    bare = not re.search(r"\w", rest)
    part = _whole(rest, _blank(_AT_LARGE, rest))
    named = _blank(_TOTALS, part)
    whole = not re.search(r"\w", named)
    latest = unreported or _LATEST.search(text) is not None
    several = len(years) > 1 or _SEVERAL.search(text) is not None
    return Asked(
        periods, frozenset(years), bare=bare, every=bare and not latest and (several or by_name(text)), whole=whole,
        latest=latest, several=several, fiscal=_FISCAL.search(text) is not None,
        totals=whole or not re.search(r"\w", _blank(_MOVED, named)) or any(
            not re.search(r"\w", _blank(_TOTALS, _blank(_AT_LARGE, _besides(clause))))
            for clause in _CLAUSES.split(text) if _NOUN.search(clause)),
        around=_AROUND_IT.search(text) is not None, part=part,
        longer="季" not in text and not any(said.search(text) for said, _title in _PERIODS[1:-1])
        and (bool(years) or any(said.search(text) for said, _title in (_PERIODS[0], _PERIODS[-1]))),
        month=int(found[1]) if (found := _MONTH.search(text)) else 0)


class Paper(NamedTuple):
    """点名要看的是财报以外的哪一种文件（「美团招股书」「英伟达电话会 毛利率」）。"""

    kind: str  # PROSPECTUS 这些
    name: str  # 问题里怎么叫它的
    asked: Asked  # 要哪一年的、问里面哪一块，和问财报的一样认


def paper(text: str, today: date) -> Paper | None:
    """text 是公司名已经换成空格的问题。没点名要哪一种的是 None。"""
    for kind, names in _PAPERS.items():
        if name := names.search(text):
            return Paper(kind, name[0], asked(names.sub(lambda said: "财报".ljust(len(said[0])), text), today))
    return None


def _besides(text: str) -> str:
    """去掉哪一年、哪一期、财报的叫法，和「最近」「看看」这些，还问了什么。"""
    rest = _blank(_YEAR, _blank(_NOUN, text))
    for word in _RELATIVE:
        rest = rest.replace(word, " " * len(word))
    return _whole(rest, _blank(_FILLER, rest))


def _whole(text: str, left: str) -> str:
    """left 是 text 去掉一些字以后剩下的。指标的名字还原成整个的：「股份酬金」里的「份」、「所有者权益」里的「所有」、
    「研究及开发费用」里的「及」不是能省的字。"""
    for name in metric.spans(text):
        left = left[:name.start] + text[name] + left[name.stop:]
    return left


# 「怎么样」「怎么看」问的是情况，数也是答案，不算。
_WHY = re.compile(
    r"为什么|为何|为啥|原因|怎么(?![样看])|如何(?!看)|[靠凭]的?是?什么|\bwhy\b|\bhow\b(?! (?:much|many)\b)", re.I)


def asks_why(text: str) -> bool:
    """问的是为什么、怎么做到的，光给几行数不算答上。"""
    return _WHY.search(text) is not None


def period(title: str) -> tuple[int, int] | None:
    """标题说的是哪一年到第几季度：「2026年中期业绩公告」是 (2026, 2)，「2025年年度报告」是 (2025, 4)。

    没写的是 None，写财年的也是。"""
    if (found := _TITLED.search(title)) is None:
        return None
    return int(found[1]), max(1, "首一二三四".index(found[2])) if found[2] else 2 if found[3] else 4


# 财报还没出，先登一份说赚多了还是赚少了的公告。
_TOLD_EARLY = re.compile(r"盈利预|盈[喜警]|业绩预")


def up_to_now(articles: Sequence[dict], said: str, found: Asked) -> list[dict]:
    """财报，和财报里还没有的那一季公司自己登的公告。articles 新的在前，said 是公司名换成空格的问题。

    港股一年可以只出两份财报，泡泡玛特、安踏一三季度另登一份卖得怎么样：「泡泡玛特三季度业绩」「泡泡玛特最近业绩」要的
    就是它。后来的财报出了，前面几季的公告不用再看。那一季有财报的（A 股另登一份分产品、分渠道的），跟在那份财报后面，
    问整份的不看。
    """
    read = [(article, *series(article["title"]), period(article["title"])) for article in articles]
    beside: dict[tuple, list[dict]] = {(company, of): [] for _article, company, kind, of in read if not kind}
    out, reported = [], set()
    for article, company, kind, of in read:
        if not kind:
            reported.add(company)
            out.append(((company, of), article))
        elif _stands_in(article["title"], said, found):
            if (company, of) in beside:
                beside[company, of].append(article)
            elif company not in reported:
                out.append(((company, of), article))
    return [one for which, article in out for one in (article, *(() if found.whole else beside.pop(which, ())))]


def _stands_in(title: str, said: str, found: Asked) -> bool:
    """这份公告能不能当成一份业绩看：写着哪一季的，说赚多赚少的。

    只问里面一块的，讲了就算。问整份的，没说哪一季、点名要财报的（「泡泡玛特最近的财报」），要的是财报；写卖得怎么样的只写比
    去年多了几成，不提利润，问赚了多少的不看它。
    """
    early = _TOLD_EARLY.search(title) is not None
    if not early and period(title) is None or not found.whole:
        return early or period(title) is not None
    earned = any("利" in total[0] for total in TOTALS.finditer(said))
    return (early or not earned) and bool(found.periods or not by_name(said))


def yearly(title: str) -> bool:
    """标题说的是一整年的那一份：年报、全年业绩公告。「某某公告（……，2025年全年盈利预告）」只有几行，不是。"""
    return _ANNUAL_TITLE.search(title) is not None and (series(title) or ("", ""))[1] in ("", ANNUAL)


def mentioned(text: str) -> bool:
    """写没写到财报这份文件。"""
    return _NOUN.search(text) is not None


def by_name(text: str) -> bool:
    """点名要看这份文件的。「腾讯Q3业绩」「美团业绩怎么样」问的是做得怎么样，最近那一份摆一段就够了，再往下看作者怎么说。"""
    return any(noun[0] != "业绩" for noun in _NOUN.finditer(text))


def whose(text: str, words: Sequence[str]) -> str:
    """写着财报、可是公司表里一家都没认出来的，紧挨在「年报」前面的那个名字：「分析一下申洲国际最近的年报」里是「申洲国际」。

    words 是切好的检索词，按先后。说的是一类公司的（「白酒年报」）、前面没写谁的（「三季报 毛利率」），是空的。
    """
    noun = _NOUN.search(text)
    head = _blank(_FILLER, _blank(_YEAR, text[:noun.start()])).lower() if noun else ""
    start = end = len(head)
    run: list[str] = []
    for word in reversed([word.lower() for word in words]):
        at = head.rfind(word, 0, start)
        between = head[at + len(word):start]
        if at < 0:
            continue
        if between.strip() if not run else between:
            break
        end, start = end if run else at + len(word), at
        run.append(re.sub(r"(?<=.)(?:公司|集团)$", "", word))
    return "" if all(_A_KIND.fullmatch(word) for word in run) else text[start:end].removesuffix("公司")


def spelled_out(
    text: str, known: Iterable[tuple[int, int]], companies: Iterable[Sequence[str]], others: Iterable[Sequence[str]],
) -> str:
    """紧挨在「财报」前面的简称，换成公司的全名：「理想最近的财报」「宁德招股书」。没有的照旧。

    平时不认这样的简称，「理想」多半说的不是车（docs/mentions.md）。跟着「财报」的，又只有一家公司的名字这样开头，
    说的就是它。known 是已经认出来的公司写在哪（起、止）；companies 是公司表里每家的几个名字，全名在最前；others 是
    表外的公司，也是一家几个名字：「中信」还有中信银行、中信建投，说不准是谁。
    """
    masked = text
    for start, end in known:
        masked = masked[:start] + " " * (end - start) + masked[end:]
    nouns = [found.start() for names in (_NOUN, *_PAPERS.values()) if (found := names.search(masked))]
    head = masked[:min(nouns, default=0)]
    for word in _RELATIVE:
        head = head.replace(word, " " * len(word))
    head = _blank(_FILLER, _blank(_YEAR, head)).rstrip()
    companies = list(companies)
    for size in range(4, 1, -1):
        at, short = len(head) - size, head[-size:]
        if at < 0 or not re.fullmatch(r"[\u4e00-\u9fff]+", short) or _NOT_A_NAME.search(head[:at]):
            continue
        mine = [names for names in companies if any(short in name for name in names)]
        if len(mine) != 1 or not mine[0][0].startswith(short) or _A_KIND.fullmatch(short):
            continue
        full = mine[0][0]
        if not any(short in name for names in others if not {short, full}.intersection(names) for name in names):
            return text[:at] + full + text[len(head):]
    return text


def how_it_went(text: str, known: Iterable[tuple[int, int]]) -> str:
    """「腾讯业绩」问的是最近一期做得怎么样，补成「腾讯业绩怎么样」。known 是公司名写在哪（起、止）。"""
    rest = text[max((end for _start, end in known), default=0):]
    return f"{text.rstrip(_ENDS)}怎么样" if rest != text and rest.strip(_ENDS) == "业绩" else text


def _blank(pattern: re.Pattern, text: str) -> str:
    return pattern.sub(lambda match: " " * len(match[0]), text)


# 公告里报了数的一句：「录得中单位数的负增长」「同比下降45%-50%」「共计6,099个」「亏损约233亿元」。
_REPORTED = re.compile(r"[单双]位数|\d\s?(?:[%％倍家间个户]|[百千]?[万亿])")
_LONGER = re.compile("上半年|全年|年度")
_NEWS = 3


def news(chunks: Sequence[Mapping], *, longer: bool = False) -> Report:
    """公司登的一份公告（各段按先后）先给读者看哪里：头几句报了数的，安踏一个牌子一句。一句都没有的，从头看起。
    longer：问的是上半年、全年的，先看说这个的。"""
    told = [(number, said) for number, chunk in enumerate(chunks) for said in _sentences(chunk["body"])
            if _REPORTED.search(said)]
    told = ([one for one in told if longer and _LONGER.search(one[1])] or told)[:_NEWS]
    return Report(tuple(dict.fromkeys(number for number, _said in told)) or (0,), tuple(said for _number, said in told))


def _sentences(body: str) -> list[str]:
    lines = readable.tidy(body)
    return [unit.of(lines) for unit in readable.units(lines)]


def opening(chunks: Sequence[Mapping], *, longer: bool = False) -> Report:
    """一份财报（各段按先后）先给读者看哪里：公司自己报收入和利润的那几行（longer 是要一整年、半年的）。没认出来的，
    从头一段写着几行数的看起；再往前是董事会保证内容真实、公布业绩的套话。"""
    if found := figures(chunks, longer=longer):
        return found[0]
    for number, chunk in enumerate(chunks):
        if sum(1 for line in chunk["body"].split("\n") if (cells := row(line)) and cells.values) >= 3:
            return Report((number,), ())
    return Report((0,), ())
