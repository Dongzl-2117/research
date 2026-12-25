"""英文原文的 billion、million 写成中文时差了十倍、百倍的，照原文改回来。不调模型。

「$25.5 billion」该写 255 亿美元。模型写摘要、抽判断时偶尔照抄数字、只换单位，写成「25.5 亿美元」；也有小数点挪错位的，
「$630 million」写成 6300 万。12-25 把正式库的摘要和判断逐个数对了一遍，八千九百来个数里差了二十二处（译文有自己的
核对，一处没有）。

只改拿得准的：同样的数字在原文里配着英文单位、写的是钱，而现在写的这个大小原文里哪儿都没有：没有别的写法
（「half a billion」「5 亿」），也没有省了单位的（「10, 15, $20 billion」里的 10）。拿不准的不动。中文文章不核：
数是照抄的，写法又多（「2100w」「二十来个亿」），碰上一处英文金额反而会改错。
"""

from __future__ import annotations

import re
from collections.abc import Callable
from decimal import Decimal

from researchlib.translate.language import article_is_chinese

_ENGLISH = {
    "trillion": 10**12, "tn": 10**12, "t": 10**12, "billion": 10**9, "bn": 10**9, "b": 10**9,
    "million": 10**6, "mn": 10**6, "mm": 10**6, "m": 10**6, "thousand": 1000, "k": 1000,
}
_CHINESE = {
    "万亿": 10**12, "千亿": 10**11, "百亿": 10**10, "十亿": 10**9,
    "亿": 10**8, "千万": 10**7, "百万": 10**6, "万": 10**4,
}
_ONES = "one two three four five six seven eight nine".split()
_TEENS = "ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
_TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
_WORDS = {
    **{word: at for at, word in enumerate(_ONES, 1)}, **{word: at for at, word in enumerate(_TEENS, 10)},
    **{word: at * 10 for at, word in enumerate(_TENS, 2)}, "a": 1, "an": 1, "couple": 2, "few": 3, "dozen": 12,
}
_NUMBER = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
_BIG = r"trillion|billion|million|thousand"
_SIGN = r"(?:(?:US|HK|NT|C|A)?\$|[€£¥]|\b(?:USD|RMB|CNY|HKD|EUR|GBP))\s*"
# 「$25.5 billion」「$10+ billion」「$10-15 billion」「$100-billion-dollar」「25.5B」。
_WRITTEN = re.compile(
    rf"(?<![\w.,])(?P<sign>{_SIGN})?(?:(?P<low>{_NUMBER})\s*(?:to|or|and|[-–—])\s*(?:{_SIGN})?)?(?P<number>{_NUMBER})"
    rf"\s*\+?\s*(?:[-–]?\s*plus)?\s*[-–]?\s*(?P<unit>{_BIG}|tn|bn|mn|mm|[tbmk])(?![A-Za-z0-9])"
    r"(?P<after>[-–\s]*(?:US\s+)?(?:dollars?|yuan|renminbi|euros?|pounds?|USD|RMB)\b)?", re.I,
)
_SPELLED = re.compile(
    rf"\b(?P<first>half an?|{'|'.join(_WORDS)})(?:[ -](?P<ones>{'|'.join(_ONES)}))?(?: of)?"
    rf"(?:[ -](?P<times>hundred|dozen))?(?P<half> and a half)?[ -](?P<unit>{_BIG})s?\b(?P<tail> and a half)?", re.I,
)
_BARE = re.compile(rf"(?<![\w.,]){_NUMBER}(?![\d,]*\d)")
# 网址里的日期、编号不是在说大小。
_URL = re.compile(r"(?:https?://|www\.)\S+")
_YEAR = re.compile(r"(?:19|20)\d\d")
# 一个大数前面这么多个字以内、中间没断句的数，可能省了同一个单位。
_NEARBY = 40
_BREAK = re.compile(r"[.;:!?\n]\s")
_MONEY = r"(?:美元|美金|港元|港币|人民币|欧元|英镑|日元|新台币|元)"
_AMOUNT = re.compile(
    rf"(?:(?P<low>{_NUMBER})(?P<to>\s*[-–—~～至到]\s*))?(?P<number>{_NUMBER})(?P<gap>\s*)(?P<more>[多余]?)"
    rf"(?P<unit>{'|'.join(_CHINESE)})(?P<money>\s*{_MONEY})?"
)
# 「800 亿美元（含某某 10 亿）」「10 亿至 15 亿美元」：这个数自己没写是钱，同一小句的前面、紧接着的下一个数写了。
_MONEY_BEFORE = re.compile(rf"{_MONEY}[^，。；、！？\n]{{0,12}}$")
_MONEY_NEXT = re.compile(rf"\s*[-–—~～至到]\s*{_NUMBER}\s*[多余]?(?:{'|'.join(_CHINESE)})\s*{_MONEY}")


def _value(raw: str) -> Decimal:
    return Decimal(raw.replace(",", ""))


def _read(source: str) -> tuple[set[Decimal], dict[Decimal, dict[int, bool]]]:
    """原文里有的大小，和每个数字配着哪几个英文单位、有没有一处写明是钱。"""
    sizes: set[Decimal] = set()
    written: dict[Decimal, dict[int, bool]] = {}
    for match in _WRITTEN.finditer(source):
        unit = _ENGLISH[match["unit"].lower()]
        for raw in filter(None, (match["low"], match["number"])):
            sizes.add(_value(raw) * unit)
            units = written.setdefault(_value(raw), {})
            units[unit] = units.get(unit, False) or bool(match["sign"] or match["after"])
        before = source[max(0, match.start() - _NEARBY):match.start()]
        for bare in _BARE.finditer(before):
            if not _BREAK.search(before, bare.end()) and not _YEAR.fullmatch(bare[0]):
                sizes.add(_value(bare[0]) * unit)
    for match in _SPELLED.finditer(source):
        first = match["first"].lower()
        number = Decimal("0.5") if first.startswith("half") else Decimal(_WORDS[first])
        number += _WORDS.get((match["ones"] or "").lower(), 0)
        number *= {"hundred": 100, "dozen": 12}.get((match["times"] or "").lower(), 1)
        number += Decimal("0.5") if match["half"] or match["tail"] else 0
        sizes.add(number * _ENGLISH[match["unit"].lower()])
    for match in _AMOUNT.finditer(source):
        sizes.update(_value(raw) * _CHINESE[match["unit"]] for raw in filter(None, (match["low"], match["number"])))
    sizes.update(_value(match[0]) for match in _BARE.finditer(source) if _value(match[0]) >= _CHINESE["万"])
    return sizes, written


def _said(size: Decimal, digits: int, sizes: set[Decimal]) -> bool:
    """这个大小原文里有没有。写的是几位有效数字，就容得下几位的四舍五入。"""
    slack = {1: Decimal("0.051"), 2: Decimal("0.0101")}.get(digits, Decimal("0.0051"))
    return any(abs(size - one) <= slack * max(size, one) for one in sizes)


def _figures(number: Decimal) -> tuple[int, ...]:
    """有效数字：630 和 6300 都是（6, 3）。"""
    return number.normalize().as_tuple().digits


def _shown(number: Decimal) -> str:
    return f"{number.normalize():f}"


def fixer(source: str) -> Callable[[str], str]:
    """照这篇原文改的：交给它一段中文，差了十倍、百倍的金额改好交回来，别的一字不动。原文只数一遍。"""
    sizes, written = _read(_URL.sub(" ", source)) if source and not article_is_chinese(source) else (set(), {})

    def meant(number: Decimal) -> dict[Decimal, bool]:
        """原文里这个数该是多大、是不是钱。没有一模一样的数字，就找小数点挪了位置的（只有一位的太容易碰巧，不认）。"""
        same = _figures(number)
        near = [number] if number in written else [one for one in written if len(same) > 1 and _figures(one) == same]
        found: dict[Decimal, bool] = {}
        for one in near:
            for unit, money in written[one].items():
                found[one * unit] = found.get(one * unit, False) or money
        return found

    def fix(text: str) -> str:
        if not text or not written:
            return text

        def put(match: re.Match) -> str:
            number, unit = _value(match["number"]), _CHINESE[match["unit"]]
            if _said(number * unit, len(_figures(number)), sizes):
                return match[0]
            here = match["money"] or _MONEY_BEFORE.search(text[:match.start()]) or _MONEY_NEXT.match(text, match.end())
            found = meant(number) if here else {}
            if len(found) != 1 or not all(found.values()):
                return match[0]
            right, = found
            name = next((one for one in ("万亿", "亿", "万") if right >= _CHINESE[one]), "")
            step = _CHINESE.get(name, 1)
            low = _shown(_value(match["low"]) * right / number / step) + match["to"] if match["low"] else ""
            return f"{low}{_shown(right / step)}{match['gap']}{match['more']}{name}{match['money'] or ''}"

        return _AMOUNT.sub(put, text)

    return fix
