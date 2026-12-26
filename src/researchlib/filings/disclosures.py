"""research-crawl-disclosures：到官方披露网站、公司自己的网站查财报以外的文件（港股年报、招股书、公告、投资者问答、逐
字稿、美股的 8-K），下载、转成文字、入库。

    research-crawl-disclosures                            # 查 config/filings.yaml 里的公司，库里没有的都补上
    research-crawl-disclosures --list-only                # 只看会收哪些，不下载
    research-crawl-disclosures --company 美团 --paper prospectus
    research-crawl-disclosures --paper call --paper talk  # 只查逐字稿
    research-crawl-disclosures --paper 8-k                # 只查美股的公告
    research-crawl-disclosures --redo                     # 哪一种的转换程序改过，就把那一种重转一遍

收哪几种、去哪里查、怎么转写在 ``papers.KINDS``。和 research-crawl-filings 一样：不调模型，不花钱；一份出错记下来接着
做下一份，下次再试，试满三次不再试；原件不存。取下来一看不是要的（演示稿、申请表格）记下来，不再取。年报和同一年的
业绩公告大半一样，公告里写过的不再存一遍（``papers.Kind.fresh``）。

几百份里总有一两份是坏的，一份没成不报；某一种最近登的几份一份也没收进来（``blocked``），多半是网站换了样子，以 1 退
出。美股的 8-K 大半不是大事，要打开才知道，看过不要的不算没收进来（``papers.Kind.sifted``）。.env 里没设
SEC_CONTACT_EMAIL 时不查美股。
"""

from __future__ import annotations

import argparse
import hashlib
import sys
import time
from collections.abc import Callable, Container
from dataclasses import replace
from datetime import date, datetime
from functools import partial

from researchlib.filings import FORMAT, NotWanted, headlines, papers
from researchlib.filings.crawl import (
    MAX_ATTEMPTS,
    PAUSE_S,
    DownloadError,
    Keeper,
    Kept,
    Report,
    companies_to_ask,
    count,
    http_get,
    load_failures,
    save_failures,
)
from researchlib.filings.library import store, stored_versions
from researchlib.filings.notices import HONG_KONG, Company, Get, ListingError

KIND = "disclosure"
FAILURES_KEY = "disclosures:failures"
RECENT = 5


def meta_of(kind: papers.Kind, paper: papers.Paper, text: papers.Text, digest: str) -> dict:
    """没有 period_end：不是一期一份，也没有报表。"""
    return {
        "format": kind.format,
        "paper": kind.name,
        "company": paper.company.name,
        "code": paper.company.code,
        "market": paper.company.market,
        "official_title": paper.official_title,
        "url": paper.url,
        "pages": text.pages,
        "sha256": digest,
        "converter": kind.version,
        "time_known": paper.company.market != "cn" and kind.held is None,
        "lead": text.lead,
    }


def only_new(conn, kind: papers.Kind, paper: papers.Paper, text: papers.Text) -> papers.Text:
    """去掉库里同一期财报里已经写着的。什么都不剩的抛 ``NotWanted``。"""
    if kind.fresh is None or paper.end is None:
        return text
    rows = conn.execute(
        "SELECT body_md FROM articles WHERE raw_meta ->> 'format' = %s AND starts_with(external_id, %s)",
        (FORMAT, f"{paper.company.code}:{paper.end.isoformat()}:"),
    ).fetchall()
    body = kind.fresh(text.body_md, "\n\n".join(row["body_md"] for row in rows))
    if not body:
        raise NotWanted("同一年的业绩公告里都写着了")
    return papers.Text(body, text.pages, kind.lead(body))


def wanted(kind: papers.Kind, found: list[papers.Paper], stored: dict[str, dict], *, redo: bool) -> list[papers.Paper]:
    """库里没有的，和换了地址的；redo 时后面再接上用旧版程序转的。两截都是新登的在前。"""
    fresh, older = [], []
    for paper in sorted(found, key=lambda paper: paper.published_at, reverse=True):
        have = stored.get(paper.external_id)
        if have is None or have.get("url") != paper.url:
            fresh.append(paper)
        elif redo and have.get("converter") != kind.version:
            older.append(paper)
    return fresh + older


def _settled(kind: papers.Kind, company: Company, stored: dict[str, dict], *, redo: bool) -> bool:
    """一家只有一份的，收过就不再去查。"""
    have = [meta for meta in stored.values() if (meta.get("paper"), meta.get("code")) == (kind.name, company.code)]
    return kind.once and bool(have) and not (redo and any(meta.get("converter") != kind.version for meta in have))


def blocked(found: list[papers.Paper], stored: Container[str]) -> bool:
    """官方网站上最近登的几份，库里一份也没有。"""
    recent = sorted(found, key=lambda paper: paper.published_at)[-RECENT:]
    return len(recent) == RECENT and not any(paper.external_id in stored for paper in recent)


def looked_at(kind: papers.Kind, found: list[papers.Paper], keeper: Keeper, keys: dict[str, str]) -> set[str]:
    """打开看过、不是要的那几份。光看目录就能挑的几种不算：名单上像、打开都不是，是网站换了样子。"""
    return {paper.external_id for paper in found if kind.sifted and keeper.refused(keys[paper.external_id])}


def crawl(
    conn, source_id: str, companies: list[Company], *, kinds: list[papers.Kind] | None = None, get: Get = http_get,
    today: date | None = None, limit: int = 0, max_minutes: float = 0, redo: bool = False, retry_failed: bool = False,
    list_only: bool = False, pause: float = PAUSE_S, runner: Callable[..., papers.Text] = papers.run,
    say: Callable[[str], None] = print,
) -> Report:
    from researchlib.mentions import CompanyMatcher, load_company_rows

    report = Report("公司披露")
    failures = {} if retry_failed else load_failures(conn, FAILURES_KEY)
    keeper = Keeper(conn, report, failures, where=FAILURES_KEY, each_matters=False, limit=limit,
                    max_minutes=max_minutes, pause=pause, say=say)
    day = today or datetime.now(HONG_KONG).date()
    stored = stored_versions(conn, source_id)
    asked, unlisted = set(), set()
    todo: list[tuple[papers.Kind, papers.Paper]] = []
    on_file: dict[str, list[papers.Paper]] = {}  # 官方网站上现在登着的，按种类
    keys: dict[str, str] = {}
    for kind in papers.KINDS.values() if kinds is None else kinds:
        on_file[kind.name] = []
        for company in filter(kind.covers, companies):
            if _settled(kind, company, stored, redo=redo):
                continue
            asked.add(company.code)
            key = f"list:{kind.name}:{company.code}"
            try:
                found = kind.find(company, get, day)
            except (DownloadError, ListingError) as exc:
                line = f"{company.name} 的公告列表（{kind.name}）查不到：{exc}"
                report.failed.append(line)
                unlisted.add(company.code)
                if count(failures, key, company.name, exc) >= MAX_ATTEMPTS:
                    report.stuck.append(line)
            else:
                failures.pop(key, None)
                report.listed += len(found)
                on_file[kind.name] += found
                # 转换程序的版本写在记次数的名字里：程序改了，以前没转成的再试一遍。
                keys |= {paper.external_id: f"{paper.external_id}@{kind.version}" for paper in found}
                todo += [(kind, paper) for paper in wanted(kind, found, stored, redo=redo)]
            time.sleep(pause)
    report.companies, report.unlisted = len(asked), len(unlisted)
    report.given_up = sum(keeper.spent(keys[paper.external_id]) for _kind, paper in todo)
    todo = [(kind, paper) for kind, paper in todo if not keeper.spent(keys[paper.external_id])]
    if list_only:
        for _kind, paper in todo:
            say(f"{paper.published_at.astimezone(HONG_KONG):%Y-%m-%d}  {paper.title}  {paper.url}")
        report.left = len(todo)
        return report
    save_failures(conn, failures, FAILURES_KEY)
    matcher = CompanyMatcher(load_company_rows(conn))
    conn.commit()

    def fetch(kind: papers.Kind, paper: papers.Paper) -> Kept:
        payload = kind.gather(paper, get) if kind.gather else get(paper.url, None)
        if not kind.gather and not payload.startswith(b"%PDF"):
            raise DownloadError("下来的不是 PDF")
        text = only_new(conn, kind, paper, runner(kind, payload, paper.url))
        title, lead = kind.named(paper, text.body_md) if kind.named else (paper.title, text.lead)
        title, meta = headlines.put_on(
            title, meta_of(kind, paper, replace(text, lead=lead), hashlib.sha256(payload).hexdigest()),
            stored.get(paper.external_id, {}).get("headline"))
        outcome = store(
            conn, source_id, matcher, external_id=paper.external_id, title=title,
            published_at=papers.on_the_day(text.held) if text.held and not paper.dated else paper.published_at,
            body_md=text.body_md, meta=meta)
        return Kept(title, outcome, text.pages, len(text.body_md))

    for position, (kind, paper) in enumerate(todo):
        if keeper.full():
            report.left = len(todo) - position
            break
        keeper.keep(paper.title, keys[paper.external_id], partial(fetch, kind, paper))
    if not report.left:
        now = stored_versions(conn, source_id)
        report.stuck += [
            f"{name}：最近登的 {RECENT} 份一份也没收成" for name, found in on_file.items()
            if blocked(found, {*now, *looked_at(papers.KINDS[name], found, keeper, keys)})]
    return report


def main(argv: list[str] | None = None) -> int:
    from researchlib.config import Settings
    from researchlib.db import prepare
    from researchlib.ingest.model import IngestReport
    from researchlib.ingest.store import record_import
    from researchlib.sources import enabled_sources, load_sources

    parser = argparse.ArgumentParser(
        description="到港交所、巨潮、美国证监会、公司自己的网站查财报以外的文件（港股年报、招股书、公告、投资者关系记录表、"
                    "电话会逐字稿），下载、转成文字、入库。不调模型")
    parser.add_argument("--company", action="append", default=[], help="只查这一家（filings.yaml 里的 name），可重复")
    parser.add_argument("--paper", action="append", default=[], choices=sorted(papers.KINDS), help="只查这一种，可重复")
    parser.add_argument("--limit", type=int, default=0, help="这次最多处理几份，0 是不限")
    parser.add_argument("--max-minutes", type=float, default=0, help="做到这么久就停，剩下的下次接着做，0 是不限")
    parser.add_argument("--list-only", action="store_true", help="只列出会收哪些，不下载")
    parser.add_argument("--redo", action="store_true", help="库里用旧版转换程序转的也重转一遍")
    parser.add_argument("--retry-failed", action="store_true", help="没转成、以前认定不是要的，也重新试")
    args = parser.parse_args(argv)
    settings = Settings.from_env()
    source = next((s for s in enabled_sources(load_sources(settings.sources_path)) if s.kind == KIND), None)
    if source is None:
        print("公司披露这个来源没启用，不抓")
        return 0
    kinds = [papers.KINDS[name] for name in dict.fromkeys(args.paper)] or list(papers.KINDS.values())
    if not settings.sec_contact_email:
        print("没设 SEC_CONTACT_EMAIL，美股的公告这次不查")
        kinds = [kind for kind in kinds if kind.name != papers.EIGHT_K]
    conn = prepare(settings)
    try:
        report = crawl(
            conn, source.id, companies_to_ask(conn, settings.filings_path, args.company),
            kinds=kinds, get=partial(http_get, contact=settings.sec_contact_email), limit=max(args.limit, 0),
            max_minutes=args.max_minutes, redo=args.redo, retry_failed=args.retry_failed, list_only=args.list_only,
            say=lambda line: print(line, flush=True),
        )
        if not args.list_only:
            record_import(conn, source.id, IngestReport(
                source.id, source.name, inserted=len(report.saved), updated=len(report.updated),
                unchanged=report.unchanged, errors=list(report.failed),
            ), "crawl")
    finally:
        conn.close()
    print(report.render())
    if report.needs_a_look:
        print(f"{len(report.failed)} 处没成：{(report.stuck or report.failed)[0]}", file=sys.stderr)
        return 1
    return 0
