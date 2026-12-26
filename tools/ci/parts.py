"""把集成测试的文件分成几组，每组一台机器：打印第几组要跑的文件（从 0 数起）。

    pytest $(python tools/ci/parts.py 0 3)

按每个文件里有几条测试分：从多到少，一个个放进眼下最少的那组。条数和跑的时间大致成比例，不用另外记每个文件跑多久
（12-26 量过，三组 93、91、102 秒；按文件大小分是 85、78、123 秒）。新加的测试文件自己会分进来。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

FOLDER = Path("tests/integration")
_TEST = re.compile(r"^(?:async )?def test_", re.M)


def split(tests: dict[str, int], count: int) -> list[list[str]]:
    parts: list[list[str]] = [[] for _ in range(count)]
    totals = [0] * count
    for name in sorted(tests, key=lambda item: (-tests[item], item)):
        fewest = totals.index(min(totals))
        parts[fewest].append(name)
        totals[fewest] += tests[name]
    return [sorted(part) for part in parts]


def test_files(folder: Path = FOLDER) -> dict[str, int]:
    """每个测试文件里有几条测试。pytest 默认认的两种文件名都算。"""
    found = {path for pattern in ("test_*.py", "*_test.py") for path in folder.rglob(pattern)}
    return {path.as_posix(): len(_TEST.findall(path.read_text(encoding="utf-8"))) for path in found}


def main(argv: list[str]) -> int:
    if len(argv) != 2 or not all(item.isdigit() for item in argv) or not int(argv[0]) < int(argv[1]):
        print("用法：parts.py 第几组 一共几组（从 0 数起）", file=sys.stderr)
        return 2
    chosen = split(test_files(), int(argv[1]))[int(argv[0])]
    if not chosen:
        print(f"{FOLDER} 里没有分给这一组的测试", file=sys.stderr)
        return 1
    print("\n".join(chosen))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
