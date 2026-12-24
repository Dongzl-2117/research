"""重排：小模型把问题和一段原文放在一起读，给「这段答没答上」打分。

字面分看写没写这几个字，向量分看意思近不近，都没有把问题和原文放在一起读：问「为什么电商最后只剩几家」，写着
「只剩」「几家」的别的事也排得进前几条。检索先按老办法排好，网页摆出一页二十段，读者先看到的那几句交给这里读一遍，答得上、
讲出为什么的往前排（``web.search_pages._read_again``）。

模型是现成的小模型拿人工判过的分接着教的，跟着代码走（仓库最外面的 ``rerank_model/``：一张 int8 的 ONNX 图和一份词表），
在网站进程里用 CPU 算，不联网、不花钱。它从哪来、怎么教、怎么换，见 docs/retrieval.md「小模型再读一遍」。没装
onnxruntime、模型读不出来、机器正忙算不完，都返回 None，页面照原来的先后排，不报错。
"""

from __future__ import annotations

import hashlib
import heapq
import json
import logging
import os
import re
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor, wait
from pathlib import Path

from researchlib.config import existing_or_repo

logger = logging.getLogger(__name__)

FOLDER = "rerank_model"
# 问题加一段原文最多读这么多个词元（中文约一个半字一个）。读到 512 个分数不更准，慢一倍。
LENGTH = 256
# 一段最多拿这么多个字去切词：一张大表几千字，后面的反正读不到。
MOST_CHARS = 1600
# 几个线程各读各的，一次读两段：比一个会话开几个线程快一半（Mac mini 的虚拟机上量的）。
WORKERS = 4
AT_ONCE = 2
# 到这么多秒还没读完，这次就不重排。
DEADLINE_S = 1.0
CACHED = 20000
# 装好先读这两段：前一段答得上，后一段不相干，分至少差这么多（平常差 14 分）。拉不开就是这台机器上算不对：
# 8 位的乘法在没有 VNNI 指令的 x86 机器上会溢出（tools/rerank_model/build.py 的 WIDEST），不报错，分全乱。
TRIAL = (
    "仓储会员店为什么赚钱",
    "货按接近成本的价钱卖，利润几乎全在会员费里，便宜又让人愿意续费，店越滚越大。",
    "周末带孩子去爬山，路上堵了两个小时，山顶风很大，下山吃了一碗面。",
)
APART = 5.0

_BOS, _EOS, _PAD, _UNKNOWN = 2, 1, 0, 3
_BREAKS = re.compile(r"(\n{1,31}|\t{2,31})")

Marks = Callable[[], "list[float] | None"]
Scorer = Callable[[str, Sequence[str]], Marks]


class Tokens:
    """切词：相邻两截拼起来在词表里就能并，排在前面的词先并，一样前的先并左边的（SentencePiece 的 BPE）。

    切出来和模型自带的 tokenizers 库一样（库里 9 万多段原文比过），省得为它装十来个包。
    """

    def __init__(self, words: Sequence[str]) -> None:
        self.rank = {word: place for place, word in enumerate(words)}
        self.bytes = [self.rank.get(f"<0x{value:02X}>", _UNKNOWN) for value in range(256)]

    def _word(self, word: str) -> list[int]:
        rank = self.rank.get
        pieces = list(word)
        count = len(pieces)
        before = list(range(-1, count - 1))
        after = list(range(1, count + 1))
        pairs = []
        for place in range(count - 1):
            found = rank(pieces[place] + pieces[place + 1])
            if found is not None:
                pairs.append((found, place, 2))
        heapq.heapify(pairs)
        while pairs:
            found, place, size = heapq.heappop(pairs)
            piece, following = pieces[place], after[place]
            if not piece or following >= count:
                continue
            joined = piece + pieces[following]
            if len(joined) != size or rank(joined) != found:
                continue  # 其中一截已经和别的并掉了
            pieces[place], pieces[following] = joined, ""
            following = after[place] = after[following]
            if following < count:
                before[following] = place
                found = rank(joined + pieces[following])
                if found is not None:
                    heapq.heappush(pairs, (found, place, size + len(pieces[following])))
            previous = before[place]
            if previous >= 0:
                found = rank(pieces[previous] + joined)
                if found is not None:
                    heapq.heappush(pairs, (found, previous, len(pieces[previous]) + size))
        out: list[int] = []
        for piece in pieces:
            if piece:
                found = rank(piece)
                if found is None:  # 词表里没有的字，按字节写
                    out.extend(self.bytes[value] for value in piece.encode("utf-8", "replace"))
                else:
                    out.append(found)
        return out

    def encode(self, text: str) -> list[int]:
        out: list[int] = []
        for part in _BREAKS.split(text):  # 换行、几个连着的制表符自成一个词，前后各自从头切
            if not part:
                continue
            if part[0] in "\n\t" and part in self.rank:
                out.append(self.rank[part])
                continue
            part = part.replace(" ", "▁")
            if part[0] != "▁":
                part = "▁" + part
            start = 0
            while start < len(part):
                end = part.find("▁", start + 1)
                end = len(part) if end < 0 else end
                out.extend(self._word(part[start:end]))
                start = end
        return out


class Reader:
    """一个装好的模型。几个线程共用一个会话，各算各的，算的时候不占 GIL。"""

    def __init__(self, folder: Path) -> None:
        import numpy
        import onnxruntime

        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = 1
        options.inter_op_num_threads = 1
        self._numpy = numpy
        self._session = onnxruntime.InferenceSession(
            str(folder / "model.onnx"), options, providers=["CPUExecutionProvider"])
        self._tokens = Tokens(json.loads((folder / "tokens.json").read_text(encoding="utf-8")))
        self._pool = ThreadPoolExecutor(min(WORKERS, os.cpu_count() or 1), thread_name_prefix="rerank")
        self._known: OrderedDict[bytes, float] = OrderedDict()
        self._lock = threading.Lock()
        asked = self._asked(TRIAL[0])
        answers, aside = self._read([self._beside(asked, text) for text in TRIAL[1:]])
        if answers - aside < APART:
            raise ValueError(f"在这台机器上算不对：答得上的 {answers:.1f} 分，不相干的 {aside:.1f} 分")

    def _asked(self, question: str) -> list[int]:
        return [_BOS, *self._tokens.encode(question)[: LENGTH // 2], _EOS]

    def _beside(self, asked: list[int], text: str) -> list[int]:
        """问题后面接上这段原文。"""
        return [*asked, *self._tokens.encode(text[:MOST_CHARS])[: LENGTH - len(asked) - 1], _EOS]

    def _read(self, group: list[list[int]]) -> list[float]:
        numpy = self._numpy
        longest = max(len(ids) for ids in group)
        ids = numpy.full((len(group), longest), _PAD, dtype=numpy.int64)
        mask = numpy.zeros((len(group), longest), dtype=numpy.int64)
        for row, one in enumerate(group):
            ids[row, : len(one)] = one
            mask[row, : len(one)] = 1
        return self._session.run(None, {"input_ids": ids, "attention_mask": mask})[0][:, 0].tolist()

    def __call__(self, question: str, passages: Sequence[str]) -> Marks:
        """马上开始读，返回等它读完的函数：读的时候调用的人可以先去做别的。"""
        started = time.monotonic()
        keys = [hashlib.md5(f"{question}\0{text}".encode("utf-8", "replace")).digest() for text in passages]
        with self._lock:
            known = {key: self._known[key] for key in keys if key in self._known}
        texts = {key: text for key, text in zip(keys, passages, strict=True) if key not in known}
        asked = self._asked(question) if texts else []
        written = {key: self._beside(asked, text) for key, text in texts.items()}
        # 长的先读，几个线程差不多同时读完；长短相近的放一起，少补空位。
        order = sorted(written, key=lambda key: -len(written[key]))
        running = {
            self._pool.submit(self._read, [written[key] for key in group]): group
            for group in (order[start : start + AT_ONCE] for start in range(0, len(order), AT_ONCE))
        }

        def read() -> list[float] | None:
            done, late = wait(running, timeout=max(0.0, started + DEADLINE_S - time.monotonic()))
            for future in late:
                future.cancel()
            fresh = {
                key: mark for future in done for key, mark in zip(running[future], future.result(), strict=True)
            }
            with self._lock:
                self._known.update(fresh)
                while len(self._known) > CACHED:
                    self._known.popitem(last=False)
            if late:
                logger.warning("重排：%s 秒没读完 %s 段，这次照原来的先后", DEADLINE_S, len(written))
                return None
            return [known[key] if key in known else fresh[key] for key in keys]

        return read


class _State:
    def __init__(self) -> None:
        self.scorer: Scorer | None = None
        self.tried = False
        self.lock = threading.Lock()


_state = _State()


def use_scorer(scorer: Scorer | None) -> None:
    """测试用：换一个打分的函数；None 是不重排。"""
    with _state.lock:
        _state.scorer, _state.tried = scorer, True


def load() -> Scorer | None:
    """装好的模型，头一次用时装（几百毫秒，网站启动时在后台先装）。装不上只试一次、记一行日志。"""
    with _state.lock:
        if not _state.tried:
            _state.tried = True
            try:
                _state.scorer = Reader(existing_or_repo(f"{FOLDER}/model.onnx").parent)
            except Exception as exc:  # 重排是锦上添花：缺包、文件坏了，搜索都要照常出结果
                logger.warning("重排的模型装不上，检索照原来的先后排：%s", exc)
        return _state.scorer


def begin(question: str, passages: Sequence[str]) -> Marks:
    """开始读，返回等它读完的函数：每段答没答上，越大越答得上，同一个问题里才能比；读不了是 None。"""
    scorer = load() if passages else None
    if scorer is None:
        return lambda: None

    def careful(step: Callable[[], object]):
        try:
            return step()
        except Exception as exc:
            logger.warning("重排没算成，检索照原来的先后排：%s", exc)
            return None

    reading = careful(lambda: scorer(question, passages))
    return (lambda: careful(reading)) if reading is not None else (lambda: None)
