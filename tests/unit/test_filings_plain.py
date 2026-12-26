"""读者的大白话换成财报里的叫法。"""

import pytest

from researchlib.filings.plain import asks_a_number, delivered, narrower, reported, sold, subject, things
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
    ("现金够不够还债", "净现金"),
    ("账上的钱能不能还清债务", "净现金"),
    ("现金减有息负债", "净现金"),
    ("净债务是多少", "净现金 是多少"),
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
    ("最大的客户", "前五名客户"),
    ("大客户占比", "前五名客户"),
    ("第一大客户", "前五名客户"),
    ("有多少股东", "股东总数"),
    ("裁了多少人", "裁员"),
    ("汽车还亏吗", "汽车 利润"),
    ("理财规模", "理财余额"),
    ("点位数量", "媒体数量"),
    ("被欧盟罚了多少钱", "被欧盟 罚款"),
    ("芯片法案补贴", "政府补助"),
    ("单车毛利", "汽车毛利率"),
    ("手机单价", "手机平均售价"),
    ("高端机", "高端手机"),
    ("5G用户", "5G客户"),
    ("抽成", "佣金"),
    ("海外建厂", "海外工厂"),
    ("买了多少股票", "购买股票"),
    ("卖了多少钱的股票", "出售股票"),
    # 「四季度指引」写在三季报里，不去找四季报。
    ("下季度指引", "展望"),
    ("四季度交付指引", "交付展望"),
    ("业绩展望", "展望"),
    # 没说辆、台的，看卖的是什么；后面跟着「钱」的问的是收入。
    ("汽车卖了多少", "汽车 交付量"), ("手机卖了多少", "手机 出货量"), ("手机卖了多少钱", "手机 收入"),
    ("云占多少市场份额", "云 市场份额"), ("游戏占多少", "游戏 占比"),
    # 按瓶、双、吨数的是销量；没说单位、说了卖的是车的，也是问交付了多少。
    ("卖了多少瓶", "销量"), ("卖多少双鞋", "销量 鞋"), ("卖了多少亿杯", "销量"), ("生产多少吨", "产量"),
    ("生产多少辆车", "产量"), ("卖了多少车", "交付量"), ("卖了多少新车", "交付量"), ("卖多少手机", "出货量"),
    ("卖了多少车险", "卖了多少车险"), ("卖了多少车位", "卖了多少车位"),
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
    ("净负债率", "净负债率"),
    ("经营现金流够不够还债", "经营现金流够不够还债"),
    ("企业管治指引", "企业管治指引"),
    ("最大的客户群", "最大的客户群"),
    ("高端机型", "高端机型"),
    ("共享单车利润", "共享单车利润"),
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
    ("台积电下季度的指引是多少", True),
    ("安踏三季度的流水", True),
    ("茅台一年的产量", True),
    # 问的是生意、看法，不是哪一期的一个数。
    ("开市客为什么这么赚钱", False),
    ("腾讯靠什么赚钱", False),
    ("茅台为什么不降价", False),
    ("苹果的护城河是什么", False),
    ("比亚迪的流水线", False),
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


@pytest.mark.parametrize(("words", "instead"), [
    # 蔚来只写交付了多少，小米只写手机出货多少。
    (["销量"], [("交付量", "出货量")]), (["手机", "销量"], [("交付量", "出货量"), "手机"]),
    # 「新车交付量达到 100,975 辆」，没写「汽车」两个字。
    (["汽车", "销量"], [("交付量",)]), (["汽车", "交付量"], [("交付量",)]),
    # 问的就是交付量、出货量的，没有别的说法可换；问的是别的数。
    (["交付量"], []), (["手机", "出货量"], []), (["汽车", "收入"], []), (["茅台酒", "价格"], []),
])
def test_how_many_were_sold_may_be_told_as_deliveries(words, instead):
    assert [forms if isinstance(forms, tuple) else forms[0] for _weight, forms in delivered(groups(*words))] == instead


def test_a_figure_that_is_not_given_leaves_the_business():
    assert [forms[0] for _weight, forms in things(groups("云", "毛利率"))] == ["云"]
    assert [forms[0] for _weight, forms in things(groups("先进制程", "占比"))] == ["先进制程"]
    # 只问了数的，没有别的可找；没问数的，照原样找过了。
    assert not things(groups("收入", "毛利率")) and not things(groups("外卖", "骑手"))


def test_what_is_being_done_is_not_what_it_is_done_to():
    """「渠道改革」「自研芯片进展」，没有一句写全的，看它怎么讲渠道、芯片。"""
    assert [forms[0] for _weight, forms in subject(groups("渠道", "改革"))] == ["渠道"]
    assert [forms[0] for _weight, forms in subject(groups("自研", "芯片", "进展"))] == ["芯片"]
    assert not subject(groups("渠道", "收入")) and not subject(groups("改革"))


@pytest.mark.parametrize(("asked", "body", "kept"), [
    # 哪儿都没写过「社保」，看它怎么讲骑手。
    ({"骑手": 5.8, "社保": 6.8}, "我们为骑手缴纳了养老保险。", ["骑手"]),
    # 都写过，没有一句写全的，先看说在前面的那一样。
    ({"外卖": 4.6, "补贴": 4.3}, "外卖的亏损收窄。\n家电以旧换新有补贴。", ["外卖"]),
    # 剩下的到处都写，看不出在讲什么；剩下的太少。
    ({"海外": 4.0, "工厂": 4.1}, "海外收入增长。\n工厂开工。", None),
    ({"外卖": 4.6, "骑手": 5.8, "社保": 6.8}, "外卖的亏损收窄。", None),
    # 问哪个数、有多少的，少一个字就是另一个数。
    ({"骑手": 5.8, "毛利率": 4.5}, "骑手的人数增加。", None),
    ({"骑手": 5.8, "数量": 5.8}, "骑手的保障。", None),
    ({"骑手": 3.4, "人数": 5.1}, "研发人数占三成。", None),
])
def test_fewer_words_when_no_line_has_them_all(asked, body, kept):
    found = narrower(
        named([(weight, [word]) for word, weight in asked.items()]), "".join(asked), [[{"body": body}]])
    assert next(([forms[0] for _weight, forms in one] for one in found), None) == kept
