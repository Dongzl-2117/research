"""重排一页搜索结果要多久：在 Mac mini 的容器里跑，不碰数据库。镜像里没有 tools/，从标准输入喂进去：

    curl -fsS https://raw.githubusercontent.com/Dongzl-2117/research/main/tools/rerank_model/timing.py |
        docker compose exec -T app python -
"""

import time

from researchlib import rerank

TOLD = (
    "一家公司能不能长期赚钱，要看它的成本比同行低多少，顾客为什么愿意反复来，对手想学又卡在哪一步。"
    "仓库店把品种压到四千个，单品采购量就大，供应商愿意给最低的价格。"
)
# 一页二十条，每条先摆一百七十字左右。
PASSAGES, CHARS = 20, 170


def main() -> None:
    began = time.perf_counter()
    if rerank.load() is None:
        raise SystemExit("模型装不上，看上面的日志")
    print(f"装模型 {time.perf_counter() - began:.2f} 秒")
    passages = [f"《随手记》\n{(TOLD[place:] + TOLD * 2)[:CHARS]}" for place in range(PASSAGES)]
    for turn in range(6):
        began = time.perf_counter()
        read = rerank.begin(f"仓储会员店为什么赚钱，第{turn}问", passages)
        started = time.perf_counter() - began
        marks = read()
        print(f"第 {turn + 1} 遍：读 {len(passages)} 段 {time.perf_counter() - began:.2f} 秒"
              f"（其中切词 {started:.2f}）{'' if marks else '，没读完'}")


if __name__ == "__main__":
    main()
