"""临时：拿试写的论点试「公司说」的说明，只打印不写库。用完删掉。theses_try.py fair3.json"""
import json
import sys
from concurrent.futures import ThreadPoolExecutor

from researchlib import ask_chinese
from researchlib import theses as thesis_map
from researchlib.config import Settings
from researchlib.db import connect
from researchlib.filings import on_theses

settings = Settings.from_env()
plain = ask_chinese._asked


def watched(_settings, texts, *rest):
    found = plain(_settings, texts, *rest)
    if lost := [texts[at][:200] for at in texts if at not in found]:
        print("译文没交回来", lost, flush=True)
    return found


ask_chinese._asked = watched
chat = ask_chinese.chat


def heard(*given, **named):
    reply, model = chat(*given, **named)
    if "译文" in given[1][0]["content"]:
        replies.append(reply)
    return reply, model


replies = []
ask_chinese.chat = heard
given = json.load(open(sys.argv[1], encoding="utf-8"))["companies"]
tried = {int(one["id"]): json.loads(one["reply"])["theses"] for one in given}
saved = {}
on_theses.save = lambda _conn, _table, _kind, row: saved.__setitem__(row["company_id"], row)
thesis_map.stored = lambda _conn, company_id: {"theses": tried[company_id]}


def one(company):
    usage = {}
    with connect(settings) as conn:
        try:
            said = on_theses.handle(
                conn, {"id": int(company["id"]), "title": company["name"]}, usage, settings=settings, draft=True)
        except Exception as exc:  # 只是试，一家不成接着看别的
            said = f"没成：{type(exc).__name__} {str(exc)[:200]}"
    return company, said, usage


with ThreadPoolExecutor(8) as pool:
    results = list(pool.map(one, given))
print("一共出", sum(usage.get("completion", 0) for *_rest, usage in results), "进",
      sum(usage.get("prompt", 0) for *_rest, usage in results))
for company, said, usage in results:
    print(f"\n=== {company['name']} {said} {usage}")
    row = saved.get(int(company["id"])) or {"words": [], "stats": {}}
    told = {one["name"]: (one, why) for one, why in zip(row["words"], row["stats"].get("kept", ()), strict=False)}
    for view in tried[int(company["id"])]:
        print(f"【{view['title']}】{view['judgment'][:120]}")
        if view.get("disagreement"):
            print("   争", view["disagreement"][:120])
        if view["title"] in told:
            words, why = told[view["title"]]
            print("   →", " ".join((words["zh"] or words["said"]).split())[:420], "|", words["title"], "|", why)
    for left in row["stats"].get("left", ()):
        print("   没留", json.dumps(left, ensure_ascii=False)[:260])

print("\n译的原样交回：")
for reply in replies:
    if "NT$" in reply or "新台币" in reply:
        print(reply[:3000])
