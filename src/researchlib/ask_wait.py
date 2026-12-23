"""AI 在后台读的时候，页面上写什么：走到哪一步，大约还要几分钟；没做成的，为什么、该做什么。

进度来自 llm_answers.stats.progress（ask._Progress），还要多久按最近排好的十几条的中位数估，不调模型。
"""

from __future__ import annotations

import math
import re

from researchlib.ask_forms import ARRANGED, NOTE_FORMS
from researchlib.ask_model import DEPTH_FAST

# 排好的不够这么多条时用的默认秒数：找原文，分批读，挑和排，从头再看一遍。「讲懂开市客」#95 是 24、47、425。
TYPICAL = {
    "full": {"find": 25.0, "read": 60.0, "write": 400.0, "check": 50.0},
    "fast": {"find": 10.0, "read": 0.0, "write": 60.0, "check": 10.0},
}
ENOUGH = 5
# 现去官方网站取财报（filings.on_request），多花这么久。
FETCH_S = 30.0


def typical(conn, *, fast: bool) -> dict[str, float]:
    """最近排好的十几条各步用了多少秒（中位数）。以前写成文章的更久，试写的可能跳过几步，文章页上的几秒就好，都不拿来估。"""
    row = conn.execute(
        """
        SELECT count(*)::int AS n,
               percentile_cont(0.5) WITHIN GROUP (ORDER BY coalesce((stats ->> 'expand_s')::float, 0)
                                                         + coalesce((stats ->> 'retrieve_s')::float, 0)) AS find,
               percentile_cont(0.5) WITHIN GROUP (ORDER BY coalesce((stats ->> 'read_s')::float, 0)) AS read,
               percentile_cont(0.5) WITHIN GROUP (ORDER BY coalesce((stats ->> 'write_s')::float, 0)) AS write,
               percentile_cont(0.5) WITHIN GROUP (ORDER BY coalesce((stats ->> 'check_s')::float, 0)) AS check
        FROM (
          SELECT stats FROM llm_answers
          WHERE status = 'done' AND stats ? 'write_s'
            AND (coalesce(stats -> 'llm' ->> 'depth', 'full') = 'fast') = %s
            AND coalesce((stats ->> 'version')::int, 0) >= %s
            AND NOT stats ? 'trial' AND coalesce(scope -> 'form' ->> 'id', '') <> ALL(%s)
          ORDER BY created_at DESC LIMIT 15
        ) recent
        """,
        (fast, ARRANGED, list(NOTE_FORMS)),
    ).fetchone()
    base = TYPICAL["fast" if fast else "full"]
    if not row or row["n"] < ENOUGH:
        return dict(base)
    return {name: float(row[name] or 0) for name in base}


def minutes(usual: dict[str, float]) -> int:
    return max(1, math.ceil(sum(usual.values()) / 60))


def progress(row: dict, usual: dict[str, float]) -> dict:
    """{stage, text 正在做什么, part 走了百分之几, minutes 还要几分钟}。row 是 queries.get_answer 的一行。"""
    stats = row.get("stats") or {}
    state = stats.get("progress") or {}
    stage = state.get("stage") or "finding"
    done, total = int(state.get("done") or 0), int(state.get("total") or 0)
    found = len(row.get("citations") or [])
    left = sum(usual.values())
    if stage == "fetching":
        text = f"库里还没有{'、'.join(state.get('companies') or [])}的财报，正在去官方网站取最近的年报和季报"
        left += FETCH_S
    elif stage == "finding":
        text = "按这件事的几个方面，再多找一些原文"
    elif stage == "reading":
        text = f"正在读找到的 {found} 段原文" + (f"，分 {total} 批，读完 {done} 批" if total and done else "")
        left -= usual["find"] + usual["read"] * (done / total if total else 0)
    elif stage == "checking":
        text = "排好了，从头再看一遍"
        left = usual["check"]
    else:
        text = "读完了，正在挑讲得最透的几段，排先后"
        left = usual["write"] + usual["check"]
    whole = sum(usual.values()) or 1
    return {
        "stage": stage, "text": text, "part": min(95, max(4, round(100 * (1 - left / whole)))),
        "minutes": max(1, math.ceil(left / 60)),
    }


def trouble(error: str) -> str:
    """没做成的原因，说成读者看得懂、知道该做什么的一句。

    接口报错的原话是一长串代码，留在 llm_answers.error 里给接口和排查用；别的本来就是写给读者看的，照样放。
    """
    named = re.match(r"(?:连不上 )?(\S+) 接口", error)
    if named is None:
        return error
    name = named[1]
    code = re.search(r"接口返回 (\d{3})", error)
    status = int(code[1]) if code else 0
    if status == 402:
        return f"{name} 的余额用完了。充了值再来一遍。"
    if status in (401, 403):
        return f"{name} 不认现在用的密钥，要在 Mac mini 上换一个。"
    if status == 429 or status >= 500:
        return f"{name} 这会儿太忙，没做成。过几分钟再来一遍。"
    if error.startswith("连不上"):
        return f"连不上 {name}，没做成。过几分钟再来一遍。"
    return f"{name} 交回来的东西读不出来，没做成。可以再来一遍。"


def brief(row: dict) -> str:
    """文章页上那一条回答写到哪里了，一句话。"""
    stage = ((row.get("stats") or {}).get("progress") or {}).get("stage") or "finding"
    return {"finding": "正在找原文", "checking": "正在核对原话"}.get(stage, "正在写")


def is_fast(stats: dict | None) -> bool:
    return ((stats or {}).get("llm") or {}).get("depth") == DEPTH_FAST
