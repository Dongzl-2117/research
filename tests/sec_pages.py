"""测试用的美国证监会网页。公司和数都是编的，排法照真的来：

- quarter()：10-Q。标题是一行加粗的字，一个数拆在三格里，报表上的数带着官方标签（iXBRL）。
- release()：外国公司附在 6-K 里的业绩新闻稿。印刷公司排的，一个数占四格，没有标签，人民币和折成美元的并排；
  网页前面有几行登记信息，附件都这样。
- directory()、exhibits()：公开目录和 6-K 列附件的那一页。Abroad 把它们合成一个网站。
"""

import json

from researchlib.filings.crawl import DownloadError
from researchlib.filings.directory import SEC_TICKERS

BREAK = '<hr style="page-break-after:always"/>'
FOLDER = "https://www.sec.gov/Archives/edgar/data/"
# 官方标签里的期间：(起, 止)，某一天的没有起。
PERIODS = {
    "q26": ("2026-03-29", "2026-06-27"), "q25": ("2025-03-30", "2025-06-28"),
    "n26": ("2025-09-28", "2026-06-27"), "n25": ("2024-09-29", "2025-06-28"),
    "at26": ("", "2026-06-27"), "at25": ("", "2025-09-27"),
}


def line(text: str, *, bold: bool = False, italic: bool = False, size: float = 9) -> str:
    return f'<div style="margin-bottom:9pt">{_span(text, bold=bold, italic=italic, size=size)}</div>'


def _span(text: str, *, bold: bool = False, italic: bool = False, size: float = 9) -> str:
    slant = "font-style:italic;" if italic else ""
    return f'<span style="font-size:{size}pt;{slant}font-weight:{700 if bold else 400}">{text}</span>'


def _labels() -> str:
    """文件开头藏着的对照表：标签里的编号是哪一期、什么单位。"""
    out = []
    for name, (start, end) in PERIODS.items():
        period = f"<xbrli:startDate>{start}</xbrli:startDate><xbrli:endDate>{end}</xbrli:endDate>" if start else (
            f"<xbrli:instant>{end}</xbrli:instant>")
        out.append(f'<xbrli:context id="{name}"><xbrli:period>{period}</xbrli:period></xbrli:context>')
    return ('<div style="display:none"><ix:header><ix:hidden><ix:nonFraction name="us-gaap:Hidden">987,654'
            f'</ix:nonFraction></ix:hidden><ix:resources>{"".join(out)}<xbrli:unit id="usd"><xbrli:measure>iso4217:USD'
            '</xbrli:measure></xbrli:unit></ix:resources></ix:header></div>')


def figures(heads: list[str], rows: list[tuple], *, over: str = "", corner: str = "",
            periods: tuple[str, ...] = ()) -> str:
    """一张报表。rows 里一行是 (行名, 标签, 数…)，数写成「$1,234」「(56)」「7%」。corner 是左上角那一格。"""
    out = ['<table style="border-collapse:collapse"><tr><td style="width:1%"></td><td style="width:50%"></td></tr>']
    if over:
        out.append(f'<tr><td colspan="3"></td><td colspan="{6 * len(heads) - 3}">{_span(over, bold=True)}</td></tr>')
    out.append(f'<tr><td colspan="3">{_span(corner, bold=True) if corner else ""}</td>' + "".join(
        f'<td colspan="3">{_span(head, bold=True)}</td><td colspan="3"></td>' for head in heads) + "</tr>")
    for label, name, *values in rows:
        cells = f'<td colspan="3" style="vertical-align:bottom">{_span(label)}</td>'
        for at, value in enumerate(values):
            bare, minus = value.strip("$()%"), "(" in value
            tail = (")" if minus else "") + ("%" if value.endswith("%") else "")
            if name and periods:
                bare = (f'<ix:nonFraction name="us-gaap:{name}" contextRef="{periods[at]}" unitRef="usd" scale="6">'
                        f"{bare}</ix:nonFraction>")
            body = _span(("(" if minus else "") + bare)
            sign = f'<td>{_span("$")}</td><td>' if value.startswith("$") else '<td colspan="2">'
            cells += f"{sign}{body}</td>"
            cells += f'<td>{_span(tail) if tail else ""}</td><td colspan="3"></td>'
        out.append(f"<tr>{cells}</tr>")
    return "".join(out) + "</table>"


def _page(number: int, *body: str) -> str:
    return "".join(body) + line(f"Example Devices Inc. | Q3 2026 Form 10-Q | {number}", size=8) + BREAK


def quarter(*, head: str = "June 27,<br/>2026") -> bytes:
    heads = [head, "June 28,<br/>2025", "June 27,<br/>2026", "June 28,<br/>2025"]
    items = ("Financial Statements", "Management’s Discussion and Analysis", "Quantitative and Qualitative Disclosures",
             "Controls and Procedures")
    contents = "".join(f'<tr><td><a href="#p{n}">Item {n}.</a></td><td><a href="#p{n}">{name}</a></td></tr>'
                       for n, name in enumerate(items, 1))
    return "".join([
        '<?xml version="1.0"?><html><head><title>exmp-20260627</title></head><body>', _labels(),
        line("UNITED STATES", bold=True, size=12), BREAK, f"<table>{contents}</table>", BREAK,
        _page(1, line("PART I — FINANCIAL INFORMATION", bold=True), line("Item 1. Financial Statements", bold=True),
              line("Example Devices Inc.", bold=True),
              line("CONDENSED CONSOLIDATED STATEMENTS OF OPERATIONS (Unaudited)", bold=True),
              line("(In millions, except per-share amounts)"),
              _two_spans(heads)),
        _page(2, line("CONDENSED CONSOLIDATED STATEMENTS OF SHAREHOLDERS’ EQUITY", bold=True),
              figures(["June 27,<br/>2026", "June 28,<br/>2025"], [("Ending balances", "", "$42,042", "$40,040")])),
        _page(3, line("Notes to Condensed Consolidated Financial Statements (Unaudited)", bold=True),
              line("Note 1 – Summary of Significant Accounting Policies", bold=True),
              line("The Company’s fiscal year is the 52- or 53-week period that ends in September."),
              line("Note 2 – Revenue", bold=True),
              line("Net sales disaggregated by significant products and services were as follows (in millions):"),
              figures(["June 27,<br/>2026", "June 28,<br/>2025"], over="Three Months Ended",
                      rows=[("Phones", "", "$5,010", "$4,458"), ("Computers <sup>(1)</sup>", "", "890", "805"),
                            ("Total net sales", "", "$5,900", "$5,263")]),
              line("(1)Includes $30 million of revenue recognized that was included in deferred revenue.", size=8)),
        _page(4, line("Item 2. Management’s Discussion and Analysis of Financial Condition and Results of Operations",
                      bold=True),
              line("Gross Margin", bold=True),
              line("Gross margin percentage increased during the third quarter of 2026 compared to the same quarter in "
                   "2025 due primarily to a different mix of products and lower inventories in the retail channel."),
              '<table><tr style="vertical-align:top"><td>' + _span("•") + "</td><td>"
              + _span("Greater China net sales increased 5% year over year.") + "</td></tr></table>",
              line("Critical Accounting Estimates", bold=True), line("Preparing the statements requires judgment."),
              line("Item 3. Quantitative and Qualitative Disclosures About Market Risk", bold=True),
              line("There have been no material changes to the Company’s market risk."),
              line("PART II — OTHER INFORMATION", bold=True), line("Item 1A. Risk Factors", bold=True),
              line("The Company’s business can be affected by tariffs.")),
        "</body></html>",
    ]).encode()


def _two_spans(heads: list[str]) -> str:
    """利润表：「Three Months Ended」横跨两列，下面才是日期。"""
    rows = [
        ("Net sales:", ""), ("Products", "", "$4,900", "$4,400", "$15,900", "$14,100"),
        ("Services", "", "1,000", "863", "2,900", "2,500"),
        ("Total net sales", "Revenues", "5,900", "5,263", "18,800", "16,600"),
        ("Other income/(expense), net", "NonoperatingIncomeExpense", "(17)", "(12)", "15", "(9)"),
        ("Net income", "NetIncomeLoss", "$1,400", "$1,250", "$4,600", "$4,100"),
        ("Earnings per share:", ""), ("Diluted", "", "$1.85", "$1.57", "$6.10", "$5.62"),
    ]
    whole = figures(heads, rows, periods=("q26", "q25", "n26", "n25"))
    top = ('<tr><td colspan="3"></td>' + "".join(
        f'<td colspan="9">{_span(text, bold=True)}</td><td colspan="3"></td>'
        for text in ("Three Months Ended", "Nine Months Ended")) + "</tr>")
    first = whole.index("</tr>") + len("</tr>")
    return whole[:first] + top + whole[first:]


_FONT = "font: 10pt Times New Roman, Times, Serif; margin: 0"


def _para(text: str, *, bold: bool = False) -> str:
    return f'<p style="{_FONT}">{f"<b>{text}</b>" if bold else text}</p><p style="{_FONT}">&nbsp;</p>'


def _bullet(text: str) -> str:
    return (f'<table style="{_FONT}"><tr style="vertical-align: top"><td style="width: 0.25in"></td>'
            f'<td><font style="font-family: Symbol">&middot;</font></td><td>{text}</td></tr></table>')


def _printed(tops: list[tuple[str, int]], heads: list[list[str]], rows: list[tuple]) -> str:
    """印刷公司排的表：一个数占四格，头一格是空的，括号另占一格。"""
    out = [f'<table cellspacing="0" cellpadding="0" style="{_FONT}"><tr><td>&nbsp;</td>']
    out += [f'<td>&nbsp;</td><td colspan="{4 * span - 2}" style="font-weight: bold">{top}</td><td>&nbsp;</td>'
            for top, span in tops]
    out.append("</tr>")
    for names in heads:
        out.append("<tr><td>&nbsp;</td>" + "".join(
            f'<td>&nbsp;</td><td colspan="2" style="font-weight: bold">{name}</td><td>&nbsp;</td>' for name in names)
            + "</tr>")
    for label, *values in rows:
        out.append(f'<tr style="vertical-align: bottom"><td>{label}</td>' + "".join(
            f'<td>&nbsp;</td><td>&nbsp;</td><td>{"(" if value.startswith("(") else ""}{value.strip("()")}</td>'
            f'<td>{")" if value.startswith("(") else "&nbsp;"}</td>' for value in values) + "</tr>")
    return "".join(out) + "</table>"


def release(*, title: str = "", nth: str = "third", ended: str = "September 30", more: int = 0) -> bytes:
    """more：表里另加几行。"""
    years, money = ["2025", "2026", "2026"], ["RMB", "RMB", "US$"]
    named = f"{nth.title()} Quarter 2026"
    title = title or f"Example Holdings Announces {named} Unaudited Financial Results"
    return "".join([
        "<DOCUMENT>\n<TYPE>EX-99.1\n<SEQUENCE>2\n<FILENAME>tm26001d1_ex99-1.htm\n<DESCRIPTION>EXHIBIT 99.1\n<TEXT>\n",
        f'<html><head><title>EX-99.1</title></head><body style="{_FONT}">', _para("Exhibit 99.1", bold=True),
        _para(title, bold=True),
        _para("DUBLIN, November 19, 2026 -- Example Holdings Inc. (NASDAQ: EXMP), a commerce group, today announced "
              f"its unaudited financial results for the {nth} quarter ended {ended}, 2026."),
        _para(f"{named} Highlights", bold=True),
        _bullet("<b>Total revenues</b> in the quarter were RMB118,021.4 million (US$<sup>1</sup>16,621.0 million), an "
                "increase of 9% from RMB108,276.5 million in the same quarter of 2025."),
        _para("“We continued to invest in our merchants,” said Mr. Wang Xiaoming, Chairman of the Board of Directors."),
        _para("Conference Call", bold=True),
        _para("The Company’s management will hold an earnings conference call at 7:30 AM ET on November 19, 2026."),
        _para("About Example Holdings", bold=True), _para("Example Holdings is a multinational commerce group."),
        _para("Safe Harbor Statements", bold=True), _para("This announcement contains forward-looking statements."),
        '<div style="break-before: page"><p>&nbsp;</p></div>', _para("EXAMPLE HOLDINGS INC.", bold=True),
        _para("CONDENSED CONSOLIDATED STATEMENTS OF INCOME", bold=True),
        _para("(Amounts in thousands of RMB and US$, except for per share data)", bold=True),
        _printed([(f"For the three months ended {ended},", 3)], [years, money], [
            ("Revenues", "108,276,543", "118,021,430", "16,621,002"),
            ("Costs of revenues", "(46,840,600)", "(51,000,300)", "(7,182,400)"),
            ("Sales and marketing expenses", "(30,322,000)", "(32,000,000)", "(4,506,600)"),
            ("Operating profit", "25,025,943", "28,121,130", "3,960,302"),
            ("Income tax expenses", "(4,220,000)", "(4,800,000)", "(676,000)"),
            ("Net income", "29,283,943", "32,421,130", "4,565,900"),
            ("Earnings per ADS (4 ordinary shares equals 1 ADS):",), ("-Basic", "20.99", "23.10", "3.25"),
            *((f"Revenues of segment {n}", f"{n},201", f"{n},302", f"{n},043") for n in range(1, more + 1))]),
        "</body></html>\n</TEXT>\n</DOCUMENT>\n",
    ]).encode()


def directory(rows: list[dict], *, older: tuple[str, ...] = ()) -> bytes:
    """公开目录的一页：一列一列地排。older 是更早的那几页的文件名。"""
    names = ("accessionNumber", "filingDate", "reportDate", "acceptanceDateTime", "form", "items", "size",
             "primaryDocument")
    page = {name: [row[name] for row in rows] for name in names}
    files = [{"name": name, "filingFrom": "2020-01-01", "filingTo": "2026-05-01"} for name in older]
    return json.dumps({"cik": "1", "filings": {"recent": page, "files": files}}).encode()


def filed(form: str, reported: str, on: str, name: str, *, size: int = 5_000_000, number: int = 1, items: str = "",
          at: str = "") -> dict:
    return {"accessionNumber": f"0000000001-26-{number:06d}", "filingDate": on, "reportDate": reported,
            "acceptanceDateTime": at or f"{on}T20:05:00.000Z", "form": form, "items": items, "size": size,
            "primaryDocument": name}


def exhibits(*rows: tuple) -> bytes:
    """6-K 列附件的那一页：(文件名, 是第几号附件)，后面可以再写多大。"""
    listed = "".join(
        f'<tr><td scope="row">{n}</td><td>{kind}</td><td><a href="/Archives/edgar/data/1/x/{name}">{name}</a></td>'
        f"<td>{kind}</td><td>{size[0] if size else 300_000}</td></tr>"
        for n, (name, kind, *size) in enumerate(rows, 1))
    return ("<html><body><table><tr><th>Seq</th><th>Description</th><th>Document</th><th>Type</th><th>Size</th></tr>"
            f"{listed}</table></body></html>").encode()


class Abroad:
    """假的美国证监会，上面只有一家外国公司：公开目录和每份 6-K 的附件 99.1。记着打开过第几份。"""

    def __init__(self):
        self.rows: list[dict] = []
        self.pages: dict[int, bytes | None] = {}
        self.opened: list[int] = []

    def file(self, on: str, page: bytes | None, *, form: str = "6-K", reported: str = "", size: int = 400_000) -> int:
        """又发了一份，返回是第几份。page 是 None 的下不下来。"""
        number = len(self.rows) + 1
        name = f"ex{number}_{form.replace('-', '').lower()}.htm"
        self.rows.insert(0, filed(form, reported or on, on, name, size=size, number=number))
        self.pages[number] = page
        return number

    def get(self, url: str, form: dict | None = None, **_options) -> bytes:
        if url == SEC_TICKERS:
            return json.dumps({"0": {"cik_str": 2, "ticker": "EXAM", "title": "Example Holdings Inc."}}).encode()
        name = url.rsplit("/", 1)[-1]
        if name.startswith("CIK"):
            return json.dumps({**json.loads(directory(self.rows)), "fiscalYearEnd": "1231"}).encode()
        if name.endswith("-index.htm"):
            number = int(name.split("-")[2])
            return exhibits((f"ex{number}_6k.htm", "6-K", 30_000), (f"ex{number}_ex99-1.htm", "EX-99.1"))
        number = int(name[2:name.index("_")])
        self.opened.append(number)
        if self.pages[number] is None:
            raise DownloadError("HTTP 404")
        return self.pages[number]
