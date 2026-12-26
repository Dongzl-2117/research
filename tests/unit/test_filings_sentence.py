"""一句话里问的是哪几样东西。切词照正式库切出来的写，公司名已经换成空格。"""

import pytest

from researchlib.filings import sentence


def pieces(text: str) -> list[tuple[str, str]]:
    return [tuple(one.split("/")) for one in text.split()]


@pytest.mark.parametrize(("said", "cut", "things"), [
    ("   为什么要造这么多邮轮", "为什么/r 要/v 造/v 这么/r 多/a 邮轮/n", ["邮轮"]),
    # 切词标成动词的业务；「有多重要」不找。
    ("游戏对  有多重要", "游戏/v 对/p 有/v 多/a 重要/a", ["游戏"]),
    ("的储能还能做大吗", "的/u 储能/v 还/d 能/v 做/v 大/a 吗/y", ["储能"]),
    ("的产能还能扩多少", "的/u 产能/n 还/d 能/v 扩/v 多少/r", ["产能"]),
    # 先是都写上的，再是认得的一样一样来。
    ("   在中国为什么要找伙伴", "在/p 中国/n 为什么/r 要/v 找/v 伙伴/n", ["中国 伙伴", "中国"]),
    # 一个字的：单独成词的「云」；切碎了的「钠电池」拼回去。
    ("为什么要做云", "为什么/r 要/v 做/v 云/n", ["云"]),
    ("    的钠电池什么时候能用上", "的/u 钠/n 电池/n 什么/r 时候/n 能/v 用/v 上/v", ["钠电池"]),
    # 「资本开支」是一个词，只拿「资本」去找会找到别的。
    ("的资本开支为什么这么高", "的/u 资本/n 开支/n 为什么/r 这么/r 高/a", ["资本开支"]),
    # 「在海外卖得怎么样」没有说外卖，切词把它切成了「海」「外卖」；「推出海外版」没有说出海。
    ("的游戏在海外卖得怎么样", "的/u 游戏/v 在/p 海/n 外卖/v 得/v 怎么样/r", ["游戏 海外", "游戏", "海外"]),
    ("外卖为什么要推出海外版", "外卖/v 为什么/r 要/v 推出/v 海外版/n", ["外卖 海外版", "外卖", "海外"]),
    # 说的是这件事怎么样，不是哪一样东西。
    ("的零售业务前景怎么样", "的/u 零售/v 业务/n 前景/n 怎么样/r", ["零售"]),
])
def test_a_sentence_is_cut_down_to_what_it_asks_about(said, cut, things):
    assert sentence.things(said, pieces(cut)) == things


@pytest.mark.parametrize(("said", "cut"), [
    # 几个关键词，少一个都不行。「储能」里的「能」、「会员」里的「会」、「自动驾驶」切出来的副词，不说明是一句话。
    ("   空调 竞争", "空调/n 竞争/v"), ("   储能 价格", "储能/v 价格/n"), ("   会员 价格", "会员/n 价格/n"),
    ("   自动驾驶 芯片", "自动/d 驾驶/v 芯片/n"),
    # 问的是一个数。
    ("有多少员工", "有/v 多少/r 员工/n"), ("的会员有多少", "的/u 会员/n 有/v 多少/r"),
    ("开了几家店", "开/v 了/u 几/m 家/q 店/n"),
    ("的门店多久能回本", "的/u 门店/n 多久/r 能/v 回本/v"),
    # 没说哪一样。
    ("   以后怎么办", "以后/n 怎么办/r"),
])
def test_keywords_and_counts_are_left_alone(said, cut):
    assert sentence.things(said, pieces(cut)) == []


def test_what_the_company_calls_its_businesses_is_known():
    """挑好的几块业务叫什么（on_subjects），照着认：切碎了的，只写了名字里一截的。"""
    cut = pieces("的/u 光刻/v 机/n 为什么/r 没/d 人/n 能/v 做/v")
    assert sentence.things("的光刻机为什么没人能做", cut) == ["光刻"]
    assert sentence.things("的光刻机为什么没人能做", cut, ["EUV光刻机、光刻系统"])[0] == "光刻机"
    # 单独一个动词的不算：「找」不是「寻找伙伴」那一块业务。
    found = sentence.things("为什么要找伙伴", pieces("为什么/r 要/v 找/v 伙伴/n"), ["找伙伴、找加盟商"])
    assert found[0] == "找伙伴"
    assert sentence.things("为什么要找", pieces("为什么/r 要/v 找/v"), ["找伙伴"]) == []


def test_its_own_products_are_tried_first():
    said, cut = "  收购库卡值不值", pieces("收购/v 库/n 卡/n 值/v 不/d 值/v")
    assert sentence.things(said, cut, ours=[(4, 6)])[1:] == ["库卡"]
    said, cut = "为什么用海鸥云开飞机", pieces("为什么/r 用/p 海鸥/n 云/n 开/v 飞机/n")
    assert sentence.things(said, cut, outside=[(4, 6)])[1:] == ["云", "海鸥"]


def test_buying_is_not_looked_up_without_the_company_that_was_bought():
    """「谷歌为什么收购 Intersect」光拿「收购」去找，找来的是收购另一家。没说是哪一家的，照「收购」找。"""
    cut = pieces("为什么/r 收购/v 海鸥/n")
    assert sentence.things("为什么收购海鸥", cut) == ["收购海鸥"]
    assert sentence.things("为什么收购海鸥", cut, outside=[(5, 7)]) == ["收购海鸥", "海鸥"]
    assert sentence.things("为什么到处收购", pieces("为什么/r 到处/d 收购/v")) == ["收购"]
    # 「股票投资」是一样东西。
    cut = pieces("股票/n 投资/vn 怎么/r 赚钱/v")
    assert sentence.things("股票投资怎么赚钱", cut, ["投资收益"]) == ["股票投资", "投资"]


@pytest.mark.parametrize(("said", "cut"), [
    ("持有多少海鸥石油", "持有/v 多少/r 海鸥/n 石油/n"),
    ("还持有海鸥石油多少股份", "还/d 持有/v 海鸥/n 石油/n 多少/r 股份/n"),
    ("在海鸥石油占多少股", "在/p 海鸥/n 石油/n 占/v 多少/r 股/q"),
    ("  持股 海鸥石油", "持股/vn 海鸥/n 石油/n"),
    ("收购海鸥石油", "收购/v 海鸥/n 石油/n"),
    ("海鸥石油是 的子公司吗", "海鸥/n 石油/n 是/v 的/u 子公司/n 吗/y"),
])
def test_who_it_bought_is_looked_up_by_name(said, cut):
    """问买下、入股了哪一家的，不是一句话、问的是一个数，也就找那一家；挑好的几块业务里有它的一样。"""
    start = said.index("海鸥石油")
    assert sentence.things(said, pieces(cut), outside=[(start, start + 4)]) == ["海鸥石油"]
    assert sentence.things(said, pieces(cut), ["海鸥石油、入股"]) == ["海鸥石油"]
    assert sentence.on_a_deal(said.replace("海鸥石油", " "))


@pytest.mark.parametrize("rest", ["", "  ", "多少", "的利润", "收购 以后呢", "为什么收购", "投资回报", "股价"])
def test_other_questions_are_not_about_a_deal(rest):
    assert not sentence.on_a_deal(rest)


def test_a_part_of_a_product_name_is_not_what_is_asked_about():
    """「茶π怎么样」问的不是茶；「星火云」是一种云。"""
    cut = pieces("茶/n π/x 怎么样/r")
    assert sentence.things("茶π怎么样", cut) == ["茶"] and sentence.things("茶π怎么样", cut, ours=[(0, 2)]) == ["茶π"]
    cut = pieces("星火/n 云/n 怎么样/r")
    assert sentence.things("星火云怎么样", cut, ours=[(0, 3)]) == ["星火云", "云"]


@pytest.mark.parametrize(("said", "cut", "things"), [
    # 「贵」：先看公司怎么讲贵，再看它怎么讲涨价、定价、凭什么赢；「凭什么卖这么贵」先看凭什么。
    ("  为什么这么贵", "为什么/r 这么/r 贵/a", ["贵", "涨价", "定价", "护城河"]),
    ("  凭什么卖这么贵", "凭/v 什么/r 卖/v 这么/r 贵/a", ["贵", "护城河", "涨价", "定价"]),
    # 价格在动的。财报里的「跌价」说的是存货跌价准备。
    ("的批价为什么跌", "的/u 批价/n 为什么/r 跌/v", ["批价", "降价", "定价"]),
    ("的价格会不会一直涨", "的/u 价格/n 会/v 不/d 会/v 一直/d 涨/v", ["价格", "涨价", "定价"]),
    # 照字写着定价、涨价的，在别的词前面。
    ("的乐园为什么老是涨价", "的/u 乐园/n 为什么/r 老是/d 涨价/v", ["乐园 涨价", "涨价", "定价"]),
    # 问的是股价、估值，不去找它怎么定价。
    ("的股价为什么这么贵", "的/u 股价/n 为什么/r 这么/r 贵/a", ["股价"]),
])
def test_a_price_is_looked_up_the_way_the_company_writes_about_it(said, cut, things):
    assert sentence.things(said, pieces(cut)) == things
    assert sentence.asks_price(said) is ("股价" not in said)


@pytest.mark.parametrize(("said", "cut", "things"), [
    ("  多少钱一个月", "多少/r 钱/n 一个/m 月/n", ["价格", "定价"]),
    ("   会员一年多少钱", "会员/n 一/m 年/q 多少/r 钱/n", ["会员", "价格", "定价"]),
    ("   会员费多少钱", "会员费/n 多少/r 钱/n", ["会员费", "会员", "价格", "定价"]),
    ("    一个多少钱", "一个/m 多少/r 钱/n", ["价格", "定价"]),
    # 公司怎么给别的东西定价，答不上学习机卖多少钱。
    ("   学习机卖多少钱", "学习机/n 卖/v 多少/r 钱/n", ["学习机"]),
])
def test_how_much_it_costs_is_looked_up_under_the_thing_first(said, cut, things):
    assert sentence.things(said, pieces(cut), ["会员费、会员"]) == things
    assert sentence.asks_price(said)


def test_how_much_a_product_costs_is_not_answered_with_how_others_are_priced():
    cut = pieces("积木城/n 卖/v 多少/r 钱/n")
    assert sentence.things("积木城卖多少钱", cut, ours=[(0, 3)]) == ["积木城"]


@pytest.mark.parametrize("said", [
    "一年赚多少钱", "一个月能赚多少钱", "花了多少钱", "一共多少钱", "一年烧多少钱", "研发费多少钱"])
def test_how_much_it_makes_or_spends_is_not_a_price(said):
    assert not sentence.asks_price(said)


def test_a_dearer_product_is_looked_up_before_the_price():
    """「积木城为什么能涨价」靠的是积木城有什么，「积木城为什么降价」先看公司怎么讲降价。"""
    cut = pieces("积木/n 城/n 为什么/r 能/v 涨价/v")
    assert sentence.things("积木城为什么能涨价", cut, ours=[(0, 3)]) == ["积木城 涨价", "积木城", "涨价", "定价"]
    cut = pieces("积木/n 城/n 为什么/r 降价/v")
    assert sentence.things("积木城为什么降价", cut, ours=[(0, 3)]) == ["积木城 降价", "降价", "定价", "积木城"]


def test_asking_about_its_rivals_or_its_moat_is_kept():
    """「理想和蔚来的护城河」里的理想不是认得的公司：先一起找，再只找护城河。"""
    said, cut = "理想和  的护城河", pieces("理想/n 和/c 的/u 护城河/n")
    assert sentence.things(said, cut, subject=[(6, 9)])[:2] == ["理想 护城河", "护城河"]


WORTH = ["回本、AI投资的回报、数据中心的回报", "资本开支、AI的投资、数据中心的投资", "云"]


@pytest.mark.parametrize(("said", "cut", "things"), [
    ("花这么多钱建数据中心能赚回来吗", "花/v 这么/r 多/a 钱/n 建/v 数据中心/n 能/v 赚/v 回来/v 吗/y",
     ["数据中心 回报", "数据中心 投资", "数据中心"]),
    ("的AI投入什么时候能赚回来", "的/u AI/n 投入/v 什么/r 时候/n 能/v 赚/v 回来/v", ["AI 回报", "AI 投资", "AI"]),
    ("为什么花这么多钱建数据中心", "为什么/r 花/v 这么/r 多/a 钱/n 建/v 数据中心/n", ["数据中心 投资", "数据中心"]),
    ("的资本开支为什么这么高", "的/u 资本/n 开支/n 为什么/r 这么/r 高/a", ["资本开支 投资", "资本开支"]),
    # 别的东西照样先这么找，小标题里没有的找不到，再找它自己。
    ("为什么花这么多钱做汽车", "为什么/r 花/v 这么/r 多/a 钱/n 做/v 汽车/n", ["汽车 投资", "汽车"]),
    # 没问花的钱。
    ("为什么要建数据中心", "为什么/r 要/v 建/v 数据中心/n", ["数据中心"]),
])
def test_whether_the_money_comes_back_is_looked_up_where_they_talk_about_it(said, cut, things):
    """替这家公司挑过讲回报、讲这笔投资的那一处，先找它；没挑过的公司照旧，「回本」会找到「购回本公司股份」。"""
    assert sentence.things(said, pieces(cut), WORTH) == things
    assert sentence.things(said, pieces(cut), ["云"]) == things[-1:]


def test_what_all_the_money_is_for_is_looked_up_by_itself():
    """没说花在哪一样上的：找「回本」「资本开支」。"""
    said, cut = "花这么多钱能赚回来吗", pieces("花/v 这么/r 多/a 钱/n 能/v 赚/v 回来/v 吗/y")
    assert sentence.things(said, cut, WORTH) == ["回本", "资本开支"]
    assert sentence.things("为什么花这么多钱", pieces("为什么/r 花/v 这么/r 多/a 钱/n"), WORTH) == ["资本开支"]
    # 「回本」也是那一处的名字：不和别的词一起再找一遍。
    said, cut = "的AI投入什么时候能回本", pieces("的/u AI/n 投入/v 什么/r 时候/n 能/v 回本/v")
    assert sentence.things(said, cut, WORTH)[:3] == ["AI 回报", "AI 投资", "AI 回本"]
