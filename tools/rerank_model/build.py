"""把 ModernBERT 重排模型写成一张紧凑的 ONNX 图：旋转位置、注意力都用 onnxruntime 自带的合并算子，权重 int8。
用法：build.py 模型目录 输出.onnx [层数] [q8|nb8|nb4|fp32]"""
import json, sys, struct, numpy as np, onnx
from onnx import helper as H, TensorProto as TP, numpy_helper as N
def tensors(path):  # safetensors：8 字节头长、JSON 头、数据
    with open(path, "rb") as f:
        n = struct.unpack("<Q", f.read(8))[0]; head = json.loads(f.read(n)); base = 8 + n
    m = np.memmap(path, dtype=np.uint8, mode="r"); D = {"F32": np.float32, "F16": np.float16}
    return {k: np.frombuffer(m[base + v["data_offsets"][0]: base + v["data_offsets"][1]], dtype=D[v["dtype"]]).reshape(v["shape"]).astype(np.float32) for k, v in head.items() if k != "__metadata__"}
class G:
    def __init__(s): s.nodes, s.init, s.k = [], [], 0
    def const(s, a, name=None):
        s.k += 1; name = name or f"c{s.k}"; s.init.append(N.from_array(np.asarray(a), name)); return name
    def op(s, t, ins, n=1, dom="", **kw):
        s.k += 1; outs = [f"{t}_{s.k}_{i}" for i in range(n)]; s.nodes.append(H.make_node(t, ins, outs, name=f"{t}_{s.k}", domain=dom, **kw)); return outs[0] if n == 1 else outs
def build(src, out, layers=None, mode="q8", maxlen=512):
    c = json.load(open(src + "/config.json")); w = tensors(src + "/model.safetensors"); g = G(); MS = "com.microsoft"
    h, H_, hd = c["hidden_size"], c["num_attention_heads"], c["hidden_size"] // c["num_attention_heads"]; layers = layers or c["num_hidden_layers"]; eps = c["norm_eps"]
    def mm(x, W):  # W: [出, 入]，x @ W.T
        W = W.T  # [入, 出]
        if mode == "fp32": return g.op("MatMul", [x, g.const(W)])
        if mode == "q8":
            sc = np.maximum(np.abs(W).max(0), 1e-9) / 127; q = np.clip(np.round(W / sc), -127, 127).astype(np.int8)
            return g.op("DynamicQuantizeMatMul", [x, g.const(q), g.const(sc.astype(np.float32)), g.const(np.zeros(W.shape[1], np.int8))], dom=MS)
        bits = 8 if mode.startswith("nb8") else 4; bl = 32 if bits == 4 else 32; K, NN = W.shape; nb = (K + bl - 1) // bl
        P = np.zeros((NN, nb * bl), np.float32); P[:, :K] = W.T; P = P.reshape(NN, nb, bl); half = 2 ** (bits - 1); mx = np.abs(P).max(-1); sc = np.maximum(mx, 1e-9) / (half - 1)
        q = np.clip(np.round(P / sc[..., None]) + half, 0, 2 * half - 1).astype(np.uint8)
        if bits == 4: q = (q[..., 0::2] | (q[..., 1::2] << 4))
        zp = None
        ins = [x, g.const(q), g.const(sc.reshape(NN, nb).astype(np.float32))]
        return g.op("MatMulNBits", ins, dom=MS, K=K, N=NN, bits=bits, block_size=bl, accuracy_level=4)
    ln = lambda x, W: g.op("LayerNormalization", [x, g.const(W)], axis=-1, epsilon=eps)
    ids, mask = "input_ids", "attention_mask"; E = w["model.embeddings.tok_embeddings.weight"]; es = np.maximum(np.abs(E).max(1), 1e-9) / 127
    x = g.op("Mul", [g.op("Cast", [g.op("Gather", [g.const(np.round(E / es[:, None]).astype(np.int8)), ids])], to=TP.FLOAT), g.op("Gather", [g.const(es[:, None].astype(np.float32)), ids])])
    x = ln(x, w["model.embeddings.norm.weight"])
    sh = g.op("Shape", [ids]); L = g.op("Gather", [sh, g.const(np.int64(1))], axis=0)
    # 遮罩：补位的不看；滑窗层只看左右 64 个
    fm = g.op("Cast", [mask], to=TP.FLOAT); neg = g.const(np.float32(-1e9)); one = g.const(np.float32(1))
    padm = g.op("Mul", [g.op("Sub", [one, g.op("Unsqueeze", [fm, g.const(np.array([1, 2], np.int64))])]), neg])  # B,1,1,L
    i = np.arange(maxlen); near = np.where(np.abs(i[:, None] - i[None]) <= c["local_attention"] // 2, 0, -1e9).astype(np.float32)[None, None]
    z, o1 = g.const(np.zeros(2, np.int64)), g.const(np.array([2, 3], np.int64)); LL = g.op("Concat", [g.op("Unsqueeze", [L, g.const(np.array([0], np.int64))])] * 2, axis=0)
    bw = g.op("Slice", [g.const(near), z, LL, o1]); zero = g.op("Slice", [g.const(np.zeros((1, 1, maxlen, maxlen), np.float32)), z, LL, o1])
    full, local = g.op("Add", [zero, padm]), g.op("Add", [bw, padm])
    th = c["rope_parameters"]["full_attention"]["rope_theta"]; inv = 1 / (th ** (np.arange(0, hd, 2) / hd)); ang = np.outer(np.arange(maxlen), inv)
    cos, sin = g.const(np.cos(ang).astype(np.float32)), g.const(np.sin(ang).astype(np.float32)); pos = g.op("Range", [g.const(np.int64(0)), L, g.const(np.int64(1))])
    pos = g.op("Expand", [g.op("Unsqueeze", [pos, g.const(np.array([0], np.int64))]), sh])
    split3 = g.const(np.array([h, h, h], np.int64)); m = c["intermediate_size"]; split2 = g.const(np.array([m, m], np.int64))
    for k in range(layers):
        p = f"model.layers.{k}."; y = x if k == 0 else ln(x, w[p + "attn_norm.weight"]); q, kk, v = g.op("Split", [mm(y, w[p + "attn.Wqkv.weight"]), split3], 3, axis=-1)
        rot = lambda t: g.op("RotaryEmbedding", [t, pos, cos, sin], dom=MS, num_heads=H_, interleaved=0)
        a = g.op("MultiHeadAttention", [rot(q), rot(kk), v, "", "", full if c["layer_types"][k] == "full_attention" else local], dom=MS, num_heads=H_)
        x = g.op("Add", [x, mm(a, w[p + "attn.Wo.weight"])]); y = ln(x, w[p + "mlp_norm.weight"]); u, gate = g.op("Split", [mm(y, w[p + "mlp.Wi.weight"]), split2], 2, axis=-1)
        x = g.op("Add", [x, mm(g.op("Mul", [g.op("Gelu", [u], dom=MS), gate]), w[p + "mlp.Wo.weight"])])
    x = ln(x, w["model.final_norm.weight"]); f3 = g.op("Unsqueeze", [fm, g.const(np.array([2], np.int64))]); ax = g.const(np.array([1], np.int64))
    pooled = g.op("Div", [g.op("ReduceSum", [g.op("Mul", [x, f3]), ax], keepdims=0), g.op("ReduceSum", [fm, ax], keepdims=1)])
    y = g.op("Gelu", [g.op("MatMul", [pooled, g.const(w["head.dense.weight"].T)])], dom=MS); y = ln(y, w["head.norm.weight"])
    g.nodes.append(H.make_node("Gemm", [y, g.const(w["classifier.weight"]), g.const(w["classifier.bias"])], ["logits"], transB=1))
    gr = H.make_graph(g.nodes, "rerank", [H.make_tensor_value_info(t, TP.INT64, ["b", "l"]) for t in (ids, mask)], [H.make_tensor_value_info("logits", TP.FLOAT, ["b", 1])], g.init)
    mo = H.make_model(gr, opset_imports=[H.make_opsetid("", 17), H.make_opsetid(MS, 1)]); mo.ir_version = 9; onnx.save(mo, out)
if __name__ == "__main__": build(sys.argv[1], sys.argv[2], int(sys.argv[3]) if len(sys.argv) > 3 and sys.argv[3] != "0" else None, sys.argv[4] if len(sys.argv) > 4 else "q8")
