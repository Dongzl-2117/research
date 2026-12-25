"""公司页「主要论点」的分歧写着「某某认为……」，底下摆他正好在说这件事的那一句原话。

判断抽出来的时候，一篇文章对一家公司只留一句原话（``company_views.quote``），讲的常是那篇里的另一件事：Meta 的一条分歧
写着 Ben Thompson 认为 TikTok 抢走了一大块，底下摆的却是他夸 Meta 广告的一句，正文里明明有「他们太执着于自己社交网络的
身份，结果让 TikTok 拿走了那么大一块」。这里拿「认为」后面那句话，让随代码走的小模型（``rerank``，不联网、不花钱）到那一
篇里一句一句比，挑最像在说它的。

- 原话照正文逐字取。英文的从译文回执里成对取，页面上中文在上、英文小字在下。
- 别人的话不要：采访里只挑出处写的那个人说的；整段引用的文章、帖子里读者问的、一句里大半在引号里的，都跳过。
- 原来那句已经在说这件事的不换；挑不出明显更像的也不换，图片里认出来的字、很短的帖子常是这样。

存在论点的 said 里（文章编号 → [原话, 英文原话的中文]），打开页面不算。归论点的时候当场挑，早先存的用
``research-theses --quotes`` 补。
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Sequence
from types import SimpleNamespace

from researchlib import quote_chinese, rerank, speakers
from researchlib.claims import quote_ok
from researchlib.config import Settings
from researchlib.own_words import OwnWords
from researchlib.sources import load_sources

# 小模型的分：到 SAYS 就是在说这件事；换掉原来那句，至少要到 LEAST、比它高 CLOSER。12-25 拿 62 条分歧点到的 143 篇
# 试出来的。
SAYS = 4.5
LEAST = 2.0
CLOSER = 1.5
# 和最像的那句差不到这么多的，取最短的一句。
NEAR = 0.8
# 两句挨着、合起来不超过这么多个字的，也当一句比：前一句是「我不这么看」，后一句才是理由。
TOGETHER = 110
SHORTEST = 8
# 一次交给小模型这么多句：它一秒读不完，整批都不作数。
BATCH = 40

_CLAIM = re.compile(r"((?:v\d+[^，。；：]{0,14}?)+)\s*也?认为(.*?)(?=[；，]\s*v\d+|$)", re.S)
_REF = re.compile(r"v(\d+)")
_QUOTED = re.compile(r"“[^”]*”|「[^」]*」|‘[^’]*’")
# 正文开头登记的几行：「- 作者：方伟」。
_HEADER = re.compile(r"[\s#>*-]*(?:title|author|date|url|source|标题|作者|时间|日期|来源|链接)\s*[:：]", re.I)

Reading = Callable[[str, Sequence[str]], "list[float] | None"]


def claims(disagreement: str | None) -> dict[int, str]:
    """分歧里点了名的每一篇，各自「认为」什么：「v12、v15 认为甲，因为乙；v18 认为丙」。"""
    found: dict[int, str] = {}
    for match in _CLAIM.finditer(disagreement or ""):
        for ref in _REF.findall(match[1]):
            found.setdefault(int(ref), match[2].strip("；。 "))
    return found


def _others(text: str) -> bool:
    """大半在引号里：转述别人的话，不能当成他说的。"""
    return 2 * sum(map(len, _QUOTED.findall(text))) > len(text)


def _windows(pairs: Sequence[tuple[str, str]]) -> list[tuple[str, str]]:
    """一段里的几句：单独一句，和挨着的两句。"""
    found = []
    for at, (quote, chinese) in enumerate(pairs):
        found.append((quote, chinese))
        if at + 1 < len(pairs):
            after, chinese_after = pairs[at + 1]
            if len(chinese or quote) + len(chinese_after or after) <= TOGETHER:
                gap = " " if quote[-1:].isascii() else ""
                found.append((quote + gap + after, chinese + chinese_after))
    return found


def _paragraphs(conn, article, sources) -> list[list[tuple[str, str]]]:
    """作者在这一篇里说的，一段一段、一句一句：（原话, 英文原话的中文）。

    有译文的照译文回执成对取，别的取正文和图片里的字。
    """
    segments = quote_chinese.paragraphs(conn, article["id"])
    if segments:
        return [quote_chinese.sentence_pairs(source, target) for source, target in segments]
    blocks = [
        SimpleNamespace(article_id=article["id"], source_id=article["source_id"], **row)
        for row in conn.execute(
            "SELECT ord, lang, heading, body FROM article_chunks WHERE article_id = %s AND lang IN ('', 'ocr')"
            " ORDER BY ord", (article["id"],)
        ).fetchall()
    ]
    own = OwnWords(conn, sources, blocks)
    return [
        [(sentence, "") for sentence in quote_chinese.sentences(line)]
        for block in blocks for line in own(block, block.body or "").split("\n") if line.strip()
    ]


def _without_name(quote: str, chinese: str, names: Counter) -> tuple[str, str]:
    """采访里段首标着的「李四：」不算他的话，出处里写着是谁。names 是这篇段首标过的名字各有几次。"""
    mark = speakers.MARK.match(quote)
    if not mark or names[mark[1]] < 2:
        return quote, chinese
    same = speakers.MARK.match(chinese)
    return quote[mark.end():].strip(" *"), chinese[same.end():].strip(" *") if same else chinese


def candidates(conn, settings: Settings, article_id: int, speaker: str) -> list[tuple[str, str]]:
    """这一篇里能当原话的句子。speaker 是出处写的那个人，作者自己是空串；采访里别人说的不要。"""
    article = conn.execute("SELECT id, source_id, body_md FROM articles WHERE id = %s", (article_id,)).fetchone()
    heard = speakers.heard(conn, settings, article)
    said = [(who, speakers.letters(part)) for who, part in heard]
    names = Counter(mark[1] for _, part in heard if (mark := speakers.MARK.match(part)))
    cited = speakers.letters("\n".join(
        line for line in (article["body_md"] or "").split("\n") if line.lstrip().startswith(">")))
    found: dict[str, tuple[str, str]] = {}
    for paragraph in _paragraphs(conn, article, load_sources(settings.sources_path)):
        if paragraph and names:
            paragraph[0] = _without_name(*paragraph[0], names)
        for quote, chinese in _windows(paragraph):
            key = speakers.letters(quote)
            if len(key) < SHORTEST or not quote_ok(quote) or key in cited:
                continue
            if _HEADER.match(quote) or _others(chinese or quote):
                continue
            if said and {who for who, part in said if key in part} != {speaker}:
                continue
            found.setdefault(key, (quote, chinese))
    return list(found.values())


def _read(claim: str, texts: Sequence[str]) -> list[float] | None:
    """小模型给每一句打分。机器忙，一秒没读完的再读一次，还不行就算了。"""
    marks: list[float] = []
    for at in range(0, len(texts), BATCH):
        part = texts[at : at + BATCH]
        fresh = rerank.begin(claim, part)() or rerank.begin(claim, part)()
        if fresh is None:
            return None
        marks += fresh
    return marks


def closer(claim: str, now: str, found: Sequence[tuple[str, str]], read: Reading = _read) -> tuple[str, str] | None:
    """比现在摆的这句（now，中文）明显更像在说 claim 的一句。没有就交回 None。"""
    marks = read(claim, [now or "无", *(chinese or quote for quote, chinese in found)]) if found else None
    if not marks or (now and marks[0] >= SAYS):
        return None
    top = max(marks[1:])
    if top < LEAST or (now and top < marks[0] + CLOSER):
        return None
    near = [one for one, mark in zip(found, marks[1:], strict=True) if mark >= top - NEAR]
    return min(near, key=lambda one: len(one[1] or one[0]))


def find(conn, settings: Settings, theses: Sequence[dict], views: Sequence[dict]) -> list[dict]:
    """给写了分歧的论点填上 said，原来的先去掉。交回换了的每一处，好拿来读。views 是 ``theses.views_for`` 的结果。"""
    by_id = {view["article_id"]: view for view in views}
    texts: dict[int, list[tuple[str, str]]] = {}
    changed = []
    for thesis in theses:
        thesis.pop("said", None)
        shown = dict(line.split("：", 1) for line in thesis.get("evidence") or [] if "：" in line)
        for ref, claim in claims(thesis.get("disagreement")).items():
            view = by_id.get(ref)
            if view is None:
                continue
            if ref not in texts:
                texts[ref] = candidates(conn, settings, ref, view.get("speaker") or "")
            now = shown.get(f"v{ref}", "")
            chinese = quote_chinese.chinese_of(now, quote_chinese.paragraphs(conn, ref)) if now else ""
            picked = closer(claim, chinese or now, texts[ref])
            if picked:
                thesis.setdefault("said", {})[str(ref)] = list(picked)
                changed.append({"title": thesis["title"], "ref": ref, "claim": claim, "now": chinese or now,
                                "quote": picked[0], "chinese": picked[1]})
    conn.commit()
    return changed
