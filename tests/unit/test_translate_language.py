"""判语言：开头一串链接的中文文章不再当英文；中英夹杂、英文占多数的照旧。中文文章误译的认法。"""

from researchlib.translate.language import article_is_chinese, han_latin, is_chinese, mostly_chinese
from researchlib.translate.resign import copied_share, misjudged

# 8326 那样：开头七八个飞书文件链接，链接的字就是网址，正文全是中文。
LINKS = "\n".join(
    f"张小龙演讲（2012）：https://er3qppdg4y.feishu.cn/file/WpQMb41zyoLTyZxOsaKcDw4cnYf{index}?from=from_copylink"
    for index in range(6)
)
BODY = "好的产品是用完即走，微信不做 KPI，需求来自对人的理解，而不是调研和竞争对手。" * 40
CHINESE_WITH_LINKS = f"{LINKS}\n{BODY}"


def test_links_at_the_top_no_longer_make_a_chinese_article_english():
    assert not is_chinese(CHINESE_WITH_LINKS)  # 开头 400 字那一条，和 SQL 一样，不改
    assert mostly_chinese(CHINESE_WITH_LINKS)
    assert article_is_chinese(CHINESE_WITH_LINKS)


def test_urls_stop_at_the_first_chinese_character():
    han, latin = han_latin("链接：https://example.cn/file/AbCd?from=x张小龙说 App")
    assert han == 6 and latin == 3  # 网址里的字母不算，「App」算；网址后面紧跟的「张小龙说」照算
    assert han_latin("www.example.com 微信") == (2, 0)


def test_mixed_posts_where_english_is_a_big_share_keep_the_old_rule():
    # 24036 那样：一句中文点评，后面贴一大段英文。整篇不算中文，照旧按开头判、照旧译。
    quote = "Costco keeps prices low because membership fees pay the bills and inventory turns fast. " * 10
    assert not mostly_chinese("这段讲得好。" + quote)
    assert not article_is_chinese(quote + "这段讲得好。")
    # 中文为主、夹着几句英文引语的，整篇算中文。
    assert mostly_chinese("巴菲特说：Price is what you pay. " + BODY)


def test_language_tag_wins():
    assert article_is_chinese("Plain English text about platforms.", language="zh")
    assert not article_is_chinese(CHINESE_WITH_LINKS, language="en")
    assert not article_is_chinese("Aggregation theory explains platforms and suppliers.")


def test_copied_share_tells_a_copy_from_a_translation():
    assert copied_share(BODY, CHINESE_WITH_LINKS) == 1.0
    translated = "聚合理论解释了平台和供应商的关系，用户越多供应商越多。" * 5
    assert copied_share(translated, "Aggregation theory explains.") == 0.0
    assert copied_share("好", BODY) == 1.0  # 不到一截汉字：没给读者添什么


def test_misjudged():
    assert misjudged(CHINESE_WITH_LINKS, BODY) == "copied"
    assert misjudged(CHINESE_WITH_LINKS, "这是一段完全不同的中文，讲的是另一件事，和原文对不上。" * 10) == "rewritten"
    assert misjudged("Aggregation theory explains platforms. " * 20, "聚合理论解释平台。" * 20) == ""
