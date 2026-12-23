"""官方名录：问题里点名的一家公司，在哪个交易所、代码多少、到披露网站查它的财报要用什么编号。

A 股和港股查巨潮的搜索接口（两边的代码和简体简称都有），港股再到披露易换它自己的编号；美股查美国证监会的代码表。
名字和代码多半是模型从问题里认出来的（on_request），代码它会记错，所以和名录对过才算：名字一字不差的优先；对不上的
（「蜜雪冰城」在交易所叫「蜜雪集团」）按代码找，名录上的名字得像同一家。
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from urllib.parse import urlencode

from researchlib.filings.notices import CNINFO, HKEX, SEC_DIRECTORY, Get, ListingError

SEARCH = f"{CNINFO}/new/information/topSearch/query"
HKEX_STOCKS = f"{HKEX}/search/prefix.do"
SEC_TICKERS = "https://www.sec.gov/files/company_tickers.json"

_CJK = re.compile(r"[一-鿿]")
# 到处都有的字，不能拿来说两个名字像。
_COMMON = re.compile(
    r"有限公司|股份|集团|控股|公司|中国|国际|科技|技术|电子|汽车|银行|证券|保险|医药|生物|食品|能源|材料|网络|信息|软件"
    r"|智能|传媒|文化|教育|环境|环保|实业|发展|投资|工业|制造|电器|饮料|餐饮|服饰|物流|航空|地产|置业|物业|新材|药业"
    r"|制药|医疗|健康|数据|通信|半导体|光电|股票")
_COMMON_EN = frozenset(
    "the inc corp co company ltd limited plc holdings holding group corporation incorporated sa nv ag se adr ads class "
    "common stock new de of and &".split())


@dataclass(frozen=True)
class Listed:
    market: str  # hk、cn、us
    code: str
    name: str  # 名录上的简称，去掉尾巴上的「-W」「Ａ」；美股是英文全名
    org: str  # 到披露网站查公告用的编号，同 notices.Company.org

    @property
    def ticker(self) -> str:
        """公司表里的代码。美股的后面加「.US」：NOW、ALL、KEY 这些代码是英文里的常用词，光写代码会认进每篇英文文章。"""
        if self.market == "cn":
            return f"{self.code}.{'SH' if self.code.startswith('6') else 'SZ'}"
        return f"{self.code}.{self.market.upper()}"


def short_name(text: str) -> str:
    """「小米集团-W」「万科Ａ」「*ST 某某」→「小米集团」「万科」「某某」。"""
    name = re.sub(r"\s+", "", unicodedata.normalize("NFKC", text or ""))
    name = re.sub(r"^(?:\*?ST|XD|XR|DR|[NC](?=[一-鿿]))", "", name)
    return re.sub(r"(?:[-－](?:SW|[A-Z])|(?<=[一-鿿])[AB])$", "", name)


def alike(official: str, names: Iterable[str]) -> bool:
    """名录上的中文名和问题里的写法像不像同一家：去掉「集团」「科技」这些到处都有的词，还有连着的两个字一样。"""
    left = _COMMON.sub(" ", official)
    pairs = {left[at:at + 2] for at in range(len(left) - 1) if " " not in left[at:at + 2]}
    return any(pair in _COMMON.sub(" ", name) for name in names for pair in pairs)


def words_of(title: str) -> list[str]:
    """英文名里认得出是谁的那几个词。"""
    plain = re.sub(r"[’'.]", "", unicodedata.normalize("NFKC", title or "").casefold())
    return [word for word in re.findall(r"[a-z0-9]+", plain) if word not in _COMMON_EN]


def alike_en(official: str, said: str) -> bool:
    """「PROCTER & GAMBLE Co」和「The Procter & Gamble Company」：少的那边的词，多的那边从头起都有。"""
    first, second = sorted((words_of(official), words_of(said)), key=len)
    return bool(first) and second[: len(first)] == first


def _found(payload: bytes, site: str):
    try:
        return json.loads(payload)
    except ValueError as exc:
        raise ListingError(f"{site}的名录回的不是 JSON（{type(exc).__name__}）") from None


def _cninfo(word: str, get: Get) -> list[dict]:
    rows = _found(get(SEARCH, {"keyWord": word, "maxNum": 10}), "巨潮")
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ListingError("巨潮的名录格式变了")
    return [row for row in rows if row.get("category") in {"A股", "港股"} and row.get("delisted") != "true"]


def _hkex_org(code: str, get: Get) -> str:
    query = urlencode({"callback": "callback", "lang": "ZH", "type": "A", "name": code, "market": "SEHK"})
    payload = get(f"{HKEX_STOCKS}?{query}", None)
    data = _found(payload[payload.find(b"{"):payload.rfind(b"}") + 1], "披露易")
    for row in data.get("stockInfo") or []:
        if row.get("code") == code:
            return str(row["stockId"])
    return ""


def _china(names: list[str], code: str, get: Get) -> Listed | None:
    """A 股和港股。两地上市的取 A 股那一边：它的定期报告有季报，也更全。"""
    rows: list[dict] = []
    for name in names:
        rows = [row for row in _cninfo(name, get) if short_name(row.get("zwjc", "")) == name]
        if rows:
            break
    if not rows and code:
        rows = [row for row in _cninfo(code, get) if row.get("code") == code and alike(short_name(row["zwjc"]), names)]
    rows.sort(key=lambda row: row["category"] != "A股")
    for row in rows:
        found, name = str(row["code"]), short_name(row["zwjc"])
        if row["category"] == "A股" and found[0] in "036":  # 北交所的公告巨潮另外放
            return Listed("cn", found, name, str(row["orgId"]))
        if row["category"] == "港股" and (org := _hkex_org(found, get)):
            return Listed("hk", found, name, org)
    return None


def _america(english: str, code: str, get: Get) -> Listed | None:
    data = _found(get(SEC_TICKERS, None), "美国证监会")
    if not isinstance(data, dict):
        raise ListingError("美国证监会的名录格式变了")
    rows = [row for row in data.values() if alike_en(row["title"], english)]
    # 代码也对得上的优先，再是名字一个词不差的。都没有，只剩名字开头一样的：几家公司都这样开头就分不出是哪一家
    # （「American」）。一家公司几类股票、几个代码，编号是同一个，取排在前面的（表按市值排）。
    best = ([row for row in rows if row["ticker"] == code.replace(".", "-")]
            or [row for row in rows if words_of(row["title"]) == words_of(english)] or rows)
    if len({row["cik_str"] for row in best}) != 1:
        return None
    return Listed("us", best[0]["ticker"], best[0]["title"], str(best[0]["cik_str"]))


def look_up(names: Iterable[str], english: str, market: str, code: str, get: Get) -> Listed | None:
    """在名录里找到这一家。names 是中文写法，问题里写的在前。找不到、对不上是 None；网站连不上照抛。"""
    code = code.strip().upper()
    if market == "us":
        return _america(english, code, get)
    chinese = [name for name in dict.fromkeys(short_name(name) for name in names) if _CJK.search(name)]
    digits = re.sub(r"\D", "", code)
    return _china(chinese, digits.zfill(5) if market == "hk" and digits else digits, get)


def by_ticker(ticker: str, get: Get) -> Listed | None:
    """公司表里已经有代码的：「601318.SH」「02269.HK」「LLY」，不用对名字。"""
    code, _, market = ticker.strip().upper().partition(".")
    if market in {"SH", "SZ"}:
        row = next((row for row in _cninfo(code, get) if row["code"] == code and row["category"] == "A股"), None)
        return Listed("cn", code, short_name(row["zwjc"]), str(row["orgId"])) if row else None
    if market == "HK":
        code = code.zfill(5)
        org = _hkex_org(code, get)
        return Listed("hk", code, "", org) if org else None
    if not re.fullmatch(r"[A-Z]{1,5}(?:\.[AB])?|[A-Z]{1,5}\.US", ticker.strip().upper()):
        return None  # 日本、欧洲这些别处上市的
    code = ticker.strip().upper().removesuffix(".US").replace(".", "-")
    for row in _found(get(SEC_TICKERS, None), "美国证监会").values():
        if row["ticker"] == code:
            return Listed("us", code, row["title"], str(row["cik_str"]))
    return None


def fiscal_year_end(org: str, get: Get) -> int:
    """美股的财年在几月结束。按周算的公司写的是那一天（1 月 31 日前后），落在月头几天的算上个月。"""
    said = str(_found(get(f"{SEC_DIRECTORY}CIK{int(org):010d}.json", None), "美国证监会").get("fiscalYearEnd") or "")
    if not re.fullmatch(r"\d{4}", said):
        return 12
    month, day = int(said[:2]), int(said[2:])
    return (month - 2) % 12 + 1 if day <= 7 else month
