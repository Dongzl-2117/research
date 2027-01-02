"""港股年报里的合并现金流量表：认行、认列、自己加一遍，存成一篇再读回来，补进历年业绩。公司和数字都是编的。"""

import pytest

from filing_samples import annual, chunks
from researchlib.filings import NotWanted, books, cash_book
from researchlib.filings.article import make_chunks, parse
from researchlib.filings.ledger import CAPEX, CASH, REVENUE
from researchlib.filings.pdf import Char, open_pdf, to_lines

EM = 10.0


def _chars(text: str, x: float, base: float, *, right: float | None = None) -> list[Char]:
    wide = [EM * (1.0 if ord(one) > 0x2E80 else 0.5) for one in text]
    x = x if right is None else right - sum(wide)
    out = []
    for one, width in zip(text, wide, strict=True):
        out.append(Char(one, x, x + width, base - 9, base + 2, base, 11, x + width / 2, EM))
        x += width
    return out


def _page(*rows: tuple, rights: tuple[float, ...] = (400, 500)) -> list:
    """一行是（左边的字, 各列的字…），左边的字打头空两格的往里缩。"""
    found = []
    for at, (label, *values) in enumerate(rows):
        base = 60 + 16 * at
        found += _chars(label.strip(), 50 + 10 * label.startswith("  "), base)
        for value, right in zip(values, rights, strict=False):
            found += _chars(value, 0, base, right=right) if value else []
    return to_lines(found, 1)


HEAD = (("合併現金流量表",), ("", "2025年", "2024年"), ("", "人民幣千元", "人民幣千元"))
OPERATING = (
    ("經營活動現金流量",), ("經營所得現金", "1,300", "1,100"), ("已付所得稅", "(100)", "(200)"),
    ("經營活動所得現金淨額", "1,200", "900"))
INVESTING = (
    ("投資活動現金流量",), ("購買物業、廠房及設備以及其他", ), ("  長期資產付款", "(300)", "(250)"),
    ("為在建工程支付的現金", "(1,000)", "–"), ("出售物業、廠房及設備所得款項", "1,050", "50"),
    ("投資活動所用現金淨額", "(250)", "(200)"))
FINANCING = (
    ("融資活動現金流量",), ("償還借款", "(1,400)", "(1,100)"), ("發行股份所得款項", "1,000", "1,000"),
    ("融資活動所用現金淨額", "(400)", "(100)"))
CHANGE = (
    ("現金及現金等價物增加淨額", "550", "600"), ("年初現金及現金等價物", "1,600", "1,000"),
    ("年末現金及現金等價物", "2,150", "1,600"))


def _book(*rows, before: str = ""):
    return cash_book._book([(128, _page(*rows))], before)


def _stored(book) -> list[dict]:
    """存成一篇、切成段以后的样子。"""
    body = cash_book.body(book, "https://example.org/a.pdf")
    return chunks(*((one.heading, one.text) for one in make_chunks(parse(body), chapters=True)))


def test_every_line_that_buys_equipment_is_counted_and_sales_are_not():
    book = _book(*HEAD, *OPERATING, *INVESTING, *FINANCING, *CHANGE)
    assert book.totals == {2025: (1.2e6, 1.3e6), 2024: (9e5, 2.5e5)} and book.currency == "CNY"
    assert "购买物业、厂房及设备以及其他长期资产付款" in [row.name for row in book.rows]


def test_a_statement_that_does_not_add_up_is_refused():
    wrong = tuple((name, *(value.replace("(400)", "(470)") for value in values)) for name, *values in FINANCING)
    book = _book(*HEAD, *OPERATING, *INVESTING, *wrong, *CHANGE)
    assert list(book.totals) == [2024]


def test_the_column_in_dollars_for_convenience_is_left_out():
    rights = (380, 460, 540)
    told = [(name, *values, values[0]) if values else (name,) for name, *values in (
        *OPERATING, *INVESTING, *FINANCING, *CHANGE)]
    lines = _page(
        ("合併現金流量表",), ("", "2024年", "2025年", "2025年"), ("", "人民幣千元", "人民幣千元", "美元千元"),
        *((name, *(one and (one[1], one[0], "77"))) if (one := rest[:2]) else (name,) for name, *rest in told),
        rights=rights)
    book = cash_book._book([(128, lines)])
    assert sorted(book.totals) == [2024, 2025] and book.totals[2025].cash == 1.2e6 and book.currency == "CNY"


def test_the_company_alone_and_the_summary_are_not_the_statement():
    full = "合併現金流量表 經營活動 投資活動 融資活動 " + "1,234 " * 30
    summary = "現金流量表摘要 經營活動 投資活動 融資活動 " + "1,234 " * 9
    assert cash_book.where(["目錄", summary, "附註", full, "母公司現金流量表" + full]) == [[4], [2]]


def test_it_reads_back_the_same_after_it_is_stored():
    book = _book(*HEAD, *OPERATING, *INVESTING, *FINANCING, *CHANGE)
    stored = _stored(book)
    told = cash_book.figures(stored)
    assert told["currency"] == "CNY" and told["years"]["2025"]["cash"][0] == 1.2e6
    assert told["years"]["2024"]["capex"][0] == 2.5e5
    assert "经营活动所得现金净额" in stored[told["years"]["2025"]["cash"][1]]["body"]
    assert "物业" in stored[told["years"]["2025"]["capex"][1]]["body"]


def _pdf(direction: str) -> bytes:
    """一页字「(1,234)」。"""
    said = b"BT /F1 12 Tf 72 700 Td (Paid \\(1,234\\)) Tj ET"
    parts = [
        b"<< /Type /Catalog /Pages 2 0 R /ViewerPreferences << /Direction /" + direction.encode() + b" >> >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R"
        b" /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(said), said),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, at = b"%PDF-1.7\n", []
    for number, part in enumerate(parts, 1):
        at.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, part)
    table = b"".join(b"%010d 00000 n \n" % one for one in at)
    return out + b"xref\n0 6\n0000000000 65535 f \n" + table + (
        b"trailer << /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % len(out))


@pytest.mark.parametrize("direction", ["L2R", "R2L"])
def test_brackets_read_as_printed_when_the_pages_turn_from_the_right(direction):
    document = open_pdf(_pdf(direction))
    try:
        assert "(1,234)" in document[0].get_textpage().get_text_range()
    finally:
        document.close()


def test_income_from_investing_among_the_adjustments_does_not_open_the_next_part():
    """「投资活动的其他收入」是算经营现金流时减掉的一项，后面还是经营活动。"""
    assert cash_book._moved("投资活动的其他收入", 0) == cash_book._moved("投资活动收益", 0) == 0
    assert cash_book._moved("投资活动所用现金流量", 0) == cash_book._moved("投资活动：", 0) == 1


def test_a_statement_that_names_no_currency_takes_the_one_the_report_is_shown_in():
    pages = ["深股通每日成交额（人民币十亿元）" * 9, "除另有注明外，综合财务报表以港元列示。"]
    assert cash_book._usual(pages) == "HKD" and cash_book._usual(pages[:1]) == ""


def test_a_report_without_the_statement_is_refused():
    with pytest.raises(NotWanted):
        cash_book.convert(_pdf("L2R"))


# ------------------------------------------------ 补进历年业绩


def _report(year: int = 2025, cash: tuple = ()):
    return annual(1, year, (90, 80), (9, 8), cash=cash)


def _yearly(cash=(12e8, 9e8), capex=(3e8, 2e8), currency: str = "CNY") -> list[dict]:
    years = {str(2025 - back): {"cash": [came, 1]} | ({} if spent is None else {"capex": [spent, 2]})
             for back, (came, spent) in enumerate(zip(cash, capex, strict=True))}
    return [{"id": 77, "title": "示例雨伞现金流量表（2025年）", "body": {"currency": currency, "years": years}}]


def test_what_the_announcement_left_out_comes_from_the_annual_report():
    one = books._with_cash(_report(), _yearly())
    cash, capex = one.cell(CASH, 12), one.cell(CAPEX, 12)
    assert (cash.value, cash.last, cash.article_id, cash.at) == (12e8, 9e8, 77, 1)
    assert (capex.value, capex.article_id, capex.title) == (3e8, 77, "示例雨伞现金流量表（2025年）")
    assert one.cell(REVENUE, 12).article_id == 1


def test_what_the_announcement_says_itself_stays():
    told = _report(cash=(12, 9))
    one = books._with_cash(told, _yearly())
    assert one.cell(CASH, 12).article_id == 1 and one.cell(CAPEX, 12).article_id == 77


@pytest.mark.parametrize("cash, yearly", [
    ((15, 9), _yearly()),  # 范围不一样：经营现金流对不上
    ((), _yearly(currency="USD"))])
def test_figures_that_do_not_agree_are_not_mixed(cash, yearly):
    told = _report(cash=cash)
    assert books._with_cash(told, yearly) == told


def test_a_year_is_not_borrowed_for_another():
    assert books._with_cash(_report(2023), _yearly()).cell(CASH, 12) is None


def test_the_statement_with_both_years_goes_before_the_newer_one_with_only_this_year():
    """2025 年年报的表写到 2023 年为止，2023 年的上一年要到 2024 年年报的表里拿，不然最早一年的同比和数都缺着。"""
    newest = {"id": 79, "title": "示例雨伞现金流量表（2025年）", "body": {"currency": "CNY", "years": {
        "2023": {CASH: [6e8, 0], CAPEX: [2e8, 0]}, "2024": {CASH: [7e8, 0], CAPEX: [2e8, 0]}}}}
    older = {"id": 78, "title": "示例雨伞现金流量表（2024年）", "body": {"currency": "CNY", "years": {
        "2022": {CASH: [5e8, 0], CAPEX: [1e8, 0]}, "2023": {CASH: [6e8, 0], CAPEX: [2e8, 0]}}}}
    one = books._with_cash(_report(2023), [newest, older])
    assert one.cell(CASH, 12).article_id == 78 and one.cell(CASH, 12, 1).value == 5e8
    assert books._with_cash(_report(2023), [newest]).cell(CASH, 12).article_id == 79
