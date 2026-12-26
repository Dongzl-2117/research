"""只写「抖音」、没写「字节跳动」的文章：标题里写着、或者通篇在讲，算在讲这家公司；顺带写到的不算。"""

import re

import pytest

from researchlib import company_seed
from researchlib.companies import validate_products
from researchlib.company_seed import PRODUCTS, SEEDS, alias_rules
from researchlib.mentions import (
    DEPTH_PASSING,
    DEPTH_TITLE,
    DEPTH_WHOLE,
    CompanyMatcher,
    article_mention_rows,
    document_mentions,
    mentions_for_document,
)
from researchlib.snippets import mention_spans
from researchlib.web.queries import company_regex

ROWS = [
    {
        "id": number,
        "ticker": seed.ticker,
        "name_zh": seed.name_zh,
        "name_en": seed.name_en,
        "aliases": seed.aliases,
        "alias_rules": alias_rules(seed.name_zh),
    }
    for number, seed in enumerate(SEEDS, start=1)
]
NAMES = {row["id"]: row["name_zh"] for row in ROWS}
MATCHER = CompanyMatcher(ROWS)
FILLER = "这家店开在街角，早上卖豆浆，晚上卖面。\n\n" * 30


def tags(title, body="今天没有别的要说。"):
    """{公司: (深度, 是不是靠产品名)}。"""
    found = document_mentions(MATCHER, title, body)
    return {NAMES[one.company_id]: (one.depth, one.by_product) for one in found}


def test_a_title_that_names_the_product_is_about_the_company():
    assert tags("抖音电商还能长几年") == {"字节跳动": (DEPTH_TITLE, True)}
    assert tags("山姆的会员为什么愿意续费")["沃尔玛"] == (DEPTH_TITLE, True)
    assert tags("TikTok 的广告怎么卖")["字节跳动"] == (DEPTH_TITLE, True)
    # 正文里写到公司名、但只是一带而过的，也是靠产品名才算；原来就在讲它的，升到标题，不算靠产品名。
    assert tags("抖音电商还能长几年", FILLER + "它属于字节跳动。")["字节跳动"] == (DEPTH_TITLE, True)
    throughout = "字节跳动的广告在涨。\n\n字节跳动的利润也在涨。\n\n字节跳动还在投电商。"
    assert tags("季度随记", throughout)["字节跳动"] == (DEPTH_WHOLE, False)
    assert tags("抖音季度随记", throughout)["字节跳动"] == (DEPTH_TITLE, False)


@pytest.mark.parametrize("title", [
    "0.02 复制打开抖音，看看【王小明的作品】", "分享一条今日头条链接", "这个抖音视频链接你看看",  # 分享出来的一条链接
    "外卖市场还有多大 - 今日头条",  # 标题末尾的网站名
    "豆包：这道菜怎么做",  # 贴出来的一段回答
    "预算可灵活调整", "山姆大叔的新关税", "山姆·奥特曼谈算力", "山姆奥特曼谈算力",
    "金元宝还能不能买", "提高德国的关税", "高德纳的预测", "板上钉钉的事", "钉钉子精神", "普通义务教育的学位",
    "奔腾势头不减", "红米饭怎么煮", "夸克网盘分享给你", "丑小天鹅长大了", "玉米家里还有两袋",
])
def test_words_that_only_look_like_a_product_do_not_count(title):
    assert tags(title) == {}


def test_a_product_spoken_of_throughout_counts_and_one_named_in_passing_does_not():
    about = "抖音有流量。\n\n抖音没有骑手。\n\n抖音补贴过。\n\n抖音的商家退了。\n\n抖音又回来了。\n\n美团在旁边看。"
    assert tags("外卖随记", about)["字节跳动"] == (DEPTH_WHOLE, True)
    # 顺带写到两回的不记：八成是在讲别家。
    passing = "美团的骑手最多。\n\n美团的商家最多。\n\n美团不怕抖音。\n\n抖音试过两年。\n\n美团守住了。"
    assert "字节跳动" not in tags("外卖随记", passing)
    # 写到五回，可是文章很长，或者说得更多的是别家：也不记。
    assert "字节跳动" not in tags("外卖随记", FILLER * 3 + "抖音做外卖。" * 5)
    assert "字节跳动" not in tags("外卖随记", "美团守住了。\n\n" * 9 + "抖音做外卖。\n\n" * 5)


def test_names_are_tagged_as_before_and_products_only_add():
    for title, body in [
        ("腾讯的广告", "腾讯的视频号在放量。\n\n美团也在投。"),
        ("Costco 为什么便宜", "开市客靠会员费赚钱。\n\n沃尔玛学不来。"),
    ]:
        named = {row[0]: row for row in mentions_for_document(MATCHER, title, body)}
        assert {found.company_id: found[:3] for found in document_mentions(MATCHER, title, body)} == named
    # 公司表里没写产品名的（问库现添的公司），照旧只认公司名。
    plain = CompanyMatcher([{**ROWS[0], "alias_rules": {}}])
    assert plain.products is None and document_mentions(plain, "抖音电商还能长几年", "") == []


def test_official_papers_hang_only_under_the_company_that_filed_them():
    article = {
        "title": "美团 2025 年报", "body_md": "抖音是我们的对手。\n\n" * 9, "duplicate_of": None,
        "raw_meta": {"paper": "annual"},
    }
    found = article_mention_rows(None, article, MATCHER)
    assert [(NAMES[row.company_id], row.depth) for row in found] == [("美团", DEPTH_TITLE)]
    article["raw_meta"] = {}
    assert "字节跳动" in {NAMES[row.company_id] for row in article_mention_rows(None, article, MATCHER)}
    # 公告的标题里写着是哪件事：别家只是带到。
    article |= {"title": "阿里巴巴公告（2026年5月5日，分拆一块业务到香港交易所上市）",
                "raw_meta": {"paper": "update"}}
    assert [NAMES[row.company_id] for row in article_mention_rows(None, article, MATCHER)] == ["阿里巴巴"]


def test_every_product_is_found_by_its_own_name():
    missed = [
        (owner, word) for owner, words in PRODUCTS.items() for word in words
        if owner not in {NAMES[found.company_id] for found in document_mentions(MATCHER, f"{word} 这门生意", "")}
    ]
    assert missed == []


@pytest.mark.parametrize("products, message", [
    ({"查无此公司": ("某产品",)}, "不存在的公司"),
    ({"美团": ("微信",)}, "同时属于"),  # 是腾讯的别名
    ({"美团": ("某产品",), "京东": ("某产品",)}, "同时属于"),
])
def test_a_product_hangs_under_one_known_company(monkeypatch, products, message):
    validate_products()
    monkeypatch.setattr(company_seed, "PRODUCTS", products)
    monkeypatch.setattr("researchlib.companies.PRODUCTS", products)
    with pytest.raises(ValueError, match=message):
        validate_products()


def test_the_article_list_shows_where_the_product_is_written():
    company = next(row for row in ROWS if row["name_zh"] == "字节跳动")
    alone = CompanyMatcher([company])
    body = FILLER + "抖音的商家退了。"
    text, spans = mention_spans(alone, "随记", body, "")
    assert text == body and [body[start:end] for start, end, _company in spans] == ["抖音"]
    # 写着公司名的先摆公司名那一处，图里写着也一样；都没有才找产品名。
    text, spans = mention_spans(alone, "随记", "抖音的商家退了。", "字节跳动的利润涨了。")
    assert text == "字节跳动的利润涨了。" and [text[start:end] for start, end, _company in spans] == ["字节跳动"]
    assert mention_spans(alone, "随记", "没有别的。", "") == ("没有别的。", [])


def test_the_paragraphs_to_read_first_are_counted_by_name_only():
    # 数上产品名，讲视频号、讲拼多多的文章会排到字节跳动、阿里「先读这几篇」的最前面。
    company = next(row for row in ROWS if row["name_zh"] == "字节跳动")
    found = re.compile(company_regex(company), re.IGNORECASE)
    assert found.search("字节跳动的广告") and found.search("bytedance's ads") and not found.search("抖音的广告")


def test_passing_mentions_by_name_stay_passing():
    assert tags("外卖随记", FILLER + "字节跳动也做过。")["字节跳动"] == (DEPTH_PASSING, False)
