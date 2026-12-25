"""图里的话是谁说的。人和话都是编的。"""

import pytest

from researchlib import pictured

OWNERS = ("方伟", "方伟Rey")


def _message(speaker: str, text: str, *, mine: bool = False, quote: dict | None = None) -> dict:
    return {"type": "message", "speaker": speaker, "self": mine, "text": text, **({"quote": quote} if quote else {})}


CHAT = {"kind": "chat", "blocks": [
    _message("王小明", "盯着这一家店不就行了，天天看别家浪费时间"),
    _message("", "同一个行业的几家要对照着看", mine=True),
    _message("", "你会知道毛利六成是怎么来的", mine=True,
             quote={"speaker": "李四", "self": False, "text": "这家店的毛利有六成"}),
    _message("", "渠道费率低是什么原因", mine=True),
    _message("", "看不清名字的人说货架太长了"),
]}
PAGE = {"kind": "text", "blocks": [
    {"type": "text", "text": "我做了一个深思熟虑的决定：把这家店卖掉，全部换成对面那家。"},
    {"type": "table", "rows": [["店", "毛利率"], ["甲店", "六成"]]},
]}
POST = {"kind": "post", "blocks": [_message("方伟看十年", "这家店的品种少，进价就低"),
                                   _message("方伟（读者）", "我也觉得进价低是真本事")]}


@pytest.mark.parametrize(("quote", "shown"), [
    ("盯着这一家店不就行了", "图片里「王小明」说的"),
    ("这家店的毛利有六成", "图片里「李四」说的"),
    ("看不清名字的人说货架太长了", "图片里网友说的"),
    ("同一个行业的几家要对照着看\n你会知道毛利六成是怎么来的", ""),
    ("渠道费率低是什么原因", ""),
    ("把这家店卖掉，全部换成对面那家", "图片里的字"),
    ("甲店 | 六成", ""),  # 太短，哪一格都对得上
    ("店 | 毛利率 | 甲店 | 六成", "图片里的字"),
    ("这家店的品种少，进价就低", ""),
    ("我也觉得进价低是真本事", ""),
    ("图里没有的一句话", ""),
])
def test_who_said_the_words_in_the_picture(quote, shown):
    assert pictured.label(quote, [CHAT, PAGE, POST], OWNERS) == shown


def test_words_he_also_said_himself_are_his():
    again = {"kind": "chat", "blocks": [_message("王小明", "渠道费率低是什么原因")]}
    assert pictured.label("渠道费率低是什么原因", [again, CHAT], OWNERS) == ""


@pytest.mark.parametrize(("line", "shown"), [
    ("方伟看十年", ""),
    ("方伟 Rey 的主题", ""),
    ("回复方伟", "图片里的字"),
    ("方伟：这篇文章把进价低的道理讲得很清楚", "图片里的字"),
])
def test_a_page_signed_with_his_own_account_is_his(line, shown):
    page = {"kind": "text", "blocks": [
        {"type": "text", "text": "这家店的护城河铁板一块，跌下来我也会买。"},
        {"type": "text", "text": line, "small": True},
        _message("王小明", "这家店的货架太长了，我不会买"),
    ]}
    assert pictured.label("跌下来我也会买", [page], OWNERS) == shown
    assert pictured.label("这家店的货架太长了", [page], OWNERS) == "图片里「王小明」说的"
