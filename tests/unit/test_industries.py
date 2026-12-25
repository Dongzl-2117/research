"""只写了一个行业名字的问法。"""

import pytest

from researchlib import brands, industries, people, wordings


@pytest.mark.parametrize(("typed", "trade"), [
    ("咖啡", "咖啡"), ("咖啡行业", "咖啡"), ("咖啡 行业", "咖啡"), ("咖啡这门生意", "咖啡"), ("咖啡这个行业", "咖啡"),
    ("咖啡这一行", "咖啡"), ("零售业", "零售"), ("快递行业怎么样？", "快递"), ("新能源车行业", "新能源车"),
    # 长的先认：「银行业」是银行，「咖啡店」不是咖啡。
    ("银行", "银行"), ("银行业", "银行"), ("咖啡店", "咖啡店"),
    # 夹着字母的，大小写、空格怎么打都行，照读者写的那样交回来。
    ("saas", "saas"), ("SaaS 行业", "SaaS"), ("AI眼镜", "AI眼镜"), ("AI 眼镜", "AI 眼镜"), ("3D打印", "3D打印"),
])
def test_a_trade_typed_on_its_own_is_known(typed, trade):
    assert industries.only(typed) == trade


@pytest.mark.parametrize("text", [
    "咖啡为什么涨价", "咖啡机", "瑞幸咖啡", "外卖市场", "咖啡和奶茶",  # 还写了别的
    "护城河", "定价权", "网络效应", "现金流",  # 讲道理的词，照它自己的意思找
    "行业", "生意", "这门生意", "",
])
def test_anything_more_is_read_as_typed(text):
    assert industries.only(text) == ""


def test_no_trade_is_also_a_company_or_a_person():
    """名单里的都是行业，不和公司、牌子、人名重。"""
    for name in industries.NAMES:
        assert industries.only(name) == name and industries.only(f"{name}行业") == name
        assert not brands.named(name) and not people.named(name), name
    assert len(set(industries.NAMES)) == len(industries.NAMES)
    assert wordings.named("云计算")  # 几种叫法一起找，和这里不冲突
