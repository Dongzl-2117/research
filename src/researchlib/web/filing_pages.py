"""财报区（/filings）：收了财报的公司一家一行，最近一期的收入和净利润，刚发的在前。

一个框：打公司名、代码进那家的「财报」一栏，打「腾讯 2024年报」「美团招股书」打开那一份，打别的到财报原文里搜。没有脚本
也能用，回车以后在这里分（named、pointed）。
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from datetime import date, datetime
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse

from researchlib.filings import CALL, PROSPECTUS, RELATIONS, TALK, books, series
from researchlib.filings.asked import asked, mentioned
from researchlib.retrieval import cached_matcher
from researchlib.sources import OFFICIAL_KINDS
from researchlib.web import queries
from researchlib.web.filing_brief import board
from researchlib.web.present import market_label
from researchlib.web.routes import active_sources, database, render_page

router = APIRouter()

MARKETS = ("HK", "US", "A")
# 框里打得短一点的也认：「谷歌 电话会」「星巴克 访谈」。
_SHORT = {CALL: "电话会", TALK: "访谈"}
_PAPER = re.compile("|".join((CALL, TALK, PROSPECTUS, RELATIONS, *_SHORT.values())))


@router.get("/filings")
def filings_page(request: Request):
    zone = request.app.state.settings.display_timezone
    query = " ".join((request.query_params.get("q") or "").split())
    market = request.query_params.get("market") or ""
    with database(request) as conn:
        sources = active_sources(request, conn)
        official = [source for source in sources if source.kind in OFFICIAL_KINDS]
        filings, filed = books.newest_each(conn) if official else ([], {})
        companies = queries.companies_by_id(conn) if official else {}
        rows = board(filings, filed, companies, zone)
        # 打了字的才认是哪家的哪一期，要看全部。
        filings, papers = (books.load(conn), books.papers(conn)) if official and query else ([], [])
        banner = queries.sample_state(conn, [source.id for source in sources])
    author = official[0].author if official else ""
    if query:
        if company := named(rows, query):
            return RedirectResponse(company["href"], status_code=303)
        if there := pointed(filings, papers, companies, query, datetime.now(ZoneInfo(zone)).date()):
            return RedirectResponse(there, status_code=303)
        rows = [row for row in rows if query.casefold() in row["filter"].casefold()]
        if not rows and author:
            return RedirectResponse(in_text(author, query), status_code=303)
    counts = {key: sum(row["market"] == key for row in rows) for key in MARKETS}
    return render_page(request, "filings.html", {
        "nav": "filings",
        "title": "财报",
        "rows": [row for row in rows if not market or row["market"] == market],
        "total": len(rows),
        "query": query,
        "market": market,
        "markets": [{"key": key, "label": market_label(key), "count": count} for key, count in counts.items() if count],
        # 「在财报原文里搜」：框里的字接在后面。
        "in_text": in_text(author, "") if author else "",
        "sources": sources,
        "sample_banner": banner,
    })


def named(rows: list[dict], query: str) -> dict | None:
    """打的就是一家公司的名字、代码：「小米」「茅台」「AAPL」。只对上别名的（「微信」）不算，可能是想在原文里搜。"""
    wanted = query.casefold()
    exact = [row for row in rows if wanted in {name.casefold() for name in row["names"]}]
    found = exact or [row for row in rows if any(wanted in name.casefold() for name in row["names"])]
    return found[0] if len(found) == 1 else None


def pointed(
    filings: Sequence[books.Filing], papers: Sequence[books.Paper], companies: Mapping[int, dict], query: str,
    today: date,
) -> str:
    """打的是哪家公司的哪一份，在哪儿看。「腾讯 2024年报」「腾讯2024Q3」「英伟达最新财报」是那一份；光说「腾讯财报」、
    那一年有好几份的（「腾讯 2024」），是那家的「财报」一栏。
    「美团招股书」「宁德时代 投资者问答」「谷歌 电话会」是最近的那一份。

    没写是哪家的、写了几家的、还说了别的（「腾讯 2024 毛利率」）、只打了别名的（「微信」，见 named），是空的。
    """
    having = {one.company_id: companies[one.company_id] for one in filings if one.company_id in companies}
    spans = _whose(query, companies) or _begun(_PAPER.sub(lambda said: " " * len(said[0]), query), having, today)
    named_ids = {company_id for _start, _end, company_id in spans}
    mine = [one for one in filings if one.company_id in named_ids]
    if len(named_ids) != 1 or not mine:
        return ""
    rest = query
    for start, end, _company_id in spans:
        rest = rest[:start] + " " * (end - start) + rest[end:]
    if not rest.strip():
        return ""
    # 在这一页上，「腾讯 2024年第三季度」说的就是财报，不用再写「财报」两个字。
    said = asked(rest if mentioned(rest) else f"{rest} 财报", today)
    if said and said.bare:
        place = said.one([(one.title, one.end) for one in mine])
        return f"/companies/{mine[0].company_id}?tab=filings" if place is None else f"/articles/{mine[place].id}"
    found = [
        one for one in papers if one.company_id in named_ids and (kind := (series(one.title) or ("", ""))[1])
        and _SHORT.get(kind, kind) in rest]
    if found and said and (said.years or said.periods or said.month):
        # 「宁德时代 2026年9月 投资者问答」是那个月的一份，没有的看那一栏。
        # 标题上写的是哪一天开的，「三季度电话会」对不上是哪一场，也看那一栏。
        found = [] if said.periods else [
            one for one in found if (not said.years or any(f"{year}年" in one.title for year in said.years))
            and (not said.month or f"年{said.month}月" in one.title)]
        if not found:
            return f"/companies/{mine[0].company_id}?tab=filings"
    return f"/articles/{found[0].id}" if found else ""


def _whose(query: str, companies: Mapping[int, dict]) -> list[tuple[int, int, int]]:
    """写着哪几家公司，从第几个字到第几个字：(起, 止, 公司 id)。"""
    if not companies:
        return []
    matcher = cached_matcher("aho", list(companies.values()))
    # 文章里小写的 meta 多半不是公司，框里打的是：没认出来的，换成大写、首字母大写再认。
    return next(filter(None, map(matcher.spans, (query, query.upper(), query.title()))), [])


def _begun(query: str, companies: Mapping[int, dict], today: date) -> list[tuple[int, int, int]]:
    """打的是代码（「9988 财报」「LULU 10-Q」）、名字的开头（「蜜雪 年报」）：去掉说哪一份的字，剩下的正好是一家的。"""
    part = asked(f"{query} 财报", today).part
    typed = part.strip()
    found = [company_id for company_id, company in companies.items() if _goes_by(company, typed.casefold())]
    start = len(part) - len(part.lstrip())
    return [(start, start + len(typed), found[0])] if len(found) == 1 else []


def _goes_by(company: dict, typed: str) -> bool:
    """typed 是不是这家的代码（前面的 0 可以不打），或者名字的开头。"""
    code = (company["ticker"] or "").partition(".")[0].casefold().lstrip("0")
    names = [name.casefold() for name in (company["name_zh"], company["name_en"]) if name]
    return bool(code) and typed.lstrip("0") == code or (
        len(typed) >= (3 if typed.isascii() else 2) and any(name.startswith(typed) for name in names))


def in_text(author: str, query: str) -> str:
    return "/search?" + urlencode({"author": author, "q": query})
