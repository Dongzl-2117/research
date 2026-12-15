"""站长认证：改状态的接口只认站长口令，问库按 IP 限次时认出是谁在问。

和 experiment_access.py 的约定一样：没有默认登录，不信任请求自报的身份（代理头、客户端写的 owner 字段都不算）。
口令只有一个，环境变量 RESEARCH_OWNER_TOKEN，至少 MIN_TOKEN_CHARS 个字符；没设或太短就当没配置，
改状态的接口一律 403（不放行）。两种带法：

- 请求头 X-Research-Owner: <口令>，给命令行和脚本用。浏览器跨站发不出自定义请求头，
  所以带了 Origin 就要是本站，没带也行（curl 不带）。
- Cookie research_owner，给站长自己的浏览器用：在 /owner 页贴一次口令换来，HttpOnly、Secure、SameSite=Strict，
  值由口令算出（HMAC），Cookie 里没有口令原文，换口令以后旧 Cookie 自动失效。浏览器会自动带 Cookie，
  所以靠 Cookie 的写请求必须带本站的 Origin，没有 Origin 的一律拒绝（防跨站伪造）。

打开页面（GET）时只用来决定显示哪些按钮、问库菜单给不给选，真正改状态的请求在路由里再核一次。
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress

from fastapi import HTTPException, Request

from researchlib.ask import Asker

OWNER_HEADER = "x-research-owner"
OWNER_COOKIE = "research_owner"
OWNER_PAGE = "/owner"
# 口令太短等于没设：按没配置处理，改状态的接口照样 403。生成办法见 docs/deploy.md「站长口令」。
MIN_TOKEN_CHARS = 32
COOKIE_DAYS = 180
_COOKIE_LABEL = b"research-owner-cookie-v1"
_CLIENT_LABEL = "research-ask-client-v1"
NOT_CONFIGURED = "站长口令没配置，这个操作关着"
NOT_OWNER = "只有站长能做这个操作"


def configured_token(settings) -> str:
    """配置的站长口令；没设或少于 MIN_TOKEN_CHARS 个字符时是空字符串。"""
    token = str(getattr(settings, "owner_token", "") or "")
    return token if len(token) >= MIN_TOKEN_CHARS else ""


def _same(left: str, right: str) -> bool:
    """定长比较：两边先各算一次 SHA-256，长度不同、字符不同都不从耗时上漏出来。"""
    first = hashlib.sha256(left.encode("utf-8", "surrogatepass")).digest()
    second = hashlib.sha256(right.encode("utf-8", "surrogatepass")).digest()
    return hmac.compare_digest(first, second)


def token_matches(settings, presented: str) -> bool:
    token = configured_token(settings)
    return bool(token) and bool(presented) and _same(presented, token)


def cookie_value(token: str) -> str:
    return hmac.new(token.encode("utf-8"), _COOKIE_LABEL, hashlib.sha256).hexdigest()


def same_origin(request: Request, *, require: bool) -> bool:
    """Origin 是本站。require 为真时没有 Origin 也算不是；浏览器标了 cross-site 的一律不是。"""
    if request.headers.get("sec-fetch-site") == "cross-site":
        return False
    origin = request.headers.get("origin")
    if not origin:
        return not require
    host = request.headers.get("host", "")
    public = str(getattr(request.app.state.settings, "public_base_url", "") or "")
    return origin.split("://", 1)[-1] == host or origin == public


def _header_owner(request: Request, token: str) -> bool:
    presented = request.headers.get(OWNER_HEADER) or ""
    return bool(presented) and _same(presented, token)


def _cookie_owner(request: Request, token: str) -> bool:
    presented = request.cookies.get(OWNER_COOKIE) or ""
    return bool(presented) and _same(presented, cookie_value(token))


def is_owner(request: Request) -> bool:
    """这次请求是不是站长发的。没配置口令时永远不是。"""
    token = configured_token(request.app.state.settings)
    if not token:
        return False
    if _header_owner(request, token):
        return same_origin(request, require=False)
    if _cookie_owner(request, token):
        if request.method in {"GET", "HEAD"}:
            return True
        return same_origin(request, require=True)
    return False


def require_owner(request: Request) -> None:
    """改状态的路由开头调：不是站长就 403。"""
    if not configured_token(request.app.state.settings):
        raise HTTPException(status_code=403, detail=NOT_CONFIGURED)
    if not is_owner(request):
        raise HTTPException(status_code=403, detail=NOT_OWNER)


def client_ip(request: Request) -> str:
    """问库按 IP 限次用的地址。

    应用只听本机端口，外面的请求都经 Cloudflare Tunnel 进来，容器看到的对端地址是同一个网关，分不出人。
    Cloudflare 在边缘把 CF-Connecting-IP 换成真实访客地址（访客自己填的会被覆盖），所以设了 RESEARCH_TRUST_CF_IP=1、
    请求又带着 Cloudflare 的 CF-Ray 时用它；别的情况（本机直连、没开信任）用对端地址。
    只要端口不对公网开放，这个头只有 Cloudflare 和本机进程能填，本机进程本来就是可信的。
    """
    settings = request.app.state.settings
    if getattr(settings, "trust_cf_ip", False) and request.headers.get("cf-ray"):
        raw = (request.headers.get("cf-connecting-ip") or "").strip()
        try:
            return str(ipaddress.ip_address(raw))
        except ValueError:
            pass
    return request.client.host if request.client else ""


def client_key(request: Request) -> str:
    """按 IP 计数用的键：IPv6 按 /64 合并（一户人家一整段地址，逐个换不算新访客），存的是带密钥的哈希，不存原始地址。"""
    raw = client_ip(request)
    try:
        address = ipaddress.ip_address(raw)
        value = str(ipaddress.ip_network(f"{address}/64", strict=False)) if address.version == 6 else str(address)
    except ValueError:
        value = raw or "unknown"
    secret = configured_token(request.app.state.settings) or _CLIENT_LABEL
    return hmac.new(secret.encode("utf-8"), f"{_CLIENT_LABEL}:{value}".encode(), hashlib.sha256).hexdigest()[:32]


def asker(request: Request) -> Asker:
    return Asker(owner=is_owner(request), client=client_key(request))
