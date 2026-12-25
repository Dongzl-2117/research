"""问一个人自己买了、卖了、拿着什么（deeds）：认不认得出是在问这个，一段话里挑的是不是他自己说买卖的那一句。"""

import time
from datetime import UTC, date, datetime

import pytest

from researchlib import deeds
from researchlib.deeds import THING, WHO, Trades

COMPANIES = {"茅台": 1, "腾讯": 2, "拼多多": 3, "美团": 4, "小米": 5}


def _spans(text: str):
    return sorted(
        (at, at + len(name), company) for name, company in COMPANIES.items()
        for at in range(len(text)) if text.startswith(name, at))


def _asked(question: str) -> str:
    """把问题里的人名、公司名换成记号再认，和 retrieval._trades 一样。"""
    for name in ("王小明", "段永平"):
        question = question.replace(name, WHO)
    for name in COMPANIES:
        question = question.replace(name, THING)
    return deeds.asked(question)


def _told(text: str, kind: str = "buy", *, title: str = "", names=(), about=(), priced: bool = False):
    return Trades(kind, _spans, names, frozenset(COMPANIES[name] for name in about), priced).told(text, title)


@pytest.mark.parametrize("question, kind", [
    ("王小明最近买了什么", "buy"), ("王小明都买过哪些公司", "buy"), ("王小明什么时候买的茅台", "buy"),
    ("王小明茅台买了吗", "buy"), ("王小明多少钱买的腾讯", "buy"), ("王小明加仓了吗", "buy"), ("段永平 加仓", "buy"),
    ("王小明投了哪些公司", "buy"), ("王小明最近卖了什么", "sell"), ("段永平有没有卖茅台", "sell"),
    ("王小明清仓了什么", "sell"), ("段永平的持仓", "hold"), ("段永平现在的持仓有哪些", "hold"),
    ("王小明腾讯仓位多少", "hold"), ("王小明重仓了哪些公司", "hold"), ("王小明手里还有腾讯吗", "hold"),
    ("王小明腾讯成本多少", "hold"),
    # 问道理的、买东西的、说别人的、没说是谁的，照常去找。
    ("王小明为什么买茅台", ""), ("王小明怎么控制仓位", ""), ("王小明什么时候会卖出", ""), ("王小明为什么不投小米", ""),
    ("王小明买了什么书", ""), ("王小明买房了吗", ""), ("王小明说年轻人买什么", ""), ("王小明推荐买什么", ""),
    ("最近买了什么", ""), ("茅台什么时候提价", ""), ("王小明怎么看茅台", ""), ("王小明怎么投资", ""),
])
def test_asking_what_someone_bought_is_told_from_asking_why(question, kind):
    assert _asked(question) == kind


def test_asking_for_the_price():
    assert deeds.priced("王小明多少钱买的腾讯") and deeds.priced("王小明腾讯成本多少")
    assert not deeds.priced("王小明什么时候买的腾讯")


@pytest.mark.parametrize("text", [
    "天气转凉。我最近加仓了拼多多，还会接着看。", "我是在腾讯 360 块的时候买的。", "我还买了一手茅台，图个开心。",
    "我从去年 115 首次建仓拼多多，95 加仓。", "说起来，腾讯跌的时候我又买入了一些。",
])
def test_the_sentence_where_he_says_he_bought(text):
    straight, one = _told(text)
    assert straight and "我" in one and one in text


@pytest.mark.parametrize("text", [
    # 买的是东西，没买的，假设的，想买的。
    "我买了小米的音箱，挺好用。", "我买了瓶药水，两天就好。", "如果我买了茅台，就一直拿着。", "我一直很想买入茅台。",
    "跌到 500 我还是会加仓腾讯。", "我没有买茅台。", "小米我重仓不了。",
    # 说的是别人，说的是一贯怎么做。
    "我看他买了茅台。", "我认识的一位老板买了茅台。", "我记得段永平买了茅台。", "朋友说：“我加仓了腾讯，很高兴。”",
    "我的习惯是每跌一成就加仓一次。", "段永平：我买了茅台。",
    # 把一场谈话整个贴出来，「我」是说话的那个人。
    "段永平：\n我就买了茅台。\n主持人：好的。",
])
def test_what_he_did_not_do_himself_is_left_out(text):
    assert _told(text) == (False, "")


def test_a_named_person_is_found_by_name_and_in_his_own_words():
    his = {"names": ("段永平", "阿段")}
    assert _told("我看阿段加仓了茅台，自有他的道理。", **his) == (True, "我看阿段加仓了茅台，自有他的道理。")
    assert _told("段永平：我买了茅台，一直没动。\n网友：真好。", **his) == (True, "段永平：我买了茅台，一直没动。")
    assert _told("段永平：\n我就买了茅台。\n主持人：好的。", **his) == (True, "我就买了茅台。")
    assert _told("“我买了茅台，一直没动。” ——段永平", **his)[0]
    # 作者自己买的、别人买的都不算他的。
    assert _told("我加仓了腾讯，阿段怎么想不知道。", **his) == (False, "")
    assert _told("阿段的朋友买了茅台。", **his) == (False, "")
    # 两个人一起做的，两个人都算。
    assert _told("巴菲特跟阿段都减持了腾讯。", "sell", names=("巴菲特",))[0]


def test_the_company_may_be_named_just_before():
    # 这一句没写是哪家，看上一句、标题；不算正面答的，排在写明白的后面。
    assert _told("腾讯跌了很多。\n我又加仓了一点。") == (False, "我又加仓了一点。")
    assert _told("我又加仓了一点。", title="腾讯三季报") == (False, "我又加仓了一点。")
    assert _told("我又加仓了一点。", title="秋天的札记") == (False, "")
    # 问买了什么、只说拿着什么的，也排在后面；问拿着什么，它就是正面答的。
    assert _told("腾讯是我的第一大仓位。") == (False, "腾讯是我的第一大仓位。")
    assert _told("腾讯是我的第一大仓位。", "hold") == (True, "腾讯是我的第一大仓位。")
    assert _told("我加仓了腾讯。", "sell") == (False, "")


def test_a_company_asked_about_is_the_one_traded():
    text = "你别揶揄我腾讯今年跌了多少，我拼多多持有成本已经 90 多了。"
    assert _told(text, "hold", about=["拼多多"])[0] and _told(text, "hold", about=["腾讯"]) == (False, "")
    # 接着往下列的都算，换了一句话说起的不算。
    listed = "我 95 加仓了拼多多，128 加仓了美团，你看，腾讯才涨了一点。"
    assert _told(listed, about=["拼多多"])[0] and _told(listed, about=["美团"])[0]
    assert _told(listed, about=["腾讯"]) == (False, "")
    # 这一分句没写的，是前面离得最近的那家。
    assert _told("腾讯也涨得太快了，我 360 块买的时候没想到。", about=["腾讯"])[0]
    assert _told("拼多多不贵。\n我又加仓了一点。", about=["腾讯"], title="腾讯三季报") == (False, "")


def test_a_price_asked_for_comes_first():
    asked = {"about": ["腾讯"], "priced": True}
    assert _told("我加仓了腾讯。后来我 360 块又买了些腾讯。", **asked) == (True, "后来我 360 块又买了些腾讯。")
    assert _told("我 2025 年加仓了腾讯 10%。", **asked) == (False, "我 2025 年加仓了腾讯 10%。")


def test_the_year_written_in_the_sentence_is_when_it_happened():
    told = datetime(2026, 5, 3, tzinfo=UTC)
    assert deeds.when("阿段 2011 年开始买苹果", told) == date(2011, 12, 31)
    assert deeds.when("我 2026 年加仓了腾讯", told) == deeds.when("我加仓了腾讯", told) == date(2026, 5, 3)
    assert deeds.when("我加仓了腾讯", None) == date.min


def test_odd_text_does_not_hang():
    began = time.perf_counter()
    for text in (
        "“" * 400 + "…" * 4000, "我" * 4000, "段永平" * 1500, "我" + "，腾讯" * 1500 + "加仓", "——" * 2000 + "段永平",
    ):
        for names in ((), ("段永平", "阿段")):
            _told(text, names=names)
    for question in (WHO + "最近" * 2000, WHO + THING * 2000, WHO + "买" + "了" * 4000 + "书"):
        deeds.asked(question)
    assert time.perf_counter() - began < 5
