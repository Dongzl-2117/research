"""公司表里没有的公司和牌子：名单写得对不对，问话里认不认得出，段落里数得准不准。"""

import re
import time

import pytest

from researchlib import brands, people, wordings
from researchlib.company_seed import SEEDS


def said(text: str) -> list[str]:
    return [names[0] for _start, _end, names in brands.named(text)]


def times(name: str, text: str) -> int:
    return brands.counter(name)(text, text.lower())


def test_the_list_names_each_company_once():
    names = [name for line in brands.LINES for name in line]
    assert all(name == name.strip() and len(name) > 1 for name in names)
    lowered = [name.lower() for name in names if name not in brands.CASED]
    assert sorted({name for name in lowered if lowered.count(name) > 1}) == []
    assert len(names) == len(set(names))
    # 写在 MIXED、CASED 里的，名单里得有。
    assert not set(brands._BESIDE) - set(names) and not brands.CASED - set(names)
    # 人名、一样东西的几种叫法各有各的单子（people、wordings）。
    elsewhere = {name for name in names for start, end, _ in [*people.named(name), *wordings.named(name)]
                 if end - start == len(name)}
    assert not elsewhere


def test_every_listed_name_is_recognized_when_asked_about():
    for line in brands.LINES:
        for name in line:
            assert [one.lower() for one in said(name)] == [name.lower()], name
            (start, end, names), *_rest = brands.named(f"为什么{name}赚钱")
            assert (start, end) == (3, 3 + len(name)) and set(names) <= set(line), name


def test_a_name_leads_to_the_other_ways_of_writing_it():
    assert brands.named("阿迪达斯为什么便宜")[0] == (0, 4, ["阿迪达斯", "阿迪", "Adidas"])
    # 「蒙牛乳业」里写着「蒙牛」，不另列，免得一处数成两处。
    assert brands.named("蒙牛为什么便宜")[0][2] == ["蒙牛"]
    assert brands.named("蒙牛乳业为什么便宜")[0][2] == ["蒙牛乳业", "蒙牛"]
    assert said("必胜客和肯德基有什么区别") == ["必胜客", "肯德基"]


def test_a_company_with_its_own_page_is_not_listed_here():
    """公司表里有的从那边认；留在这份名单里，问它的财报会先要段落里写着它的名字，官方文件多半写「本集团」。"""
    own = {name.lower() for seed in SEEDS for name in (seed.name_zh, seed.name_en, *seed.aliases)}
    assert sorted(name for line in brands.LINES for name in line if name.lower() in own) == []


def test_spaces_quotes_and_case_are_forgiven():
    assert said("BOSS 直聘的护城河") == said("boss直聘的护城河") == ["BOSS直聘"]
    assert said("芒果 TV 怎么赚钱") == ["芒果TV"]
    assert said("Sam’s Club 的会员费") == said("sam's club 的会员费") == ["Sam's Club"]
    assert times("BOSS直聘", "BOSS 直聘和 Boss直聘是一家") == 2


def test_a_common_word_is_a_company_only_when_written_the_same_way():
    # 问话里大小写常常随手打。
    assert said("slack 为什么卖给别人") == ["Slack"] and said("Box怎么赚钱") == ["Box"]
    assert not said("how to close the gap") and not said("product line 怎么定") and not said("a box of chocolates")
    # 段落里一字不差才算。
    assert times("Box", "Box sells storage in a box, and the box office") == 1
    assert times("UNIQLO", "uniqlo 和 Uniqlo") == 2
    assert times("Arm", "alarm, Armani, Arm") == 1
    assert times("ASICS", "定制芯片（ASICs）") == times("Scale AI", "to scale AI applications") == 0
    assert times("On Running", "we stay focused on running") == 0 and times("UPS", "start-ups") == 0
    assert said("scale ai 怎么赚钱") == ["Scale AI"]


@pytest.mark.parametrize("text", [
    "觉得物流行业怎么样", "表达能力为什么重要", "承保利润为什么下滑", "美好未来在哪里", "物美价廉的生意", "供应链家具",
    "修正新的错误", "日产量多少", "中国美妆怎么了", "如家电以旧换新",
])
def test_a_name_that_is_half_of_two_other_words_is_not_a_company(text):
    assert said(text) == []


def test_counting_skips_the_same_letters_in_other_words():
    assert times("得物", "我觉得物流这门生意值得物业公司学") == 0
    assert times("得物", "在得物上买鞋，得物先验货") == 2
    assert times("尚界", "时尚界在巴黎，尚界是车") == 1
    assert said("王者荣耀为什么赚钱") == ["王者荣耀"]


@pytest.mark.parametrize(("name", "text", "count"), [
    ("洽洽", "原因洽洽相反，难点洽洽是人，笔记洽洽只是原料。洽洽瓜子涨价了", 1),  # 「恰恰」打成了「洽洽」
    ("统一企业", "怎么释放这家统一企业的潜力，江苏统一企业有限公司，统一企业中国", 1),
    ("统一中国", "秦始皇统一中国，康师傅、统一中国", 1),
    ("瑞信", "威瑞信管域名，百瑞信托和工银瑞信基金，瑞银收购瑞信", 1),
    ("益丰", "日益丰富，鼎益丰暴雷，益丰大药房", 1),
    ("保利", "保利润，保利协鑫做硅料，保利拿地", 1),
    ("达美", "触达美国用户，达美乐的披萨，达美的枢纽", 1),
    ("全食", "安全食品，三全食品，亚马逊收购全食", 1),
    ("蛋壳", "鸡蛋壳，蛋壳爆雷", 1),
    ("宜家", "便宜家电、美宜家便利店，宜家的餐厅", 1),
    ("致欧", "导致欧洲涨价，致欧科技", 1),
    ("集度", "人口密集度，集度汽车", 1),
    ("惠科", "普惠科技，惠科做面板", 1),
    ("乐天", "快乐天性，乐天玛特", 1),
    ("美菜", "精美菜品，美菜给饭店送菜", 1),
])
def test_what_the_library_writes_with_the_same_letters(name, text, count):
    assert times(name, text) == count


def test_a_credit_under_a_picture_or_a_table_does_not_count():
    assert times("QuestMobile", "资料来源：QuestMobile 制图") == times("大疆", "题图来源: 大疆") == 0
    assert times("大疆", "大疆的飞控。题图来源：大疆") == 1


def test_a_company_that_changed_its_name_is_asked_about_under_both():
    assert brands.named("集度为什么失败")[0][2] == ["集度", "极越"]
    assert brands.named("极越汽车怎么了")[0][2] == ["极越汽车", "集度", "极越"]


def test_reading_a_question_costs_almost_nothing():
    text = "瑞幸为什么能把价格做得比别家低那么多还能赚钱，和蜜雪冰城的路子有什么不一样，便利店也卖咖啡会怎样"
    brands.named(text)
    began = time.perf_counter()
    for _again in range(200):
        brands.named(text)
    assert (time.perf_counter() - began) / 200 < 0.005


def test_the_neighbours_that_make_another_word_are_written_as_characters():
    for name, (before, after) in brands._BESIDE.items():
        assert before or after, name
        assert not re.search(r"[\^\\\-]", before + after), name


def test_a_nickname_is_read_as_the_name_everyone_writes():
    for typed, read in {
        "鹅厂怎么赚钱": "腾讯怎么赚钱", "网飞和迪斯尼谁的护城河深": "奈飞和迪士尼谁的护城河深",
        "泡泡为什么火": "泡泡玛特为什么火", "台积的客户是谁": "台积电的客户是谁", "狗东和拼夕夕": "京东和拼多多",
    }.items():
        assert brands.unnicked(typed) == read
    # 换成的名字公司表里有，或者就在这份名单里。
    known = {name for seed in SEEDS for name in (seed.name_zh, *seed.aliases)}
    assert {name for _said, name in brands.NICKNAMES} <= known.union(*brands.LINES)


@pytest.mark.parametrize("text", [
    "狗东西", "比亚迪王朝系列", "互联网飞速发展", "绿泡泡怎么赚钱", "吹泡泡", "泡泡玛特", "农夫果园", "农夫山泉",
    "台积电", "养猪厂",
])
def test_a_nickname_inside_another_word_is_left_alone(text):
    assert brands.unnicked(text) == text
