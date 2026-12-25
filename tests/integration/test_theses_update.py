"""公司页「主要论点」夜里自己更新：新判断并进现有的几条，没变的不动，换下来的那一版能退回。"""

import json
from datetime import UTC, datetime, timedelta

import pytest

from researchlib import theses
from researchlib.ingest.model import ParsedDoc
from researchlib.ingest.store import store_documents
from researchlib.sources import load_sources
from researchlib.views import PROMPT_VERSION

NOW = datetime.now(UTC)
COMPANY = "贵州茅台"
OLD = {
    "o1": ("fangwei-mp", 60, "positive", "茅台的提价权来自供不应求，出厂价低于批价"),
    "o2": ("gudujinhuati", 55, "positive", "茅台有提价权，渠道利润厚，提出厂价没人不接"),
    "o3": ("fangwei-mp", 50, "positive", "直销渠道越做越大，i茅台把利润收回公司"),
    "o4": ("gudujinhuati", 45, "positive", "直销占比抬高，渠道的利润回到茅台手里"),
}
NEW = {
    "n1": ("fangwei-mp", 5, "negative", "批价跌破出厂价，茅台的提价权没有了"),
    "n2": ("gudujinhuati", 4, "positive", "年轻人少喝酒，茅台的消费场景在变窄"),
    "n3": ("fangwei-mp", 3, "positive", "年轻人的消费场景里没有茅台，要靠老客户"),
}


def _add(conn, settings, rows: dict) -> dict[str, int]:
    """存几篇文章，每篇一条判断。交回编号。"""
    sources = {source.id: source for source in load_sources(settings.sources_path)}
    company = _company(conn)["id"]
    ids = {}
    for name, (source, days_ago, stance, judgment) in rows.items():
        doc = ParsedDoc(external_id=name, title=f"随手记 {name}", published_at=NOW - timedelta(days=days_ago),
                        body_md=f"{judgment}。这是今天想到的一点。\n", raw_meta={}, image_refs=[])
        store_documents(conn, source=sources[source], docs=[doc], data_dir=settings.data_dir, archive_files=1,
                        images_in_archive=0, errors=[])
        row = conn.execute("SELECT id, content_hash FROM articles WHERE external_id = %s", (name,)).fetchone()
        conn.execute(
            "INSERT INTO company_views (article_id, company_id, content_hash, prompt_version, judgment, stance, quote,"
            " about, created_at) VALUES (%s, %s, %s, %s, %s, %s, %s, true, %s)",
            (row["id"], company, row["content_hash"], PROMPT_VERSION, judgment, stance, judgment,
             NOW - timedelta(days=days_ago)),
        )
        ids[name] = row["id"]
    conn.commit()
    return ids


def _company(conn):
    return conn.execute("SELECT id, name_zh FROM companies WHERE name_zh = %s", (COMPANY,)).fetchone()


def _answer(monkeypatch, *items) -> list[str]:
    """模型交回 items。返回一个单子，里面是每次问它的话。"""
    asked = []

    def chat(_settings, messages, **_options):
        asked.append(messages[-1]["content"])
        return json.dumps({"theses": items}, ensure_ascii=False), "test-model"

    monkeypatch.setattr(theses, "chat", chat)
    return asked


def _sources(ids, **sides):
    return [{"id": f"v{ids[name]}", "side": side} for side, names in sides.items() for name in names]


@pytest.fixture
def mapped(conn, settings, monkeypatch):
    """上次归过两条论点，满四周了，后来又多了三条新判断。"""
    ids = _add(conn, settings, OLD)
    by_id = {source.id: source for source in load_sources(settings.sources_path)}
    _answer(
        monkeypatch,
        {"title": "茅台握着提价权", "judgment": "供不应求，出厂价低于批价，茅台有提价权",
         "sources": _sources(ids, support=["o1", "o2"])},
        {"title": "直销把渠道利润收回来", "judgment": "直销渠道越做越大，利润回到公司",
         "sources": _sources(ids, support=["o3", "o4"])},
    )
    assert theses.build(conn, settings, _company(conn), by_id) == 2
    conn.execute("UPDATE company_theses SET created_at = %s", (NOW - timedelta(days=30),))
    conn.commit()
    return ids, by_id


def test_only_companies_with_news_after_four_weeks_are_updated(conn, settings, mapped):
    _ids, by_id = mapped
    company = _company(conn)["id"]
    wanted = lambda: theses.needs_update(conn, company, by_id, settings)  # noqa: E731
    assert not wanted()  # 满四周了，没有新判断
    fewer = {name: NEW[name] for name in ("n1", "n2")}
    _add(conn, settings, fewer)
    assert not wanted()  # 新判断不够三条
    _add(conn, settings, {"n3": NEW["n3"]})
    assert wanted()
    # 旧文章的判断重抽过一遍，不算新的。
    written = "UPDATE company_views SET created_at = now() - make_interval(days => %s) WHERE judgment = %s"
    conn.execute(written, (31, NEW["n1"][3]))
    conn.execute(written, (0, OLD["o1"][3]))
    assert not wanted()
    conn.rollback()
    conn.execute("UPDATE company_theses SET created_at = now() - interval '20 days'")
    assert not wanted()  # 归完还没满四周


def test_news_goes_into_the_theses_and_the_rest_stays_word_for_word(conn, settings, mapped, monkeypatch):
    ids, by_id = mapped
    before = theses.stored(conn, _company(conn)["id"])["theses"]
    ids |= _add(conn, settings, NEW)
    asked = _answer(
        monkeypatch,
        {"no": 1, "judgment": "批价跌破出厂价，茅台的提价权在变弱", "disagreement": f"v{ids['o1']} 认为提价权还在；"
         f"v{ids['n1']} 认为没有了", "sources": _sources(ids, oppose=["n1"])},
        {"title": "年轻人的消费场景里没有茅台", "judgment": "年轻人少喝酒，茅台的消费场景变窄",
         "sources": _sources(ids, support=["n2", "n3"])},
        {"no": 9, "judgment": "没有这个编号的不要"},
    )
    assert theses.update(conn, settings, _company(conn), by_id) == 3
    # 问的时候：新的标着「新」，上次的几条带着编号和引过的文章。
    assert f"新 [v{ids['n1']}]" in asked[0] and f"\n[v{ids['o1']}]" in f"\n{asked[0]}" and "3 条是新的" in asked[0]
    assert "1. 茅台握着提价权" in asked[0] and f"引过：v{ids['o3']}、v{ids['o4']}" in asked[0]
    row = theses.stored(conn, _company(conn)["id"])
    price, direct, young = row["theses"]
    assert (price["title"], price["judgment"]) == ("茅台握着提价权", "批价跌破出厂价，茅台的提价权在变弱")
    assert (price["for"], price["against"]) == ([ids["o1"], ids["o2"]], [ids["n1"]]) and price["disagreement"]
    assert direct == before[1]
    assert young["title"] == "年轻人的消费场景里没有茅台" and young["for"] == [ids["n2"], ids["n3"]]
    assert datetime.now(UTC) - row["created_at"] < timedelta(minutes=5)
    # 退回上一版，再退就没有了。
    assert theses.put_back(conn, _company(conn)["id"])
    row = theses.stored(conn, _company(conn)["id"])
    assert row["theses"] == before and datetime.now(UTC) - row["created_at"] > timedelta(days=29)
    assert not theses.put_back(conn, _company(conn)["id"])


def test_nothing_new_to_say_changes_nothing(conn, settings, mapped, monkeypatch):
    ids, by_id = mapped
    before = theses.stored(conn, _company(conn)["id"])["theses"]
    _add(conn, settings, NEW)
    _answer(monkeypatch)
    assert theses.update(conn, settings, _company(conn), by_id) == 2
    assert theses.stored(conn, _company(conn)["id"])["theses"] == before
    # 看过一遍了，四周以内不再问。
    assert not theses.needs_update(conn, _company(conn)["id"], by_id, settings)


def test_the_nightly_run_stops_at_its_limit(conn, settings, mapped, monkeypatch, capsys):
    _add(conn, settings, NEW)
    others = conn.execute("SELECT id, name_zh FROM companies WHERE name_zh IN ('腾讯', '美团')").fetchall()
    chosen = [_company(conn), *others]
    made = []
    monkeypatch.setattr(theses.Settings, "from_env", classmethod(lambda _cls: settings))
    monkeypatch.setattr(theses, "ensure_oauth", lambda _settings: None)
    monkeypatch.setattr(theses, "companies_with_views", lambda _conn, _ids: chosen)
    monkeypatch.setattr(theses, "update", lambda _conn, _settings, one, _ids: made.append(one["name_zh"]) or 2)
    monkeypatch.setattr(theses, "build", lambda *_args: pytest.fail("夜里不从头重算"))
    assert theses.main(["--refresh", "--limit", "3"]) == 0
    assert made == [COMPANY]  # 另外两家没有够数的判断
    assert "重算 1 家" in capsys.readouterr().out
    monkeypatch.setattr(theses, "needs_update", lambda *_args: True)
    made.clear()
    assert theses.main(["--refresh", "--limit", "2"]) == 0 and len(made) == 2
    assert theses.main(["--back", COMPANY]) == 0 and "没有上一版" in capsys.readouterr().out
