"""只读：公司页写好以后，每天进来多少新资料。python tools/page_news_probe.py"""
import time
from collections import Counter
from datetime import UTC, datetime, timedelta

from researchlib.company_page import news
from researchlib.config import Settings
from researchlib.db import connect
from researchlib.sources import enabled_sources, load_sources

s = Settings.from_env()
sources = enabled_sources(load_sources(s.sources_path))
with connect(s) as conn:
    cs = conn.execute("SELECT * FROM companies WHERE id IN (SELECT company_id FROM company_pages WHERE status='ok')").fetchall()
    print(len(cs), "家有新版页")
    now = datetime.now(UTC)
    for days in (1, 7, 30):
        t, c, sc = time.time(), Counter(), Counter()
        since = now - timedelta(days=days)
        arts = set()
        for co in cs:
            ids = news.articles(conn, co["id"], sources, since=since)
            arts |= set(ids)
            it = news.passages(conn, co, sources, ids, s.display_timezone)
            pa = news.papers(conn, co, s.display_timezone, since=since) if days < 30 else []
            c["对"] += len(ids); c["段"] += len(it); c["字"] += sum(len(i["text"]) for i in it)
            c["家"] += bool(ids); c["官方份"] += len({i["article_id"] for i in pa}); c["官方段"] += len(pa); c["官方字"] += sum(len(i["text"]) for i in pa)
            for i in it: sc[i["mechanism"]] += len(i["text"])
        print(days, "天", "文章", len(arts), dict(c), "按分的字", dict(sc), round(time.time() - t, 1), "秒", flush=True)
    print(conn.execute("SELECT date_trunc('day', created_at)::date d, count(*) n FROM articles GROUP BY 1 ORDER BY 1 DESC LIMIT 25").fetchall())
    row = conn.execute("SELECT company_id, id, length(body::text) b, length(cited::text) c, length(work::text) w, pg_column_size(body)+pg_column_size(cited)+pg_column_size(work) s, stats->>'started_at' st FROM company_pages WHERE status='ok' ORDER BY id DESC LIMIT 4").fetchall()
    print(row)
