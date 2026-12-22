"""公司财报：从官方披露网站下载 PDF，转成文字入库。做法、数字和怎么加公司见 docs/filings.md。"""

from __future__ import annotations

import re
from collections.abc import Mapping

# 财报的文章在 raw_meta.format 里写这个词。切段、提及、清洗、网页看到它就走 filings 自己那一套。
FORMAT = "filing"


def is_filing(raw_meta: Mapping | None) -> bool:
    return (raw_meta or {}).get("format") == FORMAT


_TITLE = re.compile(r"(?P<company>.+?)(?:截至)?(?P<year>20\d\d)")


def title_parts(title: str) -> tuple[str, int] | None:
    """「泡泡玛特2025年全年业绩公告」→（泡泡玛特, 2025）：是哪家的、哪一年的。标题是 notices 按报告期统一写的。"""
    match = _TITLE.match(title or "")
    return (match["company"], int(match["year"])) if match else None
