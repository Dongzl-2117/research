"""换上手写的公告标题。默认只看不存；--store 存；--restore 文件 换回旧的。"""
import json, sys
from psycopg.types.json import Jsonb
from researchlib.config import Settings
from researchlib.db import connect
from researchlib.filings import headlines
from researchlib.filings.library import store
from researchlib.mentions import CompanyMatcher, load_company_rows
conn = connect(Settings.from_env())
if "--restore" in sys.argv:
    matcher = CompanyMatcher(load_company_rows(conn))
    for old in json.load(open(sys.argv[-1])):
        row = conn.execute("SELECT * FROM articles WHERE id = %s FOR UPDATE", (old["id"],)).fetchone()
        meta = {**row["raw_meta"], "lead": old["lead"]}
        meta.pop("headline", None)
        if old["headline"]: meta["headline"] = old["headline"]
        store(conn, row["source_id"], matcher, external_id=row["external_id"], title=old["title"], published_at=row["published_at"], body_md=row["body_md"], meta=meta)
    conn.commit(); print("换回旧的"); sys.exit()
new = {int(k): v for k, v in json.load(open("/tmp/t/one_off/titles2.json")).items()}
rows = conn.execute("SELECT id, title, raw_meta->>'lead' AS lead, raw_meta->'headline' AS headline, raw_meta->>'paper' AS paper FROM articles WHERE id = ANY(%s)", (list(new),)).fetchall()
assert len(rows) == len(new) and {r["paper"] for r in rows} == {"update"}, (len(rows), len(new))
left = conn.execute("SELECT id, title FROM articles WHERE raw_meta->>'paper' = 'update' AND NOT id = ANY(%s)", (list(new),)).fetchall()
print("没写到的：", [(r["id"], r["title"]) for r in left])
with open("/data/tmp/titles-before-0101b.json", "w") as out: json.dump([dict(r) for r in rows], out, ensure_ascii=False)
matcher = CompanyMatcher(load_company_rows(conn))
names = [headlines.save(conn, one, headline, matcher) for one, headline in new.items()]
if "--store" in sys.argv: conn.commit(); print("存好", len(names))
else: conn.rollback(); print("试了不存", len(names))
print("\n".join(names[::25]))
