"""财报挑章节、收拾格式文字、写成 Markdown。公司和数字都是编的。"""

from collections import Counter

import pytest

from researchlib.filings.pdf import Block, Filing, Table
from researchlib.filings.select import choose, filing_article, style_of, tidy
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
