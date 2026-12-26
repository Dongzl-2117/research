"""回答里写「最近一季」的，标的要真是那家公司最近的一份财报。

12-24 在正式网站上问「耐克的毛利率为什么下降」，读到的有截至 2 月的一季（降了 1.3 个百分点）和截至 8 月的一季（升了
0.6 个），开头写成「最近一个季度降了 130 个基点」，标的是截至 2 月的那份。两头都管：各家最近的是哪一份，先告诉模型
（noted）；写好以后再对一遍，标着早先一份的，换成那一份说的是哪一期（told）。
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Mapping

from researchlib import ask_quotes
from researchlib.filings import CALL, UPDATE, series, title_parts

# 资料里的财报最多说几家的。问的是一家、放在一起比的是两三家，再多的是顺带读到的。
COMPANIES = 6

_LATEST = re.compile(
    r"(?:最近|最新|刚过去)的?[这那]?一?(?:个?(?:财季|季度?(?!报))|期|份(?=财报|季报|报告|业绩)|(?=财报|季报|业绩))")
_PAPER = re.compile(r"财报|季报|报告|业绩")
_UNTIL = re.compile(r"截至(20\d\d年\d{1,2}月)")
_QUARTER = re.compile(r"(20\d\d(?:财年|年)第[一二三四]季度)")
# A 股公司每季都有季报。同一天另登的经营数据、还没到期的业绩预告、计提了多少，标题上也写着季度，不当成那一季的财报。
_BESIDES = re.compile("经营数据|业绩预|计提")
_HALF = re.compile(r"(20\d\d)(?:年中期|年半年度|财年中期)")
_YEAR = re.compile(r"20\d\d(?:财年|年)")


def _periodic(title: str) -> bool:
    """讲的是哪一季、哪一年的：财报，报财报那天的业绩电话会，标题写着第几季度的公告（一年只出两份财报的港股公司，一季度、
    三季度只登这个）。招股书、投资者问答、访谈、讲别的事的公告不是。"""
    kind = (series(title) or ("", ""))[1]
    return kind in ("", CALL) or kind == UPDATE and bool(_QUARTER.search(title)) and not _BESIDES.search(title)


def _filed(items: Iterable[Mapping]) -> list[Mapping]:
    return [item for item in items if item.get("official") and _periodic(item.get("title") or "")]


def newest(conn, passages: Iterable[Mapping]) -> dict[str, str]:
    """资料里有它的财报的几家公司，库里最近的一份叫什么：{公司: 标题}。资料里没有财报是空的。"""
    filed = _filed(passages)
    counted = Counter(parts[0] for item in filed if (parts := title_parts(item.get("title") or "")))
    names = [name for name, _count in counted.most_common(COMPANIES)]
    if not names:
        return {}
    rows = conn.execute(
        """
        SELECT a.title FROM articles a
        WHERE a.source_id = ANY(%s) AND EXISTS (SELECT 1 FROM unnest(%s::text[]) name WHERE starts_with(a.title, name))
        ORDER BY a.published_at DESC NULLS LAST, a.id DESC
        """,
        (sorted({item["source_id"] for item in filed}), names),
    ).fetchall()
    found: dict[str, str] = {}
    for row in rows:
        company = (title_parts(row["title"]) or ("",))[0]
        if company in names and _periodic(row["title"]):
            found.setdefault(company, row["title"])
    return found


def noted(about: str, latest: Mapping[str, str]) -> str:
    """附在题目后面的几行里，再写上各家最近的是哪一份。"""
    if not latest:
        return about
    papers = "、".join(f"《{title}》" for title in latest.values())
    line = f"资料里几家公司最近的一份财报：{papers}。「最近一季」「最近一期」只指它，早先的写出截至哪年哪月。"
    return about if line in about else f"{about}\n{line}"


def paired(items: Iterable[Mapping]) -> bool:
    """这几处里有没有同一家公司的两份财报。附着算账的利润表（books）不算。"""
    titles = {item["title"] for item in items if item.get("official") and not item.get("books")}
    names = [parts[0] for title in titles if (parts := title_parts(title))]
    return len(set(names)) < len(names)


def told(text: str, homes: Iterable[Mapping], latest: Mapping[str, str]) -> str:
    """这句话标的财报（homes）都不是那家公司最近的一份，「最近一季」就换成它说的那一期。"""
    filed = _filed(homes)
    if not filed or not _LATEST.search(text):
        return text
    if any(item["title"] in latest.values() for item in filed):
        return text
    known = [item for item in filed if (title_parts(item["title"]) or ("",))[0] in latest]
    when = period(max(known, key=lambda item: item.get("date") or "")["title"]) if known else ""
    if not when:
        return text
    return _LATEST.sub(lambda found: when + ("的" if _PAPER.match(text, found.end()) else ""), text)


def dated(lead: str, places: Mapping[int, Mapping], latest: Mapping[str, str]) -> str:
    """开头几句逐句看。places 是 {页面上第几处: 那条资料}；自己没标出处的一句，算后面第一处标着的。"""
    out, at = [], 0
    for start, end in ask_quotes.sentences(lead):
        refs = ask_quotes.cited(lead[start:end]) or ask_quotes.cited(lead[end:])[:1]
        out += [lead[at:start], told(lead[start:end], [places[n] for n in refs if n in places], latest)]
        at = end
    return "".join(out) + lead[at:]


def period(title: str) -> str:
    """《耐克2026财年第三季度报告（截至2026年2月）》说的是「截至2026年2月那一季」。标题是 notices 按报告期统一写的。"""
    quarter = _QUARTER.search(title)
    if (until := _UNTIL.search(title)) and (quarter or "季度" in title):
        return f"截至{until[1]}那一季"
    if quarter:
        return quarter[1]
    if half := _HALF.search(title):
        return f"{half[1]}年上半年"
    return year[0] if (year := _YEAR.search(title)) else ""
