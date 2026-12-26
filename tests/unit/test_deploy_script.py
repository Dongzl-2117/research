"""scripts/deploy.sh：main 上有 CI 通过的新提交才拉代码重建，结果写进 data/status/deploy.json。

拿本地的裸仓库当 GitHub 上的 origin，PATH 里放假的 docker 和 curl，记下它们被调用了什么。
假的 docker 建镜像时把传进来的 GIT_SHA 记成「在跑的提交」，假的 /health 报出它。
"""

import json
import os
import shlex
import shutil
import subprocess
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

pytestmark = pytest.mark.skipif(
    shutil.which("bash") is None or shutil.which("git") is None or shutil.which("python3") is None,
    reason="要 bash、git 和 python3",
)

# compose top app 的标准输出由 DOCKER_TOP 决定，用来假装容器里正在跑的进程。STARTS：建镜像的时候开始跑的。
# STUCK=1：compose 没换容器，旧的接着跑；假的 docker 建镜像时把传进来的 GIT_SHA 记成「在跑的提交」。
FAKE_DOCKER = """#!/bin/bash
case "$*" in
  *" top app")
    echo "docker compose top app" >> "$CALLS"
    printf '%s\n' "${DOCKER_TOP:-}"
    if grep -q "yml build" "$CALLS"; then printf '%s\n' "${STARTS:-}"; fi
    exit 0
    ;;
esac
echo "docker $*" >> "$CALLS"
if [ "${DOCKER_FAILS:-0}" = "1" ]; then
  echo "镜像没建成" >&2
  exit 1
fi
case "$*" in
  *"up -d --build"*)
    if [ "${STUCK:-0}" != "1" ]; then
      echo "${GIT_SHA:-unknown}" > "$RUNNING"
    fi
    ;;
esac
"""
# GitHub 接口返回测试写好的 CI 结果；没写就当接口出错。
# 应用的健康检查报出在跑的提交；在跑的提交列在 BROKEN 里（空格隔开）就当应用没起来。
# WRITING 里一行一个数，问一次用掉一行：正在写的 AI 整理有几篇。用完了、没有这个文件的不报这一项。
FAKE_CURL = """#!/bin/bash
case "$*" in
  *api.github.com*)
    echo "curl ci" >> "$CALLS"
    [ -f "$CI_JSON" ] || exit 22
    cat "$CI_JSON"
    ;;
  *)
    echo "curl app" >> "$CALLS"
    running="$(cat "$RUNNING" 2> /dev/null || echo unknown)"
    case " ${BROKEN:-} " in
      *" $running "*) exit 7 ;;
    esac
    writing="$(head -n 1 "$WRITING" 2> /dev/null)"
    if [ -n "$writing" ]; then
      tail -n +2 "$WRITING" > "$WRITING.rest"
      mv "$WRITING.rest" "$WRITING"
      writing=',"writing":'"$writing"
    fi
    printf '{"status":"ok","commit":"%s"%s}' "$running" "$writing"
    ;;
esac
"""
# 等的时候不真等。
FAKE_SLEEP = """#!/bin/bash
echo "sleep $*" >> "$CALLS"
"""
FAKE_INSTALL = """#!/bin/bash
echo "install DEPLOY_SELF=${DEPLOY_SELF:-}" >> "$CALLS"
"""
FAKE_BACKUP = """#!/bin/bash
echo "backup BACKUP_DIR=${BACKUP_DIR:-}" >> "$CALLS"
if [ "${BACKUP_FAILS:-0}" = "1" ]; then
  echo "pg_dump 出错" >&2
  exit 1
fi
"""


def _git(cwd: Path, *args: str, env: dict[str, str] | None = None) -> str:
    result = subprocess.run(
        ["git", "-c", "user.name=测试", "-c", "user.email=test@example.com", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, **env} if env else None,
    )
    return result.stdout.strip()


def _write(path: Path, text: str, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    path.chmod(mode)


class World:
    """origin（裸仓库）、开发机上的工作区、Mac mini 上的仓库，和假的 docker、curl。"""

    def __init__(self, tmp: Path):
        self.tmp = tmp
        self.origin = tmp / "origin.git"
        self.work = tmp / "work"
        self.mini = tmp / "mini"
        self.calls = tmp / "calls.log"
        self.ci = tmp / "ci.json"
        self.serving = tmp / "running.txt"
        self.writing = tmp / "writing.txt"
        bin_dir = tmp / "bin"
        _write(bin_dir / "docker", FAKE_DOCKER, 0o755)
        _write(bin_dir / "curl", FAKE_CURL, 0o755)
        _write(bin_dir / "sleep", FAKE_SLEEP, 0o755)
        self.path = f"{bin_dir}{os.pathsep}{os.environ['PATH']}"
        subprocess.run(["git", "init", "--quiet", "--bare", "-b", "main", str(self.origin)], check=True)
        _git(tmp, "clone", "--quiet", str(self.origin), str(self.work))
        _git(self.work, "checkout", "--quiet", "-B", "main")
        for name in ("deploy.sh", "status.sh", "migration_adds.py"):
            _write(self.work / "scripts" / name, (ROOT / "scripts" / name).read_text(encoding="utf-8"), 0o755)
        _write(self.work / "scripts" / "install-launchd.sh", FAKE_INSTALL, 0o755)
        _write(self.work / "scripts" / "backup.sh", FAKE_BACKUP, 0o755)
        _write(self.work / "docker-compose.yml", "services: {}\n")
        _write(self.work / "deploy" / "launchd" / "com.example.plist", "<plist/>\n")
        self.commit("第一版")
        _git(tmp, "clone", "--quiet", "-b", "main", str(self.origin), str(self.mini))

    def commit(self, subject: str, path: str = "notes.txt", hours_ago: float = 0, text: str = "") -> str:
        target = self.work / path
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a", encoding="utf-8") as handle:
            handle.write((text or subject) + "\n")
        _git(self.work, "add", "-A")
        when = f"{int(time.time() - hours_ago * 3600)} +0000"
        _git(self.work, "commit", "--quiet", "-m", subject, env={"GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when})
        _git(self.work, "push", "--quiet", "origin", "main")
        return _git(self.work, "rev-parse", "HEAD")

    def ci_says(self, status: str, conclusion: str | None = None) -> None:
        runs = [{"id": 1, "name": "Tests", "status": status, "conclusion": conclusion}]
        self.ci.write_text(json.dumps({"total_count": 1, "check_runs": runs}), encoding="utf-8")

    def save_settings(self, backup_dir: Path) -> None:
        """install-launchd.sh 记下的设置（data/launchd.env）。"""
        _write(self.mini / "data" / "launchd.env", f"SAVED_BACKUP_DIR={shlex.quote(str(backup_dir))}\n")

    def wait(self, minutes: float) -> None:
        """当作上一次试上线是这么多分钟以前的事。"""
        last = self.mini / "data" / "status" / ".deploy-last"
        then = time.time() - minutes * 60
        os.utime(last, (then, then))

    def deploy(self, **env: str) -> subprocess.CompletedProcess:
        self.calls.write_text("", encoding="utf-8")
        full = {
            **{key: value for key, value in os.environ.items() if key not in ("BACKUP_DIR", "GIT_SHA")},
            "PATH": self.path,
            "REPO": str(self.mini),
            "CALLS": str(self.calls),
            "CI_JSON": str(self.ci),
            "RUNNING": str(self.serving),
            "WRITING": str(self.writing),
            "DEPLOY_REPO": "example/research",
            "APP_URL": "http://app.test/health",
            **env,
        }
        return subprocess.run(
            ["bash", str(self.mini / "scripts" / "deploy.sh")], env=full, capture_output=True, text=True
        )

    def called(self) -> list[str]:
        return self.calls.read_text(encoding="utf-8").splitlines()

    def status(self) -> dict | None:
        path = self.mini / "data" / "status" / "deploy.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None

    def head(self) -> str:
        return _git(self.mini, "rev-parse", "HEAD")

    def running(self) -> str:
        return self.serving.read_text(encoding="utf-8").strip() if self.serving.exists() else "unknown"


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


def test_green_commit_goes_live_once(world: World):
    world.ci_says("completed", "success")
    sha = world.commit("把标题补全")
    result = world.deploy()
    assert result.returncode == 0, result.stderr
    assert world.head() == sha
    assert any(call.startswith("docker compose") and call.endswith("up -d --build") for call in world.called())
    # 镜像带着这次的提交号，/health 报出它才算上线；上线后清掉这个项目换下来的旧镜像。
    assert world.running() == sha
    assert world.called()[-1] == "docker image prune -f --filter label=com.zldong.research"
    status = world.status()
    assert status["ok"] is True and status["message"] == f"上线 {sha[:7]}：把标题补全"
    # 没有新提交：不查 CI，不重建。
    assert world.deploy().returncode == 0
    assert world.called() == []


def test_waits_for_ci_and_does_not_ship_a_red_commit(world: World):
    world.ci_says("completed", "success")
    world.deploy()
    shipped = world.head()
    world.commit("改坏了")
    world.ci_says("in_progress")
    assert world.deploy().returncode == 0
    # 查 CI 之前先 docker compose top app，看容器里有没有 research-translate / research-ocr。
    assert world.called() == ["docker compose top app", "curl ci"] and world.head() == shipped
    # 被后来的推送取消的那次不算没过。
    world.ci_says("completed", "cancelled")
    assert world.deploy().returncode == 0
    assert world.head() == shipped and world.status()["ok"] is True
    world.ci_says("completed", "failure")
    assert world.deploy().returncode == 0
    assert world.head() == shipped
    status = world.status()
    assert status["ok"] is False and "CI 没通过，没有上线" in status["message"]
    # CI 重跑通过了：这一轮上线，提示消失。
    world.ci_says("completed", "success")
    assert world.deploy().returncode == 0
    assert world.head() != shipped and world.status()["ok"] is True


def test_failed_build_is_retried_three_times_then_left_alone(world: World):
    world.ci_says("completed", "success")
    first = world.head()
    world.commit("新功能")
    for _ in range(3):
        result = world.deploy(DOCKER_FAILS="1")
        assert result.returncode != 0
        status = world.status()
        assert status["ok"] is False and status["message"].startswith("重建并重启失败")
        assert "镜像没建成" in status["message"]
        # 仓库退回去，和还在跑的旧容器对得上。
        assert world.head() == first and "线上照常" in status["message"]
        # 每 2 分钟一轮，多半是断网的事隔 10 分钟再试，别几分钟里就把 3 次用完。
        world.wait(8)
        assert world.deploy().returncode == 0
        assert world.called() == [] and world.status()["ok"] is False
        world.wait(11)
    assert world.deploy(DOCKER_FAILS="1").returncode == 0
    assert world.called() == []
    # 手动 FORCE=1 照样重试。
    assert world.deploy(FORCE="1").returncode == 0
    assert world.status()["ok"] is True


def test_launchd_templates_changed_means_reinstall_without_stopping_itself(world: World):
    world.ci_says("completed", "success")
    world.deploy()
    world.commit("加一个定时任务", path="deploy/launchd/com.example.plist")
    assert world.deploy().returncode == 0
    assert "install DEPLOY_SELF=1" in world.called()
    world.commit("只改文档")
    assert world.deploy().returncode == 0
    assert not any(call.startswith("install") for call in world.called())


def test_unreachable_github_is_quiet_unless_it_never_worked(world: World):
    world.commit("第二版")
    # 装好以后从没查到过 CI：直接提示。
    assert world.deploy().returncode == 0
    status = world.status()
    assert status["ok"] is False and "查不到" in status["message"]
    world.ci_says("completed", "success")
    assert world.deploy().returncode == 0 and world.status()["ok"] is True
    # 刚成功过：偶尔一次查不到不提示。
    world.commit("第三版")
    world.ci.unlink()
    assert world.deploy().returncode == 0
    assert world.status()["ok"] is True
    assert world.head() != _git(world.work, "rev-parse", "HEAD")


def test_waits_for_translate_or_ocr_in_the_app_container(world: World):
    world.ci_says("completed", "success")
    shipped = world.head()
    sha = world.commit("第二版")
    waiting = world.mini / "data" / "status" / ".deploy-waiting"
    # 全库重认和 --loop 都不会很快跑完：CI 过了的提交在等，写下来请它做完手上这一份就停。
    # 以前识图不让路，2 万张的重认会把之后的合并挡上好几天。
    for top, asked in (
        ("research-ocr --redo --limit 2000 --max-minutes 0", "research-ocr 还在跑，已请它认完手上这张图就停"),
        ("research-translate --loop --limit 5", "research-translate 还在跑，已请它译完手上这篇就停"),
    ):
        result = world.deploy(DOCKER_TOP=f"root 12 1 0 Oct29 ? 00:00:03 {top}")
        assert result.returncode == 0, result.stderr
        assert world.called() == ["docker compose top app", "curl ci"]
        assert world.head() == shipped and world.status() is None
        assert asked in result.stdout
        assert waiting.read_text(encoding="utf-8").strip() == sha
    # 容器里只有 web（它停了）：探测过了照常上线，上线后不再请以后开的译制停。
    result = world.deploy(DOCKER_TOP="root 7 1 0 Oct29 ? 00:01:00 python -m uvicorn researchlib.web:app")
    assert result.returncode == 0, result.stderr
    assert world.head() == sha and world.status()["ok"] is True
    assert world.called()[0] == "docker compose top app"
    assert not waiting.exists()


def test_translate_is_not_asked_to_stop_for_a_commit_that_will_not_ship(world: World):
    world.ci_says("in_progress")
    world.commit("第二版")
    waiting = world.mini / "data" / "status" / ".deploy-waiting"
    top = "root 12 1 0 Oct29 ? 00:00:03 research-translate --loop"
    for state in (("in_progress", None), ("completed", "failure")):
        world.ci_says(*state)
        result = world.deploy(DOCKER_TOP=top)
        assert result.returncode == 0, result.stderr
        assert not waiting.exists() and "跑完再上线" in result.stdout
    # CI 过了才请它停。
    world.ci_says("completed", "success")
    assert world.deploy(DOCKER_TOP=top).returncode == 0
    assert waiting.exists()


def test_a_failed_release_stops_asking_translate_to_make_way(world: World):
    world.ci_says("completed", "success")
    first = world.head()
    sha = world.commit("起不来的一版")
    waiting = world.mini / "data" / "status" / ".deploy-waiting"
    assert world.deploy(DOCKER_TOP="root 12 1 0 Oct29 ? 00:00:03 research-translate --loop").returncode == 0
    assert waiting.exists()
    result = world.deploy(BROKEN=sha, DEPLOY_WAIT="0")
    assert result.returncode != 0
    assert world.head() == first and not waiting.exists()


def test_an_answer_being_written_is_finished_before_the_container_is_replaced(world: World):
    world.ci_says("completed", "success")
    sha = world.commit("第二版")
    world.writing.write_text("2\n1\n0\n", encoding="utf-8")
    result = world.deploy()
    assert result.returncode == 0, result.stderr
    # 镜像先建，等的这几分钟旧容器照常答话；写完了才换。
    steps = [call.split()[-1] if call.startswith("docker compose -") else call for call in world.called()]
    assert steps == [
        "docker compose top app", "curl ci", "build", "curl app", "sleep 5", "curl app", "sleep 5", "curl app",
        "docker compose top app", "--build", "curl app", "docker image prune -f --filter label=com.zldong.research",
    ]
    assert "有 2 篇 AI 整理正在写，写完再换容器" in result.stdout
    assert world.running() == sha and world.status()["ok"] is True


def test_a_release_does_not_wait_for_answers_for_ever(world: World):
    world.ci_says("completed", "success")
    sha = world.commit("第二版")
    world.writing.write_text("1\n" * 50, encoding="utf-8")
    assert world.deploy(ANSWER_WAIT="15").returncode == 0
    assert world.called().count("sleep 5") == 3 and world.running() == sha
    # FORCE=1 不等。
    sha = world.commit("第三版")
    assert world.deploy(FORCE="1").returncode == 0
    assert "sleep 5" not in world.called() and world.running() == sha


def test_a_job_that_starts_while_the_image_is_built_is_not_interrupted(world: World):
    world.ci_says("completed", "success")
    shipped = world.head()
    sha = world.commit("第二版")
    # 22:08 开始建镜像，22:10 抓财报的任务到点开始跑：以前建完就换容器，把它打断，那一晚就没抓。
    for _ in range(4):  # 一晚上碰上几次都不算试过，重试的次数留给真失败的
        result = world.deploy(STARTS="root 31 1 0 Dec24 ? 00:00:03 research-ocr --redo")
        assert result.returncode == 0, result.stderr
        assert "建镜像的时候 research-ocr 开始跑了，跑完再上线" in result.stdout
        assert not any("up -d" in call for call in world.called())
        assert world.head() == shipped and world.status() is None
    result = world.deploy()
    assert result.returncode == 0, result.stderr
    assert world.head() == sha == world.running() and world.status()["ok"] is True
    # FORCE=1 不等。
    sha = world.commit("第三版")
    assert world.deploy(STARTS="root 31 1 0 Dec24 ? 00:00:03 research-ocr --redo", FORCE="1").returncode == 0
    assert world.running() == sha


def test_waiting_three_hours_behind_a_long_job_is_reported(world: World):
    world.ci_says("completed", "success")
    shipped = world.head()
    sha = world.commit("四小时前合并的", hours_ago=4)
    top = "root 12 1 0 Oct29 ? 03:00:00 research-translate --source stratechery"
    result = world.deploy(DOCKER_TOP=top)
    assert result.returncode == 0, result.stderr
    assert world.head() == shipped
    status = world.status()
    assert status["ok"] is False
    assert "research-translate 还在跑，最早一个没上线的合并等了 3 小时" in status["message"]
    assert f"main 现在是 {sha[:7]}" in status["message"]
    # 跑完了：照常上线，提示消失。
    assert world.deploy().returncode == 0
    assert world.head() == sha and world.status()["ok"] is True


def test_fresh_merges_do_not_hide_a_long_wait(world: World):
    """10-31：四个多小时没上线，期间一直有新合并，按最新的提交算总不到 3 小时，没报。"""
    world.ci_says("completed", "success")
    shipped = world.head()
    world.commit("四小时前合并的", hours_ago=4)
    sha = world.commit("刚合并的")
    top = "root 12 1 0 Oct29 ? 04:00:00 research-translate --source stratechery"
    assert world.deploy(DOCKER_TOP=top).returncode == 0
    assert world.head() == shipped
    status = world.status()
    assert status["ok"] is False and f"main 现在是 {sha[:7]}" in status["message"]
    # 刚合并、前面没有积压：照常安静地等（请译制停下，不记失败）。
    world.deploy()
    world.commit("又一个")
    result = world.deploy(DOCKER_TOP=top)
    assert result.returncode == 0 and "research-translate 还在跑" in result.stdout
    assert world.status()["ok"] is True


def test_stuck_previous_run_is_reported_after_two_hours(world: World):
    world.ci_says("completed", "success")
    world.commit("第二版")
    pid = world.mini / "data" / "status" / ".deploy.lock" / "pid"
    _write(pid, f"{os.getpid()}\n")
    # 上一轮刚开始跑：这轮安静跳过。
    result = world.deploy()
    assert result.returncode == 0 and "上一轮还在跑" in result.stdout
    assert world.called() == [] and world.status() is None
    # 跑了三个小时还没完：记成失败，锁留给它。
    long_ago = time.time() - 3 * 3600
    os.utime(pid, (long_ago, long_ago))
    assert world.deploy().returncode == 0
    status = world.status()
    assert status["ok"] is False and "跑了两个多小时还没完" in status["message"]
    assert pid.is_file() and world.called() == []


def test_waits_for_jobs_running_in_the_containers(world: World):
    world.ci_says("completed", "success")
    sha = world.commit("第二版")
    nightly = world.tmp / "elsewhere" / "scripts" / "nightly.sh"
    _write(nightly, "while :; do sleep 1; done\n", 0o755)
    running = subprocess.Popen(["bash", str(nightly)])
    try:
        assert world.deploy().returncode == 0
        assert world.called() == [] and world.status() is None
    finally:
        running.kill()
        running.wait()
    assert world.deploy().returncode == 0
    assert world.head() == sha and world.status()["ok"] is True


def test_local_edits_on_the_mini_are_not_shipped(world: World):
    world.ci_says("completed", "success")
    world.commit("第二版")
    with (world.mini / "docker-compose.yml").open("a", encoding="utf-8") as handle:
        handle.write("# 本机改的\n")
    assert world.deploy().returncode == 0
    status = world.status()
    assert status["ok"] is False and "docker-compose.yml" in status["message"]
    assert world.called() == []
    _git(world.mini, "checkout", "--", "docker-compose.yml")
    assert world.deploy().returncode == 0 and world.status()["ok"] is True


def test_unpushed_commits_on_the_mini_are_not_shipped(world: World):
    world.ci_says("completed", "success")
    # 本机 main 比 origin 多一个提交：merge --ff-only 不报错，不拦的话这个提交会被打进镜像。
    _write(world.mini / "notes.txt", "本机改的\n")
    _git(world.mini, "commit", "--quiet", "-am", "本机提交")
    assert world.deploy().returncode == 0
    status = world.status()
    assert status["ok"] is False and "1 个没推送的提交" in status["message"]
    assert world.called() == []
    # 存到分支，main 回到 origin/main：之后的提交照常上线。
    _git(world.mini, "branch", "mini-local")
    _git(world.mini, "reset", "--quiet", "--keep", "origin/main")
    sha = world.commit("第二版")
    assert world.deploy().returncode == 0
    assert world.head() == sha and world.status()["ok"] is True


def test_long_outage_is_reported_and_cleared_once_main_is_back(world: World):
    world.ci_says("completed", "success")
    world.deploy()
    away = world.tmp / "away.git"
    world.origin.rename(away)
    # 刚成功过：断一轮不提示。
    assert world.deploy().returncode == 0 and world.status()["ok"] is True
    seen = world.mini / "data" / "status" / ".deploy-seen"
    long_ago = seen.stat().st_mtime - 7 * 3600
    os.utime(seen, (long_ago, long_ago))
    assert world.deploy().returncode == 0
    status = world.status()
    assert status["ok"] is False and "取不到 origin/main" in status["message"]
    # GitHub 恢复不代表源站也恢复。无新提交时保持现场，不能凭上一次发布记录清掉告警。
    away.rename(world.origin)
    assert world.deploy(BROKEN=world.head()).returncode == 0
    assert world.status()["ok"] is False and "源站" in world.status()["message"]
    assert world.called() == ["curl app"]
    assert world.deploy().returncode == 0
    assert world.status()["ok"] is True and world.called() == ["curl app"]


def test_checkout_on_another_branch_is_not_touched(world: World):
    world.ci_says("completed", "success")
    _git(world.mini, "checkout", "--quiet", "-b", "试验")
    world.commit("第二版")
    assert world.deploy().returncode == 0
    status = world.status()
    assert status["ok"] is False and "不在 main" in status["message"]
    assert not any(call.startswith("docker") for call in world.called())


def test_broken_release_goes_back_to_the_previous_commit(world: World):
    world.ci_says("completed", "success")
    world.deploy()
    good = world.head()
    bad = world.commit("启动就崩")
    result = world.deploy(BROKEN=bad, DEPLOY_WAIT="0")
    assert result.returncode != 0
    # 仓库退回上线前的提交，按它重建，线上回到原来的版本。
    assert world.head() == good and world.running() == good
    status = world.status()
    assert status["ok"] is False
    assert f"/health 都没报出 {bad[:7]}" in status["message"]
    assert f"已退回 {good[:7]}，线上照常" in status["message"]
    # 退回去会换掉起不来的那个容器，它的日志先存下来。
    calls = world.called()
    logs_at = next(index for index, call in enumerate(calls) if call.endswith("logs --no-color --tail 300 app"))
    assert "docker compose --project-directory" in calls[logs_at]
    replaced = [index for index, call in enumerate(calls) if call.endswith("up -d --build")]
    assert len(replaced) == 2 and replaced[0] < logs_at < replaced[1]
    assert (world.mini / "data" / "status" / "deploy-failed.log").exists()
    assert not any("image prune" in call for call in calls)
    # 起不来的不自动重试：下一轮什么都不做，提示留着。
    assert world.deploy(BROKEN=bad, DEPLOY_WAIT="0").returncode == 0
    assert world.called() == [] and world.status()["ok"] is False
    # 修好的下一个提交照常上线。
    fixed = world.commit("修好了")
    assert world.deploy(BROKEN=bad).returncode == 0
    assert world.head() == fixed and world.running() == fixed and world.status()["ok"] is True


def test_old_container_still_answering_is_not_taken_for_the_new_one(world: World):
    world.ci_says("completed", "success")
    world.deploy()
    good = world.head()
    new = world.commit("第二版")
    # compose 没换容器：/health 通，报的却是旧提交。
    result = world.deploy(STUCK="1", DEPLOY_WAIT="0")
    assert result.returncode != 0
    assert world.head() == good
    status = world.status()
    assert status["ok"] is False and f"没报出 {new[:7]}" in status["message"]


def test_says_so_when_even_the_old_version_does_not_come_back(world: World):
    world.ci_says("completed", "success")
    world.deploy()
    good = world.head()
    bad = world.commit("改坏了")
    result = world.deploy(BROKEN=f"{bad} {good}", DEPLOY_WAIT="0")
    assert result.returncode != 0
    assert world.head() == good
    status = world.status()
    assert status["ok"] is False and "应用还是没起来，线上停着" in status["message"]


def test_new_migrations_are_backed_up_before_going_live(world: World):
    world.ci_says("completed", "success")
    world.deploy()
    backups = world.tmp / "备份 盘"
    world.save_settings(backups)
    sha = world.commit("加一列", path="src/researchlib/migrations/025_add_column.sql")
    assert world.deploy().returncode == 0
    calls = world.called()
    backup_at = calls.index(f"backup BACKUP_DIR={backups}")
    build_at = next(index for index, call in enumerate(calls) if call.endswith("up -d --build"))
    assert backup_at < build_at
    assert world.head() == sha and world.status()["ok"] is True
    # 不带迁移的提交不备份。
    world.commit("只改页面", path="src/researchlib/web/page.txt")
    assert world.deploy().returncode == 0
    assert not any(call.startswith("backup") for call in world.called())
    assert world.status()["ok"] is True


ADDS = "CREATE TABLE IF NOT EXISTS notes (id bigint PRIMARY KEY);"
CHANGES = "UPDATE articles SET title = '' WHERE title IS NULL;"
MIGRATION = "src/researchlib/migrations/025_new.sql"


def _dump(folder: Path, hours_ago: float) -> None:
    path = folder / "db" / "research-20261226-031700-v2-abcdef.dump"
    _write(path, "PGDMP")
    then = time.time() - hours_ago * 3600
    os.utime(path, (then, then))


@pytest.mark.parametrize(
    ("sql", "hours_ago", "backed_up"),
    [
        (ADDS, 5, False),
        (ADDS, 27, True),  # 昨晚那次没备成
        (ADDS, None, True),
        (CHANGES, 0.1, True),
        (ADDS + "\n" + CHANGES, 0.1, True),
    ],
)
def test_a_migration_that_only_adds_does_not_need_a_backup_of_its_own(world: World, sql, hours_ago, backed_up):
    """一份导出 2 GB。12-25 一天合了 12 个带迁移的提交，每次都备，把盘写满了。"""
    world.ci_says("completed", "success")
    world.deploy()
    backups = world.tmp / "backups"
    world.save_settings(backups)
    if hours_ago is not None:
        _dump(backups, hours_ago)
    sha = world.commit("加一张表", path=MIGRATION, text=sql)
    result = world.deploy()
    assert result.returncode == 0, result.stderr
    assert (f"backup BACKUP_DIR={backups}" in world.called()) is backed_up
    assert ("不另外备份，最近一份是 research-20261226-031700-v2-abcdef.dump" in result.stdout) is not backed_up
    assert world.head() == sha == world.running() and world.status()["ok"] is True


def test_every_migration_since_the_last_release_counts(world: World):
    """攒了几个提交一起上线：有一个会动数据，或者改了旧的迁移，就照样先备份。"""
    world.ci_says("completed", "success")
    world.commit("以前就有的迁移", path="src/researchlib/migrations/024_old.sql", text=ADDS)
    backups = world.tmp / "backups"
    world.save_settings(backups)
    _dump(backups, 1)
    world.deploy()
    world.commit("改数据", path=MIGRATION, text=CHANGES)
    world.commit("加一张表", path="src/researchlib/migrations/026_more.sql", text=ADDS)
    assert world.deploy().returncode == 0
    assert f"backup BACKUP_DIR={backups}" in world.called()
    world.commit("改旧的迁移", path="src/researchlib/migrations/024_old.sql", text=ADDS)
    assert world.deploy().returncode == 0
    assert f"backup BACKUP_DIR={backups}" in world.called()


def test_no_release_with_migrations_until_a_backup_is_made(world: World):
    world.ci_says("completed", "success")
    world.deploy()
    good = world.head()
    world.commit("删一列", path="src/researchlib/migrations/025_drop_column.sql")
    # 不知道备份放哪：不上线，每轮再看。
    assert world.deploy().returncode == 0
    status = world.status()
    assert status["ok"] is False and "找不到备份目录" in status["message"]
    # 只查过容器里的进程（docker compose top app），没重建。
    assert world.head() == good and not any(
        call.startswith("docker") and "top app" not in call for call in world.called()
    )
    # 备份失败：不上线。
    world.save_settings(world.tmp / "backups")
    assert world.deploy(BACKUP_FAILS="1").returncode != 0
    status = world.status()
    assert status["ok"] is False and status["message"].startswith("迁移前备份失败")
    assert "pg_dump 出错" in status["message"]
    # 只查过容器里的进程（docker compose top app），没重建。
    assert world.head() == good and not any(
        call.startswith("docker") and "top app" not in call for call in world.called()
    )
    # 备份成了再上线。
    assert world.deploy().returncode == 0
    assert world.head() != good and world.status()["ok"] is True


def test_failed_backups_do_not_use_up_the_tries(world: World):
    """备份盘暂时不在：连着几轮备份失败也不算这个提交试过，盘回来照常上线（以前 3 轮以后就不再自动上线）。"""
    world.ci_says("completed", "success")
    world.deploy()
    good = world.head()
    world.save_settings(world.tmp / "backups")
    world.commit("删一列", path="src/researchlib/migrations/025_drop_column.sql")
    for _ in range(4):
        assert world.deploy(BACKUP_FAILS="1").returncode != 0
        assert world.head() == good
    assert world.deploy().returncode == 0
    assert world.head() != good and world.status()["ok"] is True


def test_a_lock_left_by_a_process_that_is_gone_is_taken_over(world: World):
    """Mac mini 中途重启后，锁里记的 pid 被别的常驻进程占了：启动时刻对不上，算旧锁，这轮照常跑。"""
    world.ci_says("completed", "success")
    world.commit("第二版")
    lock = world.mini / "data" / "status" / ".deploy.lock"
    _write(lock / "pid", f"{os.getpid()}\n")
    _write(lock / "started", "Thu Jan  1 00:00:00 1970\n")
    result = world.deploy()
    assert "上一轮还在跑" not in result.stdout
    assert world.status()["ok"] is True
