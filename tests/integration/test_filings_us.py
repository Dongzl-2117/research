"""美股财报从公开目录到页面：目录、10-Q、6-K 的新闻稿都是编的（tests/sec_pages.py），转换和数据库是真的。"""

import json
from datetime import date

import pytest
from fastapi.testclient import TestClient

import arranging
import sec_pages
from researchlib import ask as ask_module
from researchlib.filings import convert, crawl, passages
from researchlib.filings.notices import Company
from researchlib.translate import inventory, service
from researchlib.web.app import create_app

SOURCE = "company-filings"
TODAY = date(2026, 12, 23)
APPLE = Company("苹果", "us", "AAPL", "1", date(2026, 1, 1), year_end=9)
PDD = Company("拼多多", "us", "PDD", "2", date(2026, 1, 1), release="_6k")
QUARTER = "苹果2026财年第三季度报告（截至2026年6月）"
RELEASE = "拼多多2026年第三季度业绩公告"


class Site:
    """假的美国证监会：公开目录、列附件的那一页、两份正文。"""

    def __init__(self):
        self.asked: list[str] = []
        self.rows = {
            "CIK0000000001.json": [sec_pages.filed("10-Q", "2026-06-27", "2026-07-31", "exmp-20260627.htm")],
            "CIK0000000002.json": [sec_pages.filed("6-K", "2026-11-19", "2026-11-19", "ex7_6k.htm", number=7)],
        }

    def get(self, url: str, form: dict | None) -> bytes:
        name = url.rsplit("/", 1)[-1]
        if name in self.rows:
            return sec_pages.directory(self.rows[name])
        self.asked.append(name)
        if name.endswith("-index.htm"):
            return sec_pages.exhibits(("ex7_6k.htm", "6-K"), ("ex7_ex99-1.htm", "EX-99.1"))
        return sec_pages.release() if "ex99" in name else sec_pages.quarter()

    def crawl(self, conn, **options) -> crawl.Report:
        return crawl.crawl(
            conn, SOURCE, [APPLE, PDD], get=self.get, today=TODAY, pause=0, say=lambda _line: None,
            runner=lambda payload, _market, **said: convert.convert_web(payload, **said), **options)


@pytest.fixture
def ids(conn) -> dict[str, int]:
    conn.execute("DELETE FROM app_state WHERE key = %s", (crawl.FAILURES_KEY,))
    conn.commit()
    report = Site().crawl(conn)
    assert report.saved == [RELEASE, QUARTER] and report.failed == []
    rows = conn.execute("SELECT id, title FROM articles WHERE source_id = %s", (SOURCE,)).fetchall()
    return {row["title"]: row["id"] for row in rows}


def test_both_kinds_are_stored_once_under_their_companies(conn, ids):
    rows = {row["title"]: row for row in conn.execute(
        "SELECT a.title, a.raw_meta, c.name_zh FROM articles a JOIN article_mentions m ON m.article_id = a.id"
        " JOIN companies c ON c.id = m.company_id").fetchall()}
    assert {title: row["name_zh"] for title, row in rows.items()} == {QUARTER: "苹果", RELEASE: "拼多多"}
    report, release = rows[QUARTER]["raw_meta"], rows[RELEASE]["raw_meta"]
    assert report["tally"]["lost"] == report["tally"]["wrong"] == report["tally"]["misdated"] == 0
    assert report["tally"]["dated"] == 12 and report["lead"].startswith("截至2026年6月27日的三个月，收入 59.00 亿美元")
    assert (release["url"].rsplit("/", 1)[-1], release["listed"].rsplit("/", 1)[-1]) == ("ex7_ex99-1.htm", "ex7_6k.htm")
    again = Site()
    assert again.crawl(conn, redo=True).saved == [] and again.asked == []


@pytest.mark.parametrize(("question", "title", "words"), [
    ("苹果 毛利率", QUARTER, "Gross margin percentage"), ("苹果 摊薄每股收益", QUARTER, "Diluted"),
    ("拼多多 营业成本", RELEASE, "Costs of revenues"), ("gross margin", QUARTER, "Gross margin"),
])
def test_english_filings_are_found_with_chinese_words(ids, settings, question, title, words):
    with TestClient(create_app(settings)) as client:
        found = client.get("/api/v1/search", params={"q": question}).json()["items"]
    assert found[0]["title"] == title
    assert words.lower() in json.dumps(found[0], ensure_ascii=False).lower()


def test_the_reading_page(ids, settings):
    with TestClient(create_app(settings)) as client:
        page = client.get(f"/articles/{ids[QUARTER]}").text
        quoted = client.get(f"/articles/{ids[QUARTER]}?chunk=0").text
        listed = client.get("/authors/公司财报").text
    assert "由程序从美国证监会网站的英文原件转换" in page and "公告 PDF" not in page
    assert 'data-lost="0" data-wrong="0" data-drawn="0" data-dated="12" data-misdated="0"' in page
    assert '<div class="prose filing" lang="en">' in page
    assert '<td>Total net sales <small class="filing-zh" lang="zh-CN">净销售收入合计</small></td>' in page
    assert "Gross margin percentage increased during the third quarter" in page
    assert '<tr class="is-quoted">' in quoted
    assert "收入 59.00 亿美元，同比增长 12.1%" in listed


def test_filings_are_never_sent_to_be_translated(conn, ids, settings):
    """官方文件一个字不改；一份年报也抵得上几十篇文章的译制费。"""
    assert ids and service.list_pending_english(conn) == []
    counted = inventory.collect(conn, settings, pages=False)
    assert not any(set(found) & set(ids.values()) for found in counted["ids"].values())


def test_a_question_in_chinese_reads_the_english_filing(ids, settings, monkeypatch):
    model = arranging.use(monkeypatch)
    model.arrange = lambda text: arranging.page(
        ("收了多少，剩了多少", [arranging.pick(text, 1, "Net income")]), lead="净利润 14 亿美元[1]。",
    )
    with TestClient(create_app(settings)) as client:
        made = client.post("/api/v1/ask", json={"question": "苹果的净销售收入和净利润是多少", "wait": True}).json()
        page = client.get(f"/ask/{made['id']}").text
    given = model.text("arrange")
    assert model.system("arrange").endswith(ask_module.FILING_PICKS)
    assert "Net income〔净利润〕：2026年6月27日止三个月 $1,400" in given
    assert made["status"] == "done" and made["stats"]["arranged"]["lead"] == "净利润 14 亿美元[1]。"
    assert made["stats"]["repair"]["removed"] == [] and "Net income" in page
    assert "chinese" not in model.steps() and "chinese" not in made["stats"]  # 表格的行配着中文的科目名，不用译


def test_the_english_words_come_with_their_chinese(ids, settings, monkeypatch):
    """挑出来的英文原文配一份中文：页面上译文在上、原文在下，表格的行照旧。译文的数对不上，只摆英文。"""
    model = arranging.use(monkeypatch)
    model.arrange = lambda text: arranging.page(
        ("赚得多了", [arranging.pick(text, "Gross", "Gross margin percentage"), arranging.pick(text, 1, "Net income")]),
        lead="毛利率涨了[1]。",
    )
    asked = {"question": "苹果的毛利率为什么变", "wait": True}
    said = "2026财年第三季度的毛利率比上年同期高。"
    model.chinese = json.dumps({"1": said}, ensure_ascii=False)
    with TestClient(create_app(settings)) as client:
        made = client.post("/api/v1/ask", json=asked).json()
        page = client.get(f"/ask/{made['id']}").text
        model.chinese = json.dumps({"1": "毛利率涨到了 99.9%。"}, ensure_ascii=False)
        wrong = client.post("/api/v1/ask", json=asked).json()
        plain = client.get(f"/ask/{wrong['id']}").text
    first, second = made["stats"]["arranged"]["groups"][0]["cuts"]
    assert first["zh"] == said and first["text"].startswith("Gross margin percentage") and "zh" not in second
    assert list(json.loads(model.text("chinese"))) == ["1"] and made["stats"]["chinese"]["done"] == 1
    assert f"> 译文：{said}" in made["answer"]
    shown, rest = page[page.index('id="p-1"'):].split('id="p-2"')
    assert shown.index(said) < shown.index('<div class="filed" lang="en">') < shown.index("different mix of products")
    assert "译文，附原文" in shown and "译文，附原文" not in rest and "Net income" in rest
    assert wrong["id"] != made["id"] and wrong["status"] == "done" and "99.9" in str(wrong["stats"]["chinese"]["wrong"])
    assert "译文，附原文" not in plain and "different mix of products" in plain


def test_the_latest_quarter_is_the_newest_filing(conn, settings, monkeypatch):
    """读到的是早先一份，开头写成「最近一季」：换成它自己说的那一期。库里最近的是哪一份，写的时候就告诉模型。"""
    older = "苹果2026财年第二季度报告（截至2026年3月）"
    site = Site()
    site.rows["CIK0000000001.json"].append(
        sec_pages.filed("10-Q", "2026-03-28", "2026-05-01", "exmp-20260328.htm", number=3))
    conn.execute("DELETE FROM app_state WHERE key = %s", (crawl.FAILURES_KEY,))
    conn.commit()
    assert sorted(site.crawl(conn).saved) == sorted([RELEASE, QUARTER, older])
    model = arranging.use(monkeypatch)
    model.arrange = lambda text: arranging.page(
        ("最近一季卖得多了", [arranging.pick(text, 1, "Net income")]), lead="最近一季净利润 14 亿美元[1]。")
    with TestClient(create_app(settings)) as client:
        old, new = (
            client.post("/api/v1/ask", json={"question": question, "wait": True}).json()
            for question in ("苹果2026财年第二季度财报的净利润是多少", "苹果的净利润是多少"))
        page = client.get(f"/ask/{old['id']}").text
    given = [text for step, _system, text in model.calls if step == "arrange"]
    assert all(f"最近的一份财报：《{QUARTER}》。" in text for text in given)
    assert {item["title"] for item in old["citations"]} == {older}
    arranged = old["stats"]["arranged"]
    assert arranged["lead"] == "截至2026年3月那一季净利润 14 亿美元[1]。"
    assert arranged["groups"][0]["title"] == "截至2026年3月那一季卖得多了" and "截至2026年3月那一季卖得多了" in page
    assert new["citations"][0]["title"] == QUARTER
    assert new["stats"]["arranged"]["lead"] == "最近一季净利润 14 亿美元[1]。"


def test_the_whole_filing_gets_chinese_once(conn, ids, settings, monkeypatch, capsys):
    """整份配中文：译过的记下来，第二晚不再问；官方的正文不动；没译成的只有英文，第二晚再试一次。"""
    asked = []

    def chat(_settings, messages, *, usage, json_object):
        given = json.loads(messages[1]["content"])
        asked.append(given)
        if "heads" in given:
            return json.dumps({"names": {}, "heads": {one: "小节" for one in given["heads"]},
                               "rows": {one: "一行" for one in given["rows"]}}), "fake"
        return json.dumps({at: "" if "Gross margin percentage" in text else f"译文{text}译文译文译文译文"
                           for at, text in given.items()}), "fake"

    monkeypatch.setattr(passages, "chat", chat)
    monkeypatch.setattr(passages, "faults", lambda _text, chinese: [] if chinese else ["没有交回来"])
    monkeypatch.setattr(passages, "llm_configured", lambda _settings: True)
    monkeypatch.setattr(passages.Settings, "from_env", staticmethod(lambda: settings))
    before = conn.execute("SELECT md5(string_agg(body_md, '' ORDER BY id)) AS all FROM articles").fetchone()["all"]
    conn.commit()
    assert passages.main(["--dry-run"]) == 0 and asked == []
    assert "2 份英文财报要译" in capsys.readouterr().out
    assert passages.main([]) == 0 and asked
    with TestClient(create_app(settings)) as client:
        page = client.get(f"/articles/{ids[QUARTER]}").text
    assert "中文由 AI 翻译，以英文为准" in page and '<p class="filing-en">' in page
    assert "<p>Gross margin percentage increased" in page or "Gross margin percentage increased" in page
    assert passages.main([]) == 0  # 第二晚只补没译成的那一份
    first = len(asked)
    assert passages.main([]) == 0 and len(asked) == first
    runs = conn.execute("SELECT left_over, tries FROM filing_passage_runs ORDER BY tries").fetchall()
    assert len(runs) == 2 and runs[-1]["tries"] == passages.TRIES and runs[-1]["left_over"] > 0
    after = conn.execute("SELECT md5(string_agg(body_md, '' ORDER BY id)) AS all FROM articles").fetchone()["all"]
    assert after == before
    # 换了版本：「多了少了、因为什么」的段旧版译的重译，别的不动。
    def texts():
        return [text for given in asked if "heads" not in given for text in given.values()]

    hard = next(text for text in texts() if "Gross margin" not in text)
    monkeypatch.setattr(passages, "intricate", lambda text: text == hard)
    conn.execute("UPDATE filing_passage_runs SET version = 1, tries = 1, left_over = 0")
    conn.commit()
    asked.clear()
    assert passages.main([]) == 0
    assert hard in texts() and all(text == hard or "Gross margin percentage" in text for text in texts())
    done = conn.execute("SELECT version, count(*) AS n FROM filing_passages WHERE chinese <> '' GROUP BY 1").fetchall()
    assert {row["version"]: row["n"] for row in done}[passages.INTRICATE] == 1
    asked.clear()
    conn.commit()
    assert passages.main(["--recent", "--show", "--force", "--article-id", str(ids[QUARTER])]) == 0 and asked
