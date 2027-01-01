"""夜里更新「主要论点」：模型交回来的几条怎么叠到上次的上面（``theses.merged``）。"""

from researchlib import theses

OLD = [
    {"title": "王府酱油靠老客户就能涨价", "judgment": "老客户不换牌子，涨价没人走", "mechanism": "口味难换",
     "changes": "", "disagreement": "", "for": [1, 2, 3], "against": [4], "mixed": []},
    {"title": "门店越开越密", "judgment": "同一条街开三家，运货便宜", "mechanism": "", "changes": "",
     "disagreement": "", "for": [5, 6], "against": [], "mixed": []},
]


def _cited(**sides) -> list[dict]:
    return [{"id": f"v{ref}", "side": side} for side, refs in sides.items() for ref in refs]


def test_the_other_side_of_an_old_claim_is_not_a_second_claim():
    """把上次一条反过来又写一条的，不另加，新观点算那一条的另一边。"""
    mirrored = {"title": "王府酱油涨价会丢客户", "judgment": "涨价以后老客户也换牌子",
                "sources": _cited(oppose=[1, 2], support=[4, 11, 12])}
    price, shops = theses.merged(OLD, [mirrored], {11, 12})
    assert (price["title"], price["for"], price["against"]) == (OLD[0]["title"], [1, 2, 3], [11, 12, 4])
    assert shops == OLD[1]


def test_a_new_claim_needs_two_new_articles():
    once = {"title": "王府酱油开始卖醋", "judgment": "醋卖得比酱油快", "sources": _cited(support=[2, 11])}
    assert theses.merged(OLD, [once], {11, 12}) == OLD
    twice = once | {"sources": _cited(support=[2, 11, 12])}
    assert theses.merged(OLD, [twice], {11, 12}) == [*OLD, twice]


def test_a_claim_sharing_articles_on_the_same_side_is_its_own():
    """都引着同几篇、站的边也一样的是另一件事，照样单独成一条。"""
    vinegar = {"title": "王府酱油开始卖醋", "judgment": "醋卖得比酱油快", "sources": _cited(support=[1, 2, 11, 12])}
    assert theses.merged(OLD, [vinegar], {11, 12}) == [*OLD, vinegar]


def test_nothing_is_rewritten_without_a_new_article():
    reworded = {"no": 1, "judgment": "老客户认口味，涨价没人走", "sources": _cited(support=[1, 2])}
    assert theses.merged(OLD, [reworded], {11, 12}) == OLD


def _view(ref: int, author: str, judgment: str) -> dict:
    return {"article_id": ref, "date": "2026-12-01", "author": author, "stance": "positive", "judgment": judgment,
            "mechanism": "", "quote": judgment, "angles": [], "title": f"随手记 {ref}"}


def test_a_company_with_many_judgments_shows_seven_claims_and_has_room_for_one_more():
    """判断上千条的公司，补上早一点的题目以后有七条；都摆，还加得进一条。告诉模型的上限和这里用的是同一个数。"""
    goods = ["酱油", "香醋", "豆瓣", "腐乳", "辣酱", "蚝油", "料酒", "芝麻", "花椒"]
    views = [_view(10 * at + who, author, f"王府的{good}{said}") for at, good in enumerate(goods, 1)
             for who, (author, said) in enumerate([("王小明", "涨价没人走"), ("李四", "比隔壁贵两成照样卖得动")])]
    items = [{"title": f"王府的{good}卖得贵", "judgment": f"{good}涨价没人走",
              "sources": _cited(support=[10 * at, 10 * at + 1])} for at, good in enumerate(goods, 1)]
    shown = [one["title"] for one in theses.validate_theses(items, views)]
    assert shown == [one["title"] for one in items[:8]]
    assert f"最多 {len(shown)} 条" in theses.UPDATE


def test_the_one_named_in_the_disagreement_stays():
    """分歧里点了名的，判断的字和论点对不上也留着：拿掉了，那句分歧就只剩一边。"""
    views = [
        _view(1, "王小明", "老客户不换牌子，涨价没人走"),
        _view(2, "李四", "涨价以后老客户没有走，利润多了"),
        _view(3, "赵六", "隔壁新开的铺子便宜两成，街坊都过去了"),
    ]
    item = {"title": "王府酱油靠老客户就能涨价", "judgment": "老客户不换牌子，涨价没人走",
            "disagreement": "v1 认为涨价没人走，因为老客户认口味；v3 认为会走，因为隔壁便宜两成",
            "sources": _cited(support=[1, 2], oppose=[3])}
    [found] = theses.validate_theses([item], views)
    assert (found["for"], found["against"]) == ([1, 2], [3]) and found["disagreement"] == item["disagreement"]
    # 那篇主要在讲别的，原话对不上就不摆，只写着公司名的也不算对上；另外挑过一句正好在说这件事的，摆挑的。
    assert [line[:2] for line in found["evidence"]] == ["v1", "v2"]
    item["title"] = "Wangfu 的酱油靠老客户就能涨价"
    views[2]["quote"] = "Wangfu 隔壁新开的铺子便宜两成"
    [found] = theses.validate_theses([item], views, "Wangfu")
    assert [line[:2] for line in found["evidence"]] == ["v1", "v2"] and found["against"] == [3]
    [found] = theses.validate_theses([item | {"said": {"3": ["涨价的铺子留不住街坊", ""]}}], views)
    assert "v3：涨价的铺子留不住街坊" in found["evidence"]
    [found] = theses.validate_theses([item | {"disagreement": ""}], views)
    assert found["against"] == []


def test_what_the_company_announced_corrects_a_claim_without_a_new_article():
    """给模型看过公司自己登的，才许它不引新观点就改；只动判断和「怎么变的」，两样要一起交，不能另加一条。"""
    fixed = {"no": 1, "company": True, "mechanism": "换个理由", "judgment": "2026 年 11 月起酱油涨到 20 元",
             "changes": "王府 2026 年 11 月公告写从 15 元涨到 20 元", "disagreement": "v1 认为太贵"}
    first, *rest = theses.merged(OLD, [fixed], {11, 12}, told=True)
    assert (first["judgment"], first["changes"]) == (fixed["judgment"], fixed["changes"])
    assert {**first, "judgment": 0, "changes": 0} == {**OLD[0], "judgment": 0, "changes": 0} and rest == OLD[1:]
    titled, *_rest = theses.merged(OLD, [{**fixed, "title": "王府酱油涨到 20 元"}], set(), told=True)
    assert titled == {**first, "title": "王府酱油涨到 20 元"}  # 标题跟着不对了的
    half, unmarked, added = {**fixed, "changes": ""}, {**fixed, "company": None}, {**fixed, "no": None}
    assert theses.merged(OLD, [half, unmarked, added], {11, 12}, told=True) == OLD
    assert theses.merged(OLD, [fixed], {11, 12}) == OLD  # 没给它看过公司登的
