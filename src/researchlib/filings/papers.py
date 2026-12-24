"""定期报告以外、公司自己登的官方文件：港股招股书、深市公司的投资者关系活动记录表。去哪里查，叫什么名字，用哪个程序转。

    python -m researchlib.filings.papers 原件.pdf 结果.json --paper prospectus --url https://…

两样都写公司怎么做生意，财报里没有或者写得少：招股书讲生意怎么赚钱、行业和对手（``prospectus``）；记录表是管理层回答
投资者的追问，存货为什么涨、现金流为什么降（``relations``）。连不上、格式变了报 ``ListingError``，和财报的列表一样处理。

再收一种，写好怎么查、怎么转，在 ``KINDS`` 里加一条：查新的、下载、入库、程序改了重转，``disclosures`` 都照这张表做。
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlencode, urljoin
from zoneinfo import ZoneInfo

from researchlib.filings import NotWanted, convert, prospectus, relations
from researchlib.filings.notices import CNINFO, CNINFO_FILES, HKEX, HONG_KONG, Company, ListingError, _rows

Get = Callable[..., bytes]

PROSPECTUS, RELATIONS = "prospectus", "relations"
SHANGHAI = ZoneInfo("Asia/Shanghai")


@dataclass(frozen=True)
class Paper:
    """官方网站上登着的一份。title 是我们起的，里面有公司名和日期；official_title 是原来的。"""

    company: Company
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


def find_prospectus(company: Company, get: Get, today: date) -> list[Paper]:
    """上市那天的招股书，就一份。上市太早的没有。"""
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
            company, f"{company.code}:{PROSPECTUS}", f"{company.name}招股书（{at.year}年{at.month}月）",
            title, at, urljoin(HKEX, link)))
    return sorted(found, key=lambda paper: paper.published_at)[:1]


# ---- 投资者关系活动记录表 ----------------------------------------------------------------------

# 再早的不收：两三年前的一问一答，说的多半是已经过去的事。
TALKED_SINCE = date(2024, 1, 1)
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


def find_relations(company: Company, get: Get, today: date) -> list[Paper]:
    """登在巨潮的投资者关系活动记录表，新的在前。"""
    found: list[Paper] = []
    for page in range(1, _MAX_PAGES + 1):
        rows = _rows(get(f"{CNINFO}/new/hisAnnouncement/query", {
            "stock": f"{company.code},{company.org}", "tabName": "relation", "pageNum": page, "pageSize": _PAGE_SIZE,
            "column": "szse", "plate": "", "category": "", "isHLtitle": "false",
            "seDate": f"{TALKED_SINCE.isoformat()}~{today.isoformat()}",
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
                company, f"{company.code}:{RELATIONS}:{number}",
                f"{company.name}投资者问答（{held.year}年{held.month}月{held.day}日{which}）", title, at,
                urljoin(CNINFO_FILES, link)))
        if len(rows) < _PAGE_SIZE:
            break
    return found


# ---- 收哪几种 ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Kind:
    """一种文件。version 是它的转换程序的版本：改了加一，库里这一种的当晚自己重转，别的不动。"""

    name: str
    version: int
    covers: Callable[[Company], bool]
    find: Callable[[Company, Get, date], list[Paper]]  # 官方网站上登着哪几份
    convert: Callable[[str, str], tuple[str, int]]  # 原件、它的网址 → 正文、原件几页。不是这一种的抛 NotWanted
    lead: Callable[[str], str]  # 正文 → 文章列表里摆的那一句
    once: bool = False  # 一家只有一份，收过就不再查


KINDS = {kind.name: kind for kind in (
    Kind(PROSPECTUS, 1, lambda company: company.market == "hk", find_prospectus,
         prospectus.convert, prospectus.lead, once=True),
    # 沪市的不登在巨潮这一栏。
    Kind(RELATIONS, 1, lambda company: company.market == "cn" and company.code.startswith(("0", "3")), find_relations,
         relations.convert, relations.lead),
)}


@dataclass(frozen=True)
class Text:
    """转好的一份。"""

    body_md: str
    pages: int
    lead: str


def run(kind: Kind, payload: bytes, url: str) -> Text:
    """另开一个进程转，坏文件只坏这一份。转不出来抛 ``ConvertError``，不是这一种文件抛 ``NotWanted``。"""
    done = convert.isolated("researchlib.filings.papers", payload, ["--paper", kind.name, "--url", url])
    if done["refused"]:
        raise NotWanted(done["refused"])
    return Text(done["body_md"], done["pages"], done["lead"])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="一份招股书、投资者关系记录表转成文章的 Markdown")
    parser.add_argument("source", type=Path)
    parser.add_argument("target", type=Path)
    parser.add_argument("--paper", choices=sorted(KINDS), required=True)
    parser.add_argument("--url", default="")
    args = parser.parse_args(argv)
    kind = KINDS[args.paper]
    try:
        body, pages = kind.convert(str(args.source), args.url)
        done = {"body_md": body, "pages": pages, "lead": kind.lead(body), "refused": ""}
    except NotWanted as exc:
        done = {"refused": str(exc)}
    args.target.write_text(json.dumps(done, ensure_ascii=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
