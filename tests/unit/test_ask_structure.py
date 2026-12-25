"""一次问要走的几步（ask.compose）：资料里有公司财报、利润表时各步的说明怎么接，核对的程序出错时交哪一稿。"""

import json
from pathlib import Path

import pytest

from arranging import numbers
from researchlib import ask as ask_module
from researchlib import ask_arrange, ask_forms, ask_quotes, ask_style
from researchlib.config import Settings
from researchlib.filings import accounts

SAID = "客人为了抽到喜欢的那一个会一买再买，一个盲盒卖 59 元，做出来只要十几块，差的四十多块就是它赚的钱"
BOOKS = "\n".join((
    "〔第 6 页〕", "（截至12月31日止年度，人民币千元）", "收入：2025年 13,876,276；2024年 4,557,833",
    "销售成本：2025年 -4,127,102；2024年 -1,640,019", "毛利：2025年 9,749,174；2024年 2,917,814",
))
FORM = ask_forms.clean("explain", {"company": "泡泡玛特"})
NOTE = ask_forms.clean("line", {"line": "它靠卖玩具赚钱"})


SETTINGS = Settings(
    database_url="postgresql://unused", data_dir=Path("/tmp"), public_base_url="http://127.0.0.1:8088",
    bind_host="127.0.0.1", bind_port=8088, allow_nonlocal_bind=False, sources_path=Path("/tmp/sources.yaml"),
    display_timezone="Asia/Shanghai",
)


def _items(n: int, text: str = SAID) -> list[dict]:
    return [
        {
            "n": i, "article_id": i, "ord": 0, "lang": "", "title": f"第{i}篇", "author": "方伟",
            "source": "方伟公众号", "date": "2024-01-01", "heading": "", "text": f"第 {i} 件事：{text}。",
            "before": "", "after": "",
        }
        for i in range(1, n + 1)
    ]


def _filing(item: dict, **more) -> dict:
    return {**item, "official": True, "author": "公司财报", "title": "某公司2025年全年业绩公告", **more}


class _Model:
    """假模型：分批读时一批的都挑，排的时候照 picks 排，从头看一遍不改，写几句的交 draft。记下每次的说明和资料。"""

    def __init__(self, picks=(), draft=""):
        self.picks, self.draft = picks, draft
        self.reading, self.arranging, self.rechecking, self.others = [], [], [], []

    def __call__(self, _settings, messages, **_kwargs):
        system, text = messages[0]["content"], messages[1]["content"]
        if system.startswith(ask_style.SIFT.split("。")[0]):
            self.reading.append((system, text))
            numbers = [line.split("]")[0].strip("[") for line in text.split("\n") if line.startswith("[")]
            return "\n".join(f"[{number}] 讲透了" for number in numbers), "m"
        if system.startswith(ask_style.ARRANGE.split("。")[0]):
            self.arranging.append((system, text))
            picks = [{"n": n, "from": first, "to": last, "key": ""} for n, first, last in self.picks]
            return json.dumps({"groups": [{"title": "一组", "picks": picks}],
                               "lead": f"一个盲盒卖 59 元，做出来只要十几块[{self.picks[0][0]}]。"}), "m"
        if system.startswith(ask_style.RECHECK.split("。")[0]):
            self.rechecking.append((system, text))
            return "{}", "m"
        self.others.append((system, text))
        return self.draft, "m"


@pytest.fixture
def model(monkeypatch):
    def use(**kwargs) -> _Model:
        fake = _Model(**kwargs)
        monkeypatch.setattr(ask_module, "chat", fake)
        return fake

    return use


def _compose(form, items, report=None, **options):
    return ask_module.compose(
        SETTINGS, form, items, ["方伟"], report if report is not None else {}, widen=lambda *_a: None, **options
    )


def test_filing_rules_are_added_only_when_a_filing_is_in_the_material(model):
    fake = model(draft="卖玩具赚钱[1]。")

    def written(items):
        _compose(NOTE, items)
        return fake.others[0][0]

    assert written(_items(2)) == ask_forms.write_prompt(NOTE)
    fake.others.clear()
    items = _items(2)
    assert written([_filing(items[0]), items[1]]) == ask_forms.write_prompt(NOTE) + ask_module.FILING_RULES
    assert "人民币千元" in ask_module.FILING_RULES and "公司说的" in ask_module.FILING_RULES


def test_the_note_on_english_filings_comes_only_with_one():
    """英文财报里〔〕中的中文是程序配的，要告诉写的人别当原话摘；只有港股、A 股财报时不说。"""
    chinese = {**_items(1)[0], "official": True, "text": "〔第 9 页〕\n（人民币千元）\n存货：2026年 5,472,839"}
    english = {**chinese, "n": 2, "text": "〔第 1 页〕\nTotal net sales〔净销售收入合计〕：2026年 5,900"}
    assert ask_module.FILING_ENGLISH not in ask_module._source_rules([chinese])
    assert ask_module.FILING_ENGLISH in ask_module._source_rules([chinese, english])
    assert ask_module._source_rules([{**english, "official": False}]) == ""


def test_each_kind_of_document_is_explained_only_when_it_is_there():
    """逐字稿的节名是提问的分析师，招股书是上市那时候写的：不说，写的人会把问的话、早年的数当成公司现在说的。"""
    filing = _filing(_items(1)[0])
    call, talk, book = ({**filing, "title": f"青石洗衣{name}"} for name in (
        "业绩电话会（2026年第三季度）", "管理层访谈（2026年10月）", "招股书（2019年6月）"))
    for rules, plain in (
        (ask_module._source_rules, ask_module.FILING_RULES), (ask_module._source_picks, ask_module.FILING_PICKS),
    ):
        assert rules([filing]) == plain
        assert rules([filing, call, talk]).count("分析师") == 1 + plain.count("分析师")
        assert "招股书" in rules([book]) and "分析师" not in rules([book]).replace(plain, "")


def test_the_note_on_filings_reaches_the_readers_and_the_arranger(model, monkeypatch):
    """挑原文的两步都要知道：公司自己讲清楚的可以选，表格转来的一行行数字不选。"""
    monkeypatch.setattr(ask_module, "SINGLE_CALL_CHARS", 300)
    monkeypatch.setattr(ask_module, "BATCH_CHARS", 250)
    items = _items(4)
    for has_filing in (False, True):
        fake = model(picks=[(1, 1, 1)])
        _compose(FORM, [_filing(items[0]), *items[1:]] if has_filing else items)
        steps = [system for system, _text in (*fake.reading, *fake.arranging)]
        assert len(fake.reading) >= 2 and len(fake.arranging) == 1
        assert {system.count(ask_module.FILING_PICKS) for system in steps} == {int(has_filing)}
        assert not any(rule in system for system in steps for rule in (ask_module.FILING_RULES, ask_module.BOOKS_PICKS))
        assert ask_module.BOOKS_CHECK not in fake.rechecking[0][0]


def test_a_guest_is_named_in_every_step(model, monkeypatch):
    """采访里受访的人说的，题头写他的名字；挑、排、看三步的说明各接一条，没有采访的一个字不多。"""
    monkeypatch.setattr(ask_module, "SINGLE_CALL_CHARS", 300)
    monkeypatch.setattr(ask_module, "BATCH_CHARS", 250)
    plain = _items(4)
    guest = [{**item, "guest": "王小明", "alone": alone} for item, alone in zip(plain[:2], (True, False), strict=True)]
    guest += plain[2:]
    for items, times in ((plain, 0), (guest, 1)):
        fake = model(picks=[(1, 1, 1), (2, 1, 1)])
        _compose(FORM, items)
        steps = [*fake.reading, *fake.arranging]
        assert len(fake.reading) >= 2 and len(fake.arranging) == 1
        assert {system.count(ask_module.GUEST_PICKS) for system, _text in steps} == {times}
        assert fake.rechecking[0][0].count(ask_module.GUEST_CHECK) == times
        for told in ("\n".join(text for _system, text in step) for step in (
            fake.reading, fake.arranging, fake.rechecking)):
            assert ("王小明（方伟 访谈）" in told) == ("方伟 访谈 王小明" in told) == bool(times)
    # 选中的几处里没有受访的人说的，从头看的那一步不用交代。
    fake = model(picks=[(3, 1, 1)])
    _compose(FORM, guest)
    assert ask_module.GUEST_CHECK not in fake.rechecking[0][0]
    # 写在句子旁边的几种一次写完，只交代怎么称呼。
    assert ask_module._source_rules(guest) == ask_module.GUEST_RULES and ask_module._source_rules(plain) == ""


def test_what_the_author_quotes_is_marked_in_every_step(model, monkeypatch):
    """作者整段引来的话，行首写着引自哪里，他自己写的不写；挑、排、看三步的说明各接一条，没有引来的一个字不多。"""
    monkeypatch.setattr(ask_module, "SINGLE_CALL_CHARS", 300)
    monkeypatch.setattr(ask_module, "BATCH_CHARS", 250)
    plain = _items(4)
    said, mark = "首席财务官说，涨价以后买的人没有少", "〔文中引自 Bloomberg〕"
    quoted = [{**plain[0], "text": f"来自彭博：\n{said}。\n{plain[0]['text']}",
               "quoted": [{"from": "文中引自 Bloomberg", "starts": said}]}, *plain[1:]]
    for items, times in ((plain, 0), (quoted, 1)):
        fake = model(picks=[(1, 1, 1)])
        _compose(FORM, items)
        steps = [*fake.reading, *fake.arranging]
        assert len(fake.reading) >= 2 and len(fake.arranging) == 1
        assert {system.count(ask_module.QUOTED_PICKS) for system, _text in steps} == {times}
        assert fake.rechecking[0][0].count(ask_module.QUOTED_CHECK) == times
        for told in ("\n".join(text for _system, text in step) for step in (
            fake.reading, fake.arranging, fake.rechecking)):
            assert told.count(mark) == told.count(mark + said) == times
    assert ask_module._source_rules(quoted) == ask_module.QUOTED_RULES


def test_two_filings_that_moved_both_ways_are_both_kept(model):
    """早先一份讲为什么跌，最近一份说已经涨了：从头看的那一步嫌一处「和问的反着」，会删掉，说明里写明都留。"""
    items = _items(3)
    earlier = _filing(items[0], title="某公司2026财年第三季度报告（截至2026年2月）")
    newest = _filing(items[1], title="某公司2027财年第一季度报告（截至2026年8月）")
    for page, asked in (([earlier, newest, items[2]], 1), ([earlier, *items[1:]], 0),
                        ([earlier, _filing(items[1], title="另一家2026年第三季度报告")], 0),
                        ([earlier, {**newest, "books": True}], 0)):
        fake = model(picks=[(1, 1, 1), (2, 1, 1)])
        _compose(FORM, page)
        assert fake.rechecking[0][0].count(ask_module.FILING_CHECK) == asked


def test_each_batch_gathers_one_side_and_the_rest_go_by_date(model, monkeypatch):
    monkeypatch.setattr(ask_module, "SINGLE_CALL_CHARS", 300)
    items = _items(6)
    monkeypatch.setattr(ask_module, "BATCH_CHARS", 2 * max(map(ask_module._size, items)))
    staff, rivals = "管理层和员工怎么做事，文化健不健康", "对手照着做卡在哪里"
    asked: list = []

    def nearest(given):
        asked.append([item["n"] for item in given])
        return [(rivals, [6, 1, 5]), (staff, [6, 4, 2])]

    fake, report = model(picks=[(1, 1, 1)]), {}
    _compose(FORM, items, report, nearest=nearest)
    batches = [(numbers(text), system) for system, text in fake.reading]
    read = {batch[0]: (batch, system) for batch, system in batches}
    # 一批里照原来的先后（日期）排。
    assert asked == [[1, 2, 3, 4, 5, 6]] and report["batches"] == 3
    assert read == {
        1: ([1, 6], ask_forms.pick_prompt(FORM, first=rivals)),
        2: ([2, 4], ask_forms.pick_prompt(FORM, first=staff)),
        3: ([3, 5], ask_forms.pick_prompt(FORM)),
    }


def test_the_companys_own_books_skip_the_readers_and_always_reach_the_arranger(model, monkeypatch):
    monkeypatch.setattr(ask_module, "SINGLE_CALL_CHARS", 300)
    monkeypatch.setattr(ask_module, "BATCH_CHARS", 100)
    items = _items(5)
    items[3] = _filing(items[3], books=True, text=BOOKS)
    label = "公司自己的利润表"
    fake = model(picks=[(1, 1, 1), (4, 3, 5)])
    report: dict = {}
    answer, _name = _compose(FORM, items, report)
    # 每批一条，利润表不在里面；没人挑它，排的那一步照样拿得到。
    assert len(fake.reading) == 4 and not any(label in system + text for system, text in fake.reading)
    [(system, text)] = fake.arranging
    assert system.endswith(ask_module.BOOKS_PICKS) and "[4] 公司财报" in text and text.count(label) == 1
    assert "毛利：2025年 9,749,174" in answer and report["picks"] == [1, 2, 3, 4, 5]
    # 用到了它，从头看的那一步要知道这几行是给前一处算账的。
    assert fake.rechecking[0][0].endswith(ask_module.BOOKS_CHECK)
    fake = model(picks=[(1, 1, 1)])
    _compose(FORM, items)
    assert ask_module.BOOKS_CHECK not in fake.rechecking[0][0]


def test_comparing_two_companies_shows_the_books_of_each(model):
    """放在一起比的两家各摆一处利润表，同一家的几份只摆先选的那份。"""
    items = _items(4)
    titles = {1: "泡泡玛特2025年全年业绩公告", 2: "泡泡玛特2024年全年业绩公告", 3: "农夫山泉2025年全年业绩公告"}
    for at, title in titles.items():
        items[at] = _filing(items[at], books=accounts.STATEMENT, title=title, text=BOOKS.replace("9,749", f"{at},749"))
    model(picks=[(1, 1, 1), (2, 3, 5), (3, 3, 5), (4, 3, 5)])
    answer, _name = _compose(ask_forms.clean("compare", {"a": "泡泡玛特", "b": "农夫山泉"}), items)
    assert [f"毛利：2025年 {at},749,174" in answer for at in (1, 2, 3)] == [True, False, True]


def test_asking_about_a_filing_puts_its_main_figures_first(model, monkeypatch):
    """问的就是财报：它报的收入和利润不用挑、一定拿得到，照另一份说明排；问两家的可以各放一处，从头看的那一步不删。"""
    monkeypatch.setattr(ask_module, "SINGLE_CALL_CHARS", 300)
    monkeypatch.setattr(ask_module, "BATCH_CHARS", 100)
    items = _items(5)
    for at in (1, 3):
        items[at] = _filing(items[at], books=accounts.FIGURES, text=BOOKS.replace("9,749", f"{at},749"))
    fake = model(picks=[(2, 3, 5), (4, 3, 5), (1, 1, 1)])
    answer, _name = _compose(ask_forms.clean("free", {"question": "对比两家最近的财报"}), items)
    assert len(fake.reading) == 3 and not any(accounts.FIGURES in text for _system, text in fake.reading)
    [(system, text)] = fake.arranging
    assert system.endswith(ask_module.FIGURES_PICKS) and ask_module.BOOKS_PICKS not in system
    assert text.count(f" · {accounts.FIGURES}\n") == 2
    assert "毛利：2025年 1,749,174" in answer and "毛利：2025年 3,749,174" in answer
    assert fake.rechecking[0][0].endswith(ask_module.FIGURES_CHECK)


def test_a_company_with_only_its_books_in_the_library_still_gets_an_answer(model, monkeypatch):
    """只找到财报、没有一篇文章谈它的，没有要挑的，照利润表排。"""
    monkeypatch.setattr(ask_module, "SINGLE_CALL_CHARS", 100)
    fake = model(picks=[(4, 3, 5)])
    answer, _name = _compose(FORM, [_filing(_items(4)[3], books=True, text=BOOKS)])
    assert "毛利：2025年 9,749,174" in answer and not fake.reading


def test_a_bug_in_the_checks_does_not_throw_the_page_away(model, monkeypatch, caplog):
    """排好以后的几步是程序和模型一起核对，程序自己出错时照排好的交（12-23 试写 77 白花了六分半钟）。"""
    model(picks=[(1, 1, 1)])
    report: dict = {}
    whole, _name = _compose(FORM, _items(1), report)
    assert "unchecked" not in report and SAID in whole
    for name in ("proof", "corrected", "evidence", "trusted"):
        report = {}
        with monkeypatch.context() as patch:
            patch.setattr(ask_arrange, name, lambda *_a, **_k: 1 / 0)
            broken, _name = _compose(FORM, _items(1), report)
        assert SAID in broken and report["unchecked"] == "ZeroDivisionError: division by zero"
        assert report["arranged"]["groups"] and report["check_s"] >= 0
    assert "照排好的交" in caplog.text


def test_a_bug_in_the_checks_does_not_throw_a_note_away(model, monkeypatch, caplog):
    """文章页上写在句子旁边的几句也一样。"""
    said = "方伟说库里的原话一二三四五"
    draft = f"它靠卖玩具赚钱，客人为了抽到喜欢的那一个会一买再买[1「{said}」]。编出来的原话[1「资料里没有这一句话」]。"
    items = _items(1, f"开头。{said}。结尾")

    def write(*broken):
        model(draft=draft)
        report: dict = {}
        with monkeypatch.context() as patch:
            for name in broken:
                patch.setattr(ask_quotes, name, lambda *_a, **_k: 1 / 0)
            text, name = _compose(NOTE, items, report)
        assert name == "m" and report["work"]["reply"] == draft
        return text, report

    whole, report = write()
    assert "unchecked" not in report and "资料里没有这一句话" not in whole and said in whole
    # 原话还是拿原文换过：资料里没有的那句退成普通出处。
    for name in ("Evidence", "review"):
        text, report = write(name)
        assert text == whole and report["unchecked"] == "ZeroDivisionError: division by zero"
    # 换原话的那一步自己坏了：原话都不留，只留出处编号。
    text, report = write("settle")
    assert text == "它靠卖玩具赚钱，客人为了抽到喜欢的那一个会一买再买[1]。编出来的原话[1]。" and "unchecked" in report
    assert "交出错以前的那一稿" in caplog.text
