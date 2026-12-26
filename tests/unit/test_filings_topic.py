"""问的是财报里的哪一块，先摆的是不是公司自己讲它的那一句。公司和数字都是编的。"""

import pytest

from researchlib import readable
from researchlib.filings import metric, payout
from researchlib.filings.topic import (
    CAUSE,
    TOLD,
    about,
    answered,
    answering,
    as_one,
    footnote,
    listed,
    metrics,
    named,
    numbers,
    reports,
    telling,
    turned,
    under,
    written,
)
from researchlib.readable import excerpt


def pick(words: str, *chunks: tuple[str, str], **how) -> tuple[int, str] | None:
    """在哪一段、从哪一句看起。chunks 是（标题, 正文）。"""
    rows = [{"ord": at, "heading": heading, "body": body} for at, (heading, body) in enumerate(chunks)]
    told = telling(rows, named([(1.0, [word]) for word in words.split()], "".join(words.split())), **how)
    return told and told[:2]


REVIEW = ("管理层讨论及分析 › 收入", "－营销服务业务2026年第三季的收入同比增长19%至人民币430亿元。我们改进了推荐模型。")
TABLE = ("财务资料附注 › 2 分部资料及收入", "收入成本：\n折旧：截至9月30日止三个月 营销服务 2,185；截至9月30日 其他 4")


def test_what_the_company_says_comes_before_a_table_in_the_notes():
    assert pick("营销 服务 收入", TABLE, REVIEW) == (1, "－营销服务业务2026年第三季的收入同比增长19%至人民币430亿元。")
    assert pick("营销 服务 收入", TABLE)[0] == 0  # 只有表里写着的，就是那张表
    assert pick("营销 服务 外卖", TABLE, REVIEW) is None


@pytest.mark.parametrize(("words", "rest", "best"), [
    # 页脚的注，只解释一个词。
    ("游戏", "¹ 长青游戏指季度流水超过人民币40亿元的游戏。", "本土市场游戏收入为人民币454亿元，同比增长6%。"),
    ("汽车", "4 汽车销售门店包括交付中心和体验店。", "汽车收入减少19.9%至人民币227亿元，主要由于交付量减少。"),
    # 和上一季比的，说别的事时带到的，讲不是它的。
    ("广告", "广告收入环比下降1%至人民币430亿元。", "广告收入同比增长19%至人民币430亿元。"),
    ("视频", "我们的行政开支由去年同期的人民币7亿元增加至人民币16亿元，主要由于视频业务的奖金。",
     "视频业务的新模型支持更长的片段，由更多创作者使用。"),
    ("电商", "2026年第三季度，在非电商营销服务方面，内容行业的投放同比增长30%。", "电商营销的投放同比增长12%。"),
    ("海外", "入境外国人达800万人次，同比增长30%，主要由于免签的国家多了。",
     "上半年公司海外门店新开了12家，收入同比增长40%。"),
    # 先看卖了多少，再看赚了多少。日期不算字数。
    ("游戏", "游戏收入环比增长1%至人民币189亿元，由于社交收入下降。",
     "游戏收入同比下降9%至人民币189亿元，主要受去年同期基数较高影响。"),
    ("云", "云业务截至2026年9月30日止三个月的利润为人民币88亿元，同比增长121%。",
     "截至2026年9月30日止三个月，云业务的收入为人民币517亿元，同比增长53%。"),
])
def test_the_sentence_that_is_about_it(words, rest, best):
    """两句分在两段、哪一段在前都一样；放在一段里也是从那一句看起。"""
    assert pick(words, ("业务回顾", rest), ("业务回顾", best)) == (1, best)
    assert pick(words, ("业务回顾", best), ("业务回顾", rest)) == (0, best)
    assert pick(words, ("业务回顾", f"{rest}\n{best}")) == (0, best)


def test_the_company_comes_before_its_industry_and_equals_keep_their_order():
    industry = ("二、所处行业情况", "储能装机同比增长73%，主要由于成本下降。")
    own = ("1、概述 › 储能业务", "公司储能电池销量121GWh，同比增长29%。")
    assert pick("储能", industry, own)[0] == 1
    assert pick("储能", ("业务回顾及展望", own[1]), own)[0] == 0


def test_a_table_is_read_by_its_rows():
    """A 股的常常只有一张表：行名写着它的那一行。写在格子里的字不算，列名就是它的算。"""
    model = "产品系列：项目目的 开发直销系统，效率提升30%；项目进展 已上线"
    rows = "（人民币元）\n批发代理：营业收入 84,231；毛利率（%） 87.86\n直销：营业收入 84,543；毛利率（%） 94.58"
    assert pick("直销", ("研发投入", model), ("销售模式", rows)) == (1, "直销：营业收入 84,543；毛利率（%） 94.58")
    assert pick("客单价", ("研发投入", "提升客单价。"), ("销售模式", rows.replace("毛利率", "客单价")))[0] == 1
    assert pick("客单价", ("研发投入", "提升客单价。"), ("销售模式", rows.replace("毛利率", "客单价变动")))[0] == 0
    assert pick("毛利率", ("研发投入", "提升毛利率。"), ("销售模式", rows))[0] == 1  # 问的是指标，先给有数的
    # 折算外币的那一行写着「海外」，讲的是汇率。
    rate = "因换算海外业务而产生的汇兑差额：2025年 (7,192)；2024年 (3,237)"
    assert pick("海外", ("综合收益表", rate), ("业务回顾", "在海外，我们持续深耕东南亚市场。"))[0] == 1


@pytest.mark.parametrize(("asked", "said"), [
    ("库存", "存货周转天数增加到123天。"), ("分红", "董事会建议派发末期股息每股5.30港元。"),
    ("海外", "境外市场收入为人民币32亿元。"), ("海外", "国际市场游戏收入同比下降9%。"),
    ("回购", "本公司购回15,867,600股股份。"), ("净息差", "净利息收益率1.82%，同比下降6个基点。"),
    ("云业务", "智能云收入为人民币8.2亿元，同比增长94%。"), ("资管", "资产管理业务照管的钱收管理费。"),
    ("投行", "投资银行业务收的是承销费。"), ("加油站", "汽油卖得便宜，会员就多来几趟。"),
])
def test_filings_have_their_own_words_for_it(asked, said):
    assert pick(asked, ("业务回顾", "这一段讲别的。"), ("业务回顾", said)) == (1, said)


# 英文的财报。一段里写着好几个 the，和真的一样。
INSURANCE = ("Insurance", "The combined ratio of the insurance group was 91.2% in the year, up from the 90.1% of 2025.")
FLOAT = ("Insurance", "Float was $41 million at the end of the year. The cost of float in the insurance arm was low.")
ADS = ("Results", "Average price per ad in the year increased 9%, driven by the growth of the advertising market.")
RESEARCH = ("Results", "The research and training team is part of the group. The aim of the plan is said to be growth.")
BANK = ("Results", "Investment banking fees rose in the year. The asset management arm is paid on what it looks after.")
FUEL = ("Results", "Gasoline is sold at a low price in the year. The gas stations bring the members to the warehouses.")


@pytest.mark.parametrize(("asked", "at"), [
    ("保险 浮存金", 1), ("浮存金", 1), ("保险", 0),
    ("广告价格", 2), ("广告 价格 增长", 2), ("广告 市场", 2),  # 连着问的拆开找；「市场」跟着「广告」问，写没写都行
    ("搜索", None), ("AI", None),  # research 里没有 search，aim、said 里没有 AI
    ("外卖", None), ("投行", 4), ("资管", 4), ("加油站", 5),
])
def test_an_english_filing_is_read_by_its_english_words(asked, at):
    told = pick(asked, INSURANCE, FLOAT, ADS, RESEARCH, BANK, FUEL)
    assert (told and told[0]) == at


def test_words_run_together_stay_together_in_a_chinese_filing():
    ads = ("业务回顾", "广告收入同比增长19%，单次点击价格上升。")
    assert pick("广告价格", ads) is None
    assert pick("广告价格", ads, ("业务回顾", "平均广告价格上升9%。")) == (1, "平均广告价格上升9%。")


@pytest.mark.parametrize(("words", "rest", "best"), [
    # 财报里不写「人数」「数量」两个字，数着它的那一句就是。
    ("雇员 人数", "雇员成本同比增长12%至人民币90亿元，主要由于奖金增加。", "于2026年9月30日，本集团有81,204名雇员。"),
    ("门店数", "报告期内，净增5家线下门店，门店收入同比增长30%。", "截至2026年6月30日，本集团在全球共运营731间门店。"),
    ("经销商 数量", "经销商的回款同比增长8%，主要由于返利。", "国内：报告期末经销商数量 2,210；报告期内增加数量 33"),
    ("门店 数量", "门店面积平均为 3,200 平方米，同比增长2%。", "门店数量为 6,120 家。"),
    ("门店 数量", "门店面积平均为 3,200 平方米，同比增长2%。", "橙子牌门店数量（不包括橙子KIDS）共计6,099个。"),
    ("充电站 数量", "充电站的收入同比增长20%。", "截至2026年9月30日，已投入使用1,206座自营超充站。"),
    ("付费用户数", "付费用户的收入同比增长20%。", "月均付费用户数创下1,300万的新高。"),
    ("会员 数量", "会员的收入同比增长20%。", "橙子会员的数量持续增长，截至2026年9月30日约为6,600万。"),
    ("示例 用户数", "用户时长增长2%。", "示例App的月活跃账户数：2026年9月30日 449；2025年9月30日 414；同比变动 8%"),
    # 数的是别的，或者是别人的员工，不如自己说一共有多少人的。
    ("员工 人数", "员工持股计划涉及不超过2.5万名员工。", "报告期末在职员工的数量合计（人）：69,622"),
    ("员工 人数", "已有超1.4万个员工自建应用。", "雇员总数由2025年12月31日的34,995人减少至33,899人。"),
    ("员工 人数", "员工福利开支同比增长2%。", "（2025年底：9,100名员工）"),
])
def test_how_many_there_are_is_the_sentence_that_counts_them(words, rest, best):
    assert pick(words, ("业务回顾", rest), ("业务回顾", best)) == (1, best)


@pytest.mark.parametrize(("words", "text"), [
    ("员工 人数", "我们的“数字员工”已为全行业超过30万家商户提供支持，员工成本占收入3.2%。"),
    ("员工 人数", "报告期内新增员工1,200人，员工福利开支12,345.67万元。"),
    ("客户 数量", "前5名客户中存在新增客户的情形，客户销售额35,567.41万元。"),
    ("会员数", "Deferred revenue consists of membership fees billed, and was $1,776 million at the end of the year."),
    ("飞机 数量", "（人民币千元）\n飞机：2025年 1,837,547；2024年 1,520,310\n车辆：2025年 1,377,094"),
    # 客户的员工、写软件的「数智员工」、研发人员占几成、职工薪酬为什么少了、发给员工的奖金，都没说自己有多少人。
    ("员工 人数", "报告期内，服务运营商内部员工近20万，服务外部客户近3亿。"),
    ("员工 人数", "公司在各环节深化AI应用，活跃数智员工超过9万个。"),
    ("员工 人数", "（人民币千元）\n研发人员数量占本集团员工总人数的比例（%）：本期数 11.9；上年同期数 12.0"),
    ("员工 人数", "（单位：万元）\n应付职工薪酬：期末 386,331；期初 495,185；变动原因 员工数量下降"),
    ("员工 人数", "（单位：万元）\n应付员工薪酬：期末 386,331；期初 495,185；变动原因 门店数量下降"),
    ("员工 人数", "（单位：家）\n门店数量：期末 386；期初 495；变动原因 员工调整"),
    ("员工 人数", "（In millions〔百万新台币〕）\nProfit sharing bonus to employees：2025年 $103,073；2024年 $70,296"),
])
def test_nothing_that_counts_them_is_nothing_to_show(words, text):
    """别的数挨着它写的不算，买它花了多少钱也不算：没有一句数着它的，不摆，搜索照常往下排。"""
    assert pick(words, ("业务回顾", text)) is None


def test_a_tax_credit_is_not_what_was_spent():
    credits = "（in millions〔百万美元〕）\nU.S. research and development credits：2026 (0.9)；2025 (1.1)"
    assert pick("研发 费用", ("Income Taxes", credits)) is None


def test_a_table_that_counts_them_is_shown():
    fleet = "（单位：架）\n飞机：2025年 91；2024年 87"
    repairs = ("业务回顾", "飞机的维修费用同比增长3%。")
    assert pick("飞机 数量", repairs, ("机队", fleet)) == (1, "飞机：2025年 91；2024年 87")


def test_an_item_named_in_the_second_column_is_found():
    """「家电制造：项目 人工成本；2025年 金额 …」：说的是哪一样写在第二列，前面是哪个行业。"""
    costs = ("（单位：元）", "家电制造：项目 原材料；2025年 金额 8,534.94；同比增减 -8.58%",
             "家电制造：项目 人工成本；2025年 金额 494.88；同比增减 1.41%")
    talk = "总装车间实现无人化作业，大幅降低人工成本，产品竞争力提升。"
    assert pick("人工成本", ("核心竞争力分析", talk), ("营业成本构成", "\n".join(costs))) == (1, costs[2])


BOOKS = ("财务报表 › 合并资产负债表", "\n".join((
    "（单位：元）", "应收账款：期末余额 564.7；期初余额 370.0", "固定资产：期末余额 9.1；期初余额 9.0")))
CHANGED = ("主要财务数据 › 变动的情况及原因", "\n".join((
    "（单位：元）", "应收账款：期末余额 564.7；期初余额 370.0；变动率 52.6%；变动原因 主要是海外业务增加所致",
    "固定资产清理：期末余额 8.2；期初余额 0.1；变动率 900.0%；变动原因 主要是卖掉一座厂房所致",
    "短期借款：期末余额 7.7；期初余额 7.6；变动率 1.3%；变动原因 无重大变化。",
    "销售费用：本期发生额 6.1；上期发生额 5.5；变动率 10.9%；变动原因 主要是广告费增加；同时，新开了门店")))


def test_a_row_that_says_why_comes_before_the_same_row_without():
    """A 股的季报、年报另有一张表，每个项目最后写着变动原因。"""
    row = CHANGED[1].split("\n")
    for how in ({}, {"why": True}):
        told = telling([{"heading": heading, "body": body} for heading, body in (BOOKS, CHANGED)],
                       named([(1.0, ["应收账款"])], "应收账款"), **how)
        assert (told.at, told.near, told.explained) == (1, row[1], bool(how)) and told.score >= TOLD
    # 原因里有分号的，是一句话。
    assert pick("销售费用", CHANGED, why=True) == (0, row[4])


RESULTS = ("主要财务数据 › 主要会计数据", "\n".join((
    "（单位：元）", "营业收入：本报告期 91.0；比上年同期增减 14.6%",
    "归属于上市公司股东的净利润：本报告期 5.5；比上年同期增减 -8.0%",
    "归属于上市公司股东的扣除非经常性损益的净利润：本报告期 5.1；比上年同期增减 -9.3%",
    "经营活动产生的现金流量净额：本报告期 7.7；比上年同期增减 -31.2%")))
RESULTS_CHANGED = ("主要财务数据 › 变动的情况及原因", "\n".join((
    "营业总收入：本期单位：万元 91.0；上期单位：万元 79.4；同比增减 14.6%；变动原因 并入了一家工厂",
    "经营活动产生的现金流量净额：本期单位：万元 7.7；上期单位：万元 11.2；同比增减 -31.2%；变动原因 主要是多备了货")))
PROFITS = ("财务报表 › 合并利润表", "\n".join((
    "四、利润总额：本期发生额 6.6；上期发生额 7.1", "五、净利润：本期发生额 5.9；上期发生额 6.3")))


def test_revenue_and_profit_are_the_rows_the_company_reports():
    """问「收入为什么增长」的，写着原因的那一行叫「营业总收入」；问「利润」的，利润总额不比净利润更像。"""
    every = RESULTS, RESULTS_CHANGED, PROFITS
    assert pick("收入", *every, why=True) == (1, RESULTS_CHANGED[1].split("\n")[0])
    assert pick("利润", *every, why=True) == (0, RESULTS[1].split("\n")[2])


def test_several_metrics_are_shown_from_the_table_with_all_of_them():
    """「净利润 经营现金流」：哪一段两样都有先摆哪一段，写着其中一样为什么变的靠后。"""
    assert pick("净利润 经营现金流", RESULTS, RESULTS_CHANGED, PROFITS)[0] == 0
    assert pick("经营现金流", RESULTS, RESULTS_CHANGED, PROFITS)[0] == 1


def test_accumulated_depreciation_is_not_depreciation():
    cash = ("Statements of Cash Flows", "Depreciation and amortization of equipment：2026 120.5；2025 98.7")
    owned = ("Equipment, Net", "Less: Accumulated depreciation：2026 (610.2)；2025 (489.7)")
    assert pick("折旧", cash, owned) == (0, cash[1])


@pytest.mark.parametrize(("words", "how"), [
    ("固定资产", {}), ("固定资产", {"why": True}),  # 「固定资产清理」写着原因，说的是另一项
    ("海外", {"why": True}),  # 只在解释应收账款时提到
])
def test_the_reason_of_another_item_is_not_its_reason(words, how):
    own = ("业务回顾", "固定资产没有大的变化。海外门店新开了12家。")
    told = telling([{"heading": heading, "body": body} for heading, body in (CHANGED, BOOKS, own)],
                   named([(1.0, [words])], words), **how)
    assert told.at in (1, 2) and not told.explained


def test_no_reason_given_is_no_reason():
    loans = ("管理层讨论与分析 › 负债", "短期借款同比增长1.3%，主要由于冬季备货。")
    rows = [{"heading": heading, "body": body} for heading, body in (CHANGED, loans)]
    told = telling(rows, [(1.0, ["短期借款"])], why=True)
    assert (told.at, told.explained) == (1, True)
    assert not telling(rows[:1], [(1.0, ["短期借款"])], why=True).explained


def test_a_ratio_is_not_answered_by_an_amount_and_a_reason():
    """「销售费用率」：写着占收入几成的先摆，哪怕另一行金额写着原因。"""
    share = ("研发和销售", "（单位：元）\n销售费用占营业收入比例：2025年 5.6%；2024年 6.3%")
    assert pick("销售费用率", CHANGED, share)[0] == 1


def test_a_filing_without_the_ratio_leaves_the_earlier_ones_to_be_read():
    """「研发费用率」：最近一份只写了花多少、为什么多花，前面一份写着占收入几成，给前面那一份。"""
    def score(*chunks) -> float:
        rows = [{"heading": heading, "body": body} for heading, body in chunks]
        return telling(rows, named([(1.0, ["研发费用率"])], "研发费用率")).score

    spent = "研发费用由去年的人民币91亿元增加2.0%至人民币92亿元，主要由于招了人。"
    assert score(("经营费用", spent)) < TOLD <= score(("经营费用", spent[:-1] + "，占收入比例8.4%。"))
    # 费用里头谁占几成，说的不是占收入几成；没有一份写了的，还是先给讲了原因的那一句。
    inside = "研发费用主要为人员人工费用及直接投入费用，占研发费用总额比例超过80%。"
    assert score(("附注 › 60.研发费用", inside)) < TOLD
    assert pick("研发费用率", ("合并利润表", "研发费用：2026年 92；2025年 91"), ("经营费用", spent)) == (1, spent)


def test_an_item_is_looked_up_by_the_name_in_the_statement():
    """「其他应收款」「收回投资收到的现金」就是表里一行的名字，不切成几个词，也不当成问手上有多少现金。"""
    rows = [{"heading": "合并报表", "body": body} for body in (
        "（元）\n处置金融资产产生的损益和其他应收款项减值准备转回：本期 5；上期 4\n其他应收款：期末 34；期初 32",
        "二、投资活动产生的现金流量：\n收回投资收到的现金：本期 8；上期 7",
        "其中：短期借款：期末 6；期初 5\n存货：期末 3；期初 2",
        "归属于母公司所有者权益（或股东权益）合计：期末 90；期初 80")]
    assert listed(rows, "雨衣厂财报 其他应收款", "      其 应收款") == ([["其他应收款"]], " " * 11)
    text = "雨衣厂财报 短期借款和收回投资收到的现金 为什么"
    names, left = listed(rows, text, text)
    assert names == [["收回投资收到的现金"], ["短期借款"]] and left.split() == ["雨衣厂财报", "和", "为什么"]
    assert len(left) == len(text)
    # 括号里的字不用写；指标有各家的叫法，照指标找。
    assert listed(rows, "归属于母公司所有者权益合计", "归属于母公司所有者权益合计")[0] == [
        ["归属于母公司所有者权益合计", "归属于母公司所有者权益（或股东权益）合计"]]
    assert listed(rows, "存货 应收款", "存货 应收款") == ([], "存货 应收款")
    assert pick("其他应收款", *((row["heading"], row["body"]) for row in rows)) == (0, "其他应收款：期末 34；期初 32")


@pytest.mark.parametrize("words", [
    "短期借款", "长期借款", "其他应收款项", "收回投资收到的现金", "支付其他与经营活动有关的现金"])
def test_one_kind_of_loan_or_payment_is_not_the_whole(words):
    assert metric.asked(words) == []
    assert metric.asked("借款") and metric.asked("账上的现金") and metric.asked("应收款项")


def test_cash_flow_asked_without_saying_which():
    """「现金流怎么样」：生意进来多少现金，扣掉买设备的还剩多少。"""
    (said, names), = metric.asked("现金流怎么样")
    assert said == "现金流" and names[0] == "经营现金流" and "自由现金流" in names
    (_said, free), = metric.asked("自由现金流")
    assert free[0] == "自由现金流" and "经营现金流" not in free
    lawsuit = ("或有事项", "诉讼的结案需要较长时间，可能对本集团的经营业绩或现金流量产生不利影响。")
    books = ("合并现金流量表", "（百万元）\n经营活动产生（使用）的现金净额：2026年 28；2025年 (17)")
    assert pick("现金流", lawsuit, books)[0] == 1
    free = ("流动资金", "2026年第三季，本集团录得自由现金流人民币69亿元，由于资本开支减少。")
    assert pick("现金流", books, free)[0] == 1


@pytest.mark.parametrize("words", [
    "投资活动现金流", "筹资活动产生的现金流量净额", "投资活动所用现金流量净额", "现金流量表", "现金流入", "现金流对冲"])
def test_other_cash_flows_are_not_what_the_business_brings_in(words):
    assert metric.asked(words) == []


def test_how_much_of_a_metric_is_its_amount():
    """「有多少存货」问的是金额，不是数着几件。"""
    stock = ("财务报表 › 合并资产负债表", "（单位：元）\n存货：期末余额 221.5；期初余额 138.4")
    assert pick("存货 数量", ("业务回顾", "存货管理系统上线。"), stock) == (1, "存货：期末余额 221.5；期初余额 138.4")


@pytest.mark.parametrize(("words", "best"), [
    ("门店 数量", "Example Corp. operated 812, 790, and 777 stores worldwide at the end of the last three years."),
    ("员工 人数", "At the end of the year, our employee headcount worldwide was 34,785."),
    ("员工 人数", "As of the end of the year, we employed approximately 23,000 people on a full-time basis."),
])
def test_how_many_in_an_english_filing(words, best):
    rest = [
        ("Overview", "We opened 28 new stores in the year, of the 30 that the board had approved."),
        ("Properties", "The average space of the stores is 148,000 square feet, and the rent of the stores rose 3%."),
        ("Costs", "The employee costs of the group rose 9% to $410 million in the year, driven by the new stores."),
    ]
    assert pick(words, *rest, ("Business", best)) == (3, best)


@pytest.mark.parametrize(("words", "part", "whole"), [
    # 一块业务的写得更全，数、变化、原因都有。
    ("毛利率", "平板电脑毛利率由2025年第三季度的11.4%下降至9.6%，主要是由于核心零部件价格上涨。",
     "毛利由2025年第三季度的人民币59亿元减少至46亿元。毛利率由2025年第三季度的22.4%下降至20.6%。"),
    # 后一句没再说是谁的，看这一段前面。
    ("毛利率", "－示例广告业务毛利同比增长10%至人民币26亿元。毛利率为53%，去年同期为58%，受内容成本影响。",
     "毛利。2026年第三季的毛利同比增长7%至人民币159亿元，主要受自研游戏所驱动。毛利率为57%，同比基本保持稳定。"),
    ("经营 利润率", "示例零售分部收入同比增长32%至373亿元。经营亏损环比收窄至13亿元，经营亏损率改善至3.6%。",
     "我们于2026年第三季度的经营溢利及经营利润率分别为人民币27亿元及2.5%。"),
    ("研发 费用", "行政开支同比增长29%，主要由于研发开支增加，以升级系列模型。",
     "2026年第三季度产品研发费用为42亿元人民币，同比上升4%。"),
    ("毛利率", "管理层在进行商誉减值测试时采用的关键假设包括：毛利率为19.6%至22.9%。",
     "示例制造业：营业收入 409,272；营业成本 294,954；毛利率 27.9%"),
    ("毛利率", "• Example Cloud gross margin percentage decreased to 66% driven by sales mix, primarily in hosting.",
     "Gross margin increased $8.9 billion or 17%."),
    ("毛利率", "Gross margin for total automotive increased from 16.9% to 18.7% in the nine months, due to lower cost.",
     "Total gross margin：2026年9月30日止三个月 19.6%；2025年9月30日止三个月 18.0%"),
    ("毛利率", "Gross margin energy storage segment：2026年9月30日止三个月 33.1%；2025年9月30日止三个月 31.4%",
     "Total gross margin：2026年9月30日止三个月 19.6%；2025年9月30日止三个月 18.0%"),
    ("经营 利润", "The Example segment reported operating income of $1,171 million. The increase in operating income"
     " was primarily driven by an increase of 6% in volume.",
     "Operating income：2026年10月2日止三个月 4,465；2025年9月26日止三个月 3,982"),
    # 说的是它的比率、它里面的一样、拿它解释别的，都没报它是多少。
    ("经营 利润", "2026年上半年收入同比增长46%。经调整经营利润率及净利润率分别提升至6.0%及4.3%。",
     "经营利润：截至2026年9月30日止三个月 1,936；截至2025年9月30日止三个月 921"),
    ("销售 费用", "其中推广开支增加；销售费用中的雇员福利开支由3.5亿元增加至4.2亿元，主要是由于业务扩张。",
     "销售费用由11.6亿元增加至15.5亿元。"),
    ("净利率", "• 股本回报率达28.4%，受净利率显著提升至9.6%所带动。", "净利率：2026年 9.6%；2025年 6.7%"),
    ("资本 开支", "The change was due to $96.8 billion of cash from operations, offset by $85.8 billion of capital"
     " expenditures and $2.0 billion of dividends.",
     "Purchases of property and equipment：2026年9月30日止九个月 (83,055)；2025年9月30日止九个月 (48,308)"),
    # 高管的话里也报了数，先看报数的那一句。
    ("毛利率", "首席财务官王小明补充道：“尽管成本压力仍在，我们的毛利率依然改善，第三季度达到16.7%。这得益于新车型。”",
     "2026年第三季度的毛利率为16.7%，而2025年第三季度为16.3%。"),
    # 头一处没报数，报的是后一处的。
    ("资本 开支", "示例事业群资本性支出增加至3亿元，主要由于新建厂房。",
     "公司评估各产业分部的资本性支出，2026年前三季度资本性支出为人民币74亿元，同比增加13%。"),
    ("研发 费用", "示例产品部研发费用增加至3亿元，主要由于新品立项。",
     "研发费用–截至2026年9月30日止三个月的研发费用为226亿元，占收入8.3%。"),
    # 是哪块业务的，写在同一句的前半截。
    ("经营 利润", "平板电脑收入同比增长17%，受惠于新品。示例方案业务的全年收入创192亿元新高，全年经营溢利达0.7亿元。",
     "经营溢利：2026年 3,262；2025年 2,164"),
    ("经营 利润", "Operating income：2025年12月27日止年度 Example Group $9,317；2025年12月27日止年度 Total $12,739",
     "Operating income (loss)：2025年12月27日止年度 (2,214)；2024年12月28日止年度 (11,678)"),
    ("资本 开支", "Capital expenditures at Example Parks were $5,657 million in fiscal 2026, on new attractions.",
     "Total capital expenditures：2026 $8,698；2025 $8,024"),
    ("经营 利润", "The impact of higher operating income was partially offset by a $487 million increase in taxes.",
     "Operating income：2025年12月31日止年度 13,326；2024年12月31日止年度 10,417"),
    # 只说了占收入的百分之几、包括些什么。
    ("研发 费用", "R&D expense as a percentage of revenue increased from 5% to 7% in 2025, due to higher spending.",
     "R&D expense increased $1.87 billion, or 41%, in 2025, primarily due to new programs."),
    ("销售 费用", "Sales and marketing expenses consist primarily of advertising and payments to partners.",
     "Sales and marketing：2025年12月31日止年度 $3,301；2024年12月31日止年度 $2,917"),
    ("研发 费用", "研发投入资本化金额为0.9亿元，主要系合并范围增加新业务。", "研发费用：2025年 1,054；2024年 817"),
    # 写了钱，没写税率是多少。
    ("税率", "The effective tax rate for 2026 was favorably impacted by tax benefits of $83 related to credits.",
     "The effective tax rate in 2026 was 24.7%, compared to 25.1% in 2025."),
    ("毛利率", "In Folding Umbrellas, gross margin increased 2.0 percentage points to 48.0%, due to lower costs.",
     "In 2026, gross margin increased 1.0 percentage points to 40.0%."),
])
def test_a_metric_asked_alone_is_the_whole_company_s(words, part, whole):
    assert pick(words, ("业务回顾", part), ("业绩", whole))[0] == 1
    assert pick(words, ("业绩", whole), ("业务回顾", part))[0] == 0
    assert pick(words, ("业务回顾", part))[0] == 0  # 只有一块业务的，就给那一块的


def test_a_metric_told_for_one_part_after_another_belongs_to_the_part():
    """「North America › Operating Margin」「Example Channel › Operating Margin」：正文里没说是谁的，标题里说了。"""
    parts = [(f"Results › {name} › Operating Margin", f"Operating margin expanded 560 basis points to {at}%, on mix.")
             for name, at in (("Home Market", 17.7), ("Example Channel", 46.8))]
    whole = ("Results › Highlights", "Fiscal 2026 operating margin was 9.7% compared to 7.9% in fiscal 2025.")
    assert pick("经营 利润率", *parts, whole)[0] == 2


def test_a_section_named_after_its_parent_is_about_the_parent():
    """两块业务各有一节「Example Foundry › Example Foundry Performance」，表里的行名都只写「Operating income」。"""
    row = "Operating income：2025年12月27日止年度 9,317；2024年12月28日止年度 11,678"
    parts = [(f"Results › {name} › {name} Performance", row) for name in ("Example Foundry", "Example Products")]
    assert pick("经营 利润", *parts, ("Results › Consolidated Results", row))[0] == 2


@pytest.mark.parametrize(("quarter", "year"), [
    (("财务摘要", "（未经审核，截至下列日期止三个月，人民币百万元）\n经营盈利：2025年12月31日 338；2024年12月31日 478"),
     ("财务摘要", "（截至12月31日止年度，人民币百万元）\n经营盈利：2025年 1,562；2024年 1,099")),
    # 正文没写是哪一期，标题写了；前面一行写了。
    (("公布2025年第四季度及全年业绩 › 2025年第四季度业绩", "经营利润为人民币15亿元，同比增长8%，主要由于收入增加。"),
     ("公布2025年第四季度及全年业绩 › 2025年全年业绩", "经营利润为人民币58亿元。")),
    (("业绩概要", "截至2026年3月31日止季度：\n• 经营利润为人民币8亿元，相较2025年同期的284亿元下降，由于投入增加。"),
     ("业绩概要", "截至2026年3月31日止财政年度：\n• 经营利润为人民币501亿元，下降64%。")),
    # 列名只写了年份，表名里说的是三个月。
    (("成本和费用", "（截至3月31日止三个月，以百万计）\n经营利润：2025 人民币 36；2026 人民币 53"),
     ("成本和费用", "（截至3月31日止年度，以百万计）\n经营利润：2025 人民币 144；2026 人民币 245")),
])
def test_an_annual_report_tells_the_year_and_not_its_last_quarter(quarter, year):
    """港股年底的公告把第四季度和全年各讲一遍，季度的在前面、写得更细。没点明要年报的，照旧看哪一句说得清楚。"""
    chunks = [{"heading": heading, "body": body} for heading, body in (quarter, year)]
    words = named([(1.0, ["经营"]), (1.0, ["利润"])], "经营利润")
    assert telling(chunks, words, longer=True)[0] == 1
    assert telling(chunks, words)[0] == 0
    assert telling(chunks[:1], words, longer=True)[0] == 0


def test_a_part_of_the_business_in_an_annual_report():
    """一行里三个月、一年的都写着的，不算只说了一个季度，再长也是；只有表里一个数的，不如讲了为什么的那一季。"""
    columns = [f"截至以下日期止{span} {year}年12月31日 {money} {number}"
               for span, number in (("三个月", "14,085"), ("年度", "49,282"))
               for year in (2024, 2025) for money in ("人民币", "美元")]
    row = "示例业务：" + "；".join(columns)
    rate = "示例业务：截至12月31日止年度 2025年 157.3%；截至12月31日止年度 2024年 28.0%"
    told = "示例业务收入由2025年第三季度的人民币28亿元增加至2025年第四季度的人民币32亿元，主要由于门店增加。"
    words = named([(1.0, ["示例业务"])], "示例业务")

    def first(*bodies: str) -> int:
        return telling([{"heading": "补充资料", "body": body} for body in bodies], words, longer=True)[0]

    assert first(row, rate) == 0
    assert first(rate, told) == 1
    assert first(told, "示例业务的收入2025年全年为人民币120亿元，同比增长18%，主要由于门店增加。") == 1


def test_a_metric_is_one_phrase_and_a_part_asked_for_is_the_part():
    cash = "经营所用现金主要是由于除所得税前利润人民币46亿元，经存货增加人民币254亿元所调整。"
    row = "经营利润：2026年9月30日 6,572.0；2025年9月30日 15,110.1；同比变动 -56.5%"
    assert pick("经营 利润", ("现金流", cash), ("摘要", row)) == (1, row)
    whole = "毛利率由2025年第三季度的22.4%下降至20.6%。"
    part = "平板电脑毛利率由2025年第三季度的11.4%下降至9.6%。"
    assert pick("平板 毛利率", ("业绩", whole), ("业务回顾", part)) == (1, part)


MARGIN = ("毛利及毛利率", "毛利率由去年第三季度的22.9%下降至今年第三季度的20.2%。")


def test_two_metrics_asked_together_are_each_the_whole_company_s():
    phones = ("业务回顾 › 手机", "手机收入为人民币412亿元，手机毛利率由11.1%下降至9.2%，主要是由于零部件涨价。")
    spent = ("研发开支", "研发开支由去年第三季度的人民币91亿元增加2.0%至人民币92亿元。")
    # 一块业务的一句里两样都有，也不拿它当全公司的。
    assert pick("收入 毛利率", phones, MARGIN) == (1, MARGIN[1])
    assert pick("毛利率 净利润", phones, MARGIN) == (1, MARGIN[1])
    # 各在各的一段里，给先问的；有一段两样都报了，给那一段，从前面的一样看起。
    assert pick("毛利率 研发 费用", spent, MARGIN)[0] == 1
    assert pick("研发 费用 毛利率", spent, MARGIN)[0] == 0
    both = ("财务摘要", "毛利率为20.2%，去年第三季度为22.9%。\n研发开支为人民币92亿元，同比增加2.0%。")
    assert pick("研发 费用 毛利率", spent, MARGIN, both) == (2, "毛利率为20.2%，去年第三季度为22.9%。")
    # 还问了一块业务的，要的是那一块。
    assert pick("手机 收入 毛利率", MARGIN, phones)[0] == 1


def test_a_metric_beside_the_revenue_is_read_from_the_revenue():
    summary = ("财务摘要", "收入：今年 1,069；去年 1,131\n毛利率：今年 20.2%；去年 22.9%\n期内利润：今年 62；去年 123")
    apart = ("财务摘要", "\n".join((
        "收入：今年 1,069；去年 1,131", "期内利润：今年 62；去年 123", "每股盈利：今年 0.24；去年 0.47",
        "资产总额：今年 5,080；去年 4,031", "毛利率：今年 20.2%；去年 22.9%")))
    assert pick("收入 毛利率", MARGIN, summary) == (1, "收入：今年 1,069；去年 1,131")
    # 隔得远，一屏里摆不下，就从毛利率看起。
    assert pick("收入 毛利率", apart) == (0, "毛利率：今年 20.2%；去年 22.9%")


def test_a_metric_only_brought_up_is_no_figure_when_revenue_was_asked_too():
    """报收入和利润的那几行比它有用（retrieval._filings_ahead 换成那几行）。"""
    summary = ("财务摘要", "收入：今年 1,069；去年 1,131\n期内利润：今年 62；去年 123")
    said = ("业务回顾", "经营利润率转为负数，主要由于毛利率下降。")
    assert pick("毛利率", summary, said)[0] == 1
    assert pick("收入 毛利率", summary, said) is None


def test_metrics_are_figures_other_than_revenue_and_profit():
    def left(words: str) -> list[str]:
        return [forms[0] for _weight, forms in metrics(named([(1.0, [word]) for word in words.split()], words))]

    assert left("收入 毛利率 研发费用") == ["毛利率", "研发费用"]
    assert left("营业收入 净利润") == left("游戏 收入 毛利率") == []


def test_a_word_cut_across_the_name_of_a_metric_is_not_looked_for():
    """「存货周转变慢」切词切出一个「转变」，「库存周转快不快」切出「周转快」，财报里都没有。剩下的「变慢」不是要找的词。"""
    def left(text: str, *words: str) -> list[str]:
        return [forms[0] for _weight, forms in about(named([(1.0, [word]) for word in words], text))]

    assert left("存货周转变慢", "存货", "转变", "变慢") == ["存货周转天数"]
    assert left("库存周转快不快", "库存", "周转快") == ["存货周转天数"]
    assert left("存货跌价准备", "存货跌价", "准备") == ["存货", "存货跌价", "准备"]  # 整个包着指标的照样找


def test_a_shares_have_their_own_name_for_capital_spending():
    row = "购建固定资产、无形资产和其他长期资产支付的现金：本期发生额 7,425；上期发生额 6,578"
    assert pick("资本 开支", ("合并利润表", "资产减值损失：本期发生额 12"), ("合并现金流量表", row)) == (1, row)


def test_of_two_measures_it_is_the_one_asked_for():
    """研发投入带着资本化的那部分，和研发费用不是一个数。"""
    spent = ("四、经营分析 › 4、研发投入", "研发投入金额（元）：2025年 5,364；2024年 4,580")
    expense = ("四、经营分析 › 3、费用", "研发费用：2025年 4,438；2024年 3,891")
    assert pick("研发 投入", expense, spent)[0] == 1
    assert pick("研发 费用", expense, spent)[0] == 0


SHEET = "简明综合财务状况表"


@pytest.mark.parametrize(("words", "other", "it"), [
    # 各家叫法不一样；名字里带着它的，是另外的科目。
    ("应收 账款", (SHEET, "长期应收款项：9月30日 2,185；12月31日 1,902"),
     (SHEET, "贸易应收款项：9月30日 3,979；12月31日 3,322")),
    ("应付 账款", (SHEET, "其他应付款项及应计费用：9月30日 39,532；12月31日 35,351"),
     (SHEET, "应付款项：9月30日 197,596；12月31日 188,379")),
    ("库存", ("合并权益变动表", "库存股份：9月30日 (2,185)；12月31日 (1,902)"),
     (SHEET, "存货：9月30日 2,701；12月31日 2,693")),
    ("现金", ("综合全面收益表", "现金流量套期储备：本期 2,185；上期 1,902"),
     (SHEET, "货币资金：9月30日 49,926；12月31日 51,690")),
    ("有息 负债", (SHEET, "租赁负债：9月30日 5,759；12月31日 5,896"),
     ("财务资源", "计息借贷：9月30日 8,300；12月31日 6,100")),
    ("总资产", ("Balance Sheets", "Total current assets〔流动资产合计〕：10月25日 221,994；1月25日 125,605"),
     ("Balance Sheets", "Total assets〔资产合计〕：10月25日 301,994；1月25日 206,803")),
    # 坏账提了多少、这一期变了多少，都不是还有多少。
    ("库存", ("存货拨备", "累计计提的存货拨备为1.7亿元人民币，较去年末增加，主要由于库存增加。"),
     (SHEET, "存货：9月30日 2,701；12月31日 2,693")),
    ("应收 账款", (SHEET, "应收账款坏账准备：9月30日 (970)；12月31日 (870)"),
     (SHEET, "应收账款（扣除坏账准备）：9月30日 43,556；12月31日 35,554")),
    ("现金 储备", ("流动资金", "期初现金及现金等价物：止三个月 104,716\n现金及现金等价物汇兑亏损：止三个月 (499)"),
     (SHEET, "现金及现金等价物：9月30日 104,143；12月31日 106,220")),
    ("存货", ("Consolidated Statements of Cash Flows", "Inventories〔存货〕：2026年 (13,501)；2025年 (2,911)"),
     ("Consolidated Balance Sheets", "Inventories〔存货〕：9月30日 47,810；12月31日 38,325")),
    # 现金的一样，和加上存款、投资的一共有多少。
    ("现金", (SHEET, "现金及现金等价物：9月30日 31,022；12月31日 24,832"),
     ("财务摘要", "经调整利润为人民币45亿元。截至2026年9月30日，现金及投资总额为人民币2,766亿元。")),
    ("现金", (SHEET, "现金及现金等价物：9月30日 31,022；12月31日 24,832"),
     ("流动资金", "本集团的长期银行定期存款、受限资金、现金及银行结余总额为人民币265亿元，较去年末增加19%。")),
    ("现金", ("Balance Sheets", "Cash and cash equivalents：2026年9月30日 125,518；2025年12月31日 108,901"),
     ("Highlights", "Cash, cash equivalents and short-term investments were RMB455.4 billion as of September 30.")),
    ("现金", ("Balance Sheets", "Cash and cash equivalents：2026年 $29,089；2025年 $10,605"),
     ("Liquidity", "Cash, cash equivalents, and marketable debt securities：2026年 $53,512；2025年 $49,670")),
    ("现金", ("Balance Sheets", "Cash and cash equivalents：2026年 $17,853；2025年 $16,513"),
     ("Overview", "We ended the quarter with $45.4 billion in cash and cash equivalents and short-term investments.")),
    ("现金", ("Financing", "We funded the repurchase through our existing cash and cash equivalents, short-term "
             "investments and a $6.5 billion term loan."),
     ("Liquidity", "Total cash and short-term investments：2026年 $54,005；2025年 $37,416")),
    # 动了多少、赚了多少、只是其中一截的，都不是还有多少。
    ("现金", ("现金流", "3、现金及现金等价物净增加额同比增加380%，主要系投资活动产生的现金流量净额增加所致。"),
     (SHEET, "货币资金：2025年12月31日 85,247；2024年12月31日 140,410")),
    ("现金", ("流动资金", "于2025年，现金及现金等值项目的理财产品回报为人民币18亿元，较2024年下降6%，主要受降息影响。"),
     (SHEET, "现金及现金等值项目：2025年12月31日 46,268；2024年12月31日 54,995")),
    ("现金", ("Liquidity", "Cash, cash equivalents and short-term investments decreased $841 million in the period."),
     ("Liquidity", "Cash, cash equivalents and short-term investments：2026年 $8,226；2025年 $9,067")),
    ("合同负债", (SHEET, "Deferred revenue：2026年 $1,780；2025年 $1,776"),
     ("Revenue", "Deferred revenue increased $4 million from $1,776 million as of December 31 to $1,780 million.")),
    ("现金", ("Liquidity", "The decrease in cash and cash equivalents was primarily due to $7.8 billion in buybacks."),
     (SHEET, "Cash and cash equivalents：2026年 $4,636；2025年 $5,520")),
    ("现金", ("Liquidity", "Cash and cash equivalents of $3.9 billion may not be freely transferable to the U.S."),
     ("Liquidity", "Cash and cash equivalents were $10.7 billion and $9.0 billion at the end of the year.")),
    ("净资产", (SHEET, "流动资产净值：6月30日 29,529；12月31日 26,298"),
     (SHEET, "资产净值：6月30日 79,447；12月31日 72,405")),
    ("净资产", (SHEET, "少数股东权益：6月30日 365；12月31日 293"),
     (SHEET, "所有者权益合计：6月30日 14,614；12月31日 17,320")),
    ("少数股东 权益", ("非经常性损益项目", "少数股东权益影响额（税后）：本期 1,459；上年同期 -5,143"),
     (SHEET, "少数股东权益：6月30日 365；12月31日 293")),
    # 手里的订单一共多少，不是其中哪一笔；报告的格式里留的空，公司没填的不算。
    ("在手 订单", ("Backlog", "Our revenue backlog as of June 30, 2026 included $9.5 billion from one venture."),
     ("Backlog", "As of June 30, 2026, we had $321.4 billion of remaining performance obligations, mostly in Cloud.")),
    ("积压 订单", ("营业收入", "本报告期末已签订合同、但尚未履行完毕的履约义务所对应的收入金额为0.00元。"),
     ("营业收入", "本报告期末已签订合同、但尚未履行完毕的履约义务所对应的收入金额为1,441,471元。")),
    # 周转要几天：报了几天的，不是怎么算的、给几天账期。
    ("存货 周转天数", ("附注", "平均存货周转期（天）乃按存货之平均结余除以销售成本再乘以期内总天数计算。"),
     ("财务比率", "平均存货周转期（天）：2026年 65；2025年 61")),
    ("应付 账款", ("应付贸易款项", "应付贸易款项之正常信贷期一般介乎30至60天，账面价值与公允价值相若。"),
     (SHEET, "应付贸易款项：6月30日 1,900；12月31日 1,901")),
])
def test_what_is_held_goes_by_many_names_and_is_not_what_moved(words, other, it):
    """应收、应付、存货、现金、资产、负债，周转要几天。"""
    assert pick(words, other, it)[0] == 1
    assert pick(words, it, other)[0] == 0


INCOME = "简明合并损益表"


@pytest.mark.parametrize(("words", "other", "it"), [
    # 每股赚多少。计算它用的股数不是它；小标题写着它的，数在下面两行。
    ("每股收益", (INCOME, "其他收益：2026年 2,185；2025年 1,902"), (INCOME, "每股基本盈利：2026年 1.65；2025年 1.44")),
    ("每股收益", ("每股盈利", "计算每股摊薄盈利时用作分母的普通股加权平均数（百万股）：2026年 4,295；2025年 4,405"),
     (INCOME, "每股基本（亏损）╱盈利：2026年 (0.22)；2025年 1.04")),
    ("EPS", (INCOME, "期内溢利：2026年 1,902；2025年 1,650"),
     (INCOME, "每股盈利（每股人民币元）：\n－基本：2026年 3.42；2025年 2.53")),
    ("EPS", ("Statements of Income", "Shares used in computation of earnings per share：2026年 10,304；2025年 10,473"),
     ("Statements of Income", "Basic earnings per share：2026年 $1.92；2025年 $1.98")),
    ("每股收益", ("非公认会计准则", "每股美国存托股摊薄收益不应单独看待，投资者应参阅下表。"),
     ("财务摘要", "归属本公司的净利润为人民币14亿元，每股美国存托股摊薄收益为人民币4.35元（0.65美元）。")),
    # 占收入的几成：写着这个的，先于只有金额的；占的是费用的几成，不算。
    ("研发费用率", ("研发开支", "研发开支由去年同期的人民币43亿元增加19%至人民币51亿元，主要由于员工薪酬增加。"),
     ("研发开支", "研发开支为人民币51亿元，占总收入的10.2%，去年同期为9.8%，主要由于员工薪酬增加。")),
    ("研发费用率", ("合并利润表", "研发费用：2025年 18,516；2024年 15,067"),
     ("4、研发投入", "研发投入金额：2025年 63,441\n研发投入占营业收入比例：2025年 7.89%；2024年 6.97%")),
    ("管理费用占收入比例", (INCOME, "行政开支：2026年 (1,566)；2025年 (688)"),
     ("同比比较", "行政开支：2026年 (1,566)；2026年 % (5.0)；2025年 (688)；2025年 % (1.9)")),
    ("研发费用率", ("Expenses", "Research and development：2026年 $10,887；2025年 $8,268；变动% 32%"),
     ("Expenses", "Research and development：2026年 $10,887；2025年 $8,268\nAs a % of sales：2026年 8%；2025年 7%")),
    ("销售费用率", ("销售费用的构成", "形象宣传费：2025年 金额 1,505；2025年 占销售费用比重 19.73%"),
     ("3、费用", "销售费用：2025年 7,628；2024年 10,692；同比增减 -28.65%")),
    # 去掉一笔再算的，是另一个数。
    ("管理费用", ("营业费用", "撇除此项拨备的影响，管理费用较第二季度减少6.3%，主要由于营销费用减少。"),
     ("营业费用", "2026年第三季度的管理费用为人民币44.1亿元，较2025年第三季度增长5.5%。")),
    # 负债比率各家算法不一样，写明了怎么算的先摆。
    ("资产负债率", ("财务概况", "负债比率：2026年 （百分比） 18.2；2025年 （百分比） 20.3；变幅 （百分点） ▼2.1"),
     ("流动性及财务资源", "本集团于2026年6月30日之负债比率为18.2%（上年末：18.7%），为借贷总额对资产总值的比率。")),
    # 交了多少税，不是一次性损益里的税、递延的税。
    ("所得税", ("非经常性损益项目和金额", "减：所得税影响额：本期金额 31,073"),
     ("合并利润表", "减：所得税费用：2026年前三季度 2,230,051；2025年前三季度 2,250,463")),
    ("所得税", ("合并资产负债表", "递延所得税资产：2026年9月30日 6,751；2025年12月31日 6,602"),
     (INCOME, "所得税开支：2026年 (2,850)；2025年 (2,411)")),
    ("所得税", ("利润表", "Discontinued operations, net of income taxes：2026 —；2025 32"),
     ("Income Taxes", "Income tax (benefit) expense：2026 $(4,214)；2025 $7,122")),
    # 银行借钱的一种办法也叫回购，抵税的不是花了多少。
    ("回购", (SHEET, "卖出回购金融资产款：9月30日 57,635；12月31日 95,410"),
     ("股份回购", "公司以集中竞价方式累计回购股份180万股。")),
    ("回购", ("流动性覆盖率", "抵（质）押借贷（包括逆回购和借入证券）：折算前数值 57,635；折算后数值 95,410"),
     ("股份回购", "公司以集中竞价方式累计回购股份180万股。")),
    ("研发 费用", ("Income Taxes", "U.S. research and development credits：2026 (0.9)；2025 (1.1)"),
     (INCOME, "Research and development〔研发费用〕：2026 $10,207；2025 $9,042")),
    # 给员工发股票记了多少钱，不是回购的股票占计划的几成。
    ("股权 激励", ("股份回购", "已回购数量占股权激励计划所涉及的标的股票的比例（%）：2026年 101.68"),
     ("其他财务资料", "按权益结算的股份酬金：2026年 5,454；2025年 5,596")),
    ("不良率", ("公司贷款", "公司贷款余额较上年末增长9.27%，公司贷款不良率0.73%，较上年末下降0.11个百分点。"),
     ("总体情况", "不良贷款余额700.68亿元；不良贷款率0.94%，与上年末持平。")),
    # 写的是简称。
    ("ROE", ("主要财务指标", "基本每股收益：2026年 1.64；2025年 1.39"),
     ("主要财务指标", "加权平均净资产收益率：2026年 8.72%；2025年 8.26%")),
    ("capex", ("合并现金流量表", "投资支付的现金：2026年 7,425；2025年 6,578"),
     ("合并现金流量表", "购建固定资产、无形资产和其他长期资产支付的现金：2026年 87,379；2025年 114,933")),
    ("GMV", ("电商", "电商业务的收入同比增长12%至人民币45亿元。"),
     ("经营摘要", "总交易额为人民币7,697亿元，同比增加4.5%。")),
    # 扣非、经调整的，和净利润不是一个数。
    ("扣非", ("主要会计数据", "归属于上市公司股东的净利润：2026年 23,313；2025年 21,087"),
     ("主要会计数据", "归属于上市公司股东的扣除非经常性损益的净利润：2026年 21,012；2025年 19,406")),
    ("经调整 净利润", ("财务摘要", "净利润由去年同期的人民币123亿元减少63%至人民币45亿元。"),
     ("经调整净利润", "经调整净利润由去年同期的人民币113亿元减少56.8%至人民币49亿元。")),
    ("税率", ("所得税", "向境外股东派发的股息，预扣税按10%计算，由附属公司代扣代缴。"),
     ("所得税开支", "本集团的实际税率为25.8%，去年同期为33.3%。")),
    ("派息率", ("股息", "董事会建议派发末期股息每股人民币0.99元，合计约人民币111亿元。"),
     ("利润分配预案", "现金分红金额占合并报表中归属于上市公司普通股股东的净利润的比率（%）：42.56")),
])
def test_other_figures_go_by_many_names_too(words, other, it):
    """每股收益、费用率、净资产收益率、扣非净利润，还有读者写的简称。"""
    assert pick(words, other, it)[0] == 1
    assert pick(words, it, other)[0] == 0


CASH = "合并现金流量表"
PLAN = "公司治理 › 本报告期利润分配及资本公积金转增股本情况"
LIQUIDITY = "Liquidity and Capital Resources"


@pytest.mark.parametrize(("words", "other", "it"), [
    # 应收的、收到的、子公司分给别人的，都不是它分给自己股东的。
    ("分红", ("合并资产负债表", "应收股利：2026年9月30日 5,120；2025年12月31日 4,870\n存货：2026年9月30日 88"),
     (PLAN, "每10股送红股数（股）：0\n每10股派息数（元）（含税）：6.20\n现金分红金额（元）（含税）：712,340,000")),
    ("分红", (CASH, "分配股利、利润或偿付利息支付的现金：2026年 3,318\n其中：子公司支付给少数股东的股利：2026年 27"),
     ("股息", "董事会不建议派发截至2026年6月30日止六个月的中期股息。")),
    ("股息", (CASH, "已收联营公司股息：2026年 418；2025年 377\n已付附属公司非控股股东股息：2026年 (62)；2025年 (55)"),
     (CASH, "已付本公司股东股息：2026年 (2,140)；2025年 (1,980)")),
    ("分红", ("Other Income", "Dividend income of $47 million from our investments increased from $39 million."),
     (LIQUIDITY, "In May 2026, our Board of Directors declared a cash dividend〔股息、分红〕 of $0.31 per share.")),
    ("分红", ("Equity", "We declared a dividend of $14.25 per share on our Series B convertible preferred stock."),
     ("Equity", "We declared a dividend of $0.17 per share on our Class A common stock.")),
    ("分红", ("Taxation", "Dividends paid by our subsidiaries to overseas shareholders are subject to a 10% tax."),
     (LIQUIDITY, "Dividends paid〔派发股息〕：2026年 (1,214)；2025年 (1,102)")),
    # 一串原因里带到的，一项规定，三年累计的。
    ("分红", ("现金", "截至2026年9月30日止六个月减少128亿元，主要是由于资本开支91亿元，股息支付的现金支出46亿元。"),
     ("股息", "董事会已批准派发2026财年的年度股息，每股普通股0.24美元，总额约为6亿美元。")),
    ("分红", (PLAN, "分红标准和比例是否明确和清晰：现金分红政策的专项说明 是"),
     (PLAN, "最近三个会计年度累计现金分红金额（含税）(1)：1,911,000,000")),
    # 每股派几元的，先于只说一共派了多少的。
    ("现金分红", ("业务回顾", "全年累计现金分红约人民币38.6亿元，同比增长12%，分红总额创历史新高。"),
     ("股息", "本公司股东批准就截至2025年12月31日止年度派发末期股息每股港币0.86元。")),
    ("每股派息", (CASH, "Payments of dividends：2026年 (1,214)；2025年 (1,102)"),
     ("Dividends〔股息〕", "June 9, 2026：Record Date August 13, 2026；Dividend Per Share $0.22；金额 $604")),
])
def test_dividends_are_what_its_own_shareholders_are_paid(words, other, it):
    assert pick(words, other, it)[0] == 1
    assert pick(words, it, other)[0] == 0


def test_a_dividend_told_without_a_figure_per_share_leaves_the_earlier_filings_to_be_read():
    """没派的、只说一共派了多少的，不到 TOLD：再往前几份找报了每股派几元的。港股的季报只在附注里讲，照样算讲清楚了。"""
    def score(heading, body):
        return telling([{"ord": 0, "heading": heading, "body": body}], named([(1.0, ["分红"])], "分红")).score

    noted = "建议派发截至2025年12月31日止年度的末期股息每股1.90港元，已于2026年7月派付。"
    assert score("财务资料附注 › 7 股息", noted) > TOLD
    assert score("股息", "本公司并无派付或宣派任何股息。") < TOLD
    assert score(CASH, "已付本公司股东股息：2026年 (2,140)；2025年 (1,980)") < TOLD
    assert score(PLAN, "每10股派息数（元）（含税）：否 0") < TOLD


def test_what_only_mentions_dividends_is_not_shown():
    assert pick("分红", ("合并资产负债表", "应付股利：2026年9月30日 5,120；2025年12月31日 4,870")) is None
    assert pick("分红", ("Taxation", "The region does not levy a withholding tax on dividends.")) is None
    assert pick("分红", (LIQUIDITY, "We may issue debt, repurchase stock, pay dividends or make acquisitions.")) is None


def test_the_latest_of_several_dividends_comes_first():
    said = (
        "董事会批准了2026年第三季度股利，为每股0.045美元（每股美国存托股0.225美元），将支付给2026年12月2日登记在册的股东。\n"
        "2026年第二季度股利为每股0.041美元，已经支付。")
    assert pick("分红", ("季度股利", said))[1].startswith("董事会批准了2026年第三季度股利")


def test_dividends_received_or_owed_and_the_payout_ratio_are_other_figures():
    for asked in ("股息收入", "应收股利", "分红率", "现金分红比例"):
        (_said, names), = metric.asked(asked)
        assert names[0] == asked and "派息" not in names
        # 派息率没写的，另找派了多少；别的不换。
        assert bool(payout.instead([(1.0, names)])) == (asked in ("分红率", "现金分红比例"))
    assert pick("应收股利", (CASH, "取得投资收益收到的现金：2026年 31"), (
        "合并资产负债表", "应收股利：2026年9月30日 5,120；2025年12月31日 4,870"))[0] == 1


def test_daily_users_are_neither_a_day_of_the_month_nor_other_things_active_daily():
    shops = "截至2026年9月30日活跃门店数量为57,545家，较上年同期下降2.5%。"
    shows = "截至2026年9月，日均活跃短剧数量较2026年1月增长超350%。"
    assert pick("日活", ("经营摘要", shops), ("经营摘要", shows)) is None
    assert pick("日活", ("经营摘要", shops), ("经营摘要", "日均活跃用户达123.5百万，同比增加5%。"))[0] == 1


def test_a_change_in_turnover_days_is_told_with_its_reason():
    sheet = (SHEET, "应收账款：9月30日 31,022；12月31日 24,832")
    told = "应收账款及票据周转天数为47.5天，较2025年年末上升3.9天，主要系渠道拓展带来的结构性变化所致。"
    assert pick("应收 账款 周转天数", sheet, ("营运资金", told)) == (1, told)
    assert pick("存货 周转天数", sheet, ("营运资金", told)) is None


def test_an_affected_figure_is_told_with_its_reason_and_a_row_by_its_own_name():
    table = ("净利息收入", "（人民币百万元）\n净利息收益率：7-9月 1.82；4-6月 1.82")
    said = "2026年1-9月，本集团净利差1.76%，净利息收益率1.82%，同比分别下降1和5个基点；7-9月环比持平。"
    assert pick("净息差", table, ("净利息收入", said + "受市场利率下调影响，贷款收益率有所下降。"))[0] == 1
    # 标题「合并资产负债表」里也有「负债」。
    sheet = "合同资产：期末余额 344；期初余额 399\n合同负债：期末余额 779；期初余额 1,520"
    assert pick("合同 负债", ("合并资产负债表", sheet)) == (0, "合同负债：期末余额 779；期初余额 1,520")


OWED = "财务报表 › 资产负债表"


@pytest.mark.parametrize(("other", "it"), [
    # 美股的资产负债表不写「有息负债」，写短期、长期各欠多少；配上的中文不能让它前面的英文被当成是谁的。
    (("Liquidity", "We may issue commercial paper or other debt securities depending on general corporate needs."),
     (OWED, "Total current liabilities〔流动负债合计〕：2026年 512；2025年 498\n"
            "Long-term debt〔长期债务〕：2026年 809；2025年 587")),
    (("Capital Resources", "Borrowings〔借款〕 under this credit facility bear interest at a variable rate."),
     (OWED, "Current portion of borrowings〔短期债务〕：2026年 73；2025年 67\n"
            "Borrowings〔借款〕：2026年 371；2025年 353")),
    # 子公司向集团借的，不是整个公司欠的。
    (("Building products",
      "Borrowings from affiliates were $2.4 billion at the end of 2025, an increase of $0.6 billion."),
     (OWED, "Notes payable and other borrowings〔票据和其他借款〕：2026年 451；2025年 442")),
    # 写了总数的先给总数。
    ((OWED, "Short-term debt〔短期债务〕：2026年 25；2025年 —\nLong-term debt〔长期债务〕：2026年 148；2025年 151"),
     ("Liquidity", "Total debt：2026年 $173；2025年 $151")),
    # 港股的公告写成「短期债务」「长期债务」。
    (("流动性", "本公司或会不时发行债务证券。"),
     ("未经审计简明合并资产负债表", "短期债务：2026年9月30日 72；2025年12月31日 80\n应付款项：2026年9月30日 1,975")),
])
def test_what_is_owed_is_read_from_the_balance_sheet(other, it):
    assert pick("有息负债", other, it)[0] == 1
    assert pick("有息负债", it, other)[0] == 0


def test_how_well_it_is_told():
    """附注里有这几个字的，不到 TOLD：再看看前一份讲没讲。"""
    words = named([(1.0, ["回购"])])
    booked = {"heading": "附注 › 4 股本", "body": "回购及注销：2026年 957；2025年 443"}
    bought = {"heading": "股份回购", "body": "回购股份的总额为12亿元，比上一年增加18%。"}
    assert telling([booked], words)[2] < TOLD <= telling([bought], words)[2]


def test_a_footnote_is_neither_chosen_nor_carried():
    lines = ["4 汽车门店包括交付中心。", "汽车收入为人民币227亿元。", "5 数据来自乘用车协会。"]
    assert [footnote(line) for line in lines] == [True, False, True]
    assert footnote("附注：") and footnote("⁽¹⁾ 2026年宣派的股息。")
    assert not footnote("4. 汽车业务") and not footnote("5 汽车：2026年 3")
    # 也这么起头，讲的是为什么变了、变了多少。
    assert not footnote("注1：因市场需求偏弱，公司产品销量减少，本报告期收入同比下降。")
    assert not footnote("(2) 上半年毛利率为 26.8%，较去年同期上升 0.4 个百分点。")
    assert footnote("(2) 同比变动按可比口径计算。")
    groups = [(1.0, ["汽车"])]
    assert excerpt(lines, groups).text.startswith("4 汽车门店")
    assert excerpt(lines, groups, skip=footnote).text == "汽车收入为人民币227亿元。"


NOTE = ("变动的情况及原因", "注1：因市场需求偏弱，公司产品销量减少，本报告期收入同比下降。")
ROW = ("主要财务数据", "营业收入（元）：本报告期 8,173,950,411；本报告期比上年同期增减 -52.66%")


def test_why_is_answered_by_the_reason_and_not_by_a_figure():
    assert pick("收入", ROW, NOTE, why=True) == (1, NOTE[1])
    assert pick("收入", ROW, NOTE)[0] == 0
    told = telling([{"heading": heading, "body": body} for heading, body in (ROW, NOTE)], [(1.0, ["收入"])], why=True)
    assert told.explained and told.score >= TOLD  # 这一份讲清楚了，不用往前几份找
    # 没写原因的，照样给那一行数。「抵销」是科目，运费为什么降里提到一句海外收入也不是在讲它。
    parts = ("分部信息", "营业收入：商品销售 4,367；物业 664；分部间抵销 -275；合计 5,307")
    assert pick("收入", ROW, parts, why=True)[0] == 0
    freight = ("开支", "运输开支由去年上半年的人民币677百万元下降4.8%至645百万元，主要因为海外收入下降。")
    abroad = ("按地区划分的收入", "海外收入由去年上半年的人民币30亿元下降至人民币25亿元。")
    assert pick("海外 收入", freight, abroad, why=True)[0] == 1
    # 全公司的那一句没说为什么，就从最像在讲它的、讲了原因的那一块业务看起。
    whole = ("毛利率", "毛利率由去年第三季度的22.9%下降至今年第三季度的20.2%。下表载列各分部的毛利率。")
    phones = ("毛利率", "手机毛利率由去年第三季度的11.1%下降至今年第三季度的9.2%，主要是由于零部件涨价。")
    # 海外收入只是存货多了的原因：讲的是存货，海外收入为什么变没有答上。
    stock = "存货由去年底的人民币 15 亿元增加至人民币 23 亿元。主要由于海外收入占比提升，且运输时间长，我们多备了货。"
    told = telling([{"heading": "存货", "body": stock}], [(1.0, ["海外"]), (1.0, ["收入"])], why=True)
    assert not told.explained and telling([{"heading": "存货", "body": stock}], [(1.0, ["存货"])], why=True).explained
    grew = "受海外市场拓展带动，海外收入同比增长 31%。"
    assert telling([{"heading": "", "body": grew}], [(1.0, ["海外"]), (1.0, ["收入"])], why=True).explained
    assert pick("毛利率", whole, phones, why=True)[0] == 1 and pick("毛利率", whole, phones)[0] == 0


def test_the_reason_is_read_out_of_the_ways_filings_put_it():
    dull = ("业务回顾", "存货为人民币23亿元，较去年同期增加。")
    for said in ("存货随门店增加而相应增加至人民币23亿元。", "存货同比增加，新店备货使得期末余额达到人民币23亿元。",
                 "渠道调整带来了存货的优化，期末为人民币23亿元。", "存货增加的主要原因如下。原料涨价前多备了货。"):
        assert pick("存货", dull, ("业务回顾", said), why=True)[0] == 1, said
    for said in ("因地制宜地管理存货，期末为人民币23亿元。", "基于上述原因，存货为人民币23亿元。"):
        assert pick("存货", dull, ("业务回顾", said), why=True)[0] == 0, said


@pytest.mark.parametrize(("said", "why"), [
    ("收入增长主要源于新开的门店", True), ("利润上升，源自降本", True), ("存货上升主因旺季前备货", True),
    ("增长有赖于新品", True),
    ("费用下降主要来自关店", True), ("这款雨伞源于一次比赛", False), ("业绩变动的原因详见附注", False),
    ("The increase was attributable to new stores", True), ("Sales were adversely affected by the weather", True),
    ("The decrease came from fewer visits", True), ("Net income attributable to Umbrella Example fell 2%", False),
    ("Net income〔净利润〕 attributable to shareholders was $8 million", False),
])
def test_the_words_a_reason_is_told_in(said, why):
    """「attributable to」在净利润后面说的是归谁。"""
    assert (CAUSE.search(said) is not None) is why


@pytest.mark.parametrize(("word", "direction"), [
    ("下滑", True), ("上升", True), ("提升原因", True), ("变化", True), ("放缓", True), ("涨", True),
    ("增值", False), ("提取", False), ("变现", False), ("上市", False), ("原材料", False), ("", False),
])
def test_which_way_it_moved(word, direction):
    assert turned(word) is direction


def test_which_way_it_moved_is_not_something_to_look_for():
    """读者写「下滑」，财报写「减少」。只问了「为什么涨」的，也只有这个词能找。"""
    sales, fell = (1.0, ["收入"]), (2.0, ["下滑"])
    assert about([sales, fell]) == [sales] and about([fell]) == [fell]


def test_a_passage_is_searched_in_the_words_it_uses():
    asked = [(1.0, ["库存"])]
    assert written(asked, "渠道库存健康，存货增加。") == asked
    assert "存货" in written(asked, "期末存货为人民币23亿元。")[0][1]
    assert "inventor" in written(asked, "In the quarter the inventories fell, and the stores reopened.")[0][1]


def test_the_reporting_period_of_an_annual_report_is_the_year():
    year = ("关于净息差", "报告期内，净息差为1.87%，同比下降11个基点；第四季度，净息差为1.86%。")
    quarter = ("净利息收入", "第四季度净息差为1.86%，同比下降9个基点。")
    assert pick("净息差", quarter, year, longer=True)[0] == 1


def test_notes_go_last_unless_they_are_what_is_asked():
    tested = ("商誉", "预测期的利润率为 4%，按历史经验确定。")
    assert pick("利润率", tested, ("业务回顾", "利润率为 3%，保持平稳。"))[0] == 1
    risk, passing = ("可能面对的风险", "汇率风险：海外收入以美元结算。"), ("业务回顾", "汇率风险可控，海外收入增长。")
    assert pick("汇率 风险", risk, passing)[0] == 0


def test_what_the_market_did_is_not_what_the_company_did():
    market = ("市场回顾", "海外消费需求持续受压，部分品牌的增长放缓至3%。")
    own = ("业务回顾", "在海外，我们与当地零售商合作开设门店。")
    assert pick("海外", market, own)[0] == 1


def test_the_row_that_was_asked_for_stands_out():
    """「应收账款」：旁边带着几行，问的那一行标出来。"""
    lines = ["（人民币元）", "货币资金：期末 90；期初 80", "应收账款：期末 30；期初 20", "存货：期末 60；期初 50"]
    every = readable.units(lines)
    table = readable.filed(readable.show(lines, every[1], every[-1]))
    asked, stock = (1.0, ("应收账款", "trade receivables")), (1.0, ("存货",))
    assert answered(table, [asked], lines[2]).key == lines[2]
    assert ["".join(text for text, _look in line) for line in answered(table, [asked]).lines] == lines
    # 没有先认出是哪一行的，看项目名。「存货周转」的，只写着「存货」的那一行不算。
    assert answered(table, [asked]).key == lines[2]
    assert answered(table, [stock, (1.0, ("周转",))]).key == ""
    # 一行太长的，找的时候只认了前半截。
    assert answered(table, [asked], "应收账款：期末 30；").key == lines[2]
    # 只摆着那一行的、一起问的几样各在各的行的、一样也没写到的、不是表格里一行的，不标。
    alone = readable.filed(readable.show(lines, every[2], every[2]))
    assert answered(alone, [asked], lines[2]).key == ""
    assert answered(table, [asked, stock], lines[2]).key == ""
    assert answered(table, [asked, stock]).key == ""
    assert answered(table, [(1.0, ("商誉",))]).key == ""
    assert answered(table, [asked], "应收账款多了三成。").key == ""
    # 碰巧画到别的行的去掉：问的是「经营利润」。
    lines = ["营业收入：本期 90", "持续经营净利润：本期 9", "经营利润：本期 12"]
    every = readable.units(lines)
    wrong = readable.filed(readable.show(lines, every[0], every[1], (1, 0, 7)))
    assert wrong.key == "持续经营净利润" and answered(wrong, [(1.0, ("经营利润",))]).key == ""


@pytest.mark.parametrize(("word", "right", "wrong"), [
    ("净资产", "归属于母公司所有者权益合计", "加权平均净资产收益率"),
    ("经营现金流", "经营活动产生的现金流量净额", "经营活动现金流入小计"),
    ("经营现金流", "经营活动现金流入净额", "经营活动现金流出小计"),
    ("净资产", "归属于上市公司股东的净资产（元）", "取得投资时应享有被投资单位可辨认净资产公允价值产生的收益"),
    ("应收账款", "应收账款净额⁽¹⁾", "其他（主要包括政府补助、单独进行减值测试的应收账款减值准备转回等）"),
    ("存货", "Inventories〔存货〕", "Proceeds from sale of investments〔出售投资〕"),
    ("广告", "平台及广告服务收入", "商品收入"),
])
def test_a_row_that_only_mentions_the_word_does_not_stand_out(word, right, wrong):
    def table(*labels):
        lines = [f"{label}：期末 {at}5；期初 {at}4" for at, label in enumerate(labels, 1)]
        every = readable.units(lines)
        return readable.filed(readable.show(lines, every[0], every[-1])), lines

    asked = named([(1.0, [word])], word)
    both, lines = table(wrong, right)
    assert answered(both, asked).key == lines[1]
    other, _lines = table(wrong, "合计")
    assert answered(other, asked).key == ""


def test_what_shops_took_in_is_told_in_words():
    """港股一三季度的公告：流水写成「零售金额」，涨跌只说是几位数。"""
    said = "2026年第三季度，橙子牌产品之零售金额与2025年同期相比录得中单位数的负增长。"
    note = "零售金额是按零售价值算的，不包括批发给别人的。"
    assert pick("流水", ("最新营运表现", note), ("最新营运表现", said)) == (1, said)


def test_revenue_goes_by_another_name_in_some_filings():
    """有的公司利润表上收入叫「收益」，别家写的「收益」是投资赚的。"""
    ours = ("综合损益表", "（人民币千元）\n收益：2026年 29,718,000；2025年 25,622,000\n其他收益：2026年 900")
    told = "报告期内茶饮料业务录得收益人民币13,122百万元，较上年同期增长30.1%，占总收益的44.2%。"
    notes = ("财务资料附注 › 经营分部", "分部收入包括茶饮料产品分部。")
    assert pick("茶饮料 收入", ours, notes, ("茶饮料产品", told)) == (2, told)
    theirs = ("综合损益表", "（人民币千元）\n收入：2026年 29,718,000；2025年 25,622,000")
    assert pick("茶饮料 收入", theirs, notes, ("茶饮料产品", "茶饮料合营公司的投资录得收益人民币3百万元。"))[0] == 1
    # 一季的公告上没有利润表，写的是「整体收益」。
    news = "2026年第三季度整体收益（未经审核）同比下降45%-50%，其中中国收益同比下降25%-30%。"
    assert pick("收入", ("最新业务状况", "本公告由本公司自愿作出。"), ("最新业务状况", news)) == (1, news)
    assert pick("中国 收入", ("最新业务状况", news)) == (0, news)


def test_the_cell_that_was_asked_for():
    """「直销：营业收入 520 亿元」，问直销收入的就是这一格，不是标题写着「收入」、讲直销成本的那一句。"""
    row = "直销：营业收入 5,200,668；营业成本 367,718"
    table = ("主要财务数据 › 销售情况", f"（人民币万元）\n{row}\n批发代理：营业收入 3,869,657；营业成本 9,999")
    cost = ("收入和成本分析", "直销营业成本增长主要是直销销量增加及生产成本上涨。")
    assert pick("直销 收入", cost, table) == (1, row)


def test_the_word_the_reader_used_comes_before_another_name_for_it():
    """问销量的，先摆写着销量的那一句；问卖了多少辆的（交付量），只写了销量的公司也找得到。"""
    sold = "公司全年实现新能源汽车销量47.23万辆，同比增长10.63%。"
    handed = "问界交付量（万辆）：2025年 42.6；2024年 38.7"
    assert pick("销量", ("经营情况", handed), ("经营情况", sold)) == (1, sold)
    assert pick("交付量", ("经营情况", sold)) == (0, sold)


def test_advertising_is_not_the_depositary_shares():
    shares = "Diluted earnings per ADS were RMB20.04, compared with the RMB19.70 per ADS in the same quarter of 2025."
    ads = "The revenue from advertising services was RMB59.8 billion, an increase of 12% from the prior year."
    assert pick("广告", ("the results", shares), ("the results", ads)) == (1, ads)
    assert pick("广告", ("the results", shares)) is None


def test_a_loss_is_the_profit_of_a_year_that_went_badly():
    said = "Operating loss was $1.9 billion in the quarter, compared to $2.3 billion in 2025, driven by the charges."
    later = ("the outlook", "The foundry will grow in the future.")
    assert pick("代工 利润", ("Segments › Foundry › Operating Loss Summary", said), later) == (0, said)
    narrower = "外卖业务的经营亏损同比收窄至人民币13亿元。"
    assert pick("外卖 利润", ("业务回顾", narrower)) == (0, narrower)


def test_a_column_that_is_what_was_asked_for():
    """「电池系统：产能 52」，产能写在列名上。「按产品 系列酒」也是；「产能利用率」是另一样。"""
    talk = ("业务回顾", "预付款项增加，主要由于公司扩大产能。")
    cells = "电池系统（GWh）：产能 52；在建产能 76；产能利用率 94.8%；产量 49"
    assert pick("产能", talk, ("产销情况", cells)) == (1, cells)
    used = {"heading": "产销情况", "body": "电池系统（GWh）：产能利用率 94.8%；产量 49"}
    assert telling([used], named([(1.0, ["产能"])])).score < TOLD
    sold = "主营业务收入：按产品 高度酒 1,129,254；按产品 系列酒 179,685"
    assert pick("系列酒", ("经营情况", "高度酒、系列酒的产量保持稳定。"), ("销售情况", sold)) == (1, sold)


def test_saying_what_it_is_says_nothing_about_how_it_does():
    meant = "直销渠道指线下自营门店、线上平台等，批发渠道指经销商。"
    row = "直销：本期销售收入 84,543；上期销售收入 74,843"
    assert pick("直销", ("业务说明", meant), ("销售渠道", row)) == (1, row)
    listed_only = "• Comparable store sales"
    said = "Store revenue increased $195 million, primarily driven by a 6.2% increase in comparable store sales."
    assert pick("comparable", ("Overview", listed_only), ("Revenues", said)) == (1, said)


def test_how_much_it_rose_counts_wherever_it_is_in_the_sentence():
    generic = "Our comparable store sales were strong and margin was 12%."
    said = "Store revenue increased $195 million, primarily driven by a 6.2% increase in comparable store sales."
    assert pick("comparable", ("Overview", generic), ("Revenues", said)) == (1, said)


def test_the_latest_year_comes_first():
    """同一节里今年、去年的几个大客户各写一段，写法一样。"""
    last = "For fiscal year 2026, customers accounted for 12% of total revenue, primarily in the first segment."
    this = "For fiscal year 2027, customers accounted for 14% of total revenue, primarily in the first segment."
    assert pick("customers", ("Concentration", last), ("Concentration", this)) == (1, this)
    assert pick("customers", ("Concentration", last), ("Overview", this))[0] == 0  # 另一节讲的可能是另一回事


def test_the_companys_name_is_not_its_business():
    """「理想汽车首席财务官」说的不是汽车。"""
    officer = "理想汽车首席财务官补充道：“我们的毛利率依然取得环比改善，第三季度达到16.7%。”"
    ours = "2026年第三季度的汽车毛利率为15.3%，而2025年第三季度为15.5%。"
    assert pick("汽车 毛利率", ("寄语", officer)) is None
    assert pick("汽车 毛利率", ("寄语", officer), ("销售成本及毛利率", ours)) == (1, ours)


def test_amortised_cost_is_not_amortisation():
    held = "按摊销成本计量的金融负债：2026年 10,222；2025年 9,871"
    assert pick("摊销", ("资产负债表", held)) is None
    assert pick("摊销", ("资产负债表", held), ("现金流量表", "无形资产摊销：2026年 12；2025年 11"))[0] == 1


def test_a_note_that_says_how_much_is_good_enough():
    """谷歌的在手订单、Meta 的递延收入，最近一季只在附注里写了一句。说了是多少，就不用再往前找讲得更多的一份。"""
    def score(name: str, heading: str, body: str) -> float:
        return telling([{"heading": heading, "body": body}], named([(1.0, [name, *metric.names(name)])])).score

    backlog = "As of September 30, 2026, we had $567.7 billion of remaining performance obligations, mostly cloud."
    deferred = "Deferred revenue was $1.19 billion and $1.08 billion as of September 30, 2026 and December 31, 2025."
    assert score("在手订单", "Note 2. Revenues › Revenue Backlog", backlog) >= TOLD
    assert score("合同负债", "Note 2. Revenue", deferred) >= TOLD
    assert score("合同负债", "Note 2. Revenue", "Deferred revenue relates to advertising prepayments.") < TOLD


def test_fixed_assets_go_by_other_names():
    """港股写「物业、厂房及设备」，美股写 property and equipment。买设备花的钱、折旧、处置不是还有多少。"""
    sheet = ("资产负债表", "使用权资产：2026年 70；2025年 60\n物业、设备及软件（净值）：2026年 900；2025年 800")
    assert pick("固定资产", ("附注 › 折旧", "固定资产折旧：2026年 30；2025年 20"), sheet)[0] == 1
    in_english = ("资产负债表", "Property and equipment, net of accumulated depreciation of $5：2026年 900；2025年 800")
    spent = ("投资活动", "Total investments in parks, resorts and other property：2026年 (80)；2025年 (60)")
    assert pick("固定资产", spent, in_english)[0] == 1
    assert [name for name, _forms in metric.asked("固定资产")] == ["固定资产"]
    assert not metric.asked("固定资产折旧")


def test_a_row_of_units_between_the_name_and_the_numbers():
    """小米三季报：「每股盈利：」下面先是「（以每股人民币元列示）：」，再是「基本」「摊薄」两行。"""
    rows = "每股盈利：\n（以每股人民币元列示）：\n基本：2026年 0.15；2025年 0.47\n摊薄：2026年 0.15；2025年 0.46"
    found = telling([{"heading": "合并损益表", "body": rows}], named([(1.0, ["每股收益", *metric.names("每股收益")])]))
    assert found.score >= TOLD and found.near == "每股盈利："


def test_capital_expenditure_with_another_comma():
    """英特尔写「property, plant, and equipment」，原来当成只是其中一块的。"""
    asked = metric.Metric(metric.names("资本开支"))
    for label in ("Additions to property, plant, and equipment〔资本开支〕",
                  "Purchases of property, plant and equipment",
                  "Purchases related to property and equipment and intangible assets"):
        assert asked.row_off(label, ["2026年"], "现金流量表", "") == 0
    assert asked.row_off("Additions to property and equipment of Azure", ["2026年"], "现金流量表", "") == 1


def test_two_things_kept_in_two_rows_of_the_cash_flow_statement():
    """「折旧摊销」有的公司分两行记，挨着的两行都写到了；累计折旧是这些年一共折掉的，不算。"""
    def found(*rows: str):
        chunks = [{"heading": "现金流量表", "body": "\n".join(rows)}]
        return telling(chunks, named([(0.5, ["折旧"]), (0.5, ["摊销"])], "折旧摊销"))

    net = "Net income〔净利润〕：2026年 900；2025年 800"
    worn = "Depreciation〔折旧〕：2026年 66；2025年 57"
    spread = "Amortization of intangible assets〔无形资产摊销〕：2026年 80；2025年 87"
    both = found(net, worn, spread, "Other〔其他〕：2026年 1；2025年 2")
    assert both.near == worn
    assert found(worn, "The rest of the page is about leases.", spread).score < both.score  # 隔着话的不是一处
    piled = "Less: accumulated depreciation〔折旧〕 and amortization〔摊销〕：2026年 (700)；2025年 (600)"
    assert found(net, piled) is None or found(net, piled).score < both.score


@pytest.mark.parametrize(("text", "name", "it"), [
    ("Depreciation and amortization：2026年 66", "depreciation", True), ("固定资产折旧：2026年 66", "折旧", True),
    ("Accumulated depreciation：2026年 700", "depreciation", False), ("累计折旧：2026年 700", "折旧", False),
    ("减：累计折旧及摊销：2026年 700", "摊销", False),
    ("Less: accumulated depreciation〔折旧〕 and amortization：2026年 700", "amortization", False),
    ("Net of accumulated depreciation〔折旧〕 of $700", "折旧", False),
    ("Net of accumulated depreciation and amortization〔摊销〕 of $700", "摊销", False),
    ("Depreciation〔折旧〕 rose to $66", "折旧", True),
])
def test_what_has_piled_up_over_the_years_is_not_this_years(text, name, it):
    assert metric.is_it(text.casefold(), text.casefold().index(name), name) is it


@pytest.mark.parametrize(("text", "name", "it"), [
    ("毛利率降了。", "利率", False), ("存款利率降了。", "利率", True), ("客户端改版了。", "客户", False),
    ("大客户多了两家。", "客户", True),
])
def test_a_piece_of_another_word_is_not_the_word(text, name, it):
    """搜「苹果 利率」，摆出来的不能是讲毛利率的那一处。"""
    assert metric.is_it(text, text.index(name), name) is it


def test_revenue_of_the_whole_company_does_not_answer_for_one_business():
    """「广告收入」没有连着写的，拆开找「广告」「收入」：只说整个公司收入涨了多少、没提广告的那一句，不是答案。"""
    whole = ("Net sales increased $5.0 billion or 4.5% for the three months ended April 30, 2026, "
             "driven by growth in transactions and in the average ticket.")
    margin = ("The gross profit rate increased 29 basis points for the three months, driven by the mix and by growth "
              "in higher margin businesses, including advertising.")
    ours = "Advertising revenue increased 31% to $1.2 billion in the three months, driven by more sellers on the site."
    pages = [{"heading": "Results of Operations", "body": f"{whole}\n{margin}"}]
    asked = named([(1.0, ["广告收入"])])
    assert telling(pages, asked).score < TOLD
    told = telling([*pages, {"heading": "Results of Operations", "body": ours}], asked)
    assert told.at == 1 and told.score >= TOLD


WE_FLEW = "We flew in the holiday toys because the ships were late, and the two new lines are not running full yet."
WE_PAID = "我们从第三季度开始主动给供应商缩短了账期，还付了一部分预付款，帮他们扩产。"
MARY = "Mary Major (Example Bank): "


@pytest.mark.parametrize(("words", "question", "answer", "near"), [
    ("现金流", "三季度经营性现金流减少的原因？", f"您好，谢谢！\n{WE_PAID}",
     WE_PAID),
    ("毛利率", f"{MARY}Why did gross margin fall?", f"Thanks, Mary. This is Jane. Freight. {WE_FLEW}", WE_FLEW),
    ("ai", "AI 用在哪几样产品上？", WE_PAID, WE_PAID),
    ("毛利率", f"{MARY}Will gross margin recover?", f"Your question is an important one. {WE_FLEW}", WE_FLEW),
    # 没答什么的；问了一长串、末了才带到的；英文的长得写不下。
    ("光模块", "光模块业务何时能做到第三？", "您好，谢谢您的关心！一如既往，我们会积极面对。", None),
    ("分红", "今年回购用了多少银行贷款，这部分贷款将来怎么还，会不会影响以后的分红？",
     "公司符合股票回购增持再贷款的条件，中国银行提供不超过实际回购金额九成的专项贷款，期限三年，利率比同期低。", None),
    ("毛利率", MARY + "So thinking about the mix, freight and tariffs, " * 3 + "the gross margin …", WE_FLEW, None),
])
def test_the_answer_to_a_question_about_it(words, question, answer, near):
    """一问一答的，答的时候常常不再说一遍问的那几个字：小标题是那一问，从答的头一句正话看起。"""
    rows = [{"heading": "管理层介绍", "body": "上半年收入增长两成。"}, {"heading": question, "body": answer},
            {"heading": question, "body": "后面还有一大段，讲的是同一问。" * 5}]
    told = answering(rows, named([(1.0, [words])]))
    assert (told and (told.at, told.near, told.score)) == (near and (1, near, TOLD))


PLANTS = "我们在三个国家建了海外工厂，头一家去年开始赚钱，另外两家明年春天投产。"


@pytest.mark.parametrize(("question", "answer", "sure"), [
    ("海外工厂进展如何？", PLANTS, True),
    ("海外工厂的进度、花费、人手怎么安排？", PLANTS, True),
    ("海外工厂、充电网络进展如何？", PLANTS, True),
    # 几样里的一样；后一问才是它；答的头一屏没提到它；推说看公告。
    ("门店、海外工厂、充电网络进展如何？", PLANTS, False),
    ("明年还降价吗？海外工厂进展如何？", PLANTS, False),
    ("海外工厂进展如何？", "明年会有几款新车，电池换成第二代，充电五分钟能跑四百公里，价格和今年一样。", False),
    ("海外工厂进展如何？", f"审批还在走，海外工厂的进度以公司公告为准。{PLANTS}", False),
])
def test_an_answer_nobody_asked_to_see_must_be_about_it(question, answer, sure):
    """没点名要看投资者问答的，问的头一句就要是它，答的头一屏也要提到它，才摆出来。"""
    rows, groups = [{"heading": question, "body": answer}], named([(1.0, ["海外"]), (1.0, ["工厂"])])
    assert answering(rows, groups) and bool(answering(rows, groups, surely=True)) == sure


def test_a_sentence_that_was_cut_off_is_not_where_to_start():
    """当面说到一半被人接过去的：「Games and all the other things we are building on...」。"""
    cut_off = "Games and live events and all the other things that we are building on..."
    told = "The toys that come with games bring people back twice as often as the toys in the shops do."
    body = "It took the team two years. " + told
    assert telling([{"heading": "Q&A", "body": cut_off}, {"heading": "Q&A", "body": body}],
                   named([(1.0, ["游戏"])])).near == told


BOOK, TALK = "小鹿招股书（2024年6月）", "小鹿投资者问答（2026年8月20日）"


@pytest.mark.parametrize(("title", "said", "bodies", "heading", "found"), [
    (BOOK, "智能硬件", ["我们做智能硬件。", "智能硬件连着手机。"], "", ["智能硬件"]),
    (BOOK, "机器人商店", ["一台占两平方米。"], "业务 › 机器人商店", ["机器人商店"]),
    ("小鹿年报（2025年）", "智能硬件", ["我们做智能硬件。", "智能硬件连着手机。"], "", ["智能硬件"]),
    ("小鹿2025年年度报告", "机器人商店", ["一台占两平方米。"], "业务 › 机器人商店", ["机器人商店"]),
    # 只碰巧连着写过一次的；隔开写的，读者说的是两样；当面说的话。
    (BOOK, "用户社区", ["对手也有不少用户社区。", "用户在社区里聊天。"], "", ["用户", "社区"]),
    (BOOK, "智能 硬件", ["我们做智能硬件。", "智能硬件连着手机。"], "", ["智能", "硬件"]),
    (TALK, "海外建厂", ["海外建厂比国内贵。", "海外建厂要先有订单。"], "海外建厂花了多少钱？", ["海外", "建厂"]),
    (BOOK, "配送", ["配送。", "配送。"], "", ["配送"]),
])
def test_two_words_that_are_one_thing(title, said, bodies, heading, found):
    words = {"智能硬件": "智能 硬件", "机器人商店": "机器人 商店", "用户社区": "用户 社区", "海外建厂": "海外 建厂"}
    paper = [{"title": title, "heading": heading, "body": body} for body in bodies]
    groups = as_one([(1.0, [word]) for word in words.get(said, said).split()], said, [paper])
    assert [forms[0] for _weight, forms in groups] == found


@pytest.mark.parametrize(("words", "line", "it"), [
    ("云 收入", "Example Cloud revenues〔云收入〕 increased $15.6 billion, or 103%.", True),
    ("云 收入", "Revenues from cloud services were RMB50.0 billion.", True),
    ("云 收入", "Revenue increased 18% driven by growth in Example Cloud.", False),  # 整个公司的收入
    ("云 收入", "We generate cloud revenue from subscription fees.", False),
    ("云 利润", "Example Cloud operating income〔经营利润〕 increased $7.5 billion.", True),
    ("云 利润", "Net income increased 9% as cloud customers signed longer contracts.", False),
    ("毛利率", "Gross margin〔毛利率〕 increased to 74.8% from 73.4%.", True),
    ("毛利率", "Gross margin〔毛利〕 increased $8.9 billion or 17%.", False),  # 是多少钱，不是率
    ("会员 数量", "Paid members represented 42,300 at the end of 2026.", True),
])
def test_an_english_sentence_that_reports_the_number(words, line, it):
    """英文的一句读者得自己认，报的不是问的那个数就不摆。"""
    said = "".join(words.split())
    assert reports(line, named([(1.0, [word]) for word in words.split()], said), said) is it


def test_the_quarter_is_read_before_the_year_so_far():
    """三个月、九个月各写一句，原因接在九个月后面：没说要一整年的，从三个月的那一句看起。"""
    quarter = "Data center revenue for the three months ended September 30, 2026 was $6.0 billion, up 40%. "
    longer = ("Data center revenue for the nine months ended September 30, 2026 was $16.0 billion, up 45% compared to "
              "the prior year, primarily driven by the demand for the new chips.")
    assert pick("数据中心 收入", ("Results", quarter + longer)) == (0, quarter)
    assert pick("数据中心 收入", ("Results", quarter + longer), longer=True) == (0, longer)


def test_what_a_thing_cost_is_not_what_it_sold_for():
    cost = "Cost of energy storage revenue increased $200 million, or 9%, in the three months ended September 30, 2026."
    sold = "Energy storage revenue increased $1.2 billion, or 44%, in the three months ended September 30, 2026."
    assert pick("储能 收入", ("Results", f"{cost}\n{sold}"), ("Notes on the business", "the year")) == (0, sold)


def test_a_business_of_one_character_written_together_with_its_revenue():
    """「云收入」切成了一个词，财报写「AI云与算力服务收入」。"""
    assert [forms[0] for _weight, forms in named([(3.0, ["云收入"])])] == ["云", "收入"]
    said = "AI云与算力服务收入同比增长53%。"
    assert pick("云收入", ("摘要", "收入同比增长10%。"), ("摘要", said)) == (1, said)


def test_which_node_of_the_process_keeps_its_number():
    old = "Advanced technologies, defined as 7-nanometer and below, accounted for 74% of the wafer revenue."
    asked = "Shipments of 3-nanometer accounted for 23% of the wafer revenue in the quarter."
    assert pick("3纳米", ("the wafer", old), ("the wafer", asked)) == (1, asked)
    assert pick("5纳米", ("the wafer", old), ("the wafer", asked)) is None


def test_advertising_is_called_marketing_services_in_some_filings():
    said = "营销服务收入同比增长19%至人民币430亿元。"
    assert pick("广告 收入", ("收入", "总收入同比增长8%。"), ("收入", said)) == (1, said)


def test_a_rate_is_not_answered_by_the_revenue():
    """问市场份额，同一段里先写着收入多少，看写着份额的那一句。"""
    sold = "云业务收入为人民币484亿元，同比增长45%，主要由客户用量的提升所驱动。"
    share = "根据第三方的报告，示例云以38.1%的市场份额位列第一。"
    assert pick("云 市场份额", ("云业务", f"{sold}\n{share}")) == (0, share)
    assert numbers(named([(1.0, ["云"]), (1.0, ["市场份额"])])) == named([(1.0, ["市场份额"])])


def test_a_business_that_is_only_the_reason_is_not_reported():
    """「经营利润……主要归因于云业务的经营业绩改善」报的是整个公司的。后面写着它的数的算。"""
    whole = "经营利润为人民币291亿元，同比增长443%，主要归因于电商和云业务的经营业绩改善。"
    cloud = "云业务的经调整EBITA为人民币88亿元，同比增长121%，主要由于运营效率的提升。"
    assert pick("云 利润", ("摘要", whole), ("分部", cloud)) == (1, cloud)
    rows = [{"ord": 0, "heading": "摘要", "body": whole}]
    asked = named([(1.0, ["云"]), (1.0, ["利润"])], "云利润")
    assert telling(rows, asked).score < TOLD <= telling(rows, asked, why=True).score
    told = "收入同比增长10%，主要由于云业务的收入增长53%。"
    assert telling([{"ord": 0, "heading": "摘要", "body": told}], named([(1.0, ["云"]), (1.0, ["收入"])])).score >= TOLD


def test_a_row_with_a_note_number_still_counts_them():
    table = "Membership at the end of the year:\n〔单位：以千计〕\nPaid members¹：2026 84,100；2025 81,000"
    some = "Executive members represented 42,300 and 38,700 of the total paid members in 2026 and 2025."
    assert pick("会员 数量", ("the Membership", f"{table}\n{some}")) == (0, "Paid members¹：2026 84,100；2025 81,000")


@pytest.mark.parametrize(("words", "table", "near", "above"), [
    # 一块业务一行，赚的是多少写在上面一行。
    ("云 利润", ("Operating income：", "Retail：2026 $3,264；2025 $2,948", "Cloud：2026 $17,773；2025 $11,434"), 2,
     "Operating income"),
    # 反过来，业务写在上面一行；「毛利」那一行不是利润。
    ("物流 收入", ("（人民币百万元）", "物流：", "收入：2026年 63,204", "利润：2026年 2,210"), 2, "物流"),
    ("仓储 利润", ("Warehouses：", "Gross profit〔毛利〕：2026 2,739", "Operating income〔经营利润〕：2026 1,547"), 2,
     "Warehouses"),
    # 表格前面引出它的那一句。
    ("手机 收入", ("The table shows net sales by category:", "Smartphone：2026 $49,025", "Services：2026 $30,130"),
     1, "The table shows net sales by category:"),
])
def test_what_the_row_reports_is_written_above_it(words, table, near, above):
    """数写在表里、行上只写着是哪块业务的（2026-12-26）：看它归在哪一行下面，那一行也一起摆。"""
    asked = named([(1.0, [word]) for word in words.split()], "".join(words.split()))
    near, table = table[near], "\n".join(table)
    other = "The segment sells to stores and offices in many countries, and it hired more people for that."
    assert pick(words, ("Results", other), ("Results", table)) == (1, near)
    assert under(table, near, asked) == (above,)
    assert telling([{"ord": 0, "heading": "Results", "body": table}], asked).score >= TOLD


def test_the_line_above_is_only_shown_when_the_row_does_not_say_it():
    table = "Revenue：\nCloud revenue：2026 $17,773；2025 $11,434\nWe sell cloud services to many companies."
    asked = named([(1.0, ["云"]), (1.0, ["收入"])], "云收入")
    assert under(table, "Cloud revenue：2026 $17,773；2025 $11,434", asked) == ()
    assert under(table, "We sell cloud services to many companies.", asked) == ()


def test_a_sentence_that_reports_another_number_comes_after_the_row():
    said = "Cloud customers signed longer contracts in the quarter, and total revenue increased 9% to $45.2 billion."
    table = "The table shows revenue by segment:\nCloud：2026 $17,773；2025 $11,434"
    assert pick("云 收入", ("Results", said), ("Results", table)) == (1, "Cloud：2026 $17,773；2025 $11,434")


@pytest.mark.parametrize(("line", "it"), [
    ("Advanced technologies, defined as 7-nanometer and below, accounted for 79% of total wafer revenue.", True),
    ("Direct sales to one advanced technologies customer, a distributor, accounted for 49% of revenue.", False),
    ("Advanced technologies are important. Other products accounted for 21% of total wafer revenue.", False),
])
def test_what_share_of_the_revenue_it_is(line, it):
    asked = named([(1.0, ["先进制程"]), (1.0, ["收入"])], "先进制程收入")
    assert reports(line, asked, "先进制程收入") is it


def test_a_column_that_says_what_share_of_the_revenue_is_not_the_revenue():
    """「占收入% 30」这一列是占收入的几成，后面写着是多少钱的那一行才是收入。"""
    share, sold = "游戏：2026年 占收入% 30；2025年 占收入% 28", "游戏：2026年 收入 45,400；2026年 占收入% 30"
    assert pick("游戏 收入", ("分部", f"（按业务）\n{share}"), ("分部", f"（人民币百万元）\n{sold}")) == (1, sold)


@pytest.mark.parametrize(("words", "line"), [
    ("会员费 收入", "Membership fee revenue increased 5% to $1,329 million in the first quarter."),
    ("交付量", "In the third quarter we delivered approximately 480,126 consumer vehicles."),
    ("碳积分 收入", "Automotive regulatory credits revenue decreased 44% to $417 million in the quarter."),
    ("直营 收入", "Company-operated stores net revenues increased 6% to $7.9 billion in the quarter."),
    ("半导体 收入", "Semiconductor solutions revenue was $13.1 billion, up 57% from the prior year quarter."),
    ("资管 收入", "Asset & Wealth Management net revenue was $6.1 billion, up 12% from the prior year."),
    ("数据中心 费用", "Additions to data center equipment were $24.2 billion in the quarter."),
])
def test_names_a_reader_uses_for_a_part_of_the_business(words, line):
    """财报里写的是另一种叫法（2026-12-26 照着问法一个个对出来的）。"""
    other = "The company sells in many countries, and total revenue increased 9% to $45.2 billion in the quarter."
    assert pick(words, ("Results", other), ("Results", line)) == (1, line)


def test_the_whole_company_comes_before_one_region():
    """问直营收入，「北美」那一节里写的是北美的。标题里写的不是地方，照旧。"""
    here = "Direct-to-consumer revenues decreased 5% to $2,115 million, due to fewer visits online."
    whole = "Direct-to-consumer revenues decreased 4% to $4,502 million, due to fewer visits online."
    for region in ("NORTH AMERICA", "Greater China"):
        assert pick("直营 收入", (f"Results › {region} › FIRST QUARTER", here), ("Results", whole)) == (1, whole)
    assert pick("直营 收入", ("Results › FIRST QUARTER", here), ("Results", whole)) == (0, here)


def test_a_number_was_asked_for():
    """问一块业务赚多少的，没写是多少的那一句排在写着数的后面。"""
    why = "Cloud operating income benefited from the growth in customer usage and from lower costs."
    said = "Cloud operating income was $13.6 billion."
    assert pick("云 利润", ("Results", why), ("Results", said)) == (1, said)


def test_stores_counted_one_year_after_another():
    line = "Example Corp. operated 812, 790, and 777 stores worldwide at the end of the last three years."
    asked = named([(1.0, ["门店"]), (1.0, ["数量"])], "门店数量")
    assert reports(line, asked, "有多少家门店")
    assert not reports("The stores of Example Corp. sold 9% more in the year.", asked, "有多少家门店")
