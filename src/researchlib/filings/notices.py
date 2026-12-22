"""到官方披露网站查一家公司发过哪些财报：港股查港交所披露易的业绩公告，A 股查巨潮资讯网的年报、半年报、季报。

只要正文：股息表格、董事会日期、摘要、英文版、H 股的重复件都不要。一期只留一份，后来发的更正版顶掉先发的。
标题按报告期统一写成「腾讯2026年第三季度业绩公告」，公告原来的标题另外记着。

港股业绩公告的标题写法很多（「截至二零二六年九月三十日止三個月及九個月業績公佈」「2026年九月底止季度業績」
「2026年首3季度業績」），先换成简体和阿拉伯数字再认。认不出是哪一期的不要，记进报告里。
"""

from __future__ import annotations

import html
import json
import re
from calendar import monthrange
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlencode, urljoin
from zoneinfo import ZoneInfo

import yaml

from researchlib.filings.text import plain

HKEX = "https://www1.hkexnews.hk"
CNINFO = "https://www.cninfo.com.cn"
CNINFO_FILES = "https://static.cninfo.com.cn/"
HONG_KONG = ZoneInfo("Asia/Hong_Kong")
MARKETS = ("hk", "cn")
# 年报、中报（半年报）、季报。
YEAR, HALF, QUARTER = "FY", "H1", "Q"

# get(地址, 表单) → 回来的字节。表单不是 None 就用 POST。
Get = Callable[[str, dict | None], bytes]


class ListingError(RuntimeError):
    """列表查不到：连不上、回的不是说好的格式。"""


@dataclass(frozen=True)
class Company:
    name: str
    market: str
    code: str
    org: str
    since: date
    year_end: int = 12


@dataclass(frozen=True)
class Notice:
    company: Company
    end: date  # 报告期最后一天
    span: str  # FY、H1、Q
    title: str
    official_title: str
    published_at: datetime
    url: str

    @property
    def external_id(self) -> str:
        return f"{self.company.code}:{self.end.isoformat()}:{self.span}"


@dataclass
class Listing:
    notices: list[Notice] = field(default_factory=list)
    # 分类像财报、却认不出是哪一期的标题。
    unknown: list[str] = field(default_factory=list)


def load_companies(path: Path) -> list[Company]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    default = raw.get("since")
    companies: list[Company] = []
    for item in raw.get("companies") or []:
        company = Company(
            name=str(item["name"]).strip(),
            market=str(item["market"]).strip(),
            code=str(item["code"]).strip(),
            org=str(item["org"]).strip(),
            since=item.get("since") or default,
            year_end=int(item.get("year_end") or 12),
        )
        if company.market not in MARKETS or not isinstance(company.since, date) or not company.org:
            raise ValueError(f"{path} 里 {company.name} 的 market、org 或 since 不对")
        companies.append(company)
    if len({company.code for company in companies}) != len(companies):
        raise ValueError(f"{path} 里有重复的股票代码")
    return companies


# ---- 报告期 ------------------------------------------------------------------------------------

_CN_DIGIT = {"一": 1, "二": 2, "三": 3, "四": 4, "1": 1, "2": 2, "3": 3, "4": 4}
_MONTHS = {name: number for number, name in enumerate("一二三四五六七八九十", 1)} | {"十一": 11, "十二": 12}
_UNTIL = re.compile(r"(\d{4})年(\d{1,2})月(\d{1,2})日止")
_MONTH_END = re.compile(r"(\d{4})年(\d{1,2}|十[一二]?|[一二三四五六七八九])月底止")
_QUARTER = re.compile(r"(\d{4})年(?:第([一二三四1-4])季|([一三])季|(首|首3|首三|前3|前三)季)")
_HALF = re.compile(r"(\d{4})年(?:中期|半年|上半年)")
_FULL = re.compile(r"(\d{4})年?(?:年度|年报|全年|度)")


def _last_day(year: int, month: int) -> date:
    return date(year, month, monthrange(year, month)[1])


def _period_end(text: str) -> date | None:
    """标题里写的报告期最后一天。text 已换成简体和阿拉伯数字、去掉了空白。"""
    if match := _UNTIL.search(text):
        year, month, day = (int(part) for part in match.groups())
        return date(year, month, day) if 1 <= month <= 12 and 1 <= day <= monthrange(year, month)[1] else None
    if match := _MONTH_END.search(text):
        month = _MONTHS.get(match[2]) or (int(match[2]) if match[2].isdigit() else 0)
        return _last_day(int(match[1]), month) if 1 <= month <= 12 else None
    if match := _QUARTER.search(text):
        if match[4]:
            number = 1 if match[4] == "首" else 3
        else:
            number = _CN_DIGIT[match[2] or match[3]]
        return _last_day(int(match[1]), 3 * number)
    if match := _HALF.search(text):
        return date(int(match[1]), 6, 30)
    if match := _FULL.search(text):
        return date(int(match[1]), 12, 31)
    return None


def _label(end: date, span: str, year_end: int, both: bool) -> str:
    """标题里的报告期。both：里面既有单独一个季度的数、又有累计的数，两个都写出来，搜「第二季度」「全年」才都找得到。"""
    if year_end == 12:
        quarter, prefix = f"{end.year}年第{'一二三四'[end.month // 3 - 1]}季度", f"{end.year}年"
        whole = {YEAR: "全年", HALF: "中期"}.get(span) or ("全年" if both else "")
    else:
        # 财年不按日历年走（阿里巴巴 3 月底）：写月份，不写第几季度，免得和日历季度混。
        quarter, prefix = f"截至{end.year}年{end.month}月底的季度", f"截至{end.year}年{end.month}月底的"
        whole = {YEAR: f"{end.year}财年", HALF: "半年"}.get(span) or ""
    if not whole:
        return quarter
    if both:
        return f"{quarter}及{whole}"
    return whole if whole.endswith("财年") else f"{prefix}{whole}"


# ---- 港交所 ------------------------------------------------------------------------------------

_NOT_HK = re.compile(r"董事会(?:会议)?(?:召开)?日期|股息或分派\(公告表格\)|股息或分派（公告表格）")
_CORRECTION = re.compile(r"^(?:[(（]?(?:补充|澄清|更正|修订)[)）]?公告|澄清|更正|补充)")


def hk_period(title: str, category: str) -> tuple[date, str, bool] | None:
    """一条公告是哪一期的业绩：(报告期最后一天, 年度/中期/季度, 单独一个季度的数和累计的数都有)。不是业绩公告返回 None。

    京东、蔚来、携程把年中的业绩公告归在「中期/半年度报告」类下，标题还是「业绩公告」，一样要。
    """
    text = re.sub(r"\s+", "", plain(title))
    kinds = re.sub(r"\s+", "", plain(category))
    if _NOT_HK.search(kinds) or _CORRECTION.search(text) or "综合财务报表" in text:
        return None
    filed_as_report = "业绩公" in text
    if "末期业绩" in kinds or (filed_as_report and "年报" in kinds):
        span = YEAR
    elif "中期业绩" in kinds or (filed_as_report and "半年度报告" in kinds):
        span = HALF
    elif "季度业绩" in kinds:
        span = QUARTER
    else:
        return None
    end = _period_end(text)
    if end is None or end.month % 3:
        return None
    if span == QUARTER:
        both = end.month == 12 and re.search(r"全年|年度|财年", text.replace("季度", "")) is not None
    else:
        both = re.search(r"季度|三个月", text) is not None
    return end, span, both


def _rows(payload: bytes, key: str) -> list[dict]:
    try:
        data = json.loads(payload)
        rows = data.get(key)
        if isinstance(rows, str):
            rows = json.loads(rows)
    except (ValueError, AttributeError) as exc:
        raise ListingError(f"列表回的不是 JSON（{type(exc).__name__}）") from None
    if rows is None:
        return []
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ListingError("列表的格式变了")
    return rows


# 公告及通告里的财务资料（业绩公告在这一类），财务报表（年报、中期报告）。
_HK_CATEGORIES = ({"t1code": 10000, "t2Gcode": 3, "t2code": -2}, {"t1code": 40000, "t2Gcode": -2, "t2code": -2})


def _hk_rows(company: Company, get: Get, today: date) -> list[dict]:
    rows: list[dict] = []
    for category in _HK_CATEGORIES:
        query = {
            "sortDir": 0, "sortByOptions": "DateTime", "category": 0, "market": "SEHK", "stockId": company.org,
            "documentType": -1, "fromDate": company.since.strftime("%Y%m%d"), "toDate": today.strftime("%Y%m%d"),
            "title": "", "searchType": 1, "rowRange": 500, "lang": "ZH", **category,
        }
        rows += _rows(get(f"{HKEX}/search/titleSearchServlet.do?{urlencode(query)}", None), "result")
    return rows


def list_hk(company: Company, get: Get, today: date) -> Listing:
    listing = Listing()
    for row in _hk_rows(company, get, today):
        title = html.unescape(str(row.get("TITLE") or "")).replace("\n", " ").strip()
        category = html.unescape(str(row.get("LONG_TEXT") or ""))
        link = str(row.get("FILE_LINK") or "")
        found = hk_period(title, category)
        if found is None:
            results = re.search("[末中]期業績|季度業績", category) and "召開日期" not in category
            if results and re.search("業績|业绩", title):
                listing.unknown.append(title)
            continue
        try:
            published = datetime.strptime(str(row.get("DATE_TIME")), "%d/%m/%Y %H:%M").replace(tzinfo=HONG_KONG)
        except ValueError:
            raise ListingError("公告时间的写法变了") from None
        if not link.lower().endswith(".pdf"):
            listing.unknown.append(f"{title}（不是 PDF）")
            continue
        end, span, both = found
        listing.notices.append(Notice(
            company, end, span, f"{company.name}{_label(end, span, company.year_end, both)}业绩公告", title,
            published, urljoin(HKEX, link),
        ))
    return _one_per_period(listing)


# ---- 巨潮资讯网 --------------------------------------------------------------------------------

_CN_TITLE = re.compile(
    r"(\d{4})年?(年度|年|度|半年度|半年|中期|第?一季度|第?三季度)报告?(全文|正文)?"
    r"((?:[（(][^（）()]{0,12}(?:更正|更新|修订|修正)[^（）()]{0,6}[)）])?)$"
)
_CN_CATEGORIES = "category_ndbg_szsh;category_bndbg_szsh;category_yjdbg_szsh;category_sjdbg_szsh;"
_PAGE_SIZE = 30
_MAX_PAGES = 10


def cn_period(title: str) -> tuple[date, str, bool] | None:
    """一条公告是哪一期的定期报告：(报告期最后一天, 年报/半年报/季报, 是不是只有正文没有附注)。

    摘要、英文版不算；两地上市的公司把港股那份年报也转发到巨潮（「港股公告：2025年年报」），多半是扫描件，也不算。
    """
    text = re.sub(r"<[^>]+>|\s+", "", title)
    if re.search(r"摘要|英文|English|港股|H股|提示性|审计", text, re.I):
        return None
    match = _CN_TITLE.search(text)
    if match is None:
        return None
    year, kind = int(match[1]), match[2]
    if "半年" in kind or kind == "中期":
        end, span = date(year, 6, 30), HALF
    elif "季度" in kind:
        end, span = _last_day(year, 3 if "一" in kind else 9), QUARTER
    else:
        end, span = date(year, 12, 31), YEAR
    return end, span, match[3] == "正文"


def list_cn(company: Company, get: Get, today: date) -> Listing:
    shanghai = company.code.startswith("6")
    listing = Listing()
    shortened: set[str] = set()
    for page in range(1, _MAX_PAGES + 1):
        payload = get(f"{CNINFO}/new/hisAnnouncement/query", {
            "stock": f"{company.code},{company.org}", "tabName": "fulltext", "pageNum": page, "pageSize": _PAGE_SIZE,
            "column": "sse" if shanghai else "szse", "plate": "sh" if shanghai else "sz", "category": _CN_CATEGORIES,
            "seDate": f"{company.since.isoformat()}~{today.isoformat()}", "isHLtitle": "false",
        })
        rows = _rows(payload, "announcements")
        for row in rows:
            title = html.unescape(re.sub(r"<[^>]+>", "", str(row.get("announcementTitle") or ""))).strip()
            found = cn_period(title)
            if found is None:
                continue
            end, span, body_only = found
            link, stamp = str(row.get("adjunctUrl") or ""), row.get("announcementTime")
            if not link.lower().endswith(".pdf") or not isinstance(stamp, (int, float)):
                listing.unknown.append(f"{title}（不是 PDF 或没有时间）")
                continue
            quarter = "一" if end.month == 3 else "三"
            kind = {YEAR: "年年度报告", HALF: "年半年度报告", QUARTER: f"年第{quarter}季度报告"}
            notice = Notice(
                company, end, span, f"{company.name}{end.year}{kind[span]}", title,
                datetime.fromtimestamp(stamp / 1000, UTC), urljoin(CNINFO_FILES, link),
            )
            if body_only:
                shortened.add(notice.url)
            listing.notices.append(notice)
        if len(rows) < _PAGE_SIZE:
            break
    return _one_per_period(listing, shortened)


def _one_per_period(listing: Listing, shortened: set[str] = frozenset()) -> Listing:
    """一期只留一份：全文优先于「正文」，再取最后发的（更正版比原来的晚）。新的在前。"""
    best: dict[str, Notice] = {}
    for notice in listing.notices:
        kept = best.get(notice.external_id)
        rank = (notice.url not in shortened, notice.published_at)
        if kept is None or rank > (kept.url not in shortened, kept.published_at):
            best[notice.external_id] = notice
    ordered = sorted(best.values(), key=lambda notice: (notice.published_at, notice.span), reverse=True)
    return Listing(ordered, listing.unknown)


def list_notices(company: Company, get: Get, today: date | None = None) -> Listing:
    day = today or (datetime.now(HONG_KONG).date() + timedelta(days=1))
    return list_hk(company, get, day) if company.market == "hk" else list_cn(company, get, day)
