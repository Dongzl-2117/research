"""粗判正文语言：中文来源不进译制管线。

``is_chinese`` 只看开头 400 字，和待译队列、盘点里的 SQL 是同一条（改的话三处一起改，集成测试对拍）。
开头是一串链接的中文文章会被它判成英文：林文丰飞书的《张小龙如何思考》（8326）开头是七八个飞书文件链接，
前 400 字汉字 68、字母 230，被当成英文整篇译过一遍，「译文」九成句子和原文一字不差，文章页放了两遍中文。
所以译制前另用 ``article_is_chinese``：开头像中文，或者整篇去掉网址后汉字明明占绝大多数，都算中文。
"""

from __future__ import annotations

import re

# 网址里的字母不算。网址后面常直接跟汉字（「…cn/file/abc?x=1 张小龙演讲」），只吃到空白或第一个非 ASCII 字符。
_URL = re.compile(r"(?:https?://|www\.)[!-~]*+")
# 整篇去掉网址后，汉字至少是字母的这么多倍，才算「整篇明明是中文」（英文最多约占一成多）。
# 比开头那条（汉字的两倍不少于字母）严得多：中英夹杂、英文占不少的帖照旧按开头判，译不译和以前一样。
WHOLE_HAN_PER_LATIN = 2


def han_latin(text: str) -> tuple[int, int]:
    """（汉字数，拉丁字母数），网址里的字母不算。汉字只认 U+4E00 到 U+9FFF，和 is_chinese 一样。"""
    han = latin = 0
    for ch in _URL.sub(" ", text or ""):
        if "\u4e00" <= ch <= "\u9fff":
            han += 1
        elif ("A" <= ch <= "Z") or ("a" <= ch <= "z"):
            latin += 1
    return han, latin


def is_chinese(sample: str, *, language: str | None = None) -> bool:
    if language == "zh":
        return True
    if language == "en":
        return False
    head = (sample or "")[:400]
    han = len([ch for ch in head if "\u4e00" <= ch <= "\u9fff"])
    latin = len([ch for ch in head if ("A" <= ch <= "Z") or ("a" <= ch <= "z")])
    return han > 0 and han * 2 >= latin


def mostly_chinese(text: str) -> bool:
    """整篇去掉网址后，汉字至少是字母的 WHOLE_HAN_PER_LATIN 倍。"""
    han, latin = han_latin(text)
    return han > 0 and han >= WHOLE_HAN_PER_LATIN * latin


def article_is_chinese(sample: str, *, language: str | None = None) -> bool:
    """译制前判这一篇是不是中文：标了语言听标的；没标的，开头像中文、或者整篇明明是中文，都算中文。"""
    if language in ("zh", "en"):
        return language == "zh"
    return is_chinese(sample) or mostly_chinese(sample)
