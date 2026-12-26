"""合并进 main 的代码，和 PR 上测过的那一版一个字不差时，不再测一遍。

    GH_TOKEN=… GITHUB_REPOSITORY=… GITHUB_SHA=… python3 tools/ci/already_tested.py

四条都对上才算测过，结果写进 $GITHUB_OUTPUT 的 tested（true / false）：

1. main 上这个提交是 PR 合进来的：标题末尾有 (#号)，那个 PR 记着的合并提交就是它。
2. PR 分支里已经有它的前一个提交。PR 的测试跑在「PR 分支合上当时的 main」上，main 在这之后又进了别的改动，
   测的就不是现在这一版。
3. 两边的文件完全一样（git tree 的哈希相同）。
4. PR 最后那个提交上的 Tests 通过了。

对不上、查不到、接口出错，都照常全测。
"""

from __future__ import annotations

import json
import os
import re
import sys
import urllib.request
from collections.abc import Callable
from pathlib import Path

CHECK = "Tests"


class NotTested(Exception):
    """没有测过，或者看不出来测过。说明写给看日志的人。"""


def tested_in(sha: str, get: Callable[[str], dict]) -> int:
    """这个提交的代码在哪个 PR 上测过：返回 PR 号，没有就抛 NotTested。"""
    commit = get(f"commits/{sha}")
    title = commit["commit"]["message"].split("\n", 1)[0].strip()
    found = re.search(r"\(#(\d+)\)$", title)
    if not found:
        raise NotTested("提交标题末尾没有 PR 号")
    number = int(found[1])
    pull = get(f"pulls/{number}")
    if pull["merge_commit_sha"] != sha:
        raise NotTested(f"#{number} 合并出来的不是这个提交")
    head = pull["head"]["sha"]
    before = commit["parents"][0]["sha"]
    # 只要 status，不要一条条的提交和文件：从第二页取，每页一条。
    if get(f"compare/{before}...{head}?per_page=1&page=2")["status"] not in ("ahead", "identical"):
        raise NotTested(f"#{number} 的分支里没有合并前的 main（{before[:8]}），测的时候少了它")
    if get(f"git/commits/{head}")["tree"]["sha"] != commit["commit"]["tree"]["sha"]:
        raise NotTested(f"文件和 #{number} 上测过的不一样")
    runs = get(f"commits/{head}/check-runs?check_name={CHECK}")["check_runs"]
    if not any(run["conclusion"] == "success" and run["app"]["slug"] == "github-actions" for run in runs):
        raise NotTested(f"#{number} 最后那个提交的 {CHECK} 没有通过")
    return number


def _github(path: str) -> dict:
    api = os.environ.get("GITHUB_API_URL", "https://api.github.com")
    request = urllib.request.Request(
        f"{api}/repos/{os.environ['GITHUB_REPOSITORY']}/{path}",
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {os.environ['GH_TOKEN']}",
            "User-Agent": "research-ci",
        },
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.load(response)


def main(get: Callable[[str], dict] = _github) -> int:
    try:
        number = tested_in(os.environ["GITHUB_SHA"], get)
    except NotTested as reason:
        tested, said = "false", f"照常全测：{reason}"
    except Exception as exc:  # 接口出错、字段变了：不知道测过没有，就当没测过
        tested, said = "false", f"照常全测：没查到（{type(exc).__name__}: {exc}）"
    else:
        tested, said = "true", f"和 #{number} 上测过的一个字不差，不再测一遍"
    print(f"::notice title=合并前测过没有::{said}")
    if output := os.environ.get("GITHUB_OUTPUT"):
        with Path(output).open("a", encoding="utf-8") as handle:
            handle.write(f"tested={tested}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
