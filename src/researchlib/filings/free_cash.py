"""问自由现金流，公司自己没报的：摆算它用的两样，经营活动进来多少、买设备盖厂房花掉多少。

不替公司算。各家报的自由现金流扣的不一样：腾讯扣媒体内容和租赁，亚马逊不扣租赁。62 家里 48 家没报（12-24 数的）。
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence

from researchlib.filings import ledger, metric, row
from researchlib.filings.topic import TOLD, Groups, Told, telling

_CAME, _SPENT = ([(1.0, forms)] for _name, forms in metric.asked("经营现金流 资本开支"))
# 说了花掉多少：「资本开支约为人民币36亿元」「部分被购买物业、设备及无形资产人民币29亿元所抵销」。
# 「部分被资本支出及若干其他投资所抵销」没说。
_HOW_MUCH = re.compile(rf"(?:{'|'.join(map(re.escape, _SPENT[0][1]))})[^，。；：\d]{{0,16}}\d", re.I)


def asked(groups: Groups) -> bool:
    """只问了自由现金流。"""
    return len(groups) == 1 and groups[0][1][0] == "自由现金流"


def instead(chunks: Sequence[Mapping], *, longer: bool, why: bool) -> Told | None:
    """一份财报里的这两样。chunks 是它的各段，按先后。先拿现金流量表上的两行；业绩公告里没有这张表的，拿讲这两样的两句，
    只讲了经营活动现金流的，more 是空的。问为什么变的，后面接着讲原因的那几句。"""
    lines = [(line.at, line.text) for line in ledger.behind_free_cash(chunks)]
    if lines and not why:
        return Told(*lines[0], TOLD, False, tuple(lines[1:]))
    came, spent = (telling(chunks, groups, longer=longer, why=why) for groups in (_CAME, _SPENT))
    if lines:
        said = tuple((told.at, told.near) for told in (came, spent) if told and told.explained)
        return Told(*lines[0], TOLD, bool(said), (*lines[1:], *said))
    if came is None:
        return None
    much = spent and (row(spent.near) or _HOW_MUCH.search(spent.near))
    return came._replace(more=((spent.at, spent.near),) if much else ())
