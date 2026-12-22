"""分批摘录的三道限：摘录降档、token 上限、单批超时按读取失败处理（12-14）；写回答想得太久时换低一档（12-23）。"""
from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

import researchlib.ask as ask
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
        {"n": n, "title": f"文{n}", "author": "甲", "source": "源", "date": "2026-12-01",
         "heading": "", "text": "字" * size}
        for n in range(1, count + 1)
    ]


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


def test_extract_uses_lower_effort_and_token_cap_while_writing_keeps_effort(monkeypatch):
    monkeypatch.setattr(ask, "MAP_EFFORT", "high")
    monkeypatch.setattr(ask, "MAP_MAX_TOKENS", 32768)
    calls: list[tuple[str, int | None, bool]] = []
    lock = threading.Lock()

    def fake_chat(settings, messages, **kwargs):
        extracting = "本步骤只摘录" in messages[0]["content"]
        with lock:
            calls.append((settings.llm_effort, kwargs.get("exact_max_tokens"), extracting))
        if extracting:
            first = messages[1]["content"].split("[", 1)[1].split("]", 1)[0]
            return f"要点「原话」[{first}]", "m"
        return "回答 [1]", "m"

    monkeypatch.setattr(ask, "chat", fake_chat)
    report: dict = {}
    answer, _ = ask.synthesize(_settings(effort="max"), "问题", _passages(6, 20000), report)
    assert answer == "回答 [1]"
    maps = [c for c in calls if c[2]]
    writes = [c for c in calls if not c[2]]
    assert maps and all(effort == "high" and cap == 32768 for effort, cap, _ in maps)
    assert writes == [("max", ask.WRITE_MAX_TOKENS, False)]
    assert report["map_effort"] == "high"
    assert report["timed_out_batches"] == [] and report["failed_batches"] == []


def test_slow_batch_is_dropped_as_read_failure(monkeypatch):
    monkeypatch.setattr(ask, "MAP_TIMEOUT_S", 1)
    release = threading.Event()

    def fake_chat(settings, messages, **kwargs):
        if "本步骤只摘录" not in messages[0]["content"]:
            assert "读取失败" in messages[1]["content"]
            return "回答 [3]", "m"
        first = messages[1]["content"].split("[", 1)[1].split("]", 1)[0]
        if first == "1":
            release.wait(10)  # 第 1 批迟迟不交回
        return f"要点「原话」[{first}]", "m"

    monkeypatch.setattr(ask, "chat", fake_chat)
    report: dict = {}
    started = time.monotonic()
    try:
        answer, _ = ask.synthesize(_settings(), "问题", _passages(4, 30000), report)
    finally:
        release.set()
    assert time.monotonic() - started < 6
    assert answer == "回答 [3]"
    assert report["timed_out_batches"] == [1]
    assert report["failed_batches"] == [1]
    assert 1 in report["unread_citations"]


def _writer(monkeypatch, fails):
    """假模型：fails 里的档位想完了正文是空的。返回每次调用用的档位。"""
    efforts: list[str] = []

    def fake_chat(settings, _messages, **kwargs):
        efforts.append(settings.llm_effort)
        assert kwargs["exact_max_tokens"] == ask.WRITE_MAX_TOKENS
        if settings.llm_effort in fails:
            raise EmptyReply("正文为空")
        return "回答 [1]", "m"

    monkeypatch.setattr(ask, "MAP_EFFORT", "high")
    monkeypatch.setattr(ask, "chat", fake_chat)
    return efforts


def test_writing_that_thinks_itself_out_is_tried_once_more_with_less_effort(monkeypatch):
    efforts = _writer(monkeypatch, {"max"})
    report: dict = {}
    answer, _ = ask.synthesize(_settings(effort="max"), "问题", _passages(1, 200), report)
    assert answer == "回答 [1]" and efforts == ["max", "high"] and report["lighter"] == "high"
    # 平常写得出来的不多问一次。
    efforts = _writer(monkeypatch, set())
    report = {}
    ask.synthesize(_settings(effort="max"), "问题", _passages(1, 200), report)
    assert efforts == ["max"] and "lighter" not in report


def test_writing_that_fails_at_the_lower_effort_too_is_reported(monkeypatch):
    efforts = _writer(monkeypatch, {"max", "high"})
    with pytest.raises(LLMError):
        ask.synthesize(_settings(effort="max"), "问题", _passages(1, 200), {})
    assert efforts == ["max", "high"]
    efforts = _writer(monkeypatch, {"low"})
    with pytest.raises(LLMError):
        ask.synthesize(_settings(effort="low"), "问题", _passages(1, 200), {})
    assert efforts == ["low"]
