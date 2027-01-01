"""问公司公告里的一件事：「沃尔玛新 CEO 是谁」「英伟达收购 Hugging Face」「茅台提价」。

公告的标题就写着是什么事（「沃尔玛公告（2025年11月14日，John Furner 接任 CEO，董明伦退休）」），拿问题去对标题。光看词
对不对得上会认错：「京东为什么要自己建物流」对上「京东物流委任新首席执行官」。所以问题里得写着一件事（EVENTS），或者问的
是谁在当什么（POSTS）；标题说的是同一类事，问题里别的词一个不少。
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

WHAT = re.compile(r"公告（20\d\d年\d+月\d+日，(?P<what>.*)）$", re.S)


@dataclass(frozen=True)
class Event:
    asked: re.Pattern
    told: re.Pattern
    in_books: bool = False  # 一共多少，财报里报着：「伯克希尔回购了多少股票」
    deep: bool = False  # 标题不写、头一句里写着的也算：茅台调出厂价，标题写的是零售多少钱一瓶
    alone: bool = False  # 问题里只写了这件事（「耐克裁员」）也算；「微软收购」没说收购谁，不算


def _event(asked: str, told: str, *, alone: bool = False, deep: bool = False, in_books: bool = False) -> Event:
    return Event(re.compile(asked, re.I), re.compile(told, re.I), in_books, deep, alone)


EVENTS = (
    _event("收购|并购|买[下了走]?", "收购|并购|要约|购买|买|收剩下|拿到[^，]*%"),
    _event("入股|参股|投资|投入|投了|投多少|注资|持股|持有|换股|股份", "入股|投|认购|持股|占股|股份|增资"),
    _event("卖给|卖掉|卖了|卖出|出售|剥离|转让|脱手", "卖|出售|转让|交割"),
    _event("分拆|拆分|上市|单飞", "分拆|上市"),
    _event("融资|募资", "融资|引资|引进外部|引进[^，]*投资"),
    _event("合作|合资|协议|合同|签约|签了|订单|供货|供应|芯片|供|合并|和解",
           "合作|协议|合同|合资|签|订单|交易|部署|合并|定制|做|和解|引进"),
    _event("建厂|工厂|建.{0,4}?厂", "建[^，]*厂|厂增资|再投"),
    _event("批准", "批准"),
    _event("薪酬|薪水|奖励|激励|多少股票", "奖励|激励|限制性股票"),
    _event("减持|卖.{0,2}股票|抛售|套现", "减持|出售|转让股份|卖出", alone=True),
    _event("增持|加仓|买入", "增持|增加持股|自己买", alone=True),
    _event("回购", "回购|购回", alone=True, in_books=True),
    _event("分红|派息|股息", "股息|分红", alone=True, in_books=True),
    _event("拆股|一股拆", "一股拆", alone=True),
    _event("增发|发债|可转债|优先股|发.{0,2}股票", "增发|可转债|可转换|优先股", alone=True),
    _event("捐", "捐", alone=True),
    _event("被?裁[员了掉]", "(?<![总制])裁|遣散", alone=True),
    _event("关店|闭店|关了", "关店|关掉", alone=True),
    _event("出厂价|合同价", "合同价由|出厂价", alone=True, deep=True),
    _event("提价|涨价|零售价", "价由.*调整为|提价", alone=True),
    _event("被?罚款?", "罚", alone=True),
    _event("被调查|被查|立案", "调查", alone=True),
    _event("反垄断|判决|官司|诉讼|被告|起诉", "判|诉|反垄断|告它", alone=True),
    _event("出口|管制|许可|禁令|禁售|损失", "许可"),
    _event("商标", "商标"),
    _event("军工|军事|制裁|黑名单", "军工|军事", alone=True),
    _event("勒索|黑客|网络攻击|被攻击|泄[露漏]", "攻击|外部网站|被复制", alone=True),
    _event("转到|转板|换到", "转到"),
    _event("(?:管理层|高管)(?:变动|调整|换人|变化)", "管理层变动|换人|换负责人|主管|[出接升辞]任", alone=True),
)

# 一个职位的几种写法：（名字，认它的正则）。「副总裁」「执行总裁」「行政总裁」不是总裁。
POSTS = tuple((name, re.compile(pattern, re.I)) for name, pattern in (
    ("CEO", r"(?<![a-z])CEO(?![a-z])|首席执行官|行政总裁"),
    ("CFO", r"(?<![a-z])CFO(?![a-z])|首席财务官"),
    ("COO", r"(?<![a-z])COO(?![a-z])|首席运营官"),
    ("董事长", "(?<!副)董事长|董事会?主席"),
    ("总裁", "(?<![副行政执务级])(?<!行政)(?<!执行)总裁"),
    ("执行总裁", "执行总裁"),
    ("总经理", "(?<!副)总经理"),
    ("行长", "(?<!副)行长"),
))
_WHO = re.compile("谁|新|换|哪位|叫什么|接班|接任|继任|上任|什么时候|何时|变动|变更")
_LEFT = re.compile("立案|辞[职任去]?了?|离职|离任|离开|退休|卸任|下台|交棒|被查|留置|怎么了|出事|走了")
_SUCCEEDS = re.compile("接班|接任|继任|换帅|新帅|掌门")
_TAKES = re.compile("接任|出任|升任|委任|聘任|选举|推荐|新设|上任"
                    "|换人|变更|续约|续任|核准|留任|接替|换成|回来当|改当|当|接 |(?<![辞离卸])任")
_PROBED = re.compile("被查|立案|留置|调查")
_LEAVES = re.compile("免去|辞|离职|离任|离开|退休|卸任|交棒|留置|不再连任")
_STANDS_IN = re.compile("暂代|兼管|正在找")
# 说的是公司里一块业务、一家子公司的人：「产品业务 CEO 某某离职」「京东物流委任新首席执行官」「母公司董事长变更」。
_OF_A_PART = re.compile("业务|母公司|子公司|附属|物流|工业|健康|美洲|北美|中国区|部门")
# 去掉说事的字以后剩下的，不是要在标题里找的东西。
_FILLER = re.compile(
    "(?:公司|企业|多少|数量|价格|价钱|钱|股票|股份|股权|比例|最近|最新|现在|今年|去年|消息|新闻|公告|计划"
    "|方案|业务|时候|原因|花|给|亿|亿美元|美元|元|人|新|换|是谁|谁|怎么|事|件|几年|[一二两三四五]年|管理层|高管|名单|企业名单|涨|卖|被)+")
_MONEY, _SUM = re.compile("多少"), re.compile(r"\d[^，]{0,6}[亿万元%]")
_MONEY_OR_DAY = re.compile("谁|什么时候|何时|哪天|多少|几")
# 只写了人的：「库克什么时候退休」「巴菲特接班人是谁」。换了人不久的公司不在 people.RUN_BY 里。
OF = {"库克": "苹果", "巴菲特": "伯克希尔", "黄仁勋": "英伟达", "马斯克": "特斯拉", "彭永东": "贝壳", "陈福阳": "博通",
      "董明伦": "沃尔玛", "艾格": "迪士尼", "雷军": "小米", "林斌": "小米"}
_WHY = re.compile("为什么|为何|为啥|怎么看|凭什么|影响|意味|值不值|好不好|划算")

# 问的是往后、该不该，登过的那件事答不上：「茅台还能不能提价」「安踏买品牌为什么能成」。
_OPINION = re.compile("能不能|还能|能成|能[涨提]|会不会|会[^，]*吗|以后|该不该|应该|值得|每年|贵"
                      "|为什么(?:不|没)(?!.*了)")


@dataclass(frozen=True)
class Found:
    id: int
    leads: bool  # 要的就是公告里那一句：谁、多少、什么时候
    told: re.Pattern  # 正文里写着这件事的那一句照它认
    words: tuple[tuple[str, ...], ...]


def _bare(text: str) -> str:
    return re.sub(r"[\s,，’']", "", text).casefold()


def _left(groups: Iterable[Sequence[str]], *dropped: re.Pattern) -> list[tuple[str, ...]]:
    """问题里除了这件事，还写了哪几样东西。"""
    def bare(form: str) -> str:
        for one in dropped:
            form = one.sub("", form)
        return form.strip()

    out = []
    for forms in groups:
        if all((rest := bare(form)) and not _FILLER.fullmatch(rest) for form in forms):
            out.append(tuple(forms))
    return out


def _written(words: Iterable[Sequence[str]], text: str) -> bool:
    text = _bare(text)
    return all(any(_bare(form) in text for form in forms if form) for forms in words)


def find(said: str, groups: Sequence[Sequence[str]], papers: Iterable[dict], *, part: str = "") -> Found | None:
    """问的那件事写在哪一份公告里，没有是 None。

    said 是去掉公司名的问题，groups 是里面要找的词（一样东西几种叫法），papers 是公司的公告，新的在前，lead 是头一句。
    part 是把公司写成了它的哪样产品（「平头哥上市」），标题里得有它。
    """
    if _OPINION.search(said):
        return None
    titled = [(paper, match["what"]) for paper in papers if (match := WHAT.search(paper["title"]))]
    why = _WHY.search(said)
    posts = [(name, pattern) for name, pattern in POSTS if pattern.search(said)]
    succeeds = _SUCCEEDS.search(said)
    if posts[:1] or succeeds:
        name, post = posts[0] if posts else POSTS[0]
        left = bool(_LEFT.search(said))
        asks = left or succeeds or _WHO.search(said)
        # 只写了「五粮液董事长」的也算，「沃尔玛 CEO 怎么看电商」不是。
        if not asks and post.sub("", said).strip(" 的联席"):
            return None
        words = _left(groups, post, _LEFT, _WHO, _SUCCEEDS)
        words += [(part,)] if part else []
        if left and _PROBED.search(said):  # 「董事长被查」：更新的一份写的是谁来接
            titled.sort(key=lambda one: not _PROBED.search(one[1]))
        for paper, what in titled:
            if _written(words, what) and _holds(what, post, _LEAVES if left else _TAKES, left, said + part):
                return Found(paper["id"], bool(asks) and not why, _names(post, left), tuple(words))
        return None
    if _LEFT.search(said) and re.search("辞|离职|退休|卸任", said):  # 「库克什么时候退休」
        words = _left(groups, _LEFT, _WHO)
        for paper, what in titled if words else ():
            if _written(words, what) and _LEAVES.search(what):
                return Found(paper["id"], not why, _LEAVES, tuple(words))
    for event in EVENTS:
        if not event.asked.search(said):
            continue
        if event.in_books and _MONEY.search(said):
            continue
        words = _left(groups, event.asked) + ([(part,)] if part else [])
        if not words and not event.alone:
            continue
        match = [(paper, what) for paper, what in titled if (
            whole := f"{what}{paper.get('lead') or ''}") and event.told.search(whole if event.deep else what)
            and _written(words, whole)]
        if match:
            # 标题用的就是读者那个词的先用：「谷歌增发股票」有一份写「增发」，更新的一份写「优先股发行完成」。
            verb, much = event.asked.search(said)[0], _MONEY.search(said)
            paper, _what = max(match, key=lambda one: (verb in one[1], bool(much and _SUM.search(one[1]))))
            return Found(paper["id"], bool(_MONEY_OR_DAY.search(said)) and not why, event.told, tuple(words))
    return None


def _holds(what: str, post: re.Pattern, wants: re.Pattern, left: bool, asked: str) -> bool:
    """标题里有一小句说的是这个职位换了谁、谁走了，说的是公司自己的，不是它的一块业务的。"""
    clauses = what.split("，")
    for clause in clauses:
        match = post.search(clause)
        if not match:
            continue
        of = _OF_A_PART.search(clause[:match.start()])
        if of and of[0] not in asked or _STANDS_IN.search(clause):
            continue
        if wants.search(post.sub("", clause)) or left and wants.search(what):
            return True
    return False


def _names(post: re.Pattern, left: bool) -> re.Pattern:
    verbs = ("辞|离任|卸任|退休|不再担任|留置|解除" if left else
             "接替|接任|出任|(?<!不再)担任(?!的)|升任|任命|委任|选举|当选|聘任|推荐|恢复|核准|晋升|继任")
    return re.compile(f"(?:{post.pattern})[^。]*(?:{verbs})|(?:{verbs})[^。]*(?:{post.pattern})", re.I)


_ENGLISH = re.compile(r"(?:[^.\n]|\.(?!\s))+(?:\.|$)", re.M)
_SENTENCE = re.compile(r"[^。！？\n]+[。！？]?[”’」]?")
# 接着上文说的、介绍是家什么公司的，单摆出来不知道出了什么事。
_MIDWAY = re.compile("兹|[（(]|.{0,24}(?:为一家|是一家|主要从事)|这|该|此|本次|截至|其中|如此前|因此")
READ = 6  # 只看头几块：后面是高管履历、免责的话


def sentence(rows: Sequence[dict], found: Found) -> tuple[int, str]:
    """从公告的哪一块、哪一句摆起：把问的词写得最全、又说了这件事的。都差不多的，头一句就是。rows 先后照原文。

    美股有的公告只有两三句英文，没配中文，摆英文：标题是中文的，写着是什么事。"""
    chinese = any(re.search("[\u4e00-\u9fff]{4}", row["body"] or "") for row in rows[:READ])
    best, first = (-9.0, 0, ""), 0.6
    for at, row in enumerate(rows[:READ]):
        for one in (_SENTENCE if chinese else _ENGLISH).findall(row["body"] or ""):
            if len(one.strip()) < 12 or "](" in one or one.startswith("#") or chinese != bool(
                    re.search("[\u4e00-\u9fff]", one)):
                continue
            hit = sum(_written([forms], one) for forms in found.words) + 1.5 * bool(found.told.search(one)) + first
            hit -= bool(_MIDWAY.match(one.strip()))
            first = 0.0
            if hit > best[0]:
                best = (hit, at, one.strip())
    return best[1], best[2]
