"""从公司自己发的财报里找利润表（ask_books）：行名认不认得、几段拼成一张、取哪几份。数字都是编的。"""

import pytest

from researchlib import ask_books
from researchlib.filings import accounts


def _chunk(ord_, body, heading="综合损益表"):
    return {"ord": ord_, "heading": heading, "body": body}


HONG_KONG = """〔第 2 页〕
（截至12月31日止年度，人民币千元）
收益：2025年 50,000,000；2024年 40,000,000
销售成本：2025年 (20,000,000)；2024年 (17,000,000)
毛利：2025年 30,000,000；2024年 23,000,000
经销及销售开支：2025年 (9,000,000)；2024年 (8,000,000)
一般及行政开支：2025年 (3,000,000)；2024年 (2,500,000)
经营溢利：2025年 18,000,000；2024年 12,500,000"""
HONG_KONG_REST = """〔第 2 页〕
（接上表：截至12月31日止年度，人民币千元）
除所得税前溢利：2025年 18,200,000；2024年 12,600,000
所得税（开支）╱抵免：2025年 (4,200,000)；2024年 (3,000,000)
年内溢利╱（亏损）：2025年 14,000,000；2024年 9,600,000"""
MAINLAND = """〔第 61 页〕
（人民币元）
一、营业总收入：2025年度 50,000,000,000.00；2024年度 40,000,000,000.00
其中：营业收入：2025年度 49,000,000,000.00；2024年度 39,000,000,000.00
已赚保费：
其中：营业成本：2025年度 20,000,000,000.00；2024年度 17,000,000,000.00
销售费用：2025年度 9,000,000,000.00；2024年度 8,000,000,000.00
管理费用：2025年度 3,000,000,000.00；2024年度 2,500,000,000.00
减：所得税费用：2025年度 4,200,000,000.00；2024年度 3,000,000,000.00
五、净利润（净亏损以“－”号填列）：2025年度 14,000,000,000.00；2024年度 9,600,000,000.00"""


def test_the_rows_of_an_income_statement_are_known_by_their_different_names():
    assert accounts.rows(HONG_KONG) == {"收入", "成本", "毛利", "销售", "管理"}
    assert accounts.rows(HONG_KONG_REST) == {"税", "利润"}
    assert accounts.rows(MAINLAND) == {"收入", "成本", "销售", "管理", "税", "利润"}
    # 按美国准则编的，费用两个字常常不写，行名后面带着脚注的记号。
    american = "净收入总额：2025年 900\n营业成本总额⁽¹⁾：2025年 (500)\n毛利润：2025年 400\n产品研发*：2025年 (90)\n" \
               "销售、一般及行政：2025年 (150)\n所得税收益╱（开支）：2025年 5\n净(亏损)/利润：2025年 (10)"
    assert accounts.rows(american) == {"收入", "成本", "毛利", "研发", "销售", "管理", "税", "利润"}
    # 银行没有营业成本和毛利。冒号、括号有全角也有半角。
    bank = "营业收入合计：2025年 900\n业务及管理费：2025年 300\n减:所得税费用：2025年 90\n(五)净利润：2025年 400"
    assert accounts.rows(bank) == {"收入", "管理", "税", "利润"}


@pytest.mark.parametrize("line, found", [
    ("净利润／（亏损）：2025年 (10)", {"利润"}), ("净（亏损）收益：2025年 (10)", {"利润"}),
    ("母公司拥有人应占期内溢利：2025年 10", {"利润"}), ("本公司股东应占溢利：2025年 10", {"利润"}),
    ("净收益：2025年 900", {"收入"}), ("期内亏损以及综合亏损总额：2025年 (10)", {"利润"}),
    ("年内溢利及全面收益总额：2025年 10", {"利润"}), ("归属于上市公司股东的净利润（元）：2025年 10", {"利润"}),
    ("NET EARNINGS ATTRIBUTABLE TO SAMPLE INC.〔归属母公司的净利润〕：2025年 $10", {"利润"}),
    ("毛亏：2025年 (10)", {"毛利"}), ("归属于上市公司股东的净资产：2025年 10", set()),
    ("营业总收入：年初至报告期末单位：万元 10；同比增减 2.1%", {"收入"}),
])
def test_other_ways_to_write_the_last_line(line, found):
    assert accounts.rows(line) == found


def test_an_english_statement_is_read_by_the_chinese_added_to_its_rows():
    statement = "\n".join([
        "〔第 1 页〕", "（In millions, except per-share amounts〔百万美元〕）", "Net sales〔净销售收入〕：",
        "Products：2026年6月27日止三个月 $4,900；2025年6月28日止三个月 $4,400",
        "Total net sales〔净销售收入合计〕：2026年6月27日止三个月 5,900；2025年6月28日止三个月 5,263",
        "Cost of sales〔销售成本〕：2026年6月27日止三个月 3,100；2025年6月28日止三个月 2,800",
        "Gross margin〔毛利〕：2026年6月27日止三个月 2,800；2025年6月28日止三个月 2,463",
        "Research and development〔研发费用〕：2026年6月27日止三个月 700；2025年6月28日止三个月 610",
        "Selling, general and administrative〔销售、一般及行政费用〕：2026年6月27日止三个月 400",
        "Provision for income taxes〔所得税〕：2026年6月27日止三个月 300；2025年6月28日止三个月 240",
        "Net income〔净利润〕：2026年6月27日止三个月 $1,400；2025年6月28日止三个月 $1,250"])
    assert accounts.rows(statement) == {"收入", "成本", "毛利", "研发", "销售", "管理", "税", "利润"}


@pytest.mark.parametrize("line", [
    "收入：", "利息收入：2025年 12", "其他收入：2025年 12", "毛利率：2025年 45%", "来自海外的收入：2025年 12",
    "除所得税前溢利：2025年 12", "公司全年收入增长 12%，主要由于门店增加。", "成本：", "",
    "除所得税支出及于联营公司的权益之前：\n的利润：2025年 38,848", "收入：2025年 100%；2024年 100%",
])
def test_lines_that_are_not_rows_of_the_statement_are_left_out(line):
    assert accounts.rows(line) == set()


def test_a_statement_cut_into_pieces_is_put_back_together():
    chunks = [
        _chunk(0, "收益：2025年 50,000,000\n毛利：2025年 30,000,000\n年内溢利：2025年 14,000,000", "财务摘要"),
        _chunk(1, HONG_KONG),
        _chunk(2, HONG_KONG_REST),
        _chunk(3, "（接上表：截至12月31日止年度，人民币千元）\n年内全面收益总额：2025年 13,900,000"),
        _chunk(4, "资产总额：2025年 90,000,000", "综合财务状况表"),
    ]
    # 摘要里也有收入和利润，行不齐，不算；税和净利润都有了就不再往下接。
    assert [chunk["ord"] for chunk in accounts.statement(chunks)] == [1, 2]
    assert accounts.statement(chunks[:1]) == [] and accounts.statement([]) == []


def test_the_consolidated_statement_comes_before_the_parents_own_and_side_by_side_tables():
    parent = _chunk(9, MAINLAND, "第十节 财务报告 › 母公司利润表")
    beside = _chunk(3, HONG_KONG + "\n" + HONG_KONG_REST.split("\n", 2)[2], "第三季度与第二季度的比较")
    whole = _chunk(7, HONG_KONG + "\n" + HONG_KONG_REST.split("\n", 2)[2], "简明综合收益表")
    assert accounts.statement([beside, whole, parent]) == [whole]
    assert accounts.statement([parent]) == []
    # 没有单独的利润表，用比较的那张。
    assert accounts.statement([beside]) == [beside]


def test_a_piece_that_starts_in_the_middle_is_not_a_statement_of_its_own():
    middle = _chunk(1, MAINLAND.replace("（人民币元）", "（接上表：人民币元）"))
    after_the_page = _chunk(2, MAINLAND, "合并利润表（续）")
    assert accounts.statement([middle]) == [] and accounts.statement([after_the_page]) == []


def test_a_statement_goes_on_over_the_page_and_may_leave_the_total_unnamed():
    # 收入先列几块业务，合计那一行没有名字；费用后面换了一页，表名写着「（续）」。
    first = _chunk(3, "（百万元）\n营运收入：\n主营业务收入：2025年 657\n其他业务收入：2025年 122\n2025年 779\n"
                      "销售费用：2025年 40", "未经审计合并综合收益╱（亏损）表")
    after = _chunk(4, "（百万元）\n除税前利润：2025年 133\n税项：2025年 (27)\n本期间利润：2025年 106",
                   "未经审计合并综合收益╱（亏损）表（续）")
    assert accounts.statement([first, after]) == [first, after]
    # 同一个表名下另起一张的（先季度、后九个月）不接在一起。
    first, second, rest = _chunk(4, HONG_KONG), _chunk(5, HONG_KONG), _chunk(6, HONG_KONG_REST)
    assert accounts.statement([first, second, rest]) == [second, rest]
    # 几十段都没写到净利润的，不当它是利润表。
    endless = [_chunk(0, HONG_KONG)] + [_chunk(n, f"（接上表）\n第 {n} 项：2025年 {n}") for n in range(1, 40)]
    assert accounts.statement(endless) == []


def test_the_whole_year_comes_before_the_quarter_in_the_same_announcement():
    whole = HONG_KONG + "\n" + HONG_KONG_REST.split("\n", 2)[2]
    quarter = _chunk(3, whole.replace("截至12月31日止年度", "截至下列日期止三个月") + "\n研发开支：2025年 (1)")
    year = _chunk(8, whole)
    assert accounts.statement([quarter, year]) == [year] and accounts.statement([quarter]) == [quarter]
    # 美股有的按周数、按几个季度写。
    weeks = _chunk(3, whole.replace("截至12月31日止年度", "2026年2月15日止12周") + "\n研发开支：2025年 (1)")
    longer = _chunk(8, whole.replace("截至12月31日止年度", "2026年6月28日止三个季度"))
    assert accounts.statement([weeks, longer]) == [longer]
    # 一张表里又列季度又列全年的，本来就两样都有。
    both = _chunk(2, whole.replace("截至12月31日止年度", "截至12月31日止三个月及年度"))
    assert accounts.statement([both, year]) == [both]


def test_every_other_annual_report_and_only_the_newest_interim_are_used():
    def filing(id_, period, title="", end=0):
        return {"id": id_, "period": period, "title": title, "period_end": f"20{end or id_:02}-12-31"}

    newest_first = [
        filing(9, "Q"), filing(8, "H1"), filing(7, "FY"), filing(6, "H1"), filing(5, "FY"), filing(4, "FY"),
        filing(3, "FY"), filing(2, "FY"), filing(1, "FY"),
    ]
    # 一份年报带着上一年的数，隔一年取一份就连得上。
    assert [row["id"] for row in ask_books.chosen(newest_first)] == [9, 7, 4, 2]
    assert [row["id"] for row in ask_books.chosen(newest_first, 1)] == [9, 7]
    # 最新的就是年报，不带更旧的中报；一份年报都没有，只有最近那份。
    assert [row["id"] for row in ask_books.chosen(newest_first[2:], 1)] == [7]
    assert [row["id"] for row in ask_books.chosen([filing(2, "Q"), filing(1, "H1")])] == [2]
    assert ask_books.chosen([]) == []
    # 第四季度和全年一起发的，按季报收的也算一年的。
    together = [filing(3, "Q"), filing(2, "Q", "某公司2025年第四季度及全年业绩公告"), filing(1, "FY")]
    assert [row["id"] for row in ask_books.chosen(together, 1)] == [3, 2]
    # 同一年既有第四季度和全年的业绩公告、又有年报的，只取年报，不管哪份排在前面。
    fourth = filing(9, "Q", "某公司2025年第四季度及全年业绩公告", end=5)
    for both in ([filing(7, "FY", end=5), fourth], [fourth, filing(7, "FY", end=5)]):
        assert [row["id"] for row in ask_books.chosen([*both, filing(4, "FY"), filing(3, "FY")])] == [7, 3]


PROMISE = _chunk(0, "本公司董事会保证本公告内容真实、准确、完整。", "公告")
SUMMARY = _chunk(1, "\n".join((
    "〔第 1 页〕", "（人民币百万元）", "收入：2025年 50,000；2024年 40,000；同比变动 25%",
    "经营盈利：2025年 18,000；2024年 12,500", "其他收益：2025年 200；2024年 100",
    "年内盈利：2025年 14,000；2024年 9,600；同比变动 46%",
)), "财务摘要")
ACCOUNTS = _chunk(9, "\n".join((
    HONG_KONG, *HONG_KONG_REST.split("\n")[2:],
    "以下人士应占溢利：", "本公司拥有人：2025年 13,900,000；2024年 9,500,000",
    "归属于本公司普通股股东：", "的净利润：2025年 13,900,000；2024年 9,500,000",
)))


def _told(*bodies: str, before=(PROMISE,), accounts_too=True) -> list:
    """开头几段加上一张利润表，认到的几处。用文字报的几段写在 bodies 里。"""
    said = [_chunk(number, body, "业绩概要") for number, body in enumerate(bodies, 1)]
    return accounts.figures([*before, *said, *([ACCOUNTS] if accounts_too else [])])


def test_where_the_company_reports_what_it_took_in_and_what_it_made():
    # 开头那张摘要就够了，先看的几行里没有「其他收益」。
    [summary] = accounts.figures([PROMISE, SUMMARY, ACCOUNTS])
    assert summary.at == (1,) and [line.split("：")[0] for line in summary.lines] == ["收入", "经营盈利", "年内盈利"]
    # 没有摘要的，只有利润表。
    [books] = accounts.figures([PROMISE, ACCOUNTS])
    assert books.at == (1,) and [line.split("：")[0] for line in books.lines] == [
        "收益", "毛利", "经营溢利", "年内溢利╱（亏损）", "的净利润"]
    assert accounts.figures([PROMISE]) == accounts.figures([]) == []


def test_a_summary_in_words_is_checked_against_the_accounts():
    said = "• 净收入为人民币500亿元（70亿美元），同比增加25%。\n• 归属于公司股东的净利润为人民币139亿元（19亿美元）。"
    words, books = _told(said)
    assert words.at == (1,) and words.lines == ("收入为人民币500亿", "利润为人民币139亿") and books.at == (2,)
    english = (
        "· Total net revenues〔收入〕 for 2025 increased by 25.0% year over year to RMB50.0 billion (US$7.0 billion).\n"
        "· Net income〔净利润〕 attributable to Sample’s shareholders for 2025 was RMB13.9 billion."
    )
    assert [told.at for told in _told(english)] == [(1,), (2,)]
    # 一块业务的收入、调整过的利润、四舍五入以后差一点的，都对不上，看利润表。
    for wrong in (
        "核心新业务收入超过人民币110亿元，占收入的四成，利润环比增长28%至人民币28亿元。",
        "净收入为人民币500亿元。经调整净利润为人民币140亿元，非公认会计准则净利润为人民币139亿元。",
        "净收入为人民币499亿元，净利润为人民币139亿元。",
    ):
        assert [told.at for told in _told(wrong)] == [(2,)], wrong
    # 没有利润表可对的，照字面找。
    assert [told.at for told in _told("净收入为人民币499亿元，净利润为人民币139亿元。", accounts_too=False)] == [(1,)]


def test_revenue_and_profit_told_some_way_apart():
    sales = "2025年净营业收入为500亿元人民币。\n其中门店营业收入为400亿元人民币。"
    costs, profit = "销售及营销费用为90亿元人民币。", "2025年净利润为140亿元人民币。"
    first, _books = _told(sales, costs, profit)
    assert first.at == (1, 3) and first.lines == ("收入为500亿", "利润为140亿")
    # 前面标题里先提过一句的，取近的那一处；同一段里两样都有的，就那一段。
    assert _told("全年收入达500亿元人民币。", PROMISE["body"], sales, costs, profit)[0].at == (3, 5)
    assert _told("全年收入达500亿元人民币。", sales + profit)[0].at == (2,)
    # 太远的不算一处；这一段收在今年的利润上、下一段从收入讲起的，讲的不是同一年。
    assert [told.at for told in _told(sales, *[costs] * 9, profit)] == [(12,)]
    assert [told.at for told in _told(profit, sales)] == [(3,)]


def test_the_quarter_and_the_year_are_not_mixed():
    """先列第四季度、再列全年的摘要切成了两段；利润表里收入合计那一行没有名字，只有利润能对。"""
    quarter = "\n".join((
        "（截至12月31日止三个月）", "收入：2025年12月31日 15,000；2025年9月30日 13,000",
        "期内盈利：2025年12月31日 4,100；2025年9月30日 3,900",
        "（截至12月31日止年度）", "收入：2025年 50,000；2024年 40,000",
    ))
    year = "\n".join((
        "（接上表：截至12月31日止年度）", "经营盈利：2025年 18,000；2024年 12,500",
        "年内盈利：2025年 14,000；2024年 9,600",
    ))
    unnamed = _chunk(9, ACCOUNTS["body"].replace("收益：", "收益：\n"))
    assert "收入" not in accounts.rows(unnamed["body"])
    [summary] = accounts.figures([PROMISE, _chunk(1, quarter, "财务摘要"), _chunk(2, year, "财务摘要"), unnamed])
    assert summary.at == (1, 2) and [line.split("；")[0] for line in summary.lines] == [
        "收入：2025年 50,000", "经营盈利：2025年 18,000", "年内盈利：2025年 14,000"]


def test_the_whole_year_is_read_past_the_quarter_told_first():
    """第四季度和全年写在一份公告里，摘要先报第四季度：要一整年的，给后面全年的那几句。"""
    made = {"收益": ("15,000,000", "50,000,000"), "销售成本": ("(6,000,000)", "(20,000,000)"),
            "毛利": ("9,000,000", "30,000,000"), "所得税开支": ("(1,000,000)", "(4,200,000)"),
            "年内溢利": ("4,100,000", "14,000,000")}

    def books(*columns: int) -> dict:
        ended = "三个月", "年度"
        return _chunk(9, "\n".join(("（人民币千元）", *(
            f"{name}：" + "；".join(f"截至2025年12月31日止{ended[at]} {told[at]}" for at in columns)
            for name, told in made.items()))))

    quarter = "2025年第四季度净收入为人民币150亿元。\n2025年第四季度净利润为人民币41亿元。"
    year = "2025年全年净收入为人民币500亿元。\n2025年全年净利润为人民币140亿元。"
    told = [_chunk(1, quarter, "业绩概要"), _chunk(2, year, "业绩概要")]
    # 季度、全年并排列在一张表里的，和一样一张表的。
    for tables in ([books(0, 1)], [books(0), books(1)]):
        assert accounts.figures([*told, *tables])[0].lines == ("收入为人民币150亿", "利润为人民币41亿")
        [whole] = accounts.figures([*told, *tables], longer=True)
        assert whole.at == (1,) and whole.lines == ("收入为人民币500亿", "利润为人民币140亿")
        # 摘要里没报全年的，照旧。
        assert accounts.figures([told[0], *tables], longer=True)[0].at == (0,)


@pytest.mark.parametrize("body", [
    "2026年第三季度每股收益为7.54元，其他收益净额为12亿元，经营利润率为6%，毛利率由36.7%升到37.3%。",
    "（人民币百万元）\n利息收入：2026年 90\n其他收益：2026年 10\n未分配利润：2026年 813,291",
    "（占收入的百分比）\n收入：2026年 100%；2025年 100%\n净利润：2026年 30%；2025年 38%",
    "经营利润为人民币28亿元，毛利润为人民币40亿元，收入增长主要由于门店增加。", "",
])
def test_other_income_margins_and_balances_are_not_the_main_figures(body):
    assert accounts.figures([_chunk(0, body, "经营摘要")]) == []
