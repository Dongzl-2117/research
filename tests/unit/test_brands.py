"""公司表里没有的公司和牌子：名单写得对不对，问话里认不认得出，段落里数得准不准。"""

import re
import time

import pytest

from researchlib import brands, people, wordings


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
    assert brands.named("优衣库为什么便宜")[0] == (0, 3, ["优衣库", "UNIQLO", "迅销"])
    # 「瑞幸咖啡」里写着「瑞幸」，不另列，免得一处数成两处。
    assert brands.named("瑞幸为什么便宜")[0][2] == ["瑞幸", "Luckin"]
    assert brands.named("瑞幸咖啡为什么便宜")[0][2] == ["瑞幸咖啡", "瑞幸", "Luckin"]
    assert said("瑞幸和库迪有什么区别") == ["瑞幸", "库迪"]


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


@pytest.mark.parametrize("text", [
    "觉得物流行业怎么样", "表达能力为什么重要", "承保利润为什么下滑", "美好未来在哪里", "物美价廉的生意", "供应链家具",
    "修正新的错误", "日产量多少", "中国美妆怎么了", "如家电以旧换新",
])
def test_a_name_that_is_half_of_two_other_words_is_not_a_company(text):
    assert said(text) == []


def test_a_companys_cloud_is_often_said_in_two_parts():
    """写全「腾讯云」的有 176 段，前面写腾讯、后面说「云服务」「金融与云」的有 277 段，说的是同一门生意。"""
    said = brands.cloud(["腾讯云", "Tencent Cloud"])
    assert said("腾讯今年的财报", "金融与云涨了一成，云服务的毛利率也上来了") == ["金融与云", "云服务"]
    assert said("", "Tencent said Cloud Services grew faster") == ["cloud services"]
    # 没写到腾讯的、说的是别家的，不算。
    assert not said("", "这家公司的云服务卖得很便宜") and not said("腾讯和阿里", "阿里云业务又降了一次价")
    assert brands.cloud(["AWS"])("", "亚马逊的云计算先赚到钱") == ["云计算"]
    assert set(brands.CLOUD_OF) <= set(brands._CALLED) and brands.cloud(["瑞幸"]) is None


def test_counting_skips_the_same_letters_in_other_words():
    assert times("得物", "我觉得物流这门生意值得物业公司学") == 0
    assert times("得物", "在得物上买鞋，得物先验货") == 2
    assert times("荣耀", "王者荣耀是游戏，荣耀是手机") == 1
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
