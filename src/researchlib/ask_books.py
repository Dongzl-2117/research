"""讲一家公司的账：从它自己发的财报里找出利润表那几段，整段交给写文章的那一步。

作者文章里的毛利率、费用率多是约数，几年前的和今年的、含不含会员费的混在一起。模型从几处各取一个数凑成一笔账，常常
加不平，只好写一块说不清的「其他成本」。公司自己的利润表从收入一路减到净利润，一期之内口径是一样的。

取最近一份全年的，再往前隔一年取一份、最多两份：每份都带着上一年的数，合起来看得出六年。比它新的季报、中报也带上
最近的一份。收了财报的公司见 config/filings.yaml，没收的什么都找不到，照旧只用作者文章里的数。
见 docs/llm.md「问库的几种问法」的「一笔账从哪里来」。
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import replace

from researchlib.chunks import current_chunk_sql
from researchlib.retrieval import _SELECT_COLUMNS, Passage, _passage_from_row
from researchlib.sources import OFFICIAL_KINDS
from researchlib.web.queries import Scope, scope_clause

# 全年的隔一年取一份，最多取这么多份。
YEARS = 3
# 一张利润表切成几段的，最多接着取到第几段。按美国准则编的又列季度、又列九个月、又折成美元，要十段。
PIECES = 12
# 利润表的几行。港股、A 股和按美国准则编的叫法不同，银行没有营业成本和毛利。
_ROWS = {
    "收入": re.compile(r"(?:营业总?|净营业|营运|总|净|净销售)?收[入益](?:总额|净额|合计)?|净?营业总?额(?:总额)?"),
    "成本": re.compile(r"总?(?:营业|销售|收入|销货)总?成本(?:总额|合计)?"),
    "毛利": re.compile(r"毛(?:利润?|损)(?:总额)?"),
    "销售": re.compile(r"(?:销售|经销|分销|营销|市场)[^：；]{0,12}(?:费用|开支|行政|推广|营销)"),
    "管理": re.compile(r"管理费用|业务及管理费|[^：；]{0,8}行政[^：；]{0,8}(?:费用|开支)|[^：；]{0,8}一般及行政"),
    "研发": re.compile(r"[^：；]{0,4}研[发究][^：；]{0,8}|(?:产品开发|技术)[^：；]{0,6}(?:费用|开支)"),
    "税": re.compile(r"所得税[^：；]{0,12}|税项[^：；]{0,6}"),
    "利润": re.compile(  # 有的公司只写「母公司拥有人应占期内溢利」；「净（亏损）收益」是利润，「净收益」是收入
        r"(?:\S{0,8}(?:拥有人|持有人|股东)应占)?(?:年内|年度|全年|期内|期间|本年度?|本期间?)?净?(?:利润|溢利|盈利|亏损)|净亏损收益"),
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


def chosen(filings: list[dict], years: int = YEARS) -> list[dict]:
    """新的在前的一串财报里取哪几份：全年的隔一年取一份，最多 years 份；比它们都新的季报、中报取最近一份。"""
    # 有的公司第四季度和全年写在一份公告里，按季报收的，标题里有「全年」。拼多多除了它还有年报：同一年只取年报。
    whole: dict[str, dict] = {}
    for row in filings:
        if row["period"] == "FY" or "全年" in row["title"] and row["period_end"] not in whole:
            whole[row["period_end"]] = row
    annual = [whole[end] for end in sorted(whole, reverse=True)]
    latest = [row for row in filings if not annual or row["period_end"] > annual[0]["period_end"]][:1]
    return [*latest, *annual[: 2 * years - 1 : 2]]


def find(conn, company_ids: Iterable[int], scope: Scope, sources, *, years: int = YEARS) -> list[Passage]:
    """这几家公司自己的利润表，一家接一家，新的在前。范围里不含财报的、没收这家财报的，什么都没有。"""
    official = [source.id for source in sources if source.kind in OFFICIAL_KINDS and source.id in scope.source_ids]
    if not official:
        return []
    where, params = scope_clause(replace(scope, source_ids=official))
    found: list[Passage] = []
    for company_id in dict.fromkeys(company_ids):
        filings = conn.execute(
            f"""
            SELECT a.id, a.title, a.raw_meta->>'period' AS period, a.raw_meta->>'period_end' AS period_end
            FROM article_mentions m
            JOIN articles a ON a.id = m.article_id
            WHERE m.company_id = %(about_company)s AND m.depth <> 'passing' AND {where}
            ORDER BY a.raw_meta->>'period_end' DESC, a.id DESC
            """,
            {**params, "about_company": company_id},
        ).fetchall()
        for filing in chosen(filings, years):
            chunks = conn.execute(
                f"""
                SELECT {_SELECT_COLUMNS}
                FROM article_chunks c JOIN articles a ON a.id = c.article_id
                WHERE c.article_id = %s AND {current_chunk_sql()}
                ORDER BY c.ord
                """,
                (filing["id"],),
            ).fetchall()
            found += [replace(_passage_from_row(row), books=True) for row in statement(chunks)]
    return found
