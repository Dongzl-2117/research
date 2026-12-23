"""一段原文里哪些字是来源作者自己说的。搜索页的每一条、AI 挑原文（ask_gather）都只摆作者的话。

- 星球帖评论区里别人写的、问答帖里读者问的那一节，整块不要。
- 「评论里的回复」和聊天截图，作者正和别人说话的，只留作者那几条。
- 访谈、转发的文章、群友之间的聊天里没有作者在说话，照原样。
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence

from researchlib import ocr_units
from researchlib.chunks import OCR_ORD_BASE, TRANSLATION_ORD_BASE
from researchlib.wechat_dialogue import GUEST, HOST
from researchlib.zsxq_comments import comment_guests, guest_comment_chunk, source_owners

# 问答帖里读者问的那一节，和帖子下面一问一答的那一节（chunks 切出来的章节名）。
ASKED = "提问"
REPLIES = "评论里的回复"
# 旧帖里「评论里的回复」这样写说话人，新的写「网友：」和作者的名字（ingest.parse.comments_section）。
_READER = (GUEST, "读者问")
_ANSWERED = ("作者答", "作者补充")


def own_words(conn, sources, blocks: Iterable) -> Callable[[object, str], str]:
    """一次查好这几块里别人叫什么，返回 keep(块, 字)：留下作者自己的几句，整块都是别人说的是空的。

    块要有 article_id、source_id、ord、lang、heading（retrieval.Passage 就是）；字是这一块的正文或者它的前后文。
    来源停用了的，一个字都不留。
    """
    by_id = {source.id: source for source in sources}
    known = [block for block in blocks if block.source_id in by_id]
    owners = {block.article_id: source_owners(by_id[block.source_id]) for block in known}
    posts = {
        block.article_id for block in known
        if by_id[block.source_id].kind == "zsxq" and block.ord < TRANSLATION_ORD_BASE
    }
    guests = comment_guests(conn, {article_id: owners[article_id] for article_id in posts})
    chats = _chats(conn, {b.article_id: owners[b.article_id] for b in known if b.ord >= OCR_ORD_BASE})

    def keep(block, text: str) -> str:
        if block.source_id not in by_id:
            return ""
        author = by_id[block.source_id].author
        if block.ord >= OCR_ORD_BASE:
            others = chats.get(block.article_id)
            return _turns(text, others, (author,)) if others else text
        if block.article_id not in posts:
            return text
        chunk = {"lang": block.lang, "heading": block.heading, "body": text}
        if block.heading == ASKED or guest_comment_chunk(chunk, guests.get(block.article_id, ())):
            return ""
        return _turns(text, _READER, (author, *_ANSWERED)) if block.heading == REPLIES else text

    return keep


def _chats(conn, owners: dict[int, tuple[str, ...]]) -> dict[int, set[str]]:
    """这几篇的聊天截图里，和作者说话的别人叫什么。作者没开口的截图不算。"""
    rows = conn.execute(
        "SELECT i.article_id, t.units FROM article_images i JOIN image_texts t ON t.content_hash = i.content_hash"
        " WHERE i.article_id = ANY(%s) AND t.units IS NOT NULL",
        (sorted(owners),),
    ).fetchall() if owners else []
    found: dict[int, set[str]] = {}
    for row in rows:
        names = ocr_units.speakers(row["units"], owners[row["article_id"]])
        if HOST in names and len(names) > 1:
            found.setdefault(row["article_id"], set()).update(names - {HOST})
    return found


def _turns(text: str, others: Iterable[str], own: Sequence[str]) -> str:
    """去掉别人说的：从「名字：」那一行起，到作者开口为止。"""
    theirs = tuple(f"{name}：" for name in others)
    mine = tuple(f"{name}：" for name in own)
    kept, dropping = [], False
    for line in text.split("\n"):
        if line.startswith(theirs):
            dropping = True
        elif line.startswith(mine):
            dropping = False
        if not dropping:
            kept.append(line)
    return "\n".join(kept)
