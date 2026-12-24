"""哪几项让整个公司的收入、利润变了：一句话、一行表各让利润多了多少，摆哪几项；读者问涨还是问跌，这一份往哪边变了。
公司和数字都是编的。"""

import pytest

from researchlib import retrieval
from researchlib.filings import accounts, movers, results, row
from researchlib.filings.topic import Told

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
ENGLISH_BOOKS = ("Financial statements › Consolidated statements of income〔利润表〕", "\n".join((
    "（In millions）",
    "Total revenue〔收入合计〕：2026 $5,000；2025 $4,000",
    "Cost of revenue〔营业成本〕：2026 3,000；2025 2,600",
    "Income before taxes〔税前利润〕：2026 1,100；2025 900",
    "Income tax expense〔所得税费用〕：2026 330；2025 180",
    "Net income〔净利润〕：2026 $770；2025 $720")))
# 经营溢利多了 3 亿，期内溢利少了 3.2 亿：亏在手里的股票上。
APART = (BOOKS[0], "\n".join((
    "（人民币千元）",
    "收入：2026年 5,000,000；2025年 4,000,000",
    "营业成本：2026年 (3,000,000)；2025年 (2,600,000)",
    "经营溢利：2026年 1,200,000；2025年 900,000",
    "其他收入/（费用）：",
    "投资（损失）/收益，净值：2026年 (500,000)；2025年 100,000",
    "利息开支：2026年 (40,000)；2025年 (30,000)",
    "所得税前溢利：2026年 660,000；2025年 970,000",
    "所得税费用：2026年 (160,000)；2025年 (150,000)",
    "期内溢利：2026年 500,000；2025年 820,000",
)))
QUARTER, YEAR = "示例雨伞2026年第三季度报告", "示例雨伞2026年年度报告"
REVIEW = "管理层讨论与分析"


def booked(last: str) -> tuple[str, str]:
    """利润表，最后一行换成 last。"""
    return BOOKS[0], BOOKS[1].rpartition("\n")[0] + "\n" + last


def filing(*chunks: tuple[str, str], title: str = QUARTER) -> list[dict]:
    return [{"ord": at, "title": title, "heading": heading, "body": body} for at, (heading, body) in enumerate(chunks)]


def moved(*chunks: tuple[str, str], title: str = QUARTER, span: str = "") -> list[tuple[str, float]]:
    """这几段里的各项，各是怎么说的、让利润多了几亿元。"""
    rows = filing(*chunks, title=title)
    return [(one.said[-1][1].strip(), round(one.by / 1e8, 2)) for one in movers.told(rows, movers._Rows(rows, span))]


def by(said: str, *above: tuple[str, str], **how) -> float | None:
    """这一句说的那一项让利润多了几亿元，没认出来是 None。"""
    found = [amount for _said, amount in moved(*above, (REVIEW, said), **how)]
    assert len(found) < 2
    return found[0] if found else None


def tell(word: str, *chunks: tuple[str, str], title: str = QUARTER) -> tuple[str, list[str]]:
    """问整个公司的这个数为什么变：摆在最前面的那一句，接着摆的几句。"""
    told = results.telling(filing(*chunks, title=title), results.names([(1.0, [word])]), longer=False, why=True)
    return told.near.strip(), [line.strip() for _at, line in told.more]


@pytest.mark.parametrize(("said", "amount"), [
    ("研发费用由去年同期的人民币 30 亿元增加至人民币 45 亿元，主要由于招了人。", -15),
    ("研发费用为人民币 45 亿元，去年同期为人民币 30 亿元，主要由于招了人。", -15),
    ("研发费用同比增加人民币 15 亿元，至人民币 45 亿元，主要由于招了人。", -15),
    ("研发费用为人民币 45 亿元，同比增长 50%，主要由于招了人。", -15),
    ("研发费用为人民币 45 亿元，上一季度和去年同期分别为人民币 40 亿元和人民币 30 亿元，主要由于招了人。", -15),
    ("研发费用为人民币 45 亿元，而上季度为人民币 40 亿元，去年同期为 30 亿元，主要由于招了人。", -15),
    ("投资由去年同期的亏损人民币 2 亿元变为收益人民币 3 亿元，主要由于股价上升。", 5),
    ("利润总额为人民币 -5 亿元，同比减少 150%，主要由于旧款停产。", -15),
    ("Marketing expenses increased $726 million, or 20%, primarily due to more advertising.", -7.26),
    ("The increase in marketing expenses of $726 million, to $4.4 billion in 2026 from $3.6 billion in 2025, was"
     " primarily due to more advertising.", -7.26),
    ("Interest income was $1.2 billion and $0.9 billion in 2026 and 2025, respectively, due to higher rates.", 3),
    ("Other income (expense), net was $1.5 billion compared to $1.0 billion in the same period of 2025, primarily"
     " due to gains on an investment.", 5),
    ("The 2026 fair value gain increased by RMB31.9 billion (US$4.8 billion), primarily due to the share price.", 319),
])
def test_how_much_an_item_added_to_the_profit(said, amount):
    assert by(said) == amount


@pytest.mark.parametrize("said", [
    "2026年第三季度和去年同期的研发费用分别为人民币 40 亿元和人民币 30 亿元。",  # 没说为什么
    "研发费用由去年同期的人民币 30 亿元增加至人民币 45 亿元。由于上述原因，我们录得亏损。",
    "研发费用为人民币 45 亿元，环比增长 50%，主要由于招了人。",  # 只和上一季比
    "研发费用由2026年第二季度的人民币 30 亿元增加至2026年第三季度的人民币 45 亿元，主要由于招了人。",
    "研发费用由2025年第四季度的人民币 30 亿元增加至2026年第一季度的人民币 45 亿元，主要由于招了人。",
    "存货由去年末的人民币 30 亿元增加至人民币 45 亿元，主要由于备货。",  # 利润表上没有
    "经调整研发费用由去年同期的人民币 30 亿元增加至人民币 45 亿元，主要由于招了人。",
    "Cost of repair and spare parts revenue decreased $200 million, primarily due to fewer repairs.",  # 成本跟着收入变
    "Selling expenses were $3.0 billion for the three and nine months ended, compared to $2.0 billion.",
    "Operating income was $3.0 billion, compared to $2.0 billion, as a result of the factors described above.",
])
def test_what_says_no_reason_or_is_no_item_is_left_out(said):
    assert by(said) is None


def test_the_amount_is_taken_from_the_table_above_when_the_words_give_none():
    """苹果：「iPhone net sales increased during 2026 compared to 2025 due to …」，多了多少在上面的表里。表附在最后的
    （理想、蔚来）看利润表。"""
    table = ("合并利润表", "\n".join((
        "（In millions）", "Folding umbrellas：2026 $5,000；2025 $4,000", "Total net sales：2026 $9,000；2025 $7,500")))
    said = "Folding umbrellas net sales increased during 2026 compared to 2025 due to higher sales of the new model."
    assert by(said, table) == 10
    [(_said, amount)] = moved((REVIEW, "所得税费用较去年同期增加，主要由于利润增加。"), BOOKS)
    assert amount == -0.2
    # 表下面解释一列是怎么算的，不是在说它为什么变。
    defined = "Folding umbrellas net sales change refers to the increase in sales due to new stores."
    assert by(defined, table) is None


@pytest.mark.parametrize(("caption", "label", "amount"), [
    ("（人民币千元）", "研发费用", -0.01), ("（以百万计）", "研发费用", -10), ("", "研发费用", -10),
    ("（in thousands, except per share data）", "研发费用", -0.01), ("（人民币百万元，除每股数据外）", "研发费用", -10),
    ("（人民币千元）", "研发费用（元）", -0.00001),
])
def test_the_unit_is_the_one_the_table_or_the_row_says(caption, label, amount):
    """行名写的单位先算；都没写的，多半是百万。"""
    body = f"{caption}\n{label}：2026年 5,000；2025年 4,000；变动原因 主要由于招了人。".strip()
    rows = filing(("合并利润表", body))
    [one] = movers.told(rows, movers._Rows(rows))
    assert one.by / 1e8 == pytest.approx(amount)


@pytest.mark.parametrize(("line", "amount"), [
    # 说的都是年初到现在的，A 股的季报一行里两样都有。
    ("研发费用（亿元）：本报告期 9；本报告期比上年同期增减 -10%；年初至报告期末 30；年初至报告期末比上年同期增减 50%；"
     "原因 主要系招了人", -10),
    ("投资收益（亿元）：本期 -1；上期 3；变动原因 主要系联营公司亏损", -4),
    # 损失写成负数的，数大了是亏得多了；转回写成负数的反过来。
    ("资产减值损失（亿元）：本期 -5；上期 -2；变动原因 主要系存货跌价", -3),
    ("信用减值损失/（转回）（亿元）：本期 3；上期 -1；变动原因 主要系去年收回了欠款", -4),
    ("其他收益/（亏损）（亿元）：本期 3；上期 1；变动原因 主要系政府补助", 2),
])
def test_what_a_row_with_a_reason_says(line, amount):
    [(said, found)] = moved(("变动情况及原因", line))
    assert said == line and found == pytest.approx(amount)


def test_a_share_of_sales_is_counted_in_money():
    """「管理费用率为 4.0%，较同期增加 0.8 个百分点」：收入 50 亿元，花多了 0.4 亿元。成本跟着收入一起涨，说明不了多赚
    少赚，看它占收入几成。"""
    assert by("管理费用率为 4.0%，较去年同期增加 0.8 个百分点，主要由于搬了家。", BOOKS) == -0.4
    assert by("Marketing expenses as a percentage of revenue increased 100 basis points to 7.0%, primarily due to more"
              " advertising.", ENGLISH_BOOKS) == -0.5
    assert by("期内溢利率上升 1.0 个百分点，主要归因于一次性的搬迁补偿。", BOOKS) == 0.5
    assert by("儿童雨伞的毛利率上升 1.0 个百分点，主要归因于新品。", BOOKS) == 0.2  # 它的收入有多少不知道，往少里算
    grew = "营业成本由去年同期的人民币 26 亿元增加至人民币 30 亿元，主要由于卖得多了。"
    share = grew.replace("主要由于卖得多了", "占收入百分比由 65.0% 减少至 60.0%，主要由于换了便宜的伞骨")
    assert by(grew) is None and by(share, BOOKS) == 2.5
    # 比例在后面一句里，原因讲的是比例的。
    apart = grew.replace("，主要由于卖得多了", "") + "占收入百分比由 65.0% 减少至 60.0%，主要由于换了便宜的伞骨。"
    assert by(apart, BOOKS) == 2.5


def test_a_higher_tax_rate_is_counted_in_money():
    """税前利润 11 亿、9 亿美元，税率 20% 到 30%：多交了 1.1 亿美元。和法定税率比的不算。"""
    said = "The Company’s effective tax rate for 2026 was higher compared to 2025, primarily due to a one-time charge."
    assert by(said, ENGLISH_BOOKS, title="Umbrella Example 2026年年度报告") == -1.1
    assert by(said.replace("compared to 2025", "than the statutory rate"), ENGLISH_BOOKS) is None


def test_two_spans_told_with_one_reason():
    """特斯拉：一季的、前九个月的各写一句，「These increases were primarily due to」两期都是这个原因。"""
    said = ("Marketing expenses increased $100 million in the three months ended September 30, 2026. "
            "Marketing expenses increased $300 million in the nine months ended September 30, 2026. "
            "These increases were primarily due to more advertising.")
    assert [amount for _said, amount in moved((REVIEW, said))] == [-1, -3]
    # 两项合着写的，原因是后一项的。
    other = said.replace("Marketing expenses increased $100", "Interest expenses increased $100")
    assert [amount for _said, amount in moved((REVIEW, other))] == [-3]


def test_the_year_of_the_filing_and_the_span_that_was_told():
    """年报里 2025 年比 2024 年也讲一遍；季报里一季的、前九个月的各讲一遍：只摆和总数同一期的。"""
    total = "Net income increased 7% to $770 million."
    ago = "Marketing expenses increased $90 million from 2024 to 2025, primarily due to a sports sponsorship."
    now = "Interest income increased $60 million from 2025 to 2026, primarily due to more cash."
    told = tell("净利润", ENGLISH_BOOKS, (REVIEW, f"{total}\n{ago}\n{now}"), title="Umbrella Example 2026年年度报告")
    assert told == (total, [now])
    title = "Umbrella Example 2026年第三季度报告"
    quarter, longer = "Three months ended September 30, 2026", "Nine months ended September 30, 2026"
    rent = "Rent expenses decreased $40 million, primarily due to closed stores."
    sold = "Gains on investments increased $90 million, primarily due to the sale of a stake."
    for heading, other, said in ((quarter, longer, rent), (longer, quarter, sold)):
        chunks = (heading, total), (quarter, rent), (longer, sold)
        assert tell("净利润", ENGLISH_BOOKS, *chunks, title=title) == (total, [said]), other
    # 星巴克写「the three quarters ended」。
    chunks = (quarter, total), (quarter, rent), ("The three quarters ended September 27, 2026", sold)
    assert tell("净利润", ENGLISH_BOOKS, *chunks, title=title)[1] == [rent]


def test_a_total_told_without_a_reason_is_followed_by_what_moved_it_most():
    """只报了净利润多了多少的，接着摆让它多出来最多的三项，一项一句，照先后。让它少了的不摆；变得太少的不摆。"""
    total = "期内溢利为人民币 9 亿元，同比增长 25%。"
    items = {
        "毛利": "毛利由去年同期的人民币 14 亿元增加至人民币 17 亿元，主要由于雨伞卖得贵了。",
        "研发": "研发费用由去年同期的人民币 1 亿元增加至人民币 4 亿元，主要由于招了人。",
        "补助": "政府补助收益为人民币 0.35 亿元，同比增加人民币 0.05 亿元，主要由于新厂投产。",
        "投资": "投资收益为人民币 3 亿元，去年同期为人民币 1 亿元，主要由于卖了一家联营公司的股权。",
        "利息": "利息费用由去年同期的人民币 2 亿元减少至人民币 1 亿元，主要由于还了借款。",
        "存货": "存货由去年末的人民币 5 亿元增加至人民币 9 亿元，主要由于备货。",
    }
    review = (REVIEW, "\n".join(items.values()))
    assert tell("净利润", BOOKS, review, (f"{REVIEW} › 期内溢利", total)) == (
        total, [items["毛利"], items["投资"], items["利息"]])
    assert tell("净利润", BOOKS, (REVIEW, f"{items['补助']}\n{total}"))[1] == []
    # 净利润没怎么变、下面各项变得多的，多了的少了的都摆。
    flat = booked("期内溢利：2026年 900,000；2025年 880,000")
    total = "期内溢利为人民币 9.0 亿元，去年同期为人民币 8.8 亿元。"
    both = [items["毛利"], items["研发"]]
    assert tell("净利润", flat, (REVIEW, "\n".join((*both, total))))[1] == both


def test_what_goes_the_other_way_does_not_explain_it():
    """说了原因的几项都往反方向走，没说清它为什么变：只摆它，不拿涨的解释跌的。"""
    books = booked("期内溢利：2026年 400,000；2025年 720,000")
    total = "期内溢利为人民币 4 亿元，同比下降 44%。"
    rent = "租金开支由去年同期的人民币 3 亿元减少至人民币 2 亿元，主要由于关了旧店。"
    assert tell("净利润", books, (REVIEW, f"{rent}\n{total}")) == (total, [])
    paid = "员工开支由去年同期的人民币 3 亿元增加至人民币 5 亿元，主要由于涨了工资。"
    assert tell("净利润", books, (REVIEW, f"{rent}\n{paid}\n{total}")) == (total, [paid])


def rows_of(books: tuple[str, str], *names: str) -> list[str]:
    """利润表上叫这几个名字的几行。"""
    return [line for name in names for line in books[1].split("\n") if line.startswith(f"{name}：")]


def test_what_came_between_the_operating_and_the_net_profit():
    """谷歌：经营利润涨了三成，净利润跌了四分之一，亏在手里的股票上。摆这两行和中间让它跌得最多的一两行，照表里的先后，
    接着是公司怎么说这几行的；经营利润带着涨的，和它跌没有关系，不摆。"""
    total = "期内溢利为人民币 5 亿元，同比下降 39%。"
    lost = "投资净损失为人民币 5 亿元，去年同期为收益人民币 1 亿元，主要由于持有的上市公司股票跌价。"
    sold = "毛利由去年同期的人民币 14 亿元增加至人民币 20 亿元，主要由于雨伞卖得贵了。"
    between = rows_of(APART, "经营溢利", "投资（损失）/收益，净值", "期内溢利")
    assert tell("净利润", APART, (REVIEW, f"{sold}\n{lost}\n{total}")) == (total, [*between, lost])
    # 没有一句话报净利润的，摆的就是利润表上那一行。
    assert tell("净利润", APART, (REVIEW, f"{sold}\n{lost}")) == (between[-1], [*between, lost])
    # 没单独讲这一行，讲的是它上面那个小标题的，也是。
    group = "其他收入/（费用）的同比波动主要由于上市公司股票投资公允价值变动。"
    assert tell("净利润", APART, (REVIEW, f"{sold}\n{group}")) == (between[-1], [*between, group])
    assert tell("净利润", APART, (REVIEW, group.replace("同比", "环比"))) == (between[-1], between)


def test_the_operating_profit_that_carried_the_net_profit_needs_no_table():
    """净利润是经营利润带着走的，照旧只摆让它变得最多的几项。"""
    carried = (BOOKS[0], BOOKS[1].replace("其他收入：", "经营溢利：2026年 1,060,000；2025年 870,000\n其他收入："))
    total = "期内溢利为人民币 9 亿元，同比增长 25%。"
    rent = "租金开支由去年同期的人民币 3 亿元减少至人民币 2 亿元，主要由于关了旧店。"
    assert tell("净利润", carried, (REVIEW, f"{rent}\n{total}")) == (total, [rent])


def test_a_part_of_the_fall_that_the_operating_profit_explains():
    """两样都占一部分的（沃尔玛：经营利润、手里的股票都让净利润少了），几项还照旧摆，合起来不超过三项。"""
    books = (APART[0], APART[1].replace("经营溢利：2026年 1,200,000", "经营溢利：2026年 750,000").replace(
        "所得税前溢利：2026年 660,000", "所得税前溢利：2026年 210,000").replace(
        "所得税费用：2026年 (160,000)", "所得税费用：2026年 (60,000)").replace(
        "期内溢利：2026年 500,000", "期内溢利：2026年 150,000"))
    total = "期内溢利为人民币 1.5 亿元，同比下降 82%。"
    items = ["研发费用由去年同期的人民币 1 亿元增加至人民币 4 亿元，主要由于招了人。",
             "员工开支由去年同期的人民币 3 亿元增加至人民币 5 亿元，主要由于涨了工资。",
             "租金开支由去年同期的人民币 1 亿元增加至人民币 2.5 亿元，主要由于新开了门店。"]
    between = rows_of(books, "经营溢利", "投资（损失）/收益，净值", "期内溢利")
    assert tell("净利润", books, (REVIEW, "\n".join((*items, total)))) == (total, [*between, *items[:2]])


def test_a_subtotal_is_not_an_item_of_its_own():
    """「融资收入」「融资开支」下面又写「融资收入－净额」，「投资前亏损」也是合计：摆的是哪一项，公司讲的是合计也算。"""
    books = (APART[0], "\n".join((
        "（人民币千元）",
        "收入：2026年 5,000,000；2025年 4,000,000",
        "经营溢利：2026年 900,000；2025年 890,000",
        "融资收入：2026年 100,000；2025年 420,000",
        "融资开支：2026年 (30,000)；2025年 (40,000)",
        "融资收入－净额：2026年 70,000；2025年 380,000",
        "分占联营公司业绩前溢利：2026年 970,000；2025年 1,270,000",
        "所得税费用：2026年 (170,000)；2025年 (170,000)",
        "期内溢利：2026年 800,000；2025年 1,100,000")))
    said = "融资收入净额由去年同期的人民币 3.8 亿元减少至人民币 0.7 亿元，主要由于利率下降。"
    between = rows_of(books, "经营溢利", "融资收入", "期内溢利")
    assert tell("净利润", books, (REVIEW, said)) == (between[-1], [*between, said])
    rows = movers._Rows(filing(books), "季")
    [(held, total)] = rows.below(-3e8).between
    assert (held.line, total.line) == (between[1], *rows_of(books, "融资收入－净额"))


def test_the_way_is_read_from_the_row_that_is_shown():
    """网易：摆的一行在没写单位的调节表里，净利润是跌的。利润表里营业利润涨了，不能当成它涨了。"""
    apart = "期内溢利：2026年 690,000；2025年 860,000"
    chunks = filing(
        ("非公认会计准则的财务指标", apart), booked(f"经营溢利：2026年 1,200,000；2025年 900,000\n{apart}"))
    own = results.Results.of(results.names([(1.0, ["利润"])]), chunks, accounts.booked(chunks)).own
    told = Told(0, apart, 1.0, False)
    assert own("经营溢利：2026年 1,200,000；2025年 900,000")
    assert movers._whole(chunks, told, own, movers._Rows(chunks, "季")) / 1e8 == pytest.approx(-1.7)
    assert movers.way_of_whole(chunks, told, own) == -1


def test_what_sold_more_stands_in_when_no_cost_was_explained():
    """各项费用没说原因的，看哪一块多卖了：说整个公司收入的，按毛利率折成多赚了多少。"""
    total = "期内溢利为人民币 9 亿元，同比增长 25%。"
    sales = "收入由去年同期的人民币 40 亿元增加至人民币 50 亿元，主要由于新开了门店。"
    assert tell("净利润", BOOKS, (REVIEW, f"{sales}\n{total}")) == (total, [sales])
    child = "儿童雨伞收入由去年同期的人民币 10 亿元增加至人民币 18 亿元，主要由于新品卖得好。"
    assert tell("净利润", BOOKS, (REVIEW, f"{child}\n{total}")) == (total, [child])


def test_what_sold_more_is_what_moved_the_revenue():
    """问收入的，摆的是卖得多了的哪几样；原因里已经说了是哪一项带动的，接着摆那一项自己的原因。"""
    total = "收入为人民币 50 亿元，同比增长 25%，主要由于儿童雨伞的收入增加。"
    sold = ["儿童雨伞收入由去年同期的人民币 10 亿元增加至人民币 18 亿元，主要由于新品卖得好。",
            "维修服务收入由去年同期的人民币 1 亿元增加至人民币 3 亿元，主要由于门店多了。"]
    rent = "租金开支由去年同期的人民币 3 亿元减少至人民币 2 亿元，主要由于关了旧店。"
    told = tell("收入", BOOKS, (REVIEW, rent), ("业务回顾", "\n".join(sold)), ("业务回顾", total))
    assert told == (total, [total, *sold])


def test_the_same_item_told_again_is_shown_once():
    """「Research and development (“R&D”) expenses」和「R&D expenses」是同一项，写占收入几成的也是。"""
    first = "Research and development (“R&D”) expenses decreased $100 million, primarily due to fewer staff."
    again = "R&D expenses decreased $90 million, or 9%, primarily due to fewer staff."
    share = "R&D expenses as a percentage of revenue decreased 150 basis points to 7.0%, primarily due to fewer staff."
    total = "Net income increased 7% to $770 million."
    title = "Umbrella Example 2026年第三季度报告"
    told = tell("净利润", ENGLISH_BOOKS, (REVIEW, "\n".join((first, again, share, total))), title=title)
    assert told == (total, [first])


def test_what_a_section_says_of_its_own_part_is_not_the_company_s():
    """一个地区一节、每节都讲一遍「Footwear revenues」：话里没写是哪个地区的，单拿出来会当成整个公司的。沃尔玛一块业务
    一节，标题是「Walmart U.S. Segment」。"""
    said = "Umbrella sales increased $300 million, or 10%, due to new stores."
    named = "Greater China umbrella sales increased $200 million, or 10%, due to new stores."

    def kept(*chunks: tuple[str, str]) -> list[str]:
        rows = filing(*chunks, title="Umbrella Example 2026年第三季度报告")
        return [one.said[-1][1].strip() for one in movers._whole_company(rows, movers.told(rows, movers._Rows(rows)))]

    assert kept(("Results › NORTH AMERICA › Sales", said), ("Results › GREATER CHINA › Sales", said),
                ("Results › GREATER CHINA › Sales", named)) == [named]
    assert kept(("Results › NORTH AMERICA › Sales", said), ("Results › GREATER CHINA › Sales", "No change.")) == [said]
    assert kept(("Results of Operations › Europe Segment", said), ("Results of Operations › Asia Segment", said)) == []


@pytest.mark.parametrize(("question", "way"), [
    ("耐克毛利率为什么下降", -1), ("存货为什么涨这么多", 1), ("净利润为什么变", 0), ("收入为什么变少了", -1),
    ("涨价以后利润为什么减少", -1), ("减值为什么增加", 1), ("收入增速为什么下降", 0), ("增长为什么放缓", 0),
    ("毛利率有升有降为什么", 0), ("利润是上升还是下降", 0), ("增值税为什么变", 0), ("亏损为什么扩大", 1),
    ("存货周转天数为什么变长", 1), ("应收账款周转天数为什么缩短", -1),
])
def test_which_way_the_reader_asks_about(question, way):
    assert movers.asked_way(question) == way


@pytest.mark.parametrize(("said", "form", "way"), [
    ("毛利率由去年同期的 40.0% 上升至 42.0%，主要由于换了便宜的伞骨。", "毛利率", 1),
    ("毛利率为 38.0%，去年同期为 40.0%。", "毛利率", -1),
    ("毛利率由2025年第三季度的 40.0% 变为2026年第三季度的 42.0%。", "毛利率", 1),
    ("毛利率为 38.0%，环比下降 2.0 个百分点。", "毛利率", 0),  # 只和上一季比
    ("毛利率较去年同期下降 2.0 个百分点，较上季度上升 1.0 个百分点。", "毛利率", -1),
    ("收入同比增长 10%，毛利率为 38.0%。", "毛利率", 0),  # 涨的是前面那一项
    ("毛利率为 38.0%，主要由于原材料价格上升。", "毛利率", 0),  # 涨的是原因里的
    ("毛利率下降，主要由于原材料价格上升。", "毛利率", -1),
    ("The decrease in gross margin was primarily due to higher discounts.", "gross margin", -1),
    ("Gross margin decreased 160 basis points to 40.2%, primarily due to higher discounts.", "gross margin", -1),
    ("Inventories〔存货〕 as of August 31, 2026 were $7.9 billion, up 2% from the prior year.", "inventories", 1),
])
def test_which_way_a_sentence_says_it_went(said, form, way):
    assert movers.way_in_words(said, [[form]]) == way


@pytest.mark.parametrize(("line", "form", "way"), [
    ("毛利率：2026年 39.3%；2025年 36.8%", "毛利率", 1),
    ("毛利率：2026年 36.8%；2025年 39.3%；增减 (2.5)个百分点", "毛利率", -1),
    ("雨伞：营业收入 30；毛利率 38.0%；毛利率比上年同期增减 -4.04%", "毛利率", -1),
    # 一季的、年初到现在的都有的：原因讲的是年初到现在的。
    ("销售费用：本报告期 100；本报告期比上年同期增减 -5.0%；年初至报告期末 400；年初至报告期末比上年同期增减 8.0%",
     "销售费用", 1),
    ("Selling expenses：Three months ended September 30, 2026 120；Three months ended September 30, 2025 100；"
     "Nine months ended September 30, 2026 300；Nine months ended September 30, 2025 310", "selling expenses", 1),
    ("营业成本：2026年 (4,643)；2025年 (4,541)", "营业成本", 1),  # 花出去的写成负数，花得多了
    ("营业成本：2026年 4,643；2024年 4,541", "营业成本", 0),
    # 哪一期的原因写在注里，看哪一期；两期都写了的，哪一边都答得上。
    ("营业收入：本期 444；本期比上年同期增减 -37%（注1）；年初至今 3,285；年初至今比上年同期增减 7%", "营业收入", -1),
    ("净利润：本期 95；本期比上年同期增减 -48%（注1）；年初至今 971；年初至今比上年同期增减 50%（注2）", "净利润", 0),
    ("存货：期末 900；期初 700", "存货", 1),
    # 去年的重列过，写着「调整前」「调整后」两个数：和调整后的比。
    ("营业成本：2026年 4,643；2025年 调整后 4,541；2025年 调整前 4,700；2024年 5,100", "营业成本", 1),
    ("营业成本：2026年 4,643；2025年 调整前 4,541；2025年 调整后 4,700；2024年 4,100", "营业成本", -1),
])
def test_which_way_a_row_says_it_went(line, form, way):
    told = Told(0, line, 1.0, False)
    assert row(line).values and movers.way(filing(("报表", line)), told, [[form]]) == way


@pytest.mark.parametrize(("said", "way"), [
    ("期内溢利为人民币 9 亿元，同比增长 25%。", 1),
    ("期内溢利同比增长 25.00%，扣除非经常性损益的净利润减少人民币 1.5 亿元。", 1),  # 接着报的是别的一项
    ("期内溢利由去年同期的人民币 7.2 亿元变为人民币 9 亿元。", 1),
    ("期内溢利为人民币 9 亿元，环比下降 3%。", 1),  # 和去年比的看利润表
    ("期内溢利由2025年第四季度的人民币 9.1 亿元下降1.1%至2026年第一季度的人民币 9 亿元。", 1),
])
def test_which_way_the_whole_company_went(said, way):
    chunks = filing(BOOKS, (REVIEW, said))
    names = results.names([(1.0, ["净利润"])])
    told = Told(1, said, 1.0, False)
    assert results.way(chunks, told, names) == way


def test_a_row_that_explains_both_ways_answers_either():
    """这一季跌、年初到现在涨，两期各有一条注：问哪一边都答得上，不再去看利润表。"""
    said = ("归属于上市公司股东的净利润（千元）：本报告期 210,000；本报告期比上年同期增减 -48.25%（注1）；"
            "年初至报告期末 900,000；年初至报告期末比上年同期增减 25.00%（注2）")
    names = results.names([(1.0, ["净利润"])])
    assert results.way(filing(("主要会计数据", said), BOOKS), Told(0, said, 1.0, False), names) == 0


@pytest.mark.parametrize(("line", "way"), [
    ("净亏损：2026年 500,000；2025年 800,000", 1), ("净亏损：2026年 (900,000)；2025年 (800,000)", -1),
    ("期内（亏损）╱溢利：2026年 (900,000)；2025年 800,000", -1), ("净利润：2026年 (500,000)；2025年 (800,000)", 1),
    ("净利润（净亏损以“－”号填列）：2026年 900,000；2025年 800,000", 1),
])
def test_losing_less_is_going_up(line, way):
    chunks = filing(booked(line))
    names = results.names([(1.0, ["净利润"])])
    assert results.way(chunks, Told(0, line, 1.0, False), names) == way


def test_without_a_gross_margin_the_cost_of_sales_says_which_way():
    """京东、美团不报毛利率：成本占收入几成多了，毛利率就低了。"""
    names = results.instead([(1.0, ["毛利率"])])[0]
    for now, way in (("60.0%", 1), ("67.0%", -1)):
        said = f"营业成本占收入百分比由去年同期的 65.0% 变为 {now}，主要由于换了供应商。"
        told = results.telling(filing(BOOKS, (f"{REVIEW} › 营业成本", said)), names, longer=False, why=True)
        assert results.margin_way(told) == way


def test_only_the_filings_that_are_shown_are_read_through():
    """往前几份里往另一边变的，不去翻整份财报找是哪几项带动的。"""
    def read(name, way=0, full=True):
        return retrieval._Read(1.5, lambda: (name, full), way)

    def unread(way=0):
        def never():
            raise AssertionError("用不着读完")
        return retrieval._Read(1.5, never, way)

    def shown(newest, *earlier, asked):
        return [one.shown for one in retrieval._further([newest], iter(earlier), asked)]

    assert shown(read("最近", -1), unread(-1), read("往前", 1), unread(1), asked=-1) == ["往前", "最近"]
    assert shown(read("最近", -1), unread(-1), unread(), asked=-1) == ["最近"]
    assert shown(read("最近", full=False), read("往前"), unread(), asked=0) == ["最近", "往前"]


def test_which_span_a_heading_speaks_of():
    assert movers.too_long("季", "Restructuring charges of $437 million", "Items Impacting the Nine Month Period")
    assert not movers.too_long("年", "Restructuring charges", "Nine months ended June 27, 2026")
    assert movers.quarterly("The quarter ended June 27, 2026 included charges of $0.8 billion")
    assert not movers.quarterly("Charges of $1.1 billion", "Nine months ended June 27, 2026")
