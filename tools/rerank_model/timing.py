"""重排小模型读一段要多久、时间花在哪几种算子上。只算数，不连库，几秒钟：

    python tools/rerank_model/timing.py [rerank_model/model.onnx]

随便编的词元，长度从 64 到 256（rerank.LENGTH）；再看几个线程一起读 24 段要多久。
"""

import collections
import json
import os
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import onnxruntime

MODEL = sys.argv[1] if len(sys.argv) > 1 else str(Path(__file__).resolve().parents[2] / "rerank_model/model.onnx")


def session(profiled: bool = False) -> onnxruntime.InferenceSession:
    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = options.inter_op_num_threads = 1
    options.enable_profiling, options.profile_file_prefix = profiled, "/tmp/rerank"
    return onnxruntime.InferenceSession(MODEL, options, providers=["CPUExecutionProvider"])


def passage(size: int) -> dict[str, np.ndarray]:
    ids = np.random.default_rng(size).integers(4, 30000, (1, size))
    return {"input_ids": ids, "attention_mask": np.ones((1, size), np.int64)}


def took(step) -> float:
    began = time.perf_counter()
    step()
    return (time.perf_counter() - began) * 1000


def main() -> None:
    chip = [line for line in Path("/proc/cpuinfo").read_text().split("\n") if line.startswith(("Features", "flags"))]
    wanted = {"asimddp", "i8mm", "bf16", "fphp", "asimdhp", "sme", "avx512_vnni", "amx_int8"}
    print(f"onnxruntime {onnxruntime.__version__}，{os.cpu_count()} 个核，忙着 {os.getloadavg()[0]:.1f} 个，",
          *sorted(wanted.intersection(chip[0].split())) if chip else "")
    plain = session()
    for size in (64, 128, 192, 256):
        plain.run(None, fed := passage(size))
        each = [took(lambda fed=fed: plain.run(None, fed)) for _ in range(11)]
        print(f"{size} 个词元：{statistics.median(each):.1f} 毫秒，最快 {min(each):.1f}")
    for workers in (1, 2, 3, 4, 6):
        with ThreadPoolExecutor(workers) as pool:
            whole = took(lambda: list(pool.map(lambda _: plain.run(None, fed), range(24))))  # noqa: B023
        print(f"{workers} 个线程读 24 段：{whole:.0f} 毫秒")
    traced = session(profiled=True)
    for _ in range(10):
        traced.run(None, fed)
    spent, times = collections.Counter(), collections.Counter()
    for event in json.loads(Path(traced.end_profiling()).read_text()):
        if event.get("cat") == "Node" and event["name"].endswith("kernel_time"):
            spent[event["args"]["op_name"]] += event["dur"] / 1e4
            times[event["args"]["op_name"]] += 1
    for name, ms in spent.most_common(10):
        print(f"{ms:8.2f} 毫秒 {times[name] // 10:4d} 次  {name}")


if __name__ == "__main__":
    main()
