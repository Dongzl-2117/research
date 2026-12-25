"""公司答五样（怎么赚钱、对手、长处、战略、风险）的原话怎么挑（filings.on_subjects）。"""

import json
import re
from types import SimpleNamespace

import pytest

from researchlib.filings import in_their_words, on_subjects, short_names
from researchlib.filings.in_their_words import Passage

REPORT = SimpleNamespace(id=7, title="2025年年度报告", published_at=None)
SAID = {
    "生意": ("我们向加盟商销售食材和包装，抽成只占收入的3%。", "加盟商须从我们的中央厨房采购全部食材。"),
    "对手": (
        "早餐时段和我们抢生意的主要是便利店。", "城东快餐在三个城市和我们开在同一条街上。", "奶茶店也开始卖汉堡。"),
    "长处": ("菜单只留二十样，多数订单三分钟内出餐。",),
    "战略": ("新开门店的八成将位于县级城市。",),
    "风险": (
        "牛肉全部采购自一家供应商。", "老店的订单被新店分走。", "两个大城市的租约明年到期。", "部分加盟商拖欠货款。"),
}
LINES = [line for lines in SAID.values() for line in lines]
PASSAGES = [Passage(REPORT, at, "业务回顾", line, line) for at, line in enumerate(LINES, start=1)]


@pytest.fixture
def picking(monkeypatch):
    """模型照顺序交回 replies，定稿全留。返回 (挑一家, 每次问的消息, 存下来的)。"""
    asked, saved = [], []
    settings = SimpleNamespace(display_timezone="Asia/Hong_Kong")
    monkeypatch.setattr(in_their_words, "day_key", lambda *_args: "2026-03-25")
    monkeypatch.setattr(on_subjects, "of_company", lambda _conn, _id: PASSAGES)
    monkeypatch.setattr(on_subjects, "save", lambda _conn, table, kind, row: saved.append((table, kind, row)))

    def pick(*replies: str) -> str:
        left = list(replies)

        def chat(_settings, messages, *, usage, json_object):
            asked.append([message["content"] for message in messages])
            marks = re.findall(r"^([A-Z])\. ", asked[-1][1], re.M)
            return left.pop(0) if left else json.dumps({"keep": marks}), "synthetic"

        monkeypatch.setattr(in_their_words, "chat", chat)
        return on_subjects.handle(
            SimpleNamespace(commit=lambda: None), {"id": 3, "title": "甲公司"}, {}, settings=settings, draft=True)

    return pick, asked, saved


def reply(*found: tuple[str, str]) -> str:
    """found：（答的是哪一样, 原话）。"""
    names = dict.fromkeys(name for name, _say in found)
    return json.dumps({"list": [{"point": f"{name}的要点", "found": [
        {"name": name, "at": LINES.index(say) + 1, "say": say} for one, say in found if one == name]}
        for name in names]}, ensure_ascii=False)


def test_each_question_keeps_its_best_few(picking):
    pick, asked, saved = picking
    # 交回来的先后是乱的，存的照五样的先后；一样留两处，风险三处。
    told = pick(reply(*((name, say) for name in ("风险", "对手", "生意", "长处") for say in SAID[name])))
    assert told == "生意 2、对手 2、长处 1、战略 0、风险 3"
    (table, kind, row), = saved
    assert (table, kind, row["status"], row["filings"]) == ("subject_words", "subject_words", "draft", [7])
    kept = [(one["name"], one["said"]) for one in row["words"]]
    assert kept == [(name, say) for name, most in (("生意", 2), ("对手", 2), ("长处", 1), ("风险", 3))
                    for say in SAID[name][:most]]
    # 定稿时五样都列着，没找到的写明没找到。
    system, given = asked[1]
    assert system == on_subjects.CHOOSE and "## 战略：它接下来往哪走\n（没找到）" in given
    assert given.index("## 生意") < given.index("## 对手") < given.index("## 风险")


def test_what_each_place_says_stays_with_it(picking, monkeypatch):
    """定稿交回来的先后是乱的：照五样排好以后，每一处的大意还跟着它，译的人是一处一句对着看的；公司自己起的简称也交代。"""
    pick, _asked, saved = picking
    given = []
    monkeypatch.setattr(short_names, "own", lambda _conn, articles, texts: dict.fromkeys(map(str, articles), texts))
    monkeypatch.setattr(on_subjects, "in_chinese", lambda _settings, _about, words, _usage, learn, *, names: (
        given.append(([(one["said"], gist) for one, gist in zip(words, learn, strict=True)], names)) or []))
    menu, rival = SAID["长处"][0], SAID["对手"][0]
    pick(reply(("对手", rival), ("长处", menu)), json.dumps({
        "keep": ["B", "A"], "learn": {"A": "抢早餐的是便利店", "B": "菜单短出餐快"}, "drop": {}}, ensure_ascii=False))
    assert given == [([(rival, "抢早餐的是便利店"), (menu, "菜单短出餐快")], {"7": [rival, menu]})]
    assert saved[0][2]["stats"]["kept"] == ["抢早餐的是便利店", "菜单短出餐快"]


def test_the_last_of_many_places_is_still_read(monkeypatch):
    """五样各找四到六处，加起来不止二十六处：以前编号只编到 Z，排在最后的「风险」没给模型看就丢了。"""
    words = [{"name": "风险", "about": 1, "title": "", "said": f"第{at}家供应商停了产。"} for at in range(30)]
    given = []

    def chat(_settings, messages, *, usage, json_object):
        given.append(messages[-1]["content"])
        return json.dumps({"keep": ["AD", "A", "AA"], "drop": {"B": "和 A 是一件事"}}, ensure_ascii=False), "synthetic"

    monkeypatch.setattr(in_their_words, "chat", chat)
    kept, why = in_their_words.choose(None, "", "甲公司", ["## 风险"], words, {}, most=lambda _about: 3)
    assert kept == [words[29], words[0], words[26]] and all(one["said"] in given[0] for one in words)
    assert len(why["left"]) == 27 and why["left"][0]["why"] == "和 A 是一件事"


def test_an_answer_to_something_else_is_asked_for_again(picking):
    pick, asked, saved = picking
    slogan = ("愿景", SAID["长处"][0])
    pick(reply(("战略", SAID["战略"][0]), slogan), reply(("战略", SAID["战略"][0]), ("长处", SAID["长处"][0])))
    assert len(asked) == 3 and "「」：「菜单只留二十样" in asked[1][-1]
    assert [one["name"] for one in saved[0][2]["words"]] == ["长处", "战略"]


def test_a_company_that_answers_nothing_is_not_asked_every_night(picking):
    pick, asked, saved = picking
    assert pick(json.dumps({"list": []})) == "生意 0、对手 0、长处 0、战略 0、风险 0"
    assert len(asked) == 1 and saved[0][2]["words"] == []


def test_the_examples_are_in_the_form_they_ask_for():
    """例子就是模型照着写的样子：五样一样一组，定稿的例子里每一处要么留、要么说了为什么不留。"""
    example = json.loads(re.search(r"^\{.*\}$", on_subjects.PROMPT, re.M)[0])
    assert [group["found"][0]["name"] for group in example["list"]] == list(on_subjects.NAMES) == list(
        on_subjects.ASKED)
    chosen = json.loads(re.search(r"^\{.*\}$", on_subjects.CHOOSE, re.M)[0])
    assert sorted([*chosen["keep"], *chosen["drop"]]) == sorted(chosen["learn"])
    assert all(chosen["learn"][mark] for mark in chosen["keep"])
    assert not any(chosen["learn"][mark] for mark in chosen["drop"])
