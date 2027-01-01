"""改了公司别名、产品名或者提及规则，合并以前先看哪些文章挂的公司会变。只读，不调模型，全库一两分钟。

照这份代码把每篇的提及算一遍，和库里存着的比。Mac mini 的容器里没有 tools，代码要用分支上的：

    curl -fsS https://codeload.github.com/Dongzl-2117/research/tar.gz/提交号 |
        docker compose run --rm -T --no-deps app sh -c "mkdir -p /tmp/t && tar xz -C /tmp/t --strip-components=1 &&
        cd /tmp/t && PYTHONPATH=/tmp/t/src python tools/mention_changes.py /data/tmp/mention-changes.jsonl"

印每家变了的公司在网站上看得见的文章：标题、全文、单节、一带而过各从几篇变成几篇。变了的一行一条写进给的那个文件
（文章、标题、公司、原来的深度、现在的深度、几处、是不是只写了产品名），把标题读一遍再合。
"""

from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict

from researchlib import db
from researchlib.author_voice import site_visible_sql
from researchlib.company_seed import SEEDS, alias_rules
from researchlib.config import Settings
from researchlib.mentions import DEPTHS, CompanyMatcher, article_mention_rows, load_company_rows
from researchlib.visibility import visible_sql


def company_rows(conn) -> list[dict]:
    """公司表照这份代码的 company_seed 换上名字和规则，和上线时启动写进去的一样。种子里没有的原样留着，
    种子里新加的先给个负的编号。"""
    seeds = {seed.name_zh: seed for seed in SEEDS}
    rows = load_company_rows(conn)
    for row in rows:
        if seed := seeds.get(row["name_zh"]):
            row |= {"name_en": seed.name_en, "ticker": seed.ticker, "aliases": list(seed.aliases)}
            row |= {"alias_rules": alias_rules(seed.name_zh)}
    known = {row["name_zh"] for row in rows} | {row["ticker"] for row in rows if row["ticker"]}
    added = [seed for seed in SEEDS if seed.name_zh not in known and seed.ticker not in known]
    return rows + [
        {"id": -number, "name_zh": seed.name_zh, "name_en": seed.name_en, "ticker": seed.ticker,
         "aliases": list(seed.aliases), "alias_rules": alias_rules(seed.name_zh)}
        for number, seed in enumerate(added, start=1)
    ]


def changes(conn) -> tuple[list[dict], dict[str, tuple[Counter, Counter]]]:
    """（变了的每一条, {公司: (原来各深度几篇, 现在各深度几篇)}）。篇数只算网站上看得见的。"""
    rows = company_rows(conn)
    names = {row["id"]: row["name_zh"] for row in rows}
    matcher = CompanyMatcher(rows)
    stored: dict[int, dict[int, str]] = defaultdict(dict)
    for row in conn.execute("SELECT article_id, company_id, depth FROM article_mentions"):
        stored[row["article_id"]][row["company_id"]] = row["depth"]
    found: list[dict] = []
    counts: dict[str, tuple[Counter, Counter]] = defaultdict(lambda: (Counter(), Counter()))
    with conn.cursor(name="scan") as cursor:
        cursor.itersize = 200
        cursor.execute(
            f"""
            SELECT a.id, a.title, a.body_md, a.body_text, a.ocr_text, a.duplicate_of, a.source_id, a.raw_meta,
                   s.enabled AND {visible_sql("a")} AND {site_visible_sql("a")} AS shown
            FROM articles a JOIN sources s ON s.id = a.source_id ORDER BY a.id
            """
        )
        for article in cursor:
            before = stored.get(article["id"], {})
            now = {row.company_id: row for row in article_mention_rows(conn, article, matcher)}
            for company_id in sorted(before.keys() | now.keys()):
                name, was, tag = names[company_id], before.get(company_id, ""), now.get(company_id)
                depth = tag.depth if tag else ""
                if article["shown"]:
                    counts[name][0][was] += 1
                    counts[name][1][depth] += 1
                if was != depth:
                    found.append({
                        "article": article["id"], "source": article["source_id"], "shown": article["shown"],
                        "title": article["title"], "company": name, "before": was, "after": depth,
                        "hits": tag.hits if tag else 0, "by_product": bool(tag and tag.by_product),
                    })
    return found, counts


def main(path: str) -> None:
    with db.connect(Settings.from_env()) as conn:
        conn.execute("SET default_transaction_read_only = on")
        conn.commit()
        found, counts = changes(conn)
    with open(path, "w", encoding="utf-8") as out:
        out.writelines(json.dumps(row, ensure_ascii=False) + "\n" for row in found)
    print(f"变了 {len(found)} 条，{len({row['article'] for row in found})} 篇")
    moved = Counter(row["company"] for row in found)
    for name, times in moved.most_common():
        before, now = counts[name]
        print(f"{name}：{times} 条  " + "  ".join(f"{depth} {before[depth]}→{now[depth]}" for depth in DEPTHS))


if __name__ == "__main__":
    main(sys.argv[1])
