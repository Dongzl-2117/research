"""正文里链到的微信视频号视频：链接下面放上封面、发布者和简介。

方伟有些星球帖是对着一条视频说的（「他讲的有用性指的是……」），正文只有一句话和一个「视频号」链接，
不知道视频讲什么就读不懂。视频页 https://weixin.qq.com/sph/<key> 用浏览器打开能看到封面和简介，
视频本身要在微信里看。微信不让程序直接取（接口回 permission verification failed），所以抓取时不取：
由人或者 AI 用浏览器打开视频页，把看到的写成一行一条的 JSON，用这个命令存进库。

简介是视频发布者写的，不并进正文，免得摘要、判断把它算成作者的话。

    research-linked-videos                     # 列出还没补的链接，不改东西
    research-linked-videos --add < videos.txt  # 存进库，封面下载到 DATA_DIR/images/remote

一行一条：{"key": "Aj14…", "publisher": "…", "intro": "…", "published": 1798715839, "cover": "https://finder.video.qq.com/…"}
打不开的：{"key": "Adgv…", "gone": "视频因违规无法播放"}
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from pathlib import Path

from researchlib.remote_images import FetchError, download, image_extension, store_bytes

LINK = re.compile(r"https?://weixin\.qq\.com/sph/([A-Za-z0-9_-]{4,40})")
KEY = re.compile(r"[A-Za-z0-9_-]{4,40}")


def keys_in(*texts: str | None) -> list[str]:
    """字里链到的视频，按出现的先后，不重复。"""
    return list(dict.fromkeys(key for text in texts if text for key in LINK.findall(text)))


def paragraphs(intro: str) -> list[str]:
    """简介分段，去掉末尾那一串 #话题 和 @账号。"""
    text = (intro or "").rstrip()
    while text and (last := text.split()[-1]).startswith(("#", "@")):
        text = text.removesuffix(last).rstrip()
    return [line.strip() for line in text.splitlines() if line.strip()]


def for_page(conn, *texts: str | None) -> list[dict]:
    """页面上要放的视频。没补的、下架的不列。"""
    keys = keys_in(*texts)
    if not keys:
        return []
    rows = {row["key"]: row for row in conn.execute(
        "SELECT key, publisher, intro, published_at, cover_path FROM linked_videos WHERE key = ANY(%s) AND gone = ''",
        (keys,),
    )}
    return [{**rows[key], "href": f"https://weixin.qq.com/sph/{key}", "intro": paragraphs(rows[key]["intro"])}
            for key in keys if key in rows]


def missing(conn) -> list[dict]:
    """网站上看得到的文章里，链到了、还没补的视频：key、第一篇文章的编号和标题。"""
    from researchlib.author_voice import hide_from_site

    known = {row["key"] for row in conn.execute("SELECT key FROM linked_videos")}
    rows = conn.execute(
        """
        SELECT a.id, a.title, a.body_md, a.raw_meta FROM articles a JOIN sources s ON s.id = a.source_id
        WHERE s.enabled AND a.body_md LIKE '%%weixin.qq.com/sph/%%' ORDER BY a.id
        """
    ).fetchall()
    found: dict[str, dict] = {}
    for row in rows:
        if hide_from_site(row["raw_meta"], row["title"]):
            continue
        for key in keys_in(row["body_md"]):
            if key not in known:
                found.setdefault(key, {"key": key, "article": row["id"], "title": row["title"]})
    return list(found.values())


def add(conn, data_dir: Path, lines: Iterable[str],
        fetch: Callable[[str], tuple[bytes, str]] = download) -> list[str]:
    """存一批，返回每条的结果。一条写错了记下来接着存下一条；封面下不来照样存字，旧封面留着。"""
    report = []
    for line in lines:
        if not line.strip():
            continue
        try:
            item = json.loads(line)
            key = str(item["key"])
            if not KEY.fullmatch(key):
                raise ValueError("key 不对")
            gone = str(item.get("gone") or "").strip()
            publisher = str(item.get("publisher") or "").strip()
            intro = str(item.get("intro") or "").strip()
            if not gone and not (publisher and intro):
                raise ValueError("缺发布者或简介")
            published = datetime.fromtimestamp(int(item["published"]), UTC) if item.get("published") else None
        except (ValueError, KeyError, TypeError, AttributeError, OverflowError, OSError) as exc:
            report.append(f"没存：{exc}：{line.strip()[:60]}")
            continue
        cover, note = "", ""
        if item.get("cover") and not gone:
            try:
                data, kind = fetch(str(item["cover"]))
                ext = image_extension(data, kind)
                if not ext:
                    raise FetchError("不是图片")
                _digest, cover = store_bytes(data_dir, data, ext)
            except FetchError as exc:
                note = f"，封面没下来：{exc}"
        conn.execute(
            """
            INSERT INTO linked_videos (key, publisher, intro, published_at, cover_path, gone)
            VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (key) DO UPDATE SET
              publisher = EXCLUDED.publisher, intro = EXCLUDED.intro, published_at = EXCLUDED.published_at,
              cover_path = CASE WHEN EXCLUDED.cover_path <> '' THEN EXCLUDED.cover_path
                                ELSE linked_videos.cover_path END,
              gone = EXCLUDED.gone, noted_at = now()
            """,
            (key, publisher, intro, published, cover, gone),
        )
        conn.commit()
        report.append(f"{key} {'记成打不开' if gone else '存好了'}{'，有封面' if cover else ''}{note}")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="正文里链到的视频号视频：列出没补的，或者存封面、发布者和简介")
    parser.add_argument("--add", action="store_true", help="从标准输入读，一行一条 JSON")
    args = parser.parse_args(argv)
    from researchlib.config import Settings
    from researchlib.db import prepare

    settings = Settings.from_env()
    conn = prepare(settings)
    try:
        if args.add:
            report = add(conn, settings.data_dir, sys.stdin)
            print("\n".join(report) or "没有读到内容")
            return 1 if any(line.startswith("没存") for line in report) or not report else 0
        rows = missing(conn)
    finally:
        conn.close()
    print(f"还没补的视频 {len(rows)} 条")
    for row in rows:
        print(f"https://weixin.qq.com/sph/{row['key']}  文章 {row['article']} {row['title'][:40]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
