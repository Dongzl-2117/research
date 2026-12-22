"""财报 PDF 转文字：靠对齐排的表、框线表、断行接段落、跨页跨栏、页眉页脚。

版面用造出来的字拼（每个字的位置自己给），不放真财报。最后一条用 pypdfium2 现写一份小 PDF，从文件走一遍。
"""

import io
from collections import Counter

import pypdfium2 as pdfium
import pypdfium2.raw as raw
import pytest

from researchlib.filings.pdf import (
    Block,
    Char,
    Filing,
    Page,
    Table,
    convert,
    garbled,
    grid_tables,
    line_pitch,
    paragraphs,
    right_edge,
    spaced_tables,
    table_md,
    to_lines,
    two_columns,
    zones,
)
from researchlib.filings.pdf import _drop_furniture as drop_furniture
from researchlib.filings.pdf import _drop_slivers as drop_slivers
from researchlib.filings.pdf import _join_pages as join_pages
from researchlib.filings.pdf import _join_tables as join_tables
from researchlib.filings.pdf import _one_statement as one_statement
from researchlib.filings.pdf import _zone_blocks as zone_blocks

EM = 10.0


def width_of(text: str, em: float = EM) -> float:
    return sum(em * (1.0 if ord(c) > 0x2E80 else 0.5) for c in text)


def chars(text: str, x: float, base: float, *, em: float = EM, bold: bool = False, right: float | None = None) -> list:
    """从 x 开始排一截字；给了 right 就靠右排到那里。汉字占一个字号宽，数字、字母占半个。"""
    if right is not None:
        x = right - width_of(text, em)
    out = []
    for c in text:
        w = width_of(c, em)
        out.append(Char(c, x, x + w, base - 0.9 * em, base + 0.2 * em, base, 1.1 * em, x + w / 2, em, bold))
        x += w
    return out


def row(base: float, label: str, *values: str, rights=(300, 400), x: float = 50, bold: bool = False) -> list:
    out = chars(label, x, base, bold=bold)
    for value, right in zip(values, rights, strict=False):
        out += chars(value, 0, base, right=right, bold=bold)
    return out


def tables_in(found: list) -> list:
    return [item for item in found if not hasattr(item, "segs")]


def page_of(found: list, *, hlines=(), vlines=(), number: int = 1) -> Page:
    return Page(number, 595, 842, found, list(hlines), list(vlines), list(hlines))


# ---- 靠对齐排的表 ----------------------------------------------------------------------------


def test_numbers_lined_up_on_the_right_become_columns():
    found = (row(100, "", "2025年", "2024年") + row(120, "收入", "5,472,839", "1,524,521")
             + row(140, "存货", "82", "(7)"))
    tables = tables_in(spaced_tables(to_lines(found, 3), 50, 400, []))
    assert len(tables) == 1
    assert tables[0].rows == [["", "2025年", "2024年"], ["收入", "5,472,839", "1,524,521"], ["存货", "82", "(7)"]]
    assert tables[0].header_rows == 1 and tables[0].page == 3


def test_a_heading_over_a_rule_covers_the_columns_under_it():
    """「截至6月30日止六个月」下面画着一条横线，横线盖着两列，两列的表头都带上它。"""
    found = (chars("截至6月30日止六个月", 0, 80, right=370) + row(100, "", "2026年", "2025年")
             + row(120, "收入", "200", "100") + row(140, "成本", "90", "50"))
    rules = [(83.0, 262.0, 400.0)]
    table = tables_in(spaced_tables(to_lines(found), 50, 400, rules))[0]
    assert table.rows[0] == ["", "截至6月30日止六个月 2026年", "截至6月30日止六个月 2025年"]


def test_a_label_folded_onto_two_lines_is_one_row():
    found = (row(100, "", "2025年", "2024年") + row(120, "物业、厂房", "10", "20")
             + chars("按公允价值计入损益的金融资产及", 50, 140) + row(152, "其他投资", "30", "40"))
    table = tables_in(spaced_tables(to_lines(found), 50, 400, []))[0]
    assert ["按公允价值计入损益的金融资产及其他投资", "30", "40"] in table.rows


def test_two_rows_printed_very_close_stay_two_rows():
    """行距比字框还小：下一行的字压在上一行下面，不并进同一行。"""
    found = row(100.0, "收入", "200", "100") + row(102.4, "成本", "90", "50")
    texts = [line.text for line in to_lines(found)]
    assert texts == ["收入  200  100", "成本  90  50"]


def test_figures_glued_together_are_cut_at_the_unit():
    lines = to_lines(chars("毛利率", 50, 100) + chars("12.3%4.5%", 200, 100))
    assert [seg.text for seg in lines[0].segs] == ["毛利率", "12.3%", "4.5%"]


@pytest.mark.parametrize(("glued", "cut"), [
    ("(252,762)(134,617,081)", ["(252,762)", "(134,617,081)"]),
    ("7,451,119,051961,119,051", ["7,451,119,051", "961,119,051"]),
    ("9,117,19818,733,984", ["9,117,198", "18,733,984"]),
    ("1,234,56712.5%", ["1,234,567", "12.5%"]),
    ("1,234,567.89", ["1,234,567.89"]),
    ("5,472,839(1)", ["5,472,839(1)"]),
])
def test_two_amounts_that_touch_are_cut_where_the_thousands_end(glued, cut):
    """相邻两列的数很长时中间没有缝。千分位后面一定正好三位，多出来的是下一个数。"""
    line, = to_lines(chars("销售成本", 50, 100) + chars(glued, 300, 100))
    assert [seg.text for seg in line.segs] == ["销售成本", *cut]


def test_a_raised_note_mark_is_not_read_as_part_of_the_number():
    found = chars("1,234", 200, 100) + chars("2", 225, 96, em=6)
    assert to_lines(found)[0].text == "1,234²"


def test_a_folded_label_that_ends_in_a_number_is_not_a_number_column():
    """「人民币6亿元）」折到第二行，自己占一截、像个数，不能把数字列的起点算到左边去，把表拦腰截断。"""
    found = (row(100, "", "2025年", "2024年") + row(120, "现金", "300", "200")
             + chars("应收款项（其中消费信贷分别为5亿元及", 50, 140) + row(152, "6亿元）", "30", "40")
             + row(172, "流动资产总额", "330", "240") + chars("非流动资产", 50, 200) + row(215, "商誉", "8", "9"))
    table, = tables_in(spaced_tables(to_lines(found), 50, 400, []))
    assert table.rows[0] == ["", "2025年", "2024年"]
    assert [r[0] for r in table.rows[-2:]] == ["非流动资产", "商誉"]


def test_a_header_far_above_the_first_row_is_still_its_header():
    found = (chars("资产", 50, 100) + chars("附注七", 180, 100)
             + chars("2025年12月31日", 0, 100, right=300) + chars("2024年12月31日", 0, 100, right=400)
             + chars("流动资产", 50, 145) + row(160, "货币资金", "20", "10") + row(175, "存货", "5", "4"))
    table, = tables_in(spaced_tables(to_lines(found), 50, 400, []))
    assert table.header_rows == 1
    assert table.rows[0][1:] == ["2025年12月31日", "2024年12月31日"]


def test_a_header_with_worded_columns_between_the_label_and_the_figures():
    found = (chars("借款人", 50, 100) + chars("行业", 120, 100) + row(100, "", "贷款金额", "占比")
             + chars("甲", 50, 120) + chars("交通运输业", 120, 120) + row(120, "", "27,386", "1.88")
             + chars("乙", 50, 140) + chars("制造业", 120, 140) + row(140, "", "25,782", "1.77"))
    table, = tables_in(spaced_tables(to_lines(found), 50, 400, []))
    assert table.rows[0] == ["借款人 行业", "贷款金额", "占比"]
    assert table.rows[1] == ["甲 交通运输业", "27,386", "1.88"]


def test_a_rule_under_every_column_says_nothing_about_what_a_year_covers():
    """每一列各画一截横线时，「2025年」居中压在三列上，底下那截线只有中间一列宽，照样管三列。"""
    names = ["账面余额", "减值准备", "账面价值"] * 2
    rights = [170, 230, 290, 360, 420, 480]
    found = chars("2025年", 187.5, 80) + chars("2024年", 377.5, 80) + chars("项目", 50, 100)
    for name, right in zip(names, rights, strict=True):
        found += chars(name, 0, 100, right=right)
    for i in range(2):
        found += row(120 + 20 * i, f"第{i}项", "5,479", "-", "5,479", "6,783", "-", "6,783", rights=rights)
    rules = [(83.0, right - 45.0, right + 2.0) for right in rights]
    table, = tables_in(spaced_tables(to_lines(found), 50, 480, rules))
    assert table.rows[0][1:] == [f"2025年 {name}" for name in names[:3]] + [f"2024年 {name}" for name in names[3:]]


def test_a_note_table_under_a_statement_takes_its_column_names():
    """报表后面「包括股权激励费用如下：」带一张小表，不再印表头，各列和报表对齐。"""
    found = (row(100, "", "2026年", "2025年") + row(120, "收入", "500", "400") + row(140, "成本", "300", "200")
             + chars("*计入以上所述营业费用的股权报酬费用如下：这里写得长一些", 50, 200)
             + row(230, "研发", "(25)", "33") + row(245, "行政", "24", "(23)"))
    statement, note = tables_in(spaced_tables(to_lines(found), 50, 400, []))
    assert note.rows[0] == ["", "2026年", "2025年"] and note.header_rows == 1
    assert note.rows[1] == ["研发", "(25)", "33"]


def test_a_table_whose_columns_sit_elsewhere_is_left_without_names():
    found = (row(100, "", "2026年", "2025年") + row(120, "收入", "500", "400")
             + chars("另一张表的各列排在别处，列名没有认出来，不能照抄上面那张的。", 50, 200)
             + row(230, "研发", "25", "33", rights=(250, 350)) + row(245, "行政", "24", "23", rights=(250, 350)))
    other = tables_in(spaced_tables(to_lines(found), 50, 400, []))[1]
    assert other.header_rows == 0


def test_a_long_share_capital_label_keeps_its_header():
    """股本那一行的项目名能折成七八行，表头在它上面，数在最后一行。"""
    label = ["普通股（面值0.00002美元；25,000,000股", "已授权，截至2026年6月30日及2025年",
             "12月31日均包括24,114,698股A类普通股", "及885,301,280股B类普通股。截至2026年",
             "6月30日，3,326,488,417股A类普通股已发", "行，分别有135,950,651股及139,447,770股"]
    found = row(100, "", "2026年", "2025年") + chars("股东权益", 50, 120)
    for i, text in enumerate(label):
        found += chars(text, 50, 132 + 12 * i, em=9)
    found += row(132 + 12 * len(label), "已发行及流通在外）", "443", "450") + row(230, "库存股份", "(57)", "(84)")
    table, = tables_in(spaced_tables(to_lines(found), 50, 400, []))
    assert table.rows[0] == ["", "2026年", "2025年"]
    assert table.rows[2][0].startswith("普通股（面值0.00002美元") and table.rows[2][1:] == ["443", "450"]


def test_a_triangle_stays_with_the_change_it_marks():
    found = row(100, "负债比率", "18.2", "20.3") + chars("▼", 420, 100) + chars("2.1", 0, 100, right=460)
    line, = to_lines(found)
    assert [seg.text for seg in line.segs] == ["负债比率", "18.2", "20.3", "▼2.1"]


def table_of(found: list, *, right: float = 400, rules=()) -> Table:
    table, = tables_in(spaced_tables(to_lines(found), 50, right, list(rules)))
    return table


def test_a_unit_for_the_whole_table_does_not_stick_to_one_column():
    """「（以百萬計，百分比除外）」居中印在列名底下，压着中间两列：放到表头第一格，两列各是各的币种。"""
    rights = (260, 320, 380, 430)
    found = (row(100, "", "2025年", "2026年", "2026年", "%同比", rights=rights)
             + row(114, "", "人民币", "人民币", "美元", "变动", rights=rights)
             + chars("（以百万计，百分比除外）", 215, 128)
             + row(150, "收入", "247,795", "271,519", "40,498", "10%", rights=rights)
             + row(165, "成本", "150,781", "168,476", "25,129", "12%", rights=rights))
    table = table_of(found, right=430)
    assert table.rows[0] == ["（以百万计，百分比除外）", "2025年 人民币", "2026年 人民币", "2026年 美元", "%同比 变动"]


@pytest.mark.parametrize("note", ["4", "四(48)", "四(64)(d)"])
def test_a_note_number_glued_to_two_long_amounts_does_not_cut_the_statement(note):
    """数太长，附注号和两年的数挨成一截：这一行没认出来，利润表就从这里断成两张，后一张没有列名。"""
    rights = (264, 331, 397)
    found = (row(100, "", "附注", "2025年", "2024年", rights=rights)
             + row(120, "营业收入", note, "458,502,407", "409,084,266", rights=rights)
             + row(135, "营业成本", note, "(335,989,528)", "(299,584,935)", rights=rights)
             + row(150, "销售费用", note, "(42,891,490)", "(38,753,649)", rights=rights))
    table = table_of(found)
    assert table.rows[0] == ["", "附注", "2025年", "2024年"]
    assert table.rows[2] == ["营业成本", note, "(335,989,528)", "(299,584,935)"]


PAIRS = (230, 300, 370, 440)


def test_a_date_over_two_columns_is_not_cut_in_half():
    """「2026年3月31日」压着「金额」「百分比」两列，不拆成「2026年3月」和「31日」；底下的列名成组重复，一组归一个日期。"""
    found = (chars("2026年3月31日", 215, 100) + chars("2025年3月31日", 355, 100)
             + row(114, "", "金额", "百分比", "金额", "百分比", rights=PAIRS)
             + row(130, "收入", "79,277", "80.0%", "92,713", "83.3%", rights=PAIRS)
             + row(145, "其他", "19,864", "20.0%", "18,580", "16.7%", rights=PAIRS))
    assert table_of(found, right=440).rows[0][1:] == [
        "2026年3月31日 金额", "2026年3月31日 百分比", "2025年3月31日 金额", "2025年3月31日 百分比"]


def test_two_long_dates_set_as_one_run_go_to_their_own_groups():
    found = (chars("二零二二年十二月三十一日二零二一年十二月三十一日", 190, 100, em=11)
             + row(114, "", "金额", "百分比", "金额", "百分比", rights=PAIRS)
             + row(130, "收入", "70,417", "49%", "71,913", "50%", rights=PAIRS)
             + row(145, "其他", "10,417", "51%", "11,913", "50%", rights=PAIRS))
    assert table_of(found, right=440).rows[0][1:] == [
        "二零二二年十二月三十一日 金额", "二零二二年十二月三十一日 百分比",
        "二零二一年十二月三十一日 金额", "二零二一年十二月三十一日 百分比"]


def test_one_date_over_the_whole_table_covers_every_column():
    rights = (190, 250, 310, 370, 430)
    names = ("已报告", "股份酬金", "投资收益", "摊销", "调整后")
    found = (chars("截至二零二二年十二月三十一日止三个月", 200, 100) + row(114, "", *names, rights=rights)
             + row(130, "经营盈利", "116", "5", "(107)", "1", "39", rights=rights)
             + row(145, "期内盈利", "106", "7", "(107)", "2", "30", rights=rights))
    period = "截至二零二二年十二月三十一日止三个月"
    assert table_of(found, right=430).rows[0][1:] == [f"{period} {name}" for name in names]


def test_a_year_is_not_spread_over_columns_that_name_another_year():
    """「2026年」下一行是「余下时间」，旁边几列写着 2027 年、2028 年。"""
    rights = (200, 270, 330, 390)
    found = (chars("2026年", 0, 100, right=270)
             + row(114, "", "总计", "余下时间", "2027年", "2028年", rights=rights)
             + row(130, "借款", "277,496", "85,807", "191,689", "12,000", rights=rights)
             + row(145, "租赁", "13,146,031", "5,196,683", "4,528,106", "1,778,956", rights=rights))
    assert table_of(found, right=390).rows[0][1:] == ["总计", "2026年 余下时间", "2027年", "2028年"]


def test_corner_words_on_a_line_of_their_own_do_not_hide_the_years_above():
    """「项目」「附注」竖着居中，夹在年份和「合并 公司」两行中间。"""
    found = (row(100, "", "2025年度", "2025年度") + chars("项目", 50, 112) + row(124, "", "合并", "公司")
             + row(145, "营业收入", "308,226,647", "936,519") + row(160, "营业成本", "(267,178,276)", "(63,771)"))
    assert table_of(found).rows[0] == ["项目", "2025年度 合并", "2025年度 公司"]


def test_later_parts_of_a_statement_take_their_years_from_the_first():
    """年份只印在最上面，下面几段只重印单位。另起的表有自己的列名，不添。"""
    found = (row(100, "", "2025年", "2024年", "变幅", rights=(260, 330, 400))
             + row(112, "", "（百万元）", "（百万元）", "(%)", rights=(260, 330, 400))
             + row(130, "收入", "80,219", "70,826", "13.3", rights=(260, 330, 400))
             + row(160, "", "（日）", "（日）", "（日）", rights=(260, 330, 400))
             + row(175, "平均存货周转日数", "137", "123", "14", rights=(260, 330, 400))
             + row(205, "", "股份数目", "面值", "占比", rights=(260, 330, 400))
             + row(220, "已发行", "1,342", "884", "9.9", rights=(260, 330, 400)))
    first, later, other = tables_in(spaced_tables(to_lines(found), 50, 400, []))
    assert first.rows[0] == ["", "2025年 （百万元）", "2024年 （百万元）", "变幅 (%)"]
    assert later.rows[0] == ["", "2025年 （日）", "2024年 （日）", "变幅 （日）"]
    assert other.rows[0] == ["", "股份数目", "面值", "占比"]


def test_total_rows_drawn_between_rules_go_back_into_the_statement():
    """合计那几行上下各有一道横线，被当成一行一张的小框线表：列名还是上面那张的，接回去。"""
    names = ["", "2025年", "2024年"]
    statement = Table([names, ["经营现金流", "3,521", "8,680"]], 100, 130, 1, 1, (260, 400), False, 1)
    total = Table([["现金变动净额", "5,584", "(11,685)"]], 132, 145, 1, 0, (50, 180, 262), True, 1)
    after = Table([["期初现金", "51,323", "77,593"]], 147, 160, 1, 0, (260, 400), False, 1)
    other = Table([["甲", "1,000", "2,000"]], 170, 180, 1, 0, (230, 330), False, 1)
    blocks = [Block("t", 1, table=table, last_page=1) for table in (statement, total, after, other)]
    first, apart = one_statement(blocks)
    assert [row[0] for row in first.table.rows] == ["", "经营现金流", "现金变动净额", "期初现金"]
    assert apart.table is other


def test_repeated_groups_of_names_take_their_years_from_the_part_above():
    names = ("平均余额", "利息", "成本率%")
    rights = (170, 220, 270, 340, 390, 440)
    figures = ("9,202", "107", "1.17", "8,515", "130", "1.54")
    found = (chars("2025年", 175, 100) + chars("2024年", 345, 100) + row(112, "", *names, *names, rights=rights)
             + row(128, "生息资产", *figures, rights=rights) + row(143, "投资", *figures, rights=rights)
             + row(175, "", *names, *names, rights=rights) + row(190, "计息负债", *figures, rights=rights)
             + row(205, "存款", *figures, rights=rights))
    _above, below = tables_in(spaced_tables(to_lines(found), 50, 440, []))
    assert below.rows[0][1:] == [f"2025年 {name}" for name in names] + [f"2024年 {name}" for name in names]


def test_a_dash_with_a_footnote_star_is_a_figure():
    found = (row(100, "", "2026年", "2025年") + row(120, "汇率影响", "—*", "—*")
             + row(135, "现金净增加", "(13,470)", "8,060"))
    table = table_of(found)
    assert table.header_rows == 1 and table.rows[:2] == [["", "2026年", "2025年"], ["汇率影响", "—*", "—*"]]


# ---- 有框线的表 ------------------------------------------------------------------------------


def _box(rows: int, columns: tuple[float, ...], top: float = 90, height: float = 20):
    hlines = [(top + i * height, columns[0], columns[-1]) for i in range(rows + 1)]
    vlines = [(x, top, top + rows * height) for x in columns]
    return hlines, vlines


def test_ruled_table_follows_its_lines():
    hlines, vlines = _box(3, (50, 200, 300, 400))
    found = []
    for i, cells in enumerate([("项目", "2025年", "2024年"), ("收入", "20", "10"), ("成本", "9", "5")]):
        for text, x in zip(cells, (55, 205, 305), strict=True):
            found += chars(text, x, 105 + 20 * i)
    tables, used = grid_tables(page_of(found, hlines=hlines, vlines=vlines))
    assert len(tables) == 1
    assert tables[0].rows == [["项目", "2025年", "2024年"], ["收入", "20", "10"], ["成本", "9", "5"]]
    assert tables[0].ruled and tables[0].header_rows == 1
    assert len(used) == len(found)


def test_the_row_at_a_page_cut_stays_in_its_table():
    """翻页时表格从两行中间断开，断口上没有横线：竖线还画着，页顶这一行照样在表里，说明列里折行的字也不散到外面。"""
    hlines, vlines = _box(3, (50, 200, 300, 400, 520))
    found = [c for i, (label, *values) in enumerate([
        ("递延税项", "289,532", "253,343"), ("商誉", "229,111", "223,917"), ("借款", "186,720", "13,773")])
        for text, x in zip((label, *values), (55, 205, 305), strict=True) for c in chars(text, x, 105 + 20 * i)]
    found += chars("主要来自未实", 405, 100) + chars("现利润", 405, 109) + chars("并购", 405, 125)
    table, = grid_tables(page_of(found, hlines=hlines[1:], vlines=vlines))[0]
    assert table.rows == [["递延税项", "289,532", "253,343", "主要来自未实现利润"],
                          ["商誉", "229,111", "223,917", "并购"], ["借款", "186,720", "13,773", ""]]


def test_underlines_and_shading_are_not_taken_for_a_frame():
    """数字下面的横线和底纹的边围出几个框，可行名和第一列的数在同一个框里：这不是表格的框线。"""
    found = [c for i, (label, *values) in enumerate([
        ("毛利总额", "8,970,218", "4,469,001", "5,130,629"), ("费用总额", "(5,266,904)", "(5,646,202)", "(5,573,217)"),
        ("经营利润", "3,703,314", "(1,177,201)", "(442,588)")]) for c in row(100 + i * 20, label, *values,
                                                                       rights=(300, 400, 500))]
    edges = (50, 310, 410, 510)
    lines = [(90 + 20 * i, edges[0], edges[-1]) for i in range(4)]
    assert grid_tables(page_of(found, hlines=lines, vlines=[(x, 90, 150) for x in edges])) == ([], set())


def test_a_statement_with_only_upright_lines_is_left_to_alignment():
    """只画竖线、没有横线：一整列的数都落在一格里，不能当成一格。"""
    hlines, vlines = _box(1, (50, 200, 300, 400), height=200)
    found = []
    for i in range(8):
        for text, x in (("项目名", 55), (f"{i + 1},234", 205), (f"{i + 1},567", 305)):
            found += chars(text, x, 105 + 20 * i)
    assert grid_tables(page_of(found, hlines=hlines, vlines=vlines)) == ([], set())


def _framed(rows: list[list[str]], columns: tuple[float, ...], *, number: int = 1) -> Page:
    hlines, vlines = _box(len(rows), columns)
    found = []
    for i, cells in enumerate(rows):
        for text, x in zip(cells, columns, strict=False):
            found += chars(text, x + 5, 105 + 20 * i)
    return page_of(found, hlines=hlines, vlines=vlines, number=number)


def _over_two_pages(first: list[list[str]], second: list[list[str]], edges: tuple, below: tuple) -> list[Block]:
    tables = [*grid_tables(_framed(first, edges))[0], *grid_tables(_framed(second, below, number=2))[0]]
    return join_pages([Block("t", at + 1, table=table, last_page=at + 1) for at, table in enumerate(tables)])


def test_a_header_alone_at_the_foot_of_a_page_goes_with_the_rows_on_the_next():
    """页码跟着数走：表头在第 1 页，数在第 2 页，点开要看到数。"""
    edges = (50, 200, 300, 400)
    block, = _over_two_pages([["项目", "第一季度", "第二季度"]],
                             [["营业收入", "84,704", "94,181"], ["净利润", "13,962", "16,522"]], edges, edges)
    assert block.page == 2 and block.table.header_rows == 1
    assert block.table.rows == [["项目", "第一季度", "第二季度"], ["营业收入", "84,704", "94,181"],
                                ["净利润", "13,962", "16,522"]]


def test_a_two_row_header_cut_in_the_middle_is_put_back_together():
    """「期末余额｜期初余额」留在页底，小表头跟着数到了下一页：不接回来，看不出哪几列是期初的。"""
    block, = _over_two_pages(
        [["项目", "期末余额", "期初余额"]],
        [["", "账面余额", "账面价值", "账面余额", "账面价值"], ["原材料", "1,988", "1,922", "1,438", "1,373"],
         ["在产品", "940", "915", "889", "862"]],
        (50, 150, 330, 510), (50, 150, 240, 330, 420, 510))
    assert block.table.rows[0] == [
        "项目", "期末余额 账面余额", "期末余额 账面价值", "期初余额 账面余额", "期初余额 账面价值"]
    assert block.table.rows[1] == ["原材料", "1,988", "1,922", "1,438", "1,373"]


def test_the_next_page_may_repeat_the_header_or_leave_out_an_empty_column():
    edges = (50, 150, 250, 350, 450)
    heads = ["项目", "实收资本", "优先股", "资本公积"]
    again, = _over_two_pages([heads], [heads, ["期初余额", "1,256", "2", "1,374"]], edges, edges)
    assert again.table.rows == [heads, ["期初余额", "1,256", "2", "1,374"]]
    # 整列空着的，那一列在下一页上认不出来：数照样放回自己那一列。
    rows = [["期初余额", "1,256", "", "1,374"], ["期末余额", "1,256", "", "1,380"]]
    empty, = _over_two_pages([heads], rows, edges, edges)
    assert empty.table.rows == [heads, *rows]


def test_a_last_row_with_figures_is_not_a_header():
    """页底只有一行、那一行是数的，不当表头搬走。"""
    edges = (50, 200, 300, 400)
    blocks = _over_two_pages([["存货", "84,704", "94,181"]], [["商誉", "13,962", "16,522"]], edges, edges)
    assert [row for block in blocks for row in block.table.rows] == [
        ["存货", "84,704", "94,181"], ["商誉", "13,962", "16,522"]]


def test_a_table_goes_on_over_the_page_when_the_grid_is_cut_differently():
    """上一页的表头多切了一刀，下一页没有：按每一列的左边对，数还落在原来那一列，多出来的空列并掉。"""
    first = Table([["股东名称", "股东名称", "持有数量", "占比"], ["甲公司", "", "18,049", "3%"]],
                  90, 130, 1, 1, (50, 150, 200, 300), True, 1, 50, 400)
    second = Table([["乙公司", "17,300", "2%"], ["丙公司", "16,100", "1%"]],
                   60, 100, 2, 0, (50, 200, 300), True, 2, 50, 400)
    joined, = join_pages([Block("t", 1, table=first, last_page=1), Block("t", 2, table=second, last_page=2)])
    drop_slivers(joined.table)
    assert joined.table.rows == [["股东名称", "持有数量", "占比"], ["甲公司", "18,049", "3%"],
                                 ["乙公司", "17,300", "2%"], ["丙公司", "16,100", "1%"]]


def test_two_tables_that_do_not_line_up_are_not_joined():
    first, = grid_tables(_framed([["项目", "2025年", "2024年"], ["收入", "20", "10"]], (50, 200, 300, 400)))[0]
    second, = grid_tables(_framed([["甲", "1", "2", "3"], ["乙", "4", "5", "6"]],
                                  (50, 120, 230, 330, 400), number=2))[0]
    assert not join_tables(first, second)
    assert first.rows == [["项目", "2025年", "2024年"], ["收入", "20", "10"]]


def test_columns_under_one_name_that_are_both_filled_stay_apart():
    table = Table([["项目", "期末余额", "期末余额"], ["存货", "10", "20%"]], 0, 1, 1, 1, (50, 200, 300), True)
    drop_slivers(table)
    assert table.rows[1] == ["存货", "10", "20%"]


# ---- 断行接成段落 ----------------------------------------------------------------------------

SENTENCE = "本期收入增长主要来自海外门店数目增加以及同店销售改善带动整体毛利率有所上升"


def _prose(texts: list[str], *, pitch: float, x: float = 50) -> list:
    return to_lines([c for i, text in enumerate(texts) for c in chars(text, x, 100 + i * pitch)])


def _joined(lines, **kwargs) -> list[str]:
    left, right = min(line.x0 for line in lines), max(line.x1 for line in lines)
    return [block.text for block in paragraphs(lines, left, right_edge(lines, left, right), EM, **kwargs)]


def test_lines_of_one_sentence_are_joined_and_a_full_stop_ends_it():
    texts = [SENTENCE[:30], SENTENCE[6:36], SENTENCE[:12] + "。", SENTENCE[3:33], SENTENCE[1:20] + "。"]
    assert _joined(_prose(texts, pitch=15)) == ["".join(texts[:3]), "".join(texts[3:])]


def test_loose_line_spacing_does_not_cut_a_sentence():
    """有的年报行距是字高的两倍半：写满的一行、话没说完、下一行顶着左边，照样是同一段。"""
    texts = [SENTENCE[:30], SENTENCE[6:36], SENTENCE[2:32], SENTENCE[:10] + "。"]
    lines = _prose(texts, pitch=27)
    assert line_pitch([(None, None, lines)]) > 2.5
    assert _joined(lines) == ["".join(texts)]


def test_a_line_broken_early_for_a_long_number_goes_on():
    """下一行开头的「1,234,567.89」放不下才换的行，那一行短了一截，也不是一段的末尾。"""
    texts = [SENTENCE[:30], SENTENCE[:24], "1,234,567.89元" + SENTENCE[:23], SENTENCE[:8] + "。"]
    assert _joined(_prose(texts, pitch=15)) == ["".join(texts)]


def test_one_wide_line_does_not_move_the_right_edge():
    """只有一行特别靠外（页眉、旁注）：别的行照样算写满了。"""
    lines = _prose([SENTENCE[:36], SENTENCE[:28], SENTENCE[4:32], SENTENCE[2:30], SENTENCE[:9] + "。"], pitch=15)
    assert right_edge(lines, 50, 50 + 36 * EM) == pytest.approx(50 + 28 * EM)


def test_headings_over_a_table_are_not_joined():
    """只有表格的页没有写满的行：报表名、单位、带编号的小标题各是各的。"""
    page = page_of(
        chars("示例控股股份有限公司", 50, 60, bold=True) + chars("2026年6月30日合并资产负债表", 50, 75)
        + chars("(除特别注明外，金额单位为人民币千元)", 50, 90) + row(120, "", "2025年", "2024年", rights=(420, 540))
        + row(140, "存货", "5,472,839", "1,524,521", rights=(420, 540))
        + chars("五、合并财务报表主要项目注释（续）", 50, 200, bold=True)
        + chars("45.营业收入和营业成本", 50, 215, bold=True)
        + row(240, "主营业务", "33,172", "36,624", rights=(420, 540)))
    blocks = zone_blocks(page, [], to_lines(page.chars, 1), EM, 2.1)
    assert [block.text for block in blocks if block.kind != "t"] == [
        "示例控股股份有限公司", "2026年6月30日合并资产负债表", "(除特别注明外，金额单位为人民币千元)",
        "五、合并财务报表主要项目注释（续）", "45.营业收入和营业成本"]


@pytest.mark.parametrize("bold", [True, False])
def test_a_heading_after_a_paragraph_that_fills_its_last_line_stands_alone(bold):
    """上一段最后一行正好写满：下一行没写满、没有标点，是下一节的标题，不接在上一段后面。"""
    texts = [SENTENCE[:30], SENTENCE[6:35] + "。", "流动资产、存货", SENTENCE[3:33], SENTENCE[1:20] + "。"]
    lines = to_lines([c for i, text in enumerate(texts) for c in chars(text, 50, 100 + i * 15, bold=bold and i == 2)])
    assert _joined(lines) == [texts[0] + texts[1], texts[2], texts[3] + texts[4]]


@pytest.mark.parametrize("mark", ["• ", "①", "1)", "2.", "(3)"])
def test_an_item_mark_starts_a_new_paragraph(mark):
    texts = [SENTENCE[:30], mark + SENTENCE[:12] + "。", mark + SENTENCE[5:20] + "。"]
    assert _joined(_prose(texts, pitch=15)) == texts


def test_a_paragraph_goes_on_over_the_page_and_past_a_footnote():
    """上一页最后是脚注（字小一号），正文没说完的那段接到下一页开头。"""
    blocks = [
        Block("p", 1, SENTENCE, last_page=1, full=True),
        Block("p", 1, "¹ 不包括联营公司", last_page=1, small=True),
        Block("p", 2, "并且带动现金流改善。", last_page=2),
        Block("p", 2, "另起一段。", last_page=2),
    ]
    joined = join_pages(blocks)
    assert [block.text for block in joined] == [SENTENCE + "并且带动现金流改善。", "¹ 不包括联营公司", "另起一段。"]
    assert joined[0].page == 1 and joined[0].last_page == 2


def test_a_finished_paragraph_or_a_new_item_is_not_glued_to_the_next_page():
    first = Block("p", 1, SENTENCE + "。", last_page=1, full=True)
    assert len(join_pages([first, Block("p", 2, "下一段。", last_page=2)])) == 2
    first = Block("p", 1, SENTENCE, last_page=1, full=True)
    assert len(join_pages([first, Block("p", 2, "(2) 另一条。", last_page=2)])) == 2


def test_a_table_goes_on_over_the_page_without_its_repeated_header():
    def table(page: int, *lines) -> object:
        found = row(100, "", "2025年", "2024年")
        for i, (label, *values) in enumerate(lines):
            found += row(120 + 20 * i, label, *values)
        return tables_in(spaced_tables(to_lines(found, page), 50, 400, []))[0]

    first = table(1, ("收入", "200", "100"), ("成本", "90", "50"))
    second = table(2, ("毛利", "110", "50"), ("税", "9", "8"))
    assert join_tables(first, second)
    assert [line[0] for line in first.rows] == ["", "收入", "成本", "毛利", "税"]
    assert table_md(first).split("\n")[:3] == ["|  | 2025年 | 2024年 |", "| --- | --- | --- |", "| 收入 | 200 | 100 |"]


# ---- 一页的杂事 ------------------------------------------------------------------------------


def test_running_heads_and_page_numbers_are_dropped():
    class Report:
        def __init__(self):
            from collections import Counter

            self.dropped = Counter()

    loaded = []
    for number in range(1, 7):
        found = chars("示例控股有限公司", 50, 30) + chars(SENTENCE[:number + 10], 50, 400)
        found += chars(str(number), 290, 820)
        loaded.append((page_of(found, number=number), [], to_lines(found, number)))
    report = Report()
    drop_furniture(loaded, report)
    assert [[line.text for line in lines] for _page, _tables, lines in loaded] == [
        [SENTENCE[:number + 10]] for number in range(1, 7)]
    assert report.dropped


def test_a_unit_printed_at_the_top_of_every_page_is_remembered():
    """报表续页的页首都印着单位，跟着页眉一起去掉，但要记住是哪几页，不然那几页的表看不出是千元还是百万元。"""
    unit = "（人民币百万元，每股数据除外）"
    loaded = []
    for number in range(1, 7):
        found = chars("示例控股有限公司", 50, 30) + chars(SENTENCE[:number + 10], 50, 400)
        if number > 2:
            found += chars(unit, 50, 45)
        loaded.append((page_of(found, number=number), [], to_lines(found, number)))
    report = Filing(6, [], Counter())
    drop_furniture(loaded, report)
    assert report.units == {number: unit for number in range(3, 7)}


def test_a_page_whose_font_has_no_character_map_is_reported():
    assert garbled(chars("ᔂᔃᔄᔅᔆᔇ" * 5, 50, 100))
    assert not garbled(chars(SENTENCE, 50, 100))


def _two_column_page() -> list:
    left, right = [], []
    for i in range(10):
        left += chars(SENTENCE[i:i + 22], 50, 100 + 15 * i)
        right += chars(SENTENCE[i + 5:i + 27], 300, 100 + 15 * i)
    return left + right


def test_a_two_column_page_reads_the_left_column_first():
    found = _two_column_page()
    assert two_columns(found, [])
    parts = zones(found, [], [])
    assert len(parts) == 2
    assert max(c.x1 for c in parts[0]) < 300 <= min(c.x0 for c in parts[1])


def test_a_statement_is_not_taken_for_two_columns():
    found = []
    for i in range(12):
        found += row(100 + 15 * i, f"第{i}项资产", f"{i}23,456", f"{i}65,432")
    assert not two_columns(found, [])


def test_two_tables_side_by_side_are_read_one_after_the_other():
    """左右并排两张表，各有各的项目名，行距不一样：先读完左边那张，再读右边的。"""
    found = []
    for i in range(12):
        found += row(100 + 11 * i, f"左表第{i}项", f"{i}7,771", f"{i}6,950", rights=(210, 270))
    for i in range(6):
        found += row(105.5 + 22 * i, f"右表第{i}项", f"{i}8.2", f"{i}0.3", x=310, rights=(470, 530))
    left, right = zones(found, [], [])
    assert max(c.x1 for c in left) < 300 <= min(c.x0 for c in right)


def test_three_columns_of_text_are_read_one_by_one():
    text = "本集团于本财政年度录得的收入较上年增长主要因为门店增加所致"[:16]
    found = []
    for x in (50, 230, 410):
        for i in range(8):
            found += chars(text, x, 100 + 15 * i, em=9)
    assert len(zones(found, [], [])) == 3


def test_a_full_width_table_under_two_columns_keeps_its_header():
    """两栏正文下面一张通栏的表：表头几个字全在右半边，不能当成右栏的最后几行。"""
    text = "投资活动现金流出净额主要包括资本性开支及存款"
    found = []
    for i in range(6):
        found += chars(text, 50, 100 + 15 * i) + chars(text if i < 5 else "定期存款所致。", 310, 100 + 15 * i)
    found += row(230, "", "2026年", "2025年", rights=(450, 530))
    for i in range(5):
        found += row(250 + 15 * i, f"第{i}项现金流", f"{i}3,081", f"{i}0,931", rights=(450, 530))
    parts = zones(found, [], [])
    assert "".join(c.c for c in sorted(parts[-1], key=lambda c: (c.base, c.x0))).startswith("2026年2025年")


# ---- 从文件走一遍 ----------------------------------------------------------------------------


def _pdf(pages: list[list[tuple[str, float, float]]]) -> bytes:
    document = pdfium.PdfDocument.new()
    for texts in pages:
        page = document.new_page(595, 842)
        for text, x, top in texts:
            obj = raw.FPDFPageObj_NewTextObj(document.raw, b"Helvetica", 10.0)
            encoded = (text + "\x00").encode("utf-16-le")
            buffer = (raw.FPDF_WCHAR * (len(encoded) // 2)).from_buffer_copy(encoded)
            raw.FPDFText_SetText(obj, buffer)
            raw.FPDFPageObj_Transform(obj, 1, 0, 0, 1, x, 842 - top)
            raw.FPDFPage_InsertObject(page.raw, obj)
        page.gen_content()
    out = io.BytesIO()
    document.save(out)
    document.close()
    return out.getvalue()


def test_a_real_pdf_file_goes_all_the_way():
    filing = convert(_pdf([
        [("Condensed statement of income", 50, 60), ("2026", 300, 100), ("2025", 400, 100),
         ("Revenue", 50, 120), ("4,321", 298, 120), ("1,234", 398, 120),
         ("Cost of sales", 50, 140), ("2,100", 298, 140), ("1,000", 398, 140)],
        [],
    ]))
    assert filing.pages == 2 and filing.blank_pages == [2]
    tables = [block.table for block in filing.blocks if block.kind == "t"]
    assert tables[0].rows[1:] == [["Revenue", "4,321", "1,234"], ["Cost of sales", "2,100", "1,000"]]
