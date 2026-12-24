"""research-company-report：给一家或几家公司写报告。花模型的钱，只有手动跑这一条路。

    research-company-report --company 拼多多 --dry-run      # 只找资料、报字数和估的钱，不调模型
    research-company-report --company 拼多多                # 写一份试写的（draft），页面不显示
    research-company-report --company 拼多多 --publish      # 写完直接给页面用
    research-company-report --show 12                      # 把存着的第 12 份印出来
    research-company-report --promote 12                   # 试写的第 12 份看过了，给页面用
    research-company-report --pending --min-deep 50 --limit 20 --publish --off-peak   # 批量：还没有这一版的公司

--off-peak 等过了 DeepSeek 高峰价时段再开始。同一家公司同时只跑一份（advisory lock）。
--pending 按深入谈到的篇数从多到少，挑还没有这一版报告的公司（这一版没写成过两次的也跳过）；两个进程同时跑会各挑各的。
自动上线在等（health.deploy_waiting）时，写完手上这家就停，下次再开接着写没写的。
退出码：0 写完了；1 有公司没写成（存了一行 failed，work 里是停之前做完的）；2 没有可用的 LLM 凭证。
"""

from __future__ import annotations

import argparse
import sys
import time
from datetime import UTC, datetime

from researchlib.company_report import VERSION, prompts, store
from researchlib.company_report.material import gather
from researchlib.company_report.write import CONTEXT_CHARS, SECTION_CHARS, ReportFailed, batches, build, widener
from researchlib.config import Settings
from researchlib.deepseek import deepseek_peak_until
from researchlib.health import deploy_waiting
from researchlib.llm import LLMUnavailable, ensure_llm
from researchlib.llm_batch import claim, release
from researchlib.llm_cost import dollars
from researchlib.textutil import SHANGHAI

LOCK = "company_report"
# 估钱用的：一份报告大约几节，每节引到多少字的资料，每一步交回多少（含思考）。12-24 以前没有实测，是估的上沿。
# 12-24 拼多多第二稿实测（10 节）：读 4 批各出约 2.1 万，提纲 6.4 万，每节 2.6 万，通读 3.1 万，
# 开头 1.5 万，每节核 1.2 万；进的 token 实测约是这里按字数估的一半。
GUESS_SECTIONS = 10
GUESS_OUTPUT = {"read": 22_000, "outline": 65_000, "section": 27_000, "review": 32_000, "opening": 16_000,
                "verify": 13_000}
# 一家这一版没写成过这么多次，--pending 就不再挑它。
MAX_FAILED = 2


def estimate(material) -> dict:
    """不调模型，按字数估 token（一个字算一个 token，是上沿）和非高峰价的钱。"""
    example = len(prompts.example())
    books = sum(len(item["text"]) for item in material.books)
    read_batches = batches(material.items)
    read_in = sum(len(item["text"]) + 80 for item in material.items) + len(read_batches) * len(prompts.READ)
    notes = len(material.items) * 60
    outline_in = notes + books + example + len(prompts.OUTLINE)
    section_in = GUESS_SECTIONS * (SECTION_CHARS + CONTEXT_CHARS + books + example + 6_000 + len(prompts.SECTION))
    opening_in = 16_000 + example + len(prompts.OPENING)
    verify_in = (GUESS_SECTIONS + 1) * (3_000 + 30_000 + len(prompts.VERIFY))
    tokens_in = read_in + outline_in + section_in + opening_in + verify_in
    review_in = GUESS_SECTIONS * 3_000 + len(prompts.REVIEW)
    tokens_in += review_in
    tokens_out = (
        len(read_batches) * GUESS_OUTPUT["read"] + GUESS_OUTPUT["outline"] + GUESS_SECTIONS * GUESS_OUTPUT["section"]
        + GUESS_OUTPUT["review"] + GUESS_OUTPUT["opening"] + (GUESS_SECTIONS + 1) * GUESS_OUTPUT["verify"]
    )
    return {
        "read_batches": len(read_batches),
        "input_tokens": tokens_in,
        "output_tokens": tokens_out,
        "dollars": round(dollars(tokens_in, tokens_out), 3),
    }


def _companies(conn, names: list[str]) -> list[dict]:
    rows = []
    for name in names:
        where = "id = %s" if name.isdigit() else "name_zh = %s"
        key = int(name) if name.isdigit() else name
        row = conn.execute(f"SELECT * FROM companies WHERE {where}", (key,)).fetchone()
        if row is None:
            raise SystemExit(f"{name} 不在公司表里")
        rows.append(row)
    return rows


def _pending(conn, sources, min_deep: int) -> list[dict]:
    """深入谈到的篇数从多到少，还没有这一版报告的公司。问库里问到才添的（asked_at）不算。"""
    from researchlib.sources import authored_sources
    from researchlib.web.queries import list_companies

    rows = [row for row in list_companies(conn, [source.id for source in authored_sources(sources)])
            if row["deep"] >= min_deep]
    rows.sort(key=lambda row: (-row["deep"], row["id"]))
    return [conn.execute("SELECT * FROM companies WHERE id = %s", (row["id"],)).fetchone()
            for row in rows if not _done(conn, int(row["id"]))]


def _done(conn, company_id: int) -> bool:
    """这一版已经写成了（ok 或 draft），或者没写成过 MAX_FAILED 次。"""
    row = conn.execute(
        """
        SELECT count(*) FILTER (WHERE status IN ('ok', 'draft'))::int AS written,
               count(*) FILTER (WHERE status = 'failed')::int AS failed
        FROM company_reports WHERE company_id = %s AND version = %s
        """,
        (company_id, VERSION),
    ).fetchone()
    return row["written"] > 0 or row["failed"] >= MAX_FAILED


def _wait_off_peak(data_dir) -> str:
    """等过了高峰价时段。等的时候自动上线要换容器，就不等了，返回它在等的提交。"""
    while (until := deepseek_peak_until(datetime.now(UTC))) is not None:
        if waiting := deploy_waiting(data_dir):
            return waiting
        print(f"DeepSeek 高峰价时段，等到 {until.astimezone(SHANGHAI):%H:%M}（北京时间）再开始", flush=True)
        time.sleep(min(300.0, max(30.0, (until - datetime.now(UTC)).total_seconds())))
    return deploy_waiting(data_dir)


def _show(conn, report_id: int) -> int:
    row = store.get(conn, report_id)
    if row is None:
        print(f"没有第 {report_id} 份", file=sys.stderr)
        return 1
    print(f"# 第 {row['id']} 份 · 公司 {row['company_id']} · {row['status']} · 第 {row['version']} 版 · {row['model']}")
    stats = row["stats"] or {}
    print(f"花费约 {stats.get('dollars')} 美元（非高峰价），{stats.get('chars')} 字，出处 {stats.get('cited')} 条，"
          f"没核平的 {len(stats.get('left') or [])} 句")
    if row["error"]:
        print(f"停在：{row['error']}")
    print()
    print(row["body"])
    print()
    for item in row["cited"] or []:
        print(f"[{item['n']}] {item['author']} {item['date']} 《{item['title']}》 {item['url']}")
    return 0


def main(argv: list[str] | None = None, settings: Settings | None = None) -> int:
    parser = argparse.ArgumentParser(description="照苹果报告的写法给公司写研究报告（花模型的钱）")
    parser.add_argument("--company", action="append", default=[], help="公司中文名或 id，可重复")
    parser.add_argument("--dry-run", action="store_true", help="只找资料、报字数和估的钱，不调模型")
    parser.add_argument("--publish", action="store_true", help="写完直接给页面用（默认存成试写的 draft）")
    parser.add_argument("--off-peak", action="store_true", help="等过了 DeepSeek 高峰价时段再开始")
    parser.add_argument("--show", type=int, help="把存着的第几份印出来")
    parser.add_argument("--promote", type=int, help="把试写的第几份改成给页面用")
    parser.add_argument("--pending", action="store_true", help="批量：挑还没有这一版报告的公司")
    parser.add_argument("--min-deep", type=int, default=50, help="--pending 只挑深入谈到至少这么多篇的公司")
    parser.add_argument("--min-passages", type=int, default=0, help="找到的资料不到这么多段的公司跳过，不调模型")
    parser.add_argument("--limit", type=int, default=0, help="这一次最多写几家（0 是不限）")
    args = parser.parse_args(argv)
    from researchlib.db import prepare
    from researchlib.sources import enabled_sources, load_sources

    settings = settings or Settings.from_env()
    conn = prepare(settings)
    try:
        if args.show is not None:
            return _show(conn, args.show)
        if args.promote is not None:
            if not store.set_status(conn, args.promote, "ok"):
                print(f"第 {args.promote} 份不存在或没写成", file=sys.stderr)
                return 1
            print(f"第 {args.promote} 份给页面用了")
            return 0
        if not args.company and not args.pending:
            parser.error("要用 --company 点名公司，或者 --pending 批量写")
        if not args.dry_run:
            try:
                ensure_llm(settings)
            except LLMUnavailable as exc:
                print(exc, file=sys.stderr)
                return 2
        sources = enabled_sources(load_sources(settings.sources_path))
        today = datetime.now(SHANGHAI).date()
        failed = written = 0
        companies = _companies(conn, args.company) if args.company else _pending(conn, sources, args.min_deep)
        if args.pending:
            print(f"还没有第 {VERSION} 版报告的公司 {len(companies)} 家（深入谈到 {args.min_deep} 篇以上）", flush=True)
        for company in companies:
            name = company["name_zh"]
            if args.limit and written >= args.limit:
                print(f"写满 {args.limit} 家，停", flush=True)
                break
            if not args.dry_run and (
                waiting := _wait_off_peak(settings.data_dir) if args.off_peak else deploy_waiting(settings.data_dir)
            ):
                print(f"自动上线在等 {waiting[:7]}：先停在这里，下次再开接着写没写的", flush=True)
                break
            material = gather(conn, company, sources, today=today, zone=settings.display_timezone)
            guess = estimate(material)
            print(f"{name}：资料 {material.stats['passages']} 段 {material.stats['chars']} 字，"
                  f"利润表 {len(material.books)} 段；作者 {material.stats['authors']}")
            print(f"  估：读 {guess['read_batches']} 批，进 {guess['input_tokens']} token，"
                  f"出 {guess['output_tokens']} token，非高峰约 {guess['dollars']} 美元（上沿）")
            if args.dry_run:
                continue
            if material.stats["passages"] < args.min_passages:
                print(f"{name}：资料不到 {args.min_passages} 段，跳过", flush=True)
                continue
            if not claim(conn, LOCK, int(company["id"])):
                print(f"{name}：别的进程正在写，跳过")
                continue
            try:
                if args.pending and _done(conn, int(company["id"])):
                    print(f"{name}：别的进程刚写完，跳过", flush=True)
                    continue
                started = datetime.now(UTC)
                try:
                    result = build(settings, material, widen=widener(conn, sources),
                                   log=lambda text, name=name: print(f"  {name}：{text}", flush=True))
                except ReportFailed as exc:
                    conn.rollback()
                    exc.stats["estimate"] = guess
                    report_id = store.save(conn, int(company["id"]), VERSION, status="failed", stats=exc.stats,
                                           work=exc.work, error=str(exc))
                    print(f"{name}：没写成（第 {report_id} 份）：{exc}", file=sys.stderr)
                    failed += 1
                    continue
                result["stats"].update(
                    estimate=guess, peak=deepseek_peak_until(started) is not None, started_at=started.isoformat(),
                )
                report_id = store.save(
                    conn, int(company["id"]), VERSION, status="ok" if args.publish else "draft", model=result["model"],
                    body=result["body"], cited=result["cited"], stats=result["stats"], work=result["work"],
                )
                stats = result["stats"]
                written += 1
                print(f"{name}：写完第 {report_id} 份，{stats['chars']} 字，出处 {stats['cited']} 条，"
                      f"没核平的 {len(stats['left'])} 句，约 {stats['dollars']} 美元（非高峰价）"
                      + ("，这次赶上了高峰价，实际翻倍" if stats["peak"] else ""))
            finally:
                release(conn, LOCK, int(company["id"]))
        return 1 if failed else 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
