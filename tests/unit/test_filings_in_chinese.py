"""给概览上的英文原因配中文：一家一次请求，接口不通就停，数对不上的接着译下一家。

库和页面见 integration/test_filing_pages。
"""

import pytest

from researchlib import ask_chinese
from researchlib.filings import in_chinese
from researchlib.filings.in_chinese import Said

REASONS = [
    Said("甲公司", "雨伞", "due to more rain.", "2026年第三季度", "Umbrella revenue grew in {Q3}"),
    Said("甲公司", "雨衣", "due to less wind.", "2026年第三季度", "Raincoat revenue fell"),
    Said("乙公司", "雨鞋", "due to 12% more stores."), Said("丙公司", "雨帽", "due to more tourists."),
]


@pytest.fixture
def saved(monkeypatch) -> list[tuple]:
    kept: list[tuple] = []
    monkeypatch.setattr(in_chinese, "_save", lambda _conn, *row: kept.append(row))
    return kept


def answering(monkeypatch, answer) -> list[tuple]:
    """answer：给一家公司的几句，交回 {第几处: 译文} 或者没成的原因。"""
    asked: list[tuple] = []

    def translated(_settings, texts, _usage, *, about, shorter):
        asked.append((texts, about, shorter))
        reply = answer(texts)
        if isinstance(reply, str):
            return {}, {"wrong": {str(at): [reply] for at in texts}}
        return reply, {}

    monkeypatch.setattr(ask_chinese, "translated", translated)
    return asked


def test_one_request_for_each_company(monkeypatch, saved):
    asked = answering(monkeypatch, lambda texts: {at: f"译文{at}" + "。" * (at - 1) for at in texts})
    said: list[str] = []
    assert in_chinese.translate(None, None, REASONS, {}, said.append) == {"done": 4, "wrong": 0, "silent": 0}
    assert [(len(texts), shorter) for texts, _about, shorter in asked] == [(2, set()), (1, set()), (1, set())]
    assert "甲公司在财报里" in asked[0][1] and "比的是2026年第三季度和上年同期" in asked[0][1]
    assert asked[0][1].endswith(
        "第 1 处：雨伞。前面是「Umbrella revenue grew in {Q3}」\n第 2 处：雨衣。前面是「Raincoat revenue fell」")
    assert saved[:2] == [("due to more rain.", "译文1。", ""), ("due to less wind.", "译文2。", "")]
    assert said[0] == "甲公司 雨伞：译文1。 ← due to more rain."


def test_two_companies_without_a_reply_end_the_run(monkeypatch, saved):
    asked = answering(monkeypatch, lambda _texts: ask_chinese.NO_REPLY)
    assert in_chinese.translate(None, None, REASONS, {}, print) == {"done": 0, "wrong": 0, "silent": 4}
    assert len(asked) == in_chinese.SILENT and not saved


def test_wrong_figures_are_not_taken_for_a_dead_line(monkeypatch, saved):
    asked = answering(monkeypatch, lambda _texts: "原文里没有 21%")
    assert in_chinese.translate(None, None, REASONS, {}, print) == {"done": 0, "wrong": 4, "silent": 0}
    assert len(asked) == 3 and saved[2] == ("due to 12% more stores.", "", "原文里没有 21%")


def test_a_long_one_is_asked_for_in_short(monkeypatch, saved):
    """译全了页面上三行放不下：只要最要紧的几条，说明里标出来，少几个数不算错。"""
    long = Said("甲公司", "雨靴", "due to more rain, and " * 10, "2026年第三季度", "Boots grew")
    asked = answering(monkeypatch, lambda texts: {at: "雨多了。" for at in texts})
    in_chinese.translate(None, None, [REASONS[0], long], {}, print)
    _texts, about, shorter = asked[0]
    assert shorter == {2} and "第 1 处：雨伞。前面是" in about and "第 2 处：雨靴，要短。前面是「Boots grew」" in about


def test_showing_keeps_nothing(monkeypatch, saved):
    answering(monkeypatch, lambda texts: {at: "雨多了。" for at in texts})
    assert in_chinese.translate(None, None, REASONS, {}, print, keep=False)["done"] == 4
    assert not saved
