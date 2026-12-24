"""逐字稿登在哪、讲的是哪个季度、起什么名字。网页和列表都是编的，样子照那几种建站平台的。"""

import json
from datetime import date

import pytest

from researchlib.filings import call_sites, series
from researchlib.filings.call_sites import listed, quarter_before, quarter_end
from researchlib.filings.notices import Company, ListingError
from researchlib.filings.papers import CALL, KINDS, TALK, find_calls, find_talks

TODAY = date(2026, 12, 24)
TOYS = Company("样本玩具", "us", "TOYS", "1", date(2024, 1, 1))
SHOES = Company("样本鞋业", "us", "SHOE", "2", date(2024, 1, 1), year_end=5)


@pytest.fixture(autouse=True)
def _sites(monkeypatch):
    monkeypatch.setattr(call_sites, "SITES", {
        "TOYS": (call_sites._events, "https://ir.example.org"),
        "SHOE": (call_sites._results_page, "https://ir.example.net"),
        "CHIP": (call_sites._reports, "https://ir.example.com")})


@pytest.mark.parametrize("year_end, fiscal, quarter, end", [
    (12, 2026, 3, date(2026, 9, 30)), (12, 2026, 4, date(2026, 12, 31)), (5, 2027, 2, date(2026, 11, 30)),
    (1, 2027, 3, date(2026, 10, 31)), (9, 2026, 1, date(2025, 12, 31)), (3, 2024, 4, date(2024, 3, 31))])
def test_the_last_day_of_a_fiscal_quarter(year_end, fiscal, quarter, end):
    assert quarter_end(year_end, fiscal, quarter) == end


@pytest.mark.parametrize("year_end, day, end", [
    (12, date(2026, 10, 28), date(2026, 9, 30)), (12, date(2026, 1, 20), date(2025, 12, 31)),
    (9, date(2026, 11, 13), date(2026, 9, 30)), (1, date(2026, 11, 17), date(2026, 10, 31)),
    (12, date(2026, 10, 5), date(2026, 6, 30))])  # 九月底才过五天，讲的不会是第三季度
def test_a_call_is_about_the_last_quarter_that_has_been_closed(year_end, day, end):
    assert quarter_before(year_end, day) == end


def _event(number: int, day: str, title: str, *files: tuple[str, str], body: str = "") -> dict:
    return {"EventId": number, "StartDate": f"{day} 17:00:00", "Title": title, "Body": body,
            "Attachments": [{"Title": name, "Url": f"https://cdn.example.org/{path}"} for name, path in files]}


def _feed(*rows: dict):
    return lambda url, form: json.dumps({"GetEventListResult": list(rows)}).encode()


def test_calls_and_talks_are_told_apart_on_the_event_list():
    """投资者日、股东大会、只有演示稿的不收；会后给卖方另开的一场不当成业绩电话会；早些的链接写在介绍里。"""
    feed = _feed(
        _event(9, "12/07/2026", "Example Bank Media Conference", ("Transcript", "talk.pdf")),
        _event(8, "10/28/2026", "Q3 2026 Earnings Call", ("Follow-up Call Transcript", "f.pdf"), ("Slides", "s.pdf"),
               ("Transcript", "q3.pdf")),
        _event(7, "09/10/2026", "2026 Investor Day", ("Transcript", "day.pdf")),
        _event(6, "06/02/2026", "Annual Meeting of Shareholders", ("Transcript", "agm.pdf")),
        _event(5, "05/12/2026", "Sample Securities Conference", ("Presentation", "deck.pdf")),
        _event(4, "04/29/2025", "First Quarter 2025 Earnings Call",
               body='&lt;a href="https://cdn.example.org/2025/q1-transcript.pdf"&gt;Transcript&lt;/a&gt;'),
        _event(3, "02/01/2024", "Q4 2023 Earnings Call", ("Transcript", "old.pdf")))
    calls, talks = find_calls(TOYS, feed, TODAY), find_talks(TOYS, feed, TODAY)
    assert [(one.title, one.external_id, one.url.rsplit("/", 1)[1]) for one in calls] == [
        ("样本玩具业绩电话会（2026年第三季度）", "TOYS:call:2026-09-30", "q3.pdf"),
        ("样本玩具业绩电话会（2025年第一季度）", "TOYS:call:2025-03-31", "q1-transcript.pdf")]
    assert [(one.title, one.external_id) for one in talks] == [("样本玩具管理层访谈（2026年12月7日）", "TOYS:talk:9")]
    assert calls[0].dated and calls[0].published_at.date() == date(2026, 10, 28)
    assert series(calls[0].title) == ("样本玩具", "业绩电话会") and series(talks[0].title) == ("样本玩具", "管理层访谈")


def test_a_results_page_says_the_quarter_but_not_the_day():
    page = """<h3>FY 2027</h3><a href="/files/skip.pdf">Report</a>
        <td>Q1 2027</td><a href="/files/Q1-transcript.pdf">Transcript</a><a href="/files/Q1-transcript-2.pdf">again</a>
        <td>FY 2026</td><a href="/files/FY26-transcript.pdf">Transcript</a>
        <td>Q3 2026</td><a href="/files/transcript.html">Transcript</a>"""
    calls = find_calls(SHOES, lambda url, form: page.encode(), TODAY)
    assert [(one.title, one.url) for one in calls] == [
        ("样本鞋业业绩电话会（2027财年第一季度，截至2026年8月）", "https://ir.example.net/files/Q1-transcript.pdf"),
        ("样本鞋业业绩电话会（2026财年第四季度，截至2026年5月）", "https://ir.example.net/files/FY26-transcript.pdf")]
    assert not calls[0].dated and calls[0].published_at.date() == date(2026, 9, 30)  # 先估着，照原件改
    with pytest.raises(ListingError):
        find_calls(SHOES, lambda url, form: b"<p>We moved.</p>", TODAY)


def test_a_report_list_without_dates():
    chips = Company("样本芯片", "us", "CHIP", "3", date(2024, 1, 1), year_end=1)
    rows = [{"ReportYear": 2027, "ReportSubType": "Third Quarter", "Documents": [
                {"DocumentTitle": "10-Q", "DocumentPath": "https://e.org/q.pdf"},
                {"DocumentTitle": "Transcript", "DocumentPath": "https://e.org/t.pdf"}]},
            {"ReportYear": 2026, "ReportSubType": "Annual Report", "Documents": [
                {"DocumentTitle": "Transcript", "DocumentPath": "https://e.org/a.pdf"}]}]
    answer = json.dumps({"GetFinancialReportListResult": rows}).encode()
    call, = find_calls(chips, lambda url, form: answer, TODAY)
    assert call.title == "样本芯片业绩电话会（2027财年第三季度，截至2026年10月）" and call.url == "https://e.org/t.pdf"


@pytest.mark.parametrize("answer", [b"<html>", b"[]", b'{"GetEventListResult": [{"EventId": 1}]}', b"{}"])
def test_a_list_that_looks_different_is_reported(answer):
    with pytest.raises(ListingError):
        listed(TOYS, lambda url, form: answer, TODAY)


def test_only_companies_that_post_transcripts_are_asked():
    other = Company("样本科技", "us", "OTHR", "4", date(2024, 1, 1))
    assert [name for name in (CALL, TALK) if KINDS[name].covers(TOYS)] == [CALL, TALK]
    assert not any(KINDS[name].covers(other) for name in (CALL, TALK))
