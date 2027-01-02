"""有歧义的别名：水果、地名、计量单位、「中美的」这类不能算成公司。"""

import pytest

from researchlib.companies import validate_rules
from researchlib.company_seed import ALIAS_RULES, SEEDS
from researchlib.mentions import (
    DEPTH_PASSING,
    DEPTH_TITLE,
    CompanyMatcher,
    companies_fingerprint,
    mentions_for_document,
)


def ruled():
    companies = []
    names = {}
    for index, seed in enumerate(SEEDS, start=1):
        companies.append(
            {
                "id": index,
                "ticker": seed.ticker,
                "name_zh": seed.name_zh,
                "name_en": seed.name_en,
                "aliases": seed.aliases,
                "alias_rules": ALIAS_RULES.get(seed.name_zh, {}),
            }
        )
        names[seed.name_zh] = index
    return CompanyMatcher(companies), names, companies


def depths(found, title, body):
    return {company_id: depth for company_id, depth, _hits in mentions_for_document(found, title, body)}


def test_rules_are_valid():
    validate_rules()


def test_fruit_apples_are_not_apple():
    found, names, _ = ruled()
    apple = names["苹果"]
    pdd = depths(
        found,
        "拼多多的农产品上行：从烟台苹果说起",
        "多多买菜把烟台苹果、阿克苏苹果卖到县城。\n\n拼多多的农产品心智来自这里。\n\n果农的苹果收购价在涨。",
    )
    assert apple not in pdd and names["拼多多"] in pdd
    nongfu = depths(
        found, "农夫山泉的17.5°苹果和橙子", "农夫山泉做 17.5°苹果，靠的是产区和分选。\n\n这门水果生意和饮料不同。"
    )
    assert apple not in nongfu and names["农夫山泉"] in nongfu


def test_apple_counts_when_the_article_is_about_the_company():
    found, names, _ = ruled()
    apple = names["苹果"]
    assert apple in depths(found, "手机笔记", "苹果在高端手机上的定价权很强，涨价也不掉量。")
    assert apple in depths(found, "苹果链的冷暖", "立讯精密给苹果链供货。苹果的订单在变。")
    rows = depths(found, "苹果收购", "苹果收购了一家做芯片的公司。库克说这是长期投入。苹果核心业务没变。")
    assert rows[apple] != DEPTH_PASSING
    # 讲 iPhone 的文章里顺带写到「烟台苹果」，那一处不算。
    doc = found.document("百亿补贴", "拼多多补贴 iPhone。烟台苹果也在卖。")
    hits = [doc_span for doc_span in doc.spans("拼多多补贴 iPhone。烟台苹果也在卖。") if doc_span[2] == apple]
    assert len(hits) == 1


def test_short_apple_posts_without_fruit_words_still_count():
    found, names, _ = ruled()
    apple = names["苹果"]
    # 没有佐证词，但也没有水果、农产品的字眼：照常算苹果公司。
    assert apple in depths(found, "短帖", "苹果的定价权很强，涨价也不掉量。苹果的回购还在继续。")
    # 讲水果的文章里出现了泛泛的「苹果」，没有佐证就不算。
    assert apple not in depths(found, "水果生意", "今年苹果的价格涨了。\n\n水果的损耗率很高。\n\n苹果卖得不错。")


def test_question_matching_has_no_needs_but_keeps_excludes():
    found, names, _ = ruled()
    apple = names["苹果"]
    # 问题里的「苹果」就是公司，不需要佐证。
    assert found.count("苹果的定价权") == {apple: 1}
    assert apple not in found.count("烟台苹果的价格")


def test_town_and_industry_phrases():
    found, names, _ = ruled()
    town = "国台、习酒都在茅台镇周边。\n\n茅台镇的产能扩张很快。\n\n茅台镇酱酒的渠道库存在涨。"
    assert names["贵州茅台"] not in depths(found, "酱酒复盘", town)
    assert found.count("贵州茅台在茅台镇") == {names["贵州茅台"]: 1}
    assert found.count("中国银行业的不良率") == {}
    assert found.count("中国银行的净息差") == {names["中国银行"]: 1}
    assert found.count("中国石油化工的炼化") == {names["中国石化"]: 1}
    assert found.count("中国移动互联网的红利") == {}
    assert found.count("中国移动的5G用户") == {names["中国移动"]: 1}
    assert found.count("伊利亚·苏茨克维离开了") == {}
    assert found.count("上海光大银行") == {}
    assert found.count("亚马逊雨林") == {}


def test_midea_bytedance_xiaomi_need_context():
    found, names, _ = ruled()
    midea = names["美的集团"]
    assert midea not in depths(found, "中美关系", "中美的关系在变。\n\n欧美的消费者更谨慎。\n\n完美的方案不存在。")
    rows = depths(found, "空调", "美的的空调份额在涨。美的和格力在价格上交手。美的的海外收入在涨。")
    assert midea in rows
    byte = names["字节跳动"]
    assert byte not in depths(found, "存储", "一个汉字占 3 字节。\n\n字节码要先编译。")
    assert byte in depths(found, "组织", "很多字节跳动的员工去了别处。字节的抖音还在涨。")
    xiaomi = names["小米"]
    assert xiaomi not in depths(found, "早餐", "小米粥和小米辣。\n\n小米是一种粮食。")
    assert xiaomi in depths(found, "汽车", "小米的 SU7 交付了。雷军说小米要做十年。")


def test_rules_change_the_fingerprint():
    _found, _names, companies = ruled()
    bare = [{**row, "alias_rules": {}} for row in companies]
    assert companies_fingerprint(companies) != companies_fingerprint(bare)


def test_short_chinese_names_inside_other_words_are_not_companies():
    """审核 V7：用真实种子跑出来的误伤。每条都配一条照算的正例。"""
    found, names, _ = ruled()

    def hits(text):
        counts = found.count(text)
        return {name for name, company_id in names.items() if counts.get(company_id)}

    not_companies = {
        "美联储担心高通胀，高通量测序，提高通过率，步步高通过直采": "高通",
        "化工行业、军工行业、轻工行业的员工行为": "工商银行",
        "其中芯片占一半，集中芯片采购": "中芯国际",
        "南京东路和北京东五环": "京东",
        "北京东方雨虹的防水材料": "京东方",
        "一个完美团队": "美团",
        "青海光伏和南海光缆": "海光信息",
        "其中免费的部分": "中国中免",
        "每年用几百度电": "百度",
        "中国石油需求还在涨": "中国石油",
        "中国银行体系的坏账": "中国银行",
        "细分众多的赛道": "分众传媒",
        "要招行业人才": "招商银行",
        "完成了精神华丽转身": "中国神华",
        "Nikola Tesla 的线圈": "特斯拉",
        "JD Vance 的演讲": "京东",
        "the intel says amazon rainforest and the alphabet": "英特尔",
        # 12-25 在全库里数出来的。
        "产品力和价格力，今年的价格力战略": "格力电器",
        "作家的人格力量，扎克伯格力主收购": "格力电器",
        "晶圆代工行业，零工行业的雇主，修理工行为": "工商银行",
        "北美团队发来的软件": "美团",
        "破坏红海光缆，跨海光缆，创始人王海光": "海光信息",
        "5 倍市盈率买中国银行股": "中国银行",
        "法国兴业银行将推出稳定币": "兴业银行",
        "华泰紫金的投资": "紫金矿业",
        "苏宁曾是国美的对手，全美的便利店，房利美的问题，沙特阿美的分红": "美的集团",
        "埃隆基本上同意，梅隆基金会": "隆基绿能",
        "主播王小米的直播间": "小米",
        "很快手机就没电了": "快手",
        "北京东南五环外，北京东单，北京东四": "京东",
        "高级副总裁李宁说": "李宁",
    }
    for text, company in not_companies.items():
        assert company not in hits(text), (text, company)
    assert not hits("the intel says amazon rainforest and the alphabet") & {"英特尔", "亚马逊", "谷歌"}
    companies = {
        "高通的骁龙芯片，下调高通评级": "高通",
        "工行业绩好于预期，工商银行分红": "工商银行",
        "其中芯国际的产能": "中芯国际",
        "京东的物流，北京京东总部": "京东",
        "北京京东方的面板": "京东方",
        "美团外卖": "美团",
        "海光信息的服务器芯片": "海光信息",
        "中免的免税店": "中国中免",
        "上百度搜一下，百度的广告": "百度",
        "中国石油的分红": "中国石油",
        "中国银行的存款": "中国银行",
        "分众的电梯广告": "分众传媒",
        "招行业绩和招行业务": "招商银行",
        "神华的煤炭": "中国神华",
        "Tesla 的销量": "特斯拉",
        "Intel 的制程": "英特尔",
        "格力的空调，价格格力说了算": "格力电器",
        "工行业务和工行的分红": "工商银行",
        "对标海光，中科海光的服务器": "海光信息",
        "中国银行股份有限公司，中国银行股价": "中国银行",
        "紫金的铜矿": "紫金矿业",
        "中国美的集团的空调": "美的集团",
        "隆基的硅片": "隆基绿能",
        "很快快手上的机器": "快手",
        "一张小米门店的照片，上周小米发布会": "小米",
        "希望京东直接竞争，华北京东四季度": "京东",
        "国产李宁不便宜，创始人李宁": "李宁",
        "福建的兴业银行": "兴业银行",
        "其中美团优选亏得最多": "美团",
    }
    for text, company in companies.items():
        assert company in hits(text), (text, company)


@pytest.mark.parametrize(("company", "title"), [
    ("华为", "华为靠什么卖车"), ("三星电子", "三星的存储周期"), ("荣耀", "荣耀手机的渠道"),
    ("荣耀", "荣耀前 CEO 赵明谈手机"),
    ("蚂蚁集团", "蚂蚁集团的医疗生意"), ("地平线", "地平线机器人上市"),
    ("地平线", "地平线现金流量表（2025年）"), ("Arm", "Arm Launches Its Own CPU"),
    ("Stripe", "An Interview with Stripe"), ("SHEIN", "希音的小单快返"),
    ("微博", "微博的广告收入"), ("美光科技", "美光的周期"),
    ("吉利汽车", "吉利的多品牌"), ("蜜雪冰城", "蜜雪的供应链"),
    ("Anthropic", "Claude 为什么涨价"), ("vivo", "vivo 的渠道"),
    ("广汽集团", "一汽和广汽的股权交易"), ("大众汽车", "上汽大众的转型"), ("万科", "万科的负债"),
])
def test_companies_added_in_2027_are_recognized(company, title):
    found, names, _ = ruled()
    assert depths(found, title, "今天没有别的要说。").get(names[company]) == DEPTH_TITLE


@pytest.mark.parametrize(("company", "title"), [
    ("华为", "提升华为期不远"), ("三星电子", "三星堆的青铜"), ("三星电子", "三星级酒店怎么选"),
    ("荣耀", "王者荣耀的流水"),
    ("荣耀", "这是我的荣耀"), ("蚂蚁集团", "蚂蚁搬家"), ("地平线", "太阳从地平线上升起"),
    ("Arm", "long arm of the law"),
    ("Stripe", "a stripe on the flag"), ("甲骨文", "甲骨文字的演变"), ("甲骨文", "The Oracle of Omaha"),
    ("微博", "他在微博上发了一句"), ("美光科技", "完美光滑的表面"), ("吉利汽车", "讨个吉利的数字"),
    ("有赞", "值得夸的还有赞助商"),
    ("喜茶", "惊喜茶会"), ("海底捞", "海底捞针"), ("vivo", "in vivo gene editing"), ("上汽集团", "路上汽车太多"),
    ("广汽集团", "推广汽车金融"), ("百胜中国", "百战百胜"),
    ("MiniMax", "the minimax algorithm"), ("大众汽车", "大众消费降级"),
    ("唯品会", "VIPs only"), ("Shopify", "a coffee shop"),
    ("Spotify", "a blind spot"), ("法拉利", "the race to the bottom"),
    ("Anthropic", "Claude Shannon and information"), ("恒大", "永恒大道"), ("滴滴", "一点滴滴都要省"),
])
def test_the_same_letters_in_other_words_are_not_the_companies_added_in_2027(company, title):
    found, names, _ = ruled()
    assert names[company] not in depths(found, title, "今天没有别的要说。")
