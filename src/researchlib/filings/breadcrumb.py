"""这一段在财报的哪一节，写在页面上出处那一行里。

美股财报的小标题是英文，「管理层讨论与分析 › GROSS MARGIN〔毛利〕 › THIRD QUARTER OF FISCAL 2026 COMPARED TO THIRD
QUARTER OF FISCAL 2025」太长，原来整个不写。12-24 问耐克的毛利率，三处原文出自同一份财报：一处讲这一季，一处讲前九个月，
一处只讲北美，页面上看着像是自相矛盾。讲哪个地区、哪一季的换成中文，写得下。认不出来的照原样。
"""

from __future__ import annotations

import re

BETWEEN = " › "

# 程序配过中文的小标题：「GROSS MARGIN〔毛利〕」「Note 11. Stockholders’ Equity〔股东权益〕」。
_GLOSSED = re.compile(r"(?:Note (?P<note>\d{1,2})\b)?[^〔〕]*〔(?P<zh>[^〔〕]+)〕", re.I)
_AGAINST = re.compile(r",? (?:as )?(?:compared (?:to|with)|versus|vs\.?) ", re.I)
_LENGTHS = tuple((re.compile(rf"\b(?:{rule})\b", re.I), zh) for rule, zh in (
    ("first quarter", "第一季度"), ("second quarter", "第二季度"), ("third quarter", "第三季度"),
    ("fourth quarter", "第四季度"), (r"(?:first )?nine[ -]months?|three (?:fiscal )?quarters", "前九个月"),
    (r"(?:first )?six[ -]months?|two (?:fiscal )?quarters", "前六个月"), ("three months|quarter", "这一季"),
    ("years?", "全年"),
))
# 说是哪一期的字：去掉它们还剩别的字的，那个标题还讲了别的，照原样。
_DATING = re.compile(
    r"\b(?:results? of operations|operating results of|results|fiscal|current|prior|period|ended|for|the|of|and"
    r"|jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?"
    r"|nov(?:ember)?|dec(?:ember)?|\d{1,2}|20\d\d)\b|[\s,.–—-]", re.I)
_YEARS = re.compile(r"20\d\d")
_PRIOR = re.compile(r"\bprior[ -]year\b", re.I)
_NAMES = {
    "north america": "北美", "latin america": "拉美", "americas": "美洲", "united states": "美国", "canada": "加拿大",
    "europe": "欧洲", "emea": "欧洲、中东和非洲", "europe, middle east & africa": "欧洲、中东和非洲",
    "europe, middle east and africa": "欧洲、中东和非洲", "asia pacific": "亚太", "asia-pacific": "亚太",
    "asia pacific & latin america": "亚太和拉美", "rest of asia pacific": "亚太其他地区", "china": "中国",
    "greater china": "大中华区", "japan": "日本", "international": "国际", "rest of world": "其他地区",
    # 好几家公司都这么写的几节。业务的名字（Google Services）照原样。
    "business overview": "业务概况", "recent developments": "近期进展", "quarterly highlights": "本季要点",
    "quarterly financial highlights": "本季要点", "quarterly results": "季度业绩",
    "year-to-date results": "年初至今的业绩",
    "factors impacting our business": "影响业务的因素",
    "key factors affecting our results of operations": "影响业绩的主要因素",
    "financial results": "业绩", "financial performance": "业绩", "results of operations": "业绩",
    "consolidated results of operations": "合并业绩", "segment results": "分部业绩",
    "business segment results": "分部业绩",
    "segments": "分部", "operating segments": "分部", "products": "产品", "services": "服务",
    "products and services performance": "产品和服务的表现", "products gross margin": "产品的毛利率",
    "services gross margin": "服务的毛利率", "operating income and operating margin": "经营利润和利润率",
    "financial condition": "财务状况", "liquidity and capital resources": "流动性和资金来源",
    "cash flows": "现金流",
    "material cash requirements": "重大的现金需求", "share repurchase program": "股份回购计划",
    "capital return program": "股东回报计划", "dividends": "股息", "allowance for credit losses": "信用损失准备",
    "non-gaap financial measures": "非 GAAP 指标", "taxation": "税务", "outlook": "展望",
}
# 「B. Liquidity and Capital Resources」「2. Segments」前面的编号，认名字的时候不看。
_NUMBERED = re.compile(r"(?:[a-z]\.|\(?\d{1,2}[.)])\s*", re.I)


def innermost(heading: str, most: int) -> str:
    """最里面的两层：「毛利 › 第三季度比上年同期」。两层加起来比 most 个字长的，只写最里面一层。"""
    parts = [_said(part.strip()) for part in heading.split(BETWEEN)][-2:]
    shown = BETWEEN.join(parts)
    return shown if len(shown) <= most else parts[-1]


def _said(part: str) -> str:
    if glossed := _GLOSSED.fullmatch(part):
        return f"附注{glossed['note']} {glossed['zh']}" if glossed["note"] else glossed["zh"]
    numbered = _NUMBERED.match(part)
    return _NAMES.get(part[numbered.end() if numbered else 0:].lower()) or _compared(part) or part


def _compared(part: str) -> str:
    """「THIRD QUARTER OF FISCAL 2026 COMPARED TO THIRD QUARTER OF FISCAL 2025」→「第三季度比上年同期」。

    只认和上年同一期比的；和上一季比的、还讲了别的的，是空的。
    """
    against = _AGAINST.search(part)
    if against is None:
        return ""
    now, before = part[: against.start()], part[against.end():]
    years = _YEARS.findall(now)[-1:] + _YEARS.findall(before)[-1:]
    before, last_year = _PRIOR.subn("", before)
    if not (last_year or len(years) == 2 and int(years[0]) == int(years[1]) + 1):
        return ""
    found, left = [], now
    for rule, zh in _LENGTHS:
        if at := rule.search(left):
            found.append((now.find(at[0]), zh))
            left = left.replace(at[0], " ")
    if _DATING.sub("", left):
        return ""
    if not found or [zh for _at, zh in found] == ["全年"]:
        return "全年比上年"
    same = _lengths(before)
    if same and same != _lengths(now):
        return ""
    return "和".join(zh for _at, zh in sorted(found)) + "比上年同期"


def _lengths(text: str) -> list[str]:
    return [zh for rule, zh in _LENGTHS if rule.search(text)]
