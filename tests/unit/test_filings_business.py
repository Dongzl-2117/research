"""从财报里挑公司自己讲生意的那几句。样本里的公司、数字都是编的。"""

import pytest

from researchlib.filings import business
from researchlib.filings.subjects import EARNING, RISKS, RIVALS, STRATEGY, STRENGTHS

DISCUSSION = "第三节 管理层讨论与分析"
AHEAD = f"{DISCUSSION} › 六、公司关于公司未来发展的讨论与分析"


def part(heading: str, *lines: str) -> dict:
    return {"heading": heading, "body": "\n".join(lines)}


def shown(chunks: list[dict], subject, *names: str, about=()) -> list[str]:
    """先摆的那几句，一句一行；正文里的小标题也是一行。"""
    said = business.told(chunks, subject, names, about)
    return [] if said is None else list(said.lines)


@pytest.mark.parametrize(("question", "names"), [
    ("怎么赚钱", ["生意"]), ("靠什么赚钱", ["生意"]), ("赚的是谁的钱", ["生意"]), ("是做什么的", ["生意"]),
    ("商业模式", ["生意"]), ("主要业务有哪些", ["生意"]), ("how does it make money", ["生意"]),
    ("竞争对手是谁", ["对手"]), ("行业地位", ["对手"]), ("竞争激烈吗", ["对手"]), ("和同行比", ["对手"]),
    ("护城河", ["长处"]), ("核心竞争力", ["长处"]), ("竞争优势", ["长处"]), ("凭什么领先", ["长处"]),
    ("为什么能成功", ["长处"]), ("为什么这么火", ["长处"]), ("为什么不怕竞争", ["长处"]),
    ("为什么没人追得上", ["长处"]), ("为什么难以替代", ["长处"]), ("为什么很难被换掉", ["长处"]),
    ("为什么能一直赚钱", ["长处"]), ("为什么这么赚钱", ["生意", "长处"]), ("为什么不赚钱", []),
    ("为什么赚钱这么难", ["生意"]),
    ("为什么火箭发射推迟了", []), ("为什么竞争这么激烈", ["对手"]),
    ("怎么收费", ["生意"]), ("靠什么抽成", ["生意"]), ("收费的会员有哪些", []),
    ("发展战略", ["战略"]), ("下一步怎么走", ["战略"]), ("明年的计划", ["战略"]),
    ("有什么风险", ["风险"]), ("最怕什么", ["风险"]), ("risk factors", ["风险"]),
    ("护城河 竞争对手", ["长处", "对手"]), ("有什么风险 怎么赚钱", ["风险", "生意"]),
    # 沾着这几个词，问的是一个数、一个科目。
    ("赚了多少钱", []), ("主营业务收入", []), ("一般风险准备", []), ("信用风险敞口", []), ("战略投资", []),
    ("毛利率", []),
])
def test_which_subjects_a_question_asks(question, names):
    assert [subject.name for subject in business.asked(question)] == names


@pytest.mark.parametrize(("text", "general"), [
    # 公司名、产品名已经换成空格。
    ("    ", True), ("  和   有什么区别", True), ("  跟  比哪个好", True), ("  和  差在哪里", True), ("   vs   ", True),
    ("介绍一下    ", True), ("   到底是一家什么样的公司", True), ("   怎么样？", True), ("  与  的不同之处", False),
    ("  和   的护城河", False), ("   股价怎么样", False), ("   差异化", False), ("   的会员", False),
    ("   最近怎么样", False), ("  收购   ", False), ("   好在哪", False), ("   值得买吗", False),
])
def test_naming_a_company_asks_nothing_in_particular(text, general):
    assert business.in_general(text) is general


def test_becoming_a_growth_engine_is_not_asking_where_the_company_goes():
    assert business.asked("视频号能不能成为  的新增长点") == ()
    assert business.asked("  的新增长点在哪") == (STRATEGY,)


@pytest.mark.parametrize(("said", "things", "text", "answered"), [
    # 照产品名找来的，只说了它是什么：问对手、问怎么赚钱、问赚不赚钱的，答不上。
    ("星星人的竞争对手", "星星人", "星星人由签约的艺术家设计。", False),
    ("星星人的竞争对手", "星星人", "星星人的对手是游乐园。", True),
    ("星星人怎么赚钱", "星星人", "星星人由签约的艺术家设计。", False),
    ("星星人怎么赚钱", "星星人", "星星人的授权商按销售额向我们支付使用费。", True),
    ("星星人能不能赚到钱", "星星人", "星星人由签约的艺术家设计。", False),
    ("星星人能不能赚到钱", "星星人", "星星人全年收入 8 亿元。", True),
    ("星星人怎么赚钱", "星星人", "星星人全年收入 8 亿元，同比增长两倍。", False),
    # 问的那一样写在关键词里的，挑的时候已经照它挑过。
    ("星星人的竞争对手", "星星人 竞争对手", "隔壁的店也在卖。", True),
    ("为什么要做星星人", "星星人", "星星人由签约的艺术家设计。", True),
    ("星星人为什么毛利高", "星星人", "星星人由签约的艺术家设计。", True),
    ("星星人的毛利率", "星星人", "星星人由签约的艺术家设计。", False),
    # 问价格的，照产品名找来的要写到价钱；「品牌价值」不是价钱，「定价权」问的正是它值多少。
    ("星星人为什么这么贵", "星星人", "星星人由签约的艺术家设计。", False),
    ("星星人为什么这么贵", "星星人", "星星人的限量款定价 999 元。", True),
    ("星星人为什么能涨价", "星星人", "星星人承担着品牌价值锚定的职责。", False),
    ("星星人为什么有定价权", "星星人", "客户认可星星人的媒体价值。", True),
    ("星星人为什么涨价", "星星人", "星星人的会员每年交年费。", True),
    # 照价格、照护城河找来的，说的就是它。「凭什么比别人便宜」照「便宜」找来的，答的就是凭什么。
    ("星星人为什么这么贵", "涨价", "工厂的人工一年比一年高。", True),
    ("星星人为什么这么贵", "护城河", "星星人由签约的艺术家设计。", True),
    ("凭什么比别人便宜", "便宜", "一次只卖四千样东西。", True),
    # 问买下、入股的，要写明买下、持有；问为什么买的，说它是做什么的也算。
    ("持有多少星星人", "星星人", "星星人是我们最大的客户。", False),
    ("  持股 星星人", "星星人", "我们持有星星人两成的股份。", True),
    ("收购星星人", "星星人", "公司旗下的星星人专做挂件。", True),
    ("收购星星人", "星星人", "星星人的股东撤回了和公司签的合并协议，付了一笔终止费。", True),
    ("为什么收购星星人", "星星人", "星星人专做挂件。", True),
])
def test_what_was_found_has_to_speak_to_the_question(said, things, text, answered):
    assert business.answers(said, things, text) is answered


def test_what_else_is_asked_keeps_its_place():
    said = "  2025年年报 直销 战略"
    left = business.besides(said, business.asked(said))
    assert left.split() == ["2025年年报", "直销"] and len(left) == len(said)


def test_how_it_makes_money_is_what_it_does_and_how_it_charges():
    """「采购模式」讲的是怎么进货；没有变化的那句、表格、附注，都不是在讲生意。"""
    chunks = [
        part(f"{DISCUSSION} › 一、经营情况讨论与分析", "报告期内，公司实现营业收入 31.2 亿元，同比增长 8%。"),
        part(f"{DISCUSSION} › 二、报告期内公司从事的业务情况",
             "（一）主要业务",
             "公司主要从事咖啡豆烘焙和连锁咖啡馆的经营，在 40 个城市有门店。",
             "门店：直营 1,204 家；加盟 3,310 家", "报告期内主要业务未发生重大变化。",
             "（二）经营模式",
             "1、采购模式",
             "公司主要从事生豆的集中采购，每年和产地签一次长约。",
             "2、盈利模式",
             "公司的收入主要来自门店卖出的咖啡，另外向加盟店收取原料款和每月的服务费。"),
        part("第十节 财务报告 › 附注", "营业收入：本期 3,120；上期 2,889"),
    ]
    assert shown(chunks, EARNING) == [
        "（一）主要业务", "公司主要从事咖啡豆烘焙和连锁咖啡馆的经营，在 40 个城市有门店。",
        "2、盈利模式", "公司的收入主要来自门店卖出的咖啡，另外向加盟店收取原料款和每月的服务费。",
    ]


STRONG = part(
    f"{DISCUSSION} › 三、报告期内核心竞争力分析",
    "1、品牌优势", "公司的品牌在咖啡馆里认知度最高，难以复制。公司连续三年荣获最受欢迎品牌称号。",
    "2、选址优势", "公司的门店多数开在地铁口，竞争对手很难拿到同样的位置。",
    "3、人才优势", "公司重视人才培养，形成了独特的人才优势。",
    "4、成本优势", "公司自建烘焙厂，单杯成本比同行低两成，形成了显著的成本优势。",
)


def test_strengths_are_the_items_the_company_lists():
    """一条摆一句，连着它的小标题。得了什么奖，说的不是凭什么赢。"""
    lines = shown([STRONG], STRENGTHS)
    assert lines[:2] == ["1、品牌优势", "公司的品牌在咖啡馆里认知度最高，难以复制。"]
    assert "公司自建烘焙厂，单杯成本比同行低两成，形成了显著的成本优势。" in lines
    assert len([line for line in lines if line.endswith("优势")]) == business.SHOWS
    assert not any("荣获" in line for line in lines)


def test_a_list_of_labels_gives_way_to_what_is_told_elsewhere():
    """茅台：专门的一节只列了几个名目，讲道理的几条写在行业格局底下，那个小标题还打着句号。"""
    labels = part(STRONG["heading"], "公司坚持待客如家的价值观，拥有“品质、品牌、选址”组成的“三大核心竞争力”。")
    told = part(f"{AHEAD} › （一）行业格局和趋势",
                "1.行业格局与趋势。", "咖啡馆越开越多，生意往几家大的手里集中。",
                "2.公司竞争优势。", "一是选址。公司和地铁公司签了二十年的独家约，这是别家难以复制的优势。",
                "二是烘焙。公司自己的烘焙厂离门店不到半天车程，新鲜是公司最大的优势。")
    assert business.told([labels], STRENGTHS) is None
    assert shown([labels, told], STRENGTHS) == [
        "2.公司竞争优势。", "公司和地铁公司签了二十年的独家约，这是别家难以复制的优势。",
        "公司自己的烘焙厂离门店不到半天车程，新鲜是公司最大的优势。"]


def test_nothing_changed_says_nothing():
    """半年报常常只有一句。挑讲得全的那一份，差不多全的挑新的。"""
    half = [part(STRONG["heading"], "报告期内，公司核心竞争力未发生重大变化。具体可参见 2025 年年度报告。")]
    assert business.told(half, STRENGTHS) is None
    full = business.told([STRONG], STRENGTHS)
    brief = business.told([part(STRONG["heading"], "公司的品牌优势依然明显，难以复制。")], STRENGTHS)
    assert business.fullest([None, full]) == 1 and business.fullest([brief, full]) == 1
    assert business.fullest([full, full]) == 0 and business.fullest([None, None]) is None


OUTLOOK = [
    part(f"{AHEAD} › （一）行业格局和趋势",
         "随着消费习惯改变，咖啡馆越来越多。", "行业竞争加剧，前三家合计的市场份额接近六成，公司排名第二。"),
    part(f"{AHEAD} › （二）公司发展战略",
         "公司将坚持只做咖啡，把门店开到县城，五年内让八成门店有盈利。", "公司计划回购股份并提高分红。"),
    part(f"{AHEAD} › （四）可能面对的风险",
         "1、宏观经济波动风险", "如果宏观经济下行，消费者可能减少外出，影响公司的收入。",
         "2、生豆价格上涨风险", "生豆占成本的四成，价格上涨可能导致毛利率下降。公司将通过签长约降低采购风险。",
         "3、加盟店流失风险", "如果加盟店赚不到钱，可能转投别的品牌，影响公司的原料销售。"),
]


def test_each_section_answers_its_own_question():
    """行业格局、战略、风险都在「未来发展」这一个大标题底下。"""
    assert shown(OUTLOOK, RIVALS) == ["行业竞争加剧，前三家合计的市场份额接近六成，公司排名第二。"]
    assert shown(OUTLOOK, STRATEGY) == ["公司将坚持只做咖啡，把门店开到县城，五年内让八成门店有盈利。"]


def test_risks_are_the_ones_only_this_company_has():
    """宏观经济哪一家都写；怎么应对，说的不是怕什么。只有哪一家都写的，也照摆。"""
    assert shown(OUTLOOK, RISKS) == [
        "2、生豆价格上涨风险", "生豆占成本的四成，价格上涨可能导致毛利率下降。",
        "3、加盟店流失风险", "如果加盟店赚不到钱，可能转投别的品牌，影响公司的原料销售。",
    ]
    heading, lines = OUTLOOK[2]["heading"], OUTLOOK[2]["body"].split("\n")
    macro = business.told([part(heading, *lines[:2])], RISKS)
    assert list(macro.lines) == lines[:2] and not macro.answers
    assert business.told(OUTLOOK, RISKS).answers


def test_only_what_mentions_the_other_thing_asked():
    """「青石咖啡 加盟 风险」：只要写到加盟的。"""
    assert shown(OUTLOOK, RISKS, about=[("加盟",)])[0] == "3、加盟店流失风险"
    assert shown(OUTLOOK, RISKS, about=[("外卖", "配送")]) == []


def test_an_annual_report_in_english():
    """公司自己的名字当「公司」认；底下一家子公司的不算。只说「竞争很激烈」的那句说不出什么。"""
    overview = part(
        "业务介绍 › Overview",
        "Bluestone Coffee, Inc. operates coffee shops and sells roasted beans in 40 cities.",
        "Bluestone Roasters LLC was incorporated in Delaware in 2015.",
        "We generate most of our revenue from coffee sold in our shops, and the rest from fees paid by franchisees.")
    rivals = part(
        "业务介绍 › Competition",
        "Our industry is highly competitive. Smaller chains may be better able to compete with us on price.",
        "We compete primarily with other coffee chains, including Greenleaf Coffee, Harbor Roasters and Sunny Cup.",
        "The principal competitive factors in our market are price, location and speed of service.")
    names = ("Bluestone Coffee", "Bluestone")
    assert shown([overview, rivals], EARNING, *names) == [
        "Bluestone Coffee, Inc. operates coffee shops and sells roasted beans in 40 cities.",
        "We generate most of our revenue from coffee sold in our shops, and the rest from fees paid by franchisees."]
    assert shown([overview, rivals], RIVALS, *names) == [
        "We compete primarily with other coffee chains, including Greenleaf Coffee, Harbor Roasters and Sunny Cup.",
        "The principal competitive factors in our market are price, location and speed of service."]


def test_rivals_listed_by_name_come_before_what_is_said_of_them():
    """「Our current competitors include:」下面一条条点了名的，比「竞争来自做 GPU 的公司」说得明白。"""
    assert shown([part(
        "业务介绍 › Competition",
        "A significant source of competition comes from companies that sell beans, syrups, Machines, and Cups.",
        "Our current competitors include:", "• coffee chains, such as Greenleaf Coffee and Harbor Roasters;",
        "• tea shops, such as Sunny Cup.")], RIVALS) == [
            "Our current competitors include:", "• coffee chains, such as Greenleaf Coffee and Harbor Roasters;",
            "• tea shops, such as Sunny Cup."]


def test_the_main_rival_comes_along_with_the_others():
    """「Other significant competitors include…」：头号对手写在它前面那一句（可口可乐的百事）。"""
    said = ("In many of the cities where we do business, Greenleaf Coffee is a primary competitor.",
            "Other significant competitors include Harbor Roasters, Sunny Cup and Morning Bean.")
    assert shown([part("业务介绍 › Competition", " ".join(said))], RIVALS) == list(said)


def test_the_company_under_its_full_legal_name():
    """「Bluestone Holdings Group Inc. (the “Company”) is…」介绍的是它自己，也当「公司」认。"""
    said = part("业务介绍", "Bluestone Coffee & Tea Holdings Inc. (“Bluestone,” “Company” or “Registrant”) is a "
                "holding company owning subsidiaries engaged in roasting beans and running coffee shops.")
    assert shown([said], EARNING, "Bluestone") == [said["body"]]
    other = part("业务介绍", "Bluestone Coffee & Tea Holdings Inc. is a holding company that was sold to a rival.")
    assert shown([other], EARNING, "Bluestone") == []


# 港股年报的写法：整章「业务介绍」，底下没有「经营模式」「竞争对手」这样的小节。
HONG_KONG = part(
    "业务介绍",
    "青石咖啡为投资控股公司。有关本集团业务的讨论载于本年报「管理层讨论及分析」一节。",
    "我们是中国领先的连锁咖啡品牌，在四十个城市开着门店，也把烘好的豆卖给其他咖啡馆。",
    "我们的收入模式主要包括以下元素：",
    "我们的收入绝大部分来自门店卖出的咖啡，其余来自向加盟店收取的服务费。",
    "青石咖啡物流是一家中国领先的冷链配送公司，由我们在二零一九年分拆上市。")


def test_a_hong_kong_annual_report_says_we():
    """「我们是中国领先的……」也算在讲做什么。投资控股、请看别处、没有下文的引子、底下另一家公司的，都不摆。"""
    _, does, _, earns, _ = HONG_KONG["body"].split("\n")
    assert shown([HONG_KONG], EARNING, "青石咖啡") == [does, earns]
    # 招股书里那一章就叫「业务」。
    assert shown([{**HONG_KONG, "heading": "业务 › 概览"}], EARNING, "青石咖啡") == [does, earns]


def test_a_line_that_leads_to_a_list_needs_the_list():
    lines = ("我们的收入主要来自以下三项：", "• 门店卖出的咖啡", "• 卖给其他咖啡馆的豆", "• 加盟店的服务费")
    assert shown([part("业务介绍", *lines)], EARNING) == [*lines]
    assert shown([part("业务介绍", lines[0], "我们于二零一二年开出第一家门店。")], EARNING) == []


@pytest.mark.parametrize("said", [
    "我们与绿叶咖啡、港湾咖啡及晨豆就门店位置和咖啡师展开竞争。",
    "本集团目前与其他连锁咖啡品牌（包括绿叶咖啡和港湾咖啡）以及便利店竞争。",
    "我们的竞争对手为全国的连锁咖啡品牌，例如绿叶咖啡、港湾咖啡及晨豆。",
    "卖现磨咖啡的不止咖啡馆，还有不少零售商（例如便利店、面包房及加油站）。",
])
def test_rivals_named_the_way_hong_kong_reports_do(said):
    assert shown([part("业务介绍", "我们在四十个城市开着门店。", said)], RIVALS) == [said]


@pytest.mark.parametrize("said", [
    "我们与该等竞争对手的竞争可能令咖啡的售价下跌。",
    "我们与规模更大的对手比较，门店的位置更好，竞争压力较小。",
    "我们与供应商一同提升产品的竞争力，务求每一杯都一样好喝。",
])
def test_nobody_is_named_as_a_rival(said):
    """说到竞争，没说和谁争。"""
    assert not RIVALS.says[0].plainly.search(said)


def test_a_section_of_its_own_beats_scattered_mentions():
    """年报的业务介绍里零散提到几处战略，业绩公告有一节「业务展望」专门讲：挑专门讲的。"""
    lines = [f"我们的战略是把第{one}条街上的门店做到最好，再去开下一条街。" for one in "一二三四五六"]
    scattered = business.told([part("业务介绍", *lines)], STRATEGY)
    outlook = business.told([part("业务展望", "我们的战略是只做咖啡，五年内把门店开到县城。")], STRATEGY)
    assert outlook.apart and not scattered.apart and scattered.amount > outlook.amount
    assert business.fullest([scattered, outlook]) == 1 and business.fullest([outlook, scattered]) == 0


def test_a_risk_the_company_calls_small_is_not_one():
    fear = "倘两家烘焙厂同时停产，可能会影响我们一半的门店，当天就没有豆可用。"
    assert shown([part("主要风险", "我们的客户都以现金付款，坏账的风险甚低。", fear)], RISKS) == [fear]


RISK_CHAPTER = part(
    "风险因素 › RISKS RELATED TO OUR OPERATIONS",
    "Unfavorable macroeconomic conditions could reduce what our customers spend and harm our results.",
    "We buy most of our beans from two growers. If either stopped selling to us, our shops could run out of coffee.",
    "Our strategy of opening shops in small towns may not succeed, and competition from chains there may be intense.",
    "Failure to comply with laws and regulations could lead to fines and harm our reputation.",
    "Our franchisees may switch to other brands if they cannot earn enough from their shops.",
    "A breach of our information technology systems could expose the data of our members.")


def test_every_line_of_the_risk_chapter_is_a_risk_of_its_own():
    """美股年报的风险因素，转换时一条只留了一行：一行摆一条，不拆成句子。哪家都写的（法规、信息系统、大环境）先不摆。"""
    _, growers, towns, _, franchisees, _ = RISK_CHAPTER["body"].split("\n")
    assert shown([RISK_CHAPTER], RISKS) == [growers, towns, franchisees]


@pytest.mark.parametrize("subject", [EARNING, RIVALS, STRENGTHS, STRATEGY])
def test_the_risk_chapter_answers_no_other_question(subject):
    """里面也写着战略、竞争，说的是怕什么。"""
    assert shown([RISK_CHAPTER], subject) == []


def test_a_list_goes_with_the_line_above_it():
    """「主要竞争对手包括：」下面一条条列着的，跟着它一起摆。"""
    lines = ("公司的主要竞争对手包括：", "• 绿叶咖啡，门店 5,000 家", "• 港湾咖啡，门店 3,000 家")
    assert shown([part(f"{DISCUSSION} › 行业竞争格局", *lines)], RIVALS) == [*lines]


def test_the_passages_a_reader_needs_come_with_the_sentences():
    """section：讲它的几段，最像在讲它的在前，问库照这个读。at：先摆的几句各在第几段。"""
    said = business.told([part("封面", "青石咖啡 2025 年年度报告"), STRONG], STRENGTHS)
    assert said.section == (1,) and set(said.at) == {1} and len(said.at) == len(said.lines)
    assert said.kinds == 1 and said.amount > 0


@pytest.mark.parametrize("question", [
    "主要竞争对手有哪些", "最大的风险", "目前的发展战略", "真正的护城河", "未来的战略是什么", "最核心的竞争优势"])
def test_the_biggest_the_main_and_the_present_ask_nothing_more(question):
    """「最大的风险」还问着风险，没有另外问「最大」。"""
    assert not business.besides(question, business.asked(question)).replace("是什么", "").replace("有哪些", "").strip()


@pytest.mark.parametrize("question", [
    "护城河有多深", "护城河稳固吗", "护城河更深", "护城河变浅了", "战略清晰吗", "战略有什么区别", "护城河 对比",
    "风险可控吗", "风险有多大", "面临哪些风险", "存在什么风险", "讲讲护城河", "护城河排个序"])
def test_judging_comparing_and_telling_ask_nothing_more(question):
    """「护城河有多深」问的就是护城河，没有另外问「多深」。"""
    left = business.besides(question, business.asked(question))
    assert len(left) == len(question) and not left.replace("有什么", "").replace("哪些", "").replace("什么", "").strip()


@pytest.mark.parametrize(("question", "left"), [
    ("护城河是物流吗", ["是物流吗"]), ("更大的市场 战略", ["更大的市场"]), ("护城河 会员", ["会员"]),
    ("有多深", ["有多深"]),  # 五样一样也没问，这句话在问什么不归它管
])
def test_a_thing_asked_with_a_judgement_stays(question, left):
    assert business.besides(question, business.asked(question)).split() == left


def test_words_of_the_thing_itself_stay():
    left = business.besides("海外 最大的风险", business.asked("海外 最大的风险"))
    assert left.split() == ["海外"]
    customer = "最大的客户 流失 风险"
    assert business.besides(customer, business.asked(customer)).split() == ["最大的客户", "流失"]


@pytest.mark.parametrize(("line", "answers"), [
    ("公司主要从事咖啡豆烘焙和连锁咖啡馆的经营，在 40 个城市有门店。", False),
    ("公司的收入主要来自门店卖出的咖啡，另外向加盟店收取原料款。", True),
    ("公司的收入主要源自香港及英国进行的业务。", False),  # 说的是在哪里
])
def test_what_it_does_is_not_how_it_earns(line, answers):
    said = business.told([part("业务介绍", line)], EARNING)
    assert said is None and not answers or said.answers is answers


def test_a_mention_outside_the_section_answers_only_when_it_says_it_all():
    """顺口带到一句的不算答上；「我们的竞争优势在于……」在哪里说都算。"""
    passing = "公司在县城的门店有价格优势，难以复制。"
    outright = "公司的竞争优势在于自建烘焙厂，单杯成本比同行低两成。"
    assert business.told([part("业务介绍", passing)], STRENGTHS).answers is False
    assert business.told([part("业务介绍", outright)], STRENGTHS).answers is True
    assert shown([part("业务介绍", passing, "报告期内门店增加 120 家。", outright)], STRENGTHS)[0] == outright


def test_one_business_answers_wherever_it_says_who_pays():
    """「青石咖啡的外送怎么赚钱」：不在专门的一节里，写了外送、说了按什么收的，也算答上；没指明问哪一块的，它只讲了一块。"""
    chunks = [part(DISCUSSION, "我们的外送收入主要来自平台佣金，按每单金额的一定比例收。")]
    assert business.told(chunks, EARNING, about=[("外送",)]).answers
    assert not business.told(chunks, EARNING).answers


HOLLOW = "公司将持续深化核心能力建设，不断巩固行业领先地位，推动高质量发展，为股东创造长期价值。"


def test_wording_any_company_could_use_comes_last_and_is_no_answer():
    """通篇是「持续深化、高质量发展」的，读完不知道要做什么：有具体事情的先摆；只有它的，照摆，不算答上。"""
    plans = ("公司将在两年内把烘焙厂从三座加到五座，单杯成本再降一成。", "公司将把新店开到县城，直营和加盟各占一半。",
             "公司将停掉不赚钱的外卖套餐。")
    mixed = business.told([part("业务展望", HOLLOW, *plans)], STRATEGY)
    assert list(mixed.lines) == list(plans) and mixed.answers
    empty = business.told([part("业务展望", HOLLOW)], STRATEGY)
    assert list(empty.lines) == [HOLLOW] and not empty.answers


def test_a_section_written_as_one_paragraph_gives_its_best_sentences():
    """头一句是背景，后面几句才说往哪走（美团）。"""
    lines = shown([part("公司前景及战略", (
        "2025年，咖啡行业的竞争更激烈。2026年，公司将继续围绕县城开店。门店方面，我们将把直营店交给加盟商经营。"
        "海外方面，我们将先在两个城市各开十家店。"))], STRATEGY)
    assert lines and not any("更激烈" in line for line in lines)
    assert any("县城开店" in line for line in lines) and any("两个城市" in line for line in lines)


@pytest.mark.parametrize(("said", "things", "tells"), [
    ("我们按每次点击费用向客户收费。", (), True),
    ("我们的收入主要来自会员按月缴纳的会员费。", (), True),
    ("我们设计、制造积木，并提供相关服务。", (), False),  # 只说做什么
    ("会员费同比增长，主要由于新开了门店。", (), False),  # 在说涨跌
    ("公司以经销模式为主，先款后货。", (), True), ("我们通过各地的经销商把积木铺到门店。", (), True),
    ("本集团搭建分销管理模型，帮助经销商管好门店。", (), False),  # 在说怎么帮经销商
    ("成品业务把饮料卖给零售商。毛利率低于浓缩液业务。", [["饮料", "汽水"]], True),
    ("成品业务把饮料卖给零售商。毛利率低于浓缩液业务。", [["浓缩液"]], False),
    # 只看说这件事的那一句在不在说涨跌。
    ("会员每年交一次会员费。会员增长多少，要看续费的人有多少。", [], True), ("会员费收入同比增长一成。", [], False),
    ("云服务按用量计费。", [], True), ("公司直接向车主销售汽车。", [], True), ("公司向客户提供销售支持。", [], False),
    ("我们的客户包括公有云厂商和初创公司。", [], True), ("公司坚持以客户为中心。", [], False),
    ("公司主要客户为设计芯片的企业。", [], True), ("合同里去掉了客户为方便而终止的条款。", [], False),
    ("公司把咖啡豆卖给加盟商。", [], True), ("公司正在把自营业务卖给加盟商。", [], False),  # 卖的是这门生意
    ("云服务的成本归在一项里，机房也用来支持面向企业客户的外部销售。", [], False),
    ("客户为设计和开发向我们支付一次性工程费。", [], True), ("拿去投资的资金大半来自投保的人先交的保费。", [], True),
    # 写着一年、一次多少钱的，就是按什么收。
    ("会员分两档，年费分别是50元和110元。", [], True), ("三项会员单买，一年加起来要近400美元。", [["会员"]], True),
    ("公司一年赚了100亿元。", [], False), ("本年费用主要是工资，全年费率为一成。", [], False),
])
def test_who_pays_and_how_it_is_charged(said, things, tells):
    assert business.charges(said, things) is tells


@pytest.mark.parametrize(("said", "fee"), [
    ("  的佣金", "佣金"), ("  怎么收特许权使用费", "特许权使用费"), ("   乐园的门票", "门票"), ("  怎么收年费", "年费"),
    ("  的会员", ""), ("  的广告费用", ""), ("  的佣金率", ""), ("  的研发费用", ""), ("  的云", ""),
])
def test_which_charge_is_asked_about(said, fee):
    """「美团的佣金」「迪士尼的门票」问的是一笔收的钱；「费用」是公司自己花的。"""
    assert business.fee(said) == fee


def test_a_passage_that_only_tells_what_went_up_or_down():
    assert business.on_change("手表的收入较上年增长，原因是贵的那几款卖得更好。")
    assert not business.on_change("手表的收入同比增长。钱主要来自经销商的货款。")
    assert not business.on_change("我们向商家收取技术服务费，推动毛利增幅超过收入增幅。")


@pytest.mark.parametrize(("text", "sums"), [
    ("总收入为12亿元，主要是门店多了、外送的单量多了。", True), ("外送收入3亿元，按每单金额抽一成。", False),
    ("公司开咖啡馆，顾客在店里喝，也可以叫外送。", False),
])
def test_a_business_named_among_the_totals_is_not_what_it_tells(text, sums):
    assert business.adds_up(text, [["外送"]]) is sums


DELIVERY = (
    "一辆车一天跑三趟，早上送菜，中午送饭，晚上送药，回程不空车。司机自己带车，公司按单付钱，没有单的日子不用养人，"
    "一单的成本只有同行的一半。")
BIG_WORDS = (
    "我们持续打造行业领先的技术创新能力，不断提升用户体验，推动业务高质量发展，进一步巩固核心竞争优势，为客户创造长期"
    "价值。")


@pytest.mark.parametrize(("text", "things", "at"), [
    ("……云业务受益于三种规模效应：单位成本低于小的数据中心。", [["云"]], 0),
    ("我们向商家提供在线营销服务并收取服务费。", [["商家"]], 3),
    ("设计、制造和销售手机、电脑、手表和平板，也卖配件。", [["配件"]], None),  # 顺带数到的
    ("在各个品类里，用低价卖有限的几样自有品牌，自有品牌卖得多，周转就快。", [["自有品牌"]], 16),  # 写了两次
    ("向经销商供货，经销商先付款，按季度结算。", [["经销商"], ["付款", "结算"]], 11),
    ("向经销商供货，经销商先付款，按季度结算。", [["经销商"], ["广告"]], None),
    ("We aim to maintain our lead.", [["AI"]], None), ("AI drives our advertising.", [["advertis"]], None),
    ("Our advertising grew.", [["advertis"]], 4),
    ("国际业务由当地团队管。", [["海外", "国际"]], 0), ("非国际财务报告准则利润算法不同。", [["海外", "国际"]], None),
    ("淘宝闪购送得更快了。", [["淘宝"]], None), ("淘宝闪购送得更快了。", [["饿了么", "淘宝闪购"]], 0),
    ("Robotaxi 上路了。", [["机器人", "robot"]], None), ("Robots 装配电池。", [["机器人", "robot"]], 0),
    # 别的词里的一截不算。
    ("毛利率降到两成，存款利率也在降。", [["利率"]], 10), ("经营溢利率升了一个点。", [["利率"]], None),
    ("手机客户端改版了，客户等得少了。", [["客户"]], 9), ("尊敬的投资者您好，我们在投资新工厂。", [["投资"]], 12),
    ("公司内存在两套系统，内存是外面买的。", [["内存"]], 10), ("创新业务开了头，新业务还没有。", [["新业务"]], 8),
    ("节日带动销售，动销比去年快。", [["动销"]], 7),
    # 一条一条列着的，一条算一处。
    ("这个部门靠电影和剧集赚钱，由下面几块业务做出来： • 电视网，靠频道费 • 流媒体，靠订阅费和广告", [["流媒体"]], 0),
])
def test_what_a_passage_opens_with_is_what_it_tells(text, things, at):
    assert business.opens_with(text, things) == at


@pytest.mark.parametrize(("body", "near", "nothing"), [
    (DELIVERY, "一辆车一天跑三趟", False),
    (f"技术是我们未来成功的关键。{BIG_WORDS}", "技术是我们未来成功的关键。", True),
    # 从写着它的那一句看起，前面是漂亮话不要紧。
    (f"{BIG_WORDS * 3}\n{DELIVERY}", "一辆车一天跑三趟", False),
    # 头一句就说得出具体的数，后面客套几句也留着；头一句写着数、照样是漂亮话的不留。
    (f"生鲜100%从自己的冷库发出，当天的菜不过夜。{BIG_WORDS}", "生鲜100%从自己的冷库发出，当天的菜不过夜。", False),
    (f"我们持续提升客户体验，满意度达到98%。{BIG_WORDS}", "我们持续提升客户体验，满意度达到98%。", True),
    ("我们在自己的门店里和顾客打交道。", "我们在自己的门店里和顾客打交道。", True),  # 只有一句
    # 一上来报数的，点名要财报才看。
    (f"截至报告期末，配送车9.7万辆。{DELIVERY}", "截至报告期末，配送车9.7万辆。", True),
    (f"日均单量和月均单量分别达到了120万和3,600万。{DELIVERY}", "日均单量和月均单量分别达到了120万和3,600万。", True),
    (f"截至报告期末，车都是租来的。{DELIVERY}", "截至报告期末，车都是租来的。", False),
])
def test_a_section_that_opens_with_big_words_has_nothing_to_read(body, near, nothing):
    assert business.empty(body, near) is nothing


def test_the_share_of_a_business_years_ago_is_not_shown_from_a_prospectus():
    """上市那年的占比早变了；讲怎么做的照样能看，写着别的数也不要紧。"""
    dated = f"送货是我们最早的生意。2018年和2019年，送货收入占总收入的95.3%和80.4%。{DELIVERY}"
    assert business.empty(dated, "送货是我们最早的生意。", founding=True)
    assert not business.empty(dated, "送货是我们最早的生意。")
    for fine in ("2019年底，我们有2.3万个配送员。", "2018年起，送货收入超过了卖货的收入。"):
        assert not business.empty(fine + DELIVERY, fine, founding=True)
