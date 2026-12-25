"""临时：拿短句（摘要要点、公司判断）找原文，在正式库上比第一页。只读，不调大模型。合并前删掉。

try_statements.py 包所在的目录 清单…   每个问法不带、带着各排一遍第一页，一行一份，只印段落编号；
清单写成 time:文件 的只量用时；写 cpu 的，量小模型开几个线程最快。
"""
import json
import os
import statistics
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent


def say(*words):
    print(time.strftime("%H:%M:%S"), *words, file=sys.stderr, flush=True)


def lines(name):
    return [line.strip() for line in (HERE / name).read_text(encoding="utf-8").split("\n") if line.strip()]


def load(conn, folder):
    import numpy as np

    from researchlib import embeddings

    kind, model = embeddings.column_type(conn), embeddings.model_name()
    keys = [json.loads(line) for line in (Path(folder) / "keys.jsonl").read_text(encoding="utf-8").split("\n")]
    found = np.frombuffer((Path(folder) / "vectors.f16").read_bytes(), dtype=np.float16).reshape(len(keys), -1)
    conn.execute(
        "CREATE TEMP TABLE statement_embeddings (article_id bigint, kind text, n bigint, said text, model text,"
        f" embedding {kind}({embeddings.DIM}), PRIMARY KEY (article_id, kind, n)) WITH (toast_tuple_target=4080)")
    with conn.cursor() as cur, cur.copy(
        "COPY statement_embeddings (article_id, kind, n, said, model, embedding) FROM STDIN"
    ) as copy:
        for (article, which, n, said), vector in zip(keys, found, strict=True):
            copy.write_row((article, which, n, said, model, "[" + ",".join(f"{x:.4g}" for x in vector.tolist()) + "]"))
    conn.execute("ANALYZE statement_embeddings")
    conn.commit()
    say("装好", len(keys))


def threads(conn):
    from researchlib import rerank
    from researchlib.config import existing_or_repo

    texts = [row["t"] for row in conn.execute(
        "SELECT left(body, 180) AS t FROM article_chunks WHERE lang = '' AND length(body) > 180"
        " ORDER BY article_id DESC LIMIT 28").fetchall()]
    print("处理器", os.cpu_count(), len(os.sched_getaffinity(0)), flush=True)
    rerank.DEADLINE_S = 20.0
    for workers in (4, 5, 6, 8, 4):
        rerank.WORKERS = workers
        reader = rerank.Reader(existing_or_repo(f"{rerank.FOLDER}/model.onnx").parent)
        for count in (20, 28):
            took = []
            for turn in range(9):
                began = time.monotonic()
                reader(f"第{turn}问：这门生意为什么赚钱，说{count}条", texts[:count])()
                took.append(time.monotonic() - began)
            print(f"{workers} 个线程读 {count} 段：中位 {statistics.median(took):.3f} 最快 {min(took):.3f}", flush=True)


def main(folder, *names):
    from researchlib import db, embeddings, rerank, retrieval
    from researchlib.config import Settings
    from researchlib.sources import enabled_sources, load_sources
    from researchlib.web import search_pages
    from researchlib.web.queries import Scope

    settings = Settings.from_env()
    sources = enabled_sources(load_sources(settings.sources_path))
    scope = Scope(source_ids=[source.id for source in sources])
    spent, seen = {}, {}
    elsewhere, search, begin = retrieval._told_elsewhere, search_pages.search_fragments, rerank.begin

    def timed(name, step):
        def run(*args, **more):
            began = time.monotonic()
            try:
                return step(*args, **more)
            finally:
                spent[name] = spent.get(name, 0.0) + time.monotonic() - began
        return run

    def kept(*args, **more):
        seen["found"] = found = timed("找", search)(*args, **more)
        return found

    def reading(*args):
        began = time.monotonic()
        spent.setdefault("开始读", began)
        ready = begin(*args)

        def finish():
            marks = ready()
            spent["读"] = spent.get("读", 0.0) + time.monotonic() - began
            spent["读完"] = time.monotonic()
            return marks
        return finish

    search_pages.search_fragments, rerank.begin = kept, reading

    def one(text, told):
        retrieval._told_elsewhere = timed("短句", elsewhere) if told else lambda *_args: []
        for _again in range(4):
            time.sleep(max(0.0, embeddings._state.down_until - time.monotonic() + 0.2))
            spent.clear()
            reader = rerank.load()
            if reader is not None:
                reader._known.clear()
            began = time.monotonic()
            shown = search_pages._passages(conn, settings, sources, scope, {"q": text}, text, 1, False)
            total = time.monotonic() - began
            conn.commit()
            if embeddings._state.down_until <= time.monotonic():
                break
        spent["一共"] = total
        spent["读完以后"] = began + total - spent.pop("读完", began + total)
        spent.pop("开始读", None)
        return shown

    with db.connect(settings) as conn:
        embeddings.configure(settings)
        db.ensure_search_session(conn)
        load(conn, folder)
        conn.execute("SET default_transaction_read_only = on")
        conn.commit()
        for name in names:
            if name == "cpu":
                threads(conn)
                continue
            only_time, _, file = name.rpartition(":")
            rerank.DEADLINE_S = 1.0 if only_time else 20.0
            kinds = {False: {}, True: {}}
            for text in dict.fromkeys(lines(file)):
                if only_time:
                    one(text, True)
                    for told in (False, True, True, False):
                        one(text, told)
                        for what, took in spent.items():
                            kinds[told].setdefault(what, []).append(took)
                    continue
                for told in (False, True):
                    shown, found = one(text, told), seen.get("found")
                    print(json.dumps({
                        "q": text, "way": "told" if told else "now", "s": round(spent["一共"], 2),
                        "page": [item["url"].removeprefix("/articles/") + ("|" if item.get("aside") else "")
                                 for item in (shown["passages"] if shown else [])],
                        "found": [[f.article_id, f.first, f.last, f.peak.ord, round(f.score, 3), int(f.aside),
                                   int(bool(f.said))] for f in (found.fragments if found else [])],
                        "total": found.total if found else 0, "told": found.told if found else 0,
                    }, ensure_ascii=False), flush=True)
            for told, times in kinds.items() if only_time else ():
                print("用时", "带着" if told else "不带", "；".join(
                    f"{what} 中位 {statistics.median(took):.3f} 九成 {sorted(took)[int(len(took) * 0.9)]:.3f}"
                    for what, took in times.items()), flush=True)
            say("做完", name)


if __name__ == "__main__":
    main(*sys.argv[1:])
