"""分批读资料的三道限：降档、token 上限、单批超时按读取失败处理（12-14）；写回答想得太久时换低一档（12-23）。

各批同时读、一批出错不拖累别的、边写边报进度也在这里。
"""
from __future__ import annotations

import threading
import time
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
    return [
        {"n": n, "article_id": n, "ord": 0, "title": f"文{n}", "author": "甲", "source": "源", "date": "2026-12-01",
         "heading": "", "text": "字" * size, "before": "", "after": ""}
        for n in range(1, count + 1)
    ]


FORM = ask_forms.clean("free", {"question": "它靠什么赚钱"})
# 只看读资料、写这两步：请人读、改、拿原文对都不要。
ONLY_WRITE = {"reader": "", "edit": "", "verify": ""}


def _write(settings, passages, report, **options):
    return ask.compose(settings, FORM, passages, ["甲"], report, widen=lambda *_a: None, trial=ONLY_WRITE, **options)[0]


def _picking(messages) -> int:
    """是分批读的那几次：这一批的第一条是几号；是写回答的那次：0。"""
    if "该读的" not in messages[0]["content"]:
        return 0
    return int(messages[1]["content"].split("[", 1)[1].split("]", 1)[0])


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


def test_reading_uses_lower_effort_and_token_cap_while_writing_keeps_effort(monkeypatch):
    monkeypatch.setattr(ask, "MAP_EFFORT", "high")
    monkeypatch.setattr(ask, "MAP_MAX_TOKENS", 32768)
    calls: list[tuple[str, int | None, bool]] = []
    lock = threading.Lock()

    def fake_chat(settings, messages, **kwargs):
        first = _picking(messages)
        with lock:
            calls.append((settings.llm_effort, kwargs.get("exact_max_tokens"), bool(first)))
        return (f"该读的\n[{first}] 讲透了" if first else "回答[1]。"), "m"

    monkeypatch.setattr(ask, "chat", fake_chat)
    report: dict = {}
    assert _write(_settings(effort="max"), _passages(6, 20000), report) == "回答[1]。"
    reads = [c for c in calls if c[2]]
    assert reads and all(effort == "high" and cap == 32768 for effort, cap, _ in reads)
    assert [c for c in calls if not c[2]] == [("max", ask.WRITE_MAX_TOKENS, False)]
    assert report["map_effort"] == "high"
    assert report["timed_out_batches"] == [] and report["failed_batches"] == []


def test_slow_batch_is_dropped_as_read_failure(monkeypatch):
    monkeypatch.setattr(ask, "MAP_TIMEOUT_S", 1)
    release = threading.Event()
    written = []

    def fake_chat(settings, messages, **kwargs):
        first = _picking(messages)
        if not first:
            written.append(messages[1]["content"])
            return "回答[2]。", "m"
        if first == 1:
            release.wait(10)  # 第 1 批迟迟不交回
        return f"该读的\n[{first}] 讲透了", "m"

    monkeypatch.setattr(ask, "chat", fake_chat)
    report: dict = {}
    started = time.monotonic()
    try:
        answer = _write(_settings(), _passages(4, 30000), report)
    finally:
        release.set()
    assert time.monotonic() - started < 6
    assert answer == "回答[2]。"
    assert "《文2》" in written[0] and "《文1》" not in written[0]
    assert report["timed_out_batches"] == [1]
    assert report["failed_batches"] == [1]
    assert 1 in report["unread_citations"]


def test_one_failed_batch_does_not_stop_the_rest_but_all_failing_does(monkeypatch):
    monkeypatch.setattr(ask, "BATCH_CHARS", 700)
    monkeypatch.setattr(ask, "SINGLE_CALL_CHARS", 1000)
    items = _passages(6, 250)
    written = []

    def fake_chat(_settings, messages, **_kwargs):
        first = _picking(messages)
        if first == 1:
            raise LLMError("接口返回 503：busy")
        if first:
            # 串到别的批次的编号不算，只收这一批自己的。
            return f"该读的\n[1] 串错批次\n[{first}] 讲透了", "m"
        written.append(messages[1]["content"])
        return "汇总[3]。", "m"

    monkeypatch.setattr(ask, "chat", fake_chat)
    report: dict = {}
    assert _write(None, items, report) == "汇总[3]。"
    assert report["failed_batches"] == [1] and report["unread_citations"] == [1, 2]
    assert "《文3》" in written[0] and "《文5》" in written[0] and "《文1》" not in written[0]

    def always_fail(_settings, _messages, **_kwargs):
        raise LLMError("接口返回 503：busy")

    monkeypatch.setattr(ask, "chat", always_fail)
    report = {}
    with pytest.raises(LLMError, match="每一批都失败"):
        _write(None, items, report)
    assert report["failed_batches"] == [1, 2, 3]


def test_a_batch_that_names_no_source_counts_as_unread(monkeypatch):
    monkeypatch.setattr(ask, "BATCH_CHARS", 1)
    monkeypatch.setattr(ask, "SINGLE_CALL_CHARS", 1)

    def fake_chat(_settings, messages, **_kwargs):
        assert _picking(messages), "一批都没读到，不该动笔"
        return "该读的\n订阅收入翻倍[3]。", "m"

    monkeypatch.setattr(ask, "chat", fake_chat)
    report: dict = {}
    with pytest.raises(LLMError, match="每一批都失败"):
        _write(None, _passages(2, 80), report)
    assert report["failed_batches"] == report["unread_citations"] == [1, 2]


def test_batches_are_read_at_once_and_progress_is_reported(monkeypatch):
    """各批同时读（不是两批一轮）；读完一批报一次进度，写回答时把写到目前的正文报出去，用时和用量记进 report。"""
    monkeypatch.setattr(ask, "SINGLE_CALL_CHARS", 1000)
    monkeypatch.setattr(ask, "BATCH_CHARS", 700)
    items = _passages(8, 250)
    total = len(ask._batches(items, ask.BATCH_CHARS))
    assert 2 < total <= ask.MAP_WORKERS
    # 每批都等到所有批都进来了才返回：要是一轮只读两批，这里会超时。
    everyone = threading.Barrier(total, timeout=5)

    def fake_chat(_settings, messages, usage=None, on_text=None, slot=None, **_kwargs):
        if first := _picking(messages):
            assert slot is ask._MAP_SLOT and on_text is None
            everyone.wait()
            usage["total_tokens"] = usage.get("total_tokens", 0) + 5
            return f"该读的\n[{first}] 讲透了", "m"
        assert slot is None
        on_text("汇总")
        on_text("汇总[1]。")
        usage["total_tokens"] = usage.get("total_tokens", 0) + 10
        return "汇总[1]。", "m"

    monkeypatch.setattr(ask, "chat", fake_chat)
    events: list[dict] = []
    report: dict = {}
    assert _write(None, items, report, progress=events.append) == "汇总[1]。"
    reading = [event for event in events if event["stage"] == "reading"]
    assert [event["done"] for event in reading] == list(range(total + 1))
    assert all(event["total"] == total for event in reading)
    assert events[len(reading):len(reading) + 3] == [
        {"stage": "writing"},
        {"stage": "writing", "text": "汇总"},
        {"stage": "writing", "text": "汇总[1]。"},
    ]
    assert report["failed_batches"] == []
    assert report["usage"]["total_tokens"] == 5 * total + 10
    assert report["read_s"] >= 0 and report["write_s"] >= 0


def _writer(monkeypatch, fails):
    """假模型：fails 里的档位想完了正文是空的。返回每次调用用的档位。"""
    efforts: list[str] = []

    def fake_chat(settings, _messages, **kwargs):
        efforts.append(settings.llm_effort)
        assert kwargs["exact_max_tokens"] == ask.WRITE_MAX_TOKENS
        if settings.llm_effort in fails:
            raise EmptyReply("正文为空")
        return "回答[1]。", "m"

    monkeypatch.setattr(ask, "MAP_EFFORT", "high")
    monkeypatch.setattr(ask, "chat", fake_chat)
    return efforts


def test_writing_that_thinks_itself_out_is_tried_once_more_with_less_effort(monkeypatch):
    efforts = _writer(monkeypatch, {"max"})
    report: dict = {}
    answer = _write(_settings(effort="max"), _passages(1, 200), report)
    assert answer == "回答[1]。" and efforts == ["max", "high"] and report["lighter"] == "high"
    # 平常写得出来的不多问一次。
    efforts = _writer(monkeypatch, set())
    report = {}
    _write(_settings(effort="max"), _passages(1, 200), report)
    assert efforts == ["max"] and "lighter" not in report


def test_writing_that_fails_at_the_lower_effort_too_is_reported(monkeypatch):
    efforts = _writer(monkeypatch, {"max", "high"})
    with pytest.raises(LLMError):
        _write(_settings(effort="max"), _passages(1, 200), {})
    assert efforts == ["max", "high"]
    efforts = _writer(monkeypatch, {"low"})
    with pytest.raises(LLMError):
        _write(_settings(effort="low"), _passages(1, 200), {})
    assert efforts == ["low"]
