"""认不认得出问的是财报这份文件，是哪一家的、哪一期的。公司名在问题里已经换成了空格。"""

from datetime import date

import pytest

from researchlib.filings import CALL, PROSPECTUS, RELATIONS, TALK, UPDATE, metric
from researchlib.filings.asked import (
    Report,
    apart,
    asked,
    asks_why,
    by_name,
    by_year,
    how_it_went,
    news,
    opening,
    paper,
    period,
    spelled_out,
    up_to_now,
    whose,
)

TODAY = date(2026, 12, 23)
# 库里会有的几种标题（notices 按报告期统一写的），新的在前。
HK = ("示例2026年第三季度业绩公告", "示例2026年第二季度及中期业绩公告", "示例2026年第一季度业绩公告",
      "示例2025年第四季度及全年业绩公告")
CN = ("示例2026年第三季度报告", "示例2026年半年度报告", "示例2026年第一季度报告", "示例2025年年度报告",
      "示例2024年年度报告", "示例2023年年度报告")
US = ("示例2027财年第一季度报告（截至2026年9月）", "示例2026财年年度报告（截至2026年6月）")
FISCAL = ("示例截至2026年9月底的季度及半年业绩公告", "示例截至2026年6月底的季度业绩公告",
          "示例截至2026年3月底的季度及2026财年业绩公告", "示例截至2025年12月底的季度业绩公告")


def fitting(text: str, titles) -> list[int]:
    """问的是标题里的第几份。"""
    found = asked(text, TODAY)
    return [place for place, title in enumerate(titles) if found.fits(title)]


@pytest.mark.parametrize("text", [
    " 的护城河", " 业绩", " 业绩会说了什么", " 财报季怎么看", "今年报税 ", "集中报道 ", " earnings call",
    " 三季度毛利率", " 业绩为什么变好", "业绩怎么样才算好 ", " 刚发力做的外卖",
])
def test_other_questions_are_left_alone(text):
    assert asked(text, TODAY) is None


@pytest.mark.parametrize(("text", "titles", "places"), [
    (" 财报", CN, [0, 1, 2, 3, 4, 5]),
    (" 年报", CN, [3, 4, 5]),
    (" 年报", HK, [3]),
    (" 年报", US, [1]),
    (" 年报", FISCAL, [2]),
    (" 10-K", US, [1]),
    (" 半年报", CN, [1]),
    (" 中报", HK, [1]),
    (" 中期业绩公告", FISCAL, [0]),
    (" 三季报", CN, [0]),
    (" 前三季度财报", CN, [0]),
    (" 三季报", FISCAL, [0]),
    (" 二季度财报", HK, [1]),
    (" 二季度财报", CN, [1]),
    (" 四季度业绩", HK, [3]),
    (" Q3财报", HK, [0]),
    (" 2026Q1财报", CN, [2]),
    (" 3Q26 财报", HK, [0]),
    (" 1H26 财报", CN, [1]),
    (" 季报", CN, [0, 2]),
    (" 10-Q", US, [0]),
    (" 最近几个季度的财报", CN, [0, 1, 2, 3, 4, 5]),
    # 「最近一季」不是第一季度，「一季报」是。
    (" 最近一季财报", HK, [0, 1, 2, 3]),
    (" 上一季的财报", HK, [0, 1, 2, 3]),
    (" 近三季财报", HK, [0, 1, 2, 3]),
    (" 今年一季财报", HK, [2]),
    (" 最新一季报", HK, [2]),
    (" 最近的一季报", CN, [2]),
    (" 去年四季业绩", HK, [3]),
    (" 2025年报", CN, [3]),
    (" 25年年报", CN, [3]),
    (" 去年的财报", CN, [3]),
    (" 今年的财报", CN, [0, 1, 2]),
    (" 2024年和2025年的年报", CN, [3, 4]),
    (" 近10年财报", CN, [0, 1, 2, 3, 4, 5]),
    (" 2027财年 财报", US, [0]),
    # 说财年的，看标题打头的那一年：「2027财年第一季度（截至2026年9月）」不是 2026 财年。
    (" 2026财年 财报", US, [1]), (" FY26 财报", US, [1]), (" 2026年 财报", US, [0, 1]),
    # 「业绩」前面写着哪一期的。
    (" Q3业绩", HK, [0]), (" 2026Q1 业绩", HK, [2]), (" 2025业绩", HK, [3]),
    # 刚登出来的，就是最近那一份；没说是哪一期。
    (" 刚发的财报", HK, [0, 1, 2, 3]), (" 刚公布的业绩", HK, [0, 1, 2, 3]), (" 业绩怎么样", HK, [0, 1, 2, 3]),
    (" 2019年年报", CN, []),
])
def test_which_filings_a_question_means(text, titles, places):
    assert fitting(text, titles) == places


@pytest.mark.parametrize(("text", "fits"), [
    (" 年报 怎么赚钱", True), (" 2025年报 竞争对手", True), (" 财报 竞争对手", True), (" 2024年报 竞争对手", False),
    (" 中报 竞争对手", False), (" 三季报 竞争对手", False),
])
def test_the_chapters_of_the_annual_report_answer_to_its_name(text, fits):
    """港股年报里讲生意的几章，标题是「某某年报（2025年）」（papers.find_annual）。"""
    assert asked(text, TODAY).fits("示例年报（2025年）") is fits


@pytest.mark.parametrize("text", [
    " 财报", " 年报", " 2025年的财报", " 2026年第三季度业绩公告", " 历年年报", " 的财报 pdf", " FY2025 财报",
    " 2026年第三季度报告", " 2026年半年度报告",
    "帮我找 的年报原文",
])
def test_searching_for_the_document_itself_lists_them_all(text):
    found = asked(text, TODAY)
    assert found.every and found.whole


def test_asking_how_a_quarter_went_is_not_asking_for_the_files():
    """「三季度业绩」问的是做得怎么样，有最近那一份就够了；「三季度财报」「历年业绩」要一份份看。"""
    one, files, every_year = (asked(text, TODAY) for text in (" 三季度业绩", " 三季度财报", " 历年业绩"))
    assert one.whole and not one.every and files.every and every_year.every
    assert not by_name(" 三季度业绩") and not by_name(" 毛利率") and by_name(" 三季度财报") and by_name(" 业绩 年报")


@pytest.mark.parametrize(("text", "titles", "place"), [
    (" 2025年报", CN, 3), (" 三季报", CN, 0), (" 2026Q1 财报", HK, 2), (" 最新财报", HK, 0), (" 2024 财报", CN, 4),
    (" 年报", CN, 3),  # 没说哪一年，是最近的那一份
    (" 财报", HK, None), (" 2026 财报", HK, None), (" 历年年报", CN, None), (" 2024年和2025年年报", CN, None),
    (" 2019年年报", CN, None), (" 2026", US, None),  # 2027 财年第一季度也在 2026 年里
])
def test_which_one_filing_to_open(text, titles, place):
    """财报那一页的框里打的：指着某一份的打开那一份，别的去那家公司的「财报」一栏。"""
    found = asked(f"{text} 财报", TODAY)
    ends = [date(2026 - place, 1, 1) for place in range(len(titles))]
    assert found.bare and found.one(list(zip(titles, ends, strict=True))) == place


@pytest.mark.parametrize(("text", "title"), [
    (" 2025年报", "示例2025年年度报告"), (" 2025Q4", "示例2025年第四季度及全年业绩公告"),
    (" 2025年第四季度及全年业绩公告", "示例2025年第四季度及全年业绩公告"),
    (" 2025财年第一季度报告", "示例2025财年第一季度报告（截至2024年12月）"),
    (" 2026财年第一季度", "示例2026财年第一季度报告（截至2025年12月）"),
    (" 2025年12月季报", "示例2026财年第一季度报告（截至2025年12月）"),
])
def test_the_right_one_of_two_that_both_fit(text, title):
    """同一期有业绩公告和年报两份；财年第一季度写着两个年份；说了截至哪个月。"""
    filings = [
        ("示例2026财年第一季度报告（截至2025年12月）", date(2025, 12, 31)),
        ("示例2025年年度报告", date(2025, 12, 30)), ("示例2025年第四季度及全年业绩公告", date(2025, 12, 30)),
        ("示例2025财年第一季度报告（截至2024年12月）", date(2024, 12, 31))]
    assert filings[asked(f"{text} 财报", TODAY).one(filings)][0] == title
    # 「2026Q1」可以是自然年的，也可以是财年的，都不是标题上打头的那一年：让他自己挑。
    assert asked(" 2024Q1 财报", TODAY).one(filings) is None


@pytest.mark.parametrize("text", [
    " 刚发的财报", " 刚刚公布的业绩", " 业绩怎么样", " 业绩好吗",
    " 最新财报", " 最近的财报", " 财报解读", "分析一下 最近的财报", " 最新财报讲了什么", "总结一下 三季报的要点",
    "对比 和 最近的财报", "帮我看看 的年报有没有值得注意的地方", " 上个季度的业绩怎么样", " 今年的业绩怎么样",
])
def test_a_question_about_the_whole_filing(text):
    found = asked(text, TODAY)
    assert found.whole and not found.every


@pytest.mark.parametrize(("text", "part"), [
    (" 年报 直销", "直销"), (" 财报 广告收入", "广告收入"), (" 2025年财报里直销怎么样", "直销"), (" 财报 云", "云"),
    (" 2026年第三季度业绩公告 游戏", "游戏"), (" 财报 毛利率为什么下降", "毛利率为 下降"),
    (" 年报 内容支出", "内容支出"), (" 这期财报 短期债务", "短期债务"), (" 财报 预期信用损失", "预期信用损失"),
])
def test_a_question_about_one_part_of_it(text, part):
    """part 和问题一样长，留下的字还在原来的地方。"""
    found = asked(text, TODAY)
    assert not found.whole and not found.around
    assert found.part.split() == part.split() and len(found.part) == len(text)


@pytest.mark.parametrize("text", [" 财报 收入", " 最新财报的利润同比增长多少", " 财报 营收", " 年报 归母净利润"])
def test_the_totals_are_the_whole_of_it(text):
    assert asked(text, TODAY).whole


@pytest.mark.parametrize(("text", "totals"), [
    (" 财报", True), (" 最近的财报讲了什么，收入为什么变", True), (" 最近的财报讲了什么，毛利率为什么变", True),
    (" 三季报利润怎么少了这么多", True), (" 财报 营收下滑的原因", True), (" 年报 毛利率为什么下降", False),
    (" 财报里营销服务收入怎么样", False), (" 财报 海外收入为什么增长", False), (" 年报 存货", False),
])
def test_whether_what_it_took_in_and_made_comes_first(text, totals):
    """一句里有一半问整份的、问收入和利润为什么变的，都先看这一期收了多少、赚了多少。"""
    assert asked(text, TODAY).totals is totals


def test_what_happened_around_the_day_it_came_out():
    assert asked(" 财报后为什么大跌", TODAY).around and asked(" 三季报发布前后股价", TODAY).around
    assert not asked(" 财报 前景", TODAY).around and not asked(" 财报里的后付费", TODAY).around


def test_whether_a_period_was_named():
    assert asked(" 三季报 分红", TODAY).dated and asked(" 2025年财报 分红", TODAY).dated
    assert not asked(" 财报 分红", TODAY).dated and not asked(" 最新财报 分红", TODAY).dated


@pytest.mark.parametrize(("text", "timely"), [
    (" 三季报 分红", True), (" 2025年财报 分红", True), (" 最新财报 分红", True), (" 刚发的财报 分红", True),
    (" 上半年业绩", True), (" 去年的财报", True), (" 业绩怎么样", True),
    (" 财报 分红", False), (" 年报 分红", False), (" 季报 分红", False), (" 历年财报 分红", False),
    (" 近三年年报 分红", False),
])
def test_whether_it_is_about_one_moment(text, timely):
    """说了哪一年、哪一季、最近一期的，要的是写那时候的文章。光说「年报」「季报」是在说哪一种文件。"""
    assert asked(text, TODAY).timely is timely


@pytest.mark.parametrize(("text", "longer"), [
    (" 年报 毛利率", True), (" 中报 毛利率", True), (" 半年报 毛利率", True), (" 2025年财报 毛利率", True),
    (" 去年的财报 毛利率", True), (" 财报 毛利率", False), (" 三季报 毛利率", False),
    (" 2025年四季度财报 毛利率", False), (" 2025Q4财报 毛利率", False),
])
def test_whether_a_whole_year_or_half_is_meant(text, longer):
    assert asked(text, TODAY).longer is longer


@pytest.mark.parametrize(("text", "said"), [
    (" 一年赚多少", "一年"), (" 每年卖多少辆", "每年"), (" 近一年赚多少", "近一年"), (" 年收入", "年"),
    (" 一年下来赚多少", "一年下来"), (" 今年一年赚多少", "一年"),
    # 说了是哪一年的、从哪天算起的，不是在问随便哪个整年。
    (" 今年收入", ""), (" 2025年收入", ""), (" 第一年收入", ""), (" 一年前赚多少", ""), (" 三年利润", ""),
    (" 一年内开多少店", ""), (" 一年比一年赚得多", ""), (" 年轻人收入", ""), (" 年报 收入", ""),
])
def test_whether_the_number_of_a_whole_year_is_asked_for(text, said):
    assert "".join(text[start:end] for start, end in by_year(text)) == said


@pytest.mark.parametrize(("text", "titles", "places"), [
    ("分析一下 的财报", CN, [0]),
    (" 财报 毛利率", HK, [0]),
    (" 三季报讲了什么", CN, [0]),
    (" 最近一季财报讲了什么", HK, [0]),
    (" 最新一季财报 游戏", HK, [0]),
    (" 最近的一季业绩怎么样", HK, [0]),
    (" 近三季财报的变化", HK, [0, 1, 2, 3]),
    (" 历年财报", CN, [0, 3, 4, 5]),  # 最近一期，加各年的年报
    (" 近三年年报的变化", CN, [3, 4, 5]),
    (" 最近几个季度的财报", CN, [0, 1, 2, 3]),
    (" 去年的财报讲了什么", CN, [3]),
    (" 今年的财报讲了什么", CN, [0, 1, 2]),
    (" 2025年和2026年的财报", HK, [0, 3]),
])
def test_which_filings_are_read(text, titles, places):
    found = asked(text, TODAY)
    articles = [{"id": place, "title": title} for place, title in enumerate(titles) if found.fits(title)]
    assert [article["id"] for article in found.reading(articles, 4)] == places


def test_every_company_named_gets_its_own_filing():
    articles = [{"id": 1, "title": HK[0]}, {"id": 2, "title": HK[1]}, {"id": 3, "title": "另一家2026年中期业绩公告"},
                {"id": 4, "title": "另一家2025年全年业绩公告"}]
    assert [item["id"] for item in asked("对比 和 最近的财报", TODAY).reading(articles, 4)] == [1, 3]
    assert [item["id"] for item in asked("对比 和 历年财报", TODAY).reading(articles, 4)] == [1, 2, 3, 4]
    assert [item["id"] for item in asked("对比 和 今年的财报", TODAY).reading(articles, 2)] == [1, 3]


@pytest.mark.parametrize("said, cut", [
    (" 财报里营销服务收入", " 财报 营销服务收入"), (" 年报里面电池卖给谁", " 年报 电池卖给谁"),
    (" 三季报中营业收入", " 三季报 营业收入"), (" 财报上外卖亏多少", " 财报 外卖亏多少"),
    (" 财报中心", " 财报中心"), (" 年报上市前", " 年报上市前"), (" 公里里程", " 公里里程"),
])
def test_the_topic_is_kept_apart_from_the_word_inside(said, cut):
    """「财报里营销服务收入」，切词切出来的是「里营」。"""
    assert apart(said) == cut


@pytest.mark.parametrize(("text", "kind", "name", "part"), [
    ("  招股书", PROSPECTUS, "招股书", ""),
    ("  招股说明书里的硬件净利率", PROSPECTUS, "招股说明书里", "硬件净利率"),
    ("  投资者问答", RELATIONS, "投资者问答", ""),
    ("    投资者关系活动记录表 储能", RELATIONS, "投资者关系活动记录表", "储能"),
    ("  调研纪要 海外", RELATIONS, "调研纪要", "海外"),
    ("  电话会", CALL, "电话会", ""),
    ("  财报电话会 云", CALL, "财报电话会", "云"),
    ("  业绩会 毛利率", CALL, "业绩会", "毛利率"),
    ("  电话会议上怎么说毛利率", CALL, "电话会议上", "毛利率"),
    ("  电话会 问答环节 毛利率", CALL, "电话会 问答环节", "毛利率"),
    ("  管理层访谈 汽车", TALK, "管理层访谈", "汽车"),
    ("  公告", UPDATE, "公告", ""),
    ("  最近的公告里回购", UPDATE, "公告里", "回购"),
])
def test_another_kind_of_document_is_named(text, kind, name, part):
    """招股书、投资者问答、逐字稿里不写自己叫什么，要从问题里认出来；剩下的是问里面哪一块。"""
    found = paper(text, TODAY)
    assert (found.kind, found.name, found.asked.whole or found.asked.bare) == (kind, name, not part)
    assert found.asked.whole or found.asked.part.strip() == part


@pytest.mark.parametrize("text", [
    "  业绩会超预期吗", "  机构调研", "  投资者", "  财报 毛利率", "  调研 毛利率", "  三季度业绩公告 毛利率"])
def test_words_that_only_look_like_the_name_of_a_document(text):
    assert paper(text, TODAY) is None


def test_which_of_the_calls_are_meant():
    assert paper("  2025年电话会 关税", TODAY).asked.years == {2025}
    assert paper("  近几次电话会 毛利率", TODAY).asked.several and not paper("  电话会 毛利率", TODAY).asked.several
    assert paper("  2026年9月 投资者问答", TODAY).asked.month == 9


def test_the_name_of_a_figure_is_not_cut_up():
    """「份」「所有」「及」「的」单独写是能省的字，「股份酬金」「所有者权益」「研究及开发费用」里的不是。"""
    names = [name for names in metric._EVERY for name in names if not name.isascii()]
    assert [name for name in names if asked(f" 财报 {name}", TODAY).part.strip() != name] == []
    assert asked(" 财报里9月份的存货和现金", TODAY).part.split() == ["存货", "现金"]
    assert asked(" 非国际财务报告准则净利润", TODAY) is None  # 说的是会计准则，不是这份文件


@pytest.mark.parametrize("said, words, name", [
    ("示例针织年报 毛利率", "示例 针织 毛利率", "示例针织"),
    ("毛利率 示例针织 2025年年报", "毛利率 示例 针织", "示例针织"),
    ("分析一下示例针织最近的财报", "示例 针织", "示例针织"),
    ("看看Samplify最新的财报，毛利率为什么变", "看看 Samplify 毛利率", "Samplify"),
    ("示例航空公司财报 现金流", "示例 航空公司 现金流", "示例航空"),
    ("示例银行年报 净息差", "示例 银行 净息差", "示例银行"),
    # 说的是一类公司的、没写谁的、隔着别的话的。
    ("白酒年报 合同负债", "白酒 合同 负债", ""), ("科技巨头财报 AI 资本开支", "科技 巨头 AI 资本 开支", ""),
    ("互联网公司财报 研发费用", "互联网 研发 费用", ""), ("上市公司财报造假", "上市公司 造假", ""),
    ("好公司的财报长什么样", "好公司", ""), ("毛利率提高的三季报", "毛利率 提高", ""),
    ("三季报 毛利率", "毛利率", ""), ("财报里怎么看护城河", "护城河", ""),
    ("王小明读年报的方法", "王小明 方法", ""), ("示例针织 毛利率", "示例 针织 毛利率", ""),
])
def test_whose_filing_when_no_company_is_recognised(said, words, name):
    assert whose(said, words.split()) == name


def test_what_a_filing_shows_first():
    def first(*bodies: str) -> tuple:
        told = opening([{"ord": at, "heading": "", "body": body} for at, body in enumerate(bodies)])
        return told.at, len(told.lines)

    promise = "本公司董事会保证本公告内容真实、准确、完整，并承担法律责任。"
    table = [f"{name}：2026年 5,472；2025年 4,111" for name in ("收入", "毛利", "净利润")]
    figures = "\n".join(["（人民币千元）", *table])
    assert first(promise, "收入：2026年 5,472；2025年 4,111", figures) == ((2,), 3)
    # 在美国上市的公司用几句话报；收入、利润切在两段里的，两段都摆。
    said = "• 净收入为人民币279亿元，同比减少1.8%。\n• 净利润为人民币84亿元。"
    shops = "\n".join(f"{name}：2026年 5；2025年 4" for name in ("门店", "员工", "城市"))
    assert first(promise, shops, said) == ((2,), 2)
    assert first(promise, "净营业收入为193亿元人民币，同比上升5%。", "净利润为49亿元人民币。") == ((1, 2), 2)
    # 利润表切在三段里，收入在头一段、净利润在末一段的，中间那段的经营利润也摆上。
    parts = [f"（人民币千元）\n{name}：2026年 5,472；2025年 4,111\n{shops}" for name in ("收入", "经营利润", "净利润")]
    assert first(promise, *parts)[1] == 3
    # 哪里都没报的，从头一段写着几行数的看起；一行数都没有，从头看起。
    assert first(promise, shops) == ((1,), 0) and first(promise, "这一段只有话。") == ((0,), 0)


@pytest.mark.parametrize(("title", "of"), [
    ("示例2026年第三季度业绩公告", (2026, 3)), ("示例2026年第二季度及中期业绩公告", (2026, 2)),
    ("示例2026年中期业绩公告", (2026, 2)), ("示例2026年半年度报告", (2026, 2)), ("示例2025年年度报告", (2025, 4)),
    ("示例2025年全年业绩公告", (2025, 4)), ("示例2027财年第一季度报告（截至2026年9月）", None),
    # 公告打头是哪天登的，说的是后面那一季。
    ("示例公告（2026年1月20日，2025年第四季度及全年之最新营运表现）", (2025, 4)),
    ("示例公告（2026年4月20日，2026年首季度客户数据）", (2026, 1)),
    ("示例公告（2025年10月20日，2025年三季度客户数据）", (2025, 3)),
    ("示例公告（2026年11月10日，建议分拆芯片业务）", None),
])
def test_which_quarter_a_title_is_about(title, of):
    assert period(title) == of


# 一家港股公司登的：两份财报，和一三季度、年底说卖得怎么样的公告，新的在前。
SOLD = (
    "示例公告（2026年10月27日，2026年第三季度最新业务状况）", "示例2026年中期业绩公告",
    "示例公告（2026年4月21日，2026年第一季度最新业务状况）", "示例2025年全年业绩公告",
    "示例公告（2026年1月20日，2025年第四季度及全年最新业务状况）",
    "示例公告（2025年10月21日，2025年第三季度最新业务状况）")
THIRD, HALF, FIRST, YEAR, FOURTH, BEFORE = SOLD


def standing(text: str, titles=SOLD) -> list[str]:
    """问的是这几份里的哪几份。"""
    found = asked(text, TODAY)
    held = [{"title": title} for title in titles if found.fits(title)]
    return [article["title"] for article in up_to_now(held, text, found)]


@pytest.mark.parametrize(("text", "titles"), [
    # 没有财报的那一季，看公告。
    (" 三季度业绩", [THIRD, BEFORE]), (" 三季报", [THIRD, BEFORE]), (" 一季报", [FIRST]),
    (" 2025年三季度业绩", [BEFORE]),
    # 最近的数在公告里；后来的财报出了，前面几季的不用再看。
    (" 业绩怎么样", [THIRD, HALF, YEAR]), (" 最近业绩怎么样", [THIRD, HALF, YEAR]),
    # 点名要财报的、问赚了多少的，看财报。
    (" 财报", [HALF, YEAR]), (" 最近的财报", [HALF, YEAR]), (" 中报", [HALF]), (" 最近业绩 利润", [HALF, YEAR]),
    (" 三季度业绩 利润多少", []),
    # 那一季有财报的，公告跟在它后面，问里面一块的才看。
    (" 去年四季度业绩", [YEAR]), (" 去年四季度业绩 直营流水", [YEAR, FOURTH]),
    (" 最近业绩 海外", [THIRD, HALF, YEAR, FOURTH]),
])
def test_an_announcement_stands_in_for_the_report_of_its_quarter(text, titles):
    assert standing(text) == titles


def test_a_warning_comes_before_the_report_it_is_about():
    """年报没出，先登一份说亏了多少；年报出了就不用看了。别的公告不算业绩。"""
    warning, deal = "示例公告（2026年2月13日，盈利预警）", "示例公告（2026年2月5日，收购一家菜场）"
    before = [warning, deal, "示例2025年第三季度业绩公告"]
    assert standing(" 最近业绩 利润", before) == [warning, before[-1]]
    after = ["示例2025年全年业绩公告", *before]
    assert standing(" 最近业绩 利润", after) == [after[0], before[-1]]


def test_what_an_announcement_shows_first():
    """头几句报了数的：一个牌子一节，一节一句。"""
    said = "二零二六年第{}，{}的零售金额比去年同期{}。"
    chunks = [
        {"body": "本公告只说两个牌子，不包括联营公司的业务。"},
        {"body": said.format("三季度", "橙子牌", "录得中单位数的负增长")},
        {"body": said.format("三季度", "葡萄牌", "录得低单位数的负增长")},
        {"body": said.format("三季度", "别的牌子", "录得25-30%的正增长")},
        {"body": "零售金额是和顾客成交的钱。门店共 6,099 家。"},
    ]
    told = news(chunks)
    assert told.at == (1, 2, 3) and [line[10:13] for line in told.lines] == ["橙子牌", "葡萄牌", "别的牌"]
    # 问上半年、全年的，先看说这个的。
    chunks[4]["body"] = said.format("二季度及上半年", "橙子牌", "多了一成，也就是10%")
    assert news(chunks, longer=True).at == (4,) and news(chunks).at == (1, 2, 3)
    assert news([{"body": "公司换了一位首席执行官。"}]) == Report((0,), ())


@pytest.mark.parametrize(("said", "why"), [
    ("收入为什么下滑", True), ("毛利率提升原因", True), ("怎么做到零库存", True), ("靠什么赚钱", True),
    ("why margins fell", True), ("海外业务怎么样", False), ("怎么看库存", False), ("如何看待分红", False),
    ("毛利率", False), ("how much cash", False), ("showroom", False),
])
def test_whether_it_asks_why(said, why):
    assert asks_why(said) is why


TABLE = [["理想汽车", "LI"], ["小鹏汽车", "小鹏"], ["宁德时代"], ["中国平安", "平安保险"], ["平安银行"], ["中信证券"],
         ["农业银行", "农行"]]
ELSEWHERE = [["中信银行"], ["中信建投"], ["宁德"], ["新农业股份"]]


@pytest.mark.parametrize(("typed", "full"), [
    ("理想财报", "理想汽车财报"), ("理想 2025年三季报 毛利率", "理想汽车 2025年三季报 毛利率"),
    ("分析一下理想最近的财报", "分析一下理想汽车最近的财报"), ("理想去年的年报", "理想汽车去年的年报"),
    ("理想招股书里怎么讲研发", "理想汽车招股书里怎么讲研发"), ("宁德 投资者问答", "宁德时代 投资者问答"),
    ("小鹏和理想的财报", "小鹏和理想汽车的财报"), ("理想和小鹏的财报", "理想汽车和小鹏的财报"),
    # 说的不是它；两家都这么叫，表外还有别家；说的是一类公司；没说要看财报。
    *((same, same) for same in (
        "不理想的财报", "财报不理想怎么办", "平安财报", "中信财报", "农业财报", "汽车财报", "理想汽车财报",
        "理想状态下的毛利率", "理想的生意是什么"))])
def test_a_short_name_in_front_of_a_filing_is_the_company(typed, full):
    """「理想」平时多半不是在说车；跟着「财报」的，又只有一家这样开头，说的就是它。"""
    known = [(at, at + len(name)) for name in ("理想汽车", "小鹏") if (at := typed.find(name)) >= 0]
    assert spelled_out(typed, known, TABLE, ELSEWHERE) == full


@pytest.mark.parametrize(("typed", "full"), [
    ("橙子业绩", "橙子业绩怎么样"), ("橙子 业绩？", "橙子 业绩怎么样"), ("橙子的业绩", "橙子的业绩怎么样"),
    *((same, same) for same in ("业绩", "橙子业绩会", "橙子游戏业绩", "橙子业绩怎么样", "橙子三季度业绩", "橙子")),
])
def test_a_company_and_its_results_ask_how_it_went(typed, full):
    known = [(at, at + 2)] if (at := typed.find("橙子")) >= 0 else []
    assert how_it_went(typed, known) == full


def test_this_year_means_the_latest_before_any_report_of_it_is_out():
    """过了元旦问「今年赚了多少」：新一年的财报一份都还没有，要的是最近那一份。五月起照旧按年份认。"""
    january, may = (asked(" 今年的业绩怎么样", date(2027, month, 1)) for month in (1, 5))
    assert (january.years, january.latest, january.several) == (frozenset(), True, False)
    assert (may.years, may.latest) == (frozenset({2027}), False)
    assert asked(" 去年的业绩怎么样", date(2027, 1, 1)).years == {2026}
