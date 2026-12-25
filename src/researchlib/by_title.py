"""读者记得标题、来找那一篇的：打「拼多多美团吃京东」，要的是《拼多多美团生吃京东》。

搜索页摆的是一段一段的原文。照着标题搜，摆出来的是那一篇里的哪几段说不准；整篇都是图、没几个字的，一段也没有。12-25 拿
75 个标题一字不差地在线上搜，15 个头一条是别的文章，两个第一页没有它。标题对得上的，框下面直接给那一篇。
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from dataclasses import replace

from researchlib.retrieval import Query, titled
from researchlib.sources import authored_sources
from researchlib.web.queries import Scope

# 汉字一个一个数，英文一个词算两个字，数字一串算一个。
_PIECE = re.compile(r"[a-z]+|\d+(?:\.\d+)?|[^\W\d_a-z]")
_LATIN = frozenset("abcdefghijklmnopqrstuvwxyz")
_CLAUSE = re.compile(r"[，,：:｜|丨；;。？?！!—–]")
# 打的字至少这么多标题里写着：「怎么看」「为什么」标题里没有的，是在问事情，不是在找哪一篇。
WRITTEN = 0.85
# 至少占标题这么多，或者占标题里逗开的一截这么多。再少，标题说的多半是别的事，顺带写到这几个字。
OF_TITLE, OF_CLAUSE = 0.25, 0.55
# 打的不到这么多字，多半是在问一件事（「品牌溢价」），要占标题四成；只写了一个词的（「边际成本」），几乎一字不差才算。
SHORT, OF_SHORT, OF_ONE_WORD = 6, 0.4, 0.85


def find(conn, query: Query, typed: str, scope: Scope, sources, limit: int = 2) -> list[dict]:
    """标题对得上的那一篇，最多 limit 篇，最像的在前。query 是认好的问题，typed 是读者打的原样。"""
    size = _pieces(typed).total()
    if query.bare or query.excludes or size < 3:
        return []
    authored = {source.id for source in authored_sources(sources)}
    within = replace(scope, source_ids=[one for one in scope.source_ids if one in authored])
    words = {term.group for term in query.terms if term.group >= 0 and not term.aside}
    least = 0.0 if size >= SHORT else OF_SHORT if len(words) > 1 else OF_ONE_WORD
    # 同一个标题在公众号和星球里各有一篇的，给长的那篇。
    fullest: dict[str, tuple[float, dict]] = {}
    for row in titled(conn, query, within):
        close = max(closeness(typed, row["title"]), closeness(typed, row["title_zh"]))
        before = fullest.get(row["title"])
        if close > least and (before is None or row["size"] > before[1]["size"]):
            fullest[row["title"]] = (close, row)
    near = sorted(fullest.values(), key=lambda one: one[0], reverse=True)[:limit]
    return [row for close, row in near if close >= near[0][0] * 0.8]


def closeness(typed: str, title: str) -> float:
    """打的这几个字占标题几成，最多是 1；对不上的是 0。"""
    said, best = _pieces(typed), 0.0
    # 对上整个标题的，排在只对上一截的前面。
    parts = [(title, OF_TITLE, 1.0), *((clause, OF_CLAUSE, 0.9) for clause in _CLAUSE.split(title))]
    for part, least, worth in parts:
        told = _pieces(part)
        if said and told and said.total() >= least * told.total():
            written = (said & told).total() / said.total()
            if written >= WRITTEN:
                best = max(best, min(said.total() / told.total(), 1.0) * written * worth)
    return best


def _pieces(text: str) -> Counter[str]:
    pieces = Counter(_PIECE.findall(unicodedata.normalize("NFKC", text or "").casefold()))
    return Counter({piece: count * (2 if piece[0] in _LATIN else 1) for piece, count in pieces.items()})
