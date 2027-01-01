"""作者常深入谈到、公司表里还没有的公司，从多到少。只读，不调模型，全库几分钟。

搜索认名字用的那张名单（researchlib/brands.py）里的每一家，照公司表的提及规则算一遍深度，已经有公司页的不算。
Mac mini 的容器里没有 tools，代码要用分支上的：

    curl -fsS https://codeload.github.com/Dongzl-2117/research/tar.gz/提交号 |
        docker compose run --rm -T --no-deps app sh -c "mkdir -p /tmp/t && tar xz -C /tmp/t --strip-components=1 &&
        cd /tmp/t && PYTHONPATH=/tmp/t/src python tools/company_gaps.py /data/tmp/company-gaps.jsonl"

一行一家：深入谈到几篇（标题里的几篇）、写到几篇、近两年深入几篇、每个来源深入几篇、写作哪几种叫法。深入谈到的每一篇
写进给的那个文件，标题读一遍再定收不收。数的是字面上写到的：名字同时是平常的词的（「荣耀」）会偏多。
"""

from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict

from researchlib import brands, db, mentions
from researchlib.author_voice import site_visible_sql
from researchlib.company_seed import PRODUCTS, SEEDS
from researchlib.config import Settings
from researchlib.visibility import visible_sql

LEAST = 8  # 深入谈到不到这么多篇的不印


def rows() -> list[dict]:
    """名单里的每一家写成公司表的样子。已经是哪家公司的名字、产品的去掉。"""
    taken = {mentions.alias_key(text) for seed in SEEDS for text in (seed.name_zh, seed.name_en, *seed.aliases)}
    taken |= {mentions.alias_key(word) for words in PRODUCTS.values() for word in words}
    found = []
    for names in brands.LINES:
        names = [name for name in names if len(name) > 1]
        if not names or any(mentions.alias_key(name) in taken for name in names):
            continue
        taken |= {mentions.alias_key(name) for name in names}
        exclude = []
        for name in names:
            before, after = brands._BESIDE.get(name, ("", ""))
            exclude += [f"(?:{before})" + name if "|" in before else f"[{before}]{name}"] if before else []
            exclude += [name + f"(?:{after})" if "|" in after else f"{name}[{after}]"] if after else []
        found.append({
            "id": len(found) + 1, "name_zh": names[0], "name_en": None, "ticker": None, "aliases": names[1:],
            "alias_rules": {"exclude": exclude},
        })
    return found


def main(path: str) -> None:
    mentions.CASE_SENSITIVE_LATIN = mentions.CASE_SENSITIVE_LATIN | brands.CASED
    companies = rows()
    names = {row["id"]: "=".join([row["name_zh"], *row["aliases"]]) for row in companies}
    matcher = mentions.CompanyMatcher(companies)
    deep, told = defaultdict(list), Counter()
    with db.connect(Settings.from_env()) as conn:
        conn.execute("SET default_transaction_read_only = on")
        conn.commit()
        with conn.cursor(name="scan") as cursor:
            cursor.itersize = 200
            cursor.execute(
                f"""
                SELECT a.id, a.title, a.body_md, a.body_text, a.ocr_text, a.duplicate_of, a.source_id, a.raw_meta,
                       a.published_at::date::text AS day
                FROM articles a JOIN sources s ON s.id = a.source_id
                WHERE s.enabled AND a.duplicate_of IS NULL AND {visible_sql("a")} AND {site_visible_sql("a")}
                ORDER BY a.id
                """
            )
            for article in cursor:
                if mentions.is_official(article["raw_meta"]):
                    continue
                for row in mentions.article_mention_rows(conn, article, matcher):
                    told[row.company_id] += 1
                    if row.depth != mentions.DEPTH_PASSING:
                        deep[row.company_id].append({
                            "company": names[row.company_id].split("=")[0], "article": article["id"],
                            "source": article["source_id"], "day": article["day"], "title": article["title"],
                            "depth": row.depth, "hits": row.hits, "chars": len(article["body_text"] or ""),
                        })
    with open(path, "w", encoding="utf-8") as out:
        out.writelines(json.dumps(row, ensure_ascii=False) + "\n" for found in deep.values() for row in found)
    latest = max((row["day"] or "" for found in deep.values() for row in found), default="")
    recent = f"{int(latest[:4]) - 2}{latest[4:]}" if latest else ""
    for company_id, found in sorted(deep.items(), key=lambda item: -len(item[1])):
        if len(found) < LEAST:
            break
        titled = sum(row["depth"] == mentions.DEPTH_TITLE for row in found)
        late = sum((row["day"] or "") >= recent for row in found)
        where = " ".join(f"{source}{n}" for source, n in Counter(row["source"] for row in found).most_common())
        print(f"{len(found)}({titled}) 写到{told[company_id]} 近两年{late} {names[company_id]} | {where}")


if __name__ == "__main__":
    main(sys.argv[1])
