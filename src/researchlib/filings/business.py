"""财报里讲公司的话：怎么赚钱、对手是谁、凭什么赢、往哪走、有什么风险。

一份年报在报表前面有整节整节的字讲这些：A 股的「经营模式」「核心竞争力分析」「行业格局和趋势」「公司发展战略」
「可能面对的风险」，美股年报的业务介绍。读者问「怎么赚钱」「护城河」，公司写的是「经营模式」「核心竞争力」，按字面找不到，
找到的多半是报表里沾边的一行：问风险，摆出来的是「一般风险准备」（12-25 拿 62 家各问五样量出来的）。所以先照标题找到
专门讲它的那一节，再从里面挑最像在讲它的几句。怎么问、写在哪一节、哪一句在讲，见 subjects。公司的原话一个字不改。

纯文字，不连库、不调模型。
"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from functools import lru_cache
from itertools import takewhile
from typing import NamedTuple

from researchlib import readable
from researchlib.ask_quotes import sentences
from researchlib.filings import metric, row, sentence
from researchlib.filings.glossary import as_filed
from researchlib.filings.subjects import EARNING, RISKS, STRENGTHS, SUBJECTS, Says, Subject, any_of

# 说了等于没说的：「核心竞争力未发生重大变化」「具体可参见 2025 年年度报告」「公司需遵守……的披露要求」。
_STUB = any_of(
    r"(?:未|没有|无)(?:发生)?(?:重大|实质性?|明显|显著)?的?(?:不利)?(?:变化|变动|改变)|需?遵守[^。]{0,60}(?:指引|披露要求)|详见",
    r"(?:可|请)?(?:参见|参阅|参考|查阅)[^。]{0,40}(?:报告|章节?|[一二三四五六七八九十\d]节|附注|内容|部分)|^请参[见阅]",
    # 光列几个名目的：「拥有“品质、品牌、工艺、环境、文化”组成的“五大核心竞争力”。」
    r"(?:[一-鿿]{1,4}、){2,}[一-鿿]{1,4}[”\"]?(?:所?(?:组成|构成)的?|[一二三四五六七八九十]大)[^，。；]{0,16}(?:优势|竞争力)[”\"]?。?$",
    r"^有关[^。]{0,60}(?:请?参[见阅]|载于)|(?:以下|下列|下述)[^，。：]{0,12}(?:优势|战略|策略|因素|措施)[^，。：]{0,70}[。：]$",
    r"无任何(?:其他)?(?:重大投资|未来计划)|不构成[^。]{0,20}(?:承诺|保证)",
    r"\b(?:see|refer to|set forth in|included (?:in|under)|incorporated (?:herein )?by reference)\b[^.]{0,80}"
    r"(?:\b(?:item|part|note|section|report)\b|“|\")",
    r"\bfiscal year (?:is|ends|ending)\b|\b5[23]-week\b|\breportable segments?\b|\bone operating segment\b",
    r"\bincorporated (?:in|under)\b|\bforward-looking\b|\bused (?:herein|in this)\b|\bin this (?:annual )?report\b",
    r"\bpurchase orders?\b")
# 「我们的收入模式主要包括以下元素：」后面没有列着的，等于没说。
_LEADS_TO_NOTHING = re.compile(r"(?:以下|下列|下述|如下)[^，。：:]{0,20}[：:]$")
# 得了什么奖，说的不是凭什么。
_PRIZE = any_of(
    r"荣[获膺]|获评|入选|上榜|跻身|斩获|奖项|大奖|称号|荣誉|百强|500\s?强|信用评级|满意度|(?:绿色|灯塔|示范)工厂",
    r"\bawards?\b|\brecognized (?:as|by)\b|\bnamed (?:one|a|the)\b|\branked\b")
# 「最大的风险」「主要竞争对手」去掉问的那一样，剩下的「最大的」「主要」没有问别的。
_HOW = re.compile(
    r"(?:最(?:大|主要|重要|强|直接|核心|关键)|主要|重要|核心|关键|真正|直接|潜在|目前|现在|当前|未来|今后|到底|究竟)的?(?=\s|$)")
# 问它好不好、拿来比、请人讲讲的，也没有问别的：「护城河有多深」「是不是变浅了」「战略清晰吗」「有什么区别」「讲讲……」。
# 前面空着的是问的那一样；「护城河是物流吗」还问着物流。
_JUDGED = any_of(
    r"(?:有多|多么?|更加?|够不够|不?够|越来越|变得?更?|还|很|太)[深浅宽窄厚薄强弱高低大小好坏稳牢久长]了?(?=[吗呢吧么？?，。\s]|$)",
    r"(?<=\s)(?![是在靠来有和跟比])[\u4e00-\u9fff]{1,4}吗",
    r"[稳坚牢]固|牢靠|持[续久]|长久|区别|差[别距]|差异(?!化)|不同|不一样|[相共]同点|异同|对比|比较|排个?序",
    r"(?:讲讲|说说|聊聊|谈谈|看看|比比)|[讲说聊谈看比]一下|面[临对](?!面)|遇到|碰到|存在")
# 没指明问哪一样，只写了名字，或者拿两样来比：「京东和拼多多有什么区别」「山姆和盒马哪个好」。
_IN_GENERAL = re.compile(
    r"(?:区别|差[别距]|差异(?!化)|不同|不一样|对比|比较|比一比|差在哪[里儿]?|(?:谁|哪[个家])?更?(?:好|强|厉害)|有(?:什么|啥|何)"
    r"|(?:是一?家)?什么样?的?(?=公司)|怎么样|如何|公司|集团|介绍|简介|了解|一下|到底|之间|vs\.?|pk"
    r"|[和与跟比的是在吗呢]|[\s、，,/？?])*+", re.I)
_FIGURES = re.compile(r"\d[\d,.]*+\s?(?:[%％]|亿|万|百万|billion|million|percent)|介乎", re.I)
# 哪一家都有的：说了宏观经济、汇率、政策，还是不知道这家公司怕什么。
_COMMON = any_of(
    r"宏观|经济(?:波动|形势|环境|周期)|汇率|外汇|(?<!毛)(?<!净)利率|政策|法[律规]|合规|不可抗力|自然灾害|舆情|疫情|安全生产",
    r"环[境保]保?护?风险|财务风险|管理风险|人才",
    r"\b(?:macroeconomic|geopolitical|systemic|terroris\w+|governmental|investigations?"
    r"|economic (?:conditions|factors)|(?:exchange|interest) rates?|currency|laws?|regulat\w+"
    r"|compliance|natural disasters|catastroph\w+|pandemics?|epidemics?|climate|sustainability|social and governance"
    r"|cyber\w*|(?:data|information|network) security|privacy|security (?:breach|incident|vulnerabilit)\w*"
    r"|IT systems|information technology|litigation|lawsuits?|legal|proceedings|tax(?:es|ation)?|liabilit(?:y|ies)"
    r"|insurance|intellectual property|patents?|infring\w+|management team|internal controls?|indebtedness"
    r"|(?:key|qualified|highly skilled|talented) (?:\w+ )?(?:personnel|employees?|people|executives|talent)"
    r"|credit ratings?|impairments?|goodwill|acquisitions?)\b")
# 谁付钱、按什么收。公司页「公司自述」挑好的几处（filings.in_their_words）里，拿它认哪一处在讲钱怎么来。
_CHARGES = any_of(
    r"收取|收费(?!限额)|收佣|(?<!承销)佣金|变现|会员费|服务费|使用费|授权费|订阅费|抽成|计[价费]|赚取|先款后货|特许权|实现盈利",
    r"利润的?(?:主要)?来源|收入[^，。；]{0,12}(?:来自|来源|源自)|(?:产生|取得|获得)[^，。；]{0,12}收入",
    r"(?<!业务)(?:销售|出售|卖|供应)给|直[销营]|(?:通过|以|采[用取]|向|由)[^。；]{0,16}(?:经销|批发)|(?:经销|批发)(?:为主|模式|渠道|业务)",
    r"(?<![面方导意])向(?:(?!提供)[^，。；]){1,24}(?:销售|出售)|向(?:我们|本集团|本?公司)支付",
    r"客户(?:主要)?包括|(?:主要客户|客户主要)[为是]|(?:资金|资产)[^，。；]{0,8}来自",
    # 「一年120美元」「年费50美元」说的就是按什么收；「一年赚了100亿元」不是，没到万、亿的才算。
    r"(?<![机社工])会费(?!用)|[年月]费(?![用率])|[每一](?:年|个?月|次)[^，。；]{0,6}?(?<![\d,.])\d[\d,.]*+[美港]?元")
_EARNS = re.compile("盈利|扭亏|亏损|利润|EBITA|变现")
# 问的是赚不赚钱、赚了多少。「服务业务为什么毛利高」不算：讲这块业务里有什么的，沾边。
_ON_MONEY = re.compile("[赚挣亏][^，。？?]{0,4}钱|盈利|扭亏|亏损|^(?!.*(?:为什么|为何|怎么)).*(?:毛利|利润)")
_ON_PRICE = re.compile(
    "(?<![评对])价(?!值)|贵(?![州重金宾公方])|便宜|折扣|打折|促销|[会年月]员?费|成本|费率|(?<![毛净])利率")
_A_FEE = re.compile("收费|收钱|抽成|抽佣")
# 一笔一笔收的钱。公司讲怎么赚钱时写到它，说的就是谁付、付给谁。
_FEES = re.compile(
    "(?:佣金|抽[成佣]|(?:会员|年|月|订阅|服务|手续|加盟|授权|专利|广告|配送|特许权(?:使用)?)费|门票|票价|租金|首付|押金|定金)"
    "(?![用率])")
# 「视频号能不能成为新增长点」问的是视频号，不是公司往哪走。
_BECOMES = re.compile("(?:成为|变成|当成|算是?)[^，。？?]{0,10}增长点")
_CHANGED = any_of(r"同比|环比|增[长加]|下降|减少|上升|提升至|亏损为")
# 哪一家都能这么写的词：「持续深化核心能力建设，不断巩固行业领先地位，实现高质量发展」通篇都是它们，说不出这家怎么做。
_HOLLOW = any_of(
    r"持续|坚持|始终|深化|夯实|筑牢|锚定|赋能|引领|打造|构[建筑]|推动|推进|提[升高]|强化|巩固|优化|完善|聚焦|深耕|致力于?",
    r"加[强快速]|增强|不断|进一步|全面|积极|稳步|坚定|坚守|实现|促进|助力|践行|秉[持承]|驱动|围绕|释放|培育|升级|转型",
    r"落地|锻造|激活|统筹|贯彻|落实|扎实|务实|有序|充分|深度|努力|继续|(?:公司|集团|我们)(?=[^，。]{0,2}[将在持坚])",
    r"高质量|(?:核心)?竞争力|体系|能力|生态|协同|创新|价值|格局|动能|韧性|优势|水平|发展|布局|战略|效[率能]|[质品]质",
    r"质量|一流|卓越|领[先军]|愿景|使命|理念|目标|方向|壁垒|地位|基础|模式|机制|成果|融合|可持续|健康|稳健|长期|未来",
    r"全球|世界|国际|行业|市场|业务|产业|企业|领域|技术|科技|研发|产品|服务|客户|用户|股东|员工|人才|团队|组织|管理",
    r"[运经]营|数[字智]化|智能化|绿色|文化|品牌|影响力|增长|机遇|挑战|先进|强大|优质|高效|核心|关键|重要|独特|显著",
    r"追逐|排名|长久|福祉|持份者")
_HAN = re.compile(r"[\u4e00-\u9fff]")
# 说的是大环境，不是公司怎么做。
_BACKGROUND = re.compile(r"(?:展望|当前|近年来|目前|随着|过去|近期|从[^，。]{2,12}看|20\d\d\s?年)[^公集本我]{0,120}$")
_BESIDES = re.compile(r"(?:others?|in addition|additionally|we also|此外|另外|其[他它]|除此之外)\b", re.I)
# 「京东健康」「网易云音乐」「百度智能云」是它底下的一家，不是它。
_ANOTHER = r"(?!健康|物流|科技|产发|工业|零售|金融|云|智能云|音乐|文学|影业|电子|生物|地产|银行|证券|寿险|产险|人寿)"
_ITSELF = any_of(r"公司|集团|我们|本行", r"\bwe\b|\bour\b|\bthe (?:company|firm)\b")
_NUMBER = r"(?:[（(][一二三四五六七八九十\d]{1,2}[)）]|[一二三四五六七八九十\d]{1,2}[、.．)）](?!\d)|[①-⑳])"
_NUMBERED = re.compile(rf"\s*(?:{_NUMBER}[、.．]?|[A-Z]\.(?=[A-Z]\w))\s*")
# 一条的开头：「1、品牌优势」「（一）宏观经济波动风险」「一是」「• 」。
_POINT = re.compile(
    rf"\s*(?:{_NUMBER}|第?[一二三四五六]是|其[一二三四五六]|[•●■◆◦▪‧·–—-]\s?|首先|其次|再次|最后)")
# 「Competition. We compete with …」「• Facebook. Facebook helps …」：小标题和正文写在一行。
_INLINE = re.compile(
    r"\s*(?:[•●■◆◦▪]\s*)?(?!(?:We|Our|It|Its|This|These|They|In|As|The|There) )"
    r"([A-Z][\w&’'/+-]*(?:〔[^〕]*〕)?(?: [\w&’'/,+-]+(?:〔[^〕]*〕)?){0,5})[.:]\s+(?=[A-Z“\"])")
_NO_TITLE = re.compile(r"[%％▲▼↑↓]|^\W*$")
_NOTE = re.compile(r"〔[^〕]*〕")
# 每一格都写着字的一行表：「6：项目名称 ……；进展或阶段性成果 ……；拟达到目标 ……」。
_WORDY_ROW = re.compile(r"[^：；。]{1,30}：[^：；。\s]{2,14} [^；]+；[^：；。\s]{2,14} ")
SHOWS = 3  # 一条一条列着讲的，最多摆几条
MOST = 1.5 * readable.SHOWN  # 一共摆多长
_LEAST = 12  # 比这还短的一句说不出什么
_TITLE = 40  # 正文里的小标题最长多少字
_CLOSED = "。.：: "  # 茅台年报的小标题也打句号：「2.公司竞争优势。」
_NEAR = 1.5  # 分数差这么多以内的，讲得差不多清楚
# 一句话的汉字里空话（_HOLLOW）过了 _HOLLOW_FROM 的往后排，每多一成扣 _HOLLOWER 的一成；挑出来的几句过了 _TOO_HOLLOW
# 的，等于没答。拿 62 家的战略、长处逐条读过定的：过了一半的，读完不知道这家公司要做什么；四成以下的，都说得出一两件具体
# 的事。
_HOLLOW_FROM, _HOLLOWER, _TOO_HOLLOW, _EMPTY = 0.45, 4.0, 0.5, 0.3
_LINE = 60  # 比这还短的一节，只有一句话
_AT_ONCE, _SOON = 12, 30  # 一处原话是不是在讲它（opens_with）：第几个字以内写到
_REPORTS = re.compile("^截至|分别[达为]")
_THOSE_YEARS = re.compile(r"20\d\d\s?年.*(?:收[入益]|销售额|销量|[五5][大名]|活跃用户)")
_OWN, _ROOMY, _CHAPTER, _ELSEWHERE = 3.0, 1.5, 0.5, 0.0  # 在专门的一节里，在装着好几样的大标题底下，在那几章里


class Said(NamedTuple):
    """一份财报里公司自己讲这一样的话。

    at、lines：先摆哪几句，各在第几段。section：讲它的几段，最像在讲它的在前。kinds：要摆的几样讲了几样。
    answers：摆出来的几句答上了问的那一样：在专门讲它的一节里，或者一句话说全了（subjects.Says 的 whole）；问怎么赚钱，
    只说了做什么的不算（key）；大半是空话的（_HOLLOW）、几条风险哪一家都有的（_COMMON）不算。apart：有专门讲它的一节。
    amount：讲它的几章里一共讲了多少；只在别处带到一句的，是 0。
    """

    at: tuple[int, ...]
    lines: tuple[str, ...]
    section: tuple[int, ...]
    kinds: int
    answers: bool
    apart: bool
    amount: int


class _Line(NamedTuple):
    """财报正文里的一行。path：在哪几层标题下面，正文里的小标题（茅台的「2.公司竞争优势。」）接在后面。"""

    at: int  # 第几段
    path: tuple[str, ...]
    text: str
    title: str  # 这一条的小标题，照它的原样；写在前面几段的，是空的
    item: int  # 第几条：换一节、换一个小标题、「（1）」「一是」开头的一行，都是新的一条
    starts: bool  # 一条的头一行
    opens: bool  # 换一节、换一个小标题以后的头一行
    late: int  # 在这一节的第几段
    more: tuple[str, ...]  # 「主要竞争对手包括：」下面一条条列着的
    whole: bool  # 这一行整个就是一条，不拆成句子


class _Sentence(NamedTuple):
    line: _Line
    text: str
    head: bool  # 一行的头一句
    place: float  # _OWN、_ROOMY、_CHAPTER
    scores: tuple[float, ...]  # subject.says 的每一样，多像在讲它；没讲的是 0 以下

    @property
    def score(self) -> float:
        return max(self.scores)

    @property
    def title(self) -> str:
        return self.line.title if self.head else ""

    @property
    def more(self) -> tuple[str, ...]:
        return self.line.more if self.line.text.endswith(self.text) else ()


def asked(text: str) -> tuple[Subject, ...]:
    """问的是哪几样，照问的先后。text 是公司名已经换成空格的问题。"""
    text = _BECOMES.sub(" ", text)
    found = [(match.start(), subject) for subject in SUBJECTS if (match := subject.asked.search(text))]
    return tuple(subject for _at, subject in sorted(found, key=lambda one: one[0]))


def in_general(text: str) -> bool:
    """没指明问哪一样：只写了名字的，拿几家来比、问有什么区别的。text 是公司名、产品名已经换成空格的问题。"""
    return _IN_GENERAL.fullmatch(text) is not None


def besides(text: str, subjects: Collection[Subject]) -> str:
    """去掉这几样的问法，还问了什么。和 text 一样长。"""
    for one in (*(subject.asked for subject in subjects), _HOW, *([_JUDGED] if subjects else [])):
        text = one.sub(lambda match: " " * len(match[0]), text)
    return text


def mentions(text: str, things: Iterable[Sequence[str]]) -> bool:
    """还问了的几样东西（一样几种叫法）都写到了。没问别的也算。"""
    return all(_writes(text, forms) for forms in things)


def opens_with(text: str, things: Iterable[Sequence[str]]) -> int | None:
    """一处原话是不是在讲这几样东西：是的给最后一样写在第几个字，不是的给 None。

    头 _AT_ONCE 个字里就写到的算；_SOON 个字里才写到的，要写了不止一次。只是顺带数到的不算：苹果「设计、制造和销售
    智能手机、个人电脑、平板电脑、可穿戴设备和配件」，没有在讲可穿戴。一条一条列着的，一条算一处：「• 流媒体服务，主要
    收入来自订阅费和广告」在讲流媒体。
    """
    def told(line: str) -> int | None:
        last = 0
        for forms in things:
            places = [match.start() for match in _written(tuple(forms)).finditer(line)] if any(forms) else []
            if not places or places[0] > (_SOON if len(places) > 1 else _AT_ONCE):
                return None
            last = max(last, places[0])
        return last

    lines = [told(line.lstrip("… ")) for line in text.split("•")]
    return min((at for at in lines if at is not None), default=None)


def adds_up(text: str, things: Collection[Sequence[str]]) -> bool:
    """在数整家公司的各项收入，中间写到了 things 这几样：「总收入为1,824亿美元……信用卡业务循环余额增加」。"""
    return _FIGURES.search(text) is not None and opens_with(text, things) is None


def charges(text: str, things: Collection[Sequence[str]] = ()) -> bool:
    """说的是谁付钱、按什么收（「我们按每次点击费用向客户收费」），那一句没在说涨跌。中文的才认得出。

    things 是还问了的几样东西，一样几种叫法，要在同一句里写到：「可口可乐 浓缩液 怎么赚钱」，讲成品饮料卖给谁、下一句才
    提到浓缩液的不算。
    """
    return any(_CHARGES.search(one) and not _CHANGED.search(one) and mentions(one, things)
               for one in re.split("[。！？]", text))


def on_change(text: str) -> bool:
    """句句说的都是多了少了：「iPhone 净销售额较上年增长，原因是 Pro 机型卖得更好」。这样东西怎么赚钱没说。"""
    return all(map(_CHANGED.search, filter(None, re.split("[。！？]", text))))


def on_money(text: str) -> bool:
    """说到了钱怎么来（charges），或者赚不赚钱：「腾讯云实现规模化盈利，受益于企业AI需求的上升」。中文的才认得出。"""
    return charges(text) or bool(_EARNS.search(text))


def asks_a_fee(said: str) -> bool:
    """「大模型怎么收费」「怎么抽成」：问的就是按什么收，凭什么是它在赚答不上。"""
    return _A_FEE.search(said) is not None


def fee(said: str) -> str:
    """问的是哪一笔钱：「美团的佣金」「迪士尼怎么收特许权使用费」。没问的是空的。"""
    found = _FEES.search(said)
    return found[0] if found else ""


def answers(said: str, things: str, text: str) -> bool:
    """问的是 said 这句话，照 things（几个关键词）找来的 text 这几句，讲不讲问的那一样。

    「淘宝的竞争对手」照「淘宝」找来的，要写到竞争；「高德怎么赚钱」找来的，要说钱怎么来；「可灵能不能赚到钱」，写着收了多少
    也算。只说了它是什么的，答不上。问的是价格（sentence.on_price），找来的又不是照价格、照护城河找的，要写到价钱；「凭什么比别人
    便宜」照「便宜」找来的，答的就是凭什么。「持有多少西方石油」「收购库卡」照那一家找来的，要写明买下、持有。
    """
    if sentence.on_a_deal(said.replace(things, " ")) and not sentence.tells_a_deal(text):
        return False
    wanted = asked(said)
    if sentence.on_price(things):
        wanted = tuple(one for one in wanted if one is not STRENGTHS)
    elif sentence.asks_price(said) and STRENGTHS not in asked(things) and not (
            _ON_PRICE.search(text) or "定价权" in said and "价值" in text):
        return False
    if (left := [one for one in wanted if one not in (EARNING, *asked(things))]) and not any(
            one.asked.search(text) for one in left):
        return False
    if EARNING in wanted:
        return on_money(text)
    return not _ON_MONEY.search(said) or on_money(text) or "收入" in text


def told(
    chunks: Sequence[Mapping], subject: Subject, names: Iterable[str] = (), about: Sequence[Sequence[str]] = (),
) -> Said | None:
    """chunks 是一份财报的各段，names 是这家公司的几种叫法。about 是还问了的几样东西，每样几种叫法（「英伟达 数据中心
    竞争对手」里的数据中心）：只要写到它们的。没讲的是 None。"""
    called = _called(names)
    every = [one for line in _lines(chunks, subject) for one in _sentences(line, subject, called)
             if mentions(line.title + one.text, about)]
    if not every:
        return None
    if subject.listed and (nearest := max(one.place for one in every)) > _CHAPTER:
        best = _several([one for one in every if one.place == nearest], common=subject is RISKS)
    else:
        best = _each(every, subject)
    best.sort(key=every.index)
    shown = list(dict.fromkeys(
        (one.line.at, text) for one in best for text in (one.title, one.text, *one.more) if text))
    order = sorted({one.line.at for one in every}, key=lambda at: -max(one.score for one in every if one.line.at == at))
    return Said(
        tuple(at for at, _text in shown), tuple(text for _at, text in shown), tuple(order),
        sum(any(one.scores[kind] > 0 for one in every if one.place >= _CHAPTER) for kind in range(len(subject.says))),
        _hollow("".join(text for _at, text in shown)) <= _TOO_HOLLOW and not (
            subject is RISKS and all(map(_anyones, best))) and any(
            says.key and score > 0 and (one.place > _CHAPTER or _outright(says, one.text) or (
                bool(about) and charges(one.text, about)))
            for one in best for says, score in zip(subject.says, one.scores, strict=True)),
        any(one.place > _CHAPTER for one in every),
        sum(readable.measure(one.text) for one in every if one.place >= _CHAPTER))


def all_risks(chunk: Mapping) -> bool:
    """是不是年报里单成一章的风险因素：一行一条（sec_select._each_risk）。"""
    return _headings(chunk)[0] == "风险因素"


def _headings(chunk: Mapping) -> list[str]:
    return _NOTE.sub("", chunk["heading"] or "").split(" › ")


def fullest(filings: Sequence[Said | None]) -> int | None:
    """几份财报（新的在前）里挑哪一份：讲得最全的，差不多全的挑最近的。半年报常常只有一句「没有重大变化」。
    整章业务介绍里零零散散提到的，说得再多也不如专门讲它的一节：贝壳的战略写在业绩公告的「业务展望」里。"""
    best = max(((said.kinds, said.apart) for said in filings if said), default=None)
    fits = [(at, said) for at, said in enumerate(filings) if said and (said.kinds, said.apart) == best]
    most = max((said.amount for _at, said in fits), default=0)
    return next((at for at, said in fits if said.amount >= 0.6 * most), None)


def _called(names: Iterable[str]) -> Callable[[str], str]:
    """认句子的时候，公司自己的名字一律换成「公司」：「美的是一家……」就是「公司是一家……」。"""
    known = [re.escape(name) for name in sorted({name for name in names if len(name) > 1}, key=len, reverse=True)]
    latin, others = ("|".join(name for name in known if name.isascii() is kind) for kind in (True, False))
    # 「TSMC Washington」「Disney Store」是它底下的一家，不是它。介绍自己的头一句写全名：「Berkshire Hathaway Inc.
    # (“Berkshire,” “Company” or “Registrant”) is a holding company」。
    kinds = r",? (?:Inc|Corp(?:oration)?|Co(?:mpany)?|Ltd|Limited|Holdings|N\.V|plc|Wholesale Corporation|& Co)\b\.?"
    itself = r" \([^)]*[“\"](?:the )?(?:company|registrant|we|us)\b"
    ours = re.compile(
        rf"\b(?:{latin or '(?!)'})(?:(?: [\w&.-]+){{0,4}}{kinds}(?={itself})"
        rf"|(?:{kinds})?(?![\w-]| (?-i:[A-Z])[a-z]|, LLC))", re.I)
    named = re.compile(rf"(?:{others or '(?!)'}){_ANOTHER}")
    return lambda text: named.sub("公司", ours.sub("the company", text))


def _place(path: Sequence[str], subject: Subject) -> float | None:
    """标题是 path 的一段，离专门讲 subject 的那一节多近。不相干的是 None。"""
    def deepest(pattern: re.Pattern | None) -> int | None:
        return next((at for at in reversed(range(len(path))) if pattern and pattern.search(path[at])), None)

    def apart(names: Iterable[str]) -> bool:  # 底下的小标题写明是讲别的一样的
        return any(other.section.search(name) for name in names for other in SUBJECTS if other is not subject)

    if subject.aside and subject.aside.search(path[-1]):
        return None
    if (at := deepest(subject.section)) is not None and not (subject.mixed and apart(path[at + 1:])):
        return _OWN
    if subject.within and subject.within.search(" › ".join(path)):
        return _OWN
    if (at := deepest(subject.roomy)) is not None and not apart(path[at:]):
        return _ROOMY
    if deepest(subject.chapter) is not None:
        return _CHAPTER
    return None if deepest(subject.elsewhere) is None else _ELSEWHERE


def _lines(chunks: Sequence[Mapping], subject: Subject) -> Iterator[_Line]:
    """讲它的几节里写成句子的各行，照先后。表格的行不要。"""
    before: tuple[str, ...] | None = None
    under: list[tuple[str, str]] = []  # 现在在正文里的哪几层小标题下面：（编号的写法，标题）
    item = 0
    for at, chunk in enumerate(chunks):
        whole = all_risks(chunk)
        if whole and subject is not RISKS:  # 里面也提战略、竞争，说的是怕什么
            continue
        path = tuple(_NUMBERED.sub("", name.strip(), count=1) for name in _headings(chunk))
        if path != before:
            before, under, late, opens = path, [], 0, True
        if _place(path, subject) is None and not under and not any(
                subject.section.search(line[:_TITLE].rstrip(_CLOSED)) for line in chunk["body"].split("\n")):
            continue
        title = ""
        lines = [line for line in readable.tidy(chunk["body"])
                 if not ((cells := row(line)) and cells.values or _WORDY_ROW.match(line))]
        pointed = not whole and (opens or any(map(_POINT.match, lines)))
        for number, text in enumerate(lines):
            after = lines[number + 1] if number + 1 < len(lines) else ""
            if not whole and (found := _titled(text, lines[number - 1] if number else "", after)):
                style, name, rest = found
                level = next((level for level, (other, _name) in enumerate(under) if other == style), len(under))
                under[level:] = [(style, name)]
                title, opens, text = text[:len(text) - len(rest)].strip(), True, rest
                if not rest:
                    continue
            listing = text.rstrip().endswith((":", "："))
            more = takewhile(_POINT.match, lines[number + 1:number + 5]) if listing else ()
            starts = opens or _POINT.match(text) is not None or not pointed
            item += starts
            yield _Line(at, (*path, *(name for _style, name in under)), text, title, item, starts, opens or whole, late,
                        tuple(more), whole)
            opens = False
        late += 1


def _titled(text: str, before: str, after: str) -> tuple[str, str, str] | None:
    """正文里的一行小标题：编号的写法、标题、写在同一行的正文。before、after 是上一行、下一行。

    「3、科学合理安排资金。」这样一条条写完的短句不是标题：前后挨着的也是这样编号的。
    """
    if inline := _INLINE.match(text):
        return "", inline[1], text[inline.end():]
    plain, number = text.strip(), _NUMBERED.match(text)
    if readable.measure(plain) >= _TITLE or plain.endswith(tuple("；;!?！？，,、")) or _NO_TITLE.search(plain) or (
            plain[:1] in "（(" and not number):
        return None
    style = _style(text)
    if plain.endswith(tuple("。.：:")) and (not number or style in (_style(before), _style(after)) or not after):
        return None
    return style, plain[number.end() if number else 0:].rstrip(_CLOSED), ""


def _style(text: str) -> str:
    """「1、」「2、」是同一种编号，「（一）」是另一种。没有编号的是空的。"""
    number = _NUMBERED.match(text)
    return re.sub(r"\d+", "1", re.sub(r"[一二三四五六七八九十]+", "一", number[0])).strip() if number else ""


def _sentences(line: _Line, subject: Subject, called: Callable[[str], str]) -> Iterator[_Sentence]:
    """一行里讲它的几句。说了等于没说的不要。"""
    place, head = _place(line.path, subject), True
    if place is None:
        return
    for text in [line.text] if line.whole else _split(line.text):
        plain = called(as_filed(text))
        if len(text) < _LEAST or _STUB.search(plain) or _PRIZE.search(plain) or (
                subject.aside and subject.aside.search(plain)) or (
                not line.more and _LEADS_TO_NOTHING.search(plain)):
            continue
        scores = _scores(plain, line, subject, place, head and line.opens)
        if max(scores) > 0:
            yield _Sentence(line, text, head, place, scores)
        head = False


def _scores(text: str, line: _Line, subject: Subject, place: float, first: bool) -> tuple[float, ...]:
    """first：一节、一条的头一句。"""
    figures = len(_FIGURES.findall(text))
    minus = min(1.5, 0.1 * line.late) + (readable.measure(text) > readable.SHOWN) + (figures > 1)
    aside = _BACKGROUND.match(text) is not None
    minus += 2 * aside + _HOLLOWER * max(0.0, _hollow(text) - _HOLLOW_FROM)
    out = []
    for says in subject.says:
        strong, weak = (min(2, len({found[0].casefold() for found in pattern.finditer(text)}))
                        for pattern in (says.plainly, says.near))
        titled = says.titled is not None and any(map(says.titled.search, line.path[-2:]))
        # 专门的一节里没有一句明说的：公司介绍自己的头一句，一条条列着讲的每一条的头一句，别的头一句。
        itself = _ITSELF.search(text) is not None
        opening = place == _OWN and (
            titled and not figures and (itself if says.first else first)
            or says.loose and first and (
                not subject.listed or line.whole or line.title or itself and not line.late))
        told = strong or not aside and (opening or weak and (titled or place > _CHAPTER and says.loose))
        listing = (1 + says.names) * bool(line.more)
        whole = 1.5 * (strong > 0 and _outright(says, text))
        out.append(2 * strong + weak + place + 2 * titled + listing + whole - minus if told else -9.0)
    return tuple(out)


def empty(body: str, near: str, *, founding: bool = False) -> bool:
    """从 near 那一句看起的一屏，是不是没什么可看。拿 187 节逐条读过定的：

    - 三成以上是漂亮话的（「技术是我们未来成功的关键」），读完不知道它怎么做；头一句就写着具体的数的除外（「核心饮品食材
      100% 自主生产」）。
    - 只有一句话的；一上来报数的（「截至报告期末，信用卡流通卡 9,745 万张，流通户 7,010 万户」）；一句成句的话都没有，
      只有几行数的（「自产鞋类占总销售数量：某某牌 21.3%」）。
    - founding：招股书里报着那几年占几成的（快手 2021 年「直播收入占总收入 62.2%」），早就变了。
    """
    text = " ".join(readable.tidy(body))
    text = text[max(0, text.find(near)):]
    screen, figure = text[:readable.SHOWN], _FIGURES.search(near)
    dated = founding and any(_FIGURES.search(said) and _THOSE_YEARS.search(said)
                             for said in (screen[start:end] for start, end in sentences(screen)))
    if dated or readable.measure(text) < _LINE or figure and _REPORTS.search(near):
        return True
    if "。" not in screen and len(_FIGURES.findall(screen)) >= 3:
        return True
    return _hollow(screen) > _EMPTY and not (figure and _hollow(near) <= _EMPTY)


def _hollow(text: str) -> float:
    """汉字里有几成是哪一家都能写的词。"""
    han = len(_HAN.findall(text))
    return sum(match.end() - match.start() for match in _HOLLOW.finditer(text)) / han if han else 0.0


def _outright(says: Says, text: str) -> bool:
    return says.whole is not None and says.whole.search(text) is not None


def _split(line: str) -> Iterator[str]:
    for start, end in sentences(line):
        for mark in readable.ENGLISH_END.finditer(line, start, end):
            yield line[start:mark.end()].strip()
            start = mark.end()
        if line[start:end].strip():
            yield line[start:end].strip()


def _each(every: list[_Sentence], subject: Subject) -> list[_Sentence]:
    """要摆的几样，每样挑一句。"""
    chosen: list[_Sentence] = []
    for kind, says in enumerate(subject.says):
        fits = [one for one in every if one.scores[kind] > 0]
        enough = max((one.scores[kind] for one in fits), default=0) - _NEAR
        if any(one.scores[kind] > max(0, enough) for one in chosen):
            continue  # 挑出来的那一句已经讲了：开市客的「仓储门店……靠低价、少品种做出高销量」
        if says.first and fits:
            nearest = max(one.place for one in fits)
            fits = [one for one in fits if one.place == nearest and (one.line.late < 3 or nearest < _OWN)] or fits
        # 一句话两样都讲了的更好。只要一样的（凭什么赢），摆两句。
        best = sorted(fits, key=lambda one: -one.scores[kind] - sum(score > 0 for score in one.scores))
        chosen += [one for one in best[:1 if len(subject.says) > 1 else 2] if one.score > best[0].score - _NEAR]
        # 「Other significant competitors include…」：头号对手写在它前面那一句（可口可乐的百事）。
        before = every.index(best[0]) - 1 if best and _BESIDES.match(best[0].text) else -1
        if before >= 0 and every[before].line.path == best[0].line.path and (
                every[before].scores[kind] > best[0].scores[kind] - _NEAR) and every[before] not in chosen:
            chosen.append(every[before])
    return _within(chosen)


def _several(every: list[_Sentence], *, common: bool) -> list[_Sentence]:
    """一条一条列着讲的，每条摆头一句，挑最像在讲它的几条。common：哪一家都有的那几条（宏观经济、汇率）不摆，除非只剩它们。"""
    if common:  # 讲风险的，头一句常常是背景
        items: dict[int, list[_Sentence]] = {}
        for one in every:
            items.setdefault(one.line.item, []).append(one)
        heads = [max(item, key=lambda one: one.score) for item in items.values()]
        telling = [one for one in heads if not _anyones(one)]
        return _within((telling if len(telling) > 1 else heads)[:SHOWS])
    heads = [one for one in every if one.head and one.line.starts]
    if len(heads) < 2:  # 只有一条，写成一段话的（美团的「2026年公司前景及战略」）：头一句是背景，后面几句才说往哪走
        heads = every
    apart = {as_filed(one.text): one for one in reversed(heads)}  # 顺丰的同一句话在致股东的信里又写了一遍
    best = sorted(apart.values(), key=lambda one: (-one.score, every.index(one)))[:SHOWS]
    return _within(sorted(best, key=every.index))


def _anyones(risk: _Sentence) -> bool:
    """哪一家都有的风险。"""
    return _COMMON.search(as_filed(risk.title + risk.text)) is not None


def _within(chosen: list[_Sentence]) -> list[_Sentence]:
    """一共摆不超过 MOST，头一句总是摆。"""
    kept, size = [], 0
    for one in chosen:
        size += sum(map(readable.measure, (one.title, one.text, *one.more)))
        if kept and size > MOST:
            break
        kept.append(one)
    return kept


def _writes(text: str, forms: Sequence[str]) -> bool:
    return any(forms) and _written(tuple(forms)).search(text) is not None


@lru_cache(maxsize=512)
def _written(forms: tuple[str, ...]) -> re.Pattern[str]:
    """写着这几种叫法里的哪一种。英文的从词头认起（advertis 认得 advertising），三个字母以内的要整个词：aim 不算写到
    AI。"""
    return re.compile("|".join(
        ("(?<![a-z])" if form.isascii() else "") + metric.itself(form)
        + ("(?![a-z])" if form.isascii() and len(form) < 4 else "")
        for form in sorted(filter(None, forms), key=len, reverse=True)), re.I)
