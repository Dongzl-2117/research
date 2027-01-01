"""公司自述、公司说挑完以后，再对着后来的几份看一遍：过时了的换成后来那句（in_their_words.renewed）。财报都是编的。

读哪几份、摆上页面见 integration/test_filing_pages。
"""

import json
from datetime import UTC, date, datetime
from types import SimpleNamespace

import pytest

from researchlib.filings import in_their_words, on_theses
from researchlib.filings.books import Filing
from researchlib.filings.in_their_words import Passage
from researchlib.filings.ledger import Period

SETTINGS = SimpleNamespace(display_timezone="Asia/Hong_Kong")


def filing(id_: int, title: str, end: date, span: str) -> Filing:
    return Filing(id_, title, 1, Period.of(title, end, span, "hk"), datetime(*end.timetuple()[:3], tzinfo=UTC), "")


YEAR = filing(1, "2025年年度报告", date(2025, 12, 31), "FY")
HALF = filing(2, "2026年中期业绩公告", date(2026, 6, 30), "H1")
QUARTER = filing(3, "2026年第三季度业绩公告", date(2026, 9, 30), "Q")
TRIAL = "我们将在三家门店试卖早餐，视结果决定是否推广。"
KITCHEN = "加盟商须从我们的中央厨房采购全部食材，不得自行外购。"
BEEF = "牛肉价格一年内上涨三成，我们没有提价，门店利润减半。"
SPREAD = "早餐时段已推广至七成门店，沿用原有的店面和人手。"
CHEAPER = "牛肉价格自五月起回落，门店利润已恢复至涨价以前的水平。"
EVERYWHERE = "早餐时段已推广至全部门店，每家店一天多做八十单。"
AFTER = [Passage(QUARTER, 3, "业务回顾", EVERYWHERE, EVERYWHERE),
         Passage(HALF, 7, "业务回顾", SPREAD + CHEAPER, SPREAD + CHEAPER)]


def quote(name: str, said: str, about: int, one: Filing = YEAR) -> dict:
    return {"name": name, "article_id": one.id, "ord": 5, "title": one.title, "heading": "", "text": said, "said": said,
            "zh": "", "about": about, "date": f"{one.published_at:%Y-%m-%d}"}


WORDS = [quote("试卖早餐", TRIAL, 1), quote("中央厨房供货", KITCHEN, 2), quote("牛肉涨价", BEEF, 4)]
WHY = {"kept": ["先试再铺开", "食材只能跟它买", "成本它自己扛"], "left": [{"name": "开店数"}]}


def answering(monkeypatch, *replies: dict | str) -> list:
    left, asked = list(replies), []

    def chat(_settings, messages, *, usage, json_object):
        assert json_object
        asked.append([message["content"] for message in messages])
        said = left.pop(0)
        return said if isinstance(said, str) else json.dumps(said, ensure_ascii=False), "synthetic"

    monkeypatch.setattr(in_their_words, "chat", chat)
    return asked


def renew(words: list[dict] = WORDS, after: list[Passage] = AFTER, **more) -> tuple[list[dict], dict, list[str]]:
    return in_their_words.renewed(SETTINGS, "甲公司", words, WHY, after, {}, **{"called": "冒号前面是小标题", **more})


def test_what_changed_since_is_said_in_the_later_words(monkeypatch):
    """试卖早餐后来铺开了，牛肉后来落价了：换成后来那句，别的不动。换下来的记着为什么。"""
    asked = answering(monkeypatch, {
        "look": {"A": "九月已经进了全部门店", "B": "没提到", "C": "牛肉落价了"},
        "words": [
            {"mark": "A", "at": 1, "say": EVERYWHERE, "name": "早餐时段"}, {"mark": "C", "at": 2, "say": CHEAPER}],
        "gone": []})
    words, why, wrong = renew(retitle=True)
    assert [(one["name"], one["said"], one["about"], one["article_id"], one["date"]) for one in words] == [
        ("早餐时段", EVERYWHERE, 1, 3, "2026-09-30"), ("中央厨房供货", KITCHEN, 2, 1, "2025-12-31"),
        ("牛肉涨价", CHEAPER, 4, 2, "2026-06-30")]
    assert not wrong and WHY["kept"][0] == "先试再铺开"  # 传进来的不改
    assert why["kept"] == ["九月已经进了全部门店", "食材只能跟它买", "牛肉落价了"]
    assert why["left"] == [
        {"name": "开店数"},
        {"name": "试卖早餐", "said": TRIAL, "about": 1, "learn": "先试再铺开",
         "why": "后来变了：九月已经进了全部门店", "now": EVERYWHERE},
        {"name": "牛肉涨价", "said": BEEF, "about": 4, "learn": "成本它自己扛",
         "why": "后来变了：牛肉落价了", "now": CHEAPER}]
    assert why["looked"][1] == {"name": "中央厨房供货", "said": KITCHEN, "look": "没提到"}
    assert in_their_words.swapped(WORDS, words) == ["后来变了，换掉 2 处"]
    (system, given), = asked
    assert "怎么抄：" in system and "一处最多 110 个汉字" in system and "EXAMPLE" not in system
    assert given.startswith("甲公司\n\n《2026年第三季度业绩公告》，2026-09-30 发布\n\n## 业务回顾\n[1] 早餐时段")
    assert given.endswith(
        f"\n\n# 摆着的几处（冒号前面是小标题）\nA. 〔2025年年度报告，2025-12-31〕试卖早餐：{TRIAL}\n"
        f"B. 〔2025年年度报告，2025-12-31〕中央厨房供货：{KITCHEN}\nC. 〔2025年年度报告，2025-12-31〕牛肉涨价：{BEEF}")


def test_nothing_is_asked_when_nothing_came_later(monkeypatch):
    asked = answering(monkeypatch, {"words": [], "gone": []})
    assert renew(after=[]) == (WORDS, WHY, [])
    latest = [quote("早餐时段", EVERYWHERE, 1, QUARTER)]
    assert renew(latest) == (latest, WHY, []) and not asked
    # 有早有晚的，只问早的那处；编号还是它原来那个。
    words, why, _wrong = renew([*latest, WORDS[1]])
    assert "\nB. 〔2025年年度报告" in asked[0][1] and "A. 〔" not in asked[0][1]
    assert words == [*latest, WORDS[1]] and in_their_words.swapped(words, words) == []
    assert why["kept"] == WHY["kept"][:2] and why["looked"] == [{"name": "中央厨房供货", "said": KITCHEN, "look": ""}]


def test_a_title_that_says_what_is_asked_stays(monkeypatch):
    """论点下面的「公司说」，小标题就是那条论点；搜索里答的是「战略」。模型写了新的也不换。"""
    answering(monkeypatch, {"words": [{"mark": "A", "at": 1, "say": EVERYWHERE, "name": "早餐时段"}]})
    assert [one["name"] for one in renew()[0]] == ["试卖早餐", "中央厨房供货", "牛肉涨价"]


def test_what_no_longer_holds_is_taken_away(monkeypatch):
    """不算数了、后来又没有一句接得上的拿掉；接替的那句别处已经摆着，也算拿掉。至少剩几处的，多的不拿。"""
    gone = {"look": {"C": "不涨了"}, "words": [], "gone": ["C", "K", {}]}
    answering(monkeypatch, gone, gone)
    words, why, wrong = renew()
    assert [one["name"] for one in words] == ["试卖早餐", "中央厨房供货"] and not wrong
    assert why["kept"] == WHY["kept"][:2] and why["left"][-1]["why"] == "后来变了：不涨了"
    assert why["left"][-1]["now"] == ""
    assert in_their_words.swapped(WORDS, words) == ["后来变了，拿掉 1 处"]
    words, why, _wrong = renew(least=3)
    assert words == WORDS and why["kept"] == WHY["kept"] and why["left"] == WHY["left"]
    shown = [*WORDS[:2], quote("早餐时段", EVERYWHERE, 3, QUARTER)]
    answering(monkeypatch, {"words": [{"mark": "A", "at": 1, "say": "早餐时段已推广至全部门店"}], "gone": []})
    assert [one["name"] for one in renew(shown)[0]] == ["中央厨房供货", "早餐时段"]


def test_a_quote_that_cannot_be_used_is_asked_for_again(monkeypatch):
    """抄错了字的、抄的那份没有原来那句晚的，请它改一次；还是不行，照旧摆原来那句。头一回就对的，第二回没再写也算。"""
    words = [quote("早餐时段", SPREAD, 1, HALF), WORDS[2]]
    made_up = {"mark": "B", "at": 2, "say": "牛肉已经不涨价了。", "thesis": 1}
    same_day, later = {"mark": "A", "at": 2, "say": SPREAD}, {"mark": "A", "at": 1, "say": EVERYWHERE}
    asked = answering(monkeypatch, {"words": [later, made_up]}, "没有")
    assert [one["said"] for one in renew(words)[0]] == [EVERYWHERE, BEEF] and len(asked) == 2
    asked = answering(monkeypatch, {"words": [made_up, same_day]}, {"words": [later, made_up]})
    now, why, wrong = renew(words)
    assert [one["article_id"] for one in now] == [3, 1] and [one["said"] for one in now] == [EVERYWHERE, BEEF]
    assert wrong == ["「牛肉涨价」：「牛肉已经不涨价了。」在财报里找不到，要一字不差地照抄"] and len(why["left"]) == 2
    assert "- 「早餐时段」抄的这句没有原来那句晚" in asked[1][-1] and f"- {wrong[0]}" in asked[1][-1]


def test_two_places_do_not_share_a_sentence(monkeypatch):
    """从同一段里抄，各跳过一截，后半句是同一句：请它换一句，换不出来的那处照旧摆原来那句。"""
    opened, paid, profit = "上半年新开门店七十家。", "九成由加盟商出资，总部只派店长。", "门店利润已恢复至涨价以前。"
    after = [Passage(HALF, 7, "业务回顾", opened + paid + profit, opened + paid + profit)]
    first = {"mark": "A", "at": 1, "say": f"{opened}……{profit}"}
    asked = answering(monkeypatch, {
        "look": {"A": "某个时候的：开了七十家"}, "words": [first, {"mark": "C", "at": 1, "say": f"{paid}……{profit}"}]},
        {"words": [first]})
    words, why, wrong = renew(after=after)
    assert [one["said"] for one in words] == [f"{opened}……{profit}", KITCHEN, BEEF] and not wrong
    assert asked[1][-1].startswith("有几处用不了：\n- 「牛肉涨价」抄的和「试卖早餐」那处有一句是重的\n")
    assert asked[1][-1].endswith("改不好的那一处就不换，从 words 里去掉。")
    # 是哪一种，只记在 looked 里。
    assert why["left"][-1]["why"] == "后来变了：开了七十家" and why["kept"][0] == "开了七十家"
    assert why["looked"][0]["look"] == "某个时候的：开了七十家"
    # 改的那一回照抄头一回已经换上的，也不要。
    answering(monkeypatch, {"words": [first, {"mark": "C", "at": 1, "say": "牛肉落价了"}]},
              {"words": [{**first, "mark": "C", "say": profit}]})
    words, _why, wrong = renew(after=after)
    assert words[2]["said"] == BEEF and wrong == ["「牛肉涨价」抄的和「试卖早餐」那处有一句是重的"]
    # 没问的那处（本来就是新的）摆着半句，也算重。
    shown = [quote("门店利润", f"{paid}……{profit}", 2, HALF), WORDS[2]]
    asked = answering(monkeypatch, *[{"words": [{"mark": "B", "at": 1, "say": f"{opened}……{profit}"}]}] * 2)
    words, _why, wrong = renew(shown, after)
    assert words == shown and wrong == ["「牛肉涨价」抄的和「门店利润」那处有一句是重的"]


def test_one_sentence_may_answer_two_questions_in_search(monkeypatch):
    """搜索里一回只摆答一样的：「风险」和「业务：牛肉」都能是牛肉落价那句，别处已经摆着的也照换。"""
    words = [quote("风险", BEEF, 5), quote("业务：牛肉", BEEF, 6), quote("战略", CHEAPER, 4, HALF)]
    both = {"words": [{"mark": mark, "at": 2, "say": CHEAPER} for mark in "AB"]}
    asked = answering(monkeypatch, both)
    now, _why, wrong = renew(words, twice=True)
    assert [(one["name"], one["said"]) for one in now] == [
        ("风险", CHEAPER), ("业务：牛肉", CHEAPER), ("战略", CHEAPER)] and not wrong
    assert "两处不抄同一句" not in asked[0][0]
    # 公司页上几处一起摆的，只换一处。
    asked = answering(monkeypatch, both, both)
    now, _why, wrong = renew(words[:2])
    assert [one["said"] for one in now] == [CHEAPER, BEEF] and "两处不抄同一句" in asked[0][0]
    assert wrong == ["「业务：牛肉」和前面一处抄的是同一句"]


@pytest.mark.parametrize("said", ["都没变", "[]", '{"look": {}}', '{"words": 3, "gone": "A"}'])
def test_an_answer_that_cannot_be_read_changes_nothing(monkeypatch, said):
    asked = answering(monkeypatch, said, said)
    words, why, wrong = renew()
    assert words == WORDS and why["kept"] == WHY["kept"] and why["left"] == WHY["left"]
    assert wrong == ["交回来的不是说好的那个 JSON 对象"] and len(asked) == 2


def test_repairing_one_thesis_keeps_what_was_looked_at():
    """只重配一条的时候，别的几条对过后来几份的记录也留着；论点没了的不留。"""
    def one(name, said):
        return {"name": name, "said": said, "about": 1}

    def look(name):
        return {"name": name, "said": "原话", "look": "没提，照旧"}

    before = {"words": [one("加盟", "新店多半是老加盟商开的")], "stats": {"looked": [look("加盟"), look("拿掉的")]}}
    new = [one("供货", "食材占到八成五")]
    _words, stats = on_theses._beside(before, ["加盟", "供货"], new, {"looked": [look("供货")]})
    assert [each["name"] for each in stats["looked"]] == ["加盟", "供货"]
