"""星球存量：截断标题回写、别人的评论清掉、方伟星球的图片文字按现在的排版重写。"""

from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from researchlib.ingest.model import ParsedDoc
from researchlib.ingest.store import store_documents
from researchlib.ocr_units import format_units, normalize_units
from researchlib.sources import load_sources
from researchlib.textutil import SHANGHAI, content_hash
from researchlib.web.app import create_app
from researchlib.zsxq_comments import source_owners
from researchlib.zsxq_repair import main as repair_main
from researchlib.zsxq_repair import repair_zsxq
from researchlib.zsxq_title import title_needs_repair

FULL = "大模型生意的护城河在哪里，明确还不是一个能够回答的话题"
TRUNCATED = "大模型生意的护城河在哪里，明确…"
BODY = FULL + "。\n\n作者没有写出为什么现在答不了。\n"
COMMENTS = """正文一句，讲的是渠道库存。

## 评论（2）

- **陈小东**（2026-10-21 11:42）
  个人觉得不该现在看多。
- **方伟Rey**（2026-10-21 11:50）
  切换成本还在。
"""
# 库里旧的旁路：以前认的自由文字，留言区、划线、赞赏这些页脚都在。
SHOT = """方伟
茅台批价这一周没动，渠道仍在观望。
李四留言
渠道库存还是偏高。
3条留言
划线人数 18
赞赏
"""
# 同一张图重认交回的结构：页脚是界面，不写；说话人是识图标的。
SHOT_UNITS = normalize_units(
    {
        "kind": "post",
        "blocks": [
            {"type": "message", "self": True, "text": "茅台批价这一周没动，渠道仍在观望。"},
            {"type": "message", "speaker": "李四", "text": "渠道库存还是偏高。"},
        ],
    }
)


def _source(settings):
    return next(source for source in load_sources(settings.sources_path) if source.id == "fangwei-zsxq")


def test_repair_rewrites_title_comments_and_ocr_without_restamping_views(conn, settings):
    when = datetime(2024, 10, 19, 10, 0, tzinfo=SHANGHAI)
    store_documents(
        conn,
        source=_source(settings),
        docs=[
            ParsedDoc("cut-title", TRUNCATED, when, BODY, {"format": "markdown"}, []),
            ParsedDoc("guest-comments", "渠道库存还在", when, COMMENTS, {"format": "markdown"}, []),
            ParsedDoc("ocr-footer", "图片", when, "（见图）\n", {"format": "markdown"}, []),
            ParsedDoc("good-title", "茅台批价没动", when, "渠道还在观望。\n", {"format": "markdown"}, []),
        ],
        data_dir=settings.data_dir,
        archive_files=3,
        images_in_archive=0,
        errors=[],
    )
    conn.commit()
    cut = conn.execute("SELECT id, title, content_hash FROM articles WHERE external_id = 'cut-title'").fetchone()
    comments = conn.execute(
        "SELECT id, body_md, content_hash FROM articles WHERE external_id = 'guest-comments'"
    ).fetchone()
    ocr_row = conn.execute("SELECT id, content_hash FROM articles WHERE external_id = 'ocr-footer'").fetchone()
    kept = conn.execute("SELECT id, title FROM articles WHERE external_id = 'good-title'").fetchone()
    assert cut["title"] == TRUNCATED
    assert "陈小东" in comments["body_md"]
    image_hash = "ab" * 32
    conn.execute(
        "INSERT INTO image_texts (content_hash, engine, text, units) VALUES (%s, 'test', %s, %s)",
        (image_hash, format_units(SHOT_UNITS), Jsonb(SHOT_UNITS)),
    )
    for shown in (ocr_row, kept):
        conn.execute(
            """
            INSERT INTO article_images (article_id, source_id, original_ref, storage_path, content_hash)
            VALUES (%s, 'fangwei-zsxq', 'shot.png', 'fangwei-zsxq/ab/shot.png', %s)
            """,
            (shown["id"], image_hash),
        )
        conn.execute("UPDATE articles SET ocr_text = %s, ocr_hash = 'old' WHERE id = %s", (SHOT, shown["id"]))
    # 清洗规则改过：这篇的检索文字和段落还是旧规则洗的，标题和正文没有要修的，只有图片文字要重排。
    left_over = "旧规则留下的归档说明"
    conn.execute("UPDATE articles SET body_text = body_text || %s WHERE id = %s", (left_over, kept["id"]))
    conn.execute("UPDATE article_chunks SET body = body || %s WHERE article_id = %s", (left_over, kept["id"]))
    company = conn.execute("SELECT id FROM companies ORDER BY id LIMIT 1").fetchone()
    conn.execute(
        """
        INSERT INTO company_views (article_id, company_id, content_hash, prompt_version, judgment, stance)
        VALUES (%s, %s, %s, 1, '护城河还说不清', 'neutral')
        """,
        (cut["id"], company["id"], cut["content_hash"]),
    )
    conn.commit()

    stats = repair_zsxq(conn, spot_ids=[cut["id"], comments["id"], ocr_row["id"]])
    conn.commit()

    assert stats["titles"] >= 1
    assert stats["comments_dirty"] == 1
    assert stats["comments_cleaned"] == 1
    assert stats["ocr_rewash"] == 2
    retitled = conn.execute(
        "SELECT title, content_hash, body_md, published_at FROM articles WHERE id = %s",
        (cut["id"],),
    ).fetchone()
    assert retitled["title"] == FULL
    assert not title_needs_repair(retitled["title"])
    assert not retitled["title"].endswith("…")
    view = conn.execute(
        "SELECT content_hash, judgment FROM company_views WHERE article_id = %s",
        (cut["id"],),
    ).fetchone()
    assert view["content_hash"] == retitled["content_hash"]
    assert view["judgment"] == "护城河还说不清"
    assert view["content_hash"] == content_hash(FULL, retitled["body_md"], retitled["published_at"])
    cleaned = conn.execute("SELECT body_md FROM articles WHERE id = %s", (comments["id"],)).fetchone()
    assert "陈小东" not in cleaned["body_md"]
    assert "方伟Rey" in cleaned["body_md"] and "切换成本还在" in cleaned["body_md"]
    ocr = conn.execute("SELECT ocr_text FROM articles WHERE id = %s", (ocr_row["id"],)).fetchone()
    assert ocr["ocr_text"] == "方伟：茅台批价这一周没动，渠道仍在观望。\n\n李四：渠道库存还是偏高。"
    # 检索文字按现在的规则重写了，段落要跟着换，标题没变也一样。
    said = conn.execute(
        "SELECT a.title, a.body_text, string_agg(c.body, ' ') AS passages FROM articles a"
        " JOIN article_chunks c ON c.article_id = a.id AND c.ord < 10000 WHERE a.id = %s GROUP BY a.id",
        (kept["id"],),
    ).fetchone()
    assert said["title"] == kept["title"] and left_over not in said["body_text"]
    assert said["passages"] == "渠道还在观望。"
    spots = {item["id"]: item for item in stats["spots"]}
    assert spots[cut["id"]]["title_truncated"] is False
    assert spots[comments["id"]]["comment"] == "评论只剩作者"
    assert spots[ocr_row["id"]]["chrome_under_host"] is False

    again = repair_zsxq(conn, spot_ids=[])
    assert again["titles"] == 0
    assert again["comments_cleaned"] == 0
    assert again["ocr_rewash"] == 0


def test_other_zsxq_sources_keep_their_own_host_comments(conn, settings):
    """乘风破浪：评论区留它自己的星主，读者的评论在阅读页、接口里不露，回写后检索也搜不到。图片文字不重洗。"""
    source = next(item for item in load_sources(settings.sources_path) if item.id == "chengfengpolang")
    when = datetime(2026, 9, 27, 14, 41, tzinfo=SHANGHAI)
    body = (
        "Temu：值得重视的关税利好\n\n"
        "中美这次国事访问后达成的对等降税安排，主要是针对几类商品：小家电、玩具、节庆装饰品等。\n\n"
        "## 评论（3）\n\n"
        "- **王小明**（2026-09-27 15:00）\n  同意，半托管的灯笼订单早就铺开了。\n"
        # 星主在楼中楼里回答读者：导出写成「乘风破浪 回复 王小明」，要留，昵称不留。
        "  - **乘风破浪 回复 王小明**（2026-09-27 15:05）\n    节庆装饰的单子三季度才放量。\n"
        "- **乘风破浪（作者）**（2026-09-27 15:10）\n  铺开了，这次降税对小家电最直接。\n"
    )
    store_documents(
        conn,
        source=source,
        docs=[ParsedDoc("cf-1250", "Temu：值得重视的关税利好 ...", when, body, {"format": "markdown"}, [])],
        data_dir=settings.data_dir,
        archive_files=1,
        images_in_archive=0,
        errors=[],
    )
    conn.commit()
    article_id = conn.execute("SELECT id FROM articles WHERE external_id = 'cf-1250'").fetchone()["id"]

    # 库里还没清：阅读页、接口按来源的星主现滤。检索块还是旧的，读者的话搜得到。
    with TestClient(create_app(settings)) as client:
        page = client.get(f"/articles/{article_id}").text
        api_md = client.get(f"/api/v1/articles/{article_id}.md").text
        assert f"/articles/{article_id}" in client.get("/search", params={"q": "灯笼订单", "view": "article"}).text
    for shown in (page, api_md):
        assert "这次降税对小家电最直接" in shown
        assert "节庆装饰的单子三季度才放量" in shown and "乘风破浪 回复网友" in shown
        assert "王小明" not in shown and "灯笼订单" not in shown

    stats = repair_zsxq(conn, "chengfengpolang", titles_only=True)
    conn.commit()
    assert stats["titles"] == 1 and stats["spots"] == []
    row = conn.execute("SELECT title, body_md FROM articles WHERE id = %s", (article_id,)).fetchone()
    assert row["title"] == "Temu：值得重视的关税利好"
    assert not title_needs_repair(row["title"])
    assert "王小明" in row["body_md"]

    owners = {item.id: source_owners(item) for item in load_sources(settings.sources_path)}
    stats = repair_zsxq(
        conn, "chengfengpolang", owners=owners["chengfengpolang"], spot_owners=owners, spot_ids=[article_id]
    )
    conn.commit()
    assert stats["comments_dirty"] == 1 and stats["comments_cleaned"] == 1
    assert stats["ocr_rewash"] == 0 and stats["ocr_rewash_mp"] == 0
    assert stats["spots"][0]["comment"] == "评论只剩作者"
    row = conn.execute("SELECT body_md, body_text FROM articles WHERE id = %s", (article_id,)).fetchone()
    assert "王小明" not in row["body_md"] and "灯笼订单" not in row["body_text"]
    assert "这次降税对小家电最直接" in row["body_md"]
    assert "- **乘风破浪 回复网友**（2026-09-27 15:05）" in row["body_md"]
    assert "节庆装饰的单子三季度才放量" in row["body_text"]
    chunks = " ".join(
        item["body"]
        for item in conn.execute("SELECT body FROM article_chunks WHERE article_id = %s", (article_id,)).fetchall()
    )
    assert "灯笼订单" not in chunks and "这次降税对小家电最直接" in chunks
    with TestClient(create_app(settings)) as client:
        assert f"/articles/{article_id}" not in client.get("/search", params={"q": "灯笼订单"}).text

    again = repair_zsxq(conn, "chengfengpolang", owners=owners["chengfengpolang"])
    assert again["comments_cleaned"] == 0


def test_retitle_ignores_a_readers_comment_kept_as_title(conn, settings, monkeypatch):
    """以前拿读者的评论起过题（14845「银行股的分红：」存成了一位读者的话）。那是一句通顺的话，规则认不出来：
    平常的回写不动它，点名重起时从导出的标题行重新来。作者自己写了题的用他的，只有图的按摘要，都不问模型。"""
    when = datetime(2026, 7, 11, 10, 0, tzinfo=SHANGHAI)
    guest = "分红对国企来说也不是坏事吧，大股东拿了钱可以做别的事"
    shot = "![](../../images/a.jpg)"
    headings = {"own-topic": "银行股的分红：", "shot-only": "「图片」", "left-alone": "「图片」"}
    store_documents(
        conn,
        source=_source(settings),
        docs=[
            ParsedDoc(name, guest, when, f"# {heading}\n\n{heading}\n\n{shot}\n", {"format": "markdown"}, [])
            for name, heading in headings.items()
        ],
        data_dir=settings.data_dir,
        archive_files=3,
        images_in_archive=0,
        errors=[],
    )
    rows = {
        row["external_id"]: row
        for row in conn.execute("SELECT id, external_id, title, content_hash FROM articles").fetchall()
    }
    assert {row["title"] for row in rows.values()} == {guest}
    conn.execute(
        """
        INSERT INTO article_digests (article_id, content_hash, prompt_version, summary, points, tags, model)
        VALUES (%s, %s, 2, '鞋业和大模型不能简单类比，库存周转才是关键。', '[]', '[]', 'test')
        """,
        (rows["shot-only"]["id"], rows["shot-only"]["content_hash"]),
    )
    conn.execute(
        "UPDATE articles SET ocr_text = '方伟：鞋业要看库存，和大模型不是一回事，这里写得长一些。' WHERE id = %s",
        (rows["shot-only"]["id"],),
    )
    conn.commit()

    def forbidden(*_args, **_kwargs):
        raise AssertionError("这里不该问模型")

    monkeypatch.setattr("researchlib.zsxq_title_ai.chat", forbidden)

    def titles():
        rows = conn.execute("SELECT external_id, title FROM articles").fetchall()
        return {row["external_id"]: row["title"] for row in rows}

    repair_zsxq(conn, titles_only=True)
    conn.commit()
    assert set(titles().values()) == {guest}

    picked = [rows["own-topic"]["id"], rows["shot-only"]["id"]]
    stats = repair_zsxq(conn, titles_only=True, article_ids=picked, retitle=True)
    conn.commit()
    assert stats["titles"] == 2
    assert titles() == {
        "own-topic": "银行股的分红",
        "shot-only": "鞋业和大模型不能简单类比，库存周转才是关键",
        "left-alone": guest,
    }
    # 再点名一次，题没变就不算改过。
    assert repair_zsxq(conn, titles_only=True, article_ids=picked, retitle=True)["titles"] == 0


def test_retitle_needs_named_articles(capsys):
    """不点名就重起全部标题会盖掉以前起好的题。"""
    with pytest.raises(SystemExit):
        repair_main(["--retitle"])
    assert "--article" in capsys.readouterr().err
