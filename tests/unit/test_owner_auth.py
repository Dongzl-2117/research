"""站长口令的几个小函数：口令太短按没配置、定长比较、Cookie 值、按 IP 计数的键。不连数据库。"""

from types import SimpleNamespace

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from researchlib.web import owner

TOKEN = "unit-owner-token-0123456789abcdef0123456789"


def _app(**settings) -> FastAPI:
    app = FastAPI()
    app.state.settings = SimpleNamespace(public_base_url="https://example.invalid", **settings)

    @app.get("/who")
    def who(request: Request):
        found = owner.asker(request)
        return {"owner": found.owner, "client": found.client, "ip": owner.client_ip(request)}

    @app.post("/write")
    def write(request: Request):
        owner.require_owner(request)
        return {"ok": True}

    return app


def test_short_or_missing_token_counts_as_not_configured():
    assert owner.configured_token(SimpleNamespace()) == ""
    assert owner.configured_token(SimpleNamespace(owner_token="x" * (owner.MIN_TOKEN_CHARS - 1))) == ""
    assert owner.configured_token(SimpleNamespace(owner_token=TOKEN)) == TOKEN
    configured = SimpleNamespace(owner_token=TOKEN)
    assert owner.token_matches(configured, TOKEN)
    assert not owner.token_matches(configured, TOKEN[:-1]) and not owner.token_matches(configured, "")
    assert not owner.token_matches(SimpleNamespace(owner_token=""), "")
    # Cookie 里放的是口令算出的值，口令换了就对不上。
    assert owner.cookie_value(TOKEN) != TOKEN and owner.cookie_value(TOKEN) != owner.cookie_value(TOKEN + "x")


def test_require_owner_fails_closed():
    with TestClient(_app(owner_token="")) as client:
        refused = client.post("/write", headers={owner.OWNER_HEADER: ""})
        assert refused.status_code == 403 and refused.json()["detail"] == owner.NOT_CONFIGURED
    with TestClient(_app(owner_token=TOKEN)) as client:
        assert client.post("/write").json()["detail"] == owner.NOT_OWNER
        assert client.post("/write", headers={owner.OWNER_HEADER: TOKEN}).json() == {"ok": True}
        evil = {owner.OWNER_HEADER: TOKEN, "Origin": "https://evil.example"}
        assert client.post("/write", headers=evil).status_code == 403
        # Cookie 只在带本站 Origin 时算数。
        cookie = {"Cookie": f"{owner.OWNER_COOKIE}={owner.cookie_value(TOKEN)}"}
        assert client.post("/write", headers=cookie).status_code == 403
        assert client.post("/write", headers={**cookie, "Origin": "http://testserver"}).json() == {"ok": True}
        assert client.get("/who", headers=cookie).json()["owner"] is True


def test_client_ip_trusts_cloudflare_only_when_told_and_groups_ipv6():
    edge = {"CF-Connecting-IP": "203.0.113.7", "CF-Ray": "0123456789abcdef-SJC"}
    with TestClient(_app(owner_token=TOKEN)) as client:
        # 没开信任：用对端地址，自己填的头不算。
        assert client.get("/who", headers=edge).json()["ip"] == "testclient"
    with TestClient(_app(owner_token=TOKEN, trust_cf_ip=True)) as client:
        assert client.get("/who", headers=edge).json()["ip"] == "203.0.113.7"
        # 没有 CF-Ray（不是经 Cloudflare 来的）、或者填的不是地址：退回对端地址。
        assert client.get("/who", headers={"CF-Connecting-IP": "203.0.113.7"}).json()["ip"] == "testclient"
        assert client.get("/who", headers={**edge, "CF-Connecting-IP": "not-an-ip"}).json()["ip"] == "testclient"

        def key(address):
            return client.get("/who", headers={**edge, "CF-Connecting-IP": address}).json()["client"]

        assert key("2001:db8:1:2::1") == key("2001:db8:1:2:ffff::9") != key("2001:db8:1:3::1")
        assert key("203.0.113.7") != key("203.0.113.8")
        assert len(key("203.0.113.7")) == 32 and "203.0.113.7" not in key("203.0.113.7")
