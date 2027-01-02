"""迁移 067、068 的几个索引：条件要和各页 SQL 里写的一字不差，规划器才认得。

条件在 Python 里改了（visibility、author_voice、views）而索引没跟着改，页面照样对，只是又慢回去，没有别的地方会报。
"""

import pytest

from researchlib import author_voice, views, visibility

SHOWN = f"{visibility.visible_sql('a')} AND {author_voice.site_visible_sql('a')}"


def _indexes(conn, sql, params=()):
    """不许顺序扫描时，规划器给这句 SQL 用了哪几个索引。测试库是空的，平常它总挑顺序扫描。"""
    with conn.transaction(force_rollback=True):
        conn.execute("SET LOCAL enable_seqscan = off")
        plan = conn.execute(f"EXPLAIN (FORMAT JSON) {sql}", params).fetchone()["QUERY PLAN"]
    found, nodes = set(), [plan[0]["Plan"]]
    while nodes:
        node = nodes.pop()
        found.add(node.get("Index Name"))
        nodes += node.get("Plans", [])
    return found


@pytest.mark.parametrize(
    "index, sql",
    [
        (
            "articles_shown_idx",
            f"SELECT a.id, a.source_id, a.published_at FROM articles a WHERE a.id > 0 AND {SHOWN}",
        ),
        (
            "articles_shown_day_idx",
            "SELECT date_trunc('day', a.published_at AT TIME ZONE 'Asia/Shanghai'), count(*) FROM articles a"
            f" WHERE a.duplicate_of IS NULL AND {SHOWN}"
            " AND date_trunc('day', a.published_at AT TIME ZONE 'Asia/Shanghai') < '2026-01-01' GROUP BY 1",
        ),
        (
            "articles_shown_source_idx",
            f"SELECT a.id FROM articles a WHERE a.source_id = 'x' AND a.duplicate_of IS NULL AND {SHOWN}"
            " ORDER BY a.published_at DESC NULLS LAST, a.id DESC LIMIT 5",
        ),
        (
            "company_views_real_idx",
            f"SELECT v.company_id, count(*) FROM company_views v WHERE v.company_id > 0 AND {views.REAL_VIEW_SQL}"
            " GROUP BY 1",
        ),
        (
            "article_chunks_ocr_tsv_idx",
            "SELECT k.article_id FROM article_chunks k WHERE k.lang = 'ocr'"
            " AND k.search_tsv @@ to_tsquery('simple', 'margin')",
        ),
        (
            "articles_written_idx",
            "SELECT count(*), max(updated_at) FROM articles WHERE source_id = 'x' AND duplicate_of IS NULL",
        ),
        ("article_images_source_idx", "SELECT count(*) FROM article_images WHERE source_id = 'x'"),
    ],
)
def test_the_planner_recognises_each_index(conn, index, sql):
    assert index in _indexes(conn, sql)
