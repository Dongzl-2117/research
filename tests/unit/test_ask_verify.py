"""写完以后拿原文逐句再对一遍：编号怎么写，交回来的哪些收、哪些不收（ask_verify）。"""

from researchlib import ask_quotes as quotes
from researchlib import ask_verify as verify

PASSAGES = [
    {
        "n": 1, "author": "方伟", "date": "2025-03-02", "title": "仓储店的账",
        "text": "开市客的毛利率只有 11%，运营费用率 9%。会员费一年收 46 亿美元，几乎全是利润。",
    },
    {
        "n": 2, "author": "方伟", "date": "2025-05-01", "title": "谁抢谁的生意",
        "text": "仓储店对大卖场的冲击，比对便利店大得多。北美续费率 92.7%。",
    },
]
AUTHORS = {"方伟"}
ANSWER = (
    "开市客毛利率 11%[1「开市客的毛利率只有 11%，运营费用率 9%」]，费用率 9%[1]。一家店放 5200 种商品[1]。\n\n"
    "## 对手\n仓储店的冲击比便利店大[2]。\n\n"
    "| 年份 | 续费率 |\n|---|---|\n| 2025 | 92.7%[2] |\n\n"
    "## 接着问\n- 会员费还能涨多少"
)


def _numbered(answer=ANSWER):
    _text, issues = quotes.review(answer, PASSAGES, AUTHORS)
    return verify.numbered(answer, issues)


def _apply(fixes, answer=ANSWER):
    _text, units = _numbered(answer)
    return verify.apply(answer, units, {n: (new, "对不上") for n, new in fixes.items()}, PASSAGES, AUTHORS)


def test_every_sentence_gets_a_number_and_what_the_rules_found():
    text, units = _numbered()
    assert "<1> 开市客毛利率 11%[1「" in text
    assert "<2> 一家店放 5200 种商品[1]。（程序查到：数字 5200 在标的出处里找不到）" in text
    # 小标题、表头下面那道线、接着问不编号，表格一行算一句。
    assert "\n## 对手\n<3> 仓储店的冲击比便利店大[2]。" in text
    assert "<4> | 年份 | 续费率 |\n|---|---|\n<5> | 2025 | 92.7%[2] |" in text
    assert text.endswith("## 接着问\n- 会员费还能涨多少") and len(units) == 5


def test_what_the_rules_only_suspect_is_told_apart_from_what_they_know():
    text, _units = _numbered("## 为什么便宜\n毛利率 11%[1]。")
    assert text.startswith("<1> ## 为什么便宜（程序要求：小标题换成名词")
    # 数字找不到，可能是换了写法；式子算错、写法不合要求，是一定的。
    text, units = _numbered("一家店放 5200 种商品，不是便宜而是省事，每 100 元剩 3 元[1][算：11%-9%=3%]。")
    assert "（程序查到：数字 5200 在标的出处里找不到）（程序要求：式子「11%-9%=3%」算错了" in text
    assert units[0]["doubt"] == ["数字 5200 在标的出处里找不到"]


def test_replies_are_read_with_or_without_the_reason():
    reply = (
        '好的：\n{"3": {"错": "调了个儿", "改": "<3> 冲击比对便利店大[2]。"}, "2": "少一句[1]。",'
        ' "9": "没有这一句", "x": "?", "4": {"对得上": "[2] 写的就是 92.7%"}, "5": {"对得上": " "}}'
    )
    assert verify.parse(reply, 5) == (
        {3: ("冲击比对便利店大[2]。", "调了个儿"), 2: ("少一句[1]。", "")}, {4: "[2] 写的就是 92.7%"},
    )
    assert verify.parse("{}", 5) == ({}, {})
    assert verify.parse("都对得上", 5) is None and verify.parse('{"1": ', 5) is None
    # 原话里没转义的引号、字符串里直接换行的，照样读得出来。
    loose = '{"1": {"错": "多了"很"字", "改": "便宜[1]。\n"}}'
    assert verify.parse(loose, 5) == ({1: ("便宜[1]。", '多了"很"字')}, {})
    # 写在句子后面的毛病一起抄回来的去掉，里面自己有括号也一样。
    copied = '{"1": "四季度赚了钱[1]。（程序查到：2021 年四季度比标的出处（2021-02-02）还晚）（程序要求：去掉破折号）"}'
    assert verify.parse(copied, 5) == ({1: ("四季度赚了钱[1]。", "")}, {})


def test_a_suspicion_the_model_clears_is_dropped_and_logged():
    answer = "一家店放五千多种，算 5200 种[1]。费用率 8%[1]。每 100 元剩 3 元[1][算：11%-9%=3%]。"
    _text, issues = quotes.review(answer, PASSAGES, AUTHORS)
    _text, units = verify.numbered(answer, issues)
    assert [bool(unit["doubt"]) for unit in units] == [True, True, False] and len(issues) == 3
    fine = {1: "[1] 写的是五千多种", 3: "算过了", 2: "[1] 写的是 9%"}
    texts, log = verify.settled(units, {2: ("费用率 8% 上下[1]。", "")}, {1: fine[1], 2: fine[2], 3: fine[3]})
    # 式子算错的不归它说了算；同一句还改了别处的，改好的那句也算。
    assert texts == {"一家店放五千多种，算 5200 种。", "费用率 8%。", "费用率 8% 上下。"}
    assert [(item["why"], item["doubt"]) for item in log] == [
        (fine[1], ["数字 5200 在标的出处里找不到"]), (fine[2], ["数字 8% 在标的出处里找不到"]),
    ]
    [left] = verify.unsettled(issues, texts)
    assert left["sentence"].startswith("每 100 元剩 3 元") and verify.unsettled(issues, set()) == issues


def test_other_faults_in_a_cleared_sentence_still_count():
    answer = "一家店放 5200 种商品，不是便宜，而是省事[1]。"
    _text, issues = quotes.review(answer, PASSAGES, AUTHORS)
    [left] = verify.unsettled(issues, {"一家店放 5200 种商品，不是便宜，而是省事。"})
    assert left["wrong"] == left["doubt"] == [] and len(left["problems"]) == 1


def test_fixes_go_back_in_place_and_are_logged():
    answer, log = _apply({3: "仓储店对大卖场的冲击比对便利店大[2]。", 2: "", 5: "| 2025 年 | 92.7%[2] |"})
    assert "\n仓储店对大卖场的冲击比对便利店大[2]。\n" in answer and "5200" not in answer
    assert "| 2025 年 | 92.7%[2] |" in answer and answer.endswith("- 会员费还能涨多少")
    assert [item["now"] for item in log] == ["", "仓储店对大卖场的冲击比对便利店大[2]。", "| 2025 年 | 92.7%[2] |"]
    assert log[1] == {
        "was": "仓储店的冲击比便利店大[2]。", "now": "仓储店对大卖场的冲击比对便利店大[2]。", "why": "对不上",
    }


def test_fixes_that_lose_or_invent_something_are_refused():
    for number, new in (
        (1, "开市客毛利率 11%，费用率 9%[1]。"),  # 丢了原话
        (3, "仓储店对大卖场的冲击比对便利店大。"),  # 丢了出处
        (3, "仓储店对大卖场的冲击是便利店的 3 倍[2]。"),  # 添了资料里没有的数
        (3, "仓储店对大卖场的冲击比对便利店大[2]。" + "这一句越写越长，把别的事也写进来了。" * 4),
        (5, "| 2025 | 92.7%[2] | 多一格 |"),
        (5, ""),
    ):
        assert _apply({number: new}) == (ANSWER, []), new


def test_quotes_in_a_fix_are_matched_against_the_library_first():
    # 少个空格、少个标点不算对不上，换成库里的原字，收尾的句号也补上。
    answer, log = _apply({1: "开市客毛利率只有 11%[1「开市客的毛利率只有11%运营费用率9%」]，费用率 9%[1]。"})
    assert "毛利率只有 11%[1「开市客的毛利率只有 11%，运营费用率 9%。」]" in answer and len(log) == 1


def test_an_item_of_a_list_keeps_its_bullet():
    answer = "两笔账：\n\n- 毛利率 12%[1]。\n- 会员费 46 亿美元[1]。"
    for new in ("毛利率 11%[1]。", "- 毛利率 11%[1]。"):
        assert _apply({2: new}, answer)[0] == "两笔账：\n\n- 毛利率 11%[1]。\n- 会员费 46 亿美元[1]。"
    assert _apply({3: ""}, answer)[0] == "两笔账：\n\n- 毛利率 12%[1]。\n"
