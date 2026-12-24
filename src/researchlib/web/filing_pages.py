"""财报区（/filings）：收了财报的公司一家一行，最近一期的收入和净利润，刚发的在前。

一个框两用：打公司名、代码是筛这张表，打别的是到财报原文里搜。没有脚本也能用，回车以后在这里分（named）。
"""

from __future__ import annotations

from urllib.parse import urlencode

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse

from researchlib.filings import books
from researchlib.sources import OFFICIAL_KINDS
from researchlib.web import queries
from researchlib.web.filing_brief import board
from researchlib.web.present import market_label
from researchlib.web.routes import active_sources, database, render_page

router = APIRouter()

MARKETS = ("HK", "US", "A")


@router.get("/filings")
def filings_page(request: Request):
    zone = request.app.state.settings.display_timezone
    query = " ".join((request.query_params.get("q") or "").split())
    market = request.query_params.get("market") or ""
    with database(request) as conn:
        sources = active_sources(request, conn)
        official = [source for source in sources if source.kind in OFFICIAL_KINDS]
        rows = board(books.load(conn), queries.companies_by_id(conn), zone) if official else []
        banner = queries.sample_state(conn, [source.id for source in sources])
    author = official[0].author if official else ""
    if query:
        if company := named(rows, query):
            return RedirectResponse(company["href"], status_code=303)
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


def in_text(author: str, query: str) -> str:
    return "/search?" + urlencode({"author": author, "q": query})
