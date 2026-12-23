"""写完请没读过资料的读者读一遍：它看到什么，交回来的怎么收，怎么写给改稿的人（ask_reader）。"""

from researchlib import ask_reader as reader

ANSWER = (
    "开市客只留 3% 的净利[1「运营费用率 9%」]，对手的进货价就不止这 3%[2]。钱从会员费来[算：12-9=3]。\n\n"
    "## 账目\n| | 毛利率 |\n| --- | --- |\n| 开市客 | 12%[1] |\n\n数字来自[1][2]。甲说的是净利率。\n\n"
    "站得住：会员费便宜。\n\n## 接着问\n- 会员费还能涨多少"
)


def test_the_reader_sees_the_article_without_sources_or_suggested_questions():
    text, said = reader.numbered(ANSWER)
    assert text == (
        "<1> 开市客只留 3% 的净利，对手的进货价就不止这 3%。 <2> 钱从会员费来。\n\n"
        "## 账目\n<3> | | 毛利率 |\n| --- | --- |\n<4> | 开市客 | 12% |\n\n<5> 甲说的是净利率。\n\n"
        "站得住：会员费便宜。"
    )
    assert said[0] == "开市客只留 3% 的净利，对手的进货价就不止这 3%。" and len(said) == 5


def test_only_places_that_exist_are_kept_and_the_first_ones_matter_most():
    reply = (
        '好：\n{"2": "会员费算在\n哪里", "1": "进货价怎么和净利比", "9": "没有这一句", "3": "",'
        ' "x": "?", "4": {"改": "甲"}}'
    )
    assert reader.parse(reply, 5) == {2: "会员费算在 哪里", 1: "进货价怎么和净利比"}
    assert reader.parse("{}", 5) == {} and reader.parse("都读得懂", 5) is None
    many = "{" + ", ".join(f'"{n}": "{"长" * 300}"' for n in range(40, 0, -1)) + "}"
    kept = reader.parse(many, 40)
    assert list(kept) == list(range(40, 40 - reader.MOST, -1)) and set(map(len, kept.values())) == {reader.NOTE_CHARS}


def test_notes_name_the_sentence_by_how_it_starts():
    assert reader.notes([("短的一句。", "接不上"), ("长" * 80, "读不懂")]) == (
        f"- 「短的一句。」：接不上\n- 「{'长' * reader.LEAD_CHARS}……」：读不懂"
    )


def test_paragraphs_that_pile_up_numbers_are_pointed_out():
    piled = "2025 年 3 月，" + "，".join(f"第 {n} 家店收 {n}.5 万元" for n in range(1, 6)) + "[3]。"
    told = "2019 年到 2025 年，2026 年 1 月 5 日，2016-2018 三年里，A4 纸从 3 元涨到 4 元[12][算：3/4=0.75]。"
    table = "| 门店（家） | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 |"
    verdict = "站得住：1、2、3、4、5、6、7、8、9 月都在涨价。"
    found = reader.crowded(f"{verdict}\n{told}\n\n## 1 2 3 4 5 6 7 8 9\n{piled}\n\n{table}\n\n## 接着问\n- {piled}")
    # 日期、式子、出处编号、表格、读者的原话和「接着问」里的数都不算。
    assert [(text[:10], why) for text, why in found] == [("2025 年 3 月", "有 10 个数")]


def test_short_paragraphs_with_a_fact_per_sentence_are_pointed_out():
    listed = "柯克兰一年卖 900 亿美元[1]。它不打广告[2]。纸巾这类商品性能过剩[3]。"
    # 几句话讲同一件事、出自同一处的，两句话的，写够了字数的，数太多另算一种的，开头那段，都不算。
    same = "他去看了三家店[1]。对手便宜一块钱[1]。店里没有人[1]。"
    two = "对手的机器常坏[1]。坏了要等一个星期[2]。"
    full = f"{'机器坏了要等厂家来修' * 5}[1]。{'客人提着湿衣服白跑两趟' * 5}[2]。下次就去别家了[3]。"
    piled = "、".join(["1"] * 9) + "[1]。涨价[2]。续费[3]。"
    found = reader.scattered("\n\n".join([listed, same, "## 自有品牌", two, listed, full, piled]))
    assert [(text[:3], why) for text, why in found] == [("柯克兰", "32 个字里 3 句话，出自 3 处资料")]


def test_the_editor_gets_what_the_reader_said_and_what_the_program_counted():
    listed = "柯克兰一年卖 900 亿美元[1]。它不打广告[2]。纸巾这类商品性能过剩[3]。"
    piled = "、".join(["1"] * 9) + "[1]。"
    told = reader.asks(f"开头。\n\n{listed}\n\n{piled}", [("开头。", "接不上")])
    stuck, many, loose, rest = told.split("\n\n\n")
    assert stuck == "读者卡住的地方：\n\n- 「开头。」：接不上" and rest == ""
    assert many.startswith("数太多的几段，") and many.endswith("」：有 9 个数")
    assert loose.startswith("一句一件事的几段，") and loose.endswith("句话，出自 3 处资料")
    assert reader.asks("开头。\n\n都讲清楚了[1]。", []) == ""
