"""公司页上作者的英文原话配中文：在站内译文的那一段里挑出对应的一句。句子都是编的。"""

from researchlib import quote_chinese as qc
from researchlib.company_brief import evidence_lines

STORE = (
    "<p>The store sells four thousand items. Its rival sells forty thousand, and buyers there spend their days on"
    " shelves. Fewer items mean larger orders, and larger orders mean lower prices.</p>",
    "<p>这家店只卖四千种商品。对手卖四万种，那边的采购整天在管货架。品种少，每一样的订单就大，进价就低。</p>",
)


def test_the_sentence_with_the_quote_is_picked_by_its_place_in_the_paragraph():
    assert qc.chinese_of("The store sells four thousand items.", [STORE]) == "这家店只卖四千种商品。"
    # 原话常是半句，引号、破折号和文章里的写法也常不一样；给的是中文整句。
    assert qc.chinese_of("larger orders mean “lower prices”", [("<p>别的一段</p>", "<p>别的一段</p>"), STORE]) == (
        "品种少，每一样的订单就大，进价就低。"
    )
    # 跨两句的两句都给。
    assert qc.chinese_of("sells four thousand items. Its rival sells forty thousand", [STORE]) == (
        "这家店只卖四千种商品。对手卖四万种，那边的采购整天在管货架。"
    )


def test_a_long_sentence_split_by_the_translator_gives_only_the_part_that_was_quoted():
    source = (
        "<p>Membership fees cover almost all of the overhead, which is why the company can sell a television at cost"
        " and still make money, and which is also why it never needs to advertise on television at all.</p>"
    )
    target = "<p>会员费几乎盖住了全部日常开支。所以它能按进价卖电视，照样赚钱。也正因为这样，它从来不用打广告。</p>"
    assert qc.chinese_of("it never needs to advertise on television at all", [(source, target)]) == (
        "也正因为这样，它从来不用打广告。"
    )
    assert qc.chinese_of("Membership fees cover almost all of the overhead", [(source, target)]) == (
        "会员费几乎盖住了全部日常开支。"
    )


def test_sentences_end_where_a_reader_would_say_they_end():
    # 「terms.」「cost.」不是缩写（译制切长段的那个函数会当成 Ms.、St.）；「Inc.」「vs.」「Tim D.」后面不算另一句。
    assert qc._sentences("They agreed on terms. Its rival cut the cost. Then it left.") == [
        "They agreed on terms.", "Its rival cut the cost.", "Then it left.",
    ]
    assert qc._sentences("Mr. Li of Big Co. Ltd. sold 3.5 million. Tim D. Li did not.") == [
        "Mr. Li of Big Co. Ltd. sold 3.5 million.", "Tim D. Li did not.",
    ]
    # 括号里的叹号后面还有逗号，这一句没完。
    assert qc._sentences("收入涨了（好耶！），但是没用。“真的吗？”对。") == [
        "收入涨了（好耶！），但是没用。", "“真的吗？”", "对。",
    ]
    assert qc._sentences("没有句末") == ["没有句末"]


def test_footnote_numbers_stuck_to_a_full_stop_do_not_shift_the_sentences():
    source = "<p>Nobody expected the plant to open.2 Indeed, the first cars left in March. Sales grew.<sup>3</sup></p>"
    target = "<p>没人料到这座工厂能开工。2 的确，头一批车三月就下线了。销量也涨了。</p>"
    assert qc.chinese_of("the first cars left in March", [(source, target)]) == "的确，头一批车三月就下线了。"
    assert qc.chinese_of("Nobody expected the plant to open.", [(source, target)]) == "没人料到这座工厂能开工。"
    assert qc.chinese_of("Sales grew.", [(source, target)]) == "销量也涨了。"
    # 中文「。25 年前」的 25 是正文里的数，不当成脚注号去掉。
    assert qc._without_notes("It worked.25 Now it does not.", "成了。25 年前不是这样。")[1] == "成了。25 年前不是这样。"


def test_what_cannot_be_matched_stays_empty_so_the_page_shows_only_the_english():
    assert qc.chinese_of("The store sells sofas.", [STORE]) == ""
    assert qc.chinese_of("items", [STORE]) == ""  # 太短，哪一段都有
    untranslated = "<p>Fewer items mean larger orders.</p>"
    assert qc.chinese_of("Fewer items mean larger orders.", [(untranslated, untranslated)]) == ""


def test_a_sentence_without_the_number_in_the_quote_is_not_shown(monkeypatch):
    pair = ("<p>Revenue rose 62 percent. Margins held.</p>", "<p>收入涨了 62%。利润率稳住了。</p>")
    assert qc.chinese_of("Revenue rose 62 percent.", [pair]) == "收入涨了 62%。"
    # 这一段的译文里有 62，挑出来的那一句里没有：挑错了句子。
    monkeypatch.setattr(qc, "_matching", lambda *_: "利润率稳住了。")
    assert qc.chinese_of("Revenue rose 62 percent.", [pair]) == ""


def test_quotes_under_an_argument_carry_their_chinese():
    by_article = {7: {"article_id": 7, "author": "李四", "date": "2026-01-02", "title": "一篇"}}
    lines = evidence_lines(
        ["v7：Fewer items mean larger orders.", "v7：", "v7：品种少。"], by_article, ["品种少，订单就大。", "", ""]
    )
    assert [(line["text"], line["zh"]) for line in lines] == [
        ("Fewer items mean larger orders.", "品种少，订单就大。"),
        ("品种少。", ""),
    ]
    # 没查过中文的照旧。
    assert evidence_lines(["v7：品种少。"], by_article)[0]["zh"] == ""
