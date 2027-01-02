"""Postgres 连接。每条连接都带上同一套 zhparser 参数，避免索引和查询分词不一致。"""

from __future__ import annotations

import logging
import threading
from collections.abc import Iterator
from contextlib import contextmanager

import psycopg
from psycopg.rows import dict_row

from researchlib import bylines, embeddings
from researchlib.chunks import backfill_missing_chunks
from researchlib.companies import seed_companies
from researchlib.config import Settings
from researchlib.migrate import migrate
from researchlib.posters import refresh_poster_roles
from researchlib.sources import load_sources, sync_sources
from researchlib.visibility import refresh_length_floors

logger = logging.getLogger(__name__)

# 应用自己的连接带这几样设置，psql、备份不受影响：
# - 三个分词参数：存的时候和查的时候切法一样。没装 zhparser 的库里写着也不碍事。
# - 关掉 JIT：估价过了十万（召回段落、按意思找的几条 SQL 常常过），Postgres 先花一两百毫秒把表达式编译成机器码，
#   再省下的执行时间远不到这么多。这个库的查询都是一次几毫秒到几百毫秒的小查询，用不上。
# - 顺序扫描每次从表头开始（synchronize_seqscans=off）。默认开着时，大表（段落块表三百多 MB）的顺序扫描从上一次
#   停下的地方接着扫。一路全文召回先取命中的前 FTS_POOL 块，没有排序：命中超过这么多块、计划又是顺序扫描时，
#   同一个词连搜两次进池子的块不一样，结果跟着变（迁移 036 补了统计以后，「苹果 服务收入」这类词会走到这种计划）。
# - 随机读一页只比顺着读贵一成（random_page_cost，默认是四倍，那是给机械硬盘估的）。库在固态盘上，大半还在内存里。
#   按四倍估，「苹果 服务收入」宁可把四十四万段从头读到尾，七百毫秒；走索引是两百。
CONNECT_OPTIONS = (
    "-c zhparser.punctuation_ignore=on -c zhparser.seg_with_duality=on -c zhparser.multi_short=on"
    " -c jit=off -c synchronize_seqscans=off -c random_page_cost=1.1"
)


def connect(settings: Settings) -> psycopg.Connection:
    embeddings.configure(settings)
    return psycopg.connect(settings.database_url, row_factory=dict_row, options=CONNECT_OPTIONS)


# 认一行的全文索引列里有没有这几个词，要把这一列从大字段里读出来解压，一行一微秒多。Postgres 把它当加减法一样便宜，
# 就常常逐行认，不走全文索引。备份里不带系统函数的改动，所以每次启动看一眼，不写成迁移。
MATCH_COST = 100


def _price_matching(conn: psycopg.Connection) -> None:
    known = conn.execute(
        "SELECT procost FROM pg_proc WHERE oid = 'ts_match_vq(tsvector, tsquery)'::regprocedure"
    ).fetchone()
    if known["procost"] != MATCH_COST:
        try:
            with conn.transaction():
                conn.execute(f"ALTER FUNCTION ts_match_vq(tsvector, tsquery) COST {MATCH_COST}")
        except psycopg.Error as exc:  # 账号不是管理员，或另一个进程同时在改：照旧能搜，慢一些
            logger.warning("全文匹配的估价没改成：%s", exc)
    conn.commit()


class Pool:
    """网页用的连接，用完留着给下一个请求。

    新开一条，Postgres 要起一个进程，再把用到的每张表长什么样、每个扩展和词典从头读一遍，头几句 SQL 都慢：一页多花十来
    毫秒，按意思找的第一句多四十。还回来的连接先把这次的事务和设置清掉（DISCARD ALL），下一个请求拿到的和新开的一样。
    """

    def __init__(self, settings: Settings, keep: int = 8) -> None:
        """keep：闲着的最多留几条，多出来的用完就关。一条闲连接在数据库那边占十几 MB。"""
        self.settings, self.keep = settings, keep
        self._idle: list[psycopg.Connection] = []
        self._lock = threading.Lock()

    def take(self) -> psycopg.Connection:
        while True:
            with self._lock:
                conn = self._idle.pop() if self._idle else None
            if conn is None:
                conn = connect(self.settings)
                # 同一句 SQL 跑过几遍，驱动会改用事先备好的，数据库随后可能换成不看参数的计划。
                conn.prepare_threshold = None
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
            if len(self._idle) < self.keep:
                self._idle.append(conn)
                return
        conn.close()

    def close(self) -> None:
        with self._lock:
            idle, self._idle, self.keep = self._idle, [], 0
        for conn in idle:
            conn.close()


def prepare(settings: Settings) -> psycopg.Connection:
    """迁移、同步白名单和公司种子。调用方负责关闭连接。"""
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    conn = connect(settings)
    try:
        migrate(conn)
        sources = load_sources(settings.sources_path)
        sync_sources(conn, sources)
        seed_companies(conn)
        # 星主的星球昵称（poster_names）改了，按新名单重算已入库帖子的原创标记，不用重新导入。
        refresh_poster_roles(conn, sources)
        # 来源的短帖门槛（min_chars）改了，按新门槛重标已入库的短帖。
        refresh_length_floors(conn, sources)
        # 一个来源里另成一栏的文章（文末贴着牌子的）换个名字写，照图片里的字认。
        bylines.mark(conn, sources)
        conn.commit()
        # 装了 pgvector 才建向量表；没装就只走关键词检索。
        embeddings.ensure_schema(conn)
        _price_matching(conn)
        # 003_retrieval 之前入库的文章没有段落块。只补缺的，已有的不动。
        # 不在这里跑摘要；全库摘要只由 research-digest 手动执行。
        backfill_missing_chunks(conn)
    except Exception:
        conn.rollback()
        conn.close()
        raise
    return conn


@contextmanager
def session(settings: Settings) -> Iterator[psycopg.Connection]:
    conn = prepare(settings)
    try:
        yield conn
    finally:
        conn.close()
