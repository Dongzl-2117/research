"""文章里整段引来的几处：引的是谁、前面怎么引出来的、摆出来的哪几行是引的。句子和报纸都是编的。"""

from researchlib import quote_blocks as qb
from researchlib.cited import letters

HOME = "https://rainletter.com/2025/an-interview-with-mary-nelson/"


def _p(text: str) -> str:
    return f"<p>{text}</p>"


# （原文, 译文, 是不是整段引来的）。
PARAGRAPHS = [
    (_p("Umbrellas are a strange business."), _p("伞是一门奇怪的生意。"), False),
    (_p('It never rains twice. From the <a class="x" href="https://www.morning-umbrella.com/1">Morning Umbrella</a>:'),
     _p('雨从不下两次。来自<a href="https://www.morning-umbrella.com/1">《晨伞报》</a>：'), False),
    (_p("Umbrella makers sold half as many units as expected."), _p("制伞商的销量只有预期的一半。"), True),
    (_p("Shares fell by a tenth on Monday."), _p("股价周一跌了一成。"), True),
    (_p("That is not the whole story. The chief executive said on the call:"),
     _p("事情没这么简单。首席执行官在电话会上说："), False),
    (_p("People simply stay at home when it rains."), _p("一下雨，大家干脆待在家里。"), True),
    (_p("I wrote at the time:"), _p("我当时写道："), False),
    (_p("An umbrella is a service, not a product."), _p("伞是一种服务，不是一件产品。"), True),
    (_p("Also relevant is this:"), _p("还有一段也相关："), False),
    (_p("Nobody buys a second umbrella until the first one is lost."), _p("第一把伞没丢，谁也不会买第二把。"), True),
    (_p("So the shop that sells the cheapest umbrella at the station wins."),
     _p("所以在车站卖最便宜那把伞的店赢了。"), False),
]


def _found(wrote=lambda _text: False):
    return qb.blocks(PARAGRAPHS, "rainletter", wrote)


def test_each_quote_keeps_who_it_is_from_and_the_line_that_leads_into_it():
    found = _found()
    assert [(one.label, one.lead) for one in found] == [
        ("文中引自 Morning Umbrella", "来自《晨伞报》："),
        ("文中引自业绩电话会", "首席执行官在电话会上说："),
        ("文中引用", "还有一段也相关："),
    ]
    assert found[0].lead_en == "From the Morning Umbrella:"
    # 挨着的两段算一处，原文、译文都认得出。
    assert letters("股价周一跌了一成") in found[0].said and letters("Shares fell by a tenth") in found[0].said


def test_what_he_wrote_himself_before_is_not_someone_elses():
    assert [one.lead for one in _found(lambda text: "second umbrella" in text)] == [
        "来自《晨伞报》：", "首席执行官在电话会上说："]
    # 在他自己的文章里找得到，那一句的链接指到哪里都一样。
    assert [one.lead for one in _found(lambda text: "half as many units" in text)] == [
        "首席执行官在电话会上说：", "还有一段也相关："]


def test_the_same_sentence_is_known_again():
    said = "Umbrella makers make their money in the week before a storm."
    linked = said.replace("Umbrella makers", "[Umbrella makers](../1.md)")
    # 他引自己以前写的，常去掉开头的几个字；脚注号、数字、链接不算。
    [key] = qb._keys(f"So, in 2026, {said}3 Yes.")
    assert qb._keys(said) == [key] == qb._keys(linked)
    # 太短的、夹在引号里的不拿来认。
    assert qb._keys("Nobody knows why. She said “umbrella makers make their money before a storm” again.") == []


def _credit(*lines: tuple[str, bool]) -> qb.Credit:
    """一行是（字, 先摆出来没有）。"""
    return qb._credit([((text, "" if shown else "rest"),) for text, shown in lines], _found())


def test_a_passage_that_starts_inside_a_quote_says_who_is_talking():
    credit = _credit(("一下雨，大家干脆待在家里。", True), ("所以在车站卖最便宜那把伞的店赢了。", False))
    assert credit == qb.Credit("文中引自业绩电话会", True, frozenset({0}), "首席执行官在电话会上说：")
    # 引的话和他自己的话都摆出来了：只有前一行是引的。
    credit = _credit(("制伞商的销量只有预期的一半。股价周一跌了一成。", True), ("事情没这么简单。", True))
    assert (credit.label, credit.whole, credit.lines) == ("文中引自 Morning Umbrella", False, frozenset({0}))


def test_the_line_that_leads_in_is_not_said_twice():
    credit = _credit(("事情没这么简单。首席执行官在电话会上说：", True), ("一下雨，大家干脆待在家里。", True))
    assert credit == qb.Credit("文中引自业绩电话会", False, frozenset({1}), "")


def test_his_own_words_and_a_hidden_quote_need_no_credit():
    credit = _credit(("伞是一门奇怪的生意。", True), ("制伞商的销量只有预期的一半。", False))
    assert credit == qb.Credit("", False, frozenset({1}), "")
    assert _credit(("伞是一种服务，不是一件产品。", True)) == qb.Credit()


def test_an_original_passage_gets_the_original_line():
    credit = _credit(("People simply stay at home when it rains.", True))
    assert credit.lead == "The chief executive said on the call:"


def test_two_quotes_in_one_passage_name_the_one_that_has_a_name():
    credit = _credit(("第一把伞没丢，谁也不会买第二把。", True), ("制伞商的销量只有预期的一半。", True))
    assert credit.label == "文中引自 Morning Umbrella" and credit.whole
