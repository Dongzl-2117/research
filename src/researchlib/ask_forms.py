"""问库的几种现成问法：题目怎么拼、固定要找哪几方面的原文、挑出来的按什么先后排。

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

前七种交出来的是挑好的几段原文，按道理的先后排着，开头两三句直接回答；文章页那几种是写在句子旁边的一两段话。
先放哪一步、后放哪一步写在 Form.order，怎么挑、怎么排在 ask_style。

这个模块只有文字和校验，不连库、不调模型。找原文在 ask_gather，挑和排在 ask_picks、ask_arrange。
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from functools import cache

from researchlib import ask_style
from researchlib.ask_picks import FIRST_PICKS, PICKS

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
    # 页面上的标题。pattern 是题目本身：认读者打的整句、给模型看、找以前写过的同一题都靠它，改了旧回答就对不上；
    # 页面上怎么叫只改这里。
    label: str
    slots: tuple[Slot, ...]
    # 这种问法读完能得到什么，给调接口的 AI 看。
    gives: str
    # 要挑能讲清楚哪几件事的原文，分批读的那一步照着挑（ask_style.SIFT）。
    wants: str = ""
    # 要讲的正好分成几样的，每一批都一样一样挑，写到的人少的那一样才不会被挤没（ask_picks）。
    steps: tuple[str, ...] = ()
    # 几样和先后没有关系的，一样一批地读：最可能讲到它的几十段放在一起比（ask_picks.shares）。别的按日期分批。
    by_step: bool = False
    # 挑出来的按什么先后排，分几组（ask_style.ARRANGE）。
    order: str = ""
    # 固定要找的几个方面，各写成文章里会出现的一句话，按意思各找一遍。
    aspects: tuple[str, ...] = ()
    # 让模型再补几条这个题目特有的，见 expand_note。
    own: str = ""
    # 文章页的问法：资料少，一次读完，回答是写在句子旁边的一两段话，怎么写在 layout。
    short: bool = False
    layout: str = ""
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

# —— 写在句子旁边的几种 ——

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
            label="{company}的商业模式",
            slots=(COMPANY,),
            gives="挑出讲它怎么赚钱、对手为什么学不会的几段原文，按道理的先后排好，开头两三句直接回答",
            wants="这一次要讲清楚的是下面列的七样。头一样和第六样写到的人少，见到讲出一件具体的事的就挑上："
            "创办的人当初想替谁做什么事；能多赚的时候为什么没有多赚，宁可自己少赚也不肯改的是哪一条，怎么挑人、怎么对员工和供应商。"
            "最后一样多数公司没有：客人成批地走了，利润因此往下掉，讲得出为什么的才算，主角是赢它的那个对手也可以挑；"
            "「竞争激烈」「将来可能」，一个地方、一块小业务没做好，都不算。",
            steps=(
                "替谁做事，做决定的时候把什么放在第一位",
                "钱从谁那里来，卖什么赚、卖什么不赚",
                "凭什么比同行卖得便宜，或者卖得更贵",
                "客人为什么来，为什么一直留下",
                "对手照着做卡在哪里",
                "管理层和员工怎么做事，文化健不健康",
                "什么事真伤到了它整门生意",
            ),
            by_step=True,
            order="从根本讲起，常见的先后是：它替谁做事，做决定的时候把什么放在第一位；钱因此从哪里来，卖什么赚、卖什么不赚；"
            "凭什么比同行卖得便宜，或者卖得更贵；客人为什么来，为什么一直留下；对手照着做卡在哪里；"
            "管理层和员工怎么做事，文化健不健康。"
            "资料题头下面写着「挑它是因为：讲……」的，是分批读的时候为那一样挑上的：几样都看一遍，讲得透的那几样各有一组，"
            "别让讲怎么赚钱的占掉三组。"
            "管理层和文化，选能多赚的时候没有多赚、宁可少赚也要守住一条规矩的那种事，讲出为什么；只抄一段守则、一句口号的不算。"
            "资料里有这样的事，页上一定要有一处讲它：单独一组，或者放进第一组，拿它说明做决定的时候把什么放在第一位。"
            "很多公司本来就没什么大问题，把它为什么好讲透就行，steps 里「真伤到了它整门生意」那一步写「没有」。"
            "资料讲清楚了客人成批地走、利润因此往下掉的，才在最后单独放一组讲为什么，开头也说到。"
            "分四到六组，一共八到十三处。",
            aspects=(
                "{company}的收入从哪几块来，每一块占多少，利润率多少",
                "{company}每卖出一份东西，成本、费用和利润各是多少",
                "顾客为什么选{company}，为什么一直留下来",
                "{company}的护城河是什么，对手为什么学不会",
                "{company}怎么起步的，关键的几步是怎么走过来的",
                "{company}和主要对手比，差别在哪里",
                "{company}的增长从哪里来，还有多大空间",
                "{company}的价钱怎么定，为什么比别人便宜或者贵",
                "{company}的生意出过什么事，客人和利润因此少了多少",
                "{company}的管理层和公司文化，赚来的钱怎么花",
            ),
            own="这家公司特有的几件事，例如它最有名的一个产品、一条规矩、一个对手、一次转折",
        ),
        Form(
            id="compare",
            pattern="把{a}和{b}放在一起比",
            label="{a}与{b}对比",
            slots=(Slot("a", "第一家公司"), Slot("b", "第二家公司")),
            gives="挑出讲两家差在哪里、为什么差的几段原文，按道理的先后排好，开头两三句直接回答",
            wants="这一次要讲清楚的是：两家从哪件事开始不一样，这件事怎么让一家多赚、一家少赚，客人在两家之间怎么选，"
            "差别往后会拉开还是缩小。把两家放在一起讲的最好，两家各自讲得透的也都要挑到。",
            steps=(
                "把{a}和{b}放在一起讲的：做法、文化从哪件事开始不一样，谁因此多赚",
                "{a}怎么赚钱，为什么赚得到",
                "{b}怎么赚钱，为什么赚得到",
                "客人在两家之间怎么选",
                "差别往后会拉开还是缩小，为什么",
            ),
            by_step=True,
            order="常见的先后是：两家从哪件事开始不一样；这件事怎么让一家多赚、一家少赚；客人在两家之间怎么选；差别往后会拉开"
            "还是缩小，为什么。两家都做得好的，讲清楚各自好在哪里，不硬分输赢。"
            "先用把两家放在一起讲的原文；没有的，一组里一家选一处。分三到五组，一共六到十处。",
            aspects=(
                "{name}的收入、利润率和规模",
                "{name}的成本和费用，钱花在哪里",
                "顾客为什么选{name}",
                "{name}的护城河，对手为什么学不会",
                "{name}这些年怎么发展过来的",
                "{name}比同行做得好的地方，不如同行的地方",
            ),
            own="两家直接碰上的地方，例如抢同一批客户、同一个地方开店、同一个产品",
        ),
        Form(
            id="change",
            pattern="{author}对{company}的看法怎么变的",
            label="{author}对{company}的观点变化",
            slots=(AUTHOR, COMPANY),
            gives="按时间排他当时写下的原话，看得出原来怎么想、哪件事让他改了主意、现在怎么看",
            wants="这一次要讲清楚的是：他原来怎么看，卡在哪个问题上；哪件事、哪个想法让他改了主意；当时的价钱，他买没买；"
            "现在怎么看。每个时期都要挑到，把说过的话再说一遍的不挑。说自己买了、加了、卖了多少的，"
            "只有一两句也挑，不算只谈股价。",
            steps=(
                "他那时怎么看这门生意，理由是什么",
                "哪件事、哪个想法让他改了主意",
                "当时的价钱，他买了、加了、卖了，还是没有动",
                "他现在怎么看，还有哪件事没想明白",
            ),
            order="按时间先后分组，一组是一段时期，小标题写明是哪年哪月、他那时的看法或者动作，"
            "例如「2024 年 9 月，首次买入」「2025 年 3 月，对门店增速的疑问」，年月后面用逗号隔开，可以长到 24 个字。"
            "每组选他那时自己写的话，讲出理由的优先；"
            "改主意的那一次选得最细，真的买了、加了、卖了的那几次要有，不算下面说的「只谈股价」："
            "放下去多少钱，比说看好更说明他怎么想。"
            "最后一组是他现在怎么看，照他自己写的轻重：看好在哪里，还有什么没想明白，不单挑担心的那几句。"
            "没改过主意的，排他一直怎么看、后来换了哪条理由。"
            "开头第一句就说他从怎么看改成了怎么看，写明哪年哪月；后面说是什么让他改的，他因此买了还是卖了，现在怎么看。"
            "例如「2024 年 9 月他嫌店开得太快，没有买，2025 年 3 月看到老店的收入没有掉，买进一成」。一句报一个日期、"
            "各说各的，读者看不出变没变，不这样写。变化最大的那一次一定写进开头：看好变成不看好，要的价钱、算出来的收益变了，都算。"
            "分三到五组，一共六到十处。",
            aspects=(
                "为什么买{company}，为什么不买",
                "{company}多少市盈率，多少钱算便宜",
                "对{company}改变了看法，以前哪里想错了",
                "{company}还没想明白的问题，后来怎么想明白的",
                "{company}的仓位，加仓、减仓、卖出",
            ),
            own="这位作者可能反复谈到的这家公司的几件事",
        ),
        Form(
            id="debate",
            pattern="关于{topic}，几位作者在争什么",
            label="{topic}的作者观点分歧",
            slots=(Slot("topic", "话题", TOPIC_CHARS),),
            gives="几位作者在每个争的点上各自的原话和理由，看得出为什么得出不同的结论",
            wants="这一次要讲清楚的是：这件事是怎么回事，几位作者都认的事实；他们在哪一点上想法不同，各自怎么推出来的；"
            "看到什么就能分出对错。每位作者都要挑到，几位谈的是同一点的最好。",
            order="先放大家都认的事实；再一个争的点一组，每组至少两位作者，各选一处讲出理由的，意见相反的挨着放；"
            "最后放看到什么就能分出对错的。只有一位作者谈过的，排他一个人的看法和理由；几位看法差不多的，开头照实说没有争，"
            "排各自的理由，不硬凑两边。小标题写争的那件事，"
            "写成名词，例如「无店员对客流的影响」。"
            "开头几句写清楚谁和谁争的是哪一点，写作者的名字。分三到五组，一共六到十处。",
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
            label="观点检验：{claim}",
            slots=(Slot("claim", "观点", CLAIM_CHARS),),
            gives="挑出最能支持和最能推翻这个想法的原文，开头说清楚哪一半站得住、跳过了哪一步",
            wants="题目里是读者自己的一个想法。支持它的和推翻它的都要挑到，不看哪一边的多。",
            steps=("最能支持它的事实和道理", "它解释不了的、能推翻它的", "它没有提到、却会改变结果的那件事"),
            order="题目里是读者自己的一个想法。先放最能支持它的；再放它解释不了的、能推翻它的；最后放它没有提到、却会改变结果的。"
            "开头几句先说哪一半站得住，哪一半站不住，再说它跳过了哪一步。分两到四组，一共五到八处。",
            own="两条是最能支持这个想法的事实，两条是最能推翻它的事实",
        ),
        Form(
            id="free",
            pattern="{question}",
            label="{question}",
            slots=(Slot("question", "问题", QUESTION_CHARS),),
            gives="挑出最能回答这个问题的几段原文，按道理的先后排好，开头两三句直接回答",
            wants="要挑能直接回答这个问题、讲清楚为什么的。",
            order="第一组放直接答上他问的那一句的，往后几组才一步一步讲为什么。问了几件事，每件都答到。问的是某位作者的主要判断，"
            "一条判断一组，挑他反复写的、因此买了或者放弃了哪家公司的。问题小的一组就够，两三处；问题大的分三到五组，"
            "一共六到十处。",
            own="完整回答这个问题，资料里要讲到的几个方面",
        ),
        Form(
            id="day",
            pattern="{day}讲了什么",
            label="{day}重点",
            slots=(Slot("day", "日子", 20, read=_read_day),),
            gives="这一天的每一篇挑出讲得最透的一两段原文，和作者从前的说法、别的作者的看法接上",
            wants="这一天的几篇标题列在题目后面。要挑的是：作者看到了什么，怎么推到那个结论的。这一天的每一篇都要挑到；"
            "更早的只挑看得出说法变了的，和别的作者不同意的。",
            order="日期是这一天的几篇是主角，更早的是用来对照的。一件事一组，最值得弄懂的排最前面，这一天的每一篇至少选一处。"
            "从前的说法不一样、别的作者看法相反的，接在那一组后面。几句话的短帖、转来的材料并进最后一组，小标题写「另外几篇」。"
            "一组一到三处。开头几句说这一天最值得弄懂的是哪件事，道理是什么。",
            nothing="当日没有文章。",
        ),
        Form(
            id="line",
            pattern="解释这句：{line}",
            label="释义：{line}",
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
            label="历史观点：{line}",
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
            label="不同观点：{line}",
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
            label="{question}",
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
VERSION = 19
# 从这一版起，前七种问法交出来的是挑好的原文（ask_arrange）。以前的是一篇文章，页面照旧排。
ARRANGED = 4

EXPAND_NOTE = """
这次要回答的是「{title}」。「要点」写 4 条：{own}。{known}"""

_LATIN = re.compile(r"[A-Za-z0-9]")
_CJK = re.compile(r"[一-鿿]")


def _spaced(left: str, right: str) -> str:
    """中文和英文、数字挨着时空一格：「讲懂 Meta 这门生意」。"""
    if left and right and (
        (_CJK.match(left[-1]) and _LATIN.match(right[0])) or (_LATIN.match(left[-1]) and _CJK.match(right[0]))
    ):
        return left + " " + right
    return left + right


def fill(pattern: str, values: dict[str, str]) -> str:
    """把 {名字} 换成 values 里的字。"""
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
            raise ValueError(f"请填写{slot.label}")
        if len(text) > slot.limit:
            raise ValueError(f"{slot.label}不超过 {slot.limit} 个字")
        values[slot.name] = slot.read(text) if slot.read else text
    if form.id == "compare" and values["a"].casefold() == values["b"].casefold():
        raise ValueError("请填写两家不同的公司")
    return {"id": form.id, "slots": values}


# 试写时能换的几段提示词（分批挑、排、从头看），每段最多这么长。
TRIAL_TEXTS = ("pick", "arrange", "recheck")
TRIAL_CHARS = 16000
# 试写时排和看这两步能换的模型。后一个贵三四倍、出字慢一半多，价钱见 docs/llm.md「不上线就试提示词」。
TRIAL_MODELS = ("deepseek-flash", "deepseek-v4-pro")


def clean_trial(value, form: dict | None, *, allowed: bool) -> dict | None:
    """试写（docs/llm.md「不上线就试提示词」）核过才用。没给是 None，不对抛 ValueError。

    pick、arrange、recheck 换掉那一步的提示词；recheck 给空字符串是不要那一步。model 是排和看这两步换用的模型。
    reuse 是上一次试写的编号，接着用它的资料和分批读的结果，只重做后两步。
    allowed：带了 unlisted、站点又设了站长邮箱才准用，别人拿不到一个随便写提示词的口子。
    """
    if value is None:
        return None
    if not allowed or form is None:
        raise ValueError("试写要带 form 和 unlisted，站点要设了站长邮箱")
    known = (*TRIAL_TEXTS, "model", "reuse")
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
    if (model := value.get("model")) is not None:
        if model not in TRIAL_MODELS:
            raise ValueError(f"trial.model 只能是 {' 或 '.join(TRIAL_MODELS)}")
        out["model"] = model
    if (reuse := value.get("reuse")) is not None:
        if not isinstance(reuse, int) or isinstance(reuse, bool) or reuse <= 0:
            raise ValueError("trial.reuse 要是上一次试写的编号")
        out["reuse"] = reuse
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
    """题目：给模型看，也拿它认以前写过的同一题。"""
    return fill(of(data).pattern, data["slots"])


def heading(data: dict) -> str:
    """页面上的标题。"""
    return fill(of(data).label, data["slots"])


def sentence(form_id: str) -> str:
    """「讲懂〔公司〕这门生意」：要填的地方写着填什么。和读完能得到什么一起，写给调接口的 AI 看（/llms.txt、MCP）。"""
    form = FORMS[form_id]
    labels = {slot.name: f"〔{slot.label}〕" for slot in form.slots}
    return f"「{fill(form.pattern, labels)}」，{form.gives}"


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
    return [fill(text, values) for text in of(data).aspects]


def arranged(scope: dict | None, stats: dict | None) -> bool:
    """这一条交出来的是不是挑好的原文。文章页上的短回答、以前写的文章不是。"""
    form = stored(scope)
    return form is not None and not of(form).short and int((stats or {}).get("version") or 0) >= ARRANGED


def write_prompt(data: dict) -> str:
    """文章页上那几种短回答的说明。"""
    return f"{ask_style.WRITING}\n\n{of(data).layout}"


def steps(data: dict) -> list[str]:
    """要讲清楚的几样（Form.steps），填好了名字。"""
    return [fill(step, data["slots"]) for step in of(data).steps]


def step_sentences(data: dict) -> list[tuple[str, tuple[str, str]]]:
    """拿去和资料比意思的（ask_gather.nearest）：[(哪一样, (光写这一样的, 前面带着公司名的))]。

    光写道理的那句，讲得透可是没提名字的段落排得上来；带名字的那句，主角是别家的不会占满。两句的分加起来用。
    """
    named = "和".join(data["slots"].values())
    return [(step, (step, f"{named}，{step}")) for step in steps(data)]


def pick_prompt(data: dict, text: str = ask_style.SIFT, *, first: str = "") -> str:
    """分批读、挑出最该读的那一步。first 是这一批照哪一样放到一起的，先挑它。
    text 换成别的就按那份读（试写时用），下面几步一样。"""
    form, how, listed = of(data), ask_style.SIFT_LIST, steps(data)
    if listed:
        listed.sort(key=lambda step: step != first)
        shown = "\n".join(ask_style.fill(ask_style.SIFT_STEP, step=step) for step in listed)
        how = ask_style.fill(
            ask_style.SIFT_FIRST if first else ask_style.SIFT_STEPS,
            step=first, most=FIRST_PICKS, each=max(2, PICKS // len(listed)), steps=shown,
        )
    return ask_style.fill(ask_style.fill(text, how=how), title=title(data), wants=form.wants, picks=PICKS)


def arrange_prompt(data: dict, text: str = f"{ask_style.ARRANGE}\n\n\n{ask_style.ARRANGE_EXAMPLE}") -> str:
    """把挑出来的排成一页的那一步。"""
    return ask_style.fill(text, title=title(data), order=of(data).order)


def recheck_prompt(data: dict, text: str = ask_style.RECHECK) -> str:
    """排好以后从头看一遍的那一步。"""
    return ask_style.fill(text, title=title(data))


def expand_note(data: dict) -> str:
    """接在扩词说明后面：这个题目特有的几条要点。已经固定要找的不用它再写。"""
    form = of(data)
    if not form.own:
        return ""
    known = [fill(text, {**data["slots"], "name": "两家"}) for text in form.aspects]
    listed = "下面这些已经在找，不用再写：" + "；".join(known) + "。" if known else ""
    return EXPAND_NOTE.format(title=title(data), own=form.own, known=listed)
