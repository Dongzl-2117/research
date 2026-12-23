"""写一篇的几步（ask.compose）：资料里有公司财报、利润表时各步的说明怎么接，核对的程序出错时交哪一稿。"""

from researchlib import ask as ask_module
from researchlib import ask_forms, ask_quotes


def _items(n: int, size: int) -> list[dict]:
    return [
        {
            "n": i, "article_id": i, "ord": 0, "lang": "", "title": f"第{i}篇", "author": "方伟",
            "source": "方伟公众号", "date": "2024-01-01", "heading": "", "text": "字" * size, "before": "", "after": "",
        }
        for i in range(1, n + 1)
    ]


def test_filing_rules_are_added_only_when_a_filing_is_in_the_material(monkeypatch):
    calls = []

    def chat(_settings, messages, **_kwargs):
        calls.append(messages)
        return "卖玩具赚钱[1]。", "m"

    monkeypatch.setattr(ask_module, "chat", chat)
    form = ask_forms.clean("free", {"question": "它靠什么赚钱"})

    def write(items):
        ask_module.compose(None, form, items, ["方伟"], {}, widen=lambda *_a: None, fast=True)
        return calls[-1][0]["content"]

    assert write(_items(2, 100)) == ask_forms.write_prompt(form)
    filing = {**_items(1, 100)[0], "official": True, "author": "公司财报"}
    assert write([filing, *_items(2, 100)[1:]]) == ask_forms.write_prompt(form) + ask_module.FILING_RULES
    assert "人民币千元" in ask_module.FILING_RULES and "公司说的" in ask_module.FILING_RULES


def test_the_note_on_english_filings_comes_only_with_one():
    """英文财报里〔〕中的中文是程序配的，要告诉写的人别当原话摘；只有港股、A 股财报时不说。"""
    chinese = {**_items(1, 100)[0], "official": True, "text": "〔第 9 页〕\n（人民币千元）\n存货：2026年 5,472,839"}
    english = {**chinese, "n": 2, "text": "〔第 1 页〕\nTotal net sales〔净销售收入合计〕：2026年 5,900"}
    assert ask_module.FILING_ENGLISH not in ask_module._filing_rules([chinese])
    assert ask_module.FILING_ENGLISH in ask_module._filing_rules([chinese, english])
    assert ask_module._filing_rules([{**english, "official": False}]) == ""


def test_filing_rules_reach_every_step_of_a_form(monkeypatch):
    """分几步写：挑资料、写、改、拿原文对。

    拿原文对的那一步另有一段：告诉它表上的数怎么换算，免得把「54.7 亿元」当成和「5,472,839」对不上。
    请读者读一遍的那一步不给资料，不用说。
    """
    calls = []

    def chat(_settings, messages, **_kwargs):
        calls.append(messages[0]["content"])
        return "该读的\n[1] 讲透了\n用得上的事实\n- 存货 54.7 亿元[1]" if len(calls) < 3 else "存货 54.7 亿元[1]。", "m"

    monkeypatch.setattr(ask_module, "chat", chat)
    monkeypatch.setattr(ask_module, "SINGLE_CALL_CHARS", 900)
    monkeypatch.setattr(ask_module, "BATCH_CHARS", 600)
    items = [{**item, "official": True} for item in _items(4, 250)]
    form = ask_forms.clean("explain", {"company": "泡泡玛特"})
    ask_module.compose(None, form, items, ["方伟"], {}, widen=lambda *_a: None)
    checks = [system for system in calls if system.startswith("你是核对员")]
    read = [system for system in calls if system.startswith("你是一位认真做投资的读者")]
    steps = [system for system in calls if system not in (ask_quotes.REPAIR, *checks, *read)]
    assert len(steps) >= 4 and all(system.count(ask_module.FILING_RULES) == 1 for system in steps)
    assert checks and all(system.count(ask_module.FILING_CHECK) == 1 for system in checks)
    assert not any(ask_module.BOOKS_RULE in system for system in calls)


def test_the_companys_own_books_go_to_the_writer_and_the_editor_not_to_the_pickers(monkeypatch):
    calls = []

    def chat(_settings, messages, **_kwargs):
        system, text = messages[0]["content"], messages[1]["content"]
        calls.append((system, text))
        if "该读的" in system:
            return "该读的\n[1] 讲透了", "m"
        return "{}" if system.startswith("你是") and "核对员" in system[:8] else "它靠卖玩具赚钱[1]。", "m"

    monkeypatch.setattr(ask_module, "chat", chat)
    monkeypatch.setattr(ask_module, "SINGLE_CALL_CHARS", 900)
    monkeypatch.setattr(ask_module, "BATCH_CHARS", 600)
    items = _items(5, 250)
    items[3] |= {"official": True, "books": True, "title": "某公司2025年全年业绩公告", "author": "公司财报"}
    form = ask_forms.clean("explain", {"company": "泡泡玛特"})
    report: dict = {}
    ask_module.compose(None, form, items, ["方伟"], report, widen=lambda *_a: None)
    label = "公司自己的利润表"
    picking = [call for call in calls if "该读的" in call[0]]
    # 每批一条，利润表不在里面。
    assert len(picking) == 4 and not any(label in text or label in system for system, text in picking)
    writing = next(call for call in calls if call[1].startswith("题目：") and "该读的" not in call[0])
    editing = next(call for call in calls if call[1].startswith("稿子："))
    # 稿子没引到它，改的那一步也看得到：账没照它算的要改过来。
    for system, text in (writing, editing):
        assert system.count(ask_module.BOOKS_RULE) == 1 and "[4] 《某公司2025年全年业绩公告》" in text
        assert text.count(label) == 1
    assert report["picks"]["books"] == [4]
    # 只找到财报、没有一篇文章谈它的，没有要挑的，照利润表写。
    calls.clear()
    monkeypatch.setattr(ask_module, "SINGLE_CALL_CHARS", 100)
    assert ask_module.compose(None, form, [items[3]], ["方伟"], {}, widen=lambda *_a: None)[0]
    assert not any("该读的" in system for system, _text in calls) and label in calls[0][1]


def test_a_bug_in_the_checks_does_not_throw_the_article_away(monkeypatch, caplog):
    """写好以后的几步是程序和模型一起核对，程序自己出错时交出错以前的那一稿（12-23 试写 77 白花了六分半钟）。"""
    said = "方伟说库里的原话一二三四五"
    draft = f"它靠卖玩具赚钱，客人为了抽到喜欢的那一个会一买再买[1「{said}」]。编出来的原话[1「资料里没有这一句话」]。"
    monkeypatch.setattr(ask_module, "chat", lambda _s, messages, **_k: (
        "{}" if "JSON" in messages[0]["content"] else draft, "m"))
    items = [{**_items(1, 50)[0], "text": f"开头。{said}。结尾。"}]
    form = ask_forms.clean("explain", {"company": "泡泡玛特"})

    def write(**broken):
        report: dict = {}
        with monkeypatch.context() as patch:
            for name in broken:
                patch.setattr(ask_quotes, name, lambda *_a, **_k: 1 / 0)
            text, model = ask_module.compose(None, form, items, ["方伟"], report, widen=lambda *_a: None)
        assert model == "m" and report["work"]["draft"] == draft
        return text, report

    whole, report = write()
    assert "unchecked" not in report and "资料里没有这一句话" not in whole and said in whole
    # 原话还是拿原文换过：资料里没有的那句退成普通出处。
    for name in ("Evidence", "review"):
        text, report = write(**{name: True})
        assert text == whole and report["unchecked"] == "ZeroDivisionError: division by zero"
    # 换原话的那一步自己坏了：原话都不留，只留出处编号。
    text, report = write(settle=True)
    assert text == "它靠卖玩具赚钱，客人为了抽到喜欢的那一个会一买再买[1]。编出来的原话[1]。" and "unchecked" in report
    assert "交出错以前的那一稿" in caplog.text
