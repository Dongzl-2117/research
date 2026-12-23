"""分批读交回来的「该读的」「用得上的事实」：认得出、排得对、拼成的材料不超过字数（ask_picks）。"""

import pytest

from researchlib import ask_picks


def _items(count, *, size=300, author=lambda number: "方伟"):
    return [
        {"n": n, "article_id": n, "ord": 0, "text": f"第{n}条" + "字" * (size - 4), "author": author(n), "before": "",
         "after": ""}
        for n in range(1, count + 1)
    ]


def _show(items):
    return "\n\n".join(f"[{item['n']}] 题头\n{item['before']}{item['text']}{item['after']}" for item in items)


def test_picks_and_facts_are_read_in_their_order():
    reading = ask_picks.parse(
        "该读的\n[12] 会员费怎么撑起全部利润\n[3]：一家店一年的账\n\n"
        "用得上的事实\n- 方伟，2025 年 3 月：会员费涨到 65 美元[7]\n- 晚点，2024 年：一家店 3800 种商品[9][3]",
        range(1, 20),
    )
    assert reading.picks == ((12, "会员费怎么撑起全部利润"), (3, "一家店一年的账"))
    assert reading.facts == ("- 方伟，2025 年 3 月：会员费涨到 65 美元[7]", "- 晚点，2024 年：一家店 3800 种商品[9][3]")


@pytest.mark.parametrize(("text", "picks", "facts"), [
    # 题头写成标题、加粗、带序号的都认。
    ("## 该读的\n1. **[5]** 讲透了\n### 用得上的事实：\n* 一件事[6]", [5], ["- 一件事[6]"]),
    # 漏写题头：编号在行首的是挑出来的，在行尾的是事实。
    ("[5] 讲透了\n- 一件事[6]", [5], ["- 一件事[6]"]),
    # 编号写在后面、一行写两条的。
    ("该读的\n- 讲透了[5]\n[6][7] 接着讲\n用得上的事实\n", [5, 6, 7], []),
    # 编号不在这一批里的不要；一件事里有一个编号不对，整件不要。
    ("该读的\n[99] 编号错了\n[5] 对的\n用得上的事实\n- 甲[6][99]\n- 乙[6]", [5], ["- 乙[6]"]),
    ("【该读的】\n[5] 甲\n[5] 又写一遍\n用得上的事实\n- 乙[6]\n- 乙[6]", [5], ["- 乙[6]"]),
])
def test_other_ways_of_writing_it_are_understood(text, picks, facts):
    reading = ask_picks.parse(text, range(1, 20))
    assert [number for number, _why in reading.picks] == picks and list(reading.facts) == facts


def test_nothing_relevant_and_unusable_replies_are_told_apart():
    batch = _items(4)
    assert ask_picks.checked("「无」。", batch) == "无"
    assert ask_picks.checked("无，这批资料都和题目无关。", batch) == "无"
    # 没有出处、编号全错：当没读到，不当成没有相关内容。
    assert ask_picks.checked("开市客很会省钱。", batch) is None
    assert ask_picks.checked("该读的\n[40] 编号错了", batch) is None
    assert ask_picks.checked(" 该读的\n[4] 好 \n", batch) == "该读的\n[4] 好"
    # 串到别的批次的编号去掉：那一批没读到的话，它就成了挑出来的头一条。
    mixed = "该读的\n[40] 别的批次\n[4] 好\n用得上的事实\n- 甲[40]\n- 乙[3]"
    assert ask_picks.checked(mixed, batch) == "该读的\n[4] 好\n用得上的事实\n- 乙[3]"


def test_long_blank_runs_do_not_stall_the_reading():
    text = "该读的\n[5]" + " " * 200_000 + "\n" + "[" * 50_000 + "\n" + "- " * 50_000
    assert ask_picks.parse(text, range(1, 20)).picks == ((5, ""),)


def test_batches_take_turns_and_debates_go_by_author():
    readings = [
        ask_picks.Reading(((1, ""), (2, ""), (3, ""), (4, ""))),
        ask_picks.Reading(((11, ""), (12, ""))),
        ask_picks.Reading(((21, ""), (22, ""), (1, ""))),
    ]
    items = {item["n"]: item for item in _items(30, author=lambda n: "Ben Thompson" if n in (12, 22) else "方伟")}
    assert ask_picks.ranked(readings, items) == [1, 11, 21, 2, 12, 22, 3, 4]
    # 只有两条的那位也排在前面。
    assert ask_picks.ranked(readings, items, by_author=True) == [1, 12, 11, 22, 21, 2, 3, 4]


def test_too_few_picks_are_filled_from_what_the_facts_cite_most():
    readings = [ask_picks.Reading(((3, "好"),), ("- 甲[5]", "- 乙[6][5]", "- 丙[40]"))]
    items = {item["n"]: item for item in _items(9)}
    assert ask_picks.ranked(readings, items) == [3, 5, 6]


def test_dossier_gives_whole_passages_first_and_stays_within_the_room():
    passages = _items(60)
    notes = [
        "该读的\n" + "\n".join(f"[{n}] 第 {n} 条讲清楚了一件事" for n in range(start, start + 6))
        + "\n用得上的事实\n" + "\n".join(f"- 方伟，2025 年：第 {n} 件事[{n}]" for n in range(start + 6, start + 16))
        for start in (1, 21, 41)
    ] + [None, "无"]
    asked = []

    def widen(items, extra):
        asked.append(([item["n"] for item in items], extra))
        # 给满：补长以后正好用完给的字数，总长也不能超。
        items[0]["before"] = "前" * extra

    room = 8000
    text, counts = ask_picks.dossier(notes, passages, room, show=_show, widen=widen)
    assert len(text) <= room and counts["picked"] == 18 and counts["facts"] == 30
    given = counts["given"]
    # 三批轮流，排在前面的先补前后文；摆出来时按编号，也就是按时间。
    assert given[:3] == [1, 21, 41] and asked == [(given, asked[0][1])] and asked[0][1] > 1000
    shown = [int(line[1:line.index("]")]) for line in text.split("\n") if line.startswith("[")]
    assert shown == sorted(given)
    assert "（它讲清楚了：第 21 条讲清楚了一件事）" in text
    assert text.index("第 7 件事") < text.index("第 27 件事") < text.index("第 47 件事")


def test_the_companys_own_books_always_go_in_and_are_not_widened():
    """公司自己的利润表不用挑，也不占挑出来那几条的名次；不补前后文，把地方留给别的。"""
    passages = _items(30)
    for n in (4, 29):
        passages[n - 1]["books"] = True
    notes = ["该读的\n[4] 利润表\n[2] 讲得最透\n[9] 也不错"]
    asked = []

    def widen(items, extra):
        asked.append([item["n"] for item in items])
        items[0]["before"] = "前" * extra

    text, counts = ask_picks.dossier(notes, passages, 5000, show=_show, widen=widen)
    assert len(text) <= 5000 and counts["given"] == [2, 9] and counts["books"] == [4, 29] and asked == [[2, 9]]
    shown = [int(line[1:line.index("]")]) for line in text.split("\n") if line.startswith("[")]
    assert shown == [2, 4, 9, 29]
    # 一批都没读成，利润表照样给。
    text, counts = ask_picks.dossier([None], passages, 5000, show=_show, widen=widen)
    assert "[4] 题头" in text and "没有可用的资料" not in text and counts["given"] == [] and len(asked) == 1


def test_facts_keep_to_their_share_and_every_batch_keeps_some():
    notes = ["用得上的事实\n" + "\n".join(f"- 第 {n} 件{'长' * 90}[{n}]" for n in range(start, start + 10))
             for start in (1, 21, 41)]
    text, counts = ask_picks.dossier(notes, _items(60, size=3000), 5000, show=_show, widen=lambda items, extra: None)
    lines = [line for line in text.split("\n") if line.startswith("- 第")]
    assert len("\n".join(lines)) <= 1000 and len(lines) == counts["facts"]
    assert {int(line.split()[2]) // 20 for line in lines} == {0, 1, 2}
    # 一条都放不下一半的地方时，仍然给一条整段的。
    assert len(counts["given"]) == 1


def test_no_usable_reading_still_makes_a_message():
    text, counts = ask_picks.dossier(["无", None], _items(3), 3000, show=_show, widen=lambda items, extra: None)
    assert "没有可用的资料" in text and counts == {"picked": 0, "given": [], "facts": 0}
