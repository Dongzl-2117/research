"""research-company-page：公司页新版内容。

    research-company-page --import 文件.json            # 写好的一份存进来（draft），不调模型
    research-company-page --import 文件.json --publish  # 存进来直接给页面用
    research-company-page --promote 12                  # 试写的第 12 份看过了，给页面用
    research-company-page --withdraw 12                 # 第 12 份不给页面用了，页面退回上一份或者原来的概览
    research-company-page --show 12                     # 把存着的第 12 份印成 JSON
    research-company-page --edit 改法.json               # 改几句，只试不存；格式见 edit.py
    research-company-page --edit 改法.json --publish     # 存成新的一份给页面用

花模型的钱的，只有手动跑这几条路：

    research-company-page --company 美团 --dry-run      # 只找资料、报字数，不调模型
    research-company-page --company 美团                # 写一份试写的（draft），页面不显示
    research-company-page --pending --min-deep 50 --limit 20 --publish --off-peak   # 批量：还没有这一版的公司

    research-company-page --check --company 美团        # 摆着的一份对着全库核一遍，改好的存成新的一份试写的
    research-company-page --check --publish --off-peak  # 摆着的每一份都核一遍，核过的跳过

    research-company-page --refresh                     # 每晚跑的：新进库的资料看一遍，只改受影响的几句（keep_up.py）
    research-company-page --refresh --company 美团      # 只看这一家；加 --draft 存成试写的，不给页面用、不记看过

--off-peak 等过了 DeepSeek 高峰价时段再开始。同一家公司同时只写一份（advisory lock），几个进程同时跑会各挑各的。
--pending 按深入谈到的篇数从多到少挑，跳过这一版已经有一份的（手写导入的也算）、没写成过两次的；余额快用完了就停。

退出码：0 做完了；1 没做成；2 没有可用的 LLM 凭证、余额不够，停下了。
"""

from __future__ import annotations

import argparse
import http.client
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

from researchlib import llm_balance
from researchlib.company_page import VERSION, store
from researchlib.company_report.cli import MAX_FAILED, _companies, _wait_off_peak
from researchlib.company_report.write import ReportFailed, batches, widener
from researchlib.config import Settings
from researchlib.deepseek import deepseek_peak_until
from researchlib.llm import LLMError, LLMUnavailable, ensure_llm
from researchlib.llm_batch import claim, fatal, release
from researchlib.llm_provider import PROVIDER_DEEPSEEK, deepseek_api_key, llm_provider, provider_base_url
from researchlib.textutil import SHANGHAI

LOCK = "company_page"
# 资料不到这么多段的不写，不调模型。
LEAST_PASSAGES = 40
# 批量时账上剩得比这少就不再开下一家：余额是网站和别的任务共用的，几个进程手上还各有一家没写完。
LEAST_BALANCE = {code: kept * 1.5 for code, kept in llm_balance.KEEP.items()}


def load(conn, path: Path, *, publish: bool) -> int:
    """存一份写好的。有出处在库里找不到就不存。"""
    page = json.loads(path.read_text(encoding="utf-8"))
    company = conn.execute("SELECT id, name_zh FROM companies WHERE id = %s", (page["company_id"],)).fetchone()
    if company is None:
        raise ValueError(f"公司 {page['company_id']} 不在公司表里")
    body = {"lead": page["lead"], "sections": page["sections"]}
    store.check(body)
    cited, lost = store.cite(conn, body)
    if lost:
        raise ValueError(f"有 {len(lost)} 处出处在库里找不到：{'、'.join(lost[:10])}")
    page_id = store.save(conn, int(company["id"]), VERSION, status="ok" if publish else "draft", body=body,
                         cited=cited, stats={"from": "手写"})
    print(f"{company['name_zh']}：存成第 {page_id} 份，出处 {len(cited)} 处，{'给页面用了' if publish else '试写的'}")
    return page_id


def aim_all(conn, settings: Settings, args) -> int:
    """摆着的页面把出处对准（aim.py），不调模型。改过的存成新的一份。"""
    from researchlib.company_page import edit, material
    from researchlib.company_page.aim import aim

    zone = settings.display_timezone
    pages = moved = 0
    for company in _companies(conn, args.company) if args.company else conn.execute(
        "SELECT * FROM companies WHERE id IN (SELECT company_id FROM company_pages WHERE status = 'ok') ORDER BY id"
    ).fetchall():
        name, company_id = company["name_zh"], int(company["id"])
        if name in args.skip:
            continue
        if not claim(conn, LOCK, company_id):
            print(f"{name}：别的进程正在写，没动", flush=True)
            continue
        try:
            if (row := store.latest(conn, company_id)) is None:
                continue
            body, _, moves = aim(row["body"], store.passages(conn, row["cited"], zone),
                                 lambda keys: material.beside(conn, keys, zone))
            print(f"{name}：第 {row['id']} 份，{len(moves)} 处", flush=True)
            if args.show_fixes:
                for one in moves:
                    print(f"  {one['said'].strip()}｜{'、'.join(one['was'])} → {'、'.join(one['now'])}", flush=True)
            if not moves:
                continue
            store.check(body)
            pages, moved = pages + 1, moved + len(moves)
            if args.publish:
                store.save(conn, company_id, VERSION, status="ok", model=row["model"], body=body,
                           cited=edit.cited(conn, row, body)[0], work=row["work"],
                           stats={**row["stats"], "aimed": row["stats"].get("aimed", 0) + len(moves)})
        finally:
            release(conn, LOCK, company_id)
    print(f"{pages} 家，对准 {moved} 处" + ("" if args.publish else "，没有存"), flush=True)
    return 0


def edit(conn, path: Path, *, publish: bool) -> int:
    """照改法改在用的页面。有一句没对上就返回 1，对上的照改。"""
    from researchlib.company_page import edit as edits

    left = 0
    for company, fixes in json.loads(path.read_text(encoding="utf-8")).items():
        company_id = int(company)
        if not claim(conn, LOCK, company_id):
            print(f"{company_id}：别的进程正在写，没改")
            left += 1
            continue
        try:
            row = store.latest(conn, company_id)
            if row is None:
                print(f"{company_id}：没有在用的页面")
                left += 1
                continue
            body, missed = edits.amend(row["body"], fixes, store.current(conn, row))
            store.check(body)
            cited, lost = edits.cited(conn, row, body)
            done = len(fixes) - len(missed)
            print(f"{company_id}：第 {row['id']} 份，对上 {done}/{len(fixes)} 句", flush=True)
            for old in missed:
                print(f"  没对上或者不止一处：{old[:60]}")
            left += len(missed)
            if lost:
                print(f"  出处在库里找不到，不存：{'、'.join(lost)}")
                left += 1
            elif publish and done:
                stats = {**row["stats"], "edited": {"from": int(row["id"]), "sentences": done}}
                page_id = store.save(conn, company_id, VERSION, status="ok", model=row["model"], body=body,
                                     cited=cited, stats=stats, work=row["work"])
                print(f"  存成第 {page_id} 份，给页面用了", flush=True)
        finally:
            release(conn, LOCK, company_id)
    return 1 if left else 0


def _done(conn, company_id: int) -> bool:
    row = conn.execute(
        """
        SELECT count(*) FILTER (WHERE status IN ('ok', 'draft'))::int AS written,
               count(*) FILTER (WHERE status = 'failed')::int AS failed
        FROM company_pages WHERE company_id = %s AND version = %s
        """, (company_id, VERSION)).fetchone()
    return row["written"] > 0 or row["failed"] >= MAX_FAILED


def _short_of_money() -> str:
    """余额低得不该再开下一家时的一句话；够用、没问到、不是 DeepSeek 都是空的。"""
    key = deepseek_api_key()
    if llm_provider() != PROVIDER_DEEPSEEK or not key:
        return ""
    try:
        total, currency, usable = llm_balance.fetch(provider_base_url(PROVIDER_DEEPSEEK), key)
    except (OSError, ValueError, http.client.HTTPException):
        return ""
    if usable and total >= LEAST_BALANCE.get(currency, 0.0):
        return ""
    return f"余额只剩 {total:.2f} {llm_balance.NAMES.get(currency, currency)}"


def _pending(conn, sources, min_deep: int) -> list[dict]:
    """深入谈到的篇数从多到少，还没有这一版的公司。问库里问到才添的（asked_at）不算。"""
    from researchlib.sources import authored_sources
    from researchlib.web.queries import list_companies

    rows = [row for row in list_companies(conn, [source.id for source in authored_sources(sources)])
            if row["deep"] >= min_deep and not _done(conn, int(row["id"]))]
    rows.sort(key=lambda row: (-row["deep"], row["id"]))
    return [conn.execute("SELECT * FROM companies WHERE id = %s", (row["id"],)).fetchone() for row in rows]


def write(conn, settings: Settings, args) -> int:
    """写一家或几家。"""
    from researchlib.company_page import material
    from researchlib.company_page.write import build
    from researchlib.sources import enabled_sources, load_sources

    if not args.dry_run:
        try:
            ensure_llm(settings)
        except LLMUnavailable as exc:
            print(exc, file=sys.stderr)
            return 2
    sources = enabled_sources(load_sources(settings.sources_path))
    companies = _companies(conn, args.company) if args.company else _pending(conn, sources, args.min_deep)
    companies = [one for one in companies if one["name_zh"] not in args.skip]
    print(f"{len(companies)} 家：{'、'.join(one['name_zh'] for one in companies)}", flush=True)
    written = failed = 0
    for company in companies:
        name, company_id = company["name_zh"], int(company["id"])
        if args.limit and written >= args.limit:
            break
        if args.off_peak and not args.dry_run and (waiting := _wait_off_peak(settings.data_dir)):
            print(f"自动上线在等 {waiting[:7]}：先停在这里，下次再开接着写没写的", flush=True)
            break
        if args.pending and not args.dry_run and (short := _short_of_money()):
            print(f"{short}：停在这里，充了值再开接着写没写的", file=sys.stderr, flush=True)
            return 2
        if args.dry_run:
            found = material.gather(conn, company, sources, today=datetime.now(SHANGHAI).date(),
                                    zone=settings.display_timezone)
            _tell(name, found)
            continue
        if not claim(conn, LOCK, company_id):
            continue
        try:
            if args.pending and _done(conn, company_id):
                continue
            found = material.gather(conn, company, sources, today=datetime.now(SHANGHAI).date(),
                                    zone=settings.display_timezone)
            _tell(name, found)
            if found.report.stats["passages"] < LEAST_PASSAGES:
                print(f"{name}：作者的资料不到 {LEAST_PASSAGES} 段，不写", flush=True)
                continue
            conn.commit()  # 等模型的时候不占着事务
            started = datetime.now(UTC)
            try:
                result = build(
                    settings, name, found, widen=widener(conn, sources),
                    find=material.finder(conn, company_id, sources, settings.display_timezone),
                    beside=lambda keys: material.beside(conn, keys, settings.display_timezone),
                    originals=lambda items: material.originals(conn, items),
                    log=lambda text, name=name: print(f"  {name}：{text}", flush=True))
                cited, lost = store.cite(conn, result["body"])
                if lost:
                    raise ReportFailed(f"出处在库里找不到：{'、'.join(lost[:5])}", result["work"], result["stats"])
            except ReportFailed as exc:
                conn.rollback()
                if exc.__cause__ is not None and fatal(exc.__cause__):
                    print(f"{name}：{exc}：整批停，这家不算没写成", file=sys.stderr, flush=True)
                    return 2
                page_id = store.save(conn, company_id, VERSION, status="failed", stats=exc.stats, work=exc.work,
                                     error=str(exc))
                print(f"{name}：没写成（第 {page_id} 份）：{exc}", file=sys.stderr, flush=True)
                failed += 1
                continue
            stats = result["stats"]
            stats.update(peak=deepseek_peak_until(started) is not None, started_at=started.isoformat(),
                         minutes=round((datetime.now(UTC) - started).total_seconds() / 60, 1))
            page_id = store.save(
                conn, company_id, VERSION, status="ok" if args.publish else "draft", model=result["model"],
                body=result["body"], cited=cited, stats=stats, work=result["work"])
            written += 1
            print(f"{name}：第 {page_id} 份，{'、'.join(stats['blocks'])}；{stats['chars']} 字，"
                  f"财报原文 {stats['filed']} 处，作者原文 {stats['originals']} 处，文章 {stats['picks']} 篇，"
                  f"没核平 {len(stats['left'])} 句，{stats['minutes']} 分钟，{stats['dollars']} 美元（非高峰价）"
                  + (f"；少了 {stats['missing']}" if stats.get("missing") else ""), flush=True)
        finally:
            release(conn, LOCK, company_id)
    print(f"写成 {written} 家，没写成 {failed} 家", flush=True)
    return 1 if failed else 0


def check(conn, settings: Settings, args) -> int:
    """摆着的页面对着全库核一遍（crosscheck.py），改过的存成新的一份。核过的（stats.checked）不再核。"""
    from researchlib.company_page import crosscheck, edit, material
    from researchlib.company_page.aim import aim
    from researchlib.company_page.write import Asker
    from researchlib.filings import books
    from researchlib.sources import enabled_sources, load_sources

    try:
        ensure_llm(settings)
    except LLMUnavailable as exc:
        print(exc, file=sys.stderr)
        return 2
    sources = enabled_sources(load_sources(settings.sources_path))
    companies = _companies(conn, args.company) if args.company else conn.execute(
        "SELECT * FROM companies WHERE id IN (SELECT company_id FROM company_pages WHERE status = 'ok') ORDER BY id"
    ).fetchall()
    companies = [one for one in companies if one["name_zh"] not in args.skip]
    done = failed = 0
    for company in companies:
        name, company_id = company["name_zh"], int(company["id"])
        if args.limit and done >= args.limit:
            break
        if args.off_peak and (waiting := _wait_off_peak(settings.data_dir)):
            print(f"自动上线在等 {waiting[:7]}：先停在这里，下次再开接着核", flush=True)
            break
        if short := _short_of_money():
            print(f"{short}：停在这里", file=sys.stderr, flush=True)
            return 2
        if not claim(conn, LOCK, company_id):
            continue
        try:
            row = store.latest(conn, company_id)
            if row is None or (row["stats"].get("checked") and not args.company):
                continue
            today = datetime.now(SHANGHAI).date()
            find = material.finder(conn, company_id, sources, settings.display_timezone)
            table = material.years_table(books.load(conn, company_id=company_id))
            known = store.passages(conn, row["cited"], settings.display_timezone)
            aimed, known, moves = aim(row["body"], known,
                                      lambda keys: material.beside(conn, keys, settings.display_timezone))
            conn.commit()
            asker = Asker(settings, lambda text, name=name: print(f"  {name}：{text}", flush=True))
            try:
                result = crosscheck.check(asker.ask, name, aimed, known, find, today=today, table=table,
                                          by_hand=edit.by_hand(conn, company_id))
                store.check(result["body"])
            except (LLMError, ValueError, KeyError, TypeError) as exc:
                if fatal(exc):
                    print(f"{name}：{exc}：整批停", file=sys.stderr, flush=True)
                    return 2
                print(f"{name}：没核成：{exc}", file=sys.stderr, flush=True)
                failed += 1
                continue
            body = result.pop("body")
            cited, _ = edit.cited(conn, row, body)
            stats = {**row["stats"], "aimed": len(moves), "checked": {"from": int(row["id"]), **asker.stats()}}
            page_id = store.save(conn, company_id, VERSION, status="ok" if args.publish else "draft",
                                 model=row["model"], body=body, cited=cited, stats=stats,
                                 work={**row["work"], "check": result})
            done += 1
            print(f"{name}：第 {row['id']} 份改成第 {page_id} 份，看了 {result['asked']} 句，"
                  f"对准出处 {len(moves)} 处，改了 {len(result['applied'])} 句，没采用 {len(result['refused'])} 句，"
                  f"{asker.stats()['dollars']} 美元（非高峰价）", flush=True)
            if args.show_fixes:
                for one in result["applied"]:
                    print(f"- {one['old']}\n+ {one['new'] or '（删）'}\n", flush=True)
                for one in result["refused"]:
                    print(f"? {one['refused']}：{one['old']}\n? {one['new']}\n", flush=True)
        finally:
            release(conn, LOCK, company_id)
    print(f"核完 {done} 家，没核成 {failed} 家", flush=True)
    return 1 if failed else 0


def refresh(conn, settings: Settings, args) -> int:
    """新资料进来，只改受影响的几句（keep_up.py）。"""
    from researchlib import embeddings
    from researchlib.company_page import keep_up
    from researchlib.sources import enabled_sources, load_sources

    try:
        ensure_llm(settings)
    except LLMUnavailable as exc:
        print(exc, file=sys.stderr)
        return 2
    if short := _short_of_money():
        print(f"{short}：停在这里", file=sys.stderr, flush=True)
        return 2
    embeddings.configure(settings)
    return keep_up.run(conn, settings, enabled_sources(load_sources(settings.sources_path)),
                       names=[one["name_zh"] for one in _companies(conn, args.company)] if args.company else None,
                       publish=not args.draft, say=lambda text: print(text, flush=True))


def _tell(name: str, found) -> None:
    stats = found.report.stats
    print(f"{name}：作者资料 {stats['passages']} 段 {stats['chars']} 字，财报 {len(found.filed)} 段"
          f" {sum(len(one['text']) for one in found.filed)} 字，读 {len(batches([*found.report.items, *found.filed]))}"
          f" 批，原因 {len(found.said)} 条，候选文章 {len(found.reading)} 篇", flush=True)


def main(argv: list[str] | None = None, settings: Settings | None = None) -> int:
    parser = argparse.ArgumentParser(description="公司页新版内容：存、看、换")
    parser.add_argument("--import", dest="files", action="append", type=Path, default=[], help="写好的 JSON，可重复")
    parser.add_argument("--publish", action="store_true", help="存进来直接给页面用")
    parser.add_argument("--promote", type=int, help="把试写的第几份给页面用")
    parser.add_argument("--withdraw", type=int, help="第几份不给页面用了")
    parser.add_argument("--show", type=int, help="把第几份印成 JSON")
    parser.add_argument("--edit", type=Path, help="照这份 JSON 改在用的页面里的几句，加 --publish 才存")
    parser.add_argument("--company", action="append", default=[], help="给哪家写（公司表里的中文名或编号），可重复")
    parser.add_argument("--pending", action="store_true", help="批量：还没有这一版的公司")
    parser.add_argument("--min-deep", type=int, default=50, help="--pending 只挑深入谈到这么多篇以上的")
    parser.add_argument("--skip", action="append", default=[], help="这家不写（公司表里的中文名），可重复")
    parser.add_argument("--limit", type=int, default=0, help="最多写几家，0 是不限")
    parser.add_argument("--dry-run", action="store_true", help="只找资料、报字数，不调模型")
    parser.add_argument("--check", action="store_true", help="摆着的页面对着全库核一遍，错的改掉")
    parser.add_argument("--refresh", action="store_true", help="新进库的资料看一遍，只改页面上受影响的几句")
    parser.add_argument("--draft", action="store_true", help="--refresh 改好的存成试写的，不给页面用")
    parser.add_argument("--aim", action="store_true", help="摆着的页面把出处对准，不花钱，加 --publish 才存")
    parser.add_argument("--show-fixes", action="store_true", help="--check、--aim 改了什么也印出来")
    parser.add_argument("--off-peak", action="store_true", help="等过了高峰价时段再写")
    args = parser.parse_args(argv)
    writing = bool(args.company or args.pending or args.check or args.refresh)
    if not (writing or args.files or args.edit or args.aim) and args.promote is args.withdraw is args.show is None:
        parser.error("要做哪一样没给，看 --help")
    from researchlib.db import prepare

    settings = settings or Settings.from_env()
    conn = prepare(settings)
    try:
        if writing:
            return (refresh if args.refresh else check if args.check else write)(conn, settings, args)
        if args.aim:
            return aim_all(conn, settings, args)
        if args.edit:
            return edit(conn, args.edit, publish=args.publish)
        if args.show is not None:
            row = store.get(conn, args.show)
            if row is None:
                print(f"没有第 {args.show} 份", file=sys.stderr)
                return 1
            print(json.dumps({"company_id": row["company_id"], "status": row["status"], **row["body"]},
                             ensure_ascii=False, indent=1))
            return 0
        for page_id, status in ((args.promote, "ok"), (args.withdraw, "draft")):
            if page_id is not None:
                if status == "ok":
                    store.drop_asides(conn, page_id)
                if not store.set_status(conn, page_id, status):
                    print(f"第 {page_id} 份不存在或没写成", file=sys.stderr)
                    return 1
                print(f"第 {page_id} 份{'给页面用了' if status == 'ok' else '收回来了'}")
        for path in args.files:
            try:
                load(conn, path, publish=args.publish)
            except (ValueError, KeyError, TypeError) as exc:
                conn.rollback()
                print(f"{path}：{exc}", file=sys.stderr)
                return 1
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
