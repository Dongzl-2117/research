"""定期报告以外、公司自己登的官方文件：港股年报里讲生意的几章、港股招股书、港股和 A 股公司在两份财报中间登的公告、深市
公司的投资者关系活动记录表、美股公司的逐字稿和 8-K。去哪里查，叫什么名字，用哪个程序转。

    python -m researchlib.filings.papers 原件.pdf 结果.json --paper prospectus --url https://…

几样都写公司怎么做生意、出了什么事，财报里没有或者写得少：港股的财报收的是业绩公告，业务、竞争、战略、风险整章写在后来
发的年报里（``annual``），现金流量表也只登在年报里的，单取那一两页（``cash``）；招股书讲生意怎么赚钱、行业和对手（``prospectus``）；公告是季度的销售、盈利预告、买卖公司、给子
公司融资、回购、换一把手、被查被罚（港股 ``updates``，A 股 ``updates_cn``，美股 ``updates_us``）；记录表是管理层回答投
资者的追问，存货为什么涨、现金流为什么降（``relations``）；逐字稿是管理层在业绩电话会（``call``）、投行大会上（``talk``）
当场答的，登在公司自己的网站（``call_sites``）。连不上、格式变了报 ``ListingError``，和财报的列表一样处理。

再收一种，写好怎么查、怎么转，在 ``KINDS`` 里加一条：查新的、下载、入库、程序改了重转，``disclosures`` 都照这张表做。
"""

from __future__ import annotations

import argparse
import calendar
import html
import json
import re
import sys
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import NamedTuple
from urllib.parse import urlencode, urljoin
from zoneinfo import ZoneInfo

from researchlib.filings import (
    CASH_BOOK,
    FORMAT,
    NotWanted,
    annual,
    call_sites,
    calls,
    cash_book,
    convert,
    prospectus,
    relations,
    updates,
    updates_cn,
    updates_us,
)
from researchlib.filings.notices import (
    CNINFO,
    CNINFO_FILES,
    HKEX,
    HONG_KONG,
    QUARTER,
    Company,
    ListingError,
    _rows,
    _sec_folder,
    _sec_rows,
    _titled,
    exhibits,
    us_label,
)

Get = Callable[..., bytes]

ANNUAL, PROSPECTUS, RELATIONS, CALL, TALK = "annual", "prospectus", "relations", "call", "talk"
UPDATE, EIGHT_K = "update", "8-k"
CASH = "cash"
SHANGHAI, NEW_YORK = ZoneInfo("Asia/Shanghai"), ZoneInfo("America/New_York")


@dataclass(frozen=True)
class Paper:
    """官方网站上登着的一份。title 是我们起的，里面有公司名和日期；official_title 是原来的。
    end 是那一期的最后一天，不跟着哪一期走的是 None。dated 是 False 的，published_at 只是估的，照原件里写的日期改。"""

    company: Company
    external_id: str
    title: str
    official_title: str
    published_at: datetime
    url: str
    end: date | None = None
    dated: bool = True


def _clean(text: object) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", str(text or "")))).strip()


class _Listed(NamedTuple):
    """披露易上登着的一份。category 是它写的类别：「財務報表/環境、社會及管治資料 - [年報]」。"""

    at: datetime
    title: str
    category: str
    link: str


def _on_hkex(company: Company, get: Get, since: date, today: date, kind: int) -> Iterator[_Listed]:
    """披露易上这家公司这一类（kind）的 PDF。"""
    query = {
        "sortDir": 0, "sortByOptions": "DateTime", "category": 0, "market": "SEHK", "stockId": company.org,
        "documentType": -1, "fromDate": since.strftime("%Y%m%d"), "toDate": today.strftime("%Y%m%d"),
        "title": "", "searchType": 1, "rowRange": 500, "lang": "ZH", "t1code": kind, "t2Gcode": -2, "t2code": -2,
    }
    for row in _rows(get(f"{HKEX}/search/titleSearchServlet.do?{urlencode(query)}", None), "result"):
        link = str(row.get("FILE_LINK") or "")
        if not link.lower().endswith(".pdf"):
            continue
        try:
            at = datetime.strptime(str(row.get("DATE_TIME")), "%d/%m/%Y %H:%M").replace(tzinfo=HONG_KONG)
        except ValueError:
            raise ListingError("公告时间的写法变了") from None
        yield _Listed(at, _clean(row.get("TITLE")), _clean(row.get("LONG_TEXT")), urljoin(HKEX, link))


class _Filed(NamedTuple):
    """巨潮上登着的一份。"""

    at: datetime
    title: str
    number: str
    link: str


_PAGE_SIZE = 30
_MAX_PAGES = 40


def _on_cninfo(company: Company, get: Get, since: date, today: date, tab: str) -> Iterator[_Filed]:
    """巨潮上这家公司这一栏（tab）的 PDF，新的在前。"""
    for page in range(1, _MAX_PAGES + 1):
        rows = _rows(get(f"{CNINFO}/new/hisAnnouncement/query", {
            "stock": f"{company.code},{company.org}", "tabName": tab, "pageNum": page, "pageSize": _PAGE_SIZE,
            "column": "sse" if company.code.startswith("6") else "szse", "plate": "", "category": "",
            "isHLtitle": "false", "seDate": f"{since.isoformat()}~{today.isoformat()}",
        }), "announcements")
        for row in rows:
            link, stamp = str(row.get("adjunctUrl") or ""), row.get("announcementTime")
            number = str(row.get("announcementId") or "")
            if link.lower().endswith(".pdf") and isinstance(stamp, (int, float)) and number.isdigit():
                yield _Filed(datetime.fromtimestamp(stamp / 1000, UTC), _clean(row.get("announcementTitle")), number,
                             urljoin(CNINFO_FILES, link))
        if len(rows) < _PAGE_SIZE:
            break


# ---- 港股年报 ----------------------------------------------------------------------------------


def _reports(company: Company, get: Get, since: date, today: date, key: str, name: str) -> list[Paper]:
    """披露易上这几年的年报，一年一份（同一年登了两回的用后登的），新的在前。"""
    found: dict[int, Paper] = {}
    for one in sorted(_on_hkex(company, get, since, today, 40000)):
        if "[年報" not in one.category:
            continue
        # 登出来以前最近的那个财年最后一天在哪一年。
        year = one.at.year - (one.at.month <= company.year_end)
        named = f"{year}年" if company.year_end == 12 else f"{year}财年"
        last = date(year, company.year_end, calendar.monthrange(year, company.year_end)[1])
        found[year] = Paper(company, f"{company.code}:{key}:{year}", f"{company.name}{name}（{named}）", one.title,
                            one.at, one.link, last)
    return [found[year] for year in sorted(found, reverse=True)]


def find_annual(company: Company, get: Get, today: date) -> list[Paper]:
    """最近一份年报。以前的不收：生意怎么做，看最近一份就够。"""
    return _reports(company, get, today - timedelta(days=500), today, ANNUAL, "年报")[:1]


def find_cash(company: Company, get: Get, today: date) -> list[Paper]:
    """每一份年报里的合并现金流量表：业绩公告里多半没登。和年报的业绩公告从同一天起收。"""
    return _reports(company, get, company.since, today, CASH, CASH_BOOK)


# ---- 港股招股书 --------------------------------------------------------------------------------

# 更早的不收：那时候讲的多半是另一门生意（安踏 2007 年的招股书在讲代工和分销）。
EARLIEST = date(2015, 1, 1)
# 上市文件这一类里还有申请表格、供股章程、转成主要上市的公告。
_LISTED = re.compile(r"全球發售|招股章程|以介紹方式.*上市")
_NOT_THE_BOOK = re.compile(r"申請表|補充|供股|公開發售")


def find_prospectus(company: Company, get: Get, today: date) -> list[Paper]:
    """上市那天的招股书，就一份。上市太早的没有。"""
    found = [
        Paper(company, f"{company.code}:{PROSPECTUS}", f"{company.name}招股书（{one.at.year}年{one.at.month}月）",
              one.title, one.at, one.link)
        for one in _on_hkex(company, get, EARLIEST, today, 30000)
        if re.search("發售以供認購|介紹", one.category) and _LISTED.search(one.title)
        and not _NOT_THE_BOOK.search(one.title)]
    return sorted(found, key=lambda paper: paper.published_at)[:1]


# ---- 两份财报中间的公告 ------------------------------------------------------------------------

# 再早的不收：两年以前出的事，后来的年报都写过了。
ANNOUNCED_SINCE = date(2025, 1, 1)


def find_updates(company: Company, get: Get, today: date) -> list[Paper]:
    """披露易的「公告及通告」、巨潮的公告里说事情的几份。标题里写哪天登的、说的是哪件事。"""
    def paper(at: datetime, title: str, number: str, link: str, about: str) -> Paper:
        day = at.astimezone(HONG_KONG)
        name = f"{day.year}年{day.month}月{day.day}日{'，' if about else ''}{about}"
        return Paper(company, f"{company.code}:{UPDATE}:{number}", f"{company.name}公告（{name}）", title, at, link)

    if company.market == "hk":
        return [paper(one.at, one.title, re.sub(r"[^0-9]", "", one.link.rpartition("/")[2]), one.link,
                      updates.subject(one.title))
                for one in _on_hkex(company, get, ANNOUNCED_SINCE, today, 10000)
                if updates.wanted(one.title, one.category)]
    return [paper(*one, updates_cn.subject(one.title, company.name))
            for one in _on_cninfo(company, get, ANNOUNCED_SINCE, today, "fulltext") if updates_cn.wanted(one.title)]


def _convert_update(source: str, url: str) -> tuple[str, int]:
    return (updates_cn if url.startswith(CNINFO_FILES) else updates).convert(source, url)


def _name_update(paper: Paper, body_md: str) -> tuple[str, str]:
    return (updates_cn if paper.company.market == "cn" else updates).named(paper.title, body_md)


# ---- 美股的公告 --------------------------------------------------------------------------------


def find_eight_k(company: Company, get: Get, today: date) -> list[Paper]:
    """美国证监会公开目录里的 8-K、6-K。目录里只写着有哪几条，说的是不是大事打开才知道；说的是哪件事，入库以后由
    ``headlines`` 写进标题。日子是美国东部时间的：公司说「今天」，说的是那一天。"""
    found = []
    for row in _sec_rows(replace(company, since=ANNOUNCED_SINCE), get):
        form, items, page = row["form"], str(row.get("items") or ""), row["primaryDocument"]
        if (row["filingDate"] > today.isoformat() or not page.lower().endswith((".htm", ".html"))
                or not updates_us.worth_opening(form, items)):
            continue
        at = datetime.fromisoformat(row["acceptanceDateTime"])
        day = at.astimezone(NEW_YORK)
        found.append(Paper(
            company, f"{company.code}:{EIGHT_K}:{row['accessionNumber'].replace('-', '')}",
            _titled(company, f"公告（{day.year}年{day.month}月{day.day}日）"), f"{form} {items}".strip(), at,
            f"{_sec_folder(company, row)}/{page}"))
    return found


# 一份里最多取几个附件：再往后的是合同、照片。
_EXHIBITS = 5


def _with_exhibits(paper: Paper, get: Get) -> bytes:
    """主文件，后面接上附件：新闻稿是附件 99.1，主文件里只写「见附件」。"""
    page = get(paper.url, None)
    if b"<html" not in page[:5000].lower():
        raise ListingError("下来的不是网页")
    folder = paper.url.rpartition("/")[0]
    number = folder.rpartition("/")[2]
    index = get(f"{folder}/{number[:10]}-{number[10:12]}-{number[12:]}-index.htm", None)
    for one in exhibits(index, f"{folder}/")[:_EXHIBITS]:
        page += updates_us.seam(one.number) + get(one.url, None)
    return page


# ---- 投资者关系活动记录表 ----------------------------------------------------------------------

# 再早的不收：两三年前的一问一答，说的多半是已经过去的事。
TALKED_SINCE = date(2024, 1, 1)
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
    for one in _on_cninfo(company, get, TALKED_SINCE, today, "relation"):
        if _SLIDES.search(one.title):
            continue
        held, nth = _held(one.title, one.at.astimezone(SHANGHAI).date()), _NTH.search(one.title)
        which = f"，第{nth[1] or '一二三四五六七八九'[int(nth[2]) - 1]}份" if nth and nth[2] != "0" else ""
        found.append(Paper(
            company, f"{company.code}:{RELATIONS}:{one.number}",
            f"{company.name}投资者问答（{held.year}年{held.month}月{held.day}日{which}）", one.title, one.at, one.link))
    return found


# ---- 逐字稿 ------------------------------------------------------------------------------------

# 列表上没写哪天开的，先当成季度结束以后这么多天。
_LAG = timedelta(days=30)


def on_the_day(day: date) -> datetime:
    """只知道是哪天的，记成那天中午：在哪个时区看都是这一天。"""
    return datetime(day.year, day.month, day.day, 12, tzinfo=UTC)


def _posted(company: Company, get: Get, today: date, *, talks: bool) -> list[Paper]:
    found = []
    for one in call_sites.listed(company, get, today):
        if (one.end is None) is not talks:
            continue
        if one.end is None:
            key, label = one.key, f"{one.held.year}年{one.held.month}月{one.held.day}日"
        else:
            key = one.end.isoformat()
            label = us_label(one.end, QUARTER, company.year_end, kind="").replace("（", "，").rstrip("）")
        found.append(Paper(
            company, f"{company.code}:{TALK if talks else CALL}:{key}",
            _titled(company, f"{'管理层访谈' if talks else '业绩电话会'}（{label}）"), one.title,
            on_the_day(one.held or one.end + _LAG), one.url, one.end, one.held is not None))
    return found


def find_calls(company: Company, get: Get, today: date) -> list[Paper]:
    """公司自己网站上登的业绩电话会逐字稿，一季一份。"""
    return _posted(company, get, today, talks=False)


def find_talks(company: Company, get: Get, today: date) -> list[Paper]:
    """管理层在投行大会上答主持人的问题，公司把逐字稿登了出来的。"""
    return _posted(company, get, today, talks=True)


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
    fresh: Callable[[str, str], str] | None = None  # 正文、同一期财报的正文 → 财报里没写过的
    held: Callable[[str], date | None] | None = None  # 原件 → 里面写的是哪天
    format: str = FORMAT  # raw_meta.format。「markdown」的照平常的英文文章切段、排版、译成中文
    gather: Callable[[Paper, Get], bytes] | None = None  # 不是一个 PDF 的：怎么取齐
    sifted: bool = False  # 光看目录分不出要不要，打开来大半不是要的，不算网站换了样子
    named: Callable[[Paper, str], tuple[str, str]] | None = None  # 看过正文以后的标题，和列表里摆的那一句


KINDS = {kind.name: kind for kind in (
    # A 股、美股的财报收的就是年报。
    Kind(ANNUAL, 2, lambda company: company.market == "hk", find_annual, annual.convert, annual.lead,
         fresh=annual.fresh),
    Kind(CASH, 2, lambda company: company.market == "hk", find_cash, cash_book.convert, lambda body: ""),
    Kind(PROSPECTUS, 3, lambda company: company.market == "hk", find_prospectus,
         prospectus.convert, prospectus.lead, once=True),
    Kind(UPDATE, 2, lambda company: company.market in ("hk", "cn"), find_updates, _convert_update, updates.lead,
         named=_name_update),
    Kind(EIGHT_K, 1, lambda company: company.market == "us", find_eight_k, updates_us.convert, updates_us.lead,
         format="markdown", gather=_with_exhibits, sifted=True),
    # 沪市的不登在巨潮这一栏。
    Kind(RELATIONS, 1, lambda company: company.market == "cn" and company.code.startswith(("0", "3")), find_relations,
         relations.convert, relations.lead),
    *(Kind(name, 2, lambda company: company.code in call_sites.SITES, find, calls.convert, calls.lead,
           held=calls.held, format="markdown") for name, find in ((CALL, find_calls), (TALK, find_talks))),
)}


@dataclass(frozen=True)
class Text:
    """转好的一份。"""

    body_md: str
    pages: int
    lead: str
    held: date | None = None


def run(kind: Kind, payload: bytes, url: str) -> Text:
    """另开一个进程转，坏文件只坏这一份。转不出来抛 ``ConvertError``，不是这一种文件抛 ``NotWanted``。"""
    done = convert.isolated("researchlib.filings.papers", payload, ["--paper", kind.name, "--url", url])
    if done["refused"]:
        raise NotWanted(done["refused"])
    held = done.get("held")
    return Text(done["body_md"], done["pages"], done["lead"], date.fromisoformat(held) if held else None)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="一份年报、招股书、公告、投资者关系记录表、逐字稿转成文章的 Markdown")
    parser.add_argument("source", type=Path)
    parser.add_argument("target", type=Path)
    parser.add_argument("--paper", choices=sorted(KINDS), required=True)
    parser.add_argument("--url", default="")
    args = parser.parse_args(argv)
    kind = KINDS[args.paper]
    try:
        body, pages = kind.convert(str(args.source), args.url)
        held = kind.held(str(args.source)) if kind.held else None
        done = {"body_md": body, "pages": pages, "lead": kind.lead(body), "held": held and held.isoformat(),
                "refused": ""}
    except NotWanted as exc:
        done = {"refused": str(exc)}
    args.target.write_text(json.dumps(done, ensure_ascii=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
