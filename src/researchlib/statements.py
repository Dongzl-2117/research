"""拿 AI 读文章时写下的短句去找原文。

每篇文章读过一遍以后，库里留着两样短句：摘要的几条要点（article_digests.points）、对每家公司的一句判断
（company_views.judgment）。它们用平常话说作者讲了什么，和读者打的问题是同一种说法；原文常常在打比方、举例子、接着
上一段说，离问题远。问「苹果用户为什么不愿意换安卓」，讲 iMessage、Apple Pay 把美国人留住的那一段没写「不愿意」，也没写
「换」，按词、按意思都排不上来。先拿问题找最近的短句，再落到那一篇里离这句最近的一段原文。

短句只用来找，页面上照旧只摆原文。不调大模型：短句是早就写好的，向量由本机的 bge-m3 算。
"""

from __future__ import annotations

from dataclasses import dataclass

from researchlib.chunks import current_chunk_sql

# 取最近的多少句。
NEAREST = 40
# 按短句算的语义分打几折，和问题直接比原文算的取大：短句是模型的话，不如原文本身可靠。
WEIGHT = 0.85
# 试：落到离短句最近的一段（said），还是离短句和问题加起来最近的一段（both）。
LAND = "both"

TABLE = "statement_embeddings"
# 库里现有的短句：哪一篇、哪一种（point 是第 n 条要点，view 是对第 n 号公司的判断）、写的什么。
SOURCE = """
    SELECT d.article_id, 'point' AS kind, p.n, btrim(p.said) AS said
    FROM article_digests d
    CROSS JOIN LATERAL jsonb_array_elements_text(d.points) WITH ORDINALITY AS p(said, n)
    WHERE jsonb_typeof(d.points) = 'array' AND btrim(p.said) <> ''
    UNION ALL
    SELECT v.article_id, 'view', v.company_id, btrim(v.judgment) FROM company_views v WHERE btrim(v.judgment) <> ''
"""


@dataclass(frozen=True)
class Told:
    """哪一句短句落到了这一段，和问题的相似度。"""

    sim: float
    said: str
    kind: str
    n: int


def columns(kind: str, dim: int) -> str:
    return (
        "article_id bigint NOT NULL, kind text NOT NULL, n bigint NOT NULL, said text NOT NULL, model text NOT NULL,"
        f" embedding {kind}({dim}) NOT NULL, PRIMARY KEY (article_id, kind, n)"
    )


def ready(conn) -> bool:
    return conn.execute(f"SELECT to_regclass('{TABLE}') IS NOT NULL AS there").fetchone()["there"]


def nearest(
    conn, kind: str, vector: str, where: str, params: dict, model: str, limit: int,
) -> dict[tuple[int, int], Told]:
    """离问题最近的几句落到哪几段原文：（文章, 块号）→ Told。同一段有好几句的取最近的。

    where、params 是范围（queries.scope_clause，文章表叫 a）。短句几万条，范围内逐条算距离只要几十毫秒，不走近似索引。
    """
    towards = "k.embedding" if LAND == "said" else f"(k.embedding + %(qv)s::{kind})"
    rows = conn.execute(
        f"""
        SELECT k.article_id, k.kind, k.n, k.said, 1 - k.dist AS sim, l.ord
        FROM (
            SELECT s.article_id, s.kind, s.n, s.said, s.embedding, s.embedding <=> %(qv)s::{kind} AS dist
            FROM {TABLE} s JOIN articles a ON a.id = s.article_id
            WHERE s.model = %(embedding_model)s AND {where}
            ORDER BY dist
            LIMIT %(nearest)s
        ) k
        CROSS JOIN LATERAL (
            SELECT e.ord
            FROM chunk_embeddings e
            JOIN article_chunks c ON c.article_id = e.article_id AND c.ord = e.ord
            JOIN articles a ON a.id = e.article_id
            WHERE e.article_id = k.article_id AND e.model = %(embedding_model)s AND {current_chunk_sql()}
            ORDER BY e.embedding <=> {towards}
            LIMIT 1
        ) l
        ORDER BY k.dist
        """,
        {**params, "qv": vector, "embedding_model": model, "nearest": limit},
    ).fetchall()
    found: dict[tuple[int, int], Told] = {}
    for row in rows:
        found.setdefault((row["article_id"], row["ord"]), Told(float(row["sim"]), row["said"], row["kind"], row["n"]))
    return found
