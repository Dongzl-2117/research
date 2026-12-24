"""重排的小模型：切词、读得快不快、读不了怎么办。用的就是仓库里那一份模型。"""

import json
import time

import pytest

from researchlib import rerank

ASKED = "仓储会员店为什么赚钱"
ANSWER = "《随手记》\n仓储会员店不靠货价赚钱。货按接近成本的价钱卖，利润几乎全在会员费里，便宜又让人愿意续费，店越滚越大。"
REPEATS = "《随手记》\n仓储会员店为什么赚钱？这个问题问了好几个人，都说不清楚，仓储会员店门口的人倒是越来越多。"
ASIDE = "《随手记》\n周末带孩子去爬山，路上堵了两个小时，山顶风很大，下山吃了一碗面。"


@pytest.fixture(scope="module")
def reader():
    return rerank.Reader(rerank.FOLDER)


@pytest.fixture(scope="module")
def words():
    return json.loads((rerank.FOLDER / "tokens.json").read_text(encoding="utf-8"))


def test_the_pieces_with_the_smallest_numbers_are_joined_first():
    """编号小的先并，一样大的先并左边的；词表里没有的字按字节写，换行自成一个词，前后各自从头切。"""
    vocabulary = [
        "<pad>", "<eos>", "<bos>", "<unk>", *(f"<0x{value:02X}>" for value in range(256)),
        "\n", "甲乙", "乙丙", "▁甲乙", "丙丁", "▁", "甲", "乙", "丙", "丁",
    ]
    tokens = rerank.Tokens(vocabulary)

    def cut(text):
        return [vocabulary[number] for number in tokens.encode(text)]

    assert cut("甲乙丙丁") == ["▁甲乙", "丙丁"]  # 甲乙先并，乙丙就并不成了
    assert cut("乙丙丁") == ["▁", "乙丙", "丁"]
    assert cut("甲乙\n甲 丙丁") == ["▁甲乙", "\n", "▁", "甲", "▁", "丙丁"]
    assert cut("戊") == ["▁", "<0xE6>", "<0x88>", "<0x8A>"]
    assert cut("") == []
