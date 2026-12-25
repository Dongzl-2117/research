"""英文的 billion、million 写成中文时差了十倍的，照原文改回来。"""

import pytest

from researchlib.amounts import fixer


@pytest.mark.parametrize(
    ("source", "written", "right"),
    [
        ("Sales in the region reached $25.5 billion.", "收入 25.5 亿美元，增长 38%。", "收入 255 亿美元，增长 38%。"),
        ("It is not worth $600 million.", "这项业务不值 600 亿美元", "这项业务不值 6 亿美元"),
        ("A company worth $1.2 trillion", "市值1.2亿美元的公司", "市值1.2万亿美元的公司"),
        ("They spent $40 million on it.", "花了40万美元", "花了4000万美元"),
        ("In 2016 they paid $20 billion for a license.", "20亿美元买授权", "200亿美元买授权"),
        ("The board wants $10-15 billion.", "要10 亿至 15 亿美元", "要100 亿至 150 亿美元"),
        ("The board wants $10 to $15 billion.", "要 10-15 亿美元", "要 100-150 亿美元"),
        ("raise $80 billion, including a $10 billion deal with an insurer", "融资800亿美元（含保险公司10亿）",
         "融资800亿美元（含保险公司100亿）"),
        ("Revenue was RMB 11.1 billion.", "收入 11.1 亿元", "收入 111 亿元"),
        ("They paid $9 billion (https://example.com/a-deal-for-900-million).", "付了 9 亿美元", "付了 90 亿美元"),
        # 有一处没带货币符号，也还是钱。
        ("Sales of $25.5 billion. The 25.5 billion is a record.", "收入 25.5 亿美元", "收入 255 亿美元"),
        # 小数点挪了位置。
        ("operating cash flow last year was $630 million", "经营现金流6300万美元", "经营现金流6.3亿美元"),
        ("operating cash flow last year was $630 million", "经营现金流 63 亿美元", "经营现金流 6.3 亿美元"),
    ],
)
def test_a_figure_copied_with_the_wrong_unit_is_put_right(source, written, right):
    assert fixer(source)(written) == right
    assert fixer(source)(right) == right


@pytest.mark.parametrize(
    ("source", "written"),
    [
        # 写对了的。
        ("It is still a $10+ billion business.", "仍是 100 亿美元以上的生意"),
        ("a billion and a half dollars in free cash flow, a $15 billion fab", "自由现金流仅 15 亿美元"),
        ("They could do 10, 15, maybe $20 billion, a $100-billion-dollar business someday", "可到 100 亿、150 亿美元"),
        ("half a billion dollars, then $5 billion", "先是 5 亿美元"),
        # 原文两种单位都写过这个数，或者另有一处就是这么大。
        ("$5 billion in sales, $5 million in profit", "收入 5 亿美元"),
        ("$3.5 billion in sales, $350 million in profit", "利润 3.5 亿美元"),
        ("Sales were $25.5 billion, or 25.5 亿美元 by another count.", "收入 25.5 亿美元"),
        ("$63 billion in sales, $630 million in profit", "利润 6300 万美元"),
        # 只有一位数字的，位数对不上可能是另一个数。
        ("$3 billion in sales", "市值 300 亿美元"),
        # 不是钱的不碰。
        ("a tool for 10 million people", "十年前是一家 10万人的公司"),
        ("$5 billion in sales", "有 5亿月活"),
        ("$5 billion in sales", "月活 5亿，对手 2亿"),
        # 中文文章照抄的数，别的写法认不全。
        ("市值从 2100w 美元涨到 11.2 亿美元，另一家公司的收入是 $210M。", "市值从 2100 万美元涨到 11.2 亿美元"),
        # 原文没有英文的大数。
        ("营收 25.5 亿美元", "营收 2.55 亿美元"),
        ("", "营收 2.55 亿美元"),
    ],
)
def test_anything_else_is_left_alone(source, written):
    assert fixer(source)(written) == written


def test_nothing_to_read_is_fine():
    assert fixer("$5 billion")("") == ""
