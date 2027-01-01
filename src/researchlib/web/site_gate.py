"""网站只给站长一个人用：输入站长邮箱才放行（Zhilin 12-15：「先简单通过输入邮箱放行」）。

宿主机 .env 设了 SITE_OWNER_EMAIL 才开这道门；没设就和以前一样，谁都能看。
这道门只认邮箱本身，不发验证码。邮箱不算秘密，挡的是扫站的机器人和路人，挡不住知道这个邮箱的人。
邮箱只写在 Mac mini 的 .env，不进仓库（仓库是公开的）。

- 浏览器：没登录的打开任何页面都转到 /login，输对邮箱写一个一年的 cookie，值是邮箱的 HMAC，不存邮箱原文。
  /logout 清掉。
- 脚本和 AI（JSON 接口、MCP）：请求头带 `X-Site-Owner: <邮箱>`。没带的 /api/ 回 401 JSON。
- 不拦：/login、/logout、/health（自动上线在本机读它等新提交）、/robots.txt、/favicon.svg、/favicon.ico、/static/。
"""

from __future__ import annotations

import hashlib
import hmac
from html import escape
from urllib.parse import quote

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse

from researchlib.web.assets import FAVICON_PATHS

COOKIE = "site_owner"
HEADER = "x-site-owner"
COOKIE_MAX_AGE = 365 * 24 * 3600
OPEN_PATHS = frozenset({"/login", "/logout", "/health", "/robots.txt"}) | FAVICON_PATHS

LOGIN_PAGE = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow">
<title>投资研究库</title>
<link rel="icon" href="/favicon.svg" type="image/svg+xml">
<style>
body{{font-family:system-ui,-apple-system,sans-serif;max-width:22rem;margin:18vh auto;padding:0 1rem}}
label,input,button{{display:block;width:100%;box-sizing:border-box;font-size:1rem}}
input,button{{margin-top:.5rem;padding:.6rem}}
p.err{{color:#b3261e}}
</style></head>
<body><h1>投资研究库</h1>
<form method="post" action="/login">
<input type="hidden" name="next" value="{next}">
<label>邮箱<input type="email" name="email" autocomplete="email" required autofocus></label>
{error}<button type="submit">进入</button>
</form></body></html>
"""


def normalize(email: str) -> str:
    return email.strip().lower()


def owner_token(email: str) -> str:
    """cookie 里存的值。知道邮箱就能算出来，和这道门本身一样强，不另设密钥。"""
    return hmac.new(normalize(email).encode(), b"research-site-gate-v1", hashlib.sha256).hexdigest()


def is_open_path(path: str) -> bool:
    return path in OPEN_PATHS or path.startswith("/static/")


def safe_next(target: str | None) -> str:
    """登录后回到站内原来那一页；站外地址、//host、反斜杠一律回首页。"""
    if not target or not target.startswith("/") or target.startswith("//") or "\\" in target:
        return "/"
    return target


def is_owner(request: Request, email: str) -> bool:
    wanted = normalize(email)
    header = request.headers.get(HEADER)
    if header is not None and hmac.compare_digest(normalize(header).encode(), wanted.encode()):
        return True
    cookie = request.cookies.get(COOKIE)
    return cookie is not None and hmac.compare_digest(cookie.encode(), owner_token(wanted).encode())


def _is_https(request: Request) -> bool:
    # 经 Cloudflare Tunnel 进来的请求到源站是 http，原本的协议在 X-Forwarded-Proto。
    return request.url.scheme == "https" or request.headers.get("x-forwarded-proto", "").lower() == "https"


def _login_page(next_path: str, error: str = "", status_code: int = 200) -> HTMLResponse:
    error_html = f'<p class="err">{escape(error)}</p>' if error else ""
    return HTMLResponse(
        LOGIN_PAGE.format(next=escape(next_path, quote=True), error=error_html), status_code=status_code
    )


def install_site_gate(app: FastAPI, email: str) -> None:
    """挂登录页和门禁中间件。要在 GZip、privacy_headers 这些中间件之前调用，门禁就在它们里面一层，
    拦下来的回应照样带那几个响应头。"""

    @app.get("/login", include_in_schema=False)
    async def login_page(request: Request, next: str = "/"):
        target = safe_next(next)
        if is_owner(request, email):
            return RedirectResponse(target, status_code=303)
        return _login_page(target)

    @app.post("/login", include_in_schema=False)
    async def login(request: Request):
        form = await request.form()
        target = safe_next(str(form.get("next") or "/"))
        given = str(form.get("email") or "")
        if not hmac.compare_digest(normalize(given).encode(), normalize(email).encode()):
            return _login_page(target, "该邮箱没有访问权限。", status_code=403)
        response = RedirectResponse(target, status_code=303)
        response.set_cookie(
            COOKIE,
            owner_token(email),
            max_age=COOKIE_MAX_AGE,
            httponly=True,
            samesite="lax",
            secure=_is_https(request),
        )
        return response

    @app.get("/logout", include_in_schema=False)
    async def logout():
        response = RedirectResponse("/login", status_code=303)
        response.delete_cookie(COOKIE)
        return response

    @app.middleware("http")
    async def site_gate(request: Request, call_next):
        path = request.url.path
        if is_open_path(path) or is_owner(request, email):
            return await call_next(request)
        if path.startswith("/api/"):
            return JSONResponse(
                {"error": {"status": 401, "message": f"要先登录：请求头带 {HEADER}"}}, status_code=401
            )
        if request.method in ("GET", "HEAD"):
            query = request.url.query
            target = path + (f"?{query}" if query else "")
            return RedirectResponse(f"/login?next={quote(target, safe='')}", status_code=303)
        return PlainTextResponse("要先登录", status_code=401)
