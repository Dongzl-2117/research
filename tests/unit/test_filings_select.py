"""财报挑章节、收拾格式文字、写成 Markdown。公司和数字都是编的。"""

from collections import Counter

import pytest

from researchlib.filings.pdf import Block, Filing, Table
from researchlib.filings.ranks import filing_article
from researchlib.filings.select import choose, in_plain_chinese, leads, notes_ready, style_of, tidy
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
    ("二零二三至二零二四年A級；二零二二、二零二三及二零二四年", "2023至2024年A级；2022、2023及2024年"),
    ("二零二六上半年、二零二五全年", "2026上半年、2025全年"),
    ("第三季度收入隨著會員增加而上升", "第三季度收入随着会员增加而上升"),
    ("著作權", "著作权"),
    ("用於其一般經營，亦用於潛在投資", "用于其一般经营，亦用于潜在投资"),
    ("「經調整」溢利", "“经调整”溢利"),
    ("Revenue 2026", "Revenue 2026"),
])
def test_filings_are_written_the_way_the_library_is(written, read):
    assert plain(written) == read


def test_numbers_and_ordinary_text_are_left_alone():
    assert simplify("5,472,839千元") == "5,472,839千元"
    assert arabic_dates("一百二十家门店、三个月、十五天") == "一百二十家门店、三个月、十五天"


@pytest.mark.parametrize("line, kind", [
    ("報告期內賬面價值發生重大變動的金額和原因：無", "p"), ("公司是否需要遵守特殊行业的披露要求 否", "p"),
    ("按組合計提壞賬準備", "h"), ("38、營業收入和營業成本", "h")])
def test_a_question_that_carries_its_answer_is_not_a_heading(line, kind):
    """后面的附注会被当成挂在它下面的。"""
    block, = in_plain_chinese(Filing(1, [head(line)], Counter()))
    assert (block.kind, block.text) == (kind, plain(line))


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


def test_the_key_figures_are_kept_when_their_numbering_starts_over():
    """「一、公司基本情况」「二、联系人」之后又是「一、公司主要会计数据和财务指标」：主要会计数据只有合并口径的，要。"""
    blocks = [
        head("第二节 公司简介和主要财务指标", 2), head("一、公司基本情况"), para("公司住所。"),
        head("二、联系人和联系方式"), para("电话。"),
        head("一、公司主要会计数据和财务指标"), head("(一)主要会计数据", 4), para("营业收入 82 亿元。"),
    ]
    assert kept(blocks) == ["营业收入 82 亿元。"]


@pytest.mark.parametrize("title, keeps", [
    ("近三年主要会计数据", True), ("2025年分季度主要财务数据", True), ("非经常性损益项目和金额", True),
    ("公司股票简况", False)])
def test_the_key_figures_are_kept_when_their_titles_are_set_as_plain_text(title, keeps):
    """两地上市的公司里，有的小标题没加粗，和正文一样大：认名字，后面跟着表的才算。"""
    figures = grid(["", "2025年", "2024年"], ["营业收入", "5,472,839", "1,524,521"], page=5)
    blocks = notes_ready(
        [head("公司简介和主要财务指标"), para("公司网址。"), para(title), para("单位：元"), figures], "cn")
    assert (figures in choose(blocks, "cn", whole=False).blocks) is keeps


def test_the_name_of_the_key_figures_in_a_sentence_is_not_a_title():
    lines = ["主要会计数据", "甲。", "乙。", "丙。"]
    blocks = notes_ready([head("第三节 管理层讨论与分析", 2), *map(para, lines)], "cn")
    assert [b.kind for b in blocks] == ["h", "p", "p", "p", "p"]


def test_chapter_name_printed_on_every_page_does_not_restart_the_chapter():
    blocks = [head("第三节 管理层讨论与分析", 2), head("一、经营情况"), para("甲。"),
              head("第三节 管理层讨论与分析", 2, page=3), para("乙。", 3)]
    assert kept(blocks) == ["甲。", "乙。"]


def test_a_report_without_numbered_chapters_is_divided_by_its_big_titles():
    """两地上市的公司不写「第几节」。大标题有的带编号（「8.讨论与分析」），有的不比小标题大。报表后面带编号的是附注。"""
    blocks = [
        head("1.释义", 4), para("本行指某银行。"), head("7.行长致辞", 4), para("全年息差企稳。"),
        head("8.讨论与分析", 4), head("8.2财务报表分析", 5), head("利息净收入", 2), para("利息净收入下降 2%。"),
        head("9.环境和社会责任", 4), para("公益捐赠若干。"), head("10.公司治理", 4), para("召开三次会议。"),
        head("合并资产负债表", 2), para("合并报表的数。"),
        head("1 公司简介", 4), para("本行于某年设立。"), head("9 应收账款", 4), para("应收账款 82 亿元。"),
    ]
    assert kept(blocks) == ["全年息差企稳。", "利息净收入下降 2%。", "合并报表的数。", "应收账款 82 亿元。"]
    titles = [block.text for block in choose(blocks, "cn", whole=False).blocks if block.kind == "h"]
    assert "1 公司简介" not in titles
    named = [head("公司简介"), para("成立于某年。"), head("业务概览"), para("客户 10 亿户。"),
             head("重要事项"), para("无重大诉讼。"), head("董事长报告书"), para("各位股东。")]
    assert kept(named) == ["客户 10 亿户。", "各位股东。"]


def test_a_report_whose_chapters_are_only_big_titles():
    """顺丰 2020 年报：大标题不写「第几节」，也没比小标题大一级。"""
    blocks = [
        head("公司简介和主要财务指标"), head("二、联系方式", 4), para("电话。"),
        head("公司业务概要"), head("（一）主要业务", 4), para("送快递。"),
        head("经营情况讨论与分析"), head("（一）整体财务表现", 4), para("收入增长 12%。"),
        head("重要事项"), para("无重大诉讼。"),
    ]
    assert kept(blocks) == ["送快递。", "收入增长 12%。"]
    both = [head("公司简介及业务概要"), para("造汽车。"), head("公司治理"), para("开会三次。")]
    assert kept(both) == ["造汽车。"]


def test_a_product_named_environment_is_not_the_environment_chapter():
    """格力 2024 年报「环境电器」以后的半章，以前都算成了「环境和社会责任」。"""
    blocks = [head("第三节 管理层讨论与分析", 2), head("四、主营业务分析"), head("热水器", 2), para("热水器卖得好。"),
              head("环境电器", 2), para("净化器。"), head("五、未来发展的展望"), para("明年。"),
              head("环境和社会责任", 2), para("捐款。")]
    assert kept(blocks) == ["热水器卖得好。", "净化器。", "明年。"]


def test_a_small_title_inside_a_dropped_item_does_not_outlive_it():
    """招行年报：「3.7.3 ……坏账准备的计提情况」里的小标题，以前把后面的 3.8、3.9 一起带走了。"""
    blocks = [head("管理层讨论与分析", 2), head("3.7 其他财务信息", 5), head("3.7.3 应收利息及坏账准备的计提情况", 5),
              head("应收利息情况", 3), para("利息若干。"), head("其他应收款坏账准备的提取情况", 3), para("准备若干。"),
              head("3.7.4 现金流量情况", 5), para("流入若干。"), head("3.8 发展战略实施情况", 5),
              para("做大财富管理。")]
    assert kept(blocks) == ["利息若干。", "流入若干。", "做大财富管理。"]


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


def test_a_note_after_the_accounting_standards_is_not_part_of_them():
    """「2.2 应用经修订准则」里有没编号的小标题，后面的「3. 分部资料」接着 1 往下数，不归那个小标题管。"""
    blocks = [
        head("综合财务报表附注"), head("1. 一般资料", 4), para("主要生产家电。"),
        head("2.1 编制基准", 5), para("按准则编制。"), head("2.2 应用经修订准则", 5),
        head("已颁布但尚未生效的准则"), para("并无提前应用。"),
        head("3. 分部资料", 4), head("(a) 冰箱", 5), para("冰箱收入 80。"), head("5. 收入", 4), para("收入 200。"),
        head("企业管治", 2), head("1. 守则", 4), para("已遵守守则。"), head("2. 董事", 4), para("董事若干名。"),
    ]
    assert kept(blocks, "hk", whole=True) == ["冰箱收入 80。", "收入 200。"]


def test_a_note_that_goes_on_over_the_page_does_not_end_the_numbering():
    """「28. 金融风险管理」里有没编号的小标题，下一页又印「28. …（续）」，后面的「29. 资本承担」照样是附注。"""
    blocks = [
        head("财务报表附注"), head("28. 金融风险管理", 4), para("风险若干。"), head("利率概况"), para("利率若干。"),
        head("28. 金融风险管理（续）", 4), head("外汇概况"), para("外汇若干。"),
        head("29. 资本承担", 4), para("承担 3。"), head("31. 收购附属公司", 4), para("代价 20。"),
    ]
    assert kept(blocks, "hk", whole=True) == ["承担 3。", "代价 20。"]


def test_a_section_of_accounting_policies_is_dropped_whole():
    """「重要会计政策信息」单成一节，每页页首都印着：头一次的留下来认节，它下面编了号、没编号的小标题都不要。"""
    blocks = [head("财务报表附注", 2), head("37. 财务报表之批准", 4), para("已获批准。")]
    for page, title in enumerate([
            "(A) 遵例声明", "(F) 其他投资", "权益投资", "(G) 物业、厂房及设备", "(L) 存货", "(T) 雇员福利",
            "(U) 所得税", "(W) 收入", "(Z) 股息"], 3):
        blocks += [head("重要会计政策信息", 2, page), head(title, 5 if title[0] == "(" else 3, page),
                   para("每年都一样。", page)]
    blocks += [head("股息", 2, 12), para("每股 0.82 元。", 12)]
    assert kept(notes_ready(blocks, "hk"), "hk", whole=True) == ["已获批准。", "每股 0.82 元。"]


@pytest.mark.parametrize("name", [
    "未經審計中期簡明合併經營狀況及全面收益表", "未经审计简明合并经营状况及全面（亏损）╱收益表",
    "未经审计中期简明合并资产负债表（续）", "未经审计简明综合全面收益╱（亏损）表",
    "未经审计中期简明合并财务资料附注", "综合财务报表附注（续）", "综合损益及其他全面收入表"])
def test_statements_after_the_governance_section_start_over(name):
    """有的公告先讲企业管治，再放报表和附注。报表的名字各家写法不一样。"""
    blocks = [head("企业管治", 2), para("已遵守守则。"), head("其他资料", 2), para("并无重大事项。"),
              head(plain(name), 2), para("报表里的数。"), head("3. 应收账款", 4), para("应收 9。")]
    assert kept(blocks, "hk", whole=True) == ["报表里的数。", "应收 9。"]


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


def test_sentences_that_only_look_like_the_cover_or_the_signature_stay():
    """「于泰国注册成立的……须缴纳所得税」「于本公告日期，本集团并无重大投资计划」是正文；公司名底下那一行、
    末尾「于本公告日期，本公司董事为……先生」是封面和落款。"""
    said = ["于泰国注册成立的集团实体须就其应课税利润按20%的税率缴纳所得税。",
            "于本公告日期，本集团并无重大投资计划。", "本公司董事会由三名执行董事组成，每季开会一次。"]
    gone = ["（于开曼群岛注册成立的有限公司）", "于本公告日期，本公司董事为执行董事王小明先生及李四女士。",
            "于本公告日期，董事会包括执行董事王小明先生。"]
    assert bodies([para(text) for text in [*said, *gone]]) == said


def test_what_the_first_page_says_in_a_few_words_stays():
    """第一页上短短的几行，公司名和日期不要；要点、带着数的、勾着的、「一、主要财务数据」往后的留下。"""
    names = ["示例控股有限公司", "2026年中期业绩公告", "2026年8月20日"]
    said = ["• 移动客户数达到九亿九千万户", "第三季度财务会计报告是否经审计", "1. 本期收入增长一成，利润增长两成"]
    assert bodies([para(text, 1) for text in [*names, *said]]) == said
    blocks = [para(names[0], 1), head("一、主要财务数据", 3, 1), para("本报告期各项指标如下所示", 1)]
    assert bodies(blocks) == ["本报告期各项指标如下所示"]


def test_a_sentence_about_the_shares_is_not_the_notice_on_the_cover():
    said = "不同投票权架构受益人王小明的持股比例没有变化。"
    assert bodies([para("本公司通过不同投票权架构控制，A类股份持有人每股可投十票。", 1), para(said, 1)]) == [said]


def test_an_answer_of_none_stays_where_the_line_asks_how_many():
    """投资者信息：「库存股份数目」底下写着「无」，说的是没有库存股。别处单写着「无」「不适用」的，是没有内容的空答案。"""
    blocks = [para("库存股份数目", 41), para("无", 41), para("重大资产抵押"), para("不适用"), para("存货增加 12%。")]
    assert bodies(blocks) == ["库存股份数目", "无", "重大资产抵押", "存货增加 12%。"]


@pytest.mark.parametrize("page, left", [(1, ["香港联交所：1234"]), (41, ["股份代号", "香港联交所：1234"])])
def test_the_stock_code_is_left_out_on_the_cover_only(page, left):
    """投资者信息那一页上，「股份代号」是底下几行代号的小标题。"""
    assert [block.text for block in tidy([head("股份代号", 4, page), para("香港联交所：1234", 41)])] == left


def test_who_prepared_the_statement_is_dropped_but_its_date_and_unit_stay():
    blocks = [para("2026年1—9月"), para("编制单位：示例酒业股份有限公司"), para("编制单位: 示例酒业股份有限公司"),
              para("单位：元"), grid(["项目", "2026年", "2025年"], ["营业收入", "200", "100"])]
    tidied = tidy(blocks)
    assert [block.text for block in tidied if block.kind == "p"] == ["2026年1—9月"]
    assert "元" in tidied[-1].table.rows[0][0]


def test_headings_with_nothing_under_them_are_dropped():
    blocks = [head("一、甲", 3), head("二、乙", 3), para("有内容。"), head("三、丙", 3)]
    assert [block.text for block in tidy(blocks)] == ["二、乙", "有内容。"]


def test_a_small_title_printed_again_on_the_next_page_is_dropped():
    """翻了页又印一遍的「(2) 按账龄披露 - 续」「分部资产（续）」，前面写过的不再写；前面没写过的留着。"""
    rows = [["项目", "2026年", "2025年"], ["一年以内", "200", "100"]]
    blocks = [para("(2) 按账龄披露"), para("单位：元"), grid(*rows),
              para("(2) 按账龄披露 - 续", 3), para("单位：元", 3), grid(*rows),
              para("分部资产（续）", 3), para("合计如下。", 3)]
    tidied = tidy(blocks)
    assert [block.text for block in tidied if block.kind == "p"] == ["(2) 按账龄披露", "分部资产（续）", "合计如下。"]
    assert all("元" in block.table.rows[0][0] for block in tidied if block.kind == "t")


def test_the_board_signing_at_the_end_is_not_a_heading():
    blocks = [head("（三）审计报告", 3), para("第三季度报告未经审计。"), head("甲乙科技股份有限公司董事会", 4, 2),
              para("2026年10月20日")]
    assert [block.kind for block in tidy(blocks)] == ["h", "p", "p", "p"]


def test_a_big_title_right_above_a_smaller_one_is_kept():
    """「商品分部」后面没有字，紧跟着一样大小的「业绩分析」：去掉就不知道是哪个分部的业绩。"""
    blocks = [head("现货分部", 3, 2), head("业绩分析", 3, 2), para("现货收入增长。"),
              head("商品分部", 3, 3), head("业绩分析", 3, 3), para("商品收入增长。", 3)]
    assert [block.text for block in tidy(choose(blocks, "hk", whole=True).blocks)] == [block.text for block in blocks]


def test_a_ticked_box_between_two_titles_does_not_part_them():
    blocks = [head("第三节 管理层讨论与分析", 2, 2), head("(三)资产、负债情况分析", 4, 2), para("√适用 □不适用"),
              head("1、资产及负债状况", 4, 2), para("存货增加 12%。"),
              head("(四)行业经营性信息分析", 4, 2), para("□适用 √不适用"),
              head("(五)投资状况分析", 4, 2), para("新建两个仓库。")]
    assert [block.text for block in tidy(choose(blocks, "cn", whole=False).blocks)] == [
        "第三节 管理层讨论与分析", "(三)资产、负债情况分析", "1、资产及负债状况", "存货增加 12%。",
        "(五)投资状况分析", "新建两个仓库。"]


def test_a_line_that_points_elsewhere_does_not_part_two_titles():
    """「（四）」底下只有一句「详见本节……」，接着是它里面的一节，印得还更大。"""
    blocks = [head("第三节 管理层讨论与分析", 2, 2), head("(四)行业经营性信息分析", 4, 2), para("√适用 □不适用"),
              para("详见本节“二、行业情况”相关内容。"), head("食品行业经营性信息分析", 3, 2),
              head("1、产能状况", 4, 2), para("年产能 20 万吨。")]
    assert [block.text for block in tidy(choose(blocks, "cn", whole=False).blocks) if block.kind == "h"] == [
        "第三节 管理层讨论与分析", "(四)行业经营性信息分析", "食品行业经营性信息分析", "1、产能状况"]


def test_an_item_picked_out_of_a_dropped_chapter_brings_its_parents():
    """财务报告默认不要，只捡存货、报表这几样。上级标题要一起写上，不然会挂到前面「管理层讨论与分析」底下。"""
    picked = tidy(choose(annual_report(), "cn", whole=False).blocks)
    assert [block.text for block in picked if block.kind == "h"] == [
        "第二节 公司简介和主要财务指标", "二、主要会计数据和财务指标",
        "第三节 管理层讨论与分析", "一、报告期内公司所处的行业情况",
        "第十节 财务报告", "二、财务报表", "1、合并资产负债表", "七、合并财务报表项目注释", "8、存货"]


def test_two_items_of_the_same_rank_do_not_lead_each_other():
    """「16. 商誉」底下的字没留下，后面紧跟着「17. 存货」：商誉这一条照样去掉。封面上叠着的两行也不是大小标题。"""
    blocks = [head("示例控股", 3), head("业绩公告", 3), para("收入增长。"),
              head("16. 商誉", 4, 2), head("17. 存货", 4, 2), para("库存商品 82 万元。")]
    assert [block.text for block in tidy(choose(blocks, "hk", whole=True).blocks)] == [
        "业绩公告", "收入增长。", "17. 存货", "库存商品 82 万元。"]


@pytest.mark.parametrize("above, below, over", [
    ("三、分部情况", "零售金融业务", True),
    ("3.2 利润表分析", "3.2.1 财务业绩摘要", True),
    ("3.2 利润表分析", "3.3 资产负债表分析", False),
    ("4. 收入", "4.1 按产品划分", True),
    ("4、其他情况说明", "2.2.8 股份、储备相关", False),
    ("(二) 主营业务分析", "1. 收入和成本", True),
    ("1. 收入和成本", "(二) 主营业务分析", False),
    ("27. 商誉", "37. 预收款项", False),
    ("董事会主席", "业绩摘要", False),
    ("示例控股有限公司", "综合收益表", False),
])
def test_which_title_is_over_which(above, below, over):
    assert leads(above, below) is over


def test_the_date_under_a_statement_title_is_not_a_title():
    """报表名底下单占一行的「于2025年12月31日」是日期，留在报表名底下。"""
    blocks = [head("综合财务状况表", 3, 5), head("于2025年12月31日", 3, 5), para("（百万元）", 5)]
    picked = choose(blocks, "hk", whole=True)
    assert [(block.kind, block.text) for block in picked.blocks] == [
        ("h", "综合财务状况表"), ("p", "于2025年12月31日"), ("p", "（百万元）")]


def test_a_short_title_after_the_signature_page_is_not_a_name():
    """封面底下就是落款（阿里巴巴的季度公告）：翻过一页，大标题后面四个字的「业绩概要」是标题，不是签字的人。"""
    blocks = [head("承董事会命", 3, 1), head("王小明", 3, 1), head("香港，2026年3月19日", 3, 1),
              head("示例集团2025年12月份季度业绩公告", 2, 2), para("今日公布季度业绩。", 2), head("业绩概要", 3, 2),
              para("收入同比增长2%。", 2)]
    assert [block.text for block in choose(blocks, "hk", whole=True).blocks] == [
        "示例集团2025年12月份季度业绩公告", "今日公布季度业绩。", "业绩概要", "收入同比增长2%。"]


def test_where_a_figure_comes_from_is_not_a_title():
    blocks = [head("二、行业情况", 3, 5), head("资料来源：国家统计局", 3, 5), para("行业需求平稳。", 5)]
    assert [(block.kind, block.text) for block in choose(blocks, "cn", whole=True).blocks] == [
        ("h", "二、行业情况"), ("p", "资料来源：国家统计局"), ("p", "行业需求平稳。")]


def test_a_unit_above_the_small_name_of_a_table_is_about_that_table():
    """「单位：元 币种：人民币」和表中间隔着「分行业情况」（隆基、紫金的成本分析表）：单位照样写进表头，那一行留着。
    中间隔着别的话的不算。"""
    figures = grid(["分行业", "本期金额", "上年同期金额"], ["光伏行业", "5,472", "1,524"])
    empty = [head("（三）成本", 3), head("（四）成本分析表", 3)]  # 去掉空标题以后再走一遍，单位只写一次
    blocks = tidy([*empty, para("单位：元 币种：人民币"), para("分行业情况"), figures])
    assert blocks[-1].table.rows[0][0] == "分行业（人民币元）" and blocks[-2].text == "分行业情况"
    other = grid(["分行业", "本期金额", "上年同期金额"], ["光伏行业", "5,472", "1,524"])
    assert tidy([para("单位：元 币种：人民币"), para("成本下降"), other])[-1].table.rows[0][0] == "分行业"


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
        head("存货", page=3),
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


def cn_names(blocks) -> list[str]:
    return [block.table.rows[0][0] for block in tidy(notes_ready(blocks, "cn")) if block.kind == "t"]


def test_a_unit_with_a_note_between_it_and_its_table():
    amounts = grid(["资产", "期末"], ["货币资金", "5,472,839"])
    note = para("注：标着#号的是补充披露。")
    assert cn_names([head("合并资产负债表"), para("2026年6月30日  人民币千元"), note, amounts,
                     head("股东情况"), grid(["", "持有"], ["甲", "5,472,839"])]) == ["资产（人民币千元）", ""]


def test_a_unit_above_several_small_headings_covers_their_tables():
    amounts = ["2026年1-9月"], ["货币资金", "5,472,839"]
    tables = [grid(["项目", *amounts[0]], amounts[1]) for _ in range(4)]
    names = cn_names([
        head("2.3 主要财务数据大幅度变动的情况", 5), para("单位：千元"),
        head("资产负债表", 2), tables[0], head("利润表", 2), tables[1], head("现金流量表", 2), tables[2],
        head("2.4 其他情况", 5), tables[3]])
    assert names == ["项目（单位：千元）"] * 3 + ["项目"]


def test_a_unit_under_the_title_of_the_notes_covers_all_of_them():
    amounts = ["", "2026年6月30日"], ["原材料", "5,472"]
    title = [para("某某股份有限公司"), para("财务报表附注"), para("(金额单位：人民币百万元)")]
    blocks = [head("第八节 财务报告", 2), *title, head("一、 公司基本情况"), para("本公司在某地成立。"),
              head("五、 合并财务报表主要项目注释(续)"), head("7、 存货", 4), grid(*amounts),
              head("8、 固定资产", 4), grid(*amounts)]
    assert cn_names(blocks) == ["（金额单位：人民币百万元）"] * 2
    assert cn_names([*blocks, head("第九节 其他", 2), grid(*amounts)])[-1] == ""


def hk_names(blocks, units=None) -> list[str]:
    """港股一份转完以后，每张表头第一格写着什么。"""
    _body, picked = filing_article(Filing(9, blocks, Counter(), units=units or {}), "hk", whole=True)
    return [block.table.rows[0][0] for block in picked.blocks if block.kind == "t"]


def test_a_unit_with_brackets_inside_its_brackets_is_a_unit():
    said = para("（以百萬計，每股股份（或美國存託股）資料除外，未經審計）")
    assert hk_names([head("簡明合併損益表"), said, grid(["", "二零二六年"], ["收入", "38,263"])]) == [
        "（以百万计，每股股份（或美国存托股）资料除外，未经审计）"]


def test_a_unit_printed_on_two_lines_is_one_unit():
    """第二行加粗的，以前当成了小标题，表上面没有单位。"""
    printed = [para("（除股份及每股數據外，"), head("所有金額以千計）", 3, 2)]
    assert hk_names([head("簡明合併營運報表"), *printed, grid(["", "二零二六年"], ["收入", "38,263"])]) == [
        "（除股份及每股数据外，所有金额以千计）"]


def test_a_second_table_that_only_names_the_currency_takes_the_unit_of_the_first():
    """同一个标题下面第二张表的列名只写「人民币（元）」，数其实也是千元。"""
    first, second = (grid(["", "二零二六年 人民幣（元）"], [name, "5,472,839"]) for name in ("收入", "交付成本"))
    counted = grid(["", "二零二六年"], ["門店數目", "1,524"])
    own = grid(["", "二零二六年 人民幣百萬元"], ["存貨", "1,524"])
    said = para("（除股份外，所有金額均以千計）")
    assert hk_names([head("簡明合併營運報表"), said, first, second, counted, own]) == [
        "（除股份外，所有金额均以千计）"] * 2 + ["", ""]


def test_an_amount_inside_a_row_name_is_not_the_unit_of_the_table():
    """「（包括……人民币20亿元）」是一笔钱，没有说这张表以什么为单位。"""
    row_name = "應收款項（包括消費信貸應收款項人民幣20億元）"
    assert hk_names([grid(["", "二零二六年 人民幣"], [row_name, "25,596"], ["存貨", "1,524"])],
                    units={2: "（以百萬計）"}) == ["（以百万计）"]


def test_small_amounts_need_their_unit_too():
    """数都不到一千，列名写着「人民币」：50 其实是 50 百万元。没写币种的看不出是不是金额，不添。"""
    paid = grid(["", "二零二六年 人民幣"], ["銷售成本", "50"])
    unnamed = grid(["", "二零二六年"], ["銷售成本", "50"])
    assert hk_names([paid, unnamed], units={2: "（以百萬計）"}) == ["（以百万计）", ""]


def test_a_unit_said_once_for_a_whole_section_of_a_results_notice():
    """「（除另有说明外，所有金额均以人民币百万元为单位）」写在附注开头，管到附注完。数门店的、数后面写着「美元」的不添。"""
    amounts = [grid(["", "二零二六年"], [name, "5,472"]) for name in ("貿易收入", "其他借款利息", "汽油")]
    counted = grid(["", "二零二六年"], ["餐廳數目", "1,965"])
    paid_up = grid(["", "註冊資本"], ["示例能源（香港）", "5,000,000美元"])
    said = "（除另有說明外，所有金額均以人民幣百萬元為單位）"
    assert hk_names([
        head("附註"), para(said), para("本公司從事油氣業務。"), head("3. 貿易收入", 4), amounts[0],
        head("6. 財務費用", 4), amounts[1], counted, paid_up, head("管理層討論與分析"), amounts[2],
    ]) == [f"{plain(said)}"] * 2 + [""] * 3


def test_a_unit_at_the_end_of_the_sentence_above_a_table():
    """单位跟着那句话留着，也写到表上：这一行单独摆出来时才知道是千元。"""
    said = para("下表載列了收入分類明細（以千元計）：")
    body, _picked = filing_article(Filing(3, [
        head("2. 收入", 4), said, grid(["", "二零二六年 人民幣"], ["在線音樂服務", "3,067,428"]),
        para("以下為門店分佈（單位：間）："), grid(["", "二零二六年"], ["門店", "1,524"]),
    ], Counter()), "hk", whole=True)
    assert "下表载列了收入分类明细（以千元计）：" in body
    assert [line for line in body.split("\n") if line.endswith("人民币 |") or line.endswith("2026年 |")] == [
        "| （以千元计） | 2026年 人民币 |", "|  | 2026年 |"]


def test_a_unit_repeated_on_every_page_stays_on_the_tables():
    """单位印在每一页最上面，附注又连着十来页：重复的页首去掉时，单位那一行不能跟着去掉。"""
    pages = [[head("簡明合併財務資料附註（續）", 3, page),
              grid(["", "二零二六年 人民幣"], [f"第{page}項", "1,636,390"], page=page)] for page in range(2, 14)]
    names = hk_names([block for page in pages for block in page],
                     units={page: "（除每股數據外，所有金額以千計）" for page in range(2, 14)})
    assert names == ["（除每股数据外，所有金额以千计）"] * 12


def test_a_unit_said_once_in_the_middle_of_a_paragraph():
    said = para("附註指本公告之附註。表格金額以百萬美元呈列（每股及單位數目除外）。百分比可能無法重新計算。")
    table = grid(["", "二零二六年"], ["收入", "5,472"])
    assert hk_names([head("管理層就經營業績之討論及分析"), said, head("概要"), table]) == [
        "（表格金额以百万美元呈列（每股及单位数目除外））"]


@pytest.mark.parametrize("line, caption", [
    ("编制单位：某某股份有限公司 2026年3月31日 单位：元", "单位：元"),
    ("单位：千元 币种：人民币 审计类型：未经审计", "人民币千元"),
    ("利润表 单位：元", "利润表 单位：元"),
    ("2026年6月30日  人民币千元", "人民币千元"),
    ("2026年1-6月  人民币千元", "人民币千元"),
    ("截至2026年6月30日止六个月期间 人民币元", "人民币元"),
    ("货币单位：人民币千元", "货币单位：人民币千元"),
    ("人民币百万元，百分比除外", "人民币百万元，百分比除外"),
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


def test_a_change_in_equity_table_is_dropped_even_when_its_title_is_in_the_column_names():
    """标题居中印在表上面，和列名连成了一片：前面是现金流量表，不认出来就跟着留下了。"""
    cash = grid(["", "2025年度", "2024年度"], ["销售商品收到的现金", "90", "80"])
    equity = grid(["", "2025年度合并股东权益变动表 股本", "2025年度合并股东权益变动表 库存股"], ["年末余额", "5", "4"])
    picked = choose([head("第八节 财务报告", 2), head("2025年度合并及公司现金流量表"), cash, equity], "cn", whole=False)
    assert [block.table.rows for block in picked.blocks if block.kind == "t"] == [cash.table.rows]


def test_a_change_in_equity_title_in_plain_type_still_drops_its_table():
    """「2025年度合并股东权益变动表」没有加粗，是一段普通的字：后面跟着表的，照样是报表名，那张表不留。正文里提到的不算。"""
    cash = grid(["", "2025年度", "2024年度"], ["销售商品收到的现金", "90", "80"])
    equity = grid(["项目", "股本", "库存股"], ["年末余额", "5", "4"])
    blocks = [head("第八节 财务报告", 2), head("2025年度合并及公司现金流量表"), cash,
              para("2025年度合并股东权益变动表"), para("（除特别注明外，金额单位为人民币千元）"), equity]
    picked = choose(in_plain_chinese(Filing(3, blocks, Counter())), "cn", whole=False)
    assert [block.table.rows for block in picked.blocks if block.kind == "t"] == [cash.table.rows]
    said, = in_plain_chinese(Filing(1, [para("详见合并股东权益变动表")], Counter()))
    assert said.kind == "p"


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
