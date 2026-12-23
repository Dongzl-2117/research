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
    # 长一些的段，五件以上、出自三处以上才算：几句短话讲同一个人的一件事，是在讲故事。
    said = [f"{name}店开在车站旁边，头一年收回了装修的钱，客人比想的多" for name in "甲乙丙丁戊"]
    listed, story = (
        "".join(f"{text}[{n % sources}]。" for n, text in enumerate(said)) for sources in (5, 2)
    )
    found = reader.scattered(f"开头。\n\n{listed}\n\n{story}\n\n{listed.rpartition('戊')[0]}")
    assert [why for _text, why in found] == ["135 个字里 5 句话，出自 5 处资料", "108 个字里 4 句话，出自 4 处资料"]


def test_a_sentence_said_again_later_is_pointed_out():
    first = "8 月的中报收入同比增 23.8%，利润增 8.9%，海外降 11.1%[1]。"
    again = "2026 年中报收入同比增 23.8%，利润增 8.9%，海外降 11.1%，他说没有惊喜[2]。"
    # 同一个月的另一件事、同一位作者的另一个看法、只有几个字的、开头那段说过的，都不算重复。
    other = "2026 年 8 月，国内的门店多开了 40 家，新店半年里就把装修的钱收了回来[3]。"
    thompson = "Ben Thompson 在 2025 年 11 月还拿 Alphabet 作对照。Ben Thompson 更看重 Alphabet 的付费用户。"
    opening = "店里没有店员，客人洗一次付 9 元，一家店一年收 26 万元，能剩 8 万元。"
    body = f"{opening}\n\n## 账\n{opening}{first}店里没有人。\n\n{other}{thompson}店里没有人。\n\n## 现在\n{again}"
    assert reader.repeated(body + f"\n\n## 接着问\n- {first}") == [(
        "2026 年中报收入同比增 23.8%，利润增 8.9%，海外降 11.1%，他说没有惊喜。",
        "前面写过「8 月的中报收入同比增 23.8%，利润增 8.9%，海外降 11.1%。」",
    )]


def test_a_tax_that_only_makes_the_account_add_up_is_pointed_out():
    head = "| 每收 100 元 | 进货 | 工资和房租 | 税 | 剩下 |\n| --- | --- | --- | --- | --- |\n"
    # 毛利率、费用率、净利率取自三处约数，减出来的税占到四成。
    forced = f"{head}| 开市客 | 86[1] | 9[2] | 2[算：100-86-9-3=2] | 3.0[3] |"
    assert reader.taxed(forced) == [("开市客，86，9，2，3.0", "税 2 元，占扣税以前利润的 40%")]
    asked = reader.asks(f"开头。\n\n## 账\n{forced}", [])
    assert asked.startswith("「每收 100 元」那张表里，税是拿别的几格减出来的") and "占扣税以前利润的 40%\n" in asked
    # 占得合常理的，照资料写的，拿财报里两个数相除算的，亏钱的，没有税这一格的，别的表，都不算。
    fine = [
        "| 开市客 | 87[1] | 9[2] | 1[算：100-87-9-3=1] | 3[3] |", "| 沃尔玛 | 75[1] | 20[2] | 2.4[4] | 2.6[3] |",
        "| 泡泡玛特 | 28[1] | 26[1] | 16[算：59.4/371.2*100=16] | 30[1] |",
        "| 干洗店 | 27[1] | 91[1] | 5[算：100-27-91+23=5] | -23[1] |",
    ]
    assert reader.taxed("\n".join([head.strip(), *fine])) == []
    assert reader.taxed(forced.replace("| 税 |", "| 别的 |")) == []
    assert reader.taxed(forced.replace("每收 100 元", "公司")) == [] and reader.taxed("没有表。") == []


def test_one_line_paragraphs_are_joined_with_their_neighbours():
    long = "机器坏了要等厂家来修，客人提着湿衣服白跑两趟，下次就去别家了。" * 8
    first, second = "年费是 260 元，三年没有变过[1]。", "会员有 1000 万[2「会员过了一千万」]。"
    third = "一年收 26 亿元[算：260*0.1=26]。"
    table = "| 门店 | 年费 |\n| --- | --- |\n| 山姆 | 260 |"
    head, after = ["开头再短也单独成段。", first, "## 会员"], [table, first, "---", second, "### 王小明", long, long]
    ending = ["## 接着问", "- 年费还能涨多少\n- 山姆为什么先赚到钱"]
    # 挨着的才并，隔着小标题、表格、「---」的不并；并起来超过一段该有的长度也不并。标记跟着自己那句走。
    answer = "\n\n".join([*head, first, second, third, long, "只有一句。", *after, *ending])
    assert reader.joined(answer) == "\n\n".join(
        [*head, first + second + third, long + "只有一句。", *after, *ending]
    )
    assert reader.joined("只有一段。") == "只有一段。" and reader.joined("") == ""
    # 分点的几行、读者自己的原话不当成段落。
    listed = "开头。\n\n- 一件\n\n- 两件\n\n站得住：便宜。\n\n短。"
    assert reader.joined(listed) == listed


def test_the_editor_gets_what_the_reader_said_and_what_the_program_counted():
    listed = "柯克兰一年卖 900 亿美元[1]。它不打广告[2]。纸巾这类商品性能过剩[3]。"
    piled = "、".join(["1"] * 9) + "[1]。"
    twice = "坏了的机器从来不过夜，客人什么时候提着衣服去都洗得上[4]。"
    told = reader.asks(f"开头。\n\n{listed}\n\n{piled}\n\n{twice}\n\n{twice}", [("开头。", "接不上")])
    stuck, many, loose, again, rest = told.split("\n\n\n")
    assert stuck == "读者卡住的地方：\n\n- 「开头。」：接不上" and rest == ""
    assert many.startswith("数太多的几段，") and many.endswith("」：有 9 个数")
    assert loose.startswith("一句一件事的几段，") and loose.endswith("句话，出自 3 处资料")
    assert again.startswith("又讲一遍的几句，") and "」：前面写过「坏了的机器从来不过夜，" in again
    assert reader.asks("开头。\n\n都讲清楚了[1]。", []) == ""
