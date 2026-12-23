"""问题里点了哪个人，库里怎么称呼这个人，一段话是不是他本人在说。"""

import pytest

from researchlib import people


def test_every_name_leads_to_the_same_person_and_the_one_typed_comes_first():
    start, end, names = people.named("贝佐斯怎么开会")[0]
    assert (start, end) == (0, 3) and names[0] == "贝佐斯" and {"贝索斯", "Bezos"} <= set(names)
    assert people.named("How bezos runs a meeting")[0][2][0] == "Bezos"
    # 长的叫法整个认，不从中间认出别的人。
    assert people.named("大道无形我有型怎么看茅台")[0][:2] == (0, 7)
    assert [names[0] for _start, _end, names in people.named("老巴和芒格")] == ["老巴", "芒格"]
    assert people.named("王兴兴的机器人")[0][2] == ["王兴兴"] and people.named("王兴的外卖")[0][2] == ["王兴", "兴哥"]
    # 连名带姓写的，前面那几个字也算人名，不当成另一个要找的词。
    for text in ("沃伦·巴菲特", "Jeff Bezos", "比尔盖茨", "沃伦 巴菲特"):
        assert people.named(text)[0][:2] == (0, len(text)), text


def test_words_that_only_contain_a_name_are_left_alone():
    # 奥特曼是阿尔特曼的一种写法，单写时多半是动画。
    for text in ("大道至简", "老黄历", "Altmann 的论文", "段落", "渠道库存", "奥特曼卡牌", "赵一鸣零食"):
        assert people.named(text) == [], text
    assert "奥特曼" in people.named("阿尔特曼")[0][2]


def test_no_name_belongs_to_two_people():
    names = [name.lower() for called in people.CALLED for name in called] + [name.lower() for name in people.KNOWN]
    assert len(names) == len(set(names))


@pytest.mark.parametrize(("text", "words"), [
    ("网友：贵不贵？\n段永平：先看懂再说。\n网友：谢谢", "先看懂再说。"),
    ("“便宜不是理由，\n看得懂才是。” ——段永平\n下面说说渠道。", "“便宜不是理由，\n看得懂才是。” "),
    ("“他管这叫“慢慢来”，没有别的。”—— 沃伦·巴菲特", "“他管这叫“慢慢来”，没有别的。”"),
    ("我问过他。阿段说他没看懂。", "他没看懂。"), ("老巴 认为价钱其次。", "价钱其次。"),
    ("我昨天读完了段永平的访谈。", ""), ("段永平买了一些，巴菲特没有。", ""), ("主持人：段总好。", ""),
    ("几个人都买了：王小明、李四——还有段永平。", ""),
])
def test_finds_what_the_person_himself_said(text, words):
    names = [name for called in people.CALLED[:2] for name in called]
    assert people.spoken(names)(text) == words
