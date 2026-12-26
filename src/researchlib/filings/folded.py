"""财报里没放进正文的章节：折起来放在原位。

正文（``articles.body_md``）只留讲经营的几章和要紧的报表附注，搜索、问库、公司页读的是它，把企业管治、会计政策也塞进去
只会冲淡。要读整份财报的人还得看得到其余的：没留下的按位置分成一处一处，存在 ``filing_folds``，阅读页上一处一行，
放在原来的地方，点开才取。不切段，不进搜索。
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from itertools import groupby

from researchlib.filings.article import parse
from researchlib.filings.pdf import Block

SINCE = 14  # 从转换第几版起存着这些；更早转的，页面上还照旧写「只留经营和财务部分」


@dataclass(frozen=True, slots=True)
class Fold:
    """折起来的一处。"""

    after: int  # 接在正文第几块后面：标题、段落、表各算一块，页码不算
    first_page: int
    last_page: int
    titles: tuple[tuple[int, int, str], ...]  # 最上面一级的几节：``parse(body_md)`` 的第几块，第几级，名字
    size: int  # 多少字
    body_md: str


# 没有标题、又只有这么几个字的不列：「第一季度财务会计报告未经审计。」「附注中报表的单位为：千元」
_FEW = 40
_SHORT = 400  # 一章不到这么多字的，和挨着的、也这么短的并成一处


def folds(
    blocks: Sequence[Block], tidy: Callable[[list[Block]], list[Block]], write: Callable[[list[Block]], str],
) -> tuple[Fold, ...]:
    """整份的块（没留下的 ``left``）→ 折起来的几处。tidy、write 用挑章节那一边的（港股 A 股和美股各有一套）。"""
    found: list[Fold] = []
    after = 0
    for left, run in groupby(blocks, key=lambda block: block.left):
        if not left:
            after += sum(1 for _block in run)
            continue
        found += [fold for part in _together(_apart(run)) if (fold := _fold(after, tidy(part), write))]
    return tuple(found)


_CHAPTER = 2  # 标题从第 2 级排起，这一级是章


def _apart(run) -> list[list[Block]]:
    """挨着的一串，一章一处；碰到更高一级的标题也另起一处：前面几节还归上一章，后面是新的一章。"""
    out: list[list[Block]] = [[]]
    home = 0  # 这一处最上面的标题是第几级
    for block in run:
        if block.kind == "h" and (not home or block.level < home or block.level <= _CHAPTER):
            home = block.level
            if out[-1]:
                out.append([])
        out[-1].append(block)
    return out


def _together(parts: list[list[Block]]) -> list[list[Block]]:
    """挨着的几章都只有一两句话的（「Item 4. Mine Safety Disclosures」底下一句「Not applicable.」）并成一处。"""
    out: list[list[Block]] = []
    above = 0  # 上一章只有一两句的，它的标题是第几级
    for part in parts:
        level = part[0].level if part[0].kind == "h" and _said(part) < _SHORT else 0
        if level and level == above:
            out[-1] = [*out[-1], *part]
        else:
            out.append(part)
        above = level
    return out


def _said(blocks: Sequence[Block]) -> int:
    return sum(_size(block) for block in blocks if block.kind != "h")


def _fold(after: int, blocks: list[Block], write: Callable[[list[Block]], str]) -> Fold | None:
    said = [block for block in blocks if block.kind != "h"]
    size = _said(blocks)
    if not said or len(said) == len(blocks) and size < _FEW:
        return None
    body = write(blocks)
    heads = [(at, part.level, part.text) for at, part in enumerate(parse(body)) if part.kind == "h"]
    top = min((level for _at, level, _text in heads), default=0)
    return Fold(after, blocks[0].page, max(block.last_page or block.page for block in blocks),
                tuple(head for head in heads if head[1] == top), size, body)


def _size(block: Block) -> int:
    if block.kind == "t":
        return sum(len(cell) for row in block.table.rows for cell in row)
    return len(block.text)
