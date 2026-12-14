"""问库全读的交叉编码器重排：默认关着、出错退回原来的顺序、加权和排序。不连数据库，不连打分服务。"""

from __future__ import annotations

import io
import json
import urllib.error
from dataclasses import dataclass

import pytest

from researchlib import rerank


@dataclass
class _P:
    name: str
    score: float
    body: str = ""


def _passages():
    return [_P("甲", 1.0, "甲段"), _P("乙", 0.9, "乙段"), _P("丙", 0.8, "丙段"), _P("丁", 0.1, "丁段")]


def _by_body(table: dict[str, float]):
    calls = []

    def scorer(question, documents):
        calls.append((question, list(documents)))
        return [table[doc] for doc in documents]

    scorer.calls = calls
    return scorer


ON = {"RERANK_DEEP": "1", "RERANK_BASE_URL": "http://host.docker.internal:8012/"}


def test_off_unless_both_flag_and_address_are_set():
    assert rerank.config_from_env({}) is None
    assert rerank.config_from_env({"RERANK_BASE_URL": "http://x"}) is None
    assert rerank.config_from_env({"RERANK_DEEP": "1"}) is None
    assert rerank.config_from_env({"RERANK_DEEP": "0", "RERANK_BASE_URL": "http://x"}) is None
    config = rerank.config_from_env(ON)
    assert config.base_url == "http://host.docker.internal:8012"
    assert (config.model, config.top_n, config.weight) == ("bge-reranker-v2-m3", rerank.DEFAULT_TOP_N, 0.5)


def test_bad_numbers_fall_back_to_defaults():
    config = rerank.config_from_env({**ON, "RERANK_WEIGHT": "2", "RERANK_TOP_N": "abc", "RERANK_TIMEOUT_S": "nan"})
    assert config.weight == rerank.DEFAULT_WEIGHT
    assert config.top_n == rerank.DEFAULT_TOP_N
    assert config.timeout_s == rerank.DEFAULT_TIMEOUT_S


def test_for_deep_does_nothing_when_off():
    passages = _passages()
    scorer = _by_body({})
    found, report = rerank.for_deep("问题", passages, keep=240, environ={}, scorer=scorer)
    assert found is passages
    assert [p.score for p in found] == [1.0, 0.9, 0.8, 0.1]
    assert scorer.calls == []
    assert report.status == "off"


def test_relevance_reorders_the_head_and_blends_with_the_old_score():
    scorer = _by_body({"甲段": 0.0, "乙段": 1.0, "丙段": 0.5, "丁段": 0.2})
    found, report = rerank.for_deep("护城河", _passages(), keep=2, environ=ON, scorer=scorer)
    assert scorer.calls == [("护城河", ["甲段", "乙段", "丙段", "丁段"])]
    # 新分 = 最高原分 ×（0.5 × 原分 / 最高原分 + 0.5 × 相关分）
    scores = {p.name: p.score for p in found}
    assert scores == pytest.approx({"乙": 0.95, "丙": 0.65, "甲": 0.5, "丁": 0.15})
    assert [p.name for p in found] == ["乙", "丙", "甲", "丁"]
    assert report.status == "ok" and report.scored == 4
    # 前 2 段里换进来一段（丙换掉了甲）。
    assert report.moved == 1


def test_only_top_n_go_to_the_scorer_and_the_rest_take_the_median():
    passages = _passages()
    scorer = _by_body({"甲段": 0.2, "乙段": 1.0})
    found, report = rerank.rerank("问题", passages, scorer, top_n=2, weight=0.5)
    assert scorer.calls == [("问题", ["甲段", "乙段"])]
    scores = {p.name: p.score for p in found}
    # 没送去的乘（1 − 0.5 + 0.5 × 中位数 0.6）= 0.8，彼此的先后不变。
    assert scores["丙"] == pytest.approx(0.64)
    assert scores["丁"] == pytest.approx(0.08)
    assert [p.name for p in found] == ["乙", "丙", "甲", "丁"]
    assert report.scored == 2


def test_zero_scores_stay_zero_and_are_not_sent():
    passages = [_P("甲", 1.0, "甲段"), _P("乙", 0.5, "乙段"), _P("零", 0.0, "零段")]
    scorer = _by_body({"甲段": 1.0, "乙段": 1.0})
    found, _ = rerank.rerank("问题", passages, scorer, top_n=10)
    assert scorer.calls[0][1] == ["甲段", "乙段"]
    assert next(p for p in found if p.name == "零").score == 0.0


@pytest.mark.parametrize("failure", [
    rerank.RerankError("timeout"),
    TimeoutError("慢"),
    RuntimeError("意外"),
    "short",
])
def test_any_failure_keeps_the_original_order_and_scores(failure):
    passages = _passages()
    order = list(passages)

    def scorer(question, documents):
        if failure == "short":
            return [0.5]
        raise failure

    found, report = rerank.rerank("问题", passages, scorer)
    assert found == order
    assert [p.score for p in found] == [1.0, 0.9, 0.8, 0.1]
    assert report.status == "error" and report.error


def test_too_few_passages_skip_the_scorer():
    scorer = _by_body({})
    found, report = rerank.rerank("问题", [_P("甲", 1.0, "甲段")], scorer)
    assert [p.name for p in found] == ["甲"] and scorer.calls == []
    assert report.status == "skipped"


def test_parse_scores_accepts_cohere_and_tei_shapes_and_rejects_the_rest():
    assert rerank.parse_scores({"results": [{"index": 1, "relevance_score": 0.2},
                                            {"index": 0, "relevance_score": 0.9}]}, 2) == [0.9, 0.2]
    assert rerank.parse_scores([{"index": 0, "score": 0.3}, {"index": 1, "score": 0.4}], 2) == [0.3, 0.4]
    for bad in (
        {"results": [{"index": 0, "relevance_score": 0.1}]},
        {"results": [{"index": 0, "relevance_score": 0.1}, {"index": 0, "relevance_score": 0.2}]},
        {"results": [{"index": 0, "relevance_score": 0.1}, {"index": 2, "relevance_score": 0.2}]},
        {"results": [{"index": 0, "relevance_score": "高"}, {"index": 1, "relevance_score": 0.2}]},
        {"results": [{"index": True, "relevance_score": 0.1}, {"index": 1, "relevance_score": 0.2}]},
        {"error": "model not loaded"},
    ):
        with pytest.raises(rerank.RerankError):
            rerank.parse_scores(bad, 2)


def test_logits_are_squashed_into_zero_to_one():
    squashed = rerank.normalize([-3.0, 0.0, 5.0])
    assert all(0 < value < 1 for value in squashed)
    assert squashed == sorted(squashed) and squashed[1] == pytest.approx(0.5)
    assert rerank.normalize([0.1, 0.9]) == [0.1, 0.9]


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_http_scorer_batches_and_shares_one_deadline(monkeypatch):
    monkeypatch.setattr(rerank, "BATCH", 2)
    sent = []
    now = [0.0]

    def opener(request, timeout):
        body = json.loads(request.data)
        sent.append((request.full_url, body["documents"], timeout))
        now[0] += 10
        return _Response(json.dumps(
            {"results": [{"index": i, "relevance_score": float(i)} for i in range(len(body["documents"]))]}
        ).encode())

    config = rerank.RerankConfig(base_url="http://local:8012", timeout_s=25)
    scorer = rerank.http_scorer(config, opener=opener, clock=lambda: now[0])
    assert scorer("问题", ["一", "二", "三"]) == [0.0, 1.0, 0.0]
    assert [item[1] for item in sent] == [["一", "二"], ["三"]]
    assert sent[0][0] == "http://local:8012/rerank"
    # 第二批只等剩下的 15 秒；再来一批就超时。
    assert [item[2] for item in sent] == [25, 15]
    now[0] = 0.0
    sent.clear()
    with pytest.raises(rerank.RerankError) as caught:
        scorer("问题", ["一", "二", "三", "四", "五", "六", "七"])
    assert caught.value.kind == "timeout"


def test_http_errors_become_rerank_errors():
    def refused(request, timeout):
        raise urllib.error.URLError("connection refused")

    scorer = rerank.http_scorer(rerank.RerankConfig(base_url="http://local:8012"), opener=refused)
    with pytest.raises(rerank.RerankError) as caught:
        scorer("问题", ["一"])
    assert caught.value.kind == "unreachable"
    # 交给 for_deep 时整次重排退回原来的顺序。
    passages = _passages()
    found, report = rerank.rerank("问题", passages, scorer)
    assert [p.name for p in found] == ["甲", "乙", "丙", "丁"] and report.error == "unreachable"
