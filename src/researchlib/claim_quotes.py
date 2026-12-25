"""公司页「主要论点」底下摆的原话，讲的是另一件事的，换成那一篇里正好在说这条论点的一句。

判断抽出来的时候，一篇文章对一家公司只留一句原话（``company_views.quote``），讲的常是那篇里的另一件事：Meta 的一条分歧
写着 Ben Thompson 认为 TikTok 抢走了一大块，底下摆的却是他夸 Meta 广告的一句，正文里明明有「他们太执着于自己社交网络的
身份，结果让 TikTok 拿走了那么大一块」。这里拿要说的那句话，让随代码走的小模型（``rerank``，不联网、不花钱）到那一篇里
一句一句比，挑最像在说它的。分歧里点了名的，照「某某认为」后面那句话比；别的认同这条论点的，照论点的判断比，要求严一些。

- 原话照正文逐字取，一句太长的取挨着的几个分句。英文的从译文回执里成对取，页面上中文在上、英文小字在下。
- 别人的话不要：采访里只挑出处写的那个人说的；整段引用的文章、他贴的图里别人写的、帖子里读者问的、一句里大半在引号里的，
  都跳过。问句、末尾是冒号的也跳过，那是引出后面的话。
- 原来那句已经在说这件事的不换；挑不出明显更像的也不换，图片里认出来的字、很短的帖子常是这样。

存在论点的 said 里（文章编号 → [原话, 英文原话的中文]），打开页面不算。归论点的时候当场挑，早先存的用
``research-theses --quotes`` 补。
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Sequence
from types import SimpleNamespace

from researchlib import cited, quote_chinese, rerank, speakers
from researchlib.claims import quote_ok
from researchlib.config import Settings
from researchlib.own_words import OwnWords
from researchlib.sources import load_sources

# 小模型的分：到 SAYS 就是在说这件事；换掉原来那句，至少要到 LEAST、比它高 CLOSER。12-25 拿 62 条分歧点到的 143 处
# 试过三回，换了的逐条读。
SAYS = 4.5
LEAST = 2.0
CLOSER = 1.5
# 原来那句是他引别人的（``cited``）、图里别人写的，按低这么多分算：他自己有一句差不多的，摆他自己的。
QUOTED = 3.0
# 分歧里没点名的，照论点的判断比。小模型分不清那句站哪一边、讲的是不是别家，存之前又没有人逐句读，所以严一些：原来
# 那句不到 OFF 才换，换的要到 SAYS。12-25 照这两条在 64 家上试出 138 句，读下来 130 句换得对；放到 3 分，十句里要错
# 一两句。
OFF = 1.5
# 底下摆得出来的不到这么多句，没摆出来的那几篇也挑一句。
ENOUGH = 4
# 同一个作者常把一句话写进好几篇。和底下已经摆着的有这么多个字连着一样，就不再挑它；英文的按字母数。
REPEATED = 12
REPEATED_ENGLISH = 40
# 最像的是挨着的两句，其中一句自己就差不到这么多：只摆那一句。另外一句短的不算，它说的常是别的事。
NEAR = 0.8
# 两句挨着、合起来不超过这么多个字的，也当一句比：前一句是「我不这么看」，后一句才是理由。中文一句超过这么多个字的，
# 从每个分句起往后取这么多个字比。
TOGETHER = 110
SHORTEST = 8
# 一次交给小模型这么多句：它一秒读不完，整批都不作数。
BATCH = 40

_CLAIM = re.compile(r"((?:v\d+[^，。；：]{0,14}?)+)\s*也?认为(.*?)(?=[；，]\s*v\d+|$)", re.S)
_REF = re.compile(r"v(\d+)")
_QUOTED = re.compile(r"“[^”]*”|「[^」]*」|‘[^’]*’")
# 正文开头登记的几行：「- 作者：方伟」。
_HEADER = re.compile(r"[\s#>*-]*(?:title|author|date|url|source|标题|作者|时间|日期|来源|链接)\s*[:：]", re.I)
_CLAUSE = re.compile(r"(?<=[，；,;])")
# 切出来的句子头上带着的逗号、尾上带着的半个括号。
_LOOSE = "，。、；：,;: \n"
# 一条一条列着写的，头上的「3、」「•」；括号里的话切成了几句，头上、尾上的半个括号。
_COUNTED = re.compile(r"(?:[•·●▪]|[（(]?\d{1,2}(?:[、）)]|[.．](?!\d))|[（(](?!.*[）)]))\s*", re.S)
_CUT_OFF = re.compile(r"[（(][^（(）)]*\Z")
_LEADS_ON = re.compile(r"[?？:：][”’」』）)\]]*$")

Reading = Callable[[str, Sequence[str]], "list[float] | None"]


def claims(disagreement: str | None) -> dict[int, str]:
    """分歧里点了名的每一篇，各自「认为」什么：「v12、v15 认为甲，因为乙；v18 认为丙」。"""
    found: dict[int, str] = {}
    for match in _CLAIM.finditer(disagreement or ""):
        for ref in _REF.findall(match[1]):
            found.setdefault(int(ref), match[2].strip("；。 "))
    return found


def _asked(thesis: dict, shown: Collection[int]) -> list[tuple[int, str, bool]]:
    """这条论点要替哪几篇挑：（编号, 照哪句话比, 是不是分歧里点了名的）。shown 是现在底下摆着原话的几篇。

    没点名的只挑认同的：说法两样的那几篇里，和这条论点最像的一句多半是在转述对方。
    """
    disagreement, judgment = thesis.get("disagreement") or "", str(thesis.get("judgment") or thesis["title"])
    named = {int(ref) for ref in _REF.findall(disagreement)}
    asked = [(ref, claim, True) for ref, claim in claims(disagreement).items()]
    for ref in thesis.get("for") or []:
        if ref not in named and (ref in shown or len(shown) < ENOUGH):
            asked.append((ref, judgment, False))
    return asked


def _others(text: str) -> bool:
    """大半在引号里：转述别人的话，不能当成他说的。"""
    return 2 * sum(map(len, _QUOTED.findall(text))) > len(text)


def _bare(text: str) -> str:
    text = text.lstrip(_LOOSE)
    counted = _COUNTED.match(text)
    return _CUT_OFF.sub("", text[counted.end():] if counted else text).rstrip("，、；,; \n")


def _clauses(sentence: str) -> list[str]:
    """一句太长：从每个分句起，往后取到 TOGETHER 个字。"""
    parts = _CLAUSE.split(sentence)
    found = []
    for at in range(len(parts)):
        end = at + 1
        while end < len(parts) and sum(map(len, parts[at : end + 1])) <= TOGETHER:
            end += 1
        found.append("".join(parts[at:end]))
        if end == len(parts):
            break
    return found


def _windows(pairs: Sequence[tuple[str, str]]) -> list[tuple[str, str]]:
    """一段里的几句：单独一句，和挨着的两句。"""
    found = []
    for at, (quote, chinese) in enumerate(pairs):
        if not chinese and len(quote) > TOGETHER:
            found += [(part, "") for part in _clauses(quote)]
            continue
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
    if article["segments"]:
        return [quote_chinese.sentence_pairs(source, target) for source, target in article["segments"]]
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


def _without_name(quote: str, chinese: str, names: set[str]) -> tuple[str, str]:
    """段首标着的「李四：」不算他的话，出处里写着是谁。"""
    mark = speakers.MARK.match(quote)
    if not mark or mark[1] not in names:
        return quote, chinese
    same = speakers.MARK.match(chinese)
    return quote[mark.end():].strip(" *"), chinese[same.end():].strip(" *") if same else chinese


def candidates(conn, settings: Settings, view: dict, article: dict) -> list[tuple[str, str]]:
    """view 那一篇（article：``quote_chinese.reading``）里能当原话的句子。

    出处写的是受访的人（speaker）的，只要他说的，别人的、作者的都不要。
    """
    heard = speakers.heard(conn, settings, article)
    said = [(who, cited.letters(part)) for who, part in heard]
    marks = Counter(mark[1] for _, part in heard if (mark := speakers.MARK.match(part)))
    names = {name for name, times in marks.items() if times > 1} | {str(view.get("author") or "")}
    borrowed = cited.letters("\n".join(text for text, _before in cited.blocks(article["body_md"])))
    found: dict[str, tuple[str, str]] = {}
    for paragraph in _paragraphs(conn, article, load_sources(settings.sources_path)):
        if paragraph:
            paragraph[0] = _without_name(*paragraph[0], names)
        for quote, chinese in _windows(paragraph):
            quote, chinese = _bare(quote), _bare(chinese)
            key = cited.letters(quote)
            if len(key) < SHORTEST or not quote_ok(quote) or key in borrowed:
                continue
            if _HEADER.match(quote) or _LEADS_ON.search(quote) or quote[0] in "》」』”）)" or _others(chinese or quote):
                continue
            if said and {who for who, part in said if key in part} != {view.get("speaker") or ""}:
                continue
            if quote_chinese.in_picture(quote, article):
                continue
            found.setdefault(key, (quote, chinese))
    return list(found.values())


def _again(quote: str, others: Iterable[str]) -> bool:
    """这句话已经摆着了：和 others 里的一句有一长串字一模一样，或者整句都在里面。"""
    own = cited.letters(quote)
    run = REPEATED_ENGLISH if own.isascii() else REPEATED
    parts = [own[at : at + run] for at in range(max(1, len(own) - run + 1))]
    return any(part in other for other in map(cited.letters, others) for part in parts)


def _read(claim: str, texts: Sequence[str]) -> list[float] | None:
    """小模型给每一句打分。机器忙，一秒没读完的再读一次，还不行就算了。"""
    marks: list[float] = []
    for at in range(0, len(texts), BATCH):
        part = texts[at : at + BATCH]
        for _turn in range(2):
            fresh = rerank.begin(claim, part)()
            if fresh and None not in fresh:
                break
        else:
            return None
        marks += fresh
    return marks


def closer(
    claim: str, now: str, found: Sequence[tuple[str, str]], read: Reading = _read, *, quoted: bool = False,
    least: float = LEAST,
) -> tuple[str, str] | None:
    """比现在摆的这句（now，中文）明显更像在说 claim 的一句，至少要到 least 分。没有就交回 None。

    quoted：现在这句是他引别人的。
    """
    marks = read(claim, [now or "无", *(chinese or quote for quote, chinese in found)]) if found else None
    if not marks:
        return None
    mark, top = marks[0] - QUOTED * quoted, max(marks[1:])
    if top < least or (now and (mark >= SAYS or top < mark + CLOSER)):
        return None
    best = found[marks[1:].index(top)][0]
    near = [one for one, mark in zip(found, marks[1:], strict=True) if mark >= top - NEAR and one[0] in best]
    return min(near, key=lambda one: len(one[1] or one[0]))


def _held(thesis: dict, before: dict) -> set[int]:
    """更新以前（before）就引着、要替它说的话也没变的几篇：早先挑的留着，有的是人对着原文挑的。"""
    now, then = claims(thesis.get("disagreement")), claims(before.get("disagreement"))
    refs, earlier = ({ref for side in ("for", "against", "mixed") for ref in one.get(side) or []}
                     for one in (thesis, before))
    return {ref for ref in refs & earlier if now.get(ref) == then.get(ref)}


def find(
    conn, settings: Settings, theses: Sequence[dict], views: Sequence[dict], before: Sequence[dict] = ()
) -> list[dict]:
    """给论点填上 said，原来的先去掉。交回换了的、补上的每一处，好拿来读。

    theses 的 evidence 是页面上现在摆的几句，views 是 ``theses.views_for`` 的结果。before 是更新以前的几条（标题一样的
    是同一条）：没变的几篇不重挑（``_held``）。
    """
    earlier = {one["title"]: one for one in before}
    by_id = {view["article_id"]: view for view in views}
    articles: dict[int, dict] = {}
    sentences: dict[int, list[tuple[str, str]]] = {}
    changed = []
    for thesis in theses:
        thesis.pop("said", None)
        lines = (line.split("：", 1) for line in thesis.get("evidence") or [] if "：" in line)
        shown = {int(ref.removeprefix("v")): quote for ref, quote in lines}
        old = earlier.get(thesis["title"]) or {}
        held = _held(thesis, old)
        if kept := {ref: pick for ref, pick in (old.get("said") or {}).items() if int(ref) in held}:
            thesis["said"] = kept
            shown |= {int(ref): pick[0] for ref, pick in kept.items()}
        for ref, claim, named in _asked(thesis, shown):
            view = by_id.get(ref)
            if view is None or ref in held:
                continue
            article = articles[ref] = articles.get(ref) or quote_chinese.reading(conn, ref)
            now = shown.get(ref, "")
            chinese = quote_chinese.chinese_of(now, article["segments"]) if now else ""
            if not named and now and not ((mark := _read(claim, [chinese or now])) and mark[0] < OFF):
                continue
            if ref not in sentences:
                sentences[ref] = candidates(conn, settings, view, article)
            others = named and now and (cited.label(conn, now, article) or quote_chinese.in_picture(now, article))
            beside = [quote for other, quote in shown.items() if other != ref]
            found = [one for one in sentences[ref] if named or not _again(one[0], beside)]
            picked = closer(claim, chinese or now, found, quoted=bool(others), least=LEAST if named else SAYS)
            if picked:
                shown[ref] = picked[0]
                thesis.setdefault("said", {})[str(ref)] = list(picked)
                changed.append({"title": thesis["title"], "ref": ref, "claim": claim, "now": chinese or now,
                                "quote": picked[0], "chinese": picked[1]})
    conn.commit()
    return changed
