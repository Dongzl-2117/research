"""搜索页的几块：框下面两栏、一段原文怎么排、整页的样子。文字都是编的。"""

import re
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup

from researchlib import readable, rerank
from researchlib.deeds import Asked
from researchlib.filings.that_time import Window
from researchlib.retrieval import Fragment, FragmentResult, Passage
from researchlib.web import passages, search_pages
from researchlib.web.assets import asset_url
from researchlib.web.present import is_english

INFO = {"author": "", "source": "", "company": None, "from": "", "to": ""}
SOURCES = [
    SimpleNamespace(id="mp", name="方伟公众号", author="方伟"),
    SimpleNamespace(id="star", name="方伟星球", author="方伟"),
    SimpleNamespace(id="late", name="晚点", author="晚点LatePost"),
]


def test_the_two_boxes_become_author_source_and_dates():
    assert search_pages.narrowed({"q": "腾讯", "who": "author:方伟", "when": ""}) == {
        "q": "腾讯", "author": "方伟", "source": "", "from": "", "to": ""}
    assert search_pages.narrowed({"who": "source:mp", "when": "2025-01-01..2025-12-31"}) == {
        "author": "", "source": "mp", "from": "2025-01-01", "to": "2025-12-31"}
    # 自己选日期的，用日期框里填的；链接里直接写着的照旧。
    picked = {"when": "pick", "from": "2026-01-01", "to": ""}
    assert search_pages.narrowed(picked) == {"from": "2026-01-01", "to": ""}
    assert search_pages.narrowed({"author": "方伟", "from": "2026-01-01"}) == {"author": "方伟", "from": "2026-01-01"}


def test_who_wrote_it_lists_authors_then_their_sources():
    who = search_pages.who_wrote(SOURCES, {"mp": 12, "star": 30, "late": 0}, INFO)
    assert [item["label"] for item in who["options"]] == ["方伟（42 篇）"]  # 一篇都没有的不列
    assert who["groups"] == [{"label": "方伟（按来源）", "options": [
        {"value": "source:mp", "label": "方伟公众号（12 篇）", "on": False, "name": "方伟公众号", "total": 12},
        {"value": "source:star", "label": "方伟星球（30 篇）", "on": False, "name": "方伟星球", "total": 30},
    ]}]
    # 正选着的一位，没搜到也留着；没数过的只写名字。
    who = search_pages.who_wrote(SOURCES, {"mp": None, "star": None, "late": 0}, INFO | {"author": "晚点LatePost"})
    assert [(item["label"], item["on"]) for item in who["options"]] == [("方伟", False), ("晚点LatePost（0 篇）", True)]
    # 还没搜的时候不写篇数；链接里选的是某一个来源，这位作者又只有这一个，就算选了他。
    who = search_pages.who_wrote(SOURCES, {}, INFO | {"source": "late"})
    assert [(item["label"], item["on"]) for item in who["options"]] == [("方伟", False), ("晚点LatePost", True)]


def test_when_offers_years_and_keeps_the_picked_span():
    today = date(2026, 12, 23)
    options = search_pages._periods(today, INFO)
    assert [item["label"] for item in options] == [
        "不限时间", "最近三个月", "最近一年", "2026 年", "2025 年", "2024 年", "2023 年", "2022 年", "2021 年以前",
        "自定义日期"]
    assert [item["label"] for item in options if item["on"]] == ["不限时间"]
    year = search_pages._periods(today, INFO | {"from": "2025-01-01", "to": "2025-12-31"})
    assert [item["label"] for item in year if item["on"]] == ["2025 年"]
    own = search_pages._periods(today, INFO | {"from": "2025-03-01"})
    assert [(item["value"], item["label"]) for item in own if item["on"]] == [("pick", "2025-03-01 以后")]


def test_counts_take_the_larger_of_the_two():
    """词写全的篇数和真列出来的篇数取两边大的；选了一个来源，别的来源没数过就只写名字。"""
    def counts(full, listed, *chosen):
        return list(search_pages._per_source(["甲", "乙", "丙"], full, listed, set(chosen)).values())

    # 整句话问的，没有一篇把词写全，列表里有 9 篇。
    assert counts({}, {"甲": 7, "乙": 2}) == [7, 2, 0]
    # 常见词：词写全的比翻得到的多。
    assert counts({"甲": 200, "乙": 30}, {"甲": 60, "乙": 8}) == [200, 30, 0]
    # 选了甲：整句话问的，别的来源只写名字；常见词照旧写全库的数。
    assert counts({"乙": 1}, {"甲": 40}, "甲") == [40, None, None]
    assert counts({"甲": 200, "乙": 30}, {"甲": 90}, "甲") == [200, 30, 0]
    # 选了丙，只按意思找到一篇：别的来源词写全的数还是准的，照写。
    assert counts({"甲": 200, "乙": 30}, {"丙": 1}, "丙") == [200, 30, 1]


@dataclass(frozen=True)
class Piece:
    article_id: int
    score: float
    source_id: str = "mp"
    more: int = 0
    asked: bool = False
    title: str = "随手记"
    heading: str | None = None
    peak: object = field(default_factory=lambda: SimpleNamespace(mechanism=None))
    text: str = ""
    aside: bool = False


def test_a_passage_that_answers_goes_before_one_that_only_mentions():
    def shown(answers):
        return readable.Shown((), 0, 0, answers)

    laid = [
        (Piece(1, 12.3), shown(0.45)),  # 提了一句，后面在说别家
        (Piece(2, 11.7, more=3), shown(1.0)),
        (Piece(3, 11.0), shown(0.0)),  # 按意思找来的，取中间
        (Piece(4, 11.5, "filing"), shown(1.0)),  # 财报的表格不靠这个往前
        (Piece(2, 9.0), shown(0.9)),
    ]
    out = search_pages._best_first(laid, {"filing"}, None)
    assert [(piece.article_id, piece.score) for piece, _shown in out] == [
        (2, 11.7), (1, 12.3), (4, 11.5), (2, 9.0), (3, 11.0)]
    # 「这篇还有三处」跟在这篇的最后一条后面。
    assert [piece.more for piece, _shown in out] == [0, 0, 0, 3, 0]
    # 搜的就是财报的，那几份不比分数，字一样也都列着。
    figures = "（人民币千元）\n收入：2026年 5,472；2025年 4,111\n毛利：2026年 2,472；2025年 2,111"
    same = readable.Shown((((figures, ""),),), len(figures), 0)
    named = [(Piece(8, 0.0, "filing", asked=True), same), (Piece(9, 0.0, "filing", asked=True), same)]
    out = search_pages._best_first([*named, *laid], {"filing"}, None)
    assert [piece.article_id for piece, _shown in out] == [8, 9, 2, 1, 4, 2, 3]


def _said(*texts: str) -> list:
    """几段各摆一句话，检索分从高到低，词都没写到（answers 是 0），照原来排就是这个先后。"""
    return [
        (Piece(number, 20.0 - number), readable.Shown((((text, ""),),), len(text), 0))
        for number, text in enumerate(texts, 1)
    ]


class _Reader:
    """假的小模型：摆出来的话里写着哪个词就给几分。read 记下它读到的。"""

    def __init__(self, **marks: float) -> None:
        self.marks, self.read = marks, []

    def __call__(self, question, passages, _within=None):
        self.read.append((question, list(passages)))
        got = [next((mark for word, mark in self.marks.items() if word in text), 0.0) for text in passages]
        return lambda: got


def _order(laid, question="会员店为什么赚钱", official=frozenset(), names=(), **asked) -> list[int]:
    out = search_pages._best_first(laid, set(official), None, (), question, names, **asked)
    return [piece.article_id for piece, _shown in out]


def test_the_model_reads_what_is_shown_and_puts_the_answer_first():
    laid = _said("会员店门口又排队了。", "停车场很大。", "货按成本价卖，利润都在会员费里。")
    laid[1] = (Piece(2, 18.0, heading="周末见闻"), laid[1][1])
    assert _order(laid) == [1, 2, 3]
    reader = _Reader(会员费=3.0, 停车场=-2.0)
    rerank.use_scorer(reader)
    assert _order(laid) == [3, 1, 2]
    assert reader.read == [("会员店为什么赚钱", [
        "《随手记》\n会员店门口又排队了。", "《随手记》周末见闻\n停车场很大。",
        "《随手记》\n货按成本价卖，利润都在会员费里。"])]
    # 没给问题的（只在一篇里找）不读。
    assert _order(laid, "") == [1, 2, 3] and len(reader.read) == 1


def test_a_passage_far_down_has_to_be_much_better_to_come_first():
    laid = _said(*(f"第{number}家店的事。" for number in range(1, 21)))
    rerank.use_scorer(_Reader(第2家=1.0))
    assert _order(laid)[:2] == [2, 1]
    rerank.use_scorer(_Reader(第20家=1.0))
    assert _order(laid)[0] == 1
    rerank.use_scorer(_Reader(第20家=5.0))
    assert _order(laid)[0] == 20


def test_a_passage_about_the_business_goes_before_one_that_is_not():
    """小模型给的分一样时，讲没讲生意的分说了算：主体在讲的 2 往前，没在讲的 0 往后，没打过的和讲到一些的一样。"""
    told = [0, None, 1, 2]
    laid = [
        (Piece(number, 20.0 - number, peak=SimpleNamespace(mechanism=mark)), shown)
        for number, (mark, (_piece, shown)) in enumerate(zip(told, _said(*"甲乙丙丁"), strict=True), 1)
    ]
    assert _order(laid) == [1, 2, 3, 4]
    rerank.use_scorer(_Reader())
    assert _order(laid) == [4, 2, 3, 1]


def test_asked_for_a_number_explaining_the_business_counts_half():
    """「一年赚多少」：光报数的那一段答得上，不被讲道理的压在后面。"""
    laid = [
        (replace(piece, peak=SimpleNamespace(mechanism=mark)), shown)
        for mark, (piece, shown) in zip((2, 0), _said("货卖得快，毛利薄也赚钱。", "去年净利润 62 亿。"), strict=True)
    ]
    rerank.use_scorer(_Reader(净利润=3.0))
    assert _order(laid) == [1, 2] and _order(laid, number=True) == [2, 1]


def test_a_passage_from_another_time_goes_down():
    """问眼下的事，登了几年的往后；问公司哪一期的数，不是写那一期的都往后，新的旧的一样扣。"""
    zone = ZoneInfo("Asia/Shanghai")
    now = datetime.now(zone)
    dates = (now - timedelta(days=10 * 365), now - timedelta(days=30), datetime(2021, 11, 20, tzinfo=zone))
    laid = [
        (replace(piece, peak=SimpleNamespace(mechanism=None, published_at=at, body=shown.text)), shown)
        for at, (piece, shown) in zip(dates, _said(
            "三季度的客人少了。", "三季度多开了九家店。", "三季度卖得最好的是雨伞。"), strict=True)]
    rerank.use_scorer(_Reader(九家=1.0, 三季度=0.5))

    def order(today: bool = False, window: Window | None = None) -> list[int]:
        return _order(laid, query=SimpleNamespace(today=today, that_time=window))

    assert _order(laid) == order() == [1, 2, 3]
    assert order(today=True) == [2, 1, 3]
    assert order(today=True, window=Window(date(2021, 10, 1), date(2022, 9, 30))) == [3, 1, 2]


def test_written_a_year_before_beats_written_ten_years_before():
    """问最近一季的：没有写那一季的，去年这时候写的在 2016 年写的前面。小模型给的分差得多的，还是按分。"""
    asked = SimpleNamespace(today=False, that_time=Window(date(2026, 10, 1), date(2027, 9, 30)))

    def lost(year: int, body: str = "") -> float:
        return search_pages._out_of_date(
            SimpleNamespace(published_at=datetime(year, 11, 10, tzinfo=UTC), body=body), asked)

    assert lost(2026) == 0 < 1 < lost(2025) < lost(2024) < lost(2016) < lost(2005) == search_pages.FARTHEST
    whole_year = SimpleNamespace(today=False, that_time=Window(date(2016, 4, 1), date(2017, 12, 31), frozenset({2016})))
    late = SimpleNamespace(published_at=datetime(2026, 1, 1, tzinfo=UTC), body="2016 年利润翻了一倍")
    assert search_pages._out_of_date(late, whole_year) == 0


def test_asked_what_someone_thinks_what_never_names_them_goes_last():
    """「李四怎么看小米」：别人说小米的几段，小模型给的分再高，也答不了他怎么看。"""
    laid = _said("小米的手机卖得便宜。", "小米又开了几家店。", "李四说小米赢在周转快。", "李四早上去了小米。")
    rerank.use_scorer(_Reader(便宜=5.0, 周转=1.0))
    assert _order(laid)[0] == 1
    assert _order(laid, him=lambda fragment: fragment.article_id > 2) == [3, 4, 1, 2]


def test_the_model_is_told_who_is_speaking():
    """问到了人的，采访里的几句前面写上是谁说的：先摆的几句写，同一段里再读的别的几处也写。"""
    class Voices:
        """假的 speakers.Voices：第 1 篇是李四的访谈，别的不是采访。"""

        def load(self, article_ids):
            self.loaded = list(article_ids)

        def of(self, shown):
            return [("李四", True) if article_id == 1 else ("", False) for article_id, _pieces in shown]

    laid = _hiding(f"{QUEUE}\n{WHY}", "会员店多不多。")
    voices, asked = Voices(), SimpleNamespace(terms=[SimpleNamespace(person=False), SimpleNamespace(person=True)])
    read_as = search_pages._with_voices(voices, asked, [piece for piece, _shown in laid])
    assert voices.loaded == [1, 2]
    reader = _Reader()
    rerank.use_scorer(reader)
    search_pages._best_first(laid, set(), None, ((1.0, ("会员店",)),), "李四怎么看会员店", (), read_as=read_as)
    his = [text for _question, texts in reader.read for text in texts if "李四" in text]
    assert len(his) > 1 and all(text.startswith("《随手记》\n李四：会员店") for text in his)
    assert "《随手记》\n会员店多不多。" in reader.read[0][1]
    # 写着他名字的不再写一遍；没问到人的照旧。
    assert read_as(laid[0][0], "李四：先开店。") == "《随手记》\n李四：先开店。"
    nobody = SimpleNamespace(terms=asked.terms[:1])
    assert search_pages._with_voices(voices, nobody, [])(laid[0][0], "先开店。") == "《随手记》\n先开店。"


def _hiding(*texts: str) -> list:
    """几段各摆第一行，后面几行收着。"""
    out = []
    for number, text in enumerate(texts, 1):
        lines = readable.tidy(text)
        first = readable.units(lines)[0]
        out.append((Piece(number, 20.0 - number, text=text), readable.show(lines, first, first)))
    return out


QUEUE = "会员店门口又排队了，周末要等一个小时才进得去，停车场绕了三圈。" * 4
WHY = "会员店卖货几乎不加价，利润都在会员费里，便宜又让人愿意每年续费。" * 4


def _shown(laid, **options) -> list[str]:
    """排好以后各段摆的是什么，只看头一句。"""
    out = search_pages._best_first(
        laid, options.get("official", set()), None, ((1.0, ("会员店",)),), "会员店为什么赚钱", options.get("names", ()))
    return [shown.text.partition("，")[0] for _piece, shown in out]


def test_the_answer_further_down_the_same_passage_is_shown_instead():
    """摆的是写着「会员店」的头一句，隔一段才讲为什么赚钱：小模型读完这一段，换成那几句，这一段也跟着往前排。"""
    laid = _hiding("会员店门口又排队了。", f"{QUEUE}\n{WHY}")
    assert _shown(laid) == ["会员店门口又排队了。", "会员店门口又排队了"]
    reader = _Reader(利润都在会员费里=3.0)
    rerank.use_scorer(reader)
    assert _shown(laid) == ["会员店卖货几乎不加价", "会员店门口又排队了。"]
    # 高出不多的不换：换了有好有坏。
    rerank.use_scorer(_Reader(利润都在会员费里=search_pages.BETTER - 0.1))
    assert _shown(laid) == ["会员店门口又排队了。", "会员店门口又排队了"]


def test_what_the_model_finished_in_time_still_counts():
    """机器忙，到时候只读完了第二条的几处：读完的照换，没读完的照原来摆。"""
    few = "会员店靠少卖几样货赚钱，每样都卖得多，进价跟着低，省下的都让给买的人。" * 4
    shelves = "会员店的货架高得要搬梯子，冷柜从这头排到那头，灯倒是没几盏。" * 4
    laid = _hiding(f"{QUEUE}\n{WHY}", f"{shelves}\n{few}")

    def busy(_question, texts, within):
        late = within is not None and any("排队" in text for text in texts)
        return lambda: None if late else [3.0 if "少卖几样" in text else 0.0 for text in texts]

    rerank.use_scorer(busy)
    assert _shown(laid) == ["会员店靠少卖几样货赚钱", "会员店门口又排队了"]
    rerank.use_scorer(lambda _question, texts, within: lambda: None if within is not None else [0.0] * len(texts))
    assert _shown(laid) == ["会员店门口又排队了", "会员店的货架高得要搬梯子"]


def test_rows_of_a_table_shown_instead_come_with_the_names_of_their_columns():
    """换成从表格中间摆起的，列名也得摆：不然不知道 45 是什么。"""
    rows = [f"{year} | {fee} 亿美元 | 会员多了，续费的人也多了，这一年又开了几十家会员店。"
            for year, fee in ((2019, 33), (2021, 38), (2023, 45), (2025, 52))]
    laid = _hiding("\n".join([QUEUE, "年份 | 会员费 | 说明", *rows]))
    rerank.use_scorer(_Reader(**{"45 亿美元": 3.0}))
    (_piece, shown), = search_pages._best_first(laid, set(), None, ((1.0, ("会员店",)),), "会员店一年收多少会员费")
    seen = shown.text.split("\n")
    assert rows[2] in seen and QUEUE not in seen and seen[0] == "年份 | 会员费 | 说明"


def test_only_the_first_few_passages_are_read_through():
    laid = _hiding(*[f"第{number}家{QUEUE}\n{number}号{WHY}" for number in range(1, search_pages.LOOK + 3)])
    reader = _Reader(利润都在会员费里=3.0)
    rerank.use_scorer(reader)
    changed = [text for text in _shown(laid) if "卖货" in text]
    assert len(changed) == 1  # 几段都这么说，只换一段：别的条说过的不换
    read = [text for _question, texts in reader.read[1:] for text in texts]
    assert not any(f"{search_pages.LOOK + more}号" in text for more in (1, 2) for text in read)
    # 每条都有好几处，一共只读这么多，最像答上了的先读；一处一处地交，到时候没读完几处，就少算几处。
    assert len(read) == search_pages.READS and "利润都在会员费里" in read[0]
    assert {len(texts) for _question, texts in reader.read[1:]} == {1}
    # 前几条的先读完，才轮到后面的。
    whose = [int(re.search(r"第(\d+)家|(\d+)号", text).group().strip("第家号")) for text in read]
    assert set(whose[:search_pages.FIRST]) == set(range(1, search_pages.FIRST + 1))


def test_nothing_is_read_through_when_there_is_no_question_to_answer():
    """只搜公司名的，没有要答的事；没写到问的那样东西的，摆在最下面，不为它多花时间；财报一直不读。"""
    text = f"{QUEUE}\n{WHY}"
    for laid, options in (
        (_hiding(text), {"names": ("会员店",)}),
        ([(Piece(1, 19.0, text=text, aside=True), _hiding(text)[0][1])], {}),
        ([(Piece(1, 19.0, "filing", text=text), _hiding(text)[0][1])], {"official": {"filing"}}),
    ):
        reader = _Reader(利润都在会员费里=3.0)
        rerank.use_scorer(reader)
        assert _shown(laid, **options) == ["会员店门口又排队了"] and len(reader.read) <= 1


def test_a_passage_that_shows_nothing_but_a_name_goes_last():
    """「10. 青岛啤酒」是一张单子里的一行：搜的字全对上了，一句话都没说。"""
    laid = _said("10. 青岛啤酒", "青岛啤酒，南方的店还不多", "青岛啤酒没法涨价。", "青岛啤酒\n一年卖七百多万吨")
    rerank.use_scorer(_Reader(青岛啤酒=3.0))
    assert _order(laid, "青岛啤酒") == [2, 3, 4, 1]


def test_only_the_company_was_asked_for_so_what_does_not_name_it_goes_last():
    """名字在群友说的那句里，网页不摆：搜「京东」，读者看到的是方伟在说酒店。标题写着它的算写着。"""
    laid = _said("酒店靠的是会员。", "京东的仓库是自己的。", "靠的是仓配一体，毛利低。", "JD 的毛利不高。")
    laid[2] = (Piece(3, 17.0, title="京东凭什么"), laid[2][1])
    rerank.use_scorer(_Reader(酒店=3.0))
    assert _order(laid, "京东 商业模式 怎么赚钱", names=("京东", "jd")) == [2, 3, 4, 1]
    # 还写了别的字的，答得上就行，不看名字。
    assert _order(laid, "京东为什么自己建仓库") == [1, 2, 3, 4]


def test_filings_keep_their_places_and_the_model_does_not_read_them():
    laid = _said("排队的人很多。", "营业收入 5,472。", "利润都在会员费里。")
    laid[1] = (Piece(2, 18.0, "filing"), laid[1][1])
    reader = _Reader(会员费=3.0, 营业收入=9.0)
    rerank.use_scorer(reader)
    assert _order(laid, official={"filing"}) == [3, 2, 1]
    assert [len(texts) for _question, texts in reader.read] == [2]


def test_a_model_that_cannot_read_changes_nothing():
    laid = _said("会员店门口又排队了。", "停车场很大。", "利润都在会员费里。")

    def broken(*_):
        raise RuntimeError("坏了")

    for scorer in (broken, lambda *_: lambda: None, lambda *_: lambda: 1 / 0, None):
        rerank.use_scorer(scorer)
        assert _order(laid) == [1, 2, 3]


def test_a_paragraph_told_before_gives_way_to_what_else_that_article_says():
    groups = [(1.0, ["聚合者"]), (1.0, ["利润"])]
    first = "聚合者的利润来自直接握住用户：供给方多了，用户体验更好，来的用户更多，供给方就更离不开它。"
    again = "聚合者的利润来自直接握住用户：供给方越多，用户体验越好，来的用户也越多，供给方就越离不开它。"
    own = "聚合者的利润也有上限：监管一来，佣金就得降，因为供给方都去告它。"
    other = "聚合者要是不赚钱，多半是供给方太集中，利润都让供给方拿走了。"
    texts = {9.0: first, 8.0: again + own, 7.0: again + "下面说点别的。", 6.0: other}

    def lay(fragment, told=""):
        return readable.excerpt(readable.tidy(texts[fragment.score]), groups, size=60, told=told)

    pieces = [Piece(1, 9.0), Piece(2, 8.0), Piece(3, 7.0, more=2), Piece(3, 6.0)]
    out = search_pages._best_first([(piece, lay(piece)) for piece in pieces], set(), lay)
    # 第二篇引的是同一段，摆它自己接着说的那句。第三篇的第一处除了引的那段没有别的，不列，
    # 「本文另有 2 处」改跟在它列着的那一处后面。
    assert [(piece.article_id, piece.more, shown.text) for piece, shown in out] == [
        (1, 0, first), (2, 0, own), (3, 2, other)]
    # 后面那条多说了不少的照列。
    longer = first + "所以它可以向供给方收钱，供给方要么交佣金，要么买广告，两样都躲不开，这才是它的利润。"
    laid = [(Piece(1, 9.0), lay(Piece(1, 9.0))), (Piece(4, 5.0), readable.Shown((((longer, ""),),), len(longer), 0))]
    assert search_pages._told_once(laid, lay) == laid


def test_a_sentence_already_underlined_gives_way_even_inside_another_passage():
    """作者在几篇里引自己写过的同一句，前后带的话不一样：整段比不像，画线的还是那一句。"""
    groups = [(3.0, ["青石洗衣"]), (2.0, ["护城河"])]
    first = (
        "青石洗衣自己就是这张取送网最大的客户。我预计它会把取送网开放给别的店，这会提高规模收益，"
        "进而加深青石洗衣最终的护城河。"
    )
    quote = "我预计公司会把取送网开放给别的店使用，这会提高规模回报，进而加深青石洗衣最终的护城河。"
    own = "不过青石洗衣的护城河有缺口：住得近的客人，自己走两步就把衣服送到隔壁去了。"
    texts = {
        1: first, 2: "去年它添了两百辆车，还租下一座旧仓库改成分拣中心，这两件事我都没有料到。" + quote + own,
        3: "上个月的新闻说它在谈第二座仓库，这让我想起那篇旧文章。" + quote,
        4: "青石洗衣的护城河是取送网：别人要从头铺一张，单子不够就天天亏钱，因为车和人都得先养着。",
        5: quote + "青石洗衣的护城河就是这张取送网：别人从头铺一张，单子不够天天亏钱，车和人都得先养着。"
        "要是哪天有人肯亏三年，青石洗衣的护城河也就浅了。",
    }

    def lay(fragment, told=""):
        return readable.excerpt(readable.tidy(texts[fragment.article_id]), groups, size=60, told=told)

    laid = [(Piece(n, 10.0 - n), lay(Piece(n, 10.0 - n))) for n in texts]
    assert not any(readable.alike(shown.text, laid[0][1].text) for _piece, shown in laid[1:])
    assert all("加深青石洗衣最终的护城河" in shown.key for _piece, shown in laid[:3])
    out = {piece.article_id: shown for piece, shown in search_pages._best_first(laid, set(), lay, groups)}
    # 第二篇换成它自己接着说的那句，引的那句也不带出来；第三篇没有别的，不列；第四篇说的是另一件事；
    # 第五篇引了两句，前面两条各说过一句，再往下换。
    assert sorted(out) == [1, 2, 4, 5] and out[1] is laid[0][1] and out[4] is laid[3][1]
    assert "缺口" in out[2].text and "规模回报" not in out[2].text and out[2].key
    assert out[5].text == "要是哪天有人肯亏三年，青石洗衣的护城河也就浅了。"
    # 点名要的财报每一份都列。
    named = [(Piece(n, 1.0, asked=True), shown) for (_piece, shown), n in zip(laid[:3], (1, 2, 3), strict=True)]
    assert search_pages._told_once(named, lay, groups) == named


def _plain(words):
    return re.sub(r"<[^>]+>", "", str(words))


def test_words_fold_the_rest_and_escape_the_original():
    lines = ["开头一句 <b>不是标签</b>。", "开市客靠会员费赚钱，所以不加价。后面还有很多话。", "最后一句。"]
    every = readable.units(lines)
    shown = readable.show(lines, every[1], every[1], (1, 0, 11))
    html = str(search_pages.words(shown))
    assert '<p class="rest">开头一句 &lt;b&gt;不是标签&lt;/b&gt;。</p>' in html
    assert "<p><mark>开市客靠会员费赚钱，所</mark>以不加价。" in html
    assert '<span class="rest">后面还有很多话。</span></p>' in html
    assert '<p class="rest">最后一句。</p>' in html
    assert "……" not in html


def _filing(lines, first, last, key=None):
    every = readable.units(lines)
    return str(search_pages.words(readable.filed(readable.show(lines, every[first], every[last], key))))


def test_rows_of_a_filing_go_back_into_a_table():
    lines = [
        "（百万美元）", "收入：", "会员费〔Fees〕：2026年 5,907；2025年 $(5,323)", "合计：2026年 9；2025年 —",
        "（千人）", "会员数：2026年 84,600",
    ]
    assert _filing(lines, 2, 2, (2, 0, 3)) == (
        '<p class="unit">（百万美元）</p><div class="figures"><table>'
        '<thead><tr><td></td><th scope="col">2026年</th><th scope="col">2025年</th></tr></thead><tbody>'
        '<tr class="rest"><th scope="row" colspan="3">收入</th></tr>'
        '<tr><th scope="row"><mark>会员费<span class="gloss">〔Fees〕</span></mark></th>'
        "<td>5,907</td><td>$(5,323)</td></tr>"
        '<tr class="rest"><th scope="row">合计</th><td>9</td><td>—</td></tr></tbody></table></div>'
        # 只有一个数的一行不排成表；整张表都收着的，表头也收着。
        '<p class="rest">（千人）</p><p class="rest">会员数：2026年 84,600</p>')
    assert '<div class="figures rest"><table><thead><tr><td></td>' in _filing(lines, 5, 5)


def test_other_columns_start_another_table_and_a_wide_one_can_be_slid():
    lines = ["收入：2026年 1；2025年 2", "北美：收入 1；成本 2；费用 3；利润 4", "欧洲：收入 1；成本 2；费用 3；利润 4",
             "公司靠会员费赚钱；货按成本价卖。"]
    html = _filing(lines, 0, 3)
    assert html.count("<table>") == 2 and html.count('role="region"') == 1
    assert html.endswith("<p>公司靠会员费赚钱；货按成本价卖。</p>")
    # 列名太长要折行：折在月、止后面，不把「52周」拆开。
    dated = _filing(["收入：2026年8月30日止52周 1；2025年8月31日止52周 2"], 0, 0)
    assert '<th scope="col">2026年<wbr>8月<wbr>30日止<wbr>52周</th>' in dated


def test_one_long_row_stands_up():
    """只有一行、列又多的（「收入：国内 …；海外 …」），横着摆在手机上只看得到前两列：竖过来，一个地方一行。"""
    row = "收入：2026年 国内 700；2026年 海外〔Abroad〕 300；2026年 其他 —；2026年 合计 1,000"
    stood = (
        '<div class="figures{}"><table><thead><tr><td></td><th scope="col">2026年</th></tr></thead><tbody>'
        '<tr><th scope="row" colspan="2">收入</th></tr><tr><th scope="row">国内</th><td>700</td></tr>'
        '<tr><th scope="row">海外<span class="gloss">〔Abroad〕</span></th><td>300</td></tr>'
        '<tr><th scope="row">其他</th><td>—</td></tr><tr><th scope="row">合计</th><td>1,000</td></tr>'
        "</tbody></table></div>")
    assert _filing([row], 0, 0) == stood.format("")
    # 同一张表还有别的行收着的：展开以后换成原来的样子。
    more = "成本：2026年 国内 400；2026年 海外〔Abroad〕 200；2026年 其他 —；2026年 合计 600"
    html = _filing([row, more], 0, 0)
    assert html.startswith(stood.format(" cut") + '<div class="figures rest" tabindex="0"')
    assert html.count("<td>700</td>") == 2 and html.count("<td>600</td>") == 1
    # 几期都有的，一期一列；列名拆不成「哪一期、哪里」的，整个列名写一行。
    both = _filing(["收入：2026年 国内 7；2026年 海外 3；2025年 国内 6；2025年 海外 2"], 0, 0)
    assert '<tr><th scope="row">海外</th><td>3</td><td>2</td></tr>' in both and both.count('scope="col"') == 2
    mixed = _filing(["收入：按产品 雨伞 6；按产品 雨衣 4；按地区 国内 7；按地区 国外 3"], 0, 0)
    assert '<tr><th scope="row">按地区 国外</th><td>3</td></tr>' in mixed and "<thead>" not in mixed
    # 两列名字一样的（一列金额、一列百分比），两个数都在。
    same = _filing(["收入：2026年 9；2025年 8；变动 1；变动 12.5%"], 0, 0)
    assert '<th scope="row">变动</th><td>1</td></tr><tr><th scope="row">变动</th><td>12.5%</td>' in same


def test_why_it_changed_goes_under_its_figures():
    """「变动原因」是最后一列，照原样摆要往右滑才看得到：在它那几个数下面另起一行。列名还写在每个数上，手机上一行拆成一段。"""
    lines = ["应收账款：期末 56；期初 37；变动率 52.6%；变动原因 主要是<海外>业务增加；同时，备货多了",
             "存货：期末 22；变动率 60.1%", "预付款项：期末 7；期初 5；变动率 55.6%；变动原因 主要是材料的预付款增加"]
    why = '<tr class="why{}"><td colspan="4"><span>变动原因</span> {}</td></tr>'
    html = _filing(lines, 0, 1)
    assert html.startswith('<div class="figures told"><table><thead>')
    assert (
        '<tr><th scope="row">应收账款</th><td data-name="期末">56</td><td data-name="期初">37</td>'
        '<td data-name="变动率">52.6%</td></tr>' + why.format("", "主要是&lt;海外&gt;业务增加；同时，备货多了")
        + '<tr><th scope="row">存货</th><td data-name="期末">22</td><td></td><td data-name="变动率">60.1%</td></tr>'
    ) in html
    assert html.count(why.format(" rest", "主要是材料的预付款增加")) == 1
    # 列多、只有一行的竖过来摆，原因在最后。
    stood = _filing(["销售费用：2026年 6；2025年 5；增减 1；变动率 20.0%；情况说明 广告费增加"], 0, 0)
    assert stood.endswith(
        '<tr class="why"><td colspan="2"><span>情况说明</span> 广告费增加</td></tr></tbody></table></div>')


def test_a_reason_that_says_nothing_stays_in_its_column():
    """「无重大变化」「--」另起一行，行行底下都是一句空话。照原来的样子是最后一列；同一张表里说了的，照样另起一行。"""
    idle = ["销售费用：2026年 6；2025年 5；变动说明 无重大变化", "管理费用：2026年 4；2025年 4；变动说明 --"]
    html = _filing(idle, 0, 1)
    assert html.startswith('<div class="figures"><table><thead>') and "why" not in html
    assert '<th scope="col">变动说明</th></tr></thead>' in html
    assert '<tr><th scope="row">销售费用</th><td>6</td><td>5</td><td>无重大变化</td></tr>' in html
    mixed = _filing([*idle, "研发费用：2026年 9；2025年 5；变动说明 新开了实验室"], 0, 2)
    assert mixed.startswith('<div class="figures told"') and '<td data-name="变动说明">--</td></tr>' in mixed
    assert mixed.endswith(
        '<td data-name="2025年">5</td><td></td></tr>'
        '<tr class="why"><td colspan="4"><span>变动说明</span> 新开了实验室</td></tr></tbody></table></div>')


def test_what_columns_share_is_written_once():
    """「截至9月30日止三个月」底下「2026年」「2025年」：每列都写全，手机上光列名就占五六行。"""
    lines = ["收入：截至9月30日止三个月 2026年 9；截至9月30日止三个月 2025年 7；变动 28.6%",
             "成本：截至9月30日止三个月 2026年 6；截至9月30日止三个月 2025年 5；变动 20.0%"]
    assert _filing(lines, 0, 1).startswith(
        '<div class="figures"><table><thead><tr><td rowspan="2"></td>'
        '<th scope="colgroup" colspan="2"><span>截至9月<wbr>30日止三个月</span></th>'
        '<th scope="col" rowspan="2">变动</th></tr>'
        '<tr><th scope="col">2026年</th><th scope="col">2025年</th></tr></thead><tbody>')
    # 英文列名头一个词一样的，拆开不成话。
    loans = _filing([f"{name}：Term loans 5；Term deposits 6" for name in ("2026年", "2025年")], 0, 1)
    assert '<tr><td></td><th scope="col">Term loans</th><th scope="col">Term deposits</th></tr>' in loans


def test_a_row_with_an_empty_cell_stays_in_its_table():
    """「收入」不写占收入百分之几，段落里就少一格：还是一张表，那一格空着。"""
    lines = ["收入：2026年 金额 900；2025年 金额 700；变动 28.6%",
             "溢利：2026年 金额 90；2026年 占收入 10.0%；2025年 金额 35；2025年 占收入 5.0%；变动 157.1%",
             "股息：2025年 金额 12"]
    html = _filing(lines, 0, 2)
    assert html.count("<table>") == 1
    assert "<tr><th scope=\"row\">收入</th><td>900</td><td></td><td>700</td><td></td><td>28.6%</td></tr>" in html
    assert "<tr><th scope=\"row\">股息</th><td></td><td></td><td>12</td><td></td><td></td></tr>" in html
    # 有两种对法的（两列都叫「变动」）、列名对不上的，另起一张。
    twice = ["收入：2026年 9；变动 3%；2025年 7；变动 2%", "成本：2026年 6；变动 1%"]
    assert _filing(twice, 0, 1).count("<table>") == 2
    assert _filing([lines[0], "门店：2026年 数目 9；2025年 数目 7"], 0, 1).count("<table>") == 2


def test_rows_in_an_article_stay_as_the_author_wrote_them():
    lines = ["收入：2026年 1；2025年 2", "成本：2026年 1；2025年 2"]
    every = readable.units(lines)
    html = str(search_pages.words(readable.show(lines, every[0], every[-1])))
    assert html == f"<p>{lines[0]}</p><p>{lines[1]}</p>"


def test_a_sentence_cut_at_a_comma_gets_dots_until_opened():
    line = "，".join(f"第{n}家店也是这样开起来的" for n in range(30)) + "。"
    shown = readable.excerpt([line], [(1.0, ("第0家",))])
    html = str(search_pages.words(shown))
    # 收着的时候逗号换成省略号，展开以后一个字不差。
    assert '<span class="cut">……</span><span class="rest">，</span>' in html
    assert _plain(html.replace('<span class="cut">……</span>', "")) == line


def test_a_numbered_point_does_not_look_cut_off():
    """长长一句数着「1、2、3」讲，从第三条摆起：它自己就是开头，前面不写省略号。从半句上起的照写。"""
    before = "1.东西卖得便宜，" + "搬一次货就上架，" * 9
    counted = before + "3.店开在城郊，房租低，停车也方便。"
    at = readable.Unit(0, len(before), len(counted))
    assert "……" not in search_pages.words(readable.show([counted], at, at))
    plain = before + "店开在城郊，房租低，停车也方便。"
    at = readable.Unit(0, len(before), len(plain))
    assert '<span class="cut">……</span>店开在城郊' in search_pages.words(readable.show([plain], at, at))


def _page(name="search.html", **extra):
    env = Environment(
        loader=FileSystemLoader(search_pages.__file__.rsplit("/", 1)[0] + "/templates"),
        autoescape=select_autoescape(["html"]),
    )
    env.globals["asset"] = asset_url
    env.tests["english"] = is_english
    context = {
        "title": "搜索 腾讯", "canonical": "https://investment.zldong.com/search?q=x", "nav": "search",
        "public_host": "investment.zldong.com", "sample_banner": False, "sources": [], "active_source": "",
        "query": "腾讯", "subject": "", "whole_href": "/search?q=x",
        "one_article": False, "kept": {}, "dates": INFO, "when": search_pages._periods(date(2026, 12, 23), INFO),
        "who": search_pages.who_wrote(SOURCES, {}, INFO), "passages": [], "results": [], "view": "passage",
        "ask_href": "/ask?q=x", "who_href": "/search?q=x", "when_href": "/search?q=x", "llm_ready": True,
        "count": "2 段原文，来自 1 篇", "switch": {"text": "按文章显示", "href": "/search?q=x&view=article"},
        "page": 1, "pages": 1, "page_href": "/search?q=x&page=",
    }
    return env.get_template(name).render(**{**context, **extra})


ITEM = {
    "url": "/articles/7?chunk=3#c-3", "author": "方伟", "date": "2026-11-01", "iso": "2026-11-01",
    "title": "腾讯的广告", "heading": "视频号", "hidden": 3, "more": 2,
    "words": Markup('<p>广告靠时长。<span class="rest">后面。</span></p>'),
    "more_href": "/search?q=x&article=7",
}


def test_a_passage_is_read_in_place_and_the_title_leads_to_the_article():
    html = _page(passages=[ITEM])
    said = html.split('<li class="said">', 1)[1].split("</li>", 1)[0]
    assert '<a href="/authors/%E6%96%B9%E4%BC%9F">方伟</a><time datetime="2026-11-01">2026-11-01</time>' in said
    assert '<p>广告靠时长。<span class="rest">后面。</span></p>' in said
    assert '<h2 class="from"><a href="/articles/7?chunk=3#c-3">腾讯的广告</a></h2>' in said
    assert "<span>视频号</span>" in said
    assert 'aria-expanded="false" data-closed="展开 3 字">展开 3 字</button>' in said
    assert '<a href="/search?q=x&amp;article=7">本文另有 2 处</a>' in said
    # 标题、谁写的、原文，挨着往下排。
    assert said.index("腾讯的广告") < said.index("方伟") < said.index("广告靠时长。")


def test_what_the_ai_picked_reads_before_where_it_is_from():
    """AI 挑出来的：先是原文，编号、作者和标题在下面；开头的小数字跳到这一段。"""
    groups = [{"title": title, "items": [ITEM | {"number": at, "opener": "上下文"}]}
              for at, title in enumerate(("时长换来广告", "", "别人学不走"), 1)]
    made = {"id": 7, "status": "done", "whole": True, "title": "腾讯怎么赚钱", "lead": "广告靠时长。", "picked": 3,
            "groups": groups, "resend": {}, "same": {}}
    html = _page("ask_made.html", made=made, panel={"days": [], "more": False}, scope_fields={}, nonce="n1")
    assert re.findall('<h2 id="(.+?)">(.+?)</h2>', html) == [("g-1", "时长换来广告"), ("g-3", "别人学不走")]
    said = html.split('id="p-3"', 1)[1].split("</li>", 1)[0]
    assert said.index("广告靠时长。") < said.index('<span class="no">3</span>') < said.index("《腾讯的广告》")
    assert 'data-closed="上下文">上下文</button>' in said
    # 原文里自己带着书名号的，不再套一层。
    groups[0]["items"][0]["title"] = "读《基业长青》"
    again = _page("ask_made.html", made=made, panel={"days": [], "more": False}, scope_fields={}, nonce="n1")
    assert "读《基业长青》" in again and "《读《基业长青》》" not in again


def test_one_box_and_two_quiet_selects():
    html = _page(passages=[ITEM])
    head = html.split('<form class="find-head"', 1)[1].split("</form>", 1)[0]
    assert '<textarea id="q" name="q" rows="1" maxlength="500"' in head and ">腾讯</textarea>" in head
    assert '<select name="who" aria-label="作者"><option value="">全部作者</option>' in head
    assert '<option value="" selected>不限时间</option>' in head
    assert '<div class="dates" hidden>' in head
    # 选了自己定的一段日期，日期框露出来。
    own = INFO | {"from": "2025-03-01"}
    html = _page(passages=[ITEM], dates=own, when=search_pages._periods(date(2026, 12, 23), own))
    assert '<div class="dates">' in html and '<input type="date" name="from" value="2025-03-01">' in html
    # 只在一篇里找的不列作者和时间。
    html = _page(passages=[ITEM], one_article=True, subject="《腾讯的广告》", kept={"article": 7})
    assert 'name="who"' not in html and '<input type="hidden" name="article" value="7">' in html
    assert "搜索范围：《腾讯的广告》" in html


def test_the_left_column_has_the_same_choices_as_the_selects():
    who = search_pages.who_wrote(SOURCES, {"mp": 12, "star": 30, "late": 5}, INFO | {"author": "方伟"})
    html = _page(passages=[ITEM], who=who, who_href="/search?q=x&from=2026-01-01", when_href="/search?q=x&author=y")
    side = html.split('<aside class="split-side"', 1)[1].split("</aside>", 1)[0]
    value = "author%3A%E6%96%B9%E4%BC%9F"
    assert (f'href="/search?q=x&amp;from=2026-01-01&amp;who={value}" data-field="who" data-value="author:方伟"'
            ' aria-current="true"><span>方伟</span><small>42</small>') in side
    # 一组里只有一项选着：作者一项，时间一项。
    assert side.count('aria-current="true"') == 2
    head = html.split('<form class="find-head"', 1)[1].split("</form>", 1)[0]
    assert set(re.findall(r'data-value="([^"]*)"', side)) == set(re.findall(r'<option value="([^"]*)"', head))


def test_asking_the_ai_is_a_link_the_reader_follows():
    """搜索页上不放 AI 写的话，只有一个链接；库里没有它的财报的，才给一个交出去的按钮。"""
    html = _page(passages=[ITEM])
    assert '<a href="/ask?q=x">AI 整理</a>' in html and 'action="/ask"' not in html
    assert ">AI 整理<" not in _page(passages=[ITEM], llm_ready=False)
    read = _page(passages=[ITEM], read_before={"href": "/ask/7", "text": "查看 AI 整理"})
    assert '<a href="/ask/7">查看 AI 整理</a>' in read and ">AI 整理<" not in read
    fetches = {"text": "用 AI 分析它的财报", "fields": {"q": "腾讯"}, "nonce": "n1", "minutes": 5}
    form = _page(passages=[ITEM], fetches=fetches).split('<form class="fetch"', 1)[1].split("</form>", 1)[0]
    assert 'action="/ask" method="post"' in form and '<input type="hidden" name="q" value="腾讯">' in form


def test_nothing_found_says_so_and_offers_the_whole_library():
    html = _page()
    assert "没有找到「腾讯」。" in html and "搜索全库" not in html
    assert 'class="fetch"' not in html and 'class="founds"' not in html
    html = _page(wider={"text": "搜索全库", "href": "/search?q=%E8%85%BE%E8%AE%AF"})
    assert '<a href="/search?q=%E8%85%BE%E8%AE%AF">搜索全库</a>' in html


OFFICIAL = frozenset({"filing"})


def _listed(*rows: str) -> list:
    """一页排好的几段。「作3」是作者的第 3 篇，「司7」是公司文件的第 7 篇；后面跟着「*」的是多出来的（beyond），「-」的
    没写到问的那样东西（aside），「?」的是公司答投资者的（answer）。"""
    laid = []
    for row in rows:
        source, number, kind = "filing" if row[0] == "司" else "mp", int(row[1:].rstrip("*-?")), row[-1]
        block = Passage(number, 0, "", f"第 {number} 篇里的一段话。", row, source, None)
        fragment = Fragment(number, row, source, None, "", "zh", block, [block], 1.0, False,
                            aside=kind == "-", beyond=kind == "*", answer=kind == "?")
        laid.append((fragment, search_pages.excerpt(fragment, ())))
    return laid


def test_a_row_is_shown_even_when_it_does_not_have_the_readers_word():
    """问「鞋的收入」，表里写的是「Footwear」：照「鞋」去找，会从写着「收入」的别的行摆起。"""
    table = ("（in millions〔百万美元〕）", "Revenues〔收入〕：", "Apparel〔服装〕：2026 $3,264；2025 $2,948",
             "Footwear：2026 $6,951；2025 $6,600", "Equipment：2026 $590；2025 $560",
             "Operating income〔经营利润〕：", "Apparel〔服装〕：2026 $664；2025 $548",
             "Footwear：2026 $1,951；2025 $1,600")
    block = Passage(1, 0, "", "\n".join(table), "财报", "filing", None)
    fragment = Fragment(1, "财报", "filing", None, "", "en", block, [block], 1.0, False, near=table[3],
                        under=("Revenues〔收入〕",), groups=((1.0, ["鞋"]), (1.0, ["收入"])))
    laid = search_pages.excerpt(fragment, (), filing=True)
    shown = laid.text.split("\n")
    assert shown[:3] == [table[0], table[1], table[3]] and table[2] not in shown and laid.key == table[3]


def _found(laid: list, more: int = 0) -> FragmentResult:
    """列出来的这一页，后面几页还有 more 段。"""
    fragments = [fragment for fragment, _shown in laid]
    return FragmentResult(fragments, len(laid) + more, len({one.article_id for one in fragments}) + more, [], None, {},
                          others=sum(one.aside for one in fragments))


def _names(laid: list) -> list[str]:
    return [fragment.title for fragment, _shown in laid]


def _with_own(laid: list, *own: str, more: int = 0) -> tuple[FragmentResult, list[str]]:
    said = [fragment for fragment, _shown in _listed(*own or ("司99",))]
    found, laid = search_pages._with_its_words(_found(laid, more), laid, said, OFFICIAL)
    return found, _names(search_pages._apart(laid, OFFICIAL))


def test_what_the_company_says_comes_after_three_authors():
    """本来分最高、摆在最前面的公司文件，让到它后面，隔开。"""
    found, names = _with_own(_listed("司7", "作1", "作2", "作3", "作4", "作5"))
    assert names == ["作1", "作2", "作3", "司99", "作4", "司7", "作5"]
    assert (found.total, found.articles, found.others) == (7, 7, 0)


def test_it_never_goes_among_the_ones_that_miss_the_company():
    found, names = _with_own(_listed("作1", "司7*", "作2-", "作3-"))
    assert names == ["作1", "司99", "司7*", "作2-", "作3-"]
    assert (found.total, found.others) == (5, 2)
    assert _with_own(_listed("作2-", "作3-"))[1] == ["司99", "作2-", "作3-"]


def test_the_same_document_is_not_listed_twice():
    found, names = _with_own(_listed("作1", "司99", "作2"))
    assert names == ["作1", "作2", "司99"] and (found.total, found.articles) == (3, 3)


def test_an_answer_comes_in_only_where_the_company_has_no_say_yet():
    """投资者正好问的就是它的那一段：前四段里已经有这家公司的文件，不动；没有的，在作者三段后面。"""
    def names(*rows: str) -> list[str]:
        return _with_own(_listed(*rows), "司99?")[1]

    assert names("司99", "作1", "作2", "作3", "作4") == ["司99", "作1", "作2", "作3", "作4"]
    assert names("作1", "作2", "司7", "作3", "作4") == ["作1", "作2", "司7", "作3", "作4"]
    assert names("作1", "作2", "作3", "作4", "司99") == ["作1", "作2", "作3", "司99?", "作4"]
    assert names("作1", "作2", "作3", "作4") == ["作1", "作2", "作3", "司99?", "作4"]
    assert names("作1", "司7*", "作2-") == ["作1", "司99?", "司7*", "作2-"]


def test_another_company_does_not_speak_for_it():
    laid = _listed("司7", "作1", "作2", "作3", "作4")
    laid[0] = (replace(laid[0][0], title="小鹿投资者问答（2026年8月20日）"), laid[0][1])
    own = replace(_listed("司99?")[0][0], title="小象投资者问答（2026年8月21日）")
    moved = search_pages._with_its_words(_found(laid), laid, [own], OFFICIAL)[1]
    assert [name[:2] for name in _names(moved)] == ["作1", "作2", "作3", "小象", "小鹿", "作4"]


def test_an_announcement_is_not_moved_back():
    """「雷军增持小米」：问的那份公告本来就在头一段，作者没写这件事，不让到作者三段后面。"""
    title = "小象公告（2026年8月21日，老板自己买了股票）"

    def names(*rows: str) -> list[str]:
        laid = [(replace(one, title=title) if one.title == "司99" else one, shown) for one, shown in _listed(*rows)]
        own = replace(_listed("司99")[0][0], title=title)
        return [name[:2] for name in _names(search_pages._with_its_words(_found(laid), laid, [own], OFFICIAL)[1])]

    assert names("司99", "作1", "作2", "作3") == ["小象", "作1", "作2", "作3"]
    assert names("作1", "司99", "作2", "作3") == ["作1", "小象", "作2", "作3"]
    assert names("作1", "作2", "作3", "作4", "司99") == ["作1", "作2", "作3", "小象", "作4"]


def test_a_full_page_loses_its_last_passage():
    laid = _listed(*(f"作{number}" for number in range(1, 21)))
    found, names = _with_own(laid, more=30)
    assert len(names) == search_pages.PAGE_SIZE and "作20" not in names and names[3] == "司99"
    assert (found.total, found.articles) == (50, 50)  # 去掉一段、加上一段


def test_it_counts_as_one_of_the_three_company_documents():
    laid = _listed("司7", "司8", "司9", *(f"作{number}" for number in range(1, 13)))
    names = _with_own(laid)[1]
    assert [at for at, name in enumerate(names) if name.startswith("司")] == [3, 5, 10, 15]
    assert names[-1] == "司9"  # 第四份排到最后


def test_two_passages_of_its_own_words_are_kept_apart():
    """问怎么赚钱的：先是它怎么说，隔开以后是按业务分的收入那几行。两段都算在三份里。"""
    laid = _listed("司70", "司80", *(f"作{number}" for number in range(1, 9)))
    found, names = _with_own(laid, "司99", "司98")
    assert names == ["作1", "作2", "作3", "司99", "作4", "司98", "作5", "作6", "作7", "作8", "司70", "司80"]
    assert (found.total, found.articles) == (12, 12)
    # 两段出自同一份的，本来摆着的那一段换掉。
    found, names = _with_own(_listed("作1", "司99", "作2"), "司99", "司99")
    assert names == ["作1", "作2", "司99", "司99"] and (found.total, found.articles) == (4, 3)
    laid = _listed("作1", "作2")
    assert search_pages._with_its_words(_found(laid), laid, [], OFFICIAL)[1] is laid


def test_a_company_that_never_says_it_steps_back():
    """通读过它的财报、问的这样没有像样的（None）：碰上几个词的那几段排到写到它的作者后面，一段不少。"""
    laid = _listed("司7", "作1", "作2", "司8", "作3", "作4", "作5-")
    found, moved = search_pages._with_its_words(_found(laid), laid, None, OFFICIAL)
    assert _names(moved) == ["作1", "作2", "作3", "作4", "司7", "司8", "作5-"]
    assert (found.total, found.articles, found.others) == (7, 7, 1)


def test_a_number_about_the_same_business_stays_after_three_authors():
    """「李宁服装利润」：公司没报服装赚多少，写着服装收入的那张表还有用，留在作者三段后面。只提到服装的、写着别的业务的数的，
    照样往后放。问的是整个公司的（things 是空的），没有哪一段算。"""
    def names(*said: str, things=((1.0, ["服装"]),)) -> list[str]:
        laid = _listed("司7", "作1", "作2", "司8", "作3", "作4", "作5")
        for at, text in zip((0, 3), said, strict=True):
            fragment = laid[at][0]
            block = replace(fragment.peak, body=text)
            fragment = replace(fragment, peak=block, blocks=[block])
            laid[at] = fragment, search_pages.excerpt(fragment, (), filing=True)
        moved = search_pages._with_its_words(_found(laid), laid, None, OFFICIAL, things)[1]
        return _names(search_pages._apart(moved, OFFICIAL))

    mention, shoes = "我们的服装设计获得多个奖项。", "鞋类：2026年 14,300；2025年 13,400"
    table = f"服装：2026年 7,140；2025年 7,066\n{shoes}"
    behind = ["作1", "作2", "作3", "作4", "作5", "司7", "司8"]
    assert names(table, mention) == ["作1", "作2", "作3", "司7", "作4", "作5", "司8"]
    assert names(mention, table) == ["作1", "作2", "作3", "司8", "作4", "作5", "司7"]
    assert names(mention, f"{mention}\n{shoes}") == behind
    assert names(table, table, things=()) == behind


def test_company_documents_stay_apart_after_the_page_is_sorted():
    laid = _listed("司7", "司8", "作1", "作2", "作3", "作4", "作5", "司9*", "作6-")
    names = _names(search_pages._apart(laid, OFFICIAL))
    assert names == ["司7", "作1", "作2", "作3", "作4", "司8", "作5", "司9*", "作6-"]


def test_the_line_above_says_how_many_passages_mention_it():
    def found(total, others, lacking="药明生物", authors=(), partly=(), by_words=False):
        return SimpleNamespace(
            total=total, articles=9, others=others, lacking=lacking, partly=partly, by_words=by_words, trades=0,
            query=SimpleNamespace(authors=list(authors)))

    assert search_pages._written(found(30, 0, ""), 20, 0) == ("30 段原文，来自 9 篇文章", "")
    # 两堆各写页面上摆了几段：说的是同一件事的收掉了，不照搜出来的数写。
    assert search_pages._written(found(20, 18), 1, 17) == (
        "1 段原文提到药明生物", "以下 17 段未提到药明生物，语义相近")
    # 英文名字两边空一格。
    assert search_pages._written(found(20, 20, "Meta", ["Ben Thompson"]), 0, 20) == (
        "Ben Thompson 没有直接提到 Meta 的原文，以下 20 段语义相近", "")
    assert search_pages._written(found(6, 6, "好利来"), 0, 6)[0] == "没有直接提到好利来的原文，以下 6 段语义相近"
    # 名字拆成几个词去找的，说清楚只写着哪几个词。
    halves = ("海螺", "水泥")
    assert search_pages._written(found(20, 18, "海螺水泥", partly=halves), 2, 18) == (
        "2 段原文提到海螺水泥", "以下 18 段只提到「海螺」或「水泥」，或语义相近")
    assert search_pages._written(found(9, 9, "海螺水泥", partly=halves[1:], by_words=True), 0, 9) == (
        "没有直接提到海螺水泥的原文，以下 9 段只提到「水泥」", "")


def test_the_line_above_says_whose_trades_come_first():
    def line(kind, wants="", what="", person="", unit="段"):
        terms = [SimpleNamespace(text=person, person=True, kind="word")] if person else []
        terms += [SimpleNamespace(text=what, person=False, kind="company")] if what else []
        return search_pages._ahead(SimpleNamespace(
            trades=8, query=SimpleNamespace(trades=Asked(kind, wants), terms=terms, authors=["方伟"])), unit)

    assert line("buy") == "，优先显示方伟买入、持有的 8 段，最新在前"
    assert line("sell", person="段永平", unit="篇") == "，优先显示段永平卖出的 8 篇，最新在前"
    # 点了公司的，说没买的也在里面；问什么价、什么时候的，写着的在前。
    assert line("buy", what="小米") == "，优先显示提到方伟是否买入小米的 8 段，最新在前"
    assert line("buy", "not", "小米") == "，优先显示提到方伟未买入小米的 8 段，最新在前"
    assert line("sell", "not", "茅台", "段永平") == "，优先显示提到段永平未卖出茅台的 8 段，最新在前"
    assert line("buy", "price", "腾讯") == "，优先显示提到方伟是否买入腾讯的 8 段，含价格的在前"
    assert line("hold", "cost", "腾讯") == "，优先显示提到方伟是否持有腾讯的 8 段，含成本的在前"
    assert line("buy", "date", "Meta") == "，优先显示提到方伟是否买入 Meta 的 8 段，含日期的在前"


def test_the_ones_that_never_mention_it_are_listed_apart():
    aside = {**ITEM, "aside": True, "title": "别家的生意"}
    line = "下面 2 段没写到药明生物，语义相近"
    html = _page(passages=[{**ITEM, "aside": False}, aside, aside], asides=line)
    named, rest = html.split('<ol class="founds">')[1:]
    assert named.count('<li class="said">') == 1 and rest.count('<li class="said">') == 2
    assert f'<p class="count apart"><span>{line}</span></p>' in named and "别家的生意" not in named
    # 一段都没写到它的，第一行已经说了，中间不再说一遍。
    assert _page(passages=[aside, aside], asides=line).count('<p class="count">') == 1


def test_nothing_about_it_here_leads_to_the_whole_library():
    def leads(raw="药明生物", authors=(), **base):
        query = SimpleNamespace(raw=raw, authors=list(authors))
        kept = {"q": raw, "author": "", "source": "", "company": "", "from": "", "to": "", **base}
        wider = search_pages._wider(SimpleNamespace(query=query), kept)
        return wider and (wider["text"], parse_qs(urlsplit(wider["href"]).query))

    assert leads() is None
    assert leads(author="李四") == ("搜索全库", {"q": ["药明生物"]})
    # 问题里点了作者的，拿掉他的名字和「怎么看」；只写了他的名字，就没有别的可找。
    assert leads("李四怎么看药明生物的护城河", ["李四"]) == ("其他作者的观点", {"q": ["药明生物的护城河"]})
    assert leads("李四怎么看", ["李四"]) is None


def test_a_section_name_that_only_repeats_the_title_is_left_out():
    title = "青石洗衣不请店员：省下的是工资，丢的是谁"
    for same in (title, "青石洗衣不请店员： 省下的是工资...", "青石洗衣不请店员…", "", None, "长" * 41):
        assert passages.heading(same, title) == "", same
    # 真是一节的名字，哪怕也是文章名开头那几个字，照写。
    for name in ("青石洗衣不请店员", "修理队...", "工资"):
        assert passages.heading(name, title) == name
