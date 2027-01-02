"""每个来源的模板行（boilerplate.build_profile）：来了新文章、改了一篇，只读这几篇，结果和从头读一遍一样。"""

from datetime import UTC, datetime

from researchlib import boilerplate
from researchlib.ingest.model import ParsedDoc
from researchlib.ingest.store import store_documents
from researchlib.sources import load_sources

FOOTER = "长按识别二维码，关注我们的公众号，每天一篇好文章。"


def _store(conn, settings, docs):
    source = next(item for item in load_sources(settings.sources_path) if item.id == "fangwei-mp")
    store_documents(conn, source=source, docs=docs, data_dir=settings.data_dir, archive_files=len(docs),
                    images_in_archive=0, errors=[])


def _doc(number, body):
    return ParsedDoc(f"t-{number}", f"第{number}篇", datetime(2026, 1, 1 + number % 27, tzinfo=UTC), body, {}, [])


def _from_scratch(conn):
    boilerplate._written.clear()
    return boilerplate.build_profile(conn, "fangwei-mp")


def test_only_new_and_changed_articles_are_read(conn, settings, monkeypatch):
    boilerplate._written.clear()
    _store(conn, settings, [_doc(n, f"第{n}篇讲的是另一件事，和别的都不一样。\n\n{FOOTER}") for n in range(12)])
    first = boilerplate.build_profile(conn, "fangwei-mp")
    assert hash(boilerplate.normalize(FOOTER)) in first.lines

    read = []
    real = boilerplate._line_hashes
    monkeypatch.setattr(boilerplate, "_line_hashes", lambda body: read.append(body) or real(body))
    _store(conn, settings, [_doc(3, "第3篇重新写过，结尾那句没有了。"), _doc(50, f"新来的一篇。\n\n{FOOTER}")])
    again = boilerplate.build_profile(conn, "fangwei-mp")
    assert len(read) == 2
    assert again == _from_scratch(conn)
