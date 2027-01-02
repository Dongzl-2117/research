"""写公司页要的资料。作者的文章照公司研究报告那样找（company_report.material），另加财报里讲生意的话、每年收入和
利润为什么变、可以挑进「精选文章」的文章。只连库，不调模型。
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date

from researchlib import embeddings
from researchlib.author_voice import site_visible_sql
from researchlib.chunks import current_chunk_sql
from researchlib.company_page.aim import BESIDE
from researchlib.company_page.crosscheck import YEAR, Finder, Key
from researchlib.company_report import material as report_material
from researchlib.company_report.material import Material
from researchlib.filings import books, in_their_words
from researchlib.filings.glossary import as_filed
from researchlib.sources import authored_sources
from researchlib.visibility import visible_sql
from researchlib.web import filing_brief, queries
from researchlib.web.present import format_date

# 财报里讲生意的话，一份最多给这么多字，几份一共这么多。最近的年报在前。
ONE_FILING_CHARS = 70_000
FILING_CHARS = 110_000
# 精选文章的候选：多长的文章，每个来源取几篇，一共几篇。
PICK_CHARS, PICK_PER_SOURCE, PICK_LIMIT = 1000, 30, 90
# 核一句话时在库里找几段：引的那一篇里讲得最像的（离得多远都要：美股财报是英文，和中文句子按意思算总是远）、财报和公告、
# 写着同一年的财报、比引的资料新的、别的作者讲的。后四样意思差得太远的不要。
# 引的那一段的前一段、后一段另外都给：写的时候连上下文一起看，话可能就在那里，哪怕那一段主要讲的是别的。
ELSEWHERE = {"same": 3, "filed": 2, "same_year": 2, "newer": 3, "others": 2}
NEAR_ENOUGH = 0.5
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
    found.table = years_table(filings)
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


def years_table(filings) -> str:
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


def finder(conn, company_id: int, sources, zone: str) -> Finder:
    """在库里别处找讲同一件事的段落（crosscheck.check 用）。没有向量的时候找不到，是空的。

    这家公司的段落连向量一次读进内存，几百句话一起比：一句一句去库里比，一页要反复读几千段的向量几百遍。
    """
    import numpy

    authored = authored_sources(sources)
    filings = books.load(conn, company_id=company_id)
    ends = {one.id: one.end.year for one in filings}
    official = {*ends, *(one.id for one in books.papers(conn, company_id=company_id))}
    kind = embeddings.ready(conn)
    rows = conn.execute(
        f"""
        SELECT e.article_id, e.ord, a.published_at, {kind.split("(")[0]}_send(e.embedding) AS vector
        FROM articles a JOIN article_chunks c ON c.article_id = a.id
        JOIN chunk_embeddings e ON e.article_id = c.article_id AND e.ord = c.ord AND e.model = %(model)s
        WHERE (a.id = ANY(%(official)s) OR a.duplicate_of IS NULL AND a.source_id = ANY(%(sources)s)
               AND {visible_sql("a")} AND {site_visible_sql("a")}
               AND EXISTS (SELECT 1 FROM article_mentions m WHERE m.article_id = a.id AND m.company_id = %(company)s))
          AND {current_chunk_sql()}
          AND (c.lang = 'zh' OR NOT EXISTS (
              SELECT 1 FROM article_chunks z WHERE z.article_id = a.id AND z.lang = 'zh' AND z.ord >= 0))
        ORDER BY e.article_id, e.ord
        """,
        {"model": embeddings.model_name(), "official": list(official), "company": company_id,
         "sources": [source.id for source in authored]}).fetchall() if kind else []
    if not rows:
        return lambda texts, cited: [[] for _ in texts]
    width = ">f2" if kind.startswith("half") else ">f4"
    held = numpy.stack([numpy.frombuffer(row["vector"], dtype=width, offset=4) for row in rows]).astype("float32")
    held /= numpy.linalg.norm(held, axis=1, keepdims=True)
    places: list[Key] = [(row["article_id"], row["ord"]) for row in rows]
    days = [format_date(row["published_at"], zone) for row in rows]

    def find(texts: Sequence[str], cited: Sequence[tuple[set[Key], str]]) -> list[list[dict]]:
        asked = [vector for at in range(0, len(texts), 32)
                 for vector in embeddings.embed_texts(list(texts[at:at + 32]))]
        if not asked:
            return []
        wanted = numpy.asarray(asked, dtype="float32")
        wanted /= numpy.linalg.norm(wanted, axis=1, keepdims=True)
        chosen = [_elsewhere(text, *about, near, places, days, official, ends)
                  for text, about, near in zip(texts, cited, wanted @ held.T, strict=True)]
        items = _passages(conn, {key for one in chosen for key in one}, official, zone)
        return [[items[key] for key in one if key in items] for one in chosen]

    return find


def beside(conn, keys: set[Key], zone: str) -> dict[Key, dict]:
    """这几段连同前后挨着的几段（aim 用）。"""
    return _passages(conn, {(article, ord_ + step) for article, ord_ in keys for step in range(-BESIDE, BESIDE + 1)},
                     set(), zone)


def _elsewhere(text: str, known: set[Key], newest: str, near, places, days, official, ends) -> list[Key]:
    """一句话该看哪几段。near 是它和每一段有多近。"""
    years = {int(one) for one in YEAR.findall(text)}
    held = set(places)
    found = [key for article, ord_ in sorted(known) for step in (-1, 1)
             if (key := (article, ord_ + step)) in held and key not in known]
    found = list(dict.fromkeys(found))
    cited = {article for article, _ in known}
    groups = {
        "same": lambda at: places[at][0] in cited,
        "filed": lambda at: places[at][0] in official,
        "same_year": lambda at: bool(years & {ends.get(places[at][0]), ends.get(places[at][0], 0) - 1}),
        "newer": lambda at: days[at] > newest,
        "others": lambda at: places[at][0] not in official,
    }
    ranked = (-near).argsort()
    for name, fits in groups.items():
        left = ELSEWHERE[name]
        for at in ranked:
            if not left or name != "same" and near[at] < NEAR_ENOUGH:
                break
            if places[at] not in known and places[at] not in found and fits(at):
                found.append(places[at])
                left -= 1
    return found


def _passages(conn, keys: set[Key], official: set[int], zone: str) -> dict[Key, dict]:
    rows = conn.execute(
        """
        SELECT c.article_id, c.ord, c.lang, c.heading, c.body, a.title, a.published_at, s.author, s.name AS source
        FROM unnest(%s::bigint[], %s::int[]) k (article_id, ord)
        JOIN article_chunks c USING (article_id, ord) JOIN articles a ON a.id = c.article_id
        JOIN sources s ON s.id = a.source_id
        """, ([one[0] for one in keys], [one[1] for one in keys])).fetchall()
    return {(row["article_id"], row["ord"]): {
        "article_id": row["article_id"], "ord": row["ord"], "lang": row["lang"] or "", "title": row["title"],
        "heading": as_filed(row["heading"] or ""), "text": as_filed(row["body"]), "before": "", "after": "",
        "author": "公司财报" if row["article_id"] in official else row["author"] or row["source"],
        "source": row["source"], "official": row["article_id"] in official, "books": "", "facets": [],
        "date": format_date(row["published_at"], zone)} for row in rows}
