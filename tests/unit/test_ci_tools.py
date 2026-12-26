"""CI 分组跑测试（.github/workflows/ci.yml 和 tools/ci/）：该跑的一组不少，没跑的不当成过了。

自动上线只认叫 Tests 的那个检查，它错报一次通过，没测过的改动就上线了。
"""

import importlib.util
import json
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
JOBS = WORKFLOW["jobs"]


def _load(name: str):
    spec = importlib.util.spec_from_file_location(f"ci_{name}", ROOT / "tools" / "ci" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


already_tested = _load("already_tested")
parts = _load("parts")
verdict = _load("verdict")


# ---- 把集成测试分成几组 ----


@pytest.mark.parametrize("count", [1, 3, 4])
def test_every_integration_test_file_is_in_exactly_one_part(count):
    files = parts.test_files(ROOT / "tests" / "integration")
    chosen = parts.split(files, count)
    assert sorted(name for part in chosen for name in part) == sorted(files)
    tests = [sum(files[name] for name in part) for part in chosen]
    assert len(chosen) == count and max(tests) - min(tests) <= 5


def test_parts_prints_the_files_of_one_part(monkeypatch, capsys, tmp_path):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "tests" / "integration").mkdir(parents=True)
    for name, tests in (("test_a.py", 30), ("test_b.py", 20), ("test_c.py", 15), ("conftest.py", 99)):
        (tmp_path / "tests" / "integration" / name).write_text("def test_x(): ...\n" * tests)
    assert parts.main(["0", "2"]) == 0
    assert capsys.readouterr().out.split() == ["tests/integration/test_a.py"]
    assert parts.main(["1", "2"]) == 0
    assert capsys.readouterr().out.split() == ["tests/integration/test_b.py", "tests/integration/test_c.py"]
    # 分不到文件、参数不对都要报错：空着传给 pytest 就成了「全都跑」。
    assert parts.main(["3", "4"]) != 0
    assert parts.main(["2", "2"]) != 0 and parts.main(["x", "2"]) != 0 and parts.main(["1"]) != 0


# ---- 合并前测过没有 ----

SHA, BEFORE, HEAD = "c" * 40, "b" * 40, "a" * 40


def _answers(**changes) -> dict[str, dict]:
    said = {
        "title": "改了标题 (#7)",
        "merged_as": SHA,
        "status": "ahead",
        "tree": "t1",
        "runs": [{"conclusion": "success", "app": {"slug": "github-actions"}}],
        **changes,
    }
    return {
        f"commits/{SHA}": {
            "commit": {"message": said["title"] + "\n\n正文 (#9)", "tree": {"sha": "t1"}},
            "parents": [{"sha": BEFORE}],
        },
        "pulls/7": {"merge_commit_sha": said["merged_as"], "head": {"sha": HEAD}},
        f"compare/{BEFORE}...{HEAD}?per_page=1&page=2": {"status": said["status"]},
        f"git/commits/{HEAD}": {"tree": {"sha": said["tree"]}},
        f"commits/{HEAD}/check-runs?check_name=Tests": {"check_runs": said["runs"]},
    }


def _run(monkeypatch, tmp_path, answers) -> str:
    output = tmp_path / "output.txt"
    monkeypatch.setenv("GITHUB_SHA", SHA)
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    assert already_tested.main(answers.__getitem__) == 0
    return output.read_text(encoding="utf-8")


def test_the_same_code_as_in_the_pull_request_is_not_tested_again(monkeypatch, tmp_path, capsys):
    assert _run(monkeypatch, tmp_path, _answers()) == "tested=true\n"
    assert "和 #7 上测过的一个字不差" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("changes", "why"),
    [
        ({"title": "直接推到 main 的"}, "没有 PR 号"),
        ({"title": "照着 (#7) 改的"}, "没有 PR 号"),
        ({"merged_as": "d" * 40}, "不是这个提交"),
        # 测的时候 PR 分支里没有 main 上刚进的那个改动。
        ({"status": "diverged"}, "没有合并前的 main"),
        ({"status": "behind"}, "没有合并前的 main"),
        ({"tree": "t2"}, "不一样"),
        ({"runs": []}, "没有通过"),
        ({"runs": [{"conclusion": "failure", "app": {"slug": "github-actions"}}]}, "没有通过"),
        ({"runs": [{"conclusion": None, "app": {"slug": "github-actions"}}]}, "没有通过"),
        ({"runs": [{"conclusion": "skipped", "app": {"slug": "github-actions"}}]}, "没有通过"),
        ({"runs": [{"conclusion": "success", "app": {"slug": "someone-else"}}]}, "没有通过"),
    ],
)
def test_anything_else_is_tested_in_full(monkeypatch, tmp_path, capsys, changes, why):
    assert _run(monkeypatch, tmp_path, _answers(**changes)) == "tested=false\n"
    assert why in capsys.readouterr().out


def test_a_failed_lookup_means_testing_in_full(monkeypatch, tmp_path, capsys):
    for missing in _answers():
        answers = {path: answer for path, answer in _answers().items() if path != missing}
        output = tmp_path / str(len(missing))
        output.mkdir(exist_ok=True)
        (output / "output.txt").unlink(missing_ok=True)
        assert _run(monkeypatch, output, answers) == "tested=false\n"
        assert "没查到（KeyError" in capsys.readouterr().out


# ---- Tests 怎么算过 ----


GROUPS = ("unit", "integration", "retrieval", "image")
ALL_NEEDED = {"tested": "", "retrieval": "true", "images": "true"}
NOTHING_NEEDED = {"tested": "true", "retrieval": "false", "images": "false"}


def _needs(outputs: dict = ALL_NEEDED, plan: str = "success", **results) -> dict[str, dict]:
    return {
        "plan": {"result": plan, "outputs": outputs},
        **{name: {"result": results.get(name, "success"), "outputs": {}} for name in GROUPS},
    }


def test_all_groups_passed():
    assert verdict.problems(_needs()) == []


def test_groups_that_did_not_have_to_run():
    neither = {"tested": "false", "retrieval": "false", "images": "false"}
    assert verdict.problems(_needs(neither, retrieval="skipped", image="skipped")) == []
    assert verdict.problems(_needs(NOTHING_NEEDED, **dict.fromkeys(GROUPS, "skipped"))) == []


@pytest.mark.parametrize("result", ["failure", "cancelled", "skipped", None])
@pytest.mark.parametrize("group", GROUPS)
def test_a_group_that_did_not_pass_is_not_overlooked(group, result):
    assert verdict.problems(_needs(**{group: result})) == [f"{group}：{result}"]


@pytest.mark.parametrize("group", GROUPS)
def test_a_red_group_stays_red_even_if_it_did_not_have_to_run(group):
    assert verdict.problems(_needs(NOTHING_NEEDED, **{group: "failure"})) == [f"{group}：failure"]


def test_a_missing_answer_is_not_an_excuse():
    """条件写错、上一步没给结果，都不能当成「不用跑」。"""
    skipped = dict.fromkeys(GROUPS, "skipped")
    everything = [f"{group}：skipped" for group in GROUPS]
    for tested in ("", "false", "True", None):
        assert verdict.problems(_needs({"tested": tested}, **skipped)) == everything
    assert verdict.problems(_needs({}, **skipped)) == everything
    assert verdict.problems(_needs({"retrieval": "", "images": None}, **skipped)) == everything


def test_a_broken_plan_is_a_failure():
    for plan in ("failure", "cancelled", "skipped"):
        assert verdict.problems(_needs(NOTHING_NEEDED, plan=plan)) == [f"plan：{plan}"]
    assert verdict.problems({}) == ["plan：None"]
    assert verdict.problems({"plan": {"result": "success", "outputs": NOTHING_NEEDED}}) == ["一组测试都没有"]


def test_the_last_step_fails_when_a_group_did(monkeypatch, capsys):
    monkeypatch.setenv("NEEDS", json.dumps(_needs(integration="failure")))
    assert verdict.main() == 1
    assert "::error title=没有全过::integration：failure" in capsys.readouterr().out
    monkeypatch.setenv("NEEDS", json.dumps(_needs()))
    assert verdict.main() == 0


# ---- ci.yml 自己 ----


def test_the_check_deploy_looks_for_waits_for_every_group():
    script = (ROOT / "scripts" / "deploy.sh").read_text(encoding="utf-8")
    name = re.search(r'^CHECK_NAME="\$\{DEPLOY_CHECK:-(\w+)\}"$', script, re.M)[1]
    [last] = [key for key, job in JOBS.items() if job["name"] == name]
    assert set(JOBS[last]["needs"]) == set(JOBS) - {last}, "新加的一组没写进 needs，它没过 Tests 也会绿"
    assert name == already_tested.CHECK
    assert "!cancelled()" in JOBS[last]["if"]


def test_only_optional_groups_have_a_condition_of_their_own():
    for key, job in JOBS.items():
        if key in (verdict.PLAN, "tests"):
            continue
        condition = "needs.plan.outputs.tested != 'true'"
        if key in verdict.OPTIONAL:
            output = verdict.OPTIONAL[key]
            condition += f" && needs.plan.outputs.{output} == 'true'"
            assert output in JOBS["plan"]["outputs"]
        assert job["if"] == condition and job["needs"] == "plan", key
        # 组里不能有「出错也算过」的步骤。
        assert not job.get("continue-on-error") and not any(step.get("continue-on-error") for step in job["steps"])


def test_the_matrix_splits_by_its_own_size():
    job = JOBS["integration"]
    assert len(job["strategy"]["matrix"]["part"]) >= 2 and job["strategy"]["fail-fast"] is False
    assert "parts.py ${{ strategy.job-index }} ${{ strategy.job-total }}" in job["steps"][-1]["run"]
