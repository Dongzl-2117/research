"""问有息负债、「欠了多少钱」：摆合并资产负债表上的借款、债券几行，欠在哪几处、各多少。

公司自己很少写「有息负债」。原来照几种叫法找一行，A 股十来家一行都找不到（表上写的是短期借款、应付债券），找到的也只有
一行：携程摆的是长期债务 6,700 万元，短期的 306 亿没摆，看着像没欠钱。只摆原数，不替公司加总：租赁算不算进去各家不一样。
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence

from researchlib.filings import Row, ledger, metric, row
from researchlib.filings.accounts import item
from researchlib.filings.ledger import Line
from researchlib.filings.topic import TOLD, Groups, Told

# 行名从头到尾都是这几个字才算：「借款利息」「可流通债券」「其他非流动负债」「贷款和垫款」不是欠的这笔钱。
_WORDS = (
    "应付|向中央银行|计息|有息|附息|银行|其他|超?短期|长期|中期|关联方|[有无](?:抵押|担保)|优先|可(?:转换|交换)"
    "|公司|企业|美元|人民币|及|和|、|的")
_PART = r"(?:[，－\s]*(?:的?(?:即期|非?流动|短期|长期|一年内到期)(?:部分)?|净额))?"
_OWED = re.compile(
    rf"(?:其中：)?(?:(?:{_WORDS})*+(?:借款|借贷|债务|债券|债权证|融资券|(?<=[期行方])贷款|(?<=[业先保押换期])票据))++{_PART}"
    r"|短期(?:负债|债务)及长期(?:负债|债务)的(?:即期|流动)部分")
_IN_ENGLISH = re.compile(
    r"\b(?:bank loans?|loans? and notes payable|(?<!accounts and )notes payable|bonds?(?: payable)?|borrowings?"
    r"|debentures?|commercial paper|(?:long|short)-term debt|long-term liabilities - current portion)\b", re.I)
_ANOTHER = re.compile(r"receivable|securities|\bleases?\b|investments?\b|应收|投资|资产", re.I)
# 一年里要还的长期借款、债券和租赁，A 股合成一行。
_DUE = re.compile("一年内到期的非流动负债")
# 「应付票据」多半是开给供应商的承兑汇票，不付利息。非流动负债里也有它的（腾讯、美团、百度），是发出去的债券。
_NOTES = re.compile(rf"应付票据{_PART}")
_LEASES = re.compile(r"租赁负债|\blease (?:liabilit|obligation)", re.I)
# 银行欠的主要是存款，只摆它发的债券，差出几十倍。
_BANK = re.compile(r"客户存款|deposits", re.I)
_BANKED = re.compile(
    r"客户存款|同业和?及?其他金融机构存[放入]款项|拆入资金|卖出回购金融资产款|deposits|federal funds purchased.*", re.I)


def asked(groups: Groups) -> bool:
    """只问了欠多少钱：「有息负债」「债务」「借款」。"""
    return len(groups) == 1 and metric.DEBT[0] in groups[0][1]


def rows(chunks: Sequence[Mapping]) -> list[Line]:
    """合并资产负债表上欠的钱那几行，照表里的先后。一分钱没借的（贵州茅台、李宁），只有租赁和一年内到期的。"""
    sheet = [(item(line.text), line) for line in ledger.on_sheet(chunks) if much(line.cells)]
    notes = [name for name, _line in sheet if _NOTES.fullmatch(name)]
    bonds = len(notes) > 1
    bank = of_a_bank(sheet)

    def owed(name: str, line: Line) -> bool:
        return bool(
            _OWED.fullmatch(name) or bonds and _NOTES.fullmatch(name) or bank and _BANKED.fullmatch(name)
            or _IN_ENGLISH.search(line.cells.label) and not _ANOTHER.search(line.cells.label))

    found = [line for name, line in sheet if owed(name, line)]
    others = _DUE if found else re.compile(f"{_DUE.pattern}|{_LEASES.pattern}", re.I)
    return [line for name, line in sheet if line in found or others.search(name) and "资产" not in name]


def of_a_bank(sheet: Iterable[tuple[str, Line]]) -> bool:
    return any(_BANK.fullmatch(name) for name, _line in sheet)


def much(cells: Row) -> bool:
    """两期都是空的（「向中央银行借款：-；-」）不算欠了。"""
    return any(re.search(r"[1-9]", value) for value in cells.values)


def _itself(chunk: Mapping, said: Told) -> bool:
    """公司自己加了总的，或者在讲资金的那一节列了一张表、几样都在的（腾讯「现金及债务状况」）。"""
    if said.score < TOLD:  # 立讯精密「变动说明」那张表里也有短期借款、长期借款两行，讲的是为什么变
        return False
    if metric.ALL_DEBT.search(said.near):
        return re.search(r"\d", said.near) is not None
    cells = [cell for cell in map(row, chunk["body"].split("\n")) if cell and cell.values]
    listed = {cell.label for cell in cells if _OWED.fullmatch(cell.label) or _NOTES.fullmatch(cell.label)}
    return len(listed) > 1 and not ledger.SHEET.search(chunk["heading"] or "")


def instead(chunks: Sequence[Mapping], said: Told | None, *, why: bool) -> Told | None:
    """最像在讲有息负债的那一句是 said，换成资产负债表上的几行；公司自己加了总、列了表的，没有这张表的，是 None。
    问为什么变的，后面接着讲原因的那一句。"""
    if said and _itself(chunks[said.at], said) or not (found := rows(chunks)):
        return None
    first, *rest = ((line.at, line.text) for line in found)
    because = ((said.at, said.near),) if why and said and said.explained else ()
    return Told(*first, TOLD, bool(because), (*rest, *because))
