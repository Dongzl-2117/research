"""到官方披露网站查一家公司发过哪些财报：港股查港交所披露易的业绩公告，A 股查巨潮资讯网的年报、半年报、季报，
美股查美国证监会的 10-K、10-Q，外国公司的 20-F 和附在 6-K 里的业绩新闻稿。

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
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from itertools import product
from pathlib import Path
from typing import NamedTuple
from urllib.parse import urlencode, urljoin
from zoneinfo import ZoneInfo

import yaml

from researchlib.filings.text import plain

HKEX = "https://www1.hkexnews.hk"
CNINFO = "https://www.cninfo.com.cn"
CNINFO_FILES = "https://static.cninfo.com.cn/"
SEC_DIRECTORY = "https://data.sec.gov/submissions/"
SEC_FILES = "https://www.sec.gov/Archives/edgar/data/"
HONG_KONG = ZoneInfo("Asia/Hong_Kong")
MARKETS = ("hk", "cn", "us")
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
    since: date  # 年报收哪天以后的
    year_end: int = 12
    release: str = ""  # 外国公司没有 10-Q，哪些 6-K 是业绩新闻稿：主文件名字的正则，或者 OPEN
    quarters: date | None = None  # 中报、季报收哪天以后的，不写和年报一样
    before: str = ""  # 换过股票代码的港股：原来那个代码的 stockId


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

    @property
    def whole(self) -> bool:
        """业绩公告和 A 股季报只讲经营和财务，全留。年报、半年报、美股的 10-K 和 10-Q 只挑几章。"""
        if self.company.market == "us":
            return self.official_title == RELEASE
        return self.company.market == "hk" or self.span == QUARTER

    @property
    def index(self) -> str:
        """6-K 主文件只有一页封面，业绩新闻稿是附件：列着附件的那一页。别的是空的。"""
        return self.folder_page if self.official_title == RELEASE else ""

    @property
    def folder_page(self) -> str:
        """美股一份文件的目录页，列着正文和每一个附件。"""
        folder = self.url.rpartition("/")[0]
        number = folder.rpartition("/")[2]
        return f"{folder}/{number[:10]}-{number[10:12]}-{number[12:]}-index.htm"


@dataclass
class Listing:
    notices: list[Notice] = field(default_factory=list)
    # 分类像财报、却认不出是哪一期的标题。
    unknown: list[str] = field(default_factory=list)


class Since(NamedTuple):
    """收哪天以后公告的：年报，中报和季报。"""

    years: date
    quarters: date


def load_since(path: Path) -> Since:
    """没单独写的公司从哪天起。"""
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return Since(raw["since"], raw.get("quarters_since") or raw["since"])


def load_companies(path: Path) -> list[Company]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    companies: list[Company] = []
    for item in raw.get("companies") or []:
        company = Company(
            name=str(item["name"]).strip(),
            market=str(item["market"]).strip(),
            code=str(item["code"]).strip(),
            org=str(item["org"]).strip(),
            since=item.get("since") or raw.get("since"),
            year_end=int(item.get("year_end") or 12),
            release=str(item.get("release") or ""),
            quarters=item.get("quarters_since") or raw.get("quarters_since"),
            before=str(item.get("org_before") or ""),
        )
        if company.market not in MARKETS or not isinstance(company.since, date) or not company.org or (
                company.quarters and company.quarters < company.since):
            raise ValueError(f"{path} 里 {company.name} 的 market、org、since 或 quarters_since 不对")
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


# 「二零二六/二七年財政年度中期業績」（联想）、「2025/26年度全年業績」（新鸿基地产）：财年跨两个日历年，没写截至哪天。
_TWO_YEARS = re.compile(r"(20\d\d)/(?:20)?(?:\d\d|[〇零一二三四五六七八九]{2})年?(?:财政|财务)?年?度")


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
    if year_end == 12 and end.month % 3 == 0:
        quarter, prefix = f"{end.year}年第{'一二三四'[end.month // 3 - 1]}季度", f"{end.year}年"
        whole = {YEAR: "全年", HALF: "中期"}.get(span) or ("全年" if both else "")
    else:
        # 财年不按日历年走（阿里巴巴 3 月底，新东方 5 月底）：写月份，不写第几季度，免得和日历季度混。
        quarter, prefix = f"截至{end.year}年{end.month}月底的季度", f"截至{end.year}年{end.month}月底的"
        whole = {YEAR: f"{end.year}财年", HALF: "半年"}.get(span) or ""
    if not whole:
        return quarter
    if both:
        return f"{quarter}及{whole}"
    return whole if whole.endswith("财年") else f"{prefix}{whole}"


# ---- 港交所 ------------------------------------------------------------------------------------

_NOT_HK = re.compile(r"董事会(?:会议)?(?:召开)?日期|股息或分派\(公告表格\)|股息或分派（公告表格）")
# 「有关2025年年报之补充公告」「截至……止年度的年报 之补充资料」（吉利）。
# 「中期业绩公告及授出奖励之补充公告」（泡泡玛特）本身就是业绩公告，留着。
_CORRECTION = re.compile(
    r"^(?:[(（]?(?:补充|澄清|更正|修订)[)）]?公告|澄清|更正|补充)"
    r"|(?:^(?:有关|关于|就).*|业绩公[告布](?:之|的)?)(?:补充|澄清|更正)公告$"
    r"|(?:年报|年度报告|业绩公[告布]) ?(?:之|的)? ?补充(?:资料|信息)$")


_SPAN_SAID = re.compile(r"(中期业绩|六个月)|全年|止年|年度业绩|末期业绩")


def _last_quarter(text: str, published: date) -> date | None:
    """标题只写着跨两年的财年：讲的是发布前最近结束的那一季。业绩最快半个月、最晚三个月发出来。"""
    match = _TWO_YEARS.search(text)
    if match is None:
        return None
    end = (published - timedelta(days=15)).replace(day=1) - timedelta(days=1)
    while end.month % 3:
        end = end.replace(day=1) - timedelta(days=1)
    return end if end.year - int(match[1]) in (0, 1) else None


def hk_period(title: str, category: str, published: date) -> tuple[date, str, bool] | None:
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
    said = _SPAN_SAID.search(text)
    if span == YEAR and said and said[1]:
        span = HALF  # 类别是公司自己选的，有把中期选成末期的（毛戈平）：标题先说的是六个月，照标题
    end = _period_end(text) or _last_quarter(text, published)
    if end is None:
        return None
    if span == QUARTER:
        rest = _TWO_YEARS.sub("", text).replace("季度", "")
        both = end.month == 12 and re.search(r"全年|年度|财年", rest) is not None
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
    """category：0 是还在交易的代码，1 是已经摘掉的。有赞 2026 年从创业板转到主板，以前的公告都挂在旧代码下。"""
    rows: list[dict] = []
    codes = [(company.org, 0)] + [(company.before, 1)] * bool(company.before)
    for (stock, gone), category in product(codes, _HK_CATEGORIES):
        query = {
            "sortDir": 0, "sortByOptions": "DateTime", "category": gone, "market": "SEHK", "stockId": stock,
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
        if category.startswith("(取消"):  # 「(取消 - 標題已被取代及更換)」，换过的那条另列着
            continue
        try:
            published = datetime.strptime(str(row.get("DATE_TIME")), "%d/%m/%Y %H:%M").replace(tzinfo=HONG_KONG)
        except ValueError:
            raise ListingError("公告时间的写法变了") from None
        found = hk_period(title, category, published.date())
        if found is None:
            results = re.search("[末中]期業績|季度業績", category) and "召開日期" not in category
            if results and re.search("業績|业绩", title):
                listing.unknown.append(title)
            continue
        if not link.lower().endswith(".pdf"):
            listing.unknown.append(f"{title}（不是 PDF）")
            continue
        end, span, both = found
        listing.notices.append(Notice(
            company, end, span, _titled(company, f"{_label(end, span, company.year_end, both)}业绩公告"), title,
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
                company, end, span, _titled(company, f"{end.year}{kind[span]}"), title,
                datetime.fromtimestamp(stamp / 1000, UTC), urljoin(CNINFO_FILES, link),
            )
            if body_only:
                shortened.add(notice.url)
            listing.notices.append(notice)
        if len(rows) < _PAGE_SIZE:
            break
    return _one_per_period(listing, shortened)


# ---- 美国证监会 --------------------------------------------------------------------------------

_SEC_FORMS = {"10-K": YEAR, "20-F": YEAR, "10-Q": QUARTER}
# 外国公司没有 10-Q，季度业绩是 6-K 里附的一份新闻稿。带报表的都在这个大小以上，董事会决议、每月营收这类都小得多。
RELEASE = "6-K"
_RELEASE_BYTES = 150_000
# 一季的业绩，多久以内发的。年底那一季的最晚，跟着年报走。
RELEASE_WITHIN = timedelta(days=130)
# Company.release 写着这个的：文件名看不出哪份是业绩，要打开看（crawl.newest_release）。问库里问到才添的公司都是。
# 这么大以上的才打开：携程的业绩新闻稿只有 118 KB。
OPEN = "打开看"
_OPEN_BYTES = 60_000
_ORDINAL = {"first": 1, "second": 2, "third": 3, "fourth": 4}
# 「Third Quarter 2026」「Fourth Quarter and Fiscal Year 2025」「third quarter ended September 30, 2026」「2026
# third-quarter」「Q3 2026」「3Q26」。
_RELEASE_PERIOD = re.compile(
    r"\b(?:(first|second|third|fourth)[\s-]+quarter(?:\s+(?:and|of|fiscal|full|year)\b){0,4}"
    r"(?:\s+ended\s+[A-Z][a-z]+\s+\d{1,2})?\s*,?\s*(20\d\d)"
    r"|(20\d\d)\s+(first|second|third|fourth)[\s-]+quarter"
    r"|Q([1-4])\s*,?\s*(20\d\d)|([1-4])Q\s?[’']?(\d\d)\b)", re.I)
# 「the Second Fiscal Quarter Ended August 31, 2026」「three and nine-month periods ended 30 September 2026」。
# 英国公司每份 6-K 的封面上都写着「for the period ended …」，不算。
_ENDED = re.compile(
    r"\b(?:quarter|half[\s-]year|months?(?:\s+periods?)?)\s+ended\s+(?:([A-Z][a-z]{2,8})\s+(\d{1,2})|(\d{1,2})\s+([A-Z][a-z]{2,8}))"
    r"\s*,?\s*(20\d\d)", re.I)
_ENGLISH_MONTHS = {name: number for number, name in enumerate(
    "january february march april may june july august september october november december".split(), 1)}
_EXHIBIT = re.compile(r"<tr\b[^>]*>(.*?)</tr>", re.I | re.S)
_PAGE_LINK = re.compile(r"href=[\"']([^\"']+\.html?)[\"']", re.I)


def nominal(end: date) -> tuple[int, int]:
    """财季按周算的公司，最后一天落在下个月头几天（可口可乐 10 月 2 日），算上个月的。"""
    day = end - timedelta(days=7) if end.day <= 7 else end
    return day.year, day.month


def us_label(end: date, span: str, year_end: int, kind: str = "报告", said: int = 0) -> str:
    """标题里的报告期。财年不按日历年走的（苹果 9 月底），照公司自己的叫法写财年第几季度，后面注明到哪个月。

    said 是文件里写的「这是哪个财年」。年初结束的财年叫法有两种：沃尔玛 2026 年 1 月结束的叫 2026 财年，塔吉特叫 2025。
    """
    year, month = nominal(end)
    if year_end == 12:
        return f"{year}年{'年度' if span == YEAR else f'第{_CN_NUMBER[(month - 1) // 3]}季度'}{kind}"
    fiscal = year + (month > year_end)
    if said == fiscal - 1 and year_end <= 5:
        fiscal = said
    quarter = _CN_NUMBER[(month - year_end - 1) % 12 // 3]
    return f"{fiscal}财年{'年度' if span == YEAR else f'第{quarter}季度'}{kind}（截至{year}年{month}月）"


_CN_NUMBER = "一二三四"


def _sec_page(payload: bytes) -> dict:
    try:
        data = json.loads(payload)
    except ValueError as exc:
        raise ListingError(f"列表回的不是 JSON（{type(exc).__name__}）") from None
    if not isinstance(data, dict):
        raise ListingError("列表的格式变了")
    return data


def _sec_rows(company: Company, get: Get) -> list[dict]:
    """公开目录里 since 以后的每一份文件，新的在前。近一年的在第一页，更早的另外分页。"""
    since = company.since.isoformat()
    filings = _sec_page(get(f"{SEC_DIRECTORY}CIK{int(company.org):010d}.json", None)).get("filings") or {}
    try:
        pages = [filings["recent"]]
        for older in filings.get("files") or []:
            if older["filingTo"] >= since:
                pages.append(_sec_page(get(SEC_DIRECTORY + older["name"], None)))
        return [
            {name: values[at] for name, values in page.items()}
            for page in pages for at in range(len(page["form"])) if page["filingDate"][at] >= since
        ]
    except (KeyError, IndexError, TypeError, AttributeError):
        raise ListingError("列表的格式变了") from None


def list_us(company: Company, get: Get, today: date) -> Listing:
    """更正版（10-K/A）多半只补董事薪酬、附件，不收。"""
    listing = Listing()
    rows = [row for row in _sec_rows(company, get) if row["filingDate"] <= today.isoformat()]
    for row in rows:
        name, form = row["primaryDocument"], row["form"]
        if form in _SEC_FORMS:
            end, span = date.fromisoformat(row["reportDate"]), _SEC_FORMS[form]
            title = us_label(end, span, company.year_end)
        elif (form == RELEASE and company.release not in {"", OPEN} and row["size"] >= _RELEASE_BYTES
              and re.search(company.release, name)):
            listing.notices.append(_release(company, row, _release_end(row, company.year_end)))
            continue
        else:
            continue
        if not name.lower().endswith((".htm", ".html")):
            listing.unknown.append(f"{form} {row['reportDate']}（不是网页）")
            continue
        listing.notices.append(Notice(
            company, end, span, _titled(company, title), form, datetime.fromisoformat(row["acceptanceDateTime"]),
            f"{_sec_folder(company, row)}/{name}",
        ))
    return _one_per_period(listing)


def _release(company: Company, row: dict, end: date) -> Notice:
    return dated(Notice(
        company, end, QUARTER, "", RELEASE, datetime.fromisoformat(row["acceptanceDateTime"]),
        f"{_sec_folder(company, row)}/{row['primaryDocument']}",
    ), end)


def dated(notice: Notice, end: date) -> Notice:
    """这份新闻稿讲的是截至 end 的那一季。"""
    company = notice.company
    label = _label(end, QUARTER, company.year_end, end.month == company.year_end)
    return replace(notice, end=end, title=_titled(company, f"{label}业绩公告"))


def release_candidates(company: Company, get: Get, today: date) -> list[Notice]:
    """近四个月够大的 6-K，新的在前。哪份是业绩、讲的是哪一季，打开才知道。"""
    rows = [row for row in _sec_rows(replace(company, since=max(company.since, today - RELEASE_WITHIN)), get)
            if row["form"] == RELEASE and row["size"] >= _OPEN_BYTES
            and row["primaryDocument"].lower().endswith((".htm", ".html"))]
    found = [_release(company, row, _release_end(row, company.year_end)) for row in rows]
    return sorted(found, key=lambda notice: notice.published_at, reverse=True)


def _titled(company: Company, label: str) -> str:
    """「Meta 2026年…」：英文名字后面空一格，不然认公司时当成一个更长的词，挂不到公司页上。"""
    return f"{company.name}{' ' if company.name[-1].isascii() else ''}{label}"


def as_said(notice: Notice, fiscal: int) -> Notice:
    """美股的标题按文件里写的财年改。没写的、按日历年走的不动。"""
    if not fiscal or notice.company.market != "us" or notice.official_title not in _SEC_FORMS:
        return notice
    label = us_label(notice.end, notice.span, notice.company.year_end, said=fiscal)
    return replace(notice, title=_titled(notice.company, label))


def _says_quarter_end(row: dict) -> bool:
    """目录里写的是季末那天，早于发布日。写的就是发布日的看不出讲的是哪一季。"""
    return (date.fromisoformat(row["filingDate"]) - date.fromisoformat(row["reportDate"])).days >= 10


def _release_end(row: dict, year_end: int = 12) -> date:
    """这份新闻稿讲的是哪一季。目录里写着季末的用它（台积电），写的是发布日的（拼多多）取发布前最近的一个季末。"""
    if _says_quarter_end(row):
        return _last_day(*nominal(date.fromisoformat(row["reportDate"])))
    end = date.fromisoformat(row["filingDate"]) - timedelta(days=10)
    end = end.replace(day=1) - timedelta(days=1)  # 上个月的最后一天
    while (end.month - year_end) % 3:
        end = end.replace(day=1) - timedelta(days=1)
    return end


_NOT_TEXT = re.compile(
    r"<(?:title|style|script|ix:header)\b.*?</(?:title|style|script|ix:header)\s*>|<[^>]*+>", re.I | re.S)
_RESULTS = re.compile(
    r"\b(?:announces?|reports?|releases?)\b.{0,120}?\b(?:results|earnings|net income|net sales|revenues?)\b", re.I)


def release_head(payload: bytes) -> tuple[date | None, bool]:
    """不用转整份，只看开头：写的是哪一季的业绩，题目是不是「某某公布第三季度业绩」。"""
    page = payload[:600_000].decode("utf-8", "replace")
    said = " ".join(html.unescape(_NOT_TEXT.sub(" ", page[max(page.lower().find("<body"), 0):])).split())
    return release_period(said[:4000]), _RESULTS.search(said[:1500]) is not None


def release_period(text: str) -> date | None:
    """新闻稿开头写的是哪一季的业绩：「PDD Holdings Announces Third Quarter 2026 Unaudited Financial Results」。
    写着截至哪天的照那天算，几个日期取最晚的（表里去年同期常排在前面）；只写「第几季度」的按日历年算。
    都没写的不是业绩新闻稿。"""
    ends = [nominal(date(int(said[5]), month, min(int(said[2] or said[3]), 28)))
            for said in _ENDED.finditer(text) if (month := _ENGLISH_MONTHS.get((said[1] or said[4]).lower()))]
    if ends:
        return _last_day(*max(ends))
    match = _RELEASE_PERIOD.search(text)
    if match is None:
        return None
    name, digit = match[1] or match[4], match[5] or match[7]
    year = match[2] or match[3] or match[6] or f"20{match[8]}"
    return _last_day(int(year), 3 * (_ORDINAL[name.lower()] if name else int(digit)))


_BARE_BYTES = 20_000


class Exhibit(NamedTuple):
    """一个附件：第几号（99.1）、多大、地址。"""

    number: str
    size: int
    url: str


def exhibits(index: bytes, base: str, kind: int = 99) -> list[Exhibit]:
    """列附件的那一页里，写成网页的附件 99（kind 是别的号就是那一号），按编号先后。"""
    rows = [(row, link) for row in _EXHIBIT.findall(index.decode("utf-8", "replace"))
            if (link := _PAGE_LINK.search(row))]
    if not rows:
        raise ListingError("列附件的那一页格式变了")
    found = []
    for row, link in rows:
        cells = [html.unescape(re.sub(r"<[^>]+>", " ", cell)).strip()
                 for cell in re.findall(r"<td\b[^>]*>(.*?)</td>", row, re.I | re.S)]
        number = next((cell[3:] for cell in cells if re.fullmatch(rf"EX-{kind}(?:\.\d+)?", cell, re.I)), "")
        if number:
            found.append(Exhibit(number, int(cells[-1]) if cells[-1].isdigit() else 0,
                                 urljoin(base, html.unescape(link[1]).replace("/ix?doc=", ""))))
    return found


def exhibit(index: bytes, base: str) -> str:
    """附件 99.1（业绩新闻稿）的地址。没有这个附件是空的：Spotify 的季报就写在主文件里。
    99.1 只有几句话的，报告在别的附件里（壳牌），取最大的那个。"""
    found = exhibits(index, base)
    first = next((one for one in found if re.fullmatch(r"99(?:\.0?1)?", one.number)), None)
    if first is None or first.size >= _BARE_BYTES or not first.size:
        return first.url if first else ""
    return max(found, key=lambda one: (one.size, one.url)).url


def _sec_folder(company: Company, row: dict) -> str:
    return f"{SEC_FILES}{int(company.org)}/{row['accessionNumber'].replace('-', '')}"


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
    found = {"hk": list_hk, "cn": list_cn, "us": list_us}[company.market](company, get, day)
    if company.quarters:
        # 全年的数只写在「第四季度及全年业绩公告」里的（网易），那份跟着年报收。
        years = {notice.end for notice in found.notices if notice.span == YEAR}
        found.notices = [notice for notice in found.notices if notice.span == YEAR
                         or ("全年" in notice.title and notice.end not in years)
                         or notice.published_at.astimezone(HONG_KONG).date() >= company.quarters]
    return found
