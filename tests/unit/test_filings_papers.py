"""去披露易、巨潮查年报、招股书、公告和投资者关系记录表。公司是编的。"""

import io
import json
from dataclasses import replace
from datetime import date

import pypdfium2 as pdfium
import pytest

import sec_pages
from researchlib.filings import NotWanted, series
from researchlib.filings.convert import ConvertError
from researchlib.filings.notices import Company, ListingError
from researchlib.filings.papers import (
    ANNUAL,
    CASH,
    EIGHT_K,
    KINDS,
    PROSPECTUS,
    RELATIONS,
    UPDATE,
    find_annual,
    find_cash,
    find_eight_k,
    find_prospectus,
    find_relations,
    find_updates,
    run,
)

TODAY = date(2026, 12, 24)
HONG_KONG = Company("样本科技", "hk", "9999", "12345", date(2024, 1, 1))
SHENZHEN = Company("样本电池", "cn", "300999", "9900001", date(2024, 1, 1))
NEW_YORK = Company("Example", "us", "EXMP", "1", date(2026, 6, 1))


def _blank_pdf() -> bytes:
    document = pdfium.PdfDocument.new()
    document.new_page(595, 842)
    out = io.BytesIO()
    document.save(out)
    return out.getvalue()


def _hk(*rows):
    listed = [{"TITLE": title, "LONG_TEXT": category, "DATE_TIME": at, "FILE_LINK": link} for title, category, at, link
              in rows]
    return lambda url, form=None: json.dumps({"result": json.dumps(listed)}).encode()


YEARLY = "財務報表/環境、社會及管治資料 - [年報]"
OFFER = "上市文件 - [發售以供認購]"


def test_only_the_latest_annual_report_is_taken():
    listing = _hk(
        ("2024年報", YEARLY, "24/04/2025 17:01", "/a/2024_c.pdf"),
        ("2025可持續發展報告", YEARLY.replace("年報", "環境、社會及管治資料/報告"), "25/04/2026 17:30", "/a/e.pdf"),
        ("2025年報", YEARLY, "23/04/2026 17:01", "/a/2025_c.pdf"),
        ("2026中期報告", YEARLY.replace("年報", "中期/半年度報告"), "17/09/2026 17:01", "/a/half.pdf"))
    paper, = find_annual(HONG_KONG, listing, TODAY)
    assert (paper.title, paper.external_id) == ("样本科技年报（2025年）", "9999:annual:2025")
    assert paper.end == date(2025, 12, 31) and paper.url == "https://www1.hkexnews.hk/a/2025_c.pdf"
    assert series(paper.title) == ("样本科技", "年报")


@pytest.mark.parametrize("month, at, title, end", [
    (3, "25/06/2026 17:01", "样本科技年报（2026财年）", date(2026, 3, 31)),
    (9, "15/01/2026 17:01", "样本科技年报（2025财年）", date(2025, 9, 30)),
    (9, "20/12/2025 17:01", "样本科技年报（2025财年）", date(2025, 9, 30))])
def test_the_year_is_the_last_one_that_ended_before_it_came_out(month, at, title, end):
    paper, = find_annual(replace(HONG_KONG, year_end=month), _hk(("年報", YEARLY, at, "/a/r.pdf")), TODAY)
    assert (paper.title, paper.end) == (title, end)


def test_the_cash_flow_statement_is_taken_from_every_annual_report():
    """一年一份，同一年登了两回的用后登的。"""
    listing = _hk(
        ("2024年報", YEARLY, "24/04/2025 17:01", "/a/2024.pdf"),
        ("2025年報", YEARLY, "23/04/2026 17:01", "/a/2025.pdf"),
        ("2025年報（經修訂）", YEARLY, "30/04/2026 17:01", "/a/2025_again.pdf"),
        ("2026中期報告", YEARLY.replace("年報", "中期/半年度報告"), "17/09/2026 17:01", "/a/half.pdf"))
    newest, before = find_cash(HONG_KONG, listing, TODAY)
    assert (newest.title, newest.external_id) == ("样本科技现金流量表（2025年）", "9999:cash:2025")
    assert newest.url.endswith("/a/2025_again.pdf") and before.external_id == "9999:cash:2024"
    assert series(newest.title) == ("样本科技", "现金流量表")


def test_no_annual_report_yet_is_not_an_error():
    assert find_annual(HONG_KONG, _hk(("全球發售", OFFER, "03/08/2026 06:20", "/a/book.pdf")), TODAY) == []


def test_the_prospectus_is_picked_out_of_the_listing_documents():
    paper, = find_prospectus(HONG_KONG, _hk(
        ("A類普通股上市", OFFER, "29/06/2022 08:11", "/a/2022.pdf"),
        ("綠色申請表格", OFFER, "03/08/2021 06:31", "/a/green.pdf"),
        ("全球發售", OFFER, "03/08/2021 06:20", "/a/many.htm"),
        ("全球發售", OFFER, "03/08/2021 06:20", "/a/book_c.pdf"),
        ("公開發售發售證券", "上市文件 - [公開招股]", "09/01/2015 06:34", "/a/rights.pdf")), TODAY)
    assert (paper.title, paper.external_id) == ("样本科技招股书（2021年8月）", "9999:prospectus")
    assert paper.url == "https://www1.hkexnews.hk/a/book_c.pdf"


def test_a_listing_by_introduction_counts():
    paper, = find_prospectus(HONG_KONG, _hk(
        ("以介紹方式在香港聯合交易所有限公司主板上市", "上市文件 - [介紹]", "28/02/2022 07:57", "/a/intro.pdf")), TODAY)
    assert paper.title == "样本科技招股书（2022年2月）"


def test_no_prospectus_is_not_an_error():
    assert find_prospectus(HONG_KONG, _hk(), TODAY) == []


def test_announcements_are_named_after_the_day_and_what_happened():
    listing = _hk(
        ("自願公告 - 2026年第三季度最新業務狀況", "公告及通告 - [營運業績最新情況/業務發展最新情況]",
         "27/10/2026 16:30", "/a/269_c.pdf"),
        ("派發中期股息", "公告及通告 - [股息或分派]", "26/08/2026 16:30", "/a/100_c.pdf"),
        ("自願公告", "公告及通告 - [其他-雜項]", "09/02/2026 22:10", "/a/1221_c.pdf"))
    assert [(paper.external_id, paper.title) for paper in find_updates(HONG_KONG, listing, TODAY)] == [
        ("9999:update:269", "样本科技公告（2026年10月27日，2026年第三季度最新业务状况）"),
        ("9999:update:1221", "样本科技公告（2026年2月9日）")]
    assert series("样本科技公告（2026年2月9日）") == ("样本科技", "公告")


def test_a_new_way_of_writing_the_time_is_reported():
    with pytest.raises(ListingError):
        find_prospectus(HONG_KONG, _hk(("全球發售", OFFER, "2021-08-03", "/a/book.pdf")), TODAY)


def _cn(*rows):
    listed = [{"announcementTitle": title, "announcementId": number, "announcementTime": stamp, "adjunctUrl": link}
              for title, number, stamp, link in rows]
    return lambda url, form: json.dumps({"announcements": listed if form["pageNum"] == 1 else []}).encode()


AT = 1792497600000  # 2026-10-20 18:00（北京时间）


@pytest.mark.parametrize("title, said", [
    ("2026年10月20日投资者关系活动记录表", "样本电池投资者问答（2026年10月20日）"),
    ("300999样本电池投资者关系管理信息20261019", "样本电池投资者问答（2026年10月19日）"),
    ("2026年10月18日投资者关系活动记录表（二）", "样本电池投资者问答（2026年10月18日，第二份）"),
    ("2026年10月18日投资者关系活动记录表-3", "样本电池投资者问答（2026年10月18日，第三份）"),
    ("投资者关系活动记录表2026-012", "样本电池投资者问答（2026年10月20日）"),
    ("2027年10月20日投资者关系活动记录表", "样本电池投资者问答（2026年10月20日）")])
def test_records_are_named_after_the_day_they_talked(title, said):
    paper, = find_relations(SHENZHEN, _cn((title, "1225613436", AT, "finalpage/2026-10-20/1225613436.PDF")), TODAY)
    assert paper.title == said and series(said) == ("样本电池", "投资者问答")
    assert paper.external_id == "300999:relations:1225613436"
    assert paper.url == "https://static.cninfo.com.cn/finalpage/2026-10-20/1225613436.PDF"


def test_mainland_announcements_are_named_the_same_way():
    asked = []

    def listing(url, form):
        asked.append((form["tabName"], form["column"], form["seDate"]))
        titles = ("样本电池：关于收购样本储能部分股权的公告", "重大事项公告", "2026年第二次临时股东会决议公告")
        return _cn(*((title, f"122561350{n}", AT, f"a/{n}.PDF") for n, title in enumerate(titles)))(url, form)

    assert [(paper.external_id, paper.title) for paper in find_updates(SHENZHEN, listing, TODAY)] == [
        ("300999:update:1225613500", "样本电池公告（2026年10月20日，收购样本储能部分股权）"),
        ("300999:update:1225613501", "样本电池公告（2026年10月20日）")]
    assert asked == [("fulltext", "szse", "2025-01-01~2026-12-24")]


def test_slides_are_left_out():
    slides = _cn(("2026年10月20日投资者关系活动（业绩说明会）附件PPT", "1", AT, "a/1.PDF"))
    assert find_relations(SHENZHEN, slides, TODAY) == []


@pytest.mark.parametrize("company, kinds", [
    (HONG_KONG, [ANNUAL, CASH, PROSPECTUS, UPDATE]), (SHENZHEN, [UPDATE, RELATIONS]),
    (Company("样本酒业", "cn", "600999", "9900002", date(2024, 1, 1)), [UPDATE]),  # 沪市的问答不登在巨潮这一栏
    (NEW_YORK, [EIGHT_K])])
def test_each_company_is_asked_only_for_what_it_files(company, kinds):
    assert [kind.name for kind in KINDS.values() if kind.covers(company)] == kinds


def test_a_file_of_another_kind_is_told_from_a_broken_one():
    """在另一个进程里转，不是要的那一种照样认得出来：空白的一页不是招股书，坏文件是转换出错。"""
    with pytest.raises(NotWanted, match="业务"):
        run(KINDS[PROSPECTUS], _blank_pdf(), "https://example.org/a.pdf")
    with pytest.raises(ConvertError):
        run(KINDS[PROSPECTUS], b"%PDF-1.7 broken", "https://example.org/a.pdf")


def test_american_announcements_are_picked_from_the_directory():
    """业绩、更正版、不是网页的不要。日子是美国东部时间的：香港已经是第二天，公告里说的「今天」是前一天。"""
    rows = [
        sec_pages.filed("8-K", "2026-12-04", "2026-12-05", "exmp-8k.htm", number=9, items="5.02,9.01",
                        at="2026-12-05T01:30:00.000Z"),
        sec_pages.filed("8-K", "2026-11-20", "2026-11-20", "exmp-results.htm", number=8, items="2.02,9.01"),
        sec_pages.filed("8-K/A", "2026-11-19", "2026-11-19", "exmp-8ka.htm", number=7, items="5.02"),
        sec_pages.filed("10-Q", "2026-09-30", "2026-11-01", "exmp-10q.htm", number=6),
        sec_pages.filed("6-K", "2025-02-12", "2025-02-12", "exmp-6k.htm", number=5),
        sec_pages.filed("6-K", "2025-02-11", "2025-02-11", "exmp-6k.pdf", number=4),
        sec_pages.filed("8-K", "2024-12-20", "2024-12-20", "exmp-old.htm", number=3, items="1.01")]
    newest, older = find_eight_k(NEW_YORK, lambda _url, _form: sec_pages.directory(rows), TODAY)
    assert (newest.title, newest.external_id) == ("Example 公告（2026年12月4日）", "EXMP:8-k:000000000126000009")
    assert newest.official_title == "8-K 5.02,9.01" and series(newest.title) == ("Example", "公告")
    assert newest.url == f"{sec_pages.FOLDER}1/000000000126000009/exmp-8k.htm"
    assert (older.title, older.official_title) == ("Example 公告（2025年2月12日）", "6-K")


def test_an_american_announcement_is_fetched_with_its_exhibits():
    """新闻稿是附件 99.1：主文件里只写「见附件」。合同（附件 10）、图片不取。"""
    listing = sec_pages.directory([sec_pages.filed("8-K", "2026-12-04", "2026-12-04", "main.htm", items="8.01")])
    paper, = find_eight_k(NEW_YORK, lambda _url, _form: listing, TODAY)
    asked = []

    def get(url, _form):
        asked.append(url.rsplit("/", 1)[-1])
        if url.endswith("-index.htm"):
            return sec_pages.exhibits(
                ("main.htm", "8-K"), ("deal.htm", "EX-10.1"), ("news.htm", "EX-99.1"), ("photo.jpg", "EX-99.2"),
                ("letter.htm", "EX-99.3"))
        return f"<html>{asked[-1]}</html>".encode()

    payload = KINDS[EIGHT_K].gather(paper, get)
    assert asked == ["main.htm", "0000000001-26-000001-index.htm", "news.htm", "letter.htm"]
    assert payload == (b"<html>main.htm</html>\n<!--exhibit 99.1-->\n<html>news.htm</html>"
                       b"\n<!--exhibit 99.3-->\n<html>letter.htm</html>")
    with pytest.raises(ListingError):
        KINDS[EIGHT_K].gather(paper, lambda _url, _form: b"busy")
