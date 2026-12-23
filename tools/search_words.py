"""一句话切出来的每一截，和右边那一截挨着写的有多少块。只读，不调模型。
输出：句子<TAB>截/词性…<TAB>左|右 左块数 右块数 挨着块数 毫秒"""
import sys, time
from researchlib import db
from researchlib.config import Settings
CAP = 20000
settings = Settings.from_env()
seen = {}
with db.connect(settings) as conn:
    db.ensure_search_session(conn)
    conn.execute("SET default_transaction_read_only = on"); conn.commit()
    total = conn.execute("SELECT reltuples::bigint AS n FROM pg_class WHERE oid='article_chunks'::regclass").fetchone()["n"]
    print("总块数", total)
    def df(text):
        if text not in seen:
            began = time.perf_counter()
            n = conn.execute("SELECT count(*) AS n FROM (SELECT 1 FROM article_chunks WHERE search_tsv @@ phraseto_tsquery('chinese', %s) LIMIT %s) s", (text, CAP)).fetchone()["n"]
            seen[text] = (n, (time.perf_counter() - began) * 1000)
        return seen[text]
    for q in sys.argv[1:]:
        rows = conn.execute("SELECT token, alias FROM query_tokens(%s)", (q,)).fetchall()
        parts = [(r["token"], r["alias"]) for r in rows]
        out = []
        for (a, _x), (b, _y) in zip(parts, parts[1:]):
            if a + b not in q: continue
            n, ms = df(a + b)
            out.append(f"{a}|{b} {df(a)[0]} {df(b)[0]} {n} {ms:.0f}ms")
        print(q + "\t" + " ".join(f"{t}/{k}" for t, k in parts) + "\t" + "; ".join(out))
        conn.commit()
