"""检索和问库里不碰数据库的部分：公司计数、挑选、同义词解析、进度。分批读资料在 test_ask_map_limits。"""

import json
import re
from dataclasses import replace
from datetime import date, datetime

import pytest

from researchlib import ask as ask_module
from researchlib.ask import parse_expansions
from researchlib.filings.that_time import Window
from researchlib.mentions import trie_regex
from researchlib.retrieval import (
    ASPECTS_KEY,
    BUDGETS,
    EXACT_STATS_BELOW,
    Budget,
    FocusMatcher,
    Passage,
    Query,
    _whitespace_pieces,
    cited_numbers,
    focus_share_factor,
    select,
    use_sampled_lexeme_df,
)
from researchlib.textutil import SHANGHAI

TENCENT = {"id": 1, "name_zh": "腾讯", "name_en": "Tencent", "ticker": "00700.HK", "aliases": ["腾讯控股"]}
APPLE = {"id": 2, "name_zh": "苹果", "name_en": "Apple", "ticker": "AAPL", "aliases": []}
META = {"id": 3, "name_zh": "Meta", "name_en": "Meta Platforms", "ticker": "META", "aliases": ["Facebook"]}


def _query(**overrides) -> Query:
    base = dict(
        raw="",
        terms=[],
        companies=[],
        authors=[],
        excludes=[],
        pairs=[],
        years=[],
        recent=False,
        overview=False,
        timeline=False,
        author_intent=False,
    )
    base.update(overrides)
    return Query(**base)


def _filler(article_id: int, ord_: int) -> str:
    """每篇每段各不相同、也不循环的正文（重复的段落会被当成同一段话不给第二次）。"""
    return f"第{article_id}篇第{ord_}段：" + "".join(
        chr(0x4E00 + (article_id * 7919 + ord_ * 104729 + index * 2654435761) % 20000) for index in range(90)
    )


def _passage(article_id: int, ord_: int, score: float, year: int, *, coverage: float = 1.0, body: str | None = None):
    return Passage(
        article_id=article_id,
        ord=ord_,
        heading="",
        body=body or _filler(article_id, ord_),
        title=f"第{article_id}篇",
        source_id="fangwei-mp",
        published_at=datetime(year, 6, 1, tzinfo=SHANGHAI),
        score=score,
        coverage=coverage,
    )


def test_focus_matcher_follows_alias_rules():
    matcher = FocusMatcher([TENCENT, APPLE, META])
    text = "腾讯控股和腾讯都提到了；Apple 涨价，apple 是水果；Metaverse 不是 Meta；facebook 改名。"
    counts = matcher.count(text)
    # 「腾讯控股」整体算一次，不再拆出一次「腾讯」。
    assert counts[1] == 2
    # Apple 区分大小写，小写 apple 不算。
    assert counts[2] == 1
    # Meta 按词边界，Metaverse 不算；Facebook 不分大小写。
    assert counts[3] == 2


def test_trie_regex_takes_longest_like_sorted_alternation():
    words = {"腾讯", "腾讯控股", "腾", "苹果公司", "苹果"}
    pattern = re.compile(trie_regex(words))
    assert pattern.findall("腾讯控股、腾讯、腾飞、苹果公司和苹果") == ["腾讯控股", "腾讯", "腾", "苹果公司", "苹果"]


def test_focus_matcher_ignores_case_for_long_english_names():
    matcher = FocusMatcher([TENCENT, META])
    assert matcher.count("TENCENT 和 tencent，FACEBOOK、Facebook。") == {1: 2, 3: 2}


def test_focus_share_factor_demotes_passages_about_other_companies():
    # 问的是 41（Costco），这段写了 3 次 Costco、4 次小米、2 次茅台、1 次苹果：主角是别家。
    counts = {41: 3, 7: 4, 49: 2, 25: 1}
    low = focus_share_factor(3, counts, [41])
    assert 0.4 < low < 1
    # 只写它、或者它占一半以上：不动。
    assert focus_share_factor(3, {41: 3}, [41]) == 1.0
    assert focus_share_factor(5, {41: 5, 7: 5}, [41]) == 1.0
    # 标题写着它的文章，只和标题写着的别家比。
    assert focus_share_factor(3, counts, [41], titled=[41]) == 1.0
    assert focus_share_factor(3, counts, [41], titled=[41, 7]) == pytest.approx(0.4 + 0.6 * (3 / 7) / 0.5)
    # 标题只拿它打比方，讲的是没登记的一家（诊所）：段里只数得出 Costco，讲的还是诊所。
    assert focus_share_factor(13, {41: 13}, [41], compared=True) == 0.4
    # 标题讲的是登记过的小米，这一段只写 Costco，就是在讲 Costco；两家都写的按占比。
    assert focus_share_factor(13, {41: 13}, [41], titled=[7], compared=True) == 1.0
    assert focus_share_factor(3, {41: 3, 7: 9}, [41], titled=[7], compared=True) == pytest.approx(0.7)
    # 问了两家时两家都算主角。
    assert focus_share_factor(7, {41: 3, 7: 4, 49: 2}, [41, 7]) == 1.0
    # 越边缘打得越狠，最低到下限。
    assert focus_share_factor(1, {41: 1, 7: 20}, [41]) < low


def test_whitespace_pieces_mark_or_groups():
    assert _whitespace_pieces("腾讯 or 阿里 游戏") == [("腾讯", False), ("阿里", True), ("游戏", False)]
    assert _whitespace_pieces("or 腾讯") == [("腾讯", False)]


def test_select_caps_each_article_and_drops_weak_tail():
    scores = [10, 9, 8, 3, 2]
    passages = [_passage(1, i, score, 2024) for i, score in enumerate(scores)] + [_passage(2, 0, 0.5, 2024)]
    picked = select(passages, _query(), BUDGETS["display"])
    assert [(p.article_id, p.ord) for p in picked] == [(1, 0), (1, 1)]


def test_select_gives_a_long_article_with_many_strong_passages_more_room():
    passages = [_passage(1, i, 10 - i * 0.5, 2024) for i in range(10)] + [_passage(2, 0, 9.5, 2024)]
    picked = select(passages, _query(), BUDGETS["display"])
    assert sum(1 for p in picked if p.article_id == 1) == 6
    assert any(p.article_id == 2 for p in picked)


def test_select_gives_the_same_paragraph_once():
    quoted = "腾讯的广告加载率还在提升，视频号是新的广告库存，商家的投放在往这里挪。"
    passages = [
        _passage(1, 0, 9.0, 2024, body=quoted),
        _passage(2, 0, 8.0, 2024, body=quoted + " "),
        _passage(3, 0, 7.0, 2024),
    ]
    picked = select(passages, _query(), BUDGETS["display"])
    assert [p.article_id for p in picked] == [1, 3]


def test_select_skips_a_paragraph_mostly_repeated_from_an_earlier_pick():
    """几篇里重复的同一段引文，后面跟着的链接字样不一样：只给一次。只重了一半的照常给。"""
    quote = (
        "互联网把分发成本降到零以后，谁掌握了用户的需求，谁就能反过来整合供给。聚合者先用更好的体验吸引用户，"
        "用户越多，供应商越愿意按聚合者的规矩来，体验又更好，于是赢家通吃。这和过去控制分发渠道的逻辑正好相反，"
        "以前是谁控制了稀缺的供给谁说了算，现在稀缺的是用户的注意力。"
    )
    other = "腾讯的广告加载率还在提升，视频号是新的广告库存，商家的投放在往这里挪，这一块的毛利率也比游戏高。" * 2
    passages = [
        _passage(1, 0, 9.0, 2024, body=quote + "见聚合理论原文链接"),
        _passage(2, 0, 8.0, 2024, body=quote + "聚合理论 聚合理论"),
        _passage(3, 0, 7.0, 2024, body=quote[: len(quote) // 2] + other),
        _passage(4, 0, 6.0, 2024),
    ]
    picked = select(passages, _query(), BUDGETS["display"])
    assert [p.article_id for p in picked] == [1, 3, 4]


def test_search_cards_do_not_show_the_same_paragraph_twice():
    """同一份资料抄进了几篇笔记：后面的卡片改摘这篇自己的段落；只有这段的卡片挪到这一档最后。"""
    from researchlib.retrieval import rank_articles

    shared = "同一份资料抄进了几篇笔记：开市客靠会员费赚钱，商品只加很少的价，周转快，供应商愿意给最低价。"
    own = "第二篇自己的分析：会员续费率很高，所以敢把毛利压得很低，这是它和山姆不同的地方。"
    scored = [
        _passage(1, 0, 9.0, 2024, body=shared),
        _passage(2, 0, 8.5, 2024, body=shared),
        _passage(2, 1, 1.0, 2024, body=own),
        _passage(3, 0, 8.0, 2024, body=shared),
        _passage(4, 0, 5.0, 2024, body="第四篇只谈山姆：山姆的会员费更高，选品更偏中产家庭，开店也更慢。"),
    ]
    hits = rank_articles(scored, _query(), [])
    assert [hit.article_id for hit in hits] == [1, 2, 4, 3]
    assert [[p.ord for p in hit.passages] for hit in hits] == [[0], [1], [0], [0]]


def test_search_cards_keep_unused_paragraphs_as_spares():
    """卡片摘两段；这篇没摘的、前面的卡片也没摘过的段落留作备选，页面上摘录重复时换用。"""
    from researchlib.retrieval import rank_articles

    shared = "同一份资料抄进了几篇笔记：开市客靠会员费赚钱，商品只加很少的价，周转快，供应商愿意给最低价。"
    scored = [
        _passage(1, 0, 20.0, 2024, body=shared),
        _passage(2, 0, 8.5, 2024, body=shared),
        *(_passage(2, ord_, 5.0 - ord_, 2024) for ord_ in range(1, 5)),
    ]
    hits = rank_articles(scored, _query(), [])
    assert [hit.article_id for hit in hits] == [1, 2]
    second = hits[1]
    assert [p.ord for p in second.passages] == [1, 2]
    assert [p.ord for p in second.spare] == [3, 4]


# 相邻两块重叠的那几句：命中落在这里时，两块截出来的摘录一字不差。
OVERLAP = (
    "即便开发者真把价格定得过高，这本身也是转嫁损害的例子，所以消费者没有诉讼资格。原告的说法只在应用稀缺、"
    "开发者拥有定价权的世界里才成立，那样消费者才会被迫承担苹果附加费用的全部；现实是应用已经便宜得不能再便宜，"
    "直接受到伤害的是开发者，有资格起诉的也该是开发者。"
)


def test_card_snippets_replace_a_line_already_shown_on_the_page():
    """按页面上显示出来的字比：同一张卡片的两段、前后两张卡片，摘录一字不差的换这篇下一段备选。"""
    from researchlib.retrieval import ArticleHit
    from researchlib.web.search_pages import _card_snippets

    def card(article_id, passages, spare=()):
        return ArticleHit(article_id, "标题", "stratechery", None, 1.0, True, list(passages), spare=list(spare))

    def texts(snippets):
        return [re.sub(r"<[^>]+>", "", str(s)) for s in snippets]

    head = _passage(1, 0, 9.0, 2024, body="前面一块自己的话，讲诉讼的来龙去脉和最高法院的多数意见。" + OVERLAP)
    tail = _passage(1, 1, 8.0, 2024, body=OVERLAP + "后面一块自己的话，讲开发者还能怎么办、国会会不会立新法。")
    own = _passage(1, 2, 7.0, 2024, body="第三块：定价权要看过去十年的提价记录，提了价销量不掉才算真有。")
    shown: set[str] = set()
    snippets, best = _card_snippets(card(1, [head, tail], [own]), "苹果 定价权", ["定价权"], None, shown)
    first, second = texts(snippets)
    assert texts([_card_snippets(card(9, [tail]), "", ["定价权"], None, set())[0][0]]) == [first]
    assert "提价记录" in second
    assert best is head

    quoted = _passage(2, 0, 6.0, 2024, body="摘自去年的文章：" + OVERLAP)
    other = _passage(2, 1, 5.0, 2024, body="第二篇自己的话：应用商店的抽成和定价权是两回事，抽成高不等于开发者能涨价。")
    snippets, best = _card_snippets(card(2, [quoted], [other]), "苹果 定价权", ["定价权"], None, shown)
    assert len(snippets) == 1 and "抽成高不等于" in texts(snippets)[0]
    assert best is other

    only = _passage(3, 0, 4.0, 2024, body="第三篇照抄：" + OVERLAP)
    snippets, best = _card_snippets(card(3, [only]), "苹果 定价权", ["定价权"], None, shown)
    assert texts(snippets) == [first] and best is only


def test_select_drops_partial_matches_when_full_matches_are_plenty():
    full = [_passage(i, 0, 5.0, 2024) for i in range(1, 31)]
    partial = [_passage(100 + i, 0, 4.9, 2024, coverage=0.4) for i in range(10)]
    picked = select(full + partial, _query(), Budget(80, 100000, 2))
    assert len(picked) == 30
    assert all(p.coverage >= 0.5 for p in picked)


def test_select_spreads_years_for_timeline_questions():
    passages = [_passage(i, 0, 10.0 - i * 0.01, 2025) for i in range(1, 20)]
    passages += [_passage(100 + y, 0, 2.0, y) for y in range(2019, 2025)]
    picked = select(passages, _query(timeline=True), Budget(8, 100000, 2))
    years = {p.published_at.year for p in picked}
    assert years == {2019, 2020, 2021, 2022, 2023, 2024, 2025}


def test_select_keeps_recent_order_when_question_says_recent():
    passages = [_passage(i, 0, 10.0 - i * 0.01, 2025) for i in range(1, 20)]
    passages += [_passage(100 + y, 0, 1.0, y) for y in range(2019, 2025)]
    picked = select(passages, _query(overview=True, recent=True), Budget(8, 100000, 2))
    assert {p.published_at.year for p in picked} == {2025}


def test_select_takes_turns_between_companies_for_company_only_questions():
    """只问几家公司：同时写到几家的、只写到一家的轮流取，被写得多的那家不占满名额；同时写到两家的一轮取两段。"""

    def tagged(article_id: int, score: float, companies: list[int]) -> Passage:
        passage = _passage(article_id, 0, score, 2024)
        passage.companies = companies
        return passage

    passages = [tagged(i, 10.0 - i * 0.01, [1]) for i in range(1, 30)]
    passages += [tagged(100 + i, 6.0 - i * 0.01, [1, 6]) for i in range(10)]
    passages += [tagged(200 + i, 2.0 - i * 0.01, [6]) for i in range(10)]
    query = _query(overview=True, companies=[TENCENT, {"id": 6, "name_zh": "网易"}])
    picked = select(passages, query, Budget(8, 100000, 2))
    groups = [p.companies for p in picked]
    assert groups.count([1]) == 2 and groups.count([6]) == 2 and groups.count([1, 6]) == 4
    # 只点一家公司时照旧按分数。
    single = select(passages, _query(overview=True, companies=[TENCENT]), Budget(8, 100000, 2))
    assert all(p.companies == [1] for p in single)


def test_overview_scores_each_named_company_on_its_own(monkeypatch):
    import math

    from researchlib import retrieval
    from researchlib.retrieval import Term, score_rows
    from researchlib.web.queries import Scope

    class Conn:
        def execute(self, *_args, **_kwargs):
            return self

        def fetchall(self):
            return []

    monkeypatch.setattr(retrieval, "_corpus_stats", lambda _conn: (3, 200))
    netease = {"id": 6, "name_zh": "网易", "name_en": "NetEase", "ticker": "NTES", "aliases": []}
    terms = [
        Term("腾讯", "company", 0, forms=["腾讯"], weight=1.5, company_id=1, idf=1.0),
        Term("网易", "company", 1, forms=["网易"], weight=1.5, company_id=6, idf=1.0),
    ]
    base = dict(heading="", title="合成", source_id="synthetic", published_at=None, lang="")
    rows = [
        dict(base, article_id=1, ord=1, body="腾讯的游戏。" * 10 + "顺带一句网易。"),
        dict(base, article_id=2, ord=1, body="只谈网易：网易的自研能力。"),
        dict(base, article_id=3, ord=1, body="和这两家都无关的段落。"),
    ]
    query = _query(terms=terms, companies=[TENCENT, netease], overview=True)
    passages = score_rows(Conn(), query, rows, scope=Scope(source_ids=["synthetic"]), company_rows=[TENCENT, netease])
    found = {p.article_id: p for p in passages}
    assert set(found) == {1, 2}
    assert found[1].companies == [1, 6] and found[2].companies == [6]
    # 腾讯 10 次、网易 1 次各算各的（都只是一带而过，乘 0.5），不按合计 11 次算；一带而过的段落另打 0.7 折，和以前一样。
    # 段落本身的信息量（这几段都很短）另乘 substance。
    first, second = (retrieval.substance(row["body"]) for row in rows[:2])
    assert math.isclose(found[1].score, (math.log1p(10) + math.log1p(1)) * 0.5 * 0.7 * first)
    assert math.isclose(found[2].score, math.log1p(2) * 0.5 * 0.7 * second)


def test_substance_discounts_short_and_ai_compiled_passages():
    from researchlib.retrieval import CITED_SUMMARY, substance

    paragraph = "网易的游戏靠自研，研发投入占收入的比例多年在两成以上，" * 10
    assert substance(paragraph) == 1.0
    # 一行字的帖子：字数开平方打折，越短折越多。
    one_liner = "腾讯的广告确实顶，一是视频号，二是搜一搜，三是 AI 的赋能"
    assert substance("网络效应护城河") < 0.2 < substance(one_liner) < 0.5
    # 英文按词数折算，一个词约合 1.6 个汉字：150 个词不打折，30 个词打折。
    assert substance("moat " * 150) == 1.0
    assert 0.45 < substance("moat " * 30) < 0.5
    # 链接、图片文件名、截图默认名不算字。
    only_files = "image.png https://example.com/a.png 截屏2025-06-08 19.36.10.png"
    assert substance(only_files) == substance("")
    # 句末带三处以上 (12) 这种引用编号：AI 研究报告汇编的段落，再打折。
    cited = "网络效应是指产品的价值随着用户数量的增加而增加 (12)。直接网络效应很重要 (13)。间接的也很重要 (14)。" * 7
    assert substance(cited) == CITED_SUMMARY
    assert substance("规模经济共享模型的最佳案例 21212121。会员费即利润 23232323。" * 12) == CITED_SUMMARY
    # 全角的列点、表格里括起来的负数不是引用编号。
    listed = "（1）产品是顾客需要的；（2）顾客认为没有相近替代品；（3）不受价格管制。" * 9
    assert substance(listed) == 1.0
    table = "| 购买设备 | (634) | (522) | 财产和设备采购总额 | (879) | (896) | 出售所得 | (9) | (19) |" * 4
    assert substance(table) == substance(table.replace("(", "").replace(")", ""))


def test_one_line_post_ranks_below_a_paragraph_that_says_something(monkeypatch):
    from researchlib import retrieval
    from researchlib.retrieval import Term, score_rows
    from researchlib.web.queries import Scope

    class Conn:
        def execute(self, *_args, **_kwargs):
            return self

        def fetchall(self):
            return []

    monkeypatch.setattr(retrieval, "_corpus_stats", lambda _conn: (1000, 300))
    terms = [Term("网络效应", "word", 0, forms=["网络效应"], idf=3.0)]
    base = dict(heading="", source_id="synthetic", published_at=None, lang="")
    rows = [
        # 星球短帖：标题就是正文第一句，正文只有这一行。
        dict(base, article_id=1, ord=0, title="网络效应护城河", body="网络效应护城河"),
        dict(
            base, article_id=2, ord=3, title="平台笔记",
            body="打车的网络效应是城市级的：北京的司机接不了上海的单，每进一座城都要重新补贴两边；"
            "外卖更窄，是商圈级的，在一个学校做到九成份额，对隔壁学校没有帮助。所以这两门生意的头部"
            "很难像社交网络那样一家独大，后来者只要在几座城市集中投入，就能拿到局部的规模，"
            "补贴战也因此一轮接一轮，利润率长期上不去。",
        ),
    ]
    query = _query(raw="网络效应", terms=terms)
    passages = score_rows(Conn(), query, rows, scope=Scope(source_ids=["synthetic"]))
    ranked = sorted(passages, key=lambda p: p.score, reverse=True)
    assert [p.article_id for p in ranked] == [2, 1]
    # 不按段落长短打折时，一行字的帖子（词频按长度归一、标题又算一遍）排在前面。
    monkeypatch.setattr(retrieval, "substance", lambda _body: 1.0)
    unweighted = score_rows(Conn(), query, rows, scope=Scope(source_ids=["synthetic"]))
    assert max(unweighted, key=lambda p: p.score).article_id == 1


def test_a_question_about_today_puts_what_was_written_lately_first(monkeypatch):
    from researchlib import retrieval
    from researchlib.retrieval import ScoreContext, Term, score_rows
    from researchlib.web.queries import Scope

    monkeypatch.setattr(retrieval, "_corpus_stats", lambda _conn: (1000, 300))
    base = dict(heading="", title="笔记", source_id="synthetic", lang="", ord=0)
    said = "开市客的会员费又涨了，会员没有走，货价还是贴着成本卖，"
    rows = [
        dict(base, article_id=1, published_at=datetime(2016, 6, 1, tzinfo=SHANGHAI),
             body=said * 2 + "店里人不少，停车场也满。" * 2),
        # 新的这一段写得淡一点，不看时候的话排在后面。
        dict(base, article_id=2, published_at=datetime(2026, 6, 1, tzinfo=SHANGHAI),
             body=said + "店里人不少，停车场也满。" * 4),
    ]
    terms = [Term("会员费", "word", 0, forms=["会员费"], idf=3.0)]

    def first(**asked):
        found = score_rows(
            None, _query(raw="会员费", terms=terms, **asked), rows, scope=Scope(source_ids=["synthetic"]),
            context=ScoreContext(300, [], [], {}, as_of=datetime(2026, 7, 1, tzinfo=SHANGHAI)))
        return max(found, key=lambda one: one.score).article_id

    assert first() == 1
    assert first(today=True) == 2
    # 问公司哪一期的数的，看是不是写那一期的：说的是 2016 年那一年的，老的那一篇在前。
    assert first(that_time=Window(date(2026, 4, 1), date(2027, 3, 31))) == 2
    assert first(that_time=Window(date(2016, 4, 1), date(2017, 3, 31)), today=True) == 1


def test_small_corpus_does_not_trust_sampled_lexeme_frequency():
    # 5 万块以下块数按实数计，词频也必须实数。导入中途的 ANALYZE 不能参与 IDF。
    assert EXACT_STATS_BELOW == 50_000
    assert use_sampled_lexeme_df(0) is False
    assert use_sampled_lexeme_df(10_463) is False
    assert use_sampled_lexeme_df(EXACT_STATS_BELOW - 1) is False
    assert use_sampled_lexeme_df(EXACT_STATS_BELOW) is True


def test_cited_numbers_accept_three_digits():
    assert cited_numbers("见 [120] 和 [7]", 200) == [120, 7]


def test_parse_expansions_keeps_only_known_terms_and_short_words():
    text = '好的。{"同义": {"护城河": ["壁垒", "竞争优势", "护城河", "一个特别特别长的说法不要了"], "陌生": ["x"]},' \
        ' "补充": ["拼多多", "一个特别特别长的补充词不要了"]}'
    found = parse_expansions(text, ["护城河", "低价"])
    assert found == {"护城河": ["壁垒", "竞争优势"], "__extra__": ["拼多多"]}
    assert parse_expansions("没有 JSON", ["护城河"]) == {}
    assert parse_expansions('{"同义": []}', ["护城河"]) == {}


def test_parse_expansions_keeps_aspects_as_sentences_for_meaning_search():
    text = json.dumps({
        "同义": {"商业模式": ["盈利模式"]},
        "要点": ["靠什么收入，收入里哪块最赚钱", "短", "靠什么收入，收入里哪块最赚钱", "成本和费用怎么控制",
                 "凭什么比对手便宜", "第四条也收", "第五条不要了"],
    }, ensure_ascii=False)
    found = parse_expansions(text, ["商业模式"])
    assert found["商业模式"] == ["盈利模式"]
    # 去重、太短的不要、最多 4 条；要点不混进同义词。
    assert found[ASPECTS_KEY] == [
        "靠什么收入，收入里哪块最赚钱", "成本和费用怎么控制", "凭什么比对手便宜", "第四条也收",
    ]
    assert parse_expansions('{"要点": "不是列表"}', ["商业模式"]) == {}


def test_progress_writes_stage_changes_and_throttles_partial_answers(monkeypatch):
    class Conn:
        def __init__(self):
            self.calls: list[tuple] = []
            self.commits = 0
            self.rollbacks = 0
            self.fail = False

        def execute(self, sql, params):
            if self.fail:
                raise RuntimeError("连接断了")
            self.calls.append((sql, params))

        def commit(self):
            self.commits += 1

        def rollback(self):
            self.rollbacks += 1

    now = [100.0]
    monkeypatch.setattr(ask_module.time, "monotonic", lambda: now[0])
    conn = Conn()
    tracker = ask_module._Progress(conn, 7)
    tracker({"stage": "reading", "done": 0, "total": 3})
    tracker({"stage": "reading", "done": 0, "total": 3})
    tracker({"stage": "writing"})
    tracker({"stage": "writing", "text": "第一"})
    now[0] += ask_module.PROGRESS_EVERY
    tracker({"stage": "writing", "text": "第一句"})
    tracker({"stage": "writing", "text": ""})
    written = [(params[0] if len(params) == 3 else None, params[-2].obj) for _sql, params in conn.calls]
    assert written == [
        (None, {"progress": {"stage": "reading", "done": 0, "total": 3}}),
        (None, {"progress": {"stage": "writing"}}),
        ("第一句", {"progress": {"stage": "writing"}}),
        ("", {"progress": {"stage": "writing"}}),
    ]
    assert all(params[-1] == 7 and "status = 'running'" in sql for sql, params in conn.calls)
    assert conn.commits == 4
    conn.fail = True
    tracker({"stage": "reading", "done": 1, "total": 3})
    assert conn.rollbacks == 1


def test_month_series_fills_gaps_and_marks_years():
    from researchlib.web.present import company_chart, month_series, months_back, sparkline

    series = month_series([{"ym": "2024-11", "deep": 2, "passing": 1}, {"ym": "2025-02", "deep": 0, "passing": 3}])
    assert [item["ym"] for item in series] == ["2024-11", "2024-12", "2025-01", "2025-02"]
    assert series[1] == {"ym": "2024-12", "deep": 0, "passing": 0}
    assert months_back("2026-01", 1) == "2025-12"
    chart = company_chart(series)
    assert 'class="bar-passing"' in chart and "深入 2 篇，一带而过 1 篇" in chart
    from researchlib.web.present import chart_ticks

    ticks = chart_ticks(month_series([], first="2023-11", last="2025-06"))
    assert [tick["label"] for tick in ticks] == ["2023", "2024", "2025"]
    assert ticks[0]["left"] < ticks[1]["left"] < ticks[2]["left"] < 100
    assert sparkline(month_series([], first="2025-01", last="2025-03")).count('class="bar-empty"') == 3


def test_portfolio_loader_tolerates_bad_files(tmp_path):
    from researchlib.portfolio import load_portfolio

    path = tmp_path / "portfolio.yaml"
    assert load_portfolio(path).names == ()
    path.write_text("holdings:\n  - 腾讯\n  - 腾讯\nwatch:\n  - 苹果\n  - 腾讯\n", encoding="utf-8")
    loaded = load_portfolio(path)
    assert loaded.holdings == ("腾讯",) and loaded.watch == ("苹果",)
    assert loaded.role("腾讯") == "holding" and loaded.role("苹果") == "watch" and loaded.role("美团") == ""
    path.write_text("holdings: 腾讯\n", encoding="utf-8")
    assert load_portfolio(path).errors
    path.write_text("[", encoding="utf-8")
    assert load_portfolio(path).errors


def test_seed_has_holdings_and_business_aliases():
    from researchlib.company_seed import SEEDS

    names = {seed.name_zh: seed for seed in SEEDS}
    assert names["泡泡玛特"].ticker == "09992.HK"
    assert "Labubu" in names["泡泡玛特"].aliases
    assert "Temu" in names["拼多多"].aliases
    assert "视频号" in names["腾讯"].aliases
    assert "微信" in names["腾讯"].aliases


def test_phrase_drops_the_sub_words_zhparser_adds():
    from researchlib.retrieval import reduce_phrase, single_lexeme

    # multi_short 给「护城河」补出的「护城」总跟在后面：只查整词，全文索引能直接答，不用回表核对位置。
    assert reduce_phrase("'护城河' <-> '护城'") == "'护城河'"
    assert single_lexeme(reduce_phrase("'护城河' <-> '护城'")) == "护城河"
    # 去掉中间的子词时，后面词条的距离照原样累加。
    assert reduce_phrase("'管理层' <-> '管理' <-> '激励'") == "'管理层' <2> '激励'"
    # 子词总跟在长词后面，前面的「线」是另一个词：去掉就找到「上线下」去了。
    assert reduce_phrase("'线' <-> '上线' <-> '下'") == "'线' <-> '上线' <-> '下'"
    # 真正的短语、重复的词、不是简单链的查询都原样用。
    assert reduce_phrase("'渠道' <-> '库存'") == "'渠道' <-> '库存'"
    assert reduce_phrase("'市场' <-> '市场'") == "'市场' <-> '市场'"
    assert reduce_phrase("'a' & 'b'") == "'a' & 'b'"
    assert single_lexeme("'渠道' <-> '库存'") is None
    assert reduce_phrase("") == ""


def test_content_tokens_join_only_characters_written_next_to_each_other(monkeypatch):
    from researchlib import retrieval

    # 库里没写过的，照字面认。
    monkeypatch.setattr(retrieval, "_corpus_stats", lambda _conn: (10, 100.0))
    monkeypatch.setattr(retrieval, "_written", lambda _conn, _text, _total: 0)
    monkeypatch.setattr(retrieval, "_entries", lambda _conn, _words: set())

    def tokens(text, parsed):
        monkeypatch.setattr(retrieval, "_segment", lambda _conn, _text: parsed)
        return retrieval._content_tokens(None, retrieval._pieces(None, text), alone=True)[0]

    singles = [("底", "n"), ("和", "c"), ("顶", "v")]
    assert tokens("底和顶", singles) == ["底和顶"]
    # 中间隔着标点、引号就不是连着写的：不拼，单个字也不单独搜。
    assert tokens("“底”和“顶”", singles) == []
    assert tokens("量，价", [("量", "n"), ("价", "n")]) == []
    assert tokens("量价", [("量", "n"), ("价", "n")]) == ["量价"]
    # 词典里的词照旧按词性筛；夹在两个词之间的一串单字各归各的。
    assert tokens(
        "牛市的底和顶在哪里",
        [("牛市", "n"), ("的", "u"), ("底", "n"), ("和", "c"), ("顶", "v"), ("在", "p"), ("哪里", "r")],
    ) == ["牛市", "底和顶"]
    assert tokens(
        "外卖和抖音的竞争",
        [("外卖", "n"), ("和", "c"), ("抖", "v"), ("音", "n"), ("的", "u"), ("竞争", "v")],
    ) == ["外卖", "抖音", "竞争"]
    # 同一个字出现两次，按它在句子里的位置认，不会把后面那个当成挨着的。
    assert tokens("顶，和顶", [("顶", "v"), ("和", "c"), ("顶", "v")]) == []
    assert tokens("苹果的护城河是什么", [("苹果", "n"), ("的", "u"), ("护城河", "n"), ("是", "v"), ("什么", "r")]) == [
        "苹果", "护城河",
    ]


def test_a_bare_company_name_asks_about_its_business_and_anything_more_asks_what_it_says():
    from researchlib.retrieval import BUSINESS, _about_business
    from researchlib.web.queries import Scope

    everywhere, one = Scope(source_ids=["synthetic"]), Scope(source_ids=["synthetic"], article_id=3)
    bare = _query(raw="腾讯", companies=[TENCENT], overview=True, bare=True)
    asked = _about_business(bare, everywhere)
    assert asked.raw == f"腾讯 {BUSINESS}" and not asked.overview
    # 「腾讯贵吗」没认出别的词，意思还在：按那句话排，不换成问生意。
    dear = _about_business(_query(raw="腾讯贵吗", companies=[TENCENT], overview=True), everywhere)
    assert dear.raw == "腾讯贵吗" and not dear.overview
    # 问一段时间的、只在一篇里找的、没写公司名的，照旧。
    for query, scope in (
        (_query(raw="腾讯 最近", companies=[TENCENT], overview=True, bare=True, recent=True), everywhere),
        (_query(raw="腾讯 2024", companies=[TENCENT], overview=True, bare=True, years=[2024]), everywhere),
        (bare, one), (_query(raw="方伟", authors=["方伟"], overview=True, bare=True), everywhere),
    ):
        assert _about_business(query, scope) is query


def test_a_brand_typed_on_its_own_asks_about_its_business_when_enough_is_written_about_it():
    """公司表里没有的牌子（brands）：写到它的够摆一页，和只搜公司名一样；不够的，照名字找意思相近的。"""
    from researchlib.retrieval import ASIDE_UP_TO, BUSINESS, Term, _about_business
    from researchlib.web.queries import Scope

    everywhere = Scope(source_ids=["synthetic"])

    def asked(raw, df, *, named=True, bare=True):
        query = _query(raw=raw, terms=[Term(raw, "word", 0, forms=[raw], df=df, named=named)], bare=bare)
        found = _about_business(query, everywhere)
        return found.raw if found is not query else None

    assert asked("得物", ASIDE_UP_TO) == f"得物 {BUSINESS}"
    assert asked("得物", ASIDE_UP_TO - 1) is None
    # 普通的词、还问了别的话的，照旧。
    assert asked("定价权", 400, named=False) is None and asked("得物为什么赚钱", 400, bare=False) is None


def test_a_trade_typed_on_its_own_asks_how_it_makes_money():
    """「咖啡」（industries）：字面上找的还是它，按意思排的那句话问这门生意怎么赚钱。"""
    from researchlib.retrieval import ASIDE_UP_TO, Term, _about_business, _meant
    from researchlib.web.queries import Scope

    everywhere, his = Scope(source_ids=["synthetic", "other"]), Scope(source_ids=["synthetic"])

    def meant(raw, df=ASIDE_UP_TO, *, scope=everywhere, chosen=None, **more):
        query = _query(raw=raw, terms=[Term("咖啡", "word", 0, forms=["咖啡"], df=df)], **more)
        return _meant(_about_business(query, chosen or scope), scope, chosen or scope).raw

    assert meant("咖啡") == "咖啡这门生意怎么赚钱"
    # 写到它的不够摆一页的，照名字找意思相近的；还问了别的、问一段时间的、只在一篇里找的，照写的问。
    assert meant("咖啡", ASIDE_UP_TO - 1) == "咖啡" and meant("咖啡为什么涨价") == "咖啡为什么涨价"
    assert meant("咖啡", recent=True) == "咖啡" and meant("咖啡", years=[2024]) == "咖啡"
    assert meant("咖啡", scope=replace(everywhere, article_id=3)) == "咖啡"
    # 「方伟怎么看咖啡」问的是他的看法，只拿掉名字：换不换在正式库上比过 8 个，没有更好。
    assert meant("方伟怎么看咖啡", chosen=his, authors=["方伟"]) == "咖啡"


def test_title_counts_less_for_every_passage_of_a_long_compilation():
    """标题写到的词算进每一段：短文照旧；几十块的汇编标题只是个文件名，按 12 / 块数打折（设计 3.7 规则 2）。"""
    from datetime import UTC, datetime

    from researchlib.retrieval import TITLE_REACH_CHUNKS, ScoreContext, Term, score_rows, title_reach
    from researchlib.web.queries import Scope

    context = ScoreContext(
        200, [], [], {}, as_of=datetime(2026, 1, 1, tzinfo=UTC), sizes={1: 4, 2: TITLE_REACH_CHUNKS * 4},
    )
    assert title_reach(context, 1) == 1.0
    assert title_reach(context, 2) == 0.25
    assert title_reach(context, 3) == 1.0  # 没量到块数的（旧快照）当作短文
    terms = [Term("定价权", "content", 0, forms=["定价权"], weight=1.0, idf=1.0)]
    body = "提价以后销量没有掉，毛利率连着几年往上走，说明顾客不在乎这点差价。" * 6
    base = dict(heading="", source_id="synthetic", published_at=None, lang="", body=body, ord=3)
    rows = [dict(base, article_id=1, title="定价权笔记"), dict(base, article_id=2, title="定价权资料汇编")]
    found = {
        p.article_id: p.score
        for p in score_rows(None, _query(terms=terms), rows, scope=Scope(source_ids=["synthetic"]), context=context)
    }
    assert found[1] > found[2] > 0


def test_asking_what_was_done_to_a_company_wants_the_two_words_side_by_side():
    from datetime import UTC, datetime

    from researchlib.retrieval import ACTING, ScoreContext, Term, _acts_on, score_rows
    from researchlib.web.queries import Scope

    company = {"id": 1, "name_zh": "青石洗衣", "aliases": []}
    context = ScoreContext(200, [company], [], {}, as_of=datetime(2026, 1, 1, tzinfo=UTC))
    named = Term("青石洗衣", "company", 0, forms=["青石洗衣", "Bluestone"], company_id=1, idf=3.0)
    sold = Term("卖", "word", 1, forms=["卖出", "卖掉"], idf=3.0)
    rest = "管理层两年不回答对手降价怎么办，看不清它五年以后靠什么赚钱。" * 6
    base = dict(heading="", title="笔记", source_id="synthetic", published_at=None, lang="", ord=3)
    rows = [
        dict(base, article_id=1, body="上个月我卖掉了青石洗衣。\n" + rest),
        dict(base, article_id=2, body="青石洗衣能卖掉的是旧机器。\n" + rest),
    ]

    def score(raw):
        asked = _query(raw=raw, terms=[named, sold], companies=[company])
        passages = score_rows(None, asked, rows, scope=Scope(source_ids=["synthetic"]), context=context)
        return {p.article_id: p.score for p in passages}

    found = score("为什么卖青石洗衣")
    assert found[1] == pytest.approx(found[2] * ACTING, rel=0.02)
    # 读者没有挨着写的，看不出是对它做了什么，不分先后。
    found = score("青石洗衣 卖得好吗")
    assert found[1] == pytest.approx(found[2], rel=0.02)
    # 英文名按整个词认：「学习 Bluestones」说的是别的。
    learn = Term("学习", "word", 1, forms=["学习"], idf=3.0)
    asked = _acts_on(_query(raw="学习bluestone", terms=[named, learn]))
    assert asked.search("都在学习 Bluestone 的做法")
    assert not asked.search("学习 Bluestones") and not asked.search("青石洗衣学习别人")


def test_asking_about_a_person_puts_his_own_words_first_and_passages_without_him_last():
    from datetime import UTC, datetime

    from researchlib.retrieval import MECHANISM_FACTOR, SPEAKING, UNANCHORED, ScoreContext, Term, score_rows
    from researchlib.web.queries import Scope

    context = ScoreContext(
        200, [], [], {}, as_of=datetime(2026, 1, 1, tzinfo=UTC),
        mechanism={(article_id, 3): 0 if article_id == 5 else 2 for article_id in range(1, 7)},
    )
    terms = [
        Term("段永平", "word", 0, forms=["段永平", "阿段"], idf=3.0, person=True),
        Term("定价权", "word", 1, forms=["定价权"], idf=3.0),
    ]
    rest = "提价以后销量没有掉，毛利率连着几年往上走，说明顾客不在乎这点差价。" * 6
    base = dict(heading="", title="笔记", source_id="synthetic", published_at=None, lang="", ord=3)
    bodies = {
        1: "段永平：定价权最要紧。\n" + rest,
        # 别人转述，名字写了三遍；下一段他说的是别的事，定价权是作者讲的。都不如他自己说的。
        2: "阿段阿段阿段讲定价权。\n" + rest,
        3: "段永平：先看懂再说。\n作者：定价权。" + rest,
        4: "有人聊起定价权。\n" + rest,
        5: "“定价权最要紧。” ——段永平\n" + rest,
    }
    rows = [dict(base, article_id=article_id, body=body) for article_id, body in bodies.items()]
    rows.append(dict(base, article_id=6, title="段永平的访谈", body=bodies[4]))
    scope = Scope(source_ids=["synthetic"])

    def score(asked, chosen=rows):
        near = {(row["article_id"], 3): 0.5 for row in chosen}
        passages = score_rows(None, _query(terms=asked), chosen, scope=scope, context=context, semantic=near)
        return {p.article_id: p.score for p in passages}

    found = score(terms)
    assert found[1] == pytest.approx(found[2] * SPEAKING, rel=0.02) and found[2] == pytest.approx(found[3], rel=0.02)
    # 语录打分时算没讲生意，要打对折。问的就是他怎么说，不打。
    assert found[5] == pytest.approx(found[1] * MECHANISM_FACTOR[None], rel=0.02) and found[5] > found[2]
    # 没点名的段落按意思再像，也只算一半；标题写着他的不打这个折。
    assert found[6] > found[4] and found[4] < score(terms[1:], rows[3:4])[4] * UNANCHORED
    # 只问了人名：他随口说的什么都不往前放。
    alone = score(terms[:1])
    assert alone[1] == pytest.approx(alone[2], rel=0.02) and alone[5] < alone[1]


def test_asking_what_he_did_a_passage_naming_only_his_company_is_about_him():
    from datetime import UTC, datetime

    from researchlib.retrieval import UNANCHORED, ScoreContext, Term, _asked_about, score_rows
    from researchlib.web.queries import Scope

    context = ScoreContext(200, [], [], {}, as_of=datetime(2026, 1, 1, tzinfo=UTC))
    rest = "这笔收购用了八年回本，靠的是把平台和零件合在一起用，每辆车便宜了一成。" * 6
    base = dict(heading="", title="笔记", source_id="synthetic", published_at=None, lang="", ord=3)
    rows = [
        dict(base, article_id=1, body="吉利收购沃尔沃的时候没人看好。\n" + rest),
        dict(base, article_id=2, body="别人收购沃尔沃的时候没人看好。\n" + rest),
    ]

    def found(**firms):
        """（各段的分, 写着他或者他那家公司的是哪几段）。"""
        boss = Term("李书福", "word", 0, forms=["李书福"], idf=3.0, person=True, named=True, **firms)
        query = _query(terms=[boss, Term("沃尔沃", "word", 1, forms=["沃尔沃"], idf=3.0)])
        near = {(row["article_id"], 3): 0.5 for row in rows}
        passages = score_rows(None, query, rows, scope=Scope(source_ids=["synthetic"]), context=context, semantic=near)
        [part] = _asked_about(query)
        return {p.article_id: p.score for p in passages}, [p.article_id for p in passages if part.written(p)]

    # 问的是他做了什么（firms 有值）：写着「吉利」的不打五折，也算写到了，摆在没写到的前面（_told_apart）。
    did, about = found(firms=("吉利",))
    assert did[1] == pytest.approx(did[2] / UNANCHORED, rel=0.02) and about == [1]
    thinks, about = found()
    assert thinks[1] == pytest.approx(thinks[2], rel=0.02) and thinks[2] == pytest.approx(did[2]) and about == []


def test_questions_about_how_to_invest_do_not_halve_passages_that_discuss_no_business():
    from datetime import UTC, datetime

    from researchlib.retrieval import MECHANISM_FACTOR, ScoreContext, Term, mechanism_factors, score_rows
    from researchlib.web.queries import Scope

    sell = Term("该卖", "word", 0, forms=["该卖"], idf=3.0)
    tencent = Term("腾讯", "company", 1, forms=["腾讯"], weight=1.5, company_id=1, idf=3.0)
    base = dict(
        heading="", title="笔记", source_id="synthetic", published_at=None, lang="", ord=0,
        body="看错了就该卖，和买腾讯的时候花了多少钱没有关系；留着等回本，等于让成本替你做决定。" * 6,
    )
    rows = [dict(base, article_id=n) for n in range(60)]
    near = {(n, 0): 0.5 if n < 30 else 0.1 for n in range(60)}

    def scores(aside):
        """意思最近的三十段里有 aside 段没在讲生意。再远的三十段都没在讲，不算在里面。"""
        return {(n, 0): 0 if n < aside or n >= 30 else 2 for n in range(60)}

    def left(aside, *terms):
        """没在讲生意的一段，分是讲生意那段的几成。"""
        context = ScoreContext(200, [TENCENT], [], {}, as_of=datetime(2026, 1, 1, tzinfo=UTC), mechanism=scores(aside))
        query = _query(terms=[*terms], companies=[TENCENT] if tencent in terms else [])
        found = {p.article_id: p.score for p in score_rows(
            None, query, rows, scope=Scope(source_ids=["synthetic"]), context=context, semantic=near)}
        return found[0] / found[29]

    # 问生意的（三十段里只有几段没在讲）照样对折；多半没在讲的，和讲到一些的一样；两头之间慢慢放松。
    assert left(5, sell) == pytest.approx(MECHANISM_FACTOR[0]) and left(25, sell) == pytest.approx(MECHANISM_FACTOR[1])
    assert left(5, sell) < left(13, sell) < left(16, sell) < left(25, sell)
    # 点了公司，问的就是它的生意。
    assert left(25, sell, tencent) == pytest.approx(MECHANISM_FACTOR[0])
    # 公司财报不打分，不参加数；一段有向量的都没有，照原来的。
    filed = [dict(base, article_id=n, source_id="filings") for n in range(100, 130)]
    closer = near | {(n, 0): 0.9 for n in range(100, 130)}
    assert mechanism_factors([*filed, *rows], closer, scores(25), frozenset({"filings"}))[0] == MECHANISM_FACTOR[1]
    assert mechanism_factors(rows, {}, scores(25)) == MECHANISM_FACTOR


def test_a_title_listing_several_companies_says_nothing_about_a_passage_on_another_of_them():
    from datetime import UTC, datetime

    from researchlib.retrieval import UNANCHORED, ScoreContext, Term, score_rows
    from researchlib.web.queries import Scope

    depths = [{"article_id": n, "company_id": cid, "depth": "title"} for n in (1, 2) for cid in (1, 2, 3)]
    context = ScoreContext(200, [TENCENT, APPLE, META], depths, {}, as_of=datetime(2026, 1, 1, tzinfo=UTC))
    terms = [Term("苹果", "company", 0, forms=["苹果"], weight=1.5, company_id=2, idf=3.0)]
    rest = "提价以后销量没有掉，毛利率连着几年往上走，说明顾客不在乎这点差价。" * 6
    base = dict(heading="", source_id="synthetic", published_at=None, lang="", ord=3)
    rows = [
        dict(base, article_id=1, title="访谈：聊腾讯、苹果、Meta", body="腾讯做社交。" + rest),
        dict(base, article_id=2, title="访谈：聊腾讯、苹果、Meta", body="手机这门生意。" + rest),
    ]
    near = {(1, 3): 0.5, (2, 3): 0.5}
    found = {
        p.article_id: p.score for p in score_rows(
            None, _query(terms=terms, companies=[APPLE]), rows, scope=Scope(source_ids=["synthetic"]),
            company_rows=[TENCENT, APPLE, META], context=context, semantic=near,
        )
    }
    # 讲的是标题里的另一家：按「没谈到它」算。谁都没点名的那段，标题还算数。
    assert found[1] < found[2] * UNANCHORED


def test_ask_and_search_fragments_keep_opposite_financial_facts():
    from researchlib.retrieval import _distinct_fragments, build_fragments

    # 近重复覆盖会跨过一整个数字。结论相反时两份都应保留，完全照录的第三份仍合并。
    common = "其余经营项目的披露口径保持一致。" * 18
    bodies = [common + "自由现金流同比为+12.5%。", common + "自由现金流同比为−12.5%。"]
    rows = [_passage(i, 0, 3 / i, 2025, body=body) for i, body in enumerate([*bodies, bodies[0]], start=1)]
    assert [p.article_id for p in select(rows, _query(), Budget(10, 50000, 3))] == [1, 2]
    assert [f.article_id for f in _distinct_fragments(build_fragments(rows))] == [1, 2]


def test_a_passage_that_never_says_the_company_is_marked_unless_it_says_something_rarer():
    from datetime import UTC, datetime

    from researchlib.retrieval import ScoreContext, Term, score_rows
    from researchlib.web.queries import Scope

    depths = [{"article_id": 4, "company_id": 1, "depth": "whole"}]
    context = ScoreContext(200, [TENCENT], depths, {}, as_of=datetime(2026, 1, 1, tzinfo=UTC))
    terms = [
        Term("腾讯", "company", 0, forms=["腾讯"], weight=1.5, company_id=1, idf=3.0),
        Term("护城河", "word", 1, forms=["护城河"], idf=1.0), Term("小程序", "word", 2, forms=["小程序"], idf=5.0),
    ]
    base = dict(title="随手记", heading="", source_id="synthetic", published_at=None, lang="", ord=3)
    rest = "提价以后销量没有掉，毛利率连着几年往上走，说明顾客不在乎这点差价。" * 6
    bodies = {1: "腾讯的护城河。", 2: "这门生意的护城河。", 3: "小程序里开店。", 4: "这门生意的护城河。"}
    rows = [dict(base, article_id=key, body=body + rest) for key, body in bodies.items()]
    found = {p.article_id: p.aside for p in score_rows(
        None, _query(terms=terms, companies=[TENCENT]), rows, scope=Scope(source_ids=["synthetic"]),
        company_rows=[TENCENT], context=context, semantic={(key, 3): 0.5 for key in bodies})}
    # 3 写到了比公司名还少见的「小程序」，4 整篇都在讲腾讯，说的都还是它。
    assert found == {1: False, 2: True, 3: False, 4: False}


def test_a_company_typed_only_inside_another_name_does_not_stand_in_for_it():
    """问「阿里云的护城河」，写着阿里巴巴、没写阿里云的，按没写到算；单独也写了「阿里巴巴」的问法不这样。"""
    from datetime import UTC, datetime

    from researchlib.retrieval import UNANCHORED, ScoreContext, Term, score_rows
    from researchlib.web.queries import Scope

    context = ScoreContext(200, [TENCENT], [], {}, as_of=datetime(2026, 1, 1, tzinfo=UTC))
    terms = [
        Term("腾讯", "company", 0, forms=["腾讯"], weight=1.5, company_id=1, idf=3.0),
        Term("腾讯云", "word", 1, forms=["腾讯云"], idf=5.0, named=True),
        Term("护城河", "word", 2, forms=["护城河"], idf=1.0),
    ]
    base = dict(title="随手记", heading="", source_id="synthetic", published_at=None, lang="", ord=3)
    rest = "提价以后销量没有掉，毛利率连着几年往上走，说明顾客不在乎这点差价。" * 6
    bodies = {1: "腾讯的护城河是社交。", 2: "腾讯云的护城河是客户搬不走。"}
    rows = [dict(base, article_id=key, body=body + rest) for key, body in bodies.items()]

    def scores(**asked):
        return {p.article_id: p.score for p in score_rows(
            None, _query(terms=terms, companies=[TENCENT], **asked), rows, scope=Scope(source_ids=["synthetic"]),
            company_rows=[TENCENT], context=context, semantic={(key, 3): 0.5 for key in bodies})}

    cloud, both = scores(within=frozenset({1})), scores()
    assert cloud[1] == pytest.approx(both[1] * UNANCHORED) and cloud[2] == pytest.approx(both[2])


def _fragment(*blocks: Passage):
    from researchlib.retrieval import Fragment

    peak = max(blocks, key=lambda block: block.score)
    return Fragment(
        peak.article_id, peak.title, peak.source_id, peak.published_at, peak.heading or "", peak.lang, peak,
        list(blocks), peak.score, False)


def test_what_never_says_the_company_goes_apart_but_not_what_follows_on():
    from researchlib.retrieval import _told_apart

    def block(article_id, ord_, score=1.0, *, named=False, heading="一"):
        return replace(
            _passage(article_id, ord_, score, 2025), heading=heading, companies=[1] if named else [], aside=not named)

    named, after, elsewhere = block(1, 3, named=True), block(1, 4), block(1, 5, heading="二")
    other, filler = block(2, 1), replace(block(2, 2, 0.0), aside=False)
    fragments = [_fragment(named), _fragment(after), _fragment(elsewhere), _fragment(other, filler)]
    query = _query(raw="腾讯 护城河", companies=[TENCENT])
    about, aside, name = _told_apart(query, fragments, [named, after, elsewhere, other], dict)
    # 同一节里紧跟着点名那块的，接着说的还是它；换了一节的不算。没算过分、夹在中间补上的块不看。
    assert [one.first for one in about] == [3, 4] and name == "腾讯"
    assert [(one.article_id, one.first, one.aside) for one in aside] == [(1, 5, True), (2, 1, True)]
    both = _query(raw="腾讯或网易", companies=[TENCENT, APPLE])
    assert _told_apart(both, fragments, [named], dict)[2] == "腾讯或苹果"


def test_one_rare_word_is_told_apart_and_a_common_one_is_left_as_it_was():
    from researchlib.retrieval import ASIDE_UP_TO, Term, _only_asked, _told_apart

    def pieces(said, others):
        return [replace(_passage(n, 0, 9.0 - n / 100, 2025), matched=["好利来"] if n < said else [])
                for n in range(said + others)]

    def told(query, blocks, counts=None):
        fragments = [_fragment(block) for block in blocks]
        about, aside, name = _told_apart(query, fragments, blocks, lambda: counts or {})
        return len(about), len(aside), name

    word = Term("好利来", "word", 0, forms=["好利来"])
    query = _query(raw="方伟怎么看好利来", authors=["方伟"], terms=[word])
    assert _only_asked(query) == "好利来" and told(query, pieces(2, 5)) == (2, 5, "好利来")
    # 写到它的够一页，先后照旧。一段都没认出来、全文索引却说有的，不敢说没有。
    assert told(query, pieces(ASIDE_UP_TO, 5)) == (ASIDE_UP_TO + 5, 0, "")
    assert told(query, pieces(0, 5)) == (0, 5, "好利来") and told(query, pieces(0, 5), {"mp": 1}) == (5, 0, "")
    # 标题写着它的，每一段都算。
    titled = [replace(block, title="好利来的半熟芝士") for block in pieces(0, 3)]
    assert told(query, [*titled, *pieces(0, 5)[3:]]) == (3, 2, "好利来")
    for raw in ("方伟对好利来的看法", "方伟关于好利来的观点", "「好利来」"):
        assert _only_asked(_query(raw=raw, authors=["方伟"], terms=[word])) == "好利来", raw
    # 问的是一句话，不分。「方伟对比」说的是比较。
    assert _only_asked(_query(raw="好利来为什么关店", terms=[word])) == ""
    for raw in ("什么是好公司", "为什么贵", "小公司怎么活", "方伟怎么看空"):
        whole = Term(raw.removeprefix("方伟"), "word", 0, forms=[raw.removeprefix("方伟")])
        assert _only_asked(_query(raw=raw, authors=["方伟"], terms=[whole])) == "", raw
    for name in ("哪吒", "吗丁啉"):
        assert _only_asked(_query(raw=name, terms=[Term(name, "word", 0, forms=[name])])) == name
    assert _only_asked(_query(raw="方伟对比好利来", authors=["方伟"], terms=[word])) == ""
    assert told(_query(raw="好利来为什么关店", terms=[word]), pieces(2, 5)) == (7, 0, "")


def test_passages_that_name_what_is_asked_about_come_first():
    """「外婆家为什么衰落」：写到外婆家的排在最前，门槛挡掉的也捡回来，后面是讲别家衰落的。"""
    from researchlib.retrieval import Term, _asked_about, _asked_first, _told_apart

    asked = Term("外婆家", "word", 0, forms=["外婆家"], named=True)
    fading = Term("衰落", "word", 1, forms=["衰落"])
    about_others = [replace(_passage(n, 0, 9.0 - n, 2025), matched=["衰落"]) for n in range(3)]
    low, lower = (replace(_passage(n, 0, 1.0 / n, 2025), matched=["外婆家"]) for n in (7, 8))
    query = _query(raw="外婆家为什么衰落", terms=[asked, fading])
    scored = [*about_others, lower, low]
    ordered = _asked_first(query, scored, about_others)
    assert [p.article_id for p in ordered] == [7, 8, 0, 1, 2]
    about, aside, name = _told_apart(query, [_fragment(p) for p in ordered], scored, dict)
    assert [one.article_id for one in about] == [7, 8] and [one.article_id for one in aside] == [0, 1, 2]
    assert name == "外婆家"
    # 库里一段都没写到的，照实说；没点名的问话照旧。
    assert _asked_first(query, about_others, about_others) == about_others
    assert _told_apart(query, [_fragment(p) for p in about_others], about_others, dict)[2] == "外婆家"
    assert _asked_first(_query(raw="为什么衰落", terms=[fading]), scored, about_others) == about_others
    # 和公司表里的公司一起问，两家都要：捡回来的照分数排，写到哪一家的都算写到。
    both = replace(query, raw="外婆家和腾讯为什么衰落", companies=[TENCENT])
    assert [p.article_id for p in _asked_first(both, scored, about_others)] == [0, 1, 2, 7, 8]
    assert _told_apart(both, [_fragment(replace(low, aside=True))], [low], dict)[2] == "腾讯或外婆家"
    # 人名和公司一起问，要的是写到这家公司的。
    person = Term("王小明", "word", 0, forms=["王小明"], person=True, named=True)
    alone = _query(raw="王小明为什么喜欢开店", terms=[person, fading])
    assert [part.text for part in _asked_about(alone)] == ["王小明"]
    assert _asked_about(replace(alone, companies=[TENCENT])) == []


def test_a_name_cut_in_two_needs_both_halves_unless_one_of_them_is_everywhere():
    """「海螺水泥」切成「海螺」「水泥」去找：只写着「水泥」的说的是别家。「股份」谁都有，写着「洋河」就是它。"""
    from researchlib.retrieval import ASIDE_UP_TO, Term, _partly, _told_apart

    def told(name, words, wrote, *, titles=(), by_words=False):
        """words：切成哪几个词，各有多少见。wrote：每条各块写着哪几个词。返回写到的是第几条、没写到的是什么、只写着哪几个。"""
        query = _query(raw=name, terms=[
            Term(word, "word", group, forms=[word], idf=idf) for group, (word, idf) in enumerate(words.items())])
        fragments = [
            _fragment(*(
                replace(_passage(n, ord_, 9.0, 2025), matched=block.split(), title=dict(titles).get(n, "随手记"))
                for ord_, block in enumerate(blocks.split("/"))))
            for n, blocks in enumerate(wrote)
        ]
        # 全文索引说有三篇，说的是两个词都在这一篇的哪个地方。
        about, aside, lacking = _told_apart(
            query, fragments, [block for one in fragments for block in one.blocks], {"mp": 3})
        return [one.article_id for one in about], lacking, _partly(query, aside, by_words)

    cement = {"海螺": 8.3, "水泥": 7.7}
    wrote = ["水泥", "海螺 水泥", "", "海螺"]
    assert told("海螺水泥", cement, wrote) == ([1], "海螺水泥", ("海螺", "水泥"))
    assert told("海螺水泥", cement, ["水泥", ""]) == ([], "海螺水泥", ("水泥",))
    # 标题写着一半、这一段写着另一半，或者接着的一块写着另一半，也算写全了。
    assert told("海螺水泥", cement, wrote, titles={0: "海螺的账本"}) == ([0, 1], "海螺水泥", ("海螺",))
    assert told("海螺水泥", cement, ["海螺/水泥", "海螺/"]) == ([0], "海螺水泥", ("海螺",))
    # 凭「洋河」认的，写明的也是「洋河」，不说写到了「洋河股份」。
    spirits = {"洋河": 8.0, "股份": 3.9}
    assert told("洋河股份", spirits, ["股份", "洋河", "", "洋河 股份"]) == ([1, 3], "洋河", ())
    # 只按字面找的那一次，剩下的就是凭「股份」两个字找来的，说出来。
    assert told("洋河股份", spirits, ["股份", "洋河"], by_words=True) == ([1], "洋河", ("股份",))
    # 写到它的够一页，不另放一堆，只写着「股份」的还是排在后面。
    many = ["股份", *["洋河"] * ASIDE_UP_TO]
    assert told("洋河股份", spirits, many) == ([*range(1, ASIDE_UP_TO + 1), 0], "", ())
    # 隔着空格写的几样东西，都得有；顺带写的常见词不看。
    assert told("药店 集采", {"药店": 6.9, "集采": 7.6}, ["药店", "集采"]) == ([], "药店和集采", ("药店", "集采"))
    named = {"恒立": 10.8, "液压": 8.7, "护城河": 4.0}
    assert told("恒立液压 护城河", named, ["液压 护城河", "恒立 液压"]) == ([1], "恒立液压", ("液压",))
    # 要三个词都写着的，少写一个的常常一样好，先后照旧，按意思找来的也是；一个都没写着，才说没写到。
    three = {"光伏": 6.3, "过剩": 5.8, "产能": 4.4}
    assert told("光伏产能过剩", three, ["光伏 产能", "", "光伏 产能 过剩"]) == ([0, 1, 2], "", ())
    assert told("光伏 产能 过剩", three, ["", ""]) == ([], "光伏、产能和过剩", ())
    # 库里从来没出现过的两个词，一样重。
    assert told("青石洗衣", {"青石": 0.0, "洗衣": 0.0}, ["青石", "青石 洗衣"]) == ([1], "青石洗衣", ("青石",))


def test_asked_what_someone_thinks_a_passage_has_to_name_them():
    """「王兴怎么看小米」：标题、小标题、这几块写到他都算。问的是一件事的，没写到他的照样答得上。"""
    from researchlib.retrieval import Term, names_him

    query = _query(raw="王兴怎么看小米", terms=[
        Term("王兴", "word", 0, forms=["王兴", "Wang Xing"], person=True), Term("小米", "word", 1, forms=["小米"])])
    named = names_him(query)

    def piece(*bodies, **more):
        return _fragment(*(replace(_passage(1, n, 9.0, 2025, body=body), **more) for n, body in enumerate(bodies)))

    assert named(piece("王兴说小米赢在周转快。")) and named(piece("小米赢在周转快。", "这是 wang xing 说的。"))
    assert named(piece("小米赢在周转快。", title="王兴的十年")) and named(piece("小米赢在周转快。", heading="王兴"))
    assert not named(piece("小米赢在周转快。")) and not named(piece("王兴兴说小米也做机器人。"))
    assert names_him(replace(query, raw="王兴为什么投小米")) is None
    assert names_him(replace(query, raw="怎么看小米", terms=query.terms[1:])) is None


def test_a_name_inside_another_persons_name_is_not_that_person():
    """搜「王兴」，第一条是宇树的「王兴兴」。"""
    from researchlib.retrieval import Term, _counters

    def said(term, text):
        return [count(text, text.lower()) for _form, count in _counters(term)]

    person = Term("王兴", "word", 0, forms=["王兴"], person=True)
    assert said(person, "王兴兴在宇树做机器人，王兴兴不缺订单。") == [0]
    assert said(person, "王兴说外卖要打十年，王兴兴做的是机器人。") == [1]
    # 引号里的照字面数。
    assert said(replace(person, person=False), "王兴兴在宇树做机器人。") == [1]
