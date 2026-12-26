"""公司答五样（怎么赚钱、对手、长处、战略、风险）和讲几块大的业务的原话怎么挑（filings.on_subjects）。"""

import json
import re
from collections.abc import Sequence
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from researchlib.filings import books, in_their_words, on_subjects, short_names
from researchlib.filings.in_their_words import Passage
from researchlib.filings.papers import CALL

REPORT = SimpleNamespace(id=7, title="2025年年度报告", published_at=None)
SAID = {
    "生意": ("我们向加盟商销售食材和包装，抽成只占收入的3%。", "加盟商须从我们的中央厨房采购全部食材。"),
    "对手": (
        "早餐时段和我们抢生意的主要是便利店。", "城东快餐在三个城市和我们开在同一条街上。", "奶茶店也开始卖汉堡。"),
    "长处": ("菜单只留二十样，多数订单三分钟内出餐。",),
    "战略": ("新开门店的八成将位于县级城市。",),
    "风险": (
        "牛肉全部采购自一家供应商。", "老店的订单被新店分走。", "两个大城市的租约明年到期。", "部分加盟商拖欠货款。"),
    "业务：早餐": ("早餐只卖六样，头一天晚上备好。",),
    "业务：外卖、送餐": ("外卖平台抽走的那一成八由加盟商付。",),
    "业务：下午茶": ("下午茶只在写字楼的店里卖。",),
}
LINES = [line for lines in SAID.values() for line in lines]
PASSAGES = [Passage(REPORT, at, "业务回顾", line, line) for at, line in enumerate(LINES, start=1)]


@pytest.fixture
def picking(monkeypatch):
    """模型照顺序交回 replies，定稿全留。返回 (挑一家, 每次问的消息, 存下来的)。"""
    asked, saved = [], []
    settings = SimpleNamespace(display_timezone="Asia/Hong_Kong")
    monkeypatch.setattr(in_their_words, "day_key", lambda *_args: "2026-03-25")
    monkeypatch.setattr(on_subjects, "of_company", lambda _conn, _id: PASSAGES)
    monkeypatch.setattr(on_subjects, "since_the_year", lambda _conn, _id: [])
    monkeypatch.setattr(on_subjects, "latest", lambda _conn, _id, *, table: None)
    monkeypatch.setattr(on_subjects, "save", lambda _conn, table, kind, row: saved.append((table, kind, row)))

    def pick(*replies: str, again: bool = False) -> str:
        left = list(replies)

        def chat(_settings, messages, *, usage, json_object):
            asked.append([message["content"] for message in messages])
            marks = re.findall(r"^([A-Z])\. ", asked[-1][1], re.M)
            return left.pop(0) if left else json.dumps({"keep": marks}), "synthetic"

        monkeypatch.setattr(in_their_words, "chat", chat)
        return on_subjects.handle(
            SimpleNamespace(commit=lambda: None), {"id": 3, "title": "甲公司", "again": again}, {},
            settings=settings, draft=True)

    return pick, asked, saved


def reply(*found: tuple[str, str]) -> str:
    """found：（答的是哪一样, 原话）。"""
    names = dict.fromkeys(name for name, _say in found)
    return json.dumps({"list": [{"point": f"{name}的要点", "found": [
        {"name": name, "at": LINES.index(say) + 1, "say": say} for one, say in found if one == name]}
        for name in names]}, ensure_ascii=False)


def test_each_question_keeps_its_best_few(picking):
    pick, asked, saved = picking
    # 交回来的先后是乱的，冒号有写成英文的；存的照六样的先后，一样留两处，风险三处，业务一块一处。
    parts = "业务：早餐", "业务：外卖、送餐", "业务：下午茶"
    told = pick(reply(*((name, say) for name in ("风险", *parts, "对手", "生意", "长处") for say in SAID[name]))
                .replace("业务：早餐", "业务: 早餐"))
    assert told == "生意 2、对手 2、长处 1、战略 0、风险 3、业务 3"
    (table, kind, row), = saved
    assert (table, kind, row["status"], row["filings"]) == ("subject_words", "subject_words", "draft", [7])
    kept = [(one["name"], one["said"]) for one in row["words"]]
    most = {"生意": 2, "对手": 2, "长处": 1, "风险": 3} | dict.fromkeys(parts, 1)
    assert kept == [(name, say) for name, many in most.items() for say in SAID[name][:many]]
    # 定稿时六样都列着，没找到的写明没找到。
    system, given = asked[1]
    assert system == on_subjects.CHOOSE and "## 战略：它接下来往哪走\n（没找到）" in given
    assert given.index("## 生意") < given.index("## 对手") < given.index("## 风险") < given.index("## 业务")
    assert "业务：外卖、送餐：外卖平台抽走" in given


def test_what_each_place_says_stays_with_it(picking, monkeypatch):
    """定稿交回来的先后是乱的：照五样排好以后，每一处的大意还跟着它，译的人是一处一句对着看的；公司自己起的简称也交代。"""
    pick, _asked, saved = picking
    given = []
    monkeypatch.setattr(short_names, "own", lambda _conn, articles, texts: dict.fromkeys(map(str, articles), texts))
    monkeypatch.setattr(on_subjects, "in_chinese", lambda _settings, _about, words, _usage, learn, *, names: (
        given.append(([(one["said"], gist) for one, gist in zip(words, learn, strict=True)], names)) or []))
    menu, rival = SAID["长处"][0], SAID["对手"][0]
    pick(reply(("对手", rival), ("长处", menu)), json.dumps({
        "keep": ["B", "A"], "learn": {"A": "抢早餐的是便利店", "B": "菜单短出餐快"}, "drop": {}}, ensure_ascii=False))
    assert given == [([(rival, "抢早餐的是便利店"), (menu, "菜单短出餐快")], {"7": [rival, menu]})]
    assert saved[0][2]["stats"]["kept"] == ["抢早餐的是便利店", "菜单短出餐快"]


def test_the_last_of_many_places_is_still_read(monkeypatch):
    """五样各找四到六处，加起来不止二十六处：以前编号只编到 Z，排在最后的「风险」没给模型看就丢了。"""
    words = [{"name": "风险", "about": 1, "title": "年报", "date": "", "said": f"第{at}家供应商停了产。"}
             for at in range(30)]
    given = []

    def chat(_settings, messages, *, usage, json_object):
        given.append(messages[-1]["content"])
        return json.dumps({"keep": ["AD", "A", "AA"], "drop": {"B": "和 A 是一件事"}}, ensure_ascii=False), "synthetic"

    monkeypatch.setattr(in_their_words, "chat", chat)
    kept, why = in_their_words.choose(None, "", "甲公司", ["## 风险"], words, {}, most=lambda _about: 3)
    assert kept == [words[29], words[0], words[26]] and all(one["said"] in given[0] for one in words)
    assert len(why["left"]) == 27 and why["left"][0]["why"] == "和 A 是一件事"


@pytest.mark.parametrize("other", ["愿景", "业务", "业务：", "生意：早餐"])  # 讲业务的要写是哪一块
def test_an_answer_to_something_else_is_asked_for_again(picking, other):
    pick, asked, saved = picking
    pick(reply(("战略", SAID["战略"][0]), (other, SAID["长处"][0])),
         reply(("战略", SAID["战略"][0]), ("长处", SAID["长处"][0])))
    assert len(asked) == 3 and "「」：「菜单只留二十样" in asked[1][-1]
    assert [one["name"] for one in saved[0][2]["words"]] == ["长处", "战略"]


def test_a_company_that_answers_nothing_is_not_asked_every_night(picking):
    pick, asked, saved = picking
    assert pick(json.dumps({"list": []})) == "生意 0、对手 0、长处 0、战略 0、风险 0、业务 0"
    assert len(asked) == 1 and saved[0][2]["words"] == []


def kept_before(
    monkeypatch, words: list[dict], papers: dict[int, tuple[datetime, str]], *,
    version: int = 1, filings: Sequence[int] = (5,), left: Sequence[dict] = (),
) -> None:
    """网站上摆着上回读 filings 挑的 words，没留下的是 left；库里有 REPORT 和 papers {编号: (哪天出的, 哪一种)}，财报
    的种类是空的。"""
    monkeypatch.setattr(REPORT, "published_at", datetime(2026, 3, 25, tzinfo=UTC))
    every = [REPORT, *(SimpleNamespace(id=id_, title=f"第{id_}份", published_at=day, **({"kind": kind} if kind else {}))
                       for id_, (day, kind) in papers.items())]
    for load, spoken in (("load", False), ("papers", True)):
        monkeypatch.setattr(books, load, lambda _conn, *, article_ids, spoken=spoken: [
            one for one in every if one.id in article_ids and hasattr(one, "kind") == spoken])
    monkeypatch.setattr(on_subjects, "latest", lambda _conn, _id, *, table: {
        "version": version, "filings": [*filings], "words": words,
        "stats": {"kept": [f"{one['name']}的大意" for one in words], "left": [*left]}})


def before(name: str, article: int, said: str = "", **more) -> dict:
    return {"name": name, "article_id": article, "ord": 1, "title": "", "heading": "", "text": "",
            "said": said or f"{name}的原话。", "zh": "", "about": on_subjects.under({}, name), **more}


def test_every_business_found_before_stays_and_only_new_ones_are_asked_for(picking, monkeypatch):
    """上回挑的几块业务，手挑的、模型挑的，重挑的时候都接着留：叫法一样的，新挑的不要。"""
    pick, asked, saved = picking
    kept_before(monkeypatch, [
        before("业务：选品", 7, by_hand=True), before("业务：小程序", 8, by_hand=True),
        before("业务：早点、早餐（豆浆、油条）", 7), before("业务：会员", 6), before("业务：加盟", 9, by_hand=True)],
        {6: (datetime(2024, 3, 25, tzinfo=UTC), ""), 8: (datetime(2025, 11, 5, tzinfo=UTC), CALL),
         9: (datetime(2024, 8, 5, tzinfo=UTC), CALL)})
    monkeypatch.setattr(on_subjects, "prose", lambda _conn, _filing, *, every: PASSAGES)
    pick(reply(*((name, SAID[name][0]) for name in ("战略", "业务：早餐", "业务：下午茶"))))
    (_table, _kind, row), = saved
    # 两年前的年报、一年半以前的电话会里说的不留。
    assert [(one["name"], gist) for one, gist in zip(row["words"], row["stats"]["kept"], strict=True)] == [
        ("战略", ""), ("业务：选品", "业务：选品的大意"), ("业务：小程序", "业务：小程序的大意"),
        ("业务：早点、早餐（豆浆、油条）", "业务：早点、早餐（豆浆、油条）的大意"), ("业务：下午茶", "")]
    assert "「业务」已经有了这几块：选品；小程序；早点、早餐（豆浆、油条）。" in asked[0][1]
    assert "下午茶" in asked[1][1] and "早餐" not in asked[1][1]  # 定稿的时候也不给它看


def test_what_is_shown_is_compared_with_what_is_found(picking, monkeypatch):
    """对手、战略这几样，摆着的和这次找来的一起交给定稿比，摆着的标出来；手挑过的那一样不用再找。找来的顶了它才拿掉，光说它不好、
    没有换上别的（战略），照旧摆着。"""
    pick, asked, saved = picking
    found = [("对手", SAID["对手"][0]), ("对手", SAID["对手"][1]), ("长处", SAID["长处"][0]), ("风险", SAID["风险"][0])]
    kept_before(monkeypatch, [
        # 找来的头一句它已经抄了，还多一句。
        before("对手", 7, f"{SAID['对手'][0]}……它们开门更早。", zh="译好的"),
        before("长处", 7, by_hand=True), before("长处", 7, "店长都是从店员做起的。"), before("战略", 8),
        before("战略", 7, "先把老店翻新。")], {8: (datetime(2025, 11, 5, tzinfo=UTC), CALL)})
    monkeypatch.setattr(on_subjects, "prose", lambda _conn, _filing, *, every: PASSAGES)

    def chosen(keep: list[str], drop: dict[str, str]) -> tuple[list[tuple], list[tuple]]:
        asked.clear()
        pick(reply(*found), json.dumps({
            "keep": keep, "learn": {"A": "便利店抢早餐", "B": "城东快餐开在对面"}, "drop": drop}, ensure_ascii=False))
        _table, _kind, row = saved[-1]
        return ([(one["name"], one["zh"], gist) for one, gist in zip(row["words"], row["stats"]["kept"], strict=True)],
                [(one["name"], one["why"]) for one in row["stats"]["left"]])

    across, shop = ("对手", "", "城东快餐开在对面"), ("对手", "译好的", "便利店抢早餐")
    rest = [*[("长处", "", "长处的大意")] * 2, *[("战略", "", "战略的大意")] * 2, ("风险", "", "")]
    assert chosen(["B", "A", "C", "E"], {"D": "哪家都能说"}) == ([across, shop, *rest], [])
    assert chosen(["B", "E"], {"A": "B 更明白", "C": "太笼统", "D": "哪家都能说"}) == (
        [across, *rest], [("对手", "B 更明白")])

    # 摆着的一处也没有的，是读过以后特意空的；业务随时可以添。
    heads = [line for line in asked[1][1].splitlines() if line.startswith("## ")]
    assert [head[3:5] for head in heads if head.endswith("（空着）")] == ["生意", "风险"] and len(heads) == 6
    given = [line.partition("〕") for line in asked[1][1].splitlines() if "〕" in line]
    assert [(mark[0], said) for mark, _, said in given] == [
        ("A", f"对手（摆着）：{SAID['对手'][0]}……它们开门更早。"), ("B", f"对手：{SAID['对手'][1]}"),
        ("C", "战略（摆着）：战略的原话。"), ("D", "战略（摆着）：先把老店翻新。"), ("E", f"风险：{SAID['风险'][0]}")]


def test_only_papers_not_read_last_time_are_compared(picking, monkeypatch):
    """上回读过的几份里讲对手、风险的，上回已经比过了，只有新出的几份里的才拿来比；业务随时可以添，点名重挑的都比。"""
    pick, asked, saved = picking
    found = reply(("对手", SAID["对手"][0]), ("风险", SAID["风险"][0]), ("业务：早餐", SAID["业务：早餐"][0]),
                  ("业务：下午茶", SAID["业务：下午茶"][0]))
    shown = [before("对手", 7), before("业务：早餐", 7)]
    kept_before(monkeypatch, shown, {}, filings=[7])
    pick(found)
    assert SAID["业务：下午茶"][0] in asked[1][1]
    assert not any(line in asked[1][1] for line in (SAID["对手"][0], SAID["风险"][0], SAID["业务：早餐"][0]))
    assert [one["name"] for one in saved[0][2]["words"]] == ["对手", "业务：早餐", "业务：下午茶"]

    asked.clear()
    pick(found, again=True)
    assert SAID["对手"][0] in asked[1][1] and SAID["风险"][0] in asked[1][1]

    # 一处新的也没有，不用再问一遍留哪几处。
    asked.clear()
    pick(reply(("对手", SAID["对手"][0]), ("业务：早餐", SAID["业务：早餐"][0])))
    assert len(asked) == 1
    assert [(one["name"], one["said"]) for one in saved[-1][2]["words"]] == [
        ("对手", "对手的原话。"), ("业务：早餐", "业务：早餐的原话。")]
    assert saved[-1][2]["stats"]["kept"] == ["对手的大意", "业务：早餐的大意"]


def test_what_was_taken_off_after_reading_does_not_come_back(picking, monkeypatch):
    """读过以后拿掉的，重挑的时候又找来了也不要，下一回还记得；它只是找来的那处里的一句、答的是另一样，不算。"""
    pick, asked, saved = picking
    debts, leases = SAID["风险"][3], SAID["风险"][2]
    off = {"name": "风险", "about": on_subjects.under({}, "风险"), "learn": ""}
    refused = [{**off, "said": f"……{debts}", "why": f"{in_their_words.READ}拿掉的"},
               {**off, "said": "两个大城市", "why": f"{in_their_words.READ}换掉的"},
               {**off, "said": SAID["长处"][0], "why": f"{in_their_words.READ}拿掉的"}]
    kept_before(monkeypatch, [], {}, left=[*refused, {**off, "said": SAID["风险"][0], "why": "哪家都能说"}])
    pick(reply(*(("风险", say) for say in (debts, leases, SAID["风险"][0])), ("长处", SAID["长处"][0])))
    assert debts not in asked[1][1]
    assert [one["said"] for one in saved[0][2]["words"]] == [SAID["长处"][0], leases, SAID["风险"][0]]
    assert saved[0][2]["stats"]["left"] == refused


def test_a_new_prompt_keeps_only_what_was_picked_by_hand(picking, monkeypatch):
    """说明改过以后从头挑：照旧说明挑的不留，读过的几份重新比，也没有哪一样是特意空的。"""
    pick, asked, saved = picking
    kept_before(monkeypatch, [
        before("对手", 7), before("业务：选品", 7, by_hand=True), before("业务：早餐、早点", 7)], {},
        filings=[7], version=on_subjects.VERSION - 1)
    pick(reply(("战略", SAID["战略"][0]), ("业务：早餐", SAID["业务：早餐"][0])))
    assert [one["name"] for one in saved[0][2]["words"]] == ["战略", "业务：选品", "业务：早餐"]
    assert on_subjects.BLANK not in asked[1][1]


def test_how_it_earns_picked_by_hand_is_not_replaced_by_the_model(picking, monkeypatch):
    """「生意」手挑过的，重挑的时候接着摆，模型这次挑的让位；出处已经不在库里的，换成模型挑的。"""
    pick, _asked, saved = picking
    told = reply(("战略", SAID["战略"][0]), ("生意", SAID["生意"][0]), ("生意", SAID["生意"][1]))

    def earns(article: int) -> list[tuple[str, str]]:
        kept_before(monkeypatch, [before("生意", article, said, by_hand=True)
                                  for said in ("店租是最大的一笔开支。", "加盟商交的钱一年一结。")], {})
        pick(told)
        _table, _kind, row = saved[-1]
        assert len(row["stats"]["kept"]) == len(row["words"]) == 3
        return [(one["name"], one["said"]) for one in row["words"]]

    strategy = "战略", SAID["战略"][0]
    assert earns(7) == [("生意", "店租是最大的一笔开支。"), ("生意", "加盟商交的钱一年一结。"), strategy]
    assert earns(5) == [("生意", SAID["生意"][0]), ("生意", SAID["生意"][1]), strategy]


def test_a_new_annual_report_takes_over_what_it_says_again(picking, monkeypatch):
    """去年年报里挑的：今年又写了一遍的换成今年那句，只有数换了的也算；说法改了的留着，对着今年的年报看过时了没有。"""
    pick, _asked, saved = picking
    menu, = SAID["长处"]
    this_year = "We sell 960 kinds of coffee in 41 cities. Most of them are roasted in house."
    # 手挑的可以出自平常不给模型读的章节：去新年报里找的时候每一章都看。
    monkeypatch.setattr(on_subjects, "prose", lambda _conn, filing, *, every: [
        *PASSAGES, *([Passage(filing, 90, "Coffee", this_year, this_year)] if every else [])])
    monkeypatch.setattr(on_subjects, "in_chinese", lambda *_args, **_more: [])
    checked = []
    monkeypatch.setattr(on_subjects, "renewed", lambda _settings, _title, words, why, after, _usage, **_more: (
        checked.append(([one["name"] for one in words], after)) or (words, why, [])))
    for filings in ((5,), (7, 5)):
        kept_before(monkeypatch, [
            before("业务：菜单", 5, menu, zh="译好的"),
            before("业务：咖啡", 5, "We sell 1,200 kinds of coffee in 30 cities.", zh="在 30 个城市卖 1,200 种咖啡。"),
            before("业务：会员", 5, by_hand=True)], {5: (datetime(2025, 3, 25, tzinfo=UTC), "")}, filings=filings)
        pick(reply(("战略", SAID["战略"][0])))
    row = saved[0][2]
    now = {one["name"]: (one["article_id"], one["ord"], one["said"], one["zh"], gist)
           for one, gist in zip(row["words"], row["stats"]["kept"], strict=True)}
    assert now["业务：菜单"] == (7, LINES.index(menu) + 1, menu, "译好的", "业务：菜单的大意")
    # 数换了，中文重译。
    assert now["业务：咖啡"] == (7, 90, "We sell 960 kinds of coffee in 41 cities.", "", "业务：咖啡的大意")
    assert now["业务：会员"][0] == 5
    # 今年的年报上回读过了的，不再为它看一遍，也不再从里面找战略。
    names = ["业务：菜单", "业务：咖啡", "业务：会员"]
    assert checked == [(["战略", *names], PASSAGES), (names, [])] and row["filings"] == [7, 5]


def test_the_examples_are_in_the_form_they_ask_for():
    """例子就是模型照着写的样子：六样一样一组，定稿的例子里每一处要么留、要么说了为什么不留。"""
    example = json.loads(re.search(r"^\{.*\}$", on_subjects.PROMPT, re.M)[0])
    assert [on_subjects.subject(group["found"][0]["name"]) for group in example["list"]] == list(
        on_subjects.NAMES) == list(on_subjects.ASKED)
    chosen = json.loads(re.search(r"^\{.*\}$", on_subjects.CHOOSE, re.M)[0])
    assert sorted([*chosen["keep"], *chosen["drop"]]) == sorted(chosen["learn"])
    assert all(chosen["learn"][mark] for mark in chosen["keep"])
    assert not any(chosen["learn"][mark] for mark in chosen["drop"])


@pytest.mark.parametrize(("name", "things", "told"), [
    ("业务：云、Azure", [["云"]], True),
    ("业务：云、Azure", [["azure"]], True),
    ("业务：云、Azure", [["云计算", "云服务"]], True),  # 读者写得长一点，也是它
    ("业务：智能手机", [["手机"]], True),
    ("业务：AI", [["retail"]], False),
    ("业务：云、Azure", [["云"], ["毛利率"]], False),  # 还问了毛利率，光讲云的不算
    ("生意", [["生意"]], False),
    # 讲数据中心回报的那一处：光问数据中心，要的不是它；问回报、问多久回本才是。
    ("业务：回本、数据中心的回报", [["数据中心"]], False),
    ("业务：回本、数据中心的回报", [["数据中心", ""]], False),
    ("业务：回本、数据中心的回报", [["数据中心"], ["回报"]], True),
    ("业务：回本、数据中心的回报", [["数据中心"], ["回本"]], True),
    ("业务：回本、数据中心的回报", [["数据中心"], ["投资"]], False),
    ("业务：回本、数据中心的回报", [["回本"]], True),
    ("业务：资本开支、AI的投资", [["AI", "人工智能"]], False),
    ("业务：资本开支、AI的投资", [["AI", "人工智能"], ["投入"]], True),
    ("业务：资本开支、AI的投资", [["资本开支"]], True),
])
def test_which_part_of_the_business_a_name_is_about(name, things, told):
    assert on_subjects.tells(name, things) is told


@pytest.mark.parametrize(("name", "things", "far"), [
    ("业务：保险、GEICO 车险", [["保险"]], 0), ("业务：再保险", [["保险"]], 1),
    ("业务：云、Azure", [["云计算", "云"]], 0),
    ("业务：企业 AI、API", [["AI", "人工智能"]], 1), ("业务：Google Cloud", [["云", "cloud"]], 1),
    ("业务：AI 眼镜", [["AI", "人工智能"]], 2),  # 讲的是眼镜
    ("业务：订阅（YouTube、Google One）", [["youtube"]], 2), ("业务：汽车（Automotive）", [["汽车", "automotive"]], 0),
    ("业务：云、Azure", [["云"], ["毛利率"]], 3), ("业务：毛绒", [["积木"]], 3), ("生意", [["生意"]], 3),
    # 一样东西切成了两个词：拼起来就是它的名字，或者名字末了写的就是它。
    ("业务：出口管制", [["出口"], ["管制"]], 0), ("业务：餐饮加盟商", [["加盟"], ["商"]], 1),
    ("业务：外卖大战", [["外卖"], ["大战"]], 0), ("业务：外卖大战", [["外卖"]], 2),
    ("业务：海外市场", [["海外"]], 0), ("业务：市场营销", [["营销"]], 1),
])
def test_how_near_the_name_is_to_what_was_asked(name, things, far):
    """几块业务的名字里都写着问的那个词，先用就叫它的那一块。"""
    assert on_subjects.nearness(name, things) == far


def test_where_in_the_name_a_thing_stands():
    assert on_subjects.nth("业务：AWS、亚马逊云科技", [["aws", "云"]]) == 0
    assert on_subjects.nth("业务：按用量收费、AWS", [["aws", "云"]]) == 1
    assert on_subjects.nth("业务：仓库", [["aws", ""]]) == 1  # 没写到的排最后


def test_two_passages_that_copied_the_same_sentence():
    """一处多抄了半句的也算；只有几个字一样的不算。"""
    sold = "We sell plush toys in 40 stores."
    for said, other, again in (
            (sold, f"{sold} We also sell books.", True), (f"We make toys……{sold}", f"{sold}……We ship them.", True),
            (f"We make toys. {sold}", f"{sold} We ship them.", True), ("We sell plush toys", sold, True),
            ("We grew.", "We grew. We hired.", False),
            (sold, "We sell books in 40 stores.", False), ("门店多了。积木不好卖。", "积木不好卖。乐园开了。", False)):
        assert on_subjects.repeats(said, other) is on_subjects.repeats(other, said) is again, said
