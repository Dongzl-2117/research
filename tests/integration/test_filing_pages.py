"""财报区、公司页、文章页上的财报：从存一份财报到页面上写着什么。数字都是编的，数据库是真的。"""

import json
import random
import re
from dataclasses import replace
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from researchlib import ask_chinese, db
from researchlib.filings import (
    FORMAT,
    books,
    convert,
    in_chinese,
    in_their_words,
    on_subjects,
    on_theses,
    short_names,
)
from researchlib.filings.library import Converted, save, store
from researchlib.filings.notices import Company, Notice
from researchlib.ingest.model import ParsedDoc
from researchlib.ingest.store import store_documents
from researchlib.llm import LLMError
from researchlib.mentions import CompanyMatcher, load_company_rows
from researchlib.sources import load_sources
from researchlib.web.app import create_app

HONG_KONG = ZoneInfo("Asia/Hong_Kong")
SOURCE, NAME = "company-filings", "泡泡玛特"
COMPANY = Company(NAME, "hk", "09992", "1000068054", date(2026, 1, 1))
QUARTER = "截至9月30日止三个月"
YEAR = "截至12月31日止年度"
FILLER = "春夏秋冬山水风云天地日月早晚店铺街道人群队伍货架颜色声音灯光价格数量位置方向"


def body(period: str, year: int, *, sold=(1000, 800), net=(150, 180), more: str = "") -> str:
    """一份港股公告：管理层讨论、利润表、现金流量表。收入、净利润是这一期和上年同期的，人民币百万元。"""
    (now, then), (kept, before) = sold, net
    head = f"| （{period}，人民币百万元） | {year}年 | {year - 1}年 |\n| --- | --- | --- |"
    # 毛利四成，去年四成五；剩下的都算研发开支。
    margin, margin_before = round(now * 0.4), round(then * 0.45)
    return f"""## 管理层讨论及分析

盲盒的收入同比增长{round((now * 0.7) / (then * 0.6) * 100 - 100, 1)}%，主要由于新开了两百家门店。{more}

{head}
| 盲盒 | {now * 0.7:.0f} | {then * 0.6:.0f} |
| 毛绒玩具 | {now * 0.3:.0f} | {then * 0.4:.0f} |
| 收入总额 | {now} | {then} |

## 财务资料

### 综合收益表

{head}
| 收入 | {now} | {then} |
| 收入成本 | ({now - margin}) | ({then - margin_before}) |
| 毛利 | {margin} | {margin_before} |
| 研发开支 | ({margin - kept}) | ({margin_before - before}) |
| 期内盈利 | {kept} | {before} |

### 综合现金流量表

{head}
| 经营活动所得现金净额 | {kept + 20} | {before + 10} |
"""


def filed(conn, title: str, end: date, span: str, day: date, text: str, company: Company = COMPANY) -> int:
    """存一份转好的财报，走正式的那条路。"""
    notice = Notice(
        company, end, span, f"{company.name}{title}", title,
        datetime(day.year, day.month, day.day, 16, tzinfo=HONG_KONG),
        f"https://www1.hkexnews.hk/listedco/{end:%Y%m}{span}.pdf")
    save(conn, SOURCE, Converted(notice, text, 12, "sha", convert.VERSION), CompanyMatcher(load_company_rows(conn)))
    conn.commit()
    row = conn.execute(
        "SELECT id FROM articles WHERE source_id = %s AND external_id = %s", (SOURCE, notice.external_id)).fetchone()
    return row["id"]


def disclosed(conn, title: str, kind: str, day: date, text: str, **more) -> int:
    """存一份招股书、投资者问答，走正式的那条路。"""
    external_id = f"{COMPANY.code}:{kind}:{day}"
    store(conn, "company-disclosures", CompanyMatcher(load_company_rows(conn)), external_id=external_id,
          title=f"{NAME}{title}", published_at=datetime(day.year, day.month, day.day, 9, tzinfo=HONG_KONG),
          body_md=text,
          meta={"format": FORMAT, "paper": kind, "company": NAME, "url": "https://example.org/book.pdf", **more})
    conn.commit()
    return conn.execute("SELECT id FROM articles WHERE external_id = %s", (external_id,)).fetchone()["id"]


@pytest.fixture
def reports(conn) -> dict[str, int]:
    """一家公司的三份：2025 年年报、2026 年第二季度、第三季度。"""
    return {
        "year": filed(conn, "2025年年度报告", date(2025, 12, 31), "FY", date(2026, 3, 25),
                      body(YEAR, 2025, sold=(3000, 2000), net=(600, 500))),
        "second": filed(conn, "2026年第二季度业绩公告", date(2026, 6, 30), "Q", date(2026, 8, 20),
                        body("截至6月30日止三个月", 2026, sold=(900, 700), net=(200, 150))),
        "third": filed(conn, "2026年第三季度业绩公告", date(2026, 9, 30), "Q", date(2026, 11, 18), body(QUARTER, 2026)),
    }


@pytest.fixture
def client(settings, conn):
    conn.commit()
    with TestClient(create_app(settings), follow_redirects=False) as opened:
        yield opened


def company_id(conn) -> int:
    return conn.execute("SELECT id FROM companies WHERE name_zh = %s", (NAME,)).fetchone()["id"]


def written(conn, settings, name: str, at: datetime, text: str = "", source_id: str = "fangwei-mp") -> int:
    """一位作者写的一篇文章。"""
    source = next(item for item in load_sources(settings.sources_path) if item.id == source_id)
    # 每篇的字都不一样，不然认成同一篇的重复稿。
    words = random.Random(name)
    text = text or "".join(f"{NAME}{''.join(words.choices(FILLER, k=30))}。" for _ in range(8))
    doc = ParsedDoc(external_id=name, title=name, published_at=at, raw_meta={}, image_refs=[], body_md=text)
    report = store_documents(conn, source=source, docs=[doc], data_dir=settings.data_dir, archive_files=1,
                             images_in_archive=0, errors=[])
    assert not report.errors, report.errors
    conn.commit()
    return conn.execute("SELECT id FROM articles WHERE external_id = %s", (name,)).fetchone()["id"]


def judged(conn, article_id: int, judgment: str) -> None:
    conn.execute(
        """
        INSERT INTO company_views (article_id, company_id, content_hash, prompt_version, judgment, stance, quote)
        SELECT id, %s, content_hash, 2, %s, 'positive', %s FROM articles WHERE id = %s
        """, (company_id(conn), judgment, judgment, article_id))
    conn.commit()


def plain(html: str) -> str:
    """页面上的字，标签换成空格，连着的空白并成一个。"""
    return re.sub(r"\s+", " ", re.sub("<[^>]+>", " ", html))


def section(page: str, start: str, end: str = "</section>") -> str:
    assert start in page, start
    return page.split(start, 1)[1].split(end, 1)[0]


# —— 财报区 ——


def test_the_filings_page_has_one_line_for_each_company(conn, client, reports):
    page = client.get("/filings").text
    rows = page.split('<li class="fl-row"')[1:]
    assert len(rows) == 1
    said = plain(rows[0])
    for words in (NAME, "2026年第三季度", "收入 10.0 亿元 +25%", "净利润 1.50 亿元 −17%", "11-18"):
        assert words in said, (words, said)
    assert f'href="/companies/{company_id(conn)}?tab=filings"' in rows[0]
    # 转好的整份从这一行直接打开（Zhilin 12-26：「现在没有直接查看转好后完整财报的地方」）。
    assert re.search(rf'<a class="fl-open" href="/articles/{reports["third"]}"[^>]*>看整份</a>', rows[0])
    assert f'href="/articles/{reports["third"]}?chunk=' in rows[0]
    # 哪一页的导航上都有。
    assert client.get("/").text.count('href="/filings"') == 2
    assert 'href="/filings" aria-current="page"' in page


def test_one_box_finds_a_company_or_searches_the_filings(conn, client, reports):
    shelf = f"/companies/{company_id(conn)}?tab=filings"
    for typed in (NAME, "09992", "POP MART"):
        found = client.get("/filings", params={"q": typed})
        if found.status_code == 303:
            assert found.headers["location"] == shelf
    assert client.get("/filings", params={"q": NAME}).headers["location"] == shelf
    # 打的是哪家的哪一份，直接打开。
    for typed, key in ((f"{NAME} 2026年三季报", "third"), (f"{NAME}最新财报", "third")):
        found = client.get("/filings", params={"q": typed})
        assert (found.status_code, found.headers["location"]) == (303, f"/articles/{reports[key]}"), typed
    assert client.get("/filings", params={"q": f"{NAME}财报"}).headers["location"] == shelf
    text = client.get("/filings", params={"q": "存货周转"})
    assert text.status_code == 303 and text.headers["location"].startswith("/search?author=")
    assert len(client.get("/filings?market=HK").text.split('<li class="fl-row"')) == 2
    assert "还没有收财报" in client.get("/filings?market=US").text


def test_the_page_opens_without_any_filing(client):
    page = client.get("/filings")
    assert page.status_code == 200 and "还没有收财报" in page.text


@pytest.fixture
def asked_for(conn):
    """问库问到才添的一家公司。公司表几个测试共用，用完删掉。"""
    conn.execute("INSERT INTO companies (ticker, name_zh, market, aliases, asked_at)"
                 " VALUES ('09998', '示例雨伞', 'HK', '{}', now())")
    conn.commit()
    yield Company("示例雨伞", "hk", "09998", "1", date(2026, 1, 1))
    conn.rollback()
    conn.execute("DELETE FROM companies WHERE name_zh = '示例雨伞'")
    conn.commit()


def test_a_company_added_on_request_is_listed_too(conn, asked_for, client):
    """公司一览不列它，这里列的是财报。"""
    filed(conn, "2026年第三季度业绩公告", date(2026, 9, 30), "Q", date(2026, 11, 18), body(QUARTER, 2026), asked_for)
    assert "示例雨伞" in client.get("/filings").text
    assert "示例雨伞" not in client.get("/companies").text


def test_a_company_nobody_judged_opens_on_its_latest_filing(conn, settings, asked_for, client):
    """一条判断也没有的公司，概览只有财报那一块；没有文章提到它的，没有「文章」一栏。"""
    filed(conn, "2026年第三季度业绩公告", date(2026, 9, 30), "Q", date(2026, 11, 18), body(QUARTER, 2026), asked_for)
    company = conn.execute("SELECT id FROM companies WHERE name_zh = '示例雨伞'").fetchone()["id"]
    page = client.get(f"/companies/{company}").text
    assert plain(section(page, '<nav class="tabs"', "</nav>")).split("> ")[-1].split() == ["概览", "财报", "1"]
    assert "主要由于新开了两百家门店" in section(page, 'id="fb-h"') and "各位作者怎么看" not in page
    assert 'id="business"' not in page and 'class="co-map"' not in page and 'id="sources"' in page
    # 旧链接带着作者、提及深度的，照旧去文章那一页。
    assert "没有文章提到这家公司" in client.get(f"/companies/{company}?tab=articles").text
    assert "没有文章提到这家公司" in client.get(f"/companies/{company}?depth=all").text


# —— 公司页 ——


def test_the_filings_tab_puts_the_years_side_by_side(conn, client, reports):
    page = client.get(f"/companies/{company_id(conn)}?tab=filings").text
    table = section(page, '<table class="fy-table">', "</table>")
    lines = [plain(line).strip() for line in table.split("<tr")[1:]]
    assert lines[0].endswith("2026年第三季度 2025年 2024年")
    assert [line.split("> ", 1)[-1] for line in lines[1:4]] == [
        "收入 10.0 30.0 20.0", "同比 +25% +50%", "毛利率 40.0% 40.0% 45.0%"]
    assert "经营现金流 1.70 6.20 5.10" in plain(table)
    issues = section(page, 'class="issue-list"', "</ol>")
    assert [reports[name] for name in ("third", "second", "year")] == [
        int(found) for found in re.findall(r'class="issue-name" href="/articles/(\d+)"', issues)]
    assert plain(issues).count("利润表 现金流 原件 ↗") == 3
    mix = plain(section(page, 'class="mix-table"', "</table>"))
    assert "盲盒 7.00 亿元 70% +46%" in mix and "毛绒玩具 3.00 亿元 30% −6.3%" in mix


def test_the_tab_opens_the_whole_filing(conn, client, reports):
    """最近一份在最上面有一个按钮，每一期自己那一行也有（Zhilin 12-26：「现在没有直接查看转好后完整财报的地方」）。"""
    page = client.get(f"/companies/{company_id(conn)}?tab=filings").text
    assert page.index('class="newest"') < page.index('<table class="fy-table">')
    top = section(page, 'class="newest"')
    assert "2026年第三季度" in plain(top) and "2026-11-18 发布" in plain(top)
    assert f'<a class="read-whole" href="/articles/{reports["third"]}">看整份财报</a>' in top
    assert [int(found) for found in re.findall(r'class="issue-open read-whole" href="/articles/(\d+)"', page)] == [
        reports[name] for name in ("third", "second", "year")]


def test_a_link_in_the_tab_lands_on_the_income_statement(conn, client, reports):
    page = client.get(f"/companies/{company_id(conn)}?tab=filings").text
    link = re.search(rf'href="(/articles/{reports["third"]}\?chunk=\d+)" title="利润表"', page)[1]
    marked = client.get(link).text
    assert "期内盈利" in marked and 'class="cited' in marked or "quoted" in marked


def test_the_overview_says_what_the_latest_filing_means(conn, settings, client, reports):
    judged(conn, written(conn, settings, "门店观察", datetime(2026, 10, 8, 9, tzinfo=HONG_KONG)), "门店扩张还没到头")
    page = client.get(f"/companies/{company_id(conn)}").text
    block = plain(section(page, 'aria-labelledby="fb-h"'))
    for words in (
        "2026年第三季度 · 2026-11-18 发布 · 全部 3 份", "收入 10.0 亿元 +25%", "毛利率 40.0% 低 5.0 个百分点",
        "净利润 1.50 亿元 −17%", "盲盒 70% +46% 主要由于新开了两百家门店。", "收入 +25%，净利润 −17%",
        "毛利率 45.0% → 40.0%", "研发开支 1.80 → 2.50 亿元 +39%",
    ):
        assert words in block, (words, block)
    # 精简：历年的表、三张报表留在「财报」一栏。
    assert "历年数据" not in page and "现金流量表" not in page


def test_the_judgments_mark_the_day_a_filing_came_out(conn, settings, client, reports):
    judged(conn, written(conn, settings, "门店观察", datetime(2026, 11, 8, 9, tzinfo=HONG_KONG)), "门店扩张还没到头")
    page = client.get(f"/companies/{company_id(conn)}?tab=views").text
    assert plain(page).count("2026年第三季度财报 收入 +25%，净利润 −17%") == 1
    assert "2026年第二季度财报" not in page  # 那个月没有判断


def argued(conn, settings) -> None:
    """两条论点，各有两篇文章：一条说盲盒，一条说管理层。"""
    theses = []
    said = {"盲盒的热度会很快退下去": ("春天", "夏天"), "管理层做事踏实值得信任": ("秋天", "冬天")}
    for title, names in said.items():
        cited = [
            written(conn, settings, name, datetime(2026, 10, 8, 9, tzinfo=HONG_KONG), source_id=source)
            for name, source in zip(names, ("fangwei-mp", "gudujinhuati"), strict=True)]
        for article_id, name in zip(cited, names, strict=True):
            judged(conn, article_id, f"{title}，{name}已经看得出来")  # 判断一字不差的算转贴，只留一份
        theses.append({"title": title, "judgment": title, "for": cited})
    conn.execute(
        "INSERT INTO company_theses (company_id, views_hash, prompt_version, theses) VALUES (%s, 'old', 3, %s)",
        (company_id(conn), json.dumps(theses, ensure_ascii=False)))
    conn.commit()


def beside_theses(conn, client) -> list[str]:
    """论点「原话和出处」里公司说的那一句、财报里的数。写成「公司说 原话 哪份财报 英文」一行。"""
    block = section(client.get(f"/companies/{company_id(conn)}").text, 'id="theses"')
    assert "管理层做事踏实值得信任" in block
    assert "公司说" not in re.sub(r"<details.+?</details>", "", block, flags=re.S)  # 不在论点外面另占一块
    found = []
    lines = r'<li class="argue-company">(.+?)</li>|<p class="argue-filing">(.+?)</p>'
    for said, filing in re.findall(lines, block, re.S):
        if filing:
            found.append(plain(filing).strip())
            continue
        words, source, english = re.fullmatch(
            r'<a [^>]+>(<span.+?</span>)<span class="argue-from"><b>公司说</b>(.+?)</span>(<small.+</small>)?</a>',
            said, re.S
        ).groups()
        found.append(" ".join(plain(one).strip() for one in ("公司说", words, source, english) if one))
    return found


def test_a_thesis_carries_the_one_figure_it_talks_about(conn, settings, client, reports):
    """说到盲盒的配上盲盒占几成，说管理层的不配。"""
    argued(conn, settings)
    assert beside_theses(conn, client) == ["财报 盲盒占收入 70%，同比 +46% 2026年第三季度"]


def mainland(months: str, more: str, **figures: tuple[float, float]) -> str:
    """一份 A 股的定期报告：利润表只有年初到现在的，单位是元。figures：{行名: (这一期, 上年同期)}，百万元。"""
    rows = "\n".join(f"| {name} | {now * 1e6:,.2f} | {last * 1e6:,.2f} |" for name, (now, last) in figures.items())
    return f"## 主营业务分析\n\n{more}\n\n## 合并利润表\n\n| （人民币元） | 2026年{months} | 2025年{months} |\n" \
           f"| --- | --- | --- |\n{rows}\n"


def test_a_nine_month_report_says_what_the_half_year_one_did(conn, settings, client):
    """A 股的三季报只有数：财务费用多出来的，半年报里写着为什么，概览上接过来，写明是上半年。"""
    company = replace(COMPANY, market="cn")
    filed(conn, "2026年半年度报告", date(2026, 6, 30), "H1", date(2026, 8, 28), mainland(
        "半年度", "财务费用变动原因说明：汇兑损失增加。", 营业收入=(2000, 1850), 营业成本=(1200, 1110),
        销售费用=(400, 370), 财务费用=(200, 30), 净利润=(200, 340)), company)
    filed(conn, "2026年第三季度报告", date(2026, 9, 30), "Q", date(2026, 10, 30), mainland(
        "前三季度（1-9月）", "", 营业收入=(3000, 2800), 营业成本=(1800, 1680), 销售费用=(600, 560),
        财务费用=(300, 50), 净利润=(300, 510)), company)
    judged(conn, written(conn, settings, "门店观察", datetime(2026, 10, 8, 9, tzinfo=HONG_KONG)), "门店扩张还没到头")
    block = section(client.get(f"/companies/{company_id(conn)}").text, 'id="fb-h"')
    said = next(plain(line) for line in block.split("<li")[1:] if "财务费用" in line)
    assert "0.50 → 3.00 亿元 +500% 上半年：汇兑损失增加。" in said


# —— 英文的原因配中文 ——

ENGLISH = "primarily due to 12% more stores."


@pytest.fixture
def in_english(request, conn, settings, monkeypatch) -> list[dict]:
    """最近一期的原因是用英文写的。返回每次请模型译的是哪几句。"""
    why = getattr(request, "param", ENGLISH)
    text = body(QUARTER, 2026).replace(
        "盲盒的收入同比增长45.8%，主要由于新开了两百家门店。",
        f"盲盒 revenue increased 45.8% year-over-year, {why}")
    assert why in text
    filed(conn, "2026年第三季度业绩公告", date(2026, 9, 30), "Q", date(2026, 11, 18), text)
    judged(conn, written(conn, settings, "门店观察", datetime(2026, 10, 8, 9, tzinfo=HONG_KONG)), "门店扩张还没到头")
    monkeypatch.setattr(in_chinese, "prepare", lambda _settings: db.connect(settings))
    monkeypatch.setattr(in_chinese, "llm_configured", lambda _settings: True)
    return []


def translating(monkeypatch, asked: list, *replies) -> None:
    left = list(replies)

    def chat(_settings, messages, *, usage, json_object):
        asked.append((messages[0]["content"], json.loads(messages[1]["content"])))
        reply = left.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return json.dumps(reply, ensure_ascii=False), "synthetic"

    monkeypatch.setattr(ask_chinese, "chat", chat)


def reason(conn, client) -> str:
    block = section(client.get(f"/companies/{company_id(conn)}").text, 'id="fb-h"')
    return next(link for link in re.findall(r'<a class="fb-why.*?</a>', block, re.S))


def test_an_english_reason_gets_chinese_above_it(conn, client, in_english, monkeypatch, capsys):
    assert reason(conn, client).endswith(f' lang="en">{ENGLISH}</a>')
    translating(monkeypatch, in_english, {"1": "主要是门店多了12%。"})
    assert in_chinese.main([]) == 0
    (system, given), = in_english
    assert given == {"1": ENGLISH} and f"{NAME}在财报里" in system and "比的是2026年第三季度和上年同期" in system
    assert re.search("第 1 处：盲盒。前面是「[^」]*盲盒[^」]*」$", system)
    assert "译成 1 句" in capsys.readouterr().out
    shown = reason(conn, client)
    assert plain(shown).split() == ["主要是门店多了12%。", *ENGLISH.split()]
    assert f'lang="en" title="{ENGLISH}">{ENGLISH}<' in shown
    # 译过的不再问。提示词改了版本的重译，译好以前照旧用旧的。
    assert in_chinese.main([]) == 0 and len(in_english) == 1
    monkeypatch.setattr(in_chinese, "VERSION", in_chinese.VERSION + 1)
    translating(monkeypatch, in_english, *[{"1": "主要是门店多了13%。"}] * 2)
    assert in_chinese.main([]) == 0 and len(in_english) == 3
    assert "主要是门店多了12%。" in reason(conn, client)


def test_figures_that_do_not_match_leave_the_english_alone(conn, client, in_english, monkeypatch):
    """数对不上的隔天再试，三次以后不再问。"""
    for _day in range(in_chinese.TRIES + 1):
        translating(monkeypatch, in_english, *[{"1": "主要是门店多了21%。"}] * 2)
        assert in_chinese.main([]) == 0
    assert len(in_english) == 2 * in_chinese.TRIES
    assert reason(conn, client).endswith(f' lang="en">{ENGLISH}</a>')


OF_THE_SECOND = "primarily due to 12% more stores opened in the second quarter of 2026."


@pytest.mark.parametrize("in_english", [OF_THE_SECOND], indirect=True)
def test_another_quarter_called_this_one_is_translated_again(conn, client, in_english, monkeypatch):
    """第二季度的事译成了「这一季」：存着的也不摆，下一次跑的时候自己重译。"""
    wrong = "主要是这一季新开的门店多了12%。"
    in_chinese._save(conn, OF_THE_SECOND, wrong, "")
    conn.commit()
    assert reason(conn, client).endswith(f' lang="en">{OF_THE_SECOND}</a>')
    translating(monkeypatch, in_english, {"1": wrong}, {"1": "主要是2026年第二季度新开的门店多了12%。"})
    assert in_chinese.main([]) == 0
    assert "原文说的是第二季度，写成了「这一季」" in in_english[1][0]
    assert "主要是2026年第二季度新开的门店多了12%。" in reason(conn, client)
    assert in_chinese.main([]) == 0 and len(in_english) == 2


OF_A_SEGMENT = "primarily due to 12% more stores that our UoS segment opened in the quarter."


@pytest.mark.parametrize("in_english", [OF_A_SEGMENT], indirect=True)
def test_a_short_name_copied_into_the_chinese_is_translated_again(conn, client, in_english, monkeypatch):
    """公司自己起的简称照抄在存着的译文里：下一次跑的时候连全称一起给，重译。页面上照旧先用旧的。"""
    in_chinese._save(conn, OF_A_SEGMENT, "主要是UoS新开的门店多了12%。", "")
    conn.commit()
    monkeypatch.setattr(short_names, "own", lambda _conn, _articles, _texts: {"UoS": "Umbrellas of Sorts"})
    assert "主要是UoS新开的门店多了12%。" in reason(conn, client)
    translating(monkeypatch, in_english, {"1": "主要是雨具分部（UoS）新开的门店多了12%。"})
    assert in_chinese.main([]) == 0 and "UoS 是 Umbrellas of Sorts。" in in_english[0][0]
    assert "主要是雨具分部（UoS）新开的门店多了12%。" in reason(conn, client)
    assert in_chinese.main([]) == 0 and len(in_english) == 1


def test_no_reply_is_not_a_try(conn, client, in_english, monkeypatch, capsys):
    translating(monkeypatch, in_english, *[LLMError("合成的断网")] * 2)
    assert in_chinese.main([]) == 0
    assert "模型没交回来 1 句" in capsys.readouterr().out
    assert conn.execute("SELECT count(*) AS n FROM filing_chinese").fetchone()["n"] == 0


def test_listing_what_is_left_calls_no_model(conn, client, in_english, monkeypatch, capsys):
    monkeypatch.setattr(ask_chinese, "chat", lambda *_args, **_kw: pytest.fail("调了模型"))
    assert in_chinese.main(["--dry-run"]) == 0
    said = capsys.readouterr().out
    assert "1 句还没有中文" in said and f"{NAME} 盲盒：{ENGLISH}" in said
    # 问库问到才现取的公司也有概览，一样译。
    conn.execute("UPDATE companies SET asked_at = now() WHERE name_zh = %s", (NAME,))
    conn.commit()
    try:
        assert in_chinese.main(["--dry-run"]) == 0
        assert "1 句还没有中文" in capsys.readouterr().out
    finally:
        conn.execute("UPDATE companies SET asked_at = NULL WHERE name_zh = %s", (NAME,))
        conn.commit()


def test_a_company_without_filings_looks_as_before(conn, settings, client):
    judged(conn, written(conn, settings, "门店观察", datetime(2026, 10, 8, 9, tzinfo=HONG_KONG)), "门店扩张还没到头")
    page = client.get(f"/companies/{company_id(conn)}").text
    assert "最近一期财报" not in page and "tab=filings" not in page
    # 没有财报的公司打开那一页，回到概览。
    assert "各位作者怎么看" in client.get(f"/companies/{company_id(conn)}?tab=filings").text


# —— 文章页、财报的阅读页 ——


def test_an_article_ends_with_the_filing_then_and_the_one_after(conn, settings, client, reports):
    article_id = written(conn, settings, f"{NAME}门店观察", datetime(2026, 10, 8, 9, tzinfo=HONG_KONG))
    block = section(client.get(f"/articles/{article_id}").text, 'aria-labelledby="filed-h"')
    said = plain(block)
    assert "写的时候 2026年第二季度 收入 +29%，净利润 +33% 2026-08-20 发布" in said
    assert "后来 2026年第三季度 收入 +25%，净利润 −17% 2026-11-18 发布" in said


def test_an_article_about_nobody_in_particular_has_no_filing(conn, settings, client, reports):
    article_id = written(
        conn, settings, "读书笔记", datetime(2026, 10, 8, 9, tzinfo=HONG_KONG), "今天读了一本讲城市的书。" * 20)
    assert 'id="filed-h"' not in client.get(f"/articles/{article_id}").text


def test_reading_a_filing(conn, settings, client, reports):
    after = written(conn, settings, f"{NAME}三季报点评", datetime(2026, 11, 20, 9, tzinfo=HONG_KONG))
    judged(conn, after, "增长靠新店，老店没动")
    page = client.get(f"/articles/{reports['third']}").text
    nav = section(page, 'class="filing-nav"', "</nav>")
    assert "利润表 现金流" in plain(nav) and "← 2026年第二季度" in plain(nav) and "→" not in plain(nav)
    assert f"{NAME}的财报" in plain(page)
    assert f'href="/companies/{company_id(conn)}?tab=filings"' in page
    said = section(page, 'aria-label="财报出来以后作者怎么看"')
    assert "增长靠新店，老店没动" in said and "方伟" in said
    # 三个月前的那一份，这篇不是冲着它写的。
    assert "财报出来以后作者怎么看" not in client.get(f"/articles/{reports['second']}").text
    assert "2026年第三季度 →" in plain(client.get(f"/articles/{reports['second']}").text)


def test_the_contents_of_a_filing_jump_to_each_section(conn, client):
    """顶上一直有「目录」，列着每一节；大的几章在开头也列一遍，点了落到那个标题。"""
    chapters = ("业务回顾", "财务回顾", "前景展望")
    text = "\n\n".join(f"## {name}\n\n### {name}一\n\n上半年门店增加 20 家。" for name in chapters)
    article_id = filed(conn, "2026年第三季度业绩公告", date(2026, 9, 30), "Q", date(2026, 11, 18), text)
    page = client.get(f"/articles/{article_id}").text
    assert page.count('<button type="button" class="toc-open" popovertarget="filing-toc">') == 2
    listed = section(page, 'id="filing-toc"', "</nav>")
    assert re.findall(r'<li class="toc-(\d)"><a href="#(s\d+)">([^<]+)</a>', listed) == [
        ("1", "s0", "业务回顾"), ("2", "s1", "业务回顾一"), ("1", "s3", "财务回顾"), ("2", "s4", "财务回顾一"),
        ("1", "s6", "前景展望"), ("2", "s7", "前景展望一")]
    opening = section(page, 'class="filing-chapters"', "</nav>")
    assert re.findall(r'<li><a href="#(s\d)">', opening) == ["s0", "s3", "s6"]
    assert '<h2 id="s3">财务回顾</h2>' in page and '<h3 id="s4">财务回顾一</h3>' in page


# —— 财报簿：存的时候算好，认法改了重算 ——


def ledger(conn) -> dict[int, dict]:
    rows = conn.execute("SELECT article_id, version, body FROM filing_ledger").fetchall()
    return {row["article_id"]: row for row in rows}


def test_a_corrected_filing_is_read_again(conn, reports):
    assert ledger(conn)[reports["third"]]["body"]["figures"]["revenue"]["3"][0][0] == 1e9
    again = filed(conn, "2026年第三季度业绩公告", date(2026, 9, 30), "Q", date(2026, 11, 25),
                  body(QUARTER, 2026, sold=(1100, 800)))
    assert again == reports["third"]
    assert ledger(conn)[again]["body"]["figures"]["revenue"]["3"][0][0] == 1.1e9
    assert len(ledger(conn)) == 3


def test_older_readings_are_done_again_once(conn, settings, reports, monkeypatch):
    assert books.rebuild_if_stale(settings) == 0
    conn.execute("DELETE FROM filing_ledger WHERE article_id = %s", (reports["year"],))
    conn.commit()
    assert books.rebuild_if_stale(settings) == 1  # 上线前就收着的那些
    monkeypatch.setattr(books, "VERSION", books.VERSION + 1)
    assert books.rebuild_if_stale(settings) == 3
    assert books.rebuild_if_stale(settings) == 0


def test_one_filing_that_cannot_be_read_does_not_stop_the_rest(conn, settings, reports, monkeypatch):
    real = books.measure

    def measure(title, meta, chunks):
        if "第三季度" in title:
            raise ValueError("读不出来")
        return real(title, meta, chunks)

    monkeypatch.setattr(books, "measure", measure)
    monkeypatch.setattr(books, "VERSION", books.VERSION + 1)
    assert books.rebuild_if_stale(settings) == 3
    assert [ledger(conn)[reports[name]]["body"] == {} for name in ("year", "second", "third")] == [False, False, True]
    assert books.rebuild_if_stale(settings) == 0  # 读不出来的不用每次启动都再试
    with TestClient(create_app(settings)) as client:
        assert NAME in client.get("/filings").text
        assert client.get(f"/companies/{company_id(conn)}?tab=filings").status_code == 200


def test_a_source_that_is_switched_off_shows_nowhere(conn, settings, reports, tmp_path):
    article_id = written(conn, settings, f"{NAME}门店观察", datetime(2026, 10, 8, 9, tzinfo=HONG_KONG))
    judged(conn, article_id, "门店扩张还没到头")
    listed = settings.sources_path.read_text(encoding="utf-8")
    off = tmp_path / "off.yaml"
    off.write_text(re.sub(r"(id: company-filings\b.+?enabled: )true", r"\1false", listed, flags=re.S), encoding="utf-8")
    with TestClient(create_app(replace(settings, sources_path=off))) as client:
        assert "还没有收财报" in client.get("/filings").text
        assert "最近一期财报" not in client.get(f"/companies/{company_id(conn)}").text
        assert 'id="filed-h"' not in client.get(f"/articles/{article_id}").text


def test_the_report_ends_with_the_same_years_as_the_filings_tab(conn, client, reports):
    from researchlib.company_report import VERSION, store

    store.save(conn, company_id(conn), VERSION, status="ok", model="fake", body="## 一、商业模式\n\n靠盲盒赚钱。")
    page = client.get(f"/companies/{company_id(conn)}").text
    years = section(page, 'aria-labelledby="r-years"')
    assert "附：历年数据" in years and "收入" in plain(years)
    assert plain(section(page, '<table class="fy-table">', "</table>")) == plain(section(
        client.get(f"/companies/{company_id(conn)}?tab=filings").text, '<table class="fy-table">', "</table>"))
    assert 'href="#r-years">附：历年数据<' in page


def test_the_report_says_when_a_newer_filing_has_come_out(conn, client, reports):
    from researchlib.company_report import VERSION, store

    written = store.save(
        conn, company_id(conn), VERSION, status="ok", model="fake", body="## 一、商业模式\n\n靠盲盒赚钱。")
    assert "report-since" not in client.get(f"/companies/{company_id(conn)}").text
    conn.execute(
        "UPDATE company_reports SET created_at = (SELECT published_at FROM articles WHERE id = %s) - %s WHERE id = %s",
        (reports["third"], timedelta(days=30), written))
    conn.commit()
    said = section(client.get(f"/companies/{company_id(conn)}").text, 'class="report-since"', "</p>")
    assert "写完以后又出了 2026年第三季度的财报" in plain(said) and "收入" in plain(said)
    assert f'href="/articles/{reports["third"]}"' in said
    assert f'href="/companies/{company_id(conn)}?tab=overview"' in said


# —— 公司自述 ——


ANNUAL_WORDS = "我们向经销商收取的使用费只占收入的3%，其余来自向他们销售盲盒。"
LATER_WORDS = "两国的门店数量仍有所减少，关闭的都是商场外的小店。"
FEE_WORDS = "We do not take ownership of inventory; sellers ship directly to buyers."
SLOGAN = "本集团始终坚持以顾客为中心，不断巩固行业领先地位。"


def talk(name: str, count: int = 60) -> str:
    """几十句成句的话，每份财报的都不一样。"""
    words = random.Random(name)
    return "\n\n" + "\n\n".join(f"本集团{''.join(words.choices(FILLER, k=30))}。" for _ in range(count))


@pytest.fixture
def told(conn, settings, monkeypatch) -> dict:
    """年报、中期业绩公告各有一段讲生意的话。返回两份的编号，和每次问模型的消息（asked）。"""
    monkeypatch.setattr(in_their_words, "prepare", lambda _settings: db.connect(settings))
    monkeypatch.setattr(in_their_words, "ensure_llm", lambda _settings: None)
    return {
        "asked": [],
        "year": filed(conn, "2025年年度报告", date(2025, 12, 31), "FY", date(2026, 3, 25),
                      body(YEAR, 2025, sold=(3000, 2000), net=(600, 500),
                           more=f"\n\n{ANNUAL_WORDS}\n\n{SLOGAN}{talk('年报')}")),
        "half": filed(conn, "2026年中期业绩公告", date(2026, 6, 30), "H1", date(2026, 8, 20),
                      body("截至6月30日止六个月", 2026, more=f"\n\n{LATER_WORDS}\n\n{FEE_WORDS}{talk('中报')}")),
        "quarter": filed(conn, "2026年第三季度业绩公告", date(2026, 9, 30), "Q", date(2026, 11, 18),
                         body(QUARTER, 2026)),
    }


def choosing(
    monkeypatch, asked: list, *words: tuple[str | int, str], left: int = 0, later: tuple[str, str] | None = None,
) -> None:
    """模型挑这几处，一处讲一件要紧的事；英文的都译成同一句。写的是第几条论点的（数字），是配给论点的。定稿的时候最后
    left 处不留。later 是（原来那句, 后来那句）：对后来几份的时候换掉它，没写的都算没变，这一问不记进 asked。公司答的五
    样（on_subjects）公司页上不摆，这里不挑，也不记。"""
    def chat(_settings, messages, *, usage, json_object):
        system, given = (message["content"] for message in messages)
        if system == on_subjects.PROMPT:
            return json.dumps({"list": []}), "synthetic"
        if system.startswith(in_their_words.RENEW.partition("ONCE")[0]):
            was, now = later or ("", "")
            marks = [line[0] for line in given.split("# 摆着的几处")[1].split("\n")[1:] if later and was in line]
            return json.dumps({"look": dict.fromkeys(marks, "后来变了"), "words": [
                {"mark": mark, "at": 1, "say": now} for mark in marks], "gone": []}, ensure_ascii=False), "synthetic"
        if system in (in_their_words.CHOOSE, on_theses.CHOOSE):
            listed = re.findall(r"^([A-Z])\. ", given, re.M)
            return json.dumps({"keep": listed[:len(listed) - left]}), "synthetic"
        asked.append(given)
        at = {say: next(int(found[1]) for found in re.finditer(r"^\[(\d+)\] (.*(?:\n(?!\[|\n).*)*)", given, re.M)
                        if say in found[2]) for _name, say in words}
        if system == on_theses.PROMPT:
            data = {"words": [
                {"thesis": name, "at": at[say], "say": say} for name, say in words if isinstance(name, int)]}
        else:
            assert system == in_their_words.PROMPT
            data = {"list": [{"point": f"要紧的事：{name}", "found": [{"name": name, "at": at[say], "say": say}]}
                             for name, say in words if isinstance(name, str)]}
        return json.dumps(data, ensure_ascii=False), "synthetic"

    monkeypatch.setattr(in_their_words, "chat", chat)
    monkeypatch.setattr(ask_chinese, "translated", lambda _settings, texts, _usage, *, about, patient, names, before: (
        dict.fromkeys(texts, "货不归我们，卖家直接发给买家。"), {}))


PICKED = (("使用费占比", ANNUAL_WORDS), ("关掉的门店", LATER_WORDS), ("不压货", FEE_WORDS))


def test_the_overview_opens_with_what_the_company_says_of_itself(conn, client, told, monkeypatch, capsys):
    page = f"/companies/{company_id(conn)}"
    assert "公司自述" not in client.get(page).text
    choosing(monkeypatch, told["asked"], *PICKED, ("以顾客为中心", SLOGAN), left=1)
    assert in_their_words.main(["--dry-run"]) == 0 and not told["asked"]
    said = capsys.readouterr().out
    assert "要挑 1 家" in said and f"字，{NAME}2025年年度报告、{NAME}2026年中期业绩公告" in said
    assert in_their_words.main([]) == 0
    given, = told["asked"]
    assert ANNUAL_WORDS in given and LATER_WORDS in given and "2026年第三季度业绩公告" not in given  # 三季报只有表
    assert "期内盈利" not in given and "人民币百万元" not in given  # 报表和表头不给模型
    html = client.get(page).text
    assert html.index("公司自述") < html.index("最近一期财报")
    block = section(html, 'id="told-h"')
    assert re.findall("<h4>(.*?)</h4>", block) == [name for name, _say in PICKED]
    assert f'<a href="/articles/{told["year"]}">2025年年度报告</a>、<a href="/articles/{told["half"]}">' in block
    assert f"{ANNUAL_WORDS} <span" in block and f"{LATER_WORDS} <span" in block and SLOGAN not in block
    assert "货不归我们，卖家直接发给买家。" in block and f'lang="en" title="{FEE_WORDS}">{FEE_WORDS}</p>' in block
    # 点开就是写着这一句的那一段。
    link = re.search(r'href="(/articles/\d+\?chunk=(\d+)[^"]*)">\s*<h4>关掉的门店', block)
    there = conn.execute(
        "SELECT body FROM article_chunks WHERE article_id = %s AND ord = %s", (told["half"], link[2])).fetchone()
    assert LATER_WORDS in there["body"]
    assert client.get(link[1].replace("&amp;", "&")).status_code == 200


def test_quotes_are_picked_again_when_a_filing_or_the_prompt_changes(conn, client, told, monkeypatch, capsys):
    asked = told["asked"]
    choosing(monkeypatch, asked, *PICKED)
    assert in_their_words.main([]) == 0 and in_their_words.main([]) == 0
    assert len(asked) == 1 and "要挑 0 家" in capsys.readouterr().out
    later = "我们把盲盒的出货从商场搬到自己的门店，商场里只留展示的样品。"
    filed(conn, "2026年第三季度业绩公告", date(2026, 9, 30), "Q", date(2026, 11, 18),
          body(QUARTER, 2026, more=f"\n\n{later}{talk('三季报')}"))
    choosing(monkeypatch, asked, PICKED[0], ("出货的地方", later), ("以顾客为中心", SLOGAN))
    assert in_their_words.main([]) == 0
    assert len(asked) == 2 and "2026年中期业绩公告" not in asked[1]
    block = section(client.get(f"/companies/{company_id(conn)}").text, 'id="told-h"')
    assert "出货的地方" in block and "关掉的门店" not in block
    monkeypatch.setattr(in_their_words, "VERSION", in_their_words.VERSION + 1)
    assert in_their_words.main(["--limit", "0"]) == 0
    assert len(asked) == 2 and "要挑 1 家" in capsys.readouterr().out
    assert in_their_words.main([]) == 0 and len(asked) == 3


def test_the_prospectus_speaks_too_and_a_new_talk_changes_nothing(conn, client, told, monkeypatch, capsys):
    """招股书进来了重挑一遍，写着是哪年的招股书；以后又多一份投资者问答，不为它花钱。"""
    asked, page = told["asked"], f"/companies/{company_id(conn)}"
    choosing(monkeypatch, asked, *PICKED)
    assert in_their_words.main([]) == 0
    trade = "新款卖得好的盲盒一个月就要补货，机器人商店租金低，几个月回本。"
    book = disclosed(conn, "招股书（2020年12月）", "prospectus", date(2020, 12, 1),
                     f"## 行业概览\n\n{SLOGAN}{talk('行业')}\n\n## 业务\n\n### 销售渠道\n\n{trade}{talk('招股书')}")
    first = disclosed(conn, "投资者问答（2026年10月21日）", "relations", date(2026, 10, 22),
                      f"### 存货为什么涨了\n\n海外的货在路上的时间长。{talk('问答')}")
    choosing(monkeypatch, asked, *PICKED[:2], ("机器人商店", trade))
    assert in_their_words.main([]) == 0
    assert len(asked) == 2 and "## 业务 › 销售渠道" in asked[1] and "## 存货为什么涨了" in asked[1]
    assert "行业概览" not in asked[1]
    block = section(client.get(page).text, 'id="told-h"')
    assert re.search(rf'<a href="/articles/{book}\?chunk=\d+[^"]*">\s*<h4>机器人商店</h4>', block)
    assert f'<a href="/articles/{book}">招股书（2020年12月）</a>' in block and f"/articles/{first}" not in block
    second = disclosed(
        conn, "投资者问答（2026年12月2日）", "relations", date(2026, 12, 3),
        f"### 管理层介绍\n\n{talk('先讲')}\n\n### 海外：深耕细作\n\n{talk('海外')}\n\n"
        f"### 明年开几家店？\n\n{talk('开店')}\n\n#### 北方\n\n{talk('北方')}\n\n### 门店的租金\n\n{talk('租金')}")
    capsys.readouterr()
    assert in_their_words.main([]) == 0 and len(asked) == 2 and "要挑 0 家" in capsys.readouterr().out
    # 「财报」一栏另起一段列着，框里打名字直接打开；数和「各期财报」里没有它们。
    tab = client.get(f"{page}?tab=filings").text
    listed = section(tab, 'id="others-h"')
    assert ">投资者问答、招股书</h2>" in listed and "招股书是上市那年写的" in listed
    question = re.search(rf'href="(/articles/{first}\?chunk=\d+)">存货为什么涨了</a>', listed)
    assert "在路上的时间长" in client.get(question[1]).text
    # 问了什么：管理层讲稿里的小标题、答里分的小节不算。
    assert re.findall(rf'href="/articles/{second}\?chunk=\d+">([^<]+)</a>', listed) == [
        "管理层介绍", "明年开几家店？", "门店的租金"]
    assert [int(found) for found in re.findall(r'class="issue-name" href="/articles/(\d+)"', listed)] == [
        second, first, book]
    assert "招股书" not in section(tab, 'id="issues-h"') and '<span class="num">3</span> 份' in tab
    for typed, there in ((f"{NAME}招股书", book), (f"{NAME} 投资者问答", second)):
        assert client.get("/filings", params={"q": typed}).headers["location"] == f"/articles/{there}"


def test_what_was_announced_between_two_reports_is_listed_apart(conn, client, told, monkeypatch, capsys):
    """公告在「财报」一栏自己一块，写是哪件事和头一句。来一份不为它重挑公司自述；哪天重挑了，看后来变没变时读得到。"""
    choosing(monkeypatch, told["asked"], *PICKED)
    assert in_their_words.main([]) == 0
    sold = "2026年第三季度整体收益同比下跌45%至50%，其中海外下跌得最多。"
    told_of = {"lead": sold.rstrip("。")}
    quarter = disclosed(conn, "公告（2026年10月27日，2026年第三季度最新业务状况）", "update", date(2026, 10, 27),
                        f"{sold}{talk('公告')}", **told_of)
    probe = disclosed(conn, "公告（2026年1月14日，收到监管部门发出的调查通知书）", "update", date(2026, 1, 14),
                      "本公司收到监管部门发出的调查通知书。", lead="本公司收到监管部门发出的调查通知书")
    lost = "公司计提存货减值准备合计9.31亿元，全部记在2025年第四季度，少了7.45亿元净利润"
    written_off = disclosed(
        conn, "公告（2026年1月12日，计提存货减值准备）", "update", date(2026, 1, 12), f"{lost}。", lead=lost)
    capsys.readouterr()
    assert in_their_words.main([]) == 0 and len(told["asked"]) == 1 and "要挑 0 家" in capsys.readouterr().out
    book = disclosed(conn, "招股书（2020年12月）", "prospectus", date(2020, 12, 1), f"## 业务\n\n{talk('招股书')}")
    page = f"/companies/{company_id(conn)}"
    tab = client.get(f"{page}?tab=filings").text
    listed = section(tab, 'id="news-h"')
    assert re.findall(r'class="issue-name" href="/articles/(\d+)">([^<]+)<', listed) == [
        (str(quarter), "2026年第三季度最新业务状况"), (str(probe), "收到监管部门发出的调查通知书"),
        (str(written_off), "计提存货减值准备")]
    # 概览的「最近」摆近半年的；第三季度的财报出了，那一季先登的那份不摆。
    monkeypatch.setattr("researchlib.web.routes.today", lambda zone: date(2026, 3, 1))
    lately = section(client.get(page).text, 'id="lately-news-h"')
    assert re.findall(r'href="/articles/(\d+)">', lately) == [str(probe), str(written_off)] and lost in lately
    # 标题差不多就是那一句的，不再写一遍；那一句说得更多的照摆。
    assert re.findall(r'class="issue-said">([^<]+)<', listed) == [told_of["lead"], lost]
    assert re.findall(r'class="issue-name" href="/articles/(\d+)"', section(tab, 'id="others-h"')) == [str(book)]
    opened = client.get(f"/articles/{quarter}").text
    assert "公司在两份财报中间登的公告" in opened and "同比下跌45%至50%" in opened
    # 一家有好几份，各说各的事：框里打「某某公告」，去那一栏。
    assert client.get("/filings", params={"q": f"{NAME}公告"}).headers["location"] == f"{page}?tab=filings"
    after = {one.filing.id for one in in_their_words.since_the_year(conn, company_id(conn))}
    read = {one.filing.id for one in in_their_words.of_company(conn, company_id(conn))}
    assert quarter in after and quarter not in read


def test_a_trial_is_only_seen_through_the_api(conn, client, told, monkeypatch):
    company = company_id(conn)
    choosing(monkeypatch, told["asked"], *PICKED)
    assert in_their_words.main(["--company", NAME, "--draft"]) == 0
    assert "公司自述" not in client.get(f"/companies/{company}").text
    api = f"/api/v1/companies/{company}/words"
    assert client.get(api).status_code == 404 and client.get(f"{api}?status=draft").status_code == 400
    assert client.get("/api/v1/companies/999999/words").status_code == 404
    tried = client.get(f"{api}?status=any").json()["words"]
    assert tried["status"] == "draft" and [one["name"] for one in tried["items"]] == [name for name, _say in PICKED]
    assert tried["items"][0]["text"] == ANNUAL_WORDS and tried["items"][0]["filing"] == "2025年年度报告"
    assert tried["items"][2]["zh"] and f"/articles/{told['half']}?chunk=" in tried["items"][2]["url"]
    # 试过、没摆上去的，晚上那一次不会自己又挑一遍摆出来；要重挑写 --force。
    assert in_their_words.main([]) == 0
    assert client.get(api).status_code == 404 and len(told["asked"]) == 1
    assert in_their_words.main(["--force"]) == 0
    assert client.get(api).json()["words"]["status"] == "ok" and len(told["asked"]) == 2


def test_the_drafts_that_were_read_are_the_ones_put_on_the_page(conn, settings, client, told, monkeypatch, capsys):
    """重挑一遍挑出来的不会一样：读过的试挑结果直接摆上页面，不再问模型。照旧说明挑的不摆。"""
    argued(conn, settings)
    page = f"/companies/{company_id(conn)}"
    choosing(monkeypatch, told["asked"], *PICKED, (1, LATER_WORDS))
    assert in_their_words.main(["--draft"]) == 0 and len(told["asked"]) == 2
    assert in_their_words.main(["--draft"]) == 0 and len(told["asked"]) == 2  # 上线打断了再跑一次，试过的不重来
    assert in_their_words.main(["--promote", "--company", "没有这家"]) == 0
    assert "公司自述" not in client.get(page).text
    capsys.readouterr()
    assert in_their_words.main(["--promote"]) == 0
    assert capsys.readouterr().out == (
        f"公司自述：摆上页面 1 家：{NAME}\n论点下面的「公司说」：摆上页面 1 家：{NAME}\n"
        f"搜索里公司答的五样：摆上页面 1 家：{NAME}\n")
    assert "使用费占比" in client.get(page).text and beside_theses(conn, client)[0].startswith("公司说 ")
    assert in_their_words.main([]) == 0 and len(told["asked"]) == 2  # 摆上去的就是挑好的，不再挑
    monkeypatch.setattr(in_their_words, "VERSION", in_their_words.VERSION + 1)
    assert in_their_words.main(["--promote", "--only", "words"]) == 0
    assert "公司自述：摆上页面 0 家\n" in capsys.readouterr().out


def test_one_quote_can_be_taken_off_the_page(conn, client, told, monkeypatch, capsys):
    """读过觉得一处是凑数的：只拿掉它，别的几处照旧，不问模型，以后也不重挑。"""
    page = f"/companies/{company_id(conn)}"
    choosing(monkeypatch, told["asked"], *PICKED, ("以顾客为中心", SLOGAN))
    assert in_their_words.main([]) == 0 and SLOGAN in client.get(page).text
    take = ["--drop", f"{NAME}:以顾客为中心"]
    with pytest.raises(SystemExit):
        in_their_words.main(take)  # 没写是「公司自述」还是「公司说」
    with pytest.raises(SystemExit, match="没有以客为尊，摆着的是：使用费占比、关掉的门店、不压货、以顾客为中心"):
        in_their_words.main(["--only", "words", "--drop", f"{NAME}:以客为尊"])
    capsys.readouterr()
    assert in_their_words.main(["--only", "words", *take]) == 0
    assert capsys.readouterr().out == f"公司自述：{NAME}拿掉以顾客为中心，还剩 3 处：使用费占比、关掉的门店、不压货\n"
    block = section(client.get(page).text, 'id="told-h"')
    assert re.findall("<h4>(.*?)</h4>", block) == [name for name, _say in PICKED]
    before, now = conn.execute("SELECT words, stats, filings FROM filing_words ORDER BY id").fetchall()
    assert before["words"][:3] == now["words"] and before["filings"] == now["filings"]
    assert len(now["stats"]["kept"]) == 3 and now["stats"]["left"][-1]["said"] == SLOGAN
    assert in_their_words.main([]) == 0 and len(told["asked"]) == 1


def test_drafts_lose_what_was_not_wanted_before_they_are_shown(conn, client, told, monkeypatch, capsys):
    """试挑的读过了，先拿掉几处再摆。一次拿几家的，公司写在前面；同名的只拿第二处，写「.2」；写错一处，一家也不动。"""
    choosing(monkeypatch, told["asked"], *PICKED, (PICKED[0][0], SLOGAN))
    assert in_their_words.main(["--draft", "--only", "words"]) == 0
    take = ["--only", "words", "--draft", "--drop", f"{NAME}:{PICKED[0][0]}.2"]
    with pytest.raises(SystemExit, match="没有这家的公司自述里没有风险，挑出来的是：（空的）"):
        in_their_words.main([*take, "没有这家:风险"])
    assert len(conn.execute("SELECT id FROM filing_words").fetchall()) == 1
    assert in_their_words.main(take) == 0 and in_their_words.main(["--promote", "--only", "words"]) == 0
    block = section(client.get(f"/companies/{company_id(conn)}").text, 'id="told-h"')
    assert re.findall("<h4>(.*?)</h4>", block) == [name for name, _say in PICKED] and SLOGAN not in block


def test_an_outdated_quote_gives_way_to_a_newer_one_picked_by_hand(
    conn, settings, client, told, monkeypatch, capsys, tmp_path,
):
    """年报里的一句后来不算数了：照新的那份手挑一句换上，别的几处照旧，不重挑。抄错一处，一家也不动。"""
    argued(conn, settings)
    asked, picks, second = told["asked"], tmp_path / "picks.json", f"{PICKED[0][0]}.2"  # 同名的第二处
    choosing(monkeypatch, asked, *PICKED[:2], (PICKED[0][0], SLOGAN), (1, LATER_WORDS))
    assert in_their_words.main([]) == 0 and len(asked) == 2

    def put(part: str, **chosen: list) -> int:
        picks.write_text(json.dumps({NAME: chosen}, ensure_ascii=False), encoding="utf-8")
        return in_their_words.main(["--only", part, "--put", str(picks)])

    with pytest.raises(SystemExit):
        in_their_words.main(["--put", str(picks)])  # 没写是「公司自述」还是「公司说」
    fresh = [told["half"], FEE_WORDS]
    for wrong, why in (({"以客为尊": fresh}, "没有以客为尊，摆着的是：使用费占比、关掉的门店$"),
                       ({second: [told["half"], "我们自己压货"]}, "「我们自己压货」在财报里找不到"),
                       ({second: [told["year"], FEE_WORDS]}, "在财报里找不到")):
        with pytest.raises(SystemExit, match=why):
            put("words", 关掉的门店=[told["half"], FEE_WORDS], **wrong)
    assert conn.execute("SELECT count(*) AS n FROM filing_words").fetchone()["n"] == 1
    capsys.readouterr()
    conn.execute("UPDATE filing_words SET stats = stats || '{\"tries\": 9}'")  # 以前那几处译不成的，不耽误新的这句
    conn.commit()
    assert put("words", **{second: fresh}) == 0
    assert f"公司自述：{NAME}手挑的 1 处摆上了，现在是：使用费占比、关掉的门店、使用费占比\n" in capsys.readouterr().out
    assert put("words", **{second: [*fresh, "不压货"]}) == 0
    block = section(client.get(f"/companies/{company_id(conn)}").text, 'id="told-h"')
    # 「关掉的门店」正好在说头一条论点，摆在它下面。
    assert re.findall("<h4>(.*?)</h4>", block) == ["使用费占比", "不压货"] and SLOGAN not in block
    assert "货不归我们，卖家直接发给买家。" in block  # 英文的接着配上中文
    now = conn.execute("SELECT * FROM filing_words ORDER BY id DESC LIMIT 1").fetchone()
    assert [one["about"] for one in now["words"]] == [1, 2, 3]
    assert [one["said"] for one in now["stats"]["left"][-2:]] == [SLOGAN, FEE_WORDS]
    # 论点下面空着的那条也能摆，小标题就是论点。
    assert put("theses", 管理层做事踏实值得信任=[told["year"], SLOGAN]) == 0
    assert f"公司说 {SLOGAN} 2025年年度报告" in beside_theses(conn, client)
    # 自动挑不看「利润表分析」这种章，手挑的有人读过，哪一章的都行。
    rent = "商场店的租金跟着客流往下走，街边店续约的时候不再涨租，两样加起来每家店少付一成。"
    third = filed(conn, "2026年第三季度业绩公告", date(2026, 9, 30), "Q", date(2026, 11, 18),
                  body(QUARTER, 2026, more=f"\n\n## 利润表分析\n\n{rent}"))
    assert put("words", 关掉的门店=[third, rent, "店租"]) == 0
    assert f"{rent} <span" in section(client.get(f"/companies/{company_id(conn)}").text, 'id="told-h"')
    assert in_their_words.main([]) == 0 and len(asked) == 2


def test_a_quote_gives_way_to_what_the_company_said_later(conn, client, told, monkeypatch, capsys):
    """挑完拿年报以后出的每一份再对一遍，只在中报里提过一句的也找得到：挑的时候读的是年报和三季报。"""
    third = filed(conn, "2026年第三季度业绩公告", date(2026, 9, 30), "Q", date(2026, 11, 18),
                  body(QUARTER, 2026, more=talk("三季报")))
    book = disclosed(conn, "招股书（2020年12月）", "prospectus", date(2020, 12, 1), f"## 业务\n\n{talk('招股书')}")
    chapters = disclosed(conn, "年报（2025年）", "annual", date(2026, 4, 20), f"## 业务回顾\n\n{talk('年报的几章')}")
    asked = disclosed(conn, "投资者问答（2026年10月21日）", "relations", date(2026, 10, 22),
                      f"### 存货为什么涨了\n\n{talk('问答')}")
    after = in_their_words.since_the_year(conn, company_id(conn))
    assert list(dict.fromkeys(one.filing.id for one in after)) == [third, asked, told["half"]]
    both = in_their_words.read(in_their_words.of_company(conn, company_id(conn)))
    assert set(both) == {told["year"], third, book, chapters, asked}
    filler = talk("年报").split("\n\n")[1]
    choosing(monkeypatch, told["asked"], PICKED[0], ("以顾客为中心", SLOGAN), ("凑一处", filler),
             later=(ANNUAL_WORDS, LATER_WORDS))
    assert in_their_words.main(["--only", "words"]) == 0 and "后来变了，换掉 1 处" in capsys.readouterr().out
    row = conn.execute("SELECT * FROM filing_words").fetchone()
    assert [one["said"] for one in row["words"]] == [LATER_WORDS, SLOGAN, filler]
    assert row["stats"]["left"][-1]["said"] == ANNUAL_WORDS and row["stats"]["looked"][0]["look"] == "后来变了"
    # 中报不在挑的时候读的几份里，换上去的那句照样摆得出来；晚上不为它重挑。
    block = section(client.get(f"/companies/{company_id(conn)}").text, 'id="told-h"')
    assert f"{LATER_WORDS} <span" in block and "2026年中期业绩公告" in block and ANNUAL_WORDS not in block
    assert in_their_words.main(["--only", "words"]) == 0 and len(told["asked"]) == 1


def test_a_business_the_model_passed_over_is_added_by_hand(conn, settings, told, monkeypatch, capsys, tmp_path):
    """搜索里答的几样，模型没挑的一块业务、空着的一样，手工添得上，排在它那一样里；不在六样里的添不上。"""
    picks = tmp_path / "picks.json"
    choosing(monkeypatch, told["asked"], *PICKED)
    assert in_their_words.main(["--only", "subjects"]) == 0

    def put(chosen: dict[str, list]) -> list[str]:
        picks.write_text(json.dumps({NAME: chosen}, ensure_ascii=False), encoding="utf-8")
        assert in_their_words.main(["--only", "subjects", "--put", str(picks)]) == 0
        row = conn.execute("SELECT * FROM subject_words ORDER BY id DESC LIMIT 1").fetchone()
        assert all(one["by_hand"] for one in row["words"]) and len(row["stats"]["kept"]) == len(row["words"])
        return [one["name"] for one in row["words"]]

    for name in ("口碑", "长处.2", "业务"):
        with pytest.raises(SystemExit, match=f"没有{name}，摆着的是：（空的）"):
            put({name: [told["year"], ANNUAL_WORDS]})
    capsys.readouterr()
    fee, later = [told["half"], FEE_WORDS], [told["half"], LATER_WORDS]
    assert put({"业务：代销": fee, "战略": later}) == ["战略", "业务：代销"]
    assert f"{NAME}手挑的 2 处摆上了，现在是：战略、业务：代销\n" in capsys.readouterr().out
    assert put({"长处": [told["year"], ANNUAL_WORDS], "业务：代销": [*fee, "业务：代销、不压货"]}) == [
        "长处", "战略", "业务：代销、不压货"]
    # 同一样再添一处，写「长处.2」；没有第二处，写不出第三处。
    with pytest.raises(SystemExit, match="没有长处.3，摆着的是：长处、战略、业务：代销、不压货"):
        put({"长处.3": fee})
    assert put({"长处.2": fee}) == ["长处", "长处", "战略", "业务：代销、不压货"]
    # 手工添的重挑的时候都接着留，也对着年报以后的每一份看：过时了的换成后来那句，还算手工添的。
    put({"业务：使用费": [told["year"], ANNUAL_WORDS]})
    choosing(monkeypatch, told["asked"], later=(ANNUAL_WORDS, LATER_WORDS))
    assert in_their_words.main(["--only", "subjects", "--force"]) == 0
    row = conn.execute("SELECT * FROM subject_words ORDER BY id DESC LIMIT 1").fetchone()
    assert [(one["name"], one["said"]) for one in row["words"]] == [
        ("长处", LATER_WORDS), ("长处", FEE_WORDS), ("战略", LATER_WORDS), ("业务：代销、不压货", FEE_WORDS),
        ("业务：使用费", LATER_WORDS)]
    assert all(one["by_hand"] and one["article_id"] == told["half"] for one in row["words"])
    assert "后来变了，换掉 2 处" in capsys.readouterr().out and told["half"] in row["filings"]


def test_missing_chinese_is_filled_in_without_picking_again(conn, client, told, monkeypatch, capsys):
    """余额用完，挑好了、中文没译成：先只摆英文，以后每晚接着补，挑的还是那几处。"""
    page, spoken = f"/companies/{company_id(conn)}", "货不归我们，卖家直接发给买家。"
    choosing(monkeypatch, told["asked"], *PICKED)
    translates, asked = ask_chinese.translated, []

    def fails(why: str) -> None:
        def translated(_settings, texts, _usage, *, about, patient, names, before):
            asked.append((about, before))
            return {}, {"wrong": dict.fromkeys(map(str, texts), [why])}

        monkeypatch.setattr(ask_chinese, "translated", translated)

    def block() -> str:
        return section(client.get(page).text, 'id="told-h"')

    fails(ask_chinese.NO_REPLY)
    assert in_their_words.main([]) == 0
    # 早先挑的没记这几句在哪一节，补的时候去库里查，给译的人看的还是一样。
    conn.execute("UPDATE filing_words SET words = "
                 "(SELECT jsonb_agg(one - 'heading') FROM jsonb_array_elements(words) one)")
    conn.commit()
    for _night in range(in_their_words.CHINESE_TRIES):
        assert in_their_words.main([]) == 0
    assert "公司自述：要配中文 1 家" in capsys.readouterr().out and f"{NAME}的公司页最前面" in asked[1][0]
    assert asked[0] == asked[1] and [front[:1] for front in asked[1][1].values()] == ["["]
    assert len(asked) == in_their_words.CHINESE_TRIES + 2  # 挑的时候一次，每晚一次
    assert FEE_WORDS in block() and spoken not in block()
    monkeypatch.setattr(ask_chinese, "translated", translates)
    assert in_their_words.main([]) == 0 and "1 处英文有中文" in capsys.readouterr().out
    assert spoken in block() and len(told["asked"]) == 1
    assert in_their_words.main([]) == 0 and "要配中文" not in capsys.readouterr().out  # 都有了
    for _again in range(in_their_words.CHINESE_TRIES):  # 译成了的不算白试
        assert in_their_words.main(["--chinese", "--force"]) == 0
    assert conn.execute("SELECT stats FROM filing_words").fetchone()["stats"]["tries"] == 0
    # 译得不好的全部重译；重译的数对不上，页面上照旧是原来那句。
    asked.clear()
    fails("原文里没有 21%")
    assert in_their_words.main(["--chinese", "--force"]) == 0 and len(asked) == 1 and spoken in block()


def test_a_short_name_is_translated_with_its_full_name(conn, client, told, monkeypatch):
    """公司自己起的简称，全称写在另一份里：译的时候一起给；好几家都写的是行话，不给。改了译法全部重译的，先存成试译，读过
    再摆。"""
    page, unclear = f"/companies/{company_id(conn)}", "Our UoS segment earns a fee on each umbrella a seller ships."
    named = "We report two segments: Umbrellas of Sorts〔雨具〕 (“UoS”) and RCT (Rain Cape Trade)."
    disclosed(conn, "招股书（2020年12月）", "prospectus", date(2020, 12, 1), f"## 业务\n\n{named}{talk('招股书')}")
    filed(conn, "2026年第三季度业绩公告", date(2026, 9, 30), "Q", date(2026, 11, 18),
          body(QUARTER, 2026, more=f"\n\n{unclear}{talk('三季报')}"))
    choosing(monkeypatch, told["asked"], PICKED[0], ("抽成", unclear), ("以顾客为中心", SLOGAN))
    asked = []

    def translated(_settings, texts, _usage, *, about, patient, names, before):
        asked.append(names)
        return dict.fromkeys(texts, f"雨具分部第{len(asked)}次的译文。"), {}

    monkeypatch.setattr(ask_chinese, "translated", translated)
    assert in_their_words.main([]) == 0
    assert in_their_words.main(["--chinese", "--force", "--draft"]) == 0
    assert asked == [{"UoS": "Umbrellas of Sorts"}] * 2 and "第1次的译文" in client.get(page).text
    assert in_their_words.main(["--promote"]) == 0
    assert "第2次的译文" in client.get(page).text and len(told["asked"]) == 1
    monkeypatch.setattr(short_names, "FIRMS", 0)
    assert in_their_words.main(["--chinese", "--force"]) == 0 and asked[2] == {}


def test_chinese_that_never_comes_out_right_is_given_up(conn, client, told, monkeypatch):
    """译文里的数老是对不上的：补过几次就只摆英文，不每晚再问。"""
    choosing(monkeypatch, told["asked"], *PICKED)
    asked = []

    def translated(_settings, texts, _usage, *, about, patient, names, before):
        asked.append(texts)
        return {}, {"wrong": {"3": ["原文里没有 21%"]}}

    monkeypatch.setattr(ask_chinese, "translated", translated)
    for _night in range(in_their_words.CHINESE_TRIES + 2):
        assert in_their_words.main([]) == 0
    assert len(asked) == in_their_words.CHINESE_TRIES + 1
    kept = conn.execute("SELECT stats FROM filing_words").fetchone()["stats"]
    assert kept["wrong"] == ["第 3 处的中文：原文里没有 21%"]
    assert FEE_WORDS in client.get(f"/companies/{company_id(conn)}").text


@pytest.mark.parametrize("found", [(), PICKED[:2]])
def test_too_little_to_show_is_asked_once_and_never_empties_the_page(conn, client, told, monkeypatch, capsys, found):
    """财报里没有说得具体的，一两处讲不出一门生意：不摆这一块，也不每晚再问。摆过的重挑没挑出来，照旧用上一次的。"""
    page = f"/companies/{company_id(conn)}"
    choosing(monkeypatch, told["asked"], *found)
    assert in_their_words.main([]) == 0 and in_their_words.main([]) == 0
    assert f"{len(found)} 处" in capsys.readouterr().out and len(told["asked"]) == 1
    assert "公司自述" not in client.get(page).text
    choosing(monkeypatch, told["asked"], *PICKED)
    assert in_their_words.main(["--force"]) == 0
    choosing(monkeypatch, told["asked"], *PICKED, left=len(PICKED) - len(found))
    assert in_their_words.main(["--force"]) == 0
    assert "没挑成 1 家" in capsys.readouterr().out
    assert "关掉的门店" in client.get(page).text


def test_companies_added_on_request_are_left_out(conn, told, monkeypatch, capsys):
    """读者问到才现取财报的公司，页面照样能看，不花钱挑。"""
    conn.execute("UPDATE companies SET asked_at = now() WHERE name_zh = %s", (NAME,))
    conn.commit()
    try:
        assert in_their_words.main([]) == 0
        assert "要挑 0 家" in capsys.readouterr().out
        with pytest.raises(SystemExit, match="不在公司表里"):
            in_their_words.main(["--company", NAME])
    finally:
        conn.execute("UPDATE companies SET asked_at = NULL WHERE name_zh = %s", (NAME,))
        conn.commit()


def test_the_company_speaks_for_itself_under_a_thesis(conn, settings, client, told, monkeypatch, capsys):
    """作者说盲盒要凉，下面摆公司写的关店；说管理层的那条公司没讲到，空着。论点重算过、标题变了的重配。"""
    argued(conn, settings)
    asked = told["asked"]
    choosing(monkeypatch, asked, ("关掉的门店", LATER_WORDS), (1, LATER_WORDS))
    assert in_their_words.main([]) == 0
    assert "2 条论点配上 1 条" in capsys.readouterr().out and len(asked) == 2
    assert "看法 1：盲盒的热度会很快退下去\n" in asked[1] and "看法 2：管理层做事踏实值得信任\n" in asked[1]
    figure = "财报 盲盒占收入 70%，同比 +46% 2026年第三季度"
    assert beside_theses(conn, client) == [f"公司说 {LATER_WORDS} 2026年中期业绩公告", figure]
    api = client.get(f"/api/v1/companies/{company_id(conn)}/words").json()["theses"]
    assert [(one["name"], one["text"]) for one in api["items"]] == [("盲盒的热度会很快退下去", LATER_WORDS)]
    assert in_their_words.main([]) == 0 and len(asked) == 2
    conn.execute("UPDATE company_theses SET theses = jsonb_set(theses, '{0,title}', '\"盲盒的热度退得没有那么快\"')")
    conn.commit()
    assert beside_theses(conn, client) == [figure]
    choosing(monkeypatch, asked, (1, FEE_WORDS))
    assert in_their_words.main(["--only", "theses"]) == 0 and len(asked) == 3
    assert beside_theses(conn, client)[0].startswith("公司说 货不归我们，卖家直接发给买家。 2026年中期业绩公告 We do")


def test_a_quote_about_a_thesis_is_shown_under_it_and_nowhere_else(conn, settings, client, told, monkeypatch):
    """同一句话页面上只摆一遍：正好在说某条论点的，从「公司自述」挪到那条论点下面；抬头只写剩下几处摘自哪几份。"""
    argued(conn, settings)
    own = (*PICKED[:2], ("以顾客为中心", SLOGAN))
    choosing(monkeypatch, told["asked"], *own, (1, LATER_WORDS))
    assert in_their_words.main([]) == 0
    assert beside_theses(conn, client)[0] == f"公司说 {LATER_WORDS} 2026年中期业绩公告"
    page = client.get(f"/companies/{company_id(conn)}").text
    assert page.count(LATER_WORDS) == 1 and page.index(LATER_WORDS) < page.index('id="told-h"')
    block = section(page, 'id="told-h"')
    assert re.findall("<h4>(.*?)</h4>", block) == ["使用费占比", "以顾客为中心"]
    assert "2025年年度报告</a>" in block and "2026年中期业绩公告" not in block
    # 目录里「公司自述」后面写的也只是剩下的那几处。
    listed = section(page, 'href="#told-h"', "</a>")
    assert re.findall('class="nobr">(.*?)</span>', listed) == ["使用费占比、", "以顾客为中心"]
    assert "关掉的门店" not in page


def test_only_the_theses_with_a_new_title_are_paired_again(conn, settings, client, told, monkeypatch, capsys):
    """论点添了一条、改了一条的：标题没变的照旧摆原来那句（读过的，有的是手挑的），只问新的。少了一条的不问。"""
    def now(*titles: str) -> None:
        """论点变成这几条，都引着原来那几篇。"""
        theses, = conn.execute("SELECT theses FROM company_theses").fetchone().values()
        conn.execute("UPDATE company_theses SET theses = %s", (json.dumps(
            [{**theses[at % 2], "title": title} for at, title in enumerate(titles)], ensure_ascii=False),))
        conn.commit()

    def pair(*words: tuple[int, str], more: tuple[str, ...] = ()) -> list[tuple[str, str, int]]:
        choosing(monkeypatch, asked, *words)
        assert in_their_words.main(["--only", "theses", *more]) == 0
        row = conn.execute("SELECT * FROM thesis_words ORDER BY id DESC LIMIT 1").fetchone()
        assert len(row["stats"]["kept"]) == len(row["words"])
        return [(one["name"], one["said"], one["about"]) for one in row["words"]]

    argued(conn, settings)
    asked = told["asked"]
    old, kept = "盲盒的热度会很快退下去", "管理层做事踏实值得信任"
    assert pair((1, LATER_WORDS), (2, FEE_WORDS)) == [(old, LATER_WORDS, 1), (kept, FEE_WORDS, 2)]
    now("关店说明卖不动了", kept, "盲盒靠使用费赚钱")
    capsys.readouterr()
    assert pair((1, LATER_WORDS), (2, ANNUAL_WORDS)) == [
        ("关店说明卖不动了", LATER_WORDS, 1), (kept, FEE_WORDS, 2), ("盲盒靠使用费赚钱", ANNUAL_WORDS, 3)]
    assert "3 条论点配上 3 条（只问了新的 2 条）" in capsys.readouterr().out
    assert len(asked) == 2 and "看法 2：盲盒靠使用费赚钱\n" in asked[1] and kept not in asked[1]
    assert any("货不归我们" in line for line in beside_theses(conn, client))
    # 别的论点下面已经摆着的那一句，不再摆一遍。
    now("关店说明卖不动了", kept, "它自己不压货")
    assert pair((1, FEE_WORDS)) == [("关店说明卖不动了", LATER_WORDS, 1), (kept, FEE_WORDS, 2)]
    now(kept)
    assert pair((1, SLOGAN)) == [(kept, FEE_WORDS, 1)] and len(asked) == 3
    assert pair((1, SLOGAN), more=("--force",)) == [(kept, SLOGAN, 1)] and len(asked) == 4


def test_theses_the_company_never_mentions_are_asked_once(conn, settings, client, told, monkeypatch, capsys):
    argued(conn, settings)
    choosing(monkeypatch, told["asked"], *PICKED)
    assert in_their_words.main([]) == 0 and in_their_words.main([]) == 0
    assert "2 条论点配上 0 条" in capsys.readouterr().out and len(told["asked"]) == 2
    assert all(not line.startswith("公司说") for line in beside_theses(conn, client))
