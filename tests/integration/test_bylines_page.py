"""晚点文末贴着「商业观察」牌子的文章：照图里的字认，页面、搜索、接口都写「晚点商业观察」。文章和话是编的。"""

import json
from datetime import datetime
from urllib.parse import quote
from zoneinfo import ZoneInfo

import yaml
from fastapi.testclient import TestClient

from researchlib import bylines
from researchlib import theses as theses_mod
from researchlib import views as views_mod
from researchlib.config import Settings
from researchlib.db import prepare
from researchlib.ingest.model import ParsedDoc
from researchlib.ingest.store import store_documents
from researchlib.mechanism import PROMPT_VERSION as MECHANISM_VERSION
from researchlib.mechanism import chunk_hash_sql
from researchlib.sources import load_sources
from researchlib.web import queries
from researchlib.web.app import create_app

SHANGHAI = ZoneInfo("Asia/Shanghai")
OURS, COLUMN = "晚点LatePost", "晚点商业观察"
OURS_LINK = quote(OURS)
NOTE = "「晚点商业观察」是晚点的一个栏目"
REPORTED = "腾讯的广告靠视频号的库存往上走"
PRAISED = "腾讯的广告让每一家街边小店都赚到了钱"
OWN = "腾讯的广告还有提价空间"
# 一篇的段落都打成讲机制的。
MECHANISM_SQL = f"""
    INSERT INTO chunk_mechanism (article_id, ord, chunk_hash, score, prompt_version)
    SELECT article_id, ord, {chunk_hash_sql("c")}, 2, %s FROM article_chunks c WHERE article_id = %s
    ON CONFLICT DO NOTHING
"""


def _store(conn, settings: Settings, external_id: str, title: str, day: int, body: str, *,
           source: str = "latepost", picture: tuple[str, str] | None = None) -> int:
    """picture 是文末那张图：内容指纹，识图认出来的字。"""
    sources = {item.id: item for item in load_sources(settings.sources_path)}
    doc = ParsedDoc(external_id=external_id, title=title, published_at=datetime(2026, 5, day, 9, 0, tzinfo=SHANGHAI),
                    body_md=body, raw_meta={}, image_refs=[])
    store_documents(conn, source=sources[source], docs=[doc], data_dir=settings.data_dir, archive_files=1,
                    images_in_archive=0, errors=[])
    article = conn.execute("SELECT id FROM articles WHERE external_id = %s", (external_id,)).fetchone()["id"]
    if picture:
        digest, text = picture
        conn.execute(
            "INSERT INTO article_images (article_id, source_id, original_ref, storage_path, content_hash)"
            " VALUES (%s, %s, 'end.png', %s, %s)", (article, source, f"{digest}.png", digest))
        conn.execute("INSERT INTO image_texts (content_hash, engine, text) VALUES (%s, 'test', %s)"
                     " ON CONFLICT DO NOTHING", (digest, text))
    return article


def _names(conn) -> dict[int, str]:
    return {row["id"]: row["byline"] for row in conn.execute("SELECT id, byline FROM articles WHERE byline <> ''")}


def test_the_sign_at_the_end_is_read_from_the_picture(conn, settings):
    marked = [
        _store(conn, settings, "sign-1", "小店的一天", 1, "腾讯帮小店卖货。", picture=("sign-a", "商业观察")),
        # 牌子换了一版，图不一样，字一样。
        _store(conn, settings, "sign-2", "小店的又一天", 2, "腾讯又帮小店卖货。", picture=("sign-b", " 商业观察\n")),
    ]
    # 图里还有别的字、没贴图、别的来源贴了同一块牌子，都不算。
    _store(conn, settings, "other-1", "一张海报", 3, "腾讯办了一场会。", picture=("poster", "商业观察 2026 年会"))
    _store(conn, settings, "other-2", "腾讯调整广告团队", 4, "腾讯的广告团队换了负责人。")
    _store(conn, settings, "other-3", "随手记", 5, "腾讯的广告。", source="fangwei-mp", picture=("sign-a", "商业观察"))
    conn.commit()
    prepare(settings).close()
    assert _names(conn) == dict.fromkeys(marked, COLUMN)
    sources = load_sources(settings.sources_path)
    assert bylines.mark(conn, sources) == 0
    assert bylines.names(conn, [*marked, 0]) == dict.fromkeys(marked, COLUMN)
    # 图重认一遍，字差了一点：认过的不撤。
    conn.execute("UPDATE image_texts SET text = '商业 观察' WHERE content_hash = 'sign-a'")
    conn.commit()
    prepare(settings).close()
    assert _names(conn) == dict.fromkeys(marked, COLUMN)


def test_a_renamed_or_dropped_column_is_put_right_at_the_next_start(conn, settings):
    article = _store(conn, settings, "sign-1", "小店的一天", 1, "腾讯帮小店卖货。", picture=("sign-a", "商业观察"))
    conn.commit()
    raw = yaml.safe_load(settings.sources_path.read_text(encoding="utf-8"))
    [paper] = [item for item in raw["sources"] if item["id"] == "latepost"]

    def started(columns) -> dict[int, str]:
        paper["columns"] = columns
        settings.sources_path.write_text(yaml.safe_dump(raw, allow_unicode=True), encoding="utf-8")
        prepare(settings).close()
        conn.rollback()
        return _names(conn)

    renamed = {"sign": "商业观察", "name": "晚点小店", "note": "「晚点小店」是晚点的一个栏目。"}
    assert started([renamed | {"name": COLUMN}]) == {article: COLUMN}
    assert started([renamed]) == {article: "晚点小店"}
    assert started([]) == {}


def _judged(conn, article: int, company: int, judgment: str, stance: str = "positive") -> None:
    conn.execute(
        "INSERT INTO company_views (article_id, company_id, content_hash, prompt_version, judgment, stance, quote,"
        " chunk_ord) SELECT id, %s, content_hash, %s, %s, %s, %s, 0 FROM articles WHERE id = %s",
        (company, views_mod.PROMPT_VERSION, judgment, stance, judgment, article),
    )


def test_pages_search_and_interface_all_write_the_columns_name(conn, settings):
    company = conn.execute("SELECT id FROM companies WHERE name_zh = '腾讯'").fetchone()["id"]
    tail = "\n\n" + "渠道和定价怎么互相推着走。" * 150
    report = _store(conn, settings, "news-1", "腾讯的广告为什么涨", 6, f"{REPORTED}。{tail}")
    praise = _store(conn, settings, "sign-1", "小店的广告账", 7, f"{PRAISED}。{tail}", picture=("sign-a", "商业观察"))
    mine = _store(conn, settings, "own-1", "腾讯的广告", 5, f"{OWN}。{tail}", source="fangwei-mp")
    for article, judgment in ((report, REPORTED), (praise, PRAISED), (mine, OWN)):
        _judged(conn, article, company, judgment)
        conn.execute(MECHANISM_SQL, (MECHANISM_VERSION, article))
        conn.execute(
            "INSERT INTO article_mentions (article_id, company_id, depth, hit_count) VALUES (%s, %s, 'whole', 3)"
            " ON CONFLICT (article_id, company_id) DO UPDATE SET depth = 'whole'", (article, company))
    title = "腾讯的广告还在往上走"
    thesis = {"title": title, "judgment": title, "mechanism": "视频号的库存", "for": [praise, report, mine],
              "against": [], "mixed": [], "disagreement": ""}
    conn.execute(
        "INSERT INTO company_theses (company_id, views_hash, prompt_version, theses) VALUES (%s, 'x', %s, %s)",
        (company, theses_mod.PROMPT_VERSION, json.dumps([thesis])))
    conn.commit()
    prepare(settings).close()

    with TestClient(create_app(settings)) as client:
        base = f"/companies/{company}"
        overview = client.get(base).text
        assert f'<span class="brief-minor-name">{COLUMN}</span>' in overview
        argued = overview.split('id="theses"', 1)[1]
        assert f'<p class="column-note">{NOTE}' in argued and f"{COLUMN} <span" in argued and f"{OURS} <span" in argued
        # 「判断」按它筛，页上写着是什么；「文章」没有这一项，当没选。
        views = client.get(base, params={"tab": "views"}).text.split('id="views"', 1)[1]
        assert f'<span class="jrow-author">{COLUMN}</span>' in views and f'class="jrow-author">{OURS}</span>' in views
        assert NOTE not in views
        apart = client.get(base, params={"tab": "views", "author": COLUMN}).text.split('id="views"', 1)[1]
        assert PRAISED in apart and REPORTED not in apart and NOTE in apart
        own = client.get(base, params={"tab": "views", "author": OURS}).text.split('id="views"', 1)[1]
        assert REPORTED in own and PRAISED not in own
        assert client.get(base, params={"tab": "articles", "author": COLUMN}).status_code == 200

        page = client.get(f"/articles/{praise}").text
        assert f">{COLUMN}</a>" in page and f'<p class="article-note">{NOTE}' in page
        plain = client.get(f"/articles/{report}").text
        assert f">{OURS}</a>" in plain and NOTE not in plain
        for address in (f"/authors/{OURS}", "/"):
            listed = client.get(address).text
            assert f'<a href="/authors/{OURS_LINK}">{COLUMN}</a>' in listed, address
            assert f'<a href="/authors/{OURS_LINK}">{OURS}</a>' in listed, address
        day = client.get("/days/2026-05-07").text
        assert f'aria-label="{COLUMN}"' in day
        found = client.get("/search", params={"q": "腾讯的广告 小店"}).text
        assert f">{COLUMN}</a>" in found

        for level, key in (("article", "items"), ("chunk", "passages"), ("passage", "passages")):
            hits = client.get("/api/v1/search", params={"q": "腾讯的广告", "level": level}).json()[key]
            who = {hit.get("article_id") or hit["id"]: hit["author"] for hit in hits}
            assert who == {report: OURS, praise: COLUMN, mine: "方伟"}, level
        assert client.get(f"/api/v1/articles/{praise}").json()["author"] == COLUMN
        told = client.get(f"/api/v1/companies/{company}/views").json()
        assert {view["article_id"]: view["author"] for view in told["views"]} == {
            report: OURS, praise: COLUMN, mine: "方伟"}
        assert told["theses"][0]["for"]["authors"] == {OURS: 1, COLUMN: 1, "方伟": 1}
        [paper] = [one for one in client.get("/api/v1/authors").json()["authors"] if one["name"] == OURS]
        assert [one["name"] for one in paper["columns"]] == [COLUMN]
        assert NOTE in client.get("/llms.txt").text

    # 「先读这几篇」：一样多的段落，先给晚点自己的报道；它多出一倍还不止，才轮到它。
    ids = [source.id for source in load_sources(settings.sources_path)]
    assert [row["id"] for row in queries.company_reading(conn, company, ids, per_source=1)] == [report, mine]
    for ord_ in (901, 902):
        conn.execute("INSERT INTO article_chunks (article_id, ord, body) VALUES (%s, %s, '腾讯的广告怎么卖')",
                     (praise, ord_))
    conn.execute(MECHANISM_SQL, (MECHANISM_VERSION, praise))
    conn.commit()
    assert [row["id"] for row in queries.company_reading(conn, company, ids, per_source=1)] == [praise, mine]
    with TestClient(create_app(settings)) as client:
        lead = client.get(f"/companies/{company}", params={"tab": "articles"}).text.split('id="reading-h"', 1)[1]
        lead = lead.split("</ol>", 1)[0]
        assert f'<span class="reading-meta">{COLUMN} · ' in lead and f'<p class="column-note">{NOTE}' in lead
