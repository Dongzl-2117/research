"""标题谁管谁。

转换时一行一行地看，只认得出它是不是标题（``pdf.heading_level``）。分级要把整份的标题放在一起比：港股公告的章、节、
小节常常只差一两个字号，或者一样大、小一级的印成斜体，单看一行看不出哪个是章。

- 印得大的管小的；一样大的，粗的管细的，正的管斜的，深色管浅色。原件上总是反过来紧挨着的，照原件的。
- 编号接着往下数的平级，中间没编号的归前一条管。
- 印得一模一样的看名字和位置：「2026年第三季度与2025年第三季度比较」管着后面的「收入」「销售成本」；「近期发展」
  下面一个字没有、紧跟着「交付量更新」，它管着后面几条，到下一个自成一节的（「业务展望」）为止。
- 报表的名字不归前面那一节管，除非上面就是「财务资料」。封面上的公司名、「……公布第三季度业绩」不管后面的章。
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, replace
from itertools import pairwise

from researchlib.filings.folded import folds
from researchlib.filings.pdf import Block, Filing, Look
from researchlib.filings.select import (
    RANK,
    STATEMENT,
    Picked,
    article_md,
    choose,
    in_plain_chinese,
    notes_ready,
    style_of,
    tidy,
    title_only,
    with_page_units,
)

_SAME_SIZE = 1.035  # 字号差这么多以内算一样大：同一级标题，有的排版写 11.9，有的写 12
_GIANT = 60  # 占满页首的大字（安踏每个品牌的头一页），字数多的缩得小一点，都算一样大
_DEEPEST = 5

_PERIOD = r"(?:(?:19|20)\d\d年?|第[一二三四1-4]季度?|\d{1,2}月份?|上半年|下半年|中期|全年|季度)"
# 单独成一章的名字。字号比别的章小一点（李宁的「财务回顾」），也是一章。
_CHAPTER = re.compile(
    rf"(?:{_PERIOD})*(?:(?:财务|业绩|业务|经营|经营业绩|财务业绩|经营情况)(?:摘要|概要|概览|概况)|摘要|(?:管理层)?之?讨论[及与和]分析"
    r"|(?:业务|财务|市场|经营|营运|业绩)(?:回顾|检讨)(?:[及与和]展望)?|(?:业务|前景|未来|业绩)?展望|前景|(?:财务|其他|补充)资料"
    r"|(?:主席|董事长)(?:报告书?|致辞)|企业管治(?:报告)?|[^，。]{0,16}财务(?:报表|资料|报告)的?附注)")
# 自成一节，不会是别的节里的一小条：新闻稿式的公告家家都有这几节，或者名字里写着是哪一期的。
_SECTION = re.compile(
    rf"{_PERIOD}.*(?:业绩|摘要|概要|概览|比较|亮点|要点|财务|营运|运营|经营)"
    r"|(?:业务|业绩|前景|未来)(?:展望|前瞻)|^展望$|近期发展|^(?:业务|经营|营运|运营|财务)(?:亮点|要点|摘要|概要)"
    r"|(?:管理层|首席(?:执行官|财务官)).{0,16}(?:评[语论]|寄语|致辞|发言)|^(?:使用)?非.{0,10}会计(?:准则|原则)"
    r"|流动(?:资金|性)[及与和].{0,4}(?:财务|资本|资源)|^(?:股份|股票)(?:回购|购回)(?:计划)?$|^资产负债表$|投资者查询"
    r"|其他(?:财务)?(?:信息|资料)|[购买].{0,12}证券|(?:季度|中期|末期)?股[利息]$|报告期间?后|结算日后|雇员|员工|人力资源"
    r"|外汇风险|资产抵押|抵押资产|或[有然]负债|重大(?:投资|收购)|所持投资|资本(?:承担|承诺)|补充.{0,6}(?:资料|信息)"
    r"|附注$|对账|调节表?")
# 利润表、现金流量表上的一项：比较两期业绩的那一节里，一项一小条。
_LINE = re.compile(
    r"[^，。]{0,44}?(?:收入|收益|成本|毛利率?|开支|费用|支出|溢利率?|利润率?|亏损|盈利|EBITDA|EBITA|拨备|变动|损益|收支|抵免|税项?|净额|现金流)"
    r"(?:净额|总额)?(?:[(（][^)）]*[)）])?(?:净额|总额)?")
_REVIEW = re.compile(r"讨论[及与和]分析|(?:业务|财务|市场|经营|营运|业绩)(?:回顾|检讨)")
# 各占一章，谁也不管谁。「主席报告」印得比「管理层讨论及分析」大，也管不到它
_TOP = re.compile(
    r"(?:管理层)?之?讨论[及与和]分析|(?:主席|董事长)(?:报告书?|致辞)|企业管治(?:报告)?|(?:财务|其他)资料|.*附注(?:[（(].*)?")
_NOTES = re.compile(r".*附注(?:[（(].*)?")
# 公告里写在附注后面、照上市规则要讲的几件事。附注里不会有，印得又和附注的小标题一样大：到这里附注就完了
_PAST_NOTES = re.compile(
    r"流动(?:资金|性)[及与和].{0,4}(?:财务|资本|资源)|[购买].{0,12}证券|(?:审阅|审核|审计|审计与风险管理)委员会|(?:审阅|审核).{0,10}业绩"
    r"|企业管治|遵守.{0,16}守则|薪酬政策|雇员[及与和]|(?:刊发|登载|公布).{0,20}(?:业绩|报告)|暂停办理.{0,6}登记|股东(?:周年)?大会|充足公众持股")
_FINANCIALS = re.compile(r"(?:财务(?:资料|报表|报告)|(?:中期|全年|年度|集团)业绩)$")
_ANNOUNCES = re.compile(
    r"业绩(?:公[布告]|报告)|(?:公布|发布|宣布).{0,40}(?:业绩|财务)|财务业绩(?:报告|公告)?$"
    r"|(?:季度|中期|年度)报告(?:[（(][^）)]*[）)])?$|^附[表件录][一二三四五六七八九十]?$|(?:公司|集团|Inc\.?|Limited|Ltd\.?|科技)$|^\d{4}年(?:中期|全年|年度|首3季度)业绩$")
_CODE = re.compile(
    r"股份代号|^承董事会命|^(?:[\u4e00-\u9fff]{2,6}[，,])?\d{4}年\d{1,2}月(?:\d{1,2}日)?$|^中国[^\w]{1,3}[\u4e00-\u9fff]{2,3}市?$"
    r"|^[^，。－–—]{0,24}(?:有限公司|Limited|Inc\.?|Ltd\.?)$"  # 「联营公司投资－Amer Sports, Inc.」是小标题
    r"|^(?:www|ir)\.[\w.-]+$|^\d{4,5}[（(].*[及和与、]$", re.IGNORECASE)
_ROLE = re.compile(
    r"(?:(?:董事会|执行|联席|独立|非|副|代|兼任?|及|与|、|\s)*+"
    r"(?:董事长|主席|董事|行政总裁|总裁|首席[^，。\s]{2,6}官|(?:公司|董事会)?秘书))++")
_PERSON = re.compile(r"(?:.*(?:公司|集团))?([\u4e00-\u9fff]{2,4})")


@dataclass
class _Head:
    at: int  # 第几块
    text: str
    page: int
    look: Look
    style: str
    number: int
    name: str  # 去掉编号、空格和「（续）」
    beside: bool  # 下面一个字没有，紧跟着下一个标题
    rank: int = 0  # 印得多大，0 最大
    until: int = -1  # 带编号的：同一串编号的下一条是第几个标题
    cover: bool = False  # 封面上的
    local: bool = False  # 只在这一页上有印成这样的，又不是章名：宣传页上的大字，管不到后面几页
    owner: bool = False  # 和后面几条印得一样，管着它们
    lines: bool = False  # 管着的是报表上的一项一项
    statement: bool = False  # 一张报表的名字
    caption: bool = False  # 下面只有一张表：表名，管不到后面一样大的
    depth: int = 0  # 目录页上写着的：1 是章，2 是章底下的一节
    outer: bool = False  # 公告里夹着一整本年报的，年报后面又回到公告自己的话
    above: tuple[_Head, ...] = ()

    @property
    def plain(self) -> bool:
        return self.style == "plain"


@dataclass(frozen=True)
class Entry:
    """目录页上的一条。"""

    name: str
    page: int  # 印着的页码，0 是没写
    depth: int  # 1 是章，2 是章底下的一节（前面印着一道横线）


_LISTING = re.compile(r"目[录次]")
_ENTRY = re.compile(
    r"(?:^|(?<=[^\d\s]))(\d{1,3})(?:\s+|\s*(?=[–—－-]))([–—－-]?)\s*(.+?)(?=\d{1,3}(?:\s+\S|\s*[–—－-])|$)")
_ENTRY_BEFORE = re.compile(r"([–—－-]?)\s*(\S.*?)[\s.．…·]+(\d{1,3})$")


def listing(blocks: Sequence[Block]) -> tuple[list[Entry], int]:
    """目录页上写的章名和页码：「2 公司简介」「管理层讨论与分析」「18 – 战略」，和目录在第几页。没有就是空的。"""
    page = next((b.page for b in blocks if b.kind == "h" and _LISTING.fullmatch(title_only(b.text))), 0)
    if not page:
        return [], 0
    out: list[Entry] = []
    for block in blocks:
        if block.page != page or block.kind == "t" or _LISTING.fullmatch(title_only(block.text)):
            continue
        text = block.text.strip()
        found = [(int(number), dash, name) for number, dash, name in _ENTRY.findall(text)] or [
            (int(number), dash, name) for dash, name, number in _ENTRY_BEFORE.findall(text)] or [(0, "", text)]
        for number, dash, name in found:
            style, _, title = style_of(name)  # 「第三章 管理层讨论与分析」「3.1 总体经营情况分析」
            if len(name) <= 30:
                out.append(Entry(title_only(title), number, 2 if dash or style == "n.n" else 1))
    return (out, page) if sum(entry.page > 0 for entry in out) >= 5 else ([], page)


def ranked(blocks: list[Block], entries: Sequence[Entry] = ()) -> list[Block]:
    """照谁管谁重写每个标题的级（2 到 6）。落款里的人名不算标题；翻页以后又印一遍的章名不再写一遍；
    下面什么也没有的，是印在图片上的字，照一段话写。"""
    blocks = _without_running(_signatures(blocks))
    heads = _read(blocks)
    if len(heads) < 2:
        return blocks
    _set_letters(heads)
    _set_ranks(heads)
    _set_depths(heads, entries)
    _set_outer(heads)
    _set_series(heads)
    _set_owners(heads)
    levels: dict[int, int] = {}
    again: set[int] = set()
    stack: list[_Head] = []
    for index, head in enumerate(heads):
        if same := _printed_again(stack, head):  # 还是那一条，写到这一页来了；下一条接着它数
            same.page, head.above = head.page, same.above
            again.add(head.at)
            continue
        stack = _over(stack, head, index, heads)
        head.above = tuple(stack)
        stack.append(head)
        levels[head.at] = len(stack)
    for head in heads:
        if head.at in levels and head.plain and not (head.cover or head.depth) and (
                levels.get(head.at + 1, math.inf) <= levels[head.at]) and not (
                _known(head.text) or _ANNOUNCES.search(head.name)):
            del levels[head.at]
            under = blocks[head.at].leads
            if under and (head.at + 1 == len(blocks) or blocks[head.at + 1].text != under):
                again.add(head.at)  # 「工程物资」底下只有一条「（5）工程物资情况　√不适用」，那一条已经去掉了
            else:
                blocks[head.at] = replace(blocks[head.at], kind="p", level=0)
    for at, depth in levels.items():
        if depth >= _DEEPEST and levels.get(at + 1, 0) > depth:  # 再往下没有更小的级了，写成一样大；它底下有东西
            blocks[at] = replace(blocks[at], leads=blocks[at + 1].text)
    return [replace(block, level=min(levels[at], _DEEPEST) + 1) if at in levels else block
            for at, block in enumerate(blocks) if at not in again]


def _without_running(blocks: list[Block]) -> list[Block]:
    """隔一页就在页首印一遍的章名、节名：只留头一个。「管理层讨论与分析联席首席执行官战略回顾」是两个标题连着写的，
    一个也不留。隔得远的（两次比较里都有的「收入」正好都在页首）、写着「（续）」的不算。"""
    tops: dict[tuple[str, float], list[int]] = {}
    names = set()
    for at, block in enumerate(blocks):
        if block.kind != "h":
            continue
        name = re.sub(r"\s", "", block.text)
        if style_of(block.text)[0] == "plain" and (at == 0 or blocks[at - 1].page < block.page):
            tops.setdefault((name, block.look.em if block.look else 0), []).append(at)
        else:
            names.add(name)
    names |= {name for name, _ in tops}
    gone: set[int] = set()
    for (name, _), found in tops.items():
        close = [b for a, b in pairwise(found) if blocks[b].page - blocks[a].page <= 2]
        if any(name[:k] in names and name[k:] in names for k in range(4, len(name) - 3)):
            gone.update(found)
        elif len(close) >= 2:
            gone.update(close)
    return [block for at, block in enumerate(blocks) if at not in gone]


def _printed_again(stack: Sequence[_Head], head: _Head) -> _Head | None:
    """还在这一章里，翻过一页，页首又印了一遍章名；还在这一条里，又印了一遍「(b) 分部报告（续）」。返回原来那一条。"""
    if _PRINTED_AGAIN.search(head.text):
        return next((up for up in reversed(stack) if (up.name, up.style, up.number) == (
            head.name, head.style, head.number)), None)
    return next((up for up in stack if up.plain and up.name == head.name and up.page < head.page and (
        up.rank <= head.rank)), None) if head.plain and title_only(head.text) == re.sub(r"\s", "", head.text) else None


_PRINTED_AGAIN = re.compile(r"[（(]\s?[续續]\s?[）)]$")


def _tinted(blocks: list[Block]) -> list[Block]:
    """没加粗、可印成这一页的标题那种颜色的一行（安踏附注里的「(a) 信贷风险」），也是小标题。

    没编号的，底下得有一段话或者一张表，不收日期、百分数和括起来的（「（2023年修订版）」）。
    """
    letters: Counter[int] = Counter()
    inks: dict[int, set[int]] = {}
    for block in blocks:
        if block.kind == "p" and block.look:
            letters[block.look.ink] += len(block.text)
        elif block.kind == "h" and block.look and _light(block.look.ink):
            inks.setdefault(block.page, set()).add(block.look.ink)
    usual = letters.most_common(1)[0][0] if letters else 0
    out = list(blocks)
    for at, block in enumerate(blocks):
        text = block.text.strip()
        if (block.kind != "p" or not block.look or block.look.ink == usual or block.small
                or block.look.ink not in inks.get(block.page, ()) or not 2 <= len(text) <= 40
                or re.search(r"[。；;，,、：:]$|\s{2}", text) or len(re.sub(r"[\W\d_]", "", text)) < 2):
            continue
        below = blocks[at + 1] if at + 1 < len(blocks) else None
        told = below is not None and (below.kind == "t" or below.kind == "p" and len(below.text) >= 40)
        if style_of(text)[0] != "plain" or told and not re.search(r"[\d%％）)]$|\d日", text):
            out[at] = replace(block, kind="h", level=5)
    return out


def _read(blocks: Sequence[Block]) -> list[_Head]:
    heads = []
    for at, block in enumerate(blocks):
        if block.kind != "h":
            continue
        style, number, title = _counted(block.text)
        below = blocks[at + 1] if at + 1 < len(blocks) else None
        beside = below is not None and below.kind == "h" and below.text == block.leads
        look = block.look or Look(10, block.bold, False, 0, False)
        name = title_only(title)
        # 新闻稿里讲现金的那一小节也叫「资产负债表」，下面是一段话
        statement = style == "plain" and bool(STATEMENT.search(name)) and (
            name != "资产负债表" or below is not None and below.kind == "t")
        heads.append(_Head(at, block.text, block.page, look, style, number, name, beside, statement=statement,
                           caption=style == "plain" and _only_a_table(blocks, at)))
    return heads


def _only_a_table(blocks: Sequence[Block], at: int) -> bool:
    """标题下面就一张表，连同表底下几行小字，再下来是另一个标题。"""
    below = [block for block in blocks[at + 1:at + 12]]
    end = next((k for k, block in enumerate(below) if block.kind == "h"), 0)
    tables = [block for block in below[:end] if block.kind == "t"]
    return len(tables) == 1 and all(block is tables[0] or block.look and blocks[at].look and (
        block.look.em < 0.8 * blocks[at].look.em) for block in below[:end])


# ---- 印得多大 ----------------------------------------------------------------------------------


def _set_ranks(heads: list[_Head]) -> None:
    """按样子排先后，写进 rank。"""
    sizes: list[float] = []
    for head in heads:
        if head.look.em > _GIANT:
            head.look = head.look._replace(em=_GIANT)
    for em in sorted({head.look.em for head in heads}, reverse=True):
        if not sizes or sizes[-1] > em * _SAME_SIZE:
            sizes.append(em)
    looks: dict[int, tuple[int, bool, bool, float, int]] = {}
    for head in heads:
        size = next(at for at, em in enumerate(sizes) if em <= head.look.em * _SAME_SIZE)
        dark = _light(head.look.ink)
        # 彩色的标题里，中文配粗的字库、英文和编号配细的，看着一样粗
        bold = head.look.bold or dark > 0.05
        looks[head.at] = (size, not bold, head.look.slant, round(dark, 1), head.look.ink if dark else 0)
    _join_rare(heads, looks, sizes)
    _join_inks(heads, looks)
    order = sorted(set(looks.values()))
    beside: Counter = Counter()
    for head, below in zip(heads, heads[1:], strict=False):
        if head.beside:
            beside[looks[head.at], looks[below.at]] += 1
    for at in range(1, len(order)):  # 一样大的，原件上总是哪个紧跟在哪个下面
        for k in range(at, 0, -1):
            a, b = order[k - 1], order[k]
            if a[0] != b[0] or beside[b, a] <= beside[a, b]:
                break
            order[k - 1], order[k] = b, a
    for head in heads:
        head.rank = order.index(looks[head.at])
    pages: dict[int, set[int]] = {}
    for head in heads:
        pages.setdefault(head.rank, set()).add(head.page)
    for head in heads:
        head.local = len(pages[head.rank]) == 1 and head.plain and not _CHAPTER.fullmatch(head.name)
    before = None
    for head in heads:  # 封面上的几行（「……全年业绩公告」「建议派发末期股息」），后面才是正文
        head.cover = head.page <= 3 and head.plain and (bool(_ANNOUNCES.search(head.name)) or (
            before is not None and before.beside and head.page == 1 and head.rank <= before.rank))
        if not head.cover:
            break
        before = head


def _join_rare(heads: list[_Head], looks: dict[int, tuple], sizes: list[float]) -> None:
    """只有一两个标题印成这样、又有一批只比它小半号大半号的：是排版时没对齐，算那一批的。"""
    times = Counter(looks.values())
    for head in heads:
        look = looks[head.at]
        if times[look] > 2 or _CHAPTER.fullmatch(head.name) or _ANNOUNCES.search(head.name):
            continue
        near = [other for other, count in times.items() if count >= 4 and other[1:] == look[1:]
                and max(sizes[other[0]], sizes[look[0]]) <= 1.1 * min(sizes[other[0]], sizes[look[0]])]
        if near:
            looks[head.at] = min(near, key=lambda other: abs(sizes[other[0]] - sizes[look[0]]))


def _join_inks(heads: list[_Head], looks: dict[int, tuple]) -> None:
    """只有颜色不一样、又从来不在一页上的，算一级：年报一章换一种主题色。"""
    pages: dict[tuple, set[int]] = {}
    times = Counter(looks.values())
    for head in heads:
        pages.setdefault(looks[head.at], set()).add(head.page)
    same: dict[tuple, tuple] = {}
    for look, _ in times.most_common():
        for other in same.values():
            if other[:3] == look[:3] and not pages[other] & pages[look]:
                same[look] = other
                pages[other] = pages[other] | pages[look]
                break
        else:
            same[look] = look
    for at, look in looks.items():
        looks[at] = same[look]


def _light(ink: int) -> float:
    """颜色有多浅，黑是 0，白是 1。"""
    red, green, blue = ink >> 16, ink >> 8 & 255, ink & 255
    return 0 if max(red, green, blue) - min(red, green, blue) < 24 and red < 90 else (
        0.3 * red + 0.59 * green + 0.11 * blue) / 255


def _set_depths(heads: list[_Head], entries: Sequence[Entry]) -> None:
    """目录页上写着的章，在正文里是哪一个标题：印着的页码和第几页总差那么多，名字又一样。"""
    pages: dict[str, list[_Head]] = {}
    for head in heads:
        if head.plain:
            pages.setdefault(head.name, []).append(head)
    apart = Counter(head.page - entry.page for entry in entries if entry.page for head in pages.get(entry.name, ()))
    if not apart:
        return
    shift, _ = apart.most_common(1)[0]
    after = 0
    for entry in entries:
        found = [head for head in pages.get(entry.name, ()) if head.page >= after and (
            not entry.page or head.page == entry.page + shift)]
        if found:
            head = min(found, key=lambda h: (h.rank, h.at) if entry.page else (h.page, h.rank))
            head.depth, after = entry.depth, head.page


def _set_outer(heads: list[_Head]) -> None:
    """公告里夹着一整本年报（安踏）：年报有自己的目录，最后一页又是公告的话，标题和目录前面那几条印得一样。"""
    listed = [head for head in heads if head.depth]
    if not listed:
        return
    before = {head.look for head in heads if head.page < listed[0].page} - {head.look for head in listed}
    for head in heads:
        head.outer = head.page > listed[-1].page and head.look in before


# ---- 编号 --------------------------------------------------------------------------------------


_ROMAN = {"i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5, "vi": 6, "vii": 7, "viii": 8, "ix": 9, "x": 10}
_RANK = RANK | {"(i)": RANK["(a)"] + 1}


def _counted(text: str) -> tuple[str, int, str]:
    """(写法, 数到几, 去掉编号的标题)。「(ii)」是「(b)」底下一级，数到 2。"""
    style, number, title = style_of(text)
    if style != "(a)":
        return style, number, title
    mark = re.sub(r"[^a-z]", "", re.split(r"[)）]", text.lower())[0])
    if mark in _ROMAN:
        return "(i)", _ROMAN[mark], title
    return style, ord(mark) - ord("a") + 1 if len(mark) == 1 else 0, title


_LETTERED = re.compile(r"[（(]\s?([A-Za-z]{1,4})\s?[)）]")


def _set_letters(heads: list[_Head]) -> None:
    """「(h)」后面的「(i)」、「(W)」后面的「(X)」是接着往下数的字母，不是罗马数字：前一条是它前一个字母，
    后一条又不是「(ii)」「(XI)」。大写、小写的各数各的。"""
    marked = [(head, found[1]) for head in heads if (found := _LETTERED.match(head.text))]
    for big in (True, False):
        same = [(head, mark) for head, mark in marked if mark.isupper() == big]
        for at, (head, mark) in enumerate(same):
            low = mark.lower()
            if low not in ("i", "v", "x"):
                continue
            before, said = same[at - 1] if at else (None, "")
            after = next((other for _, other in same[at + 1:] if other != mark), "").lower()
            if said.lower() == chr(ord(low) - 1) and after != {"i": "ii", "v": "vi", "x": "xi"}[low] or (
                    said == mark and before.style == "(a)" and before.name == head.name):  # 「(i) 股份奖励计划（续）」
                head.style, head.number = "(a)", ord(low) - ord("a") + 1


def _series(head: _Head) -> tuple[str, str, int]:
    """哪一串编号：「3.11.5」是「3.11」底下的；写法一样、印得不一样大的，是两串。"""
    above = re.match(r"[\d.]+", head.text)[0].strip(".").rpartition(".")[0] if head.style == "n.n" else ""
    return head.style, above, head.rank


def _set_series(heads: list[_Head]) -> None:
    """同一串编号的下一条在哪儿。中间隔着一章的（又从头数起）不算。"""
    last: dict[tuple[str, str, int], int] = {}
    for index, head in enumerate(heads):
        if head.plain or not head.number:
            if head.plain and _CHAPTER.fullmatch(head.name):
                last = {}
            continue
        key = _series(head)
        before = last.get(key)
        if before is not None and heads[before].number < head.number <= heads[before].number + 2:
            heads[before].until = index
        last = {other: at for other, at in last.items() if _RANK[other[0]] <= _RANK[key[0]]} | {key: index}


# ---- 印得一样的 --------------------------------------------------------------------------------


def _shared(heads: Sequence[_Head], times: Counter) -> set[int]:
    """每一块底下都有的小标题（「零售　收入　利润率　物流　收入　利润率」里的「收入」）在第几个：
    同一章里又写了一遍，两遍中间隔着另一个只写了一回的。"""
    out: set[int] = set()
    open_: list[tuple[int, dict[str, int], list[int]]] = []  # 每一级：级，名字上一回在第几个，只写了一回的在第几个
    for at, head in enumerate(heads):
        while open_ and open_[-1][0] > head.rank:
            open_.pop()
        if not open_ or open_[-1][0] != head.rank:
            open_.append((head.rank, {}, []))
        if not head.plain:
            continue
        _, last, once = open_[-1]
        if times[head.name] == 1:
            once.append(at)
        elif (before := last.get(head.name)) is not None and once and once[-1] > before:
            out |= {before, at}
        last[head.name] = at
    return out


def _set_owners(heads: list[_Head]) -> None:
    """印得一样的几个标题里，哪几个管着后面的。"""
    times = Counter(head.name for head in heads if head.plain)
    shared = _shared(heads, times)
    alone = [head.beside and not (below.beside and below.rank == head.rank)  # 接连三行大字，是图片上的一句话
             for head, below in zip(heads, heads[1:], strict=False)]
    for at, (head, below) in enumerate(zip(heads, heads[1:], strict=False)):
        if not (head.plain and below.plain and head.rank == below.rank) or head.cover or head.statement or (
                below.statement or _SECTION.search(below.name)):
            continue
        dated = _LINE.fullmatch(below.name) and _SECTION.search(head.name) and re.match(_PERIOD, head.name)
        beside = alone[at] and not (at and heads[at - 1].beside and heads[at - 1].rank == head.rank)
        over = at + 1 in shared and times[head.name] == 1 and not _LINE.fullmatch(head.name)
        head.owner, head.lines = bool(beside or dated or over), not beside and bool(dated)


def _member(up: _Head, head: _Head) -> bool:
    """印得和 up 一样的 head，归不归它管。"""
    if not up.owner or head.owner or head.statement:
        return False
    if _LINE.fullmatch(head.name):
        return True
    return not up.lines and not _SECTION.search(head.name) and not _CHAPTER.fullmatch(head.name)


# ---- 谁管谁 ------------------------------------------------------------------------------------


def _over(stack: list[_Head], head: _Head, index: int, heads: list[_Head]) -> list[_Head]:
    """这个标题上面有哪几级。"""
    if head.style == "chapter" or head.outer:
        return []
    if head.number:  # 接着前面那一条往下数的，和它平级
        before = next((other for other in reversed(heads[:index]) if other.until == index), None) or next(
            (up for up in reversed(stack) if up.number < head.number and _series(up) == _series(head)), None)
        if before is not None:
            return list(before.above)
    stack = list(stack)
    if head.depth:
        return stack[:1] if head.depth == 2 and stack and stack[0].depth == 1 else []
    while stack and not _holds(stack[-1], head, index, heads) and (not stack[-1].depth or head.statement):
        stack.pop()
    return stack


def _holds(up: _Head, head: _Head, index: int, heads: list[_Head]) -> bool:
    if up.cover or up.statement or up.local and head.page > up.page + 1 or (
            up.caption and up.look.em <= 1.1 * head.look.em and not _CHAPTER.fullmatch(up.name)) or (
            up.look.em >= _GIANT and head.page > up.page) or (
            _TOP.fullmatch(up.name) and _TOP.fullmatch(head.name) and head.plain):
        return False
    if head.plain and _NOTES.fullmatch(up.name) and _PAST_NOTES.search(head.name):
        return False
    if head.statement:  # 「管理层讨论及分析」里比它小的「合并现金流量表」也在里面；缩小了印的整张报表不算
        return bool(_FINANCIALS.search(up.name)) and (up.rank <= head.rank or not up.plain) or (
            up.rank < head.rank and up.plain and bool(_REVIEW.search(up.name)))
    if not up.plain:
        if not head.plain:
            if up.style == head.style == "n.n":
                return _series(head)[1].startswith(re.match(r"[\d.]+", up.text)[0].strip("."))
            return _RANK[up.style] < _RANK[head.style]
        if up.until > index:
            return not (head.rank < up.rank and _CHAPTER.fullmatch(head.name))
        return up.rank < head.rank
    if up.rank != head.rank:
        return up.rank < head.rank
    if head.plain:
        return _member(up, head)
    # 「阿里巴巴电商集团」「(i) 分部收入」。「前瞻性陈述的风险声明」写完一段话，下面的「一、公司基本情况」不归它
    return heads[index - 1] is up and (up.beside or head.style != "cn" or bool(_CHAPTER.fullmatch(up.name)))


# ---- 不是标题的 --------------------------------------------------------------------------------


def _signatures(blocks: list[Block]) -> list[Block]:
    """落款里加粗的人名、公司名（「某某集团　董事长　王小明」），封面上的股份代号：都不是标题。"""
    out = list(blocks)
    for at, block in enumerate(blocks):
        if block.kind != "h":
            continue
        name = re.sub(r"\s", "", block.text)
        coded = _CODE.search(name) and (block.left or block.page > 3)
        if not (coded or _ROLE.fullmatch(name) or _signed(blocks, at, name)):
            continue
        out[at] = replace(block, kind="p", level=0)
        for k in range(at - 1, max(at - 3, -1), -1):  # 人名上面的公司名
            if out[k].kind == "h" and out[k].page == block.page and len(out[k].text) <= 30 and not _known(out[k].text):
                out[k] = replace(out[k], kind="p", level=0)
            if out[k].kind != "p" or len(out[k].text) > 40:
                break
    return out


def _signed(blocks: Sequence[Block], at: int, name: str) -> bool:
    person = _PERSON.fullmatch(name)
    if person is None or _known(person[1]) or style_of(blocks[at].text)[0] != "plain":
        return False
    near = [blocks[k] for k in (at - 1, at + 1) if 0 <= k < len(blocks)]
    return any(other.kind == "p" and _ROLE.fullmatch(other.text.strip()) for other in near) or (
        blocks[at].page == 1 and person[1] == name and len(name) <= 3)


def _known(text: str) -> bool:
    name = title_only(text)
    return bool(_CHAPTER.fullmatch(name) or _SECTION.search(name) or _LINE.fullmatch(name) or STATEMENT.search(name))


# ---- 整份 --------------------------------------------------------------------------------------


def filing_article(filing: Filing, market: str, *, whole: bool, url: str = "") -> tuple[str, Picked]:
    """整份财报 → 文章正文。market：hk 或 cn；whole：港股公告、A 股季报默认全留。

    谁管谁照整份来分，没留下的章也算在内：「企业管治及其他资料」这一章没留，里头的「购买、出售或赎回股份」留了，
    章名就一起写上，不然它会归到前面「管理层讨论及分析」底下。
    """
    blocks = with_page_units(in_plain_chinese(filing), filing.units, market)
    entries, contents = listing(blocks)
    if market == "hk":
        blocks = _with_drawn_titles(blocks, entries, contents)
    blocks = [replace(block, at=at) for at, block in enumerate(notes_ready(blocks, market))]
    picked = choose(blocks, market, whole=whole)
    chosen = picked.passed | {block.at for block in picked.blocks}
    left = [replace(block, left=True) for block in blocks if block.at not in chosen and block.page != contents]
    # 挑完了才认颜色：多认出来的小标题不改挑哪几节
    every = _tinted(sorted([*tidy(picked.blocks), *left], key=lambda block: block.at))
    every = _with_parents(ranked(every, entries))
    picked.blocks = [block for block in every if not block.left]
    picked.folds = folds(every, tidy, lambda blocks: article_md(blocks, url))
    return article_md(picked.blocks, url), picked


def _with_drawn_titles(blocks: list[Block], entries: Sequence[Entry], contents: int) -> list[Block]:
    """章名画成了图、取不出字的（整页照片上的「主席寄语」）：照目录页上的名字和页码补在那一页开头。"""
    pages: dict[str, set[int]] = {}
    for block in blocks:
        if block.kind == "h" and block.page != contents:
            pages.setdefault(title_only(block.text), set()).add(block.page)
    paged = [entry for entry in entries if entry.page]
    apart = Counter(page - entry.page for entry in paged for page in pages.get(entry.name, ()))
    if not apart or 2 * max(apart.values()) < len(paged):
        return blocks
    shift, _ = apart.most_common(1)[0]
    look = max((block.look for block in blocks if block.kind == "h" and block.look and any(
        entry.name == title_only(block.text) and entry.page + shift == block.page for entry in paged)),
        key=lambda one: one.em)
    out = list(blocks)
    for entry in paged:
        if entry.name not in pages:
            at = next((k for k, block in enumerate(out) if block.page >= entry.page + shift), len(out))
            out.insert(at, Block("h", entry.page + shift, entry.name, 2, last_page=entry.page + shift, look=look))
    return out


def _with_parents(blocks: list[Block]) -> list[Block]:
    """留下的小节，上面几级的标题都留；自己留下了、底下一个字没留的标题，不留。"""
    out = list(blocks)
    over: list[int] = []
    filled: set[int] = set()
    for at, block in enumerate(blocks):
        if block.kind == "h":
            while over and blocks[over[-1]].level >= block.level:
                over.pop()
            over.append(at)
        elif not block.left:
            filled.update(over)
    for at, block in enumerate(blocks):
        if block.kind == "h" and at in filled:
            out[at] = replace(block, left=False)
        elif block.kind == "h" and at + 1 < len(blocks) and blocks[at + 1].left:
            out[at] = replace(block, left=True)
    return out
