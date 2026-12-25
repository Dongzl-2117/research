"""问的是一个人自己买了、卖了、拿着什么：「方伟最近买了什么」「段永平的持仓」「方伟什么时候买的茅台」。

照「买了」去找，写到最多的是买东西：「方伟最近买了什么」头一条是他买正骨水，「段永平最近买了什么」头一条是他买可乐。
说自己买卖股票，原文里多半写「我加仓了」「放个位数仓位」「Sell Put 接货」，很少写「买了」。这里认两样：问的是不是这件事
（asked），和一段话里他自己说买卖的是哪一句（Trades.told）。作者写自己用「我」，写别人用名字（「阿段 150 建仓」）；带着
名字的发言（「段永平：我买了……」）里，「我」是说话的那个人。
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime

from researchlib import people

# 问题里的人名、公司名先换成这两个记号再认。
WHO, THING = "\ue000", "\ue001"

_WHEN = (
    r"最近|近来|近期|近两年|这[几两]年|现在|目前|如今|今年|去年|前年|以前|过去|当时|当年|当初|后来|上个?月|这个?月|上周|这周|昨天|今天")
# 问为什么、怎么买的，要的是道理，照常去找。
_ASKING = r"有没有|是不是|是否|会不会|什么时候|何时|哪年|哪天|多少钱|几块钱|在?什么价[位格]?"
_LEAD = (
    rf"{WHO}(?:自己|本人)?(?:{_WHEN}|{_ASKING}|到底|究竟|一直|曾经?|已经|真的|手[里上]|还|都|也|又|再|在|是|有|会|想|的|\s)*+")
# 每一类：平常也说买东西的，一看就是在说股票的。
_VERBS = {
    "buy": (
        r"买(?!卖|房|车|单|家|书|菜|东西)|入手|投(?!资者|机|票|诉|入|放|稿|靠|降|行)资?",
        r"加仓|建仓|增持|补仓|抄底|接货"),
    "sell": (r"卖(?!点|场|家|货|力|得|不)", r"减仓|清仓|减持|抛售|抛掉"),
    "hold": (r"持有|拿着", r"重仓|满仓|持股"),
}
_PRICE = r"多少钱|几块钱|什么价[位格]?|的?价[位格]|的?成本价?"
_DONE = r"(?:了|过|着|的|是|进|入|掉|出|光|到|回)*+"
_WHAT = (
    r"(?:什么|啥|哪些|哪几[家只个]|哪[家只个]|谁|多少)"
    r"(?:公司|企业|股票|标的|票|股|资产|基金|港股|美股|中概股?|A股)?")
_THINGS = rf"{THING}(?:的?(?:股票|正股|股|期权))?(?:[和跟与、\s]*{THING})*"
_END = rf"(?:{_PRICE}|是|了|吗|呢|啊|吧|没有?|过|多少|几成|\s|[？?。！!])*+$"
_WANTS = {
    kind: re.compile(
        rf"{_LEAD}(?:(?:{loose}|{plain}){_DONE}(?:{_WHAT}|(?:多少|几[手股])?{_THINGS})"
        rf"|{_THINGS}\s*(?:{_ASKING})?(?:{loose}|{plain})(?:了|过|的)|(?:{plain})(?:了|过))\s*{_END}"
        rf"|{WHO}\s*(?:{_WHEN})?(?:{plain})$")
    for kind, (loose, plain) in _VERBS.items()
}
_HOLDINGS = re.compile(
    rf"{_LEAD}(?:(?:{_THINGS}\s*的?\s*)?(?:持仓|仓位|重仓股|投资组合|组合|持股|(?:持有|买入|持仓)?成本价?)"
    rf"(?:是|有|在|占|情况|分布|结构|构成|明细|变化|比例|配置|{_WHAT}|几成|多高|多大|怎么样|如何)*+"
    rf"|(?<=有)(?:{_WHAT}(?<=股票|标的)|(?<=手[里上]有|[里上]还有){_THINGS})){_END}")

# 原文里说买卖的几种说法：前一种一看就是在说股票，后一种平常也说买东西，还要看买的是不是一家公司。
_SAID = {
    "buy": (
        r"加仓|建仓|补仓|抄底|接(?:了|到)?货|增持|[Ss]ell\s?[Pp]ut|卖\s?[Pp]ut",
        r"买入|买进|买回|买[了过到的]|投了|投过|入手"),
    "sell": (r"减仓|清仓|减持|抛售|抛掉|卖飞", r"卖出|卖掉|卖光|卖[了过]"),
    "hold": (r"持仓|仓位|重仓|满仓|底仓|锁仓|持股", r"持有|拿着"),
}
# 问买了什么的，先列买的，再列他说拿着什么、放了几成仓位的；问拿着什么的反过来。
_LOOKS = {"buy": ("buy", "hold"), "sell": ("sell",), "hold": ("hold", "buy")}
# 拿哪几个词去索引里找。
_WORDS = {
    "buy": [
        "加仓", "建仓", "补仓", "抄底", "接货", "增持", "Sell Put", "买入", "买进", "买回", "买了", "买过", "买到",
        "投了", "入手"],
    "sell": ["减仓", "清仓", "减持", "抛售", "抛掉", "卖飞", "卖出", "卖掉", "卖光", "卖了", "卖过"],
    "hold": ["持仓", "仓位", "重仓", "满仓", "底仓", "锁仓", "持股", "持有"],
}
WORDS = {kind: [word for one in looks for word in _WORDS[one]] for kind, looks in _LOOKS.items()}
# 「我」和这件事隔着多远还算他自己的：「我从去年 115 首次建仓拼多多」。
_FAR, _NEAR = 30, 16
_SELF = r"(?<![自你他她它让给跟和对问劝找像比诉听叫教帮请])我(?!们|国|司|家|军|方)"
_NAMES = people.either({name for names in people.CALLED for name in names} | set(people.KNOWN))
# 中间换了别人做主语：「我看芒格买的」「我记得他建仓的时候」。「巴菲特跟阿段都减持了」里，两个人都是。
_OTHERS = re.compile(
    rf"[他她它你您谁某]|别人|大家|人家|朋友|同事|网友|群友|机构|基金|投资者|消费者|散户|同学|有人|的人|市场|团队|见过|认识|CEO|老板"
    rf"|{_NAMES}")
_TOGETHER = re.compile(rf"^\s?[和跟与、]\s?(?:{_NAMES})")
# 没做的、假设的不算：「如果我买了」「不是一家我想持有 10 年的公司」「我一直很想买入」「跌到 600 以下我还是会加仓」
# 「我说的是买入」「我不喜欢的原因是上不了仓位」。
_SUPPOSED = re.compile(
    r"假设|假如|如果|要是|若[有是]|倘若|万一|哪怕|除非|比如|说的是|原因|不是[^，。]{0,12}$|[不没][会想敢能]?[上再去]?$|没有$"
    r"|(?:(?<!机)会|想|想要|愿意|乐于|应该)[^，。]{0,3}$|(?:选择|认为|希望)[^，。]{0,12}$")
_CANNOT = re.compile(r"不[了起上下]")
_SENTENCE = re.compile(r"[^。！？!?\n；;]+[。！？!?；;]*[”』」]?")
# 一个分句到这里完了；接着往下列的（「95 加仓了拼多多，128 加仓了美团」）不算完。
_STOP = re.compile(r"[，,](?!\s?(?:\d|以及|还有|和|及))")
# 买的是这家公司，不是它的东西：「买了小米的音箱」「买苹果手机」不算。
_ENDS = re.compile(
    r"$|[\s，。、；：！？,.!?;)）(（/]|[和跟与或时后前是在就也都还又了我不没已现从当涨跌]|以[后前来]|的?(?:正?股|仓|时候|期权|[Pp]ut)")
_BETWEEN = re.compile(
    r"(?:了|过|的|入|进|回|到|一些|一点|一手|几手|不少|很多|点|些|[\d.,]+\s?(?:%|股|手|万|亿|块|元)?|\s)*+")
# 说的是一贯怎么做，没说买了哪家：「我的习惯是每跌 10% 就再加仓一次」。
_ALWAYS = re.compile(r"习惯|原则|原句|策略|方法|看法|风格|那些|一般|通常|普遍|擅长|往往|每次|选择投资|一家公司")
# 写了什么价：「115 首次建仓」「69 买了」「6 块多买的」。后面跟着这些字的不是价。
_PRICED = re.compile(
    r"(?<![\d.])\d+(?:\.\d+)?\s?[多几]?\s?(?:块|元|美元|美金|港币|港元)"
    r"|(?<![\d.])\d{2,}(?:\.\d+)?(?!\s?(?:[\d.]|年|月|日|号|%|股|手|倍|个|家|万|亿|天|岁|[A-Za-z]))")
_SECURITY = re.compile(r"正股|股票|股价|市盈率|(?<![A-Za-z])PE|[Pp]ut|期权|年化|仓|成本")

# 那一句没写是哪家公司，往前看这么多字。
AROUND = 80

Spans = Callable[[str], Sequence[tuple[int, int, int]]]


def asked(question: str) -> str:
    """问的是 WHO 买了（buy）、卖了（sell）、拿着（hold）什么；不是在问这个的是空的。"""
    kind = next((kind for kind, wants in _WANTS.items() if wants.search(question)), "")
    return kind or ("hold" if _HOLDINGS.search(question) else "")


def priced(question: str) -> bool:
    """问的是什么价买的、成本多少。"""
    return bool(re.search(_PRICE, question))


@dataclass(frozen=True)
class Trades:
    """在一段话里找他自己说买卖的那一句。

    spans 认公司名；names 是他的几种叫法，空的是来源作者自己；companies 是问题里点了的公司；priced 是在问什么价。
    """

    kind: str
    spans: Spans
    names: tuple[str, ...] = ()
    companies: frozenset[int] = frozenset()
    priced: bool = False

    def told(self, text: str, title: str = "") -> tuple[bool, str]:
        """这段话里他自己说买卖的那一句，和它是不是正面答了：做的就是问的那件事，也写了是哪家公司。没有的是空的。

        那一句没写是哪家公司的，看前面和标题说的是哪家，不算正面答的；问买了什么、只说拿着什么的也不算。问什么价的，买的、
        拿着的都行，要写着价。
        """
        parts = [(_without_others(text), _SELF, True)]
        if self.names:
            parts = [(text, people.either(self.names), False), (_speech(self.names, text), _SELF, False)]
        second = ""
        for kind in _LOOKS[self.kind]:
            for part, subject, outside in parts:
                for found in _SENTENCE.finditer(part):
                    one = found[0]
                    hits = [at for said in re.finditer(subject, one)
                            if (at := self._his(kind, part, found, said, outside)) is not None]
                    if any(self._meant(one, at) for at in hits):
                        if _PRICED.search(one) if self.priced else kind == self.kind:
                            return True, one.strip()
                        second = second or one.strip()
                    elif hits and not second and (named := self._before(part, found, title)) and (
                            not self.companies or named & self.companies):
                        second = one.strip()
        return False, second

    def _meant(self, one: str, at: int) -> bool:
        """第 at 个字上说的买卖，是一家公司；问题里点了哪家的，就是那家。

        「你别揶揄我腾讯跌了多少，我拼多多持有成本已经 90 多了」说的是拼多多：同一个分句里写着的算，接着往下列的
        （「95 加仓了拼多多，128 加仓了美团」）也算；都没写的，算前面离得最近的那家。
        """
        spans = self.spans(one)
        if not self.companies:
            return bool(spans)
        first = max(one.rfind(mark, 0, at) for mark in "，,")
        stop = _STOP.search(one, at)
        here = [company for start, _end, company in spans if first < start < (stop.start() if stop else len(one))]
        before = [company for start, _end, company in spans if start < at]
        return not self.companies.isdisjoint(here or before[-1:])

    def _before(self, text: str, found: re.Match, title: str) -> set[int]:
        """这一句没写是哪家的：这一行前面、上一行、标题，哪个先写到就是哪家。"""
        if self._companies(found[0]) or _ALWAYS.search(found[0]):
            return set()
        above, _line, before = text[: found.start()].rstrip("\n").rpartition("\n")
        near = (before, above.rpartition("\n")[2], title)
        return next(filter(None, (self._companies(one[-AROUND:]) for one in near)), set())

    def _companies(self, text: str) -> set[int]:
        return {company for _start, _end, company in self.spans(text)}

    def _his(self, kind: str, text: str, found: re.Match, said: re.Match, outside: bool) -> int | None:
        """said 是「我」或者他的名字：隔着不远就是买卖，中间没有换别人，给出说买卖的是第几个字。

        outside：引号里的「我」是别人。
        """
        one, rest = found[0], found[0][said.end():]
        plain, loose = (re.search(ways, rest[:far]) for ways, far in zip(_SAID[kind], (_FAR, _NEAR), strict=True))
        hit = min(filter(None, (plain, loose)), key=lambda match: match.start(), default=None)
        if hit is None or outside and _quoted(text[: found.start() + said.start()]):
            return None
        gap = _TOGETHER.sub("", rest[: hit.start()])
        if any(wrong.search(gap) for wrong in (_OTHERS, _SUPPOSED, _ALWAYS)) or _quoted(gap) or (
                _SUPPOSED.search(one[: said.start()]) or _CANNOT.match(rest, hit.end())):
            return None
        return said.end() + hit.start() if hit is plain or self._a_company(one, said.end() + hit.end()) else None

    def _a_company(self, one: str, end: int) -> bool:
        """买的是一家公司：后面跟着公司名，或者前面说了是哪家、这一句在说股票。"""
        spans = self.spans(one)
        after = _BETWEEN.match(one, end).end()
        return any(
            _ENDS.match(one, last) and (first == after or last <= end and _ENDS.match(one, after))
            for first, last, _company in spans
        ) or bool(spans) and bool(_SECURITY.search(one))


# 别人开口：「段永平：我买了……」。名字单独占一行的，是把一场谈话整个贴出来。
_LABEL = rf"^(?:{_NAMES})\s?[:：]"
_TALK = re.compile(rf"{_LABEL}[ \t]*$", re.MULTILINE)
_LINE = re.compile(rf"{_LABEL}.*$", re.MULTILINE)


def _without_others(text: str) -> str:
    """来源作者的「我」只在他自己写的几行里找。"""
    return "" if _TALK.search(text) else _LINE.sub("", text)


def _speech(names: Iterable[str], text: str) -> str:
    """带着名字的发言，和他名下的引语：「段永平：我买了……」「阿段说：“我又加了点”」「“……”——段永平」。"""
    his = people.either(names)
    said = re.findall(rf"^(?:{his})\s?[:：](.+)$", text, re.MULTILINE)
    turns = re.findall(
        rf"^(?:{his})\s?[:：][ \t]*\n(.+?)(?=\n[^\n：:，。]{{1,12}}[：:]|\Z)", text, re.MULTILINE | re.DOTALL)
    quoted = re.findall(
        rf"(?:{his})[^。！？\n“”]{{0,12}}(?:说|道|称|表示|答|回复|[:：])[^。！？\n“”]{{0,6}}“([^”]+)”", text)
    return "\n".join((*said, *turns, *quoted, *people.signed(names, text)))


_YEARS = re.compile(r"(?<!\d)((?:19|20)\d\d)(?=\s?年|\s?Q[1-4]|[-/.]\d)")


def when(one: str, published: datetime | None) -> date:
    """这一句说的是什么时候的事：写着哪一年的，早于登出来那年，算那年年底；没写的算登出来那天。"""
    day = published.date() if published else date.min
    years = [int(year) for year in _YEARS.findall(one)]
    return min(day, date(max(years), 12, 31)) if years else day


def _quoted(before: str) -> bool:
    """说到这里，前面有一个引号还没合上：引来的是别人的话。"""
    return before.rfind("“") > before.rfind("”")
