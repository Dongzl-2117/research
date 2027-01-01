"""问 AI 的几页：问的地方（/ask）、挑好的原文（/ask/{id}）、问过的（/ask/past）、读过的原文（/ask/{id}/passages）。

- 12-23 到 01-01 和搜索合成过一页，Zhilin 看了要分开：搜索页（search_pages）只出原文，问 AI 在 /ask，顶上两个页签切换。
- /ask 是一个框加五种现成的问法（ask_home），左栏是问过的，按天分组；窄屏上收在右上角。
- /ask/{id} 读完的是开头几句和挑好、排好的几段；还在读的、没读成的，上面是进度（made.block），下面先摆搜到的原文。
- 打开这几页不调用模型。花钱的只有 POST /ask 和「再读一遍」。
- 文章页上问的（选中一句、读到一半问一句）写在那一句旁边，内容从 /ask/{id}/note 取，见 article_ask。
- 问题有三种来法：在框里自己写；五句现成的问法填空（ask_forms）；按天那一页的「这一天讲了什么」。
  框里写的正好是某一句现成的问法，或者只写了一家公司的名字，就按那种问法来（ask_gather.recognise）。
- 同一个问题、同一个范围 30 天里读完过的，直接打开那一次的，页面上可以「再整理一遍」（ask.written）。
- 12-23 下午以前写成文章的那些照原来的样子排：answer.html、ask_layout、static/ask.css、ask.js。
"""

from __future__ import annotations

import hashlib
import logging
import re
import secrets
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse
from starlette.concurrency import run_in_threadpool

from researchlib import ask_forms, ask_gather, ask_layout, ask_quotes, ask_wait
from researchlib.ask import answer_checks, retry, start
from researchlib.ask_model import form_choice, recorded_choice
from researchlib.feedback import add_missing, citation_hash, toggle_irrelevant
from researchlib.feedback import marks as feedback_marks
from researchlib.llm import llm_configured
from researchlib.web import article_ask, ask_home, made, queries, search_pages
from researchlib.web.present import format_date
from researchlib.web.routes import (
    WITHHELD_NOTE,
    _query_string,
    _same_origin,
    active_sources,
    cited_titles,
    database,
    render_page,
    withhold_citations,
)
from researchlib.web.scoping import parse_int, resolve_ask_scope, saved_ask_filters

router = APIRouter()
logger = logging.getLogger("researchlib.web.ask_pages")

PAST_PER_PAGE = 50
FEEDBACK_ERRORS = {
    "ref": "贴文章链接或编号，例如 /articles/123",
    "absent": "库里没有这篇文章",
    "changed": "回答的出处已更新，请重新核对这一段",
}


# —— 问 ——


@router.get("/ask")
def ask_page(request: Request):
    """问的地方。链接里带着的问题、范围、填好的那一句都摆进框里，读者看过再交。"""
    params = search_pages.narrowed(request.query_params)
    picked = params.get("form", "")
    filled = {picked: {name[5:]: value for name, value in params.items() if name.startswith("slot_")}}
    with database(request) as conn:
        sources = active_sources(request, conn)
        question = params.get("q", "").strip()[: search_pages.QUERY_CHARS]
        return _home(request, conn, sources, params, question, picked=picked, filled=filled)


def _home(request: Request, conn, sources, params: dict, question: str, *, picked: str = "",
          filled: dict | None = None, problem: str = "", look: str = "", status_code: int = 200):
    """问的那一页。problem 是没交成时给读者看的话，填过的字都留着；look 是要先摆原文的那句话，不给就不摆。"""
    settings = request.app.state.settings
    _scope, info, context = search_pages.frame(request, conn, sources, params, question)
    context |= ask_home.starters(conn, settings, sources, info, filled)
    if look:
        context["passages"] = search_pages.page(request, conn, sources, params, look, only_found=True)["passages"]
    return render_page(request, "ask.html", {
        **context, "title": "问 AI", "picked": picked if picked in ask_home.KINDS else "", "problem": problem,
        "who": search_pages.who_wrote(sources, {}, info),
        "whole_href": "/ask" + (f"?{urlencode({'q': question})}" if question else ""),
        "models": ask_home.models(settings),
        "minutes": ask_wait.minutes(ask_wait.typical(conn, fast=False)),
        "panel": ask_home.panel(conn, settings),
    }, status_code=status_code)


@router.post("/ask")
async def ask_submit(request: Request):
    """找原文、登记，马上跳到 /ask/{id}；模型在后台读，页面自己刷新。"""
    if not _same_origin(request):
        raise HTTPException(status_code=403, detail="跨站请求被拒绝")
    form = await request.form()
    fields = {key: value for key, value in form.items() if isinstance(value, str)}
    # 找原文要半秒到几秒，放在线程池里，不占事件循环。
    return await run_in_threadpool(_submit, request, fields)


def _submit(request: Request, fields: dict[str, str]):
    settings = request.app.state.settings
    chosen = search_pages.narrowed(fields)
    params = {key: chosen.get(key, "") for key in made.SCOPE_KEYS}
    question = fields.get("q", "").strip()[: search_pages.QUERY_CHARS]
    picked = fields.get("form", "")
    slots = {name[5:]: value for name, value in fields.items() if name.startswith("slot_")}
    provider, _, effort = fields.get("llm", "").partition(":")
    # 对不上的值按默认，不让整页报错。
    choice = form_choice(
        settings, provider or fields.get("model"), effort or fields.get("effort"), fields.get("depth")
    )
    with database(request) as conn:
        sources = active_sources(request, conn)
        if question and not picked and not fields.get("again"):
            # 问题里写了日子的（「方伟昨天说了什么」），和搜索页一样只读那几天的。
            read, _when = search_pages.those_days(
                {**params, "said": chosen.get("said", "")}, question, sources, search_pages.today_here(settings))
            params |= {key: read.get(key) or "" for key in ("from", "to")}
        scope, _info = resolve_ask_scope(params, sources)
        form, problem = _picked_form(conn, picked, slots, question, scope, sources)
        if problem:
            return _home(request, conn, sources, params, question, picked=picked, filled={picked: slots},
                         problem=problem, status_code=400)
        if form is None and not question:
            kept = _query_string(**params)
            return RedirectResponse("/ask" + (f"?{kept}" if kept else ""), status_code=303)
        result = start(
            conn, settings, question, scope, sources, choice=choice, form=form,
            request_id=_request_id(fields, question, form, params), reuse=not fields.get("again"),
        )
        if result["id"] is not None:
            return RedirectResponse(f"/ask/{result['id']}", status_code=303)
        # 没交成（今天的次数满了、没有凭证、一段都没找到）：把话说在前面，问题留在框里，原文照样列出来。
        return _home(request, conn, sources, params, question, picked=picked, filled={picked: slots},
                     problem=result.get("error") or "",
                     look=ask_gather.search_text(form) if picked and form else question)


def _picked_form(conn, picked: str, slots: dict, question: str, scope, sources) -> tuple[dict | None, str]:
    """这次按哪种问法写，和填得不对时给读者看的话。读者自己打的那句话由 ask_gather.recognise 认。"""
    if not picked:
        return ask_gather.recognise(conn, question, scope, sources) if question else None, ""
    try:
        form = ask_forms.clean(picked, slots)
        ask_gather.check(form, scope, sources)
        return form, ""
    except ValueError as exc:
        return None, f"{exc}。"


def _request_id(fields: dict, question: str, form: dict | None, params: dict) -> str:
    """连点两下只算一次：同一页、同一个问题算出同一个编号。改了问题再交是另一个。"""
    nonce = fields.get("nonce", "")
    if not nonce:
        return ""
    parts = [nonce, question, repr(form), repr(sorted(params.items())), fields.get("depth", ""),
             fields.get("llm", ""), fields.get("again", "")]
    return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()[:40]


@router.get("/ask/past")
def ask_past(request: Request):
    settings = request.app.state.settings
    number = max(1, parse_int(request.query_params.get("page")) or 1)
    offset = min((number - 1) * PAST_PER_PAGE, 1_000_000)
    with database(request) as conn:
        sources = active_sources(request, conn)
        # 多取一条，看后面还有没有。
        rows = ask_home.past(conn, sources, settings.display_timezone, PAST_PER_PAGE + 1, offset)
        banner = queries.sample_state(conn, [source.id for source in sources])
    return render_page(
        request, "ask_past.html",
        {
            "nav": "search", "title": "问过的", "sources": sources, "sample_banner": banner,
            "past": rows[:PAST_PER_PAGE],
            "newer": number - 1,
            "older": number + 1 if len(rows) > PAST_PER_PAGE else 0,
        },
    )


# —— 回答 ——


@router.get("/ask/{answer_id}")
def ask_answer(request: Request, answer_id: int):
    with database(request) as conn:
        sources = active_sources(request, conn)
        row = queries.get_answer(conn, answer_id)
        if row is None:
            raise HTTPException(status_code=404)
        if ask_forms.arranged(row["scope"], row["stats"]):
            return _arranged(request, conn, sources, row)
        context = _answer(request, conn, sources, row)
        context["panel"] = ask_home.panel(conn, request.app.state.settings, answer_id)
        banner = queries.sample_state(conn, [source.id for source in sources])
    return render_page(
        request, "answer.html",
        {"nav": "search", "sources": sources, "sample_banner": banner, **context},
    )


def _arranged(request: Request, conn, sources, row: dict):
    """挑好的几段原文。还在读的、没读成的、一段都没挑出来的，进度或原因在上面，下面先摆搜到的原文。"""
    settings = request.app.state.settings
    form = ask_forms.stored(row["scope"])
    block = made.block(conn, settings, sources, row, whole=True)
    about_day = form["id"] == "day"
    fields = {key: str(value or "") for key, value in saved_ask_filters(row["scope"] or {}, sources).items()}
    context = {
        "nav": "search", "sources": sources, "title": block["title"][:60], "made": block,
        "sample_banner": queries.sample_state(conn, [source.id for source in sources]),
        "asked": ask_home.scope_line(
            row, sources, ask_home.names(conn, sources, [row["scope"] or {}], settings.display_timezone)),
        "panel": ask_home.panel(conn, settings, row["id"]),
        "llm_ready": llm_configured(settings), "nonce": secrets.token_hex(8),
        # 「再问一个」还在那一家、那一篇里问；作者和时间不跟，要选到「问新的」去选。
        "scope_fields": {key: fields[key] for key in ("company", "article", "tree") if fields.get(key)},
    }
    if about_day:
        # 问某一天讲了什么的，连回那一天。
        kept = {key: fields[key] for key in ("author", "source", "company") if fields.get(key)}
        context["asked"] = ""
        context["day_href"] = f"/days/{ask_forms.day(form)}" + (f"?{urlencode(kept)}" if kept else "")
    elif not (block["groups"] or block["error"] and not block["can_retry"]):
        found = search_pages.page(request, conn, sources, fields, block["title"], only_found=True)
        context |= {"passages": found["passages"], "find_href": found["find_href"]}
    return render_page(request, "ask_made.html", context)


@router.get("/ask/{answer_id}/part")
def ask_part(request: Request, answer_id: int):
    """最上面那一块。正在读的时候 search.js 隔几秒取一次换上去，读到哪里看响应头 X-Answer-Status。"""
    with database(request) as conn:
        sources = active_sources(request, conn)
        row = queries.get_answer(conn, answer_id)
        if row is None:
            raise HTTPException(status_code=404)
        if ask_forms.arranged(row["scope"], row["stats"]):
            return _top(request, conn, sources, row)
        context = _answer(request, conn, sources, row)
    return _piece(request, "_answer.html", context, context["result"]["status"])


def _top(request: Request, conn, sources, row: dict):
    block = made.block(conn, request.app.state.settings, sources, row)
    return _piece(request, "_made.html", {"made": block}, block["status"])


@router.get("/ask/{answer_id}/note")
def ask_note(request: Request, answer_id: int):
    """文章页上写在那一句旁边的一条，article-ask.js 取来放进去，等的时候隔几秒再取。"""
    settings = request.app.state.settings
    with database(request) as conn:
        sources = active_sources(request, conn)
        row = queries.get_answer(conn, answer_id)
        if row is None:
            raise HTTPException(status_code=404)
        citations, withheld = withhold_citations(conn, row["citations"] or [], sources)
        shown = cited_titles(conn, citations, sources, settings.display_timezone)
    status = row["status"]
    body = "" if withheld or status == "error" else ask_layout.beside(row["answer"], shown, f"a{answer_id}-")
    note = {
        "id": answer_id,
        "body": body,
        "wait": ask_wait.brief(row) if status == "running" else "",
        "error": WITHHELD_NOTE if withheld else ask_wait.trouble(row["error"]) if status == "error" else "",
        "can_retry": status == "error" and not withheld,
        "checks": [] if withheld else _mismatches(row, citations, sources),
    }
    return _piece(request, "_note.html", {"note": note}, status)


def _piece(request: Request, template: str, context: dict, status: str):
    """页面上的一块，脚本取来换上。读到哪里看响应头，不让浏览器存着旧的。"""
    response = render_page(request, template, context)
    response.headers["X-Answer-Status"] = status
    response.headers["Cache-Control"] = "no-store"
    return response


def _answer(request: Request, conn, sources, row: dict) -> dict:
    """以前写成文章的那些，和文章页上几句话的短答。"""
    settings = request.app.state.settings
    zone = settings.display_timezone
    scope = row["scope"] or {}
    stats = row["stats"] or {}
    form = ask_forms.stored(scope)
    info = saved_ask_filters(scope, sources)
    # 后来被隐藏的文章、停用来源的原文不再展示；引用了它们的回答整条收起（R6）。
    citations, withheld = withhold_citations(conn, row["citations"] or [], sources)
    shown = cited_titles(conn, citations, sources, zone)
    layout = None
    if row["answer"] and not withheld and row["status"] != "error":
        layout = ask_layout.build(row["answer"], shown, form).as_dict()
    choice = recorded_choice(settings, stats)
    thinking = ask_home.THINKING.get(choice.effort, "") if choice else ""
    title = ask_home.plain_title(form, row)
    result = {
        "id": row["id"],
        "status": row["status"],
        "kind": form["id"] if form else "",
        "title": title,
        "heading": ask_layout.heading(form, title),
        "scope": ask_home.scope_line(row, sources, ask_home.names(conn, sources, [scope], zone)),
        "error": WITHHELD_NOTE if withheld else ask_wait.trouble(row["error"]),
        "can_retry": row["status"] == "error",
        "layout": layout,
        "next": [
            {"text": text, "href": _question_href(text, info)} for text in (layout or {}).get("next", [])
        ],
        "passages": len(citations),
        "articles": len({item["article_id"] for item in citations if item.get("article_id")}),
        "checks": [] if withheld else _mismatches(row, citations, sources),
        "date": format_date(row["created_at"], zone),
        "model": " · ".join(part for part in (row["model"], thinking) if part),
        # 写成长文的那些，给「换成挑出来的原文」。
        "long": row["status"] == "done" and not (form and ask_forms.of(form).short),
        "resend": made.resend(row, form, info, sources),
        "nonce": secrets.token_hex(8),
        "same": made.how(choice),
    }
    return {"title": title[:60], "result": result}


def _mismatches(row: dict, citations: list[dict], sources) -> list[dict]:
    """和原文没对上的句子，写给读者看：这几页上不显示出处编号，句子里和句尾的「[99]」去掉。"""
    def told(problem: str) -> str:
        said = re.sub(r"\s*(?:\[\d+\])+$", "", problem).replace("标的出处", "出处")
        return said.replace("所引出处所在批次未读到", "引的那段原文这次没读到")

    def shown(sentence: str) -> str:
        # 表格的一行也算一句，竖线换成逗号。
        return re.sub(r"\s*\|\s*", "，", ask_quotes.plain(sentence).strip().strip("|").strip())

    if row["status"] != "done" or not row["answer"]:
        return []
    try:
        flags = answer_checks(row["answer"], citations, sources, row["question"] or "", row["scope"], row["stats"])
    except Exception:  # noqa: BLE001 - 核对的规则出了错，回答照样给读者看
        logger.exception("问库引用核对失败 answer_id=%s", row["id"])
        return []
    return [
        {"sentence": shown(flag["sentence"]), "problems": [told(problem) for problem in flag["problems"]]}
        for flag in flags
    ]


def _question_href(question: str, info: dict) -> str:
    """「接着问」点下去：填进框里或那一句现成的问法里，读者看过再交，不直接开写。"""
    form = ask_forms.match(question)
    if form is not None:
        return article_ask.href(form)
    kept = {key: str(info[key]) for key in ("article", "tree", "author") if info.get(key)}
    return "/ask?" + urlencode({"q": question, **kept})


@router.get("/ask/{answer_id}/passages")
def ask_passages(request: Request, answer_id: int):
    """这一次读过的原文。挑出来的（以前是写进去的）在前，可以标「不相关」、补一篇漏了的。"""
    settings = request.app.state.settings
    zone = settings.display_timezone
    with database(request) as conn:
        sources = active_sources(request, conn)
        ids = [source.id for source in sources]
        row = queries.get_answer(conn, answer_id)
        if row is None:
            raise HTTPException(status_code=404)
        citations, _withheld = withhold_citations(conn, row["citations"] or [], sources)
        shown = cited_titles(conn, citations, sources, zone)
        labels = feedback_marks(conn, answer_id)
        # 补的「漏了的文章」只列现在还展示的，不按编号把隐藏文章的标题显示出来（B3）。
        visible = queries.visible_article_ids(conn, [item["article_id"] for item in labels["missing"]], ids)
        missing = cited_titles(
            conn, [item for item in labels["missing"] if item["article_id"] in visible], sources, zone
        )
        banner = queries.sample_state(conn, ids)
    marked = {f"{article}:{chunk}:{digest}" for article, chunk, digest in labels["irrelevant"]}
    items = []
    for item in shown:
        key = f"{item['article_id']}:{item['ord']}:{citation_hash(item)}"
        items.append({**item, "key": key, "marked": key in marked})
    form = ask_forms.stored(row["scope"])
    return render_page(
        request, "ask_passages.html",
        {
            "nav": "search",
            "title": "读过的原文",
            "sources": sources,
            "sample_banner": banner,
            "result": {
                "id": answer_id, "title": ask_home.plain_title(form, row), "status": row["status"],
                "arranged": ask_forms.arranged(row["scope"], row["stats"]),
            },
            "used": [item for item in items if item.get("cited")],
            "rest": [item for item in items if not item.get("cited")],
            "terms": row["terms"] or [],
            "missing": missing,
            "feedback_error": FEEDBACK_ERRORS.get(request.query_params.get("feedback_error") or "", ""),
        },
    )


_MARK = re.compile(r"(\d{1,18}):(\d{1,9}):([0-9a-f]{32})(?::(\d{1,3}))?")


@router.post("/ask/{answer_id}/feedback")
async def ask_feedback(request: Request, answer_id: int):
    """标一段原文不相关（再点一次取消），或补一篇漏了的文章。"""
    if not _same_origin(request):
        raise HTTPException(status_code=403, detail="跨站请求被拒绝")
    form = await request.form()
    fields = {key: value for key, value in form.items() if isinstance(value, str)}
    return await run_in_threadpool(_feedback, request, answer_id, fields)


def _feedback(request: Request, answer_id: int, fields: dict[str, str]):
    page = f"/ask/{answer_id}/passages"
    with database(request) as conn:
        if queries.get_answer(conn, answer_id) is None:
            raise HTTPException(status_code=404)
        if mark := _MARK.fullmatch(fields.get("mark", "")):
            article_id = parse_int(mark[1])
            try:
                toggle_irrelevant(conn, answer_id, article_id, int(mark[2]), mark[3])
            except ValueError:
                return RedirectResponse(f"{page}?feedback_error=changed#feedback-error", status_code=303)
            return RedirectResponse(page + (f"#c-{mark[4]}" if mark[4] else ""), status_code=303)
        if fields.get("ref") is not None:
            try:
                add_missing(
                    conn, answer_id, fields["ref"], fields.get("note", ""),
                    source_ids=[source.id for source in active_sources(request, conn)],
                )
            except ValueError as exc:
                code = "absent" if str(exc).startswith("库里没有") else "ref"
                return RedirectResponse(f"{page}?feedback_error={code}#missing", status_code=303)
            return RedirectResponse(f"{page}#missing", status_code=303)
    raise HTTPException(status_code=400, detail="缺少 mark 或 ref")


@router.post("/ask/{answer_id}/retry")
def ask_retry(request: Request, answer_id: int):
    if not _same_origin(request):
        raise HTTPException(status_code=403, detail="跨站请求被拒绝")
    with database(request) as conn:
        if queries.get_answer(conn, answer_id) is None:
            raise HTTPException(status_code=404)
        retry(conn, request.app.state.settings, answer_id)
    return RedirectResponse(f"/ask/{answer_id}", status_code=303)
