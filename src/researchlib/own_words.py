"""一段原文里哪些字是来源作者自己说的。搜索页的每一条、AI 挑原文（ask_gather）都只摆作者的话。

- 星球帖评论区里别人写的、问答帖里读者问的那一节，整块不要。
- 「评论里的回复」和聊天截图，作者正和别人说话的，只留作者那几条。
- 公司的业绩电话会、管理层访谈、投资者问答，分析师、主持人、投资者问的那几句不要：摆出来成了公司自己说的。问的是什么，
  小标题里写着。
- 作者整段贴出来的 AI 研究报告（_reports），在全库里找时不要，只在这一篇里找的照列。12-23 搜「苹果 服务收入」，前两条
  是 Thompson 贴的 Deep Research 样例，挂在 Thompson 名下。
- 访谈、转发的帖子、群友之间的聊天里没有作者在说话，照原样，另外认得出是谁在说（borrowed），排在作者自己的话后面。
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence

from researchlib import ocr_units
from researchlib.chunks import OCR_ORD_BASE, TRANSLATION_ORD_BASE
from researchlib.filings import CALL, QUESTION, TALK, calls
from researchlib.wechat_dialogue import GUEST, HOST
from researchlib.zsxq_comments import comment_guests, guest_comment_chunk, picture_owners, source_owners

# 问答帖里读者问的那一节，和帖子下面一问一答的那一节（chunks 切出来的章节名）。
ASKED = "提问"
REPLIES = "评论里的回复"
# 旧帖里「评论里的回复」这样写说话人，新的写「网友：」和作者的名字（ingest.parse.comments_section）。
_READER = (GUEST, "读者问")
_ANSWERED = ("作者答", "作者补充")
# AI 研究报告每句后面注着网址：「创下新高（macrumors.com）」。作者自己写东西不这样注出处，偶尔提一句「（amazon.com）」。
_SOURCED = r"[(（]\s?[a-z0-9.-]+\.com\s?[)）]"
# 注着网址的几块，中间隔着不超过这么多块的算一份；一份至少有这么多块注着。
REPORT_GAP = 12
REPORT_LEAST = 5


class OwnWords:
    """一次查好这几块里别人叫什么，own(块, 字) 留下作者自己的几句，整块都是别人说的是空的。

    块要有 article_id、source_id、ord、lang、heading（retrieval.Passage 就是）；字是这一块的正文或者它的前后文。
    来源停用了的，一个字都不留。inside 是只在一篇里找：读者就在那一篇里，贴出来的 AI 报告、别人问的话照留。
    """

    def __init__(self, conn, sources, blocks: Iterable, *, inside: bool = False):
        self._sources = {source.id: source for source in sources}
        known = [block for block in blocks if block.source_id in self._sources]
        self._posts = {
            block.article_id for block in known
            if self._sources[block.source_id].kind == "zsxq" and block.ord < TRANSLATION_ORD_BASE
        }
        source_of = {block.article_id: self._sources[block.source_id] for block in known}
        self._guests = comment_guests(conn, {post: source_owners(source_of[post]) for post in self._posts})
        pictured = {block.article_id for block in known if block.ord >= OCR_ORD_BASE}
        self._chats, self._strangers = _speakers(conn, {post: picture_owners(source_of[post]) for post in pictured})
        self._reports = {} if inside else _reports(conn, ((block.article_id, block.ord) for block in known))
        self._papers = set() if inside else {
            block.article_id for block in known if self._sources[block.source_id].kind == "disclosure"}
        self._asked = _asked(conn, self._papers)

    def __call__(self, block, text: str) -> str:
        if block.source_id not in self._sources:
            return ""
        author = self._sources[block.source_id].author
        if block.ord >= OCR_ORD_BASE:
            others = self._chats.get(block.article_id)
            return _turns(text, others, (author,)) if others else text
        if self.reported(block):
            return ""
        if block.article_id in self._papers:
            asked = self._asked.get(block.article_id, ())
            return "\n".join(line for line in text.split("\n") if line not in asked and not line.startswith(QUESTION))
        if block.article_id not in self._posts:
            return text
        chunk = {"lang": block.lang, "heading": block.heading, "body": text}
        if block.heading == ASKED or guest_comment_chunk(chunk, self._guests.get(block.article_id, ())):
            return ""
        return _turns(text, _READER, (author, *_ANSWERED)) if block.heading == REPLIES else text

    def reported(self, block, step: int = 0) -> bool:
        """这一块（往后数 step 块）在作者贴出来的 AI 报告里。"""
        return _within(self._reports, block.article_id, block.ord + step)

    def borrowed(self, block, text: str) -> set[str]:
        """截图里作者没开口，一多半是别人说的：是哪几个人（群友、转发的帖子、豆包的回答）。不是这样的是空的。"""
        names = self._strangers.get(block.article_id, set()) if block.ord >= OCR_ORD_BASE else set()
        speaking = {name for name in names if any(line.startswith(f"{name}：") for line in text.split("\n"))}
        author = self._sources[block.source_id].author if speaking else ""
        return speaking if speaking and 2 * len(_turns(text, speaking, (author,))) < len(text) else set()


def without_reports(conn, rows: list[dict]) -> list[dict]:
    """全库里找到的块，去掉作者贴出来的 AI 报告。要赶在每篇按名额挑之前：报告先占了名额，作者自己的话就进不来了。"""
    reports = _reports(conn, ((row["article_id"], row["ord"]) for row in rows))
    return [row for row in rows if not _within(reports, row["article_id"], row["ord"])]


def _reports(conn, keys: Iterable[tuple[int, int]]) -> dict[int, list[tuple[int, int]]]:
    """这些（文章, 块号）所在的几篇里，贴出来的 AI 报告各从第几块到第几块（原文和译文各算各的）。"""
    article_ids = {article_id for article_id, ord_ in keys if ord_ < OCR_ORD_BASE}
    marked: dict[int, list[list[int]]] = defaultdict(list)
    # CASE：先看有没有「.com」，有的才套正则，快一倍。
    for row in conn.execute(
        "SELECT article_id, ord FROM article_chunks WHERE article_id = ANY(%s) AND ord < %s"
        " AND CASE WHEN strpos(body, '.com') > 0 THEN body ~* %s ELSE false END ORDER BY article_id, ord",
        (sorted(article_ids), OCR_ORD_BASE, _SOURCED),
    ).fetchall() if article_ids else ():
        parts = marked[row["article_id"]]
        if parts and row["ord"] - parts[-1][-1] <= REPORT_GAP:
            parts[-1].append(row["ord"])
        else:
            parts.append([row["ord"]])
    return {
        article_id: [(part[0], part[-1]) for part in parts if len(part) >= REPORT_LEAST]
        for article_id, parts in marked.items()
    }


def _asked(conn, article_ids: set[int]) -> dict[int, set[str]]:
    """这几篇里的逐字稿，来提问的人说了哪几行。"""
    spoken = {row["id"]: calls.speakers(row["body_md"]) for row in conn.execute(
        "SELECT id, body_md FROM articles WHERE id = ANY(%s) AND title ~ %s", (sorted(article_ids), f"{CALL}|{TALK}"),
    )} if article_ids else {}
    chunks: dict[int, list[dict]] = defaultdict(list)
    for row in conn.execute(
        "SELECT article_id, lang, heading, body FROM article_chunks WHERE article_id = ANY(%s) ORDER BY ord",
        (sorted(spoken),),
    ) if spoken else ():
        chunks[row["article_id"]].append(row)
    return {
        article_id: {line for row in rows for line in row["body"].split("\n")}.difference(
            *(said for _row, said in calls.by_company(rows, spoken[article_id], named=True)))
        for article_id, rows in chunks.items()
    }


def _within(reports: dict[int, list[tuple[int, int]]], article_id: int, ord_: int) -> bool:
    return any(first <= ord_ <= last for first, last in reports.get(article_id, ()))


def _speakers(conn, owners: dict[int, tuple[str, ...]]) -> tuple[dict[int, set[str]], dict[int, set[str]]]:
    """这几篇的截图里别人叫什么：（和作者说话的, 作者没开口的截图里的）。

    owners 是 zsxq_comments.picture_owners。名单里还没有、名字里带着作者名的（「方伟的备用号」），写成
    「网友「方伟-上海」」的（ocr_units.speaker_label），多半是作者自己的另一个号，作者没开口的截图里碰到了不算别人。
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
