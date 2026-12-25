"""招股书、年报里问一块，从专讲它的那一节摆起。公司、数字都是编的。"""

import pytest

from researchlib.filings.chapter import ITSELF, LOOSELY, described, introducing
from researchlib.filings.topic import named

COMPANY = "小鹿"
TOLD_IN_PASSING = "我们的配送费用占收入的比例从2021年的9.1%降到2023年的6.4%，每单少花了一块多钱。"
RIDERS = "我们在86个城市自己雇配送员，从前置仓取货，一单平均走1.2公里，中午由兼职的人补上。"
BUYING = "我们直接向三百多家供应商进货，蔬菜当天从产地运到前置仓，不经过批发市场。"
TOP_FIVE = "我们的客户主要是城市里的年轻家庭。2023年，我们的前五大供应商占采购额的18%，最大的一家占6%。"


def opens(word: str, *chunks: tuple[str, str], look=introducing) -> tuple[int, str] | None:
    """从第几段的哪一句摆起。chunks 是（标题, 正文）。"""
    rows = [{"heading": heading, "body": body} for heading, body in chunks]
    told = look(rows, named([(1.0, [one]) for one in word.split()], word), COMPANY)
    assert told is None or LOOSELY <= told.score <= ITSELF
    return told and (told.at, told.near)


@pytest.mark.parametrize("heading", [
    "业务 › 配送", "业务 › 我们的配送网络", "业务 › 我们的配送模式", "业务 › 小鹿配送", "业务 › 即时配送服务",
    "业务 › 配送及仓储", "业务 › 我们领先的配送业务概览", "业务 › 小鹿核心业务—配送", "业务 › 小鹿一般性业务—配送"])
def test_the_section_about_it_comes_first(heading):
    """优势那一节顺口带到的一个数，不如专讲它的一节的头一句；讲行业的那一章不算。"""
    market = "2023年中国即时配送的订单达到400亿单，预计2028年达到900亿单，复合年增长率为18%。"
    other = ("业务 › 我们的优势", TOLD_IN_PASSING)
    assert opens("配送", ("行业概览 › 配送", market), other, (heading, RIDERS)) == (2, RIDERS)
    assert opens("配送", ("行业概览 › 配送", market), other) is None


@pytest.mark.parametrize(("word", "heading"), [
    ("客户", "业务 › 客户服务"), ("产品", "业务 › 小鹿优选服务及产品"), ("数据", "业务 › 数据中心"),
    ("关联", "业务 › 关联交易"), ("渠道", "业务 › 其他渠道"), ("品牌", "业务 › 本地生活里家喻户晓的品牌"),
    ("技术", "业务 › 技术服务"), ("支付", "业务 › 股利支付"), ("金", "业务 › 酬金"), ("创新", "业务 › 创新业务"),
    ("负债", "业务 › 27、合同负债"),
    ("用户", "业务 › 用户协议的修改"), ("短视频", "业务 › 短视频和直播的开创者和全球领导者")])
def test_a_heading_with_the_same_word_may_be_about_something_else(word, heading):
    assert opens(word, (heading, f"我们的{word}每年都在增加，2023年比前一年多了两成。")) is None


def test_the_word_the_reader_wrote_comes_before_other_names_for_it():
    """「欧洲」也是海外，可是有一节就叫「海外」。"""
    europe = ("业务 › 欧洲", "在欧洲市场，我们主要以收购来的两个海外品牌卖冰箱，2023年收入增长30%至12亿元。")
    abroad = ("业务 › 海外", "我们在海外自己建厂、自己设计，用当地人管当地的店。")
    assert opens("海外", europe, abroad) == (1, abroad[1])


def test_a_subsidiary_in_one_country_is_not_the_business_abroad():
    """照别的叫法找到的，整个标题就是它才算。"""
    said = "鹿行欧洲成立于2021年，是我们在欧洲的全资子公司，在卢森堡有牌照。"
    assert opens("海外", ("管理层讨论与分析 › 鹿行欧洲", said)) is None
    assert opens("海外", ("管理层讨论与分析 › 欧洲", said)) == (0, said)


def test_a_new_business_is_not_innovation():
    """「创新业务」库里没连着写过，切成两个词：去掉「业务」，找到的是讲研发的那一节。"""
    lab = ("业务 › 创新", "创新是我们的基因，三百个工程师在杭州做实验。")
    assert opens("创新 业务", lab) is None and opens("创新", lab) == (0, lab[1])
    assert opens("配送 业务", ("业务 › 配送", RIDERS)) == (0, RIDERS)


def test_a_kind_of_it_opens_with_the_sentence_that_says_the_word():
    brands = "我们有四个牌子，分别卖菜、卖花、卖书和卖酒。"
    buys = "我们在车站和电视上投放广告，也请名人来直播间。"
    assert opens("广告", ("业务 › 品牌广告", brands + buys)) == (0, buys)


def test_of_two_sections_the_one_that_says_more_comes_first():
    """先讲功能，后面再讲怎么收钱：两节都叫「直播」。"""
    features = ("业务 › 直播", "用户可以在直播间里聊天、送礼物，也可以和主播连麦。")
    earns = ("业务 › 直播", "直播的收入2023年增长45%至人民币32亿元，占总收入的40%，主要来自用户买的虚拟礼物。")
    assert opens("直播", features, ("业务 › 电商", "商家在这里开店。"), earns) == (2, earns[1])


def test_suppliers_are_told_by_how_the_company_buys():
    """「客户及供应商」一节照格式只说前五大占几成；怎么进货写在「采购」「供应链」里。"""
    listed = ("业务 › 客户及供应商", TOP_FIVE)
    assert opens("供应商", listed, ("业务 › 商品采购", BUYING)) == (1, BUYING)
    assert opens("供应商", listed) == (0, "2023年，我们的前五大供应商占采购额的18%，最大的一家占6%。")  # 没有别的了
    ranked = ("业务 › 供应商", "2023年，前五名供应商占采购额的18%，最大的一家占6%。")
    assert opens("供应商", ranked, ("业务 › 商品采购", BUYING)) == (1, BUYING)


def test_a_label_in_a_picture_is_not_a_section():
    """图上的「会员」当成了小标题，底下讲的是别的；真讲会员的一节叫「会员计划」。"""
    label = ("业务 › 会员", "我们请设计师来办展，也办比赛，每年签下二十来个新形象。" * 8 + "会员可以先看。")
    plan = ("业务 › 会员计划", "会员一年交98元，每单免运费，还能先买到新款。")
    assert opens("会员", label, plan) == (1, plan[1])


def test_a_section_that_never_says_the_word_is_still_about_it():
    fulfil = ("业务 › 履约", "我们自己建仓、自己送，货从入库到出门不到两个小时。")
    assert opens("履约", ("业务 › 概览", "我们是一家卖菜的公司。"), fulfil) == (1, fulfil[1])


def test_half_a_sentence_left_from_the_page_before_is_skipped():
    whole = "酒店的收入主要来自佣金：客人住下以后，我们按房价抽一成。"
    assert opens("酒店", ("业务 › 酒店", "的代金券、优惠券、订票及预订票支付的佣金。" + whole)) == (0, whole)


def test_a_title_written_at_the_start_of_a_line():
    """「‧ 小鹿搜索。顾客可以……」：美国上市的公司，小标题写在一行的开头。"""
    said = "顾客说一句话、拍一张照片就能找到想买的菜，搜索的结果按送得到的时间排。"
    tools = ("业务 › 为顾客提供的服务", f"小鹿App。顾客从这里下单。\n‧ 小鹿搜索。{said}")
    passing = ("业务 › 概览", "我们的搜索技术让每单多卖了12%的菜。")
    assert opens("搜索", passing, tools) == (1, said)
    # 有一整节讲它的，还是那一节。
    assert opens("搜索", tools, ("业务 › 搜索", "搜索是顾客进来以后用得最多的一样，七成订单从这里开始。"))[0] == 1


@pytest.mark.parametrize(("word", "heading", "said"), [
    ("配送业务", "业务 › 配送", RIDERS),
    ("新房业务", "业务 › 新房交易", "新房的房源由开发商直接给我们，成交以后按合同价的3%收佣金。")])
def test_a_business_goes_by_more_than_one_name(word, heading, said):
    """「配送业务」问的就是配送；新房的业务叫「新房交易」。"""
    assert opens(word, ("业务 › 我们的优势", f"我们的{word}2023年增长了两成。"), (heading, said)) == (1, said)


def test_a_section_that_only_uses_the_name_in_brackets():
    """小标题写「合作网络（HZN网络）」，正文里只叫 HZN网络：讲的就是它。"""
    network = ("业务 › 合作网络（HZN网络）", "HZN网络把一单买卖拆成十个角色，每个角色按规矩分佣金。")
    rules = ("业务 › 合作及运作规则", "合作的时候，先录房源的人排在前面，后来的人只分带看的那一份。")
    assert opens("合作网络", network, rules) == (0, network[1])
    # 读者只写括号里的简称，也是在问它；年报的文字版里后一半括号常印反。括号里的中文多半是附带说一句的。
    assert opens("HZN", rules, network) == (1, network[1])
    assert opens("HZN网络", rules, ("业务 › 合作网络（HZN网络(", network[1])) == (1, network[1])
    assert opens("自营", ("业务 › 配送（不含自营）", "自营的店自己送，别的店找我们送，按单付钱。")) is None


def test_only_one_thing_and_not_a_number_in_the_statements():
    section = ("业务 › 配送", RIDERS)
    assert opens("配送 门店", section, ("业务 › 门店", "我们在小区门口开店，一家店三十平方米。")) is None
    assert opens("毛利率", ("业务 › 毛利率", "毛利率2023年是21%。")) is None


@pytest.mark.parametrize(("heading", "said"), [
    ("业务 › 配送", "2025年第四季度，配送业务收入为人民币97亿元。"),
    ("业务 › 配送", "配送开支由2024年的6亿元增长20%至2025年的7.2亿元。"),
    ("董事会报告 › 客户及配送", "五大配送商占采购额的18%，最大的一家占6%。"),
    ("业务 › 配送", "配送的履约责任在送到时完成，款项按月结算。"),
    ("业务 › 配送", "配送的牌照，详见「法规」一节。"),
    ("业务 › 配送", "主要配送商情况"),
    ("业务 › 配送", "配送：2025年 97；2024年 81"),
    ("业务 › 配送", "联席首席执行官 联席首席执行官\n杭州，2026年3月25日")])
def test_a_section_that_only_gives_numbers_does_not_describe_it(heading, said):
    """年报先摆公司讲这门生意的话：报数的、记账的、一行表、一个落款，不算讲了。"""
    assert opens("配送", (heading, said), look=described) is None


@pytest.mark.parametrize("heading", [
    "财务报表附注 › 配送", "与雇员、客户及供货商的关系 › 配送", "现有产能 › 配送",
    "主要销售客户及主要供应商情况 › 配送"])
def test_notes_and_tables_are_passed_over(heading):
    """附注、照格式写的几节不看；后面真讲它的照样找得到，是第几段也对。"""
    network = ("业务 › 我们的配送网络", RIDERS)
    assert opens("配送", (heading, BUYING), look=described) is None
    assert opens("配送", (heading, BUYING), ("业务 › 概览", BUYING), network, look=described) == (2, RIDERS)


@pytest.mark.parametrize("said", [
    "我们自己的配送员占八成，一单平均走1.2公里，一小时能送六单。",
    "Our own riders carry eight orders in ten, and each trip is about 1.2 kilometers."])
def test_a_number_that_shows_how_the_business_works_is_welcome(said):
    assert opens("配送", ("业务 › 配送", said), look=described) == (0, said)
