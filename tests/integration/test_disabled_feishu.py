"""正式配置停用林文丰飞书：库里的行留着，网站和导入按停用来源处理。"""

from dataclasses import replace
from datetime import datetime
from pathlib import Path

from fastapi.testclient import TestClient

from researchlib.ingest.feishu import main as feishu_main
from researchlib.ingest.model import ParsedDoc
from researchlib.ingest.store import store_documents
from researchlib.sources import load_sources, sync_sources
from researchlib.textutil import SHANGHAI
from researchlib.web.app import create_app

ROOT = Path(__file__).resolve().parents[2]
PRODUCTION_SOURCES = ROOT / "config" / "sources.yaml"
BODY = "飞书停用以后库里还留着的句子甲乙丙。"


def test_production_sources_keep_linwenfeng_feishu_disabled():
    sources = load_sources(PRODUCTION_SOURCES)
    feishu = next(source for source in sources if source.id == "linwenfeng-feishu")
    assert feishu.enabled is False
    assert feishu.kind == "feishu"
    assert feishu.name == "林文丰飞书"


def test_disabled_feishu_keeps_rows_and_leaves_the_site(conn, settings, tmp_path, monkeypatch):
    source = next(item for item in load_sources(settings.sources_path) if item.id == "linwenfeng-feishu")
    store_documents(
        conn,
        source=source,
        docs=[
            ParsedDoc(
                external_id="vault-keep.md",
                title="飞书库备忘录",
                published_at=datetime(2024, 10, 19, 13, 29, tzinfo=SHANGHAI),
                body_md=BODY,
                raw_meta={"format": "markdown", "filename": "vault-keep.md"},
                image_refs=[],
            )
        ],
        data_dir=settings.data_dir,
        archive_files=1,
        images_in_archive=0,
        errors=[],
    )
    article_id = conn.execute(
        "SELECT id FROM articles WHERE source_id = 'linwenfeng-feishu' AND external_id = 'vault-keep.md'"
    ).fetchone()["id"]
    kept_file = settings.data_dir / "kept-feishu.txt"
    kept_file.write_text("归档文件还在\n", encoding="utf-8")

    production = replace(settings, sources_path=PRODUCTION_SOURCES)
    sync_sources(conn, load_sources(PRODUCTION_SOURCES))
    conn.commit()

    app = create_app(production)
    with TestClient(app) as client:
        assert client.get(f"/articles/{article_id}").status_code == 404
        assert client.get(f"/api/v1/articles/{article_id}").status_code == 404
        assert client.get("/authors/林文丰").status_code == 404
        assert client.get("/sources/linwenfeng-feishu/tree").status_code == 404
        found = client.get("/search", params={"q": "甲乙丙"})
        assert found.status_code == 200
        assert "飞书库备忘录" not in found.text

    enabled = conn.execute("SELECT enabled FROM sources WHERE id = 'linwenfeng-feishu'").fetchone()["enabled"]
    assert enabled is False
    kept = conn.execute(
        "SELECT count(*) AS n FROM articles WHERE source_id = 'linwenfeng-feishu'"
    ).fetchone()["n"]
    assert kept == 1
    assert kept_file.read_text(encoding="utf-8") == "归档文件还在\n"

    archive = tmp_path / "feishu-in"
    archive.mkdir()
    (archive / "note.md").write_text("# 又一篇\n\n不该导进去。\n", encoding="utf-8")
    monkeypatch.setenv("DATABASE_URL", settings.database_url)
    monkeypatch.setenv("DATA_DIR", str(settings.data_dir))
    monkeypatch.setenv("SOURCES_FILE", str(PRODUCTION_SOURCES))
    assert feishu_main(["--source", "linwenfeng-feishu", "--input", str(archive)]) == 2
    conn.rollback()
    again = conn.execute(
        "SELECT count(*) AS n FROM articles WHERE source_id = 'linwenfeng-feishu'"
    ).fetchone()["n"]
    assert again == 1
