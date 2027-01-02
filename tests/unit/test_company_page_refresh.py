"""新资料进来只改受影响的几句：没讲新东西的不往下问，改的几处要引得出原话、数有出处，没提到的一个字不动。"""

import json
from datetime import date

import pytest

from researchlib.company_page import refresh, store
from researchlib.llm import REFUSED, LLMError

TODAY = date(2027, 1, 3)
SOURCES = {
    "/articles/1?chunk=0": {"article_id": 1, "ord": 0, "title": "甲的官司", "date": "2026-03-01", "author": "王小明",
                            "text": "2026 年 3 月，乙公司起诉甲，案子还没有判。"},
    "/articles/2?chunk=3": {"article_id": 2, "ord": 3, "title": "甲的份额", "date": "2026-06-01", "author": "王小明",
                            "text": "甲的份额约 30%，靠的是仓库离顾客近。"},
}
LAWSUIT = "乙公司 2026 年 3 月起诉了甲[](/articles/1?chunk=0)。"
SHARE = "甲的份额约 30%[](/articles/2?chunk=3)。仓库离顾客近，别人送得没有它快[](/articles/2?chunk=3)。"
NEWS = {"article_id": 9, "ord": 2, "lang": "", "title": "甲胜诉", "heading": "", "date": "2026-12-30", "author": "李四",
        "source": "李四", "text": "12 月 30 日，法院判甲胜诉，乙公司的起诉被驳回。甲的仓库已经开到 1,200 座。",
        "official": False}


def _body():
    return {"lead": ["甲做零售。"], "sections": [
        {"kind": "blocks", "title": "公司分析", "items": [
            {"key": "moat", "title": "护城河", "parts": [{"head": "", "paras": [SHARE, LAWSUIT]}]}]},
        {"kind": "voices", "title": "作者观点", "items": [{"author": "王小明", "paras": ["他看好仓库。"]}]},
        {"kind": "picks", "title": "精选文章", "items": [{"title": "仓库", "articles": [
            {"article_id": 2, "title": "甲的份额", "author": "王小明", "month": "2026-06", "note": "讲仓库。"}]}]}]}


# 页面上的句子依次是 S1 甲做零售、S2 份额、S3 仓库、S4 起诉、S5 他看好仓库；新资料编在引过的两段后面，是 [3]。
WON = {"do": "换", "s": 4, "to": 4, "by": [3], "quote": "法院判甲胜诉", "why": "判了", "calc": "",
       "new": "乙公司 2026 年 3 月起诉了甲，12 月 30 日法院判甲胜诉[2][3]。"}


def _amend(*edits, again=None, news=NEWS, **options):
    asked = []

    def ask(step, messages, *, json_object):
        asked.append((step, messages[1]["content"]))
        if step == "amend":
            return json.dumps({"edits": list(edits), "unused": []})
        given = {n: {"ok": True} for n in range(1, 9)} | (again or {})
        return json.dumps({"all": [{"e": n, **one} for n, one in given.items()]})

    page = refresh.lay_out(_body(), SOURCES)
    done = refresh.amend(ask, "甲", page, [news], today=TODAY, **options)
    store.check(page.body)
    return done, page.body["sections"], asked


def test_the_sentence_gets_its_ending_and_nothing_else_moves():
    done, sections, asked = _amend(WON)
    paras = sections[0]["items"][0]["parts"][0]["paras"]
    assert paras[1] == ("乙公司 2026 年 3 月起诉了甲，12 月 30 日法院判甲胜诉"
                        "[](/articles/1?chunk=0)[](/articles/9?chunk=2)。")
    assert paras[0] == SHARE and sections[1:] == _body()["sections"][1:]
    assert [step for step, _ in asked] == ["amend", "review"] and "S4 乙公司" in asked[0][1]
    assert done["applied"][0]["articles"] == [9]


@pytest.mark.parametrize("change, why", [
    ({"quote": "法院判乙胜诉"}, "引的那一句"),
    ({"new": "法院判甲胜诉。"}, "没标出处"),
    ({"new": "法院判甲胜诉，甲获赔 35 亿元[3]。"}, "没写怎么算"),
    ({"by": []}, "没说凭哪一段"),
])
def test_what_cannot_be_shown_is_not_written(change, why):
    done, sections, _ = _amend({**WON, **change})
    assert not done["applied"] and why in done["refused"][0]["refused"]
    assert sections == _body()["sections"]


def test_the_second_reading_turns_a_change_down():
    done, sections, _ = _amend(WON, again={1: {"ok": False, "why": "页面别处写了"}})
    assert not done["applied"] and "页面别处写了" in done["refused"][0]["refused"] and sections == _body()["sections"]


def test_sentences_and_paragraphs_are_added_where_they_belong():
    after = {"do": "接", "s": 3, "by": [3], "quote": "开到 1,200 座", "new": "仓库已经开到 1,200 座[3]。"}
    below = [{"do": "段", "s": 2, "by": [3], "quote": "开到 1,200 座", "new": f"第{n}段：仓库 1,200 座[3]。"}
             for n in "一二"]
    _, sections, _ = _amend(after, *below)
    paras = sections[0]["items"][0]["parts"][0]["paras"]
    assert paras[0] == SHARE + "仓库已经开到 1,200 座[](/articles/9?chunk=2)。"
    assert [one[:3] for one in paras[1:3]] == ["第一段", "第二段"] and paras[3] == LAWSUIT


def test_an_author_and_an_article_are_added():
    voice = {"do": "作者", "key": "李四", "by": [3], "quote": "法院判甲胜诉", "new": "他认为官司了结了[3]。"}
    pick = {"do": "精选", "by": [3], "group": "官司", "drop": None, "new": "讲清了这场官司怎么判的。"}
    done, sections, asked = _amend(voice, pick, authors={"李四": 5, "王小明": 9})
    assert "可以添的作者：李四（5 篇）" in asked[0][1] and len(done["applied"]) == 2
    assert [one["author"] for one in sections[1]["items"]] == ["王小明", "李四"]
    assert sections[2]["items"][1]["articles"][0]["article_id"] == 9


def test_a_thin_block_is_not_started():
    done, _, _ = _amend({"do": "块", "key": "val", "by": [3], "quote": "法院判甲胜诉", "new": "估值[3]。"})
    assert "撑不起" in done["refused"][0]["refused"]


def _asked(*texts):
    return [refresh.Asked("甲", {**NEWS, "text": text}, []) for text in texts]


def test_only_what_is_new_is_passed_on():
    def ask(step, messages, *, json_object):
        assert step == "sift" and "N2 李四" in messages[1]["content"]
        return json.dumps({"new": [{"n": 2, "kind": "新事"}, {"n": 7}]})

    assert refresh.sift(ask, _asked("旧事", "新事")) == {1: {"kind": "新事"}}


def test_a_passage_the_service_refuses_costs_only_itself():
    def ask(step, messages, *, json_object):
        said = messages[1]["content"]
        if "不收" in said:
            raise LLMError(f"接口返回 400：{REFUSED}")
        return json.dumps({"new": [{"n": 1, "kind": "新事", "what": said.count("《")}]})

    assert set(refresh.sift(ask, _asked("甲一", "不收", "甲三", "甲四"))) == {0, 2}


def test_a_long_report_gives_only_its_nearest_passages(monkeypatch):
    monkeypatch.setattr(refresh, "PER_PAPER", 1)
    lines = [refresh.Line(0, "护城河", "仓库离顾客近。")]
    items = [{**NEWS, "official": True, "text": text, "why": why} for text, why in
             (("仓库又近了", ""), ("会计政策", ""), ("收入多了", "营业收入"))]

    def embed(texts):
        return [[1.0, 0.0] if "仓库" in one else [0.1, 1.0] for one in texts]

    assert [one.item["text"] for one in refresh.pair("甲", items, lines, embed)] == ["仓库又近了", "收入多了"]


def test_each_point_of_a_passage_finds_its_own_sentence():
    """一段讲两件事，两件在页面上各有一句，都要配上；整段一个向量只找得到一句。"""
    lines = [refresh.Line(0, "护城河", "仓库离顾客近。"), refresh.Line(1, "管理层", "王小明管人。"),
             refresh.Line(2, "估值", "不贵。")]
    text = "仓库又近了。" + "仓" * 190 + "。王小明走了。"

    def embed(texts):
        return [[float(one.count("仓")), float(one.count("王") * 9), 0.1] for one in texts]

    (close, near), = refresh.nearest([{**NEWS, "text": text}], lines, embed, most=2)
    assert [one.label for one in near] == ["护城河", "管理层"] and close > 0.99


def test_older_material_never_replaces_a_newer_sentence():
    """旧报道说「接近尾声」，页面引的是后来的结果：旧的只能补充，不能换掉它。"""
    old = {**NEWS, "date": "2019-08-01"}
    done, sections, _ = _amend({**WON, "new": "2026 年 3 月起诉，12 月 30 日法院判甲胜诉[3]。"}, news=old)
    assert "更新的说法" in done["refused"][0]["refused"] and sections == _body()["sections"]
    assert _amend(WON, news=old)[0]["applied"]
