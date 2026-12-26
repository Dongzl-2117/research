"""公司自己按地区分的收入：是哪几段、哪几行。问「海外」「地区收入」「海外收入占比」「中国」的，要的就是这张表。

光看字面找不到，也分不出来。表里写的是「境外」「外销」「Other countries」「EMEA」；按地区分的还有门店、员工、经销商、
贷款、在建工程、长期资产。所以看两样：几个地区加起来，正好是利润表上的收入；或者小标题写着分地区、列名写着收入。

纯文字，不连库、不调模型。
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import NamedTuple

from researchlib import readable
from researchlib.filings import NAME_ROW, PAGE_ROW, Row, accounts, row, told
from researchlib.filings.glossary import as_filed

_ASIDE = re.compile(r"〔[^〕]*+〕|（[^）]*+）|\([^)]*+\)|[⁰¹²³⁴⁵⁶⁷⁸⁹⁽⁾ᵃᵇᶜᵈᵉ]++")
# 行名、列名写的是一个地方。整个名字都是才算：「香港交易所总部物业」「华东工业园」不是。
_AREA = re.compile(
    r"(?:the )?(?:united states(?: and canada)?|u\.s\.|domestic|ucan"
    r"|(?:other |rest of (?:the )?)?(?:americas|asia(?:[ -]pacific)?|europe|world)|north america|latin america|latam"
    r"|emea|europe,? (?:the )?middle east,?(?: and| &) africa|middle east|apac"
    r"|asia[ -]pacific (?:&|and) latin america|(?:greater |mainland )?china|hong kong|taiwan|japan|(?:south )?korea"
    r"|singapore|india|germany|united kingdom|u\.k\.|ireland|netherlands|canada|mexico"
    r"|(?:other )?(?:international|countries|foreign|regions)(?: countries)?"
    r"|(?:non-|outside (?:of )?the )u\.s\.)(?: operations| segment)?", re.I)
_AREA_ZH = re.compile(
    r"(?:其中[：:])?[-－—–\s]*(?:境[内外]|国[内外]|海外|内地|中国(?:大陆|内地|境内|香港|港澳台)?|香港|澳门|台湾|港澳台"
    r"|美国|北美洲?|[美欧亚非澳]洲|欧亚|亚太|南亚|东南亚|中东及?(?:非洲)?|日本|印度|澳新|大洋洲|拉丁?美洲?|南美洲?"
    r"|国际|[内外]销|出口|华[东南北中]|西[南北]|东北|省[内外]|(?:全球)?其[他它](?:国家|地区|海外)|欧洲及其他)"
    r"(?:及其他)?(?:国家)?[及和/╱、]?(?:地区|市场|区域?|业务|国家)?(?:-主营业务)?")
_HOME = re.compile(r"united states|\bu\.s\.|domestic|ucan|境内|国内|内销|内地|大陆|中国", re.I)
_INNER = re.compile("华|东北|西[南北]|省")  # 国内的一片
_ABROAD = re.compile(r"non-|outside|other|international|foreign|rest of|境外|国外|海外|外销|国际", re.I)
_BY_REGION = re.compile(
    r"[分按](?:经营)?地[区域]?(?!产)|[分按]区域|(?:区域|地区)(?:情况|分布)|geograph|by region", re.I)
_REVENUE = re.compile(r"收入|营业额|\brevenues?\b|\bnet sales\b", re.I)
_NOT_REVENUE = re.compile(r"成本|占|比|率|%|cost|percent", re.I)
_TOTAL = re.compile(r"合计|总计|小计|total\b.*|consolidated", re.I)
_DATED = re.compile(r"20\d\d年\d{1,2}月\d{1,2}日")  # 列名是某一天的，记的是资产，不是收入
_SHARES = re.compile(r"%|占|percent", re.I)
_NOT_SHARES = re.compile(r"[增变减]|[同环]比|毛利|change|margin", re.I)
# 直接说了海外占收入几成的一句：「International sales as a percentage of net revenue were 67% in 2025」
# 「公司境外收入……占本期营业收入 30.60%」。只说一块业务的（「境外互联网收入……占比 33.8%」）不算。
_OUTSIDE = re.compile(r"\b(?:international|non-u\.s\.|outside (?:of )?the (?:u\.s\.|united states))", re.I)
_OF_SALES = re.compile(
    r"(?:%|percent|percentage) of (?:our |the company[’']s |total |net |consolidated )*(?:revenues?|sales)\b", re.I)
_OF_SALES_ZH = re.compile(
    r"(?:海外|境外|国外)(?:客户|市场|业务|地区|的)*(?:销售)?(?:收入|销售额)[^。；]{0,30}?"
    r"占(?:公司|集团|本|期|总|全部|营业)*(?:收入|销售额|比)[^。；\d]{0,12}\d[\d.]*\s?%")

# 问的是哪里。
_FOREIGN = "海外|境外|国外|国际|出海|外销"
_FOREIGN_TITLE = re.compile(r"海外|境外|国外|出海|外销|国际|\binternational\b", re.I)
# 标题写着地方，讲的是法律和融资：「公司境外全资子公司在境外发行人民币债券」「每股美国存托股收益」。
_LEGAL_TITLE = re.compile(
    "子公司|担保|税|准则|存托|债|股息|资产|融资|证券|物业|基金|风险|borrowing|credit facilit|dollar|government", re.I)
_EVERYWHERE = "海内外|国内外|境内外|地区|区域|地域|国家|各国"
_INLAND = "境内|国内|内销|内地|大陆"
_PLACES = {  # 读者的叫法 → 行名、列名里的叫法
    "国内": rf"{_INLAND}|中国(?!香港|港|台)", "中国": rf"china|中国|{_INLAND}", "大中华": rf"china|中国|{_INLAND}",
    "美国": r"^(?!non-|outside)(?:the )?(?:united states|u\.s\.|domestic|ucan)|美国", "日本": "japan|日本",
    "欧洲": "europe|emea|欧(?!元)", "亚太": r"asia|\bapac\b|亚太", "亚洲": r"asia|\bapac\b|亚",
    "北美": "north america|北美", "美洲": "americas?|美洲", "韩国": "korea|韩国", "印度": "india|印度",
    "台湾": "taiwan|台湾", "香港": "hong kong|香港", "拉美": "latin america|latam|拉",
    "中东": "middle east|emea|中东", "加拿大": "canada|加拿大",
    **{name: name for name in ("东南亚", "华东", "华南", "华北", "省外", "省内")},
}
_SAME = {
    "境内": "国内", "内地": "国内", "大陆": "国内", "内销": "国内", "北美洲": "北美", "拉丁美洲": "拉美",
    "大中华区": "大中华",
}
_WHERE = re.compile("|".join(sorted(
    [*_EVERYWHERE.split("|"), *_FOREIGN.split("|"), *_PLACES, *_SAME], key=len, reverse=True)))
# 和地方一起问、还是在问这张表的：「海外收入占比」「在中国卖了多少」「各地区收入分布」。
_SHARE = re.compile(r"占比?|比[重例率]|份额|几成|分布|构成|组成|结构|拆分|划分")
_SALES = re.compile("收入|营收|营业额|销售|卖")
_BESIDES = re.compile(
    r"(?:营业)?(?:总|净)?收入|营收|营业额|销售额?|卖[了得出的]*|业务|市场|贡献|来源|来自|情况|部分|增[长速加]|同比|变化?"
    r"|为|原因|[上下][升降涨跌滑]|减少|提[升高]|降低|放[缓慢]"
    r"|多少|怎么样|如何|哪[些个里]?|最[多大高好]|主要|大概|各个?|按|分|在|有|的|和|与|了|是|从|个|区|来")
MOST = 8  # 最多摆几个地区
HEADING = 24  # 小标题最多几个字，再长的是引出表格的一句话


@dataclass(frozen=True)
class Where:
    """问的是哪里。places：点了名的地方，在行名、列名里怎么写；没点名的是空的。abroad：问的是海外。
    each：问的是各个地区。sales：说了要收入。share：问的是占几成、怎么分布。"""

    places: tuple[re.Pattern, ...] = ()
    abroad: bool = False
    each: bool = False
    sales: bool = False
    share: bool = False

    @property
    def spread(self) -> bool:
        """问的就是怎么分的：要那张表，一句话答不了。"""
        return self.each or self.share

    def covered(self, said: str) -> bool:
        """问海外的，这一段话说的是整个海外。泡泡玛特亚太、美洲、欧洲各讲一遍，只说了其中一个的不算。"""
        return not self.abroad or (_FOREIGN_TITLE.search(said) or _OUTSIDE.search(said)) is not None

    def titled(self, heading: str) -> bool:
        """这一节讲的就是它：苹果的「Greater China」、快手的「海外」。"""
        title = heading.rpartition("›")[2].strip()
        named = any(place.search(title) for place in self.places) or self.abroad and _FOREIGN_TITLE.search(title)
        return bool(named) and not _LEGAL_TITLE.search(title)


class Split(NamedTuple):
    """按地区分收入的一处。at 是在第几段；places 是分成了哪几个地方；lines 是写着的那几行，地方写在列名上的只有一行；
    head 是紧挨在上面的小标题（「分地区：」），total 是下面的合计，没有的是空的。"""

    at: tuple[int, ...]
    places: tuple[str, ...]
    lines: tuple[str, ...]
    head: str
    total: str
    shares: bool  # 写没写着各占几成


class Answer(NamedTuple):
    """答得上的那一处：在第几段、哪几行。table 是一张小表，不是的是公司自己说的一句话；shares 是写没写着占几成。"""

    at: tuple[int, ...]
    lines: tuple[str, ...]
    table: bool
    shares: bool


class _Line(NamedTuple):
    """表格的一行。text 是原文，小标题写着地方、数在它下面的，连小标题两行。place 是空的，写的不是地方。"""

    at: int
    text: str
    name: str
    place: str
    cells: Row


class _Table(NamedTuple):
    """一张表里连着的几行。head 是紧挨在上面的小标题；said 是上面的几个小标题、引出它的那句话、表名、章节名；
    by_region 是小标题、表名写着按地区分。"""

    head: str
    said: str
    by_region: bool
    lines: list[_Line]


def place(heading: str) -> str:
    """标题写着讲的是哪个地方：「管理层讨论与分析 › NORTH AMERICA › FIRST QUARTER …」。没写的是空的。"""
    for part in reversed(heading.split(" › ")):
        name = _ASIDE.sub("", part).strip()
        if _AREA.fullmatch(name) or _AREA_ZH.fullmatch(name):
            return name
    return ""


def asked(part: str) -> Where | None:
    """part 是问题里说哪一块的那几个字（Asked.part）。除了地方、收入、占比还问了别的（「国际游戏收入」），是 None。"""
    said = _WHERE.findall(part)
    if not said or re.search(r"\w", _BESIDES.sub("", _SHARE.sub("", _WHERE.sub("", part)))):
        return None
    return Where(
        places=tuple(re.compile(_PLACES[name], re.I) for word in said if (name := _SAME.get(word, word)) in _PLACES),
        abroad=any(word in _FOREIGN.split("|") for word in said),
        each=any(word in _EVERYWHERE.split("|") for word in said),
        sales=_SALES.search(part) is not None, share=_SHARE.search(part) is not None)


def telling(chunks: Sequence[Mapping], where: Where) -> Answer | None:
    """一份财报（各段按先后）里，答得上 where 的那一处。没有的是 None。"""
    best: tuple[tuple[int, ...], Split] | None = None
    for split in splits(chunks):
        if where.places and not any(place.search(name) for place in where.places for name in split.places):
            continue
        home = any(_HOME.search(name) and not _ABROAD.search(name) for name in split.places)
        if where.abroad and not any(_elsewhere(name, home) for name in split.places):
            continue
        fits = (
            where.abroad and home, where.spread and split.shares, len(split.lines) > 1,
            len(split.places) if where.spread and not where.abroad else 0)
        if best is None or fits > best[0]:
            best = fits, split
    split = best and best[1]
    if where.abroad and not (split and split.shares) and (stated := _stated(chunks)):
        return stated
    if split is None:
        return None
    kept = [
        line for number, line in enumerate(split.lines)
        if number < MOST or any(place.search(split.places[number]) for place in where.places)]
    return Answer(split.at, tuple(line for line in (split.head, *kept, split.total) if line), True, split.shares)


def _elsewhere(name: str, home: bool) -> bool:
    """这个地方是不是国外。「其他地区」要和国内的列在一起才是：中国中免的是海南、上海以外。"""
    return bool(place_of(name)) and not _INNER.match(name) and (
        _ABROAD.search(name) or not _HOME.search(name)) and (home or not re.match("其[他它]|other", name, re.I))


def _stated(chunks: Sequence[Mapping]) -> Answer | None:
    """公司直接说海外占收入几成的头一句。"""
    for at, chunk in enumerate(chunks):
        for line in chunk["body"].split("\n"):
            if "%" not in line or not told(line):
                continue
            for unit in readable.units([line]):
                said = unit.of([line])
                bare = as_filed(said)
                if _OUTSIDE.search(bare) and _OF_SALES.search(bare) and "%" in bare or _OF_SALES_ZH.search(bare):
                    return Answer((at,), (said,), False, True)
    return None


def splits(chunks: Sequence[Mapping]) -> list[Split]:
    """公司的收入按地区分的几处，按先后。"""
    run = accounts.statement(list(chunks))
    stated = accounts.numbers(chunks, run).get("收入", ()) if run else ()
    booked = [number for value in stated if (number := _number(value)) and number >= 100]
    return [split for table in _tables(chunks) if (split := _across(table, booked) or _down(table, booked))]


def _tables(chunks: Sequence[Mapping]) -> Iterator[_Table]:
    """各张表连着的几行。断在两段里的接起来；隔了小标题的是另一张，除非小标题写的就是一个地方（开市客的「Canada：」）。"""
    name, above, head, place = "", [], "", ""
    table = None
    for at, chunk in enumerate(chunks):
        head = ""
        for text in chunk["body"].split("\n"):
            if PAGE_ROW.fullmatch(text) or table and text.startswith("（接上表"):
                continue
            cells = row(text)
            if cells and cells.values:
                # 「占营业收入10%以上的行业、产品或地区情况」下面，「分行业：」「分地区：」各是一张。
                named = (head,) if re.match("[分按]", head) else (*above, name)
                table = table or _Table(
                    head, "\n".join((*above, name, chunk["heading"] or "")),
                    any(_BY_REGION.search(one) for one in named if len(one) < 60), [])
                label = _bare(cells.label)
                if place and (not label or "收入" in accounts.rows(text)):
                    table.lines.append(_Line(at, f"{place}\n{text}", _bare(place), _bare(place), cells))
                    place = ""
                else:
                    table.lines.append(_Line(at, text, label, place_of(cells.label), cells))
                continue
            if cells and place_of(cells.label):
                place = text
                continue
            if table:
                yield table
                table, above = None, []
            place, head = "", text if cells and len(text) <= HEADING else ""
            if NAME_ROW.fullmatch(text):
                name = text
            else:
                above = [*above, text] if cells else [text]
    if table:
        yield table


def _bare(label: str) -> str:
    """去掉注号、括注。"""
    return _ASIDE.sub("", label).strip(" ：:")


def place_of(label: str) -> str:
    """行名、列名写的就是一个地方，去掉注号的名字；不是的是空的。"""
    name = _bare(label)
    return name if _AREA.fullmatch(name) or _AREA_ZH.fullmatch(name) else ""


def _number(value: str) -> float | None:
    digits = re.sub(r"[^\d.]", "", value)
    if "%" in value or "％" in value or digits.count(".") > 1 or not digits.strip("."):
        return None
    return -float(digits) if value[0] in "(（-－−–" else float(digits)


def _down(table: _Table, booked: Sequence[float]) -> Split | None:
    """一行一个地方的。"""
    start = 0 if table.by_region else next((number for number, line in enumerate(table.lines) if line.place), None)
    if start is None:
        return None
    names = table.lines[start].cells.names
    group: list[_Line] = []
    total: _Line | None = None
    seen: set[str] = set()
    for line in table.lines[start:]:
        same = line.cells.names == names
        if same and (not line.name or _TOTAL.fullmatch(line.name)):
            total = line
        if total or not same or line.name in seen:
            break
        group.append(line)
        if line.place or table.by_region:
            seen.add(line.name)
    kept = _regions(group, table, booked)
    if len(kept) < 2:
        return None
    return Split(
        tuple(range(kept[0].at, (total or kept[-1]).at + 1)), tuple(line.name for line in kept),
        tuple(line.text for line in kept), "" if start else table.head, total.text if total else "",
        any(_SHARES.search(name + value) and not _NOT_SHARES.search(name)
            for name, value in zip(names, kept[0].cells.values, strict=True)))


def _regions(group: list[_Line], table: _Table, booked: Sequence[float]) -> list[_Line]:
    """这几行里，哪几行是公司按地区分的收入。不是的是空的。"""
    names = group[0].cells.names if group else ()
    says = any(_REVENUE.search(text) for text in (table.said, *names))  # 列名是「金额」「占营业收入比重」的
    for at, name in enumerate(names):
        plainly = _REVENUE.search(name) is not None and not _NOT_REVENUE.search(name)
        if table.by_region and plainly:
            return group
        if _DATED.fullmatch(name):
            continue
        for lines in (group, [line for line in group if line.place]):
            if _adds_up([line.cells.values[at] for line in lines], booked, says or plainly, plainly):
                return lines if sum(bool(line.place) for line in lines) > 1 else []
    return []


def _across(table: _Table, booked: Sequence[float]) -> Split | None:
    """地方写在列名上的：「收入：2026年 国内 34,356；2026年 海外 1,179」。取报收入的那一行。"""
    for line in table.lines:
        named: dict[str, str] = {}
        for column, value in zip(line.cells.names, line.cells.values, strict=True):
            ends = (column[at:] for at in range(len(column)) if not at or column[at - 1] == " ")
            if place := next((place for end in ends if (place := place_of(end))), ""):
                named.setdefault(place, value)
        if len(named) < 2:
            continue
        says = _REVENUE.search(line.cells.label) is not None
        if _adds_up(list(named.values()), booked, says, "收入" in accounts.rows(line.text)):
            return Split((line.at,), tuple(named), (line.text,), "", "", False)
    return None


def _adds_up(values: Sequence[str], booked: Sequence[float], says: bool, plainly: bool) -> bool:
    """这几个数加起来是不是公司的收入。says：写着收入的，单位可以不一样；plainly：这一行、这一列的名字就是收入的，
    可以只是大半（另有不分地区的业务、套期）。"""
    total = sum(number for value in values if (number := _number(value)) is not None)
    if total < 100:
        return False
    units = (1, 1e3, 1e-3, 1e4, 1e-4, 1e6, 1e-6) if says else (1,)
    parts = [total / known / unit for known in booked for unit in units]
    return any(abs(part - 1) < 2e-4 for part in parts) or plainly and any(
        (0.9 if at % len(units) else 0.6) <= part <= 1.006 for at, part in enumerate(parts))
