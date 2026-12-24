"""从收入一项项加到净利润，挑出净利润没跟着收入走的那几项。公司和数字都是编的。"""

import pytest

from filing_samples import CN_INCOME, CN_QUARTER, HK_INCOME, QUARTER, US_INCOME, US_QUARTER, reader
from researchlib.filings import bridge
from researchlib.filings.bridge import MARGIN, MINORITY, Bridge, Item


def read(period, *parts, months: int = 3) -> Bridge | None:
    book = reader(period, *parts)
    return bridge.read(book, book.ledger(), months)


def told(whole: Bridge) -> dict[str, tuple[float, float]]:
    """{哪一项: （这一期, 上年同期）让利润多了多少，百万元}"""
    return {item.name: (round(item.now / 1e6, 1), round(item.last / 1e6, 1)) for item in whole.items}


def changed(part: tuple[str, str], old: str, new: str) -> tuple[str, str]:
    assert old in part[1]
    return part[0], part[1].replace(old, new)


def test_a_hong_kong_statement_adds_up_from_gross_profit():
    whole = read(QUARTER, HK_INCOME)
    assert (whole.revenue, whole.net) == ((1e9, 8e8), (1.5e8, 1.8e8))
    assert told(whole) == {
        MARGIN: (400, 360), "销售及市场推广开支": (-90, -80), "研发开支": (-120, -60), "其他收益净额": (10, 8),
        "分占联营公司盈利": (5, 2), "所得税开支": (-45, -40), MINORITY: (-10, -10)}


def test_a_mainland_statement_leaves_out_the_lines_already_counted():
    whole = read(CN_QUARTER, CN_INCOME, months=9)
    assert told(whole) == {
        MARGIN: (1230, 1100), "税金及附加": (-30, -25), "销售费用": (-300, -230), "财务费用": (-50, -45),
        "其他收益": (20, 10), "所得税费用": (-170, -160), MINORITY: (-10, -10)}


def test_costs_written_without_brackets_are_taken_off():
    assert told(read(US_QUARTER, US_INCOME)) == {
        MARGIN: (3000, 2500), "Research and development〔研发费用〕": (-900, -500),
        "Provision for income taxes〔所得税〕": (-300, -400)}


def test_a_line_whose_sign_is_not_written_is_turned_until_the_total_agrees():
    """「其他，净额」正着写，减了才对得上。"""
    income = changed(HK_INCOME, "其他收益净额：2026年 10；2025年 8\n经营盈利：2026年 200；2025年 228",
                     "其他，净额：2026年 10；2025年 8\n经营盈利：2026年 180；2025年 212")
    income = changed(income, "期内盈利：2026年 160；2025年 190", "期内盈利：2026年 140；2025年 174")
    income = changed(income, "本公司权益持有人：2026年 150；2025年 180", "本公司权益持有人：2026年 130；2025年 164")
    assert told(read(QUARTER, income))["其他，净额"] == (-10, -8)


def test_a_total_in_the_middle_is_not_counted_twice():
    income = changed(HK_INCOME, "其他收益净额：", "经营开支总额：2026年 (210)；2025年 (140)\n其他收益净额：")
    assert told(read(QUARTER, income)) == told(read(QUARTER, HK_INCOME))


def test_what_the_company_earns_and_pays_on_money_is_one_line():
    income = changed(HK_INCOME, "分占联营公司盈利：2026年 5；2025年 2",
                     "财务收入：2026年 25；2025年 22\n财务成本：2026年 (20)；2025年 (20)")
    assert told(read(QUARTER, income))["财务收支净额"] == (5, 2)


@pytest.mark.parametrize(("old", "new"), [
    ("研发开支：2026年 (120)；2025年 (60)\n", ""),  # 少了一行
    ("研发开支：2026年 (120)；", "研发开支：2026年 (140)；"),  # 这一期读错了
    ("2025年 (60)", "2025年 (80)"),  # 上年同期读错了
])
def test_a_statement_that_does_not_add_up_is_not_used(old, new):
    assert read(QUARTER, changed(HK_INCOME, old, new)) is None


def test_only_the_months_asked_for():
    assert read(QUARTER, HK_INCOME, months=9) is None


def made(*items: tuple[str, float, float], revenue=(1000, 800), net=(150, 180)) -> Bridge:
    return Bridge(3, revenue, net, tuple(Item(name, now, last, 0) for name, now, last in items))


def test_the_items_that_kept_profit_from_following_revenue():
    """收入多两成五，利润照这样该有 225，只有 150。研发开支比跟着涨多花了 45，毛利少赚了 50。"""
    whole = read(QUARTER, HK_INCOME)
    assert round(whole.pull / 1e6) == -75
    assert [item.name for item in whole.most(2, 0.2)] == [MARGIN, "研发开支"]
    assert [item.name for item in whole.most(1, 0.2)] == [MARGIN]


def test_items_pulling_the_other_way_or_hardly_moving_are_not_told():
    whole = made(("研发开支", -120, -60), ("投资收益", 60, 10), ("折旧", -80.5, -80))
    assert [item.name for item in whole.most(3, 0.05)] == ["研发开支"]


def test_after_a_loss_the_two_years_are_compared_as_they_are():
    whole = made(("研发开支", -60, -120), net=(50, -30))
    assert whole.scale == 1
    assert whole.pull == 80
    assert [item.name for item in whole.most(2, 0.2)] == ["研发开支"]
