"""Stratechery 会员源的正文里，每个链接各去哪里：抓完问一遍，记下来。

个人 RSS 给的正文（11-18 起都从那里抓），链接写的全是它自己的跳转地址 ``stratechery.passport.online/c/…``：看不出去的是
哪一篇，点开还要先过它的网站。12-25 数过，53 篇里 1,012 个；试问的 42 个里 14 个去的是 Stratechery 别的文章，库里都有。

逐个问一遍往哪儿转（只看答复里写的去向，不跟过去），记进 ``link_targets``。页面和接口上换成那个网址，库里有的就在站内
打开（``mdlinks.py``）。正文不改：正文一变，译文、摘要、判断都得跟着重做。

跳转地址里带着订阅者自己的标记，不打印、不写进报错，表里只存它的 sha256。

    docker compose exec app research-link-targets
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import re
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit

SOURCE_ID = "stratechery"
USER_AGENT = "research-archive/1.0 (+stratechery member feed)"
LINK = re.compile(r"https://stratechery\.passport\.online/c/[A-Za-z0-9._~-]+")
_OWN_SITE = re.compile(r"(?:.+\.)?(?:stratechery\.com|passport\.online)")
# 连着这么多个没答上来就停：多半是限流或者断网，剩下的下次再问。
_GIVE_UP = 5


def links_in(*texts: str) -> list[str]:
    """这几段正文里的跳转地址，按出现的先后，一个只列一次。"""
    return list(dict.fromkeys(link for text in texts for link in LINK.findall(text)))


def key(link: str) -> str:
    return hashlib.sha256(link.encode()).hexdigest()


def known(conn, links: list[str]) -> dict[str, str]:
    """这几个跳转地址各去哪个网址。没问过的、没有去向的不在里面。"""
    if not links:
        return {}
    by_key = {key(link): link for link in links}
    rows = conn.execute("SELECT link, target FROM link_targets WHERE link = ANY(%s) AND target <> ''",
                        (list(by_key),)).fetchall()
    return {by_key[row["link"]]: row["target"] for row in rows}


def tidy(target: str) -> str:
    """去掉统计用的参数。它自己的几个网站，参数里可能带着登录用的标记，整串去掉。不是网页地址的交回空。"""
    parts = urlsplit(target.strip())
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return ""
    query = "" if _OWN_SITE.fullmatch(parts.hostname) else "&".join(
        part for part in parts.query.split("&") if not part.lower().startswith("utm_"))
    return urlunsplit((parts.scheme, parts.netloc, parts.path, query, parts.fragment))


class _Stay(urllib.request.HTTPRedirectHandler):
    """不跟过去，只看往哪儿转。"""

    def redirect_request(self, *args, **kwargs):
        return None


_OPENER = urllib.request.build_opener(_Stay)


def ask(link: str) -> str | None:
    """这个跳转地址去哪个网址。答了但没有去向的是空字；限流、出错、连不上的是 None，下次再问。"""
    try:
        with _OPENER.open(urllib.request.Request(link, headers={"User-Agent": USER_AGENT}), timeout=20):
            return ""
    except urllib.error.HTTPError as reply:
        with reply:
            if reply.code in (301, 302, 303, 307, 308):
                return tidy(reply.headers.get("Location") or "")
            return "" if reply.code in (404, 410) else None
    except (OSError, http.client.HTTPException):
        return None


def pending(conn) -> list[str]:
    """还没问过的，新文章里的排前面。"""
    rows = conn.execute(
        "SELECT body_md FROM articles WHERE source_id = %s AND body_md LIKE %s"
        " ORDER BY published_at DESC NULLS LAST, id DESC",
        (SOURCE_ID, "%stratechery.passport.online/c/%"),
    ).fetchall()
    asked = {row["link"] for row in conn.execute("SELECT link FROM link_targets")}
    return [link for link in links_in(*(row["body_md"] for row in rows)) if key(link) not in asked]


@dataclass
class Report:
    found: int = 0
    empty: int = 0
    silent: int = 0
    left: int = 0

    def render(self) -> str:
        return (f"链接去向：问到 {self.found:,} 个，没有去向的 {self.empty:,} 个，"
                f"没答上来 {self.silent:,} 个，还没问的 {self.left:,} 个")


def refresh(conn, limit: int, pause: float, ask: Callable[[str], str | None] = ask) -> Report:
    """问还没问过的，最多 limit 个，问到一个存一个。"""
    links = pending(conn)
    conn.commit()
    report = Report(left=len(links))
    silent = 0
    for number, link in enumerate(links[:limit]):
        if number and pause:
            time.sleep(pause)
        target = ask(link)
        report.left -= 1
        if target is None:
            report.silent += 1
            silent += 1
            if silent >= _GIVE_UP:
                break
            continue
        silent = 0
        report.found += bool(target)
        report.empty += not target
        conn.execute("INSERT INTO link_targets (link, target) VALUES (%s, %s) ON CONFLICT (link) DO NOTHING",
                     (key(link), target))
        conn.commit()
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="问一遍 Stratechery 会员源里的跳转链接各去哪里，不花钱")
    parser.add_argument("--limit", type=int, default=300, help="这次最多问几个（默认 300，一个不到一秒）")
    parser.add_argument("--pause", type=float, default=0.3, help="两个之间停几秒（默认 0.3）")
    args = parser.parse_args(argv)

    from researchlib.config import Settings
    from researchlib.db import prepare

    conn = prepare(Settings.from_env())
    try:
        report = refresh(conn, max(args.limit, 0), max(args.pause, 0.0))
    finally:
        conn.close()
    print(report.render())
    return 1 if report.silent and not (report.found or report.empty) else 0


if __name__ == "__main__":
    sys.exit(main())
