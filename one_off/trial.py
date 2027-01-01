"""试跑：拿 12-26 手改以前的论点跑一遍新的夜里更新，只印出来，不存。用法：trial.py 公司…"""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from researchlib import theses
from researchlib.config import Settings
from researchlib.db import connect
from researchlib.sources import authored_sources, load_sources

OLD = {d["company"]: d["row"] for line in Path("/data/tmp/stale-1226-store.jsonl").read_text().splitlines()
       if (d := json.loads(line)).get("what") == "old"}
settings = Settings.from_env()
ids = {s.id: s for s in authored_sources(load_sources(settings.sources_path))}
theses._with_quotes = lambda _c, _s, items, *_rest: (items, 0)
ask = theses.chat


def chat(s, messages, **options):
    told = messages[1]["content"].split("公司自己登的：\n")
    print("给它看的公司登的：", told[1] if len(told) > 1 else "没有", sep="\n")
    return ask(s, messages, **options)


theses.chat = chat
for name in sys.argv[1:]:
    with connect(settings) as conn:
        conn.execute("SET default_transaction_read_only = on")
        conn.commit()
        company = conn.execute("SELECT id, name_zh FROM companies WHERE name_zh = %s", (name,)).fetchone()
        row = {**OLD[name], "created_at": datetime(2026, 12, 5, tzinfo=timezone.utc)}
        kept = []
        theses.stored = lambda _c, _i, row=row: row
        theses._keep = lambda _c, _i, made, *_rest, kept=kept: kept.append(made)
        usage = {}
        print(f"\n===== {name}")
        try:
            theses.update(conn, settings, company, ids, usage)
        except Exception as exc:
            print("没成", type(exc).__name__, exc)
        before = {one["title"]: one for one in row["theses"]}
        for at, one in enumerate(kept[0] if kept else []):
            was = before.get(one["title"]) or (row["theses"][at] if at < len(row["theses"]) else {})
            for key in ("title", "judgment", "mechanism", "changes", "disagreement"):
                if one.get(key) != was.get(key):
                    print(f"[{at + 1} {one['title']}] {key}\n  旧：{was.get(key)}\n  新：{one.get(key)}")
        print("用量", usage, flush=True)
