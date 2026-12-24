"""公司研究报告（company_report）：解析模型交回的东西、改句子、重新编号、程序核对。模型是编的，不连库。"""

import json
import re

import pytest

from researchlib.company_report import prompts
from researchlib.company_report import write as report_write
from researchlib.company_report.material import Material
from researchlib.config import Settings


def _item(n, text, *, author="方伟", date="2025-03-01"):
    return {
        "n": n, "article_id": 100 + n, "ord": 2, "lang": "", "title": f"第{n}篇", "heading": "", "text": text,
        "before": "", "after": "", "source_id": "fangwei-mp", "source": "方伟公众号", "author": author,
        "official": False, "date": date, "url": f"/articles/{100 + n}?chunk=2", "books": "", "facets": ["商业模式"],
    }


def test_notes_keep_only_this_batch():
    reply = json.dumps({"notes": [
        {"n": 1, "topic": "商业模式", "point": "卖货不赚钱，赚佣金和广告", "weight": 3},
        {"n": 9, "topic": "商业模式", "point": "不在这一批", "weight": 2},
        {"n": 2, "topic": "", "point": "", "weight": 2},
        {"n": "3", "topic": "百亿补贴", "point": "补贴拉来了一二线城市的用户", "weight": "高"},
    ]})
    notes = report_write.parse_notes(reply, {1, 2, 3})
    assert [(note["n"], note["topic"], note["weight"]) for note in notes] == [(1, "商业模式", 3), (3, "百亿补贴", 1)]


def test_outline_drops_unknown_numbers_and_empty_sections():
    reply = json.dumps({
        "sections": [
            {"heading": "## 一、商业模式", "parts": [{"argument": "钱从商家来", "use": [1, 2, 99]}]},
            {"heading": "二、空的", "parts": []},
            {"heading": "", "parts": [{"argument": "没有标题", "use": [1]}]},
        ],
        "opening": "先讲钱从哪里来",
    })
    outline = report_write.parse_outline(reply, {1, 2})
    assert outline == {
        "sections": [
            {"heading": "一、商业模式", "parts": [{"subheading": "", "argument": "钱从商家来", "use": [1, 2]}]},
        ],
        "opening": "先讲钱从哪里来",
    }
    with pytest.raises(ValueError):
        report_write.parse_outline(json.dumps({"sections": []}), {1})


def test_fixes_apply_only_where_the_sentence_is_found():
    text = "商家交佣金[1]。毛利率是 60%[2]。"
    fixes = [
        {"old": "毛利率是 60%[2]。", "new": "毛利率约六成[2]。", "why": "资料写的是约六成"},
        {"old": "没有这句。", "new": "", "why": "编的"},
    ]
    fixed, applied, missed = report_write.apply_fixes(text, fixes)
    assert fixed == "商家交佣金[1]。毛利率约六成[2]。"
    assert [fix["why"] for fix in applied] == ["资料写的是约六成"] and [fix["why"] for fix in missed] == ["编的"]


def test_renumber_by_first_appearance():
    everything = {5: _item(5, "甲"), 9: _item(9, "乙")}
    body, cited = report_write.renumber("先说乙[9][9]，再说甲[5]，又说乙[9]，编的[77]。", everything)
    assert body == "先说乙[1]，再说甲[2]，又说乙[1]，编的。"
    assert [(item["n"], item["article_id"], item["text"]) for item in cited] == [(1, 109, "乙"), (2, 105, "甲")]


def test_problems_flag_numbers_and_not_but_but_not_plain_reasoning():
    everything = {1: _item(1, "拼多多 2024 年的收入是 3938 亿元，佣金收入占一半。")}
    text = (
        "拼多多 2024 年收入 3938 亿元[1]。所以它靠商家付钱活着。"
        "它 2024 年的利润率是 99%[1]。它卖的不是便宜货，而是确定性。"
    )
    flags = report_write.problems(text, everything)
    said = {flag["sentence"][:6]: flag["problems"] for flag in flags}
    assert any("99%" in problem for problems in said.values() for problem in problems)
    assert any("不是……而是" in problem for problems in said.values() for problem in problems)
    assert not any("靠商家付钱" in flag["sentence"] for flag in flags)


def test_tidy_drops_fences_and_dashes():
    fenced = "```markdown\n## 一、商业模式\n\n钱——从商家来。\n```"
    assert report_write.tidy(fenced) == "## 一、商业模式\n\n钱，从商家来。"


def test_batches_stay_under_the_limit():
    items = [_item(n, "字" * 400) for n in range(1, 11)]
    parts = report_write.batches(items, limit=1200)
    assert [len(part) for part in parts] == [2, 2, 2, 2, 2]
    assert [item["n"] for part in parts for item in part] == list(range(1, 11))


def test_prompts_format_and_example_follows_its_own_rules():
    assert "{" not in prompts.READ.format(name="拼多多", topics="、".join(prompts.TOPICS)).replace('{"notes"', "")[:200]
    for text in (
        prompts.OUTLINE.format(name="拼多多"), prompts.SECTION.format(name="拼多多", heading="一、商业模式"),
        prompts.OPENING.format(name="拼多多"), prompts.VERIFY.format(),
    ):
        assert "{name}" not in text and "{{" not in text
    example = prompts.example()
    assert "## 一、商业模式" in example and "## 八、管理层和企业文化" in example
    assert "——" not in example and not re.search(r"不是[^。]{1,40}?[，,]?\s*而是", example)


class _FakeModel:
    """照说明的开头认出是哪一步，交回编好的东西。记下每一步问了几次。"""

    def __init__(self):
        self.calls = []

    def __call__(self, settings, messages, *, max_tokens=None, usage=None, json_object=False, **_options):
        system, content = messages[0]["content"], messages[1]["content"]
        numbers = [int(n) for n in re.findall(r"^\[(\d+)\]", content, re.M)]
        if usage is not None:
            usage["prompt"] = usage.get("prompt", 0) + len(content)
            usage["completion"] = usage.get("completion", 0) + 100
        if system.startswith("你替一位认真做投资的读者读资料"):
            self.calls.append("read")
            reply = {"notes": [{"n": n, "topic": "商业模式", "point": f"第{n}段讲了钱从哪里来", "weight": 3}
                               for n in numbers]}
        elif system.startswith("下面是讲"):
            self.calls.append("outline")
            reply = {"sections": [
                {"heading": "一、商业模式", "parts": [{"argument": "钱从商家来", "use": [1, 2]}]},
                {"heading": "八、管理层和企业文化",
                 "parts": [{"subheading": "组织", "argument": "小团队", "use": [3]}]},
            ], "opening": "先讲钱"}
        elif system.startswith("你和几位同事"):
            self.calls.append("section")
            heading = re.search(r"你写「(.+?)」", system).group(1)
            used = sorted(set(numbers) - {0})
            return f"## {heading}\n\n这门生意的钱从商家来[{used[0]}]——商家愿意付。它的利润率是 99%[{used[0]}]。", "fake"
        elif "你是最后通读的编辑" in system:
            self.calls.append("review")
            repeated = re.search(r"这门生意的钱从商家来\[\d+\]，商家愿意付。", content.split("## 八", 1)[-1])
            reply = {"fixes": [{"old": repeated.group(0), "new": "第一节讲过钱从哪里来。", "why": "重复"}]}
        elif system.startswith("下面是一份讲懂"):
            self.calls.append("opening")
            return "开头：钱从商家来[1]。", "fake"
        else:
            self.calls.append("verify")
            wrong = re.search(r"它的利润率是 99%\[\d+\]。", content)
            reply = {"fixes": [{"old": wrong.group(0), "new": "", "why": "资料里没有 99%"}] if wrong else []}
        return json.dumps(reply, ensure_ascii=False), "fake"


def test_build_runs_every_step_and_fixes_what_the_check_finds(monkeypatch):
    model = _FakeModel()
    monkeypatch.setattr(report_write, "chat", model)
    material = Material(
        company={"id": 23, "name_zh": "拼多多"},
        items=[_item(1, "商家为流量付钱。"), _item(2, "商家交佣金。"), _item(3, "团队很小，决定很快。")],
    )
    result = report_write.build(Settings.from_env(), material, log=lambda _text: None)
    assert model.calls.count("read") == 1 and model.calls.count("outline") == 1
    assert model.calls.count("section") == 2 and model.calls.count("review") == 1
    assert model.calls.count("opening") == 1 and model.calls.count("verify") == 3
    body = result["body"]
    assert body.startswith("开头：钱从商家来[1]。")
    assert "## 一、商业模式" in body and "## 八、管理层和企业文化" in body
    assert body.split("## 八、管理层和企业文化", 1)[1].strip().startswith("第一节讲过钱从哪里来。")
    assert result["work"]["review"]["applied"][0]["why"] == "重复"
    assert "99%" not in body and "——" not in body
    assert result["stats"]["sections"] == ["一、商业模式", "八、管理层和企业文化"]
    assert [item["article_id"] for item in result["cited"]] == [101]
    assert result["stats"]["usage"]["section"]["completion"] == 200
    assert result["work"]["verify"][1]["applied"][0]["why"] == "资料里没有 99%"


def test_build_failure_keeps_what_was_done(monkeypatch):
    def broken(settings, messages, **_options):
        if messages[0]["content"].startswith("下面是讲"):
            return json.dumps({"sections": []}), "fake"
        return json.dumps({"notes": [{"n": 1, "topic": "商业模式", "point": "讲了", "weight": 2}]}), "fake"

    monkeypatch.setattr(report_write, "chat", broken)
    material = Material(company={"id": 23, "name_zh": "拼多多"}, items=[_item(1, "商家为流量付钱。")])
    with pytest.raises(report_write.ReportFailed) as caught:
        report_write.build(Settings.from_env(), material, log=lambda _text: None)
    assert caught.value.work["notes"][0]["n"] == 1 and "dollars" in caught.value.stats


def test_refs_written_after_the_full_stop_move_in_front():
    assert report_write.tidy("钱从商家来。[3][4] 商家愿意付[5]。") == "钱从商家来[3][4]。 商家愿意付[5]。"


def test_review_is_undone_when_sections_no_longer_split_back(monkeypatch):
    sections = ["## 一、商业模式\n\n甲。", "## 二、定价\n\n乙。"]

    def merge_headings(_step, _messages, *, json_object):
        return json.dumps({"fixes": [{"old": "## 二、定价", "new": "", "why": "并掉"}]})

    undone = report_write.review(merge_headings, "拼多多", sections)
    assert undone["sections"] == sections and undone["log"]["undone"]
    assert report_write.split_sections("开头\n\n## 一、甲\n\n正文\n\n## 二、乙\n\n### 小\n\n正文") == [
        "## 一、甲\n\n正文", "## 二、乙\n\n### 小\n\n正文"]
