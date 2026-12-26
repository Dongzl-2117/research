"""OCR 旁路、引用规范化、补抽缺口的纯逻辑、星球发帖人、论点的边和重叠。"""

import json
import random
from pathlib import Path

import pytest

from researchlib import theses as theses_mod
from researchlib.author_voice import assign_poster_role, is_guest
from researchlib.claims import looks_like_list, plain_cite, quote_ok, same_repost
from researchlib.excerpt import view_windows
from researchlib.ocr import append_ocr, compose_ocr_text
from researchlib.theses import is_real_view, parse_theses
from researchlib.views import coerce_view_for_store, locate_quote, parse_views
from researchlib.zsxq_comments import is_host_comment_author, picture_owners, source_owners


class _Conn:
    def execute(self, *_args, **_kwargs):
        return self

    def fetchall(self):
        return [{"ord": 3, "body": "现阶段不宜提价，批价已经很高。"}]


def test_ocr_text_is_appended_for_views_and_digest():
    pieces = [" logo ", "茅台批价这一周没动，渠道仍在观望提价。", "x"]
    text = compose_ocr_text(pieces)
    assert "茅台批价" in text and "logo" not in text
    reading = append_ocr("（这是一张图片）", text)
    assert reading.startswith("（这是一张图片）") and "【图片里的字】" in reading and "茅台批价" in reading
    assert append_ocr("只有正文", "") == "只有正文"


def test_quote_ignores_newlines_and_rejects_empty():
    body = "作者写到：现阶段不宜提价，批价已经很高。"
    quote, chunk = locate_quote(_Conn(), 1, body, "现阶段\n不宜提价，批价已经很高。")
    assert chunk == 3 and plain_cite(quote) == plain_cite("现阶段不宜提价，批价已经很高。")
    assert locate_quote(_Conn(), 1, body, "\n\n") == ("", None)
    assert locate_quote(_Conn(), 1, body, "") == ("", None)
    assert not quote_ok("  \n") and quote_ok("现阶段不宜提价")


def test_long_text_is_split_before_extraction():
    chunks = [("", "腾讯" + "甲" * 8000), ("", "乙" * 8000), ("", "腾讯收在结尾，广告还有空间。")]
    body = "\n".join(text for _heading, text in chunks)
    windows = view_windows(body, chunks, ["腾讯"], window=9000)
    assert len(windows) >= 2
    assert any("广告还有空间" in window for window in windows)
    assert all(len(window) <= 12000 for window in windows)


def test_guest_post_is_not_the_star_owner():
    guest = assign_poster_role({"poster_name": "某读者", "poster_id": "9"}, "方伟")
    owner = assign_poster_role({"poster_name": "方伟"}, "方伟")
    unknown = assign_poster_role({}, "方伟")
    assert is_guest(guest) and guest["poster_role"] == "guest"
    assert owner["poster_role"] == "owner" and not is_guest(owner)
    assert "poster_role" not in unknown
    # 昵称一字不差才算：去括注、去空白以后像星主的都是读者（审核 I2）。
    for name in ("方伟（星主）", "方伟（读者）", "方伟(假)", "方 伟", "方伟Rey", "方伟-最近在杭州"):
        assert is_guest(assign_poster_role({"poster_name": name}, "方伟")), name


def test_star_nickname_from_the_source_config_is_the_owner():
    """方伟在星球里的显示名是「方伟Rey」：来源配置的 poster_names 里有它，没有发帖人 ID 的旧帖就不是读者帖。"""
    zsxq = _fangwei_zsxq()
    assert "方伟Rey" in zsxq.poster_names
    assert assign_poster_role({"poster_name": "方伟Rey"}, zsxq.author, zsxq.poster_names)["poster_role"] == "owner"
    assert is_guest(assign_poster_role({"poster_name": "方伟 Rey"}, zsxq.author, zsxq.poster_names))
    # 没配昵称时还是按名字认，读者照样是读者。
    assert is_guest(assign_poster_role({"poster_name": "方伟Rey"}, "方伟"))
    assert is_guest(assign_poster_role({"poster_name": "王小明"}, zsxq.author, zsxq.poster_names))


def test_names_he_uses_in_pictures_do_not_make_a_reader_the_star():
    """他在微信、群里的网名只用来认他贴的截图：读者也能取这些名字，发帖和评论照样按 author、poster_names 认。"""
    zsxq = _fangwei_zsxq()
    assert {"Rey", "方伟 Rey", "方伟看十年"} <= set(zsxq.picture_names)
    assert picture_owners(zsxq) == (*source_owners(zsxq), *zsxq.picture_names)
    for name in zsxq.picture_names:
        assert is_guest(assign_poster_role({"poster_name": name}, zsxq.author, zsxq.poster_names)), name
        assert not is_host_comment_author(name, source_owners(zsxq)), name


def _fangwei_zsxq():
    from researchlib.sources import load_sources

    config = Path(__file__).resolve().parents[2] / "config" / "sources.yaml"
    return next(source for source in load_sources(config) if source.id == "fangwei-zsxq")


def test_star_account_id_decides_when_the_post_has_one():
    """带发帖人 ID 的帖子只按星主的账户 ID 认：「方伟（小助手）」那个账号改成什么昵称都是读者（审核 I2）。"""
    zsxq = _fangwei_zsxq()
    assert zsxq.owner_ids == ("1825524112",)

    def role(meta: dict) -> str:
        return assign_poster_role(meta, zsxq.author, zsxq.poster_names, zsxq.owner_ids).get("poster_role", "")

    assert role({"poster_name": "方伟Rey", "poster_id": "1825524112"}) == "owner"
    # 星主改了昵称，ID 没变，照样是原创。
    assert role({"poster_name": "方伟-最近在杭州", "poster_id": "1825524112"}) == "owner"
    # 小助手的账号：昵称再像也是读者帖，改成和星主一字不差也一样。
    assert role({"poster_name": "方伟（小助手）", "poster_id": "418551555845518"}) == "guest"
    assert role({"poster_name": "方伟Rey", "poster_id": "418551555845518"}) == "guest"
    assert role({"poster_name": "方伟", "poster_id": "418551555845518"}) == "guest"
    # 没有 ID 的旧帖才看昵称，而且要一字不差。
    assert role({"poster_name": "方伟Rey"}) == "owner"
    assert role({"poster_name": "方伟（小助手）"}) == "guest"
    assert role({"poster_name": "方伟（小助手）", "poster_id": ""}) == "guest"
    # 名字和 ID 都没有的旧帖不猜，仍按星主处理。
    assert role({}) == ""
    # 没配 owner_ids 的来源（乘风破浪）带 ID 也只能看昵称。
    other = assign_poster_role({"poster_name": "郑立涛", "poster_id": "77"}, "乘风破浪", ("郑立涛",))
    assert other["poster_role"] == "owner"


def test_owner_ids_in_the_config_are_strings():
    from researchlib.sources import _owner_ids

    assert _owner_ids({"owner_ids": [1825524112]}, "x") == ("1825524112",)
    assert _owner_ids({"owner_ids": "1825524112"}, "x") == ("1825524112",)
    assert _owner_ids({}, "x") == ()
    with pytest.raises(ValueError):
        _owner_ids({"owner_ids": {"id": 1}}, "x")


def test_list_mention_is_not_about_the_company():
    text = (
        '{"泡泡玛特": {"about": true, "judgment": "新消费四小龙包括泡泡玛特、名创优品、泡泡等",'
        ' "stance": "正面", "quote": "包括泡泡玛特、名创优品"}}'
    )
    found = parse_views(text, {"泡泡玛特": 1})
    assert found[1]["about"] is False
    assert looks_like_list("例如茅台、五粮液都涨了", "茅台")


@pytest.mark.parametrize("judgment", [
    "茅台的定价权是中国最强的之一。",
    "茅台是最好的生意之一：不用研发、不怕存货、提价没人拦。",
    "茅台卖的是面子，比如宴请、送礼、收藏，别家替不了。",
    "茅台赚走了五粮液、泸州老窖等公司加起来都赚不到的利润。",
])
def test_a_judgment_that_says_one_of_or_for_example_is_kept(judgment):
    # 「之一」「比如」「等公司」是平常说话的词。以前带着它们的判断整条扔掉，记成没有下判断，归论点时也不看。
    text = json.dumps({"茅台": {"about": True, "judgment": judgment, "stance": "正面", "quote": "茅台不用研发"}},
                      ensure_ascii=False)
    assert parse_views(text, {"茅台": 1})[1]["judgment"] == judgment
    assert is_real_view({"about": True, "judgment": judgment, "stance": "positive"})


def test_price_hike_opposition_is_against_even_if_the_author_is_bullish():
    views = [
        {
            "article_id": 210,
            "author": "方伟",
            "stance": "positive",
            "judgment": "茅台长期仍好，但现阶段不宜提价",
            "quote": "现阶段不宜提价",
            "content_hash": "a",
            "date": "2024-01-01",
            "published_at": None,
        },
        {
            "article_id": 267,
            "author": "林文丰",
            "stance": "positive",
            "judgment": "飞天还能卖，只是现在不能提价",
            "quote": "现在不能提价",
            "content_hash": "b",
            "date": "2024-02-01",
            "published_at": None,
        },
        {
            "article_id": 11,
            "author": "甲",
            "stance": "positive",
            "judgment": "茅台仍有提价空间，批价撑得住",
            "quote": "茅台仍有提价空间",
            "content_hash": "c",
            "date": "2024-03-01",
            "published_at": None,
        },
    ]
    reply = (
        '{"theses": [{"title": "茅台仍有提价空间", "judgment": "茅台仍有提价空间",'
        ' "mechanism": "批价撑得住", "sources": [{"id": "v210", "side": "oppose"}, {"id": "v267", "side": "oppose"},'
        ' {"id": "v11", "side": "support"}]}]}'
    )
    parsed = parse_theses(reply, views, company="贵州茅台")
    assert parsed and set(parsed[0]["against"]) == {210, 267}
    assert parsed[0]["for"] == [11]
    assert parsed[0]["evidence"] and parsed[0]["sources"]


def test_reposts_count_once_and_overlapping_theses_merge():
    shared = "渠道反馈飞天动销平稳，批价也稳住了，这是同一篇转过来的"
    views = [
        {"article_id": 498, "author": "方伟", "stance": "positive", "judgment": shared, "quote": "",
         "content_hash": "a", "date": "2024-01-01", "published_at": None},
        {"article_id": 7457, "author": "方伟", "stance": "positive", "judgment": shared,
         "quote": "飞天动销平稳，批价也稳住了", "content_hash": "b", "date": "2024-01-02", "published_at": None},
        {"article_id": 3, "author": "乙", "stance": "negative", "judgment": "飞天动销并不平稳，批价松了",
         "quote": "飞天动销并不平稳", "content_hash": "c", "date": "2024-01-03", "published_at": None},
        {"article_id": 4, "author": "丙", "stance": "positive", "judgment": "飞天动销平稳，终端还在补货",
         "quote": "终端还在补货", "content_hash": "d", "date": "2024-01-04", "published_at": None},
    ]
    assert same_repost(views[0], views[1])
    reply = (
        '{"theses": ['
        '{"title": "飞天动销平稳", "judgment": "飞天动销平稳", "mechanism": "批价稳住",'
        ' "for": ["v498", "v7457", "v4"], "against": ["v3"]},'
        '{"title": "飞天动销平稳", "judgment": "飞天动销平稳，批价稳住", "mechanism": "批价稳住",'
        ' "for": ["v7457", "v4"], "against": ["v3"]}]}'
    )
    parsed = parse_theses(reply, views, company="贵州茅台")
    assert len(parsed) == 1
    assert 498 not in parsed[0]["sources"]
    assert 7457 in parsed[0]["sources"]
    assert 3 in parsed[0]["against"]


def _collapse_one_by_one(views: list[dict]) -> tuple[list[dict], int]:
    """转贴只留一条的规则本身：每条和已经留下的逐条比，并到最前面对得上的那条。另报后来的顶掉先留下的几次。"""

    def rank(item: dict) -> tuple[int, int]:
        return (1 if quote_ok(str(item.get("quote") or "")) else 0, -int(item["article_id"]))

    kept: list[dict] = []
    swapped = 0
    for view in views:
        twin = next((index for index, prev in enumerate(kept) if same_repost(prev, view)), None)
        if twin is None:
            kept.append(view)
        elif rank(view) > rank(kept[twin]):
            kept[twin] = view
            swapped += 1
    return kept, swapped


def _repost_cases(rng: random.Random, count: int) -> list[dict]:
    """互相包含、只差标点和全角、太短不算数、没有原句的都有；字表小，碰巧包含的也多。日子有近有远，有的不知道。"""
    letters = "腾讯广告加载率视频号电商增长利润回购拼多多补贴"
    seen: list[str] = []

    def piece() -> str:
        roll = rng.random()
        if seen and roll < 0.35:
            base = rng.choice(seen)
            kind = rng.random()
            if kind < 0.3:
                return base
            if kind < 0.6:
                start = rng.randint(0, max(0, len(base) - 1))
                return base[start : rng.randint(start, len(base))]
            return rng.choice(letters) * rng.randint(0, 3) + base + "。" + rng.choice(letters) * rng.randint(0, 3)
        if roll < 0.45:
            return rng.choice(["", " ", "图片", "\n\n", "A B"])
        text = "".join(rng.choice(letters) for _ in range(rng.randint(1, 30)))
        if rng.random() < 0.3:
            text = text[: len(text) // 2] + "， " + text[len(text) // 2 :] + "１２％"
        return text

    views = []
    for _ in range(count):
        judgment, quote = piece(), piece()
        seen.extend([judgment, quote])
        if rng.random() < 0.05:
            quote = None
        day = rng.choice(["2026-01-01", "2026-01-03", "2026-01-05", "2024-06-30", "日期不详"])
        views.append({"article_id": rng.randint(1, count * 2), "judgment": judgment, "quote": quote, "date": day})
    return views


def test_collapse_reposts_gives_the_same_result_as_comparing_one_by_one():
    rng = random.Random(20261114)
    merged = replaced = 0
    for _ in range(400):
        views = _repost_cases(rng, rng.randint(0, 30))
        want, swapped = _collapse_one_by_one(views)
        got = theses_mod._collapse_reposts(views)[0]
        assert [id(view) for view in got] == [id(view) for view in want]
        merged += len(views) - len(want)
        replaced += swapped
    # 这批样本里并掉的、后来的顶掉先留下的都要有，不然这条测试什么也没比。
    assert merged > 500 and replaced > 50


def test_collapse_reposts_compares_against_the_view_that_is_kept_now():
    """先留下的一条被转贴顶掉以后，后面的观点和现在留着的这条比，不和被顶掉的那条比。"""
    first = {"article_id": 10, "judgment": "腾讯视频号的广告加载率还很低有提升空间",
             "quote": "视频号广告加载率不到抖音的三分之一"}
    repost = {"article_id": 5, "judgment": "微信支付的费率这两年守住了没有再降",
              "quote": "方伟：视频号广告加载率不到抖音的三分之一，这是原话"}
    like_first = {"article_id": 20, "judgment": "我也认为腾讯视频号的广告加载率还很低有提升空间，别的不说",
                  "quote": "游戏版号恢复常态化发放"}
    like_repost = {"article_id": 30, "judgment": "一句话：微信支付的费率这两年守住了没有再降",
                   "quote": "小程序的交易额还在涨"}
    assert same_repost(first, repost) and same_repost(first, like_first)
    assert not same_repost(repost, like_first) and same_repost(repost, like_repost)
    views = [first, repost, like_first, like_repost]
    assert theses_mod._collapse_reposts(views) == ([repost, like_first], {10: 5, 5: 5, 20: 20, 30: 5})
    assert _collapse_one_by_one(views) == ([repost, like_first], 1)


def test_collapse_reposts_does_not_compare_every_pair(monkeypatch):
    """一家公司上千条判断时逐条比是几十万对，公司页每次打开都要等十几秒；现在只核查得到的那几条。"""
    rng = random.Random(7)
    letters = [chr(code) for code in range(0x4E00, 0x4E00 + 1500)]

    def sentence(low: int, high: int) -> str:
        return "".join(rng.choice(letters) for _ in range(rng.randint(low, high)))

    views = [
        {"article_id": index + 1, "judgment": sentence(30, 90), "quote": sentence(20, 120)} for index in range(1500)
    ]
    views.append({"article_id": 9001, "judgment": "又一遍：" + views[40]["judgment"], "quote": ""})
    views.append({"article_id": 9002, "judgment": sentence(30, 90), "quote": views[700]["quote"][3:40]})
    compared = []
    real = theses_mod.same_key
    monkeypatch.setattr(theses_mod, "same_key", lambda left, right: compared.append(1) or real(left, right))
    kept, copies = theses_mod._collapse_reposts(views)
    assert len(kept) == 1500 and views[40] in kept and views[700] in kept
    assert (copies[9001], copies[9002]) == (41, 701)
    assert 2 <= len(compared) < 20


def test_coerce_view_none_is_not_about():
    got = coerce_view_for_store(None)
    assert got["about"] is False
    assert got["judgment"] == ""


def test_coerce_view_empty_dict_is_not_about():
    # 旧路径 view or {} 后 about 缺省 true —— 必须拦住
    got = coerce_view_for_store({})
    assert got["about"] is False
    assert got["judgment"] == ""


def test_coerce_view_about_true_without_judgment_is_not_about():
    got = coerce_view_for_store({"about": True, "judgment": "  ", "stance": "neutral"})
    assert got["about"] is False
    assert got["judgment"] == ""


def test_coerce_view_keeps_real_judgment():
    got = coerce_view_for_store(
        {"about": True, "judgment": "顺丰份额稳定", "stance": "neutral", "mechanism": "时效"}
    )
    assert got["about"] is True
    assert got["judgment"] == "顺丰份额稳定"
    assert got["mechanism"] == "时效"


def test_a_reason_does_not_repeat_the_word_printed_before_it():
    """页面上理由前面印着「理由」，模型有时自己又写一遍，点开就是「理由 理由：…」。句子中间的「理由」照留。"""
    view = {
        "judgment": "广告还有空间",
        "mechanism": "理由：加载率低，最主要的理由是时长还在涨。",
        "angles": [{"judgment": "支付守得住", "mechanism": "理由: 商户已经接好了"}],
    }
    found = parse_views(json.dumps({"腾讯": view}, ensure_ascii=False), {"腾讯": 1})[1]
    assert found["mechanism"] == "加载率低，最主要的理由是时长还在涨。"
    assert found["angles"][0]["mechanism"] == "商户已经接好了"


def test_views_command_rejects_worker_counts_out_of_range():
    from researchlib.llm_batch import MAX_WORKERS
    from researchlib.views import main

    for count in ("0", str(MAX_WORKERS + 1)):
        with pytest.raises(SystemExit) as stopped:
            main(["--workers", count])
        assert "--workers" in str(stopped.value)


def test_company_keys_with_brackets_english_names_and_spaces_are_matched():
    """模型回的键和指定的名字差一点：带括注、写英文名、多了空格，都认到那家公司（审核 V8）。"""
    text = (
        '{"谷歌（Google）": {"judgment": "搜索广告还在涨", "stance": "正面"},'
        ' "Meta Platforms": {"judgment": "开支太大", "stance": "负面"},'
        ' " 腾讯 ": {"judgment": "游戏回暖", "stance": "正面"}}'
    )
    found = parse_views(text, {"谷歌": 1, "Meta": 2, "腾讯": 3}, {1: ["谷歌", "Google", "GOOGL"], 2: ["Meta"]})
    assert found[1]["judgment"] == "搜索广告还在涨"
    assert found[2]["judgment"] == "开支太大"
    assert found[3]["judgment"] == "游戏回暖"
    # 只给英文名也认（公司表里的英文名、代码、别名）。
    found = parse_views('{"Alphabet": {"judgment": "云在追", "stance": "正面"}}', {"谷歌": 1}, {1: ["Alphabet"]})
    assert found[1]["about"] is True


def test_unmatched_company_key_with_a_judgment_fails_instead_of_recording_not_about():
    """有判断的键对不上任何一家、又有指定的公司没回到：这一篇记失败、过几天再问，别永久记成「论证不在这家公司」。"""
    from researchlib.llm import LLMError

    stray = '{"字节跳动": {"judgment": "抖音电商还在涨", "stance": "正面"}}'
    with pytest.raises(LLMError, match="公司名对不上"):
        parse_views(stray, {"腾讯": 3}, strict=True)
    # 这篇已经为此失败过一次：照常记，不再为它反复付钱。
    assert parse_views(stray, {"腾讯": 3}) == {3: None}
    # 指定的都回到了，多回一家不相干的不算错。
    found = parse_views(
        '{"腾讯": {"judgment": "游戏回暖", "stance": "正面"}, "网易": {"judgment": "也回暖", "stance": "正面"}}',
        {"腾讯": 3},
        strict=True,
    )
    assert found[3]["judgment"] == "游戏回暖"
    # 回 null 照旧是没下判断。
    assert parse_views('{"腾讯": null}', {"腾讯": 3}, strict=True) == {3: None}


def test_nul_characters_are_dropped_from_views_and_digests():
    from researchlib.digest import parse_digest

    found = parse_views('{"腾讯": {"judgment": "游戏\\u0000回暖", "stance": "正面"}}', {"腾讯": 3})
    assert found[3]["judgment"] == "游戏回暖"
    data = parse_digest('{"summary": "好\\u0000", "points": "一条要点", "tags": 3}')
    # 要点、标签不是列表：当没有，不拆成一字一条，也不抛 TypeError（审核 V9）。
    assert data == {"summary": "好", "points": [], "tags": []}
