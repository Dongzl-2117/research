"""像杂志一样排版的财报：垫了底色的方块、压在字底下的大字、并排的几栏短词、横着的柱状图。版面和数字都是编的。"""

from dataclasses import replace

from researchlib.filings.pdf import (
    Block,
    Char,
    Look,
    Page,
    Table,
    _apart,
    _bar_panels,
    _beside_titles,
    _card,
    _cards,
    _drop_maps,
    _explained,
    _in_large_type,
    _in_zones,
    _join_cells,
    _legend,
    _name_and_figure,
    _name_drawn_bar,
    _named_from_above,
    _page_blocks,
    _runs,
    _titles_whole,
    _without_backdrop,
    _word_columns,
    join_chars,
    paragraphs,
    spaced_tables,
    to_lines,
)

BODY = 9.0


def text(words, x, base, em=BODY, *, bold=False, right=None):
    """从 x 起排一截字；给了 right 就靠右排到那里。汉字一个字号宽，数字、字母占半个。"""
    wide = [em * (1.0 if ord(c) > 0x2E80 else 0.5) for c in words]
    x = x if right is None else right - sum(wide)
    out = []
    for c, w in zip(words, wide, strict=True):
        out.append(Char(c, x, x + w, base - 0.9 * em, base + 0.2 * em, base, 1.1 * em, x + w / 2, em, bold))
        x += w
    return out


def page_of(chars, *, fills=(), curves=(), vlines=(), hlines=()):
    return Page(1, 600, 800, chars, list(hlines), list(vlines), list(hlines), list(curves), list(fills))


def words(blocks):
    return [(b.kind, b.text) if b.kind != "t" else (b.kind, b.table.rows) for b in blocks]


def left_over(chars):
    return [join_chars(run.chars) for run in _runs(chars)]


# ---- 垫了底色的方块 ----------------------------------------------------------------------------


def test_a_tinted_box_is_read_on_its_own_name_first_then_each_figure():
    """方块里两栏：名字、放大的数、折成两行的上年同期。一栏读完再读下一栏，不和旁边的正文混。"""
    inside = (text("网上商城", 320, 120, 14, bold=True)
              + text("占整体收入", 320, 145) + text("占线下收入", 440, 145)
              + text("35.7%", 320, 166, 18, bold=True) + text("61.2%", 440, 166, 18, bold=True)
              + text("（2024年：34.8%）", 320, 180) + text("（2024年：", 440, 180) + text("60.4%）", 440, 192))
    beside = text("本集团持续投入网上商城，全年客流保持增长。", 40, 150)
    page = page_of([], fills=[(310, 540, 100, 205)])
    assert left_over(_cards(page, inside + beside, BODY)) == ["本集团持续投入网上商城，全年客流保持增长。"]
    [(*place, blocks)] = page.cards
    assert place == [310, 540, 100, 205]
    assert words(blocks) == [("h", "网上商城"), ("p", "占整体收入 35.7%（2024年：34.8%）"),
                             ("p", "占线下收入 61.2%（2024年：60.4%）")]


def test_a_tinted_row_of_a_table_is_not_a_box():
    """表头垫了底色，底下就是几列数；行名垫了底色，旁边同一行上写着数：都留在表里。"""
    names = text("项目", 60, 118) + text("2025年", 0, 118, right=300) + text("2024年", 0, 118, right=400)
    rows = [c for k, name in enumerate(("收入", "成本", "毛利")) for c in (
        text(name, 60, 150 + 20 * k) + text(f"{8 - k},120", 0, 150 + 20 * k, right=300)
        + text(f"{7 - k},410", 0, 150 + 20 * k, right=400))]
    page = page_of([], fills=[(50, 410, 100, 128), (50, 200, 130, 195)])
    assert len(_cards(page, names + rows, BODY)) == len(names + rows) and page.cards == []


def test_boxes_nobody_can_see_are_not_boxes():
    """表里一格一格填白的：行名留在表里，不拎出来。"""
    names = text("以公允价值计量且变动", 60, 118) + text("计入损益的金融资产", 60, 130)
    page = page_of([], fills=[(50, 200, 104, 136)])
    page.unseen = [(50, 200, 104, 136)]
    assert left_over(_cards(page, names, BODY)) == ["以公允价值计量且变动", "计入损益的金融资产"] and page.cards == []


def test_the_shaded_rows_of_a_glossary_stay_beside_their_names():
    """「甲公司 | 指 | 一家……」隔行垫了底色，只垫在解释那一栏：解释不能跑到名字前头去。"""
    rows = [("甲公司", "某某科技有限公司，一家在某地注册的公司"), ("交易所", "某某证券交易所"),
            ("章程", "本公司的章程"), ("主管部门", "某某监督管理委员会")]
    chars = [c for k, (name, meaning) in enumerate(rows) for c in text(name, 60, 120 + 40 * k)
             + text("指", 180, 120 + 40 * k) + text(meaning, 240, 120 + 40 * k)]
    page = page_of([], fills=[(235, 560, 105 + 40 * k, 135 + 40 * k) for k in range(4)])
    assert len(_cards(page, chars, BODY)) == len(chars) and page.cards == []


def test_the_corner_of_a_table_head_is_not_a_box():
    """「项目」占表头两行，右边的「2026年1-6月」占一行：同一条底色。"""
    chars = text("项目", 60, 125) + text("上半年", 300, 114) + text("金额", 280, 132) + text("占比", 380, 132)
    page = page_of([], fills=[(50, 250, 100, 140), (250, 450, 100, 120),
                              (250, 350, 120, 140), (350, 450, 120, 140)])
    assert len(_cards(page, chars, BODY)) == len(chars) and page.cards == []


def test_two_column_names_filled_side_by_side_over_two_rows_stay_in_the_table():
    """列名一格一格垫着底色，左右、上下都紧挨着：「以公允价值计量 / 计入其他收益」不是方块。"""
    chars = (text("以公允价值计量", 260, 115) + text("计入其他收益", 260, 127) + text("以公允价值计量", 380, 115)
             + text("计入当期损益", 380, 127) + text("摊余成本", 160, 115)
             + text("现金", 160, 150) + text("债券", 260, 150) + text("股票", 380, 150))
    page = page_of([], fills=[(150, 250, 104, 134), (250, 370, 104, 134), (370, 490, 104, 134),
                              (150, 250, 134, 160), (250, 370, 134, 160), (370, 490, 134, 160)])
    assert len(_cards(page, chars, BODY)) == len(chars) and page.cards == []


def test_the_shaded_names_down_the_side_of_a_table_stay_in_it():
    names = ("资产", "股票投资", "指定计入损益的负债", "合计")
    chars = [c for k, name in enumerate(names)
             for c in text(name, 60, 120 + 30 * k) + text("第三层次", 300, 120 + 30 * k)]
    page = page_of([], fills=[(50, 170, 104 + 30 * k, 132 + 30 * k) for k in range(4)])
    assert len(_cards(page, chars, BODY)) == len(chars) and page.cards == []


def test_a_year_a_name_and_what_happened_are_read_row_by_row():
    """大事记：左边年份，中间橙底的名字，右边灰底的一段话。一行一条，不是先念完话再念年份。

    话只有一行的，底色矮一些。"""
    rows = [("1988", "公司成立", "公司成立，做的是全国的生意。"),
            ("1992", "改了名字", "改了名字，做的是全国的生意。"),
            ("1994", "引进外资", "引进了两家外资股东，是国内头一家，", "后来又添了一家。"),
            ("2004", "H股上市", "在香港整体上市，成为当年最大的一宗", "首次公开招股。"),
            ("2011", "控股某行", "成为某某银行的控股股东，两家合并后", "一起做零售。")]
    chars, fills = [], []
    for k, (year, name, *told) in enumerate(rows):
        base, low = 120 + 50 * k, 6 * (len(told) == 1)
        chars += text(year, 50, base + 8 - low, 14) + text(name, 130, base + 6 - low)
        chars += [c for i, line in enumerate(told) for c in text(line, 250, base + 13 * i)]
        fills += [(120, 220, base - 5 - low, base + 16 - low), (240, 560, base - 14, base + 20 - 2 * low)]
    page = page_of([], fills=fills)
    assert _cards(page, chars, BODY) == []
    assert [words(card[4]) for card in page.cards] == [
        [("p", "  ".join([year, name, "".join(told)]))] for year, name, *told in rows]


def test_a_strength_printed_in_a_box_keeps_the_paragraph_beside_it():
    """「历史悠久」「实力雄厚」一格一格竖着排，右边各写一段：名字当小标题，后面跟着它那一段。"""
    told = ["公司的前身成立得很早，后来几次改制重组，先后在两地上市，网点开",
            "到了县里；一直是这一行里最早探索的，牌子经过长期建设越来越响。"]
    chars, fills = [], []
    for k, name in enumerate(("历史悠久", "实力雄厚", "体验优质")):
        base = 120 + 80 * k
        chars += text(name, 60, base + 10, 14, bold=True) + text(told[0], 160, base) + text(told[1], 160, base + 17)
        fills.append((50, 140, base - 20, base + 50))
    page = page_of([], fills=fills)
    assert _cards(page, chars, BODY) == []
    assert [words(card[4]) for card in page.cards] == [
        [("h", name), ("p", "".join(told))] for name in ("历史悠久", "实力雄厚", "体验优质")]


def test_two_columns_of_boxes_that_do_not_line_up_are_left_alone():
    """两栏奖项，各排各的：左边这一块旁边碰巧写着右边那一块的字，不是一行。"""
    chars, fills = [], []
    for k in range(3):
        chars += text("某某评选最佳投资银行，连续两年都得了这个奖", 60, 120 + 90 * k)
        chars += text("另一家评选最佳承销商，一共评出来了十家公司", 320, 150 + 90 * k)
        fills += [(50, 290, 100 + 90 * k, 160 + 90 * k), (310, 550, 130 + 90 * k, 185 + 90 * k)]
    page = page_of([], fills=fills)
    _cards(page, chars, BODY)
    assert sorted(b.text for card in page.cards for b in card[4]) == (
        ["另一家评选最佳承销商，一共评出来了十家公司"] * 3 + ["某某评选最佳投资银行，连续两年都得了这个奖"] * 3)


def test_two_boxes_side_by_side_each_keep_their_own_name_and_text():
    """「时效快递」「经济快递」左右各一块，上下三排：一块里自己就有名字有话，不把左右两块念成一行。"""
    chars, fills, names = [], [], []
    for k in range(3):
        for x, name in ((60, f"某某快递{'甲乙丙'[k]}"), (330, f"某某仓配{'甲乙丙'[k]}")):
            chars += text(name, x, 120 + 90 * k, 12, bold=True)
            chars += text("● 提供全国各地当天就能送到的", x, 140 + 90 * k) + text("● 按重量收费", x, 153 + 90 * k)
            fills.append((x - 10, x + 230, 100 + 90 * k, 160 + 90 * k))
            names.append(name)
    page = page_of([], fills=fills)
    assert _cards(page, chars, BODY) == []
    assert sorted(b.text for card in page.cards for b in card[4] if b.kind == "h") == sorted(names)


def test_a_tinted_row_here_and_there_stays_in_its_table():
    """隔行垫底色的表里只有折成两行的几格够高：中间还隔着别的行，不把这几行从表里拎出来。"""
    chars, fills = [], []
    for k in range(6):
        base = 120 + 40 * k
        chars += text(f"第{'一二三四五六'[k]}分行", 60, base) + text("某某市某某区某某路上的某某广场，甲座", 160, base)
        chars += text("49", 380, base) + text("1,536", 450, base)
        if k % 2 == 0:
            chars += text("裙楼的一楼到三楼", 160, base + 12)
            fills.append((440, 550, base - 14, base + 18))
    page = page_of([], fills=fills)
    _cards(page, chars, BODY)
    assert page.cards == []


def test_tinted_rows_with_two_figures_each_are_a_table():
    chars, fills = [], []
    for k in range(4):
        base = 120 + 40 * k
        chars += text("按公平值计入其他全面收入的金融资产，扣除税", 60, base - 4) + text("项以后的收益", 60, base + 6)
        chars += text("（见附注）", 60, base + 16)
        chars += text("1,234", 0, base, right=400) + text("5,678", 0, base, right=500)
        fills.append((340, 410, base - 16, base + 20))
    page = page_of([], fills=fills)
    _cards(page, chars, BODY)
    assert page.cards == []


def test_a_term_printed_outside_the_tint_is_not_a_title():
    """名词解释：「“某某国际” | 指 | 一家……」，底色只垫在解释上。一条一段，名字不当标题。"""
    told = ["某某国际控股有限公司，原名某某香港有限公司，一家很早以前在香港",
            "注册成立的公司，后来改了名字，为本公司的全资子公司，做跨境的买卖"]
    chars, fills = [], []
    for k in range(3):
        base = 120 + 40 * k
        chars += text(f"“某某{'甲乙丙'[k]}”", 50, base) + text("指", 150, base)
        chars += text(told[0], 200, base) + text(told[1], 200, base + 14)
        fills.append((190, 550, base - 12, base + 26))
    page = page_of([], fills=fills)
    assert _cards(page, chars, BODY) == []
    assert [words(card[4]) for card in page.cards] == [
        [("p", f"“某某{name}”  指  {''.join(told)}")] for name in "甲乙丙"]


def test_three_tinted_steps_in_a_drawing_are_boxes():
    """流程图里上下三格「一道线部门」「二道线部门」，旁边没有写着字的格子：是方块，不是表里的行名。"""
    names = ("一道线部门", "二道线部门", "内部审计部门", "治理层")
    chars = [c for k, name in enumerate(names) for c in text(name, 60, 120 + 30 * k)] + text("法律风险", 420, 186)
    page = page_of([], fills=[(50, 170, 104 + 30 * k, 132 + 30 * k) for k in range(4)])
    assert left_over(_cards(page, chars, BODY)) == ["法律风险"]
    assert sorted(b.text for card in page.cards for b in card[4]) == sorted(names)


def test_points_in_a_box_are_one_paragraph_each():
    """方块里一点一点写的：「● 提供……」「● 全城……」各是一段，折了行的那一点接上。"""
    inside = (text("同城配送", 140, 130, 11, bold=True)
              + text("●", 70, 150) + text("提供城市内点到点的配送服务，商家", 85, 150) + text("和个人都能用", 85, 162)
              + text("● 全城平均一小时送达", 70, 175))
    page = page_of([], fills=[(60, 540, 110, 190)])
    assert _cards(page, inside, BODY) == []
    assert words(page.cards[0][4]) == [
        ("h", "同城配送"), ("p", "● 提供城市内点到点的配送服务，商家和个人都能用"), ("p", "● 全城平均一小时送达")]


def test_the_name_of_a_box_is_not_run_into_the_line_right_under_it():
    """「科技贷款」比底下的字大一号，居中、挨得很紧：它是名字，后面是这一块的话。"""
    inside = (text("科技贷款", 380, 120, 11) + text("科技贷款余额", 375, 133)
              + text("5.25万亿元，", 372, 147, 11, bold=True) + text("增幅18.9%", 380, 161, 11, bold=True))
    found = words(_card(1, _runs(inside), BODY))
    assert found[0] == ("h", "科技贷款") and "".join(text for _, text in found[1:]).startswith("科技贷款余额")


def test_a_currency_printed_as_large_as_its_figure_is_part_of_it():
    """「人民币」「约11.1亿元」折成两行，都印得很大：一句话，不是列名。"""
    inside = (text("研发投入", 320, 120, 14, bold=True) + text("占整体收入", 460, 145)
              + text("人民币", 320, 150, 18, bold=True) + text("约3.2亿元", 320, 172, 18, bold=True)
              + text("2.5%", 460, 166, 18, bold=True)
              + text("（2024年：", 320, 186) + text("人民币约2.9亿元）", 320, 198))
    page = page_of([], fills=[(310, 540, 100, 205)])
    assert _cards(page, inside, BODY) == []
    assert words(page.cards[0][4]) == [
        ("h", "研发投入"), ("p", "人民币约3.2亿元（2024年：人民币约2.9亿元）"), ("p", "占整体收入 2.5%")]


def test_a_box_whose_rows_line_up_is_a_table():
    inside = (text("供应链", 320, 120, 14, bold=True) + text("甲牌", 420, 145) + text("乙牌", 500, 145)
              + text("自产鞋类", 320, 175) + text("21.3%", 420, 175) + text("11.1%", 500, 175)
              + text("自产服装", 320, 215) + text("7.0%", 420, 215) + text("2.6%", 500, 215))
    assert words(_card(1, _runs(inside), BODY)) == [
        ("h", "供应链"),
        ("t", [["", "甲牌", "乙牌"], ["自产鞋类", "21.3%", "11.1%"], ["自产服装", "7.0%", "2.6%"]])]


def test_a_box_goes_back_to_its_place_under_the_text_above_it():
    lines = to_lines(text("市场回顾", 40, 60, 18, bold=True)
                     + text("本集团持续投入网上商城，全年客流保持增长。", 40, 90)
                     + text("明年会继续开新店，投入也会增加不少。", 40, 300), 1)
    page = page_of([])
    page.cards = [(40, 270, 100, 205, [Block("h", 1, "网上商城", 5, look=Look(0, False, False, 0, False)),
                                       Block("p", 1, "占整体收入 35.7%")])]
    got = [b.text for b in _page_blocks(page, [], lines, BODY, 2.1, True)]
    assert got.index("市场回顾") < got.index("网上商城") < got.index("占整体收入 35.7%")
    # 方块有自己的名字：同一节的正文先写完，不归到它名下
    assert got.index("明年会继续开新店，投入也会增加不少。") < got.index("网上商城")


# ---- 垫在底下的大字 ----------------------------------------------------------------------------


def test_a_box_may_be_named_by_a_piece_that_is_not_the_highest():
    """名字和它的话印在左下角，右上角先有放大的「约500家」：名字还是这一块的名字，写在最前面。"""
    inside = (text("约500家", 440, 120, 18) + text("海外单品牌店", 440, 136)
              + text("全球化", 320, 160, 14, bold=True) + text("推进全球布局", 320, 178))
    assert words(_card(1, _runs(inside), BODY)) == [
        ("h", "全球化"), ("p", "推进全球布局"), ("p", "约500家 海外单品牌店")]


def test_a_mark_printed_large_goes_back_into_its_line():
    """「某某评级」右边隔着一段印着大号的「A3」，和它在一行上：读成「某某评级 A3」，不落到三行话后面去。"""
    inside = (text("评级表现", 100, 95, 14, bold=True) + text("自2024年起", 100, 125) + text("某某评级", 100, 150, 18)
              + text("A3", 240, 148.6, 21) + text("展望：稳定", 100, 168)
              + text("乙评级", 400, 125) + text("入选指数", 400, 139))
    assert [b.text for b in _card(1, _runs(inside), BODY)] == [
        "评级表现", "自2024年起 某某评级 A3 展望：稳定", "乙评级 入选指数"]


def test_marks_side_by_side_are_read_one_after_the_other():
    """「A 气候变化 | B 水安全 | B 森林」一样高地并排，底下的话比它们靠左：三格挨着读完，再读底下的。"""
    inside = (text("丙评级", 340, 100, 12, bold=True)
              + text("A", 430, 140, 20) + text("气候变化", 417, 169) + text("B", 485, 140, 20)
              + text("水安全", 476.5, 169) + text("B", 538, 140, 20) + text("森林", 534, 169)
              + text("自2025年起连升两级", 350, 195))
    assert [b.text for b in _card(1, _runs(inside), BODY)] == [
        "丙评级", "A 气候变化", "B 水安全", "B 森林", "自2025年起连升两级"]


def test_an_english_name_in_a_box_keeps_its_space():
    """排得紧、字母压着字母的「FILA KIDS」，空格是原件上真有的一个字：读页的时候记在后一个字母上。"""
    tight = [replace(c, x0=c.x0 - 1.2, x1=c.x1 + 1.2) for c in text("AMER SPORTS", 320, 120)]
    at = next(k for k, c in enumerate(tight) if c.c == " ")
    tight[at + 1] = replace(tight[at + 1], spaced=True)
    assert [b.text for b in _card(1, _runs(tight), BODY)] == ["AMER SPORTS"]


def test_the_number_of_a_point_stands_apart_from_its_words():
    """大号的「1」紧挨着小字「以消费者为导向」，是编号；「3大方向」「12.9个百分点」是数，不隔开。"""
    def beside(number, rest):
        big = text(number, 100, 120, 30)
        return join_chars(big + text(rest, big[-1].x1 + 2, 120))

    assert [beside(*pair) for pair in (("1", "以消费者为导向"), ("3", "大方向"), ("12.9", "个百分点"))] == [
        "1 以消费者为导向", "3大方向", "12.9个百分点"]


def _placed(kind, words, x0, x1, top, base, em=BODY):
    return Block(kind, 1, words, 3 if kind == "h" else 0, top=top, base=base, span=(x0, x1),
                 look=Look(em, kind == "h", False, 0, False))


def test_each_heading_on_the_left_is_read_with_what_stands_beside_it():
    """左边一栏三条大号的小标题，右边一栏是它们各自讲的话，从同一高度写起：一条一条读。"""
    names = [_placed("h", f"第{n}条战略", 40, 160, top, top, 16)
             for n, top in (("一", 100), ("二", 200), ("三", 300))]
    under = _placed("p", "一句引子。", 40, 180, 220, 232)
    beside = [_placed("p", f"讲第{n}条的话。", 220, 560, top, top + 30)
              for n, top in (("一", 98), ("一", 145), ("二", 199), ("三", 302))]
    found = _beside_titles([*names[:2], under, names[2], *beside], BODY)
    assert [b.text for b in found] == ["第一条战略", "讲第一条的话。", "讲第一条的话。", "第二条战略", "一句引子。",
                                       "讲第二条的话。", "第三条战略", "讲第三条的话。"]
    # 右边是另外一栏正文，和左边的小标题不在一个高度起头：还是读完左边读右边
    other = [_placed("p", "另一栏的话。", 220, 560, top, top + 30) for top in (98, 150, 250, 350)]
    page = [*names, *other]
    assert _beside_titles(page, BODY) == page


def _holdings(*names):
    table = Table([["2025年", *names], ["持股比例", "52.1%", "0.3%", "42.9%"]], 100, 120, 1, 1,
                  edges=[200, 300, 400], x0=40, x1=400)
    return Block("t", 1, table=table, base=120, span=(40, 400))


def test_a_shareholder_printed_higher_than_the_others_names_its_column():
    """一排股东里有一个印得高一些，持股比例还和别家排在一行：那一列空着的名字，就是它。"""
    above = [_placed("p", "公众股东", 60, 96, 84, 84), _placed("p", "示例控股", 362, 398, 90, 90)]
    found = _named_from_above([*above, _holdings("王氏信托", "李氏信托", "")])
    assert [b.text for b in found[:-1]] == ["公众股东"]
    assert found[-1].table.rows[0] == ["2025年", "王氏信托", "李氏信托", "示例控股"]
    # 名字都在的、上面那几个字对不上空着的那一列的，不动
    assert len(_named_from_above([*above, _holdings("王氏信托", "李氏信托", "示例控股")])) == 3
    assert len(_named_from_above([above[0], _holdings("王氏信托", "李氏信托", "")])) == 2


def _on_a_chart_page(found, *drawn):
    page = page_of(found)
    page.drawn += drawn
    blocks = _page_blocks(page, [], to_lines(found, 1), BODY, 2.1, True)
    return [b.text for b in blocks], page.drawn


def test_a_code_under_the_name_of_its_market_is_not_a_mark_on_a_chart():
    """「某某交易所」底下另起一行、顶着同一条左边的「2020」是代号；居中对着柱子的才是图上的数。"""
    beside = text("本公司的股份在两家交易所上市，代号写在左边，投资者可以登录公司网站查阅公告。", 220, 60)
    kept, drawn = _on_a_chart_page(beside + text("某某交易所", 40, 100) + text("2020", 40, 114))
    assert "2020" in kept and not drawn
    kept, drawn = _on_a_chart_page(beside + text("某某交易所", 40, 100) + text("2020", 54, 114))
    assert "2020" not in kept and drawn == ["2020"]


def test_the_legend_and_the_unit_of_a_chart_go_with_it():
    """图上的数没收，剩下的图例、「人民币亿元」和衬在底下的大字母也不留。没有图的页上，小字照留。"""
    told = text("本集团持续优化营运资金的管理，存货周转保持在健康的水平，现金流充裕。", 40, 60)
    left = (text("应收账款", 40, 100, 7) + text("应付账款", 100, 100, 7) + text("存货", 160, 100, 7)
            + text("人民币亿元", 300, 130) + text("F", 400, 300, 60))
    kept, drawn = _on_a_chart_page(told + left, "10", "20", "30", "40")
    assert kept == [join_chars(told)]
    assert {"人民币亿元", "F"} <= set(drawn) and any("存货" in piece for piece in drawn)
    kept, _ = _on_a_chart_page(told + left)
    assert any("存货" in piece for piece in kept) and "人民币亿元" in kept


def test_a_name_over_its_figure_inside_an_empty_table_is_kept():
    """两行的小「表」只有一个名字、一个数，名字前面空着几格：是股权图上的一家，不是没有名字的数。"""
    def small(rows):
        table = Table(rows, 100, 114, 1, 1, edges=[100, 200, 300], x0=40, x1=300)
        page = page_of([])
        return _name_and_figure(Block("t", page.number, table=table))

    assert small([["", "", "某某投资"], ["", "", "0.34%*"]]) == "某某投资 0.34%*"
    assert small([["持股"], ["42.9%"]]) == "持股 42.9%"
    assert small([["", "某某投资"], ["0.34%", ""]]) == ""  # 名字没压在数上面


def test_letters_printed_behind_the_text_are_not_titles():
    front = text("甲牌门店", 60, 200, 11) + text("7,000间", 60, 222, 18, bold=True)
    page = page_of([])
    left = _without_backdrop(page, text("甲牌", 50, 215, 60) + text("乙牌", 350, 500, 60) + front, BODY)
    assert left_over(left) == ["甲牌门店", "7,000间"] and page.drawn == ["甲牌", "乙牌"]


def test_a_chapter_name_folded_over_two_lines_on_a_photo_stays():
    """「管理层 / 讨论与分析」分两行印在照片上：是一处，不是散着的花纹。"""
    page = page_of([])
    chars = text("管理层", 60, 150, 44) + text("讨论与分析", 60, 205, 44) + text("业务综述", 60, 400, 12, bold=True)
    assert left_over(_without_backdrop(page, chars, BODY)) == ["管理层", "讨论与分析", "业务综述"] and page.drawn == []


def test_a_figure_enlarged_across_the_page_is_text():
    page = page_of([])
    chars = text("3,082亿元", 50, 215, 48) + text("乙牌", 350, 500, 60) + text("全年收入", 60, 180, 11)
    assert "3,082亿元" in left_over(_without_backdrop(page, chars, BODY))


def test_the_word_mission_goes_back_in_front_of_the_sentence_printed_on_it():
    """「使命」一百多号的字垫在那句话底下：写回那句话前面，那句话折成的两行接上，也不当标题。"""
    page = page_of([])
    chars = _without_backdrop(page, (
        text("使命", 260, 110, 120) + text("把好产品", 60, 120, 38) + text("的快乐带给每个人", 60, 166, 38)
        + text("愿景", 20, 310, 120) + text("家家都有一件", 60, 330, 38)), BODY)
    assert page.labels == [("使命", 110, 120), ("愿景", 310, 120)] and page.drawn == []
    assert words(_page_blocks(page, [], to_lines(chars, 1), BODY, 2.1, True)) == [
        ("p", "使命 把好产品的快乐带给每个人"), ("p", "愿景 家家都有一件")]


# ---- 并排的短词 --------------------------------------------------------------------------------


def test_columns_of_short_words_are_read_column_by_column():
    rows = [("3大方向", "6大领域"), ("降低成本", "营销"), ("带动增长", "设计"), ("改善体验", "零售")]
    chars = [c for k, (a, b) in enumerate(rows) for c in text(a, 60, 300 + 16 * k) + text(b, 220, 300 + 16 * k)]
    page = page_of([])
    assert _word_columns(page, chars) == []
    assert [b.text for card in page.cards for b in card[4]] == [
        "3大方向 降低成本 带动增长 改善体验", "6大领域 营销 设计 零售"]
    ruled = page_of([], hlines=[(306, 50, 320)])  # 栏名底下画着一条线，带着个数的照样是几栏
    assert _word_columns(ruled, chars) == []


def grid_of(rows, starts, em=BODY, *, bold=()):
    """几行字，每行几截，各从 starts 起；bold 里的那几行印粗。"""
    return [c for k, row in enumerate(rows) for words, x in zip(row, starts, strict=True)
            for c in text(words, x, 300 + 16 * k, em, bold=k in bold)]


def test_names_over_offices_are_read_person_by_person():
    page = page_of([])
    signed = grid_of([("王小明", "李四"), ("董事会主席", "行长兼首席执行官")], (60, 260))
    assert _word_columns(page, signed) == []
    assert [b.text for card in page.cards for b in card[4]] == ["王小明 董事会主席", "李四 行长兼首席执行官"]


def test_rows_of_names_and_values_are_not_read_down_the_columns():
    """左边一条一条的名字，右边各自的值：归成一栏就对不上谁是谁了。"""
    for rows in ([("A股", "上海证券交易所"), ("H股", "香港联合交易所")],
                 [("甲股份有限公司", "联营企业"), ("乙投资控股集团", "合营企业")],
                 [("王小明先生", "√"), ("李四先生", "√")]):
        page, chars = page_of([]), grid_of(rows, (60, 260))
        assert len(_word_columns(page, chars)) == len(chars) and page.cards == []


def test_a_header_with_a_rule_under_all_its_columns_belongs_to_a_table():
    """「姓名 | 单位 | 职务」印粗了，底下一条线横过三栏：是名单的表头，一行一行读。"""
    chars = grid_of([("姓名", "其他单位名称", "担任的职务"), ("王小明", "某某科技公司", "董事长"),
                     ("李四", "某某投资公司", "董事")], (60, 180, 360), bold=(0,))
    page = page_of([], hlines=[(305, 50, 460)])
    assert len(_word_columns(page, chars)) == len(chars) and page.cards == []
    page = page_of([])
    assert _word_columns(page, chars) == []


def test_half_years_and_quarters_are_column_names_not_numbered_points():
    chars = [c for k, name in enumerate(("1HFY", "2HFY")) for c in text(name, 200 + 120 * k, 100)
             + text("同比变化", 200 + 120 * k, 114)]
    page = page_of([])
    assert len(_word_columns(page, chars)) == len(chars) and page.cards == []
    points = [c for k, name in enumerate(("1单聚焦", "2多品牌")) for c in text(name, 200 + 120 * k, 100)]
    assert _word_columns(page_of([]), points) == []


def test_a_head_written_in_two_languages_belongs_to_the_figures_far_below_it():
    """列名英文两行、中文两行、单位一行，再底下才是数。"""
    heads = [("Assets at", "Assets at"), ("fixed cost", "fair value"), ("按成本计", "按市价计"), ("百万元", "百万元")]
    chars = [c for n, row in enumerate(heads) for k, name in enumerate(row)
             for c in text(name, 260 + 120 * k + 7 * (n > 1), 100 + 14 * n + 14 * (n > 1), bold=True)]
    chars += [c for n, name in enumerate(("贷款", "债券", "合计")) for c in text(name, 60, 190 + 16 * n)
              + text("1,234", 0, 190 + 16 * n, right=330) + text("567", 0, 190 + 16 * n, right=450)]
    page = page_of([])
    assert len(_word_columns(page, chars)) == len(chars) and page.cards == []


def test_the_group_names_over_a_table_stay_with_the_table():
    """「总计」底下「账面值 | 拨备」：组名垫不垫底色，都是这张表的列名。"""
    names = grid_of([("未发生减值的", "已发生减值的"), ("整个存续期预期", "整个存续期预期")], (180, 330), bold=(0,))
    under = [c for words, x in (("信用损失", 185), ("信用损失", 335), ("合计", 470), ("本期", 520))
             for c in text(words, x, 332)]
    page = page_of([])
    assert len(_word_columns(page, names + under)) == len(names + under) and page.cards == []
    groups = text("十二个月", 200, 110) + text("整个存续期", 320, 110)
    columns = [c for k in range(4) for c in text("账面值拨备"[3 * (k % 2):][:3], 190 + 60 * k, 140)]
    page = page_of([], fills=[(180, 300, 90, 125), (305, 425, 90, 125)])
    assert len(_cards(page, groups + columns, BODY)) == len(groups + columns) and page.cards == []


def test_cells_with_a_white_ground_are_a_table():
    rows = [("重要的应收账款", "单项金额大于一千万元"), ("重要的预付款项", "账龄超过一年"),
            ("重要的债权投资", "单项金额大于一亿元")]
    chars = [c for k, (a, b) in enumerate(rows) for c in text(a, 60, 300 + 50 * k) + text(b, 320, 300 + 50 * k)]
    page = page_of([], fills=[(x, x + 200, 285 + 50 * k, 312 + 50 * k) for k in range(3) for x in (50, 260)])
    assert len(_cards(page, chars, BODY)) == len(chars) and page.cards == []


def test_a_list_of_contacts_in_two_columns_stays_as_lines():
    rows = [("公司秘书", "王小明"), ("股份登记处", "简单登记有限公司"), ("电话：", "1234 5678")]
    chars = [c for k, (a, b) in enumerate(rows) for c in text(a, 60, 300 + 16 * k) + text(b, 220, 300 + 16 * k)]
    page = page_of([])
    assert len(_word_columns(page, chars)) == len(chars) and page.cards == []


def test_two_unrelated_columns_under_one_title_are_read_one_after_the_other():
    """左边一列资料、右边几张小表，行线对不上：左边读完再读右边。"""
    title = text("投资者讯息", 40, 60, 20, bold=True)
    left = [c for k in range(12) for c in text(f"资料{'甲乙丙丁戊己庚辛壬癸子丑'[k]}项", 40, 100 + 40 * k)]
    right = [c for k in range(12) for c in text(f"日程{'甲乙丙丁戊己庚辛壬癸子丑'[k]}项", 340, 115 + 40 * k)]
    parts = _apart(page_of([]), title + left + right)
    assert [left_over(part)[0] for part in parts] == ["投资者讯息", "资料甲项", "日程甲项"]


def test_a_glossary_in_narrow_columns_is_read_column_by_column():
    """词汇表排成窄窄的三栏，粗体的词底下一两行解释；几栏的行线对着同一套格子，横着读就串了。"""
    chars = []
    for n in range(3):
        for k in range(6):
            chars += text(f"词条{n}{'甲乙丙丁戊己'[k]}", 40 + 180 * n, 100 + 45 * k, bold=True)
            chars += text(f"这一条的解释{n}", 40 + 180 * n, 115 + 45 * k)
    lines = _in_zones(page_of([]), chars, [], True)
    assert [line.text for line in lines] == [
        said for n in range(3) for k in "甲乙丙丁戊己" for said in (f"词条{n}{k}", f"这一条的解释{n}")]
    plain = [replace(c, bold=False) for c in chars]  # 没有粗体的词，看不出是词汇表
    assert len(_in_zones(page_of([]), plain, [], True)) == 12


def test_notes_with_bold_heads_and_figures_are_not_a_glossary():
    """附注页两栏：粗体的标题底下是一行行的数，行线对着同一套格子。照词汇表一栏一栏拆，两栏的标题会接在一起。"""
    chars = []
    for n in range(2):
        for k in range(6):
            chars += text(f"{n * 6 + k + 1}. 某项附注{'甲乙丙丁戊己'[k]}", 40 + 270 * n, 100 + 60 * k, bold=True)
            for m, name in enumerate(("年初余额", "年末余额")):
                chars += text(name, 40 + 270 * n, 116 + 60 * k + 14 * m)
                chars += text(f"{k + 3},12{m}", 0, 116 + 60 * k + 14 * m, right=200 + 270 * n)
                chars += text(f"{k + 1},34{m}", 0, 116 + 60 * k + 14 * m, right=260 + 270 * n)
    assert _explained(_runs(chars)) == 0 and len(_apart(page_of([]), chars, glossary=True)) == 1
    signs = [c for k in range(8) for c in text("（一）", 40, 100 + 30 * k, bold=True) + text("12.3", 40, 112 + 30 * k)]
    assert _explained(_runs(signs)) == 0  # 底下不是话的，也不是一条解释


# ---- 图 --------------------------------------------------------------------------------------


def test_a_table_whose_names_sit_a_little_higher_than_its_figures_is_not_cut_in_two():
    """行名一个字体、数一个字体，高低差了两三点，行行差得一样多。左边是名词、右边是它的解释的也是。"""
    title = text("固定资产变动", 40, 80, 14, bold=True)
    names, figures = ("年初余额", "本年增加", "本年减少", "汇率变动", "年末余额"), []
    left = [c for k in range(20) for c in text(names[k % 5], 40, 120 + 20 * k)]
    for k in range(20):
        for n in range(4):
            figures += text(f"{(k + 3) * (n + 2)},120", 0, 122.4 + 20 * k, right=260 + 80 * n)
    columns = [c for n, name in enumerate(("房屋", "设备", "其他", "合计")) for c in text(name, 220 + 80 * n, 100)]
    assert len(_apart(page_of([]), title + columns + left + figures)) == 1
    meanings = [c for k in range(20) for x, word in ((160, "指"), (200, "一种把信号送进家里的网络"))
                for c in text(word, x, 122 + 20 * k)]
    assert len(_apart(page_of([]), title + left + meanings)) == 1


def test_the_name_of_a_small_table_stays_when_only_its_header_was_taken_for_a_chart():
    """「信用评级」底下「标普 A A A」：上面「2025 2024 2023」当成刻度拿掉了，名字还要留。图上的字多的才是图的名字。"""
    lines = to_lines(text("全年的情况见下面几张表，和上一年大致一样，没有大的变化。", 40, 60, 12)
                     + text("信用评级", 40, 120, 9, bold=True) + text("甲级", 40, 150, 12), 1)
    for drawn, kept in ((["2025  2024  2023"], True), (["%", "30", "24.6", "23.4", "2024"], False)):
        page = page_of([])
        page.drawn = list(drawn)
        found = [b for b in _page_blocks(page, [], lines, 12, 2.1, True) if "".join(b.text.split()) == "信用评级"]
        assert bool(found) is kept


def test_the_bar_whose_figure_is_drawn_gets_a_line_saying_so():
    """横着的柱状图，今年那一根的数是画上去的：不写明的话，看着像最近一年是去年。"""
    def bars():
        return Table([["2025", "8,120"], ["2024", "7,410"], ["2023", "6,905"], ["2022", "6,020"]], 200, 260, 1,
                     x0=60, x1=200)

    table = bars()
    _name_drawn_bar(table, page_of([], curves=[(62 + k % 4, 178 + k % 5) for k in range(12)]))
    assert table.rows[0] == ["2026", "〔画在图上，见原件〕"] and len(table.rows) == 5
    table = bars()
    _name_drawn_bar(table, page_of([]))
    assert table.rows[0] == ["2025", "8,120"]


def test_a_page_that_is_all_picture_keeps_what_is_printed_large():
    """整页是图：印得大的几句留下，挨着的一处一格；这一页的名字在最前面。图上的小字、小数不留，
    页眉「管理层讨论与分析 | 业务表现」也不留。"""
    large = (text("管理层讨论与分析", 40, 30, 12) + text("业务表现", 150, 30, 12) + text("业务表现", 40, 82, 24)
             + text("我们的门店遍布全球", 60, 200, 14) + text("约13,000家", 60, 220, 18)
             + text("线下单品牌店", 320, 300, 14) + text("持续增加", 320, 318, 14))
    small = (text("甲城", 300, 420, 7) + text("1,240", 300, 430, 7)
             + text("乙城", 400, 500, 7) + text("980", 400, 510, 7))
    page = page_of([], curves=[(300 + k, 400 + k) for k in range(40)])
    page.picture = True
    lines = to_lines(_in_large_type(page, _runs(large + small), BODY), 1)
    assert [line.text for line in lines] == ["业务表现"]
    drawn = {word for piece in page.drawn for word in piece.split()}
    assert {"甲城", "1,240", "乙城", "980", "管理层讨论与分析"} <= drawn
    told = [b.text for b in _page_blocks(page, [], lines, BODY, 2.1, True)]
    assert told[0] == "业务表现" and "我们的门店遍布全球" in told[1] and "13,000家" in " ".join(told[1:])
    assert any("线下单品牌店" in said and "持续增加" in said for said in told[1:])


def _panels(*items, unit="（百万元）"):
    """一排一样高的框，一框一项：名字、变幅在上面，两根柱子上标着数，框底下是年份。"""
    found, lines = [], [(100 + 100 * k, 200, 300) for k in range(len(items) + 1)]
    for k, (name, change, now, before) in enumerate(items):
        x = 100 + 100 * k
        for words, across, base in ((name, 5, 215), (change, 70, 215), (now, 20, 260), (before, 60, 266),
                                    ("2026", 18, 312), ("2025", 58, 312)):
            found += text(words, x + across, base)
    return page_of(found + text(unit, 105, 230, 7), vlines=lines)


def test_a_row_of_framed_bars_is_a_table_with_one_item_a_row():
    items = [("员工费用", "+3%", "4,000", "3,886"), ("楼宇支出", "+8%", "149", "138"),
             ("推广支出", "-7%", "117", "126")]
    page = _panels(*items)
    page.chars += text("图底下的一句话。", 100, 340)
    [table] = _bar_panels(page)
    assert table.rows == [["（百万元）", "2026", "2025", ""], ["员工费用", "4,000", "3,886", "+3%"],
                          ["楼宇支出", "149", "138", "+8%"], ["推广支出", "117", "126", "-7%"]]
    assert left_over(page.chars) == ["图底下的一句话。"]
    # 有一框认不出来（少一根柱子的数），整排都不动
    page = _panels(*items[:2], ("推广支出", "-7%", "117", ""))
    assert _bar_panels(page) == [] and "149" in left_over(page.chars)


def test_the_legend_printed_under_a_chart_goes_with_it():
    """图底下一排「■ 2026　■ 2025」「◆ 平均每日成交金额」是图例；没有小方块的字、一句话，是给人读的。"""
    plate = (50, 300, 100, 200)
    marks = [(58, 64, 206, 212), (108, 114, 206, 212)]
    legend = text("2026", 68, 212, 7) + text("2025", 118, 212, 7) + text("平均每日成交金额", 68, 224, 7)
    told = text("成交金额比上一年增加，主要是新股多。", 50, 240, 9)
    page = page_of(legend + told, fills=marks)
    assert left_over(_legend(page, plate)) == ["2026", "2025", "平均每日成交金额"]
    assert _legend(page_of(legend + told), plate) == []


def test_a_map_of_logos_leaves_no_words_behind():
    lines = [(60 + 40 * k, 200, 420) for k in range(8)]
    circles = [(80 + 5 * k, 300 + k % 9) for k in range(50)]
    label = text("大众", 100, 250)
    page = page_of(label + text("各品牌的定位", 60, 150, 14), vlines=lines, curves=circles)
    _drop_maps(page)
    assert left_over(page.chars) == ["各品牌的定位"] and page.drawn == ["大众"] and page.vlines == []
    # 并排的几张卡片也有这么多竖线，图标也是画的：里面写着数，留着
    page = page_of(label + text("5.9%", 100, 280, 20), vlines=lines, curves=circles)
    _drop_maps(page)
    assert left_over(page.chars) == ["大众", "5.9%"] and page.drawn == []


# ---- 折行 ------------------------------------------------------------------------------------


def heading(words, base, em=18):
    return Block("h", 1, words, 2, base=base, look=Look(em, True, False, 0, False))


def test_a_title_folded_after_and_is_one_title():
    assert words(_titles_whole([heading("本集团面对的主要风险及", 100), heading("不明朗因素", 124)])) == [
        ("h", "本集团面对的主要风险及不明朗因素")]
    assert words(_titles_whole([heading("让更多人用上", 100), heading("的好产品", 124)])) == [
        ("h", "让更多人用上的好产品")]
    # 隔得远的、印得不一样的，是两条
    assert len(_titles_whole([heading("主要风险及", 100), heading("不明朗因素", 180)])) == 2
    assert len(_titles_whole([heading("主要风险及", 100), heading("因素", 124, 12)])) == 2


def test_a_cell_folded_over_rows_with_nothing_beside_it_is_one_cell():
    table = Table([["项目", "说明"], ["门店", "全年新开的门店集中在"], ["", "南方几个城市"],
                   ["人数", "1,240"], ["", "980"]], 0, 100, 1, 1)
    _join_cells(table)
    assert table.rows == [["项目", "说明"], ["门店", "全年新开的门店集中在南方几个城市"],
                          ["人数", "1,240"], ["", "980"]]


def test_a_unit_folded_over_two_lines_stays_in_its_own_columns():
    """「（以181日」「计算）」折成两行，第三列只写「（日）」：下半截归各自的上半截，不写到第三列去。"""
    rows = (text("（以181日", 0, 100, right=300) + text("（以181日", 0, 100, right=380)
            + text("（日）", 0, 100, right=440)
            + text("计算）", 0, 113, right=303) + text("计算）", 0, 113, right=383)
            + text("存货周转日数", 60, 130) + text("130", 0, 130, right=300) + text("136", 0, 130, right=380)
            + text("6", 0, 130, right=440)
            + text("应收账款周转日数", 60, 146) + text("17", 0, 146, right=300) + text("19", 0, 146, right=380)
            + text("2", 0, 146, right=440))
    [table] = [item for item in spaced_tables(to_lines(rows, 1), 60, 440, []) if isinstance(item, Table)]
    assert table.rows[0][1:] == ["（以181日 计算）", "（以181日 计算）", "（日）"]


# ---- 窄窄的一栏 --------------------------------------------------------------------------------


def narrow(rows, *, at=60, pitches=None):
    """一栏窄字，一行一截；pitches 是每一行离上一行多远。"""
    base, chars = 100, []
    for k, row in enumerate(rows):
        base += (pitches[k] if pitches else 14)
        chars += text(row, at, base)
    lines = to_lines(chars, 1)
    left, right = min(ln.x0 for ln in lines), max(ln.x1 for ln in lines)
    return [b.text for b in paragraphs(lines, left, {0: right}, BODY)]


def test_a_column_of_names_or_an_address_is_one_line_each():
    assert narrow(["王小明（委员会主席）", "李四（委员会副主席）", "赵六", "某某市某某路八十号大厦"]) == [
        "王小明（委员会主席）", "李四（委员会副主席）", "赵六", "某某市某某路八十号大厦"]


def test_a_sentence_folded_in_a_narrow_cell_is_one_sentence():
    """表里窄窄一格写着一长段承诺，翻到下一页还没写完：有逗号、句号，不是名单。"""
    assert narrow(["本次交易完成后，", "本公司将尽量减少", "关联交易。确有必", "要的，按市场价格"]) == [
        "本次交易完成后，本公司将尽量减少关联交易。确有必要的，按市场价格"]


def test_two_lines_close_together_and_apart_from_the_rest_are_one_item():
    rows = ["二月十七日第八届董事会", "提名委员会第六次会议", "三月二十五日第八届董事", "会审计委员会第七次会议"]
    assert narrow(rows, pitches=(14, 12, 24, 12)) == ["".join(rows[:2]), "".join(rows[2:])]


def test_a_label_in_a_narrow_column_starts_a_line_of_its_own():
    """照片底下的几行小字：「于某年加入本公司」「任期：……」，挨得近也是两条。"""
    rows = ["某某公司首席风险官", "于2011年加入本公司", "任期：2024年3月至今"]
    assert narrow(rows, pitches=(14, 27, 12)) == rows


def test_an_english_phrase_folded_in_a_narrow_column_is_one_phrase():
    assert narrow(["Net cash used in other", "operating activities", "Depreciation and", "(ROUA) amortisation"]) == [
        "Net cash used in other operating activities", "Depreciation and (ROUA) amortisation"]


def test_a_sentence_under_each_of_two_charts_is_read_on_its_own():
    """并排两张图底下各写着一句话，右边那句折了行：下半句接着右边那句，不接在左边那句后面。"""
    found = (text("上市年费大致持平。", 60, 100) + text("上市费上升一半，主要原因", 300, 100)
             + text("是新上市的公司增加。", 300, 114))
    lines = to_lines(found, 1)
    assert [b.text for b in paragraphs(lines, 60, {0: 420}, BODY)] == [
        "上市年费大致持平。", "上市费上升一半，主要原因是新上市的公司增加。"]


def test_a_sentence_that_turns_bold_in_another_colour_goes_on():
    """信里的一段话，末一行换成金色加粗：上一行没说完，还是同一段。两行都加粗、颜色不同的才是两个标题。"""
    rows = ["一年来的经历说明，客户愿意多付一点钱买放心，", "我们的诞生与成长始终和他们同行。于变局开新局",
            "自优势积胜势，明年再把门店开到更多的城市里去"]

    def told(bold):
        printed = [text(row, 60, 100 + 16 * k, 11, bold=bold or k == 2) for k, row in enumerate(rows)]
        for c in printed[2]:
            c.ink = 7
        lines = to_lines([c for row in printed for c in row], 1)
        return [b.text for b in paragraphs(lines, 60, {0: max(ln.x1 for ln in lines)}, BODY)]

    assert told(False) == ["".join(rows)]
    assert told(True) == ["".join(rows[:2]), rows[2]]


# ---- 表里一格折成几行 --------------------------------------------------------------------------


def joined(*rows):
    table = Table([["项目", "金额", "依据"], *map(list, rows)], 0, 0, 1, 1)
    _join_cells(table)
    return table.rows[1:]


def test_items_listed_in_one_cell_are_kept_apart_by_a_space():
    assert joined(["股票", "415", "折扣率 32%"], ["", "", "利润增长率 8%"], ["", "", "永续增长率 2.5% -3.5%"]) == [
        ["股票", "415", "折扣率 32% 利润增长率 8% 永续增长率 2.5% -3.5%"]]
    assert joined(["甲公司", "人民币", "甲"], ["", "600,000元", ""]) == [["甲公司", "人民币600,000元", "甲"]]
    assert joined(["甲公司", "5", "截至2024年"], ["", "", "12月31日"]) == [["甲公司", "5", "截至2024年12月31日"]]


def test_a_total_of_one_item_does_not_move_to_the_next_heading():
    """只有一项的合计和上面那个数一样：它是没写名字的合计，不归底下「已确认的资产：」那一行。"""
    rows = [["现金代价", "6,481"], ["", "6,481"], ["已确认的资产：", ""], ["无形资产", "4,816"]]
    assert joined(*rows) == rows
    rows = [["现金代价", "6.5亿元"], ["", "6.5亿元"], ["已确认的资产：", ""], ["无形资产", "4.8亿元"]]
    assert joined(*rows) == rows


def test_a_cell_that_repeats_the_one_above_belongs_to_the_next_row():
    """每一行的依据都一样，末一行的印得高了一点，读在它那一行的前头。"""
    assert joined(["教育费附加", "3%", "按流转税计算"], ["", "", "按流转税计算"], ["地方教育附加", "2%", ""]) == [
        ["教育费附加", "3%", "按流转税计算"], ["地方教育附加", "2%", "按流转税计算"]]
