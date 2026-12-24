"""公司表里没有的公司和牌子（researchlib/brands.py）在全库里写了多少段，旁边常是哪些字。

往名单里加名字以后跑一次，只读，不调模型，整张名单、31 万段十几秒。在 Mac mini 的容器里跑，参数是要看的几个名字
（没加进名单的也行），不写就数整张名单：

    curl -fsS https://raw.githubusercontent.com/Dongzl-2117/research/main/tools/brand_counts.py |
        docker compose exec -T app python - 得物 荣耀

「荣耀 210 段，没算 95 处 // 者荣耀90 荣耀手31」：没算的是 MIXED 里写着的、大小写对不上的（CASED）；// 后面是前后最常
挨着的字。看见凑成别的词的（「觉得物」「得物流」），把旁边那个字写进 MIXED；一半以上都是别的词的，别收这个名字。
"""

from __future__ import annotations

import re
import sys
from collections import Counter, defaultdict

from researchlib import brands, db
from researchlib.config import Settings

HAN = re.compile(r"[\u3400-\u9fff]")
COMMON = 0.05  # 前后的字占到这么多才印


def scan(conn, names: list[str]) -> tuple[Counter, Counter, Counter, dict[str, Counter]]:
    """每个名字算写到了的段数、处数，字面上一共多少处，前后挨着的字各有多少处。"""
    counters = {name: brands.counter(name) for name in names}
    heads = defaultdict(list)  # 头两个字先对上，再整个去找
    for name in names:
        heads[name[:2].lower()].append(name)
    blocks, told, spelled, beside = Counter(), Counter(), Counter(), defaultdict(Counter)
    with conn.cursor(name="scan") as cursor:
        cursor.itersize = 2000
        cursor.execute("SELECT body FROM article_chunks")
        for row in cursor:
            body = row["body"] or ""
            low = body.lower()
            for head in heads.keys() & {low[at:at + 2] for at in range(len(low) - 1)}:
                for name in heads[head]:
                    places = [found.start() for found in re.finditer(re.escape(name.lower()), low)]
                    if not places:
                        continue
                    count = counters[name](body, low)
                    blocks[name] += count > 0
                    told[name] += count
                    spelled[name] += len(places)
                    for at in places:
                        before, after = low[max(0, at - 1):at], low[at + len(name):at + len(name) + 1]
                        beside[name].update(
                            [before + name] * bool(HAN.match(before)) + [name + after] * bool(HAN.match(after)))
    return blocks, told, spelled, beside


def main() -> None:
    names = sys.argv[1:] or [name for line in brands.LINES for name in line]
    with db.connect(Settings.from_env()) as conn:
        conn.execute("SET default_transaction_read_only = on")
        conn.commit()
        blocks, told, spelled, beside = scan(conn, names)
    for name in sorted(names, key=lambda name: -blocks[name]):
        near = [f"{word}{n}" for word, n in beside[name].most_common(8) if n > max(1, spelled[name] * COMMON)]
        left_out = max(0, spelled[name] - told[name])
        print(f"{name} {blocks[name]} 段", f"没算 {left_out} 处" if left_out else "", "//" if near else "", *near)


if __name__ == "__main__":
    main()
