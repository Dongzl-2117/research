"""量重排小模型在这台机器上算 40 段要几秒：几种精度、几种长度、层数全用和只用前 9 层。用法：bench.py 模型目录"""
import os, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build import build  # noqa: E402

HUB = "https://huggingface.co/Horizon-Labs/multilingual-reranker-small/resolve/main/"
TEXT = "一家公司能不能长期赚钱，要看它的成本比同行低多少，顾客为什么愿意反复来，对手想学又卡在哪一步。" \
       "仓库店把品种压到四千个，单品采购量就大，供应商愿意给最低的价格。"
folder = sys.argv[1]
os.makedirs(folder, exist_ok=True)
for name in ("config.json", "tokenizer.json", "model.safetensors"):
    if not os.path.exists(f"{folder}/{name}"):
        urllib.request.urlretrieve(HUB + name, f"{folder}/{name}")
tok = Tokenizer.from_file(folder + "/tokenizer.json")
tok.enable_padding(pad_id=0)
print("核", os.cpu_count(), [f for f in open("/proc/cpuinfo").read().split("Features")[-1].split()
                          if f in ("i8mm", "bf16", "asimddp", "sme", "sme2")], flush=True)
for layers, modes in ((22, ("q8", "nb8", "nb4", "fp32")), (9, ("q8",))):
    for mode in modes:
        path = f"{folder}/{layers}-{mode}.onnx"
        if not os.path.exists(path):
            build(folder, path, layers, mode)
        options = ort.SessionOptions()
        options.intra_op_num_threads = 1
        session = ort.InferenceSession(path, options)
        for length in (128, 200, 256):
            tok.enable_truncation(length, strategy="only_second")
            enc = tok.encode_batch([("开市客为什么赚钱", TEXT[i:] + TEXT * 12) for i in range(40)])
            ids = np.array([e.ids for e in enc], dtype=np.int64)
            mask = np.array([e.attention_mask for e in enc], dtype=np.int64)

            def one(k):
                return session.run(None, {"input_ids": ids[k:k + 2], "attention_mask": mask[k:k + 2]})

            took = []
            with ThreadPoolExecutor(4) as pool:
                list(pool.map(one, range(0, 40, 2)))
                for _ in range(3):
                    start = time.time()
                    list(pool.map(one, range(0, 40, 2)))
                    took.append(round(time.time() - start, 2))
            print(layers, "层", mode, "长", length, "40 段", took, "秒", flush=True)
