"""读者打的几个字，像不像一篇文章的标题。"""

import pytest

from researchlib.by_title import closeness


@pytest.mark.parametrize("typed, title", [
    ("拼多多美团吃京东", "拼多多美团生吃京东"),
    ("做餐饮为什么这么难", "投餐饮为什么这么难？"),
    ("安全边际", "安全边际不是折扣"),
    # 标题里逗开的一截
    ("硬核 PUA", "某某的硬核 PUA，在当打之年，还是要走出去"),
    ("五名高管辞职", "独家|最难捱的一夜：五名高管闪电辞职内幕"),
    ("beyond iphone", "Beyond the iPhone"),
    ("ＡＩ 重写高客单价", "AI，重写高客单价生意逻辑"),
])
def test_a_half_remembered_title_is_that_article(typed, title):
    assert closeness(typed, title) > 0


@pytest.mark.parametrize("typed, title", [
    # 问的是一件事，标题只是写到这几个字
    ("腾讯为什么能赚钱", "腾讯赚钱能力有多强"),
    ("加盟模式", "某茶饮今晚上市，先看几个连锁加盟模式的核心数据"),
    ("腾讯 护城河", "美团的护城河堪比腾讯，两家零售公司将在国内外开启十年惨烈的零售战争"),
    # 英文按词对，不按字母对
    ("Thompson 怎么看 TikTok", "TikTok Ban Approaches, Generational Implications, Meta Loophole"),
    ("", "投餐饮为什么这么难？"),
    ("投餐饮为什么这么难", ""),
])
def test_a_question_that_shares_some_words_is_not(typed, title):
    assert closeness(typed, title) == 0


def test_the_whole_title_comes_before_one_part_of_a_longer_one():
    typed = "Beyond the iPhone"
    assert closeness(typed, typed) == 1
    assert 0 < closeness(typed, "Apple’s Shifting Strategy; Beyond the iPhone, Continued") < 1
    assert closeness("我的审美体系（上）", "我的审美体系 (上)") > closeness("我的审美体系（上）", "我的审美体系 (下)")
