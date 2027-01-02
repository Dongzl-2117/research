"""财报在页面上怎么摆：一个数怎么写，概览、财报一栏、判断、文章、阅读页各拿哪几样。公司和数字都是编的。"""

from dataclasses import replace
from datetime import UTC, date, datetime

import pytest

from filing_samples import annual, filing, quarter, regions, series, split
from researchlib.filings.books import Paper
from researchlib.filings.bridge import MARGIN, Bridge, Item
from researchlib.filings.causes import Why
from researchlib.filings.ledger import CAPEX, CASH, GROSS, NET, REVENUE
from researchlib.filings.split import Part, Split
from researchlib.web import filing_brief as brief
from researchlib.web.filing_pages import named, pointed

ZONE = "Asia/Hong_Kong"
COMPANY = {
    "id": 7, "name_zh": "示例雨伞", "name_en": "Sample Umbrella", "ticker": "09999", "market": "HK",
    "aliases": ["伞王"]}


# —— 一个数怎么写 ——

@pytest.mark.parametrize(("value", "currency", "text"), [
    (204_300_000_000, "CNY", "2,043 亿元"), (1_320_000_000_000, "USD", "1.32 万亿美元"),
    (4_560_000_000, "HKD", "45.6 亿港元"), (-250_000_000, "CNY", "−2.50 亿元"),
    (32_000_000, "CNY", "3,200 万元"), (890, "CNY", "890 元"),
])
def test_money(value, currency, text):
    assert brief.money(value, currency) == text


@pytest.mark.parametrize(("value", "last", "grew", "text"), [
    (115, 100, 15.0, "+15%"), (99.2, 100, None, "−0.8%"), (100, 100, 0.0, "持平"), (100, None, 8.84, "+8.8%"),
    (112.5, 100, None, "+13%"), (100, 104, None, "−3.8%"), (50, -30, None, "扭亏"), (-50, 30, None, "转亏"),
    (-60, -30, None, "亏损扩大 100%"), (-15, -30, None, "亏损收窄 50%"),
    (-15, None, None, "亏损"), (100, None, None, ""),
])
def test_change(value, last, grew, text):
    assert brief.change(value, last, grew) == text


def test_a_negative_margin_has_a_real_minus_sign():
    assert (brief.rate(-5.31), brief.rate(48.8)) == ("−5.3%", "48.8%")


# —— 概览 ——

LINES = split(("雨伞", 7, 5), ("雨衣", 2.5, 2.6), ("其他", 0.5, 0.4))


def third(**more):
    figures = {REVENUE: {3: series(1, 10, 8)}, GROSS: {3: series(1, 4, 3.6)}, NET: {3: series(2, 1.5, 1.8)}}
    return filing(5, "2026年第三季度业绩公告", date(2026, 9, 30), published=date(2026, 11, 20), figures=figures, **more)


BRIDGE = Bridge(3, (10e8, 8e8), (1.5e8, 1.8e8), (
    Item(MARGIN, 4e8, 3.6e8, 1), Item("研发开支", -1.2e8, -0.6e8, 1), Item("行政开支", -0.9e8, -0.8e8, 1)))


def test_the_overview_says_where_the_money_comes_from_and_why_profit_fell():
    one = third(splits=[LINES], bridge=BRIDGE, why={"雨伞": Why(3, "主要由于新开了两百家店。")},
                why_item={"研发开支": Why(4, "主要由于增聘了工程师。")})
    found = brief.overview([one], COMPANY, ZONE)
    assert (found["name"], found["date"], found["total"]) == ("2026年第三季度", "2026-11-20", 1)
    assert [(figure["label"], figure["text"], figure["grew"]) for figure in found["figures"]] == [
        ("收入", "10.0 亿元", "+25%"), ("毛利率", "40.0%", "低 5.0 个百分点"), ("净利润", "1.50 亿元", "−17%")]
    assert [(part["name"], part["share"], part["grew"]) for part in found["parts"]] == [
        ("雨伞", "70%", "+40%"), ("雨衣", "25%", "−3.8%"), ("其他", "5.0%", "+25%")]
    assert found["parts"][0]["why"] == {
        "text": "主要由于新开了两百家店。", "href": "/articles/5?chunk=3", "english": False, "zh": "",
        "place": (5, 3), "period": "2026年第三季度", "of": ""}
    assert found["net"]["said"] == "收入 +25%，净利润 −17%"
    assert [
        (row["name"], row["text"], row["grew"], row["why"] and row["why"]["text"]) for row in found["net"]["rows"]] == [
        ("毛利率", "45.0% → 40.0%", "", None), ("研发开支", "0.60 → 1.20 亿元", "+100%", "主要由于增聘了工程师。")]
    # 每一处原因和它说的是哪一项，给英文的配中文时用（filings.in_chinese）。
    assert [(item, why["text"]) for item, why in brief.reasons(found)] == [
        ("雨伞", "主要由于新开了两百家店。"), ("研发开支", "主要由于增聘了工程师。")]


def test_the_overview_of_a_company_without_filings():
    assert brief.overview([], COMPANY, ZONE) is None
    assert brief.reasons(None) == []


def test_the_one_reason_for_net_profit_as_a_whole_is_listed_last():
    one = third(splits=[LINES], bridge=BRIDGE, why={"雨伞": Why(3, "新开了两百家店。")},
                why_net=Why(4, "卖了一处仓库。"))
    assert [item for item, _why in brief.reasons(brief.overview([one], COMPANY, ZONE))] == ["雨伞", "净利润"]


def test_nine_months_without_a_reason_take_the_one_from_the_first_six():
    """A 股的三季报多半只有数。前三季度差的，上半年就差了一半以上的，摆半年报里公司说的，写明是上半年。"""
    nine = Bridge(9, (30e8, 28e8), (4e8, 7e8), (Item("财务费用", -3e8, -0.5e8, 1), Item("研发费用", -2.4e8, -1.4e8, 1)))
    half = Bridge(6, (20e8, 18e8), (3e8, 5e8), (Item("财务费用", -2e8, -0.5e8, 1), Item("研发费用", -1.5e8, -1.2e8, 1)))
    why = {"财务费用": Why(4, "汇兑损失增加。"), "研发费用": Why(4, "多招了人。")}

    def said(newest, *earlier):
        return [row["why"] and (row["why"]["of"], row["why"]["text"], row["why"]["href"])
                for row in brief.overview([newest, *earlier], COMPANY, ZONE)["net"]["rows"]]

    first = filing(4, "2026年半年度报告", date(2026, 6, 30), "H1", bridge=half, why_item=why)
    assert said(third(bridge=nine), first) == [("上半年", "汇兑损失增加。", "/articles/4?chunk=4"), None]
    # 三季报自己写了的用自己的；去年的不用。
    own = {"财务费用": Why(3, "借得多了。")}
    assert said(third(bridge=nine, why_item=own), first)[0] == ("", "借得多了。", "/articles/5?chunk=3")
    last = filing(3, "2025年半年度报告", date(2025, 6, 30), "H1", bridge=half, why_item=why)
    assert said(third(bridge=nine), last) == [None, None]


@pytest.mark.parametrize("gross", [7e8, 8e8])
def test_a_row_about_gross_profit_does_not_borrow_a_reason_about_the_margin(gross):
    """去年亏着，卖得多了毛利跟着多，毛利率倒低了、没变：写的是毛利，半年报讲毛利率为什么低了的那句说的是另一头。"""
    nine = Bridge(9, (20e8, 10e8), (1e8, -1e8), (Item(MARGIN, gross, 4e8, 1),))
    half = Bridge(6, (12e8, 6e8), (0.5e8, -1e8), (Item(MARGIN, 4e8, 2.4e8, 1),))
    first = filing(4, "2026年半年度报告", date(2026, 6, 30), "H1", bridge=half, why_item={MARGIN: Why(4, "低价的多。")})
    [row] = brief.overview([third(bridge=nine), first], COMPANY, ZONE)["net"]["rows"]
    assert (row["name"], row["why"]) == ("毛利", None)


def test_profit_that_follows_revenue_needs_no_explanation():
    whole = Bridge(3, (10e8, 8e8), (2.25e8, 1.8e8), (Item(MARGIN, 4.5e8, 3.6e8, 1),))
    assert brief.overview([third(bridge=whole)], COMPANY, ZONE)["net"] is None


@pytest.mark.parametrize(("sold", "net", "pull", "said"), [
    ((120, 100), (15, 10), 3, "净利润 +50%，比收入的 +20% 涨得多"),
    ((120, 100), (11, 10), -1, "净利润 +10%，没跟上收入的 +20%"),
    ((90, 100), (5, 10), -4, "净利润 −50%，比收入的 −10% 跌得多"),
    ((80, 100), (9, 10), 1, "净利润 −10%，比收入的 −20% 跌得少"),
    ((90, 100), (12, 10), 3, "收入 −10%，净利润 +20%"), ((120, 100), (5, -10), 15, "净利润扭亏"),
    ((120, 100), (-20, -10), -10, "亏损扩大 100%"),
])
def test_how_profit_compares_with_revenue(sold, net, pull, said):
    assert brief._said(Bridge(12, sold, net, (Item("别的", pull, 0, 0),))) == said


def test_a_quarter_without_a_split_borrows_the_last_one_that_has():
    parts, source = brief.mix([third(), quarter(4, date(2026, 6, 30), (9, 8), (2, 1), splits=[LINES])])
    assert (parts[0]["href"], source.id) == ("/articles/4?chunk=10", 4)
    found = brief.overview([third(), quarter(4, date(2026, 6, 30), (9, 8), (2, 1), splits=[LINES])], COMPANY, ZONE)
    assert found["parts_of"] == "2026年第二季度"


def test_a_split_where_one_part_is_everything_is_no_help():
    lopsided = split(("雨伞", 9.9, 7.9), ("雨衣", 0.1, 0.1))
    by_place = regions(("中国", 6, 5), ("海外", 4, 3))
    parts, _ = brief.mix([third(splits=[lopsided, by_place])])
    assert [part["name"] for part in parts] == ["中国", "海外"]
    assert brief.mix([third(splits=[lopsided])]) == ([], None)


def test_small_parts_are_folded_into_one_line():
    many = split(("其他", 0.5, 0.5), *((f"伞{n}", 9 - n, 8 - n) for n in range(1, 8)))
    parts, _ = brief.mix([third(splits=[many])])
    assert [part["name"] for part in parts] == ["伞1", "伞2", "伞3", "伞4", "伞5", "伞6", "其余 2 块"]
    assert parts[-1]["official"] == "伞7、其他"
    assert parts[-1]["grew"] == "+67%"


def test_what_a_mainland_split_leaves_out_is_shown():
    one = Split("business", 6, 10e8, (Part("雨伞", 7e8, 3, None, 25.0, 50.0), Part("雨衣", 2e8, 3, None, -5.0, 25.0)))
    parts, _ = brief.mix([third(splits=[one])])
    assert [(part["name"], part["share"], part["margin"]) for part in parts] == [
        ("雨伞", "70%", "50.0%"), ("雨衣", "20%", "25.0%"), ("没分的其他业务", "10%", "")]


# —— 公司页「财报」——

def test_the_shelf_puts_the_years_side_by_side():
    filings = [
        third(places={"income": 1, "cash": 6}),
        annual(3, 2025, (40, 30), (8, 5), gross=(20, 13), cash=(9, 6)),
        annual(2, 2024, (30, 20), (5, 2), gross=(13, 8))]
    found = brief.shelf(filings, COMPANY, ZONE)
    assert found["unit"] == "亿元"
    assert [column["name"] for column in found["columns"]] == ["2026年第三季度", "2025年", "2024年", "2023年"]
    # 每一栏通到写着那一年的那份；2023 年的年报没收，通到写着它的 2024 年年报。
    assert [column["href"] for column in found["columns"]] == [f"/articles/{at}" for at in (5, 3, 2, 2)]
    rows = {
        (row["label"], at): [cell and cell["text"] for cell in row["cells"]] for at, row in enumerate(found["rows"])}
    assert rows == {
        ("收入", 0): ["10.0", "40.0", "30.0", "20.0"], ("同比", 1): ["+25%", "+33%", "+50%", ""],
        ("毛利率", 2): ["40.0%", "50.0%", "43.3%", "40.0%"], ("净利润", 3): ["1.50", "8.00", "5.00", "2.00"],
        ("同比", 4): ["−17%", "+60%", "+150%", ""], ("经营现金流", 5): [None, "9.00", "6.00", None]}
    first = found["issues"][0]
    assert (first["name"], first["date"]) == ("2026年第三季度业绩公告", "2026-11-20")
    assert [(place["name"], place["href"]) for place in first["places"] if place["href"]] == [
        ("利润表", "/articles/5?chunk=1"), ("现金流", "/articles/5?chunk=6")]


def test_the_shelf_splits_sales_by_the_last_filing_that_tells_them_apart():
    """山西汾酒的年报分成汾酒和其他酒，半年报只写「酒类销售」占 99%。按地区分的一直用最近一份。"""
    lump, home = split(("卖伞", 9.9, 7.9), ("其他", 0.1, 0.1)), regions(("国内", 9.9, 7.9), ("国外", 0.1, 0.1))
    older = quarter(4, date(2026, 6, 30), (9, 8), (2, 1), splits=[LINES, regions(("国内", 6, 5), ("国外", 3, 3))])

    def tables(*filings):
        return [(one["period"], [row["name"] for row in one["rows"]])
                for one in brief.shelf(filings, COMPANY, ZONE)["splits"]]

    assert tables(third(splits=[lump, home]), older) == [
        ("2026年第二季度", ["雨伞", "雨衣", "其他"]), ("2026年第三季度", ["国内", "国外"])]
    # 哪一份都没分开讲的，摆最近一份。
    assert tables(third(splits=[lump])) == [("2026年第三季度", ["卖伞", "其他"])]


def test_older_filings_wait_behind_a_fold():
    filings = [quarter(n, date(2026 - n // 4, 3 * (4 - n % 4), 30), (9, 8), (2, 1)) for n in range(8)]
    found = brief.shelf(filings, COMPANY, ZONE)
    assert (len(found["issues"]), len(found["earlier"])) == (6, 2)


def paper(id_: int, title: str, kind: str, day: date) -> Paper:
    came_out = datetime(day.year, day.month, day.day, 9, tzinfo=UTC)
    return Paper(id_, f"示例雨伞{title}", 7, kind, came_out, f"https://example.org/{id_}.pdf")


PAPERS = [
    paper(32, "投资者问答（2026年10月21日）", "relations", date(2026, 10, 22)),
    paper(31, "投资者问答（2026年8月27日）", "relations", date(2026, 8, 28)),
    paper(30, "招股书（2018年9月）", "prospectus", date(2018, 9, 7))]


def test_the_tab_lists_what_is_not_a_report_apart():
    """招股书、投资者问答没有报告期，不混进「各期财报」，另起一栏，说清楚是什么。"""
    asked = {32: [("伞为什么涨价？", 0), ("明年开几家店？", 3)]}
    found = brief.others(PAPERS, asked, "示例雨伞", ZONE)
    assert found["title"] == "投资者问答、招股书" and "管理层答机构投资者" in found["note"]
    assert [(one["name"], one["href"], one["date"]) for one in found["issues"]] == [
        ("投资者问答（2026年10月21日）", "/articles/32", "2026-10-22"),
        ("投资者问答（2026年8月27日）", "/articles/31", "2026-08-28"),
        ("招股书（2018年9月）", "/articles/30", "2018-09-07")]
    assert [[one["text"] for one in row["asked"]] for row in found["issues"]] == [
        ["伞为什么涨价？", "明年开几家店？"], [], []]
    assert found["issues"][0]["asked"][1]["href"] == "/articles/32?chunk=3"
    many = brief.others(PAPERS[:1] * 9, asked, "示例雨伞", ZONE)
    assert (len(many["issues"]), len(many["earlier"])) == (6, 3)
    assert brief.others([], {}, "示例雨伞", ZONE) is None


def news(id_: int, day: date, about: str = "", said: str = "") -> Paper:
    title = f"公告（{day.year}年{day.month}月{day.day}日{'，' if about else ''}{about}）"
    return replace(paper(id_, title, "update", day), lead=said)


def test_the_overview_shows_what_was_announced_lately():
    """近半年的摆三份；下一季的、财报出了的，前一季的那份不再摆；还没写上说什么的不摆。"""
    seen = [
        news(29, date(2027, 1, 5)), news(28, date(2026, 12, 20), "换了 CEO", "王小明接任。"),
        news(27, date(2026, 12, 1), "2026年10月经营数据"),
        news(26, date(2026, 11, 25), "2026年年度业绩预告：赚 2 亿元"),
        news(25, date(2026, 10, 27), "2026年第三季度：收入降 45%"), news(24, date(2026, 8, 1), "买下一家伞厂"),
        news(23, date(2026, 7, 20), "回购 1 亿元"), news(22, date(2026, 3, 1), "卖掉一家伞厂")]
    def shown(papers, filings=(), today=date(2027, 1, 6)):
        found = brief.lately(papers, filings, COMPANY, ZONE, today)
        return [int(one["href"].rsplit("/")[-1]) for one in found["issues"]] if found else None
    assert shown(seen) == [28, 27, 26] and shown(seen[3:]) == [26, 24, 23]
    # 三季报 2026-11-20 发的：更早登的第三季度卖得怎么样，数都在里面了。
    assert shown(seen[4:], [third()]) == [24, 23] and shown(seen[4:]) == [25, 24, 23]
    assert shown(seen[-1:]) is None and shown(seen[:1]) is None and shown([]) is None
    found = brief.lately(seen, [], COMPANY, ZONE, date(2027, 1, 6))
    assert found["count"] == 8 and found["all"] == "/companies/7?tab=filings#news-h"
    assert found["issues"][0]["said"] == "王小明接任。"


def test_the_board_has_one_row_for_each_company_newest_first():
    mine, older = third(), quarter(4, date(2026, 6, 30), (9, 8), (2, 1))
    other = quarter(8, date(2026, 9, 30), (3, 2), (1, 1), published=date(2026, 12, 1))
    other = replace(other, company_id=9)
    companies = {7: COMPANY, 9: COMPANY | {"id": 9, "name_zh": "示例水杯"}}
    rows = brief.board([mine, older, other], {7: 2, 9: 1}, companies, ZONE)
    assert [(row["name"], row["period"], row["count"], row["date"]) for row in rows] == [
        ("示例水杯", "2026年第三季度", 1, "2026-12-01"), ("示例雨伞", "2026年第三季度", 2, "2026-11-20")]
    assert "伞王" in rows[1]["filter"]
    # 问到才现取的美股，公司表里的代码带着「.US」。
    assert brief.board([mine], {7: 1}, {7: COMPANY | {"ticker": "UMBR.US"}}, ZONE)[0]["ticker"] == "UMBR"


def test_the_box_goes_straight_to_a_company_only_when_its_name_is_typed():
    rows = brief.board([third()], {7: 1}, {7: COMPANY}, ZONE)
    assert named(rows, "雨伞")["id"] == 7
    assert named(rows, "09999")["id"] == 7
    assert named(rows, "sample umbrella")["id"] == 7
    assert named(rows, "伞王") is None  # 只对上别名的，可能是想在原文里搜
    assert named([*rows, *rows], "雨") is None  # 对上两家


@pytest.mark.parametrize(("typed", "there"), [
    ("示例雨伞 2026年三季报", "/articles/5"), ("示例雨伞2026Q3", "/articles/5"), ("伞王最新财报", "/articles/5"),
    ("sample umbrella 2025年报", "/articles/4"), ("09999 年报", "/articles/4"),
    ("示例雨伞财报", "/companies/7?tab=filings"), ("示例雨伞 2019年报", "/companies/7?tab=filings"),
    ("示例雨伞 2025年报 存货", ""), ("示例雨伞 存货", ""), ("示例雨伞 示例水杯 2025年报", ""), ("雨具行业年报", ""),
    ("示例水杯 2025年报", ""), ("2025年报", ""), ("伞王", ""),
    # 只打了代码、名字的开头；名字的后半截（「银行 年报」）不算，多半是泛指
    ("9999 三季报", "/articles/5"), ("09999 2025年报", "/articles/4"), ("999 年报", ""),
    ("示例雨 2025年报", "/articles/4"), ("sample 财报", "/companies/7?tab=filings"), ("sa 2025年报", ""),
    ("雨伞 2025年报", ""), ("示例雨 存货", ""),
    # 财报以外的：招股书就一份，投资者问答开最近的那一份；这家没有的，去原文里搜
    ("示例雨伞招股书", "/articles/30"), ("伞王 投资者问答", "/articles/32"), ("示例水杯招股书", ""), ("招股书", ""),
    ("9999 招股书", "/articles/30"), ("示例雨伞 电话会", "/articles/33"), ("示例雨伞业绩电话会", "/articles/33"),
    # 写了哪一年、哪个月的是那一份；没有的、写的是季度的（标题上是开会那天），看那一栏
    ("示例雨伞 2026年8月 投资者问答", "/articles/31"), ("示例雨伞 投资者问答 2026年", "/articles/32"),
    ("示例雨伞 2025年 投资者问答", "/companies/7?tab=filings"), ("示例雨伞 三季度电话会", "/companies/7?tab=filings"),
])
def test_the_box_opens_the_filing_that_is_named(typed, there):
    """「腾讯 2024年报」「美团招股书」打开那一份；还说了别的、写了几家的、没收财报的那家，去原文里搜。"""
    mine = [third(), replace(third(), id=4, title="示例雨伞2025年全年业绩公告")]
    mine[0] = replace(mine[0], title="示例雨伞2026年第三季度业绩公告")
    companies = {7: COMPANY, 9: COMPANY | {"id": 9, "name_zh": "示例水杯", "name_en": "", "ticker": "", "aliases": []}}
    call = replace(PAPERS[0], id=33, title="示例雨伞业绩电话会（2026年11月20日）", kind="call")
    assert pointed(mine, [call, *PAPERS], companies, typed, date(2026, 12, 24)) == there


# —— 判断、文章、阅读页 ——

def test_filings_are_marked_on_the_day_they_came_out():
    early = third()
    late = replace(third(), id=6, published_at=datetime(2026, 12, 9, tzinfo=UTC))
    found = brief.marks([late, early], ZONE)
    assert found == [{
        "date": "2026-11-20", "name": "2026年第三季度", "href": "/articles/5", "text": "收入 +25%，净利润 −17%"}]
    groups = [
        {"key": "2026-11", "items": [{"date": "2026-11-25"}, {"date": "2026-11-20"}, {"date": "2026-11-02"}]},
        {"key": "2026-10", "items": [{"date": "2026-10-08"}]}, {"key": "", "items": [{"date": ""}]}]
    brief.weave(groups, found)
    assert [item["date"] for item in groups[0]["items"]] == ["2026-11-25", "2026-11-20", "2026-11-20", "2026-11-02"]
    assert [item.get("filing", False) for item in groups[0]["items"]] == [False, False, True, False]
    assert [len(group["items"]) for group in groups[1:]] == [1, 1]


def test_an_article_gets_the_filing_before_it_and_the_one_after():
    before = quarter(4, date(2026, 6, 30), (9, 8), (2, 1), published=date(2026, 8, 20))
    after = third()
    when = datetime(2026, 10, 1, tzinfo=UTC)
    assert [(row["when"], row["name"], row["text"]) for row in brief.around([after, before], when, ZONE)] == [
        ("发文时", "2026年第二季度", "收入 +13%，净利润 +100%"),
        ("发文后", "2026年第三季度", "收入 +25%，净利润 −17%")]
    later = datetime(2026, 12, 1, tzinfo=UTC)
    assert [row["when"] for row in brief.around([after, before], later, ZONE)] == ["发文时"]
    assert brief.around([after, before], datetime(2020, 1, 1, tzinfo=UTC), ZONE) == []  # 隔了几年的不算
    assert brief.around([after, before], None, ZONE) == []


def test_a_report_says_when_a_newer_period_has_come_out_since():
    written = datetime(2026, 10, 30, 15, tzinfo=UTC)
    before = replace(
        quarter(4, date(2026, 6, 30), (9, 8), (2, 1), published=date(2026, 8, 20)), stored_at=datetime(
            2026, 8, 20, 14, tzinfo=UTC))
    after = replace(third(), stored_at=datetime(2026, 11, 20, 14, tzinfo=UTC))
    assert brief.since([after, before], written, ZONE) == {
        "name": "2026年第三季度", "href": "/articles/5", "date": "2026-11-20", "text": "收入 +25%，净利润 −17%"}
    assert brief.since([before], written, ZONE) is None
    assert brief.since([], written, ZONE) is None
    # 写的时候有这一期的业绩公告，后来又发了这一期的年报：数写报告时都有了。
    again = replace(third(), id=6, published_at=datetime(2026, 12, 9, tzinfo=UTC), stored_at=datetime(
        2026, 12, 9, 14, tzinfo=UTC))
    assert brief.since([again, after, before], datetime(2026, 11, 25, tzinfo=UTC), ZONE) is None
    assert brief.since([again, after, before], written, ZONE)["href"] == "/articles/5"
    # 报告写完以后才开始收这家的财报，发得比报告早的不算又出的。
    assert brief.since([replace(after, stored_at=datetime(2026, 12, 24, tzinfo=UTC))], datetime(
        2026, 12, 20, tzinfo=UTC), ZONE) is None


def test_reading_a_filing_leads_to_the_ones_before_and_after():
    filings = [third(), quarter(4, date(2026, 6, 30), (9, 8), (2, 1), places={"income": 2}),
               quarter(3, date(2026, 3, 31), (9, 8), (2, 1))]
    found = brief.reading(filings, 4, COMPANY)
    assert (found["earlier"]["name"], found["later"]["name"]) == ("2026年第一季度", "2026年第三季度")
    assert [place["name"] for place in found["places"]] == ["利润表"]
    assert brief.reading(filings, 5, COMPANY)["later"] is None
    assert brief.reading(filings, 99, COMPANY) is None


def test_capital_spending_has_its_own_row():
    one = annual(3, 2025, (40, 30), (8, 5), cash=(9, 6))
    one = replace(one, figures={**one.figures, CAPEX: {12: series(5, 3, 2)}})
    assert [row["label"] for row in brief.shelf([one], COMPANY, ZONE)["rows"]] == [
        "收入", "同比", "净利润", "同比", "经营现金流", "资本开支"]
    assert one.cell(CASH, 12).value == 9e8
