"""作者的「原话」在他贴的图里：那一句是谁说的。

方伟的星球帖常贴一张图：和群友的聊天、别人的帖子、书里的一页、一张表。公司判断和主要论点抄的原话，十句里有一两句出自
这些图。聊天截图里他自己说的，是他的话；别的多半是别人写的，他贴出来有时是赞同，有时正好相反。12-25 腾讯和阿里的页面
上都写着「作者决定清仓腾讯，全部转入阿里」，其实是图里另一个人说的，他贴出来说的是「应该还是亏钱的路子」。

照识图标好的结构认（``image_texts.units``），不调模型：聊天、帖子里一条一条写着谁说的；书页、文章、表格看不出是谁写的，
只写「图片里的字」，图上有他的号落款的（「方伟看十年」「方伟 Rey 的主题」）是他自己以前写的。
他在各处用的名字见来源配置的 poster_names、picture_names（``ocr.article_owners``）。

写判断、摘要的时候也用（``posted``）：贴来的文章里写着「我决定清仓」，模型就写成「作者决定」，所以每一段前面写上〔图里的文章〕。
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from researchlib import ocr_units
from researchlib.cited import SHORTEST, letters
from researchlib.ocr import article_image_texts, article_owners
from researchlib.wechat_dialogue import GUEST, HOST

UNNAMED = "图片里的字"
# 落款那一行最多几个字：「方伟 Rey 的主题」8 个。
SIGNATURE = 10
# 交给模型的正文里，贴来的文章每一段前面写上它（``speakers.marked``）。不到这么多字的是标题、界面上的字，不写。
PAGE = "图里的文章"
PARAGRAPH = 20


def _signed(block: dict, owners: Sequence[str]) -> bool:
    """有一行只写着他的号：是他自己文章、帖子的截图。

    只有字母的网名（「Rey」）不算：微信读书的书摘、读完的书上都印着它，字是书里的。
    """
    lines = [letters(line) for line in (block.get("text") or "").splitlines()]
    names = [name for name in map(letters, owners) if not name.isascii()]
    return any(len(line) <= SIGNATURE and line.startswith(name) for line in lines for name in names)


def spoken(units: dict, owners: Sequence[str]) -> list[tuple[str | None, str]]:
    """图里一段一段是谁说的：（名字, 字）。文章、表格这些没有人在说话的，名字是 None。同一个人接着说的几条连在一起。"""
    blocks = units.get("blocks") or []
    pages = [block for block in blocks if block.get("type") != "message"]
    writer = HOST if any(_signed(block, owners) for block in pages) else None
    found: list[tuple[str | None, str]] = []
    for block in blocks:
        talking = block.get("type") == "message"
        rows = "\n".join(" ".join(row) for row in block.get("rows") or [])
        parts = [(block["quote"], block["quote"].get("text"))] if block.get("quote") else []
        for said, text in (*parts, (block, f"{block.get('text') or ''}\n{rows}")):
            who = ocr_units.speaker_label(said, tuple(owners)) if talking else writer
            if found and found[-1][0] == who:
                found[-1] = (who, found[-1][1] + letters(text))
            else:
                found.append((who, letters(text)))
    return found


def _his(who: str, owners: Sequence[str]) -> bool:
    """他自己，或者多半是名单里还没有的另一个号：「方伟的备用号」「网友「方伟-上海」」（own_words 同一个认法）。"""
    return who == HOST or who.startswith(f"{GUEST}「") or any(own in who for own in owners)


def label(quote: str, pictures: Iterable[dict], owners: Sequence[str]) -> str:
    """页面上写在原话后面的那几个字。他自己在图里说的、图里找不到的是空串。同一句他说过、别人也说过的，算他的。"""
    wanted = letters(quote)
    if len(wanted) < SHORTEST:
        return ""
    who = {name for units in pictures for name, text in spoken(units, owners) if wanted in text}
    if not who or any(name and _his(name, owners) for name in who):
        return ""
    named = sorted(name for name in who if name and name != GUEST)
    if named:
        return f"图片里「{named[0]}」说的"
    return "图片里网友说的" if GUEST in who else UNNAMED


def pages(pictures: Iterable[dict], owners: Sequence[str]) -> list[tuple[str, str]]:
    """贴来的整段文章、书页，一段一个：（「图里的文章」, 字）。图上有他的号落款的是他自己写的，不算。"""
    found: list[tuple[str, str]] = []
    for units in pictures:
        blocks = [block for block in units.get("blocks") or [] if block.get("type") != "message"]
        if not any(_signed(block, owners) for block in blocks):
            lines = (line for block in blocks for line in (block.get("text") or "").splitlines())
            found += [(PAGE, line) for line in lines if len(letters(line)) >= PARAGRAPH]
    return found


def posted(conn, article_id: int) -> list[tuple[str, str]]:
    """这篇星球帖里贴来的整段文章（``pages``）。公众号、晚点的图多半是他们自己的旧文和图表，交回空的。"""
    if conn.execute(
        "SELECT 1 FROM articles a JOIN sources s ON s.id = a.source_id WHERE a.id = %s AND s.kind = 'zsxq'",
        (article_id,),
    ).fetchone() is None:
        return []
    pictures = [image.units for image in article_image_texts(conn, article_id) if image.units]
    return pages(pictures, article_owners(conn, article_id)) if pictures else []


def note(found: Sequence[tuple[str, str]], host: str) -> str:
    """有贴来的文章时，摘要和观点的提示里补的一句。"""
    if not found:
        return ""
    return (
        f"\n（段首写着〔{PAGE}〕的，是{host}贴的图里整段的字，多半是别人写的，里面的「我」不是{host}：判断里写「{PAGE}认为」，"
        f"看得出是谁写的写他的名字，不写「作者认为」「作者决定」。{host}自己在别处说了同不同意的，先写他说的，以他说的为准。"
        "引用原句时不带这个标记。）"
    )
