"""公司财报：从官方披露网站下载 PDF，转成文字入库。做法、数字和怎么加公司见 docs/filings.md。"""

from __future__ import annotations

from collections.abc import Mapping

# 财报的文章在 raw_meta.format 里写这个词。切段、提及、清洗、网页看到它就走 filings 自己那一套。
FORMAT = "filing"


def is_filing(raw_meta: Mapping | None) -> bool:
    return (raw_meta or {}).get("format") == FORMAT
