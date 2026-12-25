"""问的是一个人自己买了、卖了、拿着什么：「方伟最近买了什么」「段永平的持仓」「方伟有没有买小米」「方伟为什么不买茅台」。

照「买了」去找，写到最多的是买东西：「方伟最近买了什么」头一条是他买正骨水，「段永平最近买了什么」头一条是他买可乐。
说自己买卖股票，原文里多半写「我加仓了」「放个位数仓位」「Sell Put 接货」，很少写「买了」。这里认两样：问的是不是这件事
（asked），和一段话里他自己说买卖的是哪一句（Trades.told）。作者写自己用「我」，写别人用名字（「阿段 150 建仓」）；带着
名字的发言（「段永平：我买了……」）里，「我」是说话的那个人。问到一家公司的，说没买、不卖的也是答了：「我并不持有小米，他的
商业模式没有好到让我愿意付出这个价格」。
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
# 为什么没有：「方伟为什么不买茅台」「段永平怎么没卖茅台」。要点了公司。
_WHY_NOT = re.compile(
    rf"{WHO}(?:自己|本人)?(?:{_WHEN}|为什么|为啥|为何|怎么|凭什么|到底|一直|都|就|还|也|又|\s)*+"
    r"(?:不|没有?|从来?[不没]|从未)(?:再|去|敢|想|肯|能|会|愿意?|考虑|打算)*+"
    r"(?:(?P<sell>卖(?!点|场)|减仓|清仓|减持|抛)|买|投资?|入手|持有|重仓|加仓|建仓|碰)"
    rf"(?:了|过|入|掉|出|进|下)*+{_THINGS}(?:的?(?:原因|理由|是什么)|呢|啊|吗|\s|[？?。！!])*+$")
_HOLDINGS = re.compile(
    rf"{_LEAD}(?:(?:{_THINGS}\s*的?\s*)?"
    r"(?:持仓|仓位|重仓股|投资组合|组合|持股|(?:持有|买入|持仓)?成本价?)"
    rf"(?:是|有|在|占|情况|分布|结构|构成|明细|变化|比例|配置|{_WHAT}|几成|多高|多大|怎么样|如何)*+"
    rf"|(?<=有)(?:{_WHAT}(?<=股票|标的)|(?<=手[里上]有|[里上]还有){_THINGS})){_END}")

# 原文里说买卖的几种说法：前一种一看就是在说股票，后一种平常也说买东西，还要看买的是不是一家公司。
_SAID = {
    "buy": (
        r"加仓|建仓|补仓|抄底|接(?:了|到)?货|增持|[Ss]ell[^，。]{0,8}[Pp]ut|卖\s?[Pp]ut",
        r"买入|买进|买回|买[了过到的]|投了(?!出去)|投过|入手"),
    "sell": (r"减仓|清仓|减持|抛售|抛掉|卖飞", r"卖出|卖掉|卖光|卖[了过]"),
    "hold": (r"持仓|仓位|重仓|满仓|底仓|锁仓|持股", r"持有|拿着"),
}
# 说没买、不卖的：「我不会买 1.4 万亿的小米」「阿里我也没投」「阿段 70 倍没卖茅台」。
# 「不懂不投」是道理，「就不买了」是假设。
_NOT = (
    r"(?<![就懂])(?:没有?|从来?[不没]|从未|未曾|不|(?:怎么|哪里?)(?=可能|会|敢|能))"
    r"(?:[再去能会敢想肯]|可能|舍得|打算|愿意?|准备|考虑|真的|直接)*+")
_UNDONE = {
    "buy": re.compile(
        rf"{_NOT}(?:买(?![单家房车楼菜])|投资(?![者人])|投(?![票机诉入稿靠降行给资])|加仓|建仓|重仓|持有|入手|碰)"),
    "sell": re.compile(rf"{_NOT}(?:卖(?![点场家货力得不])|减仓|清仓|减持|抛)"),
}
# 问的是哪件事，正面答的是哪几种说法，沾边的是哪几种。问买了什么，拿着什么、放了几成仓位的沾边，反过来一样。
_LOOKS = {"buy": (("buy",), ("hold",)), "sell": (("sell",), ()), "hold": (("hold",), ("buy",))}
# 问到一家公司的，后来卖了的也要列：「还拿着美团吗」，「我 7 月份卖了美团」就是答了。
_ABOUT_ONE = {"buy": (("buy",), ("hold", "sell")), "sell": (("sell",), ()), "hold": (("hold", "sell"), ("buy",))}
# 拿哪几个词去索引里找。
_WORDS = {
    "buy": [
        "加仓", "建仓", "补仓", "抄底", "接货", "增持", "Sell Put", "买入", "买进", "买回", "买了", "买过", "买到",
        "投了", "入手"],
    "sell": ["减仓", "清仓", "减持", "抛售", "抛掉", "卖飞", "卖出", "卖掉", "卖光", "卖了", "卖过"],
    "hold": ["持仓", "仓位", "重仓", "满仓", "底仓", "锁仓", "持股", "持有"],
}
# 固定在前面的几段后面，照常找的那些用这几个词。二十几个词一起找，光给它们排先后就要大半秒。
OFTEN = {
    "buy": ["加仓", "建仓", "买入", "买了"], "sell": ["减仓", "清仓", "卖出", "卖了"],
    "hold": ["持仓", "仓位", "重仓", "持有"],
}
# 说没买、不卖的，词典切不出整个词，在提到那家公司的段落里照这个样子找（Postgres 的写法）。
UNDONE = r"(没|未|不|怎么|哪)[^，。！？]{0,6}(买|投|卖|持有|入手|碰|加仓|建仓|重仓|减仓|清仓|减持|抛)"
# 「我」和这件事隔着多远还算他自己的：「我从去年 115 首次建仓拼多多」。
_FAR, _NEAR = 30, 16
_SELF = r"(?<![自你他她它让给跟和对问劝找像比诉听叫教帮请])我(?!们|国|司|家|军|方)"
_NAMES = people.either({name for names in people.CALLED for name in names} | set(people.KNOWN))
# 中间换了别人做主语：「我看芒格买的」「我记得他建仓的时候」。「巴菲特跟阿段都减持了」里，两个人都是。
_OTHERS = re.compile(
    r"[他她它你您谁某]|别人|大家|人家|朋友|同事|网友|群友|机构|基金|投资者|消费者|散户|同学|有人|的人|另一[位个]|市场|团队"
    rf"|见过|认识|CEO|老板|{_NAMES}")
_TOGETHER = re.compile(rf"^\s?[和跟与、]\s?(?:{_NAMES})")
# 他只是别人说到的那个人：「听了巴菲特的建议，减持了……」「东哥学习老巴，扮演……」「数量和巴菲特持有的一致」。
_MENTIONED = re.compile(r"(?:[比了]|符合|对标|恪守|学习|模仿)$")
_WITH = re.compile(r"[和跟与]$")
_PAIRED = re.compile(rf"(?:{_NAMES}|[）)])\s?[和跟与]$")
# 说的是他的别的东西：「孙正义的说法」「段永平的哥哥」。
_HIS_OTHER = re.compile(r"的(?![^，。]{0,8}(?:仓|持股|减持|增持|买|卖|投|资金|基金|公司|账户|组合|成本|伯克希尔))")
_IF = re.compile(r"假设|假如|如果|要是|若[有是]|倘若|万一|哪怕|除非|比如|理论上|说的是")
# 没做的、假设的不算：「如果我买了」「不是一家我想持有 10 年的公司」「我一直很想买入」「跌到 600 以下我还是会加仓」
# 「我说的是买入」「我不喜欢的原因是上不了仓位」「没有在 1998 年卖出」「老巴很有可能加仓」。
_SUPPOSED = re.compile(
    rf"{_IF.pattern}|原因|不是[^，。]{{0,12}}$|[不没][会想敢能]?[上再去]?$|没有$|(?:可能|即将|按)$"
    r"|(?:没有?(?:在|像|任何)|不会|不公开|不打算)[^，。]{0,20}$|(?:怎么|哪里?)(?:可能|会|敢|能)"
    r"|(?:(?<!机)会|想|想要|愿意|乐于|应该)[^，。]{0,3}$|(?:选择|认为|希望)[^，。]{0,12}$")
_CANNOT = re.compile(r"不[了起上下]")
# 「我要买入他的股票」是打算；「我要加仓腾讯了」是在说做这件事。
_DONE_ALREADY = re.compile(r"[^，。]{0,20}了")
_SENTENCE = re.compile(r"[^。！？!?\n；;]+[。！？!?；;]*[”』」]?")
_FULL = re.compile(r"[。！？!?；;]")
# 一个分句到这里完了；接着往下列的（「95 加仓了拼多多，128 加仓了美团」）不算完。
_STOP = re.compile(r"[，,](?!\s?(?:\d|以及|还有|和|及))")
# 「卖了换茅台」：换来的、又买的不是他卖的。
_SWAPPED = re.compile(r"换|买|加仓|建仓")
# 卖出的是期权，不是股票：「卖出了 500 万股可口可乐的看跌期权」。
_OPTION = re.compile(r"[^，。]{0,20}(?:[Pp]ut|[Cc]all|看跌|看涨|认沽|认购|期权)")
# 买的是这家公司，不是它的东西：「买了小米的音箱」「买苹果手机」不算。
_ENDS = re.compile(
    r"$|[\s，。、；：！？,.!?;)）(（/”」]|[和跟与或时后前是在就也都还又了我不没已现从当涨跌这那因而呢啊吗吧]|以[后前来]"
    r"|的?(?:正?股|仓|时候|期权|[Pp]ut|人|原因|理由|逻辑|决定)")
_BETWEEN = re.compile(
    r"(?:了|过|的|上|入|进|回|到|掉|出|一些|一点|一手|几手|不少|很多|点|些|[\d.,]+\s?(?:%|股|手|万|亿|块|元)?|\s)*+")
_JOINED = re.compile(r"\s?[和跟与、或]\s?")
# 没买的是一家怎样的公司：「没买 1.4 万亿的小米」「不敢投资 15 倍市盈率的安踏」。
_KIND_OF = re.compile(r"[^，。；！？]{0,20}的\s?$")
# 说到没买、不卖就完了，没写是哪家：「阿里我也不会买，」「不卖的原因」。
_CLOSED = re.compile(r"$|[\s，。！？；、：:)）”」’]|是|因|呢|啊|吗|吧|的?(?:原因|理由|逻辑)")
# 说的是一贯怎么做，没说买了哪家：「我的习惯是每跌 10% 就再加仓一次」。
_ALWAYS = re.compile(r"习惯|原则|原句|策略|方法|看法|风格|那些|一般|通常|普遍|擅长|往往|每次|选择投资|一家公司")
# 写了什么价：「115 首次建仓」「69 买了」「6 块多买的」。后面跟着这些字的不是价。
_PRICED = re.compile(
    r"(?<![\d.])\d+(?:\.\d+)?\s?[多几]?\s?(?:块|元|美元|美金|港币|港元)"
    r"|(?<![\d.])\d{2,}(?:\.\d+)?(?!\s?(?:[\d.]|年|月|日|号|%|股|手|倍|个|家|万|亿|天|岁|[A-Za-z]))")
# 写了什么时候：「2011 年 1 月」「22 年的时候」「昨天又开始买入」。「拿 10 年」是多久。
_DATED = re.compile(
    r"(?<!\d)(?:19|20)\d\d(?!\d)|(?<![\d.])\d{1,2}\s?(?:月|年(?:的时候|初|底|中|前|开始))"
    r"|[去前今当]年|昨天|前几天|上个?[周月]|Q[1-4]")
_SECURITY = re.compile(r"正股|股票|股价|市盈率|(?<![A-Za-z])PE|[Pp]ut|期权|年化|仓|成本")

# 那一句没写是哪家公司，往前看这么多字。
AROUND = 80

Spans = Callable[[str], Sequence[tuple[int, int, int]]]


@dataclass(frozen=True)
class Asked:
    """问的是哪件事：买了（buy）、卖了（sell）、拿着（hold）什么。

    wants 是还要答出什么：什么价（price）、成本多少（cost）、什么时候（date）；为什么没有买、没有卖的是 not。
    """

    kind: str
    wants: str = ""


_FACTS = {
    "cost": re.compile("成本"), "price": re.compile(_PRICE),
    "date": re.compile(r"什么时候|何时|哪一?[年天]|几月|哪个月"),
}


def words(kind: str, *, about_one: bool = False) -> list[str]:
    """拿哪几个词去索引里找。about_one：问到了一家公司。"""
    return [word for looks in (_ABOUT_ONE if about_one else _LOOKS)[kind] for one in looks for word in _WORDS[one]]


def asked(question: str) -> Asked | None:
    """问的是 WHO 买了、卖了、拿着什么，或者为什么没有；不是在问这个的是 None。"""
    if refused := _WHY_NOT.search(question):
        return Asked("sell" if refused["sell"] else "buy", "not")
    kind = next((kind for kind, wants in _WANTS.items() if wants.search(question)), "")
    kind = kind or ("hold" if _HOLDINGS.search(question) else "")
    return Asked(kind, next((fact for fact, ways in _FACTS.items() if ways.search(question)), "")) if kind else None


@dataclass(frozen=True)
class Trades:
    """在一段话里找他自己说买卖的那一句。

    spans 认公司名；names 是他的几种叫法，空的是来源作者自己；companies 是问题里点了的公司。
    """

    asked: Asked
    spans: Spans
    names: tuple[str, ...] = ()
    companies: frozenset[int] = frozenset()

    def told(self, text: str, title: str = "") -> tuple[int, str]:
        """这段话里他自己说买卖的那一句，和它答得有多正：没有的是（-1, 空的）。

        1 是做的就是问的那件事，也写了是哪家公司；0 是只沾边（问买了什么，说的是拿着什么），或者是哪家要看前面和标题。
        问什么价、什么时候的，写着价、写着日子的是 2。
        """
        parts = [(_without_others(text), _SELF, True)]
        if self.names:
            parts = [(text, people.either(self.names), False), (_speech(self.names, text), _SELF, False)]
        best = (-1, "")
        for part, subject, outside in parts:
            for found in _SENTENCE.finditer(part):
                for said in re.finditer(subject, found[0]):
                    if outside and _quoted(part[: found.start() + said.start()]):  # 引号里的「我」是别人
                        continue
                    if self._only_mentioned(found[0], said):
                        continue
                    rank = self._rank(part, found, said, title)
                    if rank > best[0]:
                        best = rank, found[0].strip()
        return best

    def _rank(self, text: str, found: re.Match, said: re.Match, title: str) -> int:
        """said 是「我」或者他的名字：这一句里他做的、没做的，答得有多正。"""
        one, rank = found[0], -1
        straight, near = (_ABOUT_ONE if self.companies else _LOOKS)[self.asked.kind]
        if self.companies:
            for kind in ("buy", "sell") if self.asked.kind == "hold" else straight + near:
                if kind in _UNDONE and not self.companies.isdisjoint(self._undone(kind, one, said)):
                    fits = kind in straight or self.asked.kind == "hold"
                    rank = max(rank, int(fits and self.asked.wants in ("", "not")))
        if self.asked.wants == "not":
            return rank
        for kind in straight + near:
            at = self._done(kind, one, said)
            if at is None:
                continue
            if self._meant(kind, one, at):
                rank = max(rank, self._answers(kind, one, kind in straight))
            elif (named := self._before(text, found, title)) and (
                    not self.companies or not self.names and named & self.companies):
                rank = max(rank, 0)
        return rank

    def _answers(self, kind: str, one: str, straight: bool) -> int:
        """写明了是哪家公司的一句，答得有多正。"""
        wants = self.asked.wants
        if wants and (kind == "sell") == (self.asked.kind == "sell"):  # 问什么价、什么时候买的，买的、拿着的都行
            if wants == "date":
                return 2 if _DATED.search(one) else int(straight)
            return (2 if wants == "price" or "成本" in one else 1) if _PRICED.search(one) else 0
        return int(straight and not wants)

    def _only_mentioned(self, one: str, said: re.Match) -> bool:
        """这一句里他不是做这件事的人：他是别人说到的，或者说的是他的别的东西。"""
        if _HIS_OTHER.match(one, said.end()):
            return True
        before = one[: said.start()]
        return bool(self.names and (
            _MENTIONED.search(before) or _WITH.search(before) and not _PAIRED.search(before)
            or one[said.end() : said.end() + 1] in "，,且" and before[-1:].isalpha() and not before.endswith("是")))

    def _done(self, kind: str, one: str, said: re.Match) -> int | None:
        """他做了 kind 这件事：隔着不远就是买卖，中间没有换别人。给出说买卖的是第几个字。"""
        rest = one[said.end() :]
        plain, loose = (re.search(ways, rest[:far]) for ways, far in zip(_SAID[kind], (_FAR, _NEAR), strict=True))
        hit = min(filter(None, (plain, loose)), key=lambda match: match.start(), default=None)
        if hit is None or kind == "sell" and _OPTION.match(rest, hit.end()):
            return None
        gap = _TOGETHER.sub("", rest[: hit.start()])
        if any(wrong.search(gap) for wrong in (_OTHERS, _SUPPOSED, _ALWAYS)) or _quoted(gap) or (
                _SUPPOSED.search(one[: said.start()]) or _CANNOT.match(rest, hit.end())):
            return None
        if said[0] == "我" and gap.endswith("要") and not _DONE_ALREADY.match(rest, hit.end()):
            return None
        return said.end() + hit.start() if hit is plain or self._a_company(one, said.end() + hit.end()) else None

    def _undone(self, kind: str, one: str, said: re.Match) -> set[int]:
        """他没做 kind 这件事：没买、没卖的是哪几家。"""
        hit = _UNDONE[kind].search(one, said.end(), said.end() + _FAR + _NEAR)
        if hit is None:
            return set()
        gap = _TOGETHER.sub("", one[said.end() : hit.start()])
        supposed = _IF.search(one[: hit.start()]) and not re.search(r"(?:还是|也|都|更)$", gap)
        if supposed or _OTHERS.search(gap) or _quoted(gap):
            return set()
        after, spans = _BETWEEN.match(one, hit.end()).end(), self.spans(one)
        of = [(first, last, company) for first, last, company in spans if first >= after and (
            first == after or _KIND_OF.fullmatch(one, after, first)) and _ENDS.match(one, last)][:1]
        if of:  # 「没投过招商银行跟中国平安」：连着写的都算
            for first, last, company in spans:
                if first > of[-1][1] and _JOINED.fullmatch(one, of[-1][1], first):
                    of.append((first, last, company))
            return {company for _first, _last, company in of}
        # 「阿里我也没投，」：说完了没写是哪家的，是前面离得最近的那家。
        before = [company for _first, last, company in spans if last <= hit.start()]
        return set(before[-1:]) if _CLOSED.match(one, after) else set()

    def _meant(self, kind: str, one: str, at: int) -> bool:
        """第 at 个字上说的买卖，是一家公司；问题里点了哪家的，就是那家。

        「你别揶揄我腾讯跌了多少，我拼多多持有成本已经 90 多了」说的是拼多多：同一个分句里写着的算，接着往下列的
        （「95 加仓了拼多多，128 加仓了美团」）也算；都没写的，算前面离得最近的那家。
        """
        spans = self.spans(one)
        if not self.companies:
            return bool(spans)
        first = max(one.rfind(mark, 0, at) for mark in "，,")
        stops = [_STOP.search(one, at), _SWAPPED.search(one, at) if kind == "sell" else None]
        stop = min((stop.start() for stop in stops if stop), default=len(one))
        here = [company for start, _end, company in spans if first < start < stop]
        before = [company for start, _end, company in spans if start < at]
        return not self.companies.isdisjoint(here or before[-1:])

    def _before(self, text: str, found: re.Match, title: str) -> set[int]:
        """这一句没写是哪家的：往前一句一句看，这一行、上一行，再是标题，哪个先写到就是它写的那几家。

        点了公司、问的是别人的，不这样猜：上一句拿茅台打比方，接着说「老巴在这期间重仓的那一次」，说的是苹果。"""
        if self._companies(found[0]) or _ALWAYS.search(found[0]):
            return set()
        above, _line, before = text[: found.start()].rstrip("\n").rpartition("\n")
        near = [one for part in (before, above.rpartition("\n")[2]) for one in reversed(_FULL.split(part[-AROUND:]))]
        return next(filter(None, map(self._companies, (*near, title))), set())

    def _companies(self, text: str) -> set[int]:
        return {company for _start, _end, company in self.spans(text)}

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
# 截图里网友的名字；「彼时的 GE 深陷泥潭：」「2、拼多多 (PDD)：」是小标题。
_LABELLED = re.compile(r"\s*([^\s\d：:，。、“（(][^\s：:，。、“（(]{0,11})\s?[：:]")
_PRESS = re.compile(r"新闻|财经|日报|快讯|证券|周刊|时报|网$")


def _without_others(text: str) -> str:
    """来源作者的「我」只在他自己写的几行里找。"""
    return "" if _TALK.search(text) else _LINE.sub("", text)


def without_strangers(text: str) -> str:
    """截图里网友说的那几行不算：「李四：阿段又加仓了」。认得的人、报纸说的（「某某财经：」）照旧。"""
    return "\n".join(
        line for line in text.split("\n")
        if not (label := _LABELLED.match(line)) or re.search(_NAMES, label[1]) or _PRESS.search(label[1]))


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
