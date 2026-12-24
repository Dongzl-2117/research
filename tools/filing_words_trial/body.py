"""试挑用的，合并前删。"""
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from researchlib import ask_quotes, theses as thesis_map
from researchlib.config import Settings
from researchlib.db import connect
from researchlib.filings import books, in_their_words as w, on_theses as t
from researchlib.llm import chat
S = Settings.from_env()
PICK, CHOOSE, THESES = ((Path(__file__).parent / f"{name}.txt").read_text() for name in ("words_v9", "choose_v9", "theses_choose_t3"))
WORDS, THESES_OF = (one.split() for one in sys.argv[1:3])
MODELS = {"flash": replace(S, llm_model="deepseek-flash"), "pro": replace(S, llm_model="deepseek-v4-pro")}
out, total = [], {}
def ask(model, system, given, usage):
    reply, _ = chat(MODELS[model], [{"role": "system", "content": system}, {"role": "user", "content": given}], usage=usage, json_object=True)
    return ask_quotes.reply_object(reply) or {}
def ready(name):
    conn = connect(S)
    id_ = conn.execute("SELECT id FROM companies WHERE name_zh = %s", (name,)).fetchone()["id"]
    return conn, id_
def words(name):
    conn, id_ = ready(name)
    passages = w.reading(conn, books.load(conn, company_id=id_)); conn.commit()
    usage = {}
    data = ask("flash", PICK, f"{name}\n\n{w._paper(passages, S.display_timezone)}", usage)
    points, flat = [], []
    for one in data.get("list") or []:
        points.append(str(one.get("point")))
        flat += [{**item, "about": len(points)} for item in one.get("found") or [] if isinstance(item, dict)]
    got, wrong = w.checked(json.dumps({"words": flat}, ensure_ascii=False), passages)[:2]
    about = {item["name"]: item["about"] for item in reversed(flat) if item.get("name")}
    lines, n = [], 0
    order = sorted(got, key=lambda one: about[one["name"]])
    for at, point in enumerate(points, 1):
        lines.append(f"\n## {point}")
        mine = [one for one in order if about[one["name"]] == at]
        for one in mine:
            n += 1; lines.append(f"{n}. {one['name']}：{one['said']}")
        if not mine: lines.append("（没找到）")
    given = f"{name}\n\n# 最要紧的几件事，和替它们找来的原话\n" + "\n".join(lines)
    trial = {}
    for model in MODELS:
        used = {}
        trial[model] = {**ask(model, CHOOSE, given, used), "usage": used}
    keep = [n for n in trial["flash"].get("keep") or [] if type(n) is int and 0 < n <= len(order)]
    w.save(conn, w.TABLE, w.KIND, {"company_id": id_, "version": w.VERSION, "filings": w.papers(passages), "status": "draft",
        "words": [order[n - 1] for n in keep], "stats": {"usage": usage, "wrong": wrong, "asks": points,
        "found": [[one["name"], one["said"], about[one["name"]]] for one in order], "trial": trial}})
    return usage, trial, len(order)
def theses(name):
    conn, id_ = ready(name)
    row = thesis_map.stored(conn, id_)
    old = w.latest(conn, id_, drafts=True, table=t.TABLE); conn.commit()
    left = [{"name": one["name"], "said": one["said"]} for one in old["stats"].get("left") or []]
    cand = [{"name": one["name"], "said": one["said"]} for one in old["words"]] + left
    names = t.titles(row)
    cand.sort(key=lambda one: names.index(one["name"]) if one["name"] in names else 99)
    listed = "\n".join(f"{n}. {one['name']}：{one['said']}" for n, one in enumerate(cand, 1))
    given = f"{t._asked(name, row)}\n\n# 公司自己在财报里的几处原话，前面是配给哪条看法\n\n{listed}"
    trial = {}
    for label, model in (("flash3", "flash"), ("pro3", "pro")):
        used = {}
        trial[label] = {**ask(model, THESES, given, used), "usage": used}
    w.save(conn, t.TABLE, t.KIND, {"company_id": id_, "version": t.VERSION, "filings": old["filings"], "theses": names, "status": "draft",
        "words": old["words"], "stats": {**old["stats"], "asks": names, "found": [[one["name"], one["said"], names.index(one["name"]) + 1 if one["name"] in names else 0] for one in cand], "trial": trial}})
    return {}, trial, len(cand)
def run(job):
    kind, name = job
    try:
        usage, trial, found = kind(name)
    except Exception as exc:
        return f"{kind.__name__} {name} 没成：{type(exc).__name__} {str(exc)[:200]}"
    for label, one in (("flash", {"usage": usage}), *trial.items()):
        for key, value in one["usage"].items():
            if isinstance(value, int): total[f"{label}.{key}"] = total.get(f"{label}.{key}", 0) + value
    return f"{kind.__name__} {name} 找到 {found} 处，" + "，".join(f"{label} 留 {one.get('keep')}" for label, one in trial.items())
with ThreadPoolExecutor(16) as pool:
    for line in pool.map(run, [*((words, name) for name in WORDS), *((theses, name) for name in THESES_OF)]):
        print(line, flush=True)
print(total)
