"""仓库结构的静态检查。"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_test_modules_have_unique_names():
    # tests/ 下没有 __init__.py，unit 和 integration 里有同名模块时，直接跑 pytest 收集就报错。
    # CI 把两边分开跑，查不出来。
    names = [path.name for path in (ROOT / "tests").rglob("test_*.py")]
    assert sorted({name for name in names if names.count(name) > 1}) == []


def test_agent_guide_is_where_agents_look():
    # Codex 等读 AGENTS.md，Claude Code 读 CLAUDE.md；CLAUDE.md 只引用 AGENTS.md，免得两份说法不一样。
    assert (ROOT / "AGENTS.md").is_file()
    assert (ROOT / "CLAUDE.md").read_text(encoding="utf-8").strip() == "@AGENTS.md"


def test_agent_guide_stays_short():
    # 每个 AI 开工都整页读 AGENTS.md。12-22 压缩前长到 52 KB，一大半是做完的事。
    # 超了先删「挂着的事」里了结的，再把做法和经过挪进 docs/ 对应那一份，别调大这个数。
    size = len((ROOT / "AGENTS.md").read_bytes())
    assert size <= 24 * 1024, f"AGENTS.md 有 {size} 字节，超过 24 KB"
