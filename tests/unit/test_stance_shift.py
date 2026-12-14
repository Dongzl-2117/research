"""关注页的两件纯计算：作者对一家公司的态度转向，按公司归拢的近况。只喂假数据，不连库。"""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from researchlib import stance_shift as ss

SHANGHAI = ZoneInfo("Asia/Shanghai")


def _row(article_id, day, stance, *, author="方伟", company=1, hour=9, time_known=True):
    moment = datetime(2026, 11, day, hour, 0, tzinfo=SHANGHAI) if day else None
    return {
        "company_id": company,
        "author": author,
        "article_id": article_id,
        "stance": stance,
        "published_at": moment,
        "time_known": time_known,
        "date": moment.strftime("%Y-%m-%d") if moment else "日期不详",
    }


def _shape(events):
    return [
        (e["company_id"], e["author"], e["before"]["article_id"], e["after"]["article_id"], e["held"]) for e in events
    ]


def test_a_settled_view_that_turns_is_a_change():
    rows = [_row(1, 1, "positive"), _row(2, 5, "positive"), _row(3, 9, "negative")]
    events = ss.stance_changes(rows)
    assert _shape(events) == [(1, "方伟", 2, 3, 2)]
    # 原来的方向从哪天起：第一条看好那天。
    assert events[0]["held_from"] == "2026-11-01"


def test_one_old_view_is_not_enough_and_back_and_forth_is_not_a_change():
    # 相邻两条常常说两件事（11-11 去掉公司页筛选的原因）：一来一回不算，只有一条旧判断也不算。
    assert ss.stance_changes([_row(1, 1, "positive"), _row(2, 5, "negative")]) == []
    flip = [_row(1, 1, "positive"), _row(2, 3, "negative"), _row(3, 5, "positive"), _row(4, 7, "negative")]
    assert ss.stance_changes(flip) == []
    # 要求放宽到一次时，相邻的每一处都算。
    assert len(ss.stance_changes(flip, settled=1)) == 3


def test_neutral_and_mixed_are_not_directions_and_do_not_break_a_run():
    rows = [
        _row(1, 1, "negative"),
        _row(2, 2, "neutral"),
        _row(3, 3, "negative"),
        _row(4, 4, "mixed"),
        _row(5, 6, "positive"),
        _row(6, 8, "neutral"),
    ]
    assert _shape(ss.stance_changes(rows)) == [(1, "方伟", 3, 5, 2)]


def test_authors_and_companies_are_compared_separately():
    rows = [
        _row(1, 1, "positive", author="方伟"),
        _row(2, 2, "positive", author="王小明"),
        _row(3, 3, "positive", author="方伟"),
        _row(4, 4, "negative", author="王小明"),
        _row(5, 5, "positive", company=2),
        _row(6, 6, "positive", company=2),
        _row(7, 7, "negative", company=1),
        _row(8, 8, "negative", company=2),
    ]
    # 王小明只有一条看好，转了也不算；方伟对两家公司各转一次，新的在前。
    assert _shape(ss.stance_changes(rows)) == [(2, "方伟", 6, 8, 2), (1, "方伟", 3, 7, 2)]


def test_order_that_cannot_be_told_is_not_a_change():
    # 同一天里有只写日期的判断，这一天算一步；这一步里看好看淡都有，排不出先后，前后从头数。
    rows = [
        _row(1, 1, "positive"),
        _row(2, 2, "positive"),
        _row(3, 3, "negative", time_known=False, hour=0),
        _row(4, 3, "positive", hour=15),
        _row(5, 5, "negative"),
    ]
    assert ss.stance_changes(rows) == []
    # 同一天都有钟点就能排出先后：上午还看好、下午转看淡，算一次。
    rows = [_row(1, 1, "positive"), _row(2, 3, "positive", hour=9), _row(3, 3, "negative", hour=15)]
    assert _shape(ss.stance_changes(rows)) == [(1, "方伟", 2, 3, 2)]
    # 同一时刻同方向的几条合成一步：两篇同时发的看好只算原来的方向出现了一次。
    rows = [_row(1, 1, "positive"), _row(2, 1, "positive"), _row(3, 4, "negative")]
    assert ss.stance_changes(rows) == []


def test_undated_views_do_not_count_and_since_keeps_recent_turns():
    rows = [_row(1, None, "positive"), _row(2, 1, "positive"), _row(3, 4, "negative")]
    assert ss.stance_changes(rows) == []
    rows = [
        _row(1, 1, "positive"),
        _row(2, 2, "positive"),
        _row(3, 3, "negative"),
        _row(4, 10, "negative"),
        _row(5, 20, "positive"),
    ]
    assert _shape(ss.stance_changes(rows)) == [(1, "方伟", 4, 5, 2), (1, "方伟", 2, 3, 2)]
    since = datetime(2026, 11, 15, tzinfo=SHANGHAI)
    assert _shape(ss.stance_changes(rows, since=since)) == [(1, "方伟", 4, 5, 2)]


def _card(article_id, company, day, *, falsifiers=(), author="方伟"):
    return {
        "company_id": company,
        "article_id": article_id,
        "author": author,
        "published_at": datetime(2026, 11, day, 9, tzinfo=SHANGHAI),
        "judgment": f"判断 {article_id}",
        "falsifiers": list(falsifiers),
    }


def test_board_lists_active_companies_newest_first_with_latest_views_and_falsifiers():
    companies = {
        1: {"id": 1, "name": "腾讯", "ticker": "0700.HK"},
        2: {"id": 2, "name": "苹果", "ticker": "AAPL"},
        3: {"id": 3, "name": "美团", "ticker": "3690.HK"},
        4: {"id": 4, "name": "没动静", "ticker": "未上市"},
    }
    deep = {
        1: {"deep": 4, "last_at": datetime(2026, 11, 2, tzinfo=SHANGHAI)},
        3: {"deep": 2, "last_at": datetime(2026, 11, 25, tzinfo=SHANGHAI)},
        9: {"deep": 7, "last_at": datetime(2026, 11, 26, tzinfo=SHANGHAI)},  # 不在公司表里的不列
    }
    views = [
        _card(14, 1, 20, falsifiers=["广告加载率见顶"]),
        _card(13, 1, 18, falsifiers=["广告 加载率见顶！", "视频号时长下滑"]),
        _card(12, 1, 15),
        _card(11, 1, 10, falsifiers=["回购停了", "第四条不放"]),
        _card(21, 2, 12),
    ]
    change = {
        "company_id": 2,
        "author": "王小明",
        "before": _card(20, 2, 3),
        "after": _card(22, 2, 22),
        "held": 2,
        "held_from": "2026-11-01",
    }
    board = ss.watch_board(companies, deep, views, [change], falsifiers=3)
    assert [row["name"] for row in board] == ["美团", "苹果", "腾讯"]
    tencent = board[-1]
    assert tencent["deep"] == 4 and tencent["views"] == 4
    assert [card["article_id"] for card in tencent["latest"]] == [14, 13, 12]
    # 推翻条件按字去重（空白、标点不算），新的在前，每家最多三条。
    assert [item["text"] for item in tencent["falsifiers"]] == ["广告加载率见顶", "视频号时长下滑", "回购停了"]
    assert tencent["falsifiers"][0]["view"]["article_id"] == 14
    assert board[1]["changes"] == [change] and board[1]["active_at"].day == 22
    assert all("_seen" not in row for row in board)


def test_board_is_the_same_for_everyone():
    # 服务器排的表不看谁在看：没有名单参数，同样的输入一定同样的输出（加星只在浏览器里挪位置）。
    companies = {1: {"id": 1, "name": "腾讯", "ticker": "0700.HK"}}
    deep = {1: {"deep": 1, "last_at": datetime(2026, 11, 2, tzinfo=SHANGHAI)}}
    first = ss.watch_board(companies, deep, [], [])
    assert first == ss.watch_board(companies, deep, [], [])
    assert set(first[0]) == {"id", "name", "ticker", "deep", "latest", "views", "changes", "falsifiers", "active_at"}


def test_windows_are_what_the_page_says():
    assert ss.ACTIVE_DAYS == 30 and ss.CHANGE_DAYS == 60 and ss.SETTLED == 2
    now = datetime(2026, 12, 14, tzinfo=SHANGHAI)
    rows = [
        {**_row(1, 1, "positive"), "published_at": now - timedelta(days=90), "date": "2026-09-15"},
        {**_row(2, 1, "positive"), "published_at": now - timedelta(days=80), "date": "2026-09-25"},
        {**_row(3, 1, "negative"), "published_at": now - timedelta(days=61), "date": "2026-10-14"},
    ]
    assert ss.stance_changes(rows, since=now - timedelta(days=ss.CHANGE_DAYS)) == []
