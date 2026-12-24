"""临时：摘要里的标签全列出来；清单里的名字在库里写了多少段、和前后的字凑成别的词的有多少处。只读，不调模型。"""
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

from researchlib import db
from researchlib.config import Settings

OTHER = re.compile(r"[^\u4e00-\u9fff]")
WORD = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9&-]*[A-Za-z0-9])?")


def main(paths):
    began = time.time()
    names = sorted({line.strip() for path in paths for line in Path(path).read_text(encoding="utf-8").split("\n")
                    if line.strip()}, key=len, reverse=True)
    with db.connect(Settings.from_env()) as conn:
        conn.execute("SET default_transaction_read_only = on")
        conn.commit()
        print("== tags")
        for row in conn.execute(
            "SELECT tag, count(*) AS n FROM article_digests, jsonb_array_elements_text(tags) AS tag "
            "GROUP BY 1 ORDER BY 2 DESC, 1"
        ):
            print(row["n"], row["tag"].replace("\n", " "))
        if not names:
            return
        plain = {name.lower(): name for name in names if name.isascii()}
        heads = defaultdict(list)
        for name in names:
            if not name.isascii():
                heads[name[0], name[1]].append(name)
        blocks, seen, where = Counter(), Counter(), {}
        with conn.cursor(name="scan") as cursor:
            cursor.itersize = 2000
            cursor.execute("SELECT article_id, body FROM article_chunks")
            for row in cursor:
                body = row["body"] or ""
                here = {plain[word] for word in {w.lower() for w in WORD.findall(body)} if word in plain}
                for head in heads.keys() & set(zip(body, body[1:], strict=False)):
                    for name in heads[head]:
                        at = body.find(name)
                        while at >= 0:
                            here.add(name)
                            if len(name) < 4:
                                left = OTHER.split(body[max(0, at - 2):at])[-1]
                                right = OTHER.split(body[at + len(name):at + len(name) + 2])[0]
                                seen[left, name, right] += 1
                                where.setdefault((left, name, right), row["article_id"])
                            at = body.find(name, at + 1)
                blocks.update(here)
        print("扫完", round(time.time() - began), "秒", len(seen), "种前后文", flush=True)
        cuts = {
            key: [([left[-size:] + name[:at] for size in range(len(left), 0, -1)],
                   [name[at:] + right[:size] for size in range(len(right), 0, -1)]) for at in range(1, len(name))]
            for key in seen for left, name, right in [key]
        }
        words = sorted({word for halves in cuts.values() for half in halves for side in half for word in side})
        known = set()
        for at in range(0, len(words), 5000):
            known |= {row["word"] for row in conn.execute(
                "SELECT word FROM unnest(%s::text[]) word WHERE (SELECT count(*) FROM query_tokens(word)) = 1",
                (words[at:at + 5000],))}
        # 名字整个嵌在一个更长的词里的：前面或后面带上几个字是词典里的词。
        longer = sorted({side for left, name, right in seen for side in (
            [left[-size:] + name for size in range(1, len(left) + 1)]
            + [name + right[:size] for size in range(1, len(right) + 1)])})
        inside = set()
        for at in range(0, len(longer), 5000):
            inside |= {row["word"] for row in conn.execute(
                "SELECT word FROM unnest(%s::text[]) word WHERE (SELECT count(*) FROM query_tokens(word)) = 1",
                (longer[at:at + 5000],))}
    split, example, total = defaultdict(Counter), {}, Counter()
    for (left, name, right), count in seen.items():
        total[name] += count
        for size in range(1, 3):
            longer_words = {left[-size:] + name if len(left) >= size else "", name + right[:size]}
            for word in longer_words - {name}:
                if word in inside:
                    split[name][word] += count
                    example.setdefault((name, word), where[left, name, right])
        for at, (before, after) in enumerate(cuts[left, name, right], 1):
            head = next((word for word in before if word in known), "")
            tail = next((word for word in after if word in known), "")
            if head and (tail or at == len(name) - 1) or tail and at == 1:
                word = f"{head or name[:at]}|{tail or name[at:]}"
                split[name][word] += count
                example.setdefault((name, word), where[left, name, right])
    print("== names")
    for name in sorted(names, key=lambda name: -blocks[name]):
        print(name, blocks[name], total[name],
              " ".join(f"{word}{count}@{example[name, word]}" for word, count in split[name].most_common(8)))


if __name__ == "__main__":
    main(sys.argv[1:])
