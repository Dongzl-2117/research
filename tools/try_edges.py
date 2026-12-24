"""临时：两个字的公司名嵌在别的词里的（价格|力、代工|行业），全库各有多少处。只读。合并前删掉。"""
import collections
import re
import time

from researchlib import db
from researchlib.config import Settings
from researchlib.mentions import compile_exclude, company_rules, excluded_ranges, inside, iter_alias_specs, load_company_rows

SURNAMES = "王张李刘陈杨黄赵吴徐孙朱胡郭林罗梁谢宋唐韩冯邓曹彭萧董袁潘蒋蔡杜魏吕丁沈姚卢崔谭陆汪范廖"
began = time.time()
settings = Settings.from_env()
with db.connect(settings) as conn:
    conn.execute("SET default_transaction_read_only = on")
    conn.commit()
    names = {}
    exclude = {}
    for row in load_company_rows(conn):
        exclude[row["id"]] = compile_exclude(company_rules(row).get("exclude") or [])
        for text, _fold in iter_alias_specs(row):
            if re.fullmatch(r"[\u4e00-\u9fff]+", text):
                names[text] = row
    pattern = re.compile("|".join(map(re.escape, sorted(names, key=len, reverse=True))))
    seen = collections.Counter()
    where = {}
    blocks = 0
    with conn.cursor(name="scan") as cursor:
        cursor.itersize = 2000
        cursor.execute("SELECT article_id, body FROM article_chunks")
        for row in cursor:
            blocks += 1
            body = row["body"] or ""
            for match in pattern.finditer(body):
                name = match[0]
                if len(name) > 2 and not name.startswith("中国"):
                    continue
                company = names[name]["id"]
                if inside(excluded_ranges(exclude[company], body[max(0, match.start() - 8):match.end() + 8]),
                          min(match.start(), 8), min(match.start(), 8) + len(name)):
                    continue
                left = re.split(r"[^\u4e00-\u9fff]", body[max(0, match.start() - 3):match.start()])[-1]
                right = re.split(r"[^\u4e00-\u9fff]", body[match.end():match.end() + 3])[0]
                seen[left, name, right] += 1
                where.setdefault((left, name, right), row["article_id"])
    print("块", blocks, "处", sum(seen.values()), "用时", round(time.time() - began))
    words = set()
    for left, name, right in seen:
        for at in range(1, len(name)):
            words |= {left[-size:] + name[:at] for size in range(1, len(left) + 1)}
            words |= {name[at:] + right[:size] for size in range(1, len(right) + 1)}
    words = sorted(words)
    known = set()
    for at in range(0, len(words), 5000):
        known |= {row["word"] for row in conn.execute(
            "SELECT word FROM unnest(%s::text[]) word WHERE (SELECT count(*) FROM query_tokens(word)) = 1",
            (words[at:at + 5000],))}
    both, one, person = (collections.defaultdict(collections.Counter) for _ in range(3))
    example = {}
    for (left, name, right), count in seen.items():
        if left and left[-1] in SURNAMES:
            person[name][left[-1] + name] += count
            example.setdefault((name, left[-1] + name), where[left, name, right])
        for at in range(1, len(name)):
            before = [left[-size:] + name[:at] for size in range(len(left), 0, -1) if left[-size:] + name[:at] in known]
            after = [name[at:] + right[:size] for size in range(len(right), 0, -1) if name[at:] + right[:size] in known]
            if before and after:
                both[name][before[0] + "|" + after[0]] += count
                example.setdefault((name, before[0] + "|" + after[0]), where[left, name, right])
            elif before and at == len(name) - 1:
                one[name][before[0] + "|" + name[at:]] += count
    print("两边都是词的：")
    for name, found in both.items():
        print(name, " ".join(f"{word}{count}@{example[name, word]}" for word, count in found.most_common(12)))
    print("左边是词的：")
    for name, found in one.items():
        print(name, " ".join(f"{word}{count}" for word, count in found.most_common(6) if count > 4))
    print("前面是姓的：")
    for name, found in person.items():
        print(name, " ".join(f"{word}{count}@{example[name, word]}" for word, count in found.most_common(6)))
print("用时", round(time.time() - began))
