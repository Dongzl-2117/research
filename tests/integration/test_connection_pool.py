"""网页的连接用完留给下一个请求（pool.Pool）：拿到的要和新开的一样，断了的要认得出来。"""

import threading
from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest

from researchlib import db
from researchlib import pool as pools
from researchlib.pool import Pool, beside


@pytest.fixture
def pool(conn, settings):
    made = Pool(lambda: db.connect(settings), keep=1)
    yield made
    made.close()


def _pid(conn):
    return conn.execute("SELECT pg_backend_pid() AS pid").fetchone()["pid"]


def _setting(conn, name):
    return conn.execute("SELECT current_setting(%s) AS value", (name,)).fetchone()["value"]


def test_the_next_request_gets_the_same_connection_as_good_as_new(pool):
    first = pool.take()
    pid = _pid(first)
    first.execute("SET enable_sort = off")
    first.execute("SET zhparser.multi_short = off")
    first.execute("CREATE TEMP TABLE scratch (n int)")
    first.execute("SELECT pg_advisory_lock(4217)")
    first.commit()
    pool.give_back(first)

    second = pool.take()
    assert _pid(second) == pid
    assert _setting(second, "enable_sort") == "on"
    assert _setting(second, "zhparser.multi_short") == "on"
    assert _setting(second, "random_page_cost") == "1.1"
    assert second.execute("SELECT to_regclass('scratch') AS name").fetchone()["name"] is None
    assert second.execute(
        "SELECT count(*) AS n FROM pg_locks WHERE locktype = 'advisory' AND pid = %s", (pid,)
    ).fetchone()["n"] == 0
    pool.give_back(second)


def test_work_left_unfinished_is_undone(pool, conn):
    used = pool.take()
    used.execute("INSERT INTO app_state (key, value, updated_at) VALUES ('pool-test', '{}', now())")
    with pytest.raises(psycopg.errors.DivisionByZero):
        used.execute("SELECT 1/0")
    pool.give_back(used)
    again = pool.take()
    assert again is used
    assert again.execute("SELECT 1 FROM app_state WHERE key = 'pool-test'").fetchone() is None
    pool.give_back(again)


def test_a_connection_the_database_dropped_is_replaced(pool, conn):
    dropped = pool.take()
    pid = _pid(dropped)
    pool.give_back(dropped)
    conn.execute("SELECT pg_terminate_backend(%s, 5000)", (pid,))
    conn.commit()
    fresh = pool.take()
    assert _pid(fresh) != pid
    pool.give_back(fresh)


def test_it_keeps_only_so_many_and_none_after_closing(pool):
    one, two = pool.take(), pool.take()
    pool.give_back(one)
    pool.give_back(two)
    assert not one.closed and two.closed
    pool.close()
    assert one.closed
    late = pool.take()
    pool.give_back(late)
    assert late.closed


def test_work_beside_runs_once_on_another_connection(conn, settings):
    made = Pool(lambda: db.connect(settings))
    mine = made.take()
    asked, begun = [], threading.Event()

    def first(other):
        begun.set()
        asked.append(1)
        return _pid(other)

    theirs = beside(mine, first)
    assert begun.wait(5) and theirs() == theirs() != _pid(mine) and asked == [1]
    begun.clear()
    wrong = beside(mine, lambda other: begun.set() or other.execute("SELECT 1/0"))
    assert begun.wait(5)
    with pytest.raises(psycopg.errors.DivisionByZero):
        wrong()
    assert _pid(mine)  # 那边出错，自己这条照常用
    made.give_back(mine)
    made.close()


def test_work_beside_waits_for_no_one(conn, settings, monkeypatch):
    """线程都占着时不排队，拿结果的时候用自己那条查；不是从 Pool 拿的连接也是。"""
    made = Pool(lambda: db.connect(settings))
    mine, held = made.take(), threading.Event()
    with ThreadPoolExecutor(max_workers=1) as lanes:
        monkeypatch.setattr(pools, "LANES", lanes)
        lanes.submit(held.wait)
        assert beside(mine, _pid)() == _pid(mine)
        held.set()
    assert beside(conn, _pid)() == _pid(conn)
    made.give_back(mine)
    made.close()


def test_matching_is_priced_so_the_index_is_used(conn):
    row = conn.execute(
        "SELECT procost FROM pg_proc WHERE oid = 'ts_match_vq(tsvector, tsquery)'::regprocedure"
    ).fetchone()
    assert row["procost"] == db.MATCH_COST
