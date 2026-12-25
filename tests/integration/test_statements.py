"""原文换了一种说法写的，靠 AI 读它时写下的短句找到。真实数据库、合成资料、假向量。"""

import json
import re
from dataclasses import asdict, replace
from datetime import UTC, datetime
from html import unescape

import pytest
import yaml
from fastapi.testclient import TestClient

from researchlib import digest, embeddings, rerank, statements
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

早上六点就有人排队，老板记得每个人要几分糖。房东去年想涨租，谈了两个月，最后只涨了一百块。

## 搬家以后

有一位搬去城北的，隔三个月还托人带衣服过来洗。{KEPT}后来她把邻居也带来了，邻居又带来了自己的妹妹。
"""
# 写着「熟客」、意思也沾边的，够摆满一页。
FILLERS = [
    f"第 {n} 家铺子的熟客一个月来两回，买的东西和去年差不多，天冷的时候少一些，过年前后多一些。" for n in range(30)
]


def _vectors(texts):
    """离问题多远：短句几乎就是那句话，原文那一段很远，但离短句最近；泛泛提到熟客的不远不近。"""
    out = []
    for text in texts:
        head = [0.0, 0.0, 0.0, 0.1]
        if text == QUESTION:
            head = [1.0, 0.0, 0.0, 0.0]
        elif text == POINT:
            head = [0.95, 0.31, 0.0, 0.0]
        elif KEPT in text:
            head = [0.1, 0.99, 0.0, 0.0]
        elif "铺子的熟客" in text:
            head = [0.6, 0.0, 0.8, 0.0]
        out.append(head + [0.0] * (embeddings.DIM - 4))
    return out


@pytest.fixture()
def shop(conn, settings, tmp_path, monkeypatch):
    """王小明写了一篇小店的故事，李四写了三十段泛泛的。返回（打开搜索页的函数, 给那篇写摘要的函数）。"""
    if embeddings.column_type(conn) is None:
        pytest.skip("测试库没有 pgvector")
    path = tmp_path / "said-sources.yaml"
    path.write_text(yaml.safe_dump({"sources": [asdict(one) for one in SOURCES]}, allow_unicode=True))
    sync_sources(conn, SOURCES)
    embeddings.use_embedder(_vectors)
    for source, texts in zip(SOURCES, ([STORY], FILLERS), strict=True):
        store_documents(conn, source=source, docs=[
            ParsedDoc(f"{source.id}-{n}", f"随手记第 {n} 篇", datetime(2026, 1, 1 + n % 28, tzinfo=UTC), text,
                      {"format": "markdown"}, []) for n, text in enumerate(texts)
        ], data_dir=settings.data_dir, archive_files=len(texts), images_in_archive=0, errors=[])
    conn.commit()
    reset_stats_cache()
    story = conn.execute("SELECT * FROM articles WHERE source_id = 'said-a'").fetchone()

    def write(*points):
        told = json.dumps({"summary": "一家小店", "points": points, "tags": []}, ensure_ascii=False)
        monkeypatch.setattr(digest, "chat", lambda *_args, **_more: (told, "test"))
        digest.digest_article(conn, settings, story, "王小明")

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
    """那一段没写「熟客」「舍不得」，向量也离得远，按词、按意思都进不了第一页。摘要一写好就找得到，
    从讲那件事的地方摆起；摘要的话不摆出来。"""
    look, write = shop
    before = look()
    assert len(before) == 20 and not any("消费记录" in one for one in before)
    write(OTHER_POINT, POINT)
    found = [one for one in look() if "消费记录" in one]
    assert len(found) == 1 and "换一家得从头积起" in found[0] and "熟客舍不得走" not in found[0]
    # 只在别人名下找的，不把他的带进来；整篇不展示的也一样。
    assert not any("消费记录" in one for one in look(source="said-b"))
    conn.execute("UPDATE articles SET raw_meta = raw_meta || '{\"hidden\": true}' WHERE source_id = 'said-a'")
    conn.commit()
    assert not any("消费记录" in one for one in look())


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
