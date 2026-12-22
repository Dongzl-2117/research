"""问库的回答结构（结论、支持、反对、推翻条件、要盯的指标，每句标事实、观点、推断）和「已整理的判断」背景。"""

from types import SimpleNamespace

from researchlib import ask as ask_module
from researchlib import ask_forms, ask_quotes, ask_views
from researchlib.citecheck import sentence_label


def _items(n: int, size: int) -> list[dict]:
    return [
        {
            "n": i, "article_id": i, "ord": 0, "lang": "", "title": f"第{i}篇", "author": "方伟",
            "source": "方伟公众号", "date": "2024-01-01", "heading": "", "text": "字" * size,
        }
        for i in range(1, n + 1)
    ]


def test_the_answer_format_lists_five_sections_and_labels_citecheck_understands():
    for section in ("结论", "支持", "反对", "推翻条件", "要盯的指标"):
        assert f"### {section}" in ask_module.ANSWER_FORMAT
    assert ask_module.SYSTEM_PROMPT.startswith(ask_module.SYSTEM_RULES)
    assert ask_module.ANSWER_FORMAT in ask_module.SYSTEM_PROMPT
    # 提示词里写的标签，引用核对认得出来；改了一边要改另一边。
    for written, label in (("【事实】", "事实"), ("【观点·作者名】", "观点"), ("【推断】", "推断")):
        assert written in ask_module.ANSWER_FORMAT
        assert sentence_label(f"{written}这是一句话。") == label
    # 摘录只标事实和观点，不写推断。
    assert "摘录里不写推断" in ask_module.MAP_PROMPT


def test_background_goes_after_the_material_in_a_single_call(monkeypatch):
    calls = []
    monkeypatch.setattr(ask_module, "chat", lambda _s, messages, **_k: (calls.append(messages) or "结论 [1]", "m"))
    ask_module.synthesize(None, "问题", _items(2, 100), {}, background="已整理的判断（背景）：V1")
    assert len(calls) == 1
    assert calls[0][0]["content"] == ask_module.SYSTEM_PROMPT
    user = calls[0][1]["content"]
    assert user.index("资料：\n") < user.index("已整理的判断（背景）：V1")


def test_background_that_does_not_fit_is_dropped_without_batching(monkeypatch):
    monkeypatch.setattr(ask_module, "SINGLE_CALL_CHARS", 500)
    calls = []
    monkeypatch.setattr(ask_module, "chat", lambda _s, messages, **_k: (calls.append(messages) or "结论 [1]", "m"))
    report: dict = {}
    ask_module.synthesize(None, "问题", _items(2, 100), report, background="背景" * 200)
    assert len(calls) == 1 and "背景背景" not in calls[0][1]["content"]
    assert report["background_dropped"] is True


def test_batched_reading_keeps_the_format_and_background_for_the_final_step(monkeypatch):
    monkeypatch.setattr(ask_module, "SINGLE_CALL_CHARS", 1000)
    monkeypatch.setattr(ask_module, "BATCH_CHARS", 400)
    calls = []

    def chat(_settings, messages, **_kwargs):
        calls.append(messages)
        if ask_module.MAP_PROMPT in messages[0]["content"]:
            first = messages[1]["content"].split("资料：\n", 1)[1].split("]", 1)[0].lstrip("[")
            return f"【事实】要点 [{first}]", "m"
        return "汇总 [1]", "m"

    monkeypatch.setattr(ask_module, "chat", chat)
    ask_module.synthesize(None, "问题", _items(6, 250), {}, background="已整理的判断（背景）：V1")
    maps, final = calls[:-1], calls[-1]
    assert len(maps) >= 2
    for messages in maps:
        assert messages[0]["content"].startswith(ask_module.SYSTEM_RULES)
        assert ask_module.ANSWER_FORMAT not in messages[0]["content"]
        assert "已整理的判断" not in messages[1]["content"]
    assert final[0]["content"] == ask_module.SYSTEM_PROMPT
    assert final[1]["content"].endswith("已整理的判断（背景）：V1")


def test_a_custom_system_prompt_is_used_as_is(monkeypatch):
    calls = []
    monkeypatch.setattr(ask_module, "chat", lambda _s, messages, **_k: (calls.append(messages) or "答 [1]", "m"))
    ask_module.synthesize(None, "问题", _items(1, 50), system="只依据给出的资料作答。")
    assert calls[0][0]["content"] == "只依据给出的资料作答。"


class _Conn:
    def __init__(self):
        self.commits = self.rollbacks = 0

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


def _found(company_id=3, article_id=None):
    scope = SimpleNamespace(company_id=company_id, article_id=article_id, tree_id=None, source_ids=["a"])
    return SimpleNamespace(scope=scope, companies=[])


def test_views_background_uses_only_the_room_left_in_a_single_call(monkeypatch):
    seen = {}

    def load(conn, ids, scope, sources_by_id, settings):
        seen["ids"] = ids
        views = [
            {"article_id": i, "chunk": 0, "judgment": "判断" * 40, "stance_label": "看好", "author": "方伟",
             "date": f"2025-01-{i:02d}", "published_at": i}
            for i in range(1, 9)
        ]
        return [{"name": "腾讯", "views": views, "theses": []}]

    monkeypatch.setattr(ask_views, "load_companies", load)
    passages = _items(2, 100)
    room = ask_module.SINGLE_CALL_CHARS - sum(ask_module._size(item) for item in passages)
    text, info = ask_module.views_background(_Conn(), None, _found(), [], passages)
    assert seen["ids"] == [3]
    assert 0 < len(text) <= min(ask_views.VIEWS_BLOCK_CHARS, room) and info["views"] == 8
    assert info["exact"] == 2  # 第 1、2 篇的 0 号块就在资料里

    monkeypatch.setattr(ask_module, "SINGLE_CALL_CHARS", sum(ask_module._size(item) for item in passages) + 100)
    skipped = ask_module.views_background(_Conn(), None, _found(), [], passages)
    assert skipped == ("", {"skipped": "no_room", "room": 100})


def test_views_background_is_off_for_one_article_or_when_switched_off(monkeypatch):
    monkeypatch.setattr(ask_views, "load_companies", lambda *a: (_ for _ in ()).throw(AssertionError("不该读库")))
    passages = _items(1, 50)
    assert ask_module.views_background(_Conn(), None, _found(article_id=9), [], passages) == ("", {})
    assert ask_module.views_background(_Conn(), None, _found(company_id=None), [], passages) == ("", {})
    monkeypatch.setenv("ASK_VIEWS", "0")
    assert ask_module.views_background(_Conn(), None, _found(), [], passages) == ("", {})


def test_views_background_errors_do_not_stop_the_answer(monkeypatch):
    def broken(*_args):
        raise RuntimeError("库连不上")

    monkeypatch.setattr(ask_views, "load_companies", broken)
    conn = _Conn()
    assert ask_module.views_background(conn, None, _found(), [], _items(1, 50)) == ("", {"skipped": "error"})
    assert conn.rollbacks == 1


# ---- 资料里有公司财报 ------------------------------------------------------------------------


def test_filing_rules_are_added_only_when_a_filing_is_in_the_material(monkeypatch):
    calls = []
    monkeypatch.setattr(ask_module, "chat", lambda _s, messages, **_k: (calls.append(messages) or "结论 [1]", "m"))
    ask_module.synthesize(None, "问题", _items(2, 100), {})
    assert calls[0][0]["content"] == ask_module.SYSTEM_PROMPT
    filing = {**_items(1, 100)[0], "official": True, "author": "公司财报"}
    ask_module.synthesize(None, "问题", [filing, *_items(2, 100)[1:]], {})
    assert calls[1][0]["content"] == ask_module.SYSTEM_PROMPT + ask_module.FILING_RULES + ask_module.FILING_NO_SUMS
    assert "人民币千元" in ask_module.FILING_RULES and "公司说的" in ask_module.FILING_RULES


def test_filing_rules_reach_every_batch(monkeypatch):
    calls = []

    def chat(_settings, messages, **_kwargs):
        calls.append(messages[0]["content"])
        return "方伟 2026-01-01：摘了一条[1]", "m"

    monkeypatch.setattr(ask_module, "chat", chat)
    monkeypatch.setattr(ask_module, "SINGLE_CALL_CHARS", 1000)
    monkeypatch.setattr(ask_module, "BATCH_CHARS", 400)
    items = [{**item, "official": True} for item in _items(6, 250)]
    ask_module.synthesize(None, "问题", items, {})
    assert len(calls) > 2 and all(system.count(ask_module.FILING_RULES) == 1 for system in calls)


def test_filing_rules_reach_every_step_of_a_form(monkeypatch):
    """现成的几种问法分几步写：挑资料、写、改、拿原文对。写算式是它们自己的规矩（程序会验算），不能又叫它别算。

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
    items = [{**item, "official": True, "before": "", "after": ""} for item in _items(4, 250)]
    form = ask_forms.clean("explain", {"company": "泡泡玛特"})
    ask_module.compose(None, form, items, ["方伟"], {}, widen=lambda *_a: None)
    checks = [system for system in calls if system.startswith("你是核对员")]
    read = [system for system in calls if system.startswith("你是一位认真做投资的读者")]
    steps = [system for system in calls if system not in (ask_quotes.REPAIR, *checks, *read)]
    assert len(steps) >= 4 and all(system.count(ask_module.FILING_RULES) == 1 for system in steps)
    assert checks and all(system.count(ask_module.FILING_CHECK) == 1 for system in checks)
    assert not any(ask_module.FILING_NO_SUMS in system for system in calls)
