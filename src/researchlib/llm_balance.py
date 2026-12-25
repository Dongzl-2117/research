"""DeepSeek 账户的余额还够用几天：``research-llm-balance``（夜间补齐一开头跑，不调模型、不花钱）。

用量从余额里扣，扣完的那一刻 AI 整理、译制、摘要、识图一起停，没有谁来说一声：12-25 早上 07:36 用完，到有人在
网站上提问才知道为什么。这里每晚问一次官方的余额接口，和前几晚的读数比出一天花多少，写进
status/llm-balance.json。剩得不到 ``KEEP``、或者不够 ``WARN_DAYS`` 天，就算有问题：research-status 和
GET /api/v1/status 都报，每天的巡检读得到，充值还来得及。

退出码：0 够用，或者这次没问到（下一晚再问）；``EXIT_LOW`` 快用完了。夜间补齐看到它就先不识积压的图，
剩下的钱留给提问和新文章，充了值的那一晚接着识。
"""

from __future__ import annotations

import argparse
import http.client
import json
import sys
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta
from itertools import pairwise

from researchlib import health
from researchlib.config import Settings
from researchlib.llm_provider import PROVIDER_DEEPSEEK, deepseek_api_key, provider_base_url

TASK = "llm-balance"
TOP_UP = "platform.deepseek.com/top_up"
# 还够不到这么多天就报。看见了再去充，中间常常隔一两天。
WARN_DAYS = 5
# 剩得不到这么多也报，不管一天花多少：一次深读约 0.2 美元，这些够问二十来次。
KEEP = {"USD": 5.0, "CNY": 35.0}
NAMES = {"USD": "美元", "CNY": "元"}
# 快用完了。和别的命令的 1（出错）、2（整批停）、3（暂停）分开。
EXIT_LOW = 4
# 比一天花多少时最多看这么久以前的读数；几段加起来至少这么长才算，一天半总跨着两晚。
LOOK_BACK = timedelta(days=8)
ENOUGH = timedelta(hours=36)
TIMEOUT_S = 30.0

Reading = tuple[datetime, float]


def parse(body: object) -> tuple[float, str, bool]:
    """余额接口的回答：还有多少、什么币种、还能不能调。几种币都有时看最多的那一种，别的是 0。"""
    found: list[tuple[float, str]] = []
    infos = body.get("balance_infos") if isinstance(body, dict) else None
    for item in infos if isinstance(infos, list) else []:
        try:
            found.append((float(item["total_balance"]), str(item["currency"]).upper()))
        except (KeyError, TypeError, ValueError):
            continue
    if not found:
        raise ValueError("余额接口的回答里没有余额")
    total, currency = max(found)
    return total, currency, body.get("is_available") is not False


def fetch(base_url: str, key: str) -> tuple[float, str, bool]:
    request = urllib.request.Request(
        base_url.rstrip("/").removesuffix("/v1") + "/user/balance",
        headers={"Authorization": f"Bearer {key}", "Accept": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=TIMEOUT_S) as response:
        return parse(json.loads(response.read().decode("utf-8")))


def earlier(status: dict | None, currency: str, now: datetime) -> list[Reading]:
    """前几晚的读数，从旧到新。换了币种的、太久以前的不要。"""
    seen = status.get("seen") if status and status.get("currency") == currency else None
    found: list[Reading] = []
    for item in seen if isinstance(seen, list) else []:
        try:
            at, total = health.parse_time(item[0]), float(item[1])
        except (IndexError, KeyError, TypeError, ValueError):
            continue
        if at is not None and now - LOOK_BACK <= at < now:
            found.append((at, total))
    return sorted(found)


def per_day(seen: list[Reading]) -> float | None:
    """平常一天花多少：每两次读数算一段，按长短取中间那一段的，不取平均。

    几条线程同时试跑的那一天，花的抵得上平常十来天，平均下来往后好几晚都像快用完了。12-26 就是这样：前一天中午刚充过，
    只比出半天，算成只够 1 天，积压的图也停下没识。真的天天这么花，中间那一段就是它，照样报。
    两次读数之间变多了的是充过值，那一段看不出花了多少，不算。
    """
    parts = sorted(
        ((had - left) / ((after - before) / timedelta(days=1)), after - before)
        for (before, had), (after, left) in pairwise(seen)
        if left <= had and after > before
    )
    span = sum((length for _rate, length in parts), timedelta())
    passed = timedelta()
    for rate, length in parts if span >= ENOUGH else []:
        passed += length
        if passed * 2 >= span:
            return rate
    return None


def judge(total: float, currency: str, usable: bool, rate: float | None) -> tuple[bool, int | None, str]:
    """够不够用、还够几天（算不出来是 None）、一句话。"""
    unit = NAMES.get(currency, currency)
    if not usable or total <= 0:
        return False, 0, f"用完了，AI 整理、译制、摘要、识图都停着。去 {TOP_UP} 充值"
    days = int(total / rate) if rate else None
    left = f"还有 {total:.2f} {unit}" + (f"，照平常的用法够用 {days} 天" if days is not None else "")
    if total < KEEP.get(currency, 0.0) or (days is not None and days < WARN_DAYS):
        return False, days, f"{left}。去 {TOP_UP} 充值；充之前夜里不识积压的图"
    return True, days, left


def check(settings: Settings, *, now: datetime | None = None) -> int:
    moment = now or datetime.now(UTC)
    if settings.llm_provider != PROVIDER_DEEPSEEK:
        # 换回 Grok 以后，以前报的「快用完了」不能一直挂着。
        if health.read_status(settings.data_dir, TASK):
            health.write_status(settings.data_dir, TASK, True, "现在不用 DeepSeek")
        print("现在不用 DeepSeek，没有余额要看")
        return 0
    key = deepseek_api_key()
    if not key:
        print("没有配置 DEEPSEEK_API_KEY，问不了余额", file=sys.stderr)
        return 0
    try:
        total, currency, usable = fetch(provider_base_url(PROVIDER_DEEPSEEK), key)
    except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError) as exc:
        # 这次没问到不算用完，也不盖掉上一次的读数；连着几天问不到，状态会变成太久没成功。
        print(f"没问到余额：{exc}", file=sys.stderr)
        return 0
    seen = [*earlier(health.read_status(settings.data_dir, TASK), currency, moment), (moment, total)]
    fine, days, message = judge(total, currency, usable, per_day(seen))
    stamped = [[at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), value] for at, value in seen]
    extra = {} if days is None else {"days_left": days}
    health.write_status(settings.data_dir, TASK, fine, message, currency=currency, seen=stamped, **extra)
    print(message)
    return 0 if fine else EXIT_LOW


def main(argv: list[str] | None = None) -> int:
    argparse.ArgumentParser(
        prog="research-llm-balance", description="DeepSeek 的余额还够用几天（不花钱）；退出码 4 是快用完了"
    ).parse_args(argv)
    return check(Settings.from_env())


if __name__ == "__main__":
    raise SystemExit(main())
