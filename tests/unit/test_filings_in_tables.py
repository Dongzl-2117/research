"""问一块业务的一个数（「京东物流利润」「AWS 利润」），数常常只写在表里：认出报的是不是它。公司和数字都是编的。"""

import pytest

from researchlib import readable
from researchlib.filings import row
from researchlib.filings.topic import TOLD, Told, named, reports, telling, under

INTRO = "The segment sells to stores and offices in many countries, and it hired more people for that."


def told(words: str, *chunks: tuple[str, str]) -> Told | None:
    """chunks 是（标题, 正文）。没有哪一句报了它的是 None。"""
    rows = [{"ord": at, "heading": heading, "body": body} for at, (heading, body) in enumerate(chunks)]
    found = telling(rows, named([(1.0, [word]) for word in words.split()], "".join(words.split())))
    return found if found and found.score >= TOLD else None


def near(words: str, *chunks: tuple[str, str]) -> str | None:
    return (found := told(words, *chunks)) and found.near


@pytest.mark.parametrize(("words", "heading", "body"), [
    # 归在「Revenue：」下面的不是利润，「Card income」是一样收入。
    ("云 利润", "Results", f"{INTRO}\nRevenue：\nCloud：2026 $17,773；2025 $11,434"),
    ("信用卡 利润", "利润表", f"{INTRO}\nRevenue：\nCard income：2026 1,428；2025 1,140"),
    # 留着抵税的。
    ("乐园 利润", "Income Taxes", f"{INTRO}\nTheme park net operating losses：2026 $(1,337)"),
    ("乐园 利润", "Income Taxes", "Our net operating losses〔经营亏损〕 are as follows, and the company has the use of "
     "the losses for the coming years:\nTheme park carryforwards：2026 $(1,337)"),
    # 小标题两样都写着，这一句说的是收入；「提升盈利能力」没说赚了多少。
    ("空调 利润", "财务回顾 › 收入及溢利分析", "家用空调收入由约人民币427亿元增加6.1%至约人民币453亿元。"),
    ("空调 利润", "财务回顾", "家用空调收入增加6.1%至约人民币453亿元，得益于优化资源配置、提升盈利能力。"),
    # 说的是整个公司的。接着一样一样报的，报的是收入。
    ("广告 利润", "摘要", "经调整净利润同比增长62%，其中广告收入同比增长30%。"),
    ("广告 利润", "摘要", "我们的经营利润同比增长62%，收入同比增长30%，其中广告增长25%。"),
    ("广告 利润", "摘要", "其中广告收入同比增速提升至30%。受益于收入增长，我们的经调整净利润同比增长62%。"),
    ("二手房 毛利率", "摘要", "二手房业务的单位成本下降，带动公司毛利率同比提高6.7个百分点至28.6%。"),
    ("财富 利润", "摘要", "零售业务对本公司营收和利润的贡献占比均在50%以上，财富管理手续费增长17.8%。"),
    # 收入说完了才提到它，或者隔着一句、只是列举到它。
    ("冰箱 收入", "市场", "公司在日本市场实现销售收入同比增长9.9%，冰箱、冷柜合计销量市场份额提升0.5个百分点。"),
    ("冰箱 收入", "市场", "以高端产品引领结构升级，在东南亚多国的门店上市超薄系列的四门和十字门冰箱等新品。"
     "一季度收入同比增长12%，延续增长态势。"),
    # 它的利润是原因，报的是别的率；率只是原因。
    ("云 收入", "摘要", "云业务的经调整利润为人民币88亿元，同比增长121%，主要是由于收入增长。"),
    ("云 毛利率", "摘要", "经营亏损率由去年同期的9.1%收窄至2.4%，主要由于云业务的毛利率上升。"),
])
def test_another_number_does_not_answer_for_it(words, heading, body):
    """公司没报的，不拿别的数来顶（2026-12-26）。"""
    assert near(words, (heading, body)) is None


@pytest.mark.parametrize(("words", "heading", "body", "line"), [
    # 会员费收多少差不多就赚多少。
    ("会员费 利润", "利润表", f"{INTRO}\nREVENUE：\nMembership fees：2026 1,412；2025 1,329",
     "Membership fees：2026 1,412；2025 1,329"),
    # 小标题里写着利润、表里又归在利润下面的。
    ("云 利润", "Results › Operating Income", f"{INTRO}\nOperating Income：\nCloud：2026 17,773；2025 11,434",
     "Cloud：2026 17,773；2025 11,434"),
    # 没报经营利润的，报到毛利、毛利率为止。
    ("游戏 利润", "毛利", "（人民币千元）\n毛利润：\n游戏业务：2026年 17,053,275；2025年 16,176,378",
     "游戏业务：2026年 17,053,275；2025年 16,176,378"),
    ("直销 利润", "分销售模式情况", "（人民币元）\n直销：营业收入 84,543,031；营业成本 4,579,568；毛利率（%） 94.58",
     "直销：营业收入 84,543,031；营业成本 4,579,568；毛利率（%） 94.58"),
    # 一列一块业务。
    ("海外 利润", "分部", "（人民币百万元）\n收入：国内 30,327；海外 1,265\n经营利润╱（亏损）：国内 420；海外 (1,023)",
     "经营利润╱（亏损）：国内 420；海外 (1,023)"),
    # 「其中……，美洲同比下降70%」：收入说在前面，跟着就是它自己的数；「来自海外」和收入在同一小句里。
    ("美洲 收入", "公告", "第三季度整体收入同比下降45%，其中中国同比下降25%，美洲同比下降70%。",
     "第三季度整体收入同比下降45%，其中中国同比下降25%，美洲同比下降70%。"),
    ("广告 利润", "摘要", "我们的经营利润同比增长62%，其中广告增长30%，会员增长9%。",
     "我们的经营利润同比增长62%，其中广告增长30%，会员增长9%。"),
    ("海外 收入", "摘要", "第三季度约有30%的收入来自海外。", "第三季度约有30%的收入来自海外。"),
    # 「U.S. dollar」不是美国，「Total U.S. revenues」没有断开。
    ("美国 收入", "Results", "Net sales were hurt by the strength of the U.S. dollar relative to foreign currencies, "
     f"which cost $2,115 million.\nTotal U.S. revenues increased 6% to $7,901 million in the year. {INTRO}",
     "Total U.S. revenues increased 6% to $7,901 million in the year. "),
])
def test_the_number_a_company_does_report(words, heading, body, line):
    assert near(words, (heading, body)) == line


@pytest.mark.parametrize(("words", "right", "wrong"), [
    # 行名只写着它的，比和别的并在一起的先摆；几样快递各一行的那张表，比只说其中一样的一句先摆。
    ("手机 收入", "（人民币百万元）\n智能手机：收入 45,578", "（人民币百万元）\n手机×AIoT：收入 72,731"),
    ("快递 收入",
     "（人民币千元）\n时效快递：金额 63,365,292；占营业收入比 40.75%\n经济快递：金额 16,293,567；占营业收入比 10.48%",
     "上半年，公司经济快递业务实现营业收入人民币162.9亿元，同比增长7.5%。"),
    ("电商 收入", "（人民币千元）\n电商渠道：收入 4,518,097",
     "批发、零售及电商渠道收入均较去年同期有所上涨，毛利率上升0.9个百分点。"),
    # 一列一块业务的，列名和别的并在一起也一样：先摆写着同比的那张。
    ("工业 收入", "（元）\n工业制品及绿色能源：2026年 收入 8,652,226；2025年 收入 9,591,247；占营业收入比重 9.68%",
     "（元）\n对外交易收入：消费电器 74,074,114；工业制品及绿色能源 8,652,226；合计 89,672,955"),
    # 占营业成本几成的那张表，里面的金额是成本。
    ("手机 收入", "（元）\n手机部件、组装：2025年 收入 155,236,528",
     "收入与成本\n手机部件：2025年 金额 144,552,489；2025年 占营业成本比重 21.86%"),
    # 写了是多少的先摆，只写了涨了几成的在后。
    ("零售 利润", "报告期内，本集团零售业务税前利润428.88亿元，同比下降17.58%。",
     "零售业务利润同比下降17.58%，占比同比下降11.26%。"),
    # 手续费、佣金、利息收入只是收入里的一样。
    ("零售 收入", "零售业务营业收入968.20亿元，同比增长0.65%。",
     "实现零售财富管理手续费及佣金收入140.69亿元，同比增长24.81%。"),
])
def test_which_of_the_two_comes_first(words, right, wrong):
    """两处都写着的，先摆报得清楚的，哪一处写在前面都一样。"""
    first = right.split("\n")[1] if right.startswith("（") else right
    for chunks in ((("分部", right), ("分部", wrong)), (("分部", wrong), ("分部", right))):
        assert near(words, *chunks) == first, chunks


def test_operating_income_comes_before_gross_profit():
    gross, made = "Gross profit〔毛利〕：2026 2,739；2025 2,749", "Operating income〔经营利润〕：2026 1,547；2025 1,650"
    assert near("仓储 利润", ("Results", f"{INTRO}\nWarehouses：\n{gross}\n{made}")) == made


def test_the_rate_is_the_row_in_percent():
    """问毛利率，「Gross margin〔毛利〕：」下面是一笔一笔的钱，「Gross margin percentage〔毛利率〕：」下面才是。"""
    money = "Gross margin〔毛利〕：\nWarehouses：2026 2,739；2025 2,749"
    rate = "Gross margin percentage〔毛利率〕：\nWarehouses：2026 10.6%；2025 10.9%"
    assert near("仓储 毛利率", ("Results", f"{INTRO}\n{money}\n{rate}")) == rate.split("\n")[1]
    assert near("仓储 毛利率", ("Results", f"{INTRO}\n{money}")) is None


@pytest.mark.parametrize(("body", "line"), [
    ("（人民币百万元）\n茶饮料：收入 13,122；占总收入百分比 44.2%", "茶饮料：收入 13,122；占总收入百分比 44.2%"),
    # 只写一个「%」的一列，前面说了是占收入的百分比。
    ("下表载列按类型划分的收入及占总收入的百分比：\n（人民币百万元）\n茶饮料：2026年 7,752；2026年 % 24.5",
     "茶饮料：2026年 7,752；2026年 % 24.5"),
    ("茶饮料业务录得收入人民币131亿元，占总收入的44.2%。", "茶饮料业务录得收入人民币131亿元，占总收入的44.2%。"),
    # 占它自己收入几成的利润、成本不是；没写占几成的也不是。
    ("经营利润：\n茶饮料：2026年 经营利润 3,992；2026年 占收入百分比 22.5", None),
    ("茶饮料的营业成本占收入的比例为38.2%。", None),
    ("茶饮料业务录得收入人民币131亿元，同比增长30%。", None),
])
def test_what_share_of_the_revenue_is_asked_for(body, line):
    assert near("茶饮料 收入 占比", ("业务回顾", body)) == line


@pytest.mark.parametrize(("line", "it"), [
    ("Smartphones, which grew 21% in the year, accounted for 54% of total net sales.", True),
    ("Smartphones and services accounted for 54% and 26% of total net sales, respectively.", True),
    ("No single customer of the smartphones business accounted for 10% of total net sales.", False),
])
def test_which_name_the_share_belongs_to(line, it):
    assert reports(line, named([(1.0, ["手机"]), (1.0, ["收入"])], "手机收入"), "手机收入") is it


@pytest.mark.parametrize(("words", "body"), [
    # 整个行业的、一样产品的、一个地方的。
    ("销量", "中国家用空调行业总销量为1.50亿台，同比增长5%。"), ("交付量", "累计交付量突破60万辆，创下行业纪录。"),
    ("销量", "云朵系列洗衣机销量超过30万台，成为年度新品第一。"),
    ("销量", "云朵洗衣机销量超过30万台，成为年度线上新品TOP1。"),
    ("销量", "其中，QX7于本财政年度销量突破400万双，带动跑步品类增长。"),
    ("销量", f"Unit case volume〔销量〕 in North America grew 3% in the quarter. {INTRO}"),
    ("销量", f"Unit case volume〔销量〕 in juice grew 3% in the quarter. {INTRO}"),
    ("销量", f"In Asia Pacific, unit case volume〔销量〕 grew 3% in the quarter. {INTRO}"),
    ("北美 销量", f"Unit case volume〔销量〕 in Latin America grew 3% in the quarter, ahead of North America. {INTRO}"),
    # 没说是多少：排第几、占几成，只是别的数为什么变的原因。
    ("销量", "公司的轮胎销量排名行业第一，收入同比增长5%。"),
    ("销量", "因销量下降减少收入4.80亿元，因售价上涨增加收入1.20亿元。"),
    ("交付量", "汽车收入减少19.9%至人民币227亿元，主要是由于汽车交付量减少及产品结构变化所致。"),
    ("出货量", f"Shipments〔出货量〕 of small wafers accounted for 8% of total wafer revenue in the quarter. {INTRO}"),
    ("出货量", f"These shipments〔出货量〕 to other regions account for less than 1% of our revenue. {INTRO}"),
    ("出货量", f"In 2026, we shipped the new system to our customers with 220 wafers-per-hour throughput. {INTRO}"),
    ("交付量", f"In 2026, we delivered 12% growth in revenue and opened 20 new stores. {INTRO}"),
    ("销量", f"Unit case volume〔销量〕 growth is a key metric used by management. Revenue grew 3%. {INTRO}"),
    ("销量", "Revenue increased 42% in the quarter, primarily due to increases in used vehicle sales volume〔销量〕. "
     f"{INTRO}"),
])
def test_how_many_were_sold_is_not_answered_by_someone_elses(words, body):
    """「比亚迪销量」「格力一年卖多少台」要的是它自己卖了多少（2026-12-26）。"""
    assert near(words, ("经营情况", body)) is None


BOTH = "In 2026, we produced approximately 1.32 million vehicles and delivered approximately 1.30 million vehicles. "


@pytest.mark.parametrize(("words", "body", "line"), [
    # 产销量那张表一列一样：几种车各一行的，先看合计。
    ("销量", "（辆）\n轿车：生产量 本期数 700；销售量 本期数 690\n货车：生产量 本期数 1,000；销售量 本期数 1,000\n"
     "合计：生产量 本期数 1,700；销售量 本期数 1,690", "合计：生产量 本期数 1,700；销售量 本期数 1,690"),
    ("产量", "（吨）\n酒类：2025年 产量 12,740；2025年 销量 11,296", "酒类：2025年 产量 12,740；2025年 销量 11,296"),
    ("销量", "报告期内，公司实现轮胎销量5,200万条，同比增长5%。", "报告期内，公司实现轮胎销量5,200万条，同比增长5%。"),
    ("销量", f"Unit case volume〔销量〕 grew 3% in the quarter, led by water. {INTRO}",
     "Unit case volume〔销量〕 grew 3% in the quarter, led by water. "),
    # 说的是哪一段时间，不是哪一块。
    ("销量", f"Unit case volume〔销量〕 for the three months ended September 30 grew 3%, led by water. {INTRO}",
     "Unit case volume〔销量〕 for the three months ended September 30 grew 3%, led by water. "),
    ("出货量", f"We shipped approximately 15 million wafers in 2026 compared to 13 million in 2025. {INTRO}",
     "We shipped approximately 15 million wafers in 2026 compared to 13 million in 2025. "),
    # 一句话先说造了多少，再说交付了多少（特斯拉）。
    ("交付量", f"{BOTH}{INTRO}", BOTH), ("产量", f"{BOTH}{INTRO}", BOTH),
    # 前面写着是哪一段时间的，不往后放。问的就是这个地方、这一款的，算。
    ("销量", f"During the three months ended September 30, 2026, worldwide sales volume〔销量〕 increased 6%. {INTRO}",
     "During the three months ended September 30, 2026, worldwide sales volume〔销量〕 increased 6%. "),
    ("北美 销量", f"Unit case volume〔销量〕 in North America grew 3% in the quarter. {INTRO}",
     "Unit case volume〔销量〕 in North America grew 3% in the quarter. "),
    ("QX7 销量", "其中，QX7于本财政年度销量突破400万双，带动跑步品类增长。",
     "其中，QX7于本财政年度销量突破400万双，带动跑步品类增长。"),
    # 前面垫了一句别的，紧跟着就是数的，还是在报它。
    ("交付量", "2026年第三季度，随着新款车型上市，我们的新车交付量达到100,975辆，其中新款车型超10,000辆。",
     "2026年第三季度，随着新款车型上市，我们的新车交付量达到100,975辆，其中新款车型超10,000辆。"),
])
def test_how_many_the_company_sold(words, body, line):
    assert near(words, ("经营情况", body)) == line


def test_a_row_under_two_headings_comes_with_both():
    table = "Revenues：\nInsurance and Other：\nPremiums earned：2026 $24,001；2025 $20,047"
    line = "Premiums earned：2026 $24,001；2025 $20,047"
    asked = named([(1.0, ["保费"]), (1.0, ["收入"])], "保费收入")
    assert under(f"{INTRO}\n{table}", line, asked) == ("Revenues",)
    assert under(f"{INTRO}\n{table}", line, named([(1.0, ["保费"]), (1.0, ["利润"])], "保费利润")) == ("Revenues",)


@pytest.mark.parametrize(("words", "right", "wrong"), [
    # 汽油涨价对收入的影响，不是汽油卖了多少。
    ("汽油 收入", "Gasoline sales increased 9% to $8,040 million in the year.",
     "Net sales increased $1,204 million, with a positive impact of gasoline price inflation on net sales of 1.2%."),
    # 预收的还不是收入。
    ("租金 收入", "Lease revenues increased 12% to $1,115 million in the year.",
     "Unearned lease revenues increased 42% to $2,204 million at the end of the year."),
])
def test_an_english_sentence_about_something_else(words, right, wrong):
    assert near(words, ("Results", f"{wrong}\n{INTRO}")) != wrong
    assert near(words, ("Results", f"{wrong}\n{INTRO}"), ("Results", right)) == right


def test_the_game_client_is_not_a_customer():
    """「客户端游戏」切出来只剩「客户」。"""
    asked = [(1.0, ["客户"]), (1.0, ["游戏"]), (1.0, ["收入"])]
    said = "本土市场的客户端游戏收入同比增长12%至人民币140亿元。"
    other = "游戏收入同比增长9%至人民币454亿元，主要客户的续约率提升。"
    rows = [{"ord": at, "heading": "收入", "body": body} for at, body in enumerate((other, said))]
    assert telling(rows, named(asked, "客户端游戏收入")).near == said


def test_a_cell_can_go_down_by_basis_points():
    cells = row("Gross margin〔毛利率〕：2026年 45.2%；2025年 47.3%；变动% -210 bps")
    assert cells.values == ("45.2%", "47.3%", "-210 bps")


def test_long_rows_above_are_left_out():
    """苹果分地区的利润在表的最后一行，上面几行各写着七个数：往上带得太多，要先看过六百个字才到它。"""
    places = "；".join(f"2026 {place} $86,008" for place in (
        "Americas", "Europe", "Greater China", "Japan", "Rest of Asia Pacific", "Corporate", "Total"))
    lines = ["〔单位：百万美元〕", *(f"{name}：{places}" for name in (
        "Net sales", "Cost of sales", "Research", "Selling", "Operating income"))]
    last = readable.units(lines)[-1]
    shown = readable.filed(readable.show(lines, last, last), rows=5).text.split("\n")
    assert shown[0] == lines[0] and shown[-1] == lines[-1] and len(shown) < 4
    short = ["（百万元）", *(f"{name}：2026年 88；2025年 77" for name in ("手机", "电脑", "平板", "手表", "服务"))]
    last = readable.units(short)[-1]
    assert readable.filed(readable.show(short, last, last), rows=5).text.split("\n") == short
