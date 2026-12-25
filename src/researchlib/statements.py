"""拿 AI 读文章时写下的短句去找原文。

每篇文章读过一遍以后，库里留着两样短句：摘要的几条要点（article_digests.points）、对每家公司的一句判断
（company_views.judgment）。它们用平常话说作者讲了什么，和读者打的问题是同一种说法；原文常常在打比方、举例子、接着
上一段说，离问题远。问「苹果用户为什么不愿意换安卓」，讲 iMessage、Apple Pay 把美国人留住的那一段没写「不愿意」，也没写
「换」，按词、按意思都排不上来。先拿问题找最近的短句，再落到那一篇里离这句最近的一段原文。

短句只用来找，页面上照旧只摆原文。不调大模型：短句是早就写好的，向量由本机的 bge-m3 算，跟着短句一起存（sync），
research-embed 补漏下的。表在 embeddings.ensure_schema 里建，没装 pgvector、没配向量服务的照旧，不出错。
"""

from __future__ import annotations

from dataclasses import dataclass

from researchlib import embeddings
from researchlib.chunks import current_chunk_sql

# 取最近的多少句，和问题的相似度至少多少。再远的多半是库里没写到问的那件事，最近的一句也不相干：读过一百多段换进来的，
# 0.63 以上大多说的就是那件事，0.6 以下大多不是。
NEAREST = 40
NEAR = 0.62

# 库里现有的短句：哪一篇、哪一种（point 是第 n 条要点，view 是对第 n 号公司的判断）、写的什么。
SOURCE = """
    SELECT d.article_id, 'point' AS kind, p.n, btrim(p.said) AS said
    FROM article_digests d
    CROSS JOIN LATERAL jsonb_array_elements_text(d.points) WITH ORDINALITY AS p(said, n)
    WHERE btrim(p.said) <> ''
    UNION ALL
    SELECT v.article_id, 'view', v.company_id, btrim(v.judgment)
    FROM company_views v WHERE v.about AND btrim(v.judgment) <> ''
"""


@dataclass(frozen=True)
class Told:
    """哪一句短句落到了这一段。"""

    said: str
    kind: str
    n: int


def ready(conn) -> bool:
    return conn.execute("SELECT to_regclass('statement_embeddings') IS NOT NULL AS there").fetchone()["there"]


def nearest(conn, kind: str, vector: str, where: str, params: dict, model: str) -> dict[tuple[int, int], Told]:
    """离问题最近的几句落到哪几段原文：（文章, 块号）→ Told，近的在前。同一段有好几句的取最近的。

    where、params 是范围（queries.scope_clause，文章表叫 a）。短句几万条，先全部算一遍距离，够近的才去看在不在范围里，
    只要几十毫秒，不走近似索引。落到那一篇里离短句和问题加起来最近的一段，比只看离短句近，落得准；有译文的不落到英文原文上。
    """
    rows = conn.execute(
        f"""
        WITH near AS MATERIALIZED (
            SELECT s.article_id, s.kind, s.n, s.embedding <=> %(qv)s::{kind} AS dist
            FROM statement_embeddings s
            WHERE s.model = %(embedding_model)s AND s.embedding <=> %(qv)s::{kind} <= {1 - NEAR}
        )
        SELECT k.article_id, k.kind, k.n, k.said, l.ord
        FROM (
            SELECT s.*, listed.dist, EXISTS (
                SELECT 1 FROM article_chunks t WHERE t.article_id = s.article_id AND t.lang = 'zh') AS translated
            FROM (
                SELECT near.* FROM near
                WHERE EXISTS (SELECT 1 FROM articles a WHERE a.id = near.article_id AND {where} OFFSET 0)
                ORDER BY near.dist
                LIMIT {NEAREST}
            ) listed
            JOIN statement_embeddings s USING (article_id, kind, n)
        ) k
        CROSS JOIN LATERAL (
            SELECT e.ord, {embeddings.fresh_embedding_sql()} AS fresh
            FROM chunk_embeddings e
            JOIN article_chunks c ON c.article_id = e.article_id AND c.ord = e.ord
            JOIN articles a ON a.id = e.article_id
            WHERE e.article_id = k.article_id AND e.model = %(embedding_model)s AND {current_chunk_sql()}
                AND (c.lang <> '' OR NOT k.translated)
            ORDER BY e.embedding <=> (k.embedding + %(qv)s::{kind})
            LIMIT 1
        ) l
        WHERE l.fresh
        ORDER BY k.dist
        """,
        {**params, "qv": vector, "embedding_model": model},
    ).fetchall()
    found: dict[tuple[int, int], Told] = {}
    for row in rows:
        found.setdefault((row["article_id"], row["ord"]), Told(row["said"], row["kind"], row["n"]))
    return found


# —— 向量跟着短句走 ——


def sync(conn, article_id: int) -> int:
    """这篇的摘要、判断刚写好，在提交之前调：短句和它的向量一起提交。返回算了几句。

    向量服务连不上时照常提交短句，缺的留给 research-embed：写摘要花过模型钱，不因为这个退回。
    """
    if not embeddings.enabled() or embeddings.sync_paused() or not ready(conn):
        return 0
    try:
        return _fill(conn, "AND s.article_id = %(article)s", {"article": article_id})
    except embeddings.EmbeddingError as exc:
        embeddings.pause_sync()
        embeddings.logger.warning("第 %s 篇的短句没算上向量，留给 research-embed：%s", article_id, exc)
        return 0


def backfill(conn) -> int:
    """全库的短句都配齐向量：缺的、字变了的、换了模型的重算，没有了的删掉。算一批提交一批。返回算了几句。"""
    if not ready(conn):
        return 0
    return _fill(conn, "", {}, commit=True)


def _fill(conn, one: str, params: dict, *, commit: bool = False) -> int:
    model, kind = embeddings.model_name(), embeddings.column_type(conn)
    conn.execute(
        f"""
        DELETE FROM statement_embeddings s
        WHERE NOT EXISTS (
            SELECT 1 FROM ({SOURCE}) now WHERE now.article_id = s.article_id AND now.kind = s.kind AND now.n = s.n
        ) {one}
        """, params)
    rows = conn.execute(
        f"""
        SELECT s.article_id, s.kind, s.n, s.said
        FROM ({SOURCE}) s
        LEFT JOIN statement_embeddings e ON e.article_id = s.article_id AND e.kind = s.kind AND e.n = s.n
        WHERE (e.article_id IS NULL OR e.said <> s.said OR e.model <> %(model)s) {one}
        ORDER BY s.article_id DESC, s.kind, s.n
        """, {**params, "model": model}).fetchall()
    if commit:
        conn.commit()
    done = 0
    for start in range(0, len(rows), embeddings.BATCH):
        pairs = embeddings.embed_each(rows[start : start + embeddings.BATCH], lambda row: row["said"], _skip)
        with conn.cursor() as cur:
            cur.executemany(
                f"""
                INSERT INTO statement_embeddings (article_id, kind, n, said, model, embedding)
                VALUES (%s, %s, %s, %s, %s, %s::{kind})
                ON CONFLICT (article_id, kind, n) DO UPDATE
                SET said = EXCLUDED.said, model = EXCLUDED.model, embedding = EXCLUDED.embedding, updated_at = now()
                """,
                [(row["article_id"], row["kind"], row["n"], row["said"], model, embeddings.literal(vector))
                 for row, vector in pairs])
        done += len(pairs)
        if commit:
            conn.commit()
    return done


def _skip(row: dict, exc: embeddings.EmbeddingError) -> None:
    embeddings.logger.warning("第 %s 篇的一句短句算不出向量，跳过：%s", row["article_id"], exc)
