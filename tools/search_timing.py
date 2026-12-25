"""一次搜索慢在哪一步：在 Mac mini 的容器里跑，只读，不调模型。

页面响应里的 Server-Timing 只有一个总数。这个脚本照搜索页的办法搜一遍，列出每条 SQL 花了多久、是哪个函数发的，
最慢的几条再附上 EXPLAIN (ANALYZE, BUFFERS)。镜像里没有 tools/，从标准输入喂进去：

    curl -fsS https://raw.githubusercontent.com/Dongzl-2117/research/main/tools/search_timing.py |
        docker compose exec -T app python - 广告 'Costco 商业模式'

参数是要搜的词，--explain N 是最慢的几条附计划（默认 2，0 不附）。每个词搜两遍：第一遍含读盘，第二遍在缓存里。
"""

from __future__ import annotations

import argparse
import sys
import time

from researchlib import db
from researchlib.config import Settings
from researchlib.retrieval import search_fragments
from researchlib.sources import enabled_sources, load_sources
from researchlib.web.queries import Scope

SHOWN_MS = 30


class Timed:
    """包一层连接，记下每条 SQL 的用时。search_fragments 只用到 execute 和 cursor 以外的几样，其余原样转给连接。"""

    def __init__(self, conn):
        self._conn = conn
        self.calls: list[tuple[float, str, str, object, int]] = []

    def __getattr__(self, name):
        return getattr(self._conn, name)

    def execute(self, sql, params=None, **options):
        began = time.perf_counter()
        cursor = self._conn.execute(sql, params, **options)
        spent = (time.perf_counter() - began) * 1000
        self.calls.append((spent, sys._getframe(1).f_code.co_name, str(sql), params, cursor.rowcount))
        return cursor


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("words", nargs="+", help="要搜的词，一个参数一次搜索")
    parser.add_argument("--explain", type=int, default=2, help="最慢的几条附执行计划")
    args = parser.parse_args()
    settings = Settings.from_env()
    sources = enabled_sources(load_sources(settings.sources_path))
    with db.connect(settings) as conn:
        db.ensure_search_session(conn)
        conn.execute("SET default_transaction_read_only = on")
        conn.commit()
        for words in args.words:
            for turn in (1, 2):
                timed = Timed(conn)
                began = time.perf_counter()
                found = search_fragments(
                    timed, words, Scope(source_ids=[source.id for source in sources]), sources, told=True)
                total = (time.perf_counter() - began) * 1000
                in_sql = sum(call[0] for call in timed.calls)
                print(f"\n== {words}（第 {turn} 遍）{total:.0f} 毫秒，SQL {in_sql:.0f}，其余 {total - in_sql:.0f}；"
                      f"{found.total} 段")
                for spent, caller, _sql, _params, count in timed.calls:
                    if spent >= SHOWN_MS:
                        print(f"  {spent:7.0f} 毫秒  {caller}  {count} 行")
                conn.commit()
            for spent, caller, sql, params, _count in sorted(timed.calls, key=lambda call: -call[0])[: args.explain]:
                print(f"\n-- {words}：{caller}，{spent:.0f} 毫秒")
                for row in conn.execute("EXPLAIN (ANALYZE, BUFFERS) " + sql, params).fetchall():
                    print("  ", next(iter(row.values())))
                conn.commit()


if __name__ == "__main__":
    main()
