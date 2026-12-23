"""回答里的几种表画成图。模型只写 Markdown 表格（写法见 ask_forms.FIGURES），这里按表头认，数对得上才画：

- 「| 每收 100 元 | 进货 | 店面、工资和运费 | 剩下 |」：一笔账怎么分的，一行一根条（split）。
- 「| 门店（家） | 1996 年 | 2016 年 | 2020 年 | 2026 年 |」：一个数几年里怎么变的，一行一条线（lines）。
- 「| 一圈 | 做到什么样 | 收的钱 |」：生意怎么一环推着一环转起来，画成一圈（ring），只在「讲懂一门生意」的开头。

认不出的返回 None，照普通表格排，不丢字。条和线下面收着原来那张表（ask_layout.table），每个数的出处在表里。
cells 是去掉标记的格子，第一行是表头，每行一样长。纯文字，不连库、不调模型。
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from markupsafe import Markup

_NUMBER = re.compile(
    r"(?:约|大约|将近|近|不到|超过|超)?\s?(?P<value>[+\-−]?\d[\d,]*(?:\.\d+)?)\s?(?P<scale>万亿|[千万亿])?\s?[多余]?"
    r"\s?(?:[^\d\s]{1,4})?"
)
_SCALE = {None: 1.0, "千": 1e3, "万": 1e4, "亿": 1e8, "万亿": 1e12}


def _number(text: str) -> float | None:
    """格子里写的数：「70 多家」是 70，「2.5 亿」是两亿五千万。写着别的字的是 None。"""
    match = _NUMBER.fullmatch(text)
    return float(match["value"].replace(",", "").replace("−", "-")) * _SCALE[match["scale"]] if match else None


def _join(parts: Iterable[Markup]) -> Markup:
    return Markup("").join(parts)


def _keys(names: Iterable[tuple[str, str]]) -> Markup:
    """图例：[(颜色的 class, 名字)]。"""
    return _join(Markup('<span><i class="{}"></i>{}</span>').format(mark, name) for mark, name in names)


# —— 一笔账怎么分的 ——

_HUNDRED = re.compile(r"每[^\d|]{0,6}(?:100|一百)\s?(?:元|块|美元|美金|港元|欧元)[^\d|]{0,6}")
# 一行加起来和 100 差这么多以内的，是四舍五入；再多就是漏了一块，不画。
SLACK = 2.0
# 窄于这个份额的一段放不下数字，写到条的外面去；比 HAIR 还窄的画出来只剩一条缝，不画。
ROOM = 6.0
HAIR = 0.4
# 条的右边（手机上是这一行名字的右边）只有这么宽，再长的写到条的下面。单位是像素，按 _wide 量。
BESIDE = 120.0
PARTS = 4


def split(cells: list[list[str]]) -> Markup | None:
    """每收 100 元花到哪里：一行一根条，最后一格是剩下的。亏的那一家条比 100 长，长出来的就是亏的。"""
    head, rows = cells[0], cells[1:]
    if not (_HUNDRED.fullmatch(head[0]) and 3 <= len(head) <= PARTS + 2 and 1 <= len(rows) <= 4):
        return None
    values = [[_number(cell) if cell else 0.0 for cell in row[1:]] for row in rows]
    for row, found in zip(rows, values, strict=True):
        if not row[0] or None in found or min(found[:-1]) < 0 or abs(sum(found) - 100) > SLACK:
            return None
    names, rest = head[1:-1], head[-1]
    drawn, told = [], []
    for row, (*spent, left) in zip(rows, values, strict=True):
        bars = [
            Markup('<u class="p{}" style="--w:{:g}">{}</u>').format(at, value, f"{value:g}" if value >= ROOM else "")
            for at, value in enumerate(spent, 1) if value >= HAIR
        ]
        if left > 0:
            bars.append(Markup('<u class="rest" style="--w:{:g}"></u>').format(left))
        small = "，".join(f"{name} {value:g}" for name, value in zip(names, spent, strict=True) if 0 < value < ROOM)
        end = f"亏 {-left:g}" if left < 0 else f"{rest} {left:g}"
        if left >= 0 and (rest.startswith("剩") or _wide(end) > BESIDE):
            end = f"剩 {left:g}"
        beside = f"{small}，{end}" if small else end
        fits = _wide(beside) <= BESIDE
        drawn.append(Markup('<div class="sp"><b>{}</b><div>{}<span>{}</span></div>{}</div>').format(
            row[0], _join(bars), beside if fits else end, "" if fits else Markup("<small>{}</small>").format(small)))
        told.append(f"{row[0]}：" + "，".join(
            f"{name} {value:g}" for name, value in zip(head[1:], [*spent, left], strict=True)))
    longest = max(sum(value for value in found if value > 0) for found in values)
    seen = [at for at in range(len(names)) if max(found[at] for found in values) >= HAIR]
    keys = _keys([*((f"p{at + 1}", names[at]) for at in seen), ("rest", rest)])
    return Markup(
        '<figure><div class="split" role="img" aria-label="{}" style="--m:{:g}">{}</div>'
        '<figcaption class="keys"><span>{}</span>{}</figcaption></figure>'
    ).format(f"{head[0]}。{'；'.join(told)}", longest, _join(drawn), head[0], keys)


# —— 一个数几年里怎么变的 ——

_WHEN = re.compile(
    r"(?P<year>(?:19|20)\d{2})\s?年?\s?(?:(?P<month>\d{1,2})\s?月|第?(?P<quarter>[一二三四1-4])\s?季度?|(?P<half>[上下])半年)?"
    r"\s?[底末初]?"
)
_QUARTERS = {"一": 1, "二": 2, "三": 3, "四": 4, "1": 1, "2": 2, "3": 3, "4": 4}
_UNIT = re.compile(r"[（(]\s?([^（）()]{1,6})\s?[）)]$")
TIMES = 4
SERIES = 3
# 图多宽、多高，排数字的时候照这个算会不会叠在一起：宽屏一套，手机一套，页面上只显示一套。
SIZES = {"wide": (656.0, 210.0), "slim": (340.0, 180.0)}
# 最高的一点画到这里，上面留着写数。
TOP = 0.84


def _when(text: str) -> tuple[float, str] | None:
    """表头里的时间：(第几年, 横轴上写什么)。「2025 年 3 月」写 2025.3，「2025 年一季度」写 2025 一季度。"""
    match = _WHEN.fullmatch(text)
    if not match:
        return None
    year = int(match["year"])
    if match["month"]:
        return year + (int(match["month"]) - 1) / 12, f"{year}.{int(match['month'])}"
    if match["quarter"]:
        quarter = _QUARTERS[match["quarter"]]
        return year + (quarter - 1) / 4, f"{year} {'一二三四'[quarter - 1]}季度"
    if match["half"]:
        return year + (0.5 if match["half"] == "下" else 0), f"{year} {match['half']}半年"
    return float(year), str(year)


@dataclass(frozen=True)
class _Point:
    x: float  # 横向 0 到 1，按时间长短
    y: float  # 纵向 0 到 1
    said: str


def lines(cells: list[list[str]]) -> Markup | None:
    """一个数几年里怎么变的，从 0 画起。点旁边写数，挤不下的不写（下面的表里都有）。"""
    head, rows = cells[0], cells[1:]
    times = [_when(text) for text in head[1:]]
    if len(times) < TIMES or None in times or not 1 <= len(rows) <= SERIES:
        return None
    years, ticks = [year for year, _tick in times], [tick for _year, tick in times]
    if years != sorted(set(years)):
        return None
    found = [[(at, cell, _number(cell)) for at, cell in enumerate(row[1:]) if cell] for row in rows]
    if any(not row[0] or len(line) < 2 or any(value is None for *_, value in line)
           for row, line in zip(rows, found, strict=True)):
        return None
    known = [value for line in found for *_, value in line]
    low, high = min(0.0, *known), max(0.0, *known)
    if len(known) < TIMES or low == high:
        return None
    unit = match[1] if (match := _UNIT.search(head[0])) else ""
    spots = [(year - years[0]) / (years[-1] - years[0]) for year in years]
    names = [row[0] for row in rows]
    series = [
        [_Point(spots[at], (value - low) / (high - low) * TOP, _with_unit(cell, unit)) for at, cell, value in line]
        for line in found
    ]
    drawn = [
        Markup('<path class="s{}" d="M{}"/>').format(
            who, " L".join(f"{point.x * 100:.2f} {100 - point.y * 100:.2f}" for point in line))
        for who, line in enumerate(series, 1)
    ]
    dots = [
        Markup('<i class="s{}" style="left:{:.2f}%;bottom:{:.2f}%"></i>').format(who, point.x * 100, point.y * 100)
        for who, line in enumerate(series, 1) for point in line
    ]
    zero = -low / (high - low) * TOP
    if zero:
        dots.append(Markup('<hr style="bottom:{:.2f}%">').format(zero * 100))
    layers, named = [], True
    for size, (width, height) in SIZES.items():
        labels, all_named = _labels(names, series, width, height, zero)
        named = named and all_named
        layers.append(Markup('<div class="{}">{}{}</div>').format(size, labels, _ticks(ticks, spots, width)))
    told = "；".join(
        f"{name}：" + "，".join(f"{head[at + 1]} {cell}" for at, cell, _value in line)
        for name, line in zip(names, found, strict=True)
    )
    # 线头上都写得下名字的，不另给图例。
    keys = "" if named else _keys((f"s{who}", name) for who, name in enumerate(names, 1))
    return Markup(
        '<figure><div class="lines" role="img" aria-label="{}"><div class="plot">'
        '<svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">{}</svg>{}{}</div></div>'
        '<figcaption class="keys"><span>{}</span>{}</figcaption></figure>'
    ).format(f"{head[0]}。{told}", _join(drawn), _join(dots), _join(layers), head[0], keys)


def _with_unit(cell: str, unit: str) -> str:
    """点旁边写的数。「家」「%」这样一个字的单位补上，「亿元」这样长的图下面写了一次，不一处处重复。"""
    if len(unit) != 1 or not re.search(r"[\d多余]$", cell):
        return cell
    return cell + unit if unit in "%％" or not cell[-1].isdigit() else f"{cell} {unit}"


# 字高、字离点多远，单位是像素。字号 14，见 ask.css 的 .plot span。
LINE_HEIGHT = 20.0
GAP = 7.0
# 写在点的哪一边，依次试：左上、右上、正上、右下、左下、正下。前一个数是字往左挪它自己的几成。
_SIDES = (("al", 1.0, 1), ("ar", 0.0, 1), ("ac", 0.5, 1), ("br", 0.0, -1), ("bl", 1.0, -1), ("bc", 0.5, -1))
_Box = tuple[float, float, float, float]


def _wide(text: str) -> float:
    """14px 的一行字大约多宽。"""
    return sum(14.0 if ord(char) > 0x2E80 else 8.0 for char in text)


def _labels(
    names: list[str], series: list[list[_Point]], width: float, height: float, zero: float
) -> tuple[Markup, bool]:
    """哪几个点写得下数，写在哪一边：不压线（zero 是画在中间的零线，在底边就不用管），不互相叠，不出界。
    先放每条线的最后一点，再放第一点，再放中间的。几条线的，名字写在最后一点旁边。
    返回 (写好的几处, 名字是不是都写上了)。
    """
    tracks = [[(point.x * width, point.y * height) for point in line] for line in series]
    if zero:
        tracks.append([(0.0, zero * height), (width, zero * height)])
    order = [(who, len(line) - 1) for who, line in enumerate(series)] + [(who, 0) for who in range(len(series))]
    order += [(who, at) for who, line in enumerate(series) for at in range(len(line) - 2, 0, -1)]
    boxes: list[_Box] = []
    html: list[Markup] = []
    named = 0
    for turn, (who, at) in enumerate(order):
        point, (x, y) = series[who][at], tracks[who][at]
        ends = turn < len(series)
        name = f"{names[who]} " if ends and len(series) > 1 else ""
        wide = _wide(name + point.said)
        for side, shift, up in _SIDES:
            left, foot = x - shift * wide, y + (GAP if up > 0 else -GAP - LINE_HEIGHT)
            box = (left, foot, left + wide, foot + LINE_HEIGHT)
            if left < -1 or box[2] > width + 1 or foot < 0 or any(_overlap(box, other) for other in boxes):
                continue
            if any(_crossed(box, track) for track in tracks):
                continue
            boxes.append(box)
            html.append(Markup('<span class="{}" style="--x:{:.2f}%;--y:{:.2f}%">{}{}</span>').format(
                side, point.x * 100, point.y * 100, Markup("<b>{}</b>").format(name) if name else "", point.said))
            named += ends
            break
    return _join(html), named == len(series)


def _overlap(one: _Box, two: _Box) -> bool:
    return one[0] < two[2] + 6 and two[0] < one[2] + 6 and one[1] < two[3] and two[1] < one[3]


def _crossed(box: _Box, track: list[tuple[float, float]]) -> bool:
    """这条线或者线上的点有没有压着这个框。沿着线每 4 个像素看一眼。"""
    for (x1, y1), (x2, y2) in zip(track, track[1:], strict=False):
        steps = int(max(abs(x2 - x1), abs(y2 - y1)) / 4) + 1
        for step in range(steps + 1):
            x, y = x1 + (x2 - x1) * step / steps, y1 + (y2 - y1) * step / steps
            if box[0] - 2 < x < box[2] + 2 and box[1] - 2 < y < box[3] + 2:
                return True
    return False


def _ticks(names: list[str], spots: list[float], width: float) -> Markup:
    """横轴上的时间：头尾一定写，中间的隔得开才写。"""
    last = len(names) - 1
    edge, stop = _wide(names[0]), width - _wide(names[last])
    shown = [(0, ' class="first"')]
    for at in range(1, last):
        half = _wide(names[at]) / 2
        if spots[at] * width - half > edge + 10 and spots[at] * width + half < stop - 10:
            shown.append((at, ""))
            edge = spots[at] * width + half
    shown.append((last, ' class="last"'))
    return _join(
        Markup('<em{} style="left:{:.2f}%">{}</em>').format(Markup(mark), spots[at] * 100, names[at])
        for at, mark in shown
    )


# —— 生意转起来的那一圈 ——

_RING = re.compile(r"一?圈|一?环节?")
_BACK = re.compile(r"(?:再|又)?回到(?:开头|第一环|起点)")


def is_ring(cells: list[list[str]]) -> bool:
    """表头写着「一圈」，三到六环，每一环都写了做到什么样，或者收的是什么钱。"""
    links = [row for row in cells[1:] if not _BACK.fullmatch(row[0])]
    return bool(cells and _RING.fullmatch(cells[0][0])) and 2 <= len(cells[0]) <= 3 and 3 <= len(links) <= 6 and all(
        row[0] and any(row[1:]) for row in links
    )


def ring(cells: list[list[str]], show: Callable[[int, int], Markup]) -> Markup:
    """一环推着下一环，「回到开头」那一行说最后一环怎么推着第一环。第三格写着在哪一环收钱。先用 is_ring 认过。

    show(行, 列) 给出带出处的那一格：画成一圈就不再列一遍表，出处要在图上点得开。
    """
    links = [at for at, row in enumerate(cells) if at and not _BACK.fullmatch(row[0])]
    back = next((at for at, row in enumerate(cells) if _BACK.fullmatch(row[0]) and row[1]), 0)
    paid = next((at for at in links if len(cells[at]) > 2 and cells[at][2]), 0)

    def inside(at: int) -> Markup:
        """圈里那行小字。收的钱在线上面只标一处，别的环也写了的接在后面，不丢。"""
        shown = [column for column, text in enumerate(cells[at]) if column and text and (at, column) != (paid, 2)]
        return Markup("<span>{}</span>").format(Markup("，").join(show(at, column) for column in shown))

    items = _join(
        Markup("<li><b>{}</b>{}{}</li>").format(
            show(at, 0), inside(at), Markup("<em>{}</em>").format(show(at, 2)) if at == paid else "")
        for at in links
    )
    closing = Markup("<figcaption>{}</figcaption>").format(show(back, 1)) if back else ""
    return Markup('<figure class="track{}" style="--n:{}"><ol>{}</ol>{}</figure>').format(
        " paid" if paid else "", len(links), items, closing)
