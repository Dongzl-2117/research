"""文章页上的提问：选中一句、读到一半问一句，回答写在那一句旁边。真实数据库、合成资料、假模型。"""

import html
import re
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from researchlib import ask as ask_module
from researchlib import ask_quotes
from researchlib.ingest.model import ParsedDoc
from researchlib.ingest.store import store_documents
from researchlib.sources import load_sources
from researchlib.web.app import create_app

LINE = "宁德时代的毛利率在回升，库存在降。"
AROUND = "电池的价格两年里跌了一半，宁德时代还在扩产。" * 8


@pytest.fixture
def model(monkeypatch):
    calls = []

    def chat(_settings, messages, **_kwargs):
        if messages[0]["content"] == ask_quotes.REPAIR:
            return "{}", "synthetic"
        calls.append(messages)
        return "库存降下来，厂里不用打折卖[1]。\n\n毛利率跟着回升[1「宁德时代的毛利率在回升，库存在降」]。", "synthetic"

    monkeypatch.setattr(ask_module, "llm_configured", lambda _settings: True)
    monkeypatch.setattr(ask_module, "chat", chat)
    return calls


def _store(conn, settings, source_id, day, *, title="电池厂的账", body=f"{AROUND}\n\n{LINE}\n\n{AROUND}"):
    source = next(item for item in load_sources(settings.sources_path) if item.id == source_id)
    name = f"note-{source_id}-{day}"
    store_documents(conn, source=source, docs=[ParsedDoc(
        external_id=name, title=title, body_md=body, raw_meta={}, image_refs=[],
        published_at=datetime(2026, 9, day, 9, 0, tzinfo=ZoneInfo("Asia/Shanghai")),
    )], data_dir=settings.data_dir, archive_files=1, images_in_archive=0, errors=[])
    return conn.execute("SELECT id FROM articles WHERE external_id = %s", (name,)).fetchone()["id"]


def _ask(client, article, form, slots, **more):
    body = {"form": form, "slots": slots, "article": article, "wait": True, **more}
    return client.post("/api/v1/ask", json=body).json()["id"]


def _asked(page):
    """边栏里「问过的」：编号 -> 那一条的几个 data 属性。脚本照着摆回那一句旁边。"""
    fields = "".join(rf' data-{name}="([^"]*)"' for name in ("id", "kind", "title", "line", "beside"))
    items = re.findall(f"<li{fields}>", page)
    return {int(number): tuple(html.unescape(value) for value in rest) for number, *rest in items}


def test_the_box_works_without_scripts_and_without_a_model(conn, settings, monkeypatch):
    monkeypatch.setattr(ask_module, "llm_configured", lambda _settings: False)
    article = _store(conn, settings, "fangwei-mp", 3)
    with TestClient(create_app(settings)) as client:
        page = client.get(f"/articles/{article}").text
        dock = page.split('<form class="dock', 1)[1].split("</form>", 1)[0]
        assert 'action="/ask" method="post"' in dock and f'name="article" value="{article}"' in dock
        found = client.post("/ask", data={"q": "宁德时代的毛利率", "article": str(article)})
    # 问不了模型：照样列出这一篇里找到的原文。
    assert found.status_code == 200 and "先看找到的原文" in found.text
    assert '<li class="said"' in found.text and "只在《电池厂的账》里找" in found.text


def test_answers_go_back_beside_the_sentence_they_were_asked_about(conn, settings, model):
    article = _store(conn, settings, "fangwei-mp", 3)
    with TestClient(create_app(settings)) as client:
        line = _ask(client, article, "line", {"line": LINE})
        here = _ask(client, article, "here", {"question": "为什么库存会降？", "beside": AROUND[:40]})
        whole = _ask(client, article, "here", {"question": "这篇讲的是什么道理？"})
        # 试写的不出现；同一个问题又问过，只留最后一次。
        hidden = _ask(client, article, "line", {"line": "电池的价格两年里跌了一半"}, unlisted=True)
        again = _ask(client, article, "line", {"line": LINE})
        page = client.get(f"/articles/{article}").text
        note = client.get(f"/ask/{again}/note")
        history = client.get("/ask/past").text
        home = client.get("/ask").text
        assert client.get("/ask/999999/note").status_code == 404
    asked = _asked(page)
    assert again != line and hidden not in asked
    assert asked == {
        again: ("line", "这句说的是什么", LINE, ""),
        here: ("here", "为什么库存会降？", "", AROUND[:40]),
        whole: ("here", "这篇讲的是什么道理？", "", ""),
    }
    # 没有脚本时每一条是一个链接，打开那一篇回答。
    assert f'<a href="/ask/{again}">这句说的是什么：{LINE}</a>' in page
    # 旁边那一条：只有正文，出处点开看原文，编号带上是哪一条，几条放在一页上不重名。
    assert note.headers["X-Answer-Status"] == "done" and "no-store" in note.headers["Cache-Control"]
    assert '<div class="txt">' in note.text and f'id="a{again}-' in note.text and "<h1" not in note.text
    assert 'role="status"' not in note.text and "再来一遍" not in note.text
    # 「问过的」整页里有它，点过去回到文章里那一句；问 AI 那一页的左栏只列在那里问的。
    assert f'href="/articles/{article}#a-{again}"' in history and "在《电池厂的账》里问的" in history
    assert "AI 读完的都放在这里" in home and f"#a-{again}" not in home


def test_a_note_says_what_it_is_waiting_for_and_offers_another_try(conn, settings, model):
    article = _store(conn, settings, "fangwei-mp", 3)
    with TestClient(create_app(settings)) as client:
        answer = _ask(client, article, "line", {"line": LINE})

        def note(status, *, error="", stage="writing"):
            conn.execute(
                "UPDATE llm_answers SET status = %s, error = %s, answer = '', stats = %s, updated_at = now()"
                " WHERE id = %s", (status, error, Jsonb({"progress": {"stage": stage}}), answer),
            )
            conn.commit()
            return client.get(f"/ask/{answer}/note")

        waiting = note("running")
        assert waiting.headers["X-Answer-Status"] == "running"
        assert '<p class="wait" role="status">正在写</p>' in waiting.text and 'class="txt"' not in waiting.text
        failed = note("error", error="问库没有写成，请再试一次。")
        assert failed.headers["X-Answer-Status"] == "error" and "问库没有写成，请再试一次。" in failed.text
        assert f'action="/ask/{answer}/retry"' in failed.text and "再来一遍" in failed.text
        # 没写成的不摆回文章页。
        assert answer not in _asked(client.get(f"/articles/{article}").text)


def test_whole_article_questions_are_offered_when_there_is_enough_to_read(conn, settings):
    alone = _store(conn, settings, "fangwei-mp", 1, title="宁德时代的账")
    with TestClient(create_app(settings)) as client:
        def rows(article):
            page = client.get(f"/articles/{article}").text
            box = page.split('<ul class="rows bare">', 1)[1].split("</ul>", 1)[0]
            return re.findall(r'<a href="([^"]+)"( data-ask="[^"]+")?><span>([^<]+)</span>', box)

        [(link, here, text)] = rows(alone)
        assert text == "这篇讲的是什么道理？" and here and f"article={alone}" in link
        # 同一位作者写过三篇、别的作者也写过：看法怎么变的、几位作者在争什么。
        for day, source, body in (
            (2, "fangwei-mp", "宁德时代去年在海外建了两座工厂，工人要从头教。"),
            (3, "fangwei-mp", "储能的订单排到了明年夏天，宁德时代正在挑客户。"),
            (4, "latepost", "车企想自己造电芯，宁德时代的老客户走了一家。"),
        ):
            _store(conn, settings, source, day, title=f"宁德时代第 {day} 篇", body=body * 9)
        # 几位作者都写过，不等于在争：公司页的论点里真有两个人看法不同的，才问他们在争什么。
        change = ["这篇讲的是什么道理？", "方伟对宁德时代的看法怎么变的"]
        assert [text for _link, _here, text in rows(alone)] == change
        company = conn.execute("SELECT id FROM companies WHERE name_zh = '宁德时代'").fetchone()["id"]
        first, second, other = (
            conn.execute("SELECT id FROM articles WHERE title = %s", (f"宁德时代第 {day} 篇",)).fetchone()["id"]
            for day in (2, 3, 4)
        )
        for article in (first, second, other):
            conn.execute(
                "INSERT INTO company_views (article_id, company_id, content_hash, prompt_version, judgment)"
                " SELECT id, %s, content_hash, 1, '电池' FROM articles WHERE id = %s", (company, article))
        conn.execute(
            "INSERT INTO company_theses (company_id, views_hash, prompt_version) VALUES (%s, '', 1)", (company,))

        def argue(disagreement):
            conn.execute("UPDATE company_theses SET theses = %s", (Jsonb([{"disagreement": disagreement}]),))
            conn.commit()
            return [text for _link, _here, text in rows(alone)]

        assert argue("") == change
        assert argue(f"v{first}认为海外能赚钱；v{second}认为不能") == change
        assert argue(f"v{first}认为客户走不了；v{other}认为走得了") == [*change, "关于宁德时代，几位作者在争什么"]
        more = rows(alone)
    # 点过去问 AI 那一页上那一句已经填好，看过再交；这一页自己不开写。
    assert all(link.startswith("/ask?form=") and not here for link, here, _text in more[1:])


def test_a_companys_own_papers_do_not_count_as_another_author(conn, settings):
    """只有一位作者写过这家公司、另外只有它自己的文件：没有「几位作者在争什么」可问。"""
    mine = [
        _store(conn, settings, "fangwei-mp", day, title=f"宁德时代第 {day} 篇", body=body * 9)
        for day, body in enumerate((
            "宁德时代把电池卖给车企，价格两年里跌了一半。", "海外的两座工厂要从头教工人，宁德时代派了三百个师傅。",
            "储能的订单排到了明年夏天，宁德时代正在挑客户。"), 1)
    ]
    paper = _store(conn, settings, "company-disclosures", 4, title="宁德时代投资者问答（2026年9月4日）")
    assert conn.execute(
        "SELECT depth FROM article_mentions WHERE article_id = %s", (paper,)).fetchone()["depth"] == "title"
    with TestClient(create_app(settings)) as client:
        page = client.get(f"/articles/{mine[0]}").text
    assert "方伟对宁德时代的看法怎么变的" in page and "几位作者在争什么" not in page
