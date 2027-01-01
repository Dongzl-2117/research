"""公司自述、论点下面的「公司说」：读哪几章，照抄的原话怎么认，哪些请模型重抄。财报都是编的。

库和页面见 integration/test_filing_pages。
"""

import json
from datetime import UTC, date, datetime
from types import SimpleNamespace

import pytest

from researchlib import ask_chinese
from researchlib.filings import glossary, in_their_words, on_subjects, on_theses
from researchlib.filings.books import Filing, Paper
from researchlib.filings.in_their_words import Passage, checked, quoted, reading
from researchlib.filings.ledger import Period
from researchlib.llm import LLMError

SETTINGS = SimpleNamespace(display_timezone="Asia/Hong_Kong")


def filing(id_: int, title: str, end: date, span: str) -> Filing:
    came_out = datetime(end.year, end.month, end.day, tzinfo=UTC)
    return Filing(id_, title, 1, Period.of(title, end, span, "hk"), came_out, "")


YEAR = filing(1, "2025年年度报告", date(2025, 12, 31), "FY")
HALF = filing(2, "2026年中期业绩公告", date(2026, 6, 30), "H1")
OLD_YEAR = filing(4, "2020年年度报告", date(2020, 12, 31), "FY")
QUARTER = filing(3, "2026年第三季度业绩公告", date(2026, 9, 30), "Q")
SOLD = "我们向加盟商收取的特许权使用费只占收入的3%，其余来自向他们销售食材、包装和设备。该模式行之有效。"
SHUT = "报告期内，两国门店数量仍有所减少，但经营质量显著改善。前两大客户分别占本年收入的22%和17%"
FEE = 'We do not take ownership of inventory; sellers ship directly to buyers. Our "take rate" is a fee on each order.'


def passage(text: str, at: int = 5, one: Filing = YEAR) -> Passage:
    return Passage(one, at, "业务回顾", text, text)


PASSAGES = [passage(SOLD), passage(SHUT, 8), passage(FEE, 9, HALF)]


def reply(*words: tuple[str, int, str], point: str = "钱从哪来") -> str:
    """模型交回来的样子：一件要紧的事，下面是替它找来的几处。"""
    return json.dumps({"list": [{"point": point, "found": [
        {"name": name, "at": at, "say": say} for name, at, say in words]}]}, ensure_ascii=False)


@pytest.mark.parametrize(("heading", "told"), [
    ("业务回顾 › 门店网络", True),
    ("第三节 管理层讨论与分析 › 二、报告期内公司所处行业情况", True),
    ("Item 1. Business › Competition", True),
    ("Management's Discussion and Analysis › Cloud", True),
    ("综合收益表", False),
    ("财务报表附注 › 3. 收入", False),
    ("管理层讨论及分析 › 流动资金及财务资源", False),
    ("Item 1. Business › Available Information", False),
    ("Notes to Consolidated Financial Statements", True),  # 附注各条的标题才拦得住：里头是一张张表，成句的才留
    ("Item 8. Financial Statements › Note 4. Debt", False),
    ("Item 7. MD&A › Critical Accounting Estimates", False),
])
def test_only_chapters_about_the_business_are_read(heading, told):
    assert told is not any(in_their_words._NOT_TOLD.search(level) for level in heading.split(" › "))


@pytest.mark.parametrize(("filings", "short", "expected"), [
    ([QUARTER, HALF, YEAR], (), [1, 3]),
    ([QUARTER, HALF, YEAR], (3,), [1, 2]),  # 三季报只有表：用半年报
    ([QUARTER, HALF, YEAR], (2, 3), [1]),
    ([YEAR], (), [1]),
    ([QUARTER, HALF], (), [3]),  # 刚上市，还没出过年报
    ([QUARTER, HALF, OLD_YEAR], (), [3]),  # 年报早就不另发了的
    ([], (), []),
])
def test_the_year_and_the_newest_one_with_something_to_say(monkeypatch, filings, short, expected):
    monkeypatch.setattr(in_their_words, "prose", lambda _conn, one: [
        passage("话" * (100 if one.id in short else 2000), one=one)])
    assert [one.filing.id for one in reading(None, filings)] == expected


def paper(id_: int, title: str, kind: str, day: date) -> Paper:
    return Paper(id_, title, 1, kind, datetime(day.year, day.month, day.day, tzinfo=UTC), "")


BOOK = paper(20, "甲公司招股书（2018年9月）", "prospectus", date(2018, 9, 7))
TALKS = [paper(id_, f"甲公司投资者问答（{day.year}年{day.month}月{day.day}日）", "relations", day) for id_, day in (
    (13, date(2026, 10, 21)), (12, date(2026, 2, 3)), (11, date(2025, 12, 1)))]


def test_the_prospectus_and_the_latest_talks_are_read_after_the_reports(monkeypatch):
    """招股书就一份，多早都读；投资者问答只读最近十个月的，很久没登的不读。"""
    monkeypatch.setattr(in_their_words, "prose", lambda _conn, one: [passage("话" * 2000, one=one)])
    assert [one.filing.id for one in reading(None, [HALF, YEAR], [*TALKS, BOOK])] == [1, 2, 13, 12, 20]
    assert [one.filing.id for one in reading(None, [], [BOOK])] == [20]
    assert [one.filing.id for one in reading(None, [QUARTER, YEAR], [TALKS[-1], BOOK])] == [1, 3, 20]


CALLS = [paper(id_, f"甲公司业绩电话会（2026年第{number}季度）", "call", day) for id_, number, day in (
    (33, "三", date(2026, 10, 29)), (32, "二", date(2026, 7, 30)))]
INTERVIEWS = [paper(id_, f"甲公司管理层访谈（{day.year}年{day.month}月{day.day}日）", "talk", day) for id_, day in (
    (43, date(2026, 11, 12)), (42, date(2026, 9, 8)), (41, date(2026, 5, 14)))]


def test_the_newest_call_and_two_interviews_are_read(monkeypatch):
    """电话会讲的就是最近那份财报，读一场；访谈一场只谈一块业务，读两场。开了很久的不读。"""
    monkeypatch.setattr(in_their_words, "prose", lambda _conn, one: [passage("话" * 2000, one=one)])
    newest_first = sorted([*CALLS, *INTERVIEWS], key=lambda one: one.published_at, reverse=True)
    assert [one.filing.id for one in reading(None, [QUARTER, YEAR], newest_first)] == [1, 3, 43, 33, 42]
    old = [paper(31, "甲公司业绩电话会（2025年第三季度）", "call", date(2025, 10, 30))]
    assert [one.filing.id for one in reading(None, [QUARTER, YEAR], old)] == [1, 3]


@pytest.mark.parametrize(("before", "now", "done"), [
    ([1, 2], [YEAR, HALF], True), ([1, 2], [YEAR, QUARTER], False), ([1, 2, 3], [YEAR, QUARTER], True),
    ([1, 2], [YEAR, HALF, BOOK], False), ([1, 2, 20], [YEAR, HALF, BOOK], True),
    # 投资者问答隔几天就有新的，不为它重挑；上次一份也没读过的重挑。
    ([1, 2, 12], [YEAR, HALF, *TALKS[:2]], True), ([1, 2], [YEAR, HALF, *TALKS[:2]], False),
    ([1, 2, 11], [YEAR, HALF, TALKS[0]], False),
    # 新开了一场业绩电话会的重挑；访谈和投资者问答一样，不为新的一场重挑。
    ([1, 3, 32], [YEAR, QUARTER, CALLS[0]], False), ([1, 3, 33], [YEAR, QUARTER, CALLS[0]], True),
    ([1, 3, 33, 42], [YEAR, QUARTER, CALLS[0], *INTERVIEWS[:2]], True),
    ([1, 3, 33, 12], [YEAR, QUARTER, CALLS[0], TALKS[1], INTERVIEWS[0]], False),
])
def test_what_has_been_read_before_is_not_paid_for_again(before, now, done):
    assert in_their_words.same(before, [passage("话", one=one) for one in now]) is done


def test_a_very_long_filing_is_cut(monkeypatch):
    monkeypatch.setattr(in_their_words, "MOST", 250)
    monkeypatch.setattr(in_their_words, "prose", lambda _conn, one: [passage("话" * 100, at, one) for at in range(9)])
    assert [one.at for one in reading(None, [YEAR])] == [0, 1]


@pytest.mark.parametrize(("say", "text", "shown"), [
    ("我们向加盟商收取的特许权使用费只占收入的3%", SOLD, "我们向加盟商收取的特许权使用费只占收入的3%……"),
    ("我们向加盟商收取的特许权使用费只占收入的3%，其余来自向他们销售食材、包装和设备。", SOLD,
     "我们向加盟商收取的特许权使用费只占收入的3%，其余来自向他们销售食材、包装和设备。"),
    # 从半句抄起、抄到半句停：后面还有一个「但」，读者要看得出来。
    ("两国门店数量仍有所减少", SHUT, "……两国门店数量仍有所减少……"),
    ("前两大客户分别占本年收入的22%和17%", SHUT, "前两大客户分别占本年收入的22%和17%"),
    # 中间跳过一截的，几截都要按先后找得到。
    ("我们向加盟商收取的特许权使用费只占收入的3%……该模式行之有效。", SOLD,
     "我们向加盟商收取的特许权使用费只占收入的3%……该模式行之有效。"),
    ("该模式行之有效……我们向加盟商收取的特许权使用费", SOLD, None),
    # 引号、句末的点、大小写照原文写。
    ('our "take rate" is a fee on each order', FEE, 'Our "take rate" is a fee on each order.'),
    ("sellers ship directly to buyers.", FEE, "sellers ship directly to buyers."),
    ("只占收入的4%", SOLD, None),
    # 前面是圆点、编号的，就是从头抄起；句号前面空了一格的，也是抄到了底。
    ("我们自己送货", "下面几条：\n（3）我们自己送货 。", "我们自己送货"),
    ("sellers ship directly", "We own no stock.\n• sellers ship directly", "sellers ship directly"),
])
def test_what_is_shown_is_what_the_company_wrote(say, text, shown):
    assert quoted(say, text) == shown


def test_quotes_are_looked_up_word_for_word():
    kept, wrong, _points = checked(reply(
        ("卖给加盟商的食材", 1, SOLD[:SOLD.index("。") + 1]),
        ("两个大客户", 1, "前两大客户分别占本年收入的22%和17%"),  # 编号写错了，原话是对的
        ("成交才收费", 3, "sellers ship directly to buyers."),
        ("自营", 1, "我们自己经营全部门店"),
        ("加盟费", 1, "特许权使用费只占收入的3%"),
        ("", 1, "该模式行之有效。"),
    ), PASSAGES)
    assert [(one["name"], one["article_id"], one["ord"]) for one in kept] == [
        ("卖给加盟商的食材", 1, 5), ("两个大客户", 1, 8), ("成交才收费", 2, 9)]
    assert kept[1]["text"] == SHUT and kept[1]["title"] == "2025年年度报告" and kept[1]["zh"] == ""
    assert wrong == [
        "「自营」：「我们自己经营全部门店」在财报里找不到，要一字不差地照抄", "「加盟费」和前面一处抄的是同一句",
        "「」：「该模式行之有效。」在财报里找不到，要一字不差地照抄"]


def test_a_long_quote_is_sent_back():
    talk = "我们在每个城市先开一家直营店再放开加盟，" * 9
    words = "We ship each order from the nearest warehouse and charge the seller for storage " * 7
    kept, wrong, _points = checked(reply(("开店", 1, talk), ("仓储", 2, words)), [passage(talk), passage(words)])
    assert not kept and wrong == [f"「{name}」抄得太长，只留最说明问题的一两句" for name in ("开店", "仓储")]


def test_a_row_of_a_table_is_sent_back():
    """讲为什么的那一列写成了句子，这一行就混在成句的话里：单摆出来读不懂。只抄原因那半句的可以。"""
    why = "主要系牛肉涨价，加上新开的店还没回本。"
    row = f"利润总额_本报告期：变动比例（%） -56.65；主要原因 1、{why}"
    kept, wrong, _points = checked(reply(("利润", 1, row), ("牛肉涨价", 1, why)), [passage(row)])
    assert [one["said"] for one in kept] == [f"……{why}"]
    assert wrong == ["「利润」抄的是表格里的一行，单摆出来读不懂，要抄成句的话"]


@pytest.mark.parametrize("said", [
    "", "没有合适的", "[]", '{"list": "没有"}', '{"list": [3, null, {"point": "钱从哪来", "found": "没有"}]}',
    '{"list": [{"point": " ", "found": [{"name": "收费", "at": 1, "say": "该模式行之有效。"}]}]}', '{"words": [3]}'])
def test_a_reply_that_is_not_a_list_of_quotes(said):
    assert checked(said, PASSAGES).words == []


def test_each_quote_says_which_point_it_is_about():
    """没找到原话的事照样算一件：定稿时看得到空着的是哪一件。"""
    fee = {"name": "成交才收费", "at": 3, "say": "sellers ship directly to buyers."}
    kept, wrong, points = checked(json.dumps({"list": [
        {"point": "钱从商家来", "found": [fee]}, {"point": "货不归它", "found": []},
        {"point": "离不开两个大客户", "found": [dict(zip(("name", "at", "say"), GOOD, strict=True))]}]}), PASSAGES)
    assert [(one["name"], one["about"]) for one in kept] == [("成交才收费", 1), ("两个大客户", 3)] and not wrong
    assert points == ["钱从商家来", "货不归它", "离不开两个大客户"]


def answering(monkeypatch, *replies) -> list:
    left, asked = list(replies), []

    def chat(_settings, messages, *, usage, json_object):
        assert json_object
        asked.append(messages)
        usage["calls"] = usage.get("calls", 0) + 1
        return left.pop(0), "synthetic"

    monkeypatch.setattr(in_their_words, "chat", chat)
    return asked


GOOD = ("两个大客户", 2, "前两大客户分别占本年收入的22%和17%")
FROM = {"title": "2025年年度报告", "date": "2025-12-31"}


def dated(*words: tuple[str, int, str]) -> list[dict]:
    """海选交回来的几处，写着哪天出的。"""
    return [FROM | one | {"date": FROM["date"]} for one in checked(reply(*words), PASSAGES).words]


def test_the_model_sees_which_filing_and_chapter_a_passage_is_in(monkeypatch):
    asked = answering(monkeypatch, reply(GOOD))
    kept, wrong, points = in_their_words.pick(SETTINGS, in_their_words.PROMPT, "甲公司", PASSAGES, {})
    assert [one["name"] for one in kept] == ["两个大客户"] and not wrong and points == ["钱从哪来"] and len(asked) == 1
    system, given = (message["content"] for message in asked[0])
    assert "110 个汉字" in system and "60 个词" in system
    assert given.startswith("甲公司\n\n《2025年年度报告》，2025-12-31 发布\n\n## 业务回顾\n[1] 我们向加盟商")
    assert given.count("## 业务回顾") == 2 and "《2026年中期业绩公告》" in given and "\n[3] We do not take" in given


def test_a_wrong_quote_is_asked_for_once_more(monkeypatch):
    made_up = ("自营", 1, "我们自己经营全部门店")
    fee = ("成交才收费", 3, "sellers ship directly to buyers.")
    first = reply(GOOD, made_up)
    asked = answering(monkeypatch, first, reply(GOOD, fee, point="钱从加盟商来"))
    usage: dict = {}
    kept, wrong, points = in_their_words.pick(SETTINGS, in_their_words.PROMPT, "甲公司", PASSAGES, usage)
    assert [one["name"] for one in kept] == ["两个大客户", "成交才收费"] and not wrong and usage == {"calls": 2}
    assert points == ["钱从加盟商来"]
    assert asked[1][-2] == {"role": "assistant", "content": first}
    assert "- 「自营」：「我们自己经营全部门店」在财报里找不到" in asked[1][-1]["content"]


def test_a_worse_second_try_is_not_taken(monkeypatch):
    answering(monkeypatch, reply(GOOD, ("自营", 1, "我们自己经营全部门店")), "没有")
    kept, wrong, _points = in_their_words.pick(SETTINGS, in_their_words.PROMPT, "甲公司", PASSAGES, {})
    assert [one["name"] for one in kept] == ["两个大客户"] and len(wrong) == 1


def test_nothing_usable_is_a_failure_and_nothing_found_is_not(monkeypatch):
    made_up = reply(("自营", 1, "我们自己经营全部门店"))
    answering(monkeypatch, made_up, made_up, reply())
    with pytest.raises(LLMError, match="一处能用的也没交回来：「自营」"):
        in_their_words.pick(SETTINGS, in_their_words.PROMPT, "甲公司", PASSAGES, {})
    assert in_their_words.pick(SETTINGS, in_their_words.PROMPT, "甲公司", PASSAGES, {}) == ([], [], ["钱从哪来"])


def test_the_final_few_are_chosen_and_ordered(monkeypatch):
    """定稿只看摘出来的几处，挂在各自那件事下面。留哪几处、照什么顺序听它的，不认得的编号不算，一件事只留一处，没留的
    记下为什么。"""
    words = dated(("该模式", 1, "该模式行之有效。"), GOOD, ("成交才收费", 3, "sellers ship directly to buyers."))
    words[2] |= {"about": 3, "date": "2026-06-30"}
    asked = answering(monkeypatch, json.dumps(
        {"learn": {"A": "", "C": "货不归它，成交了才收钱"}, "keep": ["C", "K", "B", "A", 1], "drop": {"A": "空话"}}))
    heads = ["## 钱从哪来", "## 离了谁不行", "## 货归谁"]
    kept, why = in_their_words.choose(SETTINGS, in_their_words.CHOOSE, "甲公司", heads, words, {})
    assert [one["name"] for one in kept] == ["成交才收费", "两个大客户"]
    assert why == {"kept": ["货不归它，成交了才收钱", ""], "left": [
        {"name": "该模式", "said": "该模式行之有效。", "about": 1, "learn": "", "why": "空话"}]}
    assert asked[0][1]["content"] == (
        "甲公司\n\n## 钱从哪来\nA. 〔2025年年度报告，2025-12-31〕该模式：该模式行之有效。\n"
        "B. 〔2025年年度报告，2025-12-31〕两个大客户：前两大客户分别占本年收入的22%和17%\n\n"
        "## 离了谁不行\n（没找到）\n\n"
        "## 货归谁\nC. 〔2026年中期业绩公告，2026-06-30〕成交才收费：sellers ship directly to buyers.")
    assert in_their_words.choose(SETTINGS, in_their_words.CHOOSE, "甲公司", heads, [], {}) == ([], {})
    assert len(asked) == 1


@pytest.mark.parametrize(("said", "moved"), [
    ("增值服务业务毛利同比增长22%至人民币23亿元，受益于自研游戏的收入贡献增加。", True),
    ("整车毛利率为12.8%，相较而言，去年则为8.3%。按年增长主要由于不断降低成本。", True),
    ("手机毛利率由去年的11.1%下降至9.2%，主要是由于零部件涨价，惟部分被产品结构改善所抵销。", True),
    ("Other revenue decreased $218 million, to $1,066 million from $1,284 million.", True),
    ("移动游戏营业额为14.1亿元，同比减少主要由于去年基数较高。", True),
    ("广告收入靠新增的库存。用户平均年龄26岁，比去年大半岁；会员有2.5亿人。", False),  # 三样不在一句里
    ("特许权使用费只占收入的3%，其余来自向他们销售食材、包装和设备。", False),
    ("增值服务收入由我们和开发者对半分，广告收入全归我们，去年一共分出去 40 亿元。", False),
    ("Membership fees made up 70% of our operating income.", False),
])
def test_what_counts_as_only_a_figure_moving(said, moved):
    assert in_their_words.titled({"name": "毛利", "said": said}) == f"{'〔数〕' if moved else ''}毛利：{said}"


def test_only_one_figure_is_kept(monkeypatch):
    """「毛利同比增长22%，受益于……」概览下一块就有，最多留一处：后面那处。论点下面的「公司说」不管这个，争的常常就是数。"""
    figures = [f"{what}毛利同比增长22%，受益于规模扩大。" for what in ("游戏", "广告", "云")]
    words = [FROM | {"name": "", "said": said, "about": at} for at, said in enumerate((*figures, SOLD), start=1)]
    heads = [f"## {at}" for at in range(1, 5)]
    asked = answering(monkeypatch, *['{"keep": ["A", "B", "C", "D"]}'] * 2)
    kept, why = in_their_words.choose(SETTINGS, in_their_words.CHOOSE, "甲公司", heads, words, {})
    assert [one["about"] for one in kept] == [3, 4] and len(why["kept"]) == 2
    assert [one["about"] for one in why["left"]] == [1, 2]
    assert "A. 〔2025年年度报告，2025-12-31〕〔数〕：游戏毛利同比增长22%" in asked[0][1]["content"]
    kept, _why = in_their_words.choose(
        SETTINGS, on_theses.CHOOSE, "甲公司", heads, words, {}, lambda one: one["said"])
    assert len(kept) == 4 and "〔数〕" not in asked[1][1]["content"]


@pytest.mark.parametrize("said", ["都留", "{}", '{"keep": "A"}'])
def test_a_choice_that_cannot_be_read_is_asked_for_once_more(monkeypatch, said):
    words = dated(GOOD)
    answering(monkeypatch, said, '{"keep": ["A"]}', said, said)
    kept, _why = in_their_words.choose(SETTINGS, in_their_words.CHOOSE, "甲公司", ["钱从哪来"], words, {})
    assert [one["name"] for one in kept] == ["两个大客户"]
    with pytest.raises(LLMError, match="定稿"):
        in_their_words.choose(SETTINGS, in_their_words.CHOOSE, "甲公司", ["钱从哪来"], words, {})


def test_the_last_pick_sees_where_and_when_each_one_was_written(monkeypatch):
    """新旧两句一起递上去，看不见哪天写的，留下的常是旧的。"""
    answering(monkeypatch, reply(GOOD, ("成交才收费", 4, "sellers ship directly to buyers.")))
    words = in_their_words.pick(SETTINGS, "说明", "甲公司", [*PASSAGES[:2], passage(FEE, 30, BOOK)], {}).words
    for prompt in (in_their_words.CHOOSE, on_theses.CHOOSE, on_subjects.CHOOSE):
        asked = answering(monkeypatch, '{"keep": []}')
        in_their_words.choose(SETTINGS, prompt, "甲公司", ["钱从哪来"], words, {})
        system, given = (message["content"] for message in asked[0])
        assert in_their_words.NEWER in system and "NEWER" not in system
        assert "\nA. 〔2025年年度报告，2025-12-31〕两个大客户：" in given
        assert f"\nB. 〔{BOOK.title}，{BOOK.published_at:%Y-%m-%d}〕成交才收费：" in given


THESES = {"theses": [
    {"title": "关店潮说明加盟商不赚钱", "judgment": "加盟商在亏钱", "disagreement": "有人说只是换址", "mechanism": ""},
    {"title": " ", "judgment": "没有标题的不算"},
    {"title": "加盟费是主要收入", "judgment": "加盟费是主要收入", "mechanism": "收得多"}]}


def test_the_theses_are_numbered_as_they_are_shown(monkeypatch):
    names = on_theses.titles(THESES)
    assert names == ["关店潮说明加盟商不赚钱", "加盟费是主要收入"] and on_theses.titles(None) == []
    fee = SOLD[:SOLD.index("。") + 1]
    asked = answering(monkeypatch, json.dumps({"words": [
        {"thesis": 2, "at": 1, "say": fee}, {"thesis": 1, "at": 2, "say": "两国门店数量仍有所减少"},
        {"thesis": 3, "at": 2, "say": GOOD[2]}]}, ensure_ascii=False), '{"words": []}')
    views = on_theses._views(THESES)
    kept, wrong, _points = in_their_words.pick(
        SETTINGS, on_theses.PROMPT, "\n\n".join(views), PASSAGES, {}, on_theses._numbered(names))
    # 没有第 3 条看法：请它改；改回来是空的，还用第一次对的两处。
    assert [(one["name"], one["about"], one["said"]) for one in kept] == [
        ("加盟费是主要收入", 2, fee), ("关店潮说明加盟商不赚钱", 1, "……两国门店数量仍有所减少……")]
    assert len(wrong) == 1 and len(asked) == 2
    system, given = (message["content"] for message in asked[0])
    assert "怎么抄：" in system and "一处最多 110 个汉字" in system
    assert given.startswith("看法 1：关店潮说明加盟商不赚钱\n判断：加盟商在亏钱\n争在哪里：有人说只是换址\n\n")
    assert "\n\n看法 2：加盟费是主要收入\n理由：收得多\n\n《2025年年度报告》" in given  # 判断和标题一字不差的不写两遍


def test_a_quote_is_set_under_its_own_thesis_when_choosing(monkeypatch):
    """看法用数字、原话用字母：都用数字的时候，模型交回来的是第几条看法，配的全错了位。"""
    views = on_theses._views(THESES)
    words = [FROM | {"name": "", "said": said, "about": at} for said, at in (("只占收入的3%", 2), ("关了312家", 1))]
    asked = answering(monkeypatch, '{"keep": []}')
    in_their_words.choose(SETTINGS, on_theses.CHOOSE, "甲公司", views, words, {}, lambda one: one["said"])
    assert asked[0][1]["content"] == (
        f"甲公司\n\n{views[0]}\nB. 〔2025年年度报告，2025-12-31〕关了312家\n\n"
        f"{views[1]}\nA. 〔2025年年度报告，2025-12-31〕只占收入的3%")


@pytest.mark.parametrize(("said", "expected"), [
    (SOLD, 1),
    ("前两大客户分别占本年收入的22%和17%", 2),
    ("两国门店数量……但经营质量显著改善。……前两大客户分别占本年收入的22%和17%", 2),
    # 中间多一个括号，说的还是那一句。
    ("我们向加盟商收取的特许权使用费（按月结算）只占收入的3%，其余来自向他们销售食材、包装和设备。", 1),
    (f"{SOLD}……加盟商可以向我们申请开业贷款，分三年还清。", None),
    ("前两大客户分别占本年收入的25%和19%", None),
])
def test_the_same_words_are_recognised_among_what_the_company_says(said, expected):
    """论点下面要摆的这几句，「公司自述」的哪一处已经都说了。多说了一句的，数不一样的，不算。"""
    own = [{"name": "加盟费占比", "text": SOLD}, {"name": "两个大客户", "text": SHUT}]
    assert on_theses._in(said, own) == expected
    assert on_theses._in(said, []) is None


def test_what_moved_under_a_thesis_leaves_the_rest_with_its_own_papers():
    """挪走几处以后，抬头只写剩下几处摘自哪几份；只剩一份的，每一处后面不再写是哪一份。都挪走了就没有这一块。"""
    papers = [{"name": name, "date": "", "href": f"/articles/{at}"} for at, name in enumerate(
        ("2025年年度报告", "2026年中期业绩公告"), start=1)]
    words = [{"name": name, "text": name, "zh": "", "filing": papers[at]["name"]}
             for name, at in (("加盟费占比", 0), ("两个大客户", 1), ("食材自己做", 0))]
    told = in_their_words.headed(papers, words, 7)
    assert told["several"] and [one["name"] for one in told["filings"]] == ["2025年年度报告", "2026年中期业绩公告"]
    left = in_their_words.without(told, {2})
    assert [one["name"] for one in left["words"]] == ["加盟费占比", "食材自己做"]
    assert [one["name"] for one in left["filings"]] == ["2025年年度报告"] and not left["several"]
    assert in_their_words.without(told, set()) == told and in_their_words.without(told, {1, 2, 3}) is None


def test_only_the_english_ones_are_translated(monkeypatch):
    asked = []

    def translated(_settings, texts, _usage, *, about, patient, names, before):
        assert patient
        asked.append((texts, about, before))
        return {2: "卖家直接发货给买家。"}, {"wrong": {"3": ["原文里没有 21%"]}}

    monkeypatch.setattr(ask_chinese, "translated", translated)
    words = [{"name": "两个大客户", "said": SHUT[-20:], "text": SHUT, "zh": ""},
             {"name": "成交才收费", "said": "sellers ship directly to buyers.", "text": FEE, "zh": ""},
             {"name": "收费比例", "said": 'Our "take rate" is a fee on each order.', "text": FEE, "zh": ""}]
    about = in_their_words.ABOUT.format("甲公司")
    assert in_their_words.in_chinese(None, about, words, {}, ["只有两家大客户", "货不归它，成交了才抽一笔"]) == [
        "第 3 处的中文：原文里没有 21%"]
    assert [one["zh"] for one in words] == ["", "卖家直接发货给买家。", ""]
    (texts, about, before), = asked
    assert list(texts) == [2, 3] and "甲公司的公司页" in about
    assert about.endswith("第 2 处：成交才收费。货不归它，成交了才抽一笔\n第 3 处：收费比例")
    front = "We do not take ownership of inventory;"
    assert before == {2: front, 3: f"{front} sellers ship directly to buyers."}
    assert in_their_words.in_chinese(None, "", words[:1], {}) == [] and len(asked) == 1
    # 配好的不再译，again 是全部重译。
    in_their_words.in_chinese(None, "", words, {})
    in_their_words.in_chinese(None, "", words, {}, again=True)
    assert [list(texts) for texts, *_rest in asked[1:]] == [[3], [2, 3]]


def test_the_translator_sees_what_comes_before():
    """电话会上接着分析师的话说「that number」，单看一句不知道是什么数：把问的那句、前面挨着的两三句一起给译的人。"""
    asked = "Pat Doe (Acme Securities): Can you talk about capital spending next year?"
    body = "Sure. We are building two more umbrella plants.\nThat number is our peak. After that it comes down."
    told = {"heading": asked, "text": body, "said": "That number is our peak."}
    assert in_their_words.ahead(told) == f"[{asked}] Sure. We are building two more umbrella plants."
    assert in_their_words.ahead({**told, "said": "……After that it comes down."}).endswith("That number is our peak.")
    assert in_their_words.ahead({**told, "said": "Sure."}) == f"[{asked}]"
    assert in_their_words.ahead({"text": body, "said": "Sure."}) == ""
    long = in_their_words.ahead({"text": f"{'Umbrellas sold well. ' * 90}{body}", "said": told["said"]})
    assert long.endswith("umbrella plants.") and len(long) <= in_their_words.AHEAD


def test_amounts_are_translated_in_their_unit():
    """正文里只写「$2,180」的，单位写在那一章开头，库里配在金额后面。译的时候带上，不然差一百万倍。"""
    body = ("Net sales〔净销售收入〕 rose.\nWe spent $2,180〔百万美元〕 on capital expenditures〔资本开支〕, mainly "
            "on\nnew warehouses. We lease 40 stores.")
    said = quoted("We spent $2,180 on capital expenditures……We lease 40 stores.", glossary.as_filed(body))
    assert said == "We spent $2,180 on capital expenditures……We lease 40 stores."
    assert in_their_words.noted_in(said, body) == (
        "We spent $2,180〔百万美元〕 on capital expenditures〔资本开支〕……We lease 40 stores.")
    assert in_their_words.noted_in("……mainly on new warehouses.", body) == "……mainly on\nnew warehouses."
    assert in_their_words.noted_in(SOLD, SOLD) == SOLD
    assert in_their_words.noted_in("not in there", body) == "not in there"


def test_several_talks_are_one_link_above_the_quotes(monkeypatch):
    """抬头把每一份问答的日期都排一遍要占两三行：合成「几份投资者问答」，点到「财报」一栏的那一段。"""
    words = [{"name": "收费", "text": "按学校收费。", "zh": "", "filing": "x"}] * 3
    def quoted_from(*names):
        monkeypatch.setattr(in_their_words, "shown", lambda *_args: (
            [{"name": name, "date": "", "href": f"/articles/{at}"} for at, name in enumerate(names)], words))
        found = in_their_words.present(None, {"company_id": 7}, "甲公司", "Asia/Hong_Kong")["filings"]
        return [(one["name"], one["href"]) for one in found]

    assert quoted_from("2025年年度报告", "投资者问答（2026年7月2日）") == [
        ("2025年年度报告", "/articles/0"), ("投资者问答（2026年7月2日）", "/articles/1")]
    assert quoted_from("投资者问答（2026年7月2日）", "2025年年度报告", "投资者问答（2026年4月8日）") == [
        ("2025年年度报告", "/articles/1"), ("2 份投资者问答", "/companies/7?tab=filings#others-h")]


@pytest.mark.parametrize(("said", "shown"), [
    # 注的编号，注在财报别的页上。单位和乘方里的不算。
    ("扩充了长青游戏¹组合，会员复购率为51.6%²。", "扩充了长青游戏组合，会员复购率为51.6%。"),
    ("not meet the demand of our customers². Given this", "not meet the demand of our customers. Given this"),
    ("每家店约 800 m²，算力 10⁶ 倍", "每家店约 800 m²，算力 10⁶ 倍"),
    # 为后文起的简称，后文没摘进来，或者一看就是前面那几个字。后面还要靠它认的留着。
    ("本集团的一家附属公司（“该附属公司”）……同意收购一处工业用地", "本集团的一家附属公司……同意收购一处工业用地"),
    ("与汽车制造商（以下简称「制造商」）签订协议，向该制造商提供服务", "与汽车制造商签订协议，向该制造商提供服务"),
    ("residual value guarantees (“RVGs”), which are contingent", "residual value guarantees, which are contingent"),
    ("收购甲有限公司（“目标公司”）……目标公司主营物业", "收购甲有限公司（“目标公司”）……目标公司主营物业"),
    ("推广“越往山里去”（寻源活动）", "推广“越往山里去”（寻源活动）"),
    # 高管的话摘了中间一截，只剩开头或者结尾的引号。
    ("“尽管成本上涨，毛利率仍有改善。", "尽管成本上涨，毛利率仍有改善。"),
    ("“大瓶茶”切入家庭聚会", "“大瓶茶”切入家庭聚会"),
    ("本季度继续产生正向现金流，以支持门店扩张。”", "本季度继续产生正向现金流，以支持门店扩张。"),
    ("主力产品是“大瓶茶”", "主力产品是“大瓶茶”"),
    # 译文里的换行。
    ("收入下降，主要原因是：\n- 手机收入减少", "收入下降，主要原因是：手机收入减少"),
    ("Revenue decreased.\n- Handsets fell.", "Revenue decreased. Handsets fell."),
])
def test_a_quote_on_the_page_drops_marks_that_point_elsewhere(said, shown):
    assert in_their_words.neat({"text": said, "zh": ""})["text"] == shown
    assert in_their_words.neat({"text": "", "zh": said})["zh"] == shown
