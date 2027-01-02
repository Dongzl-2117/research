"""原文换了一种说法写的，靠 AI 读它时写下的短句找到。真实数据库、合成资料、假向量。"""

import json
import re
from dataclasses import asdict, replace
from datetime import UTC, datetime
from html import unescape

import pytest
import yaml
from fastapi.testclient import TestClient

from researchlib import digest, embeddings, rerank, retrieval, statements
from researchlib.ingest.model import ParsedDoc
from researchlib.ingest.store import store_documents
from researchlib.retrieval import reset_stats_cache
from researchlib.sources import Source, sync_sources
from researchlib.web.app import create_app

SOURCES = [Source("said-a", "虚构资料甲", "王小明", "markdown", True),
           Source("said-b", "虚构资料乙", "李四", "markdown", True)]
QUESTION = "熟客为什么舍不得走"
POINT = "熟客舍不得走，是因为记录和习惯都留在店里，换一家要从头来。"
OTHER_POINT = "店开在小区门口，租金比商场便宜一半。"
KEPT = "三年的消费记录都存在会员卡里，换一家得从头积起，孩子的尺码、家里的地址也要再说一遍。"
STORY = f"""## 门口的小店

早上六点就有人排队，老板记得每个人要几分糖。马路对面是一家开市客。房东去年想涨租，谈了两个月，最后只涨了一百块。

## 搬家以后

有一位搬去城北的，隔三个月还托人带衣服过来洗。{KEPT}后来她把邻居也带来了，邻居又带来了自己的妹妹。
"""


def _filler(shop, n):
    """写着「熟客」、意思也沾边的。"""
    return f"第 {n} 家{shop}的熟客一个月来两回，买的东西和去年差不多，天冷的时候少一些，过年前后多一些。"


def _vectors(texts):
    """离问题多远：短句几乎就是那句话，原文那一段很远，但离短句最近；泛泛提到熟客的不远不近。"""
    out = []
    for text in texts:
        head = [0.0, 0.0, 0.0, 0.1]
        if text.endswith(QUESTION):
            head = [1.0, 0.0, 0.0, 0.0]
        elif text.endswith(POINT):
            head = [0.95, 0.31, 0.0, 0.0]
        elif KEPT in text:
            head = [0.1, 0.99, 0.0, 0.0]
        elif "的熟客一个月来两回" in text:
            head = [0.6, 0.0, 0.8, 0.0]
        out.append(head + [0.0] * (embeddings.DIM - 4))
    return out


@pytest.fixture()
def shop(conn, settings, tmp_path, monkeypatch, request):
    """王小明写了一篇小店的故事，李四写了三十段泛泛的，都在说同一家店（好利来，或者测试指定的）。
    返回（打开搜索页的函数, 写摘要的函数，不说哪篇就是小店那篇）。"""
    if embeddings.column_type(conn) is None:
        pytest.skip("测试库没有 pgvector")
    path = tmp_path / "said-sources.yaml"
    path.write_text(yaml.safe_dump({"sources": [asdict(one) for one in SOURCES]}, allow_unicode=True))
    sync_sources(conn, SOURCES)
    embeddings.use_embedder(_vectors)
    fillers = [_filler(getattr(request, "param", "好利来"), n) for n in range(30)]
    for source, texts in zip(SOURCES, ([STORY], fillers), strict=True):
        store_documents(conn, source=source, docs=[
            ParsedDoc(f"{source.id}-{n}", f"随手记第 {n} 篇", datetime(2026, 1, 1 + n % 28, tzinfo=UTC), text,
                      {"format": "markdown"}, []) for n, text in enumerate(texts)
        ], data_dir=settings.data_dir, archive_files=len(texts), images_in_archive=0, errors=[])
    conn.commit()
    reset_stats_cache()

    def write(*points, title="随手记第 0 篇", source="said-a"):
        article = conn.execute(
            "SELECT * FROM articles WHERE source_id = %s AND title = %s", (source, title)).fetchone()
        told = json.dumps({"summary": "一家小店", "points": points, "tags": []}, ensure_ascii=False)
        monkeypatch.setattr(digest, "chat", lambda *_args, **_more: (told, "test"))
        digest.digest_article(conn, settings, article, "王小明")

    with TestClient(create_app(replace(settings, sources_path=path))) as client:
        rerank.use_scorer(None)

        def look(words=QUESTION, **more):
            page = client.get("/search", params={"q": words, **more})
            assert page.status_code == 200
            return [re.sub(r"<[^>]+>", "", item)
                    for item in re.findall(r'<li class="said.*?</li>', unescape(page.text), flags=re.S)]

        yield look, write
        rerank.use_scorer(None)
    embeddings.use_embedder(None)


def _kept(conn):
    return {(row["kind"], row["n"]): row["said"]
            for row in conn.execute("SELECT * FROM statement_embeddings").fetchall()}


def test_what_the_text_tells_in_other_words_is_found_through_the_digest(shop, conn):
    """那一段没写「熟客」「舍不得」，向量也离得远，按词、按意思都找不到。摘要一写好，第一页最后就多摆着它，
    从讲那件事的地方摆起；摘要的话不摆出来。"""
    look, write = shop
    before, rest = look(), look(page=2)
    assert (len(before), len(rest)) == (20, 10) and not any("消费记录" in one for one in before + rest)
    write(OTHER_POINT, POINT)
    *others, found = look()
    assert others == before and look(page=2) == rest
    assert "换一家得从头积起" in found and "熟客舍不得走" not in found
    # 只在别人名下找的，不把他的带进来；整篇不展示的也一样。
    assert not any("消费记录" in one for one in look(source="said-b"))
    conn.execute("UPDATE articles SET raw_meta = raw_meta || '{\"hidden\": true}' WHERE source_id = 'said-a'")
    conn.commit()
    assert not any("消费记录" in one for one in look())


def test_one_from_a_later_page_is_not_shown_twice(shop):
    look, write = shop
    first, later = look(), look(page=2)
    write(POINT, title=re.search(r"随手记第 \d+ 篇", later[3])[0], source="said-b")
    assert look() == [*first, later[3]] and look(page=2) == [*later[:3], *later[4:]]


def test_equal_passages_keep_their_places_however_the_database_hands_them_over(shop, monkeypatch):
    """三十段泛泛的分都一样。先后不看数据库按什么次序交回来（执行计划一换就变），不然翻到第二页又看见第一页的。"""
    look, _write = shop
    first, later = look(), look(page=2)
    found = retrieval.semantic_candidates

    def backwards(*args, **more):
        rows, semantic = found(*args, **more)
        return rows[::-1], semantic

    monkeypatch.setattr(retrieval, "semantic_candidates", backwards)
    assert (look(), look(page=2)) == (first, later) and not set(first) & set(later)


def test_the_small_model_says_where_it_goes(shop):
    """它的分没法和别的比，先接在最后：小模型读过说答得上，才往前挪。"""
    look, write = shop
    write(POINT)
    read = []

    def scorer(question, passages, _within=None):
        read.append((question, len(passages)))
        return lambda: [9.0 if "消费记录" in one else 0.0 for one in passages]

    rerank.use_scorer(scorer)
    assert "消费记录" in look()[0] and (QUESTION, 21) in read
    rerank.use_scorer(lambda _question, passages, _within: lambda: [0.0] * len(passages))
    assert "消费记录" in look()[-1]


def test_reading_begins_before_the_search_is_over(shop, monkeypatch):
    """第一页的二十段一定下来，小模型就先读，不等全部查完。读的和最后摆出来的是同一份，不用再读。找短句、数篇数用别的
    连接同时查，各查一次。"""
    look, write = shop
    write(POINT)
    done = []

    def noting(name, step):
        return lambda *args, **more: done.append(name) or step(*args, **more)

    def scorer(_question, passages, _within=None):
        done.append(tuple(passages))
        return lambda: [0.0] * len(passages)

    monkeypatch.setattr(statements, "nearest", noting("找短句", statements.nearest))
    monkeypatch.setattr(retrieval, "full_match_counts", noting("数篇数", retrieval.full_match_counts))
    rerank.use_scorer(scorer)
    assert len(look()) == 21
    *ahead, page = [one for one in done if isinstance(one, tuple)][:21]
    assert len(page) == 21 and [text for one in ahead for text in one] == list(page[:20])
    assert sorted(one for one in done if isinstance(one, str)) == ["找短句", "数篇数"]


def test_a_note_about_something_else_is_not_used(shop, conn):
    """问的是哪样东西的，原文或者短句得写着它；离得远的不要；问哪一年的不要，短句不管时间。"""
    look, write = shop
    write(POINT)
    assert any("消费记录" in one for one in look())
    for words in (f"2025年{QUESTION}", f"好利来的{QUESTION}"):
        assert not any("消费记录" in one for one in look(words)), words
    write(POINT.replace("熟客", "好利来的熟客"))
    assert any("消费记录" in one for one in look(f"好利来的{QUESTION}"))
    write(OTHER_POINT)
    assert not any("消费记录" in one for one in look())


@pytest.mark.parametrize("shop", ["开市客"], indirect=True)
def test_a_company_with_a_full_page_of_its_own_gets_more_too(shop):
    """问公司的也找：那一段没写「开市客」，短句说的是它。只有别的公司的短句不要。"""
    look, write = shop
    asked = f"开市客的{QUESTION}"
    write(POINT)
    before = look(asked)
    assert len(before) == 20 and not any("消费记录" in one for one in before)
    write(f"开市客的{POINT}")
    assert look(asked)[:20] == before and "消费记录" in look(asked)[20]


def test_the_vectors_go_with_the_words(shop, conn):
    """短句和它的向量一起提交；改过的、没有了的跟着变。向量服务停了，摘要照存，缺的 research-embed 补。"""
    _look, write = shop
    asked = []

    def counting(texts):
        asked.extend(texts)
        return _vectors(texts)

    embeddings.use_embedder(counting)
    write(POINT, OTHER_POINT)
    assert _kept(conn) == {("point", 1): POINT, ("point", 2): OTHER_POINT}
    asked.clear()
    write(POINT)
    assert _kept(conn) == {("point", 1): POINT} and asked == []

    def down(_texts):
        raise embeddings.EmbeddingError("停了")

    embeddings.use_embedder(down)
    write(OTHER_POINT)
    assert conn.execute("SELECT points FROM article_digests").fetchone()["points"] == [OTHER_POINT]
    embeddings.use_embedder(counting)
    assert statements.backfill(conn) == 1 and _kept(conn) == {("point", 1): OTHER_POINT}
    assert statements.backfill(conn) == 0
    # 换了模型全部重算；整篇删掉的，短句的向量一起没了。
    embeddings.use_embedder(counting, model="another")
    assert statements.backfill(conn) == 1
    conn.execute("DELETE FROM articles WHERE source_id = 'said-a'")
    assert _kept(conn) == {}
