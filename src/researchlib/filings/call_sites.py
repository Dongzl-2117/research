"""业绩电话会、管理层访谈的逐字稿登在哪：各家公司自己的投资者关系网站。

美国证监会不要求交逐字稿，哪家登、登在哪一栏全看公司。登的十几家用的建站平台就几种，每种一个取法，``SITES`` 写着哪家用
哪一种。没登的（亚马逊、开市客、英特尔，港股的大多数）和不让程序取的（台积电、特斯拉、拼多多，一律 403）不在里面，也不
绕过去。再加一家：看它是哪一种平台，在 ``SITES`` 里加一行。

连不上、格式变了报 ``ListingError``，和财报的列表一样处理。
"""

from __future__ import annotations

import calendar
import html
import json
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from urllib.parse import urlencode, urljoin

from researchlib.filings.notices import Company, ListingError

Get = Callable[..., bytes]

# 再早的不收：两年前说的，后来怎么样财报里都有了。
SINCE = date(2025, 1, 1)
# 季度结束以后少说这么多天才开电话会。最快的是奈飞，过了 15 天。
SETTLED = timedelta(days=10)


@dataclass(frozen=True)
class Posted:
    """登着的一份。end 是业绩电话会讲的那个季度的最后一天，访谈是 None；held 是哪天谈的，列表上没写的是 None。"""

    title: str
    url: str
    key: str  # 网站上的编号，访谈用它认
    end: date | None = None
    held: date | None = None


def quarter_end(year_end: int, fiscal: int, quarter: int) -> date:
    """「2027 财年第三季度」的最后一天。year_end 是财年结束的那个月。"""
    months = fiscal * 12 + year_end - 1 - 3 * (4 - quarter)
    year, month = divmod(months, 12)
    return date(year, month + 1, calendar.monthrange(year, month + 1)[1])


def quarter_before(year_end: int, held: date) -> date:
    """这天开的电话会讲的是哪个季度：到这天已经结束了 SETTLED 的最近一个。"""
    return max(end for fiscal in (held.year - 1, held.year, held.year + 1) for quarter in (1, 2, 3, 4)
               if (end := quarter_end(year_end, fiscal, quarter)) <= held - SETTLED)


def _json(payload: bytes) -> dict:
    try:
        data = json.loads(payload)
    except ValueError as exc:
        raise ListingError(f"列表回的不是 JSON（{type(exc).__name__}）") from None
    if not isinstance(data, dict):
        raise ListingError("列表的格式变了")
    return data


# ---- 四种平台 ----------------------------------------------------------------------------------

_TRANSCRIPT = re.compile(r"transcript", re.I)
# 会后又单给卖方、买方分析师开的一场，问的多半是怎么填模型。
_FOLLOW_UP = re.compile(r"follow.?up|buy.?side", re.I)
_EARNINGS = re.compile(r"\bearnings (?:conference )?call\b|\bearnings (?:results|interview|webcast)\b", re.I)
# 股东大会念的是表决事项。投资者日一开半天，讲稿和问答交错着好几场，还拆不开。
_NOT_A_TALK = re.compile(r"annual (?:general )?meeting|(?:stock|share)holders|investor day|investor presentation", re.I)


_LINKED = re.compile(r'href="([^"]+\.pdf)"', re.I)


def _events(site: str, company: Company, get: Get) -> Iterator[Posted]:
    """Q4 的活动列表：业绩电话会和投行大会都在里面，逐字稿在附件里，早些的只在介绍里放了链接。"""
    query = {
        "LanguageId": 1, "eventSelection": 3, "eventDateFilter": 3, "includeFinancialReports": "true",
        "includePresentations": "true", "includePressReleases": "false", "sortOperator": 1, "pageSize": -1,
        "pageNumber": 0, "tagList": "", "includeTags": "true", "year": -1, "excludeSelection": 1,
    }
    for row in _json(get(f"{site}/feed/Event.svc/GetEventList?{urlencode(query)}", None))["GetEventListResult"]:
        held = datetime.strptime(str(row["StartDate"])[:10], "%m/%d/%Y").date()
        title = " ".join(str(row["Title"] or "").split())
        files = [(str(one.get("Title") or ""), str(one.get("Url") or "")) for one in row.get("Attachments") or []]
        files += [("", url) for url in _LINKED.findall(html.unescape(str(row.get("Body") or "")))]
        url = next((url for name, url in files
                    if _TRANSCRIPT.search(f"{name} {url}") and not _FOLLOW_UP.search(f"{name} {url}")), "")
        if not url:
            continue
        if _EARNINGS.search(title):
            yield Posted(title, url, str(row["EventId"]), quarter_before(company.year_end, held), held)
        elif not _NOT_A_TALK.search(title):
            yield Posted(title, url, str(row["EventId"]), None, held)


_QUARTERS = {"First Quarter": 1, "Second Quarter": 2, "Third Quarter": 3, "Fourth Quarter": 4}


def _reports(site: str, company: Company, get: Get) -> Iterator[Posted]:
    """Q4 的财报列表：活动那一栏没挂逐字稿的（英伟达）在这里。它写的日期不对，只用财年和季度。"""
    query = {"LanguageId": 1, "year": -1, "excludeSelection": 1, "reportSubTypeList[]": [*_QUARTERS, "Annual Report"]}
    rows = _json(get(f"{site}/feed/FinancialReport.svc/GetFinancialReportList?{urlencode(query, doseq=True)}", None))
    for row in rows["GetFinancialReportListResult"]:
        for one in row["Documents"] or []:
            name, url = str(one.get("DocumentTitle") or ""), str(one.get("DocumentPath") or "")
            if row["ReportSubType"] in _QUARTERS and _TRANSCRIPT.search(name) and not _FOLLOW_UP.search(name):
                quarter = _QUARTERS[row["ReportSubType"]]
                end = quarter_end(company.year_end, int(row["ReportYear"]), quarter)
                yield Posted(f"Q{quarter} {row['ReportYear']} Earnings Call", url, "", end)


_ROW = re.compile(r"\b(?:Q([1-4])|FY) (20\d\d)\b|href=\"([^\"]*transcript[^\"]*)\"", re.I)


def _results_page(site: str, company: Company, get: Get) -> Iterator[Posted]:
    """Equisolve 的财报页：一季一行，前面写着「Q3 2027」，第四季度那一行写「FY 2026」，后面是这一季的几个附件。"""
    page = get(f"{site}/financial-information/financial-results", None).decode("utf-8", "replace")
    quarter, seen = None, set()
    for match in _ROW.finditer(page):
        if match[2]:
            quarter = int(match[1] or 4), int(match[2])
            continue
        url = urljoin(site, html.unescape(match[3]))
        if quarter is None or quarter in seen or not url.lower().endswith(".pdf") or _FOLLOW_UP.search(url):
            continue
        seen.add(quarter)
        yield Posted(f"Q{quarter[0]} {quarter[1]} Earnings Call", url, "",
                     quarter_end(company.year_end, quarter[1], quarter[0]))
    if not seen:
        raise ListingError("页面上找不到逐字稿的链接")


_ALIBABA_ROWS = re.compile(r'"QuarterlyData":(?=\[)')


def _alibaba(site: str, company: Company, get: Get) -> Iterator[Posted]:
    """阿里巴巴自己的网站：页面里带着一段 JSON。"""
    page = get(site, None).decode("utf-8", "replace")
    found = _ALIBABA_ROWS.search(page)
    if found is None:
        raise ListingError("页面的格式变了")
    for row in json.JSONDecoder().raw_decode(page, found.end())[0]:
        if url := str((row.get("urls") or {}).get("transcriptUrl") or ""):
            held = datetime.strptime(row["eventDateLocal"], "%B %d, %Y").date()
            yield Posted(str(row["documentTitle"]), url, "", quarter_before(company.year_end, held), held)


SITES: dict[str, tuple[Callable[[str, Company, Get], Iterator[Posted]], str]] = {
    "GOOGL": (_events, "https://abc.xyz"),
    "META": (_events, "https://investor.atmeta.com"),
    "QCOM": (_events, "https://investor.qualcomm.com"),
    "SBUX": (_events, "https://investor.starbucks.com"),
    "DIS": (_events, "https://investors.thewaltdisneycompany.com"),
    "NFLX": (_events, "https://ir.netflix.net"),
    "NVDA": (_reports, "https://investor.nvidia.com"),
    "NKE": (_results_page, "https://investors.nike.com"),
    "KO": (_results_page, "https://investors.coca-colacompany.com"),
    "WMT": (_results_page, "https://stock.walmart.com"),
    "AMD": (_results_page, "https://ir.amd.com"),
    "09988": (_alibaba, "https://www.alibabagroup.com/en-US/ir-financial-reports-quarterly-results"),
}


def listed(company: Company, get: Get, today: date) -> list[Posted]:
    """这家登着的逐字稿，SINCE 以后的，新的在前。"""
    platform, site = SITES[company.code]
    try:
        found = [one for one in platform(site, company, get) if SINCE <= (one.held or one.end) <= today]
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise ListingError(f"列表的格式变了（{type(exc).__name__}）") from None
    return sorted(found, key=lambda one: one.held or one.end, reverse=True)
