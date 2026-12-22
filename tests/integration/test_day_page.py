"""日汇总页：没问过这一天的给「问 AI」按钮；从按钮问过以后，那条回答放在最上面。"""

from datetime import date, datetime

from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from researchlib import ask as ask_module
from researchlib.ask import PRESETS
from researchlib.ingest.model import ParsedDoc
from researchlib.ingest.store import store_documents
from researchlib.sources import load_sources
from researchlib.textutil import SHANGHAI
from researchlib.web import queries
from researchlib.web.app import create_app

DAY = "2024-10-19"


def _store(conn, settings, source_id, external_id, title, body):
    source = next(item for item in load_sources(settings.sources_path) if item.id == source_id)
    doc = ParsedDoc(
        external_id=external_id,
        title=title,
        published_at=datetime(2024, 10, 19, 13, 29, tzinfo=SHANGHAI),
        body_md=body,
        raw_meta={"format": "markdown", "filename": f"{external_id}.md"},
        image_refs=[],
    )
    store_documents(
        conn, source=source, docs=[doc], data_dir=settings.data_dir, archive_files=1, images_in_archive=0, errors=[]
    )


def test_day_page_shows_the_answer_asked_from_its_button(conn, settings, monkeypatch):
    _store(conn, settings, "fangwei-mp", "ads", "广告这篇", "腾讯的广告加载率还在提升，视频号是新的广告库存。\n")
    # 飞书文库不进按天，但问库页不分来源问的时候范围里有它。
    _store(conn, settings, "linwenfeng-feishu", "vault", "飞书库备忘录", "只在文库里出现的句子甲乙丙。\n")
    monkeypatch.setattr(ask_module, "chat", lambda _s, _messages, **_k: ("方伟看好腾讯的广告[1]。", "deepseek-test"))
    monkeypatch.setattr(ask_module, "llm_configured", lambda _settings: True)
    with TestClient(create_app(settings)) as client:
        day = client.get(f"/days/{DAY}").text
        assert f'href="/ask?preset=day&amp;from={DAY}&amp;to={DAY}"' in day
        assert "这一天的总结" not in day

        form = client.get("/ask", params={"preset": "day", "from": DAY, "to": DAY}).text
        assert PRESETS["day"] in form
        assert f'<option value="{DAY}..{DAY}" selected>{DAY}</option>' in form
        posted = client.post("/ask", data={"q": PRESETS["day"], "from": DAY, "to": DAY}, follow_redirects=False)
        assert posted.status_code == 303

        day = client.get(f"/days/{DAY}").text
        assert "这一天的主要判断" in day
        assert "方伟看好腾讯的广告" in day
        assert "preset=day" not in day
        # 只看方伟的那一页范围不一样，不拿不分作者问的回答，照旧给按钮。
        only = client.get(f"/days/{DAY}", params={"author": "方伟"}).text
        assert "方伟看好腾讯的广告" not in only
        assert f"preset=day&amp;from={DAY}&amp;to={DAY}&amp;author=" in only

        history = client.get("/ask").text
        assert f"<b>{DAY} 这一天的主要判断</b>" in history
        # 题目里已经有日期，不再写「只看 某天」；引用标记不留在开头那句里。
        assert "只看 2" not in history and "<span>方伟看好腾讯的广告。</span>" in history


def test_day_answer_matches_the_report_kind_and_scope_before_limiting(conn):
    scope = {"date_from": DAY, "date_to": DAY, "source_ids": ["fangwei-mp", "linwenfeng-feishu"]}

    def save(question, **extra):
        return conn.execute(
            "INSERT INTO llm_answers (question, scope, answer, status) VALUES (%s, %s, '摘要', 'done') RETURNING id",
            (question, Jsonb({**scope, **extra})),
        ).fetchone()["id"]

    def lookup():
        return queries.day_answer(
            conn, date.fromisoformat(DAY), ["fangwei-mp"], None, ("linwenfeng-feishu",), question=PRESETS["day"]
        )

    save("这天谁提及了汇率？")
    save(PRESETS["company"], preset=True)
    assert lookup() is None

    legacy = save(PRESETS["day"], preset=True)
    for n in range(31):
        save(f"专题问题 {n}")
    save(PRESETS["day"], source_ids=["fangwei-mp", "chengfengpolang"])
    save(PRESETS["day"], source_ids=["linwenfeng-feishu"])
    save(PRESETS["day"], company_id=5)
    save(PRESETS["day"], tree_id=6)
    save(PRESETS["day"], article_id=7)
    assert lookup()["id"] == legacy

    # 提示词以后换了，只要生成时记的是日报，仍能认出这个版本。
    marked = save("另一版日报提示词", preset_key="day")
    save(PRESETS["day"], preset_key="author")
    assert lookup()["id"] == marked


def test_daily_report_keeps_partial_coverage_and_unknown_citation_visible(conn, settings):
    _store(conn, settings, "fangwei-mp", "report", "广告收入", "广告收入增长了 12%。")
    article_id = conn.execute("SELECT id FROM articles WHERE external_id = 'report'").fetchone()["id"]
    scope = {"date_from": DAY, "date_to": DAY, "source_ids": ["fangwei-mp"], "preset_key": "day"}
    citation = {
        "n": 1, "article_id": article_id, "cited": True, "title": "广告收入", "text": "广告收入增长了 12%。",
        "url": f"/articles/{article_id}", "author": "方伟", "date": DAY,
    }
    answer_id = conn.execute(
        "INSERT INTO llm_answers (question, scope, answer, citations, stats, status)"
        " VALUES (%s, %s, %s, %s, %s, 'done') RETURNING id",
        (PRESETS["day"], Jsonb(scope), "广告收入增长了 12%[1]。另一业务增长了 89%[99]。",
         Jsonb([citation]), Jsonb({"batches": 3, "failed_batches": [2]})),
    ).fetchone()["id"]
    conn.commit()
    with TestClient(create_app(settings)) as client:
        day = client.get(f"/days/{DAY}", params={"source": "fangwei-mp"}).text
        detail = client.get(f"/ask/{answer_id}").text
        assert "第 2 批未读到" in day and "需要回原文核对" in day
        assert 'href="#c-1"' in day and 'id="c-1"' in day
        assert "[99]" in day and 'href="#c-99"' not in day
        assert f'href="/ask/{answer_id}#answer-checks"' in day
        # 回答页：编的编号不留在正文里，那一句列在「和原文没对上」；没读到的那批给「重写」。
        assert 'id="answer-checks"' in detail and "有 1 句和原文没对上" in detail
        assert "另一业务增长了 89%。" in detail and "引用了不存在的出处" in detail and "[99]" not in detail
        assert "有一部分原文这次没读到" in detail and f'href="/articles/{article_id}"' in detail

        conn.execute(
            "UPDATE llm_answers SET answer = %s, stats = '{}' WHERE id = %s", ("广告收入增长了 12%[1]。", answer_id)
        )
        conn.commit()
        day = client.get(f"/days/{DAY}", params={"source": "fangwei-mp"}).text
        assert 'href="#c-1"' in day
        assert "批未读到" not in day and "#answer-checks" not in day
