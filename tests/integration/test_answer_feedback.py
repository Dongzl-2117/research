"""回答页列出没对上的句子；「用到的原文」页标「不相关」、补一篇漏了的；按标注回放检索。"""

import os
import re

from fastapi.testclient import TestClient

from researchlib import ask as ask_module
from researchlib.feedback import labelled_questions, parse_article_ref, replay, timing
from researchlib.seed import load_sample
from researchlib.sources import enabled_sources, load_sources
from researchlib.web.app import create_app


def _sample(conn, settings):
    os.environ["ALLOW_SAMPLE_SEED"] = "1"
    load_sample(conn, settings)


def _answer(conn, settings, monkeypatch, reply, **filters):
    monkeypatch.setattr(ask_module, "chat", lambda _s, messages, **_k: (reply, "grok-test"))
    monkeypatch.setattr(ask_module, "llm_configured", lambda _settings: True)
    company = conn.execute("SELECT id FROM companies WHERE name_zh = '宁德时代'").fetchone()["id"]
    client = TestClient(create_app(settings))
    client.__enter__()
    form = {"q": "宁德时代的库存和产能", "company": str(company), **filters}
    posted = client.post("/ask", data=form, follow_redirects=False)
    assert posted.status_code == 303
    return client, int(posted.headers["location"].rsplit("/", 1)[1])


def _mark(client, answer_id, n=1):
    """「用到的原文」页上第 n 段那个「不相关」按钮交出去的值：文章:块号:原文的 md5:第几段。"""
    page = client.get(f"/ask/{answer_id}/passages").text
    return next(value for value in re.findall(r'name="mark" value="([^"]+)"', page) if value.endswith(f":{n}"))


def test_answer_page_lists_unverified_sentences(conn, settings, monkeypatch):
    _sample(conn, settings)
    reply = "宁德时代的产能利用率是 87%[1]。\n乘风破浪认为宁德时代库存在降[1]。"
    client, answer_id = _answer(conn, settings, monkeypatch, reply)
    try:
        page = client.get(f"/ask/{answer_id}").text
        assert "有 2 句和原文没对上" in page and 'id="answer-checks"' in page
        assert "数字 87% 在出处里找不到" in page and "出处不是乘风破浪写的" in page
        data = client.get(f"/api/v1/answers/{answer_id}").json()
        assert data["checks"] and data["stats"]["passages"] >= 1 and "total_s" in data["stats"]
    finally:
        client.__exit__(None, None, None)


def test_marks_toggle_and_missing_articles_feed_the_replay(conn, settings, monkeypatch):
    _sample(conn, settings)
    client, answer_id = _answer(conn, settings, monkeypatch, "宁德时代的库存还没写完[1]。")
    try:
        row = conn.execute("SELECT citations FROM llm_answers WHERE id = %s", (answer_id,)).fetchone()
        first = row["citations"][0]
        passages = f"/ask/{answer_id}/passages"
        form = {"mark": _mark(client, answer_id, first["n"])}
        assert form["mark"].startswith(f"{first['article_id']}:{first['ord']}:")
        marked = client.post(f"/ask/{answer_id}/feedback", data=form, follow_redirects=False)
        assert marked.status_code == 303 and marked.headers["location"] == f"{passages}#c-{first['n']}"
        assert "已标不相关" in client.get(passages).text
        client.post(f"/ask/{answer_id}/feedback", data=form)
        assert "已标不相关" not in client.get(passages).text
        client.post(f"/ask/{answer_id}/feedback", data=form)

        other = conn.execute("SELECT id, title FROM articles WHERE external_id = 'sample:pdd-note'").fetchone()
        added = client.post(
            f"/ask/{answer_id}/feedback",
            data={"ref": f"https://investment.zldong.com/articles/{other['id']}?chunk=0"},
            follow_redirects=False,
        )
        assert added.status_code == 303 and added.headers["location"] == f"{passages}#missing"
        page = client.get(passages).text
        assert other["title"] in page
        bad = client.post(f"/ask/{answer_id}/feedback", data={"ref": "不是链接"})
        assert "贴文章链接或编号" in bad.text
        absent = client.post(f"/ask/{answer_id}/feedback", data={"ref": "/articles/999999"})
        assert "库里没有这篇文章" in absent.text
        assert client.post(f"/ask/{answer_id}/feedback", data={"mark": "x"}).status_code == 400
        assert client.post("/ask/999999/feedback", data=form).status_code == 404
    finally:
        client.__exit__(None, None, None)

    questions = labelled_questions(conn)
    assert len(questions) == 1 and questions[0]["missing"] == {other["id"]}
    sources = enabled_sources(load_sources(settings.sources_path))
    results = replay(conn, settings, sources)
    assert results[0]["missing"] == 1 and results[0]["irrelevant"] == 1
    # 漏的那篇（拼多多短帖）和宁德时代无关，回放时照样找不回来，报告里会写出来。
    assert results[0]["missing_still"] == [other["id"]]
    assert timing(conn)["answers"] >= 1


def test_feedback_replay_uses_sources_still_enabled(conn, settings, monkeypatch):
    _sample(conn, settings)
    sources = enabled_sources(load_sources(settings.sources_path))
    other_sources = [s for s in sources if s.id != "fangwei-mp"]
    for filters in ({}, {"source": "fangwei-mp"}):
        client, answer_id = _answer(conn, settings, monkeypatch, "库存还没写完[1]。", **filters)
        try:
            answer = client.get(f"/api/v1/answers/{answer_id}").json()
            citation = answer["citations"][0]
            assert citation["source_id"] == "fangwei-mp"
            form = {"mark": _mark(client, answer_id, citation["n"])}
            assert client.post(f"/ask/{answer_id}/feedback", data=form, follow_redirects=False).status_code == 303
        finally:
            client.__exit__(None, None, None)

    assert [r["irrelevant_still"] for r in replay(conn, settings, sources)] == [1, 1]
    expanded = []
    monkeypatch.setattr(ask_module, "expand_terms", lambda *args: expanded.append(True) or {})
    partial, closed = replay(conn, settings, other_sources, expand=True)
    assert partial["irrelevant_still"] == closed["irrelevant_still"] == 0
    assert closed["passages"] == 0
    assert not partial["scope_unavailable"] and closed["scope_unavailable"]
    assert len(expanded) == 1


def test_article_refs():
    assert parse_article_ref("https://investment.zldong.com/articles/123?chunk=4") == (123, 4)
    assert parse_article_ref("/articles/9/zh") == (9, None)
    assert parse_article_ref(" 42 ") == (42, None)
    assert parse_article_ref("文章") == (None, None)
