"""几种现成问法的题目、填空校验和提示词（ask_forms）。"""

import re
from datetime import date

import pytest

from researchlib import ask_forms, ask_quotes, ask_sections, ask_style

# 写成一整篇的几种；其余的写在文章里那一句旁边。
WHOLE = (*ask_forms.PAGE_FORMS, "free", "day")


def _filled(form):
    given = {slot.name: "原话里的一句" if slot.name in ("claim", "line") else "开市客" for slot in form.slots}
    if form.id == "compare":
        given["b"] = "沃尔玛"
    if form.id == "day":
        given["day"] = "2026-12-22"
    return ask_forms.clean(form.id, given)


@pytest.mark.parametrize("form", ask_forms.FORMS.values(), ids=lambda form: form.id)
def test_every_form_has_a_title_and_prompts_without_leftover_slots(form):
    data = _filled(form)
    title = ask_forms.title(data)
    prompts = [ask_forms.write_prompt(data), ask_forms.pick_prompt(data), ask_forms.plan_prompt(data),
               ask_forms.edit_prompt(data),
               ask_forms.reader_prompt(data), ask_forms.verify_prompt(data),
               ask_forms.expand_note(data), title, *ask_forms.aspects(data, "开市客")]
    for text in prompts:
        # 「{}」是叫模型没有要写的就交回一个空的。
        assert not re.search(r"\{\w+\}", text), text
    assert len(title) <= 500
    assert "".join(text for text, _slot in ask_forms.parts(data)) == title
    assert [slot for _text, slot in ask_forms.parts(data) if slot] == [
        slot.name for slot in form.slots if not slot.optional
    ]
    # 整篇的几种结尾给三个可以接着问的，配一篇示例；写在句子旁边的不给。
    assert (ask_quotes.NEXT_HEADING in prompts[0]) is not form.short
    assert (ask_style.EXAMPLE_NOTE in prompts[0]) is not form.short
    assert form.article is form.short is (form.id not in WHOLE)


def test_a_draft_that_runs_long_or_short_is_sent_back_with_the_length_to_reach():
    for form_id in WHOLE:
        least, most = ask_forms.size({"id": form_id})
        assert 400 <= least < most >= 1500, form_id
    assert ask_forms.size({"id": "line"}) == ask_forms.size(None) == (0, 0)
    data = ask_forms.clean("debate", {"topic": "自营电商"})
    least, most = ask_forms.size(data)
    # 标记不算字数；超出一成以内的不管。
    assert ask_style.SAME_SIZE in ask_forms.edit_prompt(data, draft="字" * most + "[12「原话原话原话」]" * 99)
    long = ask_forms.edit_prompt(data, draft="字" * most * 2)
    assert f"原稿 {most * 2} 字" in long and f"改到 {most} 字以内" in long and ask_style.SAME_SIZE not in long
    # 太短的，资料多才叫它写够；资料少的本来就写不长。
    brief = "字" * (least - 1)
    assert ask_style.SAME_SIZE in ask_forms.edit_prompt(data, draft=brief)
    short = ask_forms.edit_prompt(data, draft=brief, plenty=True)
    assert f"原稿 {least - 1} 字" in short and f"写到 {least} 字以上" in short and ask_style.SAME_SIZE not in short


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


def test_where_the_reader_was_is_kept_but_stays_out_of_the_title():
    form = ask_forms.clean("here", {"question": "这是为什么？", "beside": "在美国，人比油贵得多"})
    assert ask_forms.title(form) == "这是为什么？" and form["slots"]["beside"] == "在美国，人比油贵得多"
    assert ask_forms.clean("here", {"question": "这是为什么？"})["slots"] == {"question": "这是为什么？"}
    with pytest.raises(ValueError, match="还没填问题"):
        ask_forms.clean("here", {"beside": "在美国"})


def test_no_form_means_a_free_question_and_unknown_stored_forms_are_ignored():
    assert ask_forms.clean(None, None) is None and ask_forms.clean("", {"company": "开市客"}) is None
    data = ask_forms.clean("debate", {"topic": "自营\x00电商"})
    assert data == {"id": "debate", "slots": {"topic": "自营 电商"}}
    assert ask_forms.stored({"form": data}) == data
    for scope in (None, {}, {"form": None}, {"form": {"id": "retired", "slots": {}}}, {"form": {"id": "debate"}}):
        assert ask_forms.stored(scope) is None


def _sources_for(example):
    """替示例编一份资料：原话照抄，数字都在。"""
    says = {}
    for mark in ask_quotes.marks(example):
        if mark["n"]:
            says.setdefault(int(mark["n"]), []).append(mark["say"] or "")
    return [{"n": n, "text": "。".join([*lines, ask_quotes.plain(example)])} for n, lines in says.items()]


@pytest.mark.parametrize("form_id", ask_style.EXAMPLES)
def test_the_examples_follow_the_rules_they_teach(form_id):
    """示例里的标记认得出、式子算得对、没有自己禁掉的句式和小标题：模型照着学的就是它。"""
    example = re.sub(r"^（题目是「[^」]+」）\n\n", "", ask_style.EXAMPLES[form_id])
    marks = ask_quotes.marks(example)
    assert [mark for mark in marks if mark["say"]], "示例里要有放在正文旁边的原话"
    assert [ask_quotes.sum_problem(mark["sum"]) for mark in marks if mark["sum"] ] == [
        "" for mark in marks if mark["sum"]
    ]
    passages = _sources_for(example)
    settled, counts = ask_quotes.settle(example, passages)
    assert counts["kept"] == len([mark for mark in marks if mark["say"]]) and counts["dropped"] == 0
    assert ask_quotes.tidy(settled) == settled
    assert ask_quotes.review(settled, passages, ["方伟"]) == (settled, [])
    # 段落不折行，段末不缺标点。
    for line in example.split("\n"):
        if line and line[0] not in "#|-站":
            assert re.search(r"(?:。|」\])$|[。][^。]*」\]。$", line) and len(line) > 30, line


def test_the_examples_agree_with_each_other_on_the_made_up_numbers():
    """几篇示例写的是同一家编出来的公司，账要对得上。"""
    whole = "".join(ask_style.EXAMPLES.values())
    assert 26 - 7 - 5 - 4 - 2 == 8 and "26 万元" in whole and "剩下 8 万元" in whole
    # 1200 家店，每家 8 万，将近 1 亿；自己造机器的 9 亿是九年的利润；修机器 2400 万是四分之一。
    assert 0.9 < 1200 * 8 / 10000 < 1 and 9 <= 9 / (1200 * 8 / 10000) < 10 and 2400 / (1200 * 8) == 0.25
    # 一家店一年摊的修理费用也对得上：2400 万摊到 1200 家正好是「修理和巡店 2 万」。
    assert 2400 / 1200 == 2
    # 一年新开 150 家，八年 2400 家；22 倍跌到 15 倍，一年不到 4%。
    assert 1200 + 150 * 8 == 2400 and (2 * 15 / 22) ** (1 / 8) - 1 < 0.04
    # 搬一次少收一个月、拆装 1 万，和一年要涨的房租（7 万到 10 万）一样多。
    assert round(26 / 12 + 1) == 10 - 7


@pytest.mark.parametrize("form_id", [form.id for form in ask_forms.FORMS.values() if form.outlined])
def test_the_example_outlines_follow_the_rules_they_teach(form_id):
    """先列提纲的几种各有一份示范，拆得开；一节一个问题、最多三件事，件件标出处，最后一节以外都写着接下去问什么。"""
    outline = ask_style.OUTLINES[form_id]
    assert outline in ask_forms.plan_prompt(_filled(ask_forms.FORMS[form_id]))
    opening, *parts = ask_sections.split(outline)
    assert opening.plan.startswith("主线：") and "\n开头：" in opening.plan and len(parts) >= 2
    for part in parts:
        told = [line for line in part.plan.split("\n") if line.startswith("- ")]
        facts = [line for line in told if not line.startswith("- 表「")]
        # 「另外几篇」是某一天收在末尾的零碎，没有一个问题要答。
        assert part.plan.startswith("问题：") or part.heading == "另外几篇", part
        assert 1 <= len(facts) <= 3, part
        assert all(ask_quotes.cited(line) for line in facts), part
        assert ("\n接下去：" in part.plan) is (part is not parts[-1]), part
    assert "不讲的：" in outline and "不讲的" not in ask_sections.told(outline)
    # 和示例文章是同一件事：文章里的几节都在提纲里，先后一样。
    written = re.findall(r"^## (.+)$", ask_style.EXAMPLES[form_id], re.M)
    planned = [part.heading for part in parts]
    assert [heading for heading in planned if heading in written] == written


def test_trials_are_checked_before_anything_runs():
    form = ask_forms.clean("explain", {"company": "开市客"})
    assert ask_forms.clean_trial(None, None, allowed=False) is None
    given = {"write": " 换一种写法\x00 ", "reader": "", "edit": "", "reuse": 12, "draft": True}
    assert ask_forms.clean_trial(given, form, allowed=True) == {
        "write": "换一种写法", "reader": "", "edit": "", "reuse": 12, "draft": True,
    }
    given = {"model": "deepseek-v4-pro", "model_for": ["plan"], "plan": "先列提纲", "sections": True}
    assert ask_forms.clean_trial(given, form, allowed=True) == given
    given = {"outline": "## 会员费", "sections": False, "reuse": 12}
    assert ask_forms.clean_trial(given, form, allowed=True) == given
    for value, asked, allowed, said in (
        ({"sections": "true"}, form, True, "trial.sections"),
        ({"plan": "先列提纲", "outline": "## 会员费"}, form, True, "只给一样"),
        ({"model_for": ["plan"]}, form, True, "和 model 一起"),
        ({"model": "deepseek-v4-pro", "model_for": ["verify"]}, form, True, "trial.model_for"),
        ({"model": "deepseek-v4-pro", "model_for": "plan"}, form, True, "trial.model_for"),
        ({"model": "deepseek-chat"}, form, True, "trial.model"),
        ({"model": ["deepseek-flash"]}, form, True, "trial.model"),
        ({"write": "x"}, form, False, "unlisted"),
        ({"write": "x"}, None, True, "unlisted"),
        (["write"], form, True, "只能有"),
        ({"system": "x"}, form, True, "只能有"),
        ({"pick": 3}, form, True, "trial.pick"),
        ({"pick": "长" * 16001}, form, True, "16000 字以内"),
        ({"reuse": "12"}, form, True, "trial.reuse"),
        ({"reuse": True}, form, True, "trial.reuse"),
        ({"draft": True}, form, True, "和 reuse 一起"),
    ):
        with pytest.raises(ValueError, match=said):
            ask_forms.clean_trial(value, asked, allowed=allowed)


def test_replaced_prompts_keep_their_own_braces():
    form = ask_forms.clean("explain", {"company": "开市客"})
    assert ask_forms.pick_prompt(form, '题目是{title}，交回 {"1": "甲"} {别的}') == (
        '题目是讲懂开市客这门生意，交回 {"1": "甲"} {别的}'
    )


@pytest.mark.parametrize("text", ["2026-12-02", "2026/12/2", "2026年12月2日", " 2026 年 12 月 2 日 ", "2026-12-02日"])
def test_a_day_is_stored_one_way_however_it_was_written(text):
    form = ask_forms.clean("day", {"day": text})
    assert form["slots"] == {"day": "2026 年 12 月 2 日"} and ask_forms.day(form) == date(2026, 12, 2)
    assert ask_forms.title(form) == "2026 年 12 月 2 日讲了什么"
    # 存下来的再读一遍还是它；题目当成一句问题打进来，也认得出问的是哪一天。
    assert ask_forms.stored({"form": form}) == form == ask_forms.match(ask_forms.title(form))


@pytest.mark.parametrize("text", ["昨天", "2026-13-01", "2026-02-30", "12-02", "2026-12-02 到 12-05", "0000-01-01"])
def test_a_day_that_cannot_be_read_is_refused(text):
    with pytest.raises(ValueError, match="日子要写成 2026-12-22 这样"):
        ask_forms.clean("day", {"day": text})
