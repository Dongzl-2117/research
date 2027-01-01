"""公司财报和作者的文章一起搜：财报进得来，但不挤掉文章，也不改文章之间的先后。公司、作者和数字都是编的。"""

from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from researchlib import retrieval
from researchlib.filings import has_sentence, title_parts
from researchlib.retrieval import (
    Budget,
    Passage,
    Query,
    ScoreContext,
    Term,
    _annual_too,
    _apart,
    _in_america,
    _latest_few,
    _past_threshold,
    _scores_apart,
    _sections,
    _views_only,
    filing_factor,
    fuse_semantic,
    hold_back,
    official_ids,
    score_rows,
    select,
)
from researchlib.web.queries import Scope

SHANGHAI = ZoneInfo("Asia/Shanghai")
SOURCES = {"notes": SimpleNamespace(id="notes", kind="wechat_mp", author="王小明"),
           "filings": SimpleNamespace(id="filings", kind="filing", author="公司财报")}
OFFICIAL = frozenset({"filings"})
QUERY = Query(raw="", terms=[], companies=[], authors=[], excludes=[], pairs=[], years=[], recent=False, overview=False,
              timeline=False, author_intent=False)
ASKED = replace(QUERY, companies=[{"id": 1, "name_zh": "甲公司"}])


def passage(article_id, score, source="notes", *, coverage=1.0, semantic=0.0, measured=False):
    body = f"第{article_id}篇：" + "".join(chr(0x4E00 + (article_id * 7919 + n * 104729) % 20000) for n in range(80))
    return Passage(article_id=article_id, ord=0, heading="", body=body, title="", source_id=source,
                   published_at=datetime(2026, 6, 1, tzinfo=SHANGHAI), score=score, coverage=coverage,
                   semantic=semantic, measured=measured)


def test_official_sources_are_told_by_kind():
    assert official_ids(SOURCES.values()) == OFFICIAL


def test_the_model_gets_at_most_a_fifth_filings_when_no_company_is_named():
    filings = [passage(100 + n, 50 - n, "filings") for n in range(20)]
    notes = [passage(n, 20 - n * 0.5) for n in range(1, 21)]
    budget = Budget(10, 100000, 2)
    picked = select(filings + notes, QUERY, budget, SOURCES)
    assert [p.source_id for p in picked].count("filings") == 2 and len(picked) == 10
    # 点了公司的多半要它的数，最多一半。
    picked = select(filings + notes, ASKED, budget, SOURCES)
    assert [p.source_id for p in picked].count("filings") == 5 and len(picked) == 10
    picked = select(filings + notes, QUERY, budget, SOURCES, scope=Scope(company_id=1))
    assert [p.source_id for p in picked].count("filings") == 5


def test_reading_only_filings_has_no_limit():
    filings = [passage(100 + n, 50 - n, "filings") for n in range(20)]
    assert len(select(filings, QUERY, Budget(10, 100000, 2), SOURCES)) == 10


def test_a_strong_filing_does_not_push_articles_under_the_threshold():
    notes = [passage(1, 10.0), passage(2, 4.0), passage(3, 2.0, coverage=0.4)]
    filings = [passage(100 + n, 90 - n, "filings") for n in range(12)]
    alone = _past_threshold(notes, 0.12, 10, OFFICIAL)
    ranked = sorted(notes + filings, key=lambda p: p.score, reverse=True)
    together = _past_threshold(ranked, 0.12, 10, OFFICIAL)
    assert [p.article_id for p in together if p.source_id == "notes"] == [p.article_id for p in alone] == [1, 2, 3]
    assert [p.article_id for p in together if p.source_id == "filings"] == list(range(100, 112))


def test_a_weak_filing_still_has_to_clear_the_best_article():
    ranked = [passage(1, 50.0), passage(2, 40.0), passage(100, 5.0, "filings"), passage(101, 7.0, "filings")]
    ranked.sort(key=lambda p: p.score, reverse=True)
    assert [p.article_id for p in _past_threshold(ranked, 0.12, 10, OFFICIAL)] == [1, 2, 101]


def test_articles_are_measured_against_articles_only():
    sims = {(1, 0): 0.60, (2, 0): 0.55, (3, 0): 0.45, (100, 0): 0.90, (101, 0): 0.80}
    alone = _scores_apart({key: sim for key, sim in sims.items() if key[0] < 100}, set())
    together = _scores_apart(sims, {(100, 0), (101, 0)})
    assert {key: together[key] for key in alone} == alone and alone[(2, 0)] == pytest.approx(1.0)
    assert together[(100, 0)] == 1.0
    # 财报和全部一起比：离问题远的财报不会因为财报里数它最近就拿高分。
    far = _scores_apart({(1, 0): 0.90, (2, 0): 0.88, (100, 0): 0.40}, {(100, 0)})
    assert far[(100, 0)] == 0.0


def test_article_scores_do_not_move_when_a_filing_scores_higher():
    def notes():
        return [passage(1, 10.0, semantic=0.2), passage(2, 6.0, semantic=1.0)]

    alone = {p.article_id: p.score for p in fuse_semantic(notes(), [1.0, 1.0], OFFICIAL)}
    mixed = fuse_semantic([*notes(), passage(100, 40.0, "filings", semantic=1.0)], [1.0, 1.0, 1.0], OFFICIAL)
    assert {p.article_id: p.score for p in mixed if p.source_id == "notes"} == alone
    assert mixed[-1].score > max(alone.values())
    only = fuse_semantic([passage(100, 40.0, "filings", semantic=1.0)], [1.0], OFFICIAL)
    assert only[0].score == 40.0


def test_articles_and_filings_look_for_candidates_apart():
    both = Scope(source_ids=["notes", "filings"], company_id=3)
    assert [part.source_ids for part in _apart(both, OFFICIAL)] == [["notes"], ["filings"]]
    assert all(part.company_id == 3 for part in _apart(both, OFFICIAL))
    for one in (Scope(source_ids=["notes"]), Scope(source_ids=["filings"]), replace(both, article_id=7)):
        assert _apart(one, OFFICIAL) == [one]


def test_filings_never_ask_for_more_candidates_than_they_can_use(monkeypatch):
    """检索页一次取 2,000 块文章，财报最多占一半，每一路 240 块足够；取多了只是白打分。"""
    asked = {}
    monkeypatch.setattr(
        retrieval, "_candidates",
        lambda _conn, _query, scope, **limits: asked.update({scope.source_ids[0]: limits}) or [])
    monkeypatch.setattr(retrieval, "_filed_lately", lambda _conn, _query, _scope, parts: parts)
    both = Scope(source_ids=["notes", "filings"])
    retrieval._candidates_apart(None, ASKED, both, OFFICIAL, limit=2000, enough=2000)
    assert asked == {"notes": {"limit": 2000, "enough": 2000}, "filings": {"limit": 240, "enough": 150}}
    retrieval._candidates_apart(None, ASKED, both, OFFICIAL, limit=640, enough=480)
    assert asked == {"notes": {"limit": 640, "enough": 480}, "filings": {"limit": 160, "enough": 120}}


def test_extra_filings_move_down_the_page_and_none_is_lost():
    items = [passage(100 + n, 90 - n, "filings") for n in range(6)] + [passage(n, 50 - n) for n in range(1, 21)]
    listed = hold_back(items, OFFICIAL, 0.2)
    places = [place for place, item in enumerate(listed) if item.source_id == "filings"]
    assert places == [0, 5, 10, 15, 20, 25]
    assert [i.article_id for i in listed if i.source_id == "filings"] == [100, 101, 102, 103, 104, 105]
    assert [i.article_id for i in listed if i.source_id == "notes"] == list(range(1, 21))
    # 本来就靠后、没超过两成的，一条不动；全是财报或没有财报时也不动。
    calm = [passage(1, 9), passage(2, 8), passage(100, 7, "filings"), passage(3, 6)]
    assert hold_back(calm, OFFICIAL, 0.2) == calm
    assert hold_back(items[:6], OFFICIAL, 0.2) == items[:6]
    assert hold_back(items[6:], OFFICIAL, 0.2) == items[6:]


def test_questions_about_views_do_not_look_in_filings():
    scope = Scope(source_ids=["notes", "filings"])
    assert _views_only(scope, replace(ASKED, overview=True), OFFICIAL).source_ids == ["notes"]
    assert _views_only(scope, replace(ASKED, author_intent=True), OFFICIAL).source_ids == ["notes"]
    assert _views_only(scope, ASKED, OFFICIAL) is scope
    # 「怎么判断一家公司」整句照意思找，问的是道理。公司页上这么问，问的是这一家，它的财报照找。
    whole, on_page = replace(ASKED, whole=True), replace(scope, company_id=3)
    assert _views_only(scope, whole, OFFICIAL).source_ids == ["notes"]
    assert _views_only(on_page, whole, OFFICIAL) is on_page
    # 读者只选了财报，或者打开了一份财报在里面找。
    for chosen in (Scope(source_ids=["filings"]), replace(scope, article_id=7)):
        assert _views_only(chosen, replace(ASKED, overview=True), OFFICIAL) is chosen


@pytest.mark.parametrize(("title", "parts"), [
    ("泡泡玛特2025年全年业绩公告", ("泡泡玛特", (2025,))),
    ("贵州茅台2026年第三季度报告", ("贵州茅台", (2026,))),
    ("阿里巴巴截至2026年9月底的季度及半年业绩公告", ("阿里巴巴", (2026,))),
    ("阿里巴巴2026财年业绩公告", ("阿里巴巴", (2026,))),
    ("苹果2026财年第三季度报告（截至2026年6月）", ("苹果", (2026,))),
    ("微软2027财年第一季度报告（截至2026年9月）", ("微软", (2027, 2026))),
    ("Meta 2026年第三季度报告", ("Meta", (2026,))),
    ("随便一篇文章", None),
    ("", None),
])
def test_a_filing_title_says_whose_and_which_year(title, parts):
    assert title_parts(title) == parts


def test_the_newest_filing_of_a_company_comes_first():
    now, before = datetime(2026, 8, 20, tzinfo=SHANGHAI), datetime(2024, 8, 20, tzinfo=SHANGHAI)
    said = "存货周转天数从 123 天增加到 201 天。"
    assert filing_factor(ASKED, said, now, now, tables=True) == 1.0
    assert 0.6 < filing_factor(ASKED, said, before, now, tables=True) < 0.7
    # 问了哪一年、问来龙去脉的，旧的不压。
    assert filing_factor(replace(ASKED, years=[2024]), said, before, now, tables=True) == 1.0
    assert filing_factor(replace(ASKED, timeline=True), said, before, now, tables=True) == 1.0


def test_a_bare_table_counts_half_when_a_figure_is_no_answer():
    """没点公司的、问为什么的。"""
    day = datetime(2026, 8, 20, tzinfo=SHANGHAI)
    table = "〔第 9 页〕\n（人民币千元）\n原材料：期初余额 360,585；期末余额 644,898"
    assert filing_factor(QUERY, table, day, day, tables=False) == 0.5
    assert filing_factor(ASKED, table, day, day, tables=True) == 1.0
    assert filing_factor(QUERY, table + "\n跌价主要因为部分车型降价。", day, day, tables=False) == 1.0
    # A 股利润表底下照例写着的一句，不算说明。
    boiler = "\n本期发生同一控制下企业合并的，被合并方在合并前实现的净利润为：0元，上期为：0元。"
    assert filing_factor(QUERY, table + boiler, day, day, tables=False) == 0.5


@pytest.mark.parametrize(("body", "expected"), [
    ("〔第 9 页〕\n（人民币千元）\n原材料：期初余额 360,585；期末余额 644,898", False),
    ("〔第 9 页〕\n跌价主要因为部分车型降价。", True),
    ("〔第 1 页〕\n（In millions〔百万美元〕）\nTotal net sales〔净销售收入合计〕：2026年 5,900；2025年 5,263", False),
    ("（In millions〔百万美元〕）\nInventories〔存货〕：2026年 718\n"
     "Inventories fell because the new phones sold well.", True),
    ("Phones\nWearables, Home and Accessories\nU.S. dollars", False),
])
def test_a_table_or_a_passage_with_sentences(body, expected):
    assert has_sentence(body) is expected


def test_one_sentence_with_the_figure_is_not_marked_down_for_being_short():
    """「本公司收入从……增长到……」就是答案。没写数的短句、作者的一句话帖子照旧按字数打折。"""
    context = ScoreContext(300, [], [], {}, as_of=datetime(2026, 12, 1, tzinfo=SHANGHAI))
    query = replace(QUERY, terms=[Term("收入", "word", 0, forms=["收入"], weight=1.0, idf=1.0)])

    def scores(body):
        rows = [dict(article_id=article_id, ord=0, heading="", title="甲公司2026年中期业绩公告", source_id=source,
                     published_at=None, lang="", body=f"〔第 24 页〕\n{body}")
                for article_id, source in ((1, "notes"), (100, "filings"))]
        found = {p.source_id: p.score for p in score_rows(
            None, query, rows, scope=Scope(), context=context, company_rows=[], official=OFFICIAL)}
        return found["filings"] / found["notes"]

    assert scores("本公司收入从2025年上半年的人民币138.8百万元增长到人民币171.7百万元，同比增长23.7%。") > 1.5
    assert scores("本公司收入于客户取得商品控制权时确认，不包含代第三方收取的款项。") == pytest.approx(1.0)


def test_the_latest_annual_report_is_always_read():
    """公司怎么赚钱、有什么风险，写得全的是年报。它前面隔着四份季报、半年报也算上，一共还是四份。"""
    titles = ["青石咖啡2026年第三季度报告", "青石咖啡2026年半年度报告", "青石咖啡2026年第一季度报告",
              "青石咖啡2025年第三季度报告", "青石咖啡2025年年度报告", "青石咖啡2024年年度报告"]
    articles = [{"id": at, "title": title} for at, title in enumerate(titles)]
    assert [article["id"] for article in _annual_too(articles)] == [0, 1, 2, 4]
    assert [article["id"] for article in _annual_too(articles[2:])] == [2, 3, 4, 5]
    assert [article["id"] for article in _annual_too(articles[:3])] == [0, 1, 2]
    # 两家的，一家两份，各有各的年报。
    other = [{"id": 10 + at, "title": title.replace("青石", "绿叶")} for at, title in enumerate(titles[:5])]
    assert [article["id"] for article in _annual_too([*articles, *other])] == [0, 4, 10, 14]
    assert _annual_too([]) == []
    # 年报里挑出来的那几章、招股书不算一份财报（retrieval.TOLD_IN 另外读）。
    papers = [{"id": 20 + at, "title": title} for at, title in enumerate((
        "青石咖啡年报（2025年）", "青石咖啡招股书（2020年12月）", "青石咖啡投资者问答（2026年10月20日）"))]
    assert [article["id"] for article in _annual_too([*papers, *articles])] == [0, 1, 2, 4]


def test_announcements_do_not_take_the_place_of_reports():
    """公告几百个字一份，三季报、中报旁边各有一份：最近四份财报照读，夹在中间的公告跟着读。"""
    titles = ["青石咖啡公告（2026年10月20日，前九个月运营数据）", "青石咖啡2026年第三季度报告",
              "青石咖啡公告（2026年8月12日，回购股份）", "青石咖啡2026年半年度报告", "青石咖啡2026年第一季度报告",
              "青石咖啡2025年年度报告", "青石咖啡公告（2026年1月9日，开出新店）", "青石咖啡2025年第三季度报告"]
    articles = [{"id": at, "title": title} for at, title in enumerate(titles)]
    assert [article["id"] for article in _latest_few(articles)] == [0, 1, 2, 3, 4, 5, 6]
    assert [article["id"] for article in _latest_few(articles[3:5])] == [3, 4] and _latest_few([]) == []


def test_the_american_side_of_a_product_does_not_come_first():
    """中文读者问「山姆一年赚多少」，沃尔玛年报里那一行只是山姆在美国的：摆，跟在作者后面。"""
    def told(heading: str, text: str) -> SimpleNamespace:
        return SimpleNamespace(heading=heading, text=text)

    there = told("Results", "Net sales for the Sam's Club U.S. segment increased 3.1%.")
    assert _in_america(there, "山姆一年赚多少") and _in_america(told("Sam's Club U.S. Segment", "3.1%"), "山姆收入")
    assert not _in_america(there, "山姆在美国一年赚多少")
    assert not _in_america(told("Results", "Membership income from Sam's Club China grew."), "山姆一年赚多少")
    assert not _in_america(there, "沃尔玛一年赚多少")


def test_passages_from_different_sections_say_which():
    """「若违反相关规定，可能会产生不利影响」，不写在哪一条底下就不知道是哪一种风险。"""
    risks = "经营讨论 › 四、可能面对的风险"
    paths = [[*risks.split(" › "), name] for name in ("1、价格风险", "1、价格风险", "2、合规风险")]
    assert _sections(paths) == (risks, ["1、价格风险", "", "2、合规风险"])
    assert _sections(paths[:2]) == (f"{risks} › 1、价格风险", ["", ""])
    # 最后一级都叫一样的名字，写分得开的那一级；最后一级重了名、上一级不同的，两级都写。
    apart = [name.split(" › ") for name in ("业务介绍 › 门店 › Competition", "业务介绍 › 外卖 › Competition")]
    assert _sections(apart) == ("业务介绍", ["门店", "外卖"])
    twice = [["业务介绍", *names] for names in (("门店", "对手"), ("外卖", "对手"), ("外卖", "风险"))]
    assert _sections(twice) == ("业务介绍", ["门店 › 对手", "外卖 › 对手", "外卖 › 风险"])


def test_where_the_money_came_from_years_ago_is_not_told_as_now(monkeypatch):
    """最近的几份没分开讲收入，往前翻只翻一年多：三年前的收入构成答不了现在怎么赚钱。"""
    def report(id_: int, title: str, day: datetime) -> dict:
        return {"id": id_, "title": title, "published_at": day}

    def told(*reports: dict) -> list[int]:
        return [found[0] for found in retrieval._money_from(None, reports)]

    now = report(1, "示例玩具2026年第三季度业绩公告", datetime(2026, 11, 1, tzinfo=UTC))
    year = report(2, "示例玩具2025年年度报告", datetime(2026, 3, 20, tzinfo=UTC))
    old = report(3, "示例玩具2023年年度报告", datetime(2024, 3, 20, tzinfo=UTC))
    split = {2, 3}
    monkeypatch.setattr(retrieval.books, "load", lambda _conn, article_ids: [
        SimpleNamespace(id=id_, split=lambda _kind, id_=id_: id_ in split) for id_ in article_ids])
    monkeypatch.setattr(retrieval.mix, "tells", lambda found, asked: found)
    monkeypatch.setattr(retrieval.mix, "told", lambda rows, _split: rows)
    monkeypatch.setattr(retrieval, "_chunks_of", lambda _conn, articles: {one["id"]: [one["id"]] for one in articles})
    monkeypatch.setattr(retrieval, "_from_sections", lambda rows, _told, table: rows)
    assert told(now, year, old) == [2]
    split.remove(2)
    assert told(now, year, old) == []
    assert told(old) == [3]  # 点明了 2023 年的，只剩那一份
