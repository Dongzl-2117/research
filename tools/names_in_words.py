"""公司名嵌在别的词里的，在全库里数一遍：「价格力」里有「格力」，「代工行业」里有「工行」。

加公司、加别名以后跑一次，只读，不调模型，31 万段 3 秒。在 Mac mini 的容器里：

    curl -fsS https://raw.githubusercontent.com/Dongzl-2117/research/main/tools/names_in_words.py |
        docker compose exec -T app python -

印的是前面、后面的字和名字里的字凑成了词典里的词的地方：「价格|力战」6 处，@ 后面是一篇有它的文章。已经写进 exclude 的
不印。多数是巧合（「果谷歌云」是「如果谷歌云」），逐条看，真是别的词的写进 company_seed.ALIAS_RULES，各配一个正例、一个
反例（tests/unit/test_alias_rules.py）。
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict

from researchlib import db
from researchlib.config import Settings
from researchlib.mentions import (
    company_rules,
    compile_exclude,
    excluded_ranges,
    inside,
    iter_alias_specs,
    load_company_rows,
)

# 三个字以上的名字很少碰巧嵌在别的词里，「中国银行」「中国移动」这种后面能接着写的除外。
LONGEST = 2
BESIDE = 3  # 前后各看几个字
OTHER = re.compile(r"[^\u4e00-\u9fff]")


def beside(conn) -> tuple[Counter, dict]:
    """（前面几个字, 名字, 后面几个字）各有多少处，各举一篇文章。"""
    names, exclude = {}, {}
    for row in load_company_rows(conn):
        exclude[row["id"]] = compile_exclude(company_rules(row).get("exclude") or [])
        for text, _fold in iter_alias_specs(row):
            if not OTHER.search(text) and (len(text) <= LONGEST or text.startswith("中国")):
                names[text] = row["id"]
            elif not OTHER.search(text):
                names[text] = None  # 「贵州茅台」里的「茅台」不单独数
    pattern = re.compile("|".join(map(re.escape, sorted(names, key=len, reverse=True))))
    seen, where = Counter(), {}
    with conn.cursor(name="scan") as cursor:
        cursor.itersize = 2000
        cursor.execute("SELECT article_id, body FROM article_chunks")
        for row in cursor:
            body = row["body"] or ""
            for found in pattern.finditer(body):
                name, start = found[0], min(found.start(), 8)
                near = body[found.start() - start:found.end() + 8]
                if names[name] is None or inside(
                    excluded_ranges(exclude[names[name]], near), start, start + len(name)
                ):
                    continue
                left = OTHER.split(body[max(0, found.start() - BESIDE):found.start()])[-1]
                right = OTHER.split(body[found.end():found.end() + BESIDE])[0]
                seen[left, name, right] += 1
                where.setdefault((left, name, right), row["article_id"])
    return seen, where


def main() -> None:
    with db.connect(Settings.from_env()) as conn:
        conn.execute("SET default_transaction_read_only = on")
        conn.commit()
        seen, where = beside(conn)
        # 名字从中间断开，前一半和前面的字、后一半和后面的字，凑不凑得成词典里的词。
        cuts = {
            key: [
                ([left[-size:] + name[:at] for size in range(len(left), 0, -1)],
                 [name[at:] + right[:size] for size in range(len(right), 0, -1)])
                for at in range(1, len(name))
            ]
            for key in seen for left, name, right in [key]
        }
        words = sorted({word for halves in cuts.values() for half in halves for side in half for word in side})
        known: set[str] = set()
        for at in range(0, len(words), 5000):
            known |= {row["word"] for row in conn.execute(
                "SELECT word FROM unnest(%s::text[]) word WHERE (SELECT count(*) FROM query_tokens(word)) = 1",
                (words[at:at + 5000],))}
    split, example = defaultdict(Counter), {}
    for (left, name, right), count in seen.items():
        for at, (before, after) in enumerate(cuts[left, name, right], 1):
            head = next((word for word in before if word in known), "")
            tail = next((word for word in after if word in known), "")
            if head and (tail or at == len(name) - 1):
                word = f"{head}|{tail or name[at:]}"
                split[name][word] += count
                example.setdefault((name, word), where[left, name, right])
    for name, found in sorted(split.items(), key=lambda item: -sum(item[1].values())):
        print(name, " ".join(f"{word}{count}@{example[name, word]}" for word, count in found.most_common(15)))


if __name__ == "__main__":
    main()
