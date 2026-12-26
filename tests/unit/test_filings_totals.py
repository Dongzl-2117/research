"""港股报表里没写名字的合计行：上面几行加起来正好等于它的，配上名字。公司和数字都是编的。"""

import pytest

from researchlib.filings.accounts import item
from researchlib.filings.article import make_chunks, parse, plain_text, spots_of, table_lines
from researchlib.filings.glossary import as_filed
from researchlib.filings.page import to_html
from researchlib.filings.totals import named

COLUMNS = ("", "附注", "2026年", "2025年")


def names(*rows: tuple[str, ...], columns: tuple[str, ...] = COLUMNS) -> list[str]:
    return [row[0] for row in named(columns, rows)]


def test_totals_are_named_after_the_heading_above():
    assert names(
        ("资产", "", "", ""),
        ("非流动资产", "", "", ""),
        ("物业及设备", "12", "300", "250"),
        ("商誉", "13", "50", "–"),
        ("", "", "350", "250"),
        ("流动资产", "", "", ""),
        ("存货", "14", "1,020", "900"),
        ("应收账款", "15", "80", "70"),
        ("现金及现金等价物", "", "900", "1,000"),
        ("", "", "2,000", "1,970"),
        ("资产总额", "", "2,350", "2,220"),
    ) == ["资产", "非流动资产", "物业及设备", "商誉", "〔非流动资产合计〕", "流动资产", "存货", "应收账款",
          "现金及现金等价物", "〔流动资产合计〕", "资产总额"]


_GROUPS = [
    ("计入非流动负债", "", "", ""), ("银行借款", "", "10", "20"), ("票据", "", "5", "5"), ("", "", "15", "25"),
    ("计入流动负债", "", "", ""), ("银行借款", "", "7", "3"), ("票据", "", "1", "1"), ("", "", "8", "4")]


@pytest.mark.parametrize("above, name", [([], "〔合计〕"), ([("借款", "", "", "")], "〔借款合计〕")])
def test_a_total_of_two_groups_is_not_named_after_the_first(above, name):
    """小计只加一回；两组加起来的，不叫「计入非流动负债合计」。"""
    got = names(*above, *_GROUPS, ("", "", "23", "29"))[len(above):]
    assert (got[3], got[7], got[8]) == ("〔计入非流动负债合计〕", "〔计入流动负债合计〕", name)


def test_a_total_across_a_heading_without_its_own_total():
    """「长期投资」底下几行没有小计，和上面那一行一起加：说不准是哪个小标题的，只写「合计」。"""
    assert names(
        ("非流动资产", "", "", ""), ("定期存款", "", "4", "4"), ("长期投资", "", "", ""), ("普通股", "", "5", "6"),
        ("优先股", "", "7", "8"), ("", "", "16", "18"))[-1] == "〔合计〕"


@pytest.mark.parametrize("last, name", [
    (("", "", "95", "80"), "〔净额〕"),
    (("", "", "96", "80"), ""),  # 有一列加不上
    (("", "", "–", "–"), ""),
    (("", "", "", ""), ""),
])
def test_only_rows_that_add_up(last, name):
    assert names(("应收账款", "3", "100", "90"), ("减：减值拨备", "3", "(5)", "(10)"), last)[-1] == name


@pytest.mark.parametrize("heading, name", [
    ("下列人士应占：", "〔合计〕"),  # 加起来是上面那一行的利润，不叫「下列人士应占合计」
    ("以公允价值计量且其变动计入损益的金融资产", "〔合计〕"),  # 太长
    ("贸易应付款项*（附注(a)）：", "〔贸易应付款项合计〕"),
    ("分部总收入", "〔分部总收入合计〕"),
    ("资本开支总额", "〔资本开支总额〕"),
])
def test_headings_that_make_a_name(heading, name):
    assert names((heading, "", "", ""), ("甲", "", "3", "2"), ("乙", "", "4", "5"), ("", "", "7", "7"))[-1] == name


def test_a_single_row_counts_only_right_under_a_heading():
    """上下两行一样的数常有（「期内利润」和「全面收益总额」），不是合计。"""
    assert names(("其他收入", "", "", ""), ("利息", "", "30", "20"), ("", "", "30", "20"))[-1] == "〔其他收入合计〕"
    assert names(("收入", "", "90", "80"), ("利息", "", "30", "20"), ("", "", "30", "20"))[-1] == ""


def test_rows_of_dashes_belong_to_the_group():
    assert names(
        ("流动负债", "", "", ""), ("可换股债券", "", "–", "–"), ("应付账款", "", "3", "2"), ("借款", "", "4", "5"),
        ("", "", "7", "7"))[-1] == "〔流动负债合计〕"


def test_rounded_figures_add_up_to_the_last_digit_printed():
    rows = ("甲", "1.1", "2.0"), ("乙", "2.2", "3.0"), ("", "3.3", "5.0")
    assert names(*rows, columns=("", "2026年", "2025年"))[-1] == "〔合计〕"
    rows = ("甲", "1.1", "2.0"), ("乙", "2.2", "3.0"), ("", "3.4", "5.0")
    assert names(*rows, columns=("", "2026年", "2025年"))[-1] == ""


BODY = """## 综合财务状况表

[〔第 9 页〕](https://example.invalid/a.pdf#page=9)

| （人民币百万元） | 附注 | 2026年6月30日 | 2025年12月31日 |
| --- | --- | --- | --- |
| 流动资产 |  |  |  |
| 存货 | 7 | 1,020 | 900 |
| 应收账款 | 8 | 80 | 70 |
|  |  | 1,100 | 970 |
| 资产总额 |  | 9,300 | 9,200 |
"""


def test_the_name_is_marked_as_ours_wherever_it_shows():
    """段落里写在〔〕里，摘原话的时候去掉；文章页上是浅色小字；列表摘录照原件。从段落点进来，标出来的还是那一行。"""
    parts = parse(BODY)
    chunk, = make_chunks(parts)
    line = "〔流动资产合计〕：2026年6月30日 1,100；2025年12月31日 970"
    assert line in chunk.text.split("\n") and item(line) == "流动资产合计"
    assert as_filed(chunk.text) == chunk.text.replace("〔流动资产合计〕：", "")
    assert "〔第 9 页〕" in as_filed(chunk.text)
    page = to_html(parts)
    assert "〔流动" not in plain_text(parts) + page and "流动资产合计" not in plain_text(parts)
    assert '<td> <small class="filing-zh" lang="zh-CN">流动资产合计</small></td>' in page
    table = next(index for index, part in enumerate(parts) if part.kind == "t")
    assert (table, 3) in spots_of(parts, [chunk.text])
    assert table_lines(parts[table])[3] == (3, "2026年6月30日 1,100；2025年12月31日 970")


def test_rows_after_the_total_are_not_under_the_heading():
    """「流动资产」管到合计为止：后面另起一段，不写「“流动资产”之下」。"""
    long = "".join(f"| 其他项目{n} |  | {n},000 | {n},000 |\n" for n in range(1, 60))
    body = BODY.replace("| 资产总额", long + "| 资产总额")
    first, second, *_ = make_chunks(parse(body))
    assert "流动资产：" in first.text and second.text.split("\n")[1] == "（接上表：人民币百万元）"
