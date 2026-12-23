"""按天那一页的「这一天讲了什么」：从按钮问，交给模型哪些原文，写好以后开头几句摆在这一页最上面。"""

from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from researchlib import ask as ask_module
from researchlib import ask_forms
from researchlib.ingest.model import ParsedDoc
from researchlib.ingest.store import store_documents
from researchlib.sources import load_sources
from researchlib.textutil import SHANGHAI
from researchlib.web import queries
from researchlib.web.app import create_app

DAY = "2024-10-19"
FORM = ask_forms.clean("day", {"day": DAY})
TITLE = "2024 年 10 月 19 日讲了什么"
ADS = "视频号的广告加载率还在提升，是腾讯新的广告库存。"


def _store(conn, settings, source_id, title, body, *, day=DAY):
    source = next(item for item in load_sources(settings.sources_path) if item.id == source_id)
    doc = ParsedDoc(
        external_id=title,
        title=title,
        published_at=datetime.fromisoformat(f"{day}T13:29:00").replace(tzinfo=SHANGHAI),
        body_md=body,
        raw_meta={"format": "markdown", "filename": f"{title}.md"},
        image_refs=[],
    )
    store_documents(
        conn, source=source, docs=[doc], data_dir=settings.data_dir, archive_files=1, images_in_archive=0, errors=[]
    )
    article_id = conn.execute("SELECT id FROM articles WHERE external_id = %s", (title,)).fetchone()["id"]
    conn.commit()
    return article_id


@pytest.fixture
def model(monkeypatch):
    """记下每次交给模型的话；不管哪一步都回同一句。"""
    calls = []

    def chat(_settings, messages, **_kwargs):
        calls.append(messages)
        return "王小明看好视频号的广告[1]。", "deepseek-test"

    monkeypatch.setattr(ask_module, "chat", chat)
    monkeypatch.setattr(ask_module, "llm_configured", lambda _settings: True)
    return calls


def _ask(client, **fields):
    posted = client.post("/ask", data={"form": "day", "slot_day": DAY, **fields}, follow_redirects=False)
    assert posted.status_code == 303, posted.text
    return posted.headers["location"].split("?")[0]


def test_the_day_is_asked_from_its_page_and_shown_at_the_top(conn, settings, model):
    _store(conn, settings, "fangwei-mp", "视频号的广告", ADS)
    with TestClient(create_app(settings)) as client:
        before = client.get(f"/days/{DAY}").text
        assert "问 AI：这一天讲了什么" in before and f'name="slot_day" value="{DAY}"' in before
        assert 'class="day-lead"' not in before and model == []

        written = _ask(client)
        page = client.get(f"/days/{DAY}").text
        assert "<p>王小明看好视频号的广告。</p>" in page and f'<a href="{written}">读整篇</a>' in page
        assert "问 AI" not in page and "写完以后" not in page
        # 只看方伟的那一页范围不一样，不拿这一篇，照旧给按钮，范围跟着带过去。
        only = client.get(f"/days/{DAY}", params={"author": "方伟"}).text
        assert 'class="day-lead"' not in only and 'name="author" value="方伟"' in only
        assert f"<b>{TITLE}</b>" in client.get("/ask").text
        # 同一天再问，打开写好的那篇，不再花钱。
        spent = len(model)
        assert _ask(client) == written and len(model) == spent

        # 写完以后又收进来一篇：那篇里没有它，说一声，可以连它一起重写。
        _store(conn, settings, "fangwei-zsxq", "补一条", "视频号的广告主多半是本地商家。\n")
        page = client.get(f"/days/{DAY}").text
        assert "写完以后又收进来 1 篇" in page and 'name="again" value="1"' in page and "连新的一起重写" in page
        again = _ask(client, again="1")
        page = client.get(f"/days/{DAY}").text
        assert again != written and f'<a href="{again}">读整篇</a>' in page and "写完以后" not in page


def test_the_model_reads_the_whole_day_and_what_was_said_before(conn, settings, model):
    whole = "\n\n".join(
        f"第 {n} 个月，视频号每一百条里放 {n} 条广告，广告主愿意多付钱，看完广告的人直接在小店里下单。"
        for n in range(1, 9)
    )
    _store(conn, settings, "fangwei-mp", "视频号的广告", f"{ADS}\n\n{whole}")
    _store(conn, settings, "company-filings", "当天的公告", "视频号的广告收入同比增长 21%。\n")
    _store(conn, settings, "fangwei-zsxq", "从前谈视频号", "视频号的广告加载率低，是腾讯不着急。\n", day="2024-03-02")
    _store(conn, settings, "chengfengpolang", "别人谈视频号", "视频号的广告加载率高了，用户会走。\n", day="2024-05-06")
    _store(conn, settings, "linwenfeng-feishu", "文库谈视频号", "视频号的广告库存要看用户时长。\n", day="2024-06-07")
    _store(conn, settings, "company-filings", "从前的公告", "视频号的广告收入同比增长 30%。\n", day="2024-08-14")
    _store(conn, settings, "fangwei-mp", "后来谈视频号", "视频号的广告加载率到顶了。\n", day="2024-11-20")
    with TestClient(create_app(settings)) as client:
        answer_id = int(_ask(client).rsplit("/", 1)[1])
    system, material = (message["content"] for message in model[0])
    assert "题目里的这一天，库里收了几篇文章" in system
    assert material.startswith(f"题目：{TITLE}\n")
    # 题目后面列的是这一天的几篇，和按天那一页一样。
    assert "这一天（2024-10-19）的文章，一共 1 篇：\n- 方伟《视频号的广告》\n" in material
    assert "第 1 个月" in material and "第 8 个月" in material
    # 更早的：同一位作者的、别人的、不进按天的文库；以后写的、公司财报都不要。
    for title in ("从前谈视频号", "别人谈视频号", "文库谈视频号"):
        assert f"《{title}》" in material, title
    for title in ("当天的公告", "从前的公告", "后来谈视频号"):
        assert title not in material, title
    scope = conn.execute("SELECT question, scope FROM llm_answers WHERE id = %s", (answer_id,)).fetchone()
    assert scope["question"] == TITLE and scope["scope"]["form"] == FORM


def test_a_day_without_articles_has_nothing_to_write(conn, settings, model):
    _store(conn, settings, "fangwei-mp", "视频号的广告", ADS)
    with TestClient(create_app(settings)) as client:
        page = client.get("/days/2024-10-20").text
        assert "这一天没有文章。" in page and "问 AI" not in page
        made = client.post("/api/v1/ask", json={"form": "day", "slots": {"day": "2024-10-20"}, "wait": True}).json()
        assert made["error"] == "这一天没有文章。" and made["id"] is None and model == []
        refused = client.post("/api/v1/ask", json={"form": "day", "slots": {"day": "昨天"}})
        assert refused.status_code == 400 and "日子要写成 2026-12-22 这样" in refused.text


def test_only_a_piece_on_the_same_day_and_range_is_shown(conn):
    def save(form=FORM, **extra):
        scope = {"form": form, "source_ids": ["fangwei-mp", "linwenfeng-feishu"], **extra}
        return conn.execute(
            "INSERT INTO llm_answers (question, scope, answer, status) VALUES ('一天', %s, '好', 'done') RETURNING id",
            (Jsonb(scope),),
        ).fetchone()["id"]

    def shown():
        row = queries.day_answer(conn, FORM, ["fangwei-mp"], None, ("linwenfeng-feishu",))
        return row and row["id"]

    save(ask_forms.clean("day", {"day": "2024-10-18"}))
    save(ask_forms.clean("free", {"question": TITLE}))
    assert shown() is None
    # 不分来源问的，范围里多一个不进按天的文库，也是这一天的那一篇。
    kept = save()
    save(source_ids=["fangwei-mp", "chengfengpolang"])
    save(source_ids=["linwenfeng-feishu"])
    save(company_id=5)
    save(tree_id=6)
    save(date_from=DAY, date_to=DAY)
    save(unlisted=True)
    assert shown() == kept


def test_a_piece_citing_an_article_that_was_hidden_later_is_not_shown(conn, settings, model):
    article_id = _store(conn, settings, "fangwei-mp", "视频号的广告", ADS)
    _store(conn, settings, "fangwei-zsxq", "补一条", "视频号的广告主多半是本地商家。\n")
    with TestClient(create_app(settings)) as client:
        _ask(client)
        assert 'class="day-lead"' in client.get(f"/days/{DAY}").text
        # 后来认出这篇是读者发的帖。
        conn.execute(
            "UPDATE articles SET raw_meta = raw_meta || '{\"poster_role\": \"guest\"}' WHERE id = %s", (article_id,)
        )
        conn.commit()
        page = client.get(f"/days/{DAY}").text
        assert "王小明看好视频号的广告" not in page and "问 AI：这一天讲了什么" in page
