"""正文里一处出处点开看到什么：作者的文章是最像的那一句，公司财报是写着这几个数的那几格，下面写出自哪里。

财报的一段多半是一张表。表名、页码和别的行帮不上忙，「公司财报 · 2026-03-25」也看不出是哪一家哪一年的，所以摘出
「年内溢利：2025年 13,012,042」，写上标题、第几页和单位。
"""

from __future__ import annotations

import re

from researchlib import ask_numbers, ask_quotes
from researchlib.citecheck import _filing_numbers, unmatched_numbers

# 点开看到的那一句，和正文那半句像到这个程度才认；不够就只写文章标题。
ALIKE = 0.12
FOLD_CHARS = 160

_PAGE = re.compile(r"^〔第 (\d{1,4}) 页〕\s*")
_YEAR = re.compile(r"(?<!\d)(20\d{2})(?!\d)")
_UNIT = re.compile(r"[元万亿]|百万|千")
_ADDED = re.compile(r"〔([^〕]+)〕$")  # 英文财报的单位：「In millions, except per share amounts〔百万美元〕」


def closest(phrase: str, item: dict) -> str:
    """普通出处点开看到的那一句：那一段里和正文这半句最像的。英文段落和中文没法比，是空的。"""
    if not ask_quotes.squash(phrase):
        return ""
    best = (0.0, "")
    for key in ("text", "before", "after"):
        ratio, sentence = ask_quotes.closest_sentence(phrase, _prose(item, key))
        # 前后文里的要明显更像才用。
        if ratio > best[0] + (0 if key == "text" else 0.1):
            best = (ratio, sentence)
    said = " ".join(best[1].split())
    if best[0] < ALIKE or not re.search(r"[一-鿿]", said):
        return ""
    return said if len(said) <= FOLD_CHARS else said[:FOLD_CHARS].rstrip("，、；：") + "……"


def _prose(item: dict, key: str) -> str:
    """财报里只留成句的话：表名、页码、表里的一行和正文比不出像不像。"""
    text = item.get(key) or ""
    return "\n".join(line for line in text.split("\n") if "。" in line) if item.get("official") else text


def filing_cells(said: str, before: str, items: list[dict]) -> dict[int, dict]:
    """said 里的数写在这几条财报的哪几格：{编号: {"rows": ["收益：2025年 37,120,052"], "unit": "人民币千元"}}。

    一个数只取一格。before 是这句话和它前面的字，刚说过的那一年的优先，都不是的取排在前面的。
    """
    cells = [cell for item in items for cell in _cells(item)]
    # 「2024 年……2025 年收了 371 亿元」：后说的那一年排在前面。
    years = list(dict.fromkeys(reversed(_YEAR.findall(before))))
    picked: set[int] = set()
    for number in unmatched_numbers(said, set()):
        fits = [
            (next((rank for rank, year in enumerate(years) if year in cell["name"]), len(years)), at)
            for at, cell in enumerate(cells)
            if not unmatched_numbers(number.label, cell["numbers"]) or ask_numbers.same(number, said, cell["numbers"])
        ]
        if fits:
            picked.add(min(fits)[1])
    found: dict[int, dict] = {}
    for at in sorted(picked):
        cell = cells[at]
        shown = found.setdefault(cell["n"], {"rows": [], "unit": cell["unit"]})
        # 同一行的两格写在一起。
        if shown["rows"] and shown["rows"][-1].startswith(f"{cell['label']}："):
            shown["rows"][-1] += f"；{cell['name']}"
        else:
            shown["rows"].append(f"{cell['label']}：{cell['name']}")
    return found


def _cells(item: dict) -> list[dict]:
    """财报一段里的每一格：{"n", "label", "name", "unit", "numbers"}。一行写成「行名：2025年 12；2024年 10」。"""
    out: list[dict] = []
    caption = ""
    for line in (item.get("text") or "").split("\n"):
        if line.startswith("（") and line.endswith("）"):
            caption = line
            continue
        first, *rest = line.split("；")
        label, sep, first = first.rpartition("：")
        if not sep or "。" in line:
            continue
        said = caption.strip("（）")
        added = _ADDED.search(said)
        unit = added[1] if added else next((part for part in re.split(r"[，：]", said) if _UNIT.search(part)), "")
        for name in (first, *rest):
            numbers = _filing_numbers(f"〔第 1 页〕\n{caption}\n{label}：{name}")
            out.append({"n": int(item["n"]), "label": label, "name": name.strip(), "unit": unit, "numbers": numbers})
    return out


def byline(item: dict) -> str:
    """谁说的。采访里全是受访的人在说的写他，后面注明是哪位作者的访谈；两个人的话都有的，两个都写（speakers.told_by）。
    另成一栏的（bylines）写那一栏的名字。"""
    author, guest = item.get("column") or item.get("author") or "", item.get("guest") or ""
    if not guest:
        return author
    return f"{guest}（{author} 访谈）" if item.get("alone") else f"{author} 访谈 {guest}"


def origin(item: dict, *, unit: str = "", titled: bool = False) -> str:
    """出自哪里：「作者 · 日期」。titled 时前面写上标题。财报总写标题和第几页，表里摘的几格再写单位。"""
    if item.get("official"):
        page = _PAGE.match(item.get("text") or "")
        parts = [f"《{item.get('title') or ''}》" + (f"第 {page[1]} 页" if page else ""), unit]
    else:
        title = f"《{item['title']}》" if titled and item.get("title") else ""
        parts = [title, byline(item), item.get("date") or ""]
    return " · ".join(part for part in parts if part)
