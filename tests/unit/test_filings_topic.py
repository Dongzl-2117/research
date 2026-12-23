"""问的是财报里的哪一块，先摆的是不是公司自己讲它的那一句。公司和数字都是编的。"""

import pytest

from researchlib.filings.topic import TOLD, footnote, named, telling
from researchlib.readable import excerpt


def pick(words: str, *chunks: tuple[str, str]) -> tuple[int, str] | None:
    """在哪一段、从哪一句看起。chunks 是（标题, 正文）。"""
    rows = [{"ord": at, "heading": heading, "body": body} for at, (heading, body) in enumerate(chunks)]
    told = telling(rows, named([(1.0, [word]) for word in words.split()]))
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
    """A 股的常常只有一张表：行名写着它的那一行。写在格子里的字不算。"""
    model = "产品系列：项目目的 开发直销系统，效率提升30%；项目进展 已上线"
    rows = "（人民币元）\n批发代理：营业收入 84,231；毛利率（%） 87.86\n直销：营业收入 84,543；毛利率（%） 94.58"
    assert pick("直销", ("研发投入", model), ("销售模式", rows)) == (1, "直销：营业收入 84,543；毛利率（%） 94.58")
    assert pick("毛利率", ("研发投入", "提升毛利率。"), ("销售模式", rows))[0] == 0
    # 折算外币的那一行写着「海外」，讲的是汇率。
    rate = "因换算海外业务而产生的汇兑差额：2025年 (7,192)；2024年 (3,237)"
    assert pick("海外", ("综合收益表", rate), ("业务回顾", "在海外，我们持续深耕东南亚市场。"))[0] == 1


@pytest.mark.parametrize(("asked", "said"), [
    ("库存", "存货周转天数增加到123天。"), ("分红", "董事会建议派发末期股息每股5.30港元。"),
    ("海外", "境外市场收入为人民币32亿元。"), ("海外", "国际市场游戏收入同比下降9%。"),
    ("回购", "本公司购回15,867,600股股份。"), ("净息差", "净利息收益率1.82%，同比下降6个基点。"),
])
def test_filings_have_their_own_words_for_it(asked, said):
    assert pick(asked, ("业务回顾", "这一段讲别的。"), ("业务回顾", said)) == (1, said)


# 英文的财报。一段里写着好几个 the，和真的一样。
INSURANCE = ("Insurance", "The combined ratio of the insurance group was 91.2% in the year, up from the 90.1% of 2025.")
FLOAT = ("Insurance", "Float was $41 million at the end of the year. The cost of float in the insurance arm was low.")
ADS = ("Results", "Average price per ad in the year increased 9%, driven by the growth of the advertising market.")
RESEARCH = ("Results", "The research and training team is part of the group. The aim of the plan is said to be growth.")


@pytest.mark.parametrize(("asked", "at"), [
    ("保险 浮存金", 1), ("浮存金", 1), ("保险", 0),
    ("广告价格", 2), ("广告 价格 增长", 2), ("广告 市场", 2),  # 连着问的拆开找；「市场」跟着「广告」问，写没写都行
    ("搜索", None), ("AI", None),  # research 里没有 search，aim、said 里没有 AI
    ("外卖", None),
])
def test_an_english_filing_is_read_by_its_english_words(asked, at):
    told = pick(asked, INSURANCE, FLOAT, ADS, RESEARCH)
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
    ("充电站 数量", "充电站的收入同比增长20%。", "截至2026年9月30日，已投入使用1,206座自营超充站。"),
    ("付费用户数", "付费用户的收入同比增长20%。", "月均付费用户数创下1,300万的新高。"),
    ("示例 用户数", "用户时长增长2%。", "示例App的月活跃账户数：2026年9月30日 449；2025年9月30日 414；同比变动 8%"),
])
def test_how_many_there_are_is_the_sentence_that_counts_them(words, rest, best):
    assert pick(words, ("业务回顾", rest), ("业务回顾", best)) == (1, best)


@pytest.mark.parametrize(("words", "text"), [
    ("员工 人数", "我们的“数字员工”已为全行业超过30万家商户提供支持，员工成本占收入3.2%。"),
    ("员工 人数", "报告期内新增员工1,200人，员工福利开支12,345.67万元。"),
    ("客户 数量", "前5名客户中存在新增客户的情形，客户销售额35,567.41万元。"),
    ("会员数", "Deferred revenue consists of membership fees billed, and was $1,776 million at the end of the year."),
])
def test_nothing_that_counts_them_is_nothing_to_show(words, text):
    """别的数挨着它写的不算：没有一句数着它的，不摆，搜索照常往下排。"""
    assert pick(words, ("业务回顾", text)) is None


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


def test_an_affected_figure_is_told_with_its_reason_and_a_row_by_its_own_name():
    table = ("净利息收入", "（人民币百万元）\n净利息收益率：7-9月 1.82；4-6月 1.82")
    said = "2026年1-9月，本集团净利差1.76%，净利息收益率1.82%，同比分别下降1和5个基点；7-9月环比持平。"
    assert pick("净息差", table, ("净利息收入", said + "受市场利率下调影响，贷款收益率有所下降。"))[0] == 1
    # 标题「合并资产负债表」里也有「负债」。
    sheet = "合同资产：期末余额 344；期初余额 399\n合同负债：期末余额 779；期初余额 1,520"
    assert pick("合同 负债", ("合并资产负债表", sheet)) == (0, "合同负债：期末余额 779；期初余额 1,520")


def test_how_well_it_is_told():
    """附注里有这几个字的，不到 TOLD：再看看前一份讲没讲。"""
    words = named([(1.0, ["分红"])])
    booked = {"heading": "附注 › 4 其他收益", "body": "股息收入：2026年 957；2025年 443"}
    paid = {"heading": "股息", "body": "董事会建议派发末期股息每股5.30港元，比上一年增加18%。"}
    assert telling([booked], words)[2] < TOLD <= telling([paid], words)[2]


def test_a_footnote_is_neither_chosen_nor_carried():
    lines = ["4 汽车门店包括交付中心。", "汽车收入为人民币227亿元。", "5 数据来自乘用车协会。"]
    assert [footnote(line) for line in lines] == [True, False, True]
    assert footnote("附注：") and footnote("⁽¹⁾ 2026年宣派的股息。")
    assert not footnote("4. 汽车业务") and not footnote("5 汽车：2026年 3")
    groups = [(1.0, ["汽车"])]
    assert excerpt(lines, groups).text.startswith("4 汽车门店")
    assert excerpt(lines, groups, skip=footnote).text == "汽车收入为人民币227亿元。"
