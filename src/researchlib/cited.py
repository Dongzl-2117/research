"""作者的「原话」其实是他在文章里引来的：注明引自哪里，不算成他说的。

Ben Thompson 常先整段引一段彭博、《华尔街日报》或者别人的文章，再说自己的看法。存下来给模型读的正文里看不出哪几段是
引的，它挑来当原话的英文句子，5,198 句里有 107 句（12-25 数过）是别人写的，公司页上全摆在他名下。

``body_md`` 里引用的段落以「>」开头，出处写在前一段：「From [Bloomberg](https://…):」。他也常引自己以前写的，前一段写着
「I wrote」，或者链接指回他自己的网站，或者同一句在他别的文章的正文里找得到，这些照旧是他的话。
"""

from __future__ import annotations

import re

UNNAMED = "文中引用"
SHORTEST = 6

_LINK_TO = re.compile(r"\]\([^()\s]*(?:\([^()\s]*\)[^()\s]*)*\)")
_NOT_LETTERS = re.compile(r"[\W_]+")
_LINK = re.compile(r"\[([^\]]+)\]\((https?://([^/)\s]+)[^)\s]*)")
_SENTENCE = re.compile(r"(?<=[.!?])[\"”’)]*\s+(?=[A-Z\[*“\"])")
_WROTE = re.compile(
    r"\bI(?:[’']ve|[’']d| have| had)?\s+(?:\w+\s+){0,2}(?:wrote|written|said|argued|noted|explained|made|laid|described"
    r"|put|observed|concluded|asked|predicted|posited|declared)\b|\bmy (?:own |previous |original |earlier )?"
    r"(?:Daily |Weekly )?(?:Update|Article|conclusions?|piece|post)\b", re.I
)
# 链接上的字是报纸、网站的名字：几个大写开头的词。「On his blog」「February 2021 Update」不是，写网址。
_WORD = r"[A-Z][\w’'.&-]*"
_NAME = re.compile(rf"(?:the\s+)?({_WORD}(?:\s+(?:of|the|and|&|{_WORD})){{0,4}})")


def letters(text: str) -> str:
    """只剩字母、汉字和数字，不分大小写。链接的地址去掉，显示的字留着。"""
    return _NOT_LETTERS.sub("", _LINK_TO.sub("]", str(text or ""))).lower()


def blocks(body_md: str) -> list[tuple[str, str]]:
    """正文里整段引用的，一处一对：（引用的字, 引用前面那一段）。"""
    found, block, before = [], [], ""
    for line in [*(body_md or "").split("\n"), ""]:
        if line.lstrip().startswith(">"):
            block.append(line)
            continue
        if block and line.strip():
            found.append(("\n".join(block), before))
            block = []
        if line.strip():
            before = line.strip()
    if block:
        found.append(("\n".join(block), before))
    return found


def credit(quote: str, body_md: str, source_id: str) -> str | None:
    """这句原话引自哪里：「文中引自 Bloomberg」，看不出的写「文中引用」。作者引自己的是空串；不在引用里的是 None。"""
    wanted = letters(quote)
    if len(wanted) < SHORTEST:
        return None
    before = next((before for text, before in blocks(body_md) if wanted in letters(text)), None)
    if before is None:
        return None
    last = _SENTENCE.split(before)[-1]
    link = (_LINK.findall(last) or _LINK.findall(before) or [None])[-1]
    own_site = link and source_id in link[2].lower()
    if link and not own_site:
        name, site = re.sub(r"[’']s$", "", link[0].strip("*_ ")), re.sub(r"^www\.", "", link[2].lower())
        named = _NAME.fullmatch(name)
        return f"文中引自 {named[1] if named and len(name) <= 40 else site}"
    if own_site or _WROTE.search(before):
        # 他登过的采访：引来的多半是受访的人说的。
        return UNNAMED if re.search(r"\binterview", before, re.I) else ""
    return UNNAMED


def written_before(conn, quote: str, source_id: str, article_id: int) -> bool:
    """同一句在同一位作者别的文章里，是他自己写在正文里的。"""
    wanted = letters(quote)
    rows = conn.execute(
        "SELECT body_md FROM articles WHERE source_id = %s AND id <> %s AND strpos(body_text, %s) > 0 LIMIT 8",
        (source_id, article_id, quote.strip()),
    ).fetchall()
    return any(
        wanted in letters("\n".join(line for line in row["body_md"].split("\n") if not line.lstrip().startswith(">")))
        for row in rows
    )


def label(conn, quote: str, article: dict) -> str:
    """页面上写在原话后面的那几个字；作者自己说的是空串。article 要有 id、source_id、body_md。"""
    shown = credit(quote, article["body_md"], article["source_id"])
    return "" if not shown or written_before(conn, quote, article["source_id"], article["id"]) else shown
