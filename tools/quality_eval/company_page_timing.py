"""公司页大公司上量耗时：判断时间线（带机制分）、先读这几篇的查询，顺带印出概览几块选出了什么。只读。

在 app 容器里跑：python tools/quality_eval/company_page_timing.py。PYTHONPATH 指向哪份代码就量哪份；
main 上没有 company_reading，只量时间线。每次新开连接（AGENTS.md：同一连接跑多遍会换通用计划）。
"""
import time

from researchlib import company_brief, views
from researchlib.config import Settings
from researchlib.db import connect
from researchlib.sources import enabled_sources, load_sources
from researchlib.web import queries

s = Settings.from_env()
srcs = enabled_sources(load_sources(s.sources_path))
by_id = {x.id: x for x in srcs}
branch = hasattr(queries, "company_reading")
print("branch code" if branch else "main code")
for name in ("苹果", "拼多多", "贵州茅台", "泡泡玛特"):
    conn = connect(s)
    row = conn.execute("SELECT id FROM companies WHERE name_zh = %s", (name,)).fetchone()
    conn.close()
    if row is None:
        print(name, "not found")
        continue
    cid = row["id"]
    tl, rd = [], []
    for _ in range(3):
        conn = connect(s)
        t = time.perf_counter()
        items = views.timeline(conn, cid, by_id, s)
        tl.append(time.perf_counter() - t)
        if branch:
            t = time.perf_counter()
            reading = queries.company_reading(conn, cid, list(by_id))
            rd.append(time.perf_counter() - t)
        conn.close()
    line = f"{name} id={cid} views={len(items)} timeline_s={[round(x, 2) for x in tl]}"
    if not branch:
        print(line)
        continue
    scored = sum(1 for i in items if i.get("mechanism_score") is not None)
    mech2 = sum(1 for i in items if i.get("mechanism_score") == 2)
    print(line, f"reading_s={[round(x, 3) for x in rd]} scored={scored} mech2={mech2}")
    for i in items:
        i["href"] = f"/articles/{i['article_id']}"
    month = time.strftime("%Y-%m")
    ov = company_brief.overview(items, [], cid, month)
    for card in ov["brief"]["main"]:
        print("  card", card["name"], "latest", [i["article_id"] for i in card["latest"]],
              "mech", [(i["article_id"], i["judgment"][:40]) for i in card["mechanism"]])
    picks = company_brief.reading_list([{**dict(r), "author": by_id[r["source_id"]].author} for r in reading])
    for r in picks:
        print("  read", r["id"], r["author"], r["mechanism_chunks"], (r["title"] or "")[:40])
    d = ov["doubts"]
    print("  falsifiers", [(g["text"][:30], g["count"]) for g in d["falsifiers"]])
    print("  risks", [(g["text"][:30], g["count"]) for g in d["risks"]])
    print("  metrics", [(g["text"][:20], g["count"]) for g in d["metrics"]])
    print("  datapoints", len(d["datapoints"]), "bearish_total", d["bearish_total"])
