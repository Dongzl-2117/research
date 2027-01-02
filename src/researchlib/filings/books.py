"""各家公司的财报簿：一份份财报里认出来的数存好，再按公司合起来看。

财报区、公司页的几年对照、研究报告的附表都从这里取，几处的数才对得上。数在存段落的时候算好（chunks.replace_chunks），
存进 filing_ledger，打开网页只查表。认法改了（VERSION 加一），启动后在后台把旧的重算一遍，几百份一分钟，不调模型。
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime

from psycopg.types.json import Jsonb

from researchlib.filings import FORMAT, bridge, cash_book, causes, relations, sections, split
from researchlib.filings.bridge import Bridge, Item
from researchlib.filings.causes import Why
from researchlib.filings.ledger import CAPEX, CASH, GOODS, GROSS, NET, REVENUE, YEAR, Ledger, Period, Reader
from researchlib.filings.papers import CASH as CASH_PAPER
from researchlib.filings.papers import RELATIONS
from researchlib.filings.split import Part, Split
from researchlib.sources import OFFICIAL_KINDS, REPORT_KINDS
from researchlib.visibility import visible_sql

# ledger、split、bridge、causes、sections 哪一样的认法改了都加一：库里存着的按这个数重算。
VERSION = 8
ITEMS = (REVENUE, GROSS, NET, CASH, CAPEX)

# 净利润比跟着收入一起涨跌该有的数，差出净利润的这么多，才讲差在哪几项；每一项至少占到差的 ENOUGH，最多讲 MOST 项。
APART, ENOUGH, MOST = 0.05, 0.2, 2

logger = logging.getLogger("researchlib.filings.books")


@dataclass(frozen=True)
class Cell:
    """一个数。value 是整元，last 是上年同期，grew 是同比（%）。在哪份财报（article_id，标题 title）的第几段（at）。"""

    value: float
    article_id: int
    at: int
    title: str
    grew: float | None = None
    last: float | None = None


@dataclass(frozen=True)
class Filing:
    """一份财报。figures：{哪一样: {几个月: [这一期, 上年同期, …]}}，一格是（整元, 第几段, 公司自己写的同比），没有的是
    None。why：{哪块业务: 收入为什么多了少了}。bridge：从收入到净利润的各项，没有利润表的是 None；why_item：{哪一项:
    为什么多了少了}，why_net：哪一项都没讲原因的，公司直接说净利润为什么变。原因都是公司的原话。stored_at：哪天进的库。

    taken：{哪一样: (哪一篇, 它的标题)}，这份财报没写、从同一年年报的现金流量表补来的。"""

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
    why: Mapping[str, Why] = field(default_factory=dict)
    bridge: Bridge | None = None
    why_item: Mapping[str, Why] = field(default_factory=dict)
    why_net: Why | None = None
    stored_at: datetime | None = None
    taken: Mapping[str, tuple[int, str]] = field(default_factory=dict)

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
            grew = (value / before[0] - 1) * 100
        where, title = self.taken.get(item, (self.id, self.title))
        return Cell(value, where, at, title, grew, before[0] if before else None)

    def split(self, by: str) -> Split | None:
        return next((one for one in self.splits if one.by == by), None)

    def margin(self, months: int, back: int = 0) -> float | None:
        """毛利率（%）。会员店拿商品销售额作分母，见 ledger.GOODS。"""
        gross = self.cell(GROSS, months, back)
        over = self.cell(GOODS, months, back) or self.cell(REVENUE, months, back)
        sold = over.value if over else None
        if sold is None and back == 1 and (now := self.cell(REVENUE, months)):  # A 股的季报只写同比
            sold = _before(now)
        return gross.value / sold * 100 if gross and sold and sold > 0 else None

    @property
    def spans(self) -> tuple[int, ...]:
        """这一期的收入写了几个月的，从短到长。"""
        return tuple(sorted(self.figures.get(REVENUE, {})))

    @property
    def own(self) -> int:
        """说这一期多少，用几个月的：年报一整年；季报、中报用最短的，单独一季。"""
        return _own(self.period, self.spans)

    @property
    def pulls(self) -> list[Item]:
        """净利润没跟着收入走的，差在哪几项，大的在前。差得不多的是空的。"""
        return _pulls(self.bridge) if self.bridge else []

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
    period = _period(title, meta)
    reader = Reader(chunks, period)
    ledger = reader.ledger()
    splits = split.read(reader, ledger)
    why = {name: list(why) for one in splits for name, why in causes.of_parts(chunks, one).items()}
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
        "why": why,
        **_profit(chunks, reader, ledger, splits),
    }


def _profit(chunks: Sequence[Mapping], reader: Reader, ledger: Ledger, splits: Sequence[Split]) -> dict:
    """从收入到净利润的各项，差得多的那几项公司怎么说。"""
    own = _own(reader.period, tuple(sorted(ledger.figures.get(REVENUE, {}))))
    # A 股的三季报，利润表只有年初到现在的。
    longer = sorted(months for months in ledger.figures.get(NET, {}) if months > own)
    whole = next((found for months in (own, *longer) if (found := bridge.read(reader, ledger, months))), None)
    if whole is None:
        return {}
    year = reader.period.year
    pulls = _pulls(whole)
    why = causes.of_items(chunks, whole, pulls, year, splits)
    net = causes.of_net(chunks, whole, year) if pulls and why.keys().isdisjoint(one.name for one in pulls) else None
    return {
        "bridge": {"months": whole.months, "revenue": whole.revenue, "net": whole.net,
                   "items": [list(one) for one in whole.items]},
        "why_item": {name: list(one) for name, one in why.items()},
        "why_net": net and list(net),
    }


def _pulls(whole: Bridge) -> list[Item]:
    apart = abs(whole.pull) >= APART * max(map(abs, whole.net))
    return whole.most(MOST, ENOUGH) if apart else []


def _own(period: Period, spans: Sequence[int]) -> int:
    return 12 if period.span == YEAR and 12 in spans else next(iter(spans), 0)


def _period(title: str, meta: Mapping) -> Period:
    return Period.of(title, date.fromisoformat(meta["period_end"]), meta["period"], meta["market"])


def record(conn, article_id: int, title: str, meta: Mapping, chunks: Sequence[Mapping]) -> None:
    """认出这份财报的数，存好。认的时候出错就存一份空的：一份认不出，不能挡住它入库，也不用每次启动都再算一遍。不提交。

    没有报告期的（招股书、投资者问答）没有报表，不认；年报里单取出来的现金流量表认。
    """
    cash = meta.get("paper") == CASH_PAPER
    if "period_end" not in meta and not cash:
        return
    try:
        body = cash_book.figures(chunks) if cash else measure(title, meta, chunks)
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
            WHERE a.raw_meta->>'format' = %s AND (a.raw_meta ? 'period_end' OR a.raw_meta->>'paper' = %s)
              AND f.version IS DISTINCT FROM %s
            ORDER BY a.id DESC
            """,
            (FORMAT, CASH_PAPER, VERSION),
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


def _rows(
    conn, kinds: Iterable[str], company_id: int | None, article_ids: Sequence[int] | None,
) -> list[dict]:
    """这几类来源里一家公司的、或者这几份，报告期新的在前，同一期的晚发的在前。停用的来源、隐藏的不算。"""
    return conn.execute(
        f"""
        SELECT a.id, a.title, a.published_at, a.created_at, a.raw_meta, m.company_id, f.body
        FROM article_mentions m
        JOIN articles a ON a.id = m.article_id AND {visible_sql("a")}
        JOIN sources s ON s.id = a.source_id AND s.enabled AND s.kind = ANY(%(kinds)s)
        LEFT JOIN filing_ledger f ON f.article_id = a.id
        WHERE m.depth <> 'passing' AND (%(company)s::bigint IS NULL OR m.company_id = %(company)s)
          AND (%(ids)s::bigint[] IS NULL OR a.id = ANY(%(ids)s))
        ORDER BY a.raw_meta->>'period_end' DESC, a.published_at DESC NULLS LAST, a.id DESC
        """,
        {"kinds": sorted(kinds), "company": company_id,
         "ids": None if article_ids is None else list(article_ids)},
    ).fetchall()


def load(conn, *, company_id: int | None = None, article_ids: Sequence[int] | None = None) -> list[Filing]:
    """一家公司的、或者这几份财报，报告期新的在前，同一期的晚发的在前。"""
    found = [_filing(row) for row in _rows(conn, REPORT_KINDS, company_id, article_ids)]
    found = [_with_last_year(_with_quarter(one, found), found) for one in found]
    short = {one.company_id for one in found if _lacks_cash(one)}
    if not short:
        return found
    books: dict[int, list[dict]] = {}
    for row in conn.execute(_CASH_BOOKS, {"companies": list(short), "paper": CASH_PAPER}):
        books.setdefault(row["company_id"], []).append(row)
    return [_with_cash(one, books.get(one.company_id, ())) for one in found]


# 新登的在前：重列过的用新的那份。
_CASH_BOOKS = f"""
    SELECT a.id, a.title, m.company_id, f.body FROM articles a
    JOIN article_mentions m ON m.article_id = a.id AND m.depth <> 'passing' AND m.company_id = ANY(%(companies)s)
    JOIN sources s ON s.id = a.source_id AND s.enabled
    JOIN filing_ledger f ON f.article_id = a.id
    WHERE a.raw_meta->>'paper' = %(paper)s AND {visible_sql("a")} ORDER BY a.published_at DESC, a.id DESC
"""


def _lacks_cash(filing: Filing) -> bool:
    return filing.period.market == "hk" and 12 in filing.spans and any(
        filing.cell(item, 12, back) is None for item in (CASH, CAPEX) for back in (0, 1))


def _with_cash(filing: Filing, books: Sequence[Mapping]) -> Filing:
    """业绩公告里没登现金流量表的，拿同一年年报里的那张：经营现金流、资本开支，这一年的和上一年的。两份都写了经营现金流的，
    要对得上（同一种钱、同一个范围），才拿另一样。一样东西整个换成年报的，不和公告里的拼。"""
    if not books or not _lacks_cash(filing):
        return filing
    year = filing.end.year
    # 一张表写两三年，前年那一栏后面没有再前一年：先找这一年和上一年都写着的，都没有再用只写了这一年的。
    for book in sorted(books, key=lambda one: str(year - 1) not in ((one["body"] or {}).get("years") or {})):
        body = book["body"] or {}
        years = body.get("years") or {}
        now, last = years.get(str(year)) or {}, years.get(str(year - 1)) or {}
        if body.get("currency") != filing.currency or CASH not in now:
            continue
        wrote = filing.cell(CASH, 12)
        if wrote and abs(wrote.value - now[CASH][0]) > abs(wrote.value) * 0.02:
            continue
        figures, taken = dict(filing.figures), dict(filing.taken)
        for item in (CASH, CAPEX):
            # 公告里写了这一年的，年报两年都有才换：少的是上一年。
            written = filing.cell(item, 12)
            if item not in now or written and (written.last is not None or item not in last):
                continue
            series = [[*one[item], None] if item in one else None for one in (now, last)]
            figures[item] = {**filing.figures.get(item, {}), 12: series}
            taken[item] = (book["id"], book["title"])
        return replace(filing, figures=figures, taken=taken)
    return filing


def newest_each(conn) -> tuple[list[Filing], dict[int, int]]:
    """每家公司最近的一份（``load`` 排在最前的那份），和每家一共几份。财报区一家一行，不用把一千多份的数都读出来。"""
    rows = conn.execute(
        f"""
        SELECT company_id, count(*)::int AS n,
               (array_agg(id ORDER BY ended DESC, published_at DESC NULLS LAST, id DESC))[1] AS newest
        FROM (
          SELECT m.company_id, a.id, a.published_at, a.raw_meta->>'period_end' AS ended
          FROM article_mentions m
          JOIN articles a ON a.id = m.article_id AND {visible_sql("a")}
          JOIN sources s ON s.id = a.source_id AND s.enabled AND s.kind = ANY(%s)
          WHERE m.depth <> 'passing'
        ) filed
        GROUP BY company_id
        """,
        (sorted(REPORT_KINDS),),
    ).fetchall()
    return load(conn, article_ids=[row["newest"] for row in rows]), {row["company_id"]: row["n"] for row in rows}


@dataclass(frozen=True)
class Paper:
    """财报以外的一份官方文件：没有报告期，也没有报表。kind 是 papers.KINDS 里的名字（prospectus 招股书……）。"""

    id: int
    title: str
    company_id: int
    kind: str
    published_at: datetime
    url: str
    lead: str = ""  # 正文头一句说事的话


def papers(conn, *, company_id: int | None = None, article_ids: Sequence[int] | None = None) -> list[Paper]:
    """一家公司的、或者这几份招股书、投资者问答，新的在前。现金流量表不算：它是给历年业绩补数的，不单独列。"""
    rows = _rows(conn, OFFICIAL_KINDS - REPORT_KINDS, company_id, article_ids)
    return [
        Paper(row["id"], row["title"], row["company_id"], str((row["raw_meta"] or {}).get("paper") or ""),
              row["published_at"], str((row["raw_meta"] or {}).get("url") or ""),
              str((row["raw_meta"] or {}).get("lead") or ""))
        for row in rows if row["published_at"] and (row["raw_meta"] or {}).get("paper") != CASH_PAPER]


def questions(conn, papers: Iterable[Paper]) -> dict[int, list[tuple[str, int]]]:
    """投资者问答里问了什么：{哪一份: [(问题, 答在第几段)]}。

    问题是段落的小标题，答里分的小节不算。管理层先讲一段的，后面跟着的小标题是讲稿的提纲（「行业方面」「快运：深耕工
    业」），到第一个问题为止都不算。
    """
    found: dict[int, list[tuple[str, int]]] = {}
    for row in conn.execute(
            """
            SELECT article_id, split_part(heading, ' › ', 1) AS title, min(ord) AS at FROM article_chunks
            WHERE article_id = ANY(%s) AND lang = '' AND heading <> '' GROUP BY 1, 2 ORDER BY 1, 3
            """,
            ([one.id for one in papers if one.kind == RELATIONS],)):
        asked = found.setdefault(row["article_id"], [])
        if not asked or asked[-1][0] != relations.INTRO or row["title"].endswith(relations.ASKS):
            asked.append((row["title"], row["at"]))
    return found


def _with_last_year(filing: Filing, others: Iterable[Filing]) -> Filing:
    """分业务的表没写上年同期的（贵州茅台的半年报），拿去年同一期财报里的。去年那份的收入和这份写的上年同期对不上的
    （追溯调整过），不拿。"""
    if not any(part.last is None and part.grew is None for one in filing.splits for part in one.parts):
        return filing
    then = next((
        one for one in others if one.company_id == filing.company_id and one.span == filing.span
        and 350 <= (filing.end - one.end).days <= 380), None)
    splits = []
    for one in filing.splits:
        before, sold = then and then.split(one.by), filing.cell(REVENUE, one.months, 1)
        if before and sold and before.months == one.months and abs(before.whole - sold.value) <= sold.value * 0.01:
            one = replace(one, parts=tuple(
                replace(part, last=_same_part(part.name, before.parts))
                if part.last is None and part.grew is None else part for part in one.parts))
        splits.append(one)
    return replace(filing, splits=splits)


def _same_part(name: str, parts: Sequence[Part]) -> float | None:
    """同名的那一块；没有同名的，要唯一一个名字包着的：「系列酒」改叫「其他系列酒」。"""
    same = [part for part in parts if part.name == name] or [
        part for part in parts if part.name in name or name in part.name]
    return same[0].value if len(same) == 1 else None


def _with_quarter(filing: Filing, others: Iterable[Filing]) -> Filing:
    """A 股的三季报，利润表只有年初到现在的：第三季度的毛利拿前三季度减上半年。同一套数减出来的收入要和公司写的第三季度
    收入对得上，追溯调整过的对不上，就不算。"""
    own, longer = filing.own, filing.so_far
    if own != 3 or longer <= own or own in filing.figures.get(GROSS, {}):
        return filing
    half = next((
        one for one in others if one.company_id == filing.company_id and one.so_far == longer - own
        and 80 <= (filing.end - one.end).days <= 100), None)
    if half is None:
        return filing
    series = []
    for back in (0, 1):
        (sold, sold_half), (gross, gross_half) = (
            (filing.cell(item, longer, back), half.cell(item, longer - own, back)) for item in (REVENUE, GROSS))
        quarter = filing.cell(REVENUE, own)
        wrote = quarter and (quarter.value if back == 0 else _before(quarter))
        if not (sold and sold_half and gross and gross_half and wrote) or abs(
                sold.value - sold_half.value - wrote) > abs(wrote) * 5e-3:
            break
        series.append((gross.value - gross_half.value, gross.at, None))
    if not series:
        return filing
    spans = {**filing.figures.get(GROSS, {}), own: series}
    return replace(filing, figures={**filing.figures, GROSS: spans})


def _before(cell: Cell) -> float | None:
    """上年同期。只写了同比的，拿同比倒推。"""
    if cell.last is not None or cell.grew is None or cell.grew <= -100:
        return cell.last
    return cell.value / (1 + cell.grew / 100)


def _filing(row: Mapping) -> Filing:
    meta, body = row["raw_meta"] or {}, row["body"] or {}
    figures = {
        item: {int(months): series for months, series in spans.items()}
        for item, spans in (body.get("figures") or {}).items()}
    splits = [
        Split(one["by"], one["months"], one["whole"], tuple(Part(*part) for part in one["parts"]))
        for one in body.get("splits") or ()]
    whole = body.get("bridge")
    return Filing(
        row["id"], row["title"], row["company_id"], _period(row["title"], meta), row["published_at"],
        meta.get("url") or "", body.get("currency") or "", figures, splits, body.get("places") or {},
        _whys(body.get("why")),
        Bridge(whole["months"], tuple(whole["revenue"]), tuple(whole["net"]), tuple(
            Item(*one) for one in whole["items"])) if whole else None,
        _whys(body.get("why_item")), Why(*body["why_net"]) if body.get("why_net") else None, row["created_at"])


def _whys(stored: Mapping | None) -> dict[str, Why]:
    return {name: Why(*why) for name, why in (stored or {}).items()}


def years(conn, company_id: int, most: int = 6) -> list[Year]:
    """这家公司最近几个财年，新的在前。一年写在几份财报里的，用最晚发的那一份；同比拿同一份财报里的两年算。没有财报是
    空的。"""
    return yearly(load(conn, company_id=company_id), most)


def _whole_year(filing: Filing) -> bool:
    """年报，和归在季度业绩里的「第四季度及全年业绩公告」（网易不另发年报公告）。"""
    return filing.span == YEAR or "全年" in filing.title


def yearly(filings: Sequence[Filing], most: int = 6) -> list[Year]:
    """见 years()。filings 是一家公司的。"""
    annual = sorted(
        (one for one in filings if _whole_year(one) and 12 in one.spans),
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
    if newest is None or any(_whole_year(one) and one.end >= newest.end for one in filings):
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
