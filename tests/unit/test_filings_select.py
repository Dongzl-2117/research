"""财报挑章节、收拾格式文字、写成 Markdown。公司和数字都是编的。"""

from collections import Counter

import pytest

from researchlib.filings.pdf import Block, Filing, Table
from researchlib.filings.select import choose, filing_article, notes_ready, style_of, tidy
from researchlib.filings.text import arabic_dates, plain, simplify


def head(text: str, level: int = 3, page: int = 1) -> Block:
    return Block("h", page, text, level, last_page=page)


def para(text: str, page: int = 2) -> Block:
    return Block("p", page, text, last_page=page)


def grid(*rows, header: bool = True, page: int = 2) -> Block:
    table = Table([list(row) for row in rows], 0, 0, page, 1 if header else 0, (1, 2, 3), False, page)
    return Block("t", page, table=table, last_page=page)


def kept(blocks, market: str = "cn", *, whole: bool = False) -> list[str]:
    return [block.text for block in choose(blocks, market, whole=whole).blocks if block.kind == "p"]


# ---- 繁体、日期 ------------------------------------------------------------------------------


@pytest.mark.parametrize("written, read", [
    ("截至二零二六年九月三十日止三個月", "截至2026年9月30日止三个月"),
    ("二〇二五年十二月三十一日", "2025年12月31日"),
    ("二零二五/二六年財年", "2025/26年财年"),
    ("第三季度收入隨著會員增加而上升", "第三季度收入随着会员增加而上升"),
    ("著作權", "著作权"),
    ("「經調整」溢利", "“经调整”溢利"),
    ("Revenue 2026", "Revenue 2026"),
])
def test_filings_are_written_the_way_the_library_is(written, read):
    assert plain(written) == read


def test_numbers_and_ordinary_text_are_left_alone():
    assert simplify("5,472,839千元") == "5,472,839千元"
    assert arabic_dates("一百二十家门店、三个月、十五天") == "一百二十家门店、三个月、十五天"


# ---- 编号写法 --------------------------------------------------------------------------------


@pytest.mark.parametrize("title, style, number, bare", [
    ("第三节 管理层讨论与分析", "chapter", 3, "管理层讨论与分析"),
    ("十二、分部信息", "cn", 12, "分部信息"),
    ("（一）主要业务", "(cn)", 1, "主要业务"),
    ("5. 存货", "n", 5, "存货"),
    ("(2) 应收账款", "(n)", 2, "应收账款"),
    ("经营情况", "plain", 0, "经营情况"),
    ("四  合并财务报表项目附注(续)", "cn", 4, "合并财务报表项目附注(续)"),
    ("一般风险准备", "plain", 0, "一般风险准备"),
])
def test_heading_marks(title, style, number, bare):
    assert style_of(title) == (style, number, bare)


# ---- A 股年报：只留经营和财务 ----------------------------------------------------------------


def annual_report() -> list[Block]:
    return [
        head("第一节 重要提示、目录和释义", 2), para("本公司董事会保证年度报告内容真实。"),
        head("第二节 公司简介和主要财务指标", 2),
        head("一、公司信息"), para("注册地址在某市。"),
        head("二、主要会计数据和财务指标"), para("营业收入增长 12%。"),
        head("第三节 管理层讨论与分析", 2),
        head("一、报告期内公司所处的行业情况"), para("行业需求平稳。"),
        head("二、募集资金使用情况"), para("专户余额若干。"),
        head("第四节 公司治理", 2),
        head("一、股东大会情况"), para("召开一次。"),
        head("第十节 财务报告", 2),
        head("二、财务报表"), head("1、合并资产负债表", 4), para("合并报表的数。"),
        head("2、母公司资产负债表", 4), para("母公司报表的数。"),
        head("五、重要会计政策及会计估计"), head("16、存货", 4), para("存货按成本计价。"),
        head("七、合并财务报表项目注释"), head("8、存货", 4), para("库存商品 82 万元。"),
        head("9、政府补助", 4), para("补助若干。"),
        head("十九、母公司财务报表主要项目注释"), head("1、应收账款", 4), para("母公司应收。"),
    ]


def test_annual_report_keeps_business_and_consolidated_figures():
    assert kept(annual_report()) == ["营业收入增长 12%。", "行业需求平稳。", "合并报表的数。", "库存商品 82 万元。"]


def test_numbering_that_starts_over_is_the_parent_company_part():
    """「母公司财务报表主要项目注释」这行标题没认出来：编号从头再来，分不清口径的不要。"""
    blocks = [
        head("第十节 财务报告", 2), head("七、合并财务报表项目注释"),
        head("1、货币资金", 4), head("8、存货", 4), para("合并的存货。"),
        head("1、应收账款", 4), para("母公司应收。"),
    ]
    assert kept(blocks) == ["合并的存货。"]


def test_chapter_name_printed_on_every_page_does_not_restart_the_chapter():
    blocks = [head("第三节 管理层讨论与分析", 2), head("一、经营情况"), para("甲。"),
              head("第三节 管理层讨论与分析", 2, page=3), para("乙。", 3)]
    assert kept(blocks) == ["甲。", "乙。"]


# ---- 港股业绩公告：默认都要，去掉格式文字 ----------------------------------------------------


def test_hong_kong_announcement_drops_only_the_boilerplate():
    blocks = [
        head("业务回顾"), para("会员收入增长。"),
        head("简明综合收益表"), para("收入 200。"),
        head("附注"), head("2. 编制基准", 4), para("按准则编制。"),
        head("3. 分部资料", 4), para("网络业务收入 120。"),
        head("9. 每股盈利", 4), para("加权平均股数若干。"),
        head("企业管治"), para("已遵守守则。"), head("审核委员会", 4), para("由三名成员组成。"),
        head("购回股份"), para("期内购回若干股。"),
    ]
    assert kept(blocks, "hk", whole=True) == ["会员收入增长。", "收入 200。", "网络业务收入 120。", "期内购回若干股。"]


# ---- 勾选题、封面、单位 ----------------------------------------------------------------------


def bodies(blocks) -> list[str]:
    return [block.text for block in tidy(blocks) if block.kind == "p"]


def test_tick_box_questions_answered_no_are_dropped():
    blocks = [
        para("报告期内利润构成或利润来源发生重大变动的详细说明"), para("□适用 ☑不适用"),
        para("是否存在被控股股东占用资金 □是 √否"),
        para("主要销售客户情况 √适用 □不适用"), para("前五名客户占 30%。"),
    ]
    assert bodies(blocks) == ["主要销售客户情况", "前五名客户占 30%。"]


def test_cover_lines_and_share_class_notice_are_dropped():
    blocks = [
        para("香港交易所对本公告的内容概不负责，对其准确性亦不发表任何声明。", 1),
        para("示例控股有限公司", 1),
        para("本公司透过不同投票权架构控制，每股可投十票。", 1),
        para("期内收入为人民币 20 亿元，同比增长 10%。", 1),
    ]
    assert bodies(blocks) == ["期内收入为人民币 20 亿元，同比增长 10%。"]


def test_who_prepared_the_statement_is_dropped_but_its_date_and_unit_stay():
    blocks = [para("2026年1—9月"), para("编制单位：示例酒业股份有限公司"), para("编制单位: 示例酒业股份有限公司"),
              para("单位：元"), grid(["项目", "2026年", "2025年"], ["营业收入", "200", "100"])]
    tidied = tidy(blocks)
    assert [block.text for block in tidied if block.kind == "p"] == ["2026年1—9月"]
    assert "元" in tidied[-1].table.rows[0][0]


def test_headings_with_nothing_under_them_are_dropped():
    blocks = [head("一、甲", 3), head("二、乙", 3), para("有内容。"), head("三、丙", 3)]
    assert [block.text for block in tidy(blocks)] == ["二、乙", "有内容。"]


def test_unit_line_moves_into_the_table():
    blocks = tidy([para("单位：万元 币种：人民币"), grid(["项目", "2025年", "2024年"], ["收入", "2", "1"])])
    assert [block.kind for block in blocks] == ["t"]
    assert blocks[0].table.rows[0] == ["项目（人民币万元）", "2025年", "2024年"]


def test_words_repeated_over_every_column_are_written_once():
    over = "未经审核 截至9月30日止三个月 {} 人民币百万元"
    head_row = ["", over.format("2026年"), over.format("2025年")]
    table = tidy([grid(head_row, ["收入", "200", "100"])])[0].table
    assert table.rows[0] == ["（未经审核，截至9月30日止三个月，人民币百万元）", "2026年", "2025年"]


def test_a_unit_between_the_date_and_the_audit_label_is_written_once():
    """资产负债表两列一个未审、一个已审，单位夹在中间。单位提到表头第一格，核对引用时才知道乘几。"""
    head_row = ["", "附注七", "于2026年6月30日 人民币千元 （未经审核）", "于2025年12月31日 人民币千元 （经审核）"]
    table = tidy([grid(head_row, ["存货", "16", "6,101", "5,472"])])[0].table
    assert table.rows[0] == ["（人民币千元）", "附注七", "于2026年6月30日 （未经审核）", "于2025年12月31日 （经审核）"]


def test_columns_in_different_currencies_keep_their_own_unit():
    head_row = ["", "2025年 人民币千元", "2026年 人民币千元", "2026年 千美元"]
    table = tidy([grid(head_row, ["收入", "100", "200", "28"])])[0].table
    assert table.rows[0] == head_row


@pytest.mark.parametrize(("head_row", "caption"), [
    # 居中印在列名底下，落进了当中一列
    (["", "2025 人民币", "2026 人民币 （以百万计，百分比除外）", "2026 美元", "%同比 变动"],
     ["（以百万计，百分比除外）", "2025 人民币", "2026 人民币", "2026 美元", "%同比 变动"]),
    (["", "9月30日止三个月 2025年", "9月30日止三个月 2026年 （人民币千元）"],
     ["（9月30日止三个月，人民币千元）", "2025年", "2026年"]),
    # 只说一列的不动
    (["", "股份数目（以千计）", "行使价"], ["", "股份数目（以千计）", "行使价"]),
])
def test_a_unit_for_every_column_moves_out_of_the_one_it_landed_in(head_row, caption):
    table = tidy([grid(head_row, ["收入", *["1,234"] * (len(head_row) - 1)])])[0].table
    assert table.rows[0] == caption


def test_the_unit_printed_on_top_of_a_page_is_written_on_its_tables():
    """续页的单位印在页首，跟着页眉去掉了，由 Filing.units 记着。自己写了百万元的、数门店的、只有小数的不添。"""
    filing = Filing(3, [
        grid(["", "2026年 人民币", "2026年 美元"], ["收入", "309,593", "46,177"], page=2),
        grid(["", "2026年 人民币百万元"], ["收入", "309,593"], page=2),
        grid(["", "2026年"], ["门店数量", "1,524"], page=2),
        grid(["", "2026年"], ["每股盈利", "1.52"], page=2),
        grid(["", "2026年 人民币"], ["存货", "82,115"], page=3),
    ], Counter(), units={2: "（以百萬計，每股數據除外）"})
    body, _picked = filing_article(filing, "hk", whole=True)
    assert [line for line in body.split("\n") if line.startswith("| ") and "2026年" in line] == [
        "| （以百万计，每股数据除外） | 2026年 人民币 | 2026年 美元 |",
        "|  | 2026年 人民币百万元 |",
        "|  | 2026年 |",
        "|  | 2026年 |",
        "|  | 2026年 人民币 |",
    ]


# ---- 写成文章 --------------------------------------------------------------------------------


def test_article_marks_every_page_and_links_to_the_original():
    filing = Filing(3, [
        head("业務回顧", 2), para("會員收入增長。", 1), para("另一段。", 2),
        grid(["", "二零二六年", "二零二五年"], ["收入", "200", "100"], page=3),
        para("# 代表若干。", 3),
    ], Counter())
    body, picked = filing_article(filing, "hk", whole=True, url="https://example.invalid/a.pdf")
    assert body.split("\n\n") == [
        "## 业务回顾",
        "[〔第 1 页〕](https://example.invalid/a.pdf#page=1)",
        "会员收入增长。",
        "[〔第 2 页〕](https://example.invalid/a.pdf#page=2)",
        "另一段。",
        "[〔第 3 页〕](https://example.invalid/a.pdf#page=3)",
        "|  | 2026年 | 2025年 |\n| --- | --- | --- |\n| 收入 | 200 | 100 |",
        "＃ 代表若干。\n",
    ]
    assert picked.kept == picked.total > 0


# ---- 财务报表附注：没加粗的标题、每页重印的几行、只说一次的单位 --------------------------------


def notes_kept(blocks) -> list[str]:
    return kept(notes_ready(blocks, "cn"))


def test_note_titles_that_are_not_bold_are_still_titles():
    assert notes_kept([
        head("第八节 财务报告", 2),
        para("二  主要会计政策和会计估计"), para("(12) 存货"), para("存货按成本与可变现净值孰低计量。"),
        para("四  合并财务报表项目附注"), para("(9) 存货"), para("存货明细。"),
        para("(10) 固定资产"), para("固定资产明细。"), para("41、销售费用"), para("销售费用明细。"),
        para("十八  公司财务报表主要项目附注"), para("(1) 营业收入"), para("母公司的收入。"),
    ]) == ["存货明细。", "销售费用明细。"]


def note_page(page: int, *blocks: Block, first: bool = False) -> list[Block]:
    top = ["某某股份有限公司", "2025年度财务报表附注", "(除特别注明外，金额单位为人民币千元)"]
    mark = "四  合并财务报表项目附注" + ("" if first else "(续)")
    return [*(para(line, page) for line in (*top, mark)), *blocks]


def note_pages() -> list[Block]:
    blocks = [head("第八节 财务报告", 2, 1)]
    for page in range(2, 14):
        amounts = grid(["", "2025年末", "2024年末"], ["原材料", f"{page},472,839", "1,524,521"], page=page)
        blocks += note_page(page, para(f"({page}) {'存货' if page == 2 else '固定资产'}", page), amounts,
                            first=page == 2)
    return blocks


def test_lines_printed_on_top_of_every_page_of_the_notes_are_dropped():
    read = [block.text for block in notes_ready(note_pages(), "cn") if block.kind != "t"]
    assert "某某股份有限公司" not in read and "(除特别注明外，金额单位为人民币千元)" not in read
    assert read.count("2025年度财务报表附注") == 1  # 第一次出现的留着，后面靠它分章节
    assert "(13) 固定资产" in read


def test_a_unit_said_once_is_written_on_every_table():
    tables = tidy(choose(notes_ready(note_pages(), "cn"), "cn", whole=False).blocks)
    assert [block.table.rows[0][0] for block in tables if block.kind == "t"] == ["（金额单位：人民币千元）"]


@pytest.mark.parametrize("said, unit", [
    ("财务附注中报表的单位为：元", "元"),
    ("财务报表及附注的单位为：千元", "千元"),
    ("本公司编制本财务报表所采用的货币为人民币，除有特别说明外，均以人民币千元为单位表示。", "人民币千元"),
    ("（除特别注明外，货币单位均以人民币百万元列示）", "人民币百万元"),
    ("本财务报表以人民币列示，除特别注明外，均四舍五入取整到百万元。", "人民币百万元"),
])
def test_ways_of_saying_the_unit_once(said, unit):
    blocks = [head("第八节 财务报告", 2), para(said), head("1、存货", 4), grid(["", "期末"], ["原材料", "5,472,839"])]
    assert [block.text for block in notes_ready(blocks, "cn")][-2] == f"金额单位：{unit}"
    # 下一章不算数。
    later = notes_ready([*blocks, head("第九节 其他", 2), grid(["", "期末"], ["甲", "5,472,839"])], "cn")
    assert later[-2].kind == "h"


def test_a_unit_is_not_put_on_people_shares_or_tables_that_have_their_own():
    said = [head("第八节 财务报告", 2), para("(除特别注明外，金额单位为人民币千元)")]
    for table in (
        grid(["专业", "人数"], ["生产人员", "93,559"]),
        grid(["", "期末 人民币元"], ["原材料", "5,472,839"]),
        grid(["", "期末"], ["股份总数（股）", "5,472,839"]),
    ):
        assert notes_ready([*said, head("1、甲", 4), table], "cn")[-2].text == "1、甲"
    own = notes_ready([*said, para("单位：万元"), grid(["", "期末"], ["原材料", "5,472,839"])], "cn")
    assert own[-2].text == "单位：万元"


def test_a_table_split_in_two_keeps_the_unit_of_its_first_part():
    first, second = grid(["", "期末"], ["资产", "5,472,839"]), grid(["", "期末"], ["负债", "1,524,521"])
    blocks = [head("一、主要财务数据"), para("单位：元 币种：人民币"), first, second, head("二、股东情况"),
              grid(["", "持有"], ["甲", "5,472,839"])]
    ready = notes_ready(blocks, "cn")
    assert [block.text for block in ready if block.kind == "p"] == ["单位：元 币种：人民币"] * 2
    assert [b.table.rows[0][0] for b in tidy(ready) if b.kind == "t"] == ["（人民币元）", "（人民币元）", ""]


@pytest.mark.parametrize("line, caption", [
    ("编制单位：某某股份有限公司 2026年3月31日 单位：元", "单位：元"),
    ("单位：千元 币种：人民币 审计类型：未经审计", "人民币千元"),
    ("利润表 单位：元", "利润表 单位：元"),
])
def test_a_unit_written_after_something_else_on_the_line(line, caption):
    [table] = tidy([para(line), grid(["项目", "本期"], ["营业收入", "5,472,839"])])
    assert table.table.rows[0][0] == f"项目（{caption}）"


def test_statements_named_with_a_period_or_continued_are_kept():
    assert kept([
        head("第八节 财务报告", 2),
        head("2026年6月30日合并资产负债表"), para("资产。"), head("合并资产负债表 - 续"), para("负债。"),
        head("母公司股东权益变动表 - 续"), para("母公司的数。"),
        head("截至2026年6月30日止六个月期间合并及公司利润表"), para("利润。"),
        head("2026年半年度合并及公司现金流量表（续）"), para("现金。"),
        head("(一) 公司基本情况", 4), para("公司概况。"),
        head("(五) 合并财务报表项目注释", 4), head("9、存货", 4), para("存货明细。"),
    ]) == ["资产。", "负债。", "利润。", "现金。", "存货明细。"]


def test_a_section_after_a_heading_that_was_missed_is_read_on_its_own():
    """「七、（续）」每页重印，中间夹着没编号的小标题：后面的「十八、」不能算在「2、或有事项」底下。"""
    assert kept([
        head("第十节 财务报告", 2),
        head("七、合并财务报表项目注释"), head("1、在建工程", 4), para("在建明细。"),
        head("工程物资", 4), para("物资明细。"),  # 后面没有「2、」，当它是新的一节
        head("3、营业收入和营业成本", 4), para("收入明细。"),
        head("七、合并财务报表项目注释（续）"), head("4、销售费用", 4), para("费用明细。"),
        head("十六、承诺及或有事项"), head("2、或有事项", 4), para("担保若干。"),
        head("十八、其他重要事项"), head("1、分部报告", 4), para("分部明细。"),
        head("十九、母公司财务报表主要项目注释"), head("1、营业收入和营业成本", 4), para("母公司收入。"),
    ]) == ["在建明细。", "收入明细。", "费用明细。", "分部明细。"]
