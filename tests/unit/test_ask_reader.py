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
