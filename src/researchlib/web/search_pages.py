"""搜索页（/search）：一个框。出来先是能直接读的原文，想省时间再请 AI 读完（交给 ask_pages）。

12-23 起检索和问库合成这一页。Zhilin：「看看搜索和问库能不能直接合并一下 反正问库也是基于搜索结果总结的」；
「你还是要给出对应的引用部分 而不是点进去一定是全文」。

- 一条是一段原文：先摆最要紧的几句（readable），其余的点「展开」原处打开，点标题才去全文。
- 打开这一页不调模型。请 AI 读完是读者自己按的按钮，交到 POST /ask；读完挑出来的几段在 /ask/{id}（ask_pages），
  同一个问题以前读过的，最上面直接写那两三句（made）。
- 还没搜的时候，列五句现成的问法和问过的（ask_home）。
- 框下面两栏是谁写的（who）、哪段时间（when），换成 author、source、from、to 再查；翻页和别的链接只带后面这几个。
- 问题里写了日子的（「方伟昨天说了什么」），照着填哪段时间那一栏（asked_when、_those_days）；没别的要找的，
  那几天的文章一篇一篇列出来。
- view=article 一篇一张卡片；article= 只在一篇里找，默认按原文顺序。
"""

from __future__ import annotations

import itertools
import math
import re
import secrets
import time
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from urllib.parse import quote
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse
from markupsafe import Markup

from researchlib import (
    ask_forms,
    ask_gather,
    ask_wait,
    asked_when,
    by_title,
    bylines,
    embeddings,
    quote_blocks,
    readable,
    rerank,
    speakers,
)
from researchlib.filings import UPDATE, on_request, plain, series
from researchlib.filings.topic import Groups, answered, footnote, mentions, written
from researchlib.financial_evidence import numeric_signature
from researchlib.llm import llm_configured
from researchlib.present_text import polish_display_text
from researchlib.retrieval import (
    OFFICIAL_ON_A_PAGE,
    OFFICIAL_SHARE,
    analyze,
    filings_wanted,
    full_match_counts,
    hold_back,
    in_its_words,
    names_him,
    official_ids,
    report_ids,
    search_articles,
    search_fragments,
    uncollected,
    without_authors,
)
from researchlib.snippets import highlight_snippet, highlight_title
from researchlib.sources import OFFICIAL_KINDS, authored_sources, called
from researchlib.web import article_ask, ask_home, made, queries
from researchlib.web.passages import heading, words
from researchlib.web.present import day_key, format_date, page_window
from researchlib.web.queries import Scope
from researchlib.web.routes import (
    _author_groups,
    _card,
    _decorate,
    _page_number,
    _query_string,
    _source_map,
    active_sources,
    database,
    display_titles,
    render_page,
)
from researchlib.web.scoping import resolve_scope

router = APIRouter()

PAGE_SIZE = 20
# 公司财报的表格，一条里至少摆几行。
TABLE_ROWS = 5
# 和前面一条重了、换成别的几句的，把问的答上这么多才列。
ANSWERS_LEAST = 0.65
# 小模型重排时，这段讲没讲生意的分（chunk_mechanism）加多少：主体在讲的 2，没在讲的 0，讲到一些的、没打过的不加不减。
TELLS = {2: 1.7, 0: -1.1}
# 问的是一个数的（Query.number），上面这样加减只算这么多：答案常是光报数的一段，全算就被讲道理的压在后面。
NUMBER_TELLS = 0.5
# 问眼下的事（Query.today）时，登了一年以上的每多一年扣多少分，最多扣多少（_out_of_date）。
A_YEAR, OLDEST = 0.2, 1.5
# 问公司哪一期的数（Query.that_time）时，不是写那一期的先扣多少，连隔的年数一起最多扣多少。顶设低了，2014 年写的和去年
# 写的分不出先后。
OTHER_TIME, FARTHEST = 1.0, 4.0
# 排在最前的几条，再看同一段里有没有别的几句更答得上（_better_told）：看几条，一共读几处，高出多少才换，分到多少的
# 不用看，最多读几秒；换完排先后，多出来的分只算这么多成。
LOOK = 10
READS = 12
BETTER = 1.3
ENOUGH = 3.0
SPARE_S = 0.25
COUNTED = 0.5
# 前几条先读，后面的减这么多再排：读者先看到前几条，机器忙时后面的可能读不到。
FIRST, LATER = 5, 0.3
# 公司自己讲生意的那一段，摆在作者的几段后面（_with_its_words）。
AFTER = 3
QUERY_CHARS = 500
# 时间那一栏逐年列几年，再往前并成一项。
YEARS = 5


@router.get("/search")
def search(request: Request):
    params = narrowed(request.query_params)
    # 别的页面点过来、带着填好的一句现成的问法。
    filled = {params.get("form", ""): {name[5:]: value for name, value in params.items() if name[:5] == "slot_"}}
    with database(request) as conn:
        sources = active_sources(request, conn)
        return page(request, conn, sources, params, (params.get("q") or "").strip()[:QUERY_CHARS], filled=filled)


def narrowed(params) -> dict[str, str]:
    """框下面两栏换成 author、source、from、to。链接里直接带着这几个的照旧。"""
    out = dict(params.items())
    if "who" in out:
        kind, _, value = out.pop("who").partition(":")
        out["author"] = value if kind == "author" else ""
        out["source"] = value if kind == "source" else ""
    # 选了「自己选日期」的，用旁边两个日期框里填的。
    if (when := out.pop("when", "pick")) != "pick":
        out["from"], _, out["to"] = when.partition("..")
    return out


def _those_days(params: dict, query: str, sources, today: date) -> tuple[dict, asked_when.When | None]:
    """问题里写了日子的，照着填「哪段时间」那一栏：（换好的几栏, 读出来的日子）。

    said 是上一次从问题里读来的哪几天。那一栏还是它，跟着现在这句话重新读；读者在那一栏另选了的（包括「不限时间」）、
    别的页面点过来时带着日期的，照选的。
    """
    params = dict(params)
    said, chosen = params.get("said"), _span(params.get("from"), params.get("to"))
    if said and chosen == said:
        said, chosen = None, ""
        params["from"] = params["to"] = params["said"] = ""
    inside = params.get("article") or params.get("tree")
    when = None if inside or not query else asked_when.read(query, today, called(sources))
    if when is not None and not said and not chosen and (when.since or when.until):
        params["from"], params["to"] = (day.isoformat() if day else "" for day in (when.since, when.until))
        params["said"] = _span(params["from"], params["to"])
    return params, when


def _span(since: str | None, until: str | None) -> str:
    return f"{since or ''}..{until or ''}" if since or until else ""


def page(
    request: Request, conn, sources, params: dict, query: str, *,
    filled: dict | None = None, problem: str = "", at: str = "", status_code: int = 200, answer: dict | None = None,
    missed: str = "",
):
    """这一页。problem 是交给 AI 没交成时给读者看的话，at 是哪一句现成的问法填错了。

    answer 是正在读的、没读成的那一条（/ask/{id}，ask_pages），进度放在最上面；没给的看这个问题以前读过没有。
    missed：问题里写的那几天没有写到它的，不限时间再找，最上面说一句。
    """
    settings = request.app.state.settings
    params, when = _those_days(params, query, sources, _today(settings))
    scope, info, context = frame(request, conn, sources, params, query)
    if not query:
        context |= ask_home.starters(conn, settings, sources, info, filled)
        context |= {"who": _who(sources, {}, info), "problem": problem, "problem_at": at}
        return render_page(request, "search.html", context, status_code=status_code)
    looked, base, number = looks_for(query), context.pop("base"), _page_number(params.get("page"))
    everything = when is not None and when.everything
    if when is not None:
        looked = " ".join(when.authors) if everything else looks_for(when.rest)
        if not everything and base["said"] and not (base["from"] or base["to"]) and _just_now(when, settings):
            looked = f"最近 {looked}"  # 那几天没写到、不限时间再找的，也先看新近的
    found = None
    if params.get("view") != "article" and not everything:
        by_position = params.get("sort") != "score"
        found = _passages(conn, settings, sources, scope, base, looked, number, by_position)
    # 只写了作者名、没有要找的词时按文章列（这位作者的文章）；只问哪几天的，列那几天的。
    if found is None:
        inside = scope
        if everything and not (when.authors or info["author"] or info["source"]):
            written = {source.id for source in authored_sources(sources)}
            inside = replace(scope, source_ids=[one for one in scope.source_ids if one in written])
        found = _articles(conn, settings, sources, inside, base, looked, number, everything=everything)
    if base["said"] and base["said"] == _span(base["from"], base["to"]) and number == 1 and _not_there(found):
        # 那几天没有写到它的：不限时间再找一遍。
        missed = " ".join(filter(None, [
            "、".join(when.authors), ask_home.span(base["from"], base["to"]),
            "没有文章，下面是最近的" if everything
            else ask_forms.fill("没有写到{what}，下面是别的时候写的", {"what": found.get("lacking") or "它"})]))
        return page(request, conn, sources, {**params, "from": "", "to": ""}, query,
                    filled=filled, problem=problem, at=at, status_code=status_code, answer=answer, missed=missed)
    if found["page"] != number:
        # 书签里的页码超出现在的结果时，重新取最后一页的内容。
        last = request.url.include_query_params(page=found["page"]).query
        return RedirectResponse(f"/search?{last}", status_code=303)
    to_fetch = found.pop("to_fetch")
    context |= found
    context["who"] = _who(sources, found.pop("counts"), info)
    context["problem"], context["missed"] = problem, missed
    if number == 1:
        if answer is None and not problem:
            form = ask_gather.recognise(conn, query, scope, sources)
            answer = made.latest(conn, settings, scope, form)
        if answer is not None:
            context["made"] = made.block(conn, settings, sources, answer)
        elif not (missed and everything):  # 问的那几天没有文章的，没有东西给它读
            listed = bool(context["passages"] or context["results"])
            # 一段都没搜到，或者要的那家的财报库里没有：交给 AI，它读之前先去取（on_request）。
            fetches = (not listed or to_fetch != "") and not problem and on_request.worth_trying(
                conn, ask_gather.recognise(conn, query, scope, sources), scope, sources)
            if listed or fetches:
                context["offer"] = {
                    "ready": llm_configured(settings),
                    "fetches": (to_fetch or IF_LISTED) if fetches else "",
                    "fields": {key: value for key, value in base.items() if value},
                    "models": ask_home.models(settings),
                    "minutes": ask_wait.minutes(ask_wait.typical(conn, fast=False)),
                    "nonce": secrets.token_hex(8),
                }
    return render_page(request, "search.html", context, status_code=status_code)


def _not_there(found: dict) -> bool:
    """一段写到它的都没有。"""
    return not found.get("results") and all(one["aside"] for one in found.get("passages", ()))


def _today(settings) -> date:
    return datetime.now(ZoneInfo(settings.display_timezone)).date()


def _just_now(when: asked_when.When, settings) -> bool:
    """问的是这一个来月里的哪几天。"""
    return when.until is not None and _today(settings) - when.until < timedelta(days=31)


# 按了先去取它的财报的那个按钮，写什么。
IF_LISTED = "是上市公司的话，让 AI 去读它的财报"


def _to_fetch(conn, sources, query) -> str:
    """要的是财报、库里又没有那一家的（uncollected），按钮上写什么；别的是空的。"""
    if query is None or not (name := uncollected(conn, query, report_ids(sources))):
        return ""
    listed = any(company["name_zh"] == name and company["ticker"] for company in query.companies)
    return f"让 AI 去读{name}的财报" if listed else IF_LISTED


def looks_for(query: str) -> str:
    """拿什么去找。框里写的正好是一句现成的问法（「讲懂开市客这门生意」），找它问的那件事，不找「讲懂」「这门」这些字。"""
    form = ask_forms.match(query)
    return ask_gather.search_text(form) if form and form["id"] in ask_forms.PAGE_FORMS else query


def frame(request: Request, conn, sources, params: dict, query: str) -> tuple[Scope, dict, dict]:
    """框、框下面两栏和「只在……里找」那一行。AI 挑好的那一页（ask_pages）也用。返回 (范围, 填的几栏, 页面要的)。"""
    settings = request.app.state.settings
    scope, info = resolve_scope(params, sources, empty_intersection=True)
    limited = {key: getattr(scope, key) for key in ("article_id", "tree_id", "company_id")}
    # 只在一篇、一个目录里找的，框下面不列作者和时间，原来选的由表单带着。
    one_article = bool(scope.article_id or scope.tree_id)
    carried = ("company", "article", "tree", *(("author", "source", "from", "to") if one_article else ()))
    if scope.company_id is not None and queries.get_company(conn, scope.company_id) is None:
        raise HTTPException(status_code=404)
    base = {
        "q": query, "author": info["author"], "source": info["source"], "company": info["company"] or "",
        "from": info["from"], "to": info["to"], "article": scope.article_id, "tree": scope.tree_id,
        "said": params.get("said") or "",
    }
    # 时间那一栏是从问题里读来的，换一句话问就跟着换；读者自己选的，换了问题还留着。
    read = base["said"] if base["said"] == _span(base["from"], base["to"]) else ""
    if read:
        carried = (*carried, "said")
    return scope, info, {
        "nav": "search",
        "title": f"搜索 {query[:60]}" if query else "搜索",
        "sources": sources,
        "sample_banner": queries.sample_state(conn, [source.id for source in sources]),
        "base": base,
        "query": query,
        "subject": ask_home.about(limited, ask_home.names(conn, sources, [limited], settings.display_timezone)),
        "whole_href": "/search?" + _query_string(**{**base, "article": "", "tree": "", "company": ""}),
        "one_article": one_article,
        "kept": {key: base[key] for key in carried if base[key]},
        "when": _periods(_today(settings), info, read),
        "dates": info,
        "passages": [],
        "results": [],
    }


def around(request: Request, conn, sources, params: dict, query: str, asked: datetime | None = None) -> dict:
    """AI 挑好的那一页上，框和框下面两栏。没有搜过，不写各有几篇。asked 是什么时候问的，「昨天」从那天算。"""
    settings = request.app.state.settings
    today = asked.astimezone(ZoneInfo(settings.display_timezone)).date() if asked else _today(settings)
    days = {**params, "from": "", "to": "", "said": ""}
    read, when = _those_days(days, query, sources, today)
    if _span(read["from"], read["to"]) == _span(params.get("from"), params.get("to")):
        params = {**params, "said": read["said"]}
    scope, info, context = frame(request, conn, sources, params, query)
    context.pop("base")
    looked = looks_for(query if when is None else when.rest)
    places = [] if context["one_article"] else _places(conn, sources, analyze(conn, looked, sources), looked, scope)
    return {**context, "who": _who(sources, {}, info), "places": places}


# —— 一条一段原文 ——


def _passages(conn, settings, sources, scope, base: dict, query: str, number: int, by_position: bool) -> dict | None:
    by_id = _source_map(sources)
    official = official_ids(sources)
    voices = speakers.Voices(conn, sources)
    begun: dict[tuple[int, int], readable.Shown] = {}

    def early(cut, question: str, fragments) -> None:
        """第一页一定下来，作者写的几段先交给小模型读，检索接着查剩下的，不用等它查完才开始。"""
        groups = cut.snippet_groups()
        read_as = _with_voices(voices, cut, fragments)
        for fragment in fragments:
            if fragment.source_id not in official and not fragment.asked:
                shown = excerpt(fragment, groups, asked=readable.asks(query, groups))
                begun[fragment.article_id, fragment.first] = shown
                rerank.begin(question, [read_as(fragment, shown.text)])

    found = search_fragments(
        conn, query, scope, sources, limit=PAGE_SIZE, offset=(number - 1) * PAGE_SIZE, by_position=by_position,
        told=True, early=early,
    )
    if not (found.query and found.query.terms):
        return None
    zone = settings.display_timezone
    fragments = found.fragments
    current, pages, _offset = page_window(found.total - found.told, number, PAGE_SIZE)
    inside = scope.article_id is not None
    groups, filed = found.query.snippet_groups(), found.query.snippet_groups(filing=True)
    # 问的是财报里的哪一块。
    part = next((one.groups for one in fragments if one.groups and one.source_id in official), ())

    def lay(fragment, told: str = "") -> readable.Shown:
        if not told and (shown := begun.get((fragment.article_id, fragment.first))):
            return shown
        filing = fragment.source_id in official
        within = written(filed, fragment.text) if filing else groups
        shown = excerpt(fragment, within, filing=filing, told=told, asked=readable.asks(query, within))
        return answered(shown, part, fragment.near) if filing and part else shown

    laid = [(fragment, lay(fragment)) for fragment in fragments]
    if not (inside and by_position):
        # 框里只写了公司名的，那几家的各种叫法。
        names = tuple(form.lower() for _weight, forms in groups for form in forms) if found.query.bare else ()
        read_as = _with_voices(voices, found.query, fragments)
        # 公司自己的文件多出来的（beyond）、没写到问的那样东西的（aside）各自排，一直在后面。
        laid = [
            one for kind in sorted({_kind(fragment) for fragment in fragments})
            for one in _best_first(
                [one for one in laid if _kind(one[0]) == kind], official, lay, groups, "" if inside else found.asked,
                names, found.query, number=found.query.number, him=names_him(found.query), read_as=read_as)
        ]
    if not inside and not filings_wanted(found.query, found.scope, official):
        if number == 1 and not _narrower(base):
            own = in_its_words(conn, found.query, found.scope, official)
            found, laid = _with_its_words(found, laid, own, official, plain.things(filed))
        laid = _apart(laid, official)
    heard = list(zip(
        laid,
        voices.of([(fragment.article_id, shown.pieces) for fragment, shown in laid]),
        quote_blocks.credits(conn, [(fragment.article_id, shown.lines) for fragment, shown in laid]), strict=True))
    if len(found.scope.source_ids) < len(scope.source_ids):
        # 点名问哪位作者怎么看的，采访里别人说的、整段引别人的，排在他自己说的后面。
        heard.sort(key=lambda one: (_kind(one[0][0]), one[1][1] or one[2].whole))
    titles = display_titles(
        conn,
        [{"id": f.article_id, "source_id": f.source_id, "title": f.title, "published_at": f.published_at}
         for f, _shown in laid],
        by_id, zone,
    )
    columns = bylines.names(conn, titles)
    asides = ""
    if inside:
        count = f"{found.total} 处"
        turned = {**base, "sort": "score" if by_position else ""}
        switch = {"text": "按相关度排" if by_position else "按原文顺序排", "href": "/search?" + _query_string(**turned)}
        if found.total < 2:
            switch = None
    else:
        others = sum(fragment.aside for fragment, _shown in laid)
        count, asides = _written(found, len(laid) - others, others)
        switch = {"text": "按文章看", "href": "/search?" + _query_string(**base, view="article")}
    return {
        "to_fetch": _to_fetch(conn, sources, found.query),
        "view": "passage",
        "passages": [
            said(fragment, shown, titles[fragment.article_id], by_id[fragment.source_id], zone, voice, credit,
                 column=columns.get(fragment.article_id, ""),
                 more="" if inside else "/search?" + _query_string(**{**base, "article": fragment.article_id}))
            for (fragment, shown), voice, credit in heard
        ],
        "count": count,
        "lacking": found.lacking,
        "asides": asides,
        "wider": _wider(found, base) if found.total == found.others else None,
        "switch": switch,
        "form_extra": {"sort": "score"} if inside and not by_position else {},
        "semantic_note": _by_words(conn, found),
        "places": _places(conn, sources, found.query, query, scope) if number == 1 and not inside else [],
        "titled": _titled(conn, settings, sources, found.query, scope, base["q"]) if number == 1 and not inside else [],
        "counts": _counts(conn, found, scope, sources),
        "page": current,
        "pages": pages,
        "page_href": "/search?" + _query_string(**base, sort="" if by_position else "score") + "&page=",
    }


def _kind(fragment) -> tuple[bool, bool]:
    """一页分三拨：写到问的那样东西的，公司自己的文件多出来的，没写到的。"""
    return fragment.aside, fragment.beyond


def _with_its_words(
    found, laid: list, own: Sequence | None, official: frozenset[str], things: Groups = (),
) -> tuple:
    """公司自己讲生意的那一两段（retrieval.in_its_words）放进第一页：（数字跟着改过的 found, 排好的）。

    读者来看的是作者怎么讲，公司怎么说自己当一处对照：固定在作者的三段后面，不和别的比分数；作者写到这家公司的不到三段，
    紧跟在它们后面，不混进「没写到它」的那一堆。有两段的，第二段隔开摆（_apart）。它们也算公司的文件，一页一共还是那么几段
    （OFFICIAL_ON_A_PAGE）。一页还是这么多段：同一份文件已经摆着的，换成这一段；没有的，满一页就去掉最后一段。

    投资者正好问的就是它的（answer），前四段里已经有这家公司的文件，就不动：「立讯精密 关税」头一段本来就是公司的回答，
    作者的头三段讲的都不是关税；「顺丰同城」本来就有半年报讲同城的那一段。

    own 是 None：通读过它的财报，问的这样没有一处像样的。它的文件里碰上几个词的那几段（问对手，摆的是「中央结算对手」、
    参股公司的表）都往后放。问的是一块业务（things）的数、公司没报的，写着这块业务别的数的那几段（_counts_it）还留着，在
    作者的三段后面：「李宁服装利润」没报，服装卖了多少、涨了多少，它报了。
    """
    if own == [] or own and own[0].answer and _has_a_say(laid, own[0], official):
        return found, laid
    own = own or []
    said = {fragment.article_id for fragment in own}
    others = [one for one in laid if one[0].article_id not in said]
    after_authors = 0 if own and own[0].leads else AFTER
    if own and (series(own[0].title) or ("", ""))[1] == UPDATE:
        # 问的那份公告本来就排得更靠前的，不往后挪：「雷军增持小米」作者没写，头一段就是它。
        before = itertools.takewhile(lambda one: one[0].article_id != own[0].article_id, laid)
        after_authors = min(after_authors, sum(one[0].source_id not in official for one in before))
    ahead = [one for one in others if not any(_kind(one[0])) and one[0].source_id not in official][:after_authors]
    room = OFFICIAL_ON_A_PAGE - len(own)
    after = []
    for fragment, shown in others:
        if any(fragment is one for one, _shown in ahead):
            continue
        if not any(_kind(fragment)) and fragment.source_id in official:
            stays = room > 0 and (bool(own) or _counts_it(fragment, shown, things))
            fragment, room = (fragment, room - 1) if stays else (replace(fragment, beyond=True), room)
        after.append((fragment, shown))
    after.sort(key=lambda one: _kind(one[0]))
    kept = [*ahead, *after][:PAGE_SIZE + found.told - len(own)]
    articles = {fragment.article_id for fragment, _shown in laid}
    left = {fragment.article_id for fragment, _shown in kept} | said
    found = replace(
        found, total=found.total + len(own) + len(kept) - len(laid),
        others=found.others + sum(one.aside for one, _shown in kept) - sum(one.aside for one, _shown in laid),
        articles=found.articles + len(left - articles) - len(articles - left))
    shown = [(fragment, excerpt(fragment, (), filing=True)) for fragment in own]
    return found, [*kept[:len(ahead)], *shown, *kept[len(ahead):]]


def _counts_it(fragment, shown: readable.Shown, things: Groups) -> bool:
    """先摆的几行里有一行写着问的那块业务，还写着数。"""
    names = written(things, fragment.text)
    return bool(names) and any(
        re.search(r"\d", line) and all(mentions(line.casefold(), forms) for _weight, forms in names)
        for line in shown.text.split("\n"))


def _has_a_say(laid: list, answer, official: frozenset[str]) -> bool:
    """前四段里已经有这家公司自己的文件了。"""
    def whose(filing) -> str:
        return (series(filing.title) or ("",))[0]

    return any(one.source_id in official and not any(_kind(one)) and whose(one) == whose(answer)
               for one, _shown in laid[:AFTER + 1])


def _apart(laid: list, official: frozenset[str]) -> list:
    """写到问的那样东西的那一拨里，公司自己的文件隔开摆：列的时候隔开过（retrieval.hold_back），照摆出来的几句重排以后又
    挨到一起了。"""
    items = {id(one[0]): one for one in laid}
    about = hold_back([fragment for fragment, _shown in laid if not any(_kind(fragment))], official, OFFICIAL_SHARE)
    return [items[id(fragment)] for fragment in about] + laid[len(about):]


# 问一个人自己的买卖，最前面几段说的是什么（retrieval._own_trades）；点了哪家公司的，没买、没卖的也在里面。
TRADED = {"buy": "买入、持有", "sell": "卖出", "hold": "持有、买入"}
WHETHER = {"buy": "买没买", "sell": "卖没卖", "hold": "有没有拿"}
FACTS_FIRST = {"price": "写着价的在前", "cost": "写着成本的在前", "date": "写着日子的在前"}


def _ahead(found, unit: str = "段") -> str:
    """问一个人自己的买卖，先摆的是哪几段：「，先列方伟买入、持有的 33 段，新的在前」。

    点了公司的，没买、没卖的也在里面：「，先列说到方伟买没买小米的 8 段，新的在前」。"""
    if not found.trades:
        return ""
    asked, terms = found.query.trades, found.query.terms
    who = next((term.text for term in terms if term.person), "、".join(found.query.authors))
    what = "、".join(term.text for term in terms if term.kind == "company")
    done = TRADED[asked.kind]
    if what:
        done = {"buy": "不买", "sell": "不卖"}[asked.kind] if asked.wants == "not" else WHETHER[asked.kind]
    return ask_forms.fill(
        "，先列" + ("说到" if what else "") + "{who}{done}{what}的{count}" + unit + "，" + FACTS_FIRST.get(
            asked.wants, "新的在前"),
        {"who": who, "done": done, "what": what, "count": str(found.trades)})


def _written(found, named: int, others: int) -> tuple[str, str]:
    """（列表上面那一行, 没写到它的那几段上面那一行）。一段都没写到的，第一行里直说。

    named、others 是页面上摆了几段写到的、几段没写到的：分成两堆的都在一页里，读者数得出来，收掉说同一件事的以后再数。
    """
    if not found.others:
        return f"{found.total} 段原文，出自 {found.articles} 篇{_ahead(found)}", ""
    values = {
        "who": "、".join(found.query.authors), "what": found.lacking,
        "named": str(named), "others": str(others),
        "parts": "或".join(f"「{word}」" for word in found.partly),
    }
    none = found.others == found.total
    rest = "是意思相近的" if none else "没写到{what}，只是意思相近"
    if found.partly:
        rest = "只写到{parts}" + ("" if found.by_words else "，或者只是意思相近")
    if none:
        return ask_forms.fill("{who}没有一段写到{what}，下面{others}段" + rest, values), ""
    return ask_forms.fill("{named}段原文写到{what}", values) + _ahead(found), ask_forms.fill(
        "下面{others}段" + rest, values)


def _narrower(base: dict) -> bool:
    """只在全库的一部分里找：选了作者、时间，或者在一家公司、一篇文章里。"""
    return any(value for key, value in base.items() if key not in ("q", "said"))


def _by_words(conn, found) -> str:
    """这一页为什么只是按字面找的，一句话；照常按意思找了的是空的。只搜公司名的，配好了却没用上才说。"""
    if found.query.content_terms or found.by_words and embeddings.enabled():
        return embeddings.status_note(conn, missed=found.by_words)
    return ""


def _wider(found, base: dict) -> dict | None:
    """这个范围里没有写到它的，换到全库再找。问题里点了作者的，拿掉他的名字和「怎么看」。"""
    query = found.query
    if query and query.authors:
        words = " ".join(without_authors(query.raw, query.authors).split())
        return {"text": "看别人怎么说", "href": "/search?" + _query_string(q=words)} if words else None
    if _narrower(base):
        return {"text": "换成全库再找", "href": "/search?" + _query_string(q=base["q"])}
    return None


def excerpt(fragment, groups, *, filing: bool = False, told: str = "", asked=()) -> readable.Shown:
    """一段原文先摆哪几句、哪半句画线。公司财报的表格连表名一起摆，至少摆几行，单看一行数不知道在比什么。

    点名要的那份财报（「腾讯 财报」）正文里没有这几个字，先摆它报收入和利润的那几行（fragment.quotes）；问的是里面
    哪一块的，从公司讲它的那一句摆起（fragment.near）。
    """
    lines = readable.tidy(fragment.text)
    if fragment.quotes is not None:
        shown = readable.quoted(lines, fragment.quotes)
    elif fragment.near:
        # 「Footwear：$6,951」里没有读者打的「鞋」：照词去找会找到别的行，不给词，就从它摆起。
        said = fragment.near.casefold()
        words = any(form.casefold() in said for _weight, forms in fragment.groups for form in forms if form)
        shown = readable.excerpt(lines, fragment.groups if words else (), near=fragment.near, skip=footnote)
    elif fragment.said:
        # 靠短句找来的，从原文讲那件事的地方摆起。它是换了一种说法写的，问的词写没写全不算。
        shown = replace(
            readable.excerpt(lines, readable.told_in(lines, fragment.said, groups), told=told), answers=0.0)
    else:
        shown = readable.excerpt(
            lines, groups, near=fragment.peak.body or "", told=told, asked=asked, skip=footnote if filing else None)
    if not filing:
        return readable.gridded(shown)
    return readable.filed(
        shown, rows=0 if fragment.table else TABLE_ROWS, under=fragment.under, found=fragment.near.rstrip("；"))


def _best_first(
    laid: list, official: set[str], lay, groups=(), question: str = "", names=(), query=None, **asked,
) -> list:
    """这一页里，摆出来的那几句把问的词写全、又讲了道理的往前排；给了问题的，小模型再读一遍（_read_again，asked 给它）。

    检索按整块打分：一块里提了一次开市客、后面大半在说保时捷的，也能排第一。只在这一页里挪，不动别的页。
    按意思找来的（一个词都没写到）没法这样比，取中间；公司财报的表格满是「利润」「成本」，也取中间。
    点名要的那份财报（「腾讯 财报」）不参加，一直在最前面。
    """
    def rank(item) -> float:
        fragment, shown = item
        if fragment.asked:
            return -math.inf
        known = shown.answers and fragment.source_id not in official
        return -fragment.score * (0.5 + 0.5 * shown.answers if known else 0.75)

    out = sorted(_told_once(sorted(laid, key=rank), lay, groups), key=rank)
    if question and out:
        out = _read_again(out, official, question, names, groups, query, **asked)
    # 「这篇还有几处」跟在这篇的最后一条后面。
    more: dict[int, int] = {}
    for fragment, _shown in laid:
        more[fragment.article_id] = max(more.get(fragment.article_id, 0), fragment.more)
    for index in range(len(out) - 1, -1, -1):
        fragment, shown = out[index]
        out[index] = (replace(fragment, more=more.pop(fragment.article_id, 0)), shown)
    return out


def _read_again(
    laid: list, official: set[str], question: str, names=(), groups=(), query=None, *,
    number: bool = False, him: Callable | None = None, read_as: Callable | None = None,
) -> list:
    """小模型（rerank.py）把问题和摆出来的这几句放在一起读，答得上、讲出为什么的往前排。没装的先后不变。

    读的就是读者先看到的这几句，后面收着的不算。一段值多少：它的分，加这段讲没讲生意的分（TELLS），减原来名次的对数，
    排得越靠后，要好出越多才换得到前面。拿没教过它的 44 个问题比过，见 docs/retrieval.md「小模型再读一遍」。
    排在最前的几条，同一段里有更答得上的几句就换成那几句（_better_told），换完再排一次。
    摆出来只有一个名字的，字字都对得上，它给的分反而高：一句话都没说，排最后。只搜公司名的（names），标题和摆出来的
    几句都没写着它的也排最后：名字在群友说的那句里，网页不摆，读者看到的是方伟在说京东。问一个人怎么看的，没写到他的
    （him，names_him）也一样：「董明珠怎么看小米」，别人说小米的几段答不了。
    财报留在原来的位置，它们谁在前看报告期和表格，文章的先后也不因为它们变。
    """
    read_as = read_as or _beside_title
    places = [place for place, (fragment, _shown) in enumerate(laid)
              if fragment.source_id not in official and not fragment.asked]
    read = rerank.begin(question, [read_as(laid[place][0], laid[place][1].text) for place in places])()
    if read is None:
        return laid
    # 机器忙、到时候没读完的几段留在原来的位置，读完的几段在它们中间排。
    turn = {place: number for number, place in enumerate(places)}
    laid, marks = list(laid), {place: mark for place, mark in zip(places, read, strict=True) if mark is not None}
    places = list(marks)

    def says_nothing(place: int) -> bool:
        fragment, shown = laid[place]
        seen = f"{fragment.title}\n{fragment.heading or ''}\n{shown.text}".lower()
        unnamed = bool(names) and not any(name in seen for name in names)
        return shown.bare or unnamed or him is not None and not him(fragment)

    def better_first() -> list[int]:
        tells = NUMBER_TELLS if number else 1.0
        worth = {
            place: _worth(marks[place], turn[place], laid[place][0].peak, query)
            + tells * TELLS.get(laid[place][0].peak.mechanism, 0.0) for place in places
        }
        return sorted(places, key=lambda one: (says_nothing(one), -worth[one], one))

    # 只搜公司名的，没有要答的事；没写到问的那样东西的，摆在最下面。
    look = [] if names else [place for place in better_first()[:LOOK] if not laid[place][0].aside]
    for place, (shown, mark) in _better_told(laid, marks, look, question, groups, read_as).items():
        laid[place] = laid[place][0], shown
        marks[place] += (mark - marks[place]) * COUNTED  # 几处里挑出来的最高分，有一半是碰巧
    out = list(laid)
    for place, better in zip(places, better_first(), strict=True):
        out[place] = laid[better]
    return out


def _worth(mark: float, turn: int, passage, query) -> float:
    """一段值多少：小模型给的分，减原来名次的对数；问的是某个时候的事，别的时候写的再减。"""
    return mark - math.log(1 + turn) - (_out_of_date(passage, query) if query else 0.0)


def _out_of_date(passage, query) -> float:
    """问眼下的事时，登了一年以上的扣多少分：一年一年往上加，到顶为止。问公司哪一期的数的（Query.that_time），不是写那一期的
    先扣 OTHER_TIME，再看隔了几年：「微软上一季云增长多少」，去年这时候写的还能比一比，2016 年写的说的是另一门生意。"""
    if then := query.that_time:
        return 0.0 if then.covers(passage.published_at, passage.body or "") else min(
            OTHER_TIME + then.years_off(passage.published_at) * A_YEAR, FARTHEST)
    years = (datetime.now(UTC) - passage.published_at).days / 365 if query.today and passage.published_at else 0.0
    return min(max(0.0, years - 1) * A_YEAR, OLDEST)


def _beside_title(fragment, text: str) -> str:
    """小模型读到的一段：标题、小标题，和摆出来的几句。"""
    under = fragment.heading if fragment.heading and fragment.heading != fragment.title else ""
    return f"《{fragment.title}》{under}\n{text}"


def _with_voices(voices: speakers.Voices, cut, passages: Sequence) -> Callable:
    """问到了人的，小模型读之前在采访里的几句前面写上是谁说的；没问到人的就是 _beside_title。

    采访的译文里只标着「SA：」，接着往下答的几段连这个也没有：「OpenAI 的 CEO 怎么看广告」，他本人答的「但愿不会如此」
    小模型认不出是他说的，排在别人猜他怎么想的后面。
    """
    if not any(term.person for term in cut.terms):
        return _beside_title
    voices.load(passage.article_id for passage in passages)

    def read_as(passage, text: str) -> str:
        (who, _alone), = voices.of([(passage.article_id, (text,))])
        return _beside_title(passage, f"{who}：{text}" if who and who not in text else text)

    return read_as


def _better_told(
    laid: list, marks: dict[int, float], look: Sequence[int], question: str, groups, read_as: Callable,
) -> dict:
    """排在最前的几条（look），同一段里有没有别的几句更答得上：第几条 → (换成哪几句, 小模型给它的分)。

    先摆哪几句是按写到的词挑的，答案常在同一段的别处：问「抖音为什么要自己做外卖」，摆的是先从哪几样吃的做起，隔两段才说
    「想让用户做什么都打开它」。几条里一共一百多处，全读一遍要一两秒，只读最像答上了的 READS 处（readable.Places），
    摆着的分低的先读。高出 BETTER 才换：差得少的，换了有好有坏。别的条说过的不换。机器忙、读不完的不换，页面不等它。
    """
    until = time.monotonic() + SPARE_S
    choices = {
        place: readable.Places(
            readable.tidy(laid[place][0].text), groups, question=question, asked=readable.asks(question, groups))
        for place in look if marks[place] < ENOUGH and laid[place][1].hidden
    }
    hopes = sorted((
        (likely - marks[place] / 2 - LATER * (turn >= FIRST), place, at)
        for turn, place in enumerate(look) if place in choices
        for likely, at in choices[place].hopes(laid[place][1].text, READS)
    ), reverse=True)[:READS]
    # 一处一处地交给它，最像的先读：到时候没读完的那几处不算，读完的照样算。
    reading = [
        (place, at, rerank.begin(
            question, [read_as(laid[place][0], choices[place].texts[at])], until - time.monotonic()))
        for _hope, place, at in hopes
    ]
    told: dict[int, list[tuple[float, tuple[int, int]]]] = {}
    for place, at, read in reading:
        for mark in read() or ():
            told.setdefault(place, []).append((mark, at))
    out: dict[int, tuple[readable.Shown, float]] = {}
    for place in (one for one in look if one in told):
        others = [out[other][0] if other in out else laid[other][1] for other in range(len(laid)) if other != place]
        for mark, at in sorted(told[place], reverse=True):
            if mark < marks[place] + BETTER:
                break
            shown = readable.gridded(choices[place].shown(at))
            if not any(_said_before(shown, other, groups) for other in others):
                out[place] = shown, mark
                break
    return out


def _said_before(shown: readable.Shown, other: readable.Shown, groups) -> bool:
    """这几句，前面摆的那几句里已经说过了。"""
    return (
        len(shown.text) < 1.3 * len(other.text) and readable.alike(shown.text, other.text)
        or readable.retold(shown.text, other.text)
        or readable.repeats(shown.key, other.text, groups)
    )


def _told_once(laid: list, lay, groups=()) -> list:
    """前面一条说过的话不再摆一遍：换成这一段里别的几句（lay），换出来没答上问的，这条不列。

    几种算说过：先摆的几句整个是同一段话；六成以上前面一条说过，又没写着新的数；画线的那半句，前面一条里已经说了。
    Stratechery 常引自己写过的，几篇各译了一遍，检索按字面比（_EvidenceCopies）认不出来；引完接着往下说的几句，才是
    这一篇要讲的。后面那条整段一样、又多说了不少的照列，点名要的财报每一份都列。
    """
    kept: list = []

    def told(shown) -> str:
        return next((other.text for _fragment, other in kept if _said_before(shown, other, groups)), "")

    for fragment, shown in laid:
        before: list[str] = []
        underlined = bool(shown.key)
        # 换出来的一句也可能是更前面哪条说过的，再换；换两次还是，就没有别的了。
        while not fragment.asked and len(before) < 3 and (said_before := told(shown)):
            before.append(said_before)
            shown = lay(fragment, "\n".join(before))
        if before and (shown.answers < ANSWERS_LEAST or underlined and not shown.key or told(shown)):
            continue
        kept.append((fragment, shown))
    return kept


def said(
    fragment, shown: readable.Shown, title: str, source, zone: str, voice: tuple[str, bool] = ("", False),
    credit: quote_blocks.Credit = quote_blocks.OWN, *, column: str = "", more: str = "",
) -> dict:
    """一段原文排成页面上的样子。voice 是采访里谁说的（speakers.told_by），credit 是哪几行是引来的（quote_blocks），
    column 是另成一栏的那一栏的名字（bylines）。"""
    stored, filing = fragment.published_at, source.kind in OFFICIAL_KINDS
    return {
        "url": fragment.url,
        "author": source.author,
        "column": column,
        "guest": voice[0],
        "alone": voice[1],
        "date": format_date(stored, zone) if stored else "",
        "iso": day_key(stored, zone) if stored else "",
        "title": title,
        "heading": heading(fragment.heading, title, filing=filing),
        "filing": filing,
        "quoted": credit.label,
        "words": words(shown, credit),
        "zh": fragment.zh,
        "hidden": shown.hidden,
        "aside": fragment.aside,
        "more": fragment.more if more else 0,
        "more_href": more,
    }


# —— 一篇一张卡片 ——


def _articles(
    conn, settings, sources, scope, base: dict, query: str, number: int, *, everything: bool = False,
) -> dict:
    """everything：没有要找的词，这个范围里的都列，新的在前。"""
    by_id = _source_map(sources)
    zone = settings.display_timezone
    official = official_ids(sources)
    voices = speakers.Voices(conn, sources)

    def early(cut, question: str, hits) -> None:
        """这一页定下来，小模型先读起来，不用等各来源的篇数数完。"""
        for text in _cards_read(hits, official, cut, query, voices).values():
            rerank.begin(question, [text])

    found = search_articles(
        conn, query, scope, sources, limit=PAGE_SIZE, offset=(number - 1) * PAGE_SIZE, everything=everything,
        early=early)
    terms = found.terms
    # 摘录窗口放在问的词最集中、最少见的地方（公司名比「商业」重），不停在第一处碰到常见词的地方。
    groups = found.query.snippet_groups() if found.query else None
    hits = _better_cards(found, official, query, voices)
    # 检索结果不带正文，星球标题是正文开头截下的半句（没有省略号）时认不出来。先按卡片、文章页那一套
    # 把标题补成整句，再标出命中的词。
    titles = display_titles(
        conn,
        [{"id": hit.article_id, "source_id": hit.source_id, "title": hit.title, "published_at": hit.published_at}
         for hit in hits],
        by_id, zone,
    )
    results = []
    shown: set[tuple] = set()
    for hit in hits:
        filed = found.query.snippet_groups(filing=True) if found.query and hit.source_id in official else None
        snippets, best = _card_snippets(hit, query, terms, groups, shown, filed)
        results.append(_card(
            {"id": hit.article_id, "title": titles[hit.article_id], "published_at": hit.published_at},
            by_id[hit.source_id],
            settings,
            title=highlight_title(titles[hit.article_id], query, terms=terms),
            extra={
                "snippets": snippets,
                "heading": best.heading if best else "",
                "chunk": best.ord if best else None,
                "anchor": best.anchor if best else "",
                "partial": not hit.full,
                "semantic": hit.semantic or bool(best and best.semantic_hit),
            },
        ))
    results = _decorate(conn, results)
    asked = bool(found.query and found.query.terms)
    current, pages, _offset = page_window(found.available, number, PAGE_SIZE)
    # 检索按相关度先取 2000 个段落再排，常见词全部命中的文章比这多，翻页翻不到的要说出来。
    listed = found.available - found.partial - found.semantic
    count = f"{found.total} 篇写全了" if asked else f"{found.total} 篇"
    if listed < found.total:
        count += f"，能翻到前 {listed} 篇，其余的加作者或时间再搜"
    if found.semantic:
        count += f"，{found.semantic} 篇意思相近"
    if found.partial:
        count += f"，{found.partial} 篇只写到一部分"
    count += _ahead(found, "篇")
    return {
        "to_fetch": _to_fetch(conn, sources, found.query),
        "view": "article",
        "results": results,
        "first_partial": next((index for index, item in enumerate(results) if item.get("partial")), None),
        "count": count,
        "wider": _wider(found, base) if not found.available else None,
        "switch": {"text": "按段落看", "href": "/search?" + _query_string(**base)} if asked else None,
        "form_extra": {"view": "article"} if asked else {},
        "semantic_note": _by_words(conn, found) if asked else "",
        "places": [
            *_that_day(scope, base, found.query if everything else None, sources),
            *_places(conn, sources, found.query, query, scope),
        ] if number == 1 else [],
        "titled": _titled(conn, settings, sources, found.query, scope, base["q"]) if number == 1 else [],
        "counts": _counts(conn, found, scope, sources),
        "page": current,
        "pages": pages,
        "page_href": "/search?" + _query_string(**base, view="article") + "&page=",
    }


def _cards_read(hits, official: set[str], cut, query: str, voices: speakers.Voices) -> dict[int, str]:
    """小模型读每篇的哪几句：标题，和最像的那一段里按段落看时先摆的那几句。公司财报不读。"""
    groups = cut.snippet_groups()
    asked = readable.asks(query, groups)
    read_as = _with_voices(voices, cut, hits)
    return {
        place: read_as(
            hit.passages[0], readable.excerpt(readable.tidy(hit.passages[0].body), groups, asked=asked).text)
        for place, hit in enumerate(hits) if hit.passages and hit.source_id not in official and not hit.asked
    }


def _better_cards(found, official: set[str], query: str, voices: speakers.Voices) -> list:
    """这一页的卡片，最像的那一段答得上的往前排，算法照按段落看的（_read_again），少加一样讲没讲生意的分：

    每篇拿哪一段，挑的时候已经算过一遍，再加反而差，见 docs/retrieval.md「小模型再读一遍」。
    写全了的还在只写到一部分的前面，公司财报留在原来的位置。
    """
    hits = list(found.hits)
    texts = _cards_read(hits, official, found.query, query, voices) if found.asked else {}
    read = rerank.begin(found.asked, list(texts.values()))()
    if read is None:
        return hits
    marks = {place: mark for place, mark in zip(texts, read, strict=True) if mark is not None}
    out = list(hits)
    for full in (True, False):
        places = [place for place in marks if hits[place].full is full]
        worth = {place: _worth(marks[place], place, hits[place].passages[0], found.query) for place in places}
        for place, better in zip(places, sorted(places, key=lambda one: (-worth[one], one)), strict=True):
            out[place] = hits[better]
    return out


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


def _card_snippets(hit, query: str, terms, groups, shown: set[tuple], filed=None):
    """一张卡片上的摘录（最多两段）和卡片链接指向的那一段。filed：这一篇是公司财报时，在里面找的词。

    摘录是命中最集中处前后的一小段。相邻两块有几句重叠，命中常落在重叠处，同一篇的两段摘录就一字不差；
    几篇文章里同一段话前后多了几个字，整块认不出重复，截出来的摘录却一样。按显示出来的字比：
    这一页已经显示过的换这篇下一段备选（hit.spare），都显示过就照旧摘第一段。shown 记着这一页显示过的摘录。
    """
    def lay(passage):
        within = written(filed, passage.body) if filed else groups
        return highlight_snippet(polish_display_text(passage.body), query, terms=terms, groups=within)

    picked = []
    for passage in [*hit.passages, *hit.spare]:
        snippet = lay(passage)
        key = _snippet_key(snippet)
        if key and key in shown:
            continue
        picked.append((passage, snippet))
        if key:
            shown.add(key)
        if len(picked) >= 2:
            break
    if not picked and hit.passages:
        picked = [(hit.passages[0], lay(hit.passages[0]))]
    return [snippet for _, snippet in picked], (picked[0][0] if picked else None)


# —— 框下面那一行 ——


def _counts(conn, found, scope, sources) -> dict[str, int | None]:
    """各来源有几篇写到。不受选了谁影响，不然选了一位作者，别的作者都显示 0 篇。

    full 是词写全的篇数（文章级全文索引数的），listed 是列表里真列出来的篇数，取两边大的。整句话问的，常常没有
    一篇把词写全，列表里却按意思找到几十篇：只看 full 会写着 0 篇，也点不到任何一位作者。
    选了一位以后只在这位里找，别人列得出几篇不知道：这位列出来的比全库词写全的加起来还多时，别人只写名字（None）。
    """
    if not (found.query and found.query.terms):
        return dict(found.counts)
    everyone = replace(scope, source_ids=[source.id for source in sources])
    if found.scope == everyone:
        full = dict(found.counts)
    else:
        full = full_match_counts(conn, found.query, everyone)
        # 选中的几个用检索时补过的（列表里排到、文章级索引数不到的也算），和总数一致。
        for source_id, number in found.counts.items():
            full[source_id] = max(full.get(source_id, 0), number)
    chosen = set(scope.source_ids) if len(scope.source_ids) < len(sources) else set()
    return _per_source([source.id for source in sources], full, found.listed, chosen)


def _per_source(ids: list[str], full: dict, listed: dict, chosen: set[str]) -> dict[str, int | None]:
    own = sum(listed.get(source_id, 0) for source_id in chosen)
    names_only = own > sum(full.get(source_id, 0) for source_id in chosen) and own > sum(full.values())
    return {
        source_id: None if names_only and source_id not in chosen
        else max(full.get(source_id, 0), listed.get(source_id, 0))
        for source_id in ids
    }


def _who(sources, counts: dict[str, int | None], info: dict) -> dict:
    """「谁写的」那一栏。一位作者有几个来源的（方伟的公众号和星球），也能只选一个。搜过以后写上各有几篇，没有的不列。"""
    current = f"source:{info['source']}" if info["source"] else f"author:{info['author']}" if info["author"] else ""
    order, grouped = _author_groups(sources)

    def option(value: str, label: str, ids: list[str]) -> dict | None:
        numbers = [counts.get(source_id) for source_id in ids] if counts else []
        total = None if None in numbers or not numbers else sum(numbers)
        if total == 0 and value != current:
            return None
        return {"value": value, "label": label if total is None else f"{label}（{total} 篇）", "on": value == current}

    options, groups = [], []
    for author in order:
        own = grouped[author]
        single = option(f"author:{author}", author, [source.id for source in own])
        # 链接里选的是某一个来源，而这位作者只有这一个来源：就是选了这位作者。
        if single and len(own) == 1 and info["source"] == own[0].id:
            single["on"] = True
        if single:
            options.append(single)
        if len(own) > 1:
            split = [option(f"source:{source.id}", source.name, [source.id]) for source in own]
            if any(split):
                groups.append({"label": f"只看{author}的", "options": [item for item in split if item]})
    return {"options": options, "groups": groups}


def _periods(today: date, info: dict, read: str = "") -> list[dict]:
    """「哪段时间」那一栏：几个常用的、逐年的，加上自己选的那一段。read 是从问题里读来的，单列一项，不打开日期框。"""
    options = [
        ("", "不限时间"),
        *([(read, ask_home.span(info["from"], info["to"]))] if read else ()),
        (f"{today - timedelta(days=article_ask.RECENT_DAYS)}..", "最近三个月"),
        (f"{today - timedelta(days=365)}..", "最近一年"),
        *((f"{year}-01-01..{year}-12-31", f"{year} 年") for year in range(today.year, today.year - YEARS, -1)),
        (f"..{today.year - YEARS}-12-31", f"{today.year - YEARS} 年以前"),
    ]
    current = _span(info["from"], info["to"])
    picked = current not in {value for value, _label in options}
    options.append(("pick", ask_home.span(info["from"], info["to"]) if picked else "自己选日期"))
    return [
        {"value": value, "label": label, "on": value == ("pick" if picked else current)} for value, label in options
    ]


def _that_day(scope, base: dict, query, sources) -> list[dict]:
    """只问某一天的，连到按天看的那一页。query 是 None：不是只问哪天的。"""
    if query is None or scope.date_from is None or scope.date_from != scope.date_to:
        return []
    author = base["author"] or (query.authors[0] if len(query.authors) == 1 else "")
    listed = {source.author for source in sources if source.timeline}
    if author and author not in listed:
        return []
    kept = _query_string(author=author, source=base["source"], company=base["company"])
    return [{"text": f"{scope.date_from.month} 月 {scope.date_from.day} 日那一页",
             "href": f"/days/{scope.date_from}" + (f"?{kept}" if kept else "")}]


def _places(conn, sources, query, text: str, scope) -> list[dict]:
    """框下面右边的去处：问到的公司有公司页，搜的正好是作者名，有作者页。"""
    firms = query.companies if query and query.companies else queries.matching_companies(conn, text)
    order, _grouped = _author_groups(sources)
    authors = [name for name in order if name == text or (len(text) >= 2 and text in name)]
    places = [
        *({"text": f"{item['name_zh']}公司页", "href": f"/companies/{item['id']}"} for item in firms),
        *({"text": f"{name}的文章", "href": f"/authors/{quote(name)}"} for name in authors),
    ]
    return [] if scope.company_id is not None else places[:2]


def _titled(conn, settings, sources, query, scope, typed: str) -> list[dict]:
    """照着标题来找的，是哪一篇（by_title）。typed 是读者打的原样。"""
    by_id = _source_map(sources)
    found = by_title.find(conn, query, typed, scope, sources) if query else []
    columns = bylines.names(conn, [row["id"] for row in found])
    return [
        {
            "title": row["title"],
            "href": f"/articles/{row['id']}",
            "author": columns.get(row["id"]) or by_id[row["source_id"]].author,
            "date": format_date(row["published_at"], settings.display_timezone),
        }
        for row in found
    ]
