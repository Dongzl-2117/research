"""从一份财报的各段里认出公司自己的账：合并利润表是哪几段，这一期收了多少、赚了多少写在哪一段。

纯文字，不连库、不调模型。问库讲一家公司时带上利润表（ask_books），问的、搜的就是财报时先给看主要数字
（ask_gather._read_filing、filings.asked.opening）。
"""

from __future__ import annotations

import re
from collections.abc import Iterable

# 写在题头上，告诉排原文的模型这一段是什么：讲一家公司的账时带上的利润表；问的就是财报时，它自己报的收入和利润。
STATEMENT = "公司自己的利润表"
FIGURES = "这一期的主要数字"
# 一张利润表切成几段的，最多接着取到第几段。按美国准则编的又列季度、又列九个月、又折成美元，要十段。
PIECES = 12
# 利润表的几行。港股、A 股和按美国准则编的叫法不同，银行没有营业成本和毛利。
_ROWS = {
    "收入": re.compile(r"(?:营业总?|净营业|营运|总|净|净销售)?收[入益](?:总额|净额|合计)?|净?营业总?额(?:总额)?"),
    "成本": re.compile(r"总?(?:营业|销售|收入|销货)总?成本(?:总额|合计)?"),
    "毛利": re.compile(r"毛(?:利润?|损|亏)(?:总额)?"),
    "销售": re.compile(r"(?:销售|经销|分销|营销|市场)[^：；]{0,12}(?:费用|开支|行政|推广|营销)"),
    "管理": re.compile(r"管理费用|业务及管理费|[^：；]{0,8}行政[^：；]{0,8}(?:费用|开支)|[^：；]{0,8}一般及行政"),
    "研发": re.compile(r"[^：；]{0,4}研[发究][^：；]{0,8}|(?:产品开发|技术)[^：；]{0,6}(?:费用|开支)"),
    "税": re.compile(r"所得税[^：；]{0,12}|税项[^：；]{0,6}"),
    # 有的公司只写「母公司拥有人应占期内溢利」「归属母公司的净利润」，有的和综合收益写在一行；「净（亏损）收益」是利润，
    # 「净收益」是收入。
    "利润": re.compile(
        r"(?:\S{0,8}(?:拥有人|持有人|股东)应占|归属(?:母公司|于\S{2,12}(?:股东|所有者))的)?"
        r"(?:年内|年度|全年|期内|期间|本年度?|本期间?)?净?(?:利润|溢利|盈利|亏损)"
        r"(?:以?及(?:其他)?(?:综合|全面)(?:收益|亏损|溢利|开支)?(?:总额)?)?|净亏损收益"),
}
_LOSS = re.compile(r"[（(]亏损[）)](?=收益$)")
# 英文财报的行名后面配了中文：「Total net sales〔净销售收入合计〕」，看中文的。
_ADDED = re.compile(r"〔([^〕]+)〕$")
_ORDER = re.compile(r"^(?:[一二三四五六七八九十]{1,3}、|[（(][一二三四五六七八九十]{1,3}[）)]|\d{1,2}[.．、])")
# 「期内溢利╱（亏损）」「净利润（净亏损以“－”号填列）」「产品研发*」只看主名。
_ASIDE = re.compile(r"[（(][^（）()]{0,40}[）)]|[╱／/*＊†¹²³⁴⁵⁶⁷⁸⁹⁰⁽⁾]")
_STATEMENT = re.compile(r"(?:利润|损益|收益|亏损|营运报|经营报|经营状况|经营业绩)表")
_PARENT = re.compile(r"母公司[^›]{0,6}表")
_GOES_ON = re.compile(r"^(?:〔第 \d{1,4} 页〕\s*)?（接上表")
_NEXT_PAGE = re.compile(r"[（(]续[）)]\s*$")
# 美股有的按周数、按几个季度写：「2026年2月15日止12周」「2026年6月28日止三个季度」。
_QUARTER = re.compile(r"(?:三|3)\s?个月|季度|(?<!\d)1[2-7]\s?周")
_LONGER = re.compile(
    r"年度|财年|全年|半年|一年|(?:六|九|十二|6|9|12)\s?个月|[两三四]个季度|(?<!\d)(?:2[4-8]|3[69]|40|5[23])\s?周")


def rows(text: str) -> set[str]:
    """这一段里有利润表的哪几行。一行写成「行名：2026年 43,507；2025年 38,544」，没有数的行不算。"""
    found: set[str] = set()
    for line in (text or "").split("\n"):
        label, sep, value = line.split("；", 1)[0].rpartition("：")
        if not sep or not re.search(r"\d", value):
            continue
        if added := _ADDED.search(label):
            label = added[1]
        # 「减:所得税费用」「其中：营业收入」取最后一截。
        name = _ORDER.sub("", re.split(r"[:：]", label)[-1].strip())
        name = _ASIDE.sub("", _LOSS.sub("亏损", name)).strip()
        found |= {row for row, pattern in _ROWS.items() if pattern.fullmatch(name)}
    return found


def statement(chunks: list[dict]) -> list[dict]:
    """一份财报的各段（按先后）里，合并利润表是哪几段，从开头到写着净利润的那一段。没有是空的。

    行最齐的那张算。章节标题写着「利润表」「综合损益表」的优先；一份公告里又有一季的、又有全年的，要全年的。都一样的
    取前面的。财务摘要那种只有几行的不算。
    """
    best: tuple[int, list[dict]] = (0, [])
    for at, first in enumerate(chunks):
        heading = first["heading"] or ""
        if _GOES_ON.match(first["body"]) or _NEXT_PAGE.search(heading) or _PARENT.search(heading):
            continue
        run, found = [first], rows(first["body"])
        for later in chunks[at + 1:at + PIECES]:
            following = _NEXT_PAGE.sub("", later["heading"] or "") == heading != later["heading"]
            if {"税", "利润"} <= found or not (following or _GOES_ON.match(later["body"])):
                break
            run.append(later)
            found |= rows(later["body"])
        named = bool(_STATEMENT.search(_ASIDE.sub("", heading)))
        quarter = bool(_QUARTER.search(first["body"])) and not _LONGER.search(first["body"])
        score = len(found) + 2 * named - 2 * quarter
        if "利润" in found and len(found) + named >= 4 and score > best[0]:
            best = (score, run)
    return best[1]


# 用文字报的：「净收入为人民币279亿元」「股东应占利润为人民币1,062亿元」。每股收益、其他收益、利润率不算。
_SAID = r"(?!率)[^。；\n]{0,90}?\d[\d,.]*+\s?(?:亿|百万|万元|千元|million|billion)"
_SAID_SALES = re.compile(rf"(?:(?<![其利投综每凭][他息资合股证])(?:收入|收益|营业额)|\b[Rr]evenues?\b){_SAID}")
_SAID_PROFIT = re.compile(rf"(?:利润|溢利|盈利|亏损|\b[Nn]et (?:income|earnings|loss)\b){_SAID}")
# 先报收入、隔着费用再报利润的，切成了几段：隔这么多段以内，从头一段报收入的算起。
APART = 2


def figures(bodies: Iterable[str]) -> list[int]:
    """一份财报的各段（按先后）里，公司自己报这一期收了多少、赚了多少的是第几段：最早把收入、利润都报出来的一段或者挨着的
    两段。是用文字报的，后面头一张又有收入、又有利润的表也算上：年报开头的致股东信里提一句，也是用文字报的。

    12-23 拿 244 份真财报看：港股、A 股在开头的财务摘要、主要会计数据，在美国上市的多半是业绩要点那几条。
    """
    first: list[int] = []
    sales: list[int] = []
    for number, body in enumerate(bodies):
        shown = {"收入", "利润"} & rows(body)
        if len(shown) == 2:
            return [*first, number]
        if first:
            continue
        if "收入" in shown or _SAID_SALES.search(body):
            sales.append(number)
        if sales and ("利润" in shown or _SAID_PROFIT.search(body)):
            first = sorted({next((at for at in sales if number - at <= APART), sales[-1]), number})
    return first
