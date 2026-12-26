"""哪样东西是哪家公司的：名单写得对不对，问话里认不认得出。"""

import re

import pytest

from researchlib import products
from researchlib.company_seed import SEEDS


def owners(text: str) -> list[tuple[str, str]]:
    """（哪家公司的, 问话里的那几个字）。"""
    return [(company, text[start:end]) for start, end, company, _forms in products.named(text)]


def test_the_list_names_each_product_once():
    names = [name.lower() for line in products.OWNED.strip().split("\n")
             for thing in re.split(r"、(?![^（]*）)", line.partition("：")[2])
             for name in thing.partition("（")[0].split("=")]
    assert len(names) == len(set(names)) == len(products._KNOWN) > 150
    assert all(name == name.strip() and len(name) > 1 for name in names)
    # 公司表里得有这家公司；登记成别名的（微信、Temu）问到它就是问到了公司，不用再收。
    aliases = {seed.name_zh: {alias.lower() for alias in seed.aliases} for seed in SEEDS}
    assert not [name for name, (company, _forms) in products._KNOWN.items() if name in aliases[company]]
    assert products.ALIASES <= set().union(*aliases.values())


def test_every_listed_product_is_recognized_when_asked_about():
    for name, (company, forms) in products._KNOWN.items():
        assert owners(f"为什么{name}赚钱") == [(company, name)], name
        assert name in [form.lower() for form in forms]


@pytest.mark.parametrize(("text", "found"), [
    ("山姆为什么赚钱", [("沃尔玛", "山姆")]),
    ("Sam's Club 会员费", [("沃尔玛", "Sam's Club")]),
    ("淘宝闪购怎么赚钱", [("阿里巴巴", "淘宝闪购")]),
    ("aws和Azure的护城河", [("亚马逊", "aws"), ("微软", "Azure")]),
    ("Disney+ 赚钱了吗", [("迪士尼", "Disney+")]),
    # 名字里嵌着别家的牌子的，是它自己那家的。
    ("漫威争锋为什么能火", [("网易", "漫威争锋")]), ("漫威为什么能火", [("迪士尼", "漫威")]),
    # 嵌在别的词里的不是它。
    ("供应链家电", []), ("iPadOS 更新了什么", []), ("flaws in the plan", []),
    # 公司自己的名字、登记成别名的不归这里管。
    ("微信为什么赚钱", []), ("腾讯的护城河", []),
    # 公司的名字和后面的字连起来的不是它：是小米的家电。
    ("小米家电收入", []), ("米家收入", [("小米", "米家")]),
    ("贵州茅台酒厂", []), ("茅台酒收入", [("贵州茅台", "茅台酒")]), ("安踏品牌收入", [("安踏体育", "安踏品牌")]),
])
def test_a_product_belongs_to_a_company(text, found):
    assert owners(text) == found


def test_a_name_is_known_only_as_a_whole():
    assert products.known("淘宝") and products.known("youtube") and products.known("AMAZON PRIME")
    assert not products.known("淘宝店") and not products.known("云") and not products.known("腾讯")


def test_an_outside_company_is_known_only_as_a_whole():
    assert products.outside("fedex") == ["FedEx", "联邦快递"] and products.outside("华为")
    assert not products.outside("华为手机") and not products.outside("外卖")


def test_a_product_is_looked_up_the_way_the_filing_writes_it():
    """阿里巴巴的年报不写「阿里云」，写「云智能集团」。读者写的那种叫法也留着。"""
    (_start, _end, company, forms), = products.named("通义千问的战略")
    assert company == "阿里巴巴" and {"千问", "通义千问", "Qwen"} <= set(forms)
    (_start, _end, _company, forms), = products.named("阿里云的护城河")
    assert forms[0] == "阿里云" and "云智能" in forms
