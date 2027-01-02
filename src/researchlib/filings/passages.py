"""英文财报整份配一份中文（research-filings-translate）：阅读页上中文在上，英文小字在下。

官方的正文一个字不动，中文另存（迁移 066），打开页面只查表，不调模型。Zhilin 2027-01-02 看过价钱定的：网站上的英文
财报全译，以后新出的当晚译。

便宜靠四样，合起来约是译制那条路（最高档思考、每段带上下文）的六分之一：
- 多数段关着思考译，八成的钱花在思考上。讲「多了少了、因为什么」的段（intricate，占两成）用低档思考：关着思考会把「去年
  有一笔收益、今年没有」说反，核数查不出来，再请模型校对也常看不出。
- 关着思考容易错的几样交给程序：只写了数的金额先配上单位（prepared），译完核数、核单位、核几个科目（faults），不对的
  段换低档思考重译一次，还不对就只摆英文。
- 一模一样的段只译一次：同一家公司几年的年报里，风险因素、会计政策大半照抄。按段认（key），几份共用。
- 一次请求带上六千个字母，说明和叫法在前面不变，走缓存价。

叫法一家公司定一次（filing_terms）：店、会员、分部叫什么，几份财报、正文和表格照着用，不然一份里就有「仓库」「仓储店」
两种。常用的科目照网站的词表（glossary），词表没有的小标题、行名和叫法一起译。

    research-filings-translate --dry-run          # 有几份没译、多少字母，估多少钱，不调模型
    research-filings-translate --recent           # 每家最近一份年报和最近一期
    research-filings-translate --article-id 27461 --show   # 只印不存：改了说明先看一份
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace

from researchlib import llm_batch
from researchlib.ask_chinese import PROMPT, wrong
from researchlib.ask_model import FAST_EFFORT
from researchlib.config import Settings
from researchlib.db import prepare
from researchlib.deepseek import DEEPSEEK_NO_THINKING
from researchlib.failures import clear_failure, cooling_sql
from researchlib.filings import glossary
from researchlib.filings.article import Part, _rows_zh, _title_zh, is_english, parse, scales_of
from researchlib.llm import LLMError, chat, llm_configured
from researchlib.llm_provider import PROVIDER_DEEPSEEK
from researchlib.visibility import visible_sql

KIND = "filing_zh"
LOCK = "research-filings-translate:"
# VERSION 加一，每一份重新过一遍：没译成的、照现在的 faults 查出不对的重译，别的不动。要把译过的重译，再加讲增减原因的段
# （INTRICATE）或者别的段（PLAIN）自己的版本：全部重译一遍六十来元。
VERSION = 3
PLAIN, INTRICATE = 1, 2
# 一份里还有段没译成的，第二晚再试一次。
TRIES = 2
LIMIT = 30
# 一次请求带多少个字母的正文、几条小标题和行名，定叫法的时候给多少正文。
BATCH, NAMED_AT_ONCE, OPENING = 6000, 150, 24000
# 一份里几次请求同时发。几份同时译的，一共多少路由 RESEARCH_LLM_CONCURRENCY 管。
LANES = 8
# 估价用，非高峰价，每百万个字母几元：关着思考的（开市客 2026 财年年报整份 6 分钱，连同定叫法、重译的），低档思考的。
YUAN_PLAIN, YUAN_INTRICATE = 1.4, 4.3

# 照网站词表的叫法，正文和表格才对得上。
CALLED = {
    "operating income": "经营利润", "net income": "净利润", "total revenue": "总收入", "net sales": "净销售收入",
    "operating margin": "经营利润率", "comparable sales": "同店销售", "SG&A": "销售及管理费用",
    "general and administrative": "管理费用", "sales and marketing": "销售费用",
    "cost of sales": "销售成本", "capital expenditures": "资本开支", "free cash flow": "自由现金流",
    "dividends": "股息", "dividend rate": "每股股息",
}
NAMES = """给一家公司的财报定好中文叫法，后面分批翻译正文时照着用，前后才一致。读者是做投资的中文读者。

输入里 names 是这家公司已经定好的叫法，heads 是小标题，rows 是表格的行名，text 是正文开头（有的时候不给）。只交回一个
JSON 对象：{"heads": {"英文": "中文"}, "rows": {"英文": "中文"}, "names": {"英文": "中文"}}

- heads、rows 每一条都要有，键照抄。「Item 1—Business」写「第1项 业务」。写着「(amounts in millions …)」的，标题里省掉。
  行名写财报里通行的说法；人名、产品名、没有通行中文的公司名照抄英文。
- 给了 text 才写 names：正文里反复出现、不定下来就会译得前后不一的，它的店叫什么，业务、分部、会员等级、产品大类叫什么，
  最多 30 个。英文写小写单数（专有名词照原样）。有通行中文的用中文，没有的留英文。会计科目不用列。
  没给 text 的 names 写 {}。
- 已经定好的照着用。"""
RULES = """

这一回是同一份财报里接着的正文，一号是一段。另外几条：
- 下面「叫法」里有的词，照它写，前后一致。公司自己写「we」「the Company」的，写「我们」「公司」。
- gross margin 后面说涨跌几个基点、百分之几的是「毛利率」；后面跟着金额的是「毛利」：「positively impacted gross margin
  by $85〔百万美元〕」是「使毛利增加 8,500万美元」。
- 3,200〔千〕 是 320万。「Gold members represented 3,200〔千〕 of total members」写「会员中有 320万 是金卡会员」。
- 去年、前年各一个数的，写清哪一年是哪个数；几块业务加起来占多少的，写「合计」；or 连着的几样是其中之一，别写成全都是。
- 读着要像中文写的：不写「这来自」「被……所抵消」「受到……的正面影响」，写「主要是」「……带来增长」；partially offset by
  写「但……，抵消了一部分」。
- the absence of、lapping 说的是上一年有、今年没有：「primarily due to the absence of a $30 million gain from the sale
  of our mill in fiscal 2025」写「主要是 2025 财年有一笔出售工厂的 3,000万美元收益，这一期没有」。「The effect of …
  decreased by $5 million compared to the prior year」少的是这项影响，别写成它让什么少了 500万美元。
- 原文没写 fiscal 的不加「财年」。只写译文，原文没给的数、没说清的事不在译文里解释。

叫法：
"""
AGAIN = "\n\n这一段上一次的译文有错（{}）。对着原文重译，别的规矩照旧。"

_ENGLISH = re.compile(r"[A-Za-z]{3}")
_HAN = re.compile("[\u4e00-\u9fff]")
_NUMBER = r"\d{1,3}(?:,\d{3})++"
# 前一个数以百万计，后面是每股多少：「$2,458 or $5.54 per share」。glossary.scaled 看见 per share 就不配了。
_BEFORE_A_SHARE = re.compile(rf"(\${_NUMBER})(?= or \$\d+\.\d\d per share)")
_THOUSANDS = re.compile(rf"({_NUMBER})〔千〕")
# 「Selling, general…⁽¹⁾」「Total paid members¹」行名末尾的注号。
_FOOTNOTE = re.compile(r"[\s¹²³⁴⁵⁶⁷⁸⁹⁰⁽⁾:*]+$")
_POINTS = {word: str(at) for at, word in enumerate(
    "one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen".split(), 1)}
_POINT_WORD = re.compile(
    rf"\b({'|'.join(_POINTS)})(?=(?: (?:to|and|or) (?:{'|'.join(_POINTS)}))? (?:basis points?|percent)\b)")
# 「28 and 44 basis points」「上升0.28和0.44个百分点」：单位只写在最后一个后面，每个都有。
_SMALL = r"(?<![\d.,$€£¥])\d{1,3}(?:\.\d+)?"
_LISTED = re.compile(rf"{_SMALL}(?:(?:,? (?:and|or|to) |, ){_SMALL})+ (percent|basis points|percentage points)\b")
_LISTED_ZH = re.compile(rf"{_SMALL}个?(?:\s?[、和及或至到]\s?{_SMALL})+\s?(个百分点|个基点|%)")
# 「$(902) million」是亏了、付出去 9.02 亿。中文写「亏损9.02亿」「-9.02亿」都对，没写是亏是付的不对。
_AMOUNT = r"\d[\d,]*+(?:\.\d+)?"
_NEGATIVE = re.compile(rf"\$\s?\(({_AMOUNT})\)")
_NEGATIVE_ZH = re.compile(rf"(?:[-－−–]\s?|[(（])((?:US\$|\$)?\s?{_AMOUNT})[)）]?(?=\s?[万亿]|\s?美元)")
_LOST = re.compile("[-－−–亏损负减降支付出用耗(（]")
_TEEN = re.compile(r"\b(eleven|twelve|thirteen|fourteen|fifteen)\b")
# 原文说的是这一样，译文里就得有这几个字：关着思考时把 operating income 译成过「营业收入」。
_MUST_SAY = (
    (re.compile(r"(?<![A-Za-z-])(?<!other )(?<!indirect )operating income\b(?! tax)", re.I),
     re.compile("(?:经营|营业)(?:利润|亏损)"),
     "operating income 是「经营利润」"),
    (re.compile(r"(?<!selling, )(?<!sales, )(?<!marketing, )(?<!marketing and )\bgeneral and administrative", re.I),
     re.compile("(?<!销售及)(?<!销售和)(?:管理|行政)"), "general and administrative 是「管理费用」，不含销售"),
    (re.compile(r"gross margin by \$", re.I), re.compile("毛利(?!率)"), "gross margin 后面是金额，是「毛利」"),
)


# 讲多了少了、因为什么、跟什么比的：写着数，又有两处以上说增减、原因。12,810 段、586 万个字母，占两成。
_FIGURE = re.compile(r"[$€£¥]\s?\d|RMB\s?\d|\d\s?%|basis points")
_MOVED = re.compile(r"\b(?:increas|decreas|declin|higher|lower|grew|growth|fell|rose|offset|absence of|lapping"
                    r"|driven by|due to|compared (?:to|with)|versus)", re.I)
# 译文里夹着对原文的说明：「为多少，原文未直接给出」。
_ASIDE = re.compile("原文|译文")
_OF_TEXT = re.compile(r"\boriginal (?:text|language|document)|\bEnglish\b", re.I)


def intricate(text: str) -> bool:
    return _FIGURE.search(text) is not None and len(_MOVED.findall(text)) >= 2


def key(text: str, code: str = "") -> str:
    """一段按它自己的字认；小标题、行名的意思各家不一样（耐克的 Equipment 是器材），前面接公司代码。"""
    return hashlib.md5((f"{code}\n{text}" if code else text).encode(), usedforsecurity=False).hexdigest()


# ---- 要译的是哪几段 ------------------------------------------------------------------------------


@dataclass(frozen=True)
class Prepared:
    """一份财报里要配中文的：正文（第几块 → 配好单位的原文），词表里没有的小标题、行名。"""

    texts: dict[int, str]
    heads: tuple[str, ...]
    rows: tuple[str, ...]


def prepared(parts: list[Part]) -> Prepared:
    texts: dict[int, str] = {}
    heads, rows = [], []
    counted: list[str] | None = None  # 这一章以千计的表里的行名：付费会员、家庭卡持卡人
    for at, (part, scale) in enumerate(zip(parts, scales_of(parts), strict=True)):
        if part.kind == "h":
            if part.level <= 2:
                counted = None
            if _ENGLISH.search(part.text) and not any(_title_zh(part.text)):
                heads.append(part.text)
        elif part.kind == "t":
            names = [row[0] for row in part.rows if row]
            if "以千计" in part.columns[0] + part.text:
                counted = [_FOOTNOTE.sub("", name) for name in names if len(name) > 3]
            rows += [name for name, zh in zip(names, _rows_zh(part), strict=False) if not zh and _ENGLISH.search(name)]
        elif part.kind == "p" and _ENGLISH.search(part.text) and not _mostly_chinese(part.text):
            text = part.text
            if scale:
                unit = glossary.unit_zh(f"in {scale}s", "$")
                text = _BEFORE_A_SHARE.sub(rf"\1〔{unit}〕", glossary.scaled(text, scale))
            texts[at] = _in_thousands(text, counted) if counted else text
    return Prepared(texts, tuple(dict.fromkeys(heads)), tuple(dict.fromkeys(rows)))


def _mostly_chinese(text: str) -> bool:
    return len(_HAN.findall(glossary.as_filed(text))) * 3 > len(re.findall("[A-Za-z]", text))


def _in_thousands(text: str, counted: Iterable[str]) -> str:
    """「represented 42,300, 38,700, and 35,400 of total paid members」：总数在以千计的表里，它的一部分也以千计。"""
    for name in counted:
        if name and name.lower() in text.lower():
            text = re.sub(
                rf"(?:{_NUMBER}(?:,? and |, )?)+(?= of (?:the )?(?:total )?{re.escape(name)}\b)",
                lambda found: re.sub(_NUMBER, r"\g<0>〔千〕", found[0]), text, flags=re.I)
    return text


# ---- 译得对不对 ----------------------------------------------------------------------------------


def _each(found: re.Match) -> str:
    return re.sub(rf"({_SMALL})个?", lambda one: f"{one[1]} {found[1]}", found[0].removesuffix(found[1]).rstrip())


def _countable(text: str) -> str:
    """核数用：「42,300〔千〕」写成 42,300,000，「thirteen basis points」写成 13。财报里的 ¥ 都是日元（丰田、星巴克、
    伯克希尔），中国公司写 RMB。"""
    text = _THOUSANDS.sub(r"\1,000", text)
    text = _TEEN.sub(lambda found: _POINTS[found[1]], _POINT_WORD.sub(lambda found: _POINTS[found[1]], text))
    text = re.sub(r"(\d) basis point\b", r"\1 basis points", text)
    text = re.sub(r"\bHK \$", "HK$", _NEGATIVE.sub(r"$\1", text)).replace("¥", "JPY ")
    text = re.sub(rf"({_AMOUNT}) NT dollars", r"NT$\1", re.sub(rf"({_AMOUNT}) US dollars?", r"$\1", text))
    return _LISTED.sub(_each, text)


def faults(text: str, chinese: str) -> list[str]:
    """这一段译文哪里不对：数、单位、几个科目。没有不对的是空的。"""
    if not chinese:
        return ["没有交回来"]
    # 「42,300 人」：以千计的已经写全了，原文没写的单位有「人」「家」不算错。
    counted = _LISTED_ZH.sub(_each, chinese)
    bad = []
    if _NEGATIVE.search(text):
        counted = _NEGATIVE_ZH.sub(r"\1", counted)
        bad += [] if _LOST.search(chinese) else ["括号里的是负数，写明是亏损、付出"]
    bad += [one for one in wrong(_countable(text), counted) if "是多少什么" not in one]
    for number in re.findall(rf"\$({_NUMBER})〔", text):
        # 「$2,458〔百万美元〕」照抄成「2,458美元」，差一百万倍。
        if re.search(rf"(?<![\d,.]){re.escape(number)}\s?美元|\$\s?{re.escape(number)}(?!\s?[百千万亿,\d])", chinese):
            bad.append(f"{number} 没写是多少万、多少亿")
    bad += [why for said, must, why in _MUST_SAY if said.search(text) and not must.search(chinese)]
    if _ASIDE.search(chinese) and not _OF_TEXT.search(text):
        bad.append("译文里夹着说明，只写译文")
    return bad


# ---- 问模型 --------------------------------------------------------------------------------------


@dataclass
class Done:
    """一份译出来的：正文（原文 → 中文）、没译成的（原文 → 哪里不对）、小标题和行名、叫法。"""

    texts: dict[str, str] = field(default_factory=dict)
    wrong: dict[str, list[str]] = field(default_factory=dict)
    names: dict[str, str] = field(default_factory=dict)
    terms: dict[str, str] = field(default_factory=dict)
    again: int = 0
    why: str = ""  # 重译的头几样原因，印在日志里


def _ask(settings: Settings, system: str, given: Mapping, usage: dict) -> dict:
    reply, _model = chat(settings, [
        {"role": "system", "content": system},
        {"role": "user", "content": json.dumps(given, ensure_ascii=False)}], usage=usage, json_object=True)
    try:
        data = json.loads(reply)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _said(data: Mapping, name: str) -> dict[str, str]:
    found = data.get(name)
    return {str(one): zh.strip() for one, zh in found.items() if isinstance(zh, str)} if isinstance(found, dict) else {}


def _batches(texts: Sequence[str], size: int) -> list[list[str]]:
    found: list[list[str]] = [[]]
    for text in texts:
        if found[-1] and sum(map(len, found[-1])) + len(text) > size:
            found.append([])
        found[-1].append(text)
    return [batch for batch in found if batch]


def translate(
    settings: Settings, company: str, texts: Sequence[str], heads: Sequence[str], rows: Sequence[str], usage: dict,
    *, terms: Mapping[str, str] | None = None, opening: str = "",
) -> Done:
    """译这几段、这几条小标题和行名。terms 是这家公司定好的叫法，还没定过的（None）照 opening 先定。"""
    light = replace(settings, llm_effort=FAST_EFFORT.get(settings.llm_provider, settings.llm_effort))
    plain = replace(settings, llm_effort=DEEPSEEK_NO_THINKING) if settings.llm_provider == PROVIDER_DEEPSEEK else light
    done = Done(terms=dict(terms or {}))
    spent: list[dict] = []
    lost: list[LLMError] = []

    def ask(using: Settings, system: str, given: Mapping) -> dict:
        spent.append(mine := {})
        try:
            return _ask(using, system, given, mine)
        except LLMError as exc:
            if llm_batch.fatal(exc):
                raise
            lost.append(exc)  # 一次请求没成，别的照样收；这几段当没交回来，单独再问一次
            return {}

    def name(batch: Sequence[tuple[str, str]], using: Settings, text: str = "") -> dict:
        given = {"names": done.terms}
        given |= {kind: [one for what, one in batch if what == kind] for kind in ("heads", "rows")}
        return ask(using, NAMES + f"\n\n公司：{company}", given | ({"text": text} if text else {}))

    wanted = [*(("heads", one) for one in heads), *(("rows", one) for one in rows)]
    lots = [wanted[at:at + NAMED_AT_ONCE] for at in range(0, len(wanted), NAMED_AT_ONCE)]
    try:
        with ThreadPoolExecutor(LANES) as pool:
            replies = []
            if terms is None:
                replies.append(name(lots.pop(0) if lots else [], light, opening[:OPENING]))
                done.terms = {english: zh for english, zh in _said(replies[0], "names").items() if zh}
            replies += pool.map(lambda lot: name(lot, plain), lots)
            for kind, one in wanted:
                done.names[one] = next((zh for reply in replies if (zh := _said(reply, kind).get(one))), "")
            told = "\n".join(f"- {english}：{zh}" for english, zh in {**done.terms, **CALLED}.items())
            system = PROMPT + RULES + told

            def first(batch: list[str]) -> dict[str, str]:
                using = light if intricate(batch[0]) else plain
                reply = ask(using, system, {str(at): text for at, text in enumerate(batch, 1)})
                return {text: _clean(reply.get(str(at))) for at, text in enumerate(batch, 1)}

            def again(text: str) -> str:
                why = "；".join(done.wrong[text])
                return _clean(ask(light, system + AGAIN.format(why), {"1": text}).get("1"))

            batches = [batch for hard in (True, False)
                       for batch in _batches([text for text in texts if intricate(text) is hard], BATCH)]
            for found in pool.map(first, batches):
                done.texts |= found
            if lost and not any(done.texts.values()):
                raise lost[0]
            done.wrong = {text: bad for text, zh in done.texts.items() if (bad := faults(text, zh))}
            done.again = len(done.wrong)
            if why := Counter(re.sub(r"[\d,.]+", "N", one) for bad in done.wrong.values() for one in bad):
                done.why = f"（{'；'.join(f'{one} {count}' for one, count in why.most_common(3))}）"
            for text, zh in zip(list(done.wrong), list(pool.map(again, list(done.wrong))), strict=True):
                done.texts[text] = zh
                if bad := faults(text, zh):
                    done.wrong[text] = bad
                else:
                    del done.wrong[text]
    finally:
        for mine in spent:
            for what, tokens in mine.items():
                usage[what] = usage.get(what, 0) + tokens
    return done


def _clean(chinese: object) -> str:
    return re.sub(r"〔[^〔〕]*〕", "", chinese).strip() if isinstance(chinese, str) else ""


# ---- 存和取 --------------------------------------------------------------------------------------


def _kept(conn, keys: Iterable[str], *, version: int = 0) -> dict[str, str]:
    """存着的：{key: 中文}，中文可能是空的。"""
    rows = conn.execute(
        "SELECT source_md5, chinese FROM filing_passages WHERE source_md5 = ANY(%s) AND version >= %s",
        (list(keys), version)).fetchall()
    return {row["source_md5"]: row["chinese"] for row in rows}


def _put(conn, rows: Iterable[tuple[str, str, int, str]]) -> None:
    """(key, 中文, 版本, 哪里不对)。这一次没译成的，同一版译过的留着接着用，旧版的不留：换版本就是因为旧的会错。"""
    with conn.cursor() as cursor:
        # 几份同时存，同一段先后次序一样才不会互相等。
        cursor.executemany(
            """
            INSERT INTO filing_passages AS kept (source_md5, chinese, version, wrong) VALUES (%s, %s, %s, %s)
            ON CONFLICT (source_md5) DO UPDATE SET
              chinese = CASE WHEN EXCLUDED.chinese = '' AND kept.version >= EXCLUDED.version
                        THEN kept.chinese ELSE EXCLUDED.chinese END,
              version = EXCLUDED.version, wrong = EXCLUDED.wrong, updated_at = now()
            """,
            sorted(set(rows)))


@dataclass(frozen=True)
class Chinese:
    """阅读页上配的中文：正文第几块的，和词表里没有的小标题、行名的。"""

    texts: Mapping[int, str] = field(default_factory=dict)
    names: Mapping[str, str] = field(default_factory=dict)


def shown(conn, parts: list[Part], code: str) -> Chinese:
    """打开阅读页时取存着的中文，不调模型。不是英文财报的是空的。"""
    if not is_english(parts):
        return Chinese()
    mine = prepared(parts)
    texts = {at: key(text) for at, text in mine.texts.items()}
    names = {name: key(name, code) for name in (*mine.heads, *mine.rows)}
    kept = _kept(conn, {*texts.values(), *names.values()})
    return Chinese({at: zh for at, one in texts.items() if (zh := kept.get(one))},
                   {name: zh for name, one in names.items() if (zh := kept.get(one))})


def waiting(conn, limit: int, only: Sequence[int] = (), *, recent: bool = False) -> list[dict]:
    """还没译的英文财报，各家最近的在前；only 是点名的几份，recent 只要每家最近一份年报和最近一期。"""
    return conn.execute(
        f"""
        WITH filed AS (
          SELECT a.id, a.title, a.body_md, a.published_at, a.raw_meta ->> 'company' AS company,
                 a.raw_meta ->> 'code' AS code, md5(a.body_md) AS body_md5,
                 a.raw_meta ->> 'period' = 'FY' AS whole_year,
                 row_number() OVER (PARTITION BY a.raw_meta ->> 'code', a.raw_meta ->> 'period' = 'FY'
                                    ORDER BY a.published_at DESC, a.id DESC) AS nth,
                 row_number() OVER (PARTITION BY a.raw_meta ->> 'code'
                                    ORDER BY a.published_at DESC, a.id DESC) AS latest
          FROM articles a JOIN sources s ON s.id = a.source_id AND s.enabled
          WHERE a.source_id = 'company-filings' AND a.raw_meta ->> 'market' = 'us' AND {visible_sql("a")}
        )
        SELECT f.id, f.title, f.body_md, f.company, f.code, f.body_md5
        FROM filed f LEFT JOIN filing_passage_runs r ON r.article_id = f.id
        WHERE CASE WHEN %(named)s THEN f.id = ANY(%(only)s) ELSE
          (r.article_id IS NULL OR r.version < %(version)s OR r.body_md5 <> f.body_md5
           OR r.left_over > 0 AND r.tries < %(tries)s)
          AND (NOT %(recent)s OR f.latest = 1 OR f.nth = 1 AND f.whole_year)
          AND {cooling_sql(KIND, "f.id")} END
        ORDER BY f.latest, f.published_at DESC, f.id DESC LIMIT %(limit)s
        """,
        {"named": bool(only), "only": list(only), "version": VERSION, "tries": TRIES, "recent": recent,
         "limit": limit}).fetchall()


def _missing(conn, job: Mapping, *, force: bool = False) -> tuple[Prepared, list[str], list[str], list[str]]:
    """(这一份要配中文的, 还没有中文的段, 小标题, 行名)。没译成过的段算还没有，照现在的 faults 查出不对的也算：
    添一条规则、把 VERSION 加一，以前译错的自己重译。小标题、行名问过一次就不再问。"""
    mine = prepared(parse(job["body_md"]))
    texts = list(dict.fromkeys(mine.texts.values()))
    if force:
        return mine, texts, list(mine.heads), list(mine.rows)
    kept = _kept(conn, [*map(key, texts), *(key(name, job["code"]) for name in (*mine.heads, *mine.rows))],
                 version=PLAIN)
    again = _kept(conn, [key(text) for text in texts if intricate(text)], version=INTRICATE)
    have = {text: (again if intricate(text) else kept).get(key(text)) for text in texts}
    return (mine, [text for text, zh in have.items() if not zh or faults(text, zh)],
            [name for name in mine.heads if key(name, job["code"]) not in kept],
            [name for name in mine.rows if key(name, job["code"]) not in kept])


def one(conn, settings: Settings, job: Mapping, usage: dict, *, keep: bool = True, force: bool = False) -> str:
    """译一份。交回一行说译了多少的话；keep 是假的只印不存。"""
    mine, texts, heads, rows = _missing(conn, job, force=force)
    row = conn.execute("SELECT names FROM filing_terms WHERE code = %s AND version >= %s",
                       (job["code"], PLAIN)).fetchone()
    conn.commit()  # 等模型的时候不占着事务
    done = Done()
    if texts or heads or rows:
        done = translate(settings, job["company"], texts, heads, rows, usage, terms=row["names"] if row else None,
                         opening="\n".join(mine.texts.values()))
    if keep:
        _put(conn, [
            *((key(text), zh if text not in done.wrong else "", INTRICATE if intricate(text) else PLAIN,
               "；".join(done.wrong.get(text, ()))) for text, zh in done.texts.items()),
            *((key(name, job["code"]), zh if _HAN.search(zh) else "", PLAIN, "") for name, zh in done.names.items())])
        if row is None and done.terms:
            conn.execute(
                "INSERT INTO filing_terms AS kept (code, names, version) VALUES (%s, %s::jsonb, %s)"
                " ON CONFLICT (code) DO UPDATE SET names = EXCLUDED.names, version = EXCLUDED.version,"
                " updated_at = now() WHERE kept.version < EXCLUDED.version",
                (job["code"], json.dumps(done.terms, ensure_ascii=False), PLAIN))
        conn.execute(
            """
            INSERT INTO filing_passage_runs AS run (article_id, body_md5, version, left_over) VALUES (%s, %s, %s, %s)
            ON CONFLICT (article_id) DO UPDATE SET
              tries = CASE WHEN run.body_md5 = EXCLUDED.body_md5 AND run.version = EXCLUDED.version
                      THEN run.tries + 1 ELSE 1 END,
              body_md5 = EXCLUDED.body_md5, version = EXCLUDED.version, left_over = EXCLUDED.left_over,
              updated_at = now()
            """,
            (job["id"], job["body_md5"], VERSION, len(done.wrong)))
        clear_failure(conn, KIND, job["id"])
        conn.commit()
    else:
        print(json.dumps({"id": job["id"], "title": job["title"], "terms": done.terms, "names": done.names,
                          "texts": done.texts, "wrong": done.wrong}, ensure_ascii=False), flush=True)
    return (f"{len(mine.texts)} 段里新译 {len(done.texts)} 段、{len(done.names)} 个小标题和行名，"
            f"重译 {done.again} 段{done.why}，"
            f"剩 {len(done.wrong)} 段只有英文")


def estimate(conn, jobs: Sequence[Mapping]) -> tuple[int, int, float]:
    """(还没译的有几段, 多少个字母, 非高峰价约几元)。几份里一样的算一次。"""
    texts: set[str] = set()
    names: set[tuple[str, str]] = set()
    for job in jobs:
        _mine, missing, heads, rows = _missing(conn, job)
        texts |= set(missing)
        names |= {(job["code"], name) for name in (*heads, *rows)}
    hard = sum(len(text) for text in texts if intricate(text))
    letters = sum(map(len, texts)) + sum(len(name) for _code, name in names)
    return len(texts), letters, (hard * YUAN_INTRICATE + (letters - hard) * YUAN_PLAIN) / 1e6


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="英文财报整份配中文（调模型，每百万个字母约 2 元）")
    parser.add_argument("--limit", type=int, default=LIMIT, help=f"一次最多译几份，默认 {LIMIT}")
    parser.add_argument("--recent", action="store_true", help="只译每家最近一份年报和最近一期")
    parser.add_argument("--article-id", type=int, action="append", default=[], help="点名译这一份，可重复")
    parser.add_argument("--force", action="store_true", help="译过的段也重译，只能和 --article-id 一起用")
    parser.add_argument("--dry-run", action="store_true", help="只数有几份没译、大约多少钱，不调模型")
    parser.add_argument("--show", action="store_true", help="只印不存：改了说明先看一份")
    llm_batch.add_arguments(parser, "译")
    args = parser.parse_args(argv)
    llm_batch.check_arguments(args)
    if args.force and not args.article_id:
        parser.error("--force 要用 --article-id 点名")
    settings = Settings.from_env()
    conn = prepare(settings)
    try:
        jobs = waiting(conn, max(args.limit, 0), args.article_id, recent=args.recent)
        if args.dry_run:
            count, letters, yuan = estimate(conn, jobs)
            print(f"{len(jobs)} 份英文财报要译，{count:,} 段 {letters:,} 个字母，非高峰价约 {yuan:.1f} 元")
            return 0
    finally:
        conn.close()
    print(f"{len(jobs)} 份英文财报要译")
    if not jobs:
        return 0
    if not llm_configured(settings):
        print("没有可用的模型凭证，先摆英文")
        return 0

    def handle(conn, job: dict, usage: dict) -> str:
        return one(conn, settings, job, usage, keep=not args.show, force=args.force)

    workers, off_peak = llm_batch.resolve(settings, args, "译")
    report = llm_batch.run(settings, jobs, handle, kind=KIND, lock_name=LOCK, verb="译", workers=workers,
                           off_peak=off_peak, record_failures=not args.show)
    print(f"译好 {report['done']} 份，没译成 {report['failed']} 份{llm_batch.tail(report, '译')}")
    return llm_batch.exit_code(report, "译", fail_empty=args.fail_empty)


if __name__ == "__main__":
    sys.exit(main())
