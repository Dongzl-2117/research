"""论点的出处：最该列的那一篇要在（``theses.validate_theses``）。"""

from researchlib import theses


def _view(ref: int, author: str, judgment: str, quote: str = "", date: str = "2026-12-01") -> dict:
    return {"article_id": ref, "date": date, "author": author, "stance": "positive", "judgment": judgment,
            "mechanism": "", "quote": quote or judgment, "angles": [], "title": f"随手记 {ref}"}


def _cited(**sides) -> list[dict]:
    return [{"id": f"v{ref}", "side": side} for side, refs in sides.items() for ref in refs]


def test_a_cited_copy_counts_as_the_copy_that_is_kept():
    """同一篇公众号和星球各收一份，只留一份；模型引的是收起来的那份，出处写留着的，不当成没有这一篇。"""
    told = "王府酱油的份额从六成四掉到五成五，三家超市自己做酱油抢走的"
    views = [
        _view(41, "王小明", told),
        _view(42, "王小明", told),
        _view(43, "李四", "超市自己做的酱油便宜，王府酱油的份额守不住"),
        _view(44, "赵六", "老街坊还是认王府酱油，份额掉不了多少"),
    ]
    item = {"title": "王府酱油的份额被超市自己做的酱油抢走", "judgment": "王府酱油的份额掉到五成五",
            "changes": "王小明 2026 年说掉到五成五（v42）",
            "disagreement": "v42 认为守不住；v44 认为掉不了多少，因为老街坊认它",
            "sources": _cited(support=[43, 42], oppose=[44]), "said": {"42": ["从六成四掉到五成五", ""]}}
    [found] = theses.validate_theses([item], views)
    assert (found["for"], found["against"]) == ([43, 41], [44])
    assert "v41：从六成四掉到五成五" in found["evidence"]
    assert found["changes"].endswith("（v41）") and found["disagreement"].startswith("v41 认为")
    # 两份都引了的只算一篇，站哪边、摆哪句照留着的那份。
    twice = {"sources": _cited(oppose=[42, 44], support=[43, 41]),
             "said": {"41": ["三家超市自己做酱油抢走的", ""], "42": ["从六成四掉到五成五", ""]}}
    [both] = theses.validate_theses([item | twice], views)
    assert (both["for"], both["against"]) == ([41, 43], [44]) and both["said"].keys() == {"41"}
    assert "v41：三家超市自己做酱油抢走的" in both["evidence"]
    # 存下来的（编号分在三边里）也一样换，换过的再校验一遍不变。
    [again] = theses.validate_theses([found], views)
    assert again == found
    stored = found | {"for": [43, 42], "said": {"42": found["said"]["41"]}, "changes": item["changes"]}
    assert theses.validate_theses([stored], views) == [found]


def test_a_claim_keeps_the_articles_closest_to_it():
    """一篇讲到两件事：对另一条更贴，对这一条也是最贴的，两条底下都列。不是最贴的才让给另一条。"""
    views = [
        _view(1, "王小明", "王府酱油涨了价；同一条街开三家店，送货一趟全送到，运费省一半"),
        _view(2, "李四", "王府酱油涨价，走的人不多"),
        _view(3, "赵六", "王府酱油又涨价了，店里照样排队，涨价没人走"),
        _view(4, "孙七", "王府酱油涨价没人走，隔壁跟着涨价"),
        _view(5, "周八", "同一条街开三家店，送货省事"),
        _view(6, "吴九", "三家店开在同一条街，运费省"),
    ]
    price = {"title": "王府酱油涨价没人走", "sources": _cited(support=[1, 2, 3, 4])}
    shops = {"title": "同一条街开三家店，送货一趟全送到", "judgment": "三家店挨着，运费省一半",
             "sources": _cited(support=[1, 5, 6])}
    found = {one["title"]: one["for"] for one in theses.validate_theses([price, shops], views)}
    assert found[shops["title"]] == [1, 5, 6] and found[price["title"]] == [2, 3, 4]
    # 3、4 不在，1 就是最贴的两篇之一：留着。
    price["sources"] = _cited(support=[1, 2])
    found = {one["title"]: one["for"] for one in theses.validate_theses([price, shops], views)}
    assert found[price["title"]] == [1, 2] and found[shops["title"]] == [1, 5, 6]


def test_quoting_oneself_years_later_is_another_article():
    """隔了几年又写一篇、引了自己以前的一句，是两篇，都列；那句话底下只摆一次。前后几天发的才是同一篇收了两份。"""
    line = "酱油卖的是老街坊的口味，换个牌子一家人都吃不惯"
    views = [
        _view(61, "王小明", "王府酱油涨价没人走，老街坊认口味", line, "2016-05-06"),
        _view(62, "王小明", "十年过去，王府酱油涨价还是没人走，老街坊认口味", line, "2026-02-10"),
        _view(63, "王小明", "王府酱油涨价还是没人走，老街坊的孩子也认口味", line, "2026-02-12"),
        _view(64, "李四", "王府酱油涨价没人走", date="2026-03-01"),
    ]
    item = {"title": "王府酱油涨价没人走", "judgment": "老街坊认口味，涨价没人走",
            "sources": _cited(support=[61, 62, 63, 64])}
    [found] = theses.validate_theses([item], views)
    assert found["for"] == [61, 62, 64]
    assert found["evidence"] == [f"v61：{line}", "v64：王府酱油涨价没人走"]
    # 判断和原话都一字不差的，隔多久都是同一篇：登过一次，又收进合集。
    again = [*views[:1], views[0] | {"article_id": 65, "date": "2018-01-09"}, views[3]]
    [found] = theses.validate_theses([item | {"sources": _cited(support=[65, 64])}], again)
    assert found["for"] == [61, 64]
