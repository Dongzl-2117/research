"""一份财报（PDF，美股是网页）→ 文章的 Markdown。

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
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

from researchlib.filings.folded import Fold

# 转换、挑章节、切段的规则改了，要让库里已有的重转一遍就加一：每天 22:10 的任务自己重转，不用手动跑。
VERSION = 20

TIMEOUT_S = 300
# 字库没带对照表的页取出来是乱码。整份里超过这个比例就不收。
MAX_GARBLED = 0.05
MIN_CHARS = 1500
# 拿原件对一遍数（tally.py）：漏了这么多、对不上这么多的不收。零星几个不算：短公告里一张图就有十几个数。
MAX_LOST = 0.05
MAX_WRONG = 0.03
FEW = 20
# 自愿发的季度公告（零跑）只有几段话，本来就没有表。有表的公告起码几百个数。
FEW_FIGURES = 200
# 画在图上的不收，不算漏。图最多的（周大福的中期报告，一页两三张）占一成半；占到这么多，多半是把表认成了图。
MAX_DRAWN = 0.4
# 美股的数带着官方标签，写着是哪一期的：和列名写的日期对不上的超过这个比例不收。
# 公司自己也有标错的：甲骨文 2022 财年按国家分的收入写着全年，标签标成第四季度，一张表就占了 2.1%。
MAX_MISDATED = 0.03


class ConvertError(RuntimeError):
    """这一份转不出来。"""


@dataclass(frozen=True)
class Result:
    body_md: str
    pages: int
    garbled: tuple[int, ...]
    kept: float  # 留下的字占整份的几成
    tally: tuple[int, int, int, int] = (0, 0, 0, 0)  # 原件上几个数，漏了几个，几个对不上，几个画在图上不收
    dated: tuple[int, int] = (0, 0)  # 美股：带官方标签、列名又写着日期的数有几个，几个和标签对不上
    lead: str = ""  # 美股：收入、净利润和上年同期，列表里的那一句
    fiscal: int = 0  # 美股：公司管这一年叫哪个财年
    folds: tuple[Fold, ...] = ()  # 没放进正文的章节，阅读页折起来放在原位


def convert(path: Path, market: str, *, whole: bool, url: str = "") -> Result:
    if market == "us":
        return convert_web(path.read_bytes(), whole=whole, url=url)
    from researchlib.filings.pdf import convert as read_filing
    from researchlib.filings.ranks import filing_article
    from researchlib.filings.tally import tally

    filing = read_filing(str(path))
    checked = tally(str(path), filing)  # 挑章节以前对：整份里转丢了的都算
    body, picked = filing_article(filing, market, whole=whole, url=url)
    return Result(body, filing.pages, tuple(filing.garbled_pages), picked.kept / max(picked.total, 1), checked,
                  folds=picked.folds)


def convert_web(payload: bytes, *, whole: bool, url: str = "") -> Result:
    from researchlib.filings.sec_html import read
    from researchlib.filings.sec_select import headline, sec_article
    from researchlib.filings.tally import tally

    page = read(payload)
    body, picked = sec_article(page, whole=whole, url=url)
    return Result(body, page.filing.pages, (), picked.kept / max(picked.total, 1), tally(page.raw, page.filing),
                  page.tags.dated(), headline(page.tags, picked.blocks, whole), page.tags.called, picked.folds)


def problem(result: Result) -> str:
    """不能入库的原因，能入库返回空字符串。"""
    if len(result.garbled) > MAX_GARBLED * result.pages:
        return f"{result.pages} 页里有 {len(result.garbled)} 页的字取出来是乱码"
    if len(result.body_md) < MIN_CHARS:
        return f"只取出 {len(result.body_md)} 个字，多半是扫描件"
    figures, lost, wrong, drawn = result.tally
    if figures > FEW_FIGURES and "\n| --- |" not in result.body_md:
        return f"原件上 {figures} 个数，一张表也没认出来"
    if lost > max(FEW, MAX_LOST * figures):
        return f"原件上 {figures} 个数，有 {lost} 个没转出来"
    if drawn > max(FEW, MAX_DRAWN * figures):
        return f"原件上 {figures} 个数，有 {drawn} 个当成图上的没收"
    if wrong > max(FEW, MAX_WRONG * figures):
        return f"转出来的数有 {wrong} 个在原件那几页上找不到"
    dated, misdated = result.dated
    if misdated > max(FEW, MAX_MISDATED * dated):
        return f"{dated} 个数带着官方标签，有 {misdated} 个的列名写的不是标签上那一期"
    return ""


def run(payload: bytes, market: str, *, whole: bool, url: str = "", timeout: float = TIMEOUT_S) -> Result:
    """另开一个进程转。崩了、超时、不能入库都抛 ConvertError。"""
    data = isolated("researchlib.filings.convert", payload,
                    ["--market", market, "--url", url, *(["--whole"] if whole else [])], timeout=timeout)
    data["folds"] = [Fold(**{**fold, "titles": tuple(map(tuple, fold["titles"]))}) for fold in data.get("folds", ())]
    result = Result(**{key: tuple(value) if isinstance(value, list) else value for key, value in data.items()})
    if reason := problem(result):
        raise ConvertError(reason)
    return result


def isolated(module: str, payload: bytes, options: Sequence[str], *, timeout: float = TIMEOUT_S) -> dict:
    """另开一个进程跑 ``python -m module 原件 结果.json …``，返回它写下的结果。崩了、超时都抛 ConvertError。"""
    with tempfile.TemporaryDirectory(prefix="filing-") as folder:
        source, target = Path(folder) / "filing", Path(folder) / "filing.json"
        source.write_bytes(payload)
        command = [sys.executable, "-m", module, str(source), str(target), *options]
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
        return json.loads(target.read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="一份财报转成文章的 Markdown")
    parser.add_argument("source", type=Path, help="PDF，美股是网页")
    parser.add_argument("target", type=Path)
    parser.add_argument("--market", choices=("hk", "cn", "us"), required=True)
    parser.add_argument("--whole", action="store_true", help="默认全留（业绩公告、A 股季报），不写就只挑经营和财务")
    parser.add_argument("--url", default="")
    args = parser.parse_args(argv)
    result = convert(args.source, args.market, whole=args.whole, url=args.url)
    args.target.write_text(json.dumps(asdict(result), ensure_ascii=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
