"""回答排成「批注本」（ask_layout）：认出各部分、出处怎么摆、旧回答和写到一半的回答也走同一条路。"""

import re

import pytest

from researchlib import ask_forms, ask_layout

COSTCO = {
    "n": 1, "url": "/articles/7?chunk=0", "author": "方伟", "date": "2026-06-16", "title": "仓储店的账",
    "text": "开市客的毛利率只有 11%，运营费用率 9%。会员费一年收 46 亿美元，几乎全是利润。",
}
STORE = {
    "n": 2, "url": "/articles/8?chunk=3", "author": "黑黑无常", "date": "2026-06-17", "title": "山姆的门店",
    "text": "山姆在中国开了七十多家店。",
}
ENGLISH = {"n": 3, "url": "/articles/9", "author": "Ben Thompson", "date": "2026-07-01", "title": "Costco",
           "text": "Costco makes its money on membership fees."}


def _build(answer, form=None, citations=(COSTCO, STORE, ENGLISH)):
    return ask_layout.build(answer, list(citations), ask_forms.clean(form, _SLOTS[form]) if form else None)


_SLOTS = {
    "explain": {"company": "开市客"},
    "compare": {"a": "开市客", "b": "山姆"},
    "change": {"author": "方伟", "company": "泡泡玛特"},
    "debate": {"topic": "Meta 的 AI 投入"},
    "critique": {"claim": "服务别人学不会，这就是护城河。"},
}


def _text(html):
    return re.sub(r"<[^>]+>", "", str(html))


def test_a_long_answer_becomes_lead_sections_toc_and_next_questions():
    page = _build(
        "开市客靠会员费赚钱。\n\n## 定价\n\n毛利率只有 11%[1]。\n\n## 会员费\n\n几乎全是利润[1]。\n\n"
        "## 门店\n\n山姆开了七十多家[2]。\n\n## 接着问\n- 会员费还能涨多少\n- 讲懂山姆这门生意\n",
        "explain",
    )
    assert _text(page.lead) == "开市客靠会员费赚钱。"
    assert [section.title for section in page.sections] == ["定价", "会员费", "门店"]
    assert [(item["id"], item["title"]) for item in page.as_dict()["toc"]] == [
        ("s1", "定价"), ("s2", "会员费"), ("s3", "门店"),
    ]
    assert page.next == ["会员费还能涨多少", "讲懂山姆这门生意"]
    assert (page.marks, page.quotes) == (3, 0)
    # 两节的不给目录。
    assert _build("开头。\n\n## 甲\n\n一。\n\n## 乙\n\n二。").toc == []


def test_the_authors_words_sit_beside_the_half_sentence_they_back():
    page = _build("它把价格压到最低，会员费几乎全是利润[1「会员费一年收 46 亿美元，几乎全是利润。」]，所以续费率高。")
    html = str(page.lead)
    assert '<label class="q" for="r1" data-n="1">会员费几乎全是利润</label>' in html
    assert re.search(
        r'<span class="note" data-n="1"><a href="/articles/7\?chunk=0"><span class="say">会员费一年收 46 亿美元，'
        r'几乎全是利润。</span><small>方伟 · 2026-06-16</small></a></span>', html)
    assert "，所以续费率高。" in html and page.quotes == page.marks == 1
    # 同一句原话只在旁边摆一次，后面再用到的点开看。
    twice = "赚的是会员费[1「几乎全是利润。」]。再说一遍赚的是会员费[1「几乎全是利润。」]。"
    again = _build(twice)
    assert (again.quotes, again.marks) == (1, 2) and str(again.lead).count('class="note fold"') == 1


def test_a_plain_marker_opens_the_closest_sentence_or_just_the_title():
    html = str(_build("它的毛利率只有 11%[1]，全球开店[3]。").lead)
    assert '<label class="q f" for="r1">它的毛利率只有 11%</label>' in html
    assert '<span class="say">开市客的毛利率只有 11%，运营费用率 9%。</span>' in html
    # 英文段落和中文正文比不出哪一句，只写文章标题。
    assert "<small>《Costco》 · Ben Thompson · 2026-07-01</small>" in html
    # 两个编号连着写，算一处；编的编号去掉，不画线。
    both = str(_build("两家都收会员费[1][2]。又说了一件事[99]。").lead)
    assert both.count("<label") == 1 and both.count("<small>") == 2 and "99" not in both
    assert _text(both).endswith("又说了一件事。")


def test_chinese_next_to_letters_and_digits_gets_a_space_but_quotes_stay_as_written():
    source = {**COSTCO, "text": "一年收46亿美元会员费，Costco几乎不靠商品赚钱。"}
    html = str(_build(
        "Costco一年卖2544亿美元，净利率2.9%左右，靠的是会员费[1「一年收46亿美元会员费」]。", citations=[source],
    ).lead)
    assert "Costco 一年卖 2544 亿美元，净利率 2.9% 左右" in html
    assert '<span class="say">一年收46亿美元会员费</span>' in html
    # 已经空了的不再多空；列表、旁边的短回答同一个样子。
    assert ask_layout.opening("Costco 一年卖2544 亿美元。") == "Costco 一年卖 2544 亿美元。"
    assert "一年卖 2544 亿美元" in str(ask_layout.beside("一年卖2544亿美元。", [], "a1-"))


def test_a_blank_typed_around_a_marker_does_not_open_a_gap():
    text = _text(re.sub(r'<span class="note.*?</span></span>', "", str(_build(
        "会员费是利润 [1]，商品不赚钱。[1] 顾客更愿意续费。[1] Costco 靠这个。",
        citations=[{**COSTCO, "url": ""}],
    ).lead)))
    assert text == "会员费是利润，商品不赚钱。顾客更愿意续费。 Costco 靠这个。"


def test_computed_numbers_open_the_sum():
    html = str(_build("一年要花满 650 美元才回本[算：65/0.1=650]。").lead)
    assert '<span class="say sum">65 ÷ 0.1 = 650</span>' in html and "算：" not in html
    # 两个标记之间多写的逗号：标记不占地方，留着就成了「5 倍，。」。
    html = str(_build("是年费的 5 倍[算：3300*0.1=330]，[算：330/65=5.08]。").lead)
    assert "，" not in html and "330 ÷ 65 = 5.08" in html


@pytest.mark.parametrize(("sentence", "line"), [
    ("翻台率上不去，就不赚钱[1]。", "翻台率上不去，就不赚钱"),
    ("海底捞的翻台率从五次掉到三次，现在回到四次[1]。", "现在回到四次"),
    ("收入 1,350 亿美元，占 9.5%[1]。", "收入 1,350 亿美元，占 9.5%"),
    ("会员费（一年 65 美元，涨过几次）几乎全是利润[1]。", "会员费（一年 65 美元，涨过几次）几乎全是利润"),
    ("- 山姆开了七十多家店[2]", "山姆开了七十多家店"),
])
def test_the_line_covers_a_phrase_that_reads_on_its_own(sentence, line):
    html = str(_build(sentence).as_dict()["lead"] or _build(sentence).as_dict()["intro"])
    assert re.search(r'<label[^>]*>(.*?)</label>', html)[1] == line


def test_old_five_part_answers_use_the_same_page():
    page = _build(
        "### 结论\n海底捞的护城河是效率[1]。\n\n### 事实\n- 【事实】毛利率只有 11%[1]。\n- 【观点·方伟】值得学[2]。\n\n"
        "### 分歧与变化\n- 【推断】没有直接的分歧。\n"
    )
    assert _text(page.lead).startswith("海底捞的护城河是效率")
    assert [section.title for section in page.sections] == ["事实", "分歧与变化"]
    whole = _text(page.sections[0].html) + _text(page.sections[1].html)
    assert "【" not in whole and "毛利率只有 11%" in whole and "没有直接的分歧。" in whole
    assert ask_layout.build("", []).empty and ask_layout.build(None, None).empty


@pytest.mark.parametrize("rows", ["| *--- | ---* |", "|", "| | |\n|---|---|", "| [1] | [2] |", "|---|---|\n| 甲 |"])
@pytest.mark.parametrize("form", [None, "explain", "compare", "change"])
def test_a_table_with_nothing_in_it_never_breaks_the_page(rows, form):
    assert ask_layout.opening(f"开头。\n\n{rows}") == "开头。"
    assert not _build(f"开头。\n\n{rows}\n\n## 账\n\n{rows}", form).empty


def test_older_answers_with_bold_lines_for_headings_get_sections_too():
    page = _build(
        "**结论**：海底捞的护城河是**效率**[1]。\n\n**1. 供应链：运营强**\n\n蜀海给它供货[1]。\n\n"
        "**差异化**\n- 押在服务上[2]。\n\n**租金**\n\n比同行低。"
    )
    assert _text(page.lead).startswith("海底捞的护城河是效率") and "<strong>效率</strong>" in str(page.lead)
    assert [section.title for section in page.toc] == ["1. 供应链：运营强", "差异化", "租金"]
    assert "蜀海给它供货" in _text(page.sections[0].html) and "<li>" in str(page.sections[1].html)
    # 只有一处加粗的、加粗的后面还有话的，是正文。
    assert not _build("靠会员费。\n\n**一句重话**\n\n后面照常讲。").sections
    assert not _build("**定价**：毛利低。\n\n**会员费**：几乎全是利润。").sections
    # 「结论：」后面第一个词加粗的，加粗留着。
    assert "<strong>开市客</strong>靠会员费" in str(_build("结论：**开市客**靠会员费赚钱。").lead)
    assert ask_layout.opening("**结论：** 它靠会员费赚钱。第二句。") == "它靠会员费赚钱。第二句。"


def test_compare_puts_the_table_up_front_with_folded_sources():
    page = _build(
        "两家开的是同一种店。\n| | 开市客 | 山姆 |\n|---|---|---|\n| 毛利率 | 11%[1「毛利率只有|11%」] | 20% |\n"
        "| 门店 | 近千家 | 七十多家[2] |\n\n## 美国\n\n正文。",
        "compare",
    )
    table = str(page.figure)
    assert table.count('<th scope="col">') == 3 and table.count('<th scope="row">') == 2
    assert table.count('class="note fold"') == 2 and 'class="duo"' in table and page.quotes == 0
    assert "<td>20%</td>" in table and "两家开的是同一种店。" in _text(page.lead)
    # 别的问法里的表格留在原来的位置。
    assert not _build("一段。\n\n| 甲 | 乙 |\n|---|---|\n| 1 | 2 |").figure


TURNS = (
    "他一直没买。\n\n| 时间 | 在想的事 | 当时的做法 | 当时的估值 |\n|---|---|---|---|\n"
    "| 2025 年 1 月到 6 月 | 看不懂需求 | 没买 | 从 100 倍跌到 50 倍 |\n"
    "| 2026 年 1 月到 3 月 | 想通了 | 建仓 | 13 倍 |\n\n"
    "## 2025 年 1 月到 6 月\n\n正文。\n\n## 现在的判断\n\n正文。"
)


@pytest.mark.parametrize(("head", "kind"), [
    ("| | 开市客 | 沃尔玛 |", "duo"),
    ("| 项目 | 2024 年二季度 | 2025 年一季度 |", "duo even"),
    ("| 公司 | 毛利率 | 费用率 | 净利率 |", "duo wide even"),
])
def test_only_a_two_way_comparison_stresses_its_first_column(head, kind):
    rows = f"{head}\n|{'---|' * (head.count('|') - 1)}\n|{'甲|' * (head.count('|') - 1)}"
    assert f'<table class="{kind}">' in str(_build(f"开头。\n\n## 账\n\n{rows}", "explain").sections[0].html)


def test_compare_keeps_the_order_of_the_title():
    table = "| | 山姆 | 开市客 |\n| --- | --- | --- |\n| 进中国 | 1996 年[2] | 2019 年 |"
    figure = _text(_build(f"两家都收年费。\n\n{table}\n\n## 门店\n\n山姆开了七十多家[2]。", "compare").figure)
    assert figure.index("开市客") < figure.index("山姆") and figure.index("2019") < figure.index("1996")


def test_change_draws_the_periods_by_length_with_the_multiples_as_bars():
    figure = str(_build(TURNS, "change").figure)
    first, second = (float(value) for value in re.search(r"columns:([\d.]+)fr ([\d.]+)fr", figure).groups())
    assert first / second == pytest.approx(2, rel=0.01)
    heights = [int(value) for value in re.findall(r"height:(\d+)px", figure)]
    assert heights == [124, 62, 16] and "<b>100 倍</b>" in figure and 'class="turn now"' in figure
    assert "看不懂需求" in figure and "灰柱是当时的市盈率" in figure
    # 没有估值的不画柱子，也不提市盈率；时间认不出来的按一样长。
    hedged = str(_build(TURNS.replace("| 13 倍 |", "| 2322 亿元，不到18倍 |"), "change").figure)
    assert "<b>不到 18 倍</b>" in hedged and "<b>50 倍</b>" in hedged
    assert "市盈率" not in str(_build(re.sub(r"\d+ 倍", "0 倍", TURNS), "change").figure)
    flat = str(_build(re.sub(r"[^|]*\d+ 倍 ", " 没说 ", TURNS), "change").figure)
    assert 'class="turns flat"' in flat and "市盈率" not in flat and "没说" in flat
    # 三段里只有一段写了市值，孤零零的不写；一半以上写了的照写。
    rows = (
        "| 时间 | 在想的事 | 做法 | 估值 |\n|---|---|---|---|\n| 2014 年 | 甲 | 看多 | 3300 亿美元 |\n"
        "| 2016 年 | 乙 | 看多 | {} |\n| 2018 年 | 丙 | 看多 | |"
    )
    lone, most = (str(_build("开头。\n\n" + rows.format(worth), "change").figure) for worth in ("", "5000 亿美元"))
    assert "3300" not in lone and "3300 亿美元" in most
    loose = str(_build(TURNS.replace("| 2026 年 1 月到 3 月 |", "| 后来 |"), "change").figure)
    assert re.search(r"columns:50fr 50fr", loose)
    # 只有一段时期就不成图，照表格摆。
    one = _build("开头。\n\n| 时间 | 在想的事 | 做法 |\n|---|---|---|\n| 2025 年 | 看不懂 | 没买 |", "change")
    assert "duo" in str(one.figure) and "turns" not in str(one.figure)


def test_each_period_is_named_beside_its_dates_and_the_figure_leads_there():
    table = (
        "| 时间 | 在想的事 | 做法 | 估值 |\n|---|---|---|---|\n"
        "| 2025 年 1 月到 2025 年 6 月 | 看不懂需求 | 没买 | 100 倍 |\n"
        "| 2025 年 8 月到 2026 年 2 月 | 底线在哪 | 买进 | 13 倍 |\n| 2026 年 3 月以后 | 需求能否持久 | 不动 | |"
    )
    told = "## 2025 年 1 月到 2025 年 6 月\n一。\n\n## 2025 年 8 月到 2026 年 2 月\n二。\n\n## 现在的判断\n三。"
    page = _build(f"开头。\n\n{table}\n\n{told}\n\n## 接着问\n- 还能买吗", "change")
    assert [(section.title, section.about) for section in page.sections] == [
        ("2025 年 1 月到 6 月", "看不懂需求"), ("2025 年 8 月到 2026 年 2 月", "底线在哪"),
        ("现在的判断", "需求能否持久"),
    ]
    assert [item["title"] for item in page.as_dict()["toc"]] == ["看不懂需求", "底线在哪", "现在的判断"]
    figure = str(page.figure)
    assert '<b><a href="#s2">底线在哪</a></b>' in figure and "<span>2025 年 1 月到 6 月</span>" in figure
    # 几段时期和几节对不上的（写到一半的也是），不猜哪段讲的是哪节。
    page = _build(f"开头。\n\n{table}\n\n{told.rpartition('## ')[0]}", "change")
    assert "#s1" not in str(page.figure) and {section.about for section in page.sections} == {""}


def test_debate_faces_the_authors_and_puts_their_words_under_the_text():
    page = _build(
        "两位都算过账。\n\n## 云业务\n\n先说清楚差在哪。\n\n### 方伟\n没有云收入[1「会员费一年收 46 亿美元」]。\n\n"
        "### Ben Thompson\n广告就能付得起[3]。\n\n---\n\n两边差在回报。\n\n## 只有一位说的\n\n### 方伟\n一段。",
        "debate",
    )
    faced, single = page.sections
    assert [voice["name"] for voice in faced.voices] == ["方伟", "Ben Thompson"]
    assert _text(faced.html) == "先说清楚差在哪。" and _text(faced.after) == "两边差在回报。"
    said = str(faced.voices[0]["html"])
    assert '<a class="src" href="/articles/7?chunk=0">' in said and "note" not in said
    assert page.quotes == 1 and page.marks == 1
    assert single.voices == [] and "方伟" in _text(single.html)
    assert [part["faced"] for part in page.as_dict()["parts"]] == [True, False]


def test_critique_marks_the_readers_own_sentence():
    page = _build(
        "站得住：服务别人学不会\n站不住：这就是护城河｜护城河是翻台率\n\n前半句对，后半句错。\n\n"
        "## 服务\n\n正文[1]。\n\n## 改过的说法\n\n海底捞的护城河是翻台率[1「毛利率只有 11%」]。",
        "critique",
    )
    assert page.claim == [
        {"text": "服务别人学不会", "ok": True, "note": ""},
        {"text": "这就是护城河", "ok": False, "note": "护城河是翻台率"},
    ]
    assert _text(page.lead) == "前半句对，后半句错。"
    assert [section.fixed for section in page.sections] == [False, True]
    # 改过的说法排大字，旁边不摆原话。
    assert page.quotes == 1 and 'class="src"' in str(page.sections[1].html)
    # 别的问法里写成这样的照普通段落排。
    assert _build("站得住：服务别人学不会", "explain").claim == []


def test_a_half_written_answer_hides_the_unfinished_marker():
    for tail in ("[1", "[1「会员费一年", "[算：65/0."):
        page = _build(f"它靠会员费赚钱{tail}")
        assert _text(page.lead) == "它靠会员费赚钱", tail
    half = _build("开头。\n\n| | 开市客 |\n|---|---|\n| 毛利", "compare")
    assert "开市客" in str(half.figure)


def test_what_the_model_writes_cannot_become_markup():
    nasty = {**COSTCO, "author": "<b>方伟</b>", "title": "<i>", "url": "/articles/7?chunk=0&x=\"1"}
    page = _build(
        "开头<script>alert(1)</script>[1「<img src=x onerror=alert(1)>」]\ue0001\ue002。\n\n"
        "## <b>标题</b>\n\n正文。\n\n| <u>甲</u> | 乙 |\n|---|---|\n| [1「<em>」] | x |",
        citations=(nasty,),
    )
    html = str(page.lead) + str(page.sections[0].html)
    for bad in ("<script", "<img", "<b>", "<u>", "<em>", "\ue000", '&x="'):
        assert bad not in html, bad
    assert "&lt;img src=x onerror=alert(1)&gt;" in html
    # 小标题是普通文字，出页面时由模板转义。
    assert page.sections[0].title == "<b>标题</b>" and type(page.sections[0].title) is str


def test_heading_underlines_what_was_filled_in():
    form = ask_forms.clean("explain", {"company": "Meta"})
    assert str(ask_layout.heading(form, "")) == '讲懂 <span class="fill short">Meta</span> 这门生意'
    long = ask_forms.clean("debate", {"topic": "即时零售大战里谁在亏钱谁在赚钱"})
    assert '<span class="fill">即时零售' in str(ask_layout.heading(long, ""))
    risky = ask_forms.clean("explain", {"company": "<b>"})
    assert "<b>" not in str(ask_layout.heading(risky, ""))
    assert str(ask_layout.heading(None, "a<b")) == "a&lt;b"


def test_opening_line_for_the_history():
    assert ask_layout.opening("## 结论\n【观点】它靠**会员费**赚钱[1「原话」][2]。\n\n第二段。") == "它靠会员费赚钱。"
    assert ask_layout.opening("站得住：甲\n站不住：乙｜丙\n\n前半句对。") == "前半句对。"
    assert ask_layout.opening("| 甲 | 乙 |\n|---|---|\n| 1 | 2 |") == ""
    assert ask_layout.opening("") == ask_layout.opening(None) == ""
    long = "第一句讲它怎么赚钱，讲得很长，一直讲到差不多四十个字的地方才停下来收住。" + "后面还有很多很多字，" * 20
    assert ask_layout.opening(long).endswith("收住。")
    assert ask_layout.opening("没有句号的一大段" * 30).endswith("……")
