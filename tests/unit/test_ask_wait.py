"""AI 在后台读的时候页面上写什么（ask_wait）：走到哪一步，还要几分钟，没做成的为什么。"""

import pytest

from researchlib import ask_wait

USUAL = {"find": 30.0, "read": 90.0, "write": 120.0, "check": 60.0}


def _row(progress=None, found=8, **llm):
    return {
        "stats": {"llm": llm, **({"progress": progress} if progress else {})},
        "citations": [{"n": n} for n in range(1, found + 1)],
    }


@pytest.mark.parametrize(("progress", "text", "part", "minutes"), [
    (None, "按这件事的几个方面，再多找一些原文", 4, 5),
    ({"stage": "reading", "done": 0, "total": 6}, "正在读找到的 8 段原文", 10, 5),
    ({"stage": "reading", "done": 4, "total": 6}, "正在读找到的 8 段原文，分 6 批，读完 4 批", 30, 4),
    ({"stage": "arranging"}, "读完了，正在挑讲得最透的几段，排先后", 40, 3),
    ({"stage": "checking"}, "排好了，从头再看一遍", 80, 1),
])
def test_what_the_reader_is_told_at_each_step(progress, text, part, minutes):
    state = ask_wait.progress(_row(progress), USUAL)
    assert (state["text"], state["part"], state["minutes"]) == (text, part, minutes)
    assert state["stage"] == (progress or {}).get("stage", "finding")


def test_the_bar_never_starts_empty_nor_shows_full_before_it_is_done():
    quick = {"find": 0.0, "read": 0.0, "write": 100.0, "check": 0.0}
    assert ask_wait.progress(_row(), quick)["part"] == 4
    assert ask_wait.progress(_row({"stage": "checking"}), quick)["part"] == 95
    assert ask_wait.progress(_row(), dict.fromkeys(quick, 0.0))["minutes"] == 1


def test_an_empty_row_does_not_break():
    state = ask_wait.progress({"stats": None, "citations": None}, dict(ask_wait.TYPICAL["full"]))
    assert state["stage"] == "finding" and state["minutes"] >= 1


def test_the_button_says_how_long_it_usually_takes():
    assert ask_wait.minutes(USUAL) == 5 and ask_wait.minutes({**USUAL, "check": 61.0}) == 6
    assert ask_wait.minutes(ask_wait.TYPICAL["fast"]) < ask_wait.minutes(ask_wait.TYPICAL["full"])


def test_an_answer_beside_the_article_gets_a_few_words():
    said = [ask_wait.brief(_row({"stage": stage} if stage else None)) for stage in ("", "writing", "checking")]
    assert said == ["正在找原文", "正在写", "正在核对原话"]
    assert ask_wait.is_fast({"llm": {"depth": "fast"}}) and not ask_wait.is_fast(None) and not ask_wait.is_fast({})


@pytest.mark.parametrize("stored, said", [
    ('DeepSeek 接口返回 402：{"error":{"message":"Insufficient Balance"}}', "DeepSeek 的余额用完了。充了值再来一遍。"),
    ('DeepSeek 接口返回 401：{"error":{"code":"invalid"}}', "DeepSeek 不认现在用的密钥，要在 Mac mini 上换一个。"),
    ("DeepSeek 接口返回 429：too many", "DeepSeek 这会儿太忙，没做成。过几分钟再来一遍。"),
    ("DeepSeek 接口返回 503：<html>", "DeepSeek 这会儿太忙，没做成。过几分钟再来一遍。"),
    ("连不上 DeepSeek 接口：<urlopen error [Errno 111]>", "连不上 DeepSeek，没做成。过几分钟再来一遍。"),
    ("DeepSeek 接口返回的不是 JSON", "DeepSeek 交回来的东西读不出来，没做成。可以再来一遍。"),
    ("程序出了错，没做成。可以再来一遍。", "程序出了错，没做成。可以再来一遍。"),
    ("", ""),
])
def test_a_failure_says_what_the_reader_can_do(stored, said):
    assert ask_wait.trouble(stored) == said
