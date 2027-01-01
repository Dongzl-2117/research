"""问 AI 的几页（/ask、/ask/{id}、/ask/past、/ask/{id}/passages）。

真实数据库、合成资料、假模型。
"""

import html
import re
import threading
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

import arranging
from researchlib import ask as ask_module
from researchlib import ask_forms, ask_wait
from researchlib.seed import load_sample
from researchlib.web import ask_home, ask_pages, search_pages
from researchlib.web.app import create_app

# 12-23 下午以前写成的一篇。
ARTICLE = (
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
    for module in (ask_home, ask_pages, search_pages):
        monkeypatch.setattr(module, "llm_configured", lambda _settings: True)
    return arranging.use(monkeypatch, lead="宁德时代的库存在降")


def _arranged_times(model) -> int:
    """真的请模型排了几次。"""
    return model.steps().count("arrange")


def _fields(page, marker):
    """marker 后面第一个表单里的隐藏字段。"""
    form = page.split(marker, 1)[1].split("</form>", 1)[0]
    return {name: html.unescape(value) for name, value in re.findall(r'name="([^"]+)" value="([^"]*)"', form)}


def _count(conn):
    return conn.execute("SELECT count(*) AS n FROM llm_answers").fetchone()["n"]


def test_home_offers_a_box_and_five_sentences_to_fill_in(conn, library, model):
    with TestClient(create_app(library)) as client:
        page = client.get("/ask").text
        search = client.get("/search").text
    assert '<textarea id="q" name="q"' in page and "想弄懂什么？" in page
    for form in ask_forms.PAGE_FORMS:
        assert f'<fieldset id="f-{form}"' in page and f'<a href="/ask?form={form}" data-kind="{form}">' in page
    assert 'name="slot_company" value="泡泡玛特" list="ask-companies"' in page
    # 公司表里的都是候选，作者从来源里来。
    listed = page.split('<datalist id="ask-companies">', 1)[1].split("</datalist>", 1)[0]
    assert 'value="宁德时代"' in listed and 'value="腾讯"' in listed
    assert "<option selected>方伟</option>" in page and "<option>Ben Thompson</option>" in page
    # 搜索页上只有搜索。
    assert '<textarea id="q" name="q"' in search and "想弄懂什么" not in search and "slot_" not in search


def test_without_a_model_the_box_still_searches(conn, library, monkeypatch):
    monkeypatch.setattr(ask_home, "llm_configured", lambda _settings: False)
    with TestClient(create_app(library)) as client:
        page = client.get("/ask").text
        search = client.get("/search").text
    assert "这会儿问不了 AI，照样能" in page and "f-explain" not in page and '<form class="ask-box"' not in page
    assert '<textarea id="q" name="q"' in search


def test_two_pages_lead_to_each_other(conn, library, model):
    """01-01 起搜索和问 AI 分成两页，问题和范围跟着走；12-23 到那时贴出去的 /search?form=… 转到问 AI。"""
    with TestClient(create_app(library)) as client:
        found = client.get("/search", params={"q": "库存", "author": "方伟"}).text
        asking = client.get("/ask", params={"q": "库存", "author": "方伟"}).text
        filled = "form=explain&slot_company=%E8%85%BE"
        moved = client.get(f"/search?{filled}", follow_redirects=False)
        opened = client.get(f"/ask?{filled}").text
    carried = "?q=%E5%BA%93%E5%AD%98&amp;author=%E6%96%B9%E4%BC%9F"
    assert f'<a href="/ask{carried}">拿这句去问 AI</a>' in found and "AI 读完" not in found
    assert f'<a href="/search{carried}">搜索</a>' in asking and ">库存</textarea>" in asking
    assert (moved.status_code, moved.headers["location"]) == (303, f"/ask?{filled}")
    # 填好的那一句露着，别的几句和自己写的那一栏收着、不交。
    assert '<fieldset id="f-explain" data-form="explain"><legend' in opened
    assert '<fieldset data-form="" hidden disabled>' in opened and opened.count(" hidden disabled>") == 5


def test_the_left_column_lists_what_was_asked_by_day(conn, library, model):
    with TestClient(create_app(library)) as client:
        empty = client.get("/ask").text
        first = client.post("/ask", data={"q": "宁德时代的毛利率怎么样"}, follow_redirects=False).headers["location"]
        client.post("/ask", data={"q": "宁德时代的库存"}, follow_redirects=False)
        conn.execute("UPDATE llm_answers SET created_at = '2024-03-05 04:00+00' WHERE id = %s",
                     (int(first.rpartition("/")[2]),))
        conn.commit()
        page = client.get(first).text
    assert "AI 读完的都放在这里" in empty and "看全部" not in empty
    side = page.split('<aside class="split-side past-side"', 1)[1].split("</aside>", 1)[0]
    assert re.findall(r"<h2>([^<]+)</h2>", side) == ["今天", "2024 年 3 月 5 日"]
    assert f'href="{first}" title="宁德时代的毛利率怎么样" aria-current="true"' in side
    assert side.count("aria-current") == 1


def test_minutes_left_are_guessed_from_whole_readings_only(conn, library):
    def done(form, seconds, depth="full", **more):
        read, write, check = seconds
        stats = {"llm": {"depth": depth}, "expand_s": 4, "retrieve_s": 5, "read_s": read, "write_s": write,
                 "check_s": check, "version": ask_forms.ARRANGED} | more
        conn.execute(
            "INSERT INTO llm_answers (question, scope, answer, citations, model, status, terms, stats)"
            " VALUES ('问', %s, '答', '[]', '', 'done', '[]', %s)",
            (Jsonb({"form": {"id": form, "slots": {}}}), Jsonb(stats)),
        )

    for extra in range(ask_wait.ENOUGH - 1):
        done("explain", (80 + extra, 150, 60))
    assert ask_wait.typical(conn, fast=False) == ask_wait.TYPICAL["full"]  # 读完的还不够多
    done("free", (90, 150, 60))
    # 以前写成文章的久得多，试写的跳过了分批读，写在文章旁边的几秒就好：都不拿来估。
    for _ in range(20):
        done("explain", (300, 400, 300), version=ask_forms.ARRANGED - 1)
        done("explain", (None, 10, 10), trial={"reuse": 1})
        done("line", (None, 5, 0))
    assert ask_wait.typical(conn, fast=False) == {"find": 9.0, "read": 82.0, "write": 150.0, "check": 60.0}
    assert ask_wait.typical(conn, fast=True) == ask_wait.TYPICAL["fast"]


def test_a_link_can_bring_the_question_the_range_and_a_filled_sentence(conn, library, model):
    company = conn.execute("SELECT id FROM companies WHERE name_zh = '宁德时代'").fetchone()["id"]
    with TestClient(create_app(library)) as client:
        asked = client.get("/ask", params={"q": "库存怎么样", "author": "方伟", "from": "2024-01-01"}).text
        about = client.get("/ask", params={"company": str(company)}).text
        filled = client.get("/ask", params={"form": "compare", "slot_a": "Meta", "slot_b": "<谷歌>"}).text
        missing = client.get("/search", params={"article": "999999"}).text
    assert ">库存怎么样</textarea>" in asked and '<option value="author:方伟" selected>' in asked
    assert '<option value="2024-01-01.." selected>2024-01-01 以后</option>' in asked
    # 从公司页点过来：只在写到它的文章里找，几句问法里也先填上它。
    assert "只在写到宁德时代的文章里找" in about and f'name="company" value="{company}"' in about
    assert about.count('name="slot_company" value="宁德时代"') == 2 and 'name="slot_a" value="宁德时代"' in about
    assert 'name="slot_topic" value="宁德时代"' in about
    # 和谁比不替读者猜，空着；例子里的一家，另一家照例子。
    assert 'name="slot_b" value=""' in about and 'placeholder="另一家"' in about
    assert 'name="slot_a" value="Meta"' in filled and 'name="slot_b" value="&lt;谷歌&gt;"' in filled
    assert "一篇已经不在库里的文章" in missing


def test_a_question_is_read_once_and_opens_its_page(conn, library, model):
    with TestClient(create_app(library)) as client:
        # 打开页面不调模型，按了「问」才交。
        opened = client.get("/ask", params={"q": "宁德时代的毛利率怎么样"}).text
        sent = {"q": "宁德时代的毛利率怎么样", "nonce": _fields(opened, '<form class="ask-box"')["nonce"]}
        assert f">{sent['q']}</textarea>" in opened and sent["nonce"] and model.calls == []
        first = client.post("/ask", data=sent, follow_redirects=False)
        # 连点两下：还是那一条。换了问题才另读。
        twice = client.post("/ask", data=sent, follow_redirects=False)
        page = client.get(first.headers["location"]).text
        found = client.get("/search", params={"q": "宁德时代的毛利率怎么样"}).text
        history = client.get("/ask/past").text
    assert first.status_code == 303 and twice.headers["location"] == first.headers["location"]
    assert _count(conn) == 1 and _arranged_times(model) == 1
    stats = conn.execute("SELECT stats FROM llm_answers").fetchone()["stats"]
    # 开头那句标的小数字连到下面那一段，下面摆的是原文。
    lead = page.split('<p class="lead">', 1)[1].split("</p>", 1)[0]
    assert lead.startswith("宁德时代的库存在降<a ") and 'href="#p-1"' in lead and 'id="p-1"' in page
    [group] = stats["arranged"]["groups"]
    assert f'<h2 id="g-1">{group["title"]}</h2>' in page
    for cut in group["cuts"]:
        assert cut["text"].split("\n")[0] in page
    # 再搜这一句，还是只摆原文，多一个链接到读过的那一次。
    assert f'<a href="{first.headers["location"]}">看 AI 整理过的</a>' in found
    assert "宁德时代的库存在降</p>" not in found and '<ol class="founds">' in found
    assert "<b>宁德时代的毛利率怎么样</b>" in history and "<span>宁德时代的库存在降。</span>" in history
    scope = conn.execute("SELECT scope FROM llm_answers").fetchone()["scope"]
    assert scope["form"] == {"id": "free", "slots": {"question": "宁德时代的毛利率怎么样"}}


def test_picks_from_an_earlier_version_stay_linked_until_read_again(conn, library, model):
    """说明改了一版，以前读完的不从搜索页上消失；再整理一遍，换成新的那一条。"""
    asked = {"q": "宁德时代的毛利率怎么样"}
    with TestClient(create_app(library)) as client:
        before = client.post("/ask", data=asked, follow_redirects=False).headers["location"]
        conn.execute("UPDATE llm_answers SET stats = stats || %s", (Jsonb({"version": ask_forms.ARRANGED}),))
        conn.commit()
        assert f'<a href="{before}">看 AI 整理过的' in client.get("/search", params=asked).text
        again = _fields(client.get(before).text, '<footer class="made-foot">')
        after = client.post("/ask", data=again, follow_redirects=False).headers["location"]
        assert after != before and f'<a href="{after}">看 AI 整理过的' in client.get("/search", params=asked).text
        # 新的那条还在读，照样连过去。
        conn.execute("UPDATE llm_answers SET status = 'running' WHERE id = %s", (int(after.rpartition("/")[2]),))
        conn.commit()
        assert f'<a href="{after}">AI 正在读这一句' in client.get("/search", params=asked).text


def test_not_taken_says_why_and_keeps_the_question(conn, library, model):
    """没交成的（一段都没找到、句子没填对），原因写在框上面，打的字还在框里，不登记。"""
    with TestClient(create_app(library)) as client:
        absent = {"q": "这件事库里没有人写过xyzzy", "from": "2020-01-01", "to": "2020-01-02"}
        nothing = client.post("/ask", data=absent)
    assert nothing.status_code == 200 and "没有找到相关的原文" in nothing.text and 'role="alert"' in nothing.text
    assert f">{absent['q']}</textarea>" in nothing.text and _count(conn) == 0


def test_a_long_answer_from_before_still_opens_and_can_be_swapped(conn, library, model):
    """12-23 下午以前写成文章的照原来的样子排，可以换成挑出来的原文。"""
    question = "宁德时代的毛利率怎么样"
    citations = [
        {"n": n, "article_id": row["id"], "ord": 0, "source_id": row["source_id"], "title": row["title"],
         "author": "方伟", "date": "2024-05-01", "heading": "", "text": row["body_text"][:200], "cited": True,
         "url": f"/articles/{row['id']}"}
        for n, row in enumerate(conn.execute(
            "SELECT id, source_id, title, body_text FROM articles ORDER BY id LIMIT 2").fetchall(), start=1)
    ]
    scope = {"form": ask_forms.clean("free", {"question": question}),
             "source_ids": [row["id"] for row in conn.execute("SELECT id FROM sources").fetchall()]}
    old = conn.execute(
        "INSERT INTO llm_answers (question, scope, answer, citations, model, status, stats)"
        " VALUES (%s, %s, %s, %s, 'synthetic', 'done', %s) RETURNING id",
        (question, Jsonb(scope), ARTICLE, Jsonb(citations),
         Jsonb({"version": ask_forms.ARRANGED - 1, "llm": {"provider": library.llm_provider, "effort": "high"}})),
    ).fetchone()["id"]
    conn.commit()
    with TestClient(create_app(library)) as client:
        page = client.get(f"/ask/{old}").text
        sources_page = client.get(f"/ask/{old}/passages").text
        # 在搜索页再搜一遍，不拿这一篇顶。
        found = client.get("/search", params={"q": question}).text
        swapped = client.post("/ask", data=_fields(page, '<div class="again">'), follow_redirects=False)
        fresh = client.get(swapped.headers["location"]).text
    assert f"<h1>{question}</h1>" in page and "AI 写的一篇长文" in page and "换成挑出来的原文" in page
    assert '<label class="q f" for="r1">宁德时代的毛利率在回升</label>' in page
    assert [title for title in ("产能", "价格", "需求") if f">{title}</a></li>" in page] == ["产能", "价格", "需求"]
    # 接着问：普通问题填进框里，正好是现成问法的填进那一句；都只是填好，不直接开写。
    assert 'href="/ask?q=%E5%AE%81%E5%BE%B7' in page
    assert re.search(r'href="/ask\?form=explain&amp;slot_company=[%\w]+"', page)
    assert "写进去的 2 段" in sources_page
    assert "拿这句去问 AI" in found and f"/ask/{old}" not in found
    assert swapped.headers["location"] != f"/ask/{old}" and 'id="made"' in fresh and _arranged_times(model) == 1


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


def test_an_old_one_that_failed_is_read_the_new_way(conn, library, model):
    """12-23 以前登记的没记问法。没写成的点「再来一遍」，照现在的做法来，题目也换成它问的事。"""
    asked, told = next((asked, told) for asked, told in ask_forms.OLD_BUTTONS.items() if "这家公司" in told)
    old = conn.execute(
        "INSERT INTO llm_answers (question, scope, answer, status, error) VALUES (%s, %s, '', 'error', '超时')"
        " RETURNING id",
        (asked, Jsonb({"preset": True, "source_ids": ["fangwei-mp"]})),
    ).fetchone()["id"]
    conn.commit()
    with TestClient(create_app(library)) as client:
        before = client.get(f"/ask/{old}").text
        client.post(f"/ask/{old}/retry", follow_redirects=False)
        page = client.get(f"/ask/{old}").text
    assert "超时" in before and "再来一遍</button>" in before
    row = conn.execute("SELECT question, scope, status FROM llm_answers").fetchone()
    assert (row["question"], row["status"]) == (told, "done")
    assert row["scope"]["form"] == {"id": "free", "slots": {"question": told}} and f"{told}</h1>" in page


def test_the_same_question_opens_what_was_read_before(conn, library, model):
    question = {"q": "宁德时代的毛利率怎么样"}
    with TestClient(create_app(library)) as client:
        first = client.post("/ask", data=question, follow_redirects=False).headers["location"]
        again = client.post("/ask", data=question, follow_redirects=False).headers["location"]
        page = client.get(again).text
        assert again == first and _arranged_times(model) == 1
        # 点「再整理一遍」：同一个问题、同一个范围，另读一次。
        assert "再整理一遍</button>" in page
        fields = _fields(page.split('<footer class="made-foot">', 1)[1], '<form action="/ask" method="post">')
        fresh = client.post("/ask", data=fields, follow_redirects=False).headers["location"]
        assert fresh != first and _arranged_times(model) == 2
        # 只看方伟是另一个范围，不拿全库的那次顶。
        client.post("/ask", data={**question, "author": "方伟"})
        assert _arranged_times(model) == 3
        # 30 天以前读的不算。
        conn.execute("UPDATE llm_answers SET created_at = now() - interval '40 days'")
        conn.commit()
        client.post("/ask", data=question)
    assert _arranged_times(model) == 4


def test_a_filled_sentence_is_read_its_own_way(conn, library, model):
    with TestClient(create_app(library)) as client:
        posted = client.post("/ask", data={"form": "explain", "slot_company": "宁德时代"}, follow_redirects=False)
        page = client.get(posted.headers["location"]).text
        # 在框里写成一样的一句，也按这种问法，还是同一条。
        typed = client.post("/ask", data={"q": "讲懂宁德时代这门生意？"}, follow_redirects=False)
    assert "讲懂宁德时代这门生意</h1>" in page
    assert typed.headers["location"] == posted.headers["location"] and _count(conn) == 1
    scope = conn.execute("SELECT scope FROM llm_answers").fetchone()["scope"]
    assert scope["form"] == {"id": "explain", "slots": {"company": "宁德时代"}}
    assert model.system("arrange") == ask_forms.arrange_prompt(scope["form"])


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
    assert 'role="alert"' in answer.text and _count(conn) == 0 and model.calls == []
    if data.get("slot_a"):
        # 那一句还开着，填的字还在。
        row = answer.text.split('<fieldset id="f-compare" data-form="compare"><', 1)[1].split("</fieldset>", 1)[0]
        assert 'value="Meta"' in row and 'value="meta"' in row


def test_an_empty_question_goes_back_with_its_range(conn, library, model):
    with TestClient(create_app(library)) as client:
        back = client.post("/ask", data={"q": "  ", "author": "方伟", "when": "2024-01-01.."}, follow_redirects=False)
        assert back.status_code == 303
        assert back.headers["location"] == "/ask?author=%E6%96%B9%E4%BC%9F&from=2024-01-01"
        assert client.post("/ask", data={"q": "库存"}, headers={"Origin": "https://evil.example"}).status_code == 403
    assert _count(conn) == 0 and model.calls == []


def test_while_it_reads_the_passages_found_are_there_to_read(conn, library, monkeypatch, model):
    """还在读的时候，/ask/{id} 上面是进度，下面先摆搜到的原文；搜索页上只有一个链接。"""
    release, started = threading.Event(), threading.Event()
    arrange = model.arrange

    def held(text):
        started.set()
        release.wait(10)
        return arrange(text)

    model.arrange = held
    monkeypatch.setattr(ask_module, "_inline", lambda: False)
    with TestClient(create_app(library)) as client:
        path = client.post("/ask", data={"q": "宁德时代的毛利率怎么样"}, follow_redirects=False).headers["location"]
        try:
            assert started.wait(10)
            page = client.get(path).text
            part = client.get(f"{path}/part")
            searched = client.get("/search", params={"q": "宁德时代的毛利率怎么样"}).text
            history = client.get("/ask/past").text
        finally:
            release.set()
        for _ in range(100):
            done = client.get(f"{path}/part")
            if done.headers["X-Answer-Status"] != "running":
                break
            threading.Event().wait(0.05)
    assert "正在挑讲得最透的几段" in page and "可以关掉这一页" in page and '<ol class="founds">' in page
    assert f'<a href="{path}">AI 正在读这一句</a>' in searched and "可以关掉这一页" not in searched
    assert part.headers["X-Answer-Status"] == "running" and part.text.lstrip().startswith("<section")
    assert "<span>正在读</span>" in history
    assert done.headers["X-Answer-Status"] == "done" and "可以关掉这一页" not in done.text
    assert "宁德时代的库存在降" in done.text


def _choices(page, name):
    """某个下拉框里的几项：（值，写的字）。"""
    box = page.split(f'<select name="{name}"', 1)[1].split("</select>", 1)[0]
    return re.findall(r'<option value="([^"]*)"[^>]*>([^<]*)</option>', box)


def test_reader_picks_the_model_and_how_much_to_read(conn, library, model):
    """读多少、用哪个模型在框的下边，第一项是默认。选了什么记在那一次提问上，读完的页脚写着。"""
    with TestClient(create_app(replace(library, llm_provider="deepseek"))) as client:
        page = client.get("/ask", params={"q": "宁德时代的库存"}).text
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
        # 只读了一部分：页脚写着读了几段，给一个读完全部再整理的按钮，问题、范围和模型照旧。
        assert f"{arranging.NAME} · 想得深</p>" in answer and "这一次只读了最相关的 " in answer
        fields = _fields(answer, "这一次只读了最相关的")
        assert (fields["q"], fields["depth"], fields["llm"]) == ("宁德时代的库存", "full", "deepseek:high")
        full = client.post("/ask", data=fields, follow_redirects=False).headers["location"]
        assert full != path and "只读了最相关的" not in client.get(full).text
        # 对不上的值按默认，不让整页报错。
        odd = client.post(
            "/ask", data={"q": "宁德时代的产能", "depth": "很深", "llm": "没有:这个"}, follow_redirects=False,
        )
    assert odd.status_code == 303 and _arranged_times(model) == 3


def test_passages_page_splits_what_was_picked_from_what_was_only_read(conn, library, model):
    model.arrange = arranging.page(("库存", [{"n": 1, "from": 1, "to": 2}]), lead="宁德时代的库存在降[1]。")
    with TestClient(create_app(library)) as client:
        path = client.post("/ask", data={"q": "宁德时代的产能和库存"}, follow_redirects=False).headers["location"]
        page = client.get(path).text
        passages = client.get(f"{path}/passages")
        total = len(client.get(f"/api/v1/answers/{path.rsplit('/', 1)[1]}").json()["citations"])
        assert client.get("/ask/999999/passages").status_code == client.get("/ask/999999/part").status_code == 404
    assert total > 1 and f"读了 {total} 段，出自 " in page
    assert "挑出来的 1 段" in passages.text and f"读过，没挑的 {total - 1} 段" in passages.text
    # 挑出来的直接摆出来，只读过的点一下才展开。
    used, rest = passages.text.split("读过，没挑的", 1)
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


def test_an_unexpected_failure_is_told_plainly_and_kept_for_the_maintainers(conn, library, model):
    arrange, model.arrange = model.arrange, RuntimeError("synthetic /home/secret/path")
    with TestClient(create_app(library)) as client:
        path = client.post("/ask", data={"q": "宁德时代的产能"}, follow_redirects=False).headers["location"]
        page = client.get(path).text
        row = conn.execute("SELECT status, error, stats FROM llm_answers").fetchone()
        model.arrange = arrange
        client.post(f"{path}/retry")
        after = conn.execute("SELECT status, stats FROM llm_answers").fetchone()
    assert row["status"] == "error" and row["error"] == "程序出了错，没做成。可以再来一遍。"
    assert row["stats"]["failure"] == "RuntimeError: synthetic /home/secret/path"
    # 原因在最上面，下面照样是搜到的原文。
    assert "可以再来一遍。" in page and "/home/secret" not in page and '<ol class="founds">' in page
    assert after["status"] == "done" and "failure" not in after["stats"]
