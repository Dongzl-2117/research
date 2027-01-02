"""采访里这句话是谁说的。

Stratechery 和晚点登的采访，公司判断抄的原话多半是受访的人说的，页面上却都写着来源的作者：一家公司的老总讲自己凭什么赢，
写成 Ben Thompson 看好它；对手的高管说它在烧钱，写成晚点看淡它。是公司自己人在夸自己，还是对手在说，读者看不出来。

采访的正文一段一段标着谁在开口，照着标记认，不调模型：

- 「**MN:** ……」「王小明：……」开头的一段是他说的，后面没标的几段接着算他的，直到换了人。
- 整段加粗的是提问：没标名字的是作者在问；标着「**JW: ……**」的是那个人在问，后面没标的是作者在答。
- 作者自己开口的写法（「晚点：」「BT:」）按来源配置的 author、name、called 认。
- 缩写按头一次开口写的全名、标题里的全名换过来：MN 是 Mary Nelson。

认不准的留空，页面上照旧写作者。只认配置里写了 ``interviews: true`` 的来源：别处段首的「李四：」多半是转贴。

存在 ``company_views.speaker`` 和同篇其他判断各自的 ``speaker`` 上（迁移 055）。抽判断时当场认，以前抽的由网站启动时
在后台补。

    research-speakers                 # 补还没认过的
    research-speakers --show 21259    # 只印这一篇的每条判断算谁说的，不存
"""

from __future__ import annotations

import argparse
import logging
import re
from collections import Counter
from collections.abc import Iterable, Sequence

from researchlib import quote_chinese
from researchlib.cited import letters
from researchlib.config import Settings
from researchlib.nested_copies import fold_nested_copies
from researchlib.sources import Source, load_sources
from researchlib.web_export import is_web_export, join_web_export_lines

logger = logging.getLogger(__name__)

# 认法改了就加一，存着的全部重认一遍（一两分钟，不花钱）。
VERSION = 1
# 同一个名字至少开口这么多次才算对话：「风险：」「结论：」这种列点各只有一两处。
LEAST = 3
# 原话去掉标点和空格以后少于这么多个字的不认：「很好」哪个人都说过。
SHORTEST = 6
# 译文回执里的原文和正文差几个脚注号的，开头对上这么多个字就算同一段。
ENOUGH = 60
# 全名在开头这么多段里找：「Mary Nelson, welcome to Stratechery.」。
OPENING = 30
# 公司页上受访的人不一位一位列，合在一起叫这个。
GUESTS = "受访的人"
# 一次提交这么多篇，被上线打断了，重启以后接着做剩下的。
BATCH = 50
# 告诉模型受访的是谁时，最多点这么多位的名，说得多的在前。
NAMED = 4

_WORD = r"[A-Z][\w.’'\-]*"
_NAME = rf"(?:{_WORD}(?:\s+{_WORD}){{0,3}}|[一-鿿]{{2,8}}(?:\s?[A-Za-z]+)?)"
MARK = re.compile(rf"^\**\s*({_NAME})\s*\**\s*[:：]")
_RUN = re.compile(rf"{_WORD}(?:\s+{_WORD})+")
_ALL_BOLD = re.compile(r"^\*\*(?:(?!\*\*).)+\*\*$", re.S)
# 标题、图、表、分隔线，不是谁说的话。
_SKIPPED = re.compile(r"^(?:#|!\[|\||-{3,}|```)")
_SENTENCE = re.compile(r"[。！？!?；\n]|\.\s")
_HAN = re.compile(r"[一-鿿]")
# 判断里写的「作者」两个字。创作者、合作者、工作者、制作者是另外的词；「结合作者的看法」里还是作者。
# 「重仓的作者」「第一作者」「The Verge作者」「文章作者」说的是别人，不换。
_THE_AUTHOR = re.compile(r"(?<![创工制写操协著的原A-Za-z])(?<!(?<!结)合)(?<!第一)(?<!文章)作者(?!们)")
_SHORT = re.compile(r"[A-Z]{2,4}")
# 像是人名：两到四个汉字，几个大写开头的词，几个大写字母。「他的逻辑很直接」「结论是」长一些，或者以「是」「说」收尾。
_LIKE_A_NAME = re.compile(rf"[一-鿿]{{1,3}}[^\W\d_是说到为在有看]|{_WORD}(?:\s+{_WORD})+|[A-Z]{{2,4}}")
# 也在段首、后面也是冒号，但不是人名。前一组是在提问的。
_ASKING = frozenset({"提问", "提问者", "观众", "网友", "读者", "问题", "记者", "主持人", "Q", "Question"})
_NOBODY = _ASKING | {
    "回答", "来源", "图片", "图源", "题图", "关键词", "编辑", "作者", "备注", "注释", "编者按", "编者注", "旁白",
    "嘉宾", "他说", "风险", "结论", "展望", "补充", "例如", "比如", "第一", "第二", "第三", "优点", "缺点", "原因",
    "背景", "总结", "目标", "结果", "数据", "技术", "产品", "说明", "摘要", "时间", "地点", "A", "Note", "Update",
    "Topics",
}
# 这几位中文里几乎只叫中文名。别的受访的人照原文写。
_IN_CHINESE = {
    "Jensen Huang": "黄仁勋", "Mark Zuckerberg": "扎克伯格", "Satya Nadella": "纳德拉", "Sam Altman": "阿尔特曼",
    "Sundar Pichai": "皮查伊", "Lisa Su": "苏姿丰", "Pat Gelsinger": "基辛格",
}


def _without_middle(words: Sequence[str]) -> list[str]:
    """去掉中间名的缩写：Mary C. Nelson 和 Mary Nelson 是同一个人。"""
    last = len(words) - 1
    return [word for number, word in enumerate(words) if number in (0, last) or len(word.strip(".")) > 1]


def _initials(words: Sequence[str]) -> set[str]:
    """几个词的首字母，中间名带不带都算。「AJ Walker」的 AJ 整个照抄。"""
    def of(some: Sequence[str]) -> str:
        return "".join(word if re.fullmatch(r"[A-Z]{2}", word) else word[0] for word in some)

    return {of(words), of(_without_middle(words))}


def _full_name(short: str, text: str) -> str:
    """缩写在这处文字里的全名：挨着的两到四个大写开头的词，首字母正好是它。"""
    for run in _RUN.finditer(text):
        words = [word.rstrip(".,’'") if len(word) > 2 else word for word in run.group(0).split()]
        for size in (2, 3, 4):
            for start in range(len(words) - size + 1):
                picked = words[start : start + size]
                if short in _initials(picked):
                    return " ".join(_without_middle(picked))
    return ""


def _resolved(short: str, title: str, written_out: Sequence[str], elsewhere: Iterable[str]) -> str:
    """缩写是谁：先看头一次开口写的全名，再看标题，再看开头几段（「Mary Nelson, welcome to Stratechery.」）。"""
    said = next((full for text in written_out if (full := _full_name(short, text))), "")
    titled = _full_name(short, title)
    # 头一次开口的全名偶尔打错字（Marry Nelson），标题里有同一个人的照标题。
    if titled and (not said or set(said.split()) & set(titled.split())):
        return titled
    return said or next((full for text in elsewhere if (full := _full_name(short, text))), "")


def _people(
    title: str, paragraphs: list[str], counted: Counter, ours: tuple[str, ...], questions: int
) -> dict[str, str]:
    """正文里每个开口的写法是谁：受访的人给名字，作者自己给空串。认不出是人名的不在里面。

    段首「几个字加冒号」不都是有人开口：「Strength:」「Google:」也一篇好几处，Thompson 常贴的电话会上高管的话也这么写。
    缩写要换得出全名；写全名的英文名字要在标题里，还得有整段加粗的提问；中文文章要有标着「晚点：」「提问：」的提问，或者
    名字在标题里。questions 是整段加粗的有几段。
    """
    speaking = {name for name, times in counted.items() if times >= LEAST and name not in _NOBODY}
    asked = any(times >= LEAST and (name in _ASKING or name.startswith(ours)) for name, times in counted.items())
    written_out = [name for name in counted if " " in name and not _HAN.search(name)]
    chinese = bool(_HAN.search(title))
    found: dict[str, str] = {}
    for name in speaking:
        if name.startswith(ours):
            full = name
        elif _SHORT.fullmatch(name):
            full = _resolved(name, title, written_out, (*ours, *paragraphs[:OPENING]))
        elif chinese:
            full = name if asked or name in title else ""
        else:
            full = name if name in written_out and name in title and questions >= LEAST else ""
        if full:
            found[name] = full
    if found:
        # 是采访：说得多的都算，标题里没有的也算；只写了一次全名、后面都是缩写的，说得少也算。
        found |= {name: name for name in speaking if name not in found and (chinese or name in written_out)}
        for name in written_out:
            shorts = [one for one in counted if _SHORT.fullmatch(one) and one in _initials(name.split())]
            if shorts:
                full = next((found[one] for one in shorts if one in found), name)
                found |= {one: found.get(one, full) for one in (name, *shorts)}
        found |= {name: name for name in counted if name.startswith(ours)}
    return {name: "" if full.startswith(ours) else _IN_CHINESE.get(full, full) for name, full in found.items()}


def turns(title: str, body: str, own: Iterable[str]) -> list[tuple[str, str]]:
    """正文一段一段是谁说的：(名字, 这一段)。名字空着的是作者自己说的，或者认不出。不是采访的交回空列表。

    own：来源的作者自己有哪几种写法。
    """
    paragraphs = [part for raw in re.split(r"\n\s*\n", body or "") if (part := raw.strip())]
    marks = [None if _SKIPPED.match(part) else MARK.match(part) for part in paragraphs]
    bold = [bool(_ALL_BOLD.match(part)) for part in paragraphs]
    counted = Counter(mark.group(1) for mark in marks if mark)
    people = _people(title, paragraphs, counted, tuple(name for name in own if name), sum(bold))
    if not any(people.values()):
        return []
    # 提问标着「晚点：」的，没标名字的粗体是小标题，常抄一句受访的人的话，不算谁说的。
    marked_questions = any(not who and counted[name] >= LEAST for name, who in people.items())
    # 提问的既没标名字也没加粗（存下来的正文丢了格式）：没标的一段可能是提问，也可能接着在答，不猜。
    told_apart = marked_questions or any(bold)
    found: list[tuple[str, str]] = []
    now = ""
    for part, mark, whole in zip(paragraphs, marks, bold, strict=True):
        if _SKIPPED.match(part):
            now = now if part.startswith("![") else ""
        elif mark and mark.group(1) in people:
            who = people[mark.group(1)]
            found.append((who, part))
            # 整段加粗的是在提问，接下来没标名字的是另一边在答。
            now = who if told_apart and not whole else ""
        elif whole:
            if not marked_questions:
                found.append(("", part))
            now = ""
        elif mark and (name := mark.group(1)) not in _NOBODY - _ASKING and (
            name in _ASKING or _LIKE_A_NAME.fullmatch(name)
        ):
            # 有人在提问，或者像是换了个人、认不出是谁：到下一个标记为止都不算谁说的。
            found.append(("", part))
            now = ""
        else:
            found.append((now, part))
    return found


def speaker_of(quote: str, said: Sequence[tuple[str, str]]) -> str:
    """这句原话是谁说的。空的是作者自己、找不到，或者两个人都说过。原话跨了几段的，几段得是同一个人。"""
    pieces = [piece for line in str(quote or "").split("\n") if len(piece := letters(line)) >= SHORTEST]
    found = {who for piece in pieces for who, text in said if piece in letters(text)}
    return found.pop() if len(found) == 1 else ""


def _heard(pieces: Iterable[str], said: Sequence[tuple[str, str]]) -> tuple[str, bool]:
    """这几句是谁说的：(受访的人, 作者没在里面说话)。said 里的字已经收成 letters。没有受访的人说的是 ("", False)。"""
    guests: dict[str, None] = {}
    alone = True
    for piece in pieces:
        for sentence in _SENTENCE.split(piece):
            if len(wanted := letters(sentence)) < SHORTEST:
                continue
            who = {name for name, text in said if wanted in text}
            if len(who) != 1:
                continue  # 图片里的字、小标题，或者两个人都这么说过
            if name := who.pop():
                guests[name] = None
            else:
                alone = False
    return "、".join(guests), bool(guests) and alone


def _in_chinese(pairs: Iterable[tuple[str, str]], said: Sequence[tuple[str, str]]) -> list[tuple[str, str]]:
    """译文一段一段是谁说的：回执里原文那一段是谁说的，译文那一段就是谁说的。"""
    known = {text: who for who, text in said}
    found = []
    for source, target in pairs:
        wanted = letters(quote_chinese.plain(source))
        if len(wanted) < SHORTEST:
            continue
        who = known.get(wanted)
        if who is None:  # 去掉了脚注号、链接，不是一字不差：开头这么多个字只有一个人说过也算
            near = {name for name, text in said if wanted[:ENOUGH] in text}
            who = near.pop() if len(near) == 1 else None
        if who is not None:
            found.append((who, letters(quote_chinese.plain(target))))
    return found


def named(author: str, guest: str, alone: bool) -> dict:
    """接口里一段原文写谁说的，和公司的判断同一个写法（credit）：author 是说话的人，via 是登采访的作者。"""
    if not guest:
        return {"author": author, "via": ""}
    return {"author": guest if alone else f"{author}、{guest}", "via": author}


class Voices:
    """搜索结果、AI 整理摆出来的几段各是谁说的。一篇采访只拆一次：小模型读之前要写上是谁在说，排好了页面上再写一遍。

    英文文章摆的是译文，照译文回执找回原文那一段。每次打开现认，一篇几毫秒。写了两遍的引文不折：_as_read 折一篇要几十
    毫秒，一页八九篇采访就多等 0.1 秒，两份又是同一个人说的，折不折认出来都一样。
    """

    def __init__(self, conn, sources: Iterable[Source]) -> None:
        self._conn = conn
        self._sources = {source.id: source for source in sources if source.interviews}
        self._said: dict[int, list[tuple[str, str]]] = {}

    def load(self, article_ids: Iterable[int]) -> None:
        """几篇一次查完，查过的不再查。不是采访的记成没有人说。"""
        wanted = sorted({one for one in article_ids if one} - self._said.keys())
        if not wanted:
            return
        self._said |= {article_id: [] for article_id in wanted}
        rows = self._conn.execute(
            "SELECT id, source_id, title, body_md FROM articles WHERE id = ANY(%s) AND source_id = ANY(%s)",
            (wanted, list(self._sources)),
        ).fetchall()
        for row in rows:
            title, own = row["title"], _own_names(self._sources[row["source_id"]])
            spoken = [(who, letters(text)) for who, text in turns(title, _joined(row["body_md"] or ""), own)]
            if spoken and not _HAN.search(title):
                spoken += _in_chinese(quote_chinese.paragraphs(self._conn, row["id"]), spoken)
            self._said[row["id"]] = spoken

    def of(self, shown: Sequence[tuple[int, Sequence[str]]]) -> list[tuple[str, bool]]:
        """一段一个：(受访的人, 作者没在里面说话)。shown 一段是（文章编号, 先摆出来的几截字）。不是采访的、作者自己
        说的、认不出的是 ("", False)。"""
        self.load(article_id for article_id, _pieces in shown)
        return [_heard(pieces, self._said.get(article_id, ())) for article_id, pieces in shown]


def told_by(
    conn, shown: Sequence[tuple[int, Sequence[str]]], sources: Iterable[Source]
) -> list[tuple[str, bool]]:
    """这几段各是谁说的，一段一个（Voices.of）。"""
    return Voices(conn, sources).of(shown)


def note(said: Sequence[tuple[str, str]], host: str) -> str:
    """写摘要、抽判断时加在标题下面的一句：这是采访，开口的有谁。不是采访的是空串。

    不说的话，受访的人讲的都写成「作者认为」：一家公司的创始人夸自己的公司，读起来像登采访的人替它下的判断。
    不写谁问谁答：Ben Thompson 有几篇是别人问他。
    """
    spoken = Counter(who for who, _text in said if who)
    if not spoken:
        return ""
    names = "、".join(who for who, _times in spoken.most_common(NAMED))
    return (
        f"\n（这是一篇采访，开口的有{names}和{host}。段首〔〕里是这一段谁在说，没写的多半是{host}，〔〕不要抄进原句。"
        f"要写的是开口的人各自的判断，谁说的就写谁的名字，不要写「作者」；{host}在提问、在转述别人的，不算他的判断。"
        "讲自己的公司、产品的，写明是他自己这么说。）"
    )


def marked(text: str, said: Sequence[tuple[str, str]]) -> str:
    """交给模型的正文：受访的人说的每一段，段首写上〔他的名字〕。不是采访的原样交回。

    存下来的正文没有加粗，提问的一段和接着往下答的一段长得一样。只告诉模型开口的有谁，它会猜错：受访的老板骂对手的话，
    12-25 试写时被算成了登采访的人说的。
    """
    told = [(who, letters(part)) for who, part in said]
    if not any(who for who, _part in told):
        return text
    lines, last = [], -1
    for line in text.split("\n"):
        core = letters(line)
        found = [at for at, (_who, part) in enumerate(told) if core in part] if len(core) >= SHORTEST else []
        if found:
            at = next((at for at in found if at >= last), found[0])
            who = told[at][0]
            # 一段拆成了几行的（正文里的链接），只在头一行写。
            if who and at != last and len({told[one][0] for one in found}) == 1 and not line.lstrip().startswith(who):
                line = f"〔{who}〕{line}"
            last = at
        lines.append(line)
    return "\n".join(lines)


def unmarked(text: str, said: Sequence[tuple[str, str]], *, keep: bool = True) -> str:
    """模型写回来的话里带着〔名字〕的：留下名字、去掉括号；原句里的连名字一起去掉（keep=False）。"""
    names = "|".join(re.escape(who) for who in {who for who, _part in said if who})
    return re.sub(f"〔({names})〕", r"\1" if keep else "", text) if names and text else text


def in_name(text: str, name: str) -> str:
    """判断里写的「作者」换成说这句话的人，受访的人也一样：抽的时候不知道是采访，都写成了「作者认为」。「创作者」这种
    词不动。只在显示时换，库里照旧。"""
    def put(match: re.Match) -> str:
        if _HAN.search(name):
            return name
        around = (text[match.start() - 1 : match.start()], text[match.end() : match.end() + 1])
        before, after = (" " if _HAN.match(near) else "" for near in around)
        return f"{before}{name}{after}"

    return _THE_AUTHOR.sub(put, text or "")


def credit(row: dict, source: Source | None) -> dict:
    """页面上这条判断写谁说的。受访的人说的：author 是他，via 是登采访的作者。作者自己说的 via 是空的。

    另成一栏的文章（``bylines.py``）写那一栏的名字，column 也是它；别的文章 column 是空的。
    """
    column, speaker = row.get("byline") or "", row.get("speaker") or ""
    own = column or (source.author if source else row["source_id"])
    if not speaker:
        return {"author": own, "via": "", "judgment": in_name(row["judgment"], own) if source else row["judgment"],
                "column": column}
    return {"author": speaker, "via": own, "judgment": in_name(row["judgment"], speaker), "column": column}


def credit_angles(angles: list[dict], said_by: dict) -> list[dict]:
    """同篇其他判断：和头一条判断不是同一个人说的写明是谁（said_by）。头一条的见 ``credit``。"""
    for angle in angles:
        speaker = angle.get("speaker", said_by["author"] if said_by["via"] else "")
        if "speaker" in angle:
            angle["said_by"] = speaker or said_by["via"] or said_by["author"]
        who = speaker or angle.get("said_by") or said_by["author"]
        for key in ("judgment", "mechanism"):
            if angle.get(key):
                angle[key] = in_name(angle[key], who)
    return angles


def group(item: dict) -> str:
    """按谁归：作者自己的归他，受访的人不管是谁都归在一起。"""
    return GUESTS if item.get("via") else item.get("author") or ""


def _own_names(source: Source) -> tuple[str, ...]:
    return tuple(dict.fromkeys((source.author, source.name, *source.called)))


def interviews(settings: Settings) -> dict[str, Source]:
    """登采访的来源。"""
    return {source.id: source for source in load_sources(settings.sources_path) if source.interviews}


def _joined(body_md: str) -> str:
    """2026 年的网页导出一个文本节点一行，拼回段落。别的照存着的样子。"""
    return join_web_export_lines(body_md) if is_web_export(body_md) else body_md


def _as_read(body_md: str) -> str:
    """和单看原文一样分段：导出时写了两遍的引文收成一份，再拼回段落。"""
    text = fold_nested_copies(body_md)
    return join_web_export_lines(text) if is_web_export(body_md) else text


def said_in(conn, article_id: int, sources: dict[str, Source]) -> list[tuple[str, str]]:
    """这篇文章一段一段是谁说的。来源不登采访、这篇不是采访的，空的。"""
    row = conn.execute("SELECT source_id, title, body_md FROM articles WHERE id = %s", (article_id,)).fetchone()
    source = sources.get(row["source_id"]) if row else None
    return turns(row["title"], _as_read(row["body_md"] or ""), _own_names(source)) if source else []


def heard(conn, settings: Settings, row) -> list[tuple[str, str]]:
    """写摘要、抽判断的时候用：手上这篇一段一段是谁说的。来源不登采访的不用查库。"""
    sources = interviews(settings)
    return said_in(conn, row["id"], sources) if row["source_id"] in sources else []


def name_angles(angles: list[dict], said: Sequence[tuple[str, str]], speaker: str) -> list[dict]:
    """同篇其他判断里，和头一条判断不是同一个人说的，记上是谁（作者自己记空串）。同一个人的不记。"""
    for angle in angles:
        angle.pop("speaker", None)
        quote = str(angle.get("quote") or "")
        if said and quote and (who := speaker_of(quote, said)) != speaker:
            angle["speaker"] = who
    return angles


def refresh(conn, sources: dict[str, Source]) -> tuple[int, int]:
    """把还没认过的判断认一遍，交回（看了几条, 其中受访的人说的几条）。"""
    from psycopg.types.json import Jsonb

    waiting = [
        row["article_id"]
        for row in conn.execute(
            "SELECT DISTINCT v.article_id FROM company_views v JOIN articles a ON a.id = v.article_id"
            " WHERE a.source_id = ANY(%s) AND v.speaker_version <> %s ORDER BY v.article_id",
            (list(sources), VERSION),
        ).fetchall()
    ]
    conn.commit()
    tried = named = 0
    for number, article_id in enumerate(waiting, 1):
        said = said_in(conn, article_id, sources)
        for row in conn.execute(
            "SELECT company_id, quote, angles FROM company_views WHERE article_id = %s FOR UPDATE", (article_id,)
        ).fetchall():
            who = speaker_of(row["quote"], said)
            angles = name_angles(list(row["angles"] or []), said, who)
            conn.execute(
                "UPDATE company_views SET speaker = %s, speaker_version = %s, angles = %s"
                " WHERE article_id = %s AND company_id = %s",
                (who, VERSION, Jsonb(angles), article_id, row["company_id"]),
            )
            tried += 1
            named += bool(who)
        if number % BATCH == 0:
            conn.commit()
    conn.commit()
    return tried, named


def refresh_in_background(settings: Settings) -> None:
    """网站启动时跑一次（web/app.py）。头一次五千来条，一分钟左右；平时没有要补的。"""
    from researchlib.db import connect

    with connect(settings) as conn:
        tried, named = refresh(conn, interviews(settings))
    if tried:
        logger.info("采访里的话是谁说的：看了 %s 条判断，%s 条是受访的人说的", tried, named)


def main(argv: list[str] | None = None) -> int:
    from researchlib.db import prepare

    parser = argparse.ArgumentParser(description="采访里的公司判断写上是谁说的（照正文里的标记认，不调模型）")
    parser.add_argument("--show", type=int, metavar="文章编号", help="只印这一篇的每条判断算谁说的，不存")
    args = parser.parse_args(argv)
    settings = Settings.from_env()
    sources = interviews(settings)
    conn = prepare(settings)
    try:
        if args.show:
            said = said_in(conn, args.show, sources)
            spoken = Counter(who or "（作者，或认不出）" for who, _text in said)
            print("、".join(f"{who} {times} 段" for who, times in spoken.most_common()) or "不是采访，都算作者的")
            for row in conn.execute(
                "SELECT c.name_zh, v.quote FROM company_views v JOIN companies c ON c.id = v.company_id"
                " WHERE v.article_id = %s AND v.quote <> '' ORDER BY v.company_id",
                (args.show,),
            ).fetchall():
                print(f"{row['name_zh']}  {speaker_of(row['quote'], said) or '（作者，或认不出）'}  {row['quote']}")
            return 0
        tried, named = refresh(conn, sources)
        print(f"看了 {tried} 条判断，{named} 条是受访的人说的" if tried else "没有要补的")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
