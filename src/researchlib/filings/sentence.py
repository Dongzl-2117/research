"""一句话里问的是公司的哪几样东西：「迪士尼为什么要造这么多邮轮」问邮轮，「游戏对腾讯有多重要」问游戏。

搜「迪士尼 邮轮」，公司自己专讲它的那一处找得到（retrieval.in_its_words）。写成一句话，「造」「重要」「做大」也拿去找，
哪一处都写不全，就一句都没有：12-25 拿 487 样业务各写成「某某为什么要做某一块」「某一块对某某有多重要」去搜，全是空的。
这里只留下问的那几样东西，照关键词的写法再找。
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from itertools import pairwise

from researchlib.filings import metric

# 切词的词性里，能当「哪一样东西」的：名词、简称、外文、处所词、区别词。动词、形容词是在问它什么。
_KINDS = frozenset("njesb")
# 是一句话，不是几个关键词（「格力 空调 竞争」少一个都不行）：切出来有代词、助词、副词、介词、连词、语气词，有单独一个
# 字的「会」「能」「要」（「储能」「会员」里的不算），或者写着「怎么」「能不能」。
_WORDS_OF_A_SENTENCE = frozenset("rudpcy")
_VERBS_OF_A_SENTENCE = frozenset("会能要该是有让把被给没")
_A_SENTENCE = re.compile(r"([\u4e00-\u9fff])不\1|怎么|什么|如何")
# 照字写着就是在问这一块业务的：切词标成动词、形容词的（游戏、储能），词典里没有、切碎了的（盲盒、换电）。
_BUSINESSES = re.compile("|".join(sorted((
    "游戏 自营 直播 储能 闪购 搜索 外卖 健康 换电 服务 零售 教育 度假 到店 增程 纯电 配送 支付 研发 投资 贷款 保险"
    " 营销 运输 快递 加盟 授权 制造 包装 装瓶 维修 租赁 理财 财富管理 资管 充电 超充 订阅 批发 直销 直营 采购 扩产 建厂"
    " 出海 国际化 本土化 年轻化 高端化 回购 分红 并购 收购 定价 提价 代工 封装 光刻 通信 回收 严选 盲盒 智驾 智能驾驶"
    " 自动驾驶 无人驾驶 房地产 无糖 选品 商业化 跑步 上市 免税 广告 电商 物流 会员 芯片 大模型 机器人"
).split(), key=len, reverse=True)))
_PLACES = re.compile("海外|国外|国际|中国|美国|北美|欧洲|日本|印度|东南亚|中东|拉美|香港")
# 一个字的，单独切成一个词才算：「阿里为什么要做云」。
_SINGLE = frozenset("云茶水酒车")
# 名词，说的却是这件事怎么样、为什么；公司讲这一块的那一处里不会写。
_ABOUT_IT = re.compile("|".join((
    "新?增长点|第二曲线|天花板|基本盘|前景|前途|空间|机会|短板|原因|逻辑|理由|关键|本质|意义|作用|价值|地位|关系|能力"
    "|水平|表现|成绩|效果|结果|后果|现状|未来|业务|板块|部门|生意|行业|经济|重要性|必要性|可能性|道理|秘密|秘诀|想法"
    "|态度|决心|底气|信心|时机|方向|阶段|程度|样子|部分|方面|企业|集团|老板|今后|以后|将来|明年|今年|去年|后面|背后"
    "|力气|功夫|好处|坏处|越来越|怎么办|死路|活路|出路|时候|时间"
).split("|")))
# 「有多少员工」「开了几家店」「多久能回本」问的是一个数，讲员工、讲开店的那一处答不上；「还能扩多少」不是。
_COUNTS = re.compile(r"有多少|(?:多少|几)(?![钱倍年月天点]|\W|$)|多久")
_TRIES = 3
# 问的是卖多少钱。先找公司讲定价的那一处：「迪士尼乐园为什么越来越贵」照「乐园」找来的，讲的是收入有哪几样。
_PRICES = re.compile("价格战|定价权|定价|涨价|提价|降价|打折|折扣|促销|低价|便宜|性价比")
# 「贵」问的是卖得贵才算，「茅台贵吗」「估值为什么这么贵」问的是股价。公司没单讲贵的，看它怎么讲涨价、定价、凭什么；
# 「凭什么卖这么贵」先看凭什么。
_DEAR = re.compile(r"(?:为什么|为何|为啥|怎么|凭什么)[^，。？?！!]{0,10}?贵(?![重金宾公方])")
_ON_THE_STOCK = re.compile("估值|股价|股票|市值|市盈率|(?<![a-z])p[eb](?![a-z])", re.I)
_BY_WHAT = re.compile("凭什么|能[^，。？?！!]{0,4}卖")
# 「普五批价还会跌吗」「奈飞的订阅价格为什么一直涨」。财报里的「跌价」说的是存货跌价准备，不照它找。
_FELL = re.compile("跌价|掉价|(?:价格|批价)[^，。？?！!]{0,6}?[跌降低]")
_ROSE = re.compile("(?:价格|批价)[^，。？?！!]{0,6}?[涨升高]")
# 「山姆为什么能涨价」靠的是山姆有什么，先看公司怎么讲山姆；「Model Y 为什么降价」先看它怎么讲降价。
# 「奈飞多少钱一个月」「Model Y 卖多少钱」：写了价钱的先用，没写的看公司怎么定价。
_HOW_MUCH = re.compile(
    r"多少钱一(?!共)|一(?:个?[年月]|[个张辆台部杯瓶斤次份单晚])[^，。？?！!赚挣亏花烧投]{0,2}多少钱|[卖收]多少钱"
    r"|(?:会员?|[年月]|订阅|服务)费(?:是|要)?多少钱|票(?:是|要)?多少钱")
_UP = re.compile("[涨提升]价|贵|定价权|(?:价格|批价)[^，。？?！!]{0,6}?[涨升高]")
_MOAT = "护城河"
# 「收购」「投资」是做了什么，不是哪一样东西：「谷歌为什么收购 Intersect」光拿「收购」去找，找来的是收购 Wiz。
_DEEDS = frozenset(("收购", "并购", "投资"))
# 问买下、入股了哪一家的：「持有多少西方石油」「收购库卡花了多少钱」「西方石油 持股」。去掉那一家的名字，剩下的只有这
# 几种字的才算，「收购库卡以后呢」不是。
_DEALS = "收购|并购|买下|入股|参股|控股|持股|持有|投资|投了|子公司|股[份权票]?"
_OF_A_DEAL = re.compile(rf"(?=.*(?:{_DEALS}))"
                        rf"(?:{_DEALS}|比例|多少|几成|现在|目前|一共|[占还花用钱的了在里有是吗呢\W_])++", re.S)
# 公司写明买下、持有的；没买成的（奈飞和华纳兄弟的合并协议）也是。
_TOOK = re.compile("收购|并购|合并|入股|参股|控股|持股|持有|股[份权本]|权益|普通股|优先股|投资|子公司|全资|旗下")

# 「花这么多钱建数据中心能赚回来吗」「AI 投入什么时候能回本」问的是回报，「为什么花这么多钱建数据中心」问的是这笔投资。
_PAYS_BACK = re.compile("回本|回报|赚(?:得|不)?回来?|收得?回(?:成本|投资|来)|值不值|值得吗|划算|打水漂")
_SPENDS = re.compile(
    r"(?:花|投|砸|烧)[^，。？?！!]{0,6}?(?:钱|亿)|(?:投入|资本开支|投资)[^，。？?！!]{0,6}?(?:多|大|高)")

Span = tuple[int, int]  # 从第几个字到第几个字


def things(
    said: str, pieces: Sequence[tuple[str, str]], names: Sequence[str] = (), ours: Iterable[Span] = (),
    subject: Iterable[Span] = (), outside: Sequence[Span] = (), *, product: bool = False,
) -> list[str]:
    """said（去掉公司名的一句话）里问的几样东西，写成几种关键词，照这个先后去找：先是都写上的，再是认得的一样一样来。

    「星巴克在中国为什么要找合作伙伴」：「中国 合作伙伴」，再是「中国」。不是一句话的、没有问哪一样的，是空的。pieces 是
    切出来的（字, 词性），照先后；names 是替这家公司挑好的几块业务的名字；ours 是另外认出来的产品名在哪；subject 是问
    对手、护城河、战略、风险的那几个字在哪，「理想和蔚来的护城河」先找「理想 护城河」，再找「护城河」。outside 是外面的
    公司在哪。product：公司名写的是它的一样产品（「iPhone 卖多少钱」），公司怎么给别的东西定价答不上。

    问买下、入股了哪一家的（on_a_deal），不是一句话也算，就找那一家。
    """
    text, names = said.casefold(), [name.casefold() for name in names]
    words, subject, ours = _placed(said, pieces), list(subject), list(ours)
    bought = [said[start:end] for start, end in (*ours, *_named_in(text, (), names), *outside)
              if on_a_deal(f"{said[:start]} {said[end:]}")]
    if bought or not asks(said, pieces):
        return bought[:1]
    products = _whole(said, ours)
    # 一样一样来的时候，这家公司自己的在前：「美的收购库卡值不值」先找库卡。
    ours = _whole(said, [*ours, *_named_in(text, words, names)])
    known = _whole(said, [found.span() for rule in (_PLACES, _BUSINESSES) for found in rule.finditer(said)])
    # 「资本开支」只拿「资本」去找，找来的是客户买系统的「资本性采购」。
    known += [(one.start, one.stop) for one in metric.spans(said)]
    nouns = _whole(said, [(start, end) for start, end, word, kind in words
                          if word in _SINGLE or len(word) > 1 and kind in _KINDS and not _ABOUT_IT.fullmatch(word)])
    # 「钠电池」切成「钠」「电池」：挨着的一个字的名词是一起的。
    nouns += [(one[0], two[1]) for one, two in pairwise(words)
              if one[1] == two[0] and one[3] == "n" == two[3] and min(len(one[2]), len(two[2])) == 1
              and ((one[0], one[1]) in nouns or (two[0], two[1]) in nouns)]
    known += [(start, end) for start, end, word, _kind in words if word in _SINGLE]
    # 「茶π怎么样」问的不是茶；「阿里云」是一种云。
    known = [(start, end) for start, end in known if not any(at <= start and end < to for at, to in products)]
    price = _whole(said, [found.span() for found in _PRICES.finditer(said)])
    every = _written(said, [*subject, *ours, *known, *nouns, *outside, *price])
    each = [said[start:end].strip() for spans in (ours, known, outside) for start, end in _joined(spans)]
    each = [one for one in each if one not in _DEEDS or every.endswith(one) and " " not in every]  # 「股票投资」
    if subject:
        each = [_written(said, [*subject, *ours, *known]), *each]
    first = [*(said[start:end] for start, end in price), *_dear(said), *_moved(said)]
    if _UP.search(said) and first:
        first = [*(said[start:end] for start, end in products), *first]
    if re.search("[涨提降]价", said):  # 没讲过涨价的，看它平常怎么定价
        first.append("定价")
    tries = [*_worth_it(said, every, names), every, *first, *each[:_TRIES]]
    if _HOW_MUCH.search(said) and not (product or products) and all(
            any(at <= start and end <= to for at, to in ours) for start, end in nouns):
        tries += ["价格", "定价"]  # 「学习机卖多少钱」问的也是一样东西，不找
    return list(dict.fromkeys(filter(None, tries)))


def _worth_it(said: str, every: str, names: Iterable[str]) -> list[str]:
    """问花的钱能不能赚回来、为什么花这么多的，照什么去找，照先后。替这家公司挑过讲回报、讲这笔投资的那一处才有：
    别的公司照「回本」去找，找来的是「购回本公司股份」。"""
    calls = {call for name in names for call in name.split("、")}
    thing = " ".join(word for word in every.split() if not _PAYS_BACK.fullmatch(word))

    def of(side: str, alone: str) -> list[str]:  # 「建数据中心能赚回来吗」找「数据中心 回报」，没说是哪一样的找「回本」
        if thing and any(call.endswith(f"的{side}") for call in calls):
            return [thing if side in thing else f"{thing} {side}"]
        return [alone] if alone in calls and not thing else []

    if _PAYS_BACK.search(said):
        return [*of("回报", "回本"), *of("投资", "资本开支")]
    return of("投资", "资本开支") if _SPENDS.search(said) else []


def _dear(said: str) -> list[str]:
    """问为什么卖得贵的，照什么去找，照先后。没这么问的是空的。"""
    if not _DEAR.search(said) or _ON_THE_STOCK.search(said):
        return []
    return ["贵", _MOAT, "涨价", "定价"] if _BY_WHAT.search(said) else ["贵", "涨价", "定价", _MOAT]


def _moved(said: str) -> list[str]:
    """问价格为什么跌、会不会涨的，照什么去找。问股价的不是。"""
    if _ON_THE_STOCK.search(said):
        return []
    return ["降价", "定价"] if _FELL.search(said) else ["涨价", "定价"] if _ROSE.search(said) else []


def on_a_deal(rest: str) -> bool:
    """问买下、入股了哪一家的（_OF_A_DEAL），rest 是去掉了那一家的名字的。"""
    return _OF_A_DEAL.fullmatch(rest) is not None


def tells_a_deal(text: str) -> bool:
    """原话里写明了买下、持有。"""
    return _TOOK.search(text) is not None


def asks_price(said: str) -> bool:
    """问的是卖多少钱：「迪士尼乐园为什么越来越贵」「英伟达会不会涨价」「茅台批价为什么跌」。"""
    return bool(_PRICES.search(said) or _HOW_MUCH.search(said) or _dear(said) or _moved(said))


def on_price(things: str) -> bool:
    """照这几个字去找的，是公司怎么讲定价。"""
    return things == "贵" or _PRICES.fullmatch(things) is not None


def asks(said: str, pieces: Sequence[tuple[str, str]]) -> bool:
    """是一句话，问的又不是一个数。"""
    inside = [found.span() for found in _BUSINESSES.finditer(said)]  # 「自动驾驶」切出来的「自动」是副词
    return not _COUNTS.search(said) and bool(_A_SENTENCE.search(said) or any(
        (kind in _WORDS_OF_A_SENTENCE or word in _VERBS_OF_A_SENTENCE)
        and not any(at <= start and end <= to for at, to in inside)
        for start, end, word, kind in _placed(said, pieces)))


def _placed(said: str, pieces: Sequence[tuple[str, str]]) -> list[tuple[int, int, str, str]]:
    """切出来的每个词在 said 的哪里。"""
    text, at, placed = said.casefold(), 0, []
    for word, kind in pieces:
        if (start := text.find(word.casefold(), at)) >= 0:
            at = start + len(word)
            placed.append((start, at, word, kind))
    return placed


def _whole(said: str, spans: Iterable[Span]) -> list[Span]:
    """占着地名一半的不算：「在海外卖得怎么样」没有说外卖，「推出海外版」没有说出海。"""
    places = [found.span() for found in _PLACES.finditer(said)]
    return [(start, end) for start, end in spans
            if not any(one < start < stop < end or start < one < end < stop for one, stop in places)]


def _named_in(text: str, words: Sequence[tuple], names: Iterable[str]) -> list[Span]:
    """挑好的几块业务，名字照字写着的。只写着名字里一截的（「光刻机」，挑的那一处叫「EUV光刻机」），两个词以上、或者是名词
    才算。"""
    calls = {call.strip() for name in names for call in re.split("[、（）/]", name) if len(call.strip()) > 1}
    found = [one.span() for call in calls for one in re.finditer(re.escape(call), text)]
    for size in (1, 2, 3):
        for first in range(len(words) - size + 1):
            start, end = words[first][0], words[first + size - 1][1]
            said = text[start:end]
            if len(said) > 1 and (size > 1 or words[first][3] in _KINDS) and not _ABOUT_IT.fullmatch(said) and any(
                    said in call for call in calls):
                found.append((start, end))
    return found


def _joined(spans: Iterable[Span]) -> list[Span]:
    """叠在一起的并成一处，照先后。"""
    out: list[Span] = []
    for start, end in sorted(spans):
        if out and start < out[-1][1]:
            out[-1] = (out[-1][0], max(end, out[-1][1]))
        else:
            out.append((start, end))
    return out


def _written(said: str, spans: Iterable[Span]) -> str:
    """留下这几处，隔着别的字的用空格隔开。"""
    kept = _joined(spans)
    return " ".join("".join(
        char if any(start <= here < end for start, end in kept) else " " for here, char in enumerate(said)).split())
