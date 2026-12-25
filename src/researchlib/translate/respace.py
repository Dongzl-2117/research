"""切好的译文段落，照 ``chunks.html_text`` 现在的写法改过来。

12-25 以前每去掉一个标签就留一个空格，链接、加粗的字两边都多出空格：「CUDA是 免费 的」；一处引用里的几段粘成一行。
正式库的译文 36,815 块里 26,611 块这样，读者在搜索页、AI 整理里看到的就是这样的字。新切的已经不会，这里改以前切好的。
"""

from __future__ import annotations

import logging

from researchlib.chunks import html_text
from researchlib.config import Settings
from researchlib.embeddings import column_type, fresh_embedding_sql
from researchlib.mechanism import chunk_hash_sql
from researchlib.translate.segments import top_level_blocks

logger = logging.getLogger(__name__)

# html_text 的写法改了就加一：网站启动后在后台全部改一遍。
VERSION = "2"
KEY = "translation_passage_text"
# 一次提交这么多篇，别的任务等锁不会等太久。
BATCH = 50

# 一篇里要改的几段：n 是新写法，c 是库里现在的。
_NEW = "unnest(%(ords)s::int[], %(headings)s::text[], %(bodies)s::text[]) AS n (ord, heading, body)"
_CHANGED = f"{_NEW} JOIN article_chunks c ON c.article_id = %(article)s AND c.ord = n.ord"


def respaced(conn, article_id: int) -> list[tuple[int, str, str]]:
    """这一篇哪几段和现在的写法不一样：(块号, 新的章节标题, 新的字)。只差空格和换行，从哪里切到哪里不动。"""
    row = conn.execute(
        "SELECT body_html FROM article_translations WHERE article_id = %s AND lang = 'zh'", (article_id,)
    ).fetchone()
    blocks = top_level_blocks(row["body_html"] or "") if row is not None else []
    paragraphs = [text for block in blocks if (text := html_text(block))]
    text = "\n".join(paragraphs)
    places = [at for at, letter in enumerate(text) if not letter.isspace()]
    letters = "".join(text[at] for at in places)
    titles = {_letters(paragraph): paragraph for paragraph in paragraphs}
    end, changed = 0, []
    for chunk in conn.execute(
        "SELECT ord, heading, body FROM article_chunks WHERE article_id = %s AND lang = 'zh' ORDER BY ord",
        (article_id,),
    ).fetchall():
        heading, body = titles.get(_letters(chunk["heading"]), chunk["heading"]), chunk["body"]
        wanted = _letters(body)
        # 段落按先后排，从上一段的末尾往后找。找不到的（译文换过、段落还没重切）不动。
        if wanted and (start := letters.find(wanted, end)) >= 0:
            end = start + len(wanted)
            body = text[places[start] : places[end - 1] + 1]
        if (heading, body) != (chunk["heading"], chunk["body"]):
            changed.append((chunk["ord"], heading, body))
    return changed


def respace(conn, article_id: int) -> int:
    """这一篇的译文段落照现在的写法改，返回改了几段。

    讲没讲生意的分、向量、读者标的「没用」都认段落的字（md5），跟着改成新的：不重算，不调模型。
    """
    # 同时有任务在重译这一篇的，等它写完再看。
    conn.execute("SELECT 1 FROM articles WHERE id = %s FOR UPDATE", (article_id,))
    if not (changed := respaced(conn, article_id)):
        return 0
    ords, headings, bodies = (list(column) for column in zip(*changed, strict=True))
    new = {"article": article_id, "ords": ords, "headings": headings, "bodies": bodies}
    if column_type(conn) is not None:
        conn.execute(
            "UPDATE chunk_embeddings e SET text_hash = md5(concat_ws(E'\\n', a.title, n.heading, n.body))"
            f" FROM {_CHANGED} JOIN articles a ON a.id = c.article_id"
            f" WHERE e.article_id = c.article_id AND e.ord = c.ord AND {fresh_embedding_sql()}", new)
    conn.execute(
        f"UPDATE chunk_mechanism m SET chunk_hash = {chunk_hash_sql('n')} FROM {_CHANGED}"
        f" WHERE m.article_id = c.article_id AND m.ord = c.ord AND m.chunk_hash = {chunk_hash_sql('c')}", new)
    conn.execute(
        "UPDATE answer_feedback f SET passage_hash = md5(concat_ws(E'\\n', c.lang, n.heading, n.body))"
        f" FROM {_CHANGED}"
        " WHERE f.article_id = c.article_id AND f.passage_hash = md5(concat_ws(E'\\n', c.lang, c.heading, c.body))",
        new)
    conn.execute(
        f"UPDATE article_chunks c SET heading = n.heading, body = n.body FROM {_NEW}"
        " WHERE c.article_id = %(article)s AND c.ord = n.ord", new)
    return len(changed)


def _letters(text: str) -> str:
    return "".join(text.split())


def respace_if_needed(settings: Settings) -> int:
    """网站启动后在后台跑（web/app.py），改过一遍就不再跑。中途被打断，下次启动从头再来。"""
    from researchlib.db import connect, ensure_search_session

    with connect(settings) as conn:
        # 段落改了要重新切词，用和别处一样的分词设置。
        ensure_search_session(conn)
        row = conn.execute("SELECT value FROM app_state WHERE key = %s", (KEY,)).fetchone()
        if row is not None and row["value"] == VERSION:
            return 0
        articles = [item["article_id"] for item in conn.execute(
            "SELECT DISTINCT article_id FROM article_chunks WHERE lang = 'zh' ORDER BY article_id").fetchall()]
        changed = 0
        for done, article_id in enumerate(articles, start=1):
            changed += respace(conn, article_id)
            if done % BATCH == 0:
                conn.commit()
        conn.execute(
            "INSERT INTO app_state (key, value, updated_at) VALUES (%s, %s, now())"
            " ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()", (KEY, VERSION))
        conn.commit()
    logger.info("译文段落去掉链接、加粗两边多出来的空格：看了 %s 篇，改了 %s 段", len(articles), changed)
    return changed
