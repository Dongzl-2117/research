"""AI 整理（搜索页上「让 AI 读完」）：从读过的原文里选出讲得最透的几处，按道理的先后排好，开头两三句直接回答。

Zhilin 12-23：「问库出来的不应该是原文结果吗 怎么变成总结了」，「你还是要给出对应的引用部分 而不是点进去一定是全文」。
所以页面上读的是作者的原话。AI 写的只有开头两三句和几个小标题，开头每一句都标着根据是下面的哪一处。

1. candidates：分批读的时候挑出来的几十条（ask_picks）整段给，前后文补长。
2. material：每条按句编号，模型交回来的是第几条、从第几句到第几句、最要紧的是哪半句（ask_style.ARRANGE）。
3. settle：原文照编号从资料里取，模型改不了一个字；取得太长太短、从「所以」「它」开头、几处重复的在这里收拾。
4. proof、corrected：请模型把排好的一页从头看一遍（ask_style.RECHECK），换掉读不懂的、跑题的。
5. trusted：开头几句拿选中的那几处核对（ask._lead_checked），对不上又改不掉的整句去掉。

编号有两种：资料的编号 n 是第几条资料；页面上的第几处从 1 数起，开头那几句标的 [3] 是第 3 处。
存在 llm_answers.stats.arranged，见 as_json；接口和 MCP 的 answer 是同样的内容排成 Markdown，标的是资料的编号。

纯文字，不连库、不调模型。
"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace

from researchlib import ask_picks, ask_quotes, ask_sources, readable
from researchlib.filings import PAGE_ROW, name_above, row
from researchlib.filings.accounts import STATEMENT
from researchlib.quote_blocks import noted

# 一处原文多少字。太短看不出在说什么，太长手机上要翻两三屏，后面的就没人读了。
CUT_LEAST = 40
CUT_MOST = 420
# 再多摆这么些字就能把话说完的，摆完。
CUT_SPARE = 60
# 财报表格的一行，抄下来有八九十个字，页面上只摆行名和几个数，占两行：按这么多字算。照抄下来的字数算，
# 开市客的利润表摆到费用就满了，读者最要看的「经营利润」在下一行（#95）。
ROW_CHARS = 40
# 从「所以」「它」开头的，最多往前带这么多句。
CARRY = 2
# 最多几组、一组几处、一共几处。说明里要的比这少，多交了也不至于排出一长串。
GROUPS = 6
EACH = 4
CUTS = 14
# 排之前过的那张单子最多留几条、一条多少字。
STEPS, STEP_CHARS = 12, 80
# 一句话至少这么多字，两处都有才算摆了两遍。短的（「为什么？」）哪里都有。
SAID_LEAST = 12
# 画线的半句最少、最多多少字。
KEY_LEAST = 6
KEY_MOST = 80
TITLE_MOST = 30
# 挑出来的几十条，自己的字占这么多，剩下的给前后文。
BODY_SHARE = 0.6
# 分批读的时候写的「它讲清楚了什么」最多给多少字，连着是为哪一样挑的。
REASON_CHARS = 90
# 请模型从头看一遍的时候，每一处前后各附几句。
AROUND = 4
# 从头看的那一步改开头，有时把编号照着各处原文前面的样子写成（10）（「讲懂贵州茅台」#162）。认不出来就是没标出处，
# 核对那一步会把这几句全去掉，开头只剩一句。
_ROUND = re.compile(r"[（(]\s?(\d{1,2})\s?[)）]")
# 从头看的那一步改的小标题，和别的一组共有的字（两个两个数）比和自己这一组多这么多个，就是写错了位（_retitled）。
ASTRAY = 3

_ORDER = re.compile(r"^(?:第?[一二三四五六七八九十\d]{1,3}[组步]?)\s*[、.．)）:：]\s*")
# 利润表上减出来的那一行。
_LEFT = re.compile(r"毛利|利润|溢利|盈利|亏损")
_EDGE = " 。，、；;：:,.#*"


@dataclass(frozen=True)
class Page:
    """一条资料连同前后文，排成页面上的几行，断成一句一句。"""

    lines: tuple[str, ...]
    units: tuple[readable.Unit, ...]

    def sentence(self, index: int) -> str:
        return self.units[index].of(self.lines).strip()

    def text(self, first: int, last: int) -> str:
        """第 first 句到第 last 句（从 0 数），原来分段的照样分段。"""
        a, b = self.units[first], self.units[last]
        pieces = [
            self.lines[number][a.start if number == a.line else 0 : b.end if number == b.line else None].strip()
            for number in range(a.line, b.line + 1)
        ]
        return "\n".join(piece for piece in pieces if piece)

    def size(self, first: int, last: int) -> int:
        """读起来有多长，按汉字算。表格的一行算 ROW_CHARS，写着为什么变的，那句话另算。"""
        lines = self.text(first, last).split("\n")
        rows = [cells if (cells := row(line)) and any(cells.names) else None for line in lines]
        told = [cells.why if cells else line for line, cells in zip(lines, rows, strict=True)]
        return readable.measure("\n".join(filter(None, told))) + ROW_CHARS * sum(map(bool, rows))

    def find(self, text: str) -> tuple[int, int] | None:
        """这几句话是第几句到第几句，不看空白和标点。找不到是 None。"""
        wanted = ask_quotes.squash(text)
        joined, starts = "", []
        for unit in self.units:
            starts.append(len(joined))
            joined += ask_quotes.squash(unit.of(self.lines))
        at = joined.find(wanted) if wanted else -1
        if at < 0:
            return None
        ends = [*starts[1:], len(joined)]
        inside = [
            index for index, (start, end) in enumerate(zip(starts, ends, strict=True))
            if start < at + len(wanted) and end > at
        ]
        return inside[0], inside[-1]


@dataclass(frozen=True)
class Cut:
    """选中的一处：第几条资料里的哪几句，画线的是哪半句，都是原文的字。原文是英文的，zh 是配的中文（ask_chinese）。"""

    n: int
    text: str
    key: str = ""
    zh: str = ""


@dataclass(frozen=True)
class Group:
    title: str
    cuts: tuple[Cut, ...]


@dataclass(frozen=True)
class Arranged:
    """排好的一页。lead 里的 [3] 是页面上的第 3 处。一处都没选的，是库里没有讲到。"""

    lead: str = ""
    groups: tuple[Group, ...] = ()

    @property
    def cuts(self) -> list[Cut]:
        return [cut for group in self.groups for cut in group.cuts]


# —— 给模型看的资料 ——


def paged(item: dict) -> Page:
    text = "\n".join(part for part in (item.get("before"), item["text"], item.get("after")) if part)
    lines = tuple(readable.tidy(text))
    return Page(lines, tuple(readable.units(lines)))


def candidates(
    notes: Sequence[str | None] | None, passages: list[dict], room: int, *,
    widen: Callable[[list[dict], int], None], by_author: bool = False,
) -> tuple[list[dict], dict[int, str]]:
    """拿来选的几十条资料，和分批读的时候记下的「它讲清楚了什么」。

    notes 是各批交回来的（ask._read_batches），挑出来的按要紧的先后放，连前后文不超过 room 个字。没分批读的全都给。
    公司自己报的账（ask_books）不用挑，一定放进去，也不补前后文。
    """
    books = [item for item in passages if item.get("books")]
    room -= sum(len(item["text"]) + ask_picks.HEAD_CHARS for item in books)
    by_number = {int(item["n"]): item for item in passages if not item.get("books")}
    if notes is None:
        order, reasons, most = list(by_number), {}, room
    else:
        readings = [picks for note in notes if note and (picks := ask_picks.parse(note, by_number))]
        meant = {number: step for note in notes if note for number, step in ask_picks.steps(note).items()}
        reasons = {
            number: f"讲「{meant[number]}」：{why}" if meant.get(number) else why
            for picks in readings for number, why in picks.items()
        }
        order = ask_picks.ranked(readings, by_number, by_author=by_author, meant=meant)
        most = room * BODY_SHARE
    chosen: list[dict] = []
    used = 0
    for number in order:
        size = len(by_number[number]["text"]) + ask_picks.HEAD_CHARS
        if used + size <= most:
            used += size
            chosen.append(by_number[number])
    widen(chosen, room - used)
    return sorted([*chosen, *books], key=lambda item: item["n"]), reasons


def credit(item: dict, borrowed: str = "") -> str:
    """谁说的、哪一天、哪一篇。borrowed：摘的几句全是他引来的，引自哪里。"""
    title = item.get("title") or ""
    parts = [ask_sources.byline(item), borrowed, item.get("date") or "", title if "《" in title else f"《{title}》"]
    # 12-23 以前存下来的回答，利润表那几条写的是 true。
    books = STATEMENT if item.get("books") is True else item.get("books")
    return " · ".join(part for part in [*parts, books] if part)


def _quoted(item: dict, page: Page, index: int) -> str:
    """第 index 句是作者引来的，写明引自哪里，不然是空串。"""
    return noted(page.lines[page.units[index].line], item.get("quoted") or ())


def name_row(item: dict, page: Page, cut: Cut) -> str:
    """摘的是公司财报里表格的几行时，它们的表名（哪一期、什么单位），照原样。别的是空的。"""
    found = page.find(cut.text) if item.get("official") else None
    at = name_above(page.lines, page.units[found[0]].line) if found else None
    return page.lines[at] if at is not None else ""


def material(items: Iterable[dict], pages: Mapping[int, Page], reasons: Mapping[int, str]) -> str:
    blocks = []
    for item in items:
        number = int(item["n"])
        head = f"[{number}] {credit(item)}" + (f" · 章节：{item['heading']}" if item.get("heading") else "")
        page = pages[number]
        why = [f"（挑它是因为：{reasons[number][:REASON_CHARS]}）"] if reasons.get(number) else []
        rows = [f"{index + 1}｜{_quoted(item, page, index)}{page.sentence(index)}" for index in range(len(page.units))]
        blocks.append("\n".join([head, *why, *rows]))
    return "\n\n".join(blocks)


# —— 模型交回来的 ——


def parse(reply: str) -> dict | None:
    """{"groups": [...], "lead": "..."}。不是这个样子的是 None。"""
    data = ask_quotes.reply_object(reply)
    return data if data is not None and isinstance(data.get("groups"), list) else None


def ticked(data: dict) -> list[str]:
    """模型排之前一步一条过的那张单子（ask_style.ARRANGE 的 steps），留着看哪一步没有、为什么没有。"""
    steps = data.get("steps")
    said = [step for step in steps if isinstance(step, str)] if isinstance(steps, list) else []
    return [step.strip()[:STEP_CHARS] for step in said[:STEPS]]


def settle(data: dict, pages: Mapping[int, Page], *, once: Mapping[int, str] | None = None) -> Arranged:
    """照编号把原文取出来。编号对不上的、和前面重复的不要，空了的组不要，开头几句的编号换成页面上的第几处。

    once 是公司自己的利润表那几条：{编号: 哪家公司的}，一家最多用一处，比两家的各摆一处。
    """
    once = once or {}
    groups: list[tuple[str, list[Cut]]] = []
    kept: list[Cut] = []
    for raw in data["groups"]:
        if not isinstance(raw, dict) or len(groups) == GROUPS:
            continue
        cuts: list[Cut] = []
        for pick in raw.get("picks") or []:
            cut = _cut(pick, pages, once) if isinstance(pick, dict) else None
            if cut is None or len(cuts) == EACH or len(kept) == CUTS or any(_same(cut, other) for other in kept):
                continue
            if cut.n in once and any(once.get(other.n) == once[cut.n] for other in kept):
                continue
            cuts.append(cut)
            kept.append(cut)
        if cuts:
            groups.append((_title(raw.get("title")), cuts))
    laid, _places = _laid(groups, pages)
    return Arranged(_lead(data.get("lead"), [cut for group in laid for cut in group.cuts]), laid)


def _laid(
    groups: Sequence[tuple[str, Sequence[Cut]]], pages: Mapping[int, Page],
) -> tuple[tuple[Group, ...], dict[int, int]]:
    """选好的几组排上页面：一句话只摆一次，同一组里挨着的并成一处。返回 (几组, {选的时候是第几处: 页面上是第几处})。"""
    cuts = [cut for _title, group in groups for cut in group]
    # 从后往前收：后面的让给先读到的；后面那处画线的就是这一句，才从前面那处去掉。
    for at in reversed(range(len(cuts))):
        cuts[at] = _unsaid(cuts[at], pages[cuts[at].n], [*cuts[:at], *cuts[at + 1 :]])
    out: list[Group] = []
    places: dict[int, int] = {}
    at = shown = 0
    for title, group in groups:
        joined = _joined(cuts[at : at + len(group)], pages)
        for _cut, homes in joined:
            shown += 1
            places.update({at + home + 1: shown for home in homes})
        out.append(Group(title, tuple(cut for cut, _homes in joined)))
        at += len(group)
    return tuple(out), places


def _unsaid(cut: Cut, page: Page, others: Iterable[Cut]) -> Cut:
    """开头、结尾几句别的地方已经摆着的，这里不摆：一篇切成的前后两段重着几句，各选一处，同一句话要读两遍（#110）。
    去掉以后剩得太短的、画线的半句没了的，照旧。
    """
    said = [ask_quotes.squash(other.text) for other in others]
    found = page.find(cut.text) if said else None
    if found is None:
        return cut
    first, last = found

    def told(index: int) -> bool:
        words = ask_quotes.squash(page.sentence(index))
        return len(words) >= SAID_LEAST and any(words in text for text in said)

    while first < last and told(first):
        first += 1
    while first < last and told(last):
        last -= 1
    text = page.text(first, last)
    if (first, last) == found or page.size(first, last) < CUT_LEAST or cut.key not in text:
        return cut
    return replace(cut, text=text)


def _joined(cuts: Sequence[Cut], pages: Mapping[int, Page]) -> list[tuple[Cut, list[int]]]:
    """同一组里，同一条资料挨着的、重了几句的几处并成一处：分开摆，重的那几句读者要读两遍（#109）。
    返回 [(并好的, 它是原来的哪几处)]，从 0 数。
    """
    out: list[tuple[Cut, list[int]]] = []
    for at, cut in enumerate(cuts):
        page = pages[cut.n]
        here = page.find(cut.text)
        for index, (other, homes) in enumerate(out):
            there = page.find(other.text) if here and other.n == cut.n else None
            if there and here[0] <= there[1] + 1 and there[0] <= here[1] + 1:
                text = page.text(min(here[0], there[0]), max(here[1], there[1]))
                out[index] = Cut(cut.n, text, other.key or cut.key), [*homes, at]
                break
        else:
            out.append((cut, [at]))
    return out


def _number(value) -> int | None:
    found = re.search(r"\d{1,4}", str(value)) if value is not None and not isinstance(value, bool) else None
    return int(found[0]) if found else None


def _cut(pick: dict, pages: Mapping[int, Page], books: Collection[int] = (), *, was: str = "") -> Cut | None:
    """was 是这一处原来画的半句：改了起止、没说改画哪里的，还在里面就接着画它。"""
    number = _number(pick.get("n"))
    page = pages.get(number)
    if page is None or not page.units:
        return None
    first = _number(pick.get("from")) or 1
    last = _number(pick.get("to")) or first
    first, last = min(first, last), max(first, last)
    if first > len(page.units):
        return None
    key = str(pick.get("key") or "")
    first, last = _counted(page, first - 1, min(last, len(page.units)) - 1, key)
    if number in books:
        first, last = _summed(page, first, last)
    return _fitted(number, page, first, last, key or was)


def _counted(page: Page, first: int, last: int, key: str) -> tuple[int, int]:
    """画线的半句是从选中的几句里抄的，不在里面就是编号数错了：差一两句的连它一起摆，差得远的从它那一句摆起。
    #121 选茅台的一处，「到第几句」少数了两句，讲原因的那句没摆上，停在了「2、……；」。
    """
    words = ask_quotes.squash(key)
    found = page.find(key) if len(words) >= KEY_LEAST else None
    if found is None or words in ask_quotes.squash(page.text(first, last)):
        return first, last
    apart = max(found[0] - last, first - found[1]) - 1
    return (min(first, found[0]), max(last, found[1])) if apart <= CARRY else found


def _summed(page: Page, first: int, last: int) -> tuple[int, int]:
    """公司自己的利润表：从收入那一行起，摆到减出来的利润为止。只摆收入、不摆剩下多少的，读者算不出钱从哪里来。"""
    def sums(index: int) -> bool:
        cells = row(page.sentence(index))
        return cells is not None and bool(cells.values) and _LEFT.search(cells.label) is not None

    if not any(map(sums, range(first, last + 1))):
        found = next(filter(sums, range(last + 1, len(page.units))), None)
        if found is not None and page.size(first, found) <= CUT_MOST:
            last = found
    while first and row(page.sentence(first - 1)) and page.size(first - 1, last) <= CUT_MOST:
        first -= 1
    return first, last


def _fitted(number: int, page: Page, first: int, last: int, key: str) -> Cut:
    """从第 first 句到第 last 句（从 0 数）。太长的从两头去，留着画线的那半句；太短的往外带；话没说完的补完整。"""
    count = len(page.units)
    marked = page.find(key) or (first, first)
    if not first <= marked[0] <= marked[1] <= last:
        marked = (first, first)
    while page.size(first, last) > CUT_MOST and last > marked[1]:
        last -= 1
    while page.size(first, last) > CUT_MOST and first < marked[0]:
        first += 1
    for _ in range(CARRY):
        if not first or not _hangs(page, first) or page.size(first - 1, last) > CUT_MOST:
            break
        if _stray(page, first - 1):
            break
        first -= 1
    if first and _hangs(page, first) and not _stray(page, first - 1):
        # 前面的带不下：从后面读得通的那一句起，画线的那半句留着。
        first = next((at for at in range(first + 1, marked[0] + 1) if not _hangs(page, at)), first)
    while page.size(first, last) < CUT_LEAST and last + 1 < count:
        last += 1
    while page.size(first, last) < CUT_LEAST and first:
        first -= 1
    # 停在话说完的地方：往后够得着就补完整，够不着就退回来，画线的那半句留着。
    after = (at for at in range(last, count) if not _open(page, at))
    stop = next(after, None)
    if stop is not None and page.size(first, stop) <= CUT_MOST + CUT_SPARE:
        last = stop
    else:
        last = next((at for at in range(last - 1, marked[1] - 1, -1) if not _open(page, at)), last)
    # 「他们是这样做的：」下面没有了、带不下的，这一句也不摆。
    while last > marked[1] and readable.announces(page.sentence(last)):
        last -= 1
    # 引的是别人的话，下面署着「——巴菲特」：署名一起摆，不然读者当成文章作者自己说的。
    by = readable.signature([page.sentence(at) for at in range(count)], last)
    if by and page.size(first, by) <= CUT_MOST + CUT_SPARE:
        last = by
    text = page.text(first, last)
    return Cut(number, text, _key(text, key))


def _hangs(page: Page, index: int) -> bool:
    """从这一句开始摆，看不懂在说谁：接着上一句说的，或者长句子断开的后半截。"""
    return readable.leans(page.sentence(index)) or _unfinished(page, index - 1)


def _stray(page: Page, index: int) -> bool:
    """括号里贴的别的文章的标题，只剩后半个括号：「（参考：」在上一行，这一行是标题和「）」。

    往前带到它，这一处就从一个不相干的标题开头：美团和京东放在一起比 #180 摆成了「暴涨100%的顺丰同城：……）。」。
    """
    line = page.sentence(index)
    return any(line.count(close) > line.count(left) for left, close in ("（）", "()"))


def _open(page: Page, index: int) -> bool:
    """停在这一句，话还没说完。"""
    return index + 1 < len(page.units) and _unfinished(page, index) or readable.announces(page.sentence(index))


def _unfinished(page: Page, index: int) -> bool:
    """长句子在逗号、分号处断开的，后面还有半截。后面另起一条（「3.靠会员费赚钱……」）的，这一条说完了。"""
    here, following = page.units[index], page.units[index + 1]
    if here.line != following.line or readable.finished(page.sentence(index)):
        return False
    return not readable.counted(page.sentence(index + 1))


def _key(text: str, key: str) -> str:
    """画线的半句，换成原文的字。不在选中的几句里的不画，太长的截到前面几小句。"""
    for line in text.split("\n"):
        found = ask_quotes.span(key, line)
        if found is None:
            continue
        start, end = found
        if end - start > KEY_MOST:
            stops = [match.end() - 1 for match in re.finditer(r"[，,；;：:。！？]", line[start : start + KEY_MOST])]
            end = start + (stops[-1] if stops else KEY_MOST)
        exact = line[start:end]
        return exact if len(ask_quotes.squash(exact)) >= KEY_LEAST else ""
    return ""


def _same(one: Cut, two: Cut) -> bool:
    return readable.alike(one.text, two.text)


def _title(value) -> str:
    text = _ORDER.sub("", ask_quotes.plain(ask_quotes.normalize(" ".join(str(value or "").split()))))
    return text.strip(_EDGE)[:TITLE_MOST]


def _lead(value, cuts: Sequence[Cut]) -> str:
    """开头几句，[资料的编号] 换成 [页面上的第几处]。没选中的那几条的编号去掉。"""
    text = "".join(map(str, value)) if isinstance(value, list) else str(value or "")
    line = " ".join(ask_quotes.normalize(text).split())

    def renamed(sentence: str) -> str:
        words = ask_quotes.plain(sentence)

        def swap(match: re.Match) -> str:
            homes = [at for at, cut in enumerate(cuts, start=1) if match["n"] and cut.n == int(match["n"])]
            return f"[{max(homes, key=lambda at: _shared(words, cuts[at - 1].text))}]" if homes else ""

        return _once(ask_quotes.MARK.sub(swap, sentence))

    return "".join(renamed(line[start:end]) for start, end in ask_quotes.sentences(line))


def _once(sentence: str) -> str:
    """一句里同一个编号只标一次，留最后一处。"""
    marks = ask_quotes.marks(sentence)
    for at, match in reversed(list(enumerate(marks))):
        if any(later["n"] == match["n"] for later in marks[at + 1 :]):
            sentence = sentence[: match.start()] + sentence[match.end() :]
    return sentence


def _shared(one: str, two: str) -> int:
    pairs = [{text[i : i + 2] for i in range(len(text) - 1)} for text in map(ask_quotes.squash, (one, two))]
    return len(pairs[0] & pairs[1])


# —— 从头看一遍 ——


def proof(arranged: Arranged, items: Mapping[int, dict], pages: Mapping[int, Page]) -> str:
    """排好的一页给模型看：开头一句一行、小标题、每一处连同前后几句，选中的句子前面有「●」，画线的是哪半句写在下面。"""
    told = [f"{number}｜{sentence}" for number, sentence in _sentences(arranged.lead).items()]
    out = ["\n".join(["开头", *(told or ["（没写）"])])]
    at = 0
    for index, group in enumerate(arranged.groups, start=1):
        out.append(f"小标题 {index}：{group.title or '（没写）'}")
        for cut in group.cuts:
            at += 1
            page = pages[cut.n]
            first, last = page.find(cut.text) or (0, len(page.units) - 1)
            rows = [
                f"{'●' if first <= number <= last else '　'}{number + 1}｜"
                f"{_quoted(items[cut.n], page, number)}{page.sentence(number)}"
                for number in range(max(0, first - AROUND), min(len(page.units), last + AROUND + 1))
            ]
            named = name_row(items[cut.n], page, cut)
            marked = [f"画线：{cut.key}"] if cut.key else []
            out.append("\n".join([f"（{at}）{credit(items[cut.n])}{named}", *rows, *marked]))
    return "\n\n".join(out)


def corrected(
    arranged: Arranged, reply: str, pages: Mapping[int, Page], *, books: Collection[int] = (),
) -> tuple[Arranged, dict] | None:
    """照看完交回来的改（ask_style.RECHECK 末尾那几样），返回 (改好的, 改了哪几样)。不是 JSON 的是 None。

    每一处都说不该放的不照做：那等于一页都没有了。换起止只许往两头多带、少带几句，换成一句都不重的另一处不照做：
    「讲懂开市客」#97 把「一年周转 12 次就能赚 1 块 2」那笔账换成了光说周转 12 次的两句。
    books 是公司自己的利润表那几条，和 settle 一样取到利润那一行。
    """
    data = ask_quotes.reply_object(reply)
    if data is None:
        return None
    told = {name: value if isinstance(value := data.get(name), dict) else {} for name in ("titles", "cuts", "drop")}
    log: dict = {}
    dropped = {number: str(why)[:200] for key, why in told["drop"].items() if (number := _number(key))}
    if len(dropped) >= len(arranged.cuts):
        dropped = {}
    titles = _retitled(arranged, told["titles"], log)
    groups: list[tuple[str, list[Cut]]] = []
    numbers: list[int] = []
    kept: list[Cut] = []
    at = 0
    for index, group in enumerate(arranged.groups, start=1):
        cuts = []
        for cut in group.cuts:
            at += 1
            if at in dropped:
                log.setdefault("drop", []).append({"n": cut.n, "text": cut.text[:80], "why": dropped[at]})
                continue
            wanted = told["cuts"].get(str(at))
            if isinstance(wanted, dict):
                cut = _recut(cut, wanted, pages, books, kept, log)
            cuts.append(cut)
            numbers.append(at)
            kept.append(cut)
        if index in titles:
            log.setdefault("titles", []).append({"was": group.title, **titles[index]})
        if cuts:
            groups.append((titles[index]["now"] if index in titles else group.title, cuts))
    laid, places = _laid(groups, pages)
    lead, why = _lead_changed(arranged.lead, data.get("lead"), len(arranged.cuts))
    if lead != arranged.lead:
        log["lead"] = {"was": arranged.lead, "now": lead, "why": why}
    return Arranged(_moved(lead, {numbers[at - 1]: shown for at, shown in places.items()}), laid), log


def _retitled(arranged: Arranged, told: dict, log: dict) -> dict[int, dict]:
    """改了的小标题：第几组 → {"now": 新的, "why": 为什么}。

    有一个说的是别的一组的事，这几个就是一起写错了位，都不照改。「讲懂贵州茅台」#160 把第 2 到第 5 组的各写成了
    前一组的，「高端白酒不打价格战」摆到了讲茅台替人表达尊重的那几段上面，原来的四个倒都是对的。
    和自己原来那一个最像的，是把它改准了：看法怎么变（#163）前后几组讲的都是「IP 会过气」，字面上和哪组都沾。
    """
    texts = ["".join(cut.text for cut in group.cuts) for group in arranged.groups]
    out = {}
    for index, group in enumerate(arranged.groups, start=1):
        said = told.get(str(index))
        said, why = (said.get("now"), str(said.get("why") or "")[:200]) if isinstance(said, dict) else (said, "")
        title = _title(said)
        if title and title != group.title:
            out[index] = {"now": title, "why": why}
    for index, change in out.items():
        shared = [_shared(change["now"], text) for text in texts]
        like = [_shared(change["now"], group.title) for group in arranged.groups]
        mended = like[index - 1] > max((n for at, n in enumerate(like, start=1) if at != index), default=0)
        if max(shared) >= shared[index - 1] + ASTRAY and not mended:
            log["astray"] = [change["now"] for change in out.values()]
            return {}
    return out


def _recut(
    cut: Cut, wanted: dict, pages: Mapping[int, Page], books: Collection[int], kept: Sequence[Cut], log: dict,
) -> Cut:
    """这一处照着改起止、改画线的半句。换成了另一处的、和前面重复的、画的不是这几句里的字，照旧。"""
    why, was = str(wanted.get("why") or "")[:200], cut
    if "from" in wanted or "to" in wanted:
        first, last = pages[cut.n].find(cut.text) or (0, 0)
        moved = _cut({"from": first + 1, "to": last + 1, **wanted, "n": cut.n}, pages, books, was=cut.key)
        if (
            moved is not None and moved.text != cut.text and _overlap(pages[cut.n], moved, cut)
            and not any(_same(moved, other) for other in kept)
        ):
            log.setdefault("cuts", []).append(
                {"n": cut.n, "was": cut.text[:80], "now": moved.text[:80], "why": why})
            cut = moved
    if key := _key(cut.text, str(wanted.get("key") or "")):
        cut = replace(cut, key=key)
    if cut.key != was.key:
        log.setdefault("keys", []).append({"n": cut.n, "was": was.key, "now": cut.key, "why": why})
    return cut


def _sentences(lead: str) -> dict[int, str]:
    """开头的第几句 → 那一句，连着它的编号。"""
    return {at: lead[start:end] for at, (start, end) in enumerate(ask_quotes.sentences(lead), start=1)}


def _lead_changed(lead: str, told: object, cuts: int) -> tuple[str, list[str]]:
    """开头照着改，返回 (改好的, 每一句为什么改)。told 是 {第几句: {"why": 哪里不对, "now": 改好的}}：没写到的照旧，
    now 空着的去掉，比原来多的接在后面，改得一句不剩的不照做。没照格式、整段重写一遍的也认。cuts 是页面上一共几处。"""
    def tidy(text: str) -> str:
        text = _ROUND.sub(lambda mark: f"[{int(mark[1])}]" if 0 < int(mark[1]) <= cuts else mark[0], text)
        return " ".join(ask_quotes.normalize(text).split())

    if isinstance(told, str):
        return tidy(told) or lead, []
    parts, reasons = _sentences(lead), []
    for key, value in told.items() if isinstance(told, dict) else ():
        number, now = _number(key), value.get("now") if isinstance(value, dict) else value
        if number and isinstance(now, str):
            parts[number] = tidy(now)
            reasons.append(str(value.get("why") or "")[:200] if isinstance(value, dict) else "")
    return ("".join(parts[at] for at in sorted(parts)) or lead, reasons) if reasons else (lead, [])


def _overlap(page: Page, one: Cut, other: Cut) -> bool:
    """两处有没有一句是重的。"""
    (first, last), (start, end) = (page.find(cut.text) or (0, len(page.units)) for cut in (one, other))
    return first <= end and start <= last


def _moved(lead: str, places: Mapping[int, int]) -> str:
    """去掉了、并起来了几处以后，开头那几句里的编号跟着变；标的那处去掉了的，编号也去掉。"""
    def swap(match: re.Match) -> str:
        at = places.get(int(match["n"])) if match["n"] else None
        return f"[{at}]" if at else ""

    moved = ask_quotes.MARK.sub(swap, lead)
    return "".join(_once(moved[start:end]) for start, end in ask_quotes.sentences(moved))


# —— 开头几句拿选中的原文核对 ——


def evidence(arranged: Arranged, items: Mapping[int, dict], pages: Mapping[int, Page]) -> list[dict]:
    """选中的几处各当一条资料，编号是页面上的第几处。只有这几句，前后文不算：读者看得见的才算根据。

    公司财报的带上第几页和表名那两行，citecheck 靠它们认：没有单位，「53.2 亿美元」和「5,323」对不上。
    """
    out = []
    for at, cut in enumerate(arranged.cuts, start=1):
        item = items[cut.n]
        marked = PAGE_ROW.search(item["text"]) if item.get("official") else None
        rows = [marked[0] if marked else "", name_row(item, pages[cut.n], cut), cut.text]
        out.append({**item, "n": at, "text": "\n".join(row for row in rows if row), "before": "", "after": "",
                    "borrowed": _borrowed(item, pages[cut.n], cut)})
    return out


def _borrowed(item: dict, page: Page, cut: Cut) -> str:
    """这一处全是作者引来的话，引自哪里。开头把它写成作者说的，核对时算写错（ask_quotes._said_by_others）。"""
    found = page.find(cut.text) if item.get("quoted") else None
    said = [_quoted(item, page, at) for at in range(found[0], found[1] + 1)] if found else [""]
    return said[0].strip("〔〕") if all(said) else ""


def trusted(lead: str, left: Iterable[dict], cuts: Sequence[Cut]) -> str:
    """留下来的几句：核对没通过的（left 是 report["repair"]["left"]）去掉；漏标出处的补上最像的那一处，找不到的去掉。"""
    wrong = {item["sentence"] for item in left if item.get("wrong")}
    kept = []
    for start, end in ask_quotes.sentences(lead):
        sentence = lead[start:end]
        if ask_quotes.numbered(sentence).strip()[:200] in wrong:
            continue
        if not ask_quotes.cited(sentence):
            words = ask_quotes.plain(sentence)
            best = max(range(len(cuts)), key=lambda at: _shared(words, cuts[at].text), default=None)
            if best is None or _shared(words, cuts[best].text) < max(4, len(ask_quotes.squash(words)) // 4):
                continue
            body = sentence.rstrip("。！？!? ")
            sentence = f"{body}[{best + 1}]{sentence[len(body):]}"
        kept.append(sentence)
    return "".join(kept).strip()


# —— 存和拿 ——


def as_json(arranged: Arranged) -> dict:
    return {
        "lead": arranged.lead,
        "groups": [
            {"title": group.title, "cuts": [
                {"n": cut.n, "text": cut.text, "key": cut.key, **({"zh": cut.zh} if cut.zh else {})}
                for cut in group.cuts
            ]}
            for group in arranged.groups
        ],
    }


def from_json(data) -> Arranged | None:
    """llm_answers.stats.arranged。以前的回答没有，是 None。"""
    if not isinstance(data, dict):
        return None
    return Arranged(
        data.get("lead") or "",
        tuple(
            Group(group["title"], tuple(
                Cut(cut["n"], cut["text"], cut["key"], cut.get("zh") or "") for cut in group["cuts"]))
            for group in data.get("groups") or []
        ),
    )


def markdown(arranged: Arranged, items: Mapping[int, dict], pages: Mapping[int, Page], nothing: str) -> str:
    """接口和 MCP 看的 answer，列表里跟在题目下面的那句也从这里取。编号是资料的编号。一处都没选的是 nothing。"""
    if not arranged.groups:
        return nothing
    cuts = arranged.cuts
    places = {at: cut.n for at, cut in enumerate(cuts, start=1)}
    out = [lead] if (lead := _moved(arranged.lead, places)) else []
    for group in arranged.groups:
        if group.title:
            out.append(f"## {group.title}")
        for cut in group.cuts:
            named = name_row(items[cut.n], pages[cut.n], cut)
            told = [f"译文：{cut.zh}"] if cut.zh else []
            quoted = "\n>\n".join(
                f"> {line}" for text in [named, cut.text, *told] for line in text.split("\n") if line)
            borrowed = _borrowed(items[cut.n], pages[cut.n], cut)
            out.append(f"{quoted}\n>\n> {credit(items[cut.n], borrowed)} [{cut.n}]")
    return "\n\n".join(out)


def with_chinese(arranged: Arranged, chinese: Mapping[int, str]) -> Arranged:
    """chinese 是 {页面上第几处: 译文}，没有的照旧只摆原文。"""
    at = 0
    groups = []
    for group in arranged.groups:
        cuts = []
        for cut in group.cuts:
            at += 1
            cuts.append(replace(cut, zh=chinese.get(at, "")))
        groups.append(Group(group.title, tuple(cuts)))
    return Arranged(arranged.lead, tuple(groups))


def told(lead: str, at: int) -> str:
    """开头几句里，标着页面上第 at 处的那几句。"""
    return "".join(lead[a:b] for a, b in ask_quotes.sentences(lead) if at in ask_quotes.cited(lead[a:b]))


def laid(item: dict, cut: Cut, said: str = "") -> readable.Shown:
    """这一处排成页面上的样子：前后文先收着，画线的半句标出来。资料里找不到这几句的，只摆这几句。
    said 是开头和小标题怎么说它的，财报里的几行表格照它标出说到的那几行。"""
    page = paged(item)
    lines, found = page.lines, page.find(cut.text)
    if found is None:
        lines = tuple(cut.text.split("\n"))
        page = Page(lines, tuple(readable.units(lines)))
        found = (0, len(page.units) - 1)
    first, last = page.units[found[0]], page.units[found[1]]
    key = None
    for number in range(first.line, last.line + 1):
        low = first.start if number == first.line else 0
        high = last.end if number == last.line else len(lines[number])
        if cut.key and (spot := ask_quotes.span(cut.key, lines[number][low:high])):
            key = (number, low + spot[0], low + spot[1])
            break
    shown = readable.show(lines, first, last, key)
    return readable.pointed(readable.filed(shown), said) if item.get("official") else readable.gridded(shown)
