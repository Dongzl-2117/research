"""公司页写好以后新进库的资料，是哪几段。只连库，不调模型。

按进库的时间算，不按发表的时间：一次导入几百篇几年前的旧文章，页面没见过，照样要看。
作者的文章取下了判断的（company_views，抓到当时就抽好了，不另花钱），只要正文里写着这家公司的段落，别人在评论区、截图里
说的不要。公司的财报、公告、逐字稿取讲生意的话（in_their_words.prose）和各项收入、利润为什么变。
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from datetime import datetime, timedelta

from researchlib.author_voice import site_visible_sql
from researchlib.chunks import current_chunk_sql
from researchlib.filings import UPDATE, books, in_their_words
from researchlib.filings.glossary import as_filed
from researchlib.own_words import OwnWords
from researchlib.retrieval import _SELECT_COLUMNS, _passage_from_row, mechanism_scores
from researchlib.sources import authored_sources
from researchlib.views import REAL_VIEW_SQL
from researchlib.visibility import visible_sql
from researchlib.web import filing_brief
from researchlib.web.present import format_date
from researchlib.web.queries import company_regex

# 一段至少这么多字；再短的多半是一句招呼、一个标题。
LEAST = 30
# 这么久以前登的财报、公告不算新资料：补收的老年报，历年业绩表自己会补上，正文不用跟着改。
STALE = timedelta(days=200)


def articles(conn, company_id: int, sources, *, since: datetime, skip: Collection[int] = (),
             by: str = "created_at") -> list[int]:
    """since 以后进库、作者对这家公司下了判断的文章。by 换成 published_at 是试的时候拿老页面补几个月的资料。"""
    return [row["id"] for row in conn.execute(
        f"""
        SELECT a.id FROM articles a JOIN company_views v ON v.article_id = a.id
        WHERE v.company_id = %s AND {REAL_VIEW_SQL} AND a.{by} > %s AND a.source_id = ANY(%s)
          AND a.duplicate_of IS NULL AND {site_visible_sql("a")} AND {visible_sql("a")} AND a.id <> ALL(%s)
        ORDER BY a.published_at, a.id
        """, (company_id, since, [one.id for one in authored_sources(sources)], list(skip))).fetchall()]


def passages(conn, company: Mapping, sources, ids: Collection[int], zone: str) -> list[dict]:
    """这几篇里讲到这家公司的段落，照文章、先后排。有译文的用译文。"""
    pattern = company_regex(dict(company))
    if not ids or not pattern:
        return []
    rows = conn.execute(
        f"""
        SELECT {_SELECT_COLUMNS}, v.chunk_ord = c.ord AS viewed
        FROM articles a JOIN article_chunks c ON c.article_id = a.id
        JOIN company_views v ON v.article_id = a.id AND v.company_id = %s
        WHERE a.id = ANY(%s) AND {current_chunk_sql()}
          AND ((c.heading || ' ' || c.body) ~* %s OR v.chunk_ord = c.ord)
          AND (c.lang <> '' OR NOT EXISTS (
              SELECT 1 FROM article_chunks z JOIN article_translations t ON t.article_id = z.article_id
              WHERE z.article_id = a.id AND z.lang = 'zh' AND t.lang = 'zh' AND t.content_hash = a.content_hash))
        ORDER BY a.published_at, c.article_id, c.ord
        """, (company["id"], list(ids), pattern)).fetchall()
    found = [_passage_from_row(row) for row in rows]
    own = OwnWords(conn, sources, found)
    scores = mechanism_scores(conn, rows)
    by_id = {one.id: one for one in sources}
    items, told = [], set()
    for one in found:
        text = own(one, one.body).strip()
        plain = re.sub(r"[\W_]+", "", text)
        if len(plain) < LEAST or plain in told:
            continue
        told.add(plain)
        source = by_id[one.source_id]
        items.append({
            "article_id": one.article_id, "ord": one.ord, "lang": one.lang, "title": one.title, "heading": one.heading,
            "text": text, "before": "", "after": "", "author": source.author, "source": source.name, "official": False,
            "date": format_date(one.published_at, zone), "books": "", "facets": [],
            "mechanism": scores.get((one.article_id, one.ord)),
        })
    return items


def papers(conn, company: Mapping, zone: str, *, since: datetime, skip: Collection[int] = (),
           by: str = "created_at") -> list[dict]:
    """since 以后进库的财报、公告、逐字稿里讲生意的话，和收入、利润为什么变。"""
    company_id = int(company["id"])
    filings = {one.id: one for one in books.load(conn, company_id=company_id)}
    others = {one.id: one for one in books.papers(conn, company_id=company_id)}
    fresh = [row["id"] for row in conn.execute(
        f"""
        SELECT id FROM articles WHERE id = ANY(%s) AND {by} > %s AND published_at > now() - %s AND id <> ALL(%s)
        ORDER BY published_at, id
        """,
        ([*filings, *others], since, STALE, list(skip))).fetchall()]
    items = []
    for number in fresh:
        paper = filings.get(number) or others[number]
        name = filing_brief.report(paper, company["name_zh"])
        whys = _whys(filings[number]) if number in filings else {}
        rows = {one.at: (one.heading, one.text) for one in in_their_words.prose(conn, paper)}
        for row in conn.execute(
                "SELECT ord, heading, body FROM article_chunks WHERE article_id = %s AND lang = '' AND ord = ANY(%s)",
                (number, [at for at in whys if at not in rows])).fetchall():
            rows[row["ord"]] = (as_filed(row["heading"] or ""), as_filed(row["body"]))
        for at, (heading, text) in sorted(rows.items()):
            items.append({
                "article_id": number, "ord": at, "lang": "", "title": name, "heading": heading, "text": text,
                "before": "", "after": "", "author": "公司财报", "source": "公司财报", "official": True,
                "date": format_date(paper.published_at, zone), "books": "", "facets": [], "why": whys.get(at, ""),
                "notice": UPDATE in paper.title,
            })
    return items


def _whys(filing) -> dict[int, str]:
    """{第几段: 讲的是哪几项为什么变}。"""
    found: dict[int, list[str]] = {}
    whys = [*filing.why.items(), *filing.why_item.items(), *([("净利润", filing.why_net)] if filing.why_net else [])]
    for name, why in whys:
        found.setdefault(why.at, []).append(name)
    return {at: "、".join(names) for at, names in found.items()}
