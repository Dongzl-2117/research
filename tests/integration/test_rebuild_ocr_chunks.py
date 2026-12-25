"""排版改了以后，research-rebuild-chunks --ocr 按现在的排版重切检索里的图片文字块，不动 articles.ocr_text。"""

from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from psycopg.types.json import Jsonb

from researchlib import digest
from researchlib.chunks import (
    OCR_HEADING,
    OCR_LABEL_KEY,
    OCR_ORD_BASE,
    rebuild_ocr_chunks,
    relabel_ocr_chunks_if_needed,
    replace_ocr_chunks,
)
from researchlib.ingest.model import ParsedDoc
from researchlib.ingest.store import store_documents
from researchlib.ocr import refresh_article_ocr, rename_speakers
from researchlib.ocr_units import format_units, normalize_units
from researchlib.render import image_anchor
from researchlib.sources import load_sources

SHANGHAI = ZoneInfo("Asia/Shanghai")
# 以前按自由文字切的块里还留着这些：公众号末尾的星球优惠券卡、群聊截图里的邀请提示和群友昵称。
OLD_COUPON = "方伟看十年\n扫码领取优惠券\n仅限前1000名\n2025/05/05 00:01至2025/12/01 12:00\n66元立减金\n知识星球\n"
OLD_CHAT = (
    "微信\n看十年交流群(120)\n王小明\n"
    '大家觉得组织是护城河么你邀请"李四"加入了群聊撤销 "李四"与群里其他人都不是朋友关系，请注意隐私安全\n'
    "方伟Rey\n组织是支撑，不是护城河本身，业务上的护城河就那几类\n"
)
# 同两张图重认交回的结构：群聊里两个人各说一句；优惠券卡没有要写的内容。
CHAT = normalize_units(
    {
        "kind": "chat",
        "blocks": [
            {"type": "message", "speaker": "王小明", "text": "大家觉得组织是护城河么"},
            {"type": "message", "self": True, "text": "组织是支撑，不是护城河本身，业务上的护城河就那几类"},
        ],
    }
)
COUPON = normalize_units({"kind": "other", "blocks": []})


def _png(path: Path, marker: bytes) -> None:
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + marker)


def _ocr_bodies(conn, article_id: int) -> list[str]:
    rows = conn.execute(
        "SELECT body FROM article_chunks WHERE article_id = %s AND lang = 'ocr' ORDER BY ord",
        (article_id,),
    ).fetchall()
    return [row["body"] for row in rows]


def test_rebuild_applies_the_current_layout_to_old_ocr_chunks(conn, settings, tmp_path):
    coupon = tmp_path / "coupon.png"
    chat = tmp_path / "chat.png"
    _png(coupon, b"\x02" * 24)
    _png(chat, b"\x03" * 24)
    source = next(item for item in load_sources(settings.sources_path) if item.id == "fangwei-mp")
    doc = ParsedDoc(
        external_id="ocr-rebuild-1",
        title="都是卖服装，为什么有的有护城河",
        published_at=datetime(2025, 5, 6, 7, 0, tzinfo=SHANGHAI),
        body_md="护城河要看业务本身。\n\n![](chat.png)\n\n![](coupon.png)\n",
        raw_meta={},
        image_refs=[(coupon.name, coupon), (chat.name, chat)],
    )
    store_documents(
        conn, source=source, docs=[doc], data_dir=settings.data_dir, archive_files=1, images_in_archive=2, errors=[]
    )
    article_id = conn.execute("SELECT id FROM articles WHERE external_id = 'ocr-rebuild-1'").fetchone()["id"]
    hashes = {}
    for ref, units in (("coupon.png", COUPON), ("chat.png", CHAT)):
        digest = conn.execute(
            "SELECT content_hash FROM article_images WHERE article_id = %s AND original_ref = %s",
            (article_id, ref),
        ).fetchone()["content_hash"]
        conn.execute(
            "INSERT INTO image_texts (content_hash, engine, text, units) VALUES (%s, 'test', %s, %s)"
            " ON CONFLICT (content_hash) DO UPDATE SET text = EXCLUDED.text, units = EXCLUDED.units",
            (digest, format_units(units), Jsonb(units)),
        )
        hashes[ref] = digest
    # 以前切出来的块：原样带着优惠券卡和邀请提示。旁路也是旧的。
    conn.execute("DELETE FROM article_chunks WHERE article_id = %s AND lang = 'ocr'", (article_id,))
    for index, ref in enumerate(("chat.png", "coupon.png")):
        conn.execute(
            "INSERT INTO article_chunks (article_id, ord, heading, body, lang, anchor)"
            " VALUES (%s, %s, %s, %s, 'ocr', %s)",
            (
                article_id,
                OCR_ORD_BASE + index,
                OCR_HEADING,
                OLD_CHAT if ref == "chat.png" else OLD_COUPON,
                image_anchor(hashes[ref]),
            ),
        )
    conn.execute(
        "UPDATE articles SET ocr_text = %s, ocr_hash = 'old' WHERE id = %s", (OLD_COUPON + OLD_CHAT, article_id)
    )
    conn.commit()

    # 先数一遍：只数不写。
    scanned, changed = rebuild_ocr_chunks(conn, dry_run=True)
    assert scanned >= 1 and changed >= 1
    assert any("优惠券" in body for body in _ocr_bodies(conn, article_id))

    assert rebuild_ocr_chunks(conn)[1] == changed

    bodies = _ocr_bodies(conn, article_id)
    assert bodies == ["王小明：大家觉得组织是护城河么\n方伟：组织是支撑，不是护城河本身，业务上的护城河就那几类"]
    anchors = {
        row["anchor"]
        for row in conn.execute(
            "SELECT anchor FROM article_chunks WHERE article_id = %s AND lang = 'ocr'", (article_id,)
        ).fetchall()
    }
    assert anchors == {image_anchor(hashes["chat.png"])}
    # 旁路不动：改了 ocr_hash，正文短的帖子会被排去重做摘要和观点。
    kept = conn.execute("SELECT ocr_text, ocr_hash FROM articles WHERE id = %s", (article_id,)).fetchone()
    assert kept["ocr_hash"] == "old"
    assert kept["ocr_text"] == OLD_COUPON + OLD_CHAT
    # 再跑一遍块没变，不动。
    assert rebuild_ocr_chunks(conn)[1] == 0
    assert _ocr_bodies(conn, article_id) == bodies


@pytest.fixture
def chat_post(conn, settings, tmp_path):
    """存一篇贴着截图的帖子，王小明问、Rey 答，照当时的名单排好字、切好块。返回文章编号。"""

    def store(source_id: str) -> int:
        image = tmp_path / f"{source_id}.png"
        _png(image, source_id.encode())
        source = next(item for item in load_sources(settings.sources_path) if item.id == source_id)
        store_documents(conn, source=source, docs=[ParsedDoc(
            f"chat-{source_id}", "群里聊到开店", datetime(2026, 5, 6, tzinfo=SHANGHAI),
            f"见图。\n\n![]({image.name})\n", {}, [(image.name, image)],
        )], data_dir=settings.data_dir, archive_files=1, images_in_archive=1, errors=[])
        article_id = conn.execute(
            "SELECT id FROM articles WHERE external_id = %s", (f"chat-{source_id}",)).fetchone()["id"]
        units = normalize_units({"kind": "post", "blocks": [
            {"type": "message", "speaker": "王小明", "text": "开店密一点还是疏一点好，差别到底在哪里"},
            {"type": "message", "speaker": "Rey", "text": "密一点好，一车货能送的店多，运费就摊薄了"},
        ]})
        conn.execute(
            "INSERT INTO image_texts (content_hash, engine, text, units)"
            " SELECT content_hash, 'test', %s, %s FROM article_images WHERE article_id = %s",
            (format_units(units), Jsonb(units), article_id),
        )
        refresh_article_ocr(conn, article_id)
        replace_ocr_chunks(conn, article_id)
        return article_id

    return store


def test_a_name_added_for_the_author_relabels_his_pictures_and_keeps_the_summaries(conn, settings, chat_post):
    """来源配置里添了作者在截图里的网名：检索的块和旁路都改写成他，照旧图写的摘要、判断不排去重写，别的来源不动。"""
    name_him = "UPDATE sources SET picture_names = %s WHERE id = 'fangwei-zsxq'"
    conn.execute(name_him, ([],))
    conn.execute(
        "INSERT INTO app_state (key, value) VALUES (%s, '1') ON CONFLICT (key) DO UPDATE SET value = '1'",
        (OCR_LABEL_KEY,),
    )
    his, other = chat_post("fangwei-zsxq"), chat_post("chengfengpolang")
    asked, answered = "王小明：开店密一点还是疏一点好，差别到底在哪里", "密一点好，一车货能送的店多，运费就摊薄了"
    assert _ocr_bodies(conn, his) == _ocr_bodies(conn, other) == [f"{asked}\n网友「Rey」：{answered}"]
    company = conn.execute("SELECT id FROM companies ORDER BY id LIMIT 1").fetchone()["id"]
    for article_id in (his, other):
        conn.execute(
            "INSERT INTO article_digests (article_id, content_hash, model, summary, prompt_version, ocr_hash)"
            " SELECT id, content_hash, 'test', '讲开店密度。', %s, ocr_hash FROM articles WHERE id = %s",
            (digest.PROMPT_VERSION, article_id),
        )
        conn.execute(
            "INSERT INTO company_views (article_id, company_id, content_hash, prompt_version, judgment, stance, quote,"
            " chunk_ord, ocr_hash) SELECT id, %s, content_hash, 1, '开店密，运费就摊薄了', 'positive', %s, %s, ocr_hash"
            " FROM articles WHERE id = %s",
            (company, answered, OCR_ORD_BASE, article_id),
        )
    conn.commit()
    assert relabel_ocr_chunks_if_needed(settings) == 0

    conn.execute(name_him, (["Rey"],))
    conn.commit()
    before = conn.execute("SELECT ocr_text, ocr_hash FROM articles WHERE id = %s", (other,)).fetchone()
    assert relabel_ocr_chunks_if_needed(settings) == 1

    assert _ocr_bodies(conn, his) == [f"{asked}\n方伟：{answered}"]
    now = conn.execute(
        "SELECT a.ocr_text, a.ocr_hash, d.ocr_hash AS digest, v.ocr_hash AS view, v.chunk_ord FROM articles a"
        " JOIN article_digests d ON d.article_id = a.id JOIN company_views v ON v.article_id = a.id WHERE a.id = %s",
        (his,),
    ).fetchone()
    assert now["ocr_text"] == f"{asked}\n\n方伟：{answered}"
    assert now["digest"] == now["view"] == now["ocr_hash"] == refresh_article_ocr(conn, his)
    assert now["chunk_ord"] == OCR_ORD_BASE
    assert digest.pending_articles(conn, ["fangwei-zsxq"], 10) == []
    # 别的来源的名单没改，一个字不动。
    assert _ocr_bodies(conn, other) == [f"{asked}\n网友「Rey」：{answered}"]
    assert conn.execute("SELECT ocr_text, ocr_hash FROM articles WHERE id = %s", (other,)).fetchone() == before
    conn.commit()
    assert relabel_ocr_chunks_if_needed(settings) == 0


def test_a_picture_read_again_with_other_words_is_not_passed_off_as_a_new_name(conn, settings, chat_post):
    """图重认过、字也变了的：旧摘要照旧算过期，不能跟着名字一起放过去。"""
    article_id = chat_post("fangwei-zsxq")
    conn.execute(
        "UPDATE articles SET ocr_text = replace(ocr_text, '运费', '房租'), ocr_hash = 'old' WHERE id = %s",
        (article_id,),
    )
    assert rename_speakers(conn, ["fangwei-zsxq"]) == 0
    assert conn.execute("SELECT ocr_hash FROM articles WHERE id = %s", (article_id,)).fetchone()["ocr_hash"] == "old"


def test_ocr_prose_and_chunks_follow_document_order_after_image_reordering(conn, settings, tmp_path):
    from researchlib.render import image_refs_in

    first, second = tmp_path / "first.png", tmp_path / "second.png"
    _png(first, b"first")
    _png(second, b"second")
    body = '<img src="first.png">\n\n![第二页](second.png)'
    assert image_refs_in(body) == ["first.png", "second.png"]
    source = next(item for item in load_sources(settings.sources_path) if item.id == "fangwei-mp")
    doc = ParsedDoc("ocr-order", "财务资料", None, body, {}, [(second.name, second), (first.name, first)])
    store_documents(conn, source=source, docs=[doc], data_dir=settings.data_dir,
                    archive_files=1, images_in_archive=2, errors=[])
    article = conn.execute("SELECT id FROM articles WHERE external_id = 'ocr-order'").fetchone()["id"]
    rows = conn.execute("SELECT original_ref, content_hash FROM article_images WHERE article_id=%s", (article,))
    for row in rows.fetchall():
        words = {
            first.name: "第一张图里的客户总数和商业模式变化，分析这项收入增长的来源。",
            second.name: "第二张图里的季度费用和资本开支情况，记录不同类型支出的变化。",
        }[row["original_ref"]]
        conn.execute("INSERT INTO image_texts (content_hash, engine, text) VALUES (%s,'test',%s)",
                     (row["content_hash"], words))
    for layout, expected in [(body, "第一张图"), ("![](second.png)\n![](first.png)", "第二张图")]:
        conn.execute("UPDATE articles SET body_md = %s WHERE id = %s", (layout, article))
        refresh_article_ocr(conn, article)
        replace_ocr_chunks(conn, article)
        prose = conn.execute("SELECT ocr_text FROM articles WHERE id = %s", (article,)).fetchone()["ocr_text"]
        chunks = _ocr_bodies(conn, article)
        assert prose.startswith(expected)
        assert len(chunks) == 2 and chunks[0].startswith(expected)
