"""等回答的时候显示什么（ask_wait）：三步到了哪里、还要几分钟、先读哪几句。"""

import pytest

from researchlib import ask_wait

USUAL = {"find": 30.0, "read": 180.0, "write": 200.0, "check": 60.0}
CITED = [{"n": n, "article_id": n // 2} for n in range(1, 9)]


def _row(progress=None, answer="", **llm):
    return {"stats": {"llm": llm, **({"progress": progress} if progress else {})}, "answer": answer, "citations": CITED}


def _names(state):
    return [(step["name"], step["state"]) for step in state["steps"]]


@pytest.mark.parametrize(("progress", "answer", "names", "minutes"), [
    (None, "", [("正在找", "now"), ("读", ""), ("写", "")], 8),
    ({"stage": "reading", "done": 0, "total": 6}, "", [("找到了", "done"), ("正在读", "now"), ("写", "")], 8),
    ({"stage": "reading", "done": 3, "total": 6}, "", [("找到了", "done"), ("正在读", "now"), ("写", "")], 6),
    ({"stage": "planning"}, "", [("找到了", "done"), ("读完了", "done"), ("正在写", "now")], 5),
    ({"stage": "writing"}, "", [("找到了", "done"), ("读完了", "done"), ("正在写", "now")], 5),
    ({"stage": "writing"}, "写了一段", [("找到了", "done"), ("读完了", "done"), ("正在写", "now")], 2),
    ({"stage": "checking"}, "写完了", [("找到了", "done"), ("读完了", "done"), ("正在写", "now")], 1),
    ({"stage": "以后才有的一步"}, "", [("正在找", "now"), ("读", ""), ("写", "")], 5),
])
def test_three_steps_and_the_minutes_left(progress, answer, names, minutes):
    state = ask_wait.progress(_row(progress, answer), USUAL)
    assert _names(state) == names and state["minutes"] == minutes


def test_what_the_reader_is_told_at_each_step():
    finding = ask_wait.progress(_row(), USUAL)
    assert finding["steps"][0]["note"] == "已经有 8 段，还在找"
    reading = ask_wait.progress(_row({"stage": "reading", "done": 2, "total": 6}), USUAL)
    assert reading["steps"][0]["note"] == "8 段原文，出自 5 篇"
    assert reading["steps"][1]["note"] == "分 6 批读，读完 2 批" and reading["steps"][1]["part"] == 33
    # 列提纲算在写的那一步里，说明现在在做什么。
    planning, writing = (ask_wait.progress(_row({"stage": stage}), USUAL) for stage in ("planning", "writing"))
    assert planning["steps"][2]["note"] == "先定好每一节讲哪几件事" and writing["steps"][2]["note"].startswith("写完")
    assert planning["steps"][2]["part"] < writing["steps"][2]["part"] and planning["minutes"] == writing["minutes"]
    # 只读一部分的不分批，找到就写。
    fast = ask_wait.progress(_row(depth="fast"), {"find": 8.0, "read": 180.0, "write": 60.0, "check": 0.0})
    assert fast["minutes"] == 2


def test_empty_row_does_not_break():
    state = ask_wait.progress({"stats": None, "answer": None, "citations": None}, dict(ask_wait.TYPICAL["full"]))
    assert state["stage"] == "finding" and state["minutes"] >= 1


def _passage(article, text, ord_=0, **extra):
    return {"article_id": article, "ord": ord_, "text": text, "title": f"第 {article} 篇", "author": "方伟",
            "date": "2026-01-01", "url": f"/articles/{article}", **extra}


def test_glimpses_pick_the_authors_reasoning_and_rotate_by_step():
    passages = [
        _passage(n, f"第{n}家店的成本低，所以商品能卖得比别人便宜，会员愿意续费，一年赚的钱几乎都来自会员费。")
        for n in range(1, 8)
    ]
    first = ask_wait.glimpses(passages, ["会员费"], 0)
    assert [item["title"] for item in first] == ["第 1 篇", "第 2 篇", "第 3 篇"]
    assert first[0]["url"] == "/articles/1" and first[0]["author"] == "方伟"
    assert ask_wait.glimpses(passages, ["会员费"], 0) == first
    assert [item["title"] for item in ask_wait.glimpses(passages, ["会员费"], 1)] == ["第 4 篇", "第 5 篇", "第 6 篇"]


def test_glimpses_skip_screenshots_dialogue_english_and_hidden_ones():
    good = "成本低所以能卖得便宜，会员愿意续费，一年赚的钱几乎都来自会员费这一块。"
    bad = [
        _passage(1, good, ord_=20003),
        _passage(2, "王小明：" + good),
        _passage(3, "Costco makes money on membership fees because its margin is capped at a very low level."),
        _passage(4, good, withheld=True),
        _passage(5, "太短。"),
        _passage(6, "看这个链接 https://example.com ，" + good),
        _passage(7, ""),
    ]
    assert ask_wait.glimpses(bad, [], 0) == []
    # 不够三条就不摆这一块；同一篇只取一句。
    assert ask_wait.glimpses([*bad, _passage(8, good), _passage(8, good + good)], [], 0) == []
