"""拿人工判过的分教重排小模型：同一个问题的几段，判得高的要排在判得低的前面。

    python tools/rerank_model/teach.py gather 题.jsonl
    python tools/rerank_model/teach.py teach 模型目录 题.jsonl 输出目录

gather 把判过的分拼成一行一段的教材：分在本目录的 grades.json 和 tools/quality_eval/ 的几份里，只有编号，没有正文；
正文现从网站的接口取（RESEARCH_SITE，默认线上站）。站长门要的请求头放在环境变量 RESEARCH_SITE_HEADER 里，写成
「名字: 值」。教材里是库里的原文，只留在自己机器上，不进仓库。

teach 接着现成的模型往下教，换着先后教两遍，权重取平均：只教一遍的，没教过的问题上时好时差。教完照 build.py 开头写的压成
网站用的文件，再拿没教过的问题比一遍，比现在好才换。比的时候只看网页上先摆出来的那几句，照整段判的分选出来的换上去没有变好。
怎么比见 docs/retrieval.md「小模型再读一遍」。要装 torch、transformers；四核的机器上教 1,400 段，一遍约 5 分钟。
"""

from __future__ import annotations

import json
import os
import random
import re
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
QUALITY = HERE.parent / "quality_eval"
LONGEST = 256  # 和 rerank.LENGTH 一样长
MOST_CHARS = 1600
# 每个问题一次拿几段、每个问题过几遍。再多过几遍，教过的题越来越准，没教过的不再进步。
AT_ONCE = 14
TURNS = 2.5
RATE = 3e-5
SEEDS = (5, 6)
# 前面几层和词的向量不动：题少，全放开容易只记住教过的。
KEPT_LAYERS = 8
# 各批的分量。Zhilin 自己判的最重；11 月判的是整块讲没讲机制，和「先看到的几句答没答上」不完全是一回事。
WEIGHTS = {"Zhilin": 2.0, "块": 0.7}


# —— 教材 ——


def _graded() -> list[dict]:
    """几份分数拼在一起：问题、哪篇、哪一段、0 到 3 分、哪一批。11 月的几份是 0 到 2 分，乘一倍半。"""
    out = [
        {"question": question, "article": int(place.split("|")[0]), "chunk": int(place.split("|")[1]),
         "grade": grade, "batch": "段"}
        for question, marks in json.loads((HERE / "grades.json").read_text(encoding="utf-8"))["taught"].items()
        for place, grade in marks.items()
    ]
    for key, grade in json.loads((QUALITY / "labels.json").read_text(encoding="utf-8")).items():
        question, article, chunk = key.split("|")[:3]
        out.append({"question": question, "article": int(article), "chunk": int(chunk), "grade": grade * 1.5,
                    "batch": "块"})
    for name, batch in (("mechanism", "块"), ("mechanism_owner", "Zhilin"), ("mechanism_owner_holdout", "Zhilin")):
        for one in json.loads((QUALITY / f"{name}.json").read_text(encoding="utf-8"))["items"]:
            out.append({"question": one["query"], "article": one["article_id"], "chunk": one["ord"],
                        "grade": one["label"] * 1.5, "batch": batch})
    return out


def _article(number: int) -> dict | None:
    """一篇的标题和各段；停用、删掉的来源取不到。"""
    site = os.environ.get("RESEARCH_SITE", "https://investment.zldong.com").rstrip("/")
    header = os.environ.get("RESEARCH_SITE_HEADER", "")
    # Cloudflare 拦 Python 自带的 urllib，用 curl。
    got = subprocess.run(
        ["curl", "-sf", "--max-time", "60", *(["-H", header] if header else []), f"{site}/api/v1/articles/{number}"],
        capture_output=True, check=False)
    return json.loads(got.stdout) if got.returncode == 0 else None


def gather(out: Path) -> None:
    graded, texts = _graded(), {}
    for number in sorted({one["article"] for one in graded}):
        found = _article(number)
        for chunk in found["chunks"] if found else ():
            head = chunk.get("heading") or ""
            head = f"《{found['title']}》{head if head != found['title'] else ''}"
            texts[number, chunk["chunk"]] = f"{head}\n{chunk['text']}"
    kept = [{"question": one["question"], "text": texts[one["article"], one["chunk"]], "grade": one["grade"],
             "batch": one["batch"]} for one in graded if (one["article"], one["chunk"]) in texts]
    out.write_text("".join(json.dumps(one, ensure_ascii=False) + "\n" for one in kept), encoding="utf-8")
    print(f"判过 {len(graded)} 段，取到正文 {len(kept)} 段，{len({one['question'] for one in kept})} 个问题")


# —— 教 ——


def teach(source: Path, lessons: Path, out: Path) -> None:
    from transformers import AutoModelForSequenceClassification, AutoTokenizer

    rows = [json.loads(line) for line in lessons.read_text(encoding="utf-8").splitlines() if line.strip()]
    words = AutoTokenizer.from_pretrained(source)
    taught = [_once(source, words, rows, seed) for seed in SEEDS]
    model = AutoModelForSequenceClassification.from_pretrained(source, dtype=next(iter(taught[0].values())).dtype)
    model.load_state_dict({name: sum(one[name] for one in taught) / len(taught) for name in taught[0]})
    model.save_pretrained(out)
    words.save_pretrained(out)


def _once(source: Path, words, rows: list[dict], seed: int) -> dict:
    """教一遍，返回教完的权重。"""
    import torch
    import torch.nn.functional as fn
    from transformers import AutoModelForSequenceClassification

    rng = random.Random(seed)
    torch.manual_seed(seed)
    model = AutoModelForSequenceClassification.from_pretrained(source, dtype=torch.float32)
    for name, weight in model.named_parameters():
        layer = re.match(r"model\.layers\.(\d+)\.", name)
        weight.requires_grad = "embeddings" not in name and not (layer and int(layer[1]) < KEPT_LAYERS)

    def read(some: list[dict]) -> torch.Tensor:
        batch = words([row["question"] for row in some], [row["text"][:MOST_CHARS] for row in some], padding=True,
                      truncation="only_second", max_length=LONGEST, return_tensors="pt")
        with torch.autocast("cpu", dtype=torch.bfloat16):
            return model(**batch).logits[:, 0].float()

    asked: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for row in rows:
        asked[row["question"], row["batch"]].append(row)
    asked = {key: some for key, some in asked.items() if len({row["grade"] for row in some}) > 1}
    if "before" not in rows[0]:
        model.eval()
        with torch.no_grad():  # 没教以前的分：离它越远罚得越多，免得把原来会的丢掉
            for start in range(0, len(rows), 24):
                for row, mark in zip(rows[start : start + 24], read(rows[start : start + 24]).tolist(), strict=True):
                    row["before"] = mark
    model.train()
    steps = max(1, int(TURNS * len(asked)))
    learner = torch.optim.AdamW([one for one in model.parameters() if one.requires_grad], lr=RATE, weight_decay=0.01)
    pace = torch.optim.lr_scheduler.LambdaLR(
        learner, lambda step: min(1.0, (step + 1) / (0.1 * steps)) * max(0.05, 1 - step / steps))
    waiting: list[tuple[str, str]] = []
    lost: list[float] = []
    for step in range(steps):
        if not waiting:
            waiting = rng.sample(list(asked), len(asked))
        key = waiting.pop()
        some = rng.sample(asked[key], min(AT_ONCE, len(asked[key])))
        marks = read(some)
        grade = torch.tensor([float(row["grade"]) for row in some])
        above = (grade[:, None] - grade[None]).clamp(min=0)
        wrong = fn.softplus(marks[None] - marks[:, None])  # 该高的没有高出来多少
        loss = WEIGHTS.get(key[1], 1.0) * (above * wrong).sum() / above.sum().clamp(min=1)
        loss = loss + 0.05 * fn.smooth_l1_loss(marks, torch.tensor([row["before"] for row in some]))
        loss.backward()
        torch.nn.utils.clip_grad_norm_([one for one in model.parameters() if one.requires_grad], 1.0)
        learner.step()
        pace.step()
        learner.zero_grad()
        lost.append(loss.item())
        if step % 40 == 39:
            print(f"{step + 1}/{steps} {sum(lost[-40:]) / 40:.3f}", flush=True)
    return {name: weight.detach().clone() for name, weight in model.state_dict().items()}


if __name__ == "__main__":
    if sys.argv[1:2] == ["gather"]:
        gather(Path(sys.argv[2]))
    elif sys.argv[1:2] == ["teach"]:
        teach(*map(Path, sys.argv[2:5]))
    else:
        raise SystemExit(__doc__)
