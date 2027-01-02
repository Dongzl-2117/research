"""页面用到的 SQL。只读已启用来源。"""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime

from researchlib.author_voice import hide_from_site, not_comment_shell_sql, site_visible_sql
from researchlib.chunks import current_chunk_sql
from researchlib.mentions import CASE_SENSITIVE_LATIN, is_cjk_alias, latin_casefold
from researchlib.own_words import without_reports
from researchlib.visibility import visible_sql


@dataclass(frozen=True)
class Scope:
    """检索范围。source_ids 已经按作者或来源收窄过，且只含已启用来源。"""

    source_ids: list[str] = field(default_factory=list)
    company_id: int | None = None
    date_from: date | None = None
    date_to: date | None = None
    article_id: int | None = None
    # 飞书目录：这篇和它在目录树下的全部子篇。
    tree_id: int | None = None


@dataclass(frozen=True)
class LatelyFiled(Scope):
    """还是这些来源，只是 filings 这个来源（公司财报）里 filed_from 以前登的不要。检索自己收窄用，不存。"""

    filings: str = ""
    filed_from: datetime | None = None


# 目录树里某一篇和它下面的全部子篇。UNION 去重，树里万一有环也会停。
TREE_SUBQUERY = """(
  WITH RECURSIVE sub(tree_id) AS (
    SELECT %(scope_tree)s::bigint
    UNION
    SELECT t.article_id FROM doc_tree t JOIN sub ON t.parent_id = sub.tree_id
  )
  SELECT tree_id FROM sub
) AS tree_scope"""


def _day_starts(day: str, after: int = 0) -> str:
    """上海日历上这一天（往后 after 天）的零点。条件写成「时间 >= 零点」，按时间排的索引才用得上；写成「时间换成日期
    以后等于」，每篇都要换算一次。"""
    return f"(({day}::date + {after})::timestamp AT TIME ZONE 'Asia/Shanghai')"


def scope_clause(scope: Scope, alias: str = "a") -> tuple[str, dict]:
    parts = [f"{alias}.source_id = ANY(%(scope_ids)s)"]
    params: dict = {"scope_ids": list(scope.source_ids)}
    # 网站不展示知识星球读者帖，也不展示「图片」评论壳标题；库里仍保留。
    parts.append(site_visible_sql(alias))
    if scope.article_id is None:
        # 同一篇的重复只留主版本。指定了某一篇（「只问这篇」）时照常。
        parts.append(f"{alias}.duplicate_of IS NULL")
    if scope.company_id is not None:
        parts.append(
            f"EXISTS (SELECT 1 FROM article_mentions sm WHERE sm.article_id = {alias}.id"
            " AND sm.company_id = %(scope_company)s)"
        )
        params["scope_company"] = scope.company_id
    if scope.date_from is not None:
        parts.append(f"{alias}.published_at >= {_day_starts('%(scope_from)s')}")
        params["scope_from"] = scope.date_from
    if scope.date_to is not None:
        parts.append(f"{alias}.published_at < {_day_starts('%(scope_to)s', 1)}")
        params["scope_to"] = scope.date_to
    if isinstance(scope, LatelyFiled):
        parts.append(f"({alias}.source_id <> %(scope_filings)s OR {alias}.published_at >= %(scope_filed_from)s)")
        params |= {"scope_filings": scope.filings, "scope_filed_from": scope.filed_from}
    if scope.article_id is not None:
        parts.append(f"{alias}.id = %(scope_article)s")
        params["scope_article"] = scope.article_id
    if scope.tree_id is not None:
        parts.append(f"{alias}.id IN (SELECT tree_id FROM {TREE_SUBQUERY})")
        params["scope_tree"] = scope.tree_id
    parts.append(visible_sql(alias))
    return " AND ".join(parts), params


_CLOCK_FIELDS = """
a.raw_meta->>'create_time' AS clock_hint,
a.raw_meta->>'date_source' AS date_source,
a.raw_meta->>'time_known' AS time_known,
a.raw_meta->>'poster_name' AS poster_name,
a.raw_meta->>'poster_role' AS poster_role,
a.raw_meta->>'lead' AS lead
"""


def _owner_clause(owner_only: bool, alias: str = "") -> str:
    """作者统计和作者页只算星主原创。网友帖不进网站展示（首页也走 owner_only）。"""
    if not owner_only:
        return ""
    column = f"{alias}.raw_meta" if alias else "raw_meta"
    return f" AND coalesce({column}->>'poster_role', '') <> 'guest'"


def _shanghai_day(column: str = "published_at") -> str:
    # 与 company_months 一样，按 Asia/Shanghai 的日历日切桶。
    return f"date_trunc('day', {column} AT TIME ZONE 'Asia/Shanghai')"

def _listed(alias: str = "", *, owner_only: bool = False) -> str:
    """首页和作者页的文章：隐藏的短帖与「图片」评论壳一律不收。"""
    return (
        _owner_clause(owner_only, alias)
        + f" AND {not_comment_shell_sql(alias)}"
        + " AND "
        + visible_sql(alias)
    )


def feed_counts(conn, source_ids: list[str], *, owner_only: bool = False) -> dict:
    if not source_ids:
        return {"articles": 0, "days": 0, "undated": 0}
    extra = _listed(owner_only=owner_only)
    row = conn.execute(
        f"""
        SELECT count(*) AS articles,
               count(*) FILTER (WHERE published_at IS NULL) AS undated,
               count(DISTINCT {_shanghai_day()}) FILTER (WHERE published_at IS NOT NULL) AS days
        FROM articles
        WHERE source_id = ANY(%s) AND duplicate_of IS NULL
        {extra}
        """,
        (source_ids,),
    ).fetchone()
    return {
        "articles": int(row["articles"]),
        "undated": int(row["undated"]),
        "days": int(row["days"]),
    }


def list_day_page(conn, source_ids: list[str], limit: int, offset: int, *, owner_only: bool = False):
    """一页里的几天，以及这些天的全部文章。同一天不会被页边界切开。"""
    if not source_ids:
        return []
    extra = _listed(owner_only=owner_only)
    extra_a = _listed("a", owner_only=owner_only)
    return conn.execute(
        f"""
        WITH days AS (
          SELECT {_shanghai_day()} AS day
          FROM articles
          WHERE source_id = ANY(%s) AND duplicate_of IS NULL
            AND published_at IS NOT NULL
            {extra}
          GROUP BY 1
          ORDER BY 1 DESC
          LIMIT %s OFFSET %s
        )
        SELECT a.id, a.source_id, a.title, a.published_at, a.body_text,
               {_CLOCK_FIELDS}
        FROM articles a
        JOIN days d
          ON {_shanghai_day("a.published_at")} = d.day
        WHERE a.source_id = ANY(%s) AND a.duplicate_of IS NULL
          {extra_a}
        ORDER BY a.published_at DESC, a.id DESC
        """,
        (source_ids, limit, offset, source_ids),
    ).fetchall()


def list_undated_articles(conn, source_ids: list[str], limit: int, offset: int, *, owner_only: bool = False):
    if not source_ids:
        return []
    extra = _listed(owner_only=owner_only)
    return conn.execute(
        f"""
        SELECT id, source_id, title, published_at, body_text,
               raw_meta->>'poster_name' AS poster_name,
               raw_meta->>'poster_role' AS poster_role
        FROM articles
        WHERE source_id = ANY(%s) AND duplicate_of IS NULL
          AND published_at IS NULL
          {extra}
        ORDER BY id DESC
        LIMIT %s OFFSET %s
        """,
        (source_ids, limit, offset),
    ).fetchall()


def get_article(conn, article_id: int, source_ids: list[str]):
    """网站和接口按编号取一篇。网友帖、「图片」评论壳（hide_from_site）当作没有这篇。

    文章页、飞书目录、改动页、问库的「只问这篇」、接口和 MCP 都从这里取，判断放在这一处，
    新加一个按编号打开文章的入口不会漏掉（以前目录页 /sources/…/tree/<id> 没查，网友帖能直接读到）。
    """
    row = conn.execute(
        """
        SELECT id, source_id, title, published_at, body_md, body_text, raw_meta, content_hash,
               duplicate_of, ocr_hash, byline
        FROM articles
        WHERE id = %s AND source_id = ANY(%s)
        """,
        (article_id, source_ids),
    ).fetchone()
    if row is None or hide_from_site(row["raw_meta"], row["title"]):
        return None
    return row


def same_article_elsewhere(conn, article_id: int, duplicate_of: int | None, source_ids: list[str]):
    """同一篇的其他份：这篇是重复时给主版本，是主版本时给指向它的重复。"""
    if duplicate_of is not None:
        return conn.execute(
            f"SELECT id, source_id, true AS canonical FROM articles WHERE id = %s AND source_id = ANY(%s)"
            f" AND {site_visible_sql('')}",
            (duplicate_of, source_ids),
        ).fetchall()
    return conn.execute(
        f"""
        SELECT id, source_id, false AS canonical FROM articles
        WHERE duplicate_of = %s AND source_id = ANY(%s) AND {site_visible_sql("")}
        ORDER BY id
        """,
        (article_id, source_ids),
    ).fetchall()


def count_duplicate_groups(conn, source_ids: list[str], only: int | None = None) -> int:
    row = conn.execute(
        f"""
        SELECT count(DISTINCT d.duplicate_of) AS n
        FROM articles d JOIN articles c ON c.id = d.duplicate_of
        WHERE d.source_id = ANY(%s) AND c.source_id = ANY(%s) AND (%s::bigint IS NULL OR c.id = %s::bigint)
          AND {site_visible_sql("c")} AND {site_visible_sql("d")}
        """,
        (source_ids, source_ids, only, only),
    ).fetchone()
    return int(row["n"])


def duplicate_groups(conn, source_ids: list[str], limit: int, offset: int, only: int | None = None) -> list[dict]:
    """去重核对页：每组一个主版本和指向它的重复，最近认出的在前。站内不展示的读者帖、评论壳不列。"""
    heads = conn.execute(
        f"""
        SELECT c.id, c.title, c.source_id, c.published_at, c.body_text, max(d.duplicate_marked_at) AS marked
        FROM articles d JOIN articles c ON c.id = d.duplicate_of
        WHERE d.source_id = ANY(%s) AND c.source_id = ANY(%s) AND (%s::bigint IS NULL OR c.id = %s::bigint)
          AND {site_visible_sql("c")} AND {site_visible_sql("d")}
        GROUP BY c.id
        ORDER BY max(d.duplicate_marked_at) DESC NULLS LAST, c.published_at DESC NULLS LAST, c.id DESC
        LIMIT %s OFFSET %s
        """,
        (source_ids, source_ids, only, only, limit, offset),
    ).fetchall()
    if not heads:
        return []
    members: dict[int, list] = {}
    for row in conn.execute(
        f"""
        SELECT id, title, source_id, published_at, body_text, duplicate_of, duplicate_marked_at
        FROM articles
        WHERE duplicate_of = ANY(%s) AND source_id = ANY(%s) AND {site_visible_sql("")}
        ORDER BY id
        """,
        ([head["id"] for head in heads], source_ids),
    ).fetchall():
        members.setdefault(row["duplicate_of"], []).append(row)
    return [{"canonical": head, "duplicates": members.get(head["id"], [])} for head in heads]


def article_images(conn, article_id: int):
    """remote：research-fetch-images 下载来的外链图（对照核验不算它们，见 translate.remote_media）。"""
    return conn.execute(
        """
        SELECT original_ref, storage_path, remote
        FROM article_images
        WHERE article_id = %s
        ORDER BY id
        """,
        (article_id,),
    ).fetchall()


def media_visible(conn, storage_path: str, source_ids: list[str]) -> bool:
    """文件须仍有可打开的文章引用；共享图只要有一个合法引用就保留。

    与文章直达页一致，短帖和重复版本仍可打开；网友帖、评论壳及停用来源不可。
    不信任路径前缀：外链图片可能存于 remote/，也可能被多个来源共用。
    """
    rows = conn.execute(
        """
        SELECT a.title, a.raw_meta FROM article_images i
        JOIN articles a ON a.id = i.article_id
        JOIN sources s ON s.id = a.source_id
        WHERE i.storage_path = %s AND a.source_id = ANY(%s) AND s.enabled
        """,
        (storage_path, source_ids),
    ).fetchall()
    # 与直达页复用同一个判断，包括标题前空白和评论壳的完整数字格式。
    # 不能 LIMIT 1：第一个引用被隐藏时，后面仍可能有合法共享引用。
    if any(not hide_from_site(row["raw_meta"], row["title"]) for row in rows):
        return True
    # 视频号的封面不是哪篇文章的图，只在 linked_videos 里。
    return conn.execute(
        "SELECT 1 FROM linked_videos WHERE cover_path = %s AND cover_path <> '' AND gone = '' LIMIT 1", (storage_path,)
    ).fetchone() is not None


def article_files(conn, article_id: int):
    """跟这篇一起发的文件（researchlib.attachments）。"""
    return conn.execute(
        "SELECT original_ref, name, content_hash FROM article_files WHERE article_id = %s ORDER BY id", (article_id,)
    ).fetchall()


def visible_file(conn, digest: str, source_ids: list[str]):
    """地址里那几位哈希对着的文件。和图片一样，至少有一篇打得开的文章带着它才给。"""
    rows = conn.execute(
        """
        SELECT f.name, f.storage_path, a.title, a.raw_meta FROM article_files f
        JOIN articles a ON a.id = f.article_id
        JOIN sources s ON s.id = a.source_id
        WHERE left(f.content_hash, %s) = %s AND a.source_id = ANY(%s) AND s.enabled
        ORDER BY f.id
        """,
        (len(digest), digest, source_ids),
    ).fetchall()
    return next((row for row in rows if not hide_from_site(row["raw_meta"], row["title"])), None)


def image_ocr_texts(conn, article_id: int) -> dict[str, str]:
    """这篇本地图已经识别出的字。按内容哈希，阅读页现查，新识别的刷新就能看见。"""
    rows = conn.execute(
        """
        SELECT i.content_hash, t.text
        FROM article_images i
        JOIN image_texts t ON t.content_hash = i.content_hash
        WHERE i.article_id = %s AND btrim(t.text) <> ''
        """,
        (article_id,),
    ).fetchall()
    return {row["content_hash"]: row["text"] or "" for row in rows}


def sibling_articles(conn, source_id: str, article_id: int, parent: str):
    if parent is None:
        return []
    return conn.execute(
        """
        SELECT id, title
        FROM articles
        WHERE source_id = %s AND id <> %s AND raw_meta->>'parent' = %s
        ORDER BY title
        LIMIT 40
        """,
        (source_id, article_id, parent),
    ).fetchall()


def sample_state(conn, source_ids: list[str]) -> bool:
    """库里有文章，而且全是示例文章。每一页都要问一次：以前把这些来源的文章全数一遍（一万多篇近十毫秒），
    现在找到一篇不是示例的就停。"""
    row = conn.execute(
        """
        SELECT EXISTS (SELECT 1 FROM articles WHERE source_id = ANY(%(ids)s)) AS any_article,
               EXISTS (SELECT 1 FROM articles WHERE source_id = ANY(%(ids)s)
                       AND (raw_meta->>'sample') IS DISTINCT FROM 'true') AS real_article
        """,
        {"ids": source_ids},
    ).fetchone()
    return bool(row["any_article"]) and not row["real_article"]


def scoped_articles(conn, scope: Scope, limit: int, offset: int = 0):
    """不带检索词时，范围内的文章按时间倒序。给 JSON 接口用。"""
    if not scope.source_ids:
        return []
    where, params = scope_clause(scope)
    return conn.execute(
        f"""
        SELECT a.id, a.source_id, a.title, a.published_at, left(a.body_text, 2000) AS body_text
        FROM articles a
        WHERE {where}
        ORDER BY a.published_at DESC NULLS LAST, a.id DESC
        LIMIT %(limit)s OFFSET %(offset)s
        """,
        {"limit": limit, "offset": offset, **params},
    ).fetchall()


def count_scoped_articles(conn, scope: Scope) -> int:
    if not scope.source_ids:
        return 0
    where, params = scope_clause(scope)
    row = conn.execute(f"SELECT count(*) AS n FROM articles a WHERE {where}", params).fetchone()
    return int(row["n"])


def article_tags(conn, article_ids: list[int], per_article: int = 4) -> dict[int, list[dict]]:
    """公司标签。一带而过的不上卡片。aliases 留给卡片再筛掉开头没谈的公司。"""
    if not article_ids:
        return {}
    rows = conn.execute(
        """
        SELECT m.article_id, c.id, c.name_zh, c.name_en, c.aliases, m.depth, m.hit_count
        FROM article_mentions m
        JOIN companies c ON c.id = m.company_id
        WHERE m.article_id = ANY(%s) AND m.depth <> 'passing'
        ORDER BY m.article_id,
                 CASE m.depth WHEN 'title' THEN 0 WHEN 'whole' THEN 1 ELSE 2 END,
                 m.hit_count DESC, c.name_zh
        """,
        (article_ids,),
    ).fetchall()
    found: dict[int, list[dict]] = {}
    for row in rows:
        items = found.setdefault(row["article_id"], [])
        if len(items) < per_article:
            items.append(
                {
                    "id": row["id"],
                    "name": row["name_zh"],
                    "name_en": row["name_en"] or "",
                    "aliases": list(row["aliases"] or []),
                    "depth": row["depth"],
                }
            )
    return found


def article_mentions(conn, article_id: int):
    return conn.execute(
        """
        SELECT c.id, c.name_zh, c.ticker, c.market, m.depth, m.hit_count
        FROM article_mentions m
        JOIN companies c ON c.id = m.company_id
        WHERE m.article_id = %s
        ORDER BY CASE m.depth WHEN 'title' THEN 0 WHEN 'whole' THEN 1 WHEN 'section' THEN 2 ELSE 3 END,
                 m.hit_count DESC, c.name_zh
        """,
        (article_id,),
    ).fetchall()


def title_materials(conn, article_ids: list[int]) -> dict[int, dict]:
    """补方伟星球标题时用：正文开头和图片里的字。只在标题是空的或被省略号截断时查。"""
    if not article_ids:
        return {}
    rows = conn.execute(
        """
        SELECT id, left(body_text, 2000) AS body_text, left(coalesce(ocr_text, ''), 2000) AS ocr_text
        FROM articles
        WHERE id = ANY(%s)
        """,
        (article_ids,),
    ).fetchall()
    return {row["id"]: row for row in rows}


def digests_for(conn, article_ids: list[int]) -> dict[int, dict]:
    """只取和当前正文对得上的摘要。正文改过而摘要没重算的，当作没有。提示词版本旧的照常返回，调用方再排队重写。

    正文加图片里的字太少的也当作没有：只有「这是好文章」一句、还没识图时写的摘要只会说「无法归纳」。

    reading 是读原文要看多少个字（空白和网址不算），pictured 是图片里的字：网页拿它们定摘要摆不摆
    （routes._shown_digest）。两千字以上的不细数，反正都摆。识图以前写的摘要没讲到图里的事，图里的字不算。
    """
    from researchlib.digest import enough_text_sql

    if not article_ids:
        return {}
    rows = conn.execute(
        f"""
        SELECT d.article_id, d.summary, d.points, d.tags, d.model, d.prompt_version, d.head_only, d.ocr_hash,
               CASE WHEN length(a.body_text) < 2000
                    THEN length(regexp_replace(a.body_text, 'https?://[!-~]+|[[:space:]]+', '', 'g'))
                    ELSE length(a.body_text) END AS reading,
               CASE WHEN coalesce(d.ocr_hash, '') = '' THEN 0 ELSE length(coalesce(a.ocr_text, '')) END AS pictured
        FROM article_digests d
        JOIN articles a ON a.id = d.article_id AND a.content_hash = d.content_hash
        WHERE d.article_id = ANY(%s) AND {enough_text_sql("a")}
        """,
        (article_ids,),
    ).fetchall()
    return {row["article_id"]: row for row in rows}


def article_chunks(conn, article_id: int, *, current_only: bool = False):
    # 原文页还能定位旧译；作为当前证据导出时，用和检索相同的原文哈希核对译文。
    current = f"JOIN articles a ON a.id = c.article_id AND {current_chunk_sql()}" if current_only else ""
    return conn.execute(
        f"SELECT c.ord, c.heading, c.body, c.lang, c.anchor FROM article_chunks c {current}"
        " WHERE c.article_id = %s ORDER BY c.ord",
        (article_id,),
    ).fetchall()


def filing_folds(conn, article_id: int) -> list[dict]:
    """财报里没放进正文的章节，按先后，不带内容。没有标题的那几处带上开头几句，照它写名字。"""
    return conn.execute(
        """
        SELECT ord, after, first_page, last_page, titles,
               CASE WHEN titles = '[]'::jsonb THEN left(body_md, 300) ELSE '' END AS opening
        FROM filing_folds WHERE article_id = %s ORDER BY ord
        """,
        (article_id,),
    ).fetchall()


def filing_fold_body(conn, article_id: int, number: int) -> str | None:
    row = conn.execute(
        "SELECT body_md FROM filing_folds WHERE article_id = %s AND ord = %s", (article_id, number)).fetchone()
    return row["body_md"] if row else None


def original_chunk_count(conn, article_id: int) -> int:
    row = conn.execute(
        "SELECT count(*)::int AS n FROM article_chunks WHERE article_id = %s AND ord < 10000", (article_id,),
    ).fetchone()
    return row["n"] if row else 0


def source_stats(conn, source_ids: list[str]) -> dict[str, dict]:
    if not source_ids:
        return {}
    rows = conn.execute(
        f"""
        SELECT source_id, count(*)::int AS n, min(published_at) AS first_at, max(published_at) AS last_at
        FROM articles
        WHERE source_id = ANY(%s) AND duplicate_of IS NULL
          AND {site_visible_sql("")}
          AND {visible_sql()}
        GROUP BY source_id
        """,
        (source_ids,),
    ).fetchall()
    return {row["source_id"]: row for row in rows}


def recent_publish_times(conn, source_ids: list[str], per_source: int = 31) -> dict[str, list]:
    """每个来源最近几十篇的发布时间，新的在前。用来看平时多久发一篇、现在是不是断更了。"""
    if not source_ids:
        return {}
    rows = conn.execute(
        f"""
        SELECT source_id, published_at FROM (
          SELECT source_id, published_at,
                 row_number() OVER (PARTITION BY source_id ORDER BY published_at DESC) AS rn
          FROM articles
          WHERE source_id = ANY(%s) AND duplicate_of IS NULL AND published_at IS NOT NULL
            AND published_at <= now() + interval '1 day'
            AND {site_visible_sql("")}
            AND {visible_sql()}
        ) recent
        WHERE rn <= %s
        ORDER BY source_id, published_at DESC
        """,
        (source_ids, per_source),
    ).fetchall()
    found: dict[str, list] = {}
    for row in rows:
        found.setdefault(row["source_id"], []).append(row["published_at"])
    return found


def last_imports(conn, source_ids: list[str]) -> dict[str, dict]:
    """每个来源最近一次导入：{来源: {"at": 时间, "origin": "crawl" | "archive"}}。

    导入命令写进 app_state 的 import:<来源>。早先的记录没有 origin，当作手动导入的归档。
    """
    if not source_ids:
        return {}
    rows = conn.execute(
        "SELECT key, value, updated_at FROM app_state WHERE key = ANY(%s)",
        (["import:" + source_id for source_id in source_ids],),
    ).fetchall()
    found: dict[str, dict] = {}
    for row in rows:
        try:
            value = json.loads(row["value"] or "{}")
        except ValueError:
            value = {}
        origin = value.get("origin") if isinstance(value, dict) else None
        found[row["key"].split(":", 1)[1]] = {"at": row["updated_at"], "origin": origin or "archive"}
    return found


def latest_articles(conn, source_ids: list[str], limit: int = 3):
    if not source_ids:
        return []
    return conn.execute(
        f"""
        SELECT id, source_id, title, published_at
        FROM articles
        WHERE source_id = ANY(%s) AND duplicate_of IS NULL
          AND {site_visible_sql("")}
          AND {visible_sql()}
        ORDER BY published_at DESC NULLS LAST, id DESC
        LIMIT %s
        """,
        (source_ids, limit),
    ).fetchall()


def top_companies(conn, source_ids: list[str], limit: int = 12):
    """一组来源最常深入谈到的公司。一带而过不计。"""
    return top_companies_each(conn, [source_ids], limit)[0]


def top_companies_each(conn, groups: list[list[str]], limit: int) -> list[list[dict]]:
    """每组来源各自最常深入谈到的公司，一次查完：作者页上一位作者一组。一个来源只在一组里。"""
    found: list[list[dict]] = [[] for _ in groups]
    member = [(source_id, number) for number, group in enumerate(groups) for source_id in group]
    if not member:
        return found
    rows = conn.execute(
        f"""
        SELECT part, id, name_zh, n, last_at
        FROM (
          SELECT said.part, c.id, c.name_zh, said.n, said.last_at, row_number() OVER (
                   PARTITION BY said.part ORDER BY said.n DESC, said.last_at DESC NULLS LAST, c.name_zh) AS place
          FROM (
            SELECT g.part, m.company_id, count(*)::int AS n, max(a.published_at) AS last_at
            FROM article_mentions m
            JOIN articles a ON a.id = m.article_id AND {visible_sql("a")} AND {site_visible_sql("a")}
            JOIN unnest(%s::text[], %s::int[]) AS g (source_id, part) ON g.source_id = a.source_id
            WHERE m.depth <> 'passing'
            GROUP BY g.part, m.company_id
          ) said
          JOIN companies c ON c.id = said.company_id
        ) ranked
        WHERE place <= %s
        ORDER BY part, place
        """,
        ([one for one, _ in member], [number for _, number in member], limit),
    ).fetchall()
    for row in rows:
        found[row.pop("part")].append(row)
    return found


def matching_companies(conn, query: str, limit: int = 6):
    """检索词正好是某家公司的名字、代码或简称时，结果页顶部直达公司页。"""
    raw = (query or "").strip()
    if not raw:
        return []
    return conn.execute(
        """
        SELECT id, name_zh, ticker, market
        FROM companies
        WHERE name_zh = %(q)s
           OR lower(name_en) = lower(%(q)s)
           OR lower(coalesce(ticker, '')) = lower(%(q)s)
           OR EXISTS (
               SELECT 1 FROM unnest(aliases) AS alias
               WHERE alias = %(q)s
                  OR (lower(alias) = lower(%(foldable)s::text) AND alias <> ALL(%(case_sensitive)s))
           )
           OR (char_length(%(q)s) >= 2 AND position(%(q)s in name_zh) > 0)
        ORDER BY (name_zh = %(q)s) DESC, name_zh
        LIMIT %(limit)s
        """,
        {
            "q": raw,
            # 只补检索也会认的小写别名。JD、LI 和中英混写的 B站 等仍按登记写法匹配。
            "foldable": raw if not is_cjk_alias(raw) and latin_casefold(raw) else None,
            "case_sensitive": list(CASE_SENSITIVE_LATIN),
            "limit": limit,
        },
    ).fetchall()


def day_offset(conn, source_ids: list[str], day, *, owner_only: bool = False) -> int:
    """比 day 新的有日期的天数。用来把「跳到某天」换成页码。"""
    if not source_ids:
        return 0
    row = conn.execute(
        f"""
        SELECT count(DISTINCT {_shanghai_day()}) AS n
        FROM articles
        WHERE source_id = ANY(%s) AND duplicate_of IS NULL
          AND published_at >= {_day_starts("%s", 1)}
          {_listed(owner_only=owner_only)}
        """,
        (source_ids, day),
    ).fetchone()
    return int(row["n"])


def nearest_day(conn, source_ids: list[str], day, *, owner_only: bool = False):
    """不晚于 day 的最近一个有文章的日子。"""
    if not source_ids:
        return None
    row = conn.execute(
        f"""
        SELECT (max(published_at) AT TIME ZONE 'Asia/Shanghai')::date AS d
        FROM articles
        WHERE source_id = ANY(%s) AND duplicate_of IS NULL
          AND published_at < {_day_starts("%s", 1)}
          {_listed(owner_only=owner_only)}
        """,
        (source_ids, day),
    ).fetchone()
    return row["d"]


def articles_on_day(conn, scope: Scope):
    """某一天、当前范围内的文章。带上钟点线索，卡片才能把 00:00 还原成真实时分。"""
    if not scope.source_ids:
        return []
    where, params = scope_clause(scope)
    return conn.execute(
        f"""
        SELECT a.id, a.source_id, a.title, a.published_at, a.created_at, a.body_text,
               {_CLOCK_FIELDS}
        FROM articles a
        WHERE {where}
          AND a.published_at IS NOT NULL
        ORDER BY a.published_at DESC, a.id DESC
        """,
        params,
    ).fetchall()


def neighbor_days(conn, scope: Scope, day: date) -> tuple[date | None, date | None]:
    """同一范围内，这一天的前一个和后一个有文章的日子。"""
    bare = Scope(source_ids=list(scope.source_ids), company_id=scope.company_id)
    if not bare.source_ids:
        return None, None
    where, params = scope_clause(bare)
    previous = conn.execute(
        f"""
        SELECT (max(a.published_at) AT TIME ZONE 'Asia/Shanghai')::date AS d
        FROM articles a
        WHERE {where}
          AND a.published_at < {_day_starts("%(day)s")}
        """,
        {**params, "day": day},
    ).fetchone()
    following = conn.execute(
        f"""
        SELECT (min(a.published_at) AT TIME ZONE 'Asia/Shanghai')::date AS d
        FROM articles a
        WHERE {where}
          AND a.published_at >= {_day_starts("%(day)s", 1)}
        """,
        {**params, "day": day},
    ).fetchone()
    return previous["d"], following["d"]


def day_answer(conn, form: dict, source_ids: list[str], company_id: int | None, ignore: tuple[str, ...] = ()):
    """按天那一页问过的「这一天讲了什么」（ask_forms 的 day）：同一天、同一范围最新写好的一篇。

    ignore 是不进按天的来源（飞书文库、公司财报）：从按天页问的时候范围里有它们，按天页自己的范围里没有，
    比来源时不算这一处差别。
    """
    return conn.execute(
        """
        SELECT id, answer, citations, created_at, coalesce(stats, '{}'::jsonb) ? 'arranged' AS arranged
        FROM llm_answers
        WHERE status = 'done' AND scope->'form' = %(form)s::jsonb
          AND coalesce(scope->>'unlisted', '') <> 'true'
          AND scope->>'date_from' IS NULL AND scope->>'date_to' IS NULL AND scope->>'tree_id' IS NULL
          AND scope->>'company_id' IS NOT DISTINCT FROM %(company)s::text
          AND scope->'source_ids' @> %(required)s::jsonb
          AND scope->'source_ids' <@ %(allowed)s::jsonb
        ORDER BY created_at DESC, id DESC
        LIMIT 1
        """,
        {
            "form": json.dumps(form),
            "company": company_id,
            "required": json.dumps(source_ids),
            "allowed": json.dumps([*source_ids, *ignore]),
        },
    ).fetchone()


def day_article_page(conn, source_ids: list[str], day: date, limit: int, offset: int) -> tuple[list, int]:
    """同一次数据库快照取可见文章总数和这一页。越过末页也返回完整计数。"""
    where, params = scope_clause(Scope(source_ids=source_ids))
    rows = conn.execute(
        f"""
        WITH visible AS MATERIALIZED (
            SELECT a.id, a.published_at FROM articles a WHERE {where}
              AND a.published_at >= {_day_starts("%(day)s")}
              AND a.published_at < {_day_starts("%(day)s", 1)}
        ), page AS (
            SELECT id FROM visible ORDER BY published_at DESC, id DESC
            LIMIT %(limit)s OFFSET %(offset)s
        )
        SELECT totals.total, a.id, a.source_id, a.title, a.published_at, left(a.body_text, 2000) AS body_text
        FROM (SELECT count(*) AS total FROM visible) totals
        LEFT JOIN page ON true
        LEFT JOIN articles a ON a.id = page.id
        ORDER BY a.published_at DESC, a.id DESC
        """,
        {**params, "day": day, "limit": limit, "offset": offset},
    ).fetchall()
    return [row for row in rows if row["id"] is not None], rows[0]["total"]


def company_author_counts(conn, company_id: int, source_ids: list[str]):
    return conn.execute(
        f"""
        SELECT a.source_id, count(*)::int AS n
        FROM article_mentions m
        JOIN articles a ON a.id = m.article_id AND {visible_sql("a")} AND {site_visible_sql("a")}
        WHERE m.company_id = %s AND a.source_id = ANY(%s)
        GROUP BY a.source_id
        """,
        (company_id, source_ids),
    ).fetchall()


def expire_stale_answers(conn) -> int:
    """问库整合超过 ASK_RUNNING_TIMEOUT_S（默认 600 秒）还在 running：标成出错，页面上出「再来一遍」。

    这个进程里还排着队或正在整合的不算（``ask.active_ids``，审核 R3）：它们自己会写回结果或错误。
    以前排队的也被标成出错，轮到时照样跑完，读者照提示再点一次就跑两遍。
    """
    import os

    from researchlib.ask import active_ids

    raw = os.environ.get("ASK_RUNNING_TIMEOUT_S", "").strip()
    cap = int(raw) if raw.isdigit() and int(raw) > 0 else 600
    rows = conn.execute(
        "UPDATE llm_answers SET status = 'error', error = %s, answer = '',"
        " stats = coalesce(stats, '{}'::jsonb) - 'progress', updated_at = now()"
        " WHERE status = 'running' AND updated_at < now() - make_interval(secs => %s)"
        " AND NOT (id = ANY(%s)) RETURNING id",
        (f"处理超过 {cap // 60} 分钟，已停止，请重试。", cap, active_ids()),
    ).fetchall()
    if rows:
        conn.commit()
    return len(rows)


def visible_article_ids(conn, article_ids, source_ids: list[str]) -> set[int]:
    """这几篇里网站现在还展示的：来源启用、不是网友帖或「图片」评论壳。和 get_article 一个口径。

    问库回答、补的「漏了的文章」存的是当时的编号和原文，之后文章可能被隐藏、来源可能停用，展示前用它再筛一遍。
    """
    ids = sorted({int(item) for item in article_ids if item is not None})
    if not ids or not source_ids:
        return set()
    rows = conn.execute(
        f"SELECT id FROM articles WHERE id = ANY(%s) AND source_id = ANY(%s) AND {site_visible_sql('')}",
        (ids, list(source_ids)),
    ).fetchall()
    return {row["id"] for row in rows}


def title_rows(conn, article_ids: list[int]):
    """按现在的库取这几篇的标题，给 display_titles 用。"""
    if not article_ids:
        return []
    return conn.execute(
        "SELECT id, source_id, title, published_at FROM articles WHERE id = ANY(%s)",
        (sorted(set(article_ids)),),
    ).fetchall()


def article_answers(conn, article_id: int, limit: int = 30) -> list[dict]:
    """只看这一篇问过的，最近问的在前；同一个问题只留最后一次。文章页把它们摆回当时问的那一句旁边，不在这里取正文。"""
    return conn.execute(
        """
        SELECT id, question, form, status, created_at
        FROM (
          SELECT DISTINCT ON (question, scope->'form') id, question, scope->'form' AS form, status, created_at
          FROM llm_answers
          WHERE scope->>'article_id' = %s AND status <> 'error' AND coalesce(scope->>'chat', '') <> 'true'
            AND coalesce(scope->>'unlisted', '') <> 'true'
          ORDER BY question, scope->'form', created_at DESC, id DESC
        ) latest
        ORDER BY created_at DESC, id DESC
        LIMIT %s
        """,
        (str(article_id), limit),
    ).fetchall()


def main_company(conn, article_id: int) -> dict | None:
    """这篇主要讲的那家公司：写在标题里，或者提到的次数是第二名的两倍以上。一篇写好几家、分不出主次的是 None。"""
    rows = conn.execute(
        """
        SELECT m.company_id, c.name_zh AS name, m.depth, m.hit_count
        FROM article_mentions m
        JOIN companies c ON c.id = m.company_id
        WHERE m.article_id = %s AND m.depth <> 'passing'
        ORDER BY (m.depth = 'title') DESC, m.hit_count DESC, m.company_id
        LIMIT 2
        """,
        (article_id,),
    ).fetchall()
    if not rows:
        return None
    first, second = rows[0], rows[1] if len(rows) > 1 else None
    if second and (first["depth"] == second["depth"] == "title" or (
        first["depth"] != "title" and first["hit_count"] < 2 * second["hit_count"]
    )):
        return None
    return first


def article_subject(conn, article_id: int, source_ids: list[str]) -> dict | None:
    """这篇主要讲的那家公司（main_company），和写过它的：by_author 是同一位作者认真写过它的篇数，authors 是一共几位
    作者写过。"""
    first = main_company(conn, article_id)
    if first is None:
        return None
    counts = conn.execute(
        f"""
        SELECT count(DISTINCT s.author) AS authors,
               count(*) FILTER (WHERE s.author = (
                 SELECT mine.author FROM articles me JOIN sources mine ON mine.id = me.source_id WHERE me.id = %s
               )) AS by_author
        FROM article_mentions m
        JOIN articles a ON a.id = m.article_id
        JOIN sources s ON s.id = a.source_id
        WHERE m.company_id = %s AND m.depth <> 'passing' AND a.duplicate_of IS NULL
          AND a.source_id = ANY(%s) AND {site_visible_sql('a')}
        """,
        (article_id, first["company_id"], list(source_ids)),
    ).fetchone()
    return {"id": first["company_id"], "name": first["name"], **counts}


def recent_answers(conn, limit: int, offset: int = 0, without: Iterable[str] = ()):
    """问过的问题。同一个问题、同一个范围问了好几遍的只列一次，按最后一次问的时间排；
    其中有写完的就链到最近写完的那次，不链到重启时中断的那几次。

    opening 是回答开头，cited 是回答里引用了的文章编号：后来被隐藏的，列表里也不能露出转述它的话。
    出处一条几百 KB，只在这一页的几十条上拆（latest 里不碰它）。
    阅读页侧栏的多轮对话记在同一张表里（scope.chat），不进这个列表，免得把问库页刷满；
    试写用的（scope.unlisted）也不进。without 里的几种问法不列：首页只有四条，不让文章页上的零碎问题占满。
    """
    expire_stale_answers(conn)
    return conn.execute(
        """
        WITH latest AS (
          SELECT DISTINCT ON (question, scope) id,
                 max(created_at) OVER (PARTITION BY question, scope) AS asked_at
          FROM llm_answers
          WHERE coalesce(scope->>'chat', '') <> 'true' AND coalesce(scope->>'unlisted', '') <> 'true'
            AND coalesce(scope->'form'->>'id', '') <> ALL(%s)
          ORDER BY question, scope, status = 'done' DESC, created_at DESC, id DESC
        ), page AS (
          SELECT id, asked_at FROM latest ORDER BY asked_at DESC, id DESC LIMIT %s OFFSET %s
        )
        SELECT a.id, a.question, a.scope, a.status, a.created_at, left(a.answer, 1500) AS opening,
               jsonb_path_query_array(a.citations, '$[*] ? (@.cited == true).article_id') AS cited
        FROM page
        JOIN llm_answers a ON a.id = page.id
        ORDER BY page.asked_at DESC, a.id DESC
        """,
        (list(without), limit, offset),
    ).fetchall()


def get_answer(conn, answer_id: int):
    expire_stale_answers(conn)
    return conn.execute(
        """
        SELECT id, question, scope, answer, citations, model, status, error, terms, stats, created_at, updated_at
        FROM llm_answers
        WHERE id = %s
        """,
        (answer_id,),
    ).fetchone()


def company_titles(conn, company_ids) -> dict[int, str]:
    """这几家公司的中文名。"""
    ids = sorted({int(item) for item in company_ids if item is not None})
    if not ids:
        return {}
    rows = conn.execute("SELECT id, name_zh FROM companies WHERE id = ANY(%s)", (ids,)).fetchall()
    return {row["id"]: row["name_zh"] for row in rows}


def company_names(conn, source_ids: list[str]) -> list[str]:
    """公司表里的中文名，写得多的在前。搜索页那几句现成的问法填空时的候选。"""
    rows = conn.execute(
        """
        SELECT c.name_zh
        FROM companies c
        LEFT JOIN article_mentions m ON m.company_id = c.id AND m.depth <> 'passing'
        LEFT JOIN articles a ON a.id = m.article_id AND a.source_id = ANY(%s)
        GROUP BY c.id
        ORDER BY count(a.id) DESC, c.name_zh
        """,
        (source_ids,),
    ).fetchall()
    return [row["name_zh"] for row in rows]


def list_companies(conn, source_ids: list[str]):
    """公司列表。问库里问到才添的（asked_at）不列，从检索和问库的引用照样点得到它的公司页。"""
    return conn.execute(
        f"""
        SELECT c.id, c.ticker, c.name_zh, c.name_en, c.market, c.aliases,
               coalesce(said.mentions, 0) AS mentions, coalesce(said.deep, 0) AS deep, said.last_at
        FROM companies c
        LEFT JOIN (
          SELECT m.company_id, count(*)::int AS mentions,
                 count(*) FILTER (WHERE m.depth <> 'passing')::int AS deep,
                 max(a.published_at) AS last_at
          FROM article_mentions m
          JOIN articles a ON a.id = m.article_id AND {visible_sql("a")}
            AND {site_visible_sql("a")} AND a.source_id = ANY(%s)
          GROUP BY m.company_id
        ) said ON said.company_id = c.id
        WHERE c.asked_at IS NULL
        ORDER BY coalesce(said.mentions, 0) DESC, c.name_zh
        """,
        (source_ids,),
    ).fetchall()


def get_company(conn, company_id: int):
    return conn.execute(
        """
        SELECT id, ticker, name_zh, name_en, market, aliases, alias_rules
        FROM companies
        WHERE id = %s
        """,
        (company_id,),
    ).fetchone()


def companies_by_id(conn) -> dict[int, dict]:
    """全部公司，连问库里问到才添的（asked_at）也在：财报区列的是财报，收了谁的就有谁。"""
    rows = conn.execute("SELECT id, ticker, name_zh, name_en, market, aliases FROM companies").fetchall()
    return {row["id"]: row for row in rows}


def company_depth_counts(conn, company_id: int, source_ids: list[str]):
    return conn.execute(
        f"""
        SELECT m.depth, count(*)::int AS n
        FROM article_mentions m
        JOIN articles a ON a.id = m.article_id AND {visible_sql("a")} AND {site_visible_sql("a")}
        WHERE m.company_id = %s AND a.source_id = ANY(%s)
        GROUP BY m.depth
        """,
        (company_id, source_ids),
    ).fetchall()


def company_months(conn, company_id: int, source_ids: list[str]):
    return conn.execute(
        f"""
        SELECT to_char(
                 date_trunc('month', a.published_at AT TIME ZONE 'Asia/Shanghai'),
                 'YYYY-MM'
               ) AS ym,
               count(*)::int AS n
        FROM article_mentions m
        JOIN articles a ON a.id = m.article_id AND {visible_sql("a")} AND {site_visible_sql("a")}
        WHERE m.company_id = %s
          AND a.source_id = ANY(%s)
          AND a.published_at IS NOT NULL
        GROUP BY 1
        ORDER BY 1
        """,
        (company_id, source_ids),
    ).fetchall()


def _depth_filter(depth: str | None) -> tuple[str, tuple]:
    """depth：None 全部；'deep' 标题、全文、单节；其余是某一种深度。"""
    if depth is None:
        return "", ()
    if depth == "deep":
        return " AND m.depth <> 'passing'", ()
    return " AND m.depth = %s", (depth,)


def count_company_articles(conn, company_id: int, source_ids: list[str], depth: str | None) -> int:
    clause, extra = _depth_filter(depth)
    row = conn.execute(
        f"""
        SELECT count(*) AS n
        FROM article_mentions m
        JOIN articles a ON a.id = m.article_id AND {visible_sql("a")} AND {site_visible_sql("a")}
        WHERE m.company_id = %s
          AND a.source_id = ANY(%s){clause}
        """,
        (company_id, source_ids, *extra),
    ).fetchone()
    return int(row["n"])


def company_articles(conn, company_id: int, source_ids: list[str], depth: str | None, limit: int, offset: int):
    clause, extra = _depth_filter(depth)
    return conn.execute(
        f"""
        SELECT a.id, a.title, a.published_at, a.source_id, m.depth, m.hit_count,
               left(a.body_text, 20000) AS body_text, left(coalesce(a.ocr_text, ''), 8000) AS ocr_text,
               {_CLOCK_FIELDS}
        FROM article_mentions m
        JOIN articles a ON a.id = m.article_id AND {visible_sql("a")} AND {site_visible_sql("a")}
        WHERE m.company_id = %s
          AND a.source_id = ANY(%s){clause}
        ORDER BY a.published_at DESC NULLS LAST, a.id DESC
        LIMIT %s OFFSET %s
        """,
        (company_id, source_ids, *extra, limit, offset),
    ).fetchall()


# 正则里要转义的字符，和 retrieval._literal_sql 同一套（Postgres 的 ARE）。
_REGEX_SPECIAL = re.compile(r"([\\^$.|?*+()\[\]{}])")


def company_regex(company: dict) -> str:
    """这家公司的中文名、英文名、代码、别名合成一个正则，给 SQL 的 ~* 用。

    口径和检索数公司名一样（retrieval._literal_sql）：中文按字面，英文按词边界、不分大小写；不到两个字的不要。
    """
    forms = [company.get(field) or "" for field in ("name_zh", "name_en", "ticker")]
    forms += list(company.get("aliases") or ())
    parts = []
    for form in sorted({form.strip() for form in forms if len(form.strip()) >= 2}, key=lambda f: (-len(f), f)):
        escaped = _REGEX_SPECIAL.sub(r"\\\1", form)
        parts.append(escaped if is_cjk_alias(form) else r"(?<![A-Za-z0-9])" + escaped + r"(?![A-Za-z0-9])")
    return "|".join(parts)


# 每个来源多取这么多篇：去掉 AI 报告里的段落以后名次会往后掉，好有别的补上。
READING_SPARE = 3


def company_reading(
    conn, company_id: int, source_ids: list[str], *, min_chars: int = 1500, per_source: int = 2, limit: int = 40
) -> list[dict]:
    """「先读这几篇」的候选：深入谈到这家公司的长文，按「谈到这家公司、又讲机制的段落」有几段排。

    只数正文里写着这家公司（名字、代码、别名）的段落：以前按整篇讲机制的段落数排，几百上千段的汇编长文
    （行业研究、案例合集）放到哪家公司都排第一，每家公司的「先读这几篇」都是那几篇。
    段落分只认现在的提示词版本、正文没改过的（指纹对得上）；正文太短的（短帖）不要；一段都没有的不要。
    每个来源只取前 per_source 篇再截 limit：页面每位作者只列两篇，以前先截 40 篇，苹果的前 40 篇全是
    Stratechery，别的作者一篇都排不进来。
    产品名不数：数上抖音、淘宝以后，讲视频号能赚多少钱、讲拼多多低价的那几篇排到字节跳动、阿里最前面。
    作者贴出来的 AI 研究报告（own_words）里的段落不数：苹果排第一的以前是 Thompson 贴的几份样例报告，82 段。
    另成一栏、写公司多是说好的（bylines）段落折半算：这个来源别的文章讲得差不多，就先给别的。整栏不要的话，科大讯飞换上来
    的两篇各只有两段讲到它（12-26 在正式库上比过）。
    """
    from researchlib.mechanism import PROMPT_VERSION, chunk_hash_sql

    company = conn.execute(
        "SELECT name_zh, name_en, ticker, aliases FROM companies WHERE id = %s", (company_id,)
    ).fetchone()
    pattern = company_regex(dict(company)) if company is not None else ""
    if not pattern:
        return []
    rows = conn.execute(
        f"""
        SELECT * FROM (
        SELECT a.id, a.title, a.published_at, a.source_id, a.byline, m.depth, k.mechanism_chunks, k.mechanism_ords,
               left(a.body_text, 2000) AS body_text, {_CLOCK_FIELDS},
               row_number() OVER (
                 PARTITION BY a.source_id
                 ORDER BY k.mechanism_chunks * CASE WHEN a.byline = '' THEN 2 ELSE 1 END DESC,
                          a.published_at DESC NULLS LAST, a.id DESC
               ) AS source_rank
        FROM article_mentions m
        JOIN articles a ON a.id = m.article_id AND {visible_sql("a")} AND {site_visible_sql("a")}
        CROSS JOIN LATERAL (
          SELECT count(*)::int AS mechanism_chunks, array_agg(c.ord) AS mechanism_ords
          FROM chunk_mechanism cm
          JOIN article_chunks c ON c.article_id = cm.article_id AND c.ord = cm.ord
          WHERE cm.article_id = a.id AND cm.score = 2 AND cm.prompt_version = %s
            AND cm.chunk_hash = {chunk_hash_sql("c")}
            AND (c.heading || ' ' || c.body) ~* %s
          OFFSET 0
        ) k
        WHERE m.company_id = %s AND a.source_id = ANY(%s) AND m.depth IN ('title', 'whole')
          AND length(a.body_text) >= %s AND k.mechanism_chunks > 0
        ) ranked
        WHERE source_rank <= %s
        ORDER BY published_at DESC NULLS LAST, id DESC
        """,
        (PROMPT_VERSION, pattern, company_id, source_ids, min_chars, per_source + READING_SPARE),
    ).fetchall()
    blocks = [{"article_id": row["id"], "ord": ord_} for row in rows for ord_ in row.pop("mechanism_ords")]
    own = Counter(block["article_id"] for block in without_reports(conn, blocks))
    ranks: Counter[str] = Counter()
    picked = []
    for row in sorted(rows, key=lambda row: -own[row["id"]] * (1 if row["byline"] else 2)):
        ranks[row["source_id"]] += 1
        if own[row["id"]] and ranks[row["source_id"]] <= per_source:
            picked.append({**row, "mechanism_chunks": own[row["id"]]})
    return picked[:limit]


def company_month_depths(conn, company_id: int, source_ids: list[str]):
    """按月：深入（标题、全文、单节）和一带而过各几篇。图表用。"""
    return conn.execute(
        f"""
        SELECT to_char(date_trunc('month', a.published_at AT TIME ZONE 'Asia/Shanghai'), 'YYYY-MM') AS ym,
               count(*) FILTER (WHERE m.depth <> 'passing')::int AS deep,
               count(*) FILTER (WHERE m.depth = 'passing')::int AS passing
        FROM article_mentions m
        JOIN articles a ON a.id = m.article_id AND {visible_sql("a")} AND {site_visible_sql("a")}
        WHERE m.company_id = %s AND a.source_id = ANY(%s) AND a.published_at IS NOT NULL
        GROUP BY 1
        ORDER BY 1
        """,
        (company_id, source_ids),
    ).fetchall()


def company_source_stats(conn, company_id: int, source_ids: list[str]):
    """每个来源谈这家公司：深入几篇、一共几篇、最近一次深入。"""
    return conn.execute(
        f"""
        SELECT a.source_id,
               count(*)::int AS total,
               count(*) FILTER (WHERE m.depth <> 'passing')::int AS deep,
               max(a.published_at) FILTER (WHERE m.depth <> 'passing') AS last_deep,
               max(a.published_at) AS last_at
        FROM article_mentions m
        JOIN articles a ON a.id = m.article_id AND {visible_sql("a")} AND {site_visible_sql("a")}
        WHERE m.company_id = %s AND a.source_id = ANY(%s)
          AND {site_visible_sql("a")}
        GROUP BY a.source_id
        """,
        (company_id, source_ids),
    ).fetchall()


def company_cards(conn, company_ids: list[int], source_ids: list[str], months: int = 24) -> dict[int, dict]:
    """持仓和观察卡片：深入篇数、全部篇数、最近一次深入的文章、近几个月按月深入篇数、各来源深入篇数。"""
    if not company_ids or not source_ids:
        return {}
    cards: dict[int, dict] = {
        company_id: {"deep": 0, "total": 0, "latest": None, "months": [], "by_source": {}}
        for company_id in company_ids
    }
    for row in conn.execute(
        f"""
        SELECT m.company_id, a.source_id,
               count(*)::int AS total,
               count(*) FILTER (WHERE m.depth <> 'passing')::int AS deep
        FROM article_mentions m
        JOIN articles a ON a.id = m.article_id AND {visible_sql("a")} AND {site_visible_sql("a")}
        WHERE m.company_id = ANY(%s) AND a.source_id = ANY(%s)
        GROUP BY m.company_id, a.source_id
        """,
        (company_ids, source_ids),
    ).fetchall():
        card = cards[row["company_id"]]
        card["total"] += row["total"]
        card["deep"] += row["deep"]
        if row["deep"]:
            card["by_source"][row["source_id"]] = row["deep"]
    for row in conn.execute(
        f"""
        SELECT DISTINCT ON (m.company_id) m.company_id, a.id, a.title, a.published_at, a.source_id, m.depth
        FROM article_mentions m
        JOIN articles a ON a.id = m.article_id AND {visible_sql("a")} AND {site_visible_sql("a")}
        WHERE m.company_id = ANY(%s) AND a.source_id = ANY(%s)
          AND m.depth <> 'passing' AND a.published_at IS NOT NULL
        ORDER BY m.company_id, a.published_at DESC, a.id DESC
        """,
        (company_ids, source_ids),
    ).fetchall():
        cards[row["company_id"]]["latest"] = row
    for row in conn.execute(
        f"""
        SELECT m.company_id,
               to_char(date_trunc('month', a.published_at AT TIME ZONE 'Asia/Shanghai'), 'YYYY-MM') AS ym,
               count(*)::int AS deep
        FROM article_mentions m
        JOIN articles a ON a.id = m.article_id AND {visible_sql("a")} AND {site_visible_sql("a")}
        WHERE m.company_id = ANY(%s) AND a.source_id = ANY(%s) AND m.depth <> 'passing'
          AND a.published_at >= date_trunc('month', now()) - make_interval(months => %s)
        GROUP BY 1, 2
        """,
        (company_ids, source_ids, months - 1),
    ).fetchall():
        cards[row["company_id"]]["months"].append({"ym": row["ym"], "deep": row["deep"], "passing": 0})
    return cards


def article_stances(conn, article_ids: list[int]) -> dict[int, list[dict]]:
    """这几篇文章各对哪些公司下了判断。正文或识图改过、还没重抽的旧判断不算。谈得多的公司排前面。"""
    from researchlib.view_freshness import CURRENT_INPUT_SQL
    from researchlib.views import REAL_VIEW_SQL

    if not article_ids:
        return {}
    rows = conn.execute(
        f"""
        SELECT v.article_id, v.company_id, c.name_zh, v.stance, v.judgment, v.speaker, a.source_id, a.byline
        FROM company_views v
        JOIN articles a ON a.id = v.article_id
        JOIN companies c ON c.id = v.company_id
        LEFT JOIN article_mentions m ON m.article_id = v.article_id AND m.company_id = v.company_id
        WHERE v.article_id = ANY(%s) AND {REAL_VIEW_SQL} AND {CURRENT_INPUT_SQL}
        ORDER BY v.article_id,
                 CASE m.depth WHEN 'title' THEN 0 WHEN 'whole' THEN 1 ELSE 2 END,
                 m.hit_count DESC NULLS LAST, c.name_zh
        """,
        (article_ids,),
    ).fetchall()
    found: dict[int, list[dict]] = {}
    for row in rows:
        found.setdefault(row["article_id"], []).append(row)
    return found


def companies_by_name(conn, names: list[str]) -> dict[str, dict]:
    if not names:
        return {}
    rows = conn.execute(
        "SELECT id, ticker, name_zh, name_en, market, aliases FROM companies WHERE name_zh = ANY(%s)",
        (names,),
    ).fetchall()
    return {row["name_zh"]: row for row in rows}


def get_translation(conn, article_id: int) -> dict | None:
    return conn.execute(
        """
        SELECT article_id, content_hash, title_zh, body_html, body_text, complete, origin, segments, provenance
        FROM article_translations
        WHERE article_id = %s AND lang = 'zh'
        """,
        (article_id,),
    ).fetchone()
