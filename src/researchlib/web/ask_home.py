"""问 AI 那一页（/ask）上的五句现成的问法、左栏「问过的」，还有「问过的」那几行怎么写。

只查库，不调模型。
"""

from __future__ import annotations

import secrets
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from researchlib import ask_forms, ask_layout
from researchlib.ask_model import menu as ask_model_menu
from researchlib.llm import llm_configured
from researchlib.sources import authored_sources
from researchlib.web import queries
from researchlib.web.present import format_date
from researchlib.web.routes import _source_map, display_titles

# 五句现成的问法里先填好的字：直接点就能问，也看得出该填什么。
EXAMPLES: dict[str, dict[str, str]] = {
    "explain": {"company": "泡泡玛特"},
    "compare": {"a": "开市客", "b": "山姆"},
    "change": {"author": "方伟", "company": "泡泡玛特"},
    "debate": {"topic": "Meta 的 AI 投入"},
    "critique": {"claim": ""},
}
TOPICS = ("Meta 的 AI 投入", "拼多多的 Temu", "腾讯的 AI", "即时零售", "英伟达的护城河")
# 每种问法在按钮上叫什么。
KINDS = {
    "explain": "讲懂一家公司", "compare": "两家放在一起比", "change": "看法怎么变的", "debate": "几位作者在争什么",
    "critique": "帮我挑毛病",
}
# 左栏里列几条，再早的在「问过的」整页里。
PAST = 30
# 思考强度给读者看的说法。
THINKING = {"low": "想得快", "medium": "想得适中", "high": "想得深", "xhigh": "想得最深", "max": "想得最深"}


def starters(conn, settings, sources, info: dict, filled: dict | None = None) -> dict:
    """五句现成的问法各填好什么。从公司页、作者页点过来的，照那一家、那一位填。"""
    ids = [source.id for source in sources]
    values = {name: dict(slots) for name, slots in EXAMPLES.items()}
    if info["company"] and (company := queries.get_company(conn, info["company"])):
        about_it = company["name_zh"]
        for name, slot in (("explain", "company"), ("change", "company"), ("debate", "topic")):
            values[name][slot] = about_it
        # 和谁比由读者填。正好是例子里的一家，另一家才照例子填上。
        pair = list(EXAMPLES["compare"].values())
        other = next(name for name in pair if name != about_it) if about_it in pair else ""
        values["compare"] = {"a": about_it, "b": other}
    # 「看法怎么变的」只能问作者，公司财报没有看法。
    writers = sorted({source.author for source in authored_sources(sources) if source.author}, key=_first_author)
    if info["author"] in writers:
        values["change"]["author"] = info["author"]
    for name, slots in (filled or {}).items():
        if name in values:
            values[name].update({slot: text for slot, text in slots.items() if slot in values[name]})
    return {
        "forms": values,
        "form_authors": writers,
        "companies": queries.company_names(conn, ids),
        "topics": TOPICS,
        "kinds": KINDS,
        "llm_ready": llm_configured(settings),
        "nonce": secrets.token_hex(8),
    }


def _first_author(name: str) -> tuple[int, str]:
    return (0 if name == EXAMPLES["change"]["author"] else 1, name)


def names(conn, sources, scopes: list[dict], zone: str) -> dict:
    """这几次提问限定的文章、目录和公司现在叫什么。文章只认还展示着的，隐藏了的不把标题露出来。"""
    ids = [scope.get(key) for scope in scopes for key in ("article_id", "tree_id")]
    seen = queries.visible_article_ids(conn, ids, [source.id for source in sources])
    rows = queries.title_rows(conn, sorted(seen))
    shown = display_titles(conn, rows, _source_map(sources), zone)
    return {
        "articles": {row["id"]: shown.get(row["id"]) or row["title"] for row in rows},
        "companies": queries.company_titles(conn, [scope.get("company_id") for scope in scopes]),
    }


def about(scope: dict, names: dict) -> str:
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


def models(settings) -> list[dict]:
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


def past(conn, sources, zone: str, limit: int, offset: int = 0, without: tuple[str, ...] = ()) -> list[dict]:
    rows = queries.recent_answers(conn, limit, offset, without)
    known = names(conn, sources, [row["scope"] or {} for row in rows], zone)
    ids = [source.id for source in sources]
    seen = queries.visible_article_ids(conn, [item for row in rows for item in row["cited"] or []], ids)
    out = []
    for row in rows:
        kept = all(item in seen for item in row["cited"] or [])
        said = {"running": "正在读", "error": "没做完，点开可以再来一遍"}.get(row["status"], "")
        if not said:
            # 引用的文章后来被隐藏、来源停用了：回答整条收起，列表里也不留开头那句（R6）。
            said = ask_layout.opening(row["opening"]) if kept else "引用的原文已经不展示了"
        form, article = ask_forms.stored(row["scope"]), (row["scope"] or {}).get("article_id")
        # 文章页上问的，点过去看它在那一句旁边。
        beside = form is not None and ask_forms.of(form).article and article in known["articles"]
        out.append({
            "href": f"/articles/{article}#a-{row['id']}" if beside else f"/ask/{row['id']}",
            "title": plain_title(form, row),
            "scope": scope_line(row, sources, known),
            "date": format_date(row["created_at"], zone),
            "said": said,
        })
    return out


def panel(conn, settings, current: int | None = None) -> dict:
    """左栏「问过的」：按天分组，新的在前，current 是正开着的那一条。只写题目，不查引用的文章。"""
    zone = ZoneInfo(settings.display_timezone)
    rows = queries.recent_answers(conn, PAST + 1, 0, ask_forms.NOTE_FORMS)
    today = datetime.now(zone).date()
    days: list[dict] = []
    for row in rows[:PAST]:
        day = _day(row["created_at"].astimezone(zone).date(), today)
        if not days or days[-1]["day"] != day:
            days.append({"day": day, "rows": []})
        days[-1]["rows"].append({
            "href": f"/ask/{row['id']}", "title": plain_title(ask_forms.stored(row["scope"]), row),
            "on": row["id"] == current, "note": {"running": "正在读", "error": "没做完"}.get(row["status"], ""),
        })
    return {"days": days, "more": len(rows) > PAST}


def _day(day: date, today: date) -> str:
    if day >= today - timedelta(days=1):
        return "今天" if day >= today else "昨天"
    return f"{day.month} 月 {day.day} 日" if day.year == today.year else f"{day.year} 年 {day.month} 月 {day.day} 日"


def plain_title(form: dict | None, row: dict) -> str:
    if form is not None:
        return ask_forms.title(form)
    return ask_forms.OLD_BUTTONS.get(row["question"], row["question"])


def scope_line(row: dict, sources, names: dict) -> str:
    """题目下面那一行：这次只看了哪里。看的是全库就不写。"""
    scope = row["scope"] or {}
    form = ask_forms.stored(scope)
    if form is not None and ask_forms.of(form).article:
        # 文章页上的几种问法，有的看这一篇，有的恰好是看别的文章。
        return f"在{about(scope, names)}里问的"
    parts = [about(scope, names)]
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
    if since or until:
        parts.append(span(since, until))
    kept = "，".join(part for part in parts if part)
    # 日期、英文名前面空一格。
    return f"只看{' ' if kept[0].isascii() else ''}{kept}" if kept else ""


def span(since: str, until: str) -> str:
    if since and until:
        return since if since == until else f"{since} 至 {until}"
    return f"{since} 以后" if since else f"{until} 以前"
