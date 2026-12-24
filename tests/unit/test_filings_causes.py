"""收入、费用、净利润为什么变了：从财报的话里挑出讲原因的那半句，数和表上对不上的不要。公司和数字都是编的。"""

import pytest

from filing_samples import HK_INCOME, QUARTER, US_INCOME, US_QUARTER, chunks, reader, split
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
