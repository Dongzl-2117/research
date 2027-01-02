"""英文财报整份配中文：程序先配单位，译完自己核，不对的重译一次。数字和公司都是编的，模型是假的。"""

import json

import pytest

from researchlib import deepseek
from researchlib.config import Settings
from researchlib.filings import passages
from researchlib.filings.article import parse
from researchlib.filings.page import contents, to_html
from researchlib.filings.passages import Chinese, faults, prepared
from researchlib.llm import LLMError

BODY = """## Item 1. Business

### Loyalty Club

Gold members represented 3,200, 2,900, and 2,500 of total paid members in 2026, 2025, and 2024.

| 〔以千计〕 | 2026 | 2025 |
| --- | --- | --- |
| Total paid members | 9,100 | 8,700 |
| Lantern subscriptions | 120 | 95 |

Gold members represented 3,200 and 2,900 of total paid members in 2026 and 2025.

## Item 7. Management's Discussion (amounts in millions, except per share data)

Cash dividends declared totaled $2,458 or $5.54 per share, as compared to $2,183 or $4.92 per share in the prior year.

Changes in foreign currencies positively impacted gross margin by $137, and operating income rose 12%.
"""


def _texts() -> list[str]:
    return list(prepared(parse(BODY)).texts.values())


def test_amounts_get_their_units_before_translation():
    before, members, dividends, margin = _texts()
    assert "〔" not in before  # 表还没出现，不猜
    assert members.startswith("Gold members represented 3,200〔千〕 and 2,900〔千〕 of total paid members in 2026")
    assert "$2,458〔百万美元〕 or $5.54 per share" in dividends and "$2,183〔百万美元〕 or $4.92" in dividends
    assert "by $137〔百万美元〕" in margin


def test_only_names_missing_from_the_word_list_are_asked():
    mine = prepared(parse(BODY))
    assert "Loyalty Club" in mine.heads and "Lantern subscriptions" in mine.rows


@pytest.mark.parametrize(("at", "chinese", "bad"), [
    (1, "2026年和2025年，付费会员中分别有320万和290万是金卡会员。", ""),
    (1, "2026年和2025年，付费会员中分别有3,200和2,900是金卡会员。", "原文里没有"),
    (2, "宣布的现金股息合计24.58亿美元，合每股5.54美元；上一年为21.83亿美元，合每股4.92美元。", ""),
    (2, "宣布的现金股息合计2,458美元，合每股5.54美元；上一年为2,183美元，合每股4.92美元。", "没写是多少万、多少亿"),
    (3, "汇率变动使毛利增加1.37亿美元，经营利润增长12%。", ""),
    (3, "汇率变动使毛利率增加1.37亿美元，经营利润增长12%。", "是「毛利」"),
    (3, "汇率变动使毛利增加1.37亿美元，营业收入增长12%。", "经营利润"),
    (3, "", "没有交回来"),
])
def test_faults_are_found_by_the_program(at, chinese, bad):
    found = "；".join(faults(_texts()[at], chinese))
    assert bad in found and bool(found) == bool(bad)


def _model(monkeypatch, answer) -> list[tuple[str, dict]]:
    asked: list[tuple[str, dict]] = []

    def chat(settings, messages, *, usage, json_object):
        given = json.loads(messages[1]["content"])
        asked.append((settings.llm_effort, given))
        usage["prompt"] = usage.get("prompt", 0) + 10
        return json.dumps(answer(settings.llm_effort, given), ensure_ascii=False), "fake"

    monkeypatch.setattr(passages, "chat", chat)
    return asked


@pytest.fixture
def settings(monkeypatch):
    monkeypatch.setenv("RESEARCH_LLM_PROVIDER", "deepseek")
    return Settings.from_env()


def test_a_wrong_passage_is_translated_again_with_thinking(monkeypatch, settings):
    def answer(effort, given):
        if "heads" in given:
            return {"heads": {"Loyalty Club": "会员俱乐部"}, "rows": {}, "names": {"lantern": "灯笼"}}
        good = "经营利润增长12%。" if effort == "low" else "营业收入增长12%。"
        return {at: good if "operating" in text else "门店都在经营。" for at, text in given.items()}

    asked = _model(monkeypatch, answer)
    usage: dict = {}
    texts = ["Our operating income rose 12%.", "All of our shops are open."]
    done = passages.translate(settings, "甲公司", texts, ["Loyalty Club"], [], usage, opening="Our shops")
    assert done.texts == {"Our operating income rose 12%.": "经营利润增长12%。",
                          "All of our shops are open.": "门店都在经营。"}
    assert (done.wrong, done.again, done.terms) == ({}, 1, {"lantern": "灯笼"})
    assert done.names == {"Loyalty Club": "会员俱乐部"}
    assert [effort for effort, _given in asked] == ["low", "off", "low"] and usage["prompt"] == 30


def test_reasons_for_changes_are_translated_with_thinking(monkeypatch, settings):
    gone = "Income fell 4% primarily due to the absence of a $30 million gain from the sale of our mill in fiscal 2025."
    zh = "收益减少4%，主要是 2025 财年有一笔出售工厂的 3,000万美元收益，这一期没有。"
    asked = _model(monkeypatch, lambda _effort, given: {"1": zh if "mill" in given["1"] else "门店都在经营。"})
    done = passages.translate(settings, "甲公司", ["All of our shops are open.", gone], [], [], {}, terms={})
    assert not done.wrong and {effort: given["1"] for effort, given in asked} == {
        "low": gone, "off": "All of our shops are open."}
    assert not passages.intricate("Net sales increased 5%.") and not passages.intricate("Higher traffic, lower prices.")


def test_notes_about_the_original_and_wrong_lines_are_faults():
    assert faults("Taxes rose 4%.", "税费增加4%，原文未给出去年的数。") and not faults("Taxes rose 4%.", "税费增加4%。")
    assert faults("General and administrative expenses rose 4%.", "销售及管理费用增加4%。")
    assert not faults("General and administrative expenses rose 4%.", "管理费用增加4%。")
    assert not faults("Selling, general and administrative expenses rose 4%.", "销售及管理费用增加4%。")
    assert not faults("Other operating income rose 4%.", "其他营业收入增加4%。")


@pytest.mark.parametrize("english, chinese", [
    ("The rate rose 28 and 44 basis points.", "费率分别上升0.28和0.44个百分点。"),
    ("The rate rose 28 and 44 basis points.", "费率分别上升28个和44个基点。"),
    ("Claims rose in the four to six percent range.", "理赔增加4%至6%。"),
    ("Coupons range from 4.0 to 5.8 percent.", "票面利率4.0%至5.8%。"),
    ("Sales were ¥45,417.7 billion.", "销售收入为45.4177万亿日元。"),
    ("A credit line of HK $2.7 billion ($344 million).", "27亿港元（3.44亿美元）的信贷额度。"),
    ("Revenue per user was €4.95, up €0.42.", "每位用户收入4.95欧元，增加0.42欧元。"),
    ("Other income, net was $(902) million.", "其他收入净额为亏损9.02亿美元。"),
    ("Other income, net was $(902) million.", "其他收入净额为-9.02亿美元。"),
    ("The assumed rate is 1 US dollar to 31.8 NT dollars.", "假设汇率为1美元兑31.8元新台币。"),
])
def test_ways_of_writing_figures_are_not_faults(english, chinese):
    assert faults(english, chinese) == []


def test_lost_signs_and_wrong_amounts_are_still_faults():
    assert faults("Other income, net was $(902) million.", "其他收入净额为9.02亿美元。")
    assert faults("Other income, net was $(902) million.", "其他收入净额为亏损90.2亿美元。")
    assert faults("The rate rose 28 and 44 basis points.", "费率分别上升2.8和4.4个百分点。")
    assert faults("Sales were ¥45,417.7 billion.", "销售收入为4.54177万亿日元。")


def test_one_lost_request_is_asked_again_and_all_lost_is_an_error(monkeypatch, settings):
    def half(effort, given):
        if effort == "off":
            raise LLMError("DeepSeek 接口返回 503：忙")
        return {"1": "门店都在经营。"}

    _model(monkeypatch, half)
    with pytest.raises(LLMError):
        passages.translate(settings, "甲公司", ["All of our shops are open."], [], [], {}, terms={})


def test_thinking_can_be_turned_off_only_by_name():
    params = deepseek.completion_params(effort=deepseek.DEEPSEEK_NO_THINKING)
    assert params["thinking"] == {"type": "disabled"} and "reasoning_effort" not in params
    assert deepseek.DEEPSEEK_NO_THINKING not in deepseek.DEEPSEEK_EFFORTS


def test_the_page_puts_chinese_above_the_official_english():
    parts = parse(BODY)
    at = next(at for at, text in prepared(parts).texts.items() if "dividends" in text)
    chinese = Chinese({at: "股息合计<24.58亿美元。"},
                      {"Loyalty Club": "会员俱乐部", "Lantern subscriptions": "灯笼订阅"})
    page = to_html(parts, {(at, -1)}, chinese=chinese)
    assert ('<p lang="zh-CN" class="is-quoted">股息合计&lt;24.58亿美元。</p><p class="filing-en is-quoted">'
            "Cash dividends declared totaled $2,458 or $5.54 per share") in page
    assert "〔百万美元〕" not in page  # 配的单位只给模型看
    assert 'Loyalty Club <small class="filing-zh" lang="zh-CN">会员俱乐部</small>' in page
    assert 'Lantern subscriptions <small class="filing-zh" lang="zh-CN">灯笼订阅</small>' in page
    assert next(one for one in contents(parts, (), chinese.names) if one.text == "Loyalty Club").zh == "会员俱乐部"
    assert "filing-en" not in to_html(parts)
