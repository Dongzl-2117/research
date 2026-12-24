"""定期报告以外、公司自己登的官方文件：港股招股书、深市公司的投资者关系活动记录表。去哪里查，一条公告叫什么名字。

两样都写公司怎么做生意，财报里没有或者写得少：招股书讲生意怎么赚钱、行业和对手（``prospectus``）；记录表是管理层回答
投资者的追问，存货为什么涨、现金流为什么降（``relations``）。连不上、格式变了报 ``ListingError``，和财报的列表一样处理。
"""

from __future__ import annotations

import html
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from urllib.parse import urlencode, urljoin
from zoneinfo import ZoneInfo

from researchlib.filings.notices import CNINFO, CNINFO_FILES, HKEX, HONG_KONG, Company, ListingError, _rows

Get = Callable[..., bytes]

PROSPECTUS, RELATIONS = "prospectus", "relations"
SHANGHAI = ZoneInfo("Asia/Shanghai")


@dataclass(frozen=True)
class Paper:
    company: Company
    kind: str
    external_id: str
    title: str
    official_title: str
    published_at: datetime
    url: str


def _clean(text: object) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", str(text or "")))).strip()


# ---- 港股招股书 --------------------------------------------------------------------------------

# 更早的不收：那时候讲的多半是另一门生意（安踏 2007 年的招股书在讲代工和分销）。
EARLIEST = date(2015, 1, 1)
# 上市文件这一类里还有申请表格、供股章程、转成主要上市的公告。
_LISTED = re.compile(r"全球發售|招股章程|以介紹方式.*上市")
_NOT_THE_BOOK = re.compile(r"申請表|補充|供股|公開發售")


def prospectus(company: Company, get: Get, today: date) -> Paper | None:
    """上市那天的招股书。没有的（上市太早、不在港股上市）是 None。"""
    query = {
        "sortDir": 0, "sortByOptions": "DateTime", "category": 0, "market": "SEHK", "stockId": company.org,
        "documentType": -1, "fromDate": EARLIEST.strftime("%Y%m%d"), "toDate": today.strftime("%Y%m%d"),
        "title": "", "searchType": 1, "rowRange": 500, "lang": "ZH", "t1code": 30000, "t2Gcode": -2, "t2code": -2,
    }
    found: list[Paper] = []
    for row in _rows(get(f"{HKEX}/search/titleSearchServlet.do?{urlencode(query)}", None), "result"):
        title, category, link = _clean(row.get("TITLE")), _clean(row.get("LONG_TEXT")), str(row.get("FILE_LINK") or "")
        if not re.search("發售以供認購|介紹", category) or not link.lower().endswith(".pdf"):
            continue
        if not _LISTED.search(title) or _NOT_THE_BOOK.search(title):
            continue
        try:
            at = datetime.strptime(str(row.get("DATE_TIME")), "%d/%m/%Y %H:%M").replace(tzinfo=HONG_KONG)
        except ValueError:
            raise ListingError("公告时间的写法变了") from None
        found.append(Paper(
            company, PROSPECTUS, f"{company.code}:{PROSPECTUS}", f"{company.name}招股书（{at.year}年{at.month}月）",
            title, at, urljoin(HKEX, link)))
    return min(found, key=lambda paper: paper.published_at, default=None)


# ---- 投资者关系活动记录表 ----------------------------------------------------------------------

_PAGE_SIZE = 30
_MAX_PAGES = 20
_HELD = re.compile(r"(20\d\d)\s*[年.\-/]\s*(\d{1,2})\s*[月.\-/]\s*(\d{1,2})|(20\d\d)(\d{2})(\d{2})(?!\d)")
# 同一天有几份：「记录表（二）」「记录表-2」。
_NTH = re.compile(r"(?:[（(]([一二三四五六七八九])[)）]|-(\d))$")
_SLIDES = re.compile(r"PPT|演示|简报|推介材料|文字稿附件", re.I)


def _held(title: str, published: date) -> date:
    """哪天谈的：标题里写了就用它，编号「2026-012」不是日期。写的日子不对（比登出来还晚、早了三个月以上）用登出来那天。"""
    for match in _HELD.finditer(title):
        year, month, day = (int(part) for part in match.groups() if part)
        try:
            said = date(year, month, day)
        except ValueError:
            continue
        if published - timedelta(days=100) <= said <= published:
            return said
    return published


def relations(company: Company, get: Get, today: date, *, since: date | None = None) -> list[Paper]:
    """深市公司登的投资者关系活动记录表，新的在前。沪市的不登在巨潮这一栏。"""
    if not company.code.startswith(("0", "3")):
        return []
    found: list[Paper] = []
    for page in range(1, _MAX_PAGES + 1):
        rows = _rows(get(f"{CNINFO}/new/hisAnnouncement/query", {
            "stock": f"{company.code},{company.org}", "tabName": "relation", "pageNum": page, "pageSize": _PAGE_SIZE,
            "column": "szse", "plate": "", "category": "", "isHLtitle": "false",
            "seDate": f"{(since or company.since).isoformat()}~{today.isoformat()}",
        }), "announcements")
        for row in rows:
            title, link = _clean(row.get("announcementTitle")), str(row.get("adjunctUrl") or "")
            stamp, number = row.get("announcementTime"), str(row.get("announcementId") or "")
            if not link.lower().endswith(".pdf") or not isinstance(stamp, (int, float)) or not number.isdigit():
                continue
            if _SLIDES.search(title):
                continue
            at = datetime.fromtimestamp(stamp / 1000, UTC)
            held, nth = _held(title, at.astimezone(SHANGHAI).date()), _NTH.search(title)
            which = f"，第{nth[1] or '一二三四五六七八九'[int(nth[2]) - 1]}份" if nth and nth[2] != "0" else ""
            found.append(Paper(
                company, RELATIONS, f"{company.code}:{RELATIONS}:{number}",
                f"{company.name}投资者问答（{held.year}年{held.month}月{held.day}日{which}）", title, at,
                urljoin(CNINFO_FILES, link)))
        if len(rows) < _PAGE_SIZE:
            break
    return found
