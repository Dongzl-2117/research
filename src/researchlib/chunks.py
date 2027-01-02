"""把正文切成段落块。检索片段、JSON 接口和 LLM 问答的引用都落在块上。

块按 Markdown 章节切，章节内按段落装箱，目标几百字一块。块带上所属章节标题，
这样单看一块也知道它在谈什么。
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from collections import defaultdict
from collections.abc import Mapping, Sequence

from researchlib.housekeeping import strip_housekeeping
from researchlib.present_text import plain_qa_headings
from researchlib.textutil import markdown_to_text, split_frontmatter, split_markdown_sections, strip_duplicate_title

TARGET_CHARS = 500
MAX_CHARS = 800
# 一篇最多切这么多块。译文块号从 10000 起，原文块号不能碰到它。
MAX_CHUNKS = 9000
OLD_MAX_CHUNKS = 400
_HEADING_LINE = re.compile(r"\A\s*#{1,6}\s+(\S.*?)\s*(?:\n|$)")
# 长段在句号后面、换行后面切开。换行留在前一句末尾：以前按换行切会把换行吃掉，接回去时一张长表
# 的几行粘成一行（「IP 拥有者11 | 哈利·波特」），英文的两行粘成一个词。
# 英文的句号后面空一格、接着大写字母的才算句末：「U.S. 」「3.5」「Mr. 」不算。
_SENTENCE_END = re.compile(
    r"(?<=[。！？；!?;\n])|(?:(?<=[a-z\d%)]\.\s)|(?<=\.[”\"’)]\s))(?<!\b[MD][rs]\.\s)(?<!\bMrs\.\s)(?=[A-Z“\"‘(])")
# 一句话就比一块长的，英文退到前面的空格再切，不从词中间切开。退这么远还没有空格的（网址、一长串数）照切。
_WORD = 40


def _fits(sentence: str) -> int:
    """太长的一句，头一块切到第几个字。"""
    around = sentence[MAX_CHARS - 1:MAX_CHARS + 1]
    if around.isascii() and around.isalnum():
        return sentence.rfind(" ", MAX_CHARS - _WORD, MAX_CHARS) + 1 or MAX_CHARS
    return MAX_CHARS


def _split_long(paragraph: str) -> list[str]:
    if len(paragraph) <= MAX_CHARS:
        return [paragraph]
    pieces: list[str] = []
    buf = ""
    for sentence in _SENTENCE_END.split(paragraph):
        if not sentence:
            continue
        while len(sentence) > MAX_CHARS:
            if buf:
                pieces.append(buf)
                buf = ""
            end = _fits(sentence)
            pieces.append(sentence[:end])
            sentence = sentence[end:]
        if len(buf) + len(sentence) > MAX_CHARS and buf:
            pieces.append(buf)
            buf = ""
        buf += sentence
    if buf.strip():
        pieces.append(buf)
    return [piece.strip() for piece in pieces if piece.strip()]


def _pack(paragraphs: list[str]) -> list[str]:
    chunks: list[str] = []
    buf: list[str] = []
    size = 0
    for paragraph in paragraphs:
        for piece in _split_long(paragraph):
            if buf and size + len(piece) > MAX_CHARS:
                chunks.append("\n".join(buf))
                buf, size = [], 0
            buf.append(piece)
            size += len(piece)
            if size >= TARGET_CHARS:
                chunks.append("\n".join(buf))
                buf, size = [], 0
    if buf:
        chunks.append("\n".join(buf))
    return chunks


def _pack_indexed(paragraphs: list[str]) -> list[tuple[int, str]]:
    """和 _pack 一样装箱，另外记每块从第几段开始。"""
    chunks: list[tuple[int, str]] = []
    buf: list[str] = []
    size = 0
    first: int | None = None
    for index, paragraph in enumerate(paragraphs):
        for piece in _split_long(paragraph):
            if buf and size + len(piece) > MAX_CHARS:
                chunks.append((first or 0, "\n".join(buf)))
                buf, size, first = [], 0, None
            if first is None:
                first = index
            buf.append(piece)
            size += len(piece)
            if size >= TARGET_CHARS:
                chunks.append((first, "\n".join(buf)))
                buf, size, first = [], 0, None
    if buf:
        chunks.append((first or 0, "\n".join(buf)))
    return chunks


def make_chunks(title: str, body_md: str) -> list[tuple[str, str]]:
    """返回 [(章节标题, 块正文)]，顺序即原文顺序。

    知识星球问答的「提问（网友 → 方伟Rey）」「回答（方伟Rey）」只留「提问」「回答」，章节名里不带网友的昵称。
    Stratechery 每日更新开头结尾的套话（housekeeping）不切进块里。
    """
    _frontmatter, body = split_frontmatter(body_md or "")
    body = strip_duplicate_title(strip_housekeeping(body), title or "")
    sections, _structured = split_markdown_sections(body)
    headings: list[str] = []
    bodies: list[str] = []
    for section in sections:
        heading = ""
        match = _HEADING_LINE.match(section)
        if match:
            heading = markdown_to_text(match.group(1)).strip()[:200]
            section = section[match.end() :]
        headings.append(heading)
        bodies.append(section)
    found: list[tuple[str, str]] = []
    for heading, section in zip(plain_qa_headings(headings), bodies, strict=True):
        text = markdown_to_text(section)
        paragraphs = [part.strip() for part in re.split(r"\n\s*\n|\n", text) if part.strip()]
        for chunk in _pack(paragraphs):
            found.append((heading, chunk))
            if len(found) >= MAX_CHUNKS:
                return found
    return found


def replace_chunks(conn, article_id: int, title: str, body_md: str) -> int:
    """原文的块。译文的块（lang = 'zh'）不动，译文重写时另行重切。切之前先去掉归档头和引流尾巴。"""
    from researchlib.boilerplate import clean_article
    from researchlib.filings import is_filing

    row = conn.execute("SELECT source_id, raw_meta FROM articles WHERE id = %s", (article_id,)).fetchone()
    filing = row is not None and is_filing(row["raw_meta"])
    if filing:
        # 财报：表格一行写成一句，每段开头写着第几页，字一个不改。
        from researchlib.filings.article import make_chunks as filing_chunks
        from researchlib.filings.article import parse

        parts = parse(body_md)
        # 财报以外照章挑出来的（年报、招股书），每段写上是哪一章。投资者问答一问一答，不分章。
        chapters = "paper" in row["raw_meta"] and any(part.kind == "h" and part.level == 2 for part in parts)
        chunks = [(chunk.heading, chunk.text) for chunk in filing_chunks(parts, chapters=chapters)]
    else:
        if row is not None:
            body_md = clean_article(conn, article_id, row["source_id"], body_md)
        chunks = make_chunks(title, body_md)
    swap_chunks(conn, article_id, chunks)
    if filing:
        # 财报区、公司页要的数写着在第几段，段落换了就跟着重认。
        from researchlib.filings.books import record

        cut = [{"heading": heading, "body": text} for heading, text in chunks]
        record(conn, article_id, title, row["raw_meta"], cut)
    return len(chunks)


def swap_chunks(conn, article_id: int, chunks: list[tuple[str, str]]) -> None:
    """这篇原文的块换成 chunks（小标题, 字），和指着它们的东西一起换，由调用方提交。"""
    ords = (0, TRANSLATION_ORD_BASE)
    cited = _cited(conn, article_id, ords)
    conn.execute("DELETE FROM article_chunks WHERE article_id = %s AND lang = ''", (article_id,))
    if chunks:
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO article_chunks (article_id, ord, heading, body) VALUES (%s, %s, %s, %s)",
                [(article_id, index, heading, text) for index, (heading, text) in enumerate(chunks)],
            )
    _cite_again(conn, article_id, cited, [(index, "", text) for index, (_heading, text) in enumerate(chunks)])
    carry_along(conn, article_id, ords)


def carry_along(conn, article_id: int, ords: tuple[int, int]) -> None:
    """这一段块号里的块换好了，提交之前调：字没变的块带着自己的分和向量走，变了的当场算向量，分留给夜里打。"""
    from researchlib.embeddings import sync_article
    from researchlib.mechanism import keep_scores

    keep_scores(conn, article_id, ords)
    sync_article(conn, article_id, ords)


def _cited(conn, article_id: int, ords: tuple[int, int]) -> list[dict]:
    """这一段块号里，哪几条公司判断的原句指着哪一块。重切之前记下。"""
    return conn.execute(
        "SELECT v.company_id, v.quote, c.anchor FROM company_views v"
        " LEFT JOIN article_chunks c ON c.article_id = v.article_id AND c.ord = v.chunk_ord"
        " WHERE v.article_id = %s AND v.chunk_ord >= %s AND v.chunk_ord < %s",
        (article_id, *ords),
    ).fetchall()


def _cite_again(conn, article_id: int, cited: list[dict], chunks: Sequence[tuple[int, str, str]]) -> None:
    """块号会被复用：按原句在新切的块里重新找，不能让旧号悄悄指向邻块。chunks 是（块号, 锚点, 字）。"""
    from researchlib.claims import source_quote

    for reference in cited:
        wanted = reference["quote"] or ""
        matches = [(ord_, anchor) for ord_, anchor, text in chunks if source_quote(text, wanted)]
        # 同一句仍在原图时优先原图；重叠句去重到前图后，只链到确实含原句的那一块。
        matches.sort(key=lambda item: item[1] != (reference["anchor"] or ""))
        conn.execute(
            "UPDATE company_views SET chunk_ord = %s WHERE article_id = %s AND company_id = %s",
            (matches[0][0] if matches else None, article_id, reference["company_id"]),
        )


# 译文的块和原文的块放在同一张表里，块号从这里起，和原文的块号（最多 MAX_CHUNKS）不会撞。
TRANSLATION_ORD_BASE = 10000
# 整库重切每切这么多篇提交一次。重切的块当场算向量，一篇要一两秒：一个事务包住几千篇，锁要拿几个小时，
# 中途向量服务停了也会整批退回。每篇自己的块和向量是一起换的，分批提交不会露出半篇。
COMMIT_EVERY = 50


def current_chunk_sql(chunk: str = 'c', article: str = 'a') -> str:
    """旧译文仍可阅读；检索只接受与当前原文hash相符的中文块。"""
    return (
        f"({chunk}.lang <> 'zh' OR EXISTS (SELECT 1 FROM article_translations current_tr"
        f" WHERE current_tr.article_id={article}.id AND current_tr.lang='zh'"
        f" AND current_tr.content_hash={article}.content_hash))"
    )


def chunk_url(article_id: int, first: int, anchor: str = "", last: int | None = None) -> str:
    """打开就滚到这一块（first 到 last 这几块）、标上底色的阅读页地址。"""
    upto = f"&to={last}" if last is not None and last != first else ""
    return f"/articles/{article_id}?chunk={first}{upto}" + (f"#{anchor}" if anchor else "")


# 找一段原话现在在哪：沿这段话隔开取这么多截，每截这么多字，数每一块里写着几截。
# 只比字和数字：图片重认、财报重转以后，同一张表的格子线、空格、标点常常不一样。
_SNIPS = 16
_SNIP = 16
_NOT_LETTERS = re.compile(r"[\W_]+")
# 资料前后最多各带几块（ask_gather.widen）。
_BESIDE = 2
# 财报的列名换了写法，表里每隔十几个字就断一截，数还是那几个：三位以上的数也比，年份不比。
_FIGURE = re.compile(r"(?<![\d,.])(?!(?:19|20)\d\d(?![\d,.]))\d[\d,.]+\d")


def _written(text: str) -> tuple[str, frozenset[str]]:
    """一段话里只剩字和数字的样子，和里面的那些数。"""
    return _NOT_LETTERS.sub("", text), frozenset(_FIGURE.findall(text))


def moved_links(conn, cited: Sequence[Mapping]) -> dict[int, str]:
    """问答里存着引用的原话（text）和当时的块号（ord）。文章后来重切过，那个块号上就可能是别的段落：
    财报换一版转换程序，当晚全部重切。返回 {第几条引用: 现在的地址}，没挪的、找不到的不在里面。

    said 是从这条里挑出来摆在页面上的几句，有它就落到写着这几句的那一块：资料前后各带着一两块，挑的不一定在中间这块。
    """
    marks = [
        (at, item["article_id"], item["ord"], hashlib.md5(item["text"].encode()).hexdigest())
        for at, item in enumerate(cited)
        if item.get("article_id") is not None and item.get("ord") is not None and item.get("text")
    ]
    if not marks:
        return {}
    changed = [row["at"] for row in conn.execute(
        """
        SELECT w.at FROM unnest(%s::int[], %s::bigint[], %s::int[], %s::text[]) AS w (at, article_id, ord, mark)
        LEFT JOIN article_chunks c ON c.article_id = w.article_id AND c.ord = w.ord
        WHERE md5(c.body) IS DISTINCT FROM w.mark
        """,
        [list(column) for column in zip(*marks, strict=True)],
    )]
    changed += [
        at for at, *_mark in marks
        if (said := cited[at].get("said")) and at not in changed
        and _NOT_LETTERS.sub("", said) not in _NOT_LETTERS.sub("", cited[at]["text"])]
    if not changed:
        return {}
    bodies: dict[tuple[int, str], dict[int, tuple[str, frozenset[str]]]] = defaultdict(dict)
    anchors = {}
    for row in conn.execute(
        "SELECT article_id, ord, lang, anchor, body FROM article_chunks WHERE article_id = ANY(%s)",
        (list({cited[at]["article_id"] for at in changed}),),
    ):
        bodies[row["article_id"], row["lang"]][row["ord"]] = _written(row["body"])
        anchors[row["article_id"], row["ord"]] = row["anchor"]
    moved = {}
    for at in changed:
        article_id, was, lang = cited[at]["article_id"], cited[at]["ord"], cited[at].get("lang") or ""
        here = bodies[article_id, lang]
        place = _holding(cited[at]["text"], was, here)
        if place and (said := cited[at].get("said")):
            near = {ord_: here[ord_] for ord_ in range(place[0] - _BESIDE, place[1] + _BESIDE + 1) if ord_ in here}
            place = _holding(said, place[0], near) or place
        if place and place != (was, was):
            moved[at] = chunk_url(article_id, place[0], anchors[article_id, place[0]], place[1])
    return moved


def _holding(
    said: str, was: int, bodies: Mapping[int, tuple[str, frozenset[str]]],
) -> tuple[int, int] | None:
    """写着这段话的是第几块到第几块。bodies 是每一块 _written 以后的样子。

    整段原样还在的就是它，几块一样的取离原来最近的。改过几个字、换了切法的，认写着最多截、最多个数的那一块；
    这段话切成了两半的，紧挨着的那一块写着剩下的（要四分之一以上），一起算上。连四分之一都没写着，算没找到。
    """
    text, figures = _written(said)
    same = [ord_ for ord_, (body, _figures) in bodies.items() if body == text]
    if same:
        nearest = min(same, key=lambda ord_: abs(ord_ - was))
        return nearest, nearest
    step = max(1, (len(text) - _SNIP) // (_SNIPS - 1))
    snips = {text[at : at + _SNIP] for at in range(0, max(1, len(text) - _SNIP + 1), step)}
    has = {
        ord_: {snip for snip in snips if snip in body} | figures & numbers for ord_, (body, numbers) in bodies.items()}
    most = len(snips) + len(figures)
    best = max(has, key=lambda ord_: (len(has[ord_]), -abs(ord_ - was)), default=None)
    if best is None or len(has[best]) * 4 < most:
        return None
    beside = [ord_ for ord_ in (best - 1, best + 1) if len(has.get(ord_, set()) - has[best]) * 4 >= most]
    return min([best, *beside]), max([best, *beside])


_HTML_HEADING = re.compile(r"^\s*<h[1-6]\b", re.I)
_LINE_END = re.compile(r"<br\s*/?>|</(?:p|li|div|blockquote|h[1-6]|tr)>", re.I)
# 夹在一句话里的标签（链接、加粗），去掉时不留空格：两边的字本来就挨着。以前每个标签都留一个，读者看到的是
# 「CUDA是 免费 的」「来自 彭博 ：」。别的（表格的格子、脚注号）留一个，不然两个数粘成一个。
_INLINE_TAG = re.compile(
    r"</?(?:a|abbr|b|cite|code|del|em|font|i|ins|mark|q|s|small|span|strong|u)\b[^>]*>", re.I)
_TAG = re.compile(r"<[^>]+>")
_SPACE = re.compile(r"[ \t\xa0]+")


def html_text(block: str) -> str:
    """译文的一块 HTML 里看得见的字，一段一行。改了写法，把 translate.respace.VERSION 加一。"""
    import html as html_lib

    text = html_lib.unescape(_TAG.sub(" ", _INLINE_TAG.sub("", _LINE_END.sub("\n", block))))
    return "\n".join(_SPACE.sub(" ", line).strip() for line in text.splitlines() if line.strip())


def make_chunks_from_html(body_html: str) -> list[tuple[str, str, str]]:
    """把译文 HTML 切成块：[(章节标题, 块正文, 对照页锚点)]。

    锚点按对照页的编号规则（非空顶层块依次编 p-1、p-2……），一块记它第一段的锚点。
    """
    from researchlib.translate.segments import top_level_blocks

    found: list[tuple[str, str, str]] = []
    heading = ""
    paragraphs: list[tuple[str, str]] = []  # (锚点, 文字)
    number = 0

    def flush() -> None:
        if not paragraphs:
            return
        texts = [text for _anchor, text in paragraphs]
        for first, chunk in _pack_indexed(texts):
            found.append((heading, chunk, paragraphs[first][0]))
        paragraphs.clear()

    for block in top_level_blocks(body_html or ""):
        # 编号规则和 translate.pair.stamp_paragraph_ids 一致：去掉标签后不为空的顶层块才编号。
        if not re.sub(r"\s+", " ", _TAG.sub("", block)).strip():
            continue
        number += 1
        anchor = f"p-{number}"
        text = html_text(block)
        if not text:
            continue
        if _HTML_HEADING.match(block):
            flush()
            heading = text[:200]
            continue
        paragraphs.append((anchor, text))
        if len(found) >= MAX_CHUNKS:
            break
    flush()
    return found[:MAX_CHUNKS]


def replace_translation_chunks(conn, article_id: int) -> int:
    """按这篇的中文译文重切译文块。没有译文就只删旧的。"""
    conn.execute("DELETE FROM article_chunks WHERE article_id = %s AND lang = 'zh'", (article_id,))
    row = conn.execute(
        "SELECT body_html FROM article_translations WHERE article_id = %s AND lang = 'zh'", (article_id,)
    ).fetchone()
    html_body = (row["body_html"] or "") if row is not None else ""
    chunks = make_chunks_from_html(html_body) if html_body.strip() else []
    if chunks:
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO article_chunks (article_id, ord, heading, body, lang, anchor)"
                " VALUES (%s, %s, %s, %s, 'zh', %s)",
                [
                    (article_id, TRANSLATION_ORD_BASE + index, heading, text, anchor)
                    for index, (heading, text, anchor) in enumerate(chunks)
                ],
            )
    carry_along(conn, article_id, (TRANSLATION_ORD_BASE, OCR_ORD_BASE))
    return len(chunks)


# 图片里的字（OCR）的块：lang = 'ocr'，块号从这里起，anchor 是文章页上那张图的 id。
OCR_ORD_BASE = 20000
OCR_HEADING = "图片里的字"
# 识别出的有效字（汉字、字母、数字）少于这个数的图不进检索：多半是装饰图、表情包或水印。
OCR_MIN_CHARS = 20
_MEANINGFUL = re.compile(r"[0-9A-Za-z一-鿿]")


def ocr_chunks(texts: list, *, host: str = "", owners: tuple[str, ...] = ()) -> list[tuple[str, str]]:
    """[(图片内容哈希, 识别出的字[, units])] → [(图片锚点, 块正文)]，同一张图只算一次。

    和 articles.ocr_text 同一套排版（``ocr_units``）：挨着的两张按首尾重合拼接，长群聊分几张截，
    后一张开头和上一张结尾重叠的那几条只进前一张的块。切块时每块开头那段话都带着说话人，
    一段话被切到下一块也补上说话人。没有结构的字（units 为空的旧识图）当成几段文字照原样切。
    阅读页不展示这些字。
    host 是这篇的作者：别的来源的截图里，绿气泡写成作者名，不写成方伟（问库和检索读的就是这里）。
    owners 是作者本人在各平台的名字（``ocr.article_owners``）：图里显示名是这些账号的也写成作者。
    """
    from researchlib.ocr_units import ImageText, paragraphs, stitch, structure_of
    from researchlib.render import image_anchor
    from researchlib.wechat_dialogue import relabel_host

    ordered: list[ImageText] = []
    seen: set[str] = set()
    for item in texts:
        if isinstance(item, ImageText):
            record = item
        else:
            record = ImageText(item[0], item[1] or "", item[2] if len(item) > 2 else None)
        if record.digest in seen:
            continue
        seen.add(record.digest)
        ordered.append(record)
    found: list[tuple[str, str]] = []
    quoted: set[str] = set()
    for record, blocks in zip(ordered, stitch([structure_of(record) for record in ordered]), strict=True):
        grouped = paragraphs(blocks or [], quoted, owners)
        plain = "\n".join(line for _label, texts in grouped for line in texts)
        if len(_MEANINGFUL.findall(plain)) < OCR_MIN_CHARS:
            continue
        for piece in _merge_short_tail(_pack_spoken(grouped)):
            found.append((image_anchor(record.digest), relabel_host(piece, host)))
            if len(found) >= MAX_CHUNKS:
                return found
    return found


def _merge_short_tail(packed: list[str]) -> list[str]:
    # 末块过短（半句）并回上一块，避免检索只命中「而这部分…」这种尾巴。
    if len(packed) >= 2 and len(packed[-1]) < 80:
        packed[-2] = packed[-2].rstrip() + "\n" + packed[-1]
        packed = packed[:-1]
    return packed


def _pack_spoken(grouped: list[tuple[str, list[str]]]) -> list[str]:
    """按段装箱，每块里每段话开头都写着说话人：一段话被切到下一块，下一块开头补上说话人。"""
    chunks: list[str] = []
    buf: list[str] = []
    size = 0
    for label, texts in grouped:
        head = f"{label}：" if label else ""
        started = False
        for text in texts:
            for piece in _split_long(text):
                if buf and size + len(head) + len(piece) > MAX_CHARS:
                    chunks.append("\n".join(buf))
                    buf, size, started = [], 0, False
                line = piece if started or not head else head + piece
                buf.append(line)
                size += len(line)
                started = True
                if size >= TARGET_CHARS:
                    chunks.append("\n".join(buf))
                    buf, size, started = [], 0, False
    if buf:
        chunks.append("\n".join(buf))
    return chunks


def _article_ocr_chunks(conn, article_id: int, host: str = "") -> list[tuple[str, str]]:
    """这篇挂着的图片按现在的规则整理、切好的块。host 是这篇的作者，绿气泡写成他的名。"""
    from researchlib.ocr import article_image_texts, article_owners

    images = article_image_texts(conn, article_id)
    owners = article_owners(conn, article_id) if any(image.units is not None for image in images) else ()
    return ocr_chunks(images, host=host, owners=owners)


def replace_ocr_chunks(conn, article_id: int) -> int:
    """按这篇挂着的图片和已经识别出的字重切图片文字块。重复的那一份不切。"""
    ords = (OCR_ORD_BASE, OCR_ORD_BASE + MAX_CHUNKS)
    cited = _cited(conn, article_id, ords)
    conn.execute("DELETE FROM article_chunks WHERE article_id = %s AND lang = 'ocr'", (article_id,))
    article = conn.execute(
        "SELECT a.duplicate_of, s.author FROM articles a JOIN sources s ON s.id = a.source_id WHERE a.id = %s",
        (article_id,),
    ).fetchone()
    chunks = (
        _article_ocr_chunks(conn, article_id, host=article["author"] or "")
        if article is not None and article["duplicate_of"] is None
        else []
    )
    if chunks:
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO article_chunks (article_id, ord, heading, body, lang, anchor)"
                " VALUES (%s, %s, %s, %s, 'ocr', %s)",
                [
                    (article_id, OCR_ORD_BASE + index, OCR_HEADING, text, anchor)
                    for index, (anchor, text) in enumerate(chunks)
                ],
            )
    _cite_again(conn, article_id, cited, [(OCR_ORD_BASE + index, *chunk) for index, chunk in enumerate(chunks)])
    carry_along(conn, article_id, ords)
    return len(chunks)


SETTLED_CHUNKING_KEY = "chunks:settled"


def _settled_chunking(conn) -> dict[str, str]:
    row = conn.execute("SELECT value FROM app_state WHERE key = %s", (SETTLED_CHUNKING_KEY,)).fetchone()
    if row is None:
        return {}
    try:
        value = json.loads(row["value"])
    except ValueError:
        return {}
    return {str(key): str(item) for key, item in value.items()} if isinstance(value, dict) else {}


def _save_settled_chunking(conn, settled: dict[str, str]) -> None:
    conn.execute(
        """
        INSERT INTO app_state (key, value, updated_at) VALUES (%s, %s, now())
        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()
        """,
        (SETTLED_CHUNKING_KEY, json.dumps(settled, sort_keys=True)),
    )


def backfill_missing_chunks(conn, *, rebuild: bool = False) -> int:
    """给还没有块的文章切块，给有译文但还没有译文块的文章补切译文块。rebuild=True 时全部重切。

    重复的那一份（duplicate_of 不为空）不切块，检索只用主版本。
    """
    where = "WHERE a.duplicate_of IS NULL"
    if not rebuild:
        # 以前每篇最多切 400 块，切满的长文后面没进检索：正好 400 块的重切一遍。
        where += (
            " AND (NOT EXISTS (SELECT 1 FROM article_chunks c WHERE c.article_id = a.id AND c.lang = '')"
            f" OR (SELECT count(*) FROM article_chunks c WHERE c.article_id = a.id AND c.lang = '') = {OLD_MAX_CHUNKS})"
        )
    rows = conn.execute(f"SELECT a.id, a.content_hash FROM articles a {where} ORDER BY a.id").fetchall()
    # 切不出块的（只有图的帖子）和切完还是正好 400 块的，以前每次启动、每条 research-* 命令都重切一遍。
    # 记下切过时的正文哈希，正文没变就不再切；rebuild 照切。
    settled = {} if rebuild else _settled_chunking(conn)
    ids = [row["id"] for row in rows if settled.get(str(row["id"])) != row["content_hash"]]
    hashes = {row["id"]: row["content_hash"] for row in rows}
    changed = False
    for done, article_id in enumerate(ids, 1):
        row = conn.execute("SELECT title, body_md FROM articles WHERE id = %s", (article_id,)).fetchone()
        made = replace_chunks(conn, article_id, row["title"], row["body_md"])
        if made in (0, OLD_MAX_CHUNKS):
            settled[str(article_id)] = hashes[article_id]
            changed = True
        if done % COMMIT_EVERY == 0:
            if changed:
                _save_settled_chunking(conn, settled)
            conn.commit()
    if changed:
        _save_settled_chunking(conn, settled)
    translated_where = "WHERE a.duplicate_of IS NULL AND t.body_html <> ''"
    if not rebuild:
        translated_where += (
            " AND NOT EXISTS (SELECT 1 FROM article_chunks c WHERE c.article_id = a.id AND c.lang = 'zh')"
        )
    translated = [
        row["id"]
        for row in conn.execute(
            f"""
            SELECT a.id FROM articles a JOIN article_translations t ON t.article_id = a.id
            {translated_where}
            ORDER BY a.id
            """
        ).fetchall()
    ]
    for done, article_id in enumerate(translated, 1):
        replace_translation_chunks(conn, article_id)
        if done % COMMIT_EVERY == 0:
            conn.commit()
    conn.commit()
    return len(ids)


def rebuild_ocr_chunks(conn, *, sources: list[str] | None = None, dry_run: bool = False) -> tuple[int, int]:
    """按现在的整理规则重切图片文字块。只读已经识别出的字，不重新识图、不调模型。返回（有识图结果的篇数，块变了的篇数）。

    图片文字块只在识图、导入时切。整理规则改了（去掉优惠券卡、群系统提示），或者说话人的名字换了写法，
    已经切好的块不会自己变，检索里还是旧的字，要跑这一步。sources 给了只重切这些来源。
    块没变的篇不动。articles.ocr_text 也不动，免得短帖的摘要、观点被排去重做。
    """
    clause = "AND a.source_id = ANY(%s)" if sources else ""
    params: tuple = (list(sources),) if sources else ()
    ids = [
        row["article_id"]
        for row in conn.execute(
            f"""
            SELECT DISTINCT i.article_id, a.source_id
            FROM article_images i
            JOIN image_texts t ON t.content_hash = i.content_hash
            JOIN articles a ON a.id = i.article_id
            WHERE a.duplicate_of IS NULL {clause}
            ORDER BY i.article_id
            """,
            params,
        ).fetchall()
    ]
    changed = 0
    for article_id in ids:
        current = [
            (row["anchor"], row["heading"], row["body"])
            for row in conn.execute(
                "SELECT anchor, heading, body FROM article_chunks WHERE article_id = %s AND lang = 'ocr' ORDER BY ord",
                (article_id,),
            ).fetchall()
        ]
        author = conn.execute(
            "SELECT s.author FROM articles a JOIN sources s ON s.id = a.source_id WHERE a.id = %s", (article_id,)
        ).fetchone()
        host = (author["author"] if author else "") or ""
        expected = [(anchor, OCR_HEADING, text) for anchor, text in _article_ocr_chunks(conn, article_id, host=host)]
        if expected == current:
            continue
        changed += 1
        if not dry_run:
            replace_ocr_chunks(conn, article_id)
            if changed % COMMIT_EVERY == 0:
                conn.commit()
    if not dry_run:
        conn.commit()
    return len(ids), changed


def main(argv: list[str] | None = None) -> int:
    import argparse

    from researchlib.config import Settings
    from researchlib.db import prepare
    from researchlib.embeddings import EmbeddingError, all_or_nothing

    parser = argparse.ArgumentParser(description="重切全部文章的段落块，连同图片文字块")
    parser.add_argument("--ocr", action="store_true", help="只重切图片文字块（整理规则或说话人的名字改了以后用）")
    parser.add_argument("--dry-run", action="store_true", help="只数图片文字块会变的篇数，不写库")
    parser.add_argument("--source", action="append", default=[], help="和 --ocr 一起用：只重切这个来源，可重复")
    args = parser.parse_args(argv)
    if args.source and not args.ocr:
        raise SystemExit("--source 只能和 --ocr 一起用")
    conn = prepare(Settings.from_env())
    try:
        # 重切的块当场算向量，和新块一起提交；算不出来就停下，不留下只能按字面找到的段落。
        with all_or_nothing():
            count = 0 if (args.ocr or args.dry_run) else backfill_missing_chunks(conn, rebuild=True)
            scanned, changed = rebuild_ocr_chunks(conn, sources=args.source or None, dry_run=args.dry_run)
    except EmbeddingError as exc:
        conn.rollback()
        print(
            f"向量服务算不出来，停在这里：{exc}\n已经提交的块和向量都换好了，没提交的还是旧的。开着向量服务再跑一遍。",
            file=sys.stderr,
        )
        return 1
    finally:
        conn.close()
    if count:
        print(f"已重切 {count} 篇文章的段落块")
    verb = "会变" if args.dry_run else "重切了"
    print(f"有识图结果的 {scanned} 篇里，图片文字块{verb} {changed} 篇")
    return 0



# app_state 里记着：每个来源的图片文字块是照哪几个名字认作者的，{来源: [author, *poster_names, *picture_names]}。
OCR_LABEL_KEY = "ocr_host_labels"


def relabel_ocr_chunks_if_needed(settings) -> int:
    """后台跑：来源作者在截图里的名字改了，那个来源的图片文字照新名单重排、重切一遍，不调模型。返回重切了几篇。

    名单没变的来源不动。向量当场算，段落的分夜里补。
    """
    from researchlib.db import connect, ensure_search_session
    from researchlib.ocr import rename_speakers

    conn = connect(settings)
    # 重切块要用和别处一样的分词设置。
    ensure_search_session(conn)
    try:
        names, known = {}, {}
        for row in conn.execute("SELECT id, author, poster_names, picture_names FROM sources ORDER BY id").fetchall():
            known[row["id"]] = [row["author"], *row["poster_names"]]
            names[row["id"]] = [*known[row["id"]], *row["picture_names"]]
        state = conn.execute("SELECT value FROM app_state WHERE key = %s", (OCR_LABEL_KEY,)).fetchone()
        done = json.loads(state["value"]) if state is not None else {}
        if not isinstance(done, dict):
            # 12-26 以前只记着「1」：那时没有 picture_names，块都照 author 和 poster_names 切过了。
            done = known
        changed = [source_id for source_id, now in names.items() if done.get(source_id) != now]
        if not changed:
            return 0
        # 先改 articles.ocr_text（几秒钟），再一篇篇切块：切块要算向量，慢得多。
        rename_speakers(conn, changed)
        conn.commit()
        count = rebuild_ocr_chunks(conn, sources=changed)[1]
        conn.execute(
            """
            INSERT INTO app_state (key, value, updated_at) VALUES (%s, %s, now())
            ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()
            """,
            (OCR_LABEL_KEY, json.dumps(names, ensure_ascii=False)),
        )
        conn.commit()
        return count
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
