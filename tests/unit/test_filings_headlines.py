"""公告的标题：合不合格怎么查，不合格的怎么重问。公司、人和数都是编的，模型是假的。"""

import json
from types import SimpleNamespace

import pytest

from researchlib import ask_filings
from researchlib.filings import asked, headlines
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


def answered(monkeypatch, *replies: tuple[str, str], body: str = BODY, called: str | None = None):
    prompts, waiting = [], list(replies)

    def chat(settings, messages, **_options):
        assert settings.llm_effort == "low"
        prompts.append(messages[0]["content"])
        return json.dumps(dict(zip(("title", "said"), waiting.pop(0), strict=True)), ensure_ascii=False), "m"

    monkeypatch.setattr(headlines, "chat", chat)
    monkeypatch.setattr(headlines, "replace", lambda one, **changed: SimpleNamespace(**{**vars(one), **changed}))
    settings = SimpleNamespace(llm_provider="deepseek", llm_effort="")
    try:
        return prompts, headlines.ask(settings, "Acme", body, {}, called=called)
    except LLMError as exc:
        return prompts, exc


def test_a_wrong_number_is_pointed_out_once(monkeypatch):
    prompts, found = answered(monkeypatch, ("48 亿美元现金收购 Globex", SAID), (TITLE + "。", SAID.rstrip("。")))
    assert found == {"title": TITLE, "said": SAID} and len(prompts) == 2
    assert "Tim Cook 是库克" in prompts[0] and "48" in prompts[1].removeprefix(prompts[0])


def test_a_second_wrong_number_is_given_up_and_a_second_long_title_is_not(monkeypatch):
    wrong = ("48 亿美元现金收购 Globex", SAID)
    assert "48" in str(answered(monkeypatch, wrong, wrong)[1])
    wordy = ("用 42 亿美元现金收购一家专门做仓库机器人的公司 Globex，每股付 31.50 美元", SAID)
    assert answered(monkeypatch, wordy, wordy)[1]["title"] == wordy[0]


def test_letters_and_figures_stand_apart_from_the_chinese(monkeypatch):
    """模型常写成「42亿美元现金收购Globex」，两件事中间只空一格。"""
    found = answered(monkeypatch, ("42亿美元现金收购Globex", "每股付31.50美元现金，比收盘价高25%。它做仓库机器人。"))[1]
    assert found == {"title": TITLE, "said": "每股付 31.50 美元现金，比收盘价高 25%。它做仓库机器人。"}
    found = answered(monkeypatch, ("用现金收购机器人公司 预计 2028 年完成", SAID))[1]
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


def test_the_official_name_gives_way_and_a_second_time_changes_nothing():
    found = {"title": "可灵再融资 14 亿元", "said": "某某基金占 1.14%。"}
    title, _meta = headlines.put_on("某某科技公告（2027年3月3日，认购及授予回购权（二）之更新）", {}, found)
    assert title == "某某科技公告（2027年3月3日，可灵再融资 14 亿元）"
    assert headlines.put_on(title, {}, found)[0] == title


@pytest.mark.parametrize("name, before", [
    ("2026年第三季度最新业务状况", "2026年第三季度："),
    ("2026年第二季度及上半年之最新营运表现", "2026年第二季度："),
    ("2026年第三季度主要经营数据", "2026年第三季度经营数据："),
    ("2026年首季度客户数据", "2026年首季度客户数据："),
    ("2025年第四季度的盈利预告", "2025年第四季度盈利预告："),
    ("2024年年度业绩预盈", "2024年年度业绩预盈："),
    ("2026年1-9月计提信用及资产减值损失", "2026年1-9月计提减值："),
    ("正面盈利预告", "盈利预告："),
    ("采纳2026年股权激励计划", ""),
    ("回购公司股份方案", ""),
])
def test_periodic_ones_say_which_period_first(name, before):
    """搜「某某三季度业绩」靠标题上的哪一期认。"""
    title, _meta = headlines.put_on(f"某某科技公告（2026年10月27日，{name}）", {}, {"title": "收入降 45%", "said": ""})
    assert title == f"某某科技公告（2026年10月27日，{before}收入降 45%）"
    assert headlines.put_on(title, {}, {"title": "收入降 45%", "said": ""})[0] == title
    was = f"某某科技公告（2026年10月27日，{name}）"
    assert (asked.period(title), ask_filings._periodic(title)) == (asked.period(was), ask_filings._periodic(was))


TABLE = "单位：万元币种：人民币\n\n| 产品 | 2026年1-9月 |\n| --- | --- |\n| 白酒 | 11,292,545.23 |\n"


@pytest.mark.parametrize("told, wrong", [
    ("白酒卖 1,129.25 亿元", []), ("白酒卖 1,139.25 亿元", ["1139.25亿元"]), ("2026 年 1 到 9 月", [])])
def test_figures_from_a_table_are_told_in_hundred_millions(told, wrong):
    assert headlines.made_up(TABLE, told) == wrong
    assert headlines.made_up("代价为人民币23,300百万元。", "作价 233 亿元") == []


def test_a_chinese_announcement_is_asked_in_its_own_way(monkeypatch):
    good = ("白酒卖1,129.25亿元", "2026 年 1 到 9 月的数。直销比批发多，国外只占一点点，经销商少了一些。")
    prompts, found = answered(monkeypatch, good, body=TABLE, called="2026年第三季度主要经营数据")
    assert found == {"title": "白酒卖 1,129.25 亿元", "said": good[1]}
    assert "已经写上「2026年第三季度经营数据：」" in prompts[0] and "美国证监会" not in prompts[0]
    wrong = ("白酒卖 1,139 亿元", good[1])
    prompts, found = answered(monkeypatch, wrong, wrong, body=TABLE, called="收购资产")
    assert "1139亿元" in str(found) and "已经写上" not in prompts[0]
