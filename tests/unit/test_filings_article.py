"""财报正文读回一块块：切段、网页、标出引用的那几行、列表里那一句。公司和数字都是编的。"""

import pytest

from researchlib import filings
from researchlib.chunks import MAX_CHARS
from researchlib.filings.article import lead, make_chunks, parse, plain_text, spots_of, table_lines
from researchlib.filings.glossary import as_filed
from researchlib.filings.page import to_html

URL = "https://example.invalid/a.pdf"
BODY = f"""## 财务摘要

[〔第 1 页〕]({URL}#page=1)

期内收入为人民币 20 亿元，同比增长 10%。

| （人民币千元） | 附注 | 2025年 | 2024年 |
| --- | --- | --- | --- |
| 流动资产： |  |  |  |
| 存货 | 16 | 5,472,839 | 1,524,521 |
| 应收账款 | 17 | 82 | (7) |
| 合计 |  | 5,472,921 | 1,524,514 |

### 门店

[〔第 2 页〕]({URL}#page=2)

期末门店 120 家。
"""


def test_a_row_is_written_as_a_sentence_that_says_which_year():
    table = next(part for part in parse(BODY) if part.kind == "t")
    assert table.text == "人民币千元" and table.page == 1
    assert [line for _row, line in table_lines(table)] == [
        "流动资产：", "存货：2025年 5,472,839；2024年 1,524,521", "应收账款：2025年 82；2024年 (7)",
        "合计：2025年 5,472,921；2024年 1,524,514"]


def test_column_names_repeated_inside_a_table_take_over():
    body = "\n".join([
        "| 项目 | 营业收入 | 营业成本 |", "| --- | --- | --- |", "| 甲产品 | 20 | 10 |",
        "| 分地区 | 2025年末 | 2024年末 |", "| 华东 | 5 | 4 |"])
    assert [line for _row, line in table_lines(parse(body)[0])] == [
        "甲产品：营业收入 20；营业成本 10", "华东：2025年末 5；2024年末 4"]


def _sentences(*rows: str) -> list[str]:
    head, *body = rows
    text = "\n".join([head, "|" + " --- |" * (head.count("|") - 1), *body])
    return [line for _row, line in table_lines(parse(text)[0])]


@pytest.mark.parametrize("gap", ["", " |"])
def test_the_lower_half_of_a_quarterly_table_has_its_own_names(gap):
    """三季报的主要指标：上半张四列，总资产那半张三列，少的那一列空在最后，或者空在中间（两格并成了一格）。"""
    ends = "" if gap else " |"
    lines = _sentences(
        "| 项目 | 本报告期 | 本报告期比上年同期增减 | 年初至报告期末 | 年初至报告期末比上年同期增减 |",
        "| 营业收入 | 300 | 5.00% | 900 | 6.00% |",
        f"| | 本报告期末 | 上年度末 |{gap} 本报告期末比上年度末增减 |{ends}",
        f"| 总资产 | 1,100 | 1,000 |{gap} 10.00% |{ends}")
    assert lines[1:] == ["总资产：本报告期末 1,100；上年度末 1,000；本报告期末比上年度末增减 10.00%"]


def test_names_on_two_levels_in_the_middle_of_a_table():
    lines = _sentences(
        "| 项目 | 2025年 | 2024年 调整后 | 2024年 调整前 | 增减(%) | 2023年 |",
        "| 营业收入 | 300 | 280 | 270 | 7.1 | 250 |",
        "| | 2025年末 | 2024年末 | | 增减(%) | 2023年末 |",
        "| | 2025年末 | 调整后 | 调整前 | 增减(%) | 2023年末 |",
        "| 总资产 | 1,100 | 1,000 | 990 | 10.0 | 900 |")
    assert lines[1:] == [
        "总资产：2025年末 1,100；2024年末 调整后 1,000；2024年末 调整前 990；增减(%) 10.0；2023年末 900"]


def test_the_second_list_of_shareholders_has_its_own_names():
    lines = _sentences(
        "| 股东名称（全称） | 期末持股数量 | 比例(%) | 质押、标记或冻结情况 股份状态 | 质押、标记或冻结情况 数量 |",
        "| 甲公司 | 5,000 | 50.00 | 无 | 0 |",
        "| 前十名无限售条件股东持股情况 | | | | |",
        "| 股东名称 | 持有无限售条件流通股的数量 | | 股份种类及数量 | |",
        "| 股东名称 | | | 种类 | 数量 |",
        "| 甲公司 | 4,000 | | 人民币普通股 | 4,000 |",
        "| 乙公司 | 300 | | 人民币普通股 | 300 |")
    assert lines[1:3] == [
        "前十名无限售条件股东持股情况：",
        "甲公司：持有无限售条件流通股的数量 4,000；股份种类及数量 种类 人民币普通股；股份种类及数量 数量 4,000"]


def test_the_names_may_stand_a_line_above_a_small_heading():
    lines = _sentences(
        "| 经营成果 | 2026年1-6月 | 2025年1-6月 |", "| 利息净收入 | 300 | 280 |",
        "| | 2026年6月30日 | 2025年12月31日 |", "| 资产负债 | | |", "| 资产总额 | 9,000 | 8,000 |")
    assert lines[1:] == ["资产负债：", "资产总额：2026年6月30日 9,000；2025年12月31日 8,000"]


def test_the_next_bond_in_a_list_of_names_and_values():
    lines = _sentences(
        "| 债券代码 | 244675.SH |", "| 债券简称 | 甲债01 |", "| 债券代码 | 244851.SH |", "| 债券简称 | 甲债02 |")
    assert lines == ["债券简称：244675.SH 甲债01", "债券简称：244851.SH 甲债02"]


@pytest.mark.parametrize("row", [
    "| | 人民币 | 固定利率 | |", "| 其中：保证借款 | 人民币 | 固定利率 | |", "| 说明 | 本期 | | |"])
def test_a_row_of_words_is_not_a_row_of_names(row):
    lines = _sentences(
        "| 项目 | 2025年 | 2024年 | 增减 |", "| 信用借款 | 30 | 20 | 10 |", row, "| 抵押借款 | 50 | 40 | 10 |")
    assert lines[-1] == "抵押借款：2025年 50；2024年 40；增减 10"


@pytest.mark.parametrize("cells", [
    ("$—", "$—"), ("—*", "—*"), ("7.0 years", "6.9 years"), ("87 %", "85 %"), ("28.50亿美元", "0.30%至0.50%"),
])
def test_a_row_of_dashes_or_odd_figures_is_not_a_row_of_names(cells):
    body = "\n".join(["| Item | 2026 | 2025 |", "| --- | --- | --- |", f"| Leases | {cells[0]} | {cells[1]} |",
                      "| Rate | 3.8% | 3.5% |"])
    assert [line for _row, line in table_lines(parse(body)[0])] == [
        f"Leases：2026 {cells[0]}；2025 {cells[1]}", "Rate：2026 3.8%；2025 3.5%"]


def test_the_note_column_and_the_audit_label_stay_out_of_the_sentence():
    body = "\n".join([
        "| （人民币千元） | 附注七 | 2026年6月30日 （未经审核） | 2025年12月31日 (经审计) |",
        "| --- | --- | --- | --- |", "| 存货 | 16 | 6,101 | 5,472 |"])
    part = parse(body)[0]
    assert [line for _row, line in table_lines(part)] == ["存货：2026年6月30日 6,101；2025年12月31日 5,472"]
    assert "（未经审核）" in to_html([part])  # 网页的表头照原件
    # 附注那一列一个编号也没有时，「附注」两个字并进了旁边的列名。
    empty = parse("| | 截至2026年6月30日 附注 |\n| --- | --- |\n| 总负债 | 46,800 |")[0]
    assert [line for _row, line in table_lines(empty)] == ["总负债：截至2026年6月30日 46,800"]


def test_chunks_carry_page_section_and_unit():
    first, second = make_chunks(parse(BODY))
    assert first.heading == "财务摘要"
    assert first.text.split("\n") == [
        "〔第 1 页〕", "期内收入为人民币 20 亿元，同比增长 10%。", "（人民币千元）", "流动资产：",
        "存货：2025年 5,472,839；2024年 1,524,521", "应收账款：2025年 82；2024年 (7)",
        "合计：2025年 5,472,921；2024年 1,524,514"]
    assert (second.heading, second.text) == ("财务摘要 › 门店", "〔第 2 页〕\n期末门店 120 家。")


def test_a_passage_says_which_segment_it_is_about():
    """几个分部底下都有「业绩分析」「业务发展」，标题一样大。不写明是哪个分部的，就会被当成整家公司的。"""
    body = "\n\n".join([
        "### 现货分部", "### 业绩分析", "现货整体增长。", "#### 交易费", "现货交易费增长 20%。",
        "### 业务发展", "现货新规生效。",
        "### 商品分部", "### 业绩分析", "商品整体下降。", "#### 交易费", "商品交易费下降 5%。",
        "### 业务发展", "商品新仓开业。",
        "### 其他业绩分析", "雇员费用增加。", "#### 税项", "税率不变。"])
    assert [(chunk.heading, chunk.text) for chunk in make_chunks(parse(body))] == [
        ("现货分部 › 业绩分析", "现货整体增长。"), ("现货分部 › 业绩分析 › 交易费", "现货交易费增长 20%。"),
        ("现货分部 › 业务发展", "现货新规生效。"),
        ("商品分部 › 业绩分析", "商品整体下降。"), ("商品分部 › 业绩分析 › 交易费", "商品交易费下降 5%。"),
        ("商品分部 › 业务发展", "商品新仓开业。"),
        ("其他业绩分析", "雇员费用增加。"), ("其他业绩分析 › 税项", "税率不变。")]


def test_a_title_over_one_that_comes_once_does_not_claim_the_rest():
    """「业务回顾」后面紧跟着一样大的「行业情况」，都只出现一次：分不清后面几节归不归它，不写。"""
    body = "\n\n".join(["### 业务回顾", "### 行业情况", "需求平稳。", "### 展望", "继续开店。"])
    assert [chunk.heading for chunk in make_chunks(parse(body))] == ["行业情况", "展望"]
    numbered = body.replace("业务回顾", "二、业务回顾")
    assert [chunk.heading for chunk in make_chunks(parse(numbered))] == ["二、业务回顾 › 行业情况", "展望"]


def test_numbers_say_what_a_note_is_under():
    """附注的大标题和一条条附注常常印得一样大；报表名没有编号，附注不归它管；同一级的上一条到这一条就结束。"""
    body = "\n\n".join([
        "## 第八节 财务报告", "### 合并现金流量表", "收到的现金 20 万元。",
        "### 合并现金流量表（续）", "付出的现金 9 万元。",
        "#### （五）合并财务报表项目注释", "#### 7、应收账款", "### 按账龄披露", "一年以内 80 万元。",
        "#### 9、存货", "库存商品 82 万元。", "##### （1）存货分类", "原材料 5 万元。"])
    assert [chunk.heading for chunk in make_chunks(parse(body))] == [
        "第八节 财务报告 › 合并现金流量表", "第八节 财务报告 › 合并现金流量表（续）",
        "（五）合并财务报表项目注释 › 7、应收账款 › 按账龄披露",
        "（五）合并财务报表项目注释 › 9、存货", "（五）合并财务报表项目注释 › 9、存货 › （1）存货分类"]


def under(*headings: str) -> list[str]:
    """每个标题底下放一段字，读回来每一段写着在哪一节。"""
    body = "\n\n".join(f"{heading}\n\n第{index}段。" for index, heading in enumerate(headings))
    return [chunk.heading for chunk in make_chunks(parse(body))]


@pytest.mark.parametrize("headings, sections", [
    # 小标题印得比「4. 收入」还大。5 接着 4 数，和 4 平级，不归「提供劳务」管；5 来之前，两个小标题都在 4 里面。
    (["## 财务报表附注", "#### 4. 收入", "### 销售商品", "### 提供劳务", "#### 5. 其他收益"],
     ["财务报表附注", "财务报表附注 › 4. 收入", "4. 收入 › 销售商品", "4. 收入 › 提供劳务",
      "财务报表附注 › 5. 其他收益"]),
    # 最后一条「3）」后面没有「4）」了，前两条都分了小标题，它也分；到上一级的「二、」为止。
    (["## 一、主要业务", "#### 1）家用空调", "### 新品", "#### 2）暖通设备", "### 渠道", "#### 3）生活电器", "### 出口",
      "## 二、行业情况"],
     ["一、主要业务", "一、主要业务 › 1）家用空调", "1）家用空调 › 新品", "一、主要业务 › 2）暖通设备",
      "2）暖通设备 › 渠道", "一、主要业务 › 3）生活电器", "3）生活电器 › 出口", "二、行业情况"]),
    # 「（三）」里没编号的一节，后面从 1 数起的几条归它管。
    (["## （三）资产情况", "### 门店经营情况", "### 1、门店分布", "### 2、门店变动", "## （四）投资情况"],
     ["（三）资产情况", "（三）资产情况 › 门店经营情况", "门店经营情况 › 1、门店分布", "门店经营情况 › 2、门店变动",
      "（四）投资情况"]),
    # 「3.2.2」是「3.2」底下的第 2 条，不接着「3.2」往下数，也不归「成本」管。
    (["## 3.2 利润表分析", "### 3.2.1 净利息收入", "## 成本", "### 3.2.2 手续费收入", "## 3.3 资产质量"],
     ["3.2 利润表分析", "3.2 利润表分析 › 3.2.1 净利息收入", "3.2.1 净利息收入 › 成本",
      "3.2 利润表分析 › 3.2.2 手续费收入", "3.3 资产质量"]),
    # A 股的附注是挑着留的，22 后面就是 48：和 22 平级，不归「工程物资」管。
    (["### 七、合并财务报表项目注释", "#### 22、在建工程", "#### 工程物资", "##### 48、管理费用"],
     ["七、合并财务报表项目注释", "七、合并财务报表项目注释 › 22、在建工程", "七、合并财务报表项目注释 › 工程物资",
      "七、合并财务报表项目注释 › 48、管理费用"]),
    # 「审计报告」印得和「第八节」一样大，另起一章：后面的「二、」不接「一、公司债券」往下数。
    (["## 第八节 债券情况", "### 一、公司债券", "## 审计报告", "### 二、财务报表", "### 合并利润表"],
     ["第八节 债券情况", "第八节 债券情况 › 一、公司债券", "审计报告", "审计报告 › 二、财务报表",
      "审计报告 › 合并利润表"]),
    # 附注的前两条没留下，从 3 开始：不接着业务回顾里的 2 数。
    (["## 业务回顾", "### 1. 线上", "### 2. 线下", "### 流动资金", "## 综合财务报表附注", "#### 3. 分部资料"],
     ["业务回顾", "业务回顾 › 1. 线上", "业务回顾 › 2. 线下", "业务回顾 › 流动资金", "综合财务报表附注",
      "综合财务报表附注 › 3. 分部资料"]),
    # 4.3 那个标题没认出来：「资产」不写成 4.2 里面的。4.4 照样和 4.2 平级。
    (["## 四、经营情况", "### 4.2 利润表分析", "### 资产", "### 4.4 资本充足情况"],
     ["四、经营情况", "四、经营情况 › 4.2 利润表分析", "四、经营情况 › 资产", "四、经营情况 › 4.4 资本充足情况"]),
])
def test_numbers_say_where_a_section_ends(headings, sections):
    assert under(*headings) == sections


def test_a_line_on_the_cover_is_over_nothing():
    """封面上的公司名、图上的大字印得比哪一章都大。「业务回顾」来了就不归它们管；图的名字、跨页重印的报表名也不是哪一节。"""
    assert under("## 示例控股有限公司", "### 截至六月底止六个月的中期业绩", "### 业务回顾", "#### 门店") == [
        "示例控股有限公司", "示例控股有限公司 › 截至六月底止六个月的中期业绩", "业务回顾", "业务回顾 › 门店"]
    assert under("## 二、行业情况", "### 图 1：市场规模", "### 竞争格局", "## 三、展望") == [
        "二、行业情况", "二、行业情况 › 图 1：市场规模", "二、行业情况 › 竞争格局", "三、展望"]
    assert under("### 合并资产负债表（续）", "#### 合并利润表") == ["合并资产负债表（续）", "合并利润表"]


def test_a_paper_cut_down_to_a_few_chapters_says_which_one_each_passage_is_in():
    """年报、招股书只留了讲生意的几章，第二级标题一定是章名：隔着几级的也写上。只多写了在哪，切成几段、字都一样。"""
    body = "\n\n".join([
        "## 业务介绍", "### 我们的门店", "#### 选址", "##### 地铁站", "地铁站里的门店早上最忙。",
        "### 竞争", "便利店也卖咖啡。", "## 主要风险", "### 豆价风险", "豆价可能上涨。"])
    plain, chaptered = make_chunks(parse(body)), make_chunks(parse(body), chapters=True)
    assert [chunk.text for chunk in chaptered] == [chunk.text for chunk in plain]
    assert plain[0].heading == "选址 › 地铁站"
    assert [chunk.heading for chunk in chaptered] == [
        "业务介绍 › 选址 › 地铁站", "业务介绍 › 竞争", "主要风险 › 豆价风险"]


def long_table(rows: int) -> str:
    lines = ["| 项目（人民币千元） | 2025年 | 2024年 |", "| --- | --- | --- |", "| 非流动资产 |  |  |"]
    lines += [f"| 第{i}号资产 | {i},472,839 | {i},524,521 |" for i in range(1, rows)]
    return f"## 资产\n\n[〔第 8 页〕]({URL}#page=8)\n\n" + "\n".join(lines) + "\n"


def test_a_long_table_says_what_it_is_in_every_passage():
    chunks = make_chunks(parse(long_table(80)))
    assert len(chunks) > 3
    assert all(chunk.text.startswith("〔第 8 页〕\n（") for chunk in chunks)
    assert all(len(chunk.text) < MAX_CHARS + 200 for chunk in chunks)
    assert chunks[1].text.split("\n")[1] == "（接上表：人民币千元，“非流动资产”之下）"
    # 每一行都在，而且只写一次
    rows = [line for chunk in chunks for line in chunk.text.split("\n") if line.startswith("第")]
    assert len(rows) == len(set(rows)) == 79


def test_a_group_heading_stays_with_its_first_row():
    """「每股净亏损：」落在一段的最后一行，「基本」「稀释」就在下一段里，光看那一段不知道是什么的。"""
    share = ["| 每股净亏损 |  |  |", "| 乙类股份 |  |  |", "| 基本 | (0.31) | (0.16) |", "| 稀释 | (0.32) | (0.17) |"]
    for longer in range(40):
        lines = ["| 项目（人民币千元） | 2025年 | 2024年 |", "| --- | --- | --- |"]
        lines += [f"| {'甲' * longer}收入 | 9,472,839 | 9,524,521 |"]
        lines += [f"| 第{i}项费用 | {i},472,839 | {i},524,521 |" for i in range(1, 30)]
        lines[15:15] = share
        texts = [chunk.text for chunk in make_chunks(parse("## 利润表\n\n" + "\n".join(lines)))]
        assert sum("每股净亏损：\n乙类股份：\n基本：2025年 (0.31)" in text for text in texts) == 1, longer
        assert sum(text.count("项费用：") for text in texts) == 29


def test_an_item_the_company_does_not_have_is_not_a_group_heading():
    """A 股的报表照模板列着「拆出资金」「应收保费」，空着，写出来和「流动资产：」一个样。接上表时只写哪一组。"""
    lines = ["| 项目 | 期末余额 | 期初余额 |", "| --- | --- | --- |", "| 流动资产： |  |  |"]
    lines += [f"| 第{i}项资产 | {i},472,839 | {i},524,521 |" for i in range(1, 14)]
    lines += ["| 拆出资金 |  |  |", "| 应收保费 |  |  |", "| 衍生金融资产 |  |  |"]
    lines += [f"| 第{i}项资产 | {i},472,839 | {i},524,521 |" for i in range(14, 40)]
    lines += ["| （一）按经营持续性分类 |  |  |", "| 1.持续经营净利润 | 1,472,839 | 1,524,521 |"]
    _first, *rest = [chunk.text for chunk in make_chunks(parse("## 资产负债表\n\n" + "\n".join(lines)))]
    assert len(rest) >= 2 and all("“流动资产”之下）" in text for text in rest)


def segments(above: str, columns: str = "冰箱 | 空调 | 合计") -> list[str]:
    lines = [f"| （人民币千元） | {columns} |", "| --- | --- | --- | --- |"]
    lines += [f"| 第{i}项收入 | {i},472,839 | {i},524,521 | {i},997,360 |" for i in range(1, 40)]
    return [chunk.text for chunk in make_chunks(parse("### 分部资料\n\n" + above + "\n\n" + "\n".join(lines)))]


@pytest.mark.parametrize("above, when", [
    ("截至2024年12月31日止年度（经重列）", "截至2024年12月31日止年度（经重列）"),
    ("(b) 2024年度及2024年12月31日分部信息列示如下：", "2024年度及2024年12月31日"),
    ("2025年1-6月(未经审计)", "2025年1-6月"),
])
def test_every_passage_of_a_segment_table_says_which_year(above, when):
    """列名是「冰箱｜空调｜合计」，哪一年只写在表前面那一行。拆成几段，后面几段会被当成今年的数。"""
    first, *rest = segments(above)
    assert first.startswith(f"{above}\n（人民币千元）\n") and len(rest) >= 2
    assert all(text.startswith(f"（接上表：{when}，人民币千元）\n") for text in rest)


@pytest.mark.parametrize("above, columns", [
    ("截至2024年12月31日止年度", "2025年 | 2024年 | 变动"),
    ("2025年 2024年", "冰箱 | 空调 | 合计"),
    ("2024年集团收入增长。", "冰箱 | 空调 | 合计"),
])
def test_a_year_that_is_not_the_tables_is_not_written_on_it(above, columns):
    """列名自己写着年份的、前一行写着两个年份的、前一行是正文的，都不写。"""
    assert all(text.startswith("（接上表：人民币千元）\n") for text in segments(above, columns)[1:])


def test_a_table_without_row_names_keeps_the_name_of_its_first_column():
    """「成品酒 | 半成品酒」底下只有一行数：第一个数也写明说的是什么，不当成项目名，「成品酒」也不当成整张表的说明。"""
    part = parse("| 成品酒 | 半成品酒（含基础酒） |\n| --- | --- |\n| 45,227.49 | 312,609.81 |")[0]
    assert part.text == ""
    assert [line for _row, line in table_lines(part)] == ["成品酒 45,227.49；半成品酒（含基础酒） 312,609.81"]
    # 序号、年份开头的行还是项目名
    part = parse("| 序号 | 金额 |\n| --- | --- |\n| 1 | 45,227.49 |\n| 2025 | 312.8 |")[0]
    assert [line for _row, line in table_lines(part)] == ["1：金额 45,227.49", "2025：金额 312.8"]


def test_a_new_group_ends_the_one_before_it():
    """「分行业：」几行以后是「分产品：」：从分产品起的新段落，不再说在「分行业」之下。"""
    lines = ["| 项目 | 营业收入 | 营业成本 |", "| --- | --- | --- |", "| 分行业： |  |  |"]
    lines += [f"| 第{i}类行业 | {i},472,839 | {i},524,521 |" for i in range(1, 30)]
    lines += ["| 分产品： |  |  |"] + [f"| 第{i}种产品 | {i},472,839 | {i},524,521 |" for i in range(1, 60)]
    texts = [chunk.text for chunk in make_chunks(parse("### 主营业务\n\n" + "\n".join(lines)))]
    later = [text for text in texts if "种产品" in text and "类行业" not in text and "\n分产品：" not in text]
    assert later and all("“分产品”之下" in text and "分行业" not in text for text in later)


def test_quoted_passage_marks_exactly_its_rows():
    parts = parse(long_table(80))
    chunks = make_chunks(parts)
    html = to_html(parts, spots_of(parts, [chunks[1].text]))
    assert html.count('<tr class="is-quoted">') == len(chunks[1].spots)
    assert 'class="is-quoted"' not in to_html(parts, spots_of(parts, ["库里没有的一段"]))


def test_page_escapes_what_the_filing_says():
    html = to_html(parse(BODY.replace("门店", "<script>门店</script>")))
    assert "<script>" not in html and "&lt;script&gt;门店" in html
    assert f'<a class="filing-page" href="{URL}#page=2" target="_blank" rel="noopener noreferrer"' in html
    assert '<td class="num">(7)</td>' in html
    assert "javascript:" not in to_html(parse("[〔第 3 页〕](javascript:alert(1))\n\n正文。"))


def test_plain_text_has_no_page_marks_or_bars():
    text = plain_text(parse(BODY))
    assert "〔第" not in text and "|" not in text
    assert "存货：2025年 5,472,839；2024年 1,524,521" in text


# ---- 列表里那一句 ----------------------------------------------------------------------------


def sentence_of(*paragraphs: str) -> str:
    return lead(parse("\n\n".join(paragraphs)))


@pytest.mark.parametrize("line, label, names, values", [
    ("存货：2026年6月 6,101；2025年末 (5,472)", "存货", ("2026年6月", "2025年末"), ("6,101", "(5,472)")),
    ("Sales〔收入〕：52 weeks $297；变动% (20.1)%", "Sales〔收入〕", ("52 weeks", "变动%"), ("$297", "(20.1)%")),
    ("包括：薪酬：本期 nm；上期 增加0.7个百分点", "包括：薪酬", ("本期", "上期"), ("nm", "增加0.7个百分点")),
    ("所得税：2026年 187；2025年 (72)；变动 N/M*；占比 NA", "所得税", ("2026年", "2025年", "变动", "占比"),
     ("187", "(72)", "N/M*", "NA")),
    ("净资产收益率：2025年 23.76；增减 下降2.39个百分点", "净资产收益率", ("2025年", "增减"),
     ("23.76", "下降2.39个百分点")),
    ("截至2026年9月 1,493；截至2025年末 $—", "", ("截至2026年9月", "截至2025年末"), ("1,493", "$—")),
    ("Total：$53,398", "Total", ("",), ("$53,398",)),
    ("Gross margin：2026年第三季度 57.1%；同比变动 150 basis points", "Gross margin", ("2026年第三季度", "同比变动"),
     ("57.1%", "150 basis points")),
    ("有效税率：2026年 21.5%；变动 (1) ppt", "有效税率", ("2026年", "变动"), ("21.5%", "(1) ppt")),
    ("Buildings：30 years", "Buildings", ("",), ("30 years",)),
    ("June 14, 2026：Payment Date June 26, 2026；Dividend Per Share $0.50", "June 14, 2026",
     ("Payment Date", "Dividend Per Share"), ("June 26, 2026", "$0.50")),
    ("流动资产：", "流动资产", (), ()),
    # 说的是哪一样写在后面一两列的。
    ("家电制造：项目 折旧；2025年 金额 1,503；同比增减 -14.54%", "家电制造：项目 折旧", ("2025年 金额", "同比增减"),
     ("1,503", "-14.54%")),
    ("酒类：项目 销售量；单位 吨；2025年 112,960；2024年 161,984", "酒类：项目 销售量；单位 吨", ("2025年", "2024年"),
     ("112,960", "161,984")),
    ("境内主业：公共服务业务；本期 58.33；上期 55.73", "境内主业：公共服务业务", ("本期", "上期"), ("58.33", "55.73")),
])
def test_a_line_of_a_table_goes_back_into_its_cells(line, label, names, values):
    assert filings.row(line) == filings.Row(label, names, values)


def test_a_row_keeps_why_it_changed_apart_from_its_figures():
    line = "应收账款：2026年 56,472；2025年 37,004；变动率 52.61%；变动原因 主要是海外业务增加；另外，备货多了"
    assert filings.row(line) == filings.Row(
        "应收账款", ("2026年", "2025年", "变动率"), ("56,472", "37,004", "52.61%"),
        "变动原因 主要是海外业务增加；另外，备货多了")
    # 前面没有数的，不是写着数的一行。
    assert filings.row("原材料：确定可变现净值的依据 市场价；本期转销的原因 对外销售") is None
    # 头一列的列名里自己带着冒号的。
    assert filings.row("货币资金：本报告期末单位：万元 6,811.14；同比增减 11.37%") == filings.Row(
        "货币资金", ("本报告期末单位：万元", "同比增减"), ("6,811.14", "11.37%"))


@pytest.mark.parametrize("names, wide, expected", [
    (("甲", "乙"), ("甲", "乙"), (0, 1)),
    (("甲", "丙"), ("甲", "乙", "丙"), (0, 2)),
    (("2026", "2025"), ("2026", "变动", "2025", "变动"), (0, 2)),
    # 对不上的、次序反了的、有两种对法的、没有列名的。
    (("丁",), ("甲", "乙"), None), (("乙", "甲"), ("甲", "乙"), None),
    (("变动",), ("2026", "变动", "2025", "变动"), None), (("",), ("甲", ""), None), (("甲", "乙"), ("甲",), None),
])
def test_which_columns_a_row_with_empty_cells_fills(names, wide, expected):
    assert filings.places(names, wide) == expected


@pytest.mark.parametrize("line", [
    "（人民币千元）", "公司靠会员费赚钱。", "－增值服务；", "变动原因：本期 增加较多；上期 主要是销量增加",
    "A quarterly cash dividend was declared on October 14, 2026, and paid on November 13, 2026.",
    "调整项目：(i)以股份为基础的薪酬开支；(ii)收购产生的无形资产摊销。", "",
    "• Gross margin increased 150 basis points", "• increase of 360 basis points; and",
    # 「酒类批发」说的是这家公司，不是这一行的名字。
    "示例酒业销售有限公司：公司类型 子公司；主要业务 酒类批发；注册资本 1,000.00；净利润 5,678.01",
])
def test_words_are_not_taken_for_a_table(line):
    assert filings.row(line) is None


def test_the_preview_is_the_first_line_about_the_companys_own_money():
    assert sentence_of(
        "本公告由示例控股有限公司作出。",
        "据行业机构统计，全球市场收入规模达到 3,000 亿元，同比增长 5%。",
        "• 报告期内，本集团实现收入人民币 20 亿元，同比增长 10%；毛利率 45%。",
    ) == "报告期内，本集团实现收入人民币 20 亿元，同比增长 10%。"


def test_a_filing_with_only_tables_shows_the_revenue_row():
    table = "\n".join([
        "| 项目（人民币元） | 本报告期 | 上年同期 |", "| --- | --- | --- |",
        "| 营业收入 | 200 | 100 |", "| 营业成本 | 9 | 8 |"])
    assert sentence_of("示例股份有限公司", table) == "营业收入：本报告期 200；上年同期 100（人民币元）"


@pytest.mark.parametrize("text", ["", "示例股份有限公司", "本公司董事会保证公告内容真实。"])
def test_no_preview_is_better_than_boilerplate(text):
    assert sentence_of(text) == ""


def test_a_long_preview_is_cut():
    said = sentence_of("期内收入增长 10%，" + "主要由于海外门店增加，" * 30 + "并且毛利率改善。")
    assert len(said) == 180 and said.endswith("…")


def test_a_table_name_goes_with_its_rows_and_not_with_the_text_below():
    lines = [
        "（In thousands）",
        "Gross profit：2026年 $1,338；2025年 $1,425",
        "The increase in gross margin was primarily due to a net increase of 520 basis points, comprised of:",
        "• an increase of 360 basis points;",
        "Revenue：2026年 100%；2025年 100%",
    ]
    assert [filings.name_above(lines, at) for at in range(5)] == [None, 0, None, None, None]
    # 列名写得长的一行还是表格的，下面几行照样有表名。
    rows = ["（百万美元）", "2016年 Losses and expenses incurred through the year", "2017：2016年 $656；2017年 $1,3"]
    assert filings.name_above(rows, 2) == 0


FEES = "Membership fee revenue increased 6% to $1,412, primarily driven by new members and upgrades of old ones."
IN_MILLIONS = "(amounts in millions, except per share data)"
BALANCE = "| In millions | June 27, 2026 | June 28, 2025 |\n| --- | --- | --- |\n| Total assets | 5,718 | 4,945 |"


@pytest.mark.parametrize(("blocks", "with_unit"), [
    # 一章开头说了一次，管到这一章完，小标题隔开的几节都算。
    (["## Item 2—Discussion", IN_MILLIONS, "### Overview", FEES, "## Item 3—Market Risk", FEES], [True, False]),
    (["## Item 2—Discussion", IN_MILLIONS, "### Results", BALANCE, "#### Fees", FEES], [True]),
    # 年报写在章名里。
    ([f"## Item 7—Discussion {IN_MILLIONS}", "### Overview", FEES, "## Item 8—Statements", FEES], [True, False]),
    # 附注的总标题和各条附注一样大。
    (["## Item 8—Statements", "### NOTES TO THE STATEMENTS", IN_MILLIONS, "### Note 5—Equity", FEES, "### Note 6—Fees",
      FEES, "## Item 9—Controls", FEES], [True, True, False]),
    # 底下就是一张表的，说的是那张表。
    (["## Item 8—Statements", "### BALANCE SHEETS", IN_MILLIONS, "(unaudited)", BALANCE, FEES], [False]),
    (["## Item 1—Business", FEES], [False]),
])
def test_the_unit_a_chapter_opens_with_goes_onto_its_amounts(blocks, with_unit):
    chunks = make_chunks(parse("\n\n".join(blocks)))
    said = [line for chunk in chunks for line in chunk.text.split("\n") if "1,412" in line]
    assert ["$1,412〔百万美元〕, primarily" in line for line in said] == with_unit
    assert all(as_filed(line) == FEES for line in said)


def test_the_same_name_in_the_lower_half_of_the_balance_sheet():
    """「Marketable securities」在流动资产里是短期投资，过了「Total current assets」就是长期的。"""
    rows = [("ASSETS:", ""), ("Current assets:", ""), ("Marketable securities", "24"), ("Total current assets", "90"),
            ("Marketable securities", "77"), ("Total assets", "360"), ("Current liabilities:", ""), ("Term debt", "12"),
            ("Total current liabilities", "160"), ("Term debt", "80")]
    table = ["| | June 27, 2026 |", "| --- | --- |", *(f"| {name} | {value} |" for name, value in rows)]
    words = "The company holds the cash it needs for the next twelve months, and invests the rest of it.\n\n" * 3
    text = "\n".join(chunk.text for chunk in make_chunks(parse(f"## 资产负债表\n\n{words}" + "\n".join(table))))
    said = [line.partition("〕")[0] for line in text.split("\n") if line.startswith(("Marketable", "Term"))]
    assert said == ["Marketable securities〔短期投资", "Marketable securities〔长期有价证券", "Term debt〔短期债务",
                    "Term debt〔长期债务"]
