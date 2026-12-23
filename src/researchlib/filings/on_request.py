"""问库问到一家库里没有财报的上市公司：现去官方网站取它最近的年报和季报，转好入库，再接着找原文、写回答。

Zhilin 12-23：「如果有需要 就下载对应公司的财报一起分析 作为信息源之一 但不作为单独信息流展示 单也可以查找」。

1. 问的是哪几家：公司表认得的直接用；认不得的（「蜜雪冰城」「P&G」）请模型说出名字和代码，再和官方名录对（directory）。
2. 取最近一份全年的，再加比它新的最近一份。两份同时下、同时转，十几秒到四十秒。更早的不急，当晚 22:10 的任务补齐。
   在美国上市的外国公司（瑞幸、唯品会）没有季报，最近一季的业绩夹在别的 6-K 里，打开看了才知道是哪一份（_release）。
3. 公司表里没有的添一行，记着到哪里查（listing），以后每天和别的公司一起查新财报。库里早就写到它的文章也补挂上，这一次就
   能按公司找。这样添的公司（asked_at）不抽判断、不进公司列表：前一样花模型钱，后一样改页面，扩公司表另外定。

最多等 WAIT_S 秒。到点没取完的接着在后台取完入库，这一次先用手边的写。哪一步不成都照常往下写，原因记进 stats.filings；
没取到的 AGAIN_S 秒里再问到不重试。
"""

from __future__ import annotations

import logging
import re
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from functools import partial

from psycopg.types.json import Jsonb

from researchlib.filings import convert, directory
from researchlib.filings.crawl import DownloadError, fetch_one, http_get
from researchlib.filings.directory import Listed
from researchlib.filings.library import Converted, save
from researchlib.filings.notices import (
    HONG_KONG,
    RELEASE,
    YEAR,
    Company,
    Get,
    ListingError,
    Notice,
    list_notices,
    load_companies,
    load_since,
    nominal,
    release_candidates,
    release_pattern,
)
from researchlib.llm import LLMError, LLMUnavailable, chat, first_json_object
from researchlib.mentions import (
    CompanyMatcher,
    alias_key,
    iter_alias_specs,
    load_company_rows,
    mark_current,
    mentions_stale,
    rebuild_articles,
)
from researchlib.sources import OFFICIAL_KINDS

logger = logging.getLogger("researchlib.filings")

WAIT_S = 90.0
# 没取到的，这么久以内再问到不重试，读者用不着每次白等一遍。重启就忘。
AGAIN_S = 3600.0
# 一个问题最多替它取几家。
COMPANIES = 2
# 外国公司的业绩新闻稿，最多打开几份 6-K 找。
RELEASES = 4
SITES = {"hk": "港交所", "cn": "巨潮资讯网", "us": "美国证监会"}
# 下不来时不多等：读者正等着。
TIMEOUT_S = 25

PROMPT = """读者向一个投资资料库提了一个问题。找出问题里点了名、要看它的生意或者财务的公司，最多 3 家。

- 只认问题里写着的：全称、简称、外号、英文名、股票代码都算。没写出名字的不要补，行业、产品、指数、人名不算。
- 顺口提到、拿来打比方的不算。

每家写这几样：
- written：问题里的写法，一字不差。
- name：中文里最常用的名字。
- english：公司的英文全名。
- brand：英文文章里通常怎么叫它，例如 P&G。
- market：在哪里上市，只写「A股」「港股」「美股」「别处」「没上市」里的一个。几处都上市的，有 A 股写 A股，没有 A 股、
  有港股写港股。在美国场外交易的（瑞幸）也写美股。
- code：在那个市场的股票代码，记不准就空着。
- ordinary：written、name、brand 里平时也当普通词用的，例如「机器人」「太平洋」「Target」。没有就是空的。

只输出一个 JSON 对象，例如：
{"companies": [{"written": "蜜雪冰城", "name": "蜜雪冰城", "english": "MIXUE Group", "brand": "Mixue",
"market": "港股", "code": "02097", "ordinary": []}]}
一家也没有就输出 {"companies": []}。"""

# 这几种问法读公司的财报。看法怎么变、几位作者在争什么、哪天讲了什么，问的都是作者。
_FORMS = frozenset({"explain", "compare", "free", "critique"})
_MARKETS = {"A股": "cn", "港股": "hk", "美股": "us"}
_TABLE_MARKETS = {"cn": "A", "hk": "HK", "us": "US"}
_CJK = re.compile(r"[一-鿿]")


@dataclass(frozen=True)
class Asked:
    """问题里点名的一家。row 是公司表里的那一行；表里没有的是 None，名字和代码是模型说的，还没和名录对过。"""

    name: str
    row: dict | None = None
    written: str = ""
    english: str = ""
    brand: str = ""
    market: str = ""
    code: str = ""
    ordinary: tuple[str, ...] = ()


# —— 问的是哪几家 ——


def parse(text: str, question: str) -> list[Asked]:
    """模型说的几家。问题里没有这个写法的、没在三个市场上市的不要。"""
    try:
        data = first_json_object(text)
    except ValueError:
        return []
    items = data.get("companies") if isinstance(data, dict) else None
    found = []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        said = {key: str(item.get(key) or "").strip()[:80] for key in ("written", "name", "english", "brand", "code")}
        market = _MARKETS.get(str(item.get("market") or "").replace(" ", ""))
        if market is None or not said["written"] or said["written"].casefold() not in question.casefold():
            continue
        ordinary = item.get("ordinary") if isinstance(item.get("ordinary"), list) else []
        found.append(Asked(said["name"] or said["written"], None, said["written"], said["english"], said["brand"],
                           market, said["code"], tuple(str(word).strip() for word in ordinary)))
    return found


def _whole(matcher: CompanyMatcher, name: str) -> int | None:
    """整个名字就是公司表里的某一家才算。「京东物流」里有「京东」，是另一家。"""
    name = name.strip()
    for start, end, company_id in matcher.spans(name):
        if start == 0 and not name[end:].strip(" 公司集团"):
            return company_id
    return None


def _source(scope, sources):
    """公司财报那个来源。读者限定了作者、日期、目录或者一篇文章的是 None：最近的财报不在那个范围里，取来也用不上。"""
    if scope.article_id or scope.tree_id or scope.date_from or scope.date_to:
        return None
    return next((one for one in sources if one.kind in OFFICIAL_KINDS and one.id in scope.source_ids), None)


def _asks_authors(query) -> bool:
    """问的是作者怎么看、哪位作者讲过什么、最近在聊什么：找原文时财报本来就不要（retrieval._views_only）。"""
    return bool(query.author_intent or query.authors or query.overview)


def worth_trying(conn, form: dict, scope, sources) -> bool:
    """库里一段原文都没有的问题，要不要照样交给 AI：问的可能是一家没收录的上市公司，取来财报就有得读。不调模型。"""
    from researchlib import ask_gather
    from researchlib.retrieval import analyze

    if form["id"] not in _FORMS or _source(scope, sources) is None:
        return False
    return form["id"] in {"explain", "compare"} or not _asks_authors(
        analyze(conn, ask_gather.search_text(form), sources))


def named(conn, settings, form: dict, scope, sources, *, ask=chat) -> list[Asked]:
    """这个问题点了哪几家公司。公司表里认得全的不调模型。"""
    from researchlib import ask_forms, ask_gather
    from researchlib.retrieval import analyze

    if form["id"] not in _FORMS:
        return []
    rows = load_company_rows(conn)
    matcher, by_id = CompanyMatcher(rows), {int(row["id"]): row for row in rows}
    slots = form["slots"]
    names = {"explain": ("company",), "compare": ("a", "b")}.get(form["id"])
    if names:
        known = [_whole(matcher, slots[name]) for name in names]
        found = [Asked(by_id[one]["name_zh"], by_id[one]) for one in known if one is not None]
        if None not in known:
            return found
    else:
        query = analyze(conn, ask_gather.search_text(form), sources, company_rows=rows)
        if _asks_authors(query):
            return []
        if scope.company_id is not None:
            row = by_id.get(int(scope.company_id))
            return [Asked(row["name_zh"], row)] if row else []
        found = [Asked(row["name_zh"], row) for row in query.companies]
    question = ask_forms.title(form)
    conn.commit()
    text, _model = ask(
        settings, [{"role": "system", "content": PROMPT}, {"role": "user", "content": f"问题：{question}"}],
        temperature=0.0, json_object=True,
    )
    rest = question
    for one in parse(text, question):
        rest = rest.replace(one.written, " ")
        known = _whole(matcher, one.written) or _whole(matcher, one.name)
        found.append(Asked(by_id[known]["name_zh"], by_id[known]) if known is not None else one)
    if form["id"] == "free" and rest != question and re.search(r"\w", rest) and _asks_authors(
            analyze(conn, rest, sources, company_rows=rows)):
        return []  # 「大家对它的看法」：去掉公司名就没有要找的东西了
    return list({(one.row["id"] if one.row else one.name): one for one in found}.values())


def has_filings(conn, source_id: str, company_id: int) -> bool:
    """库里有没有它的财报。财报只挂在发它的那一家下面。"""
    return conn.execute(
        "SELECT EXISTS (SELECT 1 FROM article_mentions m JOIN articles a ON a.id = m.article_id"
        " WHERE m.company_id = %s AND a.source_id = %s) AS e", (company_id, source_id),
    ).fetchone()["e"]


# —— 去取 ——


def newest(notices: list[Notice]) -> list[Notice]:
    """最近一份全年的，再加比它新的最近一份。"""
    ordered = sorted(notices, key=lambda notice: (notice.end, notice.published_at), reverse=True)
    whole = next((notice for notice in ordered if notice.span == YEAR or "全年" in notice.title), None)
    latest = next((notice for notice in ordered if whole is None or notice.end > whole.end), None)
    return [notice for notice in (whole, latest) if notice is not None]


def _remembering(get: Get) -> Get:
    """名单页要看两三遍，只取一次。"""
    seen: dict[tuple, bytes] = {}

    def once(url: str, form: dict | None = None) -> bytes:
        key = (url, *sorted((form or {}).items()))
        if key not in seen:
            seen[key] = get(url, form)
        return seen[key]
    return once


def _listing(company: Company, get: Get) -> tuple[Company, list[Notice]]:
    """它发过的财报。财年不在 12 月结束的先弄清楚在几月，标题才写得对。"""
    if company.market == "us":
        company = replace(company, year_end=directory.fiscal_year_end(company.org, get))
    notices = list_notices(company, get).notices
    ends = {nominal(notice.end)[1] for notice in notices if notice.span == YEAR}
    if len(ends) == 1 and ends != {company.year_end}:
        company = replace(company, year_end=ends.pop())
        notices = list_notices(company, get).notices
    return company, notices


def _release(company: Company, look: Get, get: Get, runner, after: date | None) -> Converted | None:
    """外国公司最近一季的业绩：最像的几份 6-K 从头打开看，是业绩新闻稿、又比年报新的那份。"""
    tomorrow = datetime.now(HONG_KONG).date() + timedelta(days=1)
    for notice in release_candidates(company, look, tomorrow)[:RELEASES]:
        try:
            item = fetch_one(notice, get, runner=runner, guessed=True)
        except (DownloadError, ListingError, convert.ConvertError):
            continue
        if after is None or item.notice.end > after:
            return item
    return None


def _identify(
    conn, asked: Asked, config: list[Company], since: date, get: Get,
) -> tuple[Company | None, Listed | None, dict | None]:
    """到哪里查它：配置里列着的照配置；公司表里有代码的按代码找；都没有的拿模型说的去名录里对。

    返回（公司, 名录里的那一条, 公司表里的那一行）。照配置的没有第二样，公司表里还没有的没有第三样。
    """
    row = asked.row
    listed = None
    if row is None:
        listed = directory.look_up([asked.written, asked.name], asked.english, asked.market, asked.code, get)
        if listed is None:
            return None, None, None
        row = _in_table(conn, asked, listed)
    if row is not None:
        configured = next((company for company in config if company.name == row["name_zh"]), None)
        if configured is not None:
            return configured, None, row
        listed = listed or (directory.by_ticker(row["ticker"], get) if row["ticker"] else None)
        if listed is None:
            return None, None, row
    name = row["name_zh"] if row else _name(asked, listed)
    if not name:
        return None, None, None
    return Company(name, listed.market, listed.code, listed.org, since), listed, row


def _in_table(conn, asked: Asked, listed: Listed) -> dict | None:
    """公司表里的这一家：代码一样，或者名字一样。"""
    rows = load_company_rows(conn)
    conn.commit()
    codes = {listed.ticker, listed.ticker.removesuffix(".US")}
    names = {listed.name, asked.name} if listed.market != "us" else {asked.name}
    return next((row for row in rows if row["ticker"] in codes), None) or next(
        (row for row in rows if row["name_zh"] in names), None)


def _name(asked: Asked, listed: Listed) -> str:
    """新添的公司叫什么：A 股、港股用交易所的简称，美股用中文里的叫法，没有就用英文的。

    平时也当普通词用的名字（「机器人」）不用：添进公司表以后，每个写着这个词的问题都会认成在问它。没有别的叫法是空的。
    """
    china = listed.market != "us"
    names = (listed.name, asked.name, asked.written) if china else (
        asked.name if _CJK.search(asked.name) else "", asked.brand, asked.name)
    return next((name for name in names if len(name) >= 2 and name not in asked.ordinary), "")


def _add_company(conn, asked: Asked, listed: Listed, name: str) -> dict:
    """公司表里添一行。普通词、别的公司已经用着的写法不要。"""
    taken = {alias_key(text) for row in load_company_rows(conn) for text, _fold in iter_alias_specs(row)}
    forms = [form for form in dict.fromkeys((asked.written, asked.name, asked.brand))
             if len(form) >= 2 and form != name and form not in asked.ordinary and alias_key(form) not in taken]
    return conn.execute(
        """
        INSERT INTO companies (ticker, name_zh, name_en, market, aliases, seeded, asked_at)
        VALUES (%s, %s, %s, %s, %s, false, now())
        RETURNING id, ticker, name_zh, name_en, market, aliases, alias_rules
        """,
        (listed.ticker, name, asked.english, _TABLE_MARKETS[listed.market], forms),
    ).fetchone()


def _mention(conn, row: dict) -> int:
    """库里早就写到它的文章补挂上，不等下次启动整库重算。先按字面捞出来，算不算、算多深照平时的规则。"""
    names = [text for text, _fold in iter_alias_specs(row)]
    pattern = "|".join(
        re.escape(text) if _CJK.search(text) else rf"(?<![A-Za-z0-9]){re.escape(text)}(?![A-Za-z0-9])"
        for text in names)
    found = conn.execute(
        "SELECT id FROM articles WHERE duplicate_of IS NULL"
        " AND (title ~* %(names)s OR body_text ~* %(names)s OR ocr_text ~* %(names)s)", {"names": pattern},
    ).fetchall()
    return rebuild_articles(conn, [int(item["id"]) for item in found])


def fetch(
    conn, source_id: str, asked: Asked, config: list[Company], since: date, *, get: Get, runner=convert.run,
) -> dict:
    """取一家：查到哪里去取、下载、转换、入库。返回 {"company", "saved", "failed"}。网站连不上照抛。

    等网站的时候不占着数据库的事务。
    """
    company, listed, row = _identify(conn, asked, config, since, get)
    done = {"company": company.name if company else asked.name, "saved": [], "failed": []}
    if company is None:
        done["failed"].append("名录里没对上")
        return done
    known = row is not None and has_filings(conn, source_id, int(row["id"]))
    conn.commit()
    if known:
        return done  # 换了个写法问的，或者刚才别人问过
    look = _remembering(get)
    if listed is None:
        notices = list_notices(company, look).notices
    else:
        company, notices = _listing(company, look)
    wanted = newest(notices)
    items = []
    with ThreadPoolExecutor(3) as pool:
        jobs = [(notice.title, pool.submit(fetch_one, notice, get, runner=runner)) for notice in wanted]
        if listed is not None and company.market == "us" and all(notice.span == YEAR for notice in notices):
            after = wanted[0].end if wanted else None
            jobs.append(("最近一季的业绩新闻稿", pool.submit(_release, company, look, get, runner, after)))
        for title, future in jobs:
            try:
                items.append(future.result())
            except (DownloadError, ListingError, convert.ConvertError) as exc:
                done["failed"].append(f"{title}：{exc}")
    items = [item for item in items if item is not None]
    if not items:
        done["failed"] = done["failed"] or ["官方网站上没有它的年报和季报"]
        return done
    current = not mentions_stale(conn)
    if row is None:
        row = _in_table(conn, asked, listed)  # 下载的工夫，换了个写法问的人可能已经添了它
    new = row is None
    if new:
        row = _add_company(conn, asked, listed, company.name)
    if listed is not None:
        listing = {"market": company.market, "code": company.code, "org": company.org, "year_end": company.year_end}
        found = next((item for item in items if item.notice.official_title == RELEASE), None)
        if found is not None:  # 以后每天照这个文件名查新的
            listing["release"] = release_pattern(found.listed.rsplit("/", 1)[-1])
        conn.execute("UPDATE companies SET listing = %s WHERE id = %s", (Jsonb(listing), row["id"]))
    matcher = CompanyMatcher(load_company_rows(conn))
    for item in items:
        save(conn, source_id, item, matcher)
        done["saved"].append(item.notice.title)
    conn.commit()
    if new:
        done["articles"] = _mention(conn, row)
        if current:
            mark_current(conn, load_company_rows(conn))
        conn.commit()
    return done


_LOCK = threading.Lock()
_RUNNING: dict[str, Future] = {}
_FAILED: dict[str, float] = {}


def _key(one: Asked) -> str:
    return str(one.row["id"]) if one.row else f"{one.market}:{one.code or one.name}"


def _just_failed(one: Asked) -> bool:
    with _LOCK:
        return time.monotonic() - _FAILED.get(_key(one), -AGAIN_S) < AGAIN_S


def _in_background(key: str, work: Callable[[], dict]) -> Future:
    """另开一个线程做，等的人到点就走，它接着做完。同一家同时有两个人问，只取一遍。"""
    with _LOCK:
        if key in _RUNNING:
            return _RUNNING[key]
        future = _RUNNING[key] = Future()

    def run() -> None:
        done: dict = {"failed": [key]}
        try:
            done = work()
            future.set_result(done)
        except Exception as exc:  # noqa: BLE001 - 等的人那边记下原因，照常往下写
            logger.warning("现取财报没成 %s", key, exc_info=True)
            future.set_exception(exc)
        finally:
            with _LOCK:
                _RUNNING.pop(key, None)
                if done["failed"] and not done.get("saved"):
                    _FAILED[key] = time.monotonic()

    threading.Thread(target=run, name="filings-on-request", daemon=True).start()
    return future


def _work(settings, source_id: str, asked: Asked, get: Get, runner) -> dict:
    from researchlib.db import connect

    conn = connect(settings)
    try:
        config = load_companies(settings.filings_path)
        return fetch(conn, source_id, asked, config, load_since(settings.filings_path), get=get, runner=runner)
    finally:
        conn.close()


def bring(
    conn, settings, form: dict, scope, sources, *, say: Callable[[dict], None] = lambda event: None, ask=chat,
    get: Get | None = None, runner=convert.run, within: float = WAIT_S,
) -> dict:
    """问题里点名的上市公司，库里没有它的财报就现取。返回记进 stats.filings 的一份，用不着取是空的。不往外抛错。"""
    source = _source(scope, sources)
    if source is None:
        return {}
    started = time.monotonic()
    try:
        asked = named(conn, settings, form, scope, sources, ask=ask)
        missing = [one for one in asked if one.row is None or not has_filings(conn, source.id, int(one.row["id"]))]
        conn.commit()
    except Exception as exc:  # noqa: BLE001 - 认不出是哪家，照常拿手边的原文写
        conn.rollback()
        logger.warning("没认出问的是哪家公司", exc_info=not isinstance(exc, LLMError | LLMUnavailable))
        return {"failed": [f"没认出问的是哪家公司：{exc}"[:200]]}
    # 没上市的（字节跳动）公司表里没有代码。
    missing = [one for one in missing if one.row is None or one.row["ticker"]][:COMPANIES]
    report: dict = {
        "companies": [one.name for one in missing], "saved": [],
        "failed": [f"{one.name}：刚试过，没取到" for one in missing if _just_failed(one)],
    }
    missing = [one for one in missing if not _just_failed(one)]
    if not missing:
        return report if report["failed"] else {}
    say({"stage": "fetching", "companies": [one.name for one in missing]})
    get = get or partial(http_get, contact=settings.sec_contact_email, timeout=TIMEOUT_S)
    jobs = [(one, _in_background(_key(one), partial(_work, settings, source.id, one, get, runner))) for one in missing]
    for one, future in jobs:
        try:
            done = future.result(timeout=max(0.0, started + within - time.monotonic()))
        except TimeoutError:
            report["failed"].append(f"{one.name}：{within:.0f} 秒内没取完，接着在后台取")
        except Exception as exc:  # noqa: BLE001 - 取不到照常写
            report["failed"].append(f"{one.name}：{exc}"[:200])
        else:
            report["saved"] += done["saved"]
            report["failed"] += [f"{one.name}：{line}" for line in done["failed"]]
    return {**report, "seconds": round(time.monotonic() - started, 1)}
