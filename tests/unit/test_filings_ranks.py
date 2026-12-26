"""标题谁管谁：整份的标题放在一起，照印的样子、编号和名字分级。公司、数字都是编的。"""

from dataclasses import replace

import pytest

from researchlib.filings.pdf import Block, Filing, Look, Table
from researchlib.filings.ranks import Entry, filing_article, listing, ranked
from researchlib.filings.select import tidy

BODY = "本集团于报告期内的业务保持平稳，管理层会继续留意市场的变化。"


def head(text, em=12.0, *, page=2, bold=True, slant=False, ink=0, level=2, leads=""):
    return Block("h", page, text, level, look=Look(em, bold, slant, ink, False), leads=leads)


def say(text=BODY, *, page=2, em=9.0):
    return Block("p", page, text, look=Look(em, False, False, 0, False))


def coloured(text, ink=0x5D2C6E, *, page=2, em=10.0):
    """没加粗、印成标题那种颜色的一行。"""
    return Block("p", page, text, look=Look(em, False, False, ink, False))


def grid(*rows, page=2):
    return Block("t", page, table=Table([list(row) for row in rows], 0, 0, page, 1))


def numbered(*blocks):
    for at, block in enumerate(blocks):
        block.at = at
    return list(blocks)


def tree(blocks, entries=()):
    """[(级, 标题)]，最上面一级是 1。"""
    return [(block.level - 1, block.text) for block in ranked(numbered(*blocks), entries) if block.kind == "h"]


def article(*blocks, market="hk", whole=True):
    return filing_article(Filing(9, list(blocks)), market, whole=whole)[0]


# ---- 印的样子 --------------------------------------------------------------------------------


def test_a_bigger_title_holds_the_smaller_ones_under_it():
    assert tree([head("业务回顾", 18), say(), head("线下门店", 14), say(), head("新开门店", 12), say(),
                 head("线上商城", 14), say(), head("财务回顾", 18), say()]) == [
        (1, "业务回顾"), (2, "线下门店"), (3, "新开门店"), (2, "线上商城"), (1, "财务回顾")]


def test_the_same_size_is_told_apart_by_weight_and_slant():
    assert tree([head("战略风险", 12), say(), head("经济环境风险", 12, slant=True), say(),
                 head("全球化风险", 12, slant=True), say(), head("市场风险", 12), say()]) == [
        (1, "战略风险"), (2, "经济环境风险"), (2, "全球化风险"), (1, "市场风险")]


def test_a_theme_colour_that_changes_by_chapter_is_not_a_level():
    """年报一章换一种主题色：两种颜色从来不在一页上，是一级；在一页上都有的，浅的归深的管。"""
    violet, plum = 0x5D2C6E, 0x83587D
    assert tree([head("董事会报告", 20), say(), head("主要客户", 12, ink=violet), say(),
                 head("建议股息", 12, ink=plum, page=3), say(page=3),
                 head("慈善捐款", 12, ink=plum, page=3), say(page=3)]) == [
        (1, "董事会报告"), (2, "主要客户"), (2, "建议股息"), (2, "慈善捐款")]
    pale = 0x9C9CE0
    assert tree([head("门店", 12), say(), head("直营店", 12, ink=pale), say(),
                 head("加盟店", 12, ink=pale), say()]) == [
        (1, "门店"), (2, "直营店"), (2, "加盟店")]


def test_a_line_that_heads_nothing_is_written_as_a_paragraph():
    """印在照片上的一句大字，下面什么也没有。"""
    blocks = ranked(numbered(head("业务回顾", 18), say(), head("把好产品带给每个人", 24, page=3),
                             head("财务回顾", 18, page=5), say(page=5)))
    assert [(b.kind, b.text) for b in blocks if b.text != BODY] == [
        ("h", "业务回顾"), ("p", "把好产品带给每个人"), ("h", "财务回顾")]


# ---- 编号 ------------------------------------------------------------------------------------


def test_the_next_number_goes_back_to_the_level_of_the_last_one():
    assert tree([head("财务报表附注", 14), say(), head("1. 一般资料"), say(), head("2. 收入"), say(),
                 head("按产品划分", 12), say(), head("按地区划分", 12), say(), head("3. 其他收益"), say()]) == [
        (1, "财务报表附注"), (2, "1. 一般资料"), (2, "2. 收入"), (3, "按产品划分"), (3, "按地区划分"),
        (2, "3. 其他收益")]


def test_a_missed_number_does_not_lift_the_next_one():
    """「三、」「四、」两节的标题没认出来，「五、」还是和「二、」平级。"""
    assert tree([head("一、公司基本情况"), say(), head("二、主要财务数据"), say(), head("（一）主要会计数据"), say(),
                 head("五、季度财务报表"), say(), head("（二）财务报表"), say()]) == [
        (1, "一、公司基本情况"), (1, "二、主要财务数据"), (2, "（一）主要会计数据"), (1, "五、季度财务报表"),
        (2, "（二）财务报表")]


def test_a_notice_with_its_own_words_does_not_hold_the_first_section():
    assert tree([head("重要内容提示"), say(), head("一、主要财务数据"), say(), head("二、股东信息"), say()]) == [
        (1, "重要内容提示"), (1, "一、主要财务数据"), (1, "二、股东信息")]
    # 附注是一章，写着一句单位，下面几条都归它
    assert tree([head("财务报表附注"), say("（除特别注明外，金额单位为人民币千元）"), head("一、公司基本情况"), say(),
                 head("二、税项"), say()]) == [(1, "财务报表附注"), (2, "一、公司基本情况"), (2, "二、税项")]


def test_an_article_chapter_always_starts_at_the_top():
    assert tree([head("致股东", 16), say(), head("第一节 公司简介", 14), say(), head("一、公司信息"), say(),
                 head("第二节 管理层讨论与分析", 14), say(), head("一、行业情况"), say()]) == [
        (1, "致股东"), (1, "第一节 公司简介"), (2, "一、公司信息"), (1, "第二节 管理层讨论与分析"), (2, "一、行业情况")]


# ---- 印得一样的 --------------------------------------------------------------------------------


def test_the_comparison_of_two_periods_holds_the_lines_of_the_statement():
    """标题全印得一样大：「第四季度比较」管着「收入」「经营开支」，到「业务展望」为止。"""
    assert tree([head("2025年第四季度与2024年第四季度比较"), say(), head("收入"), say(), head("经营开支"), say(),
                 head("业务展望"), say(), head("投资者查询"), say()]) == [
        (1, "2025年第四季度与2024年第四季度比较"), (2, "收入"), (2, "经营开支"), (1, "业务展望"), (1, "投资者查询")]


def test_a_statement_is_not_part_of_the_section_before_it():
    assert tree([head("企业管治", 12), say(), head("综合损益表", 12), grid(["", "2025年"], ["收入", "8,120"]),
                 head("综合财务状况表", 12), grid(["", "2025年"], ["存货", "1,240"])]) == [
        (1, "企业管治"), (1, "综合损益表"), (1, "综合财务状况表")]


def test_the_cover_does_not_hold_the_chapters_after_it():
    assert tree([head("截至2025年12月31日止年度之全年业绩公告", 16, page=1), say(page=1), head("业绩摘要", 14, page=1),
                 say(page=1), head("管理层讨论及分析", 14), say(), head("市场回顾", 12), say()]) == [
        (1, "截至2025年12月31日止年度之全年业绩公告"), (1, "业绩摘要"), (1, "管理层讨论及分析"), (2, "市场回顾")]


# ---- 不是标题的 --------------------------------------------------------------------------------


@pytest.mark.parametrize("name, role", [("王小明", "董事长"), ("李四", "主席兼执行董事")])
def test_the_names_at_the_end_of_a_letter_are_not_titles(name, role):
    blocks = ranked(numbered(head("主席报告", 18), say(), head(name, 12, page=5), say(role, page=5),
                             head("业务回顾", 18, page=6), say(page=6)))
    assert [b.text for b in blocks if b.kind == "h"] == ["主席报告", "业务回顾"]


def test_the_rules_of_the_exchange_come_after_the_notes_not_under_them():
    """附注的小标题和后面「流动资金」「购买股份」几节印得一样大：到这几节，附注就完了。附注里自己的「股息」还归附注。"""
    assert tree([head("业务摘要", 14), say(), head("简明合并财务报表附注", 14), head("收入", 11), say(),
                 head("股息", 11), say(), head("流动资金及资本资源", 11), say(), head("资产抵押", 11), say(),
                 head("购买、出售或回购本公司上市证券", 11), say()]) == [
        (1, "业务摘要"), (1, "简明合并财务报表附注"), (2, "收入"), (2, "股息"),
        (1, "流动资金及资本资源"), (1, "资产抵押"), (1, "购买、出售或回购本公司上市证券")]


def test_a_date_and_place_line_is_not_a_title():
    blocks = ranked(numbered(head("主席报告", 18), say(), head("中国香港，2026年3月18日", 12, page=5), say(page=5),
                             head("业务回顾", 18, page=6), say(page=6)))
    assert [b.text for b in blocks if b.kind == "h"] == ["主席报告", "业务回顾"]


def test_a_chapter_name_printed_on_every_page_is_kept_once():
    blocks = [head("管理层讨论与分析", 14, page=4), say(page=4)]
    for page in (5, 6, 7):
        blocks += [head("管理层讨论与分析", 13, page=page), say(page=page),
                   head(f"第{page}项业务", 12, page=page), say(page=page)]
    assert [text for _, text in tree(blocks)].count("管理层讨论与分析") <= 2
    # 章名和节名连着印的，一个也不留
    both = [head("管理层讨论与分析", 14, page=4), say(page=4), head("业务回顾", 13, page=4), say(page=4),
            head("管理层讨论与分析业务回顾", 13, page=5), say(page=5)]
    assert [text for _, text in tree(both)] == ["管理层讨论与分析", "业务回顾"]


def test_the_same_line_item_at_the_top_of_two_pages_stays():
    """两次比较里都有「收入」，正好都排在页首：不是页眉。"""
    names = [text for _, text in tree([
        head("2025年第四季度与2024年第四季度比较", page=3), say(page=3), head("收入", page=4), say(page=4),
        head("2025年与2024年比较", page=5), say(page=5), head("收入", page=6), say(page=6)])]
    assert names.count("收入") == 2


# ---- 目录页 ----------------------------------------------------------------------------------


def contents(*lines, page=3):
    return [head("目录", 20, page=page), *(say(line, page=page) for line in lines)]


LINES = ("2 公司简介", "5 财务概况", "8 主席寄语", "12 管理层讨论与分析", "14 – 业务回顾", "30 – 财务回顾",
         "40 其他资料")


def test_the_contents_page_gives_names_pages_and_depth():
    entries, page = listing(contents(*LINES))
    assert page == 3
    assert entries[0] == Entry("公司简介", 2, 1) and entries[4] == Entry("业务回顾", 14, 2)
    # 页码写在后面、用点连着的一种
    entries, page = listing(contents(
        "第一节 释义........2", "第二节 公司简介........5", "第三节 管理层讨论与分析........9",
        "第四节 公司治理........31", "第五节 财务报告........44"))
    assert entries[2] == Entry("管理层讨论与分析", 9, 1)
    # 数不够的，当没有目录
    assert listing(contents("2 公司简介", "一段话"))[0] == []


def test_chapters_follow_the_contents_page_whatever_their_size():
    entries = [Entry("公司简介", 2, 1), Entry("管理层讨论与分析", 12, 1), Entry("业务回顾", 14, 2),
               Entry("财务回顾", 30, 2), Entry("其他资料", 40, 1)]
    assert tree([head("公司简介", 38, page=4), say(page=4), head("管理层讨论与分析", 20, page=14), say(page=14),
                 head("业务回顾", 38, page=16), say(page=16), head("门店", 14, page=17), say(page=17),
                 head("财务回顾", 27, page=32), say(page=32),
                 head("其他资料", 18, page=42), say(page=42)], entries) == [
        (1, "公司简介"), (1, "管理层讨论与分析"), (2, "业务回顾"), (3, "门店"), (2, "财务回顾"),
        (1, "其他资料")]


def test_a_chapter_name_drawn_as_a_picture_is_taken_from_the_contents_page():
    """整页照片上的「主席寄语」取不出字：照目录补在那一页开头，信不会接在上一章后面。"""
    text = article(*contents(*LINES), head("公司简介", 20, page=4), say(page=4),
                   head("财务概况", 20, page=7), say(page=7), say("品牌需要长期积累，也需要耐心经营。", page=10),
                   head("管理层讨论与分析", 20, page=14), say(page=14),
                   head("业务回顾", 18, page=16), say(page=16), head("财务回顾", 18, page=32), say(page=32),
                   head("其他资料", 20, page=42), say(page=42))
    assert "## 主席寄语\n\n〔第 10 页〕\n\n品牌需要长期积累" in text
    assert text.index("财务概况") < text.index("主席寄语") < text.index("管理层讨论与分析")


# ---- 挑过章节以后 --------------------------------------------------------------------------------


def test_a_section_kept_from_a_dropped_chapter_comes_with_the_chapters_name():
    """「企业管治及其他资料」整章不要，里头的「购买、出售或赎回上市证券」留了：章名一起写上，不归到前一章底下。"""
    text = article(head("管理层讨论及分析", 18), say(), head("市场回顾", 14), say(),
                   head("企业管治及其他资料", 18, level=3), say("公司已遵守守则。"),
                   head("购买、出售或赎回上市证券", 14, level=3), say("报告期内公司购回10,000股。"))
    assert "公司已遵守守则" not in text
    assert text.index("## 企业管治及其他资料") < text.index("### 购买、出售或赎回上市证券") < text.index("购回10,000股")


def test_nothing_inside_the_glossary_or_the_auditors_report_is_kept():
    text = article(head("管理层讨论及分析", 18, page=3), say(page=3),
                   head("独立核数师报告", 18, page=4), head("致简单公司股东", 9, page=4), say("我们已审计。", page=4),
                   head("独立核数师报告", 13, page=5),
                   head("董事就综合财务报表须承担的责任", 12, page=5), say("董事须负责。", page=5),
                   head("综合损益表", 18, page=6), grid(["", "2025年", "2024年"], ["收入", "8,120", "7,410"], page=6),
                   head("词汇", 18, page=8), head("简单投资", 12, page=8), say("简单投资资本有限公司", page=8))
    assert "董事须负责" not in text and "简单投资" not in text and "词汇" not in text
    assert "## 综合损益表" in text and "8,120" in text


def test_the_announcement_goes_on_after_the_report_bound_into_it():
    """公告里夹着一整本年报，最后一页又是公告自己的话：不归年报最末一章「词汇」管。"""
    text = article(head("业绩摘要", 13, page=1), say(page=1), *contents(*LINES, "48 词汇"),
                   head("公司简介", 20, page=4), say(page=4), head("财务概况", 20, page=7), say(page=7),
                   head("管理层讨论与分析", 20, page=14), say(page=14), head("业务回顾", 18, page=16), say(page=16),
                   head("财务回顾", 18, page=32), say(page=32), head("其他资料", 20, page=42), say(page=42),
                   head("词汇", 20, page=50), head("简单投资", 12, page=50), say("简单投资资本有限公司", page=50),
                   head("末期股息", 13, page=52), say("董事会建议派付末期股息。", page=52))
    assert "## 末期股息" in text and "建议派付末期股息" in text
    assert "简单投资" not in text and "词汇" not in text


def test_a_title_whose_only_item_was_not_applicable_is_not_kept():
    text = article(head("一、经营情况", 12), say(), head("在建工程物资", 12), head("（1）工程物资情况", 12),
                   say("□适用 √不适用"), head("二、存货", 12), say("期末存货1,240元。"), market="cn", whole=True)
    assert "工程物资" not in text and "存货" in text


def test_the_name_of_a_tinted_box_does_not_close_the_section_it_sits_in():
    """「股东应占溢利」是附注里不留的一节的名字。业务回顾里一块底色方块也叫它，后面各品牌的小节照样留。"""
    box = Block("h", 2, "股东应占溢利", 5, look=Look(0, False, False, 0, False))
    text = article(head("业务回顾", 18), say(), box, say("人民币79.4亿元（2025年上半年：人民币70.3亿元）"),
                   head("甲牌", 12), say("甲牌的收入增长4.8%，线上卖得更好。"),
                   head("乙牌", 12), say("乙牌今年开了三十家新店。"))
    assert "甲牌的收入增长4.8%" in text and "乙牌今年开了三十家新店" in text and "人民币79.4亿元" in text


# ---- 接着写的、换了颜色的、一层套一层的 ----------------------------------------------------------------


def test_a_line_in_the_colour_of_the_titles_is_a_small_title():
    """附注里「(a) 收入划分」没加粗，印成标题那种紫色：也是小标题，下面的「按产品划分」归它。日期、括起来的半句不是。"""
    violet = 0x5D2C6E
    text = article(head("财务报表附注", 20, ink=violet), say(), head("3. 收入及分部报告", 12, ink=violet), say(),
                   coloured("(a) 收入划分"), say(), head("按产品划分", 9, slant=True), say(),
                   coloured("(b) 分部报告"), say(), coloured("地区资料"), say(BODY + BODY),
                   coloured("（2023年修订版）"), say(BODY + BODY), coloured("2026年3月5日"), say(BODY + BODY),
                   coloured("以下各段说明"), say("见附注3。"))
    assert "\n### 3. 收入及分部报告\n" in text
    assert "\n#### (a) 收入划分\n" in text and "\n##### 按产品划分\n" in text and "\n#### (b) 分部报告\n" in text
    assert "# 地区资料\n" in text
    assert "\n\n（2023年修订版）\n" in text and "\n\n2026年3月5日\n" in text and "\n\n以下各段说明\n" in text


def test_a_title_printed_again_on_the_next_page_is_written_once():
    """翻过一页又印一遍「(b) 分部报告（续）」：不再写。它底下的归原来那一条，后面的「(c)」和「(b)」平级。"""
    assert tree([head("财务报表附注", 20), say(), head("3. 收入", 12), say(), head("(a) 收入划分", 10), say(),
                 head("(b) 分部报告", 10), say(), head("分部收入", 9, slant=True), say(),
                 head("3. 收入（续）", 12, page=3), head("(b) 分部报告（续）", 10, page=3), say(page=3),
                 head("分部资产", 9, slant=True, page=3), say(page=3), head("(c) 地区资料", 10, page=3), say(page=3),
                 head("4. 其他收入", 12, page=3), say(page=3)]) == [
        (1, "财务报表附注"), (2, "3. 收入"), (3, "(a) 收入划分"), (3, "(b) 分部报告"), (4, "分部收入"),
        (4, "分部资产"), (3, "(c) 地区资料"), (2, "4. 其他收入")]


def test_a_title_that_only_looks_like_the_next_page_of_another_stays():
    """「（续）」前面那一条不在这一章里：照样写。"""
    assert (1, "五年财务概要（续）") in tree([
        head("业务回顾", 18), say(), head("五年财务概要（续）", 18, page=3), say(page=3)])


def test_the_letter_i_after_h_is_a_letter():
    """「(h) 资金管理」后面的「(i) 股份奖励计划」接着数字母，和它平级；「(j) 股息」底下的「(i)」才是罗马数字。"""
    assert tree([head("附注", 18), say(), head("(g) 储备", 12), say(), head("(h) 资金管理", 12), say(),
                 head("(i) 股份奖励计划", 12), say(), head("(j) 股息", 12), say(),
                 head("(i) 本年度的股息", 12), say(), head("(ii) 上年度的股息", 12), say(),
                 head("(k) 拟注销股份", 12), say()]) == [
        (1, "附注"), (2, "(g) 储备"), (2, "(h) 资金管理"), (2, "(i) 股份奖励计划"), (2, "(j) 股息"),
        (3, "(i) 本年度的股息"), (3, "(ii) 上年度的股息"), (2, "(k) 拟注销股份")]


def test_the_same_small_titles_under_each_business_belong_to_it():
    """「零售」「物流」底下都有「收入」「利润率」，印得一样大：归各自的那块业务。"""
    names = ["零售", "收入", "利润率", "物流", "收入", "利润率"]
    assert tree([head("分部业绩", 18), say(), *(block for name in names for block in (head(name, 12), say()))]) == [
        (1, "分部业绩"), (2, "零售"), (3, "收入"), (3, "利润率"), (2, "物流"), (3, "收入"), (3, "利润率")]


def test_a_name_used_in_another_chapter_does_not_hang_under_the_one_before_it():
    """「甲牌」在业务回顾里也当过标题；词汇表里它前面那一条不管它。挨着印了两遍的同一个名字也不算。"""
    words = ["电子商贸", "甲牌", "总成交额", "购股权计划", "购股权计划", "股东"]
    assert tree([head("业务回顾", 18), say(), head("甲牌", 12), say(), head("乙牌", 12), say(),
                 head("词汇", 18, page=9),
                 *(block for word in words for block in (head(word, 12, page=9), say(page=9)))]) == [
        (1, "业务回顾"), (2, "甲牌"), (2, "乙牌"), (1, "词汇"), *((2, word) for word in words)]


def test_a_company_named_in_a_title_is_not_a_signature():
    """单独一行公司名是落款；「联营公司投资－Example Sports, Inc.」是小标题。"""
    names = ["联营公司投资－Example Sports, Inc.", "收购甲牌", "Example Sports, Inc."]
    assert [text for _, text in tree([head("重大投资", 18, page=8), say(page=8), *(
        block for name in names for block in (head(name, 14, page=9), say(BODY + BODY, page=9)))])] == [
            "重大投资", *names[:2]]


def test_the_deepest_title_is_kept_when_only_a_deeper_one_follows():
    """级数分到底了，「(a) 捐赠支出」和它底下的「上半年」写成一样大：上面那个不能当成空标题去掉。"""
    above = [block for name, em in (("财务报告", 24), ("附注", 20), ("关联方", 16), ("关联交易", 14))
             for block in (head(name, em), say())]
    figures = grid(["", "2026年", "2025年"], ["基金会", "2,500", "–"])
    blocks = [*above, head("(a) 捐赠支出", 12), head("上半年", 10), figures, head("(b) 薪酬", 12), say()]
    left = tidy(ranked([replace(block, at=at) for at, block in enumerate(blocks)], ()))
    assert [(block.level, block.text) for block in left if block.kind == "h"][-3:] == [
        (6, "(a) 捐赠支出"), (6, "上半年"), (6, "(b) 薪酬")]
