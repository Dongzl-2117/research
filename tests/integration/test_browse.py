import os
import re
from dataclasses import replace
from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from researchlib import ask as ask_module
from researchlib.backfill import backfill_published_at
from researchlib.ingest.model import ParsedDoc
from researchlib.ingest.store import store_documents
from researchlib.seed import load_sample
from researchlib.sources import load_sources
from researchlib.textutil import SHANGHAI
from researchlib.web.app import create_app

UTC = ZoneInfo("UTC")


def _source(settings, source_id):
    return next(source for source in load_sources(settings.sources_path) if source.id == source_id)


def _doc(external_id, title, when, body, source_hint=""):
    return ParsedDoc(
        external_id=external_id,
        title=title,
        published_at=when,
        body_md=body,
        raw_meta={"format": "markdown", "filename": source_hint or f"{external_id}.md"},
        image_refs=[],
    )


def test_home_pages_by_shanghai_day(conn, settings):
    fangwei = _source(settings, "fangwei-mp")
    other = _source(settings, "chengfengpolang")
    store_documents(
        conn,
        source=fangwei,
        docs=[
            _doc("late", "边界十点", datetime(2024, 3, 13, 2, 0, tzinfo=UTC), "十点这篇。"),
            _doc("early", "边界凌晨", datetime(2024, 3, 12, 16, 5, tzinfo=UTC), "凌晨这篇。"),
            _doc("prev", "前一天", datetime(2024, 3, 12, 15, 0, tzinfo=UTC), "前一天这篇。"),
            _doc("none", "没有日期", None, "日期空着。"),
        ],
        data_dir=settings.data_dir,
        archive_files=4,
        images_in_archive=0,
        errors=[],
    )
    store_documents(
        conn,
        source=other,
        docs=[_doc("other-day", "别的来源", datetime(2024, 3, 13, 3, 0, tzinfo=UTC), "另一处。")],
        data_dir=settings.data_dir,
        archive_files=1,
        images_in_archive=0,
        errors=[],
    )
    app = create_app(replace(settings, days_per_page=1))
    with TestClient(app) as client:
        first = client.get("/")
        assert first.status_code == 200
        text = first.text
        # 页面上不再写怎么排序这类说明。
        assert "按日期从新到旧" not in text
        assert text.find("3月13日") < text.find("边界十点") < text.find("边界凌晨")
        assert text.find("10:00") < text.find("00:05")
        assert "前一天" not in text
        assert "没有日期" not in text
        assert "2024年" in text
        assert "星期三" in text
        assert text.count('hidden aria-expanded="true" aria-controls="slots-2024-03-13"') == 2
        assert 'class="slots" id="slots-2024-03-13"' in text
        second = client.get("/", params={"page": 2})
        assert "前一天" in second.text
        assert "23:00" in second.text
        assert "边界十点" not in second.text
        third = client.get("/", params={"page": 3})
        assert "日期不详" in third.text
        assert "没有日期" in third.text
        filtered = client.get("/", params={"source": "fangwei-mp"})
        assert "边界十点" in filtered.text
        assert "别的来源" not in filtered.text
        assert "只看这个来源" not in filtered.text
        assert client.get("/authors/林文丰").status_code == 200
        assert client.get("/authors/没有这个人").status_code == 404


def test_search_ranks_title_above_body_and_matches_author(conn, settings):
    source = _source(settings, "fangwei-mp")
    store_documents(
        conn,
        source=source,
        docs=[
            _doc("title-only", "腾讯旧闻", datetime(2023, 1, 2, tzinfo=SHANGHAI), "这篇正文不写那个公司名。"),
            _doc("title-hit", "腾讯专文", datetime(2024, 1, 2, tzinfo=SHANGHAI), "正文里也写到腾讯一次。"),
            _doc("body-hit", "别的题目", datetime(2024, 6, 1, tzinfo=SHANGHAI), "只在正文里写到腾讯一次。"),
            _doc("body-only", "冷门词", datetime(2024, 6, 2, tzinfo=SHANGHAI), "正文里有一个独有词条甲乙丙。"),
        ],
        data_dir=settings.data_dir,
        archive_files=3,
        images_in_archive=0,
        errors=[],
    )
    app = create_app(settings)
    with TestClient(app) as client:
        ranked = client.get("/search", params={"q": "腾讯", "view": "article"})
        assert ranked.status_code == 200
        assert "<mark>腾讯</mark>专文" in ranked.text
        assert ranked.text.find("专文") < ranked.text.find("别的题目")
        # 只有标题写到它的，也列。
        assert "<mark>腾讯</mark>旧闻" in ranked.text
        assert '<option value="author:方伟">方伟（3 篇）</option>' in ranked.text
        body = client.get("/search", params={"q": "独有词条甲乙丙"})
        assert "冷门词" in body.text
        author = client.get("/search", params={"q": "方伟"})
        assert "冷门词" in author.text
        # 搜作者名：列他的文章，框下面给作者页的链接。
        assert 'href="/authors/%E6%96%B9%E4%BC%9F">方伟的文章</a>' in author.text
        missing = client.get("/search", params={"q": "绝无此词xyz"})
        assert "没有找到" in missing.text
        assert "换个词" not in missing.text


def test_search_links_cross_listed_aliases_in_both_views(conn, settings):
    with TestClient(create_app(settings)) as client:
        def targets(query, view):
            page = client.get("/search", params={"q": query, "view": view, "author": "方伟"})
            assert page.status_code == 200
            return re.findall(r'<a class="place" href="/companies/\d+">([^ <]+)公司页', page.text)

        for view in ("passage", "article"):
            assert targets("baba", view) == targets("BABA", view) == ["阿里巴巴"]
            assert targets("02318.hk", view) == targets("601318.sh", view) == ["中国平安"]
            assert targets("JD", view) == ["京东"]
            assert targets("jd", view) == []
            assert targets("b站", view) == []
            # 问题里写到的公司也给公司页，不只是整个框里就写着公司名的时候。
            assert targets("BABA收益", view) == ["阿里巴巴"]


def test_search_says_how_many_matches_paging_reaches(conn, settings, monkeypatch):
    from researchlib import retrieval

    source = _source(settings, "fangwei-mp")
    bodies = [
        "第一篇讲独有词条甲乙丙的来历，从一九九八年说起。",
        "第二篇换个角度：独有词条甲乙丙在海外市场怎么卖。",
        "第三篇是读者问答，只顺带提到独有词条甲乙丙。",
    ]
    store_documents(
        conn,
        source=source,
        docs=[
            _doc(f"pool-{n}", f"第{n + 1}篇", datetime(2024, 1, n + 1, tzinfo=SHANGHAI), body)
            for n, body in enumerate(bodies)
        ],
        data_dir=settings.data_dir,
        archive_files=3,
        images_in_archive=0,
        errors=[],
    )
    original = retrieval._candidates

    def one_passage(conn, query, scope, limit=0, *, enough=None):
        # 线上候选段落最多 2000 个，常见词全部命中的文章比这多；这里压到 1 个来模拟。
        return original(conn, query, scope, 1, enough=1)

    monkeypatch.setattr(retrieval, "_candidates", one_passage)
    with TestClient(create_app(settings)) as client:
        page = client.get("/search", params={"q": "独有词条甲乙丙", "view": "article"})
        assert "3 篇写全了，能翻到前 1 篇" in page.text
        api = client.get("/api/v1/search", params={"q": "独有词条甲乙丙"}).json()
        assert api["total"] == 3 and api["listed"] == 1 and api["next_offset"] is None
    monkeypatch.undo()
    with TestClient(create_app(settings)) as client:
        assert "能翻到前" not in client.get("/search", params={"q": "独有词条甲乙丙", "view": "article"}).text


def test_backfill_fills_null_dates_from_stored_text(conn, settings):
    source = _source(settings, "fangwei-mp")
    store_documents(
        conn,
        source=source,
        docs=[
            ParsedDoc(
                external_id="bf-front",
                title="有前言日期",
                published_at=None,
                body_md="---\ndate: 2024年5月1日 21:05\n---\n正文\n",
                raw_meta={"format": "markdown", "filename": "plain.md"},
                image_refs=[],
            ),
            ParsedDoc(
                external_id="bf-name",
                title="有文件名日期",
                published_at=None,
                body_md="没有前言。\n",
                raw_meta={"format": "markdown", "filename": "2023-12-01-note.md"},
                image_refs=[],
            ),
            ParsedDoc(
                external_id="bf-none",
                title="没有日期",
                published_at=None,
                body_md="完全没有日期。\n",
                raw_meta={"format": "markdown", "filename": "plain.md"},
                image_refs=[],
            ),
        ],
        data_dir=settings.data_dir,
        archive_files=3,
        images_in_archive=0,
        errors=[],
    )
    stats = backfill_published_at(conn)
    assert stats == {"scanned": 3, "updated": 2, "remaining": 1}
    rows = {
        row["external_id"]: row
        for row in conn.execute("SELECT external_id, published_at, raw_meta FROM articles").fetchall()
    }
    front = rows["bf-front"]["published_at"].astimezone(SHANGHAI)
    assert (front.month, front.day, front.hour, front.minute) == (5, 1, 21, 5)
    assert rows["bf-front"]["raw_meta"]["date_source"] == "frontmatter"
    named = rows["bf-name"]["published_at"].astimezone(SHANGHAI)
    assert (named.year, named.month, named.day) == (2023, 12, 1)
    assert rows["bf-none"]["published_at"] is None


def test_day_page_shows_real_clock_and_summary(conn, settings):
    source = _source(settings, "fangwei-zsxq")
    talk = _doc(
        "talk-1329",
        "方伟知识星球短帖",
        datetime(2024, 10, 19, tzinfo=SHANGHAI),
        "这篇短帖在讲宁德时代的产能。宁德时代的客户。宁德时代的价格。\n\n比如腾讯当年、腾讯的做法、腾讯也这么干过。\n",
    )
    talk.raw_meta = {
        "format": "markdown",
        "filename": "talk.md",
        "date_source": "frontmatter",
        "time_known": False,
        "create_time": "2024-10-19T05:29:00+00:00",
    }
    midnight = _doc(
        "real-midnight",
        "正好午夜",
        datetime(2024, 10, 19, tzinfo=SHANGHAI),
        "这一篇的时间就是零点。\n",
    )
    midnight.raw_meta = {
        "format": "markdown",
        "filename": "midnight.md",
        "date_source": "meta",
        "time_known": True,
        "create_time": "2024-10-19T00:00:00+08:00",
    }
    store_documents(
        conn,
        source=source,
        docs=[talk, midnight],
        data_dir=settings.data_dir,
        archive_files=2,
        images_in_archive=0,
        errors=[],
    )
    tencent = conn.execute("SELECT id FROM companies WHERE name_zh = '腾讯'").fetchone()["id"]
    app = create_app(settings)
    with TestClient(app) as client:
        home = client.get("/")
        assert home.status_code == 200
        assert "13:29" in home.text
        assert "00:00" in home.text
        assert "AI 整合" not in home.text
        assert 'href="/days/2024-10-19"' in home.text
        # 卡片上不挂一带而过的公司标签（首页顶部的持仓近况会链到腾讯，那不算卡片标签）。
        assert f'class="tag depth-passing" href="/companies/{tencent}"' not in home.text
        assert f'href="/companies/{tencent}">腾讯</a></li>' not in home.text
        day = client.get("/days/2024-10-19")
        assert day.status_code == 200
        assert "日汇总" in day.text
        assert '<input type="hidden" name="slot_day" value="2024-10-19">' in day.text
        assert "方伟知识星球短帖" in day.text
        assert "13:29" in day.text
        assert "AI 整合" not in day.text
        assert client.get("/days/not-a-day").status_code == 404


def test_bad_ids_and_bodies_get_404_and_400(conn, settings):
    """编号不是数字的页面和接口回 404，和 /api/v1/articles/abc 一样，不回 FastAPI 的 422 英文 JSON；
    问库接口和 MCP 收到不是对象的 JSON 回 400 和 -32602，不回 500。"""
    with TestClient(create_app(settings)) as client:
        for path in ("/articles/abc", "/companies/abc", "/ask/abc"):
            page = client.get(path)
            assert page.status_code == 404
            assert "这里没有内容" in page.text
        for path in ("/api/v1/articles/abc", "/api/v1/companies/abc", "/api/v1/answers/abc"):
            reply = client.get(path)
            assert reply.status_code == 404
            assert reply.json() == {"error": {"status": 404, "message": "Not Found"}}
        for body in ("[1, 2]", '"腾讯怎么样"', "null"):
            reply = client.post("/api/v1/ask", content=body, headers={"content-type": "application/json"})
            assert reply.status_code == 400
            assert reply.json()["error"]["message"] == "请求体要是 JSON 对象"
        call = client.post("/api/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": ["search"]})
        assert call.json()["error"]["code"] == -32602


def test_nul_and_out_of_range_numbers_are_not_500(conn, settings, monkeypatch):
    """地址里的 %00（解出来是 NUL 字符）和超出 bigint 的数字，以前查到 Postgres 或文件系统才报错，回 500。"""
    os.environ["ALLOW_SAMPLE_SEED"] = "1"
    load_sample(conn, settings)
    monkeypatch.setattr(ask_module, "chat", lambda _s, messages, **_k: ("宁德时代在扩产能[1]。", "test-model"))
    monkeypatch.setattr(ask_module, "llm_configured", lambda _settings: True)
    huge = "9" * 30
    with TestClient(create_app(settings)) as client:
        for path in ("/search?q=%00", '/search?q="宁德%00时代"', "/media/%00", "/media/a%00.png"):
            page = client.get(path)
            assert page.status_code == 404, path
            assert "这里没有内容" in page.text and page.headers["X-Frame-Options"] == "DENY"
        reply = client.get("/api/v1/search", params={"q": "宁德\x00时代"})
        assert reply.status_code == 404 and reply.json()["error"]["status"] == 404
        # 超出 bigint 的 offset 和不是数字的一样当没给；bigint 之内的照常翻页，翻过头是空的。
        first = client.get("/api/v1/articles").json()["items"]
        assert client.get(f"/api/v1/articles?offset={huge}").json()["items"] == first
        assert client.get(f"/api/v1/articles?offset={2**63 - 1}").json()["items"] == []
        mcp = client.post(
            "/api/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {
                    "name": "search_library",
                    "arguments": {"q": "宁德\x00时代", "level": "article", "offset": 10**30},
                },
            },
        )
        assert mcp.status_code == 200 and mcp.json()["result"].get("isError") is not True
        # 请求体里的 NUL（问库的 JSON、表单）走不到地址那一关：检索和存问题时换成空格。
        asked = client.post("/api/v1/ask", json={"question": "宁德时代\x00的库存和产能", "wait": True})
        assert asked.status_code == 200 and asked.json()["id"]
        posted = client.post("/ask", data={"q": "宁德时代\x00的产能"}, follow_redirects=False)
        assert posted.status_code == 303
    stored = conn.execute("SELECT question FROM llm_answers ORDER BY id").fetchall()
    assert [row["question"] for row in stored] == ["宁德时代 的库存和产能", "宁德时代 的产能"]


def test_named_author_respects_selected_source_and_author(conn, settings):
    load_sample(conn, settings)
    with TestClient(create_app(settings)) as client:
        def results(**params):
            response = client.get("/api/v1/search", params=params)
            assert response.status_code == 200
            return response.json()

        for selected in ({"source": "chengfengpolang"}, {"author": "乘风破浪"}):
            for query in ("方伟", "方伟 微软"):
                found = results(q=query, **selected)
                assert found["total"] == 0 and found["items"] == []
                page = client.get("/search", params={"q": query, **selected})
                assert f"没有找到「{query}」" in page.text

        assert results(q="方伟", source="fangwei-mp")["total"] > 0
        topical = results(q="微软", source="chengfengpolang")["items"]
        assert topical
        article_id = topical[0]["id"]
        assert results(q="方伟", article=article_id)["items"][0]["id"] == article_id
        for level in ("passage", "chunk"):
            assert results(q="方伟 微软", source="chengfengpolang", level=level)["passages"] == []
