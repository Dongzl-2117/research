"""问题里写的日子：「方伟昨天说了什么」「上周怎么说美团的」「12 月 21 日讲了什么」。

搜索页照它填「哪段时间」，只在那几天的文章里找。日子这几个字不拿去搜：写着「昨天」「12 月」的段落和问的没有关系，
12-25 搜「昨天讲了什么」，排在最前的是一篇 2017 年的。
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, timedelta

from researchlib.filings.asked import mentioned


@dataclass(frozen=True)
class When:
    # 哪几天，两头都算在内。只问最近的（「最近写了什么」）两头都是空的，从新到旧列。
    since: date | None
    until: date | None
    # 拿掉日子剩下的话。
    rest: str
    # 点了哪几位作者，全名。
    authors: tuple[str, ...] = ()
    # 除了日子和作者的名字没有别的要找：那几天的文章一篇一篇列出来。
    everything: bool = False


_DIGITS = dict(zip("一二三四五六七八九", range(1, 10), strict=True)) | {"两": 2}
_N = r"(?:\d{1,2}|[一二三]?十[一二三四五六七八九]?|[一二两三四五六七八九])"
_WEEKDAYS = "一二三四五六日"
_BACK = {"大前": 3, "前": 2, "昨": 1, "今": 0}
_LENGTHS = {"天": 1, "日": 1, "周": 7, "星期": 7, "礼拜": 7, "月": 30, "年": 365}
Days = tuple[date, date]


def _number(text: str) -> int:
    if text.isdigit():
        return int(text)
    tens, ten, ones = text.partition("十")
    return _DIGITS.get(tens, 1) * 10 + _DIGITS.get(ones, 0) if ten else _DIGITS[tens]


def _month(year: int, month: int) -> Days:
    after = date(year + month // 12, month % 12 + 1, 1)
    return date(year, month, 1), after - timedelta(days=1)


def _year(said: str | None, today: date) -> int | None:
    """「去年」「2025 年」「25 年」是哪一年，没写的是 None。"""
    if not said:
        return None
    if said in "今去前":
        return today.year - "今去前".index(said)
    return int(said) + (2000 if len(said) == 2 else 0)


def _a_day(match: re.Match, today: date) -> Days:
    """「12 月 21 日」「去年 6 月 18 号」。没写哪一年的，是已经过去的最近那一个。"""
    year, month, day = _year(match["year"], today), _number(match["month"]), _number(match["day"])
    found = date(year or today.year, month, day)
    if year is None and found > today:
        found = date(today.year - 1, month, day)
    return found, found


def _a_month(match: re.Match, today: date) -> Days:
    year, month = _year(match["year"], today), _number(match["month"])
    return _month(today.year - (month > today.month) if year is None else year, month)


def _a_year(match: re.Match, today: date) -> Days:
    """「2025 年」「去年」「去年上半年」。光写「下半年」的，是已经开始了的最近那一个。"""
    year, half = _year(match["year"], today), match["half"]
    if year is None:
        year = today.year - (half == "下" and today.month < 7)
    return date(year, 7 if half == "下" else 1, 1), _month(year, 6 if half == "上" else 12)[1]


def _that_month(match: re.Match, today: date) -> Days:
    """「这个月」「上个月」「上个月 21 号」。"""
    months = today.year * 12 + today.month - 1 - match["which"].count("上")
    since, until = _month(months // 12, months % 12 + 1)
    return (since.replace(day=_number(match["day"])),) * 2 if match["day"] else (since, until)


def _that_week(match: re.Match, today: date) -> Days:
    """「这周」「上周」「上上周」「上周三」「上周末」。一周从星期一算起。"""
    monday = today - timedelta(days=today.weekday() + 7 * match["which"].count("上"))
    first, last = {None: (0, 6), "末": (5, 6)}.get(match["day"]) or (_weekday(match["day"]),) * 2
    return monday + timedelta(days=first), monday + timedelta(days=last)


def _weekday(said: str) -> int:
    return _WEEKDAYS.index("日" if said == "天" else said)


def _a_weekday(match: re.Match, today: date) -> Days:
    """「周三」「周末」：最近的那一个，今天也算。"""
    weekend = match["day"] == "末"
    found = today - timedelta(days=(today.weekday() - (5 if weekend else _weekday(match["day"]))) % 7)
    return found, found + timedelta(days=weekend)


def _back(match: re.Match, today: date) -> Days:
    found = today - timedelta(days=_BACK[match["which"]])
    return found, found


def _lately(match: re.Match, today: date) -> Days:
    """「最近三天」「近两周」「过去半年」「这几天」：到今天为止的这么久。「前几天」从更早一天算起。"""
    unit, count = _LENGTHS[match["unit"]], match["count"]
    if count == "半":
        days = unit // 2
    else:
        days = unit * ((7 if unit == 1 else 3) if count == "几" else _number(count))
    return today - timedelta(days=max(days, 1) - (match["since"] != "前")), today


# 「如今年轻人」「以前年轻人」「过去年轻人」里没有今年、前年、去年；「目前天猫」「目前日本」里没有前天、前日。
_THAT_YEAR = r"(?:(?<!如)今|(?<!过)去|(?<![以之目当])前)(?=\s?年)"
_IN = rf"(?:(?P<year>(?<!\d)20\d{{2}}|(?<!\d)2\d(?=\s?年)|{_THAT_YEAR})\s?年的?\s?)?"
# 「线上月销」「资本周期」「日本月销」里没有上月、本周、本月。
_WHICH = r"(?P<which>(?<![线网以早晚])上+|这|(?<![资成基日版])本)一?个?"
_WEEK = r"(?:周|星期|礼拜)"
# 「上周一共写了几篇」是上周，不是星期一；「上月球」「这周期股」「这周大福」不是在说哪一月、哪一周。
_A_WEEKDAY = r"(?P<day>[末一二三四五六日天])(?![次个共直起些下样点般家福])"
_NOT_WEEK = r"(?![期年转边刊报]|大福|六福|黑鸭)"
_NOT_MONTH = r"(?![球亮子光饼台嫂薪])"
# 写着哪几天，算不算在挑哪天写的。PLAIN 都算。OF_ONE 平常说的是别的：「今天的泡泡玛特还值得买吗」是说眼下，「去年海底捞
# 关了多少店」问那一年的事，后来写的也要；问谁那时候说了什么的才算。ALONE 只有别的都没写才算：「2019」也可能是个数。
PLAIN, OF_ONE, ALONE = range(3)
_SAID: tuple[tuple[re.Pattern[str], Callable[[re.Match, date], Days], int], ...] = tuple(
    (re.compile(pattern), days, how) for pattern, days, how in (
        (r"(?<!\d)(?P<year>20\d{2})[-/.](?P<month>\d{1,2})[-/.](?P<day>\d{1,2})(?!\d)", _a_day, PLAIN),
        (_IN + rf"(?<![\d.每])(?<!每年)(?P<month>{_N})\s?月\s?(?P<day>{_N})\s?[日号]", _a_day, PLAIN),
        (_WHICH + rf"月(?:\s?(?P<day>{_N})\s?[日号])?{_NOT_MONTH}", _that_month, PLAIN),
        (_WHICH + rf"{_WEEK}(?:{_A_WEEKDAY})?{_NOT_WEEK}", _that_week, PLAIN),
        (r"(?P<which>大前|(?<![以之目当])前|昨)(?:天|日|晚)", _back, PLAIN),
        (rf"(?P<since>最近|过去|近|这|前)(?P<count>{_N}|几|半)个?(?P<unit>天|日|{_WEEK}|月)", _lately, PLAIN),
        (_IN + rf"(?<![\d.每个])(?<!每年)(?P<month>{_N})\s?月份?{_NOT_MONTH}", _a_month, PLAIN),
        (r"(?P<which>(?<!如)今)(?:天|日(?!头条|资本)|早|晚)", _back, OF_ONE),
        (rf"(?P<since>最近|过去|近|这|前)(?P<count>{_N}|几|半)(?P<unit>年)", _lately, OF_ONE),
        (rf"(?P<year>(?<!\d)20\d{{2}}(?=\s?年)|(?<![\d来去近这前后约几多数])2\d(?=\s?年)|{_THAT_YEAR})\s?年"
         r"(?:的?(?P<half>[上下])半年)?(?!\s?(?:财年|报|[一二三四第]{1,2}季|Q\d|H\d))", _a_year, OF_ONE),
        (r"(?P<year>)(?P<half>[上下])半年", _a_year, OF_ONE),
        (rf"(?<![上这本下每]){_WEEK}{_A_WEEKDAY}", _a_weekday, OF_ONE),
        (r"(?<!\d)(?P<year>20\d{2})(?P<half>)(?!\d)", _a_year, ALONE),
    ))
# 「6 月以来」「2022 年以前」。
_ON = re.compile(r"\s?(?:(?P<on>以来|至今|以后|之后)|(?P<before>以前|之前))")
_TO = re.compile(r"\s?(?:到|至|~|～|-|—)\s?")
_LATEST = re.compile(r"最近|近期|近来|最新|这段时间|这阵子")

# 说没说「谁说了什么」。
_SAYING = re.compile(r"[说讲写聊谈提看评]|观点|态度|想法|认为|觉得")
# 除了日子和名字，剩下的都是这些字，就没有别的要找。
_SAYS_NOTHING = sorted(
    """有没有 有什么 有哪些 有啥 有几篇 有 什么公司 哪些公司 哪几家公司 几家公司 哪几篇 多少篇 几篇 什么 啥 哪些 怎么
    如何 哪 说 讲 写 聊 谈 提 到 发生 发表 发布 推送 更新 分享 推荐 关注 发 内容 新文章 好文章 文章 帖子 新帖 东西
    观点 看法 想法 话题 话 事情 事 消息 新闻 动态 值得 重要 重点 主要 具体 一共 总共 都 还 又 也 在 里 的 了 过 些
    新 给我 帮我 列出来 列一下 列出 总结 汇总 梳理 概括 看看 看 读 一下 所有 全部 作者 大家 他 她 你 我 库里 网站
    公众号 知识星球 星球 篇 吗 呢 啊 吧 呀 么 是 和 跟 与""".split(), key=len, reverse=True)
# 剩下的话超过这么多字、分了好几句的，是从文章里抄来的一段，里面的「昨天」不是在挑日子。没点是谁的，要更短。
_ASKED, _KEYWORDS = 24, 16
_SENTENCES = re.compile(r"[。；！\n]|[，,].*[，,]")
_QUOTED = re.compile(r"「[^」]*」|“[^”]*”|\"[^\"]*\"|『[^』]*』")


def read(text: str, today: date, names: Mapping[str, str]) -> When | None:
    """问的是哪几天说的，没说的是 None。names 是作者的各种叫法 → 全名。

    写了两个日子、没连成「几号到几号」的不算（「2019 年和 2023 年比」），在引号里的不算，没有这一天的、还没到的也不算；
    说到财报的，日子说的是报告期（filings.asked），不在这里认。
    """
    if mentioned(text):
        return None
    masked = _QUOTED.sub(lambda quoted: "\0" * len(quoted[0]), text)
    try:
        found = _phrases(masked, today)
    except ValueError:  # 2 月 30 日、13 月
        return None
    authors = _named(text, names)
    if not found:
        latest = _LATEST.search(masked)
        if latest is None or not _nothing_left(_LATEST.sub(" ", masked), names):
            return None
        return When(None, None, _without(text, *latest.span()), authors, True)
    if len(found) == 2 and _TO.fullmatch(masked, found[0][1], found[1][0]):
        (start, _end, since, _until, _how), (_start, end, last, until, _how) = found
        # 「11 月到 1 月」：各自找最近的那一个，前一个落到后面去了，是再前一年的。
        found = [(start, end, since if since <= last else since - timedelta(days=365), until, PLAIN)]
    if len(found) > 1:
        return None
    start, end, since, until, how = found[0]
    if (on := _ON.match(masked, end)) is not None:
        end = on.end()
        since, until = (since, today) if on["on"] else (None, since - timedelta(days=1))
    rest = _without(text, start, end)
    if since is not None and since > today:
        return None
    everything = _nothing_left(masked[:start] + " " + masked[end:], names)
    if not everything:
        if _SENTENCES.search(rest) or how == ALONE or how == OF_ONE and not (authors and _SAYING.search(rest)):
            return None
        if len("".join(rest.split())) > (_ASKED if authors else _KEYWORDS):
            return None
    return When(since, min(until, today), rest, authors, everything)


def _phrases(text: str, today: date) -> list[tuple[int, int, date, date, int]]:
    """写着日子的几处：（从哪到哪, 头一天, 末一天, 算不算），按先后。"""
    found: list[tuple[int, int, date, date, int]] = []
    for pattern, days, how in _SAID:
        for match in pattern.finditer(text):
            start, end = match.span()
            if start == end or any(start < other[1] and other[0] < end for other in found):
                continue
            found.append((start, end, *days(match, today), how))
    return sorted(found)


def _without(text: str, start: int, end: int) -> str:
    return " ".join((text[:start] + " " + text[end:]).split())


def _named(text: str, names: Mapping[str, str]) -> tuple[str, ...]:
    low = text.casefold()
    return tuple(dict.fromkeys(names[name] for name in sorted(names, key=len, reverse=True) if name.casefold() in low))


def _nothing_left(text: str, names: Mapping[str, str]) -> bool:
    low = text.casefold()
    for word in (*sorted((name.casefold() for name in names), key=len, reverse=True), *_SAYS_NOTHING):
        low = low.replace(word, " ")
    return not any(char.isalnum() or char == "\0" for char in low)
