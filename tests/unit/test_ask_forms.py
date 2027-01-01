"""几种现成问法的题目、填空校验和提示词（ask_forms、ask_style）。"""

import re
from datetime import date

import pytest

from researchlib import ask, ask_arrange, ask_forms, ask_quotes, ask_style, readable

# 挑原文、排成一页的几种；其余的写在文章里那一句旁边。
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
    prompts = (
        [ask_forms.write_prompt(data)] if form.short
        else [ask_forms.pick_prompt(data), ask_forms.arrange_prompt(data), ask_forms.recheck_prompt(data)]
    )
    prompts += [ask_forms.expand_note(data), title, *ask_forms.aspects(data, "开市客")]
    for text in prompts:
        # 「{}」是叫模型没有要改的就交回一个空的。
        assert not re.search(r"\{\w+\}", text), text
    assert len(title) <= 500
    assert "".join(text for text, _slot in ask_forms.parts(data)) == title
    assert [slot for _text, slot in ask_forms.parts(data) if slot] == [
        slot.name for slot in form.slots if not slot.optional
    ]
    assert form.article is form.short is (form.id not in WHOLE)
    if not form.short:
        # 每一种要挑什么、照什么先后排，写进各自那一步的说明。
        assert form.wants and form.wants in prompts[0] and form.order and form.order in prompts[1]


def test_title_puts_a_space_between_chinese_and_latin_only():
    title = ask_forms.title(ask_forms.clean("compare", {"a": "Meta", "b": "腾讯"}))
    assert title == "把 Meta 和腾讯放在一起比"
    assert ask_forms.title(ask_forms.clean("explain", {"company": " 开市客\n"})) == "讲懂开市客这门生意"
    parts = ask_forms.parts(ask_forms.clean("explain", {"company": "Meta"}))
    assert parts == [("讲懂 ", ""), ("Meta ", "company"), ("这门生意", "")]


@pytest.mark.parametrize(("form", "slots", "said"), [
    ("nope", {}, "没有这种问法"),
    ("explain", {}, "请填写公司"),
    ("explain", {"company": "  "}, "请填写公司"),
    ("explain", "开市客", "请填写公司"),
    ("explain", {"company": "长" * 41}, "不超过 40 个字"),
    ("compare", {"a": "Meta", "b": "meta"}, "请填写两家不同的公司"),
    ("critique", {"claim": "长" * 401}, "不超过 400 个字"),
])
def test_bad_forms_are_refused_in_words_the_reader_can_use(form, slots, said):
    with pytest.raises(ValueError, match=said):
        ask_forms.clean(form, slots)


def test_where_the_reader_was_is_kept_but_stays_out_of_the_title():
    form = ask_forms.clean("here", {"question": "这是为什么？", "beside": "在美国，人比油贵得多"})
    assert ask_forms.title(form) == "这是为什么？" and form["slots"]["beside"] == "在美国，人比油贵得多"
    assert ask_forms.clean("here", {"question": "这是为什么？"})["slots"] == {"question": "这是为什么？"}
    with pytest.raises(ValueError, match="请填写问题"):
        ask_forms.clean("here", {"beside": "在美国"})


def test_no_form_means_a_free_question_and_unknown_stored_forms_are_ignored():
    assert ask_forms.clean(None, None) is None and ask_forms.clean("", {"company": "开市客"}) is None
    data = ask_forms.clean("debate", {"topic": "自营\x00电商"})
    assert data == {"id": "debate", "slots": {"topic": "自营 电商"}}
    assert ask_forms.stored({"form": data}) == data
    for scope in (None, {}, {"form": None}, {"form": {"id": "retired", "slots": {}}}, {"form": {"id": "debate"}}):
        assert ask_forms.stored(scope) is None


def _example():
    """示例里的几条资料和交回来的那个 JSON，照真的资料一样读进来。"""
    head, reply = ask_style.ARRANGE_EXAMPLE.split("\n交回：\n")
    pages = {}
    for block in re.split(r"\n(?=\[\d+\] )", head)[1:]:
        number = int(re.match(r"\[(\d+)\]", block)[1])
        lines = tuple(re.findall(r"^\d+｜(.+)$", block, re.M))
        pages[number] = ask_arrange.Page(lines, tuple(readable.units(lines)))
        # 编号照句子数，一行正好一句。
        assert len(pages[number].units) == len(lines), number
    return pages, ask_arrange.parse(reply.split("\n\n")[0]), reply


def test_the_example_follows_the_rules_it_teaches():
    """示例里取的几句真的在资料里，画线的半句抄得一字不差，开头每句都标着根据：模型照着学的就是它。"""
    pages, data, told = _example()
    arranged = ask_arrange.settle(data, pages)
    assert [[(cut.n, cut.key) for cut in group.cuts] for group in arranged.groups] == [
        [(pick["n"], pick["key"]) for pick in group["picks"]] for group in data["groups"]
    ]
    for group, asked in zip(arranged.groups, data["groups"], strict=True):
        assert group.title == asked["title"] and 6 <= len(group.title) <= 16
        for cut, pick in zip(group.cuts, asked["picks"], strict=True):
            assert cut.text == pages[cut.n].text(pick["from"] - 1, pick["to"] - 1) and 40 <= len(cut.text) <= 250
    sentences = [data["lead"][start:end] for start, end in ask_quotes.sentences(data["lead"])]
    assert all(ask_quotes.cited(sentence) for sentence in sentences)
    assert ask_quotes.cited(arranged.lead) == list(range(1, len(arranged.cuts) + 1))
    # 讲通一步常常要两处（一处算账，一处讲客人为什么愿意），只有一处讲透的就一处：两种样子都要有。
    assert sorted({len(group.cuts) for group in arranged.groups}) == [1, 2]
    # 排之前一步一条过的单子：写着用哪一条的，页上都摆了。
    steps = ask_arrange.ticked(data)
    assert [number for step in steps for number in ask_quotes.cited(step)] == [cut.n for cut in arranged.cuts]
    # 大学城关了三家店，伤不到它整门生意：单子上写「没有」，页上不摆，开头不提。
    assert "没有" in steps[-1] and "大学城" in steps[-1]
    assert all(cut.n != 17 for cut in arranged.cuts) and "大学城" not in arranged.lead
    # 没选的那几条，说明里都讲了为什么。
    assert set(pages) == {3, 5, 8, 9, 11, 14, 17, 20} and all(f"[{number}]" in told for number in pages)


def test_nothing_bad_has_to_be_found_unless_the_reader_asks_for_it():
    """Zhilin 12-25：「很多公司就没什么问题 不要为了看空而看空」。读者没问短处的几种问法，要讲清楚的几样里不单列
    输在哪里、风险、担心什么；伤到了整门生意的那一样，没有就写没有。自己要挑毛病的照旧两边都找。"""
    for name in ("explain", "compare", "change"):
        form = ask_forms.FORMS[name]
        assert not re.search("输给|动摇|风险|担心|短处|难受", " ".join(form.steps)), name
    assert "写「没有」" in ask_forms.FORMS["explain"].order
    assert any("推翻" in step for step in ask_forms.FORMS["critique"].steps)
    # 几位作者没有争的，照实说没有争。
    assert "没有争" in ask_forms.FORMS["debate"].order


def test_the_example_adds_up():
    """编出来的账要对得上：收 26 万花 18 万剩 8 万，多雇两个人花 14 万就亏 6 万。"""
    text = ask_style.ARRANGE_EXAMPLE
    assert 26 - 18 == 8 and 8 - 14 == -6
    assert all(said in text for said in ("一年收 26 万元", "花掉 18 万", "剩下 8 万", "一年工资 14 万", "变成亏 6 万"))
    # 修理工以前一天修两台，在青石修六台，摊到每台上是三分之一。
    assert all(said in text for said in ("他修了六台机器", "一天只修得了两台", "只有三分之一"))


def test_the_statement_in_the_filing_note_has_a_number_of_its_own():
    """带着利润表时接的那一段说明也拿示例举例：它的编号示例里没有用过，加到哪一组是示例里真有的那一组。"""
    pages, data, _told = _example()
    number = int(re.search(r"^\[(\d+)\] 公司财报", ask.BOOKS_PICKS, re.M)[1])
    assert number not in pages and f'"n": {number},' in ask.BOOKS_PICKS
    assert re.search(r"就在「(.+?)」那一组", ask.BOOKS_PICKS)[1] in [group["title"] for group in data["groups"]]


def test_trials_are_checked_before_anything_runs():
    form = ask_forms.clean("explain", {"company": "开市客"})
    assert ask_forms.clean_trial(None, None, allowed=False) is None
    given = {"arrange": " 换一种排法\x00 ", "recheck": "", "reuse": 12, "model": "deepseek-v4-pro"}
    assert ask_forms.clean_trial(given, form, allowed=True) == {
        "arrange": "换一种排法", "recheck": "", "reuse": 12, "model": "deepseek-v4-pro",
    }
    for value, asked, allowed, said in (
        ({"model": "deepseek-chat"}, form, True, "trial.model"),
        ({"model": ["deepseek-flash"]}, form, True, "trial.model"),
        ({"arrange": "x"}, form, False, "unlisted"),
        ({"arrange": "x"}, None, True, "unlisted"),
        (["arrange"], form, True, "只能有"),
        ({"write": "x"}, form, True, "只能有"),
        ({"pick": 3}, form, True, "trial.pick"),
        ({"pick": "长" * 16001}, form, True, "16000 字以内"),
        ({"reuse": "12"}, form, True, "trial.reuse"),
        ({"reuse": True}, form, True, "trial.reuse"),
    ):
        with pytest.raises(ValueError, match=said):
            ask_forms.clean_trial(value, asked, allowed=allowed)


def test_replaced_prompts_keep_their_own_braces():
    form = ask_forms.clean("explain", {"company": "开市客"})
    assert ask_forms.pick_prompt(form, '题目是{title}，交回 {"1": "甲"} {别的}') == (
        '题目是讲懂开市客这门生意，交回 {"1": "甲"} {别的}'
    )


def test_a_question_with_several_steps_asks_every_batch_for_each_of_them():
    explain = ask_forms.pick_prompt(ask_forms.clean("explain", {"company": "青石洗衣"}))
    steps = ask_forms.FORMS["explain"].steps
    assert explain.count("\n# ") == len(steps) == 7 and all(f"\n# {step}\n[编号]" in explain for step in steps)
    assert "每一样最多 2 条" in explain and "最多挑" not in explain
    compare = ask_forms.pick_prompt(ask_forms.clean("compare", {"a": "青石洗衣", "b": "Bluewash"}))
    assert "\n# 青石洗衣怎么赚钱" in compare and "\n# Bluewash 怎么赚钱" in compare
    # 真的买了多少、卖了多少单列一样，写着「只谈股价的不挑」也不算进去。
    change = ask_forms.clean("change", {"author": "王小明", "company": "青石洗衣"})
    assert "\n# 当时的价钱，他买了、加了、卖了，还是没有动\n[编号]" in ask_forms.pick_prompt(change)
    assert "不算只谈股价" in ask_forms.pick_prompt(change)
    assert "不算下面说的「只谈股价」" in ask_forms.arrange_prompt(change)
    # 要讲哪几样事先不知道的，照旧挑一串。
    free = ask_forms.pick_prompt(ask_forms.clean("free", {"question": "青石洗衣贵吗"}))
    assert "最多挑 10 条，一行一条" in free and "\n# " not in free
    assert not any("{" in text for text in (explain, compare, free))


def test_a_batch_gathered_for_one_side_is_picked_for_that_side_first():
    form = ask_forms.clean("explain", {"company": "青石洗衣"})
    staff = "管理层和员工怎么做事，文化健不健康"
    told = ask_forms.pick_prompt(form, first=staff)
    assert f"最可能讲到「{staff}」" in told and "最多 5 条" in told and "每样最多一条" in told
    # 几样都列着，先挑的那一样在最前。
    listed = [line[2:] for line in told.split("\n") if line.startswith("# ")]
    assert listed[0] == staff and sorted(listed) == sorted(ask_forms.steps(form)) and "{" not in told
    # 说明里别的话不跟它打架：「每样先挑一条，都有了再挑第二条」只写给没分样的。
    assert "都有了再挑第二条" not in told
    assert "都有了再挑第二条" in ask_forms.pick_prompt(ask_forms.clean("free", {"question": "青石洗衣贵吗"}))
    # 看法怎么变的、挑毛病，几样和先后有关、和题目连着，照旧按日期读。
    assert [name for name, form in ask_forms.FORMS.items() if form.by_step] == ["explain", "compare"]


def test_each_side_is_looked_for_with_and_without_the_company_name():
    explain = ask_forms.step_sentences(ask_forms.clean("explain", {"company": "青石洗衣"}))
    assert ("对手照着做卡在哪里", ("对手照着做卡在哪里", "青石洗衣，对手照着做卡在哪里")) in explain
    compare = dict(ask_forms.step_sentences(ask_forms.clean("compare", {"a": "青石洗衣", "b": "Bluewash"})))
    assert compare["客人在两家之间怎么选"][1] == "青石洗衣和Bluewash，客人在两家之间怎么选"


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
