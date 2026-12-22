from datetime import UTC, datetime
from types import SimpleNamespace

from researchlib.ask_views import HEADER, VIEWS_PER_COMPANY, build_block, company_ids_for


def _view(article_id, day, judgment, *, chunk=None, stance="看好", author="方伟", **extra):
    moment = datetime(2025, 1, day, tzinfo=UTC) if day else None
    return {
        "article_id": article_id,
        "chunk": chunk,
        "judgment": judgment,
        "stance_label": stance,
        "falsifiers": extra.get("falsifiers", []),
        "metrics": extra.get("metrics", []),
        "author": author,
        "date": f"2025-01-{day:02d}" if day else "",
        "published_at": moment,
    }


PASSAGES = [
    {"n": 1, "article_id": 10, "ord": 3, "lang": ""},
    {"n": 2, "article_id": 11, "ord": 0, "lang": "zh"},
    {"n": 3, "article_id": 10, "ord": 5, "lang": ""},
]


def test_views_are_newest_first_and_linked_to_passages():
    company = {
        "name": "腾讯",
        "theses": [{"title": "视频号带来新的广告库存", "for": 5, "against": 1, "mixed": 0}],
        "views": [
            _view(12, 1, "旧的判断"),
            _view(10, 9, "广告加载率还能提升", chunk=3, falsifiers=["视频号广告加载率见顶"], metrics=["视频号 eCPM"]),
            _view(11, 5, "游戏版号恢复后流水回升", chunk=0, stance="两面", author="王小明"),
            _view(13, 0, "没有日期的判断"),
        ],
    }
    text, info = build_block([company], PASSAGES)
    assert text.startswith(HEADER)
    lines = text.split("\n")
    body = lines[lines.index("【腾讯】") + 1:]
    assert body[0] == "论点：「视频号带来新的广告库存」，支持 5 篇、反对 1 篇"
    # 新的在前，没有日期的最后；V 编号按出现顺序。
    assert body[1] == (
        "V1 · 方伟 · 2025-01-09 · 看好：广告加载率还能提升（推翻条件：视频号广告加载率见顶。要盯：视频号 eCPM）"
        " · 见资料 [1]"
    )
    # 译文块的块号和原文不是一套，只按文章对上。
    assert body[2] == "V2 · 王小明 · 2025-01-05 · 两面：游戏版号恢复后流水回升 · 同篇资料 [2]"
    assert body[3] == "V3 · 方伟 · 2025-01-01 · 看好：旧的判断 · 本次资料没有原文"
    assert body[4].startswith("V4 · 方伟 · 看好：没有日期的判断")
    assert info == {
        "companies": 1, "views": 4, "theses": 1, "exact": 1, "article": 1, "none": 2, "chars": len(text),
    }


def test_a_chunk_that_is_not_in_the_material_falls_back_to_the_article():
    company = {"name": "腾讯", "views": [_view(10, 2, "判断", chunk=7)]}
    text, info = build_block([company], PASSAGES)
    assert text.endswith("同篇资料 [1]") and info["article"] == 1


def test_the_cap_is_respected_and_companies_take_turns():
    many = [
        {"name": name, "views": [_view(100 * k + i, i + 1, f"{name}的第{i}条判断" + "理由" * 30) for i in range(12)]}
        for k, name in enumerate(("腾讯", "茅台"), start=1)
    ]
    limit = len(HEADER) + 900
    text, info = build_block(many, [], limit=limit)
    assert len(text) <= limit and info["chars"] == len(text)
    # 两家轮流放，每家放进去的都是最新的那几条，不跳过新的放旧的。
    for name in ("腾讯", "茅台"):
        part = text.split(f"【{name}】", 1)[1].split("【", 1)[0]
        kept = [line for line in part.split("\n") if line.startswith("V")]
        assert kept, name
        assert f"{name}的第11条判断" in kept[0]
        days = [line.split(" · ")[2] for line in kept]
        assert days == sorted(days, reverse=True)
    assert info["views"] < 2 * VIEWS_PER_COMPANY


def test_at_most_views_per_company_and_long_fields_are_cut():
    views = [_view(i, i + 1, "很长的判断" * 100, falsifiers=["a" * 200, "b", "c"]) for i in range(20)]
    text, info = build_block([{"name": "茅台", "views": views}], [], limit=100000)
    assert info["views"] == VIEWS_PER_COMPANY
    first = next(line for line in text.split("\n") if line.startswith("V1 "))
    assert "…" in first and "c" not in first.split("推翻条件：", 1)[1]


def test_nothing_to_show_gives_an_empty_block():
    assert build_block([], PASSAGES) == ("", {})
    assert build_block([{"name": "腾讯", "views": [_view(1, 1, "  ")], "theses": []}], PASSAGES) == ("", {})
    # 连说明都放不下时也不给半段。
    assert build_block([{"name": "腾讯", "views": [_view(1, 1, "判断")]}], PASSAGES, limit=10) == ("", {})


def test_which_companies_are_asked_about():
    found = SimpleNamespace(companies=[{"id": 7, "name_zh": "茅台"}, {"id": 3, "name_zh": "腾讯"}])
    scope = SimpleNamespace(company_id=3, article_id=None, tree_id=None)
    assert company_ids_for(scope, found) == [3, 7]
    assert company_ids_for(SimpleNamespace(company_id=None, article_id=None, tree_id=None), found) == [7, 3]
    # 只问一篇、一个目录时不放。
    assert company_ids_for(SimpleNamespace(company_id=3, article_id=5, tree_id=None), found) == []
    assert company_ids_for(SimpleNamespace(company_id=None, article_id=None, tree_id=9), found) == []
