"""问题里点了哪个人，库里怎么称呼这个人，一段话是不是他本人在说。"""

import pytest

from researchlib import people, query_words


def test_every_name_leads_to_the_same_person_and_the_one_typed_comes_first():
    start, end, names = people.named("贝佐斯怎么开会")[0]
    assert (start, end) == (0, 3) and names[0] == "贝佐斯" and {"贝索斯", "Bezos"} <= set(names)
    assert people.named("How bezos runs a meeting")[0][2][0] == "Bezos"
    # 长的叫法整个认，不从中间认出别的人。
    assert people.named("大道无形我有型怎么看茅台")[0][:2] == (0, 7)
    assert [names[0] for _start, _end, names in people.named("老巴和芒格")] == ["老巴", "芒格"]
    assert people.named("王兴兴的机器人")[0][2] == ["王兴兴"] and people.named("王兴的外卖")[0][2] == ["王兴", "兴哥"]
    # 连名带姓写的，前面那几个字也算人名，不当成另一个要找的词。
    for text in ("沃伦·巴菲特", "Jeff Bezos", "比尔盖茨", "沃伦 巴菲特", "Elon Musk", "里德·哈斯廷斯", "彼得林奇",
                 "霍华德·马克斯", "山姆·沃尔顿", "彼得·德鲁克"):
        assert people.named(text)[0][:2] == (0, len(text)), text


def test_a_foreign_name_is_also_looked_for_as_it_is_spelled_in_english():
    for text, also in (("皮查伊怎么看搜索", "Pichai"), ("苏姿丰怎么看 CUDA", "Lisa Su"), ("sundar pichai", "皮查伊")):
        assert also in people.named(text)[0][2], text
    # 「Tim Cook」「Steve Jobs」要连名带姓：cook、jobs 是平常的词。
    assert people.named("jobs to be done") == people.named("how to cook") == []


@pytest.mark.parametrize(("typed", "looked_for"), [
    ("美团的老板怎么看竞争", "王兴怎么看竞争"), ("英伟达 CEO 怎么看护城河", "黄仁勋 怎么看护城河"),
    ("泡泡玛特创始人兼CEO怎么看 IP", "王宁怎么看 IP"), ("段永平怎么评价拼多多创始人", "段永平怎么评价黄峥"),
    # 创始人和现在管事的不是一个人。
    ("微软 CEO 怎么看手机", "纳德拉 怎么看手机"), ("微软的创始人怎么看手机", "盖茨怎么看手机"),
    # 兄弟两个，一个创办，一个管事。
    ("蜜雪冰城创始人怎么看加盟", "张红超怎么看加盟"), ("蜜雪冰城 CEO 怎么看加盟", "张红甫 怎么看加盟"),
    # 名字已经写了的，只留名字。
    ("泡泡玛特创始人王宁怎么看 IP", "王宁怎么看 IP"), ("苹果 CEO 库克怎么看隐私", " 库克怎么看隐私"),
])
def test_the_one_who_runs_a_company_is_looked_for_by_name(typed, looked_for):
    assert people.in_charge(typed) == looked_for


@pytest.mark.parametrize("text", [
    "美团的老板是谁", "谁是美团的创始人",  # 问的就是名字
    "拼多多 CEO 怎么看价格战", "苹果CEO怎么看AI", "瑞幸的老板怎么看加盟",  # 两个人一起当的，刚换了人的，说不准是谁的
    "小米创始人王小明", "美团创始人团队", "特斯拉 CEO 换人",  # 是别人，或者是换人这件事
    "微软前CEO怎么错过手机", "美团联合创始人", "美团老板娘", "老板电器怎么样", "阿里云 CEO", "李四的老板怎么看",
    "理想的老板是什么样的", "完美的 CEO 应该怎么做", "何小鹏 CEO",  # 「理想」「美的」「小鹏」在这儿不是公司
])
def test_other_heads_and_bosses_are_left_as_typed(text):
    assert people.in_charge(text) == text


def test_everyone_who_runs_a_company_is_known_by_name():
    for firms, who, apart in people.RUN_BY:
        assert who or apart, firms
        for name in filter(None, (who, *apart.values())):
            assert people.named(name)[0][:2] == (0, len(name)), (firms, name)


def test_the_company_he_runs_is_known_from_any_of_his_names():
    assert people.runs(people.named("Jeff Bezos")[0][2]) == ("亚马逊",) and people.runs(["李书福"]) == ("吉利",)
    # 「理想」「美的」平常是别的词，写全了的才是那家公司。
    assert people.runs(["李想"]) == ("理想汽车",) and people.runs(["方洪波"]) == ("美的集团",)
    assert people.runs(["王小明"]) == ()


@pytest.mark.parametrize(("typed", "did"), [
    ("雷军为什么造车", True), ("李书福怎么把沃尔沃救活的", True), ("程维凭什么打败优步", True),
    ("李想为什么做增程", True),  # 「想」是名字里的
    ("雷军怎么看造车", False), ("雷军为什么觉得要造车", False), ("李想是怎么想到做增程的", False),
    ("巴菲特为什么看不上比特币", False), ("雷军的钱", False), ("为什么都说雷军会营销", False),
])
def test_what_he_did_is_told_from_what_he_thinks(typed, did):
    assert query_words.what_he_did(people.without(typed)) is did


def test_words_that_only_contain_a_name_are_left_alone():
    # 奥特曼是阿尔特曼的一种写法，单写时多半是动画；单写「林奇」的多半是别人，哪里都不算彼得·林奇。
    for text in ("大道至简", "老黄历", "Altmann 的论文", "段落", "渠道库存", "奥特曼卡牌", "赵一鸣零食", "林奇的公司",
                 "大陆奇瑞", "园林园艺"):
        assert people.named(text) == [], text
    assert "奥特曼" in people.named("阿尔特曼")[0][2] and "林奇" not in people.named("彼得·林奇")[0][2]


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
