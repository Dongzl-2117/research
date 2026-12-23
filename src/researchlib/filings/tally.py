"""转完当场拿原件对一遍数：原件上的数有没有漏，转出来的数原件上有没有。

PDF 的转换是按每个字的位置拼行、拼表的；这里读 pypdfium2 自己排好的整页文字，走的是另一条路，拼错了两边对不上。
网页原件（美股）拿页面上从头到尾的字对。
只看带千分位、带小数点的和五位以上的数。短的到处都有，碰巧对上说明不了什么。
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from typing import NamedTuple

import pypdfium2 as pdfium

_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
_HALF = str.maketrans("０１２３４５６７８９，．", "0123456789,.")


class Tally(NamedTuple):
    total: int  # 原件上有几个数
    lost: int   # 其中没转出来的。画在图上的字本来就不收，也算在里面
    wrong: int  # 转出来了、原件那几页上找不到的


def figures(text: str) -> list[str]:
    found = (number.strip(",") for number in _NUMBER.findall(text.translate(_HALF)))
    return [number for number in found if "," in number or "." in number or len(number) >= 5]


def _squeeze(text: str) -> str:
    """格子里折成两行的数，原件上是两截：去掉空白再找。"""
    return re.sub(r"\s+", "", text.translate(_HALF))


def _text_of(block) -> str:
    cells = [cell or "" for row in block.table.rows for cell in row] if block.table else []
    return "\n".join([block.text or "", *cells])


def pages_of(source, filing) -> dict[int, str]:
    """PDF 每一页的字。"""
    skipped = {*filing.garbled_pages, *filing.blank_pages, *filing.figure_pages}
    raw: dict[int, str] = {}
    pdf = pdfium.PdfDocument(source)
    try:
        for index in range(len(pdf)):
            if index + 1 not in skipped:
                raw[index + 1] = pdf[index].get_textpage().get_text_range()
    finally:
        pdf.close()
    return raw


def tally(source, filing) -> Tally:
    """source 是 PDF 的路径或 bytes，网页原件是 {第几页: 字}；filing 是转出来的（还没挑章节）。"""
    raw = source if isinstance(source, dict) else pages_of(source, filing)
    squeezed = {page: _squeeze(text) for page, text in raw.items()}
    on: dict[int, list[str]] = defaultdict(list)
    wrong = 0
    for block in filing.blocks:
        text, last = _text_of(block), max(block.page, block.last_page or 0)
        near = "\n".join(squeezed.get(page, "") for page in range(block.page - 1, last + 2))
        wrong += sum(number not in near for number in figures(text))
        for page in range(block.page, last + 1):
            on[page].append(_squeeze(text))
    counted = {page: figures(text) for page, text in raw.items()}
    everywhere = Counter(number for numbers in counted.values() for number in set(numbers))
    total = lost = 0
    for page, numbers in counted.items():
        near = "\n".join(text for other in range(page - 2, page + 3) for text in on[other])
        for number in numbers:
            if everywhere[number] < max(4, 0.5 * len(raw)):  # 页眉上的股票代码每页都有，转的时候去掉了
                total += 1
                lost += number not in near
    return Tally(total, lost, wrong)
