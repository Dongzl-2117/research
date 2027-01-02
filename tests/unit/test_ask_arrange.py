"""把挑出来的原文排成一页：照编号取原文、收拾长短、从头看过以后照着改、开头几句拿选中的核对（ask_arrange）。"""

import json
from dataclasses import replace

import pytest

from researchlib import ask_arrange as arrange
from researchlib import ask_gather, readable

SHOP = (
    "周末降温了，大家注意保暖。\n"
    "我家楼下的青石洗衣开了两年，店里没有店员，客人自己扫码，洗一次付 9 元。"
    "我问过老板，一家店一年收 26 万元，房租、水电和机器花掉 18 万，剩下 8 万。"
    "所以隔壁多雇两个店员的干洗店，一年工资 14 万，同样的收入就从赚 8 万变成亏 6 万。\n"
    "下周写写我最近看的一本书，讲的是一个人怎么走完一条很长的山路。"
)
REPAIRS = (
    "这两年照着青石开店的人不少，每次还便宜一块钱。开店的老板多半只有三五家店，请不起修理工，机器坏了等厂家来修，"
    "一等一个星期。客人提着湿衣服白跑两趟，下次就去青石了。"
)


def _item(n, text, **more):
    return {"n": n, "article_id": n, "author": "王小明", "date": "2026-04-12", "title": f"第 {n} 篇", "heading": "",
            "text": text, "before": "", "after": "", **more}


def _pages(*items):
    return {item["n"]: arrange.paged(item) for item in items}


def _reply(*groups, lead=""):
    return {"groups": [{"title": title, "picks": picks} for title, picks in groups], "lead": lead}


def _pick(n, first, last=None, key=""):
    return {"n": n, "from": first, "to": last or first, "key": key}


def test_the_material_numbers_every_sentence_and_says_why_it_was_picked():
    item = _item(3, SHOP, before="前一段。", heading="洗衣店")
    text = arrange.material([item], _pages(item), {3: "一家店的账"})
    assert text.split("\n") == [
        "[3] 王小明 · 2026-04-12 · 《第 3 篇》 · 章节：洗衣店",
        "（挑它是因为：一家店的账）",
        "1｜前一段。",
        "2｜周末降温了，大家注意保暖。",
        "3｜我家楼下的青石洗衣开了两年，店里没有店员，客人自己扫码，洗一次付 9 元。",
        "4｜我问过老板，一家店一年收 26 万元，房租、水电和机器花掉 18 万，剩下 8 万。",
        "5｜所以隔壁多雇两个店员的干洗店，一年工资 14 万，同样的收入就从赚 8 万变成亏 6 万。",
        "6｜下周写写我最近看的一本书，讲的是一个人怎么走完一条很长的山路。",
    ]


def test_sentences_are_copied_from_the_source_and_the_key_is_its_own_words():
    pages = _pages(_item(3, SHOP), _item(5, REPAIRS))
    page = arrange.settle(_reply(
        ("一、省下两个店员的工资：", [_pick(3, 2, 4, "同样的收入，就从赚8万变成亏6万")]),
        ("开得密，才养得起修理工", [_pick("5", "1", "3", "这句话资料里没有，是模型自己写的")]),
        lead="一家店一年省下 14 万元工资[3]。别人的机器坏了要等一个星期[5]。",
    ), pages)
    first, second = page.cuts
    assert page.groups[0].title == "省下两个店员的工资"
    # 原来分段的照样分段，一字不改；画线的换成原文的字，资料里没有的不画。
    assert first.text == SHOP.split("\n")[1] and first.key == "同样的收入就从赚 8 万变成亏 6 万"
    assert second.text == REPAIRS and second.key == ""
    # 开头标的换成页面上的第几处。
    assert page.lead == "一家店一年省下 14 万元工资[1]。别人的机器坏了要等一个星期[2]。"


@pytest.mark.parametrize("pick", [
    {"n": 9, "from": 1, "to": 2}, {"n": 3, "from": 40, "to": 41}, {"from": 1}, {"n": None}, {"n": True, "from": 1}, "3",
])
def test_picks_that_point_nowhere_are_left_out(pick):
    pages = _pages(_item(3, SHOP))
    assert arrange.settle(_reply(("一组", [pick])), pages) == arrange.Arranged()
    # 整组都落空的不留小标题；别的组照旧。
    page = arrange.settle(_reply(("空的", [pick]), ("留着的", [_pick(3, 2, 3)]), lead="甲[9]。乙[3]。"), pages)
    assert [group.title for group in page.groups] == ["留着的"] and page.lead == "甲。乙[1]。"


def test_a_piece_starting_with_so_or_it_brings_the_sentence_before_it():
    """「所以……」单独摆出来看不懂在说谁：往前带到说清楚的那一句。"""
    page = arrange.settle(_reply(("工资", [_pick(3, 4)])), _pages(_item(3, SHOP)))
    assert page.cuts[0].text.startswith("我问过老板") and page.cuts[0].text.endswith("亏 6 万。")


def test_pieces_too_short_or_too_long_are_brought_into_reach():
    [short] = arrange.settle(_reply(("保暖", [_pick(3, 1)])), _pages(_item(3, SHOP))).cuts
    assert readable.measure(short.text) >= arrange.CUT_LEAST and short.text.startswith("周末降温了")
    # 太长的从两头去，留着画线的那半句。
    said = [f"{n}号店的老板说，他一天要洗两百件衣服，烘干要等四十分钟，客人坐在门口看手机。" for n in range(1, 11)]
    whole = _item(7, "".join(said) + "真正省钱的是不请店员。" + "".join(said))
    [cut] = arrange.settle(_reply(("省钱", [_pick(7, 1, 21, "真正省钱的是不请店员")])), _pages(whole)).cuts
    assert readable.measure(cut.text) <= arrange.CUT_MOST and "真正省钱的是不请店员。" in cut.text


def test_a_piece_never_stops_at_a_colon():
    """「他是这样做的：」要说的在后面：带上下一句。下面没有了、带不下的，这一句也不摆。"""
    ways = ("青石洗衣一家店一年收 26 万元，老板说他从来不请店员，机器坏了自己修。\n他把省钱的办法讲给我听：\n"
            "机器一次买十台，厂家便宜两成；水电走晚上的价钱。\n下周写写我最近看的一本书。")
    [cut] = arrange.settle(_reply(("省钱的办法", [_pick(3, 1, 2)])), _pages(_item(3, ways))).cuts
    assert cut.text.endswith("水电走晚上的价钱。")
    [cut] = arrange.settle(_reply(("省钱的办法", [_pick(3, 1, 2)])), _pages(_item(3, ways.split("\n机器")[0]))).cuts
    assert cut.text.endswith("机器坏了自己修。")
    long = ways.replace("机器一次买十台", "机器一次买十台" * 60)
    [cut] = arrange.settle(_reply(("省钱的办法", [_pick(3, 1, 2)])), _pages(_item(3, long))).cuts
    assert cut.text.endswith("机器坏了自己修。")


def test_a_piece_is_not_led_back_into_the_title_of_another_article():
    """「但这个季度」前面是括号里贴的别的文章的标题：从「但」摆起，不带那半个括号。"""
    text = ("不知道还有没有人在看隔壁的白云洗衣（参考：\n白云洗衣涨了一倍：靠补贴撑着，长不了\n）。\n"
            "但这个季度，青石洗衣一家店只剩下 2 万元，离去年的 8 万元还很远，三年里都未必回得去。\n"
            "隔壁也不会关店，它还要接着补贴。")
    [cut] = arrange.settle(_reply(("利润", [_pick(3, 3, 4)])), _pages(_item(3, text))).cuts
    assert cut.text.startswith("但这个季度，青石洗衣")


def test_a_piece_that_stops_short_of_its_own_key_is_stretched_to_reach_it():
    """画线的半句是从选中的几句里抄的，不在里面就是编号数错了。"""
    def cut(text, first, last, key):
        return arrange.settle(_reply(("省工资", [_pick(3, first, last, key)])), _pages(_item(3, text))).cuts[0]

    # 「到第几句」少数了一句：讲原因的那句一起摆上。
    key = "同样的收入就从赚 8 万变成亏 6 万"
    short = cut(SHOP, 2, 3, key)
    assert short.text == SHOP.split("\n")[1] and short.key == key
    # 差得远的从它那一句摆起，中间跑题的不带。
    walk = "".join(f"第{number}天他接着往山上走，路边开满了花，晚上住在一间木屋里。" for number in "一二三四五六七八")
    far = cut(f"{walk}\n{SHOP}", 1, 2, key)
    assert far.text.startswith("我问过老板") and far.key == key
    # 照抄得不对、短得哪里都有的，不拿来找。
    kept = SHOP.split("\n")[1].split("所以")[0]
    assert cut(SHOP, 2, 3, "省下两个店员的工资").text == cut(SHOP, 2, 3, "工资").text == kept


def test_someone_elses_words_keep_the_name_under_them():
    """文章里引的是李四的话，下面署着名：挑了引文，署名一起摆，不然读者当成文章作者自己说的。"""
    text = ("“洗衣店没有回头客就没有生意。客人记得住的只有一件事：上次来，机器是不是好的，衣服干没干透。”\n——李四\n"
            "周末青石洗衣又开了两家店，一家店一年收 26 万元，不请店员，所以剩得下 8 万。")
    [cut] = arrange.settle(_reply(("回头客", [_pick(3, 1, 1, "没有回头客就没有生意")])), _pages(_item(3, text))).cuts
    assert cut.text.endswith("衣服干没干透。”\n——李四")
    # 挑的是下面那一段，不带上面的署名。
    [cut] = arrange.settle(_reply(("省工资", [_pick(3, 3)])), _pages(_item(3, text))).cuts
    assert cut.text.startswith("周末青石洗衣") and "李四" not in cut.text


WAYS = (
    "青石洗衣靠三样把价钱压下来：1.店里不请店员，客人自己扫码付钱、自己把衣服搬进搬出，{0}"
    "意味着同样的收入别人亏钱它还能赚钱，隔壁的干洗店就是这样关掉的；"
    "2.机器一次买一百台，厂家便宜两成，坏了有自己的修理队，两小时就有人到店里来修，客人不会提着湿衣服白跑一趟；"
    "3.店开在房租便宜的小街上，客人都是走路来的，它从来不花钱做广告，{1}省下来的钱又拿去把洗一次的价钱压低一点。"
)
SPUN = "一家店一年省下两个人的工资，老板把这笔钱记在墙上给我看，"


def _way(text, first, last, key):
    """从写着 first 的那句取到写着 last 的那句，画线的是 key。"""
    page = _pages(_item(3, text))
    said = page[3]
    begin, end = (next(at for at in range(len(said.units)) if words in said.sentence(at)) for words in (first, last))
    [cut] = arrange.settle(_reply(("省钱的办法", [_pick(3, begin + 1, end + 1, key)])), page).cuts
    return cut.text


def test_a_piece_from_a_counted_list_starts_and_stops_at_whole_items():
    """作者数着「1、2、3」讲、中间一个句号都没有的长段：从半条开始、停在半条上都读不通。"""
    # 从第一条的半截开始，前面的又太长带不下：画线的在第二条，就从第二条的头上起。
    long = WAYS.format(SPUN * 16, "")
    assert _way(long, "意味着", "客人不会提着湿衣服", "厂家便宜两成").startswith("2.机器一次买一百台")
    # 前面带得下的，还是往前带。
    assert _way(WAYS.format("", ""), "意味着", "客人不会", "厂家便宜两成").startswith("青石洗衣靠三样")
    # 停在第三条的半截上：后面够得着就补完整，够不着就停在第二条的末尾。
    assert _way(WAYS.format("", ""), "2.机器", "3.店开在", "厂家便宜两成").endswith("压低一点。")
    cut = _way(WAYS.format("", SPUN * 16), "2.机器", "3.店开在", "厂家便宜两成")
    assert cut.startswith("2.机器") and cut.endswith("白跑一趟；")


def test_the_same_words_are_shown_once_but_two_quarters_are_two_things():
    """同一篇发在公众号和星球，或者自己又说了一遍，只留一处；句子差不多、数字不一样的是两件事。"""
    said = "这一季青石洗衣收入 3.1 亿元，比去年同一季多了 24%，多出来的一半是新开的店带来的，老店也涨了一点。"
    pages = _pages(
        _item(1, said), _item(2, said.replace("老店也涨了一点", "老店也涨了一些")),
        _item(3, said.replace("3.1", "3.4").replace("24%", "19%")),
    )
    page = arrange.settle(_reply(("两个季度", [_pick(1, 1), _pick(2, 1), _pick(3, 1), _pick(1, 1)])), pages)
    assert [cut.n for cut in page.cuts] == [1, 3]


def test_a_sentence_two_passages_share_is_read_once():
    # 一篇切成前后两段，中间重着一句，两组各选了一处。
    middle = "青石一个城市开上百家店，养一支修理队，两小时内就有人到，摊到每家店一年才 6000 元。"
    first = f"开店的老板多半只有三五家店，请不起修理工，机器坏了要等一个星期。\n{middle}"
    other = "同时它的机器都是一个型号，零件在仓库里常年备着，换起来只要十分钟，不用等厂家寄过来。"
    pages = _pages(_item(3, first), _item(4, f"{middle}\n{other}"))
    quick, stocked = _pick(3, 1, 2, "两小时内就有人到"), _pick(4, 1, 2, "换起来只要十分钟")
    # 重着的那句留在先读到的那处；画线的就是它，就从另一处去掉。
    for groups, shown in (([quick, stocked], [first, other]), ([stocked, quick], [other, first])):
        page = arrange.settle(_reply(*(("修得快", [pick]) for pick in groups)), pages)
        assert [cut.text for cut in page.cuts] == shown
    # 从头看的那一步叫它往前带一句，带回来的正是另一处摆着的：照样只摆一次。
    reply = json.dumps({"cuts": {"1": {"why": "从头开始", "from": 1, "to": 2}}})
    done, _log = arrange.corrected(page, reply, pages)
    assert [cut.text for cut in done.cuts] == [other, first]


def test_a_page_never_grows_into_a_long_list():
    said = "{0} 号店的老板换了机器，一年少修 {0} 次，省下 {1} 千元，都给了客人。"
    items = [_item(n, said.format(n, n * 7) + said.format(n + 50, n * 9)) for n in range(1, 40)]
    groups = [(f"第 {g} 组", [_pick(g * 5 + n, 1, 2) for n in range(1, 6)]) for g in range(7)]
    page = arrange.settle(_reply(*groups), _pages(*items))
    assert len(page.groups) <= arrange.GROUPS and len(page.cuts) == arrange.CUTS
    assert max(len(group.cuts) for group in page.groups) == arrange.EACH


def test_the_lead_points_to_the_piece_that_says_it_when_a_passage_is_used_twice():
    pages = _pages(_item(3, SHOP + REPAIRS))
    page = arrange.settle(_reply(
        ("工资", [_pick(3, 2, 3)]), ("修理", [_pick(3, 7, 8)]),
        lead="别人的机器坏了等厂家来修，一等一个星期[3][3]。一家店一年收 26 万元，剩下 8 万[3]。",
    ), pages)
    assert page.lead == "别人的机器坏了等厂家来修，一等一个星期[2]。一家店一年收 26 万元，剩下 8 万[1]。"


def test_pieces_of_one_passage_that_touch_are_shown_as_one():
    """「所以隔壁……」往前带了一句，和前面那处重了一句：摆成两处，读者要把同一句话读两遍。"""
    pages = _pages(_item(3, SHOP), _item(5, REPAIRS))
    page = arrange.settle(_reply(
        ("省下两个店员的工资", [_pick(3, 2, 3), _pick(5, 2, 3), _pick(3, 4, 4, "从赚 8 万变成亏 6 万")]),
        lead="一家店一年剩下 8 万[3]。隔壁多雇两个店员，就亏 6 万[3]。别人的机器坏了要等一个星期[5]。",
    ), pages)
    joined, other = page.cuts
    assert joined.text == SHOP.split("\n")[1] and joined.key == "从赚 8 万变成亏 6 万" and other.n == 5
    assert page.lead == "一家店一年剩下 8 万[1]。隔壁多雇两个店员，就亏 6 万[1]。别人的机器坏了要等一个星期[2]。"
    # 不在一组里的各讲各的，不并；隔着一句的也不并。
    apart = arrange.settle(_reply(("账", [_pick(3, 2)]), ("工资", [_pick(3, 4)])), pages)
    assert len(apart.cuts) == 2
    assert len(arrange.settle(_reply(("账", [_pick(3, 1, 2), _pick(3, 5)])), pages).cuts) == 2


def test_pieces_stretched_until_they_touch_are_joined_and_the_lead_follows():
    pages = _pages(_item(3, REPAIRS + CHEAPER), _item(5, SHOP))
    first = REPAIRS[: REPAIRS.index("开店的老板")]
    page = arrange.Arranged("照着开店的人不少，来洗的人多了一半[1][2]。一家店一年剩下 8 万[3]。", (
        arrange.Group("照着开的店", (arrange.Cut(3, first), arrange.Cut(3, CHEAPER))),
        arrange.Group("一家店的账", (arrange.Cut(5, SHOP.split("\n")[1]),)),
    ))
    reply = json.dumps({"cuts": {"2": {"why": "从头说起", "from": 2, "to": 4}}}, ensure_ascii=False)
    done, _log = arrange.corrected(page, reply, pages)
    assert [cut.n for cut in done.cuts] == [3, 5] and done.cuts[0].text == REPAIRS + CHEAPER
    assert done.lead == "照着开店的人不少，来洗的人多了一半[1]。一家店一年剩下 8 万[2]。"


@pytest.mark.parametrize("reply", ["", "先讲工资，再讲修理。", "[]", '{"groups": 3}', '{"lead": "甲"}'])
def test_a_reply_that_is_not_a_page_is_told_apart_from_an_empty_page(reply):
    assert arrange.parse(reply) is None
    assert arrange.parse('```json\n{"groups": [], "lead": ""}\n```') == {"groups": [], "lead": ""}


# —— 从头看一遍 ——


CHEAPER = "大学城那家店的老板把省下的工资退给了客人，洗一次从 9 元降到 7 元，来洗的人多了一半。"


def _two():
    items = {3: _item(3, SHOP), 4: _item(4, CHEAPER), 5: _item(5, REPAIRS)}
    pages = _pages(*items.values())
    page = arrange.settle(_reply(
        ("省下两个店员的工资", [_pick(3, 2, 3), _pick(4, 1)]), ("养得起修理工", [_pick(5, 2, 3, "请不起修理工")]),
        lead="一家店一年剩下 8 万[3]。别人的机器坏了要等一个星期[5]。",
    ), pages)
    return page, pages, items


def test_the_list_of_steps_is_kept_short_and_never_breaks_a_page():
    assert arrange.ticked({"steps": [" 钱从哪里来：会员费[3] ", 7, "什么会动摇它：没有", "长" * 300]}) == [
        "钱从哪里来：会员费[3]", "什么会动摇它：没有", "长" * arrange.STEP_CHARS,
    ]
    assert len(arrange.ticked({"steps": ["一步"] * 40})) == arrange.STEPS
    for steps in (None, "没有", {"1": "一步"}):
        assert arrange.ticked({"steps": steps}) == []
    assert arrange.ticked({}) == []


def test_the_proof_marks_what_the_reader_will_see():
    page, pages, items = _two()
    text = arrange.proof(page, items, pages)
    assert text.startswith("开头\n1｜一家店一年剩下 8 万[1]。\n2｜") and "小标题 2：养得起修理工" in text
    assert arrange.proof(replace(page, lead=""), items, pages).startswith("开头\n（没写）\n\n小标题 1")
    block = text.split("（3）")[1]
    assert block.split("\n")[0] == "王小明 · 2026-04-12 · 《第 5 篇》"
    assert "　1｜这两年照着青石开店的人不少，每次还便宜一块钱。" in block and "●2｜开店的老板多半只有三五家店" in block
    # 画线的是哪半句也给看；没有画线的不写这一行。
    assert block.endswith("\n画线：请不起修理工")
    bare = [replace(group, cuts=tuple(replace(cut, key="") for cut in group.cuts)) for group in page.groups]
    assert "画线" not in arrange.proof(replace(page, groups=tuple(bare)), items, pages)


def test_what_the_last_look_asks_for_is_done_with_the_sources_own_words():
    page, pages, _items = _two()
    assert len(page.cuts) == 3
    reply = json.dumps({
        "lead": "没有店员，一家店一年剩下 8 万[1]。别人的机器坏了要等一个星期[3]。",
        "titles": {"1": "省下两个店员的工资", "2": {"why": "没说快在哪里", "now": "修理队两小时就到"}},
        "cuts": {"3": {"from": 1, "to": 3}}, "drop": {"2": "和第 1 处讲的一样"},
    }, ensure_ascii=False)
    done, log = arrange.corrected(page, reply, pages)
    assert [group.title for group in done.groups] == ["省下两个店员的工资", "修理队两小时就到"]
    # 去掉一处以后，后面的编号往前挪，开头标的跟着变。
    assert [cut.n for cut in done.cuts] == [3, 5] and done.lead.endswith("要等一个星期[2]。")
    assert done.cuts[1].text == REPAIRS and done.cuts[1].key == "请不起修理工"
    assert set(log) == {"lead", "titles", "cuts", "drop"} and log["drop"][0]["why"] == "和第 1 处讲的一样"
    assert log["titles"] == [{"was": "养得起修理工", "now": "修理队两小时就到", "why": "没说快在哪里"}]


def test_titles_written_one_group_off_are_all_left_alone():
    """#160：第 2 到第 5 组的小标题各写成了前一组的。有一个明显说的是别的一组的事，这一次改的小标题都不要。"""
    items = {3: _item(3, SHOP), 4: _item(4, CHEAPER), 5: _item(5, REPAIRS)}
    pages = _pages(*items.values())
    page = arrange.settle(_reply(
        ("不雇店员，一年多赚八万", [_pick(3, 2, 3)]), ("退了钱，客人多了一半", [_pick(4, 1)]),
        ("养得起修理工", [_pick(5, 2, 3)]), lead="一家店一年剩下 8 万[3]。",
    ), pages)

    def titles(told):
        reply = json.dumps({"titles": told, "drop": {"3": "和小标题无关"}}, ensure_ascii=False)
        done, log = arrange.corrected(page, reply, pages)
        return [group.title for group in done.groups], log

    first, second, _third = was = [group.title for group in page.groups]
    shifted = {"2": {"now": "多雇了两个店员的干洗店亏钱"}, "3": {"now": "省下的工资退给了客人"}}
    left, log = titles(shifted)
    assert left == [first, second] and "titles" not in log and len(log["astray"]) == 2
    # 说的是自己这一组的照改；两组都沾一点边的，不当成写错了位。
    left, log = titles({"2": {"why": "没说为什么", "now": "把省下的工资退给了客人"}})
    assert left == [first, "把省下的工资退给了客人"] and log["titles"][0]["was"] == second and len(was) == 3
    # #163：把自己原来那一个改准，顺带提到了别的一组的事，字面上和那一组更近，照改。
    mended = "退了钱，客人就多，房租、水电和机器还是 18 万"
    left, log = titles({"2": {"why": "没说钱从哪来", "now": mended}})
    assert left == [first, mended] and "astray" not in log


def test_the_last_look_changes_only_the_sentences_it_says_are_wrong():
    page, pages, _items = _two()
    first, second = "一家店一年剩下 8 万[1]。", "别人的机器坏了要等一个星期[3]。"
    assert page.lead == first + second

    def lead(told):
        done, log = arrange.corrected(page, json.dumps({"lead": told}, ensure_ascii=False), pages)
        return done.lead, log.get("lead", {}).get("why")

    assert lead({"2": {"why": "没说为什么等", "now": "只有三五家店的请不起修理工，要等一个星期[3]。"}}) == (
        first + "只有三五家店的请不起修理工，要等一个星期[3]。", ["没说为什么等"])
    # 编号写成（3）的也认：认不出来就当没标出处，核对那一步把这一句去掉。写着的数比页面上的处数大，就是别的意思。
    assert lead({"2": {"why": "", "now": "请不起修理工（3），要等 (12) 天（1）。"}})[0] == (
        first + "请不起修理工[3]，要等 (12) 天[1]。")
    # 空着的去掉，多出来的接在后面；一句不剩的、格式不对的不照做。
    assert lead({"1": {"why": "没有根据", "now": ""}}) == (second, ["没有根据"])
    more = "客人下次就去青石了[3]。"
    assert lead({"3": {"why": "少一步", "now": more}}) == (first + second + more, ["少一步"])
    assert lead({"1": {"now": ""}, "2": {"now": ""}}) == lead({"2": 3}) == lead(["2"]) == (page.lead, None)


def test_the_last_look_may_stretch_or_trim_a_cut_but_not_swap_it_for_another():
    shop = "第{}家店开在大学城，隔壁就是食堂，学生下课顺路把一个星期的衣服送过来。"
    text = "".join(shop.format(number) for number in "一二三四五六")
    pages = _pages(_item(3, text))
    page = arrange.settle(_reply(("开在大学城", [_pick(3, 2, 3)]), lead="学生顺路送衣服[3]。"), pages)

    def moved(first, last):
        cuts = {"1": {"why": "看不出在说哪家店", "from": first, "to": last}}
        done, log = arrange.corrected(page, json.dumps({"cuts": cuts}, ensure_ascii=False), pages)
        return done.cuts[0].text, log

    was = page.cuts[0].text
    longer, log = moved(1, 3)
    assert longer.startswith("第一家") and longer.endswith(was) and log["cuts"][0]["why"] == "看不出在说哪家店"
    assert moved(3, 4)[0].startswith("第三家")
    # 选上它的那几句一句都没留下，等于换了一处：不照做。
    assert moved(5, 6) == (was, {})


def test_the_last_look_may_mark_another_half_sentence_of_the_same_piece():
    page, pages, _items = _two()
    was = page.cuts[2]

    def marked(**told):
        cuts = {"3": {"why": "画的和小标题说的是两件事", **told}}
        done, log = arrange.corrected(page, json.dumps({"cuts": cuts}, ensure_ascii=False), pages)
        return done.cuts[2], log

    # 只换画线，起止不动；抄错了标点的换成原文的字。
    now, log = marked(key="客人提着湿衣服，白跑两趟")
    assert now.text == was.text and now.key == "客人提着湿衣服白跑两趟"
    assert log == {"keys": [{"n": 5, "was": was.key, "now": now.key, "why": "画的和小标题说的是两件事"}]}
    # 原文里没有的、不在选中的几句里的，照旧。
    assert marked(key="客人再也不来了") == marked(key="这两年照着青石开店的人不少") == (was, {})
    # 只说从哪一句开始的，停在哪里不动。
    longer, log = marked(**{"from": 1})
    assert longer.text == REPAIRS and longer.key == was.key and set(log) == {"cuts"}
    # 从头看的时候去掉了画线的那一句，也没说改画哪里：照它的，不把那一句带回来。
    page, pages, _items = _two()
    first = replace(page.cuts[0], key="店里没有店员")
    page = replace(page, groups=(replace(page.groups[0], cuts=(first, page.cuts[1])), page.groups[1]))
    told = {"cuts": {"1": {"why": "开头跑题", "from": 3, "to": 4}}}
    done, _log = arrange.corrected(page, json.dumps(told, ensure_ascii=False), pages)
    assert done.cuts[0].text.startswith("我问过老板") and done.cuts[0].key == ""


def test_a_last_look_that_changes_nothing_or_throws_everything_out_leaves_the_page_alone():
    page, pages, _items = _two()
    assert arrange.corrected(page, "{}", pages) == (page, {})
    assert arrange.corrected(page, "都挺好", pages) is None
    everything = json.dumps({"drop": {"1": "差", "2": "差", "3": "差"}, "titles": [], "cuts": {"1": "从头"}})
    assert arrange.corrected(page, everything, pages) == (page, {})


# —— 开头几句拿选中的原文核对 ——


def test_the_lead_is_checked_against_what_the_reader_sees_only():
    """前后文不算根据：读者在页面上看不到。"""
    item = _item(3, SHOP, before="去年开了 40 家店。")
    page = arrange.settle(_reply(("工资", [_pick(3, 3, 4)])), _pages(item))
    [seen] = arrange.evidence(page, {3: item}, _pages(item))
    assert seen["n"] == 1 and seen["text"] == page.cuts[0].text and seen["before"] == seen["after"] == ""


def test_a_piece_that_is_all_quoted_is_told_apart_from_his_own_words():
    """整处都在作者引来的那一行里，从中间摘起的也算；带着他自己写的一句的不算。"""
    item = _item(3, SHOP, quoted=[{"from": "文中引自 晨伞报", "starts": "我家楼下的青石洗衣开了两年"}])
    pages = _pages(item)
    for picked, borrowed in ((_pick(3, 3, 4), "文中引自 晨伞报"), (_pick(3, 4, 5), "")):
        page = arrange.settle(_reply(("工资", [picked])), pages)
        [seen] = arrange.evidence(page, {3: item}, pages)
        assert seen["borrowed"] == borrowed
        # 接口给出去的字里，署名后面也写着引自哪里。
        assert ("> 王小明 · 文中引自 晨伞报 · " in arrange.markdown(page, {3: item}, pages, "")) == bool(borrowed)
    rows = arrange.material([item], pages, {}).split("\n")
    assert [at for at, row in enumerate(rows) if "｜〔文中引自 晨伞报〕" in row] == [2, 3, 4]


def test_sentences_that_do_not_hold_are_dropped_and_missing_marks_are_filled_in():
    page, _pages_, _items = _two()
    lead = "一家店一年剩下 9 万[1]。开店的老板多半只有三五家店，请不起修理工。他们很有理想。"
    left = [{"sentence": "一家店一年剩下 9 万[1]。", "wrong": ["数字 9万 在标的出处里找不到"]},
            {"sentence": "他们很有理想。", "wrong": []}]
    # 对不上的整句去掉；漏标出处的补上最像的那一处；哪一处都不像的去掉。
    assert arrange.trusted(lead, left, page.cuts) == "开店的老板多半只有三五家店，请不起修理工[3]。"
    assert arrange.trusted("", [], page.cuts) == ""


# —— 公司自己的利润表 ——

BOOKS = (
    "〔第 6 页〕\n（截至6月30日止六个月，人民币千元）\n合并损益表\n收入：2026年 13,876,276；2025年 4,557,833\n"
    "销售成本：2026年 -4,127,102；2025年 -1,640,019\n毛利：2026年 9,749,174；2025年 2,917,814\n"
    "经销及销售开支：2026年 -3,196,337；2025年 -1,353,012"
)


def _books(n):
    return _item(n, BOOKS, books=True, official=True, author="公司财报", title=f"青石洗衣第 {n} 份业绩公告")


def test_a_companys_own_books_are_used_once_a_page():
    shop, one, two = _item(3, SHOP), _books(8), _books(9)
    reply = _reply(("工资", [_pick(3, 2, 3), _pick(8, 3, 5)]), ("利润", [_pick(9, 3, 5)]), lead="毛利 97 亿元[8]。")
    page = arrange.settle(reply, _pages(shop, one, two), once={8: "青石洗衣", 9: "青石洗衣"})
    assert [cut.n for cut in page.cuts] == [3, 8] and page.lead == "毛利 97 亿元[2]。"
    assert arrange.credit(one).endswith("》 · 公司自己的利润表") and arrange.credit(shop).endswith("》")
    # 放在一起比的两家，各摆一处。
    other = _books(9) | {"text": BOOKS.replace("76；", "11；").replace("02；", "35；")}
    page = arrange.settle(reply, _pages(shop, one, other), once={8: "青石洗衣", 9: "白鹭洗衣"})
    assert [cut.n for cut in page.cuts] == [3, 8, 9]


def test_a_table_reaches_the_profit_line():
    """列名在页面的表头只写一次。照抄下来的字数算长短，表停在费用那一行，减出来的利润在下一行，读者算不平。"""
    figures = {
        "Net sales〔净销售收入〕": ("$297,247", "$269,912", "$249,625"),
        "Membership fees〔会员费收入〕": ("5,907", "5,323", "4,828"),
        "Total revenue〔收入合计〕": ("303,154", "275,235", "254,453"),
        "OPERATING EXPENSES〔经营费用〕": (),
        "Merchandise costs〔销售成本〕": ("264,279", "239,886", "222,358"),
        "Selling, general and administrative〔销售、一般及行政费用〕": ("27,190", "24,966", "22,810"),
        "Operating income〔经营利润〕": ("11,685", "10,383", "9,285"),
    }
    years = ("2026年8月30日止52周", "2025年8月31日止52周", "2024年9月1日止52周")
    rows = [
        f"{name}：" + "；".join(f"{year} {value}" for year, value in zip(years, values, strict=False))
        for name, values in figures.items()
    ]
    table = _item(8, "\n".join(["〔第 37 页〕", "（百万美元）", *rows]), books=True, official=True)
    [cut] = arrange.settle(_reply(("账", [_pick(8, 2, 8)])), _pages(table), once={8: "青石洗衣"}).cuts
    assert cut.text.split("\n") == rows and len(cut.text) > arrange.CUT_MOST


def test_an_income_statement_is_shown_from_revenue_down_to_what_is_left():
    """只摆收入、不摆剩下多少，读者算不出钱从哪里来。别的表格照模型取的几行摆。"""
    other = BOOKS.replace("76；", "11；").replace("02；", "35；")
    pages = _pages(_books(8), _item(9, other, official=True))
    page = arrange.settle(_reply(("账", [_pick(8, 3)]), ("别的", [_pick(9, 3, 4)])), pages, once={8: "青石洗衣"})
    whole = BOOKS.split("\n")[3:6]
    assert [cut.text.split("\n") for cut in page.cuts] == [whole, other.split("\n")[3:5]]
    # 从头看的那一步把它改短了，照样摆到利润。
    fixed, _log = arrange.corrected(page, json.dumps({"cuts": {"1": {"from": 4, "to": 4}}}), pages, books={8})
    assert fixed.cuts[0].text.split("\n") == whole


def test_why_a_figure_changed_counts_as_words_to_read():
    """表格的一行算一样长，行末写着为什么变的，那句话要读，另算。三季报里写成句子的有多少，也算上它。"""
    plain, why = "存货：2026年 221；2025年 138", "变动原因 海外卖得多，备货跟着多了，新仓库也开始用了。"
    [page] = _pages(_item(1, f"{plain}\n{plain}；{why}")).values()
    assert page.size(0, 0) == arrange.ROW_CHARS
    assert page.size(1, len(page.units) - 1) == arrange.ROW_CHARS + readable.measure(why)
    assert ask_gather._told([{"body": f"{plain}\n{plain}；{why}\n新仓库开始用了。"}]) == len(why) + 8


@pytest.mark.parametrize(("text", "first", "row", "name"), [
    (BOOKS, 3, "收入：2026年 13,876,276；2025年 4,557,833", "（截至6月30日止六个月，人民币千元）"),
    ("〔第 26 页〕\nMembership fees were flat.\n〔单位：百万美元〕\n"
     "Membership fees〔会员费收入〕：2026年8月30日止52周 $5,907；2025年8月31日止52周 $5,323\n"
     "Total cardholders (000s)：2026年8月30日止52周 151,500；2025年8月31日止52周 145,900", 3,
     "Membership fees〔会员费收入〕：2026年8月30日止52周 $5,907；2025年8月31日止52周 $5,323", "〔单位：百万美元〕"),
], ids=["中文", "英文"])
def test_rows_picked_from_a_filing_come_with_their_period_and_unit(text, first, row, name):
    """只摘几行出来，读者、核对的程序、从头看的模型、接口都要知道是哪一期、什么单位。"""
    item = _item(8, text, official=True)
    pages = _pages(item)
    page = arrange.settle(_reply(("账", [_pick(8, first, first + 1)])), pages)
    [cut] = page.cuts
    assert cut.text.split("\n")[0] == row and name not in cut.text
    shown = arrange.laid(item, cut)
    assert shown.text.split("\n")[:2] == [name, row] and "〔第" not in shown.text
    [seen] = arrange.evidence(page, {8: item}, pages)
    assert seen["text"].split("\n")[1:3] == [name, row] and seen["text"].startswith("〔第 ")
    assert arrange.proof(page, {8: item}, pages).split("\n\n")[-1].split("\n")[0].endswith(name)
    assert f"> {name}\n>\n> {row}" in arrange.markdown(page, {8: item}, pages, "没有")
    # 表名自己也摘进来的，不写两遍。
    [whole] = arrange.settle(_reply(("账", [_pick(8, first - 1 if name[0] == "〔" else 1, first)])), pages).cuts
    assert arrange.name_row(item, pages[8], whole) == ""


def test_the_books_always_go_in_and_are_not_widened():
    items = [_item(n, f"第 {n} 条。" * 40) for n in range(1, 31)]
    items[3], items[28] = _books(4), _books(29)
    asked = []

    def widen(chosen, room):
        asked.append(([item["n"] for item in chosen], room))

    chosen, why = arrange.candidates(["[4] 利润表\n[2] 讲得最透\n[9] 也不错", None], items, 3000, widen=widen)
    assert [item["n"] for item in chosen] == [2, 4, 9, 29] and why == {2: "讲得最透", 9: "也不错"}
    assert asked[0][0] == [2, 9] and 0 < asked[0][1] < 3000
    # 没分批读过的（快答、资料少）全都给。
    chosen, why = arrange.candidates(None, items[:3], 9000, widen=widen)
    assert [item["n"] for item in chosen] == [1, 2, 3] and why == {}


def test_what_is_picked_stays_within_the_room():
    items = [_item(n, "字" * 400) for n in range(1, 60)]
    notes = ["\n".join(f"[{n}] 讲透了" for n in range(start, start + 6)) for start in (1, 21, 41)]
    given = []
    chosen, _why = arrange.candidates(notes, items, 6000, widen=lambda found, room: given.append(room))
    # 六成给挑出来的，剩下的给前后文；几批轮着来，摆出来还是按编号，也就是按时间。
    assert [item["n"] for item in chosen] == [1, 2, 21, 22, 41, 42] and given == [6000 - 6 * 520]


# —— 存、拿、交给接口 ——


def test_a_step_few_passages_cover_still_gets_in_when_room_is_short():
    items = [_item(n, f"第 {n} 条。" * 40) for n in range(1, 13)]
    earns = "\n".join(f"[{n}] 讲怎么赚钱" for n in range(1, 11))
    notes = [f"# 钱从哪里来\n{earns}\n# 管理层怎么做事\n[12] 能多赚的时候没有多赚"]
    # 放得下四条。
    chosen, why = arrange.candidates(notes, items, 2500, widen=lambda items, room: None)
    assert [item["n"] for item in chosen] == [1, 2, 3, 12]
    pages = _pages(*chosen)
    assert "（挑它是因为：讲「管理层怎么做事」：能多赚的时候没有多赚）" in arrange.material(chosen, pages, why)


def test_stored_pages_come_back_the_same_and_read_as_markdown():
    page, pages, items = _two()
    assert arrange.from_json(json.loads(json.dumps(arrange.as_json(page)))) == page
    assert arrange.from_json(None) is None and arrange.from_json({"groups": []}) == arrange.Arranged()
    text = arrange.markdown(page, items, pages, "没有")
    # 接口里标的是资料的编号，不是页面上的第几处。
    assert text.startswith("一家店一年剩下 8 万[3]。别人的机器坏了要等一个星期[5]。\n\n## 省下两个店员的工资\n\n> 我家")
    assert "> 王小明 · 2026-04-12 · 《第 5 篇》 [5]" in text
    assert arrange.markdown(arrange.Arranged(), items, pages, "没有") == "没有"


def test_an_english_piece_carries_its_chinese():
    page, pages, items = _two()
    last = len(page.cuts)
    both = arrange.with_chinese(page, {last: "机器坏了要等。\n修一次四百。"})
    assert [bool(cut.zh) for cut in both.cuts] == [at == last for at in range(1, last + 1)]
    saved = arrange.as_json(both)
    assert arrange.from_json(json.loads(json.dumps(saved))) == both
    assert sum("zh" in cut for group in saved["groups"] for cut in group["cuts"]) == 1
    # 跟在原文后面，标着是译文。
    assert "\n>\n> 译文：机器坏了要等。\n>\n> 修一次四百。\n>\n> 王小明" in arrange.markdown(both, items, pages, "没有")


def test_the_page_shows_the_piece_with_its_neighbours_tucked_away():
    item = _item(3, SHOP)
    [cut] = arrange.settle(_reply(("工资", [_pick(3, 2, 4, "一家店一年收 26 万元")])), _pages(item)).cuts
    shown = arrange.laid(item, cut)
    assert shown.key == "一家店一年收 26 万元" and shown.hidden > 30 and shown.text == cut.text
    # 资料后来重新切过、找不到这几句了，照样摆得出来。
    lost = arrange.laid({**item, "text": "改过了的一段，和原来的没有一句一样。"}, cut)
    assert lost.text == cut.text and lost.hidden == 0


def test_the_opening_sentences_about_a_piece_are_found_by_its_number():
    lead = "货按成本价卖[1]。经营利润约一半来自会员费[3][4]；对手学不会[7]。新店先亏[2]。"
    assert arrange.told(lead, 4) == "经营利润约一半来自会员费[3][4]；对手学不会[7]。"
    assert arrange.told(lead, 2) == "新店先亏[2]。" and arrange.told(lead, 5) == ""
    rows = "会员费收入：2026年 59；2025年 53\n经营利润：2026年 116；2025年 103"
    item, cut = _item(3, f"（百万元）\n{rows}") | {"official": True}, arrange.Cut(3, rows, "")
    looks = {line[0][0].split("：")[0]: line[0][1] for line in arrange.laid(item, cut, "赚的是会员费").lines}
    assert looks == {"（百万元）": "name", "会员费收入": "key", "经营利润": ""}
    assert not any(look == "key" for line in arrange.laid(item, cut).lines for _text, look in line)
