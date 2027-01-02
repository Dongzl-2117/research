"""采访里这句话是谁说的：照正文里的标记认，认不准的留空。人和话都是编的。"""

from pathlib import Path

import pytest

from researchlib import company_brief, speakers
from researchlib.sources import Source, load_sources
from researchlib.textutil import markdown_to_text

THOMPSON = ("Ben Thompson", "Stratechery", "Thompson")
LATEPOST = ("晚点LatePost", "晚点")

INTERVIEW = """This is a daily update interview about shops.

### An Interview with Mary Nelson

**Mary Nelson, welcome back to the show, how have the shops been doing?**

**Mary Nelson:** They have been doing fine, thank you for asking me again.

**Then why does the big store win so often?**

**MN:** Fewer items mean larger orders, and larger orders mean lower prices.

That is also why nobody else can copy it in a year or two.

![](https://example.com/a.png)

And the members pay before they buy anything at all.

**That is the part I missed when I wrote about it last year.**

**MN:** Most people missed it.

**So what should the rival do about it now?**

**MN:** Start by dropping nine items out of ten.

#### The Rival

I still think the rival sells far too many items."""

CHAT = """王小明在这家店做了十年，下面是对话。

**先把品种砍掉**

晚点：为什么只卖四千种商品？

王小明：品种少，每一样的订单就大，进价就低。

会员费先收上来，买不买东西都有钱赚。

晚点：对手也这么做怎么办？

王小明：对手的总部不会同意少卖东西。

**会员费是利润**

晚点：今年会涨价吗？

王小明：今年不涨价，明年再看情况。"""


def _who(title: str, body: str, own=THOMPSON) -> dict[str, str]:
    return {text: who for who, text in speakers.turns(title, body, own)}


def _said(found: dict[str, str], start: str) -> str:
    return next(who for text, who in found.items() if start in text)


def test_initials_are_the_guest_and_bold_questions_are_the_author():
    found = _who("An Interview with Mary Nelson About Shops", INTERVIEW)
    assert _said(found, "Fewer items mean") == "Mary Nelson"
    # 没标名字的下一段、隔了一张图的一段，还是同一个人在答。
    assert _said(found, "That is also why") == _said(found, "And the members pay") == "Mary Nelson"
    assert _said(found, "They have been doing fine") == "Mary Nelson"
    # 提问、开场白和换了小标题以后没标名字的，算作者的。
    assert _said(found, "Then why does") == _said(found, "This is a daily") == _said(found, "I still think") == ""


def test_the_author_answering_someone_elses_questions_stays_the_author():
    body = "\n\n".join(
        f"**JW: Question number {n}, what do you make of the shops?**\n\nMy answer number {n} is that they win."
        for n in range(1, 5)
    )
    found = _who("Shops, An Interview with John Walker", body)
    assert _said(found, "Question number 2") == "John Walker"
    assert _said(found, "My answer number 2") == ""
    # 作者自己也标着开口的（BT），是空的。
    body = "\n\n".join(f"**JW:** Shops win on price {n}.\n\n**BT:** I would say on trust {n}." for n in range(1, 5))
    found = _who("An Interview with John Walker", body)
    assert _said(found, "Shops win on price 3") == "John Walker" and _said(found, "I would say on trust 3") == ""


def test_a_chinese_interview_follows_the_marked_questions():
    found = _who("对话王小明：少卖东西的生意", CHAT, LATEPOST)
    assert _said(found, "品种少，每一样的订单就大") == _said(found, "会员费先收上来") == "王小明"
    assert _said(found, "为什么只卖四千种") == _said(found, "下面是对话") == ""
    # 提问标着名字的时候，整段加粗的是小标题，常抄一句受访的人的话：不算谁说的。
    assert not any("先把品种砍掉" in text or "会员费是利润" in text for text in found)
    # 标题里没有他也认得出：提问标着「晚点：」。
    assert _said(_who("少卖东西的生意", CHAT, LATEPOST), "今年不涨价") == "王小明"


@pytest.mark.parametrize(
    ("title", "body", "own"),
    [
        # 列点的小标题也是几个字加冒号。
        ("Shops and Streams", "**Strength:** Many shops.\n\n**Google:** Few shops.\n\n" * 5, THOMPSON),
        ("一季度的几件事", "风险：店开得太快。\n\n结论：再看一个季度。\n\n" * 5, LATEPOST),
        # 贴了几句电话会上的话，标题里没有这个人，也没有提问。
        ("The Quarter", "Mary Nelson: We opened more shops.\n\n" * 5, THOMPSON),
        # 缩写换不出全名。
        ("The Quarter", "**MN:** We opened more shops.\n\n" * 5, THOMPSON),
        # 只出现一两次。
        ("An Interview with Mary Nelson", "**MN:** Once.\n\n**MN:** Twice.", THOMPSON),
        ("", "", THOMPSON),
    ],
)
def test_other_things_with_a_colon_are_not_people(title, body, own):
    assert speakers.turns(title, body, own) == []


def test_someone_who_speaks_once_or_twice_does_not_become_the_previous_speaker():
    body = "\n\n".join(f"**Question {n}, tell me more?**\n\n**MN:** Fewer items win, reason {n}." for n in range(4))
    late = """**Paul Walker:** I run the warehouse here.

**MN:** He really does run it well.

**PW:** Trucks leave full or they do not leave.

**XQ:** And I count the trucks every night.

I have counted them for years.

**MN:** She has."""
    found = _who("An Interview with Mary Nelson", f"{body}\n\n{late}")
    # 写过一次全名的，缩写只开口一次也认得出；换不出全名的留空，后面没标的一段也不算到前一个人头上。
    assert _said(found, "I run the warehouse") == _said(found, "Trucks leave full") == "Paul Walker"
    assert _said(found, "And I count") == _said(found, "I have counted") == ""
    assert _said(found, "He really does") == _said(found, "She has") == "Mary Nelson"

    late = """王小明：他的逻辑很直接。

更关键的问题是：钱从哪里来，会员费先收上来。

风险：对手跟着做。

赵六：我负责仓库，车装满了才走。

这是十年前定的规矩。

提问：仓库会搬吗？

不会搬，这里最便宜。"""
    found = _who("对话王小明：少卖东西的生意", f"{CHAT}\n\n{late}", LATEPOST)
    # 一句话加冒号、列点的小标题还是他在说；像人名的、观众的提问，到下一个标记为止都不算他说的。
    assert _said(found, "更关键的问题是") == _said(found, "对手跟着做") == "王小明"
    assert {_said(found, some) for some in ("我负责仓库", "这是十年前", "仓库会搬吗", "不会搬")} == {""}
    # 说得多了就认得出，标题里没有也一样。
    often = "\n\n".join(f"赵六：我负责仓库，这是第{n}条规矩。" for n in range(1, 4))
    assert _said(_who("对话王小明", f"{CHAT}\n\n{often}", LATEPOST), "第2条规矩") == "赵六"


def test_without_bold_questions_an_unmarked_paragraph_is_left_alone():
    """存下来的正文有的丢了加粗：没标名字的一段可能是提问，也可能接着在答，不猜。"""
    plain = INTERVIEW.replace("**", "")
    found = _who("An Interview with Mary Nelson About Shops", plain)
    assert _said(found, "Fewer items mean") == "Mary Nelson"
    assert _said(found, "That is also why") == _said(found, "Then why does") == ""


def test_a_web_export_is_split_the_way_the_article_page_shows_it():
    """2026 年的网页导出一个文本节点一行、整篇不空行：名字单独一行，后面才是他说的话。"""
    title = "An Interview with Mary Nelson"
    lines = [f"# {title}", "", "- source: member-rss", "", title, "Mary Nelson, welcome back to the show."]
    for n in range(1, 5):
        lines += ["MN:", f"Fewer items mean larger orders, reason {n}.", f"What would the rival say to reason {n}?"]
    body = "\n".join(lines)
    assert speakers.turns(title, body, THOMPSON) == []
    found = _who(title, speakers._as_read(body))
    assert _said(found, "larger orders, reason 3") == "Mary Nelson"
    assert _said(found, "say to reason 3") == _said(found, "welcome back") == ""


def test_the_name_is_written_the_way_the_title_writes_it():
    def name(title: str, first: str, short: str) -> set[str]:
        body = f"**{first}:** Hello there.\n\n" + "\n\n".join(
            f"**Question {n}, tell me more?**\n\n**{short}:** Answer {n} it is." for n in range(4))
        return {who for who, _text in speakers.turns(title, body, THOMPSON) if who}

    # 开口处打错了字、带着中间名的，都照标题。
    assert name("An Interview with Mary Nelson", "Marry Nelson", "MN") == {"Mary Nelson"}
    assert name("An Interview with Mary Nelson", "Mary C. Nelson", "MCN") == {"Mary Nelson"}
    # 名字本来就是两个大写字母的，缩写整个照抄。
    assert name("An Interview with AJ Walker", "AJ Walker", "AJW") == {"AJ Walker"}
    # 中文里几乎只叫中文名的几位。
    english, chinese = next(iter(speakers._IN_CHINESE.items()))
    initials = "".join(word[0] for word in english.split())
    assert name(f"An Interview with {english}", english, initials) == {chinese}


def test_a_quote_belongs_to_whoever_said_all_of_it():
    said = [("王小明", "品种少，每一样的订单就大，进价就低。"), ("王小明", "会员费先收上来。"),
            ("李四", "我们也会这么做，品种少一点。"), ("", "品种少就能赢吗？"), ("李四", "会员费先收上来。")]
    assert speakers.speaker_of("每一样的订单就大，进价就低", said) == "王小明"
    # 空格、标点不一样照样认得出；链接的地址不算字。
    assert speakers.speaker_of("每一样的订单 就大,进价就低", said) == "王小明"
    assert speakers.speaker_of("[每一样的订单](https://example.com/a)就大", said) == "王小明"
    # 几段连着抄的，要都是他说的。
    assert speakers.speaker_of("每一样的订单就大，进价就低\n我们也会这么做，品种少一点", said) == ""
    # 两个人都说过的、太短的、正文里没有的、作者自己说的，都是空的。
    for quote in ("会员费先收上来", "品种少", "这句话正文里没有写过", "品种少就能赢吗", "", None):
        assert speakers.speaker_of(quote, said) == ""


def test_the_model_is_told_who_is_being_interviewed():
    said = [("", "为什么？"), ("李四", "因为。"), ("王小明", "一。"), ("王小明", "二。"), ("", "谢谢。")]
    told = speakers.note(said, "晚点LatePost")
    assert "开口的有王小明、李四和晚点LatePost" in told and told.startswith("\n（")
    many = speakers.note([(f"王小明{n}", "话") for n in range(9)], "晚点LatePost")
    assert many.count("王小明") == speakers.NAMED
    # 不是采访的什么都不加，提示词和以前一字不差。
    assert speakers.note([], "晚点LatePost") == speakers.note([("", "我的看法")], "晚点LatePost") == ""


def test_every_paragraph_of_a_guest_carries_the_name():
    """存下来的正文没有加粗，提问的和接着往下答的长得一样：受访的人说的每一段都写上名字再交给模型。"""
    said = speakers.turns("An Interview with Mary Nelson", INTERVIEW, THOMPSON)
    plain = markdown_to_text(INTERVIEW)
    shown = speakers.marked(plain, said)
    assert [line for line in shown.split("\n") if line.startswith("〔")] == [
        "〔Mary Nelson〕MN: Fewer items mean larger orders, and larger orders mean lower prices.",
        "〔Mary Nelson〕That is also why nobody else can copy it in a year or two.",
        "〔Mary Nelson〕And the members pay before they buy anything at all.",
        "〔Mary Nelson〕MN: Most people missed it.",
        "〔Mary Nelson〕MN: Start by dropping nine items out of ten.",
    ]
    # 开头写着全名的不再写一遍；一段拆成几行的（正文里的链接）只写一次。
    assert "\nMary Nelson: They have been doing fine" in shown
    broken = plain.replace("orders, and larger", "orders,\nand larger")
    assert "\nand larger orders mean" in speakers.marked(broken, said)
    # 模型写回来的：自己的话里留下名字，原句里的去掉。
    assert speakers.unmarked("〔Mary Nelson〕认为品种要少", said) == "Mary Nelson认为品种要少"
    assert speakers.unmarked(shown, said, keep=False) == plain
    chat = speakers.turns("对话王小明", CHAT, LATEPOST)
    assert "\n〔王小明〕会员费先收上来" in speakers.marked(markdown_to_text(CHAT), chat)
    # 不是采访的一字不动。
    assert speakers.marked(plain, []) == speakers.unmarked(plain, []) == plain


def test_the_name_replaces_the_word_author():
    twice = speakers.in_name("作者认为品种少才能压价，作者还说会员费是利润。", "王小明")
    assert twice == "王小明认为品种少才能压价，王小明还说会员费是利润。"
    # 英文名字和旁边的汉字隔一个空格，挨着标点和开头结尾的不加。
    spaced = speakers.in_name("作者认为它会赢；在作者看来，这不难", "Mary Nelson")
    assert spaced == "Mary Nelson 认为它会赢；在 Mary Nelson 看来，这不难"
    assert speakers.in_name("", "王小明") == speakers.in_name(None, "王小明") == ""


def test_a_word_that_only_ends_in_author_keeps_its_letters():
    text = "作者说视频平台要让创作者赚到钱，创作者 55%、平台 45%；合作者、制作者、工作者都不是他"
    assert speakers.in_name(text, "Mary Nelson") == text.replace("作者说", "Mary Nelson 说", 1)
    assert speakers.in_name("结合作者的看法", "王小明") == "结合王小明的看法"


def test_a_guests_judgment_carries_his_name_and_the_author_who_interviewed_him():
    source = Source(id="latepost", name="晚点", author="晚点LatePost", enabled=True, kind="wechat_mp")
    row = {"source_id": "latepost", "judgment": "作者认为品种少才能压价", "speaker": ""}
    own = speakers.credit(row, source)
    assert own == {"author": "晚点LatePost", "via": "", "judgment": "晚点LatePost认为品种少才能压价", "column": ""}
    guest = speakers.credit({**row, "speaker": "王小明"}, source)
    assert guest == {"author": "王小明", "via": "晚点LatePost", "judgment": "王小明认为品种少才能压价", "column": ""}
    assert speakers.credit({**row, "source_id": "gone"}, None)["author"] == "gone"
    assert speakers.group(own) == "晚点LatePost" and speakers.group(guest) == speakers.GUESTS

    # 同篇其他判断：同一个人的不另写名字，换了人的写上；作者自己说的写作者。
    angles = [{"judgment": "作者说会员费是利润", "mechanism": "作者算过账"},
              {"judgment": "作者说对手学不会", "speaker": "李四"},
              {"judgment": "作者觉得难", "speaker": ""}]
    shown = speakers.credit_angles([dict(angle) for angle in angles], guest)
    assert [angle.get("said_by", "") for angle in shown] == ["", "李四", "晚点LatePost"]
    assert [angle["judgment"] for angle in shown] == ["王小明说会员费是利润", "李四说对手学不会", "晚点LatePost觉得难"]
    assert shown[0]["mechanism"] == "王小明算过账" and "mechanism" not in shown[1]
    shown = speakers.credit_angles([dict(angle) for angle in angles[:2]], own)
    assert [angle["judgment"] for angle in shown] == ["晚点LatePost说会员费是利润", "李四说对手学不会"]


@pytest.mark.parametrize("text", [
    "重仓王府酱油的作者也销声匿迹", "这篇论文的第一作者离职了", "试驾的 Evening作者印象深刻", "总结文章作者盲评两分",
    "原作者没有写日期", "作者们各有各的看法", "创作者的收入在涨"])
def test_an_author_who_is_somebody_else_keeps_the_word(text):
    assert speakers.in_name(text, "王小明") == text


def test_only_the_other_persons_side_judgments_are_marked():
    said = [("王小明", "品种少，每一样的订单就大。"), ("李四", "我们也会这么做，品种少一点。"),
            ("", "这门生意看着简单，其实很难。")]
    angles = [{"judgment": "一", "quote": "每一样的订单就大"}, {"judgment": "二", "quote": "我们也会这么做"},
              {"judgment": "三", "quote": "这门生意看着简单"}, {"judgment": "四", "quote": "", "speaker": "旧的"}]
    marked = speakers.name_angles(angles, said, "王小明")
    assert [angle.get("speaker") for angle in marked] == [None, "李四", "", None]
    # 不是采访的一条也不记。
    assert all("speaker" not in angle for angle in speakers.name_angles([dict(a) for a in angles], [], ""))


def test_guests_share_one_line_and_never_take_an_authors_card():
    def item(number: int, author: str, via: str = "") -> dict:
        return {"article_id": number, "author": author, "via": via, "stance": "positive", "judgment": f"第{number}条",
                "date": "2026-05-01", "published_at": None, "changed": False}

    items = [item(n, f"王小明{n}", "晚点LatePost") for n in range(1, 9)] + [item(n, "方伟") for n in range(11, 14)]
    briefs = company_brief.author_briefs(items, ["2026-05"])
    assert [row["name"] for row in briefs["main"]] == ["方伟"]
    assert [(row["name"], row["count"]) for row in briefs["minor"]] == [(speakers.GUESTS, 8)]
    # 只有受访的人说过的公司，照样有一张卡。
    briefs = company_brief.author_briefs(items[:8], ["2026-05"])
    assert [row["name"] for row in briefs["main"]] == [speakers.GUESTS]
    assert not briefs["charted"]

    page = company_brief.judgments(items, [], 1, author=speakers.GUESTS)
    assert page["total"] == 8
    pills = {pill["label"]: pill["count"] for pill in page["authors"]}
    assert pills == {"全部作者": 11, speakers.GUESTS: 8, "方伟": 3}


def test_only_two_sources_publish_interviews():
    found = {source.id for source in load_sources(Path("config/sources.yaml")) if source.interviews}
    assert found == {"stratechery", "latepost"}
