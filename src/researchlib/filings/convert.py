"""一份财报 PDF → 文章的 Markdown。

    python -m researchlib.filings.convert 原件.pdf 结果.json --market hk --whole --url https://…

抓取时每份另开一个进程跑这个模块（``run``）：读 PDF 的是 C 写的库，碰上坏文件可能整个进程崩掉或者卡住，
隔开以后只坏这一份，下一份照转。转换不调模型、不联网。
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

# 转换或挑章节的规则改了、想让库里已有的重转一遍时加一，再跑 research-crawl-filings --redo。
VERSION = 1

TIMEOUT_S = 300
# 字库没带对照表的页取出来是乱码。整份里超过这个比例就不收。
MAX_GARBLED = 0.05
MIN_CHARS = 1500


class ConvertError(RuntimeError):
    """这一份转不出来。"""


@dataclass(frozen=True)
class Result:
    body_md: str
    pages: int
    garbled: tuple[int, ...]
    kept: float  # 留下的字占整份的几成


def convert(path: Path, market: str, *, whole: bool, url: str = "") -> Result:
    from researchlib.filings.pdf import convert as read_filing
    from researchlib.filings.select import filing_article

    filing = read_filing(str(path))
    body, picked = filing_article(filing, market, whole=whole, url=url)
    return Result(body, filing.pages, tuple(filing.garbled_pages), picked.kept / max(picked.total, 1))


def problem(result: Result) -> str:
    """不能入库的原因，能入库返回空字符串。"""
    if len(result.garbled) > MAX_GARBLED * result.pages:
        return f"{result.pages} 页里有 {len(result.garbled)} 页的字取出来是乱码"
    if len(result.body_md) < MIN_CHARS:
        return f"只取出 {len(result.body_md)} 个字，多半是扫描件"
    if "\n| --- |" not in result.body_md:
        return "一张表也没认出来"
    return ""


def run(pdf: bytes, market: str, *, whole: bool, url: str = "", timeout: float = TIMEOUT_S) -> Result:
    """另开一个进程转。崩了、超时、不能入库都抛 ConvertError。"""
    with tempfile.TemporaryDirectory(prefix="filing-") as folder:
        source, target = Path(folder) / "filing.pdf", Path(folder) / "filing.json"
        source.write_bytes(pdf)
        command = [sys.executable, "-m", "researchlib.filings.convert", str(source), str(target),
                   "--market", market, "--url", url, *(["--whole"] if whole else [])]
        # 子进程用不着数据库地址、模型 key 这些。
        keep = {"PATH", "PYTHONPATH", "HOME", "LANG", "TMPDIR"}
        env = {key: value for key, value in os.environ.items() if key in keep}
        try:
            done = subprocess.run(command, capture_output=True, timeout=timeout, env=env, check=False)
        except subprocess.TimeoutExpired:
            raise ConvertError(f"转换超过 {timeout:.0f} 秒") from None
        if done.returncode != 0 or not target.exists():
            last = done.stderr.decode("utf-8", "replace").strip().splitlines()[-1:] or [f"退出码 {done.returncode}"]
            raise ConvertError(f"转换出错：{last[0][:200]}")
        data = json.loads(target.read_text(encoding="utf-8"))
    result = Result(data["body_md"], data["pages"], tuple(data["garbled"]), data["kept"])
    if reason := problem(result):
        raise ConvertError(reason)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="一份财报 PDF 转成文章的 Markdown")
    parser.add_argument("pdf", type=Path)
    parser.add_argument("target", type=Path)
    parser.add_argument("--market", choices=("hk", "cn"), required=True)
    parser.add_argument("--whole", action="store_true", help="默认全留（港股公告、A 股季报），不写就只挑经营和财务")
    parser.add_argument("--url", default="")
    args = parser.parse_args(argv)
    result = convert(args.pdf, args.market, whole=args.whole, url=args.url)
    args.target.write_text(json.dumps({
        "body_md": result.body_md, "pages": result.pages, "garbled": list(result.garbled), "kept": result.kept,
    }, ensure_ascii=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
