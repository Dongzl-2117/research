"""照提纲一节一节写：提纲怎么拆，每一节给写的人看什么，交回来的怎么收拾。"""

import pytest

from researchlib import ask_sections

PLAN = """主线：读者以为它靠卖货赚钱，其实靠会员费[1]。
开头：一家店一年的账[1]

## 一家店的账
问题：钱从哪里来
- 一年收 26 万元[2]；房租占四分之一[3]
接下去：隔壁为什么学不会

### 不是小标题
- 还是这一节的[4]

## 维修队 ##
问题：机器坏了怎么办
- 两小时内有人到[5「坏了就来」]
接下去：
不讲的：创始人的家事[9]
"""


def test_the_outline_is_cut_at_its_headings():
    parts = ask_sections.split(PLAN)
    assert [part.heading for part in parts] == ["", "一家店的账", "维修队"]
    assert parts[0].plan.startswith("主线：") and "开头：" in parts[0].plan
    assert "### 不是小标题" in parts[1].plan and "不讲的" not in parts[2].plan
    assert ask_sections.split("主线：一段话，没有小标题") == []


def test_what_the_outline_leaves_out_is_not_handed_to_the_writers():
    assert "[9]" not in ask_sections.told(PLAN) and "[5「坏了就来」]" in ask_sections.told(PLAN)
    early = "主线：一句话\n- **不讲的**：家事[9]\n\n## 账\n- 一件事[2]"
    assert ask_sections.told(early) == "主线：一句话\n## 账\n- 一件事[2]"
    assert ask_sections.told("## 账\n- 一件事[2]") == "## 账\n- 一件事[2]"


def test_each_section_only_gets_its_own_passages():
    passages = [{"n": number} for number in range(1, 8)]
    parts = ask_sections.split(PLAN)
    assert [[item["n"] for item in ask_sections.uses(part, passages)] for part in parts] == [
        [1, 2, 3, 4, 5, 6, 7], [2, 3, 4], [5],
    ]
    assert ask_sections.uses(ask_sections.Part("没标编号的", "- 一件事"), passages) == passages
    books = [*passages, {"n": 8, "books": True}]
    for part in (
        ask_sections.Part("一笔账", "- 收入减到净利[2]\n放表格：每收 100 元"),
        ask_sections.Part("每卖 100 美元", "- 收入减到净利[2]"),
    ):
        assert [item["n"] for item in ask_sections.uses(part, books)] == [2, 8]


def test_every_writer_is_told_where_the_section_before_stopped():
    parts = ask_sections.split(PLAN)
    opening, first, last = (ask_sections.instruction(parts, index) for index in range(3))
    assert opening == ask_sections.OPENING
    assert "你写「一家店的账」这一节" in first and "前面是文章的开头。从这里接着讲。" in first
    assert "不写「## 接着问」" in first and "接着问」那三行" in last
    assert "前面那一节是「一家店的账」，读者读完在想：隔壁为什么学不会。从这里接着讲。" in last
    assert "写 " not in first
    sized = ask_sections.instruction(parts, 1, (1500, 2300))
    assert "写 600 到 1000 字，原话放一两处。" in sized
    # 篇幅跟着资料多少走的，平分下来的下限没有意义，只说上限。
    assert "最多 750 字，原话放一两处。" in ask_sections.instruction(parts, 1, (400, 1800))
    assert not any("{" in text for text in (opening, first, last, sized))


@pytest.mark.parametrize(
    ("index", "text", "kept"),
    [
        (0, "开头一段[1]。\n\n| 一圈 |\n| --- |\n\n## 一家店的账\n多写的", "开头一段[1]。\n\n| 一圈 |\n| --- |"),
        (1, "## 一家店的账\n\n正文[2]。\n\n### 张三\n\n一段。", "## 一家店的账\n\n正文[2]。\n\n### 张三\n\n一段。"),
        (1, "好的，下面是这一节：\n\n## 店里的账\n正文[2]。\n\n## 维修队\n替别人写的", "## 一家店的账\n\n正文[2]。"),
        (1, "没写小标题[2]。\n\n## 接着问\n- 问题", "## 一家店的账\n\n没写小标题[2]。"),
        (2, "## 维修队\n正文[5]。\n\n## 接着问\n- 一个问题", "## 维修队\n\n正文[5]。\n\n## 接着问\n- 一个问题"),
        (1, "## 一家店的账\n", ""),
    ],
)
def test_what_comes_back_is_cut_to_the_section_asked_for(index, text, kept):
    assert ask_sections.fitted(text, ask_sections.split(PLAN), index) == kept
