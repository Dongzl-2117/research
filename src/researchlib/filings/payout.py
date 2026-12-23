"""分给股东多少（「茅台财报 分红」「腾讯年报 每股派息」）：要的是每股派几元、一共派了多少，没派的写着没派。

财报里写着股利的多半不是这个：资产负债表的应收股利、应付股利，收到别人派的，子公司分给少数股东的，A 股「现金分红政策是否
合规」那张表。12-24 拿 62 家公司各问一遍「分红」，A 股先摆出来的多半是应收股利。
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from researchlib.filings import Row

NAMES = (
    "分红", "派息", "股息", "股利", "现金红利", "现金分红", "分红派息", "每股分红", "每股派息", "每股股息", "每股股利",
    "dividend",
)

_NAMED = re.compile("分红|派息|股息|股利|现金红利|dividends?", re.I)
_GLOSS = re.compile("〔[^〕]*+〕")
_CLAUSE = re.compile(r"[，。；：,;•·]|\.\s")
_SENTENCE = re.compile(r"。|\.\s")
# 别人派给它的、派给别人的、欠着还没付的。英文的写在后面：「dividend income」「dividends to noncontrolling interest
# holders」。
_OTHERS = re.compile(
    "应[收付]|未付|收[到取]|已收|取得|所得|来自|联营|合营|少数股东|非控|附属公司|子公司|永续|优先股|保单|奖励计划|未被?领取"
    r"|\b(?:unclaimed|net of|preferred stock|interest(?:,| and)|subsidiaries|tax on(?: the)?(?: cash)?)\s", re.I)
_OTHERS_AFTER = re.compile(
    r"的?(?:收入|投资收益|扣缴|预提)|,? (?:and (?:other )?\w+ )?(?:income|payable|receivable|received|yields?)\b"
    r"|(?: declared)? (?:and|but) not\b"
    r"|(?:[^.;]|\.(?=\d)){0,100}?\b(?:preferred stock|non-?controlling|by (?:our|its) subsidiaries)\b", re.I)
# 表里这一行：一项规定、一个比例、回购股份算进去的，利息也在里面的（A 股现金流量表「分配股利、利润或偿付利息支付的
# 现金」）。
_NOT_PAID = re.compile(r"是否|应当|政策|占|比[例率]|回购|扣缴|预提|递延|收入|收益|投资(?!者)|偿付利息")
# 一串原因里带到的：「减少 329 亿元，主要是由于自由现金流净流出 791 亿元，股息支付的现金支出 166 亿元」。
_REASON = re.compile(
    r"由于|主因|主要(?:反映|包括)|部分被|\b(?:due to|driven by|offset by|attributable to|resulting from)\b", re.I)
_EACH = re.compile(r"每(?:\d{1,2}|十)?股|\bper (?:[a-z]+ ){0,3}share", re.I)
_A_SHARE = re.compile(
    r"每(?:\d{1,2}|十)?股[^。；，\d]{0,30}?\d[\d.,]*+\s?(?:[港美欧日]?元|分|港仙)"
    r"|[$€¥]\s?\d[\d.]*+\sper (?:[a-z]+ ){0,3}share|per (?:[a-z]+ ){0,3}share[^.;$€¥]{0,30}[$€¥]\s?\d", re.I)
_IN_ALL = re.compile(
    r"(?:分红|派息|股息|股利|红利)[^。；\d]{0,24}\d[\d.,]*+\s?(?:[百千]?万|亿|千元|百万元|元)"
    r"|dividend[^.;$€¥]{0,60}[$€¥]\s?\d|[$€¥]\s?\d[\d.,]*+ (?:[mb]illion )?(?:in|of) (?:\w+ ){0,2}dividend", re.I)
# 「董事会不建议派发中期股息」「并未派付或宣派任何股息」「have never declared or paid any cash dividends」：这也是答案。
_NONE = re.compile(
    r"(?:不(?:会|再|拟|宜|进行|建议|派|分|宣)|未(?:有|曾|派|宣|建议|进行)|[概并][无未不]|没有|暂不)"
    r"[^，。；]{0,40}?(?:派[发付息现]|宣派|分派|分红|股息|股利)(?!率|比|政策)"
    r"|\b(?:never|not|no)\b(?![^.;]{0,60}\btax)[^.;]{0,60}?\bdividend", re.I)
_DECIDED = re.compile(
    r"宣[布派]|批准|通过|派[付发]|建议|采纳|决议|计划|\b(?:declare|approve|announce|initiat|polic)", re.I)


def instead(asked: Sequence[tuple[float, Sequence[str]]]) -> Sequence[tuple[float, Sequence[str]]]:
    """问的是派息率（只问了它），改成问派了多少：自己写出派息率的不多。问的不是它，是空的。"""
    return [(weight, NAMES) for weight, forms in asked if "派息率" in forms] if len(asked) == 1 else []


def worth(line: str, starts: int, start: int, end: int, cells: Row | None) -> float | None:
    """line[start:end] 这几句有多像在说分给股东多少（starts 是这句话开头，cells 是表里的一行拆开的几格）。写着股息、
    说的不是这个的，是 None。

    报了每股派几元的最像。只说一共派了多少的、写明没有派的低一截（不到 topic.TOLD），再往前几份找报了每股几元的。
    """
    if cells:
        return _row(cells)
    if all(_others(line, starts, named) for named in _NAMED.finditer(line, start, end)):
        return None
    said = _GLOSS.sub("", line[start:end])
    in_all = _IN_ALL.search(said) is not None
    if _A_SHARE.search(said):
        return 0.43 + 0.02 * in_all
    if in_all or _NONE.search(said):
        return 0.2
    return 0.0 if _DECIDED.search(said) else None


def _row(cells: Row) -> float | None:
    label = cells.label
    if not cells.values or _NOT_PAID.search(label) or any(_others(label, 0, one) for one in _NAMED.finditer(label)):
        return None
    if any(_EACH.search(name) and _NAMED.search(name) for name in (label, *cells.names)):
        # A 股那张表写的是这一次派多少，文字里常常先讲上一次的。没派的写着「否 0」。
        paid = re.search("[1-9]", "".join(cells.values))
        return (0.47 if label.startswith("每10股") else 0.42) if paid else 0.18
    return None if _NAMED.search(label) is None else 0.1 if "累计" in label else 0.2


def _others(line: str, starts: int, named: re.Match) -> bool:
    """写着股息，说的不是分给它自己股东的，或者只拿它解释别的数。starts 是这句话开头。"""
    at, to = named.span()
    before = _SENTENCE.split(line[starts:at])[-1]
    return (
        _OTHERS.search(_CLAUSE.split(before)[-1][-24:]) is not None or _REASON.search(before) is not None
        or _OTHERS_AFTER.match(_GLOSS.sub("", line[to:to + 140])) is not None)
