"""搜索页重排：排在前面的几十段文章，小模型把问题和原文放在一起读过再排；财报不动，读不了就照原来的先后。"""

from datetime import UTC, datetime

import pytest

from researchlib import mechanism, rerank, retrieval
from researchlib.ingest.model import ParsedDoc
from researchlib.ingest.store import store_documents
from researchlib.sources import Source, sync_sources
from researchlib.web.queries import Scope

ASKED = "仓储会员店为什么赚钱"
# 几篇各有各的写法，免得被当成同一段话收掉。
LITERAL = "仓储会员店为什么赚钱？仓储会员店赚钱的事，会员店自己不肯说，会员店门口排队的人也说不清为什么。"
ANSWER = (
    "仓储会员店不靠货价赚钱。货按接近成本的价钱卖，利润几乎全在会员费里：会员越多，单品的采购量越大，"
    "进价越低，便宜又让人愿意续费，店越滚越大。"
)
ASIDE = "上周去了一趟仓储会员店，停车场很大，烤鸡卖得很快，赚钱的人和省钱的人都在排队，周末别去。"


class Reader:
    """假的小模型：段落里写着哪个词就给几分，没写的 0 分。seen 记下它读到的问题和原文。"""

    def __init__(self, **marks: float) -> None:
        self.marks, self.seen = marks, []

    def __call__(self, question, passages):
        self.seen.append((question, list(passages)))
        got = [next((mark for word, mark in self.marks.items() if word in text), 0.0) for text in passages]
        return lambda: got


@pytest.fixture()
def library(conn, settings):
    """两位作者，各有几篇。返回（来源，存一篇的函数，搜的函数）。"""
    sources = [Source("shop-a", "虚构资料甲", "王小明", "markdown", True),
               Source("shop-b", "虚构资料乙", "李四", "markdown", True)]
    sync_sources(conn, sources)
    conn.commit()

    def store(key, body, title="随手记", source=sources[0]):
        store_documents(conn, source=source, docs=[ParsedDoc(
            key, title, datetime(2026, 1, 5, tzinfo=UTC), body, {"format": "markdown"}, [],
        )], data_dir=settings.data_dir, archive_files=1, images_in_archive=0, errors=[])
        conn.commit()
        return conn.execute("SELECT id FROM articles WHERE external_id=%s", (key,)).fetchone()["id"]

    def search(words=ASKED, **more):
        scope = Scope(source_ids=[source.id for source in sources], article_id=more.pop("article", None))
        return retrieval.search_fragments(conn, words, scope, sources, **more).fragments

    yield store, search
    rerank.use_scorer(None)


def _ids(fragments) -> list[int]:
    return [one.article_id for one in fragments]


def test_what_answers_the_question_comes_before_what_repeats_its_words(library):
    store, search = library
    literal, answer, aside = store("literal", LITERAL), store("answer", ANSWER), store("aside", ASIDE)
    before = search()
    assert _ids(before)[0] == literal
    reader = Reader(会员费=3.0, 停车场=-2.0)
    rerank.use_scorer(reader)
    after = search()
    assert _ids(after) == [answer, literal, aside]
    # 第几位还是第几位原来的分：页面和接口接着按分数做的事照旧。
    assert [one.score for one in after] == [one.score for one in before]
    question, read = reader.seen[0]
    assert question == ASKED and len(read) == 3 and all(text.startswith("《随手记》\n") for text in read)


def test_a_model_that_cannot_read_changes_nothing(library):
    store, search = library
    for number, body in enumerate((LITERAL, ANSWER, ASIDE)):
        store(f"n{number}", body)
    before = _ids(search())

    def broken(_question, _passages):
        raise RuntimeError("坏了")

    def late(_question, _passages):
        return lambda: None

    for scorer in (broken, late, lambda *_: lambda: 1 / 0):
        rerank.use_scorer(scorer)
        assert _ids(search()) == before


def test_between_two_that_answer_the_one_that_explains_comes_first(library, conn):
    """小模型分不出高下的，讲透了这门生意怎么运转的在前，没在讲生意的在后。"""
    store, search = library
    bodies = {"plain": ASIDE, "told": ANSWER, "partly": LITERAL}
    ids = {key: store(key, body) for key, body in bodies.items()}
    for key, score in (("plain", 0), ("told", 2), ("partly", 1)):
        conn.execute(
            "INSERT INTO chunk_mechanism (article_id, ord, chunk_hash, score, prompt_version)"
            " SELECT c.article_id, c.ord, " + mechanism.chunk_hash_sql("c") + ", %s, %s"
            " FROM article_chunks c WHERE c.article_id = %s",
            (score, mechanism.PROMPT_VERSION, ids[key]))
    conn.commit()
    rerank.use_scorer(Reader())
    assert _ids(search()) == [ids["told"], ids["partly"], ids["plain"]]


def test_only_the_front_is_read_and_one_article_is_left_alone(library, monkeypatch):
    store, search = library
    ids = {key: store(key, body) for key, body in (("literal", LITERAL), ("answer", ANSWER), ("aside", ASIDE))}
    before = _ids(search())
    reader = Reader()
    reader.marks = {"排队": -5.0} if before[0] == ids["literal"] else {}
    rerank.use_scorer(reader)
    monkeypatch.setattr(retrieval, "REREAD", 2)
    # 只读前两段：第三段没读过，再好也留在第三。
    assert _ids(search()) == [before[1], before[0], before[2]]
    assert [len(read) for _question, read in reader.seen] == [2]
    # 只在一篇里找的，要的是每一处，按原来的办法排。
    search(article=ids["answer"])
    assert len(reader.seen) == 1


def test_asked_what_one_author_thinks_the_name_is_not_part_of_the_question(library):
    """他自己写的段落里不会写自己的名字：范围收到他名下以后，小模型读的问题里不带名字。排除的词也不带。"""
    store, search = library
    store("answer", ANSWER)
    reader = Reader()
    rerank.use_scorer(reader)
    search("王小明怎么看仓储会员店赚钱 -茅台")
    search("仓储会员店赚钱")
    assert [question for question, _read in reader.seen] == ["怎么看仓储会员店赚钱", "仓储会员店赚钱"]


def test_the_note_about_more_passages_stays_on_the_last_one_of_the_article(library):
    """一篇列三段，别的收进「这篇还有 N 处」：重排以后写在这篇排在最后的那一段上。"""
    store, search = library
    parts = [f"## 第{n}家店\n\n仓储会员店赚钱靠什么，第{n}家的账是这样：" + "".join(
        f"第{n}家第{k}笔进货压价{n * 7 + k}元。" for k in range(30)) for n in range(1, 6)]
    long = store("long", "\n\n".join(f"{part}\n\n{'无关的一节。' * 60}" for part in parts), title="逛店记")
    store("literal", LITERAL)
    before = [one for one in search() if one.article_id == long]
    assert len(before) == 3 and [one.more > 0 for one in before] == [False, False, True]
    last = before[-1].heading
    rerank.use_scorer(Reader(**{last: 4.0}))
    after = [one for one in search() if one.article_id == long]
    assert after[0].heading == last and [one.more > 0 for one in after] == [False, False, True]
    assert after[-1].more == before[-1].more
