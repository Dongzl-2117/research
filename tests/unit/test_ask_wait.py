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
    (None, "正在检索相关原文", 4, 5),
    ({"stage": "reading", "done": 0, "total": 6}, "正在阅读 8 段原文", 10, 5),
    ({"stage": "reading", "done": 4, "total": 6}, "正在阅读 8 段原文，已完成 4/6 批", 30, 4),
    ({"stage": "arranging"}, "正在筛选和排列原文", 40, 3),
    ({"stage": "checking"}, "正在复核结果", 80, 1),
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
    assert said == ["正在检索原文", "正在生成回答", "正在核对引文"]
    assert ask_wait.is_fast({"llm": {"depth": "fast"}}) and not ask_wait.is_fast(None) and not ask_wait.is_fast({})


@pytest.mark.parametrize("stored, said", [
    ('DeepSeek 接口返回 402：{"error":{"message":"Insufficient Balance"}}', "DeepSeek 余额不足，请充值后重试。"),
    ('DeepSeek 接口返回 401：{"error":{"code":"invalid"}}', "DeepSeek 密钥无效，请在 Mac mini 上更换。"),
    ("DeepSeek 接口返回 429：too many", "DeepSeek 服务繁忙，请几分钟后重试。"),
    ("DeepSeek 接口返回 503：<html>", "DeepSeek 服务繁忙，请几分钟后重试。"),
    ("连不上 DeepSeek 接口：<urlopen error [Errno 111]>", "无法连接 DeepSeek，请几分钟后重试。"),
    ("DeepSeek 接口返回的不是 JSON", "DeepSeek 返回的内容无法解析，请重试。"),
    ("程序出错，请重试。", "程序出错，请重试。"),
    ("", ""),
])
def test_a_failure_says_what_the_reader_can_do(stored, said):
    assert ask_wait.trouble(stored) == said
