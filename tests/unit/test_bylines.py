"""一个来源里另成一栏的文章（``bylines``）：换个名字写，和这个来源别的文章分开算。公司、人和话都是编的。"""

from datetime import datetime
from pathlib import Path

import pytest

from researchlib import bylines, company_brief, speakers, theses
from researchlib.ask_sources import byline
from researchlib.sources import Column, Source, load_sources
from researchlib.web.daybrief import compose_day_brief

CONFIG = Path(__file__).resolve().parents[2] / "config" / "sources.yaml"
SHOPS = Column("街坊推荐", "晚报街坊推荐", "「晚报街坊推荐」是晚报的一个栏目，写店家多是说好，和别的文章分开算。")
PAPER = Source("evening", "晚报公众号", "晚报", "wechat_mp", True, columns=(SHOPS,))


def _view(ref: int, author: str, judgment: str, date: str = "2026-11-01") -> dict:
    return {"article_id": ref, "date": date, "author": author, "via": "", "stance": "positive", "judgment": judgment,
            "mechanism": "", "quote": judgment, "angles": [], "title": f"第 {ref} 篇",
            "column": SHOPS.name if author == SHOPS.name else ""}


def test_the_config_names_the_sign_the_new_name_and_a_note_for_readers():
    [column] = next(source for source in load_sources(CONFIG) if source.id == "latepost").columns
    assert (column.sign, column.name) == ("商业观察", "晚点商业观察") and column.name in column.note


@pytest.mark.parametrize("columns", [
    "[{sign: 街坊推荐, name: 晚报街坊推荐}]", "[{sign: 街坊推荐, note: 一个栏目}]",
    "[{name: 晚报街坊推荐, note: 一个栏目}]", '[{sign: " ", name: 晚报街坊推荐, note: 一个栏目}]', "[街坊推荐]",
])
def test_a_column_missing_its_sign_name_or_note_is_refused(tmp_path, columns):
    path = tmp_path / "sources.yaml"
    path.write_text(
        "sources:\n  - {id: evening, name: 晚报公众号, author: 晚报, kind: wechat_mp, enabled: true, columns: "
        f"{columns}}}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="evening 的 columns"):
        load_sources(path)


def test_the_note_is_shown_only_where_the_name_is():
    assert bylines.note([PAPER], ["晚报", "晚报街坊推荐", "晚报街坊推荐"]) == SHOPS.note
    assert bylines.note([PAPER], ["晚报"]) == bylines.note([PAPER], [""]) == bylines.note([PAPER], []) == ""


def test_a_judgment_from_the_column_carries_its_name():
    row = {"source_id": "evening", "judgment": "作者认为王府酱油好", "speaker": "", "byline": SHOPS.name}
    said = speakers.credit(row, PAPER)
    assert said == {"author": SHOPS.name, "via": "", "judgment": f"{SHOPS.name}认为王府酱油好", "column": SHOPS.name}
    assert speakers.group(said) == SHOPS.name
    # 采访里受访的人说的照写他，后面注明是哪一栏的访谈，和别的受访的人算在一起。
    guest = speakers.credit(row | {"speaker": "王小明"}, PAPER)
    assert (guest["author"], guest["via"], guest["column"]) == ("王小明", SHOPS.name, SHOPS.name)
    assert speakers.group(guest) == speakers.GUESTS
    assert speakers.credit(row | {"byline": ""}, PAPER) == {
        "author": "晚报", "via": "", "judgment": "晚报认为王府酱油好", "column": ""}
    # 请 AI 整理时，资料上写的名字也是它。
    assert byline({"author": "晚报", "column": SHOPS.name}) == SHOPS.name
    assert byline({"author": "晚报", "column": SHOPS.name, "guest": "王小明", "alone": True}) == (
        "王小明（晚报街坊推荐 访谈）")
    assert byline({"author": "晚报", "column": ""}) == byline({"author": "晚报"}) == "晚报"


def test_the_column_is_not_a_second_opinion_and_its_quotes_come_last():
    views = [
        _view(1, SHOPS.name, "王府酱油涨价没人走，老街坊认它的口味"),
        _view(2, "晚报", "王府酱油去年涨价，常客没有走，还是认口味"),
        _view(3, SHOPS.name, "王府酱油涨价以后没人走，口味没人学得会"),
    ]
    item = {"title": "王府酱油涨价没人走", "judgment": "老街坊认王府酱油的口味，涨价没人走"}
    cited = [{"id": f"v{ref}", "side": "support"} for ref in (1, 2, 3)]
    [found] = theses.validate_theses([item | {"sources": cited}], views)
    # 三篇都列，它写的两句排在晚报自己的报道后面。
    assert found["for"] == [1, 2, 3]
    assert [line.split("：", 1)[0] for line in found["evidence"]] == ["v2", "v1", "v3"]
    # 晚报说过一遍、它跟着又说一遍，还是只有一位作者：不够三篇，留在时间线里。换成李四说的就是两个人这么看。
    assert theses.validate_theses([item | {"sources": cited[:2]}], views) == []
    other = [_view(1, "李四", views[0]["judgment"]), views[1]]
    assert len(theses.validate_theses([item | {"sources": cited[:2]}], other)) == 1


def test_two_pieces_in_the_column_are_not_one_author_changing_their_mind():
    """一栏里的文章不是一个人写的：一篇说好、一篇说不好，叫分歧，不叫「前后说法不一」。受访的人自己前后两样，照说。"""
    def told(author, via=""):
        views = [
            _view(1, author, "王府酱油涨价没人走", "2026-10-01"),
            _view(2, author, "王府酱油涨价，常客走了一半", "2026-11-01"),
            _view(3, "李四", "老街坊认王府酱油，涨价也不换", "2026-09-01"),
        ]
        views = [view | {"via": via, "time_known": False, "published_at": datetime.fromisoformat(view["date"])}
                 for view in views]
        item = {"title": "王府酱油涨价没人走", "for": ["v1", "v3"], "against": ["v2"],
                "disagreement": "v1 认为涨价没人走，因为口味；v2 认为常客走了一半，因为太贵。"}
        [found] = theses.present({"theses": [item]}, views)
        return found["changed_mind"], found["shifted"]

    assert told("晚报") == ("晚报", ["晚报"])
    assert told(SHOPS.name) == ("", [])
    assert told("王小明", via=SHOPS.name) == ("王小明", ["王小明"])


def test_the_column_keeps_its_place_and_a_guest_there_still_counts():
    """挪到最后不等于让位：认同的有七篇，先定摆哪六句，再把它挪到后面。那一栏的采访里，受访的人说的算他自己的。"""
    whys = ("口味学不会", "门店离家近", "餐馆只认它", "瓶子一眼认得出", "老人教孩子买", "别家更咸", "超市摆得显眼")
    views = [_view(ref, SHOPS.name if ref == 1 else "晚报", f"王府酱油涨价没人走，因为{why}")
             for ref, why in enumerate(whys, 1)]
    item = {"title": "王府酱油涨价没人走", "judgment": "王府酱油涨价没人走，常客认它",
            "sources": [{"id": f"v{ref}", "side": "support"} for ref in range(1, 8)]}
    [found] = theses.validate_theses([item], views)
    assert [line.split("：", 1)[0] for line in found["evidence"]] == ["v2", "v3", "v4", "v5", "v6", "v1"]
    guest = views[0] | {"author": "王小明", "via": SHOPS.name}
    [found] = theses.validate_theses([item | {"sources": item["sources"][:2]}], [guest, views[1]])
    assert [line.split("：", 1)[0] for line in found["evidence"]] == ["v1", "v2"]


def test_the_column_gets_one_line_on_the_overview_and_no_chart():
    items = [_view(ref, SHOPS.name, f"第 {ref} 条") for ref in range(1, 7)]
    items += [_view(ref, "晚报", f"第 {ref} 条") for ref in range(7, 11)]
    brief = company_brief.author_briefs(items, ["2026-10", "2026-11"])
    assert [row["name"] for row in brief["main"]] == ["晚报"] and brief["main"][0]["chart"]
    assert [(row["name"], row["count"]) for row in brief["minor"]] == [(SHOPS.name, 6)]
    # 只有它写过这家公司：有卡片，照样不画走向。
    alone = company_brief.author_briefs(items[:6], ["2026-10", "2026-11"])
    assert [(row["name"], row["chart"]) for row in alone["main"]] == [(SHOPS.name, "")] and not alone["charted"]


def test_the_day_page_lists_the_column_apart_without_counting_another_author():
    cards = [{"id": 1, "title": "酱油涨价", "author": "晚报", "column": ""},
             {"id": 2, "title": "街口的面馆", "author": "晚报", "column": SHOPS.name},
             {"id": 3, "title": "随手记", "author": "李四"}]
    brief = compose_day_brief(cards)
    assert [(part["author"], part["count"]) for part in brief["sections"]] == [
        ("晚报", 1), (SHOPS.name, 1), ("李四", 1)]
    assert brief["authors"] == 2
