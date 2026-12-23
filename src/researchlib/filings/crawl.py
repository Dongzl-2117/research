"""research-crawl-filings：到官方披露网站查有没有新财报，下载、转成文字、入库。

    research-crawl-filings                       # 查 config/filings.yaml 里的公司，库里没有的都补上
    research-crawl-filings --list-only           # 只看会收哪些，不下载
    research-crawl-filings --company 腾讯        # 只查这一家，可重复
    research-crawl-filings --redo                # 转换程序改过以后，把用旧程序转的重转一遍

不调模型，不花钱：下载走公开网站，向量用本机的服务。一份出错记下来接着做下一份，下次再试，试满三次不再试
（--retry-failed 重新试）。原件不存，链接、页数和 SHA-256 记在 raw_meta 里，随时能从官方网站再下。

偶尔一次查不到、下不来，第二天自己就补上了，退出码照样是 0；同一家的名单、同一份财报连着三次没成，
或者这次一家都没查到，才以 1 退出，让 research-status 报出来。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import date
from functools import partial
from urllib.parse import urlencode

import psycopg

from researchlib.filings import convert
from researchlib.filings.library import Converted, save, stored_versions
from researchlib.filings.notices import (
    Company,
    ListingError,
    Notice,
    as_said,
    dated,
    exhibit,
    list_notices,
    load_companies,
    load_since,
    release_period,
)

KIND = "filing"
# 两个网站都只认普通的客户端名。不写站名和邮箱。
USER_AGENT = "filings-fetcher/1.0 (automated client)"
# 美国证监会要自动取件的报一个联系邮箱，不报就回 403。邮箱只写在 .env 的 SEC_CONTACT_EMAIL，只报给它。
_SEC = re.compile(r"https://(?:www|data)\.sec\.gov/")
PAUSE_S = 1.0
RETRY_WAIT_S = (3, 10)
# 带插图的年报见过 80 MB 的。
MAX_BYTES = 150 * 1024 * 1024
MAX_ATTEMPTS = 3
FAILURES_KEY = "filings:failures"


class DownloadError(RuntimeError):
    pass


def http_get(url: str, form: dict | None = None, *, contact: str = "", timeout: float = 60) -> bytes:
    """取一个地址。连不上、限流和 5xx 等几秒再试两次。contact 是报给美国证监会的邮箱。"""
    data = urlencode(form).encode() if form is not None else None
    agent = f"filings-fetcher/1.0 ({contact})" if contact and _SEC.match(url) else USER_AGENT
    request = urllib.request.Request(url, data=data, headers={"User-Agent": agent, "Accept": "*/*"})
    for wait in (*RETRY_WAIT_S, None):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 固定的 https 地址
                payload = response.read(MAX_BYTES + 1)
            if len(payload) > MAX_BYTES:
                raise DownloadError(f"超过 {MAX_BYTES // 1024 // 1024} MB")
            return payload
        except urllib.error.HTTPError as exc:
            if wait is None or exc.code not in {408, 429} and exc.code < 500:
                raise DownloadError(f"HTTP {exc.code}") from None
        except OSError as exc:
            if wait is None:
                raise DownloadError(f"连不上：{getattr(exc, 'reason', exc)}") from None
        time.sleep(wait)
    raise AssertionError("到不了这里")


@dataclass
class Report:
    companies: int = 0
    listed: int = 0
    saved: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    unchanged: int = 0
    failed: list[str] = field(default_factory=list)
    stuck: list[str] = field(default_factory=list)  # 连着三次没成的，要有人看
    unlisted: int = 0  # 名单没查到的公司数
    given_up: int = 0
    unknown: list[str] = field(default_factory=list)
    left: int = 0

    @property
    def needs_a_look(self) -> bool:
        return bool(self.stuck) or 0 < self.companies == self.unlisted

    def render(self) -> str:
        lines = [
            f"公司财报：查了 {self.companies} 家，名单里 {self.listed} 份；新入库 {len(self.saved)} 份，"
            f"换成新版 {len(self.updated)} 份，这次没做完留到下次 {self.left} 份"
        ]
        lines += [f"  新：{line}" for line in self.saved]
        lines += [f"  换：{line}" for line in self.updated]
        lines += [f"  认不出是哪一期，没收：{line}" for line in self.unknown]
        if self.given_up:
            lines.append(f"  另有 {self.given_up} 份试过 {MAX_ATTEMPTS} 次没转成，不再试（--retry-failed 重新试）")
        lines += [f"  失败：{line}" for line in self.failed]
        return "\n".join(lines)


def _failures(conn) -> dict[str, dict]:
    row = conn.execute("SELECT value FROM app_state WHERE key = %s", (FAILURES_KEY,)).fetchone()
    try:
        value = json.loads(row["value"]) if row else {}
    except ValueError:
        value = {}
    return value if isinstance(value, dict) else {}


def _save_failures(conn, failures: dict[str, dict]) -> None:
    conn.execute(
        """
        INSERT INTO app_state (key, value, updated_at) VALUES (%s, %s, now())
        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()
        """,
        (FAILURES_KEY, json.dumps(failures, ensure_ascii=False, sort_keys=True)),
    )
    conn.commit()


def _count(failures: dict[str, dict], key: str, title: str, exc: Exception) -> int:
    """又没成一次，返回一共几次。"""
    times = int((failures.get(key) or {}).get("times") or 0) + 1
    failures[key] = {"times": times, "title": title, "why": str(exc)[:200]}
    return times


def fetch_one(notice: Notice, get: Callable[..., bytes], *, runner=convert.run, guessed: bool = False) -> Converted:
    """下载、转换一份。guessed：外国公司的 6-K，是哪一季只是猜的，照文件里写的改。"""
    url = notice.index and exhibit(get(notice.index, None), notice.index) or notice.url
    payload = get(url, None)
    if notice.company.market == "us":
        if b"<html" not in payload[:4000].lower():
            raise DownloadError("下来的不是网页")
    elif not payload.startswith(b"%PDF"):
        raise DownloadError("下来的不是 PDF")
    result = runner(payload, notice.company.market, whole=notice.whole, url=url)
    listed = notice.url
    if notice.index:
        said = release_period(result.body_md[:4000])
        if said is None or said != notice.end and not guessed:
            raise DownloadError(f"附件写的是 {said} 那一季的业绩" if said else "附件不是业绩新闻稿")
        notice = dated(notice, said)
    return Converted(as_said(replace(notice, url=url), result.fiscal), result.body_md, result.pages,
                     hashlib.sha256(payload).hexdigest(), convert.VERSION, result.tally, result.dated, result.lead,
                     listed=listed)


def wanted(notices: list[Notice], stored: dict[str, dict], *, redo: bool) -> list[Notice]:
    """库里没有的，和官方又发了更正版（地址变了）的；redo 时后面再接上用旧版程序转的。两截都是新发的在前：
    一次做不完时，今天的财报不排在几年前的后面，也不排在重转的后面。"""
    fresh, older = [], []
    for notice in sorted(notices, key=lambda notice: notice.published_at, reverse=True):
        have = stored.get(notice.external_id)
        if have is None or (have.get("listed") or have.get("url")) != notice.url:
            fresh.append(notice)
        elif redo and have.get("converter") != convert.VERSION:
            older.append(notice)
    return fresh + older


def listed_companies(conn, since: date) -> list[Company]:
    """问库里问到才添的公司（on_request），每天和配置里的一起查。"""
    rows = conn.execute("SELECT name_zh, listing FROM companies WHERE listing IS NOT NULL ORDER BY id").fetchall()
    return [Company(row["name_zh"], since=since, **row["listing"]) for row in rows]


def crawl(
    conn, source_id: str, companies: list[Company], *, get: Callable[..., bytes] = http_get, today: date | None = None,
    limit: int = 0, max_minutes: float = 0, redo: bool = False, retry_failed: bool = False, list_only: bool = False,
    pause: float = PAUSE_S, runner=convert.run, say: Callable[[str], None] = print,
) -> Report:
    from researchlib.mentions import CompanyMatcher, load_company_rows

    report = Report(companies=len(companies))
    deadline = time.monotonic() + max_minutes * 60 if max_minutes > 0 else None
    notices: list[Notice] = []
    failures = {} if retry_failed else _failures(conn)
    for company in companies:
        listing_key = f"list:{company.market}:{company.code}"
        try:
            listing = list_notices(company, get, today)
        except (DownloadError, ListingError) as exc:
            line = f"{company.name} 的公告列表查不到：{exc}"
            report.failed.append(line)
            report.unlisted += 1
            if _count(failures, listing_key, company.name, exc) >= MAX_ATTEMPTS:
                report.stuck.append(line)
            continue
        finally:
            time.sleep(pause)
        failures.pop(listing_key, None)
        notices += listing.notices
        report.unknown += [f"{company.name}：{title}" for title in listing.unknown]
    report.listed = len(notices)
    todo = wanted(notices, stored_versions(conn, source_id), redo=redo)
    if list_only:
        for notice in todo:
            say(f"{notice.published_at:%Y-%m-%d}  {notice.title}  {notice.url}")
        report.left = len(todo)
        return report
    _save_failures(conn, failures)
    matcher = CompanyMatcher(load_company_rows(conn))
    conn.commit()
    tried = 0
    for position, notice in enumerate(todo):
        past = failures.get(notice.url) or {}
        if int(past.get("times") or 0) >= MAX_ATTEMPTS:
            report.given_up += 1
            continue
        if limit and tried >= limit or deadline is not None and time.monotonic() > deadline:
            report.left = len(todo) - position
            break
        tried += 1
        try:
            item = fetch_one(notice, get, runner=runner)
            outcome = save(conn, source_id, item, matcher)
        except (DownloadError, ListingError, convert.ConvertError, psycopg.Error) as exc:
            if conn.closed or conn.broken:
                raise  # 库断了，后面的也存不进去
            conn.rollback()
            report.failed.append(f"{notice.title}：{exc}")
            if _count(failures, notice.url, notice.title, exc) >= MAX_ATTEMPTS:
                report.stuck.append(report.failed[-1])
            _save_failures(conn, failures)
            say(f"没成：{notice.title}：{exc}")
        else:
            if failures.pop(notice.url, None) is not None:
                _save_failures(conn, failures)
            conn.commit()
            {"inserted": report.saved, "updated": report.updated}.get(outcome, []).append(notice.title)
            report.unchanged += outcome == "unchanged"
            say(f"入库：{notice.title}（原件 {item.pages} 页，留下 {len(item.body_md)} 字）")
        time.sleep(pause)
    return report


def main(argv: list[str] | None = None) -> int:
    from researchlib.config import Settings
    from researchlib.db import prepare
    from researchlib.ingest.model import IngestReport
    from researchlib.ingest.store import record_import
    from researchlib.sources import enabled_sources, load_sources

    parser = argparse.ArgumentParser(description="到港交所、巨潮、美国证监会查新财报，下载、转成文字、入库。不调模型")
    parser.add_argument("--company", action="append", default=[], help="只查这一家（filings.yaml 里的 name），可重复")
    parser.add_argument("--since", type=date.fromisoformat, help="收这天以后的公告，不写就按配置里各家的 since")
    parser.add_argument("--limit", type=int, default=0, help="这次最多处理几份，0 是不限")
    parser.add_argument("--max-minutes", type=float, default=0, help="做到这么久就停，剩下的下次接着做，0 是不限")
    parser.add_argument("--list-only", action="store_true", help="只列出会收哪些，不下载")
    parser.add_argument("--redo", action="store_true", help="库里用旧版转换程序转的也重转一遍")
    parser.add_argument("--retry-failed", action="store_true", help="试过三次不再试的也重新试")
    args = parser.parse_args(argv)
    settings = Settings.from_env()
    source = next((s for s in enabled_sources(load_sources(settings.sources_path)) if s.kind == KIND), None)
    if source is None:
        print("公司财报这个来源没启用，不抓")
        return 0
    conn = prepare(settings)
    try:
        companies = load_companies(settings.filings_path)
        codes = {company.code for company in companies}
        added = listed_companies(conn, load_since(settings.filings_path))
        companies += [company for company in added if company.code not in codes]
        if args.company:
            unknown = set(args.company) - {company.name for company in companies}
            if unknown:
                raise SystemExit(f"{settings.filings_path} 里没有 {'、'.join(sorted(unknown))}")
            companies = [company for company in companies if company.name in args.company]
        if not settings.sec_contact_email and any(company.market == "us" for company in companies):
            print("没设 SEC_CONTACT_EMAIL，美股这次不查")
            companies = [company for company in companies if company.market != "us"]
        if args.since:
            companies = [replace(company, since=args.since) for company in companies]
        report = crawl(
            conn, source.id, companies, get=partial(http_get, contact=settings.sec_contact_email),
            limit=max(args.limit, 0), max_minutes=args.max_minutes, redo=args.redo, retry_failed=args.retry_failed,
            list_only=args.list_only, say=lambda line: print(line, flush=True),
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


if __name__ == "__main__":
    sys.exit(main())
