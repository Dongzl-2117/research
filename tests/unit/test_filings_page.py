"""财报的阅读页：表头分层、单位只写一遍、标题分级和目录。样本全是编的。"""

import re

import pytest

from researchlib.filings.article import parse
from researchlib.filings.page import contents, outline, to_html

URL = "https://www1.hkexnews.hk/listedco/x.pdf"


def table(columns: list[str], *rows: str) -> str:
    lines = [" | ".join(columns), " | ".join(["---"] * len(columns)), *rows]
    return "\n".join(f"| {line} |" for line in lines)


def head(html: str) -> list[list[str]]:
    """表头几行，一格写成「字 x占几列 y占几行」。"""
    found = []
    for line in re.findall(r"<tr>(.*?)</tr>", re.search(r"<thead>(.*?)</thead>", html, re.S)[1]):
        cells = []
        for attributes, text in re.findall(r"<th([^>]*)>(.*?)</th>", line):
            spans = [re.search(rf'{name}="(\d+)"', attributes) for name in ("colspan", "rowspan")]
            cells.append(re.sub(r"<[^>]+>", "", text) + "".join(
                f" {mark}{span[1]}" for mark, span in zip("xy", spans, strict=True) if span))
        found.append(cells)
    return found


def note(html: str) -> str:
    found = re.search(r'<p class="ft-note">(.*?)</p>', html)
    return re.sub(r"<[^>]+>", "", found[1]) if found else ""


def test_what_every_column_repeats_is_written_once_above_the_table():
    names = [f"截至6月30日止六个月 {year}年 （人民币百万元）" for year in (2026, 2025)]
    html = to_html(parse(table(["（未经审核）", *names, "变动 （%）"], "鞋类 | 17,158 | 16,390 | 4.7")))
    assert note(html) == "截至6月30日止六个月，未经审核，人民币百万元"
    assert head(html) == [["", "2026年", "2025年", "变动 （%）"]]


def test_columns_under_one_period_are_grouped_as_on_paper():
    half, nine = "截至9月30日止三个月", "截至9月30日止九个月"
    html = to_html(parse(table(
        ["项目（人民币千元）", f"{half} 2026年", f"{half} 2025年", f"{nine} 2026年", f"{nine} 2025年"],
        "收入 | 9,100 | 8,200 | 27,300 | 24,600")))
    assert note(html) == "人民币千元"
    assert head(html) == [[" y2", f"{half} x2", f"{nine} x2"], ["2026年", "2025年"] * 2]


def test_a_period_split_into_amount_and_share_keeps_both():
    amount, share = "（人民币百万元）", "（占收入百分比）"
    names = [f"{year}年 {what}" for year in (2026, 2025) for what in (amount, share)]
    html = to_html(parse(table(["", *names], "鞋类 | 17,158 | 39.5 | 16,390 | 42.5")))
    assert head(html) == [[" y2", "2026年 x2", "2025年 x2"], [amount, share] * 2]


def test_the_two_dates_a_word_leads_into_stay_whole():
    """「截至 2025年12月31日」在原件上是两行，各列都有的「截至」不单独提出来。"""
    dates = ["截至 2025年12月31日", "截至 2026年6月30日"]
    html = to_html(parse(table(["（人民币千元）", *dates], "存货 | 1,020 | 900")))
    assert head(html) == [["", *dates]] and note(html) == "人民币千元"


def test_english_names_split_at_the_period_not_inside_a_date():
    ended = "Three Months Ended Sep"
    html = to_html(parse(table(
        ["", f"{ended} 26, 2026", f"{ended} 27, 2025", "Interest income", "Interest expense"],
        "Total net sales of the retail channel | $5,900 | $5,265 | $12 | $9")))
    assert head(html) == [
        [" y2", "Three Months Ended x2", "Interest income y2", "Interest expense y2"], ["Sep 26, 2026", "Sep 27, 2025"]]


def test_group_rows_span_the_table_and_totals_stand_out():
    html = to_html(parse(table(
        ["（人民币千元）", "附注", "2026年", "2025年"],
        "流动资产： | | |", "存货 | 7 | 1,020 | 900", "应收账款 | 8 | 80 | 70", "流动资产合计 | | 1,100 | 970")))
    assert '<tr class="head"><td colspan="4"><span>流动资产：</span></td></tr>' in html
    assert '<tr><td>存货</td><td class="note">7</td><td class="num">1,020</td><td class="num">900</td></tr>' in html
    assert '<tr class="sum"><td>流动资产合计</td>' in html


@pytest.mark.parametrize(("name", "bold"), [
    ("经营盈利", True), ("毛利╱（亏损）", True), ("三、营业利润（亏损以“－”号填列）", True),
    ("经营活动所得现金净额⁽¹⁾", True),
    ("负债总额", True), ("本集团", True), ("其他收益净额", False), ("按总额基准确认收益", False), ("毛利率", False),
    ("分占联营公司盈利╱（亏损）净额", False), ("总部费用", False)])
def test_totals_and_results_are_bold(name, bold):
    html = to_html(parse(table(["（人民币千元）", "2026年", "2025年"], f"{name} | 1,100 | 970")))
    assert ('<tr class="sum">' in html) == bold


def test_english_rows_go_by_their_chinese_names():
    said = "Gross margin increased due to a favorable mix of products and lower component costs."
    rows = table(["In millions 〔百万美元〕", "2026", "2025"], "Cost of sales | 700 | 620", "Gross margin | 400 | 350")
    html = to_html(parse(f"{said}\n\n{rows}"))
    assert html.count('<tr class="sum">') == 1 and '<tr class="sum"><td>Gross margin' in html


def test_the_empty_rows_of_a_template_are_not_headings():
    """A 股的报表照模板把「拆出资金」「应收保费」也列上，没有数：小字带过，不当小标题。"""
    html = to_html(parse(table(
        ["项目", "期末余额", "期初余额"], "流动资产： | |", "货币资金 | 1,020 | 900", "拆出资金 | |", "应收保费 | |",
        "存货 | 80 | 70")))
    assert html.count('<tr class="head">') == 1 and html.count('<tr class="nil">') == 2


def test_a_run_of_empty_rows_is_what_the_company_does_not_have():
    """伊利受限资产表上的「存货」「固定资产」照模板列着、都空着：连着四行以上的不当小标题，标了号的才是。"""
    names = ["项目", "期末余额", "期初余额"]
    html = to_html(parse(table(
        names, "三、受限资产 | |", "存货 | |", "固定资产 | |", "无形资产 | |", "保证金 | 40 | 30")))
    assert html.count('<tr class="head">') == 1 and html.count('<tr class="nil">') == 3
    html = to_html(parse(table(names, "资产 | |", "流动资产 | |", "存货 | 40 | 30")))
    assert html.count('<tr class="head">') == 2


def test_long_names_over_short_cells_have_room():
    """「是否超过获批额度」底下只写着「否」：要左右滑的表上留出宽来，不挤成一行一个字；放得下的表照旧。"""
    names = ["关联方", "交易内容", "定价原则", "关联交易金额", "获批的交易额度", "是否超过获批额度", "结算方式"]
    html = to_html(parse(table(names, "甲公司|提供物流和仓储服务|参照市场价格协商|35,519|90,000|否|按合同约定")))
    assert '<th style="min-width: 3.6em">是否超过获批额度</th>' in html
    assert "min-width" not in to_html(parse(table(["项目", "是否超过获批额度", "金额"], "甲公司|否|12")))


def test_the_reason_for_a_change_goes_under_its_row():
    """A 股的「变动原因」一列，在手机上挤成十几行：写到这一行的下面。从这一行点进来，两行都标出来。"""
    why = "主要是为明年春节备货增加所致，原材料价格也比上年同期高"
    names = ["项目（单位：元）", "本期", "上期", "变动原因"]
    text = table(names, f"存货 | 1,020 | 900 | {why}", "应收账款 | 80 | 70 |")
    html = to_html(parse(text), {(0, 0)})
    assert note(html) == "单位：元，每行下面写着变动原因" and head(html) == [["", "本期", "上期"]]
    assert ('<tr class="has-why is-quoted"><td>存货</td><td class="num">1,020</td><td class="num">900</td></tr>'
            f'<tr class="why is-quoted"><td colspan="3"><div>{why}</div></td></tr>'
            '<tr><td>应收账款</td>') in html


def test_a_long_sentence_alone_in_a_row_of_figures_goes_under_it():
    said = "示例雨伞集团和示例雨具有限公司是一致行动人，未知其他股东有关联关系。"
    html = to_html(parse(table(["股东", "股数", "比例"], "示例雨伞集团 | 1,020 | 5.1", f"关联关系的说明 | {said} |")))
    assert f'<tr class="why"><td colspan="3"><div>{said}</div></td></tr>' in html


def test_words_among_figures_may_wrap():
    html = to_html(parse(table(
        ["", "2026年", "2025年"], "收入 | 1,020 | 900", "利息 | 1,100 | 970", "借款 | 人民币1,690.85亿元 | 80")))
    assert '<td class="num words">人民币1,690.85亿元</td>' in html


def test_columns_of_words_keep_room_for_a_few_characters():
    html = to_html(parse(table(
        ["股东", "性质", "股数", "说明一", "说明二"],
        "示例雨伞集团 | 境内非国有法人 | 1,020 | 有 | 用于向银行申请一笔三年期的贷款，到期以后解除质押，下同")))
    assert '<td class="mid">境内非国有法人</td>' in html and '<td>有</td>' in html
    assert html.count('class="why"') == 1  # 末一列是说明，写到下面


def test_a_few_characters_are_not_broken_one_to_a_line():
    """「境外法人」四个字，在挤满十列的表里会折成四行。"""
    rows = ["示例雨伞集团 | 境外法人 | 1,020", "示例雨具公司 | 国家 | 900"]
    html = to_html(parse(table(["股东", "性质", "股数"], *rows)))
    assert '<td class="short">境外法人</td><td class="num">1,020</td>' in html


def test_the_names_stay_in_view_when_the_first_column_only_counts():
    """前十名股东头一列是「序号」：往右滑的时候，留在左边的是股东名称。「合计」也写到名称那一列。"""
    names = ["序号", "股东名称", "股东性质", *[f"第{i}季度" for i in range(1, 7)]]
    figures = " | ".join(["1,234,567"] * 6)
    html = to_html(parse(table(names, f"1 | 示例雨伞集团有限公司 | 境外法人 | {figures}",
                               f"2 | 示例雨具有限公司 | 国家 | {figures}", f"合计 | | | {figures}")))
    assert '<div class="ft is-numbered has-names" style="--label: 10.3em">' in html
    assert '<th>序号</th><th class="name">股东名称</th>' in html
    assert '<td>1</td><td class="name">示例雨伞集团有限公司</td>' in html
    assert '<tr class="sum"><td></td><td class="name">合计</td>' in html


@pytest.mark.parametrize("rows", [
    ["1 | 1,020 | 900", "2 | 800 | 700"],  # 后面都是数，没有名称
    ["1 | 示例雨伞集团 | 900", "乙类 | 示例雨具公司 | 700"]])  # 写着「序号」，底下夹着名字
def test_other_tables_keep_their_first_column_in_view(rows):
    assert "is-numbered" not in to_html(parse(table(["序号", "名称", "金额"], *rows)))


def test_names_written_again_halfway_down_look_like_names():
    html = to_html(parse(table(
        ["", "营业收入", "营业成本"], "饮料 | 1,020 | 900", "分地区 | 营业收入 | 营业成本", "境内 | 800 | 700")))
    assert '<tr class="again"><th>分地区</th><th class="num">营业收入</th><th class="num">营业成本</th></tr>' in html


@pytest.mark.parametrize(("figures", "small"), [
    (["1,020", "900"], ""), (["156,056,455,750.74", "99,094,101,234.10"], "11.8px")])
def test_long_figures_use_smaller_type_on_a_phone_so_nothing_is_cut_off(figures, small):
    html = to_html(parse(table(["项目", "期末余额", "期初余额"], f"买入返售金融资产款 | {' | '.join(figures)}")))
    assert ("--size" in html) == bool(small) and small in html and "--label: 7.0em" in html


def test_a_table_too_wide_for_a_phone_keeps_a_wider_first_column():
    names = [f"第{i}季度" for i in range(1, 9)]
    line = " | ".join(["1,234,567"] * 8)
    html = to_html(parse(table(["（人民币千元）", *names], f"归属于母公司股东的净利润 | {line}", f"收入 | {line}")))
    assert "--label: 10.5em" in html and "--size" not in html
    html = to_html(parse(table(["（人民币千元）", *names], f"营业收入 | {line}", f"净利润 | {line}")))
    assert "--label: 4.3em" in html  # 行名都短，地方让给后面的列


def test_the_page_number_sits_in_the_next_block_not_on_its_own_line():
    html = to_html(parse("\n\n".join([
        f"[〔第 7 页〕]({URL}#page=7)", "## 业务回顾", "上半年新开门店 120 家。", "〔第 8 页〕", "下半年放慢。"])))
    assert re.search(r'<h2 id="s1"><a class="filing-page" href="[^"]+#page=7"[^>]*>第 7 页</a>业务回顾</h2>', html)
    assert '<p><span class="filing-page">第 8 页</span>下半年放慢。</p>' in html


@pytest.mark.parametrize(("text", "opening"), [
    ("• 直营门店增加", '<p class="point"><span>•</span>直营门店增加'),
    ("– 第一级估值：公开报价", '<p class="point is-deep"><span>–</span>第一级估值'),
    ("(iv) 金融负债的变动", '<p class="point is-numbered"><span>(iv)</span>金融负债的变动'),
    ("ii）云与算力服务", '<p class="point is-numbered"><span>ii）</span>云与算力服务'),
    ("* 不包括联营公司", '<p class="fine">* 不包括联营公司'),
    ("-12.5% 是上年的数", "<p>-12.5% 是上年的数"),
])
def test_points_hang_and_footnotes_are_small(text, opening):
    assert to_html(parse(text)).startswith(opening)


REPORT = "\n\n".join([
    "## 管理层讨论及分析", "### 第三季度与上年同期的比较",
    "#### 收入", "收入增长 12%。", "#### 销售成本", "成本增长 8%。",
    "## 财务资料", "### 综合损益表", table(["", "2026年"], "收入 | 9,100"),
    "### 综合损益表（续）", table(["", "2026年"], "税项 | 100"),
])


def test_the_contents_follow_the_levels_and_skip_a_page_that_goes_on():
    parts = parse(REPORT)
    assert [(item.depth, item.text) for item in contents(parts)] == [
        (1, "管理层讨论及分析"), (2, "第三季度与上年同期的比较"), (3, "收入"), (3, "销售成本"),
        (1, "财务资料"), (2, "综合损益表")]
    html = to_html(parts)
    for item in contents(parts):
        assert re.search(rf'<h{item.depth + 1} id="{item.anchor}">{re.escape(item.text)}<', html)


def test_headings_of_one_size_are_chapters_only_when_they_are_few_and_name_a_part():
    def depths(names):
        return set(outline(parse("\n\n".join(f"### {name}\n\n说明。" for name in names))).values())

    assert depths(["第三季度要点", "财务业绩", "股份回购计划", "资产负债表"]) == {1}
    assert depths([f"第 {n} 项" for n in range(1, 40)]) == {2}
    assert depths(["新产品什么时候上市？", "毛利率为什么下降？"]) == {2}  # 投资者问答，一问一个


def test_a_cell_that_folds_into_two_lines_does_not_push_the_table_off_the_phone():
    def widths(*cells):
        rows = [" | ".join((name, *cells)) for name in ("自产鞋类占比", "自产服装占比")]
        return re.findall(r'<td class="(\w+)">', to_html(parse(table(["", "甲牌", "乙牌"], *rows))))

    assert widths("21.3%（2025年上半年：21.9%）", "11.1%（2025年上半年：9.6%）") == ["mid"] * 4
    long = "一半以上由自己的工厂做，剩下的交给长期合作的供应商，按季度核价。"
    assert widths(long, "全部外包。")[0] == "long"
