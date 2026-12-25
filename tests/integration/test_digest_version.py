"""摘要提示词换了版本：旧摘要照常显示，跑 research-digest 时按新版重写；打开网页不重写。"""

import os

from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from researchlib import digest as digest_mod
from researchlib.migrate import MIGRATIONS, split_sql
from researchlib.seed import load_sample
from researchlib.web.app import create_app


def test_old_digests_still_show_and_get_rewritten(conn, settings, monkeypatch):
    os.environ["ALLOW_SAMPLE_SEED"] = "1"
    load_sample(conn, settings)
    row = conn.execute(
        "SELECT id, content_hash, source_id FROM articles WHERE external_id = 'sample:tencent-ads'"
    ).fetchone()
    conn.execute(
        """
        INSERT INTO article_digests (article_id, content_hash, model, summary, points, tags, prompt_version)
        VALUES (%s, %s, 'grok-old', '旧版导读：腾讯广告', %s, '[]', 1)
        """,
        (row["id"], row["content_hash"], Jsonb(["旧要点"])),
    )
    conn.commit()
    with TestClient(create_app(settings)) as client:
        home = client.get("/").text
        assert "旧版导读：腾讯广告" in home
    assert [item["id"] for item in digest_mod.rows_needing_digest(conn, [row["id"]])] == [row["id"]]
    pending = digest_mod.pending_articles(conn, [row["source_id"]], 50)
    # 没有摘要的排在只是版本旧了的前面。
    assert pending[-1]["id"] == row["id"]

    monkeypatch.setattr(
        digest_mod,
        "chat",
        lambda _s, _m, **_k: (
            '{"summary": "新版导读", "points": ["判断：广告加载率还能升"], "tags": ["腾讯"]}',
            "grok-test",
        ),
    )
    digest_mod.digest_article(conn, settings, digest_mod.rows_needing_digest(conn, [row["id"]])[0], "方伟")
    saved = conn.execute(
        "SELECT summary, prompt_version FROM article_digests WHERE article_id = %s", (row["id"],)
    ).fetchone()
    assert saved["summary"] == "新版导读" and saved["prompt_version"] == digest_mod.PROMPT_VERSION
    assert digest_mod.rows_needing_digest(conn, [row["id"]]) == []


def test_prompt_keeps_mechanism_first_and_saves_no_seat_for_risks():
    assert "先写判断" in digest_mod.PROMPT and "机制" in digest_mod.PROMPT
    assert "关键数字" not in digest_mod.PROMPT
    assert "风险和别的内容一样对待" in digest_mod.PROMPT and "各写成一条" not in digest_mod.PROMPT


def test_tags_that_spilled_into_stored_points_are_cut(conn, settings):
    """053：模型交回的 JSON 串了行的旧摘要，从标签那一项起切掉；写得好好的不动。"""
    os.environ["ALLOW_SAMPLE_SEED"] = "1"
    load_sample(conn, settings)
    ids = [row["id"] for row in conn.execute("SELECT id FROM articles ORDER BY id LIMIT 3").fetchall()]
    stored = [["一", '加息。".], "tags": ["白酒', "消费"], ["一", 'tags":["白酒', "消费"], ["给 tags 起名", "二"]]
    for article_id, points in zip(ids, stored, strict=True):
        conn.execute(
            "INSERT INTO article_digests (article_id, content_hash, model, summary, points, tags)"
            " VALUES (%s, '', 'm', '导读', %s, '[]')",
            (article_id, Jsonb(points)),
        )
    for _again in range(2):
        for statement in split_sql((MIGRATIONS / "053_digest_points.sql").read_text(encoding="utf-8")):
            conn.execute(statement)
        rows = conn.execute("SELECT points FROM article_digests ORDER BY article_id").fetchall()
        assert [row["points"] for row in rows] == [["一", "加息。"], ["一"], ["给 tags 起名", "二"]]
        assert [row["points"] for row in rows] == [digest_mod._points(points) for points in stored]
