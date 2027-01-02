"""页面路由。内容只来自已启用的白名单来源。"""

from __future__ import annotations

import logging
import mimetypes
import os
import re
from contextlib import contextmanager
from datetime import date
from functools import partial
from pathlib import Path
from urllib.parse import quote, urlencode

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from markupsafe import Markup

from researchlib import (
    ask_forms,
    ask_layout,
    attachments,
    bylines,
    company_brief,
    linked_videos,
    quote_chinese,
    speakers,
)
from researchlib import revisions as revision_log
from researchlib import theses as thesis_map
from researchlib.ask import active_ids
from researchlib.author_voice import hide_from_site
from researchlib.boilerplate import EMPTY as EMPTY_PROFILE
from researchlib.boilerplate import LIBRARY_KINDS, clean_article, clean_markdown, image_hashes
from researchlib.chunks import moved_links
from researchlib.company_page import render as page_render
from researchlib.company_page import store as page_store
from researchlib.company_report import render as report_render
from researchlib.company_report import store as report_store
from researchlib.db import connect, ensure_search_session
from researchlib.doctree import arrange_tree, filter_library_tree, load_tree_rows, mark_open
from researchlib.duplicates import separate as separate_duplicate
from researchlib.duplicates import similarity as duplicate_similarity
from researchlib.feedback import citation_hash
from researchlib.filings import books, in_chinese, in_their_words, is_filing, is_official, on_theses
from researchlib.filings.article import parse as parse_filing
from researchlib.filings.article import spots_of as filing_spots
from researchlib.filings.folded import SINCE as FOLDS_SINCE
from researchlib.filings.page import contents as filing_contents
from researchlib.filings.page import fold_html, fold_name, pages_of
from researchlib.filings.page import to_html as filing_html
from researchlib.filings.papers import EIGHT_K
from researchlib.filings.passages import shown as filing_chinese
from researchlib.housekeeping import strip_housekeeping
from researchlib.image_size import size_images
from researchlib.ingest.archive import DOCUMENT_TREE_KINDS
from researchlib.mdlinks import canonical_body_html, finish_html, index_for, mark_feishu_pdf_html, prepare_body_html
from researchlib.mentions import DEPTH_LABELS, DEPTHS, CompanyMatcher, company_on_card, load_company_rows
from researchlib.nested_copies import fold_nested_copies
from researchlib.ocr import refresh_article_ocr
from researchlib.portfolio import Portfolio, load_portfolio
from researchlib.present_text import polish_display_text
from researchlib.render import (
    images_placed_by_estimate,
    inline_image_ocr,
    lazy_images,
    sanitize_html,
)
from researchlib.snippets import (
    answer_html,
    highlight_full,
    highlight_snippet,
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
from researchlib.textutil import argumentative_excerpt, opening_excerpt, strip_duplicate_title
from researchlib.translate.display import (
    article_pairs,
    drop_repeated_images,
    fold_translated_copies,
    join_split_paragraphs,
)
from researchlib.translate.remote_media import bilingual_sources
from researchlib.views import STANCE_LABELS, after_report, quote_repeats, same_period
from researchlib.views import count_pending as count_view_pending
from researchlib.views import details as view_details
from researchlib.views import list_marks as view_marks
from researchlib.views import timeline as view_timeline
from researchlib.visibility import is_hidden
from researchlib.web import article_ask, filing_brief, filing_theses, queries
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
    today,
    weekday_label,
)
from researchlib.web.quoting import mark_quoted_parts, occurrence_of
from researchlib.web.render_cache import PAGES
from researchlib.web.scoping import parse_day, parse_int, resolve_scope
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
        # 另成一栏的（bylines）写那一栏的名字，_decorate 填。
        "column": "",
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


# 导读是替读者省时间的：不到原文一半长才摆。图片里的字在手机上要点开放大了看，一个字算两个。
DIGEST_SHARE = 0.5
PICTURED_WEIGHT = 2
# 帖子里贴的网址，卡片上点不了，不摆。
_ADDRESS = re.compile(r"https?://[!-~]+")


def _shown_digest(digest, limit: int) -> tuple[str, list[str]]:
    """这篇摆哪些导读：（摘要，最多 limit 条要点）。

    摘要加要点不到原文一半长的都摆；加上要点就过半的只摆摘要；光摘要就过半的都不摆，直接看原文更快。
    以前一两句话的帖子顶上也挂着两百来字的总结和要点，比原文还长（12-26 数过，不到两百字的一千多篇都是）。
    """
    if not digest:
        return "", []
    summary, points = digest["summary"], _digest_points(digest, limit)
    room = (digest["reading"] + PICTURED_WEIGHT * digest["pictured"]) * DIGEST_SHARE
    if len(summary) > room:
        return "", []
    return summary, points if len(summary) + sum(map(len, points)) <= room else []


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


def dress_views(conn, company_id: int, items: list[dict], by_id: dict, zone: str) -> list[dict]:
    """要摆出来的几条观点（公司页、接口 /views）就地补全：理由、风险这些（``views.details``），标题换成和卡片、文章页
    同一套。by_id 是来源 id 到来源。
    """
    if not items:
        return items
    view_details(conn, company_id, items)
    titles = display_titles(conn, queries.title_rows(conn, [item["article_id"] for item in items]), by_id, zone)
    for item in items:
        item["title"] = titles.get(item["article_id"]) or item["title"]
    return items


WITHHELD_TITLE = "该出处已停止展示"
WITHHELD_NOTE = (
    "引用的原文已隐藏或来源已停用，回答和出处不再展示，请重新提问。"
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
    换成按现在的库算的、和卡片一样的标题再显示。文章重切过、那一段挪了地方的，链接跟过去（chunks.moved_links）。
    核对引用照旧用快照，那是模型当时读到的。"""
    ids = [int(item["article_id"]) for item in citations if item.get("article_id") is not None]
    if not ids:
        return citations
    titles = display_titles(conn, queries.title_rows(conn, ids), _source_map(sources), zone)
    shown = [
        {**item, "title": titles.get(item.get("article_id")) or item.get("title") or ""} for item in citations
    ]
    for at, link in moved_links(conn, citations).items():
        shown[at]["url"] = link
    return shown


def _decorate(conn, cards: list[dict]) -> list[dict]:
    """给卡片挂上公司标签和库里现成的 LLM 摘要。

    缺摘要的卡片照常显示正文摘录，等抓取脚本和夜间任务补（research-digest）。页面不调模型、不排队：
    11-14 以前这里把缺摘要和要重写的排进后台线程，公开页面谁都能开，没有每天的上限。
    """
    ids = [card["id"] for card in cards]
    tags = queries.article_tags(conn, ids, per_article=12)
    digests = queries.digests_for(conn, ids)
    columns = bylines.names(conn, ids)
    for card in cards:
        card["column"] = columns.get(card["id"], "")
        card["tags"] = _visible_tags(card, tags.get(card["id"], []))
        if card["id"] in digests:
            # 旧版提示词写的、或当时只读了长文开头的摘要也照常显示，批量任务会重写。
            card["summary"] = digests[card["id"]]["summary"]
    _repair_zsxq_titles(conn, cards)  # 补标题要看摘要，摆不摆在下面定
    for card in cards:
        digest = digests.get(card["id"])
        card["summary"], card["points"] = _shown_digest(digest, limit=2)
        if digest and not card["summary"]:
            # 短帖摆它自己的话，一百八十字以内是整条。话都在标题里的只有标题；图里、评论里还有东西的，靠摘要那一句。
            title = str(card["plain_title"])
            card["excerpt"] = polish_display_text(
                opening_excerpt(_ADDRESS.sub("", card.get("body_text") or ""), title=title, limit=180))
            card["own_words"] = True
            if not card["excerpt"] and (digest["pictured"] or digest["reading"] > len(title) + 20):
                card["summary"] = digest["summary"]
        card.pop("body_text", None)
        card.pop("owners", None)
    return cards


def _feed_days(conn, rows, by_id, settings):
    cards = [_card(row, by_id[row["source_id"]], settings, zone=FEED_ZONE) for row in rows]
    return group_days(order_cards(_mark_stances(conn, _decorate(conn, cards), by_id)))


# 一张卡片最多带几家公司的判断。年度回顾这种一篇点评十几家的，全列出来比摘要还长。
STANCES_PER_CARD = 8


def _mark_stances(conn, cards: list[dict], by_id) -> list[dict]:
    """时间线的卡片：作者在这一篇里对哪家公司下了判断，公司标签后面写上态度，排在只是谈到的公司前面。

    11-10 起首页右边有一栏「最近观点」，列的就是左边头两三篇文章里的判断，同一件事说两遍，2027-01-01 撤掉，
    态度挪到文章自己身上。要按公司看最近一条判断，在公司列表。
    """
    found = queries.article_stances(conn, [card["id"] for card in cards])
    for card in cards:
        rows = found.get(card["id"], [])[:STANCES_PER_CARD]
        if not rows:
            continue
        depths = {tag["id"]: tag["depth"] for tag in card["tags"]}
        judged = []
        for row in rows:
            said = speakers.credit(row, by_id[row["source_id"]])
            judged.append({
                "id": row["company_id"], "name": row["name_zh"], "depth": depths.get(row["company_id"], ""),
                "stance": row["stance"], "stance_label": STANCE_LABELS[row["stance"]],
                "author": said["author"], "judgment": said["judgment"],
            })
        shown = {row["company_id"] for row in found[card["id"]]}
        card["tags"] = judged + [tag for tag in card["tags"] if tag["id"] not in shown]
    return cards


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
    if chosen:
        heading = by_id[chosen].name
        empty = "该来源暂无文章。"
    else:
        heading = "按天"
        empty = "暂无文章。"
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
        _order, grouped = _author_groups(authored_sources(sources))  # 公司财报不是谁写的，从公司页和检索找
        companies = queries.top_companies_each(conn, [[item.id for item in items] for items in grouped.values()], 6)
        authors = []
        for (name, items), most in zip(grouped.items(), companies, strict=True):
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
                    "companies": most,
                }
            )
        newest = [author["latest"] for author in authors if author["latest"]]
        titles = display_titles(conn, newest, _source_map(sources), settings.display_timezone)
        for row in newest:
            row["title"] = titles[row["id"]]
    authors.sort(key=lambda item: (-item["articles"], item["name"]))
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
            "ask": None if official else article_ask.of_author(
                author, chosen or "", max(lasts, default=None), settings.display_timezone
            ),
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
        files = queries.article_files(conn, article_id) if "files/" in (article["body_md"] or "") else []
        if article["duplicate_of"] is None:
            # 这一篇的图片文字若还是原始识别行，先整理（不调模型）。不扫别的文章。
            new_hash = refresh_article_ocr(conn, article_id)
            if new_hash != (article.get("ocr_hash") or ""):
                article = {**article, "ocr_hash": new_hash}
        digest = queries.digests_for(conn, [article_id]).get(article_id)
        shown_digest = _shown_digest(digest, limit=6)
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
        videos = linked_videos.for_page(conn, article["body_md"])
        asks = article_ask.panel(conn, article, source, sources)
        translation = queries.get_translation(conn, article_id)
        elsewhere = [
            {"id": row["id"], "source": by_id[row["source_id"]].name}
            for row in queries.same_article_elsewhere(conn, article_id, article["duplicate_of"], ids)
            if row["source_id"] in by_id
        ]
        revised = revision_log.label(revision_log.summary(conn, [article_id]).get(article_id))
        others = same_period(conn, article_id, None, by_id, settings) if article["duplicate_of"] is None else []
        filed = _filings_around(conn, article, sources, settings.display_timezone)
        spoken = None
        if is_official(article["raw_meta"]):  # 公司登的逐字稿、美股公告：正文怎么来的，回到这家公司的财报那一页
            spoken = {
                "url": article["raw_meta"].get("url") or "", "pages": article["raw_meta"].get("pages") or 0,
                "announced": article["raw_meta"].get("paper") == EIGHT_K,
                "company": next(iter(queries.article_mentions(conn, article_id)), None),
            }
        parent = str((article["raw_meta"] or {}).get("parent") or "")
        zh_blob = (translation or {}).get("body_html") or ""
        link_index = index_for(conn, article["source_id"], article["body_md"] or "", zh_blob)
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
    # 跟帖子一起发的文件：正文里写的是归档里的地址，换成站内的。原文、中文、对照三种看法都换。
    file_addresses = attachments.addresses(files)

    def reading(html: str) -> Markup:
        return _reading_html(request, source.kind, attachments.link_html(html, file_addresses))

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
                "en": reading(p.en),
                "zh": reading(p.zh) if p.zh else None,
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
        body_html = reading(zh_html) if zh_html else None
    else:
        body_html = reading(original_html)
    # 高亮的段落这一页上看得见才算：只看中文时，原文里标的那段不显示。
    if quoted_marked and body_language != "pairs":
        quoted_marked = (body_language == "zh") == (quoted_lang == "zh")
    # 视频号的封面和简介：链接在这一页上看得见才放（读者评论里贴的不显示，也不放）。
    shown = "".join(f"{pair['en']}{pair['zh'] or ''}" for pair in pairs or []) if body_html is None else body_html
    videos = [video | {
        "cover": _reading_html(
            request, "", f'<img src="/media/{video["cover_path"]}" alt="视频封面">') if video["cover_path"] else "",
        "date": format_date(video["published_at"], settings.display_timezone) if video["published_at"] else "",
    } for video in videos if video["href"] in shown]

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
            "nav": "filings" if spoken else "archive",
            "title": display_title,
            "display_title": display_title,
            "article": article,
            "source": source,
            "column_note": bylines.note([source], [article["byline"]]),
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
            "videos": videos,
            "title_zh": (translation or {}).get("title_zh") or "",
            "quoted": quoted,
            "quoted_marked": quoted_marked,
            "excerpt": excerpt_view,
            # 切换对照、中文、原文时带着落点，不然切过去就回到页面顶上。
            "quoted_query": _quoted_query(quoted, request),
            # 点进文章先看总结：放在正文前面。原文一两句话的不放。
            "digest_summary": shown_digest[0],
            "digest_points": shown_digest[1],
            "hidden": hidden,
            "hidden_reason": hidden_reason,
            "elsewhere": elsewhere,
            "revised": revised,
            "same_period": others,
            "filed": filed,
            "spoken": spoken,
            "tree_back": f"/sources/{source.id}/tree/{article['id']}" if source.kind == "feishu" else "",
            "sources": sources,
            "sample_banner": banner,
            "asks": asks,
        },
    )


def _filings_around(conn, article, sources, zone: str) -> dict | None:
    """文章页底部：它主要讲的那家公司，写的时候和后来的财报各说了什么。讲好几家的、没有财报的是 None。"""
    if article["duplicate_of"] is not None or not any(source.kind in OFFICIAL_KINDS for source in sources):
        return None
    company = queries.main_company(conn, article["id"])
    if company is None:
        return None
    rows = filing_brief.around(books.load(conn, company_id=company["company_id"]), article["published_at"], zone)
    return {"company": company["name"], "href": f"/companies/{company['company_id']}", "rows": rows} if rows else None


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
    company = next(iter(queries.article_mentions(conn, article["id"])), None)
    shelf = filing_brief.reading(
        books.load(conn, company_id=company["id"]), article["id"], company) if company else None
    folds = queries.filing_folds(conn, article["id"])
    chinese = filing_chinese(conn, parts, meta.get("code") or "")
    return render_page(
        request,
        "article.html",
        {
            "nav": "filings",
            "title": article["title"],
            "display_title": article["title"],
            "article": article,
            "source": source,
            "date": format_date(article["published_at"], zone),
            "time": format_clock(article["published_at"], zone) if known else "",
            "iso": format_iso(article["published_at"], zone) if known else day_key(article["published_at"], zone),
            "relative": relative_label(article["published_at"], zone),
            "body_html": Markup(filing_html(
                parts, marked, folds, f"/articles/{article['id']}/folded/", chinese)),
            "body_language": "original",
            "filing": {"url": meta.get("url") or "", "pages": meta.get("pages") or 0, "tally": meta.get("tally") or {},
                       "web": meta.get("market") == "us", "paper": meta.get("paper") or "", "shelf": shelf,
                       "company": company, "contents": filing_contents(parts, folds, chinese.names),
                       "chinese": bool(chinese.texts), "folds": len(folds),
                       "whole": (meta.get("converter") or 0) >= FOLDS_SINCE},
            "same_period": after_report(
                conn, article["id"], _source_map(authored_sources(sources)), settings) if shelf else [],
            "quoted": quoted,
            "quoted_marked": bool(marked),
            "digest_summary": (digest or {}).get("summary") or "",
            "digest_points": _digest_points(digest, limit=6) if digest else [],
            "sources": sources,
            "sample_banner": queries.sample_state(conn, [item.id for item in sources]),
            "asks": article_ask.panel(conn, article, source, sources),
        },
    )


@router.get("/articles/{article_id}/folded/{number}")
def article_folded(request: Request, article_id: int, number: int):
    """财报里折起来的一处。阅读页点开时取这一页，把内容放回原位；直接打开它也能读。"""
    with database(request) as conn:
        sources = active_sources(request, conn)
        article = queries.get_article(conn, article_id, [source.id for source in sources])
        body = queries.filing_fold_body(conn, article_id, number) if article else None
        if body is None:
            raise HTTPException(status_code=404)
        fold = next(row for row in queries.filing_folds(conn, article_id) if row["ord"] == number)
    return render_page(
        request,
        "folded.html",
        {
            "nav": "filings",
            "title": f"{fold_name(fold)} · {article['title']}",
            "article": article,
            "web": (article["raw_meta"] or {}).get("market") == "us",
            "pages": pages_of(fold),
            "back": f"/articles/{article_id}#f{number}",
            "body_html": Markup(fold_html(parse_filing(article["body_md"] or ""), number, parse_filing(body))),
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
    link_index = index_for(conn, source_id, article["body_md"] or "")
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
        reason = revision_log.REASONS.get(row["reason"], "后续版本")
        entries.append(
            {
                "label": f"{reason}（{format_date(row['created_at'], zone)} 导入时未替换）",
                "blocks": revision_log.diff_blocks(current["body_text"], row["body_text"]),
                "title_change": (current["title"], row["title"]) if row["title"] != current["title"] else None,
            }
        )
    newer = current
    for row in previous:
        entries.append(
            {
                "label": f"{format_date(row['created_at'], zone)} 替换前 → 替换后",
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
        month = current_month(zone)
        judged, newest = view_marks(conn, ids, company_brief.index_start(month), zone)
        banner = queries.sample_state(conn, ids)
    marks = company_brief.index_marks(judged, month)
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
                "latest": speakers.credit(top, source) if top else None,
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
    market_order = ["HK", "US", "A", "OTHER", "PRIVATE"]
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


# 带着这些参数来的旧链接是要看判断、文章的，有报告也不开报告。
REPORT_SKIPS = ("views", "thesis", "stance", "vpage", "mech", "depth", "page", "author")


def _company_tab(params, *, views: int, filings: int, report: bool = False, page: bool = False) -> str:
    """公司页开哪一页。没有判断的公司，收了财报的有概览（最近一期财报），没收的只有文章。

    没写 tab 的旧链接按带的参数认：筛判断的（views、thesis、stance、vpage）去「判断」，筛文章的（depth、page）
    去「文章」，只带作者的去「判断」看这位作者怎么说，什么都不带是概览；写好了报告的公司什么都不带是报告。
    """
    tab = params.get("tab") or ""
    has = {"report": report, "overview": views or filings or page, "views": views, "articles": True, "filings": filings}
    if has.get(tab):
        return tab
    if report and not tab and not any((params.get(key) or "").strip() for key in REPORT_SKIPS):
        return "report"
    if views and any(params.get(key) for key in ("views", "thesis", "stance", "vpage", "mech")):
        return "views"
    if not has["overview"] or any(params.get(key) for key in ("depth", "page")):
        return "articles"
    if (params.get("author") or "").strip():
        return "views" if views else "articles"
    return "overview"


@router.get("/companies/{company_id}")
def company_page(request: Request, company_id: int):
    """一家公司。分五页：报告（离线写好的一份研究报告，写好了的公司默认开它）、概览（先讲生意：主要论点、公司在财报里
    怎么讲自己，再讲最近：最近一期财报、作者观点）、判断（一条一行）、文章（谁在什么时候谈它）、财报（几年的数、
    每一期）。没有判断的，概览上只有公司自述和财报；没收财报的没有财报，没写报告的没有报告。

    每一页只取自己要的数。判断、论点、财报里的数都是库里现成的，这一页不调模型、也不排队；缺的等夜间任务和手动批量补。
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
        # 采访里别人说的合在一起（speakers.GUESTS）、另成一栏的（bylines），只有「判断」能按它筛；文章、搜索没有这一项，
        # 当没选作者。
        apart = author == speakers.GUESTS or bool(bylines.note(sources, [author]))
        if author and author not in grouped and not apart:
            raise HTTPException(status_code=404)
        banner = queries.sample_state(conn, all_ids)
        who = _company_authors(queries.company_source_stats(conn, company_id, all_ids), by_id, settings)
        dress = partial(dress_views, conn, company_id, by_id=by_id, zone=zone)
        items = view_timeline(conn, company_id, by_id, settings)
        # 「还有几篇没整理」：判断和文章两页按当前筛的作者算，概览按全部。只数，不排队：夜间任务每晚补一批。
        pending_all = count_view_pending(conn, company_id, all_ids)
        mine = [item.id for item in grouped.get(author, [])]
        pending = count_view_pending(conn, company_id, mine) if author else pending_all
        # 论点：判断归成的几条，库里现成的。缺了或过期了等 research-theses 重算。
        theses = company_brief.in_reading_order(
            thesis_map.shown(conn, company_id, items, company["name_zh"], dress=dress))
        filings = books.load(conn, company_id=company_id) if any(one.kind in OFFICIAL_KINDS for one in sources) else []
        # 新版公司页和报告都是离线写好的，这里只读表。有新版的，报告里的内容都在概览里，不另开一页。
        written = page_store.latest(conn, company_id)
        report = None if written else report_store.latest(conn, company_id)
        tab = _company_tab(params, views=len(items), filings=len(filings), report=report is not None,
                           page=written is not None)
        context = {
            "nav": "companies",
            "title": company["name_zh"],
            "company": company,
            "market": market_label(company["market"]),
            "tab": tab,
            "tabs": company_brief.tabs(
                company_id, len(items), who["deep_total"], len(filings), mentioned=who["all_total"],
                report=report is not None, page=written is not None),
            "framework": company_brief.framework_links(company_id, company["name_zh"]),
            "active_author": "" if apart else author,
            "views_pending": pending,
            "sources": sources,
            "sample_banner": banner,
        }
        if tab == "articles":
            context.update(who)
            context.update(_company_articles(request, conn, company, by_id, grouped, "" if apart else author))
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
            dress(block["items"])
            company_brief.decorate_views(block["items"], quote_repeats)
            quote_chinese.pair(conn, block["items"])
            block.update(pending=pending, pending_author=author, column_note=bylines.note(sources, [author]))
            filing_brief.weave(block["groups"], filing_brief.marks(filings, zone))
            context["views"] = block
            if written and not any(params.get(key) for key in ("author", "stance", "thesis", "views", "mech", "vpage")):
                # 新版概览不列论点，「判断」不带筛选时摆在时间线前面。
                context.update(_company_theses(conn, company, items, theses, filings, sources, zone, dress))
        elif tab == "filings":
            context["shelf"] = filing_brief.shelf(filings, company, zone)
            context["filings_total"] = len(filings)
            papers = books.papers(conn, company_id=company_id)
            context["news"] = filing_brief.announced(papers, company["name_zh"], zone)
            context["others"] = filing_brief.others(
                papers, books.questions(conn, papers), company["name_zh"], zone)
        elif tab == "report":
            context["report"] = report_render.present(conn, report, zone)
            context["since"] = filing_brief.since(filings, report["created_at"], zone)
            # 报告后面附几年的数，和「财报」一页同一张表，不另算。
            context["shelf"] = filing_brief.shelf(filings, company, zone) if filings else None
        else:
            found = _company_theses(conn, company, items, theses, filings, sources, zone, dress)
            if written:
                shelf = filing_brief.shelf(filings, company, zone) if filings else None
                rows = {row["name"]: row for row in (*found["brief"]["main"], *found["brief"]["minor"])}
                context["brief"] = found["brief"]
                context["co_page"] = page_render.present(conn, written, zone, authors=rows, shelf=shelf)
            else:
                context.update(found)
                context["filing"] = filing_brief.overview(filings, company, zone)
                in_chinese.pair(conn, filing_brief.reasons(context["filing"]))
                context["news"] = filing_brief.lately(
                    books.papers(conn, company_id=company_id), filings, company, zone, today(zone))
            context["views_pending"] = pending_all
    return render_page(request, "company.html", context)


def _company_theses(conn, company, items: list[dict], theses: list[dict], filings, sources, zone: str, dress) -> dict:
    """主要论点、公司自述、各位作者的条数和态度图（company_brief.overview）。概览用，有新版公司页的「判断」也用。"""
    company_id = int(company["id"])

    def shown(picked: list[dict]) -> None:
        company_brief.decorate_views(dress(picked), quote_repeats)

    filing_theses.match(theses, filings, company["name_zh"])
    told = in_their_words.present(conn, in_their_words.latest(conn, company_id), company["name_zh"], zone)
    told = on_theses.match(
        conn, theses, in_their_words.latest(conn, company_id, table=on_theses.TABLE), company["name_zh"], zone, told)
    cited = [source["author"] for thesis in theses for source in thesis["sources"]]
    return {"told": told, **company_brief.overview(items, theses, company_id, current_month(zone), dress=shown),
            "column_note": bylines.note(sources, cited)}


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
            {**_card(row, by_id[row["source_id"]], settings), "column": row["byline"],
             "mechanism_chunks": row["mechanism_chunks"]}
            for row in queries.company_reading(conn, company_id, ids, per_source=company_brief.READING_PER_AUTHOR)
        ]
        reading = company_brief.reading_list(candidates)
    return {
        "reading": reading,
        "reading_note": bylines.note(by_id.values(), [card["column"] for card in reading]),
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

    这一页不调模型。没问过的给一个按钮，用同一范围问；缺摘要的卡片在后台补，不挡住这一页。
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
        about = ask_forms.clean("day", {"day": day})
        saved = queries.day_answer(conn, about, scope.source_ids, scope.company_id, elsewhere)
        # 后来被隐藏或来源停用的原文不再展示；写到它们的那篇也不放（R6）。
        withheld = withhold_citations(conn, saved["citations"] or [], sources)[1] if saved else 0
        # 整理完以后这一天又收进来的几篇，那一页里没有。
        later = sum(1 for row in rows if row["created_at"] > saved["created_at"]) if saved else 0
        company = queries.get_company(conn, info["company"]) if info["company"] else None
        banner = queries.sample_state(conn, [source.id for source in sources])
    brief = compose_day_brief(cards)
    key = found.isoformat()
    scope_query = _query_string(author=info["author"], source=info["source"], company=info["company"] or "")

    def href(target) -> str:
        if target is None:
            return ""
        return f"/days/{target.isoformat()}" + (f"?{scope_query}" if scope_query else "")

    written = None
    if saved and not withheld:
        written = {
            "href": f"/ask/{saved['id']}", "said": ask_layout.opening(saved["answer"], 200),
            "later": later, "arranged": saved["arranged"],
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
            "written": written,
            "asked": {"slot_day": key, **{name: info[name] for name in ("author", "source", "company") if info[name]}},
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


@router.get("/files/{digest}/{name:path}")
def attached_file(request: Request, digest: str, name: str):
    """作者跟帖子一起发的文件。PDF 在浏览器里直接看，别的下载；name 只给人看，认的是哈希。"""
    row = None
    if len(digest) == attachments.HASH_CHARS and digest.isalnum():
        with database(request) as conn:
            row = queries.visible_file(conn, digest, [source.id for source in active_sources(request, conn)])
    if row is None:
        raise HTTPException(status_code=404)
    root = (request.app.state.settings.data_dir / "files").resolve()
    target = (root / row["storage_path"]).resolve()
    if not target.is_relative_to(root) or not target.is_file():
        raise HTTPException(status_code=404)
    kind = attachments.TYPES.get(target.suffix, "application/octet-stream")
    return FileResponse(
        target, media_type=kind, filename=row["name"],
        content_disposition_type="inline" if kind == "application/pdf" else "attachment",
    )


def deployed_commit() -> str:
    """镜像构建时的提交号（Dockerfile 的 GIT_SHA，自动上线传进来）。手动构建或本地跑是 unknown。"""
    return os.environ.get("GIT_SHA", "").strip() or "unknown"


@router.get("/health")
def health(request: Request):
    # commit 是线上在跑的提交：scripts/deploy.sh 等它报出新提交才算上线，外面也能拿它核对上线了没有。
    # writing 是正在写的 AI 整理有几篇：scripts/deploy.sh 等它写完再换容器。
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
    return {"status": "ok", "commit": deployed_commit(), "writing": len(active_ids())}


@router.get("/robots.txt")
def robots():
    return PlainTextResponse("User-agent: *\nAllow: /\n")


# 页面里写的是带版本号的 /static 地址（base.html）。根目录这两个给登录页，和没有写图标地址的地方：
# 直接在浏览器里打开的接口和图片、收藏夹和笔记工具。
@router.get("/favicon.svg")
@router.get("/favicon.ico")
def favicon(request: Request):
    return FileResponse(STATIC_DIR / Path(request.url.path).name)
