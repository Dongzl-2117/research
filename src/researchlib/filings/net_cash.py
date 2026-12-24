"""问净现金，公司自己没报的：摆手上有多少、借了多少，不替公司算。

62 家里只有腾讯、网易、安踏自己报净现金。各家算法还不一样：受限制的现金、长期存款、理财、租赁算不算进去，都没有一定。
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence

from researchlib.filings import debts, ledger, metric
from researchlib.filings.accounts import item
from researchlib.filings.topic import TOLD, Groups, Told, telling

NAME = "净现金"
# 资产负债表上能马上拿来还钱的几行。受限制的、押出去的拿不出来；「长期投资」多半是别家公司的股份。
_CASH = r"(?:现金(?:等价物)?|等同现金项目|银行(?:结余|存款)|短期投资)"
_HELD = re.compile(
    rf"货币资金|拆出资金|交易性金融资产|买入返售金融资产|{_CASH}(?:[及和、，]*(?:{_CASH}|受限制现金|合计))*+"
    r"|(?!.*(?:受限|[质抵]押)).*存款.*|(?!.*(?:长期|股权)).*短期(?:理财)?投资.*|可流通债券|(?:长期)?有价证券"
    r"|(?:cash|short-term investments|marketable (?:debt )?securities)\b.*", re.I)
# 公司自己把现金和存款、理财加在一起了：「现金储备」「现金状况」，或者数字前面就写着几样。
_SUMMED = re.compile("现金(?:储备|状况|头寸|及投资总额)|在手现金|资金总额")
_MORE_THAN_CASH = re.compile("投资|理财|存款|有价证券|securities|investments", re.I)
_DATE = re.compile(r"20\d\d\s?年(?:\s?\d+\s?月)?(?:\s?\d+\s?日)?|[A-Z][a-z]+ \d{1,2}, 20\d\d")


def asked(groups: Groups) -> bool:
    """只问了净现金。"""
    return len(groups) == 1 and NAME in groups[0][1]


def instead(chunks: Sequence[Mapping], *, longer: bool) -> Told | None:
    """一份财报里手上有多少、借了多少。没有资产负债表的（台积电的季度业绩）、银行，是 None。"""
    sheet = [(item(line.text), line) for line in ledger.on_sheet(chunks)]
    if not sheet or debts.of_a_bank(sheet):
        return None
    said = telling(chunks, [(1.0, metric.names("现金储备"))], longer=longer)
    held = [(said.at, said.near)] if said and said.score >= TOLD and _added_up(said.near) else []
    for name, line in [] if held else sheet:
        if ledger.ALL_ASSETS.fullmatch(name):  # 往下是负债：「吸收存款」不是手上的钱
            break
        if _HELD.fullmatch(name) and debts.much(line.cells):
            held.append((line.at, line.text))
    if not held:
        return None
    first, *rest = (*held, *((line.at, line.text) for line in debts.rows(chunks)))
    return Told(*first, TOLD, False, tuple(rest))


def _added_up(said: str) -> bool:
    """这一句说的是不是连存款、理财一共多少。「现金及现金等价物降至 124 亿元，主要因为购买理财」只是现金。"""
    if _SUMMED.search(said):
        return True
    before = re.split(r"\d", _DATE.sub("", said), maxsplit=1)
    return len(before) > 1 and _MORE_THAN_CASH.search(before[0]) is not None
