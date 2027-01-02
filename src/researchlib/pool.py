"""网页用的数据库连接：用完留给下一个请求；一个请求里互不相干的几条查询，各用一条同时查。"""

from __future__ import annotations

import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from functools import cache

import psycopg

# 一共最多这么多条查询借别的连接同时查，再多的留在自己那条连接上查。数据库那台机器四个核，多了也快不了。
LANES = ThreadPoolExecutor(max_workers=8, thread_name_prefix="lane")


class Pool:
    """新开一条连接，Postgres 要起一个进程，再把用到的每张表长什么样、每个扩展和词典从头读一遍，头几句 SQL 都慢：一页多
    花十来毫秒，按意思找的第一句多四十。还回来的连接先把这次的事务和设置清掉（DISCARD ALL），下一个请求拿到的和新开的
    一样。
    """

    def __init__(self, connect: Callable[[], psycopg.Connection], keep: int = 10) -> None:
        """keep：闲着的最多留几条，多出来的用完就关。一条闲连接在数据库那边占十几 MB。"""
        self._connect, self._keep = connect, keep
        self._idle: list[psycopg.Connection] = []
        self._lock = threading.Lock()

    def take(self) -> psycopg.Connection:
        while True:
            with self._lock:
                conn = self._idle.pop() if self._idle else None
            if conn is None:
                conn = self._connect()
                # 同一句 SQL 跑过几遍，驱动会改用事先备好的，数据库随后可能换成不看参数的计划。
                conn.prepare_threshold = None
                conn.pool = self
                return conn
            try:  # 数据库重启过，留着的就断了。
                conn.execute("SELECT 1")
            except psycopg.Error:
                conn.close()
            else:
                return conn

    def give_back(self, conn: psycopg.Connection) -> None:
        try:
            conn.rollback()
            conn.autocommit = True
            conn.execute("DISCARD ALL")
            conn.autocommit = False
        except psycopg.Error:
            conn.close()
            return
        with self._lock:
            if len(self._idle) < self._keep:
                self._idle.append(conn)
                return
        conn.close()

    def close(self) -> None:
        with self._lock:
            idle, self._idle, self._keep = self._idle, [], 0
        for conn in idle:
            conn.close()


def beside[T](conn: psycopg.Connection, work: Callable[[psycopg.Connection], T]) -> Callable[[], T]:
    """另用一条连接先查着，返回拿结果的函数（叫几次都是同一份，出的错也在那时抛）。只给只读的查询用：
    conn 上没提交的它看不见。

    conn 不是 Pool 里拿的（命令行、测试），或者线程都占着、还没轮到它，就在拿结果的时候用 conn 自己查。
    """
    pool = getattr(conn, "pool", None)
    if pool is None:
        return cache(lambda: work(conn))

    def run() -> T:
        other = pool.take()
        try:
            return work(other)
        finally:
            pool.give_back(other)

    future = LANES.submit(run)
    return cache(lambda: work(conn) if future.cancel() else future.result())
