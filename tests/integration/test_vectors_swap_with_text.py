"""改段落时向量跟着一起换：检索看到的要么是旧段落和旧向量，要么是新段落和新向量。

11-11 research-clean 改了约 6000 篇的段落以后，向量要等 research-embed 重算，中间检索页报「向量还没算完」，
这些段落只能按字面找到，融合分只剩关键词那一半。全库重译时每译完一篇，中文段落也要等到夜里。
这里的向量都是按文字算的合成值，不调真的向量服务。
"""

from __future__ import annotations

import hashlib
import time

import psycopg
import pytest
from psycopg.rows import dict_row

from researchlib import embeddings, mechanism
from researchlib.boilerplate import EMPTY, rewash
from researchlib.chunks import TRANSLATION_ORD_BASE, replace_chunks, replace_translation_chunks
from researchlib.feedback import labelled_questions
from researchlib.ingest.model import ParsedDoc
from researchlib.ingest.store import store_documents
from researchlib.sources import load_sources
from researchlib.translate.respace import respace

FEISHU = "linwenfeng-feishu"


def _vector(text: str) -> list[float]:
    """按文字定下的合成向量：字一样，向量就一样。"""
    seed = hashlib.sha256(text.encode()).digest()
    return [((seed[index % len(seed)] + index) % 97) / 97.0 + 0.01 for index in range(embeddings.DIM)]


class Service:
    """记下每次算了哪些字。down=True 时像服务停了一样报错。"""

    def __init__(self) -> None:
        self.texts: list[str] = []
        self.down = False

    def __call__(self, texts: list[str]) -> list[list[float]]:
        if self.down:
            raise embeddings.EmbeddingError("向量服务连不上（合成）")
        self.texts.extend(texts)
        return [_vector(text) for text in texts]


@pytest.fixture
def service(conn):
    if embeddings.column_type(conn) is None:
        pytest.skip("测试库没有 pgvector")
    fake = Service()
    embeddings.use_embedder(fake, model="synthetic")
    yield fake
    embeddings.use_embedder(None)


def _paragraph(index: int) -> str:
    # 一段五六百字，切块时自成一块（TARGET_CHARS 500，MAX_CHARS 800）。
    return f"第{index}段讲零售的第{index}个问题：" + f"会员费和周转决定回报，规模带来议价，第{index}条。" * 22


def _store(conn, settings, body: str, title: str = "零售研究") -> int:
    source = next(item for item in load_sources(settings.sources_path) if item.id == FEISHU)
    store_documents(
        conn,
        source=source,
        docs=[
            ParsedDoc(
                external_id="docs/零售研究__r.md",
                title=title,
                published_at=None,
                body_md=body,
                raw_meta={"format": "markdown", "parent": "docs", "filename": "零售研究__r.md"},
                image_refs=[],
            )
        ],
        data_dir=settings.data_dir,
        archive_files=1,
        images_in_archive=0,
        errors=[],
    )
    conn.commit()
    return conn.execute("SELECT id FROM articles").fetchone()["id"]


def _bodies(conn, article_id: int, lo: int = 0, hi: int = TRANSLATION_ORD_BASE) -> list[str]:
    return [
        row["body"]
        for row in conn.execute(
            "SELECT body FROM article_chunks WHERE article_id = %s AND ord >= %s AND ord < %s ORDER BY ord",
            (article_id, lo, hi),
        ).fetchall()
    ]


def _vectors(conn, article_id: int) -> dict[int, str]:
    return {
        row["ord"]: row["v"]
        for row in conn.execute(
            "SELECT ord, embedding::text AS v FROM chunk_embeddings WHERE article_id = %s", (article_id,)
        ).fetchall()
    }


def test_rewritten_paragraphs_and_their_vectors_land_in_one_commit(conn, settings, database_url, service):
    article_id = _store(conn, settings, "\n\n".join(_paragraph(i) for i in range(3)))
    # 入库时就算好了：不用等 research-embed。
    assert embeddings.coverage(conn) == (3, 3)
    old = _bodies(conn, article_id)
    reader = psycopg.connect(database_url, row_factory=dict_row)
    try:
        # 清洗改了第 0 段（比如去掉文末推销），这一篇的段落重切，还没提交。
        new_body = "\n\n".join([_paragraph(0).replace("第0条", "修订后"), _paragraph(1), _paragraph(2)])
        replace_chunks(conn, article_id, "零售研究", new_body)
        # 别的连接（网站的检索）这时看到的还是完整的旧版：旧段落，每段都有对得上的向量。
        assert _bodies(reader, article_id) == old
        assert embeddings.coverage(reader) == (3, 3)
        reader.commit()
        conn.commit()
        # 提交以后是完整的新版：新段落，每段都有对得上的向量，中间没有「向量还没算完」。
        assert _bodies(reader, article_id) != old
        assert embeddings.coverage(reader) == (3, 3)
        assert embeddings.status_note(reader) == ""
    finally:
        reader.close()


def test_unchanged_paragraphs_keep_their_vectors_when_block_numbers_shift(conn, settings, service):
    article_id = _store(conn, settings, "\n\n".join(_paragraph(i) for i in range(4)))
    before = _vectors(conn, article_id)
    service.texts.clear()
    # 开头那段被洗掉：后面三段原样往前挪一个块号。
    replace_chunks(conn, article_id, "零售研究", "\n\n".join(_paragraph(i) for i in range(1, 4)))
    conn.commit()
    # 字没变的段不重算，照抄原来的向量；多出来的块号上的向量删掉。
    assert service.texts == []
    after = _vectors(conn, article_id)
    assert after == {0: before[1], 1: before[2], 2: before[3]}
    assert embeddings.coverage(conn) == (3, 3)
    # 只有改了字的段才算。
    edited = [_paragraph(1), _paragraph(2).replace("第2条", "新写的"), _paragraph(3)]
    replace_chunks(conn, article_id, "零售研究", "\n\n".join(edited))
    conn.commit()
    assert len(service.texts) == 1 and "新写的" in service.texts[0]
    assert embeddings.coverage(conn) == (3, 3)


def test_new_translation_is_searchable_by_meaning_right_away(conn, settings, service):
    article_id = _store(conn, settings, "\n\n".join(_paragraph(i) for i in range(2)))
    original = {ord_: vector for ord_, vector in _vectors(conn, article_id).items() if ord_ < TRANSLATION_ORD_BASE}
    service.texts.clear()
    digest = conn.execute("SELECT content_hash FROM articles WHERE id = %s", (article_id,)).fetchone()["content_hash"]
    zh = "<h2>零售</h2><p>会员费和周转决定回报。</p><p>规模带来议价。</p>"
    conn.execute(
        "INSERT INTO article_translations"
        " (article_id, content_hash, title_zh, body_html, body_text, complete, segments)"
        " VALUES (%s, %s, '零售研究', %s, %s, true, 2)",
        (article_id, digest, zh, zh),
    )
    replace_translation_chunks(conn, article_id)
    conn.commit()
    # 译文块一写进去就有向量（以前要等夜里的 research-embed），原文块的向量不动、不重算。
    assert service.texts and all("会员费和周转决定回报。" in text for text in service.texts)
    assert {o: v for o, v in _vectors(conn, article_id).items() if o < TRANSLATION_ORD_BASE} == original
    have, total = embeddings.coverage(conn)
    assert have == total == 3


def test_old_translated_passages_lose_the_extra_spaces_and_keep_what_was_paid_for(conn, settings, service):
    """以前切好的译文段落，链接两边多出来的空格去掉。块号、向量、讲没讲生意的分、读者标的「没用」都跟着，不重算。"""
    article_id = _store(conn, settings, "原文。")
    linked = [_paragraph(i).replace("会员费", '<a href="https://example.com">会员费</a>') for i in range(2)]
    zh = f"<h2>零售<em>研究</em></h2><p>{linked[0]}</p><p>{linked[1]}</p><p>没有链接的一段。</p>"
    conn.execute(
        "INSERT INTO article_translations"
        " (article_id, content_hash, title_zh, body_html, body_text, complete, segments)"
        " SELECT id, content_hash, '零售研究', %s, '', true, 4 FROM articles WHERE id = %s", (zh, article_id))
    replace_translation_chunks(conn, article_id)
    zh_chunks = (article_id, TRANSLATION_ORD_BASE, TRANSLATION_ORD_BASE * 2)
    wanted = _bodies(conn, *zh_chunks)
    assert len(wanted) > 1 and all(" " not in body for body in wanted)
    # 12-25 以前切的就是这样。
    conn.execute(
        "UPDATE article_chunks SET heading = '零售 研究', body = replace(body, '会员费', ' 会员费 ')"
        " WHERE article_id = %s AND lang = 'zh'", (article_id,))
    conn.commit()
    embeddings.backfill(conn)
    chunks = mechanism.chunks_by_ord(conn, article_id, [TRANSLATION_ORD_BASE, TRANSLATION_ORD_BASE + 1])
    mechanism.save_scores(conn, article_id, chunks, [2, 0], "synthetic")
    conn.execute(
        "INSERT INTO answer_feedback (question, article_id, chunk_ord, label, passage_hash)"
        " SELECT '零售', article_id, ord, 'irrelevant', md5(concat_ws(E'\\n', lang, heading, body))"
        " FROM article_chunks WHERE article_id = %s AND ord = %s", (article_id, TRANSLATION_ORD_BASE))
    conn.commit()
    vectors, coverage = _vectors(conn, article_id), embeddings.coverage(conn)
    service.texts.clear()

    assert respace(conn, article_id) == len(wanted)
    conn.commit()
    assert _bodies(conn, *zh_chunks) == wanted
    headings = conn.execute(
        "SELECT DISTINCT heading FROM article_chunks WHERE article_id = %s AND lang = 'zh'", (article_id,)).fetchall()
    assert [row["heading"] for row in headings] == ["零售研究"]
    assert service.texts == [] and _vectors(conn, article_id) == vectors and embeddings.coverage(conn) == coverage
    scored = {chunk["ord"] for chunk in chunks}
    assert not scored & {chunk["ord"] for chunk in mechanism.stale_chunks(conn, article_id)}
    assert labelled_questions(conn)[0]["irrelevant"]
    # 已经是现在的写法，再跑一遍不动。
    assert respace(conn, article_id) == 0


def test_a_passage_that_no_longer_matches_its_translation_is_left_alone(conn, settings, service):
    article_id = _store(conn, settings, "原文。")
    conn.execute(
        "INSERT INTO article_translations"
        " (article_id, content_hash, title_zh, body_html, body_text, complete, segments)"
        " SELECT id, content_hash, '零售研究', '<p>会员费<em>决定</em>回报。</p>', '', true, 1"
        " FROM articles WHERE id = %s", (article_id,))
    conn.execute(
        "INSERT INTO article_chunks (article_id, ord, heading, body, lang) VALUES"
        " (%s, %s, '', '另一版译文 留下的 段落。', 'zh'), (%s, %s, '', '会员费 决定 回报。', 'zh')",
        (article_id, TRANSLATION_ORD_BASE, article_id, TRANSLATION_ORD_BASE + 1))
    assert respace(conn, article_id) == 1
    assert _bodies(conn, article_id, TRANSLATION_ORD_BASE, TRANSLATION_ORD_BASE * 2) == [
        "另一版译文 留下的 段落。", "会员费决定回报。"]


def test_clean_command_stops_without_touching_anything_when_the_service_is_down(conn, settings, service):
    article_id = _store(conn, settings, "\n\n".join(_paragraph(i) for i in range(2)))
    # 清洗规则变了：库里的检索文字和段落还是旧规则洗的。
    conn.execute("UPDATE articles SET body_text = '旧规则洗出来的检索文字' WHERE id = %s", (article_id,))
    conn.execute("UPDATE article_chunks SET body = body || '（旧规则留下的推销）' WHERE article_id = %s", (article_id,))
    conn.commit()
    embeddings.backfill(conn)
    old = _bodies(conn, article_id)
    service.down = True
    with embeddings.all_or_nothing(), pytest.raises(embeddings.EmbeddingError):
        rewash(conn, [FEISHU])
    conn.rollback()
    # 什么都没换：检索文字、段落、向量都是完整的旧版。
    row = conn.execute("SELECT body_text FROM articles WHERE id = %s", (article_id,)).fetchone()
    assert row["body_text"] == "旧规则洗出来的检索文字"
    assert _bodies(conn, article_id) == old
    assert embeddings.coverage(conn) == (2, 2)
    # 服务好了再跑一遍：字和向量一起换好。
    service.down = False
    with embeddings.all_or_nothing():
        report = rewash(conn, [FEISHU])
    assert report["changed"] == {FEISHU: 1}
    assert all("旧规则留下的推销" not in body for body in _bodies(conn, article_id))
    assert embeddings.coverage(conn) == (2, 2)


def _score_all(conn, article_id: int, scores: list[int]) -> None:
    chunks = mechanism.chunks_by_ord(conn, article_id, list(range(len(scores))))
    mechanism.save_scores(conn, article_id, chunks, scores, "synthetic")


def test_an_old_article_is_recut_by_todays_rules_and_keeps_what_was_paid_for(conn, settings, service):
    """旧文章的开头多切着一块归档时的说明。重切以后每一块往前挪一位，字没变：分、向量、判断指着的原句都跟着走。"""
    article_id = _store(conn, settings, "\n\n".join(_paragraph(i) for i in range(3)))
    conn.execute("UPDATE article_chunks SET ord = ord + 100 WHERE article_id = %s", (article_id,))
    conn.execute("UPDATE article_chunks SET ord = ord - 99 WHERE article_id = %s", (article_id,))
    note = "以下为话题摘要，全文见下方。"
    conn.execute(
        "INSERT INTO article_chunks (article_id, ord, heading, body) VALUES (%s, 0, '', %s)", (article_id, note))
    conn.execute("UPDATE articles SET body_text = %s || body_text WHERE id = %s", (note, article_id))
    _score_all(conn, article_id, [0, 2, 1, 0])
    companies = [row["id"] for row in conn.execute("SELECT id FROM companies ORDER BY id LIMIT 2").fetchall()]
    for company, quote, at in ((companies[0], "第1段讲零售的第1个问题：会员费和周转决定回报", 2),
                               (companies[1], note, 0)):
        conn.execute(
            "INSERT INTO company_views (article_id, company_id, content_hash, prompt_version, judgment, stance, quote,"
            " chunk_ord) SELECT id, %s, content_hash, 2, '合成判断。', 'positive', %s, %s FROM articles WHERE id = %s",
            (company, quote, at, article_id))
    conn.commit()
    embeddings.backfill(conn)
    service.texts.clear()

    assert rewash(conn, [FEISHU], dry_run=True)["changed"] == {FEISHU: 1}
    assert rewash(conn, [FEISHU])["changed"] == {FEISHU: 1}
    assert [body[:4] for body in _bodies(conn, article_id)] == ["第0段讲", "第1段讲", "第2段讲"]
    assert service.texts == [] and embeddings.coverage(conn) == (3, 3)
    kept = conn.execute(
        "SELECT score FROM chunk_mechanism WHERE article_id = %s AND ord < 3 ORDER BY ord", (article_id,)).fetchall()
    assert [row["score"] for row in kept] == [2, 1, 0]
    assert mechanism.stale_chunks(conn, article_id) == []
    cited = {row["company_id"]: row["chunk_ord"] for row in conn.execute(
        "SELECT company_id, chunk_ord FROM company_views WHERE article_id = %s", (article_id,)).fetchall()}
    assert cited == {companies[0]: 1, companies[1]: None}
    # 已经是现在的样子，下一晚不再动。
    assert rewash(conn, [FEISHU])["changed"] == {}


def test_passages_left_behind_are_recut_though_the_text_is_already_todays(conn, settings, service):
    """别处换过 body_text、没换段落的：光比 body_text 看不出来，搜出来一直带着归档时的说明和截断的小标题。"""
    article_id = _store(conn, settings, "\n\n".join(_paragraph(i) for i in range(3)))
    today = _bodies(conn, article_id)
    first = "UPDATE article_chunks SET {} WHERE article_id = %s AND ord = 0"
    for stale in ("body = '原文链接：https://example.com/1 · 原始 HTML：raw/articles/1.html ' || body",
                  "heading = '讲零售的第一个问...'"):
        conn.execute(first.format(stale), (article_id,))
        conn.commit()
        assert rewash(conn, [FEISHU], dry_run=True)["changed"] == {FEISHU: 1}
        assert rewash(conn, [FEISHU])["changed"] == {FEISHU: 1}
        assert _bodies(conn, article_id) == today
        assert rewash(conn, [FEISHU])["changed"] == {}
    row = conn.execute("SELECT heading FROM article_chunks WHERE article_id = %s AND ord = 0", (article_id,)).fetchone()
    assert row["heading"] == ""


def test_the_same_words_cut_elsewhere_are_left_alone(conn, settings, service):
    """只是切的位置不一样：读者看不出差别，重切却要重算向量、重打分，不动。"""
    article_id = _store(conn, settings, "\n\n".join(_paragraph(i) for i in range(3)))
    whole = _bodies(conn, article_id)[0]
    conn.execute("UPDATE article_chunks SET ord = ord + 100 WHERE article_id = %s", (article_id,))
    conn.execute("UPDATE article_chunks SET ord = ord - 98 WHERE article_id = %s AND ord > 100", (article_id,))
    conn.execute("DELETE FROM article_chunks WHERE article_id = %s AND ord = 100", (article_id,))
    for ord_, body in enumerate((whole[:20] + "\n", whole[20:])):
        conn.execute(
            "INSERT INTO article_chunks (article_id, ord, heading, body) VALUES (%s, %s, '', %s)",
            (article_id, ord_, body))
    conn.commit()
    cut = _bodies(conn, article_id)
    assert len(cut) == 4
    assert rewash(conn, [FEISHU])["changed"] == {}
    assert _bodies(conn, article_id) == cut


def test_a_night_recuts_only_so_many_and_goes_on_the_next(conn, settings, service):
    first = _store(conn, settings, _paragraph(0))
    conn.execute(
        "INSERT INTO articles (source_id, external_id, title, body_md, body_text, content_hash, published_at)"
        " SELECT source_id, 'docs/2.md', title, body_md || '第二篇。', '旧的', 'h2', published_at - interval '1 day'"
        " FROM articles WHERE id = %s",
        (first,))
    conn.execute("UPDATE articles SET body_text = '旧的'")
    conn.commit()
    # 新写的先切。
    assert rewash(conn, [FEISHU], limit=1)["changed"] == {FEISHU: 1}
    left = conn.execute("SELECT external_id FROM articles WHERE body_text = '旧的'").fetchall()
    assert [row["external_id"] for row in left] == ["docs/2.md"]
    assert rewash(conn, [FEISHU], limit=1)["changed"] == {FEISHU: 1}
    assert rewash(conn, [FEISHU], limit=1)["changed"] == {}


def test_jobs_that_paid_for_their_output_save_it_and_leave_vectors_for_later(conn, settings, service):
    article_id = _store(conn, settings, "\n\n".join(_paragraph(i) for i in range(2)))
    service.texts.clear()
    service.down = True
    # 译制、识图、导入不包 all_or_nothing：服务停了也照常存，缺的向量留给 research-embed。
    replace_chunks(conn, article_id, "零售研究", _paragraph(0).replace("第0条", "改过"))
    conn.commit()
    assert "改过" in _bodies(conn, article_id)[0]
    assert embeddings.coverage(conn) == (0, 1)
    # 刚失败过，接下来一阵子不再一篇篇地等超时。
    service.down = False
    replace_chunks(conn, article_id, "零售研究", _paragraph(0).replace("第0条", "又改过"))
    conn.commit()
    assert service.texts == []
    # 服务好了，research-embed 补上。
    embeddings._state.sync_down_until = time.monotonic() - 1
    assert embeddings.backfill(conn) == 1
    assert embeddings.coverage(conn) == (1, 1)


def test_backfill_reuses_vectors_of_paragraphs_that_only_moved(conn, settings, service):
    article_id = _store(conn, settings, "\n\n".join(_paragraph(i) for i in range(3)))
    before = _vectors(conn, article_id)
    # 当时向量服务没开，段落先换了：开头那段删掉，后面的往前挪。
    embeddings.use_embedder(None)
    replace_chunks(conn, article_id, "零售研究", "\n\n".join(_paragraph(i) for i in range(1, 3)))
    conn.commit()
    fake = Service()
    embeddings.use_embedder(fake, model="synthetic")
    # research-embed 先照抄同一篇里字一样的向量，一块都不用重算。
    assert embeddings.backfill(conn) == 0
    assert fake.texts == []
    assert _vectors(conn, article_id) == {0: before[1], 1: before[2]}
    assert embeddings.coverage(conn) == (2, 2)


def test_title_change_refreshes_vectors_of_the_whole_article(conn, settings, service):
    from researchlib.zsxq_repair import _rewrite_chunks

    article_id = _store(conn, settings, "\n\n".join(_paragraph(i) for i in range(2)))
    conn.execute("UPDATE articles SET title = '新标题' WHERE id = %s", (article_id,))
    service.texts.clear()
    # 向量的输入带标题：标题改了，每一块都要重算。
    body = conn.execute("SELECT body_md FROM articles WHERE id = %s", (article_id,)).fetchone()["body_md"]
    _rewrite_chunks(conn, article_id, "新标题", body, EMPTY, {})
    conn.commit()
    assert len(service.texts) == 2 and all(text.startswith("新标题\n") for text in service.texts)
    assert embeddings.coverage(conn) == (2, 2)


def test_new_title_on_reimport_refreshes_translation_vectors_too(conn, settings, service):
    """重新导入只改了标题、译文沿用：向量的输入带标题，译文块的向量当场一起换，不等夜里。"""
    body = "\n\n".join(_paragraph(i) for i in range(2))
    article_id = _store(conn, settings, body)
    digest = conn.execute("SELECT content_hash FROM articles WHERE id = %s", (article_id,)).fetchone()["content_hash"]
    zh = "<p>会员费和周转决定回报。</p><p>规模带来议价。</p>"
    conn.execute(
        "INSERT INTO article_translations"
        " (article_id, content_hash, title_zh, body_html, body_text, complete, segments)"
        " VALUES (%s, %s, '零售研究', %s, %s, true, 2)",
        (article_id, digest, zh, zh),
    )
    replace_translation_chunks(conn, article_id)
    conn.commit()
    have, total = embeddings.coverage(conn)
    assert have == total and total > 2
    _store(conn, settings, body, title="零售研究（修订）")
    assert embeddings.coverage(conn) == (total, total)


def test_clean_command_stops_when_the_vector_service_is_not_configured(conn, settings, service):
    """库里有向量、这次却没配向量服务：清洗、重切和服务停了一样停下，不提交没向量的段落。"""
    article_id = _store(conn, settings, "\n\n".join(_paragraph(i) for i in range(2)))
    old = _bodies(conn, article_id)
    embeddings.use_embedder(None)
    with embeddings.all_or_nothing(), pytest.raises(embeddings.EmbeddingError):
        replace_chunks(conn, article_id, "零售研究", _paragraph(0).replace("第0条", "改过"))
    conn.rollback()
    assert _bodies(conn, article_id) == old
    # 不在 all_or_nothing 里（译制、识图、导入）照常存。
    replace_chunks(conn, article_id, "零售研究", _paragraph(0).replace("第0条", "改过"))
    conn.commit()
    assert "改过" in _bodies(conn, article_id)[0]
