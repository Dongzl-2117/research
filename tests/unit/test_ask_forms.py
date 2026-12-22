"""几种现成问法的题目、填空校验和提示词（ask_forms）。"""

import re

import pytest

from researchlib import ask_forms, ask_quotes


def _filled(form):
    given = {slot.name: "原话里的一句" if slot.name in ("claim", "line") else "开市客" for slot in form.slots}
    if form.id == "compare":
        given["b"] = "沃尔玛"
    return ask_forms.clean(form.id, given)


@pytest.mark.parametrize("form", ask_forms.FORMS.values(), ids=lambda form: form.id)
def test_every_form_has_a_title_and_prompts_without_leftover_slots(form):
    data = _filled(form)
    title = ask_forms.title(data)
    prompts = [ask_forms.write_prompt(data), ask_forms.extract_prompt(data), ask_forms.expand_note(data), title,
               *ask_forms.aspects(data, "开市客")]
    for text in prompts:
        assert not re.search(r"\{\w*\}", text), text
    assert len(title) <= 500
    assert "".join(text for text, _slot in ask_forms.parts(data)) == title
    assert [slot for _text, slot in ask_forms.parts(data) if slot] == [slot.name for slot in form.slots]
    # 问库页的几种结尾给三个可以接着问的；写在句子旁边的不给。
    assert (ask_quotes.NEXT_HEADING in prompts[0]) is (form.id in ask_forms.PAGE_FORMS)
    assert form.article is (form.id not in ask_forms.PAGE_FORMS)


def test_title_puts_a_space_between_chinese_and_latin_only():
    title = ask_forms.title(ask_forms.clean("compare", {"a": "Meta", "b": "腾讯"}))
    assert title == "把 Meta 和腾讯放在一起比"
    assert ask_forms.title(ask_forms.clean("explain", {"company": " 开市客\n"})) == "讲懂开市客这门生意"
    parts = ask_forms.parts(ask_forms.clean("explain", {"company": "Meta"}))
    assert parts == [("讲懂 ", ""), ("Meta ", "company"), ("这门生意", "")]


@pytest.mark.parametrize(("form", "slots", "said"), [
    ("nope", {}, "没有这种问法"),
    ("explain", {}, "还没填公司"),
    ("explain", {"company": "  "}, "还没填公司"),
    ("explain", "开市客", "还没填公司"),
    ("explain", {"company": "长" * 41}, "不超过 40 个字"),
    ("compare", {"a": "Meta", "b": "meta"}, "两家公司要不一样"),
    ("critique", {"claim": "长" * 401}, "不超过 400 个字"),
])
def test_bad_forms_are_refused_in_words_the_reader_can_use(form, slots, said):
    with pytest.raises(ValueError, match=said):
        ask_forms.clean(form, slots)


def test_no_form_means_a_free_question_and_unknown_stored_forms_are_ignored():
    assert ask_forms.clean(None, None) is None and ask_forms.clean("", {"company": "开市客"}) is None
    data = ask_forms.clean("debate", {"topic": "自营\x00电商"})
    assert data == {"id": "debate", "slots": {"topic": "自营 电商"}}
    assert ask_forms.stored({"form": data}) == data
    for scope in (None, {}, {"form": None}, {"form": {"id": "retired", "slots": {}}}, {"form": {"id": "debate"}}):
        assert ask_forms.stored(scope) is None


def test_the_example_in_the_prompt_follows_its_own_rules():
    """示例里的标记认得出、式子算得对、没有自己禁掉的句式：模型照着学的就是它。"""
    marks = ask_quotes.marks(ask_forms.EXAMPLE)
    assert [bool(mark["say"]) for mark in marks if mark["n"]] == [False, True]
    assert [ask_quotes.sum_problem(mark["sum"]) for mark in marks if mark["sum"]] == [""]
    passages = [
        {"n": 3, "text": "一碗卖 18 元，料 5 元，人工 4 元，房租 2 元，水电 1 元，剩 6 元。别家雇七个人，人工 7 元。"},
        {"n": 8, "text": "我们店里没有厨师，新来的人学三天就能站灶台。"},
    ]
    example = ask_forms.EXAMPLE.split("\n", 1)[1]
    settled, counts = ask_quotes.settle(example, passages)
    assert counts["kept"] == 1 and counts["dropped"] == 0
    assert ask_quotes.tidy(settled) == settled
    assert ask_quotes.review(settled, passages, ["王小明"]) == (settled, [])
