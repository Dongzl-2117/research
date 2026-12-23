"""美股的三张主表、附注、业务介绍一样都不能少：真原件里漏过的几种印法，拿编的公司照样写一遍。不联网。"""

import re

import pytest

import sec_pages
from researchlib.filings.convert import convert_web
from researchlib.filings.sec_html import read

LONG = ("Net sales rose because customers visited stores more often and bought more on each trip than a year ago, "
        "while prices of most goods stayed where they were.")

BALANCE = [
    ("Cash and cash equivalents", "CashAndCashEquivalentsAtCarryingValue", "$1,201", "$1,102"),
    ("Receivables", "AccountsReceivableNetCurrent", "310", "298"), ("Inventories", "InventoryNet", "845", "801"),
    ("Property and equipment", "PropertyPlantAndEquipmentNet", "2,410", "2,280"), ("Goodwill", "Goodwill", "95", "95"),
    ("Total assets", "Assets", "$4,861", "$4,576"), ("Accounts payable", "AccountsPayableCurrent", "1,120", "1,066"),
    ("Long-term debt", "LongTermDebtNoncurrent", "790", "805"), ("Total liabilities", "Liabilities", "1,910", "1,871"),
    ("Retained earnings", "RetainedEarningsAccumulatedDeficit", "2,951", "2,705"),
    ("Total liabilities and equity", "LiabilitiesAndStockholdersEquity", "$4,861", "$4,576")]
INCOME = [
    ("Net sales", "Revenues", "$5,900", "$5,263"), ("Cost of sales", "CostOfRevenue", "3,540", "3,190"),
    ("Gross margin", "GrossProfit", "2,360", "2,073"), ("Research", "ResearchAndDevelopmentExpense", "410", "377"),
    ("Selling", "SellingGeneralAndAdministrativeExpense", "620", "588"),
    ("Operating income", "OperatingIncomeLoss", "1,330", "1,108"), ("Interest", "InterestExpense", "21", "24"),
    ("Income taxes", "IncomeTaxExpenseBenefit", "262", "221"), ("Net income", "NetIncomeLoss", "$1,047", "$863"),
    ("Basic earnings per share", "EarningsPerShareBasic", "$1.85", "$1.57")]
CASH = [
    ("Net income", "NetIncomeLoss", "$1,047", "$863"), ("Depreciation", "Depreciation", "180", "171"),
    ("Receivables", "IncreaseDecreaseInAccountsReceivable", "(12)", "(9)"),
    ("Inventories", "IncreaseDecreaseInInventories", "(44)", "(31)"),
    ("Cash from operations", "NetCashProvidedByUsedInOperatingActivities", "1,171", "994"),
    ("Purchases of property", "PaymentsToAcquirePropertyPlantAndEquipment", "(310)", "(295)"),
    ("Cash used in investing", "NetCashProvidedByUsedInInvestingActivities", "(310)", "(295)"),
    ("Dividends", "PaymentsOfDividends", "(210)", "(190)"),
    ("Buybacks", "PaymentsForRepurchaseOfCommonStock", "(552)", "(401)"),
    ("Cash used in financing", "NetCashProvidedByUsedInFinancingActivities", "(762)", "(591)")]
DAY, SPAN = ("at26", "at25"), ("n26", "n25")


def _p(text: str) -> str:
    return f'<p style="font-size:10pt">{text}</p>'


def _b(text: str, size: int = 10) -> str:
    return f'<p style="font-size:{size}pt;font-weight:700">{text}</p>'


def _books(balance: str = "", income: str = "", cash: str = "", *, corners: tuple[str, str, str] = ("", "", "")) -> str:
    """三张主表，每张前面写着给的那几段。"""
    each = zip((balance, income, cash), (BALANCE, INCOME, CASH), (DAY, SPAN, SPAN), corners, strict=True)
    return "".join(before + sec_pages.figures(["2026", "2025"], rows, periods=periods, corner=corner) + _p(LONG)
                   for before, rows, periods, corner in each)


FRONT = _b("Item 1. Financial Statements", 12)
NOTES = _b("Notes to Consolidated Financial Statements") + _b("Note 1 — Accounting Policies") + _p(LONG)
INVENTORY = _b("Note 4 — Inventories") + _p("Inventories were $845 million at the end of the quarter.")
MDA = (_b("Item 2. Management’s Discussion and Analysis of Financial Condition and Results of Operations", 12)
       + _b("Results of Operations") + _p(LONG))
END = (_b("Item 3. Quantitative and Qualitative Disclosures About Market Risk", 12) + _p(LONG)
       + _b("PART II — OTHER INFORMATION", 12) + _b("Item 1. Legal Proceedings", 12) + _p(LONG))


def _body(*parts: str) -> str:
    page = f"<html><body>{sec_pages._labels()}{''.join(parts)}</body></html>"
    return convert_web(page.encode(), whole=False).body_md


def _titles(*parts: str) -> list[str]:
    return re.findall(r"(?m)^#+ (.+)$", _body(*parts))


def test_statements_printed_without_their_names_are_given_them():
    titles = _titles(FRONT, _books(), NOTES, INVENTORY, MDA, END)
    assert titles[1:4] == ["〔合并资产负债表〕", "〔合并利润表〕", "〔合并现金流量表〕"]
    assert "Note 4 — Inventories" in titles and "Results of Operations" in titles


def test_the_name_set_in_the_corner_of_the_table_becomes_its_title():
    names = "Consolidated Balance Sheets", "Consolidated Statements of Income", "Consolidated Statements of Cash Flows"
    body = _body(FRONT, _books(corners=(f"{names[0]} (In millions)", *names[1:])), NOTES, MDA, END)
    assert re.findall(r"(?m)^#+ (.+)$", body)[1:4] == list(names)
    assert body.count(names[0]) == 1 and "| In millions〔百万美元〕 | 2026 | 2025 |" in body


def test_the_name_set_as_plain_text_becomes_a_title():
    names = _p("EXAMPLE DEVICES INC."), "CONSOLIDATED BALANCE SHEETS", "CONSOLIDATED STATEMENTS OF INCOME", (
        "CONSOLIDATED STATEMENTS OF CASH FLOWS")
    titles = _titles(FRONT, names[0], _books(*(_p(name) for name in names[1:])), NOTES, MDA, END)
    assert titles[1:4] == list(names[1:])


def test_a_few_lines_of_cash_flow_in_the_discussion_are_not_the_statement():
    short = sec_pages.figures(["2026", "2025"], [row for row in CASH if row[0].startswith("Cash")], periods=SPAN)
    titles = _titles(FRONT, _books(), NOTES, MDA, _b("Liquidity"), short, END)
    assert titles.count("〔合并现金流量表〕") == 1 and titles[-1] == "Liquidity"


@pytest.mark.parametrize("first", ["NOTE 1. ACCOUNTING POLICIES", "Note 1 — Accounting Policies"])
def test_notes_begin_at_the_first_one_when_nothing_says_notes(first):
    titles = _titles(FRONT, _books(), _b(first), _p(LONG), _b("NOTE 2. DERIVATIVES"), _p(LONG),
                     _b("NOTE 3. INVENTORIES"), _p("Inventories were $845 million."), MDA, END)
    assert "NOTE 3. INVENTORIES" in titles and "NOTE 2. DERIVATIVES" not in titles


def test_the_company_name_may_stand_before_the_title_of_the_notes():
    named = _b("EXAMPLE DEVICES INC. NOTES TO CONSOLIDATED FINANCIAL STATEMENTS")
    titles = _titles(FRONT, _books(), named, _b("1. Accounting Policies"), _p(LONG),
                     _b("4. Inventories"), _p("Inventories were $845 million."), MDA, END)
    assert "4. Inventories" in titles


def test_a_chapter_title_may_end_in_a_period():
    discussion = "Item 7. Management’s Discussion and Analysis of Financial Condition and Results of Operations."
    titles = _titles(_b("PART I", 12), _b("Item 1. Business.", 12), _b("What we make"), _p(LONG),
                     _b("Item 1A. Risk Factors.", 12), _b("Tariffs"), _p(LONG),
                     _b(discussion, 12), _b("Results"), _p(LONG),
                     _b("Item 8. Financial Statements and Supplementary Data.", 12), _books(), NOTES)
    assert {"What we make", "Results", "〔合并利润表〕"} <= set(titles) and "Tariffs" not in titles


def test_a_heading_run_into_its_paragraph_is_split_off():
    page = ('<p style="font-size:10pt"><b>BORROWINGS. </b>Consolidated total borrowings were $19.3 billion at the end '
            "of the quarter, and most of them fall due after five years.</p>")
    said = [(block.kind, block.text[:30]) for block in read(f"<html><body>{page}</body></html>").filing.blocks]
    assert said == [("h", "BORROWINGS"), ("p", "Consolidated total borrowings ")]
    short = '<p style="font-size:10pt"><b>N.B. </b>See below.</p>'
    assert [block.kind for block in read(f"<html><body>{short}</body></html>").filing.blocks] == ["p"]
