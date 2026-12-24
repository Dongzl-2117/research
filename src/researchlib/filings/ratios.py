"""问净利率、周转天数、净资产收益率、流动比率这些，公司自己没报的：摆算它用的几行，不替公司算。

美股、A 股很少写这几个数，写的是收入多少、净利润多少、手上有多少存货。12-24 拿 62 家各搜一遍，一大半什么都摆不出来。
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from researchlib.filings import accounts, ledger, metric, results, row
from researchlib.filings.topic import TOLD, Groups, Told, telling


@dataclass(frozen=True)
class _Made:
    """一个比率拿哪几行算。booked 是利润表上的（accounts.kinds 的叫法），held 是资产负债表上的（_ON_SHEET），
    spare 是其中有的公司没有、少了也算得出的。because：问它为什么变，看哪个指标为什么变，空的是看不出来。"""

    booked: tuple[str, ...] = ()
    held: tuple[str, ...] = ()
    because: str = ""
    spare: str = ""


_MADE = {
    "净利率": _Made(("收入", "利润"), because="净利润"),
    "经营利润率": _Made(("收入", "经营利润"), because="经营利润"),
    "有效税率": _Made(("税前利润", "税"), because="所得税"),
    "净资产收益率": _Made(("利润",), ("股东权益",), "净利润"),
    "总资产收益率": _Made(("利润",), ("资产合计",), "净利润"),
    "总资产周转率": _Made(("收入",), ("资产合计",)),
    "存货周转天数": _Made(("成本",), ("存货",), "存货"),
    "应收账款周转天数": _Made(("收入",), ("应收账款",), "应收账款"),
    "应付账款周转天数": _Made(("成本",), ("应付账款",), "应付账款"),
    "资产负债率": _Made(held=("资产合计", "欠的"), because="总负债"),
    "流动比率": _Made(held=("流动资产合计", "流动负债合计")),
    "速动比率": _Made(held=("流动资产合计", "存货", "流动负债合计"), spare="存货"),
    "权益乘数": _Made(held=("资产合计", "股东权益")),
    "营运资金": _Made(held=("流动资产合计", "流动负债合计")),
    "现金转换周期": _Made(("收入", "成本"), ("应收账款", "存货", "应付账款"), spare="存货"),
}
_NAMES = {ratio: metric.names(ratio) for ratio in _MADE}
# 写着它是多少：「净利率为11.9%」「资产负债率（%）：本报告期末 66.06」，安踏的表「净溢利率：2025年 （百分比） 19.5」。
_PERCENT = r"(?:\s?[（(][%％]|[^。；;\n]{0,60}?(?:\d[\d.]*+\s?[)）]?[%％]|[（(]百分比[)）]\s?\d))"
# 周转几天、几次，流动资产是流动负债的几倍，常常只有一个数。年月日不是。
_PLAIN = r"[^。；;\n]{0,60}?(?<![\d.,月])\d{1,3}(?:\.\d+)?+(?!\s?[年月季个\d.,])"
# 营运资金是一笔钱。现金流量表上的「营运资金变动」「changes in working capital」记的是它变了多少。
_MONEY = r"(?!的?变|[^。；;\n]{0,12}?(?:需[求要]|管理|前))[^。；;\n]{0,60}?(?:\d,\d{3}|\d\s?(?:[百千万亿]|[mb]illion))"
_TOLD = {
    ratio: re.compile(rf"(?<!in )(?:{'|'.join(map(re.escape, _NAMES[ratio]))}){said}", re.I)
    for ratios, said in {
        "营运资金": _MONEY,
        "存货周转天数 应收账款周转天数 应付账款周转天数 总资产周转率 现金转换周期 流动比率 速动比率 权益乘数": _PLAIN,
        "净利率 经营利润率 有效税率 净资产收益率 总资产收益率 资产负债率": _PERCENT,
    }.items() for ratio in ratios.split()}
# 资产负债表上各行的写法，前面的先要。美股一半的不写负债合计，写的是股东权益合计。
_TOTAL = r"(?:总[计额值]|合计)"
_NET = r"(?:净额|[，,]\s?(?:净[额值]|net)\b.*)?"
_TRADE = r"(?:贸易)?{0}(?:贸易)?(?:[账帐]款|款项)(?:及(?:{0})?票据)?"
_EQUITY = r"(?:股东|所有者|股本)?权益"
_ON_SHEET = {
    kind: tuple(re.compile(name, re.I) for name in names) for kind, names in {
        "资产合计": (ledger.ALL_ASSETS.pattern,),
        "欠的": (rf"负债{_TOTAL}|总负债|total liabilities",
                 rf"{_EQUITY}{_TOTAL}|total (?:(?:stock|share)(?:hold|own)ers['’] )?equity"),
        "流动资产合计": (rf"流动资产{_TOTAL}|总流动资产|total current assets",),
        "流动负债合计": (rf"流动负债{_TOTAL}|总流动负债|total current liabilities",),
        "存货": (rf"存货{_NET}|inventor(?:y|ies)",),
        "应收账款": (rf"{_TRADE.format('应收')}{_NET}|(?:trade |notes and )?accounts receivable\b.*",),
        "应付账款": (_TRADE.format("应付"), r"(?:trade )?accounts payable|应付[账帐]款[及、].*"),
        # 归公司股东的先要，不带少数股东的那一份。
        "股东权益": (
            rf"归属[^投资]*?权益(?:{_TOTAL})?|[^投资]*?(?:股东|持有人|拥有人)应占(?:股本)?权益(?:{_TOTAL})?"
            rf"|(?!.*(?:负债|夹层|少数|非控|赎回)).{{2,}}股东权益(?:{_TOTAL})?"
            r"|(?:total )?(?!liabilities)\S+ (?:share|stock)holders['’] (?:equity|deficit)"
            r"|equity attributable to share(?:holders|owners)\b.*",
            rf"{_EQUITY}(?:{_TOTAL})?|总权益"),
    }.items()}


def asked(groups: Groups) -> str:
    """只问了这几样里的一样，是哪一样；问的是别的，是空的。"""
    name = groups[0][1][0] if len(groups) == 1 else ""
    return next((ratio for ratio, names in _NAMES.items() if name in names), "")


def told(ratio: str, said: str) -> bool:
    """这几句写着它是多少。「经营利润率的提升主要得益于……」没写。"""
    return _TOLD[ratio].search(said) is not None


def instead(chunks: Sequence[Mapping], ratio: str, *, longer: bool, why: bool) -> Told | None:
    """一份财报里算它用的几行，照表里的先后。缺一行的是 None。问为什么变的，后面接着讲其中一样为什么变的那几句。"""
    made = _MADE[ratio]
    booked = _on_income(chunks, made.booked) if made.booked else []
    held = _on_sheet(chunks, made.held, made.spare) if made.held else []
    if made.booked and not booked or made.held and not held:
        return None
    lines = sorted((*booked, *held), key=lambda line: line[0])
    reasons = because(chunks, ratio, longer=longer) if why else ()
    return Told(*lines[0], TOLD, bool(reasons), (*lines[1:], *reasons))


def because(chunks: Sequence[Mapping], ratio: str, *, longer: bool) -> tuple[tuple[int, str], ...]:
    """这个比率里的一样为什么变，公司写了的那几句：净资产收益率看净利润，周转天数看存货、应收账款。"""
    name = _MADE[ratio].because
    if name == "净利润":
        said = results.telling(chunks, results.names([(1.0, [name])]), longer=longer, why=True)
    else:
        said = telling(chunks, [(1.0, metric.names(name))], longer=longer, why=True) if name else None
    return ((said.at, said.near), *said.more) if said and said.explained else ()


def _on_sheet(chunks: Sequence[Mapping], wanted: Sequence[str], spare: str) -> list[tuple[int, str]]:
    """合并资产负债表上的这几行，缺一行的是空的，spare 那一行缺了不要紧。"""
    sheet = [(accounts.item(line.text), (line.at, line.text)) for line in ledger.on_sheet(chunks)]
    found = {
        kind: next((line for name in _ON_SHEET[kind] for said, line in sheet if name.fullmatch(said)), None)
        for kind in wanted}
    whole = all(line or kind == spare for kind, line in found.items())
    return [line for line in found.values() if line and whole]


def _on_income(chunks: Sequence[Mapping], wanted: Sequence[str]) -> list[tuple[int, str]]:
    """利润表上的这几行，缺一行的是空的。先看摘要（腾讯的利润表，收入合计那一行没有名字），摘要里不全的看利润表。"""
    run = accounts.statement(list(chunks))
    booked = [(at, line) for at, chunk in enumerate(chunks) if any(chunk is one for one in run)
              for line in chunk["body"].split("\n")]
    summed = ([(at, line) for at in report.at for line in chunks[at]["body"].split("\n") if line in report.lines]
              for report in accounts.figures(chunks))
    return next(filter(None, (_each(lines, wanted) for lines in (*summed, booked))), [])


def _each(lines: Iterable[tuple[int, str]], wanted: Sequence[str]) -> list[tuple[int, str]]:
    """收入、成本有好几行的（商品的、会员费的、合计的），要最大的；别的要头一行。A 股的「营业总成本」里还有各项费用，
    写着「营业成本」的不要它。"""
    found: dict[str, list[tuple[float, tuple[int, str]]]] = {kind: [] for kind in wanted}
    for at, line in lines:
        for kind in accounts.kinds(line) & found.keys() if (cells := row(line)) and cells.values else ():
            worth = 0.0 if accounts.item(line) == "营业总成本" else abs(ledger.number(cells.values[0]) or 0.0)
            found[kind].append((worth, (at, line)))
    return [max(rows)[1] if kind in ("收入", "成本") else rows[0][1] for kind, rows in found.items()] if all(
        found.values()) else []
