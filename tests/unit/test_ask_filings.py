"""回答里写「最近一季」的，标的要真是那家公司最近的一份财报（ask_filings）。"""

import pytest

from researchlib import ask_filings

OLD = "青石洗衣2026财年第三季度报告（截至2026年2月）"
NEW = "青石洗衣2027财年第一季度报告（截至2026年8月）"
LATEST = {"青石洗衣": NEW}


def _filed(title: str, date: str = "2026-04-02") -> dict:
    return {"title": title, "date": date, "official": True}


ARTICLE = {"title": "青石洗衣为什么打折", "date": "2026-05-01", "official": False}


@pytest.mark.parametrize(("title", "when"), [
    (OLD, "截至2026年2月那一季"),
    ("青石洗衣2026年第三季度报告", "2026年第三季度"),
    ("青石洗衣2025年第四季度及全年业绩公告", "2025年第四季度"),
    ("青石洗衣截至2026年9月底的季度及半年业绩公告", "截至2026年9月那一季"),
    ("青石洗衣2026年中期业绩公告", "2026年上半年"), ("青石洗衣2026年半年度报告", "2026年上半年"),
    ("青石洗衣2026财年年度报告（截至2026年5月）", "2026财年"), ("青石洗衣2025年全年业绩公告", "2025年"),
    ("没有写哪一期", ""),
])
def test_a_title_says_which_period(title, when):
    assert ask_filings.period(title) == when


@pytest.mark.parametrize(("said", "right"), [
    ("最近一个季度毛利率降了", "截至2026年2月那一季毛利率降了"),
    ("最近一季的毛利率", "截至2026年2月那一季的毛利率"),
    ("最新季度毛利率降了", "截至2026年2月那一季毛利率降了"),
    ("最近的一个财季里", "截至2026年2月那一季里"),
    ("最近一期财报说", "截至2026年2月那一季的财报说"),
    ("最近一份季报说", "截至2026年2月那一季的季报说"),
    ("最新财报显示", "截至2026年2月那一季的财报显示"),
    ("最近两个季度都在降", "最近两个季度都在降"),
    ("最近三个月降了", "最近三个月降了"),
])
def test_the_latest_quarter_of_an_older_filing_gets_its_own_name(said, right):
    assert ask_filings.told(said, [_filed(OLD)], LATEST) == right


def test_only_a_filing_that_is_not_the_newest_is_renamed():
    said = "最近一季毛利率升了"
    assert ask_filings.told(said, [_filed(NEW)], LATEST) == said
    assert ask_filings.told(said, [_filed(OLD), _filed(NEW)], LATEST) == said
    assert ask_filings.told(said, [ARTICLE], LATEST) == said
    assert ask_filings.told(said, [_filed(OLD)], {}) == said
    # 几份都是早先的，说的是里面最近的那份；作者写的不算。
    older = _filed("青石洗衣2026财年第二季度报告（截至2025年11月）", "2026-01-05")
    assert ask_filings.told(said, [older, ARTICLE, _filed(OLD)], LATEST) == "截至2026年2月那一季毛利率升了"


def test_a_document_without_a_period_is_not_the_latest_quarter():
    """业绩电话会讲的是那一季；招股书、投资者问答、访谈不是一期一份，不拿它们改「最近一季」。"""
    said = "最近一季毛利率降了"
    call, talk = (_filed(f"青石洗衣{name}") for name in (
        "业绩电话会（2026财年第三季度，截至2026年2月）", "投资者问答（2026年2月20日）"))
    assert ask_filings.told(said, [call], LATEST) == "截至2026年2月那一季毛利率降了"
    assert ask_filings.told(said, [talk], LATEST) == said


def test_an_announcement_of_a_quarter_is_one_of_its_reports():
    """一年只出两份财报的公司，三季度卖得怎么样只登在公告里；讲融资的公告不是哪一季的。A 股公司每季都有季报，另登的经营
    数据、预告、计提不算。"""
    said = "最近一季卖得少了"
    quarter, *others = (_filed(f"青石洗衣公告（2026年4月{day}日，{about}）") for day, about in (
        (20, "2026年第一季度最新业务状况"), (22, "向青石机器人投资3亿元"), (25, "2026年第一季度主要经营数据"),
        (15, "2026年第一季度业绩预告"), (29, "2025年第四季度计提资产减值准备")))
    assert ask_filings.told(said, [quarter], LATEST) == "2026年第一季度卖得少了"
    assert {ask_filings.told(said, [one], LATEST) for one in others} == {said}


def test_each_sentence_of_the_opening_goes_by_what_it_cites():
    places = {1: _filed(NEW, "2026-10-03"), 2: _filed(OLD), 3: ARTICLE}
    lead = "最近一季毛利率升了[1]。最近一个季度降了，因为关税。这笔钱是客人出的[2]。最近一季他也买了[3]。"
    assert ask_filings.dated(lead, places, LATEST) == (
        "最近一季毛利率升了[1]。截至2026年2月那一季降了，因为关税。这笔钱是客人出的[2]。最近一季他也买了[3]。")
    assert ask_filings.dated("", places, LATEST) == ""


def test_the_writer_is_told_once_which_filing_is_the_newest():
    told = ask_filings.noted("今天是 2026-12-24。", LATEST)
    assert told.startswith("今天是 2026-12-24。\n") and f"《{NEW}》" in told
    assert ask_filings.noted(told, LATEST) == told
    assert ask_filings.noted("今天是 2026-12-24。", {}) == "今天是 2026-12-24。"
