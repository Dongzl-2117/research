"""文章里整段引来的几处：引的是谁，前面怎么引出来的。搜索页、AI 整理、接口照着写。

Stratechery 的正文有两成多是整段引来的（12-25 数过 12,081 处）：彭博、《华尔街日报》的报道，公司高管在电话会上说的，
Thompson 自己以前写的。检索用的段落里看不出哪几行是引的，搜「英伟达 CUDA 护城河」，黄仁勋的话写成 Ben Thompson 说的。

照译文回执认：那里一段对一段存着原文和译文，哪几段在 ``<blockquote>`` 里看原文快照（``_paragraphs``）。引自谁照
``cited`` 认，他引自己以前写的不算（``_his``）；前面那一句（「CFO 在财报电话会上说：」）一起记下，读者靠它知道是谁说的。

认好的存进 quote_blocks（迁移 057），一篇一行，打开页面只查表。网站启动时、译完新文章、每晚各补一次（``refresh``），只做
没认过的和译文后来又换过的。不调模型，不花钱。

    research-quote-blocks                 # 补还没认过的
    research-quote-blocks --show 21349    # 只印这一篇引了谁、前面怎么说的，不存
"""

from __future__ import annotations

import argparse
import html as html_lib
import logging
import re
import time
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import groupby

from psycopg.types.json import Jsonb

from researchlib import cited
from researchlib.cited import TELLING, letters
from researchlib.config import Settings
from researchlib.db import connect, prepare
from researchlib.quote_chinese import plain, sentences
from researchlib.translate.segments import top_level_blocks

logger = logging.getLogger(__name__)

# 认法改了就加一，存着的全部重认一遍。
VERSION = 1
# 认是不是他自己写过的，一句话去掉标点、空格和数字以后只比末尾这么多个字母：他引自己以前写的，常把「Still, …」
# 这种开头去掉。少于 cited.TELLING 个字母的不比。
LAST = 40
# 接口里、交给 AI 的资料里，哪一行是引来的，照行首这么多个字认（marks）。
STARTS = 40
# 一次读这么多篇正文、提交这么多篇。被上线打断了，重启以后接着做剩下的。
BATCH = 100

_LINK = re.compile(r"<a\b[^>]*?\bhref=\"([^\"]*)\"[^>]*>(.*?)</a>", re.S | re.I)
_TAG = re.compile(r"<[^>]+>")
_BLOCK = re.compile(r"\s*<blockquote\b", re.I)
_COLON = re.compile(r"[:：]\W*$")
# 粘在句号后面的脚注号。
_FOOTNOTE = re.compile(r"(?<=[.!?”\"])\d{1,2}(?=\s|$)")
_DIGITS = re.compile(r"\d+")
_SENTENCE = re.compile(r"[。！？!?；\n]|\.\s")
_HAN = re.compile(r"[一-鿿]")


@dataclass(frozen=True)
class Block:
    """整段引来的一处。said 是引的字，原文、译文都在里面，只剩字母和汉字。"""

    label: str  # 「文中引自 Bloomberg」，看不出是谁的写「文中引用」
    lead: str  # 前面那一句：「CFO 在财报电话会上说：」。没有的是空串
    lead_en: str
    said: str


@dataclass(frozen=True)
class Credit:
    """摆出来的一段里引来的话。lines 是第几行是引的；label、lead 空着的是没有。"""

    label: str = ""
    whole: bool = False  # 先摆出来的全是引的
    lines: frozenset[int] = frozenset()
    lead: str = ""  # 前面那一句，先摆的几句里没有、又从引的话摆起的才给


# 没有引别人的。
OWN = Credit()


def _markdown(html: str) -> str:
    """只留链接和字：cited 照 [字](地址) 认出处。"""
    text = _LINK.sub(lambda link: f"[{_TAG.sub('', link[2])}]({link[1]})", html)
    return html_lib.unescape(_TAG.sub("", text)).strip()


def blocks(
    paragraphs: Iterable[tuple[str, str, bool]], source_id: str, wrote: Callable[[str], bool] = lambda _text: False
) -> list[Block]:
    """一篇里别人说的几处。paragraphs 见 _paragraphs，wrote 看一处英文是不是他自己在别的文章里写过的。"""
    found: list[Block] = []
    quoted: list[tuple[str, str]] = []
    before = ("", "")
    for source, target, inside in [*paragraphs, ("", "", False)]:
        if inside:
            quoted.append((source, target))
            continue
        if quoted:
            if block := _block(quoted, before, source_id, wrote):
                found.append(block)
            quoted = []
        before = (source, target)
    return found


def _block(quoted, before: tuple[str, str], source_id: str, wrote) -> Block | None:
    label = cited.source_of(_markdown(before[0]), source_id)
    english = "\n".join(plain(source) for source, _target in quoted)
    if not label or wrote(english):
        return None
    said = [letters(plain(text)) for side in zip(*quoted, strict=True) for text in side]
    return Block(label, _lead(plain(before[1])), _lead(plain(before[0])), " ".join(filter(None, said)))


def _lead(paragraph: str) -> str:
    """引用前面那一段的最后一句，停在冒号上的才是引出它的话。"""
    last = (sentences(paragraph) or [""])[-1]
    return last if _COLON.search(last) else ""


# —— 存 ——


def _paragraphs(conn, article_id: int) -> list[tuple[str, str, bool]]:
    """译文回执里一段对一段的（原文, 译文, 是不是整段引来的）。

    回执存的是拆开的叶子段，外面那层 ``<blockquote>`` 不在里面，照 path 的第一格回原文快照里看。
    """
    row = conn.execute(
        "SELECT provenance -> 'segments' AS leaves, provenance ->> 'source_snapshot' AS page"
        " FROM article_translations WHERE article_id = %s AND lang = 'zh'", (article_id,),
    ).fetchone()
    quoted = {at for at, block in enumerate(top_level_blocks(row["page"] or "")) if _BLOCK.match(block)}
    found = []
    for top, leaves in groupby(row["leaves"] or [], key=lambda leaf: (leaf.get("path") or [None])[0]):
        source, target = zip(*((leaf["source"], leaf["target"]) for leaf in leaves), strict=True)
        found.append(("\n".join(source), "\n".join(target), top in quoted))
    return found


def _written(conn, source_id: str, pause: float) -> dict[int, tuple[datetime, int]]:
    """这位作者自己写在正文里的句子，采访不算：{句子的散列: 最早写在哪一篇（什么时候登的, 编号）}。"""
    own: dict[int, tuple[datetime, int]] = {}
    ids = [row["id"] for row in conn.execute(
        f"SELECT a.id FROM articles a WHERE a.source_id = %s AND a.published_at IS NOT NULL AND {cited.NOT_INTERVIEW}",
        (source_id,)).fetchall()]
    for at in range(0, len(ids), BATCH):
        for row in conn.execute(
            "SELECT id, published_at, body_md FROM articles WHERE id = ANY(%s)", (ids[at : at + BATCH],)
        ).fetchall():
            here = (row["published_at"], row["id"])
            for key in _keys(cited.own_words(row["body_md"] or "")):
                own[key] = min(own.get(key, here), here)
            time.sleep(pause)
    return own


def _keys(english: str) -> list[int]:
    said = (_DIGITS.sub("", letters(one)) for one in sentences(_FOOTNOTE.sub("", cited.INLINE.sub("", english))))
    return [hash(one[-LAST:]) for one in said if len(one) >= TELLING]


def _his(english: str, article: Mapping, own: Mapping[int, tuple[datetime, int]]) -> bool:
    """这一处里三分之一以上的句子，他在别的文章里自己写过，登得不比这一篇晚：是他引自己以前写的。

    登得晚的不算：后来那篇里引用的格式丢了，别人的话看着像他写的（12-25 数过 17 处，都是）。
    """
    keys = _keys(english)
    if not keys or article["published_at"] is None:
        return False
    until = article["published_at"] + timedelta(days=1)
    found = sum(1 for key in keys if (home := own.get(key)) and home[1] != article["article_id"] and home[0] < until)
    return 3 * found > len(keys)


def refresh(conn, *, pause: float = 0.0) -> tuple[int, int]:
    """没认过的文章认一遍，交回（几篇, 里面别人说的几处）。pause：每篇之间歇几秒，在后台跑时不挡搜索。"""
    waiting = conn.execute(
        "SELECT t.article_id, a.source_id, a.published_at"
        " FROM article_translations t JOIN articles a ON a.id = t.article_id"
        " LEFT JOIN quote_blocks q ON q.article_id = t.article_id AND q.version = %s AND q.made_at >= t.updated_at"
        " WHERE t.lang = 'zh' AND t.provenance ? 'segments' AND q.article_id IS NULL ORDER BY t.article_id",
        (VERSION,),
    ).fetchall()
    conn.commit()
    own: dict[str, Mapping] = {}
    total = 0
    for number, row in enumerate(waiting, 1):
        found = _of(conn, row, own, pause)
        conn.execute(
            "INSERT INTO quote_blocks (article_id, blocks, version) VALUES (%s, %s, %s) ON CONFLICT (article_id)"
            " DO UPDATE SET blocks = EXCLUDED.blocks, version = EXCLUDED.version, made_at = now()",
            (row["article_id"], Jsonb([[one.label, one.lead, one.lead_en, one.said] for one in found]), VERSION),
        )
        total += len(found)
        if number % BATCH == 0:
            conn.commit()
        time.sleep(pause)
    conn.commit()
    return len(waiting), total


def _of(conn, article: Mapping, own: dict[str, Mapping], pause: float = 0.0) -> list[Block]:
    """article 要有 article_id、source_id、published_at。own 是各位作者自己写过的句子，用到谁的时候才数。"""
    source_id = article["source_id"]
    if source_id not in own:
        own[source_id] = _written(conn, source_id, pause)
    return blocks(_paragraphs(conn, article["article_id"]), source_id, lambda text: _his(text, article, own[source_id]))


def refresh_in_background(settings: Settings) -> None:
    """网站启动时跑一次（web/app.py）。头一次两千多篇，几分钟；平时没有要补的。"""
    with connect(settings) as conn:
        tried, found = refresh(conn, pause=0.02)
    if tried:
        logger.info("文章里整段引来的话：看了 %s 篇，%s 处是别人说的", tried, found)


# —— 用 ——


def _stored(conn, article_ids: Iterable[int]) -> dict[int, list[Block]]:
    rows = conn.execute(
        "SELECT article_id, blocks FROM quote_blocks WHERE article_id = ANY(%s) AND blocks <> '[]'",
        (sorted({article_id for article_id in article_ids if article_id}),),
    ).fetchall()
    return {row["article_id"]: [Block(*one) for one in row["blocks"]] for row in rows}


def credits(conn, shown: Sequence[tuple[int, Sequence]]) -> list[Credit]:
    """几段原文里哪几行是引来的、引谁的，一段一个。shown 一段是（文章编号, readable.Shown 的 lines）。"""
    stored = _stored(conn, (article_id for article_id, _lines in shown))
    return [_credit(lines, stored.get(article_id, ())) for article_id, lines in shown]


def marks(conn, texts: Sequence[tuple[int, str]]) -> list[list[dict]]:
    """几段原文里哪几行是引来的，一段一个，没有的是空的：[{"from": "文中引自 Bloomberg", "starts": 那一行的开头}]。

    给接口和交给 AI 的资料用，texts 一段是（文章编号, 这一段的字）。只记行首：后来补上前后文、换了断行，还认得出。
    """
    stored = _stored(conn, (article_id for article_id, _text in texts))
    return [
        [
            {"from": blocks[home].label, "starts": line.strip()[:STARTS]}
            for line in text.split("\n") if (home := _home(line, blocks)) is not None
        ] if (blocks := stored.get(article_id)) else []
        for article_id, text in texts
    ]


def noted(line: str, quoted: Iterable[Mapping[str, str]]) -> str:
    """这一行是引来的，行首写上引自哪里（「〔文中引自 Bloomberg〕」），不是的是空串。quoted 是 marks 交回来的。"""
    said = letters(line) if quoted else ""
    label = next((one["from"] for one in quoted if said.startswith(letters(one["starts"]))), "")
    return f"〔{label}〕" if label else ""


def _credit(lines: Sequence, stored: Sequence[Block]) -> Credit:
    if not stored:
        return OWN
    texts = ["".join(text for text, _look in line) for line in lines]
    seen = ["".join(text for text, look in line if look != "rest") for line in lines]
    homes = {at: home for at, text in enumerate(texts) if (home := _home(text, stored)) is not None}
    said = [homes.get(at) for at, text in enumerate(seen) if letters(text)]
    labels = [stored[home].label for home in said if home is not None]
    if not labels:
        return Credit(lines=frozenset(homes))
    lead = ""
    if said[0] is not None:
        first = stored[said[0]]
        lead = first.lead if _HAN.search("".join(texts)) else first.lead_en
        if letters(lead) in letters("".join(seen)):
            lead = ""
    named = next((label for label in labels if label != cited.UNNAMED), cited.UNNAMED)
    return Credit(named, None not in said, frozenset(homes), lead)


def _home(line: str, stored: Sequence[Block]) -> int | None:
    """这一行是哪一处引的：一半以上的句子在那一处里。"""
    keys = [key for one in _SENTENCE.split(line) if len(key := letters(one)) >= cited.SHORTEST]
    votes = Counter(at for key in keys for at, block in enumerate(stored) if key in block.said)
    home, times = max(votes.items(), key=lambda one: one[1], default=(None, 0))
    return home if 2 * times > len(keys) else None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="认出文章里整段引来的话是谁的（照译文回执，不调模型）")
    parser.add_argument("--show", type=int, metavar="文章编号", help="只印这一篇引了谁、前面怎么说的，不存")
    args = parser.parse_args(argv)
    conn = prepare(Settings.from_env())
    try:
        if args.show:
            row = conn.execute(
                "SELECT id AS article_id, source_id, published_at FROM articles WHERE id = %s", (args.show,)
            ).fetchone()
            found = _of(conn, row, {}) if row else []
            for one in found:
                print(f"{one.label}｜{one.lead or one.lead_en or '（前面没有引子）'}｜{len(one.said)} 个字母和汉字")
            print(f"{len(found)} 处是别人说的")
            return 0
        tried, found = refresh(conn)
        print(f"看了 {tried} 篇，{found} 处是别人说的" if tried else "没有要补的")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
