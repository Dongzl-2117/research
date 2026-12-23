"""同一个人的几种叫法。"""

from researchlib import people


def test_every_name_leads_to_the_same_person_and_the_one_typed_comes_first():
    start, end, names = people.named("贝佐斯怎么开会")[0]
    assert (start, end) == (0, 3) and names[0] == "贝佐斯" and {"贝索斯", "Bezos"} <= set(names)
    assert people.named("How bezos runs a meeting")[0][2][0] == "Bezos"
    # 长的叫法整个认，不从中间认出别的人。
    assert people.named("大道无形我有型怎么看茅台")[0][:2] == (0, 7)
    assert [names[0] for _start, _end, names in people.named("老巴和芒格")] == ["老巴", "芒格"]


def test_words_that_only_contain_a_name_are_left_alone():
    for text in ("大道至简", "老黄历", "Altmann 的论文", "段落", "渠道库存"):
        assert people.named(text) == [], text


def test_no_name_belongs_to_two_people():
    names = [name.lower() for called in people.CALLED for name in called]
    assert len(names) == len(set(names))
