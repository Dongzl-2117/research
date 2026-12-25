"""业绩电话会的逐字稿：公司放在自己网站上的 PDF，转成一问一答。

财报写结果，电话会上管理层当场回答分析师为什么。稿子有公司自己记的，也有 FactSet、LSEG、标普、彭博记的，版式八九种，
写谁在说话的办法就这几样：名字单独一行（下一行是职务）、名字和职务写在一行、名字后面冒号接着说。``turns`` 照这几样认出
每一段是谁说的，``split`` 按提问的人分成一节一节，小标题用他问的那一句，读的人扫一遍就知道谈了什么。

主持人的开场（免责声明、网址、会后重播）、话务员报名字、印在每页的版权不收。英文一个字不改；PDF 里字距小的地方空格会丢
（「Q32026」），照原件的文字层补回来。
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import date
from itertools import pairwise

import pypdfium2 as pdfium

from researchlib.filings import NotWanted, pdf
from researchlib.filings.pdf import Block

SPOKEN, ASKED = "Prepared remarks", "Questions and answers"
OPERATOR = "Operator"
# 小标题里问的那一句最长这么多字母。
HEAD = 170
# 问答以前一共只说了这么几个字母的，是打招呼（「Thank you for having me.」），不单立一章。
GREETING = 200

_MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
           "november", "december")
_DAY_FIRST = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?[- ]([A-Z][a-z]{2,8})[-, ]{1,2}(20\d\d)\b")
_MONTH_FIRST = re.compile(r"\b([A-Z][A-Za-z]{2,8}) (\d{1,2})(?:st|nd|rd|th)?, ?(20\d\d)\b")

# ---- 文字层上的空格 ----------------------------------------------------------------------------

_BLANK = re.compile(r"[\s\u00ad\ufffe\ufeff\u200b]")


class _Printed:
    """各页文字层的原样。pdf 按字和字的距离补空格，小字、窄字的空格会丢；文字层里有真的空格。"""

    def __init__(self, document: pdfium.PdfDocument) -> None:
        self.pages: list[tuple[str, str, list[int]]] = []
        for index in range(len(document)):
            text = document[index].get_textpage().get_text_range()
            at = [place for place, char in enumerate(text) if not _BLANK.match(char)]
            self.pages.append((text, "".join(text[place] for place in at), at))

    def _run(self, page: int, solid: str) -> tuple[str, int]:
        """这一页上从头对得上的最长一截：（原样的文字, 对上了几个字）。名字和职务每次开口都印一遍，开头一样的有好几处，
        取对得最长的那处。"""
        if not 1 <= page <= len(self.pages):
            return "", 0
        text, joined, at = self.pages[page - 1]
        probe = solid[:24]
        start, size, here = 0, 0, joined.find(probe)
        while here >= 0 and size < len(solid):
            same = len(probe)
            while same < len(solid) and here + same < len(joined) and joined[here + same] == solid[same]:
                same += 1
            if same > size:
                start, size = here, same
            here = joined.find(probe, here + 1)
        if not size:
            return "", 0
        cut = text[at[start]:at[start + size - 1] + 1]
        # 行末的连字符留着：「long-」「term」接起来是 long-term。
        return re.sub(r"\s+", " ", re.sub(r"[\u00ad\ufffe]\s*|(?<=\w-)\s*\n\s*", "", cut.replace("\r", ""))), size

    def spaced(self, block: Block) -> str:
        """这一段照原样的空格写。对不上的（文字层的顺序不一样）用 pdf 接好的。"""
        solid = _BLANK.sub("", block.text)
        first, size = self._run(block.page, solid)
        if size == len(solid):
            return first
        if size and solid[size:] in ("Q", "A"):  # FactSet 印在行尾的记号，文字层里隔得远
            return f"{first} {solid[size:]}"
        if size:
            rest, more = self._run(max(block.last_page, block.page + 1), solid[size:])
            if size + more == len(solid):
                return f"{first} {rest}"
        return block.text


# ---- 谁在说话 ----------------------------------------------------------------------------------

_WORD = r"(?:[^\W\d_a-z][\w.’'“”\"()]*(?:-[\w.’']+)*|d[eiu]|del|la|van|von|der|bin|al)"
_NAME = rf"{_WORD}(?: {_WORD}){{0,4}}"
_ROLE = re.compile(
    r"\b(?:Chief|Officer|President|Director|Chair(?:man|woman|person)?|Analyst|Relations|Head|S?E?VP|C[EFOTI]O|Founder"
    r"|Treasurer|Counsel|Secretary|Manager|GM|Lead)\b")
# 名字单独一行的几种写法。
_WHOLE = (
    re.compile(rf"\[(?P<name>{_NAME})\]"),
    re.compile(rf"(?:(?P<side>[QA]) - )?(?P<name>{_NAME}) ?\{{BIO [^}}]*\}}"),
    re.compile(rf"(?P<name>{_NAME}) ?\((?P<firm>[^()]{{2,60}})\) ?[:：]"),
    re.compile(rf"(?P<name>{_NAME}) ?[:：]"),
)
# 名字和职务（分析师是哪家）写在一行：「Jane Doe – Example Securities」「Jane Doe, Chief Executive Officer:」。
_TITLED = re.compile(
    rf"(?P<name>{_NAME})(?:, ?| ?[-–—] ?)"
    rf"(?P<role>[^.?!]{{3,140}}(?:(?:Inc|Corp|Co|Ltd|LLC)\.)?[^.?!]{{0,60}})[:：]?")
# 反复印的整行（_Heard.lines），破折号后面写什么都算：「Jane Doe - E.F. Example - Analyst」。
_REPEATED = re.compile(rf"(?P<name>{_NAME})(?:, ?| ?[-–—] ?)(?P<role>.{{3,200}})")
# 名字后面冒号接着说：「Jane Doe: Yes. …」「Jane Doe, CFO: …」「Jane Doe (Example Bank): …」。
_INLINE = re.compile(
    rf"(?P<name>{_NAME})(?:, (?P<role>[^.?!:：]{{3,90}})| ?\((?P<firm>[^().?!:：]{{2,60}})\))? ?[:：] ?(?P<said>\S.*)",
    re.S)
# 话务员那一段的末尾粘着下一位的名字：「… Please go ahead. Jane Doe – Example Securities」。
_TAIL = re.compile(
    rf"(?s:(?P<before>.*[.?!])) (?P<name>{_WORD}(?: {_WORD}){{1,3}}) ?[–—] ?(?P<role>[^.?!]{{3,70}})")
# 名字在左边一栏折成两行，说的话在右边，转出来头一行是「JANE Thanks a lot. …」，下一行是「DOE: of data centers …」。
_LABEL_TOP = re.compile(r"(?:^|(?<=[.?!] ))([A-Z][A-Z.'’-]{2,}) (?=[A-Za-z])")
_LABEL_END = re.compile(r"(?P<name>[A-Z][A-Z.'’-]+): ?(?P<said>.*)", re.S)
# 只印名，后面没有冒号：「JANE Thanks for having me.」。名单上有这个人、反复这样印的才算（_Heard.caps）。
_LABEL_ONLY = re.compile(r"(?P<name>[A-Z][A-Z'’-]{2,}) (?P<said>[A-Z].*)", re.S)
_OPERATOR = re.compile(r"(?:\w+ )?(?:call )?(?:operator|moderator)", re.I)
_LABEL_CAPS = r"O(?:PERATOR|perator)|MODERATOR|[A-Z][A-Z.'’-]+(?: [A-Z][A-Z.'’-]+){1,3}"
_LABEL_FIRM = rf"{_NAME} ?\([^().?!:]{{2,60}}\)"
_VERSION = re.compile(r"\((?:Original|Translation|Interpreted)\)")
# 职务那一行可以拿「Corp.」收尾，别的句号说明它是一句话。
_ABBREVIATED = re.compile(r"\b(?:Inc|Corp|Co|Ltd|LLC|L\.L\.C|L\.P|Jr|Sr)\.(?: [QA])?$")
# 不是人名的小标题。
_SECTION = re.compile(
    r"presentation|participants|contents|introduction|disclaimer|safe harbor|discussion section|transcript|remarks"
    r"|highlights|update|overview|summary|outlook|earnings|results|call\b|section|q&a|questions?\b|instructions",
    re.I)
# 参加的人那几页到这里为止。
_OPENING = re.compile(r"presentation|(?:management )?discussion section|prepared remarks", re.I)
_ASKING = re.compile(r"q(?:uestions?)?\W*(?:&|and)\W*a(?:nswers?)?\b", re.I)
_TAKES_QUESTIONS = re.compile(
    r"question.and.answer|(?:first|next|last|final) question|question (?:\w+ )?(?:comes|is) from", re.I)
# 话里提到的名字。「Thanks, Ted. From Jane Doe of Example Bank」里从 Jane 起。
_SAID = (r"(?!(?:From|And|Thanks?|Our|The|This|That|Next|Here|Now|With|But|So|For|It)\b)"
         r"(?:[A-Z]\.(?: ?[A-Z]\.)?|[^\W\d_a-z][\w'’-]+)")
_SAID_NAME = rf"{_SAID}(?: (?:{_SAID}|d[eiu]|del|la|van|von|der)){{1,3}}"
# 「… from the line of Jane Doe with Example Bank. Please go ahead.」公司名到头一个小写的词为止。「The Adventures
# of …」是片名，不是人。
_FIRM = r"(?!(?:Please|Your|You|Go|And|Hi)\b)[A-Z][\w&'’-]*"
_INTRODUCED = re.compile(
    rf"(?<!\b[Tt]he )(?P<name>{_SAID_NAME}),? (?:with|from|of|at) "
    rf"(?P<firm>(?:[A-Z]\.){{0,2}} ?{_FIRM}(?: (?:(?:of|&|and(?= Co)) )?{_FIRM}){{0,5}})")
_CALLED = re.compile(
    r"\b(?:line of|comes? from|turn (?:the (?:call|conference)|it|things)? ?(?:back |over )*to|and from|hear from"
    rf"|go to) (?P<name>{_SAID_NAME})")

# ---- 不收的 ------------------------------------------------------------------------------------

_FURNITURE = re.compile(
    r"\[(?:begin |end )?video\b[^\]]*\]$|[.\s·…]+$|\([^()]*\)$|copyright\b|©|.{0,80}all rights reserved"
    r"|corrected transcript$|total pages"
    r"|1-877-factset|page \d+$|\d+$|lseg streetevents|www\.\S+$"
    r"|.{0,60}\bearnings (?:conference )?call (?:transcript )?(?:\w+ \d{1,2}, \d{4})?$", re.I)
# 页脚的注，常常夹在一句话中间，等这句话说完再放。
_NOTE = re.compile(r"[¹²³⁴⁵⁶⁷⁸⁹⁰]+ ?\w")
# 这以后全是声明：记录公司的、公司自己的前瞻性陈述。
_END = re.compile(
    r"disclaimer\b|this transcript may not be 100 percent|these materials have been prepared solely"
    r"|the information herein is based on sources|copyright © 20\d\d by s&p|definitions\b.{0,40}$"
    r"|forward.looking statements\b.{0,40}$|certain statements (?:on|in|made)\b", re.I)


@dataclass
class Turn:
    """一个人说的一截。asks 是稿子上标着他是提问的那一方。"""

    name: str
    role: str = ""
    asks: bool = False
    said: list[str] = field(default_factory=list)

    @property
    def operator(self) -> bool:
        return self.name == OPERATOR

    @property
    def staff(self) -> bool:
        return not self.asks and _ROLE.search(self.role) is not None

    @property
    def size(self) -> int:
        return sum(len(text) for text in self.said)


class _Heard:
    """先把整份扫一遍：话务员叫到了谁、话务员自己署的什么名、谁的名字后面反复跟着冒号。"""

    def __init__(self, texts: list[str]) -> None:
        self.first: dict[str, str] = {}
        self.last: dict[str, str] = {}
        whole = " ".join(texts)
        for match in (*_CALLED.finditer(whole), *_INTRODUCED.finditer(whole)):
            words = match["name"].split()
            self.first.setdefault(words[0].casefold(), match["name"])
            self.last.setdefault(_bare(words[-1]), match["name"])
        self.firms = firms = {match["firm"] for match in _INTRODUCED.finditer(whole)}
        self.at = re.compile(  # 「Jane Doe – Example Bank Hi, thanks very much. …」
            rf"(?P<name>{_NAME}) ?[-–—] ?(?P<firm>{'|'.join(map(re.escape, sorted(firms, key=len, reverse=True)))})"
            rf" (?P<said>[A-Z].*)", re.S) if firms else None
        labels = [match for text in texts if (match := _LABEL_END.fullmatch(text))]
        self.operators = {match["name"] for match in labels if _TAKES_QUESTIONS.search(match["said"])}
        before = Counter(_proper(match["name"]) for text in texts if (match := _INLINE.fullmatch(text)))
        self.often = {name for name, count in before.items() if count > 1}
        # 整行一字不差印了好几遍的，和它下面那一行：访谈里提问的人只写「Jane Doe – Example Bank」，或者只有名字。
        self.lines = {line for line, count in Counter(texts).items() if count >= 3}
        self.pairs = {pair for pair, count in Counter(pairwise(texts)).items() if count >= 3}
        # 只印名字的，职务在头几页的名单里。
        self.roles = {match["name"]: match["role"] for text in texts[:80]
                      if (match := _REPEATED.fullmatch(text)) and _is_name(match["name"])}
        starts = Counter(match["name"] for text in texts if (match := _LABEL_ONLY.fullmatch(text)))
        self.caps = {
            name: listed[0] for name, count in starts.items() if count >= 4
            and (listed := re.search(rf"\b{re.escape(name.capitalize())} {_WORD}", " ".join(texts[:80])))}

    def called(self, name: str) -> bool:
        return _bare(name.split()[-1]) in self.last

    def whole(self, name: str) -> str:
        """只印了名或者姓的（「JANE:」），写成话务员叫的全名。"""
        return self.first.get(name.casefold()) or self.last.get(_bare(name)) or _proper(name)


def _bare(word: str) -> str:
    return re.sub(r"[^\w]", "", word).casefold()


def _proper(name: str) -> str:
    """「JANE O'NEILL」写成「Jane O'Neill」；姓印了两遍的（「Jane Doe Doe」）留一遍。"""
    name = re.sub(r"(?<= )(\S+) \1$", r"\1", name.strip(" ,"))
    if not name.isupper():
        return name
    return re.sub(r"[^\W\d_]+", lambda word: word[0].capitalize() if len(word[0]) > 1 else word[0], name)


def _role(text: str) -> tuple[str, bool]:
    """职务，和是不是提问的：FactSet 在行末印一个 Q 或 A。"""
    text = re.sub(r"\s+", " ", text).strip(" ,:：")
    marked = re.fullmatch(r"(.*\S) ([QA])", text)
    if marked:
        return marked[1], marked[2] == "Q"
    return text, False


# 没记下名字的：「Unknown Analyst」。
_UNNAMED = re.compile(r"(?:unknown|unidentified) (?:analyst|participant|speaker|audience member)", re.I)


def _is_name(text: str) -> bool:
    if text.endswith(".") and not re.search(r"\b(?:[JS]r|[A-Z])\.$", text):  # 他说的一句短话：「That's China.」
        return False
    return _UNNAMED.fullmatch(text) is not None or (re.fullmatch(_NAME, text) is not None and " " in text
            and not _SECTION.search(text) and not _ROLE.search(text))


def _is_role(text: str) -> bool:
    return len(text) <= 200 and _ROLE.search(text) is not None and not re.search(r"[.?!]$", _ABBREVIATED.sub("", text))


def _header(text: str, following: str, heard: _Heard) -> tuple[Turn, bool] | None:
    """整段就是「谁在说话」那一行的：（这个人, 下一段是不是他的职务）。"""
    if len(text) > 200:
        return None
    if _OPERATOR.fullmatch(text.strip("[]:： ")):
        return Turn(OPERATOR), False
    for form in _WHOLE:
        if (match := form.fullmatch(text)) and not _ROLE.search(match["name"]) and not _SECTION.search(match["name"]):
            found = match.groupdict()
            firm = found.get("firm") or ""
            turn = Turn(_proper(match["name"]), firm, bool(firm) or found.get("side") == "Q")
            break
    else:
        if (text in heard.lines or text in heard.roles) and not _FURNITURE.match(text):
            again = _REPEATED.fullmatch(text)
            name = again["name"] if again else text
            if _is_name(name) and not (again is None and _is_role(following)):
                role, asks = _role(again["role"] if again else heard.roles.get(name, ""))
                if again is None and (text, following) in heard.pairs:
                    role = following.strip()
                return (Turn(_proper(name), role, asks or role != "" and (
                    "Analyst" in role or not _ROLE.search(role))), role == following.strip())
        titled = _TITLED.fullmatch(text)
        if titled and _is_name(titled["name"]):
            role, asks = _role(titled["role"])
            if _is_role(titled["role"]):
                return Turn(_proper(titled["name"]), role, asks or "Analyst" in role), False
            if role in heard.firms or heard.called(titled["name"]) and len(role) <= 60:
                return Turn(_proper(titled["name"]), role, True), False
        if not _is_name(text) or not _is_role(following):
            return None
        turn = Turn(_proper(text))
    if not turn.role and _is_role(following):
        turn.role, asks = _role(following)
        turn.asks = turn.asks or asks or "Analyst" in turn.role
        return turn, True
    return turn, False


def _inline(text: str, heard: _Heard) -> tuple[Turn, str] | None:
    """「Jane Doe: Yes. …」：（这个人, 冒号后面说的）。"""
    match = _INLINE.fullmatch(text)
    if match is None:
        found = heard.at.fullmatch(text) if heard.at else None
        if found and _is_name(found["name"]):
            return Turn(_proper(found["name"]), found["firm"], True), found["said"]
        if (alone := _LABEL_ONLY.fullmatch(text)) and alone["name"] in heard.caps:
            return Turn(heard.caps[alone["name"]]), alone["said"]
        return None
    name, said, (role, asks) = match["name"], match["said"], _role(match["role"] or "")
    if _OPERATOR.fullmatch(name) or name in heard.operators:
        return Turn(OPERATOR), said
    if name.isupper() and " " not in name and len(name) > 2:
        return Turn(heard.whole(name)), said
    if not _is_name(name):
        return None
    if match["firm"]:
        return Turn(_proper(name), match["firm"], True), said
    if role and not _ROLE.search(role):
        return (Turn(_proper(name), role, True), said) if heard.called(name) else None
    if not role and not name.isupper() and not heard.called(name) and _proper(name) not in heard.often:
        return None
    return Turn(_proper(name), role, asks), said


def _printed_labels(texts: list[str]) -> list[str]:
    """「Jane Doe - Example Corp - Chief Financial Officer」：单独成行的，和照头几页的名单拼出来的（名单上名字和公司中间
    没有横线）。长的在前。"""
    found = {text for text in texts if len(text) <= 200 and (match := _REPEATED.fullmatch(text))
             and _is_name(match["name"]) and _is_role(text)}
    front = next((at for at, text in enumerate(texts) if _OPENING.fullmatch(text)), 0)
    for text in texts[:front]:
        words = text.split()
        found |= {f"{' '.join(words[:size])} - {' '.join(words[size:])}" for size in (2, 3, 4)
                  if len(words) > size and _is_name(" ".join(words[:size]))}
    return sorted(found, key=len, reverse=True)


def _unglued(texts: list[tuple[bool, str]]) -> Iterator[tuple[bool, str]]:
    """名字、公司、职务占满一行的，说的话接在了同一段里，从中间分开。"""
    labels = _printed_labels([text for _head, text in texts])
    for head, text in texts:
        label = next((one for one in labels if text.startswith(f"{one} ")), "")
        said = text[len(label) + 1:]
        if label and re.match(r"[A-Z“\"\[(]", said):
            yield head, label
            text = said
        yield head, text


def _parted(texts: list[tuple[bool, str]]) -> list[tuple[bool, str]]:
    """前一位说完没换行，下一位的名字跟在同一段里的，从那里分开：「… compute partner. JANE DOE: Thank you.」"""
    texts = list(_unglued(texts))
    labels = {text[:match.start("said")].rstrip(" :：") for _head, text in texts
              if (match := _INLINE.fullmatch(text)) and _is_name(match["name"])}
    inside = re.compile(
        rf"(?<=[.?!-] )(?=(?:{'|'.join([_LABEL_CAPS, _LABEL_FIRM, *map(re.escape, sorted(labels))])}) ?[:：] )"
        rf"|(?=\b[QA] - {_NAME} ?\{{BIO)|(?<=<GO>\}}) |(?<=[.?!] )(?=\[{_NAME}\])|(?<= - Analyst) (?=[A-Z])")
    return [(head, part.strip()) for head, text in texts for part in inside.split(text)]


def _labels_joined(texts: list[tuple[bool, str]], heard: _Heard) -> list[tuple[bool, str]]:
    """左边一栏折成两行的名字接回来，见 _LABEL_TOP。"""
    out: list[tuple[bool, str]] = []
    for head, text in texts:
        end = _LABEL_END.fullmatch(text)
        top = None
        if out and end and end["name"] not in heard.operators and end["name"].casefold() not in heard.first:
            first = heard.whole(end["name"])[0]  # 话务员叫他 Tim，稿子上印 TIMOTHY
            top = next((found for found in reversed(list(_LABEL_TOP.finditer(out[-1][1])))
                        if found[1][0] == first or not heard.called(end["name"]) and not found.start()), None)
        if top is None or _INLINE.fullmatch(out[-1][1][top.start():]):
            out.append((head, text))
            continue
        before = out.pop()[1]
        if before[:top.start()].strip():
            out.append((False, before[:top.start()].strip()))
        out.append((False, f"{top[1]} {end['name']}: {before[top.end():]} {end['said']}".strip()))
    return out


# 录音放到几分几秒：「[30:54] Jane Doe: …」。
_CLOCK = re.compile(r"(?:^| )\[\d{1,2}(?::\d\d){1,2}\] ")
# 空格全丢了的一行职务：「ExecutiveVicePresident&ChiefFinancialOfficer,Example,Inc. A」。
_GLUED = re.compile(r"\S*[a-z&](?:Officer|President|Director|Analyst)\b\S*(?: [QA])?")
_SEAM = re.compile(r"(?<=[a-z,&.])(?=[A-Z])|(?<=[a-z])(?=&)")
# 这一段说完了。行末的「J.P.」后面还有 Morgan。
_DONE = re.compile(r"(?<!\bJ\.P)[.?!:;…][\"”’')\]¹²³⁴⁵⁶⁷⁸⁹⁰]*$|--$")


def turns(blocks: Iterable[tuple[bool, str]]) -> list[Turn | None]:
    """按谁在说话分开。None 是「问答从这里开始」那个标题。"""
    clean = [(head, part) for head, text in blocks for part in _CLOCK.split(re.sub(r"\s+", " ", text).strip()) if part]
    texts = _parted([(head, _SEAM.sub(" ", text) if _GLUED.fullmatch(text) else text) for head, text in clean])
    heard = _Heard([text for _head, text in texts])
    texts = _labels_joined(texts, heard)
    out: list[Turn | None] = []
    notes: list[str] = []
    at = 0
    while at < len(texts):
        head, text = texts[at]
        at += 1
        if not re.search(r"\w", text) or _FURNITURE.match(text):
            continue
        if _END.match(text) and at > len(texts) / 2:
            break
        spread = re.sub(r"(?<=\b\w) (?=\w\b)", "", text)  # 「Q U E S T I O N S」
        if _OPENING.fullmatch(spread) and None not in out:
            out.clear()
            continue
        if len(text) <= 80 and _ASKING.match(spread) and not text.endswith("."):
            if None not in out:
                out.append(None)
            continue
        following = next((later for _head, later in texts[at:at + 1]), "")
        if found := _header(text, following, heard):
            out.append(found[0])
            at += found[1]
            continue
        if found := _inline(text, heard):
            out.append(found[0])
            text = found[1]
        speaker = next((turn for turn in reversed(out) if turn), None)
        if speaker is None:
            continue
        if _VERSION.fullmatch(text) or (head and len(text) < 60 and not re.search(r"[.?!]$", text)):
            continue
        if tail := _TAIL.fullmatch(text) if speaker.operator else None:
            speaker.said.append(tail["before"])
            out.append(Turn(_proper(tail["name"]), tail["role"], True))
            continue
        if _NOTE.match(text):
            notes.append(text)
            continue
        text = _VERSION.sub("", text).strip()
        # 一段话断在行末：头一行单独成了一段，或者跨页没接上。
        if speaker.said and not _DONE.search(speaker.said[-1]):
            speaker.said[-1] += f" {text}"
        else:
            speaker.said.append(text)
        if notes and _DONE.search(speaker.said[-1]):
            speaker.said += notes
            notes = []
    # 没有「Presentation」那个标题的，正文从话务员开口，或者头一个说了一长段的人开始。
    start = next((at for at, turn in enumerate(out)
                  if turn is None or turn.operator and turn.said or turn.size > 250), 0)
    return [turn for turn in out[start:] if turn is None or turn.said]


# ---- 一问一答 ----------------------------------------------------------------------------------


@dataclass
class Exchange:
    """一位分析师问的和管理层答的。reader 是替他念问题的主持人。"""

    name: str
    firm: str
    asked: list[str]
    reader: str = ""
    answers: list[Turn] = field(default_factory=list)


@dataclass
class Call:
    """roles 是公司的人各是什么职务，稿子上印着的才有。"""

    spoken: list[Turn]
    exchanges: list[Exchange]
    roles: dict[str, str] = field(default_factory=dict)


def _askers(people: list[Turn], host: str) -> set[str]:
    """谁是来提问的：稿子上标着的；话务员叫到的；前面没讲过、一开口就问了话的（记的人会漏掉话务员那一句）。"""
    opened = next((at for at, turn in enumerate(people) if at and (
        turn.asks or turn.operator and _TAKES_QUESTIONS.search(" ".join(turn.said)))), len(people))
    staff = {turn.name for turn in people if turn.staff} | {turn.name for turn in people[:opened] if turn.size > 1000}
    out = {turn.name for turn in people if turn.asks}
    out |= {later.name for turn, later in pairwise(people) if turn.operator and not later.operator and later.asks}
    met: set[str] = set()
    for turn, later in pairwise([Turn("")] + people):
        first, _ = later.name not in met, met.add(later.name)
        if later.operator or later.name in staff | {host}:
            continue
        if turn.operator and people.index(later) > 1 or first and "?" in " ".join(later.said):
            out.add(later.name)
    return out - staff - {host}


def _host(people: list[Turn]) -> str:
    """主持的那一位：头一个开口的；头一个开口就讲了一大篇的，是漏印了主持人的名字，找喊话务员的那位。"""
    if people and people[0].size <= 5000:
        return people[0].name
    return next((turn.name for turn in people if re.search(r"\boperator\b", " ".join(turn.said), re.I)), "")


def _interviewers(people: list[Turn]) -> set[str]:
    """从头问到尾的一两个人：投行大会上的访谈，或者主持人念分析师写来的问题。拿问句收尾的话，他比别人加起来还多。"""
    asked = Counter(turn.name for turn in people if not turn.operator and turn.said[-1].rstrip("\"” ").endswith("?"))
    name, most = next(iter(asked.most_common(1)), ("", 0))
    if most >= 4 and most * 2 > asked.total():
        return {name}
    marked = Counter(turn.name for turn in people if turn.asks)
    return set(marked) if len(marked) <= 2 and marked.total() >= 4 else set()


def split(found: list[Turn | None]) -> Call:
    """分成管理层先讲的，和一位一位分析师的一问一答。"""
    people = [turn for turn in found if turn]
    if not people:
        raise NotWanted("没认出谁在说话")
    leads = _interviewers(people)
    host = "" if leads else _host([turn for turn in people if not turn.operator])
    askers = _askers(people, host) - leads
    if not leads and not askers:
        leads = {host}
    start = next((at for at, turn in enumerate(found) if turn is None or at and (turn.name in askers or (
        turn.operator and _TAKES_QUESTIONS.search(" ".join(turn.said))))), len(found))
    if leads:
        start = next((at for at, turn in enumerate(found[:start])
                      if turn and turn.name in leads and "?" in " ".join(turn.said)), start)
    before, after = [turn for turn in found[:start] if turn and not turn.operator], [t for t in found[start:] if t]
    firms = {_bare(match["name"].split()[-1]): match["firm"] for turn in after
             if turn.operator or turn.name in leads | {host} for match in _INTRODUCED.finditer(" ".join(turn.said))}
    out: list[Exchange] = []
    firm, answers_too = "", False
    for turn in after:
        if turn.operator:
            introduced = _INTRODUCED.findall(" ".join(turn.said))
            firm = introduced[0][1] if len(introduced) == 1 else ""
        elif turn.name in leads and (_worth(turn) or not out):
            read_out = _read_out(turn)
            answers_too = answers_too or any(one.answers for one in read_out)
            out += read_out
        elif turn.name in askers and not (out and out[-1].name == turn.name):
            out.append(Exchange(turn.name, _firm(turn, firms) or firm, list(turn.said)))
        elif turn.name in leads | {host} and turn.size <= 400 and not (turn.name in leads and gist(turn.said)):
            continue
        elif out:
            out[-1].answers.append(turn)
        else:  # 头一个问题没认出来，答的话也留着
            before.append(turn)
    if answers_too:
        host, out, all_read = _host(before), [], out
        for one in all_read:
            if one.name:
                out.append(_in_his_name(one))
            elif out:  # 没说是谁问的，是他接着答
                out[-1].answers += [Turn(one.reader, said=one.asked), *one.answers]
            else:  # 念头一个问题以前，他请管理层先讲几句
                before += one.answers
    spoken = [turn for turn in before if turn.name not in leads | {host}] or before[1:]
    if sum(turn.size for turn in spoken) < GREETING:
        spoken = []
    roles = {turn.name: turn.role for turn in reversed(people) if turn.role and turn.name not in askers | leads}
    return Call(_merged(spoken), [one for one in out if one.answers or gist(one.asked)], roles)


def _read_out(turn: Turn) -> list[Exchange]:
    """访谈的人问的一截，或者主持人替分析师念的写来的问题。念完自己答、答完接着念下一位的（Meta 的财务长），一位一节，
    答的算他自己说的。"""
    out: list[Exchange] = []
    asked: list[str] = []
    for text in turn.said:
        for piece in _read_next(text):
            asker = _ASKER.match(piece)
            if asker and (not out or out[-1].answers):
                out.append(Exchange(asker["name"], asker["firm"], asked + [piece], turn.name))
                asked = []
            elif not out:
                asked.append(piece)
            elif not out[-1].answers and (asker or "?" in piece):
                out[-1].asked.append(piece)
            elif out[-1].answers:
                out[-1].answers[0].said.append(piece)
            else:
                out[-1].answers.append(Turn(turn.name, turn.role, said=[piece]))
    if sum(answer.size for one in out for answer in one.answers) >= HIS_OWN:
        return out
    introduced = _INTRODUCED.search(" ".join(turn.said))
    return [Exchange(introduced["name"] if introduced else "", introduced["firm"] if introduced else "",
                     list(turn.said), turn.name)]


def _read_next(text: str) -> list[str]:
    """一段话里念到下一位分析师的地方分开。"""
    out: list[str] = []
    for sentence in _sentences(text):
        if out and not _ASKER.match(sentence):
            out[-1] += f" {sentence}"
        else:
            out.append(sentence)
    return out


def _in_his_name(one: Exchange) -> Exchange:
    """念问题的人自己也答的，问的那一段归到写问题的分析师名下，念的人报名字的那半句不要。"""
    for at, text in enumerate(one.asked):
        if asker := _ASKER.match(text):
            said = text[asker.end():].lstrip(" .,:")
            asked = [part for part in (said[:1].upper() + said[1:], *one.asked[at + 1:]) if part]
            return Exchange(one.name, one.firm, asked or one.asked, answers=one.answers)
    return one


def _worth(turn: Turn) -> bool:
    """这一问值不值得单立一节：念下一位写来的，和自己问了一件事的。顺着上一题追一句的（「How so?」）留在上一节里。"""
    asked = gist(turn.said)
    return any(map(_ASKER.match, turn.said)) or asked != "" and (_weight(asked) >= 2 or turn.size >= 300)


def _firm(turn: Turn, firms: dict[str, str]) -> str:
    role = re.sub(r"^(?:Equity )?(?:Research )?Analyst,? ?| ?[-–] ?(?:Equity |Research )*Analyst.*$", "", turn.role)
    if role.strip(" ,-–") and not _ROLE.search(role):
        return role.strip(" ,-–")
    return firms.get(_bare(turn.name.split()[-1]), "")


def _merged(found: list[Turn]) -> list[Turn]:
    """同一个人连着的几截并成一截。"""
    out: list[Turn] = []
    for turn in found:
        if out and out[-1].name == turn.name:
            out[-1].said += turn.said
        else:
            out.append(Turn(turn.name, turn.role, turn.asks, list(turn.said)))
    return out


# 小标题：他问的那一句。「U.S.」「vs.」后面不是句末；问号后面有时没有空格。
_SHORT = re.compile(r"\b(?:[A-Z]|U\.S|U\.K|E\.U|Inc|Corp|Co|Ltd|vs|Mr|Ms|Mrs|Dr|St|No|i\.e|e\.g|etc)\.$")
_LEAD = re.compile(
    r"(?:(?:and|so|but|then|maybe|i guess|i think|just|well|also|first(?:ly| of all)?|second(?:ly)?|third|now|okay|ok"
    r"|yes|yeah|hi|hey|great|thanks?|thank you|again|really|s?he asks|one is"
    r"|(?:(?:my|the|his|her|our) )?(?:first |second |other )?question (?:here )?is)\b[, :-]*)+", re.I)
_ASKS = re.compile(
    r"(?:how|what|why|when|where|which|who|whether|can|could|would|should|is|are|do|does|did|will|has|have|any)\b",
    re.I)
_WONDERS = re.compile(
    r"\b(?:wondering|curious|want(?:ed)? to|hoping|love to|talk about|help us|walk us|elaborate|share|discuss"
    r"|comment on|update us|unpack)\b", re.I)
# 不带问号、也没有上面那些词，只是提到有个问题。说了问什么的：「One question I get a lot is how …」「Similar to Jane's
# question, any timing considerations we should keep in mind」。
_QUESTION = re.compile(r"\bquestions?\b", re.I)
_QUESTION_IS = re.compile(r"\bquestions?\b[^.,?!]{0,60}? is\b", re.I)
_BY_SOMEONE = re.compile(rf"\b(?:from|by) {_SAID_NAME}")
# 散场的话：「I want to thank everybody for joining us …」。
_FAREWELL = re.compile(r"\bthank (?:you|everybody|everyone|all)\b.{0,60}\b(?:joining|time|being here|with us)\b", re.I)
_VAGUE = re.compile(
    r"\b(?:that|this|it|there|these|those|here|one|something|anything|things?|kind|sort|way|color)\b", re.I)
_PLAIN = frozenset(
    "about after again against along already although always among another anything around because become before "
    "being believe better between business called coming company consider continue could different doing during "
    "either enough every everything example expect first following general getting given giving going great having "
    "helpful hopefully however important including instead looking maybe might morning obviously other others "
    "perhaps please point potential potentially prepared pretty probably quarter question questions quick quite "
    "rather really regarding remarks right second seeing several should since something specific still stuff talked "
    "talking terms thanks their there these thing things think thinking those though thoughts through today "
    "together towards trying under understand until update using versus wanted wanting where whether which while "
    "within without wondering would years".split())


# 主持人替他念的，问题前面先说是谁问的：「A question from Jane Doe at Example Bank: “How …」。
_WHO_ASKS = r"\.?(?:,? (?:who(?:['’]s| is)? |also )?(?:asking|asked|asks?)(?: about| us)?)?[,:]*+ ?[“\"]?"
_GIVEN = re.compile(rf"(?:[^?]{{0,80}}?\b(?:from|by) )?{_INTRODUCED.pattern}{_WHO_ASKS}")
# 念写来的问题：「Our next question comes from Jane Doe at Example Bank, who asked, …」。
_ASKER = re.compile(rf"[^?]{{0,60}}?\bquestions?\b[^?]{{0,40}}?\b(?:from|by) {_INTRODUCED.pattern}{_WHO_ASKS}")
# 念的人自己答了这么多字母，才算他答的；「Ted, do you want to take that」不算。
HIS_OWN = 200
# 照着念的，前后带着引号和是谁问的：「Jane asks, “How …?”」「… in the parks?” Jane asks.」
_READ_ALOUD = re.compile(r"^[^“”?]{0,60}\basks?(?: about)?[,:]? ?“|(?<=\?)” [^“”?]{0,30}\basks\.$")
# 主持人照着念的声明，里面也有「whether」「any」，不是问题。
_LEGAL = re.compile(
    r"forward.looking statement|considered forward.looking|undertakes? no obligation|safe harbor|form 10-[kq]"
    r"|risk factors|risks and uncertainties", re.I)


def _sentences(text: str) -> list[str]:
    out: list[str] = []
    for part in re.split(r"(?<=[.?!])\s+|(?<=[?!])(?=[A-Z])", text):
        if out and _SHORT.search(out[-1]):
            out[-1] += f" {part}"
        else:
            out.append(part)
    return [part.strip() for part in out if part.strip()]


def _weight(part: str) -> float:
    """这一句单独拿出来看，有多少实在的东西：名字、数字、长一点的词多的好，「这个」「那种」多的不好。"""
    words = re.findall(r"[A-Za-z][\w'’&-]*|\$?\d[\d.,]*", part)
    score = 0.0
    for at, word in enumerate(words):
        if word.lower() in {before.lower() for before in words[:at]}:
            continue
        if not word[0].isalpha() or at and word[0].isupper() and not re.match(r"I\b", word):
            score += 1.5
        elif len(word) >= 5 and word.lower() not in _PLAIN:
            score += 1
    return score - 0.7 * len(_VAGUE.findall(part))


def _announces(part: str) -> bool:
    """只说有个问题，没说问的是什么：「We have another question from Jane Doe.」「I had a cash flow question.」"""
    word = _QUESTION.search(part)
    return word is not None and not _QUESTION_IS.search(part) and (
        word[0].endswith("s") or _BY_SOMEONE.search(part) is not None or _weight(part[word.end():]) < 2)


# 一句话是什么：问了一件事；没问，说了点实在的；只说有个问题。
_ASKED, _STATED, _ANNOUNCED = 2, 1, 0


def _ranked(asked: Iterable[str]) -> Iterator[tuple[int, float, str]]:
    """他说的每一句：（是什么, 单独拿出来有多看得懂, 去掉客套的这一句）。照着念的声明、谢谢参加、报名字的不要。"""
    for at, part in enumerate(_sentences(" ".join(asked))):
        part = _READ_ALOUD.sub("", part).strip("“”\"")
        given = _GIVEN.match(part)
        if given and len(part) - given.end() >= 25:
            part = part[given.end():].strip()
        bare = _LEAD.sub("", part, count=1) if _LEAD.match(part) else part
        if _TAKES_QUESTIONS.search(part) and _INTRODUCED.search(part) or _LEGAL.search(part) or _FAREWELL.search(part):
            continue
        asks = part.endswith("?") or _ASKS.match(bare) or _WONDERS.search(part)
        thanks = re.search(r"\bthanks?\b", part, re.I)
        what = _ASKED if asks else _ANNOUNCED if _announces(part) else _ASKED if _QUESTION.search(part) else _STATED
        if asks or not thanks:
            yield what, _weight(bare) + 3 * part.endswith("?") - max(0, len(bare) - HEAD) / 25 - 0.15 * at, bare


def _shown(found: Iterable[tuple[int, float, str]]) -> str:
    """几句里最看得懂的那一句，差不多的取前面的。"""
    best = max(found, key=lambda one: one[:2], default=(0, 0.0, ""))[2]
    best = best[:1].upper() + best[1:]
    return best if len(best) <= HEAD else re.sub(r"[\s,;:]+\S*$", "", best[:HEAD]) + " …"


def gist(asked: Iterable[str]) -> str:
    """他问的那一句。没问什么的是空的。"""
    return _shown(one for one in _ranked(asked) if one[0] != _STATED)


def _heading(turns: Iterable[Iterable[str]]) -> str:
    """小标题用的：他问的那一句，头一次开口只打了个招呼的，用他接着问的；都没有问句，用说得最实在的那一句。"""
    found = [[one for one in _ranked(said) if one[0] != _ANNOUNCED] for said in turns]
    asked = (_shown(one for one in part if one[0] == _ASKED) for part in found)
    return next((one for one in asked if " " in one), "") or _shown(
        one for part in found for one in part if one[0] == _STATED and one[1] >= 2)


def markdown(call: Call) -> str:
    return "\n\n".join(_lines(call)) + "\n"


def _lines(call: Call) -> Iterator[str]:
    met = {turn.name for turn in call.spoken}
    if call.spoken:
        yield f"## {SPOKEN}"
        for turn in call.spoken:
            yield f"### {turn.name}{f', {turn.role}' if turn.role else ''}"
            yield from turn.said
    if call.exchanges:
        yield f"## {ASKED}"
    for one in call.exchanges:
        who = f"{one.name}{f' ({one.firm})' if one.firm else ''}"
        asked = _heading([one.asked, *(turn.said for turn in one.answers if turn.name == one.name)])
        if who or asked:  # 访谈开头念声明、寒暄的那几句，不另起标题
            yield f"### {': '.join(part for part in (who, asked) if part)}"
        yield f"**{one.reader or one.name}:** {one.asked[0]}"
        yield from one.asked[1:]
        for turn in _merged(one.answers):  # 前面没介绍过的，头一次开口写上他的职务
            role = "" if turn.name in met else call.roles.get(turn.name, "")
            met.add(turn.name)
            yield f"**{turn.name}{f', {role}' if role else ''}:** {turn.said[0]}"
            yield from turn.said[1:]


# 主持人替分析师念问题的（奈飞、迪士尼），问的人只在小标题里有名字。
_OPENS = re.compile(
    r"^(?:(?P<head>#{2,3}) (?:(?P<asker>[^(:\n]{2,60}?) \([^)\n]+\): )?|\*\*(?P<name>[^*\n]+):\*\* )", re.M)


def speakers(body_md: str) -> dict[str, bool]:
    """转好的这一份里，问答时谁开过口：{名字: 是不是来提问的}。提问的是每一节头一个开口的，和小标题里写着名字、哪一家
    的。名字照正文里印的，头一次开口连着职务的（_lines），是另一个键。"""
    found: dict[str, bool] = {}
    first = False
    for one in _OPENS.finditer(body_md):
        if one["name"]:
            found[one["name"]] = first or found.get(one["name"], False)
        elif one["asker"]:
            found[one["asker"]] = True
        first = bool(one["head"])
    return found


# 「Mary Major: Can you …」。前面没介绍过的，头一次开口连着职务：「Jane Doe, Chief Financial Officer: …」。小节太短、
# 和别的并成一段的，前面多一行「Mary Major (Example Bank): 她问的那一句」。译文里冒号是全角的，后面多半不空格。
_SPEAKS = re.compile(
    r"(?P<name>(?P<bare>[^:：\n。，,?？!！]{2,40}?)(?P<role>[，,] ?[^:：\n。?？!！]{2,120}?)?)"
    r"(?: ?[(（][^)）\n]+[)）])?(?:: |： ?)")
_HOLDS_OFFICE = re.compile(
    r"官|总裁|总经理|总监|主席|董事|主管|负责人|(?i:\b(?:chief|president|officer|director|head|chair\w*)\b)")
_TALKING = re.compile("[我你他她们说讲谈问]")


def by_company(
    rows: Iterable[Mapping], asks: Mapping[str, bool], *, named: bool = False,
) -> Iterator[tuple[Mapping, list[str]]]:
    """逐字稿的各段（rows，按先后）里公司的人说的那几行：（这一段, 那几行）。一段全是别人说的就没有了。名字不带上，
    named 才留着。

    分析师、主持人问的拿掉：抄出来摆着，成了公司自己说的。他问的是什么，小标题里写着。asks 见 speakers，译文里名字译了
    的对不上，见 _translated。
    """
    heading, asking = None, False
    officers: set[str] = set()
    for row in rows:
        if row["heading"] != heading:
            heading, asking = row["heading"], False
        said = []
        for line in row["body"].split("\n"):
            if found := _SPEAKS.match(line):
                whole = line[:found.end()].rstrip()[:-1]  # 职务里自己带括号的，整个才是名字
                name = next((one for one in (whole, found["name"], found["bare"]) if one in asks), "")
                if name:
                    asking, line = asks[name], line if named else line[found.end():]
                elif row.get("lang") == "zh":
                    told = _translated(found, heading or "", asks, officers)
                    asking = asking if told is None else told
            if not asking:
                said.append(line)
        if any(said):
            yield row, said


def _translated(found: re.Match, heading: str, asks: Mapping[str, bool], officers: set[str]) -> bool | None:
    """译文里名字也译了的（「简·多伊：」），开口的是不是来提问的。没报名字的一行（「我们是这样想的：」）是 None。

    起了这一节的头的（小标题开头就是他）是来问的；报了职务的（「多伊，某某公司首席执行官：」）是公司的人，记在
    officers 里，后面只写「多伊：」。
    """
    bare, role = found["bare"], found["role"] or ""
    if _HOLDS_OFFICE.search(role) and not _TALKING.search(role):
        officers.add(bare)
        return False
    if heading.startswith(bare):
        return True
    if role:
        return None
    if bare in officers or "·" in bare:
        return False
    return next((asking for name, asking in asks.items() if bare in name.split()), None)  # 「Doe：」


def held(source) -> date | None:
    """哪天开的：头两页上写的；没写的用做成 PDF 那天，差一两天到一两周。"""
    document = pdfium.PdfDocument(source)
    try:
        front = " ".join(document[at].get_textpage().get_text_range() for at in range(min(2, len(document))))
        made = re.match(r"D:(20\d\d)(\d\d)(\d\d)", document.get_metadata_dict().get("CreationDate", ""))
    finally:
        document.close()
    for form, order in ((_DAY_FIRST, (3, 2, 1)), (_MONTH_FIRST, (3, 1, 2))):
        for match in form.finditer(front.title()):
            year, month, day = (match[place] for place in order)
            at = next((n for n, name in enumerate(_MONTHS, 1) if name.startswith(month.lower()[:3])), 0)
            try:
                return date(int(year), at, int(day))
            except ValueError:
                continue
    return date(int(made[1]), int(made[2]), int(made[3])) if made else None


def read(source) -> Call:
    """一份逐字稿 → 谁讲了什么、问了什么。"""
    filing = pdf.convert(source)
    document = pdfium.PdfDocument(source)
    try:
        printed = _Printed(document)
    finally:
        document.close()
    call = split(turns((block.kind == "h", printed.spaced(block)) for block in filing.blocks if block.kind != "t"))
    answered = sum(1 for one in call.exchanges if one.answers)
    if answered < 2 or answered * 2 < len(call.exchanges):
        raise NotWanted("没认出一问一答")
    return call


def lead(body_md: str) -> str:
    """头三个问题，不写是谁问的。"""
    asked = re.findall(r"^### (.+\?)\n\n\*\*([^*\n]+):\*\* ", body_md, re.M)
    return " ".join(head.partition("): ")[2] or head.removeprefix(f"{who}: ") if head.startswith(who) else head
                    for head, who in asked[:3])


def convert(source, url: str = "") -> tuple[str, int]:
    """一份逐字稿 → (正文, 总页数)。"""
    document = pdfium.PdfDocument(source)
    pages = len(document)
    document.close()
    return markdown(read(source)), pages
