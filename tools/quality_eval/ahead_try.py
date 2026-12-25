"""临时：几种给上文的办法，各译一遍，只打印不写库。合并前删掉。"""
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

from researchlib import ask_chinese as zh
from researchlib.ask_model import FAST_EFFORT
from researchlib.config import Settings
from researchlib.db import connect
from researchlib.filings import in_their_words as w
from researchlib.filings import on_theses, short_names
from researchlib.filings.glossary import as_filed
from researchlib.llm import chat

LAST = """

译完把每一处当成没看过上文的人再读一遍，读者只看得到译文。「其」「这个数」「这项业务」「他们」读不出是什么的，照上文换成那样
东西。例。上文：[Pat Doe (Acme Securities): Is ad load near a ceiling?] We watch ad load closely. 原文：What we have
today is our peak. 译文：我们现在的广告加载量就是最高点。"""
NEAR = """

输入里每一处是 {"上文": "……", "原文": "……"}。上文是原文前面挨着的话，方括号里是分析师问的那句，或者那一节的标题。只译
「原文」，上文不译；读者看不到上文。原文里的 it、its、that business、this number 说的是什么，对着上文弄清楚，译文里写出那样
东西，不写「其」「这个数」「这项业务」。例。{"上文": "[Pat Doe (Acme Securities): Is ad load near a ceiling?] We watch
ad load closely.", "原文": "What we have today is our peak."} 译成：我们现在的广告加载量就是最高点。"""

settings = Settings.from_env()
light = replace(settings, llm_effort=FAST_EFFORT.get(settings.llm_provider, settings.llm_effort))


def one(job):
    company, part, about, words, learn, names, way = job
    english = {at: w.noted_in(x["said"], x["text"]) for at, x in enumerate(words, 1) if w.is_english(x["said"])}
    gist = dict(enumerate(learn, 1))
    front = {at: w.ahead(words[at - 1]) for at in english}
    near = way in ("C", "D")
    items = "\n".join("。".join(filter(None, [
        f"第 {at} 处：{words[at - 1]['name']}", gist.get(at), "" if near else front[at]])) for at in english)
    note = f"{about}{w.IN_CHINESE}{items}{LAST if way == 'B' else NEAR if near else ''}{short_names.note(names)}"
    given = {str(at): {"上文": front[at].removeprefix("上文："), "原文": text} if near else text
             for at, text in english.items()}
    usage = {}
    reply, _ = chat(settings if way == "D" else light, [
        {"role": "system", "content": zh.PROMPT + note},
        {"role": "user", "content": json.dumps(given, ensure_ascii=False)}], usage=usage, json_object=True)
    return company, part, way, zh._object(reply), usage


jobs = []
rows = {}
with connect(settings) as conn:
    for name in sys.argv[1:]:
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
            names = short_names.own(conn, row["filings"], [x["said"] for x in row["words"]])
            rows[name, part] = row["words"]
            jobs += [(name, part, about.format(name), row["words"], row["stats"].get("kept", ()), names, way)
                     for way in "ABCD"]
with ThreadPoolExecutor(12) as pool:
    done = {(c, p, y): (d, u) for c, p, y, d, u in pool.map(one, jobs)}
for (name, part), words in rows.items():
    print(f"\n=== {name} {part}", {y: done[name, part, y][1].get("completion") for y in "ABCD"})
    for at, x in enumerate(words, 1):
        if not w.is_english(x["said"]):
            continue
        print(f"【{x['name']}】{x['title']} | {w.ahead(x)[-160:]}")
        for y in "ABCD":
            print(f"  {y} {' '.join(str(done[name, part, y][0].get(str(at))).split())}")
