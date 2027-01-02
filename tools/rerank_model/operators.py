"""重排小模型的图换几种写法各要多久：改 build.py 怎么写这张图以前，先在要跑它的那台机器上量。

    pip install --target /tmp/onnxlib onnx && PYTHONPATH=/tmp/onnxlib python tools/rerank_model/operators.py [模型目录]

只算数，不连库、不写文件。先单个算子，再整张图：换了写法以后读一段要多久，和原来的分差多少。
"""

import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import onnx
import onnxruntime as ort
from onnx import helper
from onnx import numpy_helper as arrays

MS = "com.microsoft"
FAST = "mlas.enable_gemm_fastmath_arm64_bfloat16"
RNG = np.random.default_rng(0)
node = helper.make_node


def session(model: bytes, fast: bool = False) -> ort.InferenceSession:
    options = ort.SessionOptions()
    options.intra_op_num_threads = 1
    options.log_severity_level = 3
    if fast:
        options.add_session_config_entry(FAST, "1")
    return ort.InferenceSession(model, options, providers=["CPUExecutionProvider"])


def one(name: str, nodes: list, constants: dict, feeds: dict, fast: bool = False) -> None:
    try:
        graph = helper.make_graph(
            nodes, "g",
            [helper.make_tensor_value_info(key, arrays.from_array(value).data_type, value.shape)
             for key, value in feeds.items()],
            [helper.make_empty_tensor_value_info("y")],
            [arrays.from_array(np.asarray(value), key) for key, value in constants.items()])
        model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 17), helper.make_opsetid(MS, 1)])
        model.ir_version = 9
        running, took = session(model.SerializeToString(), fast), []
        for _ in range(40):
            began = time.perf_counter()
            running.run(None, feeds)
            took.append(time.perf_counter() - began)
        print(f"{statistics.median(took) * 1000:8.3f} 毫秒  {name}", flush=True)
    except Exception as exc:
        print(f"    不行       {name}：{str(exc)[:110]}", flush=True)


def normal(*shape: int, kind=np.float32) -> np.ndarray:
    return RNG.standard_normal(shape).astype(kind)


def split_norm(x: str, scale: str, y: str, epsilon: str, mark: str = "") -> list:
    """LayerNormalization 拆成加减乘除。"""
    m, d, q, v, e, r, o = (f"{mark}{letter}" for letter in "mdqvero")
    return [node("ReduceMean", [x], [m], axes=[-1]), node("Sub", [x, m], [d]), node("Mul", [d, d], [q]),
            node("ReduceMean", [q], [v], axes=[-1]), node("Add", [v, epsilon], [e]), node("Sqrt", [e], [r]),
            node("Div", [d, r], [o]), node("Mul", [o, scale], [y])]


def attention(kind=np.float32) -> tuple[list, dict]:
    """注意力拆成两次矩阵乘和一次 Softmax。"""
    nodes = [node("Reshape", ["x", "apart"], ["h"]), node("Transpose", ["h"], ["q"], perm=[0, 2, 1, 3]),
             node("Transpose", ["h"], ["k"], perm=[0, 2, 3, 1]), node("MatMul", ["q", "k"], ["s"]),
             node("Mul", ["s", "scale"], ["t"]), node("Softmax", ["t"], ["p"], axis=-1),
             node("MatMul", ["p", "q"], ["o"]), node("Transpose", ["o"], ["u"], perm=[0, 2, 1, 3]),
             node("Reshape", ["u", "whole"], ["y"])]
    return nodes, {"apart": np.array([1, 256, 6, 64]), "whole": np.array([1, 256, 384]),
                   "scale": np.array(0.125, kind)}


def operators() -> None:
    for rows, columns in ((384, 384), (384, 1152), (384, 2304), (1152, 384)):
        x = {"x": normal(1, 256, rows)}
        weights = RNG.integers(-64, 65, (rows, columns)).astype(np.int8)
        size = f"{rows}×{columns}（{256 * rows * columns / 1e9:.3f} G 次乘加）"
        one(f"DynamicQuantizeMatMul，每列一个比例 {size}",
            [node("DynamicQuantizeMatMul", ["x", "w", "s", "z"], ["y"], domain=MS)],
            {"w": weights, "s": np.full(columns, 0.01, np.float32), "z": np.zeros(columns, np.int8)}, x)
        one(f"DynamicQuantizeMatMul，一个比例 {size}",
            [node("DynamicQuantizeMatMul", ["x", "w", "s", "z"], ["y"], domain=MS)],
            {"w": weights, "s": np.float32(0.01), "z": np.int8(0)}, x)
        one(f"只做整数乘 {size}",
            [node("DynamicQuantizeLinear", ["x"], ["a", "b", "c"]), node("MatMulInteger", ["a", "w", "c"], ["y"])],
            {"w": weights}, x)
        one(f"浮点乘 {size}", [node("MatMul", ["x", "w"], ["y"])], {"w": weights.astype(np.float32)}, x)
        one(f"浮点乘，按 bf16 {size}", [node("MatMul", ["x", "w"], ["y"])], {"w": weights.astype(np.float32)}, x, True)
        for bits in (8, 4):
            for block in (32, 128):
                blocks = rows // block
                packed = RNG.integers(0, 256, (columns, blocks, block * bits // 8)).astype(np.uint8)
                one(f"MatMulNBits {bits} 位，每 {block} 个一个比例 {size}",
                    [node("MatMulNBits", ["x", "w", "s"], ["y"], domain=MS, K=rows, N=columns, bits=bits,
                          block_size=block, accuracy_level=4)],
                    {"w": packed, "s": np.full(columns * blocks, 0.01, np.float32)}, x)
    x, scale, epsilon = {"x": normal(1, 256, 384)}, np.ones(384, np.float32), np.float32(1e-5)
    one("LayerNormalization", [node("LayerNormalization", ["x", "s"], ["y"], axis=-1)], {"s": scale}, x)
    one("LayerNormalization 拆开写", split_norm("x", "s", "y", "eps"), {"s": scale, "eps": epsilon}, x)
    one("SimplifiedLayerNormalization", [node("SimplifiedLayerNormalization", ["x", "s"], ["y"], axis=-1)],
        {"s": scale}, x)
    wide = {"x": normal(1, 256, 1152)}
    one("Gelu", [node("Gelu", ["x"], ["y"], domain=MS)], {}, wide)
    one("FastGelu", [node("FastGelu", ["x"], ["y"], domain=MS)], {}, wide)
    mask = {"m": np.zeros((1, 1, 256, 256), np.float32)}
    one("MultiHeadAttention，带遮罩",
        [node("MultiHeadAttention", ["x", "x", "x", "", "", "m"], ["y"], domain=MS, num_heads=6)], {}, x | mask)
    one("MultiHeadAttention，不带遮罩",
        [node("MultiHeadAttention", ["x", "x", "x"], ["y"], domain=MS, num_heads=6)], {}, x)
    for name, kind, fast in (("", np.float32, False), ("，按 bf16", np.float32, True), ("，fp16", np.float16, False)):
        nodes, constants = attention(kind)
        one(f"注意力拆开写{name}", nodes, constants, {"x": normal(1, 256, 384, kind=kind)}, fast)
        pair = {"a": normal(1, 6, 256, 64, kind=kind), "b": normal(1, 6, 64, 256, kind=kind)}
        one(f"浮点乘 6×256×64×256{name}", [node("MatMul", ["a", "b"], ["y"])], {}, pair, fast)
        one(f"Softmax 6×256×256{name}", [node("Softmax", ["a"], ["y"], axis=-1)], {},
            {"a": normal(1, 6, 256, 256, kind=kind)})


def rewritten(folder: Path, change) -> bytes:
    model = onnx.load(str(folder / "model.onnx"))
    graph, nodes = model.graph, []
    for place, each in enumerate(graph.node):
        nodes += change(graph, place, each) or [each]
    del graph.node[:]
    graph.node.extend(nodes)
    return model.SerializeToString()


def norms_apart(graph, place: int, each) -> list | None:
    if each.op_type != "LayerNormalization":
        return None
    epsilon = next(item.f for item in each.attribute if item.name == "epsilon")
    graph.initializer.append(arrays.from_array(np.float32(epsilon), f"eps{place}"))
    return split_norm(each.input[0], each.input[1], each.output[0], f"eps{place}", f"n{place}")


def gelus_too(graph, place: int, each) -> list | None:
    """再把 Gelu 换成 tanh 近似的那种。"""
    if each.op_type == "Gelu":
        return [node("FastGelu", each.input, each.output, domain=MS)]
    return norms_apart(graph, place, each)


def eight_bit_attention(graph, place: int, each) -> list | None:
    """再把注意力拆开，问和答的那次乘法按 8 位算。softmax 出来的那一次不行：大半是 1/256 上下的小数，8 位分不开。"""
    if each.op_type != "MultiHeadAttention":
        return gelus_too(graph, place, each)
    asks, answers, says, *_, mask = each.input
    a = f"a{place}"
    for name, value in (("apart", np.array([0, -1, 6, 64])), ("whole", np.array([0, -1, 384])),
                        ("scale", np.float32(0.125))):
        graph.initializer.append(arrays.from_array(np.asarray(value), a + name))
    heads = [node("Reshape", [value, a + "apart"], [a + letter]) for value, letter in
             ((asks, "a"), (answers, "b"), (says, "c"))]
    return [
        *heads, node("Transpose", [a + "a"], [a + "q"], perm=[0, 2, 1, 3]),
        node("Transpose", [a + "b"], [a + "k"], perm=[0, 2, 3, 1]),
        node("Transpose", [a + "c"], [a + "v"], perm=[0, 2, 1, 3]),
        node("DynamicQuantizeLinear", [a + "q"], [a + "q8", a + "qs", a + "qz"]),
        node("DynamicQuantizeLinear", [a + "k"], [a + "k8", a + "ks", a + "kz"]),
        node("Mul", [a + "qs", a + "scale"], [a + "qt"]),
        node("MatMulIntegerToFloat", [a + "q8", a + "k8", a + "qt", a + "ks", a + "qz", a + "kz"], [a + "s"],
             domain=MS),
        node("Add", [a + "s", mask], [a + "t"]), node("Softmax", [a + "t"], [a + "p"], axis=-1),
        node("MatMul", [a + "p", a + "v"], [a + "o"]),
        node("Transpose", [a + "o"], [a + "u"], perm=[0, 2, 1, 3]),
        node("Reshape", [a + "u", a + "whole"], [each.output[0]])]


def whole(folder: Path) -> None:
    asked = {length: {"input_ids": RNG.integers(10, 30000, (1, length)),
                      "attention_mask": np.ones((1, length), np.int64)} for length in (64, 128, 192, 256)}
    before = None
    for name, change in (("原来的图", lambda *_: None), ("LayerNormalization 拆开写", norms_apart),
                         ("再用 FastGelu", gelus_too), ("再把问答的乘法按 8 位算", eight_bit_attention)):
        running = session(rewritten(folder, change))
        took, scores = {}, []
        for length, feeds in asked.items():
            times = []
            for _ in range(9):
                began = time.perf_counter()
                score = running.run(None, feeds)[0]
                times.append((time.perf_counter() - began) * 1000)
            took[length] = statistics.median(times)
            scores.append(float(score[0, 0]))
        with ThreadPoolExecutor(4) as pool:
            began = time.perf_counter()
            list(pool.map(lambda _, run=running: run.run(None, asked[256]), range(24)))
            together = (time.perf_counter() - began) * 1000
        before = before or scores
        apart = max(abs(one - other) for one, other in zip(scores, before, strict=True))
        print(f"{name}：" + "，".join(f"{length} 个词元 {ms:.1f}" for length, ms in took.items())
              + f" 毫秒；24 段 4 个线程 {together:.0f}；分最多差 {apart:.4f}", flush=True)


if __name__ == "__main__":
    print(f"onnxruntime {ort.__version__}")
    whole(Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[2] / "rerank_model")
    operators()
