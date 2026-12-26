"""挑出来的英文原文配中文：哪几行要译，译文的数怎么核，不对的重来一次。"""

import json
from pathlib import Path

import pytest

from researchlib import ask_chinese
from researchlib.config import Settings
from researchlib.llm import LLMError

MARGIN = (
    "• Gross margin〔毛利率〕 increased 150 basis points to 57.1%, which includes 360 basis points of tariff refunds.\n"
    "• Gross profit〔毛利〕 decreased 6% to $1.3 billion."
)
RIGHT = "• 毛利率上升1.5个百分点，至57.1%，其中3.6个百分点来自关税退款。\n• 毛利下降6%，至13亿美元。"


def test_only_english_sentences_are_put_into_chinese():
    rows = "（In millions〔百万美元〕）\nNet sales〔净销售收入〕：2026年 $5,907；2025年 $5,323"
    assert ask_chinese.english(f"{rows}\n{MARGIN}") == MARGIN
    for text in (rows, "本季毛利率上升 1.5 个百分点，GAAP 口径下的 gross margin 是 57.1%。", "Revenue by segment"):
        assert ask_chinese.english(text) == ""


@pytest.mark.parametrize("source, chinese", [
    (MARGIN, RIGHT),
    (MARGIN, RIGHT.replace("1.5个百分点", "150个基点").replace("3.6个百分点", "360个基点")),
    ("As of September 30, 2026, we had $17.85 billion and $27.59 billion of cash and short-term investments.",
     "截至2026年9月30日，我们有178.5亿美元现金、275.9亿美元短期投资。"),
    ("Net sales increased $27,335 or 10% during 2026, on higher sales at new warehouses opened in 2025 and 2026.",
     "2026财年净销售额增加$27,335，增幅10%，来自2025年和2026年新开的门店。"),
    ("Membership fee〔会员费收入〕 revenue increased 6% to $1,412〔百万美元〕, primarily driven by new members.",
     "会员费收入增长6%，达到14.12亿美元，主要是新会员加入。"),
    ("The Group recorded depreciation〔折旧〕 expenses of RMB597,684〔人民币千元〕 (US$85,468〔千美元〕) in 2025.",
     "集团2025年的折旧是人民币5.97684亿元（8,546.8万美元）。"),
    ("As of December 31, 2025, our cash and cash equivalents were RMB108,900.6 million (US$15,572.6 million).",
     "截至2025年12月31日，我们的现金及现金等价物为人民币1,089.006亿元（155.726亿美元）。"),
    ("Our capital expenditures in 2025 were NT$1,272,411 million (US$40,895 million, at NT$31.11 to US$1.00).",
     "2025年资本开支为新台币12,724.11亿元（408.95亿美元，按新台币31.11元兑1美元折算）。"),
    # 前面写明了是新台币的，后面只写「元」；直接写「新台币」的也数得到。
    ("The NT dollar's average exchange rate appreciated from NT$32.13 in 2024 to NT$31.11 in 2025.",
     "新台币的平均汇率从2024年的32.13元升至2025年的31.11元。"),
    ("The NT dollar's average exchange rate appreciated from NT$32.13 in 2024 to NT$31.11 in 2025.",
     "平均汇率从2024年的32.13新台币升至2025年的31.11新台币。"),
    ("Average exchange rates of the NT dollar per U.S. dollar appreciated from NT$32.13 in 2024 to NT$31.11 in 2025.",
     "平均汇率从2024年的1美元兑32.13元新台币升至2025年的1美元兑31.11元新台币。"),
    # 一段范围，前一个数后面没写「十亿」；电话会的稿子用的是不断行的连字符。
    ("Our capital spending range of $195\u2011$205 billion for 2026 remains unchanged.",
     "我们2026年1,950亿至2,050亿美元的资本开支区间保持不变。"),
    ("We expect capital spending of between $19.5 and $20.5 billion in 2026.",
     "我们预计2026年的资本开支在195亿美元到205亿美元之间。"),
    # 译文把单位只写在后一个数后面；「三十年」说成「三个十年」。
    ("Acme expects adjusted earnings per share of $4.66 to $4.76 for the year.",
     "全年调整后每股利润预计 4.66 到 4.76 美元。"),
    ("She has spent more than three decades in retail.", "她做零售 30 多年。"),
    ("Acme expects to save at least $2-3 billion a year.", "预计每年至少省 20 亿到 30 亿美元。"),
    ("She helped it grow from a $9+ billion business to a $45+ billion leader.", "从 90 多亿美元做到 450 多亿美元。"),
    ("We now have 32 billion-dollar brands.", "我们现在有 32 个年销售额 10 亿美元的牌子。"),
    ("She has added more than 10 additional billion-dollar brands.", "她添了 10 多个年销售额 10 亿美元的牌子。"),
])
def test_a_faithful_translation_passes(source, chinese):
    assert ask_chinese.wrong(source, chinese) == []


@pytest.mark.parametrize("chinese, why", [
    (RIGHT.replace("13亿", "130亿"), "130亿美元"),
    (RIGHT.replace("下降6%", "下降16%"), "16%"),
    (RIGHT.split("\n")[0], "少写了 2 个数"),
    (MARGIN, "没有译成中文"),
    ("", "没有译成中文"),
])
def test_a_number_that_is_not_in_the_filing_is_caught(chinese, why):
    assert why in "；".join(ask_chinese.wrong(MARGIN, chinese))


def test_both_ends_of_a_range_are_checked():
    source = "Acme expects adjusted earnings per share of $4.66 to $4.76, and capital spending of $3 to $5 billion."
    assert ask_chinese.wrong(source, "每股利润预计 4.65 到 4.76 美元，资本开支 30 到 50 亿美元。")
    assert ask_chinese.wrong(source, "每股利润预计 4.66 到 4.76 美元，资本开支 3 到 5 亿美元。")
    assert not ask_chinese.wrong(source, "每股利润预计 4.66 到 4.76 美元，资本开支 30 到 50 亿美元。")
    assert ask_chinese.wrong("We now have 32 billion-dollar brands.", "我们的牌子现在值 320 亿美元。")


def test_a_plain_dollar_amount_is_not_taken_for_billions_or_yuan():
    source = "The dividend rose from $1.50 to $1.80 per share, and NT$32.13 bought one dollar on average in 2025."
    assert ask_chinese.wrong(source, "每股股息从15亿美元增加到1.80美元，2025年平均32.13新台币兑一美元。")
    assert ask_chinese.wrong(source, "每股股息从1.50美元增加到1.80美元，2025年平均32.13元兑一美元。")


@pytest.mark.parametrize(("chinese", "counted"), [
    ("高级会员在付费会员中分别占43,500和39,700。", []), ("高级会员分别为43,500人和39,700人。", ["43,500", "39,700"]),
    ("高级会员在付费会员中占43,500，去年是39,700多名。", ["39,700"]),
])
def test_what_is_counted_is_not_made_up(chinese, counted):
    """这张表以千为单位，原文没写，译文添上「人」就差了一千倍。"""
    source = "Executive members represented 43,500 and 39,700 of total paid members."
    assert ask_chinese.wrong(source, chinese) == [f"原文没写 {number} 是多少什么" for number in counted]
    staff = "We had 341,000 employees worldwide, compared with 333,000 a year ago."
    assert ask_chinese.wrong(staff, "我们在全球有341,000名员工，一年前是333,000。") == []
    # 电话会上口头说的约数，下一句说了是什么。
    points = "We had a very broad-based distribution, over 2,000. I would call them undifferentiated."
    assert ask_chinese.wrong(points, "我们的分销铺得很广，有2,000多个点。这些点没什么差别。") == []


@pytest.mark.parametrize(("english", "chinese", "ok"), [
    ("We are working towards gross margins in the mid-70s range late this year.", "今年晚些时候毛利率做到{}。",
     {"75%左右": True, "70%中段": True, "79%": False, "80%": False}),
    ("Margins should be in the low 30s next quarter.", "下个季度利润率在{}。", {"30%出头": True, "35%": False}),
    ("We expect revenue to grow in the high teens.", "预计收入增长{}。", {"接近20%": True, "18%": True, "12%": False}),
    ("Same-store sales grew low to mid-single digits.", "同店销售增长{}。", {"1%到6%": True, "8%": False}),
    ("Traffic grew at a low double-digit rate.", "客流增长{}。", {"10%出头": True, "20%": False}),
    ("Growth included four points of price/mix across our markets.", "增长里有{}来自涨价和产品组合。",
     {"4个百分点": True, "5个百分点": False}),
    ("We gained half a point of value share in the quarter.", "这个季度市场份额升了{}。",
     {"0.5个百分点": True, "1个百分点": False}),
    ("We are spending half a billion dollars on staffing this year.", "今年在人手上花{}美元。",
     {"5亿": True, "10亿": False}),
    ("Organic growth slowed by about a point from last quarter.", "内生增长比上一季慢了{}左右。",
     {"1个百分点": True, "2个百分点": False}),
    ("Lower prices reduced revenues by approximately 1 percentage point.", "降价让收入少了约{}。",
     {"1个百分点": True, "2个百分点": False}),
    ("All five of our half-billion-user products now carry it.", "五款用户达到{}的产品都用上了。",
     {"5亿": True, "15亿": False}),
    ("We expect to spend two and a half billion dollars on plants.", "建厂要花{}美元。", {"25亿": True, "20亿": False}),
    ("Freight added a couple hundred basis points of margin.", "运费让毛利率高了{}。",
     {"2个百分点": True, "3个百分点": False}),
])
def test_a_figure_said_out_loud_is_put_the_chinese_way(english, chinese, ok):
    """电话会上给指引常说「mid-70s」「four points」：译成「75%左右」「4个百分点」，原文里没有这几个字，也算对。"""
    assert {said: not ask_chinese.wrong(english, chinese.format(said)) for said in ok} == ok


def test_a_line_of_product_names_is_still_chinese():
    """「主要是 AMD EPYC、AMD Instinct 卖得好」字母比汉字多。"""
    source = "primarily driven by strong demand for our AMD EPYC, AMD Instinct and AMD Ryzen AI products."
    assert ask_chinese.wrong(source, "主要是 AMD EPYC、AMD Instinct 和 AMD Ryzen AI 卖得好。") == []
    for left in ("主要是因为 strong demand for our AMD EPYC products.", "主要是 AMD EPYC。"):
        assert ask_chinese.wrong(source, left) == ["没有译成中文"]
    # 名字当中的 for 不算漏译。
    named = "Our Suite includes Mail, Docs, Calendar, Drive, and Meet, with features like Pilot for Our Suite."
    listed = "Our Suite 包括 Mail、Docs、Calendar、Drive 和 Meet"
    assert ask_chinese.wrong(named, f"{listed}，带着 Pilot for Our Suite 这类功能。") == []
    assert ask_chinese.wrong(named, f"{listed}，for Our Suite 带着 Pilot 这类功能。") == ["没有译成中文"]


def _model(monkeypatch, *replies):
    asked, left = [], list(replies)

    def chat(settings, messages, *, usage, json_object):
        asked.append((settings.llm_effort, messages[0]["content"], json.loads(messages[1]["content"])))
        reply = left.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return json.dumps(reply, ensure_ascii=False), "synthetic"

    monkeypatch.setattr(ask_chinese, "chat", chat)
    return asked


SETTINGS = Settings(
    database_url="postgresql://unused", data_dir=Path("/tmp"), public_base_url="http://127.0.0.1:8088",
    bind_host="127.0.0.1", bind_port=8088, allow_nonlocal_bind=False, sources_path=Path("/tmp/sources.yaml"),
    display_timezone="Asia/Shanghai", llm_provider="deepseek", llm_effort="max",
)


def test_the_ones_that_do_not_match_are_asked_once_more(monkeypatch):
    texts = {2: MARGIN, 5: "Comparable sales〔同店销售〕 decreased 13% as traffic and conversion both went down."}
    sales = "同店销售下降13%，客流和成交率都在往下走。"
    asked = _model(
        monkeypatch, {"2": RIGHT.replace("13亿", "130亿"), "5": f"同店销售〔同店销售〕{sales[4:]}"}, {"2": RIGHT})
    done, told = ask_chinese.translated(SETTINGS, texts, {})
    assert done == {2: RIGHT, 5: sales}  # 〔〕不带进译文，换行照原文
    assert told == {"asked": 2, "done": 2}
    assert [list(given) for _effort, _system, given in asked] == [["2", "5"], ["2"]]
    assert asked[0][0] == "low" and "130亿美元" in asked[1][1]


@pytest.mark.parametrize("replies, tries", [
    ([{"1": RIGHT.replace("6%", "9%")}] * 2, 2), ([LLMError("合成模型故障")], 1), ([{}, {}], 2),
])
def test_what_cannot_be_translated_right_stays_in_english(monkeypatch, replies, tries):
    asked = _model(monkeypatch, *replies)
    done, told = ask_chinese.translated(SETTINGS, {1: MARGIN}, {})
    assert done == {} and told["done"] == 0 and told["wrong"]["1"] and len(asked) == tries


def test_when_nobody_is_waiting_a_failed_call_is_tried_again(monkeypatch):
    """12-25 试挑，三家同一分钟没译成，摆出来只有英文。没人等着的再问一次，不说「上一次的译文有错」。"""
    asked = _model(monkeypatch, LLMError("合成模型故障"), {"1": RIGHT})
    done, told = ask_chinese.translated(SETTINGS, {1: MARGIN}, {}, patient=True)
    assert done == {1: RIGHT} and told == {"asked": 1, "done": 1}
    assert len(asked) == 2 and asked[0][1] == asked[1][1]
    asked = _model(monkeypatch, *[LLMError("合成模型故障")] * 2)
    done, told = ask_chinese.translated(SETTINGS, {1: MARGIN}, {}, patient=True)
    assert done == {} and told["wrong"] == {"1": [ask_chinese.NO_REPLY]} and len(asked) == 2


def test_what_the_lines_are_about_is_told_every_time(monkeypatch):
    """公司页概览上的（filings.in_chinese）：说明后面接上这几处摆在哪、说的是什么，重译的时候也带着。"""
    asked = _model(monkeypatch, {"1": RIGHT.replace("6%", "9%")}, {"1": RIGHT})
    ask_chinese.translated(SETTINGS, {1: MARGIN}, {}, about="\n\n第 1 处说的是毛利率")
    assert [system.count("第 1 处说的是毛利率") for _effort, system, _given in asked] == [1, 1]


def test_the_ones_asked_for_in_short_may_leave_figures_out(monkeypatch):
    """shorter 里的几处只写要紧的，少几个数收下；写出来的数还是要对。"""
    short = RIGHT.split("\n")[0]
    asked = _model(monkeypatch, {"1": short, "2": short}, {"2": RIGHT})
    done, _told = ask_chinese.translated(SETTINGS, {1: MARGIN, 2: MARGIN}, {}, shorter={1})
    assert done == {1: short, 2: RIGHT} and [list(given) for *_rest, given in asked] == [["1", "2"], ["2"]]
    assert ask_chinese.wrong(MARGIN, short.replace("57.1%", "75.1%"), whole=False)


def test_what_comes_before_is_given_along(monkeypatch):
    """摘出来的一两句，「that number」指什么在上文里：一起给，让它先写下指什么、再译。重译的时候也给。"""
    source = "That number is our peak, and it includes the $1.3 billion umbrella plant."
    right = "明年的资本开支就是最高点，里面有13亿美元是盖雨伞厂。"
    before = "[Pat Doe (Acme Securities): What about capital spending next year?] Sure."
    asked = _model(
        monkeypatch,
        {"1": {"指": {"That number": "明年的资本开支"}, "译文": right.replace("13亿", "130亿")}, "2": RIGHT},
        {"1": {"指": {"That number": "明年的资本开支"}, "译文": right}})
    done, told = ask_chinese.translated(SETTINGS, {1: source, 2: MARGIN}, {}, before={1: before})
    assert done == {1: right, 2: RIGHT} and told == {"asked": 2, "done": 2}
    assert [given for *_rest, given in asked] == [
        {"1": {"上文": before, "原文": source}, "2": {"上文": "", "原文": MARGIN}},
        {"1": {"上文": before, "原文": source}}]
    assert all(ask_chinese.REFERS in system for _effort, system, _given in asked)
    asked = _model(monkeypatch, {"1": RIGHT})
    ask_chinese.translated(SETTINGS, {1: MARGIN}, {})
    assert ask_chinese.REFERS not in asked[0][1] and asked[0][2] == {"1": MARGIN}


def test_what_else_is_wrong_is_up_to_the_caller(monkeypatch):
    """also 说不对的，和数字对不上一样重译一次，错在哪写给模型。"""
    asked = _model(monkeypatch, {"1": RIGHT, "2": RIGHT}, {"2": f"按财年算，{RIGHT}"})
    done, _told = ask_chinese.translated(
        SETTINGS, {1: MARGIN, 2: MARGIN}, {},
        also=lambda at, chinese: ["没说是财年"] if at == 2 and "财年" not in chinese else [])
    assert done == {1: RIGHT, 2: f"按财年算，{RIGHT}"}
    assert [list(given) for *_rest, given in asked] == [["1", "2"], ["2"]] and "没说是财年" in asked[1][1]


@pytest.mark.parametrize(("again", "kept"), [
    ("新技术推出的那年，毛利率会受影响。", "新技术推出的那年，毛利率会受影响。"),  # 译出来了
    ("lululemon 新技术推出的那年，毛利率会受影响。", "lululemon 新技术推出的那年，毛利率会受影响。"),  # 是名字
    ("新技术推出的那年，毛利率会降3%。", "新 technology 推出的那年，毛利率会受影响。"),  # 重译的反而不对
])
def test_english_words_left_inside_are_translated_once_more(monkeypatch, again, kept):
    source = "Our gross margin will be negatively affected in the year in which a new technology is introduced."
    first = {"1": "新 technology 推出的那年，毛利率会受影响。"}
    asked = _model(monkeypatch, first, {"1": again})
    done, told = ask_chinese.translated(SETTINGS, {1: source}, {}, patient=True)
    assert done == {1: kept} and told == {"asked": 1, "done": 1} and "没译的 technology" in asked[1][1]
    asked = _model(monkeypatch, first)  # 问库有人等着，不为这个再问一次
    assert ask_chinese.translated(SETTINGS, {1: source}, {})[0] == {1: first["1"]} and len(asked) == 1


def test_a_site_an_app_or_a_token_is_not_left_untranslated(monkeypatch):
    said = {"1": "我们在 example.com 和自己的 app 上卖伞，apps 里的价钱一样，也按 token 收费。"}
    asked = _model(monkeypatch, said)
    source = "We sell umbrellas on example.com and in our app, at the same price in all apps, and charge per token."
    assert ask_chinese.translated(SETTINGS, {1: source}, {}, patient=True)[0] == {1: said["1"]} and len(asked) == 1


@pytest.mark.parametrize("again", ["雨具分部（UoS）每寄出一把伞抽一笔。", "我们的UoS分部每寄出一把伞抽一笔。"])
def test_a_short_name_copied_as_it_is_is_translated_once_more(monkeypatch, again):
    """公司自己起的简称，全称给了还照抄的，再说一次；还照抄就照用，总比只摆英文强。"""
    source = "Our UoS segment earns a fee on each umbrella that a seller ships."
    asked = _model(monkeypatch, {"1": "UoS分部每寄出一把伞抽一笔。"}, {"1": again})
    done, told = ask_chinese.translated(
        SETTINGS, {1: source}, {}, patient=True, names={"UoS": "Umbrellas of Sorts"})
    assert done == {1: again} and told == {"asked": 1, "done": 1}
    assert "UoS 是 Umbrellas of Sorts。" in asked[0][1] and "没译的 UoS" in asked[1][1]


def test_line_breaks_in_the_reply_are_kept():
    assert ask_chinese._object(json.dumps({"1": "第一行\n第二行"})) == {"1": "第一行\n第二行"}
    # 换行没有转义的 JSON 不合规矩，也读得出来。
    assert ask_chinese._object('{"1": "第一行\n第二行"}')["1"].split() == ["第一行", "第二行"]
