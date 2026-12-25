"""临时：新译法各译几遍，看「指」写了什么、译文里写没写出来。只打印不写库，合并前删掉。"""
import sys
import threading
from concurrent.futures import ThreadPoolExecutor

from researchlib import ask_chinese as zh
from researchlib.config import Settings
from researchlib.db import connect
from researchlib.filings import in_their_words as w
from researchlib.filings import on_theses
from researchlib.filings.glossary import as_filed

TIMES = int(sys.argv[1])
settings = Settings.from_env()
seen = threading.local()
plain = zh._asked


def watched(*given):
    found, refers = plain(*given)
    seen.rounds.append((found, refers, given[2].partition("上一次的译文有错")[2][:200]))
    return found, refers


zh._asked = watched


def one(job):
    name, part, about, words, learn, given, _time = job
    names, whole = given["names"], given["whole"]
    english = {at: w.noted_in(x["said"], x["text"]) for at, x in enumerate(words, 1) if w.is_english(x["said"])}
    gist = dict(enumerate(learn, 1))
    items = "\n".join("。".join(filter(None, [
        f"第 {at} 处：{words[at - 1]['name']}", gist.get(at)])) for at in english)
    seen.rounds, usage = [], {}
    done, told = zh.translated(
        settings, english, usage, about=f"{about}{w.IN_CHINESE}{items}", patient=True, names=names,
        beside={at: {"上文": w.ahead(words[at - 1]), **({"译稿": whole[at]} if at in whole else {})} for at in english})
    return name, part, done, told, seen.rounds, usage


jobs, rows = [], {}
with connect(settings) as conn:
    for name in sys.argv[2:]:
        company = conn.execute("SELECT id FROM companies WHERE name_zh = %s", (name,)).fetchone()["id"]
        for part, table, about in (("说", on_theses.TABLE, on_theses.ABOUT), ("自述", w.TABLE, w.ABOUT)):
            row = w.latest(conn, company, drafts=True, table=table)
            if not row:
                continue
            for x in row["words"]:
                place = conn.execute(
                    "SELECT heading FROM article_chunks WHERE article_id = %s AND ord = %s AND lang = '' AND body = %s",
                    (x["article_id"], x["ord"], x["text"])).fetchone()
                x["heading"] = as_filed(place["heading"] or "") if place else ""
            given = w.for_chinese(conn, settings, row["filings"], row["words"])
            rows[name, part] = row["words"]
            print(name, part, "有译稿的：", {at: text[:200] for at, text in given["whole"].items()})
            jobs += [(name, part, about.format(name), row["words"], row["stats"].get("kept", ()), given, time)
                     for time in range(TIMES)]
with ThreadPoolExecutor(14) as pool:
    results = list(pool.map(one, jobs))
print("一共出", sum(usage.get("completion", 0) for *_rest, usage in results), "token")
for (name, part), words in rows.items():
    print(f"\n=== {name} {part}")
    for at, x in enumerate(words, 1):
        if not w.is_english(x["said"]):
            continue
        print(f"【{x['name']}】{x['title'][:20]} | {w.ahead(x)[-200:]}\n    英 {x['said'][:400]}")
        for who, which, done, told, rounds, _usage in results:
            if (who, which) != (name, part):
                continue
            for found, refers, why in rounds:
                if at in found:
                    print(f"  指 {dict(refers.get(at, {}))}{'  重译：' + why if why else ''}")
                    print(f"     {' '.join(found[at].split())}")
            print(f"  → {' '.join(done.get(at, '（没有）').split())[:60]} {told.get('wrong', {}).get(str(at), '')}")
