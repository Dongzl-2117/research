"""公开站的写接口只认站长口令；匿名问库锁快答、最低档，按 IP、全站次数和每日金额限，重新整合也算一次。

审核三条：拆重复组、标注、重新整合以前只看 Origin（没有 Origin 直接放行）；匿名能自选最贵的模型档位；
retry 不计入次数。模型用替身，不花钱。IP 都是文档保留段（RFC 5737）。
"""

import os
from dataclasses import replace
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from researchlib import ask as ask_module
from researchlib.ask_model import anonymous_choice
from researchlib.llm import LLMError
from researchlib.seed import load_sample
from researchlib.web import mcp as mcp_module
from researchlib.web.app import create_app
from researchlib.web.owner import OWNER_COOKIE, cookie_value

QUESTION = "宁德时代的毛利率怎么样"
WRITE_ROUTES = ("/ask/999999/retry", "/ask/999999/feedback", "/duplicates/999999/separate")


def _sample(conn, settings):
    os.environ["ALLOW_SAMPLE_SEED"] = "1"
    load_sample(conn, settings)


def _visitor(address: str) -> dict[str, str]:
    """经 Cloudflare Tunnel 进来的请求：边缘填的 CF-Connecting-IP 和 CF-Ray。"""
    return {"CF-Connecting-IP": address, "CF-Ray": "0123456789abcdef-SJC"}


@pytest.fixture
def model(monkeypatch):
    """替身模型：记下每次调用的档位；写回答时按 usage 报用掉的 token。"""
    calls = []
    spent = {"prompt": 1000, "completion": 500}

    def chat(chat_settings, messages, usage=None, **_kwargs):
        calls.append((chat_settings.llm_provider, chat_settings.llm_effort))
        if messages[0]["content"] == ask_module.EXPAND_PROMPT:
            return "{}", "synthetic-model"
        if usage is not None:
            usage.update(spent)
        return "宁德时代毛利率回升 [1]。", "synthetic-model"

    monkeypatch.setattr(ask_module, "chat", chat)
    monkeypatch.setattr(ask_module, "llm_configured", lambda _settings: True)
    return {"calls": calls, "spent": spent}


def _attempts(conn):
    return conn.execute("SELECT kind, owner, client, cost_usd FROM ask_attempts ORDER BY id").fetchall()


def test_write_routes_refuse_everyone_when_no_token_is_configured(conn, settings, owner_headers):
    unset = replace(settings, owner_token="")
    short = replace(settings, owner_token="too-short")
    for current in (unset, short):
        with TestClient(create_app(current)) as client:
            for path in WRITE_ROUTES:
                refused = client.post(path, headers=owner_headers, follow_redirects=False)
                assert refused.status_code == 403, path
                assert "站长口令没配置" in refused.text
            assert "站长口令没配置" in client.get("/owner").text


def test_write_routes_need_the_token_and_reject_cross_site_requests(conn, settings, owner_headers):
    with TestClient(create_app(settings)) as client:
        for path in WRITE_ROUTES:
            # 没带口令（以前没有 Origin 就放行，curl 能循环调用）、带错的、带着口令却从别的站发来的：一律 403。
            assert client.post(path, follow_redirects=False).status_code == 403, path
            wrong = {"X-Research-Owner": "x" * 48}
            assert client.post(path, headers=wrong, follow_redirects=False).status_code == 403, path
            evil = {**owner_headers, "Origin": "https://evil.example"}
            assert client.post(path, headers=evil, follow_redirects=False).status_code == 403, path
            cross = {**owner_headers, "Sec-Fetch-Site": "cross-site"}
            assert client.post(path, headers=cross, follow_redirects=False).status_code == 403, path
            # 口令对：过了认证，才轮到「没有这一条」的 404。命令行不带 Origin 也行。
            assert client.post(path, headers=owner_headers, follow_redirects=False).status_code == 404, path
            own = {**owner_headers, "Origin": "http://testserver"}
            assert client.post(path, headers=own, follow_redirects=False).status_code == 404, path


def test_owner_page_trades_the_token_for_a_strict_cookie(conn, settings):
    token = settings.owner_token
    origin = {"Origin": "https://testserver"}
    with TestClient(create_app(settings), base_url="https://testserver") as client:
        page = client.get("/owner").text
        assert 'type="password"' in page and token not in page and 'data-owner="1"' not in page
        # 登录也要本站页面发起：没有 Origin、别的站发来的都不收。
        assert client.post("/owner", data={"token": token}, follow_redirects=False).status_code == 403
        evil = client.post("/owner", data={"token": token}, headers={"Origin": "https://evil.example"})
        assert evil.status_code == 403
        wrong = client.post("/owner", data={"token": "y" * 48}, headers=origin, follow_redirects=False)
        assert wrong.status_code == 403 and "口令不对" in wrong.text and OWNER_COOKIE not in client.cookies

        signed = client.post("/owner", data={"token": token}, headers=origin, follow_redirects=False)
        assert signed.status_code == 303 and signed.headers["location"] == "/owner?state=in"
        cookie = signed.headers["set-cookie"]
        assert cookie.startswith(f"{OWNER_COOKIE}={cookie_value(token)}")
        assert token not in cookie
        lowered = cookie.lower()
        assert "httponly" in lowered and "secure" in lowered and "samesite=strict" in lowered and "max-age=" in lowered

        assert 'data-owner="1"' in client.get("/owner?state=in").text
        # 靠 Cookie 的写请求必须带本站 Origin：浏览器会自动带 Cookie，没有 Origin 的一律当跨站。
        assert client.post("/ask/999999/retry", follow_redirects=False).status_code == 403
        assert client.post("/ask/999999/retry", headers=origin, follow_redirects=False).status_code == 404
        evil_post = client.post("/ask/999999/retry", headers={"Origin": "https://evil.example"})
        assert evil_post.status_code == 403

        out = client.post("/owner/logout", headers=origin, follow_redirects=False)
        assert out.status_code == 303 and out.headers["location"] == "/owner?state=out"
        assert client.post("/ask/999999/retry", headers=origin, follow_redirects=False).status_code == 403

    def with_cookie(current, value):
        with TestClient(create_app(current), base_url="https://testserver") as fresh:
            headers = {**origin, "Cookie": f"{OWNER_COOKIE}={value}"}
            return fresh.post("/ask/999999/retry", headers=headers, follow_redirects=False).status_code

    # 只有口令换来的值才算：口令本身、随手写的值都不算；换了口令，旧 Cookie 自动失效。
    assert with_cookie(settings, cookie_value(token)) == 404
    assert with_cookie(settings, token) == 403 and with_cookie(settings, "0" * 64) == 403
    assert with_cookie(replace(settings, owner_token="z" * 48), cookie_value(token)) == 403


def test_pages_hide_owner_buttons_and_lock_the_model_menu_for_visitors(conn, settings, owner_headers, model):
    _sample(conn, settings)
    with TestClient(create_app(settings)) as client:
        posted = client.post("/ask", data={"q": QUESTION}, follow_redirects=False)
        answer = posted.headers["location"]
        visitor = client.get(answer).text
        assert 'data-owner="1"' not in visitor and 'data-locked="1"' in visitor
        assert 'class="mark-form"' not in visitor and 'class="answer-feedback"' not in visitor
        assert 'class="deepen-form"' not in visitor and 'value="full"' not in visitor
        owner = client.get(answer, headers=owner_headers).text
        assert 'data-owner="1"' in owner and 'data-locked="1"' not in owner
        assert 'class="mark-form"' in owner and 'class="answer-feedback"' in owner
        assert 'value="full"' in owner


def test_visitor_asks_are_locked_to_fast_and_the_lowest_effort(conn, settings, owner_headers, model):
    _sample(conn, settings)
    locked = anonymous_choice(settings)
    choose = {"question": QUESTION, "model": "deepseek", "effort": "max", "depth": "full", "wait": True}
    with TestClient(create_app(settings)) as client:
        visitor = client.post("/api/v1/ask", json=choose).json()
        assert visitor["status"] == "done" and visitor["llm"]["depth"] == "fast"
        owner = client.post("/api/v1/ask", json=choose, headers=owner_headers).json()
        assert owner["status"] == "done"
    saved = conn.execute("SELECT id, stats FROM llm_answers ORDER BY id").fetchall()
    assert saved[0]["stats"]["llm"] == locked.as_json()
    assert saved[1]["stats"]["llm"] == {"provider": "deepseek", "effort": "max"}
    assert model["calls"][0] == (locked.provider, locked.effort)
    assert ("deepseek", "max") in model["calls"]
    rows = _attempts(conn)
    assert [(row["kind"], row["owner"]) for row in rows] == [("ask", False), ("ask", True)]
    # 花费按 usage 记下；访客那一行只存带密钥的哈希，地址本身不落库。
    assert all(row["cost_usd"] and row["cost_usd"] > 0 for row in rows)
    assert len(rows[0]["client"]) == 32 and "testclient" not in rows[0]["client"]


def test_each_address_gets_its_own_daily_count(conn, settings, owner_headers, model, monkeypatch):
    _sample(conn, settings)
    monkeypatch.setattr(ask_module, "IP_DAILY_LIMIT", 2)
    trusted = replace(settings, trust_cf_ip=True)
    with TestClient(create_app(trusted)) as client:
        for _ in range(2):
            ok = client.post("/api/v1/ask", json={"question": QUESTION}, headers=_visitor("203.0.113.5"))
            assert ok.status_code == 200 and ok.json()["id"]
        full = client.post("/api/v1/ask", json={"question": QUESTION}, headers=_visitor("203.0.113.5"))
        assert full.status_code == 429
        payload = full.json()
        assert "这个网络地址最近 24 小时已经问了 2 次" in payload["error"] and payload["citations"]
        page = client.post("/ask", data={"q": QUESTION}, headers=_visitor("203.0.113.5"))
        assert "这个网络地址" in page.text and 'id="c-1"' in page.text
        # 同一个 /64 里换一个 IPv6 地址不算新访客；别的地址照常能问；站长不受这条限。
        assert client.post("/api/v1/ask", json={"question": QUESTION}, headers=_visitor("203.0.113.6")).json()["id"]
        for address in ("2001:db8:1:2::1", "2001:db8:1:2::2"):
            assert client.post("/api/v1/ask", json={"question": QUESTION}, headers=_visitor(address)).json()["id"]
        same_net = client.post("/api/v1/ask", json={"question": QUESTION}, headers=_visitor("2001:db8:1:2::3"))
        assert same_net.status_code == 429
        both = {**owner_headers, **_visitor("203.0.113.5")}
        owner = client.post("/api/v1/ask", json={"question": QUESTION}, headers=both)
        assert owner.status_code == 200 and owner.json()["id"]
        # MCP 先看名额，满了不检索、不登记。
        monkeypatch.setattr(mcp_module, "start", lambda *_a, **_k: pytest.fail("满了不该登记"))
        message = {
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "ask_library", "arguments": {"question": QUESTION}},
        }
        tool = client.post("/api/mcp", json=message, headers=_visitor("203.0.113.5")).json()["result"]
        assert tool["isError"] is True and "这个网络地址" in tool["content"][0]["text"]
    stored = conn.execute("SELECT client FROM ask_attempts").fetchall()
    assert all("203.0.113" not in row["client"] and "2001:db8" not in row["client"] for row in stored)


def test_forged_address_headers_do_not_reset_the_count(conn, settings, model, monkeypatch):
    """没开 RESEARCH_TRUST_CF_IP、或请求不是经 Cloudflare 来的（没有 CF-Ray）：自己填的 CF-Connecting-IP 不算数。"""
    _sample(conn, settings)
    monkeypatch.setattr(ask_module, "IP_DAILY_LIMIT", 2)
    for current, headers in (
        (settings, _visitor),
        (replace(settings, trust_cf_ip=True), lambda address: {"CF-Connecting-IP": address}),
    ):
        conn.execute("TRUNCATE llm_answers RESTART IDENTITY CASCADE")
        conn.commit()
        with TestClient(create_app(current)) as client:
            answers = [
                client.post("/api/v1/ask", json={"question": QUESTION}, headers=headers(f"198.51.100.{n}"))
                for n in range(1, 4)
            ]
        assert [item.status_code for item in answers] == [200, 200, 429]


def test_retry_counts_toward_the_daily_limit(conn, settings, owner_headers, model, monkeypatch):
    _sample(conn, settings)
    monkeypatch.setattr(ask_module, "DAILY_LIMIT", 2)

    def broken(*_args, **_kwargs):
        raise LLMError("合成模型故障")

    monkeypatch.setattr(ask_module, "chat", broken)
    with TestClient(create_app(settings)) as client:
        failed = client.post("/api/v1/ask", json={"question": QUESTION}).json()
        assert client.get(f"/api/v1/answers/{failed['id']}").json()["status"] == "error"
        retried = client.post(f"/ask/{failed['id']}/retry", headers=owner_headers, follow_redirects=False)
        assert retried.status_code == 303
        assert [row["kind"] for row in _attempts(conn)] == ["ask", "retry"]
        # 新问一次、重新整合一次，全站两次的名额满了（以前重新整合不算，能绕过日限额）。
        full = client.post("/api/v1/ask", json={"question": QUESTION})
        assert full.status_code == 429 and "全站已经问了 2 次" in full.json()["error"]
    # 不带提问人（命令行）的重新整合也按全站次数拦，原因写进 error。
    conn.execute("UPDATE llm_answers SET status = 'error' WHERE id = %s", (failed["id"],))
    conn.commit()
    assert ask_module.retry(conn, settings, failed["id"], run_inline=True) is False
    error = conn.execute("SELECT error FROM llm_answers WHERE id = %s", (failed["id"],)).fetchone()["error"]
    assert "全站已经问了 2 次" in error and len(_attempts(conn)) == 2


def test_daily_budget_stops_visitor_asks_and_keeps_passages(conn, settings, owner_headers, model, monkeypatch):
    _sample(conn, settings)
    monkeypatch.setattr(ask_module, "DAILY_BUDGET_USD", 1.0)
    # 一次写回答报了 200 万进、200 万出：非高峰 0.3 + 1.2 = 1.5 美元，高峰翻倍，都过了 1 美元。
    model["spent"].update(prompt=2_000_000, completion=2_000_000)
    with TestClient(create_app(settings)) as client:
        assert client.post("/api/v1/ask", json={"question": QUESTION, "wait": True}).json()["status"] == "done"
        assert _attempts(conn)[0]["cost_usd"] >= 1.5
        over = client.post("/api/v1/ask", json={"question": QUESTION})
        assert over.status_code == 429 and "花费到了每天 1 美元的上限" in over.json()["error"]
        assert over.json()["citations"]
        # 站长不受金额熔断限（只受同时整合个数的限制）。
        assert client.post("/api/v1/ask", json={"question": QUESTION}, headers=owner_headers).json()["id"]


def test_usage_cost_uses_deepseek_prices_and_the_peak_hours():
    usage = {"prompt": 1_000_000, "completion": 1_000_000, "reasoning": 400_000}
    saturday = datetime(2026, 12, 12, 3, tzinfo=UTC)
    tuesday_peak = datetime(2026, 12, 15, 2, tzinfo=UTC)
    tuesday_quiet = datetime(2026, 12, 15, 12, tzinfo=UTC)
    assert ask_module.usage_cost(usage, saturday) == pytest.approx(0.75)
    assert ask_module.usage_cost(usage, tuesday_quiet) == pytest.approx(0.75)
    assert ask_module.usage_cost(usage, tuesday_peak) == pytest.approx(1.5)
    assert ask_module.usage_cost({"prompt": "很多"}, saturday) == 0
    assert ask_module.usage_cost({}, saturday) is None and ask_module.usage_cost(None) is None
