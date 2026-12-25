"""模型余额：和前几晚的读数比出还够几天，快用完了提前报；夜里那一步据此先不识积压的图。"""

import json
import os
import subprocess
import urllib.error
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from researchlib import health, llm_balance

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 12, 25, 16, 37, tzinfo=UTC)
ZONE = "Asia/Shanghai"


def _answer(total, currency="USD", usable=True):
    """官方余额接口的样子：钱是字符串，没用的那种币是 0。"""
    other = "CNY" if currency == "USD" else "USD"
    return {"is_available": usable, "balance_infos": [
        {"currency": other, "total_balance": "0.00", "granted_balance": "0.00", "topped_up_balance": "0.00"},
        {"currency": currency, "total_balance": str(total), "granted_balance": "0.00", "topped_up_balance": str(total)},
    ]}


@pytest.fixture
def nights(tmp_path, monkeypatch):
    """一晚一晚地问。交回 (退出码, 状态文件)。"""
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
    settings = SimpleNamespace(data_dir=tmp_path, llm_provider="deepseek")

    def ask(day, total, **more):
        monkeypatch.setattr(llm_balance, "fetch", lambda base, key: llm_balance.parse(_answer(total, **more)))
        code = llm_balance.check(settings, now=NOW + timedelta(days=day))
        return code, health.read_status(tmp_path, llm_balance.TASK)

    ask.settings = settings
    return ask


def test_the_first_night_only_knows_how_much_is_left(nights):
    code, status = nights(0, 31.5)
    assert code == 0 and status["ok"] and "days_left" not in status
    assert status["message"] == "还有 31.50 美元"


def test_it_warns_days_before_the_money_runs_out(nights):
    assert [nights(day, total)[0] for day, total in enumerate((20.0, 17.5, 15.0))] == [0, 0, 0]
    code, status = nights(3, 12.4)
    # 平常一天 2.5 美元，12.4 还够 4 天。
    assert code == llm_balance.EXIT_LOW and status["ok"] is False and status["days_left"] == 4
    assert "还有 12.40 美元，照平常的用法够用 4 天" in status["message"] and llm_balance.TOP_UP in status["message"]


def test_a_small_rest_is_low_however_slowly_it_goes(nights):
    for day, total in enumerate((4.7, 4.6)):
        nights(day, total)
    code, status = nights(2, 4.5)
    assert code == llm_balance.EXIT_LOW and status["days_left"] == 45
    # 按人民币记的账户另有一条线：40 元不算少，30 元算。
    assert nights(3, 40, currency="CNY")[0] == 0 and nights(4, 30, currency="CNY")[0] == llm_balance.EXIT_LOW


def test_one_heavy_day_is_not_taken_for_the_usual_pace(nights):
    """中午充的值，几条线程当天花掉一百多元：只看得出半天，先不说够几天；往后几晚也不拿那半天去平均。"""
    nights(-0.56, 500, currency="CNY")
    code, status = nights(0, 350, currency="CNY")
    assert code == 0 and status["message"] == "还有 350.00 元" and "days_left" not in status
    assert [nights(day, 350 - 20 * day, currency="CNY")[1]["days_left"] for day in (1, 2, 3)] == [16, 15, 14]


def test_spending_that_much_every_day_is_still_told(nights):
    for day, total in enumerate((500, 400)):
        assert nights(day, total, currency="CNY")[0] == 0
    code, status = nights(2, 300, currency="CNY")
    assert code == llm_balance.EXIT_LOW and status["days_left"] == 3


def test_two_readings_in_the_same_second_do_not_stop_it(nights):
    # 状态文件里的时间只记到秒，手动连着跑两次会撞上。
    for day, total in ((0, 100), (2, 80), (2 + 0.4 / 86400, 80), (2 + 0.8 / 86400, 80)):
        code, status = nights(day, total)
    assert code == 0 and status["days_left"] == 8


def test_a_top_up_ends_the_warning_and_is_not_counted_as_spending(nights):
    for day, total in enumerate((9.0, 6.5, 4.0)):
        nights(day, total)
    code, status = nights(3, 52.0)
    assert code == 0 and status["ok"] and status["days_left"] == 20
    code, status = nights(4, 49.5)
    assert status["days_left"] == 19 and [total for _at, total in status["seen"]] == [9.0, 6.5, 4.0, 52.0, 49.5]


def test_an_empty_account_says_what_has_stopped(nights):
    code, status = nights(0, -0.03, usable=False)
    assert code == llm_balance.EXIT_LOW and status["days_left"] == 0
    assert status["message"].startswith("用完了，AI 整理、译制、摘要、识图都停着")


def test_old_readings_and_another_currency_are_dropped(nights):
    nights(0, 30.0)
    _code, status = nights(9, 20.0)
    assert len(status["seen"]) == 1 and "days_left" not in status
    _code, status = nights(10, 100.0, currency="CNY")
    assert status["currency"] == "CNY" and len(status["seen"]) == 1
    # 白天又手动跑了一次：隔得太短，比不出一天花多少。
    assert "days_left" not in nights(10.2, 99.0, currency="CNY")[1]


def test_a_night_without_an_answer_keeps_what_was_known(nights, monkeypatch, tmp_path):
    before = nights(0, 4.0)[1]

    def broken(base, key):
        raise urllib.error.URLError("timed out")

    monkeypatch.setattr(llm_balance, "fetch", broken)
    assert llm_balance.check(nights.settings, now=NOW + timedelta(days=1)) == 0
    monkeypatch.setattr(llm_balance, "fetch", lambda base, key: llm_balance.parse({"error": "maintenance"}))
    assert llm_balance.check(nights.settings, now=NOW + timedelta(days=2)) == 0
    assert health.read_status(tmp_path, llm_balance.TASK) == before
    # 没配密钥也不算出错。
    monkeypatch.delenv("DEEPSEEK_API_KEY")
    assert llm_balance.check(nights.settings) == 0


def test_going_back_to_grok_clears_the_warning(nights, tmp_path):
    nights(0, 1.0)
    nights.settings.llm_provider = "grok"
    assert llm_balance.check(nights.settings) == 0
    assert health.read_status(tmp_path, llm_balance.TASK)["ok"] is True


def test_the_request_goes_to_the_account_page_with_the_key(monkeypatch):
    asked = []

    class Reply:
        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

        def read(self):
            return json.dumps(_answer("12.34")).encode()

    def urlopen(request, timeout):
        asked.append((request.full_url, request.get_header("Authorization"), request.get_method()))
        return Reply()

    monkeypatch.setattr(llm_balance.urllib.request, "urlopen", urlopen)
    for base in ("https://api.deepseek.com", "https://api.deepseek.com/v1/"):
        assert llm_balance.fetch(base, "sk-test") == (12.34, "USD", True)
    assert asked == [("https://api.deepseek.com/user/balance", "Bearer sk-test", "GET")] * 2


def test_the_status_page_gives_the_days_and_not_the_money(nights, tmp_path):
    for day, total in enumerate((12.0, 9.0, 6.0)):
        nights(day, total)
    found = health.summary(tmp_path, ZONE)
    entry = next(item for item in found["tasks"] if item["task"] == llm_balance.TASK)
    assert entry["state"] == "failed" and entry["days_left"] == 2 and found["problems"] == 1
    assert "6.00" not in json.dumps(found, ensure_ascii=False)
    told = health.notices(tmp_path, ZONE)
    assert len(told) == 1 and told[0].startswith("DeepSeek 余额（") and "够用 2 天" in told[0]


@pytest.mark.parametrize("balance, read", [(4, False), (0, True), (127, True)])
def test_the_nightly_run_leaves_the_backlog_of_pictures_when_money_is_short(tmp_path, balance, read):
    """拿假的 docker 把夜间脚本从头跑到尾。127 是容器里还没有这个命令（代码先更新、容器还没换）。"""
    calls = tmp_path / "calls"
    docker = tmp_path / "bin" / "docker"
    docker.parent.mkdir()
    docker.write_text(
        '#!/bin/sh\necho "$*" >> "$CALLS"\n'
        'case "$*" in *"ps --status running"*) echo app ;; *research-llm-balance*) exit "$BALANCE" ;; esac\n'
        'case "$*" in *"sh -c test -n"*) exit 1 ;; esac\nexit 0\n'
    )
    docker.chmod(0o755)
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "status.sh").write_text((ROOT / "scripts" / "status.sh").read_text(encoding="utf-8"))
    env = {
        **os.environ, "PATH": f"{docker.parent}:{os.environ['PATH']}", "REPO": str(tmp_path), "CALLS": str(calls),
        "BALANCE": str(balance), "NIGHTLY_OCR": "1", "TMPDIR": str(tmp_path),
    }
    done = subprocess.run(["bash", str(ROOT / "scripts" / "nightly.sh")], env=env, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    ran = calls.read_text()
    assert ("research-ocr" in ran) is read
    # 提问、新文章用得上的几步照跑。
    assert ran.index("research-llm-balance") < ran.index("research-views") < ran.index("research-digest")
    told = health.read_status(tmp_path / "data", "nightly")
    assert told["ok"] and ("余额快用完了，今晚没识" in told["message"]) is not read
    assert ("图片文字、" in told["message"]) is read
