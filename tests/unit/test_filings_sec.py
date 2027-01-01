"""美国证监会的网页版财报：读表、认标题、挑章节、配中文。网页是编的（tests/sec_pages.py），不联网。"""

import re
from datetime import date

import pytest

import sec_pages
from researchlib.filings.article import make_chunks, parse
from researchlib.filings.convert import Result, convert_web, problem
from researchlib.filings.glossary import as_filed
from researchlib.filings.page import to_html
from researchlib.filings.pdf import Block
from researchlib.filings.sec_html import Period, agrees, is_figure, read
from researchlib.filings.sec_select import choose

URL = "https://www.sec.gov/Archives/edgar/data/1/000000000126000001/exmp-20260627.htm"


@pytest.fixture(scope="module")
def report() -> Result:
    return convert_web(sec_pages.quarter(), whole=False, url=URL)


@pytest.fixture(scope="module")
def release() -> Result:
    return convert_web(sec_pages.release(), whole=True, url=URL)


def _tables(html: str) -> list[list[list[str]]]:
    return [block.table.rows for block in read(f"<html><body>{html}</body></html>".encode()).filing.blocks
            if block.kind == "t"]


def _chunk(result: Result, heading: str):
    return next(chunk for chunk in make_chunks(parse(result.body_md)) if heading in chunk.heading)


# ---- 表 --------------------------------------------------------------------------------------


@pytest.mark.parametrize("text", ["$1,234", "(4.2)%", "(171)", "$(9)", "—", "$—", "1.85", "N/A", "42 %", "(3) pts"])
def test_figures(text):
    assert is_figure(text)


@pytest.mark.parametrize("text", ["Services", "Note 2", "10-K", "$", "%", ""])
def test_words_are_not_figures(text):
    assert not is_figure(text)


def test_a_figure_split_over_three_cells_is_put_back_together():
    rows = _tables(sec_pages.figures(["2026", "2025", "Change"], [
        ("Net income (loss)", "", "$(1,400)", "$1,250", "(212)%"), ("Other", "", "(17)", "—", "NM")]))[0]
    assert rows == [["", "2026", "2025", "Change"], ["Net income (loss)", "$(1,400)", "$1,250", "(212)%"],
                    ["Other", "(17)", "—", "NM"]]


def test_a_heading_over_two_columns_goes_into_both_names():
    page = read(sec_pages.quarter())
    income = next(block.table.rows for block in page.filing.blocks if block.kind == "t")
    assert income[0][1:] == ["Three Months Ended June 27, 2026", "Three Months Ended June 28, 2025",
                             "Nine Months Ended June 27, 2026", "Nine Months Ended June 28, 2025"]


def test_cells_spanning_rows_and_missing_end_tags():
    html = ("<table><tr><td rowspan=2>Phones<td>2026<td>4,900<tr><td>2025<td>4,400"
            "<tr><td>Services<td>2026<td>1,000</table>")
    assert _tables(html)[0] == [["Phones", "2026", "4,900"], ["", "2025", "4,400"], ["Services", "2026", "1,000"]]


def test_a_lone_dash_is_nothing_unless_it_has_no_column_of_its_own():
    # 粘到后面的数上，「没有」就成了「-120」，两年还会并成一列
    simple = ("<table><tr><td></td><td>2026</td><td>2025</td><td>Change</td></tr><tr><td>Interest</td><td>-</td>"
              "<td>120</td><td>*</td></tr><tr><td>Rent</td><td>45</td><td>90</td><td>(50)%</td></tr></table>")
    assert _tables(simple)[0][1:] == [["Interest", "-", "120", "*"], ["Rent", "45", "90", "(50)%"]]
    signs = ("<table><tr><td></td><td colspan=2>2026</td><td colspan=2>2025</td></tr>"
             "<tr><td>Currency effect</td><td>-</td><td>12</td><td>+</td><td>120</td></tr></table>")
    assert _tables(signs)[0] == [["", "2026", "2025"], ["Currency effect", "-12", "+120"]]


def test_years_with_a_note_mark_or_a_percent_column_are_still_names():
    html = ("<table><tr><td></td><td colspan=2>2026<sup>(1)</sup></td><td>%</td><td colspan=2>2025</td><td>%</td>"
            "</tr><tr><td>Europe</td><td>$</td><td>822</td><td>40%</td><td>$</td><td>797</td><td>42%</td></tr></table>")
    assert _tables(html)[0] == [["", "2026⁽¹⁾", "%", "2025", "%"], ["Europe", "$822", "40%", "$797", "42%"]]


def test_a_column_without_figures_does_not_lend_its_year_to_the_next_one():
    html = ("<table><tr><td></td><td>2026</td><td></td><td>2025</td></tr>"
            "<tr><td>Impairment</td><td></td><td></td><td>300</td></tr></table>")
    assert _tables(html)[0] == [["", "2026", "2025"], ["Impairment", "", "300"]]


def test_names_printed_again_halfway_start_a_new_table():
    rows = "<tr><td>Phones</td><td>{}</td><td>{}</td></tr><tr><td>Services</td><td>{}</td><td>{}</td></tr>"
    html = ("<table><tr><td></td><td colspan=2>Three Months Ended</td></tr>"
            "<tr><td></td><td>2026</td><td>2025</td></tr>"
            + rows.format(10, 9, 8, 7) + "<tr><td></td><td colspan=2>Nine Months Ended</td></tr>"
            + rows.format(30, 27, 24, 21) + "</table>")
    first, second = _tables(html)
    assert first[0] == ["", "Three Months Ended 2026", "Three Months Ended 2025"] and len(first) == 3
    assert second[0] == ["", "Nine Months Ended 2026", "Nine Months Ended 2025"]  # 年份没重印，照前一段的
    assert second[1:] == [["Phones", "30", "27"], ["Services", "24", "21"]]


def test_a_table_used_as_a_frame_is_read_through():
    inner = "<table><tr><td>Phones</td><td>10</td></tr><tr><td>Services</td><td>8</td></tr></table>"
    framed = read(f"<html><table><tr><td><p><b>Net Sales</b></p><p>Sales rose.</p>{inner}"
                  '<p style="page-break-after:always">Prices fell.</p><p>Costs rose.</p></td></tr></table></html>')
    assert [(block.kind, block.page, block.text or block.table.rows) for block in framed.filing.blocks] == [
        ("h", 1, "Net Sales"), ("p", 1, "Sales rose."), ("t", 1, [["Phones", "10"], ["Services", "8"]]),
        ("p", 1, "Prices fell."), ("p", 2, "Costs rose.")]
    small = "<table><tr><td>$</td><td>{}</td></tr></table>"
    assert _tables(f"<table><tr><td>Phones</td><td>{small.format(10)}</td><td>{small.format(9)}</td></tr></table>") == [
        [["Phones", "$10", "$9"]]]


def test_bold_and_size_written_in_one_line():
    page = read('<html><body><p style="font: bold 12pt Arial">Liquidity</p>'
                '<p style="font: 10pt/12pt Arial">Cash rose.</p>'
                '<p style="font: 10pt Arial"><font style="vertical-align: top">Cash rose again.</font></p>')
    assert [(block.kind, block.text) for block in page.filing.blocks] == [
        ("h", "Liquidity"), ("p", "Cash rose."), ("p", "Cash rose again.")]


def test_registration_lines_before_the_page_are_left_out(release):
    assert sec_pages.release().startswith(b"<DOCUMENT>")
    assert not re.search(r"EX-99|tm2", release.body_md)


def test_layout_tables_become_lines_and_contents_are_dropped():
    page = read(sec_pages.quarter())
    said = [block.text for block in page.filing.blocks if block.kind != "t"]
    assert "• Greater China net sales increased 5% year over year." in said
    assert not any("Controls and Procedures" in text for text in said)  # 只在目录里有


def test_rows_aligned_to_the_top_are_not_footnotes_but_raised_marks_are():
    said = " ".join(block.text for block in read(sec_pages.release()).filing.blocks if block.kind != "t")
    assert "Total revenues in the quarter were RMB118,021.4 million (US$¹16,621.0 million)" in said


def test_hidden_text_running_titles_and_page_numbers():
    page = read(sec_pages.quarter())
    said = " ".join(block.text if block.kind != "t" else str(block.table.rows) for block in page.filing.blocks)
    assert "987,654" not in said and "Form 10-Q" not in said
    # 页码按印在页脚上的算，封面和目录不占号。
    assert next(block.page for block in page.filing.blocks if block.text == "Note 2 – Revenue") == 3


# ---- 官方标签 --------------------------------------------------------------------------------


QUARTER = Period(date(2026, 3, 29), date(2026, 6, 27), True)
JANUARY = Period(date(2025, 2, 2), date(2026, 1, 31), True)


@pytest.mark.parametrize("head, period, expected", [
    ("Three Months Ended June 27, 2026", QUARTER, True), ("Three Months Ended June 28, 2025", QUARTER, False),
    ("Nine Months Ended June 27, 2026", QUARTER, False), ("June 27, 2026", QUARTER, True),
    ("Fiscal Year Ended January 31, 2026", JANUARY, True), ("Change", QUARTER, None), ("2026 vs. 2025", QUARTER, None),
    ("Quarter Ended March 28, 2026", QUARTER, False),
])
def test_column_names_against_the_official_periods(head, period, expected):
    assert agrees(head, period) is expected


def test_a_wrong_column_name_is_counted(report):
    assert report.dated == (12, 0) and problem(report) == ""
    assert convert_web(sec_pages.quarter(head="June 27,<br/>2024"), whole=False).dated == (12, 3)
    assert "不是标签上那一期" in problem(Result("字" * 2000 + "\n| --- |", 9, (), 1.0, (2000, 0, 0, 0), (2000, 90)))


# ---- 挑章节 ----------------------------------------------------------------------------------


def test_a_quarterly_report_keeps_the_business_and_the_figures(report):
    titles = re.findall(r"(?m)^#+ (.+)$", report.body_md)
    assert titles == [
        "Item 1. Financial Statements", "CONDENSED CONSOLIDATED STATEMENTS OF OPERATIONS (Unaudited)",
        "Note 2 – Revenue",
        "Item 2. Management’s Discussion and Analysis of Financial Condition and Results of Operations", "Gross Margin"]
    for gone in ("$42,042", "52- or 53-week", "requires judgment", "market risk", "tariffs", "UNITED STATES"):
        assert gone not in report.body_md
    assert (report.tally[1:], report.pages) == ((0, 0, 0), 7)


@pytest.mark.parametrize("told", [
    [("Glossary of Terms", "A night is a night."), ("Overview", "Bookings grew.")],  # 爱彼迎：先解释几个叫法再讲
    [("Overview", "Bookings grew."), ("Glossary of Terms", "A night is a night.")],  # 摩根大通：整章讲完才是词汇表
])
def test_words_explained_before_the_discussion_do_not_end_it(told):
    def head(text, level=2):
        return Block("h", 1, text, level)

    blocks = [Block("p", 1, "FORM 10-K"), *(head(f"Item {n}. {name}") for n, name in (
        (2, "Properties"), (3, "Legal Proceedings"), (4, "Mine Safety Disclosures"))),
        head("Item 7. Management’s Discussion and Analysis"),
        *(one for name, text in told for one in (head(name, 3), Block("p", 1, text))),
        *(head(f"Item {n}. Other Information") for n in (9, 10, 11))]
    assert [block.text for block in choose(blocks, whole=False).blocks if block.kind == "p"] == [
        "Bookings grew."]


def test_a_line_quoting_the_form_does_not_end_the_chapter():
    """丰田在 4.A 里引了一行「Item 4. A. 4. The important events …」，以前整章生意跟着没了。"""
    blocks = [Block("p", 1, "FORM 20-F"), *(Block("h", 1, text, 2) for text in (
        "Item 1. Identity of Directors", "Item 2. Offer Statistics", "Item 3. Key Information", "Item 4A. Unresolved",
        "Item 7. Major Shareholders", "ITEM 4. INFORMATION ON THE COMPANY", "Item 4. A.")),
        Block("h", 2, "4.B BUSINESS OVERVIEW", level=3), Block("p", 2, "It makes cars."),
        Block("h", 3, "Item 6. Directors", 2), Block("p", 3, "Ten of them.")]
    assert [block.text for block in choose(blocks, whole=False).blocks if block.kind == "p"] == ["It makes cars."]


def test_the_unit_moves_into_the_corner_of_the_table(report):
    assert "| In millions, except per-share amounts〔百万美元〕 | Three Months Ended June 27, 2026 |" in report.body_md
    assert "(In millions, except per-share amounts)" not in report.body_md


def test_a_release_keeps_everything_but_the_standing_text(release):
    titles = re.findall(r"(?m)^#+ (.+)$", release.body_md)
    assert titles == ["Third Quarter 2026 Highlights", "CONDENSED CONSOLIDATED STATEMENTS OF INCOME"]
    assert "Example Holdings Announces Third Quarter 2026 Unaudited Financial Results" in release.body_md
    for gone in ("Exhibit 99.1", "conference call", "multinational commerce group", "forward-looking"):
        assert gone not in release.body_md
    assert release.tally[1:] == (0, 0, 0) and problem(release) == ""


# ---- 列表里那一句 ----------------------------------------------------------------------------


def test_headline_from_official_tags(report):
    assert report.lead == (
        "截至2026年6月27日的三个月，收入 59.00 亿美元，同比增长 12.1%；净利润 14.00 亿美元，同比增长 12.0%。")


def test_headline_of_a_release_from_its_income_statement(release):
    """没有标签的新闻稿看利润表。人民币和折成美元的并排，取人民币。"""
    assert release.lead == (
        "截至2026年9月30日的三个月，收入 1,180.21 亿元，同比增长 9.0%；净利润 324.21 亿元，同比增长 10.7%。")


# ---- 切成段落 --------------------------------------------------------------------------------


def test_passages_say_what_and_when_in_chinese(report):
    income = _chunk(report, "利润表")
    assert income.heading == "财务报表 › 利润表"
    assert ("Total net sales〔净销售收入合计〕：2026年6月27日止三个月 5,900；2025年6月28日止三个月 5,263；"
            "2026年6月27日止九个月 18,800；2025年6月28日止九个月 16,600") in income.text
    assert "Diluted〔摊薄每股收益〕：" in income.text and "Products〔产品〕：" in income.text
    margin = _chunk(report, "管理层讨论与分析")
    assert margin.heading == "管理层讨论与分析 › Gross Margin〔毛利〕"
    assert "Gross margin percentage〔毛利率〕 increased" in margin.text
    assert "lower inventories〔存货〕 in the retail channel" in margin.text


def test_two_currencies_side_by_side(release):
    income = _chunk(release, "利润表").text
    assert "（Amounts in thousands of RMB and US$, except for per share data〔人民币千元〕）" in income
    assert ("Revenues〔收入〕：2025年9月30日止三个月 人民币 108,276,543；2026年9月30日止三个月 人民币 118,021,430；"
            "2026年9月30日止三个月 美元 16,621,002") in income


def test_the_official_words_are_all_still_there(report, release):
    """配的中文都在〔〕里，去掉就是原文。"""
    for result in (report, release):
        for chunk in make_chunks(parse(result.body_md)):
            for line in as_filed(chunk.text).split("\n"):
                if "：" not in line and not line.startswith(("（", "〔")):
                    assert line in result.body_md


# ---- 网页 ------------------------------------------------------------------------------------


def test_page_shows_the_official_words_with_chinese_in_small_print(report):
    html = to_html(parse(report.body_md))
    assert '<td>Total net sales <small class="filing-zh" lang="zh-CN">净销售收入合计</small></td>' in html
    assert re.search(r'<h3 id="s\d+">.*Gross Margin <small class="filing-zh" lang="zh-CN">毛利</small></h3>', html)
    assert 'per-share amounts <small class="filing-zh" lang="zh-CN">百万美元</small></th>' in html
    assert '<th class="over" colspan="2">Three Months Ended</th>' in html and '<td class="num">$4,900</td>' in html
    assert "Gross margin percentage increased" in html  # 正文不夹中文
    assert f'<a class="filing-page" href="{URL}#:~:text=Item%202.%20' in html
