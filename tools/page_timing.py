"""一个页面在服务器上慢在哪：只读，不调模型，不开端口。

照网站的办法在进程里把页面做一遍，分开算：连库、每条 SQL（发出去到行变成 Python 对象）、其余的 Python。
镜像里没有 tools/，从标准输入喂进去：

    curl -fsS https://raw.githubusercontent.com/Dongzl-2117/research/main/tools/page_timing.py |
        docker compose exec -T app python - / /companies/28 /articles/22209

每页做 --times 遍（默认 5），报第一遍和其余的中位数。--sql N 列最慢的几处 SQL，--python N 列最费时的函数
（另跑一遍带 cProfile 的，数偏大，只看比例）。--plans N 印最慢的 N 条 SQL
的执行计划，另开只读的连接重跑。--digest 印页面正文的哈希：改代码前后各跑一遍，页面一字不差才相同。
--first 列的是第一遍，读者搜一个新词碰到的就是它。
--line N 把第一遍按先后摆开：从第几毫秒到第几毫秒在做什么，只列 N 毫秒以上的；中间的空当是这条线程自己的 Python。
--try "SET LOCAL …" 在撤得回的事务里换一种设置，把最慢的几条各跑一遍比用时。
怎么用、量到过什么，见 docs/speed.md。
"""

from __future__ import annotations

import argparse
import asyncio
import cProfile
import hashlib
import pstats
import statistics
import sys
import threading
import time
import urllib.request
from collections import defaultdict
from urllib.parse import quote, unquote

import psycopg

SPENT: dict[str, list[float]] = defaultdict(list)
ASKED: list[tuple[float, str, str, object]] = []
LINE: list[tuple[float, float, str]] = []  # 什么时候开始、什么时候做完、做什么


def _caller() -> str:
    frame = sys._getframe(2)
    while frame is not None:
        name = frame.f_globals.get("__name__", "")
        if name.startswith("researchlib") and not name.endswith(".db"):
            return f"{name.removeprefix('researchlib.')}.{frame.f_code.co_name}:{frame.f_lineno}"
        frame = frame.f_back
    return "?"


def _timed(owner, name: str, label: str | None = None) -> None:
    real = getattr(owner, name)

    def call(*args, **kwargs):
        began = time.perf_counter()
        try:
            return real(*args, **kwargs)
        finally:
            took, caller = (time.perf_counter() - began) * 1000, label or _caller()
            if threading.current_thread().name.startswith("lane"):
                caller = f"（同时查着）{caller}"
            SPENT[caller].append(took)
            LINE.append((began, began + took / 1000, caller))
            if name == "execute" and isinstance(args[1], str) and args[1].lstrip()[:4].upper() in ("SELE", "WITH"):
                ASKED.append((took, caller, args[1], args[2] if len(args) > 2 else kwargs.get("params")))

    setattr(owner, name, call)


def _timed_waits(reader) -> None:
    """重排是先叫它读、后来要结果：只记来要的时候等了多久。"""
    real = reader.__call__

    def call(self, *args, **kwargs):
        read = real(self, *args, **kwargs)

        def waited():
            began = time.perf_counter()
            try:
                return read()
            finally:
                SPENT["（等重排读完）"].append((time.perf_counter() - began) * 1000)
                LINE.append((began, time.perf_counter(), "（等重排读完）"))

        return waited

    reader.__call__ = call


async def _get(app, path: str, headers: list[tuple[bytes, bytes]]) -> tuple[int, bytes]:
    route, _, query = quote(path, safe="/?&=%+").partition("?")
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET", "scheme": "http",
             "path": unquote(route), "raw_path": route.encode(), "query_string": query.encode(), "root_path": "",
             "headers": [(b"host", b"127.0.0.1:8088"), *headers], "client": ("127.0.0.1", 1),
             "server": ("127.0.0.1", 8088)}
    status, body = 0, b""
    asked = False

    async def receive():
        nonlocal asked
        if asked:
            await asyncio.sleep(3600)
        asked = True
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        nonlocal status, body
        if message["type"] == "http.response.start":
            status = message["status"]
        elif message["type"] == "http.response.body":
            body += message.get("body", b"")

    await app(scope, receive, send)
    return status, body


def _laid_out(began: float, ended: float, least: float) -> None:
    """一遍里先做什么后做什么。重排的每一段、别的线程上的各占一行，缩进去；连着的空当单写。"""
    at = began
    for start, stop, what in sorted(LINE):
        aside = what.startswith(("（同时查着）", "（重排读一段"))
        if not aside and start > at and (start - at) * 1000 >= least:
            print(f"    {(at - began) * 1000:6.0f} 到 {(start - began) * 1000:6.0f}  Python")
        if (stop - start) * 1000 >= least:
            print(f"    {(start - began) * 1000:6.0f} 到 {(stop - began) * 1000:6.0f}  {'    ' * aside}{what}")
        at = at if aside else max(at, stop)
    print(f"    {(at - began) * 1000:6.0f} 到 {(ended - began) * 1000:6.0f}  Python")


def _tries(count: int, tries: list[str]) -> None:
    """最慢的几条 SQL 换几种设置各跑两遍取快的。每一种都在自己的事务里改，跑完就撤回，不留下任何改动。"""
    from researchlib import db
    from researchlib.config import Settings

    slowest = sorted(ASKED, key=lambda one: -one[0])[:count]
    rows: list[list[float]] = [[] for _ in slowest]
    for change in ["", *tries]:
        with db.connect(Settings.from_env()) as conn:
            if change:
                conn.execute(change)
            for (_took, _caller, query, params), times in zip(slowest, rows, strict=True):
                plans = [conn.execute("EXPLAIN (ANALYZE) " + query, params).fetchall() for _ in range(2)]
                times.append(min(float(plan[-1]["QUERY PLAN"].split()[2]) for plan in plans))
            conn.rollback()
    print("    改设置以后各要几毫秒：原样 | " + " | ".join(tries))
    for (_took, caller, _query, _params), times in zip(slowest, rows, strict=True):
        print("    " + "".join(f"{ms:8.1f}" for ms in times) + f"  {caller}")
    print("    " + "".join(f"{sum(each):8.1f}" for each in zip(*rows, strict=True)) + "  合计")


def _plans(count: int) -> None:
    from researchlib import db
    from researchlib.config import Settings

    with db.connect(Settings.from_env()) as conn:
        conn.read_only = True
        for took, caller, query, params in sorted(ASKED, key=lambda one: -one[0])[:count]:
            print(f"    —— {took:.1f} 毫秒  {caller}")
            for row in conn.execute("EXPLAIN (ANALYZE, BUFFERS) " + query, params).fetchall():
                print("   ", row["QUERY PLAN"][:220])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("paths", nargs="+")
    parser.add_argument("--times", type=int, default=5)
    parser.add_argument("--sql", type=int, default=6)
    parser.add_argument("--python", type=int, default=0)
    parser.add_argument("--plans", type=int, default=0)
    parser.add_argument("--try", dest="tries", action="append", default=[], metavar="SQL",
                        help="最慢的 --plans 条 SQL，先执行这一句再跑一遍比用时，跑完撤回；可以写几次")
    parser.add_argument("--first", action="store_true", help="--sql 列的是第一遍：要用的数据还没读进内存时慢在哪")
    parser.add_argument("--line", type=float, default=0)
    parser.add_argument("--digest", action="store_true")
    args = parser.parse_args()

    from researchlib import rerank
    from researchlib.web.app import create_app

    app = create_app()
    owner = app.state.settings.site_owner_email
    headers = [(b"x-site-owner", owner.encode())] if owner else []
    _timed(psycopg, "connect", "（连库）")
    _timed(psycopg.Cursor, "execute")
    _timed(psycopg.Cursor, "fetchall")
    _timed(psycopg.Cursor, "fetchone")
    _timed(urllib.request, "urlopen", "（算向量，检索等着它）")
    _timed(rerank.Reader, "_read", "（重排读一段，几个线程一起读）")
    _timed_waits(rerank.Reader)

    async def run() -> None:
        for path in args.paths:
            took, split = [], []
            for _ in range(args.times):
                SPENT.clear()
                LINE.clear()
                ASKED.clear()
                began = time.perf_counter()
                status, body = await _get(app, path, headers)
                took.append((time.perf_counter() - began) * 1000)
                if args.line and len(took) == 1:
                    print(f"{path} 第一遍：")
                    _laid_out(began, time.perf_counter(), args.line)
                split.append({name: (len(each), sum(each)) for name, each in SPENT.items()})
            later = range(1, len(took)) if len(took) > 1 else range(1)
            middle = sorted(later, key=lambda i: took[i])[(len(later) - 1) // 2]
            linked = split[middle].get("（连库）", (0, 0.0))[1]
            sql = sum(ms for name, (_, ms) in split[middle].items() if name[0] != "（")
            first_sql = sum(ms for name, (_, ms) in split[0].items() if name[0] != "（" or name == "（连库）")
            print(f"{path}  {status}  {len(body) / 1024:.0f} KB  第一遍 {took[0]:.0f}（库 {first_sql:.0f}）"
                  f"  中位 {statistics.median(took[i] for i in later):.0f} 毫秒"
                  f" = 连库 {linked:.0f} + SQL {sql:.0f} + 其余 {took[middle] - linked - sql:.0f}")
            if args.digest:
                print("   ", hashlib.sha256(body).hexdigest()[:16])
            busiest = sorted(split[0 if args.first else middle].items(), key=lambda item: -item[1][1])
            for name, (count, ms) in [item for item in busiest if item[0] != "（连库）"][: args.sql]:
                print(f"    {ms:7.1f}  {count:4d} 次  {name}")
            if args.tries:
                _tries(args.plans or 12, args.tries)
            elif args.plans:
                _plans(args.plans)
            if args.python:
                profile = cProfile.Profile()
                # 页面的函数在线程池里跑，剖析器要装在那条线程上。
                from starlette import concurrency, routing

                real = concurrency.run_in_threadpool

                async def profiled(func, *a, real=real, profile=profile, **k):
                    return await real(lambda: profile.runcall(func, *a, **k))

                import fastapi.routing

                fastapi.routing.run_in_threadpool = profiled
                routing.run_in_threadpool = profiled
                try:
                    await _get(app, path, headers)
                finally:
                    fastapi.routing.run_in_threadpool = routing.run_in_threadpool = real
                stats = pstats.Stats(profile)
                rows = sorted(stats.stats.items(), key=lambda item: -item[1][2])[: args.python]
                for (file, line, func), (_, calls, own, whole, _) in rows:
                    where = file.split("researchlib/")[-1].split("site-packages/")[-1]
                    print(f"    自己 {own * 1000:6.1f}  连里面的 {whole * 1000:6.1f}  {calls:6d} 次"
                          f"  {where}:{line} {func}")

    asyncio.run(run())


if __name__ == "__main__":
    main()
