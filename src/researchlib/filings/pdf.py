"""财报 PDF 转成带页码的 Markdown。

只读 PDF 自带的文字层，不识图、不调模型，数字和文字都照原件，不改写。做四件事：
取字（位置、粗细）和画线；有框线的表按框线还原，没有框线、靠对齐排的表按数字的列还原；
其余的行接成段落、认出标题；去掉页眉页脚和页码，每页开头留一个「第 N 页」标记，方便点回原件核对。
"""

from __future__ import annotations

import ctypes
import math
import re
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field, replace
from functools import reduce
from itertools import accumulate, combinations, groupby, pairwise, takewhile
from typing import NamedTuple

import pypdfium2 as pdfium
import pypdfium2.raw as raw

# ---------------------------------------------------------------- 取字


@dataclass(slots=True)
class Char:
    c: str
    x0: float
    x1: float
    y0: float
    y1: float
    base: float
    size: float
    mid: float
    em: float = 0.0            # 字号。size 是字框的高，换一种字体就不一样高；比字号大小用这个
    bold: bool = False
    spaced: bool = False       # 前面有一个真的空格
    slant: bool = False        # 斜着印的
    ink: int = 0               # 什么颜色，0xRRGGBB
    wide: float = 0.0          # 横着压扁了印的字，量左右的空隙用这个，不用 size


@dataclass(slots=True)
class Seg:
    """同一行里连着的一截字。"""

    chars: list
    x0: float
    x1: float
    text: str


@dataclass(slots=True)
class Line:
    segs: list
    y0: float
    y1: float
    base: float
    size: float
    page: int = 0
    bold: bool = False
    em: float = 0.0
    zone: int = 0              # 这一页分了栏时，它在先读的第几块里

    @property
    def x0(self) -> float:
        return self.segs[0].x0

    @property
    def x1(self) -> float:
        return self.segs[-1].x1

    @property
    def text(self) -> str:
        return "  ".join(s.text for s in self.segs)


@dataclass(slots=True)
class Page:
    number: int
    width: float
    height: float
    chars: list
    hlines: list
    vlines: list
    rules: list = field(default_factory=list)  # 没有拼接过的横线：相邻两组表头底下的线中间只隔一两点
    curves: list = field(default_factory=list)  # 斜线、曲线经过的点。表格的线都是横平竖直的，有这些的地方是图
    fills: list = field(default_factory=list)   # 填了底色的方块：(左, 右, 上, 下)
    charts: list = field(default_factory=list)  # drop_charts 去掉的图，写法同上
    drawn: list = field(default_factory=list)   # 画在图上、不收的字，一截一条
    aside: dict = field(default_factory=dict)   # 正文旁边放大了印的数：{它是第几块: 挨着第几块}
    cards: list = field(default_factory=list)   # 画册页上的方块：(左, 右, 上, 下, 排好的几段)
    labels: list = field(default_factory=list)  # 垫在一句话底下的「使命」「愿景」：(字, 基线, 字号)
    unseen: list = field(default_factory=list)  # fills 里白纸上填白的方块，看不见：表里一格一格常这样画
    picture: bool = False      # 整页是图：只收印得大的几句


_LATIN = re.compile(r"[A-Za-z0-9.,;:%)\]”’'\"$&]")
_LATIN_OPEN = re.compile(r"[A-Za-z0-9(\[“‘$&]")
_FIGURE = "0123456789,."


def join_chars(chars) -> str:
    """一截字拼成文本。字母、数字之间看空隙补空格；数字里头不补（字模窄，逗号后面总有缝）。"""
    out = []
    prev = None
    for at, ch in enumerate(chars):
        if prev is not None and out[-1] != " " and ch.c != " " and prev.c not in "▲▼":
            gap = (ch.x0 - prev.x1) / max(prev.size, ch.size, 1)
            if prev.c in _FIGURE and ch.c in _FIGURE:
                wide = gap > 0.5
            elif _LATIN.match(prev.c) and _LATIN_OPEN.match(ch.c):
                # 安踏年报的英文名字排得紧，字母压着字母，「Amer Sports」的空格也看不出来：比字母之间宽就是
                wide = gap > (min(_pressed(chars[at - 2:at]), _pressed(chars[at:at + 2])) + 0.05 if ch.spaced else 0.15)
            else:  # 大号的「1」后面接小字「以消费者为导向」，是编号，也隔开
                wide = gap > 0.45 and (ch.spaced or (prev.c < "\u2e80") != (ch.c < "\u2e80")) or (
                    at == 1 and prev.c.isdigit() and prev.em >= 2 * ch.em > 0 and not _MEASURE.match(ch.c))
            if wide:
                out.append(" ")
        out.append(ch.c)
        prev = ch
    return re.sub(r"[ \u00a0\u3000]+", " ", "".join(out)).strip()


# 数后面跟着的量词、单位：前面那个数不是编号
_MEASURE = re.compile(r"[\x00-\u2e7f月日年億亿萬万千百個个大項项家倍美港人元名位款間间座城種种次天小成分]")


def _pressed(pair: list) -> float:
    """挨着的两个字母后一个压着前一个多少，几分之几个字高，负的。没压着的、不是两个字母的是 0。"""
    if len(pair) < 2 or pair[1].spaced or not _LATIN.match(pair[0].c) or not _LATIN.match(pair[1].c):
        return 0.0
    return min((pair[1].x0 - pair[0].x1) / max(pair[0].size, pair[1].size, 1), 0.0)


_SKIP = {0, 0xFFFF, 0xFEFF, 0x200B, 0xAD, 10, 13}
# 符号字库（Wingdings、Wingdings 2、Symbol）里的勾选框和项目符号，落在私用区，别的字库里没有字形。
_SYMBOLS = {
    0xF052: "☑", 0xF0FE: "☑", 0xF050: "√", 0xF0FC: "√", 0xF0A3: "□", 0xF0A8: "□", 0xF06F: "□",
    0xF06C: "●", 0xF06E: "■", 0xF075: "◆", 0xF0B2: "◆", 0xF0D8: "➢", 0xF0A7: "▪", 0xF0B7: "•", 0xF09F: "•", 0xF02D: "–",
}
# 有的 PDF 把「行」「月」「日」记成部首区里长得一样的另一个字（「銀⾏」「9⽉30⽇」）：搜「银行」搜不到，日期也认不出来
_RADICALS = {code: unicodedata.normalize("NFKC", chr(code)) for code in range(0x2F00, 0x2FD6)}
_RADICALS.update(zip(map(ord, "⺠⻁⻄⻅⻆⻉⻋⻑⻓⻔⻘⻙⻚⻛⻜⻝⻢⻣⻤⻥⻦⻧⻨⻩⻬⻮⻰"),
                     "民虎西见角贝车長长门青韦页风飞食马骨鬼鱼鸟卤麦黄齐齿龙", strict=True))
_ARROWS = {"p": "▲", "q": "▼"}  # Wingdings 3 里的三角，码和字母一样，只能看字体名
_BOLD = re.compile(
    r"bold|black|heavy|semibold|demi|simhei|heiti|-(?:B|H|EB|DB|W[6-9])(?:$|[-,])|HK-?(?:X?bold|B\b)|GB1?-(?:Bold|Heavy)",
    re.I,
)


# 字体名后面跟着的编码名，比如 MSungHK-Light-ETen-B5-H：末尾的 H 是横排，和字重无关。
_ENCODING = re.compile(r"(?:-[A-Za-z0-9]+)?-(?:B5|B5pc|EUC|RKSJ|UCS2|UTF16|UTF8|UTF32|Identity)-[HV]$")


def _font(textpage, i: int, fonts: dict) -> tuple[bool, float, float, bool, bool, int]:
    """这个字是不是粗体、字号多大、竖着多高（压扁了印的比字号高）、是不是画三角的字库、斜不斜、什么颜色。同一个文字对象里的字都一样，按对象记着。"""
    obj = raw.FPDFText_GetTextObject(textpage, i)
    key = _address(obj)
    if key in fonts:
        return fonts[key]
    buf, flags = ctypes.create_string_buffer(200), ctypes.c_int()
    raw.FPDFText_GetFontInfo(textpage, i, buf, 200, flags)
    name = buf.value.decode("utf-8", "replace")
    bold = bool(_BOLD.search(_ENCODING.sub("", name.split("+")[-1]))) or bool(flags.value & 0x40000)
    em, tall, slant, ink = 0.0, 0.0, bool(flags.value & 0x40), 0
    if obj:
        bold = bold or raw.FPDFTextObj_GetTextRenderMode(obj) == raw.FPDF_TEXTRENDERMODE_FILL_STROKE
        size, m = ctypes.c_float(), raw.FS_MATRIX()
        if raw.FPDFTextObj_GetFontSize(obj, size) and raw.FPDFPageObj_GetMatrix(obj, m):
            em = size.value * math.sqrt(abs(m.a * m.d - m.b * m.c))
            tall = size.value * math.hypot(m.c, m.d)
            # 中文没有斜体字库，斜着印的是把字拉斜的：横轴和竖轴不成直角
            slant = slant or abs(m.a * m.c + m.b * m.d) > 0.1 * math.hypot(m.a, m.b) * math.hypot(m.c, m.d)
        rgba = [ctypes.c_uint() for _ in range(4)]
        if raw.FPDFPageObj_GetFillColor(obj, *rgba):
            ink = rgba[0].value << 16 | rgba[1].value << 8 | rgba[2].value
    found = bold, em, tall, "Wingdings3" in name.replace(" ", ""), slant, ink
    if key is not None:
        fonts[key] = found
    return found


def _angle(textpage, i: int) -> int:
    """这个字朝哪边印：0、90、180、270，取不到是 -1。"""
    angle = raw.FPDFText_GetCharAngle(textpage, i)
    return round(math.degrees(angle) / 90) % 4 * 90 if angle >= 0 else -1


def _turn(textpage, count: int) -> int:
    """整页字是侧着印的（侧着放的大表），返回字朝哪边，不用转是 0。"""
    votes = Counter()
    for i in range(0, count, max(1, count // 200)):
        angle = _angle(textpage, i)
        if angle >= 0 and raw.FPDFText_GetUnicode(textpage, i) > 32:
            votes[angle] += 1
    total = sum(votes.values())
    if not total:
        return 0
    angle, hits = votes.most_common(1)[0]
    return angle if angle in (90, 270) and hits > 0.6 * total else 0


SIDE_TAB = 0.08  # 离页边多近算书口，占页宽几成


def read_page(pdf, index: int) -> Page:
    page = pdf[index]
    rotation = page.get_rotation()
    width, height = page.get_size()
    try:
        box = page.get_cropbox()
    except Exception:
        box = page.get_mediabox()
    bx0, by0, bx1, by1 = box
    tp = page.get_textpage()
    t = tp.raw
    count = tp.count_chars()
    turn = _turn(t, count) if rotation == 0 else 0
    if turn:
        rotation = 360 - turn
        width, height = height, width

    def place(x: float, y: float) -> tuple[float, float]:
        """PDF 坐标换成页面上看到的坐标：左上角为原点，向下增大。"""
        if rotation == 90:
            return y - by0, x - bx0
        if rotation == 180:
            return bx1 - x, y - by0
        if rotation == 270:
            return by1 - y, bx1 - x
        return x - bx0, by1 - y

    left, right, bottom, top, ox, oy = (ctypes.c_double() for _ in range(6))
    loose = raw.FS_RECTF()
    chars: list[Char] = []
    seen: dict = {}
    doubled: list[Char] = []
    drawn: dict = defaultdict(list)
    fonts: dict = {}
    high = None
    for i in range(count):
        code = raw.FPDFText_GetUnicode(t, i)
        if 0xD800 <= code < 0xDC00:
            high = code
            continue
        if 0xDC00 <= code < 0xE000:
            if high is None:
                continue
            code = 0x10000 + ((high - 0xD800) << 10) + (code - 0xDC00)
            high = None
        if code in (0xFFFE, 2):
            code = 0x2D  # 行尾断词的连字符
        if code in _SKIP or raw.FPDFText_IsGenerated(t, i) == 1:
            continue
        if turn and _angle(t, i) not in (turn, -1):
            continue  # 侧着印的页上正着印的，只有页眉、页脚和页边的目录
        sideways = not turn and rotation == 0 and _angle(t, i) in (90, 270)
        c = _SYMBOLS.get(code) or _RADICALS.get(code) or chr(code)
        raw.FPDFText_GetLooseCharBox(t, i, loose)
        raw.FPDFText_GetCharOrigin(t, i, ox, oy)
        raw.FPDFText_GetCharBox(t, i, left, right, bottom, top)
        lx0, lx1 = loose.left, loose.right
        if rotation == 0 and not 0 < lx1 - lx0 <= 3 * abs(loose.top - loose.bottom) + 1:
            lx0, lx1 = left.value, right.value
        a = place(lx0, loose.bottom)
        b = place(lx1, loose.top)
        x0, x1 = min(a[0], b[0]), max(a[0], b[0])
        y0, y1 = min(a[1], b[1]), max(a[1], b[1])
        if x1 < -5 or x0 > width + 5 or y1 < -5 or y0 > height + 5:
            continue
        if sideways and not SIDE_TAB * width < (x0 + x1) / 2 < (1 - SIDE_TAB) * width:
            continue  # 书口上侧着印的章名（「经营情况讨论及分析」），一个字一行，会混进表格最右边那一列
        base = place(ox.value, oy.value)[1]
        size = y1 - y0
        if c.isspace():
            chars.append(Char(" ", x0, x1, y0, y1, base, size, (x0 + x1) / 2))
            continue
        p, q = place(left.value, bottom.value), place(right.value, top.value)
        mid = (p[0] + q[0]) / 2
        if not x0 - size <= mid <= x1 + size:
            mid = (x0 + x1) / 2
        key = (c, round(x0 / 1.2), round(base / 1.2))
        again = next((
            old for dx in (0, -1, 1) for dy in (0, -1, 1)
            if (old := seen.get((c, key[1] + dx, key[2] + dy)))
            and abs(old.x0 - x0) < 1.2 and abs(old.base - base) < 1.2
        ), None)
        if again is not None:
            doubled.append(again)  # 同一个字错开一点印两遍，看着就是粗体
            continue
        bold, em, tall, arrows, slant, ink = _font(t, i, fonts)
        wide = 0.0
        if arrows:
            c = _ARROWS.get(c, c)
        if size > 1.8 * em and abs(q[1] - p[1]) <= 1.1 * tall and abs(q[0] - p[0]) <= (1.5 if slant else 1.35) * em:
            # 字库里写的上下界比字大两三倍，一个字的框盖住上下两行：按字号重画框。
            y0, y1 = base - 0.95 * tall, base + 0.25 * tall
            size, wide = y1 - y0, 1.2 * em if em < 0.95 * tall else 0.0
            if x1 - x0 > 1.15 * em:  # 斜体的框跟着被拉宽
                x0, x1 = min(p[0], q[0]), max(p[0], q[0])
        elif not 0.4 * size <= em <= 2.2 * size:
            em = 0.8 * size
        spaced = bool(chars) and chars[-1].c == " " and abs(chars[-1].base - base) <= 1 and chars[-1].mid < mid
        chars.append(Char(c, x0, x1, y0, y1, base, size, mid, em, bold, spaced, slant, ink, wide))
        seen[key] = chars[-1]
        drawn[_address(raw.FPDFText_GetTextObject(t, i))].append(chars[-1])
    hlines: list = []
    vlines: list = []
    curves: list = []
    fills: list = []
    ink: list = []  # 纸上看得见的横线
    pale: list = []  # 白色的横线：表格没有框的那几边也照样画，白纸上看不见
    shades: list = []  # 垫的底色，白线、白方块画在上面就看得见
    whites: list = []
    pictures: list = []
    texts: list = []
    arrows: list[Char] = []
    for obj in page.get_objects(filter=[raw.FPDF_PAGEOBJ_PATH, raw.FPDF_PAGEOBJ_TEXT, raw.FPDF_PAGEOBJ_IMAGE,
                                        raw.FPDF_PAGEOBJ_SHADING], max_depth=4):
        if obj.type == raw.FPDF_PAGEOBJ_TEXT:
            texts.append(obj.raw)
        elif obj.type != raw.FPDF_PAGEOBJ_PATH:  # 照片、渐变的底色
            pictures += _spread_of(obj, place)
        elif arrow := _drawn_arrow(obj, place, chars):
            arrows.append(arrow)
        else:
            flat, upright, filled = len(hlines), len(vlines), len(fills)
            _collect_lines(obj, place, hlines, vlines, curves, fills)
            if (len(hlines), len(vlines)) != (flat, upright) and (shown := _clip_box(obj, place)):
                x0, x1, y0, y1 = shown
                hlines[flat:] = _shown(hlines[flat:], y0, y1, x0, x1)
                vlines[upright:] = _shown(vlines[upright:], x0, x1, y0, y1)
            if (len(hlines), len(fills)) != (flat, filled):
                if _white(obj):
                    pale += hlines[flat:]
                    whites += fills[filled:]
                else:
                    ink += hlines[flat:]
                    shades += fills[filled:]
    doubled.extend(_printed_twice(texts, drawn))
    if len(doubled) < 0.5 * len(chars):
        for char in doubled:
            char.bold = True
    chars += arrows
    ink += [(y, a, b) for y, a, b in pale if any(
        x0 - 1 <= a and b <= x1 + 1 and y0 - 1 <= y <= y1 + 1 for x0, x1, y0, y1 in shades)]
    # 白纸上填白的一格一格，纸上看不见。高的是画册上描了花边的方块，看得见
    unseen = [box for box in whites if box[3] - box[2] < 60 and not any(
        x0 - 1 <= box[0] and box[1] <= x1 + 1 and y0 - 1 <= box[2] and box[3] <= y1 + 1
        for x0, x1, y0, y1 in shades + pictures)]
    result = Page(index + 1, width, height, chars, _merge_lines(hlines), _merge_lines(vlines),
                  _merge_lines(ink, gap=0.8), curves, fills, unseen=unseen)
    tp.close()
    page.close()
    return result


def _address(obj) -> int | None:
    return ctypes.cast(obj, ctypes.c_void_p).value if obj else None


def _printed_twice(texts: list, drawn: dict) -> list[Char]:
    """在同一个位置印了两遍的字：看着是粗体，常用来印小标题。pdfium 只交出其中一遍，另一遍的文字对象是空的。"""
    spots: dict = defaultdict(list)
    spare = []
    m = raw.FS_MATRIX()
    left, bottom, right, top = (ctypes.c_float() for _ in range(4))
    for obj in texts:
        if not raw.FPDFPageObj_GetMatrix(obj, m):
            continue
        if _address(obj) in drawn:
            spots[round(m.e), round(m.f)].append((m.e, m.f, _address(obj)))
        # 一个字都没有的文字对象（腾讯的权益变动表里到处都是）没有宽度，不是又印了一遍。
        elif raw.FPDFPageObj_GetBounds(obj, left, bottom, right, top) and right.value - left.value > 0.5:
            spare.append((m.e, m.f))
    found: set = set()
    for x, y in spare:
        for dx in (0, -1, 1):
            for dy in (0, -1, 1):
                for ex, ey, owner in spots.get((round(x) + dx, round(y) + dy), ()):
                    if abs(ex - x) < 0.6 and abs(ey - y) < 0.6:
                        found.add(owner)
    return [char for owner in found for char in drawn[owner]]


def _drawn_arrow(obj, place, chars: list[Char]) -> Char | None:
    """数字左边画上去的实心小三角，当成 ▲ 或 ▼ 一个字：涨跌只靠它表示，漏掉就看不出是涨是跌。"""
    fill, stroke = ctypes.c_int(), ctypes.c_int()
    raw.FPDFPath_GetDrawMode(obj.raw, fill, stroke)
    if not fill.value or not 3 <= raw.FPDFPath_CountSegments(obj.raw) <= 5:
        return None
    m, px, py = obj.get_matrix(), ctypes.c_float(), ctypes.c_float()
    corners: list[tuple[float, float]] = []
    for i in range(raw.FPDFPath_CountSegments(obj.raw)):
        segment = raw.FPDFPath_GetPathSegment(obj.raw, i)
        if raw.FPDFPathSegment_GetType(segment) == raw.FPDF_SEGMENT_BEZIERTO:
            return None
        raw.FPDFPathSegment_GetPoint(segment, px, py)
        x, y = place(*m.on_point(px.value, py.value))
        if all(abs(x - a) > 0.3 or abs(y - b) > 0.3 for a, b in corners):
            corners.append((x, y))
    if len(corners) != 3:
        return None
    x0, x1 = min(x for x, _ in corners), max(x for x, _ in corners)
    top, middle, bottom = sorted(y for _, y in corners)
    high = bottom - top
    if not (3 < high < 14 and 3 < x1 - x0 < 14) or min(middle - top, bottom - middle) > 0.15 * high:
        return None  # 太大、太小，或者没有一条边是平的
    beside = [c for c in chars if c.c != " " and c.x0 > (x0 + x1) / 2 and c.x0 - x1 < 4 * c.size
              and abs((c.y0 + c.y1) / 2 - (top + bottom) / 2) < 0.4 * c.size]
    figure = min(beside, key=lambda c: c.x0, default=None)
    if figure is None or not (figure.c.isdigit() or figure.c in "(（"):
        return None
    return Char("▲" if bottom - middle < middle - top else "▼", x0, x1, figure.y0, figure.y1, figure.base, figure.size,
                (x0 + x1) / 2, figure.em, figure.bold)


def _box(points: list) -> tuple[float, float, float, float] | None:
    """四条边横平竖直的方块：(左, 右, 上, 下)。不是方块返回 None。"""
    if not 4 <= len(points) <= 5 or any(
            min(abs(a[0] - b[0]), abs(a[1] - b[1])) > 0.5 for a, b in pairwise([*points, points[0]])):
        return None
    xs, ys = zip(*points, strict=True)
    return min(xs), max(xs), min(ys), max(ys)


def _holds(outer, inner) -> bool:
    """inner 整个在 outer 里面。"""
    return (inner[0] >= outer[0] - 1 and inner[1] <= outer[1] + 1
            and inner[2] >= outer[2] - 1 and inner[3] <= outer[3] + 1)


def _clip_box(obj, place) -> tuple[float, float, float, float] | None:
    """这个图形只露出来哪一块：(左, 右, 上, 下)。没有裁剪返回 None。"""
    path = raw.FPDFPageObj_GetClipPath(obj.raw)
    box = None
    px, py = ctypes.c_float(), ctypes.c_float()
    for i in range(raw.FPDFClipPath_CountPaths(path) if path else 0):
        points = []
        for j in range(raw.FPDFClipPath_CountPathSegments(path, i)):
            raw.FPDFPathSegment_GetPoint(raw.FPDFClipPath_GetPathSegment(path, i, j), px, py)
            points.append(place(px.value, py.value))
        if points:
            xs, ys = zip(*points, strict=True)
            x0, x1, y0, y1 = box or (-math.inf, math.inf, -math.inf, math.inf)
            box = max(x0, min(xs)), min(x1, max(xs)), max(y0, min(ys)), min(y1, max(ys))
    return box


def _shown(lines: list, near: float, far: float, start: float, end: float) -> list:
    """线露出来的那一截。柱状图伸到图框外面的边是裁掉的，纸上看不见。"""
    cut = [(at, max(a, start), min(b, end)) for at, a, b in lines if near - 1 <= at <= far + 1]
    return [line for line in cut if line[2] - line[1] > 3]


def _spread_of(obj, place) -> list[tuple[float, float, float, float]]:
    """这个图形铺到哪里：(左, 右, 上, 下)。读不出来的是空的。"""
    try:
        ln, b, r, t = obj.get_bounds()
    except Exception:
        return []
    p, q = place(ln, b), place(r, t)
    return [(min(p[0], q[0]), max(p[0], q[0]), min(p[1], q[1]), max(p[1], q[1]))]


def _white(obj) -> bool:
    """这个图形画出来是白的。颜色读不出来的不算。"""
    fill, stroke = ctypes.c_int(), ctypes.c_int()
    raw.FPDFPath_GetDrawMode(obj.raw, fill, stroke)
    seen = []
    for drawn, colour in ((fill, raw.FPDFPageObj_GetFillColor), (stroke, raw.FPDFPageObj_GetStrokeColor)):
        if drawn.value:
            red, green, blue, alpha = (ctypes.c_uint(0) for _ in range(4))
            known = colour(obj.raw, red, green, blue, alpha)
            seen.append(bool(known) and min(red.value, green.value, blue.value) >= 250)
    return bool(seen) and all(seen)


def _collect_lines(obj, place, hlines: list, vlines: list, curves: list, fills: list) -> None:
    fill, stroke = ctypes.c_int(), ctypes.c_int()
    raw.FPDFPath_GetDrawMode(obj.raw, fill, stroke)
    if not fill.value and not stroke.value:
        return
    try:
        ln, b, r, t = obj.get_bounds()
    except Exception:
        return
    p, q = place(ln, b), place(r, t)
    x0, x1 = sorted((p[0], q[0]))
    y0, y1 = sorted((p[1], q[1]))
    w, h = x1 - x0, y1 - y0
    if h <= 2.2 and w > 3:
        hlines.append(((y0 + y1) / 2, x0, x1))
        return
    if w <= 2.2 and h > 3:
        vlines.append(((x0 + x1) / 2, y0, y1))
        return
    count = raw.FPDFPath_CountSegments(obj.raw)
    if count > 4000:
        return
    m = obj.get_matrix()
    px, py = ctypes.c_float(), ctypes.c_float()
    last = start = None
    shapes: list = []  # 一条路径里可以有好几个互不相连的形状
    for i in range(count):
        seg = raw.FPDFPath_GetPathSegment(obj.raw, i)
        kind = raw.FPDFPathSegment_GetType(seg)
        raw.FPDFPathSegment_GetPoint(seg, px, py)
        point = place(*m.on_point(px.value, py.value))
        if kind == raw.FPDF_SEGMENT_MOVETO:
            start = point
            shapes.append([point])
        elif shapes:
            before = shapes[-1][-1]
            shapes[-1].append(point)
            if kind == raw.FPDF_SEGMENT_BEZIERTO or min(abs(point[0] - before[0]), abs(point[1] - before[1])) > 3:
                curves.append(point)
        if not stroke.value:
            continue
        pieces = []
        if kind == raw.FPDF_SEGMENT_LINETO and last is not None:
            pieces.append((last, point))
        last = point
        if raw.FPDFPathSegment_GetClose(seg) and start is not None:
            pieces.append((point, start))
        for (ax, ay), (cx, cy) in pieces:
            if abs(ay - cy) <= 1 and abs(ax - cx) > 3:
                hlines.append(((ay + cy) / 2, min(ax, cx), max(ax, cx)))
            elif abs(ax - cx) <= 1 and abs(ay - cy) > 3:
                vlines.append(((ax + cx) / 2, min(ay, cy), max(ay, cy)))
    if fill.value:
        fills += [box for points in shapes if (box := _box(points))]
    if stroke.value or len(shapes) < 2:
        return
    # 只填色不描边：表格线画成一条条细长的实心方块，一行的几条合在一条路径里。
    for points in shapes:
        xs, ys = [q[0] for q in points], [q[1] for q in points]
        w, h = max(xs) - min(xs), max(ys) - min(ys)
        if h <= 2.2 and w > 3:
            hlines.append(((min(ys) + max(ys)) / 2, min(xs), max(xs)))
        elif w <= 2.2 and h > 3:
            vlines.append(((min(xs) + max(xs)) / 2, min(ys), max(ys)))


def _merge_lines(lines: list, near: float = 1.6, gap: float = 3.0) -> list:
    """同一条直线上断开的几截接起来。"""
    groups: list = []
    for pos, a, b in sorted(lines):
        if groups and pos - groups[-1][0][-1] <= near:
            groups[-1][0].append(pos)
            groups[-1][1].append((a, b))
        else:
            groups.append(([pos], [(a, b)]))
    out = []
    for positions, spans in groups:
        pos = sum(positions) / len(positions)
        spans.sort()
        ca, cb = spans[0]
        for a, b in spans[1:]:
            if a <= cb + gap:
                cb = max(cb, b)
            else:
                out.append((pos, ca, cb))
                ca, cb = a, b
        out.append((pos, ca, cb))
    return out


# ---------------------------------------------------------------- 字归成行

NUMBER = re.compile(
    r"^(?:[▲▼]\s*)?[\(（]?\s*[-–—−－+＋]?\s*(?:RMB|HK\$|US\$|人民[币幣]|(?:美|港|[欧歐])元|港[币幣]|[¥￥$€£])?\s*[\(（]?[-–—−]?"
    r"\d[\d,，]*(?:\.\d+)?\s*[\)）]?"
    r"\s*(?:%|％|‰|倍|x|[个個]百分[点點]|pp|pct|bps?|元|千元|百[万萬]港?元|[亿億]元|[万萬]元|[美港]?仙|[美港]元|天)?\s*[\)）]?"
    r"(?:\*{1,3}|\([a-z0-9]{1,2}\)|[（(]附?[注註] ?\d{0,2}[)）]|附?[注註]\d{1,2}|[⁰¹²³⁴⁵⁶⁷⁸⁹⁽⁾,]{1,5})?$")
DASH = re.compile(r"^(?:[-–—−－]{1,3}\*{0,2}|不[适適]用|N/?A|n\.?[am]\.?|無意義|无意义|nil)$", re.I)
# 「48」「5.1(a)」「四(48)」「附注七、3」。
_ONE_NOTE = (r"(?:(?:附[注註])?[一二三四五六七八九十]{1,3}(?:[、.．]?\d{1,2}|[(（]\d{1,2}[)）])|\d{1,2}(?:\.\d{1,2})*)"
             r"(?:\([a-zA-Z0-9]{1,4}\))*")
NOTE_REF = re.compile(rf"^{_ONE_NOTE}(?:\s*[,、，及和&]\s*{_ONE_NOTE})*,?$")
YEAR = re.compile(
    r"^(?:(?:FY|截至)?(?:19|20)\d\d年?(?:度|全年|中期|上半年|[一二三四]季度|\d{1,2}月(?:\d{1,2}日)?)?"
    r"|(?:19|20)\d\d[-/]\d{1,2}(?:[-/]\d{1,2})?|\d{1,2}月\d{1,2}日|[1-4]Q\d\d(?:\d\d)?)$")
_MARK = re.compile(
    r"^(?:[•●■◆▪➢►‧·–—－\-*]|[(（][0-9a-zA-Z一二三四五六七八九十]{1,4}[)）]|\d{1,2}(?:\.\d{1,2}){0,3}[、.．]?"
    r"|[a-zA-Z][.、)]|[一二三四五六七八九十]{1,3}[、.．]|第[一二三四五六七八九十]+[节節章])$")


# 哪位董事有哪项经验打的勾，开了几次会、出席几次（「18/18」），归属多少（「1/3」），当了几年（「4.5年」），
# 以前的纪录是哪一年的（「383,667,447 (2024年)」）
_TALLY = re.compile(r"[√✓✔]|\d{1,3}/\d{1,3}|\d{1,2}(?:\.\d)?年|\d{1,3}(?:,\d{3})++ ?[(（](?:19|20)\d\d年[)）]")


def numeric(text: str) -> bool:
    text = text.strip()
    return bool(NUMBER.match(text) or DASH.match(text) or _TALLY.fullmatch(text))


_RAISED = dict(zip("0123456789()（）,*#^†", "⁰¹²³⁴⁵⁶⁷⁸⁹⁽⁾⁽⁾,*#^†", strict=True))


def _seg(chars: list) -> Seg:
    return Seg(chars, chars[0].x0, max(c.x1 for c in chars), join_chars(chars))


def _em(chars: list) -> float:
    sizes = sorted(c.em or c.size for c in chars)
    return sizes[len(sizes) // 2]


def to_lines(chars: list, number: int = 0) -> list[Line]:
    """按基线把字归成行，行内按大空隙切成几截。"""
    rows: list = []
    spaces: list = []
    last = home = None  # 上一个字，和它在哪一行
    for ch in sorted(chars, key=lambda ch: (ch.base, ch.x0)):
        if ch.c == " ":
            spaces.append(ch)
            continue
        # 「每股A股价格」里的 A 小一号：基线一样、紧挨着的字跟着前一个走，不会一半归到差两点的那一行去
        beside = last is not None and ch.base - last.base < 0.05 and abs(ch.x0 - last.x1) < 0.6 * ch.size
        for row in ([home] if beside else []) + rows[:-5:-1]:
            if (beside and row is home or abs(row[0] - ch.base) <= max(1.0, 0.22 * min(row[1], ch.size))
                    ) and not _stacked(row[2], ch):
                row[2].append(ch)
                if ch.size > row[1]:
                    row[0], row[1] = ch.base, ch.size
                break
        else:
            row = [ch.base, ch.size, [ch]]
            rows.append(row)
        last, home = ch, row
    rows.sort(key=lambda r: r[0])
    merged: list = []
    for row in rows:  # 上标、下标并进压着它的那一行；「（4）」的括号和数字高低差一点，是两排
        while merged and (whole := _with_raised(merged[-1], row)):
            merged.pop()
            row = whole
        merged.append(row)
    lines = []
    spaces.sort(key=lambda ch: ch.base)
    for base, size, cs in merged:
        near = [ch for ch in spaces if abs(ch.base - base) <= 0.22 * size]
        cs = sorted(cs + near, key=lambda ch: ch.mid)
        for a, b in pairwise(cs):
            b.spaced = a.c == " "
        cs = [ch for ch in cs if ch.c != " "]
        segs, cur = [], [cs[0]]
        for a, b in pairwise(cs):
            gap = b.x0 - a.x1
            if a.c in "▲▼" and gap < 4 * size:  # 涨跌的三角跟着后面那个数
                gap = 0
            if b.c in "▲▼" or gap > 1.15 * min(max(a.wide or a.size, b.wide or b.size), size):
                segs.append(cur)
                cur = []
            cur.append(b)
        segs.append(cur)
        heavy = sum(c.bold for c in cs) > 0.8 * len(cs)
        top, bottom = min(c.y0 for c in cs), max(c.y1 for c in cs)
        line = Line([_seg(s) for s in segs], top, bottom, base, size, number, heavy, _em(cs))
        if not _HOLLOW.fullmatch(line.text):
            lines.append(_tidy(line))
    return lines


_HOLLOW = re.compile(r"(?:[(（]\s*[)）]\s*)++")  # 「( )」：里面没有字的括号，印在两行中间，不算一行


def _with_raised(above: list, below: list) -> list | None:
    """上下两排里字小的那一排是上标、下标，叠在大字那一排上：并成一排。"""
    big, small = (above, below) if len(above[2]) >= len(below[2]) else (below, above)
    if _em(big[2]) < 0.82 * _em(small[2]) and (
            len(big[2]) <= 3 and all(c.c in _RAISED for c in big[2]) and any(c.c.isalpha() for c in small[2])
            or len(big[2]) <= 5 and any(abs(big[2][0].x0 - c.x1) < 0.3 * c.size for c in small[2])):
        big, small = small, big  # 一段的末一行只有「元。」，上面印着「14」；「比例」右上角的「（注1）」：字少，也是正文
    bt, bb = min(c.y0 for c in big[2]), max(c.y1 for c in big[2])
    st, sb = min(c.y0 for c in small[2]), max(c.y1 for c in small[2])
    if _em(small[2]) >= 0.82 * _em(big[2]) or min(bb, sb) - max(bt, st) <= 0.6 * (sb - st):
        return None
    if small[0] < big[0] - 0.12 * big[1] and all(c.c in _RAISED for c in small[2]):
        for c in small[2]:  # 脚注编号写成上标，免得和前面的数连成一个
            c.c = _RAISED[c.c]
    big[2].extend(small[2])
    return big


def _stacked(row: list, ch: Char) -> bool:
    """上下两行挨得很近时，这个字压在这一行别的字上面或者下面，不是同一行。"""
    em = ch.em or ch.size
    return any(abs(c.base - ch.base) > max(1.0, 0.11 * em)
               and min(c.x1, ch.x1) - max(c.x0, ch.x0) > 0.35 * min(c.em or c.size, em)
               for c in row)


# 千分位后面一定正好三位：「7,451,119,051」不会有第四位，多出来的是下一个数。
_AMOUNT = re.compile(r"[(（]?[\-–—−]?\d{1,3}(?:,\d{3})+(?:\.\d{1,2}(?!\d))?[)）]?")
_PRICE_THEN = re.compile(r"\d{1,4}\.\d\d(?=[1-9]\d{0,2}(?:,\d{3})+(?:\.\d+)?$)")
_NEXT_FIGURE = re.compile(r"[(（]?\d+(?:,\d{3}|\.\d)")
_NOTE_THEN = re.compile(
    r"(?:[一二三四五六七八九十]{1,3}[(（]\d{1,2}[)）](?:\([a-z0-9]{1,2}\))*(?=[(（\-–—]?\d)"
    r"|\d{1,2}(?:\([a-z]\))?(?=[(（]\d{1,3},\d{3}))")


# 括号里是单位或者数：「（人民币百万元）」「(3.2%)」。「(i)(iii)」「（附注4）」跟着前面的字，不算。
_COLUMN_UNIT = re.compile(r"[（(](?:[^（）()]*(?:元|[币幣]|股|百分|倍)[^（）()]*|[\d,.%％\-–—]+)[）)]")


def _all_amounts(text: str) -> bool:
    """「(253,846,120)(207,806,982)」：几个金额贴在一起，没有别的字。"""
    at = 0
    while found := _AMOUNT.match(text, at):
        at = found.end()
    return at == len(text)


def _unglue(chars: list) -> list[Seg]:
    """两列的数贴在一起，中间没有缝：「(252,762)(134,617,081)」「(0.2)個百分點5.9個百分點」「12.3%4.5%」。

    表头里几列的单位也会这样贴着：「（人民币百万元）（占收入百分比）」。
    """
    text = "".join(ch.c for ch in chars)
    if len(units := _COLUMN_UNIT.findall(text)) >= 2 and "".join(units) == text:
        cuts = [0, *accumulate(map(len, units))]
        return [_seg(chars[a:b]) for a, b in pairwise(cuts)]
    if (note := _NOTE_THEN.match(text)) and _all_amounts(text[note.end():]):  # 「四(64)(d)(164,904,908)」
        return [_seg(chars[:note.end()]), *_unglue(chars[note.end():])]
    if price := _PRICE_THEN.match(text):  # 「66.50199,758,961.49」：每股价格和总代价
        return [_seg(chars[:price.end()]), *_unglue(chars[price.end():])]
    cuts = [0]
    while found := _AMOUNT.match(text, cuts[-1]):
        cuts.append(found.end())
    rest = text[cuts[-1]:]
    if len(cuts) > 2 or len(cuts) == 2 and _NEXT_FIGURE.match(rest) and numeric(rest):
        if rest:
            cuts.append(len(text))
        return [_seg(chars[a:b]) for a, b in pairwise(cuts)]
    seg = _seg(chars)
    if numeric(seg.text) or not 6 <= len(chars) <= 60 or not re.search(r"[点點%％倍][\d(（+\-–－]", seg.text):
        return [seg]
    for i in range(2, len(chars) - 1):
        if chars[i - 1].c in "点點%％倍" and chars[i].c in "0123456789(（+-–－":
            left = _seg(chars[:i])
            if numeric(left.text):
                others = _unglue(chars[i:])
                if all(numeric(r.text) for r in others):
                    return [left, *others]
    return [seg]


_CURRENCY = re.compile(r"(?:HK|US|NT|RMB)?[$＄¥￥€£]")


def _signs_joined(segs: list[Seg]) -> list[Seg]:
    """「$ | 11,039 $ | 10,651 $ | 10,391」：币种符号写在每一列的最左边，看着像跟在前一列的数后面。归它右边的数。"""
    out: list[Seg] = []
    for i, seg in enumerate(segs):
        parts = [seg]
        then = segs[i + 1].text[0] if i + 1 < len(segs) else ""
        if then and then in "(（-–—0123456789" and len(seg.chars) > 1 and seg.chars[-1].c in "$＄¥￥€£":
            at = next(k for k in range(len(seg.chars)) if _CURRENCY.fullmatch(join_chars(seg.chars[k:])))
            if at and numeric(join_chars(seg.chars[:at])):
                parts = [_seg(seg.chars[:at]), _seg(seg.chars[at:])]
        if out and _CURRENCY.fullmatch(out[-1].text) and numeric(parts[0].text):
            parts[0] = _seg(out.pop().chars + parts[0].chars)
        out += parts
    return out


_NEGATIVE = re.compile(r"[(（]\d{1,3}(?:,\d{3})+(?:\.\d+)?[)）]")
_SIGNED = re.compile(r"[$＄¥￥€£][(（]?\d{1,3}(?:,\d{3})+(?!\d)")
_TWO_PLACES = re.compile(r"[-−–—]?\d{1,3}(?:,\d{3})*\.\d\d")  # 写到小数点后两位的数，再往后是另一个
_TO_THE_CENT = re.compile(r"[-−–—]?\d{1,3}(?:,\d{3}){2,}\.\d\d")
_NEXT_AMOUNT = re.compile(r"[-−–—(（]?(?:\d{1,3}(?:,\d{3})+(?!\d)|\d{1,3}\.\d\d(?!\d))")
_WORDS = re.compile(r"(?![元千百万萬亿億股美港人])[\u4e00-\u9fff]")  # 数后面跟着这些字的，是另一格的说明，不是单位


def _only_amounts(text: str) -> bool:
    """项目名后面全是金额，不止一个。"""
    return bool(re.fullmatch(r"[\d,.\s()（）\-−–—]+", text)) and len(
        re.findall(r"\d{1,3}(?:,\d{3})+(?:\.\d\d)?|\d{1,3}\.\d\d", text)) > 1


def _tidy(line: Line) -> Line:
    """挨得近、连成一截的两个数切开（附注编号和后面的金额）；行首的编号、圆点并进后面的字。"""
    segs = []
    beside = sum(numeric(s.text) for s in line.segs) > 0  # 旁边还有单占一格的数：是表里的一行
    for seg in line.segs:
        cs = seg.chars
        cut = [0]
        for i in range(1, len(cs)):
            gap = cs[i].x0 - cs[i - 1].x1
            if 0.25 * line.em < gap <= 0.42 * line.size and cs[i - 1].c in _FIGURE + "-–—":
                a, b = join_chars(cs[cut[-1]:i]), join_chars(cs[i:])
                # 「172,563,003,555.40 -57.06 -40,836,959,699.43」：列多字小，两列数之间只剩一条细缝。
                # 「21.2 (1,489,270)」「– (10,222,746)」：右边那一列的括号往左撑出去
                # 「– 19,395,959」：负号贴着数，隔开半个字的短横是没有数的那一格
                # 「$403,799 $1,498,693」：右边那个数前面带着币种符号，往左撑了一个字
                if (numeric(a) and (_NEGATIVE.match(b) or _SIGNED.match(b)) or _NEXT_AMOUNT.match(b) and (
                        _TWO_PLACES.fullmatch(a) or gap > 0.5 * line.em and DASH.match(a))):
                    cut.append(i)
                    continue
            if gap <= 0.42 * line.size:
                # 「(24,104)平安寿险、平安养老险向公司分红」：括号往右撑出去，碰着了右边那一格的说明。
                # 「33.61 经纪业务手续费增加」：字号比行高小得多，空了大半个字也不到行高的四成
                if segs and cs[i - 1].c in ")）%％0123456789" and _WORDS.match(cs[i].c):
                    a = join_chars(cs[cut[-1]:i])
                    if _NEGATIVE.fullmatch(a) or gap > 0.5 * line.em and numeric(a) and any(
                            numeric(s.text) for s in segs):
                        cut.append(i)
                continue
            a, b = join_chars(cs[cut[-1]:i]), join_chars(cs[i:])
            first, *then = b.split()
            if then and _CURRENCY.fullmatch(first):  # 「— $ 11,039」：币种符号和它后面的数是一格
                first += then[0]
            if YEAR.match(a) and YEAR.match(first) and gap > 0.6 * line.em:
                cut.append(i)
                continue
            if (numeric(a) or NOTE_REF.match(a)) and re.match(r"[\d(（\-–—−RHU人¥￥$]", b) and (
                    numeric(first) or _all_amounts(first)):
                cut.append(i)
            elif len(a) > 1 and (gap > 0.7 * line.size and numeric(first) and not YEAR.match(first)
                                 or gap > 0.5 * line.em and (_only_amounts(b) or beside and _TO_THE_CENT.fullmatch(b))):
                cut.append(i)
            elif numeric(a) and gap > 0.5 * line.em and _WORDS.match(b) and (
                    any(numeric(s.text) for s in segs) or segs and "," in a):
                cut.append(i)  # 「变动(%)」和右边的「主要变动原因」挨得近：「7.3 业务增长」
        cut.append(len(cs))
        for a, b in pairwise(cut):
            segs.extend(_unglue(cs[a:b]))
    segs = _signs_joined(segs)
    segs = [s for s in segs if s.text != "|"] or segs  # 单独一竖是线，不是字
    if (len(segs) >= 2 and _MARK.match(segs[0].text) and not numeric(segs[1].text)
            and segs[1].x0 - segs[0].x1 < 5 * line.size):
        head = _seg(segs[0].chars + segs[1].chars)
        mark, rest = segs[0].text, segs[1].text
        head.text = f"{mark} {rest}" if not re.match(r"[–—－\-]$", mark) else mark + rest
        segs[:2] = [head]
    return Line(segs, line.y0, line.y1, line.base, line.size, line.page, line.bold, line.em)


# ---------------------------------------------------------------- 有框线的表


@dataclass(slots=True)
class Table:
    rows: list                 # list[list[str]]，各行列数一样
    y0: float
    y1: float
    page: int
    header_rows: int = 0       # 0 或 1：第一行是不是表头（多层表头压成一行）
    edges: tuple = ()
    ruled: bool = False
    last_page: int = 0
    x0: float = 0.0
    x1: float = 0.0
    zone: int = 0
    heads_only: tuple = ()     # 整张只有表头（页底只剩表头、数排在下一页）：压成一行的列名
    rights: tuple = ()         # 照横线分行的：每一列数的右边在哪里
    settled: bool = False      # 折下来的半句已经接好（_Worded），不用再接
    room: tuple = ()           # 框线表最后一行：每一格里最后一个字的右边还放得下几个字（放不下了才会接到下一页）


def grid_tables(page: Page) -> tuple[list[Table], set[int]]:
    """按框线还原表格。返回表，和被表格吃掉的字的下标。"""
    H = [ln for ln in page.hlines if ln[2] - ln[1] > 8]
    V = [ln for ln in page.vlines if ln[2] - ln[1] > 5]
    parent = list(range(len(H) + len(V)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    tol = 3.0
    for vi, (vx, va, vb) in enumerate(V):
        for hi, (hy, ha, hb) in enumerate(H):
            if ha - tol <= vx <= hb + tol and va - tol <= hy <= vb + tol:
                parent[find(len(H) + vi)] = find(hi)
    groups: dict = defaultdict(lambda: ([], []))
    for hi, h in enumerate(H):
        groups[find(hi)][0].append(h)
    for vi, v in enumerate(V):
        groups[find(len(H) + vi)][1].append(v)
    tables: list[Table] = []
    used: set[int] = set()
    left = []  # 框是框，照框线读不成的
    for hs, vs in groups.values():
        if not hs or not vs or len(hs) == 1 and not _last_row(page, hs[0][0], vs):
            continue
        ys = _uniq([h[0] for h in hs], 2.0)
        lo, hi = min(h[1] for h in hs), max(h[2] for h in hs)
        xs = _uniq([v[0] for v in vs], 2.5)
        if xs[0] - lo > 6:
            xs.insert(0, lo)
        if hi - xs[-1] > 6:
            xs.append(hi)
        _close_the_cut(ys, vs)
        if len(xs) < 3 or len(ys) < 2:
            continue
        table, taken = _fill_grid(page, xs, ys, hs, vs, used)
        if table is not None and not _glued(table):
            tables.append(table)
            used |= taken
        elif table is None:
            left.append((xs, ys, hs, vs))
    for table, taken in _row_ruled(page, used, tables):
        tables.append(table)
        used |= taken
    for table, taken in _shaded(page, used, tables):
        tables.append(table)
        used |= taken
    for xs, ys, hs, vs in left:
        if any(t.y0 < ys[-1] and t.y1 > ys[0] and t.x0 < xs[-1] and t.x1 > xs[0] for t in tables):
            continue
        if more := _missing_rules(page, xs, ys, hs, used):
            table, taken = _fill_grid(page, sorted({*xs, *(x for x, _, _ in more)}), ys, hs, vs + more, used)
            if table is not None and not _glued(table):
                tables.append(table)
                used |= taken
    return tables, used


def _missing_rules(
    page: Page, xs: list[float], ys: list[float], hs: list[tuple[float, float, float]], used: set[int],
) -> list[tuple[float, float, float]]:
    """隔两列才画一道竖线的框线表，「367,812 | -31.6%」在一格里：有数的每一行都从同一处分成左右两截的，那里补一道竖线。

    横跨那一处的列名（「本期数」管着两列）那一行不补，照样是一格。补完还有两个数在一格里的、列名有一半写在框外面的、
    几个项目名之间没有横线的，一道也不补，留给按空隙分列的那条路。
    """
    def band(top: float, bottom: float, left: float, right: float) -> _Band:
        inside = [ch for i, ch in enumerate(page.chars) if i not in used and left <= ch.mid <= right
                  and top <= (ch.y0 + ch.y1) / 2 <= bottom]
        return _band(top, bottom, to_lines(inside, page.number) if any(ch.c != " " for ch in inside) else [])

    names = (xs[0] + xs[1]) / 2
    ruled = {y for y in ys if any(abs(y - at) <= 2 and x0 <= names <= x1 for at, x0, x1 in hs)}
    if len(band(ys[0] - 14, ys[0], xs[0], xs[-1]).words) > 1:
        return []
    more = []
    for left, right in pairwise(xs):
        rows = [band(top, bottom, left, right) for top, bottom in pairwise(ys)]
        if left == xs[0] and any(a.words and b.words and a.bottom not in ruled for a, b in pairwise(rows)):
            return []
        told = [[w for w in row.words if numeric(w.text) and not YEAR.match(w.text)] for row in rows]
        figures = [row for row, numbers in zip(rows, told, strict=True) if numbers]
        parts = _shared_columns(figures)
        if any(sum(a <= (w.x0 + w.x1) / 2 <= b for w in numbers) > 1 for numbers in told for a, b in parts):
            return []
        if len(parts) > 1 and sum(len(row.spans) >= len(parts) for row in figures) < max(3, 0.8 * len(figures)):
            return []
        for (_, lo), (hi, _) in pairwise(parts):
            split = [row for row in rows if len(row.words) != 1 or not (
                row.spans[0][0] <= lo and row.spans[0][1] >= hi or lo < sum(row.spans[0]) / 2 < hi)]
            edge, clear = lo, []
            for a, b in sorted(span for row in split for span in row.spans if span[1] > lo and span[0] < hi):
                clear.append((a - edge, (a + edge) / 2))
                edge = max(edge, b)
            width, at = max([*clear, (hi - edge, (hi + edge) / 2)])
            if width < 1:
                return []
            more += [(at, row.top, row.bottom) for row in split]
    return more


def _row_ruled(page: Page, used: set[int], framed: list[Table]) -> list[tuple[Table, set[int]]]:
    """每一行底下一道横线、列和列之间没有竖线，格子里的字又折成几行的表（矿山储量、在建项目、关键指标）。

    按行读，一格里的几行字散成几排，和旁边列的数错开。两道横线之间就是一行，列按每一行都空着的缝分。
    每一格都只有一行、除了项目名都是数的不走这里：按空隙分列那条路读得好好的；它分不开挨着的两列字（机构、主要业务）。
    framed 是已经读出来的框线表，它们的线不算。
    """
    found = []
    free = [ln for ln in page.hlines if not any(
        t.y0 - 2 <= ln[0] <= t.y1 + 2 and ln[1] < t.x1 and ln[2] > t.x0 for t in framed)]
    for lines in _full_rules(free, page.width):
        for bands in _ruled_bands(page, used, lines):
            built = _from_bands(page, used, bands)
            if built is not None:
                found.append(built)
                used = used | built[1]
    return found


def _shaded(page: Page, used: set[int], framed: list[Table]) -> list[tuple[Table, set[int]]]:
    """一根线也没有、隔一行垫一条底色的表，格子里是折了几行的话（恒瑞的创新产品矩阵）：底色一格一块，块的边就是格子的边。

    左右边都对得上的底色三条以上才算，没垫底色的行在两条中间，第一条上面、最后一条底下也可以各有一行。
    底下还接着好几行的，底色只垫了表头（安踏的报表），不走这里；格子里多半是数的也不走，按对齐分列读得更准。
    """
    bands = _colour_bands(page)
    every = _runs([c for i, c in enumerate(page.chars) if i not in used]) if len(bands) > 2 else []
    found = []
    while bands:
        edges = Counter(tuple(round(x) for x in xs) for _, _, xs in bands).most_common(1)[0][0]
        same = [band for band in bands if all(any(abs(x - e) <= 2 for x in band[2]) for e in edges)]
        bands = [band for band in bands if band not in same]
        for rows in _down_the_page(every, same, edges):
            top, bottom = rows[0][0], rows[-1][1]
            left, right = edges[0], edges[-1]
            borders = [y for row in rows for y in row[:2]]
            ruled = (any(top < y < bottom and a < right and b > left and min(abs(y - at) for at in borders) > 2
                         for y, a, b in page.hlines)
                     or any(left + 2 < x < right - 2 and a < bottom and b > top for x, a, b in page.vlines)
                     or any(t.y0 < bottom and t.y1 > top and t.x0 < right and t.x1 > left for t in framed))
            if len(rows) < 3 or ruled:
                continue
            # 左边那一列一格管好几行（「肿瘤」），底色块竖着长
            side = [f for f in page.fills if abs(f[1] - left) <= 2 and f[1] - f[0] >= 15 and top - 3 <= f[2] <= bottom]
            bottom = max([bottom, *(f[3] for f in side if f[3] - bottom <= 100)])
            xs = [min(f[0] for f in side), *edges] if side else list(edges)
            hs = [(top, xs[0], right), (bottom, xs[0], right)]
            hs += [(y, left, right) for row in rows for y in row[:2]] + [(y, xs[0], left) for f in side for y in f[2:4]]
            gaps = [b[0] - a[1] for a, b in pairwise(rows) if b[0] - a[1] > 4]
            tallest = max([*gaps, *(b - a for a, b, _ in rows)])
            over, under = _beyond(every, xs, top, -1), _beyond(every, xs, bottom, 1)
            after = [r.row for r in every if 0 < r.base - bottom <= 2.4 * _em(r.chars)]
            if not gaps and (after.count(min(after, default=0)) > 1
                             or _beyond(every, xs, bottom, 1, 4 if len(rows) <= 4 else 2.4)):
                continue  # 底下接着一行行的数：底色只垫了表头。三四条底色是折成几行的列名，底下可以隔开一点
            if under and under[-1] - bottom > 1.5 * tallest or over and top - over[-1] > 1.5 * tallest:
                continue
            if over:
                top = over[-1] - 2 * _em(page.chars)
                hs.append((top, xs[0], right))
            if under:
                if side and not any(bottom < r.base <= under[-1] and r.x1 <= left + 2 for r in every):
                    hs[1] = (bottom, left, right)  # 左边那一格没有字：还是上面那一组的
                bottom = under[-1] + _em(page.chars)
                hs.append((bottom, xs[0], right))
            runs = [r for r in every if top <= r.base <= bottom]
            inside = [r for r in runs if r.x0 >= xs[0] - 1 and r.x1 <= xs[-1] + 1]
            figures = sum(not re.search(r"[^\W\d_]", "".join(c.c for c in r.chars)) for r in inside)
            if len(inside) < max(6, len(runs)) or figures > 0.3 * len(inside):
                continue  # 旁边还有字的，底色只垫了表的头两列
            ys, vs = _uniq([y for y, _, _ in hs], 2.0), [(x, top, bottom) for x in xs]
            table, taken = _fill_grid(page, xs, ys, hs, vs, used)
            if table is not None and not _glued(table):
                found.append((table, taken))
                used = used | taken
    return found


def _colour_bands(page: Page) -> list[tuple[float, float, list[float]]]:
    """一条条底色：同样高低、挨着的几块排成一排。每条是 (上, 下, [几块的左右边])。"""
    rows: dict = defaultdict(set)
    for x0, x1, top, bottom in page.fills:
        if x1 - x0 >= 15 and 8 <= bottom - top <= 0.4 * page.height:
            rows[round(top), round(bottom)].add((round(x0, 1), round(x1, 1)))
    out = []
    for (top, bottom), cells in sorted(rows.items()):
        cells = sorted(cells)
        if len(cells) >= 2 and all(abs(a[1] - b[0]) <= 2 for a, b in pairwise(cells)):
            out.append((float(top), float(bottom), [c[0] for c in cells] + [cells[-1][1]]))
    return out


def _beyond(runs: list[_Run], xs: list[float], at: float, way: int, reach: float = 2.4) -> list[float]:
    """第一条底色上面（way 是 -1）、最后一条底下（1）紧挨着的几行字，也照表的几列排的：它们的基线，由近到远。

    隔开了的（reach 个字以上）、有一截跨过列边或者伸到表外面的为止。从头到尾只有一列有字的，是标题、注，不算。
    """
    out: list[float] = []
    columns: list[set[int]] = []
    for _, group in groupby(runs[::way], key=lambda r: r.row):
        row = list(group)
        base = row[0].base
        if (base - at) * way <= 0:
            continue
        if (base - at) * way > reach * _em(row[0].chars) or any(
                r.x0 < xs[0] - 2 or r.x1 > xs[-1] + 2 or any(r.x0 < x - 2 and r.x1 > x + 2 for x in xs) for r in row):
            break
        out.append(base)
        columns.append({_bisect(xs, (r.x0 + r.x1) / 2) for r in row})
        at = base
    while way < 0 and columns and len(columns[-1]) < 2 <= len(set().union(*columns[:-1])):  # 表上面的标题
        out.pop()
        columns.pop()
    return out if len(set().union(*columns)) > 1 else []


def _down_the_page(runs: list[_Run], bands: list, edges: tuple) -> Iterator[list]:
    """一张表的几条底色：两条中间没垫底色的那一行，字也照这几列排，没有一截跨过列边。"""
    row: list = []
    for band in bands:
        if row and (band[0] - row[-1][1] > 100 or any(
                row[-1][1] < r.base < band[0] and r.x0 < e - 2 and r.x1 > e + 2 for r in runs for e in edges)):
            yield row
            row = []
        row.append(band)
    if row:
        yield row


def _touched(word: Seg, columns: list[list[float]]) -> list[int]:
    return [c for c, (a, b) in enumerate(columns) if min(word.x1, b) - max(word.x0, a) > 0.5]


def _heads_over(heads: list[Line], columns: list[list[float]], xs: list[float], rules: list) -> list[str]:
    """列名放到各列上，从最下面一行往上。一行里的字比列少，说的又是几列一组的（_titles），照重复的列名、居中来分；
    别的行一截字归一列，名字再长也是折了行。字底下画着一截只管它的横线的，横线多长就管几列。"""
    names: list[list[str]] = [[] for _ in columns]
    wide = [list(column) for column in columns]  # 连列名的宽窄一起算
    below: dict[int, Seg] = {}  # 各列下面那一行的字
    cut = [(line, _words(line)) for line in heads]
    for line, words in reversed(cut):
        own = [_bisect(xs, (w.x0 + w.x1) / 2) for w in words]
        said = [" ".join(name) for name in names]
        named = all(said[1:]) and len(words) < len(columns) - 1  # 底下各列都有名字了
        where = [[c] for c in own]
        if named and len(words) > 1 and (groups := _over_groups(words, said[1:], columns[1:], line.size, 0)):
            where = [[c + 1 for c in group] for group in groups]
        elif _titles(line, words, own, columns, wide, said, named):
            # 同一高度上，别的行有字的列（竖着居中的「主要业务」）自己有名字，不归这一行管
            taken = {c for other, others in cut if other is not line and abs(other.base - line.base) < 0.9 * line.em
                     for w in others for c in _touched(w, columns)} - {c for w in words for c in _touched(w, columns)}
            first = 1 + max((c for c in taken if c < min(own)), default=0)
            last = min((c for c in taken if c > max(own)), default=len(columns)) - 1
            over = [k for k, c in enumerate(own) if first <= c <= last]
            if over:
                shares = _share_out(
                    [words[k] for k in over], [list(c) for c in wide[first:last + 1]], line.size, 0,
                    [False] * (last + 1 - first), set(), {c - first: w for c, w in below.items() if first <= c <= last},
                    said[first:last + 1])
                for k, share in zip(over, shares, strict=True):
                    where[k] = [c + first for c in share]
        level = [w for other, others in cut if abs(other.base - line.base) < 1.2 * line.em for w in others]
        for y, a, b in rules:
            if not line.base < y < line.base + 1.2 * line.size or b - a > 0.9 * (xs[-1] - xs[0]):
                continue
            under = [c for c, (x0, x1) in enumerate(columns) if a <= (x0 + x1) / 2 <= b]
            inside = [k for k, w in enumerate(words) if a - 2 <= (w.x0 + w.x1) / 2 <= b + 2]
            each = [sum(x0 - 2 <= (words[k].x0 + words[k].x1) / 2 <= x1 + 2 for k in inside)
                    for other, x0, x1 in rules if abs(other - y) < 1.5 and a <= x0 and x1 <= b and x1 - x0 < b - a - 2]
            if 1 < len(inside) < len(under) and all(said[c] for c in under) and set(each) != {1}:
                # 「储量」「资源量」底下一整道线，或者一格一截，看不出各管几列：线管着的几列照居中来分
                edges = [a, *(xs[c] for c in under[1:]), b]
                for k, share in zip(inside, _centred([words[k] for k in inside], edges, 1.5 * line.size), strict=False):
                    where[k] = [under[c] for c in share]
                continue
            for k, word in enumerate(words):
                if under and all(said[c] for c in under) and a - 2 <= (word.x0 + word.x1) / 2 <= b + 2 and not any(
                        a <= (w.x0 + w.x1) / 2 <= b and (w.x1 < word.x0 or w.x0 > word.x1) for w in level):
                    where[k] = under
        placed: Counter = Counter()  # 一列有两截的从左往右接
        for word, group in zip(words, where, strict=True):
            for c in group:
                names[c].insert(placed[c], word.text)
                placed[c] += 1
                below.pop(c, None)
            if len(group) == 1:
                c = group[0]
                wide[c] = [min(wide[c][0], word.x0), max(wide[c][1], word.x1)]
                below[c] = word
    return [" ".join(dict.fromkeys(name)) for name in names]


def _centred(words: list[Seg], edges: list[float], slack: float) -> list[range]:
    """几个名字从左到右把几列分完，一列不剩，每个名字印在自己那几列的正当中。有一个离正中太远的，不分。"""
    count = len(edges) - 1
    if len(words) > 5 or count > 24:
        return []
    ways = [[range(i, j) for i, j in pairwise((0, *cuts, count))]
            for cuts in combinations(range(1, count), len(words) - 1)]
    off = [[abs(w.x0 + w.x1 - edges[g[0]] - edges[g[-1] + 1]) / 2 for w, g in zip(words, way, strict=True)]
           for way in ways]
    best = min(range(len(ways)), key=lambda i: sum(off[i]))
    return ways[best] if max(off[best]) <= slack else []


def _titles(line: Line, words: list[Seg], own: list[int], columns, wide, said: list[str], named: bool) -> bool:
    """这一行是不是几列一组的名字：有字压着两列以上；有字和自己那一列哪头都对不齐；
    或者底下各列都有名字、都没写年份，这一行只有年份（「2026年8月」底下接着「31日后的最近回售日」，是折了行，不算）。"""
    slack = 0.6 * line.em
    for word, c in zip(words, own, strict=True):
        a, b = wide[c]
        lined = (min(abs(word.x0 + word.x1 - a - b) / 2, abs(word.x0 - a), abs(word.x1 - b)) <= slack
                 or word.x0 >= a - slack and word.x1 <= b + slack)
        if len(_touched(word, columns)) > 1 or said[c] and not lined:
            return True
    return named and not any(map(_YEAR.search, said[1:])) and all(
        _YEAR.search(word.text) and not (c and re.match(r"\d{1,2}[日號号]", said[c]))
        for word, c in zip(words, own, strict=True))


def _full_rules(hlines: list, width: float) -> list[list[tuple[float, float, float]]]:
    """左右两头对得齐的几道长横线，一组一张表。一道线断成几截的（底色盖住了一段）算一道。"""
    levels: list[list] = []
    for line in sorted(ln for ln in hlines if ln[2] - ln[1] > 8):
        if levels and line[0] - levels[-1][0][0] <= 1.5:
            levels[-1].append(line)
        else:
            levels.append([line])
    groups: list[list] = []
    for level in levels:
        y, a, b = level[0][0], min(ln[1] for ln in level), max(ln[2] for ln in level)
        if b - a < 0.4 * width or sum(ln[2] - ln[1] for ln in level) < 0.8 * (b - a):
            continue
        group = next((g for g in groups if abs(g[0][1] - a) <= 4 and abs(g[0][2] - b) <= 4), None)
        if group is None:
            groups.append([(y, a, b)])
        elif y - group[-1][0] > 3:
            group.append((y, a, b))
    return [g for g in groups if len(g) >= 4]


@dataclass
class _Band:
    """两道横线中间的一行。"""

    top: float
    bottom: float
    lines: list[Line]
    words: list[Seg]          # 照空隙切开的每一截字：「228562 1.60 10年」挨得近，是三列
    spans: list[list[float]]  # 有字的几段左右位置

    @property
    def row(self) -> bool:
        return len(self.spans) >= 3


def _words(line: Line) -> list[Seg]:
    cut: list[list[Char]] = []
    for ch in (c for s in line.segs for c in s.chars if c.c != " "):
        if cut and ch.x0 - cut[-1][-1].x1 <= 0.45 * line.em:
            cut[-1].append(ch)
        else:
            cut.append([ch])
    words: list[list[Char]] = []
    for chars in cut:  # 「李　四」：两个字的姓名拉开来，和三个字的一样宽
        if words and len(words[-1]) == len(chars) == 1 and chars[0].x0 - words[-1][0].x1 <= 1.35 * line.em and all(
                "\u4e00" <= one.c <= "\u9fff" for one in (words[-1][0], chars[0])):
            words[-1].append(chars[0])
        else:
            words.append(chars)
    return [_seg(chars) for chars in words]


def _band(top: float, bottom: float, lines: list[Line]) -> _Band:
    words = [w for line in lines for w in _words(line)]
    spans: list[list[float]] = []
    for word in sorted(words, key=lambda w: w.x0):
        if spans and word.x0 <= spans[-1][1] + 1:
            spans[-1][1] = max(spans[-1][1], word.x1)
        else:
            spans.append([word.x0, word.x1])
    return _Band(top, bottom, lines, words, spans)


def _ruled_bands(page: Page, used: set[int], rules: list[tuple[float, float, float]]) -> list[list[_Band]]:
    """一行一行连着的几条，中间夹着的小标题（「境内矿山」）也算在里面，一段话不算。"""
    lo, hi = rules[0][1], rules[0][2]
    runs: list[list[_Band]] = [[]]
    for (top, _, _), (bottom, _, _) in pairwise(rules):
        inside = [ch for i, ch in enumerate(page.chars) if i not in used
                  and top <= (ch.y0 + ch.y1) / 2 <= bottom and lo - 2 <= ch.mid <= hi + 2]
        lines = to_lines(inside, page.number) if any(ch.c != " " for ch in inside) else []
        if not lines:
            continue
        band = _band(top, bottom, lines)
        if (band.row and all(b - a < 0.6 * (hi - lo) for a, b in band.spans)
                or len(band.spans) == 1 and len(lines) == 1 and len(lines[0].text) <= 40):
            runs[-1].append(band)
        else:
            runs.append([])
    out = []
    for table in (part for run in runs for part in _tables_in(run)):
        while table and not table[0].row:
            table.pop(0)
        while table and not table[-1].row:
            table.pop()
        if sum(band.row for band in table) >= 3:
            out.append(table)
    return out


def _tables_in(run: list[_Band]) -> list[list[_Band]]:
    """同样宽的两张表上下挨着：几行数后面又来一行列名（没有数，最左边空着，或者「项目」居中印着），从那儿起是下一张。"""
    parts: list[list[_Band]] = [[]]
    left = min((band.spans[0][0] for band in run), default=0.0)
    for i, band in enumerate(run):
        if (band.row and not _figure_band(band) and band.spans[0][0] > left + band.lines[0].em
                and any(map(_figure_band, parts[-1])) and any(map(_figure_band, run[i + 1:]))):
            parts.append([])
        parts[-1].append(band)
    return parts


def _figure_band(band: _Band) -> bool:
    return any(numeric(w.text) and not YEAR.match(w.text) for w in band.words if w.x0 > band.spans[0][1])


def _part_rules(page: Page, band: _Band) -> list[tuple[float, float, float]]:
    """一行中间只画在几列底下的横线。中间断开一截、上下都有字又没有字压在上面的，是底色盖住了线，补上。"""
    levels: dict[int, list] = defaultdict(list)
    for y, a, b in page.hlines:
        if band.top + 2 < y < band.bottom - 2 and b - a > 8:
            levels[round(y)].append((y, a, b))
    out = []
    for level in levels.values():
        pieces = sorted(level, key=lambda ln: ln[1])
        whole = [pieces[0]]
        for y, a, b in pieces[1:]:
            _, before, end = whole[-1]
            hole = [c for w in band.words for c in w.chars if end < c.mid < a]
            crossed = any(c.y0 + 1 < y < c.y1 - 1 for c in hole)
            if a <= end or not crossed and len({c.base > y for c in hole}) == 2:
                whole[-1] = (y, before, max(b, end))
            else:
                whole.append((y, a, b))
        out += whole
    return out


def _shared_columns(rows: list[_Band]) -> list[list[float]]:
    """每一行都空着的缝隔开的几列。"""
    columns: list[list[float]] = []
    for a, b in sorted(span for band in rows for span in band.spans):
        if columns and a <= columns[-1][1] + 1:
            columns[-1][1] = max(columns[-1][1], b)
        else:
            columns.append([a, b])
    return columns


def _from_bands(page: Page, used: set[int], bands: list[_Band]) -> tuple[Table, set[int]] | None:
    heads: list[Line] = []
    top, names = bands[0].top, min(band.spans[0][0] for band in bands)
    while len(bands) > 2 and not _figure_band(bands[0]) and any(map(_figure_band, bands[1:])) and len(heads) < 9:
        if heads and not bands[0].row and bands[0].spans[0][0] < names + bands[0].lines[0].em:
            break  # 列名底下的小标题「资产」
        heads += bands.pop(0).lines
    rows = [band for band in bands if band.row]
    columns = _shared_columns(rows)
    if len(rows) > 3 and len(columns) < Counter(len(band.spans) for band in rows).most_common(1)[0][0]:
        # 有一行的长句子伸进了旁边那一列：列照别的行分
        columns = max((_shared_columns([b for b in rows if b is not band]) for band in rows), key=len)
    if len(columns) < 3 or sum(len(band.spans) > len(columns) for band in rows) > max(1, 0.15 * len(rows)):
        return None  # 有的行分得出更多列：几列并到一起了
    if _names_outside(page, used, rows, columns[0][1]):
        return None
    wrapped = 0
    worded = [0] * len(columns)  # 每一列有几行写的是字
    for band in rows:
        for c, (a, b) in enumerate(columns):
            told = [w.text for w in band.words if a <= (w.x0 + w.x1) / 2 <= b]
            figures = [t for t in told if numeric(t) and not YEAR.match(t)]
            wrapped += len(told) > 1
            worded[c] += any(re.search(r"[\u4e00-\u9fff]{2}", t) and not re.search(r"\d", t) for t in told)
            if len(figures) > 1 and not any(_RANGE.fullmatch(t) for t in figures):
                if sum(x0 <= a and x1 >= b for _, x0, x1 in _part_rules(page, band)) < len(figures) - 1:
                    return None  # 几行数在两道横线中间：横线不是一行一道
    if not wrapped and not any(n > 0.6 * len(rows) for n in worded[1:]):
        return None  # 除了项目名都是数，一格一行：照空隙分列读得一样好
    lo, hi = min(columns[0][0], bands[0].spans[0][0]) - 1, max(columns[-1][1], max(b.spans[-1][1] for b in bands)) + 1
    xs = [lo, *((a[1] + b[0]) / 2 for a, b in pairwise(columns)), hi]
    hs = [(y, lo, hi) for y in (bands[0].top, *(band.bottom for band in bands))]
    for band in bands:  # 一行里又分几小行的，线只画在分开的那几列底下
        hs += _part_rules(page, band)
    vs = [(x, band.top, band.bottom) for band in bands for x in xs[1:-1]
          if not any(a < x < b for a, b in band.spans)]
    ys = _uniq([ln[0] for ln in hs], 2.0)
    table, taken = _fill_grid(page, xs, ys, hs, vs, used, bare=True)
    if table is None or len(table.rows[0]) != len(columns) or _glued(table):
        return None
    index = {id(ch): i for i, ch in enumerate(page.chars)}
    left, right = columns[0][0], columns[-1][1]
    if not heads:  # 列名在第一道横线上面
        above = to_lines([ch for i, ch in enumerate(page.chars) if i not in used and i not in taken
                          and top - 90 < ch.base < top], page.number)
        first = max(rows[0].lines, key=lambda ln: len(ln.segs))
        if any(map(_figure_band, bands)):
            heads = _names_above(above, replace(first, base=top + first.size), left, columns[1][0], right)[0]
        elif above and above[-1].bold and not first.bold and top - above[-1].base < 1.2 * first.size and [
                _bisect(xs, (w.x0 + w.x1) / 2) for w in _words(above[-1])] == list(range(len(columns))):
            heads = above[-1:]  # 全是字的表：紧挨着线、一列一截、粗体，才认得出是列名
        top = min((ln.y0 for ln in heads), default=top)
    if heads:
        table.rows.insert(0, _heads_over(heads, columns, xs, page.rules + page.hlines))
        table.header_rows = 1
        taken = taken | {index[id(ch)] for line in heads for s in line.segs for ch in s.chars if id(ch) in index}
    table.y0 = top
    table.rights = tuple(round(b) for _, b in columns[1:])
    return table, taken


def _names_outside(page: Page, used: set[int], rows: list[_Band], edge: float) -> bool:
    """横线没有画到头：只画在几列数底下，项目名在线外面，头一列就是金额；中间还夹着更长的横线；
    或者紧挨着线的右头还有一列（竖着并成一格的「主要原因」）。"""
    first = ["".join(w.text for w in band.words if w.x1 <= edge + 1) for band in rows]
    if sum(numeric(t) and len(re.sub(r"\D", "", t)) >= 3 and not YEAR.match(t) for t in first) >= 0.4 * len(rows):
        return True
    own = [ln for ln in page.hlines if abs(ln[0] - rows[0].bottom) <= 1.5]
    start, end, em = min(ln[1] for ln in own), max(ln[2] for ln in own), rows[0].lines[0].em
    longer = [(a, b) for y, a, b in page.hlines if rows[0].top + 2 < y < rows[-1].bottom - 2 and b - a > end - start]
    if any(a < start - 2 * em or b > end + 2 * em for a, b in longer):
        return True
    beside = [ch.x0 for i, ch in enumerate(page.chars) if i not in used and ch.c != " "
              and rows[0].top < ch.base < rows[-1].bottom and ch.x0 > end + 1]
    return len(beside) >= 4 and min(beside) < end + 3 * em


def _last_row(page: Page, y: float, vs: list) -> bool:
    """表格的末一行单独翻到下一页：只有它底下一道横线，竖线从页首画下来，上面除了页眉没有别的字。"""
    top = sorted(line[1] for line in vs)[len(vs) // 2]
    return len(vs) >= 3 and y - top > 6 and not any(0.115 * page.height < ch.y1 < top for ch in page.chars)


def _close_the_cut(ys: list[float], vs: list) -> None:
    """翻页时表格从两行中间断开，断口上不画横线，竖线还一直画到断口：断口也算一道横线，不然这一行落在表外面。"""
    half = len(vs) // 2
    top = sorted(line[1] for line in vs)[half]
    bottom = sorted((line[2] for line in vs), reverse=True)[half]
    if len(vs) >= 3 and 6 < ys[0] - top < 80:
        ys.insert(0, top)
    if len(vs) >= 3 and 6 < bottom - ys[-1] < 80:
        ys.append(bottom)


_FIGURES_MEET = re.compile(r"(?<=[%％)）])(?=[\d(（])")  # 「18%19.5」：上一行末尾和下一行开头的两个数
_RANGE = re.compile(r"\d[\d,.]*+[%％]?\s*[-–—~～]\s*\d[\d,.]*+[%％]?")
_PARTED_RANGE = re.compile(r"(\d[\d,.]*+)([%％]?) ([-–—]\d[\d,.]*+)\2")
_LONG_FIGURE = re.compile(r"(?<![A-Za-z\d,.=/&:_?#])\d[\d,.]{9,}+(?![A-Za-z=/&:_?#])")  # 网址里的（「http://10.20.130.140:8081」）不算
# 十几位的是账号、证件号；格子窄，一个数拆成两行、后一行又翻到下一页去的（「7,236,462,1」），也是一个数
_ONE_FIGURE = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d*|,\d{0,2})?|\d{1,19}(?:\.\d*)?|20\d\d\.\d{1,2}\.\d{1,2}")
_LABEL_AND_AMOUNT = re.compile(r"[^\d\s.,，、及至年月日\-–—－][)）]?\s*[(（]?\d{1,3}(?:,\d{3})+[)）]?$")


def _glued(table: Table) -> bool:
    """框线圈出来的不是表格：只有一行两格，一格里排着三个以上的数，好几个数连成一串（「1,0371,7516655581,048」是柱状图上的），
    或者行名和第一列的数在同一格里。

    那几根线是底纹的边、数字下面的横线，列没有画出来，留给按空隙分列的那条路。
    """
    if len(table.rows) == 1 and len(table.rows[0]) <= 2:
        return True

    def strung(cell: str) -> bool:
        parts = _FIGURES_MEET.sub(" ", cell).split()
        return len(parts) >= 3 and all(numeric(p) and not _RANGE.fullmatch(p) for p in parts)

    rows = 0
    for row in table.rows:
        rows += any(map(strung, row)) or (
            _LABEL_AND_AMOUNT.search(row[0]) is not None and sum(numeric(cell) for cell in row[1:]) >= 2) or any(
            not _ONE_FIGURE.fullmatch(run.rstrip(",.")) for cell in row for run in _LONG_FIGURE.findall(cell))
    return rows >= 0.3 * len(table.rows) and rows > 0


def _uniq(values, tol: float) -> list[float]:
    out: list[float] = []
    for v in sorted(values):
        if not out or v - out[-1] > tol:
            out.append(v)
    return out


def _fill_grid(page: Page, xs, ys, hs, vs, used, bare: bool = False):
    """按横竖线围出来的格子填字。bare：都是一行行的数，表头另外认。"""
    rows, cols = len(ys) - 1, len(xs) - 1
    if rows * cols > 6000:
        return None, set()
    owner = {(r, c): (r, c) for r in range(rows) for c in range(cols)}

    def find(k):
        while owner[k] != k:
            owner[k] = owner[owner[k]]
            k = owner[k]
        return k

    def v_border(x, y):
        return any(abs(vx - x) <= 2.5 and a - 1.5 <= y <= b + 1.5 for vx, a, b in vs)

    def h_border(y, x):
        return any(abs(hy - y) <= 2.0 and a - 1.5 <= x <= b + 1.5 for hy, a, b in hs)

    for r in range(rows):
        ym = (ys[r] + ys[r + 1]) / 2
        for c in range(cols):
            xm = (xs[c] + xs[c + 1]) / 2
            if c + 1 < cols and not v_border(xs[c + 1], ym):
                a, b = find((r, c)), find((r, c + 1))
                owner[max(a, b)] = min(a, b)
            if r + 1 < rows and not h_border(ys[r + 1], xm):
                a, b = find((r, c)), find((r + 1, c))
                owner[max(a, b)] = min(a, b)
    cells: dict = defaultdict(list)
    taken: set[int] = set()
    for i, ch in enumerate(page.chars):
        x, y = (ch.x0 + ch.x1) / 2, (ch.y0 + ch.y1) / 2
        if i in used or not (xs[0] - 1 <= x <= xs[-1] + 1 and ys[0] - 1 <= y <= ys[-1] + 1):
            continue
        cells[find((_bisect(ys, y), _bisect(xs, x)))].append(ch)
        taken.add(i)
    if not any(ch.c != " " for v in cells.values() for ch in v):
        return None, set()
    if _unruled_rows(cells):
        return None, set()
    text = {k: _cell_text(v) for k, v in cells.items()}
    span: dict = defaultdict(set)
    for k in owner:
        span[find(k)].add(k)
    grid: list = [[None] * cols for _ in range(rows)]
    for k, members in span.items():
        value = text.get(k, "")
        wide, tall = len({m[1] for m in members}), len({m[0] for m in members})
        for r, c in members:
            grid[r][c] = (value, (r, c) == k, wide, tall)
    # 没有字的列、行去掉（画线留下的细缝）
    keep_c = [c for c in range(cols)
              if any(grid[r][c][0] and (grid[r][c][1] or grid[r][c][2] == 1) for r in range(rows))]
    keep_r = [r for r in range(rows)
              if any(grid[r][c][0] and (grid[r][c][1] or grid[r][c][3] == 1) for c in range(cols))]
    if len(keep_c) < 2 or not keep_r:
        return None, set()
    header = 0 if bare else _header_depth(grid, keep_r, keep_c)
    heads = []
    for c in keep_c:
        parts: list[str] = []
        for r in keep_r[:header]:
            v = grid[r][c][0]
            if v and (not parts or parts[-1] != v):
                parts.append(v)
        heads.append(" ".join(parts))
    heads_only = header == len(keep_r)
    if heads_only:
        header = 0
    out = [heads] if header else []
    for r in keep_r[header:]:
        out.append([grid[r][c][0] if grid[r][c][1] or _covers(*grid[r][c]) else "" for c in keep_c])
    edges = tuple(round(xs[c]) for c in keep_c)
    room = tuple(_room(cells.get(k, []), xs[max(m[1] for m in span[k]) + 1])
                 for k in (find((keep_r[-1], c)) for c in keep_c))
    return Table(out, ys[0], ys[-1], page.number, 1 if header else 0, edges, True, page.number, xs[0], xs[-1],
                 heads_only=tuple(heads) if heads_only else (), room=room), taken


def _covers(value: str, _first: bool, wide: int, tall: int) -> bool:
    """竖着并了几行的名字（「白酒」管销售量、生产量、库存量三行，药名管几个适应症）：每一行都写上，单看一行也知道是谁的。"""
    return tall > 1 and wide == 1 and 0 < len(value) <= 40 and not numeric(value)


_DIGITS = re.compile(r"[-−–—(（]?[\d,.]++[)）%％]?")
_WHOLE_NUMBER = re.compile(r"[-−–—(（]?(?:\d{1,3}(?:,\d{3})++|\d++)(?:\.\d++)?[)）%％]?")


# 窄格子里折成几行的日期：「2026」「年 4」「月」「29」「日」
_DATES_IN_PIECES = re.compile(
    r"(?:(?:19|20)\d\d(?:年\d{1,2}月(?:\d{1,2}日)?|([/.\-])\d{1,2}\1\d{1,2}(?!\d))[至到\-－—–~～、，,]?)++(?:至?今)?")


def _unruled_rows(cells: dict) -> bool:
    """线没有把每一行、每一列都隔开，几行、几列的数落在同一格里。留给按空隙分列的那条路，一行一行地排。

    一种只画了竖线，一整列的数都在一格里；一种隔几行才画一道线（年报正文里垫底色的表），「43,245」和下一行的「54,685」
    会连成「43,24554,685」，年份和它下面的数连成「2025年3,793」。格子窄、一个数折成几行的（「1,471,」「941,96」「0.01」）
    不算：有一行自己不成一个数，或者接起来是一个数，或者是一个日期。还有一种隔几列才画一道竖线，「367,812」和「-31.6%」左右排在一格里。
    """
    full: Counter = Counter()  # 每一排里，摞着六行以上的有几列；摞着两行以上的有几列
    few: Counter = Counter()
    beside = set()  # 哪几排有一格里左右排着两个数，隔得很开
    for (row, _col), chars in cells.items():
        lines = to_lines(chars) if len(chars) >= 6 else []
        figures = [ln for ln in lines if all(numeric(s.text) for s in ln.segs) and not YEAR.match(ln.text)]
        if not figures or _DATES_IN_PIECES.fullmatch("".join(s.text for ln in lines for s in ln.segs).replace(" ", "")):
            continue
        # 「40%-70%」挨在一起，是一个区间，不算两列
        wide = max(1 + sum(b.x0 - a.x1 > 0.3 * ln.em for a, b in pairwise(ln.segs)) for ln in figures)
        if any(b.x0 - a.x1 > 1.5 * ln.em for ln in figures for a, b in pairwise(ln.segs)):
            beside.add(row)
        if len(figures) >= 6 and len(chars) >= 24:
            full[row] += wide
        if any(_DIGITS.fullmatch(ln.text) and not _WHOLE_NUMBER.fullmatch(ln.text) for ln in lines):
            continue
        whole = "".join(ln.text for ln in figures).strip("()（）-−–—－%％")
        if (figures[0] is not lines[0] and _YEAR.search(lines[0].text)
                or len(figures) >= 2 and not _ONE_FIGURE.fullmatch(whole)):
            few[row] += wide
    rows = len({row for row, _ in cells})
    return (any(count >= 2 for count in full.values()) or sum(count >= 2 for count in few.values()) >= 0.2 * rows
            or len(beside) >= max(3, 0.5 * rows))


def _bisect(edges, v: float) -> int:
    at = 0
    for i in range(len(edges) - 1):
        if v >= edges[i]:
            at = i
    return at


_SENTENCE = re.compile(r"[。●；]|www\.|https?:")  # 整句话、网址，不是列名
# 「是否分配或转增 | 是」：答案，也不是列名
_ANSWER = re.compile(r"[√☑□\s]*+(?:是|否|不?[适適]用|无|無)(?:[√☑□\s]++(?:是|否|不?[适適]用))*+|[-–—/]")


_DASHES = re.compile(r"[-—–－]{1,3}")


def _header_depth(grid, keep_r, keep_c) -> int:
    depth = 0
    for at, r in enumerate(keep_r[:5]):
        row = [grid[r][c][0] for c in keep_c]
        # 翻到下一页的任职表，几行里没有一个数：两行都写着「董事 | 至今」，各是各的格子，是正文，不是两层列名
        if at and sum(1 for c in keep_c[1:] if grid[r][c][0] and grid[r][c][3] == grid[keep_r[at - 1]][c][3] == 1
                      and grid[r][c][0] == grid[keep_r[at - 1]][c][0]) >= 2:
            depth = at - 1
            break
        if len(row) == 2 and _ANSWER.fullmatch(row[1]) or any(_SENTENCE.search(v) for v in row[1:]):
            break
        # 除了第一格都空着、画着短横：「一、账面原值：」「其中：」「一、持续的公允价值计量 | -- | --」是正文的头一行
        dashes = any(row[1:]) and all(not v or _DASHES.fullmatch(v) for v in row[1:])
        if dashes or (at and row[0] and grid[r][keep_c[0]][1] and not any(row[1:]) and not _WHEN.search(row[0])
                      and not _UNIT_LINE.match(row[0]) and not _ONLY_UNIT.fullmatch(row[0])):
            break
        if any(NUMBER.match(v) and not YEAR.match(v) or _CUT_FIGURE.fullmatch(v) for v in row[1:]):
            break
        depth += 1
        # 并着几行的空格子，只有左上角那一格是表头的；右边的（伊利的网址）是上一页接下来的，这几行各是各的
        if not any((grid[r][c][2] > 1 or grid[r][c][3] > 1) and (c == keep_c[0] or grid[r][c][0]) for c in keep_c):
            break
    # 列名底下通栏的一行（「一、合营企业」「二、联营企业」）也是小标题。印在列名上面的才是表名
    while depth > 1 and len({grid[keep_r[depth - 1]][c][0] for c in keep_c}) == 1:
        depth -= 1
    # 翻到下一页，从小标题起的：「流动负债：」通栏一行，没有哪一格是列名，不是表头。
    named = any(grid[r][c][0] not in ("", grid[r][keep_c[0]][0]) for r in keep_r[:depth] for c in keep_c[1:])
    return depth if named else 0


def _room(chars: list, right: float) -> float:
    """一格里最后一行字的右边还放得下几个字。空的格子不算。"""
    lines = to_lines(chars) if any(ch.c != " " for ch in chars) else []
    return (right - 6.5 - lines[-1].x1) / lines[-1].em if lines else float("inf")  # 格子里左右各留五六点的空


def _whole_range(cell: str) -> str:
    """「4,679 -5,867」「2.24% -4.50%」：一格里的「几到几」，切数的时候从中间隔开了，照原样连着写，免得看成一个负数。"""
    found = _PARTED_RANGE.fullmatch(cell)
    return f"{found[1]}{found[2]}{found[3]}{found[2]}" if found else cell


def _cell_text(chars: list) -> str:
    out, before = "", ""
    parts = [_whole_range(line.text.replace("  ", " ")) for line in to_lines(chars)]
    # 格子窄到一行只放得下一两个数字：「105,9 | 9 | 5,3 | 3 | 0.7 | 6」竖着是一个数，两个 9 不分开
    single = _FOLDED_FIGURE.fullmatch("".join(parts)) is not None
    for part in parts:
        # 一格里一行一个：「2.21-4.49」「1.64-24.14」，「董事」「董事」。「1,00」「0,00」「0,00」「0.00」是一个数折了行
        piece = re.fullmatch(r"[\d,.]+", part) and (re.match(r"0\d", part) or not _WHOLE_NUMBER.fullmatch(part))
        apart = (re.search(r"[A-Za-z,;]$", out) and re.match(r"[A-Za-z(]", part)
                 or part == before and not piece and not single
                 or _ENDS_IN_DATE.search(out) and _WHOLE_DATE.match(part)  # 「2023/12/13」底下是「2024/3/27」
                 or _RANGE.fullmatch(before) and _RANGE.fullmatch(part))
        out, before = out + (" " if apart else "") + part, part
    return out.strip()


_WHOLE_DATE = re.compile(r"(?:19|20)\d\d(?:年\d{1,2}月\d{1,2}日|([/.-])\d{1,2}\1\d{1,2}(?![\d/.-]))")
_ENDS_IN_DATE = re.compile(rf"(?<!\d){_WHOLE_DATE.pattern}$")
_FOLDED_FIGURE = re.compile(r"[-−–—(（]?\d{1,3}(?:(?:,\d{3})++(?:\.\d{0,2})?|(?:,\d{3})*+(?:,\d{0,2}|\.\d{1,2}))[)）]?")


# ---------------------------------------------------------------- 没有框线、靠对齐排的表


_ITS_NOTE = re.compile(r"附?[注註]\s?\d{1,2}")


def _is_row(line: Line, left: float, right: float) -> bool:
    """右边至少有一个数，前面是项目名或者也是数。一行里的数全是年份、日期的是表头。"""
    floor = left + 0.2 * (right - left)
    figures = [s for s in line.segs if numeric(s.text) and s.x1 > floor]
    if not figures or all(YEAR.match(s.text) for s in figures):
        return False
    if all(s.text.endswith("年") for s in figures) and (line.x0 > floor or _by_term(figures)):
        return False  # 按期限分的列名折成两行：「1个月 | 3个月 | 1年」，底下是「至3个月 | 至1年 | 至5年」
    if len(line.segs) == 1:
        return line.x0 > floor
    reason = _reason(line)
    words = [s for s in line.segs[1:] if s is not reason and not numeric(s.text) and not NOTE_REF.match(s.text)
             and not _ITS_NOTE.fullmatch(s.text)  # 「65.76 | 注2」
             and s.text not in ("/", "／", "╱")]  # 「126,668 | / | / | 2.65 | /」：斜杠是没有数的格子
    if any(len(s.text) > 26 for s in words):
        return False
    if len(figures) > 1:  # 「012680038 | 2026年1月6日 | 2026年1月7日 | 10 | 1.51%」：发行日、起息日也是一格一格的数
        words = [s for s in words if not _A_DAY.fullmatch(s.text)]
    return len(figures) >= len(words)


def _by_term(figures: list[Seg]) -> bool:
    """「于2025年12月31日 | 1年 | 5年 | 10年」：三个以上的年数一个比一个长，是按期限分的列名，左边的日期管着整张表。"""
    terms = [float(m[0]) for s in figures if (m := re.match(r"\d+(?:\.\d+)?", s.text))]
    return len(terms) > 2 and all(a < b for a, b in pairwise(terms))


def _reason(line: Line) -> Seg | None:
    """一行最右边、数后面的那截说明：「衍生金融资产 | 30,002 | 68,698 | (56.3) | 主要是平安银行受市场波动影」。"""
    *before, last = line.segs
    if numeric(last.text) or len(before) < 2 or not numeric(before[-1].text) or last.x0 < before[-1].x1 + 0.2 * line.em:
        return None  # 「1,900 – 2,000 | 家 2,500 – 2,600 家」紧挨着的是单位
    return last if re.search(r"[\u4e00-\u9fff]{2}|\d年\d{1,2}月", last.text) else None


def _reason_goes_on(line: Line, reason: Seg | None, numbers_from: float) -> bool:
    """说明折了行：这一行的字都在说明那一列里，左边最多再有折了行的项目名。"""
    if reason is None:
        return False
    *before, last = line.segs
    return (last.x0 >= reason.x0 - 0.5 * line.size and not numeric(last.text)
            and len(before) <= 1 and all(s.x1 <= numbers_from for s in before))


def _cells_go_on(lines: list[Line], flags: list[bool], at: int, numbers_from: float) -> bool:
    """两列数中间写字的那一格折了行：「主要为固定资产」底下的「处置收益」，紧贴着上一行，左边对齐。"""
    line, above = lines[at], lines[at - 1]
    notes = [s for s in line.segs if s.x0 > numbers_from]
    return (bool(notes) and all(s in notes or s.x1 <= numbers_from for s in line.segs)
            and _sticks_up(lines, flags, at) and all(not numeric(s.text) and any(
                abs(s.x0 - w.x0) < 0.6 * line.em and not numeric(w.text) for w in above.segs) for s in notes))


def _label_only(line: Line, left: float, numbers_from: float) -> bool:
    """表里的小标题或折行的项目名：一截字，在数字列左边，不是一句完整的话。"""
    if len(line.segs) == 2 and line.segs[0].text == line.segs[1].text and line.segs[0].x1 < numbers_from:
        return True  # 左右两头都印着项目名的表，两头一起折行
    if len(line.segs) != 1 or line.x1 > numbers_from + 0.5 * line.size:
        return False
    # 括号还没合上，是项目名折了行：「（每股面值0.00002美元；」
    return not re.search(r"[。；]$", line.text) or len(line.text) <= 14 or bool(re.search(r"[（(][^）)]*$", line.text))


_NOTES_HEAD = re.compile(r"^(?:附\s*[注註]|[注註][释釋]|Notes?)$", re.I)


def _header_like(line: Line, left: float, numbers_from: float, numbers_to: float) -> bool:
    text = line.text
    if re.search(r"[。；]$", text) or len(text) > max(110, 14 * len(line.segs)) or _is_row(line, left, numbers_to):
        return False
    # 数只印在每一期最右边那一列的，头一期的名字伸到了左边；几期的名字挨得紧，连成了一截，也是几遍一样的字
    if _PERIODS_IN_ROW.fullmatch(text.strip()) or len(line.segs) == 1 and _SAID_AGAIN.fullmatch(
            text.replace(" ", "")):
        return line.x1 >= numbers_from
    slack = 3.2 * line.size
    if len(line.segs) == 1 and _WIDE_UNIT.fullmatch(text):
        slack *= 2  # 单位、「（未经审核）（未经审核）」居中印在年份底下，字比两列数还宽，往左伸得更多
    elif len(_YEAR.findall(text)) > 1:
        slack *= 1.3  # 「（2026年9月30日）（2025年12月31日）」也是
    if line.x0 >= numbers_from - slack:  # 五六列的列名连着印成一截，字再多也没有标点
        return all(len(s.text) <= 40 or not re.search(r"[，,。；;]", s.text) for s in line.segs)
    # 最左边是「项目」「附注」这类列名，右边还有别的列名
    rest = [s for s in line.segs[1:] if not _NOTES_HEAD.match(s.text)]  # 「附注」一列常离数字很远
    if rest and len(line.segs[0].text) <= 16 and rest[0].x0 >= numbers_from - 6 * line.size:
        return line.x1 >= numbers_from and all(len(s.text) <= 40 for s in line.segs)
    # 项目名后面还有写字的列：「借款人 | 行业 | 贷款金额 | 占比」
    return _over_numbers(line, numbers_from)


def _corner(line: Line, above, below: Line, left: float, numbers_from: float, numbers_to: float) -> bool:
    """「项目」「附注」「截至6月30日止6个月」竖着居中，单占一行，夹在「2025年度 2024年度」和下一行「合并 公司」中间：
    也是表头。上面那一行没写年份的（「集团合并 | 寿险及健康险业务」），得和下一行挨着。"""
    if not isinstance(above, Line) or any(len(s.text) > 16 for s in line.segs) or line.x1 >= numbers_from:
        return False
    apart = (below.base - above.base) / max(line.size, below.size)
    return apart <= (3.4 if _YEAR.search(above.text) else 2.2) and _header_like(above, left, numbers_from, numbers_to)


_LONG_LABEL = 24  # 股本那一行的项目名（已授权多少股、已发行多少股）能折成二十行


_BOOK_TITLE = re.compile(  # 「未经审计简明综合全面亏损表」「合并现金流量表（续）」
    r"(?:未[经經][审審][计計核])?(?:中期)?(?:[简簡]明)?(?:中期)?(?:[综綜]合|合[并併])\S{2,14}表(?:[（(][续續][）)])?")


_UNIT_NOTE = re.compile(r"[（(]?(?:金[额額]|[货貨][币幣])?[单單]位[:：]")
# 一家一行「某某投资管理有限公司 | 10,000万元人民币」：是表里的行。当成列名会并成一格，重复的几个数就丢了
_PAID = re.compile(
    r"\d[\d,]*(?:\.\d+)?\s?[百千]?[万萬亿億]?(?:元?人民[币幣]|[美港日欧歐韩韓]?元|港[币幣]|日[圆圓]|英[镑鎊])")
_NUMBERED_HEADING = re.compile(
    r"(?:\d{1,2}(?:\.\d{1,2})+|(?:\d{1,2}|[一二三四五六七八九十]{1,3})[、．]|[（(](?:\d{1,2}|[一二三四五六七八九十]{1,3})[）)])\s*[\u4e00-\u9fff]")


_JOINED_NAMES = re.compile(
    r"(?:[^，。；（）()]{2,16}[（(][%％][）)]){2,}+|(?:(?:\d{4}|[零〇一二三四五六七八九]{4})年\s*+){2,}+")


def _over_numbers(line: Line, numbers_from: float) -> bool:
    """数字列上方排着两截以上的短字：「资产 | 附注 | 2025年12月31日 | 2024年12月31日」。
    左边那截字长的，上方几截得都是年份、单位：「本集团于某某投资的对账 | 人民币百万元 | 人民币百万元」。"""
    over = [s for s in line.segs if s.x1 > numbers_from]
    # 「库存量生产量比上年增减（%）销售量比上年增减（%）」「二零二一年二零二二年」：挨得紧，几个列名连成了一截
    packed = [bool(_JOINED_NAMES.fullmatch(s.text)) for s in line.segs]
    short = [long or len(s.text) <= 16 for s, long in zip(line.segs, packed, strict=True)]
    return bool(over) and (len(over) > 1 or packed[-1]) and all(short[-len(over):]) and (
        all(short) or all(_PERIOD.search(s.text) for s in over))


def _names_above(out: list, first: Line, left: float, numbers_from: float, numbers_to: float, reach: float = 3.4,
                 *, loose: bool = True) -> tuple[list[Line], list[Line], int]:
    """从第一行数往上找列名：(列名那几行, 列名和第一行数之间的小标题, 从 out 的第几个起归这张表)。

    中间可以隔几行小标题（资产、流动资产）。股东权益那一截最前面是一条普通股的说明，折成十几行，里面有句号、分号：
    loose 时只要没伸到数字列上就跳过去，上面得真有两列以上的列名才算数，不然按严的再找一遍。
    reach：两行隔多远还算挨着，按字高算。
    """
    heads: list[Line] = []
    labels: list[Line] = []
    h = len(out)
    below = first
    columns = [(s.x0, s.x1) for s in first.segs if s.x0 >= numbers_from - 1]
    while h > 0 and isinstance(out[h - 1], Line):
        line = _cells_apart(out[h - 1], columns)  # 「可供使用净额实际使用净额尚未动用净额」
        gap = (below.base - line.base) / max(line.size, below.size)
        # 有的报表表头和第一行之间空一大截。单独一截、在列名上面又隔得远的，是标题底下印的日期（毛戈平的资产负债表）
        over = _over_numbers(line, numbers_from) and not (heads and len(line.segs) == 1)
        if gap > (6 if over else min(reach, 3.4) if heads else reach):
            break
        if heads and len(line.segs) == 1 and line.x1 > numbers_from and _BOOK_TITLE.fullmatch(line.text):
            break  # 报表名居中印在列名上面，是标题；印在项目名那一列上的是表头第一格
        if any(_UNIT_NOTE.match(s.text) or _PAID.fullmatch(s.text) for s in line.segs) or (
                heads and len(line.segs) == 1 and _NUMBERED_HEADING.match(line.text)):
            break  # 「单位：百万元」靠右印在最后一列上面，「1、按照行业划分的营业收入」从数字列上面起头：都在表外面
        # 「占各项贷款的」「借款人 行业 金额」「比重（%）」：竖着居中，几行互相错开半行，是同一层表头
        # 图上的「▲2.5%」、上一行里居中的「无」不算
        level = heads and below.base - line.base < 0.9 * min(line.em, below.em) and all(
            len(s.text) <= 16 and (not numeric(s.text) or s.text.endswith("年")) and not _ANSWER.fullmatch(s.text)
            and not re.search(r"\d[%％]", s.text) for s in line.segs)
        if level or heads and _same_ends(line, below) or _header_like(line, left, numbers_from, numbers_to) or (
                heads and h > 1 and _corner(line, out[h - 2], below, left, numbers_from, numbers_to)):
            heads.insert(0, line)
        elif not heads and len(labels) < _LONG_LABEL and (
                _label_only(line, left, numbers_from) or len(line.segs) == 1 and line.text.endswith("：")
                or loose and line.x1 <= numbers_from + 0.5 * line.size):
            labels.insert(0, line)
        else:
            break
        below = line
        h -= 1
    if loose and labels and not any(len(line.segs) > 1 for line in heads):
        return _names_above(out, first, left, numbers_from, numbers_to, reach, loose=False)
    return (heads, labels, h) if heads else ([], [], len(out))


def _same_ends(line: Line, below: Line) -> bool:
    """「Liability component | Equity component | Total」紧压着「HK$ million | HK$ million | HK$ million」。

    几截一样多，一截对一截靠右对齐：英文列名长，照字数认会漏掉。
    """
    return len(line.segs) == len(below.segs) > 1 and below.base - line.base < 1.6 * below.size and all(
        abs(a.x1 - b.x1) <= 1.5 and not numeric(a.text) for a, b in zip(line.segs, below.segs, strict=True))


def _level_rejoined(lines: list[Line], left: float, right: float) -> list[Line]:
    """同一排的字高低差了小半个字，读成两行：「第三方 1年以内」「国网某省电力公司 902 7」。左右错得开的，并回一行。"""
    out: list[Line] = []
    for line in lines:
        above = out[-1] if out else None
        em = min(above.em, line.em) if above else 0
        if (above and above.page == line.page and 0 <= line.base - above.base < 0.5 * em
                and max(above.em, line.em) < 1.2 * em
                and not any(a.x0 < b.x1 + 0.3 * em and b.x0 < a.x1 + 0.3 * em for a in above.segs for b in line.segs)):
            segs = sorted(above.segs + line.segs, key=lambda s: s.x0)
            wide = max(above, line, key=lambda ln: sum(numeric(s.text) for s in ln.segs))
            both = Line(segs, min(above.y0, line.y0), max(above.y1, line.y1), wide.base, wide.size, wide.page,
                        above.bold and line.bold, wide.em)
            if _is_row(both, left, right) or all(_ONLY_UNIT.fullmatch(s.text) for s in line.segs):
                out[-1] = both
                continue
        out.append(line)
    return out


_ITS_YEAR = re.compile(r"(?:19|20)\d\d年")
_A_DAY = re.compile(rf"{_ITS_YEAR.pattern}\d{{1,2}}月\d{{1,2}}日")
_ITS_DAY = re.compile(r"\d{1,2}月(?:\d{1,2}日)?(?:或?之?前|或之[后後])?|或?之前|或之[后後]")
_TILL_A_DAY = re.compile(rf"{_A_DAY.pattern}(?:或?之前)?")


def _cut_alike(lines: list[Line]) -> list[Line]:
    """一个数和它旁边一格挨得近，读成了一截，断开：「890 自授出日起0.5年至4.5年」，上下几行在同一个地方是断开的；
    「4,574（附注2）2024年12月31日」，数后面就是一个整日期。"""
    out: list[Line] = []
    for k, line in enumerate(lines):
        segs: list[Seg] = []
        for n, seg in enumerate(line.segs):
            at = None
            if re.match(r"[\d(（+-]", seg.text):
                near = [(one.x1, two.x0) for ln in lines[max(k - 5, 0):k + 6] if ln.page == line.page and ln is not line
                        for one, two in pairwise(ln.segs) if numeric(one.text)]
                at = next((i for i, (a, b) in enumerate(pairwise(seg.chars), start=1) if (
                    b.x0 - a.x1 > 0.42 * line.em
                    and any(max(abs(x1 - a.x1), abs(x0 - b.x0)) <= 0.2 * line.em for x1, x0 in near)
                    or n and b.c in "12" and _TILL_A_DAY.fullmatch(join_chars(seg.chars[i:])))
                    and numeric(join_chars(seg.chars[:i]))), None)
            segs += [seg] if at is None else [_seg(seg.chars[:at]), _seg(seg.chars[at:])]
        out.append(replace(line, segs=segs) if len(segs) > len(line.segs) else line)
    return out


_POINTS_ABOVE = re.compile(r"^\D{0,6}\d[\d,.]*\s?[个個]$")
_POINTS_BELOW = re.compile(r"^百分[点點]")


def _points_rejoined(lines: list[Line]) -> list[Line]:
    """「下降0.01个」「百分点」在窄列里折成两行，印在同一行的上半截、下半截：接成一格。

    不接，上半截单占一行，会被当成下面那一行的列名，一张表碎成一行一张。
    """
    out: list[Line] = []
    for line in lines:
        above = out[-1] if out else None
        if above is None or line.base - above.base > 2.2 * line.size:
            out.append(line)
            continue
        for seg in [s for s in line.segs if _POINTS_BELOW.match(s.text)]:
            half = next((s for s in above.segs if _POINTS_ABOVE.match(s.text)
                         and min(s.x1, seg.x1) - max(s.x0, seg.x0) > 0.5 * min(s.x1 - s.x0, seg.x1 - seg.x0)), None)
            if half is None:
                continue
            whole = Seg(half.chars + seg.chars, min(half.x0, seg.x0), max(half.x1, seg.x1), half.text + seg.text)
            keep, drop = (above, line) if len(line.segs) == 1 else (line, above)
            keep.segs = [whole if s is half or s is seg else s for s in keep.segs]
            drop.segs = [s for s in drop.segs if s is not half and s is not seg]
        if not above.segs:
            out.pop()
        if line.segs:
            out.append(line)
    return out


_UNIT_BELOW = re.compile(r"(?:人民[币幣]|港[币幣])?(?:[百千][万萬]?)?[美港]?元")
_FOR_UNITS = re.compile(r"\(?\d[\d,]*(?:\.\d+)?\)?(?:百[万萬])?")


def _units_rejoined(lines: list[Line]) -> list[Line]:
    """每个数底下各印着一行「百万港元」的（泡泡玛特的募资用途表）：接到数后面，右边那一列折下来的日期也接上。

    不接，一行数、一行单位，一张表碎成一行一张。列名底下的「人民币千元 | 人民币千元」也长这样，它上面那一行是年份。
    一页里多半的数是这么印的才算。
    """
    cut = [[_pieces(seg, line.em) for seg in line.segs] for line in lines]
    rows = [[piece for pieces in row for piece in pieces] for row in cut]
    cells = [line.segs for line in lines]
    figures = joined = 0
    for k, line in enumerate(lines):
        tops = [s for s in rows[k] if _FOR_UNITS.fullmatch(s.text) and not YEAR.match(s.text)]
        if not tops or len(rows[k]) < 3:
            continue
        figures += 1
        words = [s for s in rows[k] if s not in tops and s.x0 > tops[0].x1]
        whole = {id(s): [s] for s in tops + words}
        for j in range(k + 1, min(k + 3, len(lines))):  # 「2025年 / 12月31日 / 之前」：单位那一行底下可能还有半行
            if lines[j].page != line.page or not 0 < lines[j].base - lines[j - 1].base <= 1.6 * line.size:
                break
            units = [s for s in rows[j] if _UNIT_BELOW.fullmatch(s.text)]
            dates = [s for s in rows[j] if s not in units and s.x0 > tops[0].x0]
            homes = [next((a for a in tops if abs(a.x1 - s.x1) <= 0.6 * line.em), None) for s in units]
            homes += [next((a for a in words if min(a.x1, s.x1) > max(a.x0, s.x0)), None) for s in dates]
            if None in homes or not homes or bool(units) != (j == k + 1):
                break
            joined += len(units)
            for s, home in zip(units + dates, homes, strict=True):
                whole[id(home)].append(s)
            cells[j] = _without(cut[j], units + dates)
            cells[k] = _without(cut[k], tops + words) + [_seg([c for s in whole[id(a)] for c in s.chars])
                                                         for a in rows[k] if id(a) in whole]
    if joined < max(4, 1.2 * figures):
        return lines
    return [line if segs is line.segs else replace(line, segs=segs)
            for line, segs in zip(lines, cells, strict=True) if segs]


def _without(cut: list[list[Seg]], taken: list[Seg]) -> list[Seg]:
    """切成小截的一行，拿走几截以后剩下的：本来是一截的还是一截（「(i) 用于…」）。"""
    left = [[s for s in pieces if s not in taken] for pieces in cut]
    return [_seg([c for s in pieces for c in s.chars]) for pieces in left if pieces]


def _sides(line: Line, a: float, b: float) -> tuple[list[Seg], list[Seg]] | None:
    """只有项目名、只有说明，中间放数的地方空着的一行：（项目名, 说明）。项目名后面还可以有两列字：注册地、注册资本。"""
    name = [s for s in line.segs if s.x1 <= a + 1]
    told = [s for s in line.segs if s.x0 >= b - 0.5 * line.size and re.search(r"[\u4e00-\u9fff]", s.text)]
    return (name, told) if len(name) <= 3 and len(told) <= 1 and len(name) + len(told) == len(line.segs) else None


def _beside(line: Line, row: Line) -> bool:
    """这一行全是字，都排在那一行数的旁边，没有压着哪个数。"""
    return not any(numeric(s.text) for s in line.segs) and not any(
        s.x0 < f.x1 and f.x0 < s.x1 for s in line.segs for f in row.segs if numeric(f.text))


def _centred_rejoined(lines: list[Line], left: float, right: float) -> list[Line]:
    """说明折成两行，数竖着居中，印在两行说明的正中间：上半句在数的上面，下半句在数的下面，隔不到一行。

    「主要是取得子公司及其他营业单位支付的现」「投资活动产生的现金流量净额 -47,392,554,262 47.01」「金增加所致」。
    按行读，一行数碎成三行。每一行说明归离它最近的那一行数，项目名折行的也一样，接成一格。夹在两个数中间的字
    （「下降15.11个」「百分点」）上下各有一行时也接。
    """
    def close(i, k, most=0.85):  # 按字宽量：有的字体高出字宽三成，按字高量，上下两行都算挨着
        return 0 <= k < len(lines) and abs(lines[k].base - lines[i].base) < most * lines[i].em

    zones: dict[int, tuple[float, float]] = {}  # 有数的行：数从哪里开始、到哪里为止
    for i, line in enumerate(lines):
        figures = [s for s in line.segs if numeric(s.text)]
        if len(figures) >= 2 and _is_row(line, left, right):
            zones[i] = figures[0].x0, figures[-1].x1
    centred = {i for i, at in zones.items() if all(
        close(i, k) and k not in zones and (_sides(lines[k], *at) or _beside(lines[k], lines[i]))
        for k in (i - 1, i + 1))}
    if not centred:
        return lines
    parts: dict[int, list[tuple[Line, list[Seg], list[Seg]]]] = defaultdict(list)
    for k, line in enumerate(lines):
        if k in zones:
            continue
        near = [*[i for i in range(max(0, k - 3), k) if i in zones][-1:],
                *[i for i in range(k + 1, min(len(lines), k + 4)) if i in zones][:1]]
        if not near:
            continue
        i = min(near, key=lambda i: abs(lines[i].base - line.base))
        sides = _sides(line, *zones[i])
        own_name = lines[i].segs[0].x1 <= zones[i][0] + 1 and not numeric(lines[i].segs[0].text)
        if sides and (close(i, k) or sides[1] and close(i, k, 2.0)) and not (
                sides[0] and own_name and not close(i, k)):
            parts[i].append((line, *sides))
        elif i in centred and close(i, k) and _beside(line, lines[i]):
            parts[i].append((line, line.segs, []))
    gone = {id(line) for found in parts.values() for line, _, _ in found}
    for i, found in parts.items():
        row = lines[i]
        told = [s for s in row.segs if s.x0 >= zones[i][1] - 0.5 * row.size and not numeric(s.text)]
        words = [s for s in row.segs if s not in told and not numeric(s.text)]
        ordered = sorted([*found, (row, words, told)], key=lambda p: p[0].base)
        cells = [*_by_column([s for _, names, _ in ordered for s in names]), *(s for s in row.segs if numeric(s.text))]
        row.segs = [*sorted(cells, key=lambda s: s.x0), *_one_seg([s for _, _, reasons in ordered for s in reasons])]
    return [line for line in lines if id(line) not in gone]


def _by_column(segs: list[Seg]) -> list[Seg]:
    """折成几行的几列字，上下对着的接成一格：「中国某银行（印度尼 | 3.71万亿」「西亚）有限公司 | 印尼盾」。"""
    columns: list[list[Seg]] = []
    for seg in segs:
        column = next((c for c in columns if any(seg.x0 < s.x1 and s.x0 < seg.x1 for s in c)), None)
        if column is None:
            columns.append([seg])
        else:
            column.append(seg)
    return [seg for column in sorted(columns, key=lambda c: c[0].x0) for seg in _one_seg(column)]


def _one_seg(segs: list[Seg]) -> list[Seg]:
    if len(segs) < 2:
        return segs
    text = ""
    for seg in segs:
        text = join_text(text, seg.text)
    return [Seg([c for s in segs for c in s.chars], min(s.x0 for s in segs), max(s.x1 for s in segs), text)]


def _side_names(lines: list[Line]) -> list[Line]:
    """一段行名左边另有一栏，竖着居中写着这一段叫什么（「技能、知识及」「专业经验」，夹在「(h) 信息管理」
    「(i) 投资者关系」的行距里）：挪到这一段前面，写成一行。
    只看夹在当中、比两边的行名都靠左的字，它们的当中得正好是这一段的当中。"""
    out = list(lines)
    k = 1
    while k < len(out) - 1:
        side, column = out[k], out[k - 1].x0
        if len(side.segs) > 1 or side.x1 > column - 2 or len(side.text) > 12 or any(c.isdigit() for c in side.text):
            k += 1
            continue
        first, last, names = k - 1, k, [side]
        while first and abs(out[first - 1].x0 - column) <= 1.5:
            first -= 1
        while last + 1 < len(out):
            line = out[last + 1]
            if len(line.segs) == 1 and line.x1 <= column - 2 and abs(line.x0 - side.x0) <= 1.5:
                if line.base - names[-1].base > 2 * side.size:
                    break  # 隔着几行的，是另一段的名字（「美元」管两行，「港币」管两行）
                names.append(line)
            elif abs(line.x0 - column) > 1.5:
                break
            last += 1
        rows = [line for line in out[first:last + 1] if not any(line is name for name in names)]
        middle = sum(name.base for name in names) / len(names)
        if len(rows) >= 4 and out[last] is rows[-1] and all(len(row.segs) > 1 for row in rows) and (
                abs(middle - (rows[0].base + rows[-1].base) / 2) <= 0.2 * side.size
                and all(abs(row.base - name.base) > 0.25 * side.size for row in rows for name in names)):
            text = ""
            for name in names:
                text = join_text(text, name.text)
            seg = Seg([c for name in names for c in name.segs[0].chars], side.x0, max(n.x1 for n in names), text)
            top = rows[0]
            half = (rows[1].base - top.base) / 2
            side = replace(side, segs=[seg], base=top.base - half, y0=top.y0 - half, y1=top.y1 - half)
            out[first:last + 1] = [side, *rows]
            k = last + 1
        else:
            k += 1
    return out


def _dates_rejoined(lines: list[Line]) -> list[Line]:
    """窄列里的日期折成两三行：「2027年」「12月31日」「或之前」，接成一格。

    数和头一截排在一行的（泡泡玛特的「86.5 | 2023年」），后面几截接上去，旁边剩下折下来的项目名、下一项的数。
    数和后一截排在一行、头一截旁边只有项目名的（农夫山泉的「品牌建设 | 2027年」「2,344 | …… | 12月31日」），
    两行并成一行。
    """
    out: list[Line] = []
    above, base = None, 0.0  # 日期还没写完的那一行，写到了哪里
    for line in lines:
        if above and line.base - base > (1.6 if _ITS_YEAR.fullmatch(above.segs[-1].text) else 2.2) * line.size:
            above = None
        *counts, end = _pieces(line.segs[-1], line.em)
        if counts and all(numeric(part.text) for part in counts) and (
                _ITS_YEAR.fullmatch(end.text) or above and _ITS_DAY.fullmatch(end.text)):
            line = replace(line, segs=[*line.segs[:-1], *counts, end])  # 「343.9 2024年」是挨着的两格
        *before, last = line.segs
        if above and _ITS_DAY.fullmatch(last.text) and abs(above.segs[-1].x0 - last.x0) <= 1.5 * line.em and (
                last.text[0] in "或之" or _ITS_YEAR.fullmatch(above.segs[-1].text)):
            *names, year = above.segs
            whole = Seg([*year.chars, *last.chars], min(year.x0, last.x0), max(year.x1, last.x1),
                        join_text(year.text, last.text))
            counted = next((s.x0 for s in before if numeric(s.text)), None)
            if any(numeric(s.text) for s in names):
                above.segs[-1], base = whole, line.base
                if before:
                    out.append(replace(line, segs=before))
                continue
            if counted is not None and out[-1] is above and len(names) <= 1 and all(s.x1 < counted for s in names):
                if names and not numeric(before[0].text):
                    name, rest = names[0], before.pop(0)
                    names = [Seg([*name.chars, *rest.chars], min(name.x0, rest.x0), max(name.x1, rest.x1),
                                 join_text(name.text, rest.text))]
                above = out[-1] = replace(line, segs=[*names, *before, whole], y0=above.y0)
                base = line.base
                continue
        if len(line.segs) > 1 and (_ITS_YEAR.fullmatch(last.text) or _A_DAY.fullmatch(last.text)):
            line = above = replace(line, segs=list(line.segs))
            base = line.base
        out.append(line)
    return out


_NOTE_BELOW = re.compile(r"[（(]附?[注註] ?\d{0,2}[)）]")


def _notes_rejoined(lines: list[Line], left: float, right: float) -> list[Line]:
    """「2,601」底下的「（附注）」是这个数的注：跟到数后面。单占一行的不接，一张表从这里断开。"""
    out: list[Line] = []
    for line in lines:
        above = out[-1] if out else None
        notes = [seg for seg in line.segs if _NOTE_BELOW.fullmatch(seg.text)]
        rest = [seg for seg in line.segs if seg not in notes]  # 旁边折下来的半截项目名
        if above and notes and len(rest) <= 1 and 0 < line.base - above.base <= 1.6 * line.size and _is_row(
                above, left, right):
            over = [next((k for k, s in enumerate(above.segs) if numeric(s.text) and min(s.x1, note.x1) > max(
                s.x0, note.x0)), None) for note in notes]
            if None not in over and len(set(over)) == len(over):
                segs = list(above.segs)
                for k, note in zip(over, notes, strict=True):
                    segs[k] = Seg([*segs[k].chars, *note.chars], segs[k].x0, segs[k].x1, segs[k].text + note.text)
                out[-1] = replace(above, segs=segs)
                if rest:
                    out.append(replace(line, segs=rest))
                continue
        out.append(line)
    return out


def spaced_tables(lines: list[Line], left: float, right: float, rules: list) -> list:
    """把靠对齐排的表找出来。返回 [Table 或 Line]，顺序不变。"""
    out: list = []
    lines = _cut_alike(_side_names(lines))
    lines = _centred_rejoined(_units_rejoined(_points_rejoined(_level_rejoined(lines, left, right))), left, right)
    lines = _notes_rejoined(_dates_rejoined(lines), left, right)
    for line in lines:
        if len(line.segs) > 2 and _DOT.fullmatch(line.segs[0].text):
            dot, name, *rest = line.segs  # 「• | 持續公眾持股量規定 | 2025年8月」：圆点不是一列
            line.segs = [Seg([*dot.chars, *name.chars], dot.x0, name.x1, f"{dot.text} {name.text}"), *rest]
    n = len(lines)
    flags = [_is_row(ln, left, right) for ln in lines]
    i = 0
    while i < n:
        if told := _definitions(out, lines, i) or _worded_table(out, lines, i, left, rules):
            i = told
            continue
        if not flags[i]:
            out.append(lines[i])
            i += 1
            continue
        last, k = i, i + 1
        pitch = 1.5 * lines[i].size  # 表里最挤的行距
        numbers_from = _numbers_from(lines[i], left, right)
        reason = _reason(lines[i])
        while k < n:
            step = lines[k].base - lines[k - 1].base
            if step > 4.5 * lines[k].size:
                break
            if not flags[k] and lines[k].em > 1.2 * lines[i].em and step > 1.4 * pitch:
                break  # 字比表里的大，又空开了一截：是下一节的标题
            pitch = min(pitch, step)
            if flags[k]:
                numbers_from = min(numbers_from, _numbers_from(lines[k], left, right))
                last, reason = k, _reason(lines[k]) or reason
            elif step < 2.4 * lines[k].size and last == k - 1 and (
                    _reason_goes_on(lines[k], reason, numbers_from)
                    or _cells_go_on(lines[i:k + 2], flags[i:k + 2], k - i, numbers_from)):
                last = k
            elif k - last > _LONG_LABEL or not (_label_only(lines[k], left, numbers_from) or _shares_told(
                    lines[k:k + _LONG_LABEL], flags[k:k + _LONG_LABEL], lines[i:last + 1], numbers_from)):
                break
            k += 1
        top = max(at for at in range(i, last + 1) if flags[at])
        above, rows = lines[top], lines[i:top]
        while last + 1 < n and not flags[last + 1] and not numeric(above.segs[0].text) and _hangs_from(
                above, lines[last], lines[last + 1], numbers_from,
                [ln.segs[0].x1 for ln in rows if ln.segs[0].x1 < numbers_from],
                _sticks_up(lines[i:last + 3], flags[i:last + 3], last + 1 - i)):
            last += 1  # 最后一行的项目名折下来的半截，不留在表外面
        # 往上找表头；表头和第一行数之间可以隔几行小标题（资产、流动资产）
        body = lines[i:last + 1]
        numbers_to = max(s.x1 for ln, flag in zip(body, flags[i:last + 1], strict=False) if flag
                         for s in ln.segs if numeric(s.text))
        steps = sorted(b.base - a.base for a, b in pairwise(body))
        # 行距宽的报表，表头、「负债和股东权益」「流动负债」之间各空一行，隔得也跟着远
        reach = min(4.5, max(3.4, 2.25 * steps[len(steps) // 2] / lines[i].size)) if steps else 3.4
        heads, labels, h = _names_above(out, lines[i], left, numbers_from, numbers_to, reach)
        deep = min(len(heads), 9)  # 按国际准则调整的那几张表，列名折成十三行；九行再往上，有数的就不是列名
        while deep < min(len(heads), 14) and not _AMOUNT.search(heads[-deep - 1].text):
            deep += 1
        h += len(heads) - deep
        heads = heads[len(heads) - deep:]
        table = _build_spaced(heads, labels + body, [False] * len(labels) + flags[i:last + 1], left, right, rules)
        if table is None:
            out.append(lines[i])
            i += 1
            continue
        table.x0, table.x1 = min(ln.x0 for ln in body), max(ln.x1 for ln in body)
        if not table.header_rows:
            if _goes_on(out[:h], table):
                del out[h:]
                i = last + 1
                continue
            _borrow_names(out, table, numbers_from)
        del out[h:]
        _borrow_years(out, table, numbers_from)
        out.append(table)
        i = last + 1
    return _side_lists(out)


def _clear_columns(run: list[Line], em: float) -> list[list[float]]:
    """上下几行对得齐的几列：中间的缝每一行都空着。两格挨得紧、连成一截的（「2.45%至4.80% 人民币2亿元」）先断开。"""
    columns: list[list[float]] = []
    for a, b in sorted((p.x0, p.x1) for line in run for seg in line.segs for p in _pieces(seg, em)):
        if columns and a < columns[-1][1] + 0.5 * em:
            columns[-1][1] = max(columns[-1][1], b)
        else:
            columns.append([a, b])
    return columns


_IN_FIGURES = re.compile(  # 「1,234,000(L)」「0.35%」「人民币64亿元」「102」。「HER2」「CLDN18.2」「6月30日」不是
    r"\d,\d{3}|(?<![A-Za-z\d.])\d+\.\d|\d\s*[%％‰百千万萬亿億]|^[(（+\-–−]?\d+[)）]?$")


def _has_amount(text: str) -> bool:
    return not YEAR.match(text) and (numeric(text) or _IN_FIGURES.search(text) is not None)


_ALL_TOLD = re.compile(r"(?:[合总總小]\s*[计計]|[总總][额額数數])(?:$|[(（])")
_WENT = re.compile(r"^(?:[上提]升|上[涨漲]|增[加长長]|提高|下[降跌]|[减減]少|降低)")


def _is_worded(cells: Sequence[str]) -> bool:
    """这一列多半写着字、日期（「1年期LPR」「5亿美元」「2027/8/24」）。「下降0.73个百分点」「+14.1（29.7%）」还是数。"""
    filled = [cell for cell in cells if cell and not DASH.match(cell)]
    words = [cell for cell in filled if re.search(r"[^\W\d_]|\d{4}[/.-]\d{1,2}[/.-]\d", cell)
             and not numeric(_WENT.sub("", cell))]
    return 0 < len(filled) <= 2 * len(words)


def _fit(line: Line, columns: Sequence, until: float = 0) -> list[list[Char]] | None:
    """这一行各列写着哪些字。有一截搭着两列的、一格里有隔开的两截的，不是这么排的。

    打头的项目名长（「减：未摊销的发行成本」），伸到了右边几列上面，那几列空着、又都在 until 左边的，还是项目名。
    """
    row: list[list[Char]] = [[] for _ in columns]
    taken: dict[int, int] = {}
    for n, seg in enumerate(line.segs):
        for piece in _pieces(seg, line.em):
            over = [c for c, (a, b) in enumerate(columns) if min(piece.x1, b) - max(piece.x0, a) > 0.5]
            long = len(over) > 1 and not taken and over[0] == 0 and piece.x1 < until
            if not over or len(over) > 1 and not long or any(taken.get(c, n) != n for c in over):
                return None
            taken |= dict.fromkeys(over, -1 if long else n)
            row[over[0]].extend(piece.chars)
    return row


def _figure_ends(cell: list[Char]) -> float:
    """这一格写到哪里。「4,574（附注2）」括号里的附注不把这一列撑宽，不然就碰着下一列了。"""
    note = re.search(r"(?<=\d)[（(]附?[注註]\d{0,2}[)）]$", "".join(c.c for c in cell))
    return cell[note.start() - 1 if note else -1].x1


class _Worded:
    """格子里写着字的一张表：排得进 columns 这几列的各行，从 lines 的头一行起；头 close 行挨得紧。

    names 是列名那一行。words：全是字、没几个数的表（公司、注册地、业务性质），一格不空的才是单独一行。
    """

    def __init__(self, lines: list[Line], columns: list[list[float]], close: int, names: list[Seg],
                 words: bool = False) -> None:
        self.start, self.em, self.close, self.words = lines[0], lines[0].em, close, words
        self.lines, self.columns, self.named, self.names = lines, columns, columns, names
        self.until, count = 0.0, 0  # 写字的几列到哪里为止，后面是数
        while count < close or self.gap(count) <= 3.4 * self.start.size:
            if count == close:
                self.until = self._numbers_from()
            if (columns := self._wider(count)) is None:
                break  # 隔得太远、排不进这几列的，不是这张表的
            self.columns, count = columns, count + 1
        self.lines = lines[:count]
        self.cells = [_fit(line, self.columns, self.until) or [] for line in self.lines]
        self.read = [[join_chars(cell) if cell else "" for cell in row] for row in self.cells]  # 各行写着什么
        self.wide = [[cell[-1].x1 - cell[0].x0 if cell else 0 for cell in row] for row in self.cells]
        self.widest = [max(column) for column in zip(*self.wide, strict=True)]
        told = [row[0] for row in self.read if row[0].isdigit()]
        self.counted = len(told) > 2 and told == [str(n) for n in range(1, len(told) + 1)]  # 头一列是 1、2、3……
        self.half = [self._is_half(k) for k in range(count)]
        self.whole = [not self.half[k] and self._is_whole(k) for k in range(count)]
        # 两行挨着的，最近隔多远。比这近得多的是折下来的，写着数也算：「巴西雷亚尔」底下的「42.81亿元」
        steps = [(self.gap(k), self.whole[k - 1]) for k in range(1, count) if self.whole[k]]
        self.pitch = min([step for step, both in steps if both] or [step for step, _ in steps], default=0)
        self.whole = [whole or self._cut_short(k) for k, whole in enumerate(self.whole)]
        self.half = [half or not self.whole[k] and (
            self.gap(k) <= 0.7 * self.pitch and "" in self.read[k] and not self._heads_a_section(k)
            or self._stands_apart(k)) for k, half in enumerate(self.half)]

    def _numbers_from(self) -> float:
        rows = [_fit(line, self.columns) for line in self.lines[:self.close]]
        for (a, _), cells in zip(self.columns[1:], list(zip(*rows, strict=True))[1:], strict=True):
            filled = [_has_amount(join_chars(cell)) for cell in cells if cell]
            if sum(filled) * 2 > len(filled):
                return a
        return 0

    def _wider(self, k: int) -> list | None:
        """再读第 k 行以后，各列的左右。排不进去的是 None。

        前几行都空着的「注」，这一行头一回写着字，上面又有列名：多出一列来。列宽了以后上面有哪一行排不进去了的（夹在两张小表
        当中、伸到金额跟前的一句话），这一行是下一张表的。
        """
        line = self.lines[k]
        new = [p for seg in line.segs for p in _pieces(seg, line.em)
               if not any(min(p.x1, b) - max(p.x0, a) > 0.5 for a, b in self.columns)]
        if any(p.x0 < self.columns[0][1] or not any(
                min(p.x1, name.x1) - max(p.x0, name.x0) > 0.5 for name in self.names) for p in new):
            return None
        columns = sorted([*self.columns, *([p.x0, p.x1] for p in new)])
        cells = _fit(line, columns, self.until)
        if not cells or any(cell and cell[-1].x1 - cell[0].x0 > 26 * self.em for cell in cells[1:]):
            return None
        columns = [[min(a, cell[0].x0), max(b, _figure_ends(cell))] if cell and (c or cell[-1].x1 < columns[1][0])
                   else [a, b] for c, ((a, b), cell) in enumerate(zip(columns, cells, strict=True))]
        if any(b[0] < a[1] + 0.5 * self.em for a, b in pairwise(columns)) or columns != self.columns and any(
                _fit(above, columns, self.until) is None for above in self.lines[:k]):
            return None
        return columns

    def gap(self, k: int) -> float:
        """第 k 行离上一行多远。到了页底的、往回折的，算隔得远。"""
        step = self.lines[k].base - self.lines[k - 1].base if (
            k < len(self.lines) and self.lines[k].page == self.start.page) else 0
        return step if step > 0 else math.inf

    def _is_whole(self, k: int) -> bool:
        """是单独一行：有数，项目名不比第一行的靠左。头几行一格不空；后面的，写字的那几格可以空着。没写项目名的，是上一组
        的又一行（每格都写着），或者小计（只有数）。"""
        row = self.read[k]
        if self.words:
            return "" not in row and not _has_amount(row[0])
        amounts, blank = sum(map(_has_amount, row[1:])), row[1:].count("")
        if not amounts or not self.counted and (_has_amount(row[0]) or _MARK.match(row[0])):
            return False
        if k < self.close or not row[0]:
            late = len(self.columns) - len(self.named)  # 前几行都空着、后来才写字的几列
            return (k == 0 or self.gap(k) <= 1.6 * self.start.size) and (
                blank <= late or k > 0 and amounts > 1 and amounts + blank == len(row) - 1)
        return not blank or self.lines[k].x0 > self.start.x0 - 0.3 * self.em and (
            blank <= amounts or _ALL_TOLD.match(row[0]) is not None
            or amounts > 1 and all(map(_has_amount, row[-amounts:])))  # 「账面余额」只有最后几列的数

    def _cut_short(self, k: int) -> bool:
        """几组并排的表，最后一行只剩头一组：「广西 | 1 |  |  |  | 」。和上一行隔得同别的行一样开。"""
        said = [bool(cell) for cell in self.read[k]]
        return k > 0 and self.pitch > 0 and self.whole[k - 1] and abs(self.gap(k) - self.pitch) < 0.1 * self.em and (
            said == [True, True] + [False] * (len(said) - 2)) and numeric(self.read[k][1]) and all(
            numeric(row[1]) for row, whole in zip(self.read, self.whole, strict=True) if whole)

    def _is_half(self, k: int) -> bool:
        """是折下来的半句：有几格空着，没有单写着一个数的（「SOFR加」底下的「0.80%」不算）。写在项目名那一格的，别处不能有数。"""
        row, above = self.read[k], self.read[k - 1] if k else []
        alone = any(numeric(cell) and not (k and _MORE_TO_COME.search(above[c])) for c, cell in enumerate(row))
        return "" in row and not alone and not (
            row[0] and any(map(_has_amount, row[1:]))) and not self._heads_a_section(k)

    def _heads_a_section(self, k: int) -> bool:
        """「(d) 未办妥产权证书的固定资产」是底下一节的标题。"""
        return any(self.read[k][1:]) and _MARK.match(self.read[k][0]) is not None

    def rows(self) -> tuple[int, list[list[str]]]:
        """（排到第几行，排好的各行）。"""
        rows: list[list[str]] = []
        k = 0
        while k < len(self.read):
            below = k
            while rows and below < len(self.read) and self.half[below]:
                below += 1
            if below == len(self.read) or not self.whole[below]:
                for n in self._left_over(k, below):
                    if self._stands_apart(n):
                        rows.append(self.read[n])
                    else:
                        rows[-1] = _joined(rows[-1], self.read[n])
                    k = n + 1
                break
            if self._make_a_row(k, below):
                rows.append(_joined(*self.read[k:below]))
                k = below
                continue
            if (put := self._put(k, below)) is None:
                break
            upper = [""] * len(self.read[below])
            for n, where in zip(range(k, below), put, strict=True):
                if where == "上":
                    rows[-1] = _joined(rows[-1], self.read[n])
                elif where == "下":
                    upper = _joined(upper, self.read[n])
                else:
                    rows.append(self.read[n])
            rows.append(_joined(upper, self.read[below]))
            k = below + 1
        return k, rows

    def _make_a_row(self, k: int, below: int) -> bool:
        """夹着的几截合起来正好是一行：头一截写着项目名，数在后面几截里，上下两行自己都写全了。

        「增值税 | 按税法规定计算的销项税额，扣除 | 」底下「 | 当期允许抵扣的进项税额 | 6%、9%」。
        """
        parts = self.read[k:below]
        return len(parts) > 1 and all(parts[0][:2]) and not any(row[0] for row in parts[1:]) and (
            not any(map(_has_amount, parts[0])) and "" not in _joined(*parts)
            and "" not in self.read[k - 1] and "" not in self.read[below]
            and all(self._runs_on(n, n + 1, n, 1) for n in range(k, below - 1)))

    def spans(self, count: int) -> list[list[float]]:
        """排进来的头 count 行，各列写到哪里；一行都没写的是空的。底下读着像、又没排进来的（下一张表的列名）不算。"""
        first = self.columns[1][0]
        cells = [[cell for cell in column if cell and (c or cell[-1].x1 < first)]
                 for c, column in enumerate(zip(*self.cells[:count], strict=True))]
        return [[min(cell[0].x0 for cell in column), max(cell[-1].x1 for cell in column)] if column else []
                for column in cells]

    def _left_over(self, k: int, end: int) -> Iterator[int]:
        """最后一行底下、折下来的几截。"""
        for n in range(k, end):
            if not (self._name_hangs(k - 1, n) if self._only_name(n) else (
                    self._stands_apart(n) or self._beside(n, k - 1))):
                return
            yield n

    def _put(self, k: int, below: int) -> list[str] | None:
        """两行中间夹着的几截（第 k 行到 below 前一行），各是「上」一行没写完的、「下」一行的上半截，还是「单」占一行。

        和一边挨得紧、和另一边隔得开的，归挨着的那一行。不然，只写在项目名那一格的，是上一个或者下一个项目名折开的，或者是
        一组的小标题；写在别的格子里的，见 _split，说不准的照原样单占一行。排不进去的是 None。
        """
        if (put := self._beside_one(k, below)) is None:
            put = {}
            names = [n for n in range(k, below) if self._only_name(n)]
            for n in names:
                if n - 1 in (k - 1, *(m for m, where in put.items() if where == "上")) and self._name_hangs(k - 1, n):
                    put[n] = "上"
            for n in reversed(names):
                if n not in put and (n + 1 == below or put.get(n + 1) == "下") and self._name_begins(n, below):
                    put[n] = "下"
            titles = [n for n in range(k, below) if n not in put and (self._only_name(n) or self._stands_apart(n))]
            put |= dict.fromkeys(titles, "单")
            halves = [n for n in range(k, below) if n not in put]
            if titles:
                put |= {n: "上" if n < titles[0] else "下" for n in halves}
            elif halves:
                up = self._split([k - 1, *halves, below])
                if up is None and len(ways := self._ways()) == 1:
                    up = 0 if "下" in ways else len(halves)
                put |= {n: "单" if up is None else "上" if at < up else "下" for at, n in enumerate(halves)}
        fits = {"上": lambda n: self._beside(n, k - 1), "下": lambda n: self._beside(n, below),
                "单": lambda n: self._stands_apart(n) or self._beside(n, k - 1) or self._beside(n, below)}
        return [put[n] for n in range(k, below)] if all(
            self._only_name(n) or fits[put[n]](n) for n in range(k, below)) else None

    def _beside_one(self, k: int, below: int) -> dict[int, str] | None:
        """夹着的几截只有一处隔得和两行之间一样开：前面的归上一行，后面的归下一行。"""
        loose = [n for n in range(k, below + 1) if self.gap(n) > 0.7 * self.pitch]
        if len(loose) != 1 or any(self._only_name(n) and (n >= loose[0] or _ON_ITS_OWN.search(self.read[n][0]))
                                  for n in range(k, below)):
            return None
        return {n: "上" if n < loose[0] else "下" for n in range(k, below)}

    def _ways(self) -> set[str]:
        """说得准的几处，折下来的半句都归哪边。一张表里的字，上下对齐的法子一样。"""
        ways: set[str] = set()
        for a, b in pairwise(k for k, whole in enumerate(self.whole) if whole):
            halves = [n for n in range(a + 1, b) if not self._only_name(n)]
            if halves and (up := self._split([a, *halves, b])) is not None:
                ways |= {"上"} if up == len(halves) else {"下"} if up == 0 else {"上", "下"}
        return ways

    def _split(self, at: list[int]) -> int | None:
        """头一行、末一行中间的几截半句，前几截是上一行的。

        看哪一处隔得最开。隔得一样开的，「2026年3月至」这样话没说完的和下一截是一句，缩进去的和上一截是一句。再不然看谁写满
        了一格：一格写不下才往下折，「1年至2年」没写满，底下的「1年以内、1年至2年」是下一行「、2年至3年」的上半截。上下都
        写满、都没写满的说不准，是 None。
        """
        gaps = [self.lines[b].base - self.lines[a].base for a, b in pairwise(at)]
        far = max(range(len(gaps)), key=gaps.__getitem__)
        if all(gap < gaps[far] - 0.2 * self.em for n, gap in enumerate(gaps) if n != far):
            return far
        ends = [n for n, (a, b) in enumerate(pairwise(at)) if not self._unfinished(a, b)]
        if len(ends) == 1:
            return ends[0]
        if (up := self._indented(at)) is not None:
            return up
        ways = [up for up in range(len(gaps)) if all(self._runs_on(a, b, b) for a, b in pairwise(at[:up + 1]))
                and all(self._runs_on(a, b, a) for a, b in pairwise(at[up + 1:]))]
        return ways[0] if len(ways) == 1 else None

    def _unfinished(self, upper: int, lower: int) -> bool:
        return any(a and b and _MORE_TO_COME.search(a) for a, b in zip(self.read[upper], self.read[lower], strict=True))

    def _indented(self, at: list[int]) -> int | None:
        """一列的字左边对齐，这几截里只有一截没缩进去：它是一句的开头，缩进的接着各自上面那一截写。"""
        for c in range(1, len(self.columns)):
            left = [row[c][0].x0 for row, whole in zip(self.cells, self.whole, strict=True) if whole and row[c]]
            edge = sum(x < min(left) + 1 for x in left) if left else 0
            if edge < max(3, 0.6 * len(left)) or not all(self.read[n][c] for n in at[1:]):
                continue
            begins = [n for n, k in enumerate(at[1:]) if self.cells[k][c][0].x0 <= min(left) + 0.6 * self.em]
            if len(begins) == 1:
                return begins[0]
        return None

    def _runs_on(self, upper: int, lower: int, half: int, start: int = 0) -> bool:
        """half（两行里的一行）从第 start 格起写着字的那几格，upper 都写满了，lower 接着写。"""
        a, b = self.read[upper], self.read[lower]
        return all(_says(a[c]) and _says(b[c])
                   and self.wide[upper][c] + _opening(b[c]) * self.em > self.widest[c] - 0.3 * self.em
                   for c, cell in enumerate(self.read[half]) if cell and c >= start)

    def _stands_apart(self, k: int) -> bool:
        """上下都比两行之间隔得开，不会是折下来的：几批票据一共「24.50亿美元」，单写在金额那一列。"""
        return self.pitch > 0 and min(self.gap(k), self.gap(k + 1)) > 1.3 * self.pitch and any(self.cells[k]) and all(
            c and _has_amount(self.read[k][c]) and min(abs(cell[0].x0 - a), abs(cell[-1].x1 - b)) < 0.6 * self.em
            for c, (cell, (a, b)) in enumerate(zip(self.cells[k], self.columns, strict=True)) if cell)

    def _beside(self, half: int, whole: int) -> bool:
        """半句的每一截，那一行的同一格里都写着字。"""
        return all(_says(more) for cell, more in zip(self.read[half], self.read[whole], strict=True) if cell)

    def _only_name(self, k: int) -> bool:
        return not any(self.read[k][1:])

    def _ends(self, *but: int) -> list[float]:
        """别的几行项目名写到哪里。"""
        return [row[0][-1].x1 for k, row in enumerate(self.cells) if row[0] and k not in but]

    def _name_hangs(self, whole: int, k: int) -> bool:
        """第 k 行是 whole 那一行的项目名折下来的。"""
        return _hangs_from(self.lines[whole], self.lines[k - 1], self.lines[k], self.columns[1][0],
                           self._ends(k - 1, k), _sticks_up(self.lines, self.whole, k))

    def _name_begins(self, k: int, below: int) -> bool:
        """第 k 行是 below 那一行的项目名的上半截。"""
        after = self.lines[below + 1] if below + 1 < len(self.read) and self.whole[below + 1] else None
        return _begins_name(self.lines[k], self.lines[k + 1], after, self.read[k][0], self.read[k + 1][0],
                            self.columns[1][0], self._ends(k))


def _worded_rows(lines: list[Line], at: int, names: Line) -> tuple | None:
    """格子里写着字的表，从 at 那一行起：（底下一行是第几行，各列的左右，各行）。names 是紧挨在上面的一行列名。

    「人民币借款 | 人民币644亿元 | 1年期LPR | 人民币608亿元 | 1年期LPR」，利率还折成两行；「王先生 | 本公司 | 信托受益人
    | 1,234,000(L) | – | 0.35%」。照有没有数认不全它的行，一张表碎成好几张，几列并成一格。项目名左边对齐，上下几行都空着
    的缝把它分成几列，每一列上面都有名字，每一行都有数，才算。每一列都是数的，照老办法排。
    """
    start, end = lines[at], at + 1
    while end < len(lines) and lines[end].page == start.page and (
            0 < lines[end].base - lines[end - 1].base <= 1.45 * start.size):
        end += 1
    lines = [*lines[:at], *_cut_at_edges(lines[at:end]), *lines[end:]]
    columns = _clear_columns(lines[at:end], start.em)
    # 「1 香港中央结算（代理人）」折下来的「有限公司」和名字对齐，在序号右边
    named = [c.x0 for c in start.segs[0].chars[:4] if start.text[0].isdigit() and not re.match(r"[\d.、 ]", c.c)]
    if len(columns) < 3 or any(line.x0 < columns[1][0] and min(
            abs(line.x0 - x) for x in (start.x0, *named[:1])) > 1 for line in lines[at:end]):
        return None
    over = [piece for seg in names.segs for piece in _pieces(seg, names.em)]
    named = [(piece.text, [c for c, (a, b) in enumerate(columns) if min(piece.x1, b) - max(piece.x0, a) > 0.5])
             for piece in over]
    if len({at[0] for _, at in named if len(at) == 1}) < len(columns) - 1 or any(
            len(at) > 1 or _has_amount(text) or text == "指" for text, at in named):  # 释义：「招股章程 | 指 | ……」
        return None
    told = _Worded(lines[at:], columns, end - at, over)
    count, rows = told.rows()
    spans = told.spans(count)
    columns = [span for span in spans if span]
    rows = [[cell for cell, span in zip(row, spans, strict=True) if span] for row in rows]
    cells = [cell for row in rows for cell in row[1:]]
    if at + count < end or not rows or not rows[0][0] or sum(map(_has_amount, cells)) < 0.4 * len(cells) or not any(
            map(_is_worded, list(zip(*rows, strict=True))[1:])):
        return None
    if _more_rows(lines, at + count, columns) > len(rows):
        return None  # 底下还有好多行排不进来：断成两张，不如都照老办法排
    return at + count, columns, rows


def _cut_at_edges(lines: list[Line]) -> list[Line]:
    """名字写满了一格、和右边一格连成一截的（「深圳市晏清投资发展有限公司国有法人」）：多数的行都从那里起头写下一格，就在那里断开。

    前一截自己也要从一格的开头写起。居中的「原独立非执行董事」，别的行多半写「副行长」，也有个字正好对着那里：是一格里的。
    """
    starts = [[round(seg.x0) for seg in line.segs][1:] for line in lines]
    edges = [x for x in {x for row in starts for x in row}
             if 2 * sum(any(abs(at - x) <= 1 for at in row) for row in starts) >= max(4, len(lines) / 2)]
    out = []
    for line in lines:
        segs = []
        for seg in line.segs:
            cuts = [0]
            for k, (a, b) in enumerate(pairwise(seg.chars), start=1):
                from_edge = min(abs(seg.chars[cuts[-1]].x0 - x) for x in [line.x0, *edges]) <= 1.5
                if from_edge and b.c > "\u2e80" and b.x0 >= a.x1 - 0.5 and any(abs(b.x0 - x) <= 1.5 for x in edges):
                    cuts.append(k)
            segs += [_seg(seg.chars[a:b]) for a, b in pairwise([*cuts, len(seg.chars)])] if len(cuts) > 1 else [seg]
        out.append(line if len(segs) == len(line.segs) else replace(line, segs=segs))
    return out


def _is_figure(cell: str) -> bool:
    """这一格是数：「16,900,000,000」「港币4,129」「100%」。日期不算。"""
    return numeric(cell) and not YEAR.match(cell) or _has_amount(cell) and not re.search(r"[年月日]", cell)


_A_MONTH = re.compile(r"\d{4}(?:年|[-/.])\d{1,2}(?!\d)")


def _all_words(lines: list[Line], at: int, names: list[Line]) -> tuple | None:
    """写字的格子多的表：「姓名 | 任职单位名称 | 主要职务 | 任期」。返回的同 _worded_rows。

    names 是挨在上面的一两行，合起来每一列都有自己的名字；头一列可以没有，一多半的列是数的不行。至少三行一格不空，
    每一列上下对得齐（左边、右边或者当中），才算。
    """
    columns = _clear_columns(lines[at:at + 1], lines[at].em)
    if len(columns) < 3:
        return None
    over = [piece for line in names for seg in line.segs for piece in _pieces(seg, line.em)]
    if any(piece.text == "指" or re.search(r"\d", piece.text) and not YEAR.match(piece.text) for piece in over):
        return None  # 「第1名 | 自主A：44」是表里的一行，不是列名
    told = _Worded(lines[at:], columns, 1, over, words=True)
    count, rows = told.rows()
    whole = [k for k in range(count) if told.whole[k]]
    if len(whole) < 3 or any(len(set(told.read[k])) == 1 for k in whole):
        return None  # 「人民币 | 人民币 | 人民币」是一层列名；「发行人将无法生存；」写了七遍，是七格里折的同一句话
    read = [told.read[k] for k in whole]
    figures = [sum(map(numeric, column)) > 0.5 * len(whole) for column in zip(*read, strict=True)]
    below = lines[at + count] if at + count < len(lines) else None
    if below and below.page == told.start.page and below.base - lines[at + count - 1].base <= 3.4 * below.size and (
            sum(numeric(seg.text) or not any(figures) and YEAR.match(seg.text) is not None for seg in below.segs)
            > max(1, sum(figures))):
        return None  # 底下紧跟着一行行的数：这是它们的列名，分了好几层；比这几列数还多的，是同一张表的下半截
    if sum(figures) >= len(figures) - 1 or any(
            figure and not _is_figure(cell) for figure, cell in zip(figures, read[0], strict=True)):
        return None  # 全是数的，靠数来认行；别的行是数、头一行写着字的，是折下来的列名：「金额 | 百分比%」
    if lines[at].bold and not lines[at + whole[1]].bold:
        return None  # 粗体的也是列名
    held = [[c for c, (a, b) in enumerate(told.columns) if min(piece.x1, b) - max(piece.x0, a) > 0.5] for piece in over]
    if any(_A_MONTH.match(piece.text) and all(_A_MONTH.match(line[c]) for line in read)
           for piece, at in zip(over, held, strict=True) for c in at):
        return None  # 上面那一格也是日期，写的是表里的一行（网易的游戏单子），列名还在更上面
    named = {c for at in held if len(at) <= max(2, len(told.columns) // 2) for c in at}  # 盖住一多半列的是标题、正文
    if not named.issuperset(range(0 if 2 * sum(figures) > len(figures) else 1, len(told.columns))):
        return None
    for column in zip(*(told.cells[k] for k in whole), strict=True):
        # 头一行空着、字在折下来的那一行的，不量
        edges = [(cell[0].x0, cell[-1].x1, (cell[0].x0 + cell[-1].x1) / 2) for cell in column if cell]
        if edges and max(sum(abs(edge - at) <= 1.5 for edge in side) for side in zip(*edges, strict=True)
                         for at in side) < 0.75 * len(edges):
            return None
    return at + count, told.columns, rows


def _more_rows(lines: list[Line], at: int, columns: list[list[float]]) -> int:
    """从 at 那一行往下，还有几行的数和这几列的数上下对得齐。"""
    count = 0
    for above, line in pairwise(lines[at - 1:]):
        if line.page != above.page or not 0 < line.base - above.base <= 3.4 * above.size:
            break
        numbers = [p for seg in line.segs for p in _pieces(seg, line.em) if numeric(p.text)]
        if len(line.segs) > 1 and not numbers:
            break  # 下一张表的列名
        count += len(numbers) > 1 and all(any(abs(p.x1 - b) < 0.6 * line.em for _, b in columns) for p in numbers)
    return count


def _joined(first: list[str], *rows: list[str]) -> list[str]:
    for row in rows:
        first = [join_text(a, b) for a, b in zip(first, row, strict=True)]
    return first


def _says(cell: str) -> bool:
    """写着字。空着的、「/」、只有一个数的不算。"""
    return re.search(r"[^\W\d_]", cell) is not None or re.search(r"\w", cell) is not None and not numeric(cell)


_MORE_TO_COME = re.compile(  # 「2026年3月至」「2025年10月30日-」「1年期LPR减」
    r"\w.*(?:[至、，,及和与與或（(－\-–~/／+]|[A-Za-z率][加减減])$")


def _opening(text: str) -> float:
    """头一个词有几个字宽：一个汉字，一串字母、数。"""
    word = re.match(r"[A-Za-z\d.,%/&'’()\-]+|.", text)
    return 0.5 * len(word[0]) if word and word[0].isascii() else 1.0


def _definitions(out: list, lines: list[Line], at: int) -> int | None:
    """从 at 起是「「审核委员会」 指 董事会审核委员会」这样的释义：三列，排成一张表。返回底下一行是第几行。

    「指」写在每一条的头一行、同一个位置，一条从它起，词和解释各自往下折。有的和词挨在一起印（「「快手」或指」）。
    """
    mark = next((s for s in lines[at].segs[1:-1] if s.text == "指"), None)
    if mark is None:
        return None
    x, em = mark.x0, lines[at].em
    rows: list[list[str]] = []
    told = math.inf  # 解释从哪里写起
    end = at
    for line, above in zip(lines[at:], [None, *lines[at:]], strict=False):
        step = line.base - above.base if above and above.page == line.page else 0
        chars = [c for seg in line.segs for c in seg.chars]
        means = [c for c in chars if c.c == "指" and abs(c.x0 - x) <= 1.5]
        term = [c for c in chars if c not in means and c.mid < x]
        text = [c for c in chars if c.mid > x + em]
        fits = len(term) + len(text) + len(means) == len(chars) and (not text or text[0].x0 > x + 1.3 * em)
        if above and not 0 < step <= (3.4 if means else 1.5) * line.size or not fits or means and not (term and text):
            break
        told = min(told, text[0].x0) if means else told
        if text and text[0].x0 < told - 1.5 * em:
            break
        cells = [join_chars(part) if part else "" for part in (term, means, text)]
        if means:
            rows.append(cells)
        else:
            rows[-1] = _joined(rows[-1], cells)
        end += 1
    if len(rows) < 3:
        return None
    heads = out[-1] if out and isinstance(out[-1], Line) else None
    if heads and len(heads.segs) == 2 and heads.segs[0].x1 < x < heads.segs[1].x0 and (
            abs(heads.segs[1].x0 - told) <= 2 * em):  # 「词汇 | 释义」
        rows.insert(0, [heads.segs[0].text, "", heads.segs[1].text])
        out.pop()
    table = Table(rows, lines[at].y0, lines[end - 1].y1, lines[at].page, len(rows[0][1]) == 0, (round(x), round(told)),
                  False, lines[at].page)
    table.x0, table.x1, table.settled = min(ln.x0 for ln in lines[at:end]), max(ln.x1 for ln in lines[at:end]), True
    out.append(table)
    return end


def _in_slots(line: Line, starts: list[float]) -> list[list[Char]] | None:
    """一行的字各落在哪一栏。有一截从别处写起、伸进了下一栏的，不是这张清单里的一行。"""
    slots: list[list[Char]] = [[] for _ in starts]
    before = -math.inf
    for c in (c for seg in line.segs for c in seg.chars):
        hung = c.c in "《「『（(〈【" and c.x0 - before > 0.4 * line.em  # 打头的括号往左突出半个字
        at = sum(c.x0 >= x - (1 if n and not hung else 0.6 * line.em) for n, x in enumerate(starts)) - 1
        if at < 0:
            return None
        slots[at].append(c)
        before = c.x1
    for slot, x, end in zip(slots, starts, [*starts[1:], math.inf], strict=True):
        if slot and (slot[-1].x1 > end + 0.5 or any(b.x0 - a.x1 > 2 * line.em for a, b in pairwise(slot))
                     or slot[0].x0 > x + 2.6 * line.em and not (end == math.inf and slots[0] and len(slot) <= 8)):
            return None  # 末一栏靠右、居中印的「待定」除外
    return slots


def _side_list(lines: list[Line], at: int) -> tuple[int, int, Table] | None:
    """从 at 起是并排的两三栏：「「核数师」 | 罗兵咸永道」「国际财务报告准则第18号 | 财务报表的呈列及披露²」。

    没有框线，每一栏从同一个位置写起，一格折成几行时往里缩一点。头一栏写满了，和下一栏的字挨在一起的
    （「……第7号（修 | 金融工具分类」），看底下一行是不是缩着的半截。返回从第几行到第几行、排好的表。
    """
    first = lines[at]
    if not 2 <= len(first.segs) <= 4 or any(numeric(seg.text) for seg in first.segs):
        return None
    starts, em = [seg.x0 for seg in first.segs], first.em
    if len(starts) == 2:  # 「词汇 | 释义」底下是「「核数师」 | 指 | 罗兵咸永道」：「释义」对着「指」后面的字
        starts[1] = min([starts[1], *(ln.segs[1].x0 for ln in lines[at + 1:at + 8]
                                      if len(ln.segs) > 1 and ln.segs[1].text[0] == "指")])
    near = [ln.x0 for ln in lines[at:at + 8] if any(abs(seg.x0 - starts[1]) <= 1 for seg in ln.segs[1:])]
    starts[0] = min([x for x in near if x > starts[0] - em] or starts[:1])
    read = [_in_slots(line, starts) for line in lines]
    if read[at] is None:
        return None

    def indented(k: int) -> bool:
        return not read[k][0] or read[k][0][0].x0 > starts[0] + 0.65 * em

    def opens(k: int) -> bool:
        """新的一条从这一行写起。"""
        filled = [slot for slot in read[k] if slot]
        if indented(k) or len(filled) < 2:
            return False
        tight = [b for a, b in pairwise(filled) if b[0].x0 - a[-1].x1 < 0.4 * em]
        below = read[k + 1] if k + 1 < len(lines) else None
        return not tight or below is not None and bool(below[0]) and indented(k + 1) and all(
            min(abs(b[0].x0 - x) for x in starts) <= 0.6 for b in tight)

    def follows(k: int, most: float) -> bool:
        return 0 < lines[k].base - lines[k - 1].base <= most * lines[k].size and lines[k].page == lines[k - 1].page

    def goes_on(k: int) -> bool:
        """这一行还在清单里：新的一条可以隔开一截，折下来的紧跟着上一行。"""
        return follows(k, 3.4 if opens(k) else 1.5 if read[k][0] else loose)

    def paces(start: int) -> dict[bool, list[float]]:
        """新的一条、折下来的行，各离上一行多远。"""
        steps: dict[bool, list[float]] = {True: [], False: []}
        for k in range(start, len(lines)):
            if read[k] is None or not goes_on(k):
                break
            steps[opens(k)].append(lines[k].base - lines[k - 1].base)
        return steps

    # 行距是字高两倍的公告（中芯国际），折下来的也隔得松，可是比条和条之间近。一样近的分不出是折下来的、还是名字印在
    # 正中间的另一条（紫金的董事、中信证券的兼职表），不算。
    loose = 2.1
    steps = paces(at + 1)
    if not steps[True] or not steps[False] or min(steps[True]) < 1.15 * max(steps[False]):
        loose = 1.5
    top = at
    while top and read[top - 1] is not None and goes_on(top) and (indented(top - 1) or opens(top - 1)):
        top -= 1
    while not opens(top):
        top += 1
        if top > at:
            return None
    steps = paces(top + 1)
    tight = min(steps[False], default=math.inf)
    spaced = bool(steps[True]) and sorted(steps[True])[len(steps[True]) // 2] > 1.25 * tight
    ends = [*starts[1:], max(ln.x1 for ln in lines[top:top + 1 + sum(map(len, steps.values()))])]

    def folded(k: int) -> bool:
        """条和条之间空得开，这一行却紧跟着上一行，上一行又写满了：两栏一起折了行
        （「……的考核 | 根据……董事」「依据 | 会……」）。"""
        return k > top and spaced and lines[k].base - lines[k - 1].base <= 1.1 * tight and all(
            above and end - above[-1].x1 < 1.5 * em
            for slot, above, end in zip(read[k], read[k - 1], ends, strict=True) if slot)

    rows: list[list[str]] = []
    full, end = 0, top
    for k in range(top, len(lines)):
        if read[k] is None or k > top and not goes_on(k):
            break
        cells = [join_chars(slot) if slot else "" for slot in read[k]]
        if opens(k) and not folded(k) and not (rows and _HALF_A_TERM.search(rows[-1][0])):
            rows.append(cells)
            full += starts[1] - read[k][0][-1].x1 < 1.5 * em
        elif opens(k) or indented(k) or folded(k):
            rows[-1] = _joined(rows[-1], cells)
        else:
            break
        end = k + 1
    if len(rows) < (3 if end - top == len(rows) else 2) or full > 0.6 * len(rows) and not spaced:
        return None
    if sum(_NO_TERM.fullmatch(row[0]) is not None for row in rows) > 0.2 * len(rows) or sum(
            _is_figure(row[1]) for row in rows) > 0.3 * len(rows) or any(
            re.fullmatch(rf"(?:{_DOT.pattern}|\s)*", "".join(column)) for column in zip(*rows, strict=True)):
        return None  # 右边一栏只有圆点的：左边英文、右边中文的一页，中文印得小，排在了别处
    named = _TERM.fullmatch(rows[0][0]) is not None or lines[top].bold and not any(ln.bold for ln in lines[top + 1:end])
    if not named and read[top - 1] is not None and top and not read[top - 1][0] and follows(top, 2.4):
        above = top - 1  # 列名只写在后面一栏上面，折成三行：「于以下日期」「或之后开始的」「财务年度生效」
        while above and read[above - 1] is not None and not read[above - 1][0] and follows(above, 1.5):
            above -= 1
        cells = [[join_chars(slot) if slot else "" for slot in read[k]] for k in range(above, top)]
        rows.insert(0, _joined(cells[0], *cells[1:]))
        top, named = above, True
    edges = tuple(round(x) for x in starts[1:])
    if len(starts) == 2 and all(row[1].startswith("指") for row in rows[named:]):
        rows = [[row[0], "", row[1]] for row in rows[:named]] + [
            [row[0], "指", row[1][1:].strip()] for row in rows[named:]]
        edges = (edges[0], round(starts[1] + 2 * em))
    table = Table(rows, lines[top].y0, lines[end - 1].y1, first.page, int(named), edges, False, first.page)
    table.x0, table.x1 = min(ln.x0 for ln in lines[top:end]), max(ln.x1 for ln in lines[top:end])
    table.settled = True
    return top, end, table


_HALF_A_TERM = re.compile(r"[／/、及和與与或之－–]$")
_TERM = re.compile(r"[詞词][彙汇語语]|用[語语]|[釋释][義义][項项]|[簡简][稱称]")
_NO_TERM = re.compile(  # 「•」「o」「(i)」「iii」「附注1」「附注(ii)」：一条一条的话、表底下的注，不是词
    r"[\W\d_⁰¹²³⁴-⁹]*|[（(]?[a-zA-Z一二三四五六七八九十]{1,4}[）).、]|[一二三四五六七八九十]{1,3}|[ivx]{1,4}|[a-zA-Z]"
    r"|附?[註注釋释]\s?[（(]?[\da-zA-Z一二三四五六七八九十]{0,4}[）)]?[：:]?")


def _side_lists(items: list) -> list:
    """别的表都找完了，剩下的行里再找并排的两三栏。"""
    out: list = []
    at = 0
    while at < len(items):
        end = at
        while end < len(items) and isinstance(items[end], Line):
            end += 1
        lines, k = items[at:end], 0
        while k < len(lines):
            if found := _side_list(lines, k):
                top, stop, table = found
                out += [*lines[:top], table]
                lines, k = lines[stop:], 0
            else:
                k += 1
        out += lines
        if end < len(items):
            out.append(items[end])
        at = end + 1
    return out


def _cells_apart(line: Line, columns) -> Line:
    """两列的字挨着，连成了一截：断开以后正好一截一列的，断开。

    「序号股东名称」；「13.1% 340基点 500基点」，别的行都是「64.6% | 80.9%」。
    """
    segs = []
    for seg in line.segs:
        pieces = _pieces(seg, line.em) if len(_touched(seg, columns)) > 1 else [seg]
        under = [_touched(piece, columns) for piece in pieces]
        apart = all(len(at) == 1 for at in under) and len({at[0] for at in under}) == len(pieces) > 1 and all(
            piece.text not in "%％" for piece in pieces)
        segs += pieces if apart else [seg]
    return replace(line, segs=segs) if len(segs) > len(line.segs) else line


def _title_over(line: Line, columns: list[tuple[float, float]]) -> bool:
    """一行居中压在整张表上面（「公司对子公司的担保情况」）：伸过一大半的列，或者正对着整张表的中间。分组的列名对着的是后几列的中间。"""
    if len(columns) < 5 or re.search(r"\d|[%％]", line.text):
        return False
    over = sum(min(line.x1, b) - max(line.x0, a) > 0.5 for a, b in columns)
    middle = abs(line.x0 + line.x1 - columns[0][0] - columns[-1][1]) < 3 * line.size
    return 2 * over > len(columns) or over > 1 and middle and len(line.text) >= 8


def _worded_table(out: list, lines: list[Line], at: int, left: float, rules: list) -> int | None:
    """从 at 起是一张格子里写着字的表：排好接在 out 后面，返回底下一行是第几行。"""
    if not out or not isinstance(out[-1], Line) or len(lines[at].segs) < 3 or (
            lines[at].base - out[-1].base > 3.4 * lines[at].size):
        return None
    found = _worded_rows(lines, at, out[-1]) if len(out[-1].segs) > 1 else None
    if found is None:
        names = out[-1:]
        if len(out) > 1 and isinstance(out[-2], Line) and 0 < (step := names[0].base - out[-2].base) <= (
                1.6 if len(out[-2].segs) < 3 or step > lines[at].base - names[0].base + 1 else 2.2) * names[0].size:
            names = out[-2:]
        found = _all_words(lines, at, names)
    if found is None:
        return None
    end, columns, rows = found
    body = lines[at:end]
    heads, labels, h = _names_above(out, body[0], left, columns[1][0], columns[-1][1])
    # 「39. 应付债券 -续」「于2026年6月30日，应付债券余额列示如下：」伸到了写字的列上面，是正文
    # 「公司对子公司的担保情况」居中压在整张表上面，是标题；上面已经有一行「12月31日 | 12月31日」的，是紧挨着印的列名。
    # 「(a) 企业集团的构成——主要子公司」比列名大得多，也是标题
    text = max((n for n, line in enumerate(heads, 1) if _NUMBERED_HEADING.match(line.text) or len(line.segs) == 1 and (
        re.search(r".{8}[：:。；;]$", line.text) or line.em > 1.25 * heads[-1].em or _title_over(line, columns)
        and all(len(above.segs) == 1 for above in heads[:n - 1]))), default=0)
    while text < len(heads) - 1 and len(heads[text].segs) == 1 and heads[text].x1 < columns[1][0]:
        text += 1  # 单写在头一列上面、比别的列名都高的，是这张表的标题
    heads, h = heads[text:], h + text
    if not heads or labels:
        return None
    heads = [_cells_apart(line, columns) for line in heads]
    head = _place_heads(
        heads, columns[1:], rules, False, [False] * (len(columns) - 1), body[0].x0, columns[0][1] + 0.5)
    for unit in (seg.text for seg in heads[-1].segs if _ONLY_UNIT.fullmatch(seg.text)):
        # 「（千元）」印在「币种 | 面值 | 发行日期」当中那一列底下：只有那一列写着金额，是它一列的单位
        under = [c for c, name in enumerate(head) if name.endswith(" " + unit)]
        counted = [c for c in under if sum(
            _is_figure(row[c]) and "%" not in row[c] for row in rows) > 0.5 * len(rows)]
        for c in set(under) - set(counted or under):
            head[c] = head[c].removesuffix(" " + unit)
    table = Table([head, *rows], min(ln.y0 for ln in heads), max(ln.y1 for ln in body), body[0].page, 1,
                  tuple(round(b) for _, b in columns[1:]), False, body[0].page)
    table.x0, table.x1, table.settled = columns[0][0], columns[-1][1], True
    out[h:] = [table]
    return end


def _shares_told(ahead: list[Line], flags: list[bool], rows: list[Line], numbers_from: float) -> bool:
    """股本那一行写着「已授权发行的1,000百万股股份；」「已发行的339百万股；」，折成十来行，中间有分号。

    一行挨一行排下去，都在数字列左边，直到有一行的数和上面几行对得齐：是同一行的项目名，表没有断。
    """
    if not ahead[0].text.endswith("；"):
        return False
    rights = [s.x1 for line in rows for s in line.segs if numeric(s.text)]
    for line, flag, above in zip(ahead, flags, [None, *ahead], strict=False):
        if above and line.base - above.base > 2 * line.size:
            return False
        if flag:
            ends = [s.x1 for s in line.segs if numeric(s.text)]
            return len(ends) > 1 and all(any(abs(a - b) < 0.5 * line.size for b in rights) for a in ends)
        if len(line.segs) != 1 or line.x1 > numbers_from + 0.5 * line.size:
            return False
    return False


def _same_columns(before: list, table: Table, numbers_from: float) -> tuple[Table, list[int]] | None:
    """紧挨着的上一张表，和这张表的每一列是它的第几列。

    多出来的附注那一列（「每股盈利 | 11 | 1.22 | 0.82」）是 0，没有名字。

    中间隔了四行以上，或者数字上方有认不出来的字，不敢说还是那几列。六列以上都对得齐的，隔着几条附注也算。
    """
    at = len(before)
    most = 12 if len(table.edges) >= 6 else 4
    while at and isinstance(before[at - 1], Line):
        at -= 1
        if len(before) - at > most or before[at].segs[-1].x0 >= numbers_from - 3.2 * before[at].size:
            return None
    if not at or not before[at - 1].header_rows:
        return None
    above = before[at - 1]
    if len(above.edges) < 2:
        return None
    slack = max(6.0, 0.3 * min(b - a for a, b in pairwise(above.edges)))  # 负数的括号、上标把一列的右边撑出去几点
    note = len(table.edges) > 2 and min(abs(edge - table.edges[0]) for edge in above.edges) > slack
    edges = table.edges[note:]
    places = [min(range(len(above.edges)), key=lambda i: abs(above.edges[i] - edge)) for edge in edges]
    off = [k for k, (i, edge) in enumerate(zip(places, edges, strict=True)) if abs(above.edges[i] - edge) > slack]
    if len(edges) == len(above.edges) >= 4 and off == [len(edges) - 1]:
        off = []  # 最后一列写着「0.3个百分点」，比上面的数伸得远
    if len(places) < 2 or len(set(places)) < len(places) or off:
        return None
    return above, [0] * note + [i + 1 for i in places]


def _borrow_names(before: list, table: Table, numbers_from: float) -> None:
    """报表后面的脚注「(1) 包括股权激励费用如下：」带一张小表，各列和报表对齐，不再印表头：列名照报表的写。"""
    if found := _same_columns(before, table, numbers_from):
        above, places = found
        table.rows.insert(0, [above.rows[0][0], *(above.rows[0][i] if i else "" for i in places)])
        table.header_rows = 1


def _goes_on(before: list, table: Table) -> bool:
    """没有列名、紧接着上一张表、各列也对得齐的几行，是同一张表：空开一截的「合计」，隔得远的一家家股东。接到它后面。"""
    found = _same_columns(before, table, 0) if before and isinstance(before[-1], Table) else None
    if found is None or 0 in found[1]:
        return False
    above, places = found
    for row in table.rows:
        cells = dict(zip(places, row[1:], strict=True))
        above.rows.append([row[0], *(cells.get(i, "") for i in range(1, len(above.rows[0])))])
    above.y1, above.x0, above.x1 = table.y1, min(above.x0, table.x0), max(above.x1, table.x1)
    return True


def _borrow_years(before: list, table: Table, numbers_from: float) -> None:
    """一张报表分成几段，年份只印在最上面，下面几段只重印单位（「每股盈利（人民幣元）」「平均存貨周轉日數（日）」），
    或者重印一组组的列名（「平均余额 利息支出 平均余额 利息支出」）：把上一段同一列的年份、「變幅」添在前面。
    """
    if not table.header_rows or any(_YEAR.search(cell) for cell in table.rows[0]):
        return
    found = _same_columns(before, table, numbers_from)
    if not found:
        return
    above, places = found
    names = [above.rows[0][0], *(above.rows[0][i] if i else "" for i in places)]
    years = ["".join(_YEAR.findall(name)) for name in names[1:]]
    own = [_ONLY_UNIT.sub("", cell).strip() for cell in table.rows[0][1:]]
    half = next((k for k in range(2, len(own) // 2 + 1) if own[:k] == own[k:2 * k] and len(set(own[:k])) > 1), 0)
    groups = bool(half) and len(set(years[:half])) == len(set(years[half:2 * half])) == 1 and years[0] != years[half]
    if not any(years) or any(own) and not groups:
        return
    for i, name in enumerate(names):
        words = [w for w in name.split() if _WHEN.search(w) or i and _CHANGE.search(w)]
        table.rows[0][i] = " ".join(dict.fromkeys([*words, *table.rows[0][i].split()]))


def _numbers_from(line: Line, left: float, right: float) -> float:
    """这一行的数从哪里排起。贴着左边的是项目名：折行的「人民币6亿元）⁽¹⁾」、「2025年」都像数。"""
    near = left + 0.08 * (right - left)
    return min((s.x0 for i, s in enumerate(line.segs) if numeric(s.text) and (i or s.x0 > near)), default=1e9)


def _full(line: Line, first: float, others: list[float], wide: float = 0.6) -> bool:
    """项目名写满了一行：和别的长项目名一样宽，或者一直写到数字跟前。"""
    end = line.segs[0].x1
    return first - end < 3 * line.size or (
        bool(others) and abs(max(others) - end) < 2.6 * line.size and end - line.x0 > wide * (first - line.x0))


def _longest(line: Line, first: float, others: list[float]) -> bool:
    """整张表数这一行的项目名最长，过了数字左边那块地方的六成。"""
    end = line.segs[0].x1
    return bool(others) and end > max(others) and end - line.x0 > 0.6 * (first - line.x0)


def _weight(seg: Seg) -> float:
    """几成的字是粗的。有汉字的只看汉字：夹着的数字、英文常常是另一种字体。"""
    chars = [c for c in seg.chars if c.c > "\u2e80"] or seg.chars
    return sum(c.bold for c in chars) / len(chars)


def _same_weight(above: Line, line: Line) -> bool:
    """上下两截项目名印得一样粗。后面的数不看：港股的报表本期那一列印粗、去年的不印粗，有数的那一行整行算下来就不粗了。

    一个名字里粗细换来换去的（招商银行），看下半截是不是缩进去了。
    """
    return abs(_weight(above.segs[0]) - _weight(line.segs[0])) < 0.4 or (
        above.bold == line.bold and line.x0 - above.x0 > 0.5 * line.size)


def _heads_a_group(above: Line, line: Line, after: Line | None) -> bool:
    """上一行是小标题（「收到其他与经营活动有关的现金」「累计摊销」「截至……止年度」），这一行是它下面的头一项。

    折成两行的名字，下半截缩进了，再下面一项多半回到最左边；这一行和再下面一项（after）缩进得一样多的，是一组。名字恰好
    也这样折的：上半截话没说完（「……且其变动计入」），或者下半截贴着它，比两项之间近。
    """
    title = above.segs[0].text
    if _A_PERIOD.match(title):
        return not _GOES_ON.match(line.text)
    if after is None or after.page != line.page or line.x0 - above.x0 < 0.5 * line.size or (
            abs(after.x0 - line.x0) > 0.3 * line.size):
        return False
    if _PAIRED.match(line.segs[0].text) or _GOES_ON.match(line.text) and after.text[:1] == line.text[:1]:
        return True  # 「與收益相關」「與資產相關」
    return (_WHOLE_NAME.search(title) is not None and not _GOES_ON.match(line.text)
            and line.base - above.base > 0.9 * (after.base - line.base))


def _sticks_up(lines: list[Line], flags: list[bool], at: int) -> bool:
    """这一行没有数，离上一行比两行数之间近得多：是上一行的项目名折下来的。都折了行的，看它和下一行数中间空得大不大。"""
    up = lines[at].base - lines[at - 1].base
    steps = [(b.base - a.base, both) for (a, b), both in zip(pairwise(lines), pairwise(flags), strict=False)
             if a.page == b.page]
    rows = [step for step, both in steps if all(both)]
    if rows:
        return up < 0.8 * min(rows)
    for a, b, flag in zip(lines[at:], lines[at + 1:], flags[at + 1:], strict=False):
        if b.base - a.base > 1.25 * up:
            return True
        if flag:
            break
    # 最后一行也折了，底下没有了：看前面几行是不是都这样隔开
    apart = [step for step, both in steps if both == (False, True)]
    return at == len(lines) - 1 and len(apart) > 1 and min(apart) > 1.25 * up


def _begins_name(
    above: Line, line: Line, after: Line | None, name: str, rest: str, first: float, others: list[float],
    hangs: bool = False,
) -> bool:
    """上一行没有数（above，写着 name），是这一行项目名（rest）的上半截。

    after 是再下面一行；first 是数从哪里起，others 是别的项目名写到哪里。hangs：整张表只有这一行缩进得这么多。
    """
    wraps = (_full(above, first, others, 0.5 if hangs else 0.6) or bool(_UNFINISHED.search(name))
             or bool(re.match(r"[及和與与的之）、，]", rest))
             or any(match.start() < len(name) < match.end() for match in _BROKEN.finditer(name + rest))
             # 「…损益的其他全面」「（亏损）╱收益：」；「…股权投资合伙企业」「（有限合伙）」离上一行比离下一项近
             or rest[:1] in ("（", "(") and (_longest(above, first, others) or after is not None and (
                 line.base - above.base < 0.8 * (after.base - line.base)) or bool(_AN_ASIDE.fullmatch(rest))))
    # 话没说完的、「的」字开头的、「（「以公允价值计量…」）」这种给前面那几个字起简称的，粗细不一样也接
    short = rest[:2] in ("（「", "（“")
    wraps = (wraps or short) and not re.search(r"[：:]$", name) and (
        _same_weight(above, line) or bool(_UNFINISHED.search(name)) or rest[:1] in ("的", "之") or short)
    inside = re.search(r"[（(][^）)]*$", name) is not None  # 「（每股面值……，」停在括号里
    return (wraps and above.page == line.page and line.base - above.base < 2.4 * line.size
            and (inside or not _AN_ITEM.match(rest) and not _heads_a_group(above, line, after)))


def _hangs_alone(above: Line, line: Line, body: list) -> bool:
    """「中国企业所得税及其他税收」底下缩进一格的「管辖区所得税 3,023」：整张表只有它缩进得这么多，
    和上一行齐头的都是带数的项目。"""
    starts = [(ln.x0, flag) for ln, flag, row in body if row[0] and ln is not line]
    return 0.5 * line.em < line.x0 - above.x0 < 1.5 * line.em and not any(
        abs(x - line.x0) <= 0.3 * line.em for x, _ in starts) and any(
        flag and abs(x - above.x0) <= 0.3 * line.em for x, flag in starts)


def _hangs_from(above: Line, last: Line, line: Line, first: float, others: list[float], near: bool) -> bool:
    """数在头一行、项目名折到下一行的：「扣除非经常性损 | 592,885」底下写着「益的净利润」。last 是上一截。

    下半截要么缩进两格，要么紧贴着上一行（near）。上半截写满了一行，或者整张表数它最长（中兴的年报就这一个项目名折了行）。
    """
    indent = line.segs[0].x0 - above.segs[0].x0
    return (len(line.segs) == 1 and (0.5 * line.size if not near else -0.5 * line.size) < indent < 3 * line.size
            and (_longest(last, first, others) or _full(last, first, others)
                 or _UNFINISHED.search(last.segs[0].text) is not None and line.base - last.base < 1.6 * line.size)
            and above.page == line.page and line.base - last.base < 2.4 * line.size and _same_weight(above, line)
            and not re.search(r"[：:]$", above.segs[0].text) and not _ON_ITS_OWN.search(line.text))


def _under_its_text(above: Line, line: Line) -> bool:
    """「(iii) 用于投资技术……提升业」折下来的「务的数字化程度」：和编号后面的头一个字对齐。"""
    mark = _AN_ITEM.match(above.text)
    if not mark or _AN_ITEM.match(line.text):  # 「(一) 归属于母公司的……」底下缩进的「1. 将重分类……」是下一层
        return False
    text = [c for c in above.segs[0].chars if not c.c.isspace()][len(mark[0].replace(" ", "")):]
    return bool(text) and abs(text[0].x0 - line.x0) < 0.3 * line.size


def _answers_apart(line: Line) -> Line:
    """「– 不适用」是挨着的两格：未动用的金额是「–」，哪天用完写的是「不适用」。"""
    segs = []
    for seg in line.segs:
        parts = [seg] if numeric(seg.text) else _pieces(seg, line.em)
        apart = all(numeric(part.text) for part in parts) and any(
            DASH.fullmatch(part.text) and re.search(r"[^\W\d_]", part.text) for part in parts)
        segs += parts if apart else [seg]
    return replace(line, segs=segs) if len(segs) > len(line.segs) else line


def _build_spaced(heads, lines, flags, left, right, rules) -> Table | None:
    lines = [_answers_apart(line) if flag else line for line, flag in zip(lines, flags, strict=False)]
    floor = left + 0.2 * (right - left)
    near = left + 0.08 * (right - left)  # 十几列的表项目名很窄，第一列数紧挨着它；前面有项目名的数从这里算起
    spans = [(s.x0, s.x1) for line, flag in zip(lines, flags, strict=False) if flag for i, s in enumerate(line.segs)
             if (numeric(s.text) or i and NOTE_REF.match(s.text)) and (i or len(line.segs) == 1 or s.x0 > floor)
             and s.x1 > (near if i and len(line.segs[0].text) > 1 and not numeric(line.segs[0].text) else floor)]
    if not spans:
        return None
    columns: list = []
    for a, b in sorted(spans):
        if columns and a <= columns[-1][1] - 0.5:
            columns[-1][1] = max(columns[-1][1], b)
        else:
            columns.append([a, b])
    columns = _split_wide(columns, spans, sum(flags), lines[0].em)
    reasons = [r for line, flag in zip(lines, flags, strict=False) if flag and (r := _reason(line)) is not None]
    reasons = [s for s in reasons if s.x0 > columns[-1][1] - 0.5 * s.chars[0].size]
    told = len(reasons) >= max(2, 0.3 * sum(flags)) or any(_A_DAY.match(s.text) for s in reasons)
    if told:
        said = [min(s.x0 for s in reasons), max(s.x1 for s in reasons)]
        # 「2025年12月31日之前」那一列里有几行是「–」：同一列
        last = columns.pop()
        columns += [[min(last[0], said[0]), said[1]]] if said[0] < last[0] + 1 else [last, said]
    first = columns[0][0]
    lines = [_cells_apart(line, columns) if flag else line for line, flag in zip(lines, flags, strict=False)]
    body = []
    for line, flag in zip(lines, flags, strict=False):
        line.segs[:1] = _cut_label(line.segs[0], first)
        row = [""] * (len(columns) + 1)
        for i, s in enumerate(line.segs):
            if s.x1 < first + 1 or (i == 0 and not numeric(s.text) and s.x0 < first - 2 * line.size):
                row[0] = f"{row[0]} {s.text}".strip()
                continue
            c = _nearest(columns, s) + 1
            if numeric(s.text) and len(over := _touched(s, columns)) > 1:
                # 压着两列的「(0.2)个百分点」归右边对齐的那一列
                c = next((k + 1 for k in over if abs(columns[k][1] - s.x1) < 0.4 * line.em), c)
            row[c] = _whole_range(f"{row[c]} {s.text}".strip())
        body.append((line, flag, row))
    refs = [r[1] for _, _, r in body if r[1]]
    notes = len(columns) > 1 and all(NOTE_REF.match(v) and not re.fullmatch(r"\d{3,}", v) for v in refs)
    bolds = [[] for _ in columns]
    for line, flag in zip(lines, flags, strict=False):
        for i, seg in enumerate(line.segs):
            if flag and i and numeric(seg.text):
                bolds[_nearest(columns, seg)].append(sum(c.bold for c in seg.chars) > 0.6 * len(seg.chars))
    edge = min((line.x0 for line in lines if not numeric(line.segs[0].text)), default=left)
    cells = [s for line in lines for i, s in enumerate(line.segs) if i or s.x0 > edge + 4 * line.em]
    head = _place_heads(_over_nothing(heads, columns, cells, rules), columns, rules, notes,
                        [sum(b) * 2 > len(b) for b in bolds], edge)
    ends = [(ln.segs[0].x1, id(ln)) for ln, _, r in body if r[0]]

    merged: list = []
    tail = lines[0]  # 上一行折到了哪一行
    for at, (line, flag, row) in enumerate(body):
        above, was, before = merged[-1] if merged else (line, False, [])
        if was and not flag and row[0] and not any(row[1:]):
            near = _sticks_up(lines, flags, at)
            below = body[at + 1][0] if at + 1 < len(body) and body[at + 1][1] else None
            # 底下有数的那一行缩进了：贴着上一行的这半截，是下一个项目名的头一行；没贴着的，是一个小标题
            starts = (line if near else above).x0 + 0.5 * line.size
            if _hangs_from(above, tail, line, first, [x for x, k in ends if k != id(tail)], near) and (
                    below is None or below.x0 < starts or _AN_ITEM.match(below.text) and _under_its_text(above, line)):
                before[0], tail = _under_its_part(above, before[0], line, row[0], first), line
                continue
        if at and before and not flag and any(row[1:]) and _cells_go_on(lines, flags, at, first):
            before[:], tail = [join_text(a, b) for a, b in zip(before, row, strict=True)], line
            continue
        if merged and told and not flag and row[-1] and not any(row[1:-1]) and before[-1]:
            if not row[0] or _UNFINISHED.search(before[0]) or line.segs[0].x0 > above.segs[0].x0 + 0.5 * line.size:
                before[0], before[-1], tail = join_text(before[0], row[0]), join_text(before[-1], row[-1]), line
                continue
        if merged and row[0] and before[0] and not was and not any(before[1:]) and _begins_name(
                above, line, body[at + 1][0] if flag and at + 1 < len(body) else None, before[0], row[0], first,
                [x for x, k in ends if k != id(above)], _hangs_alone(above, line, body)):
            row[0] = join_text(before[0], row[0])
            merged.pop()
        merged.append((line, flag, row))
        tail = line
    rows = [r for _, _, r in merged]
    everything = heads + lines
    has_header = any(head)
    if not has_header and all(_YEAR.fullmatch(r[0]) and sum(map(bool, r[1:])) == 1 for r in rows):
        # 横着的柱子一年一根，长短不一，柱尾上的数左右错开了：是一列
        rows, columns = [[r[0], "".join(r[1:])] for r in rows], [[first, columns[-1][1]]]
    top, bottom = min(ln.y0 for ln in everything), max(ln.y1 for ln in everything)
    return Table(([head] if has_header else []) + rows, top, bottom,
                 lines[0].page, 1 if has_header else 0, tuple(round(c[1]) for c in columns), False, lines[0].page)


_UNFINISHED = re.compile(
    r"[、，及和与與或的之于於为為由以按－╱／/]$|公允$|[变變][动動][计計]入$|平均(?:每日)?$|非公[认認]$|(?<!截)至$|[（(][^）)]*$")
# 「本公司權益持有人」「應佔盈利」，「分佔聯營公司及合營公司」「其他全面收益」：一句话从中间断开。
_BROKEN = re.compile(
    r"[东東人][应應][占佔]|[分应應][占佔].*公司(?:其他(?:全面|[综綜]合)收益|盈利|溢利|[亏虧][损損]|[业業][绩績])")
# 整截写在括号里的（「（以每股人民幣元列示）」），「（虧損）淨額」「（撥備）╱撥回」这样说另一种情形的：
# 是上一行名字的下半截。
_AN_ASIDE = re.compile(
    r"[（(](?:[^（()）]|[（(][^（()）]*+[)）])++[)）]"
    r"|[（(](?:[亏虧][损損]|收益|溢利|盈利|[开開]支|[拨撥][备備回]|[减減][少值]|增加|抵免)[)）].*")


_CN = "零〇一二三四五六七八九十"
_ON_ITS_OWN = re.compile(  # 不会是上一个项目名折下来的：「其中：」「(a) 应付票据」
    rf"^(?:[–—－\-•‧·]|[(（](?:[0-9a-z]{{1,3}}|[{_CN}]{{1,3}})[)）]|其中|[注註])|[：:]$")
# 自己起头的一项，不是上一行的名字折下来的。
_AN_ITEM = re.compile(
    rf"[–—－\-•‧·]|[(（](?:[0-9a-z]{{1,3}}|[{_CN}]{{1,3}})[)）]|其中|[减減加][:：]|\d{{1,2}}[.．、](?!\d)")
_PAIRED = re.compile(r"(?:基本|[攤摊]薄|稀[释釋]|[期年][初末])(?:$|[（(余餘數数])")  # 每股收益、账面价值下面成对的两项
_GOES_ON = re.compile(r"[（(，、及和與与的之]|可行使")
_A_PERIOD = re.compile(
    r"(?:截至.{4,20}止(?:年度|.{1,4}[个個]月|.{0,3}季度)|[於于]?.{4}年.{1,3}月.{1,3}日)(?:\s?[－–-].*)?$")
# 说完整了的名字。折断的上半截多半停在半句话上：「……且其变动计入」「归属于母公司股东的其他综合」。
_WHOLE_NAME = re.compile(
    r"(?:[现現]金|流量|[资資][本产產]|[负負][债債]|[摊攤][销銷]|[准準][备備]|[价價]值|[计計]量|收益|盈利|溢利|利[润潤]|[亏虧][损損]"
    r"|分[类類]|工具|合[计計][数數]?|票[据據]|[权權损損]益|投[资資]|款[项項]|[业業][务務]|[补補][贴貼助])(?:/?[（(][^）)]*[）)])?$")
# 讲期间、单位的表头：常常一句管几列。
_PERIOD = re.compile(
    r"\d{4}年?|[零〇一二三四五六七八九]{4}年|^二[零〇][零〇一二三四五六七八九]{2}$|止|[日月]$|人民[币幣]|[百千][万萬]?元|[审審][核计計]")
_YEAR = re.compile(  # 有的列名只写「二零二六」，不带「年」
    r"(?<!\d)(?:19|20)\d\d(?!\d)|[零〇一二三四五六七八九]{4}年|(?<!\S)二[零〇][零〇一二三四五六七八九]{2}(?!\S)")
_WHEN_OR_MONEY = re.compile(rf"(?:[{_CN}\d]+[年月日])+|人民[币幣]元?|美元|港[元币幣]")
_WHOLE_NOTE = re.compile(rf"{_PERIOD.pattern}|[%％]|百分比|除外")  # 期间、单位：单占一行的，管每一列
_ONLY_UNIT = re.compile(
    r"[(（][^()（）]{1,8}[)）]|(?:人民[币幣]|美|港)?(?:[百千][万萬]?|[亿億])?[美港]?元|[港美]?仙|人民[币幣]|港[币幣]|[%％]")
_WIDE_UNIT = re.compile(  # 「附注人民币百万元人民币百万元」「12月31日12月31日」「（人民币千元，股份及每股数据除外）」
    rf"(?:附\s*[注註]\s*)?(?:(?:(?:人民[币幣]|美|港)?[百千][万萬]?[美港]?元\s*){{2,}}|(?:[（(]未?[经經][审審][核计計][）)]\s*){{2,}}"
    rf"|(?:[{_CN}\d]{{1,3}}月[{_CN}\d]{{1,3}}日\s*){{2,}})"
    r"|[（(](?:以?人民[币幣]|美元|港[元币幣])?[百千][万萬]?元?[^（）()]*除外[)）]")
_AUDIT = re.compile(r"[(（]?未?[经經]?[审審][核计計阅閱][)）]?")
_BARE_YEAR = re.compile(  # 列名除了年份只有单位：「2026年 百万元」「2025年 （未经审计） 人民币千元」
    rf"(?:{_YEAR.pattern})年?(?:\s*+(?:{_AUDIT.pattern}|{_ONLY_UNIT.pattern}|(?:人民[币幣]|美|港)?[百千]?[万萬]?元))*+")
_WHEN = re.compile(rf"{_YEAR.pattern}|截至|[{_CN}\d]月|[{_CN}\d]日|年度$|季度$|[个個]月")


def _under_its_part(above: Line, label: str, line: Line, more: str, first: float) -> str:
    """项目名有两截的（「报告期内收入最高的 | 2025年4月15日」），底下折的「五名人士」在头一截下面，不接在日期后面。"""
    rest = " ".join(s.text for s in above.segs[1:] if s.x1 < first + 1)
    if rest and label.endswith(f" {rest}") and line.x1 < above.segs[1].x0:
        return f"{join_text(label[:-len(rest) - 1], more)} {rest}"
    return join_text(label, more)


def _nearest(columns, seg: Seg) -> int:
    best = max(range(len(columns)), key=lambda c: min(seg.x1, columns[c][1]) - max(seg.x0, columns[c][0]))
    if min(seg.x1, columns[best][1]) - max(seg.x0, columns[best][0]) > 0.5:
        return best
    return min(range(len(columns)), key=lambda c: abs((seg.x0 + seg.x1) / 2 - sum(columns[c]) / 2))


def _cut_label(seg: Seg, first: float) -> list[Seg]:
    """项目名太长，紧挨着第一列的数连成了一截：从第一列开始的地方切开。"""
    at = next((i for i, c in enumerate(seg.chars) if c.x0 >= first - 1), 0)
    while at and seg.chars[at - 1].c in "0123456789,." and (
            seg.chars[at].x0 - seg.chars[at - 1].x1 < 0.2 * _em(seg.chars)):
        at -= 1  # 「1,561.1」比别的行宽，不从数中间切开
    if at and seg.x1 > first + 2 and not numeric(seg.text):
        label, value = _seg(seg.chars[:at]), _seg(seg.chars[at:])
        if len(value.text) >= 3 and numeric(value.text) and not label.text[-1:].isdigit():
            return [label, value]
    return [seg]


def _split_wide(columns, spans, rows: int, em: float):
    """两列的数宽窄不一叠到一起时，按右边对齐再分开。rows 是有数的行数。"""
    out = []
    for a, b in columns:
        inside = [s for s in spans if s[0] >= a - 0.1 and s[1] <= b + 0.1]
        rights = _uniq([s[1] for s in inside], 7)
        if len(rights) > 1 and b - a > 1.5 * max(s[1] - s[0] for s in inside):
            groups = [[s for s in inside if 0 <= s[1] - r <= 7] for r in rights]
            edges = [[min(s[0] for s in g), max(s[1] for s in g)] for g in groups if g]
            if all(x[1] <= y[0] + 1 for x, y in pairwise(edges)):
                out.extend(edges)
                continue
        out.extend(_without_bridge(inside, rows, em) or [[a, b]])
    return out


def _without_bridge(spans, rows: int, em: float) -> list[list[float]] | None:
    """「(0.2)个百分点」一格压着「金额」「%」两列，把两列连成了一列：多半的行在这里有两个数，不看压着的那一两格就分得开。

    「4.00% –25.00%」这样的范围一格里也有两个数，中间只空小半个字，还是一列。
    """
    if len(spans) < 1.5 * rows:
        return None
    parted = []
    for cut in {end for _, end in spans}:
        left, right = [s for s in spans if s[1] <= cut], [s for s in spans if s[0] > cut]
        over = len(spans) - len(left) - len(right)
        if (min(len(left), len(right)) >= 0.5 * rows and over <= max(1, 0.1 * rows)
                and min(s[0] for s in right) - cut > 0.6 * em):
            parted.append((over, cut, left, right))
    if not parted:
        return None
    return [[min(a for a, _ in part), max(b for _, b in part)] for part in min(parted)[2:]]


_HEAD_WORD = re.compile(
    rf"(?:截[至止]|[于於])?(?:(?:19|20)\d\d|[{_CN}]{{4}})年?(?:度|第?[一二三四]季度?|中期|[上下]半年|(?:\d{{1,2}}|[{_CN}]{{1,2}})月(?:(?:\d{{1,2}}|[{_CN}]{{1,3}})日)?)?(?:止?年度|止(?:\d{{1,2}}|[{_CN}]{{1,2}})[个個]?月)?止?"
    # 「2026年6月30日(未经审计)」「2024年12月31日(已重述)」说的是一件事，不拆到两列上
    r"(?:[(（](?:未?[经經][审審][核计計阅閱]|[已经經]?重[列述])[)）])?"
    rf"|(?:截[至止]|[于於])?(?:\d{{1,2}}|[{_CN}]{{1,3}})月(?:\d{{1,2}}|[{_CN}]{{1,3}})日(?:止?年度|止(?:\d{{1,2}}|[{_CN}]{{1,2}})[个個]?月)?止?"
    rf"|止?(?:\d{{1,2}}|[{_CN}]{{1,2}})[个個]月|止?年度|第[一二三四]季度?"
    r"|(?:同比|[环環]比|按年|按季|期[内內]|年度|收入|收益|百分比)?(?:[变變][动動]|增[长長]|增[减減])(?:%|％|百分比|率|金[额額])?|同比|[环環]比"
    r"|[(（]?(?:人民[币幣]|港[币幣]|美)?(?:百[万萬]|千|[亿億]|[万萬])?[元分][)）]?|人民[币幣]"
    r"|[(（](?:未?[经經]?(?:[审審][核计計阅閱]|重[列述])|百分[比点點])[)）]|未?[经經][审審][核计計]"
    r"|附[注註]|合[计計]|[总總][计計额額]|小[计計]|金[额額]|百分比|[%％]|[占佔][比总總收][^，]{0,8}?(?:百分比|比)|[数數]量|收入|收益"
    r"|持[股有]比例(?:[(（][%％][)）])?"
    r"|[(（](?![\d,.]+[)）])(?:[^()（）]|\([a-z0-9]{1,3}\)){1,12}[)）]")  # 「（附注18(d)）」


def _name_ends(cs: list[Char], i: int, gap: float, columns, em: float) -> bool:
    """一截表头写到第 i 个字前面，是不是一列的名字写完了，后面是下一列的。括号里面的不来问。"""
    last = cs[i - 1]
    if last.c in "注註" and cs[i].c in "注註":  # 「注注册地」是「注」和「注册地」
        return True
    if cs[i].c in "(（":  # 「库存股数目|（计入其他储备）」：括号和它前面的字不切开，除非两截的右边各和一列数对齐
        return gap > 0.12 * em and cs[-1].c in ")）" and any(
            abs(last.x1 - b) < 0.35 * em and abs(cs[-1].x1 - after) < 0.35 * em
            for (_, b), (_, after) in pairwise(columns))
    # 「变动比例（%）主要变动原因」：一列的名字到「（%）」为止
    if "".join(c.c for c in cs[max(0, i - 3):i]) in ("(%)", "（%）", "（％）"):
        return True
    # 「发售相关的 按公允价值计」：比字和字中间平常的缝宽出小半个字
    if gap > 0.5 * em and gap > 0.4 * em + sorted(b.x0 - a.x1 for a, b in pairwise(cs))[len(cs) // 2 - 1]:
        return True
    # 「海外 未分摊项目」：汉字和汉字中间的缝，别处都一样，只有这里宽出小半个字
    if last.c > "\u2e80" and cs[i].c > "\u2e80" and gap > 0.4 * em:
        wider = sorted(b.x0 - a.x1 for a, b in pairwise(cs))
        usual = wider[len(wider) // 2]
        if gap - usual > 0.3 * em and sum(other - usual > 0.12 * em for other in wider) < len(columns):
            return True
    # 「调整前 增减（%）」「最高价（港元） 最低价（港元）」：缝不宽，可前一个字正好和一列数的右边对齐。
    # 全角的后括号右半边是空的
    ends = (last.x1, last.x1 - 0.5 * em) if last.c == "）" else (last.x1,)
    return gap > 0.3 * em and any(abs(end - b) < 0.2 * em for end in ends for _, b in columns[:-1])


def _split_heads(line: Line, columns, rules=()) -> list[Seg]:
    """几列的表头挨得太近、连成一截的（「截至2025年截至2024年」「九月三十日同比變動」），切成每列一份。

    先看缝和粗细（本期那列常是粗体、上期不是），再按表头用词切；都切不出来，又和几列的总宽差不多，
    就找和各列对得最齐的切法。底下画着一截横线、线比字长的，是管几列的一个名字，不这样切。
    """
    segs: list[Seg] = []
    own = [(a, b) for y, a, b in rules if line.y1 - 0.25 * line.size <= y <= line.y1 + 0.9 * line.size
           and a > columns[0][0] - 2 * line.size]
    for seg in line.segs:
        if sum(min(seg.x1, b) - max(seg.x0, a) > 0.5 for a, b in columns) < 2:
            segs.append(seg)
            continue
        cs, cuts, depth = seg.chars, [0], 0
        by_weight = not _weight_by_font(cs)
        for i in range(1, len(cs)):
            depth += (cs[i - 1].c in "(（") - (cs[i - 1].c in ")）")
            gap = (cs[i].x0 - cs[i - 1].x1) / max(line.size, 1)
            if gap > 0.42 or not depth and _name_ends(cs, i, gap * line.size, columns, line.em) or (
                    by_weight and cs[i].bold != cs[i - 1].bold and gap > 0.1 and i - cuts[-1] > 1
                    and len(cs) - i > 1):
                cuts.append(i)
        cuts.append(len(cs))
        segs.extend(_seg(cs[a:b]) for a, b in pairwise(cuts))
    out = []
    for seg in segs:
        touched = [c for c, (a, b) in enumerate(columns) if min(seg.x1, b) - max(seg.x0, a) > 0.5]
        cuts = [0]
        if len(touched) > 1:
            solid = "".join(c.c for c in seg.chars)
            at = 0
            while at < len(solid):
                m = _HEAD_WORD.match(solid, at)
                if not m or m.end() == at:
                    break
                at = m.end()
                cuts.append(at)
            if at == len(solid) and len(cuts) == 2:  # 「2026年3月31日」是一个词，跨着几列也不拆
                cuts = [0]
            elif at != len(solid) or len(cuts) - 1 > len(touched) + 1:
                cuts = [0]
                wide = columns[touched[-1]][1] - columns[touched[0]][0]
                if len(segs) > 1 and seg.x1 - seg.x0 > 0.72 * wide and not re.search(
                        r"[，,;；]|截至|人民|年初至", solid) and not any(
                        a - 2 <= seg.x0 and seg.x1 <= b + 2 for a, b in own):
                    cuts = _fit_cuts(seg, [columns[c] for c in touched], line.size)
        if len(cuts) < 2:
            out.append(seg)
        else:
            out.extend(_seg(seg.chars[a:b]) for a, b in pairwise(cuts))
    return out


def _weight_by_font(cs: list[Char]) -> bool:
    """数字和汉字用着两种字体，一种的名字里带「Bold」、一种不带：「2026 年 6 月 30 日」一截粗一截细，是一个名字。"""
    kinds = {(c.c > "\u2e80", c.bold) for c in cs}
    return len(kinds) == 2 and len({wide for wide, _bold in kinds}) == 2


def _fit_cuts(seg: Seg, cols, size: float) -> list[int]:
    """把一截字切成 len(cols) 份，每份的中线离那一列的中线最近。对不齐就不切。

    不从括号中间切（「资产（百|万美元）」），括号也不和它前面的字切开。
    """
    cs, n = seg.chars, len(seg.chars)
    if n < 2 * len(cols) or n > 60:
        return [0]
    depths = accumulate((c.c in "(（") - (c.c in ")）") for c in cs)
    inside = {i for i, depth in enumerate(depths, 1) if depth > 0}
    inside |= {i for i in range(1, n) if cs[i].c in "(（" and cs[i - 1].c not in ")）"}
    mids = [(a + b) / 2 for a, b in cols]
    best = {0: (0.0, [0])}
    for k, mid in enumerate(mids):
        step: dict = {}
        for i, (cost, cuts) in best.items():
            for j in ([n] if k == len(mids) - 1 else range(i + 2, n - 1)):
                if j - i < 2 or j in inside:
                    continue
                off = abs((cs[i].x0 + cs[j - 1].x1) / 2 - mid)
                if off <= 0.9 * size and cost + off < step.get(j, (1e9,))[0]:
                    step[j] = (cost + off, cuts + [j])
        best = step
    return best[n][1] if n in best else [0]


_CHANGE = re.compile(r"[变變][动動化幅]|增[减減长長幅]|同比|[环環]比|按年|按季")
# 单占一行的单位说明：「（除股份及每股數據外，所有金額以千計）」「（千元，每股數額除外）」「單位：元」、
# 「人民币百万元，百分比除外」。
_UNIT_LINE = re.compile(
    r"^(?=.{2,70}$)(?:[（(].*(?:[百千万萬亿億](?:[元计計]|美元|港元)|[单單]位).*[)）]|(?:金[额額])?[单單]位[:：].*"
    r"|(?:人民[币幣]|美|港)?[百千万萬亿億]{0,2}元[，,][^。]{2,20}除外)$")


def _about_the_table(line: Line, columns) -> bool:
    """单占一行、说整张表单位的字：「（以百萬計，百分比及每股數據除外）」。它居中印在列名底下，压着当中一两列，
    算进那一列，那一列就被撑宽，旁边的「美元」「%」跟着落错地方。"""
    if len(line.segs) != 1 or not _UNIT_LINE.match(line.text):
        return False
    seg = line.segs[0]
    return bool(re.search(r"除.*外|所有金[额額]", line.text)) or sum(
        min(seg.x1, b) - max(seg.x0, a) > 0.5 for a, b in columns) >= 2


def _folded_unit(heads: list[Line]) -> list[Line]:
    """整张表的单位折成了两行：「（人民币千元，」「百分比及每股数据除外）」。也不归它压着的那几列。"""
    for above, line in pairwise(heads):
        both = above.text + line.text
        if (len(above.segs) == len(line.segs) == 1 and not re.search(r"[)）]$", above.text)
                and not re.match(r"[（(]", line.text)
                and _UNIT_LINE.match(both) and re.search(r"除.*外|所有金[额額]", both)):
            return [above, line]
    return []


def _table_title(heads: list[Line], cols, start: int, edge: float) -> list[Line]:
    """表名居中印在整张表上面（「主营业务分行业情况」），底下一行里各列另有名字：说的是整张表，不归当中那两列。"""
    if len(heads) < 2 or len(heads[0].segs) != 1 or _PERIOD.search(heads[0].text):
        return []
    line = heads[0]
    mid = (line.segs[0].x0 + line.segs[0].x1) / 2
    if abs(mid - (edge + cols[-1][1]) / 2) > line.em or abs(mid - (cols[start][0] + cols[-1][1]) / 2) < 2 * line.size:
        return []
    under = [s for s in heads[1].segs if min(line.x1, s.x1) - max(line.x0, s.x0) > 0.5]
    if len(under) == 1:
        # 「基本工资、」和底下的「补贴及」左边或右边对得齐，「购回」居中在「股份数目」上面：是这一列名字的头一行
        below, slack = under[0], 0.5 * line.em
        centred = abs(mid - (below.x0 + below.x1) / 2) < slack and line.x1 - line.x0 <= below.x1 - below.x0 + slack
        if centred or min(abs(line.x0 - below.x0), abs(line.x1 - below.x1)) < slack:
            return []
    return [line] if any(len(_split_heads(other, cols)) >= len(cols) - start for other in heads[1:]) else []


def _place_heads(
    heads: list[Line], columns, rules, notes: bool, heavy: list[bool], edge: float, named_to: float = 0,
) -> list[str]:
    """表头各层压成一行：跨几列的字写进它盖住的每一列。一列里写了两遍的名字留一遍；写着数的都留，多半是没认出来的一行。

    先看字底下有没有一截横线（横线多长就盖几列）；没有就按居中算。notes：第一列是附注编号，跨列的字不盖它。
    heavy：各列的数是不是粗体。「同比变动」那一列总在一组的末尾，跨列的字不从它开始。edge：项目名从哪里写起。
    named_to：项目名那一列写到哪里为止（知道的话）；窄窄一列「序号」折成两行，紧挨着第一列。
    """
    count = len(columns)
    whole = [line for line in heads if _about_the_table(line, columns)] or _folded_unit(heads) or _table_title(
        heads, columns, 1 if notes and count > 1 else 0, edge)
    heads = [line for line in heads if line not in whole] or heads
    cols = [list(c) for c in columns]
    change = {_nearest(cols, seg) for line in heads for seg in _split_heads(line, cols, rules)
              if _CHANGE.search(seg.text) and sum(min(seg.x1, b) - max(seg.x0, a) > 0.5 for a, b in cols) == 1}
    texts: list[list[str]] = [[] for _ in range(count + 1)]
    first = columns[0][0]
    start = 1 if notes and count > 1 else 0
    below: dict[int, Seg] = {}  # 各列下面那一行的字
    groups = _repeats(heads, cols, start, rules)
    start = groups[0][0] if groups else start  # 前面的「注册地」「业务性质」，跨列的字也不盖它们
    lined: list[tuple[float, list[int]]] = []  # 下面那一行里照横线盖着几列的字：中线、盖哪几列
    for line in reversed(heads):
        # 「智能设备业务集团」底下是「二零二六 | 二零二五」：几组就几个名字，一组一个，字距都一样，再长也不拆开
        one_each = len(line.segs) == len(groups) and all(
            cols[g[0]][0] <= (s.x0 + s.x1) / 2 <= cols[g[-1]][1] and not _PERIOD.search(s.text)
            and _evenly_set(s, line.em) for s, g in zip(line.segs, groups, strict=True)) or (
            _shared_evenly(line.segs, cols, start, line.size) is not None
            and all(_evenly_set(s, line.em) and not _PERIOD.search(s.text) for s in line.segs))
        segs = list(line.segs) if one_each else _split_heads(line, cols, rules)
        ruled_at = _under_words(
            [r for r in rules if line.y1 - 0.25 * line.size <= r[0] <= line.y1 + 0.9 * line.size], segs)
        # 「项目名称 | 期末数 | 期初数」：每一列都有名字，最左边还多一个，和项目名对齐，是第一格的
        named = len(segs) == count + 1 and segs[0].x1 < first and abs(segs[0].x0 - edge) < line.em
        side = [s for s in segs if s.x1 < first - 1.5 * line.size and s.x0 < first - 4 * line.size
                or named and s is segs[0] or s.x1 <= named_to
                or s.x1 < first and _NOTES_HEAD.match(s.text)]  # 整张表没有一行带附注号，「附注」没有自己的列
        segs = [s for s in segs if s not in side]
        texts[0][:0] = [s.text for s in side]
        if not segs:
            continue
        ruled = {}
        lone = False  # 上面没有字的列也各有一截横线：线是一列一截画的，看不出哪个字管几列
        for _, a, b in ruled_at:
            hit = [c for c in range(start, count) if a - 3 <= (cols[c][0] + cols[c][1]) / 2 <= b + 3]
            inside = [k for k, s in enumerate(segs) if a - 2 <= (s.x0 + s.x1) / 2 <= b + 2]
            if hit and len(inside) == 1:
                ruled.setdefault(inside[0], hit)
            lone = lone or bool(hit) and not inside
        if lone:
            ruled = {k: hit for k, hit in ruled.items() if len(hit) > 1}
        # 「百分比或」正对着底下一行的「百分点变动」，那一行的横线盖着两列：一句话折成两行，盖的也是这两列
        for k, s in enumerate(segs):
            same = next((hit for mid, hit in lined if abs(mid - (s.x0 + s.x1) / 2) < 0.35 * line.size), None)
            if same and k not in ruled:
                ruled[k] = same
        lined = [((segs[k].x0 + segs[k].x1) / 2, hit) for k, hit in ruled.items() if len(hit) > 1]
        if _closes_above(line, heads, segs):  # 「（以181日 | （日）」底下的「计算）」：归各自的上半截
            ruled = {k: [_nearest(cols, s)] for k, s in enumerate(segs)}
        shares = None
        if len(groups) == len(segs) and not any(_PERIOD.search(s.text) for s in segs):
            spans = [(cols[g[0]][0], cols[g[-1]][1]) for g in groups]
            # 一组的名字印在这一组的当中，或者从左边写起；偏在一边的「不计及」是底下那一列「外币换算」的头一行
            inside = [abs(s.x0 + s.x1 - a - b) / 2 <= 0.25 * (b - a) + line.size or abs(s.x0 - a) < line.size
                      for s, (a, b) in zip(segs, spans, strict=True)]
            shares = groups if all(inside) else None
        if all(len(hit) == 1 for hit in ruled.values()) and (even := _shared_evenly(segs, cols, start, line.size)):
            shares, ruled = even, {}  # 「直接 | 间接 | 直接 | 间接」各在两年的当中，底下的线只画到头一年
        names = [" ".join(t) for t in texts[1:]]
        grouped = _over_groups(segs, names, cols, line.size, start)
        if lone and grouped:  # 一组底下的横线断成了两截：按底下重复的列名分
            ruled = {}
        level = any(other is not line and abs(other.base - line.base) < 0.9 * line.em for other in heads)
        over = [c for c, (a, b) in enumerate(cols) if min(segs[0].x1, b) - max(segs[0].x0, a) > 0.5]
        if (len(segs) == 1 and not _WHOLE_NOTE.search(segs[0].text) and (line is heads[-1] or level and over)
                and any(len(_split_heads(other, cols, rules)) >= count - start for other in heads
                        if other is not line)):
            # 各列都有名字，最下面多出来一截，或者两行中间夹着一截（「（7-9月）」）：当中一列的名字折了行，
            # 不管旁边几列。底下那道线是整个表头的。压着两列的（「持股比例」底下是「直接 | 间接」）管这两列
            shares, ruled, lined = [over if level and len(over) > 1 else [_nearest(cols, segs[0])]], {}, []
        shares = (shares or _over_all(line, heads, segs, cols, start) or grouped
                  or _over_years(segs, names, cols, start)
                  or _share_out(segs, cols, line.size, start, heavy, change, below, names))
        if len(segs) == 1 and not ruled and _under_groups(line, heads, cols, shares[0]):
            shares = [[_nearest(cols, segs[0])]]
        placed: Counter = Counter()  # 这一行往各列写了几截：一列有两截的从左往右接
        for k, s in enumerate(segs):
            where = ruled.get(k) or shares[k]
            if len(where) == 1 and _WHEN_OF_TWO.search(s.text):
                # 「2024年」靠右印在「调整后 | 调整前」的后一个上面：两列说的是同一年
                others = {c for j in range(len(segs)) if j != k for c in ruled.get(j) or shares[j]}
                for a in (where[0] - 1, where[0]):
                    if a >= start and a + 1 < count and not others & {a, a + 1} and all(
                            _RESTATED.fullmatch(" ".join(texts[c + 1])) for c in (a, a + 1)):
                        where = [a, a + 1]
                        break
            if len(where) == 1:
                c = where[0]
                cols[c] = [min(cols[c][0], s.x0), max(cols[c][1], s.x1)]
                below[c] = s
            else:
                for c in where:
                    below.pop(c, None)
            for c in where:
                texts[c + 1].insert(placed[c], s.text)
                placed[c] += 1
    texts[0] += [line.text for line in whole if line not in heads]
    return [" ".join(name for k, name in enumerate(t) if name not in t[:k] or _has_amount(name)) for t in texts]


def _under_groups(line: Line, heads: list[Line], cols, share: list[int]) -> bool:
    """上面一行已经分了组（「本年增减变动 | 减值准备」），这一行单独一截盖着的几列分在两组里：表头越往下越细，
    它（「宣告发放」）正好印在整张表的当中，其实是「现金股利」那一列的名字折了行。「人民币千元」管整张表。"""
    above = max((other for other in heads if other.base < line.base - 0.5 * line.size),
                key=lambda other: other.base, default=None)
    if above is None or _COLUMN_UNIT.fullmatch(line.text) or _PERIOD.search(line.text):
        return False
    over = sum(cols[share[0]][0] < (s.x0 + s.x1) / 2 < cols[share[-1]][1] for s in above.segs)
    return 1 < over < len(share)


def _shared_evenly(segs: list[Seg], cols, start: int, size: float) -> list[list[int]] | None:
    """几截字把底下的列平分了：每一截都在它那几列的当中，不在哪一列的当中。

    只认两列、四列一组的：三列一组的，当中那一列的名字折成两行（「跌价准备/减 | 值准备」），头一行看着也在当中。
    单位归它上面那一列。
    """
    wide = (len(cols) - start) // len(segs)
    if len(segs) < 2 or wide < 2 or wide % 2 or wide * len(segs) != len(cols) - start or any(
            _COLUMN_UNIT.fullmatch(seg.text) for seg in segs):
        return None
    groups = [list(range(c, c + wide)) for c in range(start, len(cols), wide)]
    for seg, group in zip(segs, groups, strict=True):
        middle = seg.x0 + seg.x1
        off = abs(middle - cols[group[0]][0] - cols[group[-1]][1])
        if off > 2.4 * size or any(abs(middle - sum(cols[c])) <= off for c in group):
            return None
    return groups


_RESTATED = re.compile(r"[(（]?[经經]?(?:[调調]整|重述|重列)[前后後][)）]?")
_WHEN_OF_TWO = re.compile(rf"{_YEAR.pattern}|[上去]年|[年期]初|同期")


def _closes_above(line: Line, heads: list[Line], segs: list[Seg]) -> bool:
    """这一行几截都是上一行没合上的括号的下半截，一截对一截。"""
    above = max((other for other in heads if other.base < line.base), key=lambda other: other.base, default=None)
    if above is None or len(segs) < 2 or not all(re.fullmatch(r"[^（）()]{1,8}[)）]", s.text) for s in segs):
        return False
    opened = [s for s in above.segs if re.search(r"[(（][^（）()]*$", s.text)]
    return len(opened) == len(segs) and all(
        s.x0 < o.x1 and o.x0 < s.x1 for s, o in zip(segs, opened, strict=True))


def _under_words(rules: list, segs: list[Seg]) -> list[tuple[float, float, float]]:
    """横线一格一截，中间断开一两个点：「截至9月30日止九个月」正好压在断开的地方，底下两截都是它的。"""
    out: list[tuple[float, float, float]] = []
    for y, a, b in sorted(rules, key=lambda r: (round(r[0]), r[1])):
        last = out[-1] if out else None
        if last and abs(last[0] - y) < 1.5 and 0 <= a - last[2] <= 3 and any(
                s.x0 < last[2] - 2 and s.x1 > a + 2 for s in segs):
            out[-1] = (last[0], last[1], b)
        else:
            out.append((y, a, b))
    return out


def _over_all(line: Line, heads: list[Line], segs: list[Seg], cols, start: int) -> list[list[int]] | None:
    """居中写在整张表上面的期间：「截至二零二二年十二月三十一日止三個月」底下八九列各有名字，都没写日期，它管每一列。"""
    if len(cols) - start < 4 or len(line.segs) != 1 or len(_YEAR.findall(line.text)) != 1:
        return None
    if any(_YEAR.search(other.text) for other in heads if other is not line):
        return None
    mid = (line.segs[0].x0 + line.segs[0].x1) / 2
    if abs(mid - (cols[start][0] + cols[-1][1]) / 2) > 1.3 * line.size:
        return None
    return [list(range(start, len(cols)))] * len(segs)


def _over_nothing(heads: list[Line], cols, cells: list[Seg], rules) -> list[Line]:
    """底下空着的那几列，名字从表头里去掉，不然会并到旁边那一列去。cells：项目名以外的格子，有字没字都在里面。

    百度每一期有「百度一般性业务 | 爱奇艺 | 抵销及调整 | 百度集团」四列，每股收益那几行只有最后一列有数。
    表头里写着几期就重复几回、哪一个底下都是空的、最近的那一列又有自己的名字，才算。折成几行的（「抵销及」「调整」）一起
    去掉。底下写着「LIBOR加0.5%」的「年利率」不算空（腾讯的银行借款）。
    """
    parts = [[p for seg in _split_heads(line, cols, rules) for p in _pieces(seg, line.size)] for line in heads]
    filled = [*cols, *((s.x0, s.x1) for s in cells)]
    loose = {id(p) for pieces in parts for p in pieces
             if not any(min(p.x1, b) - max(p.x0, a) > 0.5 for a, b in filled)}
    words = [Counter(p.text for p in pieces) for pieces in parts]
    periods = {sum(bool(_YEAR.search(p.text)) for p in pieces) for pieces in parts} - {0, 1}
    empty = []
    for pieces, often in zip(parts, words, strict=True):
        over = [p for p in pieces if id(p) not in loose]
        own, said = {_nearest(cols, p) for p in over}, {p.text for p in over}
        empty += [(p.x0, p.x1, often[p.text]) for p in pieces if often[p.text] in periods and p.text not in said
                  and not _WHOLE_NOTE.search(p.text) and _nearest(cols, p) in own]
    out = []
    for line, pieces, often in zip(heads, parts, words, strict=True):
        # 居中印在一期上面的「（人民币元）」也可能正对着空的那一列：重复的次数不一样，或者整行都不压着数的，不动
        gone = {id(p) for p in pieces if id(p) in loose and not _PERIOD.search(p.text) and any(
            min(p.x1, b) - max(p.x0, a) > 0.5 * min(p.x1 - p.x0, b - a) and often[p.text] == n for a, b, n in empty)}
        if gone and any(id(p) not in loose for p in pieces):
            line = replace(line, segs=[p for p in pieces if id(p) not in gone])
        out.append(line)
    return out


def _pieces(seg: Seg, size: float) -> list[Seg]:
    """一截里隔着空的地方断开。打头的圆点跟着它后面的字。"""
    dot = 1 if _DOT.fullmatch(seg.chars[0].c) else 0
    cuts = [0, *(k for k, (a, b) in enumerate(pairwise(seg.chars), start=1) if b.x0 - a.x1 > 0.42 * size and k > dot),
            len(seg.chars)]
    return [_seg(seg.chars[a:b]) for a, b in pairwise(cuts)] if len(cuts) > 2 else [seg]


def _over_years(segs: list[Seg], names: list[str], cols, start: int) -> list[list[int]] | None:
    """「截至9月30日止九个月」压着「2026年 | 2025年」：自己没写是哪一年，这几个年份都归它管。

    五年的表它只压着当中两三列，两边挨着的年份也算。旁边还有别的（「增／（减）」）的，正好一截一列、把剩下的列占满才算。
    """
    told = [k for k, s in enumerate(segs) if _PERIOD.search(s.text)]
    if len(told) != 1 or _YEAR.search(segs[told[0]].text):
        return None
    whole = segs[told[0]]
    years = [m[0] if (m := _YEAR.search(name)) and _BARE_YEAR.fullmatch(name) else "" for name in names]
    under = [c for c in range(start, len(cols)) if min(whole.x1, cols[c][1]) - max(whole.x0, cols[c][0]) > 0.5]
    if len(under) < 2 or not all(years[c] for c in under):
        return None
    while under[0] > start and years[under[0] - 1]:
        under.insert(0, under[0] - 1)
    while under[-1] + 1 < len(cols) and years[under[-1] + 1]:
        under.append(under[-1] + 1)
    shares = [under if s is whole else [_nearest(cols, s)] for s in segs]
    if len({years[c] for c in under}) < len(under) or len(segs) > 1 and sorted(
            c for share in shares for c in share) != list(range(start, len(cols))):
        return None
    return shares


def _over_groups(segs: list[Seg], names: list[str], cols, size: float, start: int) -> list[list[int]] | None:
    """底下的列名一组一组重复（「金額 百分比 金額 百分比 增幅」），这一行正好一组一截：每截管一组。

    最后一截可以是别的（「2025年 | 2024年 | 新業務價值變動」），管剩下的几列。
    """
    dated = [bool(_YEAR.search(s.text) or _AUDIT.fullmatch(s.text)) for s in segs]
    # 「占本集团总额 | 占本集团总额」底下是「销售 | 采购 | 销售 | 采购」：两截一样，从头一列写起，当中落在两列之间的空里
    again = not any(dated) and len(segs) > 1 and len({s.text for s in segs}) == 1 and not any(
        a <= (s.x0 + s.x1) / 2 <= b for s in segs for a, b in cols)
    dated = dated if not again else [True] * len(segs)
    count = len(segs) - (not dated[-1])
    if count < 2 or not all(dated[:count]):
        return None
    if any(_YEAR.search(name) for name in names) and any(_YEAR.search(s.text) for s in segs):
        return None  # 底下有的列自己写着年份：「2025年1」只是右边那一列的头一行
    names = [_AUDIT.sub("", name).strip() for name in names]
    for wide in range((len(names) - start) // count, 1, -1):
        first = names[start:start + wide]
        if not all(first) or len(set(first)) < 2 or any(
                names[start + k * wide:start + (k + 1) * wide] != first for k in range(1, count)):
            continue
        groups = [list(range(start + k * wide, start + (k + 1) * wide)) for k in range(count)]
        if count < len(segs):
            groups.append(list(range(start + count * wide, len(cols))))
        if all(g and cols[g[0]][0] - size <= (s.x0 + s.x1) / 2 <= cols[g[-1]][1] + size
               and (not again or abs(s.x0 - cols[g[0]][0]) <= size) for s, g in zip(segs, groups, strict=True)):
            return groups
    return None


def _evenly_set(seg: Seg, em: float) -> bool:
    """一截字从头到尾字距一样，是一个名字。「海外业务 未分配项目」中间宽出一块，是两个名字挨在一起。"""
    gaps = sorted(b.x0 - a.x1 for a, b in pairwise(seg.chars))
    return not gaps or gaps[-1] - gaps[len(gaps) // 2] < 0.2 * em


def _repeats(heads: list[Line], cols, start: int, rules) -> list[list[int]]:
    """「2025年 2024年 同比变动 2025年 2024年」这样期间重复的几列，按重复的地方分成几组。没有重复是空表。"""
    labels = [""] * len(cols)
    for line in heads:
        for seg in _split_heads(line, cols, rules):
            touched = [c for c, (a, b) in enumerate(cols) if min(seg.x1, b) - max(seg.x0, a) > 0.5]
            if len(touched) == 1 and (_PERIOD.search(seg.text) or _CHANGE.search(seg.text)):
                labels[touched[0]] += seg.text
    first = next((c for c in range(start, len(cols)) if labels[c]), None)
    if first is None or not _PERIOD.search(labels[first]):
        return []
    begins = [c for c in range(first, len(cols)) if labels[c] == labels[first]]
    groups = [list(range(a, b)) for a, b in zip(begins, begins[1:] + [len(cols)], strict=False)]
    if len(begins) < 2 or first != start and (len(groups[0]) < 2 or len(set(map(len, groups))) > 1):
        return []
    return groups


def _alike(a: str, b: str) -> bool:
    """「最高价（港元）」「最低价（港元）」、「2025年」「2024年」：一样长，多半的字一样，是并排的两列。"""
    return len(a) == len(b) > 1 and sum(x == y for x, y in zip(a, b, strict=True)) * 2 > len(a) and a != b


def _share_out(
    segs: list[Seg], cols, size: float, start: int, heavy: list[bool], change: set[int], below: dict[int, Seg],
    names: list[str],
) -> list[list[int]]:
    """这一行表头的几截字各盖哪几列：给每截字列出居中对得上的范围，挑合起来最顺的一组。

    居中压在三列中间的字，和只属于当中那一列的字，位置一样。所以还要看：各截盖的列数一样多、
    合起来把列分完的优先；一行里有粗有细时，粗的只盖粗体的列；底下自己写着别的年份的列不归它管。
    """
    count = len(cols)
    near = [_nearest(cols, s) for s in segs]
    if len(segs) > count or count > 24:  # 有的列整列空着（同比那张表不给美元的数），它的列名对不上任何一列，不写
        over = [min(s.x1, cols[c][1]) - max(s.x0, cols[c][0]) > 0.5 for s, c in zip(segs, near, strict=True)]
        taken = {c for c, hit in zip(near, over, strict=True) if hit}
        return [[] if c in taken and not hit and _WHEN_OR_MONEY.fullmatch(s.text) else [c]
                for s, c, hit in zip(segs, near, over, strict=True)]
    weights = [sum(c.bold for c in s.chars) > 0.6 * len(s.chars) for s in segs]
    mixed = len(set(weights)) > 1 and len(set(heavy)) > 1
    options = []
    years = [set(_YEAR.findall(name)) for name in names]
    sums = [bool(re.search(r"[数數][目量]|[总總][代对對价價金额額]", name)) for name in names]
    for k, s in enumerate(segs):
        mid = (s.x0 + s.x1) / 2
        found = []
        own = set(_YEAR.findall(s.text))
        a, b = cols[near[k]]
        inside = s.x0 >= a - 1.2 * size and s.x1 <= b + 0.5 * size
        # 「金融科技及」下一行接着「企业服务」：没说完的字只属于它那一列，居中压在正当中也不算跨列。
        # 「五月三十一日」下面是「（完成日期）至」，说的是同一句话，也只属于这一列
        under = below.get(near[k])
        single = inside and bool(_UNFINISHED.search(s.text) or len(segs) == 1 and under is not None
                                 and abs(s.x1 - under.x1) <= 0.2 * size and _UNFINISHED.search(under.text))
        flush = inside and abs(s.x1 - b) <= 0.2 * size and not _PERIOD.search(s.text)
        # 「发行面值」正在「（人民币百万元）」上面，两边的列都写着自己的名字：是一格的名字和单位
        if under is not None and inside and _ONLY_UNIT.fullmatch(under.text) and not any(
                _ONLY_UNIT.fullmatch(names[c]) for c in (near[k] - 1, near[k] + 1) if 0 <= c < count):
            flush = True
        # 一行里只有这一截，右边又和下一行的字对齐：「不具有」下面是「可隨時」，是折了行的列名，管不到旁边几列。
        folded = len(segs) == 1 and flush and under is not None and abs(s.x1 - under.x1) <= 0.2 * size
        if inside and under is not None and not _PERIOD.search(s.text) and not _PERIOD.search(under.text):
            # 「未分摊」正对着下一行的「项目」：同一格的字折了行。
            apart = min(abs(s.x0 - under.x0), abs(s.x1 - under.x1), abs(mid - (under.x0 + under.x1) / 2))
            flush = flush or apart <= 0.35 * size
        for i in range(count):
            for j in range(i, count):
                if j > i and (i < start or single):
                    continue
                off = abs(mid - (cols[i][0] + cols[j][1]) / 2)
                if i == j:
                    off = min(off, abs(s.x1 - cols[j][1]))
                    if i == near[k]:
                        off = min(off, 1.2 * size)
                else:
                    off = min(off, abs(mid - (sum(cols[i]) + sum(cols[j])) / 4))
                if off <= 1.3 * size:
                    clash = mixed and any(heavy[c] != weights[k] for c in range(i, j + 1))
                    other = bool(own) and any(years[c] - own for c in range(i, j + 1))
                    # 「每股支付」管「最高价」「最低价」，管不到「购回股份数目」「总代价」
                    other = other or "每股" in s.text and any(sums[i:j + 1])
                    wrong = clash + (flush and j > i) + (j > i and i in change) + other
                    wrong += 2 * (folded and 0 < j - i < count - start - 1)
                    found.append((off / size + 1.5 * wrong, i, j))
        if start <= near[k] < count - 1 and s.x0 >= a - 0.5 * size and s.x1 > max(
                b + 1.5 * size, cols[near[k] + 1][0] - 1.2 * size) and _alike(*names[near[k]:near[k] + 2]):
            found.append((0.5, near[k], near[k] + 1))  # 「已付每股价格」从「最高价」写起，伸到「最低价」跟前：管这两列
        options.append(sorted(found)[:12])
    best: list = [1e9, None]

    def search(k: int, at: int, total: float, got: list) -> None:
        if total >= best[0]:
            return
        if k == len(segs):
            sizes = [j - i + 1 for i, j in got]
            bare = count - start - sum(sizes) if got[0][0] >= start else count - sum(sizes)
            score = total + 0.25 * bare + 0.6 * (max(sizes) - min(sizes))
            if score < best[0]:
                best[:] = [score, got]
            return
        for off, i, j in options[k]:
            if i >= at:
                search(k + 1, j + 1, total + off, got + [(i, j)])

    search(0, 0, 0.0, [])
    if best[1] is not None:
        return [list(range(i, j + 1)) for i, j in best[1]]
    out = []
    for s, c in zip(segs, near, strict=False):
        touched = [i for i in range(count) if min(s.x1, cols[i][1]) - max(s.x0, cols[i][0]) > 0.5]
        out.append(touched if len(touched) > 1 and len(segs) == 1 else [c])
    return out


# ---------------------------------------------------------------- 段落和标题


class Look(NamedTuple):
    """一行印成什么样子：字号、粗不粗、斜不斜、什么颜色、是不是居中。一份财报里，同一级的标题都印成同一个样子。"""

    em: float
    bold: bool
    slant: bool
    ink: int
    middle: bool


@dataclass(slots=True)
class Block:
    kind: str                  # h 标题，p 段落，t 表
    page: int
    text: str = ""
    level: int = 0
    table: Table | None = None
    bold: bool = False
    last_page: int = 0
    full: bool = False         # 最后一行写到了右边，下一页可能接着
    small: bool = False        # 字比正文小一截，是脚注
    leads: str = ""            # 大标题后面没有字，紧跟着小标题：那个小标题（select.choose 标的）
    lead: int = 0              # 网页上段首加粗的那一整句有几个字：年报的风险一条一段，头一句就是这一条说什么
    base: float = field(default=0.0, compare=False)  # 段落末一行的基线，排这一页的先后用
    top: float = field(default=0.0, compare=False)  # 头一行的基线
    look: Look | None = field(default=None, compare=False)  # 段落头一行印成什么样子
    span: tuple = field(default=(), compare=False)  # 左边、右边在哪里，画册页上摆方块用
    at: int = field(default=-1, compare=False)  # 整份里的第几块（ranks.filing_article 编的）
    left: bool = field(default=False, compare=False)  # 挑章节时没有留下的


@dataclass
class Filing:
    pages: int
    blocks: list
    dropped: Counter = field(default_factory=Counter)      # 当成页眉页脚去掉的
    units: dict = field(default_factory=dict)              # 其中写着单位的：{第几页: 「（以百萬計，每股數據除外）」}
    blank_pages: list = field(default_factory=list)        # 没有字，多半是图或封面
    garbled_pages: list = field(default_factory=list)      # 字库没带对照表，取出来是乱码
    figure_pages: list = field(default_factory=list)       # 整页是图表，只有刻度和图例
    drawn: dict = field(default_factory=dict)              # 别的页上画在图里、不收的字：{第几页: [一截一条]}


def join_text(a: str, b: str) -> str:
    if not a or not b:
        return a + b
    if a.endswith("-") and re.match(r"[a-z]", b):
        return a[:-1] + b if re.search(r"[a-z]-$", a) else a + b
    if re.search(r"[A-Za-z0-9,.;:%)&]$", a) and re.match(r"[A-Za-z0-9(&]", b):
        return a + " " + b
    return a + b


_ITEM = re.compile(
    r"^(?:[•●■◆▪➢►‧·*①-⑳]|[–—－\-]\s*\S|[(（][0-9０-９一二三四五六七八九十ivxa-z]{1,4}[)）]|\d{1,2}(?:\.\d{1,2}){0,3}[、.．]?\s|\d{1,2}(?:[、．)）]|\.(?!\d))"
    r"|[一二三四五六七八九十]{1,3}[、．.]|第[一二三四五六七八九十]+[节節章条條]|[附]?[注註][:：\d]|[⁰¹²³⁴⁵⁶⁷⁸⁹]{1,3}\s)")
_MARKER = re.compile(r"[•●■◆▪➢►‧·*–—]|[(（]?[0-9０-９⁰¹²³⁴⁵⁶⁷⁸⁹一二三四五六七八九十ivxa-z]{1,4}[)）、.．]?")
# 中金的年报不写「第几节」，这一章的名字只印在页眉上。
_CHAPTER = re.compile(r"^第[一二三四五六七八九十百]+[节節章]|^管理[层層][讨討][论論][与與及和]分析$")


_IN_HEAD = re.compile(r"[项項]目|日期|[一二三四五六七八九十]{1,2}[个個]月")  # 落在表外面的列名


# 印得再大也是一个值：上市日期「二零零七年七月十日」、股份代号「2020.HK」「82020（人民币柜台）」
_VALUE = re.compile(
    rf"[\d{_CN}]{{2,4}}年[\d{_CN}]{{1,3}}月[\d{_CN}]{{1,3}}日|\d{{3,6}} ?(?:[.:：]? ?HK|[（(][^（）()]+[）)])?")


def heading_level(text: str, line: Line, body_size: float) -> int:
    """标题的层级，0 表示不是标题。"""
    plain = text.strip()
    if (not plain or len(plain) > 60 or numeric(plain)
            or re.search(r"[。；;，,、：:]$|[；;]\s*(?:以?及|and|或)$", plain)
            or _UNIT_NOTE.match(plain)  # 表前面粗体的「单位：人民币百万元」「（千元）」「项目」
            or _ONLY_UNIT.fullmatch(plain) or _IN_HEAD.fullmatch(plain) or _VALUE.fullmatch(plain)):
        return 0
    if _CHAPTER.match(plain) and len(plain) <= 30:
        return 2
    if len(re.sub(r"[\W\d_]", "", plain)) < 2:
        return 0
    big = line.em > body_size * 1.15
    if not line.bold and not big:
        return 0
    if re.match(r"^[一二三四五六七八九十]{1,3}[、．.]", plain):
        return 3
    if re.match(r"^[(（][一二三四五六七八九十]{1,3}[)）]", plain):
        return 4
    if re.match(r"^\d{1,2}(?:\.\d{1,2})+", plain):
        return 5
    if re.match(r"^\d{1,2}(?![月日年%％億亿萬万千百個个大項项家倍美港人元])\D", plain):
        return 4
    if re.match(r"^[(（][0-9a-zA-Zivx]{1,3}[)）]", plain):
        return 5
    if big and len(plain) <= 30:
        return 2 if line.bold else 3
    return 3 if len(plain) <= 40 and line.bold else 0


def line_pitch(loaded) -> float:
    """正文的行距是字框高的几倍。年报有排得很松的（两倍多），按固定的倍数断段会一行断一次。"""
    ratios: Counter = Counter()
    for _, _, lines in loaded:
        for a, b in pairwise(lines):
            if (len(a.text) > 25 and len(a.segs) == len(b.segs) == 1 and a.zone == b.zone
                    and abs(a.em - b.em) < 0.1 and abs(a.x0 - b.x0) < 2.5 * a.size and b.base > a.base):
                ratios[round((b.base - a.base) / max(a.size, b.size), 1)] += 1
    usual = ratios.most_common(1)[0][0] if ratios else 0.0
    return min(max(2.1, 1.12 * usual), 3.2)


def right_edge(lines: list[Line], left: float, right: float) -> float:
    """正文写到哪儿换行：从左边起头的行里，好几行都写到的最靠右的位置。只有一行特别靠外（页眉、旁注）时不算它。

    只有表格和标题的页看不出来，照这一页最靠右的字算，标题再长也没写满一行。表格比正文宽的页，正文的左边另算。
    """
    prose = [ln for ln in lines if len(ln.segs) == 1 and len(ln.text) > 12]
    start = min((ln.x0 for ln in prose if len(ln.text) > 25), default=left)
    prose = [ln for ln in prose if ln.x0 <= start + 4 * ln.size] or lines
    widest = max(ln.x1 - ln.x0 for ln in prose)
    ends = sorted((ln.x1 for ln in prose if ln.x1 - ln.x0 >= 0.6 * widest), reverse=True)
    need = max(2, round(0.15 * len(ends)))
    found = next((x for x in ends if sum(x - 2 <= other <= x for other in ends) >= need), right)
    return found if found - left >= 0.6 * (right - left) else right


def right_edges(lines: list[Line], left: float, right: float) -> dict[int, float]:
    """字号不同的几种正文各有各的右边：表比正文宽的，底下的小字注跟着表走；项目符号下面的几行比正文窄。

    一种字号的整行话不到三行的，照整页的算，记在 0 里。
    """
    edges = {0: right_edge(lines, left, right) if lines else right}
    sizes: dict[int, list[Line]] = defaultdict(list)
    for line in lines:
        sizes[_type_size(line)].append(line)
    for size, group in sizes.items():
        if sum(len(ln.segs) == 1 and len(ln.text) > 25 for ln in group) >= 3:
            edges[size] = right_edge(group, left, right)
    return edges


def _type_size(line: Line) -> int:
    return round(2 * line.em)


def _first_word(line: Line) -> float:
    """这一行开头不能拆开的一截有多宽：连着的一串数字、字母，或者一个汉字和跟着它的标点（「共”，」）。"""
    word = re.match(r"[^\s\u2e80-\u9fff\uf900-\ufaff\uff00-\uffef]+", line.text)
    return line.size * (0.55 * len(word.group()) if word
                        else len(re.match(r"\S?[”’」』）】》、，。；：！？]*", line.text).group()))


def _spread(line: Line) -> bool:
    """一行里几截字隔得很开，是表格的一行。编号、脚注号和后面的正文隔得再开也不算。"""
    segs = line.segs[1:] if len(line.segs) > 1 and _MARKER.fullmatch(line.segs[0].text) else line.segs
    return any(b.x0 - a.x1 > 2.5 * line.size for a, b in pairwise(segs))


_NOTE_MARK = re.compile(r"[⁰¹²³⁴-⁹]")  # 脚注开头的小号数字；有的脚注正文和正文一样大
_MID_PHRASE = re.compile(r"[a-z]{2}|[（(][A-Za-z]{2}")  # 一行英文小写起头、括号起头：是上一行折下来的


_TICK_BOX = re.compile(r"[□√☑]\s*+(?:不?[适適]用|是|否|有|无|無)")  # 「□适用 √不适用」自成一行


_CARRIED_OVER = re.compile(r"[（(]\s?[续續]\s?[)）]$")  # 「未经审计简明合并营运报表（续）」：说完了，下一行是另一条
# 「收入增长归因于」，下一行「(i) 持续优化……」是同一句。「……任期等方面；及」是说完了的一条
_WANTS_MORE = re.compile(r"(?:[因由基源用][于於]|包括|(?<![；;])[及和与與或])$")


def paragraphs(lines: list[Line], left: float, edges: dict[int, float], body_size: float,
               pitch_limit: float = 2.1) -> list[Block]:
    out: list[Block] = []
    cur: list[Line] = []
    lines = _side_by_side(lines)
    own = _own_edges(lines)
    prose = any(re.search(r"[，。；]", ln.text) for ln in lines)
    pitches = {id(b): b.base - a.base for a, b in pairwise(lines)}  # 每一行离上一行多远

    def edge(line: Line) -> float:
        right = edges.get(_type_size(line), edges[0])
        return min(right, own.get(id(line), right))

    def flush() -> None:
        if not cur:
            return
        text = ""
        for ln in cur:
            text = join_text(text, re.sub(r"  +", " ", ln.text) if len(cur) > 1 else ln.text)
        if cur[0].em >= 3 * body_size:
            text = re.sub(r"[⁰¹²³⁴⁵⁶⁷⁸⁹]+$", "", text)  # 页首的大字和页码排在一行上
        level = 0
        lines = 4 if cur[0].em >= 1.8 * body_size and len(text) <= 30 else 2  # 窄窄一栏里的大字，三个字就折一行
        if len(cur) <= lines and len(cur[0].segs) == 1 and all(ln.bold == cur[0].bold for ln in cur):
            level = heading_level(text, cur[0], body_size)
        full = cur[-1].x1 >= edge(cur[-1]) - 2.2 * cur[-1].size
        note = cur[0].em < 0.85 * body_size or bool(_NOTE_MARK.match(text))
        out.append(Block("h" if level else "p", cur[0].page, text, level, None, cur[0].bold, cur[-1].page, full, note,
                         base=cur[-1].base, top=cur[0].base, look=_look(cur, left, edges[0]),
                         span=(min(ln.x0 for ln in cur), max(ln.x1 for ln in cur))))
        cur.clear()

    for line, after in pairwise([*lines, None]):
        if cur:
            prev = cur[-1]
            pitch = line.base - prev.base
            # 写到了右边，或者下一行开头那个数、那个词放不下才换的行。长长一行停在顿号、逗号上的，话也没完
            full = prev.x1 >= edge(prev) - max(2.2 * prev.size, _first_word(line) + 0.5 * prev.size) or (
                len(prev.text) >= 25 and prev.text[-1] in "、，" and not _ITEM.match(line.text))
            # 最长的一行也才十来个字：是一串人名、地址，一行一条。一行只放得下四五个字的，是空表里窄窄的一栏行名；
            # 有逗号、句号的，是窄窄一格里折了行的话；两行挨着、上下都隔得开的，是一条折成的两行
            if (5.5 * prev.em <= edge(prev) - left < 14 * prev.em and prev.em <= 1.2 * body_size
                    and not prose and not _open_bracket(prev.text) and not _MID_PHRASE.match(line.text)
                    and (re.match(r"[\u4e00-\u9fff]{2,6}[：:]", line.text) or not (  # 「任期：2024年3月至今」另是一条
                        len(cur) == 1 and min(pitches.get(id(prev), math.inf),
                                              pitches.get(id(after), math.inf)) > 1.3 * pitch))):
                full = False
            same = abs(line.em - prev.em) <= 0.12 * prev.em
            indent = line.x0 - prev.x0
            # 第二行可以比第一行缩进（编号后面对齐着写），缩进得很多的是另一行靠右、居中的字
            fresh = abs(indent) > 0.9 * line.size and len(cur) > 1 or indent > 6 * line.size
            # 段首空两格，只有一行、正好写满、也说完了：下一行也空两格，是另一段。接上的话，它自己的第二行会被甩出去
            fresh = fresh or (len(cur) == 1 and abs(indent) < 0.3 * line.size and prev.x0 > left + 1.2 * line.size
                              and not _open(prev.text))
            # 再下一行往左回两格接着写：这一行是段首，上一行是标题或者说完了的一段。靠右印的「单位：千元」也自成一行
            fresh = fresh or line.x1 >= edge(line) - 2.2 * line.size and _leads(line, after, pitch_limit) \
                and after.base - line.base <= 1.3 * pitch
            # 大字换了颜色，是另一条
            fresh = fresh or line.em > 1.2 * body_size and line.bold and prev.bold and (
                line.segs[0].chars[0].ink != prev.segs[0].chars[0].ink)
            fresh = fresh or len(cur) == 1 and indent < -4 * line.size and len(prev.text) < 25 and not re.search(
                r"[，。、；]", prev.text)
            fresh = fresh or bool(_TICK_BOX.match(line.text) or _CARRIED_OVER.search(prev.text))
            # 居中的一句括号里的话折成两行：「（除股份、每股数据外，」「所有金额以千计）」
            if len(cur) == 1 and _open_bracket(prev.text) and re.fullmatch(r"[^（(]*[)）]", line.text) and (
                    abs(line.x0 + line.x1 - prev.x0 - prev.x1) < 2 * line.em):
                full, fresh = True, False
            item = _ITEM.match(line.text) and not (_open(prev.text) and abs(indent) < 0.5 * line.size and (
                len(cur) > 1 or len(prev.text) >= 25 and _WANTS_MORE.search(prev.text)))
            # 「……的資料載列於附｜註28(a)。」：上一行没说完，说的是去看哪一条附注
            item = item and not (re.match(r"附?[注註]\d", line.text) and _open(prev.text) and len(prev.text) >= 10)
            weight = line.bold != prev.bold and len(prev.text) < 40 and len(cur) == 1 and not (
                # 段首空两格、开头几句加粗，写满了没说完；下一行回到左边接着写，是同一段。
                # 开头那句加粗的话折到了下一行，也是
                prev.bold and prev.x1 >= edge(prev) - prev.em and (
                    _leads(prev, line, 3.2) or _open(prev.text) and line.segs[0].chars[0].bold))
            # 上一行正好写满、也说完了，这一行没写满又没有标点：一句话不会这样收尾，它是下一节的标题
            title = not _open(prev.text) and (line.bold and not prev.bold or _bare(line, edge(line)))
            # 上一行也写满了，没有句号；这一行加粗，又比段里的行距隔得开
            title = title or line.bold and not prev.bold and len(cur) > 1 and pitch > 1.4 * (prev.base - cur[-2].base)
            # 写满了、话没说完，下一行又顶着左边、和上一行对齐，或者缩在编号后面：行距排得再松也是同一段
            lined = min(abs(line.x0 - left), abs(indent)) < 0.5 * line.size or (
                len(cur) == 1 and 0 < indent <= 3 * line.size and _ITEM.match(prev.text))
            # 自己一行的「（截至6月30日）」，话说完了
            note = len(cur) == 1 and re.fullmatch(r"[（(][^（）()]*[)）]", prev.text)
            limit = min(pitch_limit, 1.9) if note else 3.2 if full and _open(prev.text) and lined else pitch_limit
            if pitch > limit * max(prev.size, line.size) or not full or not same or fresh or item or weight or title \
                    or _spread(line) or _spread(prev):
                flush()
        cur.append(line)
    flush()
    return out


def _side_by_side(lines: list[Line]) -> list[Line]:
    """并排两张图底下各写着一句话，右边那句折了行：「上市年费大致持平。｜上市费上升50%，主要」「原因是……」。
    一行拆成两行，右边那半行和它底下的接着读。"""
    out: list[Line] = []
    for line, after in pairwise([*lines, None]):
        if (after is not None and len(line.segs) == 2 and len(after.segs) == 1 and _spread(line)
                and abs(after.x0 - line.segs[1].x0) <= 0.3 * line.em and after.base - line.base <= 2.1 * line.size
                and line.segs[0].text[-1] in "。；" and _open(line.segs[1].text) and len(line.segs[1].text) >= 8):
            out += [replace(line, segs=[seg]) for seg in line.segs]
        else:
            out.append(line)
    return out


def _look(lines: list[Line], left: float, right: float) -> Look:
    chars = [ch for line in lines for seg in line.segs for ch in seg.chars]
    first = lines[0]
    middle = all(abs((ln.x0 + ln.x1) - (left + right)) < 2 * ln.em and ln.x0 > left + 2 * ln.em for ln in lines)
    return Look(round(first.em, 1), first.bold, 2 * sum(ch.slant for ch in chars) > len(chars),
                Counter(ch.ink for ch in chars).most_common(1)[0][0], middle)


def _leads(line: Line, after: Line | None, pitch_limit: float) -> bool:
    """段首空两格：这一行没说完，下一行往左回两格接着写。"""
    return (after is not None and 1.5 * line.em <= line.x0 - after.x0 <= 2.8 * line.em
            and abs(after.em - line.em) <= 0.06 * line.em and 0 < after.base - line.base <= pitch_limit * line.size
            and len(line.text) >= 15 and _open(line.text) and not _ITEM.match(after.text))


def _own_edges(lines: list[Line]) -> dict[int, float]:
    """排得比正文窄的几行（项目符号下面的话、格子里的一段话、图旁边的半栏），自己的右边在哪儿：{哪一行: 右边}。

    这一块里四行以上停在同一处、挨着的一串字里没有一行伸得更远（行末的句号可以挂出去半个字）：那里就是右边。
    停得参差不齐的，要从同一处起头、写的是带逗号的话，多半的行都离最远的那一行不到两个字。
    同一处起头的段落有宽有窄（旁边印着图的那几段窄），先拿开最宽的几段，再看剩下的。
    """
    out: dict[int, float] = {}
    columns: dict = defaultdict(list)
    stops: dict = defaultdict(list)
    for line in sorted((ln for ln in lines if not _spread(ln)), key=lambda ln: ln.x0):
        stops[_type_size(line)].append(line.x1)
        for (size, x0), group in columns.items():
            if size == _type_size(line) and line.x0 - x0 <= 0.4 * line.em:
                group.append(line)
                break
        else:
            columns[_type_size(line), line.x0] = [line]
    for group in columns.values():
        parts: list[list[Line]] = []  # 上下挨着的几行一段
        for line in sorted(group, key=lambda ln: ln.base):
            if parts and line.base - parts[-1][-1].base <= 2.1 * line.size:
                parts[-1].append(line)
            else:
                parts.append([line])
        while rest := [ln for part in parts for ln in part]:
            far = max(ln.x1 for ln in rest)
            near = {id(ln): ln.text for ln in rest if far - ln.x1 <= 2.2 * ln.size}
            if len(near) >= 4 and 2 * len(near) >= len(rest) and far - rest[0].x0 >= 12 * rest[0].em and 2 * sum(
                    bool(re.search(r"[，、]", text)) for text in near.values()) >= len(near):
                out.update((id(ln), far) for ln in rest)
                break
            parts = [part for part in parts if not any(id(ln) in near for ln in part)]
    run: list[Line] = []
    for line in [*lines, None]:
        if run and (line is None or abs(line.em - run[-1].em) > 0.06 * line.em
                    or not 0 < line.base - run[-1].base <= 2.1 * run[-1].size):
            run = [ln for ln in run if not _spread(ln)]
            for one in run:
                ends = [ln.x1 for ln in run if abs(ln.x0 - one.x0) <= 3 * one.em]
                here, there = (sum(abs(x - one.x1) <= 0.6 for x in xs) for xs in (ends, stops[_type_size(one)]))
                if one.x1 - one.x0 >= 12 * one.em and max(ends) - one.x1 <= 0.6 * one.em and here >= 2 and there >= 4:
                    out[id(one)] = one.x1
            run = []
        if line is not None:
            run.append(line)
    return out


def _open(text: str) -> bool:
    """这一行没说完，下一行还接着。「（2026年上半年：3,000万元；」停在括号里面，也没说完。"""
    return bool(re.search(r"[（(][^）)]*$", text)) or not re.search(r"[。：:；;！？][”’」』）)]*$", text)


def _bare(line: Line, right: float) -> bool:
    """没写满的一行，除了顿号一个标点也没有。"""
    return line.x1 < right - 4 * line.size and len(line.text) >= 2 and not re.search(r"[，。；：！？,;:!?]", line.text)


# ---------------------------------------------------------------- 分栏

# 印成杂志样子的报告：正文排成左右两栏，图表贴在正文旁边。按行从左读到右会把两栏的字搅在一起，
# 所以先找中间那条从上到下没有字的缝，缝两边各读各的。普通的报告一条这样的缝也没有，照原来的走。


@dataclass(slots=True)
class _Run:
    """一行里连着的一截字。"""

    base: float
    x0: float
    x1: float
    size: int
    prose: bool
    chars: list
    row: int


_GAP = 5.0  # 缝至少这么宽
_COLUMN = 0.22  # 一栏正文至少占版心的几成（排成三栏的每栏不到三成）
_DATE_WORDS = frozenset("〇零一二三四五六七八九十年月日截至止")  # 光有日期不算一句话
_OPENING = frozenset("「『（《〈【〔“‘")
_BRACKETED = re.compile(r"(?:[（(][^（）()]{1,12}[）)])++")  # 「（人民币百万元）（人民币百万元）」是表头，也不算


def _starts(ch: Char) -> float:
    """行首的字从哪里开始。全角的「、（只有右半边有笔画，排版时往左让出半个字，字框伸到栏外面。"""
    return max(ch.x0, ch.mid - 0.25 * (ch.em or ch.size)) if ch.c in _OPENING else ch.x0


def _runs(chars: list) -> list[_Run]:
    out: list[_Run] = []
    row: list = []
    number = 0

    def flush() -> None:
        nonlocal number
        number += 1
        row.sort(key=lambda c: c.mid)  # 「”（」挤在一起印的，括号的左边比引号还靠左
        cur = [row[0]]
        for a, b in zip(row, [*row[1:], None], strict=False):
            if b is not None and b.x0 - a.x1 <= max(_GAP, 0.9 * (a.em or a.size)):
                cur.append(b)
                continue
            solid = [c for c in cur if c.c != " "]
            if solid:
                words = sum(c.c.isalpha() and c.c not in _DATE_WORDS for c in solid)
                # 「於2025年12月31日，集团可作日常营运之用」有逗号就是一句话，日期、数字占得多也算
                need = 0.3 if any(c.c in "，。" for c in solid) else 0.45
                prose = (len(solid) >= 14 and words >= need * len(solid)
                         and not _BRACKETED.fullmatch("".join(c.c for c in solid)))
                x0, x1 = _starts(solid[0]), max(c.x1 for c in solid)
                out.append(_Run(solid[0].base, x0, x1, len(solid), prose, cur, number))
            cur = [b]
        row.clear()

    for char in sorted((c for c in chars if c.c != " "), key=lambda c: (c.base, c.x0)):
        if row and char.base - row[0].base > 1.0:
            flush()
        row.append(char)
    if row:
        flush()
    return out


# 悬在段落左边的记号。括号里是数字的不算：表里的负数也这么写
_HANGS = re.compile(r"[•●■·]|[(（](?:[a-z]|[ivx]{2,4}|[一二三四五六七八九十]{1,3})[)）]|\d{1,2}[.．]")


def _gutters(runs: list[_Run], left: float, right: float) -> list[tuple[float, float]]:
    """可能是缝的地方：好几行正文从同一个位置起头（缝在它左边），或者写到同一个位置为止（缝在它右边）。"""
    width = right - left
    found: list[tuple[float, float]] = []
    starts = sorted(r.x0 for r in runs if r.prose and r.x0 > left + 0.2 * width)
    ends = sorted(r.x1 for r in runs if r.prose and r.x1 < right - 0.12 * width)
    dots = [r.x0 for r in runs if _HANGS.fullmatch("".join(c.c for c in r.chars).strip())]
    figures = sorted(r.x1 for r in runs if not r.prose and left + 0.3 * width < r.x1 < right - 0.12 * width
                     and any(c.c.isdigit() for c in r.chars))  # 表格最右一列的数，图贴在表格右边
    for values, need, before in ((starts, 4, True), (ends, 3, False), (figures, 3, False)):
        group: list[float] = []
        for value in [*values, math.inf]:
            if group and value - group[0] > 1.5:
                if len(group) >= need:
                    edge = min(group) if before else max(group)
                    if before:  # 右栏每段前面有圆点、悬着「(iii)」，也是右栏的；「4.」底下又悬着「(a)」的，还要往左
                        steps = [edge]
                        while nearer := [d for d in dots if steps[-1] - 30 < d < steps[-1]]:
                            steps.append(min(nearer))
                        found += [(at - _GAP, at - 0.5) for at in reversed(steps)]
                    else:
                        found.append((edge + 0.5, edge + _GAP))
                    if values is figures:  # 负数的右括号、底下的注释伸到数字右边去
                        found += [(edge + d, edge + d - 0.5 + _GAP) for d in (4.5, 9.0)]
                group = []
            group.append(value)
    return found


def _bands(
    runs: list[_Run], gutter: tuple[float, float], tables: list[Table], rules: list, apart,
) -> list[tuple[float, float]]:
    """这条缝在哪几段高度上真的把两边隔开。返回 [(上, 下)]。"""
    a, b = gutter
    marks = [(r.base, r.x0 < b - 1 and r.x1 > a + 1, r) for r in runs]  # 碰到缝边一点点的，还是那一边的字
    marks += [(y, True, None) for t in tables if t.x0 < a and t.x1 > b for y in (t.y0, t.y1)]
    marks.sort(key=lambda m: m[0])
    # 项目名在左、数在右、同一行对着的是表格，不是两栏。连着三行就当它跨过这条缝。
    rows: list[list] = []
    for mark in marks:
        if rows and mark[0] - rows[-1][0][0] <= 1.0:
            rows[-1].append(mark)
        else:
            rows.append([mark])
    # 通栏的表，缝正好落在两列中间：表里的横线从缝上穿过去，挨着它的两行都是数。线上线下不是一段。
    figures = [sum(_amount(m[2]) for m in row if m[2]) >= 2 and not any(m[2].prose for m in row if m[2])
               for row in rows]
    for y in sorted({y for y, x0, x1 in rules if x0 < a and x1 > b}, reverse=True):
        at = next((i for i, row in enumerate(rows) if row[0][0] > y), len(rows))
        if sum(figures[max(0, at - 2):at + 2]) >= 2:
            rows.insert(at, [(y, True, None)])
    tabular = []
    for row in rows:
        lefts = [m[2] for m in row if m[2] is not None and not m[1] and m[2].x1 <= a + 1]
        rights = [m[2] for m in row if m[2] is not None and not m[1] and m[2].x0 >= b - 1]
        tabular.append(bool(lefts and rights) and not any(r.prose for r in rights))
    out: list[tuple[float, float]] = []
    band: list = []

    def sides(runs: list[_Run]) -> tuple[list[_Run], list[_Run]]:
        return [r for r in runs if r.x1 <= a + 1], [r for r in runs if r.x0 >= b - 1]

    paired = [False] * len(rows)
    for crossing, group in groupby(range(len(rows)), key=lambda i: any(m[1] for m in rows[i])):
        at = list(group)
        if not crossing and _two_tables(*sides([m[2] for i in at for m in rows[i]])):
            for i in at:
                paired[i] = True
    for i, row in enumerate([*rows, None]):
        inside = row is not None and not any(m[1] for m in row)
        if inside and tabular[i] and not paired[i]:
            j = k = i
            while j > 0 and tabular[j - 1]:
                j -= 1
            while k + 1 < len(rows) and tabular[k + 1]:
                k += 1
            inside = k - j < 2
        if inside:
            band.extend(m[2] for m in row)
            continue
        if row is not None:
            band = _without_head(band, b)
        if band and apart(*sides(band)):
            out.append((band[0].base, band[-1].base))
        band = []
    return out


def _without_head(band: list[_Run], gutter: float) -> list[_Run]:
    """两栏正文下面紧跟着一张通栏的表：表头几个字全在缝的右边，会被当成右栏的末几行。从表头起不算在两栏里。"""
    column = min((r.x0 for r in band if r.prose and r.x0 >= gutter - 1), default=None)
    if column is None:
        return band

    def head(run: _Run) -> bool:
        text = "".join(c.c for c in run.chars)
        return run.x0 > column + 40 or run.x0 >= gutter - 1 and len(text) <= 16 and bool(_PERIOD.search(text))

    keep = at = len(band)
    for _ in range(8):
        if not at:
            break
        same = [r for r in band[:at] if abs(r.base - band[at - 1].base) <= 1.0]
        if any(r.prose or r.chars[-1].c in "。；" for r in same):
            break
        at -= len(same)
        if all(map(head, same)):
            keep = at
    return band[:keep]


_COLUMN_NAME = re.compile(
    rf"(?:截至|[于於]|止|[{_CN}\d]+(?:年度?|[个個]?月|日)|\d{{4}}|期[间間]|人民[币幣]|[百千][万萬]?元|年度|{_AUDIT.pattern}|\s)++")


def _column_name(run: _Run) -> bool:
    """「截至2026年6月30日止」「6个月期间」「(未经审计)」：表头里的字，底下是数，不是另一块文章。
    整截都得是期间、单位：「2030年中国中产阶级规模」是贴在正文旁边的话。"""
    return bool(_COLUMN_NAME.fullmatch("".join(c.c for c in run.chars).strip()))


def _level(runs: list[_Run], with_: list[_Run]) -> float:
    """这些字里有几成和另一边的字在同一条行线上。"""
    bases = [r.base for r in with_]
    return sum(any(abs(r.base - base) <= 1.0 for base in bases) for r in runs) / max(len(runs), 1)


def _in_step(runs: list[_Run], with_: list[_Run]) -> float:
    """这些字离另一边最近的一条行线，有几成差得一样多：名字一个字体、数一个字体的表，整张表都差那么两三点。"""
    gaps = Counter(round(gap) for r in runs
                   if abs(gap := min((one.base - r.base for one in with_), key=abs)) <= 0.5 * _em(r.chars))
    return max((n + gaps[gap + 1] for gap, n in [*gaps.items()]), default=0) / len(runs)


def _named(runs: list[_Run], slack: float = 1.0) -> int:
    """「项目名对着数」的行有几行。slack 是名字和数最多上下差多少还算一行。"""
    rows: list[list[_Run]] = []
    for run in sorted(runs, key=lambda r: r.base):
        if rows and run.base - rows[-1][0].base <= slack:
            rows[-1].append(run)
        else:
            rows.append([run])
    return sum(1 for row in rows
               if len(row) > 1 and any(c.c.isalpha() for c in min(row, key=lambda r: r.x0).chars)
               and any(any(c.c.isdigit() for c in r.chars) for r in row[1:]))


def _long_rules(page: Page) -> list[tuple[float, float, float]]:
    """横贯半页以上的横线。图的底线、单栏里小表的线没有这么长。"""
    return [rule for rule in page.rules if rule[2] - rule[1] >= 0.5 * page.width]


def _amount(run: _Run) -> bool:
    return numeric("".join(c.c for c in run.chars))


def _two_tables(lefts: list[_Run], rights: list[_Run]) -> bool:
    """左右并排的两张表：各有各的项目名，行线对不齐。"""
    return (min(_named(lefts), _named(rights)) >= 3
            and max(_level(lefts, rights), _level(rights, lefts)) <= 0.5)


def _figure(runs: list[_Run], curves: list) -> bool:
    """这一块是图：底下画着曲线、斜线，没有成句的话，也不是「项目名对着数」的表。剩下的刻度和图例取成字没有意义。"""
    if not runs or any(r.prose for r in runs) or _named(runs) >= 3:
        return False
    x0, x1 = min(r.x0 for r in runs), max(r.x1 for r in runs)
    y0, y1 = min(r.base for r in runs) - 12, max(r.base for r in runs) + 2
    return sum(x0 <= x <= x1 and y0 <= y <= y1 for x, y in curves) >= 6


def _in_large_type(page: Page, runs: list[_Run], body: float) -> list[Char]:
    """整页都是图的（牌子的图标旁边写着店数、地图上的国名）：印得大的几句是说给人读的，连同紧挨着它的小字
    一处一格（「线下单品牌店」「我们的多品牌覆盖全球约」「13,000家」），记进 page.cards；这一页的名字、
    单独一行的照平常排，返回。别的是图上的字，记进 drawn。"""
    def worded(piece: list[_Run]) -> float:
        return max((_em(r.chars) for r in piece if r.size > 1 and not any(c.c.isdigit() for c in r.chars)), default=0.0)

    def said(piece: list[_Run]) -> str:
        return join_chars([c for r in piece for c in r.chars])

    pieces = []
    for piece in _pieces_beside(runs, body):
        if max(_em(r.chars) for r in piece) < 1.2 * body:
            page.drawn += [join_chars(r.chars) for r in piece]
        else:
            pieces.append(piece)
    most = max(map(worded, pieces), default=0.0)
    names = [piece for piece in pieces if worded(piece) >= 0.95 * most]  # 印得最大的，只有一处才是这一页的名字
    # 页眉上写着章名和这一页的名字：「管理层讨论与分析 | 战略」
    heads = {piece[0].base for piece in pieces
             if len(names) == 1 and piece is not names[0] and said(piece) == said(names[0])}
    left: list[Char] = []
    for piece in pieces:
        if piece[0].base in heads:
            page.drawn.append(said(piece))
        elif len({r.row for r in piece}) == 1 or len(names) == 1 and piece is names[0]:
            left += [c for r in piece for c in r.chars]
        else:
            page.cards.append((*_bounds(piece), _card(page.number, piece, body)))
    return left


def _columns(lefts: list[_Run], rights: list[_Run], wide: float) -> bool:
    """两栏正文：两边都是一整栏宽的长行，别的字不多。"""
    for side in (lefts, rights):
        long = [r for r in side if r.x1 - r.x0 >= wide]
        starts = [r.x0 for r in long if r.prose]
        # 「比下降0.3个百分点至20.7%（二零二四」数字占了大半，单看不像句子；和正文对着同一条左边的也是正文
        filled = sum(r.size for r in long if r.prose or any(abs(r.x0 - x) <= 1.5 for x in starts))
        if len(starts) < 4 or filled < 0.6 * sum(r.size for r in side):
            return False
    return True


def two_columns(chars: list, tables: list[Table], rules: list) -> bool:
    """这一页有没有左右并排的两栏正文。"""
    runs = _runs(chars)
    if len(runs) < 8:
        return False
    left, right = min(r.x0 for r in runs), max(r.x1 for r in runs)
    wide = _COLUMN * (right - left)
    return any(_bands(runs, gutter, tables, rules, lambda a, b: _columns(a, b, wide))
               for gutter in _gutters(runs, left, right))


def _notes_below(column: list, below: list) -> list:
    """左栏末一行是「附注：」，几条注从底下起横着写过两栏（安踏的财务概况）：跟着左栏读。
    隔到右栏后面去，就归到了右栏末一节名下。"""
    last = max((c.base for c in column), default=0)
    head = [c for c in column if last - c.base <= 1.0]
    if not re.fullmatch(r"\s*(?:附\s*)?[註注]\s*[:：]\s*", "".join(c.c for c in sorted(head, key=lambda c: c.mid))):
        return []
    em, end = _em(head), last
    for run in sorted(_runs(below), key=lambda r: r.base):
        if abs(_em(run.chars) - em) > 0.12 * em or run.base - end > 2.2 * em:
            break
        end = run.base
    return [c for c in below if c.base <= end + 1.0] if end > last else []


def zones(chars: list, tables: list[Table], rules: list, curves: list, drawn: list, depth: int = 0) -> list[list]:
    """杂志式版面的一页分成几块字，按先后读。不用分的页就是一块。贴在正文、表格旁边的图不要，图上的字记进 drawn。"""
    runs = _runs(chars)
    if depth > 6 or len(runs) < 8:
        return [chars]
    left, right = min(r.x0 for r in runs), max(r.x1 for r in runs)
    wide = _COLUMN * (right - left)

    def beside(lefts: list[_Run], rights: list[_Run]) -> bool:
        """一边是正文或者表格，另一边是图；或者正文旁边另有一块字、一张表，行线对不上；或者并排两张表。"""
        if _two_tables(lefts, rights):
            return True
        for text, other in ((lefts, rights), (rights, lefts)):
            if len(other) < 3:
                continue
            figure = _figure(other, curves)
            cells = [r for r in other if not _column_name(r)]  # 光有列名和数的，是一张表的右半边，项目名在左边
            words = sum(any(c.c.isalpha() for c in r.chars) for r in cells) >= 0.7 * len(other)
            long = sum(r.prose and r.x1 - r.x0 >= wide for r in text)
            if (figure or words or _named(cells) >= 3) and long >= 3 and _level(other, text) < 0.5:
                return True
            # 对得上的多，就是切在表格两列中间，切掉的那列还对着行
            if figure and len(other) >= 5 and _named(text) >= 3 and _level(other, text) < 0.2:
                return True
        return False

    best: tuple = (0, None, [])
    for gutter in _gutters(runs, left, right):
        bands = _bands(runs, gutter, tables, rules, lambda a, b: _columns(a, b, wide) or beside(a, b))
        weight = sum(r.size for r in runs for top, bottom in bands if top <= r.base <= bottom)
        if weight > best[0]:
            best = (weight, gutter, bands)
    if best[1] is None:
        return [chars]
    middle = sum(best[1]) / 2
    for top, bottom in best[2]:
        inside = [r for r in runs if top <= r.base <= bottom]
        for side in ([r for r in inside if r.x1 < middle], [r for r in inside if r.x0 >= middle]):
            if _figure(side, curves):
                gone = {id(c) for r in side for c in r.chars}
                drawn += [join_chars(r.chars) for r in side]
                return zones([c for c in chars if id(c) not in gone], tables, rules, curves, drawn, depth + 1)
    parts: list[list] = []
    rest = sorted(chars, key=lambda c: c.base)
    for top, bottom in best[2]:
        parts.append([c for c in rest if c.base < top - 1.0])
        inside = [c for c in rest if top - 1.0 <= c.base <= bottom + 1.0]
        column = [c for c in inside if c.mid < middle]
        rest = [c for c in rest if c.base > bottom + 1.0]
        notes = _notes_below(column, rest)
        gone = {id(c) for c in notes}
        rest = [c for c in rest if id(c) not in gone]
        parts += [column, notes, [c for c in inside if c.mid >= middle]]
    parts.append(rest)
    return [zone for part in parts if any(c.c != " " for c in part)
            for zone in zones(part, tables, rules, curves, drawn, depth + 1)]


def _frames(page: Page, runs: list[_Run]) -> list[tuple[float, float, float, float]]:
    """正文旁边画了一圈框的图和表：(左, 右, 上, 下)。正文排到框边就换行，框里框外的行线对不上。

    表里相邻两条竖线围出来的几列不算：上下两条横线一直伸到框外。单给数字列画的框也不算：框里的数和
    左边的项目名对着行，是同一张表（香港交易所的权益变动表）。
    """
    found: list[tuple[float, float, float, float]] = []
    for (x0, a0, b0), (x1, a1, b1) in combinations(sorted(page.vlines), 2):
        top, bottom = (a0 + a1) / 2, (b0 + b1) / 2
        if x1 - x0 < 0.2 * page.width or bottom - top < 60 or max(abs(a0 - a1), abs(b0 - b1)) > 5 or not all(
                any(abs(y - edge) <= 8 and abs(a - x0) <= 8 and abs(b - x1) <= 8 for y, a, b in page.hlines)
                for edge in (top, bottom)):
            continue
        level = [r for r in runs if top < r.base < bottom]
        inside = [r for r in level if x0 <= r.x0 < x1]
        beside = [r for r in level if r.x1 <= x0 or r.x0 >= x1]
        prose = [r for r in beside if r.prose]
        if len(prose) >= 3 and max(_level(prose, inside), _level(inside, beside)) < 0.5:
            found.append((x0, x1, top, bottom))
    return [f for f in found if not any(
        g is not f and g[0] <= f[0] and g[1] >= f[1] and g[2] <= f[2] and g[3] >= f[3] for g in found)]


def _unframed(page: Page, chars: list) -> list[list]:
    """框里的字拿出来放在这一页最后，框外的照样从上往下读。没有框的页就是一块；框里是柱状图、折线图的不要。"""
    parts: list[list] = []
    boxes: list[list] = []
    rest = chars
    for x0, x1, top, bottom in sorted(_frames(page, _runs(chars)), key=lambda f: f[2]):
        inside = [c for c in rest if x0 <= c.mid <= x1 and top <= c.base <= bottom + 2]
        taken = {id(c) for c in inside}
        rest = [c for c in rest if id(c) not in taken]
        runs = _runs(inside)
        drawn = any(_holds((x0, x1, top, bottom), chart) for chart in page.charts)
        if not drawn or _named(runs) >= 3 or sum(r.prose for r in runs) >= 3:
            boxes.append(inside)
        else:
            page.drawn += [join_chars(r.chars) for r in runs]
        # 框旁边那几行比别处窄，自成一块，写没写满跟自己比。框底下紧挨着的几行多半也还窄着：一句话没完，一张表没排完。
        below = _runs([c for c in rest if c.base > bottom])
        for _, row in groupby(below, key=lambda r: r.row):
            line = list(row)
            if line[0].base - bottom > 1.6 * line[0].chars[0].size or any(r.x1 > x0 and r.x0 < x1 for r in line):
                break
            bottom = max(r.base for r in line)
        above, beside = [c for c in rest if c.base < top], [c for c in rest if top <= c.base <= bottom]
        if above and beside and max(c.x1 for c in above) <= max(c.x1 for c in beside):
            above, beside = [], above + beside  # 框上面只有这一栏的标题：和下面的正文是一块
        parts += [above, beside]
        rest = [c for c in rest if c.base > bottom]
    return [part for part in [*parts, rest, *boxes] if any(c.c != " " for c in part)]


def _pulled_out(chars: list) -> tuple[list, list[list]]:
    """正文旁边放大了印的数（「17,272.94亿元」，底下一行小字「个人贷款余额」）单独拿出来。

    它和旁边的正文印在同样高的几行上，留在原处，一句话会被它从中间切断。这个数的名字也有印在上面的
    （安踏「股东应占溢利」）。返回 (剩下的字, [一处的字])。
    """
    runs = _runs(chars)
    sizes: Counter = Counter()
    for run in runs:
        if run.prose:
            sizes[round(2 * _em(run.chars)) / 2] += run.size
    if not sizes:
        return chars, []
    body = sizes.most_common(1)[0][0]
    found: list[list[_Run]] = []
    tabled: list[_Run] = []
    for at, big in enumerate(runs):
        if big.size > 14 or not any(c.c.isdigit() and c.em >= 1.5 * body for c in big.chars):
            continue
        ahead = max((r for r in runs if r.x1 < big.x0 and abs(r.base - big.base) <= body), key=lambda r: r.x1,
                    default=None)
        named = ahead is not None and not ahead.prose and any(c.c.isalpha() for c in ahead.chars) and not any(
            c.c.isdigit() and c.em >= 1.5 * body for c in ahead.chars)
        if ahead in tabled or named and ahead.x1 > big.x0 - 4 * body:
            tabled.append(big)  # 「自产鞋类 21.3% 11.1%」：数放得大，左边写着名字，是一张小表里的一行
            continue
        beneath: list[_Run] = []
        for run in runs[at + 1:]:
            last = beneath[-1] if beneath else big
            if 0 < run.base - last.base <= (2.0 if beneath else 3.4) * body and _small_beside(run, big, body):
                beneath.append(run)
        if not any(c.c.isalpha() for run in beneath for c in run.chars) or all(
                _ONLY_UNIT.fullmatch(join_chars(run.chars)) for run in beneath):  # 底下是「人民币百万元」：柱状图的标注
            continue
        above: list[_Run] = []
        for run in reversed(runs[:at]):
            last, reach = (above[-1], 2.0 * body) if above else (big, big.chars[0].em + 1.4 * body)
            if 0 < last.base - run.base <= reach and _small_beside(run, big, body) and not any(
                    run in group for group in found) and abs(_em(run.chars) - _em(beneath[0].chars)) <= 0.08 * body:
                above.append(run)
        head = above[-1] if above else big
        title = next((r for r in reversed(runs[:at]) if 0 < head.base - r.base <= 2.4 * body and r.chars[0].bold
                      and 1.2 * body <= _em(r.chars) <= 1.7 * body and abs(r.x0 - big.x0) <= 1.5 * body and r.size <= 14
                      and not any(c.c.isdigit() for c in r.chars)), None)
        group = [*filter(None, [title]), *reversed(above), big, *beneath]
        x0, x1 = min(r.x0 for r in group), max(r.x1 for r in group)
        level = [r for r in runs if r.prose and r not in group
                 and big.base - big.chars[0].em <= r.base <= group[-1].base + body]
        if level and all(r.x0 >= x1 + 0.8 * body or r.x1 <= x0 - 0.8 * body for r in level):
            found.append(group)
    gone = {id(c) for group in found for run in group for c in run.chars}
    return [c for c in chars if id(c) not in gone], [[c for run in group for c in run.chars] for group in found]


def _small_beside(run: _Run, big: _Run, body: float) -> bool:
    """大号数上面、底下的小字：和它左边对齐的短短一行。"""
    return run.size <= 30 and _em(run.chars) <= 1.35 * body and abs(run.x0 - big.x0) <= 1.5 * body


def _halves(page: Page, chars: list) -> list[list]:
    """一条竖线从上到下把版面隔成两半（年报开头的「财务表现」）：左边一块，右边一块。压着字、有横线穿过去的，是表格里的线。"""
    for x, top, bottom in page.vlines:
        if bottom - top < 0.4 * page.height or any(
                a < x - 3 and b > x + 3 and top < y < bottom for y, a, b in page.hlines + page.rules):
            continue
        beside = [c for c in chars if top <= c.base <= bottom]
        halves = [[c for c in beside if c.x1 <= x + 1], [c for c in beside if c.x0 >= x - 1]]
        if sum(map(len, halves)) == len(beside) and min(sum(c.c != " " for c in half) for half in halves) >= 20:
            above, below = [c for c in chars if c.base < top], [c for c in chars if c.base > bottom]
            return [part for part in (above, *halves, below) if any(c.c != " " for c in part)]
    return [chars]


def _apart(page: Page, chars: list, glossary: bool = False) -> list[list]:
    """「投资者讯息」那种页：左边一列资料，右边几张小表，没有成句的话。页名底下一条空白从上通到下，两边的行线又对不上，
    就是两块；每一块里再照样找。glossary 只认词汇表：几栏窄窄的，粗体的词底下跟着解释。"""
    runs = _runs(chars)
    if len(runs) < 20:
        return [chars]
    largest = max(_em(r.chars) for r in runs)
    named = [r.base for r in runs if _em(r.chars) >= 0.9 * largest and r.base < 0.3 * page.height]
    head = max(named) if 0 < len(named) <= 3 else 0  # 整页一样大的，没有页名
    sides = _abreast(page, [c for c in chars if c.base > head + 1], glossary)
    parts = [[c for c in chars if c.base <= head + 1], *sides] if len(sides) > 1 else [chars]
    return [part for part in parts if any(c.c != " " for c in part)]


def _explained(runs: list[_Run]) -> int:
    """粗体的词、底下一行起不加粗的解释：这样的有几处。"""
    if sum(map(_amount, runs)) > 0.1 * len(runs):
        return 0  # 附注里标题、列名是粗体，底下是一行行的数
    down = sorted(runs, key=lambda r: r.base)
    return sum(a.chars[0].bold and not b.chars[0].bold and all(any(c.c.isalpha() for c in run.chars) for run in (a, b))
               for a, b in pairwise(down))


def _abreast(page: Page, chars: list, glossary: bool) -> list[list]:
    """并排的几块字，从左到右。找不到隔开它们的那条空白，就是一块。"""
    runs = sorted(_runs(chars), key=lambda r: r.x0)
    reach, best = -math.inf, (12.0, 0.0)
    for run in runs:
        if reach > 0:
            best = max(best, (run.x0 - reach, (run.x0 + reach) / 2))
        reach = max(reach, run.x1)
    middle = best[1]
    lefts, rights = [r for r in runs if r.x1 <= middle], [r for r in runs if r.x0 >= middle]
    if min(len(lefts), len(rights)) < 8 or any(
            max(r.base for r in side) - min(r.base for r in side) < (0.2 if glossary else 0.35) * page.height
            or sum(not _amount(r) and not _column_name(r) for r in side) < 8 for side in (lefts, rights)):
        return [chars]  # 右边只有数的，是左边那些名字的数
    if glossary:  # 几栏的行线对着同一套格子，不看它们
        terms = sorted(map(_explained, (lefts, rights)))
        if terms[0] < 2 or sum(terms) < 8:
            return [chars]
    else:
        starts = [min(row, key=lambda r: r.x0)
                  for _, row in groupby(sorted(rights, key=lambda r: r.base), lambda r: r.row)]
        if max(_level(lefts, rights), _level(rights, lefts)) > 0.5 or _in_step(lefts, rights) > 0.4 or sum(
                not _amount(r) for r in starts) < 0.5 * len(starts):
            return [chars]  # 名字和数的行线差了两三点，行行差得一样多，或者右边一行行都是数打头：一张表
    return [part for side in ([c for c in chars if c.mid < middle], [c for c in chars if c.mid >= middle])
            for part in _abreast(page, side, glossary)]


def _in_zones(page: Page, chars: list, tables: list[Table], magazine: bool) -> list[Line]:
    """分好块、归成行。框线表归到离它最近的那一块。"""
    lines: list[Line] = []
    boxes: list[tuple] = []
    chars, aside = _pulled_out(chars)
    parts = _unframed(page, chars)
    if magazine:
        columns = _apart(page, parts[0], glossary=True) if len(parts) == 1 and not tables else []
        parts = columns if len(columns) > 1 else [
            zone for part in parts for half in _halves(page, part)
            for zone in zones(half, tables, _long_rules(page), page.curves, page.drawn)]
        if len(parts) == 1 and not tables:
            parts = _apart(page, parts[0])
    for found in aside:  # 记下它挨着哪一块正文，排段落时放回那一段前面
        top, bottom = min(c.base for c in found), max(c.base for c in found)
        level = [sum(top <= c.base <= bottom for c in part) for part in parts[:len(parts) - len(page.aside)]]
        page.aside[len(parts)] = level.index(max(level))
        parts.append(found)
    for index, zone in enumerate(parts):
        found = to_lines(zone, page.number)
        for line in found:
            line.zone = index
        lines += found
        boxes.append((min(c.x0 for c in zone), max(c.x1 for c in zone),
                      min(c.y0 for c in zone), max(c.y1 for c in zone)))
    for table in tables:
        def far(index: int, table=table) -> float:
            x0, x1, y0, y1 = boxes[index]
            return max(y0 - table.y1, table.y0 - y1, 0) + max(x0 - table.x1, table.x0 - x1, 0)
        table.zone = min(range(len(boxes) - len(page.aside)), key=far, default=0)
    return lines


# ---------------------------------------------------------------- 画册页

# 年报开头几页是设计过的：照片上印着大字，一块底色上写着一个名字、一个放大的数、一行小字，几块并排。按行从左读到右，
# 并排的几块搅成一行，图片上的两三个字看着像章名。这里把每一块里的字单独拿出来，挨着的归成一格，一格一段。


def _pieces_beside(runs: list[_Run], body: float) -> list[list[_Run]]:
    """挨着的几截归成一格：左右紧挨着的；上下对着、隔不到一行半的（大小一样的是一句话折的行，可以再松一点）。

    上面那截字小、下面是放大的数的（「占集团整体收入」「35.7%」），是名字和它的数，也可以再松一点。
    """
    def starred(run: _Run) -> _Run | None:
        """「* 截至……」「● 提供……」：左边隔着一点空的星号、圆点。"""
        return next((s for s in runs if abs(s.base - run.base) <= 0.5 * _em(run.chars)
                     and 0 <= run.x0 - s.x1 <= 3 * _em(run.chars)
                     and (_STAR.fullmatch(mark := join_chars(s.chars)) or _DOT.fullmatch(mark))), None)

    def above(run: _Run) -> _Run | None:
        if starred(run) or _DOT.match(join_chars(run.chars)):
            return None
        over = [r for r in runs if run.base - r.base > 0.5 * max(_em(r.chars), _em(run.chars))
                and min(r.x1, run.x1) > max(r.x0, run.x0)]
        if not over:
            return None
        nearest = max(r.base for r in over)
        near = max((r for r in over if nearest - r.base <= 2), key=lambda r: min(r.x1, run.x1) - max(r.x0, run.x0))
        ea, eb = _em(near.chars), _em(run.chars)
        if near.size <= 3 and ea >= 1.8 * eb and abs(near.x0 + near.x1 - run.x0 - run.x1) <= eb:
            return near if run.base - near.base <= 3.5 * eb else None  # 圆圈里的「A」，底下「气候变化」
        most = 1.75 if abs(ea - eb) <= 0.12 * max(ea, eb) else 1.6 if ea < eb and ea <= 1.15 * body else 1.45
        return near if run.base - near.base <= most * max(ea, eb) else None

    def left(run: _Run) -> _Run | None:
        if star := starred(run):
            return star
        em = _em(run.chars)
        return next((r for r in runs if r.row != run.row and abs(r.base - run.base) <= 0.5 * max(em, _em(r.chars))
                     and -2 <= run.x0 - r.x1 <= max(min(em, _em(r.chars)), 4)), None)

    group = {id(run): [run] for run in runs}
    for run in runs:
        for other in (above(run), left(run)):
            if other is not None and group[id(other)] is not group[id(run)]:
                group[id(other)] += group[id(run)]
                for one in group[id(run)]:
                    group[id(one)] = group[id(other)]
    return list({id(g): g for g in group.values()}.values())


def _said(piece: list[_Run]) -> str:
    """一格里的字：先上后下，先左后右。一样大、行距紧的是一句话折的行，接上；长长一行没说完的，行距松一点也接。别的中间空一格。"""
    rows: list[list[_Run]] = []
    for run in sorted(piece, key=lambda r: r.base):
        if rows and run.base - rows[-1][0].base <= 0.5 * max(_em(run.chars), _em(rows[-1][0].chars)):
            rows[-1].append(run)
        else:
            rows.append([run])
    text, above = "", None
    for row in rows:
        row.sort(key=lambda r: r.x0)
        line = join_chars(row[0].chars)
        for run in row[1:]:
            more = join_chars(run.chars)
            line += more if _STAR.fullmatch(more) else " " + more
        em, base = _em(row[0].chars), row[0].base
        if above is None or line[0] in "（(" or abs(em - above[0]) <= 0.12 * max(em, above[0]) and (
                base - above[1] <= (2.2 if above[2] >= 14 and text[-1] not in "。！？；" else 1.45) * em
                or _open_bracket(text)):
            text = join_text(text, line)
        else:
            text += " " + line
        above = em, base, len(line)
    return text


_STAR = re.compile(r"[*＊#^†]")
_DOT = re.compile(r"[•●■◆▪➢►‧·]")


def _ticked(run: _Run) -> bool:
    return join_chars(run.chars) in ("√", "✓", "✔")


def _open_bracket(text: str) -> bool:
    return bool(re.search(r"[（(][^）)]*$", text))


def _bounds(piece: list[_Run]) -> tuple[float, float, float, float]:
    return (min(r.x0 for r in piece), max(r.x1 for r in piece),
            min(r.base - 0.9 * _em(r.chars) for r in piece), max(r.base for r in piece))


def _name_on_top(piece: list[_Run]) -> tuple[list[_Run], list[_Run]] | None:
    """「科技金融」底下紧挨着小一号的「科技贷款余额」：上面那几个字是这一块的名字。返回 (名字, 剩下的)。"""
    runs = sorted(piece, key=lambda r: r.base)
    top = _em(runs[0].chars)
    head = [r for r in runs if r.base <= runs[0].base + 0.5 * top]
    rest = [r for r in runs if r.base > runs[0].base + 0.5 * top]
    if rest and sum(r.size for r in head) <= 10 and top >= 1.12 * _em(rest[0].chars) and not any(
            c.c.isdigit() for r in head for c in r.chars):
        return head, rest
    return None


def _same_height(row: list[list[_Run]]) -> list[list[_Run]]:
    """一排格子里上下一样高、行数一样多的那几格。"""
    first = Counter(tuple(round(v / 2) for v in _bounds(piece)[2:]) + (len(piece),) for piece in row)
    most, _ = first.most_common(1)[0]
    return [piece for piece in row if tuple(round(v / 2) for v in _bounds(piece)[2:]) + (len(piece),) == most]


def _in_their_rows(pieces: list[list[_Run]]) -> list[list[_Run]]:
    """「自2024年起」「穆迪评级」「展望：稳定」三行，中间一行右边隔着一段写着「A3」：放回它那一行里。"""
    out = list(pieces)
    for piece in pieces:
        if len(piece) != 1:
            continue
        level = [p for p in out if p is not piece and any(abs(r.base - piece[0].base) <= 2 for r in p)]
        if len(level) == 1 and len({r.row for r in level[0]}) >= 3 and max(
                r.x1 for r in level[0] if abs(r.base - piece[0].base) <= 2) < piece[0].x0:
            level[0].append(piece[0])
            out = [p for p in out if p is not piece]
    return out


def _card(number: int, runs: list[_Run], body: float) -> list[Block]:
    """一块底色里的字：头一格不带数的是这一块的名字；行列对得齐的排成表，别的一格一段。"""
    pieces = sorted(_pieces_beside(runs, body), key=lambda p: (_bounds(p)[2], _bounds(p)[0]))
    rows: list[list[list[_Run]]] = []
    for piece in pieces:
        _, _, top, bottom = _bounds(piece)
        above = _bounds(rows[-1][0]) if rows else None
        if above and min(bottom, above[3]) - max(top, above[2]) >= 0.5 * min(bottom - top, above[3] - above[2]):
            rows[-1].append(piece)
        else:
            rows.append([piece])
    for row in rows:
        row.sort(key=lambda p: _bounds(p)[0])
    base = max(r.base for r in runs)
    out: list[Block] = []
    title = ""
    if len(rows[0]) == 1 and (split := _name_on_top(rows[0][0])):
        rows[:1] = [[part] for part in split]
    if len(rows) > 1 and len(rows[0]) == 1 and not any(
            c.c.isdigit() and c.em > 1.5 * body for r in rows[0][0] for c in r.chars):
        title = _said(rows.pop(0)[0])
    elif len(named := [piece for row in rows for piece in row if _name_on_top(piece)]) == 1:
        # 名字印在当中一格的头上：旁边另有「约500家单品牌店」，印得比它高（安踏的「全球化」）
        head, rest = _name_on_top(named[0])
        title = _said(head)
        rows = [[rest], *(left for row in rows if (left := [p for p in row if p is not named[0]]))]
    if title:
        out.append(Block("h", number, title, 5, last_page=number, base=base, look=Look(0, False, False, 0, False)))
    wide = max(map(len, rows))
    full = [row for row in rows if len(row) == wide]
    if wide >= 3 and len(rows) >= 3 and len(rows[0]) == wide - 1 and len(full) == len(rows) - 1 and all(
            abs(_bounds(a)[0] - _bounds(b)[0]) <= 1.2 * _em(a[0].chars)
            for row in full[1:] for a, b in zip(row, full[0], strict=True)):
        cells = [["", *map(_said, rows[0])], *(list(map(_said, row)) for row in full)]
        table = Table(cells, min(r.base for r in runs), base, number, 1, last_page=number)
        return [*out, Block("t", number, table=table, last_page=number, base=base)]
    level = [group for row in rows if len(group := _same_height(row)) >= 3]
    abreast = level[0] if len(level) == 1 else []  # 并排的几格「A 气候变化」「B 水安全」「B 森林」挨着读
    pieces = _in_their_rows([p for row in rows for p in row])
    columns: list[list[list[_Run]]] = []
    for piece in sorted((p for p in pieces if not any(p is one for one in abreast[1:])), key=lambda p: _bounds(p)[0]):
        if columns and _bounds(piece)[0] < max(_bounds(p)[1] for p in columns[-1]):
            columns[-1].append(piece)
        else:
            columns.append([piece])
    texts: list[str] = []
    ordered = [piece for column in columns for piece in sorted(column, key=lambda p: _bounds(p)[2])]
    if abreast:
        at = next(k for k, piece in enumerate(ordered) if piece is abreast[0])
        ordered[at + 1:at + 1] = abreast[1:]
    for text in map(_said, ordered):
        if texts and re.fullmatch(r"[↑↓▲▼+-] ?[\d,.]+ ?[%％]", text) and re.match(r"[\d,.]+[^%％]*$", texts[-1]):
            texts[-1] += f" {text}"  # 「1,555亿元」「↑5.9%」
        else:
            texts.append(text)
    return out + [Block("p", number, text, last_page=number, base=base) for text in texts]


_ONE_YEAR = re.compile(r"(?:19|20)\d\d年?")


def _rows_of_boxes(page: Page, plates: list, chars: list, body: float) -> list:
    """上下好几块一样宽的底色，每一块旁边同一截高度里还写着字（「2004 | H股上市 | 在香港……」「历史悠久 | 前身是……」）：
    一行归到一起，从左到右，名字在前、话在后。一块一块拎出来，名字和它的话就拆散了。返回剩下的字。

    旁边的底色和这几块上下对不齐的（两栏各排各的），几块中间还隔着别的行的、一行里写着几个数的（表），
    并排几块、每块里自己就有名字有话的，不算。
    """
    def within(box, chars: list) -> list:
        return [c for c in chars if box[2] <= (c.y0 + c.y1) / 2 <= box[3]]

    def told(runs: list[_Run]) -> list[str]:
        if sum(run.prose and run.size >= 12 for run in runs) > 1:  # 折了行的话，和正文一样分段
            lines = to_lines([c for run in runs for c in run.chars], page.number)
            left, right = min(line.x0 for line in lines), max(line.x1 for line in lines)
            return [block.text for block in paragraphs(lines, left, right_edges(lines, left, right), body)]
        return [_said(piece) for piece in sorted(_pieces_beside(runs, body), key=lambda p: _bounds(p)[2])]

    stacks: dict[tuple, list] = defaultdict(list)
    low = [box for box in set(page.fills) - set(page.unseen) if box[1] - box[0] >= 60 and 10 <= box[3] - box[2] < 25]
    for plate in [*plates, *low]:  # 话只有一行的，那一块矮一些
        key = next((k for k in stacks if abs(k[0] - plate[0]) <= 2 and abs(k[1] - plate[1]) <= 2), plate[:2])
        stacks[key].append(plate)
    for (x0, x1), stack in stacks.items():
        tall = sum(b[3] - b[2] >= 25 for b in stack)
        stack.sort(key=lambda b: b[2])
        if tall < 3 or any(b[2] < a[3] - 2 for a, b in pairwise(stack)):
            continue
        top, bottom = stack[0][2], stack[-1][3]
        rows = [within(plate, chars) for plate in stack]
        beside = [[c for c in row if not x0 <= c.mid <= x1 and c.c != " "] for row in rows]
        astray = any(  # 旁边一块底色，和这几块里的哪一块上下都套不上
            box[1] - box[0] >= 20 and box[3] - box[2] >= 12 and not (box[2] <= top + 2 and box[3] >= bottom - 2)
            and any(min(box[3], p[3]) - max(box[2], p[2]) > 2 for p in stack)
            and not any(p[2] - 2 <= box[2] and box[3] <= p[3] + 2 for p in stack)
            and any(c.c != " " and box[0] <= c.mid <= box[1] for c in within(box, chars)) for box in set(page.fills))
        between = _runs([c for c in chars if top < (c.y0 + c.y1) / 2 < bottom
                         and not any(plate[2] <= (c.y0 + c.y1) / 2 <= plate[3] for plate in stack)])
        runs = [_runs(row) for row in rows]
        sums = [sum(_amount(r) and not _ONE_YEAR.fullmatch(join_chars(r.chars)) for r in row) for row in runs]

        # 自己就写着两行以上的几块
        full = [b for b in plates if len({r.row for r in _runs(within(b, chars)) if b[0] <= r.x0 and r.x1 <= b[1]}) > 1]
        paired = sum(plate in full and any(
            abs(b[2] - plate[2]) <= 2 and abs(b[3] - plate[3]) <= 2 and (b[0] >= x1 or b[1] <= x0) for b in full)
            for plate in stack)
        if (astray or not all(beside) or any(len(row) == len(out) for row, out in zip(rows, beside, strict=True))
                or len({run.row for run in between}) > len(stack) / 3 or 2 * paired >= len(stack)
                or 2 * sum(n > 1 for n in sums) >= len(stack)
                or 2 * sum(any(run.prose and run.size >= 12 for run in row) for row in runs) < len(stack)):
            continue
        for plate, row in zip(stack, runs, strict=True):
            columns: list[list[_Run]] = []
            for run in sorted(row, key=lambda r: r.x0):
                if columns and run.x0 < max(r.x1 for r in columns[-1]):
                    columns[-1].append(run)
                else:
                    columns.append([run])
            names = [column for column in takewhile(lambda c: not any(r.prose for r in c), columns)][:len(columns) - 1]
            name = "  ".join(text for column in names for text in told(column))
            texts = [text for column in columns[len(names):] for text in told(column)]
            boxed = all(any(box[0] <= r.x0 + 2 and r.x1 - 2 <= box[1] and box[3] - box[2] <= plate[3] - plate[2] + 2
                            for box in plates if box[2] <= r.base <= box[3]) for column in names for r in column)
            if (name and len(name) <= 24 and len(stack) <= 8 and sum(map(len, texts)) >= 60
                    and boxed and len(columns) == len(names) + 1):
                blocks = [Block("h", page.number, name, 5, last_page=page.number, base=plate[3],
                                look=Look(0, False, False, 0, False))]
            else:
                blocks, texts = [], ["  ".join(filter(None, [name, *texts]))]
            blocks += [Block("p", page.number, text, last_page=page.number, base=plate[3]) for text in texts]
            page.cards.append((min(r.x0 for r in row), max(r.x1 for r in row), *plate[2:], blocks))
        gone = {id(c) for row in rows for c in row}
        chars = [c for c in chars if id(c) not in gone]
    return chars


def _grid_cell(plate: tuple, runs: list[_Run], boxes: list[tuple], around: list[_Run], width: float,
               body: float) -> bool:
    """表里垫了底色的一格。boxes 是这一页上别的写着字的底色，around 是这一页上所有的字。

    挨着的格子比它矮：表头里占两行的那一格（「项目」）。左右、上下都紧挨着别的格子，字又不比正文大：列名。
    窄窄一栏，上下还有好几格，多半格子旁边同一行上写着字：行名。
    """
    x0, x1, top, bottom = plate

    def over(a: tuple, b: tuple) -> float:
        return (min(a[1], b[1]) - max(a[0], b[0])) / min(a[1] - a[0], b[1] - b[0])

    beside = [b for b in boxes if min(abs(b[0] - x1), abs(b[1] - x0)) <= 2 and over(b[2:], plate[2:]) > 0.5]
    above = [b for b in boxes if min(abs(b[2] - bottom), abs(b[3] - top)) <= 2 and over(b[:2], plate[:2]) > 0.5]
    column = [plate, *(b for b in boxes if abs(b[0] - x0) <= 2 and abs(b[1] - x1) <= 2)]
    named = sum(any(abs(r.base - o.base) <= 1 for r in around if x0 <= r.x0 and r.x1 <= x1 and b[2] <= r.base <= b[3]
                    for o in around if o.x0 > x1 or o.x1 < x0) for b in column)
    return (any(top - 2 <= b[2] and b[3] <= bottom + 2 and b[3] - b[2] < 0.75 * (bottom - top) for b in beside)
            or beside and above and bottom - top < 100 and all(_em(r.chars) <= 1.15 * body for r in runs)
            or bottom - top < 60 and x1 - x0 < 0.3 * width and len(column) > 3 and 2 * named >= len(column))


def _cards(page: Page, chars: list, body: float) -> list:
    """垫了底色、只写着几个短词和数的方块，拿出来排好记进 page.cards，返回剩下的字。

    底色里是正文、表格的不算；表头、表里一列的底色也不算：它外面同一行上还有字。
    """
    plates = [box for box in sorted(set(page.fills) - set(page.unseen), key=lambda b: (b[0] - b[1]) * (b[3] - b[2]))
              if box[1] - box[0] >= 60 and box[3] - box[2] >= 25
              and (box[1] - box[0]) * (box[3] - box[2]) <= 0.55 * page.width * page.height]

    def inside(plate, chars: list) -> list:
        return [c for c in chars if plate[0] <= c.mid <= plate[1] and plate[2] <= (c.y0 + c.y1) / 2 <= plate[3]]

    chars = _rows_of_boxes(page, plates, chars, body)
    shaded = [box for box in set(page.fills) if box[1] - box[0] >= 20 and box[3] - box[2] >= 10]
    ticks = [r for r in _runs(chars) if _ticked(r)]
    outside = {id(c) for c in chars} - {id(c) for plate in plates for c in inside(plate, chars)}
    bare = _runs([c for c in chars if id(c) in outside])
    for plate in plates:
        found = inside(plate, chars)
        runs = _runs(found)
        rows = Counter(r.row for r in runs)
        strip = [p for p in plates if abs(p[2] - plate[2]) <= 2 and abs(p[3] - plate[3]) <= 2]  # 表头一列一块底色的
        x0, x1 = min(p[0] for p in strip), max(p[1] for p in strip)
        cells = [p for p in plates if abs(p[0] - plate[0]) <= 2 and abs(p[1] - plate[1]) <= 2 and p[3] - p[2] < 60]
        beneath = _runs([c for c in chars if plate[3] < (c.y0 + c.y1) / 2 <= plate[3] + 6 * body and x0 <= c.mid <= x1])
        under = Counter(r.row for r in beneath if r.base <= plate[3] + 2.5 * body)  # 紧底下一行有几格
        if (not any(c.c.isalpha() for c in found) or len(runs) > 40 or _named(runs) >= 3 or _level(runs, bare) > 0.5
                or sum(r.prose and r.size >= 18 for r in runs) >= 3
                # 矮的：一行上有两截字；左右并排、上下又有好几块一样宽的，是一张表里一格一格的底色
                or plate[3] - plate[2] < 60 and (max(rows.values()) > 1 or len(strip) > 1 and len(cells) >= 3)
                # 隔行垫底色的表：上下好几块一样宽，旁边同一行上写着这一行的名字（「某某公司 | 指 | 一家……」）
                or len(cells) >= 3 and _level(runs, bare) >= 0.3
                or _grid_cell(plate, runs, [b for b in shaded if b != plate and any(
                    c.c != " " for c in inside(b, chars))], _runs(chars), page.width, body)
                # 旁边同一行上写着几个数，或者旁边一格里只有数：表里垫了底色的行名
                or sum(_amount(r) and plate[2] <= r.base <= plate[3] for r in bare) >= 2
                or any(all(map(_amount, other)) for p in strip if p is not plate and (other := _runs(inside(p, chars))))
                # 底下就是几列数、几个「二零二六年」「人民币百万元」：这是表头
                or sum(_amount(r) or _column_name(r) or _ticked(r) for r in beneath) >= 2
                # 并排几块，紧底下一行的格数比块数多：各管几列的组名（「总计」底下「账面值 | 拨备」）
                or len(strip) > 1 and max(under.values(), default=0) >= len(strip) + 2
                # 「人民币」「约11.1亿元」都印得很大的，是一句话折成两行，不是列名
                or any(_column_name(r) and _em(r.chars) < 1.5 * body for r in runs) or _level(ticks, runs) > 0
                # 并排的几格里有一格写着成句的话：这是一张写话的表
                or len(strip) > 1 and any(r.prose and r.size >= 18 for p in strip for r in _runs(inside(p, chars)))):
            continue
        page.cards.append((*plate, _card(page.number, runs, body)))
        gone = {id(c) for c in found}
        chars = [c for c in chars if id(c) not in gone]
    return chars


_COUNTED = re.compile(r"\d{1,2}[^\W\d年月日A-Za-z]{2,8}")
_A_PERSON = re.compile(r"[\u4e00-\u9fff]{2,4}(?:先生|女士)?")
_OFFICE = re.compile(r"董事|主席|[总總][裁经經]|[执執]行官|[秘祕][书書]|[负負][责責]人|代表|[顾顧][问問]")


def _tops_columns(row: list[_Run], band: list[_Run]) -> bool:
    """头一行是底下各栏的名字：带着个数，印得和底下的不一样，或者一行人名、一行职务。
    都没有的照样一行一行读：「A股 | 上海证券交易所」是一条一条的，归成一栏就对不上谁是谁了。"""
    if all(_COUNTED.fullmatch(join_chars(r.chars)) for r in row):
        return True

    def print_of(run: _Run) -> tuple:
        first = next((c for c in run.chars if c.c != " "), run.chars[0])
        return first.bold, first.ink

    under = [r for r in band if not any(r is one for one in row)]
    if all(print_of(a) != print_of(b) or abs(_em(a.chars) - _em(b.chars)) > 0.12 * _em(b.chars)
           for a in row for b in under):
        return True
    lines = [[join_chars(r.chars) for r in line] for _, line in groupby(band, key=lambda r: r.row)]
    names = [all(map(_A_PERSON.fullmatch, line)) and not any(map(_OFFICE.search, line)) for line in lines[:2]]
    return any(names) and any(all(map(_OFFICE.search, line)) for line in lines[:2])


def _word_columns(page: Page, chars: list) -> list:
    """没有底色，两三截字并排、上下几行都这样排的（「愿景 | 使命」）：一栏归成一格。

    一页上只有一两处的才算。别的是表和两栏排的名单：上下接着还有对着这几栏的行，一行一条线，写着「电话：」「(b)」，挨着几个数。
    """
    runs = _runs(chars)
    rows = [list(row) for _, row in groupby(runs, key=lambda r: r.row)]

    def words(row: list[_Run]) -> bool:
        return not any(r.prose and r.size >= 18 or any(c.c.isdigit() or c.c in "，。；：:" for c in r.chars)
                       for r in row)

    def listed(row: list[_Run], band: list[_Run]) -> bool:
        first, last = band[0], band[-1]
        near = [r for r in runs if last.base < r.base <= last.base + 3.5 * _em(last.chars)
                or first.base - 3 * _em(first.chars) <= r.base < first.base]
        starts = {round(r.x0) for r in band}
        rows = Counter(r.row for r in near if min(abs(r.x0 - x) for x in starts) <= 3)
        ruled = {round(y) for y, a, b in {*page.hlines, *page.rules}
                 if first.base < y < last.base and a <= max(starts) and b >= min(starts) + 1}
        wider = Counter(r.row for r in near if r.base > last.base)  # 底下一行格数更多：折了行的列名，底下还有几列
        across = any(first.base - 2 * _em(first.chars) < y < last.base and a <= min(starts) + 3 and b >= max(starts)
                     for y, a, b in {*page.hlines, *page.rules})  # 表头上下那条线，横过几栏
        sums = Counter(r.row for r in runs if last.base < r.base <= last.base + 14 * _em(last.chars) and _amount(r))
        counted = all(_COUNTED.fullmatch(join_chars(r.chars)) for r in row)
        return (across and not counted or sum(n > 1 for n in sums.values()) > 1  # 中英文写了四五行的列名，再底下才是数
                or sum(_amount(r) or _column_name(r) for r in near) >= 2 or max(rows.values(), default=0) >= 2
                or max(wider.values(), default=0) > max(3, max(Counter(r.row for r in band).values()))
                or len(ruled) >= 2 or any(_ITEM.match(join_chars(r.chars)) for r in band))

    found: list[tuple[list[_Run], list[_Run]]] = []
    at = 0
    while at < len(rows):
        row, end = rows[at], at + 1
        starts = [join_chars(r.chars) for r in row]
        numbered = len(row) > 1 and all(  # 「1HFY | 2HFY」是列名，不算
            re.match(rf"{k}(?![\dA-Za-z,.%％]|\s*$)", text) for k, text in enumerate(starts, 1))
        band = list(row)
        lines = 1
        # 栏名里带个数的（「3大方向 | 6大领域 | 5个保障」）也算
        while len(row) > 1 and end < len(rows) and (words(row) or all(map(_COUNTED.fullmatch, starts))):
            inside = [r for r in rows[end] if r.x1 > row[0].x0 - 2]  # 左边另有一栏正文的，那一栏的行不管
            if rows[end][0].base - band[-1].base > 2.2 * _em(band[-1].chars) or inside and not (
                    words(inside) and all(
                        any(abs(r.x0 - one.x0) <= 0.6 * _em(r.chars) for one in row) for r in inside)):
                break
            band += inside
            lines += len(inside) > 1
            end += 1
        if numbered or lines >= 2:
            found.append((row, band))
        at = end if lines >= 2 else at + 1
    single = [(row, band) for row, band in found if len(row) == len(band)]  # 「1…2…3…」那一行
    several = [(row, band) for row, band in found
               if len(row) != len(band) and _tops_columns(row, band) and not listed(row, band)]
    gone: set[int] = set()
    for row, band in single + several * (len(several) <= 2):
        for first in row:
            column = [r for r in band if min(row, key=lambda f, r=r: abs(f.x0 - r.x0)) is first]
            x0, x1, top, bottom = _bounds(column)
            name, rest = join_chars(first.chars), [r for r in column if r is not first]
            text = _said(column)
            if rest and _A_PERSON.fullmatch(name) and _OFFICE.search(office := _said(rest)):
                text = f"{name} {office}"  # 人名和职务印得一样大，也隔开
            page.cards.append((x0, x1, top, bottom, [
                Block("p", page.number, text, last_page=page.number, base=bottom)]))
        gone |= {id(c) for r in band for c in r.chars}
    return [c for c in chars if id(c) not in gone]


_CREED = re.compile(r"使命|[愿願]景|宗旨|理念|核心|[价價]值[观觀]")


def _without_backdrop(page: Page, chars: list, body: float) -> list:
    """垫在底下当花纹的大字：一页上散着两三处，或者上面压着别的字。独占页首的大字是这一节的名字，留着；
    放大的数（「3,082亿元」）是正文。"""
    big = [r for r in _runs(chars) if _em(r.chars) >= 3.3 * body and r.size <= 14
           and not any(c.c in "，。" or c.c.isdigit() for c in r.chars)]
    # 「使命」128 号，底下那句话 38 号：花纹是最大的那几个字，那句话留着
    big = [r for r in big if _em(r.chars) >= 0.4 * max(_em(b.chars) for b in big)]
    rest = [c for c in chars if c.c != " " and c.em < 3.3 * body]

    def pressed(run: _Run) -> bool:
        x0, x1, top, bottom = _bounds([run])
        return any(x0 < c.mid < x1 and top < c.base - 0.4 * c.em < bottom + 0.1 * _em(run.chars) for c in rest)

    places = [r for r in big if not any(  # 折成两行的「管理层 / 讨论与分析」是一处
        0 < r.base - up.base <= 1.7 * _em(r.chars) and abs(r.x0 - up.x0) <= 0.3 * _em(r.chars)
        and abs(_em(r.chars) - _em(up.chars)) <= 0.1 * _em(r.chars) for up in big)]
    if len(places) < 2 and not any(map(pressed, big)):
        return chars
    for run in big:
        word = join_chars(run.chars)
        if _CREED.fullmatch(word):
            page.labels.append((word, run.base, _em(run.chars)))
        else:
            page.drawn.append(word)
    gone = {id(c) for r in big for c in r.chars}
    return [c for c in chars if id(c) not in gone]


# ---------------------------------------------------------------- 整份

_PAGE_NO = re.compile(
    r"^(?!(?:19|20)\d\d$)(?:[-–—－ ]*\d{1,4}[-–—－ ]*|\d{1,4}\s*[/／]\s*\d{1,4}"  # 单独一行的「2025」是表上面写的年份
    r"|第\s*\d+\s*[页頁](?:\s*[,，/]?\s*共\s*\d+\s*[页頁])?|[ivxlc]{1,6})$", re.I)
_TABLE_HEAD = re.compile(
    r"截至|止[年三六九]|\d{4}年|[零〇一二三四五六七八九]{4}年|人民[币幣]|未[经經][审審]|附[注註]|[於于].*日"
    r"|^(?:(?:\d{4}|[百千][万萬]?元)(?:  |$)){2,}")  # 「2025  2024」「百万元  百万元」


# 只有页码的一行，或者章节名和页码隔开排的一行（「简明综合财务报表附注  61」）。行里两截之间是两个空格。
_FOLIO = re.compile(r"[-–—－ ]*(\d{1,4})[-–—－ ]*|(\d{1,4})  \D{2,40}|\D{2,40}  (\d{1,4})")
_RUNNING_HEAD = re.compile(r"有限公司|[报報]告$|年[报報]$|公告$")
_SAID_AGAIN = re.compile(r"(\D{3,12}?)\1{1,5}")  # 「业务爱奇艺有限公司业务爱奇艺有限公司」
_PERIODS_IN_ROW = re.compile(rf"(?:截至[\d{_CN}年月日]{{4,14}}止[{_CN}\d]{{1,3}}[个個]月\s*+){{2,6}}")


def garbled(chars: list) -> bool:
    """字库没带对照表的页，取出来的是错字：不属于中日韩常用区、拉丁、标点的字占一成以上。"""
    solid = [c.c for c in chars if c.c != " "]
    if len(solid) < 20:
        return False
    return sum(not _ordinary(c) for c in solid) > 0.1 * len(solid)


def _ordinary(c: str) -> bool:
    return (" " <= c < "\u0250" or "\u0370" <= c <= "\u04ff" or "\u2010" <= c <= "\u22ff" or "\u2300" <= c <= "\u27bf"
            or "\u2e80" <= c <= "\u33ff" or "\u4e00" <= c <= "\u9fff" or "\uf000" <= c <= "\uf0ff"
            or "\uf900" <= c <= "\ufaff" or "\ufe30" <= c <= "\ufe4f" or "\uff00" <= c <= "\uffef")


def _bars(page: Page) -> list[list[tuple[float, float, float, float]]]:
    """一排柱子：一样宽、底边对齐、高矮不一，柱子上没有字，只有数。最高的也不到两行字高的，是表格里一格一格的底色。"""
    groups: list[list] = []
    for box in sorted(page.fills, key=lambda b: (b[3], b[0])):
        if not (6 <= box[1] - box[0] <= 100 and box[3] - box[2] > 2.2):
            continue
        wide = box[1] - box[0]
        group = next((g for g in groups if abs(g[0][3] - box[3]) <= 1 and abs(g[0][1] - g[0][0] - wide) <= 1.5
                      and all(box[0] >= b[1] - 1 or box[1] <= b[0] + 1 for b in g)), None)
        if group is None:
            groups.append([box])
        else:
            group.append(box)
    out = []
    for group in groups:
        bare = [b for b in group if not any(
            c.c.isalpha() and b[0] < c.mid < b[1] and b[2] < (c.y0 + c.y1) / 2 < b[3] for c in page.chars)]
        heights = [b[3] - b[2] for b in bare]
        if len(bare) >= 2 and max(heights) >= 20 and max(heights) - min(heights) > 2:
            out.append(bare)
    return out


def _ticks(runs: list[_Run]) -> bool:
    """坐标轴上的刻度：上下对齐的四个以上的数，一个比一个多出同样多。"""
    figures = [(r, float(text.replace(",", ""))) for r in runs
               if re.fullmatch(r"\d[\d,]*(?:\.\d+)?", text := "".join(c.c for c in r.chars).strip())]
    for edge in ("x0", "x1"):
        columns: dict = defaultdict(list)
        for run, value in figures:
            columns[round(getattr(run, edge) / 3)].append((run.base, value))
        for column in columns.values():
            steps = [b[1] - a[1] for a, b in pairwise(sorted(column))]
            if len(steps) >= 3 and steps[0] and all(abs(step - steps[0]) < 1e-6 for step in steps):
                return True
    return False


def _as_filed(chars: list[Char]) -> list[str]:
    """图上的字照文件里的先后一截一截记下来，对数的时候好认。新图压着旧图的（香港交易所的投资组合图），
    两层的数差两三点叠在一起，按位置排会搅成「336.67.7」。"""
    out: list[str] = []
    last = None
    for char in chars:
        near = last and abs(char.base - last.base) <= 0.5 * last.em and abs(char.x0 - last.x1) <= 0.35 * last.em
        if near:
            out[-1] += char.c
        else:
            out.append(char.c)
        last = char
    return out


def drop_charts(page: Page) -> None:
    """柱状图、折线图连同刻度、图例整块去掉，去掉的是哪几块记在 page.charts。

    Office 画的图底下都垫着一块方的底色，里面有一排柱子，或者有坐标轴的刻度。留着的话，刻度和柱顶上的数
    排成没有项目名的表，旁边的正文也和刻度串在一行里。
    """
    def inside(plate, chars):
        return [c for c in chars if plate[0] <= c.mid <= plate[1] and plate[2] <= (c.y0 + c.y1) / 2 <= plate[3]]

    def area(plate):
        return (plate[1] - plate[0]) * (plate[3] - plate[2])

    plates = []
    for plate in sorted({b for b in page.fills if b[1] - b[0] >= 100 and b[3] - b[2] >= 60}, key=area):
        if area(plate) > 0.5 * page.width * page.height:
            break  # 整页的底色
        runs = _runs(inside(plate, page.chars))
        # 有整句话的是整段的底色，一行行「项目名对着数」的是垫了底色的表（表里名字和数常常差一两点不齐）
        told = any(r.size >= 14 and any(c.c in ("，。,." if r.prose else "，。") for c in r.chars) for r in runs)
        if not told:
            plates.append((plate, runs))
    bars = _bars(page) if plates else []
    found: list[tuple[float, float, float, float]] = []
    for plate, runs in plates:
        if any(_holds(f, plate) for f in found):
            continue
        axis, columns = _ticks(runs), any(all(_holds(plate, b) for b in group) for group in bars)
        # 又有刻度又有一排柱子的，柱子里、旁边写着「南向交易 580」也还是图
        if not (axis and columns or (axis or columns) and _named(runs, 3) < 3):
            continue
        # 画图区外面还有一圈放刻度和图例的，也是一块底色
        found = [f for f in found if not _holds(plate, f)]
        found.append(max((p for p, _ in plates if _holds(p, plate) and area(p) <= 4 * area(plate)), key=area))
    for plate in found:
        dropped = inside(plate, page.chars) + _legend(page, plate)
        gone = {id(c) for c in dropped}
        page.drawn += _as_filed(dropped)
        page.chars = [c for c in page.chars if id(c) not in gone]
        page.hlines, page.rules = ([ln for ln in lines if not _holds(plate, (ln[1], ln[2], ln[0], ln[0]))]
                                   for lines in (page.hlines, page.rules))
        page.vlines = [ln for ln in page.vlines if not _holds(plate, (ln[0], ln[0], ln[1], ln[2]))]
    page.charts = found


def _legend(page: Page, plate: tuple[float, float, float, float]) -> list[Char]:
    """印在图底下、图外面的图例：「■ 2025　■ 2024　◆ 平均每日成交金额」，打头的有一个小方块，一行接一行，没有句子。"""
    x0, x1, _, bottom = plate
    out: list[Char] = []
    below = _runs([c for c in page.chars if x0 <= c.mid <= x1 and bottom < c.base <= bottom + 40])
    for _, row in groupby(below, key=lambda r: r.row):
        runs = list(row)
        em = max(_em(r.chars) for r in runs)
        if runs[0].base - bottom > 2.2 * em or any(r.prose and r.size > 20 or any(c.c in "，。；：" for c in r.chars)
                                                   for r in runs):
            break
        marked = any(0 <= r.x0 - f[1] <= em and f[1] - f[0] <= em and f[3] - f[2] <= em and abs(r.base - f[3]) <= em
                     for r in runs for f in page.fills)
        if not out and not marked and runs[0].size > 2:
            break
        out += [c for r in runs for c in r.chars]
        bottom = runs[0].base
    return out


def _bar_panels(page: Page) -> list[Table]:
    """一排一样高的框，一框一项：上面是名字和变幅（「楼宇支出」「+8%」），里面两根柱子各标着数，框底下是两根柱子的年份
    （港交所的营运支出）。排成一张表，一项一行；这些字从这一页拿走。"""
    frames: dict = defaultdict(list)
    for x, top, bottom in page.vlines:
        if bottom - top >= 60:
            frames[round(top / 4), round(bottom / 4)].append((x, top, bottom))
    found: list[Table] = []
    for lines in frames.values():
        xs, (_, top, bottom) = _uniq(sorted(ln[0] for ln in lines), 3.0), lines[0]
        rows: list[list[str]] = []
        heads: set[tuple[str, ...]] = set()
        units, taken = set(), []
        for x0, x1 in pairwise(xs):
            runs = _runs([c for c in page.chars if x0 <= c.mid <= x1 and top <= c.base <= bottom + 2 * c.size])
            said = [(join_chars(r.chars), r) for r in sorted(runs, key=lambda r: (r.base > bottom, r.x0))]
            years = tuple(text for text, r in said if r.base > bottom and _ONE_YEAR.fullmatch(text))
            change = [text for text, _ in said if re.fullmatch(r"[+\-–−]?[\d.]+ ?[%％]", text)]
            sums = [text for text, r in said if r.base <= bottom and numeric(text) and text not in change]
            names = [text for text, _ in sorted(said, key=lambda one: one[1].base)
                     if any(map(str.isalpha, text)) and text[0] not in "（("]
            if len(years) != 2 or len(change) != 1 or len(sums) != 2 or not names:
                break
            heads.add(years)
            units |= {text for text, _ in said if text[0] in "（("}
            rows.append([reduce(join_text, names), *sums, *change])
            taken += [c for r in runs for c in r.chars]
        else:
            if len(rows) >= 3 and len(heads) == 1 and len(units) <= 1:
                table = [[*units, *heads.pop(), ""] if units else ["", *heads.pop(), ""], *rows]
                found.append(Table(table, top, bottom, page.number, 1, x0=xs[0], x1=xs[-1], last_page=page.number))
                gone = {id(c) for c in taken}
                page.chars = [c for c in page.chars if id(c) not in gone]
    return found


def _drop_maps(page: Page) -> None:
    """画着方格、圆圈的示意图（安踏的品牌定位图）：里面是一个个牌子的图标，留下的几个字读不出意思，连同图边上的字不要。
    写着数的是并排的几张卡片（中国平安「加保率提升 5.9 个百分点」），留着。"""
    groups: dict = defaultdict(list)
    for x, top, bottom in page.vlines:
        if bottom - top >= 100:
            groups[round(top / 4), round(bottom / 4)].append((x, top, bottom))
    for lines in groups.values():
        x0, x1 = min(ln[0] for ln in lines), max(ln[0] for ln in lines)
        top, bottom = lines[0][1], lines[0][2]
        if len(lines) < 6 or sum(x0 <= x <= x1 and top <= y <= bottom for x, y in page.curves) < 40:
            continue
        runs = _runs([c for c in page.chars if x0 <= c.mid <= x1 and top <= c.base <= bottom])
        if any(r.prose for r in runs) or _named(runs) >= 3 or not any(c.c.isalpha() for r in runs for c in r.chars):
            continue
        if any(c.c.isdigit() for r in runs for c in r.chars):
            continue
        around = [r for r in _runs(page.chars) if r.size <= 6 and x0 - 40 <= r.x0 and r.x1 <= x1 + 40
                  and top - 25 <= r.base <= bottom + 40 and not any(r.chars[0] is run.chars[0] for run in runs)]
        gone = {id(c) for r in [*runs, *around] for c in r.chars}
        page.drawn += [join_chars(r.chars) for r in [*runs, *around]]
        page.chars = [c for c in page.chars if id(c) not in gone]
        page.vlines = [ln for ln in page.vlines if ln not in lines]
        page.hlines, page.rules = ([ln for ln in rules if not (
            top - 2 <= ln[0] <= bottom + 2 and ln[1] >= x0 - 2 and ln[2] <= x1 + 2)]
            for rules in (page.hlines, page.rules))


def _fill_unknown(pages: list[Page]) -> None:
    """有的字库漏记一两个字，取出来是「\ufffd」：有赞的「二\ufffd二六年」「未經\ufffd核」。同一份别处、左右几个字一样的地方印着什么，
    就是什么；印着两种字的、别处没有的，照原样留着。"""
    texts = [[c for c in page.chars if c.c != " "] for page in pages]
    lost = [(chars, at) for chars in texts for at, c in enumerate(chars) if c.c == "\ufffd"]
    if not lost:
        return
    whole = "\n".join("".join(c.c[0] for c in chars) for chars in texts)
    known: dict[tuple[str, str], str] = {}
    for chars, at in lost:
        for left, right in ((2, 2), (1, 2), (2, 1)):
            sides = chars[max(0, at - left):at], chars[at + 1:at + 1 + right]
            around = tuple("".join(c.c for c in side) for side in sides)
            if (len(around[0]), len(around[1])) != (left, right):
                continue
            if around not in known:
                said = set(re.findall(f"{re.escape(around[0])}([^\ufffd\n]){re.escape(around[1])}", whole))
                known[around] = said.pop() if len(said) == 1 else ""
            if known[around]:
                chars[at].c = known[around]
                break


def open_pdf(source) -> pdfium.PdfDocument:
    """打开一份 PDF，字照印出来的样子读。source 是路径或 bytes。

    有的公司把「从右往左翻页」写进了 PDF（美团、老铺、哔哩哔哩的年报），pdfium 就把中文也当成从右往左的字，括号左右
    读反：「(1,234)」成了「)1,234(」，负数认不出来。这个设置只管翻页，把各页搬进一份没有它的再读。
    """
    pdf = pdfium.PdfDocument(source)
    said = ctypes.create_string_buffer(8)
    raw.FPDF_VIEWERREF_GetName(pdf, b"Direction", said, len(said))
    if said.value != b"R2L":
        return pdf
    try:
        fresh = pdfium.PdfDocument.new()
        fresh.import_pages(pdf)
        return fresh
    finally:
        pdf.close()


def convert(source, pages=None) -> Filing:
    """source 是路径或 bytes；pages 只转其中几页（从 1 数）。"""
    pdf = open_pdf(source)
    try:
        result = Filing(len(pdf), [])
        ready = []
        read = [read_page(pdf, index) for index in (range(len(pdf)) if pages is None else [p - 1 for p in pages])]
        _fill_unknown(read)
        for page in read:
            if sum(c.c != " " for c in page.chars) < 5:
                result.blank_pages.append(page.number)
                continue
            if garbled(page.chars):
                result.garbled_pages.append(page.number)
                continue
            panels = _bar_panels(page)
            drop_charts(page)
            _drop_maps(page)
            tables, used = grid_tables(page)
            ready.append((page, tables + panels, [c for i, c in enumerate(page.chars) if i not in used]))
    finally:
        pdf.close()
    _drop_side_tabs(ready)
    # 有两页以上排成两栏，整份按杂志式的版面读：分栏，去掉图上的刻度。别的都照普通版面，一行就是一行。
    magazine = sum(two_columns(chars, tables, _long_rules(page)) for page, tables, chars in ready) >= 2
    loaded = []
    body = _body_size(ready) if magazine else 0
    for page, tables, chars in ready:
        if magazine:
            printed = _without_backdrop(page, chars, body)
            chars = _word_columns(page, _cards(page, printed, body))
            if not tables and len(runs := _runs(chars)) >= 12 and _figure(runs, page.curves):
                result.figure_pages.append(page.number)
                page.picture, page.cards = True, []
                chars = _in_large_type(page, _runs(printed), body)
        loaded.append((page, tables, _in_zones(page, chars, tables, magazine)))
    _drop_furniture(loaded, result)
    sizes = Counter()
    for _, _, lines in loaded:
        for ln in lines:
            sizes[round(ln.em * 2) / 2] += len(ln.text)
    body_size = sizes.most_common(1)[0][0] if sizes else 10
    pitch = line_pitch(loaded)
    blocks: list[Block] = []
    for page, tables, lines in loaded:
        blocks.extend(_page_blocks(page, tables, lines, body_size, pitch, magazine))
        if page.number in result.figure_pages and sum(any(map(str.isdigit, text)) for text in page.drawn) >= 3:
            blocks.append(Block("p", page.number, _ON_THE_PICTURE, last_page=page.number, base=page.height))
        if page.drawn:
            result.drawn[page.number] = page.drawn
    result.blocks = _join_pages(blocks)
    for block in result.blocks:
        if block.kind != "t":
            continue
        if block.table.ruled:
            _drop_slivers(block.table)
        else:
            _join_cells(block.table)
        _join_dates(block.table)
    return result


_ON_THE_PICTURE = "〔这一页的数画在图上，见原件〕"
_AN_AMOUNT = re.compile(r"[^\d]{0,4}[\d,.]+ ?[亿億万萬]?[^\W\d]{0,3}元?")


_A_REASON = re.compile(r"[^\W\d][^\d%％，。]* ?-?\d[\d.,]*[%％]?(?: ?[-–~至] ?-?\d[\d.,]*[%％]?)?")


def _join_cells(table: Table) -> None:
    """一格话折成好几行，折下来的那几行别的格都空着：接回它上面那一格。底下单写着一个数的是合计，不接。"""
    rows = table.rows
    for at in range(len(rows) - 1, len(rows) if table.settled else table.header_rows, -1):
        filled = [j for j, cell in enumerate(rows[at]) if cell]
        if len(filled) != 1 or not filled[0]:
            continue
        above, more = rows[at - 1][filled[0]], rows[at][filled[0]]
        if not any(map(str.isalpha, more)) or _AN_AMOUNT.fullmatch(above) and _AN_AMOUNT.fullmatch(more):
            continue  # 只有一项的，合计和它一样
        if above == more:  # 和上面那一行的字一样，是另一行的，印得比它那一行高一点（「按实缴的流转税计算」）
            if at + 1 < len(rows) and not rows[at + 1][filled[0]]:
                rows[at + 1][filled[0]] = more
                del rows[at]
        elif _A_REASON.fullmatch(above) and _A_REASON.match(more):  # 「折扣率 32%」「永续增长率 2.5%」：一行一样
            rows[at - 1][filled[0]] = f"{above} {more}"
            del rows[at]
        elif any(map(str.isalpha, above)):
            # 字高低差半行的，下半截读在了前头：「四(61)」「四(59),」
            rows[at - 1][filled[0]] = join_text(*((more, above) if re.search(r"[,，、]$", more) else (above, more)))
            del rows[at]


def _body_size(ready: list) -> float:
    sizes: Counter = Counter()
    for _, _, chars in ready:
        sizes.update(round(2 * c.em) / 2 for c in chars if c.em)
    return sizes.most_common(1)[0][0]


_CUT_DATE = re.compile(r"((?<!\d)(?:19|20)\d\d|年\d{1,2}|月\d{1,2}) (?=[年月日])")


def _join_dates(table: Table) -> None:
    """列名里折了行的日期接回去：「截至2026年6月30 日止六个月期间」。"""
    for row in table.rows[:table.header_rows]:
        row[:] = [_CUT_DATE.sub(r"\1", cell) for cell in row]


def _side_tabs(chars: list[Char], width: float) -> list[list[Char]]:
    """页边上正着印、一个字一行的几串字：「管理层讨论与分析」。上下挨着，左右都空着。"""
    edge = [c for c in chars if "\u4e00" <= c.c <= "\u9fff"
            and not SIDE_TAB * width < (c.x0 + c.x1) / 2 < (1 - SIDE_TAB) * width]
    stacks: list[list[Char]] = []
    for ch in sorted(edge, key=lambda c: c.base):
        em = ch.em or ch.size
        if any(o is not ch and o.c != " " and abs(o.base - ch.base) < 0.5 * em
               and o.x0 < ch.x1 + 0.8 * em and o.x1 > ch.x0 - 0.8 * em for o in chars):
            continue
        for stack in stacks:
            last = stack[-1]
            if abs(ch.x0 + ch.x1 - last.x0 - last.x1) < 0.5 * em and 0.7 * em < ch.base - last.base <= 1.6 * em:
                stack.append(ch)
                break
        else:
            stacks.append([ch])
    return [stack for stack in stacks if len(stack) >= 4 and len({c.c for c in stack}) >= 3]


def _drop_side_tabs(ready: list) -> None:
    """书口上一个字一行的章名（「管理层讨论与分析」）：好几页上都有同一串的才是，去掉。它会插进句子和表头当中。"""
    found = [(chars, stack) for page, _tables, chars in ready for stack in _side_tabs(chars, page.width)]
    pages = Counter("".join(c.c for c in stack) for _, stack in found)
    for chars, stack in found:
        if pages["".join(c.c for c in stack)] >= 3:
            gone = {id(c) for c in stack}
            chars[:] = [c for c in chars if id(c) not in gone]


def _drop_furniture(loaded, result: Filing) -> None:
    """页眉、页脚、页码：贴着页边、在很多页同一高度重复出现的行。

    有的公告正文没写满一页时，页码紧跟在正文后面，不在页边：每页最后一行（或第一行）的数一直比页序差同一个数，就是页码。
    报表每一页的页首都重印标题和单位，也是这样去掉的；单位另外记进 result.units，不然那几张表看不出是千元还是百万元。
    """
    gone = set()
    for end in (-1, 0):
        shifts = Counter()
        found = []
        for page, _tables, lines in loaded:
            if not lines:
                continue
            line = sorted(lines, key=lambda ln: ln.base)[end]
            m = _FOLIO.fullmatch(line.text)
            if m:
                shift = int(next(filter(None, m.groups()))) - page.number
                shifts[shift] += 1
                found.append((line, shift))
        if shifts:
            shift, hits = shifts.most_common(1)[0]
            if hits >= max(3, 0.4 * len(loaded)):
                numbers = {id(line) for line, k in found if k == shift} - gone
                gone |= numbers
                result.dropped["#"] += len(numbers)
    seen: Counter = Counter()
    where: dict = defaultdict(set)
    keyed = []
    for page, _tables, lines in loaded:
        for line in lines:
            bare = _PAGE_NO.match(line.text.strip()) and (line.y1 < 0.16 * page.height or line.y0 > 0.8 * page.height)
            if bare or line.y1 < 0.115 * page.height or line.y0 > 0.9 * page.height:
                key = (re.sub(r"\d+", "#", re.sub(r"\s+", "", line.text)), round(line.y0 / 6))
                seen[key] += 1
                where[key].add(page.number)
                keyed.append((line, key))
    floor = max(3, round(0.04 * len(loaded)))
    heights = {page.number: page.height for page, _, _ in loaded}
    cover = " ".join(line.text for page, _, lines in loaded if page.number == 1 for line in lines).lower()
    ordinary = defaultdict(set)  # 每个高度上，有几页是只出现一回的字：正文就从这里开始。整页是图的，页首那一行是页眉
    pictures = {page.number for page, _, _ in loaded if page.picture}
    for line, key in keyed:
        if seen[key] == 1 and not line.text.strip().isdigit() and line.page not in pictures:
            ordinary[key[1]].add(line.page)
    chapters: dict[str, int] = {}
    running: Counter = Counter()  # 去掉的页眉、页脚各印在几页上
    for line, key in keyed:
        same = [(key[0], key[1] + d) for d in (-1, 0, 1)]
        near = sum(seen[k] for k in same)
        # 页眉是一页接一页印的（分单双页的隔一页）。隔着好几页才又出现一回的，是正好排在页首的标题：
        # 每个分部都有一节「业绩分析」
        pages = set().union(*(where[k] for k in same))
        steady = sum(any(p + d in pages for d in (-2, -1, 1, 2)) for p in pages) >= 0.5 * len(pages)
        heading = _TABLE_HEAD.search(line.text) and len(line.text) < 40 and not _RUNNING_HEAD.search(line.text)
        need = max(floor, 0.5 * len(loaded)) if heading else floor
        inner = line.y0 <= 0.9 * heights[line.page] and line.y1 >= 0.115 * heights[line.page]
        # 「(i)智能手机」「业绩分析」：别的页在这个高度是各不相同的正文，它是正好排在页首的标题。报表上面的公司名不算
        begins = len(set().union(*(ordinary[key[1] + d] for d in (-1, 0, 1)))) >= max(3, 2 * near) and not (
            _UNIT_LINE.match(line.text) or line.text.strip().lower() in cover)
        if _PERIODS_IN_ROW.fullmatch(line.text.strip()):
            continue  # 「截至9月30日止三个月 截至12月31日止三个月」：好几页的表都这样开头，是列名，不是页眉
        if near >= need and steady and not begins or not inner and _PAGE_NO.match(line.text.replace("  ", " ").strip()):
            if _CHAPTER.match(line.text) and key[0] not in chapters:
                chapters[key[0]] = id(line)  # 有的年报章名只印在页眉上：每章留头一次，后面靠它知道讲到哪一章
                continue
            gone.add(id(line))
            running[key[0]] += 1
            result.dropped[re.sub(r"\d+", "#", line.text)[:60]] += 1
            if _UNIT_LINE.match(line.text) and line.y1 < 0.5 * heights[line.page]:
                result.units[line.page] = line.text
    # 分了栏的页，页脚从中间切成两截，只剩公司名的那一截散在几页上：带页码的整行认出来了，它是里面的一截
    whole = {key for line, key in keyed if id(line) in gone and "#" in key[0]}
    for line, (text, level) in keyed:
        if id(line) not in gone and len(text) >= 6 and any(text in t and abs(y - level) <= 1 for t, y in whole):
            gone.add(id(line))
    # 横过来印的几页，页眉在另一个高度，按页高算也离页边更远。留着的话夹在两页中间，跨页的表就接不上
    always = {text for text, hits in running.items() if len(text) >= 6 and hits >= 0.3 * len(loaded)}
    for page, _tables, lines in loaded:
        for line in lines:
            if line.y1 < 0.2 * page.height or line.y0 > 0.8 * page.height:
                text = re.sub(r"\d+", "#", re.sub(r"\s+", "", line.text))
                if text in always and chapters.get(text) != id(line):
                    gone.add(id(line))
        lines[:] = [ln for ln in lines if id(ln) not in gone]


_TITLE_PART = re.compile(r"[\u4e00-\u9fff]{2,8}")


def _page_blocks(page: Page, tables, lines, body_size: float, pitch: float, magazine: bool) -> list[Block]:
    zoned = {zone: _zone_blocks(page, [t for t in tables if t.zone == zone], [ln for ln in lines if ln.zone == zone],
                                body_size, pitch)
             for zone in sorted(({ln.zone for ln in lines} | {t.zone for t in tables}) - page.aside.keys())}
    for zone, host in reversed(page.aside.items()):
        if side := sorted((ln for ln in lines if ln.zone == zone), key=lambda ln: ln.base):
            # 字再大也不是标题
            block = Block("p", page.number, _side_text(side), last_page=page.number, base=side[-1].base)
            if host in zoned:
                _set_beside(zoned[host], block, side[0].base)
            else:
                zoned[zone] = [block]
    if page.cards:
        _set_cards(page, zoned)
    out: list[Block] = []
    for found in zoned.values():
        if out and found and _follows(out[-1], found[0]):  # 左栏最后一段接着右栏第一段
            _append(out[-1], found.pop(0))
        out += found
    if not magazine:
        return out
    kept: list[Block] = []
    for block in out:  # 剩下的图：排成「表」的刻度，单独的一个数、一排数
        above = kept[-1] if kept else None
        if above is not None and above.kind == block.kind == "h" and above.look == block.look and (
                block.look.em >= 1.5 * body_size and 0 < block.base - above.base <= 1.45 * block.look.em
                and _TITLE_PART.fullmatch(above.text) and _TITLE_PART.fullmatch(block.text)):
            above.text, above.base = above.text + block.text, block.base  # 「打造产业级」「创新生态」
        elif text := _name_and_figure(block):
            kept.append(replace(block, kind="p", text=text, table=None))
        elif (above is not None and above.kind == "h" and _COUNT.fullmatch(block.text) and not block.small
              and block.base - above.base <= 2.4 * above.look.em):
            kept[-1] = replace(above, kind="p", level=0, text=f"{above.text} {block.text}", base=block.base)
        elif _chart(block.table) if block.kind == "t" else (
                not any(c.isalpha() for c in block.text) and not _under_its_name(above, block)):
            page.drawn += [cell for row in block.table.rows for cell in row if cell] if block.table else [block.text]
        else:
            if block.kind == "t":
                _name_drawn_bar(block.table, page)
            kept.append(block)
    legend = {word for piece in page.drawn for word in piece.split()}
    scale = sum(any(c.isdigit() for c in piece) for piece in page.drawn) >= 4  # 真有一张图没收
    drawn = [b for b, after in pairwise([*kept, None]) if (
        b.kind == "p" and b.small and (b.text in legend or _same_word(b.text) or scale and _LEGEND.fullmatch(b.text))
        or b.kind == "p" and scale and _ONLY_UNIT.fullmatch(b.text) and (after is None or after.kind != "t")
        or b.kind != "t" and len(b.text) == 1 and b.look is not None and b.look.em >= 4 * body_size  # 衬在底下的大字母
        # 图的名字，图没收。没收的只有一两截的，不是图，是哪张表的表头
        or b.kind == "h" and 0 < b.look.em < 0.9 * body_size and len(page.drawn) >= 4 and not _ITEM.match(b.text))]
    page.drawn += [block.text for block in drawn]
    kept = _named_from_above([block for block in kept if not any(block is one for one in drawn)])
    return _beside_titles(kept, body_size)


def _beside_titles(blocks: list[Block], body_size: float) -> list[Block]:
    """左边一栏是几条大号的小标题，每条讲的东西写在它右边，从同一高度写起
    （安踏的「打造产业级创新生态 | 高性能防水透湿……」）：一条一条读。
    左栏读完再读右栏，右边的话就全归到了末一条名下。"""
    titles = [b for b in blocks if b.kind == "h" and b.span and b.top and b.look and b.look.em >= 1.4 * body_size]
    titles = [b for b in titles if b.look.em == titles[-1].look.em and abs(b.span[0] - titles[-1].span[0]) <= 2]
    if len(titles) < 3 or any(a.top >= b.top for a, b in pairwise(titles)):
        return blocks
    start = next(at for at, block in enumerate(blocks) if block is titles[0])
    inside, em = blocks[start:], titles[0].look.em
    if any(not b.span or not b.top for b in inside):
        return blocks
    edge = max(b.span[1] for b in titles)
    lefts = [b for b in inside if b.span[0] < edge]
    edge = max(b.span[1] for b in lefts)
    rights = [b for b in inside if b.span[0] >= edge]
    if len(lefts) + len(rights) != len(inside):
        return blocks

    def part(block: Block) -> int:
        return sum(title.top - 0.9 * em <= block.top for title in titles) - 1

    ends = [title.top - 0.9 * em for title in titles[1:]] + [math.inf]
    parts = [([b for b in lefts if part(b) == k], [b for b in rights if part(b) == k]) for k in range(len(titles))]
    if (any(part(b) < 0 or b.base > ends[part(b)] + 0.5 * em for b in inside)
            or any(not right or right[0].top > title.top + 2.5 * em for title, (_, right) in zip(
                titles, parts, strict=True))):
        return blocks
    return blocks[:start] + [block for left, right in parts for block in (*left, *right)]


_LEGEND = re.compile(r"[^\W\d]{1,8}(?: ++[^\W\d]{1,8})++")  # 「应收账款  应付账款  存货」：图例


def _under_its_name(above: Block | None, block: Block) -> bool:
    """「香港联交所」底下另起一行、顶着同一条左边的「2020」，是它的代号。图上的数居中对着柱子，和上面的字不会齐着左边。"""
    return (above is not None and above.kind != "t" and block.kind == "p" and not block.small
            and len(above.text) <= 20 and bool(above.span) and bool(block.span) and block.look is not None
            and abs(above.span[0] - block.span[0]) <= 1 and 0 < block.base - above.base <= 2.4 * block.look.em)


def _named_from_above(blocks: list[Block]) -> list[Block]:
    """股权结构图上，一排股东里有一个印得高一些（「安踏国际」），它的持股比例和别家的排在一行：那一列没有名字，名字单独落在上面。"""
    gone = []
    for at, block in enumerate(blocks):
        if block.kind != "t" or not block.table.header_rows or block.table.ruled:
            continue
        names, edges = block.table.rows[0], block.table.edges
        if names.count("") != 1 or len(names) < 4 or not names[0] or len(edges) != len(names) - 1:
            continue
        lone = [one for one in blocks[max(0, at - 3):at] if one.kind != "t" and len(one.text) <= 12 and one.span
                and abs(one.span[1] - edges[names.index("") - 1]) <= 4]
        if len(lone) == 1:
            names[names.index("")] = lone[0].text
            gone += lone
    return [block for block in blocks if not any(block is one for one in gone)]


# 「50.3%」「69,100名员工」「460+家单品牌店」「1.10元/股 ↓5.2%」
_COUNT = re.compile(r"(?:[\d,.]+ ?(?:[%％]|[亿億万萬]?元(?:[/╱]股)?)?|(?:[\d,]{4,}|\d+\+) ?[^\W\d年月日]{1,6})"
                    r"(?: [↑↓▲▼+-][\d,.]+[%％]?)?")


def _same_word(text: str) -> bool:
    """「上半年  上半年  上半年」：横轴上每个刻度底下都写着的。"""
    words = text.split()
    return len(words) >= 3 and len(set(words)) == 1


def _name_and_figure(block: Block) -> str:
    """只有一个名字和它的数、排成了表的：「净现金状况」底下「人民币391亿元 ▲23.3%」，写成一句。"""
    if block.kind != "t" or block.table.ruled or len(block.table.rows) != 2 or not block.table.header_rows:
        return ""
    names, cells = block.table.rows
    said = [text for text in cells if text]
    if sum(map(bool, names)) != 1 or not 1 <= len(said) <= 2 or not re.match(
            r"(?:人民[币幣]|港[币幣元]|[约約])?\d", said[0]):
        return ""
    name = next(at for at, text in enumerate(names) if text)
    return " ".join([names[name], *said]) if cells[name] is said[0] else ""  # 名字压在头一个数上面


def _name_drawn_bar(table: Table, page: Page) -> None:
    """横着的柱状图，最近一年那一根的数是画上去的，不是字，取不出来。添一行写明，不然看着像最近一年是去年。"""
    years = [int(row[0]) for row in table.rows if re.fullmatch(r"(?:19|20)\d\d", row[0])]
    if table.ruled or table.header_rows or len(years) != len(table.rows) or len(years) < 3 or any(
            a - b != 1 for a, b in pairwise(years)):
        return
    step = (table.y1 - table.y0) / (len(years) - 1)
    drawn = [(x, y) for x, y in page.curves
             if abs(x - table.x0) <= step and table.y0 - 1.4 * step <= y <= table.y0 - 0.6 * step]
    if len(drawn) >= 8:
        table.rows.insert(0, [str(years[0] + 1), *["〔画在图上，见原件〕"] * (len(table.rows[0]) - 1)])


def _set_cards(page: Page, zoned: dict[int, list[Block]]) -> None:
    """方块放回它在版面上的位置：紧跟在同一栏里、它上面最近的那一段后面；几块并排的从左到右挨着放，放完一排再放下一排。

    方块有名字的（「供应链管理」），名字是一条小标题：后面还有同一节的正文，就让到那一节末尾，不然正文归到它名下。
    """
    rows: list[list[tuple]] = []
    for card in sorted(page.cards, key=lambda c: (c[2] + c[3]) / 2):
        top, bottom = rows[-1][0][2:4] if rows else (0, 0)
        if rows and 2 * (min(bottom, card[3]) - max(top, card[2])) >= min(bottom - top, card[3] - card[2]):
            rows[-1].append(card)
        else:
            rows.append([card])
    if not zoned:
        zoned[0] = []
    left, right = min(c[0] for c in page.cards), max(c[1] for c in page.cards)
    for found in zoned.values():  # 印在方块正上方、正中间的大字，是图里的一层，不是章名
        for at, block in enumerate(found):
            if block.kind == "h" and block.span[0] > left + 2 * block.look.em and (
                    abs(sum(block.span) - left - right) < 2 * block.look.em):
                found[at] = replace(block, kind="p", level=0)

    def across(block: Block, card: tuple) -> bool:
        return bool(block.span) and min(block.span[1], card[1]) > max(block.span[0], card[0])

    line: dict[int, int] = {}  # 放好的方块各在第几排
    for number, row in enumerate(rows):
        row.sort(key=lambda c: c[0])
        places = [(block.base, -k, zone, at + 1) for k, card in enumerate(row) for zone, found in zoned.items()
                  for at, block in enumerate(found) if block.base <= card[2] + 6 and across(block, card)]
        if places:
            _, _, zone, at = max(places)
        else:  # 上面什么也没有：放在同一栏的最前面。整页是图的，这一页的名字印在左上角，放在它后面
            zone, at = min(zoned, key=lambda z: (not any(across(b, card) for b in zoned[z] for card in row), z)), 0
            if page.picture:
                at = sum(block.base <= row[0][3] for block in zoned[zone])
        found = zoned[zone]
        while 0 < at < len(found) and line.get(id(found[at - 1]), -1) == line.get(id(found[at]), -2):
            at += 1
        if row[0][4][0].kind == "h":
            while at < len(found) and found[at].kind != "h" and not found[at].small and (
                    id(found[at]) not in line and found[at].base > row[0][3]):
                at += 1
        for x0, x1, top, bottom, blocks in reversed(row):
            for block in blocks:
                block.top, block.base, block.span = top, bottom, (x0, x1)
                line[id(block)] = number
            found[at:at] = blocks


def _side_text(lines: list[Line]) -> str:
    """旁边的大号数和它的名字写成一行：「股东应占溢利 人民币79.4亿元 （2025年上半年：人民币70.3亿元）」。"""
    big = max(lines, key=lambda line: line.y1 - line.y0)
    text = lines[0].text
    for prev, line in pairwise(lines):
        text = f"{text} {line.text}" if big is prev or big is line else join_text(text, line.text)
    return text


def _set_beside(blocks: list[Block], block: Block, top: float) -> None:
    """旁边的大号数放在它挨着的那一段前面，在同一节里。那一段打头的放在后面：它可能接着上一页没说完的话。"""
    at = next((i for i, other in enumerate(blocks) if other.kind == "p" and other.base >= top), len(blocks))
    blocks.insert(1 if at == 0 and len(blocks) > 1 else at, block)


def _zone_blocks(page: Page, tables, lines, body_size: float, pitch: float) -> list[Block]:
    long = [ln for ln in lines if len(ln.text) > 25] or lines
    left = min((ln.x0 for ln in long), default=0)
    right = max((ln.x1 for ln in long), default=page.width)
    edges = right_edges(lines, left, right)
    chunks: list = [[]]
    waiting = sorted(tables, key=lambda t: t.y0)
    for line in sorted(lines, key=lambda ln: ln.base):
        while waiting and waiting[0].y0 < line.y0:
            chunks += [waiting.pop(0), []]
        chunks[-1].append(line)
    chunks += waiting
    out: list[Block] = []
    for chunk in chunks:
        if isinstance(chunk, Table):
            out.append(Block("t", page.number, table=chunk, last_page=page.number, base=chunk.y1, top=chunk.y0,
                             span=(chunk.x0, chunk.x1)))
            continue
        run: list[Line] = []
        for item in spaced_tables(chunk, left, right, page.rules):
            if isinstance(item, Line):
                run.append(item)
                continue
            out.extend(paragraphs(run, left, edges, body_size, pitch))
            run = []
            out.append(Block("t", page.number, table=item, last_page=page.number, base=item.y1, top=item.y0,
                             span=(item.x0, item.x1)))
        out.extend(paragraphs(run, left, edges, body_size, pitch))
    out = _titles_whole(out)
    for word, base, em in page.labels:
        at = next((k for k, block in enumerate(out) if block.kind == "h" and 0 <= block.base - base <= 0.6 * em), None)
        if at is not None:  # 「使命」「将『超越自我』的体育精神融入每个人的生活」
            out[at] = replace(out[at], kind="p", level=0, text=f"{word} {out[at].text}")
    # 「项目」比同一层的列名印得高，落在了表外面：它只是头一列的名字，隔在中间，「单位：千元」就归不到这张表上
    out = [block for block, after in pairwise([*out, None]) if not (
        block.kind != "t" and after is not None and after.kind == "t" and re.fullmatch(r"[项項]\s*目", block.text))]
    out = _one_statement(out)
    for at, block in enumerate(out):  # 上半张照横线读、下半张靠对齐读的报表：下半张也要写明是哪一年
        above = at - 1
        if above > 0 and out[above].kind != "t" and re.fullmatch(r".{1,12}[：:]", out[above].text):
            above -= 1  # 中间单占一行的「– 其中：」
        if above < 0 or not block.kind == out[above].kind == "t" or block.table.ruled:
            continue
        table = out[above].table
        if table.rights or not table.ruled:
            before = [replace(table, edges=table.rights or table.edges)]
            if table.ruled and not block.table.header_rows:
                _borrow_names(before, block.table, right)
            _borrow_years(before, block.table, right)
    return out


def _titles_whole(blocks: list[Block]) -> list[Block]:
    """折成两行的标题接成一条：「本集团面对的主要风险及」「不明朗因素」，「将『超越自我』」「的体育精神融入每个人的生活」。
    上半截停在「及」「的」上，或者下半截从「的」起头；两行印得一样、挨着。"""
    out: list[Block] = []
    for block in blocks:
        above = out[-1] if out else None
        if (above is not None and above.kind == block.kind == "h" and above.look == block.look
                and (re.search(r"[及和与與或的之、╱/]$", above.text) or block.text.startswith("的"))
                and len(above.text) + len(block.text) <= 60
                and 0 < block.base - above.base <= 2 * block.look.em):
            above.text, above.base = join_text(above.text, block.text), block.base
        else:
            out.append(block)
    return out


def _one_statement(blocks: list[Block]) -> list[Block]:
    """合计那几行上下各画一道横线，被当成一行一张的小表：没有列名、紧挨着上一张表、各列也对得齐，接回去。"""
    out: list[Block] = []
    for block in blocks:
        if out and out[-1].kind == block.kind == "t" and not block.table.header_rows:
            a, b = out[-1].table, block.table
            rights = [t.edges[2:] if t.ruled else t.edges for t in (a, b)]  # 有框线的记左边，靠对齐的记右边
            if a.rows and len(a.rows[0]) == len(b.rows[0]) >= 3 and not (a.ruled and b.ruled) and all(
                    abs(x - y) <= 9 for x, y in zip(*rights, strict=False)):
                a.rows.extend(b.rows)
                a.y1 = max(a.y1, b.y1)
                continue
            if row := _sum_apart(a, b):
                a.rows.append(row)
                a.y1 = max(a.y1, b.y1)
                continue
        out.append(block)
    return out


_SUM = re.compile(r"[合总總小][计計]|[总總][额額]")


def _sum_apart(a: Table, b: Table) -> list[str] | None:
    """隔开一截的「合计 | 1,799,559」单单一行，只有一栏的数合计得起来（旁边几栏写着字）：它是上一张表的末一行。

    数的右边和上一张表的哪一栏对得齐，就放在哪一栏；对不上的不接。
    """
    if len(b.rows) > 1 or len(b.rows[0]) != 2 or b.ruled or not a.header_rows or len(a.rows) < 3:
        return None
    name, number = b.rows[0]
    if not _SUM.fullmatch(name) or _SUM.match(a.rows[-1][0]) or b.y0 - a.y1 > 3 * (b.y1 - b.y0):
        return None
    right = b.edges[-1]
    if a.ruled:  # 有框线的记着每一栏的左边
        at = sum(edge < right for edge in a.edges) - 1
        fits = at > 0
    else:
        at = 1 + min(range(len(a.edges)), key=lambda i: abs(a.edges[i] - right))
        fits = abs(a.edges[at - 1] - right) <= 4
    if not fits or not any(numeric(row[at]) for row in a.rows[a.header_rows:]):
        return None
    return [name, *(number if i == at else "" for i in range(1, len(a.rows[0])))]


def _chart(table: Table) -> bool:
    """按数字对齐排出来的「表」没有项目名、表头也不全：是柱状图、折线图上的数。横着的柱子前面写着年份的，读得懂，留着。"""
    if table.ruled:
        return False
    rows = table.rows[table.header_rows:]
    named = sum(any(c.isalpha() for c in row[0]) or bool(_YEAR.fullmatch(row[0])) for row in rows)
    head = sum(map(bool, table.rows[0])) if table.header_rows else 0
    if len(rows) < 2:
        return not named and head < 2  # 图的名字（「实际税率 %」）不是列名
    return named < 0.3 * len(rows) and head < max(3, len(table.rows[0]) - 1)


def _join_pages(blocks: list[Block]) -> list[Block]:
    """跨页的段落接上；跨页的表（列数、列位一样）并成一张。"""
    out: list[Block] = []
    for block in blocks:
        at = len(out) - 1
        # 页底的脚注夹在一段话、一张表的中间，跳过去接。下一张表自己有表头，就是另一张表，上面那几行是前一张的注；
        # 除非页底留着的只有上半截表头
        above = at
        while (above > 0 and out[above].kind == "p" and out[above].small
               and out[above].page == out[-1].page < block.page):
            above -= 1
        if not block.small and (block.kind != "t" or not block.table.header_rows or (
                out and out[above].kind == "t" and out[above].table.heads_only)):
            at = above
        prev = out[at] if out else None
        if prev is not None and block.page == prev.last_page + 1:
            if _follows(prev, block):
                _append(prev, block)
                continue
            if prev.kind == block.kind == "t" and _take_heads(prev.table, block.table):
                del out[at]
            elif prev.kind == block.kind == "t" and _join_tables(prev.table, block.table):
                prev.last_page = block.last_page
                continue
        if len(out) > 1 and _group_at_top(out[-2], out[-1], block):
            prev = out[-2]
            row = [out[-1].text] + [""] * (len(block.table.rows[0]) - 1)
            if _join_tables(prev.table, replace(block.table, rows=[row, *block.table.rows])):
                prev.last_page = block.last_page
                del out[-1]
                continue
        out.append(block)
    return out


def _group_at_top(prev: Block, name: Block, block: Block) -> bool:
    """表翻到下一页，头一行是小标题（「按产品类别」），上边的线留在了前一页：框不住它，读成了表前面的一段话。"""
    return (prev.kind == block.kind == "t" and name.kind == "p" and prev.last_page + 1 == name.page == block.page
            and prev.table.ruled and prev.table.header_rows == 1 and block.table.ruled and not block.table.header_rows
            and len(name.text) <= 20 and not re.search(r"[：:。；]$|[（(][续續][）)]$", name.text)
            and _figures(block.table.rows))


def _follows(prev: Block, block: Block) -> bool:
    """隔着一页、一栏的两截是不是同一段话。"""
    return (prev.kind == block.kind == "p" and prev.full and _open(prev.text) and len(prev.text) > 18
            and prev.small == block.small and not _ITEM.match(block.text) and not block.bold and not prev.bold)


def _append(prev: Block, block: Block) -> None:
    prev.text = join_text(prev.text, block.text)
    prev.last_page, prev.full = block.last_page, block.full


def _take_heads(a: Table, b: Table) -> bool:
    """页底只剩表头、数都在下一页：表头挪到下一页那张表上，页码也跟着数走。

    两层表头从中间断开的（「期末余额｜期初余额」留在页底，「账面余额｜跌价准备｜账面价值」跟着数走），
    按每一列的左边把上一层写到下一层前面。
    """
    if not (a.heads_only and b.ruled) or _figures(a.rows) or not _figures(b.rows):
        return False
    if not b.header_rows:
        rows = _refit(a, b, b.rows)
        if rows is not None:
            b.rows, b.edges, b.header_rows = [list(a.heads_only), *rows], a.edges, 1
        elif (heads := _heads_for(a, b)) is not None:
            b.rows, b.header_rows = [heads, *b.rows], 1
        else:
            return False
    elif abs(a.x0 - b.x0) <= 8 and abs(a.x1 - b.x1) <= 8:
        for at, left in enumerate(b.edges):
            name = next((a.heads_only[i] for i in range(len(a.edges) - 1, -1, -1) if a.edges[i] <= left + 6), "")
            below = b.rows[0][at]
            if not below.startswith(name):
                b.rows[0][at] = (name + below if at == 0 else f"{name} {below}").strip()
    else:
        return False
    b.heads_only = ()
    return True


def _heads_for(a: Table, b: Table) -> list[str] | None:
    """页底的表头左上角空着，那一列没有字、没算进去：「 | 营业收入 | 营业成本」。按左边把列名放到下一页对应的列上。"""
    if abs(a.x0 - b.x0) > 8 or abs(a.x1 - b.x1) > 8:
        return None
    heads = [""] * len(b.edges)
    for left, name in zip(a.edges, a.heads_only, strict=True):
        at = min(range(len(b.edges)), key=lambda i: abs(b.edges[i] - left))
        if abs(b.edges[at] - left) > 6 or heads[at]:
            return None
        heads[at] = name
    return heads


def _figures(rows: list[list[str]]) -> bool:
    """有数的表，光有年份不算。"""
    return any(NUMBER.match(cell) and not re.fullmatch(r"(?:19|20)\d\d", cell) for row in rows for cell in row)


def _join_tables(a: Table, b: Table) -> bool:
    if not a.rows or not b.rows:
        return False
    if a.ruled != b.ruled:  # 一页照空隙读，一页有折了行的格子、照横线读：每列数的右边对得齐，是同一张
        at, to = a.rights or not a.ruled and a.edges, b.rights or not b.ruled and b.edges
        if b.header_rows or not at or not to or len(at) != len(to) or len(a.rows[0]) != len(b.rows[0]) or max(
                abs(x - y) for x, y in zip(at, to, strict=True)) > 6:
            return False
        a.rows.extend(b.rows)
        a.last_page = b.page
        return True
    rows = b.rows
    fits = len(a.rows[0]) == len(rows[0]) and max(
        (abs(x - y) for x, y in zip(a.edges, b.edges, strict=True)), default=99) <= (6 if a.ruled else 9)
    if not fits and not a.ruled:
        return False
    if b.header_rows:
        if a.header_rows and _column_names(a) == _column_names(b):
            rows = rows[1:]
        elif not a.ruled or not fits and sum(map(bool, rows[0])) > 1 and not _names_cut(a.rows[-1], _refit(a, b, rows)):
            return False
        elif fits and a.header_rows and (rest := _under_the_names(a.rows[0], rows[0])):
            rows = [rest, *rows[1:]]
    if not fits:
        rows = _refit(a, b, rows)
        if rows is None:
            return False
    if rows and a.ruled and not rows[0][0] and _ITEM.match(rows[0][1]) and _ITEM.match(a.rows[-1][1]):
        # 头一列是几行一组的名字（「代谢和心血管疾病」管着 1 到 7），翻页以后没有重印
        rows = [[a.rows[-1][0], *rows[0][1:]], *rows[1:]]
    if rows and any(_ENDS_IN_DATE.search(x) and _WHOLE_DATE.match(y)
                    for x, y in zip(a.rows[-1], rows[0], strict=False)):
        pass  # 上下都是写全了的日期，是两行（审计委员会的两次会），名字只写在头一行
    elif rows and a.ruled and (_cut_in_two(a.rows[-1], rows[0]) or (
            not rows[0][0] and any(rows[0]) and not any(NUMBER.match(c) for c in rows[0])
            and not any(x and x == y or NUMBER.match(x) and y and not NUMBER.match(x + y)
                        for x, y in zip(a.rows[-1], rows[0], strict=False)))):
        # 一格的字被分页切成两半。上下都写着「董事」的是两行：同一个人的几个职务，名字只写在头一行
        a.rows[-1] = [x + y for x, y in zip(a.rows[-1], rows[0], strict=False)]
        rows = rows[1:]
    elif rows and a.ruled and _row_goes_on(a, rows[0]):
        a.rows[-1] = [join_text(x, y) for x, y in zip(a.rows[-1], rows[0], strict=True)]
        rows = rows[1:]
    if rows:
        a.room = b.room if fits else ()
    a.rows.extend(rows)
    a.last_page = b.page
    return True


def _names_cut(last: list[str], rows: list[list[str]] | None) -> bool:
    """「分产品 | 本期金额 | 本期占总成本」这一行列名印在页底，「比例(%)」到了下一页：一行列名翻页时从中间切开。"""
    if not rows or rows[0][0]:
        return False
    return sum(map(bool, last)) > 2 and not any(NUMBER.match(v) for v in [*last, *rows[0]]) and all(
        above and above[-1] not in "）)" for above, v in zip(last, rows[0], strict=True) if v)


def _under_the_names(names: list[str], again: list[str]) -> list[str] | None:
    """每页重印列名的表，一行被分页切断，剩下那半行没有数，读成了列名的一层：「项目 股东的扣除非经常性损益的净利润」。

    去掉上一页的列名，剩下的就是那半行。多出来的是单位、日期的，是真的列名。
    """
    rest = []
    for name, cell in zip(names, again, strict=True):
        if not cell.startswith(name) or name and cell != name and cell[len(name)] != " ":
            return None
        rest.append(cell[len(name):].strip())
    told = [v for v in rest if v]
    return rest if told and sum(map(bool, names)) > 1 and not any(
        _ONLY_UNIT.fullmatch(v) or _WHEN.search(v) for v in told) else None


def _row_goes_on(a: Table, row: list[str]) -> bool:
    """下一页的头一行是上一页最后一行折下来的：没有数，有字的那几格上面都写到了格子的右边。

    上面那一格是数的，底下的字接不上去；「在某一时点确认」「在某一时段内确认」开头一样，是并排的两个项目。
    """
    last, told = a.rows[-1], [c for c, v in enumerate(row) if v]
    if (not row[0] or not any(last[1:]) or any(NUMBER.match(v) for v in row) or not _open(last[0])
            or _ITEM.match(row[0]) or re.search(r"[：:]$", row[0]) or last[0][:3] == row[0][:3]
            or _SORTED_BY.fullmatch(row[0])
            or any(NUMBER.match(last[c]) for c in told)):
        return False
    if not a.room:
        return told == [0] and len(last[0]) >= 16
    return all(last[c] and a.room[c] < len(_FIRST_PIECE.match(row[c])[0]) + 0.1 for c in told)


_FIRST_PIECE = re.compile(r".[，。、；：）”』」！？]*+")  # 折行时一起到下一行去的：标点不放在一行的开头
# 营业收入分解表里起头的那几格，翻到下一页也是新的一项
_SORTED_BY = re.compile(r"按[^，。、；：]{2,12}分[类類]|(?:[业業][务務]|商品|合同|市[场場]或客[户戶])[类類]型")


_CUT_FIGURE = re.compile(r"[-−－(（]?\d{1,3}(?:,\d{3})*(?:,\d{0,2}|,\d{3}\.)")
_WHOLE_FIGURE = re.compile(r"[-−－(（]?\d{1,3}(?:,\d{3})+(?:\.\d{1,4})?[)）]?")


def _cut_in_two(last: list[str], first: list[str]) -> bool:
    """一行翻页时从中间切开：「16,608,85」留在上一页，「6,283.14」到了下一页，拼起来都是完整的数。不拼就成了两个错的数。"""
    pairs = [(x, y) for x, y in zip(last, first, strict=False) if y]
    return any(_CUT_FIGURE.fullmatch(x) for x, _ in pairs) and all(
        _WHOLE_FIGURE.fullmatch(x + y) or any(c.isalpha() for c in x + y) for x, y in pairs)


def _column_names(table: Table) -> list[str]:
    return [name for name, _ in groupby(re.sub(r"\s", "", cell) for cell in table.rows[0])]


def _refit(a: Table, b: Table, rows: list[list[str]]) -> list[list[str]] | None:
    """同一张表翻到下一页，画线的细处常常不同：表头那几行多切了一刀，合并的格子换个切法，列数就不一样。

    按每一列的左边，把下一页的格子放回上一页的列里。有哪一行两格落进同一列，就不是同一张表，返回 None。
    """
    if abs(a.x0 - b.x0) > 8 or abs(a.x1 - b.x1) > 8:
        return None
    places = []
    for left in b.edges:
        at = min(range(len(a.edges)), key=lambda i: abs(a.edges[i] - left))
        if abs(a.edges[at] - left) > 6:
            at = max((i for i, edge in enumerate(a.edges) if edge <= left), default=0)
        places.append(at)
    out = []
    for row in rows:
        new = [""] * len(a.edges)
        for at, cell in zip(places, row, strict=True):
            if cell and new[at]:
                return None
            new[at] = new[at] or cell
        out.append(new)
    return out


def _drop_slivers(table: Table) -> None:
    """一格表头下面多切了一刀：相邻两列的列名一样，又没有哪一行两格都有字，合成一列。"""
    at = 1
    while table.header_rows and at < len(table.rows[0]):
        names = table.rows[0]
        if names[at] and names[at] == names[at - 1] and not any(row[at] and row[at - 1] for row in table.rows[1:]):
            for row in table.rows:
                row[at - 1:at + 1] = [row[at - 1] or row[at]]
            table.edges = table.edges[:at] + table.edges[at + 1:]
        else:
            at += 1


# ---------------------------------------------------------------- 写成 Markdown


def table_md(table: Table) -> str:
    rows = [[re.sub(r"\s+", " ", c).replace("|", "｜").strip() for c in r] for r in table.rows]
    if not table.header_rows:
        rows.insert(0, [""] * len(rows[0]))
    rows = [rows[0]] + [r for r in rows[1:] if any(r)]
    lines = ["| " + " | ".join(rows[0]) + " |", "|" + " --- |" * len(rows[0])]
    lines += ["| " + " | ".join(r) + " |" for r in rows[1:]]
    return "\n".join(lines)
