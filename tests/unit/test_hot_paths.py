"""热点路径上为了快换的写法，和一眼看得懂的慢写法逐条比：结果要一样。"""

import random
import re

from researchlib.claims import REPOST_LEAST, may_repeat, repost_keys, same_key
from researchlib.mentions import Exclusion, WholeWords, trie_regex

NAMES = {"App", "Apple", "Apple TV", "AT&T", "3M", "Éclair", "C.H. Robinson", "eBay", "Meta", "Metaverse", "-X"}


def _one_by_one(names, text):
    """长的先试、前后不挨字母数字，从左往右不重叠。"""
    words = "|".join(re.escape(name) for name in sorted(names, key=len, reverse=True))
    return [found.span() for found in re.finditer(f"(?<![A-Za-z0-9])(?:{words})(?![A-Za-z0-9])", text)]


def test_whole_words_finds_what_trying_every_name_finds():
    rng = random.Random(7)
    pieces = [*NAMES, " ", " ", ", ", ".", "s", "pineapple", "苹果", "Metadata", "é", "3", "M", "&", "\n", "-"]
    finder = WholeWords(NAMES)
    for _ in range(3000):
        text = "".join(rng.choice(pieces) for _ in range(rng.randrange(1, 14)))
        assert list(finder.spans(text)) == _one_by_one(NAMES, text), text


def test_trie_takes_the_longest_name():
    names = {"美团", "美团外卖", "美的", "美"}
    assert re.findall(trie_regex(names), "美团外卖和美的、美团、美国") == ["美团外卖", "美的", "美团", "美"]


def test_exclusion_looks_only_around_the_name():
    rule = Exclusion([r"烟台\s*苹果", r"苹果(?=树)"])
    far = "很长的一段话。" * 50
    text = f"{far}烟台  苹果和苹果树，还有苹果手机。{far}"
    spans = [found.span() for found in re.finditer("苹果", text)]
    assert [rule.covers(text, *span) for span in spans] == [True, True, False]


def test_may_repeat_misses_no_pair():
    rng = random.Random(11)
    words = [
        "茅台的渠道利润在往回收", "直营占比还会再提高", "批价跌了以后经销商先难受", "一瓶酒赚多少钱说得很清楚",
        "。", "1499 元",
    ]
    views = [
        {"judgment": "".join(rng.choices(words, k=rng.randrange(0, 4))),
         "quote": "".join(rng.choices(words, k=rng.randrange(0, 5))), "date": f"2026-0{rng.randrange(1, 9)}-11"}
        for _ in range(120)
    ]
    keys = repost_keys(views)
    found = may_repeat(keys)
    pairs = {
        (one, two) for one in range(len(keys)) for two in range(len(keys))
        if one != two and any(
            min(len(mine), len(theirs)) >= least and (mine in theirs or theirs in mine)
            for mine, theirs, least in zip(keys[one][:2], keys[two][:2], REPOST_LEAST, strict=True)
        )
    }
    assert pairs and {(one, two) for one, others in enumerate(found) for two in others} >= pairs
    assert any(same_key(keys[one], keys[two]) for one, two in pairs)
