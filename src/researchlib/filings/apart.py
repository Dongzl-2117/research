"""年报的经营讨论和报表另写在附件 13 里的（IBM）：10-K 正文的第 7 项只有一句「见给股东的年报第几页到第几页，并入本文」。

把附件接到第 7 项那句话后面，当成一份来转。别的公司都写在正文里，不动。
"""

from __future__ import annotations

import re

_SPACE = rb"(?:\s|&#160;|&#xA0;|&nbsp;)"
_ITEM_7 = re.compile(rb">\s*Item" + _SPACE + rb"++7\.", re.I)
_ITEM_8 = re.compile(rb">\s*Item" + _SPACE + rb"++8\.", re.I)
_ELSEWHERE = re.compile(rb"Annual Report to (?:Stock|Share)holders[^<]{0,80}incorporated herein by reference", re.I)
_CLOSES = re.compile(rb"</(?:div|p)>", re.I)
_BODY = re.compile(rb"<body\b[^>]*>(.*)</body>", re.I | re.S)
_NEW_PAGE = b'<hr style="page-break-after:always"/>'


def place(page: bytes) -> int:
    """附件该接在哪个字节后面；经营讨论就写在正文里的是 0。"""
    begins = [found.start() for found in _ITEM_7.finditer(page)]
    if not begins:
        return 0
    ends = _ITEM_8.search(page, begins[-1])
    said = _ELSEWHERE.search(page, begins[-1], ends.start() if ends else len(page))
    closes = said and _CLOSES.search(page, said.end())
    return closes.end() if closes else 0


def joined(page: bytes, at: int, report: bytes) -> bytes:
    """report 是附件 13，接在 page 的第 at 个字节后面，另起一页。"""
    body = _BODY.search(report)
    return page[:at] + _NEW_PAGE + body[1] + _NEW_PAGE + page[at:] if body else page
