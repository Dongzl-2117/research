"""站内 flash 起题：校验输出，不打真接口。"""

import pytest

from researchlib import zsxq_title_ai
from researchlib.zsxq_title_ai import accept_ai_title


def test_accept_ai_title_rejects_shells_placeholders_and_ellipsis():
    assert accept_ai_title("泡泡玛特下跌是自身问题，关键看一年底线") == "泡泡玛特下跌是自身问题，关键看一年底线"
    assert accept_ai_title("标题：西部矿业安全边际比巴菲特买中石油差很多") == "西部矿业安全边际比巴菲特买中石油差很多"
    assert accept_ai_title("「泡泡玛特：」") is None
    assert accept_ai_title("泡泡玛特：") is None
    assert accept_ai_title("无标题") is None
    assert accept_ai_title("护城河还在…") is None
    assert accept_ai_title("AI算力是一个很新都东西") == "AI算力是一个很新的东西"
    assert accept_ai_title("存在运用杠杆") == "存在运营杠杆"
    assert accept_ai_title("很长" * 30) is None
    # 24002：评论列表残屑不能当模型给出的标题。
    live = "泡泡玛特： 泡泡玛特： 评论（1） - 王小明（2026-10-28 09"
    assert accept_ai_title(live) is None


def test_accept_ai_title_keeps_paired_marks_at_the_edges():
    """只去包住整行的引号。开头的书名号配得上对，是标题的一部分。"""
    assert accept_ai_title("“腾讯的护城河还在”") == "腾讯的护城河还在"
    assert accept_ai_title("《穷查理宝典》读后感") == "《穷查理宝典》读后感"
    assert accept_ai_title("“腾讯”的护城河还在") == "“腾讯”的护城河还在"
    assert accept_ai_title("腾讯的护城河还在（上）") == "腾讯的护城河还在（上）"
    assert accept_ai_title("“估值越低，回购越划算") == "估值越低，回购越划算"


def test_accept_ai_title_drops_the_narrator_lead():
    """flash 常把题写成「作者认为……」「方伟判断……」。卡片上有作者，引子去掉再用。"""
    assert accept_ai_title("方伟判断西部矿业安全边际远逊2002年中石油") == "西部矿业安全边际远逊2002年中石油"
    assert accept_ai_title("作者认为，泡泡玛特下跌是自身问题") == "泡泡玛特下跌是自身问题"
    assert accept_ai_title("作者认为的好公司要有护城河") == "作者认为的好公司要有护城河"


@pytest.mark.parametrize(
    "body",
    ["", "「图片」", "# 「图片」\n\n![](a.jpg)", "！！！", "🐮", "#某某公司#", "泡泡玛特：", "[https://a.b/c](https://a.b/c)"],
)
def test_nothing_to_title_from_does_not_ask_the_model(monkeypatch, body):
    """只有一张没字的图、一个表情、一条链接的帖子：问模型会编出「2025年2月6日分享的一张图片」（12817）。"""
    asked = []

    def chat(_settings, messages, **_kwargs):
        asked.append(messages[-1]["content"])
        return "2025年2月6日分享的一张图片", "模型"

    monkeypatch.setattr(zsxq_title_ai, "llm_configured", lambda _settings: True)
    monkeypatch.setattr(zsxq_title_ai, "chat", chat)
    assert zsxq_title_ai.generate_ai_title(None, body=body, when="2025-02-06", old_title="「图片」") is None
    assert asked == []
    # 图里有字、有导读的照问。
    assert zsxq_title_ai.generate_ai_title(None, body=body, ocr="方伟：茅台批价这一周没动。") is not None
    assert zsxq_title_ai.generate_ai_title(None, body=body, digest="渠道还在观望。") is not None
    assert len(asked) == 2
