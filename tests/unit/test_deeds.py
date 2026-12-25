"""问一个人自己买了、卖了、拿着什么，有没有买哪家（deeds）：认不认得出是在问这个，一段话里挑的是不是他自己说买卖的那一句。"""

import time
from datetime import UTC, date, datetime

import pytest

from researchlib import deeds
from researchlib.deeds import THING, WHO, Asked, Trades

COMPANIES = {"茅台": 1, "腾讯": 2, "拼多多": 3, "美团": 4, "小米": 5}
NOTHING = (-1, "")


def _spans(text: str):
    return sorted(
        (at, at + len(name), company) for name, company in COMPANIES.items()
        for at in range(len(text)) if text.startswith(name, at))


def _asked(question: str) -> Asked | None:
    """把问题里的人名、公司名换成记号再认，和 retrieval._trades 一样。"""
    for name in ("王小明", "段永平"):
        question = question.replace(name, WHO)
    for name in COMPANIES:
        question = question.replace(name, THING)
    return deeds.asked(question)


def _told(text: str, kind: str = "buy", *, wants: str = "", title: str = "", names=(), about=()):
    """（答得有多正, 哪一句）：2 写着问的价和日子，1 正面答的，0 沾边的，-1 没有。"""
    return Trades(Asked(kind, wants), _spans, names, frozenset(COMPANIES[name] for name in about)).told(text, title)


@pytest.mark.parametrize("question, kind, wants", [
    ("王小明最近买了什么", "buy", ""), ("王小明都买过哪些公司", "buy", ""), ("王小明茅台买了吗", "buy", ""),
    ("王小明有没有买小米", "buy", ""), ("王小明加仓了吗", "buy", ""), ("段永平 加仓", "buy", ""),
    ("王小明投了哪些公司", "buy", ""), ("王小明最近卖了什么", "sell", ""), ("段永平有没有卖茅台", "sell", ""),
    ("王小明清仓了什么", "sell", ""), ("段永平的持仓", "hold", ""), ("段永平现在的持仓有哪些", "hold", ""),
    ("王小明腾讯仓位多少", "hold", ""), ("王小明重仓了哪些公司", "hold", ""), ("王小明手里还有腾讯吗", "hold", ""),
    # 还问了什么价、什么时候。
    ("王小明多少钱买的腾讯", "buy", "price"), ("王小明腾讯成本多少", "hold", "cost"),
    ("王小明什么时候买的茅台", "buy", "date"), ("段永平哪年卖的腾讯", "sell", "date"),
    # 问为什么没有的。
    ("王小明为什么不买小米", "buy", "not"), ("王小明为什么不投小米", "buy", "not"),
    ("段永平怎么没买腾讯", "buy", "not"),
    ("王小明不敢买小米的原因", "buy", "not"), ("段永平为什么一直没卖茅台", "sell", "not"),
])
def test_what_is_asked_about_his_trades(question, kind, wants):
    assert _asked(question) == Asked(kind, wants)


@pytest.mark.parametrize("question", [
    # 问道理的、买东西的、说别人的、没说是谁的，照常去找。
    "王小明为什么买茅台", "王小明怎么控制仓位", "王小明什么时候会卖出", "王小明买了什么书", "王小明买房了吗",
    "王小明说年轻人买什么", "王小明推荐买什么", "最近买了什么", "茅台什么时候提价", "王小明怎么看茅台",
    "王小明怎么投资",
    "为什么不买茅台", "王小明为什么不买银行股", "王小明为什么不看好小米", "茅台为什么不降价",
])
def test_other_questions_are_not_about_his_trades(question):
    assert _asked(question) is None


@pytest.mark.parametrize("text", [
    "天气转凉。我最近加仓了拼多多，还会接着看。", "我是在腾讯 360 块的时候买的。", "我还买了一手茅台，图个开心。",
    "我从去年 115 首次建仓拼多多，95 加仓。", "说起来，腾讯跌的时候我又买入了一些。", "我要加仓腾讯了。",
    "我是 Sell 腾讯的 Put 接过来的。",
])
def test_the_sentence_where_he_says_he_bought(text):
    rank, one = _told(text)
    assert rank == 1 and "我" in one and one in text


@pytest.mark.parametrize("text", [
    # 买的是东西，没买的，假设的，想买的。
    "我买了小米的音箱，挺好用。", "我买了瓶药水，两天就好。", "如果我买了茅台，就一直拿着。", "我一直很想买入茅台。",
    "跌到 500 我还是会加仓腾讯。", "我没有买茅台。", "小米我重仓不了。", "茅台排长队，我要买入他的股票，这很片面。",
    "我没有在 2018 年买入腾讯。", "我怎么敢拿一半的仓位买腾讯。", "理论上我用更少的钱就能买回腾讯。",
    # 说的是别人，说的是一贯怎么做。
    "我看他买了茅台。", "我认识的一位老板买了茅台。", "我记得段永平买了茅台。", "朋友说：“我加仓了腾讯，很高兴。”",
    "我的习惯是每跌一成就加仓一次。", "段永平：我买了茅台。", "我是写字的，另一位是买了茅台的投资人。",
    # 把一场谈话整个贴出来，「我」是说话的那个人。
    "段永平：\n我就买了茅台。\n主持人：好的。",
])
def test_what_he_did_not_do_himself_is_left_out(text):
    assert _told(text) == NOTHING


def test_a_named_person_is_found_by_name_and_in_his_own_words():
    his = {"names": ("段永平", "阿段")}
    assert _told("我看阿段加仓了茅台，自有他的道理。", **his) == (1, "我看阿段加仓了茅台，自有他的道理。")
    assert _told("段永平：我买了茅台，一直没动。\n网友：真好。", **his) == (1, "段永平：我买了茅台，一直没动。")
    assert _told("段永平：\n我就买了茅台。\n主持人：好的。", **his) == (1, "我就买了茅台。")
    assert _told("“我买了茅台，一直没动。” ——段永平", **his)[0] == 1
    # 作者自己买的、别人买的都不算他的。
    assert _told("我加仓了腾讯，阿段怎么想不知道。", **his) == NOTHING
    assert _told("阿段的朋友买了茅台。", **his) == NOTHING
    # 两个人一起做的，两个人都算。
    assert _told("巴菲特跟阿段都减持了腾讯。", "sell", names=("巴菲特",))[0] == 1
    assert _told("巴菲特跟阿段都减持了腾讯。", "sell", **his)[0] == 1


@pytest.mark.parametrize("text", [
    "老张学习阿段，加仓了茅台。", "老张听了阿段的建议，买了茅台。", "老张都信阿段，加仓了茅台。",
    "老张买入茅台的比例和阿段持有的一样。", "照阿段的说法，买了茅台就别动。", "阿段很有可能加仓茅台。",
    "阿段即将加仓茅台。",
    "阿段没有任何买入茅台的动作。",
])
def test_a_person_only_mentioned_did_not_trade(text):
    assert _told(text, names=("段永平", "阿段")) == NOTHING


def test_selling_options_or_swapping_is_not_selling_the_other_share():
    # 卖出看跌期权是想买；「卖了腾讯换茅台」卖的是腾讯。
    assert _told("我卖出了 5 手腾讯的看跌期权。", "sell") == NOTHING
    swapped = "我卖了腾讯，换成了茅台。"
    assert _told(swapped, "sell", about=["腾讯"])[0] == 1 and _told(swapped, "sell", about=["茅台"]) == NOTHING


def test_the_company_may_be_named_just_before():
    # 这一句没写是哪家，看上一句、标题；不算正面答的，排在写明白的后面。
    assert _told("腾讯跌了很多。\n我又加仓了一点。") == (0, "我又加仓了一点。")
    assert _told("我又加仓了一点。", title="腾讯三季报") == (0, "我又加仓了一点。")
    assert _told("我又加仓了一点。", title="秋天的札记") == NOTHING
    # 问买了什么、只说拿着什么的，也排在后面；问拿着什么，它就是正面答的。
    assert _told("腾讯是我的第一大仓位。") == (0, "腾讯是我的第一大仓位。")
    assert _told("腾讯是我的第一大仓位。", "hold") == (1, "腾讯是我的第一大仓位。")
    assert _told("我加仓了腾讯。", "sell") == NOTHING


def test_a_company_asked_about_is_the_one_traded():
    text = "你别揶揄我腾讯今年跌了多少，我拼多多持有成本已经 90 多了。"
    assert _told(text, "hold", about=["拼多多"])[0] == 1 and _told(text, "hold", about=["腾讯"]) == NOTHING
    # 接着往下列的都算，换了一句话说起的不算。
    listed = "我 95 加仓了拼多多，128 加仓了美团，你看，腾讯才涨了一点。"
    assert _told(listed, about=["拼多多"])[0] == _told(listed, about=["美团"])[0] == 1
    assert _told(listed, about=["腾讯"]) == NOTHING
    # 这一分句没写的，是前面离得最近的那家；这一句一家都没写的，是前面最近写到公司的那一句里的几家。
    assert _told("腾讯也涨得太快了，我 360 块买的时候没想到。", about=["腾讯"])[0] == 1
    assert _told("拼多多不贵。\n我又加仓了一点。", about=["腾讯"], title="腾讯三季报") == NOTHING
    before = "老张买茅台图的是稳。我看腾讯跟拼多多更便宜。\n我又加仓了一点。"
    assert _told(before, about=["腾讯"])[0] == _told(before, about=["拼多多"])[0] == 0
    assert _told(before, about=["茅台"]) == NOTHING
    # 说别人的，常常是上一句拿一家打比方，接着讲的是另一家：那一句要写着是哪家。
    his = {"names": ("阿段",), "title": "他是怎么加仓的"}
    assert _told("你算算茅台提价多赚了多少。\n阿段那一次重仓也开花结果了。", about=["茅台"], **his) == NOTHING
    assert _told("你算算茅台提价多赚了多少。\n阿段那一次重仓茅台也开花结果了。", about=["茅台"], **his)[0] == 0


@pytest.mark.parametrize("text, about", [
    ("我虽然看得懂小米，但我并不持有小米，价格不合适。", "小米"), ("我不会买 1.4 万亿的小米。", "小米"),
    ("腾讯我有，小米我也不会买，等等再说。", "小米"), ("我不敢重仓美团的原因很简单。", "美团"),
    ("我没投过腾讯跟美团。", "美团"), ("我怎么会买小米呢？", "小米"), ("腾讯跌到 300 我都没买，何况现在。", "腾讯"),
])
def test_saying_he_did_not_buy_it_answers_too(text, about):
    # 问的是哪一家，说没买的那一句就是答案；「方伟最近买了什么」没点公司，不列没买的。
    assert _told(text, about=[about]) == _told(text, wants="not", about=[about]) == (1, text)
    assert _told(text)[0] < 1
    assert _told(text, "sell", about=[about]) == NOTHING


@pytest.mark.parametrize("text", [
    "我不买小米音箱。", "小米太贵，我就不买了。", "如果小米跌不下来，我不买。", "我的原则是不懂不投，小米也一样。",
    "朋友说小米他不买。", "我没买腾讯，小米倒是在看。", "我看段永平没买小米。",
])
def test_what_is_not_a_refusal_of_that_company(text):
    assert _told(text, wants="not", about=["小米"]) == NOTHING


def test_asked_whether_he_still_holds_it_having_sold_answers():
    assert _told("我 7 月份卖了美团。", "hold", about=["美团"]) == (1, "我 7 月份卖了美团。")
    assert _told("我 7 月份卖了美团。", about=["美团"])[0] == 0
    assert _told("阿段 70 倍没卖茅台。", "sell", names=("阿段",), about=["茅台"])[0] == 1
    # 问为什么没买的，买了的那一句答不上。
    assert _told("我加仓了腾讯。", wants="not", about=["腾讯"]) == NOTHING


def test_the_price_or_the_day_asked_for_comes_first():
    price = {"about": ["腾讯"], "wants": "price"}
    assert _told("我加仓了腾讯。后来我 360 块又买了些腾讯。", **price) == (2, "后来我 360 块又买了些腾讯。")
    assert _told("我 2025 年加仓了腾讯 10%。", **price) == (0, "我 2025 年加仓了腾讯 10%。")
    cost = {"about": ["腾讯"], "wants": "cost"}
    assert _told("我 360 块买了些腾讯。我腾讯的持有成本是 350。", "hold", **cost) == (2, "我腾讯的持有成本是 350。")
    assert _told("我 360 块买了些腾讯。", "hold", **cost)[0] == 1
    day = {"about": ["腾讯"], "wants": "date"}
    assert _told("我加仓了腾讯。我是 2018 年买的腾讯。", **day) == (2, "我是 2018 年买的腾讯。")
    assert _told("腾讯我打算拿 10 年，我加仓了。", **day)[0] < 2


def test_lines_by_strangers_in_a_screenshot_are_dropped():
    text = "\n".join((
        "李四：阿段又买了茅台", "段永平：我买了茅台", "某某财经：段永平加仓茅台", "彼时的茅台 深陷泥潭：阿段买了茅台",
        "2、茅台 (600519)：阿段加仓了", "阿段买了茅台"))
    assert deeds.without_strangers(text) == text.partition("\n")[2]


def test_the_year_written_in_the_sentence_is_when_it_happened():
    told = datetime(2026, 5, 3, tzinfo=UTC)
    assert deeds.when("阿段 2011 年开始买苹果", told) == date(2011, 12, 31)
    assert deeds.when("我 2026 年加仓了腾讯", told) == deeds.when("我加仓了腾讯", told) == date(2026, 5, 3)
    assert deeds.when("我加仓了腾讯", None) == date.min


def test_odd_text_does_not_hang():
    began = time.perf_counter()
    for text in (
        "“" * 400 + "…" * 4000, "我" * 4000, "段永平" * 1500, "我" + "，腾讯" * 1500 + "加仓", "——" * 2000 + "段永平",
        "我没有" * 1300, "我不买" + "腾讯跟" * 1300, "我不买" + "很" * 4000 + "的腾讯",
    ):
        for names in ((), ("段永平", "阿段")):
            _told(text, names=names)
            _told(text, names=names, about=["腾讯"], wants="not")
    for question in (
        WHO + "最近" * 2000, WHO + THING * 2000, WHO + "买" + "了" * 4000 + "书", WHO + "为什么" * 1300 + "不买",
        WHO + "为什么不" + "敢" * 4000 + "买",
    ):
        deeds.asked(question)
    deeds.without_strangers("李四" * 2000 + "：" + "\n" * 2000)
    assert time.perf_counter() - began < 5
