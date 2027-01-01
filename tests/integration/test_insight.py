"""观点用起来：论点地图、首页持仓近况的最近判断、文章页同期别人怎么看、MCP 取观点；
长文的输入；失败记次数；出问题才提示；引用落到正文那一段。"""

import json
import threading
from dataclasses import replace
from datetime import datetime
from html import escape
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from researchlib import ask as ask_mod
from researchlib import digest as digest_mod
from researchlib import llm as llm_mod
from researchlib import theses as theses_mod
from researchlib import views as views_mod
from researchlib.excerpt import VIEWS_LIMIT
from researchlib.failures import clear_failure, note_failure
from researchlib.health import write_status
from researchlib.ingest.model import ParsedDoc
from researchlib.ingest.store import store_documents
from researchlib.llm import llm_configured
from researchlib.sources import enabled_sources, load_sources
from researchlib.web.app import create_app

SHANGHAI = ZoneInfo("Asia/Shanghai")
DOCS = [
    ("fangwei-mp", "mp/t1", 1, "腾讯的广告加载率还有提升空间，腾讯视频号的商业化刚开始，腾讯的游戏也稳住了。"),
    ("chengfengpolang", "cf/t2", 6, "腾讯的估值已经不便宜，腾讯的广告增长在放缓，腾讯回购的力度很大。"),
    ("gudujinhuati", "gd/t3", 12, "腾讯的视频号就是新的朋友圈，腾讯会把交易接进来，腾讯的广告库存还会涨。"),
    ("fangwei-zsxq", "zx/t4", 20, "腾讯的游戏版号恢复了，腾讯的新游戏排期很满，腾讯明年的收入会更好看。"),
]


def _store_all(conn, settings):
    sources = {source.id: source for source in load_sources(settings.sources_path)}
    for source_id, external_id, day, body in DOCS:
        doc = ParsedDoc(
            external_id=external_id,
            title=f"腾讯笔记 {external_id}",
            published_at=datetime(2026, 9, day, 9, 0, tzinfo=SHANGHAI),
            body_md=body,
            raw_meta={},
            image_refs=[],
        )
        store_documents(conn, source=sources[source_id], docs=[doc], data_dir=settings.data_dir,
                        archive_files=1, images_in_archive=0, errors=[])


def _tencent(conn):
    return conn.execute("SELECT id, name_zh FROM companies WHERE name_zh = '腾讯'").fetchone()


def _row(conn, external_id):
    return conn.execute(
        "SELECT id, title, body_text, content_hash, published_at, source_id FROM articles WHERE external_id = %s",
        (external_id,),
    ).fetchone()


JUDGMENTS = {
    "mp/t1": "mp/t1 的判断：视频号广告库存还没到顶，加载率还能抬",
    "cf/t2": "cf/t2 的判断：视频号广告库存见顶了，加载率抬不上去",
    "gd/t3": "gd/t3 的判断：视频号就是新的广告库存，交易进来以后出价会更高",
    "zx/t4": "zx/t4 的判断：游戏版号恢复了，新游戏的排期很满",
}


def _views(conn, settings, monkeypatch):
    stances = {"mp/t1": "正面", "cf/t2": "负面", "gd/t3": "正面", "zx/t4": "两面"}
    authors = {source.id: source.author for source in load_sources(settings.sources_path)}
    company = _tencent(conn)
    for _source, external_id, _day, body in DOCS:
        reply = json.dumps(
            {"腾讯": {"judgment": JUDGMENTS[external_id], "mechanism": "广告库存和定价",
                      "stance": stances[external_id], "quote": body[:20]}},
            ensure_ascii=False,
        )
        monkeypatch.setattr(views_mod, "chat", lambda _s, _m, reply=reply, **_k: (reply, "grok-test"))
        row = _row(conn, external_id)
        views_mod.extract_article(conn, settings, row, authors[row["source_id"]], [company])
    return company


def test_theses_views_home_and_same_period(conn, settings, monkeypatch):
    _store_all(conn, settings)
    company = _views(conn, settings, monkeypatch)
    ids = {external_id: _row(conn, external_id)["id"] for _s, external_id, _d, _b in DOCS}
    reply = json.dumps(
        {"theses": [
            {"title": "视频号广告库存", "mechanism": "加载率还能抬，出价会更高",
             "sources": [{"id": f"v{ids[name]}", "side": side} for name, side in (
                 ("mp/t1", "support"), ("gd/t3", "support"), ("cf/t2", "oppose"), ("zx/t4", "support"))]},
            {"title": "游戏版号恢复", "mechanism": "新游戏排期很满",
             "sources": [{"id": f"v{ids['zx/t4']}", "side": "support"}]},
        ]},
        ensure_ascii=False,
    )
    monkeypatch.setattr(theses_mod, "chat", lambda _s, _m, **_k: (reply, "grok-test"))
    sources_by_id = {source.id: source for source in enabled_sources(load_sources(settings.sources_path))}
    # 只有一篇的「游戏版号」论点丢掉；游戏那篇也不该被塞进广告库存。
    assert theses_mod.build(conn, settings, company, sources_by_id) == 1
    assert not theses_mod.needs_build(conn, company["id"], sources_by_id, settings)
    with TestClient(create_app(settings)) as client:
        # 概览：各位作者怎么看在最前，再是主要论点，理由不用点开；只有一篇的论点不出现。
        page = client.get(f"/companies/{company['id']}").text
        block = page.split('id="theses"', 1)[1].split("</section>", 1)[0]
        assert "视频号广告库存" in block and "加载率还能抬" in block.split("<details", 1)[0]
        assert "游戏版号恢复" not in block
        assert page.index("各位作者怎么看") < page.index('id="theses"') < page.index('id="sources"')
        # 最上面的目录列着论点的标题，点了跳到那一条。
        listed = page.split('class="co-map"', 1)[1].split("</nav>", 1)[0]
        assert '<a href="#thesis-1">视频号<span class="nobr">广告库存</span></a>' in listed and 'id="thesis-1"' in block
        # 论点点开的出处写文章标题，不写编号；链到只看这条论点的判断。
        assert f'href="/companies/{company["id"]}?tab=views&amp;thesis=t1"' in page
        only = client.get(f"/companies/{company['id']}", params={"tab": "views", "thesis": "t1"}).text
        section = only.split('id="views"', 1)[1]
        assert "mp/t1 的判断" in section and "cf/t2 的判断" in section and "zx/t4 的判断" not in section
        assert "只看论点「视频号广告库存」下的判断" in section
        query = urlencode({"tab": "views", "thesis": "t1", "author": "方伟"})
        author_link = f"/companies/{company['id']}?{query}"
        assert f'href="{escape(author_link)}"' in section
        author_section = client.get(author_link).text.split('id="views"', 1)[1]
        assert "只看论点「视频号广告库存」下的判断" in author_section
        assert JUDGMENTS["mp/t1"] in author_section and JUDGMENTS["zx/t4"] not in author_section
        clear_url = f"/companies/{company['id']}?{urlencode({'tab': 'views', 'author': '方伟'})}"
        assert f'href="{escape(clear_url)}">看全部</a>' in author_section
        restored = client.get(clear_url).text.split('id="views"', 1)[1]
        assert JUDGMENTS["zx/t4"] in restored and JUDGMENTS["cf/t2"] not in restored
        # 改版前论点的链接是 ?views=t1，照样能开。
        legacy = client.get(f"/companies/{company['id']}", params={"views": "t1"}).text
        assert "只看论点「视频号广告库存」下的判断" in legacy and "zx/t4 的判断" not in legacy.split('id="views"', 1)[1]
        # 判断一页不筛时仍能看到没进论点的那篇。
        everything = client.get(f"/companies/{company['id']}", params={"tab": "views"}).text
        assert "zx/t4 的判断" in everything.split('id="views"', 1)[1]
        # 首页最近观点：按观点时间排，不写「持仓近况」。
        home = client.get("/").text
        assert "最近观点" in home and "持仓近况" not in home
        assert "holdings-row" in home and "近 30 天" in home and "zx/t4 的判断" in home
        assert home.find("最近观点") < home.find('class="feed"')
        # 文章页：同期别的作者怎么看，不列自己。
        article = client.get(f"/articles/{ids['mp/t1']}").text
        assert "同期别人怎么看" in article and "cf/t2 的判断" in article and "mp/t1 的判断" not in article
        # JSON 和 MCP。
        data = client.get(f"/api/v1/companies/{company['id']}/views", params={"views": "t1"}).json()
        assert data["theses"][0]["title"] == "视频号广告库存" and data["total"] == 3
        assert data["theses"][0]["against"]["count"] == 1 and data["theses"][0]["for"]["count"] == 2
        assert client.get(f"/api/v1/companies/{company['id']}/views", params={"views": "x"}).status_code == 400
        call = client.post(
            "/api/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                  "params": {"name": "get_company_views", "arguments": {"id": company["id"]}}},
        ).json()
        assert call["result"]["structuredContent"]["theses"][0]["title"] == "视频号广告库存"


def test_missing_thesis_does_not_silently_return_other_judgments(conn, settings, monkeypatch):
    _store_all(conn, settings)
    company = _views(conn, settings, monkeypatch)
    page_url = f"/companies/{company['id']}"
    api_url = f"/api/v1{page_url}/views"
    with TestClient(create_app(settings)) as client:
        available = client.get(api_url, params={"author": "方伟"}).json()
        assert available["theses"] == [] and available["total"] == 2
        for key in ("t99", "t0", "x"):
            response = client.get(api_url, params={"views": key, "author": "方伟", "limit": 1})
            assert response.status_code == 400
            result = client.post("/api/mcp", json={
                "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"name": "get_company_views", "arguments": {
                    "id": company["id"], "views": key, "author": "方伟", "limit": 1,
                }},
            }).json()["result"]
            assert result["isError"] and response.json()["error"]["message"] in result["content"][0]["text"]
        filters = {"author": "方伟", "stance": "positive"}
        clear_url = f"{page_url}?{urlencode({'tab': 'views', **filters})}"
        for key_name in ("thesis", "views"):
            page = client.get(page_url, params={key_name: "t99", **filters}).text
            section = page.split('id="views"', 1)[1]
            assert "这个论点当前不可用" in section
            assert JUDGMENTS["mp/t1"] in section and JUDGMENTS["zx/t4"] not in section
            assert f'href="{escape(clear_url)}">清除论点筛选</a>' in section
        clear = client.get(clear_url).text
        assert JUDGMENTS["mp/t1"] in clear and "这个论点当前不可用" not in clear


def test_one_bad_company_does_not_stop_the_theses_batch(conn, settings, monkeypatch):
    """一家的结果写不进库（NUL 字符），记下这一家，后面的照做；余额用完就整批停，不一家家问下去。"""
    names = ["苹果", "腾讯", "美团"]
    found = conn.execute("SELECT id, name_zh FROM companies WHERE name_zh = ANY(%s)", (names,)).fetchall()
    chosen = sorted(found, key=lambda row: names.index(row["name_zh"]))
    asked = []

    def build(base, _settings, company, _sources, _usage):
        asked.append(company["name_zh"])
        if company["name_zh"] == "苹果":
            base.execute("SELECT %s::text::jsonb", ('"\\u0000"',))
        return 3

    monkeypatch.setattr(theses_mod.Settings, "from_env", classmethod(lambda _cls: settings))
    monkeypatch.setattr(theses_mod, "ensure_oauth", lambda _settings: None)
    monkeypatch.setattr(theses_mod, "companies_with_views", lambda _conn, _ids: chosen)
    monkeypatch.setattr(theses_mod, "build", build)
    assert theses_mod.main(["--force"]) == 0
    assert asked == names
    noted = conn.execute("SELECT item_id, failures FROM llm_failures WHERE kind = 'theses'").fetchall()
    assert [(row["item_id"], row["failures"]) for row in noted] == [(chosen[0]["id"], 1)]

    def broke(_conn, _settings, company, _sources, _usage):
        asked.append(company["name_zh"])
        raise llm_mod.LLMError("deepseek 接口返回 402：Insufficient Balance")

    asked.clear()
    monkeypatch.setattr(theses_mod, "build", broke)
    assert theses_mod.main(["--force"]) == 2 and asked == names[:1]


def test_blank_views_skip_theses_and_refresh_blank_requeues(conn, settings):
    """判断或态度为空白的观点不进论点；删掉之后才会重新排队。"""
    _store_all(conn, settings)
    tencent = _tencent(conn)
    articles = [_row(conn, external_id) for _source, external_id, _day, _body in DOCS]
    blanks = articles[:2]
    conn.execute(
        """
        INSERT INTO company_views (article_id, company_id, content_hash, prompt_version, judgment, stance)
        VALUES (%s, %s, %s, %s, '   ', ''), (%s, %s, %s, %s, '', '')
        """,
        (
            blanks[0]["id"], tencent["id"], blanks[0]["content_hash"], views_mod.PROMPT_VERSION,
            blanks[1]["id"], tencent["id"], blanks[1]["content_hash"], views_mod.PROMPT_VERSION,
        ),
    )
    conn.commit()
    sources = {source.id: source for source in enabled_sources(load_sources(settings.sources_path))}
    assert theses_mod.views_for(conn, tencent["id"], sources, settings) == []
    source_ids = list(sources)
    pending = [row["id"] for row in views_mod.pending_articles(conn, [tencent["id"]], source_ids, 20)]
    assert blanks[0]["id"] not in pending and blanks[1]["id"] not in pending
    assert views_mod.delete_blank_views(conn, [tencent["id"]]) == 2
    pending = [row["id"] for row in views_mod.pending_articles(conn, [tencent["id"]], source_ids, 20)]
    assert blanks[0]["id"] in pending and blanks[1]["id"] in pending


def test_long_articles_feed_the_ending_and_the_company_paragraphs(conn, settings, monkeypatch):
    sources = {source.id: source for source in load_sources(settings.sources_path)}
    sections = [f"## 第 {index} 节\n\n" + f"第 {index} 节讲的是行业格局的变化，" * 60 for index in range(1, 90)]
    body = "\n\n".join(sections) + "\n\n## 结论\n\n结论：腾讯的广告还有空间，这是全文最后的判断。"
    doc = ParsedDoc(external_id="mp/long", title="长文", published_at=datetime(2026, 9, 1, tzinfo=SHANGHAI),
                    body_md=body, raw_meta={}, image_refs=[])
    store_documents(conn, source=sources["fangwei-mp"], docs=[doc], data_dir=settings.data_dir,
                    archive_files=1, images_in_archive=0, errors=[])
    row = _row(conn, "mp/long")
    assert len(row["body_text"]) > digest_mod.BODY_LIMIT
    seen = []

    def capture(_settings, messages, **_kwargs):
        seen.append(messages[1]["content"])
        return '{"summary": "导读", "points": ["一"], "tags": ["腾讯"]}', "grok-test"

    monkeypatch.setattr(digest_mod, "chat", capture)
    digest_mod.digest_article(conn, settings, row, "方伟")
    assert "全文最后的判断" in seen[0] and "（长文" in seen[0] and len(seen[0]) < digest_mod.BODY_LIMIT + 2000
    saved = conn.execute("SELECT head_only FROM article_digests WHERE article_id = %s", (row["id"],)).fetchone()
    assert saved["head_only"] is False
    # 观点：只给提到这几家公司的段落加开头结尾。
    prompts = []
    monkeypatch.setattr(views_mod, "chat", lambda _s, messages, **_k: (prompts.append(messages[1]["content"]) or (
        '{"腾讯": {"judgment": "广告还有空间", "stance": "正面"}}', "grok-test")))
    views_mod.extract_article(conn, settings, row, "方伟", [_tencent(conn)])
    assert "全文最后的判断" in prompts[0] and len(prompts[0]) < VIEWS_LIMIT + 2000
    saved = conn.execute("SELECT reader FROM company_views WHERE article_id = %s", (row["id"],)).fetchone()
    assert saved["reader"] == views_mod.READER
    # 以前只读了开头的，标成 head_only，重新排队。
    conn.execute("UPDATE article_digests SET head_only = true WHERE article_id = %s", (row["id"],))
    conn.commit()
    pending = [item["id"] for item in digest_mod.pending_articles(conn, ["fangwei-mp"], 10)]
    assert row["id"] in pending
    # 失败记次数：冷却期里不再排队，成功后清掉。
    note_failure(conn, "digest", row["id"], "Grok 接口返回 503")
    assert row["id"] not in [item["id"] for item in digest_mod.pending_articles(conn, ["fangwei-mp"], 10)]
    clear_failure(conn, "digest", row["id"])
    conn.commit()
    assert row["id"] in [item["id"] for item in digest_mod.pending_articles(conn, ["fangwei-mp"], 10)]


def test_home_hides_ops_notices_but_status_still_writes(conn, settings):
    """运维失败仍写 data/status，供值班看；首页不再挂红条。"""
    from researchlib.health import notices as health_notices

    _store_all(conn, settings)
    with TestClient(create_app(settings)) as client:
        assert 'class="notice is-alert"' not in client.get("/").text
        write_status(settings.data_dir, "backup", False, "导出数据库失败（退出码 1）：连不上数据库")
        home = client.get("/").text
        assert 'class="notice is-alert"' not in home
        assert "备份失败" not in home
        found = health_notices(settings.data_dir, settings.display_timezone)
        assert any("备份失败" in text and "连不上数据库" in text for text in found)
        write_status(settings.data_dir, "backup", True, "7.5M，4 篇")
        assert 'class="notice is-alert"' not in client.get("/").text
        assert not any("备份失败" in text for text in health_notices(settings.data_dir, settings.display_timezone))


def test_quoted_chunk_lands_on_its_paragraph(conn, settings):
    _store_all(conn, settings)
    sources = {source.id: source for source in load_sources(settings.sources_path)}
    paragraphs = [f"第 {index} 段：" + "腾讯的广告和视频号。" * 30 for index in range(1, 9)]
    doc = ParsedDoc(external_id="mp/quote", title="引用", published_at=datetime(2026, 9, 2, tzinfo=SHANGHAI),
                    body_md="\n\n".join(paragraphs), raw_meta={}, image_refs=[])
    store_documents(conn, source=sources["fangwei-mp"], docs=[doc], data_dir=settings.data_dir,
                    archive_files=1, images_in_archive=0, errors=[])
    article_id = _row(conn, "mp/quote")["id"]
    with TestClient(create_app(settings)) as client:
        page = client.get(f"/articles/{article_id}", params={"chunk": 1}).text
        assert "is-quoted" in page and 'class="quoted"' not in page and "scrollIntoView" in page
        plain = client.get(f"/articles/{article_id}").text
        assert "is-quoted" not in plain and "scrollIntoView" not in plain


def test_opening_pages_never_starts_paid_work(conn, settings, monkeypatch):
    """网页不触发花钱的任务（11-14 删了摘要、判断、论点三条网页队列）。

    模型配好了，库里摘要、判断、论点都有欠的，把读者能开的页面和接口开一遍：
    不调模型，不起研究库自己的后台线程，三张表和失败记录一行不多。欠的只由命令行补。
    """
    _store_all(conn, settings)
    company = _views(conn, settings, monkeypatch)
    sources = {source.id: source for source in load_sources(settings.sources_path)}
    late = ParsedDoc(
        external_id="mp/t5",
        title="腾讯笔记 mp/t5",
        published_at=datetime(2026, 9, 25, 9, 0, tzinfo=SHANGHAI),
        body_md="腾讯的云业务开始赚钱了，腾讯的广告还在涨，腾讯的回购也没有停。",
        raw_meta={},
        image_refs=[],
    )
    store_documents(conn, source=sources["fangwei-mp"], docs=[late], data_dir=settings.data_dir,
                    archive_files=1, images_in_archive=0, errors=[])
    sources_by_id = {source.id: source for source in enabled_sources(sources.values())}
    article_ids = [row["id"] for row in conn.execute("SELECT id FROM articles ORDER BY id").fetchall()]
    late_id = _row(conn, "mp/t5")["id"]
    assert len(digest_mod.rows_needing_digest(conn, article_ids)) == len(article_ids)
    assert views_mod.count_pending(conn, company["id"], list(sources_by_id)) == 1
    assert theses_mod.needs_build(conn, company["id"], sources_by_id, settings)

    def counts():
        return conn.execute(
            """
            SELECT (SELECT count(*) FROM article_digests) AS digests,
                   (SELECT count(*) FROM company_views) AS views,
                   (SELECT count(*) FROM company_theses) AS theses,
                   (SELECT count(*) FROM llm_failures) AS failures
            """
        ).fetchone()

    before = counts()
    conn.commit()
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    live = replace(settings, llm_provider="deepseek")
    assert llm_configured(live)
    asked = []

    def refuse(*_args, **_kwargs):
        asked.append(True)
        raise AssertionError("打开网页不该调模型")

    for module in (digest_mod, views_mod, theses_mod, llm_mod, ask_mod):
        monkeypatch.setattr(module, "chat", refuse)
    # 没写成的一条：打开它、打开文章页都不会自己重写。
    answer_id = conn.execute(
        "INSERT INTO llm_answers(question, scope, answer, status, error) VALUES ('腾讯怎么样', %s, '', 'error', '断了')"
        " RETURNING id", (Jsonb({"article_id": late_id}),),
    ).fetchone()["id"]
    conn.commit()
    started = []
    real_start = threading.Thread.start

    def start(thread):
        target = getattr(thread, "_target", None)
        started.append((thread.name, getattr(target, "__module__", "") or ""))
        real_start(thread)

    pages = [
        "/",
        "/days/2026-09-25",
        "/authors/方伟",
        "/search",
        "/search?q=腾讯",
        "/search?q=腾讯&view=article",
        f"/articles/{late_id}",
        "/companies",
        f"/companies/{company['id']}",
        f"/companies/{company['id']}?tab=views",
        f"/companies/{company['id']}?tab=articles",
        f"/companies/{company['id']}?tab=filings",
        "/filings",
        "/api/v1/articles",
        f"/api/v1/articles/{late_id}",
        f"/api/v1/companies/{company['id']}",
        f"/api/v1/companies/{company['id']}/views",
        "/api/v1/days/2026-09-25",
        "/ask",
        "/ask/past",
        f"/ask/{answer_id}",
        f"/ask/{answer_id}/part",
        f"/ask/{answer_id}/note",
        f"/ask/{answer_id}/passages",
    ]
    with TestClient(create_app(live)) as client:
        # 以前三条队列在测试进程里只排队、不起线程。应用启动已经过了（启动时那两个维护线程按这个标记跳过），
        # 这里去掉标记，后面的请求照正式环境那样跑。
        monkeypatch.delenv("PYTEST_CURRENT_TEST")
        monkeypatch.setattr(threading.Thread, "start", start)
        for path in pages:
            assert client.get(path).status_code == 200, path
    assert asked == []
    assert [item for item in started if item[1].startswith("researchlib")] == []
    assert counts() == before
