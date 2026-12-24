"""公司页「先读这几篇」改前改后各列一遍，只读。只印变了的公司和用时。"""
import statistics
import time

from researchlib import company_brief
from researchlib.config import Settings
from researchlib.db import connect
from researchlib.sources import authored_sources, load_sources
from researchlib.web import queries

settings = Settings.from_env()
conn = connect(settings)
sources = {source.id: source for source in authored_sources(load_sources(settings.sources_path))}
real = queries.without_reports
rows = conn.execute("SELECT id, name_zh FROM companies WHERE asked_at IS NULL ORDER BY id").fetchall()
took = {"旧": [], "新": []}
changed = 0
for company in rows:
    lists = {}
    for name in ("旧", "新", "旧", "新"):
        queries.without_reports = real if name == "新" else (lambda _conn, blocks: blocks)
        begin = time.monotonic()
        found = queries.company_reading(conn, company["id"], list(sources), per_source=company_brief.READING_PER_AUTHOR)
        took[name].append(time.monotonic() - begin)
        lists[name] = company_brief.reading_list(
            [{**row, "author": sources[row["source_id"]].author} for row in found])
    old, new = ([(row["id"], row["mechanism_chunks"]) for row in lists[name]] for name in ("旧", "新"))
    if old != new:
        changed += 1
        print("==", company["name_zh"])
        for name in ("旧", "新"):
            for row in lists[name]:
                print("  ", name, row["id"], row["mechanism_chunks"], row["author"], str(row["title"])[:70])
print(f"{len(rows)} 家，变了 {changed} 家")
for name, times in took.items():
    print(name, f"中位 {statistics.median(times):.3f} 秒，最长 {max(times):.3f} 秒")
