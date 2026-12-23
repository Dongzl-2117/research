"""问库在后台写的时候，页面上显示什么：走到哪一步、大约还要多久、先读哪几段原文。

一篇全读的要写十分钟上下（分批读资料一分半，写四分多钟，请读者读、从头改、拿原文逐句对三分钟）。进度来自
llm_answers.stats.progress（ask._Progress），还要多久按最近写好的十几篇的中位数估，不调模型。
"""

from __future__ import annotations

import math
import re

from researchlib.ask_forms import NOTE_FORMS
from researchlib.ask_model import DEPTH_FAST
from researchlib.chunks import OCR_ORD_BASE

# 写好的不够这么多篇时用的默认秒数：找原文、分批读、写、从头改和拿原文逐句对（12-23 上线后写的 11 篇的中位数）。
TYPICAL = {
    "full": {"find": 10.0, "read": 85.0, "write": 260.0, "check": 190.0},
    "fast": {"find": 8.0, "read": 0.0, "write": 60.0, "check": 0.0},
}
ENOUGH = 5
# 回答的第一个字出来以后很快就写完：时间几乎都花在动笔之前的思考上（12-15 实测）。
TAIL_S = 45.0


def typical(conn, *, fast: bool, form: bool) -> dict[str, float]:
    """最近写好的十几篇各步用了多少秒（中位数）。试写的可能跳过几步，写在文章旁边的几秒就好，都不拿来估。"""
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
            AND (scope ? 'form') = %s
            AND NOT stats ? 'trial' AND coalesce(scope -> 'form' ->> 'id', '') <> ALL(%s)
          ORDER BY created_at DESC LIMIT 15
        ) recent
        """,
        (fast, form, list(NOTE_FORMS)),
    ).fetchone()
    base = TYPICAL["fast" if fast else "full"]
    if not row or row["n"] < ENOUGH:
        return dict(base)
    return {name: float(row[name] or 0) for name in base}


def progress(row: dict, usual: dict[str, float]) -> dict:
    """三步各到了哪里，还要几分钟。row 是 queries.get_answer 的一行。"""
    stats = row.get("stats") or {}
    state = stats.get("progress") or {}
    stage = state.get("stage") or "finding"
    # 动笔以前列提纲，算在写的那一步里。
    if planning := stage == "planning":
        stage = "writing"
    citations = row.get("citations") or []
    written = len(row.get("answer") or "")
    done, total = int(state.get("done") or 0), int(state.get("total") or 0)

    left = usual["write"] + usual["check"]
    if stage == "finding":
        left += usual["find"] + (0 if _reads_at_once(stats) else usual["read"])
    elif stage == "reading":
        left += usual["read"] * (1 - done / total if total else 1)
    elif stage == "writing" and written:
        left = TAIL_S + usual["check"]
    elif stage == "checking":
        left = usual["check"]

    articles = len({item.get("article_id") for item in citations})
    if stage == "finding":
        found = f"已经有 {len(citations)} 段，还在找"
    else:
        found = f"{len(citations)} 段原文，出自 {articles} 篇"
    if stage == "reading" and total:
        reading = f"分 {total} 批读，读完 {done} 批"
    elif stage in ("writing", "checking"):
        reading = "最该读的几段挑出来了"
    else:
        reading = "分几批读，挑出最该读的几段"
    # 快答没有从头改、拿原文对那两遍。
    then = "逐句核对原话" if _reads_at_once(stats) else "从头改一遍，再拿原文逐句对"
    writing = f"写完了，正在{then}" if stage == "checking" else f"写完{then}"
    if planning:
        writing = "先定好每一节讲哪几件事"
    order = {"finding": 0, "reading": 1, "writing": 2, "checking": 2}.get(stage, 0)
    names = (("正在找", "找到了"), ("读", "读完了"), ("写", "写"))
    steps = []
    for index, note in enumerate((found, reading, writing)):
        passed, now = index < order, index == order
        name = names[index][1] if passed else names[index][0]
        if now and index:
            name = "正在" + names[index][0]
        steps.append({"name": name, "note": note, "state": "done" if passed else "now" if now else "", "part": 30})
    if stage == "reading" and total:
        steps[1]["part"] = max(6, round(100 * done / total))
    elif stage == "writing":
        steps[2]["part"] = 70 if written else 10 if planning else 25
    elif stage == "checking":
        steps[2]["part"] = 90
    minutes = math.ceil(left / 60)
    return {"stage": stage, "steps": steps, "minutes": minutes, "turn": done if stage == "reading" else order * 9}


def brief(row: dict) -> str:
    """文章页上那一条回答写到哪里了，一句话。"""
    stage = ((row.get("stats") or {}).get("progress") or {}).get("stage") or "finding"
    return {"finding": "正在找原文", "checking": "正在核对原话"}.get(stage, "正在写")


def _reads_at_once(stats: dict) -> bool:
    return (stats.get("llm") or {}).get("depth") == DEPTH_FAST


# 等的时候先读的几句：讲因果、讲钱的优先。
_CAUSE = re.compile(r"因为|所以|只要|才能|靠的|靠着|省下|赚|毛利|成本|利润|价格|便宜|复购|份额|护城河|本质")
_SPOKEN = re.compile(r"^.{0,10}[：:]|https?:|@|图片|链接|点击|关注|转发|公众号|[#*|<>\[\]【】]")
_SENTENCES = re.compile(r"[^。！？\n]+[。！？]?[”」』）]*")
_NUMBERED = re.compile(r"^\s*(?:\d{1,2}|[一二三四五六七八九十]{1,2})\s*[.、)）]\s*")
GLIMPSE = (26, 88)
SHOWN = 3


def glimpses(passages: list[dict], terms: list[str], turn: int) -> list[dict]:
    """已经读到的三段：每篇最多一句，挑讲得透的。turn 变了就换三句，同一步里不变。"""
    words = [term for term in (terms or []) if isinstance(term, str) and len(term) >= 2]
    best: dict[int, tuple[float, int, str, dict]] = {}
    for index, item in enumerate(passages):
        # 识图的字多是截图里别人说的，英文原文读者看着慢，都不拿来垫场。
        if item.get("withheld") or int(item.get("ord") or 0) >= OCR_ORD_BASE:
            continue
        for sentence in _SENTENCES.findall(item.get("text") or ""):
            text = _NUMBERED.sub("", " ".join(sentence.split()))
            chinese = len(re.findall(r"[一-鿿]", text))
            if not GLIMPSE[0] <= len(text) <= GLIMPSE[1] or chinese < len(text) * 0.6 or _SPOKEN.search(text):
                continue
            score = min(3, len(_CAUSE.findall(text))) + (2 if any(word in text for word in words) else 0)
            score += 0.5 if re.search(r"\d", text) else 0
            kept = best.get(item["article_id"])
            if score >= 2 and (kept is None or score > kept[0]):
                best[item["article_id"]] = (score, index, text, item)
    ranked = sorted(best.values(), key=lambda entry: (-entry[0], entry[1]))[: SHOWN * 7]
    if len(ranked) < SHOWN:
        return []
    start = (turn % (len(ranked) // SHOWN)) * SHOWN
    return [
        {"text": text, "title": item.get("title") or "", "author": item.get("author") or "",
         "date": item.get("date") or "", "url": item.get("url") or ""}
        for _score, _index, text, item in ranked[start: start + SHOWN]
    ]
