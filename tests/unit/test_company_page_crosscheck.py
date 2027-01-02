"""公司页对着全库核：找来的段落和页面一起交给模型，报出来的要引得出原话、数要有出处，再复核一遍才换。"""

import json
from datetime import date

import numpy
import pytest

from researchlib.company_page import crosscheck, material, prompts
from researchlib.llm import REFUSED, LLMError

TODAY = date(2027, 1, 2)
SOURCES = {
    "/articles/1?chunk=0": {"article_id": 1, "ord": 0, "title": "甲的官司", "date": "2024-03-01", "author": "王小明",
                            "text": "2024 年 3 月，乙公司起诉甲，案子还没有判。"},
    "/articles/2?chunk=3": {"article_id": 2, "ord": 3, "title": "一单赚多少", "date": "2024-09-01", "author": "王小明",
                            "text": "每单收入 3.86 元，成本 4.13 元，每单亏 0.34 元。"},
}
LATER = {"article_id": 9, "ord": 2, "title": "甲的公告", "heading": "", "date": "2026-11-20", "author": "公司财报",
         "text": "2026 年 11 月，法院判甲胜诉，乙公司的起诉被驳回。"}
LAWSUIT = "乙公司 2024 年 3 月起诉了甲[](/articles/1?chunk=0)。"
ORDER = "一单还亏 0.34 元[](/articles/2?chunk=3)。"


def _body(*paras: str) -> dict:
    return {"lead": ["甲做零售。"], "sections": [{"kind": "blocks", "title": "公司分析", "items": [
        {"key": "moat", "title": "护城河", "parts": [{"head": "", "paras": list(paras)}]}]}]}


def _check(*paras: str, found: dict | None = None, again: dict | None = None):
    """found：{第几句: bad}，again：{第几处: {"ok"…}}，没给的照收。返回结果和问过的话。"""
    asked = []

    def ask(step, messages, *, json_object):
        asked.append((step, messages[1]["content"]))
        if step == "check":
            return json.dumps({"all": [{"s": s, "bad": bad} for s, bad in (found or {}).items()]})
        given = {n: {"ok": True} for n in range(1, 11)} | (again or {})
        return json.dumps({"all": [{"s": n, **said} for n, said in given.items()]})

    def find(texts, cited):
        return [[LATER] if "起诉" in text else [] for text in texts]

    done = crosscheck.check(ask, "甲", _body(*paras), SOURCES, find, today=TODAY)
    return done, done["body"]["sections"][0]["items"][0]["parts"][0]["paras"], asked


# LATER 编在页面引的两段后面。
WON = {"kind": "后来有结果", "by": [3], "quote": "法院判甲胜诉", "why": "判了", "calc": "",
       "new": "乙公司 2024 年 3 月起诉了甲，2026 年 11 月法院判甲胜诉[1][3]。"}


def test_what_came_of_it_is_found_elsewhere_and_added():
    done, paras, asked = _check(LAWSUIT, ORDER, found={1: WON})
    assert "法院判甲胜诉，乙公司的起诉被驳回" in asked[0][1] and [step for step, _ in asked] == ["check", "recheck"]
    assert paras[0] == ("乙公司 2024 年 3 月起诉了甲，2026 年 11 月法院判甲胜诉"
                        "[](/articles/1?chunk=0)[](/articles/9?chunk=2)。")
    assert paras[1] == ORDER and len(done["applied"]) == 1 and done["asked"] == 2


@pytest.mark.parametrize("change, why", [
    ({"quote": "法院判乙胜诉"}, "引的那一句"),
    ({"new": "2026 年 11 月法院判甲胜诉。"}, "没标出处"),
    ({"new": "2026 年 11 月法院判甲胜诉，赔了 35 亿元[1][3]。"}, "没写怎么算"),
    ({"new": "2025 年法院判甲胜诉[1][3]。"}, "年份"),
])
def test_a_change_that_cannot_be_shown_is_not_made(change, why):
    done, paras, asked = _check(LAWSUIT, ORDER, found={1: {**WON, **change}})
    assert paras == [LAWSUIT, ORDER] and why in done["refused"][0]["refused"]
    assert "程序没核过" in asked[1][1]  # 复核时告诉它哪里没核过，给一次改好的机会


def test_the_second_reading_sees_what_was_found_beside_the_cited_passage():
    _, _, asked = _check(LAWSUIT, ORDER, found={
        1: {**WON, "by": [1], "quote": "乙公司起诉甲", "new": "乙公司告了甲[1]。"}})
    assert LATER["text"] in asked[1][1]


def test_the_second_reading_can_mend_what_the_program_could_not_follow():
    bad = {**WON, "quote": "法院判乙败诉"}
    done, paras, _ = _check(LAWSUIT, ORDER, found={1: bad}, again={1: {"ok": True, "quote": "法院判甲胜诉"}})
    assert "法院判甲胜诉" in paras[0] and done["applied"][0]["quote"] == "法院判甲胜诉"


def test_a_change_the_second_reading_passed_over_is_asked_again():
    half = {"kind": "说满了", "by": [2], "quote": "每单亏 0.34 元", "why": "是王小明算的", "calc": "",
            "new": "王小明算，一单还亏 0.34 元[2]。"}
    rounds = []

    def ask(step, messages, *, json_object):
        if step == "check":
            return json.dumps({"all": [{"s": 1, "bad": WON}, {"s": 2, "bad": half}]})
        rounds.append(messages[1]["content"])
        return "坏的" if len(rounds) == 1 else json.dumps({"all": [{"s": 1, "ok": True}]})

    done = crosscheck.check(ask, "甲", _body(LAWSUIT, ORDER), SOURCES, lambda texts, _: [[LATER], []], today=TODAY)
    assert len(rounds) == 3 and len(done["applied"]) == 2


def test_only_the_passage_it_points_to_can_be_changed():
    right = {"kind": "出处错了", "by": [3], "quote": "法院判甲胜诉", "why": "在公告里", "calc": ""}
    said = "法院判甲胜诉[](/articles/1?chunk=0)。"
    _, paras, _ = _check(said + "乙公司起诉过甲[](/articles/1?chunk=0)。",
                         found={1: {**right, "by": [2], "new": "法院判甲胜诉[2]。"}})
    assert paras[0].startswith("法院判甲胜诉[](/articles/9?chunk=2)。")
    done, paras, _ = _check(said + "乙公司起诉过甲[](/articles/1?chunk=0)。",
                            found={1: {**right, "by": [2], "new": "法院判甲胜诉[1]。"}})
    assert paras[0].startswith(said) and done["refused"]


def test_a_year_is_not_added_while_the_passage_is_recent():
    dated = {"kind": "情形变了", "by": [1], "quote": "案子还没有判", "why": "没写年份", "calc": "",
             "new": "2024 年，乙公司起诉了甲[1]。"}
    for day, changed in (("2025-08-01", False), ("2024-03-01", True)):
        sources = {**SOURCES, "/articles/1?chunk=0": {**SOURCES["/articles/1?chunk=0"], "date": day}}
        answers = {"check": {"all": [{"s": 1, "bad": dated}]}, "recheck": {"all": [{"s": 1, "ok": True}]}}
        done = crosscheck.check(lambda step, *_, json_object, a=answers: json.dumps(a[step]), "甲",
                                _body("乙公司起诉了甲[](/articles/1?chunk=0)。"), sources, lambda texts, _: [[]],
                                today=TODAY)
        assert bool(done["applied"]) is changed


def test_the_second_reading_can_turn_a_change_down_or_word_it_better():
    done, paras, _ = _check(LAWSUIT, ORDER, found={1: WON}, again={1: {"ok": False, "why": "不是同一件官司"}})
    assert paras == [LAWSUIT, ORDER] and "不是同一件官司" in done["refused"][0]["refused"]
    better = "乙公司 2024 年 3 月起诉甲，2026 年 11 月败诉[1][3]。"
    _, paras, _ = _check(LAWSUIT, ORDER, found={1: WON}, again={1: {"ok": True, "new": better}})
    assert paras[0].startswith("乙公司 2024 年 3 月起诉甲，2026 年 11 月败诉")


def test_a_figure_the_author_got_wrong_is_worked_out_again():
    wrong = {"kind": "数对不上", "by": [1], "quote": "每单收入 3.86 元，成本 4.13 元", "why": "4.13 减 3.86 是 0.27",
             "calc": "4.13-3.86=0.27", "new": "一单还亏 0.27 元[1]。"}
    assert _check(ORDER, found={1: wrong})[1] == ["一单还亏 0.27 元[](/articles/2?chunk=3)。"]
    assert _check(ORDER, found={1: {**wrong, "calc": "4.13-3.86=0.37", "new": "一单还亏 0.37 元[1]。"}})[1] == [ORDER]


def test_sums_are_done_by_the_program():
    told = "净利润从 0.27 美元涨到 1.92 美元，用了 11 年；售价 1,163 元"
    assert crosscheck.worked_out("(1.92/0.27)^(1/11)-1=19.5%", told) == [pytest.approx(0.195, abs=0.001)]
    assert crosscheck.worked_out("1163-969=194", told) == []  # 969 资料里没有
    assert crosscheck.worked_out("__import__('os')=1", told) == []


def test_sentences_of_one_paragraph_stay_together():
    every = [crosscheck.Sentence(at, "", [1]) for at, many in enumerate((5, 4, 3, 9)) for _ in range(many)]
    assert [[one.at for one in part] for part in crosscheck.batches(every)] == [[0] * 5, [1] * 4 + [2] * 3, [3] * 9]


def test_a_full_stop_inside_quotation_marks_does_not_end_the_sentence():
    text = "他说「先做大。利润以后再说。」，大家都同意[1]。第二年就赚钱了[2]。"
    assert [one.text for one in crosscheck.sentences(text, 0)] == [
        "他说「先做大。利润以后再说。」，大家都同意[1]。", "第二年就赚钱了[2]。"]


def test_only_the_part_of_a_long_passage_that_tells_it_is_shown():
    item = {"text": "天气很好。" * 200 + "法院判甲胜诉，乙的起诉被驳回。" + "门店很多。" * 200}
    shown = crosscheck._clipped(item, 100, ["乙起诉甲"])["text"]
    assert "乙的起诉被驳回" in shown and len(shown) <= 100


def test_a_passage_the_service_refuses_costs_only_its_own_sentence():
    def ask(step, messages, *, json_object):
        if step == "check" and "一单还亏" in messages[1]["content"].split("句子")[1]:
            raise LLMError(f"HTTP 400 {REFUSED}")
        return json.dumps({"all": [{"s": 1, "bad": WON if step == "check" else None, "ok": True}]})

    done = crosscheck.check(ask, "甲", _body(LAWSUIT, ORDER), SOURCES, lambda texts, cited: [[LATER], []], today=TODAY)
    assert len(done["applied"]) == 1


def test_the_prompts_can_be_filled_in():
    for prompt in (prompts.CROSSCHECK, prompts.RECHECK):
        assert "甲" in prompt.format(name="甲", today="2027-01-02")


def test_passages_beside_the_cited_one_are_found_first():
    """写的时候连上下文一起看，话在隔壁那一段也标成这一段；只给引的那一段看，会把对的话改坏。"""
    places = [(1, 3), (1, 4), (1, 5), (1, 9), (2, 0), (3, 0), (4, 0)]
    near = numpy.array([0.9, 0.6, 0.55, 0.8, 0.95, 0.9, 0.3])
    days = ["2024-01-01"] * 7
    found = material._elsewhere("老板说顾虑太多", {(1, 4)}, "2024-01-01", near, places, days, set(), {})
    assert found == [(1, 3), (1, 5), (2, 0), (3, 0)]
