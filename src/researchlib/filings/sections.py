"""一份财报里几样常找的东西从第几段起：三张报表、分业务的收入、管理层讨论、展望。财报区和阅读页的跳转用。

看段落上面的标题认；公司没起名字的（美团的利润表印在封面后面），用读数时认出来的那几段。没有的就不列：很多港股的季度公告
没有现金流量表。

纯文字，不连库、不调模型。
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from researchlib.filings.ledger import Reader
from researchlib.filings.split import BUSINESS, Split

# 按读者翻的先后。
NAMES = {
    "digest": "主要数字", "discussion": "管理层讨论", "split": "分业务收入", "outlook": "展望",
    "income": "利润表", "balance": "资产负债表", "cash": "现金流量表",
}
_HEADINGS = {
    "digest": re.compile(
        r"(?:财务|业绩|业务及财务|财务及营运|财务表现|营运)(?:资料)?(?:摘要|概[要览]|亮点)|主要(?:会计|财务)数据|业绩要点|财务数据概要"),
    "discussion": re.compile(r"管理层的?(?:讨论|论述)|业务回顾|业绩说明|经营情况讨论|业务概览|经营回顾"),
    "outlook": re.compile(r"展望|前景|公司未来发展"),
    "balance": re.compile(r"资产负债表|财务状况表"),
    "cash": re.compile(r"现金流量表"),
}
_NOT_OURS = re.compile(r"母公司")


def find(reader: Reader, splits: Sequence[Split]) -> dict[str, int]:
    """{哪一样: 第几段}。"""
    found = {
        name: at for name, wanted in _HEADINGS.items()
        if (at := next((
            at for at, chunk in enumerate(reader.chunks)
            if wanted.search(chunk["heading"] or "") and not _NOT_OURS.search(chunk["heading"])), None)) is not None}
    if reader.income:
        found["income"] = reader.income[0].at
    if business := next((one for one in splits if one.by == BUSINESS), None):
        found["split"] = business.parts[0].at
    return {name: found[name] for name in NAMES if name in found}
