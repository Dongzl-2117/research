"""页面路由。内容只来自已启用的白名单来源。"""

from __future__ import annotations

import logging
import mimetypes
import os
import re
from contextlib import contextmanager
from dataclasses import replace
from datetime import date
from pathlib import Path
from urllib.parse import quote, urlencode

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from markupsafe import Markup

from researchlib import ask_forms, company_brief, embeddings
from researchlib import revisions as revision_log
from researchlib import theses as thesis_map
from researchlib.ask import PRESETS, retry, start
from researchlib.ask_model import form_choice, recorded_choice
from researchlib.ask_model import menu as ask_model_menu
from researchlib.author_voice import hide_from_site
from researchlib.boilerplate import EMPTY as EMPTY_PROFILE
from researchlib.boilerplate import LIBRARY_KINDS, clean_article, clean_markdown, image_hashes
from researchlib.chunks import OCR_HEADING
from researchlib.citecheck import check_answer
from researchlib.db import connect, ensure_search_session
from researchlib.doctree import arrange_tree, filter_library_tree, load_tree_rows, mark_open
from researchlib.duplicates import separate as separate_duplicate
from researchlib.duplicates import similarity as duplicate_similarity
from researchlib.feedback import add_missing, citation_hash, toggle_irrelevant
from researchlib.feedback import marks as feedback_marks
from researchlib.filings import is_filing
from researchlib.filings.article import parse as parse_filing
from researchlib.filings.article import spots_of as filing_spots
from researchlib.filings.article import to_html as filing_html
from researchlib.financial_evidence import numeric_signature
from researchlib.housekeeping import strip_housekeeping
from researchlib.image_size import size_images
from researchlib.ingest.archive import DOCUMENT_TREE_KINDS
from researchlib.llm import active_model_id, llm_configured
from researchlib.mdlinks import canonical_body_html, finish_html, load_md_index, mark_feishu_pdf_html, prepare_body_html
from researchlib.mentions import DEPTH_LABELS, DEPTHS, CompanyMatcher, company_on_card, load_company_rows
from researchlib.nested_copies import fold_nested_copies
from researchlib.ocr import refresh_article_ocr
from researchlib.output_safety import redact_subscription_links
from researchlib.portfolio import Portfolio, load_portfolio
from researchlib.present_text import polish_display_text, rejoin_chunk_lines
from researchlib.render import (
    images_placed_by_estimate,
    inline_image_ocr,
    lazy_images,
    sanitize_html,
)
from researchlib.retrieval import full_match_counts, search_articles, search_fragments
from researchlib.snippets import (
    answer_html,
    highlight_full,
    highlight_snippet,
    highlight_title,
    mention_snippet,
    mention_spans,
)
from researchlib.sources import (
    OFFICIAL_KINDS,
    authored_sources,
    enabled_sources,
    load_sources,
    sync_sources,
    timeline_sources,
)
from researchlib.textutil import argumentative_excerpt, strip_duplicate_title
from researchlib.translate.display import (
    article_pairs,
    drop_repeated_images,
    fold_translated_copies,
    join_split_paragraphs,
)
from researchlib.translate.remote_media import bilingual_sources
from researchlib.views import count_pending as count_view_pending
from researchlib.views import format_recent_company_views, quote_repeats, same_period
from researchlib.views import list_marks as view_marks
from researchlib.views import timeline as view_timeline
from researchlib.visibility import is_hidden
from researchlib.web import queries
from researchlib.web.assets import STATIC_DIR, asset_url
from researchlib.web.daybrief import compose_day_brief
from researchlib.web.excerpt import EXCERPT_MIN_CHUNKS, build_outline, local_occurrence, locate
from researchlib.web.excerpt import path as excerpt_path
from researchlib.web.excerpt import window as excerpt_window
from researchlib.web.present import (
    FEED_ZONE,
    chart_ticks,
    company_chart,
    current_month,
    day_key,
    day_label,
    depth_chips,
    format_clock,
    format_date,
    format_iso,
    group_days,
    is_english,
    market_label,
    month_series,
    order_cards,
    page_window,
    plan_feed_page,
    relative_label,
    resolve_feed_instant,
    stale_sources,
    weekday_label,
)
from researchlib.web.quoting import mark_quoted_parts, occurrence_of
from researchlib.web.render_cache import PAGES
from researchlib.web.scoping import parse_day, parse_int, resolve_ask_scope, resolve_scope, saved_ask_filters
from researchlib.web_export import is_web_export, join_web_export_lines
from researchlib.zsxq_comments import guest_comment_authors, guest_comment_chunk, source_owners
from researchlib.zsxq_title import (
    TITLE_LIMIT,
    repairs_source,
    shorten_long_title,
    title_needs_repair,
    zsxq_display_title,
)

router = APIRouter()
logger = logging.getLogger("researchlib.web.routes")
SEARCH_PAGE_SIZE = 20
TEMPLATES = Jinja2Templates(directory=str(Path(__file__).resolve().parent / "templates"))
TEMPLATES.env.filters["answer_html"] = answer_html
TEMPLATES.env.filters["citation_hash"] = citation_hash
TEMPLATES.env.globals["asset"] = asset_url
TEMPLATES.env.filters["highlight_full"] = highlight_full
# 英文标题和英文原文标 lang="en"，读屏和浏览器的断字、翻译提示按英文处理（审核 F11）。
TEMPLATES.env.tests["english"] = is_english
TEMPLATES.env.filters["highlight_snippet"] = lambda text, terms, radius=110: highlight_snippet(
    text, "", radius=radius, terms=list(terms or [])
)


def templates():
    return TEMPLATES


@contextmanager
def database(request: Request):
    conn = connect(request.app.state.settings)
    ensure_search_session(conn)
    try:
        yield conn
    except Exception:
        conn.rollback()
        raise
    else:
        conn.commit()
    finally:
        conn.close()


def active_sources(request: Request, conn):
    settings = request.app.state.settings
    mtime = settings.sources_path.stat().st_mtime
    if getattr(request.app.state, "sources_mtime", None) != mtime:
        sources = load_sources(settings.sources_path)
        sync_sources(conn, sources)
        conn.commit()
        request.app.state.sources = sources
        request.app.state.sources_mtime = mtime
    return enabled_sources(request.app.state.sources)


def active_portfolio(request: Request) -> Portfolio:
    """持仓名单按文件修改时间缓存。JSON 的 portfolio 字段读它，改完再请求就生效。"""
    path = request.app.state.settings.portfolio_path
    if path is None or not path.exists():
        return Portfolio()
    mtime = path.stat().st_mtime
    if getattr(request.app.state, "portfolio_mtime", None) != mtime:
        request.app.state.portfolio = load_portfolio(path)
        request.app.state.portfolio_mtime = mtime
    return request.app.state.portfolio


def render_page(request: Request, name: str, context: dict, status_code: int = 200):
    from researchlib.output_safety import redact_output

    settings = request.app.state.settings
    path = request.url.path
    if request.url.query:
        path = f"{path}?{request.url.query}"
    payload = {
        "query": request.query_params.get("q", ""),
        "nav": "",
        "public_host": settings.public_host,
        "canonical": settings.public_base_url + path,
        "sample_banner": False,
        "sources": [],
        "active_source": "",
        "experiment_admin_url": getattr(request.state, "experiment_admin_url", None),
        # 设了站长邮箱（site_gate）：页面上不再说「公开」「其他访客」。
        "site_gated": bool(settings.site_owner_email),
    }
    payload.update(context)
    return templates().TemplateResponse(request, name, redact_output(payload), status_code=status_code)


def _source_map(sources):
    return {source.id: source for source in sources}


def _snippet_text(body: str, title: str) -> str:
    text = (body or "").strip()
    if title and text.startswith(title):
        return text[len(title) :].lstrip()
    return text


def _source_href(source) -> str:
    if source.timeline:
        return "/?source=" + quote(source.id)
    return f"/authors/{quote(source.author)}?source={quote(source.id)}"


def _card(row, source, settings, *, title=None, excerpt_text=None, extra=None, zone=None) -> dict:
    stored = row["published_at"]
    zone = zone or settings.display_timezone
    shown, known = resolve_feed_instant(
        stored,
        clock_hint=row.get("clock_hint"),
        date_source=row.get("date_source") or "",
        time_known=row.get("time_known"),
        zone=zone,
    )
    if excerpt_text is None and row.get("lead") is not None:
        excerpt_text = row["lead"]  # 财报入库时挑好的一句，正文开头是交易所的免责声明
    if excerpt_text is None and "body_text" in row:
        excerpt_text = argumentative_excerpt(row["body_text"], title=row["title"], limit=180)
    # 明显错字只洗纯文本；搜索传入的 title 已是 Markup(<mark>)，再 replace 会丢掉安全标记被 Jinja 转义。
    # 整段正文当了标题的（黑黑无常的短帖）收成第一句。
    plain_title = polish_display_text(shorten_long_title(row["title"] or "", row.get("body_text") or ""))
    if title is None:
        title = plain_title
    card = {
        "id": row["id"],
        "title": title,
        "plain_title": plain_title,
        "date": format_date(stored, zone),
        "time": format_clock(shown, zone) if known else "",
        "iso": format_iso(shown, zone) if known else day_key(stored, zone),
        "day": day_key(stored, zone),
        "sort_at": shown if known else stored,
        "source": source.name,
        "source_id": source.id,
        "source_kind": source.kind,
        "source_href": _source_href(source),
        "author": source.author,
        "timeline": source.timeline,
        # 来源名和作者同名时（例如「乘风破浪」）只显示一次。
        "show_author": source.author != source.name,
        "guest": False,
        "excerpt": polish_display_text(excerpt_text or "") if excerpt_text else "",
        "summary": "",
        "points": [],
        "tags": [],
        "body_text": row.get("body_text") or "",
        # 星球标题要补时只拿来源作者自己的评论起题，读者的评论不算（_repair_zsxq_titles 用完就拿掉）。
        "owners": source_owners(source),
    }
    if extra:
        card.update(extra)
    if row.get("poster_role") == "guest":
        card["author"] = (row.get("poster_name") or "").strip() or "星球读者"
        card["guest"] = True
        card["show_author"] = True
    return card


def _visible_tags(card: dict, tags: list[dict]) -> list[dict]:
    title = card.get("plain_title") or ""
    if not isinstance(title, str):
        title = str(title)
    body = card.get("body_text") or ""
    visible = []
    for tag in tags:
        aliases = [tag.get("name_en") or "", *(tag.get("aliases") or [])]
        if not company_on_card(title, body, name=tag["name"], aliases=aliases, depth=tag["depth"]):
            continue
        visible.append({"id": tag["id"], "name": tag["name"], "depth": tag["depth"]})
        if len(visible) >= 4:
            break
    return visible


def _digest_points(digest, limit: int = 2) -> list[str]:
    raw = digest["points"] or []
    if isinstance(raw, str):
        return []
    return [str(item).strip() for item in raw if str(item).strip()][:limit]


def _repair_zsxq_titles(conn, cards: list[dict]) -> None:
    """星球卡片：空标题、以省略号结尾、只截了正文开头半句、引号落单的标题换成一句完整的话。不改库里的原文。"""
    needy = [
        card
        for card in cards
        if repairs_source(card.get("source_id") or "", card.get("source_kind") or "")
        and title_needs_repair(str(card.get("plain_title") or ""), card.get("body_text") or "")
    ]
    if not needy:
        return
    materials = queries.title_materials(conn, [card["id"] for card in needy])
    for card in needy:
        extra = materials.get(card["id"]) or {}
        repaired = zsxq_display_title(
            str(card.get("plain_title") or ""),
            body=card.get("body_text") or extra.get("body_text") or "",
            summary=card.get("summary") or "",
            ocr=extra.get("ocr_text") or "",
            when=card.get("date") or "",
            owners=card.get("owners") or (),
        )
        repaired = polish_display_text(repaired)
        card["plain_title"] = repaired
        card["title"] = repaired
        if card.get("body_text"):
            # 摘录跟着换上的标题重取：原标题是半句时，按原标题取的摘录是那句的后半截（「会有什么样的结果」）。
            excerpt = argumentative_excerpt(card["body_text"], title=repaired, limit=180)
            card["excerpt"] = polish_display_text(excerpt) if excerpt else ""


def display_titles(conn, rows, by_id: dict, zone: str) -> dict[int, str]:
    """卡片以外的列表（作者索引的「最近」、重复文章页、接口）显示的标题，和卡片、文章页同一套：
    明显错字洗掉；星球的空标题、省略号、半句补成一句。rows 要有 id、source_id、title、published_at。库里的标题不改。
    """
    unique = {row["id"]: row for row in rows}
    stars = [
        row
        for row in unique.values()
        if row["source_id"] in by_id and repairs_source(row["source_id"], by_id[row["source_id"]].kind)
    ]
    # 长标题要对着正文开头看是不是整段正文当了标题（黑黑无常的短帖），和星球的一起取正文。
    wanted = {row["id"] for row in stars} | {
        article_id for article_id, row in unique.items() if len(row["title"] or "") > TITLE_LIMIT
    }
    materials = queries.title_materials(conn, sorted(wanted)) if wanted else {}
    titles = {
        article_id: polish_display_text(
            shorten_long_title(row["title"] or "", (materials.get(article_id) or {}).get("body_text") or "")
        )
        for article_id, row in unique.items()
    }
    needy = [
        row
        for row in stars
        if title_needs_repair(titles[row["id"]], (materials.get(row["id"]) or {}).get("body_text") or "")
    ]
    if not needy:
        return titles
    digests = queries.digests_for(conn, [row["id"] for row in needy])
    for row in needy:
        extra = materials.get(row["id"]) or {}
        repaired = zsxq_display_title(
            titles[row["id"]],
            body=extra.get("body_text") or "",
            summary=(digests.get(row["id"]) or {}).get("summary") or "",
            ocr=extra.get("ocr_text") or "",
            when=format_date(row["published_at"], zone),
            owners=source_owners(by_id[row["source_id"]]),
        )
        titles[row["id"]] = polish_display_text(repaired)
    return titles


def retitle_views(conn, items: list[dict], by_id: dict, zone: str) -> list[dict]:
    """观点时间线（公司页「观点」、接口 /views）的标题换成和卡片、文章页同一套。

    views.timeline 补星球标题时只看正文。只有截图的帖正文是「图片」，补出来是「2026-10-30 短帖」；
    卡片和文章页还看图片里的字和摘要，补成那句话。by_id 是来源 id 到来源。
    """
    if not items:
        return items
    titles = display_titles(conn, queries.title_rows(conn, [item["article_id"] for item in items]), by_id, zone)
    for item in items:
        item["title"] = titles.get(item["article_id"]) or item["title"]
    return items


WITHHELD_TITLE = "这条出处已不展示"
WITHHELD_NOTE = (
    "这条回答引用的原文现在已不在网站上展示（文章隐藏了，或来源停用了），回答和出处都收起来了。"
    "要看现在的结果，请重新问一次。"
)


def withhold_citations(conn, citations: list[dict], sources) -> tuple[list[dict], int]:
    """问库存下的是提问当时的段落全文。之后文章被隐藏（网友帖、「图片」评论壳）或来源停用，
    这里把那几条的标题、正文、链接都去掉，只留编号，和文章页、检索一个口径（queries.visible_article_ids）。

    返回 (处理后的出处, 回答里引用了的、被收起的条数)。条数不为 0 时，回答正文多半转述了收起的原文，调用方整条收起。
    """
    ids = [item.get("article_id") for item in citations if item.get("article_id") is not None]
    if not ids:
        return citations, 0
    visible = queries.visible_article_ids(conn, ids, [source.id for source in sources])
    kept: list[dict] = []
    cited = 0
    for item in citations:
        article_id = item.get("article_id")
        if article_id is None or int(article_id) in visible:
            kept.append(item)
            continue
        cited += 1 if item.get("cited") else 0
        kept.append(
            {
                "n": item.get("n"),
                "cited": item.get("cited", False),
                "withheld": True,
                "article_id": None,
                "ord": None,
                "title": WITHHELD_TITLE,
                "heading": "",
                "text": "",
                "before": "",
                "after": "",
                "source_id": "",
                "source": "",
                "author": "",
                "date": "",
                "url": "",
                "lang": "",
                "matched": [],
                "semantic": False,
            }
        )
    return kept, cited


def cited_titles(conn, citations: list[dict], sources, zone: str) -> list[dict]:
    """问库出处里的标题是写回答时存下的快照（星球的「泡泡玛特：」、正文开头截下的半句），
    换成按现在的库算的、和卡片一样的标题再显示。核对引用照旧用快照，那是模型当时读到的。"""
    ids = [int(item["article_id"]) for item in citations if item.get("article_id") is not None]
    if not ids:
        return citations
    titles = display_titles(conn, queries.title_rows(conn, ids), _source_map(sources), zone)
    return [
        {**item, "title": titles.get(item.get("article_id")) or item.get("title") or ""} for item in citations
    ]


def _decorate(conn, cards: list[dict]) -> list[dict]:
    """给卡片挂上公司标签和库里现成的 LLM 摘要。

    缺摘要的卡片照常显示正文摘录，等抓取脚本和夜间任务补（research-digest）。页面不调模型、不排队：
    11-14 以前这里把缺摘要和要重写的排进后台线程，公开页面谁都能开，没有每天的上限。
    """
    ids = [card["id"] for card in cards]
    tags = queries.article_tags(conn, ids, per_article=12)
    digests = queries.digests_for(conn, ids)
    for card in cards:
        card["tags"] = _visible_tags(card, tags.get(card["id"], []))
        digest = digests.get(card["id"])
        if digest and not card.get("summary"):
            # 旧版提示词写的、或当时只读了长文开头的摘要也照常显示，批量任务会重写。
            card["summary"] = digest["summary"]
            card["points"] = _digest_points(digest)
    _repair_zsxq_titles(conn, cards)
    for card in cards:
        card.pop("body_text", None)
        card.pop("owners", None)
    return cards


def _feed_days(conn, rows, by_id, settings):
    cards = [_card(row, by_id[row["source_id"]], settings, zone=FEED_ZONE) for row in rows]
    return group_days(order_cards(_decorate(conn, cards)))


def _query_string(**params) -> str:
    return urlencode({key: value for key, value in params.items() if value not in (None, "", 0)})


# 页码封顶：再往后都是空页。以前不封顶，「page=10^23」在只按作者列文章的检索里让 OFFSET 越界，回 500（审核 B4）。
MAX_PAGE = 10_000


def _page_arg(request: Request) -> int:
    return _page_number(request.query_params.get("page"))


def _page_number(raw: str | None) -> int:
    """页码：取不到（空、不是整数、「²」这类 isdigit 为真 int 却认不了的字）当第 1 页，封顶 MAX_PAGE。"""
    number = parse_int(raw)
    return 1 if number is None else min(MAX_PAGE, max(1, number))


def _load_feed(conn, source_ids: list[str], settings, page: int, *, owner_only: bool = False):
    counts = queries.feed_counts(conn, source_ids, owner_only=owner_only)
    plan = plan_feed_page(
        counts["days"],
        counts["undated"],
        page,
        settings.days_per_page,
        settings.page_size,
    )
    if plan["mode"] == "undated":
        rows = queries.list_undated_articles(
            conn,
            source_ids,
            plan["limit"],
            plan["offset"],
            owner_only=owner_only,
        )
    else:
        rows = queries.list_day_page(
            conn,
            source_ids,
            plan["limit"],
            plan["offset"],
            owner_only=owner_only,
        )
    return counts, plan, rows


def _author_groups(sources):
    grouped: dict[str, list] = {}
    order: list[str] = []
    for source in sources:
        if source.author not in grouped:
            grouped[source.author] = []
            order.append(source.author)
        grouped[source.author].append(source)
    return order, grouped


@router.get("/")
def home(request: Request):
    settings = request.app.state.settings
    source_arg = request.query_params.get("source") or ""
    with database(request) as conn:
        sources = active_sources(request, conn)
        feed = timeline_sources(sources)
        ids = [source.id for source in feed]
        by_id = _source_map(feed)
        chosen = source_arg if source_arg in by_id else None
        if source_arg and source_arg not in by_id and source_arg != "all":
            raise HTTPException(status_code=404)
        scoped = [chosen] if chosen else ids
        jump = parse_day(request.query_params.get("date"))
        if jump is not None:
            return _jump_to_day(
                conn, scoped, jump, settings, "/", owner_only=True, source=chosen or ""
            )
        # 读者帖与「图片」评论壳不进首页；库里保留，正文页 404。
        counts, plan, rows = _load_feed(conn, scoped, settings, _page_arg(request), owner_only=True)
        banner = queries.sample_state(conn, ids)
        days = _feed_days(conn, rows, by_id, settings)
        stale = []
        if plan["page"] == 1 and settings.stale_banner_enabled:
            watched = [by_id[chosen]] if chosen else feed
            stale = stale_sources(
                watched,
                queries.recent_publish_times(conn, [source.id for source in watched]),
                queries.last_imports(conn, [source.id for source in watched]),
                settings.display_timezone,
            )
        holdings = []
        if not chosen and plan["page"] == 1:
            by_source = _source_map(sources)
            rows = queries.recent_viewed_companies(conn, list(by_source))
            holdings = format_recent_company_views(rows, by_source, settings)
    if chosen:
        heading = by_id[chosen].name
        empty = "这个来源还没有文章。"
    else:
        heading = "按天"
        empty = "还没有文章。"
    return render_page(
        request,
        "home.html",
        {
            "nav": "archive",
            "title": heading,
            "empty": empty,
            "sources": sources,
            "active_source": chosen or "",
            "days": days,
            "day_scope": _query_string(source=chosen or ""),
            "page": plan["page"],
            "pages": plan["pages"],
            "total": counts["articles"],
            "dated_days": counts["days"],
            "undated": counts["undated"],
            "sample_banner": banner,
            "holdings": holdings,
            "stale": stale,
        },
    )


def _jump_to_day(conn, source_ids: list[str], day, settings, path: str, *, owner_only: bool = False, **params):
    """把「跳到某天」换成那一天所在的页，带上锚点。没有那天就落到更早的最近一天。"""
    found = queries.nearest_day(conn, source_ids, day, owner_only=owner_only)
    if found is None:
        query = _query_string(**params)
        return RedirectResponse(path + (f"?{query}" if query else ""), status_code=303)
    page = queries.day_offset(conn, source_ids, found, owner_only=owner_only) // settings.days_per_page + 1
    query = _query_string(**params, page=page if page > 1 else "")
    return RedirectResponse(f"{path}{'?' + query if query else ''}#d-{found.isoformat()}", status_code=303)


@router.get("/authors")
def authors_page(request: Request):
    settings = request.app.state.settings
    with database(request) as conn:
        sources = active_sources(request, conn)
        ids = [source.id for source in sources]
        stats = queries.source_stats(conn, ids)
        banner = queries.sample_state(conn, ids)
        _order, grouped = _author_groups(sources)
        authors = []
        for name, items in grouped.items():
            item_ids = [item.id for item in items]
            rows = [stats[item_id] for item_id in item_ids if item_id in stats]
            firsts = [row["first_at"] for row in rows if row["first_at"]]
            lasts = [row["last_at"] for row in rows if row["last_at"]]
            latest = queries.latest_articles(conn, item_ids, 1)
            authors.append(
                {
                    "name": name,
                    "articles": sum(row["n"] for row in rows),
                    "sources": [item.name for item in items],
                    "first": format_date(min(firsts), settings.display_timezone) if firsts else "",
                    "last": format_date(max(lasts), settings.display_timezone) if lasts else "",
                    "latest": dict(latest[0]) if latest else None,
                    "companies": queries.top_companies(conn, item_ids, 6),
                    "official": all(item.kind in OFFICIAL_KINDS for item in items),
                }
            )
        newest = [author["latest"] for author in authors if author["latest"]]
        titles = display_titles(conn, newest, _source_map(sources), settings.display_timezone)
        for row in newest:
            row["title"] = titles[row["id"]]
    authors.sort(key=lambda item: (item["official"], -item["articles"], item["name"]))  # 公司财报排在作者后面
    return render_page(
        request,
        "authors.html",
        {
            "nav": "authors",
            "title": "作者",
            "authors": authors,
            "sources": sources,
            "sample_banner": banner,
        },
    )


@router.get("/authors/{author}")
def author_page(request: Request, author: str):
    settings = request.app.state.settings
    source_arg = request.query_params.get("source") or ""
    with database(request) as conn:
        sources = active_sources(request, conn)
        _order, grouped = _author_groups(sources)
        author_sources = grouped.get(author)
        if not author_sources:
            raise HTTPException(status_code=404)
        by_id = _source_map(author_sources)
        if source_arg and source_arg not in by_id:
            raise HTTPException(status_code=404)
        chosen = source_arg or None
        scoped = [chosen] if chosen else [item.id for item in author_sources]
        # 文档库（飞书这类没有发布时间的）不排时间线：直接进按原目录嵌套的文档树。
        # 作者同时有公众号、星球时，时间线只排这些有日期的来源，文档库从顶上的目录入口进。
        libraries = [by_id[item] for item in scoped if not by_id[item].timeline and by_id[item].kind == "feishu"]
        dated = [item for item in scoped if by_id[item].timeline]
        built = [item for item in libraries if _has_tree(conn, item.id)]
        if built and not _has_articles(conn, dated):
            return RedirectResponse(f"/sources/{built[0].id}/tree", status_code=302)
        scoped = dated or scoped
        jump = parse_day(request.query_params.get("date"))
        if jump is not None:
            return _jump_to_day(
                conn, scoped, jump, settings, f"/authors/{author}", owner_only=True, source=chosen or ""
            )
        counts, plan, rows = _load_feed(conn, scoped, settings, _page_arg(request), owner_only=True)
        stats = queries.source_stats(conn, scoped)
        official = all(source.kind in OFFICIAL_KINDS for source in author_sources)
        companies = queries.top_companies(conn, scoped, 200 if official else 12)
        banner = queries.sample_state(conn, [source.id for source in sources])
        days = _feed_days(conn, rows, by_id, settings)
    firsts = [row["first_at"] for row in stats.values() if row["first_at"]]
    lasts = [row["last_at"] for row in stats.values() if row["last_at"]]
    shown_sources = [by_id[item_id] for item_id in scoped]
    return render_page(
        request,
        "author.html",
        {
            "nav": "authors",
            "title": author,
            "author_name": author,
            "author_sources": author_sources,
            "official": official,
            "sources": sources,
            "active_source": chosen or "",
            "days": days,
            "day_scope": _query_string(author=author, source=chosen or ""),
            "first": format_date(min(firsts), settings.display_timezone) if firsts else "",
            "last": format_date(max(lasts), settings.display_timezone) if lasts else "",
            "companies": companies,
            "page": plan["page"],
            "pages": plan["pages"],
            "total": counts["articles"],
            "dated_days": counts["days"],
            "undated": counts["undated"],
            "sample_banner": banner,
            "link_days": any(item.timeline for item in shown_sources),
        },
    )



def _has_articles(conn, source_ids: list[str]) -> bool:
    if not source_ids:
        return False
    row = conn.execute(
        "SELECT 1 FROM articles WHERE source_id = ANY(%s) AND duplicate_of IS NULL LIMIT 1", (source_ids,)
    ).fetchone()
    return row is not None


def _has_tree(conn, source_id: str) -> bool:
    """目录树建过（research-doc-tree）才跳过去；没建过还是列文章。"""
    row = conn.execute(
        "SELECT 1 FROM doc_tree t JOIN articles a ON a.id = t.article_id WHERE a.source_id = %s LIMIT 1",
        (source_id,),
    ).fetchone()
    return row is not None


QUOTED_SPAN = 6  # ?chunk=A&to=B 一次最多标几块（检索的一个片段）


def _clean_library(body_md: str, hashes: list[tuple[str, str]]) -> str:
    return clean_markdown(body_md, EMPTY_PROFILE, dict(hashes), drop_cta=False)


def _excerpt(article_id: int, shown_md: str, quoted, targets, section: int | None) -> dict | None:
    """节选页要渲染的那一段，连同页面上的章节导航。定位不到就返回 None，照旧整页。"""
    outline = PAGES.call("outline", build_outline, shown_md)
    sections = outline.sections
    if not sections:
        return None
    chunk_text = ""
    if quoted is not None:
        targets = targets or [(quoted["body"], None)]
        chunk_text, occurrence = targets[0]
        first = locate(outline, chunk_text, quoted.get("heading") or "", occurrence)
        if first is None:
            return None
        last = locate(outline, targets[-1][0], occurrence=targets[-1][1]) if len(targets) > 1 else first
        if last is None or last < first:
            last = first
    elif section is not None and 0 <= section < len(sections):
        first = last = section
    else:
        return None
    view = excerpt_window(shown_md, outline, first, last, chunk_text)
    base = f"/articles/{article_id}"
    toc = [
        {"index": index, "level": item.level, "title": item.title, "current": view.first <= index <= view.last}
        for index, item in enumerate(sections) if item.title
    ]
    full = base + (_quoted_query(quoted, None) if quoted is not None else "")
    return {
        "md": view.md,
        # 节内也截短时，前面省略过几段未知；窗口里仍有多处候选则交回引用框。
        "targets": [
            (text, None if view.trimmed else local_occurrence(outline, view.first, text, occurrence))
            for text, occurrence in targets
        ],
        "path": [{"index": index, "title": title} for index, title in excerpt_path(outline, view.first)],
        "number": view.first + 1,
        "total": len(sections),
        "prev": f"{base}?section={view.first - 1}" if view.first > 0 else "",
        "next": f"{base}?section={view.last + 1}" if view.last + 1 < len(sections) else "",
        "full": full + ("&" if "?" in full else "?") + "full=1",
        "whole": f"{base}?section={view.first}" if view.trimmed else "",
        "toc": toc if len(toc) > 1 else [],
        "base": base,
    }


def _quoted_query(quoted, request: Request | None) -> str:
    if quoted is None:
        return ""
    query = f"?chunk={quoted['ord']}"
    if request is None:
        upto = quoted.get("to")
    else:
        upto = parse_int(request.query_params.get("to"))
    if upto is not None and quoted["ord"] < upto < quoted["ord"] + QUOTED_SPAN:
        query += f"&to={upto}"
    return query


def _quoted_range(rows, wanted: int, upto: int | None, guests: list[str]):
    """?chunk=A&to=B：A 到 B 这几块（同一语言、连着的块号），连同各自在同文字块里是第几处。

    返回 (顶上引用框用的那一块, [(块的字, 第几处)])。B 省略或不对就只有 A 一块。
    读者评论那几块不引（正文页的评论区不显示它们）。
    """
    rows = list(rows)
    first = next((row for row in rows if row["ord"] == wanted), None)
    if first is None or guest_comment_chunk(first, guests):
        return None, []
    lang = first.get("lang") or ""
    same = [row for row in rows if (row.get("lang") or "") == lang]
    last = upto if upto is not None and wanted <= upto < wanted + QUOTED_SPAN else wanted
    picked = [row for row in same if wanted <= row["ord"] <= last and not guest_comment_chunk(row, guests)]
    bodies = [row["body"] or "" for row in same]
    targets = []
    for row in picked:
        index = next(i for i, other in enumerate(same) if other["ord"] == row["ord"])
        targets.append((row["body"] or "", lambda index=index: occurrence_of(bodies, index)))
    quoted = dict(first)
    if len(picked) > 1:
        quoted["body"] = "\n".join(row["body"] or "" for row in picked)
        quoted["to"] = picked[-1]["ord"]
    return quoted, targets


def _article_view(request: Request, article_id: int, mode: str):
    """mode: auto | zh | pairs | original。auto 有对照则对照，否则单语。"""
    settings = request.app.state.settings
    chunk_arg = request.query_params.get("chunk")
    with database(request) as conn:
        sources = active_sources(request, conn)
        ids = [source.id for source in sources]
        by_id = _source_map(sources)
        article = queries.get_article(conn, article_id, ids)
        if article is None:
            raise HTTPException(status_code=404)
        source = by_id[article["source_id"]]
        if is_filing(article["raw_meta"]):
            return _filing_view(request, conn, article, source, sources)
        images = queries.article_images(conn, article_id)
        if article["duplicate_of"] is None:
            # 这一篇的图片文字若还是原始识别行，先整理（不调模型）。不扫别的文章。
            new_hash = refresh_article_ocr(conn, article_id)
            if new_hash != (article.get("ocr_hash") or ""):
                article = {**article, "ocr_hash": new_hash}
        digest = queries.digests_for(conn, [article_id]).get(article_id)
        hidden = is_hidden(article["raw_meta"])
        hidden_reason = str((article["raw_meta"] or {}).get("hidden") or "")
        # 只用来把估错位置的图挪回去；图本来就在原文位置的来源不挪。
        ocr_texts = (
            queries.image_ocr_texts(conn, article_id)
            if images_placed_by_estimate(source.kind, article["raw_meta"])
            else {}
        )
        quoted = None
        quoted_targets: list[tuple[str, object]] = []
        original_chunks = 0
        section_arg = parse_int(request.query_params.get("section"))
        wanted = parse_int(chunk_arg) if chunk_arg is not None else None
        if wanted is not None and wanted >= 0:
            # 图片文字块切的时候就排好了（一行一条，说话人是识图标好的），原样显示。
            # 还没清的旧帖，评论那几块里有读者的评论和昵称，正文页的评论区不显示它们，这里也不引。
            guests = guest_comment_authors(article["body_md"] or "", source_owners(source)) or []
            chunk_rows = queries.article_chunks(conn, article_id)
            original_chunks = sum(1 for row in chunk_rows if not (row.get("lang") or ""))
            quoted, quoted_targets = _quoted_range(
                chunk_rows, wanted, parse_int(request.query_params.get("to")), guests,
            )
        elif section_arg is not None:
            original_chunks = queries.original_chunk_count(conn, article_id)
        banner = queries.sample_state(conn, ids)
        chat_asked = queries.recent_article_questions(conn, article_id, 3)
        translation = queries.get_translation(conn, article_id)
        elsewhere = [
            {"id": row["id"], "source": by_id[row["source_id"]].name}
            for row in queries.same_article_elsewhere(conn, article_id, article["duplicate_of"], ids)
            if row["source_id"] in by_id
        ]
        revised = revision_log.label(revision_log.summary(conn, [article_id]).get(article_id))
        others = same_period(conn, article_id, None, by_id, settings) if article["duplicate_of"] is None else []
        parent = str((article["raw_meta"] or {}).get("parent") or "")
        zh_blob = (translation or {}).get("body_html") or ""
        link_index = None
        if ".md" in (article["body_md"] or "").lower() or ".md" in zh_blob.lower():
            link_index = load_md_index(conn, article["source_id"])
        # 正文显示前去掉归档头、引流尾巴、二维码和文末招募。库里的 body_md 不改。HTML 同样洗。
        # 明显错字在 render_body→present_article_text 再洗一遍（幂等）；此处提前洗是为了标题和 strip 标题一致。
        if original_chunks > EXCERPT_MIN_CHUNKS and source.kind in LIBRARY_KINDS:
            # 超长的资料：清洗结果按正文和图片哈希缓存，节选页才快得起来（几百万字洗一遍要 0.2 到 0.4 秒）。
            # 资料库来源不按来源学模板（profile 是空的），清洗只看这两样输入。
            shown_md = polish_display_text(PAGES.call(
                "clean-library", _clean_library, article["body_md"] or "",
                sorted(image_hashes(conn, article_id).items()),
            ))
        else:
            shown_md = polish_display_text(clean_article(conn, article_id, article["source_id"], article["body_md"]))
        display_title = shorten_long_title(article["title"] or "", article.get("body_text") or "")
        if repairs_source(source.id, source.kind) and title_needs_repair(
            display_title or "", article.get("body_text") or ""
        ):
            material = queries.title_materials(conn, [article_id]).get(article_id) or {}
            display_title = zsxq_display_title(
                display_title or "",
                body=article.get("body_text") or material.get("body_text") or "",
                summary=(digest or {}).get("summary") or "",
                ocr=material.get("ocr_text") or "",
                when=format_date(article["published_at"], settings.display_timezone),
                owners=source_owners(source),
            )
        display_title = polish_display_text(display_title or "")
        original_title = polish_display_text(article["title"] or "")
        if display_title != original_title:
            # 页面换了标题（1273「2026年9月1日」换成正文那句）：正文开头导出的旧标题行也不要，
            # 不然换下来的半句或日期会在正文顶上变成一个大标题。
            shown_md = strip_duplicate_title(shown_md, original_title)
        # 单看原文时（没有译文，或点了「原文」）：导出时写了两遍的引文、列表项收成一份（nested_copies），
        # Stratechery 每日更新开头结尾的套话不显示（housekeeping），2026 网页导出一个文本节点一行的拼回段落
        # （web_export）。对照按位置配，译文是照着整篇原文译的，原文不收、不拼。
        # 超长文带着 ?chunk= 或 ?section= 打开：只渲染那一节（节选页）。下面收副本、拼行只做这一段，
        # 几百万字的全文收一遍副本要一秒多。
        excerpt_view = None
        if (not zh_blob and (article["raw_meta"] or {}).get("format") != "html"
                and request.query_params.get("full") is None
                and original_chunks > EXCERPT_MIN_CHUNKS
                and (not (quoted or {}).get("lang") if quoted is not None else section_arg is not None)):
            excerpt_view = _excerpt(article_id, shown_md, quoted, quoted_targets, section_arg)
            if excerpt_view is not None:
                shown_md = excerpt_view.pop("md")
                quoted_targets = excerpt_view.pop("targets")
        if mode == "original" or not zh_blob:
            shown_md = strip_housekeeping(fold_nested_copies(shown_md))
            if is_web_export(article["body_md"] or ""):
                shown_md = join_web_export_lines(shown_md)
    fmt = (article["raw_meta"] or {}).get("format")
    owners = source_owners(source)

    def render_canonical(mapping: dict[str, str]) -> str:
        # render_body 之后、stamp_paragraph_ids 之前改相对 .md 链接。prepare/finish 里就是这个顺序。
        return canonical_body_html(shown_md, display_title, mapping, fmt, owners=owners)

    # 下载来的外链图不算进译文回执：对照按不带这些图的原文核验，译文里的占位换成图再配对（remote_media）。
    paired_view = bool(zh_blob) and mode != "original"
    canonical_original, pairing = bilingual_sources(
        render_canonical, images, zh_blob if paired_view else "", (translation or {}).get("provenance"),
    )
    display_original = finish_html(canonical_original, link_index, parent)
    pair_original = (display_original if pairing.original == canonical_original
                     else finish_html(pairing.original, link_index, parent))
    # 阅读页留原图。ocr_texts 不铺进正文；摘要、观点、问这篇和检索另读 image_texts。
    original_html = inline_image_ocr(
        display_original,
        ocr_texts,
        host=source.author,
    )

    has_translation = bool(translation and translation.get("body_html"))
    # 原文已改、译文 hash 对不上时仍可展示旧译文，但标 incomplete
    translation_complete = bool(
        translation
        and translation.get("complete")
        and translation.get("content_hash") == article.get("content_hash")
    )
    # 译文是模型写的 HTML，和原文一样过一遍白名单。
    zh_source = pairing.translated if paired_view else zh_blob
    zh_html = finish_html(sanitize_html(zh_source), link_index, parent) if has_translation else None
    pair_translated = zh_html
    if zh_html:
        # 「只看中文」整篇读：按句切开译的长段并回一段，不再一句一行。对照页要逐叶配对，用上面没并的那份，
        # 在 article_pairs 里按原文分组另并。
        zh_html = finish_html(sanitize_html(join_split_paragraphs(zh_source)), link_index, parent)
        if mode == "zh":
            # 导出写了两遍的引文、列表项、脚注：和原文页、对照页一样收成一份。在原文上认，再按位置收中文。
            # 连着写两遍的同一张图只留一张。
            zh_html = PAGES.call("zh-copies", _fold_zh_copies, pair_original, zh_html)
        zh_html = inline_image_ocr(zh_html, ocr_texts, host=source.author)
    # 引用的那一块：在正文里找到它覆盖的段落，高亮并滚过去；找不到才用顶上的框。
    quoted_lang = (quoted or {}).get("lang") or ""
    quoted_marked = False
    # 点了「原文」时原文已经收过重复（上面），和译文配不上，也用不着对照。只看中文页有中文时也不显示对照，不算。
    paired = has_translation and zh_html and mode not in {"original", "zh"}
    # 同样的输入同样的结果，按输入的哈希缓存（render_cache）。
    pair_display = PAGES.call(
        "pairs", article_pairs,
        pair_original, pair_translated, provenance=translation.get("provenance"),
        canonical_source=pairing.check, canonical_target=translation["body_html"],
        ocr_texts=ocr_texts, host=source.author,
    ) if paired else None
    raw_pairs = pair_display.pairs if pair_display else None
    pairs = None
    if raw_pairs:
        if quoted is not None and quoted_lang in {"", "zh"}:
            from dataclasses import replace

            # 各对的这一侧连起来当一整页找：一块常跨好几对。
            side = "en" if quoted_lang == "" else "zh"
            sides = [getattr(pair, side) or "" for pair in raw_pairs]
            marked_sides, quoted_marked = mark_quoted_parts(sides, quoted_targets)
            raw_pairs = [
                replace(pair, **{side: value}) if value != before else pair
                for pair, value, before in zip(raw_pairs, marked_sides, sides, strict=True)
            ]
        pairs = [
            {
                "en": _reading_html(request, source.kind, p.en),
                "zh": _reading_html(request, source.kind, p.zh) if p.zh else None,
                "anchor": p.anchor,
                "repeat_of": p.repeat_of,
            }
            for p in raw_pairs
        ]

    # 没有对照时标单语正文。有对照就只标对照（上面），几百万字的页面不多拆一遍。
    if not pairs and quoted is not None and quoted_lang == "" and not (mode == "zh" and zh_html):
        (original_html,), quoted_marked = mark_quoted_parts([original_html], quoted_targets)
    elif not pairs and quoted is not None and quoted_lang == "zh" and zh_html and mode != "original":
        (zh_html,), quoted_marked = mark_quoted_parts([zh_html], quoted_targets)

    if mode == "original":
        body_language = "original"
    elif mode == "zh":
        body_language = "zh" if zh_html else "original"
    elif mode == "pairs":
        body_language = "pairs" if pairs else ("zh" if zh_html else "original")
    else:
        body_language = "pairs" if pairs else ("zh" if zh_html else "original")

    if body_language == "pairs":
        body_html = None
    elif body_language == "zh":
        body_html = _reading_html(request, source.kind, zh_html) if zh_html else None
    else:
        body_html = _reading_html(request, source.kind, original_html)
    # 高亮的段落这一页上看得见才算：只看中文时，原文里标的那段不显示。
    if quoted_marked and body_language != "pairs":
        quoted_marked = (body_language == "zh") == (quoted_lang == "zh")

    meta = article["raw_meta"] or {}
    shown, known = resolve_feed_instant(
        article["published_at"],
        clock_hint=meta.get("create_time"),
        date_source=meta.get("date_source") or "",
        time_known=meta.get("time_known"),
        zone=settings.display_timezone,
    )
    return render_page(
        request,
        "article.html",
        {
            "nav": "archive",
            "title": display_title,
            "display_title": display_title,
            "article": article,
            "source": source,
            "guest": (article["raw_meta"] or {}).get("poster_role") == "guest",
            "poster_name": (article["raw_meta"] or {}).get("poster_name") or "",
            "date": format_date(article["published_at"], settings.display_timezone),
            "time": format_clock(shown, settings.display_timezone) if known else "",
            "iso": (
                format_iso(shown, settings.display_timezone)
                if known
                else day_key(article["published_at"], settings.display_timezone)
            ),
            "relative": relative_label(shown or article["published_at"], settings.display_timezone),
            "body_html": body_html,
            "body_language": body_language,
            "has_translation": has_translation,
            "translation_complete": translation_complete,
            "pair_correspondence": pair_display.correspondence if pair_display else "",
            "pairs": pairs or [],
            "pair_notice": pair_display.notice if pair_display else "",
            "title_zh": (translation or {}).get("title_zh") or "",
            "quoted": quoted,
            "quoted_marked": quoted_marked,
            "excerpt": excerpt_view,
            # 切换对照、中文、原文时带着落点，不然切过去就回到页面顶上。
            "quoted_query": _quoted_query(quoted, request),
            # 点进文章先看总结：有摘要就放在正文前面。
            "digest_summary": (digest or {}).get("summary") or "",
            "digest_points": _digest_points(digest, limit=6) if digest else [],
            "hidden": hidden,
            "hidden_reason": hidden_reason,
            "elsewhere": elsewhere,
            "revised": revised,
            "same_period": others,
            "tree_back": f"/sources/{source.id}/tree/{article['id']}" if source.kind == "feishu" else "",
            "sources": sources,
            "sample_banner": banner,
            "ask_models": ask_model_menu(settings),
            "chat_suggestions": _chat_suggestions(chat_asked),
        },
    )


def _filing_view(request: Request, conn, article, source, sources):
    """财报的阅读页。字、表格照库里的原样排，不洗、不改错字；带 ?chunk= 时直接标出那一段盖住的几行。"""
    settings = request.app.state.settings
    meta = article["raw_meta"] or {}
    parts = parse_filing(article["body_md"] or "")
    wanted = parse_int(request.query_params.get("chunk"))
    quoted = None
    marked: set[tuple[int, int]] = set()
    if wanted is not None and wanted >= 0:
        rows = queries.article_chunks(conn, article["id"])
        quoted, targets = _quoted_range(rows, wanted, parse_int(request.query_params.get("to")), [])
        marked = filing_spots(parts, [text for text, _occurrence in targets])
    digest = queries.digests_for(conn, [article["id"]]).get(article["id"])
    known = bool(meta.get("time_known"))
    zone = settings.display_timezone
    return render_page(
        request,
        "article.html",
        {
            "nav": "archive",
            "title": article["title"],
            "display_title": article["title"],
            "article": article,
            "source": source,
            "date": format_date(article["published_at"], zone),
            "time": format_clock(article["published_at"], zone) if known else "",
            "iso": format_iso(article["published_at"], zone) if known else day_key(article["published_at"], zone),
            "relative": relative_label(article["published_at"], zone),
            "body_html": Markup(filing_html(parts, marked)),
            "body_language": "original",
            "filing": {"url": meta.get("url") or "", "pages": meta.get("pages") or 0},
            "quoted": quoted,
            "quoted_marked": bool(marked),
            "digest_summary": (digest or {}).get("summary") or "",
            "digest_points": _digest_points(digest, limit=6) if digest else [],
            "sources": sources,
            "sample_banner": queries.sample_state(conn, [item.id for item in sources]),
            "ask_models": ask_model_menu(settings),
            "chat_suggestions": _chat_suggestions(
                queries.recent_article_questions(conn, article["id"], 3), FILING_STARTERS
            ),
        },
    )


def _fold_zh_copies(pair_original: str, zh_html: str) -> str:
    return drop_repeated_images(fold_translated_copies(pair_original, zh_html))


@router.get("/articles/{article_id}")
def article_page(request: Request, article_id: int):
    return _article_view(request, article_id, "auto")


@router.get("/articles/{article_id}/zh")
def article_page_zh(request: Request, article_id: int):
    return _article_view(request, article_id, "zh")


@router.get("/articles/{article_id}/original")
def article_page_original(request: Request, article_id: int):
    return _article_view(request, article_id, "original")


# 文章页问库还没问时摆出来的几题：这篇以前「只问这篇」问过的在前，不够三题用通用的补上。都按「只问这篇」填进输入框。
# 通用的几题要对哪篇都说得通：短帖、群聊截图、没提公司的文章也一样。
CHAT_STARTERS = ("这篇的核心观点是什么？", "作者的判断依据有哪些？", "作者看好什么、担心什么？")
FILING_STARTERS = ("收入和利润为什么变化？", "哪块业务在增长、哪块在下滑？", "存货、应收款和现金流有什么变化？")


def _chat_suggestions(asked: list[str], starters: tuple[str, ...] = CHAT_STARTERS) -> list[dict]:
    picked = [{"question": question, "asked": True} for question in asked if len(question) <= 60][:3]
    for question in starters:
        if len(picked) >= 3:
            break
        if all(item["question"] != question for item in picked):
            picked.append({"question": question, "asked": False})
    return picked


def _reading_html(request: Request, source_kind: str, html: str) -> Markup:
    """阅读页正文交给模板前的最后一步：图滚到附近才下，补上宽高，竖长截图按手机屏宽显示。"""
    if source_kind == "feishu":
        html = mark_feishu_pdf_html(html)
    return Markup(size_images(lazy_images(html), request.app.state.settings.data_dir / "images"))


def _tree_body(request: Request, conn, article, source):
    source_id = source.id
    images = queries.article_images(conn, article["id"])
    mapping = {row["original_ref"]: f"/media/{row['storage_path']}" for row in images}
    fmt = (article["raw_meta"] or {}).get("format")
    parent = str((article["raw_meta"] or {}).get("parent") or "")
    link_index = load_md_index(conn, source_id) if ".md" in (article["body_md"] or "").lower() else None
    shown_md = polish_display_text(clean_article(conn, article["id"], source_id, article["body_md"]))
    html = prepare_body_html(shown_md, polish_display_text(article["title"] or ""), mapping, fmt, link_index, parent)
    # 目录右侧也是阅读：留原图，不把识图文字换进去。飞书的图本来就在原文位置，不挪。
    if not images_placed_by_estimate(source.kind, article["raw_meta"]):
        return _reading_html(request, source.kind, html)
    return _reading_html(request, source.kind, inline_image_ocr(html, queries.image_ocr_texts(conn, article["id"])))


def _source_tree(request: Request, source_id: str, article_id: int | None):
    """飞书目录：左边可折叠的树，右边正文。树要先跑 research-doc-tree。"""
    with database(request) as conn:
        sources = active_sources(request, conn)
        source = _source_map(sources).get(source_id)
        # 只有按目录导入的来源（飞书）有目录页。别的来源走这里会绕开文章页的处理：
        # 星球帖的评论区不按星主过滤，读者的评论和昵称会露出来。
        if source is None or source.kind not in DOCUMENT_TREE_KINDS:
            raise HTTPException(status_code=404)
        # 目录里也不列网站不展示的那几篇（网友帖、「图片」评论壳），它们下面的子篇跟着不列。
        rows = [row for row in load_tree_rows(conn, source_id) if not hide_from_site(row["raw_meta"], row["title"])]
        parents = {row["parent_id"] for row in rows if row["parent_id"] is not None}
        root, orphans = arrange_tree(rows)
        if source.kind == "feishu":
            root, orphans = filter_library_tree(root, orphans)
        current = article_id
        if current is None and root is not None:
            current = root["id"]
        article = None
        body_html = None
        if current is not None:
            article = queries.get_article(conn, current, [source_id])
            if article is None:
                raise HTTPException(status_code=404)
            body_html = _tree_body(request, conn, article, source)
        if root is not None:
            mark_open(root, current)
        for node in orphans:
            mark_open(node, current)
    return render_page(
        request,
        "tree.html",
        {
            "nav": "tree",
            "title": article["title"] if article else source.name,
            "source": source,
            "sources": sources,
            "active_source": source.id,
            "root": root,
            "orphans": orphans,
            "article": article,
            "body_html": body_html,
            "has_children": current in parents,
        },
    )


@router.get("/sources/{source_id}/tree")
def source_tree(request: Request, source_id: str):
    return _source_tree(request, source_id, None)


@router.get("/sources/{source_id}/tree/{article_id}")
def source_tree_article(request: Request, source_id: str, article_id: int):
    return _source_tree(request, source_id, article_id)


@router.get("/articles/{article_id}/revisions")
def article_revisions(request: Request, article_id: int):
    """这篇的各个版本：改稿前的旧版，和后来导入时拦下的删稿、截短版，每版和它后面那版比。"""
    settings = request.app.state.settings
    with database(request) as conn:
        sources = active_sources(request, conn)
        ids = [source.id for source in sources]
        article = queries.get_article(conn, article_id, ids)
        if article is None:
            raise HTTPException(status_code=404)
        rows = revision_log.versions(conn, article)
        banner = queries.sample_state(conn, ids)
    current = rows[0]
    previous = [row for row in rows[1:] if row["kind"] == "previous"]
    held = [row for row in rows[1:] if row["kind"] == "held"]
    zone = settings.display_timezone
    entries = []
    for row in held:
        reason = revision_log.REASONS.get(row["reason"], "后来的版本")
        entries.append(
            {
                "label": f"{reason}（{format_date(row['created_at'], zone)} 导入时拦下，没有替换）",
                "blocks": revision_log.diff_blocks(current["body_text"], row["body_text"]),
                "title_change": (current["title"], row["title"]) if row["title"] != current["title"] else None,
            }
        )
    newer = current
    for row in previous:
        entries.append(
            {
                "label": f"{format_date(row['created_at'], zone)} 被替换前的旧版 → 替换后",
                "blocks": revision_log.diff_blocks(row["body_text"], newer["body_text"]),
                "title_change": (row["title"], newer["title"]) if row["title"] != newer["title"] else None,
            }
        )
        newer = row
    return render_page(
        request,
        "revisions.html",
        {
            "nav": "archive",
            "title": f"改动：{article['title']}",
            "article": article,
            "entries": entries,
            "sources": sources,
            "sample_banner": banner,
        },
    )


DUPLICATES_PAGE_SIZE = 30


@router.get("/duplicates")
def duplicates_page(request: Request):
    """认出来的重复：主版本和指向它的几份，重合比例，认错了点「不是同一篇」。"""
    settings = request.app.state.settings
    raw_article = request.query_params.get("article") or ""
    only = parse_int(raw_article)
    with database(request) as conn:
        sources = active_sources(request, conn)
        ids = [source.id for source in sources]
        by_id = _source_map(sources)
        total = queries.count_duplicate_groups(conn, ids, only)
        page, pages, offset = page_window(total, _page_arg(request), DUPLICATES_PAGE_SIZE)
        groups = queries.duplicate_groups(conn, ids, DUPLICATES_PAGE_SIZE, offset, only)
        banner = queries.sample_state(conn, ids)
        zone = settings.display_timezone
        titles = display_titles(
            conn, [row for group in groups for row in (group["canonical"], *group["duplicates"])], by_id, zone
        )
    shown = []
    for group in groups:
        canonical = group["canonical"]
        items = []
        for row in group["duplicates"]:
            overlap = duplicate_similarity(canonical["body_text"], row["body_text"])
            items.append(
                {
                    "id": row["id"],
                    "title": titles[row["id"]],
                    "source": by_id[row["source_id"]].name if row["source_id"] in by_id else row["source_id"],
                    "date": format_date(row["published_at"], zone),
                    "marked": format_date(row["duplicate_marked_at"], zone) if row["duplicate_marked_at"] else "",
                    "overlap": round(overlap["containment"] * 100),
                    "length": round(overlap["length_ratio"] * 100),
                }
            )
        shown.append(
            {
                "id": canonical["id"],
                "title": titles[canonical["id"]],
                "source": by_id[canonical["source_id"]].name if canonical["source_id"] in by_id else "",
                "date": format_date(canonical["published_at"], zone),
                "items": items,
            }
        )
    return render_page(
        request,
        "duplicates.html",
        {
            "nav": "archive",
            "title": "重复文章",
            "groups": shown,
            "only": only,
            "page": page,
            "pages": pages,
            "total": total,
            "sources": sources,
            "sample_banner": banner,
        },
    )


@router.post("/duplicates/{article_id}/separate")
def duplicates_separate(request: Request, article_id: int):
    """认错了：这篇不是同一篇。以后不再参与认重复，段落块和提及恢复。"""
    if not _same_origin(request):
        raise HTTPException(status_code=403)
    back = request.query_params.get("back") or ""
    with database(request) as conn:
        sources = active_sources(request, conn)
        if queries.get_article(conn, article_id, [source.id for source in sources]) is None:
            raise HTTPException(status_code=404)
        separate_duplicate(conn, article_id, CompanyMatcher(load_company_rows(conn)))
    target = f"/duplicates?article={back}" if back.isdigit() else "/duplicates"
    return RedirectResponse(target, status_code=303)



_SNIPPET_TEXT = re.compile(r"[0-9A-Za-z一-鿿]+")


def _snippet_key(snippet: Markup) -> tuple | None:
    """只比读者能看到的摘录；标点可以不同，数字的单位和正负仍须相符。"""
    plain = snippet.striptags()
    text = "".join(_SNIPPET_TEXT.findall(plain)).lower()
    if len(text) < 30:
        return None
    # 摘录会把换行压成空格。仅在比对表格摘录时，把右括号后的空格也当成可能的行尾，
    # 免得最后一列的 (5,867) 紧接下一行行名时又和 5,867 合并。引文核对仍读取原始行。
    numeric_text = re.sub(r"(?<=[)）]) +", "\n", plain) if "|" in plain else plain
    return text, numeric_signature(numeric_text)


def _card_snippets(hit, query: str, terms, groups, shown: set[tuple]):
    """一张卡片上的摘录（最多两段）和卡片链接指向的那一段。

    摘录是命中最集中处前后的一小段。相邻两块有几句重叠，命中常落在重叠处，同一篇的两段摘录就一字不差；
    几篇文章里同一段话前后多了几个字，整块认不出重复，截出来的摘录却一样。按显示出来的字比：
    这一页已经显示过的换这篇下一段备选（hit.spare），都显示过就照旧摘第一段。shown 记着这一页显示过的摘录。
    """
    picked = []
    for passage in [*hit.passages, *hit.spare]:
        snippet = highlight_snippet(polish_display_text(passage.body), query, terms=terms, groups=groups)
        key = _snippet_key(snippet)
        if key and key in shown:
            continue
        picked.append((passage, snippet))
        if key:
            shown.add(key)
        if len(picked) >= 2:
            break
    if not picked and hit.passages:
        first = hit.passages[0]
        picked = [(first, highlight_snippet(polish_display_text(first.body), query, terms=terms, groups=groups))]
    return [snippet for _, snippet in picked], (picked[0][0] if picked else None)


def _search_scope_links(base: dict, source: str) -> dict:
    """切范围只撤下点选的条件；问库沿用同一篇、作者、来源和时段。"""
    params = {**base, "source": source}
    return {
        "clear_scope_query": _query_string(**{k: v for k, v in params.items() if k not in {"from", "to", "author"}}),
        "clear_company_query": _query_string(**{k: v for k, v in params.items() if k != "company"}),
        "ask_query": _query_string(**{k: v for k, v in params.items() if k not in {"view", "sort"}}),
    }


def _source_tabs(sources, facet_ids, full: dict, listed: dict, selected: str) -> tuple[list[dict], int | None]:
    """来源那一排标签：[{id, name, count}]，和「全部来源」后面的篇数。是 None 的只写名字，不写数。

    full 是词写全的篇数（文章级全文索引数的），listed 是列表里真列出来的篇数，取两边大的。整句话问的，常常没有
    一篇把词写全，列表里却按意思找到几十篇：只看 full 会写着 0 篇，也点不到任何一个来源。

    选了一个来源以后只在它里面找，别的来源列得出几篇不知道：它列出来的比词写全的多，总数就不写；比全库词写全的
    加起来还多（整句话问的），别的来源也只写名字。
    """
    own = listed.get(selected, 0) if selected else 0
    unsure = own > full.get(selected, 0)
    names_only = unsure and own > sum(full.values())
    tabs = [
        {
            "id": source.id,
            "name": source.name,
            "count": None if names_only and source.id != selected
            else max(full.get(source.id, 0), listed.get(source.id, 0)),
        }
        for source in sources if source.id in facet_ids
    ]
    return tabs, None if unsure else sum(tab["count"] for tab in tabs)


def _search_page_redirect(request, page: int):
    """书签里的页码超出现在的结果时，重新取最后一页的内容。"""
    query = request.url.include_query_params(page=page).query
    return RedirectResponse(f"/search?{query}", status_code=303)


@router.get("/search")
def search_page(request: Request):
    settings = request.app.state.settings
    query = request.query_params.get("q", "").strip()[:120]
    with database(request) as conn:
        sources = active_sources(request, conn)
        ids = [source.id for source in sources]
        by_id = _source_map(sources)
        scope, info = resolve_scope(request.query_params, sources, empty_intersection=True)
        # 来源分面的计数不受当前所选来源影响，否则切到一个来源后别的来源都显示 0。
        facet_scope, _ = resolve_scope(request.query_params, sources, ignore_source=True)
        banner = queries.sample_state(conn, ids)
        company = queries.get_company(conn, scope.company_id) if scope.company_id is not None else None
        if scope.company_id is not None and company is None:
            raise HTTPException(status_code=404)
        has_filter = bool(info["author"] or info["company"] or info["from"] or info["to"])
        page = _page_arg(request)
        found = None
        count_map: dict[str, int] = {}
        listed_map: dict[str, int] = {}
        semantic_note = ""
        # 检索页默认按片段列（专门讲这件事的那一段，点了直达）；view=article 是原来的一篇一张卡片。
        view = "article" if request.query_params.get("view") == "article" else "passage"
        by_position = request.query_params.get("sort") != "score"
        if query and view == "passage":
            fragment_page = _fragment_page(
                request, conn, query, scope, facet_scope, info, sources, by_id, banner, company,
                has_filter, page, by_position,
            )
            # 只写了作者名、没有要找的词时照旧按文章列（这位作者的文章）。
            if fragment_page is not None:
                return fragment_page
        if query:
            found = search_articles(
                conn, query, scope, sources, limit=SEARCH_PAGE_SIZE, offset=(page - 1) * SEARCH_PAGE_SIZE
            )
            if found.query and found.query.terms and found.scope == facet_scope:
                # 没选来源时分面的范围就是检索数过的范围，同一条计数不再查第二遍。
                count_map = dict(found.counts)
            elif found.query and found.query.terms:
                count_map = full_match_counts(conn, found.query, facet_scope)
                # 所选来源的数用检索时补过的（列表里排到、文章级索引数不到的也算），和上面的总数一致。
                for source_id, number in found.counts.items():
                    count_map[source_id] = max(count_map.get(source_id, 0), number)
            else:
                count_map = dict(found.counts)
            listed_map = found.listed
            # 有具体的词才走语义检索；没用上（没配、没算向量、服务连不上）或向量没算完时说一句。
            if found.query and found.query.content_terms:
                semantic_note = embeddings.status_note(conn)
        entity_companies = queries.matching_companies(conn, query) if query and page == 1 else []
        results = []
        terms = found.terms if found else []
        # 摘录窗口放在问的词最集中、最少见的地方（公司名比「商业」重），不停在第一处碰到常见词的地方。
        groups = found.query.snippet_groups() if found and found.query else None
        hits = found.hits if found else []
        # 检索卡片不带正文，星球标题是正文开头截下的半句（没有省略号）时认不出来。先按卡片、文章页那一套
        # 把标题补成整句，再标出命中的词。
        shown = display_titles(
            conn,
            [
                {"id": hit.article_id, "source_id": hit.source_id, "title": hit.title, "published_at": hit.published_at}
                for hit in hits
            ],
            by_id,
            settings.display_timezone,
        )
        shown_snippets: set[tuple] = set()
        for hit in hits:
            snippets, best = _card_snippets(hit, query, terms, groups, shown_snippets)
            row = {"id": hit.article_id, "title": shown[hit.article_id], "published_at": hit.published_at}
            results.append(
                _card(
                    row,
                    by_id[hit.source_id],
                    settings,
                    title=highlight_title(shown[hit.article_id], query, terms=terms),
                    extra={
                        "snippets": snippets,
                        "heading": best.heading if best else "",
                        "chunk": best.ord if best else None,
                        "anchor": best.anchor if best else "",
                        "partial": not hit.full,
                        "semantic": hit.semantic or bool(best and best.semantic_hit),
                    },
                )
            )
        results = _decorate(conn, results)
    total = found.total if found else 0
    available = found.available if found else 0
    # 检索按相关度先取 2000 个段落再排，常见词全部命中的文章比这多，翻页翻不到的要说出来。
    semantic_total = found.semantic if found else 0
    listed = available - (found.partial if found else 0) - semantic_total
    current_page, pages, _offset = page_window(available, page, SEARCH_PAGE_SIZE)
    if current_page != page:
        return _search_page_redirect(request, current_page)
    source_counts, total_all = _source_tabs(
        sources, set(facet_scope.source_ids), count_map, listed_map, info["source"])
    _order, grouped = _author_groups(sources)
    entity_authors = [name for name in grouped if query and (name == query or (len(query) >= 2 and query in name))]
    base = {
        "q": query,
        "author": info["author"],
        "company": info["company"] or "",
        "from": info["from"],
        "to": info["to"],
        "article": scope.article_id,
        "tree": scope.tree_id,
        "view": "article",
        "sort": "score" if scope.article_id and not by_position else "",
    }
    first_partial = next((index for index, item in enumerate(results) if item.get("partial")), None)
    return render_page(
        request,
        "search.html",
        {
            "nav": "search",
            "title": f"搜索 {query}" if query else "检索",
            "query": query,
            "sources": sources,
            "source_counts": source_counts,
            "authors": [by_id[info["source"]].author] if info["source"] else list(grouped),
            "active_source": info["source"],
            "filters": info,
            "has_filter": has_filter,
            "company": company,
            "article_scope": scope.article_id,
            "entity_companies": entity_companies,
            "entity_authors": entity_authors,
            "results": results,
            "first_partial": first_partial,
            "partial_total": found.partial if found else 0,
            "semantic_total": semantic_total,
            "semantic_note": semantic_note,
            "search_terms": terms,
            "total_all": total_all,
            "total": total,
            "listed": listed,
            "page": page,
            "pages": pages,
            "base_query": _query_string(**base),
            "page_query": _query_string(**base, source=info["source"]),
            "view": "article",
            "form_view": view,
            "form_sort": base["sort"],
            "view_query": _query_string(**{**base, "view": ""}, source=info["source"]),
            # 范围浮层里的「清除」：去掉作者和时间，留下搜索词、来源和公司。
            **_search_scope_links(base, info["source"]),
            "sample_banner": banner,
        },
    )


FRAGMENT_SNIPPET = 220  # 片段摘录的字数（3 到 4 行），上线后看手机上一屏几条再调
HEADING_TITLE_MAX = 80  # 章节名比这长就不当卡片标题（手机上 80 字约 5 行）


def _fragment_page(request, conn, query, scope, facet_scope, info, sources, by_id, banner, company, has_filter,
                   page, by_position):
    """检索页按片段列：每条是一篇里专门讲这件事的一段，标题是章节名，摘录约 220 字，可当场展开整段。"""
    settings = request.app.state.settings
    found = search_fragments(
        conn, query, scope, sources, limit=SEARCH_PAGE_SIZE, offset=(page - 1) * SEARCH_PAGE_SIZE,
        by_position=by_position,
    )
    if not (found.query and found.query.terms):
        return None
    count_map: dict[str, int] = {}
    if found.query and found.query.terms:
        count_map = dict(found.counts) if found.scope == facet_scope else full_match_counts(
            conn, found.query, facet_scope)
    semantic_note = embeddings.status_note(conn) if found.query and found.query.content_terms else ""
    terms = found.terms
    groups = found.query.snippet_groups() if found.query else None
    fragments = _drop_guest_blocks(conn, found.fragments, by_id)
    shown = display_titles(
        conn,
        [{"id": f.article_id, "source_id": f.source_id, "title": f.title, "published_at": f.published_at}
         for f in fragments],
        by_id, settings.display_timezone,
    )
    article_scope = scope.article_id
    base = {
        "q": query, "author": info["author"], "company": info["company"] or "",
        "from": info["from"], "to": info["to"], "article": article_scope, "tree": scope.tree_id,
        "sort": "score" if article_scope and not by_position else "",
    }
    results = []
    for fragment in fragments:
        source = by_id[fragment.source_id]
        # 公众号老文章一句话常被切成几段（链接、加粗各占一段），按阅读页同一套规则接回去再显示。
        text = "\n".join(rejoin_chunk_lines(polish_display_text(redact_subscription_links(fragment.text))))
        has_term = any(term and term.lower() in text.lower() for term in terms)
        snippet = highlight_snippet(
            text if has_term else polish_display_text(redact_subscription_links(fragment.peak.body or "")),
            query, radius=FRAGMENT_SNIPPET, terms=terms, groups=groups,
        )
        heading = polish_display_text(fragment.heading or "")
        article_title = shown[fragment.article_id]
        # 章节名当标题；章节名其实是一整段话（飞书笔记把一段正文标成标题，上限 200 字）或者只是「图片里的字」时，
        # 标题用文章名，章节名放到下面一行（单行，放不下省略）。
        heading_as_title = bool(heading) and len(heading) <= HEADING_TITLE_MAX and heading != OCR_HEADING
        row = {"id": fragment.article_id, "title": article_title, "published_at": fragment.published_at}
        card = _card(
            row, source, settings,
            title=highlight_title(heading if heading_as_title else article_title, query, terms=terms),
        )
        card.update({
            "url": fragment.url,
            "article_title": article_title if heading_as_title else "",
            "section": "" if heading_as_title else heading,
            "snippet": snippet,
            "paragraphs": [highlight_full(line, terms) for line in text.split("\n")],
            "chars": fragment.chars,
            "blocks": len(fragment.blocks),
            "semantic": fragment.semantic_hit and not has_term,
            "more": fragment.more,
            "more_url": "/search?" + _query_string(
                **{**base, "article": fragment.article_id}, source=info["source"]
            ),
        })
        results.append(card)
    current_page, pages, _offset = page_window(found.total, page, SEARCH_PAGE_SIZE)
    if current_page != page:
        return _search_page_redirect(request, current_page)
    source_counts, total_all = _source_tabs(
        sources, set(facet_scope.source_ids), count_map, found.listed, info["source"])
    _order, grouped = _author_groups(sources)
    entity_authors = [name for name in grouped if name == query or (len(query) >= 2 and query in name)]
    scoped_title = ""
    if article_scope is not None:
        row = queries.get_article(conn, article_scope, [source.id for source in sources])
        scoped_title = polish_display_text((row or {}).get("title") or "")
    return render_page(
        request,
        "search.html",
        {
            "nav": "search",
            "title": f"搜索 {query}",
            "query": query,
            "view": "passage",
            "sources": sources,
            "source_counts": source_counts,
            "authors": [by_id[info["source"]].author] if info["source"] else list(grouped),
            "active_source": info["source"],
            "filters": info,
            "has_filter": has_filter,
            "company": company,
            "entity_companies": queries.matching_companies(conn, query) if page == 1 and not article_scope else [],
            "entity_authors": entity_authors if not article_scope else [],
            "fragments": results,
            "results": results,
            "fragment_total": found.total,
            "fragment_articles": found.articles,
            "article_scope": article_scope,
            "scoped_title": scoped_title,
            "by_position": by_position,
            "semantic_note": semantic_note,
            "search_terms": terms,
            "total_all": total_all,
            "page": page,
            "pages": pages,
            "base_query": _query_string(**base),
            "page_query": _query_string(**base, source=info["source"]),
            "form_sort": base["sort"],
            "view_query": _query_string(**base, source=info["source"], view="article"),
            "sort_query": _query_string(**{**base, "sort": "score" if by_position else ""}, source=info["source"]),
            **_search_scope_links(base, info["source"]),
            "sample_banner": banner,
        },
    )


def _drop_guest_blocks(conn, fragments, by_id):
    """还没清评论的旧星球帖：读者评论那几块不进片段（文章页和接口也不给），整段都是评论的片段不列。"""
    ids = sorted({f.article_id for f in fragments if by_id[f.source_id].kind == "zsxq"})
    if not ids:
        return fragments
    bodies = {row["id"]: row["body_md"] or "" for row in conn.execute(
        "SELECT id, body_md FROM articles WHERE id = ANY(%s)", (ids,)).fetchall()}
    kept = []
    for fragment in fragments:
        if fragment.article_id in bodies:
            guests = guest_comment_authors(bodies[fragment.article_id], source_owners(by_id[fragment.source_id])) or []
            blocks = [b for b in fragment.blocks if not guest_comment_chunk(
                {"lang": b.lang, "heading": b.heading, "body": b.body}, guests)]
            if not blocks:
                continue
            if len(blocks) != len(fragment.blocks):
                peak = fragment.peak if fragment.peak in blocks else blocks[0]
                fragment = replace(fragment, blocks=blocks, peak=peak)
        kept.append(fragment)
    return kept


COMPANY_SORTS = {"judged": "最近判断", "views": "判断最多", "deep": "文章最多"}


@router.get("/companies")
def companies_page(request: Request):
    """公司列表：每家最近有什么判断、近一年偏多还是偏空。默认按最近一条判断排，还没有判断的排在后面。"""
    settings = request.app.state.settings
    zone = settings.display_timezone
    show_all = request.query_params.get("all") == "1"
    sort = request.query_params.get("sort") or "judged"
    if sort not in COMPANY_SORTS:
        sort = "judged"
    market = request.query_params.get("market") or ""
    with database(request) as conn:
        sources = active_sources(request, conn)
        ids = [source.id for source in authored_sources(sources)]  # 篇数只数作者写的，不数公司自己的财报
        by_id = _source_map(sources)
        rows = queries.list_companies(conn, ids)
        judged = view_marks(conn, ids)
        banner = queries.sample_state(conn, ids)
    newest = {row["company_id"]: row for row in judged if row["newest"]}
    marks = company_brief.index_marks(
        [
            {"company_id": row["company_id"], "stance": row["stance"], "date": format_date(row["published_at"], zone)}
            for row in judged
        ],
        current_month(zone),
    )
    others = []
    hidden = 0
    markets: dict[str, int] = {}
    for row in rows:
        if not show_all and not row["mentions"]:
            hidden += 1
            continue
        markets[row["market"]] = markets.get(row["market"], 0) + 1
        if market and row["market"] != market:
            continue
        aliases = list(row["aliases"] or [])
        if row["name_en"]:
            aliases.append(row["name_en"])
        if row["ticker"]:
            aliases.append(row["ticker"])
        mark = marks.get(row["id"])
        top = newest.get(row["id"])
        source = by_id.get(top["source_id"]) if top else None
        # 日期一栏：有判断的写最近一条判断哪天发的，还没有判断的写最近一次提到它是哪天。
        when = top["published_at"] if top else row["last_at"]
        others.append(
            {
                "id": row["id"],
                "name": row["name_zh"],
                "ticker": row["ticker"] or "未上市",
                "mentions": row["mentions"],
                "deep": row["deep"],
                "views": mark["count"] if mark else 0,
                "chart": mark["chart"] if mark else "",
                "tally": mark["tally"] if mark else [],
                "latest": {"author": source.author if source else "", "judgment": top["judgment"]} if top else None,
                "judged_at": top["published_at"] if top else None,
                "last": format_date(when, zone) if when else "",
                "last_iso": format_iso(when, zone) if when else "",
                "filter": " ".join([row["name_zh"], row["name_en"] or "", row["ticker"] or "", *aliases]),
            }
        )
    others.sort(key=lambda item: item["name"])
    if sort == "views":
        others.sort(key=lambda item: (-item["views"], -item["deep"]))
    elif sort == "deep":
        others.sort(key=lambda item: (-item["deep"], -item["mentions"]))
    else:
        others.sort(
            key=lambda item: (
                bool(item["views"]),
                item["judged_at"] is not None,
                item["judged_at"].timestamp() if item["judged_at"] else 0,
                item["deep"],
                item["mentions"],
            ),
            reverse=True,
        )
    market_order = ["HK", "US", "A", "PRIVATE"]
    market_tabs = [
        {"key": key, "label": market_label(key), "count": markets[key]} for key in market_order if key in markets
    ]
    return render_page(
        request,
        "companies.html",
        {
            "nav": "companies",
            "title": "公司",
            "others": others,
            "show_all": show_all,
            "hidden": hidden,
            "sort": sort,
            "sorts": COMPANY_SORTS,
            "market": market,
            "market_tabs": market_tabs,
            "others_total": sum(markets.values()),
            "list_query": _query_string(all="1" if show_all else "", sort=sort if sort != "judged" else ""),
            "sources": sources,
            "sample_banner": banner,
        },
    )


def _company_tab(params, has_views: bool) -> str:
    """公司页开哪一页。一条判断都没有的公司只有文章。

    没写 tab 的旧链接按带的参数认：筛判断的（views、thesis、stance、vpage）去「判断」，筛文章的（depth、page）
    去「文章」，只带作者的去「判断」看这位作者怎么说，什么都不带是概览。
    """
    if not has_views:
        return "articles"
    tab = params.get("tab") or ""
    if tab in company_brief.TABS:
        return tab
    if any(params.get(key) for key in ("views", "thesis", "stance", "vpage", "mech")):
        return "views"
    if any(params.get(key) for key in ("depth", "page")):
        return "articles"
    return "views" if (params.get("author") or "").strip() else "overview"


@router.get("/companies/{company_id}")
def company_page(request: Request, company_id: int):
    """一家公司。有判断的分三页：概览（各位作者现在怎么看、主要论点）、判断（一条一行）、文章（谁在什么时候谈它）。

    每一页只取自己要的数。判断和论点都是库里现成的，这一页不调模型、也不排队；缺的等夜间任务和手动批量补。
    """
    settings = request.app.state.settings
    zone = settings.display_timezone
    params = request.query_params
    author = (params.get("author") or "").strip()
    with database(request) as conn:
        sources = active_sources(request, conn)
        all_ids = [source.id for source in authored_sources(sources)]
        by_id = _source_map(sources)
        company = queries.get_company(conn, company_id)
        if company is None:
            raise HTTPException(status_code=404)
        _order, grouped = _author_groups(sources)
        if author and author not in grouped:
            raise HTTPException(status_code=404)
        banner = queries.sample_state(conn, all_ids)
        who = _company_authors(queries.company_source_stats(conn, company_id, all_ids), by_id, settings)
        items = retitle_views(conn, view_timeline(conn, company_id, by_id, settings), by_id, zone)
        # 「还有几篇没整理」：判断和文章两页按当前筛的作者算，概览按全部。只数，不排队：夜间任务每晚补一批。
        pending_all = count_view_pending(conn, company_id, all_ids)
        pending = (
            count_view_pending(conn, company_id, [item.id for item in grouped[author]]) if author else pending_all
        )
        # 论点：判断归成的几条，库里现成的。缺了或过期了等 research-theses 重算。
        theses = thesis_map.present(thesis_map.stored(conn, company_id), items, company["name_zh"])
        tab = _company_tab(params, bool(items))
        context = {
            "nav": "companies",
            "title": company["name_zh"],
            "company": company,
            "market": market_label(company["market"]),
            "tab": tab,
            "tabs": company_brief.tabs(company_id, len(items), who["deep_total"]),
            "framework": company_brief.framework_links(company_id, company["name_zh"]),
            "filings": _company_filings(conn, company, sources),
            "active_author": author,
            "views_pending": pending,
            "sources": sources,
            "sample_banner": banner,
        }
        if tab == "articles":
            context.update(who)
            context.update(_company_articles(request, conn, company, by_id, grouped, author))
        elif tab == "views":
            key = params.get("thesis") or ""
            legacy = params.get("views") or ""
            if not key and legacy[:1] == "t":
                # 改版前论点的链接是 ?views=t1。
                key = legacy
            thesis = next((item for item in theses if item["key"] == key), None)
            raw_page = params.get("vpage", "1")
            block = company_brief.judgments(
                thesis_map.mask_unrelated_quotes(items, thesis),
                theses,
                company_id,
                author=author,
                stance=params.get("stance") or "",
                thesis_key=key,
                mechanism=params.get("mech") == "1",
                page=_page_number(raw_page),
            )
            company_brief.decorate_views(block["items"], quote_repeats)
            block.update(pending=pending, pending_author=author)
            context["views"] = block
        else:
            company_brief.decorate_views(items, quote_repeats)
            context.update(company_brief.overview(items, theses, company_id, current_month(zone)))
            context["views_pending"] = pending_all
    return render_page(request, "company.html", context)


FILINGS_SHOWN = 4


def _company_filings(conn, company, sources) -> dict | None:
    """公司页顶上那一行「官方财报」：最近几期，全部有几份。没收这家的财报就没有这一行。"""
    official = [source for source in sources if source.kind in OFFICIAL_KINDS]
    rows = queries.company_filings(conn, int(company["id"]), [source.id for source in official], FILINGS_SHOWN)
    if not rows:
        return None
    name = company["name_zh"]
    return {
        "items": [{"id": row["id"], "label": row["title"].split(name, 1)[-1] or row["title"]} for row in rows],
        "total": rows[0]["total"],
        "author": official[0].author,
    }


def _company_authors(source_stats, by_id: dict, settings) -> dict:
    """「谁在谈」：每位作者深入谈过几篇、一共提到几篇、最近一次深入是哪天。分页标签上的文章数也从这里来。"""
    authors: dict[str, dict] = {}
    for row in source_stats:
        source = by_id.get(row["source_id"])
        if source is None:
            continue
        item = authors.setdefault(source.author, {"name": source.author, "deep": 0, "total": 0, "last": None})
        item["deep"] += row["deep"]
        item["total"] += row["total"]
        if row["last_deep"] and (item["last"] is None or row["last_deep"] > item["last"]):
            item["last"] = row["last_deep"]
    author_rows = sorted(authors.values(), key=lambda item: (-item["deep"], -item["total"], item["name"]))
    peak = max([item["deep"] for item in author_rows] + [1])
    for item in author_rows:
        item["bar"] = round(item["deep"] / peak * 100)
        item["last_label"] = format_date(item["last"], settings.display_timezone) if item["last"] else ""
    return {
        "author_rows": author_rows,
        "deep_total": sum(item["deep"] for item in author_rows),
        "all_total": sum(item["total"] for item in author_rows),
    }


def _company_articles(request: Request, conn, company, by_id: dict, grouped: dict, author: str) -> dict:
    """「文章」一页：按月提及图、按提及深度筛过的文章。默认只看深入提及，一带而过的点一下再看。"""
    settings = request.app.state.settings
    company_id = int(company["id"])
    depth_arg = request.query_params.get("depth") or ""
    if depth_arg in DEPTHS:
        depth_filter = depth_arg
    elif depth_arg == "all":
        depth_filter = None
    else:
        depth_arg = "deep"
        depth_filter = "deep"
    chosen = grouped[author] if author else authored_sources(list(by_id.values()))
    ids = [item.id for item in chosen]
    depths = {row["depth"]: int(row["n"]) for row in queries.company_depth_counts(conn, company_id, ids)}
    months = list(queries.company_month_depths(conn, company_id, ids))
    total = queries.count_company_articles(conn, company_id, ids, depth_filter)
    page, pages, offset = page_window(total, _page_arg(request), settings.page_size)
    articles = queries.company_articles(conn, company_id, ids, depth_filter, settings.page_size, offset)
    matcher = CompanyMatcher([company])
    rows = _decorate(
        conn,
        [
            _card(
                row,
                by_id[row["source_id"]],
                settings,
                extra={
                    "depth": row["depth"],
                    "depth_label": DEPTH_LABELS[row["depth"]],
                    "hits": row["hit_count"],
                    "snippet": mention_snippet(
                        *mention_spans(matcher, row["title"], row["body_text"], row["ocr_text"])
                    ),
                },
            )
            for row in articles
        ],
    )
    by_year: list[dict] = []
    for card in rows:
        card["tags"] = [tag for tag in card["tags"] if tag["id"] != company_id]
        year = card["day"][:4] if card.get("day") and card["day"][:1].isdigit() else "日期不详"
        if not by_year or by_year[-1]["year"] != year:
            by_year.append({"year": year, "items": []})
        by_year[-1]["items"].append(card)
    series = month_series(months, last=current_month(settings.display_timezone)) if months else []
    reading = []
    if page == 1:
        # 「先读这几篇」：深入谈它、讲机制的段落最多的几篇，每位作者最多两篇。只在第一页列。
        candidates = [
            {**_card(row, by_id[row["source_id"]], settings), "mechanism_chunks": row["mechanism_chunks"]}
            for row in queries.company_reading(conn, company_id, ids, per_source=company_brief.READING_PER_AUTHOR)
        ]
        reading = company_brief.reading_list(candidates)
    return {
        "reading": reading,
        "chips": depth_chips(depths),
        "deep_count": sum(count for key, count in depths.items() if key != "passing"),
        "all_count": sum(depths.values()),
        "chart": Markup(company_chart(series)),
        "chart_ticks": chart_ticks(series),
        "active_depth": depth_arg,
        "filter_query": _query_string(author=author, depth=depth_arg if depth_arg != "deep" else ""),
        "by_year": by_year,
        "page": page,
        "pages": pages,
        "total": total,
    }


def _day_back(info: dict, company) -> str:
    if company:
        # 带公司的按天页是从公司的文章那一页来的，回到那一页。
        return company_brief.company_href(company["id"], "articles", author=info["author"])
    if info["author"]:
        query = _query_string(source=info["source"])
        base = "/authors/" + quote(info["author"])
        return base + (f"?{query}" if query else "")
    if info["source"]:
        return "/?source=" + quote(info["source"])
    return "/"


@router.get("/days/{day}")
def day_page(request: Request, day: str):
    """从时间轴点进某一天：问过这一天的先给那条回答，再按作者列出这一天的文章。只含有发布时间的来源。

    这一页不调模型。没问过的给一个按钮，到问库页用同一范围问；缺摘要的卡片在后台补，不挡住这一页。
    """
    try:
        found = date.fromisoformat(day)
    except ValueError as exc:
        raise HTTPException(status_code=404) from exc
    settings = request.app.state.settings
    params = {
        "author": request.query_params.get("author") or "",
        "source": request.query_params.get("source") or "",
        "company": request.query_params.get("company") or "",
        "from": day,
        "to": day,
    }
    with database(request) as conn:
        sources = active_sources(request, conn)
        feed = timeline_sources(sources)
        scope, info = resolve_scope(params, feed)
        by_id = _source_map(feed)
        rows = queries.articles_on_day(conn, scope)
        cards = order_cards(
            _decorate(
                conn,
                [_card(row, by_id[row["source_id"]], settings, zone=FEED_ZONE) for row in rows],
            )
        )
        previous, following = queries.neighbor_days(conn, scope, found)
        elsewhere = tuple(source.id for source in sources if not source.timeline)
        saved = queries.day_answer(conn, found, scope.source_ids, scope.company_id, elsewhere, question=PRESETS["day"])
        # 后来被隐藏或来源停用的原文不再展示；这天的汇总引用了它们就整条不放（R6）。
        citations, withheld = withhold_citations(conn, saved["citations"] or [], sources) if saved else ([], 0)
        company = queries.get_company(conn, info["company"]) if info["company"] else None
        banner = queries.sample_state(conn, [source.id for source in sources])
    brief = compose_day_brief(cards)
    key = found.isoformat()
    scope_query = _query_string(author=info["author"], source=info["source"], company=info["company"] or "")

    def href(target) -> str:
        if target is None:
            return ""
        return f"/days/{target.isoformat()}" + (f"?{scope_query}" if scope_query else "")

    ask_href = f"/ask?preset=day&from={key}&to={key}" + (f"&{scope_query}" if scope_query else "")

    answer = None
    if saved and not withheld:
        # 按钮问的是一段给模型的指令，标题换成它问的事；出处只列回答里引了的。
        stats = saved["stats"] or {}
        answer = {
            "id": saved["id"],
            "question": "这一天的主要判断" if saved["question"] == PRESETS["day"] else saved["question"],
            "answer": saved["answer"],
            "citations": [item for item in citations if item.get("cited")],
            "checks": _safe_checks(saved, citations, sources),
            "failed_batches": stats.get("failed_batches") or [],
            "batches": stats.get("batches") or 0,
            "model": saved["model"],
        }
    if company:
        nav = "companies"
    elif info["author"]:
        nav = "authors"
    else:
        nav = "archive"
    return render_page(
        request,
        "day.html",
        {
            "nav": nav,
            "title": day_label(key),
            "label": day_label(key),
            "weekday": weekday_label(key),
            "year": found.year,
            "count": len(cards),
            "brief": brief,
            "answer": answer,
            "ask_href": ask_href,
            "prev_href": href(previous),
            "next_href": href(following),
            "back_href": _day_back(info, company),
            "sources": sources,
            "active_source": info["source"],
            "company": company,
            "author_name": info["author"],
            "sample_banner": banner,
        },
    )


def _same_origin(request: Request) -> bool:
    """POST 只接受本站页面发起的请求。没有 Origin 头的（命令行、测试）放行。"""
    origin = request.headers.get("origin")
    if not origin:
        return True
    host = request.headers.get("host", "")
    return origin.split("://", 1)[-1] == host or origin == request.app.state.settings.public_base_url


def _ask_context(request: Request, sources, info: dict, conn) -> dict:
    company = queries.get_company(conn, info["company"]) if info["company"] else None
    article = None
    if info.get("article"):
        article = queries.get_article(conn, info["article"], [source.id for source in sources])
    if article is not None:
        zone = request.app.state.settings.display_timezone
        article = {**article, "title": display_titles(conn, [article], _source_map(sources), zone)[article["id"]]}
    tree = None
    if info.get("tree"):
        tree = queries.get_article(conn, info["tree"], [source.id for source in sources])
    preset = request.query_params.get("preset") or ""
    question = request.query_params.get("q") or PRESETS.get(preset, "")
    allowed = sources
    if info.get("source"):
        allowed = [source for source in sources if source.id == info["source"]]
    elif "source_options" in info:
        allowed = [source for source in sources if source.id in info["source_options"]]
    source_label = ""
    if not allowed:
        source_label = "原范围的来源已停用"
    elif len(allowed) != len(sources) or info.get("source"):
        source_label = "、".join(source.name for source in allowed)
    return {
        "scope_source_label": source_label,
        "question": question[:500],
        "filters": info,
        "company": company,
        "article": article,
        "tree": tree,
        "authors": list(_author_groups(allowed)[1]),
        "llm_ready": llm_configured(request.app.state.settings),
        "model": active_model_id(request.app.state.settings),
        "history": queries.recent_answers(conn, 15),
        "ask_models": ask_model_menu(request.app.state.settings),
    }


@router.get("/ask")
def ask_page(request: Request):
    with database(request) as conn:
        sources = active_sources(request, conn)
        _scope, info = resolve_ask_scope(request.query_params, sources)
        context = _ask_context(request, sources, info, conn)
        banner = queries.sample_state(conn, [source.id for source in sources])
    return render_page(
        request,
        "ask.html",
        {"nav": "ask", "title": "问库", "sources": sources, "result": None, "sample_banner": banner, **context},
    )


@router.post("/ask")
async def ask_submit(request: Request):
    """先检索原文、登记整合，马上跳到回答页；模型在后台写，回答页由 article-chat.js 轮询刷新。"""
    if not _same_origin(request):
        raise HTTPException(status_code=403, detail="跨站请求被拒绝")
    form = await request.form()
    question = str(form.get("q") or "").strip()[:500]
    keys = ("author", "source", "saved_sources", "company", "from", "to", "article", "tree")
    params = {key: str(form.get(key) or "") for key in keys}
    settings = request.app.state.settings
    # 没脚本时表单照样带着菜单里的选项；对不上的值按默认，不让整页报错。
    choice = form_choice(settings, form.get("model"), form.get("effort"), form.get("depth"))
    with database(request) as conn:
        sources = active_sources(request, conn)
        scope, info = resolve_ask_scope(params, sources)
        if not question:
            return RedirectResponse("/ask?" + _query_string(**params), status_code=303)
        result = start(conn, settings, question, scope, sources, choice=choice)
        if result["id"] is not None:
            return RedirectResponse(f"/ask/{result['id']}", status_code=303)
        context = _ask_context(request, sources, info, conn)
        context["question"] = question
        banner = queries.sample_state(conn, [source.id for source in sources])
    return render_page(
        request,
        "ask.html",
        {"nav": "ask", "title": "问库", "sources": sources, "result": result, "sample_banner": banner, **context},
    )



def _safe_checks(row, citations, sources) -> list:
    # 现成的问法写完当场核过、改过，不再列「需要回原文核对」（ask_quotes）。
    if row["status"] != "done" or not row["answer"] or ask_forms.stored(row["scope"]) is not None:
        return []
    try:
        return check_answer(
            row["answer"], citations, {source.author for source in sources}, question=row.get("question") or ""
        )
    except Exception:
        logger.exception("问库引用核对失败 answer_id=%s", row.get("id"))
        return []


@router.get("/ask/{answer_id}")
def ask_answer(request: Request, answer_id: int):
    with database(request) as conn:
        sources = active_sources(request, conn)
        row = queries.get_answer(conn, answer_id)
        if row is None:
            raise HTTPException(status_code=404)
        scope = row["scope"] or {}
        info = saved_ask_filters(scope, sources)
        context = _ask_context(request, sources, info, conn)
        names = {source.id: source.name for source in sources}
        recorded = scope.get("source_ids")
        if recorded is None:
            context["original_sources"] = "历史记录未保存来源"
        else:
            labels = [names.get(sid, f"{sid}（现已停用）") for sid in recorded]
            context["original_sources"] = "、".join(labels) or "无来源"
        context["question"] = row["question"]
        banner = queries.sample_state(conn, [source.id for source in sources])
        labels = feedback_marks(conn, answer_id)
        citations = row["citations"] or []
        zone = request.app.state.settings.display_timezone
        # 后来被隐藏的文章、停用来源的原文不再展示；引用了它们的回答整条收起（R6）。
        citations, withheld = withhold_citations(conn, citations, sources)
        shown = cited_titles(conn, citations, sources, zone)
        # 补的「漏了的文章」只列现在还展示的，不按编号把隐藏文章的标题显示出来（B3）。
        visible_missing = queries.visible_article_ids(
            conn, [item["article_id"] for item in labels["missing"]], [source.id for source in sources]
        )
        missing = cited_titles(
            conn, [item for item in labels["missing"] if item["article_id"] in visible_missing], sources, zone
        )
    result = {
        "id": row["id"],
        "question": row["question"],
        "answer": None if withheld else row["answer"],
        "error": WITHHELD_NOTE if withheld else row["error"],
        "status": row["status"],
        "model": row["model"],
        "citations": shown,
        "terms": row["terms"] or [],
        "created": format_date(row["created_at"], zone),
        "checks": [] if withheld else _safe_checks(row, citations, sources),
        "irrelevant": [f"{article_id}:{chunk}:{digest}" for article_id, chunk, digest in labels["irrelevant"]],
        "missing": missing,
        "feedback_error": FEEDBACK_ERRORS.get(request.query_params.get("feedback_error") or "", ""),
        "failed_batches": list(((row.get("stats") or {}).get("failed_batches")) or []),
        "batches": int(((row.get("stats") or {}).get("batches")) or 0),
        # 这次用的哪一档思考；以前的回答没记，不写。
        "llm": recorded_choice(request.app.state.settings, row.get("stats")),
    }
    # 快答少读了资料的，回答底下给「全读再答一遍」；整篇都读了的（只问一篇短文）不给。
    result["deepen"] = bool(result["llm"] and result["llm"].fast and not (row.get("stats") or {}).get("read_all"))
    return render_page(
        request,
        "ask.html",
        {
            "nav": "ask",
            "title": row["question"][:40],
            "sources": sources,
            "result": result,
            "sample_banner": banner,
            **context,
        },
    )


FEEDBACK_ERRORS = {
    "ref": "贴文章链接或编号，例如 /articles/123",
    "absent": "库里没有这篇文章",
    "changed": "回答的出处已更新，请重新核对这一段",
}


@router.post("/ask/{answer_id}/feedback")
async def ask_feedback(request: Request, answer_id: int):
    """回答页上的标注：某段原文不相关（再点一次取消），或补一篇漏了的文章。"""
    if not _same_origin(request):
        raise HTTPException(status_code=403, detail="跨站请求被拒绝")
    form = await request.form()
    label = str(form.get("label") or "")
    with database(request) as conn:
        if queries.get_answer(conn, answer_id) is None:
            raise HTTPException(status_code=404)
        if label == "irrelevant":
            try:
                article_id = parse_int(str(form.get("article") or ""))
                if article_id is None:
                    raise ValueError("缺少文章")
                chunk = parse_int(str(form.get("chunk") or ""))
            except ValueError as exc:
                raise HTTPException(status_code=400, detail="缺少文章") from exc
            try:
                toggle_irrelevant(conn, answer_id, article_id, chunk, str(form.get("passage_hash") or ""))
            except ValueError:
                return RedirectResponse(f"/ask/{answer_id}?feedback_error=changed#feedback-error", status_code=303)
            anchor = str(form.get("n") or "")
            return RedirectResponse(f"/ask/{answer_id}" + (f"#c-{anchor}" if anchor.isdigit() else ""), status_code=303)
        if label == "missing":
            try:
                add_missing(
                    conn,
                    answer_id,
                    str(form.get("ref") or ""),
                    str(form.get("note") or ""),
                    source_ids=[source.id for source in active_sources(request, conn)],
                )
            except ValueError as exc:
                code = "absent" if str(exc).startswith("库里没有") else "ref"
                return RedirectResponse(f"/ask/{answer_id}?feedback_error={code}#missing", status_code=303)
            return RedirectResponse(f"/ask/{answer_id}#missing", status_code=303)
    raise HTTPException(status_code=400, detail="label 只能是 irrelevant 或 missing")


@router.post("/ask/{answer_id}/retry")
async def ask_retry(request: Request, answer_id: int):
    if not _same_origin(request):
        raise HTTPException(status_code=403, detail="跨站请求被拒绝")
    with database(request) as conn:
        if queries.get_answer(conn, answer_id) is None:
            raise HTTPException(status_code=404)
        retry(conn, request.app.state.settings, answer_id)
    return RedirectResponse(f"/ask/{answer_id}", status_code=303)


@router.get("/media/{storage_path:path}")
def media(request: Request, storage_path: str):
    if not storage_path or storage_path.startswith(("/", "\\")):
        raise HTTPException(status_code=404)
    parts = Path(storage_path).parts
    if any(part in {"..", ""} for part in parts):
        raise HTTPException(status_code=404)
    root = (request.app.state.settings.data_dir / "images").resolve()
    target = (root / storage_path).resolve()
    if not target.is_relative_to(root) or not target.is_file():
        raise HTTPException(status_code=404)
    with database(request) as conn:
        sources = active_sources(request, conn)
        if not queries.media_visible(conn, storage_path, [source.id for source in sources]):
            raise HTTPException(status_code=404)
    media_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
    safe_types = {"image/png", "image/jpeg", "image/gif", "image/webp", "image/bmp", "image/svg+xml"}
    inline = media_type in safe_types
    # SVG 保留原图，用响应级沙箱阻止直达、iframe、object 中的脚本、外连和同源权限。
    # 其它扩展名一律下载，避免存量 HTML 等文件成为站内可执行文档。
    return FileResponse(
        target, media_type=media_type if inline else "application/octet-stream",
        filename=None if inline else target.name,
        content_disposition_type="attachment",
        headers={
            "Content-Security-Policy": "sandbox; default-src 'none'; script-src 'none'; "
            "style-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
            "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store",
            "Referrer-Policy": "no-referrer",
        },
    )


def deployed_commit() -> str:
    """镜像构建时的提交号（Dockerfile 的 GIT_SHA，自动上线传进来）。手动构建或本地跑是 unknown。"""
    return os.environ.get("GIT_SHA", "").strip() or "unknown"


@router.get("/health")
def health(request: Request):
    # commit 是线上在跑的提交：scripts/deploy.sh 等它报出新提交才算上线，外面也能拿它核对上线了没有。
    try:
        conn = connect(request.app.state.settings)
        try:
            conn.execute("SELECT 1 AS ok")
        finally:
            conn.close()
    except Exception:
        return Response(
            content=f'{{"status":"down","commit":"{deployed_commit()}"}}',
            status_code=503,
            media_type="application/json",
        )
    return {"status": "ok", "commit": deployed_commit()}


@router.get("/robots.txt")
def robots():
    return PlainTextResponse("User-agent: *\nAllow: /\n")


# 页面里写的是带版本号的 /static 地址（base.html）。根目录这两个给登录页，和没有写图标地址的地方：
# 直接在浏览器里打开的接口和图片、收藏夹和笔记工具。
@router.get("/favicon.svg")
@router.get("/favicon.ico")
def favicon(request: Request):
    return FileResponse(STATIC_DIR / Path(request.url.path).name)
