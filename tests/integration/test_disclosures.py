"""年报里讲生意的几章、招股书、公告、投资者问答、逐字稿从抓取到搜索：公告列表、PDF、转换结果都是编的，数据库是真的。"""

import json
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from researchlib import ask_filings, ask_forms, ask_gather, retrieval
from researchlib.filings import (
    FORMAT,
    NotWanted,
    books,
    call_sites,
    convert,
    crawl,
    disclosures,
    in_their_words,
    ledger,
    on_subjects,
    papers,
)
from researchlib.filings.library import store
from researchlib.filings.notices import HONG_KONG, Company
from researchlib.filings.papers import ANNUAL, CASH, KINDS, PROSPECTUS, RELATIONS, UPDATE
from researchlib.mentions import CompanyMatcher, load_company_rows
from researchlib.retrieval import search_fragments
from researchlib.sources import authored_sources, enabled_sources, load_sources
from researchlib.translate.service import list_pending_english
from researchlib.web.app import create_app
from researchlib.web.queries import Scope
from researchlib.web.search_pages import excerpt

SOURCE = "company-disclosures"
TODAY = date(2026, 12, 23)
TOYS = Company("泡泡玛特", "hk", "09992", "1000068054", date(2026, 1, 1))
BATTERY = Company("宁德时代", "cn", "300750", "GD165627", date(2026, 1, 1))
BOOK = """## 业务

### 概览

[〔第 128 页〕](https://example.org/book.pdf#page=128)

我们是潮流玩具公司，靠盲盒复购赚钱：顾客为了集齐一套会反复买，机器人商店租金低，一台几个月就回本。

### 我们的价值观

我们尊重设计师，不赚快钱，一个形象至少养三年再判断值不值得做下去。

### 我们的优势

设计师愿意把新形象先给我们，靠的是独家授权和全国的机器人商店，这样的优势别人很难复制。

### 机器人商店

放在商场中庭和地铁站，一台占两平方米，补货的人一周来两次。
"""
# 年报里挑出来的几章。主席报告那一段，三月的业绩公告里已经写过了。
SAID_BEFORE = "二零二五年我们新开了一百二十家门店，把机器人商店放进机场和高铁站，单店收入比前一年多了一成。"
YEARLY = f"""## 主席报告

[〔第 6 页〕](https://example.org/2025.pdf#page=6)

{SAID_BEFORE}

## 业务介绍

### 业务概览

[〔第 20 页〕](https://example.org/2025.pdf#page=20)

我们主要从事潮流玩具的设计和零售，收入大部分来自自己的门店和机器人商店，其余来自批发给经销商。

### 销售渠道

#### 竞争

[〔第 31 页〕](https://example.org/2025.pdf#page=31)

我们与绿叶玩具、港湾玩具及晨豆文化等潮玩品牌竞争，它们也在和设计师签独家授权。
"""
TALK = """### 经营性现金流为什么下降？

[〔第 2 页〕](https://example.org/talk.pdf#page=2)

公司把付给供应商的账期缩短到六十天以内，钱付得更早，所以经营性现金流净额下降，和销售回款没有关系。

### 换电站今年建了多少座，什么时候能收回本钱……

[〔第 3 页〕](https://example.org/talk.pdf#page=3)

问：我们看到同行都在路边建换电站，请问公司的换电站今年建了多少座，什么时候能收回本钱，建得这么快会不会拖累毛利率？

一座一座地算账，开满一年的都收得回租金和电费。换电站放在货车每天要走的路上，一天换五十块电池就不亏。今年建成的八百座里，六百座在高速公路边上。
"""
# 年报里的合并现金流量表，单取出来的。
PAID = """## 合并现金流量表

### 经营活动

[〔第 130 页〕](https://example.org/2025.pdf#page=130)

| 人民币千元 | 2025年 | 2024年 |
| --- | --- | --- |
| 经营所得现金 | 1,300,000 | 1,100,000 |
| 经营活动所得现金净额 | 1,200,000 | 900,000 |

### 投资活动

[〔第 130 页〕](https://example.org/2025.pdf#page=130)

| 人民币千元 | 2025年 | 2024年 |
| --- | --- | --- |
| 购买物业、厂房及设备 | (300,000) | (250,000) |
| 投资活动所用现金净额 | (250,000) | (200,000) |

### 融资活动

[〔第 131 页〕](https://example.org/2025.pdf#page=131)

| 人民币千元 | 2025年 | 2024年 |
| --- | --- | --- |
| 融资活动所用现金净额 | (400,000) | (100,000) |

### 现金的变动

[〔第 131 页〕](https://example.org/2025.pdf#page=131)

| 人民币千元 | 2025年 | 2024年 |
| --- | --- | --- |
| 现金及现金等价物增加净额 | 550,000 | 600,000 |
"""
# 两份财报中间登的公告。
SOLD = """本公司董事会宣布本集团2026年第三季度的最新业务状况：

（1）整体收益同比增长45%至50%；

（2）机器人商店收益同比下跌10%至15%。
"""
SPOKEN = """## Prepared remarks

### Jane Doe, CEO

Revenue grew because shoppers in Osaka and Paris came back to our stores, and the vending machines paid for themselves.

## Questions and answers

### Mary Major (Example Bank): Why did gross margin fall in the vending business?

**Mary Major:** Thanks for taking my question. Why did gross margin fall in the vending business?

**Jane Doe:** Freight. We flew in the holiday toys because the ships were late, and that cost us two points of margin.
Disney does the same every winter, and Tencent asked us about it too.
"""


class Site:
    """假的港交所和巨潮，记着查了谁的列表、取了哪几份。"""

    def __init__(self):
        self.talks = {f"122500000{n}": f"2026年{month}月20日投资者关系活动记录表" for n, month in ((2, 10), (1, 8))}
        self.yearly: list[tuple[str, str]] = []  # 登着的年报：哪一天、哪个文件
        self.news: list[tuple[str, str, str, str]] = []  # 登着的公告：哪一天、哪个文件、标题、类别
        self.mainland: dict[str, str] = {}  # 巨潮上登着的公告：编号、标题
        self.listed: list[str] = []
        self.asked: list[str] = []
        self.paid = False  # 年报里的现金流量表也取不取
        self.down = False
        self.slides: set[str] = set()
        self.broken: set[str] = set()

    def get(self, url: str, form: dict | None) -> bytes:
        if self.down:
            raise crawl.DownloadError("HTTP 503")
        if "t1code=40000" in url:
            self.listed.append(ANNUAL)
            return json.dumps({"result": json.dumps([{
                "TITLE": "年報", "LONG_TEXT": "財務報表/環境、社會及管治資料 - [年報]", "DATE_TIME": f"{day} 17:01",
                "FILE_LINK": f"/listedco/{name}"} for day, name in self.yearly])}).encode()
        if "t1code=10000" in url:
            self.listed.append(UPDATE)
            return json.dumps({"result": json.dumps([{
                "TITLE": title, "LONG_TEXT": f"公告及通告 - [{category}]", "DATE_TIME": f"{day} 16:30",
                "FILE_LINK": f"/listedco/{name}"} for day, name, title, category in self.news])}).encode()
        if "titleSearchServlet" in url:
            self.listed.append(PROSPECTUS)
            return json.dumps({"result": json.dumps([{
                "TITLE": "全球發售", "LONG_TEXT": "上市文件 - [發售以供認購]", "DATE_TIME": "01/12/2020 06:20",
                "FILE_LINK": "/listedco/book.pdf"}])}).encode()
        if "hisAnnouncement" in url:
            talks = form["tabName"] == "relation"
            self.listed.append(RELATIONS if talks else UPDATE)
            return json.dumps({"announcements": [
                {"announcementTitle": title, "announcementId": number, "adjunctUrl": f"finalpage/{number}.PDF",
                 "announcementTime": 1792497600000 - 5_184_000_000 * (number == "1225000001")}
                for number, title in (self.talks if talks else self.mainland).items()]}).encode()
        self.asked.append(url.rsplit("/", 1)[-1])
        return b"%PDF-1.7 " + url.encode()

    def runner(self, kind: papers.Kind, payload: bytes, url: str) -> papers.Text:
        name = url.rsplit("/", 1)[-1]
        if name in self.slides:
            raise NotWanted("附的是演示稿，字散在图上")
        if name in self.broken:
            raise convert.ConvertError("转换超过 300 秒")
        body = {PROSPECTUS: BOOK, CASH: PAID, ANNUAL: YEARLY, UPDATE: SOLD}.get(kind.name) or TALK.replace(
            "第 2 页", f"第 {name[9]} 页")
        return papers.Text(body, 600, kind.lead(body))

    def crawl(self, conn, *, today: date = TODAY, **options) -> crawl.Report:
        self.listed, self.asked = [], []
        options.setdefault("kinds", [kind for kind in KINDS.values() if self.paid or kind.name != CASH])
        return disclosures.crawl(
            conn, SOURCE, [TOYS, BATTERY], get=self.get, runner=self.runner, today=today, pause=0,
            say=lambda _line: None, **options)


@pytest.fixture
def site(conn):
    conn.execute("DELETE FROM app_state WHERE key = %s", (disclosures.FAILURES_KEY,))
    conn.commit()
    return Site()


def _stored(conn) -> dict[str, dict]:
    rows = conn.execute("SELECT * FROM articles WHERE source_id = %s", (SOURCE,)).fetchall()
    return {row["external_id"]: row for row in rows}


def test_new_papers_are_stored_and_a_prospectus_is_looked_for_only_once(conn, site):
    report = site.crawl(conn)
    assert report.saved == [
        "泡泡玛特招股书（2020年12月）", "宁德时代投资者问答（2026年10月20日）", "宁德时代投资者问答（2026年8月20日）"]
    assert not report.needs_a_look and report.companies == 2
    book = _stored(conn)["09992:prospectus"]
    assert book["raw_meta"]["url"] == "https://www1.hkexnews.hk/listedco/book.pdf"
    assert book["raw_meta"]["paper"] == PROSPECTUS and "period_end" not in book["raw_meta"]
    assert book["raw_meta"]["lead"].startswith("我们是潮流玩具公司")
    attached = conn.execute(
        "SELECT c.name_zh, m.depth FROM article_mentions m JOIN companies c ON c.id = m.company_id"
        " WHERE m.article_id = %s", (book["id"],)).fetchall()
    assert [(row["name_zh"], row["depth"]) for row in attached] == [("泡泡玛特", "title")]
    # 没有报表，不认数。
    assert conn.execute("SELECT 1 FROM filing_ledger WHERE article_id = %s", (book["id"],)).fetchone() is None
    again = site.crawl(conn)
    assert site.listed == [ANNUAL, UPDATE, UPDATE, RELATIONS] and site.asked == [] and again.saved == []
    site.talks["1225000003"] = "2026年10月21日投资者关系活动记录表"
    assert site.crawl(conn).saved == ["宁德时代投资者问答（2026年10月20日）"]


def test_only_the_kind_whose_converter_changed_is_converted_again(conn, site):
    site.crawl(conn)
    newer = replace(KINDS[PROSPECTUS], version=KINDS[PROSPECTUS].version + 1)
    kinds = [newer, KINDS[RELATIONS]]
    assert site.crawl(conn, kinds=kinds).updated == [] and site.asked == []  # 没写 --redo
    report = site.crawl(conn, kinds=kinds, redo=True)
    assert site.asked == ["book.pdf"] and report.unchanged == 1  # 字没变，版本记上了
    assert _stored(conn)["09992:prospectus"]["raw_meta"]["converter"] == newer.version
    assert site.crawl(conn, kinds=kinds, redo=True).unchanged == 0 and site.asked == []


def _announced(conn, *lines: str) -> int:
    """三月登的全年业绩公告，在财报那个来源里。"""
    body = "\n\n".join(("## 财务摘要", "[〔第 1 页〕](https://example.org/fy.pdf#page=1)", *lines))
    matcher = CompanyMatcher(load_company_rows(conn))
    store(conn, "company-filings", matcher, external_id="09992:2025-12-31:FY",
          title="泡泡玛特2025年第四季度及全年业绩公告", body_md=f"{body}\n",
          published_at=datetime(2026, 3, 25, 12, tzinfo=HONG_KONG),
          meta={"format": FORMAT, "company": "泡泡玛特", "code": "09992", "market": "hk", "period_end": "2025-12-31",
                "period": "FY"})
    conn.commit()
    return conn.execute("SELECT id FROM articles WHERE external_id = '09992:2025-12-31:FY'").fetchone()["id"]


def test_an_annual_report_adds_what_the_announcement_left_out(conn, site):
    """只收最近一年的；三月的业绩公告里写过的那一段不再存；隔着几级小标题，每一段也写着在哪一章。"""
    _announced(conn, SAID_BEFORE)
    site.yearly = [("24/04/2025", "2024.pdf"), ("23/04/2026", "2025.pdf")]
    assert site.crawl(conn).saved == [
        "泡泡玛特年报（2025年）", "泡泡玛特招股书（2020年12月）", "宁德时代投资者问答（2026年10月20日）",
        "宁德时代投资者问答（2026年8月20日）"]
    paper = _stored(conn)["09992:annual:2025"]
    assert paper["raw_meta"]["paper"] == ANNUAL and "period_end" not in paper["raw_meta"]
    assert "新开了一百二十家门店" not in paper["body_md"] and "主席报告" not in paper["body_md"]
    assert paper["raw_meta"]["lead"].startswith("我们主要从事潮流玩具的设计和零售")
    passages = conn.execute(
        "SELECT heading FROM article_chunks WHERE article_id = %s ORDER BY ord", (paper["id"],)).fetchall()
    assert [row["heading"] for row in passages] == ["业务介绍 › 业务概览", "业务介绍 › 销售渠道 › 竞争"]
    # 明年的来了，多存一份；转过的不再下载。
    site.yearly.append(("22/04/2027", "2026.pdf"))
    assert site.crawl(conn).saved == ["泡泡玛特年报（2026年）"] and site.asked == ["2026.pdf"]


def test_an_annual_report_that_only_repeats_the_announcement_is_put_aside(conn, site):
    _announced(conn, *(line for line in YEARLY.splitlines() if line and line[0] not in "#["))
    site.yearly = [("23/04/2026", "2025.pdf")]
    report = site.crawl(conn)
    assert report.refused == ["泡泡玛特年报（2025年）：同一年的业绩公告里都写着了"] and not report.needs_a_look
    assert site.crawl(conn).refused == [] and site.asked == []


def test_the_years_take_their_cash_from_the_annual_report(conn, site, settings):
    """业绩公告里没有现金流量表：经营现金流、资本开支从年报里单取的那张来，点开的是那一张的那一段。"""
    number = _announced(conn, "（截至12月31日止年度，人民币百万元）\n收入：2025年 9,000；2024年 8,000\n"
                              "年内盈利：2025年 900；2024年 800")
    site.yearly, site.paid = [("23/04/2026", "2025.pdf")], True
    assert "泡泡玛特现金流量表（2025年）" in site.crawl(conn).saved
    book = _stored(conn)["09992:cash:2025"]
    report, = books.load(conn, article_ids=[number])
    cash, capex = report.cell(ledger.CASH, 12), report.cell(ledger.CAPEX, 12)
    assert (cash.value, cash.last, cash.article_id) == (1.2e9, 9e8, book["id"]) and capex.value == 3e8
    told = conn.execute(
        "SELECT body FROM article_chunks WHERE article_id = %s AND ord = %s", (book["id"], capex.at)).fetchone()
    assert "购买物业、厂房及设备" in told["body"]
    # 它不是一份单列的文件，也不算一份财报。
    assert all(paper.kind != CASH for paper in books.papers(conn))
    with TestClient(create_app(settings)) as client:
        page = client.get(f"/articles/{book['id']}").text
    assert "仅保留合并现金流量表" in page and "1,200,000" in page


def test_what_a_company_announces_between_two_reports_is_kept(conn, site, settings):
    """季度的销售收下，标题写着哪天、哪件事；派息的不下载。没写是哪件事的，拿正文头一句补在标题里。搜「泡泡玛特公告」摆在前面。"""
    site.news = [
        ("27/10/2026", "0269.pdf", "自願公告 - 2026年第三季度最新業務狀況", "營運業績最新情況/業務發展最新情況"),
        ("26/08/2026", "0100.pdf", "派發中期股息", "股息或分派"),
        ("09/02/2026", "1221.pdf", "自願公告", "其他-雜項")]
    newer, older = (
        "泡泡玛特公告（2026年10月27日，2026年第三季度最新业务状况）",
        "泡泡玛特公告（2026年2月9日，2026年第三季度的最新业务状况：整体收益同比增长45%至50%）")
    assert site.crawl(conn, kinds=[KINDS[UPDATE]]).saved == [newer, older]
    assert sorted(site.asked) == ["0269.pdf", "1221.pdf"]
    meta = _stored(conn)["09992:update:0269"]["raw_meta"]
    assert meta["paper"] == UPDATE and meta["official_title"] == "自願公告 - 2026年第三季度最新業務狀況"
    assert site.crawl(conn, kinds=[KINDS[UPDATE]]).saved == [] and site.asked == []
    assert [title for title, _text in _shown(conn, settings, "泡泡玛特公告")[:2]] == [newer, older]
    title, text = _shown(conn, settings, "泡泡玛特公告 机器人商店")[0]
    assert title == newer and "机器人商店收益同比下跌10%至15%" in text


def test_a_mainland_company_is_read_at_cninfo(conn, site, settings, monkeypatch):
    """A 股公司的登在巨潮：底下摆的是和标题说到一处的那句，上亿的钱写成多少亿；搜「宁德时代公告」摆在前面。"""
    site.mainland = {
        "1225000007": "宁德时代：关于拟投资设立全资子公司的公告", "1225000008": "2026年第一次临时股东会决议公告"}
    bought = ("电池要用的矿，今年涨了一倍。\n\n"
              "公司拟出资30,000,000,000元投资设立全资子公司样本矿业，把几处锂矿装进去。\n")
    monkeypatch.setattr(site, "runner", lambda kind, _payload, _url: papers.Text(bought, 3, kind.lead(bought)))
    title = "宁德时代公告（2026年10月20日，拟投资设立全资子公司）"
    assert site.crawl(conn, kinds=[KINDS[UPDATE]]).saved == [title] and site.asked == ["1225000007.PDF"]
    meta = _stored(conn)["300750:update:1225000007"]["raw_meta"]
    assert meta["lead"] == "公司拟出资300亿元投资设立全资子公司样本矿业，把几处锂矿装进去"
    assert meta["market"] == "cn" and not meta["time_known"]
    assert _shown(conn, settings, "宁德时代公告")[0][0] == title


def test_the_annual_report_tells_first_and_the_prospectus_what_is_left(conn, site, settings):
    """怎么赚钱、对手是谁，年报讲了的摆年报的；凭什么赢年报没讲，才摆上市时招股书里的。搜「某某 财报」列的还是财报。"""
    filing = _announced(conn, "期内收入为人民币 380 亿元，同比增长 190%，毛利率 72%。", "门店增加至 571 家。")
    site.yearly = [("23/04/2026", "2025.pdf")]
    site.crawl(conn)
    annual, book = (_stored(conn)[key]["id"] for key in ("09992:annual:2025", "09992:prospectus"))
    sources = enabled_sources(load_sources(settings.sources_path))
    scope = Scope(source_ids=[source.id for source in sources])

    def ahead(words: str) -> list[tuple[int, str]]:
        """最前面摆的公司原话：（哪一份, 哪几句）。"""
        found = search_fragments(conn, words, scope, sources, limit=20).fragments
        return [(item.article_id, excerpt(item, (), filing=True).text) for item in found if item.asked]

    (which, said), = ahead("泡泡玛特财报 怎么赚钱")
    assert which == annual and "收入大部分来自自己的门店和机器人商店" in said and "盲盒" not in said
    assert ahead("泡泡玛特年报 竞争对手是谁") == [
        (annual, "我们与绿叶玩具、港湾玩具及晨豆文化等潮玩品牌竞争，它们也在和设计师签独家授权。")]
    (which, said), = ahead("泡泡玛特财报 护城河")
    assert which == book and "独家授权和全国的机器人商店" in said
    assert ahead("泡泡玛特三季报 护城河") == []
    assert {article for article, _said in ahead("泡泡玛特 财报")} == {filing}


def test_a_report_named_with_one_business_opens_with_how_it_works(conn, site, settings, monkeypatch):
    """「泡泡玛特财报 会员」：业绩公告里只有数，讲怎么做的那一节在年报里。先摆那一节，再摆数；问的就是数的，照旧。"""
    numbers = "会员收入为人民币 9 亿元，同比增长 31%，主要由于注册会员人数增加。"
    filing = _announced(conn, numbers)
    how = "会员买一次攒一次积分，积分换限定款，一年买六次以上的占了一半销售额。"
    dream = "未来三十年，我们的目标是成为世界级的企业，持续创造长期价值，为全体股东带来长久福祉，引领行业发展。" * 2
    monkeypatch.setattr(site, "runner", lambda kind, _payload, _url: papers.Text(
        f"{YEARLY}\n### 会员\n\n[〔第 40 页〕](https://example.org/2025.pdf#page=40)\n\n{how}\n\n"
        f"### 海外\n\n{dream}\n",
        600, "我们卖玩具。"))
    site.yearly = [("23/04/2026", "2025.pdf")]
    site.crawl(conn, kinds=[KINDS[ANNUAL]])
    annual = _stored(conn)["09992:annual:2025"]["id"]

    def ahead(words: str) -> list[tuple[int, str]]:
        found = _searched(conn, settings, words).fragments
        return [(item.article_id, excerpt(item, (), filing=True).text) for item in found if item.asked]

    # 有专讲它的一节，挑好存着的那几处里讲到它的就不再摆。
    company = conn.execute("SELECT id FROM companies WHERE name_zh = '泡泡玛特'").fetchone()["id"]
    in_their_words.save(conn, in_their_words.TABLE, in_their_words.KIND, {
        "company_id": company, "version": 1, "filings": [annual], "status": "ok", "stats": {}, "words": [{
            "name": name, "article_id": annual, "ord": 40, "title": "", "text": "", "zh": "",
            "said": "收入大部分来自自己的门店和机器人商店，其余来自批发给经销商。"} for name in ("会员", "门店")]})
    for words in ("泡泡玛特财报 会员", "泡泡玛特年报 会员"):
        assert ahead(words) == [(annual, how), (filing, numbers)], words
    assert ahead("泡泡玛特年报 会员体系")[0] == (annual, how)
    assert ahead("泡泡玛特年报 海外") == []  # 只有小标题是它，底下是漂亮话，没提它
    for words in ("泡泡玛特财报 会员收入多少", "泡泡玛特财报 会员收入为什么增长", "泡泡玛特三季报 会员"):
        assert annual not in {article for article, _said in ahead(words)}, words


def test_a_plain_search_for_one_business_shows_the_section_about_it(conn, site, settings, monkeypatch):
    """「泡泡玛特 会员」没提财报，公司专讲它的那一节也摆一段：年报讲了的不看招股书。

    问数的、问为什么的、问两家的、点了作者的不摆；一上来是漂亮话的、一年一个样又只有招股书讲过的、英文的也不摆。
    """
    how = (
        "会员买一次攒一次积分，积分换限定款，换到的人里有一半会再买整盒。积分一年清零，所以十二月的门店总在排队，"
        "一个月卖掉全年的五分之一。")
    shop = (
        "机器人商店放在商场中庭和地铁站，一台占两平方米，补货的人一周来两次。租金只有柜台的十分之一，不用店员，"
        "一台八个月回本，搬走也只要半天。")
    abroad = (
        "海外的货先发给当地的经销商，卖得好的城市再自己开店。店员从总部派去三个月，教会了当地人再回来，换下一座城，"
        "一年能开二十家。")
    vision = (
        "技术是我们未来成功的关键。我们持续打造领先的技术创新能力，不断提升用户体验，推动业务高质量发展，"
        "巩固竞争优势，创造长期价值。")
    english = "Our plush toys are filled by hand, because a machine cannot keep the ears of the figure soft. " * 3
    sections = {
        ANNUAL: f"### 会员\n\n{how}\n\n### 我们的技术\n\n{vision}\n\n### Data Center\n\n{english}\n",
        PROSPECTUS: f"### 会员计划\n\n{shop}\n\n### 机器人商店\n\n{shop}\n\n### 海外业务\n\n{abroad}\n"}
    monkeypatch.setattr(site, "runner", lambda kind, _payload, _url: papers.Text(
        f"## 业务介绍\n\n{sections.get(kind.name, TALK)}", 600, "我们卖玩具。"))
    site.yearly = [("23/04/2026", "2025.pdf")]
    site.crawl(conn)
    sources = enabled_sources(load_sources(settings.sources_path))
    scope = Scope(source_ids=[source.id for source in sources])
    rows = load_company_rows(conn)

    def own(words: str) -> list[str]:
        within = scope, retrieval.official_ids(sources)
        query = retrieval.analyze(conn, words, sources, company_rows=rows)
        query = replace(query, papers=retrieval._papers_wanted(conn, query, *within, rows))
        return [excerpt(one, (), filing=True).text for one in retrieval.in_its_words(conn, query, *within) or ()]

    for words in ("泡泡玛特 会员", "泡泡玛特的会员体系"):
        assert own(words) == [how], words
    assert own("泡泡玛特 机器人商店") == [shop]
    # 招股书是上市那年写的：替这一块业务挑过一处年报里的，摆挑的；点名要看招股书的还是招股书。
    filed = conn.execute("SELECT id FROM articles WHERE title LIKE '泡泡玛特年报%%'").fetchone()
    in_their_words.save(conn, on_subjects.TABLE, on_subjects.KIND, {
        "company_id": next(row["id"] for row in rows if row["name_zh"] == "泡泡玛特"), "version": 1,
        "filings": [filed["id"]], "status": "ok", "stats": {}, "words": [
            {"name": "业务：机器人商店", "article_id": filed["id"], "ord": 40, "title": "", "text": "",
             "said": how.partition("。")[2], "zh": ""}]})
    assert own("泡泡玛特 机器人商店") == [how.partition("。")[2]] and own("泡泡玛特招股书 机器人商店") == [shop]
    # 拿两家比同一块业务的，讲过的那家摆，没讲过的空着。
    assert own("泡泡玛特 宁德时代 会员") == own("泡泡玛特的会员和宁德时代的会员") == [how]
    for words in ("泡泡玛特 会员有多少", "泡泡玛特 会员为什么减少", "方伟 泡泡玛特 会员", "宁德时代投资泡泡玛特 会员",
                  "泡泡玛特 技术", "泡泡玛特 海外", "泡泡玛特 数据中心", "泡泡玛特 换电站", "泡泡玛特"):
        assert own(words) == [], words


def test_slides_are_put_aside_and_failures_are_tried_three_times(conn, site):
    site.slides, site.broken = {"1225000001.PDF"}, {"book.pdf"}
    first = site.crawl(conn)
    assert first.refused == ["宁德时代投资者问答（2026年8月20日）：附的是演示稿，字散在图上"]
    assert first.failed == ["泡泡玛特招股书（2020年12月）：转换超过 300 秒"] and not first.needs_a_look
    site.crawl(conn)
    assert not site.crawl(conn).needs_a_look and site.asked == ["book.pdf"]
    fourth = site.crawl(conn)
    assert (fourth.given_up, site.asked, fourth.needs_a_look) == (2, [], False)
    # 转换程序改过，以前没转成的自己再试一遍。
    site.broken = set()
    newer = replace(KINDS[PROSPECTUS], version=KINDS[PROSPECTUS].version + 1)
    assert site.crawl(conn, kinds=[newer]).saved == ["泡泡玛特招股书（2020年12月）"]
    site.slides = set()
    assert site.crawl(conn, retry_failed=True).saved == ["宁德时代投资者问答（2026年8月20日）"]


def test_a_site_that_is_down_or_looks_different_is_reported(conn, site):
    site.down = True
    report = site.crawl(conn)
    assert report.needs_a_look and report.unlisted == 2
    site.down = False
    site.talks = {f"122500000{n}": f"2026年10月{n}日投资者关系活动记录表" for n in range(1, 6)}
    site.slides = {f"{number}.PDF" for number in site.talks}
    assert not site.crawl(conn, limit=2).needs_a_look  # 还未完成，说不准
    changed = site.crawl(conn)
    assert changed.needs_a_look and changed.stuck == ["relations：最近登的 5 份一份也没收成"]


def test_they_are_found_by_what_the_company_says_and_do_not_pass_for_reports(conn, site, settings):
    site.crawl(conn)
    sources = enabled_sources(load_sources(settings.sources_path))
    assert SOURCE not in {source.id for source in authored_sources(sources)}
    scope = Scope(source_ids=[source.id for source in sources])
    found = search_fragments(conn, "泡泡玛特怎么赚钱", scope, sources)
    assert any("靠盲盒复购赚钱" in block.body for fragment in found.fragments for block in fragment.blocks)
    with TestClient(create_app(settings)) as client:
        page = client.get(f"/articles/{_stored(conn)['09992:prospectus']['id']}").text
        shelf = client.get("/filings").text
        search = client.get("/search", params={"q": "宁德时代 经营性现金流为什么下降"}).text
    assert "泡泡玛特招股书（2020年12月）" in page and "不赚快钱" in page
    # 从搜索点进来的，回得到这家公司的「财报」一栏。
    company = conn.execute("SELECT id FROM companies WHERE name_zh = '泡泡玛特'").fetchone()["id"]
    assert f'href="/companies/{company}?tab=filings"' in page and "泡泡玛特的财报" in page
    assert "招股书" not in shelf.split("<main", 1)[1]
    assert "账期缩短到六十天以内" in search


def _searched(conn, settings, words: str, **within):
    sources = enabled_sources(load_sources(settings.sources_path))
    return search_fragments(conn, words, replace(Scope(source_ids=[one.id for one in sources]), **within), sources)


def _shown(conn, settings, words: str) -> list[tuple[str, str]]:
    """搜出来的几段：（哪一篇, 那一段）。"""
    return [(one.title, one.text) for one in _searched(conn, settings, words).fragments]


def _told_by(conn, settings, words: str) -> list[str]:
    """没说要看公司文件的，第一页另外摆的公司自己的话，是哪几份里的。"""
    sources = enabled_sources(load_sources(settings.sources_path))
    query = retrieval.analyze(conn, words, sources, company_rows=load_company_rows(conn), literal=True)
    scope = Scope(source_ids=[one.id for one in sources])
    return [one.title for one in retrieval.in_its_words(conn, query, scope, retrieval.official_ids(sources))]


def _read(conn, settings, question: str) -> list:
    """问库按这句话会读哪几段。"""
    sources = enabled_sources(load_sources(settings.sources_path))
    form = ask_forms.clean("free", {"question": question})
    return ask_gather.gather(
        conn, form, Scope(source_ids=[one.id for one in sources]), sources, purpose="deep").passages


def test_a_document_is_found_by_its_name(conn, site, settings):
    """「泡泡玛特招股书」「宁德时代 投资者问答」：文件里不写自己叫什么，照字面找不到。"""
    site.crawl(conn)
    book, newer, older = (
        "泡泡玛特招股书（2020年12月）", "宁德时代投资者问答（2026年10月20日）", "宁德时代投资者问答（2026年8月20日）")
    title, text = _shown(conn, settings, "泡泡玛特招股书")[0]
    assert title == book and "靠盲盒复购赚钱" in text
    title, text = _shown(conn, settings, "泡泡玛特招股书 价值观")[0]
    assert title == book and "不赚快钱" in text
    # 问里面的一块，从专讲它的那一节摆起，别处带到它的往后；「泡泡招股书」说的也是这一本。
    title, text = _shown(conn, settings, "泡泡招股书 机器人商店")[0]
    assert title == book and "放在商场中庭和地铁站" in text and "独家授权" not in text
    assert [title for title, _text in _shown(conn, settings, "宁德时代 投资者问答")[:2]] == [newer, older]
    told = _shown(conn, settings, "宁德时代投资者问答 现金流为什么下降")[:2]
    assert [title for title, _text in told] == [newer, older]
    assert all("账期缩短到六十天" in text for _title, text in told)
    assert _shown(conn, settings, "宁德时代2026年8月投资者问答 现金流")[0][0] == older
    # 投资者问的那一长句不算公司说的，摆的是答的。
    for words in ("宁德时代投资者问答 换电站", "宁德时代 换电站 本钱"):
        told = _shown(conn, settings, words)
        assert told[0][0] in (newer, older) and "一天换五十块电池就不亏" in told[0][1]
        assert not any("同行都在路边建" in text for _title, text in told)
    # 这家公司没有这种文件的，照平常的搜法。
    assert _searched(conn, settings, "宁德时代招股书").query.papers is None
    assert _searched(conn, settings, "泡泡玛特 价值观").query.papers is None
    # 问库也读：几次问答都读，最近的在前。它们不是一期一份的财报，不算「最近一季」。
    read = _read(conn, settings, "宁德时代投资者问答里怎么讲现金流")
    assert list(dict.fromkeys(one.title for one in read))[:2] == [newer, older]
    assert _read(conn, settings, "分析一下泡泡玛特招股书")[0].title == book
    assert ask_filings.newest(conn, [{"official": True, "title": newer, "source_id": SOURCE}]) == {}


def test_what_investors_asked_stands_in_when_no_section_tells(conn, site, settings, monkeypatch):
    """「宁德时代 换电站」：财报没有专讲它的一节，投资者正好问过，摆公司最近一次是怎么答的。"""
    site.crawl(conn)
    sources = enabled_sources(load_sources(settings.sources_path))
    scope, official = Scope(source_ids=[one.id for one in sources]), retrieval.official_ids(sources)

    def own(words: str, today: date = TODAY) -> list[tuple[str, str]]:
        monkeypatch.setattr(retrieval, "_today", lambda: today)
        query = retrieval.analyze(conn, words, sources, company_rows=load_company_rows(conn), literal=True)
        return [(one.title, excerpt(one, (), filing=True).text)
                for one in retrieval.in_its_words(conn, query, scope, official)]

    (title, text), = own("宁德时代 换电站")
    assert title == "宁德时代投资者问答（2026年10月20日）" and text.startswith("一座一座地算账")
    # 没人问过的；答的时候带到一句的；两年前答的。
    assert own("宁德时代 海外工厂") == own("宁德时代 电费") == own("宁德时代 换电站", date(2028, 12, 23)) == []


@pytest.fixture
def spoken(site, monkeypatch):
    """登着逐字稿的公司：一场刚开的业绩电话会（列表上没写哪天开的）、一场半年前的、一场投行大会访谈。"""
    today = datetime.now(UTC).date()
    ended = [today - timedelta(days=days) for days in (45, 200)]

    def rows(_site, _company, _get):
        for number, end in enumerate(ended):
            yield call_sites.Posted("Earnings Call", f"https://ir.example.org/call-{number}.pdf", "", end)
        yield call_sites.Posted("Example Bank Conference", "https://ir.example.org/talk.pdf", "77", None, ended[1])

    def runner(kind, payload, url):
        held = ended["call-1" in url] + timedelta(days=28)
        return papers.Text(SPOKEN, 12, kind.lead(SPOKEN), None if kind.name == papers.TALK else held)

    monkeypatch.setattr(call_sites, "SITES", {TOYS.code: (rows, "https://ir.example.org")})
    monkeypatch.setattr(call_sites, "SINCE", date(2020, 1, 1))
    monkeypatch.setattr(site, "runner", runner)
    return [end + timedelta(days=28) for end in ended]


def test_transcripts_are_kept_as_english_articles_and_the_new_ones_translated(conn, site, spoken, settings):
    held, before = spoken
    today = datetime.now(UTC).date()
    report = site.crawl(conn, kinds=[KINDS[papers.CALL], KINDS[papers.TALK]], today=today)
    assert len(report.saved) == 3 and not report.needs_a_look
    rows = {row["external_id"].split(":")[1] + str(row["published_at"].date()): row for row in _stored(conn).values()}
    assert sorted(rows) == sorted([f"call{held}", f"call{before}", f"talk{today - timedelta(days=200)}"])
    call = rows[f"call{held}"]  # 哪天开的照原件里写的
    assert call["raw_meta"]["format"] == "markdown" and call["raw_meta"]["time_known"] is False
    assert call["raw_meta"]["lead"] == "Why did gross margin fall in the vending business?"
    assert "**" not in call["body_text"] and "##" not in call["body_text"]
    # 只挂在开会的这家公司下面，话里带到的不算。
    attached = conn.execute(
        "SELECT c.name_zh FROM article_mentions m JOIN companies c ON c.id = m.company_id WHERE m.article_id = %s",
        (call["id"],)).fetchall()
    assert [row["name_zh"] for row in attached] == ["泡泡玛特"]
    # 刚登的当场译；半年前的要先批钱，不进队列。
    assert list_pending_english(conn, source_id=SOURCE) == [call["id"]]
    passages = conn.execute(
        "SELECT heading, body FROM article_chunks WHERE article_id = %s ORDER BY ord", (call["id"],)).fetchall()
    assert [row["heading"] for row in passages] == [
        "Jane Doe, CEO", "Mary Major (Example Bank): Why did gross margin fall in the vending business?"]
    sources = enabled_sources(load_sources(settings.sources_path))
    scope = Scope(source_ids=[one.id for one in sources])
    found = search_fragments(conn, "泡泡玛特 vending margin freight", scope, sources)
    assert call["id"] in {fragment.article_id for fragment in found.fragments}
    # 公司页「财报」列着；挑「公司自述」时只读公司的人说的，分析师问的那几句不读。
    company = conn.execute("SELECT id FROM companies WHERE name_zh = '泡泡玛特'").fetchone()["id"]
    shelf = books.papers(conn, company_id=company)
    assert {one.kind for one in shelf} == {papers.CALL, papers.TALK}
    told = in_their_words.reading(conn, [], [one for one in shelf if one.id == call["id"]])
    assert [(one.heading, one.text) for one in told] == [
        ("Jane Doe, CEO", "Revenue grew because shoppers in Osaka and Paris came back to our stores, and the vending "
                          "machines paid for themselves."),
        ("Mary Major (Example Bank): Why did gross margin fall in the vending business?",
         "Freight. We flew in the holiday toys because the ships were late, and that cost us two points of margin.\n"
         "Disney does the same every winter, and Tencent asked us about it too.")]
    with TestClient(create_app(settings)) as client:
        page = client.get(f"/articles/{call['id']}").text
    assert f'href="/companies/{company}?tab=filings"' in page and "泡泡玛特的财报" in page
    assert "由程序从 12 页 PDF 转换" in page and f'href="{call["raw_meta"]["url"]}"' in page
    assert "<strong>Jane Doe:</strong> Freight." in page
    assert "分析师主要关注哪些问题，管理层如何回答？" in page


def test_what_was_asked_on_a_call_is_not_what_the_company_said(conn, site, spoken, settings):
    """分析师问的那几句，搜索结果和问库里都不算公司说的；只在这一篇里找的照列。"""
    site.crawl(conn, kinds=[KINDS[papers.CALL], KINDS[papers.TALK]], today=datetime.now(UTC).date())
    calls = [row["title"] for row in conn.execute(
        "SELECT title FROM articles WHERE title LIKE '%%业绩电话会%%' ORDER BY published_at DESC").fetchall()]
    asked = "Thanks for taking my question"
    told = _shown(conn, settings, "泡泡玛特电话会 毛利率")
    assert [title for title, _text in told[:2]] == calls
    assert all("Freight. We flew in the holiday toys" in text for _title, text in told[:2])
    # 问的是它怎么说另一家公司，不去找那一家的电话会。
    title, text = _shown(conn, settings, "泡泡玛特电话会 腾讯")[0]
    assert title == calls[0] and "Tencent asked us about it too" in text
    words = "泡泡玛特 vending gross margin question"
    assert not any(asked in text for _title, text in [*told, *_shown(conn, settings, words)])
    one = conn.execute("SELECT id FROM articles WHERE title = %s", (calls[0],)).fetchone()["id"]
    inside = _searched(conn, settings, "gross margin question", article_id=one).fragments
    assert any(asked in block.body for fragment in inside for block in fragment.blocks)
    read = _read(conn, settings, "泡泡玛特最近的电话会讲了什么")
    assert read[0].title == calls[0] and any("Jane Doe: Freight." in one.body for one in read)
    assert not any(asked in text for one in read for text in (one.body, one.before, one.after))



def _notice(conn, day: datetime, about: str, *lines: str) -> str:
    """泡泡玛特自己登的一份公告，写进库，返回标题。"""
    title = f"泡泡玛特公告（{day.year}年{day.month}月{day.day}日，{about}）"
    body = "\n\n".join(("## 公告", f"[〔第 1 页〕](https://example.org/{day:%y%m%d}.pdf#page=1)", *lines))
    store(conn, SOURCE, CompanyMatcher(load_company_rows(conn)), external_id=f"09992:notice:{day:%y%m%d}",
          title=title, published_at=day, body_md=body, meta={"format": FORMAT, "paper": "update", "code": "09992"})
    return title


def _sold(conn) -> tuple[str, ...]:
    """它登的三份「某季度卖得怎么样」，新的在前，返回标题。"""
    said = "本公告由本公司自愿作出，好让股东了解最新情况。"
    return tuple(
        _notice(conn, datetime(*day, tzinfo=UTC), f"{when}最新业务状况", said,
                   f"{when}整体收入比前一年同期少了 {less}%。",
                   f"海外收入少了 {less + 20}%，其中美洲少了 {less + 30}%。",
                   f"机器人商店收入少了 {less - 5}%，店数没有变。")
        for day, when, less in (((2026, 10, 27), "2026年第三季度", 45), ((2026, 4, 21), "2026年第一季度", 20),
                                ((2025, 10, 21), "2025年第三季度", 10)))


def _reported(conn, period: str, day: datetime, sales: str, more: str = "") -> str:
    """它的一份业绩公告，返回标题。more 是另外的一节。"""
    title = f"泡泡玛特{period}业绩公告"
    body = f"""## 业绩概要

{period}收入为人民币 {sales} 亿元，净利润 {sales[:-1]} 亿元，毛利率 70%，存货周转天数 101 天，机器人商店开进了机场。

机器人商店的租金按销售额提成，新开的一百台三个月就回本。

{more}"""
    ended = f"{period[:4]}-{'06-30' if '中期' in period else '12-31'}"
    store(conn, "company-filings", CompanyMatcher(load_company_rows(conn)), external_id=f"09992:{period}", title=title,
          published_at=day, body_md=body, meta={"format": FORMAT, "code": "09992", "period_end": ended})
    return title


def test_what_was_sold_in_a_quarter_without_a_report(conn, settings):
    """港股一年可以只出两份财报，一、三季度卖得怎么样登在公告里。"""
    half = _reported(conn, "2026年中期", datetime(2026, 8, 20, tzinfo=UTC), "172")
    year = _reported(conn, "2025年全年", datetime(2026, 3, 25, tzinfo=UTC), "372")
    third, first, before = _sold(conn)
    loan = _notice(conn, datetime(2026, 11, 12, tzinfo=UTC), "发行可换股债券", "本公司发行 30 亿港元的可换股债券。")
    conn.commit()

    def leads(words: str, most: int = 1) -> list[str]:
        return [title for title, _text in _shown(conn, settings, words)[:most]]

    # 没有三季报，三季度的公告就是它；点名要看这份文件的，往年的也列着；写了哪一年的只要那一年的。
    assert leads("泡泡玛特三季度业绩") == [third] and leads("泡泡玛特三季报", 2) == [third, before]
    assert "整体收入比前一年同期少了 45%" in _shown(conn, settings, "泡泡玛特三季度业绩")[0][1]
    assert leads("泡泡玛特2025年三季度业绩") == [before] and leads("泡泡玛特一季报") == [first]
    # 最近的数在公告里，后面跟着最近的那份财报。点名要财报的、问赚了多少的，摆财报；说别的事的公告不摆。
    for words in ("泡泡玛特业绩", "泡泡玛特最新业绩", "泡泡玛特最近的业绩怎么样", "泡泡玛特最近一季业绩"):
        assert leads(words, 2) == [third, half], words
    assert leads("泡泡玛特财报", 2) == [half, year] and leads("泡泡玛特最近的财报") == [half]
    assert not {loan, first}.intersection(leads("泡泡玛特财报", 9))
    assert leads("泡泡玛特年报") == [year] and leads("泡泡玛特中报") == [half]
    # 问里面哪一块的，公告里讲了就摆公告，没讲的摆财报里的。没写「业绩」、问的是一个数的也一样。
    for words in ("泡泡玛特最新业绩 海外", "泡泡玛特最近一季海外收入多少"):
        assert leads(words) == [third], words
    assert leads("泡泡玛特最新业绩 存货周转") == leads("泡泡玛特 毛利率") == [half]
    # 没说要看业绩的，公司自己的话另摆一段：公告里没有赚了多少，要看财报。
    for words, title in (("三季度海外收入多少", third), ("最近赚了多少", half), ("一年赚多少钱", year)):
        assert _told_by(conn, settings, f"泡泡玛特{words}") == [title], words
    # 请 AI 读的也是这几份。
    assert _read(conn, settings, "泡泡玛特三季度业绩怎么样")[0].title == third
    read = _read(conn, settings, "泡泡玛特最近的业绩怎么样")
    assert list(dict.fromkeys(one.title for one in read))[:2] == [third, half]


def test_what_a_company_announced_is_shown_when_asked_about_it(conn, settings):
    """「新 CEO 是谁」：标题写着这件事的那份公告，从说这件事的那一句摆起，更新的公告说的是别的事，不拿来顶。"""
    chief = _notice(conn, datetime(2026, 3, 2, tzinfo=UTC), "委任首席执行官", "兹提述本公司早前的公告。",
                    "董事会欣然宣布，李小红已获委任为本公司的首席执行官，自四月一日起生效。")
    deal = _notice(conn, datetime(2026, 5, 6, tzinfo=UTC), "收购某某影业", "本公司今日宣布以 8 亿元收购某某影业。")
    _notice(conn, datetime(2026, 6, 1, tzinfo=UTC), "董事会会议召开日期", "董事会将于六月十日开会。")
    conn.commit()
    sources = enabled_sources(load_sources(settings.sources_path))
    scope, official = Scope(source_ids=[one.id for one in sources]), retrieval.official_ids(sources)

    def told(words: str) -> list:
        query = retrieval.analyze(conn, words, sources, company_rows=load_company_rows(conn))
        return retrieval.in_its_words(conn, query, scope, official) or []

    first, = told("泡泡玛特新CEO是谁")
    assert first.title == chief and first.leads and first.near.startswith("董事会欣然宣布，李小红")
    assert [one.title for one in told("泡泡玛特收购某某影业")] == [deal]
    assert not {chief, deal} & {one.title for one in told("泡泡玛特怎么做影业")}


def test_a_plain_search_lists_one_announcement_a_company(conn, settings):
    """没说要看财报的：公司的文件一共三份，连着几季的公告写法一样，只留一份，不把财报挤走。"""
    half = _reported(conn, "2026年中期", datetime(2026, 8, 20, tzinfo=UTC), "172")
    titles = set(_sold(conn))
    conn.commit()
    found = _searched(conn, settings, "泡泡玛特 机器人商店").fragments
    listed = {one.title for one in found if not one.beyond}
    assert half in listed and len(titles & listed) == 1
    assert titles <= {one.title for one in found}


def test_reports_from_other_years_come_last(conn, settings):
    """「最新一季财报 游戏」问的是现在：两年前那份的收入构成里也写着小游戏，12-26 在线上排在第二段。"""
    shop = "### 机器人商店\n\n机器人商店放在地铁站和电影院里，一台占两平米，不用店员，坏了有人第二天来修。"
    old = _reported(conn, "2023年全年", datetime(2024, 3, 20, tzinfo=UTC), "63", shop)
    before = _reported(conn, "2025年中期", datetime(2025, 8, 19, tzinfo=UTC), "139")
    half = _reported(conn, "2026年中期", datetime(2026, 8, 20, tzinfo=UTC), "172")
    conn.commit()
    for words in ("泡泡玛特最近的财报 机器人商店", "泡泡玛特2026年中报 机器人商店"):
        found = _searched(conn, settings, words).fragments
        assert found[0].title == half and {one.title for one in found if one.beyond} == {old}, words
        assert before in {one.title for one in found if not one.beyond}
        assert old not in {one.title for one in found if not one.beyond}, words
    # 没说哪一期的，几份都列着。
    assert not any(one.beyond for one in _searched(conn, settings, "泡泡玛特财报 机器人商店").fragments)
