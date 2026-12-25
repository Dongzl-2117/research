"""问题里点了哪个人，库里怎么称呼这个人，一段话是不是他本人在说。

方伟写段永平一半时候写「阿段」（757 块，写全名的 720 块），巴菲特常写「老巴」；贝佐斯、贝索斯是两种译法，阿尔特曼
有三种。只按读者打的那几个字找，剩下的都找不到。收进来之前都在库里抽查过，指的就是这个人：「大道」还是「大道至简」，
「老黄」还是「老黄历」「老黄牛」，「佩奇」还是小猪佩奇，「一鸣」还是「赵一鸣零食」，「张勇」有阿里和海底捞两位，都不收。
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable

CALLED: tuple[tuple[str, ...], ...] = (
    ("段永平", "阿段", "段总", "大道无形我有型"),
    ("巴菲特", "老巴", "巴老", "Buffett"),
    ("芒格", "Munger"),
    ("贝索斯", "贝佐斯", "Bezos"),
    ("扎克伯格", "小扎", "Zuckerberg"),
    ("阿尔特曼", "奥尔特曼", "奥特曼", "Altman"),
    ("帕伯莱", "帕布莱", "Pabrai"),
    ("马化腾", "小马哥"),
    ("雷军", "雷总"),
    ("刘强东", "东哥"),
    ("王兴", "兴哥"),
)
# 只有一种叫法、库里写到一百块以上的。点了名就要写到这个人，按意思像不算（retrieval.UNANCHORED）。
KNOWN: tuple[str, ...] = (
    "马斯克", "黄仁勋", "乔布斯", "库克", "李想", "纳德拉", "张一鸣", "李斌", "何小鹏", "黄峥", "马云",
    "蒋凡", "盖茨", "王宁", "余承东", "吴泳铭", "皮查伊", "孙正义", "王传福", "李录", "李彦宏", "王慧文",
    "曾毓群", "刘炽平", "张小龙", "格雷厄姆", "陈睿", "王莆中", "任正非", "蔡崇信", "叶国富", "程一笑", "梁汝波",
    "李佳琦", "王兴兴",
)
# 也是别人的名字，读者只打这几个字时照打的找：「奥特曼 卡牌」问的是动画。搜「阿尔特曼」时照样带上它。
SHARED = frozenset({"奥特曼"})

# 读者连名带姓写的，前面那几个字也算在人名里：「沃伦·巴菲特」「Jeff Bezos」。
_GIVEN = (
    r"(?:(?:沃伦|查理|杰夫|马克|萨姆|埃隆|蒂姆|史蒂夫|比尔|萨提亚|本杰明|桑达尔|Warren|Charlie|Jeff|Mark|Sam)"
    r"\s?[·・•]?\s?)?"
)
_NAMES = {name.lower(): names for names in (*CALLED, *((name,) for name in KNOWN)) for name in names
          if name not in SHARED}
_ANY = "|".join(re.escape(name) for name in sorted(_NAMES, key=len, reverse=True))
_NAMED = re.compile(rf"(?<![A-Za-z]){_GIVEN}({_ANY})(?![A-Za-z])", re.IGNORECASE)


def around(name: str) -> list[str]:
    """名字里套着 name 的别人：「王兴兴」里有「王兴」，说的是宇树的创始人。"""
    return [other for names in dict.fromkeys(_NAMES.values()) if name not in names for other in names if name in other]


def named(text: str) -> list[tuple[int, int, list[str]]]:
    """text 里写到的人：从哪到哪，这个人的几种叫法，读者写的那种在最前。"""
    found = []
    for match in _NAMED.finditer(text):
        names = _NAMES[match.group(1).lower()]
        said = next(name for name in names if name.lower() == match.group(1).lower())
        found.append((match.start(), match.end(), [said, *(name for name in names if name != said)]))
    return found


# 他说的话往后（往前）最多看这么多字。
SPOKEN = 400
# 换了人开口：另起一行，几个字以后是冒号。「（2）做不出差异化：」这样的列点不算。
_NEXT = re.compile(r"\n(?![（(\d])[^\n：:，。]{1,12}[：:]")


def either(names: Iterable[str]) -> str:
    """这个人的几种叫法，写成正则里的一组。"""
    return "|".join(re.escape(name) for name in sorted(names, key=len, reverse=True))


def signed(names: Iterable[str], text: str) -> list[str]:
    """落款是他的引语：「……”——沃伦·巴菲特」前面引号里的。"""
    below = re.finditer(rf"[—–-]{{1,3}}\s?[^\s—–\-，。；：]{{0,8}}(?:{either(names)})", text, re.IGNORECASE)
    return [_quoted(text[max(0, match.start() - SPOKEN) : match.start()]) for match in below]


def spoken(names: Iterable[str]) -> Callable[[str], str]:
    """一段话里他本人说的那几截：「段永平：」「阿段认为」后面的，「……”——沃伦·巴菲特」前面引号里的。"""
    names = tuple(names)
    says = re.compile(rf"(?:{either(names)})\s?(?:[:：]|说|认为|觉得|回答|回复|表示|评价)", re.IGNORECASE)

    def words(text: str) -> str:
        found = []
        for match in says.finditer(text):
            rest = text[match.end() : match.end() + SPOKEN]
            other = _NEXT.search(rest)
            found.append(rest[: other.start()] if other else rest)
        return "\n".join([*found, *signed(names, text)])

    return words


def _quoted(before: str) -> str:
    """落款前面引号里的话。引号里还套着引号的，取最外面那一对。没有引号的不算。"""
    depth = 0
    for at in range(len(before) - 1, -1, -1):
        if before[at] in "”」":
            depth += 1
        elif before[at] in "“「":
            depth -= 1
            if depth <= 0:
                return before[at:]
        elif not depth and before[at].strip() and before[at] not in ".…。":
            break
    return ""
