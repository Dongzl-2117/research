from fastapi.testclient import TestClient

from researchlib.config import Settings
from researchlib.web.app import create_app
from researchlib.web.site_gate import COOKIE, owner_token, safe_next

OWNER = "owner@example.com"


def _client(tmp_path, email=OWNER):
    environ = {"DATA_DIR": str(tmp_path)}
    if email:
        environ["SITE_OWNER_EMAIL"] = email
    app = create_app(Settings.from_env(environ))
    app.add_api_route("/probe", lambda: {"ok": True})
    app.add_api_route("/api/v1/probe", lambda: {"ok": True})
    app.add_api_route("/probe", lambda: {"ok": True}, methods=["POST"])
    return TestClient(app, follow_redirects=False)


def test_without_owner_email_the_site_stays_open(tmp_path):
    client = _client(tmp_path, email="")
    assert client.get("/probe").json() == {"ok": True}
    assert client.get("/api/v1/probe").status_code == 200
    assert not any(getattr(route, "path", None) == "/login" for route in client.app.routes)


def test_pages_send_strangers_to_login_and_api_says_401(tmp_path):
    client = _client(tmp_path)
    page = client.get("/probe?q=a b")
    assert page.status_code == 303
    # next 解码后是原来的地址 /probe?q=a%20b
    assert page.headers["location"] == "/login?next=%2Fprobe%3Fq%3Da%2520b"
    # 拦下来的回应也带站上的响应头
    assert page.headers["x-robots-tag"] == "noindex, nofollow"
    api = client.get("/api/v1/probe")
    assert api.status_code == 401
    assert api.json()["error"]["status"] == 401
    assert client.post("/probe").status_code == 401


def test_open_paths_need_no_login(tmp_path):
    client = _client(tmp_path)
    assert client.get("/robots.txt").status_code == 200
    for icon in ("/favicon.svg", "/favicon.ico", "/static/apple-touch-icon.png"):
        assert client.get(icon).status_code == 200, icon
    assert client.get("/login").status_code == 200


def test_wrong_email_is_refused(tmp_path):
    client = _client(tmp_path)
    response = client.post("/login", data={"email": "someone@example.com", "next": "/probe"})
    assert response.status_code == 403
    assert COOKIE not in response.cookies
    assert client.get("/probe").status_code == 303


def test_right_email_logs_in_and_returns_to_the_page(tmp_path):
    client = _client(tmp_path)
    response = client.post(
        "/login",
        data={"email": "  Owner@Example.com ", "next": "/probe"},
        headers={"x-forwarded-proto": "https"},
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/probe"
    cookie = response.headers["set-cookie"]
    assert "HttpOnly" in cookie and "Secure" in cookie and "samesite=lax" in cookie.lower()
    # cookie 里不放邮箱原文
    assert OWNER not in cookie
    client.cookies.set(COOKIE, owner_token(OWNER))
    assert client.get("/probe").json() == {"ok": True}
    assert client.get("/api/v1/probe").status_code == 200


def test_scripts_pass_with_the_header(tmp_path):
    client = _client(tmp_path)
    assert client.get("/api/v1/probe", headers={"X-Site-Owner": "OWNER@example.com"}).status_code == 200
    assert client.get("/api/v1/probe", headers={"X-Site-Owner": "other@example.com"}).status_code == 401


def test_forged_cookie_is_refused(tmp_path):
    client = _client(tmp_path)
    client.cookies.set(COOKIE, owner_token("other@example.com"))
    assert client.get("/probe").status_code == 303


def test_next_never_leaves_the_site():
    assert safe_next("/articles/1?x=2") == "/articles/1?x=2"
    for bad in ("https://evil.example", "//evil.example", "/\\evil.example", "", None, "javascript:x"):
        assert safe_next(bad) == "/"
