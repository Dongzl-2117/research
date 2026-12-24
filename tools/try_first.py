"""临时：问话里认出了问的是哪样东西的，第一页改前改后各跑一遍，只印段落编号。合并前删掉。

PYTHONPATH=…/src python tools/try_first.py 清单…
"""
import importlib.util
import re
import sys
import time
from pathlib import Path

from researchlib import db, embeddings, query_words, retrieval
from researchlib.config import Settings
from researchlib.sources import enabled_sources, load_sources
from researchlib.web import search_pages
from researchlib.web.queries import Scope

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("try_before", HERE / "try_before.py")
before = importlib.util.module_from_spec(spec)
sys.modules["try_before"] = before
spec.loader.exec_module(before)
before.named = lambda *_given: []
before.asks = query_words.asks
asked_about = retrieval._asked_about


def texts(conn, name):
    if name == "asked":
        rows = conn.execute("SELECT DISTINCT question FROM llm_answers ORDER BY question").fetchall()
        return [row["question"].replace("\n", " ")[:80] for row in rows]
    return [line.split("=")[0].strip() for line in (HERE / name).read_text().split("\n") if line.strip()]


def use(old):
    retrieval.query_words = before if old else query_words
    retrieval._asked_about = (lambda _query: []) if old else asked_about


def main():
    settings = Settings.from_env()
    sources = enabled_sources(load_sources(settings.sources_path))
    scope = Scope(source_ids=[source.id for source in sources])
    began, times = time.time(), {"旧": [], "新": []}
    with db.connect(settings) as conn:
        db.ensure_search_session(conn)
        conn.execute("SET default_transaction_read_only = on")
        conn.commit()
        rows = retrieval.load_company_rows(conn)
        given = list(dict.fromkeys(text for name in sys.argv[1:] for text in texts(conn, name)))
        for text in given:
            read = {}
            for mark in "旧新":
                use(mark == "旧")
                query = retrieval.analyze(conn, text, sources, company_rows=rows, literal=True)
                read[mark] = [term.text for term in query.terms if not term.aside]
                conn.commit()
            named = [part.text for part in retrieval._asked_about(query)]
            if read["旧"] == read["新"] and not named:
                continue
            out = []
            for mark in "旧新":
                use(mark == "旧")
                for _again in range(4):
                    time.sleep(max(0.0, embeddings._state.down_until - time.monotonic() + 0.2))
                    begun = time.monotonic()
                    page = search_pages._passages(conn, settings, sources, scope, {"q": text}, text, 1, False)
                    conn.commit()
                    if embeddings._state.down_until <= time.monotonic():
                        break
                times[mark].append(time.monotonic() - begun)
                ids = [
                    ("|" if item.get("aside") else "") + ".".join(found.groups())
                    for item in (page["passages"] if page else [])
                    if (found := re.search(r"/articles/(\d+)\?chunk=(\d+)", item["url"]))
                ]
                out.append(f"{mark} {'+'.join(read[mark])} {page['count'] if page else ''} {' '.join(ids[:8])}")
            print(f"{text} 【{'】【'.join(named)}】", *out, sep="\n", flush=True)
    for mark, spent in times.items():
        spent.sort()
        if spent:
            half, most = spent[len(spent) // 2], spent[len(spent) * 9 // 10]
            print(mark, len(spent), "中位", round(half, 2), "九成", round(most, 2))
    print(len(given), "个问法，用时", round(time.time() - began))


if __name__ == "__main__":
    main()
