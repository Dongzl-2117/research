"""公司财报从抓取到页面：公告列表、PDF、转换结果都是编的，数据库是真的。"""

import json
import re
from collections.abc import Callable, Mapping
from dataclasses import replace
from datetime import date, datetime
from functools import partial
from itertools import groupby
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

import psycopg
import pytest
from fastapi.testclient import TestClient

import arranging
from researchlib import ask as ask_module
from researchlib import ask_forms, ask_gather, digest, embeddings, mechanism, retrieval, views
from researchlib.boilerplate import rewash
from researchlib.filings import convert, crawl, in_their_words, on_subjects, on_theses
from researchlib.filings.accounts import FIGURES
from researchlib.filings.folded import Fold
from researchlib.filings.notices import Company, load_companies
from researchlib.ingest.model import ParsedDoc
from researchlib.ingest.store import store_documents
from researchlib.mentions import load_company_rows
from researchlib.sources import authored_sources, enabled_sources, load_sources
from researchlib.web import article_ask, search_pages
from researchlib.web.app import create_app
from researchlib.web.queries import Scope
from researchlib.web.search_pages import excerpt

ROOT = Path(__file__).resolve().parents[2]
SHANGHAI = ZoneInfo("Asia/Shanghai")
SOURCE = "company-filings"
AUTHOR = "公司财报"
TODAY = date(2026, 12, 23)
COMPANY = Company("泡泡玛特", "hk", "09992", "1000068054", date(2026, 1, 1))


def body(period: str, stock: str, *, url: str) -> str:
    rows = "\n".join(f"| 第{i}类产品 | {i},472,839 | {i},524,521 |" for i in range(1, 60))
    return f"""## 财务摘要

[〔第 1 页〕]({url}#page=1)

{period}内收入为人民币 20 亿元，同比增长 10%，主要由于门店增加。毛利率 45%。

| （人民币千元） | 2026年 | 2025年 |
| --- | --- | --- |
| 存货 | {stock} | 1,524,521 |
| 存货周转天数（天） | 201 | 83 |

## 分产品收入

[〔第 7 页〕]({url}#page=7)

| （人民币千元） | 2026年 | 2025年 |
| --- | --- | --- |
{rows}
"""


class Site:
    """假的港交所：给公告列表和 PDF，记着被要了哪些地址。转换也是假的。"""

    def __init__(self):
        self.rows = [
            self.row("二零二六年第三季度業績公告", "季度業績", "18/11/2026 16:30", "q3.pdf"),
            self.row("截至二零二六年六月三十日止六個月中期業績公告", "中期業績", "20/08/2026 12:01", "h1.pdf"),
        ]
        self.asked: list[str] = []
        self.broken: set[str] = set()
        self.down = False
        self.folds: tuple[Fold, ...] = ()  # 每一份都折着这几处

    @staticmethod
    def row(title: str, kind: str, at: str, link: str) -> dict:
        return {"TITLE": title, "LONG_TEXT": f"公告及通告 - [{kind}]", "DATE_TIME": at,
                "FILE_LINK": f"/listedco/{link}"}

    def get(self, url: str, form: dict | None) -> bytes:
        if self.down:
            raise crawl.DownloadError("HTTP 503")
        if "titleSearchServlet" in url:
            return json.dumps({"result": json.dumps(self.rows if "t1code=10000" in url else [])}).encode()
        self.asked.append(url.rsplit("/", 1)[-1])
        return b"%PDF-1.7 " + url.encode()

    def runner(self, payload: bytes, market: str, *, whole: bool, url: str) -> convert.Result:
        name = url.rsplit("/", 1)[-1]
        if name in self.broken:
            raise convert.ConvertError("转换超过 300 秒")
        period, stock = ("第三季度", "5,472,839") if name.startswith("q3") else ("上半年", "4,111,222")
        return convert.Result(body(period, stock, url=url), 40, (), 1.0, (331, 2, 0, 5), folds=self.folds)

    def crawl(self, conn, companies=(COMPANY,), **options) -> crawl.Report:
        return crawl.crawl(
            conn, SOURCE, list(companies), get=self.get, runner=self.runner, today=TODAY, pause=0,
            say=lambda _line: None, **options)


@pytest.fixture
def site(conn):
    conn.execute("DELETE FROM app_state WHERE key = %s", (crawl.FAILURES_KEY,))
    conn.commit()
    return Site()


def _ids(conn) -> dict[str, int]:
    rows = conn.execute("SELECT id, external_id FROM articles WHERE source_id = %s", (SOURCE,)).fetchall()
    return {row["external_id"].split(":", 1)[1]: row["id"] for row in rows}


def _article(conn, settings, name: str, text: str, *, source_id: str = "fangwei-mp", at: tuple = (2026, 9, 1)) -> int:
    source = next(item for item in load_sources(settings.sources_path) if item.id == source_id)
    doc = ParsedDoc(external_id=name, title=name, published_at=datetime(*at, 9, tzinfo=SHANGHAI),
                    body_md=text, raw_meta={}, image_refs=[])
    report = store_documents(conn, source=source, docs=[doc], data_dir=settings.data_dir, archive_files=1,
                             images_in_archive=0, errors=[])
    assert not report.errors, report.errors
    return conn.execute("SELECT id FROM articles WHERE external_id = %s", (name,)).fetchone()["id"]


# ---- 抓取 ------------------------------------------------------------------------------------


def test_new_filings_are_stored_once_and_a_corrected_one_replaces_the_old(conn, site):
    report = site.crawl(conn)
    assert report.saved == ["泡泡玛特2026年第三季度业绩公告", "泡泡玛特2026年中期业绩公告"]
    assert not report.needs_a_look and site.asked == ["q3.pdf", "h1.pdf"]
    ids = _ids(conn)
    row = conn.execute("SELECT * FROM articles WHERE id = %s", (ids["2026-09-30:Q"],)).fetchone()
    assert row["published_at"] == datetime(2026, 11, 18, 16, 30, tzinfo=ZoneInfo("Asia/Hong_Kong"))
    assert row["raw_meta"]["format"] == "filing" and row["raw_meta"]["pages"] == 40
    assert row["raw_meta"]["tally"] == {"figures": 331, "lost": 2, "wrong": 0, "drawn": 5}
    assert row["raw_meta"]["url"] == "https://www1.hkexnews.hk/listedco/q3.pdf"
    assert "存货：2026年 5,472,839；2025年 1,524,521" in row["body_text"] and row["duplicate_of"] is None
    mentions = conn.execute(
        "SELECT c.name_zh, m.depth FROM article_mentions m JOIN companies c ON c.id = m.company_id"
        " WHERE m.article_id = %s", (row["id"],)).fetchall()
    assert [(item["name_zh"], item["depth"]) for item in mentions] == [("泡泡玛特", "title")]

    # 第二天：没有新的，一份也不下载。
    site.asked.clear()
    assert site.crawl(conn).saved == [] and site.asked == []

    # 公司发了更正版：换掉旧的，文章编号不变（别处引用的链接还在）。
    site.rows.insert(0, site.row("二零二六年第三季度業績公告（修訂版）", "季度業績", "20/11/2026 09:00", "q3-new.pdf"))
    report = site.crawl(conn)
    assert (report.saved, len(report.updated), site.asked) == ([], 1, ["q3-new.pdf"])
    assert _ids(conn) == ids


def test_redo_converts_again_only_what_an_older_converter_made(conn, site, monkeypatch):
    site.crawl(conn)
    site.asked.clear()
    assert site.crawl(conn, redo=True).updated == [] and site.asked == []
    monkeypatch.setattr(convert, "VERSION", convert.VERSION + 1)
    assert site.crawl(conn).updated == [] and site.asked == []
    # 转出来一样，段落照样重切一遍：怎么切、段落上写什么标题也归这个版本号管。
    conn.execute("UPDATE article_chunks SET heading = '旧标题'")
    conn.commit()
    report = site.crawl(conn, redo=True)
    assert site.asked == ["q3.pdf", "h1.pdf"] and report.unchanged == 2
    assert conn.execute("SELECT count(*) AS n FROM article_chunks WHERE heading = '旧标题'").fetchone()["n"] == 0
    site.asked.clear()
    assert site.crawl(conn, redo=True).unchanged == 0 and site.asked == []


def test_a_file_that_will_not_convert_does_not_hold_up_the_rest(conn, site):
    site.broken = {"q3.pdf"}
    first = site.crawl(conn)
    assert first.saved == ["泡泡玛特2026年中期业绩公告"] and len(first.failed) == 1 and not first.needs_a_look
    assert not site.crawl(conn).needs_a_look
    assert site.crawl(conn).needs_a_look  # 第三次还不成，报出来
    site.asked.clear()
    fourth = site.crawl(conn)
    assert (fourth.given_up, site.asked, fourth.needs_a_look) == (1, [], False)
    site.broken = set()
    crawl.save_failures(conn, {**crawl.load_failures(conn), "https://example.com/other.pdf": {"times": 3}})
    assert site.crawl(conn, retry_failed=True).saved == ["泡泡玛特2026年第三季度业绩公告"]
    assert list(crawl.load_failures(conn)) == ["https://example.com/other.pdf"]  # 没查的那几家，试过几回照旧记着


def test_a_database_error_costs_one_filing(conn, site, monkeypatch):
    real = crawl.save

    def save(conn, source_id, item, matcher):
        if item.notice.url.endswith("q3.pdf"):
            conn.execute("SELECT 1 / 0")
        return real(conn, source_id, item, matcher)

    monkeypatch.setattr(crawl, "save", save)
    report = site.crawl(conn)
    assert report.saved == ["泡泡玛特2026年中期业绩公告"] and len(report.failed) == 1
    assert set(_ids(conn)) == {"2026-06-30:H1"}


def test_a_site_that_is_down_is_reported(conn, site):
    site.down = True
    report = site.crawl(conn)
    assert report.needs_a_look and report.unlisted == 1 and "HTTP 503" in report.failed[0]


def test_limits_do_the_newest_first_and_leave_the_rest(conn, site):
    report = site.crawl(conn, limit=1)
    assert report.saved == ["泡泡玛特2026年第三季度业绩公告"] and report.left == 1
    listed = site.crawl(conn, list_only=True)
    assert listed.left == 1 and set(_ids(conn)) == {"2026-09-30:Q"}


def test_a_dead_connection_stops_the_run(conn, site, monkeypatch):
    def save(conn, *_args):
        conn.close()
        raise psycopg.OperationalError("server closed the connection")

    monkeypatch.setattr(crawl, "save", save)
    with pytest.raises(psycopg.OperationalError):
        site.crawl(conn)


def test_every_company_we_crawl_is_in_the_company_table(conn):
    """名字对不上公司表，财报进了库也挂不到公司页上。"""
    known = {row["name_zh"] for row in load_company_rows(conn)}
    missing = [c.name for c in load_companies(ROOT / "config" / "filings.yaml") if c.name not in known]
    assert missing == []


# ---- 切段 ------------------------------------------------------------------------------------


def test_passages_keep_the_page_and_survive_a_rewash(conn, site):
    site.crawl(conn)
    article_id = _ids(conn)["2026-09-30:Q"]

    def bodies() -> list[str]:
        return [row["body"] for row in conn.execute(
            "SELECT body FROM article_chunks WHERE article_id = %s ORDER BY ord", (article_id,)).fetchall()]

    before = bodies()
    assert len(before) > 3 and all(text.startswith("〔第 ") for text in before)
    assert before[0].startswith("〔第 1 页〕\n第三季度内收入为人民币 20 亿元")
    assert "（接上表：人民币千元）" in before[2]
    rewash(conn)
    conn.commit()
    assert bodies() == before


# ---- 页面 ------------------------------------------------------------------------------------


def test_the_reading_page_shows_tables_and_marks_the_quoted_rows(conn, site, settings):
    site.crawl(conn)
    article_id = _ids(conn)["2026-09-30:Q"]
    with TestClient(create_app(settings)) as client:
        page = client.get(f"/articles/{article_id}").text
        quoted = client.get(f"/articles/{article_id}?chunk=1").text
        exported = client.get(f"/api/v1/articles/{article_id}.md")
        data = client.get(f"/api/v1/articles/{article_id}").json()
    assert "官方原件" in page and 'href="https://www1.hkexnews.hk/listedco/q3.pdf#page=7"' in page
    assert 'data-figures="331" data-lost="2" data-wrong="0"' in page
    assert '<tr><td>存货</td><td class="num">5,472,839</td><td class="num">1,524,521</td></tr>' in page
    assert "is-quoted" not in page and quoted.count('<tr class="is-quoted">') > 3
    assert "16:30" in page and "收入和利润变化的原因是什么？" in page
    assert exported.status_code == 200 and "| 存货 | 5,472,839 | 1,524,521 |" in exported.text
    assert "| 存货 | 5,472,839 | 1,524,521 |" in data["body_markdown"] and data["author"] == AUTHOR


def test_chapters_left_out_are_folded_where_they_stood(conn, site, settings, monkeypatch):
    """没放进正文的章节：阅读页上一行，点开才取；搜索里没有它。重转以后换成新的。"""
    said = "董事会由五名董事组成，其中三名是独立董事。"
    site.folds = tuple(Fold(3, 5, 6, ((0, 2, name),), 21, f"## {name}\n\n〔第 5 页〕\n\n{said}")
                       for name in ("企业管治报告", "风险管理报告"))
    site.crawl(conn)
    article_id = _ids(conn)["2026-09-30:Q"]
    with TestClient(create_app(settings)) as client:
        page = client.get(f"/articles/{article_id}").text
        opened = client.get(f"/articles/{article_id}/folded/0").text
        missing = [client.get(f"/articles/{where}").status_code for where in (f"{article_id}/folded/2", "0/folded/0")]
        order = [page.index(mark) for mark in (">1,524,521<", '<details class="fold" id="f0"', ">分产品收入</h2>")]
        assert order == sorted(order) and said not in page and "点击展开" in page
        assert f'data-fold="f0" href="/articles/{article_id}/folded/0#f0-s0">企业管治报告</a>' in page
        assert said in opened and f'href="/articles/{article_id}#f0"' in opened and missing == [404, 404]
        assert conn.execute("SELECT count(*) AS n FROM article_chunks WHERE body LIKE %s", (f"%{said}%",)
                            ).fetchone()["n"] == 0

        site.folds = ()
        monkeypatch.setattr(convert, "VERSION", convert.VERSION + 1)
        assert site.crawl(conn, redo=True).unchanged == 2  # 正文一个字没变，折着的照样换
        page = client.get(f"/articles/{article_id}").text
        assert 'class="fold"' not in page and "点击展开" not in page


def test_filings_are_on_the_company_page_not_in_the_daily_list(conn, site, settings):
    _article(conn, settings, "门店观察", "泡泡玛特的门店还在加，存货周转慢了一些。" * 6)
    site.rows.insert(0, site.row("二零二五年全年業績公告（經修訂）", "末期業績", "01/12/2026 12:00", "fy25.pdf"))
    site.crawl(conn)
    company = conn.execute("SELECT id FROM companies WHERE name_zh = '泡泡玛特'").fetchone()["id"]
    with TestClient(create_app(settings)) as client:
        home = client.get("/").text
        shelf = client.get(f"/companies/{company}?tab=filings").text
        articles = client.get(f"/companies/{company}?tab=articles").text
        only = client.get(f"/companies/{company}?tab=articles&author={quote(AUTHOR)}").text
        companies = client.get("/companies").text
        authors = client.get("/authors").text
        author = client.get(f"/authors/{quote(AUTHOR)}").text
    assert "门店观察" in home and "业绩公告" not in home
    # 按报告期排：去年的更正版发得最晚，照样排在后面。
    row = shelf.split('class="issue-list"', 1)[1].split("</ol>", 1)[0]
    order = [row.index(f">{label}业绩公告<") for label in ("2026年第三季度", "2026年中期", "2025年全年")]
    assert order == sorted(order)
    # 作者的篇数里不算公司自己的财报；点「公司财报」才列出来。
    assert "门店观察" in articles and "第三季度业绩公告" not in articles
    assert "泡泡玛特2026年中期业绩公告" in only and "门店观察" not in only
    assert "泡泡玛特" in companies
    assert "方伟" in authors and AUTHOR not in authors  # 不单独成一栏
    # 列表里那一句是收入，不是交易所的免责声明。
    assert "第三季度内收入为人民币 20 亿元，同比增长 10%" in author and "有财报的公司" in author


def test_search_finds_a_row_and_the_link_lands_on_it(conn, site, settings):
    site.crawl(conn)
    with TestClient(create_app(settings)) as client:
        page = client.get("/search", params={"q": "泡泡玛特 存货周转天数"}).text
        found = client.get("/api/v1/search", params={"q": "存货周转天数"}).json()
    assert "泡泡玛特" in page and "周转天数" in page
    assert {item["author"] for item in found["items"]} == {AUTHOR}


def _each_filing_differs(site, more: dict[str, int] | None = None) -> None:
    """每份财报里的存货周转天数都不一样（字全一样的段落，检索只列一次）。more：哪份多写几遍。"""
    made, plain = iter(range(1000, 9999, 7)), site.runner

    def runner(payload, market, *, whole, url):
        number, result = next(made), plain(payload, market, whole=whole, url=url)
        said = f"存货周转天数从 {number} 天增加到 {number + 3} 天，由于第{number}号仓库投产。"
        said += "看存货周转天数。" * (more or {}).get(url.rsplit("/", 1)[-1], 0)
        return replace(result, body_md=result.body_md.replace("毛利率 45%。", said))

    site.runner = runner


def _notes_and_many_filings(conn, site, settings) -> tuple[Scope, Scope, list]:
    """12 篇作者文章和 8 家公司的 16 份财报，都写到存货周转天数，财报写得更密。返回（全部来源，只有作者，来源）。"""
    for n in range(12):
        rest = "".join(chr(0x4E00 + (n * 7919 + k * 104729) % 20000) for k in range(300))
        _article(conn, settings, f"笔记{n}", f"{rest}。仓库里的存货多了，周转就慢，天数跟着变长。")
    _each_filing_differs(site)
    listed = [company for company in load_companies(ROOT / "config" / "filings.yaml") if company.market == "hk"][:8]
    companies = [replace(company, since=date(2026, 1, 1), year_end=12) for company in listed]
    assert len(site.crawl(conn, companies=companies).saved) == 16
    sources = enabled_sources(load_sources(settings.sources_path))
    everyone = Scope(source_ids=[source.id for source in sources])
    return everyone, Scope(source_ids=[source.id for source in authored_sources(sources)]), sources


def test_filings_join_the_results_without_pushing_articles_out(conn, site, settings):
    everyone, written, sources = _notes_and_many_filings(conn, site, settings)
    text = "存货周转天数"

    def split(items):
        filed = [place for place, item in enumerate(items) if item.source_id == SOURCE]
        return [item.article_id for item in items if item.source_id != SOURCE], filed

    alone = retrieval.search_fragments(conn, text, written, sources, limit=40)
    listed = retrieval.search_fragments(conn, text, everyone, sources, limit=40).fragments
    notes, places = split(listed)
    assert notes == [item.article_id for item in alone.fragments] and len(notes) == 12
    # 三份隔开，每 5 条最多 1 条；多出来的排在作者的后面。
    assert len(places) == 16 and [place for place in places if not listed[place].beyond] == places[:3]
    assert places[0] < 5 <= places[1] < 10 <= places[2] and places[3:] == [*range(15, 28)]
    # 说了要看财报的不限几份；只在公司的文件里找，照分排。
    named = retrieval.search_fragments(conn, f"{text} 财报", everyone, sources, limit=40).fragments
    alone_filed = retrieval.search_fragments(conn, text, Scope(source_ids=[SOURCE]), sources, limit=40).fragments
    assert not any(item.beyond for item in [*named, *alone_filed]) and len(alone_filed) == 16

    alone = retrieval.search_articles(conn, text, written, sources, limit=40)
    found = retrieval.search_articles(conn, text, everyone, sources, limit=40)
    notes, places = split(found.hits)
    assert notes == [hit.article_id for hit in alone.hits] and sum(place < 10 for place in places) <= 2
    assert found.total == alone.total + 16

    budget = retrieval.Budget(20, 100000, 3)
    before = retrieval.retrieve(conn, text, written, sources, budget=budget).passages
    after = retrieval.retrieve(conn, text, everyone, sources, budget=budget).passages
    notes, places = split(after)
    assert set(notes) == {passage.article_id for passage in before} and 0 < len(places) <= 4


def test_old_filings_wait_until_a_company_or_a_year_is_named(conn, site, settings):
    """一家收了几年的年报，同一节年年差不多：没点公司、没问哪一年，只找近一年多的。招股书老的也照找。"""
    everyone, _written, sources = _notes_and_many_filings(conn, site, settings)
    official = retrieval.official_ids(sources)
    filed = [row["id"] for row in conn.execute(
        "SELECT id FROM articles WHERE source_id = %s ORDER BY published_at DESC, id", (SOURCE,))]
    old, prospectus = set(filed[8:-1]), filed[-1]
    conn.execute("UPDATE articles SET published_at = '2023-03-20' WHERE id = ANY(%s)", (filed[8:],))
    conn.execute("UPDATE articles SET source_id = 'company-disclosures' WHERE id = %s", (prospectus,))
    conn.commit()

    def found(text, scope=everyone):
        query = retrieval.analyze(conn, text, sources, company_rows=load_company_rows(conn))
        return {row["article_id"] for row in retrieval._candidates_apart(
            conn, query, scope, official, limit=400, enough=400)}

    assert not found("存货周转天数") & old and {*filed[:8], prospectus} <= found("存货周转天数")
    assert old <= found("2023年 存货周转天数")
    assert old <= found("存货周转天数", replace(everyone, date_to=date(2026, 12, 31)))
    title = conn.execute("SELECT title FROM articles WHERE id = %s", (filed[8],)).fetchone()["title"]
    assert filed[8] in found(f"{title.split('202')[0]} 存货周转天数")


def test_articles_and_filings_are_fetched_separately(conn, site, settings, monkeypatch):
    everyone, written, sources = _notes_and_many_filings(conn, site, settings)
    official = retrieval.official_ids(sources)
    query = retrieval.analyze(conn, "存货周转天数", sources, company_rows=load_company_rows(conn))

    def key(row):
        return row["article_id"], row["ord"]

    # 只取 8 段：一起找时前 8 段全是财报。分开找，文章照旧是那 8 段，财报另取两段。
    together = retrieval._candidates(conn, query, everyone, 8, enough=8)
    alone = {key(row) for row in retrieval._candidates(conn, query, written, 8, enough=8)}
    rows = retrieval._candidates_apart(conn, query, everyone, official, limit=8, enough=8)
    assert alone and not alone <= {key(row) for row in together}
    assert {key(row) for row in rows if row["source_id"] != SOURCE} == alone
    assert 0 < sum(row["source_id"] == SOURCE for row in rows) <= 4

    # 按意思找也一样。财报那一段和问题一模一样近，文章差一点。
    def embed(texts):
        return [[1.0, 0.0 if "号仓库投产" in text else 0.5 if "仓库里的存货" in text else 9.0]
                + [0.0] * (embeddings.DIM - 2) for text in texts]

    embeddings.use_embedder(embed)
    try:
        embeddings.backfill(conn)
        conn.commit()
        kind, vector = embeddings.column_type(conn), embeddings.literal(embed(["号仓库投产"])[0])
        notes = {row["id"] for row in conn.execute("SELECT id FROM articles WHERE source_id <> %s", (SOURCE,))}
        with conn.transaction():
            found = retrieval._vector_lookup(conn, kind, vector, query, everyone, [], 8, [], official=official)
        assert sum(article_id in notes for article_id, _ord in found) == 8 and len(found) == 12
        # 只找文章时，走索引就跳过财报，不用退回去把每一段的距离都算一遍。
        asked, execute = [], conn.execute
        monkeypatch.setattr(conn, "execute", lambda sql, *rest, **kw: asked.append(sql) or execute(sql, *rest, **kw))
        with conn.transaction():
            found = retrieval._vector_keys(conn, kind, vector, written, 4, official=official)
        assert len(found) == 4 and {article_id for article_id, _ord in found} <= notes
        assert not any("ORDER BY x.dist" in sql for sql in asked)
    finally:
        embeddings.use_embedder(None)


def test_every_passage_of_a_filing_is_about_its_company(conn, site, settings):
    """正文只写「本集团」，不写公司名：问这家公司时照样算写全了，公司名不必再出现一遍。"""
    site.crawl(conn)
    sources = enabled_sources(load_sources(settings.sources_path))
    scope = Scope(source_ids=[source.id for source in sources])
    found = retrieval.retrieve(conn, "泡泡玛特 存货周转天数", scope, sources).passages
    assert found and "泡泡玛特" not in found[0].body and found[0].coverage == 1.0


def test_questions_about_what_people_think_leave_filings_out(conn, site, settings):
    everyone, _, sources = _notes_and_many_filings(conn, site, settings)
    _article(conn, settings, "看多", "泡泡玛特的门店还在加，存货是主动备的，热度没退，海外刚开始。" * 3)
    company = conn.execute("SELECT id FROM companies WHERE name_zh = '泡泡玛特'").fetchone()["id"]
    for text in ("怎么看泡泡玛特", "哪些作者谈过泡泡玛特的存货"):
        found = retrieval.search_fragments(conn, text, everyone, sources, limit=40)
        assert found.fragments and SOURCE not in {item.source_id for item in found.fragments}, text
        read = retrieval.retrieve(conn, text, everyone, sources).passages
        assert read and SOURCE not in {item.source_id for item in read}, text
    # 「谁」问的是哪家公司的，不算问作者。
    rows = load_company_rows(conn)
    for words, authors in {
        "谁最看好泡泡玛特": True, "谁写过泡泡玛特": True, "哪几位聊过泡泡玛特": True,
        "泡泡玛特和腾讯谁的存货更多": False, "泡泡玛特的竞争对手是谁": False, "泡泡玛特和商场谁说了算": False,
    }.items():
        assert retrieval.analyze(conn, words, sources, company_rows=rows).author_intent is authors, words
    # 打开一份财报、只在这一份里找，照样找得到。
    filing = Scope(source_ids=everyone.source_ids, article_id=_ids(conn)["2026-09-30:Q"])
    assert retrieval.search_fragments(conn, "哪些作者谈过存货周转天数", filing, sources, limit=5).fragments
    assert retrieval.retrieve(conn, "怎么看泡泡玛特", filing, sources).passages
    # 问它的数，两边都给；公司页上的检索框同样算点了公司。
    asked = retrieval.search_fragments(conn, "泡泡玛特 存货周转天数", everyone, sources, limit=10)
    assert SOURCE in {item.source_id for item in asked.fragments}
    on_page = retrieval.search_fragments(
        conn, "存货周转天数", Scope(source_ids=everyone.source_ids, company_id=company), sources, limit=10)
    assert SOURCE in {item.source_id for item in on_page.fragments}


def test_a_question_without_a_word_to_look_up_reads_no_filings(conn, site, settings):
    """「怎么判断一家公司」里没有能找的词，整句照意思找，问的是道理：财报里「本公司」怎么怎么的，意思再近也不读。有人原样
    写过「什么是好公司」，它也还是一句问话。"""
    _article(conn, settings, "一问一答", "有人问什么是好公司，他说卖得出去、收得回钱、不用老往里添钱的就是。")
    everyone, _, sources = _notes_and_many_filings(conn, site, settings)
    company = conn.execute("SELECT id FROM companies WHERE name_zh = '泡泡玛特'").fetchone()["id"]

    def embed(texts):
        return [[1.0, 0.5 if "仓库里的存货" in text else 0.0] + [0.0] * (embeddings.DIM - 2) for text in texts]

    embeddings.use_embedder(embed)
    try:
        embeddings.backfill(conn)
        conn.commit()

        def read(text, scope=everyone):
            return {item.source_id for item in retrieval.retrieve(conn, text, scope, sources).passages}

        for text in ("怎么判断一家公司", "什么是好公司"):
            assert read(text) and SOURCE not in read(text), text
        # 写了能找的词的，两边都读；公司页上问的是这一家，也读它的财报；只在财报里找的照旧。
        assert SOURCE in read("存货怎么判断")
        assert SOURCE in read("怎么判断一家公司", replace(everyone, company_id=company))
        assert read("怎么判断一家公司", Scope(source_ids=[SOURCE])) == {SOURCE}
    finally:
        embeddings.use_embedder(None)


def test_the_newest_filing_comes_first_and_years_mean_the_reporting_year(conn, site, settings):
    site.rows = [
        site.row("截至二零二四年十二月三十一日止年度業績公告", "末期業績", "26/03/2025 12:01", "a.pdf"),
        site.row("截至二零二五年六月三十日止六個月中期業績公告", "中期業績", "20/08/2025 12:01", "b.pdf"),
        site.row("截至二零二五年十二月三十一日止年度業績公告", "末期業績", "25/03/2026 12:01", "c.pdf"),
        site.row("截至二零二六年六月三十日止六個月中期業績公告", "中期業績", "20/08/2026 12:01", "d.pdf"),
    ]
    _each_filing_differs(site, more={"a.pdf": 3, "b.pdf": 2})  # 旧的写得更密，只看字面会排在前面
    assert len(site.crawl(conn, companies=[replace(COMPANY, since=date(2025, 1, 1))]).saved) == 4
    sources = enabled_sources(load_sources(settings.sources_path))
    scope = Scope(source_ids=[source.id for source in sources])

    def titles(text):
        found = retrieval.search_fragments(conn, text, scope, sources, limit=20)
        return [title[4:] for title in dict.fromkeys(item.title for item in found.fragments)]

    assert titles("泡泡玛特 存货周转天数")[0] == "2026年中期业绩公告"
    # 2024 年的年报是 2025 年发的，2025 年的年报是 2026 年发的：问 2025 年，要的是后一份和 2025 年中报。
    assert set(titles("泡泡玛特 2025年 存货周转天数")[:2]) == {"2025年中期业绩公告", "2025年全年业绩公告"}


# ---- 花钱的活不碰财报 --------------------------------------------------------------------------


def _year_of_filings(conn, site, settings, profit: str = "") -> tuple[dict[str, int], int]:
    """一年四份财报，数各不相同，开头报收入，profit 是接在后面报利润的那句；一篇作者写财报的点评。
    返回（报告期 → 编号, 点评的编号）。"""
    made, plain = iter(range(101, 999, 7)), site.runner

    def runner(*args, **more):
        number, result = next(made), plain(*args, **more)
        body = result.body_md.replace("毛利率 45%。", f"毛利率 45%。{profit}")
        return replace(result, body_md=re.sub(r"(?<=\d,)(?:472|524)(?=,)", str(number), body))

    site.runner = runner
    site.rows += [
        site.row("二零二六年第一季度業績公告", "季度業績", "18/05/2026 16:30", "q1.pdf"),
        site.row("二零二五年全年業績公告", "末期業績", "25/03/2026 12:00", "fy.pdf"),
    ]
    site.crawl(conn)
    note = _article(conn, settings, "读财报", "泡泡玛特的财报不好读，要看的是它为什么赚钱，存货只是结果。" * 3)
    return _ids(conn), note


def test_searching_for_the_filing_lists_it_first(conn, site, settings):
    """财报正文里不写「财报」两个字，以前搜「泡泡玛特 财报」，出来的全是作者写的点评。"""
    ids, note = _year_of_filings(conn, site, settings)
    newest, half, first, year = (ids[key] for key in ("2026-09-30:Q", "2026-06-30:H1", "2026-03-31:Q", "2025-12-31:FY"))
    company = conn.execute("SELECT id FROM companies WHERE name_zh = '泡泡玛特'").fetchone()["id"]
    with TestClient(create_app(settings)) as client:
        def found(words, **more) -> list[int]:
            """两种列法（一段一段、一篇一篇）前后一样，返回列的是哪几篇。"""
            data = client.get("/api/v1/search", params={"q": words, **more}).json()
            page = client.get("/search", params={"q": words, **more}).text
            places = [int(item) for item in re.findall(r'<h2 class="from"><a href="/articles/(\d+)', page)]
            assert places == [item["id"] for item in data["items"]], words
            return places

        assert found("泡泡玛特 财报") == [newest, half, first, year, note]
        assert found("泡泡玛特 年报") == [year, note] and found("泡泡玛特 中报") == [half, note]
        assert found("泡泡玛特最新财报") == found("泡泡玛特最新财报讲了什么") == [newest, note]
        assert found("泡泡玛特", limit=20) == [note] and found("财报") == [note]
        assert found("财报", company=company) == [newest, half, first, year, note]
        assert found("泡泡玛特 财报", author="方伟") == [note]
        shown = client.get("/search", params={"q": "泡泡玛特 财报"}).text
    # 摆的是开头那几行数，带着单位和年份。
    assert shown.count("人民币千元") == 4 and shown.count("第1类产品") == 4


def test_a_filing_shows_what_the_company_took_in_and_made(conn, site, settings):
    """开头先讲的是一块业务，利润表隔着二十来段：先摆的是和利润表对得上的那两句，别的收着。"""
    text = "\n\n".join((
        "## 业绩概要", "新业务收入为人民币 110 亿元，占收入的四成，这块业务的利润为人民币 28 亿元。",
        *("".join(f"第{n}家门店在{at}号街上，开了{n}个月。" for n in range(at, at + 40))
          for at in range(100, 1300, 60)),
        "净收入为人民币 500 亿元，同比增加 25%。门店多了 90 家。净利润为人民币 139 亿元。", "## 合并利润表",
        "\n".join(("| （人民币千元） | 2026年 | 2025年 |", "| --- | --- | --- |", *(
            f"| {name} | {now:,} | {now // 10 * 8:,} |" for name, now in (
                ("收入", 50_000_000), ("营业成本", 27_000_000), ("毛利", 23_000_000), ("销售费用", 4_900_000),
                ("所得税费用", 4_200_000), ("净利润", 13_900_000))))),
    ))
    plain = site.runner
    site.runner = lambda *args, **more: replace(plain(*args, **more), body_md=text)
    site.rows = site.rows[:1]
    site.crawl(conn)
    sources = enabled_sources(load_sources(settings.sources_path))
    scope = Scope(source_ids=[source.id for source in sources])
    [first] = retrieval.search_fragments(conn, "泡泡玛特 财报", scope, sources, limit=20).fragments
    assert first.asked and first.first > 16
    assert excerpt(first, (), filing=True).text == "净收入为人民币 500 亿元，同比增加 25%。净利润为人民币 139 亿元。"
    # 还问了毛利率的，这一份没写，就给收入和利润。写了销售费用，从它看起；问的不是指标，没写到就没有。
    for words, shown in (("收入 毛利率", first.first), ("收入 销售费用", first.first + 1), ("收入 会员", None)):
        top = retrieval.search_fragments(conn, f"泡泡玛特财报 {words}", scope, sources, limit=20).fragments[:1]
        assert [item.first for item in top if item.asked] == [shown] * (shown is not None), words
    # 问库也一样：标给排原文那一步的，是这一段和利润表。
    marked = [item for item in _read(conn, settings, "分析一下泡泡玛特最近的财报") if item.books]
    assert [item.ord for item in marked] == [first.first, first.first + 1] and "所得税费用" in marked[1].body


def test_the_filing_named_comes_first_when_it_says_it(conn, site, settings):
    ids, _note = _year_of_filings(conn, site, settings)
    sources = enabled_sources(load_sources(settings.sources_path))
    scope = Scope(source_ids=[source.id for source in sources])

    def first(words) -> list[int]:
        listed = retrieval.search_fragments(conn, words, scope, sources, limit=20).fragments
        assert listed[0].article_id == retrieval.search_articles(conn, words, scope, sources).hits[0].article_id
        assert len({(item.article_id, item.first) for item in listed}) == len(listed)
        return listed[0].article_id

    assert first("泡泡玛特年报 存货周转天数") == ids["2025-12-31:FY"]
    assert first("泡泡玛特一季报 存货周转天数") == ids["2026-03-31:Q"]
    words = [term.text for term in retrieval.analyze(conn, "泡泡玛特年报里营销服务收入怎么样", sources).terms]
    assert words == ["泡泡玛特", "年报", "营销", "服务", "收入"]
    # 大白话换成财报里的叫法：「赚钱」找的是利润。财报里没写到这几个字的，照平常的先后排。
    assert first("泡泡玛特年报 赚钱") == ids["2025-12-31:FY"]
    assert first("泡泡玛特年报 好读") not in ids.values()


def test_a_question_about_one_part_starts_where_the_company_tells_it(conn, site, settings):
    """按检索的分，先摆出来的是附注里的折旧表、页脚的注。要的是公司自己讲它的那一句。"""
    rows = (f"| {name} | {at}1 | {at}2 | {at}3 |" for at, name in enumerate(("折旧", "摊销", "海外业务的减值"), 4))
    notes = "## 财务资料附注 › 分部资料\n\n" + "\n".join((
        "| （人民币百万元） | 云业务 | 海外业务 | 合计 |", "| --- | --- | --- | --- |", *rows))
    told = {
        "q3.pdf": "\n\n".join((
            "¹ 海外业务指中国以外的门店。", "云业务收入同比增长 53%，主要由于客户增加。",
            "Labubu 系列的收入同比增长两成。", "行政开支同比增加 5%，主要由于海外业务的差旅。",
            "海外业务收入同比增长 31%，达到人民币 60 亿元。")),
        "fy.pdf": "董事会建议派发末期股息每股 2.4 元，比上一年增加 18%。",
    }
    plain = site.runner

    def runner(payload, market, **more):
        result, name = plain(payload, market, **more), more["url"].rsplit("/", 1)[-1]
        return replace(result, body_md="\n\n".join((notes, "## 业务回顾", told.get(name, "这一期没有变化。"))))

    site.runner = runner
    site.rows.append(site.row("二零二五年全年業績公告", "末期業績", "25/03/2026 12:00", "fy.pdf"))
    site.crawl(conn)
    _article(conn, settings, "读财报", "泡泡玛特的财报里，海外业务、云业务、分红和 Labubu 都写得很简单。" * 3)
    ids, sources = _ids(conn), enabled_sources(load_sources(settings.sources_path))
    scope = Scope(source_ids=[source.id for source in sources])

    def first(words) -> tuple[str, str]:
        """最前面那一条是哪一期的，先摆的那几句从哪里开始。"""
        listed = retrieval.search_fragments(conn, words, scope, sources, limit=20).fragments
        top = listed[0]
        assert top.asked and not any(item.asked for item in listed[1:])
        assert retrieval.search_articles(conn, words, scope, sources).hits[0].article_id == top.article_id
        assert len({(item.article_id, item.first) for item in listed}) == len(listed)
        period = next(key for key, article_id in ids.items() if article_id == top.article_id)
        return period, excerpt(top, (), filing=True).text.split("\n")

    newest, year = "2026-09-30:Q", "2025-12-31:FY"
    period, shown = first("泡泡玛特财报里海外业务怎么样")
    assert period == newest and shown[-1] == "海外业务收入同比增长 31%，达到人民币 60 亿元。"
    assert not any("¹" in line for line in shown)
    # 一个字的、也是公司别名的产品名，检索词里没有，照样在里面找。
    for asked in ("泡泡玛特财报 云", "泡泡玛特财报 云收入"):
        assert first(asked)[1][0].startswith("云业务收入同比增长 53%")
    assert "Labubu 系列的收入同比增长两成。" in first("泡泡玛特财报 LABUBU")[1]
    # 没写占几成、赚了多少的，给它收入多少；写都没写到的，不拿一句没有数的顶。
    for asked in ("泡泡玛特财报 海外业务占多少", "泡泡玛特财报 海外业务卖得怎么样", "泡泡玛特财报 海外业务赚钱吗"):
        assert first(asked) == (newest, shown)
    # 最近一份没讲的，往前找；说了哪一期的，只看那一期。
    assert first("泡泡玛特财报 分红") == (year, ["董事会建议派发末期股息每股 2.4 元，比上一年增加 18%。"])
    # 请 AI 读的，除了最近那一份，这一段也读到。
    read = _read(conn, settings, "泡泡玛特财报 分红怎么样")
    assert any(item.article_id == ids[newest] for item in read)
    assert any(item.article_id == ids[year] and "末期股息每股 2.4 元" in item.body for item in read)
    listed = retrieval.search_fragments(conn, "泡泡玛特三季报 分红", scope, sources, limit=20).fragments
    assert not any(item.asked for item in listed)
    # 美国、香港都上市的，全年业绩发两份：后发的那一份没写的，看同一年的另一份。
    site.rows.append(site.row("二零二五年第四季度及全年業績公告", "季度業績", "26/03/2026 12:00", "q4.pdf"))
    site.crawl(conn)
    assert len([period for period in _ids(conn) if period.startswith("2025-12-31")]) == 2
    assert first("泡泡玛特年报 分红") == (year, ["董事会建议派发末期股息每股 2.4 元，比上一年增加 18%。"])
    # 派息率自己没写的，给派了多少。
    assert first("泡泡玛特年报 派息率") == (year, ["董事会建议派发末期股息每股 2.4 元，比上一年增加 18%。"])
    # 问出了财报以后的事，不是要看这份文件。
    listed = retrieval.search_fragments(conn, "泡泡玛特财报后海外业务怎么样", scope, sources, limit=20).fragments
    assert not any(item.asked for item in listed)


def test_the_latest_report_says_first_what_changed_this_quarter(conn, site, settings):
    """「最新一季财报 毛绒」要的是这一季：先摆这一季怎么说，公司平常怎么讲这门生意跟在后面。没说最新的反过来。"""
    does, now = "毛绒在自有门店卖给顾客，按件收钱。", "毛绒收入同比增长 31%，达到人民币 60 亿元，主要由于新款卖得快。"
    plain = site.runner
    site.runner = lambda *args, url, **more: replace(
        plain(*args, url=url, **more), body_md=f"## 业务回顾\n\n{does if url.endswith('fy.pdf') else now}")
    site.rows.append(site.row("二零二五年全年業績公告", "末期業績", "25/03/2026 12:00", "fy.pdf"))
    site.crawl(conn)
    _pick(conn, "泡泡玛特", ("业务：毛绒", "2025-12-31:FY", does))

    def said(words: str) -> list[str]:
        return [text for _article_id, text, _zh in _asked_for(conn, settings, words)][:2]

    assert said("泡泡玛特财报 毛绒") == [does, now]
    for words in ("泡泡玛特最新一季财报 毛绒", "泡泡玛特最近一季财报里的毛绒", "泡泡玛特刚发的财报 毛绒"):
        assert said(words) == [now, does], words


def test_a_filing_is_asked_why(conn, site, settings):
    """问「库存为什么上升」：财报写的是「存货增加」；三季报光有一行数，半年报说了为什么；「排名上升」说的是别的事。"""
    ranked = "泡泡玛特在品牌榜上的排名较去年上升 15 位。" + "泡泡玛特城市乐园的客人多了，泡泡玛特的会员也多了。" * 9
    reason = "存货由去年的人民币 15 亿元增加至人民币 41 亿元，主要由于新店开业前先备了货。"
    crowd, later = "泡泡玛特城市乐园接待了更多客人。" * 9, "新店开业以后按周补货，旧款按季节打折。" * 12
    plain = site.runner

    def runner(*args, **more):
        result = plain(*args, **more)
        told = f"\n\n## 营运资金\n\n{crowd}\n\n{reason}{later}" if more["url"].endswith("h1.pdf") else ""
        return replace(result, body_md=f"{result.body_md}\n## 品牌\n\n{ranked}{told}\n")

    site.runner = runner
    site.crawl(conn)
    _article(conn, settings, "看库存", "泡泡玛特的存货要和门店一起看，存货上升不一定是卖不动。" * 3)
    sources = enabled_sources(load_sources(settings.sources_path))
    scope = Scope(source_ids=[source.id for source in sources])

    def filed(words) -> list:
        listed = retrieval.search_fragments(conn, words, scope, sources, limit=20).fragments
        return [item for item in listed if item.source_id == SOURCE]

    def first(words) -> list[str]:
        return [excerpt(item, (), filing=True).text for item in filed(words) if item.asked]

    # 数给最近的一份，原因给往前最近一份说了的；点明了哪一期的，只看那一期。
    figure, why = first("泡泡玛特财报 库存为什么上升")
    assert "存货：2026年 5,472,839" in figure and why.startswith(reason)
    assert first("泡泡玛特三季报 库存为什么上升") == [figure] == first("泡泡玛特财报 库存")
    # 没写「财报」两个字的也一样，一份只列一段。段段讲的都是它自己，不从写着公司名的那几句摆起。
    words = "泡泡玛特存货为什么上升"
    places = [item.heading for item in filed(words)]
    assert "营运资金" in places and "品牌" not in places
    with TestClient(create_app(settings)) as client:
        page = client.get("/search", params={"q": words}).text
        by_article = client.get("/search", params={"q": words, "view": "article"}).text
    assert re.search(rf'<p class="rest">{crowd}</p><p>{reason[:12]}', page)
    shown = re.sub("<[^>]+>", "", by_article)
    assert f"{reason}新店" in shown and f"{crowd}\n" not in shown


def test_an_item_is_looked_up_by_its_name_and_says_why(conn, site, settings):
    """「短期借款」「外汇换算差异」是表里一行的名字，照整个名字找。写着为什么变的那张表先摆，原因摆在那几个数下面。"""
    def table(*rows) -> str:
        head, *rest = (f"| {row} |" for row in rows)
        return "\n".join((head, "|" + " --- |" * (head.count("|") - 1), *rest))

    text = "\n\n".join((
        "## 主要财务数据 › 变动的情况及原因", table(
            "（单位：元） | 期末余额 | 期初余额 | 变动率 | 变动原因",
            "合同负债 | 5,000,000 | 9,000,000 | -44.4% | 主要是交付了雨伞",
            "短期借款 | 7,700,000 | 3,100,000 | 148.4% | 主要是旺季前多备了货"),
        "## 合并资产负债表", table(
            "（单位：元） | 期末余额 | 期初余额", "货币资金 | 8,000,000 | 6,000,000",
            "短期借款 | 7,700,000 | 3,100,000", "长期借款 | 1,200,000 | 1,300,000",
            "外汇换算差异 | -20,000 | 10,000")))
    plain = site.runner
    site.runner = lambda *args, **more: replace(plain(*args, **more), body_md=text)
    site.rows = site.rows[:1]
    site.crawl(conn)
    sources = enabled_sources(load_sources(settings.sources_path))
    scope = Scope(source_ids=[source.id for source in sources])
    changed = "短期借款：期末余额 7,700,000；期初余额 3,100,000；变动率 148.4%；变动原因 主要是旺季前多备了货"
    for words, row in (
        ("短期借款", changed), ("短期借款为什么上升", changed), ("有多少短期借款", changed),
        ("长期借款", "长期借款：期末余额 1,200,000；期初余额 1,300,000"),
        ("外汇换算差异", "外汇换算差异：期末余额 -20,000；期初余额 10,000"),
    ):
        first = retrieval.search_fragments(conn, f"泡泡玛特财报 {words}", scope, sources, limit=20).fragments[0]
        assert first.asked and first.near == row, words
    with TestClient(create_app(settings)) as client:
        page = client.get("/search", params={"q": "泡泡玛特财报 短期借款为什么上升"}).text
    assert re.search(r'<tr class="why"><td colspan="4"><span>变动原因</span> 主要是旺季前多备了货</td></tr>', page)


def test_a_filing_is_asked_why_the_whole_company_made_more(conn, site, settings):
    """净利润只报了多少、没说为什么的，接着摆让它变得最多的几项，隔着好几段也摆在一起。不报毛利率的，给营业成本占收入
    几成、为什么变。"""
    rows = ("（人民币千元） | 2026年 | 2025年", "--- | --- | ---", "收入 | 5,000,000 | 4,000,000",
            "营业成本 | 3,000,000 | 2,600,000", "所得税费用 | 200,000 | 180,000", "期内溢利 | 900,000 | 720,000")
    books = "\n".join(f"| {row} |" for row in rows)
    cost = ["营业成本由去年同期的人民币 26 亿元增加至人民币 30 亿元，占收入百分比由 65.0% 减少至 60.0%。",
            "占收入百分比减少主要由于换了便宜的包装。"]
    rent = "租金开支由去年同期的人民币 3 亿元减少至人民币 2 亿元，主要由于关了旧店。"
    total, shops = "期内溢利为人民币 9 亿元，同比增长 25%。", "门店的陈列按季节更换，换下来的旧款打折卖。" * 60
    text = "\n\n".join((
        "## 合并利润表", books, "## 营业成本", "".join(cost), "## 租金", rent, "## 门店", shops, "## 期内溢利", total))
    plain = site.runner
    site.runner = lambda *args, **more: replace(plain(*args, **more), body_md=text)
    site.rows = site.rows[:1]
    site.crawl(conn)
    sources = enabled_sources(load_sources(settings.sources_path))
    scope = Scope(source_ids=[source.id for source in sources])

    def first(words) -> tuple[retrieval.Fragment, list[str]]:
        top = retrieval.search_fragments(conn, words, scope, sources, limit=20).fragments[0]
        assert top.asked
        shown = excerpt(top, (), filing=True)
        return top, ["".join(said for said, look in line if look != "rest") for line in shown.lines]

    # 先摆净利润，再摆让它变的两项；中间讲门店的那几段不在里面。点进去落在讲净利润的那一段。
    top, shown = first("泡泡玛特财报 净利润为什么增长")
    assert [line for line in shown if line] == [total, "".join(cost), rent]
    assert not any("陈列" in block.body for block in top.blocks) and top.first == top.last == top.peak.ord
    assert total in top.peak.body
    # 没有按地区分的表，也还是整个公司的。
    assert first("泡泡玛特财报 各地区利润为什么增长")[1] == shown
    top, shown = first("泡泡玛特财报 毛利率为什么上升")
    assert [line for line in shown if line] == ["".join(cost)]
    with TestClient(create_app(settings)) as client:
        page = client.get("/search", params={"q": "泡泡玛特财报 净利润为什么增长"}).text
    assert 0 < page.index(total) < page.index(cost[0]) < page.index(rent)


def test_a_filing_that_went_the_other_way_is_not_the_answer(conn, site, settings):
    """问「毛利率为什么下降」，最近一季其实涨了：先摆往前找到的、写了为什么跌的那一份，再摆最近的。问为什么上升、为什么
    变，只摆最近的。整个公司的利润、没报毛利率看营业成本的，一样。"""
    def books(sales, cost, profit) -> str:
        rows = ("（人民币千元） | 2026年 | 2025年", "--- | --- | ---", f"收入 | {sales}", f"营业成本 | {cost}",
                f"期内溢利 | {profit}")
        return "\n".join(("## 合并利润表", "", *(f"| {row} |" for row in rows)))

    margin = {
        "q3.pdf": "毛利率由去年同期的 40.0% 上升至 42.0%，主要由于换了便宜的伞骨。",
        "h1.pdf": "毛利率由去年同期的 45.0% 下降至 41.0%，主要由于旺季打折卖了旧款。"}
    profit = {
        "q3.pdf": "期内溢利由去年同期的人民币 7.2 亿元增加至人民币 9.1 亿元，主要由于新开了门店。",
        "h1.pdf": "期内溢利由去年同期的人民币 6.4 亿元减少至人民币 5.2 亿元，主要由于关店赔了租金。"}
    cost = {
        "q3.pdf": "营业成本占收入百分比由去年同期的 60.0% 减少至 58.0%，主要由于换了便宜的伞骨。",
        "h1.pdf": "营业成本占收入百分比由去年同期的 55.0% 增加至 59.0%，主要由于旺季打折卖了旧款。"}
    tables = {
        "q3.pdf": books("5,000,000 | 4,000,000", "2,900,000 | 2,400,000", "910,000 | 720,000"),
        "h1.pdf": books("3,000,000 | 3,100,000", "1,770,000 | 1,705,000", "520,000 | 640,000")}
    plain, told = site.runner, {}

    def runner(*args, url, **more):
        name = url.rsplit("/", 1)[-1]
        text = "\n\n".join((tables[name], "## 管理层讨论与分析", told[name]))
        return replace(plain(*args, url=url, **more), body_md=text)

    def shown(words: str) -> list[str]:
        found = retrieval.search_fragments(conn, words, scope, sources, limit=20).fragments
        return ["".join(said for line in excerpt(one, (), filing=True).lines for said, look in line if look != "rest")
                for one in found if one.asked]

    site.runner = runner
    sources = enabled_sources(load_sources(settings.sources_path))
    scope = Scope(source_ids=[source.id for source in sources])
    for said, word, down, up in (
        (margin, "毛利率", "下降", "上升"), (profit, "净利润", "减少", "增加"), (cost, "毛利率", "下滑", "提升")):
        told = said
        conn.execute("DELETE FROM articles WHERE source_id = %s", (SOURCE,))
        conn.commit()
        site.crawl(conn)
        assert shown(f"泡泡玛特财报 {word}为什么{down}") == [said["h1.pdf"], said["q3.pdf"]], word
        for way in (up, "变"):
            assert shown(f"泡泡玛特财报 {word}为什么{way}") == [said["q3.pdf"]], (word, way)


def test_the_profit_that_fell_is_the_one_that_is_told(conn, site, settings):
    """谷歌：经营利润涨了三成，净利润跌了四分之一，亏在手里的股票上。问「利润为什么下降」，讲的是净利润：摆经营利润、
    净利润两行和中间那一行，接着是公司怎么解释的，不再带上利润表上挨着的几行。问为什么增长、为什么变的，讲经营利润。"""
    rows = ("（人民币千元） | 2026年 | 2025年", "--- | --- | ---", "收入 | 5,000,000 | 4,000,000",
            "营业成本 | (3,000,000) | (2,600,000)", "经营溢利 | 1,200,000 | 900,000",
            "其他收益净额 | (500,000) | 100,000", "利息开支 | (40,000) | (30,000)",
            "所得税前溢利 | 660,000 | 970,000", "所得税费用 | (160,000) | (150,000)", "期内溢利 | 500,000 | 820,000")
    sold = "经营溢利由去年同期的人民币 9 亿元增加至人民币 12 亿元，主要由于新开了门店。"
    lost = "其他收益净额由去年同期的人民币 1 亿元减少人民币 6 亿元，主要由于持有的上市公司股票跌价。"
    text = "\n\n".join((
        "## 合并利润表", "\n".join(f"| {row} |" for row in rows), "## 经营溢利", sold,
        "## 门店", "门店的陈列按季节更换，换下来的旧款打折卖。" * 60, "## 其他收益净额", lost))
    plain = site.runner
    site.runner = lambda *args, **more: replace(plain(*args, **more), body_md=text)
    site.rows = site.rows[:1]
    site.crawl(conn)
    sources = enabled_sources(load_sources(settings.sources_path))
    scope = Scope(source_ids=[source.id for source in sources])

    def shown(words: str) -> list[str]:
        top = retrieval.search_fragments(conn, words, scope, sources, limit=20).fragments[0]
        lines = ("".join(said for said, look in line if look != "rest") for line in excerpt(top, (), filing=True).lines)
        return [line for line in lines if line]

    fell = shown("泡泡玛特财报 利润为什么下降")
    assert [line.partition("：")[0] for line in fell[1:-1]] == ["经营溢利", "其他收益净额", "期内溢利"]
    assert fell[0].startswith("（人民币千元") and fell[-1] == lost
    assert shown("泡泡玛特财报 净利润为什么下降") == fell
    assert shown("泡泡玛特财报 利润为什么增长") == shown("泡泡玛特财报 利润为什么变") == [sold]


def test_free_cash_flow_that_is_not_reported_is_shown_as_its_two_parts(conn, site, settings):
    """公司自己不报自由现金流：摆现金流量表上的经营活动现金流、资本开支两行。风险提示里提了一句的不算报了。
    问「现金流怎么样」，先摆经营活动现金流那一行。"""
    rows = ("（人民币千元） | 2026年 | 2025年", "--- | --- | ---", "经营活动产生的现金流量净额 | 900,000 | 1,300,000",
            "收回投资收到的现金 | 70,000 | 40,000", "购建固定资产支付的现金 | (820,000) | (310,000)",
            "投资活动产生的现金流量净额 | (750,000) | (270,000)")
    text = "\n\n".join((
        "## 前瞻性陈述", "风险包括汇率变动、可用的流动资金和自由现金流，可能对现金流量产生不利影响。",
        "## 门店", "门店的陈列按季节更换，换下来的旧款打折卖。" * 60,
        "## 合并现金流量表", "\n".join(f"| {row} |" for row in rows)))
    plain = site.runner
    site.runner = lambda *args, **more: replace(plain(*args, **more), body_md=text)
    site.rows = site.rows[:1]
    site.crawl(conn)
    sources = enabled_sources(load_sources(settings.sources_path))
    scope = Scope(source_ids=[source.id for source in sources])

    def shown(words: str) -> list[str]:
        top = retrieval.search_fragments(conn, words, scope, sources, limit=20).fragments[0]
        lines = ("".join(said for said, look in line if look != "rest") for line in excerpt(top, (), filing=True).lines)
        return [line.partition("：2")[0] for line in lines if line]

    parts = ["（人民币千元）", "经营活动产生的现金流量净额", "购建固定资产支付的现金"]
    assert shown("泡泡玛特财报 自由现金流") == parts
    assert shown("泡泡玛特财报 现金流怎么样")[:2] == parts[:2]


def test_a_ratio_that_is_not_reported_is_shown_as_the_two_rows_behind_it(conn, site, settings):
    """最近一份没写资产负债率、净利率：摆资产总额、负债总额，收入、净利润。前一份写着资产负债率的，接着摆。"""
    def table(name, *rows):
        return "\n".join((f"| （人民币千元） | {name} |", "| --- | --- | --- |", *(f"| {row} |" for row in rows)))

    books = "\n\n".join((
        "## 合并利润表", table(
            "2026年 | 2025年", "收入 | 5,000,000 | 4,000,000", "营业成本 | 3,000,000 | 2,500,000",
            "毛利 | 2,000,000 | 1,500,000", "所得税费用 | 300,000 | 200,000", "净利润 | 900,000 | 700,000"),
        "## 合并资产负债表", table(
            "2026年9月30日 | 2025年12月31日", "存货 | 600,000 | 500,000", "资产总额 | 8,000,000 | 7,000,000",
            "应付账款 | 900,000 | 800,000", "负债总额 | 4,400,000 | 3,700,000")))
    own = "截至2025年12月31日，本集团的资产负债率为52.9%，较上一年末下降1.2个百分点。"
    told = {"q3.pdf": books, "fy.pdf": "## 财务状况\n\n" + own}
    plain = site.runner

    def runner(*args, **more):
        name = more["url"].rsplit("/", 1)[-1]
        return replace(plain(*args, **more), body_md=told.get(name, "## 业务回顾\n\n这一期没有变化。"))

    site.runner = runner
    site.rows.append(site.row("二零二五年全年業績公告", "末期業績", "25/03/2026 12:00", "fy.pdf"))
    site.crawl(conn)
    sources = enabled_sources(load_sources(settings.sources_path))
    scope = Scope(source_ids=[source.id for source in sources])

    def first(words) -> list[str]:
        listed = retrieval.search_fragments(conn, words, scope, sources, limit=20).fragments
        return [excerpt(item, (), filing=True).text for item in listed if item.asked]

    assert first("泡泡玛特财报 负债率") == [
        "（人民币千元）\n资产总额：2026年9月30日 8,000,000；2025年12月31日 7,000,000\n"
        "负债总额：2026年9月30日 4,400,000；2025年12月31日 3,700,000", own]
    assert first("泡泡玛特年报 资产负债率") == [own]
    assert first("泡泡玛特财报 净利率") == [
        "（人民币千元）\n收入：2026年 5,000,000；2025年 4,000,000\n净利润：2026年 900,000；2025年 700,000"]
    turned = ["（人民币千元）\n营业成本：2026年 3,000,000；2025年 2,500,000\n"
              "存货：2026年9月30日 600,000；2025年12月31日 500,000"]
    assert first("泡泡玛特财报 存货周转天数") == first("泡泡玛特财报 存货周转为什么变慢") == turned


def test_a_reported_ratio_is_followed_by_why_the_profit_changed(conn, site, settings):
    """A 股的净资产收益率是表里的一行，不说为什么变：问为什么的，接着摆净利润为什么变。"""
    reason = "2026年第三季度净利润为600,000千元，同比下降25%，主要由于新开门店的租金增加。"
    text = "\n\n".join((
        "## 主要会计数据", "| （人民币千元） | 2026年第三季度 | 2025年第三季度 |\n| --- | --- | --- |\n"
        "| 收入 | 5,000,000 | 4,000,000 |\n| 净利润 | 600,000 | 800,000 |\n| 加权平均净资产收益率（%） | 2.1 | 3.4 |",
        "## 经营回顾", reason))
    plain = site.runner
    site.runner = lambda *args, **more: replace(plain(*args, **more), body_md=text)
    site.crawl(conn)
    sources = enabled_sources(load_sources(settings.sources_path))

    def first(words) -> str:
        listed = retrieval.search_fragments(conn, words, Scope(source_ids=[one.id for one in sources]), sources)
        return next(excerpt(item, (), filing=True).text for item in listed.fragments if item.asked)

    row = "加权平均净资产收益率（%）：2026年第三季度 2.1；2025年第三季度 3.4"
    assert row in first("泡泡玛特财报 ROE") and reason not in first("泡泡玛特财报 ROE")
    said = first("泡泡玛特财报 ROE为什么下降")
    assert row in said and reason in said


def test_debt_is_shown_in_every_place_it_stands_on_the_balance_sheet(conn, site, settings):
    """问有息负债、欠了多少钱：资产负债表上流动、非流动的借款各一行，都摆，写清楚是哪一块的。"""
    rows = ("（人民币千元） | 2026年 | 2025年", "--- | --- | ---", "货币资金 | 90,000 | 80,000", "非流动负债 |  | ",
            "借款 | 25,000 | 18,000", "租赁负债 | 5,000 | 3,000", "流动负债 |  | ", "应付票据 | 7,000 | 6,000",
            "借款 | 9,000 | 4,000", "负债总额 | 46,000 | 31,000")
    text = "\n\n".join((
        "## 融资成本", "借款利息较去年同期增加，主要由于借款增加。", "## 门店", "门店的陈列按季节更换。" * 90,
        "## 简明综合财务状况表", "\n".join(f"| {row} |" for row in rows)))
    plain = site.runner
    site.runner = lambda *args, **more: replace(plain(*args, **more), body_md=text)
    site.rows = site.rows[:1]
    site.crawl(conn)
    sources = enabled_sources(load_sources(settings.sources_path))
    scope = Scope(source_ids=[source.id for source in sources])
    for words in ("泡泡玛特财报 有息负债", "泡泡玛特财报 欠了多少钱"):
        top = retrieval.search_fragments(conn, words, scope, sources, limit=20).fragments[0]
        lines = ("".join(said for said, look in line if look != "rest") for line in excerpt(top, (), filing=True).lines)
        assert [line.partition("：2")[0] for line in lines if line] == [
            "（人民币千元）", "非流动负债：", "借款", "流动负债：", "借款"]


def test_net_cash_that_is_not_reported_is_shown_as_what_is_held_and_owed(conn, site, settings):
    """问净现金、现金够不够还债：公司没报的，摆资产负债表上的现金、存款几行，再摆借款几行，不替公司减。"""
    rows = ("（人民币千元） | 2026年 | 2025年", "--- | --- | ---", "长期投资 | 70,000 | 60,000",
            "定期存款 | 12,000 | 9,000", "非流动资产总额 | 82,000 | 69,000", "受限制现金 | 3,000 | 2,000",
            "现金及现金等价物 | 50,000 | 40,000", "资产总额 | 140,000 | 120,000", "应付账款 | 8,000 | 7,000",
            "借款 | 25,000 | 18,000", "负债总额 | 46,000 | 31,000")
    text = "\n\n".join((
        "## 流动性", "我们保持充足的现金，应付经营需要。", "## 门店", "门店的陈列按季节更换。" * 90,
        "## 简明综合财务状况表", "\n".join(f"| {row} |" for row in rows)))
    plain = site.runner
    site.runner = lambda *args, **more: replace(plain(*args, **more), body_md=text)
    site.rows = site.rows[:1]
    site.crawl(conn)
    sources = enabled_sources(load_sources(settings.sources_path))
    scope = Scope(source_ids=[source.id for source in sources])
    for words in ("泡泡玛特财报 净现金", "泡泡玛特财报 现金够不够还债"):
        top = retrieval.search_fragments(conn, words, scope, sources, limit=20).fragments[0]
        lines = ("".join(said for said, look in line if look != "rest") for line in excerpt(top, (), filing=True).lines)
        assert [line.partition("：2")[0] for line in lines if line] == [
            "（人民币千元）", "定期存款", "现金及现金等价物", "借款"]


def test_who_the_largest_customer_is(conn, site, settings):
    """「谁」平时问的是哪位作者。财报里问最大的客户是谁，摆公司列的前五名客户。"""
    rows = ("前五名客户合计销售金额（元） | 1,456,480,950", "--- | ---",
            "前五名客户合计销售金额占年度销售总额比例 | 18.12%")
    text = "\n\n".join((
        "## 门店", "门店的陈列按季节更换，方便客户挑选。" * 90,
        "## 主要销售客户", "\n".join(f"| {row} |" for row in rows)))
    plain = site.runner
    site.runner = lambda *args, **more: replace(plain(*args, **more), body_md=text)
    site.rows = site.rows[:1]
    site.crawl(conn)
    sources = enabled_sources(load_sources(settings.sources_path))
    scope = Scope(source_ids=[source.id for source in sources])
    top = retrieval.search_fragments(conn, "泡泡玛特财报 最大的客户是谁", scope, sources, limit=20).fragments[0]
    assert "18.12%" in excerpt(top, (), filing=True).text


ABOUT_ITSELF = {
    "第三节 管理层讨论与分析 › 一、报告期内公司从事的业务情况":
        "公司主要从事潮流玩具的设计和销售，收入主要来自自营门店和线上商店。",
    "第三节 管理层讨论与分析 › 三、报告期内核心竞争力分析":
        "1、形象优势\n\n公司签下的形象由自己的设计师长期打磨，别家难以复制。",
    "第三节 管理层讨论与分析 › 六、公司关于公司未来发展的讨论与分析 › （一）行业格局和趋势":
        "公司的主要竞争对手包括青石玩具、绿叶积木，行业竞争加剧。",
    "第三节 管理层讨论与分析 › 六、公司关于公司未来发展的讨论与分析 › （二）公司发展战略":
        "公司将坚持少而精，把新店开到海外的大城市。",
    "第三节 管理层讨论与分析 › 六、公司关于公司未来发展的讨论与分析 › （四）可能面对的风险":
        "1、形象过气的风险\n\n如果一个形象不再受欢迎，存货可能卖不掉，影响公司的利润。",
}


def _annual_that_tells(site, **said: str) -> None:
    """年报写着五样，中间隔着别的章；三季报光有表，外加沾边的一行「一般风险准备」。said：标题末尾几个字的那一章换成别的。"""
    plain = site.runner

    def runner(*args, **more):
        result = plain(*args, **more)
        if more["url"].endswith("fy.pdf"):
            filler = "门店的陈列按季节更换，店员每月培训一次。" * 40
            told = {name: next((text for last, text in said.items() if name.endswith(last)), text)
                    for name, text in ABOUT_ITSELF.items()}
            chapters = (f"## {name}\n\n{text}\n\n## 门店管理 › {at}\n\n{filler}"
                        for at, (name, text) in enumerate(told.items()))
            return replace(result, body_md="\n\n".join(chapters))
        return replace(result, body_md=result.body_md + "\n| 一般风险准备 | 1,472 | 1,524 |\n")

    site.runner = runner
    site.rows.append(site.row("二零二五年全年業績公告", "末期業績", "25/03/2026 12:00", "fy.pdf"))


def _in_its_words(conn, settings, words: str, **within) -> list[str] | None:
    """没提「财报」的搜索，第一页摆的那一两段公司自己的话；通读过、没有像样的是 None。"""
    sources = enabled_sources(load_sources(settings.sources_path))
    scope = replace(Scope(source_ids=[source.id for source in sources]), **within)
    query = retrieval.analyze(conn, words, sources, company_rows=load_company_rows(conn), literal=True)
    found = retrieval.in_its_words(conn, query, scope, retrieval.official_ids(sources))
    return found and [excerpt(one, (), filing=True).text for one in found]


def test_a_plain_search_puts_the_company_after_three_authors(conn, site, settings):
    """没提「财报」的，来看的是作者怎么讲；公司自己怎么讲的那一段，跟在作者的三段后面。"""
    _annual_that_tells(site)
    site.crawl(conn)
    for at, seen in enumerate((
            "泡泡玛特的竞争对手是谁，要看小孩长大以后还买不买", "真正和泡泡玛特竞争的对手是游乐园，抢的是周末",
            "我不认为泡泡玛特有竞争对手，二手价说明了一切", "机器人商店铺开以后，泡泡玛特的对手连机场都进不去",
            "设计师签给谁，谁就是泡泡玛特的竞争对手")):
        rest = "".join(chr(0x4E00 + (at * 7919 + k * 104729) % 20000) for k in range(300))
        _article(conn, settings, f"潮玩{at}", f"{rest}。{seen}。")
    year = _ids(conn)["2025-12-31:FY"]
    rivals, risk = [text for name, text in ABOUT_ITSELF.items() if name.endswith(("格局和趋势", "可能面对的风险"))]

    def page(**params) -> list[tuple[bool, str]]:
        """摆出来的几段：（是不是公司的那份年报, 先摆的字）。"""
        with TestClient(create_app(settings)) as client:
            html = client.get("/search", params=params).text
        return [(f"/articles/{year}" in one, re.sub("<[^>]+>", "", one))
                for one in re.findall(r'<li class="said"[\s\S]*?</li>', html)]

    listed = page(q="泡泡玛特的竞争对手是谁")
    assert [filed for filed, _said in listed[:5]] == [False, False, False, True, False] and rivals in listed[3][1]
    assert sum(filed for filed, _said in listed) == 1
    # 点了作者的不加。
    assert not any(filed for filed, _said in page(q="泡泡玛特的竞争对手是谁", author="方伟"))

    def own(words: str) -> list[str]:
        return _in_its_words(conn, settings, words)

    assert own("泡泡玛特的竞争对手") == own("泡泡玛特 绿叶积木 竞争") == [rivals]
    assert own("泡泡玛特最大的风险是什么") == [risk.replace("\n\n", "\n")]
    # 「有哪些」「强吗」没有另外问别的。
    for words in ("泡泡玛特面临哪些竞争对手", "讲讲泡泡玛特的竞争对手，强不强", "泡泡玛特的竞争对手厉害吗"):
        assert own(words) == [rivals], words
    # 没问这些、几家不是拿来比的、问的是作者怎么看、还问了它没讲到的。
    assert not any(map(own, ("泡泡玛特", "腾讯投资泡泡玛特的竞争对手", "方伟说的泡泡玛特竞争对手",
                             "泡泡玛特在美国的竞争对手")))


def test_a_plain_search_for_a_number_shows_where_the_latest_report_gives_it(conn, site, settings):
    """没提「财报」，只写一个数的（「泡泡玛特 毛利率」）：作者写到的多半是前两年的，摆最近的财报里报它的那一处。

    别处找得到公司自己的话的，不拿数来顶。问为什么变的，写着原因才摆；没报这一样的不摆，英文的句子要报了这个数才摆。
    """
    def books(sales: str, cost: str, stock: str) -> str:
        rows = ("（人民币千元） | 2026年 | 2025年", "--- | --- | ---", f"收入 | {sales}", f"营业成本 | {cost}",
                f"存货 | {stock}", "会员费收入 | 90,000 | 70,000", "期内溢利 | 910,000 | 720,000")
        return "\n".join(f"| {row} |" for row in rows)

    better, worse = (
        f"毛利率由去年同期的 {before}% {way}至 {after}%，主要由于{why}。" for before, way, after, why in (
            ("40.0", "上升", "42.0", "换了便宜的伞骨"), ("45.0", "下降", "41.0", "旺季打折卖了旧款")))
    english = "The gross margin was 42.0% in the quarter, up from the 40.0% of the year before."
    staff = "于2026年9月30日，本集团有 8,204 名雇员。"
    told = {
        "q3.pdf": [books("5,000,000 | 4,000,000", "2,900,000 | 2,400,000", "812,000 | 610,000"), better, staff],
        "h1.pdf": [books("3,000,000 | 3,100,000", "1,770,000 | 1,705,000", "777,000 | 590,000"), worse]}
    plain = site.runner

    def runner(*args, url, **more):
        filler = "门店的陈列按季节更换，店员每月培训一次。" * 40
        chapters = (f"## 第{at}节\n\n{part}\n\n## 门店管理 › {at}\n\n{filler}"
                    for at, part in enumerate(told[url.rsplit("/", 1)[-1]], 1))
        return replace(plain(*args, url=url, **more), body_md="\n\n".join(chapters))

    def crawled(*companies) -> None:
        conn.execute("DELETE FROM articles WHERE source_id = %s", (SOURCE,))
        conn.commit()
        site.crawl(conn, companies=(COMPANY, *companies))

    def own(words: str) -> list[str]:
        return _in_its_words(conn, settings, words)

    site.runner = runner
    crawled()
    assert own("泡泡玛特 毛利率") == own("泡泡玛特的毛利率是多少") == own("泡泡玛特 毛利率为什么上升") == [better]
    assert own("泡泡玛特 员工人数") == [staff]
    stock, = own("泡泡玛特 存货")
    assert "存货：2026年 812,000；2025年 610,000" in stock
    sales, = own("泡泡玛特 收入")
    assert "收入：2026年 5,000,000；2025年 4,000,000" in sales and "期内溢利：2026年 910,000" in sales
    assert own("泡泡玛特 门店") == own("方伟 泡泡玛特 毛利率") == []
    # 问一个数、公司没报的，是 None：文件里碰巧写着这几个字的几段也往后放（_with_its_words）。问为什么、说明什么的，答案
    # 不是一个数，没有写着原因的就不另外摆，页面照旧。
    for words in ("泡泡玛特 研发费用", "泡泡玛特 会员续费率"):
        assert own(words) is None, words
    for words in ("泡泡玛特 存货为什么增加", "泡泡玛特 收入为什么增长", "泡泡玛特 研发费用下降说明什么"):
        assert own(words) == [], words
    asked = "泡泡玛特的会员费贵吗"
    assert ["会员费收入：2026年 90,000" in said for said in own(asked)] == [True]
    # 有公司自己讲它的话的，先摆：小标题就叫它的，写成一句话问、去掉虚词才找到的，都不拿一行数来顶。
    newest, company = _filed(conn)["泡泡玛特", "2026-09-30:Q"]
    in_their_words.save(conn, on_subjects.TABLE, on_subjects.KIND, {
        "company_id": company, "version": 1, "filings": [newest], "status": "ok", "stats": {}, "words": [
            {"name": name, "article_id": newest, "ord": 40, "title": "", "text": "", "said": staff, "zh": ""}
            for name in ("业务：毛利率", "业务：会员")]})
    assert own("泡泡玛特 毛利率") == own(asked) == [staff]
    conn.execute(f"DELETE FROM {on_subjects.TABLE}")

    # 两家一起问的，一家摆一段，不会两段都是头一家的。
    crawled(Company("腾讯", "hk", "00700", "7609", date(2026, 1, 1)))
    both = _filed(conn)
    sources, rows = enabled_sources(load_sources(settings.sources_path)), load_company_rows(conn)
    query = retrieval.analyze(conn, "泡泡玛特和腾讯谁更赚钱", sources, company_rows=rows)
    found = retrieval.in_its_words(
        conn, query, Scope(source_ids=[source.id for source in sources]), retrieval.official_ids(sources))
    assert [one.article_id for one in found] == [both[name, "2026-09-30:Q"][0] for name in ("泡泡玛特", "腾讯")]

    # 几份都只报营业成本，没报毛利率：点名要看财报的摆营业成本。没点名的，写着占收入几成的才摆，减一下就是毛利率；只有
    # 多少钱的不摆，拿它顶毛利率，读者还得自己去找收入。说了是哪一季的，一样。
    sheet = f"### 合并利润表\n\n{books('2,000,000 | 1,877,000', '1,160,000 | 1,126,000', '812,000 | 610,000')}"
    for cost, there in (("营业成本占收入百分比由去年同期的 60.0% 减少至 58.0%，主要由于换了便宜的伞骨。", True),
                        ("营业成本由去年同期的人民币 11.3 亿元增加至人民币 11.6 亿元，主要由于多开了门店。", False)):
        told = dict.fromkeys(told, [sheet, cost])
        crawled()
        assert own("泡泡玛特 毛利率") == own("泡泡玛特三季度毛利率") == ([cost] if there else None)
        assert _asked_for(conn, settings, "泡泡玛特财报 毛利率")[0][1] == cost
    # 英文的句子，报了这个数的摆，光写到它的不摆；表格的行名配着中文，摆。
    for line, there in ((english, True), ("Gross margin depends on the discounts we offer in the busy season.", False)):
        told = dict.fromkeys(told, [line])
        crawled()
        assert own("泡泡玛特 毛利率") == ([line] if there else None)
        assert _asked_for(conn, settings, "泡泡玛特财报 毛利率")[0][1] == line
    table = ("（in millions〔百万美元〕） | 2026 | 2025", "--- | --- | ---", "Gross margin〔毛利率〕 | 42.0% | 40.0%")
    told = dict.fromkeys(told, ["\n".join(f"| {row} |" for row in table)])
    crawled()
    assert "Gross margin〔毛利率〕：2026 42.0%；2025 40.0%" in own("泡泡玛特 毛利率")[0]


def test_a_number_only_a_table_gives_comes_with_the_line_above_it(conn, site, settings):
    """「京东物流利润」：财报里没有一句话说它，表上「经营利润：」下面一行一块业务。行上只有业务的名字，单看不知道是收入还是
    利润，上面那一行一起摆。"""
    rows = ("（人民币百万元） | 2026年 | 2025年", "--- | --- | ---",
            "收入 | |", "积木 | 1,517 | 1,420", "毛绒玩具 | 9,000 | 6,100",
            "经营利润 | |", "积木 | 1,088 | 940", "毛绒玩具 | 2,100 | 950")
    plain = site.runner
    site.runner = lambda *args, **more: replace(
        plain(*args, **more), body_md="## 分部资料\n\n" + "\n".join(f"| {row} |" for row in rows))
    site.crawl(conn)
    for words, above, line in (("积木利润", "经营利润：", "积木：2026年 1,088；2025年 940"),
                               ("积木收入", "收入：", "积木：2026年 1,517；2025年 1,420"),
                               ("毛绒玩具赚多少", "经营利润：", "毛绒玩具：2026年 2,100；2025年 950")):
        told = _in_its_words(conn, settings, f"泡泡玛特{words}")[0].split("\n")
        assert told[0] == "（人民币百万元）" and line in told, (words, told)
        assert [one for one in told[:told.index(line)] if one.endswith("：")][-1] == above, (words, told)


def test_what_is_not_reported_is_not_answered_by_another_number(conn, site, settings):
    """只报了积木卖了多少的：问它赚多少、毛利率多少，不拿收入来顶；问占收入几成的，先摆卖了多少。问中国收入多少，看按
    地区分的那张表，「零售店」那一行只是中国的一条渠道。"""
    tables = {
        "合并利润表": ("收入 | 11,026 | 7,050", "营业成本 | 3,000 | 2,500", "毛利 | 8,026 | 4,550",
                  "所得税费用 | 300 | 200", "净利润 | 900 | 700"),
        "按产品划分的收入": ("收入 | |", "积木 | 1,517 | 1,420", "毛绒玩具 | 9,000 | 6,100"),
        "按渠道划分的收入": ("中国：零售店 | 5,084 | 4,406", "中国：线上 | 1,833 | 1,120"),
        "按地区划分的收入": ("中国 | 8,283 | 6,700", "美洲 | 2,265 | 230", "欧洲 | 478 | 120")}
    plain = site.runner
    site.runner = lambda *args, **more: replace(plain(*args, **more), body_md="\n\n".join(
        f"## {name}\n\n" + "\n".join(
            f"| {row} |" for row in ("（人民币百万元） | 2026年 收入 | 2025年 收入", "--- | --- | ---", *rows))
        for name, rows in tables.items()))
    site.crawl(conn)

    def own(words: str) -> list[str]:
        return _in_its_words(conn, settings, f"泡泡玛特{words}")

    assert own("积木利润") is own("积木毛利率") is own("积木赚了多少") is None
    # 表里的行名四个字以上的照行名找（「iPhone 销量」）：没报卖了多少个，也不拿卖了多少钱来顶。
    assert own("毛绒玩具销量") is own("一年卖多少毛绒玩具") is None
    for words in ("积木收入", "积木收入占比"):
        assert "积木：2026年 收入 1,517；2025年 收入 1,420" in own(words)[0].split("\n"), words
    assert {"中国：2026年 收入 8,283；2025年 收入 6,700", "美洲：2026年 收入 2,265；2025年 收入 230"} <= set(
        own("中国收入")[0].split("\n"))


def _printed(site, **bodies: str) -> None:
    """哪一份财报写着什么：q3、h1 是列好的两份，fy、q1 是同一天发的年报和一季报，年报晚几个小时。"""
    plain = site.runner
    site.runner = lambda *args, url, **more: replace(
        plain(*args, url=url, **more), body_md=bodies[url.rsplit("/", 1)[-1].partition(".")[0]])
    site.rows += [row for name, row in (
        ("fy", site.row("二零二五年全年業績公告", "末期業績", "25/04/2026 18:00", "fy.pdf")),
        ("q1", site.row("二零二六年第一季度業績公告", "季度業績", "25/04/2026 12:00", "q1.pdf"))) if name in bodies]


def _table(*rows: str, columns: str = "2026年 | 2025年") -> str:
    return "\n".join(f"| {row} |" for row in (f"（人民币百万元） | {columns}", "--- | --- | ---", *rows))


def test_a_whole_year_is_answered_by_the_annual_report(conn, site, settings):
    """「泡泡玛特一年赚多少」要的是整年的数，不拿最近一季的来答。没说是一年的，还是给最近一期的；年报里没有的，也看最近的。"""
    def made(sales: str, profit: str, *rows: str) -> str:
        return "## 合并利润表\n\n" + _table(f"收入 | {sales}", "营业成本 | 300 | 250", "所得税费用 | 30 | 20",
                                       f"净利润 | {profit}", *rows)

    _printed(site, q3=made("1,390 | 870", "310 | 180", "会员费收入 | 9 | 7"), h1=made("2,640 | 1,710", "590 | 360"),
             fy=made("3,712 | 2,604", "845 | 612", "手办收入 | 1,130 | 986"))
    site.crawl(conn, companies=(COMPANY, Company("腾讯", "hk", "00700", "7609", date(2026, 1, 1))))
    filed = _filed(conn)
    sources, rows = enabled_sources(load_sources(settings.sources_path)), load_company_rows(conn)

    def told_by(words: str) -> list[int]:
        query = retrieval.analyze(conn, words, sources, company_rows=rows)
        scope = Scope(source_ids=[source.id for source in sources])
        found = retrieval.in_its_words(conn, query, scope, retrieval.official_ids(sources))
        return [one.article_id for one in found]

    (year, _), (now, _) = (filed["泡泡玛特", period] for period in ("2025-12-31:FY", "2026-09-30:Q"))
    for words in ("一年赚多少", "一年能赚多少钱", "近一年利润", "年收入", "一年卖多少钱", "一年手办收入"):
        assert told_by(f"泡泡玛特{words}") == [year], words
    for words in ("赚了多少", "利润", "收入", "一年会员费收入"):
        assert told_by(f"泡泡玛特{words}") == [now], words
    # 两家一起问的，一家一份，不会两段都是头一家的。
    both = [year, filed["腾讯", "2025-12-31:FY"][0]]
    assert told_by("泡泡玛特和腾讯一年赚多少") == told_by("泡泡玛特和腾讯年收入") == both


def test_a_product_that_is_an_alias_of_the_company_is_not_the_whole_company(conn, site, settings):
    """「微信收入」不拿整个腾讯收了多少来答：产品名登记成了公司的别名，要的还是它自己的数。"""
    books = "## 合并利润表\n\n" + _table("收入 | 1,390 | 870", "营业成本 | 300 | 250", "净利润 | 310 | 180")
    parts = "\n\n## 分产品收入\n\n" + _table(
        "THE MONSTERS | 418 | 38.5%", "MOLLY | 251 | 20.1%", columns="收入 | 同比增长")
    row = "THE MONSTERS：收入 418；同比增长 38.5%"
    for text, told in ((books, False), (books + parts, True)):
        conn.execute("DELETE FROM articles WHERE source_id = %s", (SOURCE,))
        conn.commit()
        _printed(site, q3=text, h1=text)
        site.crawl(conn)
        for words in ("LABUBU收入", "拉布布收入多少", "泡泡玛特LABUBU收入"):
            own = _in_its_words(conn, settings, words)
            assert row in own[0].split("\n") if told else own is None, own
    assert "收入：2026年 1,390；2025年 870" in _in_its_words(conn, settings, "泡泡玛特收入")[0]


def test_how_many_it_sells_is_its_own_row_in_the_annual_report(conn, site, settings):
    """「泡泡玛特销量」：年报那张产销量表的合计。三季报里写的是整个行业卖了多少。"""
    market = "## 市场\n\n中国潮流玩具行业总销量为 1.50 亿件，同比增长 5%。\n\n" + _table("研发人员的数量 | 120 | 100")
    counted = "| （件） | 生产量 | 销售量 |\n| --- | --- | --- |\n| 手办 | 700 | 690 |\n| 毛绒 | 1,000 | 980 |\n" \
              "| 合计 | 1,700 | 1,670 |"
    _printed(site, q3=market, h1=market, fy=f"## 产销情况\n\n{counted}")
    site.crawl(conn)

    def own(words: str) -> list[str] | None:
        return _in_its_words(conn, settings, f"泡泡玛特{words}")

    for words in ("销量", "产量", "一年卖多少件", "2025年销量", "一年销量多少"):
        assert "合计：生产量 1,700；销售量 1,670" in own(words)[0].split("\n"), words
    assert "手办：生产量 700；销售量 690" in own("手办销量")[0].split("\n")
    # 没有盲盒这一行，合计还有用；「多少」不拿研发人员的数量来答。
    for words in ("一年卖多少盲盒", "一年卖多少个盲盒"):
        assert "合计：生产量 1,700；销售量 1,670" in own(words)[0].split("\n"), words
    assert own("一年开多少盲盒") is None
    # 只写交付了多少、出了多少货的，那就是它的销量。
    shipped = "报告期内，公司的玩具出货量达到 1,200 万件，同比增长 20%。"
    conn.execute("DELETE FROM articles WHERE source_id = %s", (SOURCE,))
    conn.commit()
    _printed(site, q3=market, h1=f"## 经营\n\n{shipped}")
    site.rows = site.rows[:2]
    site.crawl(conn)
    assert own("销量") == [shipped]


def test_reports_out_on_the_same_day_go_by_the_period(conn, site, settings):
    """年报和一季报常在同一天发，一季报说的是后面的事：问毛利率，先看它。"""
    first, whole = (f"毛利率由去年同期的 {before}% 上升至 {after}%，主要由于换了便宜的伞骨。"
                    for before, after in (("40.0", "42.0"), ("38.0", "41.0")))
    _printed(site, q1=f"## 毛利\n\n{first}", fy=f"## 毛利\n\n{whole}")
    site.rows = site.rows[2:]
    site.crawl(conn)
    assert _in_its_words(conn, settings, "泡泡玛特毛利率") == [first]
    assert _in_its_words(conn, settings, "泡泡玛特一年毛利率") == [whole]


def test_a_region_that_only_says_how_fast_it_grew_gives_the_table(conn, site, settings):
    """问美洲收入，有一句只说涨了 52%，先给写着是多少的那张表；问涨了多少的，那一句正好。"""
    grew = "美洲收入同比增长 52%，主要由于新开了门店。"
    whole = _table("收入 | 11,026 | 8,310", "营业成本 | 3,000 | 2,500", "所得税费用 | 300 | 200", "净利润 | 900 | 700")
    parts = _table("中国 | 8,283 | 6,700", "美洲 | 2,265 | 1,490", "欧洲 | 478 | 120",
                   columns="2026年 收入 | 2025年 收入")
    _printed(site, q3=f"## 合并利润表\n\n{whole}\n\n## 美洲\n\n{grew}\n\n## 按地区划分的收入\n\n{parts}")
    site.rows = site.rows[:1]
    site.crawl(conn)
    said, = _in_its_words(conn, settings, "泡泡玛特美洲收入")
    assert "美洲：2026年 收入 2,265；2025年 收入 1,490" in said.split("\n")
    assert _in_its_words(conn, settings, "泡泡玛特美洲收入增长多少") == [grew]


def test_other_businesses_are_not_the_whole_company(conn, site, settings):
    """「其他业务赚了多少」：没有哪一行叫「其他」的，不拿整个公司的利润来答。"""
    parts = _table("经营利润 | |", "手办 | 4,420 | 3,300", "其他业务 | 1,012 | 1,109")
    for table, there in ((parts, True), (_table("经营利润 | 5,432 | 4,409", "净利润 | 3,310 | 2,180"), False)):
        conn.execute("DELETE FROM articles WHERE source_id = %s", (SOURCE,))
        conn.commit()
        _printed(site, q3=f"## 分部资料\n\n{table}", h1=f"## 分部资料\n\n{table}")
        site.crawl(conn)
        own = _in_its_words(conn, settings, "泡泡玛特其他业务赚了多少")
        assert "其他业务：2026年 1,012；2025年 1,109" in own[0].split("\n") if there else own is None, own


def test_a_number_asked_for_one_quarter_comes_first(conn, site, settings):
    """「泡泡玛特三季度毛利率多少」要的是一个数：先摆公司那一期自己报的，后面的作者里写那一期的在前。

    2022 年写三季度的，字字都对得上，说的是另一年。没说哪一期、没问多少的，照旧跟在三位作者后面。
    """
    lately = "毛利率由去年同期的 40.0% 上升至 42.0%，主要由于换了便宜的伞骨。"
    before = "毛利率由去年同期的 45.0% 下降至 41.0%，主要由于旺季打折卖了旧款。"
    plain = site.runner
    site.runner = lambda *args, url, **more: replace(
        plain(*args, url=url, **more), body_md=f"## 毛利\n\n{lately if url.endswith('q3.pdf') else before}")
    site.crawl(conn)
    for number, (year, seen) in enumerate((
            (2022, "泡泡玛特三季度的毛利率掉了不少，打折的多了"), (2022, "三季度泡泡玛特毛利率多少，看打不打折"),
            (2023, "泡泡玛特三季度毛利率又回来了"), (2026, "泡泡玛特三季度卖的多是新款，没有打折，毛利率不错"),
            (2024, "泡泡玛特三季度的毛利率，仓库里的旧款说了算"))):
        rest = "".join(chr(0x4E00 + (number * 7919 + k * 104729) % 20000) for k in range(300))
        _article(conn, settings, f"潮玩{number}", f"{rest}。{seen}。", at=(year, 11, 25))
    ids = _ids(conn)
    page = partial(_first_page, settings, ids)
    for words in ("泡泡玛特三季度毛利率多少", "泡泡玛特三季度毛利率", "泡泡玛特第三季度 毛利率"):
        assert page(words)[:2] == ["2026-09-30:Q", "2026"], words
    assert page("泡泡玛特上半年毛利率")[0] == "2026-06-30:H1"
    bare = page("泡泡玛特 毛利率")
    assert bare[3] == "2026-09-30:Q" and not set(bare[:3]) & set(ids)
    # 没报毛利率、只写着成本占收入几成的，要减一下才是：跟在作者后面。
    lately = before = "营业成本占收入百分比由去年同期的 60.0% 减少至 58.0%，主要由于换了便宜的伞骨。"
    conn.execute("DELETE FROM articles WHERE source_id = %s", (SOURCE,))
    conn.commit()
    site.crawl(conn)
    assert _first_page(settings, _ids(conn), "泡泡玛特三季度毛利率多少")[3] == "2026-09-30:Q"


def _first_page(settings, ids: Mapping[str, int], words: str) -> list[str]:
    """搜索页一条条是什么：公司的文件写是哪一期的（ids 见 _ids），作者的文章写是哪一年 11 月 25 日登的。"""
    with TestClient(create_app(settings)) as client:
        html = client.get("/search", params={"q": words}).text
    return [next((name for name, number in ids.items() if f"/articles/{number}" in one), None)
            or re.search(r"\d{4}-11-25", one)[0][:4] for one in re.findall(r'<li class="said"[\s\S]*?</li>', html)]


def test_how_a_quarter_went_shows_that_report_and_then_the_authors(conn, site, settings):
    """「泡泡玛特三季度业绩」问的是做得怎么样：三季度那一份摆一段，下面是写那一季的文章，别的几期的财报不来占地方。
    点名要看财报的、问历年的，才一份份列。"""
    site.rows += [site.row("二零二五年全年業績公告", "末期業績", "25/03/2026 12:00", "fy.pdf"),
                  site.row("二零二五年第三季度業績公告", "季度業績", "18/11/2025 12:00", "q3-2025.pdf")]
    site.crawl(conn, companies=(replace(COMPANY, since=date(2025, 7, 1)),))
    for number, year in enumerate((2023, 2026, 2024)):
        rest = "".join(chr(0x4E00 + (number * 7919 + k * 104729) % 20000) for k in range(300))
        _article(conn, settings, f"潮玩{number}", f"{rest}。泡泡玛特三季度业绩不错，新店的客人多。", at=(year, 11, 25))
    ids = _ids(conn)
    page = partial(_first_page, settings, ids)
    for words in ("泡泡玛特三季度业绩", "泡泡玛特Q3业绩怎么样"):
        listed = page(words)
        assert listed[:2] == ["2026-09-30:Q", "2026"] and not set(listed[1:4]) & set(ids), words
    assert page("泡泡玛特三季度财报")[:2] == ["2026-09-30:Q", "2025-09-30:Q"]
    assert len(ids) == 4 and set(page("泡泡玛特历年业绩")[:4]) == set(ids)


def test_words_that_do_not_tell_are_left_out_of_a_plain_search(conn, site, settings):
    """满篇空话的、写的是英文的，搜「某某财报」才摆；没提财报的不拿来占一条。"""
    hollow = "公司将持续深化核心能力建设，不断巩固行业领先地位，全面推动高质量发展。"
    english = "Our main competitors include Bluestone Toys and Greenleaf Blocks, and competition is intense."
    _annual_that_tells(site, 公司发展战略=hollow, 行业格局和趋势=english)
    site.crawl(conn)
    sources = enabled_sources(load_sources(settings.sources_path))
    scope = Scope(source_ids=[source.id for source in sources])
    for words, said in {"发展战略": hollow, "竞争对手": english}.items():
        top = retrieval.search_fragments(conn, f"泡泡玛特财报 {words}", scope, sources).fragments[0]
        assert top.asked and excerpt(top, (), filing=True).text == said
        assert _in_its_words(conn, settings, f"泡泡玛特的{words}") == []


ROYALTY = "We collect a royalty from licensees on every plush toy they sell."


def _earns_from_three_lines(conn, site, settings) -> Callable[[str], list[str]]:
    """一份业绩公告，写着三块业务各收入多少，还有一段英文讲怎么收钱。返回的函数认出那几行是哪几块业务。"""
    def table(*rows: str) -> str:
        return "\n".join(f"| {row} |" for row in ("（人民币千元） | 2026年 | 2025年", "--- | --- | ---", *rows))

    lines = ("手办 | 3,000,000 | 2,400,000", "毛绒 | 1,500,000 | 1,000,000", "积木 | 500,000 | 600,000")
    books = table("收入 | 5,000,000 | 4,000,000", "营业成本 | 3,000,000 | 2,600,000", "期内溢利 | 900,000 | 720,000")
    text = "\n\n".join((
        "## 业务概览", "公司主要从事潮流玩具的设计和销售。", "## 授权", f"{ROYALTY} Building blocks are sold at cost.",
        "## 综合收益表", books, "## 收入", table(*lines, "收入总额 | 5,000,000 | 4,000,000"),
        "## 综合财务状况表", table("存货 | 700,000 | 500,000", "资产总额 | 9,000,000 | 8,000,000")))
    plain = site.runner
    site.runner = lambda *args, **more: replace(plain(*args, **more), body_md=text)
    site.rows = site.rows[:1]
    site.crawl(conn)
    return lambda said: [name for name in re.findall(r"(?m)^(.+?)：2026年", said)]


def test_where_the_money_comes_from(conn, site, settings):
    """问收入构成，或者怎么赚钱、公司只说了做什么的：按业务分的收入那几行，加起来正好是收入。"""
    names = _earns_from_three_lines(conn, site, settings)
    sources = enabled_sources(load_sources(settings.sources_path))
    scope = Scope(source_ids=[source.id for source in sources])

    def ahead(words: str) -> list[str]:
        found = retrieval.search_fragments(conn, words, scope, sources).fragments
        return [excerpt(item, (), filing=True).text for item in found if item.asked]

    whole = ["手办", "毛绒", "积木", "收入总额"]
    assert [names(said) for said in ahead("泡泡玛特财报 收入构成")] == [whole]
    does, rows = ahead("泡泡玛特财报 怎么赚钱")
    assert does == "公司主要从事潮流玩具的设计和销售。" and names(rows) == whole
    for words in ("泡泡玛特的收入构成", "泡泡玛特怎么赚钱"):
        assert [names(said) for said in _in_its_words(conn, settings, words)] == [whole]
    assert not _in_its_words(conn, settings, "泡泡玛特毛绒业务的收入构成")
    # 问的就是有哪几块的，报总收入的那一句答不上。
    for words in ("泡泡玛特除了手办还有什么收入", "泡泡玛特有哪些收入来源", "泡泡玛特的收入包括哪几部分"):
        assert [names(said) for said in _in_its_words(conn, settings, words)] == [whole], words


def test_how_it_makes_money_in_the_words_picked_for_the_company_page(conn, site, settings):
    """公司页「公司自述」挑好的几处里讲钱怎么来的那一处，比照规则找的清楚：英文的中文在上、原文在下，后面再摆收入那几行。"""
    names = _earns_from_three_lines(conn, site, settings)
    (article_id,) = _ids(conn).values()
    company = conn.execute("SELECT id FROM companies WHERE name_zh = '泡泡玛特'").fetchone()["id"]

    def pick(*words: tuple[str, str], of=in_their_words, name: str = "") -> None:
        in_their_words.save(conn, of.TABLE, of.KIND, {
            "company_id": company, "version": 1, "filings": [article_id], "status": "ok", "stats": {}, "words": [
                {"name": name, "article_id": article_id, "ord": 40, "title": "", "text": "", "said": said, "zh": zh}
                for said, zh in words]})

    def shown(words: str) -> list[str]:
        """每段先摆的：一张表，看是哪几块业务。"""
        return ["、".join(names(said)) or said for said in _in_its_words(conn, settings, words)]

    rows = "手办、毛绒、积木、收入总额"
    does = ("公司主要从事潮流玩具的设计和销售。", "")
    collects = (ROYALTY, "……授权商每卖出一个毛绒玩具，我们都收取一笔特许权使用费。")
    pick(collects, does)
    assert shown("泡泡玛特怎么赚钱") == shown("泡泡玛特的商业模式") == [ROYALTY, rows]
    assert shown("泡泡玛特为什么赚钱") == [ROYALTY, rows]  # 问的是两样，凭什么是它在赚没讲，钱怎么来的照样摆
    assert shown("泡泡玛特 毛绒 怎么赚钱") == [ROYALTY]
    assert shown("泡泡玛特 积木 怎么赚钱") == []  # 那一处没讲积木
    assert shown("泡泡玛特的收入构成") == [rows]
    with TestClient(create_app(settings)) as client:
        html = client.get("/search", params={"q": "泡泡玛特怎么赚钱"}).text
    first = re.search(r'<li class="said"[\s\S]*?</li>', html)[0]
    assert "<p>授权商每卖出一个毛绒玩具，我们都收取一笔特许权使用费。</p>" in first and "译文，附原文" in first
    assert first.index("授权商每卖出") < first.index(ROYALTY)

    # 头一处只说了做什么的，照规则也找不到，才看第二处；没配中文的、原文找不到了的，不摆。
    pick(does, collects)
    assert shown("泡泡玛特怎么赚钱") == [ROYALTY, rows]
    gone = ("We sell every toy to dealers.", "玩具都卖给经销商。")
    for words in ((does, does, collects), ((ROYALTY, ""),), (gone,)):
        pick(*words)
        assert shown("泡泡玛特怎么赚钱") == [rows]

    # 替「怎么赚钱」挑好的那几处（filings.on_subjects），说了谁付钱、按什么收的先用；没说的，在头一处也没说的时候用。
    at_cost = "Building blocks are sold at cost."
    pick((at_cost, "积木按成本价卖。"), of=on_subjects, name="生意")
    assert shown("泡泡玛特怎么赚钱") == [at_cost, rows] and shown("泡泡玛特 积木 怎么赚钱") == [at_cost]
    pick(collects, does)
    assert shown("泡泡玛特怎么赚钱") == [ROYALTY, rows]
    pick((at_cost, "积木按成本价卖给经销商。"), of=on_subjects, name="生意")
    assert shown("泡泡玛特怎么赚钱") == [at_cost, rows]


def _asked_for(conn, settings, words: str, **within) -> list[tuple[int, str, tuple[str, ...]]]:
    """点名要看财报的，最前面摆的几段：（哪一份, 摆出来的几句, 配的中文）。"""
    sources = enabled_sources(load_sources(settings.sources_path))
    scope = replace(Scope(source_ids=[source.id for source in sources]), **within)
    found = retrieval.search_fragments(conn, words, scope, sources, limit=20).fragments
    return [(one.article_id, excerpt(one, (), filing=True).text, one.zh) for one in found if one.asked]


def test_one_thing_is_found_in_the_words_picked_ahead(conn, site, settings, monkeypatch):
    """问一块业务，公司没有专讲它的一节、或者那一节是英文的：挑好存着、配好中文的几处里有讲它的，摆那一处。"""
    _earns_from_three_lines(conn, site, settings)
    (article_id,) = _ids(conn).values()
    company = conn.execute("SELECT id FROM companies WHERE name_zh = '泡泡玛特'").fetchone()["id"]
    at_cost = "Building blocks are sold at cost."

    def shown(words: str, *picked: tuple, table=in_their_words) -> list[str]:
        """只存着 picked 这几处的时候，搜 words 摆什么。一处是（小标题, 原话, 中文）。"""
        for module in (in_their_words, on_subjects, on_theses):
            conn.execute(f"DELETE FROM {module.TABLE}")
        in_their_words.save(conn, table.TABLE, table.KIND, {
            "company_id": company, "version": 1, "filings": [article_id], "status": "ok", "stats": {}, "words": [
                {"name": name, "article_id": article_id, "ord": 40, "title": "", "text": "", "said": said, "zh": zh}
                for name, said, zh in picked]} | ({"theses": []} if table is on_theses else {}))
        return _in_its_words(conn, settings, words)

    assert shown("泡泡玛特 积木") == []
    does = ("做什么", "公司主要从事潮流玩具的设计和销售。", "")
    for table in (in_their_words, on_subjects, on_theses):
        assert shown("泡泡玛特 积木", does, ("引流", at_cost, "……积木按成本价卖。"), table=table) == [at_cost]
    # 顺带数到的不算；「公司自述」的小标题写着它的算，「公司说」的标题是作者的看法，不算。
    listed = "公司设计、生产、销售手办和毛绒玩具，也有积木。"
    assert shown("泡泡玛特 积木", ("做什么", at_cost, listed)) == []
    assert shown("泡泡玛特 积木", ("积木", at_cost, listed)) == [at_cost]
    assert shown("泡泡玛特 积木", ("积木不赚钱", at_cost, listed), table=on_theses) == []
    # 替这一块业务挑的，不管写在第几个字都算；标着别的业务的不算。
    for part, found in (("业务：拼搭玩具、积木", [at_cost]), ("业务：毛绒", [])):
        assert shown("泡泡玛特 积木", (part, at_cost, listed), table=on_subjects) == found
        # 问这一块怎么赚钱，答的也是它；问它的对手，答的不是。
        assert shown("泡泡玛特的积木怎么赚钱", (part, at_cost, listed), table=on_subjects) == found
        assert shown("泡泡玛特的积木的竞争对手", (part, at_cost, listed), table=on_subjects) == []
        asked = _asked_for(conn, settings, "泡泡玛特财报 积木怎么赚钱")
        assert [said for _id, said, _zh in asked if at_cost in said] == found
    # 问的是财报里报的一个数，小标题就叫它的才摆；切成两个词的（「积木」「收入」），小标题里得连着写。问它增长的不摆。
    # 小标题对不上、报表里报着它的，摆报表里那几行。
    row = "积木：2026年 500,000；2025年 600,000"
    for asked, part, found in (
            ("员工", "业务：员工、伙伴", at_cost), ("员工", "业务：员工培训", ""), ("员工", "长处", ""),
            ("员工 增长", "业务：员工", ""), ("积木 增长", "业务：积木", row),
            ("积木收入", "业务：积木收入", at_cost), ("积木收入", "业务：积木、收入", row),
            ("积木收入", "业务：积木", row)):
        said = shown(f"泡泡玛特 {asked}", (part, at_cost, "员工买积木，按成本价算。"), table=on_subjects) or []
        assert len(said) == bool(found) and all(found in one for one in said), (asked, part)
    # 没问风险，讲风险的不摆；没配中文的英文不摆。
    assert shown("泡泡玛特 积木", ("风险", at_cost, "积木卖不动。"), table=on_subjects) == []
    assert shown("泡泡玛特 building blocks", ("引流", at_cost, "")) == []
    # 译文里英文牌子比汉字多的，还是中文（「谷歌 订阅」列着 YouTube Music、YouTube Premium、Google One）。
    brands = "积木有 Mega Space Molly、Skullpanda City、Crybaby Power、Dimoo Building Blocks 几个系列。"
    assert shown("泡泡玛特 积木", ("业务：积木", at_cost, brands), table=on_subjects) == [at_cost]
    # 同一份文件里还有一处讲它的，一起摆。
    both = ("授权", ROYALTY, "授权商每卖出一盒积木，我们都收一笔特许权使用费。"), ("引流", at_cost, "积木按成本价卖。")
    assert [ROYALTY in one and at_cost in one for one in shown("泡泡玛特 积木", *both)] == [True]
    # 替积木挑的先看到，写在哪一节都一样，中文也照这个先后。只是写到积木的照原文的先后，讲别的一块业务的、讲对手的在后。
    first, second = (at_cost, "积木按成本价卖。"), (does[1], "积木和玩具，公司都做。")
    for names, ahead in ((("业务：积木", "生意"), first), (("生意", "业务：积木"), second), (("长处", "生意"), second),
                         (("长处", "对手"), first), (("业务：毛绒", "生意"), second), (("对手", "业务：毛绒"), second),
                         (("业务：积木玩具", "业务：大号积木"), first)):
        picked = [(name, *one) for name, one in zip(names, (first, second), strict=True)]
        text, = shown("泡泡玛特 积木", *picked, table=on_subjects)
        after = second if ahead == first else first
        assert text.index(ahead[0]) < text.index(after[0])
        assert _asked_for(conn, settings, "泡泡玛特财报 积木")[0][2] == (ahead[1], after[1])
    # 写在同一段里的，中文也照这个先后。
    collects = (ROYALTY, "授权商每卖出一盒积木，我们都收一笔特许权使用费。")
    for name, told in (("业务：积木", [first[1], collects[1]]), ("长处", [collects[1], first[1]])):
        shown("泡泡玛特 积木", (name, *first), ("生意", *collects), table=on_subjects)
        assert [*_asked_for(conn, settings, "泡泡玛特财报 积木")[0][2]] == told
    # 英文的两处抄了同一句，译文各写各的：只摆头一处。
    again = ("战略", f"{ROYALTY} {at_cost}", "积木照成本卖，毛绒每卖出一个收一笔费。")
    shown("泡泡玛特 积木", ("业务：积木", *first), again, table=on_subjects)
    assert [*_asked_for(conn, settings, "泡泡玛特财报 积木")[0][2]] == [first[1]]
    # 替别的事挑的（「积木大战」），答不上积木怎么赚钱：有答得上的不摆它。问积木本身的，照样摆。
    war, paid = ("业务：积木大战", ROYALTY, "积木大战打完了，补贴退了。"), ("生意", at_cost, "积木按成本价卖给经销商。")
    assert shown("泡泡玛特的积木怎么赚钱", war, paid, table=on_subjects) == [at_cost]
    for asked in ("泡泡玛特的积木怎么赚钱", "泡泡玛特 积木"):
        assert shown(asked, war, table=on_subjects) == [ROYALTY]
    # 数整家公司各项收入时写到它的，不跟在替它挑的那一处后面；没替它挑过，才摆。
    made = ("业务：积木", at_cost, "积木由外面的工厂做。")
    total = ("生意", ROYALTY, "总收入为12亿元，主要是门店多了、积木卖得多了。")
    assert shown("泡泡玛特的积木怎么赚钱", made, total, table=on_subjects) == [at_cost]
    assert shown("泡泡玛特的积木怎么赚钱", total, table=on_subjects) == [ROYALTY]
    # 点名要看财报的，它也在数的前面，公司页上搜的一样；问收入多少的，只给数。
    assert shown("泡泡玛特 积木", both[1]) == [at_cost]
    assert at_cost in _read(conn, settings, "泡泡玛特的积木怎么样")[0].body
    for words, first in (("泡泡玛特财报 积木", [at_cost]), ("泡泡玛特2026年财报 积木", [at_cost]),
                         ("财报 积木", [at_cost]), ("泡泡玛特财报 积木收入", [])):
        within = {} if "泡泡玛特" in words else {"company_id": company}
        *ahead, (_id, figures, _zh) = _asked_for(conn, settings, words, **within)
        assert [said for _id, said, _zh in ahead] == first and "积木：2026年 500,000" in figures
    # 问报表上一项的也只给数。
    (_id, stock, _zh), = _asked_for(conn, settings, "泡泡玛特财报 存货")
    assert "存货：2026年 700,000" in stock
    assert shown("泡泡玛特 存货", ("备货", at_cost, "存货里最多的是积木。")) == [stock]
    # 讲收入、利润多了少了多少的，那里不摆：跟着的就是数。
    assert shown("泡泡玛特 积木", both[1]) == [at_cost]
    monkeypatch.setattr(in_their_words, "moved", lambda said: said == at_cost)
    assert [said for _id, said, _zh in _asked_for(conn, settings, "泡泡玛特财报 积木")] == [figures]
    assert shown("泡泡玛特 积木", both[1]) == [at_cost]


def test_the_answers_picked_ahead_come_first(conn, site, settings):
    """模型通读财报、替这五样挑好存着的原话（filings.on_subjects）先用；没挑过的，照规则找。"""
    copies = "Bluestone copies our shapes within weeks and sells them at half the price."
    fairs = "今年每一个展会上，青石玩具都把展位开在我们对面。"
    _annual_that_tells(site, 公司发展战略=copies)
    plain = site.runner

    def runner(*args, **more):
        result = plain(*args, **more)
        said = f"\n\n## 业务回顾\n\n{fairs}\n" if more["url"].endswith("q3.pdf") else ""
        return replace(result, body_md=result.body_md + said)

    site.runner = runner
    site.crawl(conn)
    model, strong, rivals, _strategy, risk = ABOUT_ITSELF.values()
    ids = _ids(conn)
    year, third = ids["2025-12-31:FY"], ids["2026-09-30:Q"]
    company = conn.execute("SELECT id FROM companies WHERE name_zh = '泡泡玛特'").fetchone()["id"]

    def pick(*words: tuple[str, int, str, str], status: str = "ok") -> None:
        in_their_words.save(conn, on_subjects.TABLE, on_subjects.KIND, {
            "company_id": company, "version": 1, "filings": [year, third], "status": status, "stats": {}, "words": [
                {"name": name, "article_id": id_, "ord": 40, "title": "", "text": "", "said": said, "zh": zh}
                for name, id_, said, zh in words]})

    def own(words: str) -> list[str]:
        return _in_its_words(conn, settings, f"泡泡玛特{words}")

    pick(("对手", third, fairs, ""), status="draft")  # 试挑的，搜的时候不用
    assert own("的竞争对手") == [rivals] and own("的发展战略") == []
    pick(("对手", third, fairs, ""), ("对手", year, rivals, ""), ("战略", year, copies, "青石几周就仿一个，卖半价。"),
         ("长处", year, "现在的年报里没有这一句了。", ""), ("风险", year, "影响公司的利润", ""))
    # 一份文件一段，头一处在哪份，哪份在前；还问了别的，只要讲到它的。
    assert own("的竞争对手") == [fairs, rivals] and own(" 绿叶积木 竞争") == [rivals]
    assert own("的发展战略") == [copies]
    # 原文里找不到了的、没讲到还问的那样东西的，照规则找。
    assert own("的护城河") == [strong.replace("\n\n", "\n")]
    assert own(" 形象 风险") == [risk.replace("\n\n", "\n")]

    def named(words: str) -> list[tuple[int, str, tuple[str, ...]]]:
        return _asked_for(conn, settings, f"泡泡玛特{words}")

    # 提了「财报」的一样先用它们，只说年报的用年报里的；要好几年的、问了几样又没挑全的，照规则找。
    assert named("财报 竞争对手") == [(third, fairs, ()), (year, rivals, ())]
    assert named("年报 竞争对手") == [(year, rivals, ())]
    assert named("年报 发展战略") == [(year, copies, ("青石几周就仿一个，卖半价。",))]
    assert named("财报 发展战略") == [(year, copies, ("青石几周就仿一个，卖半价。",))]
    assert named("2025年报 竞争对手") == [(year, rivals, ())] and named("2025年报 发展战略") == named("年报 发展战略")
    assert named("近两年财报 竞争对手") == [(year, rivals, ())] and named("三季报 竞争对手 发展战略") == []
    (id_, said, _zh), *_ = named("财报 竞争对手 怎么赚钱")
    assert id_ == year and model in said and rivals in said and fairs not in said
    # 问库最先读的，是写着它们的那几段。
    read = _read(conn, settings, "泡泡玛特的竞争对手是谁")
    assert [(one.article_id, said in one.body) for one, said in zip(read, (fairs, rivals), strict=False)] == [
        (third, True), (year, True)]

    # 没配中文的英文不摆。通读过、没有像样的那一样，不拿照规则找到的顶；点名要看财报的才摆。
    pick(("战略", year, copies, ""))
    assert own("的发展战略") == [] and own("的竞争对手") is own("的风险") is None
    assert named("财报 竞争对手") == [(year, rivals, ())]


def _filed(conn) -> dict[tuple[str, str], tuple[int, int]]:
    """（哪家, 哪一期） → （文章号, 公司号）。"""
    return {
        (row["name_zh"], row["external_id"].split(":", 1)[1]): (row["id"], row["company"]) for row in conn.execute(
            "SELECT a.id, a.external_id, c.id AS company, c.name_zh FROM articles a"
            " JOIN article_mentions m ON m.article_id = a.id JOIN companies c ON c.id = m.company_id"
            " WHERE a.source_id = %s AND m.depth = 'title'", (SOURCE,))}


def _pick(conn, company: str, *words: tuple[str, str, str], table=on_subjects, by_hand: bool = False) -> None:
    """替这家挑好存着的几处：（哪一样, 哪一期, 原话）。"""
    filed = _filed(conn)
    in_their_words.save(conn, table.TABLE, table.KIND, {
        "company_id": filed[company, "2025-12-31:FY"][1], "version": 1, "filings": [], "status": "ok", "stats": {},
        "words": [{"name": name, "article_id": filed[company, period][0], "ord": 40, "title": "", "text": "",
                   "said": said, "zh": "", **({"by_hand": True} if by_hand else {})} for name, period, said in words]})


def test_companies_side_by_side_get_a_passage_each(conn, site, settings):
    """「泡泡玛特和腾讯的护城河」：一家摆一段，照问的先后，挑好存着的先用，没挑过的那家照规则找。"""
    _annual_that_tells(site)
    site.crawl(conn, companies=(COMPANY, Company("腾讯", "hk", "00700", "7609", date(2026, 1, 1))))
    strong = next(text for name, text in ABOUT_ITSELF.items() if name.endswith("竞争力分析")).replace("\n\n", "\n")
    filed = _filed(conn)

    def own(words: str) -> list[str] | None:
        return _in_its_words(conn, settings, words)

    def named(words: str) -> list[tuple[int, str]]:
        return [(article_id, said) for article_id, said, _zh in _asked_for(conn, settings, words)]

    ours, theirs = "由自己的设计师长期打磨", "别家难以复制"
    sold = "增加。毛利率 45%"
    _pick(conn, "泡泡玛特", ("长处", "2025-12-31:FY", ours), ("长处", "2026-09-30:Q", sold))
    assert len(own("泡泡玛特的护城河")) == 2
    whole = f"公司签下的形象{ours}，{theirs}。"
    for words in ("泡泡玛特和腾讯的护城河", "泡泡玛特、腾讯 护城河", "泡泡玛特的护城河比腾讯深吗",
                  "泡泡玛特和腾讯谁的护城河更深", "对比泡泡玛特和腾讯的护城河", "泡泡玛特跟腾讯的护城河有什么区别"):
        assert own(words) == [whole, strong], words
    assert own("腾讯和泡泡玛特的护城河") == [strong, whole]
    # 名字中间写着别的的，不是拿来比。一口气问四家的，也不摆。
    for words in ("腾讯投资泡泡玛特的护城河", "泡泡玛特、腾讯、苹果、美团的护城河"):
        assert own(words) == [], words

    # 点名要财报的，一家有挑好的就用它的，没有的那家照规则找。
    year, other = filed["泡泡玛特", "2025-12-31:FY"][0], filed["腾讯", "2025-12-31:FY"][0]
    both = "泡泡玛特和腾讯财报 护城河"
    assert {(year, whole), (other, strong)} <= set(named(both)) and (year, strong) not in named(both)
    _pick(conn, "腾讯", ("长处", "2025-12-31:FY", theirs))
    assert {(year, whole), (other, whole)} <= set(named(both)) and (other, strong) not in named(both)

    # 通读过、没有像样的那家空着；两家都没有的，照规则找到的也不拿来顶。
    _pick(conn, "腾讯")
    assert own("泡泡玛特和腾讯的护城河") == [whole] and own("泡泡玛特和腾讯的竞争对手") is None


def test_two_companies_together_show_what_one_says_about_the_other(conn, site, settings):
    """「泡泡玛特 腾讯」「泡泡玛特离开腾讯还行吗」：一家讲到另一家的那一处。拿来比的，照旧一家一段。"""
    sells, meters = "公司的收入来自门店向顾客出售的玩具。", "云业务按客户的用量收费。"
    mini = "公司的小程序开在腾讯的微信里，会员一半从那里来。"
    list_, late = "平台上的大商家有苹果、美团和泡泡玛特。", "平台按成交额抽成。泡泡玛特一年交的抽成最多。"
    pays, rival = "泡泡玛特按月付云服务的钱。", "公司和腾讯抢的是年轻人的时间。"
    like, stake = "公司的门店照着类似腾讯展厅的样子装修。", "腾讯年初入股公司，占两成股份。"
    _annual_that_tells(site, 业务情况="\n\n".join((sells, meters, mini, list_, late, pays, rival, like, stake)))
    site.crawl(conn, companies=(COMPANY, Company("腾讯", "hk", "00700", "7609", date(2026, 1, 1))))
    year = "2025-12-31:FY"

    def own(words: str) -> list[str] | None:
        return _in_its_words(conn, settings, words)

    def toys(*words: tuple[str, str], **more) -> None:
        _pick(conn, "泡泡玛特", *((name, year, said) for name, said in words), **more)

    def cloud(*words: tuple[str, str]) -> None:
        _pick(conn, "腾讯", *((name, year, said) for name, said in words))

    # 替「对手」挑的、拿它打比方的，都没在讲两家的事：照旧一家摆一段怎么赚钱。
    plain, asked = ("泡泡玛特 腾讯", "泡泡玛特和腾讯"), ("泡泡玛特和腾讯什么关系", "泡泡玛特离开腾讯还行吗")
    toys(("生意", sells), ("对手", rival), ("业务：门店", like))
    cloud(("生意", meters))
    for words in plain:
        assert own(words) == [sells, meters], words
    for words in asked:
        assert own(words) == [], words

    toys(("生意", sells), ("对手", rival), ("业务：门店", like), ("业务：小程序", mini))
    for words in (*plain, *asked, "腾讯 泡泡玛特", "腾讯对泡泡玛特有多重要"):
        assert own(words) == [mini], words
    # 拿来比的：问区别的、问谁更强的、写了比哪一样的、三家一起的。问能不能打败的、中间写着别的，也不拿它顶。
    for words in ("泡泡玛特和腾讯有什么区别", "泡泡玛特和腾讯哪个更好", "泡泡玛特和腾讯怎么赚钱",
                  "泡泡玛特、腾讯、苹果"):
        assert own(words) == [sells, meters], words
    for words in ("为什么泡泡玛特能打败腾讯", "腾讯投资泡泡玛特的护城河", "泡泡玛特和腾讯的供应链"):
        assert own(words) == [], words

    # 问谁入股了谁的，只摆写明了的；只写两家名字的，照旧先摆讲生意往来的。
    held = ("腾讯持有泡泡玛特多少股份", "腾讯 持股 泡泡玛特", "腾讯入股泡泡玛特")
    assert [own(words) for words in held] == [[], [], []]
    toys(("生意", sells), ("业务：小程序", mini), ("业务：股东", stake))
    assert [own(words) for words in (*held, plain[0], asked[0])] == [[stake], [stake], [stake], [mini], [mini]]

    toys(("生意", sells), ("对手", rival), ("业务：门店", like), ("业务：小程序", mini))
    # 说到后面才顺带提了一句的，问两家什么关系才拿来用。
    cloud(("生意", meters), ("业务：抽成", late))
    assert [own(words) for words in (plain[0], asked[0])] == [[mini], [mini, late]]
    # 头一句就讲到它的先用，专讲它的先于数到一串的；小标题写着它的更先。
    cloud(("生意", meters), ("业务：抽成", late), ("业务：商家", list_))
    assert own(plain[0]) == own(asked[0]) == [mini, list_]
    cloud(("生意", meters), ("业务：商家", list_), ("业务：云", pays))
    assert own(plain[0]) == [mini, pays]
    cloud(("生意", meters), ("业务：抽成、泡泡玛特", late), ("业务：商家", list_))
    assert own(plain[0]) == [mini, late]
    # 「公司自述」里的也算。
    toys(("生意", sells))
    assert own(plain[0]) == [late]
    toys(("会员从哪来", mini), table=in_their_words)
    assert own(plain[0]) == [mini, late]


def test_a_product_is_asked_about_without_its_company(conn, site, settings):
    """「山姆为什么赚钱」没写公司名：讲它的在那家公司的财报里，照文件里的写法找，没讲到它的几处不拿来顶。"""
    owned, metered = "星星人由签约的艺术家独家授权，别家拿不到。", "云业务按客户的用量收费。"
    stuck, long = "云业务的客户要改写程序才能搬走。", "公司签下的形象由自己的设计师长期打磨，别家难以复制。"
    _annual_that_tells(site, 业务情况=f"公司主要从事潮流玩具的设计和销售。\n\n{metered}",
                       竞争力分析=f"{long}\n\n{owned}\n\n{stuck}")
    site.crawl(conn, companies=(COMPANY, Company("腾讯", "hk", "00700", "7609", date(2026, 1, 1))))
    note = _article(conn, settings, "潮玩", "星星人的护城河，要看这个形象能红多久。" * 4)
    year = "2025-12-31:FY"
    _pick(conn, "泡泡玛特", ("长处", year, long), ("长处", year, owned), ("对手", year, "青石玩具、绿叶积木"))
    _pick(conn, "腾讯", ("长处", year, long), ("长处", year, stuck), ("生意", year, metered))

    def own(words: str) -> list[str] | None:
        return _in_its_words(conn, settings, words)

    for words, said in {
        "星星人的护城河": [owned], "泡泡玛特 星星人 护城河": [owned], "腾讯云的护城河": [stuck],
        "腾讯云怎么赚钱": [metered], "星星人和腾讯云的护城河": [owned, stuck],
        "腾讯云比星星人的护城河深吗": [stuck, owned],
        # 没说过它的对手是谁；点了作者的是问作者；名单上的字嵌在别的词里的不算；两样中间写着别的，不是拿来比。
        "星星人的竞争对手": [], "方伟怎么看腾讯云的护城河": [], "供应链家具的护城河": [], "星星人卖给腾讯云": [],
        "星星人为什么能赢腾讯云": [owned, stuck],
    }.items():
        assert own(words) == said, words
    assert own("泡泡玛特和腾讯云的护城河") == [f"{long}\n{owned}", stuck]
    # 问怎么赚钱、凭什么赢，替这几样挑的几处都没讲到它，「公司自述」里有讲它的，摆那一处。问对手的不拿来顶。
    assert own("星星人怎么赚钱") == []
    _pick(conn, "泡泡玛特", ("独家", year, owned), table=in_their_words)
    assert own("星星人怎么赚钱") == own("星星人") == [owned] and own("星星人的竞争对手") == []
    # 问库最先读的是一样的那一段，后面才是作者的。拿产品和另一家公司比的，两家的都读。
    first, *others = _read(conn, settings, "星星人的护城河")
    ours, theirs = (_filed(conn)[name, year][0] for name in ("泡泡玛特", "腾讯"))
    assert first.article_id == ours and owned in first.body and note in {one.article_id for one in others}
    sources, company_rows = enabled_sources(load_sources(settings.sources_path)), load_company_rows(conn)
    asked = retrieval.analyze(conn, "星星人和腾讯的护城河", sources, company_rows=company_rows)
    scope = Scope(source_ids=[source.id for source in sources])
    told = ask_gather._reported(conn, asked, (scope, retrieval.official_ids(sources), company_rows))
    assert {one.article_id for one in told} == {ours, theirs}


def test_a_sentence_finds_what_its_keywords_find(conn, site, settings):
    """「泡泡玛特为什么要做积木」和「泡泡玛特 积木」摆的是一处：「要做」「有多重要」不拿去找。12-25 拿 487 样业务写成
    一句话去搜，一处都没有。"""
    blocks = "积木让买玩具的大人有了和孩子一起玩的理由。"
    star, sells = "星星人由签约的艺术家设计，头上顶着一颗星。", "星星人全年收入 8 亿元。"
    elf = "LABUBU 是一只长着九颗牙的森林精灵。"
    _annual_that_tells(site, 业务情况="\n\n".join(("公司主要从事潮流玩具的设计和销售。", blocks, star, sells, elf)))
    site.crawl(conn)
    note = _article(conn, settings, "潮玩", "泡泡玛特为什么要做积木，要看大人陪孩子玩多久。" * 4)
    year = "2025-12-31:FY"
    _pick(conn, "泡泡玛特", ("业务：积木、拼搭玩具", year, blocks), ("业务：星星人", year, star),
          ("业务：LABUBU", year, elf))

    def own(words: str) -> list[str] | None:
        return _in_its_words(conn, settings, words)

    for words in ("泡泡玛特 积木", "泡泡玛特为什么要做积木", "积木对泡泡玛特有多重要", "泡泡玛特的积木还能做大吗",
                  "泡泡玛特在国外为什么要卖积木", "泡泡玛特的积木能不能成为新增长点"):
        assert own(words) == [blocks], words
    assert own("泡泡玛特为什么要做星星人") == own("星星人为什么这么可爱") == [star]
    assert own("LABUBU 过气了怎么办") == own("LABUBU 过气了泡泡玛特怎么办") == [elf]  # 登记成公司别名的产品
    # 只说了它是什么：问对手、问赚不赚钱的，答不上。问为什么变少、问一个数、点了作者的，照旧空着。
    for words in ("星星人的竞争对手是谁", "星星人能不能赚到钱", "泡泡玛特的积木为什么减少", "泡泡玛特有多少积木",
                  "方伟怎么看泡泡玛特的积木"):
        assert not own(words), words
    _pick(conn, "泡泡玛特", ("业务：积木、拼搭玩具", year, blocks), ("业务：星星人", year, sells))
    assert own("星星人能不能赚到钱") == [sells]

    # 问库先读这一处，后面才是作者的。
    first, *others = _read(conn, settings, "泡泡玛特为什么要做积木")
    assert first.article_id == _filed(conn)["泡泡玛特", year][0] and blocks in first.body
    assert note in {one.article_id for one in others}


def test_a_product_named_only_in_passing_gets_that_passage(conn, site, settings):
    """星星人没有专讲它的一处，公司讲乐园的时候写到了：摆那一处。有专讲它的、照问的别的词找得到的，用不着它。"""
    does = "公司主要从事潮流玩具的设计和销售，自营门店遍布各大城市，也在线上商店卖盲盒、手办和星星人。"
    park = "公司把艺术家设计的形象搬进线下，做成可以一家人逛一整天的主题乐园，里面有积木、小火车和星星人。"
    star, joint = "星星人由签约的艺术家设计，头上顶着一颗星。", "联名款由两家的设计师一起画，只做一批。"
    _annual_that_tells(site, 业务情况="\n\n".join((does, park, star, joint)))
    site.crawl(conn)
    year = "2025-12-31:FY"

    def own(words: str) -> list[str] | None:
        return _in_its_words(conn, settings, words)

    _pick(conn, "泡泡玛特", ("生意", year, does), ("业务：乐园", year, park))
    for words in ("星星人", "星星人怎么样", "星星人为什么这么可爱", "泡泡玛特 星星人"):
        assert own(words) == [park], words
    # 不是产品名的，照旧要一上来就讲它；问对手、问钱、问一个数的，顺带写到的答不上。
    for words in ("泡泡玛特 小火车", "星星人的竞争对手", "星星人能不能赚到钱", "星星人有多少粉丝", "星星人 收入"):
        assert not own(words), words
    _pick(conn, "泡泡玛特", ("业务：乐园", year, park), ("业务：联名", year, joint))
    assert own("星星人为什么要做联名") == [joint] and own("星星人为什么这么可爱") == [park]
    _pick(conn, "泡泡玛特", ("业务：乐园", year, park), ("业务：星星人", year, star))
    assert own("星星人") == own("星星人为什么这么可爱") == [star]


def test_an_outside_company_gets_the_passage_that_names_it(conn, site, settings):
    """「泡泡玛特 乐高」：没有专讲乐高的一处，公司讲对手、讲供应链的时候写到了，摆那一处。"""
    does = "公司主要从事潮流玩具的设计和销售，盲盒放在自营门店里卖。"
    makes = "玩具由外面的工厂代工，做好以后交给联邦快递送到各国的门店，园区里租给了几家start-ups，也通小火车。"
    rival = "做玩具的公司越来越多，抢的是同一批客人和商场里的几个好位置，走得最近的对手有乐高和万代。"
    fear = "国外的大公司看到这门生意赚钱，也会跟进来，孩之宝要是也做盲盒，公司的生意会难做。"
    joint = "乐高和公司一起出过一套积木，两家的设计师合画，各卖各的。"
    _annual_that_tells(site, 业务情况="\n\n".join((does, makes, joint)), 竞争力分析=f"{rival}\n\n{fear}")
    site.crawl(conn)
    year = "2025-12-31:FY"
    told = [("生意", year, does), ("对手", year, rival), ("风险", year, fear), ("业务：供应链", year, makes)]

    def own(words: str) -> list[str] | None:
        return _in_its_words(conn, settings, words)

    _pick(conn, "泡泡玛特", *told)
    for words in ("泡泡玛特 乐高", "泡泡玛特和乐高有什么区别", "泡泡玛特和乐高的竞争", "泡泡玛特 万代"):
        assert own(words) == [rival], words
    assert own("泡泡玛特 联邦快递") == own("泡泡玛特 FedEx") == [makes]
    # 「start-ups」没写到 UPS；没问风险，讲风险的不拿；不是哪家公司的，照旧要一上来就讲它。
    for words in ("泡泡玛特 UPS", "泡泡玛特 孩之宝", "泡泡玛特 小火车"):
        assert not own(words), words
    _pick(conn, "泡泡玛特", *told, ("业务：乐高", year, joint))
    assert own("泡泡玛特 乐高") == [joint] and own("泡泡玛特 万代") == [rival]


def test_what_it_bought_is_answered_only_by_what_it_says_of_the_deal(conn, site, settings):
    """「泡泡玛特持有多少万代」问的是一个数，也摆公司写明持有的那一处，专讲万代的那一处说的是别的事也一样；只说了是对手的
    不摆。「为什么收购美泰」没写过的空着，不拿它讲收购另一家的来顶。"""
    does = "公司主要从事潮流玩具的设计和销售，盲盒放在自营门店里卖。"
    holds = "公司看好拼装玩具，年内在公开市场上买入，持有万代12%的股份，往后两家会一起开发新品。"
    bought = "公司完成了对孩之宝的收购，工厂和门店并到一起，省下一份租金。"
    pays = "万代把动画形象授权给公司做成盲盒，每卖出一只，公司付给对方一笔授权费。"
    rival = "做玩具的公司越来越多，抢的是同一批客人和商场里的几个好位置，走得最近的对手有乐高。"
    _annual_that_tells(site, 业务情况="\n\n".join((does, holds, bought, pays)), 竞争力分析=rival)
    site.crawl(conn)
    year = "2025-12-31:FY"
    picked = [("生意", year, does), ("对手", year, rival), ("业务：拼装玩具", year, holds),
              ("业务：收购、孩之宝", year, bought)]
    _pick(conn, "泡泡玛特", *picked)

    def own(words: str) -> list[str] | None:
        return _in_its_words(conn, settings, words)

    for words in ("泡泡玛特持有多少万代", "泡泡玛特还持有万代多少股份", "泡泡玛特 持股 万代", "泡泡玛特收购万代"):
        assert own(words) == [holds], words
    assert own("泡泡玛特收购孩之宝") == own("泡泡玛特为什么收购孩之宝") == own("泡泡玛特的收购") == [bought]
    for words in ("泡泡玛特持有多少乐高", "泡泡玛特收购乐高", "泡泡玛特为什么收购美泰"):
        assert not own(words), words

    _pick(conn, "泡泡玛特", *picked, ("业务：万代、授权", year, pays))
    assert own("泡泡玛特 万代") == [pays]
    assert own("泡泡玛特持有多少万代") == own("泡泡玛特 持股 万代") == [holds]


def test_a_charge_or_a_product_gets_the_passage_that_tells_of_it(conn, site, settings):
    """「泡泡玛特的特许权使用费」只问一笔钱，摆公司讲怎么赚钱时写到它的那一处；「LABUBU 怎么赚钱」，产品登记成了公司的
    别名，摆讲它的那一处，不摆整家公司的；「多少钱一个」先看公司怎么写价钱，没写的空着，不拿利润表顶。"""
    does = "公司主要从事潮流玩具的设计，在自营门店和网上卖盲盒、手办，也向印上形象的别家商品收取特许权使用费。"
    park = "线下的主题乐园开在城市里最热闹的地方，一家人可以逛一整天，收入主要来自门票，里面有积木和小火车。"
    elf = "LABUBU由签约的艺术家设计，做成毛绒挂件卖给年轻人。"
    grew = "LABUBU的收入较上年增长，原因是贵的那几款卖得更好。"
    slow, price = "天气不好的时候客人少，公司打算多盖几间屋子。", "同一系列的盲盒定价都一样，隐藏款也不加钱。"
    _annual_that_tells(site, 业务情况="\n\n".join((does, park, elf, grew, slow, price)))
    site.crawl(conn)
    year = "2025-12-31:FY"

    def own(words: str) -> list[str] | None:
        return _in_its_words(conn, settings, words)

    _pick(conn, "泡泡玛特", ("生意", year, does), ("业务：乐园", year, park), ("业务：LABUBU", year, elf))
    assert own("泡泡玛特的特许权使用费") == own("泡泡玛特怎么收特许权使用费") == [does]
    assert own("泡泡玛特 门票") == own("泡泡玛特的门票") == [park]
    assert own("泡泡玛特怎么收门票") == own("泡泡玛特的门票多少钱") == [park]  # 「收门」「多少」都不是要找的词
    assert not own("泡泡玛特 小火车")
    assert own("LABUBU") == own("LABUBU怎么赚钱") == [elf] and own("泡泡玛特怎么赚钱")[0] == does
    assert not own("泡泡玛特多少钱一个")
    # 只说了它多卖了多少，怎么赚钱照整家公司的答；小标题都叫它的，一上来就讲它的在前。
    _pick(conn, "泡泡玛特", ("生意", year, does), ("业务：LABUBU", year, grew), ("业务：扩建、乐园", year, slow),
          ("业务：乐园", year, park))
    assert own("LABUBU怎么赚钱")[0] == does
    both = own("泡泡玛特 乐园")[0]
    assert both.index(park) < both.index(slow)
    _pick(conn, "泡泡玛特", ("业务：LABUBU", year, elf), ("业务：定价", year, price))
    assert own("泡泡玛特多少钱一个") == [price] and not own("LABUBU多少钱一个")  # 别的东西怎么定价，答不上


def test_a_line_of_business_is_asked_about_with_the_word_business(conn, site, settings):
    """「泡泡玛特的积木业务」问的就是积木：小标题写「业务：积木」，挑的那一句里没有「业务」两个字，照样先摆它。"""
    does, plan = "积木由外面的工厂代工，公司只管设计。", "积木业务的新工厂明年开工，到时候再添两条线。"
    fresh, grew = "新业务还在试，公司没有定下来做哪一样。", "收入12亿元，主要是去年新开的门店多，积木业务也卖得多。"
    tea, garden = "公司在店里也卖茶叶，茶收入主要来自向茶馆供货的货款。", "茶园明年再添两座，采下来的先给店里用。"
    _annual_that_tells(site, 业务情况="\n\n".join((does, plan, fresh, grew, garden)), 竞争力分析=tea)
    site.crawl(conn)
    _article(conn, settings, "春天", "山里人自己种的茶，比城里买来的香。" * 8)  # 库里有「的茶」，才会带着「的」去找
    year = "2025-12-31:FY"

    def own(words: str) -> list[str] | None:
        return _in_its_words(conn, settings, words)

    _pick(conn, "泡泡玛特", ("战略", year, plan), ("业务：积木", year, does), ("战略", year, fresh),
          ("生意", year, grew))
    for words in ("泡泡玛特 积木", "泡泡玛特的积木业务", "泡泡玛特的积木业务做得怎么样"):
        assert own(words)[0].startswith(does), words
    assert own("泡泡玛特的新业务") == [fresh]
    # 问它怎么赚钱，数整家公司收入时提到它的那一句不跟着。
    assert own("泡泡玛特的积木业务怎么赚钱") == [does]
    # 「的茶」问的就是茶：哪一章里写了它的钱从哪来都答得上，替「战略」挑的那句讲茶园的答不上。
    _pick(conn, "泡泡玛特", ("战略", year, garden))
    assert own("泡泡玛特的茶怎么赚钱") == [tea] and own("泡泡玛特的茶") == own("泡泡玛特 茶") == [garden]


def test_a_price_asked_in_everyday_words(conn, site, settings):
    """「泡泡玛特为什么这么贵」摆公司自己怎么讲定价；问股价贵不贵的不是。"""
    dear, park = "定价由设计师和门店一起商量，一年只调一次。", "涨价的是乐园的门票，夜场不变。"
    star, both = "星星人由签约的艺术家设计，头上顶着一颗星。", "涨价是因为布料贵了三成，星星人和手办都调了。"
    paid = "加盟店每卖出一件，向公司付一成的使用费。"
    _annual_that_tells(site, 业务情况="\n\n".join((dear, park, star, both, paid)))
    site.crawl(conn)
    year = "2025-12-31:FY"

    def own(words: str) -> list[str] | None:
        return _in_its_words(conn, settings, words)

    _pick(conn, "泡泡玛特", ("业务：定价", year, dear), ("业务：星星人", year, star), ("生意", year, paid))
    for words in ("泡泡玛特为什么这么贵", "泡泡玛特的价格为什么一直涨", "泡泡玛特会不会降价", "星星人为什么这么贵"):
        assert own(words) == [dear], words
    assert own("泡泡玛特的股价为什么这么贵") == own("泡泡玛特的估值贵不贵") == []
    assert own("泡泡玛特怎么收费") == own("泡泡玛特怎么赚钱") and own("泡泡玛特怎么收费")[0] == paid
    # 替「涨价」挑的几处里，写着星星人的那一处。
    _pick(conn, "泡泡玛特", ("业务：涨价", year, park), ("业务：涨价", year, both), ("业务：星星人", year, star))
    assert own("星星人为什么涨价") == [both] and own("泡泡玛特为什么涨价")[0].startswith(park)


def test_two_companies_compared_on_one_thing(conn, site, settings):
    """「泡泡玛特的积木和腾讯的积木」「泡泡玛特能追上腾讯吗」：一家一段，照问的先后。"""
    ours, theirs = "积木让买玩具的大人有了和孩子一起玩的理由。", "积木由外面的工厂代工，公司只管设计。"
    long, wide = "公司签下的形象由自己的设计师长期打磨，别家难以复制。", "公司的门店开在每一座大城市的地铁口。"
    _annual_that_tells(site, 业务情况=f"{ours}\n\n{theirs}", 竞争力分析=f"{long}\n\n{wide}")
    site.crawl(conn, companies=(COMPANY, Company("腾讯", "hk", "00700", "7609", date(2026, 1, 1))))
    year = "2025-12-31:FY"
    _pick(conn, "泡泡玛特", ("业务：积木、便宜", year, ours), ("长处", year, long))
    _pick(conn, "腾讯", ("业务：积木、便宜", year, theirs), ("长处", year, wide))

    def own(words: str) -> list[str] | None:
        return _in_its_words(conn, settings, words)

    for words in ("泡泡玛特和腾讯的积木", "泡泡玛特的积木和腾讯的积木", "泡泡玛特的积木和腾讯的积木哪个好",
                  "泡泡玛特和腾讯谁更便宜"):
        assert own(words) == [ours, theirs], words
    assert own("腾讯的积木和泡泡玛特的积木") == [theirs, ours]
    # 一家能不能赢过另一家的，看各自凭什么赢；说了比的是哪一块的，前一家看它怎么讲这一块。
    for words in ("泡泡玛特能追上腾讯吗", "泡泡玛特会被腾讯取代吗", "泡泡玛特比得过腾讯吗", "泡泡玛特为什么能赢腾讯"):
        assert own(words) == [long, wide], words
    assert own("泡泡玛特的积木能追上腾讯吗") == [ours, wide]
    # 问的是一个数的，两样中间写着别的，不是拿来比。
    for words in ("泡泡玛特的收入会超过腾讯吗", "泡泡玛特的积木卖给腾讯", "腾讯投资泡泡玛特的积木"):
        assert own(words) == [], words
    # 只有一家讲过的，只摆那一家。
    _pick(conn, "腾讯", ("长处", year, wide))
    assert own("泡泡玛特和腾讯的积木") == [ours]


def test_a_figure_is_read_along_with_what_the_company_says_about_it(conn, site, settings):
    """「泡泡玛特的积木收入怎么样」：报的数在前，它自己怎么讲积木的跟着。"""
    _earns_from_three_lines(conn, site, settings)
    (article_id,) = _ids(conn).values()
    company = conn.execute("SELECT id FROM companies WHERE name_zh = '泡泡玛特'").fetchone()["id"]
    in_their_words.save(conn, on_subjects.TABLE, on_subjects.KIND, {
        "company_id": company, "version": 1, "filings": [article_id], "status": "ok", "stats": {}, "words": [
            {"name": "业务：积木", "article_id": article_id, "ord": 40, "title": "", "text": "",
             "said": "Building blocks are sold at cost.", "zh": "积木按成本价卖。"}]})
    sources, company_rows = enabled_sources(load_sources(settings.sources_path)), load_company_rows(conn)
    within = Scope(source_ids=[source.id for source in sources]), retrieval.official_ids(sources), company_rows
    asked = retrieval.analyze(conn, "泡泡玛特的积木收入怎么样", sources, company_rows=company_rows)
    figures, *words = [one.body for one in ask_gather._reported(conn, asked, within)]
    assert "积木：2026年 500,000" in figures and "Building blocks are sold at cost." in words[-1]


def test_a_name_alone_shows_who_pays_the_company(conn, site, settings):
    """光写着公司名、问两家有什么区别的：摆它讲谁付钱、按什么收的那一处。没说清的空着，收入涨了多少不拿来顶。"""
    does, paid = "公司主要从事潮流玩具的设计和销售。", "加盟店每卖出一件，向公司付一成的使用费。"
    grew, cloud = "使用费收入同比增长 12%，主要由于加盟店增加。", "云业务按客户的用量收费。"
    _annual_that_tells(site, 业务情况=f"{does}\n\n{paid}\n\n{grew}\n\n{cloud}")
    site.crawl(conn, companies=(COMPANY, Company("腾讯", "hk", "00700", "7609", date(2026, 1, 1))))
    note = _article(conn, settings, "潮玩", "泡泡玛特和腾讯有什么区别，要看谁离得开谁。" * 4)
    year = "2025-12-31:FY"

    def own(words: str) -> list[str] | None:
        return _in_its_words(conn, settings, words)

    # 没替这家挑过原话的、只说了自己卖什么的，空着。
    assert own("泡泡玛特") == []
    _pick(conn, "泡泡玛特", ("生意", year, does), ("生意", year, grew))
    assert own("泡泡玛特") == [] and own("泡泡玛特怎么赚钱")
    _pick(conn, "泡泡玛特", ("生意", year, does), ("生意", year, grew), ("生意", year, paid),
          ("生意", "2026-09-30:Q", "毛利率 45%"))
    ours = f"{does}\n{paid}"  # 只摆一段，另一份文件里的不跟着
    for words in ("泡泡玛特", "泡泡玛特怎么样", "介绍一下泡泡玛特", "泡泡玛特是一家什么样的公司"):
        assert own(words) == [ours], words

    # 拿两家来比的，一家一段，照问的先后；有一家没挑过的，只摆另一家。产品也这样比，各找讲它的那一处。
    assert own("泡泡玛特和腾讯有什么区别") == [ours]
    _pick(conn, "腾讯", ("生意", year, paid), ("生意", year, cloud))
    for words in ("泡泡玛特和腾讯有什么区别", "泡泡玛特和腾讯", "泡泡玛特跟腾讯哪个好", "泡泡玛特和腾讯的差距"):
        assert own(words) == [ours, f"{paid}\n{cloud}"], words
    assert own("腾讯云和泡泡玛特差在哪") == own("腾讯云和泡泡玛特的差距") == [cloud, ours] and own("腾讯云") == [cloud]
    # 还说了别的、点了作者的，不是在问这家公司做什么。
    for words in ("泡泡玛特股价怎么样", "方伟怎么看泡泡玛特", "泡泡玛特投资腾讯", "泡泡玛特和腾讯 门店"):
        assert own(words) == [], words

    # 手挑的，读过才摆上去的：没写「收取」「使用费」这类词，也算说清楚了。只挑了一句别的业务的不算。
    _pick(conn, "泡泡玛特", ("生意", year, does), by_hand=True)
    assert own("泡泡玛特") == [does] and own("泡泡玛特和腾讯有什么区别") == [does, f"{paid}\n{cloud}"]
    _pick(conn, "泡泡玛特", ("业务：玩具", year, does), by_hand=True)
    assert own("泡泡玛特") == []

    # 问为什么赚钱，钱怎么来、凭什么是它在赚，两样都摆。
    _pick(conn, "泡泡玛特", ("生意", year, paid), ("长处", year, "别家难以复制"))
    assert [paid in one and "别家难以复制" in one for one in own("泡泡玛特为什么这么赚钱")[:1]] == [True]

    # 问库先读搜索页摆的这几段，后面才是作者的。（两家的年报在这里一字不差，后一份按重复的收掉了。）
    first, *others = _read(conn, settings, "泡泡玛特和腾讯有什么区别")
    assert first.article_id == _filed(conn)["泡泡玛特", year][0] and paid in first.body
    assert note in {one.article_id for one in others}


def test_a_filing_is_asked_about_the_business_itself(conn, site, settings):
    """Zhilin 12-25：「财报是提供了解公司信息的 而不是只提供数据 数据是结果」。以前搜怎么赚钱，摆的是收入利润那几行。"""
    _annual_that_tells(site)
    site.crawl(conn)
    note = _article(conn, settings, "潮玩", "泡泡玛特怎么赚钱、竞争对手是谁，要看形象的寿命。" * 4)
    ids, sources = _ids(conn), enabled_sources(load_sources(settings.sources_path))
    newest, year = ids["2026-09-30:Q"], ids["2025-12-31:FY"]
    scope = Scope(source_ids=[source.id for source in sources])
    model, strong, rivals, strategy, risk = ABOUT_ITSELF.values()

    def first(words: str) -> str:
        top = retrieval.search_fragments(conn, words, scope, sources, limit=20).fragments[0]
        assert top.asked and top.article_id == year
        assert retrieval.search_articles(conn, words, scope, sources).hits[0].article_id == year
        return excerpt(top, (), filing=True).text.replace("\n", "\n\n")

    for words, said in {
        "泡泡玛特财报 怎么赚钱": model, "泡泡玛特年报 护城河": strong, "泡泡玛特财报 竞争对手是谁": rivals,
        "泡泡玛特财报 发展战略": strategy, "泡泡玛特年报 有什么风险": risk, "泡泡玛特财报 形象 风险": risk,
    }.items():
        assert first(words) == said, words
    # 问了两样，在一份里讲的，摆在一起。
    both = first("泡泡玛特财报 怎么赚钱 竞争对手是谁")
    assert model in both and rivals in both and both.index(model) < both.index(rivals)
    # 说了哪一期的只看那一期：三季报没讲。问的是一个数的，还是给那个数。
    listed = retrieval.search_fragments(conn, "泡泡玛特三季报 护城河", scope, sources, limit=20).fragments
    assert not any(item.asked and item.article_id == year for item in listed)
    stock = retrieval.search_fragments(conn, "泡泡玛特财报 存货", scope, sources, limit=20).fragments[0]
    assert stock.article_id == newest and "存货" in excerpt(stock, (), filing=True).text

    def chapters(passages) -> list[str]:
        return [name for item in passages if item.article_id == year and (name := item.heading) in ABOUT_ITSELF]

    names = list(ABOUT_ITSELF)
    # 没说要看财报的，它自己讲这一样的那一节先读，作者的文章照旧跟着。
    read = _read(conn, settings, "泡泡玛特的竞争对手是谁")
    assert read[0].heading == names[2] and note in {item.article_id for item in read}
    assert _read(conn, settings, "泡泡玛特靠什么赚钱", "fast")[0].heading == names[0]
    assert names[4] in chapters(_read(conn, settings, "泡泡玛特年报 有什么风险"))
    # 讲懂一家公司，风险以外的四样都读；放在一起比、挑毛病，读用得上的几样。只看作者的，一段财报都不读。
    def gathered(form: str, slots: dict, **within) -> list:
        asked = ask_forms.clean(form, slots)
        return ask_gather.gather(conn, asked, replace(scope, **within), sources, purpose="deep").passages

    assert chapters(gathered("explain", {"company": "泡泡玛特"})[:5]) == names[:4]
    assert {names[0], names[1], names[2]} <= set(chapters(gathered("compare", {"a": "泡泡玛特", "b": "腾讯"})))
    assert {names[2], names[4]} <= set(chapters(gathered("critique", {"claim": "泡泡玛特的形象不会过气"})[:4]))
    only = gathered("explain", {"company": "泡泡玛特"}, source_ids=["fangwei-mp"])
    assert {item.article_id for item in only} == {note}
    # 模型通读过、只有「长处」有像样的：先读的只有它，不拿照规则找到的风险去凑。替几块业务各挑的一处，讲懂它的时候也读。
    in_their_words.save(conn, on_subjects.TABLE, on_subjects.KIND, {
        "company_id": conn.execute("SELECT id FROM companies WHERE name_zh = '泡泡玛特'").fetchone()["id"],
        "version": 1, "filings": [year], "status": "ok", "stats": {}, "words": [{
            "name": name, "article_id": year, "ord": 40, "title": "", "text": "", "said": said.split("\n")[-1],
            "zh": ""} for name, said in (("长处", strong), ("业务：毛绒", strategy))]})
    assert chapters(gathered("explain", {"company": "泡泡玛特"})) == [names[1], names[3]]
    assert chapters(gathered("compare", {"a": "泡泡玛特", "b": "腾讯"}))[:1] == [names[1]]


def test_the_risk_chapter_speaks_only_when_nothing_else_does(conn, site, settings):
    """美股年报的「风险因素」里什么都提一句：别处讲了的摆别处的，别处一句都没有的才摆它；问一个数的，不拿它顶。"""
    plain = site.runner
    royalty, fire = "授权费按销售额的一定比例付给作者。", "如果中转仓起火，供货可能中断几个月。"
    many = "\n\n".join(f"如果第{at}家供应商停产，要花几个月才能换一家，新品可能推迟上市。" for at in range(1, 12))
    risks = "\n\n".join((
        "## 风险因素 › 和经营有关的风险", "如果授权到期，授权费可能上升，利润会减少。", many, fire, many,
        "如果卖得慢，经营利润可能下降。\n\n海外的法规变了，海外的收入可能减少。"))

    def runner(*args, **more):
        result = plain(*args, **more)
        said = f"{risks}\n\n## 业务介绍 › 授权\n\n{royalty}" if more["url"].endswith("fy.pdf") else result.body_md
        return replace(result, body_md=said)

    site.runner = runner
    site.rows.append(site.row("二零二五年全年業績公告", "末期業績", "25/03/2026 12:00", "fy.pdf"))
    site.crawl(conn)
    year, sources = _ids(conn)["2025-12-31:FY"], enabled_sources(load_sources(settings.sources_path))
    scope = Scope(source_ids=[source.id for source in sources])

    def told(words: str) -> list[str]:
        listed = retrieval.search_fragments(conn, words, scope, sources, limit=20).fragments
        return [excerpt(item, (), filing=True).text for item in listed if item.asked and item.article_id == year]

    assert told("泡泡玛特年报 授权费") == [royalty]
    assert fire in told("泡泡玛特年报 中转仓")[0]
    for words in ("经营利润", "海外"):
        assert not any("可能" in said for said in told(f"泡泡玛特年报 {words}")), words


def test_what_the_company_expects_and_words_it_does_not_use(conn, site, settings):
    """问指引，摆公司给的那几个数，连着上面的引子；问的两样没有写在一起的，看它怎么讲前一样。"""
    text = "\n\n".join((
        "## 门店", "门店的陈列按季节更换，展望未来，我们会继续开店。" * 60,
        "## 骑手", "我们为骑手缴纳了养老保险和工伤保险，覆盖 30 个城市。",
        "## 业务展望", "于2026年第四季度，本公司预计：",
        "• 出货量为600至620万件，同比增长5%至8%。", "• 收入总额为人民币50亿元至人民币55亿元。"))
    plain = site.runner
    site.runner = lambda *args, **more: replace(plain(*args, **more), body_md=text)
    site.rows = site.rows[:1]
    site.crawl(conn)
    sources = enabled_sources(load_sources(settings.sources_path))
    scope = Scope(source_ids=[source.id for source in sources])

    def first(words) -> str:
        top = retrieval.search_fragments(conn, words, scope, sources, limit=20).fragments[0]
        return excerpt(top, (), filing=True).text

    for words in ("泡泡玛特财报 下季度指引", "泡泡玛特财报 四季度收入指引"):
        assert first(words) == (
            "于2026年第四季度，本公司预计：\n• 出货量为600至620万件，同比增长5%至8%。\n"
            "• 收入总额为人民币50亿元至人民币55亿元。")
    assert "养老保险和工伤保险" in first("泡泡玛特财报 骑手社保")


def test_a_filing_is_asked_how_much_comes_from_abroad(conn, site, settings):
    """正文里不写「海外」，只有一张按地区分收入的表。最近一份只列各地多少，占几成写在年报里：两份都摆。"""
    def table(name, *rows):
        head = f"| （人民币千元） | {name} |\n|" + " --- |" * (name.count("|") + 2)
        return "\n".join((head, *(f"| {row} |" for row in rows)))

    books = "\n\n## 合并利润表\n\n" + table(
        "2026年 | 2025年", "收入 | 5,000,000 | 4,000,000", "营业成本 | 3,000,000 | 2,500,000",
        "毛利 | 2,000,000 | 1,500,000", "所得税费用 | 300,000 | 200,000", "净利润 | 900,000 | 700,000")
    goods = table("2026年", "分产品 | ", "雨伞 | 3,000,000", "其他 | 2,000,000")
    told = {
        # 只讲了美洲一处的那一句不顶整个海外。
        "q3.pdf": "## 美洲\n\n美洲收入同比增长 19.5%，达到人民币 10 亿元，主要由于新开了门店。\n\n## 分部资料\n\n"
        + goods + "\n" + "\n".join(
            f"| {row} |" for row in ("分地区 | ", "境内 | 3,500,000", "境外 | 1,500,000")) + books,
        "fy.pdf": "## 营业收入构成\n\n" + table(
            "金额 | 占收入比重", "分地区 | | ", "境内 | 3,600,000 | 72%", "境外 | 1,400,000 | 28%") + books,
    }
    plain = site.runner

    def runner(*args, **more):
        name = more["url"].rsplit("/", 1)[-1]
        return replace(plain(*args, **more), body_md=told.get(name, "## 业务回顾\n\n这一期没有变化。"))

    site.runner = runner
    site.rows.append(site.row("二零二五年全年業績公告", "末期業績", "25/03/2026 12:00", "fy.pdf"))
    site.crawl(conn)
    sources = enabled_sources(load_sources(settings.sources_path))
    scope = Scope(source_ids=[source.id for source in sources])

    def first(words) -> list[str]:
        listed = retrieval.search_fragments(conn, words, scope, sources, limit=20).fragments
        return [excerpt(item, (), filing=True).text for item in listed if item.asked]

    amounts = "（人民币千元）\n分地区：\n境内：2026年 3,500,000\n境外：2026年 1,500,000"
    shares = "（人民币千元）\n分地区：\n境内：金额 3,600,000；占收入比重 72%\n境外：金额 1,400,000；占收入比重 28%"
    assert first("泡泡玛特财报 海外收入") == first("泡泡玛特财报 地区收入") == [amounts]
    assert first("泡泡玛特财报 海外收入为什么变") == first("泡泡玛特财报 各地区收入为什么下降") == [amounts]
    assert first("泡泡玛特财报 海外收入占比") == [amounts, shares]
    assert first("泡泡玛特年报 海外") == [shares] and first("泡泡玛特财报 日本") == []


def test_the_words_company_filing_are_not_the_name_of_the_source(conn, site, settings):
    """「上市公司财报造假」：来源就叫「公司财报」，以前当成在点它，作者写的一篇都不列。"""
    ids, note = _year_of_filings(conn, site, settings)
    fraud = _article(conn, settings, "看假账", "上市公司财报造假，先从存货和应收看起，利润能编，现金难编。" * 3)
    sources = enabled_sources(load_sources(settings.sources_path))
    scope = Scope(source_ids=[source.id for source in sources])

    def found(words) -> list[int]:
        return [hit.article_id for hit in retrieval.search_articles(conn, words, scope, sources).hits]

    assert found("上市公司财报造假")[0] == fraud and note in found("怎么看一家公司财报")
    assert found("泡泡玛特公司财报") == found("泡泡玛特 财报")
    assert found("泡泡玛特公司年报 存货周转天数")[0] == ids["2025-12-31:FY"]


def test_another_companys_filing_does_not_stand_in(conn, site, settings, monkeypatch):
    """库里没有它的财报，别家的财报写着毛利率也不是它的。按钮写明可以去取。"""
    monkeypatch.setattr(search_pages, "llm_configured", lambda _settings: True)
    _year_of_filings(conn, site, settings)
    filings = set(_ids(conn).values())
    named = _article(conn, settings, "示例针织", "示例针织的存货周转天数从 90 天降到 60 天，因为客户下单更早。" * 3)
    fetch, read = "如为上市公司，下载财报并用 AI 分析", ">AI 整理<"
    with TestClient(create_app(settings)) as client:
        def found(words, **more) -> tuple[list[int], str]:
            """一段一段列的几篇，接着是一篇一篇列的几篇。"""
            page = client.get("/search", params={"q": words, **more}).text
            places = [int(item) for item in re.findall(r'<h2 class="from"><a href="/articles/(\d+)', page)]
            data = client.get("/api/v1/search", params={"q": words, **more}).json()
            return places + [item["id"] for item in data["items"]], page

        asked, page = found("示例针织年报 存货周转天数")
        assert asked[0] == named and not filings.intersection(asked) and fetch in page and read not in page
        by_article = client.get("/search", params={"q": "示例针织年报 存货周转天数", "view": "article"}).text
        assert fetch in by_article and read not in by_article
        # 公司表里有它、没收它的财报的，一样。
        asked, page = found("工商银行年报 存货周转天数")
        assert asked and not filings.intersection(asked) and "用 AI 分析工商银行的财报" in page and read not in page
        # 说的是一类公司的、只在财报里找的，财报照列；限定了日期的，取来也用不上。
        several, page = found("消费公司年报 存货周转天数")
        assert filings.intersection(several) and read in page and fetch not in page
        assert filings.intersection(found("示例针织年报 存货周转天数", source=SOURCE)[0])
        assert fetch not in found("示例针织年报 存货周转天数", **{"from": "2026-01-01"})[1]
        assert filings.intersection(found("泡泡玛特和工商银行的年报 存货周转天数")[0])


def test_a_company_nobody_wrote_about_shows_its_filings(conn, site, settings):
    ids, note = _year_of_filings(conn, site, settings)
    conn.execute("UPDATE articles SET duplicate_of = %s WHERE id = %s", (ids["2025-12-31:FY"], note))
    conn.commit()
    sources = enabled_sources(load_sources(settings.sources_path))
    scope = Scope(source_ids=[source.id for source in sources])
    listed = retrieval.search_fragments(conn, "泡泡玛特", scope, sources, limit=4).fragments
    assert [item.article_id for item in listed] == [
        ids[key] for key in ("2026-09-30:Q", "2026-06-30:H1", "2026-03-31:Q", "2025-12-31:FY")]


def test_paid_batches_skip_filings(conn, site, settings):
    article_id = _article(conn, settings, "门店观察", "泡泡玛特的门店还在加，存货周转慢了一些。" * 6)
    site.crawl(conn)
    sources = load_sources(settings.sources_path)
    ids = [source.id for source in authored_sources(sources)]
    assert SOURCE in {source.id for source in enabled_sources(sources)} and SOURCE not in ids
    assert {row["id"] for row in digest.pending_articles(conn, ids, 50)} == {article_id}
    companies = [row["id"] for row in load_company_rows(conn)]
    assert {row["id"] for row in views.pending_articles(conn, companies, ids, 50)} <= {article_id}
    assert {row["id"] for row in mechanism.pending_articles(conn, ids, 50)} <= {article_id}


# ---- 问库 ------------------------------------------------------------------------------------


@pytest.fixture
def model(monkeypatch):
    return arranging.use(monkeypatch)


def test_a_question_reads_the_filing_and_checks_the_converted_amount(conn, site, settings, model):
    """表上是千元，开头那句写的是亿元：对得上就留着。换算错了的，改一遍还不对，去掉。"""
    site.rows = site.rows[:1]
    site.crawl(conn)
    asked = {"question": "泡泡玛特的存货是多少", "wait": True}
    said = "公司说存货周转慢了"

    def arrange(text):
        number, _said = arranging.block(text, "公司财报")
        return arranging.page(("库存", [arranging.pick(text, number, "存货：")]), lead=f"{said}，{{}}[{number}]。")

    with TestClient(create_app(settings)) as client:
        model.arrange = lambda text: arrange(text).replace("{}", "2026年第三季度末存货 54.7 亿元")
        right = client.post("/api/v1/ask", json=asked).json()
        model.arrange = lambda text: arrange(text).replace("{}", "2026年第三季度末存货 547 亿元")
        wrong = client.post("/api/v1/ask", json=asked).json()
    assert model.system("arrange").endswith(ask_module.FILING_PICKS)
    assert "公司财报" in model.text("arrange") and "存货：2026年 5,472,839" in model.text("arrange")
    assert right["status"] == "done" and right["citations"][0]["author"] == AUTHOR
    assert "54.7 亿元[1]" in right["stats"]["arranged"]["lead"] and right["stats"]["repair"]["found"] == 0
    assert wrong["stats"]["arranged"]["lead"] == "" and "547" in wrong["stats"]["repair"]["removed"][0]["wrong"][0]


def _read(conn, settings, question: str, purpose: str = "deep", **scope) -> list:
    """问库按这句话会读哪几段。"""
    sources = enabled_sources(load_sources(settings.sources_path))
    everyone = Scope(source_ids=[source.id for source in sources])
    form = ask_forms.clean("free", {"question": question})
    return ask_gather.gather(conn, form, replace(everyone, **scope), sources, purpose=purpose).passages


def _parts(passages) -> list[tuple[int, list[int]]]:
    """按先后读了哪几篇，各是第几块。"""
    return [(article, [passage.ord for passage in group])
            for article, group in groupby(passages, key=lambda passage: passage.article_id)]


def test_asking_about_a_filing_reads_it_from_the_first_page(conn, site, settings):
    """以前按相关度找，最近那一份只进来两段，散在好几期里。"""
    ids, note = _year_of_filings(conn, site, settings, "期内溢利为人民币 3 亿元。")
    newest, half, year = (ids[key] for key in ("2026-09-30:Q", "2026-06-30:H1", "2025-12-31:FY"))
    whole = {row["article_id"]: row["ords"] for row in conn.execute(
        "SELECT article_id, array_agg(ord ORDER BY ord) AS ords FROM article_chunks GROUP BY article_id")}
    # 最近那一份只有几张表，占不满份量，连它前面那一份也读。作者的文章照旧跟在后面。
    read = _parts(_read(conn, settings, "分析一下泡泡玛特最近的财报"))
    assert read[:2] == [(newest, whole[newest]), (half, whole[half])] and note in {article for article, _ in read[2:]}
    assert _parts(_read(conn, settings, "泡泡玛特年报讲了什么"))[0] == (year, whole[year])
    assert [article for article, _ in _parts(_read(conn, settings, "泡泡玛特历年财报的变化"))[:2]] == [newest, year]
    # 它自己报收入和利润的那一段标出来，一定交给排原文的那一步。问的是其中一块的不标。
    marked = [item for item in _read(conn, settings, "分析一下泡泡玛特最近的财报") if item.books]
    assert [(item.article_id, item.ord, item.books) for item in marked] == [(newest, 0, FIGURES), (half, 0, FIGURES)]
    assert "收入为人民币 20 亿元" in marked[0].body and "溢利为人民币 3 亿元" in marked[0].body
    assert not any(item.books for item in _read(conn, settings, "泡泡玛特年报里存货是多少"))
    mixed = [item for item in _read(conn, settings, "泡泡玛特最近的财报讲了什么，存货为什么变") if item.books]
    assert [(item.article_id, item.ord) for item in mixed] == [(newest, 0), (half, 0)]
    # 快答一次读完，财报最多占一半。没问财报的、只看作者的，照旧。
    fast = _read(conn, settings, "分析一下泡泡玛特最近的财报", "fast")
    assert fast[0].article_id == newest and sum(item.source_id == SOURCE for item in fast) <= 20
    assert {item.article_id for item in _read(conn, settings, "泡泡玛特为什么赚钱")} == {note}
    only = _read(conn, settings, "分析一下泡泡玛特最近的财报", source_ids=["fangwei-mp"])
    assert {item.article_id for item in only} == {note}


def test_a_question_about_a_reported_figure_reads_what_the_company_says(conn, site, settings):
    """没说要看财报的：按相关度找，排在前面的全是作者的文章，公司讲为什么变的那一段常常读不到。"""
    ids, note = _year_of_filings(conn, site, settings, "期内溢利为人民币 3 亿元。")
    newest = ids["2026-09-30:Q"]
    rows = conn.execute("SELECT ord, body FROM article_chunks WHERE article_id = %s ORDER BY ord", (newest,)).fetchall()
    said = next(row["ord"] for row in rows if "存货周转天数" in row["body"])
    for purpose in ("deep", "fast"):
        for question in ("泡泡玛特的存货周转天数为什么变长", "泡泡玛特的存货周转天数是多少"):
            read = _read(conn, settings, question, purpose)
            assert (read[0].article_id, read[0].ord) == (newest, said)
            assert note in {item.article_id for item in read}
            assert len({(item.article_id, item.ord) for item in read}) == len(read)
    # 大白话也一样。问的是生意的，不多读；只看作者的，一段财报都不读。
    assert _read(conn, settings, "泡泡玛特今年赚了多少钱", "fast")[0].article_id == newest
    assert {item.article_id for item in _read(conn, settings, "泡泡玛特靠什么赚钱")} == {note}
    only = _read(conn, settings, "泡泡玛特的存货周转天数为什么变长", source_ids=["fangwei-mp"])
    assert {item.article_id for item in only} == {note}


def test_a_long_filing_is_read_by_question_or_from_the_accounts(conn, site, settings):
    """装不下的：没问哪一块，先读经营讨论和报表，业务介绍最后；问了哪一块，写在最后一章里的也读得到。"""
    def chapter(name: str, start: int, count: int, extra: str = "") -> str:
        said = "".join(
            f"第{n}号事项说明了经营上的一处安排，涉及{n}家门店和{n}名店员。" for n in range(start, start + count))
        pieces = [said[at:at + 700] for at in range(0, len(said), 700)]
        return "\n\n".join([f"## {name}", *pieces, extra, ""])

    long = (chapter("业务介绍", 10_000, 1800) + chapter("管理层讨论与分析", 20_000, 1500)
            + chapter("财务报表", 30_000, 300, "单店盈亏平衡要九个月，坪效最高的是旗舰店。"))
    plain = site.runner
    site.runner = lambda *args, **more: replace(plain(*args, **more), body_md=long)
    site.rows = [site.row("二零二五年全年業績公告", "末期業績", "25/03/2026 12:00", "fy.pdf")]
    site.crawl(conn)
    filing = _ids(conn)["2025-12-31:FY"]
    rows = {row["ord"]: row for row in conn.execute(
        "SELECT ord, heading, body FROM article_chunks WHERE article_id = %s", (filing,))}
    assert sum(len(row["body"]) for row in rows.values()) > 120_000

    def read(question: str, purpose: str = "deep") -> list:
        found = [item for item in _read(conn, settings, question, purpose) if item.article_id == filing]
        assert [item.ord for item in found] == sorted({item.ord for item in found})
        return found

    whole = read("分析一下泡泡玛特的年报")
    chars = sum(len(item.body) for item in whole)
    assert 80_000 < chars <= 90_000 and {item.heading for item in whole} >= {"管理层讨论与分析", "财务报表"}
    assert any("单店盈亏平衡" in item.body for item in whole)
    asked = read("泡泡玛特年报里单店盈亏平衡要多久")
    assert any("单店盈亏平衡" in item.body for item in asked) and len(asked) < len(whole)
    quick = read("泡泡玛特年报里单店盈亏平衡要多久", "fast")
    assert any("单店盈亏平衡" in item.body for item in quick) and sum(len(item.body) for item in quick) <= 13_000


def test_a_filing_is_not_a_side_in_a_debate_nor_an_author_who_changed_his_mind(conn, site, settings, model):
    _article(conn, settings, "看多", "泡泡玛特的存货周转天数变长，是主动备货，门店增加会消化掉。" * 4)
    _article(conn, settings, "看空", "泡泡玛特的存货周转天数变长，是卖不动了，热度在退。" * 4, source_id="latepost")
    site.crawl(conn)
    with TestClient(create_app(settings)) as client:
        debate = client.post("/api/v1/ask", json={
            "form": "debate", "slots": {"topic": "泡泡玛特 存货周转天数"}, "wait": True}).json()
        change = client.post("/api/v1/ask", json={
            "form": "change", "slots": {"company": "泡泡玛特", "author": AUTHOR}, "wait": True})
    assert debate["status"] == "done"
    assert AUTHOR not in {item["author"] for item in debate["citations"]} and len(debate["citations"]) >= 2
    assert change.status_code == 400
    assert "可选作者" in change.text and AUTHOR not in change.text.split("可选作者")[-1]


def test_the_ask_pages_never_offer_filings_as_someone_with_a_view(conn, site, settings, monkeypatch):
    from researchlib.web import ask_home

    monkeypatch.setattr(ask_home, "llm_configured", lambda _settings: True)
    site.crawl(conn)
    with TestClient(create_app(settings)) as client:
        home = client.get("/ask", params={"author": "公司财报"}).text
        author = client.get("/authors/公司财报").text
        filing = client.get(f"/articles/{_ids(conn)['2026-09-30:Q']}").text
    # 可以只看财报。「看法怎么变的」里没有它，从它那一页点过来也不填上。
    assert '<option value="author:公司财报" selected>公司财报</option>' in home
    picker = home.split('name="slot_author"', 1)[1].split("</select>", 1)[0]
    assert "公司财报" not in picker and "<option selected>方伟</option>" in picker
    # 财报那一页的框只搜财报，没有「最近三个月的主要判断」可问。
    assert '<input type="hidden" name="author" value="公司财报">' in author and "让 AI" not in author
    # 一份财报上问的是数，不问它讲什么道理、看法怎么变的。
    rows = filing.split('<ul class="rows bare">', 1)[1].split("</ul>", 1)[0]
    assert re.findall(r'data-ask="([^"]+)"', rows) == list(article_ask.IN_A_FILING) and rows.count("<li>") == 3
