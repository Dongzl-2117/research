"""财报 PDF 转文字：靠对齐排的表、框线表、断行接段落、跨页跨栏、页眉页脚。

版面用造出来的字拼（每个字的位置自己给），不放真财报。最后一条用 pypdfium2 现写一份小 PDF，从文件走一遍。
"""

import io
import re
from collections import Counter
from dataclasses import replace
from itertools import pairwise
from types import SimpleNamespace

import pypdfium2 as pdfium
import pypdfium2.raw as raw
import pytest

from researchlib.filings.pdf import _BARE_YEAR as bare_year
from researchlib.filings.pdf import (
    Block,
    Char,
    Filing,
    Page,
    Table,
    convert,
    drop_charts,
    garbled,
    grid_tables,
    heading_level,
    line_pitch,
    paragraphs,
    read_page,
    right_edge,
    right_edges,
    spaced_tables,
    table_md,
    to_lines,
    two_columns,
    zones,
)
from researchlib.filings.pdf import _address as address
from researchlib.filings.pdf import _answers_apart as answers_apart
from researchlib.filings.pdf import _chart as is_chart
from researchlib.filings.pdf import _cut_at_edges as cut_at_edges
from researchlib.filings.pdf import _drop_furniture as drop_furniture
from researchlib.filings.pdf import _drop_slivers as drop_slivers
from researchlib.filings.pdf import _fill_unknown as fill_unknown
from researchlib.filings.pdf import _halves as halves
from researchlib.filings.pdf import _in_zones as in_zones
from researchlib.filings.pdf import _join_dates as join_dates
from researchlib.filings.pdf import _join_pages as join_pages
from researchlib.filings.pdf import _join_tables as join_tables
from researchlib.filings.pdf import _one_statement as one_statement
from researchlib.filings.pdf import _page_blocks as page_blocks
from researchlib.filings.pdf import _printed_twice as printed_twice
from researchlib.filings.pdf import _side_names as side_names
from researchlib.filings.pdf import _under_its_name as under_its_name
from researchlib.filings.pdf import _zone_blocks as zone_blocks
from researchlib.filings.tally import set_right, tally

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


def page_of(found: list, *, hlines=(), vlines=(), number: int = 1, fills=()) -> Page:
    return Page(number, 595, 842, found, list(hlines), list(vlines), list(hlines), fills=list(fills))


def box_lines(x0: float, x1: float, top: float, bottom: float) -> dict:
    """一圈框：四条边。"""
    return {"hlines": [(top, x0, x1), (bottom, x0, x1)], "vlines": [(x0, top, bottom), (x1, top, bottom)]}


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


@pytest.mark.parametrize(("years", "middle"), [
    (("2026年", "2025年"), 300), (("2026年", "2025年"), 320),
    (("2026年", "2025年", "2024年", "2023年", "2022年"), 405)])
def test_a_period_without_a_year_covers_every_year_under_it(years, middle):
    """「截至9月30日止九个月」印在几个年份上面，没画横线，偏在一边：每个年份都是九个月的。"""
    period, rights = "截至9月30日止九个月", [300 + 60 * k for k in range(len(years))]
    found = (chars(period, middle - width_of(period) / 2, 80) + row(100, "", *years, rights=rights)
             + row(120, "营运收入", *["7,946"] * len(years), rights=rights)
             + row(140, "营运支出", *["6,765"] * len(years), rights=rights))
    table, = tables_in(spaced_tables(to_lines(found), 50, 700, []))
    assert table.rows[0] == ["", *(f"{period} {year}" for year in years)]


def test_a_period_beside_the_name_of_the_change_column():
    """「截至6月30日止六个月 | 增／（减）」压着「2026年 | 2025年 | 百分率」：期间管两个年份，另一截归它自己那一列。"""
    found = (chars("截至6月30日止六个月", 258, 80) + chars("增／（减）", 0, 80, right=440)
             + row(100, "百万港元", "2026年", "2025年", "百分率", rights=(300, 370, 438))
             + row(120, "车务营运", "11,472", "11,524", "(0.5)", rights=(300, 370, 440))
             + row(140, "物业租赁", "2,593", "2,624", "(1.2)", rights=(300, 370, 440)))
    table, = tables_in(spaced_tables(to_lines(found), 50, 500, []))
    assert table.rows[0] == [
        "百万港元", "截至6月30日止六个月 2026年", "截至6月30日止六个月 2025年", "增／（减） 百分率"]


def test_a_long_run_of_units_does_not_stall_the_file():
    """一列的名字里连着几十个「人民币千元」，最后不是单位：一遍就认出来，不来回试。"""
    name = "2026年" + " 人民币千元" * 60
    assert bare_year.fullmatch(name) and not bare_year.fullmatch(name + "项目")


def test_two_short_names_with_a_wider_gap_between_them():
    """「海外｜未分摊项目」中间只空小半个字，别处的字一个挨一个：是两列的名字。"""
    names = chars("国内", 0, 100, right=300) + chars("海外", 0, 100, right=338)
    names += chars("未分摊项目", names[-1].x1 + 0.45 * EM, 100) + chars("总计", 0, 100, right=480)
    rights = (300, 342, 396, 480)
    found = (names + row(120, "收入", "38,154", "1,322", "-", "39,476", rights=rights)
             + row(140, "经营利润", "5,612", "(28)", "(1,020)", "4,564", rights=rights))
    table, = tables_in(spaced_tables(to_lines(found), 50, 500, []))
    assert table.rows[0] == ["", "国内", "海外", "未分摊项目", "总计"]


QUARTERS = ("截至2025年9月30日止三个月", "截至2025年12月31日止三个月")


def _by_segment(*rows: list) -> list[str]:
    """两期，每期「甲业务 | 抵销及调整 | 示例集团公司」三列，期间、单位居中印在三列上面。返回读出来的列名。"""
    found = sum(rows, [])
    for period, middle in zip(QUARTERS, (240, 440), strict=True):
        found += chars(period, middle - width_of(period) / 2, 60)
        found += chars("（人民币元）", middle - 30, 80)
        for base, names in ((100, ("", "抵销及", "示例集团")), (120, ("甲业务", "调整", "公司"))):
            for name, right in zip(names, (-35, 10, 60), strict=True):
                found += chars(name, 0, base, right=middle + right)
    table, = tables_in(spaced_tables(to_lines(found), 50, 540, []))
    return table.rows[0]


def test_a_column_without_a_number_gives_its_name_to_no_other():
    """每股收益那几行只有「示例集团」一列有数：另外两列的名字不并进来。头一期的名字伸到数字左边老远，也是列名。"""
    assert _by_segment(row(140, "每股收益", "14.26", "3.71", rights=(300, 500)),
                       row(160, "加：增值", "0.55", "0.82", rights=(300, 500))) == [
        "", *(f"{quarter} （人民币元） 示例集团 公司" for quarter in QUARTERS)]


def test_a_column_without_a_number_between_two_with_numbers():
    """中间那一列空着，折成两行的名字整个不要；正对着它的期间和单位管的是三列，留着。"""
    rights = (205, 300, 405, 500)
    assert _by_segment(row(140, "营业收入", "28,012", "34,124", "27,008", "32,740", rights=rights),
                       row(160, "营业成本", "12,102", "17,900", "14,515", "18,364", rights=rights)) == [
        "", *(f"{quarter} （人民币元） {name}" for quarter in QUARTERS for name in ("甲业务", "示例集团 公司"))]


def test_a_name_over_something_else_than_numbers_is_kept():
    """「年利率」底下写的是「0.61%至2.82%」，不当数看，也不是空的：名字留着（腾讯的银行借款）。"""
    found = chars("人民币借款", 50, 120) + chars("美元借款", 50, 140)
    for period, x in (("2026年9月30日", 200), ("2025年12月31日", 360)):
        found += chars(period, x + 20, 80) + chars("金额", 0, 100, right=x + 40) + chars("年利率", x + 70, 100)
        for base, amount in ((120, "280.88亿元"), (140, "9.50亿元")):
            found += chars(amount, 0, base, right=x + 40) + chars("0.61%至2.82%", x + 55, base)
    table, = tables_in(spaced_tables(to_lines(found), 50, 540, []))
    assert " ".join(table.rows[0]).count("年利率") == 2


def test_names_of_every_period_run_together_into_one():
    """两期的名字挨得紧，连成一截，又伸到数字左边老远：几遍一样的字，是列名。"""
    rights = (288, 403)
    found = (chars("甲业务 乙业务 示例公司 " * 2, 180, 100) + row(120, "每股收益", "14.26", "3.71", rights=rights)
             + row(140, "加：增值", "0.55", "0.82", rights=rights))
    for period, right in zip(("2025年9月30日", "2025年12月31日"), rights, strict=True):
        found += chars(period, 0, 80, right=right - 20)
    table, = tables_in(spaced_tables(to_lines(found), 50, 540, []))
    assert table.rows[0] == ["", "2025年9月30日 示例公司", "2025年12月31日 示例公司"]


def test_every_column_with_a_number_keeps_its_name():
    rights = (205, 250, 300, 405, 450, 500)
    names = _by_segment(row(140, "营业收入", "28,012", "(588)", "34,124", "27,008", "(613)", "32,740", rights=rights),
                        row(160, "营业成本", "12,102", "(510)", "17,900", "14,515", "(550)", "18,364", rights=rights))
    assert names[1:] == [f"{quarter} （人民币元） {name}" for quarter in QUARTERS
                         for name in ("甲业务", "抵销及 调整", "示例集团 公司")]


def _mixed(text: str, base: float, *, right: float, bold_words: bool) -> list:
    """数字和汉字用两种字体排、中间隔着小半个字的一截：bold_words 时汉字粗、数字细，否则反过来。"""
    out, x = [], right
    for c in reversed(text):
        x -= width_of(c)
        out[:0] = chars(c, x, base, bold=(c > "\u2e80") == bold_words)
        x -= 0 if len(out) > 1 and (c > "\u2e80") == (out[1].c > "\u2e80") else 2.5
    return out


@pytest.mark.parametrize("bold_words", [True, False])
def test_a_date_in_two_fonts_is_one_name(bold_words):
    """「2026 年 6 月 30 日」居中印在几列上面，数字是粗体字、汉字不是：一截粗一截细，也是一个日期。"""
    found = (_mixed("2026年6月30日", 80, right=355, bold_words=bold_words)
             + _mixed("1至3个月", 100, right=300, bold_words=bold_words)
             + _mixed("3个月至1年", 100, right=400, bold_words=bold_words)
             + chars("合计", 0, 100, right=500)
             + row(120, "存款", "2,000", "1,000", "3,000", rights=(300, 400, 500))
             + row(140, "债券", "900", "500", "1,400", rights=(300, 400, 500)))
    table, = tables_in(spaced_tables(to_lines(found), 50, 500, []))
    assert [name.split(" ")[-1] for name in table.rows[0][1:]] == ["1至3个月", "3个月至1年", "合计"]
    assert "2026年6月30日" in table.rows[0][1] and "年6 2026" not in " ".join(table.rows[0])


def test_a_date_folded_onto_two_lines_is_joined_in_the_names_only():
    table = Table([["", "截至2026年6月30 日止六个月期间", "2025年 12月31 日", "附注8 年末", "2024 年度"],
                   ["2023 年", "1", "2", "3", "4"]], 0, 0, 1, 1)
    join_dates(table)
    assert table.rows == [["", "截至2026年6月30日止六个月期间", "2025年 12月31日", "附注8 年末", "2024年度"],
                          ["2023 年", "1", "2", "3", "4"]]


def _folded_heads(names: list[list[str]]) -> list[str]:
    """每列的列名折成几行、靠右排，底下对齐；下面两行数。返回读出来的列名。"""
    rights = [160 + 46 * k for k in range(len(names))]
    deep = max(map(len, names))
    found = []
    for right, lines in zip(rights, names, strict=True):
        for k, text in enumerate(reversed(lines)):
            found += chars(text, 0, 100 + 14 * (deep - 1 - k), right=right)
    base = 100 + 14 * deep + 6
    for k, label in enumerate(("净亏损", "亏损总额")):
        found += row(base + 20 * k, label, *[f"{100 + number},{k}39" for number in range(len(names))], rights=rights)
    table, = tables_in(spaced_tables(to_lines(found), 50, rights[-1], []))
    return table.rows[0][1:]


def test_a_name_folded_onto_more_lines_than_the_others_stays_over_its_own_column():
    """最高的那一列多出来的一行「不具有」，右边和下一行的字对齐：是这一列的名字，不管旁边几列。"""
    names = [["激勵"], ["債券"], ["期權"], ["權益"], ["證券"], ["不具有", "可隨時", "釐定", "公允價"], ["租賃"],
             ["保金"], ["軟件"], ["合計"]]
    assert _folded_heads(names) == [" ".join(lines) for lines in names]


def test_a_name_folded_onto_a_dozen_lines_is_read_from_the_top():
    """「根據／《美國公認／會計準則》／所呈報金額」下面还有几层：列名一共十来行，最上面几行也要。"""
    tall = ["根據", "國際", "財務", "報告", "準則", "會計", "準則", "所呈", "報的", "金額", "合計", "附註"]
    assert _folded_heads([["激勵"], ["債券"], tall])[2] == " ".join(dict.fromkeys(tall))


def test_a_label_folded_onto_two_lines_is_one_row():
    found = (row(100, "", "2025年", "2024年") + row(120, "物业、厂房", "10", "20")
             + chars("按公允价值计入损益的金融资产及", 50, 140) + row(152, "其他投资", "30", "40"))
    table = tables_in(spaced_tables(to_lines(found), 50, 400, []))[0]
    assert ["按公允价值计入损益的金融资产及其他投资", "30", "40"] in table.rows


_FOLDED = "除所得税支出及于联营公司利润中的权益之前"  # 二十个字，写到数字跟前


@pytest.mark.parametrize("above, below, x, one_row", [
    # 两截名字都粗，数一粗一细：整行算下来，有数的那一行不粗
    ([(_FOLDED, True)], [("经营利润", True)], 50, True),
    ([(_FOLDED, False)], [("经营利润", False)], 50, True),
    # 粗的小标题，底下第一行不粗
    ([(_FOLDED, True)], [("经营利润", False)], 50, False),
    ([("2025", False), ("年度所有者权益增减变动额合计数", True)], [("综合收益总额", False)], 50, False),
    # 一个名字里粗细换来换去的，下半截缩进去了
    ([(_FOLDED[:14], True), (_FOLDED[14:], False)], [("经营利润", False)], 60, True),
    # 话没说完的、给前面起简称的，粗细不一样也接上
    ([(_FOLDED[:-2] + "以及", False)], [("经营利润", True)], 50, True),
    ([(_FOLDED, False)], [("（「经营利润」）", True)], 50, True),
])
def test_a_folded_label_goes_by_the_weight_of_the_label_alone(above, below, x, one_row):
    """港股的报表本期那一列印粗、去年的不印粗。以前拿整行比粗细，携程的税前利润断成两行，有数的那一行只剩「的利润」。"""
    def set_in(pieces, at, base):
        out = []
        for text, bold in pieces:
            out += chars(text, at, base, bold=bold)
            at += width_of(text)
        return out

    found = (row(100, "", "2026年", "2025年") + row(120, "收入", "5,472", "1,524") + set_in(above, 50, 140)
             + set_in(below, x, 156) + chars("820", 0, 156, right=300, bold=True) + chars("710", 0, 156, right=400))
    table, = tables_in(spaced_tables(to_lines(found), 50, 400, []))
    first, second = ("".join(text for text, _bold in pieces) for pieces in (above, below))
    assert table.rows[2:] == (
        [[first + second, "820", "710"]] if one_row else [[first, "", ""], [second, "820", "710"]])


@pytest.mark.parametrize(("above", "below"), [("金丰投资合伙企业", "（有限合伙）"), ("债务工具之公允", "价值变动")])
def test_a_short_name_that_goes_on_is_one_row(above, below):
    """上半截没写满一行，照长短看不出来：括号开头的下半截离它比离下一项近；「公允」后面总还有「价值」。"""
    found = row(100, "湖北国际物流机场有限公司", "1,922", "1,827") + chars(above, 50, 121)
    found += row(135, below, "220", "196") + row(156, "中保华安集团有限公司", "318", "327")
    table, = tables_in(spaced_tables(to_lines(found), 50, 400, []))
    assert [line[0] for line in table.rows] == ["湖北国际物流机场有限公司", above + below, "中保华安集团有限公司"]


@pytest.mark.parametrize("title, first, x, gap, one_row", [
    # 小标题下面缩进列着几项：三行隔得一样远
    ("收到其他与经营活动有关的大额现金款项合计", "利息收入", 60, 16, False),
    ("不能重分类进损益的其他综合收益/(亏损)", "其他权益工具投资", 60, 16, False),
    # 折成两行的名字，后面几项恰好也缩进：下半截贴着上半截
    ("以公允价值计量且其变动计入其他综合收益的", "金融资产", 60, 12, True),
    ("以公允价值计量且其变动计入其他全面收入内", "列账的金融资产", 60, 12, True),
    # 话没说完的，隔得一样远也接上
    ("以公允价值计量且其变动计入其他综合收益的", "金融资产", 60, 16, True),
    # 自己起头的一项
    ("归属于上市公司股东的净利润和每股收益合计", "基本", 60, 12, False),
    ("归属于上市公司股东的净利润和每股收益合计", "1. 普通股", 60, 12, False),
    ("归属于上市公司股东的净利润和每股收益合计", "其中：普通股", 60, 12, False),
    ("归属于上市公司股东的各类政府补助及补贴款", "與收益相關", 60, 12, True),
    # 讲哪一期的一行是小标题，接着「（未經審核）」「的融資負債」的不是
    ("截至二零二六年九月三十日止六個月－未經審", "年化新保費", 50, 12, False),
    ("截至二零二六年六月三十日止二十六個星期及六個月", "（未經審核）", 50, 12, True),
    ("於二零二六年九月三十日", "的融資負債", 60, 12, True),
    # 停在括号里的，下一行怎么起头都是接着的
    ("股本（法定股份10,000,000股每股面值，", "其中已发行的339股）", 60, 16, True),
])
def test_a_group_title_is_not_the_first_half_of_its_first_item(title, first, x, gap, one_row):
    """「累计摊销」下面缩进一项项「期初余额」「计提」：小标题自成一行，不接到头一项的名字前面。"""
    def numbers(base, now, before):
        return chars(now, 0, base, right=300) + chars(before, 0, base, right=400)

    found = (row(100, "", "2026年", "2025年") + row(120, "收入", "5,472", "1,524") + chars(title, 50, 140)
             + chars(first, x, 140 + gap) + numbers(140 + gap, "820", "710")
             + chars("政府补助", x, 156 + gap) + numbers(156 + gap, "82", "71"))
    table, = tables_in(spaced_tables(to_lines(found), 50, 400, []))
    both = [[title + first, "820", "710"]] if one_row else [[title, "", ""], [first, "820", "710"]]
    assert table.rows[2:] == [*both, ["政府补助", "82", "71"]]


_LONG_NAME = "归属于上市公司股东的扣除非经常性损益"  # 十八个字，正好写到数字跟前


@pytest.mark.parametrize(("above", "below"), [
    ("每股基本盈利", "（每股人民幣元）"), ("所得稅抵免", "（未在經調整溢利╱（虧損）淨額中調整）"),
    ("其他工具公允價值", "（虧損）╱收益淨額"), ("分佔合營公司盈利╱", "虧損淨額"),
    ("本公司權益持有人", "應佔盈利"), ("分佔合營公司", "其他全面收益"), ("收市後平均每日", "成交金額")])
def test_a_name_goes_on_in_brackets_on_the_next_line(above, below):
    """行距都一样，名字也不长：括号里的一截、斜杠后面的一截照样是上一行名字的下半截（腾讯、美团的报表）。"""
    found = (row(100, "", "2025年", "2024年") + row(116, "已發行普通股的加權平均數的合計", "9,528", "9,490")
             + row(132, above) + row(148, below, "23.597", "16.844") + row(164, "其他收入淨額", "1,068", "2,072"))
    (table,) = tables_in(spaced_tables(to_lines(found, 3), 50, 400, []))
    assert table.rows[2] == [above + below, "23.597", "16.844"]
    assert len(table.rows) == 4


@pytest.mark.parametrize("below", ["(a) 甲類", "－基本"])
def test_an_item_under_a_heading_is_not_the_rest_of_its_name(below):
    found = (row(100, "", "2025年", "2024年") + row(116, "已發行普通股的加權平均數的合計", "9,528", "9,490")
             + row(132, "每股盈利") + row(148, below, "23.597", "16.844") + row(164, "其他收入淨額", "1,068", "2,072"))
    (table,) = tables_in(spaced_tables(to_lines(found, 3), 50, 400, []))
    assert [line[0] for line in table.rows[2:4]] == ["每股盈利", below]


def _with_a_total(name: str, number: str, edge: float, last: str = "固定资产") -> list[Block]:
    above = Table([["", "账面价值", "原因"], ["货币资金", "1,105,601", "准备金"], [last, "485,937", "抵押"]],
                  200, 260, 1, 1, (300.0, 450.0))
    below = Table([[name, number]], 270, 280, 1, 0, (edge,))
    return one_statement([Block("t", 1, table=above), Block("t", 1, table=below)])


def test_a_total_set_apart_is_the_last_row_of_the_table_above():
    """「合计」只有一栏的数，旁边那栏写着字：接到上面那张表的末一行，数放在自己那一栏（顺丰「资产权利受限情况」）。"""
    (block,) = _with_a_total("合计", "1,591,538", 302)
    assert block.table.rows[-1] == ["合计", "1,591,538", ""]


@pytest.mark.parametrize(("name", "edge", "last"), [
    ("其他", 302, "固定资产"), ("合计", 380, "固定资产"), ("合计", 302, "合计")])
def test_a_row_that_is_no_total_or_lines_up_with_nothing_stays_apart(name, edge, last):
    assert len(_with_a_total(name, "1,591,538", edge, last)) == 2


@pytest.mark.parametrize("x, step", [(70, 20), (50, 12)], ids=["缩进两格", "紧贴着上一行"])
@pytest.mark.parametrize("pieces", [["的净利润"], ["以及优先股股息之后的净利润（按追溯调", "整后的口径）"]],
                         ids=["折一次", "折两次"])
@pytest.mark.parametrize("last", [False, True], ids=["中间一行", "最后一行"])
def test_a_name_goes_on_under_its_figures(x, step, pieces, last):
    """项目名折成两三行，数印在头一行：下半截接回去，不当成下一行的名字，也不留在表外面。"""
    found = row(100, "", "2025年", "2024年") + row(120, "收入", "5,472,839", "1,524,521")
    found += row(140, "成本", "3,472,839", "1,024,521") + row(160, _LONG_NAME, "820,000", "710,000")
    base = 160
    for piece in pieces:
        base += step
        found += chars(piece, x, base)
    if not last:
        found += row(base + 20, "经营活动现金流", "95,000", "88,000")
    table, = spaced_tables(to_lines(found), 50, 400, [])
    assert table.rows[3:] == [["".join([_LONG_NAME, *pieces]), "820,000", "710,000"],
                              *([] if last else [["经营活动现金流", "95,000", "88,000"]])]


def test_the_only_long_name_goes_on_under_its_figures():
    """整张表就这一个项目名长得折了行，离第一列数还远：别的名字都比它短，看不出一行能写多长，缩进的下半截照样接上。"""
    found = row(100, "", "2025年", "2024年") + row(120, "营业收入", "32,968", "38,584")
    found += row(140, "归属于上市公司股东的扣除非经常性损", "1,956", "2,147") + chars("益的净利润", 60, 153)
    found += row(173, "经营活动现金流", "1,851", "551")
    table, = tables_in(spaced_tables(to_lines(found), 50, 420, []))
    names = [r[0] for r in table.rows]
    assert names == ["", "营业收入", "归属于上市公司股东的扣除非经常性损益的净利润", "经营活动现金流"]


def test_a_line_close_under_a_row_may_begin_the_next_name():
    """「总账面值－应收」紧贴着上一行，可接着的「款项」缩进了、数也在那一行：是下一个项目名的头一行，不接到「预期信用亏损比率」后面。"""
    rights = (200, 270)
    found = row(100, "", "1至2年", "2至3年", rights=rights) + row(
        120, "预期信用亏损比率", "15.44%", "56.47%", rights=rights)
    found += chars("总账面值－贸易应收", 50, 133) + row(146, "款项", "230,398", "118,399", x=60, rights=rights)
    found += row(172, "亏损拨备", "(35,566)", "(66,857)", rights=rights)
    table, = tables_in(spaced_tables(to_lines(found), 50, 420, []))
    assert [r[0] for r in table.rows[1:]] == ["预期信用亏损比率", "总账面值－贸易应收款项", "亏损拨备"]


def test_the_last_name_folds_like_the_rows_above_it():
    """每个项目名都折成两行、不缩进：最后一行底下没有了，照前面几行隔开的样子接。"""
    rights = (200, 300)
    found = row(100, "科目", "本期数", "上年同期数", rights=rights)
    for i, name in enumerate(("经营活动", "投资活动", "筹资活动")):
        found += row(120 + 55 * i, f"{name}产生的现金", "105,619", "30,347", rights=rights)
        found += chars("流量净额", 50, 142 + 55 * i)
    table, = tables_in(spaced_tables(to_lines(found), 50, 420, []))
    assert [r[0] for r in table.rows[1:]] == [
        "经营活动产生的现金流量净额", "投资活动产生的现金流量净额", "筹资活动产生的现金流量净额"]


@pytest.mark.parametrize("name, x", [("流动负债", 50), ("其中：应收账款", 70), ("现金流量：", 70)])
def test_a_small_heading_under_a_long_name_stays_a_heading(name, x):
    """行距一样，又没缩进的，是下一块的小标题；「其中」和带冒号的，缩进了也是。"""
    found = row(100, "", "2025年", "2024年") + row(120, "收入", "5,472,839", "1,524,521")
    found += row(140, _LONG_NAME, "820,000", "710,000") + chars(name, x, 160)
    found += row(180, "短期借款", "95,000", "88,000") + row(200, "应付账款", "65,000", "58,000")
    table, = spaced_tables(to_lines(found), 50, 400, [])
    assert [r[0] for r in table.rows] == ["", "收入", _LONG_NAME, name, "短期借款", "应付账款"]


def test_a_note_close_under_the_table_stays_outside():
    """表底下紧贴着一条小字的注，从项目名那儿写起、一直写到数字底下：是表外面的一段，不是哪一格折了行。"""
    found = row(100, "", "2025年", "2024年") + row(120, "资本充足率", "13.77", "13.11")
    found += row(140, "一级资本充足率", "11.49", "10.69")
    found += chars("注：资本充足率根据管理办法的规定计算，范围包括本行和全资子公司", 50, 152)
    table, note = spaced_tables(to_lines(found), 50, 400, [])
    assert len(table.rows) == 3 and note.text.startswith("注：资本充足率")


def test_a_note_between_two_columns_of_figures_may_fold():
    """两列数中间有一列写字的附注，折成两行：接在同一格里，表不从这里断开。"""
    found = []
    for base, label, a, note, b in ((100, "项目", "2025年", "附注", "2024年"),
                                    (120, "资产处置收益", "1,960", "主要是处置", "206,028"),
                                    (152, "政府补助", "109,974", "主要是补助", "300,570"),
                                    (172, "其他", "12,872", "-", "62,549")):
        found += chars(label, 50, base) + chars(a, 0, base, right=240) + chars(note, 252, base)
        found += chars(b, 0, base, right=400)
    found += chars("固定资产", 252, 132)
    table, = spaced_tables(to_lines(found), 50, 400, [])
    assert table.rows == [["项目", "2025年", "附注", "2024年"],
                          ["资产处置收益", "1,960", "主要是处置固定资产", "206,028"],
                          ["政府补助", "109,974", "主要是补助", "300,570"], ["其他", "12,872", "-", "62,549"]]


def test_the_dates_reach_past_a_long_description_of_the_shares():
    """资产负债表翻页以后，「股东权益」下面先是一条普通股的说明，折成十几行，有句号、分号，然后才是数。"""
    found = row(100, "", "2024年", "2025年") + row(114, "", "人民幣", "人民幣") + chars("股東權益", 50, 140)
    story = ["普通股（面值0.00002美元；", "25,000,000,000股已授權，", "包括24,114,698,720股A類及",
             "885,301,280股B類普通股。", "截至2024年12月31日，", "已發行83,715,114股；"] * 3
    for k, text in enumerate(story):
        found += chars(text, 60, 154 + 14 * k, em=8)
    base = 154 + 14 * len(story)
    found += row(base, "B類普通股", "450", "440") + row(base + 14, "庫存股份", "(848,433)", "(724,168)")
    table, = tables_in(spaced_tables(to_lines(found), 50, 400, []))
    assert table.rows[0] == ["", "2024年 人民幣", "2025年 人民幣"]
    assert table.rows[-1] == ["庫存股份", "(848,433)", "(724,168)"]


def test_a_title_beside_the_units_is_still_a_row_of_column_names():
    """「本集团于某某投资的对账 | 人民币百万元 | 人民币百万元」：左边的字长，右边都是单位，还是列名那一行。"""
    title, at = "本集團於某某體育用品有限公司投資的對賬", (360, 440)
    found = (row(100, "", "2025年", "2024年", rights=at) + row(114, title, "人民幣百萬元", "人民幣百萬元", rights=at)
             + row(134, "資產淨值", "41,254", "37,237", rights=at) + row(148, "商譽", "125", "118", rights=at))
    table, = tables_in(spaced_tables(to_lines(found), 50, 440, []))
    assert table.rows[0] == [title, "2025年 人民幣百萬元", "2024年 人民幣百萬元"]


def test_the_name_of_a_statement_printed_over_the_columns_stays_a_line_of_its_own():
    title, at = "未經審計簡明綜合全面虧損表", (360, 440)
    found = (chars(title, 325, 86) + chars("截至以下日期止三個月", 335, 100)
             + row(114, "", "2025年", "2026年", rights=at)
             + row(134, "總收入", "18,274", "19,743", rights=at) + row(148, "毛利", "3,167", "4,083", rights=at))
    above, table = spaced_tables(to_lines(found), 50, 440, [])
    assert above.text == title
    assert table.rows[0] == ["", "截至以下日期止三個月 2025年", "截至以下日期止三個月 2026年"]


@pytest.mark.parametrize(("unit", "start", "em"), [
    ("人民幣百萬元人民幣百萬元", 380, 13), ("（人民幣千元，股份及每股數據除外）", 390, 10)])
def test_a_unit_wider_than_the_figures_does_not_hide_the_years_above_it(unit, start, em):
    """单位居中印在年份底下，比两列数还宽，起头离第一列数很远：上面的「2025年 2024年」照样是列名。"""
    at = (450, 550)
    found = (chars("截至6月30日止六個月", 415, 100, em=9) + row(114, "", "2025年", "2024年", rights=at)
             + chars(unit, start, 128, em=em)
             + row(156, "借貸利息", "502", "902", rights=at) + row(170, "租賃負債利息", "174", "177", rights=at))
    table, = tables_in(spaced_tables(to_lines(found), 50, 580, []))
    assert ["2025年" in table.rows[0][1], "2024年" in table.rows[0][2]] == [True, True]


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
    ("66.50199,758,961.49", ["66.50", "199,758,961.49"]),
    ("66.5019", ["66.5019"]),
])
def test_two_amounts_that_touch_are_cut_where_the_thousands_end(glued, cut):
    """相邻两列的数很长时中间没有缝。千分位后面一定正好三位，多出来的是下一个数。"""
    line, = to_lines(chars("销售成本", 50, 100) + chars(glued, 300, 100))
    assert [seg.text for seg in line.segs] == ["销售成本", *cut]


def test_long_amounts_with_a_hair_between_them_are_cut_apart():
    """列多字小，写到分的两列数之间只剩三分之一个字的缝，也是两列；项目名和头一个数之间不到一个字，也切得开。"""
    found = chars("现金净额", 50, 100)
    at = 97.5
    for figure in ("172,563,003,555.40", "-57.06", "-40,836,959,699.43", "40,836,959,699.43"):
        found += chars(figure, at, 100)
        at = found[-1].x1 + 3
    line, = to_lines(found)
    assert [s.text for s in line.segs] == [
        "现金净额", "172,563,003,555.40", "-57.06", "-40,836,959,699.43", "40,836,959,699.43"]


def test_a_bracket_that_reaches_the_figure_on_its_left_does_not_join_it():
    """「21.2 (1,489,270)」：右边那一列的负数带着括号，往左撑到了前一列的数跟前，是两格。"""
    rights = (340, 394)
    found = row(100, "", "占比", "2025年", rights=rights) + row(120, "收入", "100.0", "2,358,198", rights=rights)
    found += row(140, "期内利润", "21.2", "(1,489,270)", rights=(340, 399))
    table, = tables_in(spaced_tables(to_lines(found), 50, 420, []))
    assert table.rows[1:] == [["收入", "100.0", "2,358,198"], ["期内利润", "21.2", "(1,489,270)"]]


@pytest.mark.parametrize("amount", ["(1,489,270)", "19,395,959"])
def test_a_dash_half_a_letter_away_from_a_figure_is_an_empty_cell(amount):
    """「– (10,222,746)」「– 19,395,959」：前一列没有数，写着短横，右边那一列的数撑到了它跟前。贴着数的才是负号。"""
    found = row(100, "", "调整", "总计", rights=(330, 400)) + row(120, "收入", "2,924", "2,358,198", rights=(330, 400))
    wide = chars("成本", 50, 140) + chars("–", 0, 140, right=330) + chars(amount, 336, 140)
    found += [replace(c, size=16) for c in wide]
    found += row(160, "利润", "–12,345", "–870,928", rights=(330, 400))
    table = table_of(found, right=410)
    assert table.rows[2:] == [["成本", "–", amount], ["利润", "–12,345", "–870,928"]]


def test_one_cell_across_two_columns_does_not_make_them_one():
    """「(0.2)个百分点」一格压着「金额」「%」两列：别的行都有两个数，还是两列，这一格归右边对齐的那一列。"""
    rights = (220, 300, 344)
    rows = [("总收入", "55,465", "(4,546)", "(7.6)"), ("车务", "254", "(191)", "(303.2)"),
            ("商务", "3,660", "(113)", "(3.0)"), ("所得税", "1,196", "307", "20.4")]
    found = row(100, "", "2025年", "金额", "%", rights=rights) + row(200, "边际比率", "14.4%", rights=rights)
    found += [c for i, cells in enumerate(rows) for c in row(120 + 16 * i, *cells, rights=rights)]
    found += chars("(0.2)个百分点", 0, 200, right=344)
    table = table_of(found, right=344)
    assert table.rows == [["", "2025年", "金额", "%"], *map(list, rows), ["边际比率", "14.4%", "", "(0.2)个百分点"]]


def test_a_range_with_a_wide_gap_does_not_make_two_columns():
    """「4.00% –25.00%」中间空了小半个字，上下几行都这样：是一格里的「几到几」，不拆成两列。"""
    found = row(100, "", "2025年", "2024年") + row(152, "稳定期增长率", "2.00%", "2.00%")
    for base, label, *pairs in ((120, "预测期增长率", ("4.00%", "–25.00%"), ("2.00%", "–15.30%")),
                                (136, "息税前利润率", ("0.01%", "–5.40%"), ("0.03%", "–5.75%")),
                                (168, "折现率", ("9.50%", "–13.10%"), ("10.55%", "–13.40%"))):
        found += chars(label, 50, base)
        for right, (low, high) in zip((300, 400), pairs, strict=True):
            found += chars(high, 0, base, right=right) + chars(low, 0, base, right=right - width_of(high) - 3)
    table = table_of(found)
    assert table.rows[0] == ["", "2025年", "2024年"]
    assert table.rows[1] == ["预测期增长率", "4.00%–25.00%", "2.00%–15.30%"]


def test_a_range_in_one_cell_is_written_without_a_gap():
    """「4,679-5,867」「2.24%-4.50%」：一格里的「几到几」照原样连着写。隔开一个空，后半截看着像负数。"""
    rows = [["矿区", "发热量", "利率"], ["东山", "4,679-5,867", "2.24%-4.50%"], ["西山", "4,475-4,808", "3.00%-3.98%"]]
    table, = grid_tables(_framed(rows, (50, 200, 300, 400)))[0]
    assert table.rows == rows
    found = row(100, "", "2025年", "2024年") + row(120, "商誉", "12,345,678.90", "22,345,678.90")
    assert table_of(found + row(140, "增长率", "2.00%–15.30%", "4.00%–25.00%")).rows[2] == [
        "增长率", "2.00%–15.30%", "4.00%–25.00%"]


def test_a_long_amount_that_touches_its_name_is_cut_off():
    """金额写到分、顶满了一格，离项目名只有半个字：旁边还有别的数，是表里的一行，照样切开。"""
    rights = (215.5, 340)
    found = row(100, "", "本期数", "上年同期数", rights=rights)
    found += row(120, "投资活动", "492.65", "753.05", rights=rights)
    found += row(140, "经营活动产生的", "105,619,808,843.44", "30,347,119,177.87", rights=rights)
    table, = tables_in(spaced_tables(to_lines(found), 50, 420, []))
    assert table.rows[-1] == ["经营活动产生的", "105,619,808,843.44", "30,347,119,177.87"]


def test_units_over_two_columns_that_touch_are_cut_apart():
    """「（人民币百万元）（占收入百分比）」是两列各自的单位；「(i)(iii)」是跟着前面那个字的附注号。"""
    line, = to_lines(chars("（人民幣百萬元）（佔收入百分比）", 200, 100))
    assert [seg.text for seg in line.segs] == ["（人民幣百萬元）", "（佔收入百分比）"]
    line, = to_lines(chars("股份酬金(i)(iii)", 50, 100))
    assert len(line.segs) == 1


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
    assert table.rows[0] == ["借款人", "行业", "贷款金额", "占比"]
    assert table.rows[1] == ["甲", "交通运输业", "27,386", "1.88"]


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


def test_a_year_over_one_of_a_restated_pair_covers_both():
    """「2024年」靠右印在「调整后 | 调整前」的后一个上面，说的是两列；「调整前」挨着「增减(%)」，也切得开。"""
    rights = (200, 260, 320, 364, 430, 490)
    found = row(100, "", "2025年", rights=rights[:1]) + chars("2024年", 0, 100, right=320)
    found += chars("2023年", 0, 100, right=490) + chars("项目", 50, 120)
    for name, right in (("调整后", 260), ("调整前", 320), ("调整后", 430), ("调整前", 490)):
        found += chars(name, 0, 120, right=right)
    found += chars("增减(%)", 324, 120)
    for base in (140, 160):
        found += row(base, "收入", "70,854", "58,119", "63,789", "28.79", "55,411", "60,067", rights=rights)
    table, = spaced_tables(to_lines(found), 50, 490, [])
    assert table.rows[0] == ["项目", "2025年", "2024年 调整后", "2024年 调整前", "增减(%)",
                             "2023年 调整后", "2023年 调整前"]


def test_a_unit_in_brackets_stays_with_its_name():
    """「税前利润（百万美元）」的字正好写到一列数的右边，全角括号自己又带着空：括号里的单位不切到下一列去。
    它管着两列、和两列一样宽，按宽窄切的时候也不从括号中间切开。"""
    found = chars("税前利润", 0, 100, right=300) + chars("（百万美元）", 303.5, 100) + chars("资产", 380, 100)
    found += row(120, "甲银行", "1,234,988", "12,345,678") + row(140, "乙银行", "940", "11,345,678")
    assert table_of(found).rows[0] == ["", "税前利润（百万美元）", "资产"]
    rights = (240, 300, 360, 420)
    found = chars("资产（百万美元）", 215, 100) + chars("利润（百万美元）", 335, 100)
    found += row(114, "", "2026年", "2025年", "2026年", "2025年", rights=rights)
    for base, name in ((130, "甲银行"), (145, "乙银行")):
        found += row(base, name, "1,988", "1,722", "988", "940", rights=rights)
    assert table_of(found, right=420).rows[0][1:] == [
        "资产（百万美元） 2026年", "资产（百万美元） 2025年", "利润（百万美元） 2026年", "利润（百万美元） 2025年"]


def test_dates_in_brackets_wider_than_the_figures_are_still_names():
    """「（2026年9月30日）（2025年12月31日）」居中印在两列数上面，两头都伸出去，中间没有缝。"""
    found = chars("本报告期末", 250, 100) + chars("上年末", 370, 100) + chars("项目", 50, 107)
    found += chars("（2026年9月30日）", 0, 114, right=310) + chars("（2025年12月31日）", 311, 114)
    found += row(135, "总资产", "246,699", "217,739", rights=(300, 400))
    found += row(155, "所有者权益", "76,117", "72,823", rights=(300, 400))
    table, = spaced_tables(to_lines(found), 50, 420, [])
    assert table.rows[0] == ["项目", "本报告期末 （2026年9月30日）", "上年末 （2025年12月31日）"]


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


def test_a_ruled_box_with_figures_run_together_is_not_a_table():
    """柱子的边围出几个框，柱顶上几个数连成一串：不是表格的框线。单子上十几位的账号照样是表格。"""
    hlines, vlines = _box(3, (50, 200, 300, 400))
    def drawn(*rows):
        return page_of([c for i, cells in enumerate(rows) for text, x in zip(cells, (55, 202, 302), strict=True)
                        for c in chars(text, x, 105 + 20 * i, em=6)], hlines=hlines, vlines=vlines)

    assert grid_tables(drawn(("收入", "1,7516655581,048", "12"), ("支出", "20", "10"), ("利润", "9", "5"))) == (
        [], set())
    tables, _used = grid_tables(drawn(
        ("名称", "账号", "余额"), ("甲", "0123456789012345", "10"), ("乙", "6543210987654321", "5")))
    assert len(tables) == 1


def test_addresses_do_not_spoil_a_ruled_table():
    """年报里「环境信息披露报告的查询索引」一格一个网址，里面的「10.20.130.140」不是几个数连成一串。"""
    rows = [["1", "甲工厂", "http://10.20.130.140:8081/index?code=91500108"], ["2", "乙工厂", "http://10.20.130.150/2024"]]
    table, = grid_tables(_framed([["序号", "企业名称", "查询索引"], *rows], (50, 90, 200, 560)))[0]
    assert table.rows == [["序号", "企业名称", "查询索引"], *rows]


def test_a_figure_cut_by_the_page_edge_does_not_spoil_the_table():
    """格子窄，一个数拆成两行，后一行翻到了下一页：剩下的「7,236,462,1」「67,681,835.」不算几个数连成一串。"""
    hlines, vlines = _box(2, (50, 200, 300, 400))
    rows = [("项目", "股本", "盈余公积"), ("上年期末余额", "7,236,462,1", "67,681,835.")]
    page = page_of([c for i, cells in enumerate(rows) for text, x in zip(cells, (55, 205, 305), strict=True)
                    for c in chars(text, x, 105 + 20 * i, em=8)], hlines=hlines, vlines=vlines)
    assert [table.rows for table in grid_tables(page)[0]] == [[list(row) for row in rows]]


def test_shading_that_boxes_several_rows_is_not_a_table():
    """底纹的边围出来的一格里上下叠着三行数，中间没有空格（「18%19.5%(3)」）：列靠对齐分，不按这几个框。"""
    hlines, vlines = _box(1, (50, 200, 300, 400), height=80)
    rows = [("经营亏损", "(18%)", "(3.5%)"), ("毛利", "19.5%", "2.1%"), ("费用", "(3)", "(4)")]
    found = [c for i, cells in enumerate(rows)
             for text, x in zip(cells, (55, 205, 305), strict=True) for c in chars(text, x, 110 + 20 * i)]
    assert grid_tables(page_of(found, hlines=hlines, vlines=vlines)) == ([], set())


def test_a_statement_with_only_upright_lines_is_left_to_alignment():
    """只画竖线、没有横线：一整列的数都落在一格里，不能当成一格。"""
    hlines, vlines = _box(1, (50, 200, 300, 400), height=200)
    found = []
    for i in range(8):
        for text, x in (("项目名", 55), (f"{i + 1},234", 205), (f"{i + 1},567", 305)):
            found += chars(text, x, 105 + 20 * i)
    assert grid_tables(page_of(found, hlines=hlines, vlines=vlines)) == ([], set())


def test_a_column_line_left_out_of_a_frame_is_put_back():
    """隔两列才画一道竖线，「367,812」和「-31.6%」左右排在一格里：每一行都从同一处分开，照分开的读。"""
    rows = [["项目", "年初至报告期末", "增减", "本报告期"], ["营业收入", "367,812", "-31.6%", "66,495"],
            ["利润总额", "94,433", "-53.9%", "68,616"], ["净利润", "89,430", "-46.7%", "45,059"]]
    hlines, vlines = _box(4, (50, 200, 400, 500))
    found = [c for i, cells in enumerate(rows) for text, x in zip(cells, (55, 205, 330, 405), strict=True)
             for c in chars(text, x, 105 + 20 * i)]
    table, = grid_tables(page_of(found, hlines=hlines, vlines=vlines))[0]
    assert table.rows == rows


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


def test_the_posts_of_one_person_go_on_over_the_page():
    """任职表翻页，名字那一格盖住下一页开头几行。几行都写着「董事 | 至今」：是正文，不是列名，不并到上一行去。"""
    edges = (50, 150, 280, 350, 420, 500)
    names, post = ["姓名", "单位", "职务", "起始", "终止"], ["王小明", "甲公司", "董事", "2015-8", "至今"]
    first = _framed([names, post], edges[:-1])
    first.hlines, first.vlines = _box(2, edges)
    posts = [["", "乙公司", "董事", "2015-9", "至今"], ["", "丙公司", "董事", "2016-2", "至今"],
             ["李四", "丁公司", "监事", "2017-6", "至今"]]
    second = _framed(posts, edges[:-1], number=2)
    hlines, second.vlines = _box(3, edges)
    second.hlines = [(y, 150 if y == 110 else 50, 500) for y, _, _ in hlines]
    joined, = join_pages([Block("t", page.number, table=table, last_page=page.number)
                          for page in (first, second) for table in grid_tables(page)[0]])
    assert joined.table.rows == [names, post, *posts]


def _two_level(body: list[list[str]], *, number: int = 1, wide: str = "") -> Page:
    """两层列名的框线表：「项目」「本报告期」各占两行，「上年同期」底下是「调整前｜调整后」。wide：列名底下通栏的一行。"""
    xs, top = (50, 138, 238, 338, 438), 130 + 20 * bool(wide)
    foot = top + 20 * len(body)
    found = chars("项目", 55, 115) + chars("本报告期", 143, 115) + chars("上年同期", 300, 105)
    found += chars("调整前", 243, 125) + chars("调整后", 343, 125) + chars(wide, 55, 145)
    for i, cells in enumerate(body):
        for text, x in zip(cells, xs, strict=False):
            found += chars(text, x + 5, top + 15 + 20 * i)
    hlines = [(110, 238, 438), *((y, 50, 438) for y in (90, 130, *range(top, foot + 1, 20)))]
    vlines = [(x, 90, 130) for x in (50, 138, 238, 438)] + [(338, 110, 130)]
    vlines += [(x, top, foot) for x in xs] + [(x, 130, top) for x in (50, 438) if wide]
    return page_of(found, hlines=hlines, vlines=vlines, number=number)


_TWO_LEVELS = ["项目", "本报告期", "上年同期 调整前", "上年同期 调整后"]


@pytest.mark.parametrize(("name", "rest"), [
    ("股东的扣除非经常", ["", "", ""]), ("股东的净利润", ["", "", "", ""]), ("股东的净利润", ["", "调整", ""])])
def test_a_row_cut_by_the_page_goes_on_under_the_names_printed_again(name, rest):
    """每页重印两层列名的表，「归属于上市公司」留在上一页，剩下的半个名字到了下一页的列名底下：接回上一行，不算列名。"""
    last = ["归属于上市公司", "2,042", "未经追溯调整的数" if any(rest) else "1,696", "1,697"]
    pages = [_two_level([["营业收入", "24,804", "21,207", "21,208"], last]),
             _two_level([[name, *rest], ["总资产", "185,949", "173,299", "173,300"]], number=2)]
    joined, = join_pages([Block("t", page.number, table=table, last_page=page.number)
                          for page in pages for table in grid_tables(page)[0]])
    whole = [last[0] + name, last[1], last[2] + rest[1], last[3]]
    assert joined.table.rows == [_TWO_LEVELS, ["营业收入", "24,804", "21,207", "21,208"], whole,
                                 ["总资产", "185,949", "173,299", "173,300"]]


def _names_over_a_page(last: list[str], *first: str) -> list[str]:
    """上一页最后一行、下一页头一行，接起来以后各行的名字。"""
    below = [[*first, "", "", ""][:4], ["总资产", "185,949", "173,299", "173,300"]]
    pages = [_two_level([last]), _two_level(below, number=2)]
    joined, = join_pages([Block("t", page.number, table=table, last_page=page.number)
                          for page in pages for table in grid_tables(page)[0]])
    return [r[0] for r in joined.table.rows]


@pytest.mark.parametrize(("last", "name"), [
    ("净利润", "按产品分类"), ("归属于上市公司", "二、负债"), ("归属于上市公司", "其中："),
    ("归属于上市公司", "归属于少数股东"), ("在某一时段确认", "按合同期限分类"), ("在某一时段确认", "合同类型")])
def test_a_small_heading_at_the_top_of_the_next_page_is_a_row_of_its_own(last, name):
    """上一页最后一个项目名没有写到格子的右边，就是写完了；带编号、冒号的，和上一个项目开头一样的，
    收入分解表里「按什么分类」的，另起一行。"""
    assert _names_over_a_page([last, "2,042", "1,696", "1,697"], name) == ["项目", last, name, "总资产"]


def test_words_do_not_go_on_from_a_figure():
    """下一页的头一行在数的底下也写着字：是另一层列名（「主要会计数据 | 2025年末」），不是上一行折下来的。"""
    last = ["归属于上市公司", "2,042,387,696.55", "1,696", "1,697"]
    assert _names_over_a_page(last, "主要会计数据", "期末数") == ["项目", last[0], "主要会计数据", "总资产"]


def test_a_comma_takes_the_word_before_it_to_the_next_page():
    """格子里还放得下一个字，下一页却从「外，」写起：逗号不放在行首，前面那个字跟着它折了下去。"""
    names = _names_over_a_page(["套期保值业务", "2,042", "1,696", "1,697"], "外，持有的损益")
    assert names == ["项目", "套期保值业务外，持有的损益", "总资产"]
    assert _names_over_a_page(["套期保值业务", "2,042", "1,696", "1,697"], "外持有的损益")[2] == "外持有的损益"


@pytest.mark.parametrize("cells", [["", "", ""], ["--", "--", "--"], ["—", "", "—"]])
def test_the_first_row_under_two_levels_of_names_is_not_a_third(cells):
    """「其中：」「一、持续的公允价值计量 | -- | --」紧跟在两层列名底下，没有数：是正文的头一行，短横也不写进列名。"""
    body = [["一、持续的计量", *cells], ["交易性金融资产", "5,595", "5,136", "5,137"]]
    table, = grid_tables(_two_level(body))[0]
    assert table.rows == [_TWO_LEVELS, *body]


def test_a_small_heading_across_the_table_is_not_part_of_every_name():
    """「一、合营企业」通栏印在列名底下，管的是下面几行，不能跟在每一列的名字后面。"""
    table, = grid_tables(_two_level([["甲公司", "5,595", "5,136", "5,137"]], wide="一、合营企业"))[0]
    assert table.rows == [_TWO_LEVELS, ["一、合营企业", "", "", ""], ["甲公司", "5,595", "5,136", "5,137"]]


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


@pytest.mark.parametrize("empty", [[], [["发放贷款", "", ""]]])
def test_a_page_that_opens_with_a_heading_keeps_the_dates_of_the_table(empty):
    """翻到下一页，头一行是通栏的「流动负债：」：它不是列名，下面的数还是上一页那两个日期的。紧跟着的一行没填数的也不是。"""
    edges, rows = (50, 200, 300, 400), [["流动负债：", "", ""], *empty, ["短期借款", "59,876", "45,630"]]
    hlines, _vlines = _box(len(rows), edges)
    below = 90 + 20
    vlines = [(x, 90 if x in (50, 400) else below, 90 + 20 * len(rows)) for x in edges]
    found = [one for i, cells in enumerate(rows) for text, x in zip(cells, edges, strict=False)
             for one in chars(text, x + 5, 105 + 20 * i)]
    first, = grid_tables(_framed([["项目", "9月30日", "12月31日"], ["商誉", "13,962", "16,522"]], edges))[0]
    second, = grid_tables(page_of(found, hlines=hlines, vlines=vlines, number=2))[0]
    block, = join_pages([Block("t", 1, table=first, last_page=1), Block("t", 2, table=second, last_page=2)])
    assert block.table.rows == [["项目", "9月30日", "12月31日"], ["商誉", "13,962", "16,522"], *rows]


def test_new_column_names_on_the_next_page_do_not_stick_to_the_figures_above():
    """上一页最后一行是「净资产收益率 3.28% 2.51%」，下一页头一行换了列名，前一格空着：不是一行切成了两半。"""
    edges = (50, 200, 300, 400)
    rows = [["", "本报告期末", "上年度末"], ["总资产", "135,311", "138,049"]]
    block, = _over_two_pages([["项目", "本报告期", "上年同期"], ["净资产收益率", "3.28%", "2.51%"]], rows, edges, edges)
    assert block.table.rows[1:] == [["净资产收益率", "3.28%", "2.51%"], *rows]
    # 「-2.49%」的百分号翻到了下一页，照样拼回去。
    cut, = _over_two_pages([["项目", "本报告期", "上年同期"], ["存单余额", "5.05%", "-2.49"]],
                           [["", "", "%"], ["总资产", "135,311", "138,049"]], edges, edges)
    assert cut.table.rows[1] == ["存单余额", "5.05%", "-2.49%"]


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
    return [block.text for block in paragraphs(lines, left, right_edges(lines, left, right), EM, **kwargs)]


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


def test_a_table_wider_than_the_text_does_not_move_the_text_s_edges():
    """表从版心外面起头、一直伸到版心外面（中兴的年报）：正文写到自己的右边就算写满了。"""
    texts = [SENTENCE[:30], SENTENCE[4:36], SENTENCE[:10] + "。"]
    table = [c for i in range(4) for c in row(
        100 + 15 * i, f"示例科技有限公司第{i}分公司通讯产品制造销售", "1,000", "2,000", rights=(480, 560), x=20)]
    lines = to_lines(table + chars(texts[0], 110, 200) + chars(texts[1], 90, 215) + chars(texts[2], 90, 230))
    assert right_edge(lines, 20, 560) == pytest.approx(410)
    assert _joined(lines[-3:]) == ["".join(texts)]


def test_each_size_of_type_has_its_own_right_edge():
    """正文写到 350，表下面的小字注跟着表写到 410：各算各的，正文写满的一行不会当成没写满。"""
    body, note = [SENTENCE[:30], SENTENCE[6:36], SENTENCE[2:32], SENTENCE[:12] + "。"], (SENTENCE + SENTENCE)[:45]
    lines = to_lines([c for i, text in enumerate(body) for c in chars(text, 50, 100 + 15 * i)]
                     + [c for i in range(4) for c in chars(note, 50, 300 + 12 * i, em=8)])
    edges = right_edges(lines, 50, 410)
    assert edges[20] == pytest.approx(350) and edges[16] == pytest.approx(410)
    assert _joined(lines)[0] == "".join(body)


def test_lines_set_narrower_than_the_text_fill_their_own_measure():
    """项目符号下面的几行、格子里的一段话，字和正文一样大，排得比正文窄：写到自己的右边就是写满了。

    句号可以挂到边外面半个字。只有两三行一样长的（几个长短一样的小标题）不算。
    """
    body = [SENTENCE[:36], SENTENCE[1:37], SENTENCE[:36]]
    items = ["• " + SENTENCE[:24], SENTENCE[3:28], SENTENCE[5:30], SENTENCE[1:26], SENTENCE[:25], SENTENCE[:6] + "。"]
    lines = to_lines([c for i, text in enumerate(body) for c in chars(text, 50, 100 + 15 * i)]
                     + [c for i, text in enumerate(items) for c in chars(text, 60, 200 + 15 * i)]
                     + chars(SENTENCE[:24] + "。", 65, 290))
    assert _joined(lines)[1:] == ["".join(items), SENTENCE[:24] + "。"]
    titles = [SENTENCE[:14], SENTENCE[2:16], SENTENCE[4:18]]
    lines = to_lines([c for i, text in enumerate([*body, *titles])
                      for c in chars(text, 50, 100 + 15 * i + 30 * (i > 2))])
    assert _joined(lines)[1:] == titles


def test_a_dash_printed_a_little_high_over_a_bracket_stays_in_its_line():
    """「……用户经营」—精准识别……」：破折号印得高一点点，压着前面的括号：还是一行，不从这里断开。"""
    found = (chars("把重点转向「用户经营」", 50, 101.2, em=12) + chars("—", 177.6, 100, em=12)
             + chars("精准识别客户的需求", 184, 101.2, em=12))
    assert [line.text for line in to_lines(found)] == ["把重点转向「用户经营」—精准识别客户的需求"]


def test_a_line_that_names_a_note_on_the_next_line_goes_on():
    """「……的资料载列于附｜注28(a)。」：下一行打头的「注28」不是一条新的注，是上一行说的那一条。"""
    texts = ["期内授出的购股权和奖励股份的资料，以及按公允价值计算的开支，载列于附", "注28(a)。"]
    lines = to_lines(chars(texts[0], 50, 100) + chars(texts[1], 50, 115))
    assert _joined(lines) == ["".join(texts)]
    # 上面一行说完了的，是一条注
    lines = to_lines(chars(SENTENCE[:33] + "。", 50, 100) + chars("注2：按年末汇率折算。", 50, 115))
    assert len(_joined(lines)) == 2


def test_a_bold_first_sentence_folded_onto_the_next_line_stays_in_its_paragraph():
    """段首一句加粗，折到了下一行，说完以后接着是不加粗的字：一段话，不从折行的地方断开。"""
    first, rest, body = SENTENCE[:30], SENTENCE[30:36] + "。", SENTENCE[:23]
    lines = to_lines(chars(first, 50, 100, bold=True) + chars(rest, 50, 115, bold=True)
                     + chars(body, 50 + 7 * EM, 115) + chars(SENTENCE[20:30] + "。", 50, 130))
    assert _joined(lines) == [first + rest + body + SENTENCE[20:30] + "。"]


def test_a_line_that_stops_inside_a_bracket_goes_on():
    """「（2026年上半年：3,000万元；」停在括号里面：话没说完，下一行接着，哪怕两行都缩进两格。"""
    texts = ["公平值收益减少（2026年上半年：3千万元；", "2025年上半年：2亿元）已抵销部分升幅。"]
    lines = to_lines(chars(texts[0], 70, 100) + chars(texts[1], 70, 115) + chars(SENTENCE[:20], 50, 200))
    right = max(line.x1 for line in lines[:1])
    assert [block.text for block in paragraphs(lines[:2], 50, {0: right}, EM)] == ["".join(texts)]


def test_the_first_line_of_a_paragraph_is_not_glued_to_the_title_above():
    """标题正好写到右边、没有句号；下一行空两格，再下一行回到左边：标题自成一段，第三行也不会单甩出去。"""
    title, first, rest = SENTENCE[:30], SENTENCE[2:30], SENTENCE[:9] + "。"
    for x in (50, 70):  # 标题顶格、标题也空两格
        lines = to_lines(chars(title, x, 100) + chars(first, 70, 118) + chars(rest, 50, 133))
        assert _joined(lines) == [title, first + rest]


def test_a_unit_printed_at_the_right_stands_alone():
    """「单位：平方米」靠右印，正好到右边；下一行从最左边起头，不是它的下半句。"""
    lines = to_lines(chars("单位：平方米", 0, 100, right=350) + chars("风险提示：", 50, 115, bold=True)
                     + chars(SENTENCE[:30], 50, 130) + chars(SENTENCE[:9] + "。", 50, 145))
    assert _joined(lines) == ["单位：平方米", "风险提示：", SENTENCE[:30] + SENTENCE[:9] + "。"]


def test_a_long_line_that_stops_at_a_comma_goes_on():
    """后面的名字放不下，一行早早换了：停在顿号、逗号上，话没说完。下一行是另一条的不算。"""
    texts = [SENTENCE[:36], SENTENCE[:26] + "、", "WANG Xiaoming先生" + SENTENCE[:4] + "。"]
    assert _joined(_prose(texts, pitch=15)) == ["".join(texts)]
    texts = [SENTENCE[:36], SENTENCE[:26] + "，", "(2) " + SENTENCE[:20] + "。"]
    assert _joined(_prose(texts, pitch=15)) == ["".join(texts[:2]), texts[2]]


def test_closing_marks_go_down_with_the_character_before_them():
    """「共”，」三个字拆不开，放不下就一起换到下一行：上一行短了三个字，也是写满了。"""
    texts = [SENTENCE[:36], SENTENCE[:33], "共”，" + SENTENCE[:6] + "。"]
    assert _joined(_prose(texts, pitch=15)) == ["".join(texts)]


def test_a_last_line_before_a_gap_is_not_taken_for_a_first_line():
    """编号下面缩进的一段，末一行正好写满，隔开一截才是下一段：下一段往左回两格，它不因此变成段首。"""
    lines = to_lines(chars("(i) " + SENTENCE[:33], 50, 100) + chars(SENTENCE[:32], 74, 115)
                     + chars(SENTENCE[3:36] + "，", 50, 137) + chars(SENTENCE[:5] + "。", 50, 152))
    assert _joined(lines)[0] == "(i) " + SENTENCE[:33] + SENTENCE[:32]


def test_the_second_half_of_a_line_is_not_a_unit_printed_at_the_right():
    """破折号的基线高一点，一行从那里断成两截：后半截从中间起头，下一行回到左边，照样接着写。
    靠右印的「单位：千元」自成一行。"""
    lines = to_lines(chars(SENTENCE[:18] + "，" + SENTENCE[:17], 50, 100) + chars(SENTENCE[:18], 50, 115)
                     + chars("精准识别碎片化场景，需求正在变", 260, 119) + chars(SENTENCE[:9] + "。", 50, 130))
    assert _joined(lines)[-1].endswith("需求正在变" + SENTENCE[:9] + "。")
    lines = to_lines(chars("单位：千元", 0, 100, right=410) + chars(SENTENCE[:36], 50, 115)
                     + chars(SENTENCE[:9] + "。", 50, 130))
    assert _joined(lines) == ["单位：千元", SENTENCE[:36] + SENTENCE[:9] + "。"]


def test_paragraphs_beside_a_picture_are_narrower_than_the_rest():
    """同一处起头的段落有宽有窄：上面几段写满一行，图旁边的几段只写到一半（中国平安的证券业务）。窄的也各接成一段。"""
    wide = [SENTENCE[:36], SENTENCE[:36], SENTENCE[:8] + "。"]
    narrow = [SENTENCE[:11] + "，" + SENTENCE[:11 - i % 2] for i in range(6)]
    texts = [*wide, "", *narrow[:3], SENTENCE[:6] + "。", "", *narrow[3:], SENTENCE[:9] + "。"]
    lines = to_lines([c for i, text in enumerate(texts) for c in chars(text, 50, 100 + 15 * i)])
    assert _joined(lines) == ["".join(texts[:3]), "".join(texts[4:8]), "".join(texts[9:])]


def test_the_name_of_the_first_column_is_not_a_heading():
    """「单位：千元」靠右，「项目」粗体、比旁边的列名高半行，落在了表外面（中兴的主要会计数据）：当成标题，
    整张表会算到「项目」那一节里去。它不留下，单位紧挨着表。「（千元）」「三个月」也不是标题。"""
    found = (chars("单位：千元", 0, 100, right=410) + chars("项目", 50, 116, bold=True)
             + row(134, "经营业绩", "2026年1-6月", "2025年1-6月", rights=(300, 410))
             + row(152, "营业收入", "78,025", "71,552", rights=(300, 410))
             + row(170, "净利润", "2,752", "5,057", rights=(300, 410)))
    page = page_of(found)
    blocks = page_blocks(page, [], in_zones(page, page.chars, [], False), EM, 2.1, False)
    assert [block.kind for block in blocks] == ["p", "t"]
    assert blocks[1].table.rows[0] == ["经营业绩", "2026年1-6月", "2025年1-6月"]
    for word in ("（千元）", "三個月"):
        line, = to_lines(chars(word, 50, 100, bold=True))
        assert heading_level(word, line, EM) == 0


def test_loose_lines_under_a_bullet_are_one_paragraph():
    """行距排得松（字高的两倍多），项目符号下面的几行又比正文缩进：和上一行一样缩进的接着写。"""
    body = [SENTENCE[:36], SENTENCE[1:37]]
    items = ["• " + SENTENCE[:30], SENTENCE[3:33], SENTENCE[5:35], SENTENCE[:6] + "。"]
    lines = to_lines([c for i, text in enumerate(body) for c in chars(text, 50, 100 + 24 * i)]
                     + [c for i, text in enumerate(items) for c in chars(text, 90 if not i else 110, 160 + 24 * i)])
    assert _joined(lines)[-1] == "".join(items)


def test_a_note_mark_over_a_last_line_of_two_characters():
    """一段的末一行只有「元。」，上面印着小号的「14」：两排字数一样多，小的那排是脚注编号。"""
    lines = to_lines(chars("元", 50, 100) + chars("14", 60, 95, em=5) + chars("。", 65, 100))
    assert [line.text for line in lines] == ["元¹⁴。"]


@pytest.mark.parametrize("pitch", [15, 26])
def test_a_paragraph_that_opens_in_bold_is_one_paragraph(pitch):
    """段首空两格、整行加粗，写满了没说完；下一行回到左边接着写，不加粗：是同一段，头一行不是标题。
    行距比全篇的松一些也一样（片仔癀半年报的经营情况）。"""
    lines = to_lines(chars(SENTENCE[:28], 70, 100, bold=True) + chars(SENTENCE[4:34], 50, 100 + pitch)
                     + chars(SENTENCE[:9] + "。", 50, 100 + 2 * pitch))
    assert _joined(lines) == [SENTENCE[:28] + SENTENCE[4:34] + SENTENCE[:9] + "。"]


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


@pytest.mark.parametrize("end", ["。", "。”", "。）"])
@pytest.mark.parametrize("bold", [True, False])
def test_a_heading_after_a_paragraph_that_fills_its_last_line_stands_alone(bold, end):
    """上一段最后一行正好写满：下一行没写满、没有标点，是下一节的标题，不接在上一段后面。"""
    texts = [SENTENCE[:30], SENTENCE[6:36 - len(end)] + end, "流动资产、存货", SENTENCE[3:33], SENTENCE[1:20] + "。"]
    lines = to_lines([c for i, text in enumerate(texts) for c in chars(text, 50, 100 + i * 15, bold=bold and i == 2)])
    assert _joined(lines) == [texts[0] + texts[1], texts[2], texts[3] + texts[4]]


def test_a_bold_line_further_down_than_the_line_spacing_is_a_heading():
    """上一段最后一行写满了又没有句号：下一行加粗，离得也比段里的行距远，是下一节的标题。行距一样的是话里加粗的几个字。"""
    texts = [SENTENCE[:30], SENTENCE[6:36], SENTENCE[2:32], "可能面对的风险", SENTENCE[1:20] + "。"]
    for drop, joined in ((27, ["".join(texts[:3]), *texts[3:]]), (15, ["".join(texts[:4]), texts[4]])):
        bases = (100, 115, 130, 130 + drop, 145 + drop)
        lines = to_lines([c for i, (text, base) in enumerate(zip(texts, bases, strict=True))
                          for c in chars(text, 50, base, bold=i == 3)])
        assert _joined(lines) == joined


@pytest.mark.parametrize("mark", ["• ", "①", "1)", "2.", "(3)"])
def test_an_item_mark_starts_a_new_paragraph(mark):
    texts = [SENTENCE[:30], mark + SENTENCE[:12] + "。", mark + SENTENCE[5:20] + "。"]
    assert _joined(_prose(texts, pitch=15)) == texts


def test_a_line_of_tick_boxes_stands_alone():
    """「……情况说明」正好写满一行，下一行的「□ 适用 √ 不适用」不接在后面。"""
    texts = [SENTENCE[:30], SENTENCE[6:36], "□ 适用 √ 不适用"]
    assert _joined(_prose(texts, pitch=15)) == [texts[0] + texts[1], texts[2]]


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


def test_a_bold_unit_over_a_table_is_not_a_heading():
    """粗体的「单位：人民币百万元」印在表前面：不是标题，下面几段不能都算在「单位」这一节里。"""
    line, title = to_lines(chars("单位：人民币百万元", 50, 100, bold=True) + chars("主要会计数据", 50, 140, bold=True))
    assert heading_level(line.text, line, EM) == 0 and heading_level(title.text, title, EM) == 3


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


def test_two_dates_one_under_the_other_stay_two():
    """顺丰的「披露日期」一格里写着两天；宁德时代的委员会开了两次会，第二次翻到了下一页。日期不接在一起。"""
    hlines, vlines = _box(3, (50, 200, 300, 400))
    rows = [("关联方", "金额", "披露日期"), ("甲公司", "1,464", ""), ("乙公司", "320", "")]
    found = [c for i, cells in enumerate(rows) for text, x in zip(cells, (55, 205, 305), strict=True)
             for c in chars(text, x, 105 + 20 * i)]
    for text, base in (("2023/12/13", 119), ("2024/3/27", 128), ("2025年11", 139), ("月3日", 148)):
        found += chars(text, 305, base)
    table, = grid_tables(page_of(found, hlines=hlines, vlines=vlines))[0]
    assert table.rows[1:] == [["甲公司", "1,464", "2023/12/13 2024/3/27"], ["乙公司", "320", "2025年11月3日"]]

    def over_the_page(day: str, then: str) -> list[list[str]]:
        edges = (50, 200, 300)
        a = Table([["委员会", "日期", "内容"], ["薪酬委员会", day, "审议甲议案"]], 700, 780, 1, 1, edges, True, 1)
        b = Table([["", then, "审议乙议案"], ["提名委员会", "", "审议丙议案"]], 60, 100, 2, 0, edges, True, 2)
        assert join_tables(a, b)
        return a.rows[1:]

    assert over_the_page("2025年7月29日", "2025年9月4日") == [
        ["薪酬委员会", "2025年7月29日", "审议甲议案"], ["", "2025年9月4日", "审议乙议案"],
        ["提名委员会", "", "审议丙议案"]]
    assert over_the_page("2025年7月", "29日")[0] == ["薪酬委员会", "2025年7月29日", "审议甲议案审议乙议案"]


def test_a_row_cut_by_the_page_break_is_put_back_together():
    """「16,608,856,283.14」拆成两行，后一行翻到了下一页：拼回一个数。下一页本来就是另一行的不拼。"""
    def halves(first: list[str], second: list[str]) -> list[list[str]]:
        edges = (50, 200, 300, 400)
        a = Table([["项目", "收入", "成本", "说明"], first], 700, 780, 1, 1, edges, True, 1)
        b = Table([second, ["其他", "3,028.49", "2,482.51", ""]], 60, 100, 2, 0, edges, True, 2)
        assert join_tables(a, b)
        return a.rows[1:]

    last = ["其他", "3,028.49", "2,482.51", ""]
    assert halves(["通讯及数", "16,608,85", "13,736,372.", "自有"], ["据中心", "6,283.14", "78", "资金"]) == [
        ["通讯及数据中心", "16,608,856,283.14", "13,736,372.78", "自有资金"], last]
    whole, below = ["汽车电子", "32,391.49", "27,811.50", ""], ["医疗电子", "608.85", "457.78", ""]
    assert halves(whole, below) == [whole, below, last]


def test_the_next_note_on_a_new_page_keeps_its_own_table():
    """附注的字比正文小，「8 存货」和一条脚注一样大。它后面那张表的列名和上一条附注的一样，也不接到上一张表的末尾。"""
    def notes(*between: Block, header: bool = True) -> list:
        def table(page: int, *rows) -> Block:
            lines = [["", "2026年", "2025年"], *map(list, rows)] if header or page == 1 else list(map(list, rows))
            made = Table(lines, 60, 100, page, int(header or page == 1), (200, 300, 400), False, page)
            return Block("t", page, table=made, last_page=page)

        blocks = [table(1, ("预付款", "19", "15")), *between, table(2, ("原材料", "58", "23"))]
        return [block.text or [row[0] for row in block.table.rows] for block in join_pages(blocks)]

    title = Block("h", 2, "8 存货", 4, last_page=2, small=True)
    remark = Block("p", 1, "¹ 不包括联营公司", last_page=1, small=True)
    assert notes(title) == [["", "预付款"], "8 存货", ["", "原材料"]]
    assert notes(remark) == [["", "预付款"], remark.text, ["", "原材料"]]  # 脚注写完，上一张表就完了
    assert notes(remark, header=False) == [["", "预付款", "原材料"], remark.text]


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


def test_half_of_a_page_foot_is_dropped_too():
    """分了栏的几页，页脚从中间切成两截（中国平安）：带页码的整行每页都有，认得出来；公司名那一截只在三页上，也去掉。"""
    loaded = []
    for number in range(1, 41):
        lines = to_lines(chars(SENTENCE[:number % 20 + 10], 50, 400), number)
        name = chars("示例控股（集团）股份有限公司", 120, 820)
        folio = chars(f"{number}二零二六年中报", 30, 820)
        halves = [folio, name] if number in (6, 17, 29) else [folio + name]
        lines += [line for half in halves for line in to_lines(half, number)]
        loaded.append((page_of(lines, number=number), [], lines))
    drop_furniture(loaded, SimpleNamespace(dropped=Counter(), units={}))
    assert all([line.text for line in lines] == [SENTENCE[:number % 20 + 10]]
               for number, (_page, _tables, lines) in enumerate(loaded, 1))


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


def _without_furniture(pages: list[list], pictures: tuple[int, ...] = ()) -> list[list[str]]:
    """每页给几行（一行是 (字, 左边, 基线) ，可以有几截），去掉页眉页脚以后剩下的字。pictures 是整页都是图的几页。"""
    loaded = []
    for number, rows in enumerate(pages, 1):
        found = [c for text, x, base in rows for c in chars(text, x, base)]
        loaded.append((page_of(found, number=number), [], to_lines(found, number)))
        loaded[-1][0].picture = number in pictures
    drop_furniture(loaded, Filing(len(pages), [], Counter()))
    return [[line.text for line in lines] for _page, _tables, lines in loaded]


def test_a_page_number_printed_beside_the_chapter_name_is_dropped():
    pages = [[(SENTENCE[:number + 10], 50, 400), (f"第{'一二三'[number % 3]}章 示例", 50, 700), (str(number), 500, 700)]
             for number in range(1, 9)]
    assert _without_furniture(pages) == [[SENTENCE[:number + 10]] for number in range(1, 9)]


def test_a_chapter_named_only_in_the_running_head_is_kept_once():
    """有的年报章名只印在页眉上。每章留头一次，后面才知道讲到哪一章，该不该留。"""
    pages = [[(name, 50, 30), (SENTENCE[:number + 10], 50, 400)] for number, name in enumerate(
        ["第三节 管理层讨论与分析"] * 5 + ["第四节 公司治理"] * 5, 1)]
    left = _without_furniture(pages)
    assert [lines[0] for lines in left if len(lines) == 2] == ["第三节 管理层讨论与分析", "第四节 公司治理"]
    assert [len(lines) for lines in left] == [2, 1, 1, 1, 1, 2, 1, 1, 1, 1]
    # 不写「第几节」的报告，「管理层讨论与分析」也留一次
    pages = [[(name, 50, 30), (SENTENCE[:number + 10], 50, 400)] for number, name in enumerate(
        ["示例证券年报"] * 5 + ["管理层讨论与分析"] * 5, 1)]
    assert [len(lines) for lines in _without_furniture(pages)] == [1, 1, 1, 1, 1, 2, 1, 1, 1, 1]


def test_a_section_title_that_happens_to_start_several_pages_is_not_a_running_head():
    """每个分部都有一节「业绩分析」，几回正好排在页首。页眉是一页接一页印的，隔着好几页的是标题。"""
    pages = [[(SENTENCE[:number + 10], 50, 400)] for number in range(1, 31)]
    for number in (4, 12, 20, 28):
        pages[number - 1].insert(0, ("业绩分析", 50, 60))
    left = _without_furniture(pages)
    assert sum("业绩分析" in lines for lines in left) == 4


def _starting_with(first: str, at: tuple[int, ...]) -> list[list[str]]:
    """二十页各有各的正文，每页第一行一样高；at 那几页的第一行是 first。"""
    names = "甲乙丙丁戊己庚辛壬癸子丑寅卯辰巳午未申酉"
    pages = [[(f"{name}产品的收入有所增加", 50, 60), (SENTENCE[:number + 10], 50, 400)]
             for number, name in enumerate(names)]
    for number in at:
        pages[number - 1][0] = (first, 50, 60)
    pages[0].insert(0, ("Example Inc.", 50, 200))
    return _without_furniture(pages)


def test_a_title_on_pages_that_otherwise_start_with_text_is_not_a_running_head():
    """「(i)智能手机」一连几页都排在页首，别的页在这个高度是各不相同的正文：它是标题。公司名照样去掉。"""
    left = _starting_with("(i)智能手機", (8, 9, 11, 12))
    assert [number for number, lines in enumerate(left, 1) if "(i)智能手機" in lines] == [8, 9, 11, 12]
    assert not any("EXAMPLE INC." in lines for lines in _starting_with("EXAMPLE INC.", (8, 9, 11, 12)))


def test_the_name_of_a_picture_page_does_not_count_as_text_at_the_top():
    """「董事会报告」印在九页页首，别的十八页各有各的开头，其中一页整页是图、页首印的是章名：
    那一页不算正文写到了页首的，「董事会报告」照样是页眉。"""
    pages = [[("董事会报告", 50, 60) if 9 < number < 19 else (f"{SENTENCE[number:number + 9]}章", 50, 60),
              (SENTENCE[:number + 5], 50, 400)] for number in range(1, 28)]
    assert "董事会报告" in _without_furniture(pages)[10]
    assert _without_furniture(pages, pictures=(5,))[10] == [SENTENCE[:16]]


@pytest.mark.parametrize("head", ["百萬元", "2025年"])
def test_column_names_at_the_top_of_a_page_are_not_a_running_head(head):
    """几张表都从页首开始，头一行「百萬元  百萬元」每页一样，去掉就看不出单位了。"""
    pages = [[(head, 300, 60), (head, 420, 60), (SENTENCE[:number + 10], 50, 400)] for number in range(1, 7)]
    pages += [[(SENTENCE[:number + 10], 50, 400)] for number in range(7, 21)]
    assert _without_furniture(pages)[:6] == [[f"{head}  {head}", SENTENCE[:number + 10]] for number in range(1, 7)]


def test_a_row_of_periods_at_the_top_of_a_page_is_not_a_running_head():
    """好几张分部表都从页首开始，头一行是三个「截至某月某日止三个月」，每页一样：去掉就分不出是哪一季的数。"""
    periods = [("截至2024年12月31日止三个月", 40, 60), (QUARTERS[0], 230, 60), (QUARTERS[1], 420, 60)]
    pages = [[*periods, (SENTENCE[:number + 10], 50, 400)] for number in range(1, 7)]
    pages += [[(SENTENCE[:number + 10], 50, 400)] for number in range(7, 21)]
    assert [len(lines) for lines in _without_furniture(pages)] == [2] * 6 + [1] * 14


def test_a_year_alone_on_the_first_line_is_not_a_page_number():
    """分部表的年份单独一行写在列名上面，正好排在页首：去掉就分不出是哪一年的表了。"""
    pages = [[(SENTENCE[:number + 10], 50, 400), (str(number), 290, 820)] for number in range(1, 9)]
    pages[4].insert(0, ("2025", 420, 60))
    left = _without_furniture(pages)
    assert left[4] == ["2025", SENTENCE[:15]] and all(len(lines) == 1 for lines in left[:4] + left[5:])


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
    assert two_columns(found, [], [])
    parts = zones(found, [], [], [], [])
    assert len(parts) == 2
    assert max(c.x1 for c in parts[0]) < 300 <= min(c.x0 for c in parts[1])


def test_a_statement_is_not_taken_for_two_columns():
    found = []
    for i in range(12):
        found += row(100 + 15 * i, f"第{i}项资产", f"{i}23,456", f"{i}65,432")
    assert not two_columns(found, [], [])


def test_two_tables_side_by_side_are_read_one_after_the_other():
    """左右并排两张表，各有各的项目名，行距不一样：先读完左边那张，再读右边的。"""
    found = []
    for i in range(12):
        found += row(100 + 11 * i, f"左表第{i}项", f"{i}7,771", f"{i}6,950", rights=(210, 270))
    for i in range(6):
        found += row(105.5 + 22 * i, f"右表第{i}项", f"{i}8.2", f"{i}0.3", x=310, rights=(470, 530))
    left, right = zones(found, [], [], [], [])
    assert max(c.x1 for c in left) < 300 <= min(c.x0 for c in right)


def test_three_columns_of_text_are_read_one_by_one():
    text = "本集团于本财政年度录得的收入较上年增长主要因为门店增加所致"[:16]
    found = []
    for x in (50, 230, 410):
        for i in range(8):
            found += chars(text, x, 100 + 15 * i, em=9)
    assert len(zones(found, [], [], [], [])) == 3


def test_a_full_width_table_under_two_columns_keeps_its_header():
    """两栏正文下面一张通栏的表：表头几个字全在右半边，不能当成右栏的最后几行。"""
    text = "投资活动现金流出净额主要包括资本性开支及存款"
    found = []
    for i in range(6):
        found += chars(text, 50, 100 + 15 * i) + chars(text if i < 5 else "定期存款所致。", 310, 100 + 15 * i)
    found += row(230, "", "2026年", "2025年", rights=(450, 530))
    for i in range(5):
        found += row(250 + 15 * i, f"第{i}项现金流", f"{i}3,081", f"{i}0,931", rights=(450, 530))
    parts = zones(found, [], [], [], [])
    assert "".join(c.c for c in sorted(parts[-1], key=lambda c: (c.base, c.x0))).startswith("2026年2025年")


def test_the_right_half_of_a_table_is_not_another_block_beside_the_text():
    """现金流量表附注：左边几句「……列示如下：」，右边只有日期和零星几行数，对着左边的项目名，不能切成两块。"""
    page = [
        (351, "与投资活动有关的现金"),
        (427, "收到的其他与投资活动有关的大额现金流入列示如下："),
        (439, "收回理财产品及其他投资款", "28,006,197", "16,725,000"),
        (462, "支付的其他与投资活动有关的大额现金流出列示如下："),
        (473, "购买理财产品及其他投资款", "40,675,415", "11,905,673"),
        (502, "与筹资活动有关的现金"),
        (578, "支付其他与筹资活动有关的的大额现金流出列示如下："),
        (590, "少数股东权益回购款", "-", "2,213,534"),
        (601, "库存股增加", "-", "4,026,343"),
        (613, "支付租赁负债", "1,481,667", "1,382,879")]
    for top in (380, 531):
        page += [(top, "", "截至2026年6月30日止", "截至2025年6月30日止"), (top + 12, "", "6个月期间", "6个月期间"),
                 (top + 23, "", "(未经审计)", "(未经审计)")]
    found = []
    for base, label, *values in page:
        found += chars(label, 80 if label.endswith("：") else 89, base, em=9)
        for value, right in zip(values, (405, 510), strict=False):
            found += chars(value, 0, base, em=9, right=right)
    assert len(zones(found, [], [], [], [])) == 1


def test_short_notes_beside_the_text_are_read_on_their_own():
    """正文右边贴着几块大字小注（平安年报）：「2030年中国中产阶级规模」带着年份，也是一句话，不是表的列名。"""
    text = "群体不仅拥有较高的收入水平其资产财富也呈现多元化特征包括多账户多保"
    found = []
    for i in range(13):
        found += chars(text, 42, 254 + 14.5 * i)
    notes = [(256.5, "1/3"), (273.6, "2030年中国中产阶级规模"), (285.6, "占全球中产阶级规模的比例"),
             (367.2, "16万亿元"), (384.3, "2030年健康服务业"), (396.3, "有望达到的总规模")]
    for base, note in notes:
        found += chars(note, 449, base, em=8)
    left, right = zones(found, [], [], [], [])
    assert max(c.x1 for c in left) < 449 <= min(c.x0 for c in right)


def test_columns_full_of_dates_and_percentages_are_still_two_columns():
    """正文里有的行一多半是数字：「比下降0.3个百分点至20.7%（二零二四」。"""
    found = []
    for i in range(10):
        for x in (50, 300):
            text = "比下降0.3個百分點至20.7%（二零二四財年：21.0%）" if i % 2 else SENTENCE[i:i + 22]
            found += chars(text, x, 100 + 15 * i)
    assert two_columns(found, [], [])


def test_a_bracket_that_hangs_out_of_the_column_does_not_close_the_gap():
    """行首的「往左让出半个字，字框伸进两栏中间的缝里，笔画还在栏里。左栏长短不齐，缝在哪全看右栏从哪里起头。"""
    found = []
    for i in range(10):
        base = 100 + 15 * i
        found += chars(SENTENCE[:23 - i], 50, base)
        if i % 3 == 1:
            found.append(Char("「", 295, 305, base - 9, base + 2, base, 11, 302.5, 10, False))
            found += chars(SENTENCE[i + 5:i + 26], 305, base)
        else:
            found += chars(SENTENCE[i + 5:i + 27], 300, base)
    assert len(zones(found, [], [], [], [])) == 2


FRAME = (320, 540, 90, 260)


def _beside_a_frame(inside: list) -> list:
    """左边窄窄一栏正文、右边一个框，框底下的正文是整行宽的。"""
    found = [c for i in range(10) for c in chars(SENTENCE[i:i + 24], 50, 100 + 15 * i)]
    found += [c for i in range(3) for c in chars((SENTENCE * 2)[i:i + 48], 50, 290 + 15 * i)]
    return found + inside


def _texts(found: list, **drawn) -> list[str]:
    return [line.text for line in in_zones(page_of(found, **box_lines(*FRAME), **drawn), found, [], False)]


def test_text_beside_a_framed_table_is_read_on_its_own():
    inside = [c for i in range(8) for c in row(
        110 + 18 * i, f"第{i}项指标", f"{i}8.2", f"{i}0.3", x=330, rights=(470, 530))]
    lines = _texts(_beside_a_frame(inside))
    assert lines[:10] == [SENTENCE[i:i + 24] for i in range(10)]
    assert lines[10:13] == [(SENTENCE * 2)[i:i + 48] for i in range(3)]
    assert lines[13].split() == ["第0项指标", "08.2", "00.3"]


def test_a_page_with_nothing_but_a_ruled_table_is_fine():
    """整页都是框线表，字全在表里，没有别的字要归成行。"""
    hlines, vlines = _box(3, (50, 200, 300, 400))
    found = [c for i in range(3) for text, x in zip((f"第{i}项", "20", "10"), (55, 205, 305), strict=True)
             for c in chars(text, x, 105 + 20 * i)]
    page = page_of(found, hlines=hlines, vlines=vlines)
    tables, used = grid_tables(page)
    assert len(tables) == 1 and len(used) == len(found)
    for magazine in (False, True):
        assert in_zones(page, [], tables, magazine) == in_zones(page, chars(" ", 50, 500), tables, magazine) == []


def test_a_framed_chart_is_left_out():
    """框里有一张图已经认出来去掉了的，剩下的图题、图例也不要。没认出图的，框里的字和数一个也不丢。"""
    bare = [c for i in range(8) for c in chars(f"{i},{i}50", 340 + 20 * i, 110 + 18 * i)]
    assert len(_texts(_beside_a_frame(bare))) == 21
    legend = chars("上半年對照（百萬元）", 330, 100) + chars("交易費", 330, 240) + chars("結算費", 430, 240)
    assert len(_texts(_beside_a_frame(legend))) == 15
    page = page_of(_beside_a_frame(legend), **box_lines(*FRAME))
    page.charts = [(330, 530, 110, 225)]
    assert len(in_zones(page, page.chars, [], False)) == 13


def test_columns_of_a_table_are_not_a_frame():
    """权益变动表的项目名很长、要折行，数只和最后一行对着。

    中间几列围在两条竖线里，或者数字列外面单画一圈框，都还是一张表。
    """
    names = ["設定受益計劃變動額結轉留存收益的部分", "其他綜合收益結轉留存收益的部分金額",
             "同一控制下企業合併產生的調整的金額"]
    found = []
    for i, name in enumerate(names):
        found += chars(name, 50, 110 + 45 * i) + chars("（續上行）", 50, 125 + 45 * i)
        for k, right in enumerate((400, 470, 535)):
            found += chars(f"{i + 1}{k}2,472", 0, 125 + 45 * i, right=right)
    whole = [f"（續上行）  {i}02,472  {i}12,472  {i}22,472" for i in (1, 2, 3)]
    drawn = box_lines(*FRAME)
    assert [line.text for line in in_zones(page_of(found, **drawn), found, [], False)][1::2] == whole
    # 上下两条横线一直伸到项目名那一列
    drawn["hlines"] = [(y, 45, 545) for y, _, _ in drawn["hlines"]]
    text = [c for i in range(10) for c in chars(SENTENCE[i:i + 20], 50, 100 + 15 * i)]
    beside = text + [c for i in range(8) for c in chars(f"{i},{i}50", 0, 107 + 18 * i, right=535)]
    zoned = in_zones(page_of(beside, **drawn), beside, [], False)
    assert {line.zone for line in zoned} == {0}


def test_a_table_that_runs_past_the_foot_of_the_frame_stays_whole():
    """左边一张小表比右边的框长出两行：接着读完，不从框底切成两截。"""
    found = _beside_a_frame([c for i in range(8) for c in row(
        110 + 18 * i, f"第{i}项指标", f"{i}8.2", x=330, rights=(530,))])
    found += [c for i in range(3) for c in row(248 + 13 * i, f"第{i}种合约", f"{i}37,041", rights=(290,))]
    found = [c for c in found if not (c.x1 < 300 and c.base in (220, 235))]
    page = page_of(found, **box_lines(*FRAME))
    lines = in_zones(page, found, [], False)
    assert len({line.zone for line in lines if "种合约" in line.text}) == 1


def _chart(x0: float = 320, x1: float = 540, top: float = 100, bottom: float = 250) -> tuple[list, list]:
    """Office 画的柱状图：一块底色、三根柱子、柱顶上的数、左边的刻度。返回 (字, 底色块)。"""
    found = [c for i in range(5) for c in chars(f"{i}00", 0, bottom - 20 - 25 * i, right=x0 + 25)]
    fills = [(x0, x1, top, bottom)]
    for i, height in enumerate((60, 90, 40)):
        left = x0 + 55 + 50 * i
        found += chars(f"{height}1", left + 5, bottom - 24 - height)
        fills.append((left, left + 25, bottom - 20 - height, bottom - 20))
    return found, fills


def test_a_bar_chart_goes_out_with_its_figures():
    figures, fills = _chart()
    text = [c for i in range(10) for c in chars(SENTENCE[i:i + 24], 50, 100 + 15 * i)]
    page = page_of(text + figures, hlines=[(230, 330, 530)], fills=fills)
    drop_charts(page)
    assert page.chars == text and page.charts == [fills[0]] and page.hlines == []
    assert {"601", "901", "401"} <= set(page.drawn)  # 去掉的字记着，对数的时候不算漏


def test_a_chart_with_an_axis_and_columns_goes_out_whatever_is_written_in_it():
    """刻度和一排柱子都在：柱子旁边写着「南向 580」，也还是图（香港交易所的收费图）。"""
    figures, fills = _chart()
    noted = page_of(figures + [c for i in range(3) for c in row(120 + 25 * i, "南向", "580", rights=(535,), x=352)],
                    fills=fills)
    drop_charts(noted)
    assert noted.chars == [] and noted.charts == [fills[0]]


def test_labels_of_a_chart_printed_over_an_older_one_are_counted_once_each():
    """新图压着旧图，两层的「36.7」差三点叠在一起：照文件里的先后记，不会搅成「336.67.7」，对数的时候不算漏。"""
    figures, fills = _chart()
    over = [replace(c, x0=c.x0 + 3, x1=c.x1 + 3, mid=c.mid + 3, base=c.base + 0.4) for c in figures]
    page = page_of(figures + over, fills=fills)
    drop_charts(page)
    assert page.chars == [] and Counter(page.drawn)["601"] == Counter(page.drawn)["901"] == 2


def test_shaded_tables_and_text_are_not_charts():
    """垫了底色的表：一行一个项目名，有一列数正好一个比一个多出同样多也不是刻度。有整句话的那块也不是图。"""
    rows = [c for i in range(6) for c in row(110 + 20 * i, f"第{i}项", f"{i}8.2", f"{i}0.3", rights=(420, 520), x=330)]
    shades = [(320, 540, 100, 250)] + [(320, 540, 100 + 20 * i, 112 + 20 * i) for i in range(6)]
    page = page_of(list(rows), fills=shades)
    drop_charts(page)
    assert page.chars == rows and page.charts == []
    # 格子的底色高高低低、底边对齐，也像一排柱子；名字比同一行的数高出两点。底色垫满整页的也一样
    cells = [c for i in range(6) for c in chars(f"第{i}项投资", 330, 118 + 20 * i)
             + chars(f"{i}8.2", 0, 120 + 20 * i, right=450) + chars("-", 0, 120 + 20 * i, right=520)]
    shades = [(x0, x1, 120 + 20 * i - tall, 122 + 20 * i)
              for i in range(6) for x0, x1, tall in ((400, 460, 8), (465, 525, 12))]
    for plate in ((320, 540, 100, 250), (-5, 600, -5, 850)):
        page = page_of(list(cells), fills=[plate, *shades])
        drop_charts(page)
        assert page.chars == cells
    whole = page_of(_chart()[0], fills=[(-5, 600, -5, 850), *_chart()[1][1:]])
    drop_charts(whole)
    assert whole.charts == []
    figures, fills = _chart()
    for sentence in (SENTENCE[:18] + "，其他", "From 2016 to 2025, annual spending grew"):
        noted = page_of(figures + chars(sentence, 325, 105, em=5), fills=fills)
        drop_charts(noted)
        assert noted.charts == []


# ---- 底色分格的表、正文旁边放大的数 ------------------------------------------------------------


def _matrix(edges=(50, 100, 180, 480), rows: int = 5) -> tuple[list, list]:
    """创新产品矩阵：一根线也没有，隔一行垫一条底色，一格一块；头一列的「肿瘤」管着后面四行。返回 (字, 底色块)。"""
    top, tall = 100, 30
    heads = zip(("领域", "产品名称", "简介"), edges, strict=False)
    found = [c for text, x in heads for c in chars(text, x + 5, top + 18)]
    fills = [(a, b, top, top + tall) for a, b in pairwise(edges)]
    for i in range(1, rows):
        y = top + tall * i
        found += chars(f"{i}、示例单抗", edges[1] + 5, y + 18)
        found += chars(SENTENCE[i:i + 28], edges[2] + 5, y + 12) + chars(SENTENCE[:4 + i] + "。", edges[2] + 5, y + 25)
        if i % 2 == 0:
            fills += [(a, b, y, y + tall) for a, b in pairwise(edges[1:])]
    found += chars("肿瘤", edges[0] + 5, top + tall * 3)
    fills.append((edges[0], edges[1], top + tall, top + tall * rows))
    return found, fills


def test_a_table_drawn_only_with_colour_reads_one_row_per_item():
    """格子里是折成两行的话，按空隙分列会把药名和简介搅在一起：照底色块的边分格，没垫底色的行在两条中间。"""
    found, fills = _matrix(rows=6)
    tables, used = grid_tables(page_of(found, fills=fills))
    assert len(tables) == 1 and len(used) == len(found)
    assert tables[0].rows[0] == ["领域", "产品名称", "简介"]
    assert tables[0].rows[1:4] == [
        ["肿瘤", f"{i}、示例单抗", SENTENCE[i:i + 28] + SENTENCE[:4 + i] + "。"] for i in (1, 2, 3)]


def test_the_plain_rows_above_and_below_the_bands_belong_to_the_table():
    """隔一行垫一条底色的，头一行、末一行常常正好没垫：也是这张表的。表上面的标题、隔开了的注不是。"""
    pairs = [("公司名称", "示例股份有限公司"), ("英文名称", "Example Holdings Limited"), ("法定代表人", "王小明"),
             ("注册地址", "示例市示例区示例路一号"), ("网址", "example.com"), ("办公地址", "示例市示例区示例路二号"),
             ("董事会秘书", "李四")]
    found = [c for i, pair in enumerate(pairs) for text, x in zip(pair, (55, 200), strict=True)
             for c in chars(text, x, 118 + 20 * i)]
    fills = [(a, b, 104 + 20 * i, 124 + 20 * i) for i in (1, 3, 5) for a, b in pairwise((50, 190, 480))]
    around = chars("公司基本信息", 50, 98) + chars("注：本公司网站所载资料不是本报告的一部分。", 50, 268)
    tables, used = grid_tables(page_of(found + around, fills=fills))
    assert [table.rows for table in tables] == [[list(pair) for pair in pairs]] and len(used) == len(found)


@pytest.mark.parametrize("below", [14, 34])
def test_shading_under_the_heads_alone_is_not_the_whole_table(below):
    """底色只垫了三行列名，底下接着一行行的数（安踏的报表）：列名和数是一张表，按对齐分列读。列名和数之间空着一行的也是。"""
    heads = [c for i, texts in enumerate((("2026年", "2025年"), ("人民币百万元", "人民币百万元"), ("", "（经审核）")))
             for c in row(118 + 20 * i, "附注" if i == 1 else "", *texts, rights=(320, 440))]
    figures = [c for i, name in enumerate(("物业、厂房及设备", "使用权资产", "在建工程", "无形资产"))
               for c in row(164 + below + 15 * i, name, f"{i + 5},640", f"{i + 5},366", rights=(320, 440))]
    fills = [(a, b, 104 + 20 * i, 124 + 20 * i) for i in range(3) for a, b in pairwise((50, 240, 330, 450))]
    assert grid_tables(page_of(heads + figures, fills=fills)) == ([], set())


def test_shading_that_covers_part_of_a_table_or_rows_of_figures_is_left_alone():
    """底色只垫了头两列、右边还有数的（中兴的证券投资表），格子里多半是数的，都按对齐分列读；有线的照线读。"""
    found, fills = _matrix(rows=6)
    beside = [c for i in range(1, 6) for c in chars("1,234.5", 0, 118 + 30 * i, right=560)]
    assert grid_tables(page_of(found + beside, fills=fills)) == ([], set())
    figures = [c for i in range(6)
               for c in row(118 + 30 * i, "", f"{i}8.2", f"{i}0.3", f"{i}7.1", rights=(90, 170, 470))]
    assert grid_tables(page_of(figures, fills=fills)) == ([], set())
    for lines in ({"hlines": [(115, 50, 480)]}, {"vlines": [(180, 100, 280)]}):
        assert grid_tables(page_of(found, fills=fills, **lines)) == ([], set())


def test_lines_drawn_along_the_edges_of_the_colour_blocks_change_nothing():
    """安踏的「主要风险」：底色块的边上又描了一遍横线，左右两边也描了竖线。还是一格一块。"""
    found, fills = _matrix(rows=6)
    plain, _ = grid_tables(page_of(found, fills=fills))
    edges = {"hlines": [(100 + 30 * i, 50, 480) for i in range(6)], "vlines": [(50, 100, 280), (480, 100, 280)]}
    tables, _ = grid_tables(page_of(found, fills=fills, **edges))
    assert [table.rows for table in tables] == [table.rows for table in plain] and len(plain) == 1


def test_an_enlarged_figure_beside_the_text_does_not_cut_a_sentence():
    """正文右边放大了印的「17,272.94亿元」和它底下的小字，跟正文排在同样高的几行上：放在它挨着的那一段前面。"""
    texts = [SENTENCE[:26], SENTENCE[4:30], SENTENCE[2:28], SENTENCE[:7] + "。"]
    body = [c for i, text in enumerate(texts) for c in chars(text, 50, 130 + 15 * i)]
    above = chars(SENTENCE[:9] + "。", 50, 80) + chars("二、零售业务", 50, 105, em=13, bold=True)
    big = chars("17,272.94亿元", 340, 138, em=20) + chars("个人贷款余额", 340, 162)
    page = page_of(above + body + big)
    lines = in_zones(page, page.chars, [], False)
    blocks = page_blocks(page, [], lines, EM, 2.1, False)
    assert [block.text for block in blocks] == [
        SENTENCE[:9] + "。", "二、零售业务", "17,272.94亿元 个人贷款余额", "".join(texts)]
    assert [block.kind for block in blocks] == ["p", "h", "p", "p"]  # 字再大也不是标题
    # 那一段在一页的开头，后面还有别的：可能接着上一页没说完的话，放在它后面
    more = [c for i, text in enumerate(texts) for c in chars(text, 50, 210 + 15 * i)]
    page = page_of(body + big + more)
    assert _page_texts(page, in_zones(page, page.chars, [], False))[1] == "17,272.94亿元 个人贷款余额"


def test_enlarged_figures_keep_the_names_printed_over_and_under_them():
    """安踏的「股东应占溢利」印在大号数上面，底下是去年的数；右边并排「▲12.9%」，没有一个字，底下才写「同比变化」。
    分栏的版面里也不能把它当成图上的刻度丢掉。"""
    texts = [SENTENCE[:26], SENTENCE[4:30], SENTENCE[2:28], SENTENCE[3:29], SENTENCE[:7] + "。"]
    body = [c for i, text in enumerate(texts) for c in chars(text, 50, 120 + 15 * i)]
    above = chars(SENTENCE[:9] + "。", 50, 60)
    first = chars("股东应占溢利", 340, 122) + chars("79.4亿元", 340, 148, em=20)
    first += chars("（2025年上半年：", 340, 162) + chars("70.3亿元）", 340, 176)
    second = chars("12.9", 450, 148, em=20) + chars("个百分点", 492, 148) + chars("同比变化", 450, 162)
    page = page_of(above + body + first + second)
    blocks = page_blocks(page, [], in_zones(page, page.chars, [], True), EM, 2.1, True)
    assert [block.text for block in blocks] == [
        SENTENCE[:9] + "。", "股东应占溢利 79.4亿元 （2025年上半年：70.3亿元）", "12.9个百分点 同比变化",
        "".join(texts)]


def test_small_print_a_line_above_an_enlarged_figure_is_not_its_name():
    """顺丰的奖项：「6th」左上方印着「连续6年上榜」，矮了一行，说的是另一项；和它在一行的才算名字。"""
    body = [c for i in range(4) for c in chars(SENTENCE[i:i + 26], 50, 120 + 15 * i)]
    ranks = chars("377", 340, 148, em=20) + chars("品牌五百强", 340, 162) + chars("6", 460, 148, em=20)
    ranks += chars("物流品牌", 460, 162) + chars("连续上榜", 402, 137)
    page = page_of(body + ranks)
    in_zones(page, page.chars, [], False)
    assert len(page.aside) == 2


def test_figures_that_only_look_enlarged_stay_where_they_are():
    """旁边没有正文的（一排大数）、底下没有小字的，照原来的位置读。底下是「2025」的是柱状图的标注，
    左边写着名字的（「自产鞋类 21.3% 11.1%」）是一张小表里的一行。
    「2026年」里只有「年」报的字号大、数字不大的，是字库的毛病（李宁、顺丰的表）。"""
    body = [c for i in range(3) for c in chars(SENTENCE[i:i + 26], 50, 130 + 15 * i)]
    number, label = chars("17,272.94亿元", 340, 138, em=20), chars("个人贷款余额", 340, 162)
    odd = chars("2026", 340, 138) + [replace(c, em=25) for c in chars("年", 360, 138)]
    small = chars("自产鞋类", 340, 134) + [c for x, words in ((400, "21.3%"), (480, "11.1%")) for c in
                                       chars(words, x, 138, em=20) + chars("（上半年）", x, 162)]  # 安踏的供应链小表
    for found in (number + label, body + number, body + number + chars("2025", 340, 162), body + odd + label,
                  body + small):
        page = page_of(list(found))
        in_zones(page, page.chars, [], False)
        assert page.aside == {}


def _page_texts(page: Page, lines: list) -> list[str]:
    return [block.text for block in page_blocks(page, [], lines, EM, 2.1, False)]


# ---- 从文件走一遍 ----------------------------------------------------------------------------


def _pdf(pages: list[list[tuple[str, float, float]]], draw=None, clip=None,
         lay=lambda text, x, top: (1, 0, 0, 1, x, 842 - top)) -> bytes:
    """lay 给出一截字怎么摆：PDF 的变换矩阵。"""
    document = pdfium.PdfDocument.new()
    for texts in pages:
        page = document.new_page(595, 842)
        if draw is not None:
            draw(page.raw)
        for text, x, top in texts:
            obj = raw.FPDFPageObj_NewTextObj(document.raw, b"Helvetica", 10.0)
            encoded = (text + "\x00").encode("utf-16-le")
            buffer = (raw.FPDF_WCHAR * (len(encoded) // 2)).from_buffer_copy(encoded)
            raw.FPDFText_SetText(obj, buffer)
            raw.FPDFPageObj_Transform(obj, *lay(text, x, top))
            raw.FPDFPage_InsertObject(page.raw, obj)
        page.gen_content()
        if clip is not None:
            left, right, top, bottom = clip
            raw.FPDFPage_InsertClipPath(page.raw, raw.FPDF_CreateClipPath(left, 842 - bottom, right, 842 - top))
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


def test_a_number_without_a_look_is_not_a_code():
    """安踏 2022 年业绩公告里有一个光秃秃的数，认不出印成什么样子，以前整份停在这里。"""
    name = Block("p", 1, "香港联交所", span=(50.0, 120.0), base=100.0)
    assert not under_its_name(name, Block("p", 1, "2020", span=(50.0, 80.0), base=112.0))


@pytest.mark.parametrize("printed, said", [
    ("11 303 , (4) — — — 11 299 ,", "11,303 (4) — — — 11,299"),
    ("（每股普通股0 48 . 美元） (202)", "（每股普通股0.48 美元） (202)"),
    ("1 234 567 , , $ 4 695 ,", "1,234,567 $ 4,695"),
    ("2026 2025, 449 268 (21)", "2026 2025, 449 268 (21)"),
])
def test_marks_printed_after_sideways_figures_go_back_in(printed, said):
    """百胜中国的权益表横着印，pypdfium2 把逗号和小数点排到数的后面。"""
    assert set_right(printed) == said


def test_figures_are_counted_against_the_original():
    """转完拿原件对一遍数：原件上有、没转出来的，和转出来了、原件上没有的，各有几个。"""
    pages = [[("Stock code 300059", 50, 40), (f"Note {number}", 50, 80), ("2026", 300, 100), ("2025", 400, 100),
              ("Revenue", 50, 120), (f"{number}4,321", 293, 120), (f"{number}1,234", 393, 120),
              ("Cost of sales", 50, 140), (f"{number}2,100", 293, 140), (f"{number}1,000", 393, 140)]
             for number in range(1, 7)]
    source = _pdf(pages)
    filing = convert(source)
    assert tally(source, filing) == (24, 0, 0, 0)  # 页眉上的股票代码每页都有，去掉了不算漏
    row = next(block.table for block in filing.blocks if block.kind == "t").rows[-1]
    row[1:] = ["", row[2] + "7"]
    assert tally(source, filing) == (24, 1, 1, 0)


def test_figures_on_a_chart_are_not_counted_as_lost():
    """周大福的中期报告一页两三张图，刻度和柱顶上的数有四百个，占整份的一成半，算成漏的话整份不收。"""
    ticks = [("5,000", 300, 300), ("6,000", 300, 330), ("6,000", 400, 330)]
    source = _pdf([[("Revenue", 50, 60), ("4,321", 298, 60), *ticks]])
    kept = [Block("p", 1, "Revenue 4,321")]
    assert tally(source, Filing(1, kept)) == (4, 3, 0, 0)
    # 记着是图上的才不算漏，一处只抵一次
    assert tally(source, Filing(1, kept, drawn={1: ["5,000", "6,000"]})) == (4, 1, 0, 2)
    assert tally(source, Filing(1, kept, drawn={2: ["5,000", "6,000"]})) == (4, 3, 0, 0)
    # 图上的数正文里也写着，照样算转出来了
    assert tally(source, Filing(1, [*kept, Block("p", 1, "5,000 6,000")], drawn={1: ["5,000"]})) == (4, 0, 0, 0)


def test_what_is_kept_from_a_page_that_is_all_picture_is_checked_too():
    """整页是图的那一页，图上的数不收也不算漏；收下的「约13,000家」照样拿原件对。"""
    source = _pdf([[("Stores 13,000", 50, 60), ("1,240", 300, 300), ("980.5", 400, 330)]])
    assert tally(source, Filing(1, [Block("p", 1, "Stores 13,000")], figure_pages=[1])) == (0, 0, 0, 0)
    assert tally(source, Filing(1, [Block("p", 1, "Stores 13,500")], figure_pages=[1])) == (0, 0, 1, 0)


def test_a_figure_folded_inside_its_cell_is_found_in_the_original():
    source = _pdf([[("Inventories", 50, 100), ("5,472,", 300, 100), ("839", 300, 112)]])
    assert tally(source, Filing(1, [Block("p", 1, "Inventories 5,472,839")])) == (1, 0, 0, 0)
    assert tally(source, Filing(1, [Block("p", 1, "Inventories")])) == (1, 1, 0, 0)


def test_a_figure_cut_in_two_by_a_page_break_is_found_on_both_pages():
    """转的时候把两半接上了。两半不在相邻的两页上，或者这一段没有跨页的，还是算对不上。"""
    source = _pdf([[("Inventories", 50, 700), ("16,608,85", 300, 700)], [("6,283.14", 300, 60)], [("Total", 50, 60)]])
    whole = "Inventories 16,608,856,283.14"
    assert tally(source, Filing(3, [Block("p", 1, whole, last_page=2)])) == (2, 0, 0, 0)
    assert tally(source, Filing(3, [Block("p", 1, whole)])).wrong == 1
    assert tally(source, Filing(3, [Block("p", 1, whole.replace("14", "15"), last_page=2)])).wrong == 1


def test_the_last_cent_alone_on_the_next_page_is_not_a_wrong_figure():
    """窄格子里「38,993,987.8」和「7」分在两页上：接起来是角分的末一位。整数后面多出来的一位不放过。"""
    source = _pdf([[("38,993,987.8", 300, 60), ("1,234", 100, 60)], [("7", 300, 700)]])
    assert tally(source, Filing(2, [Block("p", 1, "38,993,987.87 1,234", last_page=2)])).wrong == 0
    assert tally(source, Filing(2, [Block("p", 1, "38,993,987.8 1,2347", last_page=2)])).wrong == 1


def test_a_figure_with_a_footnote_mark_is_found_in_the_original():
    """「263.5⁴」在原件的字里是「263.54」。"""
    source = _pdf([[("Daily turnover", 50, 100), ("263.54", 300, 100)]])
    assert tally(source, Filing(1, [Block("p", 1, "Daily turnover 263.5⁴")])) == (1, 0, 0, 0)
    assert tally(source, Filing(1, [Block("p", 1, "Daily turnover 263.5")])) == (1, 1, 0, 0)


@pytest.mark.parametrize("sideways", [
    lambda x, top: (0, 1, -1, 0, top, x), lambda x, top: (0, -1, 1, 0, 595 - top, 842 - x)], ids=["往上读", "往下读"])
def test_a_table_printed_sideways_is_turned_the_right_way(sideways):
    """侧着放的整页大表转正了再读，转反了「17,131」会读成「131,71」。页眉还是正着印的，不要。"""
    def lay(text, x, top):
        return (1, 0, 0, 1, x, 842 - top) if text == "Annual report" else sideways(x, top)

    filing = convert(_pdf([[
        ("Annual report", 50, 30), ("Construction in progress", 100, 100), ("2026", 400, 150), ("2025", 600, 150),
        ("Industrial parks", 100, 170), ("17,131", 390, 170), ("262,380", 584, 170),
        ("Transit centres", 100, 190), ("5,396", 395, 190), ("4,158", 595, 190)]], lay=lay))
    assert [block.text for block in filing.blocks if block.kind != "t"] == ["Construction in progress"]
    table, = (block.table for block in filing.blocks if block.kind == "t")
    assert table.rows == [["", "2026", "2025"], ["Industrial parks", "17,131", "262,380"],
                          ["Transit centres", "5,396", "4,158"]]


def test_an_empty_piece_of_text_is_not_a_second_printing():
    """同一处印两遍的是粗体。腾讯的权益变动表里到处是看不见字的文字对象，以前也当成又印了一遍，整行都粗了。"""
    document = pdfium.PdfDocument.new()

    def piece(text: str):
        obj = raw.FPDFPageObj_NewTextObj(document.raw, b"Helvetica", 10.0)
        encoded = (text + "\x00").encode("utf-16-le")
        raw.FPDFText_SetText(obj, (raw.FPDF_WCHAR * (len(encoded) // 2)).from_buffer_copy(encoded))
        raw.FPDFPageObj_Transform(obj, 1, 0, 0, 1, 50, 700)
        return obj

    first = piece("Total")
    drawn = {address(first): chars("Total", 50, 100)}
    assert printed_twice([first, piece(" ")], drawn) == []
    assert printed_twice([first, piece("Total")], drawn) == drawn[address(first)]


def _fill(page, *corners: tuple[float, float], grey: int = 0) -> None:
    """在页上画一个实心的多边形，角给（左, 上）。grey：0 是黑，255 是白。"""
    (x, top), *others = corners
    path = raw.FPDFPageObj_CreateNewPath(x, 842 - top)
    for x, top in others:
        raw.FPDFPath_LineTo(path, x, 842 - top)
    raw.FPDFPath_Close(path)
    raw.FPDFPath_SetDrawMode(path, raw.FPDF_FILLMODE_WINDING, 0)
    raw.FPDFPageObj_SetFillColor(path, grey, grey, grey, 255)
    raw.FPDFPage_InsertObject(page, path)


def test_a_triangle_drawn_beside_a_figure_is_read_as_up_or_down():
    """涨跌只画了一个小三角，字里没有正负号：漏掉就看不出是涨是跌。别处的三角（列表的点）不管。"""
    def draw(page):
        _fill(page, (290, 121), (296, 121), (293, 115))  # 尖朝上
        _fill(page, (290, 135), (296, 135), (293, 141))  # 尖朝下
        _fill(page, (40, 121), (46, 121), (43, 115))     # 左边是字，不是数

    filing = convert(_pdf([
        [("Change", 300, 100), ("Revenue", 50, 120), ("13.3%", 300, 120), ("Profit", 50, 140), ("12.9%", 300, 140),
         ("Margin", 50, 160), ("0.4%", 300, 160)]], draw))
    table, = (block.table for block in filing.blocks if block.kind == "t")
    assert table.rows[-3:] == [["Revenue", "▲13.3%"], ["Profit", "▼12.9%"], ["Margin", "0.4%"]]


def test_lines_are_cut_to_what_shows_on_paper():
    """柱状图伸出图框的边是裁掉的，纸上看不见，不能拿去围成表格。"""
    def draw(page):
        _fill(page, (100, 100), (400, 100), (400, 100.5), (100, 100.5))
        _fill(page, (100, 300), (400, 300), (400, 300.5), (100, 300.5))

    with pdfium.PdfDocument(_pdf([[("Revenue", 160, 120)]], draw, clip=(150, 300, 50, 200))) as document:
        page = read_page(document, 0)
    assert [tuple(round(v) for v in line) for line in page.hlines] == [(100, 150, 300)]


def test_a_white_rule_is_only_seen_on_a_shaded_ground():
    """表格没有框的那几边也照样画，用的是白色：白纸上看不见，不能和旁边的黑线连成一道。底纹上的白线看得见。"""
    def bar(page, left, right, top, bottom, grey):
        _fill(page, (left, top), (right, top), (right, bottom), (left, bottom), grey=grey)

    def draw(page):
        bar(page, 100, 200, 100, 100.5, 255)
        bar(page, 200, 300, 100, 100.5, 255)
        bar(page, 200, 300, 100, 100.5, 0)  # 先画白的，再在原处画黑的
        bar(page, 100, 300, 200, 240, 210)
        bar(page, 100, 300, 220, 220.5, 255)

    with pdfium.PdfDocument(_pdf([[("Revenue", 160, 120)]], draw)) as document:
        page = read_page(document, 0)
    assert (100, 200, 300) in [tuple(round(v) for v in line) for line in page.rules]
    assert (220, 100, 300) in [tuple(round(v) for v in line) for line in page.rules]
    assert (100, 100, 300) in [tuple(round(v) for v in line) for line in page.hlines]


def test_a_white_box_on_white_paper_is_not_a_tinted_ground():
    """Word 排的表一格一格填白，纸上看不见。底色上的白方块看得见；高的是画册上描了花边的，也看得见。"""
    def box(page, left, right, top, bottom, grey):
        _fill(page, (left, top), (right, top), (right, bottom), (left, bottom), grey=grey)

    def draw(page):
        box(page, 60, 160, 100, 140, 255)
        box(page, 60, 300, 200, 300, 210)
        box(page, 80, 200, 220, 280, 255)
        box(page, 60, 160, 400, 480, 255)

    with pdfium.PdfDocument(_pdf([[("Revenue", 70, 120)]], draw)) as document:
        page = read_page(document, 0)
    assert [tuple(round(v) for v in one) for one in page.unseen] == [(60, 160, 100, 140)] and len(page.fills) == 4


# ---- 没有人逐份看过的公司里冒出来的版面 ------------------------------------------------------


def test_an_explanation_beside_the_figures_is_a_column_of_its_own():
    """最右边写着变动的原因，折到第二行：原因自成一列，折下来的半句接回上一行，表不断。"""
    rights = (240, 300, 350)
    found = (row(100, "项目", "2025年", "2024年", "变动%", rights=rights) + chars("主要原因", 362, 100)
             + row(120, "应收账款", "30,002", "68,698", "(56.3)", rights=rights) + chars("客户回款加快", 362, 120)
             + chars("所致", 362, 134)
             + row(150, "存货", "9,308", "6,811", "36.7", rights=rights) + chars("备货增加", 362, 150)
             + row(166, "借款", "4,155", "1,528", "171.9", rights=rights) + chars("新增贷款", 362, 166))
    table = table_of(found, right=440)
    assert table.rows[1:] == [["应收账款", "30,002", "68,698", "(56.3)", "客户回款加快所致"],
                              ["存货", "9,308", "6,811", "36.7", "备货增加"],
                              ["借款", "4,155", "1,528", "171.9", "新增贷款"]]


def test_an_explanation_centred_on_its_row_is_read_as_one_cell():
    """说明折成两行，数竖着居中：上半句印在数的上面，下半句在下面，隔不到一行。项目名折了行的也一样。"""
    rights = (240, 300, 350)
    found = (row(100, "项目", "2025年", "2024年", "变动%", rights=rights) + chars("情况说明", 362, 100)
             + row(120, "经营现金流", "75,429", "48,860", "54.4", rights=rights) + chars("毛利增加所致", 362, 120)
             + chars("主要是取得子公司支付的", 362, 134)
             + row(139, "投资现金流", "(47,392)", "(32,238)", "47.0", rights=rights)
             + chars("现金增加所致", 362, 144)
             + chars("一年内到期的", 50, 158) + chars("主要是到期的长期应收", 362, 158)
             + row(163, "", "140,656", "282,452", "(50.2)", rights=rights)
             + chars("非流动资产", 50, 168) + chars("款减少所致", 362, 168))
    table = table_of(found, right=480)
    assert table.rows[1:] == [["经营现金流", "75,429", "48,860", "54.4", "毛利增加所致"],
                              ["投资现金流", "(47,392)", "(32,238)", "47.0", "主要是取得子公司支付的现金增加所致"],
                              ["一年内到期的非流动资产", "140,656", "282,452", "(50.2)",
                               "主要是到期的长期应收款减少所致"]]


def test_a_change_in_points_folded_in_a_narrow_column_stays_in_its_row():
    """「下降0.01个」「百分点」折成两行，印在同一行的上半截、下半截：不当成下一行的列名。"""
    found = (row(100, "项目", "2025年", "2024年", "变动", rights=(240, 300, 370))
             + chars("下降0.01个", 0, 116, right=370) + row(121, "不良贷款率", "1.05%", "1.06%", rights=(240, 300))
             + chars("百分点", 0, 126, right=370)
             + row(142, "贷款总额", "3,390", "3,374", "0.5%", rights=(240, 300, 370)))
    table = table_of(found)
    assert table.rows == [["项目", "2025年", "2024年", "变动"], ["不良贷款率", "1.05%", "1.06%", "下降0.01个百分点"],
                          ["贷款总额", "3,390", "3,374", "0.5%"]]


def test_the_years_over_repeated_groups_leave_the_last_group_to_its_own_name():
    """「2025年 | 2024年 | 价值变动」底下两组「价值 利润率 保费」，再加「固定汇率 实质汇率」：年份没居中也管一整组。"""
    rights = (170, 220, 270, 330, 380, 430, 490, 550)
    names = ("价值", "利润率", "保费")
    found = (chars("2025年", 185, 100) + chars("2024年", 345, 100) + chars("价值变动", 465, 100)
             + row(114, "", *names, *names, "固定汇率", "实质汇率", rights=rights)
             + row(130, "甲地", "1,240", "57.6%", "2,152", "1,217", "56.1%", "2,169", "2%", "2%", rights=rights)
             + row(145, "乙地", "2,256", "68.5%", "3,293", "1,764", "65.5%", "2,696", "28%", "28%", rights=rights))
    assert table_of(found, right=550).rows[0][1:] == [
        *[f"2025年 {name}" for name in names], *[f"2024年 {name}" for name in names],
        "价值变动 固定汇率", "价值变动 实质汇率"]


def test_a_small_table_with_a_note_column_takes_its_years_from_the_statement_above():
    """「每股盈利 | 11 | 1.22 | 0.82」比上面的利润表多出附注一列，表头只印了「人民币元」。"""
    found = (row(100, "", "2025年", "2024年") + row(116, "本公司拥有人", "4,908,343", "3,356,081")
             + row(131, "非控股权益", "824,884", "589,290")
             + row(160, "", "人民币元", "人民币元")
             + row(176, "每股盈利", "11", "1.22", "0.82", rights=(200, 300, 400)))
    _above, below = tables_in(spaced_tables(to_lines(found), 50, 400, []))
    assert below.rows == [["", "", "2025年 人民币元", "2024年 人民币元"], ["每股盈利", "11", "1.22", "0.82"]]


def test_a_small_table_in_cents_takes_its_years_and_hands_them_on():
    """「港仙」「千港元」也是单位：每股盈利、收益分析两截都照利润表写明是哪一年。"""
    found = (row(100, "", "2025年", "2024年") + row(116, "收益", "49,242", "43,432")
             + row(131, "税项支出", "(208)", "(151)")
             + row(160, "", "港仙", "港仙") + row(176, "每股盈利", "244.0", "200.3")
             + row(205, "", "千港元", "千港元") + row(221, "佣金及奖励", "9,489", "7,319"))
    _above, share, split = tables_in(spaced_tables(to_lines(found), 50, 400, []))
    assert share.rows[0] == ["", "2025年 港仙", "2024年 港仙"]
    assert split.rows[0] == ["", "2025年 千港元", "2024年 千港元"]


@pytest.mark.parametrize("between, names", [
    ("", ["", "九个月 2026年9月30日 美元", "九个月 2025年9月30日 美元"]),
    ("– 其中：", ["", "九个月 2026年9月30日 美元", "九个月 2025年9月30日 美元"]),
    ("以下数字已扣除一次性项目。", ["", "美元", "美元"]),
])
def test_the_lower_half_of_a_ruled_statement_takes_the_period_too(between, names):
    """上半张折了行、照横线读，下半张「每股盈利」靠对齐读，只重印了单位：也要写明是哪一期。中间最多隔一行「其中：」。"""
    above = Table([["", "九个月 2026年9月30日 百万美元", "九个月 2025年9月30日 百万美元"],
                   ["净利息收益", "27,540", "25,598"]],
                  100, 180, 1, 1, (44, 250, 350), True, 1, 44, 400, rights=(302, 402))
    found = (chars(between, 50, 195) + row(212, "", "美元", "美元") + row(228, "每股盈利", "1.27", "0.93")
             + row(244, "每股股息", "0.65", "0.56"))
    *_, below = [b.table for b in zone_blocks(page_of(found), [above], to_lines(found), EM, 16) if b.table]
    assert below.rows[0] == names


def test_the_lower_half_without_any_names_takes_those_of_the_ruled_half():
    above = Table([["", "2026年", "2025年"], ["净利息收益", "34,552", "32,362"]],
                  100, 180, 1, 1, (44, 250, 350), True, 1, 44, 400, rights=(302, 402))
    found = (chars("– 其中：", 50, 195) + row(212, "海外银行", "16,991", "15,966")
             + row(228, "本地银行", "4,073", "3,780"))
    *_, below = [b.table for b in zone_blocks(page_of(found), [above], to_lines(found), EM, 16) if b.table]
    assert below.rows == [["", "2026年", "2025年"], ["海外银行", "16,991", "15,966"], ["本地银行", "4,073", "3,780"]]


def test_a_last_column_in_points_still_lines_up_with_the_statement_above():
    """利润率那几行的最后一列写着「0.8个百分点」，比上面的数伸得远：还是同一张表的那几列，接在它后面。"""
    rights = (200, 260, 320, 380)
    found = (row(100, "", "2026年", "2025年", "2024年", "变动", rights=rights)
             + row(116, "收入", "3,412", "3,216", "9,871", "6%", rights=rights)
             + row(131, "利润", "451", "400", "1,246", "13%", rights=rights)
             + row(200, "经营利润率", "13.2%", "12.4%", "12.6%", "0.8个百分点", rights=(200, 260, 320, 420)))
    table, = tables_in(spaced_tables(to_lines(found), 50, 420, []))
    assert table.rows[0] == ["", "2026年", "2025年", "2024年", "变动"]
    assert table.rows[-1] == ["经营利润率", "13.2%", "12.4%", "12.6%", "0.8个百分点"]


def test_units_printed_in_one_run_do_not_cut_the_years_off():
    """「附注人民币千元人民币千元」挨得紧，连成一截，从数字列左边很远的地方印起：还是表头，上面的年份不丢。"""
    found = (row(100, "", "2026年", "2025年", rights=(320, 380)) + chars("附注", 240, 114)
             + row(114, "", "人民币千元", "人民币千元", rights=(320, 380))
             + chars("期内应占溢利归因于：", 50, 142) + row(158, "本公司拥有人", "813", "266", rights=(320, 380))
             + row(174, "非控股权益", "96", "45", rights=(320, 380)))
    assert table_of(found, right=380).rows[0] == ["附注", "2026年 人民币千元", "2025年 人民币千元"]


def test_dates_printed_in_one_run_do_not_cut_the_years_off():
    """「十二月三十一日」连着印四遍，比头一行的几个小数宽得多。"""
    rights = (200, 274, 348, 422)
    found = (row(100, "", "2025年", "2024年", "2025年", "2024年", rights=rights)
             + row(114, "", *["十二月三十一日"] * 4, rights=rights)
             + row(142, "远期合约", "27", "202", "287", "549", rights=rights)
             + row(158, "总计", "607", "320", "264", "322", rights=rights))
    assert table_of(found, right=422).rows[0] == [
        "", *(f"{year}年 十二月三十一日" for year in (2025, 2024, 2025, 2024))]


@pytest.mark.parametrize("label", [
    ("普通股（每股面值0.01美元；", "已授权1,000百万股股份；", "已发行的339百万股、355百万股股份；",
     "发行在外的339百万股）"),
    ("每股面值0.01美元的普通股；", "已授权发行的1,000百万股股份；", "分别于2026年以及2025年",
     "发行在外的339百万股股份"),
])
def test_the_share_capital_row_folded_over_semicolons_does_not_end_the_table(label):
    """股本那一行的说明折成几行，中间有分号：后面的库存股份、股东权益还在同一张表里，写得明是哪一年。"""
    *folded, last = label
    found = (row(100, "", "2026年", "2025年") + row(116, "负债总额", "4,312", "4,415")
             + row(131, "少数股东权益", "38", "41"))
    for i, text in enumerate(folded):
        found += chars(text, 50, 146 + 13 * i)
    found += row(146 + 13 * len(folded), last, "3", "4") + row(201, "库存股份", "(14)", "(28)") + row(
        216, "股东权益总额", "5,630", "5,728")
    table = table_of(found)
    assert table.rows[0] == ["", "2026年", "2025年"]
    assert [r[1:] for r in table.rows[-3:]] == [["3", "4"], ["(14)", "(28)"], ["5,630", "5,728"]]


def test_a_sentence_ending_in_a_semicolon_below_a_table_stays_outside():
    found = (row(100, "", "2026年", "2025年") + row(116, "负债总额", "4,312", "4,415")
             + row(131, "少数股东权益", "38", "41") + chars("以上各项都不含本年已经售出的几块业务；", 50, 146)
             + chars("下文另有说明", 50, 159) + chars("见下表", 50, 172)
             + row(190, "甲类", "13", "7", "22", rights=(180, 240, 330)))
    table, *_ = tables_in(spaced_tables(to_lines(found), 50, 400, []))
    assert table.rows[-1] == ["少数股东权益", "38", "41"]


def test_names_packed_into_one_run_are_still_the_header():
    """「库存量 生产量比上年增减（%）…」几个长列名挨得紧，连成一截；最左边两列「主要产品 | 单位」离数字又远。"""
    rights = (230, 280, 385, 490)
    found = (row(100, "主要产品", "产量", "销量", "产量比上年增减（%）", "销量比上年增减（%）", rights=rights)
             + chars("单位", 110, 100)
             + row(116, "矿山甲", "82,743", "83,161", "21.19", "22.68", rights=rights) + chars("千克", 110, 116)
             + row(131, "矿山乙", "878,180", "884,943", "4.85", "7.35", rights=rights) + chars("吨", 110, 131))
    assert table_of(found, right=490).rows[0][-4:] == ["产量", "销量", "产量比上年增减（%）", "销量比上年增减（%）"]


def test_years_packed_into_one_run_beside_the_unit_are_the_header():
    """「上市日期 | 港币分 | 2021年2022年2023年」：左边一栏别的字，几个年份连成一截。"""
    rights = (290, 325, 360)
    found = (chars("上市日期", 50, 100) + chars("港币分", 150, 100) + chars("2023年2024年2025年", 0, 100, right=360)
             + chars("普通中期", 150, 122) + row(122, "", "60", "62", "82", rights=rights)
             + chars("普通末期", 150, 138) + row(138, "", "68", "72", "115", rights=rights))
    assert table_of(found, right=360).rows[0][1:] == ["2023年", "2024年", "2025年"]


def test_a_slash_is_an_empty_cell_not_a_word():
    """「冶炼产品 | 元/吨 | 126,668 | / | / | 2.65 | /」夹在中间，不把后面的「综合毛利率」切成另一张表。"""
    rights = (200, 250, 300, 350, 400)
    found = (row(100, "", "成本 2026年", "2025年", "环比", "毛利率", "上年", rights=rights)
             + row(116, "矿产品", "9,692", "9,717", "0.26", "44.74", "36.75", rights=rights)
             + row(131, "冶炼产品", "126,668", "/", "/", "2.65", "/", rights=rights)
             + chars("综合毛利率", 50, 146) + chars("37.75", 0, 146, right=350) + chars("31.40", 0, 146, right=400))
    assert table_of(found).rows[-2:] == [["冶炼产品", "126,668", "/", "/", "2.65", "/"],
                                         ["综合毛利率", "", "", "", "37.75", "31.40"]]


def test_a_label_printed_at_both_ends_folds_without_ending_the_table():
    """对账表左右两头都印着项目名，两头一起折行：折下来的那一行不是新的表头。"""
    def both(base, label, *values):
        return chars(label, 50, base) + row(base, "", *values, label, rights=(260, 320, 440))
    found = (row(100, "", "分部资料", "合并收入表", rights=(260, 320)) + both(116, "投资回报", "12,595", "12,993")
             + both(131, "保险合约及所持再保险", "", "") + both(145, "合约的开支", "(10,437)", "(10,821)")
             + both(160, "其他开支", "(726)", "(846)"))
    table = table_of(found, right=440)
    assert table.rows[0][1:3] == ["分部资料", "合并收入表"]
    assert [r[1:3] for r in table.rows[1:]] == [
        ["12,595", "12,993"], ["", ""], ["(10,437)", "(10,821)"], ["(726)", "(846)"]]


def test_a_group_name_over_two_years_is_not_cut_in_two():
    """「智能设备业务集团」压着「二零二六 | 二零二五」两列、差不多一样宽：几组列就几个名字，不从中间切开。

    年份不带「年」也认。
    """
    rights = (200, 254, 320, 374)
    found = (chars("智能设备业务集团", 167, 100) + chars("基础设施业务集团", 287, 100)
             + row(114, "", "二零二六", "二零二五", "二零二六", "二零二五", rights=rights)
             + row(130, "折旧", "423,451", "361,793", "121,397", "146,671", rights=rights)
             + row(146, "财务费用", "199,552", "174,241", "225,419", "116,148", rights=rights))
    assert table_of(found, right=374).rows[0] == [
        "", "智能设备业务集团 二零二六", "智能设备业务集团 二零二五",
        "基础设施业务集团 二零二六", "基础设施业务集团 二零二五"]


def test_two_names_side_by_side_in_each_group_are_still_two_names():
    """「中国业务 海外业务」挨着印成一截，中间宽出小半个字：一组两列各有各的名字。"""
    rights = (200, 246, 312, 358)
    found = (row(100, "", "中国业务", "海外业务", "中国业务", "海外业务", rights=rights)
             + row(114, "", "2026年", "2026年", "2025年", "2025年", rights=rights)
             + row(130, "收入", "423,451", "361,793", "121,397", "146,671", rights=rights)
             + row(146, "成本", "199,552", "174,241", "225,419", "116,148", rights=rights))
    assert table_of(found, right=358).rows[0] == [
        "", "中国业务 2026年", "海外业务 2026年", "中国业务 2025年", "海外业务 2025年"]


@pytest.mark.parametrize("edges", [(50, 150, 250, 350, 420), (50, 150, 250, 350)])
def test_a_row_of_names_cut_by_the_page_break_is_put_together(edges):
    """「分产品 | 本期金额 | 本期占总成本」印在页底，「比例(%)」到了下一页；最右边空着的一列下一页可能没读出来。"""
    above = Table([["分行业", "本期金额", "本期占总成本比例(%)", "较上年同期变动比例(%)", "说明"],
                   ["软件", "831,626", "100.00", "9.46", ""],
                   ["分产品", "本期金额", "本期占总成本", "较上年同", "说明"]],
                  500, 780, 1, 1, (50, 150, 250, 350, 420), True, 1, 50, 450)
    names, body = ["", "", "比例(%)", "期变动比例(%)", ""], ["个人业务", "690,273", "83.00", "11.80", ""]
    below = Table([names[:len(edges)], body[:len(edges)]], 60, 120, 2, 1, edges, True, 2, 50, 450)
    assert join_tables(above, below)
    assert above.rows[-2:] == [["分产品", "本期金额", "本期占总成本比例(%)", "较上年同期变动比例(%)", "说明"], body]


@pytest.mark.parametrize("columns, named", [(6, True), (3, False)])
def test_a_table_below_the_notes_takes_the_names_above_only_when_many_columns_line_up(columns, named):
    rights = tuple(170 + 50 * i for i in range(columns))
    names = ("甲地", "乙地", "丙地", "丁地", "戊地", "总计")[:columns]
    found = (row(100, "", *names, rights=rights) + row(116, "收入", *["1,733"] * columns, rights=rights)
             + row(131, "成本", *["(781)"] * columns, rights=rights)
             + [c for i in range(6) for c in chars("附注说明这一段讲的是上面的数怎么来的", 50, 160 + 12 * i)]
             + row(250, "费用率", *["4.3%"] * columns, rights=rights)
             + row(265, "利润率", *["12.6%"] * columns, rights=rights))
    *_, below = tables_in(spaced_tables(to_lines(found), 50, rights[-1], []))
    assert (below.header_rows == 1 and below.rows[0][1:] == list(names)) == named


def _cells(rows: list[list[list[str]]], columns: tuple[float, ...], heights: list[float], em: float = 8) -> Page:
    """框线表，一格里可以摞几行字。"""
    tops = [90.0]
    for height in heights:
        tops.append(tops[-1] + height)
    found = [c for top, cells in zip(tops, rows, strict=False) for lines, x in zip(cells, columns, strict=False)
             for i, text in enumerate(lines) for c in chars(text, x + 5, top + 14 + 12 * i, em=em)]
    return page_of(found, hlines=[(top, columns[0], columns[-1]) for top in tops],
                   vlines=[(x, tops[0], tops[-1]) for x in columns])


def test_a_band_that_holds_two_rows_of_figures_is_not_a_ruled_table():
    """隔几行才画一道线：「43,245」和下一行的「54,685」落在一格里，连起来成了「43,24554,685」。"""
    edges = (50, 200, 300, 400)
    page = _cells([[["项目"], ["2025年"], ["2024年"]],
                   [["股东权益", "合约边际"], ["43,245", "54,685"], ["40,490", "47,110"]],
                   [["合计"], ["97,930"], ["87,600"]]], edges, [20, 32, 20])
    assert grid_tables(page) == ([], set())
    # 表头和头一行数之间没有线：「2025年」和「3,793」在一格里
    page = _cells([[["", "营运开支"], ["2025年", "3,793"], ["2024年", "3,660"]], [["费用率"], ["8.1%"], ["8.8%"]]],
                  edges, [32, 20])
    assert grid_tables(page) == ([], set())


def test_a_figure_folded_in_a_narrow_cell_is_still_one_figure():
    """格子窄，一个数折成三行（「1,471,」「941,96」「0.01」）：接起来是一个数，照样是框线表。"""
    page = _cells([[["项目"], ["股本"], ["公积"]],
                   [["期初", "余额"], ["1,471,", "941,96", "0.01"], ["5,439,", "328,10", "0.55"]]],
                  (50, 200, 300, 400), [20, 44])
    table, = grid_tables(page)[0]
    assert table.rows[1] == ["期初余额", "1,471,941,960.01", "5,439,328,100.55"]


def test_a_date_folded_in_a_narrow_cell_does_not_undo_the_ruled_table():
    """债券表里的日期折成五行（「2026」「年 4」「月」「29」「日」）：「29」单独一行，看着像年份底下的一个数。"""
    day = lambda year, month, date: [str(year), f"年 {month}", "月", str(date), "日"]  # noqa: E731
    page = _cells([[["名称"], ["代码"], ["起息日"], ["到期日"], ["余额"]],
                   [["一期票据"], ["102681778"], day(2026, 4, 30), day(2031, 4, 30), ["5,000,000"]],
                   [["二期票据"], ["102681979"], day(2026, 5, 29), day(2031, 5, 29), ["4,500,000"]]],
                  (50, 150, 220, 250, 280, 360), [20, 68, 68])
    table, = grid_tables(page)[0]
    assert table.rows[1:] == [["一期票据", "102681778", "2026年 4月30日", "2031年 4月30日", "5,000,000"],
                              ["二期票据", "102681979", "2026年 5月29日", "2031年 5月29日", "4,500,000"]]


def test_a_name_set_over_several_rows_is_written_on_each():
    """「白酒」一格管着销售量、生产量两行：每一行都写上，单看一行也知道说的是哪一样。并起来的数不重复写。"""
    edges, tops = (50, 150, 250, 350, 450), (90, 110, 130, 150)
    hlines = [(90, 50, 450), (110, 50, 450), (130, 150, 350), (150, 50, 450)]
    found = [c for text, x, base in (
        ("产品", 55, 105), ("项目", 155, 105), ("2025年", 255, 105), ("占比", 355, 105), ("白酒", 55, 125),
        ("销售量", 155, 125), ("86,089", 255, 125), ("99%", 355, 125), ("生产量", 155, 145), ("98,994", 255, 145))
        for c in chars(text, x, base)]
    table, = grid_tables(page_of(found, hlines=hlines, vlines=[(x, tops[0], tops[-1]) for x in edges]))[0]
    assert table.rows[1:] == [["白酒", "销售量", "86,089", "99%"], ["白酒", "生产量", "98,994", ""]]


@pytest.mark.parametrize("folded", [
    ["1,00", "0,00", "0,00", "0.00"], ["1", "0", "5", ",", "9", "9", "5,", "3", "3", "0.", "7"]])
def test_a_figure_folded_into_the_same_digits_twice_is_one_figure(folded):
    """「1,000,000,000.00」折成四行，中间两行都是「0,00」；格子再窄，一行只有一个数字：连成一个数。

    和一行一个的「董事」「董事」不同，不分开写。
    """
    page = _cells([[["项目"], ["预算数"]], [["陶坛库"], folded]], (50, 200, 260), [20, 8 + 12 * len(folded)])
    table, = grid_tables(page)[0]
    assert table.rows[1] == ["陶坛库", "".join(folded)]


@pytest.mark.parametrize("first", [["是否分配或转增", "是"], ["治疗药物甲", "● 单药用于既往治疗失败的患者。"]])
def test_an_answer_or_a_sentence_is_not_a_column_name(first):
    table, = grid_tables(_framed([first, ["每10股派息数", "2.65"]], (50, 250, 560)))[0]
    assert table.header_rows == 0 and table.rows == [first, ["每10股派息数", "2.65"]]


def test_a_header_whose_first_cell_is_empty_goes_to_the_rows_on_the_next_page():
    """页底的表头左上角空着，那一列没算进去，下一页的表多出一列：按左边对，列名一个也不错位。"""
    edges = (50, 200, 300, 400, 500)
    head = ["", "营业收入", "营业成本", "毛利率"]
    rows = [["酒类", "25,605", "3,396", "86.7%"], ["其他", "125", "64", "49.0%"]]
    block, = _over_two_pages([head], rows, edges, edges)
    assert block.table.rows == [head, *rows]


def test_the_last_row_alone_on_the_next_page_belongs_to_the_table():
    """表格的末一行单独翻到下一页，只有底下一道横线：接回上一页，列名还在。上面还有正文的，不是翻过来的表。"""
    edges = (50, 200, 300, 400)
    first, = grid_tables(_framed([["项目", "2025年", "2024年"], ["投资现金流", "(2,740)", "(1,911)"]], edges))[0]
    found = chars("示例公司年报", 200, 40) + [
        c for text, x in (("筹资现金流", 55), ("7,781", 205), ("(1,550)", 305)) for c in chars(text, x, 90)]
    lines = {"hlines": [(97, 50, 400)], "vlines": [(x, 76, 97) for x in edges]}
    last, = grid_tables(page_of(found, number=2, **lines))[0]
    block, = join_pages([Block("t", 1, table=first, last_page=1), Block("t", 2, table=last, last_page=2)])
    assert block.table.rows[-1] == ["筹资现金流", "7,781", "(1,550)"] and block.table.header_rows == 1
    assert grid_tables(page_of(found + chars("正文里的一行字", 50, 120), hlines=[(147, 50, 400)],
                               vlines=[(x, 126, 147) for x in edges])) == ([], set())


def test_a_numbered_footnote_does_not_come_between_a_table_and_its_next_page():
    """页底的脚注和正文一样大，开头有个小号数字：跳过去，表接着上一页。"""
    edges = (50, 200, 300, 400)
    first, = grid_tables(_framed([["项目", "2025年", "2024年"], ["投资现金流", "(2,740)", "(1,911)"]], edges))[0]
    second, = grid_tables(_framed([["筹资现金流", "7,781", "(1,550)"]], edges, number=2))[0]
    marked = chars("4", 50, 700, em=5) + chars("指大修和小修。", 53, 703)
    note, = zone_blocks(page_of([]), [], to_lines(marked, 1), EM, 1.5)
    assert note.text == "⁴指大修和小修。" and note.small
    joined, left = join_pages([Block("t", 1, table=first, last_page=1), note, Block("t", 2, table=second, last_page=2)])
    assert joined.table.rows[-1] == ["筹资现金流", "7,781", "(1,550)"] and left is note


def test_the_running_head_is_dropped_from_pages_turned_on_their_side_too():
    """横过来印的两页，页眉在另一个高度，只出现两回：字和别的页一样，照样去掉。"""
    pages = [[("示例股份2025年年度报告", 200, 40 if number not in (4, 9) else 62), (SENTENCE[:number + 10], 50, 400)]
             for number in range(1, 13)]
    assert _without_furniture(pages) == [[SENTENCE[:number + 10]] for number in range(1, 13)]


def test_one_line_that_fills_the_measure_and_ends_is_a_paragraph():
    """段首空两格，一行正好写满也说完了；下一段也空两格，写了两行：下一段的第二行不能单甩出去。"""
    lines = to_lines(chars("在建工程较期初增加主要是工程投入增加所致。", 70, 100)
                     + chars("其他资产较期初增加主要是预付的工程款和待", 70, 114)
                     + chars("抵扣税费增加所致。", 50, 128))
    assert [block.text for block in paragraphs(lines, 50, {0: 280}, EM)] == [
        "在建工程较期初增加主要是工程投入增加所致。", "其他资产较期初增加主要是预付的工程款和待抵扣税费增加所致。"]


def test_rows_set_close_together_keep_their_own_names():
    """行距只比字宽多一点、字框又高的表：上一行的项目名和下一行折了行的项目名挨得近，不能并成一格。"""
    found = (row(100, "", "2025年", "2024年") + row(120, "经营利润", "807,270", "444,068")
             + row(130.5, "净利润", "282,718", "444,068") + chars("归属于示例集团普通股", 50, 141)
             + row(151.5, "股东的净利润", "122,443", "444,068") + chars("归属于普通股股东的每股", 50, 162)
             + row(172.5, "净利润（人民币）", "0.05", "0.18"))
    tall = [replace(c, size=1.35 * EM, y0=c.base - 1.05 * EM, y1=c.base + 0.3 * EM) for c in found]
    names = [cells[0] for cells in table_of(tall).rows[1:]]
    assert names[:2] == ["经营利润", "净利润"] and names[-1].endswith("净利润（人民币）")
    assert not any("净利润归属" in name for name in names)


def test_a_larger_heading_below_a_table_is_not_one_of_its_rows():
    """「合计」下面隔一行就是下一节的标题，字比表里大：表到「合计」为止，标题还是标题。"""
    rights = (260, 440)
    found = (row(100, "", "期末账面价值", rights=rights) + chars("受限原因", 280, 100)
             + row(120, "货币资金", "1,105,601", rights=rights) + chars("存放中央银行法定准备金", 280, 120)
             + row(140, "固定资产", "485,937", rights=rights) + chars("银行借款抵押", 280, 140)
             + row(160, "合计", "1,591,538", rights=rights) + chars("投资状况分析", 50, 190, em=13, bold=True)
             + chars("单位：千元", 380, 205))
    table, *left = spaced_tables(to_lines(found), 50, 440, [])
    assert table.rows[-1] == ["合计", "1,591,538", ""]
    assert [line.text for line in left] == ["投资状况分析", "单位：千元"]


def test_a_full_width_table_above_two_columns_is_not_cut_where_they_part():
    """两栏正文上面一张通栏的表，表里两列中间的空正好和两栏中间的缝上下对着。

    表里的横线从缝上穿过去，表不能从这里切成两半（切下来的右半张只剩数，当成图扔了）。
    """
    text = "截至期末本集团尚未偿还的可换股债券本金总额为"
    found = row(100, "募集资金用途", "计划", "已用", "未用", "说明", rights=(200, 270, 370, 440, 560))
    rows = [("结算", "1,000", "54", "(54)", "–"), ("回购", "300", "300", "–", "300"),
            ("一般用途", "200", "200", "(200)", "–"), ("", "1,500", "554", "(254)", "300")]
    for i, (label, *cells) in enumerate(rows):
        found += row(120 + 15 * i, label, *cells, rights=(200, 270, 370, 440))
        found += chars("预留用于长期股份回购并超出本公" if label == "回购" else "", 450, 120 + 15 * i, em=8)
    for i in range(10):
        found += chars(text, 50, 210 + 15 * i) + chars(text, 310, 210 + 15 * i)
    ruled = [(153.5, 50, 560), (170, 50, 560)]
    whole = zones(found, [], ruled, [], [])
    assert len(whole) == 3 and "1,000" in "".join(c.c for c in whole[0]) and "(54)" in "".join(c.c for c in whole[0])
    assert len({"".join(c.c for c in part)[:3] for part in whole[1:]}) == 1


def test_a_date_with_its_audit_label_covers_the_whole_group():
    """「2026年6月30日(未经审计)」连着印，压着三列：不拆成日期一列、「(未经审计)」一列。底下的横线断成两截也一样。"""
    rights, names = (180, 245, 312, 380, 452, 523), ("账面余额", "跌价准备", "账面价值")
    found = (chars("2026年6月30日(未经审计)", 156, 100) + chars("2025年12月31日(经审计)", 367, 100)
             + row(114, "", *names, *names, rights=rights)
             + row(135, "原材料", "24,609", "1,397", "23,211", "17,102", "990", "16,111", rights=rights)
             + row(150, "在产品", "55,798", "819", "54,979", "35,828", "563", "35,264", rights=rights))
    for rules in ([], [(103, 135, 253), (103, 254, 312), (103, 335, 523)]):
        assert table_of(found, right=523, rules=rules).rows[0][1:] == [
            *[f"2026年6月30日(未经审计) {name}" for name in names],
            *[f"2025年12月31日(经审计) {name}" for name in names]]


def test_the_tail_of_one_name_is_not_spread_over_its_neighbours():
    """「本期减少」底下折了一行「转回或转销」，旁边几列的名字只有一行：它只归当中那一列。单位印在最下面的照样管每一列。"""
    rights = (236, 325, 425, 508)
    body = (row(140, "原材料", "990,567", "572,615", "(165,721)", "1,397,461", rights=rights)
            + row(155, "在产品", "563,650", "429,037", "(173,629)", "819,058", rights=rights))
    names = row(100, "", "期初余额", "本期计提", "本期减少", "期末余额", rights=(236, 325, 421, 508))
    assert table_of(names + chars("转回或转销", 0, 114, right=421) + body, right=510).rows[0][1:] == [
        "期初余额", "本期计提", "本期减少 转回或转销", "期末余额"]
    assert table_of(names + chars("人民币千元", 322, 114) + body, right=510).rows[0][1:] == [
        "期初余额 人民币千元", "本期计提 人民币千元", "本期减少 人民币千元", "期末余额 人民币千元"]


# ---- 又一批没人逐份看过的公司 ----------------------------------------------------------------


def test_a_currency_sign_belongs_to_the_figure_on_its_right():
    """美式报表每一列最左边印「$」，看着像跟在前一列的数后面：「11,039 $」。第一行、最后一行才有，都是数，不是表头。"""
    rights = (240, 320, 400)
    signs = [c for right in rights for c in chars("$", right - 62, 120)]
    found = (row(100, "", "2025年", "2024年", "2023年", rights=rights)
             + signs + row(120, "餐厅收入", "11,039", "10,651", "—", rights=rights)
             + row(135, "加盟费收入", "104", "94", "89", rights=rights))
    assert table_of(found).rows == [["", "2025年", "2024年", "2023年"],
                                    ["餐厅收入", "$ 11,039", "$ 10,651", "$—"], ["加盟费收入", "104", "94", "89"]]


def test_earnings_per_share_in_cents_are_figures():
    """「15.63美仙」「3.80港仙」：每股盈利两行都进表，不散成两句话。"""
    found = (row(100, "", "2026年", "2025年") + row(116, "收入", "83,074", "69,076")
             + row(131, "基本", "15.63美仙", "11.30美仙") + row(146, "摊薄", "13.91美仙", "10.62美仙"))
    assert table_of(found).rows[2:] == [["基本", "15.63美仙", "11.30美仙"], ["摊薄", "13.91美仙", "10.62美仙"]]


def test_a_unit_note_and_a_numbered_heading_stay_above_the_table():
    """「2、按行业划分的收入」从数字列上面起头，「单位：百万元」靠右印在最后一列上面：都不并进列名。"""
    rights = (200, 280, 360)
    found = (chars("2、按行业划分的收入和毛利率", 120, 90, bold=True) + chars("单位：百万元", 0, 106, right=360)
             + row(122, "行业", "收入", "成本", "毛利率", rights=rights)
             + row(138, "通信设备", "133,895", "93,391", "30.3%", rights=rights)
             + row(153, "合计", "133,895", "93,391", "30.3%", rights=rights))
    out = spaced_tables(to_lines(found), 50, 360, [])
    assert [line.text for line in out[:2]] == ["2、按行业划分的收入和毛利率", "单位：百万元"]
    assert out[2].rows[0] == ["行业", "收入", "成本", "毛利率"]


def test_a_reason_set_close_to_the_figures_is_cut_from_them():
    """「变动比例（%）」和「主要变动原因」之间没有缝，「33.61」和「手续费增加」之间只空大半个字：照样分成两列。"""
    rights = (220, 290, 380)
    found = (row(100, "科目", "本期数", "上年同期数", "变动比例（%）", rights=rights) + chars("主要变动原因", 380, 100)
             + row(120, "手续费净收入", "34,847", "26,081", "33.61", rights=rights)
             + chars("经纪业务手续费增加", 386, 120)
             + row(135, "利息净收入", "1,630", "1,083", "50.44", rights=rights) + chars("融资利息收入增加", 386, 135))
    tall = [replace(c, size=1.45 * EM, y0=c.base - 1.1 * EM, y1=c.base + 0.35 * EM) for c in found]
    assert table_of(tall, right=480).rows == [
        ["科目", "本期数", "上年同期数", "变动比例（%）", "主要变动原因"],
        ["手续费净收入", "34,847", "26,081", "33.61", "经纪业务手续费增加"],
        ["利息净收入", "1,630", "1,083", "50.44", "融资利息收入增加"]]


def _tab(text: str, x: float = 572, base: float = 350) -> list:
    return [c for i, ch in enumerate(text) for c in chars(ch, x, base + 8 * i, em=7)]


def test_a_chapter_name_set_upright_down_the_edge_is_left_out():
    """书口上一个字一行的章名，三页以上都有才去掉；只出现一回的、几个一样的字（「否否否否」是一列答案）留着。"""
    from researchlib.filings.pdf import _drop_side_tabs as drop_side_tabs

    text = chars("报告期内公司收入增长。", 50, 358)
    ready = [(page_of([], number=n), [], text + _tab("讨论与分析")) for n in (1, 2, 3)]
    ready.append((page_of([], number=4), [], text + _tab("资金来源") + _tab("否否否否", x=20)))
    drop_side_tabs(ready)
    assert [len(found) for _, _, found in ready] == [len(text)] * 3 + [len(text) + 8]


def test_a_title_centred_over_the_whole_table_is_not_part_of_two_names():
    """「分行业情况」居中印在整张表上面，压着当中一列：说的是整张表，写进第一格。"""
    rights = (200, 280, 360, 440)
    names = row(116, "行业", "收入", "成本", "毛利率", "收入增减", rights=rights)
    body = (row(132, "经纪业务", "20,787", "12,985", "37.5%", "25.6%", rights=rights)
            + row(147, "自营业务", "27,605", "8,913", "67.7%", "14.8%", rights=rights))
    assert table_of(chars("分行业情况", 220, 100) + names + body, right=440).rows[0] == [
        "行业 分行业情况", "收入", "成本", "毛利率", "收入增减"]


def test_the_name_over_the_labels_stays_over_them_when_figures_start_close_by():
    """项目名和第一列数挨得近：「项目名称」和项目名左边对齐，是第一格的名字，不归第一列数。"""
    found = (row(100, "项目名称", "期末数", "期初数", rights=(180, 260))
             + row(116, "融出资金", "207,651,674,900", "138,331,661", rights=(180, 260))
             + row(131, "应收款项", "118,941,216,971", "72,343,295", rights=(180, 260)))
    assert table_of(found, right=260).rows[0] == ["项目名称", "期末数", "期初数"]


def test_a_statement_with_wide_leading_keeps_its_names():
    """行距宽的资产负债表：列名、「负债和股东权益」「流动负债」之间各空一行，列名照样算这张表的。"""
    found = (row(100, "", "2025年", "2024年") + chars("负债和股东权益", 50, 139) + chars("流动负债", 50, 178)
             + row(197, "短期借款", "409", "4,812") + row(216, "应付票据", "337", "146")
             + row(235, "应付账款", "41,176", "38,815"))
    assert table_of(found).rows[0] == ["", "2025年", "2024年"]


def test_one_row_printed_at_two_heights_is_one_row():
    """公司名比同一行的「第三方」「一年以内」低三分：错得不到半个字，左右又错开的，是同一行。"""
    rights = (300, 400)
    found = (row(100, "单位名称", "金额", "占比", rights=rights)
             + chars("第三方", 160, 120) + row(123.5, "甲电力公司", "902", "7%", rights=rights)
             + chars("第三方", 160, 135) + row(138.5, "乙电力公司", "752", "6%", rights=rights))
    assert table_of(found).rows[1:] == [["甲电力公司", "第三方", "902", "7%"], ["乙电力公司", "第三方", "752", "6%"]]


def test_a_restated_date_covers_the_whole_group():
    rights, names = (180, 245, 312, 380, 452, 523), ("金额", "比例", "账面价值")
    found = (chars("2025年12月31日", 200, 100) + chars("2024年12月31日(已重述)", 370, 100)
             + row(114, "账龄", *names, *names, rights=rights)
             + row(135, "1年以内", "12,941", "90%", "12,883", "12,265", "89%", "12,252", rights=rights)
             + row(150, "1至2年", "159", "1%", "149", "185", "1%", "174", rights=rights))
    assert table_of(found, right=523).rows[0][1:] == [
        *[f"2025年12月31日 {name}" for name in names], *[f"2024年12月31日(已重述) {name}" for name in names]]


def test_eighteen_columns_keep_their_group_and_their_year():
    """分部表十几列，一行表头一百多个字：照样是表头。「2025年1」只在右边那一列上面，不管左边那一列。"""
    groups = ("煤炭", "发电", "铁路", "港口", "航运", "化工")
    rights = tuple(120 + 38 * i for i in range(12))
    found = [c for i, name in enumerate(groups) for c in chars(name, 118 + 76 * i, 100, em=6)]
    lines = ((108, "", "2025年1"), (116, "2026年", "月1日至6"), (124, "1月1日至", "月30日止"), (132, "6月30日", "期间"))
    for base, left, right in lines:
        found += [c for i, at in enumerate(rights) for c in chars((left, right)[i % 2], 0, base, em=6, right=at)
                  if (left, right)[i % 2]]
    for base, label in ((146, "对外收入"), (155, "分部收入"), (164, "分部利润")):
        found += chars(label, 50, base, em=6)
        found += [c for at in rights for c in chars("112,375", 0, base, em=6, right=at)]
    names = table_of(found, right=rights[-1]).rows[0][1:]
    assert names[:2] == ["煤炭 2026年 1月1日至 6月30日", "煤炭 2025年1 月1日至6 月30日止 期间"]
    assert [name.split()[0] for name in names] == [name for name in groups for _ in range(2)]


def test_the_running_head_is_dropped_from_sideways_pages_even_further_down():
    """横过来的页矮，页眉按页高算离页边更远：每页都有的那一行，在上面五分之一里都算页眉。"""
    pages = [(page_of([], number=n), [], to_lines(
        chars("示例股份2025年年度报告", 200, 40 if n not in (4, 9) else 110) + chars(SENTENCE[:n + 10], 50, 400), n))
        for n in range(1, 13)]
    drop_furniture(pages, Filing(12, []))
    assert [[line.text for line in lines] for _, _, lines in pages] == [[SENTENCE[:n + 10]] for n in range(1, 13)]


def test_header_cells_centred_against_each_other_are_one_header():
    """「占贷款总额的」「借款人 行业 金额」「比重（%）」三行互相错开半行：列名都收进来。

    夹在当中的「（7-9月）」只归它那一列。
    """
    found = (chars("占贷款总额的", 0, 100, right=400) + chars("借款人", 50, 107.5) + chars("行业", 140, 107.5)
             + chars("金额", 0, 107.5, right=300) + chars("比重（%）", 0, 115, right=400)
             + row(131, "借款人甲", "235,908", "0.8") + chars("交通运输业", 140, 131)
             + row(147, "借款人乙", "164,439", "0.6") + chars("金融业", 140, 147))
    assert table_of(found).rows == [["借款人 行业", "金额", "占贷款总额的 比重（%）"],
                                    ["借款人甲 交通运输业", "235,908", "0.8"], ["借款人乙 金融业", "164,439", "0.6"]]
    rights = (200, 300, 380, 480)
    found = (chars("比上年同期", 0, 100, right=300) + chars("比上年同期", 0, 100, right=480)
             + chars("本报告期", 0, 104, right=380)
             + chars("项目", 50, 107.5) + chars("年初至期末", 0, 107.5, right=200)
             + chars("增减幅度", 0, 111, right=300) + chars("增减幅度", 0, 111, right=480)
             + chars("（7-9月）", 0, 118, right=380)
             + row(135, "营业收入", "367,812", "(31.6%)", "(66,495)", "不适用", rights=rights)
             + row(150, "净利润", "89,430", "(46.7%)", "(45,059)", "不适用", rights=rights))
    names = table_of(found, right=480).rows[0]
    assert [i for i, name in enumerate(names) if "7-9月" in name] == [3]


def test_three_columns_of_words_folded_around_the_figures():
    """公司名、注册资本都折成两行，数竖着居中：上下两行各归各的列。夹在两个数中间的「下降15.11个」「百分点」也一样。"""
    rights = (330, 390, 450)
    found = (row(100, "公司名称", "总资产", "净资产", "净利润", rights=rights) + chars("业务", 160, 100)
             + chars("注册资本", 210, 100)
             + chars("示例银行（南洋", 50, 120) + chars("3.71万亿", 210, 120)
             + chars("商业银行", 160, 127.5) + row(127.5, "", "3,602.57", "468.55", "34.01", rights=rights)
             + chars("）有限公司", 50, 135) + chars("印尼盾", 220, 135)
             + chars("示例银行（东洋", 50, 152) + chars("5.89亿", 210, 152)
             + chars("商业银行", 160, 159.5) + row(159.5, "", "48,328.75", "3,980.61", "16.57", rights=rights)
             + chars("）有限公司", 50, 167) + chars("日元", 220, 167))
    assert table_of(found, right=450).rows[1:] == [
        ["示例银行（南洋）有限公司", "商业银行", "3.71万亿印尼盾", "3,602.57", "468.55", "34.01"],
        ["示例银行（东洋）有限公司", "商业银行", "5.89亿日元", "48,328.75", "3,980.61", "16.57"]]
    rights = (200, 300, 380)
    found = (row(100, "项目", "年初至期末", "同比增减", "本报告期", rights=rights)
             + row(116, "营业收入", "367,812", "(31.6%)", "(66,495)", rights=rights)
             + row(131, "净利润", "89,430", "(46.7%)", "(45,059)", rights=rights)
             + chars("下降15.11个", 0, 147, right=300)
             + row(152, "净资产收益率", "14.16", rights=(200,)) + chars("(6.80)", 0, 152, right=380)
             + chars("百分点", 0, 157, right=300))
    assert table_of(found).rows[-1] == ["净资产收益率", "14.16", "下降15.11个百分点", "(6.80)"]


def test_a_group_name_cut_from_its_table_by_the_page_break_goes_back_in():
    """「按产品类别」是表里的小标题，翻页时上边的线留在了前一页，框不住它：连同底下几行接回上一页的表，列名就有了。"""
    edges = (50, 200, 300, 400)
    first, = grid_tables(_framed([["类别", "收入", "同比"], ["省内", "8,618", "(32.4%)"]], edges))[0]
    rows = [["中高档酒", "16,542", "(32.0%)"], ["普通酒", "2,234", "(43.2%)"]]
    second, = grid_tables(_framed(rows, edges, number=2))[0]
    second.header_rows = 0
    above, name, below = (Block("t", 1, table=first, last_page=1), Block("p", 2, "按产品类别", last_page=2),
                          Block("t", 2, table=second, last_page=2))
    joined, = join_pages([above, name, below])
    assert joined.last_page == 2 and joined.table.rows == [
        ["类别", "收入", "同比"], ["省内", "8,618", "(32.4%)"], ["按产品类别", "", ""],
        ["中高档酒", "16,542", "(32.0%)"], ["普通酒", "2,234", "(43.2%)"]]


def test_a_frame_that_rules_only_some_columns_gets_the_missing_line():
    """竖线隔几列才画一道，「367,812」和「-31.6%」左右排在一格里：从中间分开，横跨两列的列名两列都写。

    「3% -5%」是一个范围，不分。
    """
    def framed(first: str, second: str, apart: float) -> Page:
        page = _cells([[["项目"], []], *[[[name], []] for name in ("收入", "成本", "利润", "现金")]],
                      (50, 200, 320), [20] * 5)
        page.chars += chars("截至九月底止", 212, 104, em=8)
        for i in range(4):
            page.chars += chars(first, 205, 90 + 20 * (i + 1) + 14, em=8)
            page.chars += chars(second, 205 + width_of(first, 8) + apart, 90 + 20 * (i + 1) + 14, em=8)
        return page

    apart, = grid_tables(framed("367,812", "-31.6%", 20))[0]
    assert apart.rows[:2] == [["项目", "截至九月底止", "截至九月底止"], ["收入", "367,812", "-31.6%"]]
    ranged, = grid_tables(framed("3.00%", "-5.00%", 3))[0]
    assert ranged.rows[1][0] == "收入" and "5.00%" in ranged.rows[1][1]
    # 每一行分开的地方都不一样，补不出一道竖线：留给按空隙分列的那条路
    page = framed("1", "2", 60)
    page.chars = [c for c in page.chars if c.c not in "12"]
    for i in range(4):
        page.chars += [c for at in (0, 44) for c in chars("367,812", 205 + 12 * i + at, 90 + 20 * (i + 1) + 14, em=8)]
    assert grid_tables(page)[0] == []


def test_look_alike_radicals_are_turned_back_into_the_characters_people_type():
    """有的 PDF 把「行」「月」「日」记成部首区里的「⾏」「⽉」「⽇」：读出来是平常的字，搜得到。"""
    from researchlib.filings.pdf import _RADICALS as radicals

    assert "".join(radicals[ord(c)] for c in "⾏⽉⽇⽐⻓⻔") == "行月日比长门"


# ---- 只画横线的表 ----------------------------------------------------------------------------


def _ruled(bands: list, columns: tuple, heights: list[float], *, more=(), em: float = 8) -> Page:
    """一行底下一道横线，没有竖线；一格里可以摞几行字。more：另外画的横线。"""
    page = _cells(bands, columns, heights, em)
    return replace(page, hlines=[*page.hlines, *more], rules=[*page.hlines, *more], vlines=[])


MINES = [[["矿山名称"], ["品种"], ["储量", "（吨）"], ["采矿许可证", "有效期"]],
         [["东山铜业", "有限公司"], ["铜"], ["1,988"], ["2031年5月至", "2040年5月"]],
         [["西山金矿"], ["金"], ["940"], ["2029年1月"]]]
MINE_COLUMNS = (50, 150, 220, 300, 400)


def test_rows_ruled_off_from_each_other_are_read_band_by_band():
    """矿山储量那种表，一格里的字折成几行，和旁边列的数错开：两道横线中间是一行。"""
    table, = grid_tables(_ruled(MINES, MINE_COLUMNS, [32, 32, 20]))[0]
    assert table.header_rows == 1 and table.rows == [
        ["矿山名称", "品种", "储量 （吨）", "采矿许可证 有效期"],
        ["东山铜业有限公司", "铜", "1,988", "2031年5月至2040年5月"], ["西山金矿", "金", "940", "2029年1月"]]


def test_a_table_whose_cells_are_all_one_line_is_left_to_the_gaps():
    bands = [[["项目"], ["2025年"], ["2024年"]], [["收入"], ["200"], ["100"]], [["成本"], ["90"], ["50"]]]
    assert grid_tables(_ruled(bands, (50, 200, 300, 400), [20, 20, 20])) == ([], set())


def test_names_printed_above_the_first_rule_head_the_columns():
    page = _ruled(MINES[1:] + [[["北山银矿"], ["银"], ["86"], ["2030年6月"]]], MINE_COLUMNS, [32, 20, 20])
    heads = [c for text, x in zip(("矿山名称", "品种", "储量", "有效期"), MINE_COLUMNS, strict=False)
             for c in chars(text, x + 5, 84, em=8)]
    table, = grid_tables(replace(page, chars=heads + page.chars))[0]
    assert table.header_rows == 1 and table.rows[0] == ["矿山名称", "品种", "储量", "有效期"]


def test_a_label_under_the_names_is_a_row_of_its_own():
    """「资产」单占一行，排在列名底下：是小标题，不接在「项目」后面。"""
    bands = [[["项目"], ["平均", "余额"], ["利息", "收入"]], [["资产"]],
             [["客户贷款", "及垫款"], ["29,873"], ["838"]], [["投资"], ["14,366"], ["387"]]]
    table, = grid_tables(_ruled(bands, (50, 200, 300, 400), [32, 20, 32, 20]))[0]
    assert table.rows[:2] == [["项目", "平均 余额", "利息 收入"], ["资产", "", ""]]


def test_two_ruled_tables_set_one_above_the_other_keep_their_own_names():
    """同样宽的两张表上下挨着，横线对得齐：后一张的「项目」居中印着，从那一行起另是一张表。"""
    first = [[["", "项目"], ["本报告期末"], ["上年度末"]], [["归属于母公司的", "股东权益"], ["651"], ["595"]],
             [["资产总计"], ["8,152"], ["7,591"]]]
    bands = [*first, [["", "项目"], ["年初至", "报告期末"], ["本报告期"]],
             [["归属于母公司的", "净利润"], ["89"], ["45"]], [["营业收入"], ["367"], ["66"]]]
    page = _ruled(bands, (50, 200, 300, 400), [32, 32, 20, 32, 32, 20])
    page.chars = [replace(c, x0=c.x0 + 30, x1=c.x1 + 30, mid=c.mid + 30) if c.c in "项目" else c for c in page.chars]
    tables = grid_tables(page)[0]
    assert [t.rows[0] for t in tables] == [
        ["项目", "本报告期末", "上年度末"], ["项目", "年初至 报告期末", "本报告期"]]
    assert [len(t.rows) for t in tables] == [3, 3]


@pytest.mark.parametrize("bands", [
    # 线只画在几列数底下，项目名在线外面：头一列就是金额
    [[["2025年", "12月31日"], ["2024年", "12月31日"], ["变动"]], [["8,551"], ["10,222"], ["1,506"]],
     [["4,159"], ["4,064"], ["598"]], [["4,140"], ["4,045"], ["596"]]],
    # 两道线中间排着两行数
    [[["项目"], ["2025年"], ["2024年"]], [["现金", "应收款项"], ["945", "372"], ["470", "388"]],
     [["存货", "商誉"], ["131", "120"], ["85", "72"]], [["合计"], ["1,568"], ["1,015"]]]])
def test_a_rule_that_does_not_mark_whole_rows_is_not_followed(bands):
    heights = [32 if any(len(cell) > 1 for cell in cells) else 20 for cells in bands]
    assert grid_tables(_ruled(bands, (50, 200, 300, 400), heights)) == ([], set())


def test_a_column_outside_the_rules_or_a_longer_rule_inside_leaves_the_table_alone():
    """「主要原因」竖着并成一格，几行的横线都画到它左边为止；中间夹着更长的横线，说明表比这几道线宽。"""
    page = _ruled(MINES, MINE_COLUMNS, [32, 32, 20])
    reason = chars("受价格波动影响", 410, 140, em=8)
    assert grid_tables(replace(page, chars=page.chars + reason)) == ([], set())
    assert grid_tables(_ruled(MINES, MINE_COLUMNS, [32, 32, 20], more=[(130, 20, 420)])) == ([], set())


def test_a_table_of_words_alone_does_not_take_the_row_above_for_its_names():
    """管线表全是字：上面那一行是别的药，不是列名。"""
    page = _ruled([[["乙单抗"], ["靶点二"], ["眼科"], ["糖尿病黄斑", "水肿"]],
                   [["丙片剂"], ["靶点三"], ["代谢"], ["高血压"]],
                   [["丁注射液"], ["靶点四"], ["自免"], ["特应性皮炎、", "鼻窦炎"]]], MINE_COLUMNS, [32, 20, 32])
    above = [c for text, x in zip(("甲单抗", "靶点一", "自免", "银屑病"), MINE_COLUMNS, strict=False)
             for c in chars(text, x + 5, 80, em=8)]
    table, = grid_tables(replace(page, chars=above + page.chars))[0]
    assert table.header_rows == 0 and [r[0] for r in table.rows] == ["乙单抗", "丙片剂", "丁注射液"]


def test_words_between_two_framed_tables_are_not_a_table():
    """上下两张框线表同样宽，中间一段话：上一张的底线和下一张的顶线不是一行的上下两道。"""
    edges = (50, 200, 300, 400)
    first = _cells([[["项目"], ["2025年"], ["2024年"]], [["收入"], ["20"], ["10"]]], edges, [20, 20])
    second = [replace(c, base=c.base + 80, y0=c.y0 + 80, y1=c.y1 + 80) for c in first.chars]
    words = [c for i, text in enumerate(("甲 100 200", "乙 300 400")) for k, part in enumerate(text.split())
             for c in chars(part, edges[k] + 5, 143 + 12 * i, em=8)]
    page = replace(first, chars=first.chars + words + second,
                   hlines=first.hlines + [(y + 80, a, b) for y, a, b in first.hlines],
                   vlines=first.vlines + [(x, a + 80, b + 80) for x, a, b in first.vlines])
    assert [t.rows[0] for t in grid_tables(page)[0]] == [["项目", "2025年", "2024年"]] * 2


def test_two_columns_of_words_side_by_side_are_kept_apart_by_the_rules():
    """「机构 | 主要业务」两列字挨着，一格一行、一行一道横线：照空隙分会并成一个项目名，照横线读还是两列。"""
    rows = [["机构", "主要业务", "总资产", "净利润"], ["甲基金有限公司", "基金管理", "291", "30"],
            ["乙租赁有限公司", "租赁", "4,083", "20"], ["丙保险有限公司", "保险", "3,772", "26"]]
    page = _ruled([[[text] for text in cells] for cells in rows], (50, 116, 220, 300, 400), [20] * 4)
    assert [t.rows for t in grid_tables(page)[0]] == [rows]
    numbers = [["项目", "金额", "占比"], ["利息", "291", "30"], ["佣金", "4,083", "20"], ["其他", "3,772", "26"]]
    page = _ruled([[[text] for text in cells] for cells in numbers], (50, 200, 300, 400), [20] * 4)
    assert not grid_tables(page)[0]  # 都是数的，按空隙分列那条路读


def test_the_two_halves_of_a_table_may_be_read_in_different_ways():
    """翻页以后头一格折了行，下半张照横线读；上半张照空隙读。每列数的右边对得齐，是同一张表，日期不能丢。"""
    first = table_of(row(100, "项目", "2026年", "2025年") + row(115, "活期存款", "238,549", "251,921")
                     + row(130, "定期存款", "18,549", "21,921"), right=400)
    names = (["同业及其他", "存放款项"], ["拆入资金"], ["应付债券"])
    page = _ruled([[name, [""], [""]] for name in names], (50, 200, 310, 400), [32, 20, 20])
    rows = [["4,785", "5,103"], ["585", "603"], ["6,012", "5,877"]]
    page.chars += [c for figures, base in zip(rows, (104, 136, 156), strict=True)
                   for text, right in zip(figures, (300, 400), strict=True)
                   for c in chars(text, 0, base, em=8, right=right)]
    second, = grid_tables(replace(page, number=2))[0]
    assert second.ruled and not first.ruled
    joined, = join_pages([Block("t", 1, table=first, last_page=1), Block("t", 2, table=second, last_page=2)])
    assert joined.table.rows[3:] == [["".join(name), *figures] for name, figures in zip(names, rows, strict=True)]
    apart = replace(second, rights=(260, 400), rows=second.rows[-3:])  # 数的右边对不齐，是另一张表
    assert len(join_pages([Block("t", 1, table=first, last_page=1), Block("t", 2, table=apart, last_page=2)])) == 2


def _quarters(title: str, x: float, *, names=("一季度", "二季度", "三季度", "四季度"), more=()) -> list[str]:
    """一行共用的名字压在几列上面，列名在下面一行。"""
    columns = (50, 150, 210, 270, 330, 390)
    bands = [[["", "（百万元）"], *[["", name] for name in names]],
             [["归属于母公司的", "净利润"], *[[f"{84 + k},156"] for k in range(4)]],
             [["营业收入"], *[[f"{212 + k},774"] for k in range(4)]]]
    page = _ruled(bands, columns, [32, 32, 20], more=more)
    page.chars += chars(title, x, 104, em=8)
    table, = grid_tables(page)[0]
    return table.rows[0][1:]


def test_a_year_centred_over_four_quarters_belongs_to_all_of_them():
    """「2025」只有四个字，居中印着，正好压在二季度、三季度中间：四个季度都是它的。"""
    assert _quarters("2025", 255) == ["2025 一季度", "2025 二季度", "2025 三季度", "2025 四季度"]


@pytest.mark.parametrize("second", [[(320, 480)], [(320, 389), (390, 480)]])
def test_a_group_name_folded_over_its_rule_covers_the_same_columns(second):
    """「百分比或」折下来是「百分点变动」，横线盖着两列：两行盖的一样。「不计及」只在一列上面，是那一列的名字。

    横线一格一截、中间断开一点的，断开的地方正好在「年初至9月30日」底下：两截都是它的。
    """
    rights = (180, 220, 260, 310, 350, 390, 430, 480)
    found = chars("第三季度", 195, 60) + chars("年初至9月30日", 352, 60)
    rules = [(63, 150, 310), *((63, *ends) for ends in second), (87, 230, 310), (87, 400, 480)]
    for shift in (0, 170):
        found += chars("百分比或", 250 + shift, 72) + chars("百分点变动", 245 + shift, 84)
        found += chars("不计及", 278 + shift, 96)
    found += row(108, "", *("2026年", "2025年", "呈报", "外币换算") * 2, rights=rights)
    found += row(124, "收入", "3,211", "3,071", "5", "6", "9,344", "8,857", "7", "8", rights=rights)
    found += row(140, "成本", "2,111", "2,071", "4", "5", "6,344", "5,857", "6", "7", rights=rights)
    change = "百分比或 百分点变动"
    assert table_of(found, right=490, rules=rules).rows[0] == [
        "", *(f"{when} {name}" for when in ("第三季度", "年初至9月30日")
              for name in ("2026年", "2025年", f"{change} 呈报", f"{change} 不计及 外币换算"))]


def test_a_short_rule_under_a_name_says_which_columns_it_covers():
    """「增减原因」没有居中，底下的横线画过「规模」「利率」两列：两列都是它的，旁边的「净增」不是。"""
    names = _quarters("增减原因", 152, names=("规模", "利率", "净增", "占比"), more=[(107, 150, 262)])
    assert names == ["增减原因 规模", "增减原因 利率", "净增", "占比"]


@pytest.mark.parametrize("broken", [True, False])
def test_names_over_one_line_share_out_all_the_columns_it_runs_under(broken):
    """「储量」「资源量」底下一整道线，或者一格一截，看不出各管几列：线管着的八列照居中分完，一列不剩。"""
    columns = (50, 150, 195, 240, 285, 330, 375, 420, 465, 510)
    kinds = ("证实", "可信", "合计", "探明", "控制", "控制以上", "推断", "合计")
    ores = ((["铜矿"], 120), (["金矿"], 72), (["银矿", "（伴生）"], 31))
    page = _ruled([[["", "矿种"], *[["", name] for name in kinds]],
                   *[[ore, *[[f"{base + k}.5"] for k in range(8)]] for ore, base in ores]],
                  columns, [32, 20, 20, 32])
    page.chars += chars("储量", 209, 104, em=8) + chars("资源量", 385, 104, em=8)
    dots = [(107, a + 1, b - 1) for a, b in pairwise(columns[1:])]
    dots[1:3] = [(107, 196, 284)]  # 两格的线连着
    whole = [(107, 151, 509)]
    page = replace(page, rules=[*page.rules, *(dots if broken else whole)], hlines=[*page.hlines, *whole])
    table, = grid_tables(page)[0]
    assert table.rows[0] == ["矿种", *(f"储量 {name}" for name in kinds[:3]), *(f"资源量 {name}" for name in kinds[3:])]


def test_the_first_line_of_a_folded_name_is_not_spread():
    """「2026年8月」下面接着「31日后的」：折了行的列名，写着年份也不管旁边几列。"""
    assert _quarters("2026年8月", 212, names=("到期日", "31日后的", "利率", "余额")) == [
        "到期日", "2026年8月 31日后的", "利率", "余额"]


# ---- 列名、单位和上标 --------------------------------------------------------------------------


def test_a_note_number_in_raised_brackets_stays_with_its_name():
    """「贷款减值准备（4）」的号写成上标，全角的括号比数字高一点：不另占一行。"""
    def raised(text: str, x: float, base: float) -> list:
        mark, = [c for c in chars(text, x, base, em=5)]
        return [replace(mark, y0=base - 4.5, y1=base + 1)]
    found = (row(120, "贷款减值准备", "896", "852") + raised("（", 111, 115) + raised("4", 116, 116.5)
             + raised("）", 119, 115))
    line, = to_lines(found)
    assert [s.text for s in line.segs] == ["贷款减值准备⁽⁴⁾", "896", "852"]
    # 括号印得比中间那个数字还小（工商银行）：三个都是上标，数字没有因为比括号大就当成正文
    found = row(120, "其他净收入", "8,851") + chars("（", 101, 115.5, em=4.6) + chars("1", 105, 117, em=6)
    line, = to_lines(found + chars("）", 109, 115.5, em=4.6))
    assert [s.text for s in line.segs] == ["其他净收入⁽¹⁾", "8,851"]


@pytest.mark.parametrize("note", ["人民币百万元，百分比除外", "（人民币百万元，百分比除外）"])
def test_a_unit_printed_over_the_last_column_is_about_the_whole_table(note):
    """「人民币百万元，百分比除外」靠右印在最后一列上面：写进第一格，不算「占比」的名字。"""
    found = (chars(note, 0, 100, right=400) + row(114, "资产类别", "金额", "占比") + row(130, "债券", "794,966", "39.0")
             + row(145, "现金", "901,540", "44.2"))
    assert table_of(found).rows[0] == [f"资产类别 {note}", "金额", "占比"]


def test_a_unit_folded_in_two_lines_does_not_move_the_years():
    """「（人民币千元，」「百分比及每股数据除外）」折成两行、居中压着两列：不归哪一列，年份照样各在各的列上。"""
    found = (row(100, "", "2024年", "2025年") + chars("（人民币千元，", 270, 114)
             + chars("百分比及每股数据除外）", 250, 128) + row(145, "收入", "6,330", "8,120")
             + row(160, "毛利", "2,853", "3,640"))
    names = table_of(found).rows[0]
    assert "2024年" in names[1] and "2025年" in names[2] and "除外" not in names[1] + names[2]


def _buy_backs(*heads: list, rights=(180, 260, 340, 420), rules=()) -> list[str]:
    """回购表的列名：最下面一行是四列各自的名字，heads 是上面几行。"""
    found = [c for line in heads for c in line]
    found += row(114, "月份", "股份数目", "最高价", "最低价", "总代价", rights=rights)
    found += row(130, "七月", "1,382,400", "173.2", "169.8", "238,155", rights=rights)
    found += row(146, "八月", "2,050,600", "171.0", "160.1", "338,007", rights=rights)
    return table_of(found, right=rights[-1], rules=rules).rows[0]


def test_a_price_per_share_is_over_the_highest_and_the_lowest_only():
    """「每股支付」印在四列的正当中，也是中间两列的正当中：每股的价钱，管不到「股份数目」和「总代价」。"""
    assert _buy_backs(chars("每股支付", 262, 100)) == [
        "月份", "股份数目", "每股支付 最高价", "每股支付 最低价", "总代价"]


def test_a_group_name_that_starts_over_one_column_and_reaches_the_next_covers_both():
    """「已付每股价格」没有居中，从「最高价」的左边写起，一直伸到「最低价」跟前：两列都是它的。"""
    heads = chars("所购回", 0, 100, right=180) + chars("已付每股价格", 238, 100) + chars("合计", 0, 100, right=420)
    assert _buy_backs(heads) == ["月份", "所购回 股份数目", "已付每股价格 最高价", "已付每股价格 最低价", "合计 总代价"]


def test_a_name_with_its_own_rule_under_it_is_not_cut():
    """「于交易所就每股股份支付的价格」压着两列，底下画着一截比它长的横线：是一个名字，不照两列的位置切开。"""
    name = "于交易所就每股股份支付的价格"
    heads = chars("回购", 0, 100, right=180) + chars(name, 215, 100)
    assert _buy_backs(heads, rules=[(103, 205, 365)]) == [
        "月份", "回购 股份数目", f"{name} 最高价", f"{name} 最低价", "总代价"]


@pytest.mark.parametrize(("rights", "names", "edges"), [
    ((200, 300, 382), ("普通股数目", "库存股数目", "（计入其他储备）"), (200, 300, 382)),  # 括号里的是下一列的
    ((200, 300, 374), ("股份数目", "最高价（港元）", "最低价（港元）"), (200, 305, 379))])  # 后括号的右半边是空的
def test_names_almost_touching_are_cut_where_each_ends_over_its_figures(rights, names, edges):
    """两列的名字挨着，中间的缝只比字距宽一点：前后两截的右边各和一列数对齐，就从那里切开。"""
    found = [c for name, edge in zip(names, edges, strict=True) for c in chars(name, 0, 100, right=edge)]
    found += (row(120, "年初", "1,391", "12,345", "26,145", rights=rights)
              + row(136, "年末", "1,342", "10,117", "19,872", rights=rights))
    assert table_of(found).rows[0] == ["", *names]


def test_note_numbers_with_a_letter_are_cut_between_columns():
    """「（附注20）（附注18(d)）（附注21）」连成一截：括号里又有括号的也是一个附注号，一列一个。"""
    rights = (200, 262, 330)
    notes = [c for text, x in (("（附注20）", 150), ("（附注18(d)）", 200), ("（附注21）", 265))
             for c in chars(text, x, 114)]
    found = (row(100, "", "银行借款", "公司款项", "应付债券", rights=rights) + notes
             + row(130, "年初", "1,391,220", "2,210", "26,145,300", rights=rights)
             + row(146, "年末", "1,342,870", "1,117", "19,872,410", rights=rights))
    assert table_of(found).rows[0] == ["", "银行借款 （附注20）", "公司款项 （附注18(d)）", "应付债券 （附注21）"]


def test_a_date_folded_in_the_middle_of_a_name_belongs_to_that_column_only():
    """「2024年 | 5月31日 | （完成日期）至 | 12月31日期间」一列折成四行，正好压在三列正当中：不管左右两列。"""
    rights = (190, 280, 370)
    found = (chars("2024年", 0, 72, right=280) + chars("5月31日", 0, 86, right=280)
             + chars("（完成日期）至", 0, 100, right=280)
             + row(114, "", "2025年", "12月31日期间", "2025年", rights=rights)
             + row(130, "收入", "13,912", "22,105", "26,145", rights=rights)
             + row(146, "成本", "13,428", "11,171", "19,872", rights=rights))
    assert table_of(found).rows[0] == ["", "2025年", "2024年 5月31日 （完成日期）至 12月31日期间", "2025年"]


def test_a_gap_wider_than_the_others_parts_two_names():
    """「发售相关的 按公允价值计」：字框很高，缝不到字框的一半，可比别的字距宽出大半个字，是两列的名字。"""
    rights = (200, 290, 370)
    heads = chars("调整", 0, 100, right=200) + chars("发售相关的", 0, 100, right=290) + chars("按公允价值计", 296, 100)
    found = [replace(c, size=17) for c in heads + row(116, "", *["（附注）"] * 3, rights=(204, 294, 374))]
    found += row(136, "发行成本", "1,391", "–", "26,145", rights=rights)
    found += row(152, "收入", "1,342", "–", "19,872", rights=rights)
    assert table_of(found).rows[0] == ["", *(f"{name} （附注）" for name in ("调整", "发售相关的", "按公允价值计"))]


@pytest.mark.parametrize(("second", "joined"), [("（亏损）╱收益：", True), ("（二）不能重分类的：", False)])
def test_a_heading_longer_than_every_name_goes_on_in_brackets(second, joined):
    """「…重新分类至损益的其他全面」「（亏损）╱收益：」：比别的项目名都长的一行，下一行从括号写起，是同一个小标题。"""
    first = "可于后续期间重新分类至损益的其他全面"
    found = (row(100, "", "2025年", "2024年") + row(120, "年内溢利", "12,079", "8,495") + chars(first, 50, 140)
             + chars(second, 56, 156) + row(172, "汇兑差额", "(340)", "1,835"))
    whole = [first + second] if joined else [first, second]
    assert [r[0] for r in table_of(found).rows] == ["", "年内溢利", *whole, "汇兑差额"]


def test_words_set_so_tight_that_the_letters_overlap_keep_their_spaces():
    """安踏年报的英文名字：字母压着字母，空格两边的字母刚好挨上。照空格两边比字母之间宽来认。"""
    names, found, x = "由W Family Trust及FILA KIDS持有", [], 50.0
    for char in chars(names, 0, 100):
        wide, step = (7.0, 2.8 if char.c == " " else 4.0) if char.c.isascii() else (10.0, 10.0)
        found.append(replace(char, x0=x, x1=x + wide, mid=x + wide / 2))
        x += step
    line, = to_lines(found)
    assert line.text == names


def test_letters_side_by_side_on_one_baseline_stay_on_one_line():
    """「每股A股价格」比旁边的「回购月份」低两点，里面的 A 又小一号：整个名字在一行里，不从 A 那里断成两行。"""
    found = chars("回购月份", 50, 97.7)
    for text, em in (("每股", 10), ("A", 9), ("股价格", 10)):
        found += chars(text, found[-1].x1 if found[-1].base == 100 else 200, 100, em=em)
    line, = to_lines(found)
    assert [s.text for s in line.segs] == ["回购月份", "每股A股价格"]


@pytest.mark.parametrize("bold", [True, False])
def test_bold_names_right_above_a_table_of_words_head_its_columns(bold):
    """全是字的表，第一道横线上面一列一截的粗体字是列名；不是粗体的认不出来，留在表外面。"""
    bands = [[["1"], ["有控制权的银行", "（保险公司除外）"], ["纳入并表范围。"]],
             [["2"], ["有控制权的保险公司"], ["不纳入并表范围，从", "资本中扣除。"]],
             [["3"], ["工商企业"], ["不纳入并表范围，但", "计算加权资产。"]]]
    columns, names = (50, 90, 250, 420), ["序号", "机构类别", "处理方法"]
    page = _ruled(bands, columns, [32, 32, 32])
    heads = [c for text, x in zip(names, columns, strict=False) for c in chars(text, x + 5, 84, em=8, bold=bold)]
    table, = grid_tables(replace(page, chars=heads + page.chars))[0]
    assert (table.rows[0] == names) is bold and len(table.rows) == 3 + bold


@pytest.mark.parametrize(("above", "x", "whole"), [
    ("基本工资、", 170, False), ("购回", 180, False), ("主要矿山或企业", 215, True)])
def test_a_name_over_one_column_is_told_from_a_title_over_the_table(above, x, whole):
    """「基本工资、」和底下的「补贴及」左边对齐，「购回」居中在「股份数目」上面：是那一列名字的头一行。
    比底下的列名宽、又居中在整张表上的，是表名。"""
    rights = (210, 320, 430)
    below = {"基本工资、": "补贴及", "购回": "股份数目"}.get(above, "权益")
    found = (chars(above, x, 100) + chars("名称", 50, 114) + chars(below, 170, 114)
             + chars("产量", 0, 114, right=320) + chars("净利润", 0, 114, right=430)
             + row(130, "甲", "100", "200", "300", rights=rights) + row(145, "乙", "110", "220", "330", rights=rights))
    names = table_of(found, right=430).rows[0]
    assert (above in names[0]) is whole and (above in names[1]) is not whole


@pytest.mark.parametrize("stray", ["无", "增2.5%"])
def test_an_answer_or_a_change_beside_the_names_is_not_a_name(stray):
    """上一行里居中的「无」、图上的「增2.5%」，和列名只错开半行：不进列名。"""
    found = (chars(stray, 170, 92) + row(100, "项目", "2025年", "2024年") + row(116, "收入", "200", "100")
             + row(131, "成本", "90", "50"))
    assert table_of(found).rows[0] == ["项目", "2025年", "2024年"]


def test_empty_brackets_between_two_rows_do_not_cut_the_table():
    """两行中间印着一对空括号「( )」：不算一行，表不从这里断开。"""
    found = (row(100, "", "2025年", "2024年") + row(116, "汇率变动的影响", "559", "(466)")
             + chars("(", 370, 125) + chars(")", 395, 125) + row(131, "现金净增加", "16,356", "5,511"))
    assert table_of(found).rows[1:] == [["汇率变动的影响", "559", "(466)"], ["现金净增加", "16,356", "5,511"]]


def test_an_audit_mark_printed_twice_is_one_header_line():
    """「（未经审核）（未经审核）」居中印在两个年份底下，字比两列数还宽。"""
    found = (row(100, "", "2026年", "2025年") + chars("（未经审核）（未经审核）", 285, 114)
             + row(130, "利息开支", "120", "98") + row(145, "合计", "150", "118"))
    assert [name.split()[0] for name in table_of(found).rows[0][1:]] == ["2026年", "2025年"]


def test_a_lone_bar_is_not_a_column():
    """「|」是画出来的分隔线，不是数，也不是字。"""
    line, = to_lines(row(100, "每股盈利", "0.20", "0.10") + chars("|", 340, 100))
    assert [s.text for s in line.segs] == ["每股盈利", "0.20", "0.10"]


def test_one_item_to_a_line_in_a_cell_is_kept_apart():
    """一格里一行一个区间、一行一个「董事」：隔开，不连成一串。"""
    page = _framed([["姓名", "职务", "任期"], ["王小明", "", ""]], (50, 200, 300, 400))
    page.hlines[-1] = (150, 50, 400)
    page.vlines[:] = [(x, 90, 150) for x in (50, 200, 300, 400)]
    page.chars += [c for text, x, base in (("董事", 205, 125), ("董事", 205, 138), ("2.21-4.49", 305, 125),
                                           ("1.64-24.14", 305, 138)) for c in chars(text, x, base)]
    table, = grid_tables(page)[0]
    assert table.rows[1] == ["王小明", "董事 董事", "2.21-4.49 1.64-24.14"]


# ---- 图和分成两半的版面 ------------------------------------------------------------------------


@pytest.mark.parametrize(("rows", "kept"), [
    # 折线图上一排数，左边没有名字：「实际税率 %」是图的名字
    ([["", "27.5", "26.7", "27.2", "28.6"]], False), ([["", "21", "20"], ["", "21", "21"]], False),
    ([["存货周转日数", "21", "20", "21"]], True)])
def test_a_row_of_figures_without_a_name_is_a_chart(rows, kept):
    table = Table(rows, 0, 0, 1, 0, (1, 2, 3, 4, 5), False, 1)
    assert is_chart(table) is not kept


def test_bars_labelled_with_their_years_are_read_as_one_column():
    """横着的柱子，长短不一，数跟着柱子走：前面写着年份的，一年一行，数都在一列里。"""
    found = [c for i, (year, figure, right) in enumerate((("2025", "10,131", 380), ("2024", "8,660", 340),
                                                          ("2023", "7,031", 300), ("2022", "4,748", 250)))
             for c in chars(year, 50, 100 + 20 * i) + chars(figure, 0, 100 + 20 * i, right=right)]
    table, = tables_in(spaced_tables(to_lines(found), 50, 400, []))
    assert table.rows[table.header_rows:] == [
        ["2025", "10,131"], ["2024", "8,660"], ["2023", "7,031"], ["2022", "4,748"]] and not is_chart(table)


def test_a_line_down_the_page_parts_it_in_two():
    """「财务表现」一页当中一条竖线，左右各说各的：先左后右。压着字、有横线穿过去的是表格里的线，不分。"""
    left = [chars(f"左边第{k}行说收入的事", 50, 100 + 60 * k) for k in range(8)]
    right = [chars(f"右边第{k}行说利润的事", 320, 100 + 60 * k) for k in range(8)]
    found = [c for pair in zip(left, right, strict=True) for part in pair for c in part]
    line = [(300, 80, 560)]
    assert [len(part) for part in halves(page_of(found, vlines=line), found)] == [80, 80]
    assert halves(page_of(found, vlines=line, hlines=[(200, 50, 550)]), found) == [found]
    across = found + chars("这一行从左边一直写到右边去了", 234, 130)
    assert halves(page_of(across, vlines=line), across) == [across]


# ---- 格子里写着字的表 --------------------------------------------------------------------------


def worded(*rows, columns=(50, 160, 270, 380, 470), gaps=()) -> list:
    """每一格从各列的左边排起，空着的不排；gaps 是每一行离上一行多远。"""
    base, found = 100.0, []
    for k, cells in enumerate(rows):
        base += (gaps[k] if k < len(gaps) else 14) if k else 0
        for x, cell in zip(columns, cells, strict=False):
            found += chars(cell, x, base) if cell else []
    return found


def test_a_loan_with_its_rate_in_words_keeps_its_columns():
    """「人民币64亿元 | 1年期LPR减0.25%」：金额前面带着币种，利率写成一句、还折成两行。原来碎成两张，两列并成一格。"""
    found = worded(
        ("", "本金金额", "年利率", "本金金额", "年利率"),
        ("人民币借款", "人民币64亿元", "1年期LPR", "人民币60亿元", "1年期LPR"), ("", "", "减0.25%", "", "减0.35%"),
        ("美元借款", "5亿美元", "SOFR+0.80%", "–", "–"), gaps=(0, 18))
    table, = spaced_tables(to_lines(found), 50, 560, [])
    assert table.rows == [
        ["", "本金金额", "年利率", "本金金额", "年利率"],
        ["人民币借款", "人民币64亿元", "1年期LPR减0.25%", "人民币60亿元", "1年期LPR减0.35%"],
        ["美元借款", "5亿美元", "SOFR+0.80%", "–", "–"]] and table.header_rows == 1


def test_who_holds_what_is_one_table():
    """董事持股：一个人几行，第二行起不写名字，两个人之间空开一截。"""
    found = worded(
        ("董事姓名", "公司名称", "身份", "股份数目", "百分比"),
        ("王小明先生", "本公司", "实益拥有人", "1,234,000(L)", "0.35%"),
        ("", "山野国际", "信托受益人", "900,000(L)", "1.20%"),
        ("李四女士", "本公司", "配偶权益", "56,000(L)", "0.02%"), gaps=(0, 18, 14, 24))
    table, = spaced_tables(to_lines(found), 50, 560, [])
    assert table.rows[1:] == [
        ["王小明先生", "本公司", "实益拥有人", "1,234,000(L)", "0.35%"],
        ["", "山野国际", "信托受益人", "900,000(L)", "1.20%"],
        ["李四女士", "本公司", "配偶权益", "56,000(L)", "0.02%"]]


def test_ticks_and_attendance_go_under_the_names():
    """哪位董事有哪项经验：格子里只有一个勾，有的是「18年」「5/6」。原来成了一串勾，看不出是谁的。"""
    names = ("王小明先生", "李四女士", "张三先生")
    found = row(100, "姓名", *names, rights=(250, 350, 450))
    said = [("年龄", "55", "61", "47"), ("任期", "18年", "4.5年", "3年"), ("会计及金融", "√", "", "√"),
            ("品牌管理", "", "√", ""), ("出席董事会会议", "6/6", "5/6", "6/6")]
    for k, (name, *cells) in enumerate(said):
        for cell, right in zip(cells, (250, 350, 450), strict=True):
            found += chars(cell, 0, 120 + 14 * k, right=right) if cell else []
        found += chars(name, 50, 120 + 14 * k)
    table, = spaced_tables(to_lines(found), 50, 460, [])
    assert table.rows == [["姓名", *names], *(list(line) for line in said)]


def test_a_table_of_words_alone_is_a_table():
    """公司、注册地、业务性质、取得方式：一个数也没有。各列有靠左排的、有靠右排的，业务性质写不下的往下折。"""
    names, rights = ("公司名称", "注册地", "业务性质", "取得方式"), (190, 330, 480)
    said = [("甲制冷设备有限公司", "佛山市", "空调制造", "设立"),
            ("乙电机有限公司", "芜湖市", "电机的制造和销售", "收购"), ("丙贸易有限公司", "新加坡", "出口贸易", "设立")]
    found = [c for k, cells in enumerate([names, *said])
             for c in row(100 + 14 * k + 10 * (k > 0) + 12 * (k > 2), cells[0], *cells[1:], rights=rights)]
    found += chars("及售后服务", 0, 150, right=330)
    table, = spaced_tables(to_lines(found), 50, 490, [])
    middle = ["乙电机有限公司", "芜湖市", "电机的制造和销售及售后服务", "收购"]
    assert table.rows == [list(names), list(said[0]), middle, list(said[2])] and table.header_rows == 1


@pytest.mark.parametrize("rows", [
    # 只有一行；几行对不齐
    [("电话", "传真", "邮箱"), ("甲公司的客服部", "乙公司的客服部", "丙公司的客服部")],
    [("甲", "乙", "丙"), ("一二三四", "一二", "一"), ("一", "一二三四五", "一二三"), ("一二", "一", "一二三四")]])
def test_words_that_do_not_line_up_are_not_a_table(rows):
    found = []
    for k, cells in enumerate(rows):
        for n, cell in enumerate(cells):
            found += chars(cell, 50 + 130 * n + (0 if len(rows) < 3 else (37 * k * (n + 1)) % 60), 100 + 14 * k)
    assert tables_in(spaced_tables(to_lines(found), 50, 490, [])) == []


def test_definitions_are_a_table_of_term_and_meaning():
    """释义：词折成两行（「「我们」或」「「本公司」」），解释也折成两行。原来两边的下半截接在一起，读着串了。"""
    found = chars("词汇", 50, 80) + chars("释义", 260, 80)
    said = [(100, "「审核委员会」", "董事会审核委员会"), (130, "「我们」或", "示例科技有限公司，于2014年在开曼群岛"),
            (175, "「董事」", "本公司董事"), (205, "「港元」", "香港法定货币港元")]
    for base, term, meaning in said:
        found += chars(term, 50, base) + chars("指", 220, base) + chars(meaning, 260, base)
    found += chars("「本公司」", 50, 145) + chars("注册成立的公司", 260, 145)
    table, = spaced_tables(to_lines(found), 50, 560, [])
    assert table.header_rows == 1 and table.rows == [
        ["词汇", "", "释义"], ["「审核委员会」", "指", "董事会审核委员会"],
        ["「我们」或「本公司」", "指", "示例科技有限公司，于2014年在开曼群岛注册成立的公司"],
        ["「董事」", "指", "本公司董事"], ["「港元」", "指", "香港法定货币港元"]]


def test_a_total_leaves_the_worded_column_empty():
    found = worded(
        ("借款人", "行业", "贷款金额", "占比%"), ("A", "交通运输业", "27,399", "0.38"),
        ("B", "租赁服务业", "24,999", "0.34"), ("合计", "", "52,398", "0.72"),
        gaps=(0, 18, 14, 24), columns=(50, 160, 300, 420))
    table, = spaced_tables(to_lines(found), 50, 560, [])
    assert table.rows[1] == ["A", "交通运输业", "27,399", "0.38"] and table.rows[-1] == ["合计", "", "52,398", "0.72"]


def test_a_folded_cell_goes_to_the_row_it_belongs_to():
    """几行隔得一样开：「1年至2年」没写满就到了底下一行，那半句说的是再底下那一行的「、2年至3年」。"""
    found = worded(
        ("单位", "余额", "性质", "账龄", "准备"),
        ("甲公司", "421,300", "代垫材料款", "1年至2年", "42,130"), ("", "", "", "1年以内、1年至2年"),
        ("乙公司", "139,095", "应收退税款", "、2年至3年", "13,909"),
        ("丙公司", "127,991", "代垫材料款", "2年至3年", "12,799"), gaps=(0, 18))
    table, = spaced_tables(to_lines(found), 50, 560, [])
    assert [row[3] for row in table.rows] == ["账龄", "1年至2年", "1年以内、1年至2年、2年至3年", "2年至3年"]


def test_a_folded_cell_close_below_its_row_stays_there():
    """「前5年：2.39%」自己换了行，没写满；离上一行近，还是上一行的。"""
    found = worded(
        ("发行人", "类别", "面值", "票面利率", "期限"),
        ("甲公司", "资本债券", "15,000", "前5年：2.24%", "10年"), ("", "", "", "后5年：3.24%（未行使赎回权）"),
        ("乙公司", "资本债券", "13,000", "前5年：2.35%", "10年"), ("", "", "", "后5年：3.35%（未行使赎回权）"),
        ("丙公司", "二级债券", "30,000", "3.69%", "15年"),
        gaps=(0, 18, 14, 19, 14, 19), columns=(50, 130, 210, 270, 470))
    table, = spaced_tables(to_lines(found), 50, 560, [])
    assert [row[3] for row in table.rows[1:]] == [
        "前5年：2.24%后5年：3.24%（未行使赎回权）", "前5年：2.35%后5年：3.35%（未行使赎回权）", "3.69%"]


def test_a_name_folded_in_two_does_not_end_the_table():
    """项目名折下来的「（以下简称甲银行）」离上一行近，别的行都隔得开：还是一张表。一样开的是小标题。"""
    found = worded(
        ("名称", "注册地", "业务性质", "持股比例", "注册资本"),
        ("甲人寿有限公司", "深圳", "人身保险", "99.54%", "36,002,643"),
        ("乙财产有限公司", "深圳", "财产保险", "99.55%", "21,000,000"),
        ("甲银行股份公司", "深圳", "银行", "49.56%", "19,405,918"), ("（下称甲银行）",),
        ("丙信托有限公司", "上海", "信托投资", "99.88%", "13,000,000"), gaps=(0, 24, 32, 32, 14, 32))
    table, = spaced_tables(to_lines(found), 50, 560, [])
    assert [row[0] for row in table.rows[1:]] == [
        "甲人寿有限公司", "乙财产有限公司", "甲银行股份公司（下称甲银行）", "丙信托有限公司"]


def test_the_sentence_above_is_not_part_of_the_names():
    """「于6月30日，余额如下：」伸到了写着字的那一列上面，也是正文。合计空着的几格再多也在这张表里。"""
    found = worded(
        ("于2026年6月30日，应付债券的余额列示如下：",), ("名称", "币种", "期限", "发行金额", "期末余额"),
        ("甲债01", "人民币", "5年", "2,000,000,000", "1,998,223,665"),
        ("甲债02", "人民币", "5年", "3,000,000,000", "2,998,201,180"), ("合计", "", "", "", "4,996,424,845"),
        gaps=(0, 24, 18, 14, 20), columns=(50, 130, 210, 300, 420))
    said, table = spaced_tables(to_lines(found), 50, 560, [])
    assert said.text.endswith("列示如下：") and table.rows[0] == ["名称", "币种", "期限", "发行金额", "期末余额"]
    assert table.rows[-1] == ["合计", "", "", "", "4,996,424,845"]


def test_numbers_inside_a_name_are_not_amounts():
    """在研药品表：「HER2」「CLDN18.2」是靶点，不是金额。照全是字的表排。"""
    found = worded(
        ("药品", "靶点", "适应症", "地区"), ("甲药", "HER2", "晚期胃癌", "中国"),
        ("乙药", "CLDN18.2", "实体瘤", "中国"), ("丙药", "DLL3", "2型糖尿病", "中国"),
        gaps=(0, 18), columns=(50, 160, 270, 420))
    table, = spaced_tables(to_lines(found), 50, 560, [])
    assert table.rows[1:] == [["甲药", "HER2", "晚期胃癌", "中国"], ["乙药", "CLDN18.2", "实体瘤", "中国"],
                              ["丙药", "DLL3", "2型糖尿病", "中国"]]


def test_a_raised_note_stays_with_its_word():
    """「持股比例」右上角小一号的「（注1）」：和前面的字一样长，也是它的脚注，不是另一行。"""
    line, = to_lines(chars("持股比例", 50, 100) + chars("（注1）", 50 + 4 * EM, 97.7, em=6))
    assert line.text == "持股比例（注1）"


def test_a_name_right_above_its_unit_is_one_columns():
    """「发行面值」底下是「（百万元）」，两边的「类别」「利率」各有名字：它管这一列，不管三列。"""
    found = worded(
        ("", "", "发行面值"), ("发行人", "类别", "（百万元）", "利率", "期限"),
        ("甲公司", "资本债券", "15,000", "2.24%", "10年"), ("乙公司", "二级债券", "13,000", "2.35%", "15年"),
        gaps=(0, 9, 18))
    table, = spaced_tables(to_lines(found), 50, 560, [])
    assert table.rows[0] == ["发行人", "类别", "发行面值 （百万元）", "利率", "期限"]


def test_a_name_over_two_columns_beside_other_names_covers_just_those():
    """「持股比例」印得比旁边折成两行的「表决权比例」高半行，底下是「直接 | 间接」：只管这两列。"""
    found = worded(
        ("名称", "注册地", "直接", "间接", "权比例", "注册资本"),
        ("甲人寿", "深圳", "99.54%", "–", "99.54%", "36,002,643"),
        ("乙财产", "深圳", "99.55%", "–", "99.55%", "21,000,000"),
        ("丙信托", "上海", "–", "99.88%", "99.88%", "13,000,000"), gaps=(0, 18), columns=(50, 130, 210, 270, 340, 430))
    found += chars("持股比例", 234, 88) + chars("表决", 340, 91)
    table, = spaced_tables(to_lines(found), 50, 560, [])
    assert table.rows[0] == ["名称", "注册地", "持股比例 直接", "持股比例 间接", "表决 权比例", "注册资本"]


def test_a_list_of_defined_terms_is_not_a_table_of_figures():
    """释义：「股份 | 指 | 每股面值1/120,000美元的普通股」，一条里碰巧有个数。上面一条不会被当成列名。"""
    found = worded(
        ("招股章程", "指", "本公司刊发的招股章程"), ("股份", "指", "面值1/120,000美元的普通股"),
        ("主板", "指", "联交所主板"), columns=(50, 160, 270))
    table, = spaced_tables(to_lines(found), 50, 560, [])
    assert table.header_rows == 0 and [row[0] for row in table.rows] == ["招股章程", "股份", "主板"]


def test_a_long_name_runs_over_the_empty_cells_beside_it():
    """「减：未摊销的发行成本」伸到了空着的「到期日」那一列上面：合计底下的几行还在这张表里。"""
    found = worded(
        ("发行日", "到期日", "发行地", "年利率", "2026年", "2025年"),
        ("08/08/2024", "12/08/2028", "香港", "2.00%", "35,000", "35,000"),
        ("09/08/2024", "13/08/2030", "上海", "2.10%", "15,000", "15,000"), ("总面值", "", "", "", "50,000", "50,000"),
        ("减：未摊销的发行成本", "", "", "", "(2)", "(3)"), ("账面余额", "", "", "", "49,998", "49,997"),
        gaps=(0, 18, 14, 25, 14, 25), columns=(50, 120, 190, 250, 330, 420))
    table, = spaced_tables(to_lines(found), 50, 560, [])
    assert table.rows[0] == ["发行日", "到期日", "发行地", "年利率", "2026年", "2025年"] and table.rows[-2:] == [
        ["减：未摊销的发行成本", "", "", "", "(2)", "(3)"], ["账面余额", "", "", "", "49,998", "49,997"]]


def test_a_column_may_fill_in_only_further_down():
    """「注」那一列前几行都空着，到「丙公司」才写着「2」：多出一列来，表没有断。"""
    found = worded(
        ("名称", "注", "注册地", "业务性质", "2026年", "2025年"),
        ("甲公司", "", "香港", "私募股权", "100%", "100%"), ("乙公司", "", "日本", "投资银行", "100%", "–"),
        ("丙公司", "2", "香港", "境外投资", "100%", "100%"),
        gaps=(0, 18, 24, 24), columns=(50, 130, 170, 250, 350, 450))
    table, = spaced_tables(to_lines(found), 50, 560, [])
    assert table.rows == [
        ["名称", "注", "注册地", "业务性质", "2026年", "2025年"], ["甲公司", "", "香港", "私募股权", "100%", "100%"],
        ["乙公司", "", "日本", "投资银行", "100%", "–"], ["丙公司", "2", "香港", "境外投资", "100%", "100%"]]


def test_an_amount_folded_under_its_currency_stays_in_the_cell():
    """「巴西雷亚尔」底下紧挨着「42.81亿元」，别的行都隔得开：是一格里的两截，名字也折了两回。"""
    found = worded(
        ("名称", "注册地", "实收资本", "业务", "持股比例"),
        ("甲租赁", "北京", "人民币110亿元", "租赁", "100%"), ("甲信托", "合肥", "人民币105亿元", "信托", "67%"),
        ("Jia Financial", "圣保罗", "巴西雷亚尔", "投资", "99.99%"), ("Holding", "", "42.81亿元"), ("Ltda.",),
        ("甲人寿", "上海", "人民币71亿元", "保险", "51%"), gaps=(0, 18, 24, 24, 12, 12, 24))
    table, = spaced_tables(to_lines(found), 50, 560, [])
    assert table.rows[3:] == [
        ["Jia Financial Holding Ltda.", "圣保罗", "巴西雷亚尔42.81亿元", "投资", "99.99%"],
        ["甲人寿", "上海", "人民币71亿元", "保险", "51%"]]


def test_a_cell_that_stops_at_to_goes_on_below():
    """各行隔得一样开：「2026年3月至」话没说完，接着底下的「2027年3月」。同一张表里说不准的那一处，照它也往下接。"""
    found = worded(
        ("名称", "到期日区间", "票面利率", "余额"), ("甲票据", "2027年7月", "2.80%", "2,013"), ("", "2026年3月至"),
        ("乙票据", "2027年3月", "1.25%", "7,733"), ("", "", "SOFR利率"), ("丙票据", "2028年2月", "加48个基点", "9,741"),
        gaps=(0, 18), columns=(50, 160, 270, 420))
    table, = spaced_tables(to_lines(found), 50, 560, [])
    assert table.rows[1:] == [
        ["甲票据", "2027年7月", "2.80%", "2,013"], ["乙票据", "2026年3月至2027年3月", "1.25%", "7,733"],
        ["丙票据", "2028年2月", "SOFR利率加48个基点", "9,741"]]


def test_an_indented_cell_goes_on_from_the_line_above():
    """「飞机、发动机及飞」底下的「行设备」缩进去了，别的行都从左边写起：是一句，归底下那一行。"""
    found = worded(
        ("出租方", "租赁资产", "租金", "利息"), ("甲集团", "土地、房屋", "210", "8"), ("", "飞机、发动机及飞"),
        ("乙租赁", "", "6,620", "825"), ("丙建设", "房屋", "175", "4"), ("丁机场", "房屋", "29", "3"),
        gaps=(0, 18), columns=(50, 160, 300, 420))
    found += chars("行设备", 170, 146)
    table, = spaced_tables(to_lines(found), 50, 560, [])
    assert [row[1] for row in table.rows[1:]] == ["土地、房屋", "飞机、发动机及飞行设备", "房屋", "房屋"]


def test_a_half_that_could_go_either_way_is_a_row_of_its_own():
    """上下都没写满、隔得一样开，说不准「行训练设备」是谁的：照原样单占一行，不猜。"""
    found = worded(
        ("出租方", "租赁资产", "租金", "利息"), ("甲集团", "飞机", "210", "8"), ("", "行训练设备"),
        ("乙租赁", "房屋", "6,620", "825"), ("丙建设", "土地、房屋及设备", "175", "4"),
        gaps=(0, 18), columns=(50, 160, 300, 420))
    table, = spaced_tables(to_lines(found), 50, 560, [])
    assert table.rows[1:4] == [
        ["甲集团", "飞机", "210", "8"], ["", "行训练设备", "", ""], ["乙租赁", "房屋", "6,620", "825"]]


def test_group_headings_and_indented_names_stay_in_the_table():
    """「核心一级资本」一行没有数，「其中：国内」缩进两格，「减：准备」没有注释：都还是这张表的行。"""
    found = worded(
        ("", "单位", "2026年", "2025年"), ("原油产量", "百万桶", "462.9", "476.4"), ("", "百万桶", "393.2", "395.2"),
        ("油气当量",), ("可销售天然气", "亿立方米", "2,746.1", "2,683.6"), ("减：自用", "", "(41.7)", "(42.7)"),
        gaps=(0, *[18] * 5), columns=(50, 200, 300, 420))
    found += chars("其中：国内", 70, 136)
    table, = spaced_tables(to_lines(found), 50, 560, [])
    assert table.rows[1:] == [
        ["原油产量", "百万桶", "462.9", "476.4"], ["其中：国内", "百万桶", "393.2", "395.2"], ["油气当量", "", "", ""],
        ["可销售天然气", "亿立方米", "2,746.1", "2,683.6"], ["减：自用", "", "(41.7)", "(42.7)"]]


def test_a_subtotal_without_a_name_is_a_row():
    """两行加起来的「214,770 | 198,990」没写项目名、紧接着印：是小计，后面的「减：减值准备」还在这张表里。"""
    found = worded(
        ("", "附注", "2026年", "2025年"), ("应收账款", "(a)", "114,770", "98,990"),
        ("应收票据", "(b)", "100,000", "100,000"),
        ("", "", "214,770", "198,990"), ("减：减值准备", "", "(417)", "(427)"), ("合计", "", "214,353", "198,563"),
        gaps=(0, 18, 14, 14, 14, 20), columns=(50, 200, 300, 420))
    table, = spaced_tables(to_lines(found), 50, 560, [])
    assert [row[0] for row in table.rows[1:]] == ["应收账款", "应收票据", "", "减：减值准备", "合计"]
    assert table.rows[3] == ["", "", "214,770", "198,990"]


def test_a_section_title_under_the_table_is_not_a_folded_row():
    """表底下的「(d) 未办妥产权证书的固定资产」是下一节的标题，不接到「四(31)」后面去。"""
    found = worded(
        ("", "附注", "期初", "折旧", "期末"), ("自有飞机", "四(31)", "2,033", "(145)", "1,888"),
        ("(d)", "未办妥产权证书的资产"),
        gaps=(0, 18, 28), columns=(50, 200, 330, 400, 470))
    table, title = spaced_tables(to_lines(found), 50, 560, [])
    assert table.rows[1:] == [["自有飞机", "四(31)", "2,033", "(145)", "1,888"]] and title.text.startswith("(d)")


def test_a_table_that_cannot_be_read_through_is_not_cut_in_two():
    """头两行排得进、后面一串行排不进的（项目名伸到了数那几列上面）：整张照老办法排，不断成两张。"""
    long = "其他综合收益中不能重分类进损益的各项金额税后净额"
    found = worded(
        ("", "附注", "2026年", "2025年"), ("营业收入", "三、1", "4,120", "3,980"),
        ("营业支出", "三、2", "(2,030)", "(1,960)"),
        *[(long, "", "", "") for _ in range(5)], gaps=(0, 18), columns=(50, 200, 400, 480))
    for k in range(5):
        found += chars(f"{k + 1}42", 400, 146 + 14 * k) + chars(f"{k + 3}17", 480, 146 + 14 * k)
    tables = tables_in(spaced_tables(to_lines(found), 50, 560, []))
    assert len(tables) == 1 and len(tables[0].rows) == 8


def test_names_over_the_middle_of_equal_groups_cover_them():
    """三层列名：「持股比例 | 表决权比例」「直接 | 间接」两回、「2026年 | 2025年」四回。在几列的当中就管那几列。"""
    found = worded(
        ("名称", "注册地", *["6月30日", "12月31日"] * 4),
        ("甲公司", "香港", *["100%", "100%"] * 4), ("乙公司", "日本", *["80%", "80%"] * 4),
        ("丙公司", "新加坡", *["70%", "70%"] * 4), gaps=(0, 18, 20, 20), columns=(40, 90, *range(140, 580, 54)))
    for k in range(8):
        found += chars(("2026年", "2025年")[k % 2], 146 + 54 * k, 86)
    for k in range(4):
        found += chars(("直接", "间接")[k % 2], 180 + 108 * k, 72)
    found += chars("持股比例", 224, 58) + chars("表决权比例", 435, 58)
    rules = [(75, 140 + 108 * k, 191 + 108 * k) for k in range(4)]
    table, = spaced_tables(to_lines(found), 40, 580, rules)
    assert table.rows[0] == ["名称", "注册地", *(
        f"{share} {way} {when}" for share in ("持股比例", "表决权比例") for way in ("直接", "间接")
        for when in ("2026年 6月30日", "2025年 12月31日"))]


def test_a_rate_goes_on_after_plus_or_minus():
    """各行隔得一样开、上下都写满了：「1年期LPR减」「SOFR加CAS加」话没说完，底下的「0.80%」接着它，不是又一行。"""
    found = worded(
        ("", "金额", "年利率", "金额", "年利率"),
        ("人民币借款", "人民币608亿元", "1年期LPR减", "–", "–"), ("", "", "0.65%至加0.15%"),
        ("港元借款", "124亿港元", "HIBOR加", "62亿港元", "HIBOR加0.25%"), ("", "", "0.25%至0.60%"),
        ("美元借款", "69亿美元", "SOFR加CAS加", "134亿美元", "SOFR加CAS加"), ("", "", "0.80%", "", "0.80%"),
        ("日圆借款", "1.70亿日圆", "0.11%至1.73%", "3.34亿日圆", "0.11%至1.73%"), gaps=(0, 18, *[16] * 6))
    table, = spaced_tables(to_lines(found), 50, 560, [])
    assert table.rows[1:] == [
        ["人民币借款", "人民币608亿元", "1年期LPR减0.65%至加0.15%", "–", "–"],
        ["港元借款", "124亿港元", "HIBOR加0.25%至0.60%", "62亿港元", "HIBOR加0.25%"],
        ["美元借款", "69亿美元", "SOFR加CAS加0.80%", "134亿美元", "SOFR加CAS加0.80%"],
        ["日圆借款", "1.70亿日圆", "0.11%至1.73%", "3.34亿日圆", "0.11%至1.73%"]]


def test_a_total_standing_apart_is_a_row():
    """两批票据底下空开一截的「24.50亿美元」是一共多少，不接到「7亿美元」后面；表末尾的「人民币150亿元」也留在表里。"""
    found = worded(
        ("", "金额", "年利率", "到期时间"), ("2036年美元票据", "17.50亿美元", "5.00%", "2036年"),
        ("2046年美元票据", "7.00亿美元", "5.60%", "2046年"), ("", "24.50亿美元"),
        ("2036年人民币票据", "人民币110亿元", "2.50%", "2036年"),
        ("2056年人民币票据", "人民币40亿元", "3.10%", "2056年"),
        ("", "人民币150亿元"), gaps=(0, 24, 17, 30, 33, 17, 30), columns=(50, 170, 300, 420))
    table, = spaced_tables(to_lines(found), 50, 560, [])
    assert [row[:2] for row in table.rows[2:]] == [
        ["2046年美元票据", "7.00亿美元"], ["", "24.50亿美元"], ["2036年人民币票据", "人民币110亿元"],
        ["2056年人民币票据", "人民币40亿元"], ["", "人民币150亿元"]]


def test_a_name_and_its_reason_folded_together_stay_with_their_row():
    """项目名和原因两格一起折成两行，行距都一样：「流量净额 | 收到的现金增加」是上一行没写完的。"""
    found = worded(
        ("项目", "2026年", "2025年", "变动", "原因"),
        ("投资活动产生的现金", "(5,120)", "(4,980)", "2.81%", "本期购建固定资产支出"), ("流量净额", "", "", "", "增加"),
        ("筹资活动产生的现金", "3,410", "2,870", "18.82%", "本期取得借款收到的现"), ("流量净额", "", "", "", "金增加"),
        gaps=(0, 18, 16, 16, 16), columns=(50, 170, 240, 310, 380))
    table, = spaced_tables(to_lines(found), 50, 560, [])
    assert [(row[0], row[-1]) for row in table.rows[1:]] == [
        ("投资活动产生的现金流量净额", "本期购建固定资产支出增加"),
        ("筹资活动产生的现金流量净额", "本期取得借款收到的现金增加")]


def test_a_name_begun_on_the_line_above_its_figures():
    """「其他综合收益中不能重分类进」写满了，数在底下「损益的项目」那一行上：是一个名字，不是小标题。"""
    found = worded(
        ("", "附注", "2026年", "2025年"), ("净利润", "(a)", "4,120", "3,980"), ("其他综合收益中不能重分类进",),
        ("损益的项目", "(b)", "214", "198"), ("将重分类进损益的项目", "(c)", "(35)", "17"),
        ("综合收益总额", "", "4,299", "4,195"),
        gaps=(0, 18, 20, 12, 20, 20), columns=(50, 200, 300, 420))
    table, = spaced_tables(to_lines(found), 50, 560, [])
    assert [row[0] for row in table.rows[1:]] == [
        "净利润", "其他综合收益中不能重分类进损益的项目", "将重分类进损益的项目", "综合收益总额"]
    assert table.rows[2] == ["其他综合收益中不能重分类进损益的项目", "(b)", "214", "198"]


def test_the_middle_of_three_columns_is_not_a_name_over_all_three():
    """「跌价准备/减 | 值准备」折成两行，头一行正在三列的当中：是当中那一列的名字，两边两列不带它。"""
    names, rights = ("账面余额", "值准备", "账面价值"), (170, 245, 310, 390, 465, 530)
    found = chars("（千元）", 50, 124)
    found += row(150, "原材料", *"7,102,224 1,990,567 5,111,657 3,483,662 1,138,785 2,344,877".split(), rights=rights)
    found += row(168, "在产品", *"5,828,537 1,563,650 4,264,887 8,166,867 1,989,613 6,177,254".split(), rights=rights)
    for k, year in enumerate(("2025年", "2024年")):
        found += chars(year, 0, 100, right=230 + 220 * k) + chars("跌价准备/减", 0, 112, right=245 + 220 * k)
        for name, right in zip(names, rights[3 * k:], strict=False):
            found += chars(name, 0, 124, right=right)
    table, = spaced_tables(to_lines(found), 50, 560, [(103, 118, 312), (103, 338, 532)])
    assert table.rows[0] == ["（千元）", *(
        f"{year} {name}" for year in ("2025年", "2024年") for name in ("账面余额", "跌价准备/减 值准备", "账面价值"))]


def test_a_unit_under_one_name_of_two_is_that_columns():
    """「零售店数量 | 零售店收入」底下的「（人民币千元）」伸到两列当中：说的是收入，不是整张表，数量不按千元算。"""
    found = worded(
        ("城市等级", "零售店数量", "零售店收入", "零售店数量", "零售店收入"), ("一线城市",), ("二线城市",),
        gaps=(0, 54, 18), columns=(50, 160, 230, 330, 400))
    for k, rows in enumerate((("91", "323,831", "63", "165,964"), ("64", "197,930", "40", "88,910"))):
        for right, cell in zip((210, 280, 380, 450), rows, strict=True):
            found += chars(cell, 0, 154 + 18 * k, right=right)
    found += chars("（人民币千元）", 212, 118) + chars("（人民币千元）", 382, 118)
    table, = spaced_tables(to_lines(found), 50, 560, [])
    assert table.rows[0] == ["城市等级", *["零售店数量", "零售店收入 （人民币千元）"] * 2]


def test_a_cell_folded_in_three_is_one_cell():
    """「已背书转让并附追索｜权、质押用于开立应｜付票据」：前两截都写满了，末一截居中、短，看着像缩进去的。

    是一句话，归底下那一行，头一截不是上一行「附注五、1」没写完的。
    """
    found = worded(
        ("项目", "账面余额", "账面价值", "受限类型", "受限情况"), ("货币资金", "911,821", "911,821", "附注五、1"),
        ("应收票据", "391,939", "391,939", "质押"), ("应收账款", "473,936", "467,691", "质押"),
        ("固定资产", "194,315", "96,417", "抵押"), ("在建工程", "163,330", "163,330", "抵押"),
        gaps=(0, 18, 39, 14, 14, 14), columns=(50, 130, 210, 290, 385))
    for text, base in (("附注五、1", 118), ("已背书转让并附追索", 132), ("权、质押用于开立应", 145), ("付票据", 157),
                       ("质押用于借款", 171), ("抵押用于借款", 185), ("抵押用于借款", 199)):
        found += chars(text, 425 - width_of(text) / 2, base)
    table, = spaced_tables(to_lines(found), 50, 560, [])
    assert [row[-1] for row in table.rows[1:]] == [
        "附注五、1", "已背书转让并附追索权、质押用于开立应付票据", "质押用于借款", "抵押用于借款", "抵押用于借款"]


def test_names_and_counts_side_by_side_go_on_to_the_last_row():
    """省市和家数三组并排，名字居中：「黑龙江」比「北京」伸出去一点，最后一行只剩「广西 | 1」，都还是这张表的。"""
    found = []
    for x in (92, 262, 432):
        found += chars("省市", x - 10, 100) + chars("家数", x + 58, 100)
    rows = "北京 贵州 内蒙古", "上海 海南 宁夏", "广东 河北 山东", "黑龙江 湖南 四川", "安徽 江苏 天津", "广西"
    for base, names in zip(range(120, 240, 20), rows, strict=True):
        for x, name in zip((92, 262, 432), names.split(), strict=False):
            found += chars(name, x - width_of(name) / 2, base) + chars("1", x + 65, base)
    table, = spaced_tables(to_lines(found), 50, 560, [])
    assert table.rows[4:] == [
        ["黑龙江", "1", "湖南", "1", "四川", "1"], ["安徽", "1", "江苏", "1", "天津", "1"],
        ["广西", "1", "", "", "", ""]]


def test_two_halves_that_make_up_a_row_are_one():
    """行距都一样，「增值税 | 按税法规定计算的销项税额，扣除」和底下「当期允许抵扣的进项税额 | 6%、9%」合起来是一行：

    上下两行自己都写全了，数在后半截。
    """
    found = worded(
        ("税种", "计税依据", "税率"), ("企业所得税", "应纳税所得额", "15%、25%"),
        ("增值税", "按税法规定计算的销项税额，扣除"), ("", "当期允许抵扣的进项税额", "6%、9%"),
        ("城市维护建设税", "实际缴纳的增值税额", "5%、7%"), ("教育费附加", "实际缴纳的增值税额", "3%、2%"),
        columns=(50, 150, 340))
    table, = spaced_tables(to_lines(found), 50, 560, [])
    assert table.rows[2:4] == [
        ["增值税", "按税法规定计算的销项税额，扣除当期允许抵扣的进项税额", "6%、9%"],
        ["城市维护建设税", "实际缴纳的增值税额", "5%、7%"]]


def test_the_names_of_the_next_table_add_no_column():
    """紧接着的下一张表，「本年增加」落在「附注」和「2025年」那几个数中间：上一张表不多出一列空的来。"""
    found = chars("附注", 250, 100) + chars("12月31日", 0, 100, right=406) + chars("12月31日", 0, 100, right=536)
    for base, name, note, *cells in (
            (118, "应付短期薪酬", "(a)", "5,096", "5,068"), (134, "离职后福利", "(b)", "671", "710"),
            (150, "辞退福利", "", "1", "1"), (178, "合计", "", "5,768", "5,779")):
        found += row(base, name, *cells, rights=(406, 533)) + chars(note, 250, base)
    found += chars("(a) 短期薪酬", 50, 203)
    for right, name in ((309, "2024年12月31日"), (375, "本年增加"), (442, "本年减少"), (539, "2025年12月31日")):
        found += chars(name, 0, 228, right=right)
    found += row(258, "工资和薪金", "173", "101,291", "(101,291)", "173", rights=(309, 375, 445, 539))
    table = tables_in(spaced_tables(to_lines(found), 50, 560, []))[0]
    assert table.rows == [
        ["", "附注", "12月31日", "12月31日"], ["应付短期薪酬", "(a)", "5,096", "5,068"],
        ["离职后福利", "(b)", "671", "710"], ["辞退福利", "", "1", "1"], ["合计", "", "5,768", "5,779"]]


def test_the_second_line_of_the_names_is_not_a_row():
    """「附注 | 6月30日千元 | 12月31日千元」排得和一行数一样，写的是日期和单位，还是列名。"""
    found = worded(
        ("", "", "2026年", "2025年"), ("", "附注", "6月30日千元", "12月31日千元"), ("资产",),
        ("厂房及设备", "6", "4,567,890", "4,321,000"), ("商誉", "7", "88,000", "88,000"),
        gaps=(0, 14, 24, 18), columns=(50, 200, 300, 420))
    table, = spaced_tables(to_lines(found), 50, 560, [])
    assert table.rows[0] == ["", "附注", "2026年 6月30日千元", "2025年 12月31日千元"] and table.header_rows == 1
    assert table.rows[1:3] == [["资产", "", "", ""], ["厂房及设备", "6", "4,567,890", "4,321,000"]]


def test_a_change_in_points_is_still_a_figure():
    """「下降0.61个百分点」写成字，那一列还是数：照老办法排成一张，「按行业划分：」留在表里。"""
    found = worded(
        ("", "金额", "毛利率", "毛利率变动"), ("毛利合计", "41,048", "13.32%", "下降0.61个百分点"), ("按行业划分：",),
        ("物流", "39,582", "13.13%", "下降0.73个百分点"), ("其他", "1,465", "21.79%", "上升5.65个百分点"),
        gaps=(0, 18, 18, 18), columns=(50, 200, 280, 360))
    table, = spaced_tables(to_lines(found), 50, 460, [])
    assert [cells[0] for cells in table.rows] == ["", "毛利合计", "按行业划分：", "物流", "其他"]
    assert table.rows[3] == ["物流", "39,582", "13.13%", "下降0.73个百分点"]


def _with_a_tall_box(source: bytes) -> bytes:
    """字库里写的上下界比字大两三倍。"""
    tall = b"/Descent -1000/Ascent 1800/FontBBox[-1000 -1000 2900 1800]"
    return source.replace(b"/BaseFont/Helvetica", b"/BaseFont/Helvetica/FontDescriptor<</Type/FontDescriptor/FontName"
                          b"/Helvetica/Flags 32/ItalicAngle 0/CapHeight 700/StemV 80" + tall + b">>")


def test_squashed_type_is_measured_as_it_is_printed():
    """顺丰的年报：字横着压到六成，字库里写的上下界又比字大两三倍。字号照压扁以后的面积算，高照竖着的算。"""
    source = _pdf([[("(4,321)", 50, 120)]], lay=lambda text, x, top: (0.6, 0, 0, 1, x, 842 - top))
    page = read_page(pdfium.PdfDocument(_with_a_tall_box(source)), 0)
    assert {round(char.em, 1) for char in page.chars} == {7.7} and {round(char.size) for char in page.chars} == {12}


def test_gaps_between_squashed_words_are_measured_by_their_width():
    """压扁了印的两列挨得近（顺丰的「证券品种 | 证券代码」）：当中空着一个半字宽，不到一个字高。"""
    source = _pdf([[("Name", 50, 120), ("Code", 78, 120)]], lay=lambda text, x, top: (0.6, 0, 0, 1.2, x, 842 - top))
    line, = to_lines(read_page(pdfium.PdfDocument(_with_a_tall_box(source)), 0).chars)
    assert [seg.text for seg in line.segs] == ["Name", "Code"]


def test_a_word_folded_in_one_column_is_not_the_name_of_two_groups():
    """「宣告发放」底下是「现金股利」，正好印在整张表的当中；上面一行已经分了「本年增减变动」「减值准备」两组。"""
    rights = tuple(range(150, 535, 48))
    names = ("年初余额", "新增投资", "损益调整", "其他变动", "现金股利", "折算差额", "年末余额", "本年计提", "年末准备")
    found = chars("本年增减变动", 270, 80) + chars("减值准备", 470, 80) + chars("宣告发放", 0, 94, right=342)
    found += row(108, "", *names, rights=rights)
    for k, name in enumerate(("甲公司", "乙公司", "丙公司")):
        found += row(126 + 14 * k, name, *(f"{n + 2},{k}4{n}" for n in range(9)), rights=rights, x=40)
    table, = tables_in(spaced_tables(to_lines(found), 40, 540, [(84, 170, 390), (84, 450, 534)]))
    assert [name.split()[-2:] for name in table.rows[0] if "宣告发放" in name] == [["宣告发放", "现金股利"]]


def test_a_note_number_under_one_name_does_not_spread_that_name():
    """「一年内到期 | 的应付债券 | （附注四）」折成三行，最底下一行只有这一列有字，再底下是整个表头的横线。"""
    rights = (200, 300, 400, 500)
    found = (chars("一年内到期", 0, 86, right=400) + chars("（附注四）", 0, 114, right=400)
             + row(100, "", "年初余额", "本年发行", "的应付债券", "年末余额", rights=rights))
    for k, name in enumerate(("第一期债券", "第二期债券", "第三期债券")):
        found += row(134 + 14 * k, name, f"4,75{k}", f"1,20{k}", f"74{k}", f"3,84{k}", rights=rights)
    table, = tables_in(spaced_tables(to_lines(found), 50, 510, [(120, 50, 500)]))
    assert table.rows[0][1:] == ["年初余额", "本年发行", "一年内到期 的应付债券 （附注四）", "年末余额"]


GUARANTEES = [("甲机场有限公司", "2020/3/24", "3,500,000", "432", "连带责任担保", ("2021/12/1-", "2025/12/21"), "是"),
              ("乙机场有限公司", "2020/3/24", "3,500,000", "45,779", "连带责任担保", ("2021/12/3-", "2055/4/29"), "否"),
              ("丙机场有限公司", "2020/3/24", "3,500,000", "221", "连带责任担保", ("2022/1/1-", "2055/4/29"), "否"),
              ("丁机场有限公司", "2020/3/24", "3,500,000", "23,000", "连带责任担保", ("2022/1/4-", "2055/4/29"), "否")]
GUARANTEE_NAMES = ("担保对象名称", "披露日期", "担保额度", "担保金额", "担保类型", "担保期", "履行完毕")


def _guarantees() -> list:
    """顺丰的担保表：标题居中压在整张表上面，担保期折成两行。"""
    lefts = (50, 135, 0, 0, 325, 400, 500)
    found = chars("公司对子公司的担保情况", 240, 100)
    for k, cells in enumerate([GUARANTEE_NAMES, *GUARANTEES]):
        base = 125 if not k else 115 + 35 * k
        for n, cell in enumerate(cells):
            for step, part in enumerate(cell if isinstance(cell, tuple) else (cell,)):
                right = {2: 240, 3: 310}.get(n)
                found += chars(part, lefts[n], base + 14 * step, right=right, em=8 if k else 10)
    return found


def test_the_title_over_a_whole_table_is_not_in_every_column_name():
    """「公司对子公司的担保情况」是标题，留在表外面。底下紧跟着一行两个数的合计，也不把上面几行当成它的列名。"""
    total = chars("报告期内审批的额度合计", 50, 285) + chars("1,000", 0, 285, right=240)
    total += chars("报告期内实际发生额合计", 260, 285) + chars("23,000", 0, 285, right=545)
    for found in (_guarantees(), _guarantees() + total):
        title, table = spaced_tables(to_lines(found), 50, 545, [])[:2]
        assert title.text == "公司对子公司的担保情况" and table.rows[0] == list(GUARANTEE_NAMES)
        assert [row[5] for row in table.rows[1:5]] == ["".join(cells[5]) for cells in GUARANTEES]


def test_rows_beside_an_empty_merged_cell_are_not_stacked_column_names():
    """伊利的环保表翻到下一页：头四行右边那一格并着（网址写在上一页），空着。「9 10 11 12」原来并成了一行。"""
    rows = [("9", "甲工厂"), ("10", "乙工厂"), ("11", "丙工厂"), ("12", "丁工厂"), ("13", "戊工厂")]
    found = [c for k, cells in enumerate(rows) for text, x in zip(cells, (55, 95), strict=True)
             for c in chars(text, x, 104 + 20 * k)] + chars("http://example.com/index", 305, 184)
    short, whole = [(90 + 20 * k, 50, 300) for k in range(1, 4)], [(y, 50, 545) for y in (90, 170, 190)]
    page = page_of(found, hlines=short + whole, vlines=[(x, 90, 190) for x in (50, 90, 300, 545)])
    table, = grid_tables(page)[0]
    assert table.rows == [[*cells, ""] for cells in rows[:4]] + [[*rows[4], "http://example.com/index"]]


def test_columns_named_by_how_long_are_not_a_row_of_figures():
    """银行按期限分的表：「3个月 | 3个月至 | 1年至 | 5年」底下是「以内 | 1年 | 5年 | 以上」，第二行不是数。"""
    rights = (220, 320, 420, 520)
    found = row(100, "", "3个月", "3个月至", "1年至", "5年", rights=rights)
    found += row(113, "", "以内", "1年", "5年", "以上", rights=rights)
    for k, name in enumerate(("客户存款", "同业存款", "应付债券")):
        found += row(133 + 16 * k, name, f"5{k},120", f"4{k},330", f"3{k},004", f"1{k},562", rights=rights)
    table, = tables_in(spaced_tables(to_lines(found), 50, 530, []))
    assert table.rows[0][1:] == ["3个月 以内", "3个月至 1年", "1年至 5年", "5年 以上"] and len(table.rows) == 4


def test_names_stacked_over_figures_are_not_a_table_of_words():
    """每一列的名字折成三四行，一行一格不空；底下紧跟着一行行的数。这几行是列名，不是一张全是字的表。"""
    rights = (200, 310, 420, 530)
    stacked = [("电商业务", "广告业务", "直播业务", "游戏业务"), ("截至期末", "截至期末", "截至期末", "截至期末"),
               ("九个月内", "九个月内", "九个月内", "九个月内"), ("实际收入", "实际收入", "实际收入", "实际收入")]
    found = [c for k, names in enumerate(stacked) for c in row(100 + 13 * k, "", *names, rights=rights)]
    for k, name in enumerate(("中国内地", "其他地区")):
        found += row(160 + 16 * k, name, f"5{k},120", f"4{k},330", f"3{k},004", f"1{k},562", rights=rights)
    table, = tables_in(spaced_tables(to_lines(found), 50, 540, []))
    assert [line[0] for line in table.rows] == ["", "中国内地", "其他地区"]


def test_the_upper_half_of_a_table_of_figures_is_not_a_table_of_words():
    """「同比」一列写着「+3.9（10.1%）」，不算数；往下一行没写项目名，这一列又只有「+0.5」。前面几行别单算一张表。"""
    rights = (260, 360, 480)
    found = row(100, "", "2024", "2025", "同比", rights=rights)
    for k, name in enumerate(("交付量", "成交均价", "研发费用", "销售费用")):
        found += row(120 + 16 * k, name, f"3{k}.7", f"4{k}.6", f"+{k + 3}.9（10.{k}%）", rights=rights)
    found += row(186, "", "82", "82.5", "+0.5", rights=rights)
    found += row(202, "净利润", "47.4", "61.5", "+14.1", rights=rights)
    table, = tables_in(spaced_tables(to_lines(found), 50, 490, []))
    assert [line[1] for line in table.rows] == ["2024", "30.7", "31.7", "32.7", "33.7", "82", "47.4"]


def test_the_first_column_of_a_table_of_words_may_have_no_name():
    """「 | 注册地 | 业务性质 | 取得方式」：头一列写着公司，没有列名。一多半的列是数的，照数来认行，不走这里。"""
    said = [("甲制冷设备有限公司", "佛山市", "空调制造", "设立"), ("乙电机有限公司", "芜湖市", "电机制造", "收购"),
            ("丙贸易有限公司", "新加坡", "出口贸易", "设立"), ("丁投资有限公司", "深圳市", "投资控股", "设立")]
    found = [c for k, cells in enumerate([("", "注册地", "业务性质", "取得方式"), *said])
             for c in row(100 + 16 * k, cells[0], *cells[1:], rights=(230, 340, 480))]
    table, = tables_in(spaced_tables(to_lines(found), 50, 490, []))
    assert table.rows == [["", "注册地", "业务性质", "取得方式"], *map(list, said)]


BONDS = [("一期美元债", "美元", "700,000", "2020年2月20日", "4,897,060", "2.88%"),
         ("二期美元债", "美元", "400,000", "2021年11月17日", "2,798,320", "2.38%"),
         ("三期美元债", "美元", "300,000", "2021年11月17日", "2,098,740", "3.00%"),
         ("一期票据", "人民币", "500,000", "2024年7月18日", "500,000", "2.30%")]


def test_rows_of_dates_are_not_the_names_of_the_rows_below():
    """「《乙游》 | 角色扮演 | 2015年9月」写着日期，底下那一列也全是日期：它是表里的一行，不是列名。"""
    games = [("《甲游》", "角色扮演", "2013年7月"), ("《乙游》", "角色扮演", "2015年9月"),
             ("《丙游》", "策略", "2015年10月"), ("《丁游》", "对抗竞技", "2016年5月"),
             ("《戊游》", "卡牌", "2016年9月"), ("《己游》", "休闲竞技", "2017年11月")]
    found = [c for k, game in enumerate(games) for c in chars(game[0], 50, 100 + 14 * k)
             + chars(game[1], 200, 100 + 14 * k) + chars(game[2], 340, 100 + 14 * k)]
    table, = tables_in(spaced_tables(to_lines(found), 50, 420, []))
    assert table.rows == [list(game) for game in games] and not table.header_rows


def test_a_unit_goes_to_the_column_of_amounts_it_is_printed_under():
    """「（千元）」在「面值」底下、「（折合人民币）」在「发行金额」底下。两行列名隔得和各行一样开，也是一起的。"""
    names = ("债券名称", "币种", "面值", "发行日期", "发行金额", "票面利率")
    rights = (175, 250, 340, 450, 530)
    found = row(100, names[0], *names[1:], rights=rights)
    found += chars("（千元）", 0, 121, right=250) + chars("（折合人民币）", 0, 121, right=450)
    for k, cells in enumerate(BONDS):
        found += row(142 + 21 * k, cells[0], *cells[1:], rights=rights)
    table, = tables_in(spaced_tables(to_lines(found), 50, 540, []))
    assert table.rows[0] == [*names[:2], "面值 （千元）", names[3], "发行金额 （折合人民币）", names[5]]
    assert table.rows[1:] == [list(cells) for cells in BONDS]


def test_a_bullet_stays_with_its_words_in_a_table():
    """「• 完善内控」：圆点和后面的字隔着大半个字，还是一格里的话，不自己占一列。"""
    said = [("品牌风险", "监测舆情", "声誉受损"), ("供应风险", "分散采购", "交期延误"),
            ("合规风险", "完善内控", "受到处罚")]
    found = row(100, "主要风险", "应对措施", "可能影响", rights=(300, 480), bold=True)
    for k, (name, measure, effect) in enumerate(said):
        base = 120 + 18 * k
        found += chars(name, 50, base) + chars("•", 246, base) + chars(measure, 258, base)
        found += chars(effect, 440, base)
    table, = tables_in(spaced_tables(to_lines(found), 50, 490, []))
    assert [re.sub(r"\s", "", line[1]) for line in table.rows[1:]] == ["•监测舆情", "•分散采购", "•完善内控"]
    assert {len(line) for line in table.rows} == {3}


def test_a_list_of_holders_with_numbers_is_one_table():
    """前十名股东：头一列是序号，名字折下来的半句和名字对齐，在序号右边；股份类别靠右排，也折成两行。一个股东一行。"""
    names = ("序号", "股东名称", "股东性质", "持股数（股）", "比例(%)", "股份类别", "增减（股）")
    said = [("1", "示例结算（代理人）", "境外法人", "4,555,881,803", "18.06", "无限售", "-50,776"),
            ("2", "示例轮船有限公司", "国有法人", "3,289,470,337", "13.04", "有限售", "–"),
            ("3", "示例保险股份有限公司-", "境内法人", "1,574,729,111", "6.24", "有限售", "–"),
            ("4", "示例甲乙投资发展有限公司", "国有法人", "1,258,949,171", "4.99", "有限售", "–")]
    folded = [("", "有限公司", "", "", "", "条件H股", ""), ("", "", "", "", "", "条件A股", ""),
              ("", "传统保险产品", "", "", "", "条件A股", ""), ("", "", "", "", "", "条件A股", "")]
    lines, found = [names, *(line for pair in zip(said, folded, strict=True) for line in pair)], []
    for k, line in enumerate(lines):
        for x, cell in zip((50, 85, 212), line, strict=False):
            found += chars(cell, x, 101 + 15 * k)
        for right, cell in zip((340, 385, 445, 520), line[3:], strict=True):
            found += chars(cell, 0, 101 + 15 * k, right=right)
    table, = spaced_tables(to_lines(found), 50, 540, [])
    assert table.header_rows == 1 and table.rows == [
        list(names), ["1", "示例结算（代理人）有限公司", *said[0][2:5], "无限售条件H股", "-50,776"],
        [*said[1][:5], "有限售条件A股", "–"],
        ["3", "示例保险股份有限公司-传统保险产品", *said[2][2:5], "有限售条件A股", "–"],
        [*said[3][:5], "有限售条件A股", "–"]]


def test_a_name_that_runs_into_the_next_column_is_cut_there():
    """「示例甲乙丙投资发展公司国有法人」：名字写满了一格，和右边一格连成一截。别的行都从那里起头写下一格，就在那里断开。"""
    names = ["示例结算有限公司", "示例轮船有限公司", "示例甲乙丙投资发展公司甲", "示例保险股份有限公司", "示例有限公司"]
    lines = to_lines([c for k, name in enumerate(names)
                      for text, x in ((name, 80), ("国有法人", 200)) for c in chars(text, x, 100 + 14 * k)])
    assert [s.text for s in lines[2].segs] == [names[2] + "国有法人"]
    assert [[s.text for s in line.segs] for line in cut_at_edges(lines)] == [[name, "国有法人"] for name in names]


def test_a_word_centred_over_a_column_edge_is_not_cut():
    """名单里各列居中：「原独立非执行董事」有个字正好对着别的行起头的地方。前一截不从一格的开头写起，不切。"""
    names = [("王小明", "董事长"), ("李四", "副行长"), ("张三", "副行长"), ("赵六", "原独立非执行董事"),
             ("钱七", "副行长")]
    lines = to_lines([c for k, (name, post) in enumerate(names) for text, at in ((name, 80), (post, 200))
                      for c in chars(text, at - 5 * len(text), 100 + 14 * k)])
    assert [[s.text for s in line.segs] for line in cut_at_edges(lines)] == [list(cells) for cells in names]


def test_changes_in_basis_points_wider_than_their_columns_stay_apart():
    """「340基点 500基点」两个都比自己那一列宽，挨着连成一截：别的行在那里都空着一道缝，照着断开。"""
    rights = (269, 340, 411, 482, 553)
    rows = [["汽车销售额", "29,058.2", "22,783.7", "16,136.1", "27.5%", "80.1%"],
            ["汽车毛利率", "18.5%", "18.8%", "10.3%", "-30基点", "820基点"],
            ["收入总额", "32,136.9", "25,532.7", "19,008.7", "25.9%", "69.1%"],
            ["毛利", "5,906.5", "4,859.1", "1,897.5", "21.6%", "211.3%"]]
    found = row(100, "", "2026年", "2026年", "2025年", "环比", "同比", rights=rights)
    for k, cells in enumerate(rows):
        base = 118 + 17 * k
        found += row(base, *cells[:4], rights=rights) + ([] if k == 1 else row(base, "", *cells[4:], rights=rights[3:]))
    found += chars("-30基点 820基点", 0, 135, right=553)
    assert table_of(found, right=553).rows[1:] == rows


def test_a_total_with_no_name_is_the_last_row_of_the_table_above():
    """税金及附加：右边一列写着计缴标准，最后的合计只有两个数，没有名字，也没有列名。是上面那张表的最后一行。"""
    rights = (249, 334)
    found = row(100, "", "2025年度", "2024年度", rights=rights) + chars("计缴标准", 346, 100)
    for base, name, a, b, why, rest in (
            (122, "房产税", "271,226", "292,475", "房产余值或租金收入和", "规定的税率计算"),
            (157, "城市维护建设税", "185,998", "145,592", "缴纳增值税的1%–7%", ""),
            (178, "印花税", "101,815", "90,882", "应税凭证所载金额或件数和税率或者", "单位税额计算"),
            (213, "其他", "66,572", "76,981", "", "")):
        found += row(base, name, a, b, rights=rights) + chars(why, 346, base) + chars(rest, 346, base + 14)
    found += row(235, "", "625,611", "605,930", rights=rights)
    table, = spaced_tables(to_lines(found), 50, 540, [])
    assert table.rows[-2:] == [["其他", "66,572", "76,981", ""], ["", "625,611", "605,930", ""]]


def test_rising_terms_are_names_and_the_date_beside_them_is_for_the_whole_table():
    """折现率：「于2025年12月31日 | 1年 | 5年 | 10年」，一个年限管「无风险」「有溢价」两列。看着像一行数，是列名。"""
    rights = (200, 260, 320, 380, 440, 500)
    found = (chars("于2025年12月31日", 50, 100) + chars("1年", 207, 100) + chars("5年", 327, 100)
             + chars("10年", 445, 100)
             + row(116, "当前利率", *("无风险", "有溢价") * 3, rights=rights)
             + row(136, "美元", "3.43%", "3.93%", "3.65%", "4.28%", "4.15%", "4.97%", rights=rights)
             + row(150, "人民币", "1.34%", "1.66%", "1.64%", "1.92%", "1.87%", "2.31%", rights=rights))
    table = table_of(found, right=500)
    assert table.rows[0] == ["于2025年12月31日 当前利率", "1年 无风险", "1年 有溢价", "5年 无风险", "5年 有溢价",
                             "10年 无风险", "10年 有溢价"] and len(table.rows) == 3


def test_a_record_and_the_year_it_was_set_is_one_cell():
    """「2025年 | 2025年前的纪录」：以前的纪录后面写着是哪一年的，是一格；原来年份被当成又一列。"""
    rights = (403, 538)
    found = (row(100, "", "2025年", "2025年前的纪录", rights=rights)
             + row(111, "", "合约张数", "合约张数", rights=rights))
    for k, (name, *said) in enumerate((("期货及期权总数", "410,712,378", "383,667,447 (2024年)"),
                                       ("科技指数期货", "38,314,470", "29,323,924 (2024年)"),
                                       ("科技指数期权", "1,150,469", "939,070 (2024年)"),
                                       ("股票期权", "216,438,530", "177,192,987 (2023年)"))):
        found += row(127 + 17 * k, name, *said, rights=rights)
    table, = spaced_tables(to_lines(found), 50, 550, [])
    assert table.rows == [["", "2025年 合约张数", "2025年前的纪录 合约张数"],
                          ["期货及期权总数", "410,712,378", "383,667,447 (2024年)"],
                          ["科技指数期货", "38,314,470", "29,323,924 (2024年)"],
                          ["科技指数期权", "1,150,469", "939,070 (2024年)"],
                          ["股票期权", "216,438,530", "177,192,987 (2023年)"]]


def test_the_unit_under_every_figure_goes_with_it():
    """募资用途：每个数底下另起一行写着「百万港元」，日期折成三行，用途缩在编号后面折行，有的行一个数也没有。

    原来一行数、一行单位，一张表碎成一行一张。
    """
    rights, dated = (230, 280, 340, 390), 400
    found = row(100, "用途", "分配", "占比", "已动用", "未动用", rights=rights) + chars("时间表", dated, 100)
    rows = [("(i)", "用于开设海外门店及", "升级机器", ("1,234.5", "30.0%", "263.3", "42.0"), True),
            ("(ii)", "用于招募设计人员以增强", "原创实力", ("–", "–", "–", "–"), False),
            ("(a)", "用于收购品牌", "", ("693.8", "12.0%", "676.3", "17.5"), True)]
    base = 128
    for mark, name, rest, values, money in rows:
        found += row(base, "", *values, rights=rights) + chars(mark, 50, base) + chars(name, 75, base)
        found += chars("2025年" if money else "–", dated, base)
        found += chars(rest, 75, base + 14)
        if money:
            found += [c for value, right in zip(values, rights, strict=True) if "%" not in value
                      for c in chars("百万港元", 0, base + 14, right=right)]
            found += chars("12月31日", dated, base + 14) + chars("之前", dated, base + 28)
        base += 42 if money else 28
    table, = spaced_tables(to_lines(found), 50, 440, [])
    assert table.rows == [
        ["用途", "分配", "占比", "已动用", "未动用", "时间表"],
        ["(i) 用于开设海外门店及升级机器", "1,234.5百万港元", "30.0%", "263.3百万港元", "42.0百万港元",
         "2025年12月31日之前"],
        ["(ii) 用于招募设计人员以增强原创实力", "–", "–", "–", "–", "–"],
        ["(a) 用于收购品牌", "693.8百万港元", "12.0%", "676.3百万港元", "17.5百万港元", "2025年12月31日之前"]]


def test_units_under_the_years_are_not_joined_to_them():
    """「2025年 | 2024年」底下也印着「人民币千元 | 人民币千元」：是列名的第二行。"""
    found = (row(100, "", "2025", "2024") + row(114, "", "人民币千元", "人民币千元")
             + row(132, "收入", "5,472", "1,524")
             + row(148, "成本", "(3,310)", "(980)"))
    assert table_of(found).rows[0] == ["", "2025 人民币千元", "2024 人民币千元"]


def test_a_label_running_into_a_wide_figure_is_cut_before_it():
    """用途一直写到数跟前，那个数又比别的行宽：从数的头上断开，不把「1,561.1」切成「1,」和「561.1」。"""
    rights = (260, 320)
    found = (row(100, "用途", "分配", "占比", rights=rights)
             + row(116, "开设新门店", "954.0百万元", "16.5%", rights=rights)
             + row(132, "用于收购本行业上下游的公司", "1,561.1百万元", "27.0%", rights=(249, 320))
             + row(148, "招募人才", "173.5百万元", "3.0%", rights=rights))
    assert table_of(found).rows[2] == ["用于收购本行业上下游的公司", "1,561.1百万元", "27.0%"]


def test_a_date_with_slashes_folded_in_a_narrow_cell_does_not_undo_the_ruled_table():
    """理财产品的起止日期写不下，「2025/11/2」底下一个「6」：也是一个日期。"""
    page = _cells([[["名称"], ["金额"], ["起始日"], ["到期日"]],
                   [["一期存款"], ["5,000,000"], ["2025/11/2", "6"], ["2026/12/1", "5"]],
                   [["二期存款"], ["4,500,000"], ["2025/12/1", "1"], ["2026/11/2", "8"]]],
                  (50, 150, 220, 270, 320), [20, 32, 32])
    table, = grid_tables(page)[0]
    assert [row[2:] for row in table.rows[1:]] == [["2025/11/26", "2026/12/15"], ["2025/12/11", "2026/11/28"]]


def test_a_note_in_brackets_on_its_own_line_ends_there():
    """投资者信息：「（截至2026年6月30日止期间）」自己一行，差不多写满了；隔开一点是下一项「库存股份数目」，不接成一句。"""
    found = (chars("2,796,653,300股", 50, 100) + chars("（截至2026年6月30日止期间）", 50, 114)
             + chars("库存股份数目", 50, 140))
    assert [block.text for block in paragraphs(to_lines(found), 50, {0: 200}, EM)] == [
        "2,796,653,300股", "（截至2026年6月30日止期间）", "库存股份数目"]


def test_heads_that_run_together_over_a_table_are_not_its_title():
    """募资用途表：第三行列名挨得紧，连成一截压在整张表上面，看着像标题；它上面还有两行分列写的年份，都是列名。"""
    rights = (260, 325, 390)
    found = (row(100, "", "", "截至2025年", "截至2025年", rights=rights)
             + row(116, "", "", "12月31日", "12月31日", rights=rights)
             + chars("全球发售 已动用所得 未动用所得 悉数动用未动用", 220, 132)
             + row(148, "款项净额拟定用途", "净额分配", "金额", "金额", rights=rights) + chars("金额时间表", 402, 148)
             + row(164, "", "（百万）", "（百万）", "（百万）", rights=rights))
    said = [("改进车服解决方案及改善", "服务质量", "326.5", "106.1", "220.4"),
            ("提升并推出新一代的定制", "车", "309.3", "78.4", "230.9"),
            ("提升技术并投资自动驾驶", "", "292.1", "105.3", "186.8"),
            ("扩大地理覆盖的范围", "", "274.9", "105.1", "169.8")]
    for k, (name, rest, *figures) in enumerate(said):
        base = 196 + 32 * k
        found += row(base, name, *figures, rights=rights) + chars("于2027年", 402, base)
        found += (chars(rest, 50, base + 16) if rest else []) + chars("12月31日前", 412, base + 16)
    table, = spaced_tables(to_lines(found), 50, 480, [])
    assert table.header_rows == 1 and table.rows[0] == [
        "款项净额拟定用途", "全球发售 净额分配 （百万）", "截至2025年 12月31日 已动用所得 金额 （百万）",
        "截至2025年 12月31日 未动用所得 金额 （百万）", "悉数动用未动用 金额时间表"]
    assert table.rows[1] == ["改进车服解决方案及改善服务质量", "326.5", "106.1", "220.4", "于2027年12月31日前"]


def test_a_sentence_between_two_small_tables_ends_the_first():
    """两张账龄表当中的一句话正好写到金额跟前，底下「人民币千元」比金额宽、伸到这句话底下：以前整份报告都转不出来。"""
    def small(base, *lines):
        return [c for k, line in enumerate(lines) for c in row(base + 15 * k, *line, rights=(470, 555))]
    said = "于2025年6月30日的本次报告期末，本集团应付票据根据票据发行日期的账龄分析如下："
    heads = [("", "2025年", "2024年"), ("", "人民币千元", "人民币千元")]
    found = small(101, *heads, ("0–30天", "272,373", "140,871"), ("31–60天", "122,830", "159,874"),
                  ("60天以上", "99,386", "46,798"), ("", "494,589", "347,543"))
    found += chars(said, 50, 206) + small(236, *heads, ("0–90天", "10,134", "–"), ("", "10,134", "–"))
    assert width_of(said) == 385
    first, text, second = spaced_tables(to_lines(found), 50, 555, [])
    assert [cell for cell, *_ in first.rows[-4:]] == ["0–30天", "31–60天", "60天以上", ""]
    assert text.text == said and second.rows[-2:] == [["0–90天", "10,134", "–"], ["", "10,134", "–"]]


def test_the_next_level_under_a_numbered_item_is_a_row_of_its_own():
    """「(一)归属于母公司……」有数，底下缩进的「1.将重分类……」没有，再底下是「(1)……」：三层，不把第二层接到第一层后面。"""
    found = (row(100, "(一)归属于母公司股东的其他综合收益的税后净额", "(148)", "690", rights=(340, 420))
             + chars("1.将重分类进损益的其他综合收益", 70, 114)
             + row(128, "(1)其他债权投资公允价值变动", "56", "(490)", rights=(340, 420), x=80)
             + row(142, "(2)外币财务报表折算差额", "(13)", "(2)", rights=(340, 420), x=80))
    assert [cells[0] for cells in table_of(found, right=430).rows] == [
        "(一)归属于母公司股东的其他综合收益的税后净额", "1.将重分类进损益的其他综合收益",
        "(1)其他债权投资公允价值变动", "(2)外币财务报表折算差额"]


def test_a_title_in_larger_type_is_not_the_name_of_the_columns_below():
    """「(a) 董事于股份中的权益」比列名大一半，压着第二、三列：是标题。"""
    said = [("王小明先生", "本公司", "实益拥有人", "1,234,000(L)", "0.35%"),
            ("李四女士", "山野国际", "配偶权益", "56,000(L)", "0.02%"),
            ("张三先生", "本公司", "受益人", "900,000(L)", "1.20%")]
    names = ("董事姓名", "公司名称", "身份", "股份数目", "百分比")
    found = chars("(a) 董事于股份中的权益", 115, 76, em=15) + worded(names, *said, gaps=(0, 18))
    title, table = spaced_tables(to_lines(found), 50, 560, [])
    assert title.text == "(a) 董事于股份中的权益" and table.rows == [list(names), *map(list, said)]


def test_the_date_under_the_title_is_not_the_name_of_a_column():
    """资产负债表的标题和日期靠右印在页顶，离列名三四行远，正好在最后一列上面：不和「2025年12月31日」接成一个列名。"""
    rights = (344, 434, 520)
    found = chars("2026年6月30日", 0, 80.8, em=9, right=524)
    for base, *names in [(127.7, "附注", "2026年6月30日", "2025年12月31日"), (143.2, "", "（未经审核）", "（经审核）"),
                         (158.7, "", "人民币千元", "人民币千元")]:
        found += row(base, "", *names, rights=rights)
    for base, *cells in [(192.6, "总资产减流动负债", "", "5,018,876", "4,710,141"), (226.6, "非流动负债", "", "", ""),
                         (242.1, "租赁负债", "", "47,090", "40,217"), (257.6, "其他应付款项", "", "5,181", "–"),
                         (291.6, "非流动负债总额", "", "52,271", "40,217"),
                         (325.6, "资产净值", "", "4,966,605", "4,669,924")]:
        found += row(base, *cells, rights=rights)
    date, table = spaced_tables(to_lines(found), 50, 524, [])
    assert date.text == "2026年6月30日" and table.rows[0][-2:] == [
        "2026年6月30日 （未经审核） 人民币千元", "2025年12月31日 （经审核） 人民币千元"]


def test_a_dash_and_not_applicable_are_two_cells():
    """募资都用完了的：「未动用」那一列写「–」，「哪天用完」那一列写「不适用」，两格挨着印。合计那一行只有「–」。"""
    names, rights = ("用途", "分配", "已动用"), (300, 380)
    found = row(100, *names, rights=rights) + chars("未动用", 0, 100, right=460) + chars("何时用完", 465, 100)
    said = [("支持核心业务发展", "943.7", "943.7"), ("支持研发", "943.7", "943.7"),
            ("一般营运资金", "629.1", "629.1")]
    for k, line in enumerate([*said, ("总计", "2,516.5", "2,516.5")]):
        found += row(120 + 16 * k, *line, rights=rights) + chars("–", 455, 120 + 16 * k)
        found += chars("不适用", 465, 120 + 16 * k) if k < 3 else []
    assert table_of(found, right=520).rows == [
        [*names, "未动用", "何时用完"], *([*line, "–", "不适用"] for line in said),
        ["总计", "2,516.5", "2,516.5", "–", ""]]


def test_only_an_answer_in_words_is_cut_from_the_dash_beside_it():
    """「– 不适用」是两格。「18.0% 36.7百万港元」也挨着印、也读成一截，照旧留着：泡泡玛特的募资用途表照它找列。"""
    def cut(*said):
        line, = to_lines([c for text, x in said for c in chars(text, x, 100)])
        together = replace(line, segs=[replace(line.segs[0], chars=[c for seg in line.segs for c in seg.chars],
                                               x1=line.x1, text=" ".join(text for text, _ in said))])
        return [seg.text for seg in answers_apart(together).segs]
    assert cut(("–", 100), ("不适用", 111)) == ["–", "不适用"]
    assert cut(("18.0%", 100), ("36.7百万港元", 131)) == ["18.0% 36.7百万港元"]


def test_companies_with_amounts_in_words_are_not_the_names_of_the_columns():
    """一家一行「某某基金管理有限公司 10,000万元人民币」：当成列名会并成一格，几家一样的出资额只剩一个。"""
    listed = [("明月投资(天津)有限公司", "10,000万元人民币"), ("清风某某基金管理有限公司", "10,000万元人民币"),
              ("长河某某投资管理有限公司", "100,000万元人民币"), ("高山某某基金管理有限公司", "10,000万元人民币"),
              ("海滨(武汉)私募基金管理有限公司", "6,000万元人民币"), ("林间某某投资管理(杭州)有限公司", "-")]
    found = [c for k, (name, paid) in enumerate(listed)
             for c in chars(name, 87, 100 + 12 * k, em=7.2) + chars(paid, 0, 100 + 12 * k, em=7.2, right=313)]
    out = spaced_tables(to_lines([replace(c, size=9.8) for c in found]), 87, 314, [])
    said = "\n".join(item.text if hasattr(item, "segs") else "\n".join("|".join(cells) for cells in item.rows)
                     for item in out)
    assert len(re.findall(r"(?<!\d)10,000万元人民币", said)) == 3


def test_names_far_above_the_first_row_are_names_when_they_name_several_columns():
    """在建工程表：列名和第一行隔着三行半，中间只有最后一列折上去的「自有资金」。只写着一截的才当是标题底下的日期。"""
    rights = (200, 280, 360)
    found = (row(100, "工程名称", "预算数", "年初余额", "期末余额", rights=rights) + chars("资金来源", 400, 100)
             + chars("(iii)", 0, 114, right=280) + chars("(ii)", 0, 114, right=360)
             + chars("自有资金及", 400, 156)
             + row(170, "物流产业园", "17,661", "1,656", "1,754", rights=rights) + chars("机构贷款", 400, 170)
             + row(186, "中转场", "23,240", "612", "733", rights=rights) + chars("自有资金", 400, 186)
             + row(202, "飞机引进", "1,504", "118", "245", rights=rights) + chars("自有资金", 400, 202))
    table = table_of(found, right=460)
    assert table.rows[0][:4] == ["工程名称", "预算数", "年初余额 (iii)", "期末余额 (ii)"]
    assert table.rows[-2:] == [
        ["中转场", "23,240", "612", "733", "自有资金"], ["飞机引进", "1,504", "118", "245", "自有资金"]]


def test_long_english_names_over_the_units_are_names_too():
    """中英两版印在一起的：「Liability component | Equity component | Total」底下三行是单位和中文名，靠右对齐。"""
    rights = (300, 400, 480)
    lines = [("", "Liability component", "Equity component", "Total"), ("", *["HK$ million"] * 3),
             ("", "负债部分", "权益部分", "总计"), ("", *["百万港元"] * 3),
             ("发行", "7,001.3", "1,798.7", "8,800.0"), ("交易成本", "(68.4)", "(17.6)", "(86.0)"),
             ("利息开支", "301.9", "–", "301.9")]
    found = [c for k, line in enumerate(lines) for c in row(100 + 12 * k + 10 * (k > 3), *line, rights=rights)]
    assert table_of(found, right=490).rows[0] == [
        "", *(f"{name} HK$ million {zh} 百万港元" for name, zh in zip(lines[0][1:], lines[2][1:], strict=True))]


# ---- 挂在一边的字：悬着的编号、底下的附注、侧面的分类名 ------------------------------------------


def test_numbers_hanging_beside_the_right_column_belong_to_it():
    """右栏每段左边悬着「(i)」「(ii)」：是右栏的，不能留在左栏里。带括号的负数（「(35)」）不是编号。"""
    found = []
    for i in range(12):
        found += chars(SENTENCE[i:i + 20], 50, 100 + 15 * i) + chars(SENTENCE[i + 5:i + 25], 320, 100 + 15 * i)
    for i, mark in enumerate(("(i)", "(ii)", "(iii)")):
        found += chars(mark, 292, 100 + 60 * i, em=8)
    left, right = zones(found, [], [], [], [])
    assert not any(c.c in "()" for c in left) and sum(c.c == "(" for c in right) == 3


def test_notes_printed_across_under_two_columns_follow_the_left_one():
    """左栏末一行是「附注：」，几条注从底下起横着写过两栏：跟着左栏读，不落到右栏末一节名下。"""
    found = _two_column_page() + chars("附注：", 50, 256)
    notes = [f"({n}) " + SENTENCE + SENTENCE[:6] for n in (1, 2, 3)]
    for i, note in enumerate(notes):
        found += chars(note, 50, 272 + 14 * i)
    after = [c for i in range(3) for c in chars(SENTENCE[i:] + SENTENCE[:i + 6], 50, 360 + 15 * i)]
    texts = ["".join(c.c for c in part) for part in zones(found + after, [], [], [], [])]
    assert [text[:4] for text in texts] == [SENTENCE[:4], "(1) ", SENTENCE[5:9], SENTENCE[:4]]
    assert "(3)" in texts[1]


def test_a_date_in_brackets_does_not_take_the_next_item_with_it():
    """「库存股份数目」上面一行的「（于二零二五年十二月三十一日）」自己说完了：下一项隔得开一点，另起一段。"""
    lines = to_lines(chars("已发行股份数目", 50, 100) + chars("（于二零二五年十二月三十一日）", 50, 114)
                     + chars("库存股份数目", 50, 136))
    assert _joined(lines)[-1] == "库存股份数目"


def test_a_sentence_cut_off_before_its_first_point_goes_on():
    """「增长主要归因于」写满一行，下一行「(i) 持续优化……」接着说；上一行是小标题、是说完了的话，照样另起一段。"""
    first = SENTENCE[:27] + "归因于"
    texts = [first, "(i) " + SENTENCE[:26], SENTENCE[3:20] + "。"]
    assert _joined(_prose(texts, pitch=15)) == ["".join(texts)]
    whole = [SENTENCE[:29] + "。", *texts[1:]]
    assert _joined(_prose(whole, pitch=15)) == [whole[0], "".join(whole[1:])]


def test_a_name_that_goes_on_one_step_in_is_one_name():
    """「中国企业所得税及其他税收」没写满，底下缩进一格写着「管辖区所得税 3,023」：整张表只有这一行缩进，是接着写的。
    底下几行都缩进着的，是归它管的几项。"""
    def named(*rest):
        found = (row(100, "", "2025年", "2024年") + row(118, "按适用税率计算的名义税项", "5,100", "4,800")
                 + chars("中国企业所得税及其他税收", 50, 134))
        for i, (name, *values) in enumerate(rest):
            found += row(148 + 14 * i, name, *values, x=60)
        found += row(148 + 14 * len(rest), "递延税项", "(35)", "17")
        return [cells[0] for cells in table_of(found).rows[1:]]

    assert named(("管辖区所得税", "3,023", "2,551"))[1:] == ["中国企业所得税及其他税收管辖区所得税", "递延税项"]
    assert "中国企业所得税及其他税收" in named(("当年计提", "3,023", "2,551"), ("以前年度", "12", "(8)"))


def test_a_name_printed_beside_a_run_of_rows_goes_in_front_of_them():
    """董事技能表侧面竖着居中的「技能、知识及 | 专业经验」，夹在两行行名的行距里：写成一行，放在它管的几行前面。"""
    names = ("(a) 战略规划", "(b) 财务会计", "(c) 法律合规", "(d) 信息管理")
    found = [c for i, name in enumerate(names)
             for c in chars(name, 130, 100 + 20 * i) + chars("√", 300, 100 + 20 * i) + chars("√", 380, 100 + 20 * i)]
    side = chars("技能、知识及", 50, 124) + chars("专业经验", 50, 136)
    texts = [line.text for line in side_names(to_lines(found + side))]
    assert texts == ["技能、知识及专业经验", *(f"{name}  √  √" for name in names)]
    # 不在这几行正当中的，是别的话，不动
    low = [line.text for line in side_names(to_lines(found + chars("附注", 50, 150)))]
    assert low == [f"{names[0]}  √  √", f"{names[1]}  √  √", f"{names[2]}  √  √", "附注", f"{names[3]}  √  √"]


def test_a_name_repeated_over_each_year_covers_the_columns_of_that_year():
    """「2025年 | 2024年」底下印着两遍「占总额」，再底下是「销售 | 采购 | 销售 | 采购」：一遍管一年的两列。"""
    rights = (200, 280, 380, 460)
    found = [c for i, name in enumerate(("最大客户", "五大客户合计", "最大供应商", "五大供应商合计"))
             for c in row(160 + 16 * i, name, *(f"{k + i}.{k + 2}%" for k in range(4)), rights=rights)]
    for k, year in enumerate(("2025年", "2024年")):
        found += chars(year, 205 + 180 * k, 100) + chars("占集团总额", 180 + 180 * k, 116)
        found += chars("销售", 0, 134, right=200 + 180 * k) + chars("采购", 0, 134, right=280 + 180 * k)
    table = table_of(found, right=470)
    assert table.rows[0][1:] == [
        f"{year} 占集团总额 {name}" for year in ("2025年", "2024年") for name in ("销售", "采购")]


def test_a_space_on_the_page_is_remembered_by_the_letter_after_it():
    """画册页上的方块不经过分行就拼字：空格记在后一个字母上，「Amer Sports」挤得再紧也分得开。"""
    page = read_page(pdfium.PdfDocument(_pdf([[("Amer Sports", 50, 60)]])), 0)
    assert "".join(c.c for c in page.chars if c.spaced) == "S"


def _text_page(number: int, *lines: str):
    return page_of([c for at, line in enumerate(lines) for c in chars(line, 50, 100 + 20 * at)], number=number)


def _printed(page) -> str:
    return "".join(c.c for c in page.chars if c.c != " ")


def test_a_letter_the_font_forgot_is_taken_from_the_same_words_elsewhere():
    """有赞的公告：表头那一号字库漏记了「零」「审」。"""
    pages = [_text_page(1, "二\ufffd二六年（未经\ufffd核）"),
             _text_page(2, "截至二零二六年六月三十日", "未经审核财务报表")]
    fill_unknown(pages)
    assert _printed(pages[0]) == "二零二六年（未经审核）"


def test_a_letter_that_may_be_either_of_two_stays_unknown():
    pages = [_text_page(1, "该项\ufffd用本年"), _text_page(2, "该项适用本年", "该项使用本年")]
    fill_unknown(pages)
    assert "\ufffd" in _printed(pages[0])


def test_amounts_with_their_own_signs_close_together_are_apart():
    """微博的利润表：全年的数带着「$」，左边只剩一条细缝。"""
    first = chars("$403,799", 300, 100)
    second = chars("$1,498,693", first[-1].x1 + 0.38 * first[0].size, 100)
    assert [seg.text for seg in to_lines([*chars("广告及营销", 50, 100), *first, *second])[0].segs] == [
        "广告及营销", "$403,799", "$1,498,693"]
