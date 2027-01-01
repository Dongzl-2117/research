"""「AI 整理」那一块：正在读的写走到哪一步，读完的是开头两三句和挑出来的几段原文，没读成的写原因。

/ask/{id} 放全的；还在读的时候 search.js 隔几秒取一次短的（/ask/{id}/part）换上。模板 _made.html。
只读库，打开页面不调模型。
"""

from __future__ import annotations

import re
import secrets
from dataclasses import replace

from markupsafe import Markup, escape

from researchlib import ask_arrange, ask_forms, ask_quotes, ask_wait, bylines, quote_blocks, speakers
from researchlib.ask import scope_json, written
from researchlib.ask_model import DEPTH_FAST, DEPTH_FULL, FAST_EFFORT, default_choice, recorded_choice
from researchlib.web import ask_home, queries
from researchlib.web.passages import heading, words
from researchlib.web.present import format_date
from researchlib.web.queries import Scope
from researchlib.web.routes import WITHHELD_NOTE, _query_string, cited_titles, withhold_citations
from researchlib.web.scoping import saved_ask_filters

# 换一次地方就要跟着带的几栏：谁写的、哪家公司、哪段时间、哪一篇。
SCOPE_KEYS = ("author", "source", "saved_sources", "company", "from", "to", "article", "tree")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def latest(conn, settings, scope: Scope, form: dict) -> dict | None:
    """这个问题、这个范围最近读完的（没有就是正在读的）那一条，只读了一部分的也算。没有是 None。

    写法换过一版以后，以前挑好的照样给：读者等过、花过钱，摆的又是原文；要照新写法再来，全的那一页上有「再整理一遍」。
    """
    either = replace(default_choice(settings), depth=DEPTH_FAST)
    stored = {**scope_json(scope), "form": form}
    found = written(conn, ask_forms.title(form), stored, either, since=ask_forms.ARRANGED)
    return queries.get_answer(conn, found) if found else None


def block(conn, settings, sources, row: dict, *, whole: bool = False) -> dict:
    """row 是 queries.get_answer 的一行，要是 ask_forms.arranged 的。whole 是连挑出来的原文一起放。"""
    scope, stats, status = row["scope"] or {}, row["stats"] or {}, row["status"]
    form = ask_forms.stored(scope)
    zone = settings.display_timezone
    # 后来被隐藏的文章、停用来源的原文不再展示；挑了它们的那一页整个收起（R6）。
    citations, withheld = withhold_citations(conn, row["citations"] or [], sources)
    info = saved_ask_filters(scope, sources)
    choice = recorded_choice(settings, stats)
    kept = {key: info[key] for key in SCOPE_KEYS if key != "saved_sources" and info.get(key)}
    out = {
        "id": row["id"], "status": status, "whole": whole,
        "title": ask_home.plain_title(form, row),
        "error": WITHHELD_NOTE if withheld else ask_wait.trouble(row["error"]) if status == "error" else "",
        "can_retry": status == "error",
        "wait": None, "lead": "", "groups": [], "picked": 0,
        "nothing": ask_forms.of(form).nothing or row["answer"],
        "date": format_date(row["created_at"], zone),
    }
    if status == "running":
        out["wait"] = ask_wait.progress(row, ask_wait.typical(conn, fast=ask_wait.is_fast(stats)))
    arranged = ask_arrange.from_json(stats.get("arranged")) if status == "done" and not withheld else None
    if arranged is None or not arranged.groups:
        return out
    page = "" if whole else f"/ask/{row['id']}"
    out |= {"lead": _lead(arranged.lead, page), "picked": len(arranged.cuts)}
    if not whole:
        return out
    by_number = {item["n"]: item for item in citations}
    used = cited_titles(
        conn, [{**by_number[cut.n], "said": cut.text} for cut in arranged.cuts], sources, zone)
    at = 0
    for group in arranged.groups:
        items = []
        for cut in group.cuts:
            at += 1
            said = f"{group.title}\n{ask_arrange.told(arranged.lead, at)}"
            items.append({"number": at, **_picked(used[at - 1], cut, said)})
        out["groups"].append({"title": group.title, "items": items})
    picked = [item for group in out["groups"] for item in group["items"]]
    voices = speakers.told_by(conn, [(item["article_id"], item["shown"].pieces) for item in picked], sources)
    credits = quote_blocks.credits(conn, [(item["article_id"], item["shown"].lines) for item in picked])
    columns = bylines.names(conn, [item["article_id"] for item in picked if item["article_id"]])
    for item, (guest, alone), credit in zip(picked, voices, credits, strict=True):
        item |= {"guest": guest, "alone": alone, "quoted": credit.label, "words": words(item["shown"], credit),
                 "column": columns.get(item["article_id"], "")}
    out |= {
        "read": len(citations),
        "articles": len({item["article_id"] for item in citations if item.get("article_id")}),
        "missed": bool(stats.get("failed_batches")),
        "partial": bool(choice and choice.fast and not stats.get("read_all")),
        "model": " · ".join(
            part for part in (row["model"], ask_home.THINKING.get(choice.effort, "") if choice else "") if part
        ),
        "resend": resend(row, form, info, sources),
        "same": how(choice),
        "full": how(choice, full=True),
        "nonce": secrets.token_hex(8),
        "found_href": "" if form["id"] == "day" else "/search?" + _query_string(
            **{"q": ask_forms.title(form), **kept}),
    }
    return out


def _picked(item: dict, cut: ask_arrange.Cut, said: str = "") -> dict:
    """挑出来的一段，排成 _find.html 里 said 要的样子。said 是开头和小标题里说到它的话。"""
    shown = ask_arrange.laid(item, cut, said)
    return {
        "article_id": item.get("article_id"), "url": item["url"], "author": item["author"], "date": item["date"],
        "iso": item["date"] if _DATE.fullmatch(item["date"]) else "",
        "title": item["title"],
        "heading": heading(item["heading"], item["title"], filing=shown.filing),
        "filing": shown.filing,
        "shown": shown, "hidden": shown.hidden, "opener": "上下文",
        "zh": [line for line in cut.zh.split("\n") if line.strip()],
    }


def _lead(text: str, page: str) -> Markup:
    """开头几句，[3] 换成一个小数字，点它就到下面（不在这一页上就到那一页）的第 3 段。"""
    out, at = Markup(""), 0
    for match in ask_quotes.MARK.finditer(text):
        out += escape(text[at : match.start()])
        if number := match["n"]:
            beside = " and" if at and at == match.start() else ""  # 两个数字挨着，中间留空
            out += Markup('<a class="ref{}" href="{}#p-{}" aria-label="第 {} 段原文">{}</a>').format(
                beside, page, number, number, number
            )
        at = match.end()
    return out + escape(text[at:])


def resend(row: dict, form: dict | None, info: dict, sources) -> dict[str, str]:
    """重发这个问题用的几个字段：「再整理一遍」「读完全部再整理一遍」。"""
    fields = {key: str(value) for key, value in info.items() if key in SCOPE_KEYS and value}
    asked = (row["scope"] or {}).get("source_ids") or []
    if len({source.author for source in sources if source.id in asked}) > 1:
        # 当时看的是全库：按现在的全库重来，后来新接的来源也算。
        fields.pop("saved_sources", None)
    if form is None or form["id"] == "free":
        return fields | {"q": row["question"]}
    return fields | {"form": form["id"], **{f"slot_{name}": text for name, text in form["slots"].items()}}


def how(choice, *, full: bool = False) -> dict[str, str]:
    """重来时读多少、用哪个模型：和那一次一样。只读了一部分的改成全读时，想多深换回全读的默认（读者自己选过的照旧）。"""
    if choice is None:
        return {}
    effort = "" if full and choice.effort == FAST_EFFORT[choice.provider] else choice.effort
    return {"depth": DEPTH_FULL if full else choice.depth, "llm": f"{choice.provider}:{effort}"}
