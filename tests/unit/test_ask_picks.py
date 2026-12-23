"""分批读交回来的「该读的几条」：认得出、排得对（ask_picks）。"""

import pytest

from researchlib import ask_picks


def _items(count, *, author=lambda number: "方伟"):
    return [{"n": n, "article_id": n, "ord": 0, "text": f"第{n}条", "author": author(n)} for n in range(1, count + 1)]


@pytest.mark.parametrize(("text", "picks"), [
    ("[12] 会员费怎么撑起全部利润\n[3]：一家店一年的账", {12: "会员费怎么撑起全部利润", 3: "一家店一年的账"}),
    # 带序号、加粗、题头的都认。
    ("## 该读的\n1. **[5]** 讲透了\n* 【6】也不错", {5: "讲透了", 6: "也不错"}),
    # 一行写两条的；写重了的留第一次。
    ("[6][7] 接着讲\n[6] 又写一遍", {6: "接着讲", 7: "接着讲"}),
    # 编号不在这一批里的不要。
    ("[99] 编号错了\n[5] 对的", {5: "对的"}),
    # 编号该写在行首；一条都没写在行首的，写在后面的也认。
    ("- 讲透了[5]\n- 接着讲[7][99]", {5: "讲透了", 7: "接着讲"}),
    ("[5] 讲透了\n和[6]说的是一回事", {5: "讲透了"}),
])
def test_picks_are_read_in_their_order_however_they_are_written(text, picks):
    found = ask_picks.parse(text, range(1, 20))
    assert found == picks and list(found) == list(picks)


def test_nothing_relevant_and_unusable_replies_are_told_apart():
    batch = _items(4)
    assert ask_picks.checked("「无」。", batch) == "无"
    assert ask_picks.checked("无，这批资料都和题目无关。", batch) == "无"
    # 没有编号、编号全错：当没读到，不当成没有值得挑的。
    assert ask_picks.checked("开市客很会省钱。", batch) is None
    assert ask_picks.checked("[40] 编号错了", batch) is None
    # 串到别的批次的编号去掉：那一批没读到的话，它就成了挑出来的头一条。
    assert ask_picks.checked(" [40] 别的批次\n[4] 好 \n", batch) == "[4] 好"
    # 交回来的再读一遍还是它：试写接着用上一次的，就是这样读回来的。
    assert ask_picks.parse(ask_picks.checked("[4] 好\n[2]", batch), range(1, 5)) == {4: "好", 2: ""}


def test_long_blank_runs_do_not_stall_the_reading():
    text = "[5]" + " " * 200_000 + "\n" + "[" * 50_000 + "\n" + "- " * 50_000
    assert ask_picks.parse(text, range(1, 20)) == {5: ""}


def test_each_side_reads_the_passages_most_likely_to_tell_it():
    even = dict.fromkeys(range(1, 5), 10)
    # 几样轮流取；两样都最像的那一条，先轮到的拿走，另一样往下取，一条只读一遍。
    assert ask_picks.shares([[1, 2, 3, 4], [1, 4, 2, 3]], even, 20) == [[1, 2], [4, 3]]
    # 到放不下为止，剩下的留给按日期分的那几批；一条自己就超过一批的照样读。
    assert ask_picks.shares([[1, 2, 3]], {1: 10, 2: 15, 3: 5}, 20) == [[1]]
    assert ask_picks.shares([[1, 2], []], {1: 50, 2: 5}, 20) == [[1], []]
    assert ask_picks.shares([], {}, 20) == []


def test_batches_take_turns_and_debates_go_by_author():
    readings = [dict.fromkeys(numbers, "") for numbers in ((1, 2, 3, 4), (11, 12), (21, 22, 1))]
    items = {item["n"]: item for item in _items(30, author=lambda n: "Ben Thompson" if n in (12, 22) else "方伟")}
    assert ask_picks.ranked(readings, items) == [1, 11, 21, 2, 12, 22, 3, 4]
    # 只有两条的那位也排在前面。
    assert ask_picks.ranked(readings, items, by_author=True) == [1, 12, 11, 22, 21, 2, 3, 4]


BY_STEP = """# 钱从谁那里来
[3] 一家店一年剩下 8 万
[1] 会员费先收
# **管理层和员工怎么做事**：
- [7] 电费涨了也没有涨价
# 什么会动摇它
无"""


def test_picks_listed_under_a_step_remember_which_one():
    assert ask_picks.steps(BY_STEP) == {3: "钱从谁那里来", 1: "钱从谁那里来", 7: "管理层和员工怎么做事"}
    assert ask_picks.steps("[3] 没分样的\n[1] 照旧") == {}
    kept = ask_picks.checked(BY_STEP, _items(8))
    assert kept == (
        "# 钱从谁那里来\n[3] 一家店一年剩下 8 万\n[1] 会员费先收\n# 管理层和员工怎么做事\n[7] 电费涨了也没有涨价")
    # 试写接着用上一次的，读回来还是这样。
    assert ask_picks.checked(kept, _items(8)) == kept and ask_picks.steps(kept) == ask_picks.steps(BY_STEP)


def test_every_step_left_empty_means_nothing_worth_picking():
    batch = _items(4)
    assert ask_picks.checked("# 钱从谁那里来\n无\n# 什么会动摇它\n「无」。", batch) == "无"
    # 只有小标题、一条都没写的，和写了话却没有编号的，都当没读到。
    assert ask_picks.checked("# 钱从谁那里来\n# 什么会动摇它", batch) is None
    assert ask_picks.checked("# 钱从谁那里来\n讲得都不错\n# 什么会动摇它\n无", batch) is None


def test_steps_take_turns_so_a_rare_one_is_not_cut_off():
    notes = ["# 怎么赚钱\n[1] 甲\n[2] 乙\n[3] 丙", "# 怎么赚钱\n[11] 甲\n[12] 乙\n# 管理层\n[13] 丁", "[21] 没分样的"]
    items = {item["n"]: item for item in _items(30)}
    readings = [ask_picks.parse(note, items) for note in notes]
    meant = {number: step for note in notes for number, step in ask_picks.steps(note).items()}
    assert ask_picks.ranked(readings, items, meant=meant) == [1, 21, 13, 11, 2, 12, 3]
