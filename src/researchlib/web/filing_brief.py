"""财报在页面上怎么摆：把财报簿（filings.books）里的数，排成各处要的几样。

Zhilin 12-24：「财报也可以单独组织一个地方放 方便我直接查找 财报信息也要高度整合进了解公司的过程中」；「但财报整合进
其他环节 一定要是精简 能够帮助其环节 而不是把财报全部内容一股脑塞进去」。照这两句分：

- 查的地方要全：财报区（board）每家一行；公司页「财报」（shelf）几年的数并排，每一期都在，点得到三张报表。
- 别的环节只放帮得上那一步的：概览（overview）讲最近一期钱从哪几块来、哪块多了少了、公司说为什么；判断（marks）
  一期一行，标在发布那天；论点（filing_theses.match）配上财报里对得上的那个数；文章（around）是写的时候最近的一份和
  后来的一份；报告（since）只在写完以后又出了一期时说一句。

每个数都有链接，点开是财报里那一段。只排库里存好的，不调模型。
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from researchlib.filings import UPDATE, books, names, sections, series
from researchlib.filings.books import Cell, Filing, Paper, Year
from researchlib.filings.bridge import MARGIN, Bridge, Item, spent
from researchlib.filings.causes import Why
from researchlib.filings.headlines import issue
from researchlib.filings.ledger import CAPEX, CASH, NET, REVENUE, YEAR
from researchlib.filings.names import chinese
from researchlib.filings.split import BUSINESS, REGION, Part, Split
from researchlib.web.present import day_key, is_english

UNITS = {"CNY": "元", "HKD": "港元", "USD": "美元", "TWD": "新台币", "EUR": "欧元", "JPY": "日元"}
LABELS = {REVENUE: "收入", NET: "净利润", CASH: "经营现金流", CAPEX: "资本开支"}
# 概览上最多列几块业务，再多的并成一行「其余几块」。
PARTS = 6
NEWS, HALF_A_YEAR = 3, timedelta(days=183)  # 概览上摆最近几份公告
SHOWN = 6  # 「每一期」先列几份，更早的点开
# 财报以外的官方文件是什么，写在那一栏的抬头旁边。
ABOUT = {
    "招股书": "招股书是上市那年写的，讲生意怎么做讲得最细", "投资者问答": "投资者问答是管理层答机构投资者的记录",
    "年报": "年报只收讲业务、行业、战略、风险的几章，数字看上面的业绩公告",
    "业绩电话会": "业绩电话会是管理层当场答分析师的逐字稿", "管理层访谈": "管理层访谈是高管在投行大会上说的"}
# 公告的标题说的是哪件事：「某某公告（2026年10月27日，2026年第三季度最新业务状况）」。
_ABOUT_WHAT = re.compile(r"日，(.+)）$")
_ON_THE_DAY = re.compile(r"（(20\d\d)年(\d{1,2})月(\d{1,2})日")
SAME = 0.6  # 标题占到底下那一句这么多，就是同一句话
MOST_OF_IT = 0.5  # 早几个月的原因拿来说明后来的，那几个月差的至少有这么多
# 占不到这么多（%）的不列；有两块占到 WORTH（%）以上才值得分开讲。
LEAST, WORTH = 0.05, 2.5
REST = re.compile(r"^(?:其[他它余]|所有其他|未分|外采|(?:all )?others?\b|corporate)", re.I)
# 一份财报里能直接到的几节，页面上写短一点。
_SECTIONS = {
    "digest": "数字", "discussion": "讨论", "split": "分业务", "outlook": "展望",
    "income": "利润表", "balance": "资产负债", "cash": "现金流"}

# —— 一个数怎么写 ——


def money(value: float, currency: str) -> str:
    """「2,043 亿元」「1.32 万亿美元」，三四位有效数字。"""
    size, word = _scale(value)
    return f"{number(value / size)} {word}{UNITS.get(currency, '')}"


def _scale(value: float) -> tuple[float, str]:
    for size, word in ((1e12, "万亿"), (1e8, "亿"), (1e4, "万")):
        if abs(value) >= size:
            return size, word
    return 1, ""


def number(value: float, digits: int | None = None) -> str:
    """千位隔开，四舍五入：12.5 写成 13（格式化自带的是五成双，会写成 12，和公司写的对不上）。"""
    if digits is None:
        digits = 0 if abs(value) >= 100 else 1 if abs(value) >= 10 else 2
    text = f"{Decimal(str(value)).quantize(Decimal(1).scaleb(-digits), ROUND_HALF_UP):,f}"
    return text.replace("-", "−") if re.search("[1-9]", text) else text.lstrip("-")


def percent(value: float) -> str:
    """占比、毛利率、涨跌的幅度：一成以下留一位小数，「8.8%」「47%」。"""
    size = abs(value)
    return f"{number(size, 0 if size >= 9.95 else 1)}%"


def rate(value: float) -> str:
    """毛利率，一位小数：「48.8%」「−5.3%」。"""
    return f"{number(value, 1)}%"


def signed(value: float | None) -> str:
    """「+15%」「−0.8%」，一点没变是「持平」。"""
    if value is None:
        return ""
    text = percent(value)
    return "持平" if text == "0.0%" else f"{'+' if value > 0 else '−'}{text}"


def change(value: float, last: float | None, grew: float | None) -> str:
    """和上年同期比。赚和亏之间不算百分比，写「转亏」「扭亏」「亏损收窄 30%」。"""
    if last is not None and (value < 0 or last <= 0):
        if last > 0:
            return "转亏"
        if value >= 0:
            return "扭亏" if last < 0 else ""
        more = (value / last - 1) * 100
        return f"亏损{'扩大' if more > 0 else '收窄'} {percent(more)}"
    if value < 0:
        return "亏损"
    return signed(grew if grew is not None or not last else (value / last - 1) * 100)


def grown(cell: Cell | Part) -> str:
    return change(cell.value, cell.last, cell.grew)


def passage(article_id: int, at: int) -> str:
    return f"/articles/{article_id}?chunk={at}"


def report(filing: Filing | Paper, company: str) -> str:
    """「2026年第三季度业绩公告」「招股书（2018年9月）」：标题去掉公司名。"""
    return filing.title.split(company, 1)[-1].strip() or filing.title


def period(filing: Filing) -> str:
    """说的是哪一段：「2026年第三季度」。"""
    return books.period_name(filing, filing.own) if filing.own else filing.title


def _day(filing: Filing, zone: str) -> str:
    return day_key(filing.published_at, zone)


# —— 概览：最近一期 ——


def overview(filings: Sequence[Filing], company: Mapping, zone: str) -> dict | None:
    """最近一期：收入、毛利率、净利润，钱从哪几块来、每块为什么多了少了，净利润为什么没跟着收入走。"""
    if not filings:
        return None
    newest = filings[0]
    months = newest.own
    figures = [_figure(newest, REVENUE, months), _margin(newest, months), _figure(newest, NET, months)]
    parts, source = mix(filings)
    return {
        "name": period(newest),
        "href": f"/articles/{newest.id}",
        "date": _day(newest, zone),
        "figures": [one for one in figures if one],
        "parts": parts,
        # 最近一份没写分业务收入的（A 股的一季报、三季报），用的是哪一期的。
        "parts_of": "" if source is None or source is newest else period(source),
        "reasoned": any(part["why"] for part in parts),
        "net": _apart(newest, filings[1:]),
        "total": len(filings),
        "all": f"/companies/{company['id']}?tab=filings",
    }


def _apart(filing: Filing, earlier: Sequence[Filing]) -> dict | None:
    """净利润没跟着收入走，差在利润表上的哪几项，公司怎么说。差得不多的是 None。"""
    pulls = filing.pulls
    if not pulls:
        return None
    whole = filing.bridge
    # A 股的三季报，利润表只有年初到现在的。
    name = "" if whole.months == filing.own else books.period_name(filing, whole.months)
    return {"said": name + _said(whole), "rows": [_pull(filing, item, earlier) for item in pulls],
            "why": filing.why_net and _why(filing, filing.why_net)}


def _said(whole: Bridge) -> str:
    """「净利润 +0.8%，没跟上收入的 +7.5%」。"""
    (sold, sold_last), (net, net_last) = whole.revenue, whole.net
    turned, sales = change(net, net_last, None), signed((sold / sold_last - 1) * 100)
    if net < 0 or net_last <= 0:
        return turned if turned.startswith("亏损") else f"净利润{turned}"
    up, more = net >= net_last, sold >= sold_last
    if up and more:
        said = f"比收入的 {sales} 涨得多" if whole.pull > 0 else f"没跟上收入的 {sales}"
        return f"净利润 {turned}，{said}"
    if not up and not more:
        return f"净利润 {turned}，比收入的 {sales} 跌得{'少' if whole.pull > 0 else '多'}"
    return f"收入 {sales}，净利润 {turned}"


def _pull(filing: Filing, item: Item, earlier: Sequence[Filing]) -> dict:
    name, why = names.item(item.name), filing.why_item.get(item.name)
    row = {"name": name, "grew": "", "href": passage(filing.id, item.at),
           "why": _why(filing, why) if why else _sooner(filing, item, earlier)}
    if item.name == MARGIN:
        now, last = (filing.margin(filing.bridge.months, back) for back in (0, 1))
        if now is None or last is None:
            now, last = (100 * gross / sold for gross, sold in zip(
                (item.now, item.last), filing.bridge.revenue, strict=True))
        if (now - last) * filing.bridge.pull > 0:
            return row | {"text": f"{rate(last)} → {rate(now)}"}
        name, row["name"] = "", "毛利"  # 去年亏着，卖得多了毛利跟着多，毛利率倒低了
    now, last = (-item.now, -item.last) if spent(item.name) or "税" in name else (item.now, item.last)
    if "税" in name and now * last < 0:
        text = f"{'交' if last > 0 else '退'} {_pair(abs(last), abs(now), filing.currency, '交' if now > 0 else '退')}"
        return row | {"text": text}
    grew = (now / last - 1) * 100 if now > 0 and last > 0 else None
    return row | {"text": _pair(last, now, filing.currency), "grew": signed(grew) if grew and grew < 1000 else ""}


def _sooner(filing: Filing, item: Item, earlier: Iterable[Filing]) -> dict | None:
    """A 股的三季报多半只有数。前三季度差的这一截，上半年就差了一半以上的，摆半年报里公司说的，写明是上半年。"""
    apart = _moved(filing.bridge, item)
    if item.name == MARGIN and apart * filing.bridge.pull <= 0:
        return None  # 这一行写的是毛利多了多少（_pull），毛利率的原因说的是另一头
    for one in earlier:
        if one.period.year != filing.period.year or one.bridge is None or one.bridge.months >= filing.bridge.months:
            continue
        for same in one.bridge.items:
            if names.item(same.name) == names.item(item.name) and (why := one.why_item.get(same.name)) and (
                    _moved(one.bridge, same) / apart >= MOST_OF_IT):
                return _why(one, why) | {"of": books.period_name(one, one.bridge.months).partition("年")[2]}
    return None


def _moved(whole: Bridge, item: Item) -> float:
    """这一项比上年同期多了多少，毛利率是高了多少。"""
    if item.name == MARGIN:
        return item.now / whole.revenue[0] - item.last / whole.revenue[1]
    return item.now - item.last


def _pair(last: float, now: float, currency: str, before: str = "") -> str:
    """「343 → 441 亿元」，两个数用一样的单位、一样的小数位。"""
    most = max(abs(last), abs(now))
    size, word = _scale(most)
    digits = 0 if most / size >= 100 else 1 if most / size >= 10 else 2
    return (f"{number(last / size, digits)} → {before}{' ' if before else ''}{number(now / size, digits)} "
            f"{word}{UNITS.get(currency, '')}")


def _figure(filing: Filing, item: str, months: int) -> dict | None:
    cell = filing.cell(item, months)
    if cell is None:
        return None
    return {"label": LABELS[item], "text": money(cell.value, filing.currency), "grew": grown(cell),
            "href": passage(filing.id, cell.at)}


def _margin(filing: Filing, months: int) -> dict | None:
    """毛利率和上年同期差几个百分点。"""
    now, last = filing.margin(months), filing.margin(months, 1)
    gross = filing.cell("gross", months)
    if now is None or gross is None:
        return None
    moved = "" if last is None else _points(now - last)
    return {"label": "毛利率", "text": rate(now), "grew": moved, "href": passage(filing.id, gross.at)}


def _points(moved: float) -> str:
    return "持平" if abs(moved) < 0.05 else f"{'高' if moved > 0 else '低'} {number(abs(moved), 1)} 个百分点"


def _why(filing: Filing, why: Why) -> dict:
    """zh：英文的配的中文，查出来再填（filings.in_chinese.pair）。place、period：在哪一段、说的是哪一期，译的时候用。
    of：说的是早几个月的，写明是哪几个月（_sooner）。"""
    return {"text": why.text, "href": passage(filing.id, why.at), "english": is_english(why.text), "zh": "",
            "place": (filing.id, why.at), "period": period(filing), "of": ""}


def reasons(brief: Mapping | None) -> list[tuple[str, dict]]:
    """概览上摆着的每一处「公司说的原因」，和它说的是哪一项，按页面上的先后。"""
    if brief is None:
        return []
    net = brief["net"] or {"rows": [], "why": None}
    rows = [*brief["parts"], *net["rows"], {"name": LABELS[NET], "why": net["why"]}]
    return [(row["name"], row["why"]) for row in rows if row["why"]]


def mix(filings: Sequence[Filing], most: int = PARTS) -> tuple[list[dict], Filing | None]:
    """收入从哪几块来，大的在前，「其他」和分部之间互相抵销的在后。按业务分的有就用它，没有用按地区分的。"""
    for by in (BUSINESS, REGION):
        if filing := _split_in(filings, by):
            return _rows(filing, filing.split(by), most), filing
    return [], None


def _split_in(filings: Iterable[Filing], by: str) -> Filing | None:
    """最近一份分开讲了、又说得出东西的。汾酒的年报分成汾酒和其他酒，半年报只写「酒类销售」占 99%。"""
    return next((filing for filing in filings if (one := filing.split(by)) and sum(
        part.value >= one.whole * WORTH / 100 for part in one.parts) >= 2), None)


def _rows(filing: Filing, one: Split, most: int | None) -> list[dict]:
    parts = sorted(
        (part for part in one.parts if abs(part.value) >= one.whole * LEAST / 100),
        key=lambda part: (part.value < 0, REST.match(part.name) is not None, -part.value))
    kept, more = parts, []
    if most is not None and len(parts) > most + 1:
        kept, more = parts[:most], parts[most:]
    rows = [part_row(filing, one, part) for part in kept]
    if more:
        rows.append(together(filing, one, more))
    # A 股「分产品」只分到主营业务，差的是没分的其他业务。
    if (left := one.whole - sum(part.value for part in one.parts)) > one.whole * 0.005:
        rows.append({**_blank("没分的其他业务", left, one, filing.currency),
                     "href": passage(filing.id, one.parts[0].at)})
    return rows


def _blank(name: str, value: float, one: Split, currency: str) -> dict:
    share = value / one.whole * 100
    return {
        "name": name, "official": "", "amount": money(value, currency),
        "share": f"{'−' if value < 0 else ''}{percent(share)}", "bar": round(max(share, 0), 1),
        "grew": "", "margin": "", "why": None}


def part_row(filing: Filing, one: Split, part: Part) -> dict:
    name = chinese(part.name)
    why = filing.why.get(part.name)
    return {
        **_blank(name, part.value, one, filing.currency),
        "official": part.name if name != part.name else "",
        "grew": grown(part) if part.value > 0 else "",
        "margin": "" if part.margin is None else rate(part.margin),
        "href": passage(filing.id, part.at),
        "why": _why(filing, why) if why else None,
    }


def together(filing: Filing, one: Split, parts: Sequence[Part]) -> dict:
    """「其余几块」合成一行。"""
    value = sum(part.value for part in parts)
    last = sum(part.last for part in parts) if all(part.last is not None for part in parts) else None
    return {
        **_blank(f"其余 {len(parts)} 块", value, one, filing.currency),
        "official": "、".join(chinese(part.name) for part in parts),
        "grew": change(value, last, None) if last else "",
        "href": passage(filing.id, parts[0].at),
    }


# —— 公司页「财报」：几年的数、每一期 ——


def shelf(filings: Sequence[Filing], company: Mapping, zone: str) -> dict:
    """公司页「财报」：几年并排、每一期、最近一次写了的分业务和分地区收入。"""
    columns = [year for year in (books.latest(filings), *books.yearly(filings)) if year]
    own = {(one.end, one.span): one for one in reversed(filings)}
    unit = UNITS.get(columns[0].currency, "") if columns else ""
    kept = [key for key in _SECTIONS if any(key in one.places for one in filings)]
    issues = [_issue(one, company["name_zh"], zone, kept) for one in filings]
    return {
        "unit": f"亿{unit}",
        "columns": [_column(year, own) for year in columns],
        "rows": _table(columns),
        "issues": issues[:SHOWN],
        "earlier": issues[SHOWN:],
        "splits": [found for by in (BUSINESS, REGION) if (found := _split_table(filings, by))],
    }


def announced(papers: Sequence[Paper], company: str, zone: str) -> dict | None:
    """公司页「财报」：两份财报中间公司自己登的公告，新的在前。一条写是哪件事，底下是正文里说这件事的一句；标题差不多就是
    那一句的，不再写一遍。哪天的照标题：美股收盘以后登的，香港已经是第二天，公告里写的「今天」是前一天。"""
    rows = []
    for one in papers:
        if _kind(one) != UPDATE:
            continue
        about, day = _ABOUT_WHAT.search(one.title), _ON_THE_DAY.search(one.title)
        name = about[1] if about else report(one, company)
        same = name in one.lead and len(name) > SAME * len(one.lead)
        rows.append({"name": name, "href": f"/articles/{one.id}", "url": one.url, "places": [],
                     "date": "{}-{:0>2}-{:0>2}".format(*day.groups()) if day else day_key(one.published_at, zone),
                     "said": "" if same else one.lead})
    return {"count": len(rows), "issues": rows[:SHOWN], "earlier": rows[SHOWN:]} if rows else None


def lately(papers: Sequence[Paper], filings: Sequence[Filing], company: Mapping, zone: str, today: date) -> dict | None:
    """公司页「概览」的「最近」：近半年登的公告，最多 NEWS 份。业绩预告、季度销售这种，后来又出了财报、
    又登了下一季的，就不再摆；标题还没写上说的是什么事的（``headlines``），先不摆。"""
    news = announced(papers, company["name_zh"], zone)
    if news is None:
        return None
    since, reported = (today - HALF_A_YEAR).isoformat(), _day(filings[0], zone) if filings else ""
    fresh = []
    for one in (*news["issues"], *news["earlier"]):
        periodic = issue(one["name"]) != ""
        if one["date"] >= since and not one["name"].startswith(f"{UPDATE}（") and not (
                periodic and one["date"] <= reported):
            fresh.append(one)
        if periodic:
            reported = max(reported, one["date"])
    return {"issues": fresh[:NEWS], "count": news["count"],
            "all": f"/companies/{company['id']}?tab=filings#news-h"} if fresh else None


def _kind(paper: Paper) -> str:
    """哪一种文件，照标题认：「招股书」「公告」。"""
    return (series(paper.title) or ("", ""))[1]


def others(
    papers: Sequence[Paper], asked: Mapping[int, Sequence[tuple[str, int]]], company: str, zone: str,
) -> dict | None:
    """公司页「财报」：财报、公告以外的官方文件，新的在前。title 是有哪几样，note 说这一样是什么；投资者问答列出问了什么
    （asked 见 books.questions），点到答的那一段。"""
    papers = [one for one in papers if _kind(one) != UPDATE]
    if not papers:
        return None
    kinds = list(dict.fromkeys(kind for one in papers if (kind := _kind(one))))
    rows = [{"name": report(one, company), "href": f"/articles/{one.id}", "date": day_key(one.published_at, zone),
             "url": one.url, "places": [],
             "asked": [{"text": text, "href": passage(one.id, at)} for text, at in asked.get(one.id, ())]}
            for one in papers]
    note = "；".join(ABOUT[kind] for kind in kinds if kind in ABOUT)
    return {"title": "、".join(kinds) or "其他官方文件", "note": note, "issues": rows[:SHOWN], "earlier": rows[SHOWN:]}


def _column(year: Year, own: Mapping) -> dict:
    """一栏：写着这一年的那份财报；自己那一年的没收的，是数从哪一份来的那份。"""
    source = own.get((year.end, YEAR)) if year.months == 12 else None
    article = source.id if source else year.figures[REVENUE].article_id
    return {"name": year.name, "href": f"/articles/{article}",
            "note": "" if year.end.month == 12 or year.months < 12 else f"到 {year.end.year} 年 {year.end.month} 月底"}


def _table(columns: Sequence[Year]) -> list[dict]:
    rows = []
    for item in (REVENUE, NET, CASH, CAPEX):
        cells = [year.figures.get(item) for year in columns]
        if not any(cells):
            continue
        largest = max(abs(cell.value) for cell in cells if cell) / 1e8
        digits = 0 if largest >= 1000 else 1 if largest >= 10 else 2
        rows.append({
            "label": LABELS[item], "main": True,
            "cells": [cell and {"text": number(cell.value / 1e8, digits), "href": passage(cell.article_id, cell.at),
                                "title": cell.title} for cell in cells]})
        if item in (REVENUE, NET):
            rows.append({"label": "同比", "main": False, "cells": [
                cell and {"text": _on_year(cell, year, before), "href": ""}
                for cell, year, before in zip(cells, columns, [*cells[1:], None], strict=True)]})
        if item == REVENUE and any(year.margin is not None for year in columns):
            rows.append({
                "label": "毛利率", "main": True,
                "cells": [None if year.margin is None else {
                    "text": rate(year.margin),
                    "href": passage(gross.article_id, gross.at) if (gross := year.figures.get("gross")) else ""}
                    for year in columns]})
    return rows


def _on_year(cell: Cell, year: Year, before: Cell | None) -> str:
    """同比。上一年亏着、这一年的数又是从后来的年报里取的，和表上右边那一格比：「扭亏」。"""
    return grown(cell) or (change(cell.value, before.value, None) if before and year.months == 12 else "")


def _issue(filing: Filing, company: str, zone: str, kept: Sequence[str]) -> dict:
    """一期：叫什么、哪天发的、里面几节在哪、官方原件。"""
    return {"name": report(filing, company), "href": f"/articles/{filing.id}", "date": _day(filing, zone),
            "url": filing.url, "places": places(filing, kept)}


def places(filing: Filing, kept: Iterable[str] = tuple(_SECTIONS)) -> list[dict]:
    """这一份里几节在哪：主要数字、管理层讨论、三张报表。没有的留空位，几份排在一起时同一节对得齐。"""
    return [{"name": _SECTIONS[key], "title": sections.NAMES[key],
             "href": passage(filing.id, filing.places[key]) if key in filing.places else ""} for key in kept]


def _split_table(filings: Sequence[Filing], by: str) -> dict | None:
    # 按业务分的，最近一份说不出东西就往前找；按地区分的用最近一份，茅台的国外只剩 1.1% 也是新的一期。
    filing = by == BUSINESS and _split_in(filings, by) or next((one for one in filings if one.split(by)), None)
    if filing is None:
        return None
    one = filing.split(by)
    rows = _rows(filing, one, None)
    return {"title": "按业务" if by == BUSINESS else "按地区", "period": books.period_name(filing, one.months),
            "rows": rows, "margins": any(row["margin"] for row in rows)}


# —— 财报区：每家一行 ——


def board(filings: Iterable[Filing], companies: Mapping[int, Mapping], zone: str) -> list[dict]:
    """每家公司最近的一期，刚发的在前。"""
    newest: dict[int, Filing] = {}
    counts: dict[int, int] = {}
    for one in filings:
        newest.setdefault(one.company_id, one)
        counts[one.company_id] = counts.get(one.company_id, 0) + 1
    rows = []
    for company_id, one in newest.items():
        if (company := companies.get(company_id)) is None:
            continue
        rows.append({
            "id": company_id,
            "name": company["name_zh"],
            # 问到才现取的美股，公司表里的代码带着「.US」（filings/directory.py），页面上和别家一样只写代码。
            "ticker": (company["ticker"] or "").removesuffix(".US"),
            "market": company["market"],
            "href": f"/companies/{company_id}?tab=filings",
            "period": period(one),
            "newest": f"/articles/{one.id}",
            "revenue": _figure(one, REVENUE, one.own),
            "net": _figure(one, NET, one.own),
            "date": _day(one, zone),
            "count": counts[company_id],
            "names": (names := [name for name in (company["name_zh"], company["name_en"], company["ticker"]) if name]),
            "filter": "|".join([*names, *(company["aliases"] or [])]),
        })
    return sorted(rows, key=lambda row: (row["date"], row["count"], row["id"]), reverse=True)


# —— 判断：标在发布那天 ——


def marks(filings: Sequence[Filing], zone: str) -> list[dict]:
    """每一期一行：哪天发的、收入和净利润多了少了多少。同一期发了两次的（业绩公告和年报），记先发的那一次。"""
    first: dict[tuple, Filing] = {}
    for one in filings:
        if one.published_at is not None:
            first[one.end, one.span] = min(first.get((one.end, one.span), one), one, key=lambda it: it.published_at)
    return sorted((
        {"date": _day(one, zone), "name": period(one), "href": f"/articles/{one.id}", "text": results(one)}
        for one in first.values() if results(one)), key=lambda mark: mark["date"], reverse=True)


def results(filing: Filing) -> str:
    """「收入 +15%，净利润 +19%」。"""
    cells = [(LABELS[item], filing.cell(item, filing.own)) for item in (REVENUE, NET)]
    return "，".join(f"{label} {grown(cell)}" for label, cell in cells if cell and grown(cell))


def weave(groups: Sequence[dict], found: Sequence[dict]) -> None:
    """把每一期插进判断列表，按日期排，只插有判断的月份。groups 是 company_brief.month_groups 分好的，原地加。"""
    for group in groups:
        same = [dict(mark, filing=True) for mark in found if group["key"] and mark["date"][:7] == group["key"]]
        for mark in same:
            at = next((at for at, item in enumerate(group["items"])
                       if not item.get("filing") and str(item.get("date") or "") < mark["date"]), len(group["items"]))
            group["items"].insert(at, mark)


# —— 财报的阅读页 ——


def reading(filings: Sequence[Filing], article_id: int, company: Mapping) -> dict | None:
    """打开一份财报时，顶上那一条：几节在哪，上一期、下一期，回这家公司的全部财报。filings 是这家公司的。"""
    at = next((at for at, one in enumerate(filings) if one.id == article_id), None)
    if at is None:
        return None
    here = filings[at]
    later = next((one for one in reversed(filings[:at]) if one.end > here.end), None)
    earlier = next((one for one in filings[at + 1:] if one.end < here.end), None)
    return {
        "company": company["name_zh"],
        "href": f"/companies/{company['id']}",
        "all": f"/companies/{company['id']}?tab=filings",
        "places": [place for place in places(here) if place["href"]],
        "earlier": earlier and {"name": period(earlier), "href": f"/articles/{earlier.id}"},
        "later": later and {"name": period(later), "href": f"/articles/{later.id}"},
    }


# —— 文章：写的时候最近的一份、后来的一份 ——


def around(filings: Sequence[Filing], when: datetime | None, zone: str) -> list[dict]:
    """这篇写的时候最近的一份财报，和后来的第一份：当时说的，后来的数对不对得上。"""
    if when is None:
        return []
    dated = sorted((one for one in filings if one.published_at), key=lambda one: one.published_at)
    before = [one for one in dated if one.published_at <= when]
    after = [one for one in dated if one.published_at > when]
    rows = []
    # 隔了一年多的，当时最近的那份没收，不拿更早的充数。
    if before and when - before[-1].published_at < timedelta(days=200):
        rows.append(("发文时", before[-1]))
    if after and after[0].published_at - when < timedelta(days=200):
        rows.append(("发文后", after[0]))
    return [{"when": word, "name": period(one), "href": f"/articles/{one.id}", "date": _day(one, zone),
             "text": results(one)} for word, one in rows]


# —— 报告：写完以后又出的一期 ——


def since(filings: Sequence[Filing], written: datetime, zone: str) -> dict | None:
    """公司的研究报告写完以后才进库的最近一期。写好报告的公司默认打开报告，不说一声，读者不知道有新的一季。

    同一期发了两次的（业绩公告和年报），写的时候有一份就不算新的。报告写完以后才开始收这家财报的，早就发了的不算。
    """
    newest = [one for one in filings if one.end == filings[0].end]
    if any(one.stored_at is None or one.published_at is None or one.stored_at <= written for one in newest):
        return None
    first = min(newest, key=lambda one: one.published_at, default=None)
    if first is None or _day(first, zone) < day_key(written, zone):
        return None
    return {"name": period(first), "href": f"/articles/{first.id}", "date": _day(first, zone), "text": results(first)}
