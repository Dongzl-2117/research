"""两份代码做出来的网页是不是一字不差：一批搜索和页面各做一遍，比正文的哈希。只读，不调模型，在 Mac mini 上跑。

    python tools/page_same.py 旧提交号 [一批地址的文件]

自己从 GitHub 取旧的那份代码，和这个文件所在的那份比。哈希不同的两边再各做一遍，
排除掉中间正好进了新文章的；还不同的列出来。
"""

import io
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
WORDS = """广告|护城河|网络效应|规模效应|定价权|能力圈|内卷|消费降级|底和顶|Costco 商业模式|苹果 服务收入|拼多多 护城河
腾讯 广告|腾讯 财报|英伟达 数据中心收入|Netflix 竞争优势|aggregation theory|Meta 广告 AI
方伟怎么看泡泡玛特|段永平怎么看茅台|Thompson 怎么看广告|怎么判断一家公司有没有定价权|为什么电商最后只剩几家
抖音电商对淘宝的冲击|iPhone 17|00后怎么花钱|茅台 提价权|瑞幸为什么能活下来|快递 价格战|亚马逊 物流 成本
"广告加载率" -腾讯|护城河 -腾讯|"毛利率"|管理层 企业文化|拼多多三季度|OpenAI|小米汽车|美团 外卖 补贴
订阅制和广告模式哪个更好|泡泡玛特 海外""".replace("\n", "|").split("|")
PAGES = ["/", "/companies", "/filings", "/authors", "/days", "/ask", *(f"/articles/{n}" for n in (22209, 21461, 21820))]
PAGES += [
    f"/companies/{number}{tab}"
    for number in (1, 2, 3, 23, 25, 28, 30, 49) for tab in ("", "?tab=views", "?tab=articles")
]


def digests(code: Path, paths: list[str]) -> dict[str, tuple[str, float]]:
    out = subprocess.run(
        [sys.executable, str(HERE / "tools/page_timing.py"), *paths, *"--times 1 --sql 0 --digest".split()],
        env={**os.environ, "PYTHONPATH": str(code / "src")}, cwd=code, capture_output=True, text=True, check=False)
    if out.returncode:
        raise SystemExit(out.stderr[-2000:])
    took = [float(found) for found in re.findall(r"第一遍 (\d+)", out.stdout)]
    marks = re.findall(r"^    ([0-9a-f]{16})$", out.stdout, re.M)
    return dict(zip(paths, zip(marks, took, strict=True), strict=True))


def main() -> None:
    old = Path(tempfile.mkdtemp())
    url = f"https://codeload.github.com/Dongzl-2117/research/tar.gz/{sys.argv[1]}"
    with urllib.request.urlopen(url, timeout=120) as response:
        tarfile.open(fileobj=io.BytesIO(response.read())).extractall(old, filter="data")
    old = next(old.iterdir())
    paths = Path(sys.argv[2]).read_text("utf-8").split("\n") if len(sys.argv) > 2 else [
        *(f"/search?q={word}" for word in WORDS), *PAGES]
    left = [path for path in paths if path]
    for turn in range(2):
        before, after = digests(old, left), digests(HERE, left)
        if not turn:
            for name, some in (("搜索", "/search"), ("其余页面", "")):
                kept = [path for path in left if path.startswith("/search") == bool(some)]
                both = [sorted(each[path][1] for path in kept)[len(kept) // 2] for each in (before, after)]
                print(f"{name} {len(kept)} 个，第一遍的中位：旧 {both[0]:.0f} 毫秒，新 {both[1]:.0f} 毫秒")
        left = [path for path in left if before[path][0] != after[path][0]]
        print(f"第 {turn + 1} 遍，内容不同的 {len(left)} 个", *left, sep="\n    ")
        if not left:
            break


if __name__ == "__main__":
    main()
