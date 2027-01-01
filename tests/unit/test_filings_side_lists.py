"""财报 PDF 转文字：没有框线、并排印的两三栏（释义、还没生效的会计准则），和募资用途表里折成几行的日期、列名。

版面用造出来的字拼，公司、准则和数字都是编的。
"""

import pytest

from researchlib.filings.pdf import Char, spaced_tables, to_lines

EM = 10.0


def width_of(text: str) -> float:
    return sum(EM * (1.0 if ord(c) > 0x2E80 or c in "²³" else 0.5) for c in text)


def text(words: str, x: float, base: float, *, right: float | None = None, bold: bool = False) -> list[Char]:
    if right is not None:
        x = right - width_of(words)
    out = []
    for c in words:
        w = width_of(c)
        out.append(Char(c, x, x + w, base - 0.9 * EM, base + 0.2 * EM, base, 1.1 * EM, x + w / 2, EM, bold))
        x += w
    return out


def lines_of(*rows: list) -> list[Char]:
    """一行一个 [(字, 从哪里写起), …]，行距 15，写着数字的是隔多远。"""
    out, base = [], 100.0
    for row in rows:
        if isinstance(row, (int, float)):
            base += row - 15
            continue
        for words, x in row:
            out += text(words, x, base)
        base += 15
    return out


def read(found: list[Char]) -> list:
    """读成的样子：表是一行一行的格子，表外面的是一行字。"""
    return [item.text if hasattr(item, "segs") else item.rows for item in spaced_tables(to_lines(found), 50, 540, [])]


def test_terms_and_what_they_mean_are_read_side_by_side():
    found = lines_of(
        [("词汇", 50), ("释义", 200)], 30,
        [("「核数师」", 45), ("王李会计师事务所", 200)], 30,
        [("「章程」", 45), ("本公司于二零二六年五月采纳的组织章程", 200)],
        [("细则（经不时修订）", 200)], 30,
        # 词写得长，一直写到解释跟前，折成两行，各自往下接
        [("「按公允价值计量的长期投", 45), ("按公允价值计量且变动计入其他综合收益的长期投", 170 + 30)],
        [("资」", 57), ("资", 200)], 30,
        [("「港元」", 45), ("香港法定货币", 200)])
    assert read(found) == [[
        ["词汇", "释义"],
        ["「核数师」", "王李会计师事务所"],
        ["「章程」", "本公司于二零二六年五月采纳的组织章程细则（经不时修订）"],
        ["「按公允价值计量的长期投资」", "按公允价值计量且变动计入其他综合收益的长期投资"],
        ["「港元」", "香港法定货币"]]]
    table = spaced_tables(to_lines(found), 50, 540, [])[0]
    assert table.header_rows == 1 and table.settled


def test_the_word_between_a_term_and_its_meaning_stands_in_its_own_column():
    """「指」印在解释跟前，空得不多，和解释连成了一截；解释折下来的那几行往里缩，对着「指」后面的字。"""
    found = lines_of(
        [("「核数师」", 50), ("指", 160), ("王李会计师事务所", 180)], 30,
        [("「细则」或「组织章程", 50), ("指", 155), ("本公司于二零二六年采纳并生效的组织章", 180)],
        [("细则」", 60), ("程细则", 180)], 30,
        [("「港元」", 50), ("指", 160), ("香港法定货币", 180)])
    # 三行的「指」都从同一个位置写起
    found = [c for c in found if c.c != "指"] + text("指", 160, 100) + text("指", 160, 130) + text("指", 160, 175)
    assert read(found) == [[
        ["「核数师」", "指", "王李会计师事务所"],
        ["「细则」或「组织章程细则」", "指", "本公司于二零二六年采纳并生效的组织章程细则"],
        ["「港元」", "指", "香港法定货币"]]]


def _standards() -> list[Char]:
    return lines_of(
        [("本公司没有提早采纳下列准则：", 50)], 30,
        [("会计准则第18号", 50), ("报表的呈列及披露²", 200)],
        # 头一栏写满了，和下一栏的字挨在一起，折下来的缩进一个字
        [("会计准则第9号及会计准则第7号（", 50), ("金融工具的分类²", 200)],
        [("修订本）", 60)],
        [("会计准则第28号（修订本）", 50), ("投资者与其联营公司之间的资产", 200)],
        [("出售或注资³", 210)], 30,
        [("²", 50), ("于2027年1月1日或之后开始的年度生效", 80)],
        [("³", 50), ("还没有定下生效日期，可以提早采纳", 80)],
        [("⁴", 50), ("只适用于往后的交易", 80)])


def test_standards_not_yet_in_force_are_read_with_their_names():
    said, table, *notes = read(_standards())
    assert said == "本公司没有提早采纳下列准则："
    assert table == [
        ["会计准则第18号", "报表的呈列及披露²"],
        ["会计准则第9号及会计准则第7号（修订本）", "金融工具的分类²"],
        ["会计准则第28号（修订本）", "投资者与其联营公司之间的资产出售或注资³"]]
    assert len(notes) == 3 and all(isinstance(note, str) for note in notes)  # 编号打头的几条注是一条条的话，不排成表


def test_a_name_over_the_last_column_only():
    found = lines_of(
        [("生效日期", 420)], 25,
        [("会计准则第9号", 50), ("金融工具的分类", 200), ("二零二六年一月一日", 400)],
        [("会计准则第11号的", 50), ("年度改进", 200), ("二零二六年一月一日", 400)],
        [("修订", 60)],
        [("会计准则第18号", 50), ("报表的呈列及披露", 200), ("二零二七年一月一日", 400)])
    assert read(found) == [[
        ["", "", "生效日期"],
        ["会计准则第9号", "金融工具的分类", "二零二六年一月一日"],
        ["会计准则第11号的修订", "年度改进", "二零二六年一月一日"],
        ["会计准则第18号", "报表的呈列及披露", "二零二七年一月一日"]]]


def test_a_term_broken_after_a_slash_goes_on_without_an_indent():
    found = lines_of(
        [("甲通／乙通／", 50), ("投资者在甲、乙两地买卖的合资", 200)],
        [("甲乙北向通", 50), ("格证券", 200)],
        [("结算公司", 50), ("甲地场外结算有限公司", 200)],
        [("互换", 50), ("两地利率互换市场的机制", 200)])
    assert read(found) == [[
        ["甲通／乙通／甲乙北向通", "投资者在甲、乙两地买卖的合资格证券"],
        ["结算公司", "甲地场外结算有限公司"],
        ["互换", "两地利率互换市场的机制"]]]


@pytest.mark.parametrize("rows", [
    # 左右两栏都是正文：左边每行写满
    [[("本公司董事会认为内部监控有效", 50), ("管理层每季度向审核委员会汇报", 200)]] * 4,
    # 只有两行，也没有折行
    [[("甲公司", 50), ("乙公司", 200)], [("丙公司", 50), ("丁公司", 200)]],
])
def test_two_columns_of_text_are_not_a_list(rows):
    assert all(isinstance(item, str) for item in read(lines_of(*rows)))


def _proceeds(*rows: list) -> list[Char]:
    """募资用途表：项目名、两列金额靠右、最后一列是哪天用完。"""
    out, base = [], 170.0
    for name, first, second, when in rows:
        out += text(name, 50, base) if name else []
        out += text(first, 0, base, right=300) if first else []
        out += text(second, 0, base, right=400) if second else []
        out += text(when, 412 if when in ("2027年", "已用完") else 418, base) if when else []
        base += 15
    return out


HEADS = [*text("可用净额", 0, 140, right=300), *text("还没用的净额", 0, 140, right=400), *text("哪天用完", 412, 140)]


def test_a_date_folded_under_its_year_belongs_to_the_row_with_the_figures():
    """头一行是项目名和年份，数和月日印在第二行；项目名自己也折了行的一起接。"""
    found = HEADS + _proceeds(
        ("品牌建设", "", "", "2027年"),
        ("", "2,344", "1,240", "12月31日"),
        ("购置设备及", "", "", "2027年"),
        ("新建厂房", "1,875", "358", "12月31日"),
        ("偿还贷款", "938", "0", "已用完"))
    [rows] = read(found)
    assert rows[0][1:] == ["可用净额", "还没用的净额", "哪天用完"]
    assert rows[1:] == [["品牌建设", "2,344", "1,240", "2027年12月31日"],
                        ["购置设备及新建厂房", "1,875", "358", "2027年12月31日"],
                        ["偿还贷款", "938", "0", "已用完"]]


def test_a_date_that_goes_on_beside_the_next_row_stays_with_its_own():
    """数和年份在头一行，月日、「或之前」往下折，旁边已经是下一项的数。"""
    found = HEADS + _proceeds(
        ("开设新店", "1,734", "1,706", "2027年"),
        ("线上销售", "954", "929", "12月31日"),
        ("海外市场", "433", "432", "或之前"),
        ("人才招募", "173", "173", ""))
    [rows] = read(found)
    assert rows[1:] == [["开设新店", "1,734", "1,706", "2027年12月31日或之前"],
                        ["线上销售", "954", "929", ""], ["海外市场", "433", "432", ""], ["人才招募", "173", "173", ""]]


def test_the_dates_over_a_statement_are_still_the_names_of_its_columns():
    """报表的列名折成「2026年 | 2025年」「12月31日 | 12月31日」，不当成表里的日期接到一处。"""
    found = [*text("2026年", 0, 140, right=300), *text("2025年", 0, 140, right=400),
             *text("12月31日", 0, 155, right=300), *text("12月31日", 0, 155, right=400),
             *_proceeds(("存货", "120", "90", ""), ("应收账款", "80", "70", ""), ("现金", "900", "800", ""))]
    [rows] = read(found)
    assert [name.replace(" ", "") for name in rows[0][1:]] == ["2026年12月31日", "2025年12月31日"]


def test_a_note_under_a_figure_goes_with_it():
    """「2,601」底下单占一行的「（附注）」；旁边是折下来的半截项目名的，名字照样接上去。"""
    found = HEADS + _proceeds(
        ("品牌建设", "2,344", "1,240", "已用完"),
        ("购置设备", "2,601", "0", "已用完"),
        ("", "（附注）", "", ""),
        ("补充流动资金和", "938", "47", "已用完"))
    found += [*text("一般用途", 60, 230), *text("（附注2）", 0, 230, right=400), *_after(245, "总计", "5,883", "1,287")]
    [rows] = read(found)
    assert rows[1:] == [["品牌建设", "2,344", "1,240", "已用完"], ["购置设备", "2,601（附注）", "0", "已用完"],
                        ["补充流动资金和一般用途", "938", "47（附注2）", "已用完"], ["总计", "5,883", "1,287", ""]]


def _after(base: float, name: str, first: str, second: str) -> list[Char]:
    return [*text(name, 50, base), *text(first, 0, base, right=300), *text(second, 0, base, right=400)]


def test_names_printed_close_together_are_cut_over_their_columns():
    """「可供使用净额实际使用净额」：两列的名字隔得近，连成一截，伸到了项目名上面。照第一行数断开，不丢在表外面。"""
    names = [*text("截至六月底", 0, 125, right=300), *text("截至六月底", 0, 125, right=380),
             *text("尚未动用", 412, 125),
             *text("可供使用的净额", 0, 140, right=300), *text("实际使用的净额", 0, 140, right=380),
             *text("用完的时间", 412, 140)]
    figures = [c for base, name, a, b in ((200, "品牌建设", "2,344", "1,003"), (215, "购置设备", "1,875", "1,434"))
               for c in [*text(name, 50, base), *text(a, 0, base, right=300), *text(b, 0, base, right=380),
                         *text("不适用", 412, base)]]
    [rows] = read(names + figures)
    assert rows[0][1:] == ["截至六月底 可供使用的净额", "截至六月底 实际使用的净额", "尚未动用 用完的时间"]
    assert rows[1:] == [["品牌建设", "2,344", "1,003", "不适用"], ["购置设备", "1,875", "1,434", "不适用"]]


def test_the_header_may_stand_over_the_words_behind_zhi():
    """「释义」对着「指」后面的字写，头一条的词又长到和「指」连成一截：还是一张表。"""
    found = lines_of(
        [("词汇", 55), ("释义", 200)], 30,
        [("「细则」或「组织章程细", 50), ("指", 170), ("本公司于二零二六年采纳的组织章", 200)],
        [("则」", 70), ("程细则", 200)], 30,
        [("「核数师」", 50), ("指", 170), ("王李会计师事务所", 200)], 30,
        [("「港元」", 50), ("指", 170), ("香港法定货币", 200)])
    [rows] = read(found)
    assert rows == [["词汇", "", "释义"],
                    ["「细则」或「组织章程细则」", "指", "本公司于二零二六年采纳的组织章程细则"],
                    ["「核数师」", "指", "王李会计师事务所"], ["「港元」", "指", "香港法定货币"]]


def test_rows_set_apart_may_wrap_in_both_columns():
    """条和条之间空一截，一条里两栏一起折行，都不往里缩：「……实际获得薪酬的考核」「依据」。"""
    found = lines_of(
        [("董事和高级管理人员薪酬的考核", 50), ("根据薪酬管理制度，由董事会对", 195)],
        [("依据", 50), ("董事和高级管理人员进行考核并", 195)],
        [("确定薪酬", 195)], 23,
        [("董事和高级管理人员薪酬的递延", 50), ("一部分绩效薪酬在年度报告披露", 195)],
        [("支付安排", 50), ("以后支付", 195)], 23,
        [("董事和高级管理人员薪酬的止付", 50), ("今年没有", 195)],
        [("追索情况", 50)])
    assert read(found) == [[
        ["董事和高级管理人员薪酬的考核依据", "根据薪酬管理制度，由董事会对董事和高级管理人员进行考核并确定薪酬"],
        ["董事和高级管理人员薪酬的递延支付安排", "一部分绩效薪酬在年度报告披露以后支付"],
        ["董事和高级管理人员薪酬的止付追索情况", "今年没有"]]]


def test_short_rows_close_together_are_not_one_row_wrapped():
    """前两条挨得和折下来的行一样近，可是头一条没写满，用不着折行：是两条。"""
    found = lines_of(
        [("税种", 50), ("计税依据", 140), ("税率", 340)], 30,
        [("企业所得税", 50), ("按应纳税所得额计征", 140), ("附注(a)", 340)],
        [("增值税", 50), ("应纳税增值额（应纳税额按销售额", 140), ("附注(b)", 340)],
        [("乘以适用税率计算）", 150)], 30,
        [("房产税", 50), ("按房产原值计征", 140), ("附注(c)", 340)])
    assert read(found) == [[
        ["税种", "计税依据", "税率"], ["企业所得税", "按应纳税所得额计征", "附注(a)"],
        ["增值税", "应纳税增值额（应纳税额按销售额乘以适用税率计算）", "附注(b)"],
        ["房产税", "按房产原值计征", "附注(c)"]]]


def test_two_columns_of_running_text_are_not_a_list():
    """审计报告里两栏大段的话，一行一行都写满了，不是一条一条的清单。"""
    found = lines_of(
        [("十六）所述会计政策及合并报表", 50), ("一、了解和测试与收入确认相关的内", 201)], 20,
        [("注释五十二。营业收入来自许多", 50), ("部控制的设计和运行有效性，并且对", 201)], 20,
        [("客户，在不同的交付方式下，公", 50), ("公司与客户的合作方式进行评价；二", 201)], 20,
        [("司将相关产品的控制权转移给客", 50), ("、对不同客户的收入选取样本进行测", 201)])
    assert all(isinstance(item, str) for item in read(found))


@pytest.mark.parametrize("marks", [
    ("o", "o", "o"), ("i", "ii", "iii"), ("附註(i)", "附註(ii)", "附註(iii)"), ("注1", "注2", "注3"),
    ("一", "二", "三")])
def test_points_and_footnotes_are_not_a_list_of_terms(marks):
    said = ("毛利率只按卖车的收入计算。", "汇兑差额另外列示。", "百分比按变动的绝对值列示。")
    found = lines_of(*([(mark, 50), (words, 110)] for mark, words in zip(marks, said, strict=True)))
    assert all(isinstance(item, str) for item in read(found))


def test_a_bracket_may_hang_left_of_its_column():
    """「《」的左半边是空的，写得比别的行靠左半个字：还是这一栏的。"""
    found = lines_of(
        [("《会计准则》第9号", 50), ("金融工具的分类²", 230)],
        [("《会计准则》（修订本）", 50), ("《会计准则》年度改进—第11卷²", 225)],
        [("《会计准则》第18号", 50), ("报表的呈列及披露³", 230)])
    assert read(found) == [[
        ["《会计准则》第9号", "金融工具的分类²"],
        ["《会计准则》（修订本）", "《会计准则》年度改进—第11卷²"],
        ["《会计准则》第18号", "报表的呈列及披露³"]]]


def _grid(rows: list[tuple], columns: tuple, *, top: float = 170, pitch: float = 15) -> list[Char]:
    """一行一行的格子。columns 里 (100, None) 从 100 写起，(None, 300) 写到 300 为止；空着的格子不写。"""
    return [c for k, row in enumerate(rows) for words, (x, right) in zip(row, columns, strict=True) if words
            for c in text(words, x or 0, top + pitch * k, right=right)]


def test_a_short_figure_close_to_its_condition_is_cut_like_the_rows_around_it():
    """「890 自授出日起一年」：三位数和后面的字隔得近，读成一截；上下几行的「1,000 | 自授出日起一年」是断开的。
    读成一截的几行多，有的格子头一行是空的，也不能因此整份转不出来。"""
    awards = [("二月五日授出的", "1,000", "自授出日起一年至三年"), ("五月五日授出的", "100", "自授出日起半年至四年"),
              ("八月二日授出的", "890", "自授出日起半年至四年"), ("十月一日授出的", "849", "自授出日起半年至四年"),
              ("十二月四日授出的", "8,547", "自授出日起一年至三年"), ("合计", "11,386", "")]
    names = [*text("股份数目", 0, 140, right=300), *text("归属条件", 311, 140), *text("千股", 0, 152, right=300)]
    [rows] = read(names + _grid(awards, ((50, None), (None, 300), (311, None)), top=180))
    assert rows == [["", "股份数目 千股", "归属条件"], *map(list, awards)]


def test_a_whole_date_right_behind_an_amount_is_a_cell_of_its_own():
    """「1,764 2027年12月31日」隔得近，连成一截。"""
    rows = [("品牌建设", "2,344", "1,764", "2027年12月31日"), ("购置设备", "1,875", "1,329", "2027年12月31日"),
            ("偿还贷款", "938", "23", "2026年12月31日")]
    columns = ((50, None), (None, 300), (None, 400), (404, None))
    [table] = read(_grid([("", "可用净额", "还没用的净额", "哪天用完")], columns, top=140) + _grid(rows, columns))
    assert table[1:] == [list(row) for row in rows]


def test_a_total_with_notes_behind_its_figures_stays_in_the_table():
    """合计行的数后面跟着「（附注2）」，把这一列撑到了日期跟前：还是这张表的一行，不另起一张。"""
    rows = [("品牌建设", "2,344", "1,764", "2027年12月31日"), ("购置设备", "1,875", "1,329", "2027年12月31日"),
            ("偿还贷款", "938", "–", "不适用")]
    columns = ((50, None), (None, 280), (None, 370), (418, None))
    noted = [*text("总计", 50, 215), *text("5,157（附注2）", 255, 215), *text("3,093（附注2）", 345, 215),
             *text("2027年12月31日", 418, 215)]
    names = _grid([("", "可用净额", "还没用的净额", "哪天用完")], columns, top=140)
    [table] = read(names + _grid(rows, columns) + noted)
    assert table[1:] == [*map(list, rows), ["总计", "5,157（附注2）", "3,093（附注2）", "2027年12月31日"]]


def test_the_rest_of_a_name_goes_under_its_own_part():
    """「收入最高的 | 4月15日授出 | 10.20」底下折下来的「五名人士」在头一截下面，不接在日期后面。"""
    columns = ((50, None), (130, None), (None, 300), (None, 400))
    found = _grid([("", "", "授予价格", "数量")], columns, top=140) + _grid([
        ("王小明", "2026年4月15日", "10.20", "181,600"), ("收入最高的", "2026年4月15日", "10.20", "717,000"),
        ("", "", "", ""), ("其他雇员合计", "2026年4月15日", "10.20", "6,364,000")], columns)
    [rows] = read([*found, *text("五名人士", 60, 200)])
    assert rows[1:] == [["王小明 2026年4月15日", "10.20", "181,600"],
                        ["收入最高的五名人士 2026年4月15日", "10.20", "717,000"],
                        ["其他雇员合计 2026年4月15日", "10.20", "6,364,000"]]


def test_subsidiaries_with_capital_in_several_currencies_are_one_table():
    """注册资本写着「美元」「港元」的几行一样是表里的行，不当成列名；行尾的「注1」跟着最后一个数。
    「持股比例(%)」管底下两列，不从中间切成「持股比 | 例(%)」。"""
    columns = ((50, None), (140, None), (165, None), (None, 300), (None, 345), (None, 410), (425, None))
    found = [*text("注册资本", 0, 140, right=300), *text("持股比例(%)", 0, 140, right=390),
             *text("直接", 0, 155, right=340), *text("间接", 0, 155, right=410), *_grid([
                 ("甲工业有限公司", "深圳", "深圳", "美元3,757,654", "96.79", "3.21", ""),
                 ("乙汽车有限公司", "长沙", "长沙", "人民币1,000,000元", "-", "99.88", ""),
                 ("丙电子有限公司", "香港", "香港", "港元225,320", "-", "65.76", "注1"),
                 ("戊精密有限公司", "惠州", "惠州", "美元145,000", "-", "65.76注2", ""),
                 ("丁投资有限公司", "香港", "香港", "港元17,179,157", "100.00", "-", "")], columns, top=185, pitch=23)]
    [rows] = read(found)
    assert rows == [["", "注册资本", "持股比例(%) 直接", "持股比例(%) 间接"],
                    ["甲工业有限公司 深圳深圳", "美元3,757,654", "96.79", "3.21"],
                    ["乙汽车有限公司 长沙长沙", "人民币1,000,000元", "-", "99.88"],
                    ["丙电子有限公司 香港香港", "港元225,320", "-", "65.76 注1"],
                    ["戊精密有限公司 惠州惠州", "美元145,000", "-", "65.76注2"],
                    ["丁投资有限公司 香港香港", "港元17,179,157", "100.00", "-"]]


def test_rows_with_whole_dates_in_their_cells_are_not_names_of_columns():
    """一行一只债券，发行日、起息日、到期日各一格。写着「1月6日」的几行格子断得开，字比数多，
    被当成了四层列名，并成一行，「10」「1.51%」只剩一个。"""
    def bond(n: int, issued: str, from_: str, rate: str) -> list:
        return [(f"第{n}期超短融", 16), (f"26甲通讯SCP{n:03}", 110), (f"01268{n:04}", 216),
                (issued, 312 - width_of(issued) / 2), (from_, 385 - width_of(from_) / 2),
                ("2026年3月31日", 432), ("10", 525), (rate, 560)]
    found = lines_of(*(bond(n, "2026年1月6日", "2026年1月7日", "1.51%") for n in range(1, 5)),
                     *(bond(n, "2026年1月12日", "2026年1月13日", "1.50%") for n in range(5, 9)),
                     [("合计", 16), *(("-", x) for x in (175, 256, 339, 412, 492)), ("80", 525), ("-", 580)])
    table, = read(found)
    assert [row[0] for row in table] == [*(f"第{n}期超短融" for n in range(1, 9)), "合计"]
    assert table[1][1:] == [
        "26甲通讯SCP002", "012680002", "2026年1月6日", "2026年1月7日", "2026年3月31日", "10", "1.51%"]


def test_a_figure_printed_twice_in_a_row_taken_for_names_is_kept_twice():
    """「100 | 8.33亿林吉特 | 8.33亿林吉特」：股本和投资额一样多，这一行又认成了列名。一列里写了两遍的数也都留着。"""
    found = lines_of(
        [("甲银行马来西亚", 90), ("100", 205), ("100", 261), ("8.33亿林吉特", 284), ("8.33亿林吉特", 352),
         ("吉隆坡商业银行", 430)],
        [("有限公司", 90), ("2010年1月28日", 430)],
        [("甲银行（阿拉木图）", 90), ("100", 205), ("100", 261), ("89.33亿坚戈", 295), ("89.33亿坚戈", 365),
         ("阿拉木图商业银行", 430)])
    said = " ".join(item if isinstance(item, str) else " ".join(map(" ".join, item)) for item in read(found))
    assert said.count("8.33亿林吉特") == 2 and said.count("89.33亿坚戈") == 2


def test_a_column_of_bullets_is_not_a_column():
    """左边英文、右边中文的一页，中文印得小一号，排在了别处，只剩一串圆点对着英文。"""
    found = lines_of(
        [("• Retail revenue represents sales from", 50), ("•", 330)], [("self-operated stores.", 58)], 30,
        [("• Revenue in the Mainland rose 1.9%", 50), ("•", 330)], [("in the financial year.", 58)], 30,
        [("• Wholesale revenue declined 7.0% as", 50), ("•", 330)], [("we closed weaker stores.", 58)])
    assert all(isinstance(item, str) for item in read(found))


def test_the_colon_between_a_name_and_what_it_is_has_its_own_column():
    """「注册地址 ： 东海市……」：冒号对着冒号，折下来的一行接在自己那一格里。"""
    found = lines_of(
        [("企业名称", 50), ("：", 150), ("甲集团有限公司", 190)],
        [("注册地址", 50), ("：", 150), ("东海市长青路22号", 190)],
        [("主营业务", 50), ("：", 150), ("石油的勘探、开采、储运和销售；成品油的批发和零售；石", 190)],
        [("油化工产品的生产、销售", 190)])
    assert read(found) == [[
        ["企业名称", "：", "甲集团有限公司"],
        ["注册地址", "：", "东海市长青路22号"],
        ["主营业务", "：", "石油的勘探、开采、储运和销售；成品油的批发和零售；石油化工产品的生产、销售"]]]


def test_a_list_printed_with_wide_spacing_keeps_its_folded_lines():
    """公告的行距是字高的两倍，折下来的半句照样接在它那一格里；头一条的第二行也是，不当成列名。"""
    found = lines_of(
        [("订约方：", 50), ("(1)本公司；及", 190)], 21.5, [("(2)乙控股", 190)], 26,
        [("签立日期：", 50), ("2025年2月11日", 190)], 26, [("有效期：", 50), ("自2025年1月1日起三年", 190)], 26,
        [("主要条款：", 50), ("本集团与乙控股及其关联公司将开展业", 190)], 21.5,
        [("务方面的合作，包括但不限于加工服务。", 190)])
    assert read(found) == [[
        ["订约方：", "(1)本公司；及(2)乙控股"],
        ["签立日期：", "2025年2月11日"],
        ["有效期：", "自2025年1月1日起三年"],
        ["主要条款：", "本集团与乙控股及其关联公司将开展业务方面的合作，包括但不限于加工服务。"]]]


def test_names_printed_halfway_down_their_rows_do_not_take_the_lines_around_them():
    """每一行都隔得一样远，名字印在几行的正中间：上半截是谁的分不出来，不排成表（紫金的董事表）。"""
    found = lines_of(
        [("林一", 50), ("执行董事、副董事长，战略委员会委", 190)], 20, [("员，提名委员会委员", 190)], 20,
        [("执行董事、总裁，战略委员会副主任", 190)], 20, [("谢二", 50), ("委员，执行委员会副主任委员", 190)], 20,
        [("执行董事、副总裁，战略委员会委员", 190)], 20, [("吴三", 50), ("执行委员会委员", 190)])
    assert not any(isinstance(block, list) for block in read(found))
