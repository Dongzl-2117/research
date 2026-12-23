"""讲一家公司的账：从它自己发的财报里找出利润表那几段，整段交给写文章的那一步。

作者文章里的毛利率、费用率多是约数，几年前的和今年的、含不含会员费的混在一起。模型从几处各取一个数凑成一笔账，常常
加不平，只好写一块说不清的「其他成本」。公司自己的利润表从收入一路减到净利润，一期之内口径是一样的。

取最近一份全年的，再往前隔一年取一份、最多两份：每份都带着上一年的数，合起来看得出六年。比它新的季报、中报也带上
最近的一份。收了财报的公司见 config/filings.yaml，没收的什么都找不到，照旧只用作者文章里的数。
见 docs/llm.md「问库的几种问法」的「一笔账从哪里来」。
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace

from researchlib.chunks import current_chunk_sql
from researchlib.filings.accounts import STATEMENT, statement
from researchlib.retrieval import _SELECT_COLUMNS, Passage, _passage_from_row
from researchlib.sources import OFFICIAL_KINDS
from researchlib.web.queries import Scope, scope_clause

# 全年的隔一年取一份，最多取这么多份。
YEARS = 3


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
            found += [replace(_passage_from_row(row), books=STATEMENT) for row in statement(chunks)]
    return found
