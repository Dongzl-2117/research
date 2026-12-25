"""夜里更新「主要论点」这个月花了多少：最多 ``MONTHLY`` 美元，到了就停，下个月接着做。

一笔是一家公司：并进新判断的那一次，加上说法变了的几条重配「公司说」。照接口报的 token 和 ``llm_cost`` 的单价算，没做成
的也算，缓存便宜的那一截照全价算，只会比账单多。

记在 status/theses.json。到了上限、哪一家没答好，都不用人修，``research-status`` 不报，GET /api/v1/status 里不算进
problems。每天的巡检看得到：``spent_usd`` 是这个月花了多少，``waiting`` 是到了上限没做、等下个月的几家，``failed`` 是
最近一晚没答好、旧论点照旧摆着的几家。
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from researchlib import health
from researchlib.config import Settings
from researchlib.deepseek import deepseek_peak_until
from researchlib.llm_cost import dollars

TASK = "theses"
MONTHLY = 1.0
# 剩下的不到这么多就不开始下一家：贵的一家要花这么多，做到一半停不下来。
ONE = 0.10


def _month(settings: Settings, moment: datetime) -> str:
    return moment.astimezone(ZoneInfo(settings.display_timezone)).strftime("%Y-%m")


def spent(settings: Settings, now: datetime | None = None) -> float:
    """这个月已经花了多少美元。"""
    kept = health.read_status(settings.data_dir, TASK) or {}
    return float(kept["spent_usd"]) if kept.get("month") == _month(settings, now or datetime.now(UTC)) else 0.0


def room(settings: Settings, now: datetime | None = None) -> bool:
    """剩下的钱还够不够再做一家。"""
    return spent(settings, now) + ONE <= MONTHLY


def note(
    settings: Settings, usage: Mapping[str, int], *, waiting: int = 0, failed: int = 0, now: datetime | None = None
) -> str:
    """记上一笔（usage 见 ``llm.add_usage``），交回这个月的情形，一句话。waiting、failed 见本文件开头。"""
    moment = now or datetime.now(UTC)
    peak = deepseek_peak_until(moment) is not None
    total = spent(settings, moment) + dollars(usage.get("prompt", 0), usage.get("completion", 0), peak=peak)
    text = f"这个月更新论点花了 {total:.2f} 美元，上限 {MONTHLY:.2f} 美元"
    if waiting:
        text += f"；到上限了，还有 {waiting} 家等下个月"
    if failed:
        text += f"；{failed} 家没答好，旧的留着，下周再试"
    health.write_status(
        settings.data_dir, TASK, True, text,
        month=_month(settings, moment), spent_usd=round(total, 4), limit_usd=MONTHLY, waiting=waiting, failed=failed)
    return text
