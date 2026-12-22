"""scripts/install-launchd.sh：装哪些任务、设置记下来以后重跑不用再写、自动上线重装时不停掉自己。

PATH 里放假的 launchctl、plutil 和 docker，HOME 指到临时目录，记下 launchctl 被调用了什么。
"""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

pytestmark = pytest.mark.skipif(shutil.which("bash") is None, reason="要 bash")

FAKE_LAUNCHCTL = """#!/bin/bash
echo "launchctl $1 $(basename "${3:-$2}")" >> "$CALLS"
"""


class Mac:
    def __init__(self, tmp: Path):
        self.repo = tmp / "research"
        self.home = tmp / "home"
        self.calls = tmp / "calls.log"
        shutil.copytree(ROOT / "deploy" / "launchd", self.repo / "deploy" / "launchd")
        (self.repo / "scripts").mkdir(parents=True)
        shutil.copy(ROOT / "scripts" / "install-launchd.sh", self.repo / "scripts" / "install-launchd.sh")
        bin_dir = tmp / "bin"
        bin_dir.mkdir()
        for name, body in (("launchctl", FAKE_LAUNCHCTL), ("plutil", "#!/bin/bash\n"), ("docker", "#!/bin/bash\n")):
            (bin_dir / name).write_text(body, encoding="utf-8")
            (bin_dir / name).chmod(0o755)
        self.path = f"{bin_dir}{os.pathsep}{os.environ['PATH']}"

    def install(self, *args: str, **env: str) -> subprocess.CompletedProcess:
        self.calls.write_text("", encoding="utf-8")
        full = {**os.environ, "PATH": self.path, "HOME": str(self.home), "CALLS": str(self.calls), **env}
        for name in ("BACKUP_DIR", "INSTALL_DEPLOY", "INSTALL_NIGHTLY", "INSTALL_CRAWL", "NIGHTLY_OCR", "DEPLOY_SELF",
                     "INSTALL_TUNNEL", "TUNNEL_TOKEN_FILE"):
            if name not in env:
                full.pop(name, None)
        script = self.repo / "scripts" / "install-launchd.sh"
        return subprocess.run(["bash", str(script), *args], env=full, capture_output=True, text=True)

    def called(self) -> list[str]:
        return self.calls.read_text(encoding="utf-8").splitlines()

    def agent(self, name: str) -> Path:
        return self.home / "Library" / "LaunchAgents" / f"com.zldong.research.{name}.plist"


def test_settings_are_remembered_and_deploy_does_not_stop_itself(tmp_path: Path):
    mac = Mac(tmp_path)
    backups = tmp_path / "备份 目录"
    assert mac.install().returncode == 2
    result = mac.install(BACKUP_DIR=str(backups), NIGHTLY_OCR="1")
    assert result.returncode == 0, result.stderr
    assert "launchctl bootstrap com.zldong.research.deploy.plist" in mac.called()
    assert str(backups) in mac.agent("backup").read_text(encoding="utf-8")
    assert "<string>1</string>" in mac.agent("nightly").read_text(encoding="utf-8")

    # 第二次什么都不写：备份目录、夜间识别图片文字都照上次的。
    mac.agent("backup").unlink()
    result = mac.install()
    assert result.returncode == 0, result.stderr
    assert str(backups) in mac.agent("backup").read_text(encoding="utf-8")
    assert "<string>1</string>" in mac.agent("nightly").read_text(encoding="utf-8")

    # 自动上线拉到新模板后重装：别的任务重新装载，自动上线自己只写新文件。
    result = mac.install(DEPLOY_SELF="1")
    assert result.returncode == 0, result.stderr
    assert "launchctl bootstrap com.zldong.research.nightly.plist" in mac.called()
    assert not any(call.endswith("research.deploy.plist") for call in mac.called())
    assert mac.agent("deploy").exists()


def test_turning_deploy_off_sticks(tmp_path: Path):
    mac = Mac(tmp_path)
    backups = str(tmp_path / "backups")
    assert mac.install(BACKUP_DIR=backups).returncode == 0
    status = mac.repo / "data" / "status"
    status.mkdir(parents=True)
    (status / "deploy.json").write_text("{}", encoding="utf-8")
    assert mac.install(INSTALL_DEPLOY="0").returncode == 0
    assert "launchctl bootout com.zldong.research.deploy.plist" in mac.called()
    assert not mac.agent("deploy").exists() and not (status / "deploy.json").exists()
    assert mac.install().returncode == 0
    assert not mac.agent("deploy").exists()


def test_turning_nightly_and_crawl_off_uninstalls_them(tmp_path: Path):
    """INSTALL_NIGHTLY=0、INSTALL_CRAWL=0 重装：已经装好的夜间补齐和抓取一起卸掉，不只是不再装。"""
    mac = Mac(tmp_path)
    assert mac.install(BACKUP_DIR=str(tmp_path / "backups")).returncode == 0
    status = mac.repo / "data" / "status"
    status.mkdir(parents=True, exist_ok=True)
    for name in ("nightly", "crawl-fangwei-mp", "crawl-gudujinhuati", "crawl-latepost", "backup"):
        (status / f"{name}.json").write_text("{}", encoding="utf-8")
    assert mac.agent("nightly").exists() and mac.agent("crawl-fangwei-zsxq").exists()
    assert mac.agent("crawl-latepost").exists() and mac.agent("crawl-stratechery").exists()
    assert mac.agent("crawl-filings").exists()
    assert mac.install(INSTALL_NIGHTLY="0", INSTALL_CRAWL="0").returncode == 0
    calls = mac.called()
    assert "launchctl bootout com.zldong.research.nightly.plist" in calls
    assert "launchctl bootout com.zldong.research.crawl-fangwei-zsxq.plist" in calls
    assert "launchctl bootout com.zldong.research.crawl-latepost.plist" in calls
    assert "launchctl bootout com.zldong.research.crawl-stratechery.plist" in calls
    assert "launchctl bootout com.zldong.research.crawl-filings.plist" in calls
    for name in ("nightly", "crawl-fangwei-mp", "crawl-fangwei-zsxq", "crawl-gudujinhuati", "crawl-latepost",
                 "crawl-filings"):
        assert not mac.agent(name).exists()
    assert not (status / "nightly.json").exists() and not (status / "crawl-gudujinhuati.json").exists()
    assert not (status / "crawl-latepost.json").exists()
    assert (status / "backup.json").exists() and mac.agent("backup").exists()


def test_filings_are_fetched_once_right_after_the_first_install(tmp_path: Path):
    """公司财报第一次装上就跑一次（两百来份等着补）；跑过的（有状态文件）重装时只排到 22:10，别的任务不受影响。"""
    mac = Mac(tmp_path)
    start = "launchctl kickstart com.zldong.research.crawl-filings"
    assert mac.install(BACKUP_DIR=str(tmp_path / "backups")).returncode == 0
    assert [call for call in mac.called() if "kickstart" in call] == [start]
    status = mac.repo / "data" / "status"
    status.mkdir(parents=True, exist_ok=True)
    (status / "crawl-filings.json").write_text("{}", encoding="utf-8")
    assert mac.install(DEPLOY_SELF="1").returncode == 0
    assert "launchctl bootstrap com.zldong.research.crawl-filings.plist" in mac.called()
    assert not any("kickstart" in call for call in mac.called())


def test_tunnel_needs_its_token_and_is_not_restarted_when_unchanged(tmp_path: Path):
    """隧道常驻：凭证文件在才装；设置没变又在跑时重装不碰它（网站不断）；INSTALL_TUNNEL=0 卸掉并记住。"""
    mac = Mac(tmp_path)
    assert mac.install(BACKUP_DIR=str(tmp_path / "backups")).returncode == 0
    assert not mac.agent("tunnel").exists()

    token = mac.home / ".cloudflared" / "investment.token"
    token.parent.mkdir(parents=True)
    token.write_text("x", encoding="utf-8")
    assert mac.install().returncode == 0
    assert "launchctl bootstrap com.zldong.research.tunnel.plist" in mac.called()
    plist = mac.agent("tunnel").read_text(encoding="utf-8")
    assert str(token) in plist and "scripts/tunnel.sh" in plist

    # 再装一遍（比如自动上线时模板别处改了）：别的任务重装，隧道不卸不装。
    result = mac.install(DEPLOY_SELF="1")
    assert result.returncode == 0, result.stderr
    assert "launchctl bootstrap com.zldong.research.nightly.plist" in mac.called()
    assert not any(call.endswith("research.tunnel.plist") for call in mac.called())
    assert not mac.agent("tunnel").with_name("com.zldong.research.tunnel.plist.new").exists()

    assert mac.install(INSTALL_TUNNEL="0").returncode == 0
    assert "launchctl bootout com.zldong.research.tunnel.plist" in mac.called()
    assert not mac.agent("tunnel").exists()
    assert mac.install().returncode == 0
    assert not mac.agent("tunnel").exists()


TUNNEL_FAKES = {
    # 第一次问还有一份在跑，第二次就没了：脚本该等一轮再起。
    "pgrep": '#!/bin/bash\nn=$(cat "$COUNT" 2>/dev/null || echo 0); echo $((n + 1)) > "$COUNT"; [ "$n" = "0" ]\n',
    "sleep": "#!/bin/bash\n",
    "cloudflared": '#!/bin/bash\necho "$*" > "$ARGS"\n',
}


def test_tunnel_waits_for_a_running_one_then_runs_with_the_token(tmp_path: Path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in TUNNEL_FAKES.items():
        (bin_dir / name).write_text(body, encoding="utf-8")
        (bin_dir / name).chmod(0o755)
    token = tmp_path / "investment.token"
    token.write_text("x", encoding="utf-8")
    args, count = tmp_path / "args", tmp_path / "count"
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "TUNNEL_TOKEN_FILE": str(token),
           "ARGS": str(args), "COUNT": str(count)}
    result = subprocess.run(["bash", str(ROOT / "scripts" / "tunnel.sh")], env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert "等它退出再接手" in result.stderr
    assert count.read_text(encoding="utf-8").strip() == "2"
    assert args.read_text(encoding="utf-8").split() == [
        "tunnel", "--protocol", "http2", "--no-autoupdate", "run", "--token-file", str(token)]

    # 凭证读不到：不起 cloudflared，退出码非 0 让 launchd 过一会儿再试。
    args.unlink()
    env["TUNNEL_TOKEN_FILE"] = str(tmp_path / "missing")
    result = subprocess.run(["bash", str(ROOT / "scripts" / "tunnel.sh")], env=env, capture_output=True, text=True)
    assert result.returncode == 1 and not args.exists()
