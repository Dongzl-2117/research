"""临时：拿短句（摘要要点、公司判断）找原文，在正式库上比第一页。只读，不调大模型。合并前删掉。

try_statements.py fill                       把短句的向量算好，打成一个包写到标准输出
try_statements.py page 包所在的目录 清单…      每个问法照几种设置各排一遍第一页，一行一份，只印段落编号
"""
import io
import json
import sys
import tarfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent


def say(*words):
    print(time.strftime("%H:%M:%S"), *words, file=sys.stderr, flush=True)


def opened():
    from researchlib import db
    from researchlib.config import Settings

    settings = Settings.from_env()
    return settings, db.connect(settings)


def fill():
    import numpy as np

    from researchlib import embeddings, statements

    settings, conn = opened()
    with conn:
        conn.execute("SET default_transaction_read_only = on")
        conn.commit()
        embeddings.configure(settings)
        rows = conn.execute(f"SELECT * FROM ({statements.SOURCE}) s ORDER BY 1, 2, 3").fetchall()
        conn.commit()
    say(len(rows), "句", embeddings.model_name())
    out = np.zeros((len(rows), embeddings.DIM), dtype=np.float16)
    begun = time.monotonic()
    for start in range(0, len(rows), 16):
        part = [row["said"] for row in rows[start:start + 16]]
        for _again in range(5):
            try:
                out[start:start + len(part)] = np.asarray(embeddings.embed_texts(part), dtype=np.float32)
                break
            except embeddings.EmbeddingError as exc:
                say("再试", start, exc)
                time.sleep(5)
        else:
            raise SystemExit("算不出来")
        if start // 16 % 125 == 0:
            say(start, round(time.monotonic() - begun), "秒")
    say("算完", round(time.monotonic() - begun), "秒")
    keys = "\n".join(json.dumps([r["article_id"], r["kind"], r["n"], r["said"]], ensure_ascii=False) for r in rows)
    with tarfile.open(fileobj=sys.stdout.buffer, mode="w|gz") as pack:
        for name, data in (("said/keys.jsonl", keys.encode()), ("said/vectors.f16", out.tobytes())):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            pack.addfile(info, io.BytesIO(data))


def lines(name):
    return [line.strip() for line in (HERE / name).read_text(encoding="utf-8").split("\n") if line.strip()]


def load(conn, folder):
    import numpy as np

    from researchlib import embeddings, statements

    kind = embeddings.column_type(conn)
    keys = [json.loads(line) for line in (Path(folder) / "keys.jsonl").read_text(encoding="utf-8").split("\n")]
    found = np.frombuffer((Path(folder) / "vectors.f16").read_bytes(), dtype=np.float16).reshape(len(keys), -1)
    model = embeddings.model_name()
    conn.execute(f"CREATE TEMP TABLE {statements.TABLE} ({statements.columns(kind, embeddings.DIM)})"
                 " WITH (toast_tuple_target=4080)")
    with conn.cursor() as cur, cur.copy(
        f"COPY {statements.TABLE} (article_id, kind, n, said, model, embedding) FROM STDIN"
    ) as copy:
        for (article, which, n, said), vector in zip(keys, found, strict=True):
            copy.write_row((article, which, n, said, model, "[" + ",".join(f"{x:.4g}" for x in vector.tolist()) + "]"))
    conn.execute(f"ANALYZE {statements.TABLE}")
    conn.commit()
    say("装好", len(keys))


def page(folder, *names):
    from researchlib import db, embeddings, rerank, retrieval, statements
    from researchlib.sources import enabled_sources, load_sources
    from researchlib.web import search_pages
    from researchlib.web.queries import Scope

    rerank.DEADLINE_S = 20.0
    settings, conn = opened()
    sources = enabled_sources(load_sources(settings.sources_path))
    scope = Scope(source_ids=[source.id for source in sources])
    seen = {}
    by_said, listed = retrieval._by_said, search_pages.search_fragments

    def noted(*args):
        begun = time.monotonic()
        seen["told"] = by_said(*args)
        seen["ms"] = round((time.monotonic() - begun) * 1000)
        return seen["told"]

    def kept(*args, **more):
        seen["found"] = found = listed(*args, **more)
        return found

    retrieval._by_said, search_pages.search_fragments = noted, kept
    with conn:
        embeddings.configure(settings)
        db.ensure_search_session(conn)
        load(conn, folder)
        conn.execute("SET default_transaction_read_only = on")
        conn.commit()
        for name in names:
            name, _, ways = name.partition(":")
            for text in dict.fromkeys(lines(name)):
                for way in ways.split(","):
                    weight, limit, land = way.split("/")
                    statements.WEIGHT, statements.NEAREST, statements.LAND = float(weight), int(limit), land
                    seen.clear()
                    for _again in range(4):
                        time.sleep(max(0.0, embeddings._state.down_until - time.monotonic() + 0.2))
                        begun = time.monotonic()
                        shown = search_pages._passages(conn, settings, sources, scope, {"q": text}, text, 1, False)
                        spent = time.monotonic() - begun
                        conn.commit()
                        if embeddings._state.down_until <= time.monotonic():
                            break
                    found = seen.get("found")
                    told = {one.said: f"{one.kind}:{one.n}" for one in seen.get("told", {}).values()}
                    print(json.dumps({
                        "q": text, "way": way, "s": round(spent, 2), "ms": seen.get("ms"),
                        "page": [item["url"].removeprefix("/articles/") + ("|" if item.get("aside") else "")
                                 for item in (shown["passages"] if shown else [])],
                        "found": [
                            [f.article_id, f.first, f.last, f.peak.ord, round(f.score, 3), round(f.peak.semantic, 3),
                             round(f.peak.coverage, 2), int(f.aside), told.get(f.peak.said, "")]
                            for f in (found.fragments if found else [])],
                        "told": [[*key, round(one.sim, 4), one.kind, one.n]
                                 for key, one in seen.get("told", {}).items()] if way != "0/0/said" else [],
                    }, ensure_ascii=False), flush=True)
            say("做完", name)


if __name__ == "__main__":
    mode, *rest = sys.argv[1:]
    {"fill": fill, "page": page}[mode](*rest)
