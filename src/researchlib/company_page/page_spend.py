"""公司页跟着新资料更新，这个月花了多少。到了 ``MONTHLY`` 就停，没看的留着下个月接着看。

平时用不到这个数（量过的价钱见 docs/company-page.md「新资料进来以后」）：它防的是一次导入几千篇，
或者哪里出了错反复花钱。
记在 status/company-pages.json，``research-status`` 不报，GET /api/v1/status 里看得到 ``spent_usd``、``waiting``（到了
上限没看的几家）、``failed``（最近一次没改成、过几天再试的几家）、``changed``（最近一次改了几家）。
"""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from researchlib import health
from researchlib.config import Settings
from researchlib.deepseek import deepseek_peak_until
from researchlib.llm_cost import PEAK_MULTIPLIER

TASK = "company-pages"
MONTHLY = 5.0


def _month(settings: Settings, moment: datetime) -> str:
    return moment.astimezone(ZoneInfo(settings.display_timezone)).strftime("%Y-%m")


def spent(settings: Settings, now: datetime | None = None) -> float:
    kept = health.read_status(settings.data_dir, TASK) or {}
    return float(kept["spent_usd"]) if kept.get("month") == _month(settings, now or datetime.now(UTC)) else 0.0


def room(settings: Settings, now: datetime | None = None) -> bool:
    return spent(settings, now) < MONTHLY


def note(settings: Settings, dollars: float, *, now: datetime | None = None, **told: int) -> float:
    """记上一笔（dollars 是非高峰价），交回这个月一共多少。told 是 waiting、failed、changed。"""
    moment = now or datetime.now(UTC)
    total = spent(settings, moment) + dollars * (PEAK_MULTIPLIER if deepseek_peak_until(moment) else 1)
    health.write_status(
        settings.data_dir, TASK, True, f"这个月更新公司页花了 {total:.2f} 美元，上限 {MONTHLY:.2f} 美元",
        month=_month(settings, moment), spent_usd=round(total, 4), limit_usd=MONTHLY, **told)
    return total
