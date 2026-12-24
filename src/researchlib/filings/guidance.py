"""公司自己说下一期会是多少：「台积电财报 下季度指引」「小鹏财报 展望」。

业绩公告里一样一行，写成一个范围：「汽车交付量将介乎169,000至174,000辆」「total net sales between €14.2 billion
and €15.2 billion」。照「展望」两个字找，找到的多半是讲大势的一句，几样也只摆得出一样。腾讯、苹果的财报里没有这几行。
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from itertools import groupby

from researchlib.filings.topic import TOLD, Groups, Told, mentions

_ASKED = "展望"  # 「指引」在 plain 里换成了它：港股公告里的「指引」是联交所、会计师公会的指引
_HEADED = re.compile(r"(?:业务|业绩)展望|\b(?:guidance|outlook)\b", re.I)  # 「业务回顾及展望」讲的是这一期
_WHAT = re.compile(
    r"收入|营收|营业额|交付|出货|毛利率|利润率"
    r"|\b(?:revenues?|net sales|margin|operating income|deliveries|shipments)\b", re.I)
_SAYS = re.compile(r"预[计期]|介乎|\bexpect(?!ation)", re.I)
_NUMBER = r"(?!(?:19|20)\d\d\s?年)\d"
# 到下一个数为止，隔着单位和括号里换算的钱：「人民币317亿元（47亿美元）至人民币331亿元」。「由…增至…」不是范围。
_TO = rf"[^，。；;:：]{{0,30}}?(?:(?<![增升降少加])[至到]|[~–-]|\b(?:and|to)\b)[^，。；;:：\d]{{0,8}}{_NUMBER}"
_RANGE = re.compile(rf"{_NUMBER}{_TO}")
# 前面单写一行是哪一期的：「于2026年第四季度，本公司预计：」。
_AHEAD = re.compile(r"(?:预[计期](?:如下)?|\bexpects?\b.*\bas follows)\s*[:：]\s*$", re.I)
# 一句说完的：「公司预计净营业收入同比增长将放缓至约3%–8%」「expects Q4 2026 total net sales between … and …」。
_WHOLE = re.compile(
    rf"(?:预[计期]|介乎)[^，。；]{{0,40}}?{_NUMBER}{_TO}"
    rf"|\bexpect\w*+[^;]{{0,120}}?\bbetween\b[^;\d]{{0,8}}\d{_TO}", re.I)
_OTHERS = re.compile("根据")  # 「根据弗若斯特沙利文预测……」是别人说的，说的是整个行业
_LONG = 700  # 比这更长的一段是在讲大势，或者免责的话


def asked(groups: Groups) -> bool:
    return any(forms[0] == _ASKED for _weight, forms in groups)


def told(chunks: Sequence[Mapping], groups: Groups) -> Told | None:
    """说得最全的那一节，一行一行都摆上。还问了哪一样的（「交付指引」），得有它。"""
    others = [forms for _weight, forms in groups if forms[0] != _ASKED]
    best: list[tuple[int, str]] = []
    for heading, section in groupby(range(len(chunks)), key=lambda at: chunks[at]["heading"] or ""):
        headed = _HEADED.search(heading) is not None
        lines = [(at, line) for at in section for line in _lines(chunks[at]["body"], headed)]
        said = "\n".join(line for _at, line in lines).casefold()
        if len(lines) > len(best) and all(mentions(said, forms) for forms in others):
            best = lines
    return Told(*best[0], TOLD, False, tuple(best)) if best else None


def _lines(body: str, headed: bool) -> list[str]:
    """一段里说下一期多少的几行，前面单写着是哪一期的那一行也带上。headed：这一节的标题就是展望。"""
    before, found = "", []
    for line in body.split("\n"):
        if _AHEAD.search(line):
            before = line
        elif len(line) > _LONG or _OTHERS.search(line):
            continue
        elif _WHAT.search(line) and (_RANGE if before else _WHOLE).search(line) or headed and _SAYS.search(
                line) and re.search(r"\d[\d.,]*+\s?(?:%|percent|[mb]illion|[万亿])", line):
            found.append(line)
    return [before, *found] if before and found else found
