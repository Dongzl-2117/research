"""压成 8 位以前，先把每个线性层的输入摊平（SmoothQuant）：除进前面的归一化或前一层，乘回这一层，算出来的分不变。

    python tools/rerank_model/smooth.py 模型目录 样本.jsonl 输出目录

这个模型每一层都有几路特别大。整批只有一个比例，压成 8 位以后那几路占掉大半格子，别的都挤在几格里。670 段盲读过的原文，
分的高低差（标准差）是 1.9，压完平均差 0.45，先摊平再压差 0.16。样本是一行一个 {"question": …, "text": …}，
两三百对就够，看各路平常有多大。摊平以后还是特别大的几路记在 loud.json 里。要装 torch、transformers。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import torch
from transformers import AutoModelForSequenceClassification, AutoTokenizer

LONGEST = 256  # 和 rerank.LENGTH 一样长
AT_ONCE = 8
# 前馈层的第二个线性层（lands）走样最厉害，只压它的输入就差 0.32，别处加起来不到 0.1。摊得重一些，再把最大的几路
# 留成浮点。
EVEN, LANDS = 0.5, 0.65
LOUD = 8


def largest(model, batches) -> dict[tuple[int, str], torch.Tensor]:
    """每层四个线性层，输入的每一路最大到多少。"""
    top: dict[tuple[int, str], torch.Tensor] = {}
    hooks = []
    for number, layer in enumerate(model.model.layers):
        for name, linear in (
            ("asks", layer.attn.Wqkv), ("heard", layer.attn.Wo), ("lifts", layer.mlp.Wi), ("lands", layer.mlp.Wo),
        ):
            def keep(_module, inputs, _output, key=(number, name)):
                seen = inputs[0].detach().abs().flatten(0, -2).amax(0).float()
                top[key] = torch.maximum(top[key], seen) if key in top else seen
            hooks.append(linear.register_forward_hook(keep))
    with torch.no_grad():
        for batch in batches:
            model(**batch)
    for hook in hooks:
        hook.remove()
    return top


@torch.no_grad()
def smooth(model, top: dict[tuple[int, str], torch.Tensor]) -> None:
    hidden, inner = model.config.hidden_size, model.config.intermediate_size

    def scale(seen: torch.Tensor, weight: torch.Tensor, power: float = EVEN) -> torch.Tensor:
        ratio = seen.clamp(min=1e-4) ** power / weight.abs().amax(0).clamp(min=1e-4) ** (1 - power)
        return ratio / ratio.log().mean().exp()

    for number, layer in enumerate(model.model.layers):
        attention, mlp = layer.attn, layer.mlp
        if hasattr(layer.attn_norm, "weight"):
            by = scale(top[number, "asks"], attention.Wqkv.weight)
            layer.attn_norm.weight /= by
            attention.Wqkv.weight *= by
        by = scale(top[number, "heard"], attention.Wo.weight)
        attention.Wqkv.weight[2 * hidden : 3 * hidden] /= by[:, None]
        attention.Wo.weight *= by
        by = scale(top[number, "lifts"], mlp.Wi.weight)
        layer.mlp_norm.weight /= by
        mlp.Wi.weight *= by
        by = scale(top[number, "lands"], mlp.Wo.weight, LANDS)
        mlp.Wi.weight[inner : 2 * inner] /= by[:, None]
        mlp.Wo.weight *= by


def main() -> None:
    source, samples, out = sys.argv[1:4]
    words = AutoTokenizer.from_pretrained(source)
    model = AutoModelForSequenceClassification.from_pretrained(source, dtype=torch.float32).eval()
    pairs = [json.loads(line) for line in Path(samples).read_text(encoding="utf-8").splitlines() if line.strip()]
    batches = [
        words([one["question"] for one in part], [one["text"] for one in part], padding=True, truncation="only_second",
              max_length=LONGEST, return_tensors="pt")
        for part in (pairs[start : start + AT_ONCE] for start in range(0, len(pairs), AT_ONCE))
    ]
    with torch.no_grad():
        before = model(**batches[0]).logits
        smooth(model, largest(model, batches))
        print(f"{len(pairs)} 对，摊平前后的分最多差 {float((model(**batches[0]).logits - before).abs().max()):.4f}")
    model.save_pretrained(out)
    words.save_pretrained(out)
    # 摊平以后每层 lands 还是最大的那几路，build.py 把它们留成浮点。
    top = largest(model, batches)
    loud = [sorted(top[number, "lands"].topk(LOUD).indices.tolist()) for number in range(len(model.model.layers))]
    (Path(out) / "loud.json").write_text(json.dumps(loud), encoding="utf-8")


if __name__ == "__main__":
    main()
