"""问库标为不相关的原文在资料更新后仍按当时的出处核对。"""

import re

from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from researchlib import ask as ask_module
from researchlib import ask_forms
from researchlib.chunks import moved_links, replace_chunks
from researchlib.feedback import citation_hash, replay
from researchlib.migrate import MIGRATIONS, split_sql
from researchlib.seed import load_sample
from researchlib.sources import enabled_sources, load_sources
from researchlib.web.app import create_app


def test_replay_follows_marked_passage_across_rechunk(conn, settings, monkeypatch):
    monkeypatch.setenv("ALLOW_SAMPLE_SEED", "1")
    load_sample(conn, settings)
    monkeypatch.setattr(ask_module, "chat", lambda *a, **kw: ("库存见原文[1]。", "fixture"))
    monkeypatch.setattr(ask_module, "llm_configured", lambda _: True)
    article = conn.execute("SELECT id, title FROM articles WHERE external_id='sample:battery-note'").fetchone()
    sources = enabled_sources(load_sources(settings.sources_path))
    title = article["title"]
    article_id = article["id"]
    evidence = "宁德时代的库存正在下降。"
    replacement = "宁德时代的库存正在上升。"

    def update(text):
        conn.execute("UPDATE articles SET body_md = %s WHERE id = %s", (text, article_id))
        replace_chunks(conn, article_id, title, text)
        conn.commit()

    update(f"## 库存\n\n{evidence}")
    with TestClient(create_app(settings)) as client:
        posted = client.post("/ask", data={"q": "库存", "source": "fangwei-mp"}, follow_redirects=False)
        page = posted.headers["location"]
        passages = client.get(f"{page}/passages").text
        assert page.startswith("/ask/") and "正在下降。" in passages
        marks = re.findall(r'name="mark" value="([^"]+)"', passages)
        mark = next(value for value in marks if value.startswith(f"{article_id}:"))
        assert "已标不相关" in client.post(f"{page}/feedback", data={"mark": mark}).text
        article, chunk, _digest, n = mark.split(":")
        stale = client.post(f"{page}/feedback", data={"mark": f"{article}:{chunk}:{'0' * 32}:{n}"})
        assert "回答的出处已更新" in stale.text and "已标不相关" in stale.text
    assert replay(conn, settings, sources)[0]["irrelevant_still"] == 1

    # 原块号还是 0，库存结论已经反过来。
    update(f"## 库存\n\n{replacement}")
    changed = replay(conn, settings, sources)[0]
    assert changed["irrelevant_still"] == 0
    assert changed["irrelevant_unavailable"] == 1

    # 删掉回答仍能回放。原文换到了块号 1，前面的块仍然是另一份证据。
    conn.execute("DELETE FROM llm_answers")
    conn.commit()
    update(f"## 扩产\n\n下一份备忘记录产能。\n\n## 库存\n\n{evidence}")
    moved = replay(conn, settings, sources)[0]
    assert moved["irrelevant_still"] == 1 and moved["irrelevant_unavailable"] == 0


def test_old_feedback_only_recovers_from_a_contemporaneous_answer(conn, settings, monkeypatch):
    monkeypatch.setenv("ALLOW_SAMPLE_SEED", "1")
    load_sample(conn, settings)
    chunk = conn.execute("SELECT article_id, ord, heading, body FROM article_chunks LIMIT 1").fetchone()
    citation = {
        "article_id": chunk["article_id"], "ord": chunk["ord"], "text": chunk["body"], "heading": chunk["heading"]
    }
    for later in (False, True):
        answer = conn.execute(
            "INSERT INTO llm_answers (question, answer, citations) VALUES ('库存', '', %s) RETURNING id",
            (Jsonb([citation]),),
        ).fetchone()
        conn.execute(
            """INSERT INTO answer_feedback (answer_id, question, article_id, chunk_ord, label)
               VALUES (%s, '库存', %s, %s, 'irrelevant')""",
            (answer["id"], chunk["article_id"], chunk["ord"]),
        )
        if later:
            conn.execute("UPDATE llm_answers SET updated_at = now() + interval '1 day' WHERE id = %s", (answer["id"],))
    for statement in split_sql((MIGRATIONS / "041_answer_feedback_passage.sql").read_text()):
        conn.execute(statement)
    labels = conn.execute("SELECT passage_hash FROM answer_feedback ORDER BY id").fetchall()
    assert [label["passage_hash"] for label in labels] == [citation_hash(citation), None]


def test_links_of_a_saved_answer_follow_the_passage_across_rechunk(conn, settings, monkeypatch):
    """回答里存的是当时的块号。文章重切以后还照着它跳，标出来的就是别的段落；财报换一版转换程序就全部重切一遍。"""
    monkeypatch.setenv("ALLOW_SAMPLE_SEED", "1")
    load_sample(conn, settings)
    article = conn.execute("SELECT id, title FROM articles WHERE external_id='sample:battery-note'").fetchone()
    stock = "宁德时代的库存正在下降，经销商手里的货从三个月降到一个月，接下来要看新车卖得怎么样。"
    price = "电芯还在跌，磷酸铁锂每瓦时四毛五，比年初低了一成，三元每瓦时六毛，比年初低了两成。"

    def write(text):
        conn.execute("UPDATE articles SET body_md = %s WHERE id = %s", (text, article["id"]))
        replace_chunks(conn, article["id"], article["title"], text)
        conn.commit()

    write(f"## 库存\n\n{stock}\n\n## 价格\n\n{price}")
    cited = [
        {"n": n, "article_id": article["id"], "ord": row["ord"], "text": row["body"], "heading": row["heading"],
         "url": f"/articles/{article['id']}?chunk={row['ord']}", "title": article["title"], "source_id": "fangwei-mp",
         "source": "方伟公众号", "author": "方伟", "date": "2024-05-01", "lang": row["lang"], "cited": True}
        for n, row in enumerate(conn.execute(
            "SELECT ord, body, heading, lang FROM article_chunks WHERE article_id = %s ORDER BY ord", (article["id"],)
        ), start=1)
    ]
    assert [item["ord"] for item in cited] == [0, 1]
    answer = conn.execute(
        "INSERT INTO llm_answers (question, scope, answer, citations, model, status)"
        " VALUES ('库存', '{}', '库存在降[1]，价格也在跌[2]。', %s, '', 'done') RETURNING id",
        (Jsonb(cited),),
    ).fetchone()["id"]
    conn.commit()

    def links():
        with TestClient(create_app(settings)) as client:
            urls = [item["url"] for item in client.get(f"/api/v1/answers/{answer}").json()["citations"]]
            page = client.get(f"/ask/{answer}/passages").text
            assert all(f'<h3><a href="{url}">' in page for url in urls)
            return urls, [client.get(url).text for url in urls]

    assert links()[0] == [item["url"] for item in cited]
    # 前面多出一节，价格那段也添了字：两段都往后挪，块号 1 上现在是库存那一段。
    write(f"## 扩产\n\n下一份备忘记录产能。\n\n## 库存\n\n{stock}\n\n## 价格\n\n不含税价：{price}")
    urls, pages = links()
    assert urls == [f"/articles/{article['id']}?chunk={ord_}" for ord_ in (1, 2)]
    marked = [re.findall(r'<p[^>]*is-quoted.*?</p>', page) for page in pages]
    assert [len(blocks) for blocks in marked] == [1, 1]
    assert "经销商手里的货" in marked[0][0] and "每瓦时四毛五" in marked[1][0]
    # 那一段从文章里拿掉了：没有可跟的，留着原来的地址。
    write("## 扩产\n\n下一份备忘记录产能。")
    assert links()[0] == [item["url"] for item in cited]


def test_a_sentence_picked_from_the_block_beside_opens_where_it_stands(conn, settings, monkeypatch):
    """一条资料前后各带着一两块，摆在页面上的几句常常在带的那一块里：点标题到写着这几句的地方，不停在中间那一块。"""
    monkeypatch.setenv("ALLOW_SAMPLE_SEED", "1")
    load_sample(conn, settings)
    article = conn.execute("SELECT id, title FROM articles WHERE external_id='sample:battery-note'").fetchone()
    stock = "宁德时代的库存正在下降，经销商手里的货从三个月降到一个月，接下来要看新车卖得怎么样。"
    price = "电芯还在跌，磷酸铁锂每瓦时四毛五，比年初低了一成，三元每瓦时六毛，比年初低了两成。"

    def write(text):
        conn.execute("UPDATE articles SET body_md = %s WHERE id = %s", (text, article["id"]))
        replace_chunks(conn, article["id"], article["title"], text)
        conn.commit()

    def opened(said):
        cited = {"article_id": article["id"], "ord": 0, "text": stock, "lang": "", "said": said}
        return moved_links(conn, [cited]).get(0)

    write(f"## 库存\n\n{stock}\n\n## 价格\n\n{price}")
    assert opened("经销商手里的货从三个月降到一个月") is None  # 就在中间那一块
    assert opened("三元每瓦时六毛，比年初低了两成。") == f"/articles/{article['id']}?chunk=1"
    assert opened(f"{stock}\n{price}") == f"/articles/{article['id']}?chunk=0&to=1"
    assert opened("这一句哪一块里都没有写着，可能是改过几个字。") is None
    cited = {"n": 1, "article_id": article["id"], "ord": 0, "text": stock, "before": "", "after": price, "lang": "",
             "url": f"/articles/{article['id']}?chunk=0", "title": article["title"], "heading": "库存",
             "source_id": "fangwei-mp", "source": "方伟公众号", "author": "方伟", "date": "2024-05-01"}
    cuts = [{"n": 1, "text": said, "key": ""} for said in (stock, price)]
    answer = conn.execute(
        "INSERT INTO llm_answers (question, scope, stats, answer, citations, model, status)"
        " VALUES ('电芯还会跌吗', %s, %s, '', %s, '', 'done') RETURNING id",
        (Jsonb({"form": {"id": "free", "slots": {"question": "电芯还会跌吗"}}}),
         Jsonb({"version": ask_forms.VERSION, "arranged": {"lead": "", "groups": [{"title": "价格", "cuts": cuts}]}}),
         Jsonb([cited])),
    ).fetchone()["id"]
    conn.commit()
    with TestClient(create_app(settings)) as client:
        page = client.get(f"/ask/{answer}").text
    assert re.findall(r'<span class="from"><a href="([^"]+)"', page) == [
        f"/articles/{article['id']}?chunk={ord_}" for ord_ in (0, 1)]
    # 重切以后跟着这几句走。
    write(f"## 扩产\n\n下一份备忘记录产能。\n\n## 库存\n\n{stock}\n\n## 价格\n\n{price}")
    assert opened("经销商手里的货从三个月降到一个月") == f"/articles/{article['id']}?chunk=1"
    assert opened("三元每瓦时六毛，比年初低了两成。") == f"/articles/{article['id']}?chunk=2"
