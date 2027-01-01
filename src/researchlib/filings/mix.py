"""收入从哪几块业务来：财报里按业务分的收入那几行。

「腾讯财报 收入构成」「英伟达年报 各业务收入占比」照字面找不到：表上写的是「增值服务」「Data Center」。问「怎么赚钱」，
公司只说了做什么、没说钱从哪来的（62 家里有二十来家），缺的也是它。哪几行加起来正好是收入，split 已经认好、存在
filing_ledger 里，公司页「钱从哪几块业务来」摆的就是它；这里照着到原文里把那几行找出来，一个字不改。

纯文字，不连库、不调模型。
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence

from researchlib.filings import Row, accounts, row
from researchlib.filings.ledger import digits
from researchlib.filings.split import CLOSE, Part, Split, bare

_PIECE = r"(?:业务|板块|产品线?|分部|部门|品类)"
_ASKED = re.compile(
    r"(?:收入|营收|营业额|销售额?|业务)的?(?:构成|结构|组成|拆分|分拆|分布|明细|来源)"
    # 「苹果收入占比」问的是各块占几成，「苹果服务收入占比」不是。「Meta 其他业务收入」，看它一共有哪几块。
    r"|(?<![^\W的])(?:(?:业务)?(?:收入|营收|销售额?)的?(?:占比|比[重例])|其[他它余]的?业务的?(?:收入|营收|销售额?))"
    rf"|(?:各|每|分|不同|哪|几)[个些几大]*[块项条]?{_PIECE}(?:的|线|板块|分部)*(?:收入|营收|销售额?|占)"
    rf"|哪[个些几大]*[块项条]?{_PIECE}的?最?(?:赚钱|挣钱|大|重要)|靠(?:哪|什么)[些个]*[块项]?业务"
    r"|分部的?(?:收入|营收|业绩)"
    r"|(?:收入|营收|钱)(?:主要)?(?:都?是?从哪[里儿]?来?|来自(?:哪[里儿些]*|什么)?|靠(?:什么|哪[些个]?))"
    r"|(?:收入|营收)(?:都|主要)*(?:有|包括|分为|分成)(?:哪|什么|几)[些几大]*[块项条种类]?(?:来源|部分|方面)?(?![^\W呢啊呀的])"
    r"|(?:都|还|一共|总共)*有(?:哪|什么|几)[些几大]*[个块项条种类]?(?:别的|其[他它余])?的?(?:收入|营收)(?:来源)?(?![^\W呢啊呀的])"
    r"|\b(?:revenue|sales) (?:mix|breakdown|by (?:segment|business|product))\b|\bsegment (?:revenue|breakdown)\b", re.I)
# 去掉问法以后还剩这些的，没有问别的。
_FILLER = re.compile(
    r"(?:占比|比例|百分比|收入|营收|业务|多少|情况|如何|怎么样|怎样|什么|哪些|分别|主要|目前|现在|最近|最新|最[高大多]|各[个项]?"
    r"|[是的有占呢吗和都几成]|\W|_)+")
_ALL = re.compile(r"合计|总[计额收]|小计|\btotal\b|consolidated", re.I)
_SCALES = (1.0, 1e3, 1e4, 1e6, 1e8, 1e9)
MOST = 6  # 最多摆几块，和公司页一样
# 占不到这么多（%）的不列；有两块占到 WORTH（%）以上的，才说得出钱从哪来。
_LEAST, _WORTH = 1, 2.5


def mentioned(text: str) -> bool:
    return _ASKED.search(text) is not None


def besides(text: str) -> str:
    """去掉这个问法，还问了什么（「云业务收入构成」还问了云），和 text 一样长，别的字换成空格。"""
    for said in (_ASKED, _FILLER):
        text = said.sub(lambda match: " " * len(match[0]), text)
    return text


def tells(split: Split | None, *, asked: bool = False) -> bool:
    """这样分说得出东西：有两块以上够大。汾酒的半年报只写「酒类销售」占 99%。asked：问的就是有哪几块，小的一块也要看：
    Meta 广告以外的占 2%。"""
    least = _LEAST if asked else _WORTH
    return split is not None and sum(part.value >= split.whole * least / 100 for part in split.parts) > 1


def told(chunks: Sequence[Mapping], split: Split) -> list[tuple[int, str]]:
    """split 的各块在 chunks（一份财报的各段）里是哪几行：（第几段, 那一行）。大的几块，照原来的先后，写着合计的接在
    后面；有一块找不到的是空的。"""
    enough = [part for part in split.parts if part.value >= split.whole * _LEAST / 100]
    found: set[tuple[int, int]] = set()
    for part in sorted(enough, key=lambda one: -one.value)[:MOST]:
        chunk = chunks[part.at]
        lines = enumerate(chunk["body"].split("\n"))
        if (at := next((at for at, line in lines if _holds(line, part, chunk["heading"] or "")), None)) is None:
            return []
        found.add((part.at, at))
    if len(found) > 1:  # 各块写在一行里的（海尔、美团），合计也在那一行
        last, end = max(found)
        found |= {(last, at) for at, line in enumerate(chunks[last]["body"].split("\n"))
                  if at > end and _adds(row(line), split.whole)}
    return [(at, chunks[at]["body"].split("\n")[line]) for at, line in sorted(found)]


def _holds(line: str, part: Part, heading: str) -> bool:
    """这一行写着这一块的收入：行名是它，或者列名是它；一块写一节的（沃尔玛），是标题写着它的那一节里的收入。"""
    cells = row(line)
    if cells is None or not cells.values:
        return False
    named = bare(cells.label) == part.name or any(bare(name).endswith(part.name) for name in cells.names)
    return _writes(cells, part.value) and (
        named or part.name in heading and "收入" in accounts.kinds(line)
        # 列名里中文字之间的空格去掉过（split._wide）。
        or any(part.name in name.replace(" ", "") for name in cells.names))


def _adds(cells: Row | None, whole: float) -> bool:
    return cells is not None and _ALL.search(cells.label) is not None and _writes(cells, whole)


def _writes(cells: Row, value: float) -> bool:
    """这一行里有这个数，不管写的是千元还是百万元。"""
    numbers = [abs(number) for text in cells.values if (number := digits(text))]
    return any(abs(number * scale / value - 1) <= CLOSE for number in numbers for scale in _SCALES)
