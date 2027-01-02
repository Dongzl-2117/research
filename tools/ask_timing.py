"""问 AI 开写以前，网站自己找材料要多久、慢在哪：只读，不登记，不调写回答的模型（只算问题的向量，本机的服务，不花钱）。

    python tools/ask_timing.py explain 拼多多
    python tools/ask_timing.py compare 美团 京东 --python 20
    python tools/ask_timing.py free 英伟达的护城河牢不牢

先照登记时那样找一遍（display），再照交给模型那样找 --times 遍（deep）。列的是最后一遍：哪句 SQL、共几次、几毫秒；
--python N 另带剖析跑一遍，列最费时的 N 个函数（数偏大，只看比例）。--digest 印找到的段落的哈希，改代码前后比用。
模型补的要点这里没有，线上真问的会多找几遍。怎么在 Mac mini 上跑见 docs/speed.md。
"""

from __future__ import annotations

import argparse
import cProfile
import hashlib
import pstats
import sys
import threading
import time
import urllib.request
from collections import defaultdict

import psycopg

SLOTS = {"explain": ("company",), "compare": ("a", "b"), "change": ("author", "company"), "debate": ("topic",),
         "critique": ("claim",), "free": ("question",)}
SPENT: dict[str, list[float]] = defaultdict(list)


def _timed(owner, name: str, label: str = "") -> None:
    real = getattr(owner, name)

    def call(*args, **kwargs):
        began = time.perf_counter()
        try:
            return real(*args, **kwargs)
        finally:
            frame = sys._getframe(1)
            while frame is not None and not frame.f_globals.get("__name__", "").startswith("researchlib."):
                frame = frame.f_back
            where = label or (f"{frame.f_globals['__name__'][12:]}.{frame.f_code.co_name}:{frame.f_lineno}"
                              if frame is not None else "?")
            aside = "（同时查着）" if threading.current_thread().name.startswith("lane") else ""
            SPENT[aside + where].append((time.perf_counter() - began) * 1000)

    setattr(owner, name, call)


def _digest(passages) -> str:
    told = "\n\n".join(f"{one.article_id}\n{one.before}\n{one.body}\n{one.after}" for one in passages)
    return hashlib.sha256(told.encode()).hexdigest()[:16]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("form", choices=sorted(SLOTS))
    parser.add_argument("words", nargs="+")
    parser.add_argument("--times", type=int, default=2)
    parser.add_argument("--sql", type=int, default=16)
    parser.add_argument("--python", type=int, default=0)
    parser.add_argument("--digest", action="store_true")
    args = parser.parse_args()

    from researchlib import ask_forms, ask_gather
    from researchlib.config import Settings
    from researchlib.db import connect
    from researchlib.sources import enabled_sources, load_sources
    from researchlib.web.app import create_app
    from researchlib.web.queries import Scope

    settings = Settings.from_env()
    create_app()  # 向量服务在这里接上
    sources = enabled_sources(load_sources(settings.sources_path))
    scope = Scope(source_ids=[source.id for source in sources])
    form = ask_forms.clean(args.form, dict(zip(SLOTS[args.form], args.words, strict=True)))
    _timed(psycopg.Cursor, "execute")
    _timed(psycopg.Cursor, "fetchall")
    _timed(urllib.request, "urlopen", "（算向量）")

    def once(purpose: str, profile: cProfile.Profile | None = None) -> None:
        SPENT.clear()
        with connect(settings) as conn:
            began = time.perf_counter()
            if profile is not None:
                profile.enable()
            found = ask_gather.gather(conn, form, scope, sources, purpose=purpose)
            if profile is not None:
                profile.disable()
            took = (time.perf_counter() - began) * 1000
            conn.rollback()
        own = sum(sum(each) for name, each in SPENT.items() if name[0] != "（")
        print(f"{args.form} {' '.join(args.words)}  {purpose}  {took:.0f} 毫秒，这条线程上的库 {own:.0f}"
              f"，{len(found.passages)} 段" + (f"  {_digest(found.passages)}" if args.digest else ""))

    once("display")
    for _ in range(args.times):
        once("deep")
    for name, each in sorted(SPENT.items(), key=lambda item: -sum(item[1]))[: args.sql]:
        print(f"    {sum(each):7.1f}  {len(each):4d} 次  {name}")
    if args.python:
        profile = cProfile.Profile()
        once("deep", profile)
        pstats.Stats(profile).sort_stats("tottime").print_stats(args.python)


if __name__ == "__main__":
    main()
