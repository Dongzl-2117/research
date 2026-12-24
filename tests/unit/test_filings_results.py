"""只问整个公司的收入、利润、毛利率为什么变：公司自己在哪一句报这个数。哪几项让它变的见 test_filings_movers.py。公司和
数字都是编的。"""

import pytest

from researchlib.filings import accounts, results, row, topic

BOOKS = ("财务报表 › 合并利润表", "\n".join((
    "（人民币千元）",
    "收入：2026年 5,000,000；2025年 4,000,000",
    "营业成本：2026年 (3,000,000)；2025年 (2,600,000)",
    "毛利：2026年 2,000,000；2025年 1,400,000",
    "其他收入：2026年 30,000；2025年 20,000",
    "税前溢利：2026年 1,100,000；2025年 900,000",
    "所得税费用：2026年 (200,000)；2025年 (180,000)",
    "期内溢利：2026年 900,000；2025年 720,000",
)))
TITLE = "示例雨伞2026年第三季度报告"


def filing(*chunks: tuple[str, str], title: str = TITLE) -> list[dict]:
    return [{"ord": at, "title": title, "heading": heading, "body": body} for at, (heading, body) in enumerate(chunks)]


def tell(word: str, *chunks: tuple[str, str], title: str = TITLE, **how) -> tuple[str, list[str]] | None:
    """摆在最前面的那一句，和接着摆的几句。问的是为什么变。"""
    told = results.telling(filing(*chunks, title=title), results.names([(1.0, [word])]), longer=False, why=True, **how)
    return told and (told.near.strip(), [line.strip() for _at, line in told.more])


def test_only_questions_about_the_whole_company_are_read_this_way():
    assert "期内溢利" in results.names([(1.0, ["净利润"])]) and "收益" in results.names([(1.0, ["收入"])])
    assert not results.names([(1.0, ["存货"])]) and not results.names([(1.0, ["海外"]), (1.0, ["收入"])])
    assert results.instead([(1.0, ["毛利率"])]) and not results.instead([(1.0, ["净利率"])])


@pytest.mark.parametrize(("word", "others", "it"), [
    ("收入", "其他收入为人民币 0.3 亿元，同比增长 50.0%，主要由于政府补助。智能雨伞收入同比增长 31%，主要由于新品。",
     "收入为人民币 50 亿元，同比增长 25%，主要由于新开了门店。"),
    ("净利润", "来自联营公司的溢利同比增长 40%，主要由于它新开了门店。经调整净利润同比增长 22%，主要由于新开了门店。",
     "期内溢利为人民币 9 亿元，同比增长 25%，主要由于新开了门店。"),
    ("收入", "收入成本同比增长 15.4%，主要由于卖得多了。收入确认的时点没有变，因为合同没有变。",
     "我们的收入由去年同期的人民币 40 亿元增加至人民币 50 亿元，主要由于新开了门店。"),
    ("利润", "儿童雨伞的经营利润同比增长 60%，主要由于卖得贵了。",
     "利润总额同比增长 22.2%，主要由于新开了门店。"),
])
def test_the_whole_company_is_known_by_its_figures(word, others, it):
    """写着的数和利润表上的一样，或者是那一行两个数差百分之几，才是整个公司的。哪一句在前都一样。"""
    assert tell(word, BOOKS, ("业务回顾", others), ("业务回顾", it)) == (it, [])
    assert tell(word, ("业务回顾", it), ("业务回顾", others), BOOKS) == (it, [])
    assert tell(word, BOOKS, ("业务回顾", f"{others}{it}")) == (it, [])


def test_english_filings_name_the_part_before_or_after():
    books = ("Financial statements › Consolidated statements of income〔利润表〕", "\n".join((
        "（In millions）",
        "Total revenue〔收入合计〕：2026 $50,120；2025 $40,100",
        "Cost of revenue〔营业成本〕：2026 30,000；2025 26,000",
        "Gross profit〔毛利〕：2026 20,120；2025 14,100",
        "Income tax expense〔所得税费用〕：2026 2,000；2025 1,800",
        "Net income〔净利润〕：2026 $8,204；2025 $9,902")))
    title = "Umbrella Example 2026年第三季度报告"
    parts = ("Online revenue increased 25% due to more visits. Revenue from Europe increased 25% due to new stores. "
             "In Repairs, revenue increased 25% due to storms. ")
    whole = "Revenue increased $10.0 billion, or 25%, due to new stores."
    assert tell("收入", books, ("MD&A", parts + whole), title=title) == (whole, [])
    # 两位数的常常碰巧对上，涨了几成也要对得上。
    part = "Net income was $8.2 billion, up 20%, reflecting lower costs."
    whole = "Net income was $8.2 billion, down 17%, reflecting higher rent."
    assert tell("净利润", books, ("Retail segment", part), ("Overview", whole), title=title)[0] == whole
    # 差得一样多是碰巧，前面写的总数对不上。
    part = "Revenue was $17.3 billion, up $10.0 billion, due to new stores."
    whole = "Revenue increased $10.0 billion, or 25%, due to more visits."
    assert tell("收入", books, ("Retail segment", part), ("Overview", whole), title=title) == (whole, [])


@pytest.mark.parametrize("said", [
    "Net cash from operating activities was $10.1 billion, as compared to net income of $8,204 million, due to timing.",
    "Net income in 2026 included an after-tax gain of approximately $8.2 billion, due to the sale of a stake.",
])
def test_figures_of_something_else_in_the_same_sentence(said):
    """和净利润比的是现金流；净利润后面写的是其中一笔。"""
    books = ("Financial statements › Consolidated statements of income〔利润表〕", "\n".join((
        "（In millions）", "Total revenue〔收入合计〕：2026 $50,120；2025 $40,100",
        "Net income〔净利润〕：2026 $8,204；2025 $9,902")))
    chunks = filing(books, ("Overview", said), title="Umbrella Example 2026年第三季度报告")
    names = results.names([(1.0, ["净利润"])])
    assert not results.Results.of(names, chunks, accounts.booked(chunks)).itself(said)


ODD = BOOKS[0], BOOKS[1].replace("5,000,000；2025年 4,000,000", "5,210,000；2025年 4,130,000").replace(
    "900,000；2025年 720,000", "912,000；2025年 733,000")


def test_a_bare_figure_is_no_better_than_the_statement():
    """只写了这一期是多少的，不如利润表里的一行，两年都有；写了去年是多少的先摆。"""
    row_of_it = "收入：2026年 5,210,000；2025年 4,130,000"
    assert tell("收入", ODD, ("业务回顾", "收入为人民币 52.1 亿元。")) == (row_of_it, [])
    both = "2026年第三季度的收入为人民币52.1亿元，而2025年第三季度的收入为人民币41.3亿元。"
    assert tell("收入", ODD, ("业务回顾", both)) == (both, [])


def test_the_part_of_a_sentence_that_reports_it():
    """「实现营业总收入……，净利润……，同比下降」：前面收入那几个数不要，前面没写数的连着哪一期一起要。"""
    chunks = filing(ODD)
    own = results.Results.of(results.names([(1.0, ["净利润"])]), chunks, accounts.booked(chunks)).own
    said = "本季实现收入人民币 52.1 亿元，净利润 9.12 亿元，同比增长 24%。"
    assert own(said) == "元，净利润 9.12 亿元，同比增长 24%。"
    first = "本季度净利润为人民币 9.12 亿元。"
    assert own(first) == first and own("儿童雨伞卖了人民币 9.12 亿元。") == ""


def test_another_place_that_explains_the_total_itself_goes_alone():
    total = "期内溢利为人民币 9 亿元，同比增长 25%。"
    own = "期内溢利率上升 1.0 个百分点，主要归因于一次性的搬迁补偿。"
    rent = "租金开支由去年同期的人民币 3 亿元减少至人民币 2 亿元，主要由于关了旧店。"
    told = "期内溢利同比增长 25%，主要归因于一次性的搬迁补偿。"
    assert tell("净利润", BOOKS, ("业务回顾", rent), ("业务回顾", f"{total}\n{told}")) == (told, [])
    # 写的是利润率的也算：安踏写「股东应占溢利率上升 3.6 个百分点，主要归因于……」。
    assert tell("净利润", BOOKS, ("业务回顾", rent), ("业务回顾", total), ("业务回顾", own)) == (total, [own])


def test_a_rate_that_is_not_growth_does_not_decide_whose_it_is():
    """「净利率为 18%」不是涨了几成。"""
    said = "期内溢利为人民币 90 亿元，净利率为 18%，主要由于新开了门店。"
    books = BOOKS[0], BOOKS[1].replace("900,000；2025年 720,000", "9,000,000；2025年 7,200,000")
    assert tell("净利润", books, ("业务回顾", said)) == (said, [])


def test_no_gross_margin_reported_is_answered_by_the_cost_of_sales():
    """京东、美团不报毛利率：营业成本多少、占收入几成，两样各为什么变，连着摆。"""
    names = results.instead([(1.0, ["毛利率"])])[0]
    said = ["营业成本由去年同期的人民币 26 亿元增加至人民币 30 亿元，占收入百分比由 65.0% 减少至 60.0%。",
            "金额的增加主要由于卖得多了。", "营业成本占收入百分比减少主要由于换了便宜的伞骨。", "门店增加至 900 家。"]
    chunks = filing(BOOKS, ("管理层讨论与分析 › 营业成本", "".join(said)))
    told = results.telling(chunks, names, longer=False, why=True)
    assert [line for _at, line in told.more] == said[:3] and told.explained
    assert results.MARGIN.search("毛利率为 60.9%") and results.MARGIN.search("雨伞：营业收入 30；毛利率（%） 91.23")
    assert not results.MARGIN.search("我们会继续提高毛利率。")


def test_a_plain_question_starts_from_the_figure():
    """没问为什么的，先摆写着多少的那一句，讲原因、没写数的那一句分再高也在后面。"""
    figure = "营业成本由去年同期的人民币 26 亿元增加至人民币 30 亿元，占收入百分比由 65.0% 减少至 60.0%。"
    why = "营业成本占收入百分比减少主要由于换了便宜的包装。"
    chunks = filing(BOOKS, ("成本及开支", figure + why))
    costs = results.instead([(1.0, ["毛利率"])])
    assert results.costing(chunks, costs, longer=False, why=False).near == figure
    told = results.costing(chunks, costs, longer=False, why=True)
    assert [line for _at, line in told.more] == [figure, why]


def test_the_reason_written_in_a_note_under_the_table_is_found():
    """「-37.68%（注1）」「变动原因 注1」：原因写在表下面的「注1：……」里，常常在下一段。"""
    changes = "一、主要财务数据 › （三）变动的情况及原因"
    rows = ["营业收入（元）：本期 5,000,000；同比 25.00%（注1）；年初至今 9,000,000；同比 7.25%",
            "归属于上市公司股东的净利润（元）：本期 900,000；同比 25.00%（注1）；年初至今 1,500,000；同比 9.98%（注2）"]
    notes = ["注1：因新开了门店，收入利润同比上升。", "注 2：主要系上年同期基数较低。", "注3：数字经过四舍五入。"]
    goes_on = "\n".join(["（接上表）", *notes])
    chunks = [BOOKS, (changes, "\n".join(rows)), (changes, goes_on), ("（二）财务报表", "注1：主要系另一张表。")]
    assert tell("收入", *chunks) == (rows[0], notes[:1])
    assert tell("净利润", *chunks) == (rows[1], notes[:2])
    # 别的项目也一样；注里没说原因的，标题换了的，不算。
    spent = ["销售费用：本期 632；上期 349；变动原因 注1", "管理费用：本期 150；上期 171；变动原因 注3", *notes]
    groups = topic.named([(1.0, ["销售费用"])], "销售费用")
    told = topic.telling(filing((changes, "\n".join(spent))), groups, why=True)
    assert told.near == spent[0] and told.explained and [line for _at, line in told.more] == notes[:1]
    assert not topic.noted(filing((changes, "\n".join(spent))), 0, spent[1])
    assert not topic.noted(filing((changes, spent[0]), ("（二）财务报表", notes[0])), 0, spent[0])


def test_a_rate_the_statement_itself_gives_is_the_company_s():
    """A 股的季报里，归母净利润只写这一期是多少、同比百分之几，不写去年的数。"""
    figures = ("主要会计数据", "归属于上市公司股东的净利润（元）：本报告期 225,641；本报告期比上年同期增减 31.05%；"
               "年初至报告期末 900,000；年初至报告期末比上年同期增减 25.00%")
    said = "归属于上市公司股东的净利润同比增长 31.05%，主要由于新开了门店。"
    assert tell("净利润", BOOKS, figures, ("业务回顾", said)) == (said, [])


def test_saying_it_is_the_whole_company_s_does_not_push_the_figure_back():
    first = "Our consolidated gross profit in Q3 2026 increased by $1.9 billion, or 37%, driven by higher revenue."
    chunks = filing(("Results › Gross profit", f"{first} Gross profit also benefited from lower costs of $1 billion."))
    assert topic.telling(chunks, topic.named([(1.0, ["毛利"])], "毛利")).near.strip() == first


def test_the_reason_for_a_change_from_last_quarter_is_not_one_from_last_year():
    """携程：净利润先和去年同期比，后面一句讲的是比上一季为什么少了。和去年比的原因照收。"""
    said = "期内溢利为人民币 9 亿元，去年同期为人民币 7.2 亿元。"
    for why, explained in (("环比下降主要由于旺季过去了。", False), ("同比增长主要由于新开了门店。", True)):
        told = results.telling(
            filing(BOOKS, ("业务回顾", said + why)), results.names([(1.0, ["净利润"])]), longer=False, why=True)
        assert (told.near.strip(), told.explained, told.more) == (said, explained, ())


def test_only_a_question_about_profit_can_mean_either_of_two():
    """问「利润」先看经营利润，它没往那边变的再看净利润；写明了是哪一个的不换。"""
    def net(word: str) -> bool:
        return "期内溢利" in results.net(results.names([(1.0, [word])]))

    assert net("利润") and not any(net(word) for word in ("净利润", "经营利润", "收入", "毛利率", "所得税"))


def test_income_tax_is_the_one_in_the_statement():
    own = "所得税费用由去年同期的人民币 1.8 亿元增加至人民币 2.0 亿元，主要由于利润增加。"
    part = "儿童雨伞的所得税费用同比增加 60%，主要由于税率提高。"
    assert tell("所得税", ("业务回顾", part), ("管理层讨论与分析 › 所得税费用", own), BOOKS) == (own, [own])
    # 没写增减、写着去年同期是多少的，比报表里的一行先摆。「企业所得税」就是它。
    for whose in ("公司确认的所得税", "的企业所得税"):
        then = f"2026年第三季度{whose}费用为人民币 2.0 亿元，去年同期为人民币 1.8 亿元。"
        assert tell("所得税", BOOKS, ("业务回顾", then)) == (then, [then])
    # 一样的数，专门讲它的那一节先摆。
    section = "所得税费用：2026年 200,000；2025年 180,000；变动 11%\n税率：2026年 18%；2025年 20%"
    chunks = filing(BOOKS, ("管理层讨论与分析 › 所得税费用", section))
    assert results.telling(chunks, results.names([(1.0, ["所得税"])]), longer=False, why=False).at == 1


def test_which_line_of_the_income_statement_a_row_is():
    for line, kind in (
        ("收入：2026年 5,000", {"收入"}), ("营业成本：2026年 3,000", {"成本"}), ("毛利：2026年 2,000", {"毛利"}),
        ("经营溢利：2026年 1,000", {"经营利润"}), ("除税前溢利：2026年 900", {"税前利润"}),
        ("利润总额：2026年 900", {"税前利润"}), ("本公司拥有人应占：2026年 700", {"利润"}),
        ("Net income〔净利润〕：2026 700", {"利润"}), ("减：所得税费用：2026年 200", {"税"}),
        # 联营公司的损益写在税后的，税前那一行写一长串。
        ("除所得税支出及于联营公司利润╱（亏损）中的权益之前的利润╱（亏损）：2026年 900", {"税前利润"}),
        ("扣除所得税及权益法核算的投资损益前的利润：2026年 900", {"税前利润"}),
        ("除所得税收益（开支）和权益法核算的投资收益前亏损：2026年 (900)", {"税前利润"}),
        ("递延所得税资产：2026年 30", set()), ("其他收入：2026年 30", set()), ("存货：2026年 30", set()),
    ):
        assert accounts.kinds(line) == kind, line
    booked = accounts.booked(filing(BOOKS, ("主要会计数据", "营业收入：本报告期 1,800,000；年初至报告期末 5,000,000")))
    assert set(booked["收入"]) == {("5,000,000", "4,000,000"), ("1,800,000", "5,000,000")}


@pytest.mark.parametrize("line", [
    "股东应占溢利率：2026年 16.5%；2025年 13.0%；变动 ▲3.5",
    "毛利率：本期 25.1%；上期 27.0%；变动 -1.9个百分点", "净息差：2026年 1.50%；2025年 1.80%；变动 -30基点",
    "雨伞毛利率：2026年 25.1%；2025年 25.0%；变动 稳定", "每股盈利：2026年 3.84元；2025年 3.10元",
    "Other income：2026 $12；2025 $1；变动 Not meaningful",
    "营业收入：本期 444；同比 -37.68%（注1）；年初至今 3,285（注）",
    "雨伞毛利率：2026年 25.1%；2025年 25.3%；百分比变动 同比 (0.2)个百分点",
])
def test_cells_that_are_signs_words_or_units(line):
    cells = row(line)
    assert cells is not None and len(cells.values) == line.count("；") + 1
