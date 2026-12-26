"""一个来源里另成一栏的文章，换个名字写，和这个来源别的文章分开算。

晚点LatePost 有些文章文末贴着一块「商业观察」的牌子。12-26 数过：2023 年 3 月起 379 篇，记进公司页的 132 条判断
四分之三看好、百分之三看淡，晚点别的文章三成看好、一成多看淡；署了编辑的、常见记者写的，只要挂着牌子，照样七成看好。
都写成「晚点LatePost」，主要论点底下「认同」的一边就被它们撑大，读者看不出来。

牌子是一张图，换过几版，每篇里的地址又都不一样，所以认识图认出来的字：图里正好只有那几个字的，贴着它的文章就算这一栏，
名字写进 ``articles.byline``（空着的写来源的作者）。新文章先识图、后写判断（``fresh.py``），每条命令开头 ``db.prepare``
都认一遍，所以写判断以前就认好了，牌子再换一版也认得。认过的不撤：同一张图重认一遍，字可能差一点。

哪个来源有哪几栏写在 ``config/sources.yaml`` 的 ``columns``。改了名字、删掉一栏，下次启动自己改回来。
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from researchlib.sources import Source


def mark(conn, sources: Iterable[Source]) -> int:
    """照配置写好每篇的 byline，交回改了几篇。调用方负责提交。"""
    wanted = [(source.id, column.sign, column.name) for source in sources for column in source.columns]
    changed = conn.execute(
        """
        UPDATE articles a SET byline = ''
        WHERE a.byline <> '' AND NOT EXISTS (
          SELECT 1 FROM unnest(%s::text[], %s::text[]) AS kept (source_id, name)
          WHERE kept.source_id = a.source_id AND kept.name = a.byline
        )
        """,
        ([source_id for source_id, _sign, _name in wanted], [name for _source_id, _sign, name in wanted]),
    ).rowcount
    for source_id, sign, name in wanted:
        changed += conn.execute(
            r"""
            UPDATE articles a SET byline = %(name)s
            FROM (
              SELECT DISTINCT i.article_id
              FROM image_texts t JOIN article_images i ON i.content_hash = t.content_hash
              WHERE btrim(t.text, E' \t\r\n') = %(sign)s
            ) signed
            WHERE a.id = signed.article_id AND a.source_id = %(source)s AND a.byline <> %(name)s
            """,
            {"name": name, "sign": sign, "source": source_id},
        ).rowcount
    return changed


def names(conn, article_ids: Iterable[int]) -> dict[int, str]:
    """这几篇里另成一栏的写什么名字。不在里面的写来源的作者。"""
    rows = conn.execute(
        "SELECT id, byline FROM articles WHERE id = ANY(%s) AND byline <> ''", (sorted(set(article_ids)),)
    ).fetchall()
    return {row["id"]: row["byline"] for row in rows}


def note(sources: Iterable[Source], shown: Sequence[str]) -> str:
    """页面上写着这几个名字，里面有哪一栏的，交回给读者的说明。"""
    return "".join(column.note for source in sources for column in source.columns if column.name in shown)
