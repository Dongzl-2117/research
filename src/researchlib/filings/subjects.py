"""读者要懂一家公司会问的几样东西：怎么赚钱、对手是谁、凭什么赢、往哪走、有什么风险。

每一样写明三件事：读者怎么问，公司把它写在哪一节（标题怎么写），哪一句明明白白在讲它。怎么照着去财报里挑，见 business。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import NamedTuple


def any_of(*said: str) -> re.Pattern:
    return re.compile("|".join(said), re.I)


class Says(NamedTuple):
    """要摆的一样（做的是什么、怎么收钱），怎么认出讲它的那一句。

    plainly：明明白白讲它的。near：沾边的。titled：标题写着这个的一节，讲的就是它。first：公司介绍自己总在开头，在前几段里
    挑。loose：在专门的一节里，沾边的也算。names：要的是点了名的，「主要竞争对手包括：」下面一条条列着的最好。
    whole：一句话说全了的：说整个公司的，好过「乳品收入大部分来自 fairlife」；说「我们的竞争优势在于……」的，好过顺口带到
    一句。key：没有它，等于没答：问怎么赚钱，只说了做什么。
    """

    plainly: re.Pattern
    near: re.Pattern
    titled: re.Pattern | None = None
    first: bool = False
    loose: bool = False
    names: bool = False
    whole: re.Pattern | None = None
    key: bool = True


@dataclass(frozen=True)
class Subject:
    """读者要懂一家公司会问的一样东西。

    asked：怎么问的。
    section：公司专门讲它的一节，标题怎么写。
    roomy：装着好几样的大标题（「公司未来发展的展望」），底下写明是讲别的一样的小节不算；mixed 说 section 也是这样的。
    within：标题连起来是这样的，也是专门讲它的（美股年报业务介绍开头的「Overview」，别的章里也有叫这个的）。
    chapter：专门的一节都没有，到这几章里找明明白白讲它的那一句，再没有到 elsewhere 里找。
    aside：沾边、其实在说别的。
    listed：公司一条一条列着讲的，摆几条，每条摆头一句。
    lasting：上市时候说的多半还作数。只有怎么赚钱是：对手、战略、风险要看现在怎么说，招股书里的「我们的优势」多半是自夸。
    """

    name: str
    asked: re.Pattern
    section: re.Pattern
    says: tuple[Says, ...]
    roomy: re.Pattern | None = None
    chapter: re.Pattern | None = None
    elsewhere: re.Pattern | None = None
    within: re.Pattern | None = None
    aside: re.Pattern | None = None
    mixed: bool = False
    listed: bool = False
    lasting: bool = False


# —— 怎么赚钱 ——

# 做的是什么。
_DOES = Says(
    any_of(
        r"主要从事|(?:主要|主营)业务(?:为|是|包括|涵盖)|(?:公司|集团)是(?:一家|全球|中国|亚洲|国内|世界|以|集)",
        # 港股年报的写法：「我们是中国领先的……」「公司为中国领先的体育品牌企业之一」「我们经营线上零售……业务」。
        r"(?:公司|集团|我们)(?:是(?:一家|全球|中国|亚洲|世界)|为一家|(?:是|为)[^，。；]{0,14}领先)"
        r"|^本?(?:公司|集团|我们)为(?!.{0,4}全球|.{0,4}中国)[^，。；]{2,40}提供"
        r"|(?:公司|集团|我们)(?:主要)?经营[^，。；]{2,30}业务|[透通]过[^，。；]{0,10}(?:附属|子)公司[^，。；]{0,20}(?:经营|从事)"
        r"|(?:^|[，。；])本?(?:公司|集团|我们)(?:主要)?(?:设计|开发|研发|生产|制造)、",
        r"\bwe (?:design|manufactur|operate (?!as|and report)|sell|purchase|provide|develop|serve|offer"
        r"|(?:seek|aim) to be)\b",
        r"\bwe are (?:focused on|(?:a|an|the|one of)\b(?! party| reporting))|\bprincipal business\b",
        r"^(?:[^,]{0,40}, |(?:\w+ ){0,3})the (?:company|firm)\b.{0,160}?\s(?:designs|manufactures|operates|sells"
        r"|provides|offers|develops|owns|is (?:now |currently )?(?:a|an|the|one of)\b(?! subsidiary| party))"),
    any_of(r"专注于|致力于|提供|聚焦|研发|生产|销售", r"\bheadquarter"),
    any_of(r"主要业务|主营业务|从事的业务"), first=True, key=False)
# 「收入主要源自香港及英国进行的业务」说的是在哪里，不是怎么收钱。
_NOT_WHERE = (
    r"(?![^，。；]{0,6}(?:中国|内地|大陆|境内|国内|香港|海外|境外)[^，。；]{0,12}(?:业务|市场|地区|客户)(?:$|[，。；]))")
# 怎么收钱。
_EARNS = Says(
    any_of(
        r"(?:经营|盈利|商业|销售)模式(?:主要)?(?:为|是|包括|由)|(?:通过|透过|依靠|[靠以])[^。；]{2,80}实现盈利",
        r"(?:^|[，。；])本?(?:公司|集团|我们|本行)[^，。；]{0,40}赚取",
        r"收入(?:主要|基本|均|的?绝?大?(?:部分|多数))*(?:来自|来源于|源自)" + _NOT_WHERE,
        r"(?:主要|大部分)的?收入来源|收入来源(?:，?即|为|是|包括)|从供[应货]商[^，。；]{0,16}，?(?:然后|再|并)(?:直接)?销售",
        r"\b(?:revenues?|sales|income|fees)\b[^.;]{0,40}\b(?:(?:is|are|was|were)\b[^.;]{0,30}"
        r"\b(?:derived|generated|earned)\b|comes? from\b)",
        r"\b(?:we|our [\w ]{1,40}|the company|[A-Z][\w]+(?: [A-Z]\w+){0,2})(?: \w+){0,2} (?:generate|derive|earn)s?\b"
        r"[^.;]{0,80}\b(?:revenues?|income|fees|sales)\b",
        r"\bbased on the concept\b|\bmak(?:e|ing) money|\bprimary sources? of (?:revenue|income)\b",
        r"\brevenues?\b.{0,30}\bby (?:selling|offering|providing|delivering)"),
    any_of(
        r"模式|向[^，。]{2,20}收取|通过[^，。]{2,40}(?:销售|收取|获得|实现)|以[^，。]{2,20}为(?:主|核心)|大部分|多数",
        r"\b(?:enables? us to|business model|moneti[sz]|subscriptions?|commissions?|advertis|primar|principally|mainly"
        r"|substantially|majority)"),
    any_of(r"(?:经营|盈利|商业|业务)模式"),
    whole=any_of(
        # 「就存量房业务而言，我们的收入来自……」「公共云服务：我们的收入来自……」说的是其中一块。
        r"^(?:(?!而言|：).)*?(?:公司|集团|我们|本行)(?:(?:[在于][^，。；]{2,12})?的?(?:总|营业|净)?收入"
        r"(?:主要|基本|均|的?绝?大?(?:部分|多数))*(?:来自|来源于|源自)" + _NOT_WHERE + r"|[^，。；]{0,10}收入来源)",
        r"(?:经营|盈利|商业)模式|实现盈利",
        r"\b(?:our|its|the company.s) (?:(?:net|total|operating|consolidated) ){0,2}(?:revenues?|sales)\b",
        r"\bwe (?:\w+ ){0,2}(?:generate|derive|earn)s? (?:(?:the|a) (?:\w+ )?majority of |substantially all (?:of )?"
        r"|most of )?(?:our )?(?:(?:net|total|operating) ){0,2}revenues?\b",
        r"\bgenerates? (?:(?:net|total|operating) )*revenues? by\b|\bprimary sources? of (?:revenue|income)\b"))
EARNING = Subject(
    "生意",
    asked=any_of(
        r"(?:商业|生意|盈利|赢利|经营|业务|赚钱|收费|运营)模式",
        r"(?:为什么|为何|怎么|怎样|如何|[靠凭]的?是?(?:什么|啥)|从?哪[里儿]?)(?:[就还]|能|会|可以|[这那]么|来)*[赚挣]钱",
        r"[赚挣]的?是?(?:谁|哪[里儿些]?|什么|啥)的?钱",
        r"(?:怎么|怎样|如何|[按靠]什么)[^，。；？?的]{0,6}?(?:收费|收钱|抽成|抽佣)",
        r"[靠凭](?:谁|什么|啥)(?:吃饭|过日子|过活|养活)",
        r"主营业务(?!收入|成本|毛利|利润|税金)|主要业务(?!收入|成本)|主业",
        r"业务(?:介绍|概况|概览|概要|构成|是什么)|(?:有|是)?(?:哪些|什么|啥)业务",
        r"是?(?:[做干]|搞)(?:什么|啥)(?:生意|业务)?的?|(?:是?什么|啥)生意|生意(?:怎么样|如何|好不好)?(?=\s*$)",
        r"\bbusiness models?\b|\bhow\b.{0,40}\b(?:make|makes|earn|earns)\b.{0,10}\bmoney\b"),
    section=any_of(
        r"(?:经营|盈利|商业)模式|^业务模式|公司业务概要|从事的业务|^业务(?:概览|概况)$",
        r"主要业务|主营业务(?!分析|收入|成本|构成|分[行产地]|无关)",
        r"\bbusiness model|how we (?:make|generate|earn)"),
    says=(_DOES, _EARNS),
    chapter=any_of(r"^业务(?:介绍)?$|^业务(?:回顾|综述)|(?:公司|企业)简介|一般(?:资料|信息)|基本信息|^经营$"),
    elsewhere=any_of(r"行业回顾|管理层讨论"),
    within=any_of(
        r"^业务(?:介绍)?(?: › (?:general|(?:company |business )?overview|company background|about us|(?:our )?business"
        r"|our (?:company|businesses|platforms?)|the company|introduction"
        r"|概[览述况]|(?:公司|业务)(?:概[览述况]|简介|介绍)|我们的(?:公司|业务|平台|服务)))?$"),
    aside=any_of(
        r"(?:采购|生产|研发|管理|组织)模式(?!.{0,6}盈利)",
        r"业务(?:为|是)投资控股。?$|是一家(?:投资)?控股公司[^，；]{0,24}$|其[他它]业务的?收入",  # 等于没说
        r"\blimited number of\b|\b10% or more\b|\b(?:the|this) (?:discussion|section|process)\b",
        r"\brevenues? (?:increased|decreased)\b|\bthe (?:rest|remainder) of\b",
        r"\b(?:benefits|employees?|workforce|talent|offices|currenc\w+)\b"),
    mixed=True,
    lasting=True,
)

# —— 对手是谁 ——

_NAMES_RIVALS = Says(
    any_of(
        r"竞争(?:对手|者)(?:主要|包括|有|为|是|如)|(?:主要|头部|龙头)的?(?:企业|对手|竞争者|厂商|品牌)(?:有|是|为|包括|如)",
        r"包括[^，。]{2,60}等(?:企业|公司|品牌|平台)|竞争(?:主要)?来自|来自[^。；]{2,60}的(?:激烈)?竞争",
        # 「我们与阿里云、火山引擎、华为及金山云就云产品展开竞争」
        r"(?:^|[，。；：])本?(?:公司|集团|我们)[^，。；]{0,12}与(?!该等|这些|上述|彼等|[^，。；（]{0,10}对手)"
        r"[^。；]{2,90}竞争(?!力|优势|对手|者)",
        # 「中国的互联网公司（例如阿里巴巴、腾讯、字节跳动及小米）」
        r"(?:公司|企业|平台|厂商|品牌|供应商|运营商|零售商|车企)[（，](?:例如|譬如|如|包括)",
        r"\bcompetitors?\b[^.;]{0,60}\b(?:include|range|such as)\b|\bprimary competitors?\b",
        r"\bare among our\b[^.;]{0,60}\bcompetitors",
        # 「better able to compete with us」说的是别人。
        r"\bcompete[sd]? (?:\w+ ){0,3}(?:with|against)\b(?! us\b)",
        r"\bcompetition\b[^.;]{0,60}\b(?:from|includes|comes)\b"),
    # 后一个是点了名的：「…, including adidas, Anta, ASICS」。
    any_of(r"竞争对手|同行|头部", r"(?:例如|如|包括|与)[^，。；、]{2,22}(?:、[^，。；、]{2,16}){1,6}",
           r"\b(?:such as|includ(?:e|ing))\b", r"(?:,(?: and| or)? (?-i:[A-Z])[^,.;]{1,40}){2}"),
    names=True)
_HOW_FIERCE = Says(
    any_of(
        r"竞争(?:激烈|加剧|日[趋益]|格局|态势|十分|充分|压力)|充分竞争|激烈的?(?:市场)?竞争|集中度|市占率|马太|寡头",
        r"(?:市场|行业)(?:占有率|份额)|行业(?:地位|第)|连续[^，。]{1,16}年|排名(?:全球|全国|行业|中国)?第",
        # 只说一句「highly competitive」「increasingly intense」的，等于没说。
        r"\bprincipal (?:competitive factors|bas[ei]s of competition)|\bintense\b(?!\.)",
        r"\b(?:highly|intensely) competitive"
        r"(?=,| (?:and (?:is |are )?)?(?:characterized|based|with|because|due|consists)\b)",
        r"\bcompete[sd]? [^.;]{0,40}\b(?:on the basis|based on)"),
    any_of(r"竞争|格局|龙头|领导者|第一|领先", r"\bcompet"), loose=True, key=False)
RIVALS = Subject(
    "对手",
    asked=any_of(
        r"(?<!不怕)竞争(?!力|优势|壁垒)(?:对手|格局|情况|状况|环境|态势|激烈[吗不]?|压力|关系|者)?|对手|同行",
        r"行业(?:地位|格局|位置|龙头)|市场地位",
        r"\bcompet(?:itors?|ition)\b"),
    section=any_of(
        r"(?<!核心)竞争(?!力|优势)[^，。]{0,12}$|行业格局|(?:行业|市场)地位(?:$|[与和及])",
        r"\bcompet(?!itive (?:strength|advantage))"),
    says=(_NAMES_RIVALS, _HOW_FIERCE),
    chapter=any_of(r"^业务(?:介绍)?$|行业(?:发展)?情况"),
    aside=any_of(r"应对措施：|^公司(?:将|持续|加速|积极|不断)"),
)

# —— 凭什么赢 ——

_WINS = Says(
    any_of(
        r"(?:竞争|核心|独特|显著|领先|规模|品牌|成本|技术|先发|渠道)的?优势|壁垒|护城河|核心竞争力",
        r"不可复制|难以(?:复制|模仿|替代)",
        r"\bcompetitive(?:ly)? (?:advantage|strength|position|differentiat)|\bdifferentiat(?:e|es|ed|or|ors|ion)\b",
        r"\bcompete (?:effectively|favorably|on the basis)|\bprincipal competitive factors|\bbarriers? to entry",
        # 开市客：「enable us to operate profitably at significantly lower gross margins than most other retailers」
        r"\b(?:lower|higher|better|faster|cheaper|more \w+) [^.;]{0,90}\bthan (?:most |many |any )?"
        r"(?:other|elsewhere|competitors)",
        r"\bwe believe (?:that )?(?:our|we|the)\b[^.;]{0,120}\b(?:advantage|strength|unique|enable|allow|better|attract"
        r"|loyal|leader)"),
    any_of(r"优势|领先|独特|唯一|最大|第一", r"\b(?:advantage|unique|we believe|leading|largest|strengths?|factors)\b"),
    loose=True,
    whole=any_of(
        r"(?:公司|集团|我们)[^。；]{0,30}(?:优势|竞争力)，?(?:主要)?(?:在于|包括|来自|体现在)",
        r"\b(?:our|its|the company.s) (?:\w+ )?competitive (?:strengths?|advantages?) (?:include|are|is)\b",
        r"\bcompetitive advantage\b(?=[.;]| (?:over|in)\b)|\bdifferentiates? us from\b",
        # 开市客：「enable us to operate profitably at significantly lower gross margins than most other retailers」
        r"\benables? us to\b[^.;]{0,120}\bthan most\b"))
STRENGTHS = Subject(
    "长处",
    asked=any_of(
        r"护城河|壁垒|竞争(?:优势|力)|核心(?:竞争力|优势)|差异化|优势|长处|强项",
        r"凭什么(?:[能会]?(?:赢|领先|胜出))?|为什么(?:[能会这那]|么|一直)*(?:赢|领先|强|厉害|成功|火(?![锅箭])|不怕竞争)",
        # 问为什么赚钱，要答的是两样：钱怎么来，凭什么一直是它在赚。
        r"为(?:什么|何)(?:能|会|可以|[这那]么|一直|[就还])*[赚挣]钱(?!.{0,3}难)",
        r"(?:为什么)?(?:没有?人(?:能|可以)?[追赶比]得?[上过]|(?:很?难以?|不可)被?(?:替代|取代|换掉))",
        r"(?:难|不)[以容易好]*(?:复制|模仿|抄)",
        r"\bmoats?\b|\bcompetitive (?:strengths?|advantages?)\b"),
    section=any_of(
        r"核心竞争力(?:$|分析|概述)|竞争优势[^，。]{0,8}$|护城河|^.{0,8}优势$",
        r"\bcompetitive (?:strength|advantage)|\bstrengths$"),
    says=(_WINS,),
    chapter=any_of(r"^业务(?:介绍)?$"),
    aside=any_of(r"\b(?:compensation|careers?|workforce|inclusive)\b"),
    listed=True,
)

# —— 往哪走 ——

_HEADS_FOR = Says(
    any_of(
        r"(?:公司|集团|我们|本行)[^，。]{0,20}(?:将|坚持|聚焦|围绕|致力|推进|锚定)",
        r"战略(?:是|为|目标|定位|方向|规划|愿景)|(?:经营|发展)(?:目标|计划)",
        r"\b(?:our|the company.s|its) (?:[\w-]+ ){0,3}(?:strateg\w+|priorit\w+|goals?|objectives?)\b",
        r"\bwe (?:intend|plan|aim|seek|strive) to\b"),
    any_of(
        r"战略|聚焦|致力于|目标|计划|推进|将(?:继续|持续|坚持|进一步|重点)",
        r"\b(?:strateg|focus|priorit|objective|goal|we (?:will|continue|expect))"),
    loose=True,
    # 说的是以后，好过「新周期下，分众已实现……」。「2022年，我们将百度地图并入……」的「将」是「把」。
    whole=any_of(
        r"(?:未来|展望|下一步|今后|下半年|“十五五”|20\d\d\s?年)[^。；]{0,30}(?:公司|集团|我们|本行)[^。；]{0,4}"
        r"(?:计划|将(?:继续|持续|进一步|始终|加[快大强]|围绕|聚焦|推[进动]|重点|坚[持定守]|锚定|以|通过|全面|努力|深化))"))
STRATEGY = Subject(
    "战略",
    asked=any_of(
        r"(?:(?:发展|经营|公司|集团|长期|总体|整体|未来)的?)*战略(?!投资|合作|配售|入股|[性客])|策略",
        r"(?:经营|发展|未来|下一步|接下来|业务|明年|今年|长期|公司)的?(?:计划|规划|打算|目标|重点|方向|布局)",
        r"未来(?:怎么[走办]|往哪|发展|的?增长点?)|增长点|往哪[里儿]?走|(?:下一步|接下来)(?:怎么[走办]|[做干]什么)?",
        r"(?<!\S)(?:规划|打算)(?!\S)|\bstrateg(?:y|ies)\b"),
    section=any_of(
        r"(?:发展|公司|集团|总体|长期)战略|[和及与]战略$|战略(?:规划|目标|定位|方向|举措|重点|愿景|实施)",
        r"(?:经营|发展|工作)计划",
        r"\bstrateg(?!ic (?:investment|partner|transaction))|\bpriorities\b"),
    says=(_HEADS_FOR,),
    roomy=any_of(r"未来(?:展望|发展)|业务展望|前景|展望|战略$", r"\boutlook\b"),
    chapter=any_of(r"^业务(?:介绍)?$"),
    aside=any_of(
        r"回购|派[息发]|股息|分红|碳(?:中和|排放|达峰)|公益|社会责任",
        r"预计[^。]{0,60}(?:增长|下降|减少|提升)[^。]{0,12}\d",
        r"\b(?:repurchase|dividends?|carbon|sustainab\w+|organizational changes|benefits)\b",
        r"\b(?:talent|recruit\w*|employees?|employment|workforce|human capital)\b"),
    mixed=True, listed=True,
)

# —— 有什么风险 ——

_FEARS = Says(
    any_of(
        r"(?:面临|存在|可能|如果|若)[^，。；]{0,40}(?:风险|不确定|影响|下降|下滑|损失|不及|丧失|淘汰)|不利影响",
        r"\b(?:could|may|might)\b[^.;]{0,80}\b(?:adverse|harm|negativ|impair|reduce|disrupt|materially)"),
    any_of(r"风险|可能(?:会)?(?:导致|影响|面临)", r"\b(?:risks?|could|may|adverse)"),
    loose=True)
RISKS = Subject(
    "风险",
    asked=any_of(
        r"风险(?!准备|加权|管理|投资|敞口|评级|报酬|拨备|资产|偏好|溢价|调整|资本)(?:因素|点|提示)?",
        r"隐患|不确定性|威胁|挑战|最大的(?:问题|困难|麻烦)|最?(?:怕|担心|担忧)的?是?(?:什么|啥)",
        r"\brisks?(?: factors)?\b(?! premium)"),
    section=any_of(
        r"面[对临]的?(?:主要)?风险|主要风险|^风险$|风险(?:因素|提示|及不[确明][定朗])",
        # 「信用风险」「利率风险」是报表附注里讲金融工具的，在讲风险的那一章底下的才算。
        r"(?<!信用)(?<!流动性)(?<!市场)(?<!利率)(?<!汇率)(?<!外汇)(?<!价格)(?<!工具)(?<!资本)(?<!资金)风险$",
        r"\brisk factors"),
    says=(_FEARS,),
    # 公司怎么应对，说的不是怕什么。
    aside=any_of(
        r"(?:识别|规避|防范|降低|化解|抵御)[^。；]{0,40}风险",
        r"(?:强化|加强|完善|健全|提升)[^。；]{0,12}风险[^。；]{0,4}(?:控|管理|意识|预警)|风险(?:甚|极|较|很)?低"),
    listed=True,
)

SUBJECTS = (EARNING, RIVALS, STRENGTHS, STRATEGY, RISKS)
