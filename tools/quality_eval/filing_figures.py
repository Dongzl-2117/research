"""财报里读出来的数有没有认错行：表里的怪处，和同一年的数前后两份财报对不上的。只读，不调模型。

改了认数（filings/ledger.py、accounts.py）以后跑一遍；只比新旧变了哪些，找不出本来就错的。列出来的要翻原文看：公司
自己重列过（收购、剥离、换会计准则）的也会在里面。

    python tools/quality_eval/filing_figures.py            # 全部公司
    python tools/quality_eval/filing_figures.py 京东 知乎
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from collections.abc import Iterator

from researchlib.config import Settings
from researchlib.db import connect
from researchlib.filings import books
from researchlib.filings.ledger import NET, REVENUE

# 同一年的数差出多少才列：收入四分之一，别的一半（重列、换准则的常差一两成）。两个亿以下的不看。
APART, SMALL = {REVENUE: 0.25}, 2e8


def odd(years: list[books.Year]) -> Iterator[str]:
    for year in years:
        revenue, net = year.figures.get(REVENUE), year.figures.get(NET)
        if revenue and revenue.value <= 0:
            yield f"{year.name}收入是负的"
        if revenue and net and net.value >= 0.95 * revenue.value:
            yield f"{year.name}净利润 {net.value / 1e8:.1f} 亿，收入才 {revenue.value / 1e8:.1f} 亿"
        if not net:
            yield f"{year.name}没有净利润"


def apart(filings: list[books.Filing]) -> Iterator[str]:
    """同一样、同一段时间，当期那份和一年后那份里当上年数写的。"""
    said: dict[tuple, dict[str, float]] = defaultdict(dict)
    for one in filings:
        for item, spans in one.figures.items():
            for months, series in spans.items():
                for back, cell in enumerate(series[:2]):
                    if cell:
                        said[item, months, one.end.year - back, one.end.month, one.currency][one.title] = cell[0]
    for (item, months, year, month, _currency), values in sorted(said.items()):
        low, high = min(values.values()), max(values.values())
        size = max(abs(low), abs(high))
        if size > SMALL and high - low > APART.get(item, 0.5) * size:
            told = "；".join(f"{title} {value / 1e8:,.1f} 亿" for title, value in values.items())
            yield f"{item} 到 {year} 年 {month} 月的 {months} 个月：{told}"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("companies", nargs="*")
    args = parser.parse_args()
    with connect(Settings.from_env()) as conn:
        for row in conn.execute("SELECT id, name_zh FROM companies ORDER BY id").fetchall():
            if args.companies and row["name_zh"] not in args.companies:
                continue
            if filings := books.load(conn, company_id=row["id"]):
                for line in [*odd(books.yearly(filings)), *apart(filings)]:
                    print(f"{row['name_zh']}：{line}")


if __name__ == "__main__":
    main()
