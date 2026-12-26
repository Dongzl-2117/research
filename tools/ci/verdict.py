"""CI 最后一步，也就是叫 Tests 的那个作业：该跑的几组都过了才算过。自动上线只认它（scripts/deploy.sh）。

    NEEDS='${{ toJSON(needs) }}' python3 tools/ci/verdict.py

一组没跑（skipped）只有两种情况算数：合并前测过、文件一个字没变的，全都不用跑；没改检索、没动镜像的，
那两组不用跑。别的一律算没过，免得哪天条件写错，测试没跑、Tests 照样绿，改动就自动上线了。
"""

from __future__ import annotations

import json
import os
import sys

PLAN = "plan"
# 可以不跑的组，和 plan 里说它要不要跑的那一项。
OPTIONAL = {"retrieval": "retrieval", "image": "images"}


def problems(needs: dict[str, dict]) -> list[str]:
    plan = needs.get(PLAN) or {}
    if plan.get("result") != "success":
        return [f"{PLAN}：{plan.get('result')}"]
    outputs = plan.get("outputs") or {}
    groups = {name: item.get("result") for name, item in needs.items() if name != PLAN}
    if not groups:
        return ["一组测试都没有"]
    bad = []
    for name, result in groups.items():
        excused = outputs.get("tested") == "true" or (name in OPTIONAL and outputs.get(OPTIONAL[name]) == "false")
        if result != "success" and not (result == "skipped" and excused):
            bad.append(f"{name}：{result}")
    return bad


def main() -> int:
    needs = json.loads(os.environ["NEEDS"])
    for name, item in needs.items():
        print(name, item.get("result"), item.get("outputs") or "")
    bad = problems(needs)
    if bad:
        print(f"::error title=没有全过::{'；'.join(bad)}")
        return 1
    print("都过了")
    return 0


if __name__ == "__main__":
    sys.exit(main())
