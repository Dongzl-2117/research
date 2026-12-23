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


def test_words_that_only_contain_a_wording_are_left_alone():
    for text in ("智能体验店", "节日活动", "三月活动", "云服务器", "分红率", "股息率", "OpenAI", "PEG", "PCB"):
        assert wordings.named(text) == [], text


def test_no_wording_belongs_to_two_things():
    names = [name.lower() for same in wordings.SAME for name in same]
    assert len(names) == len(set(names)) and all(len(same) > 1 for same in wordings.SAME)
