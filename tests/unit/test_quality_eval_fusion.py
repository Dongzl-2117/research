"""规则 3 的评测脚本（tools/quality_eval/fusion.py）的宿主机一半：各权重的指标、没打分的条数、盲评单。不连数据库。"""

import json
import runpy
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[2] / "tools/quality_eval"


@pytest.fixture
def fusion(monkeypatch):
    monkeypatch.syspath_prepend(str(TOOLS))
    return runpy.run_path(str(TOOLS / "fusion.py"))


def _run(order: list[int]) -> dict:
    items = [{"article_id": a, "chunk": 0, "from": 0, "to": 0, "text": f"段落{a}"} for a in order]
    return {"articles": [], "chunks": items, "fragments": items}


def test_report_scores_each_weight_and_pools_the_unlabelled(fusion, tmp_path, monkeypatch):
    quality = fusion["quality"]
    question = quality.QUERIES["tune"][0]
    (tmp_path / "fusion-w0.50.json").write_text(json.dumps({question: _run([1, 2, 3])}, ensure_ascii=False))
    (tmp_path / "fusion-w0.30.json").write_text(json.dumps({question: _run([3, 1, 4])}, ensure_ascii=False))
    key = quality.evidence_key
    labels = {key(question, 1, 0, "段落1"): 0, key(question, 2, 0, "段落2"): 1, key(question, 3, 0, "段落3"): 2}
    monkeypatch.setattr(quality, "_labels", lambda *args: labels)
    summary = fusion["report"](tmp_path, "fusion")
    base = summary["fusion-w0.50"]["tune"]["段落级"]
    other = summary["fusion-w0.30"]["tune"]["段落级"]
    assert base["unlabelled"] == 0 and other["unlabelled"] == 1
    # 0.30 把 2 分的段落排到第一：横比 NDCG 更高；比 0.50 的前 10 换进来一条（4）。
    assert other["ndcg_union"] > base["ndcg_union"]
    assert other["changed_vs_0.50"] == 1 and base["changed_vs_0.50"] == 0
    blind = (tmp_path / "fusion_blind.txt").read_text()
    assert "段落4" in blind and "段落1" not in blind
    assert len(json.loads((tmp_path / "fusion_keys.json").read_text())) == 1
    assert (tmp_path / "fusion-report.json").exists()


def test_weights_and_file_names(fusion):
    assert fusion["_weights"]("0.5,0.3, 0.7,0.3") == [0.3, 0.5, 0.7]
    with pytest.raises(SystemExit):
        fusion["_weights"]("1.5")
    assert fusion["_file_name"]("fusion", 0.35, None) == "fusion-w0.35"
    assert fusion["_file_name"]("fusion", 0.5, 0.6) == "fusion-w0.50-lo0.60"
    # new_hold 留给最终验证，默认不跑。
    quality = fusion["quality"]
    assert not set(fusion["_questions"](False)) & set(quality.QUERIES["new_hold"])
    assert set(quality.QUERIES["new_hold"]) <= set(fusion["_questions"](True))
