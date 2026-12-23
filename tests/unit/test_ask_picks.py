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


def test_batches_take_turns_and_debates_go_by_author():
    readings = [dict.fromkeys(numbers, "") for numbers in ((1, 2, 3, 4), (11, 12), (21, 22, 1))]
    items = {item["n"]: item for item in _items(30, author=lambda n: "Ben Thompson" if n in (12, 22) else "方伟")}
    assert ask_picks.ranked(readings, items) == [1, 11, 21, 2, 12, 22, 3, 4]
    # 只有两条的那位也排在前面。
    assert ask_picks.ranked(readings, items, by_author=True) == [1, 12, 11, 22, 21, 2, 3, 4]
