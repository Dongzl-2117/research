"""问公司公告里的一件事：标题说的是这件事才算。"""

import pytest

from researchlib.filings import announced

NEWS = [  # 新的在前
    "2026年12月1日，发 130 亿美元可转债",
    "2026年11月20日，王小明回来当 CEO",
    "2026年11月9日，王小明辞任 CEO，CFO 暂代",
    "2026年9月8日，产品业务 CEO 李四离职",
    "2026年8月2日，CFO 换人，张三接任",
    "2026年7月1日，和某某科技合并告吹，拿到 2 亿美元分手费",
    "2026年6月1日，北美关店，裁约 900 个岗位",
    "2026年5月1日，某某物流委任新首席执行官",
    "2026年3月1日，119 亿美元收购某某科技",
    "2026年2月1日，林先生计划每12个月出售金额不超过5亿美元的股票",
    "2026年1月1日，母公司董事长变更",
]
PAPERS = [{"id": number, "title": f"某某公告（{what}）",
           "lead": "本公司副董事长李小红先生通知" if "林先生" in what else None} for number, what in enumerate(NEWS)]


def found(said: str, *groups, part: str = ""):
    one = announced.find(said, [group if isinstance(group, list) else [group] for group in groups], PAPERS, part=part)
    return one and (NEWS[one.id].partition("，")[2][:12], one.leads)


@pytest.mark.parametrize("said, groups, title, leads", [
    ("新CEO是谁", ["CEO"], "王小明回来当 CEO", True),  # 走了又回来的，看最近那一份
    ("换CEO", ["CEO"], "王小明回来当 CEO", True),
    ("CEO辞职", ["CEO", "辞职"], "王小明辞任 CEO，CFO", True),
    ("CEO为什么离职", ["离职"], "王小明辞任 CEO，CFO", False),  # 问为什么的，先看作者怎么说
    ("CFO", ["CFO"], "CFO 换人，张三接任", False),
    ("王小明什么时候退休", ["王小明", "退休"], "王小明辞任 CEO，CFO", True),
    ("收购某某科技", ["收购", "某某科技"], "119 亿美元收购某某科技", False),
    ("收购某某科技花了多少钱", ["收购", "某某科技"], "119 亿美元收购某某科技", True),
    ("裁员", ["裁员"], "北美关店，裁约 900 个岗位", False),
    ("李小红减持", ["李小红", ["减持", "卖出"]], "林先生计划每12个月出售金额", False),  # 名字只写在头一句里
])
def test_the_title_says_what_happened(said, groups, title, leads):
    told = found(said, *groups)
    assert told and title.startswith(told[0][:10]) and told[1] is leads


@pytest.mark.parametrize("said, groups", [
    ("为什么要自己建物流", ["物流"]),  # 标题里有「物流」，问的是另一回事
    ("CEO怎么看电商", ["CEO", "电商"]),
    ("收购", ["收购"]),  # 没说收购谁
    ("收购别家科技", ["收购", "别家科技"]),  # 少一样都不算
    ("新董事长是谁", ["董事长"]),  # 换的是母公司的
    ("以后还会裁员吗", ["裁员"]),
    ("毛利率多少", ["毛利率"]),
    ("回购了多少股票", ["回购"]),  # 一共多少，财报里报着
])
def test_other_questions_are_left_alone(said, groups):
    assert found(said, *groups) is None


def test_a_part_of_the_company_has_its_own_chief():
    assert found("物流新CEO", "CEO", "物流", part="某某物流")[0].startswith("某某物流委任新首席")


def test_it_opens_at_the_sentence_that_says_so():
    one = announced.find("收购某某科技", [["收购"], ["某某科技"]], PAPERS)
    rows = [{"body": "兹提述本公司早前关于收购某某科技的公告。\n本公司今日宣布以119亿美元收购某某科技，年底前完成。\n"
                     "截至去年底，某某科技有三百名员工，年收入两亿美元。"}]
    assert announced.sentence(rows, one)[1].startswith("本公司今日宣布")
    english = [{"body": "### Deal\n\nOn March 1, Acme Corp. agreed to acquire Widget Inc. It will close soon."}]
    assert announced.sentence(english, one)[1].startswith("On March 1")
