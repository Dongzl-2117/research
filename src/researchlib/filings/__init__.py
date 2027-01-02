"""公司财报：从官方披露网站下载原件，转成文字入库。做法、数字和怎么加公司见 docs/filings.md。"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

# 段落里写在原件第几页的那一行（article._Packer）。
PAGE_ROW = re.compile(r"〔第 \d+ 页〕")
# 表格的行上面写着哪一期、什么单位的那一行（article._table_name）。
NAME_ROW = re.compile(r"（.+）|〔单位：.+〕")
# 财报的文章在 raw_meta.format 里写这个词。切段、提及、清洗、网页看到它就走 filings 自己那一套。
FORMAT = "filing"


class NotWanted(ValueError):
    """取下来一看，不是要收的那一种文件：申请表格、演示稿。再试也一样。"""


# 表格里的一个数：「$297,247」「$(1,970.4)」「(0.2)%」「▲34.6」「增加0.7个百分点」「-30基点」「3.84元」，还有「$—」
# 「不适用」「NM」「N/M*」「NA」「稳定」，和只标了注的「(c)」。后面可以标着注号：「-37.68%（注1）」。
_VALUE = re.compile(
    r"(?:[▲▼△▽↑↓]?(?:HK|US|RMB)?[$¥€£\d,.%％()（）+\-–—−*/⁽⁾⁰¹²³⁴⁵⁶⁷⁸⁹ᵃᵇᶜᵈᵉx倍]{1,24}(?:bps|pp)?"
    r"|(?:(?:增加|减少|上升|下降|提[高升]|降低|[+\-–−▲▼])?\d[\d,.]*|[（(]\d[\d,.]*[)）])(?:个百分点|个?基点|元)"
    r"|不[适適]用|(?:大致)?稳定|持平|\([a-z]\)|(?i:n[/.]?[am]\.?)\*{0,2})(?:[（(]注\d{0,2}[）)])?")

# 数和单位中间空一格的：「150 basis points」「(1) ppt」「30 years」，还有英文的日期「December 10, 2026」。前面是列名。
_MEASURED = re.compile(
    r"(?:(.*) )?((?i:not meaningful)"
    r"|\(?[-–−]?\d[\d.,]*+\)? (?:basis points?|percentage points?|bps|ppts?|points|days|weeks|months|years)"
    r"|(?:January|February|March|April|May|June|July|August|September|October|November|December) \d{1,2}, \d{4})")


# 说这一行是哪一样的一格：「项目 折旧」「单位 万台/套」。「主要业务 酒类批发」说的是那家公司，不算。
_NAMED = re.compile(r"(?:(?:\S*(?:项目|名称|范围|内容|档次)|分\S+|单位) )?[^\d，。\s]{1,40}")
# 公司自己写的为什么变：「变动原因 主要是海外汽车业务增加所致」「情况说明 因处置股权而减少」，写在一行的最后。
_WHY = re.compile(r"(?:重大|主要|形成|增减)?(?:变[动化])?(?:情况)?(?:原因|说明){1,2} .")
# 那一格没说原因：「无重大变化」「不适用」「注2」「同上」「请参阅下述说明」。
_UNSAID = re.compile(
    r"\S+ (?:(?:无|未发生|没有)(?:重大|明显|较大|显著)?(?:变[动化]|影响)?。?$"
    r"|不适用|[-–—/]|注\s?\d|同上|详?见|请?参[阅见])")


@dataclass(frozen=True)
class Row:
    """段落里表格的一行拆回几格。names 是各格的列名；没有数的小标题（「流动资产：」）两样都是空的。

    why 是最后写着为什么变的那一格，连着列名（「变动原因 主要是海外汽车业务增加所致」），没有的是空的。
    """

    label: str
    names: tuple[str, ...] = ()
    values: tuple[str, ...] = ()
    why: str = ""

    @property
    def reasoned(self) -> bool:
        """最后那一格真说了为什么。"""
        return self.why != "" and _UNSAID.match(self.why) is None


def row(line: str) -> Row | None:
    """「存货：2025年 5,472,839；2024年 1,524,521」拆回几格（写法见 article.table_lines）。不是表格的行是 None。

    「家电制造：项目 折旧；2025年 金额 1,503；……」头一格写的是字，连着行名一起是这一行的名字。
    """
    pieces = line.split("；")
    label, _colon, first = pieces[0].rpartition("：")
    if label and not first and len(pieces) == 1:
        return Row(label)
    if label.endswith("单位"):  # 「货币资金：本报告期末单位：万元 6,811,352.14」
        label, _colon, name = label.rpartition("：")
        first = f"{name}：{first}"
    end = next((at for at, piece in enumerate(pieces) if at and _WHY.match(piece)), len(pieces))
    why, pieces = "；".join(pieces[end:]), pieces[:end]
    # 「… paid on November 13, 2026.」最后也是个数，前面没有行名，是一句话。
    cells = [_cell(piece) for piece in (first, *pieces[1:])] if label or len(pieces) > 1 else []
    named = next((at for at, cell in enumerate(cells) if cell is not None), 0)
    if named and all(map(_NAMED.fullmatch, (first, *pieces[1:named]))):
        label, cells = "；".join(pieces[:named]), cells[named:]
    if not cells or None in cells:
        return None
    return Row(label, tuple(name for name, _value in cells), tuple(value for _name, value in cells), why)


def _cell(piece: str) -> tuple[str, str] | None:
    """「2026年第三季度 $1,338,193」拆成列名和数。最后不是数的，是 None。"""
    if measured := _MEASURED.fullmatch(piece):
        return measured[1] or "", measured[2]
    name, _space, value = piece.rpartition(" ")
    return (name, value) if _VALUE.fullmatch(value) else None


def places(names: tuple[str, ...], wide: tuple[str, ...]) -> tuple[int, ...] | None:
    """一行的几格是 wide 里的哪几列：空着的格子段落里不写，「收入」那一行就少一列「占收入百分比」。
    有对不上的、有两种对法的，是 None。"""
    if names == wide:
        return tuple(range(len(wide)))
    first, last = _in_order(names, wide), _in_order(names[::-1], wide[::-1])
    if not all(names) or first is None or last is None:
        return None
    return first if first == tuple(len(wide) - 1 - at for at in reversed(last)) else None


def _in_order(names: tuple[str, ...], wide: tuple[str, ...]) -> tuple[int, ...] | None:
    found: list[int] = []
    for name in names:
        start = found[-1] + 1 if found else 0
        if name not in wide[start:]:
            return None
        found.append(wide.index(name, start))
    return tuple(found)


def is_filing(raw_meta: Mapping | None) -> bool:
    return (raw_meta or {}).get("format") == FORMAT


def is_official(raw_meta: Mapping | None) -> bool:
    """公司自己登的文件：财报，和财报以外的几样（papers.KINDS，名字写在 raw_meta.paper）。"""
    return is_filing(raw_meta) or bool((raw_meta or {}).get("paper"))


# 财报以外的几样文件，标题里写的名字（papers 起的），后面括号里是哪一年、哪一天。
ANNUAL, PROSPECTUS, RELATIONS = "年报", "招股书", "投资者问答"
CALL, TALK, UPDATE = "业绩电话会", "管理层访谈", "公告"
CASH_BOOK = "现金流量表"
QUESTION = "问："  # 投资者问答里问得长的，小标题写不下，整个问题另写一行，这样开头（relations.blocks_of）
_TITLE = re.compile(
    rf"(?P<company>.+?) ?(?:截至|(?P<paper>{ANNUAL}|{PROSPECTUS}|{RELATIONS}|{CALL}|{TALK}|{UPDATE}|{CASH_BOOK})（)?"
    r"20\d\d")
_YEAR = re.compile(r"20\d\d")
_WORD = re.compile(r"[a-z]{2,}")
_STOP = re.compile(r"[a-z)%\d][.!?][”\")]?(?:\s|$)")
_LISTED = re.compile(r"\s*[•●▪‧·–]\s?\w")


def title_parts(title: str) -> tuple[str, tuple[int, ...]] | None:
    """「泡泡玛特2025年全年业绩公告」→（泡泡玛特, (2025,)）：是哪家的、哪一年的。标题是 notices 按报告期统一写的。
    「微软2027财年第一季度报告（截至2026年9月）」两个年份都算，问 2026 年、问 2027 财年的都找得到。"""
    match = _TITLE.match(title or "")
    return (match["company"], title_years(title)) if match else None


def title_years(title: str) -> tuple[int, ...]:
    """标题上写的年份，照先后。公司名在前，开头就是数的不算。"""
    return tuple(dict.fromkeys(map(int, _YEAR.findall(title)))) if _YEAR.search(title, 1) else ()


def series(title: str) -> tuple[str, str] | None:
    """哪家公司的哪一样文件：（泡泡玛特, 招股书）。财报的后一项是空的。哪一份最近，在同一样里比。"""
    match = _TITLE.match(title or "")
    return (match["company"], match["paper"] or "") if match else None


def has_sentence(body: str) -> bool:
    """这段里有没有成句的说明，还是只有表格。表格一行写成「收入：2026年 12；2025年 10」，不带句号。
    英文的看不带「：」「；」的那几行里有没有句子。"""
    if "。" in body:
        return True
    return any(
        "：" not in line and "；" not in line and _STOP.search(line) is not None and len(_WORD.findall(line)) >= 5
        for line in body.split("\n"))


def told(line: str) -> bool:
    """成句的话，不是表格的行。列成几条的（「• a net increase of 110 basis points …; and」）、引出下面几条的
    （「… comprised of:」）不带句号，也是。"""
    if has_sentence(line):
        return True
    return "：" not in line and "；" not in line and (
        _LISTED.match(line) is not None or len(_WORD.findall(line)) >= 5 and not _YEAR.match(line))


def name_above(lines: Sequence[str], at: int) -> int | None:
    """只摘出表格的几行时，它们的表名在第几行：「（截至6月30日止六个月，人民币千元）」。段落里每张表的行前面都写着。

    at 是摘出来的第一行。它是成句的话、自己就是表名、上面没有表名的，是 None。
    """
    for number in range(at, -1, -1):
        if NAME_ROW.fullmatch(lines[number]):
            return number if number < at else None
        if told(lines[number]):
            return None
    return None
