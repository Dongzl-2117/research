"""问库的几种现成问法：题目怎么拼、固定要找哪几方面的原文、摘录和写回答各按什么说明。

五种在搜索页，读者填一两个空就能问：
- explain  讲懂{company}这门生意
- compare  把{a}和{b}放在一起比
- change   {author}对{company}的看法怎么变的
- debate   关于{topic}，几位作者在争什么
- critique 帮我挑毛病：{claim}
一种是读者自己打的问题：
- free     {question}
一种在按天的那一页：
- day      {day}讲了什么
三种在文章页，选中一句再问，回答写在那一句旁边：
- line      解释这句
- before    以前也这么说吗
- against   谁不同意这句
一种也在文章页，读到一半停下来问一句，只看这一篇：
- here      {question}

每种问法的产出是一篇能读下去的文章，读完能跟别人讲清楚。Zhilin 12-22 看公司页的「可能错在哪、该盯什么」时说：
「不要是这种模块化的 要是能帮助我真正懂公司的内容」，又嫌样稿「太简略」「从标题到内容都很ai」「防御性写作也有点重」。
所以这里不要求「结论、支持、反对」那种分格，也不给句子贴标签。怎么写、示例在 ask_style，各问法的结构在 Form.layout。
样稿和写法的来历见 docs/llm.md「问库的几种问法」。

这个模块只有文字和校验，不连库、不调模型。找原文在 ask_gather，挑哪几段给写文章的那一步在 ask_picks，
核对原话和数字在 ask_quotes。
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from functools import cache

from researchlib import ask_quotes, ask_style
from researchlib.ask_picks import FACTS, PICKS

# 填空的长度。题目整句不超过 500 字（ask 的上限）。
NAME_CHARS = 40
TOPIC_CHARS = 60
CLAIM_CHARS = 400
QUESTION_CHARS = 500
BESIDE_CHARS = 80


@dataclass(frozen=True)
class Slot:
    name: str
    label: str
    limit: int = NAME_CHARS
    # 可以不填，不写进题目。
    optional: bool = False
    # 填的字换成固定的写法再存，认不出就抛 ValueError（中文，直接给人看）。
    read: Callable[[str], str] | None = None


@dataclass(frozen=True)
class Form:
    id: str
    # 题目的样子。{slot} 换成填的字，和英文字母、数字挨着时空一格，见 title。
    pattern: str
    slots: tuple[Slot, ...]
    # 这种问法读完能得到什么，给调接口的 AI 看。
    gives: str
    layout: str
    # 这篇文章要讲清楚什么，分批读的那一步照着挑（ask_style.PICK）。
    wants: str = ""
    # 固定要找的几个方面，各写成文章里会出现的一句话，按意思各找一遍。
    aspects: tuple[str, ...] = ()
    # 让模型再补几条这个题目特有的，见 expand_note。
    own: str = ""
    # 资料多到要分批读的，动笔以前先列提纲，再一节一节分开写（ask.compose）。
    outlined: bool = False
    # 文章页的问法：资料少，一次读完，回答只有一两段。
    short: bool = False
    article: bool = False
    # 一段原文都没找到时告诉读者的话，不给就用通用的那句。
    nothing: str = ""


_DAY = re.compile(r"(\d{4}) ?[-/年] ?(\d{1,2}) ?[-/月] ?(\d{1,2}) ?日?")


def _read_day(text: str) -> str:
    """「2026-12-22」「2026年12月22日」都认得，存成题目里的写法。"""
    match = _DAY.fullmatch(text)
    try:
        found = date(*(int(part) for part in match.groups())) if match else None
    except ValueError:
        found = None
    if found is None:
        raise ValueError("日子要写成 2026-12-22 这样")
    return f"{found.year} 年 {found.month} 月 {found.day} 日"


def day(data: dict) -> date:
    """day 这种问法问的是哪一天。"""
    return date(*(int(part) for part in _DAY.fullmatch(data["slots"]["day"]).groups()))


COMPANY = Slot("company", "公司")
AUTHOR = Slot("author", "作者")

# —— 每种问法的结构。怎么写、示例在 ask_style ——

# 页面（ask_figures）照表头认这几种表，画成图。
FIGURES = """
- 有两种表，页面会画成图，表头照着写才认得出：
  一笔账怎么分的：「| 每收 100 元 | 进货 | 店面和工资 | 税 | 剩下 |」，卖货的写「每卖 100 美元」也行。
  中间是花掉的几块钱，2 到 4 列，列名写明是什么钱；不到 1 元的并进最相近的那一列。
  一行一家，或者一行一种情形，每行加起来是 100，亏的那一格写负数。
  一个数几年里怎么变的：「| 门店（家） | 2016 年 | 2019 年 | 2022 年 | 2025 年 |」，有四年以上的数才放。
  一行一家，最多三家，没有数的格子空着。
  这两种表的格子里只写数和出处，算出来的写 [算：式子=结果]。图上一眼看得出的，正文不再报一遍。"""

LAYOUT_EXPLAIN = """这一篇讲一门生意。读者读完，能自己向别人讲清楚这家公司的钱是怎么一笔一笔赚到的，为什么是它赚到，
往后还赚不赚得到。

写法：
- 第一段没有小标题，120 到 200 字，写给第一次听说这家公司的人。第一句说它是做什么的，有多大：几家店、多少客人、
  一年收多少、净剩多少里挑两三个，写明是哪一年的。接着讲这笔钱是怎么剩下来的，同行为什么剩不下，往后靠什么，
  每一句都说得出是谁做了什么、钱从谁那里来，不写「把便宜做实」这种说不出是哪件事的话。
  毛利率、费用率留给第一节，这里不列。
- 第一段下面放一张表，把这门生意怎么一环推着一环转起来写出来，页面会画成一圈。表头是「| 一圈 | 做到什么样 | 收的钱 |」，
  四到五行，一行一环，做到了前一环，后一环才会发生；最后加一行「回到开头」，写最后一环怎么让第一环做得更好。
  环的名字不超过 5 个字；「做到什么样」不超过 18 个字，能带一个数就带；「收的钱」只写在收钱的那一环，
  收的是什么钱、有多少，不超过 18 个字，别的环空着；收钱不单算一环。
  靠一张牌照、一个专利吃饭，转不成一圈的生意，不放这张表。
- 后面分 5 到 7 节，每节一行「## 小标题」，400 到 650 字，整篇 2800 到 3800 字。一节讲透一件事，讲不透的并进别的节。
- 节的先后跟着理解的先后。先讲它的账：收进来 100 元花到哪里、剩下多少，放一张「每收 100 元」的表，同行的数凑得齐，
  就在下面加一行同行。收入减掉进货或者生产的钱是毛利，再减掉店面、工资、运费、广告是营业利润，再扣税是净利；会员费、
  佣金这类不用进货的收入单独算一笔，讲清楚加上它是多少。没有它还剩多少，先从扣税以前的利润里减，再扣税；
  算出来占一半就写一半，资料里说「利润全靠它」也照算出来的写。几处资料的口径不同，挑一套从头算到尾，几家用同一种口径。
  从毛利到净利每减一步，都说得出是什么钱；要靠一块「其他成本」、一笔占了利润三四成的「税」才平得了的，换一套数重算，
  换不了就停在说得清的那一步，例如只算到扣税以前。
  再讲这笔账为什么只有它算得成：
  它和同行做法不一样的事，挑最要紧的两三件，一件一节，讲清楚怎么做、省下或者多赚的是谁的钱、同行为什么没有照做。
  创办人当初怎么想到这样做的，放在最能说明道理的地方讲。然后讲主要的对手试过什么、为什么没有学成，别的市场，
  增长从哪里来。最后一节算现在的价钱：用资料里日期最近的股价或者市值，写明是哪年哪月的，照这个价买进去，
  往后要发生什么才赚得到钱。哪一块资料少就并进别的节。
- 几个数要放在一起比才看得懂的（几块业务、几年、和同行），放一张 Markdown 表格。不算开头那一圈，全篇最多三张，
  每张不超过 7 行。
- 放在正文旁边的原话，全篇 8 到 15 处。""" + FIGURES

LAYOUT_COMPARE = """这一篇把两家放在一起讲。读者想知道：做的是同一门生意，两家差在哪里，差距是怎么拉开的，
往后谁的日子更好过。

写法：
- 第一段没有小标题，100 到 160 字：两家做的是哪些人的什么生意，现在各自在什么位置，是哪件事把它们拉开的。
- 接着一张 Markdown 表格，表头是「| | 甲 | 乙 |」，换成两家的名字。6 到 10 行，每行一个能直接对照的数或做法，
  一格不超过 20 个字，后面标出处。只有一家有内容的行不要放。
- 后面分 4 到 6 节，每节一行「## 小标题」，250 到 450 字。照事情发生的先后讲：两家从哪里开始不一样，谁先占住了什么，
  后来谁改了什么，差距因此怎么拉大或者追近，到今天顾客在两家之间怎么选。每一节讲一步，讲清楚这一步为什么会让
  两家的结果不一样。不按「价格」「商品」「门店」这样一项一项地比，一项一项的都放进表里，表里有的数正文不再报。
  两家的门店、收入或者用户，几年里的数凑得齐的，在讲差距怎么拉开的那一节放一张几年的表。
- 最后一节写领先的那一家可能在哪里把优势丢掉，追的那一家要先做成什么事。
- 整篇 1800 到 2600 字。放在正文旁边的原话，全篇 6 到 12 处。""" + FIGURES

LAYOUT_CHANGE = """这一篇讲一位作者对一家公司的看法怎么变的。读者想跟着他想一遍：他原来认定了什么，卡在哪个问题上，
后来看到什么、想通了什么，现在担心什么。资料按时间排好了，前面附着他写过这家公司的文章的日期和标题。

写法：
- 第一段没有小标题，120 到 200 字。第一句就讲他从怎么看改成了怎么看、在哪个月；接着讲什么让他改的，
  现在怎么做（买没买，放多少仓位），最担心什么。没改过主意的，讲他一直怎么看，后来换了哪条理由。
  不从他第一次写到这家公司讲起。
- 接着一张 Markdown 表格，表头是「| 时间 | 在想的事 | 当时的做法 | 当时的估值 |」，3 到 5 行，一行一段时期。
  「在想的事」不超过 8 个字，「当时的做法」不超过 14 个字，不谈自己买卖的作者写他那时的结论，
  「当时的估值」写他那时提到的市盈率或市值，资料里没有就空着。
- 后面每段时期一节，小标题写起止时间，例如「## 2025 年 1 月到 6 月」，最后一节的小标题是「## 现在的判断」。
  按他的理由或做法什么时候真的变了来分段，同一个看法反复说的算一段。
- 每节讲一个问题：他这段时间卡在什么问题上，看到了什么，怎么想的，因此做了什么。反复说过的话合成一次说。
  买卖只写看得出他信心大小的那一两笔。改主意的那一节写得最细，讲清楚是哪件事、哪个想法让他改的，放他的原话。
- 「现在的判断」写三件事：他现在押的是哪几件事会成立；他最近几个月在想的新问题，和他自己给的解释；
  他说过看到什么就会认输或者卖出。这一条他没说过，就写他眼下最担心的那件事，和看到什么就知道它真的发生了，
  不替他说「会认输」。
- 只写这一位作者。别人影响了他，写那个人说了什么、他怎么回应。
- 整篇 1500 到 2300 字。放在正文旁边的原话，全篇 6 到 10 处。"""

LAYOUT_DEBATE = """这一篇讲几位作者对同一件事的分歧。读者想弄明白：他们看的是同一组事实，为什么得出不同的结论，
看到什么就能分出对错。

写法：
- 第一段没有小标题，100 到 180 字：这件事是什么、花了多少钱或者做到了哪一步，分歧落在哪一点，各自站在哪边。
- 第一节写大家都认的事实，小标题写这件事本身。花的钱、用的人几年里变了很多的，放一张几年的表。
- 中间 2 到 3 节，每节一个争的点，小标题写争的那件事，例如「## 云业务」。每节先用两三句话把这件事讲给没听过的人，
  再每位作者一行「### 作者名」，下面一段 80 到 180 字，讲他是怎么一步步推到那个结论的，他拿来判断的数只留一个，
  放一处他的原话。后写的那位要接着前面那位说过的事讲。写完几位以后还有共同的地方要讲，另起一行写「---」，再写一段。
- 一节里只写对这一点真有主张的两三位作者。只提供了事实、没有表态的，他的材料写进这一节开头那两三句，不单列他的名字。
- 最后一节「## 现在的分歧」：剩下没有谈拢的是哪个判断，看到什么事发生就知道谁对。
- 资料里只有一位作者谈过，就写他一个人的看法和他前后的变化，不硬凑两边。
- 晚点LatePost 是一家媒体，提到它用「它」；它和别人放在一起，说「两边」「几家」，不说「两人」。
- 整篇 1500 到 2300 字。放在正文旁边的原话，全篇 6 到 10 处。""" + FIGURES

LAYOUT_CRITIQUE = """题目里是读者自己写的一个想法。你逐句看它站不站得住，讲清楚它跳过了哪一步，再给一个站得住的说法。

写法：
- 先把读者的原话拆开，一句一行，顺序和字都照原话：站得住的写「站得住：原话」，站不住的写「站不住：原话｜哪里不对」，
  竖线后面不超过 25 个字。拆出来的几句拼起来就是读者的原话，一个字不多一个字不少。
- 动笔以前把这个想法当成一条因果链来查：它说因为甲所以乙，甲到乙中间靠什么连着。甲要花多少钱，这笔钱是从哪里省出来
  或者赚回来的；撑着它的那件事会不会变，哪一年变。最要紧的发现多半在这里，整篇围着它写。
- 空一行，写一段 100 到 180 字，没有小标题：这个想法对在哪里，跳过了哪一步，跳过的那件事有多大。
  这一段把道理讲明白，数字最多两个，账留到后面几节再算。
- 后面 2 到 4 节，每节一行「## 小标题」，讲因果链上的一环，前一节的结果是后一节的起点：先把支持这个想法最有力的事实
  讲清楚，再讲它解释不了的事实。最要紧的那一环算出影响有多大：那件事变回从前，或者换成同行的样子，每 100 元收入
  少留下几元，放一张「每收 100 元」的表，一行一种情形。
- 最后一节「## 改过的说法」：一段话，60 到 100 字，是你认为站得住的版本：真正靠的是什么，原来漏掉的是哪一步，
  哪年哪件事发生了要重新看。读者直接拿去用，单独读也懂，不标出处。
- 整篇 1000 到 1500 字。放在正文旁边的原话，全篇 4 到 8 处。""" + FIGURES

LAYOUT_FREE = """题目是读者自己打的一个问题。他要的是这个问题的答案，和答案背后的道理。

写法：
- 第一段没有小标题，80 到 180 字，直接回答，把最要紧的道理讲出来。
- 后面按事情分节，每节一行「## 小标题」，不按文章分。问题小、一两段就讲得清的，不分节；问题大的分 2 到 5 节。
- 问的是某位作者的主要判断，挑他最当真的三到五条：反复写的，或者因此买了、卖了、放弃了哪家公司的，一条一节。
  每节先讲他看到的事，再讲他怎么一步步推出来，最后讲他因此做了什么、放弃了什么。顺手评的一篇财报、一带而过的公司不写。
- 问的是一段时间里几位作者说了什么，按他们谈的几件事分节，每件事讲清楚谁怎么看、为什么。
- 问题里问了几件事，每件都答到。
- 有几个数要放在一起比才看得懂，放一张 Markdown 表格，不超过 7 行。
- 整篇 400 到 1800 字，跟着问题的大小走。放在正文旁边的原话，每 300 字左右一处。
- 资料里没有谈到问的这件事，就只写一两句：这件事没有谈到，谈到的相近的是什么。""" + FIGURES

LAYOUT_DAY = """题目里的这一天，库里收了几篇文章，标题列在题目后面。资料里日期是这一天的，就是这几篇，整篇都在；
日期更早的几条，是同一位作者从前写的，或者别的作者谈同一件事时写的。读者还没有读这几篇，想知道这一天有什么值得弄懂的，
读完自己去挑一篇点开。

写法：
- 第一段没有小标题，80 到 160 字：这几篇里最值得弄懂的是哪件事，道理是什么。
- 后面按事情分 1 到 5 节，每节一行「## 小标题」，200 到 400 字，最值得弄懂的排在最前面。几篇讲的是同一件事，并成一节。
  先讲作者看到了什么，再讲他怎么一步步推到那个结论。讲完这一天的，再拿更早的资料接上：他从前怎么说（写到年月），
  这次多想通了哪一步、哪里改了；别的作者看法不同的，写谁、理由是什么。和从前一样、也没有人不同意的，就不提从前。
- 几句话的短帖、转来的材料、通知，放进最后一节「## 另外几篇」，一篇一两句，说清楚它讲了什么。没有这样的就不写这一节。
- 每一篇都写到。只有一篇的那天，就把这一篇讲透，不用凑几节。
- 整篇 400 到 1800 字，跟着这一天文章的多少走。放在正文旁边的原话，每 300 字左右一处，从这一天的文章里挑。"""

LAYOUT_LINE = """读者在读一篇文章，选中了里面的一句来问。你的回答印在那一句旁边的窄栏里，所以要短：
100 到 220 字，一到两段，没有小标题，没有表格。"""


LAYOUT_HERE = """读者在读一篇文章，读到一半停下来问了一个问题。资料是这篇文章本身。你的回答印在正文旁边的窄栏里：
120 到 350 字，一到三段，没有小标题，没有表格。

先直接回答，再讲这篇里是怎么说的、为什么会这样。放一处原话，挑最能回答这个问题的那一句。
这篇里没有讲到问的这件事，就只写一句「这篇没有讲到。」"""


def _short(task: str) -> str:
    return LAYOUT_LINE + "\n\n" + task


FORMS: dict[str, Form] = {
    form.id: form
    for form in (
        Form(
            id="explain",
            pattern="讲懂{company}这门生意",
            slots=(COMPANY,),
            gives="一家公司怎么赚钱、为什么是它赚到，五到七节，三千字上下",
            layout=LAYOUT_EXPLAIN,
            outlined=True,
            wants="文章要讲清楚：它的钱怎么收进来、花到哪里、剩下多少；客人为什么来，为什么一直留下；它和同行做法不一样的"
            "几件事，各省下或者多赚了谁的钱，同行为什么没有照做；它怎么走到今天的；主要的对手；往后靠什么增长；日期最近的股价和市值，"
            "这个价钱贵不贵。",
            aspects=(
                "{company}的收入从哪几块来，每一块占多少，利润率多少",
                "{company}每卖出一份东西，成本、费用和利润各是多少",
                "顾客为什么选{company}，为什么一直留下来",
                "{company}的护城河是什么，对手为什么学不会",
                "{company}怎么起步的，关键的几步是怎么走过来的",
                "{company}和主要对手比，差别在哪里",
                "{company}的增长从哪里来，还有多大空间",
                "{company}的市盈率和估值，现在的价格贵不贵",
                "什么会伤到{company}，最大的风险",
                "{company}的管理层和公司文化，赚来的钱怎么花",
            ),
            own="这家公司特有的几件事，例如它最有名的一个产品、一条规矩、一个对手、一次转折",
        ),
        Form(
            id="compare",
            pattern="把{a}和{b}放在一起比",
            slots=(Slot("a", "第一家公司"), Slot("b", "第二家公司")),
            gives="两家公司差在哪里、差距怎么拉开的，开头一张对照表，后面四到六节",
            layout=LAYOUT_COMPARE,
            outlined=True,
            wants="文章要讲清楚：两家差在哪里，差距是哪一年、因为什么事拉开的，各自凭什么，眼下各自难受的地方。"
            "两家都要挑到，把两家放在一起讲的最好。",
            aspects=(
                "{name}的收入、利润率和规模",
                "{name}的成本和费用，钱花在哪里",
                "顾客为什么选{name}",
                "{name}的护城河，对手为什么学不会",
                "{name}这些年怎么发展过来的",
                "{name}现在的问题和短处",
            ),
            own="两家直接碰上的地方，例如抢同一批客户、同一个地方开店、同一个产品",
        ),
        Form(
            id="change",
            pattern="{author}对{company}的看法怎么变的",
            slots=(AUTHOR, COMPANY),
            gives="一位作者对一家公司的看法按时间怎么变、什么让他改的主意，当时的价格和他的做法",
            layout=LAYOUT_CHANGE,
            outlined=True,
            wants="文章要讲清楚：他原来怎么看，卡在哪个问题上，哪件事或者哪个想法让他改了主意，当时的价钱，"
            "他买没买、放多少仓位，现在担心什么。他把说过的话再说一遍的，不挑。",
            aspects=(
                "为什么买{company}，为什么不买",
                "{company}多少市盈率，多少钱算便宜",
                "对{company}改变了看法，以前哪里想错了",
                "{company}最担心的地方，还没想明白的问题",
                "{company}的仓位，加仓、减仓、卖出",
            ),
            own="这位作者可能反复谈到的这家公司的几件事",
        ),
        Form(
            id="debate",
            pattern="关于{topic}，几位作者在争什么",
            slots=(Slot("topic", "话题", TOPIC_CHARS),),
            gives="几位作者对一件事都认什么、分歧在哪、各自的理由，争论点左右对着写",
            layout=LAYOUT_DEBATE,
            outlined=True,
            wants="文章要讲清楚：这件事本身是怎么回事，几位作者都认的事实，在哪几点上想法不同，各自怎么推到那个结论的，"
            "看到什么就能分出对错。每位作者都要挑到，几位谈的是同一点的最好。",
            aspects=(
                "{topic}为什么值得做，好处在哪里",
                "{topic}的风险和代价，为什么不看好",
                "{topic}花了多少钱，规模和进展的数字",
                "{topic}接下来会怎样，要看什么",
            ),
            own="这件事上最可能有分歧的几个点",
        ),
        Form(
            id="critique",
            pattern="帮我挑毛病：{claim}",
            slots=(Slot("claim", "你的想法", CLAIM_CHARS),),
            gives="在你写的想法上逐句批改：哪句站得住、哪句站不住、为什么，附一个改过的说法",
            layout=LAYOUT_CRITIQUE,
            wants="文章要讲清楚：这个想法哪里对，哪里不对。要挑的是最能支持它的事实，最能推翻它的事实，"
            "还有它没有提到、可是会改变结果的事。",
            own="两条是最能支持这个想法的事实，两条是最能推翻它的事实",
        ),
        Form(
            id="free",
            pattern="{question}",
            slots=(Slot("question", "问题", QUESTION_CHARS),),
            gives="直接回答读者自己打的问题，讲清楚背后的道理",
            layout=LAYOUT_FREE,
            wants="文章要直接回答这个问题，讲清楚为什么。",
            own="完整回答这个问题，资料里要讲到的几个方面",
        ),
        Form(
            id="day",
            pattern="{day}讲了什么",
            slots=(Slot("day", "日子", 20, read=_read_day),),
            gives="这一天的几篇文章讲了哪几件事、各自的道理，和作者从前的说法、别的作者的看法接上",
            layout=LAYOUT_DAY,
            outlined=True,
            wants="文章要讲清楚：这一天的几篇各讲了什么事，作者怎么一步步推到那个结论的，和他从前的说法比哪里变了，"
            "别的作者有什么不同的看法。这一天的每一篇都要挑到，更早的只挑能接上它们的。",
            nothing="这一天没有文章。",
        ),
        Form(
            id="line",
            pattern="解释这句：{line}",
            slots=(Slot("line", "选中的那句", CLAIM_CHARS),),
            gives="选中的那句话说的是什么事、账怎么算",
            layout=_short(
                "资料是这篇文章本身。讲清楚选中的这句说的是什么事：里面的账怎么算，行话是什么意思，"
                "它在前后文里撑着作者的哪个看法。不复述原句，不评价写得好不好，不放原话。"
            ),
            short=True,
            article=True,
        ),
        Form(
            id="before",
            pattern="以前也这么说吗：{line}",
            slots=(Slot("line", "选中的那句", CLAIM_CHARS),),
            gives="同一位作者在别的文章里对这件事怎么说，说法变没变",
            layout=_short(
                "资料是同一位作者的别的文章，选中的那句所在的文章和日期写在题目后面。写他在别处对这件事怎么说："
                "说法变没变，哪天说的，数字和理由有什么不同，放一两处原话。都没谈过这件事，就只写一句「作者在别的文章里没有谈过这件事。」"
            ),
            short=True,
            article=True,
            nothing="作者在别的文章里没有谈过这件事。",
        ),
        Form(
            id="against",
            pattern="谁不同意这句：{line}",
            slots=(Slot("line", "选中的那句", CLAIM_CHARS),),
            gives="别的作者谁不同意选中的这句、理由是什么",
            layout=_short(
                "资料是别的作者的文章，选中的那句所在的文章、作者和日期写在题目后面。写谁的看法和这句不一样，他的理由和事实是什么，"
                "放一两处原话。只有说法相同的，就写谁也这么看、理由有什么不同。都没谈过这件事，就只写一句「库里别的作者没有谈过这件事。」"
            ),
            short=True,
            article=True,
            nothing="库里别的作者没有谈过这件事。",
        ),
        Form(
            id="here",
            pattern="{question}",
            slots=(
                Slot("question", "问题", QUESTION_CHARS),
                # 问的时候正读到哪一段（那一段开头的几十个字）：回答摆在它旁边，模型也看得到。
                Slot("beside", "正读到的那一段", BESIDE_CHARS, optional=True),
            ),
            gives="只看这一篇，几句话回答读者读到一半问的问题",
            layout=LAYOUT_HERE,
            short=True,
            article=True,
        ),
    )
}
_SIZE = re.compile(r"整篇 (\d+) 到 (\d+) 字")


def size(form: dict | None) -> tuple[int, int]:
    """这种问法最少、最多写多少字（LAYOUT_* 里写着的），没有写的是 (0, 0)。"""
    match = _SIZE.search(FORMS[form["id"]].layout) if form else None
    return (int(match[1]), int(match[2])) if match else (0, 0)


# 12-23 以前，按天页、公司页、作者页、文章页的按钮带到问库页的是一段给模型的指令。旧回答的题目换成它问的事。
OLD_BUTTONS = {
    "汇总这段时间里各位作者的主要判断和提到的公司，按作者分组，每条带出处。": "这段时间的主要判断有哪些？",
    "这家公司在库里被怎么讨论？按时间梳理各位作者的核心判断和背后的机制，标出分歧和态度变化，每条带出处。":
        "几位作者怎么看这家公司？",
    "这位作者近期最核心的判断有哪些？每条写清他给出的机制，涉及哪些公司和行业，每条带出处。":
        "近期最核心的判断有哪些？",
    "概括这篇文章的核心论点和作者给出的机制，提到了哪些公司，每条带出处。": "这篇讲的是什么道理？",
}

# 搜索页上现成的五种，按这个先后列。
PAGE_FORMS = ("explain", "compare", "change", "debate", "critique")
# 把整句写出来就认得的几种（match）。
SPOKEN = (*PAGE_FORMS, "day")
# 文章页上的几种，回答写在那一句旁边。资料少、一次写完，次数和排队都跟上面几种分开算（ask.over_quota）。
NOTE_FORMS = tuple(form.id for form in FORMS.values() if form.article)
# 写法改得多了就加一：同一个问题 30 天里写过的直接打开旧的那篇，只认同一版的（ask.start 的 reuse）。
VERSION = 3

EXPAND_NOTE = """
这次要写的文章题目是「{title}」。「要点」写 4 条：{own}。{known}"""

_LATIN = re.compile(r"[A-Za-z0-9]")
_CJK = re.compile(r"[一-鿿]")


def _spaced(left: str, right: str) -> str:
    """中文和英文、数字挨着时空一格：「讲懂 Meta 这门生意」。"""
    if left and right and (
        (_CJK.match(left[-1]) and _LATIN.match(right[0])) or (_LATIN.match(left[-1]) and _CJK.match(right[0]))
    ):
        return left + " " + right
    return left + right


def _fill(pattern: str, values: dict[str, str]) -> str:
    out = ""
    for piece in re.split(r"(\{\w+\})", pattern):
        out = _spaced(out, values.get(piece[1:-1], "") if piece.startswith("{") else piece)
    return out


def clean(form_id, slots) -> dict | None:
    """页面或接口交来的问法，核过才用：{"id", "slots"}。没给问法是 None，给错了抛 ValueError（中文，直接给人看）。"""
    form_id = str(form_id or "").strip()
    if not form_id:
        return None
    form = FORMS.get(form_id)
    if form is None:
        raise ValueError(f"没有这种问法：{form_id[:20]}")
    given = slots if isinstance(slots, dict) else {}
    values: dict[str, str] = {}
    for slot in form.slots:
        text = " ".join(str(given.get(slot.name) or "").replace("\x00", " ").split())
        if not text:
            if slot.optional:
                continue
            raise ValueError(f"还没填{slot.label}")
        if len(text) > slot.limit:
            raise ValueError(f"{slot.label}不超过 {slot.limit} 个字")
        values[slot.name] = slot.read(text) if slot.read else text
    if form.id == "compare" and values["a"].casefold() == values["b"].casefold():
        raise ValueError("两家公司要不一样")
    return {"id": form.id, "slots": values}


# 试写时能换的几段提示词（挑、列提纲、写、改、对原文），和现成的一份提纲，每段最多这么长。
TRIAL_TEXTS = ("pick", "plan", "outline", "write", "reader", "edit", "verify")
TRIAL_CHARS = 16000
# 试写时 TRIAL_STEPS 这几步能换的模型。后一个贵三四倍、出字慢一半多，价钱见 docs/llm.md「不上线就试提示词」。
TRIAL_MODELS = ("deepseek-flash", "deepseek-v4-pro")
TRIAL_STEPS = ("plan", "write", "edit")


def clean_trial(value, form: dict | None, *, allowed: bool) -> dict | None:
    """试写（docs/llm.md「不上线就试提示词」）核过才用。没给是 None，不对抛 ValueError。

    pick、plan、write、reader、edit、verify 换掉那一步的提示词；plan 和后三样给空字符串是不要那一步。
    outline 是现成的一份提纲，不用再列。有提纲的照它一节一节分开写（ask_sections），sections: false 是一口气写。
    model 是列提纲、写、改这几步换用的模型（TRIAL_MODELS），model_for 写明只换其中哪几步。
    reuse 是上一次试写的编号，接着用它的资料和分批读的结果；再带 draft: true，连初稿也用它的，只重做改和核对。
    allowed：带了 unlisted、站点又设了站长邮箱才准用，别人拿不到一个随便写提示词的口子。
    """
    if value is None:
        return None
    if not allowed or form is None:
        raise ValueError("试写要带 form 和 unlisted，站点要设了站长邮箱")
    known = (*TRIAL_TEXTS, "sections", "model", "model_for", "reuse", "draft")
    if not isinstance(value, dict) or not set(value) <= set(known):
        raise ValueError(f"trial 里只能有 {'、'.join(known)}")
    out: dict = {}
    for name in TRIAL_TEXTS:
        if name not in value:
            continue
        text = value[name]
        if not isinstance(text, str) or len(text) > TRIAL_CHARS:
            raise ValueError(f"trial.{name} 要是 {TRIAL_CHARS} 字以内的文字")
        out[name] = text.replace("\x00", " ").strip()
    if out.get("plan") and out.get("outline"):
        raise ValueError("trial 里 plan 和 outline 只给一样：有现成的提纲就不用再列")
    if (sections := value.get("sections")) is not None:
        if not isinstance(sections, bool):
            raise ValueError("trial.sections 只能是 true 或 false")
        out["sections"] = sections
    if (model := value.get("model")) is not None:
        if model not in TRIAL_MODELS:
            raise ValueError(f"trial.model 只能是 {' 或 '.join(TRIAL_MODELS)}")
        out["model"] = model
    if (steps := value.get("model_for")) is not None:
        if not isinstance(steps, list) or not steps or any(step not in TRIAL_STEPS for step in steps) or not model:
            raise ValueError(f"trial.model_for 要和 model 一起给，从 {'、'.join(TRIAL_STEPS)} 里挑几步")
        out["model_for"] = steps
    if (reuse := value.get("reuse")) is not None:
        if not isinstance(reuse, int) or isinstance(reuse, bool) or reuse <= 0:
            raise ValueError("trial.reuse 要是上一次试写的编号")
        out["reuse"] = reuse
    if value.get("draft"):
        if value["draft"] is not True or "reuse" not in out:
            raise ValueError("trial.draft 只能是 true，要和 reuse 一起给")
        out["draft"] = True
    return out


def stored(scope: dict | None) -> dict | None:
    """llm_answers.scope 里记着的问法。旧回答没有，是 None；认不出的（问法后来撤掉了）也当没有。"""
    data = (scope or {}).get("form")
    if not isinstance(data, dict) or data.get("id") not in FORMS or not isinstance(data.get("slots"), dict):
        return None
    return data


def of(data: dict) -> Form:
    return FORMS[data["id"]]


def match(question: str) -> dict | None:
    """读者自己写的（或上一篇末尾列的）问题正好是某一句现成的问法，就按那种问法走。对不上是 None。"""
    text = " ".join((question or "").split())
    for form_id in SPOKEN:
        found = _shape(form_id).fullmatch(text)
        if found is None:
            continue
        try:
            return clean(form_id, found.groupdict())
        except ValueError:
            return None
    return None


@cache
def _shape(form_id: str) -> re.Pattern:
    out = ""
    for piece in re.split(r"(\{\w+\})", FORMS[form_id].pattern):
        if piece.startswith("{"):
            out += rf"\s?(?P<{piece[1:-1]}>\S(?:.*\S)?)\s?"
        else:
            out += re.escape(piece).replace("，", "[，,]\\s?").replace("：", "[：:]\\s?")
    return re.compile(out + "[。？！?!]?")


def title(data: dict) -> str:
    return _fill(of(data).pattern, data["slots"])


def sentence(form_id: str) -> str:
    """「讲懂〔公司〕这门生意」：要填的地方写着填什么。和读完能得到什么一起，写给调接口的 AI 看（/llms.txt、MCP）。"""
    form = FORMS[form_id]
    labels = {slot.name: f"〔{slot.label}〕" for slot in form.slots}
    return f"「{_fill(form.pattern, labels)}」，{form.gives}"


def parts(data: dict) -> list[tuple[str, str]]:
    """题目拆成 [(文字, 填空的名字或空)]，页面上把填的字画出来用。空格已经并进前一截。"""
    out: list[tuple[str, str]] = []
    line = ""
    for piece in re.split(r"(\{\w+\})", of(data).pattern):
        if not piece:
            continue
        name = piece[1:-1] if piece.startswith("{") else ""
        text = data["slots"].get(name, "") if name else piece
        joined = _spaced(line, text)
        if len(joined) > len(line) + len(text) and out:
            out[-1] = (out[-1][0] + " ", out[-1][1])
        out.append((text, name))
        line = joined
    return out


def aspects(data: dict, name: str = "") -> list[str]:
    """固定要找的几个方面。compare 每家各找一遍，name 是那一家。"""
    values = {**data["slots"], "name": name}
    return [_fill(text, values) for text in of(data).aspects]


def write_prompt(data: dict) -> str:
    form = of(data)
    return ask_style.write_prompt(form.id, form.layout, short=form.short)


def pick_prompt(data: dict, text: str = ask_style.PICK) -> str:
    """分批读的那一步的系统提示。text 换成别的就按那份读（试写时用）。"""
    return ask_style.fill(text, title=title(data), wants=of(data).wants, picks=PICKS, facts=FACTS)


def plan_prompt(data: dict, text: str = "") -> str:
    """动笔以前先列提纲的说明，这种问法的结构、一份示范也写在里面。text 换成别的就照那份列（试写时用）。"""
    form = of(data)
    return ask_style.fill(text or ask_style.plan_prompt(form.id), title=title(data), layout=form.layout)


def edit_prompt(data: dict, text: str = ask_style.EDIT, draft: str = "", *, plenty: bool = False) -> str:
    """改稿的说明。draft 是初稿，太长的写明现在多少字、改到多少字；太短的只在资料多（plenty）的时候说，
    资料少的本来就写不长，叫它写够字数就会编。"""
    least, most = size(data)
    note = ask_style.size_note(len(ask_quotes.plain(draft)), least if plenty else 0, most)
    return ask_style.fill(text, title=title(data), size=note)


def reader_prompt(data: dict, text: str = ask_style.READER) -> str:
    """写完请没读过资料的读者读一遍的说明。"""
    return ask_style.fill(text, title=title(data))


def verify_prompt(data: dict, text: str = ask_style.VERIFY) -> str:
    """写完拿原文逐句对一遍的说明。"""
    return ask_style.fill(text, title=title(data))


def expand_note(data: dict) -> str:
    """接在扩词说明后面：这个题目特有的几条要点。已经固定要找的不用它再写。"""
    form = of(data)
    if not form.own:
        return ""
    known = [_fill(text, {**data["slots"], "name": "两家"}) for text in form.aspects]
    listed = "下面这些已经在找，不用再写：" + "；".join(known) + "。" if known else ""
    return EXPAND_NOTE.format(title=title(data), own=form.own, known=listed)
