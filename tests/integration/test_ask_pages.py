"""请 AI 读完的几页（POST /ask、/ask/{id}、/ask/past、/ask/{id}/passages）和还没搜时的搜索页。

真实数据库、合成资料、假模型。
"""

import html
import re
import threading
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from researchlib import ask as ask_module
from researchlib import ask_forms, ask_quotes, ask_wait
from researchlib.seed import load_sample
from researchlib.web import ask_home, search_pages
from researchlib.web.app import create_app

ANSWER = (
    "宁德时代的毛利率在回升[1]。\n\n## 产能\n\n库存在降[1]。\n\n## 价格\n\n还在跌[2]。\n\n"
    "## 需求\n\n储能涨得快[1]。\n\n## 接着问\n- 宁德时代的储能业务值多少钱\n- 讲懂比亚迪这门生意\n"
)


@pytest.fixture
def library(conn, settings, monkeypatch):
    monkeypatch.setenv("ALLOW_SAMPLE_SEED", "1")
    load_sample(conn, settings)
    return settings


@pytest.fixture
def model(monkeypatch):
    calls = []

    def chat(_settings, messages, **_kwargs):
        system = messages[0]["content"]
        # 扩词、没读过资料的读者、拿原文核对、改核不过的几句：都没有要说的。
        nothing = (ask_module.EXPAND_PROMPT, "你是一位认真做投资的读者", "你是核对员", ask_quotes.REPAIR)
        if system.startswith(nothing):
            return "{}", "synthetic"
        if system.startswith("你是编辑"):
            return ANSWER, "synthetic-model"
        calls.append(messages)
        return ANSWER, "synthetic-model"

    for module in (ask_module, ask_home, search_pages):
        monkeypatch.setattr(module, "llm_configured", lambda _settings: True)
    monkeypatch.setattr(ask_module, "chat", chat)
    return calls


def _fields(page, marker):
    """marker 后面第一个表单里的隐藏字段。"""
    form = page.split(marker, 1)[1].split("</form>", 1)[0]
    return {name: html.unescape(value) for name, value in re.findall(r'name="([^"]+)" value="([^"]*)"', form)}


def _count(conn):
    return conn.execute("SELECT count(*) AS n FROM llm_answers").fetchone()["n"]


def test_home_offers_a_box_and_five_sentences_to_fill_in(conn, library, model):
    with TestClient(create_app(library)) as client:
        page = client.get("/search").text
    assert '<textarea id="q" name="q"' in page and "想弄懂什么？" in page
    for form in ask_forms.PAGE_FORMS:
        assert f'<li id="f-{form}">' in page
    assert 'name="slot_company" value="泡泡玛特" list="ask-companies"' in page
    # 公司表里的都是候选，作者从来源里来。
    listed = page.split('<datalist id="ask-companies">', 1)[1].split("</datalist>", 1)[0]
    assert 'value="宁德时代"' in listed and 'value="腾讯"' in listed
    assert "<option selected>方伟</option>" in page and "<option>Ben Thompson</option>" in page
    assert "写好的都放在这里" in page and "看全部" not in page


def test_without_a_model_the_box_still_searches(conn, library, monkeypatch):
    monkeypatch.setattr(ask_home, "llm_configured", lambda _settings: False)
    with TestClient(create_app(library)) as client:
        page = client.get("/search").text
    assert '<textarea id="q" name="q"' in page and "这会儿问不了 AI，照样能搜原文" in page and "f-explain" not in page


def test_the_old_ask_address_leads_to_the_search_page(conn, library):
    """12-23 以前单独的问库首页：收藏的、别处贴着的链接都带着原来的问题和范围过来。"""
    with TestClient(create_app(library)) as client:
        for query in ("", "?q=%E5%BA%93%E5%AD%98&author=%E6%96%B9%E4%BC%9F", "?form=explain&slot_company=%E8%85%BE"):
            moved = client.get(f"/ask{query}", follow_redirects=False)
            assert (moved.status_code, moved.headers["location"]) == (303, f"/search{query}")


def test_minutes_left_are_guessed_from_whole_answers_only(conn, library):
    def written(form, seconds, depth="full", **more):
        read, write, check = seconds
        stats = {"llm": {"depth": depth}, "expand_s": 4, "retrieve_s": 5, "read_s": read, "write_s": write,
                 "check_s": check} | more
        conn.execute(
            "INSERT INTO llm_answers (question, scope, answer, citations, model, status, terms, stats)"
            " VALUES ('问', %s, '答', '[]', '', 'done', '[]', %s)",
            (Jsonb({"form": {"id": form, "slots": {}}}), Jsonb(stats)),
        )

    for extra in range(ask_wait.ENOUGH - 1):
        written("explain", (80 + extra, 150, 130))
    assert ask_wait.typical(conn, fast=False, form=True) == ask_wait.TYPICAL["full"]  # 写好的还不够多
    written("free", (90, 150, 130))
    # 试写的跳过了分批读，写在文章旁边的几秒就好：都不拿来估。
    for _ in range(20):
        written("explain", (None, 10, 10), trial={"reuse": 1})
        written("line", (None, 5, 0), depth="fast")
    assert ask_wait.typical(conn, fast=False, form=True) == {"find": 9.0, "read": 82.0, "write": 150.0, "check": 130.0}
    assert ask_wait.typical(conn, fast=True, form=True) == ask_wait.TYPICAL["fast"]


def test_a_link_can_bring_the_question_the_range_and_a_filled_sentence(conn, library, model):
    company = conn.execute("SELECT id FROM companies WHERE name_zh = '宁德时代'").fetchone()["id"]
    with TestClient(create_app(library)) as client:
        asked = client.get("/search", params={"q": "库存怎么样", "author": "方伟", "from": "2024-01-01"}).text
        about = client.get("/search", params={"company": str(company)}).text
        filled = client.get("/search", params={"form": "compare", "slot_a": "Meta", "slot_b": "<谷歌>"}).text
        missing = client.get("/search", params={"article": "999999"}).text
    assert ">库存怎么样</textarea>" in asked and '<option value="author:方伟" selected>' in asked
    assert '<option value="pick" selected>2024-01-01 以后</option>' in asked
    # 从公司页点过来：只在写到它的文章里找，几句问法里也先填上它。
    assert "只在写到宁德时代的文章里找" in about and f'name="company" value="{company}"' in about
    assert about.count('name="slot_company" value="宁德时代"') == 2 and 'name="slot_a" value="宁德时代"' in about
    assert 'name="slot_topic" value="宁德时代"' in about
    # 和谁比不替读者猜，空着；例子里的一家，另一家照例子。
    assert 'name="slot_b" value=""' in about and 'placeholder="另一家"' in about
    assert 'name="slot_a" value="Meta"' in filled and 'name="slot_b" value="&lt;谷歌&gt;"' in filled
    assert "一篇已经不在库里的文章" in missing


def test_typing_a_question_writes_once_and_opens_the_page(conn, library, model):
    with TestClient(create_app(library)) as client:
        # 搜出来的原文上面有一个按钮，按下去才交给 AI。
        sent = _fields(client.get("/search", params={"q": "宁德时代的毛利率怎么样"}).text, '<form class="offer"')
        assert sent["q"] == "宁德时代的毛利率怎么样" and sent["nonce"] and not model
        first = client.post("/ask", data=sent, follow_redirects=False)
        # 连点两下：还是那一条。换了问题才另写。
        twice = client.post("/ask", data=sent, follow_redirects=False)
        page = client.get(first.headers["location"]).text
        history = client.get("/search").text
    assert first.status_code == 303 and twice.headers["location"] == first.headers["location"]
    assert _count(conn) == 1 and len(model) == 1
    assert "<h1>宁德时代的毛利率怎么样</h1>" in page
    assert '<label class="q f" for="r1">宁德时代的毛利率在回升</label>' in page
    assert [title for title in ("产能", "价格", "需求") if f">{title}</a></li>" in page] == ["产能", "价格", "需求"]
    # 接着问：普通问题填进框里，正好是现成问法的填进那一句；都只是填好，不直接开写。
    assert 'href="/search?q=%E5%AE%81%E5%BE%B7' in page
    assert re.search(r'href="/search\?form=explain&amp;slot_company=[%\w]+#f-explain"', page)
    assert "<b>宁德时代的毛利率怎么样</b>" in history and "<span>宁德时代的毛利率在回升。</span>" in history
    scope = conn.execute("SELECT scope FROM llm_answers").fetchone()["scope"]
    assert scope["form"] == {"id": "free", "slots": {"question": "宁德时代的毛利率怎么样"}}


def test_buttons_that_stored_instructions_are_listed_by_what_they_ask(conn, library):
    for question in ask_forms.OLD_BUTTONS:
        conn.execute(
            "INSERT INTO llm_answers (question, scope, answer, status) VALUES (%s, %s, '结论：先讲这一句。', 'done')",
            (question, Jsonb({"preset": True})),
        )
    conn.commit()
    with TestClient(create_app(library)) as client:
        listed = client.get("/ask/past").text
        for told in ask_forms.OLD_BUTTONS.values():
            assert f"<b>{told}</b><span>先讲这一句。" in listed
        assert "每条带出处" not in listed and "结论：" not in listed


def test_an_old_one_that_failed_is_rewritten_the_new_way(conn, library, model):
    """12-23 以前登记的没记问法。没写成的点「重写」，照现在的写法写，题目也换成它问的事。"""
    asked, told = next((asked, told) for asked, told in ask_forms.OLD_BUTTONS.items() if "这家公司" in told)
    old = conn.execute(
        "INSERT INTO llm_answers (question, scope, answer, status, error) VALUES (%s, %s, '', 'error', '超时')"
        " RETURNING id",
        (asked, Jsonb({"preset": True, "source_ids": ["fangwei-mp"]})),
    ).fetchone()["id"]
    conn.commit()
    with TestClient(create_app(library)) as client:
        client.post(f"/ask/{old}/retry", follow_redirects=False)
        page = client.get(f"/ask/{old}").text
    row = conn.execute("SELECT question, scope, status FROM llm_answers").fetchone()
    assert (row["question"], row["status"]) == (told, "done")
    assert row["scope"]["form"] == {"id": "free", "slots": {"question": told}} and f"<h1>{told}</h1>" in page


def test_the_same_question_opens_what_was_written_before(conn, library, model):
    with TestClient(create_app(library)) as client:
        first = client.post("/ask", data={"q": "宁德时代的毛利率怎么样"}, follow_redirects=False).headers["location"]
        again = client.post("/ask", data={"q": "宁德时代的毛利率怎么样"}, follow_redirects=False).headers["location"]
        page = client.get(again).text
        assert again == f"{first}?again=1" and len(model) == 1
        assert "写的。</span>" in page and "再写一篇</button>" in page
        assert "再写一篇" not in client.get(first).text
        # 点「再写一篇」：同一个问题、同一个范围，另写一篇。
        fields = _fields(page, '<div class="again">')
        fresh = client.post("/ask", data=fields, follow_redirects=False).headers["location"]
        assert fresh != first and len(model) == 2 and "again" not in fresh
        # 只看方伟是另一个范围，不拿全库的那篇顶。
        client.post("/ask", data={"q": "宁德时代的毛利率怎么样", "author": "方伟"})
        assert len(model) == 3
        # 30 天以前写的不算。
        conn.execute("UPDATE llm_answers SET created_at = now() - interval '40 days'")
        conn.commit()
        client.post("/ask", data={"q": "宁德时代的毛利率怎么样"})
    assert len(model) == 4


def test_a_filled_sentence_is_written_its_own_way(conn, library, model):
    with TestClient(create_app(library)) as client:
        posted = client.post("/ask", data={"form": "explain", "slot_company": "宁德时代"}, follow_redirects=False)
        page = client.get(posted.headers["location"]).text
        # 在框里写成一样的一句，也按这种问法，还是同一篇。
        typed = client.post("/ask", data={"q": "讲懂宁德时代这门生意？"}, follow_redirects=False)
    assert '<h1>讲懂<span class="fill short">宁德时代</span>这门生意</h1>' in page
    assert typed.headers["location"] == f"{posted.headers['location']}?again=1" and _count(conn) == 1
    scope = conn.execute("SELECT scope FROM llm_answers").fetchone()["scope"]
    assert scope["form"] == {"id": "explain", "slots": {"company": "宁德时代"}}


@pytest.mark.parametrize(("data", "said"), [
    ({"form": "explain", "slot_company": " "}, "还没填公司"),
    ({"form": "compare", "slot_a": "Meta", "slot_b": "meta"}, "两家公司要不一样"),
    ({"form": "change", "slot_author": "王小明", "slot_company": "腾讯"}, "王小明"),
    ({"form": "没有这种", "slot_company": "腾讯"}, "没有这种问法"),
])
def test_a_wrongly_filled_sentence_says_so_and_keeps_what_was_typed(conn, library, model, data, said):
    with TestClient(create_app(library)) as client:
        answer = client.post("/ask", data=data)
    assert answer.status_code == 400 and said in html.unescape(answer.text)
    assert 'role="alert"' in answer.text and _count(conn) == 0 and not model
    if data.get("slot_a"):
        # 提示写在那一句下面，填的字还在。问法认不出来的写在最上面。
        row = answer.text.split('<li id="f-compare">', 1)[1].split("</li>", 1)[0]
        assert 'value="Meta"' in row and 'value="meta"' in row and "alert" in row


def test_an_empty_question_goes_back_with_its_range(conn, library, model):
    with TestClient(create_app(library)) as client:
        back = client.post("/ask", data={"q": "  ", "author": "方伟", "when": "2024-01-01.."}, follow_redirects=False)
        assert back.status_code == 303
        assert back.headers["location"] == "/search?author=%E6%96%B9%E4%BC%9F&from=2024-01-01"
        assert client.post("/ask", data={"q": "库存"}, headers={"Origin": "https://evil.example"}).status_code == 403
    assert _count(conn) == 0 and not model


def test_waiting_page_shows_the_steps_and_the_part_updates(conn, library, monkeypatch):
    release = threading.Event()
    started = threading.Event()

    def chat(_settings, messages, on_text=None, **_kwargs):
        if messages[0]["content"].startswith(ask_module.EXPAND_PROMPT):
            return "{}", "synthetic"
        if on_text:
            on_text("宁德时代的毛利率在回升[1]。\n\n## 产能\n\n库存在降[1「写到一")
            started.set()
            release.wait(10)
        return ANSWER, "synthetic-model"

    monkeypatch.setattr(ask_module, "PROGRESS_EVERY", 0)
    monkeypatch.setattr(ask_module, "llm_configured", lambda _settings: True)
    monkeypatch.setattr(ask_module, "chat", chat)
    monkeypatch.setattr(ask_module, "_inline", lambda: False)
    with TestClient(create_app(library)) as client:
        path = client.post("/ask", data={"q": "宁德时代的毛利率怎么样"}, follow_redirects=False).headers["location"]
        try:
            assert started.wait(10)
            page = client.get(path).text
            part = client.get(f"{path}/part")
            history = client.get("/search").text
        finally:
            release.set()
        for _ in range(100):
            done = client.get(f"{path}/part")
            if done.headers["X-Answer-Status"] != "running":
                break
            threading.Event().wait(0.05)
    assert "<title>正在写：宁德时代的毛利率怎么样" in page and "可以关掉这一页" in page
    assert "正在写</b>" in page and "找到了</b>" in page and "读完了</b>" in page
    assert part.headers["X-Answer-Status"] == "running" and part.headers["X-Answer-Stage"] == "writing"
    # 写出来的半截先看，没写完的标记不露出来；写完以前没有「接着问」和页脚。
    assert "库存在降" in part.text and "写到一" not in part.text and "<footer" not in part.text
    assert "<span>正在写</span>" in history
    assert done.headers["X-Answer-Status"] == "done" and 'class="steps"' not in done.text
    assert "接着问" in done.text and "synthetic-model" in done.text


def _choices(page, name):
    """某个下拉框里的几项：（值，写的字）。"""
    box = page.split(f'<select name="{name}"', 1)[1].split("</select>", 1)[0]
    return re.findall(r'<option value="([^"]*)"[^>]*>([^<]*)</option>', box)


def test_reader_picks_the_model_and_how_much_to_read(conn, library, model):
    """读多少、用哪个模型收在按钮下面，第一项是默认。选了什么记在那一次提问上，写完的页脚写着。"""
    with TestClient(create_app(replace(library, llm_provider="deepseek"))) as client:
        page = client.get("/search", params={"q": "宁德时代的库存"}).text
        assert [value for value, _label in _choices(page, "depth")] == ["full", "fast"]
        models = _choices(page, "llm")
        assert models[0][0] == "" and all(":" in value for value, _label in models[1:])
        assert ("deepseek:high", "DeepSeek，想得深") in models
        path = client.post(
            "/ask", data={"q": "宁德时代的库存", "depth": "fast", "llm": "deepseek:high"}, follow_redirects=False,
        ).headers["location"]
        stats = conn.execute("SELECT stats FROM llm_answers").fetchone()["stats"]
        assert stats["llm"] == {"provider": "deepseek", "effort": "high", "depth": "fast"}
        answer = client.get(path).text
        # 只读了一部分：页脚写着读了几段，给一个读完全部再写的按钮，问题、范围和模型照旧。
        assert "synthetic-model · 想得深</p>" in answer and "这一篇只读了最相关的 " in answer
        fields = _fields(answer, "这一篇只读了最相关的")
        assert (fields["q"], fields["depth"], fields["llm"]) == ("宁德时代的库存", "full", "deepseek:high")
        full = client.post("/ask", data=fields, follow_redirects=False).headers["location"]
        assert full != path and "只读了最相关的" not in client.get(full).text
        # 对不上的值按默认，不让整页报错。
        odd = client.post(
            "/ask", data={"q": "宁德时代的产能", "depth": "很深", "llm": "没有:这个"}, follow_redirects=False,
        )
    assert odd.status_code == 303 and len(model) == 3


def test_passages_page_splits_what_was_used_from_what_was_only_read(conn, library, model, monkeypatch):
    monkeypatch.setattr(ask_module, "chat", lambda *_args, **_kwargs: ("宁德时代的库存在降[1]。", "synthetic-model"))
    with TestClient(create_app(library)) as client:
        path = client.post("/ask", data={"q": "宁德时代的产能和库存"}, follow_redirects=False).headers["location"]
        page = client.get(path).text
        passages = client.get(f"{path}/passages")
        total = len(client.get(f"/api/v1/answers/{path.rsplit('/', 1)[1]}").json()["citations"])
        assert client.get("/ask/999999/passages").status_code == client.get("/ask/999999/part").status_code == 404
    assert total > 1 and f"用到的原文 {total} 段，出自 " in page
    assert "写进去的 1 段" in passages.text and f"读过，没写进去的 {total - 1} 段" in passages.text
    # 写进去的直接摆出来，只读过的点一下才展开。
    used, rest = passages.text.split("读过，没写进去的", 1)
    assert "<details>" not in used.split('<ol class="passages">', 1)[1] and rest.count("<details>") == total - 1
    assert passages.text.count('name="mark"') == total
    assert f'<a href="{path}">' in passages.text


def test_a_range_is_written_under_the_title_and_in_the_history(conn, library):
    article = conn.execute("SELECT id FROM articles WHERE external_id = 'sample:battery-note'").fetchone()["id"]
    company = conn.execute("SELECT id FROM companies WHERE name_zh = '宁德时代'").fetchone()["id"]
    everything = [row["id"] for row in conn.execute("SELECT id FROM sources").fetchall()]
    scopes = {
        "全库": {"source_ids": everything},
        "作者": {"source_ids": ["fangwei-mp", "fangwei-zsxq"], "date_from": "2024-01-01"},
        "一个来源": {"source_ids": ["fangwei-mp"]},
        "一篇": {"source_ids": everything, "article_id": article},
        "公司": {"source_ids": everything, "company_id": company, "date_from": "2024-01-01", "date_to": "2024-02-01"},
        "停用": {"source_ids": ["以前的来源"]},
        "没记": {},
    }
    for question, scope in scopes.items():
        conn.execute(
            "INSERT INTO llm_answers (question, scope, answer, status) VALUES (%s, %s, '答案。', 'done')",
            (question, Jsonb(scope)),
        )
    conn.commit()
    with TestClient(create_app(library)) as client:
        history = client.get("/ask/past").text
        said = {}
        for path, question, scope in re.findall(
            r'<a href="(/ask/\d+)"><time[^>]*>[^<]*</time><b>([^<]*)</b>(?:<small>([^<]*)</small>)?', history
        ):
            said[question] = scope
            under = re.search(r'<p class="scope">([^<]*)</p>', client.get(path).text)
            assert (under[1] if under else "") == scope, question
    title = said.pop("一篇")
    assert title.startswith("只看《") and title.endswith("》")
    assert said == {
        "全库": "", "没记": "", "作者": "只看方伟，2024-01-01 以后", "一个来源": "只看方伟公众号",
        "公司": "只看写到宁德时代的文章，2024-01-01 至 2024-02-01", "停用": "只看现在都停用了的来源",
    }


def test_an_unexpected_failure_is_told_plainly_and_kept_for_the_maintainers(conn, library, monkeypatch):
    def broken(*_args, **_kwargs):
        raise RuntimeError("synthetic /home/secret/path")

    monkeypatch.setattr(ask_module, "llm_configured", lambda _settings: True)
    monkeypatch.setattr(ask_module, "expand_terms", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(ask_module, "chat", broken)
    with TestClient(create_app(library)) as client:
        path = client.post("/ask", data={"q": "宁德时代的产能"}, follow_redirects=False).headers["location"]
        page = client.get(path).text
        row = conn.execute("SELECT status, error, stats FROM llm_answers").fetchone()
        monkeypatch.setattr(ask_module, "chat", lambda *_args, **_kwargs: ("写好了[1]。", "synthetic"))
        client.post(f"{path}/retry")
        after = conn.execute("SELECT status, stats FROM llm_answers").fetchone()
    assert row["status"] == "error" and row["error"] == "没写成，程序出了错。可以重写。"
    assert row["stats"]["failure"] == "RuntimeError: synthetic /home/secret/path"
    assert "可以重写。" in page and "/home/secret" not in page and "先看找到的原文" in page
    assert after["status"] == "done" and "failure" not in after["stats"]
