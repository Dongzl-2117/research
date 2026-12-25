"""临时：新旧两份代码各读一遍问题、各排一遍第一页，只印段落编号。合并前删掉。

try_pages.py read 清单…            一个问法一行：认出了什么（两份代码各跑一遍，拿来看哪些问法变了）
try_pages.py page 清单（一行一问）  一个问法一行：第一页摆的是哪几段，用了多少秒
try_pages.py both 旧读 新读         印出认得不一样的问法，一行一个
try_pages.py join 旧页 新页         并成三行一组
"""
import json
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent


def lines(path):
    return [line for line in Path(path).read_text(encoding="utf-8").split("\n") if line.strip()]


def texts(conn, name):
    if name == "asked":
        rows = conn.execute("SELECT DISTINCT question FROM llm_answers ORDER BY question").fetchall()
        return [row["question"].replace("\n", " ")[:80] for row in rows]
    path = Path(name) if name.startswith("/") else HERE / name
    return [line.split("=")[0].strip() for line in lines(path)]


def run(mode, names):
    from researchlib import db, embeddings, rerank, retrieval
    from researchlib.config import Settings
    from researchlib.sources import enabled_sources, load_sources
    from researchlib.web import search_pages
    from researchlib.web.queries import Scope

    rerank.DEADLINE_S = 20.0  # 机器忙的时候小模型一秒读不完，那一页就照原来的先后：两边比出来的差别是假的
    settings = Settings.from_env()
    sources = enabled_sources(load_sources(settings.sources_path))
    scope = Scope(source_ids=[source.id for source in sources])
    with db.connect(settings) as conn:
        db.ensure_search_session(conn)
        conn.execute("SET default_transaction_read_only = on")
        conn.commit()
        rows = retrieval.load_company_rows(conn)
        for text in dict.fromkeys(text for name in names for text in texts(conn, name)):
            if mode == "why":
                retrieval.reset_stats_cache()
            begun = time.monotonic()
            query = retrieval.analyze(conn, text, sources, company_rows=rows, literal=True)
            spent = time.monotonic() - begun
            conn.commit()
            read = [
                ("*" if getattr(term, "named", False) and not term.person else "") + "=".join(term.forms)
                for term in query.terms if not term.aside
            ]
            if mode == "why":
                counted = {key.partition(":")[2]: found for key, (found, _at) in retrieval._df_cache.items()}
                print("数", json.dumps([text, counted], ensure_ascii=False), flush=True)
                continue
            if mode == "read":
                read += ["~" + "=".join(term.forms) for term in query.terms if term.aside]
                read += sorted({"&".join(pair) for pair in query.pairs})  # 挨着写加分的
                print(json.dumps([text, read, round(spent * 1000)], ensure_ascii=False), flush=True)
                continue
            for _again in range(4):
                time.sleep(max(0.0, embeddings._state.down_until - time.monotonic() + 0.2))
                begun = time.monotonic()
                page = search_pages._passages(conn, settings, sources, scope, {"q": text}, text, 1, False)
                spent = time.monotonic() - begun
                conn.commit()
                if embeddings._state.down_until <= time.monotonic():
                    break
            ids = [
                ("|" if item.get("aside") else "") + ".".join(found.groups())
                for item in (page["passages"] if page else [])
                if (found := re.search(r"/articles/(\d+)\?chunk=(\d+)", item["url"]))
            ]
            print(json.dumps(
                [text, "+".join(read).replace(" ", "_"), page["count"] if page else "", ids, round(spent, 2)],
                ensure_ascii=False), flush=True)


def both(was, now):
    old = {one[0]: one[1] for one in map(json.loads, lines(was))}
    for text, read, _spent in map(json.loads, lines(now)):
        if old.get(text) != read:
            print(text)


def join(was, now):
    old = {one[0]: one for one in map(json.loads, lines(was))}
    spent = ([], [])
    for new in map(json.loads, lines(now)):
        before = old.get(new[0])
        if before is None:
            continue
        spent[0].append(before[4])
        spent[1].append(new[4])
        if before[3] == new[3] and before[2] == new[2]:
            print("同", new[0])
            continue
        print(new[0])
        for mark, one in (("旧", before), ("新", new)):
            print(mark, one[1], one[2], " ".join(one[3][:10]))
    for mark, times in zip("旧新", spent, strict=True):
        times.sort()
        print(mark, len(times), "中位", times[len(times) // 2], "九成", times[len(times) * 9 // 10])


if __name__ == "__main__":
    mode, *names = sys.argv[1:]
    {"both": both, "join": join}[mode](*names) if mode in ("both", "join") else run(mode, names)
