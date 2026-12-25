"""一样东西的几种叫法：读者写了哪一种，还有哪几种。"""

from researchlib import wordings


def _said(text):
    return [(text[start:end], names) for start, end, names in wordings.named(text)]


def test_every_wording_leads_to_the_same_thing_and_the_one_typed_comes_first():
    assert _said("安卓手机") == [("安卓", ["安卓", "Android"])]
    # 大小写不管，按表里的写法记。
    assert _said("为什么 android 不赚钱") == [("android", ["Android", "安卓"])]
    assert _said("app store 的抽成") == [("app store", ["App Store", "应用商店"])]
    assert [names[0] for _text, names in _said("AI大模型的市盈率")] == ["AI", "大模型", "市盈率"]
    # 写着「日活跃用户」就写着「日活」，不另列一种，免得一处数成两处。
    assert _said("日活") == [("日活", ["日活", "DAU"])]
    assert _said("日活跃用户数") == [("日活跃用户数", ["日活跃用户数", "日活", "DAU"])]
    # 中间空不空格都算。
    assert _said("双11大促") == [("双11", ["双11", "双十一", "双 11"])]
    assert _said("双 11 大促")[0][1][0] == "双 11"
    assert _said("腾讯Q3利润") == [("Q3", ["Q3", "三季度", "3季度", "3 季度"])]
    assert _said("第三季度利润") == [("三季度", ["三季度", "Q3", "3季度", "3 季度"])]
    assert _said("生成式AI的影响") == [("生成式AI", ["生成式AI", "生成式 AI", "生成式人工智能", "AIGC"])]
    assert _said("什么是坏生意")[0][1][:3] == ["坏生意", "差生意", "烂生意"]


def test_a_nickname_leads_to_the_plain_way_of_saying_it_but_not_back():
    """打「苹果税」的，写「App Store 抽成」的也要；打「App Store 抽成」的拆成两个词找，两个词没挨着写的也算。"""
    [(typed, names)] = _said("苹果税合理吗")
    assert typed == names[0] == "苹果税" and {"App Store 抽成", "30%的抽成"} <= set(names)
    assert _said("App Store 抽成合理吗") == [("App Store", ["App Store", "应用商店"])]
    assert wordings.named("30%的抽成合理吗") == wordings.named("苹果抽成") == []


def test_what_is_said_aloud_leads_to_what_is_written_but_not_back():
    """嘴上说「挣钱」「亏钱」「补仓」，写文章的多半写「赚钱」「亏损」「加仓」。反过来不找：「赚钱」已经到处都是。"""
    assert [_said(f"美团怎么{word}")[0][1] for word in ("挣钱", "亏钱", "补仓")] == [
        ["挣钱", "赚钱"], ["亏钱", "亏损"], ["补仓", "加仓"]]
    assert wordings.named("美团怎么赚钱") == wordings.named("美团的亏损") == wordings.named("什么时候加仓") == []


def test_the_sums_of_one_order_or_one_shop_are_looked_for_as_they_are_written():
    """写数的段落多半写「单均利润」「单店年销」「单车毛利」。反过来不换：「一家店」到处都是。"""
    assert _said("外卖一单赚多少") == [("一单", ["一单", "每单", "单均", "单票"])]
    assert _said("每单利润") == [("每单", ["每单", "单均", "每一单", "单票"])]
    assert wordings.named("单票利润") == []  # 只有快递这么说，搜它的不找外卖、打车的「单均」
    [(_typed, shop)] = _said("开一家店多久回本")
    assert shop[0] == "一家店" and {"单店", "每家店"} <= set(shop) and "一家店" not in _said("单店模型")[0][1]
    assert "单车毛利" in _said("卖一辆车赚多少")[0][1] and wordings.named("共享单车") == []
    assert wordings.named("做成了一单生意") == wordings.named("分一杯羹") == []


def test_words_that_only_contain_a_wording_are_left_alone():
    for text in ("智能体验店", "节日活动", "三月活动", "云服务器", "分红率", "股息率", "OpenAI", "PEG", "PCB",
                 "卖空调的店", "做空间设计", "第一批价格", "这是不是一门好生意"):
        assert wordings.named(text) == [], text


def test_words_better_found_apart_are_not_joined():
    for text in ("美团的商业模式", "推荐算法", "房产中介的护城河", "现金流折现怎么算", "反托拉斯", "智能眼镜"):
        assert wordings.named(text) == [], text


def test_no_wording_belongs_to_two_things():
    names = [name.lower() for same in wordings.SAME for name in same]
    names += [same[0].lower() for same in wordings.NICKNAMES]
    assert len(names) == len(set(names)) and all(len(same) > 1 for same in (*wordings.SAME, *wordings.NICKNAMES))
