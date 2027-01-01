"""语义召回只读当前输入和当前模型的向量；所有向量为固定合成值。"""

import math
import re
from dataclasses import replace
from datetime import UTC, datetime

from researchlib import embeddings, retrieval
from researchlib.ingest.model import ParsedDoc
from researchlib.ingest.store import store_documents
from researchlib.sources import load_sources
from researchlib.web.queries import Scope


def test_vector_paths_and_coverage_exclude_stale_or_other_model_vectors(conn, settings):
    source = replace(next(s for s in load_sources(settings.sources_path) if s.id == 'fangwei-mp'), min_chars=0)
    for index in range(3):
        store_documents(conn, source=source, docs=[ParsedDoc(
            f'synthetic-vector-{index}', f'合成向量{index}', datetime(2026, 1, index + 1, tzinfo=UTC),
            f'合成资料第{index}条，与其它条目使用不同的正文。', {}, [],
        )], data_dir=settings.data_dir, archive_files=1, images_in_archive=0, errors=[])
    vector = [1.0] + [0.0] * (embeddings.DIM - 1)
    embeddings.use_embedder(lambda texts: [vector for _ in texts], model='synthetic-current')
    try:
        assert embeddings.backfill(conn) == 3
        ids = [row['id'] for row in conn.execute('SELECT id FROM articles ORDER BY id').fetchall()]
        conn.execute("UPDATE chunk_embeddings SET text_hash='stale' WHERE article_id=%s", (ids[0],))
        conn.execute("UPDATE chunk_embeddings SET model='synthetic-other' WHERE article_id=%s", (ids[1],))
        conn.commit()
        scope = Scope(source_ids=['fangwei-mp'])
        kind, literal = embeddings.column_type(conn), embeddings.literal(vector)
        with conn.transaction():
            found = retrieval._vector_keys(conn, kind, literal, scope, 10)
        assert set(found) == {(ids[2], 0)}
        rows = conn.execute('SELECT article_id,ord FROM article_chunks ORDER BY article_id').fetchall()
        with conn.transaction():
            rescored = retrieval._vector_lookup(conn, kind, literal, None, scope, rows, 10, [])
        assert set(rescored) == {(ids[2], 0)}
        assert embeddings.coverage(conn) == (1, 3)
        conn.execute("UPDATE article_chunks SET body='合成修订后的正文' WHERE article_id=%s", (ids[2],))
        conn.commit()
        with conn.transaction():
            assert retrieval._vector_keys(conn, kind, literal, scope, 10) == {}
        assert embeddings.coverage(conn) == (0, 3)
    finally:
        embeddings.use_embedder(None)


def test_neighbours_come_from_the_index_and_new_vectors_stay_in_the_row(conn, settings, monkeypatch):
    """取近邻一定要走 HNSW 索引：估价和整表扫一遍再排差得不远，翻过去一次搜索慢四百多毫秒。
    向量留在行里，不挪到表外：逐块算距离时少翻几页，快一倍多。"""
    source = replace(next(s for s in load_sources(settings.sources_path) if s.id == 'fangwei-mp'), min_chars=0)
    store_documents(conn, source=source, docs=[ParsedDoc(
        f'nearest-{index}', f'合成向量{index}', datetime(2026, 1, index + 1, tzinfo=UTC),
        f'合成资料第{index}条，与其它条目使用不同的正文。', {}, [],
    ) for index in range(3)], data_dir=settings.data_dir, archive_files=1, images_in_archive=0, errors=[])
    vector = [1.0] + [0.5] * (embeddings.DIM - 1)
    embeddings.use_embedder(lambda texts: [vector for _ in texts], model='synthetic-current')
    try:
        assert embeddings.backfill(conn) == 3
        conn.commit()
        plans, execute = [], conn.execute

        def spy(sql, *rest, **kwargs):
            if 'ORDER BY e.embedding' in sql:
                plans.append('\n'.join(str(row) for row in execute('EXPLAIN ' + sql, *rest, **kwargs).fetchall()))
            return execute(sql, *rest, **kwargs)

        monkeypatch.setattr(conn, 'execute', spy)
        kind, literal = embeddings.column_type(conn), embeddings.literal(vector)
        for official in (frozenset(), frozenset({'company-filings'})):
            with conn.transaction():
                scope = Scope(source_ids=['fangwei-mp'])
                assert len(retrieval._vector_keys(conn, kind, literal, scope, 2, official=official)) == 2
                assert execute('SHOW enable_sort').fetchone()['enable_sort'] == 'on'
        assert len(plans) == 2 and all('chunk_embeddings_hnsw_idx' in plan for plan in plans)
        table = execute("SELECT reloptions, pg_relation_size(reltoastrelid) AS outside FROM pg_class"
                        " WHERE oid = 'chunk_embeddings'::regclass").fetchone()
        assert table['reloptions'] == ['toast_tuple_target=4080'] and table['outside'] == 0
    finally:
        embeddings.use_embedder(None)


def test_a_second_look_at_the_index_comes_before_counting_every_block(conn, settings, monkeypatch):
    """近邻里多半是范围外的（停用的来源、不展示的短帖）时，照比例再取四倍就够数的，再走一次索引，不把范围内的块全算一遍。
    第一次就几乎没留下的，说明范围真窄，直接逐块算。"""
    by_id = {source.id: replace(source, min_chars=0) for source in load_sources(settings.sources_path)}
    # 数字是离问题的远近。方伟的排在第 3、20、30、40、50 近，其余都是晚点的。
    ours = {3, 20, 30, 40, 50}
    for source_id, places in (('fangwei-mp', sorted(ours)), ('latepost', sorted(set(range(60)) - ours))):
        docs = [ParsedDoc(f'place-{place}', f'合成向量{place}', datetime(2026, 1, 1, tzinfo=UTC),
                          f'合成资料，远近排在{place}号。', {}, []) for place in places]
        store_documents(conn, source=by_id[source_id], docs=docs, data_dir=settings.data_dir, archive_files=1,
                        images_in_archive=0, errors=[])

    def embed(texts):
        turned = [int(re.search(r'排在(\d+)号', text)[1]) / 100 for text in texts]
        return [[math.cos(turn), math.sin(turn)] + [0.0] * (embeddings.DIM - 2) for turn in turned]

    embeddings.use_embedder(embed, model='synthetic-current')
    try:
        assert embeddings.backfill(conn) == 60
        conn.commit()
        looks, execute = [], conn.execute

        def spy(sql, *rest, **kwargs):
            if 'ORDER BY e.embedding' in sql:
                looks.append(rest[0]['ann_pool'])
            elif 'ORDER BY x.dist' in sql:
                looks.append('逐块')
            return execute(sql, *rest, **kwargs)

        monkeypatch.setattr(conn, 'execute', spy)
        kind = embeddings.column_type(conn)
        literal = embeddings.literal([1.0] + [0.0] * (embeddings.DIM - 1))

        def nearest(limit):
            looks.clear()
            with conn.transaction():
                found = retrieval._vector_keys(conn, kind, literal, Scope(source_ids=['fangwei-mp']), limit)
            titles = execute('SELECT title FROM articles WHERE id = ANY(%s)', ([key[0] for key in found],)).fetchall()
            return sorted(int(row['title'].removeprefix('合成向量')) for row in titles)

        assert nearest(4) == [3, 20, 30, 40] and looks == [16, 64]
        assert nearest(1) == [3] and looks == [4]
        # 第二次的 64 块已经是整个库，还是不够：逐块算。
        assert nearest(6) == [3, 20, 30, 40, 50] and looks == [24, 96, '逐块']
        monkeypatch.setattr(retrieval, 'ANN_MOST', 60)
        assert nearest(4) == [3, 20, 30, 40] and looks == [16, '逐块']
    finally:
        embeddings.use_embedder(None)
