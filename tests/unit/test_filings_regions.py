"""问「海外」「地区收入」的，找得到公司按地区分收入的那张表。公司和数字都是编的。"""

import pytest

from researchlib.filings.regions import Answer, Where, asked, place, splits, telling

# 利润表：收入 1,000 百万，几个地区加起来要对得上它。
BOOKS = ("财务报表 › 合并利润表", """（单位：元）
一、营业总收入：2026年 1,000,000,000.00；2025年 800,000,000.00
其中：营业收入：2026年 1,000,000,000.00；2025年 800,000,000.00
二、营业总成本：2026年 700,000,000.00；2025年 600,000,000.00
减：所得税费用：2026年 60,000,000.00；2025年 40,000,000.00
五、净利润：2026年 240,000,000.00；2025年 160,000,000.00""")
US_BOOKS = ("财务报表 › 利润表", """（In millions〔百万美元〕）
Revenue〔收入〕：2026年 $1,000；2025年 $800
Cost of revenue〔营业成本〕：2026年 600；2025年 500
Provision for income taxes〔所得税〕：2026年 60；2025年 40
Net income〔净利润〕：2026年 $240；2025年 $160""")


def chunks(*parts: tuple[str, str]) -> list[dict]:
    return [{"ord": at, "heading": heading, "body": body} for at, (heading, body) in enumerate(parts)]


def answer(part: str, *parts: tuple[str, str]) -> Answer | None:
    where = asked(part)
    assert where, part
    return telling(chunks(*parts), where)


@pytest.mark.parametrize(("part", "abroad", "each", "sales", "share"), [
    ("海外", True, False, False, False), ("海外业务怎么样", True, False, False, False),
    ("海外收入占比", True, False, True, True), ("国际市场卖了多少", True, False, True, False),
    ("地区收入", False, True, True, False), ("各地区收入分布", False, True, True, True),
    ("在中国的收入", False, False, True, False), ("大中华区", False, False, False, False),
    ("海外收入为 变", True, False, True, False), ("各地区收入为 下降", False, True, True, False),  # 「什么」已经拿掉
    ("海外为 下滑", True, False, False, False), ("海外收入增长原因", True, False, True, False),
])
def test_asking_about_a_place(part, abroad, each, sales, share):
    where = asked(part)
    assert (where.abroad, where.each, where.sales, where.share) == (abroad, each, sales, share)
    assert bool(where.places) == ("中" in part) and where.spread == (each or share)


@pytest.mark.parametrize("part", ["", "毛利率", "收入占比", "国际游戏收入", "海外工厂", "美国关税", "中国员工"])
def test_asking_about_something_else_that_happens_to_be_somewhere(part):
    assert asked(part) is None


def test_the_table_split_by_region_and_not_by_product():
    """「占营业收入10%以上的行业、产品或地区情况」下面有好几张，小标题写着分地区的才是。"""
    lead = "占公司营业收入或营业利润10%以上的行业、产品或地区情况"
    goods = "分产品：\n雨伞：营业收入 600,000,000.00；毛利率 30%\n雨衣：营业收入 400,000,000.00；毛利率 20%"
    place = ("分地区：", "境内：营业收入 700,000,000.00；毛利率 25%", "境外：营业收入 300,000,000.00；毛利率 28%")
    body = "\n".join((lead, "（单位：元）", goods, *place))
    found = Answer((0,), place, table=True, shares=False)
    told = ("主营业务分析", body)
    assert answer("海外", told, BOOKS) == answer("地区收入", told, BOOKS) == found
    assert [split.places for split in splits(chunks(told, BOOKS))] == [("境内", "境外")]
    # 写着占几成的那一张，问占几成时先给。列名写的是「金额」，靠「占营业收入比重」知道是收入。
    rows = ("境内：本期 金额 700,000；本期 占营业收入比重 70%", "境外：本期 金额 300,000；本期 占营业收入比重 30%")
    shares = ("概述", "\n".join(("（单位：千元）", "分地区：", *rows)))
    assert answer("海外收入占比", told, shares, BOOKS) == Answer((1,), ("分地区：", *rows), True, True)
    assert answer("海外收入占比", told, BOOKS) == found


def test_regions_that_add_up_to_the_revenue():
    """没有小标题的，加起来等于利润表上的收入才算；按地区分的长期资产、门店不是。"""
    sales = ("United States：2026年 $700；2025年 $600", "Other countries：2026年 300；2025年 200",
             "Total：2026年 $1,000；2025年 $800")
    assets = ("United States：2026年12月31日 $700；2025年12月31日 $600\n"
              "Other countries：2026年12月31日 300；2025年12月31日 200")
    stores = "United States：2026年 门店 410；2025年 门店 400\nOther countries：2026年 门店 90；2025年 门店 80"
    unit = "（In millions）"
    notes = ("Note 9. Segments", "\n".join(("（Stores）", stores, unit, assets, unit, *sales)))
    assert answer("海外", notes, US_BOOKS) == Answer((0,), sales, True, False)
    assert answer("美国", notes, US_BOOKS).lines == sales
    assert answer("日本", notes, US_BOOKS) is None
    assert answer("海外", ("Note 9. Segments", f"（In millions）\n{assets}\n{stores}"), US_BOOKS) is None


def test_a_table_cut_in_two_is_one_table():
    title = "根据区域划分的收入"
    first = "（人民币千元）\n中国：收入 500,000；收入占比 50%\n亚太：收入 300,000；收入占比 30%"
    second = ("〔第 9 页〕\n（接上表：人民币千元）\n美洲：收入 200,000；收入占比 20%\n"
              "合计：收入 1,000,000；收入占比 100%")
    found = answer("地区收入", (title, first), (title, second), BOOKS)
    assert found.at == (0, 1) and found.shares
    assert [line.split("：")[0] for line in found.lines] == ["中国", "亚太", "美洲", "合计"]


def test_places_named_on_top_of_their_own_figures():
    """一个地方一个小标题，下面才是它的收入（开市客）；地方写在列名上的（快手），取报收入的那一行。"""
    stacked = ("Note 9. Segments", """（In millions）
United States：
Total revenue〔收入合计〕：2026年 $700；2025年 $600
Operating income：2026年 90；2025年 70
Canada：
Total revenue〔收入合计〕：2026年 $300；2025年 $200
Operating income：2026年 30；2025年 20""")
    found = answer("海外", stacked, US_BOOKS)
    assert [line.split("\n")[0] for line in found.lines] == ["United States：", "Canada："]
    assert found.lines[1].endswith("2026年 $300；2025年 $200")
    row = "收入：2026年 国内 800；2026年 海外 200；2026年 总计 1,000"
    across = ("分部资料", f"（人民币百万元）\n{row}\n经营利润：2026年 国内 90；2026年 海外 (10)；2026年 总计 80")
    assert answer("海外收入", across, US_BOOKS) == Answer((0,), (row,), True, False)


def test_the_company_says_how_much_comes_from_abroad():
    """表里没写占几成，正文里直接说了的，给那一句。说的是一块业务的不算。"""
    said = "International sales were 57% of net revenue for the year ended December 31, 2026."
    other = "Our customers are in many countries and the mix may change."
    found = answer("海外收入占比", ("International Sales", f"{said} {other}"), US_BOOKS)
    assert found.at == (0,) and found.lines[0].strip() == said and found.shares and not found.table
    said = "公司境外收入300,000千元，占本期营业收入30.00%。"
    assert answer("海外收入占比", ("概述", f"客户回款正常。{said}"), BOOKS).lines == (said,)
    part = "境外互联网服务收入为人民币32亿元，在整体互联网服务收入中的占比为33.8%。"
    assert answer("海外收入占比", ("概述", part), BOOKS) is None


def test_parts_of_one_country_are_not_abroad():
    rows = ("分地区：\n华东：营业收入 600,000,000.00\n华南：营业收入 300,000,000.00\n"
            "其他地区：营业收入 100,000,000.00")
    assert answer("地区收入", ("概述", rows), BOOKS).lines == tuple(rows.split("\n"))
    assert answer("海外收入", ("概述", rows), BOOKS) is None


def test_a_long_list_keeps_the_place_that_was_asked_for():
    names = ["北美洲", "欧洲", "南亚", "东南亚", "澳洲", "中东", "非洲", "南美洲", "亚太", "日本"]
    rows = "\n".join(f"{name}：营业收入 100,000,000.00" for name in names)
    shown = answer("日本", ("概述", f"分地区：\n{rows}"), BOOKS).lines
    assert len(shown) == 10 and shown[-1].startswith("日本") and not any(line.startswith("亚太") for line in shown)


def test_a_section_named_after_the_place():
    assert asked("中国").titled("Results › Greater China") and asked("海外").titled("业务回顾 › 海外市场")
    assert not asked("中国").titled("Greater China › Inventory") and not asked("海外").titled("非国际财务报告准则计量")
    # 标题写着地方，讲的是发债、担保、存托股的，看不出那里的生意怎么样。
    assert not asked("海外").titled("其他重要事项 › （二）公司境外全资子公司在境外发行人民币债券")
    assert not asked("美国").titled("每股美国存托股收益") and not asked("亚太").titled("Capacity Management")
    assert Where().titled("海外") is False


@pytest.mark.parametrize(("heading", "where"), [
    ("Results › NORTH AMERICA › FIRST QUARTER OF FISCAL 2027", "NORTH AMERICA"), ("业务回顾 › 海外市场", "海外市场"),
    ("Results › Greater China", "Greater China"), ("Results › Net sales by category", ""), ("", ""),
])
def test_the_heading_says_which_place_it_is_about(heading, where):
    assert place(heading) == where


def test_one_region_is_not_all_of_abroad():
    assert asked("海外").covered("境外收入同比增长 31%") and asked("海外").covered("International revenue grew 12%")
    assert not asked("海外").covered("美洲收入同比增长 19.5%") and asked("日本").covered("日本收入同比增长 4%")
