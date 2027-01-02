"""一段原文先给读者看哪几句，哪半句画线。搜索页的每一条、AI 挑出来的每一段（ask_arrange）都这样排。

原文一个字不改，只决定摆出来的从哪一句到哪一句：从整句开始，到整句结束，前后的收着，点「展开」原处打开。
以前检索页按字数截（220 字，从半句话中间开始，前后各一个省略号），读不成一段话，条条都要点开才看得懂。
Zhilin 12-23：「我只是觉得搜索结果 和搜索页面都不好」。

纯文字，不连库、不调模型。
"""

from __future__ import annotations

import difflib
import math
import re
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import cached_property, lru_cache
from itertools import accumulate, groupby, pairwise

from researchlib import grids
from researchlib.ask_quotes import sentences, squash, squashed
from researchlib.filings import NAME_ROW, PAGE_ROW, Row, name_above, row
from researchlib.financial_evidence import numeric_signature
from researchlib.output_safety import redact_subscription_links
from researchlib.present_text import polish_display_text, rejoin_chunk_lines, rejoin_phrases

# 先摆出来的大约这么多字，手机上七八行。
SHOWN = 170
# 文章里的表格，除了列名，至少摆这么多行。
GRID_ROWS = 4
# 一个词都没写到的一段，从头摆起，摆不满这么多成的（一行标题、一行「文章目录：」）往后找。
PLENTY = 0.4
# 一句话比这长的（口述稿、识图的字常常一逗到底），在分号、逗号处再分，免得一条就占满一屏。
LONG = 130
# 画线的那半句最长这么多字，最短也要有这么多（「美团与淘宝闪购：」这样的几个字不算一句话）。
KEY = 60
KEY_LEAST = 8
# 英文按字母数，同样的意思大约是中文的两倍半长。
LATIN = 2.5
# 这么长的一行，在同一段里又一字不差地出现，算写了两遍。
REPEATED = 20
# 两段字这么像，算同一段话。
ALIKE = 0.75
# 哪一处像是答上了（Places.likely）：写到的词够不够多，问话里挨着的两个字写到几成，字数的对数，各乘多少。拿小模型给
# 2,600 段原文里 38,000 处打的分配出来的。
LIKELY = 2.0, 4.0, 0.6
# 和读过的一处整个重着的，减这么多再排先后（Places.hopes）。
LAPPED = 0.6
# 一句话里这么多成的字，三个三个连着出现在另一段里，算那一段已经说过这一句。去掉搜的词剩不到 SAID_LEAST 个的看不出来。
SAID = 0.55
SAID_LEAST = 8
# 两个字两个字地比，后面那几句有这么多成前面写过，就是又说了一遍。452 个问题的第一页里够这个数的十来对，条条都是；
# 只有一半的，另一半是新的，照列。
RETOLD = 0.6
RETOLD_LEAST = 30
# 用汉字写的数（三百亿、五十）。numeric_signature 只认阿拉伯数字。
_SPELLED = re.compile("[一二两三四五六七八九十百千][十百千万亿][零一二三四五六七八九十百千万亿]*")

# 比两句话时，一个汉字、一个英文词、一个数各算一个字。
_WORD = re.compile(r"[a-z]+|\d+(?:\.\d+)?|[^\W_a-z\d]")

# 软连字符、零宽空格：有的公众号正文里每隔几个字夹一个，页面上看不见，却让字对不上、行断不开。
_INVISIBLE = dict.fromkeys(map(ord, "\u00ad\u200b\u200c\u200d\u2060\ufeff"))
# 没下下来的外链图在正文里留的那一行，搜索页本来就不放图，不占地方。
_NO_IMAGE = re.compile(r"\s*\*?\[外部图片已省略\]\*?\s*")
# 人名中间的缩写（Brian T. Olsavsky）不算一句的结尾。
ENGLISH_END = re.compile(r"(?<!\b[A-Z])[.!?][\"”’)]*\s+(?=[\"“(]?[A-Z])")
_CJK = re.compile(r"[\u3400-\u9fff]")
_CJK_RUN = re.compile(r"[\u3400-\u9fff]{3,}")
_STRONG = re.compile(r"[；;]")
# 「4,611 家」「10:30」「August 30, 2026」里的逗号、冒号不断句。
_INSIDE = r"(?<=\d)(?:[,:](?=\d)|,(?=\s(?:19|20)\d\d\b))"
_STOPS = "，,；;：:。！？!?"
# 括号里说着整句话的：「一年多赚两成（只算这几条街，别处还要多）」。
_REMARK = rf"[（(][^（）(){_STOPS}\n]{{1,80}}[{_STOPS}][^（）()\n]{{1,80}}[）)]"
# 逗号都在括号里的，断在括号后面的顿号：「青石洗衣（还在开店，去年多了三家）、大学城的几家……」。
_WEAK = re.compile(rf"(?!{_INSIDE})[，,：:]|{_REMARK}、")
# 文章名、括号里的逗号、问号不断句：「如文章《买入苹果，苹果到底强在哪里？》所说」。
_NAME = re.compile(r"《[^《》\n]{1,80}》")
_BRACKETS = re.compile(rf"{_NAME.pattern}|[（(][^（）()\n]{{1,80}}[）)]")
# 指到作者另一篇：「28 倍市盈率（参考：苹果到底强在哪里？）」。
_SEE = re.compile(r"[（(](?:参考|参见|详见|见)[：:][^（）()\n]{1,80}[）)]")
# 长的书名号里是文章的标题，说的是另一篇讲什么，这一段没有讲：自成一小句，里面的词不算，指到另一篇的也是。
# 《穷查理宝典》这样的书名短，照常。
_TITLE = re.compile(rf"《[^《》\n]{{8,80}}》|{_SEE.pattern}")
# 一句话中间说着整句话的括号，也自成一小句。
_ALONE = rf"{_TITLE.pattern}|(?<=[^{_STOPS}\s]){_REMARK}"
_CLAUSE = re.compile(rf"(?:{_ALONE}|(?:《[^《》\n]{{1,7}}》|(?!{_ALONE})[^{_STOPS}]|{_INSIDE})++)[{_STOPS}]*")
_EDGE = " \t，,；;：:。！？!?、.…“”‘’「」『』\"'"
# 接着上一句说的开头，单独摆出来看不懂在说谁：前面还有地方就把上一句带上。
_LEANS = re.compile(
    r"(?:所以|因此|因而|于是|但是?|可是|然而|而且?|不过|并且|同时|然后|其中|另外|再|反而|否则|这|那|它|他|她|其|该|前者|后者"
    r"|意味着|也就是|换句话说|换言之|由此|可见|甚至|尤其|特别是|上述)"
    r"|(?:This|That|These|Those|It|Its|They|Their|He|She|But|So|However|Therefore|Thus)\b"
)
# 原文数着「1、2、3」讲的，某一条的开头：「2.超低成本的门店，……」。「2.5 亿元」不是。
_COUNTED = re.compile(
    r"\s*(?:[（(]?(?:\d{1,2}|[一二三四五六七八九十]{1,2})[.．、)）](?!\d)|第[一二三四五六七八九十][，,、：:点条]|其[一二三四五])")
# 「虽然……」「如果……」「当……后」只说了半句，要紧的是后面那半句：画线不能停在这里。
_HALF = re.compile(
    r"(?:^|[，,；;：:。])\s*(?:所以|但是?|而且?|可是|因为)?[，,]?\s*"
    r"(?:(?:虽然|虽说|尽管|即使|即便|哪怕|如果|要是|只要|只有|除非|不仅|不但|不只|一旦|随着|当(?![然地时年下前成作中初日天月代]))"
    r"[^，,；;：:。]*"
    r"|[^，,；;：:。]*(?:(?<![最今往前背落售])后|(?<![小及实同当平随按即临])时|时候))$"
)
# 只画了一小句，里面说了因为什么，结果在后面：「美团外卖的单均毛利确实因为竞争，从1.23掉到了1.09元」。
_CAUSE = re.compile(r"[^，,；;：:。]*(?<!是)(?:因为|由于)[^，,；;：:。]{1,15}")
# 下一小句这样开头，要说的在那里：「内核不是大仓库、会员费，而是……」。
_TURNS = re.compile(r"\s*而(?:是|在于)")
_PAIRS = (("“", "”"), ("‘", "’"), ("「", "」"), ("『", "』"), ("《", "》"), ("（", "）"), ("(", ")"))
# 原文在这样的地方换了行，下一行接着说：「……的入场券，但」。
_DANGLING = re.compile(r"[，,、（(“‘「『《]\s*(?:但是?|而且?|因为|所以|如果|并且?|和)?\s*$")
# 「以上 15 点基本诠释了好公司的标准」：说的是前面那一列，光看这一句等于没答。「以上海为例」不算。
_POINTS_BACK = re.compile(r"\s*以上\s*(?:[\d一二两三四五六七八九十几]+\s*[点条个种项]|就?是|这)")
# 截图里的标题让 App 截断了：「整体抽成费率由约11%...」。
_CUT_OFF = re.compile(r"(?:\.{3}|…)\s*$")
# 作者指到自己别的文章：「（参考：某篇的标题）」，标题常常另起一行。见 _asides。
_ASIDE = re.compile(r"\s*[（(]\s*(?:参考|参见|详见|见)[：:]")
# 评论区每条上面写着谁、什么时候：「乘风破浪 回复网友（2024-11-22 22:40）」（zsxq_comments）。
_STAMP = re.compile(r"[^（）]{1,40}（\d{4}-\d\d-\d\d \d\d:\d\d）")
# 截图里的帖子，上面单独一行写着几号几点发的。整篇是一个帖子的，打头那行还带着编号：
# 「王小明（2026-01-02 10:30，topic_id 481）」。
_POSTED = re.compile(
    r"\d{4}[-/.年]\d{1,2}[-/.月]\d{1,2}日?\s*\d{1,2}:\d\d(?::\d\d)?"
    r"|[^（）]{1,40}（\d{4}-\d\d-\d\d \d\d:\d\d，topic_?id \d+）")
# 识图给小字加的一行注（ocr_units.SMALL_NOTE），文章开头的「文丨某某」「编辑丨某某」「收听本文音频：」：先不摆，展开了
# 看得到。
_NOISE = re.compile(
    r"\s*(?:（小字，可能认错）|(?:文|编辑|采访|撰文|作者|记者|整理|制图|题图|设计|运营|监制)\s*[丨|｜][^。！？!?|]{0,40}"
    r"|收听(?:本文|这篇文章)[^，。：:]{0,8}[：:]|Listen to this (?:post|update|article)[^.:]{0,20}:)\s*", re.I)
# 「——段永平」：上面那段话是谁说的，跟着上面走；下面是另一段话。
_SIGNED = re.compile(r"\s*(?:—{1,2}|–|--)\s*[^，。；：！？!?]{1,24}")
# 「王小明：……」「晚点 Auto：……」：这一行是谁说的。
_SPEAKER = re.compile(r"\s*[^\s，。：:！？!?、；（）“”「」][^，。：:！？!?、；（）“”「」]{0,24}[：:]")
_ENDS = "。！？!?…”’」』）)》】"
_QUOTE_OPENS, _QUOTE_CLOSES = "“「『", "”」』"
_LEFTOVER = " \t，,；;：:。、！？!?”’」』）)》】"
# 句末标点后面可能还跟着的引号、括号。
_CLOSERS = " ”’」』）)》】\"'"
_OPENERS = " “‘「『（(《【"

# 讲道理的话里常见的词：因果，和钱从哪里来、花到哪里去（_DEALS）。Zhilin 11-17 定的好段落是「讲清公司怎么赚钱、
# 为什么能赚钱」。「省」不算「河南省」「省份」「省略」里的，「靠」不算「靠谱」「可靠」里的。
_DEALS = re.compile(
    r"(?<![江东南西北州川徽建苏肃海林宁各反跨个两亚邻壁抖省])省(?![略份市区会级委内外道际长理局重])"
    r"|赚|毛利|净利|利润|成本|费用|周转|复购|规模|差价|定价|价格|效率|粘性|份额|垄断"
    r"|会员费|年费|加价|采购|租金|库存|佣金|抽成|补贴|续费|留存|差异化|心智"
    r"|\b(?:profit(?:s|able|ability)?|margins?|costs?|pric(?:e|es|ing)|scale|efficien(?:t|cy|cies)"
    r"|monopol(?:y|ies)|differentiat(?:ed|ion)|commoditi[sz]ed?|incentives?)\b",
    re.I,
)
_REASONS = re.compile(
    r"因为|所以|因此|从而|导致|意味着|只要|只有|才能|才会|(?<!可)靠(?![谱近拢])|本质|原因|关键"
    r"|\b(?:because|therefore|thus|hence|means that|which means|leads? to|results? in|due to|thanks to|depends? on"
    r"|reasons?|why)\b|" + _DEALS.pattern,
    re.I,
)
# 报数字的小句，写着「利润」「费用」也没有讲为什么：「净利润为 20 亿美元，同比增长 11%」「毛利 2200 亿美元」。
_REPORTED = re.compile(
    r"(?:为|达|约|是|：|:|营收|收入|利润|毛利|净利|费用|成本|开支) ?\d[\d,.]* ?亿|同比|环比"
    r"|\byear[- ]over[- ]year\b", re.I)
# 目录里的标题多少字，见 _contents。
TITLE_LEAST = 6
TITLE_MOST = 40
# 不超过这么多字的问句算在问，见 _asking。
ASKING = 30
# 这样的词写到这么多个就算讲透了，再多不加分。
_ENOUGH = 4
# 问的是怎么赚钱，不是哪件事。同时问了公司时，讲出成本、毛利、会员费的几句就是在答「商业模式」，不必写着这四个字；
# 只写着这四个字的（「讨论它很重要，因为关系到整个商业模式」）等于没答。「护城河」不算：讲护城河的句子多半写着它。
_ASKS = re.compile(r"(?:商业|生意|盈利|赚钱|经营)模式|(?:赚|挣)钱|盈利|\bbusiness models?\b", re.I)
# 写着这几个字算四成，另外六成看讲了几样账，三样算满。
_NAMED = 0.4
_TOLD = 3

Groups = Sequence[tuple[float, Sequence[str]]]


@dataclass(frozen=True)
class Unit:
    """断句以后的一小截：第几行，在这一行里从哪到哪。"""

    line: int
    start: int
    end: int

    def of(self, lines: Sequence[str]) -> str:
        return lines[self.line][self.start : self.end]


@dataclass(frozen=True)
class Shown:
    """排好的一段。lines 一行一段，每段切成几截 (文字, 样子)：样子是空的照常显示，"key" 画线，"rest" 先收着，
    "name" 是下面几行表格的表名。"""

    lines: tuple[tuple[tuple[str, str], ...], ...]
    chars: int
    hidden: int
    # 先摆的这几句把搜的词写全了几成、讲没讲道理，0 到 1。搜索页同一页里按它再排一遍先后。
    answers: float = 0.0
    # 公司财报的（filed）：几行表格在网页上排成一张表。
    filing: bool = False

    @property
    def pieces(self) -> list[str]:
        """先摆出来的那几句，中间收着字的分开给。"""
        return [text for line in self.lines for text, look in line if look != "rest"]

    @cached_property
    def text(self) -> str:
        """先摆出来的那几句，不带收着的。排一页要和别的段落来回比，一段要读几十遍。"""
        kept = ("".join(text for text, look in line if look != "rest").strip() for line in self.lines)
        return "\n".join(line for line in kept if line)

    @property
    def key(self) -> str:
        return "".join(text for line in self.lines for text, look in line if look == "key")

    @property
    def bare(self) -> bool:
        """摆出来的只有一个名字、一行小标题：一张单子里的「10. 青岛啤酒」，图上的「好利来」。"""
        return "\n" not in self.text and _is_heading(self.text)


def alike(one: str, two: str) -> bool:
    """是不是同一段话：一篇发在公众号又发在星球，自己又说了一遍，同一段英文引文在两篇里各译了一遍。

    数字不一样的不算（两个季度的业绩，句子差不多）。
    """
    short, long = sorted((squash(one), squash(two)), key=len)
    if short in long:
        return len(short) >= REPEATED or short == long
    # 逐字对齐最费时，先看两个上限：长短差得多的、用的字就不一样的，对齐了也够不着。
    both = len(short) + len(long)
    if 2 * len(short) <= ALIKE * both or 2 * (Counter(short) & Counter(long)).total() <= ALIKE * both:
        return False
    if _figures(one) != _figures(two):
        return False
    return difflib.SequenceMatcher(None, short, long, autojunk=False).ratio() > ALIKE


def _figures(text: str) -> tuple:
    return numeric_signature(text), _SPELLED.findall(text)


def repeats(said: str, before: str, groups: Groups = ()) -> bool:
    """这一句，前面那一段里是不是已经说过了。

    比 alike 松：作者反复引自己写过的一句，每次译得不一样，前后带的话也不一样，整段比不像，这一句还是那一句。
    搜的词（groups）条条都写着，去掉再比；写着前面没有的数的不算，两个季度的业绩句子差不多。
    """
    now = _words(said, groups)
    if len(now) < SAID_LEAST:
        return False
    then = _words(before, groups)
    known = {tuple(then[at : at + 3]) for at in range(len(then) - 2)}
    same = {at + step for at in range(len(now) - 2) if tuple(now[at : at + 3]) in known for step in range(3)}
    return len(same) >= SAID * len(now) and _no_new_figures(said, before)


def retold(said: str, before: str) -> bool:
    """这几句，前面那一段差不多都说过了：同一段英文在两篇里各译了一遍，公众号写的在星球里又说了一遍。

    比 alike 松：只看后面这几句有多少是说过的，前面那段多带了几句不管。写着前面没有的数的不算。英文按字母比，哪两段
    都像，不看。
    """
    now = _twos(said)
    return (
        now.total() >= RETOLD_LEAST and not _latin(said) and (now & _twos(before)).total() >= RETOLD * now.total()
        and _no_new_figures(said, before)
    )


def _no_new_figures(said: str, before: str) -> bool:
    return all(set(new) <= set(old) for new, old in zip(_figures(said), _figures(before), strict=True))


@lru_cache(maxsize=2048)
def _twos(text: str) -> Counter[tuple[str, str]]:
    return Counter(pairwise(squash(text)))


def _words(text: str, groups: Groups) -> list[str]:
    folded = text.casefold()
    for form in sorted({form.casefold() for _weight, forms in groups for form in forms if form}, key=len, reverse=True):
        folded = folded.replace(form, " ")
    return _WORD.findall(folded)


def tidy(text: str) -> list[str]:
    """库里的一段正文排成页面上的几行，和阅读页同一套规则：被排版切开的句子接回去，订阅地址遮掉。

    2016 年前后的 Stratechery，引文在正文里连着写两遍；一字不差的长行只留第一次。公司财报的不去重：两张表里
    有一样的行；写着第几页的那一行不摆，点标题就到那一页。
    """
    clean = polish_display_text(redact_subscription_links(text or "")).translate(_INVISIBLE)
    filing = PAGE_ROW.search(clean) is not None
    seen: set[str] = set()
    out = []
    for line in rejoin_chunk_lines(clean):
        if _NO_IMAGE.fullmatch(line) or PAGE_ROW.fullmatch(line) or line in seen:
            continue
        if len(line) >= REPEATED and not filing:
            seen.add(line)
        out.append(line)
    return out if filing else rejoin_phrases(out)


def units(lines: Sequence[str]) -> list[Unit]:
    out: list[Unit] = []
    for number, line in enumerate(lines):
        long = int(LONG * LATIN) if _latin(line) else LONG
        for start, end in sentences(line):
            if out and out[-1].line == number and not squash(line[start:end]):
                # 「（先从利润开始吧！）。」后面单剩一个句号，算前一句的。
                out[-1] = Unit(number, out[-1].start, end)
                continue
            out += [Unit(number, a, b) for a, b in _split(line, start, end, long)]
    return out


def _latin(text: str) -> bool:
    return len(_CJK.findall(text)) * 5 < len(text)


def _split(line: str, start: int, end: int, long: int) -> list[tuple[int, int]]:
    """英文先按句号断。太长的一句先在分号处分，还长的在逗号处分，再长的才在括号里的逗号处分；每截至少 long 的一半，
    不碎成小条。数着「1、2、3」讲的，一条再短也自成一截。"""
    pieces = []
    for mark in ENGLISH_END.finditer(line, start, end):
        pieces.append((start, mark.end()))
        start = mark.end()
    pieces.append((start, end))
    for edge, held in ((_STRONG, _BRACKETS), (_WEAK, _BRACKETS), (_WEAK, _NAME)):
        names = [name.span() for name in held.finditer(line, start, end)]
        smaller: list[tuple[int, int]] = []
        for a, b in pieces:
            if b - a <= long:
                smaller.append((a, b))
                continue
            for mark in edge.finditer(line, a, b):
                if any(left < mark.start() < right for left, right in names):
                    continue
                roomy = mark.end() - a >= long // 2 and b - mark.end() >= long // 4
                if roomy or edge is _STRONG and _COUNTED.match(line, mark.end(), b):
                    smaller.append((a, mark.end()))
                    a = mark.end()
            smaller.append((a, b))
        pieces = smaller
    return pieces


def _hits(text: str, groups: Groups) -> frozenset[int]:
    folded = text.casefold()
    return frozenset(
        number
        for number, (_weight, forms) in enumerate(groups)
        if any(form and form.casefold() in folded for form in forms)
    )


def _reasons(text: str, groups: Groups) -> set[str]:
    """写到的讲道理的词。搜的词自己带着的不算：搜「怎么赚钱」，「很多人问它怎么赚钱」并没有讲为什么。
    报数字的小句（_REPORTED）也不算。"""
    own = [form.casefold() for _weight, forms in groups for form in forms]
    said = {
        word.casefold() for clause in _CLAUSE.findall(text) if not _REPORTED.search(clause)
        for word in _REASONS.findall(clause)
    }
    return {word for word in said if not any(word in form for form in own)}


def told_in(lines: Sequence[str], said: str, groups: Groups = ()) -> Groups:
    """靠一句短句找来的一段（statements），挑哪几句看两样：问的词，和短句说的那件事。两样各占一半。

    短句是模型用自己的话写的，按挨着的两个字对，不按词：「换机留存率高」对得上「换了手机还留下来」里的一半。
    每句都有的两个字不管用，越少见的越重。
    """
    texts = [unit.of(lines).casefold() for unit in units(lines)]
    pairs = dict.fromkeys(_pairs(said))
    often = {pair: sum(pair in text for text in texts) for pair in pairs}
    told = [(1 / count, [pair]) for pair, count in often.items() if count]
    if not told:
        return groups
    mine, its = sum(weight for weight, _forms in groups) or 1.0, sum(weight for weight, _forms in told)
    return [*((weight / mine, forms) for weight, forms in groups), *((weight / its, forms) for weight, forms in told)]


def _pairs(text: str) -> Iterator[str]:
    for run in re.findall(r"[\u3400-\u9fff]+|[a-z][a-z\d.]*|\d[\d,.]*\d", text.casefold()):
        if _CJK.match(run):
            yield from (run[at : at + 2] for at in range(len(run) - 1))
        elif len(run) > 1:
            yield run


def _asked(text: str) -> bool:
    return text.rstrip(_CLOSERS)[-1:] in ("？", "?")


def _asking(text: str) -> bool:
    """短短一句问话：「大包装？高周转？收会员费？」是在问，没有讲。长的问句里常常已经把道理说了，照算。"""
    return len(text) <= ASKING and _asked(text)


def asks(question: str, groups: Groups) -> frozenset[int]:
    """哪几组词问的是怎么赚钱（_ASKS）。整句话只有这样的词（「商业模式」），要找的就是写着它的，一组都不算。"""
    named = " ".join(match[0] for match in _ASKS.finditer(question)).casefold()
    found = frozenset(
        number for number, (_weight, forms) in enumerate(groups)
        if any(form and form.casefold() in named for form in forms)
    )
    return found if len(found) < len(groups) else frozenset()


def _weigh(found: Iterable[int], groups: Groups, asked: Collection[int] = (), reasons: Iterable[str] = ()) -> float:
    """写到的几组词一共多重。asked 是 asks 认出来的几组，reasons 是写到的讲道理的词。"""
    told = min(sum(_DEALS.fullmatch(word) is not None for word in reasons), _TOLD) / _TOLD if asked else 0.0
    weights = [max(weight, 0.01) for weight, _forms in groups]
    return sum(weights[number] * (_NAMED if number in asked else 1) for number in found) + sum(
        weights[number] * (1 - _NAMED) * told for number in asked
    )


def excerpt(
    lines: Sequence[str], groups: Groups = (), *, near: str = "", size: int = SHOWN, told: str = "",
    asked: Collection[int] = (), skip: Callable[[str], bool] | None = None,
) -> Shown:
    """按搜的词挑先看的几句：写到的词最多、最少见的那几句，凑满 size 个字左右。

    groups 是检索的词组和权重（retrieval.Query.snippet_groups），asked 是其中问哪一类道理的几组（asks）。
    near 是分最高的那一块原文：词先在它里面找，
    一个词都没写到（按意思找来的）就从它开头摆起。told 是前面一条已经摆出来的话：它说过的几句不挑，挑别的几句；
    没有别的写到搜的词，answers 是 0。skip 认出来的行（财报页脚的注）不挑，也不带。
    """
    every = units(lines)
    every = [unit for unit in every if not _NOISE.fullmatch(lines[unit.line])] or every
    if not every:
        return Shown((), 0, 0)
    if _latin("".join(lines)):
        size = int(size * LATIN)
    inside = _inside(lines, every, near)
    worth = min((weight for weight, _forms in groups), default=0)
    before = told.split("\n")

    def old(unit: Unit) -> bool:
        """前面一条说过的：整句是同一句，或者它要紧的那半句前面有了。"""
        if any(alike(unit.of(lines), one.of(before)) for one in units(before)):
            return True
        key = _key(lines, [unit], groups, worth, asked)
        main = lines[key[0]][key[1] : key[2]] if key else ""
        return repeats(unit.of(lines), told, groups) or repeats(main, told, groups)

    parts = _parts(lines, every, lambda unit: bool(told and old(unit) or skip and skip(lines[unit.line])))
    said = parts.said
    found = [_hits(text, groups) for text in said]
    for index in parts.signed:  # 署名写到的，算在那句话头上
        found[index - 1] |= found[index]
        found[index] = frozenset()
    # 只指着上文的句子不照它挑；别处一个词都没写到，才从它摆起，算没答上。
    back = {index for index, text in enumerate(said) if _POINTS_BACK.match(text)}
    empty = not any(hits for index, hits in enumerate(found) if index not in back)
    if not empty:
        found = [frozenset() if index in back else hits for index, hits in enumerate(found)]
    # 截断的标题，别处有说全了的一句就不照它挑，哪怕那一句少写到一个最常见的词。
    weighed = [_weigh(hits, groups, asked) for hits in found]
    cut = {index for index, text in enumerate(said) if _CUT_OFF.search(text)}
    whole = [weight for index, weight in enumerate(weighed) if index not in cut and found[index]]
    cut = {index for index in cut if whole and weighed[index] <= max(whole) + worth}
    found = [frozenset() if index in cut else hits for index, hits in enumerate(found)]
    parts = replace(parts, asides=parts.asides | cut)
    why = [
        set() if index in back or _asking(text) else _reasons(text, groups) for index, text in enumerate(said)
    ]
    # 讲道理的词写够了，顶得上少写到一个最常见的搜索词：「两家的赚钱方式完全不一样」把两个词都写到了，
    # 却没有下一段「不靠商品差价，靠会员费」值得先看。
    best: tuple[float, int, int, int] | None = None
    core = (inside[0], inside[0])
    for first in inside if any(found[index] for index in inside) else range(len(every)):
        if not found[first] or first in parts.again or first in parts.asides:
            continue
        covered: set[int] = set()
        reasons: set[str] = set()
        used = 0
        for last in range(first, len(every)):
            used += len(said[last])
            room = size * 1.5 if last - 1 in parts.colons else size
            if last > first and (used > room or last in parts.again or last in parts.opens and not parts.follows(last)):
                break
            covered |= found[last]
            reasons |= why[last]
            # 光有小标题，下面的话还没带上。
            if last in parts.opens or last in parts.colons or last in parts.asides:
                continue
            score = _weigh(covered, groups, asked, reasons) + worth * min(len(reasons), _ENOUGH) / _ENOUGH
            score -= worth if used > size else 0
            score -= worth / 2 if parts.asking.issuperset(range(first, last + 1)) else 0
            # 一样多的取讲道理多的，再取写得最集中的：几个词落在同一句里，比散在三句里的更像在回答问题。
            rank = (round(score, 3), min(len(reasons), _ENOUGH), first - last, -first)
            if best is None or rank > best:
                best, core = rank, (first, last)
    if best is None:
        core = _start(parts, inside, found, size)
    first, last = _grow(parts, core, size)
    first = _from_its_row(lines, parts, groups, core, first, last, size)
    told_here = [every[at] for at in range(core[0], core[1] + 1) if at not in parts.opens | back]
    key = _key(lines, told_here, groups, worth, asked)
    most = _weigh(range(len(groups)), groups) + worth
    answers = min(best[0] / most, 1.0) if best and most and not empty else 0.0
    return replace(show(lines, every[first], every[last], key), answers=answers)


class Places:
    """一段原文里先摆哪几句都行的各处，交给小模型挑最答得上的（web.search_pages._better_told）。

    从每一句起各凑一处（_grow），一样的只留一处。长的一段有二三十处，全读一遍太慢，likely 先猜哪几处像是答上了：只数字，
    猜得不准，拿来排谁先读（hopes）够用。
    """

    def __init__(
        self, lines: Sequence[str], groups: Groups = (), *, question: str = "", size: int = SHOWN,
        asked: Collection[int] = (),
    ):
        every = units(lines)
        every = [unit for unit in every if not _NOISE.fullmatch(lines[unit.line])] or every
        latin = _latin("".join(lines))
        size = int(size * LATIN) if latin else size
        parts = _parts(lines, every, lambda _unit: False)
        self._lines, self._parts, self._groups, self._asked = lines, parts, groups, asked
        never = parts.asides | parts.again | parts.heads
        self.texts = {
            (first, last): show(lines, parts.units[first], parts.units[last]).text
            for first, last in sorted({_grow(parts, (at, at), size) for at in range(len(every)) if at not in never})
        }
        written = {
            place: _weigh(_hits(text, groups), groups, asked, _reasons(text, groups))
            for place, text in self.texts.items()
        }
        most, pairs = max(written.values(), default=0.0), set(_pairs(question))
        words, wording, length = LIKELY
        self.likely = {
            place: words * (written[place] / most if most else 1.0)
            + wording * sum(pair in text.casefold() for pair in pairs) / max(len(pairs), 1)
            + length * math.log(max(len(text), 1) / (LATIN if latin else 1))
            for place, text in self.texts.items()
        }

    def hopes(self, seen: str, most: int) -> Iterator[tuple[float, tuple[int, int]]]:
        """先读哪几处，至多 most 处，带着猜的分。和读过的（seen 是已经摆着的那几句，也算）重着的往后让：挨着的两处说的
        差不多，读了一处，另一处也就知道了八九分，不如去读隔开的。"""
        left = dict(self.likely)
        read = next((place for place, text in self.texts.items() if text == seen), None)
        if read:
            del left[read]
        for _turn in range(min(most, len(left))):
            if read:
                for place in left:
                    shared = min(place[1], read[1]) - max(place[0], read[0]) + 1
                    if shared > 0:
                        left[place] -= LAPPED * shared / (min(place[1] - place[0], read[1] - read[0]) + 1)
            read = max(left, key=left.get)
            yield left.pop(read), read

    def shown(self, place: tuple[int, int]) -> Shown:
        """摆出来，带画线的半句。"""
        every, opens = self._parts.units, self._parts.opens
        worth = min((weight for weight, _forms in self._groups), default=0)
        inside = [every[at] for at in range(place[0], place[1] + 1) if at not in opens]
        key = _key(self._lines, inside, self._groups, worth, self._asked)
        return show(self._lines, every[place[0]], every[place[1]], key)


@dataclass(frozen=True)
class _Parts:
    """一段原文断成的句子，各是什么。几个集合装的都是第几句。"""

    units: list[Unit]
    said: list[str]
    heads: set[int]  # 小标题
    signed: set[int]  # 「——段永平」
    replies: set[int]  # 评论上面写着谁、什么时候的那一行
    opens: set[int]  # 上面这些：往前最多带到它，往后碰到它就停
    asides: set[int]  # 「（参考：……）」、署名、谁什么时候发的：不挑，两头都不停在它上面
    again: set[int]  # 前面摆过的、目录里的：不挑，也不带
    colons: set[int]  # 停在冒号上，要说的在后面：和后面一句合起来才算一段话
    spoken: set[int]  # 写着谁说的那一行里的：「王小明：……」
    asking: set[int]  # 光是在问的：短短一句问话，对话里别人提的问题。答的话在后面

    def chars(self, first: int, last: int) -> int:
        return sum(map(len, self.said[first : last + 1]))

    def follows(self, index: int) -> bool:
        """标题下面紧跟着又一行标题，或者两三行话没打标点：接着往下找正文。再多的是书的封面、图上的标签，
        数着「1、2、3」的多半是目录，「TSLA | 110.45」是表格。"""
        run = {index - 1, index} <= self.heads and not {index - 3, index - 2} <= self.heads
        return run and not counted(self.said[index]) and "|" not in self.said[index]


def _parts(lines: Sequence[str], every: list[Unit], old: Callable[[Unit], bool]) -> _Parts:
    said = [unit.of(lines) for unit in every]
    # 一篇讲几件事的，开头先把标题列一遍：目录里那一行不挑，后面再出现的那一次才是小标题，底下带着正文。
    listed, titled = _contents(lines)
    again = {index for index, unit in enumerate(every) if unit.line in listed or old(unit)}
    replies = {index for index, unit in enumerate(every) if _STAMP.fullmatch(lines[unit.line].strip())}
    stamps = replies | {index for index, unit in enumerate(every) if _POSTED.fullmatch(lines[unit.line].strip())}
    signed = {index for index, text in enumerate(said) if index and _SIGNED.fullmatch(text)}
    # 「没呢」「纯讲品牌的书没什么印象」：名字下面短短一句是回复，不是小标题。
    heads = {index for index in _headings(lines, every) if index - 1 not in stamps} - signed
    opens = heads | {index for index, unit in enumerate(every) if unit.line in titled} | stamps | signed
    asides = _asides(said) | stamps | signed
    return _Parts(
        every, said, heads, signed, replies, opens, asides, again,
        colons={
            index for index, text in enumerate(said[:-1])
            if index + 1 not in opens | again | asides and announces(_SEE.sub("", text))
        },
        spoken={index for index, unit in enumerate(every) if _SPEAKER.match(lines[unit.line])},
        asking={
            index for index, text in enumerate(said) if _asking(text) or _asked(text) and _SPEAKER.match(text)
        },
    )


def _start(parts: _Parts, inside: list[int], found: Sequence[Collection[int]], size: int) -> tuple[int, int]:
    """没有一处写到了词、又带着正文的，从哪一句摆起。写到的只是标题、图表的名字，就是那一行；一个词都没写到的，
    从头找第一处摆得出一段话的；评论一条一条各说各的，摆说得最多的那一条。"""
    able = [index for index in inside if index not in parts.again | parts.asides] or inside
    able = [index for index in able if found[index]] or able
    if parts.replies:
        able.sort(key=lambda index: -len(parts.said[index]))
    most, core = 0, (able[0], able[0])
    for at in able:
        body = next((index for index in range(at, len(parts.said)) if index not in parts.heads), at)
        to = body if all(map(parts.follows, range(at + 1, body))) else at
        long = parts.chars(*_grow(parts, (at, to), size))
        if long > most:
            most, core = long, (at, to)
        if long >= size * PLENTY or parts.replies:
            break
    return core


def _inside(lines: Sequence[str], every: list[Unit], near: str) -> list[int]:
    """near 那一块落在哪几截上。对不上就是全部。"""
    whole = list(range(len(every)))
    target = squash("".join(line for line in tidy(near) if not _NOISE.fullmatch(line))) if near else ""
    if not target:
        return whole
    joined = ""
    starts: list[int] = []
    for unit in every:
        starts.append(len(joined))
        joined += squash(unit.of(lines))
    # 两句开头一样的（谷歌派优先股、普通股的股息各写一句，前五十个字母都一样）先认整句；清洗过、对不上整句的认开头。
    at = joined.find(target)
    if at < 0:
        at = joined.find(target[:40])
    if at < 0:
        return whole
    end = at + len(target)
    kept = [index for index in whole if at <= starts[index] < end]
    return kept or whole


def _grow(parts: _Parts, core: tuple[int, int], size: int) -> tuple[int, int]:
    """往两头带，凑满 size 个字，两头都尽量是整句。"""
    first, last = core
    every, said, opens, asides = parts.units, parts.said, parts.opens, parts.asides
    ends = [0, *accumulate(map(len, said))]

    def long(a: int, b: int) -> int:
        return ends[b + 1] - ends[a]

    def fits(a: int, b: int, room: float) -> bool:
        return parts.again.isdisjoint(range(a, b + 1)) and long(a, b) <= room

    def half(index: int) -> bool:
        """这一截和下一截是一句话：太长，在逗号处分开的，或者原文在逗号后面换了行。数着「1、2、3」讲的，每条算说完了。"""
        if not 0 <= index < len(every) - 1 or finished(said[index]) or counted(said[index + 1]):
            return False
        return every[index].line == every[index + 1].line or _DANGLING.search(said[index]) is not None

    def opening(index: int) -> int:
        while half(index - 1):
            index -= 1
        return index

    def closing(index: int) -> int:
        while half(index):
            index += 1
        return index

    def questioned(index: int) -> bool:
        """这一句答的是上一句。对话里问的那一句，常常自己占一行。"""
        same = every[index - 1].line == every[index].line
        return _asked(said[index - 1]) and (same or index - 1 in parts.spoken)

    # 一段话从头开始最好读；接着上一句说的、答上一句问的、从半句上起的，多超一点也把前面的带上：
    # 「涨了 25%」前面是「你知道美国的物价五年涨了多少吗？」。前一句停在冒号上的（「他在电话会上说：」）也带，不然不知道
    # 是谁说的。「3、……」就是开头，前面是另一条。
    while first and first not in opens and not counted(said[first]):
        needs = half(first - 1) or leans(said[first]) or questioned(first) or first - 1 in parts.colons
        start = opening(first - 1)
        if not (needs or every[first].line == every[first - 1].line) or start in asides or not fits(
            start, last, size * (1.3 if needs else 1)
        ):
            break
        first = start
    while last + 1 < len(every) and last + 1 not in opens:
        short = long(first, last) < size * 0.6
        if not half(last) and (
            not short and every[last + 1].line != every[last].line or last + 1 in asides
        ):
            break  # 这一段说完了，也够读了：下一段多半换了话头（「再来看……，看下图」）
        stop = closing(last + 1)
        if not fits(first, stop, size * (1.5 if short or half(last) else 1)):
            # 整句带不下。字还太少的，先摆这句的前半截。
            if not short or not fits(first, last + 1, size):
                break
            stop = last + 1
        last = stop
    # 这一段剩下不多的，读完它：前几句说今天金价多少钱一克，最后一句才说往后还涨不涨。
    end = last
    while end + 1 < len(every) and every[end + 1].line == every[last].line:
        end += 1
    while end in asides:
        end -= 1
    if last < end and fits(first, end, size * 1.5):
        last = end
    while first and first not in opens and not counted(said[first]) and long(first, last) < size * 0.6:
        start = opening(first - 1)
        while start and start in asides and _CUT_OFF.search(said[start]):  # 「大概率会掉队...」只是停一停
            start = opening(start - 1)
        if start in asides or not fits(start, last, size) or _another_group(
                row(said[start]), map(row, said[first : last + 1])):
            break
        first = start
    # 停在问句上，答的话在后面：带得下就带上；带不下，又不是挑中的那几句，就连它一起收着。
    while _asked(said[last]) and last + 1 < len(every) and last + 1 not in opens:
        stop = closing(last + 1)
        if fits(first, stop, size * 1.5) and last + 1 not in asides:
            last = stop
            # 接着又是问句（「……呢？你要问……？」），答的那句也带得下才再带。
            while _asked(said[stop]) and stop + 1 < len(every) and stop + 1 not in opens | asides:
                stop = closing(stop + 1)
            if not _asked(said[stop]) and fits(first, stop, size * 1.5):
                last = stop
            break
        stop = opening(last) - 1
        if stop < max(first, core[1]):
            break
        last = stop
    # 停在「摘自《某文》：」上，等于话没说完：再带一句，太长带不下就连它一起收着。
    if announces(said[last]):
        if last + 1 < len(every) and last + 1 not in opens and fits(first, last + 1, size * 1.5):
            last += 1
        elif last > max(first, core[1]):
            last -= 1
    # 引的是别人的话，带到下面的署名。
    by = signature(said, last)
    return first, by if by and long(first, by) <= size * 1.5 else last


def _key(
    lines: Sequence[str], core: Sequence[Unit], groups: Groups, worth: float, asked: Collection[int] = (),
) -> tuple[int, int, int] | None:
    """画线的半句：同一句里挨着的几小句，写到的词和道理最多，又最短。只碰到一个词、又没讲道理的不画，那不叫关键。"""
    best: tuple[float, int, int] | None = None
    chosen = None
    for unit in core:
        line = lines[unit.line]
        asking = _asking(unit.of(lines))
        longest = int(KEY * LATIN) if _latin(line) else KEY
        clauses = [(m.start(), m.end()) for m in _CLAUSE.finditer(line, unit.start, unit.end)]
        _start, end = _trim(line, unit.start, unit.end)
        for i in range(len(clauses)):
            for j in range(i, len(clauses)):
                a, b = _trim(line, clauses[i][0], clauses[j][1])
                if b - a > longest and j > i:
                    break
                # 后面紧跟着文章标题（「如文章《…》」），或者标题后面紧跟着字（「《…》所说」），话没说完，不停在这里。
                # 括号可以停在它前面，不从它、也不从它后面起：「一年多赚两成（只算这几条街，别处还要多）的那几家」。
                if b - a < KEY_LEAST or i and line[clauses[i][0] - 1] not in f"{_STOPS}》":
                    continue
                if j + 1 < len(clauses) and line[clauses[j][1] - 1] not in _STOPS and line[clauses[j][1]] not in "（(":
                    continue
                text = _TITLE.sub("《》", line[a:b])
                covered, why = _hits(text, groups), set() if asking else _reasons(text, groups)
                reasons = min(len(why), _ENOUGH)
                if _apart(text, covered, groups) + reasons / 2 < 2:
                    continue
                score = _weigh(covered, groups, asked, why) + worth * reasons / _ENOUGH
                rank = (round(score, 3), reasons, a - b)
                if best is None or rank > best:
                    if j + 1 < len(clauses) and (
                        _HALF.search(text) or _CAUSE.fullmatch(text) or _TURNS.match(line, clauses[j + 1][0])
                    ):
                        b = _trim(line, *clauses[j + 1])[1]
                    # 后面只剩几个字就到句号的，画到底：「毛利率从很差，变得更差」断在逗号上就读不通。
                    best = rank
                    chosen = (unit.line, *_whole(line, a, end if end - b <= KEY_LEAST * 2 else b))
    return chosen


def _whole(line: str, a: int, b: int) -> tuple[int, int]:
    """引号、括号配成对：掐标点时掐掉的那一个补回来，停在还没关上的括号里的退到括号前面。"""
    for left, right in _PAIRS:
        lacking = line.count(right, a, b) - line.count(left, a, b)
        if lacking > 0 and line[a - 1 : a] == left:
            a -= 1
        elif lacking < 0 and line[b : b + 1] == right:
            b += 1
    opened = max(line.rfind(mark, a, b) for mark in "（(")
    if opened - a < KEY_LEAST or any(mark in line[opened:b] for mark in "）)"):
        return a, b
    return a, _trim(line, a, opened)[1]


def _is_heading(line: str) -> bool:
    """「拼多多的竞争优势/护城河」这样单独一行、没有标点的短句是小标题，不画线。「It was amazing.」是一句话。"""
    return len(line) <= 30 and not re.search(r"[，,。；;：:！？!?]|(?<=[a-z])\.\s*$", line)


def _headings(lines: Sequence[str], every: Sequence[Unit]) -> set[int]:
    """哪几截是小标题：上面那段话说完了，它才是下一节的开头。聊天截图一条一行、句末都没有标点，
    「这个护城河是通过流量分发来实现的」是接着上一条说的，不是小标题。对话里问完一句，下一行也不会是小标题。"""
    found: set[int] = set()
    for index, unit in enumerate(every):
        if not _is_heading(unit.of(lines)):
            continue
        above = every[index - 1].of(lines) if index else ""
        if not index or index - 1 in found or finished(above) and not (
            _asked(above) and _SPEAKER.match(lines[every[index - 1].line])
        ):
            found.add(index)
    return found


def _contents(lines: Sequence[str]) -> tuple[set[int], set[int]]:
    """同一行标题写了两遍的：(目录里的在第几行, 底下带着正文的在第几行)。"""
    places: dict[str, list[int]] = {}
    for number, line in enumerate(lines):
        if TITLE_LEAST <= len(line) <= TITLE_MOST and line[0] not in "（(" and not finished(line):
            places.setdefault(line, []).append(number)
    twice = [found for found in places.values() if len(found) > 1]
    listed, titled = {at for found in twice for at in found[:-1]}, {found[-1] for found in twice}
    # 目录里排在它们下面、数着数的几行也是目录：那几节的正文太远，不在这一段里。
    for at in sorted(listed):
        while (at := at + 1) < len(lines) and at not in listed | titled and _entry(lines[at]):
            listed.add(at)
    return listed, titled


def _entry(line: str) -> bool:
    """「4.价值传递：深入人心的口号」这样数着数、没有句号的短短一行。"""
    return counted(line) and len(line) <= TITLE_MOST and not finished(line)


def _asides(said: Sequence[str]) -> set[int]:
    """「（参考：某篇的标题）」是哪几截，到右括号为止。"""
    found: set[int] = set()
    left = 0
    for index, text in enumerate(said):
        left = 3 if _ASIDE.match(text) else left
        if left:
            found.add(index)
            left = 0 if "）" in text or ")" in text else left - 1
    return found


def _apart(text: str, covered: Iterable[int], groups: Groups) -> int:
    """写到了几个分开的词。「商业模式」切成「商业」和「模式」两个词，挨在一起的算一个。"""
    folded = text.casefold()
    spans = sorted(
        (at, at + len(form))
        for number in covered
        for form in groups[number][1]
        if form and (at := folded.find(form.casefold())) >= 0
    )
    count, reach = 0, -1
    for start, end in spans:
        if start > reach:
            count += 1
        reach = max(reach, end)
    return count


def _trim(line: str, a: int, b: int) -> tuple[int, int]:
    while a < b and line[a] in _EDGE:
        a += 1
    while b > a and line[b - 1] in _EDGE:
        b -= 1
    return a, b


def show(lines: Sequence[str], first: Unit, last: Unit, key: tuple[int, int, int] | None = None) -> Shown:
    """从 first 到 last 摆出来，别的收着。key 是（第几行，从哪，到哪）。"""
    out = []
    shown = 0
    for number, line in enumerate(lines):
        if not first.line <= number <= last.line or first.line < number < last.line and _NOISE.fullmatch(line):
            out.append(((line, "rest"),))
            continue
        a = first.start if number == first.line else 0
        # 切块切在半句上的，开头常剩一个逗号或后引号，先不摆。
        while number == first.line and a < first.end and line[a] in _LEFTOVER:
            a += 1
        b = last.end if number == last.line else len(line)
        while number == last.line and b > a and line[b - 1] in _OPENERS:  # 切块切在括号前半边上的
            b -= 1
        cuts = [(0, a, "rest"), (a, b, ""), (b, len(line), "rest")]
        if key and key[0] == number and a <= key[1] < key[2] <= b:
            cuts[1:2] = [(a, key[1], ""), (key[1], key[2], "key"), (key[2], b, "")]
        out.append(tuple((line[i:j], look) for i, j, look in cuts if line[i:j].strip()))
        shown += b - a
    chars = sum(len(line) for line in lines)
    return Shown(tuple(out), chars, chars - shown)


# 英文的句号不在这里认：一截里没有两句英文（_split），「the U.S. Government Agreement」那个点后面不是新的一句。
_STOP = re.compile(r"(?:[。；！？][”’」』）)]*+|;(?=\s))\s*+")


def _around(line: str, unit: Unit, first: int, last: int) -> tuple[int, int]:
    """line 从 first 到 last 是一句原话落在这一截里的那几个字，摆的时候从哪到哪：抄了半句的摆整句，前后别的句子不带上。

    一句话太长的切成几截，引号里的几句也不断开（units）：京东的业绩公告整段引着总裁的话，挑的是中间一句，头尾各多出半句。
    """
    before = [stop.end() for stop in _STOP.finditer(line, unit.start, first)]
    after = _STOP.search(line, last, unit.end)
    return before[-1] if before else unit.start, after.end() if after else unit.end


def quoted(lines: Sequence[str], quotes: Iterable[str]) -> Shown:
    """先摆写着这几句原话的那几句、那几行，别的收着。一句都对不上的，从头摆起。

    一样的一行写了两遍的（格力的「其他业务」，分产品、分地区各写一遍），取上一句后面的那一遍。
    """
    every = units(lines)
    told = [squashed(unit.of(lines)) for unit in every]
    joined, starts = "".join(text for text, _at in told), [0, *accumulate(len(text) for text, _at in told)]
    open_: dict[int, tuple[int, int]] = {}  # 哪一截: 从哪摆到哪
    end = 0
    for quote in quotes:
        target = squash(quote)
        at = joined.find(target, end) if target in joined[end:] else joined.find(target)
        if not target or at < 0:
            continue
        end = at + len(target)
        for index, unit in enumerate(every):
            if starts[index] < end and starts[index + 1] > at:
                places = [unit.start + place for place in told[index][1]] or [unit.start]
                first, last = _around(lines[unit.line], unit, places[max(at - starts[index], 0)],
                                      places[min(end - starts[index], len(places)) - 1] + 1)
                had = open_.get(index, (first, last))
                open_[index] = min(first, had[0]), max(last, had[1])
    if not open_:
        return excerpt(lines)
    out = []
    for number, line in enumerate(lines):
        cuts: list[tuple[str, str]] = []
        end = 0
        for index in sorted(open_):
            if every[index].line == number:
                first, last = open_[index]
                start = end if not line[end:first].strip() else first
                cuts += [(line[end:start], "rest"), (line[start:last], "")]
                end = last
        out.append(tuple((text, look) for text, look in (*cuts, (line[end:], "rest")) if text.strip()))
    chars = sum(len(line) for line in lines)
    return Shown(tuple(out), chars, sum(len(text) for line in out for text, look in line if look == "rest"))


_ADDED = re.compile(r"\btotals?\b", re.I)
_SUMMED = re.compile(rf"{_ADDED.pattern}|合计|总[计额值]|小计", re.I)
_WORDED = re.compile(r"[A-Za-z]{4}")
_STATEMENT = re.compile(r"\b(?:assets|liabilities|equity|deficit|investing|financing|adjustments|data)\b", re.I)
_UNDER = re.compile("，?“([^”]*+)”之下(?=）$)")
# 「经营开支」「Changes in operating assets and liabilities」下面是一项项开支、变动，到了利润、现金净额就列完了。
_ITEMS = re.compile(r"开支|支出|费用|成本|变动|\b(?:expenses?|costs?|changes in)\b", re.I)
_OUTCOME = re.compile(
    r"(?:经营|营业|营运|税前|所得税前|净|年内|期内|本期)(?:利润|溢利|盈利|亏损)|现金[^，；：]{0,8}净额|净现金"
    r"|\bcash (?:generated|provided|used|from|flows? from)\b|\b(?:operating|net) (?:income|loss|profit|earnings)\b"
    r"|\b(?:income|loss|profit|earnings) (?:from operations|before)\b", re.I)
_TEMPLATE = 3
_HEADS = re.compile(
    r"非?流动(?:资产|负债)|所有者权益.*|.*现金流量|[一二三四五六七八九十]、.*|（[一二三四五六七八九十]）按.*|[分按](?!保).*"
    r"|[A-Za-z].*|其中")


def _joined(lines: Iterable[tuple[str, tuple]]) -> tuple[list[tuple[str, tuple]], dict[int, str]]:
    """挨着的两段连起来摆，表格断在这里的，后一段开头的「（接上表：……）」不用再写。中间隔着几段的，是另一张表的，留着。
    还有：没写的那一行说后一段是从哪个小标题下面接着的（「“流动负债”之下」），{后一段的第一行: 小标题}。"""
    out, name, carried = [], "", {}
    for text, line in lines:
        if NAME_ROW.fullmatch(text):
            again = _UNDER.sub("", text)[1:-1].removeprefix("接上表").lstrip("：")
            if out and text.startswith("（接上表") and again == name:
                if under := _UNDER.search(text):
                    carried[len(out)] = under[1].split(" › ")[-1]
                continue
            name = again
        out.append((text, line))
    return out, carried


def filed(shown: Shown, *, rows: int = 0, under: Iterable[str] = (), found: str = "") -> Shown:
    """公司财报的：表格的一行要么整行摆，要么整行收着。只摆出几行的，把上面那行表名也摆出来，
    不知道哪一期、什么单位，「5,907」读不懂。rows 是表格至少摆几行，不够的带上同一张表里挨着的。found 是要的那一行，
    画它，不画别的：问苹果的服务收入，原来画的是合计那一行。under 是它归在哪一行下面（「Operating Income：」），
    也摆出来。"""
    every, carried = _joined([("".join(text for text, _look in line), line) for line in shown.lines])
    lines = [text for text, _line in every]
    cells = [row(line) for line in lines]
    open_ = {at for at, (_text, line) in enumerate(every) if any(look != "rest" for _said, look in line)}
    more = _beside(cells, open_, rows, lambda at: len(lines[at]))
    if any(cells[at] and cells[at].values for at in open_ | more):
        empty = _left_empty(cells)
        open_, more = open_ - empty, more - empty
    laid = [
        tuple((text, "" if look == "rest" else look) for text, look in line)
        if at in more or at in open_ and cells[at] else ((text, "rest"),) if at not in open_ else line
        for at, (text, line) in enumerate(every)
    ]
    asked = [at for at in sorted(open_) if found and found in lines[at] and cells[at] and cells[at].values]
    if asked:
        laid = [tuple((text, "" if look == "key" else look) for text, look in line) for line in laid]
        laid[asked[0]] = ((lines[asked[0]], "key"),)
    names: list[str] = []
    for first in sorted(open_ | more):  # 摘的几行不在一张表里的，各写各的表名：一张「百万元」，一张「千元」
        at = name_above(lines, first)
        if at is None or any(look == "name" for _text, look in laid[at]) or names and names[-1] == lines[at]:
            continue
        laid[at] = ((_UNDER.sub("", lines[at]) if _left(lines[at], cells[at + 1:first + 1]) else lines[at], "name"),)
        names.append(lines[at])
        for number in _headed(cells, at + 1, first):
            laid[number] = ((lines[number], "name"),)
    for name in under:
        if over := [at for at in range(min(open_, default=0)) if lines[at].startswith(name)]:
            laid[over[-1]] = ((lines[over[-1]], "name"),)
    added: dict[int, tuple] = {}
    for first, head in _told_apart(cells, carried, sorted(open_ | more)):
        if isinstance(head, int):
            laid[head] = ((lines[head], "name"),)
        else:
            added[first] = ((f"{head}：", "name"),)
    out = tuple(line for at, one in enumerate(laid) for line in ((added[at], one) if at in added else (one,)))
    hidden = sum(len(text) for line in out for text, look in line if look == "rest")
    return replace(shown, lines=out, hidden=hidden, filing=True)


def _told_apart(
    cells: Sequence[Row | None], carried: Mapping[int, str], shown: Sequence[int],
) -> Iterator[tuple[int, int | str]]:
    """摆出来的几行里有同名的（流动负债、非流动负债里各有一行「借款」），把它们在哪个小标题下面也摆出来。

    (小标题管的头一行, 小标题在第几行；从上一段接过来的，是它的字)。shown 是摆了哪几行，carried 见 _joined。
    """
    empty = _left_empty(cells)

    def head(at: int) -> int | str | None:
        for number in range(at, -1, -1):
            cell = cells[number]
            if cell is None or number < at and cell.values and _SUMMED.search(cell.label):
                return None
            if not cell.values and number not in empty:
                return number
            if number in carried:
                return carried[number]
        return None

    heads = {at: head(at) for at in shown if cells[at] and cells[at].values}
    named: dict[str, set] = {}
    for at, found in heads.items():
        named.setdefault(cells[at].label, set()).add(found)
    if all(len(found) < 2 for found in named.values()):
        return
    before = None
    for at, found in heads.items():
        if found is not None and found != before:
            yield at, found
        before = found


def gridded(shown: Shown) -> Shown:
    """文章里的表格（grids）：一行要么整行摆，要么整行收着。摆了哪一行，表名和列名也摆，不然不知道哪个数是谁的；
    只摆了一两行的带上下面几行，单看一行看不出在比什么。"""
    lines = ["".join(text for text, _look in line) for line in shown.lines]
    laid = list(shown.lines)

    def kept(at: int) -> bool:
        return any(look != "rest" for _text, look in laid[at])

    for grid in grids.grids(lines):
        whole = [at for at in range(grid.first, grid.last + 1) if kept(at)]
        if not whole:
            continue
        room = SHOWN * 1.5 - sum(len(lines[at]) for at in whole)
        if grid.head and grid.first not in whole:
            whole.insert(0, grid.first)
        for at in range(whole[-1] + 1, grid.last + 1):
            room -= len(lines[at])
            if len(whole) >= GRID_ROWS + grid.head or room < 0:
                break
            if any(grids.cells(lines[at])[1:]):  # 图上没写数的几行，摆出来是空格子
                whole.append(at)
        for at in whole:
            key = any(look == "key" for _text, look in laid[at])
            laid[at] = ((lines[at], "key" if key else ""),)
        for at in grids.titles(lines, grid.first):
            if not kept(at):
                laid[at] = ((lines[at], "name"),)
    hidden = sum(len(text) for line in laid for text, look in line if look == "rest")
    return replace(shown, lines=tuple(laid), hidden=hidden)


def pointed(shown: Shown, said: str) -> Shown:
    """摆出来的几行表格里，said 说到的那几行标出来：行名和它有三个字连着一样。说的是「经营利润约一半来自会员费」，
    读者不用自己在七八行里找 11,685 和 5,907。没说到哪一行的、行行都说到的，不标。"""
    def threes(text: str) -> set[str]:
        return {run[at : at + 3] for run in _CJK_RUN.findall(text) for at in range(len(run) - 2)}

    wanted = threes(said)
    cells = [row("".join(text for text, _look in line)) for line in shown.lines]
    seen = [
        at for at, line in enumerate(shown.lines)
        if cells[at] and cells[at].values and any(look != "rest" for _text, look in line)
    ]
    hits = {at for at in seen if threes(cells[at].label) & wanted}
    if not hits or len(hits) == len(seen):
        return shown
    return replace(shown, lines=tuple(
        tuple((text, "key") for text, _look in line) if at in hits else line for at, line in enumerate(shown.lines)
    ))


def _another_group(above: Row | None, shown: Iterable[Row | None]) -> bool:
    """财报表格里往上再带一行，是不是另一组的：摆出来的几行（shown）里已经有这个名字。安踏的毛利、经营溢利下面各列一遍
    「安踏」「FILA」，经营溢利上面那几行是毛利的。"""
    return above is not None and any(one is not None and one.label == above.label for one in shown)


def _beside(cells: Sequence[Row | None], open_: set[int], rows: int, long: Callable[[int], int]) -> set[int]:
    """表格摆出来的不到 rows 行，再摆同一张表里的哪几行：先往下，不够再往上。小标题后面没有数的不带，另一组的也不带。
    long 是一行有多长：往上带的，连它自己超过一屏半就不带了。苹果分地区的利润在表的最后一行，上面四行各写着七个数，读者
    要先看过六百个字。"""
    seen = [at for at in sorted(open_) if cells[at] and cells[at].values]
    more: set[int] = set()
    count = len(seen)
    for at, step in ((seen[-1], 1), (seen[0], -1)) if seen else ():
        passed: list[int] = []
        room = SHOWN * 1.5 - sum(map(long, seen))
        while count < rows and 0 <= (at := at + step) < len(cells) and cells[at]:
            passed.append(at)
            room -= long(at) if step < 0 else 0
            if cells[at].values:
                if room < 0 or cells[at].names != cells[seen[0]].names or step < 0 and _another_group(
                        cells[at], (cells[other] for other in (*seen, *more))):
                    break
                more.update(passed)
                passed = []
                count += 1
    return more


def _left(name: str, passed: Sequence[Row | None]) -> bool:
    """表名写着「（接上表：单位：元，“分产品”之下）」，摆的那一行已经不在「分产品」之下了。passed 是表名下面到它为止的
    几行：里面换了小标题的，或者小标题列的是一项项开支、已经到了利润那一行的。"""
    under = _UNDER.search(name)
    listed = under is not None and _ITEMS.search(under[1]) is not None
    return any(cell and (not cell.values or listed and _OUTCOME.search(cell.label)) for cell in passed)


def _headed(cells: Sequence[Row | None], start: int, first: int) -> list[int]:
    """第 first 行在哪几个小标题下面，从 start 行起找。伯克希尔的资产负债表分成「Insurance and Other」和
    「Railroad, Utilities and Energy」两截，不写出来，450 亿的借款会当成整个公司的。

    小标题挨着写的是一层套一层；换了小标题、到了合计，前面的就不管了。看行名就知道的不摆：配得出中文的
    （「Current liabilities〔流动负债〕」）、报表自己分的几块。中文的表照模板空着好些行，和小标题一个样，也不摆。"""
    group: list[int] = []
    nested = False
    for number in range(start, first):
        cell = cells[number]
        if cell is not None and not cell.values:
            group = [*group, number] if nested else [number]
            nested = True
            continue
        nested = False
        if cell is None or _ADDED.search(cell.label):
            group = []
    top = cells[first]
    if top is not None and (_ADDED.search(top.label) if top.values else not nested):
        return []  # 先摆的是合计，或者从一个新的小标题摆起
    said = {at: cells[at].label for at in group}
    return [
        at for at, label in said.items()
        if _WORDED.search(label) and not _CJK.search(label) and not _STATEMENT.search(label)
    ]


def _left_empty(cells: Sequence[Row | None]) -> set[int]:
    """空着的项目：A 股的报表照模板把「拆出资金」「应收保费」都列上，没有数，写出来和小标题（「流动资产：」）一个样。
    一张表里下面紧跟着又没有数的有三行以上，才是这种表：认得出是小标题、底下有数的留着，别的都是空着的。"""
    empty: set[int] = set()
    for real, run in groupby(range(len(cells)), key=lambda at: cells[at] is not None):
        table = list(run)
        if not real:
            continue
        bare = {at for at in table if not cells[at].values}
        if sum(at == table[-1] or at + 1 in bare for at in bare) >= _TEMPLATE:
            ends = [*(at for at in sorted(bare) if _HEADS.fullmatch(cells[at].label)), table[-1] + 1]
            empty |= bare - {at for at, after in pairwise(ends) if not bare.issuperset(range(at + 1, after))}
    return empty


def leans(text: str) -> bool:
    """开头是「所以」「它」「这」的一句，接着上一句说，单独摆出来看不懂在说谁。"""
    return _LEANS.match(text.lstrip(_EDGE)) is not None


def counted(text: str) -> bool:
    """作者数着「1、2、3」讲，这一截是某一条的开头，前面没看过也读得通。"""
    return _COUNTED.match(text) is not None


def announces(text: str) -> bool:
    """停在冒号上的一句：「他们是这样做的：」，要说的在后面。"""
    return text.rstrip(" \t*_").endswith(("：", ":"))


def _from_its_row(
    lines: Sequence[str], parts: _Parts, groups: Groups, core: tuple[int, int], first: int, last: int, size: int,
) -> int:
    """挑中的是一句话（「The increase in sales and marketing expenses was primarily driven by …」），紧挨着上面的小表里
    写着问的那一样是多少（「Sales and marketing：$837,051」）：从那一行摆起，多超一点也带上。光有原因，不知道说的是
    多少钱。"""
    at = parts.units[core[0]].line
    asked = _hits(" ".join(parts.said[core[0] : core[1] + 1]), groups)
    if row(lines[at]) or not asked:
        return first
    for number in range(at - 1, max(at - 4, -1), -1):
        cells = row(lines[number])
        if cells is None or not cells.values:
            break
        start = next((index for index, unit in enumerate(parts.units) if unit.line == number), first)
        if _hits(cells.label, groups) >= asked and start < first and start not in parts.again:
            return start if parts.chars(start, last) <= size * 1.5 else first
    return first


def measure(text: str) -> int:
    """读起来有多长，按汉字算。英文按字母数，折成中文的长度。"""
    return int(len(text) / LATIN) if _latin(text) else len(text)


def signature(said: Sequence[str], index: int) -> int | None:
    """第 index 句在一段引文里、引文下面署着名（「——段永平」）的，署名是第几句。后面另起了一段引文的不算。"""
    for at in range(index, len(said) - 1):
        if at > index and said[at].lstrip()[:1] in _QUOTE_OPENS:
            return None
        if _SIGNED.fullmatch(said[at + 1]):
            return at + 1
        if said[at].rstrip()[-1:] in _QUOTE_CLOSES:
            return None
    return None


def finished(text: str) -> bool:
    """这几句是在整句处收的尾。不是的（太长的一句在逗号处分开的），页面上后面补省略号。"""
    kept = text.rstrip()
    return kept[-1:] in _ENDS or kept.rstrip("\"'").endswith(".")
