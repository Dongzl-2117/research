"""读问题：词典里没有的词，看它在库里是不是总这么写，来认。

分词的词典老，「内卷」「能力圈」「续费率」「胖东来」「大模型」都没有，切出来是一个词加一个单字，或者一串单字。
单个字在索引里搜不全，以前一律扔掉：「能力圈」只按「能力」找，「续费率」按「费率」找，「反内卷」一个词都不剩，
一条也搜不到。往词典里加词要全库重切，加完这一批还有下一批。库里的原文就是现成的词典：「能力」后面紧跟着「圈」的
有六百块，比碰巧多得多，那就是一个词。

一截有多紧：这几个字连着写的块数，除以从中间断开、两边各写各的、碰巧落在同一块里的块数；几处能断开的取最松的那处。
这里只看切词的结果和库里的块数（written），不连库、不调模型。
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from itertools import pairwise

# 能单独拿去找的几种词性：名词、动词、形容词、成语、简称、习用语、未知词、外文和数字、状态词、区别词、词根、处所词。
KEEP_TYPES = frozenset("nvaijlxezbgs")
# 连词、介词（和、与、在、对）：只把前后连起来，不修饰后面那个字。「和顶」「对酒」不成词。
LINKING_TYPES = frozenset("cp")
# 词典标成动词，写的多半也是「和」：「开市客跟山姆」。
WITH = frozenset("跟")
# 这几个字常和后面那个词的头一个字切成一截：「对大模型」切成「对大」「模型」，「商家和平台」切成「和平」「台」。
HEADS = frozenset("和与跟同比对向从把被给在")
# 词典里是一个词（前两个是地名），问句里是两个字：「信息流里加广告」「广告云和 AI」「店开得多」。
PARTED = frozenset(("里加", "云和", "开得"))
# 词典标错了词性的：标成代词的「本地」，前后的字到它就断开，「本地生活」只剩「生活」。它是修饰后面那个词的。「要是茅台
# 降价会怎样」的「要是」和「如果」一样，标成了名词。
KINDS = {"本地": "b", "要是": "c"}
# 副词（不、更、最、还）：修饰紧跟着的那个字。
ADVERB_TYPE = "d"
# 的、了、吗、啊、他、什么：前后的字到这里断开。
BREAKING_TYPES = frozenset("uyewr")
# 数词、量词。
NUMBER_TYPES = frozenset("mq")
# 名字后面跟着的一个字是哪几种词性，才和名字合成一样东西：名词、量词（「微信群」的「群」）。
TAIL_TYPES = frozenset("nq")
# 名字后面是这几个字的，说的还是它：茅台卖的就是酒，讲腾讯投了谁、讲谷歌那桩官司的，不一定写「腾讯系」「谷歌案」。
OWN = frozenset("酒水系案")
# 哪两个词中间都能夹的几个动词，词典标的词性和实打实的动词一样。
PLAIN = frozenset("是有能会要可想让给被把得看说讲谈问没")
# 说一样东西会怎样的字，常和它的末一个字切成一截：「无人机会」切成「无人」「机会」，「确定性能」切成「确定」「性能」。
MODALS = frozenset("会能都在有对")
# 前后是两截话：「没有垄断就没有定价权」「便宜才是硬道理」。不跟哪一边并成一个词。
THEN = frozenset("就才")
# 说能不能、要不要、什么程度、做没做完的字，自己没有要找的意思。连着旁边的字是半句话：「多久能回本」「要去讨好网民」
# 「开了又关」「太高了」。库里写「能回本」的 39 块，写「回本」的 220 块，带着它漏掉大半，又因为少见显得最要紧。
EMPTY = frozenset("是有能会要想敢肯来去还都也又很最更太越挺把被让给在就才了着过的得")
# 「去库存」「去杠杆」「去中心化」说的是把它减掉，是一个词；「去越南」「去山姆」「去医院」是到那儿去，找后面那个词：库里
# 写「去越南」的 8 块，写「越南」的 431 块。
LESS = frozenset(("库存", "产能", "杠杆", "中介", "中间商", "风险", "泡沫", "广告", "水印"))
# 「是门好生意」「一家好公司」的量词，不和后面的字并。
MEASURES = frozenset("门家个种位款类场笔份")
# 说得含糊的多少。「跌了一半」的「一半」不算。
VAGUE = frozenset(("一下", "一些", "一点", "很多", "许多", "不少"))
# 跟在动词后面说做成没做成、往哪边去：「做起来」「打下来」连着前面那个字找，光一个「起来」什么也没说。
AFTER = frozenset((
    "起来", "下来", "下去", "上来", "上去", "出来", "出去", "进来", "进去", "回来", "回去", "过来", "过去", "不了"))
# 跟在一个词后面只说在哪儿：「朋友圈里」「能力圈外」找的还是前面那个词。
PLACES = frozenset("里中上下内外")
# 只说什么时候、是不是新的。
WHEN = frozenset("年月周日天新")
# 去掉它意思就反了的副词。别的副词（太、越、更、都）去掉，要找的还是那件事。
NEGATIVE = frozenset("不没未无非")
# 「是不是」「会不会」「贵不贵」「重要不重要」：在问是不是这么回事，要找的是「是」「会」「贵」「重要」。
EITHER = re.compile(r"([\u3400-\u9fff]{1,2})[不没]\1")
# 「永辉改了以后有没有变好」：留一个「有」，切成「有变」「好」。「有没有人」的「人」是谁都行，照旧。
_ANY = re.compile("有没有(?!人)")
# 问句里只带着口气、说不出在问什么的几个字，切词以前先拿掉。拿它们去找，「什么样的管理层值得信任」头一条是官方通稿里的
# 「值得信任」；留在句子里还会把旁边的字切错，「餐饮这门生意为什么难做」切成「门生」「意为」，「塔斯汀凭什么」切成
# 「塔斯汀凭」。「跌到底了」「的话题」不算。
FILLER = re.compile(
    r"为什么|(?:依靠|凭借?|靠)什么|是?什么意思|是什么|出了?什么(?:问题|事|状况)|值得|需要|能够|究竟|才算"
    r"|这门|一家公司|能?看得?出来?(?=什么|哪些)"
    r"|(?<![跌降杀探触走一])到底|的话(?![题语剧费筒术])")

# 「怎么看」。「看」和后面的字是一个词的不算：问办法的（「怎么看懂」「怎么看不出」）、说样子的（「怎么看上去」）、
# 问看多看空的。「怎么看出海」「怎么看到店」「怎么看清仓」「怎么看待遇」算。
_LOOK = (
    r"(?:怎么|怎样|如何|咋)看(?:待(?!遇))?+"
    r"(?![不得]?(?:[懂见着]|出(?![海口行租境货厂版])|到(?![店家期])|清(?![仓洁算]))|[不得]?起来|[不得]起|上去"
    r"|[多空涨跌好](?![^\W_]))")
# 「方伟怎么看护城河」：问到「怎么看」就完了，后面那截是要找的东西，单独切。连着切会切成「看护」「城河」，「怎么看涨价」
# 切成「看涨」，「怎么看重资产」切成「看重」。后面没有别的字的（「小米怎么看呢」）不用断。
LOOKS = re.compile(_LOOK + r"(?=[^\W_])(?![的了呢啊吧吗嘛](?![^\W_]))")

# 「最近一季云收入增长多少」：说的是眼下哪一季，写那一季的文章里没有这几个字，要的是什么时候写的（Query.that_time）。
# 留着还会切成「季云」。「上一季度」光剩「季度」，也不用找。
THIS_QUARTER = re.compile(r"(?:(?:最近|近)的?(?:一|1)个?|[上这本](?:一|1)?个?)季度?(?![节后赛报])")

# 「每年分多少红」「降了几次价」：一个词拆开来问，切出来全是单字，都扔了，只剩公司名。合回去再切。12-24 在正式库上
# 一个个比过第一页，更准的才收；涨价、减仓、关店、开店、赚钱、亏钱合回去差不多，或者反而差一点。
# 「多少价值」「多少资金」里的后一半是另一个词，不合。
SPLIT = frozenset(("分红", "降价", "提价", "加价", "加仓", "融资"))
_SPLIT = re.compile(
    r"([分降提加融])(?:[了过](?:多少|好?几|[一两二三四五六七八九十]|\d{1,2}(?!\d))?|多少|几)[次回轮元块]?"
    r"([红价仓资])(?![值金本产库])")

# 「推荐几篇讲护城河的文章」要的是讲它的文章。拿「推荐」去找，头一条是「现在做推荐的是 AI」。「讲推荐算法的文章」
# 「方伟推荐过哪些书」里的是要找的。
_ARTICLES = re.compile(r"文章|帖子|[几一两三五十\d]\s?篇")
_SUGGEST = re.compile(
    r"^(?:(?:请|麻烦|帮忙|帮我|给我|求|想要?|能不能|能|可以|可否|有没有|有什么|有啥)\s?)*+推荐"
    r"(?!算法|系统|机制|引擎|位|过|信|人|官|股|语)(?:一下|给我|给|的|些|一些|点|[几一两三五十\d]+\s?篇|\s)*+"
    r"|(?<=文章|帖子)\s?推荐$")

# 「啥是护城河」「咋看企业文化」：问话的字按平常的写法认，不然「啥是护城河」整句当一个名字去找，一段也没有。
_SPOKEN = (
    (re.compile("啥子?"), "什么"),
    (re.compile("咋(?![呼舌])(?:么(?!样))?"), "怎么"),
    (re.compile("靠不靠谱"), "靠谱吗"),
)
# 「除了苹果谁还有定价权」「除了卖咖啡，瑞幸还靠什么赚钱」「茅台以外的白酒」：说的是哪一样不要。照打的字找，前六段都在讲
# 苹果的定价权。不要的那一样到标点、「以外」或者说别的（「还」「谁」）为止；认不出到哪儿为止的不动。
_BUT = re.compile(
    r"(?<![扣排清消解拆剔删免铲破废根驱])除[了去开](?P<thing>[^，,。；;？?！!]{1,14}?)"
    r"(?:(?:以外|之外)的?[，,\s]*|[，,\s]+(?=[^\W_])|(?=还|谁|哪|没|别的|其[他它余]|也|都|什么|怎么|为什么|靠什么))")
_OTHER_THAN = re.compile(
    r"^(?!意|预|计划|情理|想象|[中美国海]|大陆|本土)(?P<thing>[^，,。；;？?！!\s]{1,10}?)(?:以外|之外)的(?=[^\W_])")
_ONLY_ASKING = re.compile(
    r"(?:什么|哪[些家个里]?|谁|怎么样?|如何|可以|别的|其[他它余]|值得|学习|[还有能会要没吗呢的了是靠做卖买学人在]|[\W_])*+")
# 「小米的钱都是从哪赚的」「宁德时代的钱从哪来」问的是怎么赚钱。「百亿补贴的钱从哪来」不是。
_MONEY_FROM = re.compile(
    r"的?钱(?:都|主要|到底|是)*+(?:从哪[里儿]?[来赚挣]来?|怎么[来赚挣][来到]?|靠什么[来赚挣])的?(?![^\W_])")
# 「给我讲讲美团」「我想了解一下携程」「用大白话解释网络效应」：开头是在招呼人，要找的在后面。照打的字找，「告诉我
# 美团怎么赚钱」头一条写着「两个前高管告诉我」，「解释一下网络效应」头一条是主持人说「解释一下 Discord」。
#
# 一个一个往后认：招呼人的（_CALLS）、说怎么讲的（_PLAINLY），到要他做什么为止（_TELLS）；说了「想」「帮我」的，后面
# 光一个「看」「找」「了解」也是在招呼人（_WANTS）。没有要他做什么的一个字也不去：「我想买房」「能不能提价」
# 「可以看好吗」。
_CALLS = re.compile(
    r"[\s，,]*(?:(?P<wants>想(?!想|一下)要?|打算|帮忙|[帮给跟和为替]我|我要)|请(?![客教问假求])|麻烦|劳驾|能不能|能否"
    r"|可不可以|可否|可以|能|我们?|你(?!好)|先|再|来|也|还)")
_PLAINLY = re.compile(
    r"[\s，,]*(?:用?(?:大白话|人话|通俗|简单|简要|简短|详细|具体|深入|系统|全面|完整|仔细|好好|重点)"
    r"(?:易懂|明了|浅出)?[地的]?|用?[一两三几]句话)")
_JUST = r"(?:一下(?!子)|下(?![一半个游沉跌滑降单载场面周月次季注架])|(?=[\s，,：:]))"
_TELLS = re.compile(
    rf"[\s，,]*(?:(?P<verb>[讲说聊谈看查找搜问听学想算])(?:[一了]?(?P=verb)(?![题就都也])|{_JUST})"
    rf"|(?:介绍|总结|概括|归纳|梳理|整理|分析|剖析|解释|解读|科普|讲解|说明|列举|列出|[讲说]清楚)"
    rf"(?:{_JUST}|(?!师|框架|方法|工具|报告|能力|[书权费会不得过了的]|(?:一?家|一个)?公司))"
    rf"|(?:复盘|回顾|盘点|拆解|研究|评价|评估|点评|估算|预测|了解|学习|讨论|普及|请教){_JUST}"
    r"|举(?:几个|一?个|一些)?例(?:子)?(?:来)?(?:说明|说|讲讲)?|举(?:几个|一?个|一些)(?=.*例子)"
    r"|告诉我|教教?我|请问|请教|你好|您好|问个问题|有个问题)[\s，,：:。]*")
_WANTS = re.compile(
    rf"[\s，,]*(?:知道|了解|[弄搞](?:懂|明白|清楚?)|看(?![好空多涨跌懂中见出透清重淡守护病房店门得])|[找查搜问听讲说]"
    rf"(?![出到得的了过服法故]))(?:的是|到)?{_JUST}?[\s，,：:]*")
# 「开市客的会员费，帮我分析一下」「茅台 讲讲」「……，谢谢」：招呼人的话在末尾。
_CALLED_AFTER = re.compile(
    r"[\s，,。；;、]*(?:(?:请|麻烦|能不能|可以|能否|[帮给跟]我)\s?)*+(?:讲讲|说说|聊聊|谈谈|看看|[讲说聊谈看]一下"
    r"|(?:介绍|总结|分析|解释|解读|科普|梳理|概括|归纳|整理|说明|评价|讲解)一下)(?:吧|吗|呗)?[？?。！!]*$"
    r"|[\s，,。；;]*(?:谢谢你?|多谢|感谢)[\s！!。~～]*$")
# 「大家都说茅台好」「听说小米要做芯片」：谁说的不用找。「大家都说了什么」要找的就是说了什么。
_HEARD = re.compile(
    r"^[\s，,]*(?:我|最近)?(?:听说|据说)[\s，,]*"
    r"|(?:^|(?<=为什么)|(?<=为啥))(?:大家|很多人|不少人|人人|网上|别人|有人)?都(?:在)?(?:说|觉得|认为)(?![了过什的些到])"
    r"|^(?:大家|很多人|不少人|网上|别人|有人)(?:说|觉得|认为)(?![了过什的些到])")
# 「所有关于护城河的文章」。
_ALL_OF = re.compile(r"^(?:所有|全部)(?=关于|有关|[讲写谈聊]|提到)")

# 紧到多少才并成一个词。几个单字：不并就全扔了，最松。
SINGLES = 0.05
# 一个词带一个单字：不并还剩那个词。「能力圈」2 倍，「大模型」0.8 倍，「手机卖」不到 0.1 倍。
LOOSE = 0.2
# 平常也修饰别的（「长期」「核心」「第二」），两头是虚字，名词后面跟着动词、形容词（「毛利率高」是在说它怎么样）。
# 「自动驾驶」25 倍，「长期主义」1.6 倍，「已经上市」不到 0.1 倍。
TIGHT = 1.0
# 几个实字挨着写的，见过一次就算；带着词典里的词、带着虚字的，库里至少要有这么多块这么写。
LEAST = 3
# 两边本来就各是一个词的，少的那边八成以上都这么连着写才并：分开找也找得到，挨着写的本来就加分（「山姆」「会员店」）。
SHARE = 0.8
# 里面有两个本来就能各自找的词，少的那个一半以上都这么连着写才并：「中国公司出海」10 块，「出海」1,446 块，分开找；
# 「孔夫子旧书网」7 块，「孔夫子」9 块，并。
APART = 0.5
# 一个字的动词带一个词：「换电站」44 倍，「割韭菜」1,000 倍，是一样东西；「建数据中心」「做电商」「买股票」不到 4 倍，
# 是在说做什么，找后面那个词。
ACTS = 4.0
# 几个虚字带一个实字的（「能赚」「又关」「还能火」），库里写到这个实字的地方，一百处里有两处这么写才要：「能赚」二十
# 几处，「又关」不到一处。
HALF = 0.02
# 最多几截并成一个词。
LONGEST = 5
# 切点往后挪一个字：这个字跟着前面那截的机会，要是跟着后半截的这么多倍。
CROSSED = 10
# 开头的「和、对、比」单独分开：同样是比两种切法哪种常见，拿一万多块真实原文里切错的 400 多处试出来的。
HEADED = 3
# 词典里的词，库里不到这么多块的算很少写：「书会」40 块、「特卖」132 块。
RARE = 200
# 整句当一个说法找，里面又有别的词能找的，库里至少要有这么多块这么写，第一页 20 条才有得挑：「好价格」154 块、
# 「值得买」73 块，「现金流好的公司」只有 4 块，照「现金流」找。
PHRASED = 50
# 带着这几个字的是一句话，不是名字：「这生意」「某品牌」「谢谢了」。「今世缘」的「今」词典也标成代词，是名字里的字。
SENTENCE = frozenset("这那哪我你您咱谁某该此本其各每另们吗呢吧啊嘛了着过")
# 问话里说能不能、怎么样、多少、给谁的字，带着的是半句话：「卖得贵」「货卖给」「能赚」「好开」「多高」「看懂」。名字里
# 也有这些字的（得物、好特卖）列在 brands 里。
FUNCTION = SENTENCE | frozenset(
    "得地的能会要可想给把被让对从在往向到越还又再很太更最都就才也只不没未别难易好多少几两是有看说做卖买花懂成完掉怎什么何"
)
# 公司名常用的末尾：两个以上的单字后面跟着它的，是一家公司。「天味食品」是，「宠物食品」「智能科技」不是。
FIRMS = frozenset((
    "股份", "集团", "控股", "科技", "实业", "食品", "味业", "酒业", "乳业", "药业", "医药", "生物", "电子", "电器",
    "电气", "重工", "传媒", "影业", "置业", "地产", "证券", "银行", "航空", "网络", "软件", "国际"))
# 末尾说它怎么样的一个字：「毛利率高」「房价跌」「行业卷」。
SAYS_HOW = frozenset("高低大小多少好坏差贵强弱快慢深浅厚薄长短宽窄涨跌升降增减热冷难易稳乱卷旺满空轻重老新旧亏赚")
# 末尾说它是哪一类的一个字，跟在什么词后面都行：「渔具店」「提价潮」「维修费」找的还是前面那个词。
SORTS = frozenset("店厂商业潮费价率税力股圈线端类型版族党派风感度机员者户品量额性化式制法论险案战期季区权款贷债")

# 「为什么卖美团」的「卖」只有一个字，在索引里搜不全，扔掉又丢了问的是什么：第一页没有一段讲卖。换成平常的几种写法去找。
# 买、涨、跌、贵不换：12-23 在正式库上比过，「要不要买腾讯」「苹果还能涨吗」「茅台贵吗」「跌了怎么办」按整句的意思找得
# 更准，换成「买入」「上涨」「估值」去找，顺口写到这几个词的挤到了前面。
SOLD = ("卖出", "卖掉", "卖了", "卖光", "清仓", "减仓", "减持", "抛售", "撤离")
# 后面跟着公司名、人名（analyze 换成了逗号），或者话到这里说完了，才是在问股票：「山姆卖什么」「把货卖到海外」
# 「一家店一年卖多少」不是。
_SOLD_WHAT = re.compile(
    r"(?!多少)(?:股票|股份|(?:了|过|掉|得|不|到|回|这么|那么|多|少)*+)(?:吗|呢|啊|吧|嘛|么)?(?![^\W_])")
# 「一年赚多少钱」「一单亏多少」「一年卖多少」：写数的段落说的是利润、亏损、收入，写「赚」「卖」的多半在讲别的。
# 「赚多少才算够」「一天卖多少杯」不是在问这个。
_A_YEAR = "(?:(?:过去|最近|[近上])的?)?[一每](?:年|天|个?季度?|个?月)"
_CAN = "(?:大概|大约|究竟|到底)?(?:还|又|一直|现在|目前)?(?:能|可以|会|要|在)?"
_EARNS = re.compile(
    rf"(?:(?P<span>{_A_YEAR})?{_CAN}(?:(?P<earns>[赚挣])|(?P<loses>亏)(?!损))|(?P<sells>{_A_YEAR}){_CAN}卖)"
    r"(?:了|到|掉)?多少(?:钱|个?亿|万)?(?![才就算]|(?<![钱亿万])[\u4e00-\u9fff])")
# 问的是一单、一家店、一辆车的账。
_EACH = re.compile("[一每] ?[单票件家间杯瓶盒辆台]|单[均票店车件杯]")
# 问的是一个数：「瑞幸有多少家店」「特斯拉毛利率多少」。「赚多少才算够」「好几家」「安全边际留多少合适」不是。
# 「为什么不多开几家」「怎么算一家公司值多少钱」也不是。
_A_NUMBER = re.compile(
    r"(?<!该用)多少(?!钱?(?:[才就算年]|合适|合理|为宜))"
    r"|(?<![哪这那好])(?<![多少再][开买卖建收投招做加出])几(?=[家个万亿倍成千百块])")
_WORKED_OUT = re.compile("(?:怎么|怎样|如何)[去来]?(?:[算估看定]|判断|计算|衡量|知道|确定)")
# 「这么多店」「那么大市场」：这个字说的是到什么程度，跟着前面，不和后面的并成「多店」「大市场」。
DEGREE = frozenset(("这么", "那么", "多么"))

# 「瑞幸和星巴克有什么区别」「差别在哪里」「哪里不一样」问的是同一件事，讲它的段落也是几种写法都有：只找「区别」，写着
# 「不同」的就漏了。「差异」多半在说「差异化」，读者写了才找。
DIFFERS = ("区别", "不同", "差别", "不一样")
_DIFFERS = re.compile(
    r"(?:有(?:没有)?(?:什么|啥|何|哪些|多大)?)?(?<!与众)(?<!和而)(区别|差别|差异|不同|不一样|异同)(?:之处|点|的?地方|的)?"
    r"(?:在哪[里儿]?|是什么|是啥|大不大|大吗|有多大|了|呢|吗|啊|吧)*+(?![^\W_])"
    r"|(?:对比|比较)(?:一下|(?![^\W_]))"
)
# 「苹果 vs 小米」：两边都有东西才是在比，「VS Code」是一个名字。
VERSUS = re.compile(r"(?<=\S)\s*(?<![A-Za-z0-9])vs\.?(?![A-Za-z0-9]|\s*code\b)\s*(?=\S)", re.IGNORECASE)

# 「方伟怎么看小米」「段永平对苹果的看法」：问的是这个人的看法。
VIEWED = re.compile(
    rf"是?(?:{_LOOK}|(?:怎么|怎样|如何|咋)(?:评价|理解|想(?![出清到见])))的?|的?(?:看法|观点|评价)(?:是(?:什么|啥))?")

# 「雷军为什么造车」「李想怎么定产品」：问的是这个人做了什么，那是他那家公司的事。「芒格为什么看不上比特币」问的是
# 他怎么想。
_DID = re.compile(r"为什么|为啥|为何|怎么|怎样|如何|凭什么|什么时候")
_THOUGHT = re.compile(
    r"喜欢|讨厌|看[好空重中淡]|看不[上起懂好]|认为|觉得|相信|反对|担心|推荐|欣赏|佩服|强调|说|讲|谈|聊|想")

# 「什么是好公司」「为什么贵」「如果只能买一家公司」是一句问话，不是哪样东西的名字。「哪吒」「吗丁啉」是名字。
ASKS = re.compile(
    r"什么|怎么|怎样|如何|为何|哪(?!吒)|谁|多少|[吗呢](?![^\W_])|([是能会要该])[不没]\1|^(?:如果|假如|要是|万一|倘若)")
# 问的是眼下还成不成：「还卖得动吗」「还能不能提价」「还有没有机会」「怎么样了」「见底了吗」。「还是」「还有哪些」
# 「还款」不是。
_STILL = re.compile(
    r"(?<![归偿生])还(?!是|原|清|款|债|钱|贷|手|给|没有?人?[讲说写]|有[哪什谁多几其别])"
    r"(?:[^，。；！？?\s]{0,12}?(?:吗|么(?![^\W_])|多[久少大高])"
    r"|[^，。；！？?\s]{0,4}?([\u4e00-\u9fff])[不没]\1|活着)"
    r"|怎么?样了|怎么了(?!解)|了(?:吗|没有?)(?![^\W_])")
# 问往后会怎样：「会不会被追上」「能赚到钱吗」「谁会赢」。没点是哪一家的（「怎么判断生意能不能长久」）问的是道理，
# 不看什么时候写的。
_AHEAD = re.compile(
    r"(?<!社)会不会|能不能|谁会|(?<![才机社])[会能](?![计员议力])[^，。；！？?\s]{1,12}?吗(?![^\W_])")
# 问有多少的，说的是眼下的数：「瑞幸有多少家店」「微信有多少用户」。「涨了多少」「当年卖多少钱」「多少钱买的」
# 说的是过去的一件事，「哪几个条件」不是问数。
_HOW_MANY = re.compile(r"(?<![了过])(?:多少|(?<![哪这那好])几(?=[家个万亿倍成千百块]))")
_BACK_THEN = re.compile(
    r"\d{2,4}\s*年|去年|前年|[当那][年时]|年[前代]|以前|之前|过去|曾|历史|最早|时候|[刚初]|[买卖收投]的")
# 「公司」到处都是，不拿去找。「怎么判断一家公司」「看公司先看什么」「怎么选公司」「对公司的看法」问的就是怎么看公司，
# 有话可找；「写过哪些公司」「这家公司怎么看」没说出来在问什么。
_JUDGE = r"(?:看待?|判断|分析|研究|了解|选择?|挑选?|筛选?|找)"
ON_COMPANIES = re.compile(
    rf"(?:{_JUDGE}|投资?|买)(?:一?家|一个)?公司|(?<![这那该哪]家)公司(?:该|要|应该)?(?:怎么|怎样|如何){_JUDGE}"
    r"|对(?:一?家)?公司的?(?:看法|判断|分析)")

# 「拿不住」「拿得住」「很难拿住」说的是同一件事。「学会」「买到」「卖掉」单写时多半在说别的，只在写着「不」「得」时换。
_COULD = re.compile(
    r"(?![不得没])([\u3400-\u9fff])(?:[不得的](住|懂|赢|下去|会|到|来|动|起|掉|过|透|完|着|了|倒|垮)|(住|懂|赢|下去))")
_DONE = frozenset(("住", "懂", "赢", "下去"))

Written = Callable[[str], int]


@dataclass(frozen=True)
class Piece:
    """切出来的一截：字、词性、在句子里从哪到哪。"""

    text: str
    kind: str
    start: int
    end: int

    @property
    def single(self) -> bool:
        return len(self.text) == 1 and is_cjk(self.text)

    @property
    def broad(self) -> bool:
        """不是单字，平常也修饰别的：「长期」「核心」「百亿」。「95 后」的 95、「A 股」的 A 不算。"""
        return len(self.text) > 1 and (is_cjk(self.text) or self.kind == "m")


def asks(text: str) -> bool:
    """是一句问话：「为什么赚钱」「多少算贵」。"""
    return bool(ASKS.search(text) or FILLER.search(text))


def on_today(text: str, *, named: bool) -> bool:
    """问的是眼下、往后的事，旧文章答不了：「苹果在中国还卖得动吗」。named：点了公司、牌子或者人。"""
    how_many = _HOW_MANY.search(text) and not _BACK_THEN.search(text)
    return bool(_STILL.search(text) or named and (_AHEAD.search(text) or how_many))


def what_he_did(text: str) -> bool:
    """点了一个人的问题，拿掉名字的这一截（people.without），问的是不是他做了什么。"""
    return bool(_DID.search(text)) and not VIEWED.search(text) and not _THOUGHT.search(text)


def is_cjk(text: str) -> bool:
    return bool(text) and all("\u3400" <= char <= "\u9fff" for char in text)


def asked(text: str, *, alone: bool = False) -> str:
    """把「是不是太贵」「会不会被颠覆」里的问法还原成「是太贵」「会被颠覆」，只带着口气的字（FILLER）换成空格。

    alone 是读者一共就打了这几个字：换完只剩一个字的（「值不值得买」）不换，照「值得买」找。
    """
    plain = EITHER.sub(r"\1", text)
    bare = FILLER.sub(" ", EITHER.sub(r"\1", _ANY.sub(" ", text)))
    if alone and sum(char.isalnum() and char not in "吗呢啊吧嘛么了" for char in bare) < 2:
        return plain
    return bare


def unwrapped(text: str) -> str:
    """去掉招呼人的话，只留要找的那样东西：「给我讲讲美团」是「美团」，「推荐几篇讲护城河的文章」是「讲护城河的文章」。

    去完什么也不剩的（「帮我总结一下」），照打的字来。
    """
    rest = _SUGGEST.sub("", text) if _ARTICLES.search(text) else text
    for spoken, plain in _SPOKEN:
        rest = spoken.sub(plain, rest)
    for _again in range(3):  # 「你好，请问能不能讲讲护城河」
        rest = rest[_called(rest):]
    for wrapping in (_HEARD, _ALL_OF, _CALLED_AFTER):
        rest = wrapping.sub("", rest)
    return rest if sum(map(str.isalnum, rest)) > 1 else text


def but(text: str, firms: Collection[tuple[int, int]], persons: Collection[tuple[int, int]] = ()) -> str:
    """「除了苹果谁还有定价权」要的是别家：不要的那一样拿掉，只找「谁还有定价权」。

    firms、persons 是 text 里几个公司名、人名从哪到哪：「除了游戏腾讯还靠什么赚钱」中间没有停顿，问的还是腾讯。拿掉以后
    问不出什么的照打的字来：「除了腾讯还有谁」。不要的不是一家公司的，剩下的公司名也不算：「小米除了手机还做什么」要的
    几段多半写着「手机、家电、汽车」，手机一起找。
    """
    found = _BUT.search(text) or _OTHER_THAN.search(text)
    if not found:
        return text
    left, right = found.span("thing")
    names = [*firms, *persons]
    kept = "" if found.end() > right or text.startswith("谁", right) else next(
        (text[start:end] for start, end in names
         if left < start and end == right and text[start - 1] not in "和跟与及或、, "), "")
    a_firm = not kept and any(left <= start and end <= right for start, end in firms)
    others = [range(start, end) for start, end in names if not (a_firm or left <= start < right)]
    asked = "".join(
        char for at, char in enumerate(text)
        if not found.start() <= at < found.end() and not any(at in name for name in others))
    return text if _ONLY_ASKING.fullmatch(asked) else f"{text[:found.start()]}{kept}{text[found.end():]}"


def earning(text: str, names: Collection[int]) -> str:
    """紧跟着一家公司的「的钱都是从哪赚的」，换成「怎么赚钱」。names 是 text 里几个公司名、牌子各到第几个字为止。"""
    found = _MONEY_FROM.search(text)
    return f"{text[:found.start()]} 怎么赚钱{text[found.end():]}" if found and found.start() in names else text


def _called(text: str) -> int:
    """开头招呼人的话到第几个字为止，没有是 0。"""
    at, wants = 0, False
    while found := _CALLS.match(text, at):
        at, wants = found.end(), wants or bool(found["wants"])
    while found := _PLAINLY.match(text, at):
        at = found.end()
    told = _TELLS.match(text, at) or wants and _WANTS.match(text, at)
    return told.end() if told else 0


def in_figures(text: str) -> tuple[str, str]:
    """问赚多少、亏多少、一年卖多少的，换成写文章的说法。前一句拿去照词找，后一句按意思找、给小模型读。

    「泡泡玛特一年赚多少钱」是「泡泡玛特 利润」和「泡泡玛特一年的净利润是多少」：只给前一句，讲利润怎么来的几段和写着
    去年赚了多少的一样近。一单、一家店赚多少说的不是净利润，两句一样。
    """
    words = _EARNS.sub(lambda found: " 利润" if found["earns"] else " 亏损" if found["loses"] else " 收入", text)
    if words == text or _EACH.search(text):
        return words, words
    return words, _EARNS.sub(
        lambda found: f"{found['span'] or found['sells'] or ''}的"
        f"{'净利润' if found['earns'] else '亏损' if found['loses'] else '收入'}是多少", text)


def a_number(text: str) -> bool:
    """问的是一个数：「瑞幸有多少家店」「一单赚多少」。"""
    return bool(_A_NUMBER.search(text)) and not _WORKED_OUT.search(text)


def rejoined(text: str) -> str:
    """把拆开来问的词合回去：「腾讯每年分多少红」是「腾讯每年分红」。"""
    return _SPLIT.sub(lambda found: found[1] + found[2] if found[1] + found[2] in SPLIT else found[0], text)


def compared(text: str) -> tuple[str, list[str] | None]:
    """拿掉「有什么区别」「差别在哪里」「对比一下」，再给出读者写的是哪个词：没在比较是 None，「对比」不用去找，是空的。

    人名、公司名要先遮住，「对比亚迪的看法」不是在比较。「不同国家」「差异化」「区别对待」「比较好」也不是。
    """
    found = [match[1] for match in _DIFFERS.finditer(text)]
    if not found:
        return text, None
    return _DIFFERS.sub(" ", text), [word for word in dict.fromkeys(found) if word]


def spelled(word: str) -> list[str]:
    """一个词按哪几种写法找。问「为什么拿不住好公司」，写「拿得住」「很难拿住」的也在讲这件事；「拿的住」是常见的错写。"""
    found = _COULD.fullmatch(word)
    if found is None:
        return [word]
    verb, end = found[1], found[2] or found[3]
    ways = ("不", "得", "", "的") if end in _DONE else ("不", "得")
    return list(dict.fromkeys([word, *(f"{verb}{way}{end}" for way in ways)]))


def crossings(pieces: Sequence[Piece]) -> list[str]:
    """每两截之间，前一截带上后一截的头一个字：「巴菲」「特卖」是「巴菲特」；前一截的末一个字和后一截的头一个字：
    「化成」「功」是「成功」。看词典里有没有这个词（recut）。"""
    return [
        *(left.text + right.text[0] for left, right in pairwise(pieces) if _touching(left, right)),
        *(_middle(left, right) for left, right in pairwise(pieces) if _middle(left, right))]


def _middle(left: Piece, right: Piece) -> str:
    """两截接缝上的那两个字。前一截只看两个字的。"""
    beside = left.end == right.start and len(left.text) == 2 and is_cjk(left.text + right.text)
    return left.text[1] + right.text[0] if beside else ""


def _touching(left: Piece, right: Piece) -> bool:
    return left.end == right.start and len(right.text) > 1 and is_cjk(left.text + right.text)


def recut(
    pieces: Sequence[Piece], written: Written, entries: Collection[str], cut: Callable[[str], Sequence[Piece]],
    total: int,
) -> list[Piece]:
    """切点错了的挪回来，挪完两截都用 cut 重新切。total 是库里一共多少块。

    错了一个字的：「巴菲特卖苹果」切成「巴菲」「特卖」，「护城河大不大」切成「护城」「河大」，哪个都找不到。两种切点要看
    一看：前一截带上后一截的头一个字也是词典里的词（entries，从 crossings 里挑出来的）；后一截库里很少写（「小红书会涨」
    的「书会」）。挪不挪看库里这个字跟着谁：「巴菲」后面总是「特」，「卖」前面很少是「特」，挪；「好」后面很少是「生」，
    「意」前面总是「生」，「好生意」不挪。「高毛利不一定好」切成「不一」「定好」，挪出来的「不一定」是「不」「一定」，
    不是要找的词。

    「和、对、比、在」和后面那个词的头一个字切成一截的，单独分开：「对大」「模型」是「对」「大模型」（_headed），
    「消费者和平台」的「和平台」词典里就是一个词，也是「和」「平台」（_swallowed）。
    """
    found: list[Piece] = []
    for piece in pieces:
        parted = piece.text in PARTED or _swallowed(piece.text, written, total)
        found.extend(_apart(piece.text, piece.start, 1, cut) if parted else [piece])
    at = 0
    while at + 1 < len(found):
        left, right = found[at], found[at + 1]
        if _touching(left, right) and _crossed(left.text, right.text, written, entries):
            found[at:at + 2] = _apart(left.text + right.text, left.start, len(left.text) + 1, cut)
        elif _headed(left, right, written) or _straddled(left, right, written, entries):
            found[at:at + 2] = _apart(left.text + right.text, left.start, 1, cut)
        elif _tailed(left, right, written) or _would(left, right, written, total):
            found[at:at + 2] = _apart(left.text + right.text, left.start, len(left.text + right.text) - 1, cut)
        at += 1
    return found


def _apart(text: str, start: int, seam: int, cut: Callable[[str], Sequence[Piece]]) -> list[Piece]:
    """text 从第 seam 个字断开，两边各自切词。start 是它在整句里从哪开始。"""
    return [
        Piece(part.text, part.kind, start + begin + part.start, start + begin + part.end)
        for begin, side in ((0, text[:seam]), (seam, text[seam:])) for part in cut(side)
    ]


def _headed(left: Piece, right: Piece, written: Written) -> bool:
    """「对大」「模型」其实是「对」「大模型」：前面没有「对」的「大模型」，比「对大」碰巧挨着「模型」的多得多。"""
    if left.end != right.start or len(left.text) < 2 or left.text[0] not in HEADS or right.kind in BREAKING_TYPES:
        return False
    whole = left.text[1:] + right.text
    if not is_cjk(whole):
        return False
    alone = written(whole) - written(left.text + right.text)
    return alone >= LEAST and alone * written(left.text[0]) > HEADED * written(left.text) * max(written(right.text), 1)


def _tailed(left: Piece, right: Piece, written: Written) -> bool:
    """「能力」「圈里」其实是「能力圈」「里」：后面没有「里」的「能力圈」，比「能力」碰巧挨着「圈里」的多得多。"""
    if left.end != right.start or len(right.text) != 2 or right.text[1] not in PLACES or not is_cjk(left.text):
        return False
    whole = left.text + right.text[0]
    alone = written(whole) - written(left.text + right.text)
    return alone >= LEAST and alone * written(right.text[1]) > HEADED * written(right.text) * max(written(left.text), 1)


def _would(left: Piece, right: Piece, written: Written, total: int) -> bool:
    """「无人机会不会取代快递员」切成「无人」「机会」，其实是「无人机」「会」：「无人机」是一个词，后面却很少跟着「会」。
    「投资机会」不是，写「投资机」的地方后面多半就是「会」。"""
    if left.end != right.start or len(left.text) < 2 or len(right.text) != 2 or right.text[1] not in MODALS:
        return False
    head = Piece(right.text[0], "n", right.start, right.start + 1)
    whole = left.text + head.text
    return (
        is_cjk(whole) and written(whole) >= LEAST and written(left.text + right.text) < SINGLES * written(whole)
        and _seams([left, head], written, total)[0] >= LOOSE)


def _straddled(left: Piece, right: Piece, written: Written, entries: Collection[str]) -> bool:
    """「高端化成功了」切成「化成」「功」，其实是「成功」；「每单利润」的「单利」、「发不出工资」的「出工」一样。前一截库里
    很少写，接缝上的两个字是词典里的词，比它常见得多。「新机会」「轻资产」的头两个字不算少见，照旧并在一起。"""
    middle = _middle(left, right)
    return middle in entries and written(left.text) < RARE and (
        written(middle) > CROSSED * max(written(left.text), LEAST))


def _swallowed(text: str, written: Written, total: int) -> bool:
    """词典把「和平台」当一个词。库里这三个字挨着写，比「和」碰巧写在「平台」前面的还少。"""
    if len(text) < 3 or text[0] not in HEADS or not is_cjk(text):
        return False
    whole, rest = written(text), written(text[1:])
    return rest - whole >= LEAST and written(text[0]) * rest > HEADED * max(whole, 1) * total


def _crossed(left: str, right: str, written: Written, entries: Collection[str]) -> bool:
    """后一截的头一个字其实是前一截的。"""
    whole, rest = left + right[0], right[1:]
    if whole not in entries and written(right) > RARE:
        return False
    together = written(whole)
    apart = written(right) * max(written(left), 1)
    return together >= LEAST and together * max(written(rest), 1) > CROSSED * apart


def words(
    pieces: Sequence[Piece], written: Written, total: int, *, searchable: Callable[[Piece], bool],
    skipped: Callable[[str], bool] = lambda _text: False, alone: bool = True, named: bool = True, filed: bool = False,
) -> list[str]:
    """要拿去找的几个词，按句子里的先后。

    written 是库里多少块连着写了这几个字，total 是一共多少块；searchable 说一截能不能单独拿去找，
    不能的（「核心」「长期」、单个字）和旁边的总连着写才一起找；skipped 的（「最近」、年份）怎么写都不要。
    alone 是这几截就是读者打的一整截；拿掉公司名剩下的几个字（「段永平买茅台」的「段永平买」）不是。named 是这一整截
    可能是一个名字；问话（「副品牌要不要做」）不是。filed 是问财报里哪一块的：「谷歌财报 云收入」，它写「云业务收入」，
    两个词分开找。
    """
    pieces = [piece for index, piece in enumerate(pieces) if not _counts(pieces, index)]
    lines = _lines(pieces, skipped)
    read = [_read(line, written, total, searchable) for line in lines]
    found = [span for tight, _moved in read for span in tight]
    # 「什么是好公司」「小公司怎么活」只剩这一个词：照字面找来的大半是顺口提到它的，不如按整句的意思找。
    # 旁边还有别的词的（「好公司的标准」）一起找。
    parts = [[piece for piece in pieces if left <= piece.start < right] for left, right, _word in found]
    if all(_everyday(part, [searchable(piece) for piece in part]) for part in parts):
        found = []
    if alone and _typed_alone(pieces, found, written, total, skipped):
        return [_text(pieces)]
    found = [span for _tight, moved in read for span in moved] if found else []
    # 一串单字里什么都没认出来的，照字面整截去找。
    for run in _runs(pieces):
        start, end = run[0].start, run[-1].end
        if not any(left < end and start < right for left, right, _word in found):
            word = run_token([(piece.text, piece.kind) for piece in run])
            if word and not (found and _rarely(run[slice(*_where(run, word) or (0, 0))], written)):
                found.append((start, end, word))
    if not filed:
        if alone and named and _half_a_name(pieces, found, written, skipped):
            return [_text(pieces)]
        if alone and len(lines[:1]) and len(lines[0]) < len(pieces):
            found = _whole_name_first(lines[0], found, written, skipped)
        found = [_with_the_noun_before(pieces, lines, *span, written) for span in found]
    return list(dict.fromkeys(word for _start, _end, word in sorted(found)))


def run_token(run: Sequence[tuple[str, str]]) -> str:
    """挨着写的几个单字（字, 词性）里，取出要搜的那一截。库里也认不出来时用。

    没进词典的词切出来就是一串单字（抖音、台积电、人名），所以连着的单字要当一个词搜；索引里它们是首尾相接的
    二元组，整截按短语查正好对得上。从第一个实字到最后一个实字原样连着，中间夹着的虚字留着：
    「牛市的底和顶在哪里」搜「底和顶」三个字连着写的地方。两头的虚字掐掉，只有紧贴在前面的副词留下
    （「不懂不做」的「不」、「更强」的「更」是意思的一部分）。
    只有一个实字时带上前面那个字（「的底」），前面是连词、介词不带（「和顶」不成词），前面没有单字就不要：
    单个字在索引里多半并在二元组里，单独搜不全。「要」「能」「会」「有」这些到处都是，不算实字：「要不要买苹果」
    搜「要买」，出来的是「为什么要买 iPad」。
    """
    content = [index for index, (char, kind) in enumerate(run) if kind in KEEP_TYPES and char not in PLAIN]
    if not content:
        return ""
    first, last = content[0], content[-1]
    before, lead = run[first - 1] if first > 0 else ("", "")
    if last > first:
        start = first - 1 if lead == ADVERB_TYPE else first
        return "".join(char for char, _kind in run[start:last + 1])
    if before and lead not in LINKING_TYPES and before not in PLAIN:
        return before + run[first][0]
    return ""


def _lines(pieces: Sequence[Piece], skipped: Callable[[str], bool]) -> list[list[Piece]]:
    """连着写的一段一段：隔着标点、空白、「的」「了」「什么」的断开。"""
    lines: list[list[Piece]] = [[]]
    end = -1
    for piece in pieces:
        if piece.start != end:
            lines.append([])
        end = piece.end
        # 词典把「95 后」的 95 标成助词：数字、字母不算。
        breaking = piece.kind in BREAKING_TYPES or (piece.kind in LINKING_TYPES and not piece.single)
        before = lines[-1][-1] if lines[-1] else None
        if skipped(piece.text) or (breaking and is_cjk(piece.text)):
            lines.append([])
        elif before and piece.kind in NUMBER_TYPES and (before.kind == "m" or before.text.isdigit()):
            # 数和后面的单位是一截：「20 倍」「百亿」「两三年」。
            lines[-1][-1] = Piece(before.text + piece.text, "m", before.start, piece.end)
        else:
            lines[-1].append(piece)
    return [line for line in lines if line]


def _placed(pieces: Sequence[Piece], index: int) -> bool:
    """「小红书上卖货」「直播间里卖什么」的「上」「里」：跟着前面那个东西，后面说的是做什么。「补贴中高端」「下一轮」不是。"""
    if not 0 < index < len(pieces) - 1 or not pieces[index].single or pieces[index].text not in PLACES:
        return False
    before, piece, after = pieces[index - 1:index + 2]
    return before.end == piece.start and before.kind == "n" and piece.end == after.start and after.kind in "vdp"


def _counts(pieces: Sequence[Piece], index: int) -> bool:
    """「这么多店」的「多」、「是门好生意」的「门」、「一家」：说的是多少、到什么程度，不和后面的字并。"""
    piece, before = pieces[index], pieces[index - 1] if index else None
    if len(piece.text) == 2 and piece.text[0] == "一":
        return piece.text[1] in MEASURES
    if before is None or not piece.single or before.end != piece.start:
        return False
    if before.text in DEGREE:  # 「这么好卖」「这么难做」是一个词
        after = pieces[index + 1:index + 2]
        return not (piece.text in "好难" and after and after[0].single and after[0].kind == "v")
    return before.text in ("是", "一") and piece.text in MEASURES


def _empty(piece: Piece) -> bool:
    """自己没有要找的意思：「能」「了」「还要」「才能」。"""
    return piece.text not in AFTER and EMPTY.issuperset(piece.text)


def _someone(pieces: Sequence[Piece], index: int) -> bool:
    """「让人失望」「没人看」「被人骂」的「人」：说的是谁都行。"""
    return index > 0 and pieces[index].text == "人" and (
        _empty(pieces[index - 1]) or pieces[index - 1].text in NEGATIVE)


def _meaning(parts: Sequence[Piece]) -> list[Piece]:
    """这几截里有自己意思的。"""
    return [
        piece for index, piece in enumerate(parts)
        if not (
            _empty(piece) or piece.single and piece.text in PLACES or piece.text in VAGUE
            or is_cjk(piece.text) and not piece.single and piece.kind in "uyrcpd" or _someone(parts, index))
    ]


def half_said(parts: Sequence[Piece]) -> str | None:
    """几个虚字带一个实字（「又关」「还能火」「太高了」），是哪个实字；一个实字也没有（「都去」）是空的。
    不是这种半句话的是 None：做成没做成（「追得上」「开不了」）是一个意思。"""
    if len(parts) < 2 or not any(map(_empty, parts)) or any(piece.text in "得不" for piece in parts[1:-1]):
        return None
    meaning = _meaning(parts)
    if not meaning:
        return ""
    return meaning[0].text if len(meaning) == 1 and meaning[0].single else None


def half_of(pieces: Sequence[Piece], word: str) -> str:
    """word 是这句话里的半句话的，是哪个实字。它有多要紧看这个字，不看这半句话有多少见。"""
    at = _where(pieces, word)
    return at and half_said(pieces[slice(*at)]) or ""


def as_said(pieces: Sequence[Piece], word: str) -> str:
    """读者写的是「买股票」「去越南」「不上市」「一门生意」「买贵了」，拿去找的是「股票」「越南」「上市」「生意」「买贵」：
    连着旁边那截原来怎么写的。旁边没有这种字的是空的。"""
    at = _where(pieces, word)
    if at is None:
        return ""
    left, right = at
    before, after = pieces[left - 1] if left else None, pieces[right] if right < len(pieces) else None
    if before is not None and before.end == pieces[left].start and (
        before.single and before.kind == "v" and before.text not in EMPTY or _counts(pieces, left - 1)
        or before.text == "去" and pieces[left].kind == "n" or before.text in NEGATIVE
    ):
        left -= 1
    last = pieces[right - 1]
    if after is not None and after.start == last.end and last.single and (
        after.text == "了" or after.text in ("在", "到") and last.kind == "v"
    ):
        right += 1
    return _text(pieces[left:right]) if (left, right) != at else ""


def _rarely(parts: Sequence[Piece], written: Written) -> bool:
    """这几截是半句话，库里写到那个实字的地方很少这么写（HALF）。"""
    half = half_said(parts)
    return half is not None and (not half or written(_text(parts)) < HALF * written(half))


def _leads(line: Sequence[Piece], index: int) -> bool:
    """这个虚字后面跟着它帮着说的那个词。「去中心化」「去库存」「越卖越亏」不是。"""
    if index + 1 >= len(line) or not _empty(line[index]):
        return False
    after = line[index + 1]
    if line[index].text == "越":
        return all(piece.text != "越" for piece in line[index + 1:index + 4])
    if line[index].text != "去":
        return True
    return after.kind in "vn" and not after.text.endswith("化") and after.text not in LESS


def _runs(pieces: Sequence[Piece]) -> list[list[Piece]]:
    """挨着写的单字，一串一串。「直播间里卖什么」的「里」跟着前面的词，「没人追得上」的「人」是谁都行，不算。"""
    runs: list[list[Piece]] = []
    end = -1
    for index, piece in enumerate(pieces):
        if not piece.single or _someone(pieces, index):
            continue
        if piece.start == end:
            runs[-1].append(piece)
        elif _placed(pieces, index):
            continue
        else:
            runs.append([piece])
        end = piece.end
    return runs


def _text(parts: Sequence[Piece]) -> str:
    return "".join(piece.text for piece in parts)


def _links(piece: Piece) -> bool:
    """「和、跟、比、向」：把前后连起来，不是后面那个词里的字。"""
    return piece.single and (piece.kind in LINKING_TYPES or piece.text in WITH)


def _idle(piece: Piece) -> bool:
    """虚字：自己没有要找的意思，不为了它去并。"""
    return _links(piece) or piece.single and piece.text in PLAIN


def means_something(piece: Piece) -> bool:
    """这一截有没有意思，能不能单独拿去找另说：「税」「贵」有，「的」「怎么」「看」没有。"""
    return not _idle(piece) and (piece.kind not in BREAKING_TYPES or not is_cjk(piece.text))


def says_what(piece: Piece) -> bool:
    """这一截说得出在问什么：「酒」「贵」「好公司」的「好」。

    「帮我总结」「大家在聊什么」「汇总这一天」「有什么新的」说不出，要的是这个范围里都写了些什么。
    """
    return piece.kind in KEEP_TYPES and piece.kind != "v" and piece.text not in WHEN and means_something(piece)


def sells(pieces: Sequence[Piece], text: str) -> bool:
    """问的是不是卖股票，只写了一个「卖」字的（SOLD）。text 是切词以前的那句话。「好不好卖」「不愁卖」说的是货。"""
    return any(
        piece.text == "卖" and _SOLD_WHAT.match(text, piece.end) and text[:piece.start][-1:] not in tuple("好难愁热")
        for piece in pieces)


def _everyday(parts: Sequence[Piece], known: Sequence[bool]) -> bool:
    """「好公司」「大公司」「小公司」：一个形容词带一个名词，两截都太常见，哪个都不能单独拿去找。"""
    return (
        len(parts) == 2 and parts[0].single and parts[0].kind == "a" and parts[1].kind == "n" and not any(known)
    )


def _seams(parts: Sequence[Piece], written: Written, total: int) -> list[float]:
    """从每一处接缝断开，连着写的块数是两边碰巧落在同一块里的多少倍。"""
    whole = written(_text(parts))
    return [
        whole * total / (max(written(_text(parts[:at])), whole, 1) * max(written(_text(parts[at:])), whole, 1))
        for at in range(1, len(parts))
    ]


def one_more(
    name: Piece, after: Sequence[Piece], written: Written, cut: Callable[[str], Sequence[Piece]], total: int,
) -> bool:
    """名字后面那个字跟着名字走：「阿里云」「微信群」是另一样东西，「茅台酒」「腾讯系」还是它（OWN）。after 是紧跟着名字
    的几截。

    另一样东西的那个字，单个没法拿去找，丢了就只剩「阿里」；要有人这么写过，「苹果花了多少钱」的「花」、「腾讯总办」的
    「总」不是。还是它的，写没写过都不留给后面的字，不然「苹果系产品」找的是「系产品」。
    """
    if len(after[0].text) == 2 and after[0].text[1] in HEADS:
        after = _apart(after[0].text, after[0].start, 1, cut)  # 「谷歌云和微软云」切出「云和」，词典里是个地名
    tail, behind = after[0], after[1:2]
    if tail.text in OWN:
        return True
    if not tail.single or tail.kind not in TAIL_TYPES or tail.text in FUNCTION | MEASURES:
        return False
    if written(name.text + tail.text) < LEAST or behind and behind[0].text[0] in "了着过":
        return False
    tight = _seams([name, tail], written, total)[0]
    return tight >= LOOSE and (not behind or tight > _seams([tail, *behind], written, total)[0])


def _typed_alone(
    pieces: Sequence[Piece], found: Sequence[tuple[int, int, str]], written: Written, total: int,
    skipped: Callable[[str], bool],
) -> bool:
    """整句就是一个说法（「好公司」「做对的事情」），切开会丢字：只打这几个字的人，要找的就是这几个字。"""
    if not 1 < len(pieces) <= LONGEST or any(left.end != right.start for left, right in pairwise(pieces)):
        return False
    if pieces[0].text == "的" or any(  # 「类似 Costco 的公司」空格后面剩下的那一截
        skipped(piece.text) or (piece.kind in "yewr" and is_cjk(piece.text)) for piece in pieces
    ):
        return False
    lost = [
        piece for piece in pieces
        if not (_idle(piece) or piece.kind == "u" or piece.text in PLACES)
        and not any(left <= piece.start < right for left, right, _word in found)
    ]
    least = PHRASED if found else LEAST
    return bool(lost) and written(_text(pieces)) >= least and min(_seams(pieces, written, total)) >= SINGLES


def _half_a_name(
    pieces: Sequence[Piece], found: Sequence[tuple[int, int, str]], written: Written, skipped: Callable[[str], bool],
) -> bool:
    """读者打的是一个名字，只认出了半截，那半截是另一样东西：「天味食品」剩「味食品」，找来的全是绝味食品；「六个核桃」剩
    「核桃」，「王小卤」剩「王小」。照整个名字找，库里没写过就照实说一段也没有。

    看丢的是哪个字。打头的，除了动词、形容词、副词（「抢市场」「高估值」「越便宜」还是在说那件事）；末尾的，除了说它怎么样
    的（SAYS_HOW）、说它是哪一类的（SORTS）。认出了两个词的（「白酒业库存」）照那两个词找。
    """
    if len(found) != 1 or not 1 < len(pieces) <= LONGEST or not is_cjk(_text(pieces)):
        return False
    if any(left.end != right.start for left, right in pairwise(pieces)) or any(
        skipped(piece.text) or piece.text in SENTENCE or piece.kind in "uye" or piece.kind == "r" and not piece.single
        for piece in pieces
    ):
        return False
    start, end, word = found[0]
    before = [piece for piece in pieces if piece.end <= start and not _idle(piece)]
    after = [piece for piece in pieces if piece.start >= end and not _idle(piece)]
    if after and pieces[-1].text == "在":
        return False  # 「柔宇错在哪」：说的是错在哪儿
    if any(piece.kind == "v" for piece in before):
        return False
    common = written(word) >= PHRASED
    if before and after or before and before[0].kind == "m":
        # 「三种护城河」是在数数，「护城河」到处都写着，照它找；「六个核桃」的「核桃」只有 27 块。
        return not common or len(before) == 1 and not after and written(_text(pieces)) >= LEAST
    if before:
        return not written(word) or any(piece.single and piece.kind not in "ad" for piece in before)
    return len(after) == 1 and after[0].single and (
        not written(word) or after[0].kind != ADVERB_TYPE and after[0].text not in SAYS_HOW | SORTS | PLACES)


def _whole_name_first(
    head: Sequence[Piece], found: Sequence[tuple[int, int, str]], written: Written, skipped: Callable[[str], bool],
) -> list[tuple[int, int, str]]:
    """一句问话打头的那一截是个名字，只认出了半个的，也照整个找：「王小卤怎么做起来的」「不二家的糖果好在哪」。

    「手机壳」「咖啡豆」认出来的那半截到处都写，整个的也得库里这么写过；打头的是个数的（「百亿投入」）不算。
    """
    inside = [span for span in found if head[0].start <= span[0] < head[-1].end]
    if not _half_a_name(head, inside, written, skipped):
        return list(found)
    text = _text(head)
    if written(inside[0][2]) >= RARE and (head[0].kind == "m" or written(text) < LEAST):
        return list(found)
    return [(head[0].start, head[-1].end, text), *(span for span in found if span not in inside)]


def named(
    pieces: Sequence[Piece], found: Sequence[str], skipped: Callable[[str], bool] = lambda _text: False,
) -> list[str]:
    """一句问话里，问的是哪几样东西，brands 里没列的：头一截打头的那个词，和用「和」连着它的。found 是 words 给的词。

    只认几个单字并起来的：「拓竹为什么厉害」「米哈游和莉莉丝」。写着它的段落先摆，「厉害」写没写着都行。词典里有的词、带着词典里
    的词的（「服装厂」「奶酪棒」「宠物医院」）多半是一类东西：讲它的段落不一定写着这几个字，硬把写着的摆到前面，问「服装厂
    为什么搬去越南」头几段都是顺口提到服装厂的。
    """
    for line in _lines(pieces, skipped):
        spans = sorted(span for word in found if (span := _where(line, word)))
        if not spans:
            continue
        names, end = [], 0
        for left, right in spans:
            if any(not _links(piece) for piece in line[end:left]) or not _a_name(line[left:right]):
                break
            names.append(_text(line[left:right]))
            end = right
            if end < len(line) and not _links(line[end]):
                break
        return names
    return []


def _where(line: Sequence[Piece], word: str) -> tuple[int, int] | None:
    """word 是 line 里从第几截到第几截并起来的。"""
    for left in range(len(line)):
        for right in range(left + 1, len(line) + 1):
            if _text(line[left:right]) == word:
                return left, right
    return None


def _a_name(parts: Sequence[Piece]) -> bool:
    """看着像不像一个词典里没有的名字：两个以上的单字，没有一个是问话里常用的（FUNCTION）。「卖得贵」「能赚」「多高」是半句
    话，「车贵」「翻台快」「钱放银行」也是。"""
    if len(parts) > 2 and parts[-1].text in FIRMS:
        parts = parts[:-1]
    if parts[-1].text in SAYS_HOW or [piece.kind for piece in parts] == ["n", "v"]:
        return False
    return len(parts) > 1 and all(piece.single and piece.text not in FUNCTION for piece in parts)


def _with_the_noun_before(
    pieces: Sequence[Piece], lines: Sequence[Sequence[Piece]], start: int, end: int, word: str, written: Written,
) -> tuple[int, int, str]:
    """「茶行业怎么赚钱」「油价格为什么跌」：一个字的名词打头，后面紧跟着一个名词，要问的是前面那个字。单个字找不了，丢了就
    只剩「行业」，连着后面的一起找。「各地区利润」切成「各地」「区」「利润」，「区」是前面那个词里的。「店坪效」要问的是
    「坪效」：它是一个词，自己就少见，前面带着「店」的没人写。"""
    for line in lines:
        first = next((piece for piece in line if not _links(piece)), line[0])
        if (
            first.end == start and first.single and first.kind == "n"
            and any(piece.end == end and piece.kind == "n" for piece in line)
            and not any(piece.end == first.start and piece.kind == "r" and not piece.single for piece in pieces)
            and (not PHRASED <= written(word) < RARE or written(first.text + word) >= LEAST)
        ):
            return first.start, end, first.text + word
    return start, end, word


def _least(parts: Sequence[Piece], known: Sequence[bool]) -> float:
    """这几截要紧到多少才并成一个词，0 是不并。known 是各截能不能单独拿去找。"""
    last = parts[-1]
    idle = [_idle(piece) for piece in parts]
    if all(sure or dull for sure, dull in zip(known, idle, strict=True)):
        return 0.0  # 词典里的词各找各的，「向商家收费」不为了一个「向」并起来
    if _links(parts[0]) and known[1]:
        return 0.0  # 「比淘宝强」「对消费者好」：找的是后面那个词
    if any(_links(piece) and len(_text(parts[:at])) > 1 < len(_text(parts[at + 1:])) for at, piece in enumerate(parts)):
        return 0.0  # 「富途和老虎」是两样东西；「底和顶」两头各一个字，还是一个说法
    if parts[0].text in THEN or last.text in THEN or any(known) and any(piece.text in THEN for piece in parts):
        return 0.0  # 「一看就懂」四个都是单字，还是一个说法
    if all(dull or piece.kind in "dm" for piece, dull in zip(parts, idle, strict=True)):
        return 0.0  # 「太多」「不多」只说多少，没说是什么
    if last.text in PLACES and any(known):
        return 0.0
    if idle[0] or idle[-1] or (last.single and last.kind == ADVERB_TYPE):
        return TIGHT
    if _everyday(parts, known):
        return SINGLES
    if any(piece.broad and not sure and piece.text not in AFTER for piece, sure in zip(parts, known, strict=True)):
        return TIGHT
    if parts[0].single and parts[0].kind == ADVERB_TYPE and parts[0].text not in NEGATIVE and any(known):
        return TIGHT  # 「越便宜」「太多人」找后面那个词就行，「再保险」总连着写才是一个词
    if last.single and last.kind in "av" and is_cjk(parts[-2].text) and (parts[-2].kind == "n" or parts[-2].broad):
        return TIGHT
    if all(dull or (piece.single and piece.kind not in KEEP_TYPES) for piece, dull in zip(parts, idle, strict=True)):
        return TIGHT  # 「内卷」两个字按词性一个是方位、一个是量词，哪个都不要，可是它们总连着写
    return SINGLES if all(piece.single for piece in parts) else LOOSE


def _read(
    line: Sequence[Piece], written: Written, total: int, searchable: Callable[[Piece], bool],
) -> tuple[list[tuple[int, int, str]], list[tuple[int, int, str]]]:
    """连着写的一段切成词，每个词（从哪, 到哪, 字）：并得最紧的切法，和切点挪过以后的（moved）。"""
    size = len(line)
    known = [searchable(piece) for piece in line]
    placed = [_placed(line, index) for index in range(size)]
    merged: dict[tuple[int, int], list[float]] = {}  # 从第几截到第几截并成一个词，每处接缝有多紧

    def count(left: int, right: int) -> int:
        return written(_text(line[left:right]))

    def singles(left: int, right: int) -> bool:
        return all(piece.single for piece in line[left:right])

    def stands(left: int, right: int) -> bool:
        """这一段本来就各是词。几个单字并得不紧的（「不做」）不算。"""
        if all(known[left:right]):
            return True
        return min(merged.get((left, right), [0.0])) >= (TIGHT if singles(left, right) else LOOSE)

    def found_apart(left: int, right: int) -> bool:
        """这一段里有词能单独拿去找。"""
        return any(known[left:right]) or stands(left, right)

    def enough(left: int, right: int) -> float:
        """库里至少要有多少块这么写，才不是把虚字、别的词连带了进来。"""
        first, last = left, right
        while first < right - 1 and (_leads(line, first) or _someone(line, first)):
            first += 1
        while last > first + 1 and (_empty(line[last - 1]) or line[last - 1].text == "到"):
            last -= 1
        least = [
            count(begin, end) for begin in range(left, first + 1) for end in range(last, right + 1)
            if (begin, end) != (left, right) and found_apart(begin, end)]
        most = SHARE * max(least, default=0)
        if sum(known[left:right]) > 1 and not any(piece.text in NEGATIVE for piece in line[left + 1:right]):
            most = max(most, APART * min(count(at, at + 1) for at in range(left, right) if known[at]))
        return most

    def acts(left: int, right: int) -> bool:
        """一个字的动词带一个词，是在说做什么。"""
        first, after = line[left], line[left + 1]
        return (
            first.single and first.kind == "v" and first.text not in EMPTY and after.text[0] not in "不得"
            and found_apart(left + 1, right))

    for length in range(2, min(size, LONGEST) + 1):
        for left in range(size - length + 1):
            right = left + length
            least = _least(line[left:right], known[left:right])
            if least and placed[left]:
                least = TIGHT  # 「行业内卷」的「内卷」总连着写才并
            # 短的一截没人写，长的也不会有。
            if not least or (length > 2 and not (count(left, right - 1) and count(left + 1, right))):
                continue
            if any(placed[left + 1:right - 1]) or _someone(line, left):
                continue
            if line[left].text in "不得" and line[left + 1].text in AFTER:
                continue
            whole = count(left, right)
            if whole < (1 if singles(left, right) and least < TIGHT else LEAST):
                continue
            if any(
                whole < SHARE * min(count(left, middle), count(middle, right))
                and stands(left, middle) and stands(middle, right)
                for middle in range(left + 1, right)
            ):
                continue
            if whole < enough(left, right) or _rarely(line[left:right], written):
                continue
            seams = _seams(line[left:right], written, total)
            if min(seams) >= (max(least, ACTS) if acts(left, right) else least):
                merged[left, right] = seams
    best: list[tuple[float, list[tuple[int, int]]]] = [(0.0, [])]
    for right in range(1, size + 1):
        score, spans = best[right - 1]
        options = [(score, [*spans, (right - 1, right)])]
        for left in range(max(0, right - LONGEST), right - 1):
            if (left, right) in merged:
                before, spans = best[left]
                # 写得多的、每处接缝都紧的值得多：「永辉」「调改」胜过碰巧挨着写过五次的「辉调改」。
                gain = math.log1p(count(left, right)) * sum(math.log(seam / SINGLES) for seam in merged[left, right])
                options.append((before + gain, [*spans, (left, right)]))
        best.append(max(options, key=lambda option: option[0]))

    def moved(spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
        """「歌尔股份」里「尔股份」并得最紧（韦尔股份也有这三个字），丢了「歌」：「歌尔」写得差不多一样多，剩下的「股份」
        自己是词，从这里断开。"""
        for at in range(len(spans) - 1):
            (left, middle), (_middle, right) = first, second = spans[at:at + 2]
            for lost, held, pair, rest in (
                (first, second, (left, left + 2), (left + 2, right)),
                (second, first, (middle - 1, right), (left, middle - 1)),
            ):
                if (
                    lost[1] - lost[0] == 1 and not known[lost[0]] and not _idle(line[lost[0]])
                    and rest[0] < rest[1] and (rest in merged or all(known[slice(*rest)]))
                    and pair in merged and count(*pair) >= SHARE * count(*held)
                ):
                    apart = [rest] if rest in merged else [(one, one + 1) for one in range(*rest)]
                    return [*spans[:at], *sorted([pair, *apart]), *spans[at + 2:]]
        return spans

    def spelled_out(spans: list[tuple[int, int]]) -> list[tuple[int, int, str]]:
        return [
            (line[left].start, line[right - 1].end, _text(line[left:right]))
            for left, right in spans if right - left > 1 or known[left]
        ]

    return spelled_out(best[size][1]), spelled_out(moved(best[size][1]))
