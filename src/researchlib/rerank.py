"""问库全读（purpose="deep"）的段落重排：交叉编码器给（问题，段落）打相关分，和原来的分加权，再挑 240 段。

默认关着。要同时设 ``RERANK_DEEP=1`` 和 ``RERANK_BASE_URL`` 才开，只用在问库全读：检索页、段落接口、快答、
「相关原文」列表都不走这里（检索页中位 0.3 秒，交叉编码器给几百段打分要几十秒，只有全读等得起）。

打分服务走 Jina、Cohere 兼容的 ``POST {RERANK_BASE_URL}/rerank``：请求 ``{"model", "query", "documents"}``，
返回 ``{"results": [{"index", "relevance_score"}]}``（llama.cpp ``llama-server --reranking``、Infinity、vLLM 都是
这个格式）；Hugging Face TEI 返回的 ``[{"index", "score"}]`` 也认。模型默认 bge-reranker-v2-m3，和离线评测
（docs/retrieval.md「按意思排序」）用的是同一个。分数不在 0～1 之间（服务交回的是 logit）就过一遍 sigmoid。

出任何错（没配、连不上、超时、状态码不对、条数或编号对不上、分数不是数）都退回原来的顺序和分数，日志记一行，
问库照常往下走。这里不放模块级的可变状态：网站和问库后台在多个线程里同时跑。
"""

from __future__ import annotations

import http.client
import json
import logging
import math
import os
import statistics
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

logger = logging.getLogger("researchlib.rerank")

# 给几段打分：原来分数最高的这么多段。全读交给模型 240 段，多送一些，让重排能把后面的好段落换进来。
DEFAULT_TOP_N = 400
# 新分 = 原分 ×（1 − 权重）+ 相关分 × 权重（原分按这批里的最高分归一）。交叉编码器偏字面（讲网络效应却没写
# 这四个字的段落只给 0.21），所以不整个换成它的分，留一半给原来的融合分（意思、信息量、机制、公司锚定都在里面）。
DEFAULT_WEIGHT = 0.5
# 整次重排（全部分批请求加起来）最多等这么久，过了就退回原来的顺序。
DEFAULT_TIMEOUT_S = 120.0
# 一次请求送几段。llama-server 一批太大时会按上下文切；耗时主要看总段数，和分几次请求关系不大。
BATCH = 32
# 每段最多送这么多字。bge-reranker-v2-m3 训练时最长 1024 个 token，中文约一字一 token，长段落尾巴截掉。
MAX_DOC_CHARS = 1500

Scorer = Callable[[str, list[str]], list[float]]


class RerankError(Exception):
    """打分服务出错。kind 是给日志和 stats 看的短词，不带地址和原文。"""

    def __init__(self, kind: str, detail: str = "") -> None:
        super().__init__(f"{kind}: {detail}" if detail else kind)
        self.kind = kind


@dataclass(frozen=True)
class RerankConfig:
    base_url: str
    model: str = "bge-reranker-v2-m3"
    api_key: str = ""
    top_n: int = DEFAULT_TOP_N
    weight: float = DEFAULT_WEIGHT
    timeout_s: float = DEFAULT_TIMEOUT_S


@dataclass
class RerankReport:
    """记进 llm_answers.stats.rerank：开没开、打了几段、花了几秒、出错时是哪一类错。"""

    status: str = "off"  # off | skipped | ok | error
    scored: int = 0
    seconds: float = 0.0
    error: str = ""
    moved: int = 0  # 重排前后前 240 段里换了几段，只在 status=ok 时有意义

    def as_json(self) -> dict:
        data = {"status": self.status, "scored": self.scored, "seconds": round(self.seconds, 2)}
        if self.error:
            data["error"] = self.error
        if self.status == "ok":
            data["moved"] = self.moved
        return data


def _number(environ: Mapping[str, str], name: str, default: float, low: float, high: float) -> float:
    raw = (environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        logger.warning("%s=%r 不是数，用默认值 %s", name, raw, default)
        return default
    if not math.isfinite(value) or not low <= value <= high:
        logger.warning("%s=%r 不在 %s～%s 之间，用默认值 %s", name, raw, low, high, default)
        return default
    return value


def config_from_env(environ: Mapping[str, str] | None = None) -> RerankConfig | None:
    """没开就是 None。开关和地址缺一个都不开：只设了开关没给地址时记一行警告。"""
    environ = os.environ if environ is None else environ
    if (environ.get("RERANK_DEEP") or "").strip().lower() not in {"1", "true", "yes", "on"}:
        return None
    base = (environ.get("RERANK_BASE_URL") or "").strip().rstrip("/")
    if not base:
        logger.warning("RERANK_DEEP 开着但没设 RERANK_BASE_URL，问库全读不重排")
        return None
    return RerankConfig(
        base_url=base,
        model=(environ.get("RERANK_MODEL") or "").strip() or "bge-reranker-v2-m3",
        api_key=(environ.get("RERANK_API_KEY") or "").strip(),
        top_n=int(_number(environ, "RERANK_TOP_N", DEFAULT_TOP_N, 1, 2000)),
        weight=_number(environ, "RERANK_WEIGHT", DEFAULT_WEIGHT, 0.0, 1.0),
        timeout_s=_number(environ, "RERANK_TIMEOUT_S", DEFAULT_TIMEOUT_S, 1.0, 1800.0),
    )


def parse_scores(data, count: int) -> list[float]:
    """服务交回的分按送去的顺序排好。条数、编号（每段正好一次）、分数有一样不对就报错，不猜。"""
    items = data.get("results") if isinstance(data, dict) else data
    if not isinstance(items, list) or len(items) != count:
        raise RerankError("bad_response", "条数不对")
    scores: list[float | None] = [None] * count
    for item in items:
        if not isinstance(item, dict):
            raise RerankError("bad_response", "格式不对")
        index = item.get("index")
        value = item.get("relevance_score", item.get("score"))
        if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < count or scores[index] is not None:
            raise RerankError("bad_response", "编号不对")
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise RerankError("bad_response", "分数不是数")
        scores[index] = float(value)
    return [float(value) for value in scores]


def normalize(scores: list[float]) -> list[float]:
    """llama-server 交回 logit，TEI、Infinity 交回 sigmoid 以后的 0～1。有一个不在 0～1 就整批过 sigmoid。"""
    if all(0.0 <= value <= 1.0 for value in scores):
        return scores
    return [1.0 / (1.0 + math.exp(-max(-60.0, min(60.0, value)))) for value in scores]


def http_scorer(config: RerankConfig, *, opener=urllib.request.urlopen, clock=time.monotonic) -> Scorer:
    """按 BATCH 段一批送；全部批次共用 timeout_s 的期限，每批只等剩下的时间。"""

    def score(question: str, documents: list[str]) -> list[float]:
        deadline = clock() + config.timeout_s
        found: list[float] = []
        headers = {"Content-Type": "application/json"}
        if config.api_key:
            headers["Authorization"] = f"Bearer {config.api_key}"
        for start in range(0, len(documents), BATCH):
            batch = documents[start : start + BATCH]
            left = deadline - clock()
            if left <= 0:
                raise RerankError("timeout")
            body = json.dumps(
                {"model": config.model, "query": question, "documents": batch, "top_n": len(batch)},
                ensure_ascii=False,
            ).encode()
            request = urllib.request.Request(config.base_url + "/rerank", data=body, headers=headers, method="POST")
            try:
                with opener(request, timeout=left) as response:
                    data = json.loads(response.read().decode())
            except TimeoutError as exc:
                raise RerankError("timeout") from exc
            except urllib.error.HTTPError as exc:
                raise RerankError("http_error", str(exc.code)) from exc
            except (urllib.error.URLError, OSError, http.client.HTTPException) as exc:
                raise RerankError("unreachable", type(exc).__name__) from exc
            except ValueError as exc:
                raise RerankError("bad_response", "不是 JSON") from exc
            found.extend(parse_scores(data, len(batch)))
        return found

    return score


def _document(passage) -> str:
    return " ".join((passage.body or "").split())[:MAX_DOC_CHARS]


def rerank(
    question: str,
    passages: Sequence,
    scorer: Scorer,
    *,
    top_n: int = DEFAULT_TOP_N,
    weight: float = DEFAULT_WEIGHT,
    keep: int | None = None,
    clock=time.monotonic,
) -> tuple[list, RerankReport]:
    """passages 是打过分的段落（有 score、body），返回按新分排好的列表和报告。

    只给原分最高的 top_n 段打分：新分 = 最高原分 ×（（1 − weight）× 原分 / 最高原分 + weight × 相关分）。
    没送去打分的段落（排在 top_n 以后的、原分是 0 的）乘（1 − weight + weight × 这批相关分的中位数）：不当成不相关，
    也不当成很相关，原分是 0 的仍是 0，原来排在后面的段落仍大致在后面。
    出错时原样返回（同一批对象、原来的顺序和分数），报告里 status=error。
    keep：只用来数前 keep 段换了几段（问库全读是 240）。
    """
    report = RerankReport(status="skipped")
    ranked = sorted(passages, key=lambda p: p.score, reverse=True)
    head = [p for p in ranked[:top_n] if p.score > 0]
    if len(head) < 2:
        return list(passages), report
    started = clock()
    try:
        raw = scorer(question, [_document(p) for p in head])
        if len(raw) != len(head):
            raise RerankError("bad_response", "条数不对")
        relevance = normalize([float(value) for value in raw])
        if not all(math.isfinite(value) for value in relevance):
            raise RerankError("bad_response", "分数不是数")
    except RerankError as exc:
        report.status, report.error, report.seconds = "error", exc.kind, clock() - started
        logger.warning("问库全读重排没成，按原来的顺序：%s", exc.kind)
        return list(passages), report
    except Exception as exc:  # 打分服务的任何意外都不能拖垮问库
        report.status, report.error, report.seconds = "error", type(exc).__name__, clock() - started
        logger.warning("问库全读重排出错，按原来的顺序：%s", type(exc).__name__)
        return list(passages), report
    top = head[0].score
    before = {id(p) for p in ranked[: keep or len(ranked)]}
    tail_factor = (1 - weight) + weight * statistics.median(relevance)
    by_passage = {id(p): rel for p, rel in zip(head, relevance, strict=True)}
    for passage in ranked:
        rel = by_passage.get(id(passage))
        if rel is None:
            passage.score *= tail_factor
        else:
            passage.score = top * ((1 - weight) * passage.score / top + weight * rel)
    ranked.sort(key=lambda p: p.score, reverse=True)
    report.status, report.scored, report.seconds = "ok", len(head), clock() - started
    if keep:
        report.moved = sum(1 for p in ranked[:keep] if id(p) not in before)
    return ranked, report


def for_deep(
    question: str, passages: list, *, keep: int, environ: Mapping[str, str] | None = None,
    scorer: Scorer | None = None,
) -> tuple[list, RerankReport]:
    """retrieve(purpose="deep") 调这里。没开时原样返回，报告 status=off，不碰打分服务。"""
    config = config_from_env(environ)
    if config is None:
        return passages, RerankReport()
    return rerank(
        question, passages, scorer or http_scorer(config), top_n=config.top_n, weight=config.weight, keep=keep,
    )
