"""一段原文先给读者看哪几句、哪半句画线（readable）。正文都是编的。"""

import time

import pytest

from researchlib import readable

SHOP = [(1.0, ("开市客", "costco")), (0.4, ("赚钱", "赚的", "赚"))]
INTRO = "开市客的故事常被讲起，很多人问过它怎么赚钱。店开在城郊，停车场很大，周末总是排队。"
WHY = "它卖货几乎不加价，利润主要靠会员费，因为价格低，会员才愿意每年续费。"
REST = "后来又开了加油站。油价比旁边便宜一截，顺路加满的人多了，进店的次数也多了。"


def _joined(shown):
    return ["".join(text for text, _look in line) for line in shown.lines]


def test_the_original_is_never_changed_only_folded():
    lines = [INTRO, WHY, REST * 8]
    shown = readable.excerpt(lines, SHOP)
    assert _joined(shown) == lines
    assert shown.chars == sum(map(len, lines))
    assert shown.hidden == shown.chars - sum(len(t) for line in shown.lines for t, look in line if look != "rest")
    assert 0 < shown.hidden < shown.chars


def test_what_shows_first_starts_and_ends_on_whole_sentences():
    shown = readable.excerpt([INTRO + WHY + REST * 6], SHOP)
    assert shown.text.startswith(("开市客的故事", "店开在城郊", "它卖货"))
    assert shown.text.endswith("。") and readable.finished(shown.text)
    assert len(shown.text) <= readable.SHOWN * 1.3


def test_the_sentence_that_explains_beats_the_one_that_only_names_the_words():
    """讲清为什么赚钱的那句排在前面，只把词写全的介绍收着。"""
    filler = "这家店的装修很简单，货架直接放在地上，灯也没有几盏。" * 5
    shown = readable.excerpt([INTRO + filler, "开市客" + WHY[1:] + filler], SHOP)
    assert "利润主要靠会员费" in shown.text and "停车场" not in shown.text
    assert "利润主要靠会员费" in shown.key


def test_the_underline_stays_inside_one_sentence_and_reads_to_the_end():
    shown = readable.excerpt([INTRO, "开市客" + WHY[1:]], SHOP)
    assert shown.key and len(shown.key) <= readable.KEY + readable.KEY_LEAST * 2
    assert "。" not in shown.key and shown.key in "开市客" + WHY[1:]
    # 只写到一个词、没讲道理的不画线。
    assert readable.excerpt(["开市客周末人很多。"], SHOP).key == ""


def test_a_heading_line_is_shown_but_never_underlined():
    shown = readable.excerpt(["开市客的赚钱方式和毛利成本", "店里的货不多。"], SHOP)
    assert shown.text.startswith("开市客的赚钱方式") and shown.key == ""


def test_a_short_english_sentence_is_not_a_heading():
    """逐字稿里满是短句子：「It was amazing.」不是小标题，前后的话接着摆。"""
    said = ("Thanks for asking about the baseball. It was amazing. In fact, it was the most watched program we have "
            "ever had in Japan.")
    assert readable.excerpt([said], (), near="Thanks for asking about the baseball.").text == said


def test_an_excerpt_stays_inside_its_own_heading():
    """一段里挨着两件事：讲开市客的几句，和下一个小标题「某某也没法用奢侈品的利润率卖车」底下的，不摆在一起。"""
    shop = ["开市客只赚会员费，商品按成本卖。", "百年零售史里总有企业能找到平衡。"]
    car = ["跑车也没法用奢侈品的利润率卖电动车", "跑车是最赚钱的公司之一，毛利很高，定价也高。"]
    shown = readable.excerpt(shop + car, SHOP)
    assert shown.text == "\n".join(shop)
    # 讲的就是小标题底下那件事的，往前带到小标题为止。
    under = readable.excerpt(["别的公司的事说完了。", "开市客怎么赚钱", "会员每年先交一笔钱，商品按成本卖。"], SHOP)
    assert under.text == "开市客怎么赚钱\n会员每年先交一笔钱，商品按成本卖。"


def test_how_well_the_shown_words_answer():
    """问的词写全、又讲了道理的分最高；只提了一次的低；一个词都没写到的是 0。"""
    full = readable.excerpt(["开市客赚钱靠会员费：毛利压低，周转加快，规模又把成本压下去。"], SHOP).answers
    named = readable.excerpt(["开市客周末人很多。"], SHOP).answers
    assert full == 1.0 and 0 < named < 0.7
    assert readable.excerpt(["店里的货不多。"], SHOP).answers == 0


def test_a_sentence_leaning_on_the_one_before_brings_it_along():
    lead = "会员每年先交一笔钱。"
    shown = readable.excerpt([("别的事情说了很多很多。" * 12) + lead + "所以开市客不靠差价赚钱。"], SHOP)
    assert lead + "所以开市客不靠差价赚钱。" in shown.text


def test_an_endless_sentence_is_cut_at_a_comma():
    spoken = "，".join(f"第{n}家店的开市客也是这样赚钱的" for n in range(40)) + "。"
    shown = readable.excerpt([spoken], SHOP)
    assert len(shown.text) <= readable.SHOWN * 1.3
    assert shown.text.endswith("，") and not readable.finished(shown.text)


def test_the_best_block_is_searched_first():
    """分最高的那一块在中间：先看它，不跑到前面一块去。"""
    first = "开市客很会赚钱，开市客一直很会赚钱。" + "别的话。" * 40
    second = "开市客赚的是会费。" + "别的话。" * 40
    shown = readable.excerpt([first, second], SHOP, near=second)
    assert "开市客赚的是会费" in shown.text
    # 一个词都没写到（按意思找来的）：从那一块开头摆起。
    plain = readable.excerpt(["甲说完了。" * 40, "乙接着说。" * 40], SHOP, near="乙接着说。" * 40)
    assert plain.text.startswith("乙接着说。") and plain.key == ""


def test_two_sentences_that_open_alike_are_told_apart():
    """派两种股票的股息各写一句，开头五十个字母都一样：分最高的是后一句，就从后一句摆起。"""
    said = "In October, the board of directors declared a quarterly cash dividend of "
    preferred = said + "$15.63 per share on the preferred stock, payable on November 15 to holders of record. " * 6
    common = said + "$0.22 per share on the common stock."
    shown = readable.excerpt([preferred, common], [(1.0, ("dividend",))], near=common)
    assert shown.text.startswith(common)


def test_english_is_measured_by_letters_and_split_at_periods():
    groups = [(1.0, ("costco",)), (0.4, ("membership",))]
    story = "The parking lot is large and the lines are long on weekends. " * 8
    point = "Costco earns nearly all of its profit from the membership fee, so it can sell goods close to cost. "
    shown = readable.excerpt([story + point + story], groups)
    assert point.strip() in shown.text
    assert len(shown.text) <= readable.SHOWN * readable.LATIN * 1.3
    assert "membership fee" in shown.key


def test_tidy_drops_invisible_characters_and_missing_pictures():
    lines = readable.tidy("开\u00ad市\u200b客靠会员费赚钱。\n\n*[外部图片已省略]*\n\n第二行。")
    assert lines == ["开市客靠会员费赚钱。", "第二行。"]


def test_a_sentence_cut_into_lines_by_bold_type_is_put_back_together():
    """公众号里加粗的几个字自成一段，摆出来就是半句话一行。"""
    text = (
        "洗衣这条街上，青石洗衣\n的打算是\n让附近的人不用再买洗衣机。\n别家学不来，因为\n年卡把常来的人都留住了。\n"
        "的确，它也有短处。\n短处在哪里\n单洗几乎不赚。"
    )
    assert readable.tidy(text) == [
        "洗衣这条街上，青石洗衣的打算是让附近的人不用再买洗衣机。", "别家学不来，因为年卡把常来的人都留住了。",
        "的确，它也有短处。", "短处在哪里", "单洗几乎不赚。",
    ]
    # 说话人、下一条开头的是另一句。
    apart = ["王小明问的是", "小林：年卡多少钱？", "答案是", "1、一百块。", "2、看哪家店。"]
    assert readable.tidy("\n".join(apart)) == apart
    # 聊天截图一条一行，句末不点标点。
    chat = ["它家的年卡", "的确不贵", "单洗的话是", "隔壁便宜一点", "你自己看吧"]
    assert readable.tidy("\n".join(chat)) == chat


def test_a_link_in_brackets_is_put_back_into_its_sentence():
    """「（参考：另一篇的标题）」里的标题是链接，公众号里自成一段，一句话切成三行。标题说的是另一篇，不画，也不从它起头。"""
    text = (
        "青石的年卡今年卖到 28 块（参考：\n大学城这门生意，青石的利润到底从哪里来？\n），我自己等的是 25 块，"
        "会员一少，青石的利润就薄。\n门口的灯坏了很久。"
    )
    lines = readable.tidy(text)
    assert lines == [text.split("\n门口")[0].replace("\n", ""), "门口的灯坏了很久。"]
    shown = readable.excerpt(lines, STREET)
    assert (shown.text.split("\n")[0], shown.key) == (lines[0], "会员一少，青石的利润就薄")
    # 括号里自己有几段话的，一段还是一段。
    apart = ["青石去年关了一家店。（房东要涨租。", "谈了三个月没谈下来。）", "今年又开了两家。"]
    assert readable.tidy("\n".join(apart)) == apart


def test_rows_of_a_filing_keep_the_name_of_their_table():
    """财报的表格只摆几行，单位那一行跟着摆；写着第几页的一行不摆，两张表里一样的行都留着。"""
    same = "支付给职工以及为职工支付的现金：2026年 5,907；2025年 5,323"
    text = f"〔第 3 页〕\n公司靠会员费赚钱。\n（人民币百万元）\n{same}\n存货：2026年 718\n（人民币千元）\n{same}"
    lines = readable.tidy(text)
    assert lines == text.split("\n")[1:]
    every = readable.units(lines)

    def shown(first, last):
        return readable.filed(readable.show(lines, every[first], every[last]))

    assert shown(3, 3).text == "（人民币百万元）\n存货：2026年 718"
    assert shown(5, 5).text == f"（人民币千元）\n{same}"
    assert shown(3, 3).hidden == shown(3, 3).chars - len("（人民币百万元）存货：2026年 718")
    # 成句的话、已经带着表名的、什么都没摆的，照旧。
    assert shown(0, 0).text == lines[0] and shown(1, 2).text == "\n".join(lines[1:3])
    assert readable.filed(readable.Shown((), 0, 0)).lines == ()


def test_a_row_of_a_filing_is_never_cut_in_half():
    """列多的一行太长，断句时在分号处分开了：只选中半行的，整行一起摆。"""
    row = "分部收入：" + "；".join(f"第{n}个地区的营业收入合计 {n},907" for n in range(1, 10))
    lines = [row, "公司靠会员费赚钱。"]
    every = readable.units(lines)
    assert len(every) > 2
    shown = readable.filed(readable.show(lines, every[0], every[0]))
    assert shown.text == row and shown.hidden == len(lines[1])


def test_a_table_in_the_results_shows_a_few_rows_around_the_one_that_matched():
    lines = [
        "（百万美元）", "收入：2026年 9；2025年 8", "成本：", "商品：2026年 5；2025年 4", "人工：2026年 2；2025年 2",
        "费用：", "以下各项不含税。", "北美：收入 1；成本 2",
    ]
    every = readable.units(lines)

    def rows(at, least):
        return readable.filed(readable.show(lines, every[at], every[at]), rows=least).text.split("\n")

    assert rows(3, 1) == [lines[0], lines[3]]
    # 先往下，下面没有了往上；后面没有数的小标题、别的表和成句的话都不带。
    assert rows(3, 2) == [lines[0], *lines[3:5]]
    assert rows(3, 5) == lines[:5] and rows(1, 2) == lines[:4]
    assert rows(6, 5) == [lines[6]] and rows(7, 5) == [lines[7]]


def test_rows_of_another_group_are_not_carried():
    """毛利、经营溢利下面各列一遍两个品牌：摆经营溢利，不带上面毛利的那几行。"""
    lines = [
        "（人民币百万元）", "毛利：2026年 90；2025年 80", "雨伞：2026年 60；2025年 50", "雨衣：2026年 30；2025年 30",
        "经营溢利：2026年 40；2025年 30", "雨伞：2026年 25；2025年 20", "雨衣：2026年 15；2025年 10",
    ]
    every = readable.units(lines)
    shown = readable.filed(readable.show(lines, every[4], every[4]), rows=9)
    assert shown.text.split("\n") == [lines[0], *lines[4:]]
    # 接着讲的一句话上面的表，名字不重的照样带着。
    said = [*lines[:2], "毛利增加，主要由于卖得贵了。"]
    assert said[1] in readable.filed(readable.excerpt(said, [(1.0, ["毛利增加"])])).text


def test_a_row_comes_with_the_line_it_belongs_under():
    """「云：2026年 88」单看不知道是收入还是利润：它归在「经营利润：」下面，那一行也摆出来，别的几块照样收着。"""
    lines = [
        "（人民币百万元）", "收入：", "电商：2026年 500", "云：2026年 517",
        "经营利润：", "电商：2026年 40", "云：2026年 88",
    ]
    every = readable.units(lines)
    row = readable.show(lines, every[6], every[6])
    assert readable.filed(row, under=("经营利润",)).text.split("\n") == [lines[0], lines[4], lines[6]]
    assert readable.filed(row).text.split("\n") == [lines[0], lines[6]]
    # 表格前面引出它的那一句也一样；写在后面的、没有的，不管。
    lines = ["下表列出各产品的收入：", "手机：2026年 490", "电脑：2026年 87"]
    row = readable.show(lines, readable.units(lines)[2], readable.units(lines)[2])
    assert readable.filed(row, under=(lines[0],)).text.split("\n") == [lines[0], lines[2]]
    assert readable.filed(row, under=("没有这一行",)).text == lines[2]


def test_the_row_asked_for_is_the_one_marked():
    """问服务的收入：画线的是「服务」那一行，不是写着「收入」的合计。"""
    lines = ["（百万元）", "手机：2026年 490", "服务：2026年 123", "总收入：2026年 613"]
    shown = readable.excerpt(lines, ((1.0, ["服务"]), (2.0, ["总收入"])), near=lines[2])
    assert readable.filed(shown, rows=5).key != lines[2]
    marked = readable.filed(shown, rows=5, found=lines[2])
    assert marked.key == lines[2] and marked.text.split("\n") == lines
    assert readable.filed(shown, rows=5, found="没有这一行").key == readable.filed(shown, rows=5).key


def test_the_lines_named_beforehand_show_first():
    """「腾讯 财报」：先摆它报收入和利润的那几句、那几行，中间隔着的收起来。"""
    lines = [
        "摘要：", "净收入为人民币 500 亿元，同比增加 25%。门店多开了 90 家。• 净利润为人民币 139 亿元。",
        "（人民币百万元）", "收入：2026年 500", "成本：2026年 300", "净利润：2026年 139", "每股盈利：2026年 3",
    ]
    words = readable.quoted(lines, ["净收入为人民币500亿", "净利润为人民币 139 亿"])
    assert words.text == "净收入为人民币 500 亿元，同比增加 25%。• 净利润为人民币 139 亿元。"
    assert _joined(words) == lines and words.key == ""
    assert words.hidden == words.chars - len(words.text)
    table = readable.quoted(lines, [lines[3], lines[5]])
    assert table.text == "\n".join([lines[3], lines[5]])
    # 表格再带上表名，不够几行的往下带。
    assert readable.filed(table).text == "\n".join([lines[2], lines[3], lines[5]])
    assert readable.filed(table, rows=3).text == "\n".join([lines[2], lines[3], *lines[5:]])
    # 没有要先摆的、对不上的，从头摆起。
    assert readable.quoted(lines, []) == readable.quoted(lines, ["没有这一句。", ""]) == readable.excerpt(lines)
    assert readable.quoted([], ["收入"]).lines == ()
    # 一样的一行写了两遍的，要跟在上一句后面的那一遍；后面没有的，才回头找。
    twice = ["分产品：", "雨伞：60", "其他：40", "分地区：", "境内：60", "其他：40"]
    found = [line[0][1] for line in readable.quoted(twice, [twice[4], twice[5]]).lines]
    assert found == ["rest", "rest", "rest", "rest", "", ""]
    assert readable.quoted(twice, [twice[4], twice[1]]).text == "雨伞：60\n境内：60"


def test_a_quote_is_shown_without_its_neighbours():
    """整段引着董事长的话，一截里有好几句：只摆抄了的那一句，抄了半句的摆整句，两句中间的一起摆。"""
    opening, stores = "“三件事都在往前走。", "第一，门店开到了四十家，比去年多了一倍，客人也多了三成。"
    chips = "第二，芯片的分拆正在推进；分完以后各管各的。"
    plan = "最后，我们宣布了新的回购计划，明年开始买，一共花三亿元。”"
    line = f"{opening}{stores}{chips}{plan}董事长说。"
    assert [unit.of([line]) for unit in readable.units([line])] == [line.removesuffix("董事长说。"), "董事长说。"]
    for quotes, shown in (
            ([chips], chips), (["第二，芯片的分拆正在推进"], "第二，芯片的分拆正在推进；"),
            (["客人也多了三成"], stores), (["三件事都在往前走。"], opening), (["一共花三亿元。"], plan),
            ([stores, plan], f"{stores}{chips}{plan}"), ([f"{opening}{stores}"], f"{opening}{stores}")):
        told = readable.quoted([line], quotes)
        assert told.text == shown and _joined(told) == [line], quotes
    said = "He said: “We sell toys. We also sell books. We lease 40 stores in the U.S., all of them small.”"
    assert readable.quoted([said], ["We also sell books."]).text.strip() == "We also sell books."
    # 缩写后面的点不是一句的结尾，分号是。
    deal, stock = "Under the U.S. Government Agreement, the agency paid us $5 million;", " We issued stock."
    assert readable.quoted([deal + stock.lower()], ["the agency paid us $5 million"]).text.strip() == deal


def test_a_table_cut_in_two_reads_as_one():
    """一张表断在两段里，两段连起来摆：后一段开头的「（接上表：……）」不用再写。"""
    lines = ["（人民币千元）", "境内：2026年 700", "（接上表：人民币千元）", "境外：2026年 300", "上面各数未经审计。"]
    shown = readable.filed(readable.quoted(lines, [lines[1], lines[3]]))
    assert shown.text == "\n".join([lines[0], lines[1], lines[3]])
    # 开头就是「（接上表：……）」的照旧是表名。
    assert readable.filed(readable.quoted(lines[2:], [lines[3]])).text == "\n".join(lines[2:4])


def test_rows_from_two_tables_each_come_with_their_own_name():
    """经营溢利在第 3 段，厂房在第 40 段：一张百万元，一张千元，只写头一张的表名，后一行读成三十亿。"""
    lines = ["（人民币百万元）", "经营溢利：2026年 12", "存货：2026年 5",
             "（接上表：人民币千元）", "使用权资产：2026年 800", "厂房：2026年 3,000"]
    apart = readable.filed(readable.quoted(lines, [lines[1], lines[5]]))
    assert apart.text == "\n".join([lines[0], lines[1], lines[3], lines[5]])
    assert [look for ((_text, look),) in apart.lines] == ["name", "", "rest", "name", "rest", ""]
    # 挨着的行只在自己那张表里找。
    assert readable.filed(readable.quoted(lines, [lines[2]]), rows=3).text == "\n".join(lines[:3])
    # 两张表的表名一个字不差的，写一遍；隔着话的一张张照样认得出来。
    same = [lines[0], lines[1], "上面各数未经审计。", *lines[:1], lines[5]]
    assert readable.filed(readable.quoted(same, [same[1], same[4]])).text == "\n".join([same[0], same[1], same[4]])
    # 没写表名的一张表断在两段里，后一段开头光写「（接上表）」，还是一张表。
    bare = ["境内：2026年 700", "（接上表）", "境外：2026年 300"]
    assert readable.filed(readable.quoted(bare, bare[:1]), rows=2).text == "\n".join([bare[0], bare[2]])


@pytest.mark.parametrize(("under", "before", "row", "still"), [
    ("经营开支", "研发开支：2026年 50", "经营亏损：2026年 (8)", False),
    ("Changes in liabilities", "Accounts payable：2026 7", "Net cash provided by operations：2026 90", False),
    ("经营开支", "经营利润：2026年 30", "所得税：2026年 5", False),  # 已经过了利润那一行
    ("经营开支", "研发开支：2026年 50", "行政开支：2026年 20", True),
    ("游戏", "收入：2026年 50", "经营利润：2026年 30", True),  # 一个分部的利润，不写是谁的就当成了整个公司的
])
def test_a_list_of_expenses_ends_at_the_profit(under, before, row, still):
    """「（接上表：百万元，“经营开支”之下）」：开支列到「经营亏损」就完了，它和下面几行不在「经营开支」之下。"""
    lines = [f"（接上表：百万元，“{under}”之下）", before, row]
    shown = readable.filed(readable.show(lines, *[readable.units(lines)[2]] * 2))
    assert shown.text.split("\n") == [lines[0] if still else "（接上表：百万元）", row]


def test_items_left_empty_are_not_shown_as_headings():
    """A 股的报表照模板把没有的项目也列上（「拆出资金：」），和小标题一个样：不摆。"""
    lines = [
        "（人民币元）", "流动资产：", "货币资金：期末 90；期初 80", "拆出资金：", "应收票据：",
        "应收账款：期末 30；期初 20", "应收保费：", "应收分保账款：", "应收分保准备金：", "存货：期末 60；期初 50",
        "非流动资产：", "长期股权投资：", "固定资产：期末 70；期初 60", "流动负债：", "短期借款：",
    ]
    every = readable.units(lines)
    shown = readable.filed(readable.show(lines, every[1], every[-1]))
    assert shown.text.split("\n") == [lines[at] for at in (0, 1, 2, 5, 9, 10, 12)]
    assert _joined(shown) == lines and shown.hidden == sum(len(lines[at]) for at in (3, 4, 6, 7, 8, 11, 13, 14))
    around = readable.filed(readable.show(lines, every[5], every[5]), rows=3)
    assert around.text.split("\n") == [lines[at] for at in (0, 5, 9, 10, 12)]
    # 一段里一个小标题都没有的，也一样。
    middle = readable.filed(readable.show(lines[3:10], *(readable.units(lines[3:10])[at] for at in (0, -1))))
    assert middle.text.split("\n") == [lines[5], lines[9]]
    # 问的就是空着的那一行，照样摆出来；没有几行空着的表，没有数的就是小标题。
    assert lines[6] in readable.filed(readable.show(lines, every[6], every[6])).text
    small = ["（百万美元）", "资产：", "现金：2026年 9", "土地：", "厂房：2026年 5"]
    whole = readable.units(small)
    assert readable.filed(readable.show(small, whole[1], whole[-1])).text.split("\n") == small


def test_the_name_of_a_table_does_not_claim_rows_under_another_heading():
    """「（接上表：单位：元，“分产品”之下）」：下面换了「分地区：」，那几行就不在「分产品」之下了。"""
    lines = ["（接上表：单位：元，“分产品 › 雨具”之下）", "雨衣：2026年 40",
             "分地区：", "境内：2026年 70", "境外：2026年 30"]
    assert readable.filed(readable.quoted(lines, [lines[1]])).text == "\n".join(lines[:2])
    shown = readable.filed(readable.quoted(lines, lines[2:]))
    assert shown.text == "\n".join(["（接上表：单位：元）", *lines[2:]])


def test_a_row_is_shown_with_the_part_of_the_company_it_belongs_to():
    """「Operating income」每个分部各写一行：只摆后面那一行，不写在「Online」下面，会当成整个公司的。"""
    lines = ["（in millions〔百万美元〕）", "Stores：", "Net sales〔净销售收入〕：2026年 480",
             "Operating income〔经营利润〕：2026年 48", "Online：", "Outside the region：",
             "Net sales〔净销售收入〕：2026年 95", "Operating income〔经营利润〕：2026年 9",
             "Total operating income：2026年 57", "Shares outstanding：2026年 12",
             "Current liabilities〔流动负债〕：", "Accounts payable〔应付账款〕：2026年 31",
             "Long-term assets：", "Goodwill〔商誉〕：2026年 70"]

    def shown(row: int) -> list[str]:
        return readable.filed(readable.quoted(lines, [lines[row]])).text.split("\n")

    assert shown(3) == [lines[0], "Stores：", lines[3]]
    assert shown(7) == [lines[0], "Online：", "Outside the region：", lines[7]]  # 挨着写的两个，一层套一层
    assert shown(8) == [lines[0], lines[8]] and shown(9) == [lines[0], lines[9]]  # 合计、合计后面的，不在它下面
    assert shown(11) == [lines[0], lines[11]] and shown(13) == [lines[0], lines[13]]  # 看行名就知道的不写
    # 中文的表照模板空着的行和小标题一个样，不当小标题摆。
    sheet = ["（单位：元）", "拆出资金：", "应收票据：期末余额 25", "应收账款：期末余额 150"]
    assert readable.filed(readable.quoted(sheet, [sheet[3]])).text.split("\n") == [sheet[0], sheet[3]]


@pytest.mark.parametrize("text, whole", [
    ("renewal rates were 90.0% worldwide.", True), ('He said "we never raise prices."', True), ("Why?", True),
    ("货卖得便宜。", True), ("when combined with the operating efficiencies,", False), ("货卖得便宜，", False),
])
def test_where_a_sentence_ends(text, whole):
    assert readable.finished(text) is whole


def test_a_long_sentence_that_counts_its_points_is_cut_at_each_point():
    said = ("青石洗衣靠三样把价钱压下来：1.店里不请店员，客人自己扫码付钱、自己把衣服搬进搬出；"
            "2.机器一次买一百台，厂家便宜 2.5 成；3.店开在房租便宜的小街上，客人都是走路来的，它从来不花钱做广告，"
            "省下来的钱又拿去把价钱压低一点，这样来的人更多，来的人多了，它又能一次多买几台机器；还有一样他没有说。")
    cuts = [said[unit.start:unit.end] for unit in readable.units([said])]
    assert [cut[:8] for cut in cuts] == ["青石洗衣靠三样把", "2.机器一次买一", "3.店开在房租便"]
    assert "".join(cuts) == said and [readable.counted(cut) for cut in cuts] == [False, True, True]
    assert not readable.counted("2.5 亿元的货") and readable.counted("第二，机器") and readable.counted("（三）店面")


def test_an_english_sentence_that_leans_on_the_one_before():
    assert readable.leans("This process creates handling efficiencies.") and readable.leans("But it works.")
    assert not readable.leans("Italy is a small market.") and not readable.leans("Soft drinks sell well.")


def test_the_same_paragraph_translated_twice_is_one_paragraph():
    one = "聚合者的利润来自直接握住用户：供给方多了，用户体验更好，来的用户更多，供给方就更离不开它。它拿走三成佣金。"
    two = "聚合者的利润来自直接握住用户：供给方越多，用户体验越好，来的用户也越多，供给方就越离不开它。它拿走三成佣金。"
    assert readable.alike(one, two) and readable.alike(one, one[:30])
    # 数不一样的是两件事，阿拉伯数字和汉字写的都算。
    assert not readable.alike(one + "去年赚了 300 亿。", two + "去年赚了 500 亿。")
    assert not readable.alike(one + "去年赚了三百亿。", two + "去年赚了五百亿。")
    assert not readable.alike(one, "开市客的利润来自会员费：货按成本价卖，会员觉得划算，年年续费，采购量大了进价更低。")


def test_a_heading_alone_is_never_all_that_is_shown():
    """段落切在小标题上：小标题把搜的词写全了，光摆它一行等于什么都没说。"""
    groups = [(1.0, ["聚合"]), (1.0, ["理论"])]
    body = ["聚合者直接握住用户，供给方只能跟着用户走。", "供给方越分散，它越有本钱谈价。", "聚合理论"]
    shown = readable.excerpt(body, groups)
    assert shown.text.startswith(body[0]) and shown.text != "聚合理论"
    # 小标题下面有话的，连着下面的话一起摆。
    assert readable.excerpt(["聚合理论", body[0]], groups).text == "\n".join(["聚合理论", body[0]])


def test_who_replied_and_when_is_never_all_that_is_shown():
    """评论区每条上面是名字和时间。以前搜到这样一段，摆出来的只有「某某 回复网友（时间）」一行。"""
    lines = [
        "王小明 回复网友（2026-01-02 10:30）", "没呢", "王小明 回复网友（2026-01-03 15:56）",
        "它家更像是装备好的洗衣厂，省下的人工比街上谁都多。", "王小明（2026-01-03 21:31）", "隔壁也在找人接手…",
    ]
    assert readable.excerpt(lines, [(1.0, ["不存在的词"])]).text == lines[3]
    shown = readable.excerpt(lines, [(1.0, ["接手"])])
    assert shown.text == lines[5] and _joined(shown) == lines
    # 整篇是一个帖子的，打头那行带着编号，占掉两行。
    post = ["王小明（2026-01-02 10:30，topic_id 48488118521）", "一家店的房租、工资都是固定的，多卖一杯就多赚一杯。"]
    shown = readable.excerpt(post, [(1.0, ["房租"])])
    assert shown.text == post[1] and _joined(shown) == post


def test_lines_of_a_chat_without_full_stops_are_not_headings():
    """聊天截图一条一行、句末没有标点：「护城河是通过流量分发来实现的」是接着上一条说的，不是小标题。"""
    groups = [(1.0, ["拼多多"]), (1.0, ["护城河"])]
    lines = ["作者：拼多多逼商家给最低价，成了它的牌", "护城河是通过流量分发来实现的", "你没有价格优势，就会失去流量"]
    assert readable.excerpt(lines, groups).text == "\n".join(lines)
    # 上面那段说完了，才是小标题：不接到上一节里。
    parts = ["拼多多靠低价赚钱。", "怎么看护城河", "先看订单够不够密，再看商家离不离得开。" * 5]
    assert readable.excerpt(parts, [(1.0, ["低价"])]).text == parts[0]


def test_what_is_shown_does_not_stop_before_the_point():
    groups = [(1.0, ["苹果"]), (1.0, ["赚钱"])]
    # 停在「摘自某文：」上等于话没说完：带得下就带上后面那句，带不下连它一起收着。
    quoted = "只有它的设备能装这个系统，别人想用也买不到。"
    lines = ["从赚钱的角度看，苹果就是垄断。", "摘自《一切皆服务》：", quoted]
    assert readable.excerpt(lines, groups).text.endswith(quoted)
    assert readable.excerpt([*lines[:2], "别人想用也买不到" * 6 + "。"], groups, size=40).text == lines[0]
    # 「虽然」后面那半句才是要紧的，画线画过去。
    line = "虽然苹果的手机不靠低价赚钱，它的服务却能一年一年收下去，而且越收越多，用户还越来越离不开它这一套东西。"
    assert readable.excerpt([line], groups).key == "虽然苹果的手机不靠低价赚钱，它的服务却能一年一年收下去"


@pytest.mark.parametrize(("line", "key"), [
    # 只画到「因为竞争」「打光以后」，读者不知道后来怎么样。
    ("我问过几位老板，青石一家店的利润确实因为竞争，从一年八万掉到了五万，少了三成多，明年是多是少，谁也说不准，都在等着看。",
     "青石一家店的利润确实因为竞争，从一年八万掉到了五万"),
    ("洗衣店这一行，当小店的利润被竞争打光以后，留下来的那几家就能慢慢把价钱涨回去，客人附近也没有别的地方可去，只好照着付。",
     "当小店的利润被竞争打光以后，留下来的那几家就能慢慢把价钱涨回去"),
    # 括号里说着整句话的，画到括号前面，不从括号里、也不从它后面那半句画起。
    ("洗衣店这一行，当小店的利润被竞争打光以后，留下来的几家一年能多赚两成（只算大学城那几条街，算上别处还要多），"
     "客人附近也没有别的地方可去，只好照着付。", "当小店的利润被竞争打光以后，留下来的几家一年能多赚两成"),
    ("开店先看街口（说的是整条街怎么走人，不光看利润和竞争）、房租和客人，三样都要过得去，差一样我都不会签这个字。",
     "开店先看街口（说的是整条街怎么走人，不光看利润和竞争）、房租和客人"),
    # 原因说在后面的已经说完了，「当然」也不是「当……的时候」。
    ("青石的利润守得住，是因为竞争对手养不起修理队，机器坏了要等一个星期，客人提着湿衣服白跑两趟，就不来了。",
     "青石的利润守得住，是因为竞争对手养不起修理队"),
    ("同行当然知道竞争会打掉利润，可谁也不肯先停下来，停下来的那家店客人马上就走光了，再也回不来。",
     "同行当然知道竞争会打掉利润"),
    # 「不是……，而是……」画到后半句，要说的在那里。
    ("洗衣店扛得住竞争，利润不是靠位置好守住的，而是靠机器从来不坏，客人哪天来都洗得上，慢慢就不去别家了，这一点很少有人提起。",
     "洗衣店扛得住竞争，利润不是靠位置好守住的，而是靠机器从来不坏"),
    # 引号配成对：开头掐掉的那半个补回来，后面的也补上。
    ("“竞争把利润打光”这句话在青石街上听了三十年，说的人换了好几批，店倒是越开越多，谁也没有真的走。",
     "“竞争把利润打光”这句话在青石街上听了三十年"),
    ("王小明把这条街上的竞争叫作“拿利润换时间”，这话说得不客气，听的人倒是都笑了，笑完接着去进货，谁也没当真。",
     "王小明把这条街上的竞争叫作“拿利润换时间”"),
])
def test_the_underline_does_not_stop_at_half_a_sentence(line, key):
    assert readable.excerpt([line], [(1.0, ["竞争"]), (1.0, ["利润"])]).key == key


@pytest.mark.parametrize(("line", "key"), [
    # 标题里写着搜的词，说的是另一篇：画这一段自己讲的那句，从标题后面画起，不带半个书名号。
    ("昨天的《青石洗衣的年卡，顶住了多少次降价？》讲了青石洗衣的利润靠年卡，会员一年来五十次。",
     "讲了青石洗衣的利润靠年卡，会员一年来五十次"),
    # 标题前后的话接着说同一件事，就连着标题一起画，不停在标题中间，也不停在「如文章」。
    ("青石洗衣的利润，如文章《洗衣店，靠什么活下来？》所说，全靠年卡。",
     "青石洗衣的利润，如文章《洗衣店，靠什么活下来？》所说，全靠年卡"),
    # 只有标题里写着搜的词，这一段什么也没说：不画。
    ("昨天写了《青石洗衣的利润，到底从哪里来？》，下面有朋友留言问了很多，今天接着回。", ""),
])
def test_the_title_of_another_article_is_not_what_this_one_says(line, key):
    assert readable.excerpt([line], [(1.0, ("青石洗衣",)), (1.0, ("利润",))]).key == key


def test_a_long_sentence_is_never_cut_inside_a_title():
    line = (
        "这条街上最典型的就是青石洗衣这一家，在文章《青石洗衣三季度简评：单洗降价是老板给所有年卡会员的一封公开信》与"
        "《青石洗衣的年卡不如白云洗衣，但门店比它多》讲过：两年前改了年卡的规矩，当年少收了一百万，"
        "但光是后来新开的那几家门店，两年里就多挣回来五百万，当时还没多少人知道它们在哪里呢。"
    )
    said = [unit.of([line]) for unit in readable.units([line])]
    assert "".join(said) == line and len(said) > 1
    assert all(part.count("《") == part.count("》") for part in said), said


def test_a_long_sentence_is_cut_outside_its_brackets():
    """数着一家一家说、逗号都在括号里的，断在括号后面：不然摆出来的从「去年花掉一半收入）、」起头。"""
    line = (
        "说到底要看手里能剩多少现钱，先看看青石洗衣、白云洗衣和大学城那几家开了二十年的老店，再去看看城西那几家洗衣厂"
        "（一直在添机器，光去年就花掉了一多半收入）、南门的连锁店（平均挣十块钱只剩三块是现钱）、干洗店、洗鞋的铺子和酒店里的洗衣房，"
        "谁家手里攒得下钱，谁家只是看着热闹，差距就看得明白了。"
    )
    said = [unit.of([line]) for unit in readable.units([line])]
    assert "".join(said) == line and len(said) == 2
    assert all(part.count("（") == part.count("）") for part in said), said
    # 别处断不开的，才断在括号里。
    line = (
        "青石洗衣这些年多出来的利润差不多都是靠涨价得来的（开不到城西去，也没法叫人多洗几桶，学校就那么几所）；"
        "白云洗衣这些年多出来的利润差不多都是靠多开店得来的（它也能涨价，可老板说先不动这一手，等店开满了、街上找不到空铺面了再说，"
        "到那时候一桶加一块钱，客人多半也不会走）。"
    )
    assert len(line) > readable.LONG
    assert [len(unit.of([line])) <= readable.LONG for unit in readable.units([line])] == [True, True]


def test_an_excerpt_long_enough_stops_where_the_paragraph_ends():
    told = (
        "开市客卖货几乎不加价，商品上赚的钱只够付房租和工资，利润主要靠会员费。价格比旁边低两成，会员才愿意每年续费，"
        "续费的人多了，它又能向厂家压更低的价。品种只有别家的零头，一样东西卖得多，仓库搬一次货就够，雇的人也少。"
    )
    turn = "再来看它今年怎么推加油站，看下图。"
    assert 0.6 * readable.SHOWN <= len(told) < readable.SHOWN - len(turn)
    assert readable.excerpt([told, turn], SHOP).text == told
    # 同一段里还有话就接着带；这一段太短，下一段照带。
    assert readable.excerpt([told + turn], SHOP).text == told + turn
    assert readable.excerpt([WHY, REST], SHOP).text.replace("\n", "") == WHY + REST


STREET = [(1.0, ("青石",)), (1.0, ("利润",))]
# 130 字以上的一句，会在逗号处再分成两截。
ONE_BREATH = (
    "青石洗衣的利润一半来自大学城那几条街，学生没有洗衣机，一个礼拜来两趟，机器从早转到晚，房租却比市中心便宜一半，"
    "店里只留一个人看着，坏了的机器当天晚上就有人来修，"
    "所以同样一台机器别家一天洗六桶它能洗十一桶，多出来的五桶几乎都是赚的，这笔账算下来别人很难跟着学，学了也找不到第二个大学城。"
)


def test_a_colon_is_not_where_a_passage_ends():
    """写到搜的词的那一行停在冒号上：要说的在后面，连后面那句一起摆，前面那段就不带了。"""
    before = "青石洗衣的客人比同行多，靠的是学生：一台机器一天能多洗五桶。" + "店里的灯晚上十点才关。" * 8
    point = ["青石守住利润还有第二样东西：", "一是机器当天就有人修，" + "二是换一家就得重新办卡，" * 9 + "很麻烦。"]
    assert readable.excerpt([before, *point], STREET).text == "\n".join(point)
    linked = point[0] + "（参考：大学城的生意经）"
    assert readable.excerpt([before, linked, point[1]], STREET).text == f"{linked}\n{point[1]}"
    # 后面什么都没有了，才停在冒号上。
    assert readable.excerpt([point[0]], STREET).text == point[0]


def test_both_ends_are_whole_sentences_when_there_is_room():
    """一句话太长、在逗号处分成两截的：后面带得下就把它说完，前面带不下整句就一截都不带。"""
    assert len(ONE_BREATH) > readable.LONG
    assert readable.excerpt([ONE_BREATH, "对面的店去年关了。" * 9], STREET).text == ONE_BREATH
    told = "青石的利润就是这样一桶一桶洗出来的，" + "客人排队的时候还会顺手买一瓶洗衣液，" * 5 + "这也是钱。"
    shown = readable.excerpt([ONE_BREATH.replace("青石", "这家").replace("利润", "收入"), told], STREET)
    assert shown.text == told
    # 原文在逗号后面换了行的，也是一句话。
    broken = [
        "青石的利润靠学生撑着，" + "一台机器一天能洗十一桶，" * 8 + "但",
        "暑假学校没人，" + "机器就停在那里，" * 8 + "很可惜。",
    ]
    assert readable.excerpt([*broken, "对面的店去年关了。" * 20], STREET).text == "\n".join(broken)


def test_pointing_to_another_article_is_not_part_of_the_point():
    """「（参考：某篇的标题）」夹在中间照原样，不拿它开头，也不停在它上面。"""
    told = "青石的利润靠学生撑着，学校在哪里，店就开到哪里，别处的客人它并不太在意。"
    aside = ["（参考：", "大学城的生意经）"]
    assert readable.excerpt([told + aside[0], aside[1], "对面的店去年关了。" * 20], STREET).text == told
    title = ["（参考：", "青石的利润从哪里来）"]
    assert readable.excerpt(["门口的灯坏了很久。" + title[0], title[1], told], STREET).text == told
    # 切块切在括号前半边上的，不摆那半个括号。
    assert readable.excerpt([told + "（"], STREET).text == told


def test_a_sentence_that_only_points_back_is_not_the_answer():
    listed = "3.机器坏了两小时就有人来修。"
    points = "以上 3 点就是好店的标准，青石、白石都是这样做的。"
    told = "一家店好不好，看客人来第二次的时候还排不排得上机器，标准只有这一条。"
    groups = [(2.0, ["好店", "店好"]), (1.0, ["标准"])]
    shown = readable.excerpt([listed, points, told], groups)
    assert "标准只有这一条" in shown.key and "以上" not in shown.key
    # 整段只有这一句写着要找的词：从它摆起，不画线，算没答上，排到后面去。
    after = "我不去的那几家，机器坏了三天没人管。" * 6
    only = readable.excerpt([listed, "别的话说了很多很多。" * 12, points + after], groups)
    assert only.text == points + after and only.answers == 0 and not only.key
    # 「以上海为例」「10 元以上」说的不是前面那一列。
    for text in ("以上海的店为例，好店的标准是客人排不排得上机器。", "标准是一天洗 80 桶以上，这样的好店才赚钱。"):
        assert readable.excerpt([text], groups).answers > 0


def test_a_paragraph_retold_with_other_sentences_around_it_says_nothing_new():
    before = (
        "常有人问：“青石洗衣什么时候自己开店？”答案是永远不会。为什么要开呢？每一单它都有抽成，不用付一分钱房租；它既能"
        "维持中立的名声，又能从别家的店里赚钱，实际上靠的正是它声称不做的生意。取送网难在开头，头两年车比单子多，"
        "熬过去的只有这一家。"
    )
    again = (
        "人们总在问，“青石洗衣什么时候自己开门店？”答案是永远不会。为什么要做？每一单它都能抽成，房租一分钱都不用付；"
        "它还能维持自己中立的名声，一边从别家的店里赚钱，一边实际上靠它声称不做的生意。"
    )
    assert readable.retold(again, before) and not readable.alike(again, before)
    # 后面接着讲了更多别的，就不是又说一遍。
    more = "真正的麻烦在骑手：下雨天送不过来，客人等上三天，下一次就去楼下那家了。车和人要先养着，冬天尤其费钱。"
    assert not readable.retold(again + more * 2, before)
    # 写着前面没有的数、太短的、英文的，都不算。
    assert not readable.retold(again + "一年开了 40 家。", before)
    assert not readable.retold("青石洗衣什么时候自己开店？", before) and not readable.retold("", before)
    night = "The laundry keeps its machines running at night because the power is cheaper."
    assert not readable.retold(night, "Because the power is cheaper at night, the laundry keeps its machines running.")


def test_one_sentence_translated_twice_is_the_same_sentence():
    groups = [(3.0, ["青石洗衣"]), (2.0, ["护城河"])]
    before = (
        "先看一个事实：青石洗衣自己就是这张取送网最大的客户。我预计它会把取送网开放给别的店，这会提高规模收益，"
        "进而加深青石洗衣最终的护城河。"
    )
    again = "我预计公司会把取送网开放给别的店使用，这会提高规模回报，进而加深青石洗衣最终的护城河"
    assert readable.repeats(again, before, groups) and not readable.alike(again, before)
    # 搜的词条条都写着，去掉再比；去掉以后太短的看不出来。
    assert not readable.repeats("青石洗衣的护城河在别处：客人搬走了，会员卡还能在另一个城市用", before, groups)
    assert not readable.repeats("青石洗衣最终的护城河", before, groups)
    # 换了一季，句子差不多，数不一样。
    quarter = "青石洗衣第三季度的毛利率比去年同期高了 {} 个百分点，主要因为换了省水的机器"
    assert readable.repeats(quarter.format(2), quarter.format(2) + "，还少请了人。", groups)
    assert not readable.repeats(quarter.format(3), quarter.format(2) + "，还少请了人。", groups)
    assert not readable.repeats("", before, groups) and not readable.repeats(again, "", groups)


def test_what_was_told_before_is_not_told_again():
    groups = [(1.0, ["回购"]), (1.0, ["现金"])]
    quoted = "这家公司账上躺着三百亿现金，宁可放着，等便宜的时候才回购，因为买贵了是替走掉的股东抬价。"
    own = "回购花的是现金，所以要先问：这笔现金留在手里，还有没有更好的去处？"
    told = quoted.replace("宁可放着", "它宁可先放着").replace("才回购", "才去回购")
    lines = [quoted, own]
    assert readable.excerpt(lines, groups, size=60).text == quoted
    assert readable.excerpt(lines, groups, size=60, told=told).text == own
    # 除了那一段没有写到搜的词：答不上。
    assert readable.excerpt([quoted, "下面说点别的。"], groups, size=60, told=told).answers == 0


# 「青石洗衣商业模式」：「商业模式」切成两个词，公司名比它们重。
MODEL = [(5.0, ("青石洗衣",)), (2.5, ("商业",)), (2.5, ("模式",))]
ASIDE = "店开在城郊，停车场很大，周末总是排队，附近的人都认得这块招牌。" * 6


def test_asked_how_it_makes_money_the_account_comes_before_the_phrase():
    """搜「Costco商业模式」，第一条先摆的是「讨论它很重要，因为关系到公司整个商业模式的基础」，讲怎么赚钱的那句收在下面。"""
    asked = readable.asks("青石洗衣商业模式", MODEL)
    assert asked == {1, 2}
    named = "讨论青石洗衣很重要，因为关系到公司整个商业模式的基础，所以有必要说清楚。"
    told = "青石洗衣不请店员，把机器和水电的成本压到最低，洗一次只收一半的价格，靠会员费赚钱。"
    lines = [named + ASIDE, told + ASIDE]
    assert named in readable.excerpt(lines, MODEL).text
    shown = readable.excerpt(lines, MODEL, asked=asked)
    assert told in shown.text and named not in shown.text and "会员费" in shown.key
    # 只搜「商业模式」，要找的就是写着它的，照旧。
    assert readable.asks("商业模式", MODEL[1:]) == frozenset()
    assert readable.asks("青石洗衣 护城河", [MODEL[0], (3.8, ("护城河",))]) == frozenset()


def test_asking_and_reporting_figures_are_not_explaining():
    """「大包装？高周转？收会员费？」是在问；「净利润为 20 亿美元，同比增长 11%」是报数字。两种都没有讲为什么。"""
    asked = readable.asks("青石洗衣商业模式", MODEL)
    told = "青石洗衣把毛利压到最低，利润来自会员费，客人省下的钱比年费多。"
    asking = "青石洗衣好在哪里？大包装？高周转？收会员费？成本低？价格低？都对，都不全。"
    figures = "青石洗衣上一季营收为 673 亿元，同比增长 8%，净利润为 20 亿元，毛利为 82 亿元，费用同比减少 3%。"
    bare = "青石洗衣上一季营收 673 亿元，毛利 82 亿元，经营利润 31 亿元，净利润 20 亿元，费用 51 亿元。"
    for empty in (asking, figures, bare):
        shown = readable.excerpt([empty + ASIDE, told + ASIDE], MODEL, asked=asked)
        assert told in shown.text and empty[:12] not in shown.text


def test_a_table_of_contents_is_not_what_the_article_says():
    """一篇讲几件事的，开头先列一遍标题：同一行后面又出现一次，那次才带着正文。"""
    title = "开市客赚钱，会员费涨价"
    body = "开市客今年的利润靠会员费，涨价以后续费的人没有少。"
    lines = [title, "跑车降价", "飞机晚点", title, body]
    shown = readable.excerpt(lines, SHOP)
    assert shown.text == f"{title}\n{body}"


def test_an_answer_brings_the_question_it_answers():
    """答的那句已经快占满，问的那句多超一点也带上：光看「涨了四分之一」，不知道什么涨了。"""
    asked = "开市客的年费每隔五六年涨一次，你知道这五年里物价涨了多少吗？"
    answer = (
        "涨了四分之一，开市客赚的还是那点年费，一年也就几十块钱，摊到每个月不到十块，会员在店里多买一箱牛奶、"
        "两盒鸡蛋就省回来了，剩下的都是白得的，所以每年到期都愿意接着交。"
        "店里的货照样按接近成本的价钱卖，毛利压得很低，全靠会员多、周转快把费用摊薄，对手没有年费垫着，跟着降价就要亏钱，最后只好认输。"
    )
    assert readable.SHOWN < len(asked + answer) < readable.SHOWN * 1.3
    shown = readable.excerpt([ASIDE + asked + answer + "别的话说到这里。" * 12], SHOP)
    assert asked + answer in shown.text


def test_what_someone_answered_comes_before_what_was_asked():
    """截图里网友问、王小明答，两句都写着要找的词：问的那句不算答案，画线画在答的那句上，两句一起摆。"""
    lines = [
        "2026-11-12 23:30",
        "价值投资新手：@王小明 记得上次青石洗衣跌的时候你买了，不知道这次怎么看青石洗衣？",
        "请教一下青石洗衣算是傻瓜也能管好的公司吗",
        "王小明：青石洗衣这门生意需要很好的管理团队，不然三五年以后可能就没那么厉害了。",
    ]
    shown = readable.excerpt(lines, [(1.0, ["王小明"]), (1.0, ["青石洗衣"])])
    assert shown.text == "\n".join(lines[1:])
    assert shown.key and shown.key in lines[3]


def test_an_interview_shows_the_question_with_its_answer():
    """问和答一起摆。停在下一个问题上的：答案带得下就带上，带不下，那一句问话也不摆。"""
    asked = "记者：去年关了一批店，你从这件事里学到了什么？"
    told = "王小明：洗衣店赚钱靠的是省工资。店员一多，收入没有变，就从赚钱变成亏钱，所以一个都不请，机器坏了自己去修。"
    after = "记者：隔壁请了三个店员，也开到了一百家，你怎么看？"
    groups = [(1.0, ["洗衣店"]), (1.0, ["省工资"])]
    short, long = "王小明：账和我们不一样。", "王小明：" + "他们的店开在商场里，客人都是来逛街的，" * 9 + "学不来。"
    assert readable.excerpt([asked, told, after, short], groups).text == "\n".join([asked, told, after, short])
    assert readable.excerpt([asked, told, after, long], groups).text == "\n".join([asked, told])


def test_two_questions_in_a_row_come_with_the_answer():
    """一段停在反问上，下一段又是一句问话：答的那句带得下就一起带上，以前停在第二句问话上。"""
    told = (
        "青石洗衣的护城河就在“近”这一个字上，店开得越密，客人越懒得换，机器用得越满，一桶衣服摊到的房租就越少，隔壁跟着降价只会亏钱。"
        "你今天嫌它一桶贵两块，这是事实，可是五年以前，大家都说它会关门，你再看看五年以后的青石洗衣呢？"
    )
    asked = "你要问青石洗衣有什么东西，隔壁是学不会的？"
    short, long = "它只在走路两分钟就到的地方开店。", "它只在走路两分钟就到的地方开店，" * 9 + "隔壁学不来。"
    assert readable.SHOWN * 0.6 < len(told) < readable.SHOWN
    groups = [(1.0, ["青石洗衣"]), (1.0, ["护城河"])]
    assert readable.excerpt([told, asked, short], groups).text == "\n".join([told, asked, short])
    assert readable.excerpt([told, asked, long], groups).text == "\n".join([told, asked])


def test_a_quote_is_shown_with_the_name_under_it():
    """文章开头引一段别人的话，下面署着名。以前搜这个人，摆出来的是「——某某」和下面不相干的一段。"""
    quote = "“洗衣店没有回头客就没有生意。客人记得住的只有一件事：上次来，机器是不是好的。”"
    lines = [quote, "——李四", "周末青石洗衣又开了两家店，排队的人不多。", "隔壁的干洗店关门了。"]
    shown = readable.excerpt(lines, [(1.0, ["李四"])])
    assert shown.text == f"{quote}\n——李四" and shown.answers > 0
    # 搜的词在引的话里，署名也带上；在下面那段里的，不把署名带过来。
    assert readable.excerpt(lines, [(1.0, ["回头客"])]).text == f"{quote}\n——李四"
    assert readable.excerpt(lines, [(1.0, ["青石洗衣"])]).text == "\n".join(lines[2:])


def test_a_title_in_two_lines_is_followed_down_to_the_text():
    """标题分成两行，或者几行话没打标点：接着往下摆到正文，不只剩一行标题。"""
    body = "青石洗衣降价，客人就去青石；隔壁降价，青石的客人不走。因为走路两分钟就到，机器又没有坏过。"
    lines = ["护城河高低的一个表现是", "对手降价能不能抢走你的客人", body]
    assert readable.excerpt(lines, [(1.0, ["护城河"])]).text == "\n".join(lines)
    # 图上一串标签、书的封面：不是一段话，只摆写到词的那一行。
    labels = ["护城河", "品牌", "规模", "成本", "网络", "口碑", body]
    assert readable.excerpt(labels, [(1.0, ["护城河"])]).text == "护城河"


def test_with_no_word_to_go_by_it_starts_where_there_is_something_to_read():
    """按意思找来的一段，一个词都没写到：开头只有「目录：」和几行标题的，从第一段话摆起。"""
    names = ["1.回到生意的本质", "2.价值从哪里来", "3.口号怎么写"]
    body = "洗衣店的老板都想聊价值。最近看到很多人开店只讲概念，没有一句话落在给客人省了什么上，一年以后都关了门。"
    lines = ["文章目录：", *names, body, names[0], "先有人愿意拿钱换干净的衣服，才有洗衣店。"]
    assert readable.excerpt(lines, [(1.0, ["不存在的词"])]).text.startswith("洗衣店的老板都想聊价值。")


def test_notes_that_are_nobodys_words_stay_folded():
    """识图加的「（小字，可能认错）」、文章开头的「文丨某某」：先不摆，展开了一个字不少。"""
    lines = [
        "文丨王小明", "编辑丨李四", "青石洗衣一家店一年收 26 万元，不请店员，所以剩得下 8 万。", "（小字，可能认错）",
        "隔壁多雇两个人，就从赚钱变成亏钱。",
    ]
    for groups in ([(1.0, ["青石洗衣"]), (1.0, ["隔壁"])], [(1.0, ["不存在的词"])]):
        shown = readable.excerpt(lines, groups)
        assert shown.text == f"{lines[2]}\n{lines[4]}" and _joined(shown) == lines
    # 停在冒号上的一句平常跟着后面一起摆，网页上放录音的那一行不算。
    for line in ("收听本文音频：", "收听本文：", "Listen to this post:"):
        lines = [line, "青石洗衣一家店一年收 26 万元，不请店员，所以剩得下 8 万。"]
        shown = readable.excerpt(lines, [(1.0, ["青石洗衣"])])
        assert shown.text == lines[1] and _joined(shown) == lines


@pytest.mark.parametrize("text", [
    "青石洗衣在河南省有三十个加盟商", "青石洗衣的生意做到了七个省份", "青石洗衣这个人不太靠谱", "青石洗衣靠近地铁站",
])
def test_a_word_inside_another_word_explains_nothing(text):
    """「省」「靠」是讲道理的词，「河南省」「靠谱」不是。"""
    groups = [(1.0, ["青石洗衣"])]
    assert readable.excerpt([text + "。"], groups).answers == 0.5
    assert readable.excerpt(["青石洗衣靠省店员的工资过日子。"], groups).answers > 0.5


def test_a_headline_cut_off_by_the_app_gives_way_to_the_whole_sentence():
    """截图里的标题让 App 截断了，正文里说全了：先摆说全了的那一句。"""
    lines = [
        "网友「小林」：某货运公司退还不合理费用1.2亿，整体抽成费率由约11%...",
        "三是切实降低平台抽成费率，整体由整改前约11%降至约9%，每年减轻司机负担超13亿元。",
    ]
    shown = readable.excerpt(lines, [(1.0, ["抽成"]), (1.2, ["合理"]), (1.0, ["平台"])])
    seen = [text for line in shown.lines for text, kind in line if kind != "rest"]
    assert len(seen) == 1 and "降至约9%" in seen[0]
    # 只有截断的那一句写到，照样摆出来。
    assert "11%" in readable.excerpt(lines[:1], [(1.0, ["抽成"])]).text and "11%" in readable.excerpt(lines[:1]).text


def test_nothing_to_show():
    assert readable.excerpt([], SHOP).text == ""
    assert readable.tidy("") == []


def test_runs_of_marks_do_not_stall():
    """一条坏输入不能卡住网页线程：几万个省略号、逗号、句号也得很快排完。"""
    started = time.monotonic()
    for mark in ("…", "，", "。", ". ", "；", "！？"):
        readable.excerpt(readable.tidy("开市客赚钱" + mark * 20000 + "开市客"), SHOP)
    assert time.monotonic() - started < 5


def test_the_rows_the_opening_talks_about_are_pointed_out():
    lines = [
        "（截至12月31日止年度，百万元）", "Net sales〔净销售收入〕：2026年 972；2025年 880",
        "会员费收入：2026年 59；2025年 53", "经营费用：", "Merchandise costs〔销售成本〕：2026年 842；2025年 780",
        "经营利润：2026年 116；2025年 103",
        "所得税：2026年 30；2025年 27",
    ]
    every = readable.units(lines)
    table = readable.filed(readable.show(lines, every[1], every[5]))

    def rows(said, shown=table):
        return [line[0][0].split("：")[0] for line in readable.pointed(shown, said).lines if line[0][1] == "key"]

    assert rows("经营利润约一半来自会员费。") == ["会员费收入", "经营利润"]
    # 没说到的、只有两个字一样的（「经营」「销售」）、收着没摆出来的那一行，都不标；字一个不改。
    assert rows("它在经营上省，销售也省。") == rows("所得税交得少。") == rows("") == []
    assert readable.pointed(table, "会员费").text == table.text
    # 摆出来的行行都说到，标了等于没标。
    two = readable.filed(readable.show(lines, every[2], every[2]))
    assert rows("会员费收入涨了。", two) == []


def test_a_figure_or_a_date_is_not_cut_at_its_comma():
    """12-23 正式网站上「operates 4,611 stores」从「611 stores」起画线，日期画到「October 31」就断。"""
    line = "It operates 4,611 stores in the country because the rent is low there, and it plans more."
    shown = readable.excerpt([line], [(1.0, ["stores"]), (1.0, ["rent"])])
    assert shown.key == "It operates 4,611 stores in the country because the rent is low there"
    line = "Net sales of the stores rose 7% for the months ended October 31, 2026, because more people came."
    shown = readable.excerpt([line], [(1.0, ["sales"]), (1.0, ["stores"])])
    assert "October 31, 2026" in shown.key


def test_rows_of_one_name_say_which_part_of_the_table_they_are_in():
    """「借款」在非流动负债、流动负债里各有一行：只摆这两行，不知道哪一笔是一年里要还的。"""
    first = ["（人民币千元）", "权益总额：2026年 90；2025年 80", "非流动负债：", "借款：2026年 25；2025年 18",
             "租赁负债：2026年 5；2025年 3"]
    page = ["流动负债：", "合同负债：2026年 8；2025年 7", "借款：2026年 9；2025年 4", "负债总额：2026年 47；2025年 32"]

    def laid(lines, *quotes) -> list[str]:
        return readable.filed(readable.quoted(lines, quotes)).text.split("\n")

    table = [*first, *page]
    loans = first[3], page[2]
    assert laid(table, *loans) == [first[0], "非流动负债：", loans[0], "流动负债：", loans[1]]
    # 挨着的两段，表格断在这里：后一段开头写着「（接上表：……，“流动负债”之下）」，只摆小标题。
    carried = [*first, "（接上表：人民币千元，“负债 › 流动负债”之下）", *page[1:]]
    assert laid(carried, *loans) == [first[0], "非流动负债：", loans[0], "流动负债：", loans[1]]
    # 名字不一样的看名字就知道，小标题收着；合计下面的不在那个小标题里。
    assert laid(table, first[3], page[1]) == [first[0], first[3], page[1]]
    summed = ["（人民币千元）", "流动负债：", "借款：2026年 9；2025年 4", "流动负债合计：2026年 17；2025年 11",
              "借款：2026年 25；2025年 18"]
    assert laid(summed, summed[2], summed[4]) == summed[:3] + summed[4:]


def test_an_empty_row_of_the_template_is_not_a_part_of_the_table():
    """A 股的报表照模板空着的「拆出资金：」和小标题一个样。"""
    lines = ["（单位：元）", "分行业：", "白酒：营业收入 90；毛利率 80%", "拆出资金：", "应收保费：", "应收分保账款：",
             "分保准备金：", "分产品：", "白酒：营业收入 88；毛利率 81%"]
    shown = readable.filed(readable.quoted(lines, [lines[2], lines[-1]])).text.split("\n")
    assert shown == [lines[0], lines[1], lines[2], lines[-2], lines[-1]]


def test_a_reason_is_shown_with_the_row_that_says_how_much():
    """挑中的是讲原因的那一句，紧挨着上面的小表写着是多少：从那一行摆起，长一点也带上。"""
    unit, amount = "（in millions）", "Sales and marketing：2026年 $837；2025年 $786；变动 7%"
    reason = ("The increase in sales and marketing expenses was primarily driven by more advertising of the films that "
              "came out in the third quarter, by the opening of four offices in the cities where the number of members "
              "grew the fastest, and by the salaries of the people who were hired to sell advertising to the companies "
              "of those cities, partially offset by lower fees paid to the shops that sell our prepaid cards.")
    asked = [(1.0, ["销售费用", "sales and marketing"])]

    def shown(*page: str) -> list[str]:
        return readable.filed(readable.excerpt(page, asked, near=reason)).text.split("\n")

    assert shown(unit, amount, reason) == [unit, amount, reason]
    # 上面的表说的是别的、中间隔着话的、长得摆不下的，还是从那一句看起。
    assert shown(unit, "Technology and development：2026年 $953；2025年 $853；变动 12%", reason) == [reason]
    assert shown(unit, amount, "Our members watched more films than they did a year ago.", reason)[-1] == reason
    assert amount not in shown(unit, amount, "Our members watched more films than they did a year ago.", reason)
    years = "；".join(f"20{year}年 $1{year}" for year in range(10, 60))
    assert shown(unit, f"{amount}；{years}", reason) == [reason]


def test_found_by_what_a_note_says_it_opens_where_that_is_told():
    """靠一句短句找来的：问的词写在别处，也从原文讲那件事的地方摆起，画线画在那半句上。"""
    lines = [
        "熟客是一门生意里最常被说起的，走在街上，谁都能说出几家自己常去的铺子。",
        *(f"门口第 {n} 家小店去年涨了两次价，每次五块，隔壁的只涨了一次，涨完以后来的人反而少了。" for n in range(9)),
        "三年的消费记录都存在会员卡里，换一家得从头积起。孩子的尺码、家里的地址，也要再说一遍。",
    ]
    asked = [(5.0, ["熟客"]), (4.0, ["舍不得"])]
    by_words = readable.excerpt(lines, asked)
    assert "会员卡" not in by_words.text
    told = readable.told_in(lines, "熟客舍不得走，因为消费记录留在会员卡里，换一家要从头积起。", asked)
    shown = readable.excerpt(lines, told)
    assert "三年的消费记录" in shown.text and "熟客" not in shown.text and "会员卡" in shown.key
    # 一处都对不上的（英文原文没有译文），照旧按问的词挑。
    assert readable.told_in(["Members stay because the records stay."], "熟客舍不得走", asked) == asked


def test_words_in_every_sentence_do_not_say_which_one():
    """短句里的「洗衣店」每句都写着，认不出讲的是哪一句；只有一句写着的才认得出。"""
    lines = [f"洗衣店的第{one}件事是{what}。" for one, what in (
        ("一", "房租"), ("二", "人手"), ("三", "机器折旧，买一台要用八年"), ("四", "水电"))]
    weights = {forms[0]: weight for weight, forms in readable.told_in(lines, "洗衣店的机器要用八年")}
    assert weights["洗衣"] == weights["衣店"] < weights["机器"] == weights["八年"]
    assert abs(sum(weights.values()) - 1) < 1e-9


def test_a_paragraph_with_little_left_is_read_to_its_end():
    """前几句报今天的价，最后一句才说往后还涨不涨：断在它前面，读者看不到答案。"""
    gold = [(1.0, ("金价",)), (0.5, ("涨",))]
    today = (
        "各家金店今天又上调了金价，每克都过了八百元，比昨天涨了十七元。国际上现货黄金也在涨，盘中碰到了历史最高的价位。"
        "上一次一天里涨这么多还是三年前。买的人没有少，柜台前排着队，有人一次买了几十克，说是给孩子结婚用的，"
        "也有人是来把旧首饰卖掉的，两拨人站在一起，店员说从早上开门到现在还没有坐下来过。"
    )
    then = "银行的人预计，往后一年还会接着涨，因为各国的央行都在买。"
    shown = readable.excerpt([today + then, "下面说说别的。" * 30], gold)
    assert shown.text == today + then and len(today) < readable.SHOWN < len(shown.text)
    # 剩下的还长，就先收着。
    assert "预计" not in readable.excerpt([today + "中间还有很多话。" * 20 + then], gold).text


def test_the_line_that_says_who_is_talking_comes_along():
    """「店长在开业那天说：」单独一行，后面才是他说的话：只摆后面的，读者不知道是谁说的。"""
    umbrella = [(1.0, ("伞",)), (1.0, ("车站",))]
    said = "我们把车站的铺面退掉了一大半，租金省下来，伞就能卖得便宜，因为来买伞的人只看哪家离出站口最近。" * 3
    lines = ["去年雨下得少，这家店的生意不好做。" * 6, "租约到期那天，店长王小明这样解释：", said,
             "后来他又开了两家。" * 20]
    assert readable.excerpt(lines, umbrella).text == f"{lines[1]}\n{said}"
    # 前一行说完了的，照旧不带。
    lines[1] = "租约到期那天，店里还有很多伞。"
    assert readable.excerpt(lines, [(1.0, ("车站",))]).text == said


PARTS = [
    "开市客的货架很高，灯没有几盏，纸箱拆开就卖。周末停车要排队，很多人推着两辆车结账。",
    "附近的超市这两年关了几家，剩下的也在改。有的学它卖大包装，有的学它收会员费，学得都不太像。",
    "开市客为什么赚钱？它卖货几乎不加价，利润主要靠会员费，因为价格低，会员才愿意每年续费。",
    "店里的烤鸡十几年没有涨过价，很多人就是为它来的。",
]


def test_the_places_most_like_an_answer_are_guessed_first():
    """给小模型挑的几处：每一句起各一处，写到的词多、和问话用一样的字、话说得长的猜得高。"""
    lines = ["".join(PARTS) * 2, PARTS[3] * 12, "".join(PARTS)]
    places = readable.Places(lines, SHOP, question="开市客为什么赚钱")
    assert len(places.texts) == len(places.likely) > 10
    ranked = [places.texts[at] for at in sorted(places.likely, key=places.likely.get, reverse=True)]
    assert "开市客为什么赚钱" in ranked[0] and "开市客" not in ranked[-1]
    # 问话里的字一个都没给，写没写到搜的词还是看得出来；搜的词一处都没写到，看的是问话里的字。
    plain = readable.Places(lines, SHOP)
    assert "开市客" in plain.texts[max(plain.likely, key=plain.likely.get)]
    other = readable.Places(lines, [(1.0, ("茅台",))], question="会员为什么愿意续费")
    assert "会员才愿意每年续费" in other.texts[max(other.likely, key=other.likely.get)]
    best = max(places.likely, key=places.likely.get)
    shown = places.shown(best)
    assert shown.text == places.texts[best] and "开市客为什么赚钱" in shown.key and _joined(shown) == lines
    assert readable.Places([]).likely == {}


def test_places_that_overlap_what_was_read_wait_for_the_ones_apart():
    """挨着的两处说的差不多：读过一处，和它重着的往后让，隔开的先读。已经摆着的那几句也算读过，自己不再列。"""
    lines = ["".join(PARTS) * 2, PARTS[3] * 12, "".join(PARTS)]
    places = readable.Places(lines, SHOP, question="开市客为什么赚钱")
    first, second = (at for _likely, at in places.hopes("", 2))
    assert first == max(places.likely, key=places.likely.get)
    assert second[0] > first[1] or second[1] < first[0]
    every = list(places.hopes(places.texts[first], 99))
    assert len(every) == len(places.likely) - 1 and first not in [at for _likely, at in every]
    assert [likely for likely, _at in every] == sorted((likely for likely, _at in every), reverse=True)
    assert every[0][1] == second and all(likely <= places.likely[at] for likely, at in every)
    assert list(readable.Places([]).hopes("", 9)) == []
