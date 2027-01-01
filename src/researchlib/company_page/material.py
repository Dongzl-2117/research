"""写公司页要的资料。作者的文章照公司研究报告那样找（company_report.material），另加财报里讲生意的话、每年收入和
利润为什么变、可以挑进「精选文章」的文章。只连库，不调模型。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

from researchlib.company_report import material as report_material
from researchlib.company_report.material import Material
from researchlib.filings import books, in_their_words
from researchlib.filings.glossary import as_filed
from researchlib.sources import authored_sources
from researchlib.web import filing_brief, queries
from researchlib.web.present import format_date

# 财报里讲生意的话，一份最多给这么多字，几份一共这么多。最近的年报在前。
ONE_FILING_CHARS = 70_000
FILING_CHARS = 110_000
# 精选文章的候选：多长的文章，每个来源取几篇，一共几篇。
PICK_CHARS, PICK_PER_SOURCE, PICK_LIMIT = 1000, 30, 90
_ITEMS = {"revenue": "营业收入", "gross": "毛利", "net": "净利润", "cash": "经营现金流", "capex": "资本开支"}


@dataclass
class Gathered:
    """report 是作者文章、利润表；filed 是财报里的话（编好号的资料，和 report.items 一个样子）；passages 是同一批话，
    编号 → in_their_words.Passage；reasons 是各年的原因；table 是几年的数。"""

    report: Material
    filed: list[dict] = field(default_factory=list)
    passages: dict[int, in_their_words.Passage] = field(default_factory=dict)
    reasons: list[dict] = field(default_factory=list)
    said: list[str] = field(default_factory=list)
    table: str = ""
    reading: list[dict] = field(default_factory=list)

    def by_number(self) -> dict[int, dict]:
        return {**self.report.by_number(), **{item["n"]: item for item in (*self.filed, *self.reasons)}}


def gather(conn, company: dict, sources, *, today: date, zone: str) -> Gathered:
    report = report_material.gather(conn, company, sources, today=today, zone=zone)
    last = max((item["n"] for item in (*report.books, *report.items)), default=0)
    found = Gathered(report)
    company_id = int(company["id"])
    sizes: dict[int, int] = {}
    for one in in_their_words.of_company(conn, company_id):
        size = sizes.get(one.filing.id, 0) + len(one.text)
        if size > ONE_FILING_CHARS or sum(sizes.values()) + len(one.text) > FILING_CHARS:
            continue
        sizes[one.filing.id] = size
        last += 1
        found.passages[last] = one
        found.filed.append(_item(last, one.filing, one.at, one.heading, one.text, company["name_zh"], zone))
    filings = books.load(conn, company_id=company_id)
    for filing in _annual(filings):
        last = _reasons(conn, filing, found, last, company["name_zh"], zone)
    found.table = _table(filings)
    found.reading = _reading(conn, company_id, sources, zone)
    return found


def _item(number: int, filing, at: int, heading: str, text: str, company: str, zone: str) -> dict:
    name = filing_brief.report(filing, company)
    return {
        "n": number, "article_id": filing.id, "ord": at, "lang": "", "title": name, "heading": heading, "text": text,
        "before": "", "after": "", "source_id": "", "source": "公司财报", "author": "公司财报", "official": True,
        "date": format_date(filing.published_at, zone), "url": f"/articles/{filing.id}?chunk={at}", "books": "",
        "facets": ["财报"],
    }


def _annual(filings) -> list:
    """每一年一份，旧的在前；年报以后又出了的，最近一份放最后。"""
    years: dict[date, object] = {}
    for one in filings:
        if 12 in one.spans:
            years.setdefault(one.end, one)
    chosen = [years[end] for end in sorted(years)]
    return chosen + [one for one in filings[:1] if one not in chosen]


def _reasons(conn, filing, found: Gathered, last: int, company: str, zone: str) -> int:
    """公司自己说的原因：哪块业务、哪一项、为什么。同一段只编一个号。"""
    whys = [*filing.why.items(), *filing.why_item.items()]
    if filing.why_net:
        whys.append(("净利润", filing.why_net))
    numbers: dict[int, int] = {}
    for name, why in whys:
        if why.at not in numbers:
            row = conn.execute(
                "SELECT heading, body FROM article_chunks WHERE article_id = %s AND ord = %s AND lang = ''",
                (filing.id, why.at)).fetchone()
            if row is None:
                continue
            last += 1
            numbers[why.at] = last
            found.reasons.append(_item(last, filing, why.at, as_filed(row["heading"] or ""), as_filed(row["body"]),
                                       company, zone))
        found.said.append(f"[{numbers[why.at]}] {filing_brief.report(filing, company)}｜{name}：{why.text}")
    return last


def _table(filings) -> str:
    """几年的数，一年一行，给模型看。不到两年的没有走势可说，是空的。"""
    years = books.yearly(filings)
    if len(years) < 2:
        return ""
    lines = []
    for one in (*reversed(years), *filter(None, [books.latest(filings)])):
        cells = []
        for key, name in _ITEMS.items():
            if cell := one.figures.get(key):
                grew = "" if cell.grew is None else f"（同比 {cell.grew:+.1f}%）"
                cells.append(f"{name} {cell.value / 1e8:,.1f} 亿{grew}")
        if one.margin is not None:
            cells.append(f"毛利率 {one.margin:.1f}%")
        lines.append(f"{one.name}：{'，'.join(cells)}")
    return f"金额单位：亿{filing_brief.UNITS.get(years[0].currency, '')}\n" + "\n".join(lines)


def _reading(conn, company_id: int, sources, zone: str) -> list[dict]:
    """精选文章的候选：讲到这家公司、又讲机制的长文，带摘要。"""
    by_id = {source.id: source for source in authored_sources(sources)}
    rows = queries.company_reading(conn, company_id, list(by_id), min_chars=PICK_CHARS, per_source=PICK_PER_SOURCE,
                                   limit=PICK_LIMIT)
    about = {row["id"]: row for row in conn.execute(
        """
        SELECT a.id, coalesce(d.summary, '') AS summary,
               coalesce(nullif((SELECT t.title_zh FROM article_translations t
                                WHERE t.article_id = a.id AND t.title_zh <> '' LIMIT 1), ''), a.title) AS title
        FROM articles a LEFT JOIN article_digests d ON d.article_id = a.id WHERE a.id = ANY(%s)
        """, ([row["id"] for row in rows],)).fetchall()}
    return [{"id": row["id"], "title": " ".join(about[row["id"]]["title"].split())[:80],
             "author": by_id[row["source_id"]].author, "month": format_date(row["published_at"], zone)[:7],
             "summary": about[row["id"]]["summary"] or row["body_text"][:200]} for row in rows]


def originals(conn, items: list[dict]) -> dict[str, dict]:
    """几处原文的候选，{"A1": {"item", "paras": [(第几块, 段)]}}：这一段和同一篇里前后挨着的几块，拆成自然段。"""
    found: dict[str, dict] = {}
    taken: set[tuple[int, int]] = set()
    for item in items:
        if item["official"] or (item["article_id"], item["ord"]) in taken:
            continue
        rows = conn.execute(
            """
            SELECT ord, body FROM article_chunks
            WHERE article_id = %s AND lang = %s AND ord BETWEEN %s AND %s ORDER BY ord
            """, (item["article_id"], item["lang"], item["ord"] - 1, item["ord"] + 2)).fetchall()
        paras = [(row["ord"], text) for row in rows for text in _paragraphs(row["body"])]
        if sum(len(text) for _, text in paras) < 300:
            continue
        taken |= {(item["article_id"], row["ord"]) for row in rows}
        found[f"A{len(found) + 1}"] = {"item": item, "paras": paras}
    return found


def _paragraphs(body: str) -> list[str]:
    """正文的自然段：图片、标题、表格、分隔线不要，强调和链接的记号去掉。字不改。"""
    out = []
    for raw in body.split("\n"):
        line = _clean(raw)
        if len(line) >= 2 and not raw.lstrip().startswith(("#", "|", "---", "***")):
            out.append(line)
    return out


def _clean(line: str) -> str:
    line = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", line)
    line = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", line)
    line = re.sub(r"^\s*(?:>\s*)+", "", line)
    return line.replace("**", "").replace("__", "").strip()
