"""关注页（/watch）：近期有动静的公司和作者的态度转向，人人一样；星标只在浏览器里，服务器不认任何名单。"""

import json
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from researchlib import views as views_mod
from researchlib.ingest.model import ParsedDoc
from researchlib.ingest.store import store_documents
from researchlib.sources import load_sources
from researchlib.web.app import create_app

SHANGHAI = ZoneInfo("Asia/Shanghai")
# (来源, 编号, 几天前, 态度, 判断)。方伟两个来源算同一位作者：公众号两次看好，星球转看淡。
DOCS = [
    ("fangwei-mp", "mp/w1", 50, "正面", "w1 视频号广告库存还没到顶"),
    ("fangwei-mp", "mp/w2", 40, "正面", "w2 广告加载率还能再抬一点"),
    ("fangwei-zsxq", "zx/w3", 10, "负面", "w3 广告加载率见顶，增长要放缓"),
    ("chengfengpolang", "cf/w4", 5, "正面", "w4 回购力度很大，估值不贵"),
]


def _store(conn, settings):
    sources = {source.id: source for source in load_sources(settings.sources_path)}
    now = datetime.now(SHANGHAI).replace(hour=9, minute=0, second=0, microsecond=0)
    for source_id, external_id, ago, _stance, judgment in DOCS:
        doc = ParsedDoc(
            external_id=external_id,
            title=f"腾讯笔记 {external_id}",
            published_at=now - timedelta(days=ago),
            body_md=f"腾讯的广告是这篇的主题。{judgment}。腾讯的视频号、腾讯的回购都在里面。",
            raw_meta={},
            image_refs=[],
        )
        store_documents(conn, source=sources[source_id], docs=[doc], data_dir=settings.data_dir,
                        archive_files=1, images_in_archive=0, errors=[])


def _views(conn, settings, monkeypatch):
    authors = {source.id: source.author for source in load_sources(settings.sources_path)}
    company = conn.execute("SELECT id, name_zh FROM companies WHERE name_zh = '腾讯'").fetchone()
    for _source, external_id, _ago, stance, judgment in DOCS:
        reply = json.dumps(
            {"腾讯": {"judgment": judgment, "mechanism": "", "stance": stance, "quote": "腾讯的广告是这篇的主题"}},
            ensure_ascii=False,
        )
        monkeypatch.setattr(views_mod, "chat", lambda _s, _m, reply=reply, **_k: (reply, "grok-test"))
        row = conn.execute(
            "SELECT id, title, body_text, content_hash, published_at, source_id FROM articles WHERE external_id = %s",
            (external_id,),
        ).fetchone()
        views_mod.extract_article(conn, settings, row, authors[row["source_id"]], [company])
    conn.commit()
    return company


def test_watch_page_lists_recent_activity_and_stance_changes(conn, settings, monkeypatch):
    _store(conn, settings)
    company = _views(conn, settings, monkeypatch)
    with TestClient(create_app(settings)) as client:
        response = client.get("/watch")
        assert response.status_code == 200
        page = response.text
        assert "<h1>关注</h1>" in page and "持仓" not in page
        changes = page.split('id="changes"', 1)[1].split("</section>", 1)[0]
        # 方伟公众号两次看好、星球转看淡：两个来源合成一位作者，算一次转向，两头的判断各一行。
        assert f'href="/companies/{company["id"]}"' in changes and "方伟" in changes
        assert "w2 广告加载率还能再抬一点" in changes and "w3 广告加载率见顶" in changes
        assert "w1 视频号广告库存" not in changes
        # 乘风破浪只有一条看好，不算转向；但近 30 天的判断照样列在公司下面。
        assert "乘风破浪" not in changes
        board = page.split('data-watch-list', 1)[1]
        assert f'data-company="{company["id"]}"' in board and "w4 回购力度很大" in board
        # 50 天前那条不在近 30 天的判断里。
        assert "w1 视频号广告库存" not in board
        # 加星只在浏览器里：服务器不发 cookie，带不带名单样子的参数、cookie，页面都一样。
        assert "set-cookie" not in response.headers
        assert 'aria-pressed="true"' not in page and "is-starred" not in page
        client.cookies.set("research-watch", f"[{company['id']}]")
        other = client.get("/watch", params={"watch": str(company["id"])}).text

        def without_canonical(html):
            # canonical 照抄请求地址，带了参数就不一样；别的部分逐字相同。
            return re.sub(r'<link rel="canonical"[^>]*>', "", html)

        assert without_canonical(other) == without_canonical(page)
