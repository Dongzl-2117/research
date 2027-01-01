"""美国证监会真原件里见过的各种排法，拿编的公司照样写一遍：印刷版面、页眉页脚、单位、列名、章节。不联网。"""

import re
from datetime import date

import pytest

import sec_pages
from researchlib.filings.article import make_chunks, parse
from researchlib.filings.convert import convert_web
from researchlib.filings.sec_html import Period, Seen, Tags, _Tag, read

BREAK = '<hr style="page-break-after:always">'
# 比页眉长：每页都有的短行会被当成页眉去掉
LONG = ("Net sales rose because customers visited stores more often and bought more on each trip than a year ago, "
        "while prices of most goods stayed where they were.")


def _p(text: str, style: str = "") -> str:
    return f'<p style="font-size:10pt;{style}">{text}</p>'


def _b(text: str, size: int = 10) -> str:
    return f'<p style="font-size:{size}pt;font-weight:700">{text}</p>'


def _table(*rows: tuple[str, ...]) -> str:
    return "<table>" + "".join(f"<tr>{''.join(f'<td>{cell}</td>' for cell in row)}</tr>" for row in rows) + "</table>"


def _blocks(*parts: str) -> list:
    return read(f"<html><body>{''.join(parts)}</body></html>").filing.blocks


def _said(*parts: str) -> list[str]:
    return [block.text for block in _blocks(*parts) if block.kind != "t"]


def _rows(*parts: str) -> list[list[list[str]]]:
    return [block.table.rows for block in _blocks(*parts) if block.kind == "t"]


def _titles(*parts: str, whole: bool = False) -> list[str]:
    body = convert_web(f"<html><body>{''.join(parts)}</body></html>".encode(), whole=whole).body_md
    return re.findall(r"(?m)^#+ (.+)$", body)


# ---- 一行行定死位置的印刷版面 ------------------------------------------------------------------


def _sheet(*lines: tuple[float, str, bool]) -> str:
    """一页：每行字各是一个定死位置的框。lines 里是 (离顶多远, 字, 粗不粗)。"""
    return ('<div style="position:relative;overflow:hidden;width:612pt;height:792pt">' + "".join(
        f'<div style="position:absolute;top:{top}pt;line-height:12pt;font-size:10pt;'
        f'font-weight:{700 if bold else 400}">{text}</div>' for top, text, bold in lines) + "</div>")


def test_lines_set_at_fixed_places_become_paragraphs():
    said = _blocks(_sheet((40, "Our strategy", True), (60, "We sell machines to chip makers and", False),
                          (72, "service them for decades.", False), (100, "Demand rose.", False),
                          (112, "•", False), (112, "First machine shipped", False)),
                   _sheet((40, "Next page.", False)))
    assert [(block.kind, block.page, block.text) for block in said] == [
        ("h", 1, "Our strategy"), ("p", 1, "We sell machines to chip makers and service them for decades."),
        ("p", 1, "Demand rose."), ("p", 1, "• First machine shipped"), ("p", 2, "Next page.")]


def test_company_and_statement_names_set_close_together_stay_apart():
    assert _said(_sheet((40, "EXAMPLE DEVICES INC.", True), (52, "Consolidated Statements of Income", True),
                        (64, "(In millions)", True))) == [
        "EXAMPLE DEVICES INC.", "Consolidated Statements of Income", "(In millions)"]


def test_boxes_that_flow_like_words_stay_on_one_line():
    inline = '<div style="display:inline">{}</div>'
    assert _said(f"<p>{inline.format('•')}{inline.format(' Cloud revenue increased 20%.')}</p>") == [
        "• Cloud revenue increased 20%."]
    assert _said(_p("——————————"), _p("ITEM 4.INFORMATION ON THE COMPANY")) == ["ITEM 4. INFORMATION ON THE COMPANY"]


# ---- 页眉页脚 --------------------------------------------------------------------------------


def test_the_unit_line_printed_on_every_page_is_not_a_running_title():
    page = _p("Example Holdings Inc.") + _b("CONSOLIDATED BALANCE SHEETS") + _p("(Amounts in thousands of RMB)")
    said = _said(*(f"{page}{_p(f'Cash was kept in {n} banks at the end of the year.')}{_p(str(n))}{BREAK}"
                   for n in range(1, 7)))
    assert said.count("(Amounts in thousands of RMB)") == 6
    assert "Example Holdings Inc." not in said and said.count("CONSOLIDATED BALANCE SHEETS") == 1


@pytest.mark.parametrize(("first", "second"), [
    ("The net gain is primarily from an upward adjustment in the price of our preferred stock in",
     "Example Labs and the reclassification of gains."),
    ("Revenue was $4 billion, down 4% from a year ago, driven by lower revenue in Commodities,",
     "Rates and Credit, largely offset by higher revenue in Equities."),
    ("Amortization was $268 million and $3,051 million for the two quarters ended May 3, 2026 and",
     "May 4, 2025, respectively."),
    ("Our sales are made through distributors, original equipment manufacturers, or",
     "ODMs, and system integrators which we partner with."),
    ("Cost of revenues rose with data center costs, depreciation and the cost of content", "acquisition for videos.")])
def test_a_sentence_that_runs_over_a_page_is_one_paragraph(first, second):
    assert _said(_p(LONG), _p(first), BREAK, _p(second), _p(LONG)) == [LONG, f"{first} {second}", LONG]


@pytest.mark.parametrize(("first", "second"), [
    ("Cost of revenues includes the cost of content, equipment, network capacity and energy; and", "Third-party fees."),
    ("Total operating income increased for the quarter compared with the same quarter of last year",
     "Operating expenses are as follows"),
    ("We expect the investment to change our results in the quarters ahead, and in", "• Services and other")])
def test_what_starts_anew_on_the_next_page_stays_apart(first, second):
    assert _said(_p(LONG), _p(first), BREAK, _p(second), _p(LONG)) == [LONG, first, second, LONG]


def test_running_titles_of_one_part_go_and_sub_headings_stay():
    """「附注（续）」只印在附注那一截；每个分部都有的小标题「Operating margin」碰巧也常在页头。"""
    pages = [f"{_p(f'{LONG} Part {n}.')}{BREAK}" for n in range(60)]
    notes = [f"{_p('Notes to the accounts (continued)')}{_b('Operating margin')}{_p(f'{LONG} Note {n}.')}"
             f"{_b('Operating margin')}{_p(f'It rose by {n} points in the year.')}{BREAK}" for n in range(8)]
    said = _said(*pages, *notes)
    assert "Notes to the accounts (continued)" not in said and said.count("Operating margin") == 16


def test_a_footer_set_as_a_small_table_goes_when_it_ends_in_the_page_number():
    names = ("Our Strategy", "Our Business", "Our People")
    body = "".join(f"{_p(LONG)}{_table((name, str(n)))}{BREAK}" for n, name in enumerate(names, 1))
    assert _rows(body) == [] and len(_said(body)) == 3


# ---- 单位 ------------------------------------------------------------------------------------


def test_the_unit_printed_over_the_columns_belongs_to_the_whole_table():
    rows = _rows("<table><tr><td></td><td colspan=2>(in millions, except percentages)</td></tr>"
                 "<tr><td></td><td>2026</td><td>2025</td></tr><tr><td>Net sales</td><td>5,900</td><td>5,263</td></tr>"
                 "</table>")
    assert rows == [[["(in millions, except percentages)", "2026", "2025"], ["Net sales", "5,900", "5,263"]]]


def test_units_printed_column_by_column_stay_with_their_columns():
    rows = _rows("<table><tr><td></td><td colspan=2>2026</td></tr>"
                 "<tr><td></td><td>in units</td><td>in € millions</td></tr>"
                 "<tr><td>EUV systems</td><td>12</td><td>2,310</td></tr></table>")
    assert rows == [[["", "2026 in units", "2026 in € millions"], ["EUV systems", "12", "2,310"]]]


def test_a_table_without_a_unit_takes_it_from_the_same_figures_tagged_elsewhere():
    tagged = sec_pages.figures(["2026", "2025"], [("Total net sales", "Revenues", "5,900", "5,263")],
                               periods=("q26", "q25"))
    plain = _table(("", "2026", "2025"), ("Net sales in stores and online", "5,900", "5,263"))
    stores = _table(("", "2026"), ("Stores", "914"))
    page = f"<html><body>{sec_pages._labels()}{tagged}{_p(LONG)}{plain}{_p(LONG)}{stores}"
    units = [block.table.unit for block in read(page).filing.blocks if block.kind == "t"]
    assert units == ["百万美元", "百万美元", ""]  # 门店数没有别处的数作证，不猜


# ---- 列名 ------------------------------------------------------------------------------------


def test_a_footnote_mark_in_the_first_corner_is_not_part_of_the_caption():
    table = _table(("Plant(1)", "2026", "2025"), ("Riverside", "1,900", "1,700"))
    body = convert_web(f"<html><body>{_b('Results')}{_p(LONG)}{table}</body></html>".encode(), whole=True).body_md
    assert "| Plant | 2026 | 2025 |" in body


def test_a_loss_in_brackets_is_part_of_the_caption():
    table = _table(("NET INCOME (LOSS) (In millions)", "2026", "2025"), ("Stores", "$1,900", "$1,700"))
    body = convert_web(f"<html><body>{_b('Results')}{_p(LONG)}{table}</body></html>".encode(), whole=True).body_md
    assert "| NET INCOME (LOSS); In millions〔百万美元〕 | 2026 | 2025 |" in body


def test_names_printed_once_serve_the_table_right_below():
    margin = _table(("", "2026", "2025"), ("Products", "$4,900", "$4,400"))
    percent = _table(("Gross margin percentage:", "", ""), ("Products", "36.8%", "37.2%"))
    assert _rows(margin, percent)[1] == [["", "2026", "2025"], ["Gross margin percentage:", "", ""],
                                         ["Products", "36.8%", "37.2%"]]
    assert _rows(margin, _p(LONG), percent)[1][0] != ["", "2026", "2025"]  # 隔着一段话的不算


def test_a_first_year_reaching_over_the_row_names_still_names_its_column():
    """麦当劳：头一个年份那一格往左伸进了项目名那一列。"""
    table = ("<table><tr><td colspan='3'>In millions, except per share data</td>"
             "<td colspan='6'>Years ended December 31, 2026</td><td colspan='3'>2025</td></tr>"
             "<tr><td colspan='6'>Total revenues</td><td colspan='3'>26,885</td>"
             "<td colspan='3'>25,920</td></tr></table>")
    assert _rows(table)[0][0] == ["In millions, except per share data", "Years ended December 31, 2026", "2025"]


def _apart(first: str, second: str) -> list:
    """列名单独做成一张小表，紧挨着放在数的上面。"""
    contexts = "".join(
        f'<xbrli:context id="{name}"><xbrli:period><xbrli:startDate>{start}</xbrli:startDate><xbrli:endDate>{end}'
        "</xbrli:endDate></xbrli:period></xbrli:context>"
        for name, start, end in (("y1", "2025-04-01", "2026-03-31"), ("y0", "2024-04-01", "2025-03-31")))
    heads = _table(("", "Yen in millions", ""), ("Notes", first, second))
    body = _table(*((name, "27", *(
        f'<ix:nonFraction name="us-gaap:{tag}" contextRef="{at}" unitRef="usd" scale="6">{value}</ix:nonFraction>'
        for at, value in zip(("y1", "y0"), values, strict=True))) for name, tag, *values in (
            ("Net sales", "Revenues", "5,900", "5,263"), ("Net income", "NetIncomeLoss", "1,400", "1,250"))))
    return _rows(f'<div style="display:none"><ix:header><ix:resources>{contexts}<xbrli:unit id="usd"><xbrli:measure>'
                 "iso4217:USD</xbrli:measure></xbrli:unit></ix:resources></ix:header></div>", heads, body)


def test_names_set_in_a_table_of_their_own_are_joined_when_the_tags_agree():
    """丰田的利润表。"""
    this, last = "For the year ended March 31, 2026", "For the year ended March 31, 2025"
    joined = _apart(this, last)
    assert len(joined) == 1 and joined[0][:2] == [
        ["Yen in millions", "Notes", this, last], ["Net sales", "27", "5,900", "5,263"]]
    assert len(_apart(last, this)) == 2  # 标签说的是另一年：不接


def test_a_first_row_without_figures_names_the_columns():
    rows = _blocks(_table(("Per Share", "Amount", "Payment Date"), ("$0.75", "$1.3 billion", "July 22, 2026"),
                          ("$0.50", "$0.9 billion", "January 15, 2026")))[0].table
    assert rows.header_rows == 1 and rows.rows[0] == ["Per Share", "Amount", "Payment Date"]


def test_hidden_cells_do_not_push_the_names_aside():
    hidden = '<td style="display:none"></td>'
    page = ("<table><tr><td></td><td colspan='2'>Three Months Ended</td></tr>"
            f"<tr><td></td>{hidden}<td>June 27, 2026</td>{hidden}<td>June 28, 2025</td></tr>"
            "<tr><td>Net sales</td><td>$4,900</td><td>$4,400</td></tr></table>")
    names = _blocks(page)[0].table.rows[0]
    assert names == ["", "Three Months Ended June 27, 2026", "Three Months Ended June 28, 2025"]


def _seen(head: str, start: str, end: str, row: str = "Shares repurchased") -> bool | None:
    tags = Tags()
    tags.periods = {"one": Period(date.fromisoformat(start) if start else None, date.fromisoformat(end), True),
                    "year": Period(date(2025, 7, 1), date(2026, 6, 30), True)}
    tags.year_end = 6
    one = Seen(head, row, _Tag("us-gaap:Example", "one", "usd", 6, False), "1,234")
    tags.seen = [one, *[one._replace(tag=one.tag._replace(context="year"))] * 2]
    return tags.agrees(one)


@pytest.mark.parametrize("head, start, end, row, expected", [
    ("Year Ended June 30, 2026", "2025-07-01", "2025-09-30", "First Quarter", True),
    ("Year Ended June 30, 2025", "2025-07-01", "2025-09-30", "First Quarter", False),
    # 哪一年、第几季都写在列名上
    ("Year Ended June 30, 2026 (1) First Quarter", "2025-07-01", "2025-09-30", "Net sales", True),
    ("Year Ended June 30, 2026 (1) Third Quarter", "2026-01-01", "2026-03-31", "Net sales", True),
    ("Year Ended June 30, 2026 (1) Second Quarter", "2025-07-01", "2025-09-30", "Net sales", False),
    ("Year Ended June 30, 2025 (1) First Quarter", "2025-07-01", "2025-09-30", "Net sales", False),
    ("Total Cost", "2025-07-01", "2025-09-30", "First quarter of 2026", None),
    ("2022 Plan", "2025-07-01", "2026-06-30", "Stock price", None),
    ("2021 RSAs Number of Shares", "2025-07-01", "2026-06-30", "Vested", None),
    ("Resolution Date May 9, 2023", "2025-07-01", "2025-09-30", "Cash dividends", None),
    ("June 30, 2026", "", "2025-06-30", "Cash", False),
    ("June 30, 2026", "", "2025-06-30", "Balance at beginning of year", True),  # 期初余额印在这一期的列里
    ("Year Ended June 30, 2026", "", "2025-06-30", "At July 1", True),
    ("June 30, 2026", "", "2025-06-30", "At May 1", False),
    # 权益变动表：列名说的是一整年，里面一季一季往下写
    ("Year Ended June 30, 2026 Retained Earnings", "2026-04-01", "2026-06-30", "Net income", True),
    ("Year Ended June 30, 2026 Net Sales", "2026-04-01", "2026-06-30", "Net income", False),
])
def test_what_a_column_name_says_about_the_period(head, start, end, row, expected):
    assert _seen(head, start, end, row) is expected


def test_the_first_nine_months_stacked_under_the_quarter():
    """一张表上下两截：上面是这一季，下面是前九个月，各印各的列名。"""
    rows = _rows(_table(("", "Third Quarter 2026", "Third Quarter 2025"), ("Net sales", "5,900", "5,263"),
                        ("", "First Nine Months 2026", "First Nine Months 2025"), ("Net sales", "18,800", "16,600")))
    assert [table[0][1:] for table in rows] == [["Third Quarter 2026", "Third Quarter 2025"],
                                                ["First Nine Months 2026", "First Nine Months 2025"]]


def _year_page(focus: str, *heads: str) -> bytes:
    """2026 年 1 月 31 日结束的一年。focus：文件自己填的财年；heads：列名。"""
    spans = (("y1", "2025-02-02", "2026-01-31"), ("y0", "2024-02-04", "2025-02-01"))
    contexts = "".join(
        f'<xbrli:context id="{name}"><xbrli:period><xbrli:startDate>{start}</xbrli:startDate><xbrli:endDate>{end}'
        "</xbrli:endDate></xbrli:period></xbrli:context>" for name, start, end in spans)
    said = ('<ix:nonNumeric name="dei:CurrentFiscalYearEndDate" contextRef="y1">--01-31</ix:nonNumeric>'
            f'<ix:nonNumeric name="dei:DocumentFiscalYearFocus" contextRef="y1">{focus}</ix:nonNumeric>')
    table = sec_pages.figures(list(heads), [("Net sales", "Revenues", "5,900", "5,263"),
                                            ("Net income", "NetIncomeLoss", "1,400", "1,250")], periods=("y1", "y0"))
    return (f'<html><body><div style="display:none"><ix:header><ix:hidden>{said}</ix:hidden><ix:resources>{contexts}'
            '<xbrli:unit id="usd"><xbrli:measure>iso4217:USD</xbrli:measure></xbrli:unit></ix:resources></ix:header>'
            f"</div>{_b('Results')}{_p(LONG)}{table}</body></html>").encode()


@pytest.mark.parametrize("focus, heads, called", [
    ("2025", ("2025", "2024"), 2025),  # 按开始那年叫（塔吉特）
    ("2026", ("2026", "2025"), 2026),  # 按结束那年叫（沃尔玛）
    ("2025", ("2026", "2025"), 2026),  # 自己填的那一格错了（赛富时），照列名
])
def test_the_fiscal_year_is_what_the_company_calls_it(focus, heads, called):
    result = convert_web(_year_page(focus, *heads), whole=True)
    assert (result.fiscal, result.dated[1]) == (called, 0)


def test_the_period_reported_is_the_one_on_the_cover():
    """丰田 2025 年 3 月那份，标着上一年的数比这一年的多，不能按多的算。"""
    older = _b("Balances") + sec_pages.figures(["2025"], [("Net sales", "Revenues", "5,263")] * 3, periods=("y0",))
    page = _year_page("2026", "2026", "2025").replace(b"</body>", older.encode() + b"</body>")
    cover = b'<ix:nonNumeric name="dei:DocumentPeriodEndDate" contextRef="y1">January 31, 2026</ix:nonNumeric>'
    assert convert_web(page, whole=True).fiscal == 2025
    assert convert_web(page.replace(b"<ix:hidden>", b"<ix:hidden>" + cover), whole=True).fiscal == 2026


# ---- 标题和章节 ------------------------------------------------------------------------------


def test_a_statement_named_in_one_paragraph_with_the_company_is_a_title():
    books = _table(("", "2026", "2025"), ("Net sales", "$4,900", "$4,400"))
    name = "EXAMPLE DEVICES INC.<br>CONDENSED CONSOLIDATED STATEMENTS OF INCOME/ (LOSS)<br>(In millions)"
    assert _titles(_p(LONG), _p(name), books) == ["CONDENSED CONSOLIDATED STATEMENTS OF INCOME/ (LOSS)"]
    told = "See the notes to the<br>condensed consolidated statements of<br>income for more."
    assert _said(_p(told)) == ["See the notes to the condensed consolidated statements of income for more."]


def test_headings_only_a_little_larger_than_the_text():
    big = '<p style="font-size:14pt">{}</p>'
    kinds = [(block.kind, block.text) for block in _blocks(
        big.format("Overview and Our Strategy"), *[_p(LONG)] * 12, big.format("Our Business"), *[_p(LONG)] * 12)]
    assert [text for kind, text in kinds if kind == "h"] == ["Overview and Our Strategy", "Our Business"]


NOTES = (_b("Item 1. Financial Statements", 12), _b("CONSOLIDATED STATEMENTS OF INCOME"),
         _table(("(In millions)", "2026", "2025"), ("Net sales", "5,900", "5,263"), ("Net income", "1,400", "1,250")),
         _b("Notes to Consolidated Financial Statements"), _b("Note 1 — Accounting Policies"), _p(LONG))
MDA = (_b("Item 2. Management’s Discussion and Analysis of Financial Condition and Results of Operations", 12),
       _b("Results of Operations"), _p(LONG))
END = (_b("Item 3. Quantitative and Qualitative Disclosures About Market Risk", 12), _p(LONG),
       _b("Item 4. Controls and Procedures", 12), _p(LONG), _b("PART II — OTHER INFORMATION", 12),
       _b("Item 1. Legal Proceedings", 12), _p(LONG))


def _outline(*parts: str) -> list[str]:
    body = convert_web(f"<html><body>{''.join(parts)}</body></html>".encode(), whole=False).body_md
    return re.findall(r"(?m)^#+ .+$", body)


def test_headings_are_written_by_what_contains_what():
    """标题有十几种印法，正文只有 6 级：照谁套着谁写。一样大的，全大写的管着加粗的，加粗的管着斜体的。"""
    caps, slanted = '<p style="font-size:10pt">{}</p>', '<p style="font-size:10pt;font-style:italic">{}</p>'
    report = _b("Report of Independent Registered Public Accounting Firm"), _p(LONG)
    parts = (NOTES[0], *report, *NOTES[1:], MDA[0], caps.format("OPERATING EXPENSES"),
             _b("Research and Development"), _p(LONG), slanted.format("Chips"), _p(LONG), _b("Marketing"), _p(LONG),
             caps.format("LIQUIDITY"), _p(LONG), _b("BNSF"), _p(LONG), *END)
    assert _outline(*parts) == [
        "## Item 1. Financial Statements", "### CONSOLIDATED STATEMENTS OF INCOME",
        f"## {re.sub('<[^>]+>', '', MDA[0])}", "### OPERATING EXPENSES", "#### Research and Development", "##### Chips",
        "#### Marketing", "### LIQUIDITY", "#### BNSF"]


def test_a_bank_that_never_prints_the_name_of_the_chapter():
    """没有一个标题写着「管理层讨论」；「Consolidated balance sheets analysis」是里面的一节，不是资产负债表。"""
    caps = '<p style="font-size:12pt">{}</p>'
    parts = (_b("PART I", 12), caps.format("INTRODUCTION"), _p(LONG),
             caps.format("BALANCE SHEETS ANALYSIS"), _b("Consolidated balance sheets analysis"), _p(LONG),
             caps.format("COMMERCIAL BANK"), _p(LONG), _b("Quarterly results"), _p(LONG))
    body = convert_web(f"<html><body>{''.join(parts)}</body></html>".encode(), whole=False).body_md
    headings = [chunk.heading for chunk in make_chunks(parse(body))]
    assert "COMMERCIAL BANK › Quarterly results" in headings
    assert "BALANCE SHEETS ANALYSIS › Consolidated balance sheets analysis" in headings


def test_notes_numbered_without_a_space():
    titles = _titles(*NOTES, _b("5.Inventories"), _p(LONG), _b("8.Derivative Instruments"), _p(LONG), *MDA, *END)
    assert "5.Inventories" in titles and "8.Derivative Instruments" not in titles


def test_a_heading_inside_a_note_does_not_end_the_notes():
    """附注里的「Legal Proceedings」和第二部分那一章同名，后面几条附注照样收。"""
    titles = _titles(*NOTES, _b("Note 7 — Commitments and Contingencies"), _p(LONG), _b("Legal Proceedings"), _p(LONG),
                     _b("Note 8 — Segment Information"), _table(("", "2026"), ("Stores", "5,900")), *MDA, *END)
    assert "Note 8 — Segment Information" in titles and "Results of Operations" in titles
    assert not {"Legal Proceedings", "Item 1. Legal Proceedings"} & set(titles)


def test_a_chapter_title_followed_by_a_sentence_about_units():
    said = ("Item 2—Management’s Discussion and Analysis of Financial Condition and Results of Operations (amounts in "
            "millions, except per share, share, percentages and warehouse count data)")
    assert said in _titles(*NOTES, _b(said), _b("Overview"), _p(LONG), *END)


def test_the_only_income_statement_is_kept_whatever_it_is_called():
    loss = _b("CONSOLIDATED STATEMENTS OF COMPREHENSIVE LOSS")
    table = _table(("(In thousands)", "2026", "2025"), ("Revenues", "5,900", "5,263"), ("Net loss", "(1,400)", "(12)"))
    plain = (_b("Item 18. Financial Statements", 12), _b("CONSOLIDATED BALANCE SHEETS"), table)
    assert "CONSOLIDATED STATEMENTS OF COMPREHENSIVE LOSS" in _titles(*plain, loss, table)
    both = _titles(*plain, _b("CONSOLIDATED STATEMENTS OF OPERATIONS"), table, loss, table)
    assert "CONSOLIDATED STATEMENTS OF OPERATIONS" in both
    assert "CONSOLIDATED STATEMENTS OF COMPREHENSIVE LOSS" not in both


def test_a_half_table_without_row_names_is_left_out():
    half = _table(("(Table continued from previous page)", "2025", "2024"), ("$1,856", "$12,450", "$8,114"),
                  ("2,022", "13,001", "9,020"))
    body = convert_web(f"<html><body>{''.join((*NOTES, _b('Note 8 — Loans'), _p(LONG), half, *MDA, *END))}".encode(),
                       whole=False).body_md
    assert "5,900" in body and "12,450" not in body


# ---- 列表里那一句 ----------------------------------------------------------------------------


def _release(*tables: str) -> str:
    page = (_b("Example Devices reports €9.7 billion total net sales in Q4 2025", 14), _p(LONG), *tables, _p(LONG))
    return convert_web(f"<html><body>{''.join(page)}</body></html>".encode(), whole=True).lead


def test_the_fourth_quarter_release_tells_the_quarter():
    table = _table(("(In millions of euros)", "Q4 2024", "Q4 2025", "2024", "2025"),
                   ("Total net sales", "9,263", "9,718", "28,263", "32,667"),
                   ("Net income", "2,693", "2,840", "7,572", "9,609"))
    assert _release(table) == (
        "截至2025年12月31日的三个月，收入 97.18 亿欧元，同比增长 4.9%；净利润 28.40 亿欧元，同比增长 5.5%。")


def test_shares_of_revenue_are_not_amounts():
    share = _table(("", "Q4 2025"), ("Net revenue", "100.0%"), ("Net income", "44.5%"))
    assert _release(share) == ""  # 占收入几成的表也有这两行


# ---- 切成段落 --------------------------------------------------------------------------------


def test_the_length_written_only_in_the_corner_goes_with_every_figure():
    body = ("## Item 7. Management’s Discussion and Analysis\n\n### Results\n\n#### Stores\n\n" + LONG + "\n\n"
            "| Years Ended; In Millions〔百万美元〕 | Dec 27, 2025 | Dec 28, 2024 |\n| --- | --- | --- |\n"
            "| Net sales | $52,853 | $53,101 |\n\n"
            "| 〔百万美元〕 | Three Months Ended March 31, 2026 |\n| --- | --- |\n| Net sales | 13,577 |")
    chunk = make_chunks(parse(body))[0]
    assert chunk.heading == "管理层讨论与分析 › Results › Stores"  # 隔着两级也写着在哪一章
    assert "Net sales〔净销售收入〕：2025年12月27日止年度 $52,853；2024年12月28日止年度 $53,101" in chunk.text
    assert "〔单位：百万美元〕\nNet sales〔净销售收入〕：2026年3月31日止三个月 13,577" in chunk.text


def test_the_column_that_points_to_a_note_is_left_out_of_passages():
    body = ("## Item 18. Financial Statements\n\n### CONSOLIDATED STATEMENTS OF OPERATIONS\n\n"
            "| 〔百万欧元〕 | Notes | 2025 | 2024 |\n| --- | --- | --- | --- |\n"
            "| Net system sales | 2, 3 | 25,000 | 21,768 |")
    text = make_chunks(parse(body))[0].text
    assert "Net system sales：2025 25,000；2024 21,768" in text and "2, 3" not in text


def test_a_company_that_prints_its_chinese_name_still_files_in_english():
    body = f"## ITEM 5. OPERATING AND FINANCIAL REVIEWS AND PROSPECTS\n\nWe are 示例电子股份有限公司. {LONG} {LONG}"
    assert make_chunks(parse(body))[0].heading == "管理层讨论与分析"
