"""搜索结果、AI 整理里，采访中受访的人说的话写他的名字，后面写明是谁的访谈。人和话都是编的。"""

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from researchlib import ask as ask_module
from researchlib import ask_forms, readable, rerank, speakers
from researchlib.ingest.model import ParsedDoc
from researchlib.ingest.store import store_documents
from researchlib.retrieval import retrieve
from researchlib.sources import load_sources
from researchlib.web.app import create_app
from researchlib.web.queries import Scope

KEEP = "续卡的人十个里有九个，因为省下来的钱比会员费多得多，所以我们宁可少赚货价，也不动会员的信任。"
ANSWER = "仓库开在城郊，租金便宜，货架直接放在地上，一个人能管一大片。" * 9
CHAT = f"""晚点：会员店为什么开在城郊？

王小明：{ANSWER}

{KEEP}{ANSWER}

晚点：商品为什么这么少？

王小明：品种少，每一样卖得多，跟供应商谈价钱就硬气。{ANSWER}

晚点：明年开几家？

王小明：三家。"""
ENGLISH = """**Welcome. What makes a membership store work?**

**MN:** It starts with trust.

Nine out of ten members renew because what they save is far more than the fee, so we would rather earn less on goods.

**And the assortment?**

**MN:** Fewer items, more volume.

**Last one. How many stores next year?**

**MN:** Three."""
CHINESE = [
    "<strong>欢迎。会员店靠什么做起来？</strong>", "<strong>MN：</strong> 从信任开始。",
    "十个会员里有九个会续卡，因为他们省下来的钱远远多过会费，所以我们宁可在货价上少赚。",
    "<strong>品种呢？</strong>", "<strong>MN：</strong> 品种少，单品量大。",
    "<strong>最后一个问题，明年开几家店？</strong>", "<strong>MN：</strong> 三家。",
]


@pytest.fixture
def interviews(conn, settings) -> tuple[int, int]:
    """晚点登的一篇，Stratechery 登的一篇（摆的是译文）。"""
    sources = {source.id: source for source in load_sources(settings.sources_path)}
    doc = ParsedDoc(
        external_id="shop-talk", title="对话王小明：会员店怎么做下去", body_md=CHAT, raw_meta={}, image_refs=[],
        published_at=datetime(2026, 5, 3, 9, tzinfo=ZoneInfo("Asia/Shanghai")))
    store_documents(conn, source=sources["latepost"], docs=[doc], data_dir=settings.data_dir, archive_files=1,
                    images_in_archive=0, errors=[])
    ours = conn.execute("SELECT id FROM articles WHERE external_id = 'shop-talk'").fetchone()["id"]
    theirs = conn.execute(
        "INSERT INTO articles (source_id, external_id, content_hash, title, published_at, body_md, body_text)"
        " VALUES ('stratechery', 'nelson', 'nelson', 'An Interview with Mary Nelson About Membership Stores',"
        " '2026-03-01 12:00+08', %s, %s) RETURNING id", (ENGLISH, ENGLISH)).fetchone()["id"]
    source_blocks = [f"<p>{part.replace('**MN:**', '<strong>MN:</strong>')}</p>" for part in ENGLISH.split("\n\n")]
    segments = [{"source": one, "target": f"<p>{two}</p>"} for one, two in zip(source_blocks, CHINESE, strict=True)]
    conn.execute(
        "INSERT INTO article_translations (article_id, content_hash, body_html, body_text, complete, provenance)"
        " VALUES (%s, 'nelson', '', '', true, %s)", (theirs, Jsonb({"segments": segments})))
    conn.execute("INSERT INTO article_chunks (article_id, ord, body, lang) VALUES (%s, 10000, %s, 'zh')",
                 (theirs, CHINESE[2]))
    conn.commit()
    return ours, theirs


def _who(page: str, article: int) -> str:
    [item] = [part for part in page.split('<li class="said"')[1:] if f'href="/articles/{article}?' in part]
    return item.split('<p class="who">', 1)[1].split("<time", 1)[0]


def test_search_names_whoever_is_speaking(conn, settings, interviews):
    ours, theirs = interviews
    with TestClient(create_app(settings)) as client:
        page = client.get("/search", params={"q": "续卡 省下来的钱"}).text
        asked = client.get("/search", params={"q": "商品 品种少"}).text
    # 摆出来的几句在他接着往下说的那一段里，那一段自己没标名字。
    assert _who(page, ours).startswith("<strong>王小明</strong><a ") and ">晚点LatePost 访谈</a>" in _who(page, ours)
    # 英文的摆译文，照回执找回原文那一段是谁说的；缩写换成全名。
    assert "<strong>Mary Nelson</strong>" in _who(page, theirs) and ">Ben Thompson 访谈</a>" in _who(page, theirs)
    # 提问也摆出来了的，两个人都写。
    assert _who(asked, ours).endswith(">晚点LatePost</a><span>访谈</span><strong>王小明</strong>")


def test_asked_what_the_author_thinks_the_guests_come_after(conn, settings, interviews):
    """「晚点怎么看……」要看的是晚点自己写的：受访的人说得再对题，也排在后面。只搜这件事的照旧。"""
    ours, _theirs = interviews
    sources = {source.id: source for source in load_sources(settings.sources_path)}
    own = ParsedDoc(
        external_id="shop-note", title="会员店的一天", raw_meta={}, image_refs=[],
        body_md="早上九点，城郊的会员店开门，门口排着队。有人头一次来，办卡的柜台前站了二十来个人，续卡走另一边。" * 3,
        published_at=datetime(2026, 5, 4, 9, tzinfo=ZoneInfo("Asia/Shanghai")))
    store_documents(conn, source=sources["latepost"], docs=[own], data_dir=settings.data_dir, archive_files=1,
                    images_in_archive=0, errors=[])
    conn.commit()
    written = conn.execute("SELECT id FROM articles WHERE external_id = 'shop-note'").fetchone()["id"]

    def order(query: str) -> list[int]:
        with TestClient(create_app(settings)) as client:
            page = client.get("/search", params={"q": query}).text
        return [int(part.split("?", 1)[0]) for part in page.split('<p class="from"><a href="/articles/')[1:]]

    assert order("续卡 省下来的钱 会员的信任")[0] == ours
    named = order("晚点怎么看续卡、省下来的钱、会员的信任")
    assert named.index(written) < named.index(ours)


def test_the_model_reads_who_is_speaking_when_someone_is_asked_about(conn, settings, interviews):
    """译文里只标着「MN：」，接着往下答的几段什么都没标：问到了人的，小模型读到的写着他的名字，按文章看也写。"""
    read: list[str] = []

    def scorer(_question, passages, _within=None):
        read.extend(passages)
        return lambda: [0.0] * len(passages)

    rerank.use_scorer(scorer)
    with TestClient(create_app(settings)) as client:
        for view in ("", "article"):
            read.clear()
            client.get("/search", params={"q": "段永平怎么看续卡和省下来的钱", "view": view})
            assert any(f"\nMary Nelson：{CHINESE[2][:20]}" in text for text in read), view
            assert any("\n王小明：" in text for text in read), view
        read.clear()
        client.get("/search", params={"q": "续卡 省下来的钱"})
        assert read and not any("Mary Nelson：" in text for text in read)


def test_an_interview_is_taken_apart_only_once(conn, settings, interviews):
    """小模型读之前要写是谁在说，排好了页面上再写一遍：先一起查好的，后面不再查。"""
    class Counted:
        asked = 0

        def execute(self, *args):
            self.asked += 1
            return conn.execute(*args)

    ours, theirs = interviews
    counted = Counted()
    voices = speakers.Voices(counted, load_sources(settings.sources_path))
    voices.load([ours, theirs, 0, None])
    before = counted.asked
    assert voices.of([(ours, [KEEP]), (theirs, [CHINESE[2]]), (0, [KEEP])]) == [
        ("王小明", True), ("Mary Nelson", True), ("", False)]
    voices.load([theirs, ours])
    assert counted.asked == before


def test_an_answer_names_them_too(conn, settings, interviews):
    ours, _theirs = interviews
    citation = {
        "n": 1, "article_id": ours, "ord": 0, "source_id": "latepost", "title": "对话王小明：会员店怎么做下去",
        "author": "晚点LatePost", "date": "2026-05-03", "heading": "", "text": KEEP, "cited": True,
        "url": f"/articles/{ours}?chunk=0"}
    arranged = {"lead": "省下来的比会费多，人就留下来[1]。",
                "groups": [{"title": "会员为什么续卡", "cuts": [{"n": 1, "text": KEEP, "key": KEEP[:12], "zh": ""}]}]}
    scope = {"form": ask_forms.clean("free", {"question": "会员为什么续卡"}), "source_ids": ["latepost"]}
    made = conn.execute(
        "INSERT INTO llm_answers (question, scope, answer, citations, model, status, stats)"
        " VALUES ('会员为什么续卡', %s, '编的', %s, 'synthetic', 'done', %s) RETURNING id",
        (Jsonb(scope), Jsonb([citation]), Jsonb({
            "version": ask_forms.VERSION, "arranged": arranged,
            "llm": {"provider": settings.llm_provider, "effort": "high"}})),
    ).fetchone()["id"]
    conn.commit()
    with TestClient(create_app(settings)) as client:
        page = client.get(f"/ask/{made}").text
    assert "<strong>王小明</strong><a href=" in _who(page, ours) and ">晚点LatePost 访谈</a>" in _who(page, ours)


def test_the_ai_and_outside_tools_are_told_who_is_speaking(conn, settings, interviews):
    """给模型读的资料题头写受访的人；接口和 MCP 照公司判断的写法，author 是说话的人，via 是登采访的作者。"""
    ours, theirs = interviews
    sources = load_sources(settings.sources_path)
    found = retrieve(conn, "续卡 省下来的钱", Scope(source_ids=["latepost", "stratechery"]), sources)
    items = {item["article_id"]: item for item in ask_module._passages(conn, found, sources, settings)}
    # 晚点那一篇短，整篇是一段，提问也在里面；译文那一段只有受访的人在说。
    assert (items[ours]["guest"], items[ours]["alone"]) == ("王小明", False)
    assert (items[theirs]["guest"], items[theirs]["alone"]) == ("Mary Nelson", True)
    told = ask_module._material(list(items.values()))
    assert "晚点LatePost 访谈 王小明 · " in told and "Mary Nelson（Ben Thompson 访谈） · " in told

    named = {ours: ("晚点LatePost、王小明", "晚点LatePost"), theirs: ("Mary Nelson", "Ben Thompson")}
    citations = [{**item, "cited": True} for item in items.values()]
    made = conn.execute(
        "INSERT INTO llm_answers (question, scope, answer, citations, model, status, stats)"
        " VALUES ('会员为什么续卡', '{}', '省下来的比会费多[1]。', %s, 'synthetic', 'done', '{}') RETURNING id",
        (Jsonb(citations),)).fetchone()["id"]
    conn.commit()
    with TestClient(create_app(settings)) as client:
        for level in ("chunk", "passage"):
            passages = client.get("/api/v1/search", params={"q": "续卡 省下来的钱", "level": level}).json()["passages"]
            assert {one["article_id"]: (one["author"], one["via"]) for one in passages} == named, level
        call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"name": "get_answer", "arguments": {"id": made}}}
        cited = client.post("/api/mcp", json=call).json()["result"]["structuredContent"]["citations"]
    assert {one["article_id"]: (one["author"], one["via"]) for one in cited} == named


def test_what_cannot_be_told_stays_with_the_author(conn, settings, interviews):
    """小标题、图片里的字、别的来源的文章、两个人都说过的一句：照旧写作者。"""
    ours, theirs = interviews
    sources = load_sources(settings.sources_path)
    shown = [(ours, ["图上写的一行字，正文里没有"]), (ours, ["三家"]), (theirs, [CHINESE[0].removeprefix("<strong>")]),
             (0, [KEEP]), (None, [KEEP])]
    assert speakers.told_by(conn, shown, sources) == [("", False)] * len(shown)
    assert speakers.told_by(conn, [(ours, [KEEP])], {}) == [("", False)]
    # 中间收着字的，几截分开认。
    both = readable.Shown((((KEEP[:20], ""), (KEEP[20:30], "rest"), (KEEP[30:], "key")),), 0, 10)
    assert speakers.told_by(conn, [(ours, both.pieces)], sources) == [("王小明", True)]
