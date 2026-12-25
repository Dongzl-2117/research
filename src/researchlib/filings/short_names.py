"""公司自己起的简称（FoA、SI、DCAI），全称交代在同一家文件的哪里。

年报开头写一次「Super Intelligence (“SI”)」，后面只写 SI。摘一句出来配中文，译的人没见过开头，12-25 特斯拉那一处写成了
「加快 SI、软件和车队业务利润增长」，读者不知道是什么。这里从摘的那几份里把全称找出来，译的时候一起给；没交代过的不给。
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Sequence

from researchlib.filings.glossary import as_filed

# 两头大写，中间最多四个字母：FoA、QCT、R&D。复数的 s 不算在里面：「TPUs」。
_SHORT = re.compile(r"(?<![\w&-])[A-Z][A-Za-z&]{0,4}[A-Z](?=s?(?![\w&-]))")

# 交代全称的两种写法，数据库里找（Postgres 的正则）。
_TOLD = r'''[^()\n]{{3,90}}\([“"]?{0}s?[”"]?\)|\m{0} \([A-Za-z][^()\n]{{3,90}}\)'''

# 接在「这几处摆在哪」后面，给译的人。
NOTE = """
原文里的这几个简称，公司在别处交代过全称：{}。读者不认得的（分部、业务、技术的名字），头一次出现写成它是做什么的，后面括号里
留着简称：「旗下应用分部（FoA）」「芯片业务（QCT）」；AI、GPU、OEM 这种人人都这么说的照写。"""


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


def told(conn, articles: Collection[int], words: Sequence[str]) -> dict[str, str]:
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


def note(conn, articles: Collection[int], texts: Iterable[str]) -> str:
    """给译的人看的那一句，没有交代过的简称是空的。查完就交回事务：接着要等模型。"""
    words = used(texts)
    if not words:
        return ""
    names = told(conn, articles, words)
    conn.commit()
    return NOTE.format("；".join(f"{word} 是 {full}" for word, full in names.items())) if names else ""
