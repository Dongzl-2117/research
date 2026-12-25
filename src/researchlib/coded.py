"""字母、数字、汉字挨着写的：iPhone 17、GPT-5、Model Y、00 后、4S 店、600 块。

读者在手机上连着打，文章里多半隔着一个空格或者连字符，几位作者写法还不一样：晚点写「00 后」「600 块」，方伟两种都写。
照读者打的那几个字去对，「iPhone17」「00后」「4S店」一段也对不上，页面上说没写到；隔开打的「iPhone 17」「GPT-5」，数字
又当零碎扔了，第一页 20 段里只有六七段写着它（12-25 早上在线上数的）。
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Mapping

# 汉字和字母、数字交界的地方。
EDGE = re.compile(r"(?<=[\u3400-\u9fff])(?=[A-Za-z0-9])|(?<=[A-Za-z0-9])(?=[\u3400-\u9fff])")
# 字母、数字后面带着一个汉字的：「600 块」「A 股」。索引把这个字和后一个单字拼成一截（「600 块的」是「600」「块的」）。
ONE_AFTER = re.compile(r"[A-Za-z0-9] ?[\u3400-\u9fff]$")

# 名字和后面的数、字母：「iPhone 17」「GPT-4o」「Model Y」。
_NUMBERED = re.compile(
    r"(?<![A-Za-z0-9&./])([A-Za-z]{2,12})([ -]?)(\d{1,4}(?:\.\d{1,2})?[oesc]?)(?![A-Za-z0-9]|[.,:-]\d)"
    # 「iPhone 10 亿用户」「Windows 10 年变了什么」说的是多少。
    r"(?! ?(?:[%％亿万倍]|千(?!问)|百(?!度)|年(?![底初销度])))", re.IGNORECASE)
_LETTERED = re.compile(
    r"(?<![A-Za-z0-9&./])(?:([A-Za-z]{3,12})( )([A-HJ-Zb-hj-z])|([A-Za-z]*[a-z])()([A-Z]))(?![A-Za-z0-9&'’.])"
    r"(?! ?[股端店轮级])")  # 「Costco A 股」的 A 跟着后面
_YEAR = re.compile(r"(?:19|20)\d\d")
# 这些后面的数说的是第几、多少倍、哪一季；英文句子里的「in 3 years」。
_COUNTS = frozenset(
    "pe pb ps peg roe roa roic eps gdp cpi ppi pmi top no vs fy last next past first over about"
    " an the and or of to in on at by for from with than under is are was as it if so but not be".split())
# 后面跟着这些的，写的是多少：「OpenAI 100 亿美元」「Costco 900 多家店」「小米 8 月交付」「Amazon 10 years ago」。
_UNIT = (
    "(?:[%％亿万千百元块倍日号款台辆岁天次条折季秒余股端店轮级瓶箱盒袋杯套件只张部场层间座种项篇吨克度]"
    "|多(?!少)|分(?!析)|成(?!本)|点(?!评)|年(?![底初销度])|月(?!销)|个(?!人)|家(?!族)|位(?!置)|名(?!字)|人(?!气)|期(?!待)"
    "|周(?!边)|米(?!粉)|小时|公里|公斤|财年"
    "|(?:m|b|tr)illion|percent|year|month|week|day|hour|minute|time|people)")
_ALONE = rf"(?![A-Za-z0-9]|[.,:-]\d)(?! ?{_UNIT})"
# 中文牌子后面的一两位数，和「茅台 1935」。再长的数自己就能找：「极氪 001」的 001。
_AFTER_A_NAME = re.compile(rf" ?(\d{{1,2}}|19[0-7]\d){_ALONE}")

# 几个名字连着打的，从中间隔开：「DeepSeekV4」「DeepSeek-V4」「iPhone17Pro」。系统名字里的 OS（macOS 26）不算。
_JOINED = re.compile(
    r"(?<=[A-Za-z]{2}[a-z])-?(?=(?!OS)[A-Z]{1,2}\d)|(?:(?<=[A-Za-z]\d)|(?<=[A-Za-z]\d\d))(?=[A-Z][a-z]{2})")
# 隔开以后后面的那一截。
_CODE = re.compile(r"[A-Za-z]{1,2}\d{1,3}(?:\.\d{1,2})?")
# 「A 股」「B 端」「4S 店」：一个字母带着一个字。
_LETTER = r"\d?[A-Za-z](?= ?(?:股(?![东权份])|端(?!口)|店(?![铺员])|轮(?!胎)|级(?!别)))"
# 照着文章隔开打的，合回去再切词：「600 块」「00 后」「A 股」。
_PARTED = re.compile(
    rf"(?<![A-Za-z0-9.])(?:(\d+(?:\.\d+)?) (?=[亿万千百元块倍点后岁折年月日个家人款台辆天次])|({_LETTER}) )")
# 切词以前整个拿出来的：「1000亿利润」会切成「亿利」「润」，「B端的」切成「端的」，「GB200」切成「GB」「200」。
_MONEY = "(?:美元|美金|港元|港币|日元|欧元|人民币|元|块)?"
WHOLE = re.compile(
    rf"(?<![A-Za-z0-9.])(?:\d{{3,}}(?:\.\d+)?(?:[百千万亿]+(?:倍|{_MONEY})|[倍点元块])"
    rf"|\d+(?:\.\d+)?[百千]?[万亿]+{_MONEY}|\d{{2}}(?:\.\d+)?倍|{_LETTER}[股端店轮级]"
    r"|[A-Za-z]{2,10}(?!(?:19|20)\d\d)\d{1,4}[A-Za-z]{0,2}(?![A-Za-z0-9.-]))")

# 哪一季。年份常常连着写在前面：「25Q3」「2026Q3」。
_QUARTER = re.compile(r"[Qq][1-4]")
_NTH = "一二三四"
# 哪一年的哪一季。两位数的年份后面要有「年」，或者紧跟着 Q：「iPhone 17 Q3 销量」不是 2017 年。
_OF_A_YEAR = re.compile(
    r"(?<![A-Za-z0-9.])(?:(?:20)?([12]\d) ?年 ?|20([12]\d) ?|([12]\d)(?=[Qq]))"
    r"(?:[Qq]([1-4])(?![A-Za-z0-9])|第?([一二三四1-4])季度)")

# 股票代码：「600519」「00700」「SH600519」。写着 .HK、.SH 的，公司的几个名字里就有（company_seed）。
_STOCK = re.compile(
    rf"(?<!\S)(?<![A-Za-z] )(?:(?:SH|SZ|HK) ?)?(\d{{4,6}})(?![A-Za-z0-9]|[.,:-]\w)(?! ?(?!股[价票息东权份]){_UNIT})",
    re.IGNORECASE)
_LISTED = re.compile(r"(\d{4,6})\.(?:HK|SH|SZ)")

# 「十倍股」也写「10 倍股」。
_TIMES = {
    "2": "两", "3": "三", "4": "四", "5": "五", "6": "六", "7": "七", "8": "八", "9": "九", "10": "十", "20": "二十",
    "30": "三十", "50": "五十", "100": "百", "1000": "千",
}
_IN_DIGITS = {spoken: digits for digits, spoken in _TIMES.items()}
_HOW_MANY_TIMES = re.compile(r"(\d+|[二两三四五六七八九]?[十百千]|[两三四五六七八九])(?=倍)")


def tidied(text: str) -> str:
    """读者打的一句话，几个名字连着的隔开，数和单位隔开的合上。"""
    return _PARTED.sub(lambda found: found[1] or found[2], _JOINED.sub(" ", text))


def listed(text: str, companies: Iterable[Mapping]) -> str:
    """光写着股票代码的，换成公司的名字，不然找到的是写着这串数的行情截图。

    「2015」多半是哪一年，写成「02015」的才是理想汽车。
    """
    if not _STOCK.search(text):
        return text
    codes = {
        found[1]: company["name_zh"]
        for company in companies for name in (company["ticker"], *(company["aliases"] or []))
        if name and (found := _LISTED.fullmatch(name)) and not _YEAR.fullmatch(found[1])
    }
    return _STOCK.sub(lambda found: codes.get(found[1], found[0]), text)


def named(text: str, names: Collection[tuple[int, int]] = ()) -> list[tuple[int, int, list[str]]]:
    """text 里像是型号的：从哪到哪，几种写法，读者打的那种在最前。是不是型号看库里写没写过（evidence）。

    names 是 text 里写着公司、牌子的那几截，中文名字后面跟着数的也算：「小米 17」「领克 03」。
    """
    found = []
    for start, end in names:
        number = None if text[end - 1].isascii() else _AFTER_A_NAME.match(text, end)
        if number is not None:
            # 「苹果 17」说的就是 iPhone 17。
            called = [text[start:end], *(["iPhone"] if text[start:end] == "苹果" else [])]
            ways = dict.fromkeys([
                text[start:number.end()], *(name + gap + number[1] for name in called for gap in (" ", ""))])
            found.append((start, number.end(), list(ways)))
    for pattern in (_NUMBERED, _LETTERED):
        for match in pattern.finditer(text):
            word, _gap, code = (part for part in match.groups() if part is not None)
            if word.lower() not in _COUNTS and not _YEAR.fullmatch(code):
                between = (" ", "-", "") if code[0].isdigit() else (" ", "")
                ways = dict.fromkeys([match[0], *(word + gap + code for gap in between)])
                found.append((match.start(), match.end(), list(ways)))
    return sorted(found)


def evidence(ways: list[str]) -> str:
    """库里写着这个型号的正则，给 SQL 的 ~ 用。

    后面跟着单位的不算（_UNIT）。英文名字里要有大写字母：「iPhone 17」是型号，「these 3」不是；而且只看隔开写的，读者
    连着打、库里也只连着写的（「SU7」）照一个词找就行。
    """
    if not ways[0][0].isascii():
        return f"(?:{'|'.join(ways)}){_ALONE}"
    told = [way for way in ways if re.search("[ -]", way)]
    either = "|".join(
        "".join(f"[{char.lower()}{char.upper()}]" if char.isalpha() else re.escape(char) for char in way[:-1])
        + re.escape(way[-1].upper() if len(re.split("[ -]", way)[-1]) == 1 else way[-1]) for way in told)
    return rf"(?<![A-Za-z0-9])(?=[a-z]*[A-Z])(?:{either}){_ALONE}"


def ways(word: str, text: str = "") -> list[str]:
    """汉字和字母、数字挨着的一个词，中间不空格、空一格两种写法，读者打的在最前。「十倍股」和「10倍股」也是一回事。

    text 是整句话。「DeepSeek R1」的 R1，文章里多半写成「DeepSeek-R1」，索引切成「DeepSeek-R」「1」，单找 R1 找不到它。
    """
    times = _HOW_MANY_TIMES.match(word)
    other = (_TIMES if word[0].isdigit() else _IN_DIGITS).get(times[1]) if times else None
    told = [word, *([other + word[times.end():]] if other else [])]
    found = [way for one in told for way in (one, " ".join(part.strip() for part in EDGE.split(one)))]
    if _CODE.fullmatch(word):
        before = re.search(rf"([A-Za-z]{{2,}}) {re.escape(word)}(?![A-Za-z0-9])", text)
        found.extend([f"{before[1]}-{word}"] if before else [])
    return list(dict.fromkeys(found))


def quarters(text: str) -> list[tuple[int, int, list[str]]]:
    """text 里写着哪一年哪一季的，从哪到哪，几种写法，读者打的在最前：「25Q3」也写「2025年第三季度」。"""
    found = []
    for start, end, year, quarter in _dated(text):
        code, said = f"Q{quarter}", f"{_NTH[quarter - 1]}季度"
        ways = [text[start:end], f"{year}{code}", f"{year} {code}"]
        ways += [f"{short}{gap}{code}" for short in (year % 100, year) for gap in ("", "年", " 年 ")]
        ways += [f"{year}{gap}{told}" for gap in ("年", " 年") for told in (said, f"第{said}")]
        found.append((start, end, list(dict.fromkeys(ways))))
    return found


def one_lookup(form: str) -> str:
    """form 是哪一年哪一季的一种写法，找它的 tsquery；别的是空的。几种写法合在一个里，一次找完：排先后的用时跟着词数走，
    一种一个地写，搜「腾讯26Q3」要多花半秒。"""
    for start, end, year, quarter in _dated(form):
        if (start, end) == (0, len(form)):
            code, said = f"'q{quarter}'", f"'{_NTH[quarter - 1]}季度'"
            return (f"'{year % 100}q{quarter}' | '{year}q{quarter}' | '{year}' <-> {code}"
                    f" | ('{year % 100}' | '{year}') <-> ('年' | '年第') <-> ({code} | {said})")
    return ""


def reported_in(text: str) -> set[int]:
    """text 里写的那几季，讲它的文章是哪几年写的：第四季度的业绩第二年才发。"""
    return {year + late for _start, _end, year, quarter in _dated(text) for late in range(1 + (quarter == 4))}


def _dated(text: str) -> list[tuple[int, int, int, int]]:
    found = []
    for match in _OF_A_YEAR.finditer(text):
        year, quarter = match[1] or match[2] or match[3], match[4] or match[5]
        found.append((
            *match.span(), 2000 + int(year), int(quarter) if quarter.isascii() else _NTH.index(quarter) + 1))
    return found


# 字母、数字，汉字不算。
_LATIN = re.compile(r"[^\W_\u3400-\u9fff]")


def bounded(form: str, escaped: str) -> str:
    """正则里「原样写着 form」，Python 和 Postgres 都认。escaped 是转义过的 form。

    两头是字母、数字的，再往外不能还是字母、数字：「1600 块」「1,600 块」不是「600 块」，「OpenAI」里没写「AI」。
    只有「Q3」前面能连着年份。
    """
    before = r"(?<![A-Za-z0-9])" if _LATIN.match(form[0]) else ""
    if form[0].isdigit():
        before += r"(?<!\d[.,])"
    elif _QUARTER.fullmatch(form):
        before = rf"(?:{before}|(?<={before}\d\d)|(?<={before}20\d\d))"
    return before + escaped + (r"(?![A-Za-z0-9])" if _LATIN.match(form[-1]) else "")
