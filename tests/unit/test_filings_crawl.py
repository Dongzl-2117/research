"""财报抓取里不碰库的部分：下载重试、要补哪些、什么时候算出错。入库在 tests/integration/test_filings.py。"""

import io
import urllib.error
from dataclasses import replace
from datetime import UTC, date, datetime

import pytest

from researchlib.filings import convert, crawl
from researchlib.filings.notices import Company, Notice

HK = Company("示例网络", "hk", "09001", "1234", date(2026, 1, 1))
CN = Company("示例酒业", "cn", "600001", "gssh0600001", date(2026, 1, 1))
BODY = "## 摘要\n\n" + "期内收入增长 10%。" * 200 + "\n\n|  | 2026年 |\n| --- | --- |\n| 收入 | 200 |\n"


def notice(company=HK, *, span: str = "Q", url: str = "https://example.invalid/a.pdf") -> Notice:
    return Notice(company, date(2026, 9, 30), span, "示例2026年第三季度业绩公告", "原标题",
                  datetime(2026, 11, 18, 8, 30, tzinfo=UTC), url)


class Response(io.BytesIO):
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
        return Response(answer)

    monkeypatch.setattr(crawl.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(crawl.time, "sleep", lambda seconds: log.append(seconds))
    return log


def _http_error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("https://example.invalid", code, "x", {}, None)


def test_a_busy_site_is_tried_again(monkeypatch):
    log = _answers(monkeypatch, _http_error(503), OSError("reset"), b"%PDF-1.7")
    assert crawl.http_get("https://example.invalid/a.pdf") == b"%PDF-1.7"
    assert [item for item in log if not hasattr(item, "full_url")] == [3, 10]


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
    (convert.Result("字" * 3000, 100, (), 1.0), "表"),
    (convert.Result(BODY, 100, (), 1.0, (1000, 66, 9)), ""),  # 柱状图上的数不收
    (convert.Result(BODY, 100, (), 1.0, (60, 18, 2)), ""),
    (convert.Result(BODY, 100, (), 1.0, (1000, 400, 0)), "没转出来"),
    (convert.Result(BODY, 100, (), 1.0, (1000, 0, 60)), "找不到"),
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
