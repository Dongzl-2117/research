"""一篇反复说到一家公司、头一遍却没写出判断的，当场再问一遍；顺带提到的不问，再问没问成留着头一遍的。"""

import json
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from researchlib import views as views_mod
from researchlib.ingest.model import ParsedDoc
from researchlib.ingest.store import store_documents
from researchlib.llm import LLMError, LLMUnavailable
from researchlib.sources import load_sources

ABOUT_TENCENT = "腾讯的广告加载率比同行低得多，提价还早。"
ABOUT_MEITUAN = "美团的外卖靠一单一单地送，利润很薄。"
FILLER = "这一段讲的是大环境，没有提到哪一家。" * 12


def _article(conn, settings, title: str, body: str) -> dict:
    sources = {source.id: source for source in load_sources(settings.sources_path)}
    doc = ParsedDoc(
        external_id=f"mp/{title}",
        title=title,
        published_at=datetime(2026, 9, 1, tzinfo=ZoneInfo("Asia/Shanghai")),
        body_md=body,
        raw_meta={},
        image_refs=[],
    )
    store_documents(conn, source=sources["fangwei-mp"], docs=[doc], data_dir=settings.data_dir,
                    archive_files=1, images_in_archive=0, errors=[])
    found = conn.execute("SELECT id FROM articles WHERE external_id = %s", (f"mp/{title}",)).fetchone()
    return conn.execute(views_mod._ARTICLE_SQL, (found["id"],)).fetchone()


def _companies(conn) -> list[dict]:
    return conn.execute("SELECT id, name_zh FROM companies WHERE name_zh IN ('腾讯', '美团') ORDER BY id").fetchall()


def _view(judgment: str, quote: str) -> dict:
    return {"about": True, "judgment": judgment, "stance": "正面", "quote": quote}


def _answers(monkeypatch, *replies) -> list[str]:
    """依次交回这几份；是异常就抛出来。回一个列表，记着每次问了什么。"""
    asked, left = [], list(replies)

    def chat(_settings, messages, **_kwargs):
        asked.append(messages[1]["content"])
        reply = left.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return json.dumps(reply, ensure_ascii=False), "test-model"

    monkeypatch.setattr(views_mod, "chat", chat)
    return asked


def _stored(conn, article) -> dict[str, tuple]:
    return {row["name_zh"]: (row["about"], row["judgment"]) for row in conn.execute(
        "SELECT c.name_zh, v.about, v.judgment FROM company_views v JOIN companies c ON c.id = v.company_id"
        " WHERE v.article_id = %s", (article["id"],)).fetchall()}


def test_a_company_the_article_keeps_coming_back_to_is_asked_about_again(conn, settings, monkeypatch):
    article = _article(conn, settings, "三季度简评", "\n\n".join([ABOUT_TENCENT, FILLER, ABOUT_MEITUAN] * 6))
    asked = _answers(
        monkeypatch,
        {"腾讯": None, "美团": _view("外卖利润很薄。", ABOUT_MEITUAN)},
        {"腾讯": _view("广告还有空间。", ABOUT_TENCENT)},
    )
    assert views_mod.extract_article(conn, settings, article, "方伟", _companies(conn)) == 2
    # 第二遍只问漏掉的那一家，告诉它这篇里提到几次；头一遍写出来的不再问，也不动。
    assert len(asked) == 2 and "再看一遍" not in asked[0]
    assert "指定的公司：腾讯\n" in asked[1] and "再看一遍" in asked[1] and "腾讯 6 次" in asked[1]
    assert _stored(conn, article) == {"腾讯": (True, "广告还有空间。"), "美团": (True, "外卖利润很薄。")}


@pytest.mark.parametrize("again", [
    LLMError("观点返回里没有 JSON"),
    LLMUnavailable("没有凭证"),
    {"腾讯": None},
    {"腾讯": {"about": False}},
])
def test_the_first_answer_stays_when_the_second_look_brings_nothing(conn, settings, monkeypatch, again):
    article = _article(conn, settings, "三季度简评", "\n\n".join([ABOUT_TENCENT, FILLER, ABOUT_MEITUAN] * 6))
    asked = _answers(monkeypatch, {"腾讯": None, "美团": _view("外卖利润很薄。", ABOUT_MEITUAN)}, again)
    assert views_mod.extract_article(conn, settings, article, "方伟", _companies(conn)) == 1
    assert len(asked) == 2
    assert _stored(conn, article) == {"腾讯": (False, ""), "美团": (True, "外卖利润很薄。")}


def test_a_company_mentioned_in_passing_or_in_a_short_post_is_not_asked_again(conn, settings, monkeypatch):
    in_passing = _article(conn, settings, "讲外卖", "\n\n".join([ABOUT_MEITUAN, FILLER] * 12 + [ABOUT_TENCENT] * 2))
    asked = _answers(monkeypatch, {"腾讯": None, "美团": _view("外卖利润很薄。", ABOUT_MEITUAN)})
    views_mod.extract_article(conn, settings, in_passing, "方伟", _companies(conn))
    assert len(asked) == 1

    short = _article(conn, settings, "腾讯，两句话", ABOUT_TENCENT * 6)
    asked = _answers(monkeypatch, {"腾讯": None})
    views_mod.extract_article(conn, settings, short, "方伟", _companies(conn)[:1])
    assert len(asked) == 1
