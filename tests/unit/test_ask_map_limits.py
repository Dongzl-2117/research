"""分批读资料的三道限：降档、token 上限、单批超时按读取失败处理（12-14）；没读到的一批再读一遍（12-24）；
排原文想得太久时换低一档（12-23）。

各批同时读、一批出错不拖累别的、报进度、交回来的读不出来再要一次也在这里。
"""
from __future__ import annotations

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

import researchlib.ask as ask
from researchlib import ask_forms
from researchlib.config import Settings
from researchlib.llm import EmptyReply, LLMError


def _settings(provider: str = "deepseek", effort: str = "max") -> Settings:
    return Settings(
        database_url="postgresql://unused",
        data_dir=Path("/tmp"),
        public_base_url="http://127.0.0.1:8088",
        bind_host="127.0.0.1",
        bind_port=8088,
        allow_nonlocal_bind=False,
        sources_path=Path("/tmp/sources.yaml"),
        display_timezone="Asia/Shanghai",
        llm_provider=provider,
        llm_effort=effort,
    )


def _passages(count: int, size: int) -> list[dict]:
    said = "一家店一年收 26 万元，房租、水电和机器花掉 18 万，剩下 8 万，客人自己扫码，店里没有店员。"
    return [
        {"n": n, "article_id": n, "ord": 0, "title": f"文{n}", "author": "甲", "source": "源", "date": "2026-12-01",
         "heading": "", "text": f"第 {n} 家店：{said}" + "字" * (size - len(said) - 8), "before": "", "after": ""}
        for n in range(1, count + 1)
    ]


FORM = ask_forms.clean("free", {"question": "它靠什么赚钱"})


def _pick(settings, passages, report, **options) -> list[int]:
    """读资料、挑、排，不从头再看一遍。返回挑出来的是第几条。"""
    ask.compose(
        settings, FORM, passages, ["甲"], report, widen=lambda *_a: None, trial={"recheck": ""}, **options
    )
    return [cut["n"] for group in report["arranged"]["groups"] for cut in group["cuts"]]


def _batch(messages) -> int:
    """是分批读的那几次：这一批的第一条是几号；是排原文的那次：0。"""
    if messages[0]["content"] != ask_forms.pick_prompt(FORM):
        return 0
    return int(messages[1]["content"].split("[", 1)[1].split("]", 1)[0])


def _page(*numbers: int) -> str:
    """排原文那一步交回来的：每条取第一句。"""
    picks = [{"n": number, "from": 1, "to": 1, "key": "店里没有店员"} for number in numbers]
    return json.dumps(
        {"groups": [{"title": "省下店员的工资", "picks": picks}], "lead": f"一家店一年剩下 8 万[{numbers[0]}]。"},
        ensure_ascii=False,
    )


def test_map_effort_only_goes_down(monkeypatch):
    monkeypatch.setattr(ask, "MAP_EFFORT", "high")
    assert ask._map_settings(_settings(effort="max")).llm_effort == "high"
    assert ask._map_settings(_settings(effort="low")).llm_effort == "low"
    assert ask._map_settings(_settings(effort="high")).llm_effort == "high"
    # 那一家没有这一档就不换。
    monkeypatch.setattr(ask, "MAP_EFFORT", "medium")
    assert ask._map_settings(_settings(effort="max")).llm_effort == "max"
    assert ask._map_settings(_settings(provider="grok", effort="xhigh")).llm_effort == "medium"
    monkeypatch.setattr(ask, "MAP_EFFORT", "")
    assert ask._map_settings(_settings(effort="max")).llm_effort == "max"


def test_reading_uses_lower_effort_and_token_cap_while_arranging_keeps_effort(monkeypatch):
    monkeypatch.setattr(ask, "MAP_EFFORT", "high")
    monkeypatch.setattr(ask, "MAP_MAX_TOKENS", 32768)
    calls: list[tuple[str, int | None, bool]] = []
    lock = threading.Lock()

    def fake_chat(settings, messages, **kwargs):
        first = _batch(messages)
        with lock:
            calls.append((settings.llm_effort, kwargs.get("exact_max_tokens"), bool(first)))
        return (f"[{first}] 讲透了" if first else _page(1)), "m"

    monkeypatch.setattr(ask, "chat", fake_chat)
    report: dict = {}
    assert _pick(_settings(effort="max"), _passages(6, 20000), report) == [1]
    reads = [c for c in calls if c[2]]
    assert reads and all(effort == "high" and cap == 32768 for effort, cap, _ in reads)
    assert [c for c in calls if not c[2]] == [("max", ask.WRITE_MAX_TOKENS, False)]
    assert report["map_effort"] == "high"
    assert report["timed_out_batches"] == [] and report["failed_batches"] == []


def test_slow_batch_is_dropped_as_read_failure(monkeypatch):
    monkeypatch.setattr(ask, "MAP_TIMEOUT_S", 1)
    monkeypatch.setattr(ask, "MAP_AGAIN_S", 1)
    release = threading.Event()
    given = []

    def fake_chat(settings, messages, **kwargs):
        first = _batch(messages)
        if not first:
            given.append(messages[1]["content"])
            return _page(2), "m"
        if first == 1:
            release.wait(10)  # 第 1 批迟迟不交回，再读一遍也一样
        return f"[{first}] 讲透了", "m"

    monkeypatch.setattr(ask, "chat", fake_chat)
    report: dict = {}
    started = time.monotonic()
    try:
        picked = _pick(_settings(), _passages(4, 30000), report)
    finally:
        release.set()
    assert time.monotonic() - started < 6
    assert picked == [2]
    assert "《文2》" in given[0] and "《文1》" not in given[0]
    assert report["timed_out_batches"] == report["read_again"] == [1]
    assert report["failed_batches"] == [1]
    assert 1 in report["unread_citations"]


def test_a_batch_that_did_not_come_back_is_read_once_more_with_the_least_thinking(monkeypatch):
    """一样一批地读，丢一批就是丢一样：超时的、出错的换最低一档再读一遍，读到了就和别的一样用。"""
    monkeypatch.setattr(ask, "SINGLE_CALL_CHARS", 1000)
    monkeypatch.setattr(ask, "BATCH_CHARS", 700)
    monkeypatch.setattr(ask, "MAP_TIMEOUT_S", 1)
    release, lock = threading.Event(), threading.Lock()
    asked: list[tuple[int, str]] = []
    given = []

    def fake_chat(settings, messages, usage=None, **_kwargs):
        first = _batch(messages)
        if not first:
            given.append(messages[1]["content"])
            return _page(1), "m"
        with lock:
            asked.append((first, settings.llm_effort))
        if settings.llm_effort == "high" and first == 1:
            release.wait(10)
        if settings.llm_effort == "high" and first == 2:
            raise LLMError("接口返回 503：busy")
        usage["total_tokens"] = usage.get("total_tokens", 0) + 5
        return f"[{first}] 讲透了", "m"

    monkeypatch.setattr(ask, "chat", fake_chat)
    events: list[dict] = []
    report: dict = {}
    try:
        assert _pick(_settings(), _passages(3, 500), report, progress=events.append) == [1]
    finally:
        release.set()
    assert "《文1》" in given[0] and "《文2》" in given[0]
    assert sorted(asked) == [(1, "high"), (1, "low"), (2, "high"), (2, "low"), (3, "high")]
    assert report["read_again"] == [1, 2] and report["timed_out_batches"] == [1]
    assert report["failed_batches"] == report["unread_citations"] == []
    assert report["usage"]["total_tokens"] == 15
    # 读到一批才往前走一格，没读到的不算。
    assert [event["done"] for event in events if event["stage"] == "reading"] == [0, 1, 2, 3]


def test_one_failed_batch_does_not_stop_the_rest_but_all_failing_does(monkeypatch):
    monkeypatch.setattr(ask, "BATCH_CHARS", 700)
    monkeypatch.setattr(ask, "SINGLE_CALL_CHARS", 1000)
    items = _passages(6, 250)
    given = []

    def fake_chat(_settings, messages, **_kwargs):
        first = _batch(messages)
        if first == 1:
            raise LLMError("接口返回 503：busy")
        if first:
            # 串到别的批次的编号不算，只收这一批自己的。
            return f"[1] 串错批次\n[{first}] 讲透了", "m"
        given.append(messages[1]["content"])
        return _page(3), "m"

    monkeypatch.setattr(ask, "chat", fake_chat)
    report: dict = {}
    assert _pick(_settings(), items, report) == [3]
    assert report["failed_batches"] == [1] and report["unread_citations"] == [1, 2]
    assert "《文3》" in given[0] and "《文5》" in given[0] and "《文1》" not in given[0]
    # 分批读的时候说的「它讲清楚了什么」跟着那一条交下去。
    assert "（挑它是因为：讲透了）" in given[0]

    def always_fail(_settings, _messages, **_kwargs):
        raise LLMError("接口返回 503：busy")

    monkeypatch.setattr(ask, "chat", always_fail)
    report = {}
    with pytest.raises(LLMError, match="每一批都失败"):
        _pick(_settings(), items, report)
    assert report["failed_batches"] == [1, 2, 3]


def test_a_batch_that_names_no_source_counts_as_unread(monkeypatch):
    monkeypatch.setattr(ask, "BATCH_CHARS", 1)
    monkeypatch.setattr(ask, "SINGLE_CALL_CHARS", 1)

    def fake_chat(_settings, messages, **_kwargs):
        assert _batch(messages), "一批都没读到，不该接着排"
        return "订阅收入翻倍[3]。", "m"

    monkeypatch.setattr(ask, "chat", fake_chat)
    report: dict = {}
    with pytest.raises(LLMError, match="每一批都失败"):
        _pick(_settings(), _passages(2, 80), report)
    assert report["failed_batches"] == report["unread_citations"] == [1, 2]


def test_two_answers_written_at_once_do_not_wait_for_each_other(monkeypatch):
    """两篇同时写，各有各的几路：以前合用一份，后面几批光排队就等满了三分钟，当成没读到。"""
    monkeypatch.setattr(ask, "SINGLE_CALL_CHARS", 1000)
    monkeypatch.setattr(ask, "BATCH_CHARS", 700)
    items = _passages(2 * ask.MAP_WORKERS, 250)
    assert len(ask._batches(items, ask.BATCH_CHARS)) == ask.MAP_WORKERS
    everyone = threading.Barrier(ask.WRITERS * ask.MAP_WORKERS, timeout=5)

    def fake_chat(_settings, messages, slot=None, **_kwargs):
        if not (first := _batch(messages)):
            return _page(1), "m"
        with slot:
            everyone.wait()
        return f"[{first}] 讲透了", "m"

    monkeypatch.setattr(ask, "chat", fake_chat)
    with ThreadPoolExecutor(ask.WRITERS) as pool:
        written = [pool.submit(_pick, _settings(), items, {}) for _ in range(ask.WRITERS)]
        assert [answer.result() for answer in written] == [[1]] * ask.WRITERS


def test_batches_are_read_at_once_and_progress_is_reported(monkeypatch):
    """各批同时读（不是两批一轮）；读完一批报一次进度，接着报在排、在核，用时和用量记进 report。"""
    monkeypatch.setattr(ask, "SINGLE_CALL_CHARS", 1000)
    monkeypatch.setattr(ask, "BATCH_CHARS", 700)
    items = _passages(8, 250)
    total = len(ask._batches(items, ask.BATCH_CHARS))
    assert 2 < total <= ask.MAP_WORKERS
    # 每批都等到所有批都进来了才返回：要是一轮只读两批，这里会超时。
    everyone = threading.Barrier(total, timeout=5)

    def fake_chat(_settings, messages, usage=None, slot=None, **_kwargs):
        if first := _batch(messages):
            assert slot is ask._MAP_SLOT
            everyone.wait()
            usage["total_tokens"] = usage.get("total_tokens", 0) + 5
            return f"[{first}] 讲透了", "m"
        assert slot is None
        usage["total_tokens"] = usage.get("total_tokens", 0) + 10
        return _page(1), "m"

    monkeypatch.setattr(ask, "chat", fake_chat)
    events: list[dict] = []
    report: dict = {}
    assert _pick(_settings(), items, report, progress=events.append) == [1]
    reading = [event for event in events if event["stage"] == "reading"]
    assert [event["done"] for event in reading] == list(range(total + 1))
    assert all(event["total"] == total for event in reading)
    assert events[len(reading):] == [{"stage": "arranging"}, {"stage": "checking"}]
    assert report["failed_batches"] == []
    assert report["usage"]["total_tokens"] == 5 * total + 10
    assert report["read_s"] >= 0 and report["write_s"] >= 0 and report["check_s"] >= 0


def _arranger(monkeypatch, fails):
    """假模型：fails 里的档位想完了正文是空的。返回每次调用用的档位。"""
    efforts: list[str] = []

    def fake_chat(settings, _messages, **kwargs):
        efforts.append(settings.llm_effort)
        assert kwargs["exact_max_tokens"] == ask.WRITE_MAX_TOKENS and kwargs["json_object"]
        if settings.llm_effort in fails:
            raise EmptyReply("正文为空")
        return _page(1), "m"

    monkeypatch.setattr(ask, "MAP_EFFORT", "high")
    monkeypatch.setattr(ask, "chat", fake_chat)
    return efforts


def test_arranging_that_thinks_itself_out_is_tried_once_more_with_less_effort(monkeypatch):
    efforts = _arranger(monkeypatch, {"max"})
    report: dict = {}
    assert _pick(_settings(effort="max"), _passages(1, 200), report) == [1]
    assert efforts == ["max", "high"] and report["lighter"] == "high"
    # 平常排得出来的不多问一次。
    efforts = _arranger(monkeypatch, set())
    report = {}
    _pick(_settings(effort="max"), _passages(1, 200), report)
    assert efforts == ["max"] and "lighter" not in report


def test_arranging_that_fails_at_the_lower_effort_too_is_reported(monkeypatch):
    efforts = _arranger(monkeypatch, {"max", "high"})
    with pytest.raises(LLMError):
        _pick(_settings(effort="max"), _passages(1, 200), {})
    assert efforts == ["max", "high"]
    efforts = _arranger(monkeypatch, {"low"})
    with pytest.raises(LLMError):
        _pick(_settings(effort="low"), _passages(1, 200), {})
    assert efforts == ["low"]


def test_an_unreadable_page_is_asked_for_once_more(monkeypatch):
    """不是 JSON 的换低一档再要一次；选的编号一条都对不上原文的，报错，不交一页空的。"""
    replies = ["这一页是这样排的：先讲工资。", _page(1), "读不出来", "还是读不出来", _page(40), _page(40)]
    efforts: list[str] = []

    def fake_chat(settings, _messages, **_kwargs):
        efforts.append(settings.llm_effort)
        return replies.pop(0), "m"

    monkeypatch.setattr(ask, "MAP_EFFORT", "high")
    monkeypatch.setattr(ask, "chat", fake_chat)
    assert _pick(_settings(), _passages(1, 200), {}) == [1] and efforts == ["max", "high"]
    for _ in range(2):
        with pytest.raises(LLMError, match="对不上原文"):
            _pick(_settings(), _passages(1, 200), {})
    assert replies == [] and efforts == ["max", "high"] * 3


def test_nothing_worth_showing_is_an_answer_of_its_own(monkeypatch):
    monkeypatch.setattr(ask, "chat", lambda *_a, **_k: ('{"groups": [], "lead": ""}', "m"))
    report: dict = {}
    answer, _model = ask.compose(_settings(), FORM, _passages(1, 200), ["甲"], report, widen=lambda *_a: None)
    assert answer == ask.NOTHING and report["arranged"] == {"lead": "", "groups": []} and "check_s" not in report
