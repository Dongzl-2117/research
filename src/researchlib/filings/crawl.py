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
import http.client
import json
import re
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from functools import partial
from pathlib import Path
from urllib.parse import urlencode

import psycopg

from researchlib.filings import NotWanted, apart, convert
from researchlib.filings.library import Converted, save, stored_versions
from researchlib.filings.notices import (
    HONG_KONG,
    OPEN,
    QUARTER,
    RELEASE,
    RELEASE_WITHIN,
    Company,
    Get,
    ListingError,
    Notice,
    Since,
    as_said,
    dated,
    exhibit,
    exhibits,
    list_notices,
    load_companies,
    load_since,
    release_candidates,
    release_head,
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
# 外国公司最近一季的业绩，最多打开几份 6-K 找。每周发一次回购公告的（诺和诺德）四个月里有二十多份。
RELEASES = 24
# 题目没写「公布业绩」的，少说要有这么多行表才算：只宣布派息的那份开头也写着第几季度。写着的有几行就行。
ROWS, FEW_ROWS = 25, 10
# 比这还长的是整份中期报告（保诚 60 万字），不收。
MOST_CHARS = 400_000
FAILURES_KEY = "filings:failures"


class DownloadError(RuntimeError):
    pass


def http_get(url: str, form: dict | None = None, *, contact: str = "", timeout: float = 60) -> bytes:
    """取一个地址。连不上、下到一半断了、限流和 5xx 等几秒再试两次。contact 是报给美国证监会的邮箱。"""
    data = urlencode(form).encode() if form is not None else None
    agent = f"filings-fetcher/1.0 ({contact})" if contact and _SEC.match(url) else USER_AGENT
    request = urllib.request.Request(url, data=data, headers={"User-Agent": agent, "Accept": "*/*"})
    for wait in (*RETRY_WAIT_S, None):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 固定的 https 地址
                payload = response.read(MAX_BYTES + 1)
            if len(payload) > MAX_BYTES:
                raise DownloadError(f"超过 {MAX_BYTES // 1024 // 1024} MB")
            # 报了长度的，read(n) 读到一半断线不报错，只是少给几个字节。
            if response.length:
                raise http.client.IncompleteRead(payload, response.length)
            return payload
        except urllib.error.HTTPError as exc:
            if wait is None or exc.code not in {408, 429} and exc.code < 500:
                raise DownloadError(f"HTTP {exc.code}") from None
        except (OSError, http.client.HTTPException) as exc:  # IncompleteRead 这类不是 OSError
            if wait is None:
                raise DownloadError(f"连不上或者中途断开：{getattr(exc, 'reason', exc)}") from None
        time.sleep(wait)
    raise AssertionError("到不了这里")


@dataclass
class Report:
    what: str = "公司财报"
    companies: int = 0
    listed: int = 0
    saved: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    unchanged: int = 0
    failed: list[str] = field(default_factory=list)
    stuck: list[str] = field(default_factory=list)  # 连着三次没成的，要有人看
    unlisted: int = 0  # 名单没查到的公司数
    refused: list[str] = field(default_factory=list)  # 取下来一看不是要的
    given_up: int = 0
    unknown: list[str] = field(default_factory=list)
    left: int = 0

    @property
    def needs_a_look(self) -> bool:
        return bool(self.stuck) or 0 < self.companies == self.unlisted

    def render(self) -> str:
        lines = [
            f"{self.what}：查了 {self.companies} 家，名单里 {self.listed} 份；新入库 {len(self.saved)} 份，"
            f"换成新版 {len(self.updated)} 份，这次没做完留到下次 {self.left} 份"
        ]
        lines += [f"  新：{line}" for line in self.saved]
        lines += [f"  换：{line}" for line in self.updated]
        lines += [f"  认不出是哪一期，没收：{line}" for line in self.unknown]
        lines += [f"  取下来一看不是要的，没收：{line}" for line in self.refused]
        if self.given_up:
            lines.append(f"  另有 {self.given_up} 份以前没转成或者不是要的，不再试（--retry-failed 重新试）")
        lines += [f"  失败：{line}" for line in self.failed]
        return "\n".join(lines)


def load_failures(conn, where: str = FAILURES_KEY) -> dict[str, dict]:
    row = conn.execute("SELECT value FROM app_state WHERE key = %s", (where,)).fetchone()
    try:
        value = json.loads(row["value"]) if row else {}
    except ValueError:
        value = {}
    return value if isinstance(value, dict) else {}


def save_failures(conn, failures: dict[str, dict], where: str = FAILURES_KEY) -> None:
    conn.execute(
        """
        INSERT INTO app_state (key, value, updated_at) VALUES (%s, %s, now())
        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()
        """,
        (where, json.dumps(failures, ensure_ascii=False, sort_keys=True)),
    )
    conn.commit()


def count(failures: dict[str, dict], key: str, title: str, exc: Exception) -> int:
    """又没成一次，返回一共几次。不是要的那一种文件，再试也一样，一次就记满。"""
    refused = isinstance(exc, NotWanted)
    times = MAX_ATTEMPTS if refused else _times(failures, key) + 1
    failures[key] = {"times": times, "title": title, "why": str(exc)[:200], **({"refused": True} if refused else {})}
    return times


def _times(failures: dict[str, dict], key: str) -> int:
    return int((failures.get(key) or {}).get("times") or 0)


@dataclass(frozen=True)
class Kept:
    """存好的一份。outcome 是 ``library.store`` 说的：inserted、updated、unchanged。"""

    title: str
    outcome: str
    pages: int
    chars: int


@dataclass
class Keeper:
    """取一份存一份，到了份数、到了时间就停；没成的记次数，记在 app_state 的 where 那一行。

    each_matters：一份连着三次没成就要有人看。
    """

    conn: psycopg.Connection
    report: Report
    failures: dict[str, dict]
    where: str = FAILURES_KEY
    each_matters: bool = True
    limit: int = 0
    max_minutes: float = 0
    pause: float = PAUSE_S
    say: Callable[[str], None] = print
    tried: int = 0

    def __post_init__(self) -> None:
        self.deadline = time.monotonic() + self.max_minutes * 60 if self.max_minutes > 0 else None

    def full(self) -> bool:
        return bool(self.limit) and self.tried >= self.limit or (
            self.deadline is not None and time.monotonic() > self.deadline)

    def spent(self, key: str) -> bool:
        """试满次数了，或者早知道不是要的。"""
        return _times(self.failures, key) >= MAX_ATTEMPTS

    def refused(self, key: str) -> bool:
        """打开看过，不是要的。"""
        return bool((self.failures.get(key) or {}).get("refused"))

    def keep(self, name: str, key: str, work: Callable[[], Kept | None]) -> None:
        """做一份：work 取下来、转好、写进库。没有可做的（最近一季没有新业绩的公司）返回 None，不算一份。"""
        report, conn = self.report, self.conn
        try:
            kept = work()
        except (DownloadError, ListingError, NotWanted, convert.ConvertError, psycopg.Error) as exc:
            if conn.closed or conn.broken:
                raise  # 库断了，后面的也存不进去
            conn.rollback()
            line = f"{name}：{exc}"
            times = count(self.failures, key, name, exc)
            if isinstance(exc, NotWanted):
                report.refused.append(line)
            else:
                report.failed.append(line)
                if self.each_matters and times >= MAX_ATTEMPTS:
                    report.stuck.append(line)
            save_failures(conn, self.failures, self.where)
            self.say(f"没成：{line}")
        else:
            if self.failures.pop(key, None) is not None:
                save_failures(conn, self.failures, self.where)
            conn.commit()
            if kept is None:
                return
            {"inserted": report.saved, "updated": report.updated}.get(kept.outcome, []).append(kept.title)
            report.unchanged += kept.outcome == "unchanged"
            self.say(f"入库：{kept.title}（原件 {kept.pages} 页，留下 {kept.chars} 字）")
        self.tried += 1
        time.sleep(self.pause)


def fetch_one(notice: Notice, get: Callable[..., bytes], *, runner=convert.run) -> Converted:
    """下载、转换一份。"""
    url = notice.index and exhibit(get(notice.index, None), notice.index) or notice.url
    payload = get(url, None)
    if notice.company.market == "us":
        if b"<html" not in payload[:4000].lower():
            raise DownloadError("下来的不是网页")
        if at := 0 if notice.index else apart.place(payload):
            report = next(iter(exhibits(get(notice.folder_page, None), notice.folder_page, 13)), None)
            payload = apart.joined(payload, at, get(report.url, None)) if report else payload
    elif not payload.startswith(b"%PDF"):
        raise DownloadError("下来的不是 PDF")
    result = runner(payload, notice.company.market, whole=notice.whole, url=url)
    if notice.index and (said := release_period(result.body_md[:4000])) != notice.end:
        raise DownloadError(f"附件写的是 {said} 那一季的业绩" if said else "附件不是业绩新闻稿")
    return Converted(as_said(replace(notice, url=url), result.fiscal), result.body_md, result.pages,
                     hashlib.sha256(payload).hexdigest(), convert.VERSION, result.tally, result.dated, result.lead,
                     listed=notice.url, folds=result.folds)


def remembering(get: Get) -> Get:
    """同一个地址只取一次。"""
    seen: dict[tuple, bytes] = {}

    def once(url: str, form: dict | None = None) -> bytes:
        key = (url, *sorted((form or {}).items()))
        if key not in seen:
            seen[key] = get(url, form)
        return seen[key]
    return once


def newest_release(
    company: Company, get: Get, *, after: date | None = None, today: date | None = None, runner=convert.run,
) -> Converted | None:
    """外国公司最近一季的业绩在哪份 6-K 里，目录上看不出来：从最近的一份往前一份份打开，开头写着是哪一季业绩的就是。

    差不多同一天发、写着同一季的还有别的（管理层报告、演示稿），先试题目写着「公布业绩」的，再试表多的。
    after 那天和以前结束的不要，年报里、库里已经有了。
    """
    get = remembering(get)
    found: list[tuple[bool, int, Notice]] = []
    day = today or datetime.now(HONG_KONG).date() + timedelta(days=1)
    for notice in [*release_candidates(company, get, day)[:RELEASES], None]:
        if found and (notice is None or found[0][2].published_at - notice.published_at > timedelta(days=3)):
            for titled, _rows, one in sorted(found, key=lambda item: item[:2], reverse=True):
                try:
                    item = fetch_one(one, get, runner=runner)
                except (DownloadError, ListingError, convert.ConvertError):
                    continue
                enough = item.body_md.count("\n|") >= (FEW_ROWS if titled else ROWS)
                if enough and len(item.body_md) <= MOST_CHARS:
                    return item
            found = []
        if notice is None:
            break
        try:
            page = get(exhibit(get(notice.index, None), notice.index) or notice.url, None)
        except (DownloadError, ListingError):
            continue
        end, titled = release_head(page)
        if end and (after is None or end > after) and end < notice.published_at.date() <= end + RELEASE_WITHIN:
            found.append((titled, page.lower().count(b"<tr"), dated(notice, end)))
    return None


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


def listed_companies(conn, since: Since) -> list[Company]:
    """问库里问到才添的公司（on_request），每天和配置里的一起查。"""
    rows = conn.execute("SELECT name_zh, listing FROM companies WHERE listing IS NOT NULL ORDER BY id").fetchall()
    return [Company(row["name_zh"], since=since.years, quarters=since.quarters, **row["listing"]) for row in rows]


def _kept_releases(company: Company, stored: dict[str, dict]) -> list[Notice]:
    """文件名看不出哪份 6-K 是业绩的公司：收过的照库里记的列上，转换程序改过以后才重转得到。"""
    kept = [meta for meta in stored.values()
            if meta.get("code") == company.code and meta.get("official_title") == RELEASE]
    return [
        dated(Notice(company, end, QUARTER, "", RELEASE, meta["published_at"], meta.get("listed") or meta["url"]), end)
        for meta in kept for end in [date.fromisoformat(meta["period_end"])]
    ]


def crawl(
    conn, source_id: str, companies: list[Company], *, get: Callable[..., bytes] = http_get, today: date | None = None,
    limit: int = 0, max_minutes: float = 0, redo: bool = False, retry_failed: bool = False, list_only: bool = False,
    pause: float = PAUSE_S, runner=convert.run, say: Callable[[str], None] = print,
) -> Report:
    from researchlib.mentions import CompanyMatcher, load_company_rows

    report = Report(companies=len(companies))
    failures = load_failures(conn)
    keeper = Keeper(conn, report, failures, limit=limit, max_minutes=max_minutes, pause=pause, say=say)
    notices: list[Notice] = []
    unnamed: list[Company] = []
    stored = stored_versions(conn, source_id)
    for company in companies:
        listing_key = f"list:{company.market}:{company.code}"
        if retry_failed:
            failures.pop(listing_key, None)
            failures.pop(f"release:{company.code}", None)
        try:
            listing = list_notices(company, get, today)
        except (DownloadError, ListingError) as exc:
            line = f"{company.name} 的公告列表查不到：{exc}"
            report.failed.append(line)
            report.unlisted += 1
            if count(failures, listing_key, company.name, exc) >= MAX_ATTEMPTS:
                report.stuck.append(line)
            continue
        finally:
            time.sleep(pause)
        failures.pop(listing_key, None)
        notices += listing.notices
        if company.release == OPEN:
            unnamed.append(company)
            notices += _kept_releases(company, stored)
        report.unknown += [f"{company.name}：{title}" for title in listing.unknown]
    report.listed = len(notices)
    if retry_failed:  # 只忘掉这次查的这几家的：别家收不了的接着不试，不然每晚又报三回
        for notice in notices:
            failures.pop(notice.url, None)
    todo = wanted(notices, stored, redo=redo)
    if list_only:
        for notice in todo:
            say(f"{notice.published_at:%Y-%m-%d}  {notice.title}  {notice.url}")
        report.left = len(todo)
        return report
    save_failures(conn, failures)
    matcher = CompanyMatcher(load_company_rows(conn))
    conn.commit()

    def kept(fetch: Callable[[], Converted | None]) -> Kept | None:
        item = fetch()
        if item is None:
            return None
        return Kept(item.notice.title, save(conn, source_id, item, matcher), item.pages, len(item.body_md))

    for company in unnamed:
        if keeper.full():
            break
        have = [meta for meta in stored.values() if meta.get("code") == company.code]
        after = max((date.fromisoformat(meta["period_end"]) for meta in have), default=None)
        # 上一份业绩和它以前的都打开看过了。
        seen = [meta["published_at"].date() for meta in have if meta.get("official_title") == RELEASE]
        company = replace(company, since=max([company.since, *(day + timedelta(days=1) for day in seen)]))
        keeper.keep(f"{company.name} 最近一季的业绩", f"release:{company.code}", partial(
            kept, partial(newest_release, company, get, after=after, today=today, runner=runner)))
    for position, notice in enumerate(todo):
        if keeper.spent(notice.url):
            report.given_up += 1
            continue
        if keeper.full():
            report.left = len(todo) - position
            break
        keeper.keep(notice.title, notice.url, partial(kept, partial(fetch_one, notice, get, runner=runner)))
    return report


def companies_to_ask(conn, filings_path: Path, only: list[str]) -> list[Company]:
    """config/filings.yaml 里的，加上问库里问到才添的。only 有名字的只留这几家。"""
    companies = load_companies(filings_path)
    codes = {company.code for company in companies}
    companies += [company for company in listed_companies(conn, load_since(filings_path)) if company.code not in codes]
    if unknown := set(only) - {company.name for company in companies}:
        raise SystemExit(f"{filings_path} 里没有 {'、'.join(sorted(unknown))}")
    return [company for company in companies if not only or company.name in only]


def main(argv: list[str] | None = None) -> int:
    from researchlib.config import Settings
    from researchlib.db import prepare
    from researchlib.ingest.model import IngestReport
    from researchlib.ingest.store import record_import
    from researchlib.sources import enabled_sources, load_sources

    parser = argparse.ArgumentParser(description="到港交所、巨潮、美国证监会查新财报，下载、转成文字、入库。不调模型")
    parser.add_argument("--company", action="append", default=[], help="只查这一家（filings.yaml 里的 name），可重复")
    parser.add_argument("--since", type=date.fromisoformat, help="收这天以后的公告，年报、季报都是，不写就按配置")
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
        companies = companies_to_ask(conn, settings.filings_path, args.company)
        if not settings.sec_contact_email and any(company.market == "us" for company in companies):
            print("没设 SEC_CONTACT_EMAIL，美股这次不查")
            companies = [company for company in companies if company.market != "us"]
        if args.since:
            companies = [replace(company, since=args.since, quarters=None) for company in companies]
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
