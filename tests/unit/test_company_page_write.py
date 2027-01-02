"""写公司页：提纲里撑不起的块不要、原文照段号取、出处换成链接、拼成存的样子。模型是编的，不连库。"""

import json
import re

import pytest

from researchlib.company_page import cli, prompts, store, write
from researchlib.company_page.material import Gathered, _paragraphs
from researchlib.company_report.material import Material
from researchlib.config import Settings
from researchlib.llm import EmptyReply, LLMError


def _item(n, text, *, author="方伟"):
    return {
        "n": n, "article_id": 100 + n, "ord": 2, "lang": "", "title": f"第{n}篇", "heading": "", "text": text,
        "before": "", "after": "", "source_id": "fangwei-mp", "source": "方伟公众号", "author": author,
        "official": False, "date": "2025-03-01", "url": f"/articles/{100 + n}?chunk=2", "books": "", "facets": [],
    }


def _plan(*use):
    return [{"head": "", "argument": "靠复购赚钱", "use": list(use)}]


def test_thin_blocks_are_left_out():
    """只有两段资料的护城河整块不要，没列的也不补；先后照定好的。"""
    outline = write.parse_outline(json.dumps({
        "blocks": [{"key": "val", "parts": _plan(1, 2, 3)}, {"key": "moat", "parts": _plan(1, 2, 99)},
                   {"key": "biz", "parts": _plan(2, 3, 4)}],
        "lines": [{"title": "## 盲盒", "parts": _plan(1, 3, 4)}, {"title": "", "parts": _plan(1, 2, 3)}],
    }), {1, 2, 3, 4})
    assert [(one["key"], one["title"], one["line"]) for one in outline] == [
        ("biz", "商业模式", False), ("val", "估值", False), ("line-1", "盲盒", True)]
    with pytest.raises(ValueError):
        write.parse_outline(json.dumps({"blocks": [], "lines": []}), {1})


def test_refs_become_links_and_quotes_stay():
    everything = {1: _item(1, "甲"), 2: _item(2, "乙")}
    text = write.linked("毛利率60%[1][2][9]，他说「2025年卖了3亿」[2]。", everything)
    assert text == ("毛利率 60%[](/articles/101?chunk=2)[](/articles/102?chunk=2)，"
                    "他说「2025年卖了3亿」[](/articles/102?chunk=2)。")
    assert store.LINK.findall(text)


def test_originals_are_cut_by_paragraph_number():
    candidates = {"A1": {"item": _item(1, ""), "paras": [(1, "头" * 90), (2, "中" * 200), (3, "尾" * 200)]}}
    picks = [{"block": "biz", "text": "A1", "from": 2, "to": 3, "why": "说明复购"},
             {"block": "moat", "text": "A1", "from": 1, "to": 3, "why": "同一篇只用一次"},
             {"block": "biz", "text": "A7", "from": 1, "to": 2, "why": "没有这篇"}]
    found = write.chosen_originals({"picks": picks}, candidates, {"biz", "moat"})
    assert [(one["url"], len(one["paras"])) for one in found["biz"]] == [("/articles/101?chunk=2&to=3", 2)]
    assert not found["moat"]


def test_paragraphs_drop_marks_not_words():
    body = "# 标题\n![图](a.png)\n**会员**复购[七成](http://x.cn)\n> 引用的一句\n| 表 | 格 |"
    assert _paragraphs(body) == ["会员复购七成", "引用的一句"]


def test_few_picks_are_not_shown():
    reading = [{"id": n, "title": f"第{n}篇", "author": "方伟", "month": "2025-03", "summary": ""} for n in range(1, 5)]
    group = {"title": "商业模式", "articles": [{"id": 1, "note": "讲复购"}, {"id": 2, "note": "讲利润"}, {"id": 9}]}
    assert write.chosen_picks({"groups": [group]}, reading) == []
    group["articles"].append({"id": 3, "note": "讲2025年"})
    assert write.chosen_picks({"groups": [group]}, reading)[0]["articles"][2]["note"] == "讲 2025 年"


def test_build_with_a_fake_model(monkeypatch):
    """从头走一遍：没有财报的公司没有历年业绩和财报原文，附带的一样没成整页照写。"""
    items = [_item(n, f"会员复购占七成，第 {n} 段讲为什么") for n in range(1, 7)]
    para = "会员愿意再来买，因为每个系列都有新款，凑齐一套要买很多次，老顾客带来的收入比新顾客稳定[1][2]。" * 8

    empty = []

    def chat(settings, messages, **kwargs):
        system = messages[0]["content"]
        if "公司分析，最多六块" in system and not empty:
            empty.append(1)  # 第一次交回空的，再问一次就有
            raise EmptyReply("DeepSeek 接口返回的正文为空")
        if "每段记一条笔记" in system:
            reply = {"notes": [{"n": n, "topic": "商业模式", "point": "复购", "weight": 3} for n in range(1, 7)]}
        elif "公司分析，最多六块" in system:
            reply = {"blocks": [{"key": "biz", "parts": _plan(1, 2, 3)}], "lines": []}
        elif "你写「" in system:
            return f"## 商业模式\n\n{para}", "假模型"
        elif "给每位作者写两段" in system:
            return "### 方伟\n\n方伟看好它的复购[3]。", "假模型"
        elif "页面最上面的开头" in system:
            return "钱从会员来[1]。", "假模型"
        elif "最值得读的几篇" in system:
            return "不是 JSON", "假模型"
        elif "财报里的几年数据" in system:
            return "### 2024 到 2025 年：收入翻倍\n\n收入翻倍，方伟说靠老顾客复购[2]。", "假模型"
        else:
            reply = {"fixes": [], "picks": []}
        return json.dumps(reply, ensure_ascii=False), "假模型"

    monkeypatch.setattr(write, "chat", chat)
    reading = [{"id": n, "title": "篇", "author": "方伟", "month": "2025-03", "summary": ""} for n in range(1, 5)]
    found = Gathered(Material(company={"name_zh": "泡泡玛特"}, items=items, stats={}), reading=reading)
    result = write.build(Settings.from_env({}), "泡泡玛特", found, originals=lambda _: {}, beside=lambda _: {},
                         find=lambda texts, cited: [[] for _ in texts])
    store.check(result["body"])
    assert [one["title"] for one in result["body"]["sections"]] == ["公司分析", "作者观点"]
    assert set(result["stats"]["missing"]) == {"picks"}
    assert result["stats"]["checked"]["asked"]  # 写完对着全库核一遍
    assert "/articles/101?chunk=2" in store.links(result["body"])

    # 有几年的数，财报里没有单独摘出来的原因：照样写历年业绩，原因从笔记里找。
    found.table = "金额单位：亿元\n2025年：收入 20 亿\n2024年：收入 10 亿"
    body = write.build(Settings.from_env({}), "泡泡玛特", found, originals=lambda _: {}, beside=lambda _: {},
                         find=lambda texts, cited: [[] for _ in texts])["body"]
    assert body["sections"][-1]["notes"][0]["head"] == "2024 到 2025 年：收入翻倍"


def test_prompts_fill_in():
    """每份说明都填得进去，没有剩下的花括号占位。"""
    for text in (prompts.OUTLINE.format(name="甲", blocks=prompts.blocks_text()), prompts.LEAD.format(name="甲"),
                 prompts.SECTION.format(name="甲", title="乙"), prompts.VOICES.format(name="甲"),
                 prompts.YEARS.format(name="甲"), prompts.ORIGINALS.format(name="甲"), prompts.PICKS.format(name="甲"),
                 prompts.FILED.format(name="甲", copying="照抄"), prompts.READ.format(name="甲", topics="乙")):
        assert not re.search(r"\{[a-z_]+\}", text)
    assert "作者的名字只在两种时候写" not in prompts.WRITING and "最后附的苹果那一页" in prompts.WRITING


def test_notes_about_the_page_itself_are_dropped():
    for note in ("年报只列投入，未说明资本化比例；分析页把它归入固定成本。", "作者只用了 82%，没有提集中度。",
                 "季报此段只说赎回全部优先股。", "公告未披露毛利率。"):
        assert store.useful_note(note) == ""
    for note in ("FY2021 直营占 36%，之后几年在 37% 到 40% 之间。",
                 "方伟判断两三年内必定供需平衡，年报的短期判断更谨慎。"):
        assert store.useful_note(note) == note


def test_paragraph_ends_with_a_full_stop():
    assert write.linked("费用对利润的侵蚀很大；", {}) == "费用对利润的侵蚀很大。"


def test_batch_stops_before_the_balance_runs_out(monkeypatch):
    monkeypatch.setenv("RESEARCH_LLM_PROVIDER", "deepseek")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "k")
    for left, usable, short in ((20.0, True, True), (200.0, True, False), (200.0, False, True)):
        monkeypatch.setattr(cli.llm_balance, "fetch", lambda *_, found=(left, "CNY", usable): found)
        assert bool(cli._short_of_money()) is short


def test_a_refused_passage_does_not_sink_the_page():
    """接口不收某一段：拆开再问，只丢那一段。别的错照样往外抛。"""
    def say(step, system, text, **_):
        numbers = [int(n) for n in re.findall(r"^\[(\d+)\]", text, re.M)]
        if 3 in numbers:
            raise LLMError('DeepSeek 接口返回 400：{"message":"Content Exists Risk"}')
        return json.dumps({"notes": [{"n": n, "topic": "商业模式", "point": "复购", "weight": 2} for n in numbers]})

    items = [_item(n, f"第 {n} 段") for n in range(1, 7)]
    assert [note["n"] for note in write.read(say, "甲", items, lambda _: None)] == [1, 2, 4, 5, 6]

    def broken(*_, **__):
        raise LLMError("DeepSeek 接口返回 402：余额不足")

    with pytest.raises(LLMError):
        write.read(broken, "甲", items, lambda _: None)
