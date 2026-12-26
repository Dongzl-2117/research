"""一两句话的帖子不挂比原文还长的导读：卡片摆帖子自己的话，文章页直接是原文。"""

from datetime import datetime

from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from researchlib.digest import digest_article, rows_needing_digest
from researchlib.ingest.model import ParsedDoc
from researchlib.ingest.store import store_documents
from researchlib.sources import load_sources
from researchlib.textutil import SHANGHAI
from researchlib.web.app import create_app

WHEN = datetime(2026, 9, 27, 14, 41, tzinfo=SHANGHAI)
SUMMARY = "作者判断样本咖啡的店长比配方重要，配方谁都抄得走，店长走了老客人也跟着走。"
POINTS = ["样本咖啡的店长比配方重要，配方谁都抄得走。", "店长走了，老客人也跟着走。"]
ONE = "样本咖啡的店长比配方重要，配方谁都抄得走，店长走了老客人也跟着走。"
MORE = "样本咖啡开到第一百家的时候，总部才发现最难找的是店长：" + "一个好店长要带两年，记得住老客人喝什么。" * 3


def _post(conn, settings, external_id, title, body, *, pictured="", summary=SUMMARY):
    source = next(item for item in load_sources(settings.sources_path) if item.id == "fangwei-zsxq")
    store_documents(
        conn,
        source=source,
        docs=[ParsedDoc(external_id, title, WHEN, f"{title}\n\n{body}\n", {"format": "markdown"}, [])],
        data_dir=settings.data_dir,
        archive_files=1,
        images_in_archive=0,
        errors=[],
    )
    row = conn.execute(
        "UPDATE articles SET ocr_text = %s, ocr_hash = %s WHERE external_id = %s RETURNING id, content_hash, ocr_hash",
        (pictured, "ocr1" if pictured else "", external_id),
    ).fetchone()
    conn.execute(
        """
        INSERT INTO article_digests (article_id, content_hash, model, summary, points, tags, prompt_version, ocr_hash)
        VALUES (%s, %s, 'test', %s, %s, '[]', 2, %s)
        """,
        (row["id"], row["content_hash"], summary, Jsonb(POINTS), row["ocr_hash"]),
    )
    conn.commit()
    return row["id"]


def _card(page: str, article_id: int) -> str:
    """列表页里这一篇的那张卡片。"""
    at = page.index(f'href="/articles/{article_id}"')
    return page[at : page.index("</article>", at)]


def test_a_post_of_one_sentence_is_shown_as_it_is(conn, settings):
    article_id = _post(conn, settings, "one", "聊聊样本咖啡", f"{ONE}\n\nhttps://example.com/video/7716?from=share")
    with TestClient(create_app(settings)) as client:
        card = _card(client.get("/").text, article_id)
        reader = client.get(f"/articles/{article_id}").text
        told = client.get(f"/api/v1/articles/{article_id}").json()
    assert ONE in card and "item-own" in card
    assert "ai-badge" not in card and SUMMARY not in card and "example.com" not in card
    assert ONE in reader
    assert "article-digest" not in reader and SUMMARY not in reader
    # 接口照旧给，别的程序拿它干什么由它们定。
    assert SUMMARY in str(told["digest"])


def test_a_middling_post_gets_the_summary_and_no_points(conn, settings):
    article_id = _post(conn, settings, "more", "聊聊样本咖啡", MORE)
    with TestClient(create_app(settings)) as client:
        reader = client.get(f"/articles/{article_id}").text
    assert SUMMARY in reader and "article-digest-points" not in reader


def test_a_long_post_keeps_summary_and_points(conn, settings):
    article_id = _post(conn, settings, "long", "聊聊样本咖啡", MORE * 3)
    with TestClient(create_app(settings)) as client:
        card = _card(client.get("/").text, article_id)
        reader = client.get(f"/articles/{article_id}").text
    assert SUMMARY in card and POINTS[1] in card and "item-own" not in card
    assert SUMMARY in reader and "article-digest-points" in reader and POINTS[0] in reader


def test_a_post_with_nothing_but_a_picture_keeps_the_summary_on_its_card(conn, settings):
    """正文里只有标题那一句、话都在图里的，卡片没有别的可摆，照旧靠摘要那一句。"""
    article_id = _post(conn, settings, "shot", "聊聊样本咖啡", "「图片」", pictured="店长比配方重要，配方谁都抄得走。")
    with TestClient(create_app(settings)) as client:
        card = _card(client.get("/").text, article_id)
        reader = client.get(f"/articles/{article_id}").text
    assert SUMMARY in card and "「图片」" not in card
    assert "article-digest" not in reader


def test_a_digest_written_before_the_pictures_were_read_does_not_count_them(conn, settings):
    """图里的字很多，摘要是识图以前写的，只把正文那一句又说了一遍：读原文更快。"""
    article_id = _post(conn, settings, "early", "聊聊样本咖啡", ONE, pictured="店长要带两年。" * 100)
    with TestClient(create_app(settings)) as client:
        read = _card(client.get("/").text, article_id)
        conn.execute("UPDATE article_digests SET ocr_hash = ''")
        conn.commit()
        unread = _card(client.get("/").text, article_id)
    assert SUMMARY in read and POINTS[0] in read
    assert ONE in unread and SUMMARY not in unread


def test_a_new_digest_says_only_what_was_written(conn, settings, monkeypatch):
    """模型写的「原文没有说明……」存进库以前就拿掉：搜索拿要点去找原文，问「风险」不该找到「没有讨论风险」的那篇。"""
    article_id = _post(conn, settings, "new", "聊聊样本咖啡", MORE)
    conn.execute("DELETE FROM article_digests")
    conn.commit()
    monkeypatch.setattr("researchlib.digest.chat", lambda *_args, **_kwargs: (
        '{"summary": "作者判断店长比配方重要，方伟没有给出数据。",'
        ' "points": ["店长比配方重要。", "原文没有讨论风险和验证指标。"], "tags": []}', "test"))
    digest_article(conn, settings, rows_needing_digest(conn, [article_id])[0], "方伟")
    stored = conn.execute("SELECT summary, points FROM article_digests WHERE article_id = %s", (article_id,)).fetchone()
    assert (stored["summary"], stored["points"]) == ("作者判断店长比配方重要。", ["店长比配方重要。"])
