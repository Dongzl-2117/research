"""一段原文里哪些字是来源作者自己说的。搜索页的每一条、AI 挑原文（ask_gather）都只摆作者的话。

- 星球帖评论区里别人写的、问答帖里读者问的那一节，整块不要。
- 「评论里的回复」和聊天截图，作者正和别人说话的，只留作者那几条。
- 访谈、转发的帖子、群友之间的聊天里没有作者在说话，照原样，另外认得出是谁在说（borrowed），排在作者自己的话后面。
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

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


class OwnWords:
    """一次查好这几块里别人叫什么，own(块, 字) 留下作者自己的几句，整块都是别人说的是空的。

    块要有 article_id、source_id、ord、lang、heading（retrieval.Passage 就是）；字是这一块的正文或者它的前后文。
    来源停用了的，一个字都不留。
    """

    def __init__(self, conn, sources, blocks: Iterable):
        self._sources = {source.id: source for source in sources}
        known = [block for block in blocks if block.source_id in self._sources]
        owners = {block.article_id: source_owners(self._sources[block.source_id]) for block in known}
        self._posts = {
            block.article_id for block in known
            if self._sources[block.source_id].kind == "zsxq" and block.ord < TRANSLATION_ORD_BASE
        }
        self._guests = comment_guests(conn, {article_id: owners[article_id] for article_id in self._posts})
        pictured = {block.article_id: owners[block.article_id] for block in known if block.ord >= OCR_ORD_BASE}
        self._chats, self._strangers = _speakers(conn, pictured)

    def __call__(self, block, text: str) -> str:
        if block.source_id not in self._sources:
            return ""
        author = self._sources[block.source_id].author
        if block.ord >= OCR_ORD_BASE:
            others = self._chats.get(block.article_id)
            return _turns(text, others, (author,)) if others else text
        if block.article_id not in self._posts:
            return text
        chunk = {"lang": block.lang, "heading": block.heading, "body": text}
        if block.heading == ASKED or guest_comment_chunk(chunk, self._guests.get(block.article_id, ())):
            return ""
        return _turns(text, _READER, (author, *_ANSWERED)) if block.heading == REPLIES else text

    def borrowed(self, block, text: str) -> set[str]:
        """截图里作者没开口，一多半是别人说的：是哪几个人（群友、转发的帖子、豆包的回答）。不是这样的是空的。"""
        names = self._strangers.get(block.article_id, set()) if block.ord >= OCR_ORD_BASE else set()
        speaking = {name for name in names if any(line.startswith(f"{name}：") for line in text.split("\n"))}
        author = self._sources[block.source_id].author if speaking else ""
        return speaking if speaking and 2 * len(_turns(text, speaking, (author,))) < len(text) else set()


def _speakers(conn, owners: dict[int, tuple[str, ...]]) -> tuple[dict[int, set[str]], dict[int, set[str]]]:
    """这几篇的截图里别人叫什么：（和作者说话的, 作者没开口的截图里的）。

    名字里带着作者名的（「方伟 Rey」）、写成「网友「方伟Rey」」的（ocr_units.speaker_label），多半是作者自己的另一个号，
    作者没开口的截图里碰到了不算别人。
    """
    rows = conn.execute(
        "SELECT i.article_id, t.units FROM article_images i JOIN image_texts t ON t.content_hash = i.content_hash"
        " WHERE i.article_id = ANY(%s) AND t.units IS NOT NULL",
        (sorted(owners),),
    ).fetchall() if owners else []
    chats: dict[int, set[str]] = {}
    strangers: dict[int, set[str]] = {}
    for row in rows:
        mine = owners[row["article_id"]]
        names = ocr_units.speakers(row["units"], mine)
        if HOST in names:
            if len(names) > 1:
                chats.setdefault(row["article_id"], set()).update(names - {HOST})
        else:
            strangers.setdefault(row["article_id"], set()).update(
                name for name in names
                if not name.startswith(f"{GUEST}「") and not any(own in name for own in (HOST, *mine))
            )
    return chats, strangers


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
