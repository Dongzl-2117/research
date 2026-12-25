"""招股书里问一块（「京东招股书 物流」）：专讲它的那一节，从头摆起。

topic.telling 挑的是有数、有变化的一句，看这一期怎么样的时候要那样。招股书要的是这门生意怎么做：问京东的「物流」，
挑中的是优势那一节里「物流费用占收入的 6.4%」，专讲它的「京东物流」一节没露出来。12-25 量过，17 份招股书问 71 样，
192 个有专讲它的一节，118 个原来摆的是别的节。

纯文字，不连库、不调模型。
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from itertools import groupby

from researchlib import readable
from researchlib.filings import metric, row
from researchlib.filings.topic import AROUND, BACK, CHANGE, FIGURE, TOLD, Groups, Told, mentions, telling

# 小标题有多像就是问的那样东西：整个就是它（「我们的供应商」），后面多几个字（「配送网络」「会员计划」），和别的并列
# （「客户及供应商」），是其中一种（「移动游戏」「市场营销」）。INLINE 是写在一行开头的（「百度搜索。用户可以……」）；
# 头一屏没讲到它的，最后才用。
ITSELF, ITS_KIND, AMONG, ONE_SORT, INLINE, LOOSELY = 6, 5, 4, 3, 2, 1

_OURS = re.compile(r"^(?:(?:我们|本集团|本公司|公司)的?)?(?:主要的?|核心|领先的)?")
_KIND = re.compile(  # 客户服务不是客户，技术服务不是技术，数据中心不是数据，关联交易不是关联，创新业务不是创新
    r"(?:(?:相关)?(?:(?<!新)业务|(?<!客户|用户|技术)服务|(?<!关[联连])交易|产品|平台|网络|模式|体系|系统|能力|管理|概览|"
    r"概况|策略|政策|计划|解决方案|(?<!数据)中心))++$")
_ASIDE = re.compile("[（(][^）)]*+[）)]")
_SHORT = re.compile("[（(][“\"]?([A-Za-z][^（）()”\"]*+)")  # 括号里的简称也是它的名字：「经纪人合作网络（ACN网络）」
_INLINE = re.compile("[•‧·● ]*+([^。，；：•‧·●（）()]{2,16})。(?=.)")
_BESIDE = re.compile("[及和与、－—/]")
_DASH = re.compile("[－—]")
_REST = re.compile("其[他它]|[非新]|股[利息]")  # 「其他产品」讲的是剩下的；「股利支付」不是支付
_TITLE = 14  # 并列的小标题再长，就是一句话了：「短视频和直播的开创者和全球领导者」
_SORT = 2  # 「移动游戏」比游戏多两个字，再长就说不准是不是讲它了
_SAYS = 8  # 「配送人员。」这样的一截不从那里摆起
# 前一页断下来的半句：「的代金券、优惠券……支付的佣金」「(iii)广告服务的广告客户及(iv)……」。
_MIDWAY = re.compile(r"[的及和、，；：）)]|[（(](?:i[iv]|vi*|[2-9二三四五六七八九])[）)]")
_TOP_FIVE = re.compile("[五5][大名]")
# 年报里这几节不算讲它的：附注和风险，报前五大客户的表，照上市规则写的「与雇员、客户及供货商的关系」。
_NOT_IT = re.compile(f"{BACK.pattern}|主要销售客户|现有产能|(?:[雇人]员|员工|客户|供[应货]商)的?关系", re.I)
_SENTENCE = re.compile(r"[，。；：]|[.,;:](?:\s|$)")
_SOLD = re.compile("收入|营业额|销售额|销量|[五5][大名]")
_ELSEWHERE = re.compile("参[阅见]|详见|履约(?:责任|义务)")
# 讲它的那一节常叫别的名字。
_KNOWN_AS = {"供应商": ("供应链", "采购")}


def introducing(chunks: Sequence[Mapping], groups: Groups, company: str) -> Told | None:
    """各段按先后，company 是谁的招股书、年报。只问了一样、问的不是报表上的数，才找，讲行业的那一章不算。没有专讲它的
    一节，是 None。score 是小标题有多像就是它（ITSELF 到 LOOSELY）。

    读者写的那个词排在它的别的叫法前面：海尔的「海外」一节先于「欧洲」。几节一样像的，取讲得最实的：快手的「直播」先讲
    功能，后面又有一节讲怎么收钱、占收入几成。
    """
    one = [group for at, group in enumerate(groups) if not _only_kind(groups, at)] or groups
    if len(one) != 1 or metric.named(one[0][1][0]):
        return None
    weight, forms = one[0][0], [form.casefold() for form in one[0][1] if form]
    typed = list(dict.fromkeys((forms[0], _KIND.sub("", forms[0]) or forms[0])))  # 「物流业务」说的是物流
    forms = [*typed, *forms[1:]]
    groups = [(weight, forms)]
    best: tuple[tuple[bool, int, float], Told] | None = None
    after = 0
    for heading, section in groupby(chunks, key=lambda chunk: chunk["heading"] or ""):
        own = list(section)
        at, after = after, after + len(own)
        if AROUND.search(heading):
            continue
        title = heading.split(" › ")[-1]
        name = _named(title, company)
        written = max(_alike(one.casefold(), typed) for one in (name, *_SHORT.findall(title)))
        other = _alike(name, forms[len(typed):])
        # 照别的叫法找到的，整个标题就是它才算：「招银欧洲」是一家子公司，不是在讲海外。
        if not (alike := written or (other if other >= ITS_KIND else _alike(name, _KNOWN_AS.get(typed[-1], ())))):
            continue
        held = telling(own, groups)
        called = [*forms, *(aside.strip("（()）").casefold() for aside in _ASIDE.findall(title))]  # 「（ACN网络）」
        alike, opens = _opening(own, called, alike, held, beside=alike == ONE_SORT or bool(_BESIDE.search(name)))
        rank = bool(written) and alike > LOOSELY, alike, held.score if held else 0.0
        if opens and (best is None or rank > best[0]):
            best = rank, Told(at + opens[0], opens[1], alike, False)
    if best is None or best[0][1] < INLINE:
        return _inline(chunks, groups, typed, company) or (best and best[1])
    return best[1]


def described(chunks: Sequence[Mapping], groups: Groups, company: str) -> Told | None:
    """年报里专讲它的那一节（introducing），从头看是在讲这门生意的。没有的、一上来就报数的，是 None。"""
    own = [number for number, chunk in enumerate(chunks) if not _NOT_IT.search(chunk["heading"] or "")]
    told = introducing([chunks[number] for number in own], groups, company)
    return told._replace(at=own[told.at]) if told and _explains(told.near) else None


def _explains(said: str) -> bool:
    """这一句是在讲这门生意，不是报数的（「直播业务收入为人民币97亿元」「前五大客户占总收入的 6.5%」），不是表里的一行、
    一个表名，也不是讲怎么记账、叫人去别处看的。"""
    if row(said) or not _SENTENCE.search(said) or _ELSEWHERE.search(said):
        return False
    return not (FIGURE.search(said) and (CHANGE.search(said) or _SOLD.search(said)))


def _only_kind(groups: Groups, at: int) -> bool:
    """「物流 业务」里的「业务」不算另一样东西；「创新 业务」「客户 服务」去掉后一半，意思就变了。"""
    kind = _KIND.search("".join(group[1][0] for group in groups[:at + 1]))
    return bool(kind) and len(kind[0]) >= len(groups[at][1][0])


def _named(title: str, company: str) -> str:
    """小标题说的是什么：「京东物流」「我们的物流」都是物流。"""
    return _OURS.sub("", _ASIDE.sub("", title).casefold().removeprefix(company.casefold()))


def _inline(chunks: Sequence[Mapping], groups: Groups, typed: Sequence[str], company: str) -> Told | None:
    """小标题写在一行开头的（「‧ 百度搜索。用户可以通过……」），讲得最实的一处。typed 是读者写的那个词。"""
    best: tuple[float, Told] | None = None
    for at, chunk in enumerate(chunks):
        if AROUND.search(chunk["heading"] or ""):
            continue
        for line in readable.tidy(chunk["body"]):
            if not (title := _INLINE.match(line)) or _alike(_named(title[1], company), typed) < AMONG:
                continue
            said = next((text for unit in readable.units([line]) if unit.start >= title.end()
                         and readable.measure(text := unit.of([line])) >= _SAYS), None)
            held = telling([{**chunk, "body": line}], groups)
            score = held.score if held else 0.0
            if said and (best is None or score > best[0]):
                best = score, Told(at, said, INLINE, False)
    return best[1] if best else None


def _alike(name: str, words: Sequence[str]) -> int:
    """小标题的末一级（去掉了「我们的」）有多像就是 words 里的一样，不是的是 0。"""
    parts = _BESIDE.split(name)
    bare = [_KIND.sub("", part) for part in parts]
    if len(parts) == 1 and (name in words or bare[0] in words):
        return ITSELF if name in words else ITS_KIND
    if len(parts) > 1:
        if len(name) > _TITLE:
            return 0
        # 「有道服务及产品」说的是有道的产品，不是产品；「一般性业务—智能云」说的就是智能云。
        beside = [part for part in parts[1:] if len(parts[0]) <= len(part) + 1 or _DASH.search(name)]
        if any(word in words for word in (parts[0], bare[0], *beside)):
            return AMONG
    return ONE_SORT if any(
        0 < len(one) - len(word) <= _SORT and one.endswith(word) and mentions(one, [word])
        and not _REST.match(one) and not metric.named(one)  # 附注「合同负债」讲的是一个科目，不是负债
        for one in bare for word in words if len(word) > 1 or word == "云") else 0  # 「酬金」不是金


def _opening(
    own: Sequence[Mapping], forms: Sequence[str], alike: int, held: Told | None, *, beside: bool,
) -> tuple[int, tuple[int, str] | None]:
    """这一节从哪一句看起（第几段、哪一句），和它有多像。

    beside：小标题里还并列着别的（「客户及供应商」），从讲它的那一句看起。只说前五大占几成的，有别的一节就不用它。头一屏
    没写到它的也是：京东的「履约」一节通篇讲仓库，不提这个词；泡泡玛特图上的「会员」当成了小标题，底下讲的是别的。
    """
    lines = readable.tidy(own[0]["body"])
    starts = {(number, start) for number, line in enumerate(lines) for start, _end in readable.sentences(line)}
    said = [(text, (unit.line, unit.start) in starts) for unit in readable.units(lines)
            if readable.measure(text := unit.of(lines)) >= _SAYS]
    while said and _MIDWAY.match(said[0][0]):
        said.pop(0)
    texts = [text for text, _start in said]
    names_it = next((number for number, text in enumerate(texts) if mentions(text.casefold(), forms)), None)
    if names_it is not None and readable.measure("".join(texts[:names_it])) <= readable.SHOWN:
        first = next((number for number in range(names_it, 0, -1) if said[number][1]), 0) if beside else 0
        return LOOSELY if _TOP_FIVE.search(texts[names_it if beside else 0]) else alike, (0, texts[first])
    if alike < ITS_KIND or not said:
        return 0, None
    return LOOSELY, (held.at, held.near) if held and held.score >= TOLD else (0, texts[0])
