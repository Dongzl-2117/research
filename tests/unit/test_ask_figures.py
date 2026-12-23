"""回答里按约定写的表画成图：一笔账怎么分的、一个数几年里怎么变的、生意转起来的那一圈（ask_figures）。

认不出的、数对不上的照普通表格排，不丢字；画成图的，原来那张表和每个数的出处还在图下面。
"""

import re

import pytest

from researchlib import ask_figures, ask_layout

CITATIONS = [
    {"n": 1, "text": "一家店一年收 26 万元，房租 7 万。", "url": "/articles/1?chunk=0", "author": "王小明",
     "date": "2026-01-02", "title": "算账"},
    {"n": 2, "text": "坏了的机器两小时内有人来修。", "url": "/articles/2?chunk=0", "author": "李四",
     "date": "2026-03-02", "title": "看店"},
]
SPLIT = """| 每收 100 元 | 房租 | 水电和修理 | 税 | 工资 | 剩下 |
| --- | --- | --- | --- | --- | --- |
| 青石 | 27[1] | 38[算：10/26=0.385] | 4 | | 31 |
| 隔壁 | 27 | 42 | | 54 | -23 |"""
SHOPS = """| 门店（家） | 2017 年 | 2019 年 | 2021 年 | 2026 年 |
| --- | --- | --- | --- | --- |
| 青石 | 30 | 160 | 420 | 1200[2] |
| 白鹭 | | 980 | 820 | 400 多 |"""
YEARS = "| 门店（家） | 2017 | 2018 | 2019 | 2020 |\n| - | - | - | - | - |\n"
RING = """| 一圈 | 做到什么样 | 收的钱 |
| --- | --- | --- |
| 开得密 | 一个城市上百家店[1] | |
| 修得快 | 两小时内有人到[2] | |
| 客人回头 | 什么时候去都洗得上 | 一次 9 元[1] |
| 回到开头 | 赚来的钱再在同一个城市开店[2] | |"""


def _page(answer: str, form: str = "explain"):
    return ask_layout.build(answer, CITATIONS, {"id": form, "slots": {"company": "青石"}})


def _text(html) -> str:
    return re.sub(r"<[^>]+>", "", str(html))


def test_a_hundred_split_into_parts_is_drawn_as_bars_with_the_table_underneath():
    html = str(_page(f"开头一段。\n\n## 账\n\n{SPLIT}").sections[0].html)
    figure, table = html.split("<details>")
    # 每一段的宽就是它的数，最长的那根（亏的那家，花了 123）铺满。
    assert re.findall(r'class="(p\d|rest)" style="--w:(\d+)"', figure) == [
        ("p1", "27"), ("p2", "38"), ("p3", "4"), ("rest", "31"), ("p1", "27"), ("p2", "42"), ("p4", "54")]
    assert '--m:123' in figure
    # 放不下数字的那一段写在条的外面；亏的写亏多少。
    assert "<span>税 4，剩 31</span>" in figure and "<span>亏 23</span>" in figure and '--w:4"></u>' in figure
    assert 'aria-label="每收 100 元。青石：房租 27，水电和修理 38，税 4，工资 0，剩下 31；隔壁：' in figure
    # 出处在表里，图上不重复。
    assert "/articles/1?chunk=0" in table and "10 ÷ 26 = 0.385" in table and "/articles/" not in figure
    assert "<summary>看表</summary>" in table and table.count("<tr>") == 3


def test_a_small_part_with_a_long_name_goes_under_the_bar():
    """12-23 写泡泡玛特那篇（回答 79）：「其他经营收支（净支出） 0.06，剩 45.5」写在条的右边，宽屏伸出了正文那一栏，
    手机上压着这一行的名字。"""
    table = ("| 每收 100 元 | 做货 | 店面和工资 | 利息、汇兑和别的净支出 | 剩下 |\n| - | - | - | - | - |\n"
             "| 青石 | 27.9 | 26.5 | 0.06 | 45.5 |\n| 隔壁 | 60 | 30 | 4 | 6 |")
    figure = str(_page(f"开头一段。\n\n## 账\n\n{table}").sections[0].html).split("<details>")[0]
    assert re.findall(r"<span>([^<]*)</span></div>(?:<small>([^<]*)</small>)?</div>", figure) == [
        ("剩 45.5", "利息、汇兑和别的净支出 0.06"), ("剩 6", "利息、汇兑和别的净支出 4")]
    # 窄得只剩一条缝的不画；哪一家都没画出来的，图例里也不列。
    assert re.findall(r'class="(p\d|rest)" style="--w:([\d.]+)"', figure) == [
        ("p1", "27.9"), ("p2", "26.5"), ("rest", "45.5"), ("p1", "60"), ("p2", "30"), ("p3", "4"), ("rest", "6")]
    assert '<i class="p3"></i>' in figure
    alone = str(_page(f"开头一段。\n\n## 账\n\n{table.rsplit(chr(10), 1)[0]}").sections[0].html)
    assert '<i class="p3"></i>' not in alone and "<small>利息、汇兑和别的净支出 0.06</small>" in alone
    # 剩下的那一格名字太长，条旁边只写「剩」，全名在图例里。
    named = table.replace("| 剩下 |", "| 归到股东名下的净利润 |")
    figure = str(_page(f"开头一段。\n\n## 账\n\n{named}").sections[0].html)
    assert "<span>剩 45.5</span>" in figure and '<i class="rest"></i>归到股东名下的净利润' in figure


@pytest.mark.parametrize("table", [
    # 加起来不到 100；写着别的字；花掉的是负数；块数太多；左上角没写 100 元。
    SPLIT.replace("| 4 |", "| 14 |"), SPLIT.replace("| 4 |", "| 没公布 |"),
    "| 每收 100 元 | 进货 | 利息 | 剩下 |\n| - | - | - | - |\n| 甲 | 90 | -5 | 15 |",
    "| 每收 100 元 | 一 | 二 | 三 | 四 | 五 | 剩 |\n| - | - | - | - | - | - | - |\n| 甲 | 20 | 20 | 20 | 20 | 9 | 11 |",
    SPLIT.replace("每收 100 元", "一家店"),
])
def test_a_split_that_does_not_add_up_stays_a_table(table):
    html = str(_page(f"开头一段。\n\n## 账\n\n{table}").sections[0].html)
    assert "class=\"split\"" not in html and "<table" in html and "<details>" not in html


def test_a_number_over_the_years_is_drawn_as_lines():
    html = str(_page(f"开头一段。\n\n## 门店\n\n{SHOPS}").sections[0].html)
    figure, table = html.split("<details>")
    # 横向按时间长短：2017 到 2026 是九年，2019 在 2/9 处。白鹭头一年没有数，从 2019 画起。
    one, two = re.findall(r'<path class="s\d" d="M([^"]+)"', figure)
    assert one.startswith("0.00 ") and " L22.22 " in one and two.startswith("22.22 ")
    assert "青石：2017 年 30，2019 年 160，2021 年 420，2026 年 1200；白鹭：2019 年 980，2021 年 820，" in figure
    # 名字写在线头上，单位补在数后面；不用再给图例。
    assert "<b>青石 </b>1200 家" in figure and "<b>白鹭 </b>400 多家" in figure and "<i class=\"s1\"></i>" not in figure
    assert "/articles/2?chunk=0" in table and "看表" in table


@pytest.mark.parametrize("table", [
    # 不到四年；年份倒着写；有一格写的不是数；四家；一家只有一个数；表头不是年份。
    "| 门店（家） | 2017 年 | 2019 年 | 2021 年 |\n| - | - | - | - |\n| 甲 | 1 | 2 | 3 |",
    "| 门店（家） | 2021 年 | 2019 年 | 2017 年 | 2015 年 |\n| - | - | - | - | - |\n| 甲 | 1 | 2 | 3 | 4 |",
    SHOPS.replace("| 420 |", "| 停业 |"),
    f"{YEARS}| 甲 | 1 | 2 | 3 | 4 |\n| 乙 | 1 | 2 | 3 | 4 |\n| 丙 | 1 | 2 | 3 | 4 |\n| 丁 | 1 | 2 | 3 | 4 |",
    f"{YEARS}| 甲 | 1 | 2 | 3 | 4 |\n| 乙 | | | | 4 |",
    "| | 开市客 | 山姆 | 沃尔玛 | 盒马 |\n| - | - | - | - | - |\n| 门店 | 1 | 2 | 3 | 4 |",
    f"{YEARS}| 甲 | 0 | 0 | 0 | 0 |",
])
def test_a_table_that_is_not_a_number_over_the_years_stays_a_table(table):
    html = str(_page(f"开头一段。\n\n## 门店\n\n{table}").sections[0].html)
    assert "class=\"lines\"" not in html and "<table" in html


def _boxes(html: str, size: str) -> list[tuple[float, float, float, float]]:
    """按 ask.css 的写法算出每个数占的地方：离点 7 像素，一行 20 像素高。"""
    width, height = ask_figures.SIZES[size]
    layer = html.split(f'<div class="{size}">')[1].split("</div>")[0]
    out = []
    for side, x, y, text in re.findall(r'<span class="(\w\w)" style="--x:([\d.]+)%;--y:([\d.]+)%">(.*?)</span>', layer):
        x, y, wide = float(x) / 100 * width, float(y) / 100 * height, ask_figures._wide(_text(text))
        left = x - {"l": wide, "c": wide / 2, "r": 0}[side[1]]
        foot = y + 7 if side[0] == "a" else y - 27
        out.append((left, foot, left + wide, foot + 20))
    return out


@pytest.mark.parametrize("rows", [
    ["| 淘宝 | 4.9 | 6.4 | 7.8 | 8.8 | 9.1 | 9.2 |", "| 京东 | 2.3 | 3.1 | 4.7 | 5.9 | 6.0 | 6.1 |",
     "| 拼多多 | | 4.2 | 7.9 | 8.9 | 9.0 | 9.2 |"],
    ["| 泡泡玛特 | 16.8 | 25.1 | 44.9 | 46.2 | 63.0 | 371.2 |"],
    ["| 名字很长很长的一家公司 | 90 | 89 | 88 | 87 | 86 | 85 |", "| 另一家名字很长的 | 85 | 86 | 87 | 88 | 89 | 90 |"],
    ["| 甲 | -12 | -3 | 4 | 9 | -8 | 2 |", "| 乙 | 3 | 3 | 3 | 3 | 3 | 3 |"],
])
def test_numbers_beside_the_points_never_overlap_or_leave_the_chart(rows):
    head = "| 收入（亿元） | 2019 | 2020 | 2021 | 2022 | 2023 | 2024 |\n| - | - | - | - | - | - | - |\n"
    html = str(_page(f"开头。\n\n## 收入\n\n{head}" + "\n".join(rows)).sections[0].html).split("<details>")[0]
    assert "class=\"lines\"" in html
    for size, (width, height) in ask_figures.SIZES.items():
        boxes = _boxes(html, size)
        # 头一条线的最后一个数一定写得下。
        assert boxes and all(left >= -1 and right <= width + 1 and foot >= 0 for left, foot, right, _top in boxes)
        assert all(top <= height + 1 for *_rest, top in boxes)
        for at, one in enumerate(boxes):
            for two in boxes[at + 1:]:
                assert one[2] <= two[0] or two[2] <= one[0] or one[3] <= two[1] or two[3] <= one[1], (one, two)


def test_the_ring_is_drawn_across_the_top_and_keeps_its_sources():
    page = _page(f"开头一段[1]。\n\n{RING}\n\n## 账\n\n正文[2]。")
    ring = str(page.figure)
    assert 'class="track paid" style="--n:3"' in ring and "<table" not in ring and "一圈" not in ring
    assert re.findall(r"<li><b>(.*?)</b>", ring) == ["开得密", "修得快", "客人回头"]
    # 收钱的那一环标出来，最后一环怎么推着第一环写在底下。
    assert re.search(r"<em><label[^>]*>一次 9 元</label>.*</em></li></ol><figcaption><label[^>]*>赚来的钱再", ring)
    assert ring.count("/articles/1?chunk=0") == 2 and ring.count("/articles/2?chunk=0") == 2
    # 一页上每处出处的编号各不相同。
    whole = str(page.lead) + ring + str(page.sections[0].html)
    ids = re.findall(r'type="checkbox" id="(\w+)"', whole)
    assert len(ids) == len(set(ids)) == 6 and not page.intro


def test_every_cell_of_the_ring_is_shown():
    """12-23 写泡泡玛特那篇（回答 79）：「收钱」那一环只写了收的钱，没写做到什么样，整张表就没画成圈。"""
    rows = [["一圈", "做到什么样", "收的钱"], ["签形象", "先备货试卖", ""], ["收钱", "", "一年 371 亿元"],
            ["授权", "给别人用", "再收一笔"], ["会员", "", "年费"], ["回到开头", "再签", ""]]
    assert ask_figures.is_ring(rows)
    ring = str(ask_figures.ring(rows, lambda row, column: ask_figures.Markup(rows[row][column])))
    assert re.findall(r"<li><b>(.*?)</b><span>(.*?)</span>(.*?)</li>", ring) == [
        ("签形象", "先备货试卖", ""), ("收钱", "", "<em>一年 371 亿元</em>"), ("授权", "给别人用，再收一笔", ""),
        ("会员", "年费", ""),
    ]


@pytest.mark.parametrize("table", [
    RING.replace("一圈", "业务"), RING.replace("两小时内有人到[2]", ""),
    RING.replace("| 修得快 | 两小时内有人到[2] | |\n", ""),
])
def test_other_tables_at_the_top_are_not_taken_for_a_ring(table):
    page = _page(f"开头一段。\n\n{table}\n\n## 账\n\n正文。")
    assert not page.figure and "<table" in str(page.intro) and "开得密" in str(page.intro)


def test_a_ring_without_a_price_or_a_way_back_is_still_drawn():
    table = "| 一环 | 做到什么样 |\n| - | - |\n| 甲 | 一 |\n| 乙 | 二 |\n| 丙 | 三 |"
    ring = str(_page(f"开头一段。\n\n{table}\n\n## 账\n\n正文。").figure)
    assert 'class="track" style="--n:3"' in ring and "<em>" not in ring and "<figcaption>" not in ring
    # 不在开头的照表格排：正文那一栏放不下一整圈。
    later = _page(f"开头一段。\n\n## 账\n\n{table}")
    assert not later.figure and "<table" in str(later.sections[0].html)
