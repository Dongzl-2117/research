"""转完当场拿原件对一遍数：原件上的数有没有漏，转出来的数原件上有没有。

PDF 的转换是按每个字的位置拼行、拼表的；这里读 pypdfium2 自己排好的整页文字，走的是另一条路，拼错了两边对不上。
网页原件（美股）拿页面上从头到尾的字对。
只看带千分位、带小数点的和五位以上的数。短的到处都有，碰巧对上说明不了什么。
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from typing import NamedTuple

from researchlib.filings.pdf import open_pdf

_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
_HALF = str.maketrans("０１２３４５６７８９，．", "0123456789,.")
# 数后面的注号，转出来写成「263.5⁴」，原件的字里是连着的「263.54」。
_MARKS = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789")


class Tally(NamedTuple):
    total: int      # 原件上有几个数
    lost: int       # 其中没转出来的
    wrong: int      # 转出来了、原件那几页上找不到的
    drawn: int = 0  # 画在柱状图、折线图上的刻度和标注，本来就不收，不算漏


def figures(text: str) -> list[str]:
    found = (number.strip(",") for number in _NUMBER.findall(text.translate(_HALF)))
    return [number for number in found if "," in number or "." in number or len(number) >= 5]


# 横着印的页，pypdfium2 把千分位和小数点排到数的后面：「4 695 ,」「0 48 .」。
_SLID = re.compile(r"(?<!\d)\d{1,3}(?: \d{3})++(?: ,)++|(?<!\d)\d++ \d++ \.")


def _put_back(slid: re.Match) -> str:
    parts = slid[0].split(" ")
    digits = [part for part in parts if part.isdigit()]
    marks = [part for part in parts if not part.isdigit()]
    if len(marks) != len(digits) - 1:
        return slid[0]
    return digits[0] + "".join(mark + more for mark, more in zip(marks, digits[1:], strict=True))


def set_right(text: str) -> str:
    """横着印的页，把排到后面的千分位和小数点放回数里。"""
    return _SLID.sub(_put_back, text)


def _squeeze(text: str) -> str:
    """格子里折成两行的数，原件上是两截：去掉空白再找。"""
    return re.sub(r"\s+", "", text.translate(_HALF))


def _text_of(block) -> str:
    cells = [cell or "" for row in block.table.rows for cell in row] if block.table else []
    return "\n".join([block.text or "", *cells])


def _cut_by_the_page(number: str, squeezed: dict[int, str], first: int, last: int) -> bool:
    """一行被翻页切成两半的数（「16,608,85」和「6,283.14」），转的时候接上了：两半各在相邻的两页上。
    后一半只剩一个数字的，得是角分的末一位（「38,993,987.8」和「7」）。"""
    end = len(number) - (0 if re.search(r"\.\d\d$", number) else 1)
    return any(number[:at] in squeezed.get(page, "") and number[at:] in squeezed.get(page + 1, "")
               for page in range(first, last) for at in range(2, end))


def pages_of(source, filing) -> dict[int, str]:
    """PDF 每一页的字。"""
    skipped = {*filing.garbled_pages, *filing.blank_pages}
    raw: dict[int, str] = {}
    pdf = open_pdf(source)
    try:
        for index in range(len(pdf)):
            if index + 1 not in skipped:
                raw[index + 1] = set_right(pdf[index].get_textpage().get_text_range())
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
        wrong += sum(number not in near and not _cut_by_the_page(number, squeezed, block.page, last)
                     for number in figures(text))
        said = _squeeze(text)
        for page in range(block.page, last + 1):
            on[page] += [said, said.translate(_MARKS)]
    # 整页是图的只收印得大的几句，别的数本来就不收：这几页只用来核收了的对不对
    counted = {page: figures(text) for page, text in raw.items() if page not in filing.figure_pages}
    everywhere = Counter(number for numbers in counted.values() for number in set(numbers))
    total = lost = drawn = 0
    for page, numbers in counted.items():
        near = "\n".join(text for other in range(page - 2, page + 3) for text in on[other])
        charts = Counter(figures("\n".join(filing.drawn.get(page, ()))))
        for number in numbers:
            if everywhere[number] >= max(4, 0.5 * len(counted)):  # 页眉上的股票代码每页都有，转的时候去掉了
                continue
            total += 1
            if number in near:
                continue
            if charts[number]:
                charts[number] -= 1
                drawn += 1
            else:
                lost += 1
    return Tally(total, lost, wrong, drawn)
