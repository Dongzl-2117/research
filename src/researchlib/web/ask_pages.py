"""问库的几页：首页（/ask）、回答（/ask/{id}，等着写和写好了是同一页）、问过的（/ask/past）、用到的原文（/ask/{id}/passages）。

- 打开这几页不调用模型。花钱的只有 POST /ask 和「重新写」。
- 文章页上问的（选中一句、读到一半问一句）写在那一句旁边，内容从 /ask/{id}/note 取，见 article_ask。
- 问题有两种来法：在框里自己写；五句现成的问法填空（ask_forms）。框里写的正好是某一句现成的问法，就按那种问法写。
- 同一个问题、同一个范围 30 天里写好过的，直接打开那一篇，页面上可以「再写一篇」（ask.written）。
- 回答排成什么样在 ask_layout，等的时候显示什么在 ask_wait，样式 static/ask.css，脚本 static/ask.js。
  没有脚本时：等回答的页面每 8 秒自己刷新，别的照常用。
"""

from __future__ import annotations

import hashlib
import logging
import re
import secrets
from datetime import date, datetime, timedelta
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse
from starlette.concurrency import run_in_threadpool

from researchlib import ask_forms, ask_gather, ask_layout, ask_quotes, ask_wait
from researchlib.ask import PRESETS, is_preset, retry, start
from researchlib.ask_model import DEPTH_FULL, FAST_EFFORT, form_choice, recorded_choice
from researchlib.ask_model import menu as ask_model_menu
from researchlib.feedback import add_missing, citation_hash, toggle_irrelevant
from researchlib.feedback import marks as feedback_marks
from researchlib.llm import llm_configured
from researchlib.sources import authored_sources
from researchlib.web import article_ask, queries
from researchlib.web.present import format_date
from researchlib.web.routes import (
    WITHHELD_NOTE,
    _author_groups,
    _query_string,
    _safe_checks,
    _same_origin,
    _source_map,
    active_sources,
    cited_titles,
    database,
    display_titles,
    render_page,
    withhold_citations,
)
from researchlib.web.scoping import parse_int, resolve_ask_scope, saved_ask_filters

router = APIRouter()
logger = logging.getLogger("researchlib.web.ask_pages")

SCOPE_KEYS = ("author", "source", "saved_sources", "company", "from", "to", "article", "tree")
# 五句现成的问法里先填好的字：直接点就能问，也看得出该填什么。
EXAMPLES: dict[str, dict[str, str]] = {
    "explain": {"company": "泡泡玛特"},
    "compare": {"a": "开市客", "b": "山姆"},
    "change": {"author": "方伟", "company": "泡泡玛特"},
    "debate": {"topic": "Meta 的 AI 投入"},
    "critique": {"claim": ""},
}
TOPICS = ("Meta 的 AI 投入", "拼多多的 Temu", "腾讯的 AI", "即时零售", "英伟达的护城河")
# 问不了模型时（次数满了、没有凭证）首页上列几段找到的原文。
FOUND = 12
PAST_ON_HOME = 4
PAST_PER_PAGE = 50
FEEDBACK_ERRORS = {
    "ref": "贴文章链接或编号，例如 /articles/123",
    "absent": "库里没有这篇文章",
    "changed": "回答的出处已更新，请重新核对这一段",
}


# —— 首页 ——


@router.get("/ask")
def ask_page(request: Request):
    params = request.query_params
    with database(request) as conn:
        sources = active_sources(request, conn)
        _scope, info = resolve_ask_scope(params, sources)
        filled = {params.get("form") or "": {name[5:]: value for name, value in params.items() if name[:5] == "slot_"}}
        context = _home(
            request, conn, sources, info,
            question=(params.get("q") or PRESETS.get(params.get("preset") or "", ""))[:500], filled=filled,
        )
    return render_page(request, "ask.html", context)


@router.post("/ask")
async def ask_submit(request: Request):
    """找原文、登记，马上跳到回答页；模型在后台写，回答页自己刷新。"""
    if not _same_origin(request):
        raise HTTPException(status_code=403, detail="跨站请求被拒绝")
    form = await request.form()
    fields = {key: value for key, value in form.items() if isinstance(value, str)}
    # 找原文要半秒到几秒，放在线程池里，不占事件循环。
    return await run_in_threadpool(_submit, request, fields)


def _submit(request: Request, fields: dict[str, str]):
    settings = request.app.state.settings
    params = {key: fields.get(key, "") for key in SCOPE_KEYS}
    if fields.get("when"):
        params["from"], _, params["to"] = fields["when"].partition("..")
    question = fields.get("q", "").strip()[:500]
    picked = fields.get("form", "")
    slots = {name[5:]: value for name, value in fields.items() if name.startswith("slot_")}
    provider, _, effort = fields.get("llm", "").partition(":")
    # 对不上的值按默认，不让整页报错。
    choice = form_choice(
        settings, provider or fields.get("model"), effort or fields.get("effort"), fields.get("depth")
    )
    with database(request) as conn:
        sources = active_sources(request, conn)
        scope, info = resolve_ask_scope(params, sources)
        form, problem = _picked_form(picked, slots, question, scope, sources)
        if not problem and form is None and not question:
            return RedirectResponse("/ask?" + _query_string(**params), status_code=303)
        result: dict = {}
        if not problem:
            result = start(
                conn, settings, question, scope, sources, choice=choice, form=form,
                request_id=_request_id(fields, question, form, params), reuse=not fields.get("again"),
            )
            if result["id"] is not None:
                note = "?again=1" if result.get("reused") else ""
                return RedirectResponse(f"/ask/{result['id']}{note}", status_code=303)
        found = cited_titles(conn, result.get("citations") or [], sources, settings.display_timezone)
        context = _home(
            request, conn, sources, info, question="" if picked else question, filled={picked: slots},
            problem=problem or result.get("error") or "", at=picked if picked in EXAMPLES else "",
            found=found[:FOUND], terms=result.get("terms"),
        )
    return render_page(request, "ask.html", context, status_code=400 if problem else 200)


def _picked_form(picked: str, slots: dict, question: str, scope, sources) -> tuple[dict | None, str]:
    """这次按哪种问法写，和填得不对时给读者看的话。读者自己打的问题是 free；按天页、作者页、公司页带过来的几句
    固定问题有自己的找法，不套问法。"""
    if picked:
        try:
            form = ask_forms.clean(picked, slots)
            if form:
                ask_gather.check(form, scope, sources)
            return form, ""
        except ValueError as exc:
            return None, f"{exc}。"
    if not question or is_preset(question):
        return None, ""
    if (form := ask_forms.match(question)) is not None:
        try:
            ask_gather.check(form, scope, sources)
            return form, ""
        except ValueError:
            pass  # 只是写得像，范围或作者对不上：照普通问题答。
    return ask_forms.clean("free", {"question": question}), ""


def _request_id(fields: dict, question: str, form: dict | None, params: dict) -> str:
    """连点两下只算一次：同一页、同一个问题算出同一个编号。改了问题再交是另一个。"""
    nonce = fields.get("nonce", "")
    if not nonce:
        return ""
    parts = [nonce, question, repr(form), repr(sorted(params.items())), fields.get("depth", ""),
             fields.get("llm", ""), fields.get("again", "")]
    return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()[:40]


def _home(
    request: Request, conn, sources, info: dict, *, question: str = "", filled: dict | None = None,
    problem: str = "", at: str = "", found: list[dict] | None = None, terms: list | None = None,
) -> dict:
    settings = request.app.state.settings
    zone = settings.display_timezone
    allowed = _allowed(sources, info)
    authors = list(_author_groups(allowed)[1])
    names = queries.company_names(conn, [source.id for source in sources])
    subject = _subject(conn, sources, info, zone)
    values = {name: dict(slots) for name, slots in EXAMPLES.items()}
    if info["company"] and (company := queries.get_company(conn, info["company"])):
        about = company["name_zh"]
        for name, slot in (("explain", "company"), ("change", "company"), ("debate", "topic")):
            values[name][slot] = about
        # 和谁比由读者填。正好是例子里的一家，另一家才照例子填上。
        pair = list(EXAMPLES["compare"].values())
        values["compare"] = {"a": about, "b": next(name for name in pair if name != about) if about in pair else ""}
    # 「看法怎么变的」只能问作者，公司财报没有看法。
    writers = sorted({source.author for source in authored_sources(sources) if source.author}, key=_first_author)
    if info["author"] in writers:
        values["change"]["author"] = info["author"]
    for name, slots in (filled or {}).items():
        if name in values:
            values[name].update({slot: text for slot, text in slots.items() if slot in values[name]})
    return {
        "nav": "ask",
        "title": "问库",
        "sources": sources,
        "sample_banner": queries.sample_state(conn, [source.id for source in sources]),
        "question": question,
        "problem": problem,
        "problem_at": at,
        "found": found or [],
        "terms": terms or [],
        "filters": info,
        "subject": subject,
        "one_article": bool(info.get("article") or info.get("tree")),
        "authors": authors,
        "periods": _periods(datetime.now(ZoneInfo(zone)).date(), info),
        "models": _models(settings),
        "llm_ready": llm_configured(settings),
        "forms": values,
        "form_authors": writers,
        "companies": names,
        "topics": TOPICS,
        "past": _past(conn, sources, zone, PAST_ON_HOME, without=ask_forms.NOTE_FORMS),
        "nonce": secrets.token_hex(8),
    }


def _allowed(sources, info: dict) -> list:
    if info.get("source"):
        return [source for source in sources if source.id == info["source"]]
    if "source_options" in info:
        return [source for source in sources if source.id in info["source_options"]]
    return sources


def _first_author(name: str) -> tuple[int, str]:
    return (0 if name == EXAMPLES["change"]["author"] else 1, name)


def _subject(conn, sources, info: dict, zone: str) -> str:
    """从文章、目录、公司、作者页点过来的，只在那里面找。全库时是空的。"""
    scope = {f"{key}_id": parse_int(str(info.get(key) or "")) for key in ("article", "tree", "company")}
    parts = [_about(scope, _names(conn, sources, [scope], zone))]
    if not (scope["article_id"] or scope["tree_id"]):
        if info.get("source"):
            parts.append(next(source.name for source in sources if source.id == info["source"]))
        elif "source_options" in info and not info["author"] and len(info["source_options"]) < len(sources):
            kept = [source.name for source in sources if source.id in info["source_options"]]
            parts.append("、".join(kept) or "原来的来源（现在都停用了）")
    return "，".join(part for part in parts if part)


def _names(conn, sources, scopes: list[dict], zone: str) -> dict:
    """这几次提问限定的文章、目录和公司现在叫什么。文章只认还展示着的，隐藏了的不把标题露出来。"""
    ids = [scope.get(key) for scope in scopes for key in ("article_id", "tree_id")]
    seen = queries.visible_article_ids(conn, ids, [source.id for source in sources])
    rows = queries.title_rows(conn, sorted(seen))
    shown = display_titles(conn, rows, _source_map(sources), zone)
    return {
        "articles": {row["id"]: shown.get(row["id"]) or row["title"] for row in rows},
        "companies": queries.company_titles(conn, [scope.get("company_id") for scope in scopes]),
    }


def _about(scope: dict, names: dict) -> str:
    """限定的那一篇、那个目录或那家公司。"""
    if article := scope.get("article_id") or scope.get("tree_id"):
        name = names["articles"].get(article)
        if name is None:
            return "一篇已经不在库里的文章"
        return f"《{name}》" if scope.get("article_id") else f"「{name}」这个目录"
    if company := scope.get("company_id"):
        name = names["companies"].get(company)
        return f"写到{name}的文章" if name else "写到原来那家公司的文章"
    return ""


def _periods(today: date, info: dict) -> list[dict]:
    """时间那一栏：几个常用的，加上链接里带来的那一段。"""
    options = [
        ("", "不限时间"),
        (f"{today - timedelta(days=article_ask.RECENT_DAYS)}..", "最近三个月"),
        (f"{today - timedelta(days=365)}..", "最近一年"),
        (f"{today.year}-01-01..", f"{today.year} 年以来"),
    ]
    current = f"{info['from']}..{info['to']}" if info["from"] or info["to"] else ""
    if current not in {value for value, _label in options}:
        options.append((current, _span(info["from"], info["to"])))
    return [{"value": value, "label": label, "on": value == current} for value, label in options]


# 思考强度给读者看的说法。
THINKING = {"low": "想得快", "medium": "想得适中", "high": "想得深", "xhigh": "想得最深", "max": "想得最深"}


def _models(settings) -> list[dict]:
    """用哪家、想多深。第一项是默认：全读想得最深，只读最相关的想得快（ask_model）。"""
    menu = ask_model_menu(settings)
    default = menu["default"]["provider"]
    out = []
    for provider in sorted(menu["providers"], key=lambda item: item["id"] != default):
        if provider["id"] == default:
            out.append({"value": "", "label": provider["label"]})
        out += [
            {"value": f"{provider['id']}:{effort['id']}",
             "label": f"{provider['label']}，{THINKING.get(effort['id'], effort['label'])}"}
            for effort in provider["efforts"]
        ]
    return out


def _past(conn, sources, zone: str, limit: int, offset: int = 0, without: tuple[str, ...] = ()) -> list[dict]:
    rows = queries.recent_answers(conn, limit, offset, without)
    names = _names(conn, sources, [row["scope"] or {} for row in rows], zone)
    ids = [source.id for source in sources]
    seen = queries.visible_article_ids(conn, [item for row in rows for item in row["cited"] or []], ids)
    out = []
    for row in rows:
        kept = all(item in seen for item in row["cited"] or [])
        said = {"running": "正在写", "error": "没写完，点开可以重写"}.get(row["status"], "")
        if not said:
            # 引用的文章后来被隐藏、来源停用了：回答整条收起，列表里也不留开头那句（R6）。
            said = ask_layout.opening(row["opening"]) if kept else "引用的原文已经不展示了"
        form, article = ask_forms.stored(row["scope"]), (row["scope"] or {}).get("article_id")
        # 文章页上问的，点过去看它在那一句旁边。
        beside = form is not None and ask_forms.of(form).article and article in names["articles"]
        out.append({
            "href": f"/articles/{article}#a-{row['id']}" if beside else f"/ask/{row['id']}",
            "title": _plain_title(form, row),
            "scope": _scope_line(row, sources, names),
            "date": format_date(row["created_at"], zone),
            "said": said,
        })
    return out


# 按钮上那几句固定的问题存的是一段给模型的指令，题目和列表里换成它问的事。问的是哪家、哪位、哪篇写在下面那一行。
PRESET_TITLES = {
    PRESETS["day"]: "这段时间的主要判断有哪些？",
    PRESETS["company"]: "几位作者怎么看这家公司？",
    PRESETS["author"]: "近期最核心的判断有哪些？",
    PRESETS["article"]: article_ask.WHOLE,
}


def _plain_title(form: dict | None, row: dict) -> str:
    if form is not None:
        return ask_forms.title(form)
    if _is_day(row):
        return f"{row['scope']['date_from']} 这一天的主要判断"
    return PRESET_TITLES.get(row["question"], row["question"])


def _is_day(row: dict) -> bool:
    return row["question"] == PRESETS["day"] and bool((row["scope"] or {}).get("date_from"))


@router.get("/ask/past")
def ask_past(request: Request):
    settings = request.app.state.settings
    number = max(1, parse_int(request.query_params.get("page")) or 1)
    offset = min((number - 1) * PAST_PER_PAGE, 1_000_000)
    with database(request) as conn:
        sources = active_sources(request, conn)
        # 多取一条，看后面还有没有。
        rows = _past(conn, sources, settings.display_timezone, PAST_PER_PAGE + 1, offset)
        banner = queries.sample_state(conn, [source.id for source in sources])
    return render_page(
        request, "ask_past.html",
        {
            "nav": "ask", "title": "问过的", "sources": sources, "sample_banner": banner,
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
        context = _answer(request, conn, sources, answer_id)
        banner = queries.sample_state(conn, [source.id for source in sources])
    return render_page(
        request, "answer.html",
        {"nav": "ask", "sources": sources, "sample_banner": banner, **context},
    )


@router.get("/ask/{answer_id}/part")
def ask_part(request: Request, answer_id: int):
    """回答页中间那一块。写的时候 ask.js 隔几秒取一次换上去，写到哪里看响应头 X-Answer-Status。"""
    with database(request) as conn:
        sources = active_sources(request, conn)
        context = _answer(request, conn, sources, answer_id)
    stage = (context["result"]["wait"] or {}).get("stage", "")
    return _piece(request, "_answer.html", context, context["result"]["status"], stage)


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
        "error": WITHHELD_NOTE if withheld else row["error"] if status == "error" else "",
        "can_retry": status == "error" and not withheld,
        "checks": [] if withheld else _mismatches(row, citations, sources),
    }
    return _piece(request, "_note.html", {"note": note}, status)


def _piece(request: Request, template: str, context: dict, status: str, stage: str = ""):
    """页面上的一块，脚本取来换上。写到哪里看响应头，不让浏览器存着旧的。"""
    response = render_page(request, template, context)
    response.headers["X-Answer-Status"] = status
    response.headers["X-Answer-Stage"] = stage
    response.headers["Cache-Control"] = "no-store"
    return response


def _answer(request: Request, conn, sources, answer_id: int) -> dict:
    settings = request.app.state.settings
    zone = settings.display_timezone
    row = queries.get_answer(conn, answer_id)
    if row is None:
        raise HTTPException(status_code=404)
    scope = row["scope"] or {}
    stats = row["stats"] or {}
    form = ask_forms.stored(scope)
    info = saved_ask_filters(scope, sources)
    # 后来被隐藏的文章、停用来源的原文不再展示；引用了它们的回答整条收起（R6）。
    citations, withheld = withhold_citations(conn, row["citations"] or [], sources)
    shown = cited_titles(conn, citations, sources, zone)
    running = row["status"] == "running"
    layout = None
    if row["answer"] and not withheld and row["status"] != "error":
        layout = ask_layout.build(row["answer"], shown, form).as_dict()
    choice = recorded_choice(settings, stats)
    title = _plain_title(form, row)
    # 重发这个问题用的几个字段：「再写一篇」「读完全部再写一篇」。
    resend = {key: str(value) for key, value in info.items() if key in SCOPE_KEYS and value}
    if len({source.author for source in sources if source.id in (scope.get("source_ids") or [])}) > 1:
        # 当时看的是全库：按现在的全库重写，后来新接的来源也算。
        resend.pop("saved_sources", None)
    if form is None or form["id"] == "free":
        resend["q"] = row["question"]
    else:
        resend |= {"form": form["id"], **{f"slot_{name}": text for name, text in form["slots"].items()}}
    wait = None
    if running:
        wait = ask_wait.progress(row, ask_wait.typical(conn, fast=bool(choice and choice.fast), form=form is not None))
        if layout is None:
            wait["glimpses"] = ask_wait.glimpses(shown, row["terms"] or [], wait["turn"])
    result = {
        "id": row["id"],
        "status": row["status"],
        "kind": form["id"] if form else "",
        "title": title,
        "heading": ask_layout.heading(form, title),
        "scope": _scope_line(row, sources, _names(conn, sources, [scope], zone)),
        "error": WITHHELD_NOTE if withheld else row["error"],
        "can_retry": row["status"] == "error",
        "layout": layout,
        "wait": wait,
        "next": [
            {"text": text, "href": _question_href(text, info)} for text in (layout or {}).get("next", [])
        ],
        "passages": len(citations),
        "articles": len({item["article_id"] for item in citations if item.get("article_id")}),
        "failed": len(stats.get("failed_batches") or []),
        "checks": [] if withheld else _mismatches(row, citations, sources),
        "date": format_date(row["created_at"], zone),
        "model": " · ".join(part for part in (row["model"], THINKING.get(choice.effort, "") if choice else "") if part),
        "again": bool(request.query_params.get("again")) and row["status"] == "done",
        # 只读了一部分的，给「读完全部再写一篇」；整篇都读了的（只问一篇短文）不给。
        "partial": bool(row["status"] == "done" and choice and choice.fast and not stats.get("read_all")),
        "resend": resend,
        "nonce": secrets.token_hex(8),
        "same": _how(choice),
        "full": _how(choice, full=True),
    }
    return {"title": ("正在写：" if running else "") + title[:60], "result": result}


def _mismatches(row: dict, citations: list[dict], sources) -> list[dict]:
    """和原文没对上的句子，写给读者看：这几页上不显示出处编号，句子里和句尾的「[99]」去掉。"""
    def told(problem: str) -> str:
        said = re.sub(r"\s*(?:\[\d+\])+$", "", problem).replace("标的出处", "出处")
        return said.replace("所引出处所在批次未读到", "引的那段原文这次没读到")

    def shown(sentence: str) -> str:
        # 表格的一行也算一句，竖线换成逗号。
        return re.sub(r"\s*\|\s*", "，", ask_quotes.plain(sentence).strip().strip("|").strip())

    return [
        {"sentence": shown(flag["sentence"]), "problems": [told(problem) for problem in flag["problems"]]}
        for flag in _safe_checks(row, citations, sources)
    ]


def _how(choice, *, full: bool = False) -> dict[str, str]:
    """重写时读多少、用哪个模型：和那一次一样。只读了一部分的改成全读时，想多深换回全读的默认（读者自己选过的照旧）。"""
    if choice is None:
        return {}
    effort = "" if full and choice.effort == FAST_EFFORT[choice.provider] else choice.effort
    return {"depth": DEPTH_FULL if full else choice.depth, "llm": f"{choice.provider}:{effort}"}


def _scope_line(row: dict, sources, names: dict) -> str:
    """题目下面那一行：这次只看了哪里。看的是全库就不写。"""
    scope = row["scope"] or {}
    form = ask_forms.stored(scope)
    if form is not None and ask_forms.of(form).article:
        # 文章页上的几种问法，有的看这一篇，有的恰好是看别的文章。
        return f"在{_about(scope, names)}里问的"
    parts = [_about(scope, names)]
    recorded = scope.get("source_ids")
    if recorded is not None and not (scope.get("article_id") or scope.get("tree_id")):
        chosen = [source for source in sources if source.id in recorded]
        authors = {source.author for source in chosen}
        if not chosen:
            parts.append("现在都停用了的来源")
        elif len(authors) == 1 and len({source.author for source in sources}) > 1:
            author = next(iter(authors))
            every = all(source in chosen for source in sources if source.author == author)
            parts.append(author if every else "、".join(source.name for source in chosen))
    since, until = scope.get("date_from") or "", scope.get("date_to") or ""
    if (since or until) and not _is_day(row):
        parts.append(_span(since, until))
    kept = "，".join(part for part in parts if part)
    # 日期、英文名前面空一格。
    return f"只看{' ' if kept[0].isascii() else ''}{kept}" if kept else ""


def _span(since: str, until: str) -> str:
    if since and until:
        return since if since == until else f"{since} 至 {until}"
    return f"{since} 以后" if since else f"{until} 以前"


def _question_href(question: str, info: dict) -> str:
    """「接着问」点下去：填进框里或那一句现成的问法里，读者看过再交，不直接开写。"""
    form = ask_forms.match(question)
    if form is not None:
        return article_ask.href(form)
    kept = {key: str(info[key]) for key in ("article", "tree", "author") if info.get(key)}
    return "/ask?" + urlencode({"q": question, **kept})


@router.get("/ask/{answer_id}/passages")
def ask_passages(request: Request, answer_id: int):
    """写这一篇时读过的原文。写进去的在前，可以标「不相关」、补一篇漏了的。"""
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
            "nav": "ask",
            "title": "用到的原文",
            "sources": sources,
            "sample_banner": banner,
            "result": {"id": answer_id, "title": _plain_title(form, row), "status": row["status"]},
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
