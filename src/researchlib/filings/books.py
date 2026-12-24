"""各家公司的财报簿：一份份财报里认出来的数存好，再按公司合起来看。

财报区、公司页的几年对照、研究报告的附表都从这里取，几处的数才对得上。数在存段落的时候算好（chunks.replace_chunks），
存进 filing_ledger，打开网页只查表。认法改了（VERSION 加一），启动后在后台把旧的重算一遍，几百份十几秒，不调模型。
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime

from psycopg.types.json import Jsonb

from researchlib.filings import FORMAT, sections, split
from researchlib.filings.ledger import CAPEX, CASH, GOODS, GROSS, NET, REVENUE, YEAR, Period, Reader
from researchlib.filings.split import Part, Split
from researchlib.sources import OFFICIAL_KINDS
from researchlib.visibility import visible_sql

# ledger、split、sections 哪一样的认法改了都加一：库里存着的按这个数重算。
VERSION = 1
ITEMS = (REVENUE, GROSS, NET, CASH, CAPEX)

logger = logging.getLogger("researchlib.filings.books")


@dataclass(frozen=True)
class Cell:
    """一个数：value 是整元，at 是在 article_id 这份财报的第几段，title 是它的标题，grew 是同比（%）。"""

    value: float
    article_id: int
    at: int
    title: str
    grew: float | None = None


@dataclass(frozen=True)
class Filing:
    """一份财报。figures：{哪一样: {几个月: [这一期, 上年同期, …]}}，一格是（整元, 第几段, 公司自己写的同比），没有的是
    None。"""

    id: int
    title: str
    company_id: int
    period: Period
    published_at: datetime | None
    url: str
    currency: str = ""
    figures: Mapping[str, Mapping[int, Sequence]] = field(default_factory=dict)
    splits: Sequence[Split] = ()
    places: Mapping[str, int] = field(default_factory=dict)

    @property
    def end(self) -> date:
        return self.period.end

    @property
    def span(self) -> str:
        return self.period.span

    def cell(self, item: str, months: int, back: int = 0) -> Cell | None:
        """这一样、这几个月的数，和拿同一份财报里上一年的数算出来的同比。上一年是负的，不算百分比。"""
        series = self.figures.get(item, {}).get(months, ())
        if back >= len(series) or series[back] is None:
            return None
        value, at, grew = series[back]
        before = series[back + 1] if back + 1 < len(series) else None
        if before and before[0] > 0:
            grew = round((value / before[0] - 1) * 100, 2)
        return Cell(value, self.id, at, self.title, grew)

    def margin(self, months: int, back: int = 0) -> float | None:
        """毛利率（%）。会员店拿商品销售额作分母，见 ledger.GOODS。"""
        gross = self.cell(GROSS, months, back)
        over = self.cell(GOODS, months, back) or self.cell(REVENUE, months, back)
        return round(gross.value / over.value * 100, 2) if gross and over and over.value > 0 else None

    @property
    def spans(self) -> tuple[int, ...]:
        """这一期的收入写了几个月的，从短到长。"""
        return tuple(sorted(self.figures.get(REVENUE, {})))

    @property
    def own(self) -> int:
        """说这一期多少，用几个月的：年报一整年；季报、中报用最短的，单独一季。"""
        return 12 if self.span == YEAR and 12 in self.spans else next(iter(self.spans), 0)

    @property
    def so_far(self) -> int:
        """今年到现在：不满一年里最长的那个。亚马逊的季报里还有最近十二个月的，不算。"""
        return max((months for months in self.spans if months < 12), default=0)


@dataclass(frozen=True)
class Year:
    """公司的一年。name：「2025年」「2026财年」。figures：{revenue、gross、net、cash、capex: Cell}，公司没写的没有。"""

    end: date
    name: str
    currency: str
    margin: float | None
    figures: Mapping[str, Cell]
    months: int = 12


def measure(title: str, meta: Mapping, chunks: Sequence[Mapping]) -> dict:
    """一份财报里认出来的，存进库的样子。"""
    reader = Reader(chunks, _period(title, meta))
    ledger = reader.ledger()
    splits = split.read(reader, ledger)
    return {
        "currency": ledger.currency,
        "figures": {
            item: {
                str(months): [cell and [cell.value, cell.at, cell.grew] for cell in series]
                for months, series in spans.items()}
            for item, spans in ledger.figures.items() if spans},
        "splits": [
            {"by": one.by, "months": one.months, "whole": one.whole,
             "parts": [list(vars(part).values()) for part in one.parts]}
            for one in splits],
        "places": sections.find(reader, splits),
    }


def _period(title: str, meta: Mapping) -> Period:
    return Period.of(title, date.fromisoformat(meta["period_end"]), meta["period"], meta["market"])


def record(conn, article_id: int, title: str, meta: Mapping, chunks: Sequence[Mapping]) -> None:
    """认出这份财报的数，存好。认的时候出错就存一份空的：一份认不出，不能挡住它入库，也不用每次启动都再算一遍。不提交。"""
    try:
        body = measure(title, meta, chunks)
    except Exception:
        logger.exception("财报 %s《%s》的数没认出来", article_id, title)
        body = {}
    conn.execute(
        """
        INSERT INTO filing_ledger (article_id, version, body) VALUES (%s, %s, %s)
        ON CONFLICT (article_id) DO UPDATE SET version = EXCLUDED.version, body = EXCLUDED.body, updated_at = now()
        """,
        (article_id, VERSION, Jsonb(body)),
    )


def rebuild_if_stale(settings) -> int:
    """没算过的、认法改过的财报各算一遍。应用启动后在后台跑，一份提交一次。返回算了几份。"""
    from researchlib.db import connect

    conn = connect(settings)
    try:
        stale = conn.execute(
            """
            SELECT a.id FROM articles a LEFT JOIN filing_ledger f ON f.article_id = a.id
            WHERE a.raw_meta->>'format' = %s AND f.version IS DISTINCT FROM %s ORDER BY a.id DESC
            """,
            (FORMAT, VERSION),
        ).fetchall()
        for row in stale:
            article = conn.execute("SELECT title, raw_meta FROM articles WHERE id = %s", (row["id"],)).fetchone()
            chunks = conn.execute(
                "SELECT ord, heading, body FROM article_chunks WHERE article_id = %s AND lang = '' ORDER BY ord",
                (row["id"],),
            ).fetchall()
            if article is not None:
                record(conn, row["id"], article["title"], article["raw_meta"], chunks)
            conn.commit()
        if stale:
            logger.warning("重算了 %s 份财报里的数", len(stale))
        return len(stale)
    finally:
        conn.close()


def load(conn, *, company_id: int | None = None, article_ids: Sequence[int] | None = None) -> list[Filing]:
    """一家公司的、或者这几份财报，报告期新的在前，同一期的晚发的在前。停用的来源、隐藏的不算。"""
    rows = conn.execute(
        f"""
        SELECT a.id, a.title, a.published_at, a.raw_meta, m.company_id, f.body
        FROM article_mentions m
        JOIN articles a ON a.id = m.article_id AND {visible_sql("a")}
        JOIN sources s ON s.id = a.source_id AND s.enabled AND s.kind = ANY(%(kinds)s)
        LEFT JOIN filing_ledger f ON f.article_id = a.id
        WHERE m.depth <> 'passing' AND (%(company)s::bigint IS NULL OR m.company_id = %(company)s)
          AND (%(ids)s::bigint[] IS NULL OR a.id = ANY(%(ids)s))
        ORDER BY a.raw_meta->>'period_end' DESC, a.published_at DESC NULLS LAST, a.id DESC
        """,
        {"kinds": sorted(OFFICIAL_KINDS), "company": company_id,
         "ids": None if article_ids is None else list(article_ids)},
    ).fetchall()
    return [_filing(row) for row in rows]


def _filing(row: Mapping) -> Filing:
    meta, body = row["raw_meta"] or {}, row["body"] or {}
    figures = {
        item: {int(months): series for months, series in spans.items()}
        for item, spans in (body.get("figures") or {}).items()}
    splits = [
        Split(one["by"], one["months"], one["whole"], tuple(Part(*part) for part in one["parts"]))
        for one in body.get("splits") or ()]
    return Filing(
        row["id"], row["title"], row["company_id"], _period(row["title"], meta), row["published_at"],
        meta.get("url") or "", body.get("currency") or "", figures, splits, body.get("places") or {})


def years(conn, company_id: int, most: int = 6) -> list[Year]:
    """这家公司最近几个财年，新的在前。一年写在几份财报里的，用最晚发的那一份；同比拿同一份财报里的两年算。没有财报是
    空的。"""
    return yearly(load(conn, company_id=company_id), most)


def yearly(filings: Sequence[Filing], most: int = 6) -> list[Year]:
    """见 years()。filings 是一家公司的。"""
    annual = sorted(
        (one for one in filings if one.span == YEAR and 12 in one.spans),
        key=lambda one: (one.published_at is not None, one.published_at), reverse=True)
    if not annual:
        return []
    newest = max(annual, key=lambda one: one.end)
    offset = newest.period.year - newest.end.year
    found = []
    for year in range(newest.end.year, newest.end.year - most, -1):
        cells: dict[str, Cell] = {}
        margin = None
        for one in annual:
            back = one.end.year - year
            if back < 0 or one.currency != newest.currency:
                continue
            for item in ITEMS:
                if cell := one.cell(item, 12, back):
                    before = cells.setdefault(item, cell)
                    if before.grew is None and cell.grew is not None:
                        # 新的那份只写了两年：前一年的同比，拿前一年自己的年报算。
                        cells[item] = replace(before, grew=cell.grew)
            margin = one.margin(12, back) if margin is None else margin
        if REVENUE not in cells:
            break
        end = newest.end.replace(year=year, day=min(newest.end.day, 28 if newest.end.month == 2 else 31))
        name = f"{year + offset}财年" if newest.end.month != 12 else f"{year}年"
        found.append(Year(end, name, newest.currency, margin, cells))
    return found


def latest(filings: Sequence[Filing]) -> Year | None:
    """最近一个财年以后，今年到现在的：「2026年前三季度」。还没有的是 None。"""
    newest = next((one for one in filings if one.span != YEAR and one.so_far), None)
    if newest is None or any(one.span == YEAR and one.end >= newest.end for one in filings):
        return None
    months = newest.so_far
    cells = {item: cell for item in ITEMS if (cell := newest.cell(item, months))}
    return Year(newest.end, period_name(newest, months), newest.currency, newest.margin(months), cells, months)


def period_name(filing: Filing, months: int) -> str:
    """「2026财年」「2026年前三季度」「2026年第三季度」。阿里巴巴的季度不按自己的财年叫，写「截至2026年9月底的季度」。"""
    year = f"{filing.period.year}{'财年' if '财年' in filing.title else '年'}"
    if months == 12:
        return year
    if "底的" in filing.title:
        return f"截至{filing.end.year}年{filing.end.month}月底的{'半年' if months == 6 else '季度'}"
    return year + {6: "上半年", 9: "前三季度"}.get(months, f"第{'一二三四'[filing.period.quarter - 1]}季度")


def newest(filings: Iterable[Filing]) -> dict[int, Filing]:
    """每家公司最近的一份：{company_id: 财报}。"""
    found: dict[int, Filing] = {}
    for one in filings:
        found.setdefault(one.company_id, one)
    return found
