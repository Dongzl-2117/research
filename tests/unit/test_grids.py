"""文章里的表格：图片里识出来的一行写成「门店租金 | 30% | 12%」，搜索页和 AI 整理把它排回一张表。"""

import re

import pytest

from researchlib import grids, readable
from researchlib.grids import Grid
from researchlib.web import passages

COSTS = [
    "单杯成本拆开看", "单位：元",
    "成本 | 青石咖啡 | 隔壁",
    "原料 | 3.2 | 4.1",
    "门店租金 | 6.0 | 2.4",
    "人工 | 5.6 | 4.4",
    "折旧 | 1.1 | 0.9",
    "外卖平台 | 0.8 | 1.5",
    "两家的差别在租金：青石的店开在街角，客人坐下来不走。",
]


@pytest.mark.parametrize("lines, found", [
    (COSTS, [Grid(2, 7, True)]),
    # 列名是年份、季度的也是列名；没有列名的（上半张表切在前一块里）第一行就是数。
    (["| 2019-03 | 1FQ2023 | 截至2025年12月31日止年度", "营业收入 | 100.00 | 39.4 | 5,472"], [Grid(0, 1, True)]),
    (["青石咖啡 | 88.76 | -0.17%", "隔壁 | 48.75 | 1.55%"], [Grid(0, 1, False)]),
    # 全是字的表，列名比格子短得多。
    (["品牌 | 谁找点位 | 谁拍板", "青石咖啡 | 总部找，加盟商只能提建议 | 总部说了算，每家店都批"], [Grid(0, 1, True)]),
    (["北区 | 黑吉辽蒙鲁 | 王小明", "东区 | 江浙沪皖赣闽 | 李四"], [Grid(0, 1, False)]),
    # 列名是几款产品，名字里带着编号；一格一个名字、一个数都没有的图，第一行不是列名。
    (["| 青石 L7 | Hy4 | GLM 5.1", "价钱 | 26.8 | 21.9 | 30.5", "续航 | 520 | 610 | 480"], [Grid(0, 2, True)]),
    (["青石 PLUS | 飞鱼 DM | 隔壁 EV", "青石 L7 | 白云 S7 | 飞鱼 001"], [Grid(0, 1, False)]),
    # 写着字的一列里夹着一两个数，第一行还是普通一行。
    (["青石 PLUS | 飞鱼 DM", "青石 L7 | 白云 S7", "青石 L6 | 白云 6", "隔壁 EV | 飞鱼 001"], [Grid(0, 3, False)]),
    (["账号 | 青石看十年", "标题 | 为什么租金便宜是个错觉？", "类型 | 转载", "时间 | 3 天前"], [Grid(0, 3, False)]),
    # 格数不一样的是两张表，隔着一句话的也是。
    (["甲 | 1", "乙 | 2", "丙 | 3 | 4", "丁 | 5 | 6"], [Grid(0, 1, False), Grid(2, 3, False)]),
    # 署名、单独一行标题、只有行名没认出数的图：不是表。
    (["文 | 王小明", "编辑 | 李四", "题图 | 青石咖啡"], []),
    (["咖啡店开得太密 | 年终回望 ②", "正文从这里开始。"], []),
    (["业务 | 2023 | 2024", "咖啡 |  | ", "面包 |  | "], []),
    (["大道总纲 | 问答录", "青石咖啡 | 访谈"], []),
])
def test_which_lines_make_a_table(lines, found):
    assert grids.grids(lines) == found


@pytest.mark.parametrize("cell, number", [
    ("12% - 15%", True), ("约1.33亿股", True), ("850 - 900（崩盘）", True), ("$106 (1999.12)", True),
    ("RMB 23", True), ("CA$34.08", True), ("超20亿", True), ("最高 378 元", True), ("第3", True),
    ("2016年一季度", False), ("2025E", False), ("拼多多3人团", False), ("iPhone 17", False), ("", False),
    # 名字里带着的编号。
    ("青石 L7", False), ("GLM 5.1", False), ("GPT-4o", False), ("沪深300", False), ("极氪 001", False), ("FY27", False),
])
def test_a_number_is_told_from_a_period_and_a_name(cell, number):
    assert grids.number(cell) is number


def _shown(lines, first, last, key=None):
    every = readable.units(lines)
    return readable.gridded(readable.show(lines, every[first], every[last], key))


def test_a_row_is_shown_whole_with_the_names_above_it():
    """挑中一行，表名、列名都摆，再带下面几行；不是表的那句照旧收着。"""
    shown = _shown(COSTS, 4, 4)
    assert shown.text.split("\n") == [*COSTS[:3], *COSTS[4:8]]
    assert [look for ((_text, look),) in shown.lines[:2]] == ["name", "name"]
    assert shown.hidden == len(COSTS[3]) + len(COSTS[8])
    # 格子里写着两句话的，挑中一句也整行摆。
    long = ["成本 | 青石咖啡 | 差在哪里", "租金 | 30% | 店开在街角。客人坐下来不走。", "人工 | 28% | 差不多。"]
    every = readable.units(long)
    assert [unit.line for unit in every] == [0, 1, 1, 2]
    assert _shown(long, 2, 2).text == "\n".join(long)
    # 表格一行都没挑中的，不动。
    apart = readable.show(COSTS, readable.units(COSTS)[8], readable.units(COSTS)[8])
    assert readable.gridded(apart) == apart


def test_a_long_table_shows_only_a_few_rows():
    rows = [f"第{n}家店 | {n * 7} | {n * 3}%" for n in range(1, 30)]
    shown = _shown(["店 | 客人 | 回头客", *rows], 3, 3)
    assert shown.text.split("\n") == ["店 | 客人 | 回头客", *rows[2:6]]


def test_the_table_is_drawn_with_its_columns():
    html = str(passages.words(_shown(COSTS, 4, 4, (4, 0, 4))))
    assert html.startswith('<p class="unit">单杯成本拆开看</p><p class="unit">单位：元</p>')
    assert '<div class="figures drawn"><table>' in html
    assert '<thead><tr><td>成本</td><th scope="col">青石咖啡</th><th scope="col">隔壁</th></tr></thead>' in html
    assert '<tr class="rest"><th scope="row">原料</th><td>3.2</td><td>4.1</td></tr>' in html
    assert '<tr><th scope="row"><mark>门店租金</mark></th><td>6.0</td><td>2.4</td></tr>' in html
    assert html.endswith('</table></div><p class="rest">两家的差别在租金：青石的店开在街角，客人坐下来不走。</p>')
    assert "|" not in re.sub(r"<[^>]+>", "", html)


def test_cells_with_sentences_carry_their_column_names():
    """手机上一行拆成一段，靠 data-name 写出这一格是哪一列的；写着字的列靠左。原文里的标签照字显示。"""
    lines = [
        "成本 | 青石咖啡 | 差在哪里",
        "租金 | 30% | <b>青石</b>开在街角的大店，客人坐下来不走，面积大、装修也贵；隔壁只做外带。",
        "人工 | 28% | 差不多",
    ]
    html = str(passages.words(_shown(lines, 1, 1)))
    assert '<div class="figures drawn told"><table>' in html
    assert '<td data-name="青石咖啡">30%</td>' in html
    assert '<td class="text wrap" data-name="差在哪里">&lt;b&gt;青石&lt;/b&gt;开在街角' in html
    assert '<td class="text" data-name="差在哪里">差不多</td>' in html
    wide = ["门店 | 一月 | 二月 | 三月 | 四月", "青石 | 1 | 2 | 3 | 4"]
    assert 'role="region" aria-label="数据表，可左右滑动"' in str(passages.words(_shown(wide, 0, 0)))


def test_lines_that_are_not_a_table_stay_as_written():
    lines = ["开店手记 | 问答录", "青石咖啡 | 访谈", "青石咖啡今天开了第一百家店。"]
    assert str(passages.words(_shown(lines, 0, 2))) == "".join(f"<p>{line}</p>" for line in lines)
