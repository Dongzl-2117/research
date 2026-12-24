"""去披露易、巨潮查招股书和投资者关系记录表。公司是编的。"""

import io
import json
from datetime import date

import pypdfium2 as pdfium
import pytest

from researchlib.filings import NotWanted, series
from researchlib.filings.convert import ConvertError
from researchlib.filings.notices import Company, ListingError
from researchlib.filings.papers import KINDS, PROSPECTUS, RELATIONS, find_prospectus, find_relations, run

TODAY = date(2026, 12, 24)
HONG_KONG = Company("样本科技", "hk", "9999", "12345", date(2024, 1, 1))
SHENZHEN = Company("样本电池", "cn", "300999", "9900001", date(2024, 1, 1))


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


OFFER = "上市文件 - [發售以供認購]"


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


def test_slides_are_left_out():
    slides = _cn(("2026年10月20日投资者关系活动（业绩说明会）附件PPT", "1", AT, "a/1.PDF"))
    assert find_relations(SHENZHEN, slides, TODAY) == []


@pytest.mark.parametrize("company, kinds", [
    (HONG_KONG, [PROSPECTUS]), (SHENZHEN, [RELATIONS]),
    (Company("样本酒业", "cn", "600999", "9900002", date(2024, 1, 1)), []),  # 沪市的不登在巨潮这一栏
    (Company("Sample Inc", "us", "SMPL", "1", date(2024, 1, 1)), [])])
def test_each_company_is_asked_only_for_what_it_files(company, kinds):
    assert [kind.name for kind in KINDS.values() if kind.covers(company)] == kinds


def test_a_file_of_another_kind_is_told_from_a_broken_one():
    """在另一个进程里转，不是要的那一种照样认得出来：空白的一页不是招股书，坏文件是转换出错。"""
    with pytest.raises(NotWanted, match="业务"):
        run(KINDS[PROSPECTUS], _blank_pdf(), "https://example.org/a.pdf")
    with pytest.raises(ConvertError):
        run(KINDS[PROSPECTUS], b"%PDF-1.7 broken", "https://example.org/a.pdf")
