"""照一份改法改在用的公司页：旧句换新句，存成新的一份，旧的留着。不调模型。

改法是一份 JSON：{"公司编号": [["旧句", "新句"], …]}。出处写成 [文章号#块号]（和页面链接里的一样）或者 [https://…]；
旧句里的出处照样写出来，新句里没动的出处原样留着。旧句在页面上要正好出现一次，对不上的报出来。
"""

from __future__ import annotations

import copy
import re
from collections.abc import Mapping

from researchlib.company_page import store
from researchlib.company_page.crosscheck import SENTENCE

_REF = re.compile(r"\[(\d+)#(\d+)\]|\[(https://[^\]\s]+)\]")
# 财报原文、作者原文一个字不动；作者原文只看程序外面那句说明。
_ORIGINAL = ("text", "url")


def _flat(text: str, now: Mapping[str, Mapping]) -> tuple[str, dict[str, str]]:
    """正文的出处换成 [文章号#块号]；重切过的文章用现在的块号（now 是 store.current 给的）。"""
    kept: dict[str, str] = {}

    def short(match: re.Match) -> str:
        words, url = match.groups()
        place = store.spot(now.get(url, {}).get("url", url))
        token = f"[{place[0]}#{place[1]}]" if place else f"[{url}]"
        kept.setdefault(token, f"[]({url})")
        return words + token

    return store.LINK.sub(short, text), kept


def _link(match: re.Match) -> str:
    return f"[](/articles/{match[1]}?chunk={match[2]})" if match[1] else f"[]({match[3]})"


def swap(node: dict | list, old: str, new: str, now: Mapping[str, Mapping]) -> int:
    """把 node 里所有的 old 换成 new，返回换了几处。"""
    done = 0
    for key, value in list(node.items() if isinstance(node, dict) else enumerate(node)):
        if key == "quotes":
            for one in value:
                if old in (one.get("why") or ""):
                    one["why"] = one["why"].replace(old, new)
                    done += 1
        elif isinstance(value, dict | list):
            done += swap(value, old, new, now)
        elif isinstance(value, str) and key not in _ORIGINAL:
            text, kept = _flat(value, now)
            if old in text:
                done += text.count(old)
                node[key] = _REF.sub(lambda m, kept=kept: kept.get(m[0]) or _link(m), text.replace(old, new))
    return done


def amend(body: Mapping, fixes: list, now: Mapping[str, Mapping]) -> tuple[dict, list[str]]:
    """(改好的一份, 没对上或者不止一处、没改的旧句)。"""
    body, missed = copy.deepcopy(dict(body)), []
    for old, new in fixes:
        trial = copy.deepcopy(body)
        if swap(trial, old, new, now) == 1:
            body = trial
        else:
            missed.append(old)
    return body, missed


def cited(conn, row: Mapping, body: Mapping) -> tuple[list[dict], list[str]]:
    """(改好的一份的出处, 找不到的地址)。原来就有的用存着的那份：文章重切过，照样认得出是哪一段。"""
    had = {one["url"]: one for one in row["cited"]}
    fresh, lost = store.cite(conn, body)
    found = {one["url"]: one for one in fresh} | {url: one for url, one in had.items()}
    return [found[url] for url in store.links(body) if url in found], [url for url in lost if url not in had]


def by_hand(conn, company_id: int) -> set[str]:
    """手工改过的句子：每一份手工改的，和它改之前的那一份比，多出来的那几句。以后核事实时不再改回去。

    --check、--aim 存新的一份时 stats 整个抄过去，里面也有 edited.from：同一个 from 只认最早的那一份，
    后面那几份里程序自己改的句子不算手工改的。
    """
    found: set[str] = set()
    for row in conn.execute(
        """
        SELECT DISTINCT ON (was.id) now.body AS after, was.body AS before
        FROM company_pages now JOIN company_pages was ON was.id = (now.stats #>> '{edited,from}')::bigint
        WHERE now.company_id = %s ORDER BY was.id, now.id
        """, (company_id,)):
        was, now = (set(SENTENCE.findall(store.plain("".join(store.paragraphs(row[side])))))
                    for side in ("before", "after"))
        found |= now - was
    return found
