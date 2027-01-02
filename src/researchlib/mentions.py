"""公司别名匹配和提及深度。

深度规则见 docs/mentions.md。匹配不走分词：中文最长不重叠，英文按词边界。
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from functools import cached_property
from typing import NamedTuple

import numpy as np

from researchlib.filings import is_official
from researchlib.textutil import markdown_to_text, split_frontmatter, split_markdown_sections, strip_duplicate_title

DEPTH_TITLE = "title"
DEPTH_WHOLE = "whole"
DEPTH_SECTION = "section"
DEPTH_PASSING = "passing"
DEPTHS = (DEPTH_TITLE, DEPTH_WHOLE, DEPTH_SECTION, DEPTH_PASSING)

# 判断深度的规则改了就加一：应用启动时发现和上次重算时不一样，在后台把全部提及重算一遍。
MENTION_RULES_VERSION = "5"

# 无结构正文里，达到这个次数视为整篇都在谈。
UNSTRUCTURED_WHOLE_HITS = 3
# 有章节时，同一章达到这个次数也视为全文，而不是「单节」。
STRUCTURED_SECTION_WHOLE_HITS = 6

# 英文长文（Stratechery 一篇几千词、上百句）按句子比例判断，不按绝对次数：
# 拿苹果、谷歌来类比的句子在长文里随便就有三五句，按中文规则会全部升成「全文」。
# 正文字母少于这个数的短帖仍按中文规则数次数。
LATIN_MIN_LETTERS = 200
# 全文：不少于这么多句、而且不少于全部句子的这个比例在谈它。
LATIN_WHOLE_MIN = 3
LATIN_WHOLE_SHARE = 0.06
# 单节：连续这么多句里至少有这么多句在谈它（集中讲了一段），或者章节标题里点了名。
LATIN_WINDOW = 20
LATIN_WINDOW_HITS = 5
# 有三个以上章节、八成命中落在同一章：是那一章在谈，记单节。
LATIN_ONE_SECTION_SHARE = 0.8
# 文章的主角：开头这么多句里就点了名、全篇点名最多、不少于 LATIN_WHOLE_MIN 句，也算全文。
# 主角常用「the company」指代，按比例可能不够。
LATIN_LEAD = 10

# 只写产品名、没写公司名的文章（只写「抖音」、没写「字节跳动」）：标题里写着产品，或者通篇在讲它，才算在讲这家公司。
# 通篇：公司名和产品名一共不少于这么多处，比哪家公司都多，而且不少于这个比例的句子在说。12-26 在正式库上列了 1,770 篇，
# 随机读了两百来篇：标题里写着的九成真在讲它的生意，正文里顺带写到的八成在讲别家。
PRODUCT_HITS = 5
PRODUCT_SHARE = 0.12

# 这些短英文词区分大小写，避免打进普通单词。
CASE_SENSITIVE_LATIN = frozenset(
    {
        "Meta",
        "META",
        "LI",
        "JD",
        "MA",
        "V",
        "ARM",
        "AI",
        "BOE",
        "EVE",
        "SF",
        "COST",
        "Apple",
        "APPLE",
        # 小写的 intel（情报）、alphabet（字母表）、amazon（雨林、河）、tesla（磁感应强度单位）、lilly（人名）
        # 不是公司（审核 V7）。
        "Intel",
        "Alphabet",
        "Amazon",
        "Tesla",
        "Lilly",
        # 产品名里撞普通单词的（company_seed.PRODUCTS）：蔚蓝、羊驼、短片、副驾驶、双子座。
        "Azure",
        "Llama",
        "Reels",
        "Copilot",
        "Gemini",
        "Optimus",
        "Alexa",
        # 手臂、条纹、神谕、极小化极大算法、荣誉；GAC、SAIC 之外的大写缩写照旧不区分。
        "Arm",
        "Stripe",
        "Oracle",
        "MiniMax",
        "HONOR",
        "Manus",
        "Pagoda",
        "Grok",
    }
)

DEPTH_LABELS = {
    DEPTH_TITLE: "标题",
    DEPTH_WHOLE: "全文",
    DEPTH_SECTION: "单节",
    DEPTH_PASSING: "一带而过",
}

# 类比、举例、顺带一提。这些句子里的公司名不拿来升级成「全文」或「单节」。
_INCIDENTAL = re.compile(
    r"(例如|比如|譬如|好比|就像|犹如|类似|举例|打个比方|作为例子|举个例子|顺带|顺便|提一句|说句题外话)"
)
# 标题里拿它打比方的那几个字：「对话卓正医疗：用 Costco 的方式在全球开私立诊所」讲的是诊所，
# 「小米是不是下一个特斯拉」讲的是小米。
_COMPARED = re.compile(
    r"(?:用|(?<!不)像|学|以|按|照)\s?[^，。：:；;、！!？?]{1,16}?\s?(?:的(?:方式|模式|打法|思路|做法|方法)|那样|一样)"
    r"|下一[个家]\s?[^，。：:；;、！!？?吗呢]{1,8}"
)
_SENTENCE = re.compile(r"[^。！？!?\n；;]+[。！？!?\n；;]?")

# 英文里的举例、类比、顺带一提。只用在英文文章上，不碰中文的判断。
_LATIN_INCIDENTAL = re.compile(
    r"(?<![A-Za-z])(?:for example|for instance|e\.g\.|such as|just like|much like|similar to|similarly|"
    r"compared (?:to|with)|in contrast|by contrast|unlike|akin to|analogous to|reminiscent of|"
    r"the same way|by the way|as an aside|incidentally|à la)(?![A-Za-z])",
    re.IGNORECASE,
)
_CJK_CHAR = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_LATIN_LETTER = re.compile(r"[A-Za-z]")
_BLANK_LINE = re.compile(r"\n[ \t]*\n")
# 句末标点，后面可以跟引号、括号，再跟空白。
_LATIN_END = re.compile(r"[.!?]+[\"'”’)\]]*\s+")
# 这些缩写后面的点不是句末：U.S. Steel、Mr. Cook、e.g. Apple。
_NO_BREAK_AFTER = frozenset(
    {"e.g", "i.e", "vs", "mr", "mrs", "ms", "dr", "inc", "corp", "co", "ltd", "jr", "sr", "st"}
    | {"u.s", "u.k", "u.n", "e.u"}
)
_HEADING_LINE = re.compile(r"\A#{1,6}[ \t]+(\S[^\n]*)")

# 公众号页脚和分享提示。收「微信」之前先把这些整段抹掉，免得几乎每篇都记成提到腾讯。
_PUBLISHER_NOISE = re.compile(
    r"微信扫一扫|在微信中打开|微信搜索公众号|微信搜索|打开微信|"
    r"分享到微信|分享到朋友圈|分享朋友圈|微信公众号|"
    r"长按识别二维码|识别图中二维码|请关注公众号|关注公众号|欢迎关注"
)


def scrub_publisher_noise(text: str) -> str:
    """把公众号模板字样换成等长空格，保留位置，匹配时就不会撞上里面的「微信」。"""
    if not text:
        return text

    def blank(match: re.Match[str]) -> str:
        return " " * (match.end() - match.start())

    return _PUBLISHER_NOISE.sub(blank, text)



def is_cjk_alias(text: str) -> bool:
    return any("\u4e00" <= char <= "\u9fff" for char in text)


def latin_casefold(text: str) -> bool:
    if text in CASE_SENSITIVE_LATIN:
        return False
    return not (len(text) <= 2 and text.isalpha())


def alias_key(text: str) -> str:
    if is_cjk_alias(text):
        return "c:" + text
    if latin_casefold(text):
        return "f:" + text.casefold()
    return "s:" + text


def iter_alias_specs(company: Mapping) -> list[tuple[str, bool]]:
    raws: list[str] = []
    for field in ("name_zh", "name_en", "ticker"):
        value = company.get(field)
        if value:
            raws.append(str(value))
    extra = company.get("aliases") or ()
    raws.extend(str(item) for item in extra)
    specs: list[tuple[str, bool]] = []
    seen: set[str] = set()
    for raw in raws:
        text = raw.strip()
        if not text or text in seen:
            continue
        seen.add(text)
        if is_cjk_alias(text):
            if len(text) < 2:
                raise ValueError(f"中文别名至少两个字：{text}")
            specs.append((text, False))
        else:
            if len(text) < 2:
                raise ValueError(f"英文别名至少两个字符：{text}")
            specs.append((text, latin_casefold(text)))
    return specs


def _take_longest(spans: list[tuple[int, int, int]]) -> list[tuple[int, int, int]]:
    spans.sort(key=lambda item: (item[0], -(item[1] - item[0])))
    chosen: list[tuple[int, int, int]] = []
    last_end = -1
    for start, end, company_id in spans:
        if start < last_end:
            continue
        chosen.append((start, end, company_id))
        last_end = end
    return chosen


def trie_regex(words: set[str]) -> str:
    """一组字面量 → 等价的正则：同一位置先试长的（和按长度排序的多选一样取最长）。

    同一个开头的名字收成一支：几百个名字逐个试，数一段要几百微秒。
    """
    root: dict = {}
    for word in words:
        node = root
        for char in word:
            node = node.setdefault(char, {})
        node[""] = True

    def build(node: dict) -> str:
        branches = [re.escape(char) + build(child) for char, child in sorted(node.items()) if char]
        if not branches:
            return ""
        body = branches[0] if len(branches) == 1 and "" not in node else "(?:" + "|".join(branches) + ")"
        if "" in node:
            body = "(?:" + body + ")?" if len(branches) == 1 else body + "?"
        return body

    return build(root)


_ALNUM = re.compile(r"[A-Za-z0-9]")


class WholeWords:
    """在一段文字里找一组名字，前后都不能紧挨着字母、数字；同一位置取最长。

    一个词的开头对不上，整个词就跳过去。正则引擎自己找的话，词里每个字母都要停下来试一次，英文段落慢两倍多。
    """

    def __init__(self, words: set[str]):
        # 有的名字用别的字母开头（「Éclair」），碰到这几个字母也停下来看。
        others = "".join(re.escape(char) for char in sorted({word[0] for word in words}) if not _ALNUM.match(char))
        name = f"(?<![A-Za-z0-9])(?:{trie_regex(words)})(?![A-Za-z0-9])"
        word = f"(?:[A-Za-z0-9]++|[{others}])" if others else "[A-Za-z0-9]++"
        rest = f"[^A-Za-z0-9{others}]*+"
        self._match = re.compile(f"{rest}(?:(?!{name}){word}{rest})*+({name})").match
        self.starts = Starts(words, re.compile(name), whole=True)

    def spans(self, text: str) -> Iterator[tuple[int, int]]:
        found = self._match(text)
        while found is not None:
            yield found.span(1)
            found = self._match(text, found.end())


class Letters:
    """一长串文字摊成数组：每个字的编号，和一串串字母、数字从哪里开头。几组名字都在它里面找，只摊一次。"""

    def __init__(self, text: str):
        self.text = text
        codes = np.frombuffer(text.encode("utf-32-le", "surrogatepass"), dtype=np.uint32)
        # 末尾垫几个空的，好往后看几个字。
        self.codes = np.zeros(len(codes) + Starts.AHEAD, np.uint16)
        np.minimum(codes, 0xFFFF, out=self.codes[: len(codes)], casting="unsafe")
        self.length = len(codes)

    @cached_property
    def words(self) -> np.ndarray:
        inside = _ALNUM_TABLE.take(self.codes[: self.length])
        begins = inside.copy()
        begins[1:] &= ~inside[:-1]
        return np.flatnonzero(begins)

    @cached_property
    def lowered(self) -> Letters | None:
        """转成小写的同一串。极少数字转小写会变长（İ），位置对不上，是 None。"""
        lowered = self.text.lower()
        return Letters(lowered) if len(lowered) == len(self.text) else None


_ALNUM_TABLE = np.zeros(0x10000, dtype=bool)
_ALNUM_TABLE[[ord(char) for char in "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"]] = True


class Starts:
    """一组名字在很长的文字里写在哪几处，和正则从头找到尾一样：从左到右，同一位置取最长，不重叠。

    正则一个字一个字地试，一次搜索两千段、一百二十万字，光认公司名就要十分之一秒。这里先拿每个位置的头几个字整串查表，
    一次算完，查得到的那百分之一才用正则核一遍。
    """

    AHEAD = 4  # 看头四个字，名字不到四个字的看整个名字

    def __init__(self, names: set[str], name: re.Pattern, *, whole: bool):
        self._name, self._whole = name.match, whole
        self._first = np.zeros(0x10000, dtype=bool)
        self._odd = np.zeros(0x10000, dtype=bool)  # 整个词的名字里，不用字母、数字开头的那几个字（「Éclair」）
        # 头几个字合成一个 16 位的编号，长短分开记。两串字撞到一个编号上只是多核一处。
        self._heads = [(size, np.zeros(0x10000, dtype=bool)) for size in range(1, self.AHEAD + 1)]
        for text in names:
            letters = Letters(text[: self.AHEAD])
            self._first[letters.codes[0]] = True
            self._odd[letters.codes[0]] = not _ALNUM_TABLE[letters.codes[0]]
            *_, mixed = zip(range(letters.length), self._mixed(letters.codes, np.zeros(1, np.intp)), strict=False)
            self._heads[letters.length - 1][1][mixed[1]] = True
        self._heads = [(size, heads) for size, heads in self._heads if heads.any()]

    @classmethod
    def _mixed(cls, codes: np.ndarray, places: np.ndarray) -> Iterator[np.ndarray]:
        """这几个位置的头一个字、头两个字……头四个字的编号。"""
        mixed = np.zeros(len(places), np.uint16)
        for ahead in range(cls.AHEAD):
            mixed = (mixed ^ codes[places + ahead]) * np.uint16(40503)
            yield mixed

    def spans(self, letters: Letters) -> Iterator[tuple[int, int]]:
        codes, text, name = letters.codes, letters.text, self._name
        if self._whole:
            places = letters.words[self._first.take(codes.take(letters.words))]
            if self._odd.any():
                places = np.union1d(places, np.flatnonzero(self._odd.take(codes[: letters.length])))
        else:
            places = np.flatnonzero(self._first.take(codes[: letters.length]))
        mixed, known = list(self._mixed(codes, places)), np.zeros(len(places), dtype=bool)
        for size, heads in self._heads:
            known |= heads.take(mixed[size - 1])
        end = 0
        for place in places[known].tolist():
            if place >= end and (found := name(text, place)) is not None:
                end = found.end()
                yield place, end


class NameFinder:
    """在一段文字里找几组名字写在哪几处，同一位置取最长：中文按字面，英文要整个词，写法短的区分大小写。"""

    def __init__(self, chinese: Iterable[str], folded: Iterable[str], sensitive: Iterable[str]):
        chinese, folded, sensitive = set(chinese), set(folded), set(sensitive)
        self._chinese = re.compile(trie_regex(chinese)) if chinese else None
        self._chinese_starts = Starts(chinese, self._chinese, whole=False) if chinese else None
        # 不分大小写的名字按小写比（正文先转小写），比 IGNORECASE 快得多。
        self._folded = WholeWords({text.lower() for text in folded}) if folded else None
        self._sensitive = WholeWords(sensitive) if sensitive else None
        self._letter_by_letter = re.compile(
            "(?<![A-Za-z0-9])(?:" + "|".join(re.escape(text) for text in sorted(folded, key=len, reverse=True))
            + ")(?![A-Za-z0-9])", re.IGNORECASE,
        ) if folded else None

    def chinese(self, text: str) -> Iterator[tuple[int, int]]:
        return (match.span() for match in self._chinese.finditer(text)) if self._chinese is not None else iter(())

    def folded(self, text: str) -> Iterator[tuple[int, int]]:
        if self._folded is None:
            return iter(())
        lowered = text.lower()
        if len(lowered) == len(text):
            return self._folded.spans(lowered)
        # 极少数字转小写会变长（İ），位置对不上：这一段退回逐个按不分大小写比。
        return (match.span() for match in self._letter_by_letter.finditer(text))

    def sensitive(self, text: str) -> Iterator[tuple[int, int]]:
        return self._sensitive.spans(text) if self._sensitive is not None else iter(())

    def at_once(self, letters: Letters) -> tuple[Iterator[tuple[int, int]], ...]:
        """很长的一串文字里（中文、不分大小写的、分大小写的）各写在哪几处，和上面三个一样。"""
        lowered = letters.lowered if self._folded is not None else None
        return (
            self._chinese_starts.spans(letters) if self._chinese_starts is not None else iter(()),
            self._folded.starts.spans(lowered) if lowered is not None else self.folded(letters.text),
            self._sensitive.starts.spans(letters) if self._sensitive is not None else iter(()),
        )


def company_rules(company: Mapping) -> dict:
    """公司表里的 alias_rules：{"needs": {别名: [佐证词]}, "exclude": [正则]}。没有就是空字典。"""
    raw = company.get("alias_rules") or {}
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return {}
    return raw if isinstance(raw, dict) else {}


def _word_pattern(word: str) -> str:
    """佐证词：中文按字面；英文按词边界、区分大小写（「Mac」不会撞进「machine」）。"""
    escaped = re.escape(word)
    if is_cjk_alias(word):
        return escaped
    return r"(?<![A-Za-z0-9])" + escaped + r"(?![A-Za-z0-9])"


class Exclusion:
    """一家公司的排除写法，只看命中的名字两边那几个字。

    排除写法最长也就十几个字（「烟台苹果」），为一个「苹果」把整段几百字从头扫一遍，时间都花在和它无关的字上。
    """

    # 写着 \\s* 这种没有上限的，按空这么多格算。
    OPEN_ENDED = 16

    def __init__(self, patterns: Iterable[str]):
        self._pattern = re.compile("|".join(f"(?:{item})" for item in patterns))
        longest = re._parser.parse(self._pattern.pattern).getwidth()[1]
        self._reach = min(longest, self.OPEN_ENDED)
        # 写法里用到的字；有「任意一个字」「除了某字」「从 a 到 z」这种的，什么字都可能，记 None。
        written = self._pattern.pattern
        self._letters = None if re.search(r"(?<!\\)\.|\\[a-rt-zA-Z]|\[\^|\[[^]]*\w-|\(\?<?[^:!=<]", written) else {
            *written, *(" \t\n\r\f\v\u3000\xa0" if "\\s" in written else "")}
        self._alone: dict[str, bool] = {}

    @classmethod
    def of(cls, company: Mapping) -> Exclusion | None:
        """公司表里没给它写排除写法的是 None。"""
        patterns = [str(item) for item in company_rules(company).get("exclude") or [] if str(item).strip()]
        return cls(patterns) if patterns else None

    def may_cover(self, name: str) -> bool:
        """这个名字会不会落在哪一种写法里。排除的都是「烟台苹果」，写成「iPhone」的用不着核。"""
        return self._letters is None or all({char, char.lower(), char.upper()} & self._letters for char in name)

    def covers(self, text: str, start: int, end: int) -> bool:
        """text[start:end] 这个名字整个落在排除写法里才不算：「烟台苹果」里的「苹果」不算，「很多字节跳动」里的
        「字节跳动」照算。多看几个字，给写法末尾「后面不能是什么」留着。"""
        letters = self._letters
        if letters is not None and text[start - 1 : start] not in letters and text[end : end + 1] not in letters:
            # 紧挨着的两个字哪种写法里都没有，只有单凭名字自己就算排除的才可能。
            name = text[start:end]
            if name not in self._alone:
                self._alone[name] = self._pattern.fullmatch(name) is not None
            if not self._alone[name]:
                return False
        return any(
            match.start() <= start and end <= match.end()
            for match in self._pattern.finditer(text, max(start - self._reach, 0), end + self._reach + 8)
        )


class Mention(NamedTuple):
    """一篇文章提到一家公司，article_mentions 的一行。by_product：公司名没写到、只是一带而过，靠产品名才算在讲它。"""

    company_id: int
    depth: str
    hits: int
    by_product: bool = False


def company_products(company: Mapping) -> list[str]:
    """这家公司的产品名（company_seed.PRODUCTS）。文章里只写产品名时用，读问题时不认。"""
    return [str(word) for word in company_rules(company).get("products") or []]


@dataclass
class CompanyMatcher:
    companies: list[Mapping]

    def __post_init__(self) -> None:
        # 名字 → 公司 id；两家都用的名字算先列出来的那家。
        self._chinese: dict[str, int] = {}
        self._folded: dict[str, int] = {}
        self._sensitive: dict[str, int] = {}
        self._exclude: dict[int, Exclusion] = {}
        # 公司 id → (要佐证的别名, 佐证词正则, {别名: 冲突词正则})
        self._needs: dict[int, tuple[frozenset[str], re.Pattern[str] | None, dict[str, re.Pattern[str]]]] = {}
        for company in self.companies:
            company_id = int(company["id"])
            specs = iter_alias_specs(company)
            for text, casefold in specs:
                if is_cjk_alias(text):
                    self._chinese.setdefault(text, company_id)
                elif casefold:
                    self._folded.setdefault(text.casefold(), company_id)
                else:
                    self._sensitive.setdefault(text, company_id)
            rules = company_rules(company)
            if (exclusion := Exclusion.of(company)) is not None:
                self._exclude[company_id] = exclusion
            needs = rules.get("needs") or {}
            if isinstance(needs, dict) and needs:
                guarded = frozenset(str(alias) for alias in needs)
                words = {str(word) for items in needs.values() for word in (items or []) if str(word).strip()}
                # 这家公司其他不受约束的写法（「Apple」「iPhone」「苹果公司」）本身也是佐证。
                words.update(text for text, _fold in specs if text not in guarded)
                ordered = sorted(words, key=len, reverse=True)
                corroborate = re.compile("|".join(_word_pattern(word) for word in ordered)) if ordered else None
                conflicts = {}
                for alias, items in (rules.get("conflicts") or {}).items():
                    terms = sorted({str(item) for item in items or [] if str(item).strip()}, key=len, reverse=True)
                    if terms:
                        conflicts[str(alias)] = re.compile("|".join(_word_pattern(term) for term in terms))
                self._needs[company_id] = (guarded, corroborate, conflicts)
        self._names = NameFinder(self._chinese, self._folded, self._sensitive)

    @cached_property
    def products(self) -> CompanyMatcher | None:
        """只认产品名的匹配器，一家都没有产品名就是 None。这个匹配器自己只认公司名。"""
        rows = [
            {"id": company["id"], "aliases": words, "alias_rules": {"exclude": company_rules(company).get("exclude")}}
            for company in self.companies
            if (words := company_products(company))
        ]
        return CompanyMatcher(rows) if rows else None

    def spans(self, text: str, *, blocked: frozenset = frozenset()) -> list[tuple[int, int, int]]:
        """blocked：这篇里没有佐证、不算数的 (公司 id, 别名)。由 document() 算出来。"""
        if not text:
            return []
        text = scrub_publisher_noise(text)
        found = [(start, end, self._chinese[text[start:end]]) for start, end in self._names.chinese(text)]
        latin = [(start, end, self._folded.get(text[start:end].casefold())) for start, end in self._names.folded(text)]
        latin += [(start, end, self._sensitive[text[start:end]]) for start, end in self._names.sensitive(text)]
        found.extend(_take_longest([hit for hit in latin if hit[2] is not None]))
        if not (self._exclude or blocked):
            return found
        kept: list[tuple[int, int, int]] = []
        for start, end, company_id in found:
            if blocked and (company_id, text[start:end]) in blocked:
                continue
            exclude = self._exclude.get(company_id)
            if exclude is None or not exclude.covers(text, start, end):
                kept.append((start, end, company_id))
        return kept

    def count(self, text: str) -> dict[int, int]:
        counts: dict[int, int] = {}
        for _start, _end, company_id in self.spans(text):
            counts[company_id] = counts.get(company_id, 0) + 1
        return counts

    def document(self, *texts: str) -> DocumentMatcher:
        """一篇文章用的匹配器：「苹果」这类有歧义的别名，按全文判断一次算不算。

        有佐证词就算；没有佐证词时，给了冲突词的别名只在出现冲突词（说明可能在讲水果、粮食）时才不算，
        没给冲突词的别名一律不算。
        """
        if not self._needs:
            return DocumentMatcher(self, frozenset())
        full = scrub_publisher_noise("\n".join(text or "" for text in texts))
        blocked: set[tuple[int, str]] = set()
        for company_id, (guarded, corroborate, conflicts) in self._needs.items():
            if corroborate is not None and corroborate.search(full):
                continue
            for alias in guarded:
                conflict = conflicts.get(alias)
                if conflict is None or conflict.search(full):
                    blocked.add((company_id, alias))
        return DocumentMatcher(self, frozenset(blocked))


@dataclass(frozen=True)
class DocumentMatcher:
    """绑定了一篇文章的匹配器。没有佐证的歧义别名在这篇里一律不算。"""

    base: CompanyMatcher
    blocked: frozenset

    def spans(self, text: str) -> list[tuple[int, int, int]]:
        return self.base.spans(text, blocked=self.blocked)

    def count(self, text: str) -> dict[int, int]:
        counts: dict[int, int] = {}
        for _start, _end, company_id in self.spans(text):
            counts[company_id] = counts.get(company_id, 0) + 1
        return counts


def sentence_pieces(text: str) -> list[str]:
    return [part.strip() for part in _SENTENCE.findall(text or "") if part.strip()]


def incidental_sentence(text: str) -> bool:
    return bool(_INCIDENTAL.search(text or ""))


def is_latin_text(text: str) -> bool:
    """正文主要是英文：字母够多，汉字不到字母数的四分之一。中文文章里夹几个英文名字不算。"""
    letters = len(_LATIN_LETTER.findall(text or ""))
    if letters < LATIN_MIN_LETTERS:
        return False
    return len(_CJK_CHAR.findall(text or "")) * 4 < letters


def latin_sentences(text: str) -> list[str]:
    """英文按句切。段落内的换行先接回去（Markdown 里单个换行就是空格，硬换行的稿子也一样切）。"""
    found: list[str] = []
    for block in _BLANK_LINE.split(text or ""):
        joined = " ".join(line.strip() for line in block.splitlines() if line.strip())
        start = 0
        for match in _LATIN_END.finditer(joined):
            words = joined[start : match.start()].split()
            last = words[-1].lower().strip("\"'“‘(") if words else ""
            following = joined[match.end() :].split(maxsplit=1)
            nxt = following[0] if following else ""
            # 缩写、单个字母的人名缩写（J. Smith）、后面接小写词的点（Inc. said）都不断句。
            # iPhone、eBay 这种小写开头、中间有大写的是名字，照样断。
            continues = nxt[:1].islower() and not any(char.isupper() for char in nxt[1:])
            if last in _NO_BREAK_AFTER or (len(last) == 1 and last.isalpha()) or continues:
                continue
            piece = joined[start : match.end()].strip()
            if piece:
                found.append(piece)
            start = match.end()
        tail = joined[start:].strip()
        if tail:
            found.append(tail)
    return found


def latin_incidental_sentence(text: str) -> bool:
    return bool(_LATIN_INCIDENTAL.search(text or "")) or incidental_sentence(text)


def substantive_text(text: str) -> str:
    return "\n".join(part for part in sentence_pieces(text) if not incidental_sentence(part))


def title_subject(title: str) -> str:
    """标题去掉拿别家打比方的那几个字。剩下的还写着这家公司，才算标题在讲它。"""
    return _COMPARED.sub(" ", title or "")


def early_main_text(body: str) -> str:
    """正文开头几段，去掉类比和顺带一提的句子。卡片用它判断是不是主线。"""
    blocks = [block.strip() for block in re.split(r"\n\s*\n", body or "") if block.strip()]
    if not blocks and (body or "").strip():
        blocks = [(body or "").strip()]
    chosen = blocks[:3]
    # 开头若只是「广告」这种标题残留，再多看两段，避免主线被标题行挤出窗口。
    if len(blocks) > 3 and chosen and all(len(block) <= 12 for block in chosen):
        chosen = blocks[:5]
    return substantive_text("\n".join(chosen))


def company_on_card(title: str, body: str, *, name: str, aliases: Iterable[str] = (), depth: str = "") -> bool:
    """卡片只留标题里的公司，或正文开头真正在讨论的公司。一带而过、后文顺带提到的不上卡片。"""
    if depth == DEPTH_TITLE:
        return True
    if depth == DEPTH_PASSING:
        return False
    names = [name, *aliases]
    names = [item.strip() for item in names if isinstance(item, str) and len(item.strip()) >= 2]
    if not names:
        return False
    title = scrub_publisher_noise(title or "")
    if any(item in title for item in names):
        return True
    early = scrub_publisher_noise(early_main_text(body))
    if not any(item in early for item in names):
        return False
    sentences = sentence_pieces(early)
    hits = [sentence for sentence in sentences if any(item in sentence for item in names)]
    if not hits:
        return False
    # 开头已经写了好几句，公司只在其中一句短话里出现，当作顺带一提。
    if len(sentences) >= 3 and len(hits) == 1 and len(hits[0]) <= 48:
        return False
    return True


def classify_depth(title_hits: int, section_hits: Iterable[int], *, structured: bool) -> str | None:
    sections = [count for count in section_hits]
    body_hits = sum(sections)
    sections_hit = sum(1 for count in sections if count > 0)
    if title_hits + body_hits <= 0:
        return None
    if title_hits > 0:
        return DEPTH_TITLE
    if not structured:
        if body_hits >= UNSTRUCTURED_WHOLE_HITS:
            return DEPTH_WHOLE
        return DEPTH_PASSING
    if sections_hit >= 2 or body_hits >= STRUCTURED_SECTION_WHOLE_HITS:
        return DEPTH_WHOLE
    if sections_hit == 1 and body_hits >= 2:
        return DEPTH_SECTION
    return DEPTH_PASSING


def _latin_mentions(
    matcher: DocumentMatcher,
    title_counts: dict[int, int],
    raw_counts: list[dict[int, int]],
    raw_sections: list[str],
    sections: list[str],
    structured: bool,
) -> list[tuple[int, str, int]]:
    """英文文章的深度。规则见 docs/mentions.md「英文文章」。"""
    # 每一句：(所在章节, 这句里谈到的公司)。举例、类比的句子不算谈到。
    sentences: list[tuple[int, frozenset[int]]] = []
    in_heading: set[int] = set()
    for index, (raw, text) in enumerate(zip(raw_sections, sections, strict=True)):
        heading = _HEADING_LINE.match(raw)
        if structured and heading:
            in_heading.update(matcher.count(markdown_to_text(heading.group(1))))
        for sentence in latin_sentences(text):
            named = frozenset() if latin_incidental_sentence(sentence) else frozenset(matcher.count(sentence))
            sentences.append((index, named))
    total = len(sentences)
    need_whole = max(LATIN_WHOLE_MIN, math.ceil(LATIN_WHOLE_SHARE * total))
    company_ids = set(title_counts)
    for counts in raw_counts:
        company_ids.update(counts)
    sentence_hits = {
        company_id: sum(company_id in named for _section, named in sentences) for company_id in company_ids
    }
    most = max(sentence_hits.values(), default=0)
    lead: set[int] = set()
    for _section, named in sentences[:LATIN_LEAD]:
        lead.update(named)
    found: list[tuple[int, str, int]] = []
    for company_id in company_ids:
        title_hits = title_counts.get(company_id, 0)
        raw_hits = sum(counts.get(company_id, 0) for counts in raw_counts)
        if title_hits + raw_hits <= 0:
            continue
        flags = [company_id in named for _section, named in sentences]
        hits = sentence_hits[company_id]
        lead_subject = company_id in lead and hits >= LATIN_WHOLE_MIN and hits == most
        per_section: dict[int, int] = {}
        for (section, _named), flag in zip(sentences, flags, strict=True):
            if flag:
                per_section[section] = per_section.get(section, 0) + 1
        window = sum(flags[:LATIN_WINDOW])
        best_window = window
        for end in range(LATIN_WINDOW, total):
            window += flags[end] - flags[end - LATIN_WINDOW]
            best_window = max(best_window, window)
        one_section = (
            structured
            and len(sections) >= 3
            and hits > 0
            and max(per_section.values()) >= LATIN_ONE_SECTION_SHARE * hits
        )
        if title_hits > 0:
            depth = DEPTH_TITLE
        elif (hits >= need_whole or lead_subject) and not one_section:
            depth = DEPTH_WHOLE
        elif hits >= need_whole or best_window >= LATIN_WINDOW_HITS or company_id in in_heading:
            depth = DEPTH_SECTION
        else:
            depth = DEPTH_PASSING
        found.append((company_id, depth, title_hits + raw_hits))
    return found


def mentions_for_document(matcher: CompanyMatcher, title: str, body_md: str) -> list[tuple[int, str, int]]:
    _frontmatter, body = split_frontmatter(body_md)
    body = strip_duplicate_title(body, title)
    raw_sections, structured = split_markdown_sections(body)
    sections = [markdown_to_text(section) for section in raw_sections]
    matcher = matcher.document(title, "\n".join(sections))
    title_counts = matcher.count(title_subject(title))
    raw_counts = [matcher.count(section) for section in sections]
    if is_latin_text("\n".join(sections)):
        found = _latin_mentions(matcher, title_counts, raw_counts, raw_sections, sections, structured)
    else:
        found = _chinese_mentions(matcher, title_counts, raw_counts, sections, structured)
    # 标题里拿它打了比方、正文一次没写到的，记成一带而过。
    listed = {company_id for company_id, _depth, _count in found}
    compared = matcher.count(title).items()
    return found + [(cid, DEPTH_PASSING, count) for cid, count in compared if cid not in listed]


def _spoken_share(text: str, company_id: int, matchers: list[CompanyMatcher | DocumentMatcher]) -> float:
    """说到这家公司的句子占全文句子的几成。拿它举例、打比方的句子不算说到。"""
    latin = is_latin_text(text)
    sentences = latin_sentences(text) if latin else sentence_pieces(text)
    aside = latin_incidental_sentence if latin else incidental_sentence
    spoken = [
        sentence for sentence in sentences
        if any(company_id in matcher.count(sentence) for matcher in matchers) and not aside(sentence)
    ]
    return len(spoken) / max(1, len(sentences))


def document_mentions(matcher: CompanyMatcher, title: str, body_md: str) -> list[Mention]:
    """一篇文章该记哪几家公司：照公司名认的（mentions_for_document），加上只写了产品名的。"""
    found = {row[0]: Mention(*row) for row in mentions_for_document(matcher, title, body_md)}
    products = matcher.products
    if products is None:
        return [*found.values()]
    _frontmatter, body = split_frontmatter(body_md)
    text = markdown_to_text(strip_duplicate_title(body, title))
    titled, written = products.count(title_subject(title)), products.count(text)
    hits = {company_id: mention.hits for company_id, mention in found.items()}
    for counts in (titled, written):
        for company_id, count in counts.items():
            hits[company_id] = hits.get(company_id, 0) + count
    for company_id in {*titled, *written}:
        named = found[company_id].depth if company_id in found else DEPTH_PASSING
        if company_id in titled:
            depth = DEPTH_TITLE
        elif (
            named == DEPTH_PASSING and hits[company_id] >= PRODUCT_HITS and hits[company_id] == max(hits.values())
            and _spoken_share(text, company_id, [matcher.document(title, text), products]) >= PRODUCT_SHARE
        ):
            depth = DEPTH_WHOLE
        else:
            continue
        if named != DEPTH_TITLE:
            found[company_id] = Mention(company_id, depth, hits[company_id], named == DEPTH_PASSING)
    return [*found.values()]


def _chinese_mentions(
    matcher: DocumentMatcher,
    title_counts: dict[int, int],
    raw_counts: list[dict[int, int]],
    sections: list[str],
    structured: bool,
) -> list[tuple[int, str, int]]:
    substantive_counts = [matcher.count(substantive_text(section)) for section in sections]
    sentences = sentence_pieces("\n".join(sections))
    sentence_hits: dict[int, int] = {}
    for sentence in sentences:
        if incidental_sentence(sentence):
            continue
        for company_id in matcher.count(sentence):
            sentence_hits[company_id] = sentence_hits.get(company_id, 0) + 1
    company_ids = set(title_counts)
    for counts in raw_counts:
        company_ids.update(counts)
    found: list[tuple[int, str, int]] = []
    for company_id in company_ids:
        title_hits = title_counts.get(company_id, 0)
        raw_per = [counts.get(company_id, 0) for counts in raw_counts]
        substantive_per = [counts.get(company_id, 0) for counts in substantive_counts]
        raw_hits = sum(raw_per)
        if title_hits + raw_hits <= 0:
            continue
        incidental_only = title_hits == 0 and sum(substantive_per) == 0 and raw_hits > 0
        # 长文里只在一句里出现，即使这句话把名字重复了几遍，也不是全文都在谈。
        one_liner = (
            title_hits == 0
            and not incidental_only
            and len(sentences) >= 3
            and sentence_hits.get(company_id, 0) <= 1
        )
        if incidental_only or one_liner:
            depth = DEPTH_PASSING
        else:
            depth = classify_depth(title_hits, substantive_per, structured=structured)
        if depth is None:
            continue
        found.append((company_id, depth, title_hits + raw_hits))
    return found


def body_for_mentions(body_md: str, *, body_text: str = "", ocr_text: str = "") -> str:
    """短正文时把图片字并进提及扫描；长文仍只看正文，避免水印、表情包乱挂。

    门槛与观点侧 OCR_CARRIES / SHORT_BODY_CHARS 一致：截图帖的判断写在图里，不挂就抽不到分家观点。
    """
    from researchlib.ocr import SHORT_BODY_CHARS, append_ocr

    if (ocr_text or "").strip() and len(body_text or "") < SHORT_BODY_CHARS:
        return append_ocr(body_md, ocr_text)
    return body_md


def article_mention_rows(conn, article, matcher: CompanyMatcher) -> list[Mention]:
    """按一篇 articles 行算出应写入的提及（含短正文 OCR）。重复稿返回空。"""
    if article is None or article["duplicate_of"]:
        return []
    body = body_for_mentions(
        article["body_md"] or "",
        body_text=article.get("body_text") or "",
        ocr_text=article.get("ocr_text") or "",
    )
    if is_official(article.get("raw_meta")):
        # 官方文件只挂在发它的那家公司下面（标题开头写着）：正文里的客户、竞品、被投公司只是带到。公告的括号里写着是哪
        # 件事，「英伟达 50 亿美元入股」是英特尔登的，不摆到英伟达那一页。
        issuer = (article["title"] or "").partition("（")[0]
        rows = [Mention(*row) for row in mentions_for_document(matcher, issuer, body)]
        return [row for row in rows if row.depth == DEPTH_TITLE]
    return document_mentions(matcher, article["title"] or "", body)


def rebuild_article(conn, article_id: int, matcher: CompanyMatcher | None = None) -> list[Mention]:
    """重算单篇提及并写入。matcher 可复用，避免批量时反复加载公司表。"""
    if matcher is None:
        matcher = CompanyMatcher(load_company_rows(conn))
    article = conn.execute(
        """
        SELECT id, title, body_md, body_text, ocr_text, duplicate_of, source_id, raw_meta
        FROM articles WHERE id = %s
        """,
        (article_id,),
    ).fetchone()
    rows = article_mention_rows(conn, article, matcher)
    if article is not None:
        replace_mentions(conn, int(article["id"]), rows)
    return rows


def rebuild_articles(conn, article_ids: list[int]) -> int:
    """重算若干篇提及。返回实际处理的篇数。"""
    ids = [int(item) for item in article_ids if int(item) > 0]
    if not ids:
        return 0
    matcher = CompanyMatcher(load_company_rows(conn))
    done = 0
    for article_id in ids:
        article = conn.execute(
            """
            SELECT id, title, body_md, body_text, ocr_text, duplicate_of, source_id, raw_meta
            FROM articles WHERE id = %s
            """,
            (article_id,),
        ).fetchone()
        if article is None:
            continue
        replace_mentions(conn, int(article["id"]), article_mention_rows(conn, article, matcher))
        done += 1
    conn.commit()
    return done


def replace_mentions(conn, article_id: int, rows: Iterable[tuple]) -> None:
    """rows 是 Mention，或者只有前三项的（照公司名认的）。"""
    conn.execute("DELETE FROM article_mentions WHERE article_id = %s", (article_id,))
    if not rows:
        return
    with conn.cursor() as cur:
        cur.executemany(
            """
            INSERT INTO article_mentions (article_id, company_id, depth, hit_count, by_product)
            VALUES (%s, %s, %s, %s, %s)
            """,
            [(article_id, *Mention(*row)) for row in rows],
        )


class CompanyRows(list):
    """公司表读出来的几行。read_as 是内容的指纹，一次请求里认二三十回公司名，只算一遍。"""

    @cached_property
    def read_as(self) -> tuple:
        return tuple(
            (int(row["id"]), row.get("name_zh"), row.get("name_en"), row.get("ticker"), tuple(row.get("aliases") or ()),
             json.dumps(company_rules(row), ensure_ascii=False, sort_keys=True))
            for row in self
        )


def load_company_rows(conn) -> CompanyRows:
    return CompanyRows(
        conn.execute(
            """
            SELECT id, ticker, name_zh, name_en, market, aliases, alias_rules
            FROM companies
            ORDER BY id
            """
        ).fetchall()
    )


FINGERPRINT_KEY = "mentions_fingerprint"


# 提及算法版本：短正文并入 OCR 后升一档；启动时只重算短正文+OCR 篇，避免全库扫一遍。
ALGO_KEY = "mentions_algo"
ALGO_VERSION = "ocr-short-1"


def companies_fingerprint(rows: list[dict]) -> str:
    """公司表里影响匹配的字段（名字、代码、简称、歧义规则）加上深度规则版本的指纹。变了就要重算提及。"""
    import hashlib

    payload = [
        [
            int(row["id"]),
            row["name_zh"],
            row["name_en"] or "",
            row["ticker"] or "",
            sorted(row["aliases"] or []),
            json.dumps(company_rules(row), ensure_ascii=False, sort_keys=True),
        ]
        for row in sorted(rows, key=lambda item: int(item["id"]))
    ]
    # 深度规则的版本也算进去：规则一改，启动时就重算。
    payload = [["rules", MENTION_RULES_VERSION], *payload]
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False).encode("utf-8")).hexdigest()


def rebuild_all(conn) -> int:
    rows_for_matcher = load_company_rows(conn)
    matcher = CompanyMatcher(rows_for_matcher)
    articles = conn.execute("SELECT id FROM articles ORDER BY id").fetchall()
    for item in articles:
        # 一篇一篇取正文，几万篇也不必一次读进内存。短正文会并上 ocr_text。
        article = conn.execute(
            """
            SELECT id, title, body_md, body_text, ocr_text, duplicate_of, source_id, raw_meta
            FROM articles WHERE id = %s
            """,
            (item["id"],),
        ).fetchone()
        if article is None:
            continue
        replace_mentions(conn, article["id"], article_mention_rows(conn, article, matcher))
        conn.commit()
    mark_current(conn, rows_for_matcher)
    conn.commit()
    _set_algo_version(conn)
    return len(articles)


def mark_current(conn, rows: list[dict]) -> None:
    """记下全部提及是按这张公司表算的。不提交。"""
    conn.execute(
        """
        INSERT INTO app_state (key, value, updated_at) VALUES (%s, %s, now())
        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()
        """,
        (FINGERPRINT_KEY, companies_fingerprint(rows)),
    )


def mentions_stale(conn) -> bool:
    """公司表或深度规则版本和上次重算时不一样（或者从没记过），就算过期。没有文章时不算。"""
    row = conn.execute("SELECT value FROM app_state WHERE key = %s", (FINGERPRINT_KEY,)).fetchone()
    current = companies_fingerprint(load_company_rows(conn))
    if row is not None and row["value"] == current:
        return False
    has_articles = conn.execute("SELECT EXISTS (SELECT 1 FROM articles) AS e").fetchone()["e"]
    if not has_articles:
        conn.execute(
            """
            INSERT INTO app_state (key, value, updated_at) VALUES (%s, %s, now())
            ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()
            """,
            (FINGERPRINT_KEY, current),
        )
        conn.commit()
        return False
    return True


def algo_stale(conn) -> bool:
    row = conn.execute("SELECT value FROM app_state WHERE key = %s", (ALGO_KEY,)).fetchone()
    return row is None or row["value"] != ALGO_VERSION


def _set_algo_version(conn) -> None:
    conn.execute(
        """
        INSERT INTO app_state (key, value, updated_at) VALUES (%s, %s, now())
        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()
        """,
        (ALGO_KEY, ALGO_VERSION),
    )
    conn.commit()


def rebuild_short_ocr(conn) -> int:
    """算法升级：只重算短正文且已有 OCR 的篇（长文提及规则未变）。"""
    from researchlib.ocr import SHORT_BODY_CHARS

    rows_for_matcher = load_company_rows(conn)
    matcher = CompanyMatcher(rows_for_matcher)
    articles = conn.execute(
        """
        SELECT id FROM articles
        WHERE length(coalesce(body_text, '')) < %s
          AND coalesce(ocr_hash, '') <> ''
        ORDER BY id
        """,
        (SHORT_BODY_CHARS,),
    ).fetchall()
    for item in articles:
        article = conn.execute(
            """
            SELECT id, title, body_md, body_text, ocr_text, duplicate_of, source_id, raw_meta
            FROM articles WHERE id = %s
            """,
            (item["id"],),
        ).fetchone()
        if article is None:
            continue
        replace_mentions(conn, article["id"], article_mention_rows(conn, article, matcher))
        conn.commit()
    _set_algo_version(conn)
    return len(articles)


def rebuild_if_stale(settings) -> int:
    """应用启动后在后台跑：别名变了全量重算；提及算法升档则只重算短正文+OCR。"""
    import logging

    from researchlib.db import connect

    logger = logging.getLogger("researchlib.mentions")
    conn = connect(settings)
    try:
        total = 0
        if algo_stale(conn):
            logger.warning("提及算法升档，后台重算短正文+OCR 文章的公司提及")
            total += rebuild_short_ocr(conn)
            logger.warning("短正文+OCR 提及重算完成：%s 篇", total)
        if mentions_stale(conn):
            logger.warning("公司别名变了，后台重算全部文章的公司提及")
            count = rebuild_all(conn)
            logger.warning("公司提及重算完成：%s 篇", count)
            total += count
        return total
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="按当前公司别名重算全部文章的提及深度")
    parser.parse_args(argv)
    from researchlib.config import Settings
    from researchlib.db import prepare

    settings = Settings.from_env()
    conn = prepare(settings)
    try:
        count = rebuild_all(conn)
    finally:
        conn.close()
    print(f"已重算 {count} 篇文章的公司提及")
    return 0


if __name__ == "__main__":
    sys.exit(main())
