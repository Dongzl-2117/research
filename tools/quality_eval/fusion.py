"""规则 3（融合里意思的权重）的评测：在正式库上按几个字面权重各跑一遍检索，算 NDCG，出盲评单。

docs/retrieval.md「检索排序规则的盲评」里规则 3 一直等全库向量；现在正式库的块差不多都有向量了，只能在正式库上量。
这个脚本在 app 容器里直接调接口 /api/v1/search 的同一段代码（web.api.search_payload），三种 level 各取前 50，
写出来的结果文件和 `quality.py fetch` 的一样，所以 `quality.py pool / label / metrics` 都能直接用。

只读、不花钱：
- 数据库连接开 default_transaction_read_only，任何写入都会报错；也不跑 sync_sources 这类启动时的写入。
- 只改本进程里的 retrieval.LEXICAL_WEIGHT（还可以选「只靠字面、意思分为 0 的段落再乘一个折」），不改配置、不改代码，
  网站进程不受影响。
- 不调 DeepSeek、Grok：检索页本来就不调模型。问题的向量照常由本机 Ollama 的 bge-m3 算（和每次搜索一样，不花钱），
  开跑前先把每道题的向量算好放进本进程的缓存，跑的时候不再去问 Ollama；中途语义这一路停了（paused）就整个停下，
  免得几个权重里混进只按字面排的结果。

镜像里没有 tools/，run 要先把这个目录拷进容器（/tmp 在容器重启后就没了，不影响什么）；report 只用标准库，在宿主机跑：

    cd ~/research                                   # 只在这里用 docker compose，不在这里改文件
    docker compose exec -T app rm -rf /tmp/quality_eval   # 目标已存在时 cp 会拷成 /tmp/quality_eval/quality_eval
    docker compose cp <另一份仓库>/tools/quality_eval app:/tmp/quality_eval
    docker compose exec -T app python /tmp/quality_eval/fusion.py run --weights 0.3,0.4,0.5,0.6,0.7
    python3 <另一份仓库>/tools/quality_eval/fusion.py --dir ~/research/data/quality-eval report

结果放在 --dir（容器里默认 $DATA_DIR/quality-eval，即宿主机 ~/research/data/quality-eval），不进仓库：里面是库里的原文。
report 打出每个权重在调参题、留出题上的 NDCG 和前 10 里没打分的条数，并把各权重前 10 里没打过分的段落合成一份盲评单
（<name>_blind.txt、<name>_keys.json），打完分用 `quality.py label <name> '编号:分数 …'` 记进 labels.json。
new_hold 整组题留给最终验证，默认不跑（--with-new-hold 才跑）。
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import quality

TOP = quality.TOP
LIMIT = 50
LEVELS = ("article", "chunk", "passage")
VIEWS = (("文章级", 0), ("段落级", 1), ("片段级", 2))
BASELINE = 0.5


def _file_name(name: str, weight: float, lexical_only: float | None) -> str:
    suffix = f"-lo{lexical_only:.2f}" if lexical_only is not None else ""
    return f"{name}-w{weight:.2f}{suffix}"


def _questions(with_new_hold: bool) -> list[str]:
    groups = ["tune", "hold"] + (["new_hold"] if with_new_hold else [])
    return [query for group in groups for query in quality.QUERIES.get(group, [])]


def _weights(text: str) -> list[float]:
    weights = sorted({round(float(item), 4) for item in text.split(",") if item.strip()})
    if not weights or any(not 0 <= weight <= 1 for weight in weights):
        raise SystemExit("--weights 是 0～1 之间、逗号隔开的数")
    return weights


# 在 app 容器里跑：正式库、只读。


def run(folder: Path, name: str, weights: list[float], lexical_only: float | None, with_new_hold: bool) -> None:
    from types import SimpleNamespace

    import psycopg
    from psycopg.rows import dict_row

    from researchlib import db, embeddings, retrieval
    from researchlib.config import Settings
    from researchlib.output_safety import redact_output
    from researchlib.sources import enabled_sources, load_sources
    from researchlib.web.api import search_payload

    settings = Settings.from_env()
    embeddings.configure(settings)
    sources = enabled_sources(load_sources(settings.sources_path))
    # 接口代码只从 request 上拿配置（公开地址、显示时区）。
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(settings=settings)))
    options = db.CONNECT_OPTIONS + " -c default_transaction_read_only=on"

    def connect():
        conn = psycopg.connect(settings.database_url, row_factory=dict_row, options=options)
        db.ensure_search_session(conn)
        return conn

    questions = _questions(with_new_hold)
    with connect() as conn:
        if not embeddings.ready(conn):
            raise SystemExit("语义检索没开（没配 EMBEDDING_BASE_URL 或库里没有 pgvector）：各个权重的结果会一样，不跑")
        done, total = embeddings.coverage(conn)
        conn.rollback()
    print(f"向量覆盖 {done}/{total} 块，模型 {embeddings.model_name()}", file=sys.stderr)
    # 先把每道题的向量算好放进本进程的缓存，跑的时候不再去问 Ollama。
    missing = [q for q in questions if embeddings.query_vector(q) is None]
    if missing:
        raise SystemExit(f"这几道题算不出问题向量（Ollama 没开？）：{missing}")

    original = retrieval.fuse_semantic

    def fuse_with_penalty(passages, multipliers):
        fused = original(passages, multipliers)
        if lexical_only is not None and any(p.semantic > 0 for p in fused):
            for passage in fused:
                if passage.measured and passage.semantic <= 0:
                    passage.score *= lexical_only
        return fused

    meta = {
        "started_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "commit": os.environ.get("GIT_SHA", "unknown"),
        "embedding_model": embeddings.model_name(),
        "coverage": [done, total],
        "production_weight": retrieval.LEXICAL_WEIGHT,
        "weights": weights,
        "lexical_only": lexical_only,
        "questions": len(questions),
        "runs": {},
    }
    try:
        retrieval.fuse_semantic = fuse_with_penalty
        for weight in weights:
            retrieval.LEXICAL_WEIGHT = weight
            started = time.monotonic()
            result = {}
            for question in questions:
                payloads = {}
                for level in LEVELS:
                    # 每次请求新开一条连接，和网站一样：同一条连接上同一句 SQL 跑多了会换成通用计划。
                    with connect() as conn:
                        payloads[level] = redact_output(
                            search_payload(conn, request, {}, sources, question, level, LIMIT, 0)
                        )
                        conn.rollback()
                    if embeddings.paused():
                        raise SystemExit("跑到一半语义检索停了（向量服务出错），结果不可比，整个重跑")
                result[question] = quality.shape(payloads["article"], payloads["chunk"], payloads["passage"])
            path = folder / f"{_file_name(name, weight, lexical_only)}.json"
            path.write_text(json.dumps(result, ensure_ascii=False))
            seconds = round(time.monotonic() - started, 1)
            meta["runs"][path.stem] = {"weight": weight, "seconds": seconds}
            print(f"字面权重 {weight:.2f}：{len(result)} 题，{seconds} 秒 → {path}", file=sys.stderr, flush=True)
    finally:
        retrieval.fuse_semantic = original
        retrieval.LEXICAL_WEIGHT = meta["production_weight"]
    meta["finished_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    suffix = f"-lo{lexical_only:.2f}" if lexical_only is not None else ""
    (folder / f"{name}{suffix}-meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1))


# 宿主机上跑：只用标准库。


def _runs(folder: Path, name: str) -> dict[str, dict]:
    found = {}
    for path in sorted(folder.glob(f"{name}-w*.json")):
        found[path.stem] = json.loads(path.read_text())
    if not found:
        raise SystemExit(f"{folder} 里没有 {name}-w*.json，先跑 run")
    return found


def _top_keys(query: str, items: list) -> set[str]:
    return {quality.evidence_key(query, *item) for item in items[:TOP]}


def report(folder: Path, name: str, pool_views: tuple[int, ...] = (1, 2)) -> dict:
    runs = _runs(folder, name)
    labels = quality._labels()
    # 横比用的理想排序：这道题在所有权重的结果里打过分的全部段落（docs/retrieval.md 11-16 那张表的口径）。
    union: dict[str, list] = {}
    for data in runs.values():
        for query, results in data.items():
            union.setdefault(query, []).extend(item for group in quality._items(results) for item in group)
    baseline_name = next((stem for stem in runs if stem.endswith(f"-w{BASELINE:.2f}")), None)
    summary: dict = {}
    for stem, data in runs.items():
        pools = {q: [item for group in quality._items(results) for item in group] for q, results in data.items()}
        for split in ("tune", "hold"):
            present = [q for q in quality.QUERIES[split] if q in data]
            for view_name, index in VIEWS:
                rows = [quality.view(q, quality._items(data[q])[index], labels, pools[q]) for q in present]
                wide = [quality.view(q, quality._items(data[q])[index], labels, union[q]) for q in present]
                judged = [i for i, row in enumerate(rows) if row["judged"]]
                entry = {
                    "questions": len(present),
                    "judged_questions": len(judged),
                    "judged": sum(row["judged"] for row in rows),
                    "unlabelled": sum(row["unlabelled"] for row in rows),
                    "ndcg": statistics.fmean(rows[i]["ndcg"] for i in judged) if judged else None,
                    "ndcg_union": statistics.fmean(wide[i]["ndcg"] for i in judged) if judged else None,
                    "mean": statistics.fmean(rows[i]["mean"] for i in judged) if judged else None,
                    "zeros": statistics.fmean(rows[i]["zeros"] for i in judged) if judged else None,
                }
                if baseline_name and present:
                    base = runs[baseline_name]
                    entry["changed_vs_0.50"] = statistics.fmean(
                        len(_top_keys(q, quality._items(data[q])[index])
                            - _top_keys(q, quality._items(base[q])[index]))
                        for q in present if q in base
                    )
                summary.setdefault(stem, {}).setdefault(split, {})[view_name] = entry
    _print(summary)
    (folder / f"{name}-report.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1))
    # 各权重前 10 里没打过分的段落合成一份盲评单（打乱、去掉作者标题名次，看不到出自哪个权重）。默认只收段落级
    # （问库、接口）和片段级（检索页默认），文章级卡片是检索页的旧视图，要评加 --pool-views article,chunk,passage。
    quality.pool([folder / f"{stem}.json" for stem in runs], folder / name, views=pool_views)
    return summary


def _fmt(value, digits: int = 3) -> str:
    return "  -  " if value is None else f"{value:.{digits}f}"


def _print(summary: dict) -> None:
    print("NDCG 按 quality.py metrics 的口径（理想排序取这一版结果里打过分的段落）；")
    print("横比 NDCG 的理想排序取各权重结果合起来打过分的段落，几个权重之间比这一列。")
    print("只算前 10 里至少有一条打过分的题。没打分的条数多时，NDCG 说明不了什么，先盲评。")
    for split in ("tune", "hold"):
        for view_name, _ in VIEWS:
            print(f"\n{split} {view_name}")
            print("  版本                NDCG   横比NDCG  平均分  0分/题  有分的题  已判/前10条  比0.50换了几条/题")
            for stem, splits in summary.items():
                entry = splits.get(split, {}).get(view_name)
                if not entry:
                    continue
                total = entry["judged"] + entry["unlabelled"]
                print(
                    f"  {stem:18} {_fmt(entry['ndcg'])}  {_fmt(entry['ndcg_union'])}    {_fmt(entry['mean'], 2)}"
                    f"   {_fmt(entry['zeros'], 2)}   {entry['judged_questions']:2}/{entry['questions']:<2}"
                    f"      {entry['judged']:3}/{total:<3}       {_fmt(entry.get('changed_vs_0.50'), 1)}"
                )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    default_dir = Path(os.environ["DATA_DIR"]) / "quality-eval" if os.environ.get("DATA_DIR") else Path(
        "data/quality-eval"
    )
    parser.add_argument("--dir", default=str(default_dir), help="结果和盲评单放哪（不进仓库）")
    parser.add_argument("--name", default="fusion", help="结果文件名的前缀")
    sub = parser.add_subparsers(dest="command", required=True)
    run_parser = sub.add_parser("run", help="在 app 容器里跑：正式库只读，按几个字面权重各跑一遍")
    run_parser.add_argument("--weights", default="0.3,0.4,0.5,0.6,0.7", help="字面权重，逗号隔开（线上是 0.5）")
    run_parser.add_argument(
        "--lexical-only", type=float, default=None,
        help="设计里的第二个开关：算过意思分、意思分为 0（只靠字面进来）的段落再乘这个数，比如 0.6",
    )
    run_parser.add_argument("--with-new-hold", action="store_true", help="连 new_hold 留到最后验证的题一起跑")
    report_parser = sub.add_parser("report", help="宿主机上跑：各权重的指标、没打分的条数，出盲评单")
    report_parser.add_argument(
        "--pool-views", default="chunk,passage", help="盲评单收哪几种结果：article、chunk、passage，逗号隔开",
    )
    args = parser.parse_args()
    folder = Path(args.dir).expanduser()
    folder.mkdir(parents=True, exist_ok=True)
    if args.command == "run":
        if args.lexical_only is not None and not 0 < args.lexical_only <= 1:
            raise SystemExit("--lexical-only 要在 0～1 之间")
        run(folder, args.name, _weights(args.weights), args.lexical_only, args.with_new_hold)
    else:
        names = [item.strip() for item in args.pool_views.split(",") if item.strip()]
        if not names or any(item not in LEVELS for item in names):
            raise SystemExit("--pool-views 只能是 article、chunk、passage")
        report(folder, args.name, tuple(LEVELS.index(item) for item in names))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
