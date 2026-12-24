"""读者的大白话换成财报里的叫法。"""

import pytest

from researchlib.filings.plain import asks_a_number, reported, sold, things
from researchlib.filings.topic import named


@pytest.mark.parametrize(("said", "asked"), [
    ("赚了多少钱", "利润"),
    ("赚钱了吗", "利润"),
    ("还亏钱吗", "利润"),
    ("扭亏了没有", "利润"),
    ("什么时候扭亏的", "利润"),
    ("为什么还在亏", "为什么 利润"),
    ("有多少家门店", "门店数量"),
    ("现在开了几家店", "门店数量"),
    ("手里有多少钱", "现金储备"),
    ("欠了多少钱", "有息负债"),
    ("负债高不高", "有息负债"),
    ("还欠多少债", "有息负债"),
    ("欠了银行多少钱", "有息负债"),
    ("债务压力大不大", "有息负债"),
    ("欠供应商多少货款", "应付账款"),
    ("有多少负债", "总负债"),
    ("汽车卖了多少辆", "汽车 交付量"),
    ("手机卖了多少台", "手机 出货量"),
    ("茶饮料卖得怎么样", "茶饮料 收入"),
    ("去年分红分了多少钱", "去年 分红"),
    ("回购了多少股票", "回购"),
    ("直销占多少", "直销 占比"),
    ("AI投了多少钱", "AI 投入"),
    ("最大的客户是谁", "前五名客户"),
    ("前五大客户占多少", "前五名客户"),
    ("有多少股东", "股东总数"),
    ("裁了多少人", "裁员"),
    ("汽车还亏吗", "汽车 利润"),
    ("理财规模", "理财余额"),
    # 亏损扩大就是利润下降，哪一边变的要跟着换。
    ("亏损为什么扩大", "利润为什么下降"),
    ("经营亏损为什么收窄", "经营利润为什么上升"),
    ("为什么亏损", "为什么 利润"),
    # 说的是别的，不动。
    ("信用亏损增加", "信用亏损增加"),
    ("累计亏损", "累计亏损"),
    ("毛利率为什么下降", "毛利率为什么下降"),
    ("有息负债", "有息负债"),
    ("有息负债是多少", "有息负债是多少"),
    ("有多少负债率", "有多少负债率"),
])
def test_plain_words_become_the_words_a_filing_uses(said, asked):
    assert " ".join(reported(said).split()) == asked
    assert " ".join(reported(reported(said)).split()) == asked  # 换过的再换一遍，不变


@pytest.mark.parametrize(("question", "number"), [
    ("特斯拉的毛利率为什么下降", True),
    ("美团今年为什么又赚钱了", True),
    ("小鹏汽车为什么亏钱", True),
    ("招商银行的净息差怎么样", True),
    ("开市客会员续费率为什么这么高", True),
    ("苹果一年回购多少", True),
    ("英特尔的债务为什么增加", True),
    # 问的是生意、看法，不是哪一期的一个数。
    ("开市客为什么这么赚钱", False),
    ("腾讯靠什么赚钱", False),
    ("茅台为什么不降价", False),
    ("苹果的护城河是什么", False),
])
def test_a_question_about_a_reported_number(question, number):
    assert asks_a_number(question) is number


def groups(*words: str):
    return named([(1.0, [word]) for word in words])


def test_a_share_that_is_not_given_is_looked_for_as_the_sales():
    said = [forms[0] for _weight, forms in sold(groups("直销", "占比"))]
    assert said == ["直销", "收入"]
    # 已经问了哪个数的，不再添收入。
    assert [forms[0] for _weight, forms in sold(groups("广告", "利润", "占比"))] == ["广告", "利润"]
    assert not sold(groups("直销", "收入")) and not sold(groups("收入", "占比"))


def test_a_figure_that_is_not_given_leaves_the_business():
    assert [forms[0] for _weight, forms in things(groups("云", "毛利率"))] == ["云"]
    assert [forms[0] for _weight, forms in things(groups("先进制程", "占比"))] == ["先进制程"]
    # 只问了数的，没有别的可找；没问数的，照原样找过了。
    assert not things(groups("收入", "毛利率")) and not things(groups("外卖", "骑手"))
