"""站内 DeepSeek 的固定强度。译制、问库、摘要、观点、论点共用这一组。

模型默认 deepseek-flash（DeepSeek-V4.1-Flash），thinking 打开、reasoning_effort=max（英文财报整份译中文关掉），
输出预算不低于 393216，上下文按 1M token。思考模式下 temperature、presence_penalty、
frequency_penalty 不起作用，请求里一律不发，也不发 fast。

鉴权不在这里，由 researchlib.llm / researchlib.translate.llm 按 DEEPSEEK_API_KEY 加 Bearer。

高峰价时段（``deepseek_peak_until``）单价翻倍，按队列、按清单的批量译制默认避开（research-translate）。
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from datetime import UTC, datetime

from researchlib.llm_provider import DEEPSEEK_DEFAULT_BASE_URL

DEEPSEEK_BASE_URL = DEEPSEEK_DEFAULT_BASE_URL
DEEPSEEK_MODEL_ID = "deepseek-flash"
DEEPSEEK_REASONING_EFFORT = "max"
DEEPSEEK_CONTEXT_TOKENS = 1_048_576
DEEPSEEK_OUTPUT_FLOOR = 393_216

# 问库按次选档时也按这个顺序列出来（researchlib.ask_model）。
DEEPSEEK_EFFORTS = ("low", "high", "max")
_ALLOWED_EFFORT = frozenset(DEEPSEEK_EFFORTS)
# 不思考。只给大批量、原文摆在眼前的活用（英文财报整份译中文）：八成的钱花在思考上，译得差不多。问库、站长都选不到。
DEEPSEEK_NO_THINKING = "off"

# 官方价目（api-docs.deepseek.com/quick_start/pricing，11-11 核过）：周一到周五 UTC 1 到 4 点、6 到 10 点
# 是高峰价，也就是北京时间 9 到 12 点、14 到 18 点；别的时段（含周末和国内法定节假日全天）按高峰价的一半收。
# 节假日这里不认，照样当高峰。
DEEPSEEK_PEAK_HOURS_UTC = ((1, 4), (6, 10))

# 这些字段会把强度或上下文从上面的口径拉开，请求里不能出现。
_FORBIDDEN_FIELDS = frozenset(
    {
        "temperature",
        "top_p",
        "presence_penalty",
        "frequency_penalty",
        "fast",
        "context_length",
        "context_window",
        "max_context_tokens",
        "max_input_tokens",
    }
)


def _env(environ: Mapping[str, str] | None) -> Mapping[str, str]:
    return os.environ if environ is None else environ


def deepseek_model(environ: Mapping[str, str] | None = None) -> str:
    """DEEPSEEK_MODEL 默认 deepseek-flash。"""
    env = _env(environ)
    model = (env.get("DEEPSEEK_MODEL", "").strip() or DEEPSEEK_MODEL_ID)
    return model


def deepseek_reasoning_effort(environ: Mapping[str, str] | None = None) -> str:
    """DEEPSEEK_REASONING_EFFORT，只认 low / high / max；xhigh 按 high，其余回到 max。"""
    raw = (_env(environ).get("DEEPSEEK_REASONING_EFFORT") or "").strip().lower()
    if raw in _ALLOWED_EFFORT:
        return raw
    if raw == "xhigh":
        return "high"
    return DEEPSEEK_REASONING_EFFORT


def deepseek_output_tokens(requested: int | None = None, environ: Mapping[str, str] | None = None) -> int:
    """输出 token 上限。DEEPSEEK_MAX_TOKENS / LLM_MAX_TOKENS 只能抬高，不能低于 393216。"""
    env = _env(environ)
    dedicated = env.get("DEEPSEEK_MAX_TOKENS", "").strip()
    if dedicated.isdigit():
        chosen = int(dedicated)
    else:
        raised = env.get("LLM_MAX_TOKENS", "").strip()
        chosen = int(raised) if raised.isdigit() else 0
    return max(chosen, requested or 0, DEEPSEEK_OUTPUT_FLOOR)


def completion_params(
    *,
    max_tokens: int | None = None,
    environ: Mapping[str, str] | None = None,
    effort: str | None = None,
) -> dict:
    """chat/completions 里和强度有关的字段。不带 temperature，也不另传更小的上下文。

    ``effort`` 只给问库按次选档用（``researchlib.ask_model``），不传就按 DEEPSEEK_REASONING_EFFORT（默认 max）。
    ``off`` 关掉思考。
    """
    if effort == DEEPSEEK_NO_THINKING:
        return {"model": deepseek_model(environ), "max_tokens": deepseek_output_tokens(max_tokens, environ),
                "thinking": {"type": "disabled"}}
    if effort is not None and effort not in _ALLOWED_EFFORT:
        raise RuntimeError(f"DeepSeek 没有这一档思考强度：{effort}")
    params = {
        "model": deepseek_model(environ),
        "max_tokens": deepseek_output_tokens(max_tokens, environ),
        "reasoning_effort": effort or deepseek_reasoning_effort(environ),
        "thinking": {"type": "enabled"},
    }
    forbidden = _FORBIDDEN_FIELDS.intersection(params)
    if forbidden:
        raise RuntimeError(f"DeepSeek 请求不能带 {', '.join(sorted(forbidden))}")
    return params


def deepseek_peak_until(now: datetime) -> datetime | None:
    """now（要带时区）落在 DeepSeek 高峰价时段里，就交回这一段结束的时刻（UTC）；不在就交回 None。"""
    moment = now.astimezone(UTC)
    if moment.weekday() >= 5:
        return None
    for start, end in DEEPSEEK_PEAK_HOURS_UTC:
        if start <= moment.hour < end:
            return moment.replace(hour=end, minute=0, second=0, microsecond=0)
    return None
