"""观点和论点共用的文本判断：引用规范化、论证是否落在这家公司、是不是转贴。

一条观点同不同意一条论点不在这里判：那要读懂整句话，听模型的（theses.py）。
"""

from __future__ import annotations

import re
import unicodedata
from datetime import date
from typing import NamedTuple

_KEEP = re.compile(r"[0-9A-Za-z一-鿿]+")
_SPACE = re.compile(r"[\s\u200b\u200c\u200d\ufeff\u00ad]+")
# 「作者不确定」是还没拿定主意；「不确定性」「长期不确定」「回报不确定」说的是这门生意，已经是判断了。格力「缺乏第二曲线
# ……使其长期不确定」当成拿不准拿掉以后，「格力既没做出第二曲线也没全球化」少了一篇，整条没摆出来（12-25）。
_HEDGE = re.compile(r"先观察|先不说|再看看|(?<!长期)(?<!回报)不确定(?!性|的(?!是)|因素|事项)|不好说")
_LIST = re.compile(r"例如|比如|譬如|顺带|顺便|提一句|其中包括|等公司|等标的|四小龙|之一")


def plain_cite(text: str) -> str:
    """比对引用：全角转半角，去掉空白、换行和零宽字符，只留汉字、字母和数字。"""
    folded = unicodedata.normalize("NFKC", text or "")
    folded = _SPACE.sub("", folded)
    return "".join(_KEEP.findall(folded)).lower()


def quote_ok(quote: str) -> bool:
    """空引用、纯换行、短到对不上原文的，拒收。"""
    return len(plain_cite(quote)) >= 6


# 原话只允许排版差异。用于粗匹配的 plain_cite 会抹掉负号、小数点、币种和单位。
_WIDTH = str.maketrans({**{c: c - 0xFEE0 for c in range(0xFF01, 0xFF5F)}, ord("−"): "-"})
_NUM_PREFIX = "0123456789+-−$€£¥￥<>≤≥"
_NUM_SUFFIX = "0123456789%‰万亿千百倍元"


def _quote_key(text: str) -> tuple[str, list[int]]:
    chars, offsets = [], []
    for index, char in enumerate(text):
        if char.isspace() or char in "\u200b\ufeff":
            # 1 23 和 12 3、两个英文单词的边界仍然有意义。
            if chars and chars[-1].isascii() and chars[-1].isalnum():
                following = text[index + 1 : index + 2].translate(_WIDTH)
                if following.isascii() and following.isalnum():
                    chars.append(" ")
                    offsets.append(index)
            continue
        chars.append(char.translate(_WIDTH))
        offsets.append(index)
    return "".join(chars), offsets


def _cuts_number_start(source: str, text: str, offsets: list[int], start: int) -> bool:
    if not start or not text[start].isdigit():
        return False
    previous = text[start - 1]
    if previous not in ".,":
        return previous in _NUM_PREFIX
    if start > 1 and text[start - 2].isdigit():
        return True  # 1,234 和 1.234 都不能从 234 起引。
    # 句号后的空格、换行在比对串里已被略去；原文紧挨数字的 .5 仍是小数。
    gap = source[offsets[start - 1] + 1 : offsets[start]]
    return previous == "." and not any(char.isspace() for char in gap)


def source_quote(source: str, quote: str) -> str:
    """在原文定位，返回源字符区间。拒绝截掉数值的符号、精度或单位。"""
    if not source or not quote_ok(quote):
        return ""
    quote = quote.strip()
    # 按原样匹配且两头都不是数时无需为整段建立字符偏移表。
    if not quote[0].isdigit() and not quote[-1].isdigit() and quote in source:
        return quote
    key, _ = _quote_key(quote)
    text, offsets = _quote_key(source)
    start = text.find(key)
    while start >= 0:
        end = start + len(key)
        bad_start = _cuts_number_start(source, text, offsets, start)
        bad_end = key[-1].isdigit() and end < len(text) and (
            text[end] in _NUM_SUFFIX or (text[end].isascii() and text[end].isalpha())
            or (text[end] in ".," and text[end + 1 : end + 2].isdigit())
        )
        if not bad_start and not bad_end:
            return source[offsets[start] : offsets[end - 1] + 1]
        start = text.find(key, start + 1)
    return ""


def looks_like_list(text: str, company: str = "") -> bool:
    """列举、顺带、举例。这种句子不是对这家公司的论证。"""
    body = text or ""
    if not body:
        return False
    if body.count("、") >= 2 and _LIST.search(body) and (not company or company in body):
        return True
    if _LIST.search(body) and len(body) <= 80 and (not company or company in body):
        return True
    return False


def is_hedge(text: str) -> bool:
    """先观察、先不说：没有明确反对时，不要把它算进支持或反对。"""
    return _HEDGE.search(text or "") is not None


# 一个指标往哪边走：「毛利率将上升」「销量同比下滑」。
_TREND = re.compile(
    r"(?:毛利率|净利率|利润率|营业收入|营收|净利润|销售额|销量|出货量|订单量|渠道库存|库存|"
    r"毛利|费用率|现金流|资本开支|广告加载率|客单价)"
    r"(?:同比|环比)?(?:将会|预计|有望|已经|继续|持续|出现|逐步|保持|将|会|已|在)*"
    r"(?P<trend>增长|增加|升高|上升|上涨|提升|攀升|改善|下降|下滑|降低|减少|恶化|持平|不变|稳定)"
)
_UP = {"增长", "增加", "升高", "上升", "上涨", "提升", "攀升", "改善"}
_FLAT = {"持平", "不变", "稳定"}


def _direction(match: re.Match) -> int:
    trend = match["trend"]
    return 1 if trend in _UP else 0 if trend in _FLAT else -1


def reversed_trend_title(title: str, judgment: str) -> bool:
    """只认结论句与标题除最后的趋势词以外逐字相同的反向断言，避免擦掉不同期间、分部或条件下的判断。"""
    if re.search(r"如果|假如|假设|若|除非|即使|一旦|未必|不确定|风险", judgment):
        return False
    headline = title.rstrip("。！？.!? ").strip()
    conclusion = re.split(r"[，,。；;！!?？]", judgment.rstrip("。！？.!? "))[-1].strip()
    left, right = _TREND.search(headline), _TREND.search(conclusion)
    if not left or not right or left.end() != len(headline) or right.end() != len(conclusion):
        return False
    return (headline[:left.start("trend")] == conclusion[:right.start("trend")]
            and _direction(left) != _direction(right))


# 转贴比的两段字各要多少字才算数：判断 12 字、原句 8 字。再短的常常只是碰巧一样。
REPOST_LEAST = (12, 8)
# 只有一段一样的，要是前后这么多天以内发的才算同一篇：公众号和星球各发一次，最多差三天。隔得更久的是作者又写了一篇，
# 引了自己以前的一句。12-26 以前不看日子，154 对里 87 对隔着四天以上：Ben Thompson 2024 年讲谷歌的一篇引了自己
# 2014 年的一句，就当成 2014 年那篇，论点的出处里没有它了。
REPOST_DAYS = 3


class RepostKey(NamedTuple):
    judgment: str
    quote: str
    day: date | None


def repost_key(view: dict) -> RepostKey:
    """一条观点拿去认转贴的两段字（规范化之后的判断和原句）和日子。一条只算一次，和很多条比时不用重算。"""
    try:
        day = date.fromisoformat(str(view.get("date") or ""))
    except ValueError:
        day = None
    judgment, quote = (_quote_key(str(view.get(name) or ""))[0] for name in ("judgment", "quote"))
    return RepostKey(judgment, quote, day)


def same_key(left: RepostKey, right: RepostKey) -> bool:
    """两条观点的 repost_key 是不是同一篇转贴：判断和原句，两边都够长、一边包含另一边。

    两段都一样的就是，隔了多久都算（采访登过一次，又收进合集）；只有一段一样的看日子（REPOST_DAYS），不知道日子的也算。
    """
    same = [
        len(mine) >= least and len(theirs) >= least and (mine in theirs or theirs in mine)
        for mine, theirs, least in zip(left[:2], right[:2], REPOST_LEAST, strict=True)
    ]
    far = left.day and right.day and abs((left.day - right.day).days) > REPOST_DAYS
    return all(same) or (any(same) and not far)


def same_repost(left: dict, right: dict) -> bool:
    """公众号和星球转贴：几天之内发的，判断或原句规范化之后互相包含，就当作同一篇，不要两边都计。"""
    return same_key(repost_key(left), repost_key(right))
