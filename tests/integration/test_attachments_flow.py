"""跟星球帖子一起发的文件：导入以后点得开，读者帖里的不给，归档里缺了不抹掉已有的。"""

import json
from urllib.parse import quote

from fastapi.testclient import TestClient

from researchlib import attachments
from researchlib.ingest.zsxq import main as ingest
from researchlib.translate import service
from researchlib.translate.llm import ChatJsonResult
from researchlib.web.app import create_app

PDF = b"%PDF-1.7 " + "研报".encode() * 2000


def _post(root, topic, text, files, poster="方伟Rey", number="1825524112"):
    lines = "\n".join(
        f"- 📎 [{title}](../../files/{quote(stored)}) (0.1 MB)" for title, stored, _data in files
    )
    page = root / "md" / "2025-09" / f"{topic}.md"
    page.parent.mkdir(parents=True, exist_ok=True)
    page.write_text(
        f"# {text[:12]}\n\n- 时间：2025-09-24 10:00:00\n- 作者：{poster}\n- topic_id：`{topic}`\n\n"
        f"{text}\n\n## 附件\n\n{lines}\n",
        encoding="utf-8",
    )
    raw = root / "raw" / f"{topic}.json"
    raw.parent.mkdir(parents=True, exist_ok=True)
    raw.write_text(json.dumps({
        "topic_id": int(topic), "type": "talk", "create_time": "2025-09-24T10:00:00.000+0800",
        "talk": {"owner": {"user_id": int(number), "name": poster}, "text": text},
    }), encoding="utf-8")
    for _title, stored, data in files:
        (root / "files").mkdir(exist_ok=True)
        (root / "files" / stored).write_bytes(data)


def _environment(settings, monkeypatch):
    for key, value in {
        "DATABASE_URL": settings.database_url, "DATA_DIR": str(settings.data_dir),
        "SOURCES_FILE": str(settings.sources_path), "PUBLIC_BASE_URL": settings.public_base_url,
    }.items():
        monkeypatch.setenv(key, value)


def test_attached_files_open_from_the_post(conn, settings, tmp_path, monkeypatch):
    _environment(settings, monkeypatch)
    root = tmp_path / "archive"
    _post(root, "11111111111", "这两份资料把这门生意为什么能一直赚钱讲清楚了，值得读几遍。", [
        ("研报 (1).pdf", "101_研报 (1).pdf", PDF), ("文集.epub", "102_文集.epub", b"PK book"),
    ])
    again = "上次那份研报又看了一遍，还是觉得渠道那一章写得最好。"
    _post(root, "22222222222", again, [("研报.pdf", "103_研报.pdf", PDF)])
    _post(root, "33333333333", "我也整理了一份，请大家指正，有错的地方直接说。",
          [("读者.pdf", "104_读者.pdf", b"%PDF reader")], poster="王小明", number="42")
    assert ingest(["--source", "fangwei-zsxq", "--input", str(root)]) == 0

    client = TestClient(create_app(settings))
    ids = {row["external_id"]: row["id"] for row in conn.execute("SELECT id, external_id FROM articles").fetchall()}
    rows = {row["name"]: row for row in conn.execute("SELECT * FROM article_files").fetchall()}
    assert rows["研报 (1).pdf"]["storage_path"] == rows["研报.pdf"]["storage_path"]  # 同一份只存一份
    address = attachments.address(rows["研报 (1).pdf"]["content_hash"], "研报 (1).pdf")

    page = client.get(f"/articles/{ids['11111111111']}").text
    assert f'href="{address}"' in page and "../../files/" not in page
    shown = client.get(address)
    assert shown.status_code == 200 and shown.content == PDF
    assert shown.headers["content-type"] == "application/pdf"
    assert shown.headers["content-disposition"].startswith("inline;")
    assert "content-encoding" not in shown.headers and "max-age" in shown.headers["cache-control"]
    part = client.get(address, headers={"Range": "bytes=0-7"})
    assert part.status_code == 206 and part.content == PDF[:8]

    book = client.get(attachments.address(rows["文集.epub"]["content_hash"], "文集.epub"))
    assert book.headers["content-type"] == "application/epub+zip"
    assert book.headers["content-disposition"].startswith("attachment;")

    # 读者帖不展示，它的附件也不给；地址不对的是没有这一页。
    assert client.get(attachments.address(rows["读者.pdf"]["content_hash"], "读者.pdf")).status_code == 404
    for wrong in ("/files/0000000000000000/x.pdf", "/files/abc/x.pdf", "/files/%25%25%25%25%25%25%25%25/x.pdf"):
        assert client.get(wrong).status_code == 404

    payload = client.get(f"/api/v1/articles/{ids['11111111111']}").json()
    assert f"{settings.public_base_url}{address}" in payload["body_markdown"]

    # 归档里缺了文件（只同步了 md）：已经存下的留着；帖子改了、不再带这个附件的，去掉。
    (root / "files" / "101_研报 (1).pdf").unlink()
    _post(root, "22222222222", again, [])
    assert ingest(["--source", "fangwei-zsxq", "--input", str(root)]) == 0
    names = {row["name"] for row in conn.execute("SELECT name FROM article_files").fetchall()}
    assert names == {"研报 (1).pdf", "文集.epub", "读者.pdf"}
    assert client.get(address).status_code == 200


def test_attached_files_open_from_a_translated_post(conn, settings, tmp_path, monkeypatch):
    """译过的帖子有原文、只看中文、对照三种看法，附件在哪一种里都点得开（7379 只有对照页没换）。"""
    english, chinese = "The annual report explains where the profit comes from", "年报讲清了利润从哪里来"

    def translate(**kwargs):
        user = kwargs["user"]
        return ChatJsonResult(data={"t": [
            {"id": identity, "source_hash": source_hash, "html": html.replace(english, chinese)}
            for identity, source_hash, html in zip(
                user["segment_ids"], user["source_hashes"], user["segments"], strict=True)
        ]}, model="synthetic-model", usage=None, latency_ms=0)

    _environment(settings, monkeypatch)
    root = tmp_path / "archive"
    _post(root, "44444444444", f"{english}, and it is worth reading twice.", [("annual.pdf", "105_annual.pdf", PDF)])
    assert ingest(["--source", "fangwei-zsxq", "--input", str(root)]) == 0
    article_id = conn.execute("SELECT id FROM articles").fetchone()["id"]
    monkeypatch.setattr(service, "chat_json", translate)
    assert service.translate_article(conn, article_id, data_dir=settings.data_dir).status == "translated"
    conn.commit()
    digest = conn.execute("SELECT content_hash FROM article_files").fetchone()["content_hash"]
    address = attachments.address(digest, "annual.pdf")
    client = TestClient(create_app(settings))
    for mode, paired in (("", True), ("/zh", False), ("/original", False)):
        page = client.get(f"/articles/{article_id}{mode}").text
        assert ('class="bilingual-pair"' in page) is paired
        assert f'href="{address}"' in page and "../../files/" not in page, mode
