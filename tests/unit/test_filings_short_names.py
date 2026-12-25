"""公司自己起的简称：一句里有哪几个，全称的几个词认不认得出来。公司和分部都是编的。"""

import pytest

from researchlib.filings.short_names import bare, in_full, note, used


def test_which_words_are_short_names():
    said = ["Our UoS segment buys TPUs; AI-driven R&D grew.", "UoS and ESMB sell iPhone cases, CoWoS and EPYC."]
    assert used(said) == ["UoS", "TPU", "R&D", "ESMB", "CoWoS", "EPYC"]
    assert used(["All umbrellas are sold in Q3.", "雨伞收入增长 5%。"]) == []


@pytest.mark.parametrize(("short", "text", "full"), [
    ("UoS", "for two segments: Umbrellas of Sorts", "Umbrellas of Sorts"),
    ("RCAI", "partners. In our Rain Center and AI", "Rain Center and AI"),
    ("UWM", "the Shop and Umbrella & Wind Management", "Umbrella & Wind Management"),
    ("QCT", "Quiet Cape Technologies", "Quiet Cape Technologies"),
    ("DSRT", "to our drying, sewing, repair and trimming", "drying, sewing, repair and trimming"),
    # 括号前面的几个词凑不出这几个字母，就不是它的全称。
    ("UoS", "income before taxes", ""),
    ("AI", "", ""),
])
def test_the_full_name_ends_where_the_bracket_opens(short, text, full):
    assert in_full(short, text) == full


def test_a_short_name_with_its_chinese_name_is_not_bare():
    source = "UoS earns a fee, and RCAI sells GPUs."
    assert bare(["UoS", "RCAI"], source, "雨具分部（UoS）抽一笔，UoS 之外 RCAI 卖 GPU。") == ["RCAI"]
    assert bare(["UoS"], source, "雨具分部抽一笔。") == [] and bare(["UoS"], "All of it.", "UoS 的全部。") == []


def test_nothing_is_said_when_there_is_nothing_to_explain():
    assert note({}) == "" and "UoS 是 Umbrellas of Sorts；RCAI 是 Rain Center and AI。" in note(
        {"UoS": "Umbrellas of Sorts", "RCAI": "Rain Center and AI"})
