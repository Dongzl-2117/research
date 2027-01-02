"""每晚看一遍新进库的资料，公司页上受影响的几句当场改好（research-company-page --refresh，nightly.sh）。

哪些是新的看 news.py，怎么筛、改、复核看 refresh.py，这里管从库里取、存、记账。没有新资料的公司不调模型。
几家公司的新资料合在一起筛；要改的公司各开一条连接，几家同时改。看过的记进 company_page_news，不再看第二遍；
接口不通的不记，第二晚接着来。改过的存成新的一份，旧的留着，--withdraw 退回。
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, datetime

from researchlib import embeddings
from researchlib.company_page import VERSION, edit, material, news, page_spend, refresh, store
from researchlib.company_page.write import VOICE_NOTES, Asker
from researchlib.config import Settings
from researchlib.db import connect
from researchlib.failures import clear_failure, cooling_sql, note_failure
from researchlib.filings import books
from researchlib.llm import LLMError
from researchlib.llm_batch import claim, fatal, release, transient
from researchlib.sources import authored_sources
from researchlib.textutil import SHANGHAI
from researchlib.views import REAL_VIEW_SQL

FAILURE_KIND = "page_news"
# 几家公司同时改。
WORKERS = 4


@dataclass
class Waiting:
    """一家公司还没看过的资料。"""

    company: dict
    page_id: int
    articles: list[int]
    items: list[dict]
    lines: list[refresh.Line] = field(default_factory=list)


def waiting(conn, settings: Settings, sources, names: list[str]) -> list[Waiting]:
    """有新资料的公司。页面是哪天找的资料，从那天以后算新的。"""
    zone, found = settings.display_timezone, []
    for company in conn.execute(
        f"""
        SELECT c.*, p.page_id, p.since FROM companies c
        JOIN LATERAL (
          SELECT (array_agg(id ORDER BY created_at DESC, id DESC))[1] AS page_id,
                 coalesce((array_agg((stats->>'started_at')::timestamptz ORDER BY created_at DESC, id DESC))[1],
                          min(created_at)) AS since
          FROM company_pages WHERE company_id = c.id AND status = 'ok') p ON p.page_id IS NOT NULL
        WHERE {cooling_sql(FAILURE_KIND, "c.id")} AND (%(names)s::text[] = '{{}}' OR c.name_zh = ANY(%(names)s::text[]))
        ORDER BY c.id
        """, {"names": names}).fetchall():
        company_id, since = company["id"], company["since"]
        seen = [row["article_id"] for row in conn.execute(
            "SELECT article_id FROM company_page_news WHERE company_id = %s", (company_id,)).fetchall()]
        ids = news.articles(conn, company_id, sources, since=since, skip=seen)
        items = [*news.passages(conn, company, sources, ids, zone),
                 *news.papers(conn, company, zone, since=since, skip=seen)]
        ids += [item["article_id"] for item in items if item["official"]]
        if ids:
            found.append(Waiting(company, company["page_id"], list(dict.fromkeys(ids)), items))
    return found


def seen(conn, company_id: int, results: dict[int, tuple[str, str]]) -> None:
    """记下看过的几篇，不提交。"""
    with conn.cursor() as cursor:
        cursor.executemany(
            """
            INSERT INTO company_page_news (company_id, article_id, result, note) VALUES (%s, %s, %s, %s)
            ON CONFLICT (company_id, article_id) DO UPDATE SET
              result = EXCLUDED.result, note = EXCLUDED.note, seen_at = now()
            """, [(company_id, article, result, why[:300]) for article, (result, why) in results.items()])


def run(
    conn, settings: Settings, sources, *, names: list[str] | None = None, publish: bool = True,
    say: Callable[[str], None] = print,
) -> int:
    """看一遍。返回退出码：0 做完了（哪家没改成记在状态里，过几天再试）；2 余额用完；3 接口不通，第二晚接着来。"""
    today = datetime.now(SHANGHAI).date()
    zone = settings.display_timezone
    found = waiting(conn, settings, sources, names or [])
    if not found:
        say("没有新资料")
        page_spend.note(settings, 0.0, waiting=0, failed=0, changed=0)
        return 0
    if not page_spend.room(settings):
        say(f"这个月花到上限了，{len(found)} 家等下个月")
        page_spend.note(settings, 0.0, waiting=len(found), failed=0, changed=0)
        return 0
    asked = []
    try:
        for one in found:
            row = store.get(conn, one.page_id)
            one.lines = refresh.lay_out(row["body"], store.passages(conn, row["cited"], zone)).lines
            asked += refresh.pair(one.company["name_zh"], one.items, one.lines, embeddings.embed_texts)
    except embeddings.EmbeddingError as exc:
        conn.rollback()
        page_spend.note(settings, 0.0, waiting=len(found), failed=0, changed=0)
        say(f"找不了最像的句子，第二晚接着来：{exc}")
        return 3
    conn.commit()  # 等模型的时候不占着事务
    say(f"{len(found)} 家有新资料，{sum(len(one.articles) for one in found)} 篇，{len(asked)} 段要看")
    asker = Asker(settings, say)
    try:
        new = refresh.sift(asker.ask, asked)
    except LLMError as exc:
        page_spend.note(settings, asker.stats()["dollars"], waiting=len(found), failed=0, changed=0)
        say(f"没看成，第二晚接着来：{exc}")
        return 2 if fatal(exc) else 3
    page_spend.note(settings, asker.stats()["dollars"], waiting=0, failed=0, changed=0)
    wanted: dict[str, list[dict]] = {}
    for at, told in sorted(new.items()):
        wanted.setdefault(asked[at].company, []).append({**asked[at].item, **told})
    say(f"{len(new)} 段讲了新东西，{len(wanted)} 家要改：{'、'.join(wanted)}；"
        f"筛花了 {asker.stats()['dollars']:.4f} 美元")
    jobs = []
    for one in found:
        fresh = wanted.get(one.company["name_zh"], [])
        mine = {item["article_id"] for item in fresh}
        seen(conn, one.company["id"], {article: ("same", "") for article in one.articles if article not in mine})
        if fresh:
            jobs.append((one, sorted(fresh, key=lambda item: item["date"])))
    conn.commit()

    def work(job: tuple[Waiting, list[dict]]) -> tuple[float, str]:
        return _one(settings, sources, *job, today=today, publish=publish, say=say)

    changed = failed = left = 0
    code = 0
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        for dollars, how in pool.map(work, jobs):
            changed += how == "changed"
            failed += how == "failed"
            left += how in ("busy", "waiting", "fatal")
            code = max(code, {"fatal": 2, "waiting": 3}.get(how, 0))
            page_spend.note(settings, dollars, waiting=left, failed=failed, changed=changed)
    say(f"改了 {changed} 家，没改成 {failed} 家，留到下次 {left} 家；"
        f"这个月一共花了 {page_spend.spent(settings):.2f} 美元")
    return code


def _one(settings: Settings, sources, one: Waiting, fresh: list[dict], *, today: date, publish: bool,
         say: Callable[[str], None]) -> tuple[float, str]:
    """改一家。返回 (花了多少, changed／same／failed／busy／waiting／fatal)。"""
    name, company_id, zone = one.company["name_zh"], int(one.company["id"]), settings.display_timezone
    if not page_spend.room(settings):
        return 0.0, "busy"
    asker = Asker(settings, lambda text: say(f"  {name}：{text}"))
    with connect(settings) as conn:
        if not claim(conn, "company_page", company_id):
            return 0.0, "busy"
        try:
            row = store.latest(conn, company_id)
            page = refresh.lay_out(row["body"], store.passages(conn, row["cited"], zone))
            table = material.years_table(books.load(conn, company_id=company_id))
            hands, authors = edit.by_hand(conn, company_id), writers(conn, company_id, sources)
            conn.commit()
            done = refresh.amend(asker.ask, name, page, fresh, today=today, table=table, by_hand=hands, authors=authors)
            applied = done["applied"]
            used = {article for op in applied for article in op["articles"]}
            why = {item["article_id"]: item["why"] for item in done["left"]}
            results = {item["article_id"]: ("used", "") if item["article_id"] in used else
                       ("left", why.get(item["article_id"]) or "改的几处没通过核对") for item in fresh}
            if publish:
                seen(conn, company_id, results)
                clear_failure(conn, FAILURE_KIND, company_id)
            if applied:
                store.check(page.body)
                cited, lost = edit.cited(conn, row, page.body)
                if lost:
                    raise ValueError(f"出处在库里找不到：{'、'.join(lost[:5])}")
                stats = {key: value for key, value in row["stats"].items() if key != "edited"}
                stats["refreshed"] = {"from": int(row["id"]), "sentences": len(applied), **asker.stats()}
                page_id = store.save(
                    conn, company_id, VERSION, status="ok" if publish else "draft", model=row["model"], body=page.body,
                    cited=cited, stats=stats, work={"refresh": done})
                say(f"{name}：第 {row['id']} 份改成第 {page_id} 份，{len(fresh)} 段新资料，改了 {len(applied)} 处，"
                    f"没采用 {len(done['refused'])} 处，{asker.stats()['dollars']:.4f} 美元")
            else:
                conn.commit()
                say(f"{name}：{len(fresh)} 段新资料，页面不用改，{asker.stats()['dollars']:.4f} 美元")
            return asker.stats()["dollars"], "changed" if applied else "same"
        except (LLMError, ValueError, KeyError, TypeError) as exc:
            conn.rollback()
            print(f"{name}：没改成：{exc}", file=sys.stderr, flush=True)
            if fatal(exc):
                return asker.stats()["dollars"], "fatal"
            if transient(exc):
                return asker.stats()["dollars"], "waiting"
            note_failure(conn, FAILURE_KIND, company_id, exc)
            return asker.stats()["dollars"], "failed"
        finally:
            release(conn, "company_page", company_id)


def writers(conn, company_id: int, sources) -> dict[str, int]:
    """写这家公司写得够多、可以进「作者观点」的作者 → 几篇。"""
    author = {one.id: one.author for one in authored_sources(sources)}
    count: dict[str, int] = {}
    for row in conn.execute(
        f"""
        SELECT a.source_id, count(*)::int AS many FROM company_views v JOIN articles a ON a.id = v.article_id
        WHERE v.company_id = %s AND {REAL_VIEW_SQL} AND a.duplicate_of IS NULL AND a.source_id = ANY(%s) GROUP BY 1
        """, (company_id, list(author))).fetchall():
        count[author[row["source_id"]]] = count.get(author[row["source_id"]], 0) + row["many"]
    return {name: many for name, many in count.items() if many >= VOICE_NOTES}
