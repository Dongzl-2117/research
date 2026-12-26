"""财报文字的写法：繁体换成简体，中文数字的日期换成阿拉伯数字。

库里别的文章都是简体。港交所公告的中文版是繁体，「二零二六年九月三十日」这样写日期：照原样入库，
搜「2026 年存货周转」一条也找不到。数字、金额、标点以外的字不动。
"""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache
from pathlib import Path

_TABLE = Path(__file__).with_name("t2s.tsv")
# 「著」作「着」用的时候（随著、意味著）换成「着」；著作、著名、显著不动。
_ZHE = re.compile(r"(?<=[随沿味朝伴接靠绕顺])著(?![作名者称述])|(?<=本)著(?=[以对为「“])")
_QUOTES = str.maketrans({"「": "“", "」": "”", "『": "‘", "』": "’"})
_DIGITS = {c: str(i) for i, c in enumerate("零一二三四五六七八九")} | {"〇": "0"}
_YEAR = re.compile(
    r"(?<![零〇一二三四五六七八九十百千万])([一二][零〇一九][零〇一二三四五六七八九]{2})"
    r"(?=\s*(?:年|[/／╱]|財|财|[上下]半年|全年|$))")
# 「二零二三至二零二四年」「二零二三、二零二四及二零二五年」：只有末一个写着「年」，换好它再往前一个个换
_YEAR_THEN = re.compile(
    r"(?<![零〇一二三四五六七八九十百千万])([一二][零〇一九][零〇一二三四五六七八九]{2})"
    r"(?=\s*(?:[至到及和與与、]|[-–—~～])\s*(?:19|20)\d\d(?!\d))")
_MONTH_DAY = re.compile(
    r"(?<![零〇一二三四五六七八九十第])(十[一二]?|[一二三四五六七八九])月((?:[二三]?十)?[一二三四五六七八九]?)日")
_YEAR_MONTH = re.compile(r"(?<=\d{4}年)(十[一二]?|[一二三四五六七八九])月")
_YEAR_YEAR = re.compile(r"(?<=\d{4}[/／╱])([零〇一二三四五六七八九]{2,4})(?=年|财|財)")


@lru_cache(maxsize=1)
def _tables() -> tuple[dict[int, str], dict[str, str], re.Pattern[str]]:
    chars: dict[int, str] = {}
    phrases: dict[str, str] = {}
    for line in _TABLE.read_text(encoding="utf-8").splitlines():
        if line.startswith("#") or "\t" not in line:
            continue
        old, new = line.split("\t")
        if len(old) == 1:
            chars[ord(old)] = new
        else:
            phrases[old] = new
    pattern = re.compile("|".join(re.escape(key) for key in sorted(phrases, key=len, reverse=True)))
    return chars, phrases, pattern


def simplify(text: str) -> str:
    """繁体换成简体。先换词（憑藉、反覆），剩下的逐字换。"""
    if not text or text.isascii():
        return text
    # 兼容区里的重复字（「易」有两个码位，看着一样，搜不到）先归到常用的那个。
    text = "".join(unicodedata.normalize("NFKC", c) if "\uf900" <= c <= "\ufaff" else c for c in text)
    chars, phrases, pattern = _tables()
    out: list[str] = []
    position = 0
    for match in pattern.finditer(text):
        out.append(text[position:match.start()].translate(chars))
        out.append(phrases[match.group()])
        position = match.end()
    out.append(text[position:].translate(chars))
    return _ZHE.sub("着", "".join(out).translate(_QUOTES))


def _number(text: str) -> int:
    """「三十一」「十二」「九」这样的数，只到两位。"""
    if "十" not in text:
        return int("".join(_DIGITS[c] for c in text))
    tens, _, ones = text.partition("十")
    return (int(_DIGITS[tens]) if tens else 1) * 10 + (int(_DIGITS[ones]) if ones else 0)


def arabic_dates(text: str) -> str:
    """「二零二六年九月三十日」写成「2026年9月30日」。只动日期，「三个月」「第三季度」照旧。"""
    if not re.search(r"[零〇一二三四五六七八九十]", text or ""):
        return text
    text = _YEAR.sub(lambda m: "".join(_DIGITS[c] for c in m.group(1)), text)
    text = _YEAR_YEAR.sub(lambda m: "".join(_DIGITS[c] for c in m.group(1)), text)
    while (earlier := _YEAR_THEN.sub(lambda m: "".join(_DIGITS[c] for c in m.group(1)), text)) != text:
        text = earlier
    text = _MONTH_DAY.sub(
        lambda m: f"{_number(m.group(1))}月{_number(m.group(2))}日" if m.group(2) else m.group(), text)
    return _YEAR_MONTH.sub(lambda m: f"{_number(m.group(1))}月", text)


def plain(text: str) -> str:
    return arabic_dates(simplify(text))
