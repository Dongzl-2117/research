"""文章里的表格：图片里识出来的（ocr_units）、公众号网页里的（wechat_html），在库里一行写成
「门店租金 | 12% - 15% | 8% - 12%」。这里认出哪几行是一张表、第一行是不是列名，网页照着排回一张表，一个字不改。

公司财报的表格是另一种写法，见 filings.row。
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

# 列名里可以有的数：哪一年、哪一季、哪一天（「2019-03」「1FQ2023」「25/1」「2025E」「截至2025年12月31日止年度」）。
# 别的数都是格子里的数。
_PERIOD = re.compile(
    r"(?:19|20)\d\d(?:[-/.年]\d{1,2}(?!\d)(?:[-/.月]\d{1,2}(?!\d))?)?|\d{0,2}F?[QH][1-4]?(?:20)?\d{0,2}(?!\d)|(?<!\d)\d\d/\d{1,2}(?!\d)"
    r"|(?<!\d)\d{1,2}月", re.IGNORECASE)
_DIGIT = re.compile(r"\d")
# 「文 | 王小明」「编辑 | 李四」：文章开头署名的几行，不是表格。
_BYLINE = re.compile(r"(?:文字?|图片?|作者|撰文|编辑|记者|采访|来源|题图|图源|封面|制图|设计|排版|校对|责编|监制|出品)")
# 数旁边的单位和一两个说明的字：「约1.33亿股」「850 - 900（崩盘）」。字再多的是名字：「拼多多3人团」「iPhone 17」。
_BESIDE = 4
_LETTER = re.compile(r"[^\W\d_]")
# 名字后面跟着编号：「理想 L7」「GLM 5.1」「GPT-4o」「沪深300」「极氪 001」。写着「约」「最高」的、写着哪国钱的是数。
_NAMED = re.compile(
    r"(?<![A-Za-z])(?!(?:RMB|CNY|USD|HKD|EUR|GBP|JPY|TWD|KRW)(?![A-Za-z]))"
    r"[A-Za-z]{1,8}[-. ]?\d+(?:\.\d+)?[A-Za-z]{0,2}\+?$"
    r"|^(?!约|近|超|大于|小于|不足|不到|最|累计|合计|同比|环比)[^\W\d_]{2,}(?:\d+| 0\d+)$")
_SHORTER = 0.7
# 表名不会比这长（按汉字算），再长的是正文的一段。
_TITLE = 40
# 只写着单位的一行：「单位：千元」「亿美元」。
_UNIT = re.compile(r"单位|^[\W\d_]*[百千万亿]*(?:美元|港元|日元|元|人民币)[\W\d_]*$")


@dataclass(frozen=True)
class Grid:
    """第 first 行到第 last 行（连它在内）是一张表。head 是第一行写着各列的名字。"""

    first: int
    last: int
    head: bool


def cells(line: str) -> tuple[str, ...]:
    """一行拆回几格，空着的格子也留位置。不是表格的行是空的。"""
    found = tuple(cell.strip() for cell in line.split("|"))
    return found if len(found) > 1 else ()


def grids(lines: Sequence[str]) -> list[Grid]:
    """几行里的表格：格数一样、连着至少两行。两行两格又一个数都没有的，分不清是不是表格，照原样摆。"""
    found = []
    first = 0
    while first < len(lines):
        rows = [cells(lines[first])]
        while rows[0] and first + len(rows) < len(lines) and len(cells(lines[first + len(rows)])) == len(rows[0]):
            rows.append(cells(lines[first + len(rows)]))
        if len(rows) > 1 and _is_grid(rows):
            found.append(Grid(first, first + len(rows) - 1, _headed(rows)))
        first += len(rows)
    return found


def titles(lines: Sequence[str], first: int) -> list[int]:
    """第 first 行起的表，表名在第几行：紧挨着的上面一行；那一行只写着单位的，再往上一行。图上的刻度跳过。"""
    found: list[int] = []
    for at in range(first - 1, max(first - 3, -1), -1):
        line = lines[at]
        if cells(line) or width(line) > _TITLE or line.endswith(("。", "；", "？", "！")):
            break
        if _LETTER.search(line):
            found.append(at)
            if not _UNIT.search(line):
                break
    return found[::-1]


def _is_grid(rows: Sequence[tuple[str, ...]]) -> bool:
    if all(_BYLINE.fullmatch(row[0]) for row in rows):
        return False
    filled = [row for row in rows[1:] if any(row[1:])]  # 只有行名、一个数都没认出来的图，排成表是空的
    if not filled:
        return False
    return len(rows) > 2 or len(rows[0]) > 2 or any(_DIGIT.search(cell) for row in rows for cell in row[1:])


def number(cell: str) -> bool:
    """这一格是一个数：「12% - 15%」「约1.33亿股」。哪一年、哪一季不算，名字里带着的编号也不算。"""
    rest = _PERIOD.sub("", cell)
    return _DIGIT.search(rest) is not None and len(_LETTER.findall(rest)) <= _BESIDE and not _NAMED.search(cell)


def width(cell: str) -> float:
    """摆出来多宽，按汉字算：英文字母、数字两个算一个。"""
    return sum(1 if letter > "\u2e7f" else 0.5 for letter in cell)


def worded(column: Sequence[str]) -> bool:
    """这一列多半写着字，不是数。"""
    filled = [cell for cell in column if cell]
    return sum(map(number, filled)) * 2 < len(filled)


def _headed(rows: Sequence[tuple[str, ...]]) -> bool:
    """第一行是列名：里面没有数（年份不算），下面有一列多半是数。写着字的表，列名比下面的格子短得多。"""
    head, body = rows[0], rows[1:]
    if any(map(number, head[1:])):
        return False
    if any(any(map(number, column)) and not worded(column) for column in list(zip(*body, strict=True))[1:]):
        return True
    long = sum(len(cell) for row in body for cell in row) / len(body)
    return len(head) > 2 and all(head[1:]) and sum(map(len, head)) < long * _SHORTER
