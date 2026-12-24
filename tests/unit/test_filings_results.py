"""只问整个公司的收入、利润、毛利率为什么变：公司自己在哪一句报这个数、哪几项让它变的。公司和数字都是编的。"""

import pytest

from researchlib.filings import accounts, movers, results, row, topic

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
    parts = "Online revenue increased 25% due to more visits. Revenue from Europe increased 25% due to new stores. "
    whole = "Revenue increased $10.0 billion, or 25%, due to new stores."
    assert tell("收入", books, ("MD&A", parts + whole), title=title) == (whole, [])
    # 两位数的常常碰巧对上，涨了几成也要对得上。
    part = "Net income was $8.2 billion, up 20%, reflecting lower costs."
    whole = "Net income was $8.2 billion, down 17%, reflecting higher rent."
    assert tell("净利润", books, ("Retail segment", part), ("Overview", whole), title=title)[0] == whole


def test_a_total_told_without_a_reason_is_followed_by_what_moved_it_most():
    """只报了净利润多了多少的，接着摆让它多出来最多的三项，一项一句，照先后。让它少了的不摆；净利润没怎么变、下面各项变得多的，
    多了的少了的都摆。"""
    total = "期内溢利为人民币 9 亿元，同比增长 25%。"
    items = {
        "毛利": "毛利由去年同期的人民币 14 亿元增加至人民币 17 亿元，主要由于雨伞卖得贵了。",
        "研发": "研发费用由去年同期的人民币 1 亿元增加至人民币 4 亿元，主要由于招了人。",
        "补助": "政府补助收益为人民币 0.3 亿元，同比增加人民币 0.1 亿元，主要由于新厂投产。",
        "投资": "投资收益为人民币 3 亿元，去年同期为人民币 1 亿元，主要由于卖了一家联营公司的股权。",
        "利息": "利息费用由去年同期的人民币 2 亿元减少至人民币 1 亿元，主要由于还了借款。",
        "存货": "存货由去年末的人民币 5 亿元增加至人民币 9 亿元，主要由于备货。",
    }
    review = ("管理层讨论与分析", "\n".join(items.values()))
    near, more = tell("净利润", BOOKS, review, ("管理层讨论与分析 › 期内溢利", total))
    assert near == total and more == [items["毛利"], items["投资"], items["利息"]]
    much = items["毛利"].replace("17", "20")
    assert tell("净利润", BOOKS, ("管理层讨论与分析", f"{much}\n{items['研发']}\n{total}"))[1] == [much, items["研发"]]
    # 问收入的，摆的是卖得多了的哪几样。
    total = "收入为人民币 50 亿元，同比增长 25%，主要由于儿童雨伞的收入增加。"
    sold = ["儿童雨伞收入由去年同期的人民币 10 亿元增加至人民币 18 亿元，主要由于新品卖得好。",
            "维修服务收入由去年同期的人民币 1 亿元增加至人民币 3 亿元，主要由于门店多了。"]
    assert tell("收入", BOOKS, review, ("业务回顾", "\n".join(sold)), ("业务回顾", total)) == (total, [total, *sold])


def test_another_place_that_explains_the_total_itself_goes_alone():
    total = "期内溢利为人民币 9 亿元，同比增长 25%。"
    own = "期内溢利率上升 1.0 个百分点，主要归因于一次性的搬迁补偿。"
    rent = "租金开支由去年同期的人民币 3 亿元减少至人民币 2 亿元，主要由于关了旧店。"
    told = "期内溢利同比增长 25%，主要归因于一次性的搬迁补偿。"
    assert tell("净利润", BOOKS, ("业务回顾", rent), ("业务回顾", f"{total}\n{told}")) == (told, [])
    # 写的是利润率的也算：安踏写「股东应占溢利率上升 3.6 个百分点，主要归因于……」。
    assert tell("净利润", BOOKS, ("业务回顾", rent), ("业务回顾", total), ("业务回顾", own)) == (total, [own])


def moved(said: str, heading: str = "管理层讨论与分析", above: str = "") -> list[tuple[str, float]]:
    """这一段话里的各项让利润多了几亿元。"""
    chunks = filing(("合并利润表", above), (heading, said)) if above else filing((heading, said))
    return [(one.name.strip(), round(one.by / 1e8, 2)) for one in movers.told(chunks)]


@pytest.mark.parametrize(("said", "by"), [
    ("研发费用由去年同期的人民币 30 亿元增加至人民币 45 亿元，主要由于招了人。", -15),
    ("研发费用为人民币 45 亿元，去年同期为人民币 30 亿元，主要由于招了人。", -15),
    ("研发费用同比增加人民币 15 亿元，至人民币 45 亿元，主要由于招了人。", -15),
    ("研发费用为人民币 45 亿元，同比增长 50%，主要由于招了人。", -15),
    ("2026年第二季度和去年同期的研发费用分别为人民币 40 亿元和人民币 30 亿元。", None),  # 没说为什么
    ("研发费用为人民币 45 亿元，环比增长 50%，主要由于招了人。", None),  # 只和上一季比
    ("投资由去年同期的亏损人民币 2 亿元变为收益人民币 3 亿元，主要由于股价上升。", 5),
    ("存货由去年末的人民币 30 亿元增加至人民币 45 亿元，主要由于备货。", None),  # 利润表上没有
    ("利润总额为人民币 -5 亿元，同比减少 150%，主要由于旧款停产。", -15),
    ("Marketing expenses increased $726 million, or 20%, primarily due to more advertising.", -7.26),
    ("Interest income was $1.2 billion and $0.9 billion in 2026 and 2025, respectively, due to higher rates.", 3),
    ("Selling expenses were $3.0 billion for the three and nine months ended, compared to $2.0 billion.", None),
])
def test_how_much_an_item_added_to_the_profit(said, by):
    assert [amount for _name, amount in moved(said)] == ([] if by is None else [by])


def test_the_amount_is_taken_from_the_table_above_when_the_words_give_none():
    """苹果：「iPhone net sales increased during 2026 compared to 2025 due to …」，多了多少在上面的表里。"""
    table = "（In millions）\nFolding umbrellas：2026 $5,000；2025 $4,000\nTotal net sales：2026 $9,000；2025 $7,500"
    said = "Folding umbrellas net sales increased during 2026 compared to 2025 due to higher sales of the new model."
    [(name, by)] = moved(said, above=table)
    assert name == said.partition(" due to")[0] and by == 10


def test_a_rate_that_is_not_growth_does_not_decide_whose_it_is():
    """「净利率为 18%」不是涨了几成。"""
    said = "期内溢利为人民币 90 亿元，净利率为 18%，主要由于新开了门店。"
    books = BOOKS[0], BOOKS[1].replace("900,000；2025年 720,000", "9,000,000；2025年 7,200,000")
    assert tell("净利润", books, ("业务回顾", said)) == (said, [])


def test_costs_that_grow_with_sales_say_nothing_about_the_profit():
    grew = "营业成本由去年同期的人民币 26 亿元增加至人民币 30 亿元，主要由于卖得多了。"
    share = grew.replace("主要由于卖得多了", "占收入百分比由 65.0% 减少至 60.0%，主要由于换了便宜的伞骨")
    assert moved(grew) == [] and [by for _name, by in moved(share)] == [-4]


def test_what_a_section_says_of_its_own_part_is_not_the_company_s():
    """一个地区一节、每节都讲一遍「Footwear revenues」：话里没写是哪个地区的，单拿出来会当成整个公司的。"""
    said = "Umbrella sales increased $300 million, or 10%, due to new stores."
    named = "Greater China umbrella sales increased $200 million, or 10%, due to new stores."
    title = "Umbrella Example 2026年第三季度报告"
    chunks = filing(
        ("Results › NORTH AMERICA › Sales", said), ("Results › GREATER CHINA › Sales", said),
        ("Results › GREATER CHINA › Sales", named), title=title)
    kept = movers._whole_company(chunks, movers.told(chunks))
    assert [one.said[-1][1].strip() for one in kept] == [named]
    alone = filing(
        ("Results › NORTH AMERICA › Sales", said), ("Results › GREATER CHINA › Sales", "No change."), title=title)
    assert len(movers._whole_company(alone, movers.told(alone))) == 1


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
])
def test_cells_that_are_signs_words_or_units(line):
    cells = row(line)
    assert cells is not None and len(cells.values) == line.count("；") + 1
