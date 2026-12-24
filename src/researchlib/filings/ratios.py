"""问净利率、经营利润率、资产负债率，公司自己没报的：摆算它用的两行，不替公司算。

美股、A 股很少写这几个数，写的是收入多少、净利润多少。12-24 拿 62 家各搜一遍，一大半什么都摆不出来。
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence

from researchlib.filings import accounts, ledger, metric, results, row
from researchlib.filings.topic import TOLD, Groups, Told, telling

# 收入下面接着摆哪一行（accounts.kinds）。负债率的两行在资产负债表上。
_BEHIND = {"净利率": "利润", "经营利润率": "经营利润"}
_OWED = "资产负债率"
_NAMES = {ratio: metric.names(ratio) for ratio in (*_BEHIND, _OWED)}
# 写着它是多少：「净利率为11.9%」「资产负债率（%）：本报告期末 66.06」，安踏的表「净溢利率：2025年 （百分比） 19.5」。
_TOLD = {ratio: re.compile(
    rf"(?:{'|'.join(map(re.escape, names))})"
    r"(?:\s?[（(][%％]|[^。；;\n]{0,60}?(?:\d[\d.]*+\s?[)）]?[%％]|[（(]百分比[)）]\s?\d))", re.I)
    for ratio, names in _NAMES.items()}
_ASSETS = re.compile(r"资产(?:总[计额值]|合计)|总资产|total assets", re.I)
# 美股一半的资产负债表不写负债合计，写的是股东权益合计。
_CLAIMS = (
    re.compile(r"负债(?:总[计额值]|合计)|总负债|total liabilities", re.I),
    re.compile(r"(?:股东|所有者)?权益(?:总[计额值]|合计)|total (?:(?:stock|share)(?:hold|own)ers['’] )?equity", re.I))


def asked(groups: Groups) -> str:
    """只问了这几样里的一样，是哪一样；问的是别的，是空的。"""
    name = groups[0][1][0] if len(groups) == 1 else ""
    return next((ratio for ratio, names in _NAMES.items() if name in names), "")


def told(ratio: str, said: str) -> bool:
    """这几句写着它是多少。「经营利润率的提升主要得益于……」没写。"""
    return _TOLD[ratio].search(said) is not None


def instead(chunks: Sequence[Mapping], ratio: str, *, longer: bool, why: bool) -> Told | None:
    """一份财报里算它用的两行，照表里的先后。缺一行的是 None。问为什么变的，后面接着讲利润为什么变的那几句。"""
    lines = _on_sheet(chunks) if ratio == _OWED else _on_income(chunks, _BEHIND[ratio])
    if len(lines) < 2:
        return None
    said = _why(chunks, ratio, longer) if why else None
    because = ((said.at, said.near), *said.more) if said and said.explained else ()
    return Told(*lines[0], TOLD, bool(because), (*lines[1:], *because))


def _why(chunks: Sequence[Mapping], ratio: str, longer: bool) -> Told | None:
    if ratio == "净利率":
        return results.telling(chunks, results.names([(1.0, ["净利润"])]), longer=longer, why=True)
    forms = metric.names("经营利润" if ratio == "经营利润率" else "总负债")
    return telling(chunks, [(1.0, forms)], longer=longer, why=True)


def _on_sheet(chunks: Sequence[Mapping]) -> list[tuple[int, str]]:
    """合并资产负债表上的资产总计、负债合计；没写负债合计的，拿股东权益合计。"""
    sheet = [(accounts.item(line.text), (line.at, line.text)) for line in ledger.on_sheet(chunks)]
    assets, *claims = (
        [line for name, line in sheet if wanted.fullmatch(name)] for wanted in (_ASSETS, *_CLAIMS))
    owed = next(filter(None, claims), [])
    return [assets[0], owed[0]] if assets and owed else []


def _on_income(chunks: Sequence[Mapping], wanted: str) -> list[tuple[int, str]]:
    """收入和 wanted 这一行。先看摘要（腾讯的利润表，收入合计那一行没有名字），摘要里不全的看利润表。"""
    run = accounts.statement(list(chunks))
    booked = [(at, line) for at, chunk in enumerate(chunks) if any(chunk is one for one in run)
              for line in chunk["body"].split("\n")]
    summed = ([(at, line) for at in report.at for line in chunks[at]["body"].split("\n") if line in report.lines]
              for report in accounts.figures(chunks))
    return next(filter(None, (_pair(lines, wanted) for lines in (*summed, booked))), [])


def _pair(lines: Iterable[tuple[int, str]], wanted: str) -> list[tuple[int, str]]:
    """收入有好几行的（商品的、会员费的、合计的），要最大的。"""
    sales: list[tuple[float, tuple[int, str]]] = []
    earned: tuple[int, str] | None = None
    for at, line in lines:
        kinds = accounts.kinds(line) if (cells := row(line)) and cells.values else frozenset()
        if "收入" in kinds:
            sales.append((ledger.number(cells.values[0]) or 0.0, (at, line)))
        if wanted in kinds and earned is None:
            earned = at, line
    return [max(sales)[1], earned] if sales and earned else []
