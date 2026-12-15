"""「公司 + 概念」题的要点召回：讲各个要点的段落排没排进前 10、前 20。不调模型、不花钱。

题和要点在本目录的 points.json：每个要点一条正则，段落正文对得上、又写到这家公司（或在标题写着它的文章里），
算这个要点被召回。召回率的分母只算库里确实有段落讲到的要点（oracle）。

    # 线上（或本机 8088）接口：检索页的片段（level=passage）和段落接口（level=chunk）各前 20
    python tools/quality_eval/points.py api https://investment.zldong.com

    # 在 app 容器里直接调检索代码，几组改动各跑一遍（不改线上，只读数据库）：
    docker compose run --rm --no-deps -v "$PWD":/mnt/branch:ro -e PYTHONPATH=/mnt/branch/src \
        app python /mnt/branch/tools/quality_eval/points.py local

local 打印每组的平均召回、前 10 里没写到这家公司的段数、前 10 的篇数和检索页耗时，再打印各要点在库里有几块
（oracle）和改动前最早排在第几名。完整结果写到 $DATA_DIR/quality-eval/points-时间.json（不进仓库）。
"""

from __future__ import annotations

import json
import re
import statistics
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
SPEC = json.loads((HERE / "points.json").read_text())


def _items():
    for group in ("tune", "hold"):
        for item in SPEC[group]:
            yield group, item


def _hits(item: dict, texts: list[tuple[str, str]]) -> tuple[list[set[str]], int]:
    """texts：[(正文, 标题)]。返回每条命中的要点集合，和没写到这家公司的条数。"""
    anchor = re.compile(item["anchor"], re.I)
    patterns = {name: re.compile(rx, re.I) for name, rx in item["points"].items()}
    found: list[set[str]] = []
    off = 0
    for body, title in texts:
        anchored = bool(anchor.search(body) or anchor.search(title or ""))
        if not anchored:
            off += 1
            found.append(set())
            continue
        found.append({name for name, rx in patterns.items() if rx.search(body)})
    return found, off


def _recall(found: list[set[str]], k: int, possible: set[str]) -> float | None:
    if not possible:
        return None
    got = set().union(*found[:k]) if found[:k] else set()
    return len(got & possible) / len(possible)


def _metrics(item: dict, texts: list[tuple[str, str]], possible: set[str]) -> dict:
    found, _ = _hits(item, texts)
    _, off10 = _hits(item, texts[:10])
    return {"r10": _recall(found, 10, possible), "r20": _recall(found, 20, possible), "off10": off10,
            "missing20": sorted(possible - set().union(*found[:20])) if found else sorted(possible)}


def _mean(values) -> float:
    values = [v for v in values if v is not None]
    return round(statistics.mean(values), 3) if values else float("nan")


def run_api(base: str) -> None:
    def get(url: str):
        request = urllib.request.Request(url, headers={"User-Agent": "research-quality-eval/1"})
        with urllib.request.urlopen(request, timeout=120) as response:
            return json.loads(response.read())

    rows = []
    for group, item in _items():
        q = urllib.parse.quote(item["query"])
        started = time.perf_counter()
        page = get(f"{base}/api/v1/search?level=passage&limit=20&q={q}")
        page_ms = (time.perf_counter() - started) * 1000
        chunk = get(f"{base}/api/v1/search?level=chunk&limit=20&q={q}")
        possible = set(item["points"])  # 接口拿不到 oracle，按全部要点算
        p = _metrics(item, [(x.get("text") or "", x.get("title") or "") for x in page.get("passages", [])], possible)
        c = _metrics(item, [((x.get("heading") or "") + "\n" + (x.get("text") or ""), x.get("title") or "")
                            for x in chunk.get("passages", [])], possible)
        rows.append((group, item["query"], p, c, page_ms))
        print(f"{group:4} {item['query']:12} 页 R10 {p['r10']:.2f} R20 {p['r20']:.2f} 偏题10 {p['off10']}"
              f" | 段 R10 {c['r10']:.2f} R20 {c['r20']:.2f} | {page_ms:.0f}ms 缺 {','.join(p['missing20'])}")
    for group in ("tune", "hold"):
        sub = [r for r in rows if r[0] == group]
        print(f"[{group}] 页 R10 {_mean(r[2]['r10'] for r in sub)} R20 {_mean(r[2]['r20'] for r in sub)}"
              f" 偏题10 {sum(r[2]['off10'] for r in sub)} | 段 R10 {_mean(r[3]['r10'] for r in sub)}"
              f" R20 {_mean(r[3]['r20'] for r in sub)}")


# 每组改动：模块里的常数 → 值。「旧」是 main 上的做法。
VARIANTS = {
    "旧": {"TITLE_SUBJECT_ALONE": False, "FEEDBACK_TOP": 0, "DIVERSIFY_WEIGHT": 1.0},
    "标题": {"TITLE_SUBJECT_ALONE": True, "FEEDBACK_TOP": 0, "DIVERSIFY_WEIGHT": 1.0},
    "标题+反馈": {"TITLE_SUBJECT_ALONE": True, "FEEDBACK_TOP": 8, "DIVERSIFY_WEIGHT": 1.0},
    "标题+摊开.7": {"TITLE_SUBJECT_ALONE": True, "FEEDBACK_TOP": 0, "DIVERSIFY_WEIGHT": 0.7},
    "全部.8": {"TITLE_SUBJECT_ALONE": True, "FEEDBACK_TOP": 8, "DIVERSIFY_WEIGHT": 0.8},
    "全部.7": {"TITLE_SUBJECT_ALONE": True, "FEEDBACK_TOP": 8, "DIVERSIFY_WEIGHT": 0.7},
    "全部.6": {"TITLE_SUBJECT_ALONE": True, "FEEDBACK_TOP": 8, "DIVERSIFY_WEIGHT": 0.6},
    "全部.7+覆盖1": {"TITLE_SUBJECT_ALONE": True, "FEEDBACK_TOP": 8, "DIVERSIFY_WEIGHT": 0.7,
                   "_coverage_power": 1.0},
}


def run_local() -> None:
    import functools

    from researchlib import retrieval
    from researchlib.config import Settings
    from researchlib.db import connect, ensure_search_session
    from researchlib.sources import enabled_sources, load_sources
    from researchlib.web.queries import Scope

    settings = Settings.from_env()
    conn = connect(settings)
    ensure_search_session(conn)
    sources = enabled_sources(load_sources(settings.sources_path))
    scope = Scope(source_ids=[s.id for s in sources])
    original_params = retrieval.ScoreParameters
    report: dict = {"variants": {}, "oracle": {}, "first_rank": {}}

    # 库里各要点有几块（写到这家公司的文章里、正文对得上），分母只算有的。
    company_rows = retrieval.load_company_rows(conn)
    for _group, item in _items():
        query = retrieval.analyze(conn, item["query"], sources, company_rows=company_rows)
        ids = [c["id"] for c in query.companies]
        counts = {}
        for name, rx in item["points"].items():
            row = conn.execute(
                """
                SELECT count(*) AS n FROM article_chunks c JOIN articles a ON a.id = c.article_id
                WHERE c.article_id IN (SELECT article_id FROM article_mentions WHERE company_id = ANY(%(ids)s))
                  AND (coalesce(c.heading,'') || ' ' || c.body) ~* %(point)s
                  AND ((coalesce(c.heading,'') || ' ' || c.body) ~* %(anchor)s OR a.title ~* %(anchor)s)
                """,
                {"ids": ids, "point": rx, "anchor": item["anchor"]},
            ).fetchone()
            counts[name] = int(row["n"])
        report["oracle"][item["query"]] = counts
        conn.rollback()

    for label, settings_map in VARIANTS.items():
        for name, value in settings_map.items():
            if not name.startswith("_"):
                setattr(retrieval, name, value)
        power = settings_map.get("_coverage_power")
        retrieval.ScoreParameters = (
            functools.partial(original_params, coverage_power=power) if power else original_params
        )
        rows = []
        for group, item in _items():
            possible = {name for name, n in report["oracle"][item["query"]].items() if n > 0}
            retrieval.search_fragments(conn, item["query"], scope, sources, limit=20)  # 预热（向量、词频缓存）
            started = time.perf_counter()
            page = retrieval.search_fragments(conn, item["query"], scope, sources, limit=20)
            page_ms = (time.perf_counter() - started) * 1000
            started = time.perf_counter()
            chunk = retrieval.retrieve(conn, item["query"], scope, sources, purpose="api", limit=20)
            chunk_ms = (time.perf_counter() - started) * 1000
            conn.rollback()
            p = _metrics(item, [(f.text, f.title) for f in page.fragments], possible)
            c = _metrics(item, [((x.heading or "") + "\n" + x.body, x.title) for x in chunk.passages[:20]], possible)
            p["articles10"] = len({f.article_id for f in page.fragments[:10]})
            p["mech0_10"] = sum(1 for f in page.fragments[:10] if f.peak.mechanism == 0)
            p["top10"] = [f"{f.article_id}#{f.peak.ord}" for f in page.fragments[:10]]
            rows.append({"group": group, "query": item["query"], "page": p, "chunk": c,
                         "page_ms": round(page_ms), "chunk_ms": round(chunk_ms)})
        report["variants"][label] = rows

    # 改动前：每个要点最早排在第几名（按检索页同一套候选和打分，不封顶每篇）。
    for name, value in VARIANTS["旧"].items():
        setattr(retrieval, name, value)
    retrieval.ScoreParameters = original_params
    for _group, item in _items():
        query = retrieval.analyze(conn, item["query"], sources, company_rows=company_rows)
        rows_ = retrieval._candidates(conn, query, scope, limit=2000, enough=2000)
        rows_, semantic = retrieval.semantic_candidates(conn, query, scope, rows_, pool=retrieval.SEARCH_VECTOR_POOL)
        scored = sorted(retrieval.score_rows(conn, query, rows_, scope=scope, company_rows=company_rows,
                                             semantic=semantic), key=lambda p: -p.score)
        conn.rollback()
        found, _ = _hits(item, [((p.heading or "") + "\n" + p.body, p.title) for p in scored])
        first = {}
        for name in item["points"]:
            first[name] = next((i + 1 for i, hit in enumerate(found) if name in hit), None)
        report["first_rank"][item["query"]] = {"candidates": len(rows_), "first": first}

    print("组          | 页R10 tune/hold | 页R20 tune/hold | 段R20 tune/hold | 偏题10 | 篇数10 | 零分10 | 页ms中位")
    for label, rows in report["variants"].items():
        def m(key, group, part="page", rows=rows):
            return _mean(r[part][key] for r in rows if r["group"] == group)
        print(f"{label:12}| {m('r10','tune')}/{m('r10','hold')} | {m('r20','tune')}/{m('r20','hold')} | "
              f"{m('r20','tune','chunk')}/{m('r20','hold','chunk')} | {sum(r['page']['off10'] for r in rows)} | "
              f"{_mean(r['page']['articles10'] for r in rows)} | {sum(r['page']['mech0_10'] for r in rows)} | "
              f"{statistics.median(r['page_ms'] for r in rows)}")
    print("\n各题检索页 R10（旧 → 全部.7）与前 20 缺的要点（全部.7）：")
    old = {r["query"]: r for r in report["variants"]["旧"]}
    for r in report["variants"]["全部.7"]:
        print(f"  {r['query']:12} {old[r['query']]['page']['r10']:.2f} → {r['page']['r10']:.2f}"
              f"  缺 {','.join(r['page']['missing20']) or '无'}")
    print("\noracle 块数 / 改动前最早名次：")
    for query, counts in report["oracle"].items():
        first = report["first_rank"][query]["first"]
        print(f"  {query}（候选 {report['first_rank'][query]['candidates']}）："
              + "；".join(f"{n} {c}/{first[n]}" for n, c in counts.items()))
    out_dir = Path(settings.data_dir) / "quality-eval"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"points-{time.strftime('%Y%m%d-%H%M%S')}.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1))
    print(f"\n完整结果：{out}")


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "api":
        run_api(sys.argv[2].rstrip("/"))
    elif len(sys.argv) >= 2 and sys.argv[1] == "local":
        run_local()
    else:
        print(__doc__)
        sys.exit(2)
