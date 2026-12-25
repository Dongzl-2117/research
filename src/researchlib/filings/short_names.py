"""公司自己起的简称（FoA、SI、DCAI），全称交代在同一家文件的哪里。

年报开头写一次「Super Intelligence (“SI”)」，后面只写 SI。摘一句出来配中文，译的人没见过开头，12-25 特斯拉那一处写成了
「加快 SI、软件和车队业务利润增长」，读者不知道是什么。这里从摘的那几份里把全称找出来，译的时候一起给；没交代过的不给，
好几家都这么写的（GPU、OEM、GMV）是行话，读者见得多，也不给。
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Mapping, Sequence

from researchlib.filings.glossary import as_filed
from researchlib.sources import OFFICIAL_KINDS

# 两头大写，中间最多四个字母：FoA、QCT、R&D。复数的 s 不算在里面：「TPUs」。
_SHORT = re.compile(r"(?<![A-Za-z0-9&-])[A-Z][A-Za-z&]{0,4}[A-Z](?=s?(?![A-Za-z0-9&-]))")
# 交代全称的两种写法，数据库里找（Postgres 的正则）。
_TOLD = r'''[^()\n]{{3,90}}\([“"]?{0}s?[”"]?\)|\m{0} \([A-Za-z][^()\n]{{3,90}}\)'''
# 多过这么多家公司的文件里都写着，就是行话。12-25 数过：FoA、DCAI、AWM 只有一家，QCT 三家（合同的另一头也写），MAU、HPC
# 四五家，GPU 十七家。
FIRMS = 3

# 接在「这几处摆在哪」后面，给译的人。
NOTE = """
原文里的这几个简称是公司自己起的，全称在别处交代过：{}。读者不认得，头一次出现写成中文名，后面括号里留着简称：「旗下应用
分部（FoA）」「芯片业务（QCT）」；只换这一个词，不另加一句解释它。"""


def used(texts: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(word for text in texts for word in _SHORT.findall(text)))


def in_full(short: str, text: str) -> str:
    """text 末尾的几个词是不是这个简称的全称：从后往前，简称的每个字母依次找得到，头一个字母落在词的开头。不是就是空的。

    「our Data Center and AI」里 DCAI 是「Data Center and AI」。照 Schwartz 和 Hearst 2003 年的办法。
    """
    at = len(text)
    for place, letter in reversed([*enumerate(one for one in short.casefold() if one.isalnum())]):
        at -= 1
        while at >= 0 and (text[at].casefold() != letter or not place and at and text[at - 1].isalnum()):
            at -= 1
        if at < 0:
            return ""
    return text[at:].strip()


def _told(conn, articles: Collection[int], words: Sequence[str]) -> dict[str, str]:
    """{简称: 全称}，在这几份文件里找。「Family of Apps (FoA)」「QCT (Qualcomm CDMA Technologies)」两种写法都认。"""
    rows = conn.execute(
        """
        SELECT short.word, said.text
        FROM unnest(%(words)s::text[], %(patterns)s::text[]) AS short(word, pattern)
        CROSS JOIN LATERAL (
            SELECT substring(c.body FROM short.pattern) AS text
            FROM article_chunks c
            WHERE c.article_id = ANY(%(articles)s) AND c.lang = '' AND c.body ~ short.pattern
            ORDER BY c.article_id, c.ord
            LIMIT 5
        ) said
        """,
        {"words": list(words), "patterns": [_TOLD.format(word) for word in words], "articles": list(articles)},
    ).fetchall()
    found: dict[str, str] = {}
    for row in rows:
        front, _, inside = as_filed(row["text"]).partition("(")
        full = in_full(row["word"], inside.rstrip(")") if front.strip() == row["word"] else front.rstrip())
        if full:
            found.setdefault(row["word"], full)
    return found


def _common(conn, words: Collection[str]) -> set[str]:
    """里头哪几个是行话：多过 FIRMS 家公司的官方文件里都写着。"""
    rows = conn.execute(
        """
        SELECT found.word[1] AS word
        FROM article_chunks c
        JOIN articles a ON a.id = c.article_id
        JOIN sources s ON s.id = a.source_id AND s.kind = ANY(%(kinds)s)
        JOIN article_mentions m ON m.article_id = a.id AND m.depth <> 'passing'
        CROSS JOIN LATERAL regexp_matches(c.body, %(pattern)s, 'g') AS found(word)
        WHERE c.lang = ''
        GROUP BY 1 HAVING count(DISTINCT m.company_id) > %(most)s
        """,
        {"kinds": sorted(OFFICIAL_KINDS), "pattern": rf"\m({'|'.join(words)})s?\M", "most": FIRMS},
    ).fetchall()
    return {row["word"] for row in rows}


def own(conn, articles: Collection[int], texts: Iterable[str]) -> dict[str, str]:
    """这几句里公司自己起的简称：{简称: 全称}。articles 是摘自哪几份。查完就交回事务：接着要等模型。"""
    words = used(texts)
    if not words:
        return {}
    names = _told(conn, articles, words)
    known = _common(conn, names) if names else set()
    conn.commit()
    return {word: full for word, full in names.items() if word not in known}


def note(names: Mapping[str, str]) -> str:
    """给译的人看的那一句，没有要交代的是空的。"""
    return NOTE.format("；".join(f"{word} 是 {full}" for word, full in names.items())) if names else ""


def bare(names: Iterable[str], source: str, chinese: str) -> list[str]:
    """原文里有、译文照抄了、没写是什么的。「芯片业务（QCT）」写了。"""
    return [word for word in names if word in used([source]) and word in used([chinese]) and f"（{word}" not in chinese]
