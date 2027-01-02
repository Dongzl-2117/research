"""把重排小模型写成网站用的两个文件：一张紧凑的 ONNX 图（权重 int8）和一份精简的词表。

    python tools/rerank_model/build.py 模型目录 正文.jsonl 输出目录
    python tools/rerank_model/build.py 模型目录 rerank_model/tokens.json 输出目录

模型目录是 transformers 存的那样（config.json、model.safetensors、tokenizer.json），先过一遍 smooth.py；只认 ModernBERT
带一个分数的那种。官方导出的图里旋转位置、激活都是几十个小算子拼的；这里用 onnxruntime 自带的合并算子，同一套权重快
一倍，浮点算出来的分和原来差不到百分之三。也有合并的反而慢的，LayerNormalization、注意力自己拆开写（哪种写法多快用
operators.py 在 Mac mini 上量）。要装 numpy、onnx，数词时还要 tokenizers。

25 万个词的词表里，库里的原文只用到三万来个。正文是一行一个 {"text": …}，库里每一段一行，数出每个词几段里有；
给的是上一次的 tokens.json，就照那一份留。没留下的词照样读得了，切成更短的几截。
"""

from __future__ import annotations

import json
import struct
import sys
from collections import Counter
from collections.abc import Sequence
from pathlib import Path

import numpy as np
import onnx
from onnx import TensorProto, helper, numpy_helper

MS = "com.microsoft"  # onnxruntime 自带的合并算子在这个名下
LONGEST = 256  # 和 rerank.LENGTH 一样长，更长的读不了
FAR = np.float32(-1e9)
# 权重只用到 ±64。没有 VNNI 指令的 x86 机器把两个乘积先加在 16 位里（255 × 127 × 2 装不下，255 × 64 × 2 装得下），
# 用满 ±127 会溢出：同一段在那种机器上算出 13.6 分，别的机器上是 5.1 分。
WIDEST = 64
# 少于这么多段用到的词不留。
SEEN_LEAST = 3
DTYPES = {"F32": np.float32, "F16": np.float16}


def weights(path: Path) -> dict[str, np.ndarray]:
    """safetensors：8 字节写头有多长，接着是 JSON 的头，再是数据。"""
    data = path.read_bytes()
    size = struct.unpack("<Q", data[:8])[0]
    head = json.loads(data[8 : 8 + size])
    out = {}
    for name, spec in head.items():
        if name != "__metadata__":
            start, end = (8 + size + offset for offset in spec["data_offsets"])
            out[name] = np.frombuffer(data[start:end], DTYPES[spec["dtype"]]).reshape(spec["shape"]).astype(np.float32)
    return out


def _common(word: str) -> bool:
    """国标字表里的单字、标点、字母：眼下库里没有，以后的文章里也会有。"""
    try:
        return len(word) == 1 and bool(word.encode("gb2312"))
    except UnicodeEncodeError:
        return False


def seen_words(path: Path, texts: Path) -> set[str]:
    """正文里够多段用到的词；给的是词表，就是那一份里的。"""
    if texts.suffix == ".json":
        return set(json.loads(texts.read_text(encoding="utf-8")))
    from tokenizers import Tokenizer

    cut, used = Tokenizer.from_file(str(path)), Counter()
    cut.no_truncation()  # 存下来的切词器带着截断的设置，只给一截字会报错
    with texts.open(encoding="utf-8") as lines:
        for line in lines:
            used.update(set(cut.encode(json.loads(line)["text"], add_special_tokens=False).tokens))
    return {word for word, many in used.items() if many >= SEEN_LEAST}


def kept_words(tokenizer: dict, seen: set[str]) -> list[int]:
    """留下哪些词（原来的编号，从小到大）：编号就是谁先并的次序，不能打乱。"""
    vocab = tokenizer["model"]["vocab"]
    kept = {number for word, number in vocab.items() if word in seen or _common(word)}
    kept |= {number for word, number in vocab.items() if word.startswith("<0x") and word.endswith(">")}
    # 开头结尾、补空位、不认识，和一到几十个连着的换行。
    kept |= {token["id"] for token in tokenizer["added_tokens"] if token["id"] < 4 or not token["content"].strip("\n")}
    return sorted(kept)


class Graph:
    def __init__(self) -> None:
        self.nodes: list = []
        self.constants: list = []

    def constant(self, value) -> str:
        name = f"c{len(self.constants)}"
        self.constants.append(numpy_helper.from_array(np.asarray(value), name))
        return name

    def add(self, kind: str, inputs: list[str], *, outputs: int = 1, domain: str = "", **attributes):
        names = [f"{kind}_{len(self.nodes)}_{number}" for number in range(outputs)]
        self.nodes.append(helper.make_node(kind, inputs, names, domain=domain, **attributes))
        return names[0] if outputs == 1 else names

    def linear(self, value: str, weight: np.ndarray, loud: Sequence[int] = ()) -> str:
        """weight 是 [出, 入]。每个输出一个比例存成 int8，输入在算的时候按这一段的大小量化。

        loud 是输入里特别大的几路（smooth.py 的 loud.json）：一段只有一个比例，它们在里头，别的路就挤在几格里。
        这几路另外照浮点算，再加回来。
        """
        columns, apart = weight.T, ""
        if len(loud):
            apart = self.add("MatMul", [
                self.add("Gather", [value, self.constant(np.asarray(loud, np.int64))], axis=2),
                self.constant(columns[loud])])
            quiet = np.ones(len(columns), np.float32)
            quiet[loud] = 0
            value, columns = self.add("Mul", [value, self.constant(quiet)]), columns * quiet[:, None]
        scale = np.maximum(np.abs(columns).max(0), 1e-9) / WIDEST
        rounded = np.round(columns / scale).astype(np.int8)
        zero = np.zeros(columns.shape[1], np.int8)
        told = self.add("DynamicQuantizeMatMul", [
            value, self.constant(rounded), self.constant(scale.astype(np.float32)), self.constant(zero)], domain=MS)
        return self.add("Add", [told, apart]) if apart else told

    def norm(self, value: str, weight: np.ndarray, epsilon: float) -> str:
        """拆成加减乘除：自带的 LayerNormalization 一个数一个数地加，在 ARM 上慢六倍。"""
        apart = self.add("Sub", [value, self.add("ReduceMean", [value], axes=[-1])])
        spread = self.add("ReduceMean", [self.add("Mul", [apart, apart])], axes=[-1])
        spread = self.add("Sqrt", [self.add("Add", [spread, self.constant(np.float32(epsilon))])])
        return self.add("Mul", [self.add("Div", [apart, spread]), self.constant(weight)])

    def attention(self, asks: str, answers: str, says: str, mask: str, heads: int, size: int) -> str:
        """拆开写的多头注意力：问和答相乘按 8 位算，比浮点快三倍，分离全精度的一样近。

        softmax 出来的再乘一次还用浮点：大半是 1/256 上下的小数，8 位分不开。
        """
        def heard(value: str, order: list[int]) -> str:
            return self.add("Transpose", [
                self.add("Reshape", [value, self.constant([0, -1, heads, size])])], perm=order)

        ask, ask_scale, ask_zero = self.add("DynamicQuantizeLinear", [heard(asks, [0, 2, 1, 3])], outputs=3)
        answer, answer_scale, answer_zero = self.add("DynamicQuantizeLinear", [heard(answers, [0, 2, 3, 1])], outputs=3)
        ask_scale = self.add("Mul", [ask_scale, self.constant(np.float32(size**-0.5))])
        near = self.add("MatMulIntegerToFloat", [
            ask, answer, ask_scale, answer_scale, ask_zero, answer_zero], domain=MS)
        near = self.add("Softmax", [self.add("Add", [near, mask])], axis=-1)
        told = self.add("Transpose", [self.add("MatMul", [near, heard(says, [0, 2, 1, 3])])], perm=[0, 2, 1, 3])
        return self.add("Reshape", [told, self.constant([0, -1, heads * size])])


def _masks(graph: Graph, mask: str, side: str, near: int) -> tuple[str, str]:
    """两种遮罩：补的空位谁都不看；滑窗层另外只看左右 near 个。"""
    far = graph.add("Mul", [
        graph.add("Sub", [graph.constant(np.float32(1)), graph.add("Unsqueeze", [mask, graph.constant([1, 2])])]),
        graph.constant(FAR)])
    place = np.arange(LONGEST)
    window = np.where(np.abs(place[:, None] - place[None]) <= near, 0, FAR).astype(np.float32)[None, None]
    size = graph.add("Concat", [graph.add("Unsqueeze", [side, graph.constant([0])])] * 2, axis=0)

    def cut(whole: np.ndarray) -> str:
        return graph.add("Slice", [
            graph.constant(whole), graph.constant([0, 0]), size, graph.constant([2, 3])])

    return graph.add("Add", [cut(np.zeros_like(window)), far]), graph.add("Add", [cut(window), far])


def model(config: dict, weight: dict[str, np.ndarray], kept: list[int], loud: list[list[int]]) -> onnx.ModelProto:
    graph = Graph()
    hidden, heads, inner = config["hidden_size"], config["num_attention_heads"], config["intermediate_size"]
    epsilon = config["norm_eps"]
    ids, given = "input_ids", "attention_mask"

    table = weight["model.embeddings.tok_embeddings.weight"][kept]
    scale = np.maximum(np.abs(table).max(1, keepdims=True), 1e-9) / 127
    value = graph.add("Mul", [
        graph.add("Cast", [
            graph.add("Gather", [graph.constant(np.round(table / scale).astype(np.int8)), ids])], to=TensorProto.FLOAT),
        graph.add("Gather", [graph.constant(scale.astype(np.float32)), ids])])
    value = graph.norm(value, weight["model.embeddings.norm.weight"], epsilon)

    shape = graph.add("Shape", [ids])
    side = graph.add("Gather", [shape, graph.constant(np.int64(1))], axis=0)
    mask = graph.add("Cast", [given], to=TensorProto.FLOAT)
    everywhere, nearby = _masks(graph, mask, side, config["local_attention"] // 2)
    size = hidden // heads
    turns = np.outer(np.arange(LONGEST), 1 / (
        config["rope_parameters"]["full_attention"]["rope_theta"] ** (np.arange(0, size, 2) / size)))
    cosine, sine = (graph.constant(turn(turns).astype(np.float32)) for turn in (np.cos, np.sin))
    places = graph.add("Range", [graph.constant(np.int64(0)), side, graph.constant(np.int64(1))])
    places = graph.add("Expand", [graph.add("Unsqueeze", [places, graph.constant([0])]), shape])

    def turned(part: str) -> str:
        return graph.add("RotaryEmbedding", [part, places, cosine, sine], domain=MS, num_heads=heads, interleaved=0)

    thirds, halves = graph.constant([hidden] * 3), graph.constant([inner] * 2)
    for layer in range(config["num_hidden_layers"]):
        name = f"model.layers.{layer}."
        read = value if layer == 0 else graph.norm(value, weight[name + "attn_norm.weight"], epsilon)
        asks, answers, says = graph.add(
            "Split", [graph.linear(read, weight[name + "attn.Wqkv.weight"]), thirds], outputs=3, axis=-1)
        seen = everywhere if config["layer_types"][layer] == "full_attention" else nearby
        heard = graph.attention(turned(asks), turned(answers), says, seen, heads, size)
        value = graph.add("Add", [value, graph.linear(heard, weight[name + "attn.Wo.weight"])])
        read = graph.norm(value, weight[name + "mlp_norm.weight"], epsilon)
        lifted, gate = graph.add(
            "Split", [graph.linear(read, weight[name + "mlp.Wi.weight"]), halves], outputs=2, axis=-1)
        lifted = graph.add("Mul", [graph.add("FastGelu", [lifted], domain=MS), gate])
        value = graph.add("Add", [value, graph.linear(lifted, weight[name + "mlp.Wo.weight"], loud[layer])])
    value = graph.norm(value, weight["model.final_norm.weight"], epsilon)

    along = graph.constant([1])
    counted = graph.add("Mul", [value, graph.add("Unsqueeze", [mask, graph.constant([2])])])
    whole = graph.add("Div", [
        graph.add("ReduceSum", [counted, along], keepdims=0), graph.add("ReduceSum", [mask, along], keepdims=1)])
    whole = graph.add("FastGelu", [
        graph.add("MatMul", [whole, graph.constant(weight["head.dense.weight"].T)])], domain=MS)
    whole = graph.norm(whole, weight["head.norm.weight"], epsilon)
    graph.nodes.append(helper.make_node("Gemm", [
        whole, graph.constant(weight["classifier.weight"]), graph.constant(weight["classifier.bias"])],
        ["logits"], transB=1))
    made = helper.make_model(
        helper.make_graph(
            graph.nodes, "rerank",
            [helper.make_tensor_value_info(name, TensorProto.INT64, ["passages", "tokens"]) for name in (ids, given)],
            [helper.make_tensor_value_info("logits", TensorProto.FLOAT, ["passages", 1])], graph.constants),
        opset_imports=[helper.make_opsetid("", 17), helper.make_opsetid(MS, 1)])
    made.ir_version = 9
    return made


def main() -> None:
    source, texts, out = (Path(argument) for argument in sys.argv[1:4])
    tokenizer = json.loads((source / "tokenizer.json").read_text(encoding="utf-8"))
    kept = kept_words(tokenizer, seen_words(source / "tokenizer.json", texts))
    names = {number: word for word, number in tokenizer["model"]["vocab"].items()}
    names |= {token["id"]: token["content"] for token in tokenizer["added_tokens"]}
    out.mkdir(parents=True, exist_ok=True)
    config, loud = (json.loads((source / name).read_text(encoding="utf-8")) for name in ("config.json", "loud.json"))
    onnx.save(model(config, weights(source / "model.safetensors"), kept, loud), out / "model.onnx")
    words = json.dumps([names[number] for number in kept], ensure_ascii=False)
    (out / "tokens.json").write_text(words, encoding="utf-8")
    print(f"{len(kept)} 个词，{(out / 'model.onnx').stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
