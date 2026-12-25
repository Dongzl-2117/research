"""公司页上作者的原话旁边还要写什么：英文的配上译文里对应的那一句中文，不是他说的写明出自哪里。

判断和论点底下摆着作者的原话，是从文章里逐字抄的。Stratechery 的文章是英文，三千多条原话一个中文字都没有，苹果、Meta、
谷歌的「判断」一页点开几乎条条是英文。财报和 AI 整理里的英文原文，Zhilin 12-24 看过样子定的「中文在上，英文小字在下」，
这里照着摆。

不调模型：这些文章站内都译过，译文的回执（article_translations.provenance 的 segments）一段对一段存着原文和译文。先看
原话在哪一段，再在那一段里把英文的句子和中文的句子按先后、长短、共有的数字和专名对上（``_beads``），取原话所在的那一句。
原话常是半句，中文给的是整句。那一段没译出来、挑的那一句少了原话里的数的，存空的，页面上照旧只摆英文。

这一句是不是他在文章里引来的（``cited``），是不是在他贴的图里、图里是谁说的（``pictured``，中文的也认），一起认。

对好的存进 quote_chinese（迁移 054、056），打开页面只查表。网站启动时、处理完新文章、重算完论点以后各补一次
（``refresh``），只做还没对过的和译文后来又换过的。

    research-quote-chinese                    # 补还没认过的
    research-quote-chinese --show 21610       # 只印这一篇的每句原话配成什么，不存
"""

from __future__ import annotations

import argparse
import hashlib
import html as html_lib
import logging
import re
import time
from collections.abc import Iterable, Sequence
from itertools import pairwise

from researchlib import cited, ocr_units, pictured
from researchlib.chunks import OCR_ORD_BASE
from researchlib.config import Settings
from researchlib.db import connect, prepare
from researchlib.ocr import article_image_texts, article_owners

logger = logging.getLogger(__name__)

# 对句子的办法改了就加一，存着的全部重对一遍（几分钟，不花钱）。
VERSION = 3
# 原话去掉标点和空格以后少于这么多个字母的不找：「AI」这种在哪一段都有。
SHORTEST = 8
# 一次提交这么多篇，被上线打断了，重启以后接着做剩下的。
BATCH = 20

_HAN = re.compile(r"[一-鿿]")
_NOT_LETTERS = re.compile(r"[\W_]+")
_BLOCK_TAG = re.compile(r"</?(?:p|li|ul|ol|div|blockquote|br|h[1-6]|t[rdh])\b[^>]*>", re.I)
_FOOTNOTE = re.compile(r"<sup\b[^>]*>[^<]*(?:<a\b[^>]*>[^<]*</a>)?[^<]*</sup>", re.I)
_MARK = re.compile(r"[A-Za-z][A-Za-z0-9&.\-]+|\d+(?:\.\d+)?")
_NUMBER = re.compile(r"\d+(?:\.\d+)?")
# 脚注号有的没做成上标，粘在句号后面：「car+.2 Indeed」，译文是「电动车+。2 的确」。
_LOOSE_NOTE = re.compile(r"(?<=[^\d\s][.!?”\"’)])\d{1,2}(?=\s|$)")
# 句末：标点（后面可以跟引号、括号）加空白再开一句，中文的句末标点后面没有空白。不借译制切长段的 _sentence_spans：它认
# 「Ms.」「Co.」「St.」没查前面是不是整个词，「problems.」「cost.」后面都不切；改它，旧译文一段对一段的编号会跟着变。
_END = re.compile(
    r"[.?!。？！]+[\"'”’)\]）」』]*\s+(?=[\"'“‘(\[（「『]*[A-Z0-9一-鿿])"
    r"|[。？！]++[”’）」』]*+(?![，、；：,;:])"
)
_SHORT_FORM = re.compile(
    r"\b(?:[A-Z]|Mr|Mrs|Ms|Dr|Prof|Sr|Jr|Inc|Ltd|Co|Corp|vs|etc|Fig|Eq|St|No|U\.S|U\.K|e\.g|i\.e|a\.m|p\.m)\.$", re.I
)
# 一步里英文几句对中文几句，和这样对的代价。译者多半一句对一句，长句会拆开，短句会并起来；整句没有对上的很少。
_STEPS = ((1, 1, 0.0), (1, 2, 0.5), (2, 1, 0.5), (2, 2, 0.9), (1, 3, 1.1), (3, 1, 1.1), (1, 0, 3.0), (0, 1, 3.0))


def plain(html: str) -> str:
    """看得见的字：去标签和脚注号，压空白。"""
    text = re.sub(r"<[^>]+>", "", _BLOCK_TAG.sub(" ", _FOOTNOTE.sub("", html or "")))
    return " ".join(html_lib.unescape(text).split())


def _without_notes(english: str, chinese: str) -> tuple[str, str]:
    """粘在句号后面的脚注号两边都去掉。中文里只去英文那边认出来的号，「。25 年前」的 25 不动。"""
    notes = set(_LOOSE_NOTE.findall(english))
    if not notes:
        return english, chinese
    loose = re.compile(rf"(?<=[。！？”）])(?:{'|'.join(sorted(notes))})(?=\s*(?:$|[^\d\s年月日个家倍万亿%.,]))")
    return _LOOSE_NOTE.sub("", english), loose.sub("", chinese)


def _letters(text: str) -> str:
    """只留字母、数字和汉字，不分大小写：原话和文章里的引号、破折号、空格常不一样。"""
    return _NOT_LETTERS.sub("", text).casefold()


def sentences(text: str) -> list[str]:
    cuts = []
    for match in _END.finditer(text):
        at = match.start() + 1
        if not _SHORT_FORM.search(text[max(0, at - 9) : at]):
            cuts.append(match.end())
    return [part for start, end in pairwise([0, *cuts, len(text)]) if (part := text[start:end].strip())]


def _marks(text: str) -> set[str]:
    return {mark.casefold().rstrip(".") for mark in _MARK.findall(text)}


def _numbers(text: str) -> set[str]:
    return set(_NUMBER.findall(text))


def _beads(english: Sequence[str], chinese: Sequence[str]) -> list[tuple[range, range]]:
    """一段里英文第几句对中文第几句。长短按这一段的总比例折算，共有的数字、专名（Azure、62）拉近，只有一边有的推远。"""
    ratio = sum(map(len, chinese)) / max(1, sum(map(len, english)))
    left, right = [_marks(text) for text in english], [_marks(text) for text in chinese]
    best: dict[tuple[int, int], tuple[float, tuple[int, int]]] = {(0, 0): (0.0, (0, 0))}
    for i in range(len(english) + 1):
        for k in range(len(chinese) + 1):
            if (i, k) not in best:
                continue
            for take, give, price in _STEPS:
                to = (i + take, k + give)
                if to[0] > len(english) or to[1] > len(chinese):
                    continue
                cost = best[(i, k)][0] + price
                if take and give:
                    long = sum(map(len, english[i : to[0]])) * ratio
                    short = sum(map(len, chinese[k : to[1]]))
                    ours, theirs = set().union(*left[i : to[0]]), set().union(*right[k : to[1]])
                    cost += 1.6 * abs(long - short) / max(12.0, (long + short) / 2)
                    cost += 0.6 * len(theirs - ours) - 0.5 * min(3, len(theirs & ours))
                if to not in best or cost < best[to][0]:
                    best[to] = (cost, (i, k))
    at, beads = (len(english), len(chinese)), []
    while at != (0, 0):
        before = best[at][1]
        beads.append((range(before[0], at[0]), range(before[1], at[1])))
        at = before
    return beads[::-1]


def sentence_pairs(source: str, target: str) -> list[tuple[str, str]]:
    """译文回执里的一段，一句英文对一句中文：[(英文, 中文)]。没译出来的，和有一边对空了的，不要。"""
    english, chinese = _without_notes(plain(source), plain(target))
    if not _HAN.search(chinese):
        return []
    ours, theirs = sentences(english), sentences(chinese)
    return [
        (" ".join(ours[k] for k in left), "".join(theirs[k] for k in right))
        for left, right in _beads(ours, theirs) if left and right
    ]


def _within(chinese: Sequence[str], where: range, begin: float, end: float) -> list[int]:
    """英文一长句译成中文几句的，只要原话落在的那几句。begin、end 是原话在英文那句里从几成到几成。"""
    if len(where) <= 1:
        return list(where)
    total = sum(len(chinese[k]) for k in where)
    spans, seen = {}, 0
    for k in where:
        spans[k] = (seen / total, (seen + len(chinese[k])) / total)
        seen += len(chinese[k])

    def shared(k: int) -> float:
        return min(end, spans[k][1]) - max(begin, spans[k][0])

    first = max(where, key=lambda k: (shared(k), -k))
    return [k for k in where if k == first or shared(k) >= (spans[k][1] - spans[k][0]) / 2]


def chinese_of(quote: str, segments: Iterable[tuple[str, str]]) -> str:
    """原话在译文里的那一句。segments 是译文回执里一段一段的（原文, 译文）HTML。找不到的给空串。"""
    wanted = _letters(quote)
    if len(wanted) < SHORTEST:
        return ""
    for source, target in segments:
        english = plain(source)
        if wanted not in _letters(english):
            continue
        english, chinese = _without_notes(english, plain(target))
        if not _HAN.search(chinese) or wanted not in _letters(english):
            continue
        found = _matching(wanted, sentences(english), sentences(chinese))
        # 原话里的数，这一段的译文里有、挑的那一句里没有：挑错了句子。
        astray = _numbers(quote) & _numbers(chinese) - _numbers(found)
        if _HAN.search(found) and not astray:
            return found
    return ""


def _matching(wanted: str, english: list[str], chinese: list[str]) -> str:
    ends, length = [], 0
    for text in english:
        length += len(_letters(text))
        ends.append(length)
    start = "".join(map(_letters, english)).find(wanted)
    if start < 0:
        return ""
    stop, picked = start + len(wanted), []
    for ours, theirs in _beads(english, chinese):
        if not ours or not theirs:
            continue
        begin, end = ends[ours.start - 1] if ours.start else 0, ends[ours.stop - 1]
        if end <= start or begin >= stop:
            continue
        size = end - begin
        picked += _within(chinese, theirs, (max(start, begin) - begin) / size, (min(stop, end) - begin) / size)
    return "".join(chinese[k] for k in picked).strip()


def _key(quote: str) -> str:
    """只按字母和数字算：公司页上的原话按文章里的写法改过空格（``views.verify_stored_quotes``），照样认得出是同一句。"""
    return hashlib.md5(_letters(quote).encode(), usedforsecurity=False).hexdigest()


def _english(quote: object) -> bool:
    return isinstance(quote, str) and bool(quote.strip()) and not _HAN.search(quote)


def _quotes(conn) -> dict[int, set[str]]:
    """每篇文章在公司页上摆着的英文原话：判断的、同篇其他判断的、论点的。"""
    found: dict[int, set[str]] = {}
    for row in conn.execute(
        "SELECT article_id, quote, angles FROM company_views WHERE about AND btrim(judgment) <> ''"
    ).fetchall():
        angles = row["angles"] if isinstance(row["angles"], list) else []
        for quote in (row["quote"], *(angle.get("quote") for angle in angles if isinstance(angle, dict))):
            if _english(quote):
                found.setdefault(row["article_id"], set()).add(quote)
    return found


def _in_pictures(conn) -> dict[int, set[str]]:
    """每篇文章在公司页上摆着的、从图片里的字抄来的原话。"""
    found: dict[int, set[str]] = {}
    for row in conn.execute(
        """
        SELECT v.article_id, q.quote
        FROM company_views v JOIN articles a ON a.id = v.article_id
        CROSS JOIN LATERAL (
          SELECT v.quote, coalesce(v.chunk_ord, 0) >= %s AS pictured
          UNION ALL
          SELECT angle ->> 'quote', strpos(a.body_text, angle ->> 'quote') = 0
          FROM jsonb_array_elements(CASE WHEN jsonb_typeof(v.angles) = 'array' THEN v.angles ELSE '[]' END) angle
        ) q
        WHERE v.about AND btrim(v.judgment) <> '' AND q.pictured AND btrim(q.quote) <> ''
          AND EXISTS (SELECT 1 FROM article_images i JOIN image_texts t ON t.content_hash = i.content_hash
                      WHERE i.article_id = v.article_id)
        """,
        (OCR_ORD_BASE,),
    ).fetchall():
        found.setdefault(row["article_id"], set()).add(row["quote"])
    return found


def _waiting(conn) -> dict[int, list[str]]:
    """还没认过的，和认过以后译文又换过的。没有译文的英文原话不算，图片里的原话不用等译文。"""
    quotes = _quotes(conn)
    translated = {
        row["article_id"]: row["updated_at"]
        for row in conn.execute(
            "SELECT article_id, updated_at FROM article_translations"
            " WHERE lang = 'zh' AND article_id = ANY(%s) AND provenance ? 'segments'",
            (sorted(quotes),),
        ).fetchall()
    }
    done = {
        (row["article_id"], row["quote_md5"]): row["made_at"]
        for row in conn.execute(
            "SELECT article_id, quote_md5, made_at FROM quote_chinese WHERE version = %s", (VERSION,)
        ).fetchall()
    }
    waiting: dict[int, set[str]] = {}
    for article_id, texts in quotes.items():
        if article_id in translated:
            waiting[article_id] = {
                text for text in texts
                if (made := done.get((article_id, _key(text)))) is None or made < translated[article_id]
            }
    for article_id, texts in _in_pictures(conn).items():
        waiting.setdefault(article_id, set()).update(text for text in texts if (article_id, _key(text)) not in done)
    return {article_id: sorted(texts) for article_id, texts in waiting.items() if texts}


def paragraphs(conn, article_id: int) -> list[tuple[str, str]]:
    """译文回执里一段一段的（原文, 译文）HTML。"""
    row = conn.execute(
        "SELECT provenance -> 'segments' AS segments FROM article_translations WHERE article_id = %s AND lang = 'zh'",
        (article_id,),
    ).fetchone()
    segments = row["segments"] if row and isinstance(row["segments"], list) else []
    return [(str(one.get("source") or ""), str(one.get("target") or "")) for one in segments]


def reading(conn, article_id: int) -> dict:
    """认这篇的原话要看的：译文回执、正文、图片里认出来的结构、作者的几个名字。"""
    row = conn.execute("SELECT id, source_id, body_md, body_text FROM articles WHERE id = %s", (article_id,)).fetchone()
    return {**row, "letters": _letters(row["body_text"]),
            "segments": paragraphs(conn, article_id), "owners": article_owners(conn, article_id),
            "pictures": [ocr_units.structure_of(image) for image in article_image_texts(conn, article_id)]}


def in_picture(quote: str, article: dict) -> str:
    """这句原话在他贴的图里、是别人说的：写明是谁。正文里有的不看图：他常把写过的话再截一张图。"""
    if not article["pictures"] or _letters(quote) in article["letters"]:
        return ""
    return pictured.label(quote, article["pictures"], article["owners"])


def _found(conn, quote: str, article: dict) -> tuple[str, str]:
    """这句原话：（译文里的那一句, 出自哪里）。"""
    if not _english(quote):
        return "", in_picture(quote, article)
    return chinese_of(quote, article["segments"]), cited.label(conn, quote, article) or in_picture(quote, article)


def refresh(conn, *, pause: float = 0.0) -> tuple[int, int]:
    """把还没认过的补上，交回（认了几句, 其中配上中文的几句）。pause：每篇之间歇几秒，在后台跑时不挡搜索。"""
    waiting = _waiting(conn)
    conn.commit()
    tried = matched = 0
    for number, (article_id, texts) in enumerate(waiting.items(), 1):
        article = reading(conn, article_id)
        for text in texts:
            chinese, shown = _found(conn, text, article)
            conn.execute(
                "INSERT INTO quote_chinese (article_id, quote_md5, chinese, cited, version) VALUES (%s, %s, %s, %s, %s)"
                " ON CONFLICT (article_id, quote_md5) DO UPDATE SET chinese = EXCLUDED.chinese, cited = EXCLUDED.cited,"
                " version = EXCLUDED.version, made_at = now()",
                (article_id, _key(text), chinese, shown, VERSION),
            )
            tried += 1
            matched += bool(chinese)
        if number % BATCH == 0:
            conn.commit()
        if pause:
            time.sleep(pause)
    conn.commit()
    return tried, matched


def refresh_in_background(settings: Settings) -> None:
    """网站启动时跑一次（web/app.py）。头一次三千多句，几分钟；平时没有要补的。"""
    with connect(settings) as conn:
        tried, matched = refresh(conn, pause=0.02)
    if tried:
        logger.info("公司页上的原话：认了 %s 句，配上中文 %s 句", tried, matched)


def _stored(conn, article_ids: Iterable[int]) -> dict[tuple[int, str], dict]:
    rows = conn.execute(
        "SELECT article_id, quote_md5, chinese AS quote_zh, cited AS quote_from FROM quote_chinese"
        " WHERE article_id = ANY(%s) AND (chinese <> '' OR cited <> '')",
        (sorted(set(article_ids)),),
    ).fetchall()
    return {(row.pop("article_id"), row.pop("quote_md5")): row for row in rows}


def pair(conn, views: Sequence[dict]) -> None:
    """给页面和接口上的判断（和同篇其他判断）的原话填上中文 quote_zh、出自哪里 quote_from。没有的不带这一项。"""
    stored = _stored(conn, [view["article_id"] for view in views])
    for view in views:
        for one in (view, *(view.get("angles") or [])):
            found = stored.get((view["article_id"], _key(str(one.get("quote") or "")))) or {}
            for name in ("quote_zh", "quote_from"):
                one.pop(name, None)
                if found.get(name):
                    one[name] = found[name]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="给公司页上作者的英文原话配上译文里的那一句中文（不调模型）")
    parser.add_argument("--show", type=int, metavar="文章编号", help="只印这一篇的每句原话配成什么，不存")
    args = parser.parse_args(argv)
    conn = prepare(Settings.from_env())
    try:
        if args.show:
            article = reading(conn, args.show)
            for quote in sorted(_quotes(conn).get(args.show, set()) | _in_pictures(conn).get(args.show, set())):
                chinese, shown = _found(conn, quote, article)
                print(f"{quote}\n  {chinese or ('（没配上中文，页面上只摆英文）' if _english(quote) else '')}  {shown}")
            return 0
        tried, matched = refresh(conn)
        print(f"认了 {tried} 句，配上中文 {matched} 句" if tried else "没有要补的")
        return 0
    finally:
        conn.close()
