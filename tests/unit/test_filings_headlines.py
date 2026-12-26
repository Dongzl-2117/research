"""美股公告的中文标题：合不合格怎么查，不合格的怎么重问。公司、人和数都是编的，模型是假的。"""

import json
from types import SimpleNamespace

import pytest

from researchlib.filings import headlines
from researchlib.llm import LLMError

BODY = """## Acme to Acquire Globex for $4.2 Billion

Acme will pay $31.50 a share in cash, 25% above the last close. Globex, a maker of warehouse robots, had 2026 revenue of
$610 million. The deal, announced by Tim Cook, is expected to close in the first half of 2028.
"""
TITLE = "42 亿美元现金收购 Globex"
SAID = "每股付 31.50 美元现金，比收盘价高 25%。Globex 做仓库机器人，2026 年收入 6.1 亿美元，预计 2028 年上半年完成。"


def test_a_good_headline_has_nothing_wrong():
    assert headlines.problems("Acme", BODY, TITLE, SAID) == ([], [])


@pytest.mark.parametrize("title, said, wrong", [
    ("48 亿美元现金收购 Globex", SAID, "48"),
    (TITLE, SAID.replace("6.1", "61"), "61"),
    ("宣布收购 Globex", SAID, "宣布"),
    ("收购 Globex（现金）", SAID, "（"),
    ("2026年第四季度收购 Globex", SAID, "2026年第四季"),
    ("Acme to Acquire Globex", "Acme will pay $31.50 a share in cash.", "没有译成中文"),
    (TITLE, "", "两样都要写"),
])
def test_wrong_numbers_and_forbidden_words_must_be_rewritten(title, said, wrong):
    must, _better = headlines.problems("Acme", BODY, title, said)
    assert any(wrong in one for one in must)


@pytest.mark.parametrize("title, said, wrong", [
    ("Acme 用 42 亿美元现金收购 Globex", SAID, "不用写「Acme」"),
    ("用 42 亿美元现金收购一家专门做仓库机器人的公司 Globex，每股付 31.50 美元", SAID, "title 有"),
    (TITLE, SAID * 3, "said 有"),
    (TITLE, "预计明年完成。", "太短"),
    (TITLE, SAID.replace("31.50", "31.50125"), "31.50125"),
])
def test_long_and_wordy_ones_are_only_poor(title, said, wrong):
    must, better = headlines.problems("Acme", BODY.replace("31.50", "31.50125"), title, said)
    assert must == [] and any(wrong in one for one in better)


def asked(monkeypatch, *replies: tuple[str, str]) -> tuple[list[str], dict | Exception]:
    prompts, waiting = [], list(replies)

    def chat(settings, messages, **_options):
        assert settings.llm_effort == "low"
        prompts.append(messages[0]["content"])
        return json.dumps(dict(zip(("title", "said"), waiting.pop(0), strict=True)), ensure_ascii=False), "m"

    monkeypatch.setattr(headlines, "chat", chat)
    monkeypatch.setattr(headlines, "replace", lambda one, **changed: SimpleNamespace(**{**vars(one), **changed}))
    settings = SimpleNamespace(llm_provider="deepseek", llm_effort="")
    try:
        return prompts, headlines.ask(settings, "Acme", BODY, {})
    except LLMError as exc:
        return prompts, exc


def test_a_wrong_number_is_pointed_out_once(monkeypatch):
    prompts, found = asked(monkeypatch, ("48 亿美元现金收购 Globex", SAID), (TITLE + "。", SAID.rstrip("。")))
    assert found == {"title": TITLE, "said": SAID} and len(prompts) == 2
    assert "Tim Cook 是库克" in prompts[0] and "48" in prompts[1].removeprefix(prompts[0])


def test_a_second_wrong_number_is_given_up_and_a_second_long_title_is_not(monkeypatch):
    wrong = ("48 亿美元现金收购 Globex", SAID)
    assert "48" in str(asked(monkeypatch, wrong, wrong)[1])
    wordy = ("用 42 亿美元现金收购一家专门做仓库机器人的公司 Globex，每股付 31.50 美元", SAID)
    assert asked(monkeypatch, wordy, wordy)[1]["title"] == wordy[0]


def test_letters_and_figures_stand_apart_from_the_chinese(monkeypatch):
    """模型常写成「42亿美元现金收购Globex」，两件事中间只空一格。"""
    found = asked(monkeypatch, ("42亿美元现金收购Globex", "每股付31.50美元现金，比收盘价高25%。它做仓库机器人。"))[1]
    assert found == {"title": TITLE, "said": "每股付 31.50 美元现金，比收盘价高 25%。它做仓库机器人。"}
    found = asked(monkeypatch, ("用现金收购机器人公司 预计 2028 年完成", SAID))[1]
    assert found == {"title": "用现金收购机器人公司，预计 2028 年完成", "said": SAID}
    found = headlines._read('{"title": "4000万股换订单", "said": "2000 多人，2027年起，每份 1000 美元，25459689 股"}')
    assert found == {"title": "4,000 万股换订单",
                     "said": "2,000 多人，2027 年起，每份 1,000 美元，25,459,689 股。"}


def test_the_title_keeps_the_company_and_the_day():
    meta = {"lead": "Acme to Acquire Globex", "code": "ACME"}
    found = {"title": TITLE, "said": SAID}
    title, now = headlines.put_on("Acme 公告（2027年3月3日）", meta, found)
    assert title == f"Acme 公告（2027年3月3日，{TITLE}）"
    assert now == {"lead": SAID, "code": "ACME", "headline": found} and meta["lead"] == "Acme to Acquire Globex"
    assert headlines.put_on("Acme 公告（2027年3月3日）", meta, None) == ("Acme 公告（2027年3月3日）", meta)
