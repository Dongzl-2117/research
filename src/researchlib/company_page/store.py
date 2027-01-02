"""存公司页、取公司页。公司页和接口只读，不调模型。

body 的样子：

    {"lead": [段],
     "sections": [
       {"kind": "blocks", "title": "公司分析", "items": [
          {"key": "moat", "title": "护城河", "parts": [{"head": "小标题，可以空", "paras": [段]}],
           "filings": [{"title", "article_id", "chunk", "name", "text", "note"}],
           "quotes": [{"title", "author", "date", "url", "why", "paras": [原文]}]}]},
       {"kind": "voices", "title": "作者观点", "items": [{"author", "paras": [段]}]},
       {"kind": "picks", "title": "精选文章", "items": [{"title", "articles": [
          {"article_id", "title", "author", "month", "note"}]}]},
       {"kind": "years", "title": "历年业绩", "notes": [{"head", "paras": [段]}],
        "unit", "columns", "rows": [{"name", "values", "kind"}]}]}

哪一块没有就不写，页面上不留空位（Zhilin 2027-01-01：「某个环节没有的可以不写 不需要强加」）。
历年业绩不带 columns 的，页面用财报账本里的那张表（filing_brief.shelf），新财报进来自己更新。
段里的出处写成 [字](/articles/12?chunk=3)，方括号里可以空着。
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from urllib.parse import parse_qs, urlsplit

from psycopg.types.json import Jsonb

from researchlib.chunks import moved_links
from researchlib.web.present import format_date

STATUSES = ("ok", "draft", "failed")
KINDS = ("blocks", "voices", "picks", "years")
LINK = re.compile(r"\[([^\[\]]*)\]\(((?:/articles/\d+|https://)[^()\s]*)\)")
_ARTICLE = re.compile(r"^/articles/(\d+)$")


def paragraphs(body: Mapping) -> Iterator[str]:
    """正文里每一段 AI 写的字。作者原文、财报原文不在里面。"""
    yield from body.get("lead") or []
    for section in body.get("sections") or []:
        kind = section["kind"]
        if kind == "blocks":
            for item in section["items"]:
                for part in item["parts"]:
                    yield from part["paras"]
        elif kind == "voices":
            for item in section["items"]:
                yield from item["paras"]
        elif kind == "years":
            for note in section["notes"]:
                yield from note["paras"]


def spot(url: str) -> tuple[int, int, int] | None:
    """站内链接指的是哪篇的哪几块：(文章, 第一块, 最后一块)。没写块号的、外面的网址是 None。"""
    parts = urlsplit(url)
    found = _ARTICLE.match(parts.path)
    query = parse_qs(parts.query)
    if parts.netloc or found is None or "chunk" not in query:
        return None
    first = int(query["chunk"][0])
    return int(found[1]), first, int(query["to"][0]) if "to" in query else first


def links(body: Mapping) -> list[str]:
    """正文、财报原文、作者原文里的每个地址，照先后，不重复。"""
    found = [url for text in paragraphs(body) for _, url in LINK.findall(text)]
    for section in body.get("sections") or []:
        if section["kind"] == "blocks":
            for item in section["items"]:
                found += [filing_url(one) for one in item.get("filings") or []]
                found += [one["url"] for one in item.get("quotes") or []]
    return list(dict.fromkeys(found))


# 财报原文下面那句说明里，讲这一页自己、讲财报没写什么的：读者用不上，只摆原话。
_ASIDE = re.compile(
    "分析页|本页|作者(?:只|说|写|引用)|[这此本]段|同段|同一段|同节|另一节|没[有能](?:给|拆|说|写|判断|点名|列|区分|披露)"
    "|未(?:给|提|复盘|说明|披露|点名|区分|更新|反映)|只(?:给|列)了?出?")


def useful_note(note: str) -> str:
    """模型给财报原文写的说明；讲的是这一页或者财报缺什么的，不要。"""
    return "" if _ASIDE.search(note) else note


def drop_asides(conn, page_id: int) -> None:
    """试写的一份给页面用之前，把这种说明去掉。手写的（没有 model）不动。"""
    row = get(conn, page_id)
    if row is None or not row["model"]:
        return
    body = row["body"]
    for section in body["sections"]:
        for one in (one for item in section.get("items") or [] for one in item.get("filings") or []):
            one["note"] = useful_note(one.get("note") or "")
    conn.execute("UPDATE company_pages SET body = %s WHERE id = %s", (Jsonb(body), page_id))
    conn.commit()


def filing_url(one: Mapping) -> str:
    return f"/articles/{one['article_id']}?chunk={one['chunk']}"


def check(body: Mapping) -> None:
    """样子不对的抛 ValueError。"""
    if not body.get("lead") or not body.get("sections"):
        raise ValueError("缺开头或者各栏")
    for section in body["sections"]:
        if section.get("kind") not in KINDS:
            raise ValueError(f"不认识的一栏：{section.get('kind')}")
        if not section.get("title"):
            raise ValueError("有一栏没有标题")
        if section["kind"] == "years":
            if not section.get("notes") and not section.get("rows"):
                raise ValueError("历年业绩是空的")
            width = len(section.get("columns") or [])
            if any(len(row["values"]) != width for row in section.get("rows") or []):
                raise ValueError("历年业绩的表有一行和列数对不上")
        elif not section.get("items"):
            raise ValueError(f"「{section['title']}」是空的")
        if section["kind"] == "blocks":
            for item in section["items"]:
                if not item.get("title") or not any(part.get("paras") for part in item.get("parts") or []):
                    raise ValueError(f"「{section['title']}」里有一块没有标题或者正文")
    list(paragraphs(body))


def cite(conn, body: Mapping) -> tuple[list[dict], list[str]]:
    """(正文链到的每一段当时的原话, 找不到的地址)。"""
    cited, lost = [], []
    for url in links(body):
        place = spot(url)
        if place is None:
            found = _ARTICLE.match(urlsplit(url).path)
            if found and conn.execute("SELECT 1 FROM articles WHERE id = %s", (found[1],)).fetchone() is None:
                lost.append(url)
            continue
        article_id, first, last = place
        row = conn.execute(
            """
            SELECT c.body, c.lang, a.title FROM article_chunks c JOIN articles a ON a.id = c.article_id
            WHERE c.article_id = %s AND c.ord = %s
            """,
            (article_id, first),
        ).fetchone()
        if row is None:
            lost.append(url)
            continue
        cited.append({"article_id": article_id, "ord": first, "last": last, "lang": row["lang"] or "", "url": url,
                      "title": row["title"], "text": row["body"]})
    return cited, lost


def passages(conn, cited: list[Mapping], zone: str) -> dict[str, dict]:
    """存着的出处 → 引的那一段，带文章的日期、作者。文章重切过的，ord 是现在那一段的。"""
    moved = {at: int(re.search(r"chunk=(-?\d+)", url)[1]) for at, url in moved_links(conn, cited).items()}
    rows = conn.execute(
        """
        SELECT a.id, a.title, a.published_at, s.name AS source, s.author
        FROM articles a JOIN sources s ON s.id = a.source_id WHERE a.id = ANY(%s)
        """, ([one["article_id"] for one in cited],)).fetchall()
    known = {row["id"]: row for row in rows}
    return {
        one["url"]: {
            "article_id": one["article_id"], "ord": moved.get(at, one["ord"]), "title": one["title"],
            "heading": "",
            "text": one["text"], "before": "", "after": "", "source": row["source"], "author": row["author"] or "",
            "official": False, "date": format_date(row["published_at"], zone), "books": "", "facets": [],
        } for at, one in enumerate(cited) if (row := known.get(one["article_id"]))}


def save(
    conn, company_id: int, version: int, *, status: str, body: Mapping | None = None, cited: list | None = None,
    model: str = "", stats: dict | None = None, work: dict | None = None, error: str = "",
) -> int:
    if status not in STATUSES:
        raise ValueError(f"status 只能是 {'、'.join(STATUSES)}")
    row = conn.execute(
        """
        INSERT INTO company_pages (company_id, version, status, model, body, cited, stats, work, error)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id
        """,
        (company_id, version, status, model, Jsonb(body or {}), Jsonb(cited or []), Jsonb(stats or {}),
         Jsonb(work or {}), error),
    ).fetchone()
    conn.commit()
    return int(row["id"])


def latest(conn, company_id: int, *, status: str | None = "ok") -> dict | None:
    """这家公司最新的一份。status 给 None 是不论好坏、最新的那一份。"""
    where = "company_id = %s" + ("" if status is None else " AND status = %s")
    params = (company_id,) if status is None else (company_id, status)
    return conn.execute(
        f"SELECT * FROM company_pages WHERE {where} ORDER BY created_at DESC, id DESC LIMIT 1", params
    ).fetchone()


def get(conn, page_id: int) -> dict | None:
    return conn.execute("SELECT * FROM company_pages WHERE id = %s", (page_id,)).fetchone()


def plain(text: str) -> str:
    """一句话去掉出处和空格，用来比两份页面上是不是同一句。"""
    return re.sub(r"[\s\u2060]", "", LINK.sub(r"\1", text))


def set_status(conn, page_id: int, status: str) -> bool:
    if status not in STATUSES:
        raise ValueError(f"status 只能是 {'、'.join(STATUSES)}")
    changed = conn.execute(
        "UPDATE company_pages SET status = %s WHERE id = %s AND status <> 'failed'", (status, page_id)
    ).rowcount
    conn.commit()
    return bool(changed)


def current(conn, row: Mapping) -> dict[str, dict]:
    """正文里的地址 → {"url": 现在的地址, "title": 篇名}。文章重切过的换成现在那一段。"""
    cited = row.get("cited") or []
    moved = moved_links(conn, cited)
    return {item["url"]: {"url": moved.get(at, item["url"]), "title": item["title"]} for at, item in enumerate(cited)}
