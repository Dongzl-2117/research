"""投资者关系活动记录表拆成一问一答。公司、数字、人名都是编的。"""

from collections import Counter

import pytest

from researchlib.filings import NotWanted
from researchlib.filings.pdf import Block, Filing, Table
from researchlib.filings.relations import HEAD, blocks_of, exchanges, lead
from researchlib.filings.select import article_md


def para(text: str, page: int = 2) -> Block:
    return Block("p", page, text, last_page=page)


def bold(text: str, page: int = 2) -> Block:
    return Block("h", page, text, 3, bold=True, last_page=page)


def grid(*rows, page: int = 1) -> Block:
    table = Table([list(row) for row in rows], 0, 0, page, 0, (1, 2), False, page)
    return Block("t", page, table=table, last_page=page)


TOP = (["投资者关系活动类别", "特定对象调研 业绩说明会"],
       ["参与单位名称及人员姓名", "甲乙基金王小明；丙丁证券李四、赵五；戊己资产钱六"],
       ["时间", "2026年10月20日"], ["地点", "公司会议室"], ["上市公司接待人员姓名", "董事会秘书周七"])


def record(*blocks, cell: str = "") -> Filing:
    rows = [*TOP, ["投资者关系活动主要内容介绍", cell or "问答环节"]]
    return Filing(3, [para("证券代码：000001 证券简称：样本股份", 1), grid(*rows), *blocks], Counter())


def pairs(filing: Filing) -> list[tuple[str, str]]:
    return [(one.question, one.said) for one in exchanges(filing) if one.asked]


def text_of(filing: Filing) -> str:
    return article_md(blocks_of(exchanges(filing)))


def test_questions_written_into_one_cell_are_taken_apart():
    filing = record(cell="问题一：三季度存货为什么增加？ 答：主要是发出商品，周转天数没有变。"
                         "问题二：海外工厂什么时候投产？ 答：预计明年二季度，设备已经到位。")
    assert pairs(filing) == [("三季度存货为什么增加？", "主要是发出商品，周转天数没有变。"),
                             ("海外工厂什么时候投产？", "预计明年二季度，设备已经到位。")]


def test_people_who_came_are_left_out():
    """人名、手机号哪里都不留：表里的一格、附件里的一段、附件里的一张表。"""
    filing = record(
        para("1、毛利率为什么下降？"), para("原材料涨价，第三季度已经提价。"),
        bold("附件：参会人员名单", 3),
        para("甲乙基金王小明；丙丁证券李四；戊己资产钱六；庚辛保险孙八；壬癸银行吴九；子丑信托郑十；寅卯资本冯二", 3),
        para("139****0001、138****0002、137****0003", 3),
        grid(["姓名", "机构名称"], ["王小明", "甲乙基金"], ["李四", "丙丁证券"], page=3))
    text = text_of(filing)
    assert "原材料涨价" in text
    for name in ("王小明", "李四", "钱六", "周七", "吴九", "0001", "姓名"):
        assert name not in text


@pytest.mark.parametrize("heading", [
    "附件2", "调研人员信息表", "附件：参会明细（排名不分先后）",
    "附：现场及云会议接入人员名单（包括使用手机号码或昵称参会）"])
def test_every_way_of_starting_the_list_of_people(heading):
    filing = record(para("1、分红比例会变吗？"), para("未来三年不低于百分之六十。"), bold(heading, 3),
                    para("1 王小明 甲乙基金 102 李四 丙丁证券", 3))
    assert "王小明" not in text_of(filing) and heading[:4] not in text_of(filing)


def test_numbered_questions_run_on_even_without_a_question_mark():
    filing = record(
        para("1、公司怎么定价？"), para("按成本和竞争对手的价格一起定。"),
        para("2、请介绍海外业务的进展。"), para("海外收入占三成，工厂在建。"),
        para("3.2026年资本开支有多少？"), para("大约五十亿元，比去年少。"),
        para("4、几月份分红"), para("股东会以后两个月内。"))
    assert [question for question, _ in pairs(filing)] == [
        "公司怎么定价？", "请介绍海外业务的进展。", "2026年资本开支有多少？", "几月份分红"]


def test_a_numbered_list_inside_an_answer_is_not_more_questions():
    filing = record(
        para("1、公司的优势在哪里？"), para("主要有三点："), para("1、规模大，采购成本低。"), para("2、渠道自己掌握。"),
        para("3、研发投入多。"), para("2、明年怎么看？"), para("行业需求还会增长，公司计划扩产。"))
    found = pairs(filing)
    assert [question for question, _ in found] == ["公司的优势在哪里？", "明年怎么看？"]
    assert "渠道自己掌握" in found[0][1]


def test_numbers_start_again_in_every_section():
    filing = record(
        bold("一、行业方面"), bold("（一）怎么看今年的行业？"), para("总量下降，份额向头部集中。"),
        bold("二、销售方面"), bold("（一）怎么拓展年轻人？"), para("推出低度的产品，做音乐节。"),
        bold("（二）渠道承压怎么办？"), para("减少压货，帮终端卖出去。"))
    assert [question for question, _ in pairs(filing)] == ["怎么看今年的行业？", "怎么拓展年轻人？", "渠道承压怎么办？"]
    assert "### 怎么拓展年轻人？" in text_of(filing)


def test_a_question_cut_in_two_by_the_end_of_the_page():
    filing = record(
        bold("1、公司在铜缆领域领先，但客户可能切换到光", 2), bold("模块，公司怎么应对？", 3),
        para("两条路线都在投入。", 3),
        bold("2、应收和存货水平是否已达合理状", 3), para("态？分红比例会提高吗？", 4),
        para("已经合理，会考虑提高。", 4))
    assert [question for question, _ in pairs(filing)] == [
        "公司在铜缆领域领先，但客户可能切换到光模块，公司怎么应对？",
        "应收和存货水平是否已达合理状态？分红比例会提高吗？"]


def test_what_management_says_before_the_questions_is_kept():
    filing = record(cell="一、公司经营情况介绍2026年第三季度收入增长百分之二十，毛利率提高。二、问答环节"
                         "1、储能占多少？占比约四分之一，比上半年高。2、换电站建了多少？累计两千五百座，年底超过三千座。")
    text = text_of(filing)
    assert text.startswith("### 管理层介绍")
    assert "毛利率提高。" in text and "二、问答环节" not in text
    assert [question for question, _ in pairs(filing)] == ["储能占多少？", "换电站建了多少？"]


@pytest.mark.parametrize("opening", ["一、公司经营情况介绍", "一、周七女士介绍公司情况", "一、公司经营情况说明"])
def test_a_title_stuck_to_the_first_sentence_is_taken_off(opening):
    """表里小标题和正文挤在一格，有的还写着是谁介绍的。"""
    text = text_of(record(
        para("1、毛利率为什么下降？"), para("原材料涨价，第三季度已经提价。"),
        cell=f"{opening}2026年第三季度，公司收入增长两成，主要靠海外新开的门店，国内持平。"))
    assert "\n2026年第三季度，公司收入增长两成" in text and "原材料涨价" in text and opening not in text


def test_a_long_question_gets_a_short_heading_and_is_written_out_below():
    asked = ("请问公司注意到近期原材料价格波动比较大，同行业的几家公司都在调整产品价格和促销节奏，"
             "公司会不会跟着涨价？如果涨价，幅度和时间怎么安排，对销量的影响有没有测算过")
    text = text_of(record(para(f"1、{asked}？"), para("会分两次涨，先涨出口的。"),
                          para("2、明年的计划？"), para("收入目标是增长百分之十。")))
    heading = text.split("\n", 1)[0].removeprefix("### ")
    assert len(heading) <= HEAD + 2 and heading.startswith("公司注意到")
    assert f"问：{asked}？" in text


def test_an_answer_that_says_nothing_is_dropped():
    filing = record(
        para("1、业绩什么时候公布？"), para("请您关注公司后续披露的定期报告。感谢您的关注！"),
        para("2、为什么现金流减少？"), para("尊敬的投资者，您好！"), para("主动缩短了付供应商的账期。"),
        para("感谢您的关注！"))
    assert pairs(filing) == [("为什么现金流减少？", "主动缩短了付供应商的账期。")]


def test_two_questions_answered_together():
    filing = record(para("问题一：毛利率怎么看？"), para("问题二：费用率怎么看？"), para("毛利率会升，费用率会降。"))
    assert pairs(filing) == [("毛利率怎么看？费用率怎么看？", "毛利率会升，费用率会降。")]


def test_a_slide_deck_or_a_scan_is_refused():
    with pytest.raises(NotWanted):
        exchanges(Filing(1, [para("2026年第三季度业绩")], Counter()))
    with pytest.raises(NotWanted):
        exchanges(record())
    with pytest.raises(NotWanted):
        exchanges(record(para("7.93亿"), para("35.07"), para("2025 2026"), para("单位：亿元"),
                         para("回款是公司健康运行的基础，三季度回款六十亿元，增长三成。")))


def test_the_line_in_lists_is_what_was_asked():
    talk = "### 管理层介绍\n\n收入增长。\n\n### 毛利率为什么下降？\n\n原料涨价。\n\n### 明年开几家店？\n\n三十家。\n"
    assert lead(talk) == "毛利率为什么下降？明年开几家店？"
    assert lead("### 管理层介绍\n\n今年收入增长一成。利润持平。\n") == "今年收入增长一成"
