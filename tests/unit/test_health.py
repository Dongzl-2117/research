"""出问题才提示：状态文件 → 首页提示；Grok 连续失败计数；断更提示只看定时导入的来源。"""

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from researchlib import health
from researchlib.web.present import stale_sources

NOW = datetime(2026, 10, 20, 12, 0, tzinfo=UTC)


def _write(data_dir, task, **fields):
    path = data_dir / "status" / f"{task}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"task": task, **fields}, ensure_ascii=False), encoding="utf-8")


def test_nothing_to_say_when_everything_is_fine(tmp_path):
    assert health.notices(tmp_path, "Asia/Shanghai", now=NOW) == []
    _write(tmp_path, "backup", ok=True, at="2026-10-20T03:17:00Z", message="7.5M，6000 篇")
    _write(tmp_path, "restore-check", ok=True, at="2026-10-01T04:23:00Z")
    _write(tmp_path, "upkeep", ok=True, at="2026-09-01T00:00:00Z")
    assert health.notices(tmp_path, "Asia/Shanghai", now=NOW) == []


def test_failures_and_overdue_tasks_are_reported(tmp_path):
    _write(tmp_path, "backup", ok=False, at="2026-10-20T03:17:00Z", message="导出数据库失败（退出码 1）：连不上")
    _write(tmp_path, "restore-check", ok=True, at="2026-08-01T04:23:00Z")
    _write(tmp_path, "nightly", ok=True, at="2026-10-17T16:37:00Z")
    found = health.notices(tmp_path, "Asia/Shanghai", now=NOW)
    assert found[0] == "备份失败（10-20 11:17）：导出数据库失败（退出码 1）：连不上"
    assert any(text.startswith("试恢复已经 80 天没成功了") for text in found)
    assert any(text.startswith("夜间补齐已经 2 天没成功了") for text in found)


def test_summary_gives_states_and_times_without_messages(tmp_path):
    """给外面看的那一份（/api/v1/status）：任务名、状态、时间；报错原文不带，条数和 notices 一致。"""
    assert health.summary(tmp_path, "Asia/Shanghai", now=NOW)["problems"] == 0
    secret = "https://example.invalid/feed?key=不能露出去"
    _write(tmp_path, "backup", ok=True, at="2026-10-20T03:17:00Z", message="7.5M", warning="目的盘只剩 3 GB")
    _write(tmp_path, "crawl-stratechery", ok=False, at="2026-10-20T01:00:00Z", last_ok_at="2026-10-18T13:15:00Z",
           message=f"抓取失败（退出码 1）：{secret}")
    _write(tmp_path, "nightly", ok=True, at="2026-10-17T16:37:00Z")
    _write(tmp_path, "deploy", ok=True, at="2026-10-20T02:00:00Z", message="上线 abc1234")
    (tmp_path / "status" / "upkeep.json").write_text("{坏的", encoding="utf-8")
    _write(tmp_path, "llm", ok=False, at="2026-10-20T04:00:00Z", since="2026-10-20T03:00:00Z", failures=5,
           provider="DeepSeek", message=f"接口返回 503：{secret}")
    found = health.summary(tmp_path, "Asia/Shanghai", now=NOW)
    by_task = {item["task"]: item for item in found["tasks"]}
    assert [item["task"] for item in found["tasks"]] == [*health.TASKS, "llm"]
    assert by_task["backup"] == {
        "task": "backup", "label": "备份", "state": "ok", "at": "2026-10-20T03:17:00Z",
        "last_ok_at": "2026-10-20T03:17:00Z", "expected_within_hours": 36, "warning": True,
    }
    assert by_task["crawl-stratechery"]["state"] == "failed"
    assert by_task["crawl-stratechery"]["last_ok_at"] == "2026-10-18T13:15:00Z"
    assert by_task["nightly"]["state"] == "stale" and by_task["nightly"]["expected_within_hours"] == 50
    assert by_task["deploy"]["state"] == "ok" and "expected_within_hours" not in by_task["deploy"]
    assert by_task["upkeep"] == {"task": "upkeep", "label": "后台重算", "state": "unreadable"}
    assert by_task["crawl-latepost"] == {"task": "crawl-latepost", "label": "晚点LatePost抓取", "state": "unknown"}
    assert by_task["llm"] == {
        "task": "llm", "label": "DeepSeek 调用", "state": "failed", "at": "2026-10-20T04:00:00Z",
        "failures": 5, "since": "2026-10-20T03:00:00Z", "unavailable": False, "reason": "接口太忙",
    }
    assert found["checked_at"] == "2026-10-20T12:00:00Z" and found["deploy_waiting"] is False
    # 条数和 research-status 一样：备份的提醒、Stratechery 失败、夜间太久没成、后台重算读不出来、模型连续失败。
    assert found["problems"] == len(health.notices(tmp_path, "Asia/Shanghai", now=NOW)) == 5
    dumped = json.dumps(found, ensure_ascii=False)
    assert "message" not in dumped and "example.invalid" not in dumped and "不能露出去" not in dumped
    # 模型偶尔失败一两次不算问题。
    _write(tmp_path, "llm", ok=False, at="2026-10-20T04:00:00Z", failures=2, provider="DeepSeek")
    assert health.summary(tmp_path, "Asia/Shanghai", now=NOW)["tasks"][-1]["state"] == "ok"


def test_status_file_with_broken_bytes_still_counts(tmp_path):
    path = tmp_path / "status" / "backup.json"
    path.parent.mkdir(parents=True)
    path.write_bytes(b'{"task": "backup", "ok": false, "at": "2026-10-20T03:17:00Z", "message": "\xe5\xa4"}')
    assert health.notices(tmp_path, "Asia/Shanghai", now=NOW)[0].startswith("备份失败")


def test_llm_failures_are_counted_until_a_success(tmp_path):
    health.reset_llm_cache()
    health.record_llm(tmp_path, ok=True, provider="Grok")
    assert not (tmp_path / "status" / "llm.json").exists()
    for _ in range(3):
        health.record_llm(tmp_path, ok=False, error="Grok 接口返回 503：busy", provider="Grok")
    state = health.read_status(tmp_path, "llm")
    assert state["ok"] is False and state["failures"] == 3 and state["provider"] == "Grok"
    assert any("Grok 调用连续失败 3 次" in text for text in health.notices(tmp_path, "Asia/Shanghai"))
    health.record_llm(tmp_path, ok=True, provider="Grok")
    assert health.read_status(tmp_path, "llm")["ok"] is True
    assert health.notices(tmp_path, "Asia/Shanghai") == []
    health.record_llm(tmp_path, ok=False, error="没有 xAI 凭证", unavailable=True, provider="Grok")
    assert any("Grok 登录失效" in text for text in health.notices(tmp_path, "Asia/Shanghai"))
    health.reset_llm_cache()


def test_llm_notice_names_deepseek(tmp_path):
    health.reset_llm_cache()
    for _ in range(3):
        health.record_llm(tmp_path, ok=False, error="DeepSeek 接口返回 503：busy", provider="DeepSeek")
    assert any("DeepSeek 调用连续失败 3 次" in text for text in health.notices(tmp_path, "Asia/Shanghai"))
    health.reset_llm_cache()
    health.record_llm(tmp_path, ok=False, error="没有 DEEPSEEK_API_KEY", unavailable=True, provider="DeepSeek")
    found = health.notices(tmp_path, "Asia/Shanghai")
    assert any("DeepSeek 凭证不可用" in text and "DEEPSEEK_API_KEY" in text for text in found)
    health.reset_llm_cache()


def test_stale_banner_only_watches_scheduled_imports():
    every_three_days = [NOW - timedelta(days=20 + 3 * index) for index in range(15)]
    daily = [NOW - timedelta(days=1 + index) for index in range(15)]
    sources = [SimpleNamespace(id="a", name="甲公众号"), SimpleNamespace(id="b", name="乙星球")]
    fresh = NOW - timedelta(hours=5)
    times = {"a": every_three_days, "b": daily}
    # 定时导入在跑、只有甲停了：提示甲。
    found = stale_sources(
        sources, times, {"a": {"at": fresh, "origin": "crawl"}, "b": {"at": fresh, "origin": "crawl"}},
        "Asia/Shanghai", now=NOW,
    )
    assert [item["name"] for item in found] == ["甲公众号"]
    assert found[0]["idle_days"] == 20 and "3 天左右一篇" in found[0]["typical"] and found[0]["imported"]
    # 只手动导过归档、或者定时导入几天没跑了：不提示。
    assert stale_sources(sources, times, {"a": {"at": fresh, "origin": "archive"}}, "Asia/Shanghai", now=NOW) == []
    old = NOW - timedelta(days=5)
    assert stale_sources(sources, times, {"a": {"at": old, "origin": "crawl"}}, "Asia/Shanghai", now=NOW) == []
    # 定时导入的来源全都断更：多半是抓取本身停了，只说一次。
    both = {"a": every_three_days, "b": every_three_days}
    imports = {"a": {"at": fresh, "origin": "crawl"}, "b": {"at": fresh, "origin": "crawl"}}
    assert stale_sources(sources, both, imports, "Asia/Shanghai", now=NOW) == [
        {"all": True, "count": 2, "idle_days": 20}
    ]
    assert stale_sources(sources, {"a": every_three_days[:5]}, imports, "Asia/Shanghai", now=NOW) == []


def test_crawl_tasks_are_watched(tmp_path):
    _write(tmp_path, "crawl-fangwei-mp", ok=False, at="2026-10-20T00:10:00Z", message="缺少 DAJIALA_KEY")
    _write(tmp_path, "crawl-fangwei-zsxq", ok=True, at="2026-10-18T12:40:00Z")
    found = health.notices(tmp_path, "Asia/Shanghai", now=NOW)
    assert "方伟公众号抓取失败（10-20 08:10）：缺少 DAJIALA_KEY" in found
    assert any(text.startswith("方伟星球抓取已经 47 小时没成功了") for text in found)


def test_latepost_crawl_goes_stale_after_thirty_hours(tmp_path):
    """每天两次。30 小时没成功就是连续两次都没跑成；29 小时还在两次之间，不报。"""
    assert health.TASKS["crawl-latepost"] == ("晚点LatePost抓取", timedelta(hours=30))
    assert health.TASKS["crawl-fangwei-mp"][1] == timedelta(hours=30)
    assert health.TASKS["crawl-gudujinhuati"][1] == timedelta(hours=50)
    assert health.TASKS["crawl-filings"] == ("公司财报抓取", timedelta(hours=50))
    _write(tmp_path, "crawl-latepost", ok=True, at="2026-10-19T07:00:00Z")
    assert health.notices(tmp_path, "Asia/Shanghai", now=NOW) == []
    _write(tmp_path, "crawl-latepost", ok=True, at="2026-10-19T05:00:00Z")
    found = health.notices(tmp_path, "Asia/Shanghai", now=NOW)
    assert any(text.startswith("晚点LatePost抓取已经 31 小时没成功了") for text in found)


def test_stale_banner_ignores_old_aihot_imports():
    """AIHOT 导入已删。库里以前记的 origin=aihot 不再当定时导入。"""
    every_three_days = [NOW - timedelta(days=20 + 3 * index) for index in range(15)]
    sources = [SimpleNamespace(id="a", name="甲公众号")]
    fresh = NOW - timedelta(hours=5)
    found = stale_sources(
        sources, {"a": every_three_days}, {"a": {"at": fresh, "origin": "aihot"}}, "Asia/Shanghai", now=NOW
    )
    assert found == []


def test_ingest_cli_records_crawl_origin(monkeypatch, tmp_path):
    from researchlib.ingest import cli

    seen = {}
    monkeypatch.setattr(cli.Settings, "from_env", classmethod(lambda klass: SimpleNamespace(
        sources_path=tmp_path / "sources.yaml", data_dir=tmp_path)))
    monkeypatch.setattr(cli, "load_sources", lambda path: [])
    monkeypatch.setattr(cli, "require_source", lambda sources, source_id, kind: SimpleNamespace(id=source_id))
    monkeypatch.setattr(cli, "prepare", lambda settings: SimpleNamespace(close=lambda: None, rollback=lambda: None))
    monkeypatch.setattr(cli, "parse_archive", lambda *args, **kwargs: ([], [], 0, 0))

    def fake_store(conn, **kwargs):
        seen["origin"] = kwargs["origin"]
        return SimpleNamespace(errors=[], render=lambda: "")

    monkeypatch.setattr(cli, "store_documents", fake_store)
    argv = ["--source", "fangwei-mp", "--input", str(tmp_path)]
    assert cli.run_markdown_ingest("wechat_mp", "测试", argv + ["--origin", "crawl"], id_mode="path") == 0
    assert seen["origin"] == "crawl"
    assert cli.run_markdown_ingest("wechat_mp", "测试", argv, id_mode="path") == 0
    assert seen["origin"] == "archive"


def test_deploy_failures_are_reported_but_quiet_weeks_are_not(tmp_path):
    """自动上线只在有新提交时才跑一次，很久没上线不算问题；失败了要提示。"""
    _write(tmp_path, "deploy", ok=True, at="2026-09-01T00:00:00Z", message="上线 abc1234：改标题")
    assert health.notices(tmp_path, "Asia/Shanghai", now=NOW) == []
    _write(tmp_path, "deploy", ok=False, at="2026-10-20T02:00:00Z", message="main 上的 abc1234 CI 没通过，没有上线")
    assert health.notices(tmp_path, "Asia/Shanghai", now=NOW) == [
        "自动上线失败（10-20 10:00）：main 上的 abc1234 CI 没通过，没有上线"
    ]


def test_status_command_prints_notices(tmp_path, monkeypatch, capsys):
    """首页不挂红条以后，值班助手用 research-status 看；有问题时退出码 1，脚本也能判断。"""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    assert health.main([]) == 0
    assert capsys.readouterr().out.strip() == "没有要处理的"
    _write(tmp_path, "backup", ok=False, at="2026-10-20T03:17:00Z", message="导出数据库失败（退出码 1）")
    assert health.main([]) == 1
    assert capsys.readouterr().out.startswith("备份失败（10-20 11:17）：导出数据库失败")


def test_llm_status_follows_the_file_written_by_another_process(tmp_path):
    """命令行进程把状态写成失败、网页进程缓存里还是正常：网页这边下一次成功要把文件改回正常。"""
    health.reset_llm_cache()
    health.record_llm(tmp_path, ok=True, provider="DeepSeek")  # 网页进程：缓存里是正常
    health.write_status(tmp_path, "llm", False, "DeepSeek 接口返回 503", failures=5, since="2026-11-14T00:00:00Z")
    health.record_llm(tmp_path, ok=True, provider="DeepSeek")
    assert health.read_status(tmp_path, "llm")["ok"] is True
    # 反过来：别的进程已经恢复正常，这边的失败从 1 数起，不接着旧的次数。
    health.write_status(tmp_path, "llm", False, "busy", failures=4, since="2026-11-14T00:00:00Z")
    health.record_llm(tmp_path, ok=True, provider="DeepSeek")
    health.record_llm(tmp_path, ok=False, error="busy", provider="DeepSeek")
    assert health.read_status(tmp_path, "llm")["failures"] == 1


def test_a_status_file_that_cannot_be_read_is_reported(tmp_path):
    health.status_path(tmp_path, "backup").parent.mkdir(parents=True, exist_ok=True)
    health.status_path(tmp_path, "backup").write_text('{"task":"backup","ok":false,"message":"坏\x1b', encoding="utf-8")
    found = health.notices(tmp_path, "Asia/Shanghai")
    assert any("状态文件读不出来" in item for item in found)
