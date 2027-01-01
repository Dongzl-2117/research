"""财报抓取里不碰库的部分：下载重试、要补哪些、什么时候算出错。入库在 tests/integration/test_filings.py。"""

import http.client
import io
import urllib.error
from dataclasses import replace
from datetime import UTC, date, datetime

import pytest

import sec_pages
from researchlib.filings import convert, crawl
from researchlib.filings.notices import OPEN, Company, Notice

HK = Company("示例网络", "hk", "09001", "1234", date(2026, 1, 1))
CN = Company("示例酒业", "cn", "600001", "gssh0600001", date(2026, 1, 1))
US = Company("示例商城", "us", "EXAM", "2", date(2026, 1, 1), release="6k")
BODY = "## 摘要\n\n" + "期内收入增长 10%。" * 200 + "\n\n|  | 2026年 |\n| --- | --- |\n| 收入 | 200 |\n"


def notice(company=HK, *, span: str = "Q", url: str = "https://example.invalid/a.pdf") -> Notice:
    return Notice(company, date(2026, 9, 30), span, "示例2026年第三季度业绩公告", "原标题",
                  datetime(2026, 11, 18, 8, 30, tzinfo=UTC), url)


class Response(io.BytesIO):
    length = 0  # 还差多少字节没收到

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()


def _answers(monkeypatch, *answers) -> list:
    """urlopen 依次给出这几个结果，返回收到的请求和等过的秒数。"""
    log: list = []
    queue = list(answers)

    def urlopen(request, timeout):
        log.append(request)
        answer = queue.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return Response(answer) if isinstance(answer, bytes) else answer

    monkeypatch.setattr(crawl.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(crawl.time, "sleep", lambda seconds: log.append(seconds))
    return log


def _http_error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("https://example.invalid", code, "x", {}, None)


def test_a_busy_site_is_tried_again(monkeypatch):
    log = _answers(monkeypatch, _http_error(503), OSError("reset"), b"%PDF-1.7")
    assert crawl.http_get("https://example.invalid/a.pdf") == b"%PDF-1.7"
    assert [item for item in log if not hasattr(item, "full_url")] == [3, 10]


def _cut_off(head: bytes, body: bytes) -> http.client.HTTPResponse:
    """真的 HTTPResponse，对方发完这些就断线。"""
    class Wire:
        def makefile(self, _mode):
            return io.BytesIO(b"HTTP/1.1 200 OK\r\n" + head + b"\r\n\r\n" + body)

    response = http.client.HTTPResponse(Wire())
    response.begin()
    return response


CUT_OFF = [
    pytest.param(b"Transfer-Encoding: chunked", b"64\r\n%PDF-1.7", id="分块发的，读的时候报 IncompleteRead"),
    pytest.param(b"Content-Length: 1000", b"%PDF-1.7", id="报了长度的，读的时候不报错"),
]


@pytest.mark.parametrize(("head", "body"), CUT_OFF)
def test_a_download_that_breaks_off_is_tried_again(monkeypatch, head, body):
    log = _answers(monkeypatch, _cut_off(head, body), b"%PDF-1.7 whole")
    assert crawl.http_get("https://example.invalid/a.pdf") == b"%PDF-1.7 whole"
    assert [item for item in log if not hasattr(item, "full_url")] == [3]


@pytest.mark.parametrize(("head", "body"), CUT_OFF)
def test_a_download_that_keeps_breaking_off_fails_alone(monkeypatch, head, body):
    """报成 DownloadError，抓取那边记下这一份、接着做下一份；别的错会中断整批。"""
    log = _answers(monkeypatch, *(_cut_off(head, body) for _ in range(3)))
    with pytest.raises(crawl.DownloadError, match="中途断开"):
        crawl.http_get("https://example.invalid/a.pdf")
    assert [item for item in log if not hasattr(item, "full_url")] == [3, 10]


def test_a_whole_file_with_its_length_is_taken_at_once(monkeypatch):
    _answers(monkeypatch, _cut_off(b"Content-Length: 8", b"%PDF-1.7"))
    assert crawl.http_get("https://example.invalid/a.pdf") == b"%PDF-1.7"


def test_a_missing_file_is_not_tried_again(monkeypatch):
    log = _answers(monkeypatch, _http_error(404))
    with pytest.raises(crawl.DownloadError, match="404"):
        crawl.http_get("https://example.invalid/a.pdf")
    assert len(log) == 1


def test_a_file_that_is_too_big_is_refused(monkeypatch):
    monkeypatch.setattr(crawl, "MAX_BYTES", 10)
    _answers(monkeypatch, b"x" * 11)
    with pytest.raises(crawl.DownloadError):
        crawl.http_get("https://example.invalid/a.pdf")


def test_requests_do_not_say_who_is_asking(monkeypatch):
    log = _answers(monkeypatch, b"{}")
    crawl.http_get("https://example.invalid/list", {"stock": "600001"})
    agent = log[0].get_header("User-agent")
    assert "@" not in agent and "zldong" not in agent and "research" not in agent
    assert log[0].data == b"stock=600001"


def test_the_contact_address_is_given_only_to_the_sec(monkeypatch):
    """美国证监会要自动取件的报联系邮箱。别的网站一概不报，长得像它的地址也不报。"""
    log = _answers(monkeypatch, *[b"x"] * 5)
    for url in ("https://www.sec.gov/Archives/edgar/data/1/a.htm", "https://data.sec.gov/submissions/CIK1.json",
                "https://www1.hkexnews.hk/a.pdf", "https://www.sec.gov.example.invalid/a", "http://www.sec.gov/a"):
        crawl.http_get(url, contact="reader@example.invalid")
    assert ["reader@example.invalid" in request.get_header("User-agent") for request in log] == [
        True, True, False, False, False]


# ---- 下载、转换一份 --------------------------------------------------------------------------


@pytest.mark.parametrize("item, whole", [
    (notice(HK, span="FY"), True), (notice(CN, span="Q"), True),
    (notice(CN, span="FY"), False), (notice(CN, span="H1"), False),
])
def test_only_mainland_annual_and_half_year_reports_are_cut_down(item, whole):
    asked = {}

    def runner(payload, market, **options):
        asked.update(options, market=market)
        return convert.Result(BODY, 12, (), 1.0)

    done = crawl.fetch_one(item, lambda url, form: b"%PDF-1.7 ...", runner=runner)
    assert asked == {"whole": whole, "url": item.url, "market": item.company.market}
    assert (done.pages, done.version, len(done.sha256)) == (12, convert.VERSION, 64)


def test_an_error_page_is_not_taken_for_a_filing():
    with pytest.raises(crawl.DownloadError, match="PDF"):
        crawl.fetch_one(notice(), lambda url, form: b"<html>busy</html>", runner=lambda *a, **k: None)


# ---- 美股 ------------------------------------------------------------------------------------

FOLDER = "https://www.sec.gov/Archives/edgar/data/2/000000000126000007"
RELEASE = Notice(US, date(2026, 9, 30), "Q", "示例商城2026年第三季度业绩公告", "6-K",
                 datetime(2026, 11, 19, 12, 0, tzinfo=UTC), f"{FOLDER}/ex7_6k.htm")


def _sec(page: bytes, *rows: tuple[str, str]):
    """列附件的那一页，和上面列着的新闻稿。"""
    asked = []

    def get(url, form):
        asked.append(url.rsplit("/", 1)[-1])
        return sec_pages.exhibits(*(rows or (("ex7_ex99-1.htm", "EX-99.1"),))) if url.endswith("-index.htm") else page
    return get, asked


def _convert_here(payload, _market, *, whole, url):
    return convert.convert_web(payload, whole=whole, url=url)


def test_a_release_is_taken_from_the_exhibit():
    get, asked = _sec(sec_pages.release())
    item = crawl.fetch_one(RELEASE, get, runner=_convert_here)
    assert asked == ["0000000001-26-000007-index.htm", "ex7_ex99-1.htm"]
    assert item.notice.url == "https://www.sec.gov/Archives/edgar/data/1/x/ex7_ex99-1.htm"  # 「看官方原件」点开的
    assert item.listed == RELEASE.url and item.lead.startswith("截至2026年9月30日的三个月，收入 1,180.21 亿元")
    # 目录里写的是主文件的地址，认得出是同一份，不会天天重下。
    stored = {RELEASE.external_id: {"url": item.notice.url, "listed": item.listed, "converter": convert.VERSION}}
    assert crawl.wanted([RELEASE], stored, redo=True) == []


def _untitled(title: str) -> bytes:
    """换个标题，正文里也不写是哪一季。"""
    return sec_pages.release(title=title).replace(b"third quarter ended", b"period to").replace(
        b"Third Quarter 2026 Highlights", b"Highlights").replace(b"months ended", b"months to")


@pytest.mark.parametrize("title, says", [
    ("Example Holdings Announces Second Quarter 2026 Unaudited Financial Results", "2026-06-30"),
    ("Example Holdings Announces Results of Annual General Meeting", "不是业绩新闻稿"),
])
def test_a_release_about_something_else_is_refused(title, says):
    page = _untitled(title)
    with pytest.raises(crawl.DownloadError, match=says):
        crawl.fetch_one(RELEASE, _sec(page)[0], runner=_convert_here)


def test_a_6k_without_the_exhibit_is_read_itself():
    """Spotify 的季报写在主文件里，没有附件 99.1。"""
    get, asked = _sec(sec_pages.release(), ("ex7_6k.htm", "6-K"))
    item = crawl.fetch_one(RELEASE, get, runner=_convert_here)
    assert asked[1:] == ["ex7_6k.htm"] and item.notice == RELEASE and item.listed == RELEASE.url


def _newest(site: sec_pages.Abroad, **options):
    return crawl.newest_release(replace(US, release=OPEN), site.get, today=date(2026, 12, 23), runner=_convert_here,
                                **options)


def test_the_newest_quarter_is_looked_for_from_the_latest_6k_back():
    """目录上看不出哪份 6-K 是业绩：从最近的往前一份份打开，开头写着是哪一季业绩的就是。更早的用不着下。"""
    site = sec_pages.Abroad()
    site.file("2026-08-20", sec_pages.release(nth="second", ended="June 30"))
    third = site.file("2026-11-19", sec_pages.release())
    buyback = site.file("2026-12-10", _untitled("Example Holdings Announces Share Repurchase"))
    missing = site.file("2026-12-15", None)
    item = _newest(site)
    assert (item.notice.title, item.notice.external_id) == ("示例商城2026年第三季度业绩公告", "EXAM:2026-09-30:Q")
    assert item.notice.url.endswith(f"/ex{third}_ex99-1.htm") and item.listed.endswith(f"/ex{third}_6k.htm")
    assert site.opened == [missing, buyback, third]  # 一份只下一次


def test_nothing_newer_than_what_is_in_the_library():
    site = sec_pages.Abroad()
    site.file("2026-11-19", sec_pages.release())
    assert _newest(site, after=date(2026, 9, 30)) is None
    # 十二月里又发一份讲第二季度的（更正、中期报告的印刷版），离季末太久，不当成最近一季。
    late = sec_pages.Abroad()
    late.file("2026-12-10", sec_pages.release(nth="second", ended="June 30"))
    assert _newest(late) is None


def test_of_several_documents_about_a_quarter_the_results_are_taken():
    """同一两天里发的还有管理层报告、只宣布派息的：先要题目写着公布业绩的，里面没有报表再看表最多的。"""
    report = sec_pages.release(title="Example Holdings Inc. Management Report", more=20)
    site = sec_pages.Abroad()
    results = site.file("2026-11-18", sec_pages.release())
    whole = site.file("2026-11-19", report)
    assert _newest(site).notice.url.endswith(f"/ex{results}_ex99-1.htm")
    dividend = sec_pages.release(title="Example Holdings Announces Results of Dividend Election")
    site.pages[results] = dividend[:dividend.index(b"<table")] + b"</body></html>"
    assert _newest(site).notice.url.endswith(f"/ex{whole}_ex99-1.htm")
    # 没写「公布业绩」、表又少的（讲稿、演示稿）不要。
    site.pages[whole] = sec_pages.release(title="Example Holdings Inc. Prepared Remarks")
    assert _newest(site) is None


def test_a_whole_printed_report_is_too_long(monkeypatch):
    site = sec_pages.Abroad()
    site.file("2026-11-19", sec_pages.release())
    monkeypatch.setattr(crawl, "MOST_CHARS", 600)
    assert _newest(site) is None


def test_a_quarterly_report_must_be_a_web_page():
    report = replace(RELEASE, official_title="10-Q", url=f"{FOLDER}/exam-20260930.htm")
    with pytest.raises(crawl.DownloadError, match="网页"):
        crawl.fetch_one(report, lambda url, form: b"%PDF-1.7", runner=_convert_here)


def test_a_web_page_is_converted_in_a_separate_process_too():
    done = convert.run(sec_pages.quarter(), "us", whole=False, url=f"{FOLDER}/exam-20260627.htm")
    assert done.dated == (12, 0) and done.tally[1:] == (0, 0, 0) and "Net sales" in done.body_md


# ---- 先做哪些 --------------------------------------------------------------------------------


def test_what_is_missing_changed_or_old():
    one = notice()
    current = {one.external_id: {"url": one.url, "converter": convert.VERSION}}
    assert crawl.wanted([one], {}, redo=False) == [one]
    assert crawl.wanted([one], current, redo=False) == []
    assert crawl.wanted([one], current, redo=True) == []
    corrected = notice(url="https://example.invalid/b.pdf")
    assert crawl.wanted([corrected], current, redo=False) == [corrected]
    old = {one.external_id: {"url": one.url, "converter": convert.VERSION - 1}}
    assert crawl.wanted([one], old, redo=False) == []
    assert crawl.wanted([one], old, redo=True) == [one]


def test_new_filings_go_before_the_ones_to_convert_again():
    """转换程序改过以后要重转两百来份，一晚上不一定做得完：新财报不等它们。"""
    def on(day: date, company=HK) -> Notice:
        return replace(notice(company, url=f"https://example.invalid/{day}.pdf"), end=day,
                       published_at=datetime(day.year, day.month, day.day, 8, 30, tzinfo=UTC))

    older, newer = on(date(2025, 3, 31)), on(date(2026, 9, 30))
    missing, latest = on(date(2024, 3, 31), CN), on(date(2026, 6, 30), CN)
    stored = {one.external_id: {"url": one.url, "converter": convert.VERSION - 1} for one in (older, newer)}
    listed = [older, missing, newer, latest]
    assert crawl.wanted(listed, stored, redo=True) == [latest, missing, newer, older]
    assert crawl.wanted(listed, stored, redo=False) == [latest, missing]


# ---- 转出来的东西能不能要 --------------------------------------------------------------------


@pytest.mark.parametrize("result, says", [
    (convert.Result(BODY, 100, (), 1.0), ""),
    (convert.Result(BODY, 100, (1, 2, 3), 1.0), ""),
    (convert.Result(BODY, 100, tuple(range(30)), 1.0), "乱码"),
    (convert.Result("短", 100, (), 1.0), "扫描件"),
    (convert.Result("字" * 3000, 100, (), 1.0, (900, 0, 0, 0)), "表"),
    (convert.Result("字" * 3000, 6, (), 1.0, (120, 0, 0, 0)), ""),  # 自愿发的季度公告只有几段话
    (convert.Result(BODY, 100, (), 1.0, (1000, 30, 9, 160)), ""),  # 柱状图上的数不收，不算漏
    (convert.Result(BODY, 100, (), 1.0, (60, 18, 2, 20)), ""),
    (convert.Result(BODY, 100, (), 1.0, (1000, 80, 0, 0)), "没转出来"),
    (convert.Result(BODY, 100, (), 1.0, (1000, 0, 0, 500)), "当成图上的"),
    (convert.Result(BODY, 100, (), 1.0, (1000, 0, 60, 0)), "找不到"),
])
def test_scans_garbled_files_and_lost_figures_are_refused(result, says):
    found = convert.problem(result)
    assert (says in found) if says else found == ""


def test_a_broken_file_costs_only_itself():
    """坏文件在另一个进程里转，崩了、不是 PDF 都是一条报错，不影响抓取。"""
    with pytest.raises(convert.ConvertError, match="转换出错：.*Pdfium"):
        convert.run(b"%PDF-1.7 broken", "hk", whole=True)


# ---- 什么时候要人看 --------------------------------------------------------------------------


def test_one_bad_day_is_not_an_alarm():
    assert not crawl.Report(companies=38, failed=["甲 的公告列表查不到"], unlisted=1).needs_a_look
    assert crawl.Report(companies=38, failed=["甲"], stuck=["甲"], unlisted=1).needs_a_look
    assert crawl.Report(companies=38, unlisted=38).needs_a_look
    assert not crawl.Report().needs_a_look


def test_an_annual_report_told_in_an_exhibit_is_read_with_it():
    """IBM 的 10-K 第 7 项只有一句「见给股东的年报」，经营讨论、报表都在附件 13 里，附注编的是字母。"""
    line, figures = sec_pages.line, sec_pages.figures
    head, tail = b"<html><body>", b"</body></html>"
    elsewhere = "Refer to the 2026 Annual Report to Stockholders, which is incorporated herein by reference."
    item_7 = "Item 7. Management’s Discussion and Analysis of Financial Condition and Results of Operations:"
    main = head + "".join([
        line("Item 1. Business:", bold=True), line("The company sells tools to shops. " * 40),
        line(item_7, bold=True), line(elsewhere),
        line("Item 8. Financial Statements and Supplementary Data:", bold=True), line(elsewhere),
    ]).encode() + tail
    report = head + "".join([
        line("YEAR IN REVIEW", bold=True), line("Tools grew because shops bought more of them. " * 20),
        line("Consolidated Statements of Income", bold=True),
        figures(["2026", "2025"], [("Revenue", "", "$1,234", "$1,111"), ("Net income", "", "234", "211")]),
        line("NOTE A. SIGNIFICANT ACCOUNTING POLICIES", bold=True), line("Estimates are used in preparing these."),
        line("NOTE B. SEGMENTS", bold=True), line("The company has two segments."),
    ]).encode() + tail
    asked = []

    def get(url, _form):
        asked.append(url.rsplit("/", 1)[-1])
        if url.endswith("-index.htm"):
            return sec_pages.exhibits(("ex_ex99.htm", "EX-99.1"), ("ex_ex13.htm", "EX-13"))
        return report if "ex13" in url else main

    year = replace(RELEASE, span="FY", official_title="10-K", url=f"{FOLDER}/ex_10k.htm")
    body = crawl.fetch_one(year, get, runner=_convert_here).body_md
    assert asked == ["ex_10k.htm", "0000000001-26-000007-index.htm", "ex_ex13.htm"]
    assert "sells tools to shops" in body and "Tools grew because" in body and "1,234 |" in body
    assert "two segments" in body and "Estimates are used" not in body
    # 经营讨论就写在正文里的，不去翻附件。
    asked.clear()
    main = main.replace(elsewhere.encode(), b"Tools grew because shops bought more of them. " * 20)
    crawl.fetch_one(year, get, runner=_convert_here)
    assert asked == ["ex_10k.htm"]
