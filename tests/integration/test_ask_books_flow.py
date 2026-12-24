"""讲一家公司的账时带上它自己的利润表（ask_books）：真实数据库，财报、文章和模型都是编的。"""

from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

import arranging
from researchlib import ask as ask_module
from researchlib import ask_forms, ask_gather, ask_quotes
from researchlib.filings.library import Converted, save
from researchlib.filings.notices import Company, Notice
from researchlib.ingest.model import ParsedDoc
from researchlib.ingest.store import store_documents
from researchlib.mentions import CompanyMatcher, load_company_rows
from researchlib.sources import enabled_sources, load_sources
from researchlib.web.app import create_app
from researchlib.web.queries import Scope

HONG_KONG = ZoneInfo("Asia/Hong_Kong")
TOYS = Company("泡泡玛特", "hk", "09992", "1", date(2021, 1, 1))
WATER = Company("农夫山泉", "hk", "09633", "2", date(2021, 1, 1))


def _body(year: int, revenue: int) -> str:
    """一份年报：先是文字和分地区的收入，后面才是利润表。金额单位千元，收入 revenue 亿元。"""
    def row(name, share, *, minus=False):
        now, before = (f"{int(value * share):,}" for value in (revenue * 100_000, revenue * 80_000))
        return f"| {name} | ({now}) | ({before}) |" if minus else f"| {name} | {now} | {before} |"

    head = f"| （截至12月31日止年度，人民币千元） | {year}年 | {year - 1}年 |\n| --- | --- | --- |"
    regions = "\n".join(row(f"第{n}个地区的收入", 0.01) for n in range(1, 30))
    return "\n\n".join([
        "## 业务回顾", "[〔第 1 页〕](https://example.com/a.pdf#page=1)",
        f"{year}年公司的收入来自门店和网上，毛利率提高，主要由于产品卖得好。",
        "## 分地区收入", f"{head}\n{regions}",
        "## 综合损益表", "[〔第 2 页〕](https://example.com/a.pdf#page=2)", "\n".join([
            head, row("收益", 1), row("销售成本", 0.4, minus=True), row("毛利", 0.6),
            row("经销及销售开支", 0.2, minus=True), row("一般及行政开支", 0.1, minus=True), row("经营溢利", 0.3),
            row("所得税开支", 0.08, minus=True), row("年内溢利", 0.22),
        ]),
    ])


def _filing(conn, company: Company, year: int, revenue: int, *, span="FY") -> str:
    end, published = (date(year, 12, 31), datetime(year + 1, 3, 25, 12, tzinfo=HONG_KONG)) if span == "FY" else (
        date(year, 6, 30), datetime(year, 8, 20, 12, tzinfo=HONG_KONG))
    title = f"{company.name}{year}年{'全年' if span == 'FY' else '中期'}业绩公告"
    notice = Notice(company, end, span, title, title, published, f"https://example.com/{company.code}-{end}.pdf")
    item = Converted(notice, _body(year, revenue), 40, "0" * 64, 1)
    assert save(conn, "company-filings", item, CompanyMatcher(load_company_rows(conn))) == "inserted"
    conn.commit()
    return title


def _article(conn, settings, name, body, *, at=datetime(2026, 9, 1, 9, tzinfo=HONG_KONG)):
    source = next(item for item in load_sources(settings.sources_path) if item.id == "fangwei-mp")
    doc = ParsedDoc(external_id=name, title=name, published_at=at, body_md=body, raw_meta={}, image_refs=[])
    report = store_documents(conn, source=source, docs=[doc], data_dir=settings.data_dir, archive_files=1,
                             images_in_archive=0, errors=[])
    assert not report.errors, report.errors


@pytest.fixture
def library(conn, settings):
    """泡泡玛特五年的年报和一份中报，农夫山泉一份年报，方伟写它们的两篇。"""
    for year, revenue in ((2021, 45), (2022, 46), (2023, 63), (2024, 130), (2025, 371)):
        _filing(conn, TOYS, year, revenue)
    _filing(conn, TOYS, 2026, 172, span="H1")
    _filing(conn, WATER, 2025, 480)
    _article(conn, settings, "玩具的账", "泡泡玛特的商业模式靠会员复购，毛利率大概六成多，一年收两三百亿。" * 3)
    _article(conn, settings, "水的账", "农夫山泉的商业模式是占住水源，和泡泡玛特的差别是天天有人买。" * 3)
    return conn


def _gather(conn, settings, form, slots, *, purpose="deep", **scope):
    sources = enabled_sources(load_sources(settings.sources_path))
    scope = Scope(**{"source_ids": [source.id for source in sources], **scope})
    return ask_gather.gather(conn, ask_forms.clean(form, slots), scope, sources, purpose=purpose).passages


def _books(passages):
    return list(dict.fromkeys(passage.title for passage in passages if passage.books))


ALL_BOOKS = [f"泡泡玛特{period}业绩公告" for period in ("2026年中期", "2025年全年")]


def test_explaining_a_company_brings_its_own_income_statements(library, settings):
    slots = {"company": "泡泡玛特"}
    found = _gather(library, settings, "explain", slots)
    # 最近一份年报，带着上一年的数；比年报新的中报也带上。再早的不带，一页上最多摘一处。
    assert _books(found) == ALL_BOOKS
    books = [passage for passage in found if passage.books]
    assert found[:len(books)] == books and all(passage.heading.endswith("综合损益表") for passage in books)
    newest = next(passage for passage in books if passage.title.startswith("泡泡玛特2025"))
    assert "收益：2025年 37,100,000；2024年 29,680,000" in newest.body and "年内溢利：2025年 8,162,000" in newest.body
    assert len({(passage.article_id, passage.ord) for passage in found}) == len(found)
    assert any(passage.title == "玩具的账" for passage in found)
    # 只读一部分的一样；登记时先列的不找。
    fast = _gather(library, settings, "explain", slots, purpose="fast")
    assert _books(fast) == ALL_BOOKS
    assert _books(_gather(library, settings, "explain", slots, purpose="display")) == []


def test_the_scope_the_reader_chose_applies_to_the_books_too(library, settings):
    slots = {"company": "泡泡玛特"}
    assert _books(_gather(library, settings, "explain", slots, source_ids=["fangwei-mp"])) == []
    before = _gather(library, settings, "explain", slots, date_to=date(2024, 12, 31))
    assert _books(before) == ["泡泡玛特2023年全年业绩公告"]
    # 没收财报的公司照旧。
    _article(library, settings, "仓储店的账", "开市客的商业模式靠会员费，毛利率 11%。" * 5)
    assert _books(_gather(library, settings, "explain", {"company": "开市客"})) == []


def test_comparing_two_companies_or_testing_a_claim_brings_one_year_of_each(library, settings):
    found = _gather(library, settings, "compare", {"a": "泡泡玛特", "b": "农夫山泉"})
    assert _books(found) == [*ALL_BOOKS, "农夫山泉2025年全年业绩公告"]
    claim = {"claim": "泡泡玛特的毛利率这么高，所以一直会高下去"}
    assert _books(_gather(library, settings, "critique", claim)) == ALL_BOOKS
    claim = {"claim": "农夫山泉卖水比泡泡玛特卖玩具好"}
    assert _books(_gather(library, settings, "critique", claim)) == ["农夫山泉2025年全年业绩公告", *ALL_BOOKS]
    # 几位作者争什么、看法怎么变的，只看作者写的。
    assert _books(_gather(library, settings, "debate", {"topic": "泡泡玛特的毛利率"})) == []
    assert _books(_gather(library, settings, "change", {"author": "方伟", "company": "泡泡玛特"})) == []


LEAD = "泡泡玛特卖玩具，2025 年收了 371 亿元，毛利占六成"
REVENUE = '<tr><th scope="row">收益</th><td>37,100,000</td><td>29,680,000</td></tr>'


@pytest.fixture
def model(monkeypatch):
    """排的那一步：公司自己的利润表里摘三行，两份都选；作者写的选一处；开头照利润表写一句。"""
    model = arranging.use(monkeypatch)

    def arrange(text):
        books = [arranging.pick(text, f"《{title}》 · 公司自己的利润表", "收益：", "毛利：") for title in ALL_BOOKS]
        return arranging.page(
            ("一年的账", [books[1], books[0]]), ("为什么买了还买", [arranging.pick(text, "玩具的账", "会员复购")]),
            lead=f"{LEAD}[{books[1]['n']}]。",
        )

    model.arrange = arrange
    return model


def test_the_statement_is_picked_once_and_the_lead_is_checked_against_it(library, settings, model):
    asked = {"form": "explain", "slots": {"company": "泡泡玛特"}, "wait": True}
    with TestClient(create_app(settings)) as client:
        seen = client.post("/api/v1/ask", json={**asked, "preview": True}).json()
        assert model.calls == [] and {item["title"] for item in seen["citations"] if item["books"]} == set(ALL_BOOKS)
        made = client.post("/api/v1/ask", json=asked).json()
        page = client.get(f"/ask/{made['id']}").text
    assert ask_module.BOOKS_PICKS in model.system("arrange") and ask_module.FILING_PICKS in model.system("arrange")
    assert model.system("recheck").endswith(ask_module.BOOKS_CHECK)
    assert made["status"] == "done" and "unchecked" not in made["stats"]
    # 两份利润表只摆一份：先选的那份。
    cuts = [cut for group in made["stats"]["arranged"]["groups"] for cut in group["cuts"]]
    titles = {item["n"]: item["title"] for item in made["citations"]}
    assert [titles[cut["n"]] for cut in cuts] == [ALL_BOOKS[1], "玩具的账"]
    # 表上是千元，开头写的是亿元：对得上，一处不报。
    assert made["checks"] == [] and made["stats"]["repair"] == {"found": 0, "changed": 0, "removed": []}
    assert made["answer"].startswith(f"{LEAD}[") and LEAD in page
    # 只摘了几行，上面写着是哪一期、什么单位，几行排成一张表。
    rows = page.split('<p class="unit">（截至12月31日止年度，人民币千元）</p>', 1)[1].split("</div>", 1)[0]
    assert '<th scope="col">2025年</th><th scope="col">2024年</th>' in rows
    assert REVENUE in rows and '<th scope="row">毛利</th><td>22,260,000</td>' in rows


def test_a_wrong_amount_is_dropped_and_the_passages_stay(library, settings, model):
    arrange = model.arrange
    model.arrange = lambda text: arrange(text).replace("371 亿元", "317 亿元")
    with TestClient(create_app(settings)) as client:
        made = client.post(
            "/api/v1/ask", json={"form": "explain", "slots": {"company": "泡泡玛特"}, "wait": True}).json()
        page = client.get(f"/ask/{made['id']}").text
    [removed] = made["stats"]["repair"]["removed"]
    assert "317" in removed["sentence"] and made["stats"]["arranged"]["lead"] == ""
    assert "317 亿元" not in page and REVENUE in page  # 页面里还有随机的口令，光找「317」碰得上


def test_a_bug_in_the_checks_still_delivers_the_passages(library, settings, model, monkeypatch):
    monkeypatch.setattr(ask_quotes, "Evidence", lambda _passages: 1 / 0)
    with TestClient(create_app(settings)) as client:
        made = client.post(
            "/api/v1/ask", json={"form": "explain", "slots": {"company": "泡泡玛特"}, "wait": True}).json()
        page = client.get(f"/ask/{made['id']}")
    assert made["status"] == "done" and made["error"] == "" and made["answer"].startswith(f"{LEAD}[")
    assert made["stats"]["unchecked"] == "ZeroDivisionError: division by zero"
    assert page.status_code == 200 and REVENUE in page.text
