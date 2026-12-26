"""问的是财报里的哪一块（「茅台年报 直销」「腾讯财报里营销服务收入怎么样」）：公司自己在哪一段、哪一句讲它。

同一个词一份财报里写几十处。按检索的分挑，先摆出来的是附注里写着这几个词的折旧表、页脚的注（12-23 在正式库上看到的）。
要的是讲它这一期怎么样、为什么的那一句：拿它打头，写着数、和去年比的变化、原因。A 股的常常只有一张表，那就是它那一行。

纯文字，不连库、不调模型。
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import replace
from itertools import accumulate
from pathlib import Path
from typing import NamedTuple

from researchlib import readable
from researchlib.ask_quotes import squash
from researchlib.filings import CALL, NAME_ROW, RELATIONS, TALK, Row, metric, name_above, payout, row, series
from researchlib.filings.accounts import TOTALS, figures, item, rows
from researchlib.filings.regions import place

# 农夫山泉、泡泡玛特的利润表上，收入叫「收益」。同一份里「其他收益」「全面收益」说的还是别的，只认这几种写法。
_AS_GAINS = re.compile(r"^收益(?:总额)?(?:[（(][^）)]*+[）)])?：|整体收益", re.M)
_GAINS = ("录得收益", "总收益", "整体收益", "中国收益", "的收益", "销售收益", "分部收益", "年 收益")
# 读者的叫法和财报里的叫法。同一样东西，港股、A 股、美股写得也不一样。
_SAME = (
    ("库存", "存货"), ("分红", "派息", "股息", "股利"), ("回购", "购回"), ("开支", "支出", "费用"), ("营收", "收入"),
    ("利润", "溢利", "盈利", "亏损", "减亏", "EBITA"), ("利润率", "溢利率"),
    ("海外", "境外", "国外", "国际市场", "国际业务", "国际电商", "国际分部", "亚太", "美洲", "欧洲"),
    ("电商", "电子商务", "电子商贸"), ("员工", "雇员"), ("二手房", "存量房"), ("中国", "大中华"),
    ("净息差", "净利息收益率"), ("门店", "零售点", "销售点", "专卖店"),
    ("包装水", "包装饮用水", "瓶装水"), ("茶饮料", "即饮茶", "茶类饮料"),
    ("用户", "活跃账户"), ("充电站", "超充站"),
    ("云", "云业务", "云服务", "云计算", "智能云", "阿里云", "百度云", "腾讯云"),
    ("月活", "月活跃", "月均活跃用户"), ("日活", "日活跃", "日均活跃用户"), ("labubu", "the monsters", "拉布布"),
    ("亚玛芬", "amer sports"), ("官司", "诉讼"), ("换电站", "换电"), ("技术服务", "技术研发服务"),
    ("原奶", "原料奶", "生鲜乳"), ("资管", "资产管理"), ("投行", "投资银行"), ("加油站", "汽油"),
    ("销量", "销售量"), ("产量", "生产量"),
    ("佣金", "抽成", "抽佣"), ("广告", "营销服务"), ("流水", "零售金额"),
    ("机票", "交通票务"), ("酒店", "住宿预订"), ("跟团游", "旅游度假"), ("空调", "暖通方案", "空气能源解决方案"),
    ("占比", "比重", "占收入", "占总收入", "占营业收入", "占总收益", "占营收", "占集团", "占本集团", "占公司"),
)
# 问「卖了多少辆」找的是交付量（plain），比亚迪只写销量。问销量的，写着销量的那一句先摆，不找交付量。
_ALSO = {"交付量": ("销量", "销售量"), "出货量": ("销量", "销售量")}
# 美股的财报是英文，配了中文的只有常用的科目和指标，一段里头一次写到的那一处（glossary）。读者常问的，照英文也找。
_ENGLISH = {
    word: said.split("/")
    for asked, _, said in (
        line.partition("\t")
        for line in Path(__file__).with_name("asked_en.tsv").read_text(encoding="utf-8").splitlines()
    )
    for word in asked.split() if said
}
_ASKED = re.compile("|".join(sorted(_ENGLISH, key=len, reverse=True)))
_NODE = re.compile(r"(\d+) ?纳米")
# 「中国市场」「云业务」说的就是中国、云。英文不这么带上一个词，跟着别的词问的时候不找。
_LOOSE = frozenset(("市场", "业务", "板块"))
# 问有多少的：「员工人数」「门店数量」「经销商数」。财报里常常只写「本集团有 119,398 名雇员」，没有「人数」两个字。
HOW_MANY = re.compile(r"(?:总|人|家)?数[量目]?$")
# 问卖了多少、产了多少的（_not_its_volume）。
VOLUME = re.compile("销量|产量|出货量|交付量")
_OTHERS_VOLUME = re.compile("行业|市场|[全我]国|国内|中国|全球|累计")
_ONE_PRODUCT = re.compile("系列(?!酒)|[首该这一]款|该产品")
# 「三桶洗衣机销量超过 30 万台，成为年度新品 TOP1」说的是这一样。
_A_HIT = re.compile(r"[^。；]{0,30}(?:新品|爆款|单品|TOP ?\d)", re.I)
_A_CODE = re.compile(r"(?<![a-z\d])(?!(?:q|h|fy)\d)[a-z]{1,8}[ -]?\d", re.I)  # 「PG7 于本财政年度销量突破 400 万双」
_OURS = re.compile("公司|集团|我们")
_NO_VOLUME = re.compile("占比|份额|市占率|排名|排行|榜|第[一二三]|位[列居]|领先")
_A_FIGURE = re.compile(r"(?<![a-z\d.,])\d[\d.,]*+(?!\s?[百千万亿]*元)", re.I)  # 「SU7」不是，「4.80 亿元」是钱
_UNITS = re.compile(r"\d[\d,.]*+\s?[百千万亿]*+(?:辆|台|部|吨|瓶|箱|件|双|片|只|[KMG]Wh?\b|千升)")
# 「新车交付量达到 100,975 辆」「delivered approximately 1.64 million vehicles」「sales volume〔销量〕 increased 6%」
_COUNTS_IT = re.compile(
    rf"[为是达到约近超过突破实现\s]*+{_UNITS.pattern}"
    r"|(?:ed)? (?:(?:approximately|about|over|nearly|almost|more|than|a|total|record|of) ){0,4}\d[\d.,]*+(?! ?%) [a-z]"
    r"|(?:〔[^〕]*+〕)? (?:increased|grew|rose|decreased|declined|fell) (?:by )?\d[\d.]*+%")
# 「Unit case volume in North America」「in juice」说的是一块；「volume in the third quarter」不是。
_SOMEWHERE = re.compile(
    r"[^ ]* (?:of [^.;,]*? )?(?:in|for|to) (?!(?:(?:the|this|last|past|prior|same|current|full|first|second|third"
    r"|fourth|three|six|nine|twelve) )*(?:quarter|year|month|period|fiscal|20\d\d|Q\d|all\b))")
# 「we shipped approximately 15 million」才是说了多少，「we shipped the new system」「delivered 12% growth」不是。
_SHIPPED = re.compile(r"(?:we shipped|we produced|delivered) (?!(?:[a-z]+ ){0,3}\d[\d.,]*+(?! ?%))")
_PLACE_FIRST = re.compile(  # 「In Asia Pacific, unit case volume was even」，「In 2025, 」不是
    r"\bIn (?!(?:January|February|March|April|May|June|July|August|September|October|November|December|Q\d)\b)"
    r"[A-Z][\w&]*(?: (?:and )?[A-Z&][\w&]*)*, (?:our |the )?(?:[a-z-]+ )*$")
# 「Shipments of 2-nanometer accounted for 8% of ……」
_OF_SALES = re.compile("[^.;,]*? (?:account(?:ed|s)? for|represent(?:ed|s)?) |[^ ]* of [^.;]*?% of ")
_ITS_SHARE = re.compile("[^.;,%]{0,30}?(?:account|represent)")  # 「3-nanometer accounted for 33%」
_ALL_OF_IT = re.compile("(?:合|总)计|总[量数]")
_ONE_SOLD = re.compile("(云|鞋)(收入|营收|利润|毛利率)")  # 一个字的业务名和「收入」切在一起
_A_RATE = re.compile(r"市场份额|\w+率")
_EACH = "[家名个人间座台架辆户位项件款套股笔]"
_MANY = "(?:百万|[万亿])"
_YEAR = r"(?!(?:19|20)\d\d\b(?!,\d))"
# 数在前面：「731 间门店」「939, 914, and 890 warehouses」「16,000 full-time employees」。
_COUNT_OF = re.compile(
    rf"(?<![\d.,$¥€前]){_YEAR}\d++(?:[,.]\d++)*+(?:\s?{_MANY}?\s?{_EACH}[^\d\s，。；：,;:.%]{{0,8}}"
    r"|(?: [mb]illion)?(?: (?!basis |percent|years|months|weeks|days|of |to |in )[a-z-]++){0,3} )$")
# 数在后面：「门店数量为 60,533 家」「付费用户数创下 3,400 万」「employee headcount worldwide was 134,785」。
# 中文隔着别的话的不算（「“数字员工”已为全行业超过 30 万家商户提供支持」）。
# 「雇员总数由2025年12月31日的134,995人减少0.8%至……」中间隔着的是哪一天。
_COUNT_IS = re.compile(
    r"[总人家数量目]{0,4}(?:（[^（）]{1,20}）)?[总已共合计约近逾超过达到为有是创下\s⁰¹²³⁴-⁹]{0,12}"
    r"(?:[由从]20\d\d年(?:\d{1,2}月(?:\d{1,2}日)?|底|末)?[的之])?\d[\d,.]*+\s?"
    rf"(?:{_MANY}?\s?{_EACH}|{_MANY}(?![元港美人]))"
    rf"|的?数[量目][^\d。；]{{0,16}}(?:截至20\d\d年\d{{1,2}}月\d{{1,2}}日)?[^\d。；]{{0,4}}\d[\d,.]*+\s?{_MANY}(?![元港美人])"
    r"|(?:〔[^〕]*+〕|[^\d，。；：,;:.%$〔一-鿿]){0,30}+"
    rf"{_YEAR}(?:\d{{1,3}}(?:,\d{{3}})++|\d{{3,}}+|[\d.]++ [mb]illion)"
    r"(?=[.,;)](?!\d)|\s(?:people|persons|full|part|as|in|at|and|or|world|global)|\s*$)")
# 数的是这一期添了几个、减了几个，不是一共有多少。
_ADDED = re.compile(r"增|减|新|开(?!支)|(?<!相)关|new\b|net\b|open|clos|add|transfer|convert")
_A_COUNT = re.compile("数[量目]|[人家户总]数")
_GIVEN_TO = re.compile(r"\b(?:to|for|by) \S+$")
_HOLDS = re.compile(
    r"截至|年底：|拥有|(?<!不)超过|设有|[团司们]有"
    r"|\b(?:had|have|operate|employ|more than|over|as of|at the end)\b", re.I)
_IN_ALL = re.compile(r"全球|共有?|合[共计]|总[数计]|worldwide|global|\btotal|\bcountries", re.I)
# 「本公司经营利润」「我们的经调整净利润」「带动公司毛利率……」：不是哪一块业务的。「子公司」「阿里云智能集团」不算。
_WHOLE = re.compile(
    r"(?:我们|本公司|本集团|(?<![子分])公司|集团整体|整体)的?(?:(?:营业收入|收入|营收)[和及、])?"
    r"(?:经调整|调整后|归母|股东应占|期内|综合|合并|税前|除税[前后]|经营|营业|总|净)*+$")
_ITEM = re.compile(r"(?:利息|手续费|佣金|租金|补[贴助])[^，。；：]{0,6}$")
# 「美洲同比下降70%」：提到它，跟着就是它的数，中间没说是别的（「冰箱……销量市场份额提升0.5个百分点」）。
_ITS_OWN = re.compile(
    r"[^，。；\d](?:(?!份额|销量|数量|[人户]数|用户|客户|订单|gmv|门店|产[量能]|成本|费用|手续费|佣金)[^，。；\d]){0,19}"
    r"(?:同比|环比|增|降|减|升|为|达)[^，。；\d]{0,8}\d")
_IS_SALES = re.compile("(?:营业)?(?:收入|营收|收益)|销售额|卖")
_GROSS = re.compile("毛利|gross", re.I)
# 表格的一格是一笔钱：「$74,897」「31,634」，不是「30%」「17」。
_AN_AMOUNT = re.compile(r"[^\d%％]{0,12}\(?[$¥€]?\s?\d{1,3}(?:,\d{3})++(?:\.\d++)?\)?")
# 「accounted for 79% of total wafer revenue」：说了占收入几成。
_ACCOUNTS = (r"\b(?:represent|account|contribut|compris)\w*+ (?:for )?(?:(?:approximately|about|roughly|over|nearly) )?"
             r"\d[\d.]*+\s?%")
_SHARE_OF = re.compile(rf"{_ACCOUNTS}[^.;]{{0,60}}?\b(?:revenues?|sales)\b", re.I)
_ITS_SHARE = re.compile(_ACCOUNTS, re.I)
_ONE_CUSTOMER = re.compile(
    r"\b(?:one|no|single|and) $|\b(?:one|no|single|largest|major) (?:\w++ )?customers?\b[^.;]{0,40}$")
_WHICH = re.compile(r", which (?:[^.;,]*+,(?! (?:represent|account|contribut|compris))){0,4}+[^.;,]*+,", re.I)
# 「占收入% 30」「(As a percentage of segment revenue) 81%」：这一列是占收入的几成，后一个是利润率，都不是收入。
_PART_OF = re.compile(r"占[^ ；]*+|(?:percentage|percent|%) of [^()；]*+", re.I)
_OF_COST = re.compile(r"占[^ ；]*?(?:成本|费用)|(?:percentage|percent|%) of [^()；]*?(?:cost|expense)", re.I)
_RATE_OF = re.compile(r"(?:percentage|percent|%) of [^()；]*+", re.I)
# 「将净利润调节为经营活动现金流量：」「Adjustments to reconcile net income to net cash:」下面一行一行都不是利润。
_RECONCILES = re.compile(r"reconcil|^adjust|调节", re.I)
# 表格的小标题说下面是哪一种数。
_KINDS = tuple((re.compile(asked), re.compile(said, re.I)) for asked, said in (
    ("收入|营收", "收入|收益|营收|revenue|sales"), ("利", "利|亏损|EBIT|income|earning|profit|loss"),
    ("(?!)", "成本|费用|开支|cost|expense")))
_FEES = re.compile(r"(?<!operating )(?<!net )(?<!segment )\bincome$", re.I)  # 「Card income」「Other income」是收入
_STATEMENTS = re.compile(r"利润表|损益表|statements? of (?:income|earnings|operations)|income statements?", re.I)
# 占收入几成：「占总收益的44.2%」「收入占比提升至 22.3%」；表里的一列「占收入%」「比例」，不是「变动 比例」。
_PORTION = re.compile(
    r"(?:占[^，。；]{0,24}?(?:收入|收益|营收|营业额|销售额)|占比|比重)[^，。；\d]{0,12}\d[\d.]*+\s?[%％]")
_PORTION_COLUMN = re.compile(r"占|比[例重]|百分比|\b(?:percent(?:age)?|%) of\b", re.I)
_OTHER_PORTION = re.compile(r"变动|增|减|毛利|segment|change", re.I)
_ALL_EARNED = re.compile("会员费|佣金|授权|专利|特许|碳积分")
# 「AI云与算力服务收入为人民币60,973百万元」「revenues were $5.3 billion」：收入两个字后面跟着是多少。毛利也是。
_IS_MONEY = r"[^。；;]{0,60}?(?:\d[\d,.]*+\s?(?:[百千]?万|亿|元|billion|million)|[$¥€]\s?\d)"
_SOLD_FOR = re.compile(rf"(?:收入|收益|营收|营业额|销售额|\brevenues?\b|\bsales\b){_IS_MONEY}", re.I)
_LEFT_AFTER_COST = re.compile(rf"(?:毛利(?!率)|\bgross profit\b){_IS_MONEY}", re.I)
_MADE = re.compile(
    rf"(?:[利溢][利润](?!率)|盈利|亏损|EBITA|\boperating (?:income|loss)|\bprofits?\b|\bearnings\b){_IS_MONEY}", re.I)
FIGURE = re.compile(
    r"\d{1,3}(?:,\d{3})+|\d[\d.]*\s?(?:[%％]|亿|万|百万|千元|个?百分点|billion|million|basis points)|[$¥€]\s?\d"
    r"|周转[^。；]{0,45}?(?<![\d.月])\d[\d.]*+\s?[天日]|[单双]位数")
CHANGE = re.compile(
    r"同比|增[长加至幅]|上[升涨]|提[升高]|下[降跌滑]|减[少至]|降[低至]|扩大|收窄|较(?:上年|去年|20\d\d)|相比"
    r"|\b(?:increas|decreas|gr[eo]w|declin|rose|fell|higher|lower|compared|up |down )", re.I)
# 只和上一季比的：一门生意有淡季旺季，先看和去年同期比的。
_LAST_QUARTER = re.compile(r"^(?!.*同比).*环比|sequential|(?:prior|previous|preceding) quarter", re.I)
# 「net income attributable to Disney decreased $2.5 billion」说的是归谁，不是为什么。
ATTRIBUTED = "".join(rf"(?<!{word} )" for word in (
    "income", "earnings", "loss", r"loss\)", "share", "equity", r"EPS\)", "净利润〕", "净亏损〕", "每股收益〕",
)) + "attributable"
# 每个字都要把几十种写法试一遍，先看它是不是字母、数字、半角标点（逗号除外），英文的只试后一半，快一倍多。
CAUSE = re.compile(
    r"(?![\x00-\x2b\x2d-\x7f])"
    r"(?:由于|因为|得益|受(?:[惠益]|[^，。；]{1,40}影响)|带动|拉动|驱动|推动|归因|反映|所致|主要[是因系为受]"
    r"|因(?![此而素子地应人时势])[^，。；]{2,30}[，,]|随[^，。；]{2,20}(?:而|相应)|导致|使得|抵[消销]"
    r"|带来了?[^，。；]{0,12}(?:[增减升降]|优化|改善)|(?<!上述)原因(?!分析|详见)|影响因素|[增减加长少降升]主要来自"
    r"|(?:主要来?|[升增跌降]幅|[，,])源[于自]|主因|有赖于)"
    r"|\b(?=[a-z])"
    rf"(?:due to|driven by|because|reflect|primarily(?! of\b)|{ATTRIBUTED}|attributed to|as a result|offset by"
    r"|resulting from|led by|(?:came|resulted|stemmed) from|benefit(?:t?ed|s) from"
    r"|contribut(?:ed|ing) to the (?:in|de)crease"
    r"|(?:negative|adverse|(?:un)?favorab|positive)ly (?:impact|affect)ed by)", re.I)
# 「主要由于海外收入占比提升，……所以我们增加了库存」讲的是库存，海外收入是原因。
_AS_CAUSE = re.compile(
    r"(?:由于|因(?:为|(?![此而素子地应人时势]))|得益于?|归因于|受(?![惠益])|随着|被(?=[^，。；]{1,40}抵[消销])"
    rf"|\b(?:due to|driven by|because|{ATTRIBUTED} to|as a result of|resulting from|led by|offset by)\b)[^，。；,;]*",
    re.I)
# 「因换算海外业务而产生的汇兑差额」记的是汇率，没在讲海外那一块。
_TRANSLATED = re.compile(r"[换折]算")
# 紧跟着说的是它的收入：一块业务先看卖了多少，再看赚了多少。
_SALES = re.compile(r"[^，。；,;]{0,20}?(?:收入|收益|营业额|销售额|销量|revenue|sales)", re.I)
# 一句话开头说的是哪一期的、谁的，不算字数：「截至2026年9月30日止三个月，云业务收入为……」「报告期内，本集团零售
# 金融业务税前利润428.88亿元」「Our consolidated gross profit」。
_WHEN = re.compile(
    r"\b(?i:(?:our|the) (?:total|consolidated))\b|报告期内[，,]?|本(?:集团|公司)的?"
    r"|(?:截至|[于自在])?20\d\d年(?:\d{1,2}(?:-\d{1,2})?月(?:\d{1,2}日)?|[第前]?[一二三四1-4]季度?|[上下]半年|年度|全年)?"
    r"(?:止[^，。；]{1,6}?[月度])?[，,的]?")
# 页脚的注：「¹ 长青游戏指……」「4 小米汽车销售门店包括……」「(1) Excludes……」。
_FOOTNOTE = re.compile(
    r"\s*(?:[¹²³⁴⁵⁶⁷⁸⁹⁰⁽]+|\d{1,2}\s(?=[\u3400-\u9fff])|[（(][\da-z]{1,2}[）)]\s|\*+\s?(?=\w)"
    r"|附?注(?:[:：\d一二三四五]|\s*$))")
# 也这么起头，讲的是为什么变了、变了多少，不是注：「注1：因市场需求偏弱，公司相关产品销量减少，本报告期收入利润同比
# 下降」「(2) 同比下降主要归因于对即时零售的投入」，还有正文里数着写的「(1) 上半年毛利率为 26.8%，较去年同期上升……」。
_CHANGED = re.compile(r"同比|较(?:上年|去年|20\d\d)|增[长加]|上升|提[升高]|下降|减少|降低")
# 格子上标的注号（「-37.68%（注1）」「变动原因 注1」），和表下面的那一条（「注 2：主要系上年同期利润基数较低」）。
_MARK = re.compile(r"[（( ]注(\d{0,2})(?=[）)；]|$)")
_NOTE = re.compile(r"注\s?(\d{0,2})\s?[：:]")
# 格子里写的是文字的表：「悦省电空调：项目目的 开发高效挂机；项目进展 产品已上市」。
_CELLS = re.compile(r"[^：；。]{1,60}：[^：；。\s]{1,20} [^；]+；[^：；。\s]{1,20} ")
# 一行的名字里，除了问的那几个字（写成 |），前后还可以有什么：序号，「归属于上市公司股东的」净利润、「基本」每股收益，
# 「净额」「合计」，中芯国际写在后面的「_本报告期」。
_JUST = re.compile(
    r"(?:[一二三四五六七八九十\d]{1,3}[、.．])?(?:归属于[^|]{2,14}的|基本|稀释)?\|(?:流量)?(?:净额|合计|总额|总计|净值)?(?:_.*)?")
_AMOUNT = re.compile(r"(?!.*(?:%|％|比[例率重]|幅度|增减))")  # 这一列是数额，不是占比、变了百分之几
# 附注、风险、释义、商誉减值的假设里也写着这些词，讲的不是这一期怎么样；讲整个行业的、往后看的也不是。
BACK = re.compile(r"附注|注释|风险|释义|商誉|(?:^|› )notes?\b|risk factors|forward-looking|critical accounting", re.I)
AROUND = re.compile(
    r"所处的?行业|市场(?:回顾|环境)|宏观|行业(?:发展|情况|状况|概[况览]|格局|竞争|环境|政策|地位|持续|分析)|(?<!回顾[及与和])展望|前景|趋势"
    r"|outlook|guidance", re.I)
# 港股年底的公告把第四季度和全年各讲一遍，年中的把第二季度和上半年各讲一遍，常常季度的在前面。
_QUARTER = re.compile(r"(?<!前)[一二三四]季|[本该]季|[三3]个月|止季度|\bthree months\b|\bquarter\b", re.I)
_LONGER = re.compile(
    r"年度|全年|财年|止一年|[上下]半年|(?:[六九]|十二|6|9|12)个月|前三季|(?<!本)报告期内"
    r"|\b(?:year|(?:six|nine|twelve) months) ended\b|\b(?:fiscal|full)[ -]year\b", re.I)
# 往哪边变、为什么变、有多大。问的是变的那件事：读者写「下滑」，财报写「减少」「下降」，写没写到这几个字不挑；「有多大」
# 「花了多少」「手里还有多少」财报里都不这么写。
_TURNED = re.compile(
    r"(?:上升|上涨|下降|下滑|下跌|增长|增加|增多|减少|提高|提升|降低|回落|回升|扩大|收窄|缩[小短]|[拉延]长|改善|恶化"
    r"|变[化动高低多少大小好差长短快慢]"
    r"|放缓|放慢|加[速快]|减速|走[高低强弱]|承压|大[增减涨跌]|原因|[涨跌]|有?多[大高低少快慢强]|[高低大小多少快慢]不[高低大小多少快慢]"
    r"|[花涨跌降升增掉高低多少大小快慢长短好差]了|缩水|手[里上头]|怎么样|如何|影响)+")
_YEAR_ALONE = re.compile(
    r"(?<![\d,.])(?<!\d, )20\d\d(?:年(?!第?[一二三四]季|\d{1,2}月|[底末初同])|(?![\d年,.]))")
_SET_ASIDE = re.compile("(?:的|之)?(?:拨备|跌价|减值)")  # 问库存，「存货拨备」说的是提了多少拨备
# 报告的格式里留的空，公司没填：「尚未履行完毕的履约义务所对应的收入金额为0.00元」。
_LEFT_BLANK = re.compile(r"履约义务所对应的收入金额为0(?:\.0+)?元")
# 「driven by a 6.2% increase in comparable coffeehouse sales」：写在后半句，说的正是它涨了多少。
_BY = re.compile(r"\d[\d.]*+% (?:increase|decrease|growth|decline) in (?:the |our |its )?+$")
# 解释它是什么的，不是讲它怎么样。
_DEFINED = re.compile(
    r"(?:渠道|业务|收入|产品|客户|门店)?(?:（[^）]*+）)?(?:(?:所?指|是指|指的是)(?![数标南引导])|定义为)")
_SAID_YEAR = re.compile(r"(?<![\d,.])20\d\d(?!\d|,\d)")
_UNIT_ROW = re.compile("[（(][^（）()]*+[）)]：")
_LISTED = 40  # 单占一行、不到这么多字，没有标点也没有数的，是小标题，或者列出来的几样东西
_STOP = re.compile(r"[。；;]|\.(?=\s|$)")
_CLAUSE = re.compile(r"[。；;]|(?<!\.[A-Z])\. ")  # 「Total U.S. revenues」没有断开
_LEAD = 30  # 一句话写到第这么多个字还没提到它，说的是别的事。
# 表格一行的名字里，括号和配的中文不是名字：「其他（主要包括……单独进行减值测试的应收账款减值准备转回等）」。
_ASIDE = re.compile("[（(][^）)]*+[）)]|〔[^〕]*+〕|[⁰¹²³⁴⁵⁶⁷⁸⁹⁽⁾#*]")
_GLOSS = re.compile("〔([^〕]*+)〕")
_KIND_OF = re.compile(" ?(?:业务|产品|服务|分部|板块|渠道|类)$")
_JOINED = re.compile(r"[×/&、,，和与]|及(?!其他)| and ", re.I)
_CHINESE = re.compile("[\u3400-\u9fff]")
_TAKEN, _EARNED = "revenue|sales", "income|earning|profit|loss"
_COST_OF = re.compile(r"\bcosts? of (?:[\w&'’〔〕-]++ ){0,6}$")  # 「Cost of energy generation and storage revenue」
_NOT_YET = re.compile(r"\b(?:unearned|deferred) (?:[a-z]++ )?$")  # 「unearned lease revenues」是欠着的
_OF_LABEL = 0.2  # 问的词至少占这个名字的几成
# 答的一句至少这么长（「Yes.」不算），除了客气话连起来至少这么长：「谢谢关心！我们会积极面对挑战。」没答什么。
_SAYS, _ANSWERS = 8, 30
_POLITE = re.compile(
    r"您好|你好|谢谢|感谢|\bThis is [A-Z]"
    r"|(?i:\b(?:thank(?:s| you)|good (?:morning|afternoon|evening)|questions?)\b)")
_WHO_ASKS = re.compile(r"^[^()（）]{2,40}[(（][^()（）]{2,60}[)）][:：] ")  # 「Jane Doe (Example Bank): …」
_FIRST_ASKED = re.compile(r"[^？?。]*+[？?。]?")
_PUT_OFF = "公告为准"
_CUT = 200  # 小标题最多存这么长（chunks.py）
_SOON = 12
TOLD = 1.25  # 到这个分，是在讲它；不到的，只是附注的表里有这几个字，或者说别的事时带了一句。

Groups = Sequence[tuple[float, Sequence[str]]]


def named(groups: Groups, asked: str = "") -> Groups:
    """问的几个词，加上财报里的叫法。asked 是问的那几个字：「经营利润」切成了两个词的，并回一个。

    「存货周转变慢」切成了「存货」「周」「转变」的，跨着的那个词不要。「门店数」「（多少）家门店」拆成门店和数量。
    """
    every, spans = [], metric.spans(asked)
    for said, names in metric.asked(asked):
        said = said.casefold()
        every.append((max((weight for weight, forms in groups if forms[0].casefold() in said), default=1.0), names))
        groups = [(weight, forms) for weight, forms in groups if forms[0].casefold() not in said]
    groups = [group for group in groups if not _astride(asked.casefold(), group[1][0].casefold(), spans)]
    # 「客户端」切出来只剩「客户」。
    groups = [(weight, ["客户端"] if forms[0] == "客户" and "客户端" in asked else forms) for weight, forms in groups]
    for weight, forms in groups:
        if (sold := _ONE_SOLD.fullmatch(forms[0])) and (sold[1] in _ENGLISH or any(sold[1] in one for one in _SAME)):
            every += named([(weight / 2, [sold[1]]), (weight / 2, [sold[2]])])  # 财报写「AI云与算力服务收入」
            continue
        thing = HOW_MANY.sub("", forms[0]).lstrip("家个名间")
        if thing in _ENGLISH and thing != forms[0]:
            every.append((weight, ["数量"]))
            forms = [thing, *forms]
        same = [other for words in _SAME if set(words) & set(forms) for other in words]
        said = [word for form in forms for word in (*_ALSO.get(form, ()), *_ENGLISH.get(form, ()))]
        every.append((weight, list(dict.fromkeys([*forms, *same, *said]))))
    return every


def _astride(text: str, word: str, spans: Sequence[slice]) -> bool:
    """word 在 text 里只写了一处，一半在指标的名字里，一半在外面。"""
    start, end = text.find(word), text.find(word) + len(word)
    return start >= 0 and text.count(word) == 1 and any(
        start < span.start < end < span.stop or span.start < start < span.stop < end for span in spans)


def listed(chunks: Sequence[Mapping], text: str, part: str) -> tuple[list[list[str]], str]:
    """问题 text 里照着表里的名字写的是哪几项（「其他应收款」「收回投资收到的现金」），各带上表里的写法；还有问的字 part
    去掉它们以后剩下的（part 和 text 一样长，位置不动）。指标另有各家的叫法（metric），不在这里。

    这样的名字切成几个词去找，格力「除同公司正常经营业务……持有金融资产……应收款项减值准备转回」那一行几个字也都写到了。
    """
    found, text = [], text.casefold()
    names: dict[str, list[str]] = {}
    for line in (line for chunk in chunks for line in chunk["body"].split("\n")):
        if len(name := item(line).casefold()) >= 4 and name in text:
            # 「归属于母公司所有者权益（或股东权益）合计」，问的人不写括号里的。
            names.setdefault(name, [name]).append(line.partition("；")[0].rpartition("：")[0].casefold())
    for name in sorted(names, key=len, reverse=True):
        at = text.find(name)
        if at >= 0 and part[at:at + len(name)].strip() and not metric.named(name) and not TOTALS.fullmatch(name):
            found.append([name, *dict.fromkeys(label for label in names[name] if name not in label)])
            text, part = (one[:at] + " " * len(name) + one[at + len(name):] for one in (text, part))
    return found, part


def _in_english(chunks: Sequence[Mapping], groups: Groups) -> Groups:
    """英文的财报里怎么找。「广告价格」连着问、又没配这几个字的，拆开找「广告」和「价格」。"""
    every = []
    for weight, forms in groups:
        words = _ASKED.findall(forms[0])
        if node := _NODE.fullmatch(forms[0]):  # 「3纳米」拆出「纳米」，「7-nanometer and below」也算写到了
            every.append((weight, [*forms, *(f"{node[1]}{gap}nanometer" for gap in "- ")]))
        elif (not words or words == [forms[0]] or metric.named(forms[0])
                or any(forms[0] in chunk["body"] for chunk in chunks)):
            every.append((weight, forms))
        else:
            every += [(weight / len(words), [word, *_ENGLISH[word]]) for word in words]
    return [group for group in every if not _LOOSE.intersection(group[1])] or every


def reports(line: str, groups: Groups, said: str) -> bool:
    """英文的这一句报了问的那个数：写着数，问的几样都写着；往哪边变的（about）、「人数」这样的不算。said 是问的几个字。

    问一块业务的收入、利润，两样得挨着写：「Revenue increased 18% driven by growth in Microsoft Cloud」报的是
    整个公司。问的是率，配的中文写的是金额，不是它：「Gross margin〔毛利〕 increased $8.9 billion」。
    """
    return _reports(line, [forms for _weight, forms in about(_in_english(({"body": line},), groups))], said)


def _reports(line: str, asked: Sequence[Sequence[str]], said: str) -> bool:
    folded, things = line.casefold(), [forms for forms in asked if not HOW_MANY.fullmatch(forms[0])]
    if len(things) < len(asked) and things:  # 问有几家店的：「939, 914, and 890 warehouses」
        return _counted(line, 0, len(line), things) > 0
    asked = things
    if not asked or FIGURE.search(line) is None or not all(mentions(folded, forms) for forms in asked):
        return False
    if any(forms[0].endswith("率") and _is_an_amount(folded, forms) for forms in asked):
        return False
    things = [forms for forms in asked if not TOTALS.fullmatch(forms[0])]
    total = TOTALS.search(said)
    return total is None or len(things) in (0, len(asked)) or any(
        _side_by_side(folded, forms, _EARNED if "利" in total[0] else _TAKEN) or "利" not in total[0]
        and _shares(folded, forms) for forms in things)


def _counts(said: str, forms: Sequence[str]) -> bool:
    """这几句里写到收入、利润的，有一处带着数。「智慧暖通方案收入……增加6.1%……提升盈利能力」说了收入是多少，没说赚了
    多少。一处都没写到的（写在小标题里）也算；小标题是「收入及溢利分析」，问利润，这一句说的是收入的不算。"""
    folded, seen = said.casefold(), False
    for form in forms:
        at = _find(folded, form)
        while at >= 0:
            seen, after = True, at + len(form)
            stop = _STOP.search(folded, after)
            if not folded.startswith("能力", after) and (
                    FIGURE.search(folded, after, stop.start() if stop else len(folded))
                    or FIGURE.search(re.split("[，。；]", folded[:at])[-1])):
                return True
            at = folded.find(form, at + 1)
    figure = FIGURE.search(folded)
    return not seen and not any(
        asked.search(forms[0]) is None and says.search(folded, 0, figure.start() if figure else len(folded))
        for asked, says in _KINDS)


def _always(what: re.Pattern, said: str, forms: Sequence[str]) -> bool:
    """每一处写到它，前面紧挨着的都是 what。_WHOLE：问广告赚多少，「其中广告收入同比增速提升至30%……我们的经调整净利润
    同比增长62%」说的是整个公司的。_ITEM：问零售收入，「零售财富管理手续费及佣金收入」只是其中一样。"""
    folded = said.casefold()
    found = _every(folded, forms)
    return bool(found) and all(what.search(folded[max(at - 24, 0):at]) for at in found)


def _its_own(folded: str, at: int) -> set[int] | None:
    """at 这里提到它，跟着就是它自己的数：「整体收入同比下降45%，其中中国下降25%，美洲同比下降70%」。交出是哪一种数
    （_KINDS）：写在它和数中间的，没写的跟这一句前面最后说的那一种，都没有的是空的。没跟着数的是 None。"""
    own = _ITS_OWN.match(folded, at)
    if own is None:
        return None
    text = folded[folded.rfind("。", 0, at) + 1:own.end()]
    said = [(one.start(), number) for number, (_asks, says) in enumerate(_KINDS) for one in says.finditer(text)]
    return {max(said)[1]} if said else set()


def _of_the_company(said: str, total: Sequence[str], whose: Iterable[Sequence[str]]) -> bool:
    """写到的收入、利润都是整个公司的（_WHOLE），后面也没接着一样一样报：「我们的收入同比增长62%，其中广告增长30%，会员增长
    9%」，广告的报了。"""
    folded, asked = said.casefold(), _kinds_asked([total])
    return _always(_WHOLE, said, total) and not all(
        any(asked & (_its_own(folded, at) or set()) for at in _every(folded, forms)) for forms in whose)


def _kinds_asked(asked: Iterable[Sequence[str]]) -> set[int]:
    asked = [forms[0] for forms in asked]
    return {number for number, (asks, _says) in enumerate(_KINDS) if any(map(asks.search, asked))}


def _in_passing(said: str, forms: Sequence[str], asked: Sequence[Sequence[str]]) -> bool:
    """问冰箱的收入，「公司在日本市场实现本币销售收入同比增长9.9%，公司冰箱、冷柜及洗衣机合计销量市场份额……达到17.8%」：
    收入说完了才提到冰箱，说的是别的事。写在同一小句里的（「30%的收入来自海外」）、挨着写了它自己的（_its_own）不算。
    隔着一句的，前一句打头就是它才算在说它。这几句没写收入两个字的（写在小标题里），看提到它以后还有没有数。"""
    folded = said.casefold()
    found = _every(folded, forms)
    totals = [at for total in asked for at in _every(folded, total)]
    if not totals:
        return bool(found) and not any(FIGURE.search(folded[at:].partition("。")[0]) for at in found)

    def its(at: int, total: int) -> bool:
        between = folded[min(at, total):max(at, total)]
        if at > total:
            return re.search("[，。；]", between) is None
        return _STOP.search(between) is None or up_front(_CLAUSE.split(said[:at])[-1]) >= 0.5

    kinds = _kinds_asked(asked)
    return bool(found) and not any(
        (own := _its_own(folded, at)) is not None and own <= kinds or any(its(at, total) for total in totals)
        for at in found)


def _every(folded: str, forms: Sequence[str]) -> list[int]:
    """写到它的每一处。"""
    return [one.start() for form in forms for one in re.finditer(re.escape(form), folded)
            if _stands(folded, one.start(), form)]


def _is_an_amount(folded: str, forms: Sequence[str]) -> bool:
    at, after = _first(folded, [forms])
    called = _GLOSS.match(folded, after)
    return called is not None and "率" not in called[1]


# 「iPhone, Mac and Services net sales」：几样并排写，后面才是收入。「gasoline price inflation on net sales」中间隔着
# 一个介词，说的是汽油涨价对收入的影响。
_AND_OTHERS = r"(?:(?:, [\w&' -]{2,25}){0,4},? and )?"
_ONE_NAME = (r"(?:(?! (?:on|to|by|from|in|of|for|with|than|as|at) | (?:positively|negatively|impact|affect|offset))"
             r"[^,;.]){0,35}?")


def _side_by_side(folded: str, forms: Sequence[str], total: str) -> bool:
    """写的是这样东西的收入：「Google Cloud revenues」「Revenues from transaction services」。没有英文叫法的（会员费），
    看配的中文。"""
    english = [form.casefold() for form in forms if form and form.isascii()]
    folded = _GLOSS.sub("" if english else r" \1 ", folded)
    for form in english or forms:
        at = _find(folded, form)
        if at >= 0 and (
                re.match(rf"{_AND_OTHERS}{_ONE_NAME}\b(?:{total})", folded[at + len(form):])
                or re.search(rf"\b(?:{total})s? (?:from|of|in|for) (?:[\w-]++ ){{0,3}}$", folded[:at])):
            return True
    return False


def _shares(folded: str, forms: Sequence[str]) -> bool:
    """写的是这样东西占收入几成：「Advanced technologies … accounted for 79% of total wafer revenue」。说一个客户占
    几成的不算：「Direct sales to one semiconductor solutions customer, which is a distributor, accounted for 49%」
    「one bottler accounted for 10%」。和别的加在一起的（「NIKE Brand and Converse sales … accounted for 44%」）也不算。
    后面几样常常省了「占收入的」：「2-nanometer accounted for 8% of total revenue; 3-nanometer accounted for 33%」。"""
    folded = _WHICH.sub("", folded)
    if (first := _SHARE_OF.search(folded)) is None:
        return False
    shares = [first.start(), *(share.start() for share in _ITS_SHARE.finditer(folded, first.end()))]
    return any(
        (at := folded.rfind(form, 0, share)) >= 0
        and not re.search(r"[.;]|\bcustomer|.{30}", folded[at + len(form):share])
        and not _ONE_CUSTOMER.search(folded[:at])
        for form in map(str.casefold, filter(None, forms)) for share in shares)


def turned(word: str) -> bool:
    return _TURNED.fullmatch(word) is not None


def about(groups: Groups) -> Groups:
    """问的是哪件事，不带往哪边变、为什么（_TURNED）。只有这样的词的，照原样。"""
    return [group for group in groups if not turned(group[1][0])] or groups


def as_one(groups: Groups, said: str, papers: Iterable[Sequence[Mapping]]) -> Groups:
    """「智能硬件」「机器人商店」切成了两个词，问的是一样东西：文件里常常连着写的，照连着的找。said 是问的那几个字。

    分开找，小米的「智能硬件」挑中的是「智能手机……其他硬件产品的保修」。只有一段碰巧连着写了、小标题里也没有的，还分开找：
    快手的「用户社区」只在讲对手的时候带过一次。当面说的话松，问答和逐字稿不这样找：问宁德时代「海外建厂」，答的是匈牙利
    工厂。papers 是这几份文件的各段。
    """
    whole = "".join(forms[0] for _weight, forms in groups).casefold()
    if len(groups) < 2 or whole not in said.casefold():
        return groups
    chunks = [chunk for paper in papers for chunk in paper if series(chunk["title"])[1] not in (RELATIONS, CALL, TALK)]
    if (sum(whole in chunk["body"].casefold() for chunk in chunks) < 2
            and not any(whole in (chunk["heading"] or "").casefold() for chunk in chunks)):
        return groups
    return [(max(weight for weight, _forms in groups), [whole])]


def written(groups: Groups, text: str) -> Groups:
    """这一段财报里照哪几个写法找：读者写的那几个字，段里没有的，换成财报里的叫法（库存写成存货）；英文的，英文的叫法也找。"""
    folded, english = text.casefold(), text.count(" the ") > 1
    every: list[tuple[float, Sequence[str]]] = []
    for group in groups:
        here = any(form and form.casefold() in folded for form in group[1])
        every += [group] if here and not english else named([group])
    return every


def footnote(line: str) -> bool:
    """页脚的注。写着搜的词，单独摆出来却不知道在注哪一句。讲为什么变了、变了多少的（_CHANGED）不算。"""
    return (
        _FOOTNOTE.match(line) is not None and not ((cells := row(line)) and cells.values)
        and not (_CHANGED.search(line) and (CAUSE.search(line) or FIGURE.search(line)))
    )


def noted(chunks: Sequence[Mapping], at: int, line: str) -> tuple[tuple[int, str], ...]:
    """第 at 段里表格的这一行标了注号的，表下面讲它为什么变的那几条注，各在第几段。五粮液的原因只写在注里。"""
    marks = tuple(dict.fromkeys(_MARK.findall(line))) if "注" in line and row(line) else ()
    found: dict[str, tuple[int, str]] = {}
    for after in range(at, len(chunks) if marks else 0):
        if chunks[after]["heading"] != chunks[at]["heading"]:
            break
        lines = readable.tidy(chunks[after]["body"])
        for said in lines[lines.index(line) + 1 if after == at and line in lines else 0:]:
            if (note := _NOTE.match(said)) and note[1] in marks and CAUSE.search(said):
                found.setdefault(note[1], (after, said))
    return tuple(found[mark] for mark in marks if mark in found)


class Told(NamedTuple):
    at: int  # 第几段
    near: str  # 从哪一句看起
    score: float  # 有多像在讲它
    explained: bool  # 问的是为什么，这一句说了原因
    more: tuple[tuple[int, str], ...] = ()  # 接着还摆哪几句，各在第几段（movers）


def around(chunks: Sequence[Mapping], told: Told) -> str:
    """told 那一句所在的那一段话。"""
    return next((line for line in readable.tidy(chunks[told.at]["body"]) if told.near in line), told.near)


class _Line(NamedTuple):
    """一段里最像在讲它的一句。"""

    rank: tuple[float, int]  # 分；一样的，取后面少连几截的
    at: int  # 第几段
    opens: tuple[int, int]  # 从这一段的第几行看起，前面有多少字
    near: str

    def beside(self, other: _Line) -> bool:
        """两处一屏里都摆得下：表格的行隔不到三行，文字的连起来不超过一屏。"""
        first, last = sorted((self, other), key=lambda line: line.opens)
        if row(first.near) and row(last.near):
            return last.opens[0] - first.opens[0] < 3
        return last.opens[1] + readable.measure(last.near) - first.opens[1] <= readable.SHOWN


Lines = Sequence[tuple[_Line, _Line | None]]


def telling(chunks: Sequence[Mapping], groups: Groups, *, longer: bool = False, why: bool = False) -> Told | None:
    """各段按先后。一样像在讲它的，取一句就说清楚的、前面的；几个词没有一段写全的，是 None。

    longer：要的是一整年、半年的，只说了一个季度的往后排。why：问的是为什么，讲了原因的先摆。
    """
    if sum(chunk["body"].count(" the ") for chunk in chunks) > len(chunks):
        groups = _in_english(chunks, groups)
    elif any("收入" in forms for _weight, forms in groups) and any(_AS_GAINS.search(one["body"]) for one in chunks):
        groups = [(weight, [*forms, *_GAINS] if "收入" in forms else forms) for weight, forms in groups]
    if len(groups) > 1 and (asked := metrics(groups)):
        totals = _totals(chunks) if len(asked) < len(groups) else {}
        return _together([_lines(chunks, [group], longer, alone=False) for group in asked], why, totals)
    found = _lines(chunks, groups, longer, why=why)
    best = max((line for line, _reason in found), key=lambda line: line.rank, default=None)
    if (best is None or best.rank[0] < TOLD) and (gross := _gross(groups)):
        # 一样产品、一块业务赚多少，公司常常只报到毛利：苹果的服务、网易的游戏。
        told = telling(chunks, gross, longer=longer, why=why)
        if told and told.score >= TOLD and (row(told.near.rstrip("；")) or _amounts_to(
                _LEFT_AFTER_COST, told.near, [forms for _weight, forms in gross], frozenset())):
            return told
    if best is None:
        return None
    best = _latest(best, [line for line, _reason in found], chunks)
    score = best.rank[0]
    reason = max((reason for _line, reason in found if reason), key=lambda line: line.rank, default=None)
    if why and reason and reason.rank[0] >= score - 0.4:  # 光有数，答不上为什么
        return Told(reason.at, reason.near, score, True, noted(chunks, reason.at, reason.near))
    return Told(best.at, best.near, score, False)


def _gross(groups: Groups) -> Groups:
    """问一块业务赚多少的，改问它的毛利是多少；茅台的直销只列收入、成本和毛利率，也算。不是问这个的是空的。"""
    asked = [group for group in groups if TOTALS.fullmatch(group[1][0]) and "利" in group[1][0]]
    if len(asked) != 1 or len(groups) < 2 or metrics(groups):
        return []
    return [(weight, ["毛利", "毛利率", "gross profit"]) if (weight, forms) == asked[0] else (weight, forms)
            for weight, forms in groups]


def answering(chunks: Sequence[Mapping], groups: Groups, *, surely: bool = False) -> Told | None:
    """一问一答的（投资者问答、业绩电话会），问的就是这一块的那一节：小标题是那一问，几个词都写着。从答的头一句正话看起。

    当面答的常常不再说一遍那几个字：问「毛利率为什么降了」，答「运费，还有新开的线」，照 telling 找不到。

    surely：没点名要看问答的，要更有把握。问的头一句就是它，答的头一屏也提到它：问「建立了高度垂直整合的产业生态，在全球化方面
    如何考量」，答的是闪充。一口气问了几样、它只是其中一样的，推说看公告的，都不算。
    """
    if sum(chunk["body"].count(" the ") for chunk in chunks) > len(chunks):
        groups = _in_english(chunks, groups)
    words = [[form.casefold() for form in forms if form] for _weight, forms in groups]
    before = None
    for at, chunk in enumerate(chunks):
        before, heading = chunk["heading"], chunk["heading"] if chunk["heading"] != before else None
        asked = heading and (_FIRST_ASKED.match(heading)[0] if surely else heading)
        if not asked or not _asks_about(asked, words) or surely and _one_of_many(asked, words):
            continue
        lines = readable.tidy(chunk["body"])
        said = [text for unit in readable.units(lines) if readable.measure(text := unit.of(lines)) >= _SAYS
                and not (_POLITE.search(text) and readable.measure(text) < _LISTED)]
        if sum(map(readable.measure, said)) >= _ANSWERS and not (surely and _sidesteps(said, words)):
            return Told(at, said[0], TOLD, False)
    return None


def _one_of_many(asked: str, words: Sequence[Sequence[str]]) -> bool:
    """「快运、同城、供应链及国际等市场……如何看待未来竞争格局」：同城只是其中一样，先答的是别的。"""
    asked = asked.casefold()
    return asked.count("、") > 1 and any(
        f"、{form}" in asked or f"{form}、" in asked for forms in words for form in forms)


def _sidesteps(said: Sequence[str], words: Sequence[Sequence[str]]) -> bool:
    """答的头一屏没提到问的几样，或者推说看公告。"""
    screen = "".join(said)[:readable.SHOWN].casefold()
    return _PUT_OFF in screen or len(_said(screen, words)) < len(words)


def _asks_about(heading: str, words: Sequence[Sequence[str]]) -> bool:
    """这一问问的就是这几个词，不是问了一长串，末了带到一句。中文的正题在前面；英文的常常落在最后，只看是不是长得
    写不下。"""
    question = _WHO_ASKS.sub("", heading).casefold()
    if len(_said(question, words)) < len(words):
        return False
    if readable.measure(question) < len(question):  # 英文
        return len(heading) < _CUT and not question.endswith("…")
    return max(_first(question, [forms])[0] for forms in words) <= max(_SOON, len(question) * 2 / 3)


def _latest(best: _Line, found: Iterable[_Line], chunks: Sequence[Mapping]) -> _Line:
    """同一节里一样像在讲它的，取说的是最近那一年的：英伟达把今年、去年的几个大客户各写一段。表里的一行几年都有，不用挑。"""
    if row(best.near.rstrip("；")):
        return best

    def year(line: _Line) -> int:
        return max(map(int, _SAID_YEAR.findall(line.near)), default=0)

    newer = [line for line in found if line.rank[0] >= best.rank[0] - 0.1 and year(line) > year(best) > 0
             and chunks[line.at]["heading"] == chunks[best.at]["heading"]]
    return max(newer, key=lambda line: line.rank, default=best)


def metrics(groups: Groups) -> Groups:
    """问的全是指标的（「收入 毛利率 研发费用」），收入、利润以外有哪几个。还问了别的（「游戏 毛利率」），是空的。"""
    asked = [group for group in groups if not TOTALS.fullmatch(group[1][0])]
    return asked if all(metric.named(forms[0]) for _weight, forms in asked) else []


def numbers(groups: Groups) -> Groups:
    """问的几样里是一个数的：「阿里云 毛利率」的毛利率。"""
    return [group for group in groups if any(
        is_one(group[1][0]) for is_one in (metric.named, _A_RATE.fullmatch, VOLUME.fullmatch))]


def answered(shown: readable.Shown, groups: Groups, near: str = "") -> readable.Shown:
    """问的就是表格里的一行（「应收账款」），旁边还摆着别的行：标出那一行，不用在九行里找。near 是找的时候认出来的
    那一行，没有的看项目名。几样一起问的（「收入 毛利率」），一行只写着一样，不标。别的行原来画了线的（问「经营利润」，
    画的是「持续经营净利润」）去掉。"""
    words = [forms for _weight, forms in groups]
    lines = ["".join(text for text, _look in line) for line in shown.lines]
    seen = {at: cells.label for at, line in enumerate(shown.lines) if (cells := row(lines[at])) and cells.values
            and any(look != "rest" for _text, look in line)}
    asked = [
        at for at, label in seen.items()
        if (squash(lines[at]).startswith(squash(near)) and len(_said(near, words)) == len(words) if near
            else _is(label, words))
    ]
    marked = asked if len(asked) == 1 < len(seen) else []
    return replace(shown, lines=tuple(
        ((lines[at], "key" if at in marked else ""),) if at in seen else line for at, line in enumerate(shown.lines)))


def _is(label: str, words: Sequence[Sequence[str]]) -> bool:
    """这一行记的就是问的那几样。「企业取得子公司……应享有被投资单位可辨认净资产公允价值产生的收益」提到了净资产，
    记的是一笔收益。"""
    for name in (_ASIDE.sub("", label).casefold(), *_GLOSS.findall(label)):
        longest = [max((len(form) for form in forms if _find(name, form) >= 0), default=0) for forms in words]
        if words and all(longest) and sum(longest) >= len(name) * _OF_LABEL:
            return True
    return False


def _totals(chunks: Sequence[Mapping]) -> dict[int, _Line]:
    """公司自己报收入、利润的是哪几段，各从哪一行看起。"""
    found = {}
    for report in figures(chunks):
        said = report.lines[0]
        for at in report.at:
            lines = readable.tidy(chunks[at]["body"])
            number = next((number for number, line in enumerate(lines) if said in line), None)
            if number is not None:
                opens = number, _before(lines)[number] + readable.measure(lines[number].partition(said)[0])
                found.setdefault(at, _Line((0.0, 0), at, opens, said))
    return found


def _before(lines: Sequence[str]) -> list[int]:
    """每一行前面有多少字。"""
    return [0, *accumulate(readable.measure(line) for line in lines)]


def _together(each: Sequence[Lines], why: bool, totals: Mapping[int, _Line]) -> Told | None:
    """一次问几个指标的（「毛利率 净利率」）：每个照单独问的找，挑报了整个公司的数的指标最多的那一段，从最前面的一处
    看起。常常一个在表里、一个在后面的文字里，没有一段都报了，那就给先问的那个。

    totals：另外还问了收入、利润的（「收入 毛利率」），公司报这两样的是哪几段。每份都报在最前面，挨着也报了别的指标的
    先挑。别的指标只带到一句、没说是多少（「经营利润率转为负数，主要由于毛利率下降」），不如给收入和利润，算没有。
    """
    told = _spot(each, False, totals)
    reason = _spot(each, True, totals) if why else None
    if told and reason and reason.score >= told.score - 0.4:
        return reason._replace(score=told.score)
    if told and totals and told.score < TOLD and not re.search(r"\d", told.near):
        return None
    return told


def _spot(each: Sequence[Lines], explained: bool, totals: Mapping[int, _Line]) -> Told | None:
    """几个指标凑在一起看，挑哪一段。explained：只看说了原因的几句。"""
    spots: dict[int, dict[int, _Line]] = {}
    for number, found in enumerate(each):
        for line, reason in found:
            if one := reason if explained else line:
                spots.setdefault(one.at, {})[number] = one
    best: tuple[float, Told] | None = None
    for at, spot in sorted(spots.items()):
        score = max(line.rank[0] for line in spot.values())
        held = [line for line in spot.values() if line.rank[0] >= min(score, TOLD)]
        worth = sum(
            line.rank[0] * (1.0 if line.rank[0] >= TOLD else 0.3) * (1.0 if number else 1.1)
            for number, line in spot.items())
        if at in totals and score >= TOLD and any(totals[at].beside(line) for line in held):
            worth += 0.5
            held.append(totals[at])
        if best is None or worth > best[0]:
            best = worth, Told(at, min(held, key=lambda line: line.opens).near, score, explained)
    return best and best[1]


def _lines(
    chunks: Sequence[Mapping], groups: Groups, longer: bool, *, alone: bool = True, why: bool = False,
) -> Lines:
    """每一段里最像在讲它的那一句，和说了原因的里面最像的那一句。几个词没写全的段不算。alone：没有同时问别的指标。
    why：问的是为什么。"""
    things = [group for group in groups if not HOW_MANY.fullmatch(group[1][0])]
    # 「有多少存货」问的是金额，照问存货的找。
    counting = 0 < len(things) < len(groups) and not all(metric.named(forms[0]) for _weight, forms in things)
    groups = things or groups
    words = [[form.casefold() for form in forms if form] for _weight, forms in groups]
    weights = [max(weight, 0.01) for weight, _forms in groups]
    # 「广告收入」连着的没有，拆开找「广告」「收入」：只写着收入、没提广告的一句，讲的是整个公司的收入。
    whose = frozenset(number for number, forms in enumerate(words) if not (
        TOTALS.fullmatch(forms[0]) or metric.named(forms[0]) or "占比" in forms))
    whose = whose if len(whose) < len(words) else frozenset()
    # 会员费、授权费收多少差不多就赚多少：问它赚多少的，利润表里收入那几行也算。
    fees = any(_ALL_EARNED.search(forms[0]) for forms in words)
    totals = frozenset(number for number, forms in enumerate(words) if TOTALS.fullmatch(forms[0]) and not fees)
    # 「茶饮料收入占比」：没写占几成的，下一步改找它收入多少（plain.sold）。
    portion = bool(whose) and any("占比" in forms for forms in words) and any(
        _IS_SALES.fullmatch(forms[0]) for forms in words)
    items = any(_ITEM.search(form) for forms in words for form in forms)  # 问的就是佣金、手续费
    # 问市场份额、续费率的，只写了收入的那一句答的是别的数。
    rated = frozenset(number for number, forms in enumerate(words) if _A_RATE.fullmatch(forms[0]))
    only = metric.Metric.only(words, (chunk["heading"] or "" for chunk in chunks))
    paid = only is not None and only.paid
    gross = any(_GROSS.search(form) for forms in words for form in forms)
    every = []
    for at, chunk in enumerate(chunks):
        heading = chunk["heading"] or ""
        titled = _said(heading if fees else _STATEMENTS.sub("", heading), words)  # 「利润表」下面不都是利润
        if len(titled | _said(chunk["body"], words)) < len(words):
            continue
        aside = BACK.search(heading)  # 问的就是风险、商誉的，那一节正是要看的
        # 港股的季报只在「附注 › 7 股息」里讲派了多少。
        aside = None if aside and (_said(aside[0], words) or paid and titled) else aside
        around = 0.3 * (AROUND.search(heading) is not None)
        back = 0.2 * bool(aside)
        if whose and not why and (where := place(heading)) and not _said(where, words):
            back += 0.3  # 问耐克的直营收入，北美那一节里写的是北美的
        lines = readable.tidy(chunk["body"])
        before = _before(lines)
        best: _Line | None = None
        quarter: _Line | None = None
        reason: _Line | None = None
        for line, starts, unit, end, more in windows(lines, words):
            if _LEFT_BLANK.search(line, unit.start, end):
                continue
            cells = row(line)
            in_table = cells is not None and bool(cells.values)
            told = titled | _said(line[unit.start:end], words)
            above = _parents(lines, unit.line) if whose else ()
            over = _said_above(above, words)
            under = over - told
            told |= under
            if only is None and len(told) < len(words):
                told |= _in_rows(lines, unit.line, words)
            # 讲前景的那一节，写的一句说的是以后，表里的一行是已经卖了多少：美的分地区的收入在「展望」下面。
            score = sum(weights[number] for number in told) / sum(weights) - back - around * (not in_table)
            if whose and (not told & whose or totals - told) or rated and not told & rated:
                score -= 0.3
            if not why:
                score -= max(_as_a_reason(line[unit.start:end], words, asked - titled) for asked in (whose, rated))
            costs = _OF_COST.findall(" ".join(cells.names)) if whose and in_table else []
            if (above or costs) and _reports_another(" ".join((*above, *costs)), line, words):
                score -= 0.4
            if portion and not _shared_out(line, unit.start, end, words, whose, (heading, *above)):
                score -= 0.5
            if cells is None and not why and _not_its_volume(line[unit.start:end], words):
                score -= 0.7
            if (whose or only and not paid and cells is None) and not why:  # 问的是一个数
                if FIGURE.search(line, unit.start, end) is None:  # 没写是多少
                    score -= 0.2
                elif whose and cells is None and not (
                    all(_counts(line[unit.start:end], forms) for forms in words if TOTALS.fullmatch(forms[0]))
                    and not any(
                        _of_the_company(line[unit.start:end], words[number], [words[one] for one in whose])
                        for number in totals | rated)
                    if _CHINESE.search(_GLOSS.sub("", line))
                    else _reports(line[unit.start:unit.end], words, " ".join(forms[0] for forms in words))
                ):
                    score -= 0.7  # 这一句报的是别的数
                elif whose and cells is None and any(
                        _in_passing(line[unit.start:end], words[number], [words[total] for total in totals])
                        for number in whose - titled):
                    score -= 0.3
            if counting:
                names = name_above(lines, unit.line)
                worth = _counted(line, unit.start, end, words, money=names is not None and "元" in lines[names])
                if not worth:
                    continue
            elif paid:
                worth = None if footnote(line) else payout.worth(line, starts, unit.start, end, cells)
                if worth is None:
                    continue
            else:
                below = _under(lines, unit.line)
                worth = _worth(line, starts, unit.start, end, words, titled | under, only, heading, below, alone)
                if only and only.per_sales and not only.rated(line, unit.start, end, below):
                    worth -= 0.25  # 没写占几成的，先往前几份找写了的
                # 附注里说了是多少的，和报表上那一行一样好：谷歌的在手订单、Meta 的递延收入最近一季只写在附注里。
                if aside and only and only.held and only.reported(line, unit.start, end) and not cells:
                    worth += 0.2
                if aside and not why and len(told) == len(words) and any(
                        _IS_SALES.fullmatch(words[number][0]) for number in under):
                    worth += 0.1  # 各块业务卖了多少，美股常常只在附注里有一张表：「Net Sales：」下面一行一块
                theirs = [words[number] for number in whose]
                if portion:
                    worth += 0.1 * (in_table and _alone(cells.label))
                elif whose and in_table:
                    given = _given(cells, words, titled, over, theirs)
                    worth += given + 0.1 * (given > 0 and _of_kinds(lines, theirs))
                elif whose and cells is None and not why:
                    worth -= 0.1 * any(_beside_another(line[unit.start:end], forms) for forms in theirs)
                if whose and not items and any(
                        _always(_ITEM, line[unit.start:end], words[number]) for number in totals):
                    worth -= 0.15
                if whose and len(told) == len(words) and any(_IS_SALES.fullmatch(forms[0]) for forms in words) and any(
                        _shares(line[unit.start:end].casefold(), words[number]) for number in whose):
                    worth += 0.25  # 「2-nanometer accounted for 8% of total revenue; 3-nanometer accounted for 33%」
            if longer and not paid and of_a_quarter(heading, lines[:unit.line], line, unit.start, end):
                # 问指标的，先给一年的数，哪怕只有表里的一行；问一块业务的，讲了为什么的那一季比光一个数好懂。
                worth -= 0.35 if only else 0.2
            opens = unit.line, before[unit.line] + readable.measure(line[:unit.start])
            # 分一样的，从头摆起的一行在前；「Gross profit」里也有 profit，看经营利润那一行。
            later = whose and in_table and 0.5 * (not gross and _GROSS.search(cells.label) is not None) + 0.25 * (
                unit.start > 0) or 0
            # 几次分红各写一句的，最近的在前面。
            rank = round(score + worth, 2), 0 if paid else -more - later
            this = _Line(rank, at, opens, line[unit.start:unit.end])
            if best is None or this.rank > best.rank:
                best = this
            if _QUARTER.search(this.near) and (quarter is None or this.rank > quarter.rank):
                quarter = this
            if worth > 0 and (reason is None or this.rank > reason.rank) and _explains(
                    line, starts, unit.start, end, words, titled, bool(noted(chunks, at, line))):
                reason = this
        if best is None:
            continue
        # 三个月、九个月各写一句，原因接在九个月那一句后面（AMD 的数据中心）：没说要一整年的，从三个月的那一句看起。
        if (quarter and not (longer or paid) and quarter.rank[0] >= best.rank[0] - 0.3
                and _LONGER.search(best.near) and not _QUARTER.search(best.near)):
            best = quarter._replace(rank=best.rank)
        every.append((best, reason))
    return every


def _as_a_reason(said: str, words: Sequence[Sequence[str]], whose: Collection[int]) -> float:
    """问阿里云赚多少，「经营利润……同比增长443%，主要归因于淘宝闪购和云业务的经营业绩改善」报的是整个公司的，云只是
    原因：扣多少分。后面写着它的数的，只扣一点：「Revenues were $127.6 billion, …… primarily driven by an increase
    in Google Cloud revenues of $15.6 billion」，不如一上来就说它的那一句。whose 是问哪一块业务的那几个词，或者问的率：
    「经营亏损率……的显著改善主要由于毛利率上升」没说毛利率是多少。"""
    folded = said.casefold()
    first = min((at for number in whose for form in words[number] if (at := _find(folded, form)) >= 0), default=-1)
    if first < 0 or CAUSE.search(said[:first]) is None:
        return 0.0
    stop = _STOP.search(said, first)
    return 0.1 if FIGURE.search(said, first, stop.start() if stop else len(said)) else 0.6


def _parents(lines: Sequence[str], at: int) -> tuple[str, ...]:
    """表格的这一行归在哪一行下面：「Operating Income：」下面一行一块业务，「AWS：」下面一行一样数。小标题连着两行的，
    两行都是：「Revenues：」「Insurance and Other：」下面是「Insurance premiums earned」。没有小标题的，是表格前面引出它
    的那一句：「The following table shows net sales by category:」。不是表格的行，是空的。"""
    cells = row(lines[at])
    if cells is None or not cells.values:
        return ()
    for number in range(at - 1, -1, -1):
        line, cells = lines[number], row(lines[number])
        if cells and not cells.values:
            over = row(lines[number - 1]) if number else None
            return (over.label, cells.label) if over and not over.values else (cells.label,)
        if cells is None and not NAME_ROW.fullmatch(line):
            # 「… net sales by merchandise category; sales from e-commerce sites have been allocated to …:」只看前半句。
            return (line.partition("; ")[0],) if line.rstrip().endswith((":", "：")) else ()
        if line.startswith("（接上表"):
            return (line,)
    return ()


def _said_above(above: Iterable[str], words: Sequence[Sequence[str]]) -> frozenset[int]:
    """这几行上写着问的哪几样。问毛利率的，「Gross margin〔毛利〕：」下面是一笔一笔的钱，不是它。"""
    return frozenset(
        number for line in above if not _RECONCILES.search(line) for number in _said(line, words)
        if not (words[number][0].endswith("率") and _is_an_amount(line.casefold(), words[number])))


def _amounts_to(what: re.Pattern, said: str, words: Sequence[Sequence[str]], titled: frozenset[int]) -> bool:
    """写着问的这块业务卖了多少钱（what 是 _SOLD_FOR）、毛利多少（_LEFT_AFTER_COST）。说的是整个公司的（「营业总收入
    368.71亿元，……主要受消费电器业务同比下降影响」）、别的数（「经调整EBITA为人民币8,838百万元，……主要是由于收入增长」）
    不算。小标题里写着的几样（titled），不用再写一遍。"""
    whose = [forms for number, forms in enumerate(words) if number not in titled and not TOTALS.fullmatch(forms[0])]
    return any(
        all(mentions((_CLAUSE.split(said[:amount.start()])[-1] + amount[0]).casefold(), forms) for forms in whose)
        for amount in what.finditer(said))


def _given(
    cells: Row, words: Sequence[Sequence[str]], titled: frozenset[int], under: frozenset[int],
    theirs: Sequence[Sequence[str]],
) -> float:
    """表格的这一行报的就是问的那个数，加多少分：哪块业务、哪样数，行名、列名、归在的那一行（under）上都写着，格子里是一笔钱，
    问率的是百分之几。只写在小标题里的收入也算；利润不算，那一节里头几行常常是收入。写着业务名的那一格里还有别的（问手机的
    「手机×AIoT」，问美国的「United States and Canada」，一列一块业务的「手机部件、组装及其他产品」），少加一点。"""
    asked = next(
        (number for number, forms in enumerate(words) if TOTALS.fullmatch(forms[0]) or forms[0][-1] in "利率"), None)
    if asked is None:
        return 0.0
    amounts = [_AN_AMOUNT.fullmatch(value) is not None for value in cells.values]
    if words[asked][0][-1] == "率":
        if all(amounts) or not any("%" in value or "％" in value for value in cells.values):
            return 0.0
    elif not any(amounts) or words[asked][0][0] != "毛" and "利" in words[asked][0] and _GROSS.search(cells.label):
        return 0.0
    said = _said(cells.label, words)
    named = said | under | _said(_RATE_OF.sub("", " ".join(cells.names)), words) | (titled - {asked})
    if _IS_SALES.fullmatch(words[asked][0]):
        named |= titled
    if not said or len(named) < len(words):
        return 0.0
    called = [name for name in (cells.label, *cells.names) if any(mentions(name.casefold(), forms) for forms in theirs)]
    return 0.2 if all(map(_alone, called[:1] or (cells.label,))) else 0.12


def _alone(label: str) -> bool:
    """行名写的只是一样东西：问手机，「智能手机」是，「手机×AIoT」不是；「United States and Canada」不只是美国。"""
    return _JOINED.search(_ASIDE.sub("", label)) is None


def _of_kinds(lines: Sequence[str], theirs: Sequence[Sequence[str]]) -> bool:
    """问快递，表里「时效快递」「经济快递」各一行：这张表比只说其中一样的一句答得全。"""
    labels = {_KIND_OF.sub("", _ASIDE.sub("", cells.label).casefold().strip())
              for cells in map(row, lines) if cells and cells.values}
    return len(theirs) == 1 and any(
        sum(label.endswith(form) and label != form for label in labels) > 1 for form in theirs[0])


def _beside_another(said: str, forms: Sequence[str]) -> bool:
    """头一次提到它，是和别的并在一起说的：「批发、零售及电商渠道收入均较去年同期有所上涨」。"""
    folded = said.casefold()
    at = min((at for form in forms if (at := _find(folded, form)) >= 0), default=0)
    return re.search(r"(?:[及和与、]| and )$", folded[:at]) is not None


def _shared_out(
    line: str, start: int, end: int, words: Sequence[Sequence[str]], whose: frozenset[int], above: Sequence[str],
) -> bool:
    """写着这块业务占整个公司收入的几成。成本、利润占收入几成的（「营业成本占收入的比例」「经营溢利」那张表的「占收入百分比」）、
    占它自己收入几成的（「As a percentage of segment revenue」）都不是。above 是小标题、归在的那几行。"""
    cells, theirs = row(line), [words[number] for number in whose]
    if cells and cells.values:
        about = " ".join((above[0].rsplit(" › ", 1)[-1], *above[1:], cells.label)).casefold()
        kinds = {number for number, (_asked, says) in enumerate(_KINDS) if says.search(_STATEMENTS.sub("", about))}
        if kinds and 0 not in kinds or not all(mentions(cells.label.casefold(), forms) for forms in theirs):
            return False
        named = any(map(_PORTION_COLUMN.search, above[1:]))  # 「the percentage of total net operating revenues …:」
        return any(
            re.search(r"\d", value) and not _OTHER_PORTION.search(name) and (
                _PORTION_COLUMN.search(name) or named and (value.endswith(("%", "％")) or name.endswith(("%", "％"))))
            for name, value in zip(cells.names, cells.values, strict=True))
    said = line[start:end]
    if any(_shares(said.casefold(), forms) for forms in theirs):
        return True
    for portion in _PORTION.finditer(said):
        before = _CLAUSE.split(said[:portion.start()])[-1].casefold()
        at = max((before.rfind(form) for forms in theirs for form in forms), default=-1)
        if at >= 0 and all(mentions(before, forms) for forms in theirs) and not _KINDS[2][1].search(before, at) and (
                not re.search("利|亏损", before[at:])):
            return True
    return False


def _reports_another(above: str, line: str, words: Sequence[Sequence[str]]) -> bool:
    """这一行归在「Net revenues：」下面，问的是利润：报的是别的数。行上、小标题上写着问的那样的不算，「Card income」是
    一样收入；会员费、授权费收多少差不多就赚多少，也不算。"""
    if any(_ALL_EARNED.search(forms[0]) for forms in words):
        return False
    said = {number for number, (_asked, says) in enumerate(_KINDS) if says.search(above)}
    asked = _kinds_asked([forms for forms in words if TOTALS.fullmatch(forms[0])])
    label = _FEES.sub("", line.partition("：")[0])
    return bool(said and asked) and not said & asked and not any(_KINDS[number][1].search(label) for number in asked)


def under(body: str, near: str, groups: Groups) -> tuple[str, ...]:
    """near 是表格的一行，问的几样里有一样只写在它归的那一行上（_parents）：那一行。单看「AWS：$17,773」，不知道说的是
    收入还是利润，要一起摆。"""
    lines = readable.tidy(body)
    at = next((at for at, line in enumerate(lines) if near in line), None)
    words = [[form.casefold() for form in forms if form] for _weight, forms in _in_english(({"body": body},), groups)]
    missing = frozenset(range(len(words))) - _said(near, words)
    # 问的是利润，上面写的是「Revenues：」「Gross margin〔毛利〕：」，更要摆出来：下面报的是哪一种数。
    total = any(TOTALS.fullmatch(words[number][0]) for number in missing)
    return () if at is None else tuple(
        line for line in _parents(lines, at) if _said_above((line,), words) & missing
        or total and any(says.search(line) for _asked, says in _KINDS))


def _in_rows(lines: Sequence[str], at: int, words: Sequence[Sequence[str]]) -> frozenset[int]:
    """「折旧摊销」有的公司分两行记（「Depreciation」「Amortization of intangible assets」）：这一行记的是其中一样，
    挨着的几行里记着别的几样的，也算写到了。"""
    said: frozenset[int] = frozenset()
    for near in (lines[at:at + 4], lines[max(at - 3, 0):at + 1][::-1]):
        for line in near:
            cells = row(line)
            if cells is None or not cells.values:
                break
            said |= _said(cells.label, words)
    return said


def _under(lines: Sequence[str], at: int) -> str:
    """表里这一行下面的一行。「每股盈利：」和「基本」中间夹着的「（以每股人民币元列示）：」不算。"""
    return next((line for line in lines[at + 1:at + 3] if not _UNIT_ROW.fullmatch(line)), "")


def _explains(
    line: str, starts: int, start: int, end: int, words: Sequence[Sequence[str]], titled: frozenset[int], marked: bool,
) -> bool:
    """这几句讲的是它，又讲了原因。讲运费降了、到末尾才提到海外收入的不算，海外收入只是别的事的原因也不算。表里的一行，
    「变动原因」那一格写了的算，表下面有一条注讲了的（marked）也算；别的格里有这几个字的不算（「分部间抵销」是科目）。"""
    cells = row(line)
    if cells and cells.values:
        said = _said(cells.label, words)
        return bool(said) and len(titled | said) == len(words) and (cells.reasoned or marked) and (
            len(words) > 1 or _just(line, cells.label, words[0]))
    if CAUSE.search(line, starts, end) is None:
        return False
    said = line[start:end]
    at, _after = _first(said.casefold(), words)
    return up_front(line[starts:start + at]) > 0 and len(titled | _said(_AS_CAUSE.sub(" ", said), words)) == len(words)


def _just(line: str, label: str, forms: Sequence[str]) -> bool:
    """这一行记的就是它，没多出别的字：「固定资产清理」不是固定资产，「Accumulated depreciation」不是折旧。

    问「收入」的，是「营业总收入」；问「利润」的，是「归属于上市公司股东的净利润」。
    """
    if TOTALS.fullmatch(forms[0]):
        return ("收入" if "收" in forms[0] else "利润") in rows(line)
    name = _ASIDE.sub("", re.split("[：:]", label)[-1]).casefold().strip()
    if not name.isascii():  # 「家电制造：项目 折旧」
        name = name.split()[-1]
    return any(_JUST.fullmatch("|".join(name.split(form, 1))) for form in forms if form in name)


def _not_its_volume(said: str, words: Sequence[Sequence[str]]) -> bool:
    """问它的销量、产量，这几句说的是整个行业的（「中国家用空调行业总销量为1.50亿台」）、它一样产品、一个地方的，或者没说
    是多少：「销量排名第一」「因销量下降减少收入 4.80 亿元」。"""
    folded = said.casefold()
    others = [forms for forms in words if not VOLUME.fullmatch(forms[0])]
    for forms in words:
        if not VOLUME.fullmatch(forms[0]) or not mentions(folded, forms):
            continue
        at, after = _first(folded, [forms])
        if not _CHINESE.search(_GLOSS.sub("", said)):  # 英文，「volume〔销量〕」
            # 「Unit case volume growth is a key metric」没说是多少。
            if (_SHIPPED.match(folded, at) or CAUSE.search(said, 0, at)
                    or FIGURE.search(said[after:].split(". ")[0]) is None):
                return True
            # 说的是占收入几成的、一个地方的（「Unit case volume in Latin America」「In Asia Pacific, volume …」），问的
            # 就是那一样、那个地方的才算。
            if _OF_SALES.match(said, after):
                return not any(_ITS_SHARE.match(folded, there + len(form)) for one in others for form in one
                               if (there := _find(folded, form)) >= 0)
            if place := _SOMEWHERE.match(said, after):
                return not any(mentions(folded[place.end():place.end() + 40], one) for one in others)
            if place := _PLACE_FIRST.search(said[:at]):
                return not any(mentions(place[0].casefold(), one) for one in others)
            return folded.endswith(("segment’s ", "segment's "), 0, at) and not (
                others and all(mentions(folded, one) for one in others))
        clause, rest = re.split("[，。；]", said[:at])[-1], re.split("[，。；]", said[after:])[0]
        if _NO_VOLUME.search(rest) or not _A_FIGURE.search(rest) and not _UNITS.search(said) or rest.startswith("、"):
            return True
        of_one = _ONE_PRODUCT.search(said[:at]) or _A_CODE.search(clause) or _A_HIT.match(said, after)
        if of_one and any(_A_CODE.match(form) and form in clause.casefold() for others in words for form in others):
            of_one = None  # 问的就是这一款
        if (_OTHERS_VOLUME.search(clause) or of_one) and not _OURS.search(clause):
            return True
    return False


def of_a_quarter(heading: str, above: Sequence[str], line: str, start: int, end: int) -> bool:
    """line[start:end] 说的只是一个季度的。自己没写哪一期的（「经营现金流为 26 亿元」），看前面最近写着的是哪一期：
    同一段前面、上面几行（表格的行看表名）、标题。"""
    cells = row(line)
    a_row = cells is not None and bool(cells.values)
    if a_row:  # 列名只写「2025」的，是一年还是一季看表名
        said, before = " ".join(cells.names), [heading, *(name for name in above if NAME_ROW.fullmatch(name))]
    else:
        said, before = line[start:end], [heading, *above, line[:start]]
    if _QUARTER.search(said) or _LONGER.search(said):
        return _LONGER.search(said) is None
    if _YEAR_ALONE.search(said) and not a_row:
        return False
    for text in reversed(before):
        quarter, longer = (max((one.end() for one in kind.finditer(text)), default=0) for kind in (_QUARTER, _LONGER))
        if quarter or longer or not a_row and _YEAR_ALONE.search(text):
            return quarter > longer
    return False


def _counted(line: str, start: int, end: int, words: Sequence[Sequence[str]], *, money: bool = False) -> float:
    """问有多少的：这几句里数着它的，说的又是一共有多少的，分高。没数着的是 0，不摆。money：表里的数是钱（「飞机」那一行
    是买飞机花了多少，不是有几架）。"""
    forms = [form for forms in words for form in forms]
    cells = row(line)
    if cells and cells.values:
        if not any(char.isdigit() for value in cells.values for char in value):
            return 0.0  # 「母公司在职员工的数量：-」
        # 行名就是它（「Employees」），或者写着它的数量（「国内：报告期末经销商数量 2,353」）。「研发人员占员工总数的
        # 比例」「应付职工薪酬……变动原因 员工数量下降」「Profit sharing bonus to employees」都没说有多少员工。
        name = cells.label.casefold()
        label = re.sub(r"[（(〔].*|[⁰¹²³⁴⁵⁶⁷⁸⁹⁽⁾#*]", "", name).strip()
        if not money and label.endswith((*forms, *(form + "s" for form in forms))) and not _GIVEN_TO.search(label):
            return 0.8
        heads = " ".join((name, *cells.names)).casefold()
        return (0.8 + 0.1 * bool(_IN_ALL.search(label))) * (
            "占" not in name and mentions(heads, forms) and _A_COUNT.search(heads) is not None)
    folded = "" if footnote(line) else line[start:end].casefold()
    adding = any(_ADDED.search(form) for form in forms)  # 问的就是新开了多少家
    best = 0.0
    for form in forms:
        at = _find(folded, form)
        while at >= 0:
            of = _COUNT_OF.search(folded, max(0, at - 48), at)
            first = of.start() if of else at
            if (of or _COUNT_IS.match(folded, at + len(form))) and (
                adding or not _ADDED.search(folded, max(0, first - (12 if of else 4)), at)
            ):
                near = folded[max(0, first - 40):at + len(form) + 40]
                best = max(best, 0.7 + 0.1 * bool(_HOLDS.search(near)) + 0.1 * bool(_IN_ALL.search(near)))
            at = folded.find(form, at + 1)
    # 「服务内部员工近20万」是客户的员工，「1.4万个员工自建智能应用」数的是应用：说自己有多少人的，写着截至哪天、共有。
    return 0.0 if best < 0.75 and "员工" in forms else best


def windows(lines: Sequence[str], words: Sequence[Sequence[str]]):
    """写着问的词的每一句，连着同一段里后面几句，凑到一屏为止。太长的一句断成了几截，从写着词的那一截看起。

    给的是（哪一行, 这句话从哪开始, 从哪一截看起, 看到哪, 后面连了几截）。
    """
    every = readable.units(lines)
    opens = 0
    for first, unit in enumerate(every):
        line = lines[unit.line]
        if not first or every[first - 1].line != unit.line or readable.finished(every[first - 1].of(lines)):
            opens = unit.start
        if not _said(unit.of(lines), words):
            continue
        for more, last in enumerate(every[first:]):
            if last.line != unit.line or more and readable.measure(line[unit.start:last.end]) > readable.SHOWN:
                break
            yield line, opens, unit, last.end, more


def _said(text: str, words: Sequence[Sequence[str]]) -> frozenset[int]:
    folded = text.casefold()
    return frozenset(number for number, forms in enumerate(words) if any(_find(folded, form) >= 0 for form in forms))


def mentions(folded: str, forms: Sequence[str]) -> bool:
    """写没写到这几种叫法里的一种。folded 是小写的正文。"""
    return any(form and _find(folded, form.casefold()) >= 0 for form in forms)


def _find(folded: str, form: str) -> int:
    """第一次写到的地方，没有是 -1。「非电商业务」讲的不是电商，「入境外国人」没说境外，research 里没有 search。"""
    at = folded.find(form)
    while at >= 0 and not _stands(folded, at, form):
        at = folded.find(form, at + 1)
    return at


def _first(folded: str, words: Sequence[Sequence[str]]) -> tuple[int, int]:
    """问的几个词里最先写到的那个，从哪到哪。"""
    return min((at, at + len(form)) for forms in words for form in forms if (at := _find(folded, form)) >= 0)


def _stands(folded: str, at: int, form: str) -> bool:
    before = folded[at - 1] if at else " "
    if not metric.is_it(folded, at, form):
        return False
    if folded.endswith("net operating losses〔经营", 0, at):  # 留着抵税的，「net operating losses」也是
        return False
    if not form[0].isascii():
        return before != "非" and not folded.startswith("入境外", at - 1) and not (
            form == "汽车" and folded[max(at - 2, 0):at] in ("理想", "小鹏", "蔚来")  # 公司的名字
            or form == "员工" and folded[max(at - 2, 0):at] in ("数字", "数智"))  # 软件，不是人
    if before.isascii() and before.isalnum():
        return False
    if form.startswith(("revenue", "net sales", "sales")) and (
            _COST_OF.search(folded, max(at - 60, 0), at) or _NOT_YET.search(folded, max(at - 30, 0), at)):
        return False
    if form == "operating loss" and folded.endswith("net ", 0, at) and folded.startswith("es", at + len(form)):
        return False
    if form == "u.s." and folded.startswith((" dollar", " gaap", " treasur"), at + 4):  # 币种、会计准则，不是地方
        return False
    after = folded[at + len(form):][:2]
    return len(form) > 3 or re.match(r"s?(?![a-z])", after) is not None  # AI 不是 aim，GPU 也写 GPUs


def up_front(before: str) -> float:
    """它前面写了多少字：打头就是它的是 1。"""
    return max(0.0, 1 - readable.measure(_WHEN.sub("", before)) / _LEAD)


# 列名前后带着是哪一期的：「本期销售量」「快报销量 本报告期」「生产量 本期数」。
_OF_NOW = re.compile(r"^(?:本期|本报告期|报告期内?|本年度?|快报)| (?:本报告期|本期数?|本年度?|20\d\d年?)$")


def _names_it(column: str, forms: Sequence[str]) -> bool:
    """这一列记的就是它：单位、说是哪一期的字不算，写在最后的就是它（「按产品档次 系列酒」「产能（万吨）」）。"""
    name = _OF_NOW.sub("", _ASIDE.sub("", column).casefold()).split()
    return bool(name) and any(name[-1] == form for form in forms)


def _worth(
    line: str, starts: int, start: int, end: int, words: Sequence[Sequence[str]], titled: frozenset[int],
    only: metric.Metric | None, heading: str, below: str, alone: bool,
) -> float:
    """这几句有多像在讲它。说的是别的事、到末尾才提到它的（「行政开支增加，主要由于可灵……」），里面的数和原因打对折。"""
    cells = row(line)
    if only and cells and not cells.values and (under := row(below)) and under.values:
        # 「每股盈利（每股人民币元）：」下面才是「－基本」「－摊薄」两行。
        return 0.25 * bool(_said(cells.label, words)) - 0.2 * only.row_off(cells.label, under.names, heading, "")
    if cells and cells.values:
        # 「合并资产负债表」里问「合同负债」，要的是合同负债那一行，不是合同资产。
        said = _said(cells.label, words)
        if cells.why and not said and not _said(" ".join(cells.names), words):  # 只在解释别的数的原因时提到
            return 0.0
        # 「直销：营业收入 520 亿元；营业成本 37 亿元」，问直销收入的就是这一格。
        columns = " ".join(cells.names)
        # 「金额 5,804,829；占总收入之百分比 38.1」：旁边写着占收入几成的那笔钱，就是收入。
        money = any(map(_AN_AMOUNT.fullmatch, cells.values))
        shared = only is None and money and "占" in columns and _PART_OF.search(columns) is not None
        if only is None and not any(_PART_OF.match(form) for forms in words for form in forms):
            columns = (_RATE_OF if money else _PART_OF).sub("", columns)
        cell = len(words) > 1 and bool(said) and len(said | _said(columns, words)) == len(words)
        named_here = (cell or len(titled | said) == len(words)) and not _TRANSLATED.search(cells.label)
        off = only.row_off(cells.label, cells.names, heading, below) if only else 0.0
        # 「研发投入」这一节的表里是 53.6 亿元，费用表里的「研发费用」是 44.4 亿元：标题写着读者说的那一样的，就是它。
        section = only is not None and words[0][0] in cells.label and (only.held or words[0][0] in heading)
        just = len(words) == 1 and _just(line, cells.label, words[0])
        best = section or cell or (only.summed_up(cells.label) if only else just)
        # 同一个数，写着为什么变的那张表先摆。只写变了百分之几、没写是多少的不先摆；问占收入几成的（「销售费用率」），
        # 金额和原因都不是答案；一次问几样的，先看哪一段几样都有。
        told = alone and cells.reasoned and (just or len(words) > 1) and any(
            map(_AMOUNT.match, cells.names)) and not (only and only.per_sales)
        # 写在列名上的就是它：「电池系统（GWh）：产能 525；产能利用率 94.86%」「主营业务收入：按产品档次 系列酒 179」。
        if only is None and len(words) == 1 and not said and any(
                _names_it(name, words[0]) and re.search(r"\d", value)
                for name, value in zip(cells.names, cells.values, strict=True)):
            return 0.32 + 0.05 * (_ALL_OF_IT.fullmatch(cells.label) is not None)
        exact = 0.1 * (cell or len(said) == len(words))
        # 「The following tables set forth revenue by segment:」下面「Infrastructure software：31,634；27,029」：项目名
        # 是问的那块业务，标题、归在的那一行写着收入，报的就是它。利润不行：标题写着「利润表」，头几行是收入。
        by_part = 0.12 * (only is None and not exact and bool(said) and money and any(
            _IS_SALES.fullmatch(words[number][0]) for number in titled))
        # 问的是率，这一行是一笔一笔的钱。
        amount = 0.2 * (only is None and any(forms[0].endswith("率") for forms in words)
                        and all(map(_AN_AMOUNT.fullmatch, cells.values)))
        return (0.15 + named_here * (0.15 + exact + by_part + 0.03 * shared + 0.07 * told) + 0.02 * best - 0.2 * off
                - amount)
    if footnote(line):
        return -0.5
    if _CELLS.match(line) or cells and not re.search("[，,。]", line):  # 表格里的小标题
        return 0.0
    if len(line) <= _LISTED and not re.search(r"[\d，。；：,;:.]", line):  # 「• Comparable coffeehouse sales」
        return 0.0
    if line[start:end].rstrip().endswith(("...", "…")):  # 当面说的，被人接过去了，这一句没说完
        return 0.0
    at, after = _first(line[start:end].casefold(), words)
    if _DEFINED.match(line, start + after):  # 「直销渠道指线下自营门店、i茅台平台……」
        return 0.0
    if _SET_ASIDE.match(line, start + after) and not any(_SET_ASIDE.match(form) for forms in words for form in forms):
        return 0.0
    said = line[starts:end]
    lead = up_front(line[starts:start + at])
    if only and (reported := only.reported(line, start, end)):  # 「……净溢利为18.16亿元，净利率为11.9%」
        clause, quoted = reported
        lead = max(lead, up_front(clause) - (0.5 if quoted else 0.3))
    if _COUNTS_IT.match(line, start + after) and any(VOLUME.fullmatch(forms[0]) for forms in words):
        # 「2026年第三季度，随着新车型上市，我们的新车交付量达到 100,975 辆」
        lead = max(lead, up_front(re.split("[，；]|, | and ", line[starts:start + at])[-1]) - 0.2)
    if summed := only is not None and only.sums(line, start, end):
        lead = max(lead, 0.8)
    if only is None and _BY.search(line, starts, start + at):
        lead = max(lead, 0.6)
    why = CAUSE.search(said) is not None
    told = 0.1 * why
    if FIGURE.search(said):
        change = CHANGE.search(said) is not None and not _LAST_QUARTER.search(said)
        sales = only is None and _SALES.match(line, start + after) is not None
        told += 0.1 + 0.1 * change + 0.1 * why + 0.1 * sales
        # 问收入、利润的，写了是多少的先摆，只写了变了百分之几的在后。
        told += 0.2 * (only is None and any(
            TOTALS.fullmatch(forms[0]) and _amounts_to(_MADE if "利" in forms[0] else _SOLD_FOR, said, words, titled)
            for forms in words))
    off = only.off(line, start, end, heading) if only else 0.0
    told += 0.1 * (summed or only is not None and only.defined(said))
    return 0.3 * lead + told * (0.5 + 0.5 * lead) - 0.45 * off
