import pytest

from researchlib.claims import is_hedge, reversed_trend_title, source_quote
from researchlib.company_candidates import candidates
from researchlib.company_seed import SEEDS
from researchlib.mentions import CompanyMatcher, mentions_for_document
from researchlib.theses import validate_theses


def test_source_quote_preserves_financial_values_and_returns_source_spelling():
    for source, quote in [
        ("净利润同比增长-1.5%。", "净利润同比增长15%"),
        ("净利润同比变化-15%。", "净利润同比变化+15%"),
        ("上期毛利率为25%。", "上期毛利率为2.5%"),
        ("预计销售额为$100万。", "预计销售额为€100万"),
        ("模型规模为1 23亿。", "模型规模为123亿"),
        ("利润上升15.3%。", "利润上升15"),
        ("−15%的公司占多数。", "15%的公司占多数"),
    ]:
        assert source_quote(source, quote) == ""
    source = "原文：净利率为－１．５％，\n库存增加。"
    assert source_quote(source, "净利率为-1.5%，库存增加。") == source[3:]


def test_quote_can_start_with_a_number_after_clause_punctuation():
    quote = "12.5%的增长来自海外。"
    assert source_quote("公司披露，" + quote, quote) == quote
    english = "12.5% came from overseas."
    assert source_quote("Margins rose. " + english, english) == english
    assert source_quote("Margins rose.\n" + english, english) == english

    for prefix in ("1", "1,", "1，", "1.", ".", ".\u200b", "−", "$", "≤"):
        assert source_quote(prefix + "125万元来自海外。", "125万元来自海外。") == ""


def test_opposed_views_and_fabricated_evidence_do_not_change_into_consensus():
    yes = "公司毛利率将上升"
    no = "公司毛利率将下降"
    views = [
        dict(article_id=1, author="甲", judgment=yes, quote=yes + "，有望恢复增长。", stance="positive"),
        dict(article_id=2, author="乙", judgment=no, quote="原材料涨价使" + no + "。", stance="negative"),
    ]
    raw = [{"title": yes, "sources": [{"id": "v1", "side": "support"}, {"id": "v2", "side": "oppose"}],
            "evidence": ["v1：公司毛利率将上升99%，明年利润翻十倍。"]}]
    saved = validate_theses(raw, views)[0]
    assert saved["for"] == [1] and saved["against"] == [2]
    assert saved["evidence"] == ["v1：" + views[0]["quote"], "v2：" + views[1]["quote"]]
    assert "99%" not in str(saved["evidence"])


def test_english_quotes_fill_the_empty_places_through_their_chinese():
    """英文原话和中文的论点没有共同的字：照它的中文对，只补摆不满的地方，不挤掉本来就对得上的。"""
    title = "会员费让仓储店能按进价卖货"
    english = "Membership fees pay the overhead."
    chinese = "会员费付掉了日常开支，仓储店因此能按进价卖货。"

    def view(number, **more):
        base = dict(article_id=number, author=f"作者{number}", judgment=f"仓储店靠会员费赚钱，按进价卖货 {number}",
                    quote=f"会员费是仓储店的利润，货按进价卖 {number}", stance="positive")
        return {**base, **more}

    def lines(views):
        raw = [{"title": title, "sources": [{"id": f"v{one['article_id']}", "side": "support"} for one in views]}]
        saved = validate_theses(raw, views, "虚构仓储店")[0]
        return list(zip(saved["evidence"], saved["evidence_zh"], strict=True))

    mixed = [view(1, quote=english, quote_zh=chinese), view(2), view(3, quote="It is a store."),
             view(4, quote="This is the core.", quote_zh="这就是仓储店的核心优势。")]
    # 对得上的在前；没有中文的、中文里只碰巧有一个词的，不摆。
    assert lines(mixed) == [("v2：会员费是仓储店的利润，货按进价卖 2", ""), (f"v1：{english}", chinese)]
    full = [view(1, quote=english, quote_zh=chinese), *(view(number) for number in range(2, 9))]
    assert [line[:3] for line, _ in lines(full)] == ["v2：", "v3：", "v4：", "v5：", "v6：", "v7："]


def test_a_disagreement_shows_the_words_of_both_sides():
    """认同的一多，六个位置就占满了，点开看不到不同意的那位怎么说：写了分歧的给另一边留位置，点了名的在前。"""
    title = "会员费让仓储店能按进价卖货"

    def view(number, quote=""):
        shop = "甲乙丙丁戊己庚辛壬癸子丑"[number]
        return dict(article_id=number, author=f"作者{number}", judgment=f"{shop}店靠会员费赚钱，按进价卖货",
                    quote=quote or f"{shop}店的利润是会员费，货按进价卖", stance="positive")

    def shown(against, disagreement):
        views = [*(view(number) for number in range(1, 9)), *against]
        raw = [{"title": title, "for": list(range(1, 9)), "against": [one["article_id"] for one in against],
                "disagreement": disagreement}]
        return [line.split("：")[0] for line in validate_theses(raw, views, "虚构仓储店")[0]["evidence"]]

    others = [view(9), view(10, "他们迟早要涨价，这一点谁都躲不开。"), view(11)]
    # 10 的原话和论点一个词都对不上，分歧里点了它的名，照摆，排在这一边的头一个；认同的一边点了名的 7 也提前。
    assert shown(others, "v7认为进价够低，v10认为迟早要涨价") == ["v7", "v1", "v2", "v3", "v10", "v9"]
    assert shown(others[1:2], "v1认为进价够低，v10认为迟早要涨价") == ["v1", "v2", "v3", "v4", "v5", "v10"]
    # 没写分歧的照旧：认同的在前，摆满为止。
    assert shown(others, "") == ["v1", "v2", "v3", "v4", "v5", "v6"]


def test_company_symbol_aliases_and_unreviewed_candidates_remain_separate():
    companies = [dict(seed._asdict(), id=i) for i, seed in enumerate(SEEDS)]
    matcher = CompanyMatcher(companies)
    for symbol, name in (("700.HK", "腾讯"), ("01211.HK", "比亚迪"), ("9926.HK", "康方生物"),
                         ("Akeso Biopharma", "康方生物"), ("GOOG", "谷歌")):
        matches = mentions_for_document(matcher, symbol, "")
        assert [SEEDS[index].name_zh for index, *_ in matches] == [name]
    assert not mentions_for_document(matcher, "增长 9926 或 700 元", "")
    rows = [dict(id=1, title="合成企业 3456.HK", body_text="03456.HK 09926.HK", source_id="s1"),
            dict(id=2, title="合成企业公告", body_text="3456.HK", source_id="s2")]
    items = candidates(rows, companies, ["合成企业", "腾讯"])
    assert {item["candidate"] for item in items} == {"03456.HK", "合成企业"}
    assert all(item["articles"] == 2 and item["sources"] == ["s1", "s2"] for item in items)


def test_opposite_financial_signs_survive_repost_deduplication():
    from researchlib.claims import same_repost

    a = {"judgment": "基于本轮业绩假设，净利润同比变化-15%，属于显著变化。", "quote": "净利润同比变化-15%。"}
    b = {key: value.replace("-15%", "+15%") for key, value in a.items()}
    assert not same_repost(a, b)


def test_literal_version_identifier_in_original_quote_is_not_replaced_with_a_reference():
    from researchlib.company_brief import evidence_lines

    line, = evidence_lines(["v1：本季度 v12 版本的销售额。"], {1: {"article_id": 1, "author": "甲"}})
    assert line["text"] == "本季度 v12 版本的销售额。"


def test_overlapping_opposite_theses_keep_each_authors_actual_side():
    up = "公司毛利率将上升"
    down = "公司毛利率将下降"
    views = [
        dict(article_id=1, author="甲", judgment="预计" + up, quote="产品升级带来溢价，" + up, stance="positive"),
        dict(article_id=2, author="乙", judgment=down, quote="单位采购成本抬高，公司毛利率将下降。", stance="negative"),
        dict(article_id=3, author="丙", judgment="明细显示" + down, quote="新渠道佣金较高，" + down, stance="negative"),
    ]
    candidates = [
        {"title": up, "for": [1], "against": [2]},
        {"title": down, "judgment": "供应商的议价能力上升，" + down, "for": [2, 3], "against": [1]},
    ]
    for order in (candidates, list(reversed(candidates))):
        accepted = validate_theses(order, views)
        assert accepted
        assert {ref for item in accepted for ref in item["sources"]} == {1, 2, 3}
        for item in accepted:
            # 两条论点引的文章重叠、方向相反：不能并成一条，也不能沿用另一条的分边。
            assert item["judgment"].endswith(item["title"])
            assert (item["for"], item["against"]) == (([1], [2]) if item["title"] == up else ([2, 3], [1]))


def test_contrasting_scope_and_conditional_risk_are_kept_in_the_thesis_detail():
    assert reversed_trend_title("公司毛利率将上升", "原料涨价，公司毛利率将下降")
    assert not reversed_trend_title("公司毛利率将上升", "产品升级，公司毛利率将提升")
    assert not reversed_trend_title("上半年毛利率上升", "下半年毛利率下降")
    assert not reversed_trend_title("毛利率上升", "如果材料涨价，毛利率下降")
    assert not reversed_trend_title("毛利率上升", "海外毛利率下降")


@pytest.mark.parametrize(("judgment", "undecided"), [
    ("作者不确定这家店能不能开到第二座城市", True),
    ("第二条产品线能否做成尚不确定", True),
    ("作者最不确定的是对手会不会跟着降价", True),
    ("先观察两个季度再说", True),
    ("缺少第二曲线、接班人存疑，使它长期不确定", False),
    ("扩产要花大钱而且回报不确定，生意质量差", False),
    ("用今天确定的现金流去养不确定的新技术", False),
    ("换了管理层以后不确定性已经降到最低", False),
])
def test_an_uncertain_business_is_still_a_judgment(judgment, undecided):
    assert is_hedge(judgment) is undecided
