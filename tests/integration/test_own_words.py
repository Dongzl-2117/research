"""搜索的每一条只摆作者自己说的话（own_words、retrieval._own_first）。人名、网名都是编的。"""

from datetime import UTC, datetime

import pytest
from psycopg.types.json import Jsonb

from researchlib import retrieval
from researchlib.chunks import replace_ocr_chunks
from researchlib.ingest.model import ParsedDoc
from researchlib.ingest.store import store_documents
from researchlib.ocr import refresh_article_ocr
from researchlib.ocr_units import format_units, normalize_units
from researchlib.sources import enabled_sources, load_sources
from researchlib.web.queries import Scope

ASKED = "冷链仓库离门店多远才划算，运费和损耗各占多少"
EXPLAINED = "冷链仓库离门店一百公里以内才划算，再远一车菜的运费就比省下的损耗还多，所以他们每个城市都自己建仓库。"


@pytest.fixture
def pictured(conn, settings, tmp_path):
    """存一篇只有一张截图的星球帖，返回文章编号。said 是图里的几条：(说话人, 正文)，「我」是截图的人自己。"""
    source = next(source for source in load_sources(settings.sources_path) if source.id == "fangwei-zsxq")

    def store(key: str, *said: tuple[str, str], kind: str = "chat", body: str = "今天聊了几句，见图。") -> int:
        image = tmp_path / f"{key}.png"
        image.write_bytes(b"\x89PNG\r\n\x1a\n" + key.encode() * 8)
        store_documents(conn, source=source, docs=[ParsedDoc(
            key, f"随手记 {key}", datetime(2026, 4, 1, tzinfo=UTC), f"{body}\n\n![]({image.name})\n", {},
            [(image.name, image)],
        )], data_dir=settings.data_dir, archive_files=1, images_in_archive=1, errors=[])
        article = conn.execute("SELECT id FROM articles WHERE external_id=%s", (key,)).fetchone()["id"]
        units = normalize_units({"kind": kind, "blocks": [
            {"type": "message", "speaker": "" if who == "我" else who, "self": who == "我", "text": text}
            for who, text in said
        ]})
        conn.execute(
            "INSERT INTO image_texts (content_hash, engine, text, units)"
            " SELECT content_hash, 'test', %s, %s FROM article_images WHERE article_id=%s",
            (format_units(units), Jsonb(units), article),
        )
        refresh_article_ocr(conn, article)
        assert replace_ocr_chunks(conn, article) == 1
        conn.commit()
        return article

    return store


def _found(conn, settings, words: str) -> dict[int, retrieval.Fragment]:
    sources = enabled_sources(load_sources(settings.sources_path))
    found = retrieval.search_fragments(conn, words, Scope(source_ids=[source.id for source in sources]), sources)
    assert found.total == len(found.fragments)
    return {fragment.article_id: fragment for fragment in found.fragments}


def test_only_the_authors_part_of_a_chat_is_listed_and_a_bare_yes_is_not(conn, settings, pictured):
    answered = pictured("answered", ("王小明", ASKED), ("我", EXPLAINED))
    nodded = pictured("nodded", ("王小明", ASKED + "？" + EXPLAINED), ("我", "对的"))
    found = _found(conn, settings, "冷链仓库 运费")
    assert set(found) == {answered} and nodded not in found
    assert found[answered].text == f"方伟：{EXPLAINED}"


def test_what_he_said_under_a_name_he_uses_elsewhere_is_his(conn, settings, pictured):
    """他在微信读书、各个群里的网名（来源配置的 picture_names）：帖子截图里没有绿气泡，也只摆他说的那几句。"""
    article = pictured("nickname", ("王小明", ASKED), ("Rey", EXPLAINED), kind="post")
    assert _found(conn, settings, "冷链仓库 运费")[article].text == f"方伟：{EXPLAINED}"


def test_a_long_chat_with_a_short_answer_ranks_by_the_answer(conn, settings, pictured, monkeypatch):
    """分数按留下来的字算：别人说了三百字、作者回一句的，不和作者自己写了三百字的一样高。"""
    article = pictured("short", ("王小明", ASKED * 12), ("我", EXPLAINED))
    whole = {}

    def noted(text, count=retrieval._substance):
        whole[text] = count(text)
        return whole[text]

    monkeypatch.setattr(retrieval, "_substance", noted)
    score = _found(conn, settings, "冷链仓库 运费")[article].score
    monkeypatch.setattr(retrieval, "_substance", lambda _text: 1.0)
    retrieval._FEATURES.clear()
    plain = _found(conn, settings, "冷链仓库 运费")[article].score
    retrieval._FEATURES.clear()
    assert max(whole.values()) == 1.0 and score == pytest.approx(plain * whole[f"方伟：{EXPLAINED}"])


def test_what_others_wrote_comes_after_the_authors_own_unless_they_are_asked_for(conn, settings, pictured, monkeypatch):
    """转发的帖子、群友之间的聊天、豆包的回答里作者没开口：照样能搜到，排在作者自己的话后面。"""
    shared = pictured("shared", ("李四看物流", EXPLAINED), kind="post")
    # 名字里带着作者名的，多半是作者自己的另一个号。
    other_name = pictured("other-name", ("方伟 看仓库", EXPLAINED.replace("一百公里", "八十公里")), kind="post")

    def score(words, article, share=retrieval.BORROWED_SHARE):
        monkeypatch.setattr(retrieval, "BORROWED_SHARE", share)
        return _found(conn, settings, words)[article].score

    assert score("冷链仓库", shared) == pytest.approx(retrieval.BORROWED_SHARE * score("冷链仓库", shared, 1.0))
    monkeypatch.undo()
    assert score("冷链仓库", other_name) == score("冷链仓库", other_name, 1.0)
    monkeypatch.undo()
    assert score("李四看物流 冷链仓库", shared) == score("李四看物流 冷链仓库", shared, 1.0)
