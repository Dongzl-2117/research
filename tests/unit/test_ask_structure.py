"""问库的回答结构（结论、支持、反对、推翻条件、要盯的指标，每句标事实、观点、推断）。"""

from researchlib import ask as ask_module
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


def test_batched_reading_uses_only_the_rules_for_excerpts(monkeypatch):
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
    ask_module.synthesize(None, "问题", _items(6, 250), {})
    maps, final = calls[:-1], calls[-1]
    assert len(maps) >= 2
    for messages in maps:
        assert messages[0]["content"].startswith(ask_module.SYSTEM_RULES)
        assert ask_module.ANSWER_FORMAT not in messages[0]["content"]
    assert final[0]["content"] == ask_module.SYSTEM_PROMPT


def test_a_custom_system_prompt_is_used_as_is(monkeypatch):
    calls = []
    monkeypatch.setattr(ask_module, "chat", lambda _s, messages, **_k: (calls.append(messages) or "答 [1]", "m"))
    ask_module.synthesize(None, "问题", _items(1, 50), system="只依据给出的资料作答。")
    assert calls[0][0]["content"] == "只依据给出的资料作答。"
