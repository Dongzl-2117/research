"""把转好的官方文件存进库：一份财报、一份招股书是一篇文章。

不走 ``ingest.store`` 那条路：它清洗引流尾巴、改错字、认重复稿、拦变短的正文，都是给作者文章用的，
会动官方文件的字，也会把同一家公司相邻两期当成重复。这里只做五件事：写文章、存折起来的章节、挂公司、切段、配向量。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from psycopg.types.json import Jsonb

from researchlib.chunks import replace_chunks
from researchlib.filings import FORMAT, is_filing
from researchlib.filings.article import Part, lead, parse, plain_text
from researchlib.filings.folded import Fold
from researchlib.filings.notices import Notice
from researchlib.mentions import CompanyMatcher, article_mention_rows, replace_mentions
from researchlib.textutil import content_hash, markdown_to_text


@dataclass(frozen=True)
class Converted:
    """一份转好的财报。"""

    notice: Notice
    body_md: str
    pages: int
    sha256: str  # 原件的
    version: int  # 转换程序的版本
    tally: tuple[int, int, int, int] = (0, 0, 0, 0)  # 原件上几个数，漏了几个，几个对不上，几个画在图上不收
    dated: tuple[int, int] = (0, 0)  # 美股：带官方标签的数有几个，几个的列名和标签不是一期
    lead: str = ""  # 美股：列表里那一句，从官方标签里取
    listed: str = ""  # 目录里写的地址。6-K 的新闻稿是附件，地址另外一个
    folds: tuple[Fold, ...] = ()  # 没放进正文的章节


def meta_of(item: Converted, parts: list[Part]) -> dict:
    notice = item.notice
    figures, lost, wrong, drawn = item.tally
    checked = {"figures": figures, "lost": lost, "wrong": wrong, "drawn": drawn}
    if item.dated[0]:
        checked |= {"dated": item.dated[0], "misdated": item.dated[1]}
    listed = {"listed": item.listed} if item.listed not in {"", notice.url} else {}
    return {
        "format": FORMAT,
        "company": notice.company.name,
        "code": notice.company.code,
        "market": notice.company.market,
        "period_end": notice.end.isoformat(),
        "period": notice.span,
        "official_title": notice.official_title,
        "url": notice.url,
        **listed,
        "pages": item.pages,
        "sha256": item.sha256,
        "converter": item.version,
        "tally": checked,
        "time_known": notice.company.market != "cn",
        "lead": item.lead or lead(parts),  # 列表里那一句摘录
    }


def stored_versions(conn, source_id: str) -> dict[str, dict]:
    """库里已有的：{external_id: raw_meta，加上发布时间}。"""
    rows = conn.execute(
        "SELECT external_id, published_at, raw_meta FROM articles WHERE source_id = %s", (source_id,)).fetchall()
    return {row["external_id"]: {**(row["raw_meta"] or {}), "published_at": row["published_at"]} for row in rows}


def save(conn, source_id: str, item: Converted, matcher: CompanyMatcher) -> str:
    """一份财报写进库。同一期再来一份（更正版、转换程序改过）就换掉旧的。"""
    notice = item.notice
    return store(
        conn, source_id, matcher, external_id=notice.external_id, title=notice.title,
        published_at=notice.published_at, body_md=item.body_md, meta=meta_of(item, parse(item.body_md)),
        folds=item.folds)


def store(
    conn, source_id: str, matcher: CompanyMatcher, *, external_id: str, title: str, published_at: datetime,
    body_md: str, meta: dict, folds: Sequence[Fold] = (),
) -> str:
    """一份官方文件写进库，返回 inserted、updated 或 unchanged；编号一样的换掉旧的。不提交。

    title 里要写着公司名：挂公司照它认（mentions.article_mention_rows）。meta 是 raw_meta，整个换：format 是 FORMAT 的照
    财报切段、排版，写 markdown 的（逐字稿）照平常的文章；converter 是转换程序的版本，变了的话字一样也重切一遍。
    """
    digest = content_hash(title, body_md, published_at)
    existing = conn.execute(
        "SELECT id, content_hash, raw_meta FROM articles WHERE source_id = %s AND external_id = %s FOR UPDATE",
        (source_id, external_id),
    ).fetchone()
    if existing is not None and existing["content_hash"] == digest:
        before = existing["raw_meta"] or {}
        if before != meta:
            conn.execute("UPDATE articles SET raw_meta = %s WHERE id = %s", (Jsonb(meta), existing["id"]))
        if before.get("converter") != meta.get("converter"):
            replace_chunks(conn, existing["id"], title, body_md)  # 怎么切段、段落上写什么标题也跟着程序走
            _replace_folds(conn, existing["id"], folds)
        return "unchanged"
    values = {
        "source": source_id,
        "external": external_id,
        "hash": digest,
        "title": title,
        "at": published_at,
        "body": body_md,
        "text": plain_text(parse(body_md)) if is_filing(meta) else markdown_to_text(body_md),
        "meta": Jsonb(meta),
    }
    # keep_separate、fingerprint_of：不参加认重复稿。同一家公司相邻两期有大半句子一样。
    row = conn.execute(
        """
        INSERT INTO articles (source_id, external_id, content_hash, title, published_at, body_md, body_text, raw_meta,
                              keep_separate, fingerprint_of)
        VALUES (%(source)s, %(external)s, %(hash)s, %(title)s, %(at)s, %(body)s, %(text)s, %(meta)s, true, %(hash)s)
        ON CONFLICT (source_id, external_id) DO UPDATE SET
          content_hash = EXCLUDED.content_hash, title = EXCLUDED.title, published_at = EXCLUDED.published_at,
          body_md = EXCLUDED.body_md, body_text = EXCLUDED.body_text, raw_meta = EXCLUDED.raw_meta,
          keep_separate = true, fingerprint_of = EXCLUDED.fingerprint_of, updated_at = now()
        RETURNING id
        """,
        values,
    ).fetchone()
    article_id = row["id"]
    article = {"title": title, "body_md": body_md, "raw_meta": meta, "duplicate_of": None}
    replace_mentions(conn, article_id, article_mention_rows(conn, article, matcher))
    replace_chunks(conn, article_id, title, body_md)
    _replace_folds(conn, article_id, folds)
    return "inserted" if existing is None else "updated"


def _replace_folds(conn, article_id: int, folds: Sequence[Fold]) -> None:
    conn.execute("DELETE FROM filing_folds WHERE article_id = %s", (article_id,))
    with conn.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO filing_folds (article_id, ord, after, first_page, last_page, titles, size, body_md)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
            [(article_id, number, fold.after, fold.first_page, fold.last_page, Jsonb(fold.titles), fold.size,
              fold.body_md) for number, fold in enumerate(folds)])
