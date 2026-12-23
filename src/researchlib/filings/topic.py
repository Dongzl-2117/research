"""问的是财报里的哪一块（「茅台年报 直销」「腾讯财报里营销服务收入怎么样」）：公司自己在哪一段、哪一句讲它。

同一个词一份财报里写几十处。按检索的分挑，先摆出来的是附注里写着这几个词的折旧表、页脚的注（12-23 在正式库上看到的）。
要的是讲它这一期怎么样、为什么的那一句：拿它打头，写着数、和去年比的变化、原因。A 股的常常只有一张表，那就是它那一行。

纯文字，不连库、不调模型。
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence

from researchlib import readable
from researchlib.filings import row

# 读者的叫法和财报里的叫法。同一样东西，港股、A 股、美股写得也不一样。
_SAME = (
    ("库存", "存货"), ("分红", "派息", "股息", "股利"), ("回购", "购回"), ("开支", "支出", "费用"), ("营收", "收入"),
    ("利润", "溢利", "盈利"),
    ("海外", "境外", "国外", "国际市场", "国际业务", "国际电商", "国际分部", "亚太", "美洲", "欧洲"),
    ("电商", "电子商务", "电子商贸"), ("员工", "雇员"), ("二手房", "存量房"), ("中国", "大中华"), ("服务", "services"),
    ("净息差", "净利息收益率"),
)
_FIGURE = re.compile(
    r"\d{1,3}(?:,\d{3})+|\d[\d.]*\s?(?:[%％]|亿|万|百万|千元|个?百分点|billion|million|basis points)|[$¥€]\s?\d")
_CHANGE = re.compile(
    r"同比|增[长加至幅]|上[升涨]|提[升高]|下[降跌滑]|减[少至]|降[低至]|扩大|收窄|较(?:上年|去年|20\d\d)|相比"
    r"|\b(?:increas|decreas|gr[eo]w|declin|rose|fell|higher|lower|compared|up |down )", re.I)
# 只和上一季比的：一门生意有淡季旺季，先看和去年同期比的。
_LAST_QUARTER = re.compile(r"环比(?!.*同比)|sequential|(?:prior|previous|preceding) quarter", re.I)
_CAUSE = re.compile(
    r"由于|因为|得益|受[惠益]|带动|拉动|驱动|推动|归因|反映|所致|主要[是因系为受]"
    r"|\b(?:due to|driven by|because|reflect|primarily|attributable|as a result|offset by|resulting from|led by)", re.I)
# 「因换算海外业务而产生的汇兑差额」记的是汇率，没在讲海外那一块。
_TRANSLATED = re.compile(r"[换折]算")
# 紧跟着说的是它的收入：一块业务先看卖了多少，再看赚了多少。
_SALES = re.compile(r"[^，。；,;]{0,20}?(?:收入|收益|营业额|销售额|销量|revenue|sales)", re.I)
# 一句话开头说的是哪一期的，不算字数：「截至2026年9月30日止三个月，云业务收入为……」。
_WHEN = re.compile(
    r"(?:截至|[于自在])?20\d\d年(?:\d{1,2}月(?:\d{1,2}日)?|第?[一二三四1-4]季度?|[上下]半年|年度)?"
    r"(?:止[^，。；]{1,6}?[月度])?[，,的]?")
# 页脚的注：「¹ 长青游戏指……」「4 小米汽车销售门店包括……」「(1) Excludes……」。
_FOOTNOTE = re.compile(
    r"\s*(?:[¹²³⁴⁵⁶⁷⁸⁹⁰⁽]+|\d{1,2}\s(?=[\u3400-\u9fff])|[（(][\da-z]{1,2}[）)]\s|\*+\s?(?=\w)"
    r"|附?注(?:[:：\d一二三四五]|\s*$))")
# 格子里写的是文字的表：「悦省电空调：项目目的 开发高效挂机；项目进展 产品已上市」。
_CELLS = re.compile(r"[^：；。]{1,60}：[^：；。\s]{1,20} [^；]+；[^：；。\s]{1,20} ")
# 附注、风险、释义里也写着这些词，讲的不是这一期怎么样；讲整个行业的、往后看的也不是。
_BACK = re.compile(r"附注|注释|风险|释义|(?:^|› )notes?\b|risk factors|forward-looking|critical accounting", re.I)
_AROUND = re.compile(
    r"所处的?行业|行业(?:发展|情况|状况|概况|格局|竞争|环境|政策|地位|持续|分析)|(?<!回顾[及与和])展望|前景|趋势"
    r"|outlook|guidance", re.I)
_LEAD = 30  # 一句话写到第这么多个字还没提到它，说的是别的事。
TOLD = 1.25  # 到这个分，是在讲它；不到的，只是附注的表里有这几个字，或者说别的事时带了一句。

Groups = Sequence[tuple[float, Sequence[str]]]


def named(groups: Groups) -> Groups:
    """问的几个词，加上财报里的叫法。"""
    return [
        (weight, [*forms, *(other for same in _SAME if set(same) & set(forms) for other in same if other not in forms)])
        for weight, forms in groups
    ]


def footnote(line: str) -> bool:
    """页脚的注。写着搜的词，单独摆出来却不知道在注哪一句。"""
    return _FOOTNOTE.match(line) is not None and not ((cells := row(line)) and cells.values)


def telling(chunks: Sequence[Mapping], groups: Groups) -> tuple[int, str, float] | None:
    """各段按先后。返回（第几段, 从哪一句看起, 有多像在讲它），一样像的取一句就说清楚的、前面的；几个词没有一段写全的，
    是 None。"""
    words = [[form.casefold() for form in forms if form] for _weight, forms in groups]
    weights = [max(weight, 0.01) for weight, _forms in groups]
    best: tuple[tuple[float, int], int, str] | None = None
    for at, chunk in enumerate(chunks):
        heading = chunk["heading"] or ""
        titled = _said(heading, words)
        if len(titled | _said(chunk["body"], words)) < len(words):
            continue
        back = 0.2 * (_BACK.search(heading) is not None) + 0.3 * (_AROUND.search(heading) is not None)
        for line, starts, unit, end, more in _windows(readable.tidy(chunk["body"]), words):
            told = titled | _said(line[unit.start:end], words)
            score = sum(weights[number] for number in told) / sum(weights) - back
            rank = round(score + _worth(line, starts, unit.start, end, words, titled), 2), -more
            if best is None or rank > best[0]:
                best = rank, at, line[unit.start:unit.end]
    return best and (best[1], best[2], best[0][0])


def _windows(lines: Sequence[str], words: Sequence[Sequence[str]]):
    """写着问的词的每一句，连着同一段里后面几句，凑到一屏为止。太长的一句断成了几截，从写着词的那一截看起。

    给的是（哪一行, 这句话从哪开始, 从哪一截看起, 看到哪, 后面连了几截）。
    """
    every = readable.units(lines)
    opens = 0
    for first, unit in enumerate(every):
        line = lines[unit.line]
        if not first or every[first - 1].line != unit.line or readable.finished(every[first - 1].of(lines)):
            opens = unit.start
        if not _said(unit.of(lines), words):
            continue
        for more, last in enumerate(every[first:]):
            if last.line != unit.line or more and readable.measure(line[unit.start:last.end]) > readable.SHOWN:
                break
            yield line, opens, unit, last.end, more


def _said(text: str, words: Sequence[Sequence[str]]) -> frozenset[int]:
    folded = text.casefold()
    return frozenset(number for number, forms in enumerate(words) if any(_find(folded, form) >= 0 for form in forms))


def _find(folded: str, form: str) -> int:
    """第一次写到的地方，没有是 -1。「非电商业务」讲的不是电商。"""
    at = folded.find(form)
    while at > 0 and folded[at - 1] == "非":
        at = folded.find(form, at + 1)
    return at


def _worth(
    line: str, starts: int, start: int, end: int, words: Sequence[Sequence[str]], titled: frozenset[int],
) -> float:
    """这几句有多像在讲它。说的是别的事、到末尾才提到它的（「行政开支增加，主要由于可灵……」），里面的数和原因打对折。"""
    cells = row(line)
    if cells and cells.values:
        named_here = len(titled | _said(cells.label, words)) == len(words)
        return 0.4 if named_here and not _TRANSLATED.search(cells.label) else 0.15
    if footnote(line):
        return -0.5
    if _CELLS.match(line) or cells and not re.search("[，,。]", line):  # 表格里的小标题
        return 0.0
    folded = line[start:end].casefold()
    at, after = min(
        (found, found + len(form)) for forms in words for form in forms if (found := _find(folded, form)) >= 0)
    said = line[starts:end]
    lead = max(0.0, 1 - readable.measure(_WHEN.sub("", line[starts:start + at])) / _LEAD)
    why = _CAUSE.search(said) is not None
    told = 0.1 * why
    if _FIGURE.search(said):
        change = _CHANGE.search(said) is not None and not _LAST_QUARTER.search(said)
        told += 0.1 + 0.1 * change + 0.1 * why + 0.1 * (_SALES.match(line, start + after) is not None)
    return 0.3 * lead + told * (0.5 + 0.5 * lead)
