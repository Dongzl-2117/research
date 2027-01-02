"""从渲染后的 HTML 抽出可译段；图片/代码用占位符，译后再还原。

分段规则与 AIHOT ``editorial/translate.ts`` 的 ``segmentsOf`` 一致：``BLOCK`` 且没有
块级子节点才是叶子，否则继续访问子节点。因此带 ``<p>`` / 标题 / ``<li>`` 的
blockquote 会拆开，只有纯文本的短引用仍是一整段 blockquote。

AIHOT 的 CONTAINER 不含 ``dl``（#119 按 ``segmentsOf`` 移植；本环境没有那份
TypeScript，不另编一条 AIHOT 规则）。研究站仍把「多条或很长的定义列表引用」拆开：
叶子里有多条 ``dt`` / ``dd``，或纯文本达到 ``_DEF_DESCEND_PLAIN`` 时，继续往这些
子节点走。连续四条以上的短 ``dt``，以及只用 ``<br>`` 粘起来的长 ``dt`` / ``dd``，
再收成大约一段，避免一行一个对照，也避免一条定义仍是几万字。

普通块里用 ``<br>`` 粘起来的长文也按行切开：一个 ``<p>`` 塞几十行、原文只有一两段时，
对照页不能只出两对。切开之后按句收成叶子：一行自己已经以句号结尾就单独留下，人名、
链接文字这种半句并进后文，直到句末。不按字数把后面的短句再并进来，也不用定义列表
那条 700 字的上限从半句切开；中文更短时两边组数会岔开，对照就把整段退成一对。
软换行把句末的「).」留在单独一行时，这一行没有字母，并进相邻的句子。单独留下的话
不会送去翻译，写回把其余行换成 ``<p>`` 之后再切会被丢掉，英文比中文多一片叶子。
写回换成若干 ``<p>``（原来是列表项、引用时外壳还在），译文里不再留 ``<br>``。这样
译文没有句号、或者比英文短，也不会被重新并段，叶子数不变。短的两三行（地址、诗句、
署名）不拆，非空行不到 ``_BR_LINES_MIN`` 仍是一整段。

没有那么多 ``<br>``、但纯文本超过 ``_LEAF_SPLIT`` 且含多句的叶子（21118 的长列表项、
22195 引用里用一个 ``<br>`` 粘起来的两千字）也按句切开，写回同样换成若干 ``<p>``。
网址、小数和缩写里的句号不当成句末。单句再长也不从半句撕开。定义列表不再为了让下一条
单独成段，把前面没写完的「( example.com」切成一片。

写回必须让译文再用同一套规则切出来的叶子数等于原文。模型片段收成一个没有块级
子节点的叶子；连续 ``dt`` 里单独成段的那一条写成 ``<p>``，避免中文变短后又被按
字数重新打包。
"""

from __future__ import annotations

import difflib
import html as html_lib
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass
from html import escape

from researchlib.htmlentities import escape_stray_ampersands
from researchlib.translate.markup import PIECE, Markup, plain_markup

# AIHOT segmentsOf 的 BLOCK。h1 / h6 不在里面：不是叶子，只往下看子节点。
_BLOCK = frozenset({
    "p", "h2", "h3", "h4", "h5", "li", "blockquote",
    "figcaption", "td", "th", "dt", "dd", "caption",
})
# AIHOT 的 CONTAINER。直接子节点命中才算 hasBlockChild。dl 不在里面：
# AIHOT 会把 <blockquote><dl>…</dl></blockquote> 收成一个叶子。研究站的拆法在
# _should_open_definition，不改这条正则，短的单条定义列表仍走 AIHOT。
_CONTAINER = re.compile(
    r"^(?:p|h[2-5]|li|blockquote|figcaption|td|th|dt|dd|caption|ul|ol|table|pre|figure|div)$"
)
# 一条定义（一个 dt 加一个 dd）短过这个长度时，整段引用仍是一个叶子。
_DEF_DESCEND_PLAIN = 4_000
# 已经拆进 dt/dd 之后，单条若仍是多行 <br> 粘成的长文，再按行收成段。
_DEF_BR_PLAIN = 2_000
# 普通块（p / li / 标题 / 引用）里的 <br>：非空行到这个数才按行拆成叶子。
# 两行的地址、诗句、署名仍是一整段。门槛按行数而不是字数：中文字数只有英
# 文的三分之一上下，按字数卡会出现原文拆了、译文没拆，对照整段错开。
_BR_LINES_MIN = 3
# 连续四条以上的 dt 是粘贴被收成的「一行一条」，不是术语表。收成可读的段。
_DEF_PACK_RUN = 4
_DEF_PACK_TARGET = 700
_DEF_PACK_FLOOR = 180
_DEF_PACK_ALONE = 500
_DEF_PACK_TAIL = 120
# 纯文本超过这个长度、并且能在句末切开，才拆成多片叶子。普通两三百字的段落仍是一段。
# 900 能拆开抽验里两千字上下的列表项和引用，又不会把一句已经很长的话从中间撕开。
_LEAF_SPLIT = 900
_OVERFLOW_TAGS = frozenset({
    "p", "li", "blockquote", "dt", "dd", "td", "th", "figcaption", "caption",
})
_SENTENCE_END = (".", "?", "!", "。", "？", "！")
_SENTENCE_CLOSERS = frozenset("\"'”’)]）")
_ABBREV_TAIL = re.compile(
    r"(?:Mr|Mrs|Ms|Dr|Prof|Sr|Jr|Inc|Ltd|Co|Corp|vs|etc|Fig|Eq|St|No|U\.S|U\.K|e\.g|i\.e|a\.m|p\.m)\.$",
    re.I,
)
# 软换行拼回一句时，下一行以这些标点开头就不再插空格（「Ari Emanuel」接「. Emanuel」）。
_GLUE_PUNCT = frozenset(".,;:!?)]}。，；：！？、」』）")
# cheerio / 浏览器把这些当成空元素。<br> 若按普通开始标签加深度，后面的兄弟节点
# 会全被吞进当前块（21118 测出来只有 7 个顶层块，最后一块是整篇）。
_VOID = frozenset({
    "area", "base", "br", "col", "embed", "hr", "img", "input",
    "link", "meta", "param", "source", "track", "wbr",
})
_SKIP = frozenset({"script", "style", "pre", "code"})
_PARA_ID = re.compile(r'\bid="(p-\d+)"')
_MEDIA = re.compile(
    r"<(?:img|source|track)\b[^>]*?/?>"
    r"|<(?:picture|video)\b[^>]*>.*?</(?:picture|video)>",
    re.I | re.S,
)
_PRE_CODE = re.compile(r"<(pre|code)\b[^>]*>.*?</\1>", re.I | re.S)
_LATIN = re.compile(r"[A-Za-zÀ-ɏЀ-ӿ]")


@dataclass
class Shielded:
    html: str
    tokens: list[str]
    link_attrs: list[dict[str, str]]


def _attr_value(value: str) -> str:
    """HTMLParser 给的属性值已经还原了实体，写回去要重新转义，不然 &quot; 变回引号会把属性截断。"""
    return escape(value, quote=False).replace('"', "&quot;")


class _TopLevelCollector(Markup):
    """收集文档顶层元素的 outer HTML（markdown 渲染结果几乎都是顶层块）。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.blocks: list[str] = []
        self._depth = 0
        self._buf: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() in _VOID:
            piece = self._start(tag, attrs, close=True)
            if self._skip_depth or self._depth:
                self._buf.append(piece)
            else:
                self.blocks.append(piece)
            return
        if self._skip_depth:
            self._skip_depth += 1
            self._buf.append(self._start(tag, attrs))
            return
        if self._depth == 0 and tag.lower() in _SKIP:
            # pre/code 整块保留，不送去翻译
            self._depth = 1
            self._skip_depth = 1
            self._buf = [self._start(tag, attrs)]
            return
        if self._depth == 0:
            self._buf = [self._start(tag, attrs)]
            self._depth = 1
            return
        self._buf.append(self._start(tag, attrs))
        self._depth += 1

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        piece = self._start(tag, attrs, close=True)
        if self._depth == 0:
            self.blocks.append(piece)
        else:
            self._buf.append(piece)

    def handle_endtag(self, tag: str) -> None:
        if self._skip_depth:
            self._buf.append(f"</{tag}>")
            self._skip_depth -= 1
            if self._skip_depth == 0:
                self.blocks.append("".join(self._buf))
                self._buf = []
                self._depth = 0
            return
        if self._depth == 0:
            return
        self._buf.append(f"</{tag}>")
        self._depth -= 1
        if self._depth == 0:
            self.blocks.append("".join(self._buf))
            self._buf = []

    def handle_data(self, data: str) -> None:
        if self._depth:
            self._buf.append(data)

    def handle_entityref(self, name: str) -> None:
        if self._depth:
            self._buf.append(f"&{name};")

    def handle_charref(self, name: str) -> None:
        if self._depth:
            self._buf.append(f"&#{name};")

    @staticmethod
    def _start(tag: str, attrs: list[tuple[str, str | None]], *, close: bool = False) -> str:
        parts = [f"<{tag}"]
        for key, value in attrs:
            if value is None:
                parts.append(f" {key}")
            else:
                parts.append(f' {key}="{_attr_value(value)}"')
        parts.append(" />" if close else ">")
        return "".join(parts)


def top_level_blocks(html: str) -> list[str]:
    text = (html or "").strip()
    if not text:
        return []
    parser = _TopLevelCollector()
    parser.feed(text)
    parser.close()
    if parser._buf and parser._depth:
        parser.blocks.append("".join(parser._buf))
    return [block for block in parser.blocks if block.strip()]


@dataclass(frozen=True)
class Segment:
    """一个叶子段。anchor 是自身或最近祖先的 id="p-N"（只给对照页用）。"""

    html: str
    anchor: str | None = None


# 第几段、这一段现在的 HTML → 换成什么，None 是不换。
Rewrite = Callable[[int, str], "str | None"]


class _Tx:
    def __init__(self, data: str) -> None:
        self.data = data


class _El:
    def __init__(self, name: str, start: str, *, void: bool = False) -> None:
        self.name = name
        self.start = start
        self.void = void
        self.children: list[_El | _Tx] = []
        self.replacement: str | None = None


class _FragmentParser(Markup):
    """把片段解析成树。空元素不入栈；结束标签往上匹配，避免 <br> 把后面的兄弟吞进去。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.root = _El("", "")
        self.stack: list[_El] = [self.root]

    def feed(self, data: str) -> None:
        """写法规整的直接切成树，不一件件发事件、不拆属性：一篇长文要切一千多次。读出来的树和下面那几个函数一样。"""
        if self.rawdata or not plain_markup(data):
            super().feed(data)
            return
        stack = self.stack
        for match in PIECE.finditer(data):
            kind = match.lastindex
            if kind >= 5:
                stack[-1].children.append(_Tx(match[0]))
            elif kind == 4:
                self.handle_endtag(match[4])
            else:
                name = match[1].lower()
                node = _El(name, match[0], void=bool(match[3]) or name in _VOID)
                stack[-1].children.append(node)
                if not node.void:
                    stack.append(node)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        raw = self.get_starttag_text()
        name = tag.lower()
        node = _El(name, raw, void=name in _VOID)
        self.stack[-1].children.append(node)
        if not node.void:
            self.stack.append(node)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.stack[-1].children.append(_El(tag.lower(), self.get_starttag_text(), void=True))

    def handle_endtag(self, tag: str) -> None:
        name = tag.lower()
        if name in _VOID:
            return
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].name == name:
                del self.stack[index:]
                return

    def handle_data(self, data: str) -> None:
        if data:
            self.stack[-1].children.append(_Tx(data))

    def handle_entityref(self, name: str) -> None:
        self.stack[-1].children.append(_Tx(f"&{name};"))

    def handle_charref(self, name: str) -> None:
        self.stack[-1].children.append(_Tx(f"&#{name};"))

    def handle_comment(self, data: str) -> None:
        self.stack[-1].children.append(_Tx(f"<!--{data}-->"))


def _serialize(nodes: list[_El | _Tx]) -> str:
    parts: list[str] = []
    for node in nodes:
        if isinstance(node, _Tx):
            parts.append(node.data)
            continue
        if node.replacement is not None:
            parts.append(node.replacement)
            continue
        parts.append(node.start)
        if not node.void:
            parts.append(_serialize(node.children))
            parts.append(f"</{node.name}>")
    return "".join(parts)


def _outer(node: _El) -> str:
    if node.void:
        return node.start
    return f"{node.start}{_serialize(node.children)}</{node.name}>"


def _plain_text(node: _El) -> str:
    parts: list[str] = []

    def walk(item: _El | _Tx) -> None:
        if isinstance(item, _Tx):
            parts.append(item.data)
            return
        for child in item.children:
            walk(child)

    walk(node)
    return html_lib.unescape("".join(parts))


def _has_letter(node: _El) -> bool:
    """与 AIHOT ``/\\p{L}/u`` 一样：没有字母的段（纯数字、纯图片）不送去翻译。"""
    return any(char.isalpha() for char in _plain_text(node))


def _para_id(start: str) -> str | None:
    match = _PARA_ID.search(start or "")
    return match.group(1) if match else None


def _plain_len_node(node: _El) -> int:
    return len(" ".join(_plain_text(node).split()))


def _claim_anchor(own: str | None, chain: list[str], used: set[str]) -> str | None:
    anchor = own
    if anchor is None:
        for candidate in reversed(chain):
            if candidate and candidate not in used:
                anchor = candidate
                break
    if anchor:
        used.add(anchor)
    return anchor


def _has_dl(node: _El) -> bool:
    for child in node.children:
        if isinstance(child, _El) and (child.name == "dl" or _has_dl(child)):
            return True
    return False


def _count_def_entries(node: _El) -> tuple[int, int]:
    dt = dd = 0
    stack: list[_El] = [node]
    while stack:
        cur = stack.pop()
        if cur.name == "dt":
            dt += 1
        elif cur.name == "dd":
            dd += 1
        stack.extend(child for child in cur.children if isinstance(child, _El))
    return dt, dd


def _has_flow_block(node: _El) -> bool:
    """dl 里已经有 p / 标题 / 列表，说明上次写回把粘贴收成了段。还要能再切出来。"""
    for child in node.children:
        if not isinstance(child, _El):
            continue
        if child.name in {"p", "h2", "h3", "h4", "h5", "li", "ul", "ol", "table", "div", "figure"}:
            return True
        if _has_flow_block(child):
            return True
    return False


def _should_open_definition(node: _El) -> bool:
    """叶子里的 dl 要不要继续往下走。

    一条短定义（一个 dt 加一个 dd，纯文本不到 ``_DEF_DESCEND_PLAIN``）保持整段，
    和 AIHOT 一样。多条 dt/dd、纯文本已经很长，或里面已经是段落，就拆开。
    """
    if not _has_dl(node):
        return False
    if _has_flow_block(node):
        return True
    dt, dd = _count_def_entries(node)
    if dt >= 2 or dd >= 2:
        return True
    return _plain_len_node(node) >= _DEF_DESCEND_PLAIN


def _is_container(name: str, *, descend_dl: bool) -> bool:
    if _CONTAINER.match(name):
        return True
    # 只在「已经决定拆定义列表」的这棵子树里把 dl 当容器。全局 CONTAINER 仍不含 dl。
    return bool(descend_dl and name == "dl")


def _dot_is_internal(plain: str, index: int) -> bool:
    """句号属于小数、网址、域名或缩写，不是句末。"""
    if index < 0 or index >= len(plain) or plain[index] != ".":
        return False
    if index > 0 and plain[index - 1].isdigit() and index + 1 < len(plain) and plain[index + 1].isdigit():
        return True
    left = re.search(r"[A-Za-z0-9:/_~%-]+$", plain[max(0, index - 48) : index])
    right = re.match(r"[A-Za-z0-9/_~%-]+", plain[index + 1 : index + 16])
    if left and right:
        blob = f"{left.group(0)}.{right.group(0)}"
        if re.search(r"https?:", blob, re.I) or re.search(r"(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}", blob):
            return True
    return bool(_ABBREV_TAIL.search(plain[max(0, index - 8) : index + 1]))


def _starts_new_sentence(char: str) -> bool:
    if not char:
        return False
    if char in "\"'“‘([（" or char.isdigit():
        return True
    if "A" <= char <= "Z":
        return True
    code = ord(char)
    return 0x4E00 <= code <= 0x9FFF


def _sentence_end(text: str) -> bool:
    stripped = text.rstrip()
    if not stripped or not stripped.endswith(_SENTENCE_END):
        return False
    if stripped.endswith(".") and _dot_is_internal(stripped, len(stripped) - 1):
        return False
    return True


def _sentence_spans(plain: str) -> list[tuple[int, int]]:
    """按句末切开。切不开（没有第二句）时返回空列表。"""
    text = plain or ""
    n = len(text)
    if not text.strip():
        return []
    points: list[tuple[int, int]] = []
    index = 0
    while index < n:
        char = text[index]
        if char in _SENTENCE_END and not (char == "." and _dot_is_internal(text, index)):
            end = index + 1
            while end < n and text[end] in _SENTENCE_CLOSERS:
                end += 1
            nxt = end
            while nxt < n and text[nxt].isspace():
                nxt += 1
            cjk = char in "。？！"
            boundary = nxt >= n or (nxt > end and _starts_new_sentence(text[nxt])) or (
                cjk and nxt < n and _starts_new_sentence(text[nxt])
            )
            if boundary:
                points.append((end, nxt))
                index = nxt if nxt > index else index + 1
                continue
        index += 1
    if len(points) < 1:
        return []
    spans: list[tuple[int, int]] = []
    start = 0
    while start < n and text[start].isspace():
        start += 1
    for end, nxt in points:
        if end > start and text[start:end].strip():
            spans.append((start, end))
        start = nxt
        while start < n and text[start].isspace():
            start += 1
    if start < n and text[start:].strip():
        spans.append((start, n))
    spans = [(a, b) for a, b in spans if text[a:b].strip()]
    return spans if len(spans) >= 2 else []


def _dangling_fragment(text: str) -> bool:
    """收尾时只把域名或没有字母的半句并回上一组，不把没写完的正文并进去。"""
    stripped = (text or "").strip()
    if not stripped or _sentence_end(stripped):
        return False
    if not any(char.isalpha() for char in stripped):
        return True
    compact = re.sub(r"[\s()\[\]]+", "", stripped)
    return bool(re.fullmatch(r"(?:https?://\S+|(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,})", compact, re.I))


def _pack_fragments(
    items: list[object],
    length_of,
    *,
    floor: int | None = None,
    alone: int | None = None,
    merge_tail: bool = True,
    target: int | None = None,
) -> list[list[object]]:
    """把一行一条的碎片收成大约一段。单行已经够长就单独留下。

    ``floor`` 是句末就可以收束的最短长度，默认 ``_DEF_PACK_FLOOR``。普通块的软换行传 0：
    每到句末就收，不把后面的短句也并进来。``alone`` 是单行单独成段的长度。
    ``merge_tail`` 为假时，不把末尾的短组并回上一组。``target`` 不再从半句切开
    （那会把「( example.com」切成单独一片）；只在句末收。软换行传一个到不了的值。
    """
    floor = _DEF_PACK_FLOOR if floor is None else floor
    alone = _DEF_PACK_ALONE if alone is None else alone
    limit = _DEF_PACK_TARGET if target is None else target
    floor = min(floor, limit)
    groups: list[list[object]] = []
    buf: list[object] = []
    size = 0

    def flush() -> None:
        nonlocal size
        if not buf:
            return
        groups.append(buf[:])
        buf.clear()
        size = 0

    def plain_of(item: object) -> str:
        raw = item if isinstance(item, str) else _plain_text(item) if isinstance(item, _El) else ""
        return re.sub(r"\s+", " ", html_lib.unescape(re.sub(r"<[^>]+>", "", raw))).strip()

    for item in items:
        length = int(length_of(item))
        # 下一条已经很长时，不要把还没写完的半句（域名、未闭合的括号）先收成一片。
        if length >= alone and not buf:
            groups.append([item])
            continue
        if length >= alone and buf and _sentence_end(" ".join(plain_of(piece) for piece in buf)):
            flush()
            groups.append([item])
            continue
        buf.append(item)
        size += length + 1
        if _sentence_end(plain_of(item)) and size >= floor:
            flush()
    flush()
    if len(groups) >= 2 and _dangling_fragment(" ".join(plain_of(piece) for piece in groups[-1])):
        groups[-2].extend(groups[-1])
        groups.pop()
    if merge_tail and len(groups) >= 2:
        tail_len = sum(int(length_of(item)) for item in groups[-1]) + len(groups[-1])
        prev_len = sum(int(length_of(item)) for item in groups[-2]) + len(groups[-2])
        if tail_len < _DEF_PACK_TAIL and prev_len + tail_len <= _DEF_PACK_TARGET + 300:
            groups[-2].extend(groups[-1])
            groups.pop()
    return groups


def _html_plain_len(inner: str) -> int:
    return len(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", inner or "")).strip())


def _join_br_lines(lines: list[str]) -> str:
    """把同一句里的软换行拼回去。下一行以标点开头时不插空格。"""
    parts: list[str] = []
    for line in lines:
        if not parts:
            parts.append(line)
            continue
        plain = html_lib.unescape(re.sub(r"<[^>]+>", "", line)).lstrip()
        if plain[:1] in _GLUE_PUNCT:
            parts.append(line)
        else:
            parts.append(" ")
            parts.append(line)
    return "".join(parts)


def _pack_br_groups(lines: list[str]) -> list[list[str]]:
    """软换行按句收成组。

    复用 ``_pack_fragments``，但句末就收（``floor=0``），也不把末尾短句并进上一句，
    单行再长也不从半句前面撕开。不按 ``_DEF_PACK_TARGET``（700 字）从半句切开：
    中文更短，同一批 ``<br>`` 会切出不同的组数；切在句末标点前时，剩下的「).」
    没有字母，写回后再切会被丢掉。按 180 字再并一次也有同样的问题。
    一行自己已经是完整句子时，每行仍是一组。只剩标点的组并进相邻句子。
    """
    groups = _pack_fragments(
        lines,
        _html_plain_len,
        floor=0,
        alone=10**9,
        merge_tail=False,
        target=10**9,
    )
    return _glue_letterless_br_groups(groups)


def _glue_letterless_br_groups(groups: list[list[str]]) -> list[list[str]]:
    """没有字母的组并进相邻句子。

    上一句已经在句号处收束之后，下一行若只剩「).」，会因为自己以句号结尾再成一组。
    这组不会送去翻译。同一次写回把有字母的行换成 ``<p>`` 时，这片 ``<p>).</p>``
    留在原文里，再切段时没有字母的叶子被丢掉，英文就比中文多一片。
    前面已经有句子就并进去；开头还没有句子，就留到下一句前面。
    """
    if len(groups) < 2:
        return groups
    glued: list[list[str]] = []
    pending: list[str] = []
    for group in groups:
        if not _html_has_letter("".join(group)):
            if glued:
                glued[-1].extend(group)
            else:
                pending.extend(group)
            continue
        if pending:
            group = [*pending, *group]
            pending = []
        glued.append(list(group))
    if pending:
        if glued:
            glued[-1].extend(pending)
        else:
            glued.append(pending)
    return glued


def _br_pieces(node: _El) -> list[str] | None:
    """把 <br> 粘成的长 dt/dd 收成若干段。行数不够或不够长时返回 None，仍是一条。

    只有括号的行没有字母，不能丢掉。来源注释常被软换行拆成「example.com」「) (」
    「example.com」。丢掉「) (」再写回，原文少了括号，物化会认为分段无法保真。
    打包仍只看有字行，叶子数和已入库译文一致；切完再把括号贴回相邻行。
    若拿带括号的文本重新按句切，「(」会被当成新句，英文比译文多一片。
    """
    if _plain_len_node(node) < _DEF_BR_PLAIN:
        return None
    if not any(isinstance(child, _El) and child.name == "br" for child in node.children):
        return None
    lines: list[str] = []
    group: list[_El | _Tx] = []

    def flush_line() -> None:
        inner = _serialize(group).strip()
        group.clear()
        if inner:
            lines.append(inner)

    for child in node.children:
        if isinstance(child, _El) and child.name == "br":
            flush_line()
        else:
            group.append(child)
    flush_line()
    if len(lines) < 2:
        return None
    # 打包仍只看有字的行，条数和原先丢掉括号时一致，已入库的译文对得上。
    # 括号行记在相邻有字行上，切完再贴回去，物化才不会少字。
    metas: list[dict[str, object]] = []
    pending: list[str] = []
    for line in lines:
        if _html_has_letter(line):
            metas.append({"line": line, "prefix": pending, "suffix": []})
            pending = []
        elif metas:
            metas[-1]["suffix"].append(line)
        else:
            pending.append(line)
    if pending and metas:
        metas[-1]["suffix"].extend(pending)
    if len(metas) < 2:
        return None
    packed = _pack_fragments([str(meta["line"]) for meta in metas], _html_plain_len)
    pieces: list[str] = []
    cursor = 0
    for chunk in packed:
        if not chunk:
            continue
        group = metas[cursor:cursor + len(chunk)]
        cursor += len(chunk)
        # 先按有字行切，叶子数和旧译文一致。( 会让「。” (」被看成新句，不能拿它重新切。
        core = f"<p>{' '.join(str(meta['line']) for meta in group)}</p>"
        more = _overflow_from_html(core) if _html_plain_len(core) > _LEAF_SPLIT else None
        pieces.extend(_place_br_marks(more or [core], group))
    if len(pieces) < 2:
        return None
    return pieces


def _place_br_marks(pieces: list[str], metas: list[dict[str, object]]) -> list[str]:
    """把括号行插回已经切好的叶子，不增加叶子。"""
    placed = pieces[:]
    pi = 0
    offset = 0
    for meta in metas:
        line = str(meta["line"])
        found = None
        for index in range(pi, len(placed)):
            start = offset if index == pi else 0
            idx = placed[index].find(line, start)
            if idx != -1:
                found = (index, idx)
                break
        prefix = [part for part in meta["prefix"] if isinstance(part, str)]
        suffix = [part for part in meta["suffix"] if isinstance(part, str)]
        if found is None:
            extra = prefix + suffix
            if extra and placed:
                placed[-1] = _join_br_lines([placed[-1], _join_br_lines(extra)])
            continue
        index, idx = found
        end = idx + len(line)
        mid = line
        if prefix:
            mid = _join_br_lines([_join_br_lines(prefix), mid])
        if suffix:
            mid = _join_br_lines([mid, _join_br_lines(suffix)])
        placed[index] = placed[index][:idx] + mid + placed[index][end:]
        pi = index
        offset = idx + len(mid)
    return placed


def _br_lines(node: _El, *, minimum: int | None = None) -> list[str] | None:
    """普通块里用 ``<br>`` 粘起来的长文按行切开，返回每行的 inner HTML。

    行数不到 ``minimum``（默认 ``_BR_LINES_MIN``）时返回 None，仍是一整段（两行的地址、
    诗句、署名不拆）。切出来的行再由 ``_pack_br_groups`` 按句收成叶子。只留标点的行也留着，
    并进相邻的句子，不单独成叶。空行（连着两个 ``<br>``）不占叶子。
    """
    if not any(isinstance(child, _El) and child.name == "br" for child in node.children):
        return None
    lines: list[str] = []
    group: list[_El | _Tx] = []

    def flush() -> None:
        inner = _serialize(group).strip()
        group.clear()
        if inner:
            lines.append(inner)

    for child in node.children:
        if isinstance(child, _El) and child.name == "br":
            flush()
        else:
            group.append(child)
    flush()
    need = _BR_LINES_MIN if minimum is None else minimum
    return lines if len(lines) >= need else None


# 译文里要留下来的行内标签。块级标签不留，否则写回后再切会多出叶子，或把后文吞进去。
_INLINE = frozenset({
    "a", "abbr", "b", "bdi", "bdo", "cite", "code", "dfn", "em", "i", "mark",
    "q", "s", "small", "span", "strong", "sub", "sup", "u",
})


def _html_has_letter(html: str) -> bool:
    plain = html_lib.unescape(re.sub(r"<[^>]+>", "", html or ""))
    return any(char.isalpha() for char in plain)


def _flatten_inline(html: str, *, keep_br: bool) -> str:
    """把模型返回的片段收成行内内容。块级标签拆掉，避免再切段时条数变化。"""
    parser = _FragmentParser()
    parser.feed(html or "")
    parser.close()
    parts: list[str] = []

    def glue() -> None:
        if parts and not parts[-1].endswith((" ", ">")):
            parts.append(" ")

    def walk(nodes: list[_El | _Tx]) -> None:
        for item in nodes:
            if isinstance(item, _Tx):
                if item.data:
                    parts.append(item.data)
                continue
            if item.name == "br":
                parts.append("<br>" if keep_br else " ")
                continue
            if item.name == "img":
                parts.append(item.start)
                continue
            if item.name in _INLINE:
                start = len(parts)
                walk(item.children)
                inner = "".join(parts[start:])
                del parts[start:]
                parts.append(f"{item.start}{inner}</{item.name}>")
                continue
            glue()
            walk(item.children)
            glue()

    walk(parser.root.children)
    return re.sub(r"\s+", " ", "".join(parts)).strip()


def stable_leaf(html: str, *, tag: str, keep_br: bool = False) -> str:
    """一个闭合的叶子。没有块级子节点；会再被 ``<br>`` 拆开的位置不留 ``<br>``。"""
    name = (tag or "p").lower()
    if name not in _BLOCK:
        name = "p"
    group = re.search(r'\bdata-src-para="(\d+)"', html or "")
    attr = f' data-src-para="{group.group(1)}"' if group else ""
    return f"<{name}{attr}>{_flatten_inline(html, keep_br=keep_br)}</{name}>"


def _stable_replacement(raw: str, *, tag: str, keep_br: bool) -> str | None:
    """没有字母的写回会被切段丢掉，宁可不替换，也别少一个叶子。"""
    leaf = stable_leaf(raw, tag=tag, keep_br=keep_br)
    if not _html_has_letter(leaf):
        return None
    return leaf


def _element_children(node: _El) -> list[_El | _Tx]:
    """丢掉纯空白文本。dt 之间的换行不能把「一行一条」的粘贴拆成互不相邻。"""
    return [
        child
        for child in node.children
        if not (isinstance(child, _Tx) and not child.data.strip())
    ]


def _emit_packed_dts(
    run: list[_El],
    chain: list[str],
    used: set[str],
    out: list[Segment],
    rewrite: Rewrite | None,
    *,
    split_br: bool = True,
    split_sentences: bool = True,
) -> None:
    """连续多条短 dt 收成段。第一条换成译文，其余清空，外壳 dl 还在。"""
    groups = _pack_fragments(run, _plain_len_node)
    for group in groups:
        nodes = [node for node in group if isinstance(node, _El)]
        if len(nodes) == 1:
            before = len(out)
            _walk(
                nodes[0],
                chain,
                used,
                out,
                rewrite,
                descend_dl=True,
                split_br=split_br,
                split_sentences=split_sentences,
            )
            # 原文够长才单独成段。译文更短时若仍是 dt，这轮连续 dt 会按中文长度重新打包，
            # 叶子变少，后面的对照整段错位。只在这里确实只写出一段时改成 p。
            # <br> 拆成多段的已经各自写好，不能再并成一段。
            if rewrite is not None and len(out) == before + 1 and nodes[0].replacement is not None:
                leaf = _stable_replacement(nodes[0].replacement, tag="p", keep_br=False)
                if leaf is not None:
                    nodes[0].replacement = leaf
            continue
        inner = " ".join(piece for dt in nodes if (piece := _serialize(dt.children).strip()))
        text = html_lib.unescape(re.sub(r"<[^>]+>", "", inner))
        if not any(char.isalpha() for char in text):
            continue
        wrapped = f"<p>{inner}</p>"
        pieces = _overflow_from_html(wrapped) if split_sentences else None
        if not pieces:
            pieces = [wrapped]
        _emit_br_pieces(
            nodes[0],
            pieces,
            _para_id(nodes[0].start),
            chain,
            used,
            out,
            rewrite,
            wrap=False,
        )
        if nodes[0].replacement is not None:
            for extra in nodes[1:]:
                extra.replacement = ""


def _walk_dl(
    node: _El,
    ancestors: list[str],
    used: set[str],
    out: list[Segment],
    rewrite: Rewrite | None,
    *,
    split_br: bool = True,
    split_sentences: bool = True,
) -> None:
    own = _para_id(node.start)
    chain = [*ancestors, own] if own else ancestors
    children = _element_children(node)
    index = 0
    while index < len(children):
        child = children[index]
        if isinstance(child, _El) and child.name == "dt":
            run: list[_El] = []
            while index < len(children) and isinstance(children[index], _El) and children[index].name == "dt":
                run.append(children[index])
                index += 1
            if len(run) >= _DEF_PACK_RUN:
                _emit_packed_dts(
                    run,
                    chain,
                    used,
                    out,
                    rewrite,
                    split_br=split_br,
                    split_sentences=split_sentences,
                )
            else:
                for dt in run:
                    _walk(
                        dt,
                        chain,
                        used,
                        out,
                        rewrite,
                        descend_dl=True,
                        split_br=split_br,
                        split_sentences=split_sentences,
                    )
            continue
        if isinstance(child, _El):
            _walk(
                child,
                chain,
                used,
                out,
                rewrite,
                descend_dl=True,
                split_br=split_br,
                split_sentences=split_sentences,
            )
        index += 1


@dataclass
class _Atom:
    kind: str
    raw: str
    plain: str
    name: str


def _atoms_of(nodes: list[_El | _Tx]) -> list[_Atom]:
    atoms: list[_Atom] = []

    def walk(items: list[_El | _Tx]) -> None:
        for item in items:
            if isinstance(item, _Tx):
                atoms.append(_Atom("text", item.data, html_lib.unescape(item.data), ""))
                continue
            if item.name == "br":
                atoms.append(_Atom("br", "", " ", "br"))
                continue
            if item.void:
                atoms.append(_Atom("void", item.start, "", item.name))
                continue
            if item.name in _INLINE:
                atoms.append(_Atom("start", item.start, "", item.name))
                walk(item.children)
                atoms.append(_Atom("end", f"</{item.name}>", "", item.name))
                continue
            walk(item.children)

    walk(nodes)
    return atoms


def _render_plain_span(atoms: list[_Atom], start: int, end: int) -> str:
    """把纯文本区间 [start, end) 渲染回行内 HTML。跨过的行内标签在这一段里补齐。"""
    pos = 0
    stack: list[tuple[str, str]] = []
    out: list[str] = []
    active = False

    def close_open() -> None:
        for name, _raw in reversed(stack):
            out.append(f"</{name}>")

    for atom in atoms:
        if atom.kind == "start":
            stack.append((atom.name, atom.raw))
            if active:
                out.append(atom.raw)
            continue
        if atom.kind == "end":
            if stack and stack[-1][0] == atom.name:
                stack.pop()
            if active:
                out.append(atom.raw)
            continue
        if atom.kind == "void":
            if active:
                out.append(atom.raw)
            continue
        plen = len(atom.plain)
        left, right = pos, pos + plen
        pos = right
        if plen == 0 or right <= start or left >= end:
            continue
        if not active:
            for _name, raw in stack:
                out.append(raw)
            active = True
        lo = max(left, start) - left
        hi = min(right, end) - left
        if atom.kind == "br":
            out.append(" ")
        elif lo == 0 and hi == plen:
            out.append(atom.raw)
        else:
            out.append(escape(atom.plain[lo:hi], quote=False))
        if pos >= end:
            close_open()
            break
    return re.sub(r"\s+", " ", "".join(out)).strip()


def _html_sentence_pieces(node: _El) -> list[str] | None:
    """叶子内部按句切开，返回每一句的行内 HTML。只有一句时返回 None。"""
    atoms = _atoms_of(node.children)
    plain = "".join(atom.plain for atom in atoms)
    spans = _sentence_spans(plain)
    if len(spans) < 2:
        return None
    pieces = [_render_plain_span(atoms, start, end) for start, end in spans]
    pieces = [piece for piece in pieces if piece and _html_has_letter(piece)]
    return pieces if len(pieces) >= 2 else None


# materialize 逐项比对的资源：链接（含没有 href 的空锚点）、图片和视频、代码。
_KEPT_TAG = re.compile(r"<(?:a|img|source|track|video|code)\b[^>]*>", re.I)


def _split_keeps_content(node: _El, pieces: list[str]) -> bool:
    """切开后，字和链接、图片、代码要和整块一样（先后也一样），不一样就整块留着不切。

    按句切、按 ``<br>`` 行切、定义列表按行切都过这一道。按句切有两种会丢：句末紧跟的空锚点
    （Stratechery 访谈导出时目录锚点写成 ``[]()``）落在两句之间，哪一句都不带它；句号落在链接文字里
    （「[J. Q.] Public」），一个链接被切成两个。整篇因此过不了 materialize，译制一开始就拒收，以后也一直拒。
    能切开而不丢东西的块照旧切，所以已经入库的回执都不受影响。
    旧稿候选重排（``split_sentence_paragraphs``）不走这里，照旧。
    """
    whole = _serialize(node.children)
    joined = "".join(pieces)

    def letters(value: str) -> str:
        return re.sub(r"\s+", "", html_lib.unescape(re.sub(r"<[^>]+>", "", value)))

    return letters(whole) == letters(joined) and _KEPT_TAG.findall(whole) == _KEPT_TAG.findall(joined)


def _overflow_from_html(html: str) -> list[str] | None:
    parser = _FragmentParser()
    parser.feed(html or "")
    parser.close()
    nodes = [child for child in parser.root.children if isinstance(child, _El)]
    if len(nodes) != 1:
        return None
    return _overflow_pieces(nodes[0])


def _overflow_pieces(node: _El) -> list[str] | None:
    """超长叶子按句切开。一两处 ``<br>`` 先当段落缝；单句再长也不拆。"""
    if node.name not in _OVERFLOW_TAGS or _plain_len_node(node) <= _LEAF_SPLIT:
        return None
    lines = _br_lines(node, minimum=2)
    if lines and len(lines) < _BR_LINES_MIN:
        groups = _pack_br_groups(lines)
        pieces = [f"<p>{_join_br_lines(group)}</p>" for group in groups]
        exploded: list[str] = []
        for piece in pieces:
            more = _overflow_from_html(piece) if _html_plain_len(piece) > _LEAF_SPLIT else None
            exploded.extend(more or [piece])
        if len(exploded) >= 2 and _split_keeps_content(node, exploded):
            return exploded
    sentences = _html_sentence_pieces(node)
    if not sentences or not _split_keeps_content(node, sentences):
        return None
    return [f"<p>{piece}</p>" for piece in sentences]


def _keep_paragraph_id(node: _El) -> None:
    if node.name != "p" or not node.replacement or not node.start.startswith("<p "):
        return
    match = re.match(r"<p\b([^>]*)>", node.replacement, re.I)
    if not match:
        return
    group = re.search(r'\bdata-src-para="\d+"', match.group(1))
    extra = f" {group.group(0)}" if group and "data-src-para" not in node.start else ""
    opening = node.start[:-1] + extra + ">"
    node.replacement = opening + node.replacement[match.end():]


# 编号记在各线程自己的槽里。网页在一个进程里同时渲染好几页（FastAPI 的同步路由在线程池里跑），
# 译制 --workers 16 也是一个进程 16 个线程。以前记在模块全局变量上，别的线程切到一半清零、加一，
# 这一篇后面的 data-src-para 就跟着变，指纹和回执对不上：对照页随机退成两栏，译制写入前的复核报
# canonical-source-changed-during-request，整篇白译。
_SRC_PARA = threading.local()


def _alloc_src_para() -> str:
    """同一次按句切开的叶子共用一个编号，展示时再并回原来的段落。"""
    _SRC_PARA.seq = getattr(_SRC_PARA, "seq", 0) + 1
    return str(_SRC_PARA.seq)


def _mark_src_para(piece: str, group: str) -> str:
    if not re.match(r"<p\b", piece or "", re.I):
        return piece
    if re.search(r"\bdata-src-para=", piece, re.I):
        return piece
    return re.sub(r"^<p\b", f'<p data-src-para="{group}"', piece, count=1, flags=re.I)


def _emit_br_pieces(
    node: _El,
    pieces: list[str],
    own: str | None,
    chain: list[str],
    used: set[str],
    out: list[Segment],
    rewrite: Rewrite | None,
    *,
    wrap: bool = True,
) -> None:
    """把收好的段写回原节点。``wrap`` 为假时用这些 ``<p>`` 换掉原节点，不再套一层。"""
    first = len(out)
    for index, piece in enumerate(pieces):
        anchor = _claim_anchor(own, chain, used) if index == 0 else None
        out.append(Segment(piece, anchor))
    if rewrite is None:
        return
    parts: list[str] = []
    replaced = False
    for index, piece in enumerate(pieces):
        slot = first + index
        leaf = None
        if (written := rewrite(slot, piece)) is not None:
            leaf = _stable_replacement(written, tag="p", keep_br=False)
        if leaf is not None:
            parts.append(leaf)
            replaced = True
        else:
            parts.append(piece)
    if not replaced:
        return
    # p 自己就是叶子，换掉它，不要再包一层 p。列表项和引用把拆开的段留在原来的外壳里。
    if node.name == "p" or not wrap:
        node.replacement = "".join(parts)
    else:
        node.replacement = f"{node.start}{''.join(parts)}</{node.name}>"
    _keep_paragraph_id(node)


def _emit_br_lines(
    node: _El,
    lines: list[str],
    own: str | None,
    chain: list[str],
    used: set[str],
    out: list[Segment],
    rewrite: Rewrite | None,
) -> bool:
    """普通块里的 ``<br>`` 行按句收成叶子，写回换成若干 ``<p>``。

    一行已经是完整句子时，每句一个 ``<p>``。半句（链接文字、人名）并进后文，一组一句。
    不再用 ``<br>`` 把译文串回原来的标签：译文常常不带句号，串回去再切会被并成一段，
    叶子数就和原文对不上。列表项、引用的外壳留着，里面换成这些 ``<p>``。
    切开以后少了或多了字、链接、图片、代码时不切，返回 False，由调用方照别的办法处理这一块。
    """
    groups = _pack_br_groups(lines)
    pieces: list[str] = []
    for group in groups:
        piece = f"<p>{_join_br_lines(group)}</p>"
        # 软换行把句号留在下一行时，拼回去的一段里会有多句。超过门槛再切开。
        more = _overflow_from_html(piece) if _html_plain_len(piece) > _LEAF_SPLIT else None
        pieces.extend(more or [piece])
    if not _split_keeps_content(node, pieces):
        return False
    _emit_br_pieces(node, pieces, own, chain, used, out, rewrite)
    return True


def _walk(
    node: _El,
    ancestors: list[str],
    used: set[str],
    out: list[Segment],
    rewrite: Rewrite | None,
    *,
    descend_dl: bool = False,
    split_br: bool = True,
    split_sentences: bool = True,
) -> None:
    # pre / code 整段跳过，不译里面的字，和 AIHOT 一样。
    if node.name in {"pre", "code"}:
        return
    # dl 本身不是叶子。连续的短 dt 收成段；术语表仍是一条 dt、一条 dd。
    if node.name == "dl":
        _walk_dl(
            node,
            ancestors,
            used,
            out,
            rewrite,
            split_br=split_br,
            split_sentences=split_sentences,
        )
        return
    own = _para_id(node.start)
    chain = [*ancestors, own] if own else ancestors
    has_block_child = any(
        isinstance(child, _El) and _is_container(child.name, descend_dl=descend_dl) for child in node.children
    )
    if node.name in _BLOCK and not has_block_child:
        # 还没进入定义列表时，多条或很长的 dl 不在这里收成叶子，改从子节点往下走。
        if not descend_dl and _should_open_definition(node):
            for child in node.children:
                if isinstance(child, _El):
                    _walk(
                        child,
                        chain,
                        used,
                        out,
                        rewrite,
                        descend_dl=True,
                        split_br=split_br,
                        split_sentences=split_sentences,
                    )
            return
        # dt / dd 仍只走上面那条按长度打包的路；短定义不拆成一行一对。
        in_definition = descend_dl or node.name in {"dt", "dd"}
        # 每种切法都只在切开以后字、链接、图片、代码一样不少时才用（_split_keeps_content），
        # 否则这一块照下一种办法处理，最后整块一段。会丢东西的切法以前让整篇过不了 materialize。
        pieces = _br_pieces(node) if in_definition else None
        if pieces and _split_keeps_content(node, pieces):
            _emit_br_pieces(node, pieces, own, chain, used, out, rewrite)
            return
        # 普通块（p、列表项、引用、表格单元、标题）里用 <br> 粘起来的长文，按句收成叶子。
        lines = _br_lines(node) if split_br and not in_definition else None
        if lines and _emit_br_lines(node, lines, own, chain, used, out, rewrite):
            return
        # 没有够三行 <br>、但本身已经是多句长文的，按句切开。单句不拆。
        # 这几句标上同一个 data-src-para，对照页再并回原来的段落；<br> 粘出来的长文不标。
        if split_sentences:
            overflow = _overflow_pieces(node)
            if overflow:
                group = _alloc_src_para()
                overflow = [_mark_src_para(piece, group) for piece in overflow]
                _emit_br_pieces(node, overflow, own, chain, used, out, rewrite)
                return
        if not _has_letter(node):
            return
        anchor = _claim_anchor(own, chain, used)
        whole = _outer(node)
        out.append(Segment(whole, anchor))
        if rewrite is not None and (written := rewrite(len(out) - 1, whole)) is not None:
            # 普通段落保留 <br>。定义列表里的叶子会按 <br> 再拆，译文里的 <br> 必须拿掉。
            keep_br = not in_definition
            leaf = _stable_replacement(written, tag=node.name, keep_br=keep_br)
            if leaf is not None:
                # value/start、脚注 id 等属于源结构，模型只替换里面的文字。
                node.replacement = node.start + leaf[leaf.index(">") + 1:]
        return
    for child in node.children:
        if isinstance(child, _El):
            _walk(
                child,
                chain,
                used,
                out,
                rewrite,
                descend_dl=descend_dl,
                split_br=split_br,
                split_sentences=split_sentences,
            )


def _parse_and_walk(
    html: str,
    rewrite: Rewrite | None = None,
    *,
    split_br: bool = True,
    split_sentences: bool = True,
) -> tuple[list[Segment], str]:
    # 编号按这一次解析从 1 起算。用进程全局累加的话，同一篇长文在译前、译后各
    # materialize 一次，data-src-para 就会不同，回执指纹对不上，整篇被记成
    # canonical-source-changed，模型已经译完的字也入库不了。别的线程同时在切也一样，见 _SRC_PARA。
    _SRC_PARA.seq = 0
    parser = _FragmentParser()
    parser.feed(html or "")
    parser.close()
    found: list[Segment] = []
    for child in parser.root.children:
        if isinstance(child, _El):
            _walk(
                child,
                [],
                set(),
                found,
                rewrite,
                split_br=split_br,
                split_sentences=split_sentences,
            )
    return found, _serialize(parser.root.children)


def iter_segments(
    html: str,
    *,
    split_br: bool = True,
    split_sentences: bool = True,
) -> list[Segment]:
    """AIHOT segmentsOf：文档序的叶子段。没有字母的叶子不返回。

    ``split_br=False`` 时不再按 ``<br>`` 拆普通块：用于旧译文，那时一个段落整体一段，
    拆成行反而和译文对不上。``split_sentences=False`` 时不再把超长多句叶子按句切开，
    同样是给旧译文用的：中文还是一整段时，拆开只会让后面的对照错位。
    """
    if not (html or "").strip():
        return []
    found, _serialized = _parse_and_walk(html, split_br=split_br, split_sentences=split_sentences)
    return found


def leaf_count_problem(original_html: str, zh_html: str) -> str | None:
    """写回后再切，叶子数必须和原文一致。不一致就不能入库，对照会从差额处开始错位。"""
    en_n = len(iter_segments(original_html))
    zh_n = len(iter_segments(zh_html))
    if en_n != zh_n:
        return f"leaves {en_n} vs {zh_n}"
    return None


def segments_of(html: str, *, split_br: bool = True, split_sentences: bool = True) -> list[str]:
    """叶子段的 outer HTML。译制和对照都用这一份，不再把整段 blockquote 当一块。"""
    return [item.html for item in iter_segments(html, split_br=split_br, split_sentences=split_sentences)]


def _plain_len(html: str) -> int:
    return len(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", html or "")).strip())


def repeat_long(html: str) -> bool:
    """够长才当重复段。按可见文字计，中文不按去掉空白后的字数，避免短句被收掉。"""
    text = html_lib.unescape(re.sub(r"<[^>]+>", "", html or ""))
    return len(re.sub(r"\s+", " ", text).strip()) >= 80


def same_repeat(earlier: str, later: str) -> bool:
    """后一段是不是前一段已经出现过的正文。

    完全相同，或后一段就是前一段的开头，都算。长度接近、只有空格或个别词不同
    （0.96 以上）也算。只共享开头、后文不同的两段不算。
    """
    if not earlier or not later:
        return False
    if earlier == later or earlier.startswith(later):
        return True
    longer = max(len(earlier), len(later))
    if abs(len(earlier) - len(later)) / longer > 0.12:
        return False
    # autojunk 会把重复出现的词当成垃圾，长段只差一个词时相似度会掉到很低。
    return difflib.SequenceMatcher(None, earlier, later, autojunk=False).ratio() >= 0.96


_KEY_PARTS = re.compile(r"[0-9a-z\u4e00-\u9fff]+")


def repeat_key(html: str) -> str:
    """比较两片叶子是不是同一段正文：去标签、空白和标点。

    列表项和紧跟着的同文 ``<p>``、域名两侧多出来的空格因此相同。短标题不要拿这个当重复。
    """
    return "".join(_KEY_PARTS.findall(html_lib.unescape(re.sub(r"<[^>]+>", "", html or "")).casefold()))


def coarse_segment_reason(html: str, *, recorded_segments: int | None = None) -> str | None:
    """译文还是旧的粗分段时返回原因，否则 None。

    正确写回之后，大引用的外壳还在，但每个叶子只是一段。这里只抓两种过时结构：
    一个叶子自己仍包着很多段（没按 segmentsOf 拆开），或库里记下的段数远少于
    现在能切出的叶子。多条定义列表以前是一个叶子：叶子多出至少 40，或达到原来的三倍，
    都会抽中。按新叶子写回之后段数对齐，不会反复出现。一条短定义列表仍是一段，不抽。
    """
    text = html or ""
    if not text.strip():
        return None
    leaves = segments_of(text)
    lengths = [_plain_len(leaf) for leaf in leaves]
    total = sum(lengths)
    for leaf, length in zip(leaves, lengths, strict=True):
        inner = len(re.findall(r"<(?:p|h[1-6]|li)\b", leaf, re.I))
        dominates = total > 0 and length >= 8_000 and length / total >= 0.5
        if inner >= 8 or (dominates and inner >= 4):
            return "giant-leaf"
    # 段数比的是块级叶子，不含普通段落里按 <br> 拆出来的行：旧译文本来就是一个整段
    # 一段，行数对得上就能并排，不该只因为拆了行就抽出来重译。
    blocks = len(segments_of(text, split_br=False, split_sentences=False))
    if recorded_segments is not None and recorded_segments > 0 and blocks >= 12:
        grew = blocks - recorded_segments
        # 三倍是旧的大引用。定义列表收成段之后增长没那么陡，多出 40 段也是旧切分。
        if grew >= 15 and (recorded_segments * 3 < blocks or grew >= 40):
            return "segments-below-leaves"
    return None


def splice_segments(html: str, replacements: dict[int, str]) -> str:
    """按 segments_of 的下标，把译文写回原来的叶子，外层 blockquote / 列表 / 表格不动。"""
    if not html:
        return ""
    return rewrite_segments(html, lambda index, _own: replacements.get(index))[1]


def rewrite_segments(html: str, rewrite: Rewrite) -> tuple[list[Segment], str]:
    """切段的同时写回：（叶子段, 写回以后的 HTML）。只读一遍，不用先切一遍数出有几段。"""
    return _parse_and_walk(html, rewrite)


def leaves_under(node: _El) -> int:
    """已经读成树的一块里有几个叶子段，和把它写成 HTML 再切一遍数出来的一样。"""
    _SRC_PARA.seq = 0
    found: list[Segment] = []
    _walk(node, [], set(), found, None)
    return len(found)


def split_sentence_paragraphs(html: str) -> str:
    """供旧稿候选重排使用；调用方必须核对有序唯一锚点，不能仅凭句数配对。"""
    parser = _FragmentParser()
    parser.feed(html)
    parser.close()

    def walk(node: _El):
        if node.name in {"pre", "code"}:
            return
        if node.name == "p":
            pieces = _html_sentence_pieces(node)
            if pieces:
                later = re.sub(r'''\s+id=["'][^"']*["']''', "", node.start)
                node.replacement = "".join(
                    (node.start if index == 0 else later) + piece + "</p>"
                    for index, piece in enumerate(pieces)
                )
                return
        for child in node.children:
            if isinstance(child, _El):
                walk(child)

    walk(parser.root)
    return _serialize(parser.root.children)


def translatable_blocks(html: str) -> list[tuple[int, str]]:
    """返回 (segments_of 下标, 段 HTML)。跳过无拉丁字母的段（纯中文/符号/图）。"""
    out: list[tuple[int, str]] = []
    for index, segment in enumerate(iter_segments(html)):
        plain = re.sub(r"<[^>]+>", "", segment.html)
        if not _LATIN.search(plain):
            continue
        if re.fullmatch(r"\s*", plain):
            continue
        out.append((index, segment.html))
    return out


def _parse_attrs(attr_text: str) -> dict[str, str]:
    attrs: dict[str, str] = {}
    for am in re.finditer(
        r"([^\s=]+)(?:\s*=\s*\"([^\"]*)\"|\s*=\s*'([^']*)'|\s*=\s*([^\s>]+))?",
        attr_text,
    ):
        key = am.group(1).lower()
        value = am.group(2) or am.group(3) or am.group(4) or ""
        attrs[key] = value
    return attrs


def _iter_anchor_tags(html: str):
    """按引号找出 ``<a>...</a>``。属性值里的 ``>`` 不能把开始标签截断。"""
    lower = html.lower()
    index = 0
    while True:
        start = lower.find("<a", index)
        if start < 0:
            return
        after = start + 2
        if after < len(html) and html[after] not in " \t\r\n>/":
            index = after
            continue
        quote = ""
        cursor = after
        while cursor < len(html):
            char = html[cursor]
            if quote:
                if char == quote:
                    quote = ""
                cursor += 1
                continue
            if char in "\"'":
                quote = char
                cursor += 1
                continue
            if char == ">":
                break
            cursor += 1
        else:
            return
        inner_start = cursor + 1
        close = lower.find("</a>", inner_start)
        if close < 0:
            return
        yield start, close + 4, html[after:cursor], html[inner_start:close]
        index = close + 4


# 模型有时把占位括号写成全角、写成 [[0]]，或在括号里加上「图」。编号仍须刚好各出现一次。
_TOKEN = re.compile(
    r"(?:⟦|【|〔|〖|〈|⟨|［)\s*(?:图|图片|image|img)?\s*(\d+)\s*(?:⟧|】|〕|〗|〉|⟩|］)"
    r"|\[\[\s*(\d+)\s*\]\]",
    re.I,
)


def shield(html: str) -> Shielded:
    tokens: list[str] = []

    def media_or_code(match: re.Match[str]) -> str:
        tokens.append(match.group(0))
        return f"⟦{len(tokens) - 1}⟧"

    cleaned = _PRE_CODE.sub(media_or_code, html)
    cleaned = _MEDIA.sub(media_or_code, cleaned)
    link_attrs: list[dict[str, str]] = []
    pieces: list[str] = []
    cursor = 0
    for start, end, attr_text, inner in _iter_anchor_tags(cleaned):
        pieces.append(cleaned[cursor:start])
        attrs = _parse_attrs(attr_text)
        if not (attrs.get("href") or "").strip():
            # 旧帖里的 ``<a name>`` / 空锚不是外链。留在待译文本里，模型几乎总会丢掉。
            pieces.append(inner)
        else:
            link_attrs.append(attrs)
            pieces.append(f'<a id="L{len(link_attrs) - 1}">{inner}</a>')
        cursor = end
    pieces.append(cleaned[cursor:])
    return Shielded(html="".join(pieces), tokens=tokens, link_attrs=link_attrs)


def _token_index(match: re.Match[str]) -> int:
    raw = match.group(1) if match.group(1) is not None else match.group(2)
    return int(raw)


def _link_open(attrs: dict[str, str], inner: str) -> str:
    parts = ["<a"]
    for key, value in attrs.items():
        if key == "id":
            continue
        parts.append(f' {key}="{value}"')
    parts.append(f">{inner}</a>")
    return "".join(parts)


# HTML 里的元素名。译文里「<」后面跟的不是这些名字（price<cost、<sarcasm>），是文字里的小于号。
_HTML_ELEMENTS = frozenset("""
a abbr address area article aside audio b bdi bdo blockquote br button caption cite code col colgroup data
dd del details dfn div dl dt em figcaption figure footer h1 h2 h3 h4 h5 h6 header hr i img ins kbd li main
mark nav ol p picture pre q rp rt ruby s samp section small source span strong sub summary sup table tbody
td tfoot th thead time tr track u ul var video wbr
""".split())
_ESCAPED_TAG = re.compile(r"&lt;(/?)([a-zA-Z][a-zA-Z0-9]*)((?:\s(?:(?!&[lg]t;)[^<>])*?)?)\s*(/?)&gt;")
_LT = re.compile(r"<(/?)([a-zA-Z][a-zA-Z0-9]*\b)?")
_NUMERIC_REF = re.compile(r"&#(?:[xX]([0-9A-Fa-f]+)|([0-9]+));")
_TOKEN_BRACKETS = frozenset("⟦⟧【】〔〕〖〗〈〉⟨⟩［］")
_SOURCE_TAG = re.compile(r"<\s*/?\s*([a-zA-Z][a-zA-Z0-9]*)")


def unknown_elements(value: str) -> list[str]:
    """片段里不是 HTML 元素的开始标签名。以前「&lt;cost … margin&gt;」被还原成标签吞掉一截字，存下来就是这种。"""
    return [name for name in (m.group(1).lower() for m in re.finditer(r"<([a-zA-Z][a-zA-Z0-9]*)", value or ""))
            if name not in _HTML_ELEMENTS]


def _unescape_markup(translated: str, source: str) -> str:
    """模型交回的片段改成合法的 HTML，文字里的 &、< 不当成标记。

    以前整段 ``html.unescape``：AT&amp;T 还原成 AT&T，再解析就成了「AT&T;」；原文写着的「&lt;cost&gt;」
    被还原成标签，中间那截字整个丢了（审核 T1）。现在只还原这几样：模型转义了的、原文这一段里真有的标签
    （原文自己没把它当文字写出来时），写成实体的占位括号。剩下文字里的裸 &、不是标签开头的 < 转义回去。
    """
    real = {m.group(1).lower() for m in _SOURCE_TAG.finditer(source)} | {"a"}
    literal = {m.group(2).lower() for m in _ESCAPED_TAG.finditer(source)}

    def tag(match: re.Match[str]) -> str:
        name = match.group(2).lower()
        if name not in real or name in literal:
            return match.group(0)
        return f"<{match.group(1)}{match.group(2)}{html_lib.unescape(match.group(3))}{match.group(4)}>"

    def bracket(match: re.Match[str]) -> str:
        char = html_lib.unescape(match.group(0))
        return char if char in _TOKEN_BRACKETS else match.group(0)

    value = _ESCAPED_TAG.sub(tag, translated or "")
    value = _NUMERIC_REF.sub(bracket, value)

    def lt(match: re.Match[str]) -> str:
        name = (match.group(2) or "").lower()
        if name in _HTML_ELEMENTS or value.startswith("<!--", match.start()):
            return match.group(0)
        return "&lt;" + match.group(0)[1:]

    value = _LT.sub(lt, value)
    return escape_stray_ampersands(value)


def unshield(translated: str, shielded: Shielded) -> str | None:
    # 模型有时把占位和标签转义后放进 JSON。只还原这几样，再认括号；文字里的 & 和 < 留成实体。
    translated = _unescape_markup(translated, shielded.html)
    counts: dict[int, int] = {}
    for match in _TOKEN.finditer(translated):
        index = _token_index(match)
        counts[index] = counts.get(index, 0) + 1
    if len(counts) != len(shielded.tokens):
        return None
    if any(counts.get(i) != 1 for i in range(len(shielded.tokens))):
        return None

    def put_token(match: re.Match[str]) -> str:
        return shielded.tokens[_token_index(match)]

    text = _TOKEN.sub(put_token, translated)
    indexed: list[tuple[int, int, dict[str, str], str, int | None]] = []
    for start, end, attr_text, inner in _iter_anchor_tags(text):
        attrs = _parse_attrs(attr_text)
        id_match = re.fullmatch(r"L(\d+)", attrs.get("id", "").strip(), re.I)
        index = int(id_match.group(1)) if id_match else None
        indexed.append((start, end, attrs, inner, index))
    expected = len(shielded.link_attrs)
    found_ids = {index for *_rest, index in indexed if index is not None}
    # 只写了 L1..Ln、没有 L0 时，当成从 1 起数。两种编号混在一起就维持原样，下面会对不上。
    if expected and found_ids == set(range(1, expected + 1)) and 0 not in found_ids:
        indexed = [
            (start, end, attrs, inner, index - 1 if index is not None else None)
            for start, end, attrs, inner, index in indexed
        ]
    seen: set[int] = set()
    pieces: list[str] = []
    cursor = 0
    for start, end, attrs, inner, index in indexed:
        pieces.append(text[cursor:start])
        chosen: int | None = None
        if index is not None and index not in seen and 0 <= index < expected:
            chosen = index
        else:
            href = (attrs.get("href") or "").strip()
            if href:
                hits = [
                    slot for slot, stored in enumerate(shielded.link_attrs)
                    if slot not in seen and (stored.get("href") or "").strip() == href
                ]
                if len(hits) == 1:
                    chosen = hits[0]
        if chosen is None:
            pieces.append(text[start:end])
            cursor = end
            continue
        seen.add(chosen)
        pieces.append(_link_open(shielded.link_attrs[chosen], inner))
        cursor = end
    pieces.append(text[cursor:])
    if len(seen) != expected:
        return None
    return "".join(pieces)


def chunk_segments(
    parts: list[str],
    limit: int = 60_000,
    *,
    max_segments: int | None = None,
) -> list[list[str]]:
    """按字符上限分批。max_segments 给定时，一批最多这么多段。

    单段比 limit 还长时单独成批，不从中间切开（切开就对不齐原文块）。
    """
    chunks: list[list[str]] = []
    current: list[str] = []
    size = 0
    for part in parts:
        over_chars = bool(current) and size + len(part) > limit
        over_count = max_segments is not None and bool(current) and len(current) >= max_segments
        if over_chars or over_count:
            chunks.append(current)
            current = []
            size = 0
        current.append(part)
        size += len(part)
    if current:
        chunks.append(current)
    return chunks
