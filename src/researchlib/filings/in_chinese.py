"""公司页概览上「公司说的原因」，英文的配一份中文（research-filings-chinese）。

Zhilin 12-24 看过样子定的：财报的英文原文「中文在上，英文小字在下」（AI 整理里挑出来的原文见 ask_chinese）。概览上美股
公司每块业务为什么多了少了，摆的是财报里的半句英文。这里把各家概览上摆着的那几句译好，存进 filing_chinese（迁移 047），
打开页面只查表，不调模型。

只译摆出来的：17 家美股公司一共五十来句，译一遍两三美分；往期的、排不进概览的四百多句不译。每天抓完财报以后跑一次
（scripts/crawl-filings.sh），平常没有要译的。财报重转、数字重算，英文原句没变就接着用存着的译文。译文里的数和原文对不上的
（ask_chinese.wrong）、把别的一季说成「这一季」的（other_quarter），页面上只摆英文，第二天再试，一共试 TRIES 次；
模型没交回来的不算一次。

    research-filings-chinese              # 译还没有中文的
    research-filings-chinese --dry-run    # 只列要译哪几句，不调模型
    research-filings-chinese --show       # 摆着的全部重译一遍，只印不存：改了 ABOUT 先看一眼，两三美分

退出码：都是 0，出了代码错误才不是。没有模型凭证、接口不通时页面照旧摆英文，第二天自己补。
"""

from __future__ import annotations

import argparse
import hashlib
import re
import sys
import time
from collections.abc import Callable, Iterable, Sequence
from itertools import groupby
from typing import NamedTuple

from researchlib import ask_chinese, llm_batch
from researchlib.config import Settings
from researchlib.db import prepare
from researchlib.filings import books, short_names
from researchlib.filings.glossary import as_filed
from researchlib.llm import llm_configured
from researchlib.web import filing_brief, queries

# ABOUT 改了就加一：存着的下一次跑的时候重译，译好以前页面上照旧用旧的。只添一条防错、错的又查得出来的（「这一季」，见
# other_quarter；照抄着公司自造的简称，见 short_names.bare），不用加：查出来的那几句自己会重译。
# 2：给上前面的原文。「股权激励分别增加1.78亿美元和5.11亿美元」，不看前面，看不出是一季的和九个月的。
# 3：长的只写要紧的。亚马逊那一句译全了 217 个字，页面上只露出三行，要紧的在后半截。
VERSION = 3
TRIES = 3
# 一次最多译几句。平常是零，头一次五十来句；防的是哪天认错了，把整份财报当成原因。
LIMIT = 200
# 连着几家一句也没交回来，就当接口不通，明天再说。
SILENT = 2
# 一句前面的原文给多少个字母。
BEFORE = 500
# 一处最多摆三行，合上的折叠屏上六十来个字。英文超过这么多个字母的译全了放不下。
LONG = 200

# 接在 ask_chinese.PROMPT 后面。
ABOUT = """

这几处是{company}在财报里解释一项收入、费用或者利润为什么变了的话，多半只有半句，页面上摆在那一项的右边，抬头写着
「公司说的原因」，读者已经看到是哪一项、比去年多了还是少了。
- 译文也只写这半句，从原因本身说起：开头的 due to、driven by、reflecting 不译；原文写着 primarily、mainly、largely 的
  才写「主要是」。
- 读者扫一眼就要懂，不写「归因于」「受……推动」「……所致」。partially offset by 后面的是往回拉的，写
  「，但……，抵掉一部分」。
- 前面的原文也给了，只用来弄懂这半句，不译出来。页面上比的是{period}和上年同期：这一期的日期写「这一季」「这一年」，
  上年同期的写「去年同期」，不写起止日期。说的是另外哪一季的，照写是第几季度：年报里的 in the second quarter of fiscal
  2026 是「2026财年第二季度」，写成「这一季」读者会当成最近一季。两个数后面跟着 respectively 的拆开写，哪个数是哪一段
  时间的要看得出来。
- 一处只摆得下三行，六十来个字，后半截看不到。标着「要短」的原文太长，不用一句不漏：只写{period}为什么比上年同期多了
  或者少了，挑最要紧的两三条，再加往回拉的那一条。累计几个月的数、会计上怎么算的、举的例子略去。写出来的数照旧一个
  不差，没标的照旧一句不漏。
- net sales 写「销售额」，grocery 是食品杂货，general merchandise 是日用百货。芯片公司的 client 说的是用在个人电脑上的
  芯片，ramp 是放量。

例。原文：primarily due to higher net sales from advertising and cloud services, partially offset by lower licensing
revenue.
译文：主要是广告和云服务的销售额多了，但授权收入少了，抵掉一部分。

例。原文：included $30 million of net gains and $1.2 billion of net losses for the three months ended September 30, 2026
and 2025, respectively, from investments in Acme.
译文：这一季投资 Acme 的净收益有3,000万美元，去年同期是净亏损12亿美元。

例，要短的。原文：The net gain of $2.4 billion in Q3 2025, and $3.1 billion and $5.2 billion for the nine months ended
September 30, 2025 and 2026 is primarily from upward adjustments for observable changes in price relating to our
preferred stock in Acme and the reclassification adjustment for the gains on the notes that were converted.
译文：去年同期的24亿美元净收益，主要是手里的 Acme 优先股估值上调。

各处说的是哪一项，前面的原文是什么：
{items}"""


# 原文写明的是第几季度。
_NAMED_QUARTER = re.compile(r"\b(?:(first|second|third|fourth) (?:fiscal )?quarter|Q([1-4]))\b", re.I)
_NTH = {"first": "一", "second": "二", "third": "三", "fourth": "四", "1": "一", "2": "二", "3": "三", "4": "四"}


class Said(NamedTuple):
    """概览上摆着的一句英文原因。period：说的是哪一期；before：财报里它前面的原文；article：摘自哪一份。"""

    company: str
    item: str
    text: str
    period: str = ""
    before: str = ""
    article: int = 0


def _key(text: str) -> str:
    return hashlib.md5(text.encode(), usedforsecurity=False).hexdigest()


def other_quarter(source: str, chinese: str, period: str) -> list[str]:
    """页面上比的是 period。高通年报里 2026 财年第二季度的一笔税收收益，译成「这一季」，读者会当成最近一季。"""
    if "这一季" not in chinese:
        return []
    named = {_NTH[(word or number).lower()] for word, number in _NAMED_QUARTER.findall(source)}
    if "季" in period and (not named or any(f"第{nth}季" in period for nth in named)):
        return []
    said = "、".join(f"第{nth}季度" for nth in sorted(named, key="一二三四".index)) or "别的一段时间"
    return [f"原文说的是{said}，写成了「这一季」"]


def pair(conn, reasons: Iterable[tuple[str, dict]]) -> None:
    """给概览上英文的那几句配上存着的中文（zh）。还没译的、数对不上的，照旧只有英文。"""
    english = [why for _item, why in reasons if why["english"]]
    if not english:
        return
    rows = conn.execute(
        "SELECT source_md5, chinese FROM filing_chinese WHERE source_md5 = ANY(%s) AND chinese <> ''",
        ([_key(why["text"]) for why in english],),
    ).fetchall()
    chinese = {row["source_md5"]: row["chinese"] for row in rows}
    for why in english:
        said = chinese.get(_key(why["text"]), "")
        why["zh"] = "" if other_quarter(why["text"], said, why["period"]) else said


def shown(conn, zone: str) -> list[Said]:
    """各家概览上现在摆着的英文原因，一家一家排。停用的来源不算（books.load）；问库问到才现取的公司也有概览，一样算。"""
    companies = queries.companies_by_id(conn)
    mine: dict[int, list[books.Filing]] = {}
    for filing in books.load(conn):
        mine.setdefault(filing.company_id, []).append(filing)
    return [
        Said(company["name_zh"], item, why["text"], why["period"], _before(conn, *why["place"], why["text"]),
             why["place"][0])
        for company_id, filings in mine.items() if (company := companies.get(company_id))
        for item, why in filing_brief.reasons(filing_brief.overview(filings, company, zone)) if why["english"]]


def _before(conn, article_id: int, at: int, text: str) -> str:
    """同一段里，这半句前面的原文，最多 BEFORE 个字母，从一个词的开头起。"""
    row = conn.execute(
        "SELECT body FROM article_chunks WHERE article_id = %s AND ord = %s AND lang = ''", (article_id, at)).fetchone()
    body = " ".join(as_filed(row["body"]).split()) if row else ""
    front = body[:max(body.find(" ".join(text.split())[:BEFORE]), 0)]
    return front if len(front) <= BEFORE else front[-BEFORE:].partition(" ")[2]


def _own_names(conn, reasons: Sequence[Said]) -> dict[str, str]:
    """一家的这几句里，公司自己起的简称和全称。"""
    return short_names.own(conn, {one.article for one in reasons}, [one.text for one in reasons])


def waiting(conn, reasons: Sequence[Said]) -> list[Said]:
    """还没有中文的、提示词改过以后要重译的、照抄着公司自造的简称的（特斯拉「主要是SI和其他项目的成本增加」）。同一句在两处的
    译一次。"""
    rows = conn.execute(
        "SELECT source_md5, version, tries, chinese FROM filing_chinese WHERE source_md5 = ANY(%s)",
        ([_key(one.text) for one in reasons],),
    ).fetchall()
    kept = {row["source_md5"]: row for row in rows if row["version"] >= VERSION}
    names = {company: _own_names(conn, list(group)) for company, group in groupby(reasons, key=lambda one: one.company)}

    def settled(one: Said) -> bool:
        row = kept.get(_key(one.text))
        return row is not None and (row["tries"] >= TRIES or row["chinese"] != "" and not (
            other_quarter(one.text, row["chinese"], one.period)
            or short_names.bare(names[one.company], one.text, row["chinese"])))

    return list({_key(one.text): one for one in reversed(reasons) if not settled(one)}.values())[::-1]


def _save(conn, text: str, chinese: str, wrong: str) -> None:
    """记下这一句。这一次没译成的，以前译过的留着接着用。"""
    conn.execute(
        """
        INSERT INTO filing_chinese AS kept (source_md5, source, chinese, version, wrong)
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (source_md5) DO UPDATE SET
          chinese = CASE WHEN EXCLUDED.chinese <> '' THEN EXCLUDED.chinese ELSE kept.chinese END,
          tries = CASE WHEN kept.version = EXCLUDED.version THEN kept.tries + 1 ELSE 1 END,
          version = EXCLUDED.version, wrong = EXCLUDED.wrong, updated_at = now()
        """,
        (_key(text), text, chinese, VERSION, wrong),
    )
    conn.commit()


def translate(
    conn, settings: Settings, reasons: Sequence[Said], usage: dict, say: Callable[[str], None], *, keep: bool = True,
) -> dict:
    """一家一次请求。返回 {"done": 译成几句, "wrong": 数对不上几句, "silent": 没交回来几句}。keep 是假的只印不存。"""
    counts, quiet = {"done": 0, "wrong": 0, "silent": 0}, 0
    for company, group in groupby(reasons, key=lambda one: one.company):
        mine = dict(enumerate(group, start=1))
        if quiet >= SILENT:
            counts["silent"] += len(mine)
            continue
        long = {at for at, one in mine.items() if len(one.text) > LONG}
        items = "\n".join(
            f"第 {at} 处：{one.item}{'，要短' * (at in long)}。前面是「{one.before}」" for at, one in mine.items())
        names = _own_names(conn, list(mine.values()))
        chinese, told = ask_chinese.translated(
            settings, {at: one.text for at, one in mine.items()}, usage,
            about=ABOUT.format(company=company, period=mine[1].period, items=items), shorter=long, names=names,
            also=lambda at, said, mine=mine: other_quarter(mine[at].text, said, mine[at].period), patient=True)
        failed = told.get("wrong", {})
        quiet += 1
        for at, one in mine.items():
            why = failed.get(str(at), [])
            if ask_chinese.NO_REPLY in why:
                counts["silent"] += 1
                continue
            quiet = 0
            counts["done" if at in chinese else "wrong"] += 1
            # 半句话译出来，有的带句号有的不带，几处挨着摆不齐。
            text = f"{chinese[at].rstrip('。；')}。" if at in chinese else ""
            if keep:
                _save(conn, one.text, text, "；".join(why))
            say(f"{company} {one.item}：{text or f'没译成（{'；'.join(why)}）'} ← {one.text}")
    return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="公司页概览上，美股公司说的原因配一份中文（调模型，头一次五十来句两三美分，平常是零）")
    parser.add_argument("--limit", type=int, default=LIMIT, help=f"一次最多译几句，默认 {LIMIT}")
    parser.add_argument("--dry-run", action="store_true", help="只列要译哪几句，不调模型")
    parser.add_argument("--show", action="store_true", help="摆着的全部重译一遍，只印不存，两三美分：改了提示词先看")
    args = parser.parse_args(argv)
    settings = Settings.from_env()
    conn = prepare(settings)
    try:
        reasons = shown(conn, settings.display_timezone)
        todo = reasons if args.show else waiting(conn, reasons)
        print(f"概览上摆着 {len(reasons)} 句英文原因，{len(todo)} 句{'重译一遍看看' if args.show else '还没有中文'}，"
              f"共 {sum(len(one.text) for one in todo):,} 个字母")
        todo = todo[:max(args.limit, 0)]
        if args.dry_run:
            for one in todo:
                print(f"{one.company} {one.item}：{one.text}")
            return 0
        if not todo:
            return 0
        if not llm_configured(settings):
            print("没有可用的模型凭证，概览上先摆英文")
            return 0
        conn.commit()  # 等模型的时候不占着事务
        usage: dict = {}
        begun = time.monotonic()
        counts = translate(conn, settings, todo, usage, lambda line: print(line, flush=True), keep=not args.show)
    finally:
        conn.close()
    print(f"译成 {counts['done']} 句，数对不上 {counts['wrong']} 句，模型没交回来 {counts['silent']} 句 · "
          f"{llm_batch.spent(usage, time.monotonic() - begun)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
