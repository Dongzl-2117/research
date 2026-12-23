"""外面的程序问库：MCP 的 ask_library 先回编号、get_answer 取结果；JSON 接口 wait=true 最多等一会儿；全站限次数。

模型用替身，不花钱。
"""

import json
import os
import re
import threading
import time
from html import unescape

from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from researchlib import ask as ask_module
from researchlib.seed import load_sample
from researchlib.web.app import create_app

QUESTION = "宁德时代的毛利率怎么样"


def _sample(conn, settings):
    os.environ["ALLOW_SAMPLE_SEED"] = "1"
    load_sample(conn, settings)


def _rpc(client, msg_id, method, params=None):
    message = {"jsonrpc": "2.0", "id": msg_id, "method": method}
    if params is not None:
        message["params"] = params
    return client.post("/api/mcp", json=message).json()


def _tool(client, msg_id, name, arguments):
    return _rpc(client, msg_id, "tools/call", {"name": name, "arguments": arguments})["result"]


def _asked(conn, n, *, status="done", hours_ago=1.0):
    """登记 n 次以前的问库（不跑）。"""
    for _ in range(n):
        conn.execute(
            "INSERT INTO llm_answers (question, scope, answer, citations, model, status, created_at)"
            " VALUES ('合成问题', '{}', '', '[]', '', %s, now() - make_interval(secs => %s))",
            (status, hours_ago * 3600),
        )
    conn.commit()


def _count(conn):
    return conn.execute("SELECT count(*) AS n FROM llm_answers").fetchone()["n"]


def _held_model(monkeypatch):
    """同义词马上回；写回答等到放行。返回放行用的 Event。"""
    release = threading.Event()

    def chat(_settings, messages, **_kwargs):
        if messages[0]["content"] == ask_module.EXPAND_PROMPT:
            return '{"同义": {}}', "synthetic-model"
        release.wait(10)
        return "宁德时代毛利率回升 [1]。", "synthetic-model"

    monkeypatch.setattr(ask_module, "chat", chat)
    monkeypatch.setattr(ask_module, "llm_configured", lambda _settings: True)
    monkeypatch.setattr(ask_module, "_inline", lambda: False)
    return release


def _until_done(read):
    for _ in range(100):
        payload = read()
        if payload["status"] != "running":
            return payload
        time.sleep(0.1)
    return payload


def test_stream_freezes_actual_numbered_citations_before_first_answer_text(conn, settings, monkeypatch):
    _sample(conn, settings)
    monkeypatch.setattr(ask_module, "llm_configured", lambda _: True)
    monkeypatch.setattr(ask_module, "expand_terms", lambda *_: {})
    monkeypatch.setattr(ask_module, "_inline", lambda: True)
    original = ask_module._passages
    old_first = {}

    def different_order(found, sources, settings, **kwargs):
        items = original(found, sources, settings, **kwargs)
        if kwargs.get("chronological") is False:
            old_first.update(items[0])
            return items
        assert len(items) >= 2
        items.sort(key=lambda item: item["article_id"] == old_first["article_id"] and item["ord"] == old_first["ord"])
        for n, item in enumerate(items, 1):
            item["n"] = n
        items[0].update(before="模型实际读到的上文", after="模型实际读到的下文")
        return items

    def write(_settings, _form, passages, _authors, _report, *, progress, **_kwargs):
        progress({"stage": "writing", "text": "第一段的证据[1]。"})
        row = conn.execute("SELECT answer, citations FROM llm_answers WHERE status='running'").fetchone()
        assert row["answer"] == "第一段的证据[1]。"
        assert row["citations"][0] == passages[0]
        assert (passages[0]["article_id"], passages[0]["ord"]) != (old_first["article_id"], old_first["ord"])
        return row["answer"], "synthetic"

    monkeypatch.setattr(ask_module, "_passages", different_order)
    monkeypatch.setattr(ask_module, "compose", write)
    with TestClient(create_app(settings)) as client:
        answer_id = client.post("/api/v1/ask", json={"question": QUESTION}).json()["id"]
        data = client.get(f"/api/v1/answers/{answer_id}").json()
        kept = conn.execute("SELECT citations FROM llm_answers WHERE id = %s", (answer_id,)).fetchone()["citations"][0]
        assert (kept["before"], kept["after"]) == ("模型实际读到的上文", "模型实际读到的下文")
        assert data["status"] == "done" and data["citations"][0]["article_id"] == kept["article_id"]
        assert 'id="c-1"' in client.get(f"/ask/{answer_id}/passages").text


def test_mcp_ask_returns_an_id_and_get_answer_reads_the_result(conn, settings, monkeypatch):
    _sample(conn, settings)
    release = _held_model(monkeypatch)
    with TestClient(create_app(settings)) as client:
        tools = {tool["name"]: tool for tool in _rpc(client, 1, "tools/list")["result"]["tools"]}
        # 问一次就登记一次、花一次钱：不标只读、不标可放心重复调。
        assert tools["ask_library"]["annotations"]["readOnlyHint"] is False
        assert tools["ask_library"]["annotations"]["idempotentHint"] is False
        assert tools["get_answer"]["annotations"]["readOnlyHint"] is True
        # 模型还没写完，工具就回了编号。
        started = _tool(client, 2, "ask_library", {"question": QUESTION})["structuredContent"]
        assert started["status"] == "running" and started["id"]
        assert "get_answer" in started["next"]
        running = _tool(client, 3, "get_answer", {"id": started["id"]})["structuredContent"]
        assert running["status"] == "running" and running["citations"] == []
        assert "get_answer" in running["next"]
        release.set()
        done = _until_done(lambda: _tool(client, 4, "get_answer", {"id": started["id"]})["structuredContent"])
        assert done["status"] == "done" and done["answer"] == "宁德时代毛利率回升 [1]。"
        # 只带回答里引用到的段落，每段带站内链接；没引用的不带。
        stored = conn.execute("SELECT citations FROM llm_answers WHERE id = %s", (started["id"],)).fetchone()
        assert len(stored["citations"]) > 1
        assert [item["n"] for item in done["citations"]] == [1]
        assert done["citations"][0]["links"]["html"].startswith("https://investment.zldong.com/articles/")
        assert done["citations"][0]["text"]
        assert "next" not in done and "answer_html" not in done
        for missing in (0, 10**30, started["id"] + 1):
            assert _tool(client, 5, "get_answer", {"id": missing})["isError"] is True
        assert client.get(f"/api/v1/answers/{10**30}").status_code == 404


def test_api_wait_gives_back_the_id_when_the_answer_takes_longer(conn, settings, monkeypatch):
    """wait=true 以前在请求里跑完整个整合，隔着 Cloudflare（100 秒）一定断开，回答编号也丢了。"""
    _sample(conn, settings)
    release = _held_model(monkeypatch)
    monkeypatch.setattr(ask_module, "WAIT_SECONDS", 0.5)
    with TestClient(create_app(settings)) as client:
        asked = client.post("/api/v1/ask", json={"question": QUESTION, "wait": True})
        assert asked.status_code == 200
        payload = asked.json()
        assert payload["status"] == "running" and payload["id"] and payload["checks"] == []
        release.set()
        done = _until_done(lambda: client.get(f"/api/v1/answers/{payload['id']}").json())
        assert done["status"] == "done" and done["answer"] == "宁德时代毛利率回升 [1]。"


def test_daily_limit_keeps_the_passages_and_says_when(conn, settings, monkeypatch):
    _sample(conn, settings)
    calls = []
    monkeypatch.setattr(ask_module, "chat", lambda *_args, **_kwargs: calls.append(1) or ("不该写", "x"))
    monkeypatch.setattr(ask_module, "llm_configured", lambda _settings: True)
    monkeypatch.setattr(ask_module, "DAILY_LIMIT", 3)
    _asked(conn, 2, hours_ago=30)  # 一天以前的不算
    _asked(conn, 3, hours_ago=20)
    before = _count(conn)
    with TestClient(create_app(settings)) as client:
        page = client.post("/ask", data={"q": QUESTION})
        assert page.status_code == 200
        assert "最近 24 小时全站已经问了 3 次，到了每天 3 次的上限，约 4 小时后能再问" in page.text
        assert '<li class="said"' in page.text
        api = client.post("/api/v1/ask", json={"question": QUESTION, "wait": True})
        assert api.status_code == 429
        assert api.json()["id"] is None and api.json()["citations"] and "上限" in api.json()["error"]
        tool = _tool(client, 1, "ask_library", {"question": QUESTION})
        assert tool["isError"] is True and "search_library" in tool["content"][0]["text"]
    assert not calls and _count(conn) == before


def test_questions_on_a_line_have_their_own_limit_and_their_own_workers(conn, settings, monkeypatch):
    _sample(conn, settings)
    article = conn.execute("SELECT id FROM articles ORDER BY id LIMIT 1").fetchone()["id"]
    monkeypatch.setattr(ask_module, "llm_configured", lambda _settings: True)
    monkeypatch.setattr(ask_module, "_inline", lambda: False)
    monkeypatch.setattr(ask_module, "_active", set())
    monkeypatch.setattr(ask_module, "DAILY_LIMIT", 2)
    monkeypatch.setattr(ask_module, "RUNNING_LIMIT", 2)
    monkeypatch.setattr(ask_module, "NOTE_DAILY_LIMIT", 1)
    sent = []
    monkeypatch.setattr(ask_module._executor, "submit", lambda *args, **kwargs: sent.append("article"))
    monkeypatch.setattr(ask_module._note_executor, "submit", lambda *args, **kwargs: sent.append("note"))
    note = {"form": "line", "slots": {"line": "毛利率回升"}, "article": article}
    with TestClient(create_app(settings)) as client:
        _asked(conn, 2, status="running", hours_ago=0)  # 整篇的次数和同时在写的都满了
        assert client.post("/api/v1/ask", json={"question": QUESTION}).status_code == 429
        first = client.post("/api/v1/ask", json=note)
        assert first.status_code == 200 and first.json()["status"] == "running" and sent == ["note"]
        # 选中一句来问的自己满了，整篇的次数还有，照问。
        full = client.post("/api/v1/ask", json=note)
        assert full.status_code == 429 and "在文章里问了 1 次，到了每天 1 次的上限" in full.json()["error"]
        conn.execute("UPDATE llm_answers SET status = 'done', created_at = now() - interval '2 days'"
                     " WHERE NOT scope ? 'form'")
        # 写坏的那条重写，也走它自己的两路、算它自己的次数。
        conn.execute("UPDATE llm_answers SET status = 'error', created_at = now() - interval '2 days'"
                     " WHERE scope ? 'form'")
        conn.commit()
        ask_module._active.clear()
        assert client.post("/api/v1/ask", json={"question": QUESTION}).json()["status"] == "running"
        assert client.post(f"/ask/{first.json()['id']}/retry", follow_redirects=False).status_code == 303
    assert sent == ["note", "article", "note"]


def test_trials_do_not_use_up_the_questions_readers_can_ask(conn, settings, monkeypatch):
    _sample(conn, settings)
    monkeypatch.setattr(ask_module, "llm_configured", lambda _settings: True)
    monkeypatch.setattr(ask_module, "chat", lambda _s, _messages, **_k: ("整合好了 [1]。", "synthetic-model"))
    monkeypatch.setattr(ask_module, "DAILY_LIMIT", 1)
    monkeypatch.setattr(ask_module, "TRIAL_DAILY_LIMIT", 1)
    trial = {"question": QUESTION, "unlisted": True, "wait": True}
    with TestClient(create_app(settings)) as client:
        assert client.post("/api/v1/ask", json=trial).json()["status"] == "done"
        full = client.post("/api/v1/ask", json=trial)
        assert full.status_code == 429 and "试写了 1 次，到了每天 1 次的上限" in full.json()["error"]
        # 试写满了，读者的那一次还在；读者的用完了，说的是读者的次数。
        assert client.post("/api/v1/ask", json={"question": QUESTION, "wait": True}).json()["status"] == "done"
        page = client.post("/api/v1/ask", json={"question": QUESTION})
        assert page.status_code == 429 and "全站已经问了 1 次" in page.json()["error"]


def test_running_limit_holds_new_questions_and_retries(conn, settings, monkeypatch):
    _sample(conn, settings)
    monkeypatch.setattr(ask_module, "chat", lambda _s, messages, **_k: ("重写好了 [1]。", "synthetic-model"))
    monkeypatch.setattr(ask_module, "llm_configured", lambda _settings: True)
    monkeypatch.setattr(ask_module, "RUNNING_LIMIT", 2)
    failed = conn.execute(
        "INSERT INTO llm_answers (question, scope, answer, citations, model, status, error)"
        " VALUES (%s, %s, '', '[]', '', 'error', '服务重启，写到一半断了。可以重写。') RETURNING id",
        (QUESTION, Jsonb({"source_ids": ["fangwei-mp", "fangwei-zsxq", "chengfengpolang"]})),
    ).fetchone()["id"]
    conn.commit()
    # 先起应用再登记在跑的：应用启动时会把上次没跑完的标成中断。
    with TestClient(create_app(settings)) as client:
        _asked(conn, 2, status="running", hours_ago=0)
        page = client.post("/ask", data={"q": QUESTION})
        assert "已经有 2 个问题在写，等几分钟再问。先看找到的原文。" in page.text
        assert client.post(f"/ask/{failed}/retry", follow_redirects=False).status_code == 303
        held = conn.execute("SELECT status, error FROM llm_answers WHERE id = %s", (failed,)).fetchone()
        assert held["status"] == "error" and "到时候再点「重写」" in held["error"]
        assert "到时候再点「重写」" in client.get(f"/ask/{failed}").text
        conn.execute("UPDATE llm_answers SET status = 'done' WHERE status = 'running'")
        conn.commit()
        client.post(f"/ask/{failed}/retry")
        assert "重写好了" in client.get(f"/ask/{failed}").text


def test_llms_txt_says_no_login_and_how_to_wait(conn, settings):
    _sample(conn, settings)
    with TestClient(create_app(settings)) as client:
        text = client.get("/llms.txt").text
    assert "Cloudflare Access" not in text and "不用登录" in text
    assert "get_answer" in text and "429" in text
    assert f"最近 24 小时最多 {ask_module.DAILY_LIMIT} 次" in text


def test_gated_site_says_how_to_get_in_and_stops_calling_itself_public(conn, settings, monkeypatch):
    """设了站长邮箱（site_gate）：llms.txt 写怎么带请求头，问库页不再说来访的人看得到；邮箱本身不写出来。"""
    from dataclasses import replace

    from researchlib.web import search_pages

    monkeypatch.setattr(search_pages, "llm_configured", lambda _settings: True)
    _sample(conn, settings)
    owner = "owner@example.com"
    with TestClient(create_app(replace(settings, site_owner_email=owner)), headers={"X-Site-Owner": owner}) as client:
        text = client.get("/llms.txt").text
        ask = client.get("/search", params={"q": "毛利率"}).text
        first = client.get("/api/v1/articles", params={"limit": 1}).json()["items"][0]
        article = client.get(f"/articles/{first['id']}").text
        with TestClient(create_app(settings)) as visitor:
            for path in ("/search?q=毛利率", f"/articles/{first['id']}"):
                assert "来访的人都看得到" in visitor.get(path).text, path
    assert "不用登录" not in text and "X-Site-Owner" in text and "401" in text and owner not in text
    assert "除问答外都只读" in text
    assert '<form class="dock' in article and '<form class="offer' in ask
    for page in (ask, article):
        assert "公开问库" not in page and "其他访客" not in page and "来访的人" not in page and owner not in page


def test_history_keeps_actual_sources_in_the_form_and_json_submission(conn, settings):
    from researchlib.sources import enabled_sources, load_sources

    _sample(conn, settings)
    sources = enabled_sources(load_sources(settings.sources_path))
    source = sources[0]
    other = next(item for item in sources if item.author != source.author)
    saved_ids = [source.id, "retired-test-source"]
    row = conn.execute(
        "INSERT INTO llm_answers (question, scope, answer, model, status) VALUES (%s,%s,'','','done') RETURNING id",
        ("范围核对", Jsonb({"source_ids": saved_ids})),
    ).fetchone()
    conn.commit()
    with TestClient(create_app(settings)) as client:
        html = client.get(f"/ask/{row['id']}?again=1").text
        assert f'<p class="scope">只看{source.name}</p>' in html
        snapshot = unescape(re.search(r'name="saved_sources" value="([^"]+)"', html)[1])
        assert json.loads(snapshot) == saved_ids
        response = client.post("/api/v1/ask", json={"question": "虚构资料标记", "saved_sources": snapshot})
        assert response.status_code == 200
        assert response.json()["scope"]["source_ids"] == [source.id]
        search = client.get("/search", params={"q": "虚构资料标记", "source": source.id})
        assert f'<option value="{other.author}"' not in search.text
        incompatible = client.get("/search", params={"q": "虚构资料标记", "source": source.id, "author": other.author})
        assert incompatible.status_code == 200 and "没有找到" in incompatible.text
        assert client.get("/search", params={"q": "虚构资料标记", "source": "unknown-source"}).status_code == 404
