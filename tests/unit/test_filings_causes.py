"""收入、费用、净利润为什么变了：从财报的话里挑出讲原因的那半句，数和表上对不上的不要。公司和数字都是编的。"""

import pytest

from filing_samples import (
    CN_INCOME,
    CN_QUARTER,
    HK_INCOME,
    QUARTER,
    US_INCOME,
    US_QUARTER,
    chunks,
    reader,
    split,
)
from researchlib.filings import bridge, causes
from researchlib.filings.bridge import MARGIN, Item

# 雨伞 7 亿，去年 5 亿；雨衣 2.5 亿，去年 2.6 亿；其他 0.5 亿，去年 0.4 亿。
PARTS = split(("雨伞", 7, 5), ("雨衣业务", 2.5, 2.6), ("其他", 0.5, 0.4))
DISCUSSION = "管理层讨论及分析"


def part_reasons(*said: str, heading: str = DISCUSSION, parts=PARTS) -> dict[str, str]:
    return {name: why.text for name, why in causes.of_parts(chunks((heading, "\n".join(said))), parts).items()}


def test_only_the_half_that_says_why():
    assert part_reasons("雨伞收入由人民币5亿元增加40%至人民币7亿元，主要是由于雨季比去年长了一个月。") == {
        "雨伞": "主要是由于雨季比去年长了一个月。"}


def test_the_reason_in_the_next_sentence():
    assert part_reasons("雨伞的收入同比增长40%至人民币7亿元。该增长主要由于雨季比去年长。") == {
        "雨伞": "主要由于雨季比去年长。"}


def test_each_part_gets_its_own():
    assert part_reasons(
        "雨伞的收入同比增长40%，得益于新开了两百家店。雨衣业务的收入同比减少3.8%，主要由于一家大客户延后了订单。") == {
        "雨伞": "得益于新开了两百家店。", "雨衣业务": "主要由于一家大客户延后了订单。"}


@pytest.mark.parametrize(("said", "why"), [
    # 招商银行、伊利股份是接着上一句往下分的，安踏分条列的只取得到头一条。
    ("雨伞收入同比增长40%。其中，长柄伞收入同比增长50%，主要是雨季长；折叠伞收入同比增长20%，主要是降了价；",
     "长柄伞收入同比增长50%，主要是雨季长；折叠伞收入同比增长20%，主要是降了价"),
    ("雨伞的收入同比增长40%。其中因销量增加收入1.5亿元，因提价增加收入0.5亿元。",
     "因销量增加收入1.5亿元，因提价增加收入0.5亿元。"),
])
def test_what_joins_it_to_the_rest_of_the_page_is_left_out(said, why):
    assert part_reasons(said) == {"雨伞": why}


@pytest.mark.parametrize("said", [
    "雨伞的收入同比增长12%，主要由于新开了两百家店。",  # 不是表上的那段时间
    "雨伞的毛利同比增长40%，主要由于新开了两百家店。",  # 说的是毛利
    "雨伞的收入环比增长40%，主要由于新开了两百家店。",  # 和上一季比的
    "雨伞的收入同比增长40%至人民币7亿元。",  # 没说为什么
    "我们预计雨季会带来更多收入，主要由于气候变化。",
])
def test_nothing_when_it_is_about_something_else(said):
    assert part_reasons(said) == {}


def test_a_reason_from_the_cash_flow_section_is_not_taken():
    said = "雨伞的收入同比增长40%，主要由于新开了两百家店。"
    assert part_reasons(said, heading="流动资金及财务资源") == {}
    assert part_reasons(said)


def test_a_name_as_common_as_others_needs_revenue_right_after_it():
    assert part_reasons("其他国家的收入增加25%，主要由于汇率。") == {}
    assert part_reasons("其他收入增加25%，主要由于出租了一层仓库。") == {"其他": "主要由于出租了一层仓库。"}


def test_english_reports():
    parts = split(("Umbrellas", 7, 5), ("Raincoats", 3, 3.2))
    assert part_reasons(
        "Umbrellas revenue was $700 million, up 40% year-over-year driven by a longer rainy season.", parts=parts,
    ) == {"Umbrellas": "driven by a longer rainy season."}


def test_a_line_inside_a_part_is_not_the_part():
    """迪士尼：「Parks & Experiences merchandise, food and beverage revenue」是园内卖的商品和餐饮，别当成整个乐园。"""
    parts = split(("Umbrellas", 7, 5), ("Raincoats", 3, 3.2))
    why = "driven by a longer rainy season."
    assert part_reasons(f"Umbrellas repair and spare parts revenue grew, {why}", parts=parts) == {}
    for said in ("Umbrellas and Raincoats revenue both grew", "Umbrellas segment net revenue grew",
                 "Umbrellas recorded the largest absolute sales growth"):
        assert part_reasons(f"{said}, {why}", parts=parts) == {"Umbrellas": why}


def test_a_part_with_its_reasons_listed_below():
    parts = split(("Umbrellas", 7, 5), ("Raincoats", 3, 3.2))
    assert part_reasons(
        "Umbrellas revenue was $700 million, up 40% year-over-year, reflecting the net impact of:",
        "• higher sales in the rainy north, and", "• lower sales to hotels.", parts=parts,
    ) == {"Umbrellas": "higher sales in the rainy north"}


# —— 利润表上的一项、净利润 ——

HK, US = (bridge.read(book, book.ledger(), 3) for book in (reader(QUARTER, HK_INCOME), reader(US_QUARTER, US_INCOME)))


def item(whole: bridge.Bridge, name: str) -> Item:
    return next(one for one in whole.items if one.name.startswith(name))


def reasons(whole: bridge.Bridge, name: str, *said: str, heading: str = DISCUSSION) -> list[str]:
    found = causes.of_items(chunks((heading, "\n".join(said))), whole, [item(whole, name)], 2026)
    return [why.text for why in found.values()]


def test_why_an_expense_grew():
    for said in ("研发开支由人民币6,000万元增加至人民币1.2亿元，主要由于增聘了工程师。",
                 "研发开支同比增长100%。增长主要由于增聘了工程师。"):
        assert reasons(HK, "研发", said) == ["主要由于增聘了工程师。"]


def test_an_expense_of_one_segment_or_against_last_quarter_is_not_it():
    assert reasons(HK, "研发", "雨伞业务的研发开支增加15%，主要由于增聘了工程师。") == []
    assert reasons(HK, "研发", "研发开支环比增长100%，主要由于增聘了工程师。") == []


def test_why_the_margin_moved():
    said = "毛利率由去年同期的45.0%下降至40.0%，主要由于棉布涨价。"
    assert reasons(HK, MARGIN, said) == ["主要由于棉布涨价。"]
    assert reasons(HK, MARGIN, f"雨伞业务的{said}") == []  # 一块业务的


def test_the_margin_told_by_the_cost_of_revenue():
    """拼多多：讲的是营业成本为什么多了，写「The increase mainly came from」。"""
    assert reasons(
        US, MARGIN,
        "Total costs of revenues were $2,000 million, an increase of 33% from $1,500 million in the same quarter of "
        "2025. The increase mainly came from higher fulfilment fees and server costs.",
    ) == ["mainly came from higher fulfilment fees and server costs."]


def test_reasons_listed_below_a_colon():
    assert reasons(
        US, "Research",
        "Research and development expenses increased 80% to $900 million, primarily due to:",
        "• Higher headcount in our umbrella labs.", "• Depreciation.",
    ) == ["Higher headcount in our umbrella labs."]


def test_a_reason_split_into_smaller_ones_takes_the_first_of_those():
    """露露乐蒙：「an increase in head office costs of $88.5 million, comprised of:」，钱花在哪写在再下一行。"""
    lines = (
        "Research and development expenses increased 80% to $900 million, primarily due to:",
        "• an increase in head office costs of $300 million, comprised of:",
        "–an increase in lab costs of $200 million primarily due to a new wind tunnel; and",
        "–an increase in depreciation of $100 million.")
    assert reasons(US, "Research", *lines) == [
        "an increase in lab costs of $200 million primarily due to a new wind tunnel"]
    assert reasons(US, "Research", *lines[:2]) == []  # 下面没有了


def test_a_reason_for_last_years_number_is_kept_whole():
    """亚马逊：先讲去年那笔从哪来，再讲今年的。取讲今年的；只讲了去年的，整句留下，看得出说的是哪一年。"""
    lines = (
        "Provision for income taxes was $400 million and $300 million during Q3 2025 and Q3 2026.",
        "The charge of $400 million in Q3 2025 is primarily from a one-time levy on raincoats.",
        "The charge of $950 million for the nine months ended September 30, 2025 is primarily from the same levy.",
        "The charge of $300 million in Q3 2026 is primarily from taxes paid abroad.")
    assert reasons(US, "Provision", *lines) == ["primarily from taxes paid abroad."]
    assert reasons(US, "Provision", *lines[:3]) == [lines[1]]


def why_of(name: str, now: float, last: float, *said: str, heading: str = DISCUSSION, splits=()) -> list[str]:
    """编一份只有这一项的利润表，亿元：收入 10，去年 5。"""
    whole = bridge.Bridge(3, (10e8, 5e8), (1e8, 1e8), (one := Item(name, now * 1e8, last * 1e8, 0),))
    found = causes.of_items(chunks((heading, "\n".join(said))), whole, [one], 2026, splits)
    return [why.text for why in found.values()]


def test_what_explains_the_ratio_comes_before_what_explains_the_amount():
    """美团：钱数为什么多了、占收入几成为什么变了，分两句讲。毛利率要后一句，费用两样都行。"""
    cost = "收入成本由人民币4.4亿元增加36.4%至人民币6亿元，占收入百分比由55.0%增加5.0个百分点至60.0%。"
    amount, ratio = "金额的增加主要由于门店增多。", "收入成本占收入百分比增加主要由于棉布涨价。"
    assert reasons(HK, MARGIN, cost + amount + ratio) == ["主要由于棉布涨价。"]
    assert reasons(HK, MARGIN, cost + amount) == ["主要由于门店增多。"]
    assert reasons(HK, "研发", "研发开支由人民币6,000万元增加至人民币1.2亿元，占收入百分比由7.5%增加至12.0%。"
                               "金额及占收入百分比的增加主要由于增聘了工程师。") == ["主要由于增聘了工程师。"]
    # 阿里巴巴：先扣掉股权激励再讲。
    assert reasons(HK, MARGIN, f"{cost}若不考虑股权激励费用的影响，收入成本占收入的比例将从54.8%增加至59.7%，"
                               "主要是由于雨衣卖得多。") == ["主要是由于雨衣卖得多。"]


def test_a_higher_cost_does_not_explain_a_higher_margin():
    """谷歌：成本多了 11%，毛利率也高了，成本为什么多说明不了毛利率。这里毛利率从 40% 到 50%。"""
    cost = "收入成本由人民币3亿元增加至人民币5亿元，主要由于门店增多。"
    assert why_of(MARGIN, 5, 2, cost) == []
    assert why_of(MARGIN, 5, 2, f"{cost}收入成本占收入百分比减少主要由于棉布跌价。") == ["主要由于棉布跌价。"]
    # 讲毛利为什么多的，「收入增加」说明不了毛利率，讲到成本、结构的才算。
    gross = "毛利由人民币2亿元增加150%至人民币5亿元，主要由于"
    assert why_of(MARGIN, 5, 2, f"{gross}收入增加。") == []
    assert why_of(MARGIN, 5, 2, f"{gross}高毛利率的雨伞卖得多。") == ["主要由于高毛利率的雨伞卖得多。"]


def test_a_margin_written_without_decimals_or_without_figures():
    why = "primarily driven by a favorable product mix."
    # 超威半导体写整数：两年的都要对上。
    rounded = f"Gross margin was 50%% compared to %d%% for the prior year period, {why}"
    assert why_of(MARGIN, 4.98, 2.02, rounded % 40) == [why]
    assert why_of(MARGIN, 4.98, 2.02, rounded % 45) == []
    # 露露乐蒙、沃尔玛一个数也不写。
    for said in ("The increase in gross margin was", "Gross profit rate increased 1,000 basis points,"):
        assert why_of(MARGIN, 5, 2, f"{said} {why}") == [why]
        assert why_of(MARGIN, 5, 2, f"{said} {why}", heading="Segment Results › Umbrellas") == []
        assert why_of(MARGIN, 5, 2, f"{said} {why}", heading="Nine months ended September 30, 2026") == []
    assert why_of(MARGIN, 5, 2, f"The decrease in gross margin was {why}") == []  # 方向不对
    # 奈飞：「The decrease in cost of revenues was primarily due to ……」。
    said = "The decrease in cost of revenues was primarily due to a one-time tax on umbrellas last year."
    assert why_of(MARGIN, 8, 2, said) == ["primarily due to a one-time tax on umbrellas last year."]
    assert why_of(MARGIN, 5, 2, said) == []  # 成本多了


def test_the_margin_told_business_by_business():
    """小米：不讲整个公司的，一块业务一块业务地讲。要拉得最多的那一块，整句留下，看得出是哪一块。"""
    umbrellas = "雨伞业务毛利率由2025年第三季度的50.0%下降至2026年第三季度的42.0%，主要由于棉布涨价。"
    raincoats = "雨衣业务毛利率由2025年第三季度的40.0%下降至2026年第三季度的30.0%，主要由于拉链涨价。"
    parts = (split(("雨伞", 7, 3), ("雨衣业务", 3, 2)),)
    assert why_of(MARGIN, 4, 2.5, raincoats + umbrellas, splits=parts) == [umbrellas]
    assert why_of(MARGIN, 4, 2.5, raincoats + umbrellas) == []
    assert why_of(MARGIN, 4, 1.5, raincoats + umbrellas, splits=parts) == []  # 整个公司的高了
    last_quarter = umbrellas.replace("2025年第三季度", "2026年第二季度")
    assert why_of(MARGIN, 4, 2.5, last_quarter, splits=parts) == []


def test_against_last_quarter_and_last_year_in_one_sentence():
    """百度：环比、同比各讲一遍原因，要同比的。"""
    said = "研发开支为人民币1.2亿元，环比减少3%，主要是由于一个项目收尾，同比增长100%，主要是由于增聘了工程师。"
    assert reasons(HK, "研发", said) == ["主要是由于增聘了工程师。"]


def test_a_name_that_already_sounds_like_a_reason():
    """星巴克：这一项就叫「Net gain resulting from divestiture of certain operations」。"""
    name = "Net gain resulting from divestiture of certain stores"
    said = f"{name} was $500.0 million, due to the sale of our northern stores."
    assert why_of(name, 5, 0, said) == ["due to the sale of our northern stores."]


def test_interest_income_is_not_interest_expense():
    why = "primarily due to higher rates."
    said = f"increased $200 million to $300 million, {why}"
    for name, itself, other in (("Interest expense", "Interest expense", "Interest income"),
                                ("Total operating expenses", "Operating expenses", "Operating income")):
        assert why_of(name, -3, -1, f"{itself} {said}") == [why]
        assert why_of(name, -3, -1, f"{other} {said}") == []


def test_an_item_told_as_a_share_of_sales():
    """海尔智家：讲的是费用率。占收入几成、差几个百分点都对得上才算。"""
    said = "研发开支率为12.0%，较2025年同期增加4.5个百分点，主要系增聘了工程师。"
    assert reasons(HK, "研发", said) == ["主要系增聘了工程师。"]
    assert reasons(HK, "研发", said.replace("12.0%", "11.0%")) == []
    assert reasons(HK, "研发", said.replace("4.5个", "3.5个")) == []


def test_reasons_without_a_because():
    """泡泡玛特「其中(1)受汇率波动，……」、分众传媒「变动主要包括：1）……；2）……」：只留头一条。"""
    whole = "其他收益净额由人民币800万元增加至人民币1,000万元。"
    rate = "受汇率波动，本期汇兑收益人民币500万元，去年同期人民币300万元"
    assert reasons(HK, "其他收益", f"{whole}其中(1){rate}；及(2)政府补助人民币500万元。") == [rate]
    # 两期差得不多的一笔，不是它变了的原因。
    assert reasons(HK, "其他收益", f"{whole}其中政府补助人民币600万元，去年同期人民币550万元。") == []
    assert reasons(HK, "其他收益", "其他收益净额较上年同期增加25%，变动主要包括：1）卖出一处仓库，赚人民币300万元；"
                                   "2）政府补助减少人民币100万元。") == ["卖出一处仓库，赚人民币300万元"]


def test_a_tax_told_by_the_rate_or_by_what_moved_it():
    rate = "The effective tax rate was 14.3%, compared to 20.0% for the third quarter of 2025"
    assert reasons(US, "Provision", f"• {rate}, primarily due to a one-time benefit;") == [
        "primarily due to a one-time benefit"]
    # 迪士尼：下面一条条列着各差几个百分点，要差得最多的。
    small = "• The current year included an unfavorable impact of approximately 3 percentage points from a levy."
    large = "• The prior year included a favorable impact of approximately 26 percentage points from a new law."
    assert reasons(US, "Provision", f"{rate}.", "The items include the following:", small, large) == [large[2:]]
    # 苹果、英特尔：没写税率是多少，写着比去年低了。和法定税率比的不是。
    lower = "Our effective tax rate for 2026 was lower %s due to a change in the law on umbrellas."
    assert reasons(US, "Provision", lower % "compared to 2025") == ["due to a change in the law on umbrellas."]
    assert reasons(US, "Provision", lower % "than the statutory federal income tax rate") == []


def test_a_large_sum_inside_it_says_which_year():
    """没讲为什么的，摆里头最大的一笔从哪来的，要看得出是今年的还是去年的。"""
    said = "we recorded a $150 million income tax benefit from the release of a valuation allowance."
    assert reasons(US, "Provision", f"In Q3 2026, {said}") == [f"In Q3 2026, {said}"]
    assert reasons(US, "Provision", f"Accordingly, in Q3 2026, {said}") == [f"in Q3 2026, {said}"]
    assert reasons(US, "Provision", f"During the period, {said[:-1]} in Peru.") == []
    assert reasons(US, "Provision", f"In Q3 2023, {said}") == []  # 年报里还讲前几年
    # 可口可乐：年份写在上一句。
    name, whole = "Other operating charges", "In 2025, the Company recorded other operating charges of $900 million."
    these = "These charges consisted of $700 million related to the impairment of a trademark."
    assert why_of(name, -2, -9, whole, these) == [f"{whole} {these}"]
    assert why_of(name, -2, -9, these) == []


@pytest.mark.parametrize("said", [
    "In 2026, provision for umbrella losses included an allowance for umbrella losses of $300 million related to rain.",
    "At June 30, 2026, provision for umbrella losses of $300 million was associated with rain.",  # 账上还剩多少
    "(a) In 2026, provision for umbrella losses of $300 million was related to rain.",  # 表下面的脚注
    "In 2026, provision for umbrella losses was $300 million, up from $100 million.",  # 从多少涨上来的
])
def test_a_balance_or_a_footnote_is_not_where_it_came_from(said):
    assert why_of("Provision for umbrella losses", -4, -2, said) == []


def test_various_factors_say_nothing():
    assert reasons(
        US, "Research", "Research and development expenses increased 80% due to various factors, none of which was "
        "individually significant.") == []


def test_mainland_tables_with_the_reason_in_the_last_cell():
    body = "\n".join((
        "（单位：元）",
        "研发开支：本期数 120,000,000；上年同期数 60,000,000；变动比例（%） 100.00；变动原因 主要是增聘工程师所致",
        "销售费用：本期数 90,000,000.00；上年同期数 80,000,000.00；变动比例（%） 12.50；变动原因 不适用"))
    assert reasons(HK, "研发", body) == ["主要是增聘工程师所致"]


def stated(*said: str, whole: bridge.Bridge | None = None, heading: str = DISCUSSION) -> dict[str, str]:
    """差得多少都不管，公司写明了是哪一项的。"""
    book = reader(CN_QUARTER, CN_INCOME)
    whole = whole or bridge.read(book, book.ledger(), 9)
    found = causes.of_items(chunks((heading, "\n".join(said))), whole, (), 2026)
    return {name: why.text for name, why in found.items()}


def test_the_line_the_exchange_asks_for():
    """上交所的半年报、年报一项一行「……变动原因说明：……」，几项挤在一行里的也有。差得不多的也留着，三季报没写原因的要用。"""
    assert stated(
        "税金及附加变动原因说明：卖得多了。经营活动产生的现金流量净额变动原因说明：回款慢了。",
        "(2) 销售费用变动原因说明：主要系广告费增加所致；", "财务费用变动原因说明：详见第八节。",
        "所得税费用变动原因说明：不适用", heading="利润表及现金流量表相关科目变动分析表",
    ) == {"税金及附加": "卖得多了。", "销售费用": "主要系广告费增加所致"}


def test_rows_with_names_alike_are_not_the_same_item():
    now, last = "本期数 20,000,000", "上年同期数 10,000,000"
    assert stated(f"其他综合收益：{now}；{last}；变动原因 汇率变了") == {}
    assert stated(f"其他综合收益：{now}；{last}；变动原因 汇率变了", f"其他收益：{now}；{last}；变动原因 补助多了") == {
        "其他收益": "补助多了"}
    loss = bridge.Bridge(9, (30e8, 25e8), (6e8, 7e8), (Item("资产减值损失", -5e8, -1e8, 1),))
    assert stated(f"信用减值损失：{now}；{last}；变动原因 坏账多了", whole=loss) == {}
    assert stated(f"资产减值：{now}；{last}；变动原因 存货跌价", whole=loss) == {"资产减值损失": "存货跌价"}


def test_why_it_changed_comes_before_where_it_came_from():
    """深交所的年报另有一张表写着这笔钱是怎么来的，后面跟着是不是年年都有。"""
    came = "其他收益：金额 20,000,000；占利润总额比例 2.30%；形成原因说明 政府补助；是否具有可持续性 否"
    assert stated(came) == {"其他收益": "政府补助"}
    changed = "其他收益：本期数 20,000,000；上年同期数 10,000,000；变动原因 补助多了"
    assert stated(came, changed) == {"其他收益": "补助多了"}


def test_the_margin_told_by_the_line_on_gross_profit():
    """中芯国际：毛利多了、毛利率也高了，讲的又是价格、产品组合，说的就是毛利率。"""
    better, worse = (bridge.Bridge(6, (30e8, 25e8), (6e8, 4e8), (Item(MARGIN, now, 5e8, 1),)) for now in (7e8, 5.5e8))
    said = "(3) 毛利变动原因说明：主要是由于平均单价上升及产品组合变动所致。"
    assert stated(said, whole=better) == {MARGIN: "主要是由于平均单价上升及产品组合变动所致。"}
    assert stated("(3) 毛利变动原因说明：卖得多了。", whole=better) == {}
    assert stated(said, whole=worse) == {}  # 毛利多了，毛利率低了


@pytest.mark.parametrize(("left", "why"), [
    ("600,000,000.00", {"资产减值损失": "本期计提雨衣厂商誉减值所致。"}),
    ("850,000,000.00", {}),  # 商誉只少了 0.5 亿，减值多了 4 亿
])
def test_a_loss_that_is_mostly_goodwill(left, why):
    """伊利只在资产负债那一节写着商誉为什么少了。"""
    loss = bridge.Bridge(6, (30e8, 25e8), (6e8, 7e8), (Item("资产减值损失", -5e8, -1e8, 1),))
    assert stated(
        "（人民币元）", f"商誉：本期期末数 {left}；本期期末数占总资产的比例（%） 0.40；上年期末数 900,000,000.00；"
        "上年期末数占总资产的比例（%） 1.43", "（11）商誉减少原因：本期计提雨衣厂商誉减值所致。", whole=loss) == why


def test_what_was_spent_and_kept_as_an_asset_is_not_the_expense():
    """赛力斯：「开发支出」是资产负债表上的，「研发费用」才是利润表上的。"""
    body = (
        "（单位：元）\n开发支出：本期期末数 120,000,000；上期期末数 60,000,000；情况说明 主要系新雨伞的研发投入。")
    assert reasons(HK, "研发", body) == []


def test_why_net_profit_changed():
    whole = chunks((
        DISCUSSION, "净利润由去年同期的人民币1.8亿元减少17%至人民币1.5亿元，主要由于去年同期卖出了一处仓库。"))
    assert causes.of_net(whole, HK, 2026).text == "主要由于去年同期卖出了一处仓库。"
    adjusted = chunks((DISCUSSION, "经调整净利润减少17%，主要由于去年同期卖出了一处仓库。"))
    assert causes.of_net(adjusted, HK, 2026) is None


# —— 利润表上经营利润、净利润中间的一行，公司讲它的整句 ——

QUARTERLY, SO_FAR = "Three months ended September 30, 2026", "Nine months ended September 30, 2026"


def told_of(name: str, now: float, last: float, *said: str, heading: str = QUARTERLY, span: str = "季") -> list[str]:
    """name 这一项，这一期、上年同期让利润多了 now、last 亿元：公司讲它的几句。这一期的收入是 50 亿元。"""
    spoken = causes.Spoken.of(chunks((heading, "\n".join(said))))
    return [line.strip() for _at, line in causes.sentences(
        spoken, Item(name, now * 1e8, last * 1e8, 0), 50e8, 2026, span)]


def test_the_sentence_with_the_figure_and_the_one_with_the_reason():
    figure = "2026年第三季度的投资收益净额为人民币 1.05 亿元，去年同期为人民币 6.02 亿元。"
    why = "该减少主要由于持有的上市公司股票跌价。"
    assert told_of("投资收益净额", 1.05, 6.02, f"{figure}{why}门店增加至 900 家。") == [figure, why]
    assert told_of("投资收益净额", 1.05, 6.02, figure) == []  # 没说为什么
    assert told_of("投资收益净额", 1.05, 6.02, why) == []  # 不知道说的是哪一项
    assert told_of("投资收益净额", 3, 8, f"{figure}{why}") == []  # 数对不上，说的是别的
    # 整句照原样，配的中文也留着。
    english = "Interest income〔利息收入〕 was $100 million, compared to $300 million a year ago, due to lower rates."
    assert told_of("Interest income〔利息收入〕", 1, 3, english) == [english]


def test_a_tax_told_by_its_rate():
    """李宁、星巴克：税为什么多了，讲的是税率从多少变成多少，原因在同一句或者后面一句里。"""
    rate = "The effective tax rate for the quarter was 40.0% compared to 22.0% for the same period of 2025."
    why = "The increase was primarily due to a deferred tax charge on the umbrella plant held for sale."
    assert told_of("Income tax expense", -4, -2, f"{rate} {why}") == [rate, why]
    assert told_of("Income tax expense", -4, -2, rate) == [rate]  # 光有税率的，也说得清
    assert told_of("Interest expense", -4, -2, rate) == []
    chinese = "2026年第三季度有效税率为40.0%，上一季度和去年同期分别为30.0%和22.0%。"
    assert told_of("所得税", -4, -2, chinese) == [chinese]
    for other in ("2026年第三季度有效税率为40.0%。", "有效税率环比由30.0%上升至40.0%。"):
        assert told_of("所得税", -4, -2, other) == []
    longer = "有效税率为40.0%，去年同期为22.0%。"
    assert told_of("所得税", -4, -2, longer) == [longer] and told_of("所得税", -4, -2, longer, heading=SO_FAR) == []


def test_a_report_whose_sales_are_not_known():
    """搜索那边认不出收入是哪一行的，收入是 0：照样找，不能出错。"""
    said = "财务费用率为0.7%，较去年同期增加0.8个百分点，主要系汇兑损失增加。"
    spoken = causes.Spoken.of(chunks((QUARTERLY, said)))
    assert causes.sentences(spoken, Item("财务费用", -7e6, 1e6, 0), 0.0, 2026, "季") == []


def test_a_group_of_rows_told_together():
    """网易：「其他收入/（费用）的环比及同比波动主要由于……」，讲的是这个小标题下面几行。"""
    said = "其他收入/（费用）的环比及同比波动主要由于上市公司股票投资公允价值变动。"
    assert told_of("其他收入/（费用）", 0, 0, said) == [said]
    assert told_of("其他收入/（费用）", 0, 0, said, heading=SO_FAR) == []
    for old, new in (("环比及同比", "环比"), ("主要由于", "包括"), ("其他", "雨衣业务的")):
        assert told_of("其他收入/（费用）", 0, 0, said.replace(old, new)) == []


def test_where_a_large_sum_inside_it_came_from():
    """英特尔：没有一句讲「Interest and other, net」为什么少了，写着去年同期里头有一笔是卖股权赚的。"""
    name = "Interest and other, net"
    gain = "In Q3 2025, we recognized a $550 million gain in interest and other, net related to the sale of a mill."
    again = "Interest and other, net in 2025 included the $550 million gain from the sale of the mill."
    fair = "The change in value was recorded in interest and other, net, resulting in a $200 million loss."
    small = "Interest and other, net included a $50 million gain from the sale of a truck."
    assert told_of(name, 1, 7, gain) == [gain]
    assert told_of(name, 1, 7, f"{gain} {again}") == [gain]  # 同一笔钱讲了两遍
    assert told_of(name, 1, 7, f"{small} {fair} {gain}") == [fair, gain]
    assert told_of(name, 1, 7, small) == []  # 只有它变了的一成不到
    assert told_of(name, 1, 7, gain.replace(" in interest and other, net", "")) == []  # 没写是哪一项里的
    assert told_of(name, 1, 7, gain.replace("gain", "Non-GAAP gain")) == []
    longer = gain.replace("Q3 2025", "2025")
    assert told_of(name, 1, 7, longer) == [longer] and told_of(name, 1, 7, longer, heading=SO_FAR) == []
    # 换算成美元的括号里那个数，不是另一笔钱。
    swapped = "投资收益包括出售一家工厂的收益人民币5.5亿元（7,700万美元）。"
    assert told_of("投资收益", 1, 7, swapped) == []
