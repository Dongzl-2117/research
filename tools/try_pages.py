"""临时：认的词变了的那些，第一页改前改后各跑一遍，只印段落编号。合并前删掉。

PYTHONPATH=…/src python tools/try_pages.py 清单…
"""
import re
import sys
import time

import try_words
from try_words import ALIAS_RULES, old_words, texts

from researchlib import db, embeddings, query_words, retrieval
from researchlib.config import Settings
from researchlib.mentions import load_company_rows
from researchlib.sources import enabled_sources, load_sources
from researchlib.web import search_pages
from researchlib.web.queries import Scope


def main() -> None:
    settings = Settings.from_env()
    sources = enabled_sources(load_sources(settings.sources_path))
    scope = Scope(source_ids=[source.id for source in sources])
    began, times = time.time(), {"旧": [], "新": []}
    real = load_company_rows
    with db.connect(settings) as conn:
        db.ensure_search_session(conn)
        conn.execute("SET default_transaction_read_only = on")
        conn.commit()
        was = real(conn)
        now = [{**row, "alias_rules": ALIAS_RULES.get(row["name_zh"], {})} for row in was]

        def use(module, rows):
            retrieval.query_words = module
            for loaded in list(sys.modules.values()):
                if getattr(loaded, "__name__", "").startswith("researchlib") and hasattr(loaded, "load_company_rows"):
                    loaded.load_company_rows = lambda _conn: rows

        for name in sys.argv[1:]:
            for text in dict.fromkeys(texts(conn, name)):
                read = {}
                for mark, module, rows in ("旧", old_words, was), ("新", query_words, now):
                    use(module, rows)
                    terms = retrieval.analyze(conn, text, sources, company_rows=rows, literal=True).terms
                    read[mark] = [term.text for term in terms]
                    conn.commit()
                if read["旧"] == read["新"]:
                    continue
                out = []
                for mark, module, rows in ("旧", old_words, was), ("新", query_words, now):
                    use(module, rows)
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
                    out.append(f"{mark} {'+'.join(read[mark])} {page['count'] if page else ''} {' '.join(ids[:10])}")
                print(text, *out, sep="\n", flush=True)
    for mark, spent in times.items():
        spent.sort()
        if spent:
            half, most = spent[len(spent) // 2], spent[len(spent) * 9 // 10]
            print(mark, len(spent), "中位", round(half, 2), "九成", round(most, 2))
    print("用时", round(time.time() - began))


if __name__ == "__main__":
    assert try_words
    main()
