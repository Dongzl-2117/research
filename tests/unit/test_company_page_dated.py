"""旧文章里的情形写成现在的：挑得出来，照新资料改或者补年份，改坏的不采用。模型是编的，不连库。"""

import json
from datetime import date

from researchlib.company_page import dated, prompts

TODAY = date(2027, 1, 2)


def _item(at, day, text):
    return {"article_id": at, "ord": 1, "title": f"第{at}篇", "heading": "", "text": text, "before": "", "after": "",
            "author": "方伟", "official": False, "date": day}


SOURCES = {f"/articles/{at}?chunk=1": item for at, item in {
    1: _item(1, "2023-09-01", "集团持股 67%"), 2: _item(2, "2023-05-01", "仓库靠近工厂，运费更低"),
    3: _item(3, "2026-08-01", "上半年企业收入占 63.4%")}.items()}


def _body(*paras):
    return {"lead": ["开头。"], "sections": [{"kind": "blocks", "title": "公司分析", "items": [
        {"key": "biz", "title": "商业模式", "parts": [{"head": "", "paras": list(paras)}]}]}]}


def _refresh(fixes, *paras, recent=()):
    seen = []

    def ask(step, messages, *, json_object):
        seen.append(messages[1]["content"])
        return json.dumps({"fixes": fixes}, ensure_ascii=False)

    found = dated.refresh(ask, "甲", _body(*paras), SOURCES, list(recent), today=TODAY)
    return found, found["body"]["sections"][0]["items"][0]["parts"][0]["paras"], seen


def test_only_old_sentences_without_a_year_are_asked():
    items = {1: _item(1, "2023-09-01", ""), 2: _item(2, "2026-08-01", "")}
    text = "集团持股 67%[1]。2023 年持股 67%[1]。现在持股 70%[1][2]。没有出处的一句。"
    assert dated.stale(text, items, "2026-01-02") == ["集团持股 67%[1]。"]
    found, _, seen = _refresh([], "企业收入占 63.4%[](/articles/3?chunk=1)。")
    assert found["asked"] == 0 and not seen


def test_year_is_added_and_the_link_kept():
    paras = ("集团持股 67%[](/articles/1?chunk=1)。运费更低[](/articles/2?chunk=1)。",
             "没动的一段[](/articles/2?chunk=1)。")
    found, now, _ = _refresh([{"old": "集团持股 67%[1]。", "new": "2023年集团持股 67%[1]。"}], *paras)
    assert found["asked"] == 3 and len(found["applied"]) == 1
    assert now == ["2023 年集团持股 67%[](/articles/1?chunk=1)。运费更低[](/articles/2?chunk=1)。", paras[1]]


def test_newer_material_can_be_cited():
    found, now, seen = _refresh(
        [{"old": "个人收入占大头[1]。", "new": "2026 年上半年企业收入占 63.4%[2]。"}],
        "个人收入占大头[](/articles/1?chunk=1)。", recent=[SOURCES["/articles/3?chunk=1"]])
    assert now == ["2026 年上半年企业收入占 63.4%[](/articles/3?chunk=1)。"] and not found["refused"]
    assert "上半年企业收入占 63.4%" in seen[0]


def test_bad_fixes_are_refused():
    para = "集团持股 67%[](/articles/1?chunk=1)。"
    for new in ("2019 年集团持股 67%[1]。", "2023 年集团持股 76%[1]。", "2023 年集团持股 67%。",
                "2023 年集团持股 67%[9]。", ""):
        found, now, _ = _refresh([{"old": "集团持股 67%[1]。", "new": new}], para)
        assert now == [para] and len(found["refused"]) == 1, new
    assert _refresh([{"old": "没有这一句", "new": "改"}], para)[0]["refused"][0]["refused"] == "页面上没有这一句"


def test_prompt_fills_in():
    text = prompts.REDATE.format(name="甲", today="2027-01-02")
    assert '{"fixes"' in text and "{name}" not in text


def test_two_year_old_sentences_are_asked_separately():
    """一到两年前的只改情形变了的，更早的才补年份：分两组交给模型。"""
    SOURCES["/articles/4?chunk=1"] = _item(4, "2025-06-01", "份额七成")
    _, _, seen = _refresh([], "份额七成[](/articles/4?chunk=1)。持股 67%[](/articles/1?chunk=1)。")
    assert "甲组\n\n- 份额七成[1]。\n\n乙组\n\n- 持股 67%[2]。" in seen[0]
