"""关注页用的两件纯计算：作者对一家公司的态度转向，和按公司归拢的近况。

只吃已经整理好的判断（``company_views`` 的行，日期、作者都换算好了），不碰数据库、不调模型，单测直接喂假数据。

态度转向怎么算（``stance_changes``）：

- 同一位作者、同一家公司，按时间从旧到新排。一位作者有几个来源（方伟公众号、方伟星球）算同一位。
- 只看看好（positive）和看淡（negative）。中性、两面不算方向，也不打断前后：模型拿不准时写中性，
  两面多是一篇里好坏都谈，把它们当信号，每条中性都会被标成一次变化。
- 此前的方向要连着出现至少 ``settled`` 次（默认 2）才算「原来的看法」。11-11 公司页去掉「态度变化」筛选，
  原因是相邻两条常常说的是两件事（服务看好、硬件看淡），一来一回全被标成变了；要求原来的方向先站稳，
  这种一条看好一条看淡交替出现的就不算。代价是只有一条旧判断的作者，转了也看不出来。
- 先后排不出来的不算：同一天里有没写钟点的判断，这一天的几条当成同一时刻；同一时刻既有看好又有看淡，
  这一刻不算任何方向，前后从头数。没有日期的判断不参加。
"""

from __future__ import annotations

import re
from datetime import datetime

DIRECTIONS = ("positive", "negative")
SETTLED = 2
# 关注页：近况看 30 天，态度转向看 60 天。
ACTIVE_DAYS = 30
CHANGE_DAYS = 60
LATEST_PER_COMPANY = 3
FALSIFIERS_PER_COMPANY = 3
CHANGES_PER_COMPANY = 3

_NOT_WORD = re.compile(r"[\W_]+", re.UNICODE)


def _order(row: dict) -> tuple:
    return (row["published_at"], row["article_id"])


def _steps(rows: list[dict]) -> list[list[dict]]:
    """把一位作者对一家公司的判断排成先后分明的几步。同一步里的几条分不出先后。"""
    by_day: dict[str, list[dict]] = {}
    for row in rows:
        by_day.setdefault(row["date"], []).append(row)
    steps: list[list[dict]] = []
    for day in sorted(by_day):
        group = sorted(by_day[day], key=_order)
        if not all(row.get("time_known") for row in group):
            # 只有日期的判断可能发生在这一天的任何时刻，整天算一步。
            steps.append(group)
            continue
        moments: dict[datetime, list[dict]] = {}
        for row in group:
            moments.setdefault(row["published_at"], []).append(row)
        steps.extend(moments[moment] for moment in sorted(moments))
    return steps


def _pair_changes(rows: list[dict], settled: int) -> list[dict]:
    events: list[dict] = []
    run_stance: str | None = None
    run_len = 0
    run_first: list[dict] | None = None
    run_last: list[dict] | None = None
    for step in _steps(rows):
        stances = {row["stance"] for row in step}
        if len(stances) != 1:
            run_stance, run_len, run_first, run_last = None, 0, None, None
            continue
        stance = next(iter(stances))
        if stance == run_stance:
            run_len += 1
            run_last = step
            continue
        if run_stance is not None and run_len >= settled and run_first and run_last:
            events.append(
                {
                    "before": run_last[-1],
                    "after": step[0],
                    "held": run_len,
                    "held_from": run_first[0]["date"],
                }
            )
        run_stance, run_len, run_first, run_last = stance, 1, step, step
    return events


def stance_changes(rows: list[dict], *, since: datetime | None = None, settled: int = SETTLED) -> list[dict]:
    """一批判断里的态度转向，新的在前。

    rows 每条要有 company_id、author、article_id、stance、published_at（带时区的 datetime，没有就是 None）、
    time_known（钟点是不是原文里有的）、date（展示时区的 ``YYYY-MM-DD``）。
    返回 ``{"company_id", "author", "before", "after", "held", "held_from"}``：before 是转向前最后一条，
    after 是转过来的第一条，held 是原来的方向连着出现了几次，held_from 是从哪天起。
    since 给了就只留 after 在这之后（含）的。
    """
    pairs: dict[tuple, list[dict]] = {}
    for row in rows:
        if row.get("published_at") is None or row.get("stance") not in DIRECTIONS:
            continue
        pairs.setdefault((row["company_id"], row["author"]), []).append(row)
    found: list[dict] = []
    for (company_id, author), group in pairs.items():
        for event in _pair_changes(group, max(1, settled)):
            if since is not None and event["after"]["published_at"] < since:
                continue
            found.append({"company_id": company_id, "author": author, **event})
    found.sort(key=lambda event: _order(event["after"]), reverse=True)
    return found


def _same_text_key(text: str) -> str:
    return _NOT_WORD.sub("", str(text or "")).casefold()


def watch_board(
    companies: dict[int, dict],
    deep: dict[int, dict],
    views: list[dict],
    changes: list[dict],
    *,
    latest: int = LATEST_PER_COMPANY,
    falsifiers: int = FALSIFIERS_PER_COMPANY,
    per_company_changes: int = CHANGES_PER_COMPANY,
) -> list[dict]:
    """关注页的公司列表：近期有新文章、新判断或态度转向的公司，最近有动静的在前。

    companies：公司 id 到 ``{"id", "name", "ticker"}``；不在里面的公司不列。
    deep：公司 id 到 ``{"deep": 近期深入谈到的篇数, "last_at": 最近一篇的时刻}``。
    views：近期的判断，新的在前，每条要有 company_id、published_at，其余字段原样带到页面上。
    changes：``stance_changes`` 的结果（新的在前）。
    """
    board: dict[int, dict] = {}

    def entry(company_id: int) -> dict | None:
        if company_id not in companies:
            return None
        if company_id not in board:
            company = companies[company_id]
            board[company_id] = {
                **company,
                "deep": 0,
                "latest": [],
                "views": 0,
                "changes": [],
                "falsifiers": [],
                "active_at": None,
                "_seen": set(),
            }
        return board[company_id]

    def touch(item: dict, moment) -> None:
        if moment is not None and (item["active_at"] is None or moment > item["active_at"]):
            item["active_at"] = moment

    for company_id, stats in deep.items():
        item = entry(company_id)
        if item is None or not stats.get("deep"):
            continue
        item["deep"] = int(stats["deep"])
        touch(item, stats.get("last_at"))
    for view in views:
        item = entry(view["company_id"])
        if item is None:
            continue
        item["views"] += 1
        touch(item, view.get("published_at"))
        if len(item["latest"]) < latest:
            item["latest"].append(view)
        for text in view.get("falsifiers") or []:
            key = _same_text_key(text)
            if not key or key in item["_seen"] or len(item["falsifiers"]) >= falsifiers:
                continue
            item["_seen"].add(key)
            item["falsifiers"].append({"text": text, "view": view})
    for change in changes:
        item = entry(change["company_id"])
        if item is None:
            continue
        touch(item, change["after"].get("published_at"))
        if len(item["changes"]) < per_company_changes:
            item["changes"].append(change)
    rows = [item for item in board.values() if item["deep"] or item["latest"] or item["changes"]]
    for item in rows:
        item.pop("_seen", None)
    rows.sort(
        key=lambda item: (
            item["active_at"] is not None,
            item["active_at"].timestamp() if item["active_at"] else 0.0,
            len(item["changes"]),
            item["deep"],
            -int(item["id"]),
        ),
        reverse=True,
    )
    return rows
