"""两个数写法不一样、意思一样的，认得出来；回答里写的式子，由程序重算。

问库的回答先由规则核一遍数字（ask_quotes.review），挑出来的交给模型对着资料改。规则冤枉一句，模型就把好好的一句改回
资料的样子：12-23 试写，「每收 100 元剩 32 元毛利」改成了「毛利率 32.4%」，「卖到 129 元」丢了「元」。翻了 24 篇初稿，
规则报的 34 处里有二十来处是这样冤枉的。

这里只管两个数是不是同一个数，认得这几种：
- 口语里的价钱不写单位：「薪资只给到 9000」「179 的降到 159」；
- 「30 多」「近 7 万」「约」「左右」，和四舍五入；
- 百分之几讲成每 100 元几元，涨百分之几百讲成几倍；
- 从旁边的式子算出来的：结果换成百分比、去了零头；
- 表头写着单位的表格：「收入（亿元）」下面的 187.1。
说的是不是同一件事，规则看不出来，由模型对着资料看（ask_verify）。
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from decimal import Decimal, InvalidOperation

from researchlib.financial_evidence import Number, numbers

# —— 同一个数的几种写法 ——

MONEY = frozenset({"元", "USD", "HKD", "TWD", "EUR", "GBP", "JPY"})
_SAME_UNIT = {"CNY": "元"}
# 上万的金额常不写单位（「其中 3493 亿不能取消」），数值对上就算；小的数要看后面跟着什么字，见 unmarked。
_BIG = 10**4
# 没写单位的数后面跟着这些字，数的是别的东西（「库存 28 天」「350 名艺术家」），不当价钱。
_COUNTED = (
    "个名位人家次天周年月日号分秒时点岁件款种条只台部辆座间层楼集章页篇期届代级倍成折度吨斤克米里平亩股手单笔字句词本册"
    "张片颗粒支枝根瓶杯碗盒箱袋轮场局国省市城店户口"
)
_UNMARKED = re.compile(
    r"(?<![\d.,/年第\-–~～])(?<!\d[:：])(\d{1,3}(?:,\d{3})+|\d{2,6}(?:\.\d+)?|\d\.\d+)(?![\d:：/]|\.\d|,\d)"
    rf"(?!\s*[{_COUNTED}万亿千百%％‰A-Za-z])"
)
_DIGITS = re.compile(r"\d[\d,]*(?:\.\d+)?|\.\d+")
_MORE = re.compile(r"\s*(?:万亿|[亿万千百])?\s*(?:[多余几]|[倍元%％]\s*多|[^\s，。；、|]{0,3}(?:出头|以上))")
_LESS = re.compile(r"(?:近|不到|不足|差不多)\s*$")
_ROUGHLY = re.compile(r"(?:约|大概|差不多)\s*$")
_ROUGHLY_AFTER = re.compile(r"[^，。；、|]{0,5}(?:左右|上下)")
_HUNDRED = re.compile(r"(?:100|一百)\s*(?:元|块|美元|美金|港元|欧元)")
_HEADER_UNIT = re.compile(
    r"[（(]\s*(?P<unit>(?:万亿|[亿万千百])?\s*(?:元|美元|美金|港元|人民币|欧元|日元|%|％|倍|个百分点)|万亿|[亿万])\s*[）)]\s*$"
)
_CELL_NUMBER = re.compile(r"\s*(?:约|近|超)?\s*[+\-−]?\d[\d,]*(?:\.\d+)?\s*$")
# 「| 每收 100 元 | 进货 | 费用 | 剩下 |」：一笔账怎么分的，页面照它画成条（ask_figures.split）。
_PER_HUNDRED = re.compile(r"\|?\s*每[^\d|]{0,6}(?:100|一百)\s?(?P<unit>元|块|美元|美金|港元|欧元)")
# 一行加起来和 100 差这么多以内的，是四舍五入。
SLACK = 2
_WHOLE = Decimal("0.5")


def unmarked(text: str) -> frozenset[Decimal]:
    """资料里没写单位、又看不出在数别的东西的数：「薪资只给到 9000，」「4.9 包邮」，多半是省了「元」的价钱。"""
    found = {Decimal(match[1].replace(",", "")) for match in _UNMARKED.finditer(text or "")}
    return frozenset(value for value in found if not 1990 <= value <= 2039)


def is_split(header: str) -> bool:
    """这一行是不是「| 每收 100 元 | 进货 | 费用 | 剩下 |」这种表头。"""
    return bool(_PER_HUNDRED.match(header or ""))


def per_hundred(text: str) -> bool:
    """这一段是不是在讲 100 元怎么分：「每收 100 元，剩 32 元毛利」。"""
    return bool(_HUNDRED.search(text or ""))


def span(
    number: Number, text: str, *, loose: Decimal = Decimal("0.01"), least: Decimal = Decimal(0)
) -> tuple[Decimal, Decimal]:
    """正文里写的这个数，原来可能是从多少到多少。

    前后没有别的字的，是四舍五入的范围，差得不超过这个数的 loose，least 是至少容得下差多少。「30 多」是 30 到 40，
    「近 7 万」往下放宽，「约」「左右」两边都放宽。
    """
    value = abs(number.value)
    if not value:
        return value, value
    step = Decimal(10) ** value.normalize().as_tuple().exponent
    below = above = min(step / 2, max(value * loose, least))
    digits = _DIGITS.search(number.label)
    for match in re.finditer(rf"(?<![\d.]){re.escape(digits[0])}(?!\.?\d)", text or "") if digits else ():
        before, after = text[max(0, match.start() - 4) : match.start()], text[match.end() : match.end() + 8]
        if _MORE.match(after):
            above = max(above, step)
        if _LESS.search(before):
            below = max(below, min(step, value * Decimal("0.15")))
        if _ROUGHLY.search(before) or _ROUGHLY_AFTER.match(after):
            wide = min(step / 2, value * Decimal("0.05"))
            below, above = max(below, wide), max(above, wide)
    return value - below, value + above


def same(
    number: Number, text: str, pairs: Iterable[tuple], bare: Iterable[Decimal] = (), *, hundred: bool = False
) -> bool:
    """资料里有没有这个数，写法可以不一样。

    pairs 是资料里的 {(数值, 单位)}，财报里换算过单位的后面多一个「约」（citecheck._filing_numbers）；
    bare 是资料里没写单位的（unmarked），hundred 是这一段在讲 100 元怎么分。
    """
    unit, value = _SAME_UNIT.get(number.unit, number.unit), abs(number.value)
    exact = span(number, text)
    # 换了个讲法的，零头去得多一些：毛利率 32.4% 讲成剩 32 元，涨 204.4% 讲成 3 倍。100 元怎么分的，写到整元。
    shared = span(number, text, loose=Decimal("0.02"), least=_WHOLE if hundred else Decimal(0))
    for other, other_unit, *_ in pairs:
        other, other_unit = abs(other), _SAME_UNIT.get(other_unit, other_unit)
        (low, high), found = exact, ()
        if other_unit == unit:
            found = (other,)
        elif value >= _BIG and (not unit and other_unit in MONEY or unit in MONEY and not other_unit):
            found = (other,)
        elif unit == "倍" and other_unit == "%":
            (low, high), found = shared, (other / 100, other / 100 + 1)
        elif unit == "%" and other_unit == "倍":
            (low, high), found = shared, (other * 100, (other - 1) * 100)
        elif hundred and other_unit == "%" and value <= 100 and (not unit or unit in MONEY):
            (low, high), found = shared, (other,)
        if any(low <= item <= high for item in found):
            return True
    return unit in MONEY and value in bare


def with_units(row: str, header: str) -> str:
    """表格的一行，光写着数的格子补上单位。单位写在这一列的表头、这一行开头那一格，或者左上角那一格里。"""
    names, cells = header.split("|"), row.split("|")
    corner = _PER_HUNDRED.match(header) or _HEADER_UNIT.search(header.strip().removeprefix("|").split("|")[0])
    own = next((match for cell in cells if cell.strip() and (match := _HEADER_UNIT.search(cell))), None)
    for index, cell in enumerate(cells):
        if not _CELL_NUMBER.match(cell):
            continue
        unit = (_HEADER_UNIT.search(names[index]) if index < len(names) else None) or own or corner
        if unit:
            cells[index] = f" {cell.strip()}{unit['unit'].replace(' ', '')} "
    return "|".join(cells)


def hundred_total(row: str, header: str) -> Decimal | None:
    """「每收 100 元」的表，补过单位的这一行加起来是多少。别的表、有一格写着百分比或者别的字，是 None。"""
    if not _PER_HUNDRED.match(header):
        return None
    total = Decimal(0)
    for cell in row.strip().strip("|").split("|")[1:]:
        found = list(numbers(cell))
        if cell.strip() and (len(found) != 1 or found[0].unit not in MONEY):
            return None
        total += found[0].value if found else 0
    return total


# —— 式子 ——

_SCALE = {"": 1, "百": 100, "千": 1000, "万": 10**4, "亿": 10**8, "万亿": 10**12, "%": Decimal("0.01")}
_SUM_TOKEN = re.compile(
    r"\s*(?:(?P<num>\d+(?:[,，]\d{3})*(?:\.\d+)?)\s*(?P<scale>万亿|亿|万|千|百|%|％)?(?P<unit>[^\d\s+\-−–*×·/÷^()（）=≈]*)"
    r"|(?P<op>\*\*|[+\-−–*×·/÷^()（）]))"
)
_OPS = {"−": "-", "–": "-", "×": "*", "·": "*", "÷": "/", "**": "^", "（": "(", "）": ")"}


def _tokens(text: str) -> list | None:
    found: list = []
    position = 0
    text = text.strip()
    while position < len(text):
        match = _SUM_TOKEN.match(text, position)
        if not match or match.end() == position:
            return None
        position = match.end()
        if match["num"]:
            value = Decimal(re.sub(r"[,，]", "", match["num"]))
            found.append(value * _SCALE[(match["scale"] or "").replace("％", "%")])
        else:
            found.append(_OPS.get(match["op"], match["op"]))
    return found


def compute(text: str) -> Decimal | None:
    """算一个只有数、加减乘除、乘方和括号的式子。写法认不出、除以零、乘方太大都是 None。"""
    tokens = _tokens(text)
    if not tokens or len(tokens) > 60:
        return None
    position = 0

    def peek():
        return tokens[position] if position < len(tokens) else None

    def take():
        nonlocal position
        position += 1
        return tokens[position - 1]

    def atom() -> Decimal:
        token = take() if peek() is not None else None
        if token == "(":
            value = total()
            if (take() if peek() is not None else None) != ")":
                raise ValueError
            return value
        if token == "-":
            return -atom()
        if not isinstance(token, Decimal):
            raise ValueError
        return token

    def power() -> Decimal:
        base = atom()
        if peek() == "^":
            take()
            exponent = power()
            if abs(exponent) > 60 or abs(base) > 10**13:
                raise ValueError
            return Decimal(str(float(base) ** float(exponent)))
        return base

    def product() -> Decimal:
        value = power()
        while peek() in ("*", "/"):
            value = value * power() if take() == "*" else value / power()
        return value

    def total() -> Decimal:
        value = product()
        while peek() in ("+", "-"):
            value = value + product() if take() == "+" else value - product()
        return value

    try:
        value = total()
    except (ValueError, InvalidOperation, ArithmeticError, OverflowError):
        return None
    return value if position == len(tokens) else None


_ABOUT = re.compile(r"≈|约等于|约=|=约|大约|约|近|左右|多(?=[万亿]|$)")


def _rounding(text: str) -> Decimal:
    """右边写的那个数，最后一个不是零的数位代表多大：6700 万是 100 万，0.5 是 0.1。"""
    match = re.search(r"(\d+(?:[,，]\d{3})*)(?:\.(\d+))?\s*(万亿|亿|万|千|百|%|％)?", text)
    if not match:
        return Decimal(0)
    scale = Decimal(_SCALE[(match[3] or "").replace("％", "%")])
    if match[2]:
        return scale / (10 ** len(match[2]))
    digits = re.sub(r"[,，]", "", match[1])
    return scale * 10 ** (len(digits) - len(digits.rstrip("0"))) if digits.strip("0") else scale


def sum_parts(text: str) -> tuple[Decimal | None, Decimal | None, Decimal]:
    """「65/0.1=650」拆开：(左边算出来的, 右边写的, 两边最多能差多少)。

    写成整数、整百万的，差在半个数位以内算对；写着「约」「多」的放宽到百分之三。
    """
    about = bool(_ABOUT.search(text or ""))
    left, sign, right = re.sub(r"≈|约等于", "=", text or "").partition("=")
    left, right = _ABOUT.sub("", left), _ABOUT.sub("", right)
    value, written = compute(left), compute(right) if sign else None
    if written is None:
        return value, None, Decimal(0)
    unit = _rounding(right) * Decimal("0.55")
    if value is not None and re.search(r"[%％]", left) and not re.search(r"[%％]", right) and (
        "百分点" in right or abs(value * 100 - written) <= abs(written) / 10
    ):
        # 「20%-12%=8个百分点」「20%-12%=8」：左边是 0.08，右边的 8 也按百分之几算。
        written, unit = written / 100, unit / 100
    share = abs(written) * Decimal("0.03")
    allowed = max(unit, share) if about else max(min(unit, share), abs(written) * Decimal("0.005"))
    return value, written, allowed


def split_sums(text: str) -> list[str]:
    """一个标记里写了几个式子的拆开：「100-12=88；12-9=3」。数里的千分位逗号不拆。"""
    found: list[str] = []
    for part in re.split(r"[；;]", text or ""):
        several = len(re.findall(r"[=≈]", part)) > 1
        found += re.split(r"[，、,]", part) if several else [part]
    return [part.strip() for part in found if part.strip()] or [text]


def sum_problem(text: str) -> str:
    """式子有什么不对，没有就是空字符串。"""
    for part in split_sums(text):
        left, right, allowed = sum_parts(part)
        if left is None or right is None:
            return f"式子「{part}」看不懂，写成 [算：式子=结果]，只用数、加减乘除、括号和 ^"
        if abs(left - right) > allowed:
            return f"式子「{part}」算错了，左边等于 {_readable(left)}"
    return ""


def _readable(value: Decimal) -> str:
    for scale, name in ((10**8, " 亿"), (10**4, " 万")):
        if abs(value) >= scale:
            return f"{float(value / scale):.4g}{name}"
    return f"{float(value):.4g}"


def from_sum(number: Number, text: str, formula: str, *, hundred: bool = False) -> bool:
    """正文里的这个数是不是旁边那个式子里的：式子里写着的，或者算出来的结果换了个写法（0.582 是 58%，1.046 是涨了
    4.6%）。式子里的数常不写单位（「650 美元」对着 650，「333 亿元」对着 333），数值和写出来的数字有一样对上就算。
    """
    digits = _DIGITS.search(number.label)
    written = Decimal(digits[0].replace(",", "")) if digits else Decimal(0)
    scales = {Decimal(1), abs(number.value) / written if written else Decimal(1)}
    low, high = span(number, text, loose=Decimal("0.1"), least=_WHOLE if hundred else Decimal(0))
    found: list[Decimal] = []
    for part in split_sums(formula):
        tokens = _tokens(re.sub(r"[=≈]", "+", part)) or []
        inner = [compute(group) for group in re.findall(r"[(（]([^()（）]+)[)）]", part)]
        for item in [*tokens, *inner]:
            found += [item, item * 100] if isinstance(item, Decimal) else []
        for result in sum_parts(part)[:2]:
            found += [result, result * 100, (result - 1) * 100] if result is not None else []
    return any(low <= abs(item) * scale <= high for item in found for scale in scales)
