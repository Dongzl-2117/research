"""几种问法的回答：原话换成库里的原字，数字、作者、日期、式子逐句核对，核不过的改一遍（ask_quotes）。"""

import pytest

from researchlib import ask_quotes as quotes

PASSAGES = [
    {
        "n": 1, "author": "方伟", "date": "2025-03-02", "title": "仓储店的账",
        "text": "开市客的毛利率只有 11%，\n运营费用率 9%。会员费一年收 46 亿美元，几乎全是利润。",
        "before": "山姆在中国开了 50 家店。", "after": "",
    },
    {
        "n": 2, "author": "段永平", "date": "2024-08-27", "title": "回复",
        "text": "我还没搞懂为什么他们可以这么便宜，看懂了再说。“便宜”两个字背后是效率。",
    },
    {"n": 3, "author": "方伟", "date": "2025-05-01", "title": "续费", "text": "北美续费率 92.7%，会员 8140 万。"},
]
AUTHORS = {"方伟", "段永平"}


def _review(text, given=""):
    return quotes.review(text, PASSAGES, AUTHORS, given=given)


def _problems(text, given=""):
    return [problem for issue in _review(text, given)[1] for problem in issue["problems"]]


@pytest.mark.parametrize(("written", "clean"), [
    ("甲[12：「原话在这里」]。", "甲[12「原话在这里」]。"),
    ("甲[12 “原话在这里”]。", "甲[12「原话在这里」]。"),
    ("甲【12】，乙[3、5]。", "甲[12]，乙[3][5]。"),
    ("甲[1, 2,3]。", "甲[1][2][3]。"),
    ("甲[12「他说「好」」]。", "甲[12「他说「好」」]。"),
])
def test_near_misses_of_the_marks_are_read_as_marks(written, clean):
    assert quotes.normalize(written) == clean


def test_marks_can_be_stripped_or_reduced_to_plain_numbers():
    text = "费用率 9%[1「运营费用率 9%」]，一年 650 美元[算：65/0.1=650][3]。"
    assert quotes.plain(text) == "费用率 9%，一年 650 美元。"
    assert quotes.numbered(text) == "费用率 9%[1]，一年 650 美元[3]。"
    assert quotes.cited(text) == [1, 3]


@pytest.mark.parametrize("tail", ["[", "[1", "[12「写到一半", "[算：65/0", "[算"])
def test_a_half_written_mark_at_the_end_is_held_back(tail):
    assert quotes.finished_part("费用率 9%[1]。毛利率" + tail) == "费用率 9%[1]。毛利率"
    assert quotes.finished_part("写完了[1]。") == "写完了[1]。"
    # 最后一行里写完的标记，后面的字照样留着。
    whole = "靠会员费[1「会员费几乎全是利润」]，续费率高[2]。算得出来[算：65/0.1=650]"
    assert quotes.finished_part(whole) == whole
    assert quotes.finished_part(whole + "，再写[3「半句") == whole + "，再写"


def test_quotes_are_replaced_by_the_exact_words_in_the_library():
    # 少了空格和标点、换行处粘在一起：按字找到，换成库里的原样，补上收尾的句号。
    text, counts = quotes.settle("账很薄[1「开市客的毛利率只有11%运营费用率9%」]。", PASSAGES)
    assert text == "账很薄[1「开市客的毛利率只有 11%，运营费用率 9%。」]。" and counts["kept"] == 1
    # 上文、下文里的也算这一条的。
    assert quotes.settle("[1「山姆在中国开了50家店」]", PASSAGES)[0] == "[1「山姆在中国开了 50 家店。」]"
    # 编号写错、原话在别的资料里：改编号。
    text, counts = quotes.settle("他没买[3「我还没搞懂为什么他们可以这么便宜」]。", PASSAGES)
    assert text == "他没买[2「我还没搞懂为什么他们可以这么便宜」]。" and counts["moved"] == 1
    # 差一两个字：换成最像的那一句。
    text, counts = quotes.settle("他没买[2「我还没有搞懂为什么他们可以这么的便宜，看懂了再说」]。", PASSAGES)
    assert text == "他没买[2「我还没搞懂为什么他们可以这么便宜，看懂了再说。」]。" and counts["close"] == 1


@pytest.mark.parametrize(("say", "found"), [
    ("due to higher tariffs关税", "due to higher tariffs〔关税〕"),  # 画线画到「关税」，后括号也算进去
    ("due to higher tariffs〔关税", "due to higher tariffs〔关税〕"),
    ("due to higher tariffs", "due to higher tariffs"),
    ("税〕 in North America", "〔关税〕 in North America"),
    ("tariffs关税 in North", "tariffs〔关税〕 in North"),
])
def test_a_line_never_stops_inside_the_chinese_put_beside_a_word(say, found):
    text = "Margin〔毛利率〕 fell, due to higher tariffs〔关税〕 in North America."
    start, end = quotes.span(say, text)
    assert text[start:end] == found


def test_invented_quotes_fall_back_to_a_plain_citation():
    draft = "便宜[2「低价是一种信仰，也是一种能力」]。没有的[9]。编的[9「没有这一条资料」]。"
    text, counts = quotes.settle(draft, PASSAGES)
    assert text == "便宜[2]。没有的。编的。"
    assert counts == {"kept": 0, "moved": 0, "close": 0, "dropped": 2, "unknown": 1}


def test_skipped_words_stay_marked_and_long_quotes_stop_at_a_sentence():
    assert quotes.find_say("毛利率只有11%……几乎全是利润", PASSAGES[0]["text"]) == "毛利率只有 11%……几乎全是利润。"
    assert quotes.find_say("几乎全是利润……毛利率只有11%", PASSAGES[0]["text"]) is None
    long = [{"n": 1, "text": "这一句话一共有二十来个字用来凑长度的。" * 20}]
    say = quotes.marks(quotes.settle(f"长[1「{long[0]['text']}」]", long)[0])[0]["say"]
    assert len(say) <= quotes.SAY_MAX and say.endswith("。")


def test_a_sentence_written_again_with_new_figures_can_be_found():
    this_year = "本年度新开门店 1,350 家（2025 年：980 家），主要来自县城。老店照旧。"
    last_year = "本年度新开门店980家（2024年：1,200家），主要来自县城。"
    assert quotes.find_say(last_year, this_year) is None
    assert quotes.find_say(last_year, this_year, refigured=True) == this_year.removesuffix("老店照旧。")
    assert quotes.find_say(last_year.replace("县城", "省城"), this_year, refigured=True) is None


def test_lines_joined_into_one_keep_the_space_between_english_sentences():
    text = "Sales grew on demand for umbrellas.\nThe segment lost less.\n雨伞卖得多了。\n主要因为雨多\n毛利率 5%"
    assert quotes.find_say("umbrellas. The segment lost less", text) == "umbrellas. The segment lost less"
    assert quotes.find_say("雨伞卖得多了主要因为雨多毛利率5%", text) == "雨伞卖得多了。主要因为雨多 毛利率 5%"


def test_labels_bold_dashes_and_empty_openers_are_cleaned_but_quotes_are_left_alone():
    text = "【事实】毛利率 **11%**——比同行低[1「毛利率——只有 11%」]。值得注意的是，费用率 9%[1]。"
    assert quotes.tidy(text) == "毛利率 11%，比同行低[1「毛利率——只有 11%」]。费用率 9%[1]。"
    kept = "站不住：它**永远**——不会涨价｜2024 年涨过\n|---|:-:|\n---"
    assert quotes.tidy(kept) == kept
    # 从哪到哪的「—」念「到」，不能变成并列的两个数。
    assert quotes.tidy("2019—2021 年，净利率 3%—5%。") == "2019到2021 年，净利率 3%到5%。"


def test_nothing_is_left_between_two_marks():
    """12-23 回答 75：「是年费的 5 倍[算：…]，[算：…]。」，标记印出来不占地方，页面上成了「5 倍，。」。"""
    assert quotes.tidy("是年费的 5 倍[算：3300*0.1=330]，[算：330/65=5.08]。") == (
        "是年费的 5 倍[算：3300*0.1=330][算：330/65=5.08]。"
    )
    assert quotes.tidy("多 13 元[1]、 [2「贵，很多」]；[3]，费用少。") == "多 13 元[1][2「贵，很多」][3]，费用少。"
    for whole in ("毛利 12%[1]，费用 9%[2]。", "，[1]，后面。", "| 88[1] | 9[2] |\n| --- | --- |"):
        assert quotes.tidy(whole) == whole


def test_a_table_gets_the_line_under_its_heading_and_empty_cells_stay_empty():
    """12-23「讲懂开市客」：表头下面那道线漏了，页面上是一堆竖线；没有数的一格写的「—」成了一个逗号。"""
    assert quotes.tidy("看表。\n\n| 零售商 | 毛利率 |\n| 永辉 | — |\n| 甲 | 9%[1] |\n\n完。") == (
        "看表。\n\n| 零售商 | 毛利率 |\n| --- | --- |\n| 永辉 | |\n| 甲 | 9%[1] |\n\n完。"
    )
    for whole in ("| 甲 | 乙 |\n|:--|--:|\n| 1 | 2 |", "| 只有一行 |", "| | 甲 |\n| - | - |\n| 店 | 3 |\n| 人 | 9 |"):
        assert quotes.tidy(whole) == whole


@pytest.mark.parametrize("text", [
    "65/0.1=650", "2544亿/3800=6700万", "2544亿/3800=6600多万", "1.1^10*25/50=1.3", "48/74=65%",
    "18-5-7-2-1=3", "(300-65)×8140万=191亿", "10/3≈3",
    # 一个标记里写了几个；千分位的逗号不是分隔。
    "100-12=88；100-25=75；12-9=3", "100-12=88，12-9=3", "1，000*2=2000",
    "20%-12%=8个百分点", "20-12=8个百分点",
])
def test_right_sums_pass(text):
    assert quotes.sum_problem(text) == ""


@pytest.mark.parametrize(("text", "said"), [
    ("65/0.1=640", "算错了，左边等于 650"),
    ("10/3=3", "算错了"),
    ("65/0.1", "看不懂"),
    ("1/0=3", "看不懂"),
    ("9^9^9=1", "看不懂"),
    ("100-12=88；12-9=4", "「12-9=4」算错了"),
    ("20%-12%=7个百分点", "算错了"),
    ("__import__('os')=1", "看不懂"),
])
def test_wrong_or_unreadable_sums_are_named(text, said):
    assert said in quotes.sum_problem(text)


def test_numbers_must_be_in_the_cited_passage():
    assert _problems("毛利率 11%[1]，会员 8140 万[3]。") == []
    assert _problems("毛利率 13%[1]。") == ["数字 13% 在标的出处里找不到"]
    # 题目里给的数、前面核过的数、式子算出来的数不用再标。
    assert _problems("他说的 100 倍站不住[2]。", given="它能涨 100 倍") == []
    assert _problems("续费率 92.7%[3]。到了 92.7% 就很难再高。") == []
    assert _problems("一年要花 650 美元[算：65/0.1=650]。") == []


def test_rounded_numbers_and_either_way_of_writing_a_loss_are_accepted():
    source = [{"n": 1, "text": "市值 1749 亿元，自由现金流-21亿美元，毛利率 12.4%。", "author": "", "date": ""}]
    assert quotes.review("市值 1750 亿元上下[1]，自由现金流是负 21 亿美元[1]。", source, [])[1] == []
    # 差出百分之一的、单位不对的，照样挑出来。
    [issue] = quotes.review("市值 1700 亿元[1]，毛利率 12%[1]，自由现金流负 21 亿元[1]。", source, [])[1]
    assert len(issue["problems"]) == 3


def test_plain_spoken_numbers_are_not_mistaken_for_wrong_ones():
    """12-23 写泡泡玛特那篇，规则把好懂的话都挑出来，模型照着改回一串指标。同一个数换个讲法不算错。"""
    source = [
        {"n": 1, "author": "方伟", "date": "2025-08-20", "title": "两家的账",
         "text": "青石的毛利率 32.4%，白鹭 70.3%。青石去年收入 187.1 亿元，净利率 23.9%，新款定价 129，"
                 "近一年股价跌了 58.2%。"},
        {"n": 2, "author": "方伟", "date": "2025-09-01", "title": "货架", "text": "超市里 1\n60 块钱 3 瓶的洗发水。"},
    ]
    for text in (
        "每收 100 元，青石剩下约 32 元毛利，白鹭是 70 元[1]。",
        "一个新款卖 129 元[1]，股价比最高点低 58%[1]。",
        "投进去 333 亿元，一年赚回 77 亿元[1][算：333*0.231=77]，回报率 23%。",
        "| 年份 | 收入（亿元） | 净利率 |\n| --- | --- | --- |\n| 2024 年 | 187.1[1] | 23.9%[1] |",
        "160 元 3 瓶的洗发水也上了架[2]。",
    ):
        assert quotes.review(text, source, [])[1] == [], text
    # 真对不上的照样挑出来。
    [issue] = quotes.review("每收 100 元，青石剩下 45 元毛利，一个新款卖 139 元[1]。", source, [])[1]
    assert issue["wrong"] == ["数字 45元 在标的出处里找不到", "数字 139元 在标的出处里找不到"]


def test_a_number_with_its_unit_in_the_heading_gets_its_citation_in_its_own_cell():
    source = [{"n": 4, "author": "方伟", "date": "2025-08-20", "title": "青石的收入",
               "text": "青石洗衣的收入从 45 亿元涨到 187.1 亿元。"}]
    table = "| 青石洗衣 | 门店 | 收入（亿元） |\n| --- | --- | --- |\n| 青石 2025 年 | 没公布 | 187.1 |"
    text, issues = quotes.review(table, source, [])
    assert issues == [] and text.endswith("| 青石 2025 年 | 没公布 | 187.1[4] |")


def test_a_forgotten_citation_is_filled_in_from_the_passage_that_has_it():
    text, issues = _review("北美会员续费率到了 92.7%，运营费用率 9%[1]。")
    assert text == "北美会员续费率到了 92.7%[3]，运营费用率 9%[1]。" and issues == []


def test_a_filled_in_citation_stays_inside_its_table_cell():
    row = "| 开市客 | 毛利率 11% | 运营费用率 9% |"
    text, issues = quotes.review(f"| 公司 | 毛利 | 费用 |\n| --- | --- | --- |\n{row}", PASSAGES, [])
    assert issues == [] and text.split("\n")[2] == "| 开市客 | 毛利率 11%[1] | 运营费用率 9%[1] |"
    # 同一处已经标着的不再标一遍。
    assert quotes._insert("毛利率 11%[1]，很低", "11%", "[1]") == "毛利率 11%[1]，很低"
    assert quotes._insert("| 甲 | 十一 |", "11", "[2]") == "| 甲 | 十一[2] |"


def test_a_table_read_from_a_picture_lends_its_units_to_the_numbers_under_them():
    """12-23 回答 76：图里的表头写「营收(亿美元)」，格子里只有 2,520，正文写「2520 亿美元」被说成找不到。"""
    table = "公司 | 营收(亿美元) | 毛利率 | 门店\n开市客 | 2,520 | ~12.5% 极低 | 89\n沃尔玛 | 6,810 | 24.1% | ~10,500"
    passages = [{"n": 1, "author": "方伟", "date": "2026-06-18", "text": f"核心指标\n{table}"}]
    _text, issues = quotes.review("开市客卖出 2520 亿美元[1]，沃尔玛 6810 亿美元[1]。", passages, [])
    assert issues == []
    _text, issues = quotes.review("开市客卖出 2250 亿美元[1]。", passages, [])
    assert "2250" in issues[0]["problems"][0]
    assert quotes._under_headers("没有表的一段。") == ""


def test_a_date_in_the_source_may_have_blanks_in_it():
    passages = [{"n": 1, "date": "2025-12-14", "text": "截止到2025 年 11 月 23 日的一季，同店销售增长 6.4%。"}]
    assert quotes.review("2025年11月23日截止的一季，同店涨了 6.4%[1]。", passages, [])[1] == []
    _text, issues = quotes.review("2025年11月24日截止的一季，同店涨了 6.4%[1]。", passages, [])
    assert issues[0]["problems"] == ["日期 2025年11月24日和标的出处对不上"]


def test_a_repeated_title_line_is_dropped_but_section_headings_stay():
    assert quotes.tidy("# 讲懂开市客这门生意\n\n开头。\n\n## 门店\n正文。") == "开头。\n\n## 门店\n正文。"
    assert quotes.tidy("## 门店\n正文。") == "## 门店\n正文。"
    assert quotes.tidy("开头。\n# 门店") == "开头。\n# 门店"
    # 不带井号的，和题目一字不差才算题目。
    title = "讲懂开市客这门生意"
    for first in (title, f"**{title}**", "讲懂 开市客 这门生意。"):
        assert quotes.tidy(f"{first}\n\n开头。\n\n## 门店\n正文。", title) == "开头。\n\n## 门店\n正文。"
    assert quotes.tidy("开市客开的是仓库。\n\n正文。", title) == "开市客开的是仓库。\n\n正文。"
    assert quotes.tidy(title, title) == title and quotes.tidy("？\n\n正文。", "？！") == "？\n\n正文。"


def test_a_table_may_be_sourced_by_the_sentences_around_it():
    """出处和算式常写在表格前后的句子里，不一格一格标。12-23 试写的一张账目表就因为这个被改坏过。"""
    table = "| 每 100 美元 | 进货 | 毛利 | 费用 | 剩下 |\n| - | - | - | - | - |\n| 开市客 | 89 | 11% | 9% | 2 |"
    sums = "进货和剩下的是算出来的[算：100-11=89；11-9=2]。"
    assert _problems(f"把 100 美元拆开，毛利率 11%[1]。\n\n{table}\n\n{sums}") == []
    # 同一段里算过的，后一句拿来用也不用再标。
    assert _problems("剩下的是算出来的[算：100-11=89]。每卖 100 美元，89 美元是进货的钱。") == []
    # 隔了一节的不算；周围也没有的，照样挑出来。费用那一格有一条资料写着，当场补上。
    text, [issue] = _review(f"毛利率 11%[1]。\n\n## 账目\n\n{table}\n\n没有出处。")
    assert issue["problems"] == [f"数字 {n}美元 在标的出处里找不到" for n in (89, 2)] and "| 11% | 9%[1] | 2 |" in text


def test_a_paragraph_may_use_the_sums_of_the_table_beside_it():
    """正文先说「进货花掉 89 元」，式子写在下面那张表里：不用在正文里再抄一遍。"""
    table = ("| 每收 100 元 | 进货 | 店面和工资 | 剩下 |\n| --- | --- | --- | --- |\n"
             "| 开市客 | 89[算：100-11=89] | 9[1] | 2[算：11-9=2] |")
    assert _problems(f"每收 100 元，进货花掉 89 元，店面和工资 9 元。\n\n{table}") == []
    assert _problems(f"{table}\n\n每收 100 元，进货花掉 89 元。") == []
    # 表里也没有的数照样挑出来；隔了一段、隔了小标题的不算挨着。
    assert _problems(f"每收 100 元，进货花掉 78 元。\n\n{table}") == ["数字 78元 在标的出处里找不到"]
    for between in ("中间隔着一段。", "## 账目"):
        said = _problems(f"每收 100 元，进货花掉 89 元。\n\n{between}\n\n{table}")
        assert said == ["数字 89元 在标的出处里找不到"]


FILING = {
    "n": 4, "author": "公司财报", "date": "2026-03-25", "title": "某公司2025年全年业绩公告", "heading": "综合损益表",
    "official": True,
    "text": "〔第 2 页〕\n（截至12月31日止年度，人民币千元）\n收益：2025年 50,000,000；2024年 40,000,000\n"
            "销售成本：2025年 (20,000,000)；2024年 (17,000,000)\n"
            "年内（亏损）╱溢利：2025年 14,000,000；2024年 (9,600,000)",
}


def test_numbers_from_a_filing_are_checked_in_the_units_people_write():
    """12-23 试写 77 停在这里：财报换算过单位的数后面多带一个「约」，核对的程序不认得，整篇丢了。"""
    evidence = quotes.Evidence([*PASSAGES, FILING])

    def problems(text):
        _text, issues = quotes.review(text, [*PASSAGES, FILING], AUTHORS, evidence=evidence)
        return [problem for issue in issues for problem in issue["problems"]]

    assert problems("2025 年收入 500 亿元，前一年 400 亿元，多了 25%[4][算：500/400-1=25%]。") == []
    assert problems("2025 年净赚 140 亿元，前一年亏了 96 亿元[4]。") == []
    assert problems("2025 年收入 560 亿元[4]。") == ["数字 560亿元 在标的出处里找不到"]
    # 每收 100 元怎么分：式子里用亿元，表上是千元。
    account = ("| 每收 100 元 | 做货 | 别的开支和税 | 剩下 |\n| --- | --- | --- | --- |\n"
               "| 2025 年 | 40[算：200/500*100=40] | 32 | 28[算：140/500*100=28] |")
    assert problems(f"2025 年的账[4]。\n\n{account}") == []


def test_words_from_an_english_filing_are_quoted_without_the_chinese_added_to_them():
    english = {**FILING, "n": 5, "title": "某公司2026财年第三季度报告（截至2026年6月）", "heading": "管理层讨论与分析",
               "text": "〔第 9 页〕\nGross margin percentage〔毛利率〕 increased to 47.5% due to a better product mix."}
    exact = "Gross margin percentage increased to 47.5% due to a better product mix"
    for said in ("Gross margin percentage〔毛利率〕 increased to 47.5% due to a better product mix", exact,
                 "gross margin percentage increased to 47.5% due to better product mix"):
        text, _counts = quotes.settle(f"毛利率涨到 47.5%[5「{said}」]。", [*PASSAGES, english])
        assert text.replace(".」", "」") == f"毛利率涨到 47.5%[5「{exact}」]。"


def test_a_table_of_how_a_hundred_is_split_has_to_add_up():
    """「每收 100 元」的表，页面照着画成条：加起来不到 100，就是漏了一块。"""
    def found(row):
        return _problems(f"| 每卖 100 美元 | 进货 | 店面和工资 | 剩下 |\n| --- | --- | --- | --- |\n| 开市客 | {row} |")

    # 费用率 9% 写在资料里，剩下的写了算式，进货那一格是 100 减出来的，不用再标。
    assert found("89 | 9[1] | 2[算：11-9=2]") == []
    assert found("80[算：100-20=80] | 9[1] | 0") == ["这一行加起来是 89，要等于 100：漏了哪一块就补上，或者并进别的格"]
    # 一位数也核：资料里的费用率是 9%。
    assert found("89 | 6[1] | 5") == [f"数字 {n}美元 在标的出处里找不到" for n in (89, 6, 5)]


def test_passages_about_the_same_thing_are_found_by_the_words_they_share():
    passages = [
        {"n": 4, "text": "对手的进货价比开市客高三个点还多，照开市客的价钱卖，卖一件亏一件。"},
        {"n": 7, "text": "开市客的停车场要够大，进货的卡车才掉得过头。"},
        {"n": 9, "text": "会员费一年收 46 亿美元，几乎全是利润。", "after": "续费率高，靠的是进门就省钱。"},
    ]
    evidence = quotes.Evidence(passages)
    asked = "对手的进货价就不止开市客这 3%\n进货价和净利为什么能放在一起比？照它的价钱卖会怎样？"
    assert evidence.near(asked) == [4, 7]
    assert evidence.near(asked, skip=[4]) == [7] and evidence.near(asked, most=1) == [4]
    # 上下文里写着的也算；一个字对都没有的不凑数。
    assert evidence.near("续费率高靠的是什么？") == [9] and evidence.near("What about Meta?") == []


def test_sentences_must_not_lean_on_the_quote_beside_them():
    quote = "[1「会员费几乎全是利润」]"
    leads = ("它的账是这样算的", "芒格这样形容", "他解释过原因", "创始人就这么说过",
             "段永平说", "芒格早就提醒过：", "他称")
    for sentence in leads:
        assert any("引出旁边的原话" in item for item in _problems(f"{sentence}{quote}。")), sentence
    assert any("「有人」" in item for item in _problems(f"有人把它看成收租{quote}。"))
    # 「他把后果推到极致。」：不到十来个字，说的是哪回事全在旁边的原话里。
    for sentence in ("他把后果推到极致", "这家店的规矩很硬"):
        assert any("引出旁边的原话" in item for item in _problems(f"{sentence}{quote}。")), sentence
    assert _problems(f"他把后果推到极致：商品白送也行，钱从会员费里赚{quote}。") == []
    assert _problems("这家店的规矩很硬[1]。") == []


def test_stubs_that_only_introduce_a_quote_are_dropped_and_the_quote_stays():
    quote = "[1「会员费几乎全是利润」]"
    rest = f"续费的人九成以上。\n\n段永平说{quote}。\n\n年费涨了，芒格说会员也没有走{quote}。"
    assert quotes.drop_stubs(f"利润靠年费[2]。段永平说{quote}。{rest}") == f"利润靠年费[2]{quote}。{rest}"
    table = f"| 甲 |\n| --- |\n| 他说{quote} |\n\n## 他说"
    assert quotes.drop_stubs(table) == table


def test_a_quote_already_copied_into_the_sentence_is_not_shown_twice():
    say = "[1「会员费几乎全是利润」]"
    assert quotes.tidy(f"他写“会员费，几乎全是利润”{say}。年费涨过两次{say}。") == (
        f"他写“会员费，几乎全是利润”[1]。年费涨过两次{say}。"
    )


def test_an_explanation_in_brackets_is_given_once():
    text = "护城河（别人抢不走的优势）很深。\n\n它的{}来自会员（2024 年）。\n\n会员（2024 年）还在涨。"
    assert quotes.tidy(text.format("护城河（别人抢不走的优势）")) == text.format("护城河")
    # 表格里每行都写的说明、原话里的字都不动。
    row = "| 甲（按人民币计） |\n| --- |\n| 乙（按人民币计） |\n[1「它（别人抢不走的优势）」]（别人抢不走的优势）"
    assert quotes.tidy(row) == row


def test_a_guests_words_are_not_the_authors():
    """采访里受访的人说的，写成作者的看法算对不上，题目点了这位作者的名也要核；写清楚是谁在问、谁在答的不算。"""
    guest = {**PASSAGES[0], "author": "Ben Thompson", "guest": "Mary Nelson", "alone": True}

    def wrong(text: str, *items: dict) -> list[str]:
        _text, issues = quotes.review(text, list(items), ["Ben Thompson", "方伟"], given="Thompson 怎么看会员店")
        return [problem for issue in issues for problem in issue["wrong"]]

    said = "标的出处是采访里Mary Nelson说的，不是Ben Thompson说的"
    assert wrong("Thompson 说会员费几乎全是利润[1]。", guest) == [said]
    assert wrong("Ben Thompson 看好它：会员费几乎全是利润[1]。", guest) == [said]
    for right in ("Mary Nelson 告诉 Thompson，会员费几乎全是利润[1]。", "Thompson 采访时听到，会员费几乎全是利润[1]。",
                  "会员费几乎全是利润[1]。"):
        assert wrong(right, guest) == []
    # 两个人的话都有的一段、另外还标着他自己写的一处，算他说的。
    assert wrong("Thompson 说会员费几乎全是利润[1]。", {**guest, "alone": False}) == []
    own = {**PASSAGES[0], "n": 2, "author": "Ben Thompson"}
    assert wrong("Thompson 说会员费几乎全是利润[1][2]。", guest, own) == []


def test_what_the_author_quotes_is_not_his_own_view():
    """作者整段引来的报道，写成他的看法算对不上；写清楚是谁的报道、是他引的不算。"""
    item = {**PASSAGES[0], "author": "Ben Thompson", "borrowed": "文中引自 Bloomberg"}

    def wrong(text: str, *items: dict) -> list[str]:
        _text, issues = quotes.review(text, list(items), ["Ben Thompson", "方伟"], given="Thompson 怎么看会员店")
        return [problem for issue in issues for problem in issue["wrong"]]

    said = "标的出处是Ben Thompson在文章里引来的别人的话（文中引自 Bloomberg），不是Ben Thompson自己说的"
    assert wrong("Thompson 认为会员费几乎全是利润[1]。", item) == [said]
    for right in ("彭博报道说，会员费几乎全是利润[1]。", "Thompson 引彭博的报道说，会员费几乎全是利润[1]。",
                  "Thompson 引用了彭博：会员费几乎全是利润[1]。", "会员费几乎全是利润[1]。"):
        assert wrong(right, item) == [], right
    own = {**PASSAGES[0], "n": 2, "author": "Ben Thompson"}
    assert wrong("Thompson 认为会员费几乎全是利润[1][2]。", item, own) == []


def test_authors_dates_style_and_headings():
    assert _problems("段永平说会员费几乎全是利润[1]。") == ["标的出处不是段永平写的"]
    assert _problems("2025 年 3 月 5 日他算过这笔账[1]。") == ["日期 2025 年 3 月 5 日和标的出处对不上"]
    assert _problems("2025 年 3 月 2 日他算过这笔账[1]。") == []
    assert any("先否定再肯定" in item for item in _problems("它卖的不是货，而是会员资格[1]。"))
    assert any("自问自答" in item for item in _problems("为什么它能这么便宜？"))
    assert any("这意味着" in item for item in _problems("这意味着利润全靠会员费[1]。"))
    # 读者要看的是生意：资料有没有写、数字从哪里来，都不写进文章。
    for sentence in ("费用率是运营口径，毛利率资料未给出[1]。", "数字来自[1][2]。", "按资料里的标准，它能赚钱[1]。",
                     "靠这套筛选，资料说新店一年内都能盈利[1]。"):
        assert any("别写资料怎么说" in item for item in _problems(sentence)), sentence
    for sentence in ("这些数据来自劳工部的统计[1]。", "公司没有披露这一块的数字[1]。", "它把用户资料卖给广告商[1]。"):
        assert _problems(sentence) == [], sentence
    # 库里有好几位作者，光写「作者」不知道是哪一位。
    for sentence in ("作者估计这要花几百亿元[1]。", "差了十倍，作者写文时拿它和对手比[1]。"):
        assert any("写名字" in item for item in _problems(sentence)), sentence
    for sentence in ("几位作者都写过它[1]。", "三位作者算的账不一样[1]。", "签约的作者把版权交给它[1]。",
                     "这个形象的原作者把版权卖给了它[1]。"):
        assert _problems(sentence) == [], sentence
    for heading in ("## 为什么便宜", "## 会员费：利润的来源", "## 它贵吗？"):
        assert any("小标题" in item for item in _problems(heading)), heading
    assert _problems("## 会员费和利润\n### 方伟") == []


def test_a_period_later_than_its_source_is_a_wrong_conversion():
    source = {"n": 1, "author": "方伟", "date": "2021-02-02", "title": "季报", "text": "上季度涨价了，开店 12 家。"}

    def late(answer):
        _text, issues = quotes.review(answer, [source], ["方伟"])
        return [problem for issue in issues for problem in issue["wrong"]]

    assert late("到 2021 年四季度，价格涨了[1]。") == [
        "2021 年四季度比标的出处（2021-02-02）还晚。资料里的「上季度」「去年」要按它写的日期换算"
    ]
    for sentence in ("2021 年 3 月价格涨了[1]。", "2021 年下半年价格涨了[1]。", "2021年第2季度价格涨了[1]。"):
        assert late(sentence), sentence
    # 连着几句出自同一条，只标在后面那句：前面那句也照它查，改的时候把它的原文带上。
    _text, issues = quotes.review("按 2021 年 6 月的价格，它值 12 亿元。账上有 12 亿元[1]。", [source], ["方伟"])
    assert [issue["refs"] for issue in issues if "还晚" in "".join(issue["wrong"])] == [[1]]
    # 出处写的时候已经到了的、谈往后的、只写到年的、表格里起止的月份，都不算。
    for sentence in ("2020 年四季度价格涨了[1]。", "2021 年 2 月价格涨了[1]。", "公司预计 2021 年四季度涨价[1]。",
                     "这份合同签到 2022 年[1]。", "| 2020 年 8 月到 2021 年 3 月 | 涨价[1] |",
                     "2021 年四季度价格涨了。"):
        assert late(sentence) == [], sentence


def test_a_month_has_to_be_when_the_source_was_written_or_named_in_it():
    sources = [
        {"n": 1, "text": "我还没有搞懂谁在买，先不动。", "author": "方伟", "date": "2025-06-10"},
        {"n": 2, "text": "20 倍买进，一年能赚 8%。去年 9 月贵得多。", "author": "方伟", "date": "2026-04-06"},
        {"n": 3, "text": "Fiscal year ended September 30, 2026", "author": "SEC", "date": "2026-11-02"},
    ]

    def off(sentence):
        _text, issues = quotes.review(sentence, sources, ["方伟"])
        return [problem for issue in issues for problem in issue["wrong"]]

    assert off("方伟在 2024 年 6 月还没搞懂谁在买[1]。") == ["2024 年 6 月和标的出处（2025-06-10 写的）对不上"]
    assert off("2025 年 12 月按 20 倍买，一年能赚 8%[2]。") == ["2025 年 12 月和标的出处（2026-04-06 写的）对不上"]
    # 前一句的出处标在后一句上，照那条查。
    assert off("他 2025 年 1 月就买了。一年能赚 8%[2]。") == ["2025 年 1 月和标的出处（2026-04-06 写的）对不上"]
    # 出处就是那时候写的（差一个月以内）、里面提到那个月的、两处各对一条的，都对。
    for sentence in ("方伟在2025年6月还没搞懂谁在买[1]。", "2026 年 3 月按 20 倍买，一年能赚 8%[2]。",
                     "2025 年 9 月贵得多[2]。", "他 2025 年 6 月还没搞懂[1]，2026 年 4 月按 20 倍买进[2]。",
                     "到 2026 年 9 月为止的一年里，它收了更多的钱[3]。", "2024 年 6 月他还没有开始写。"):
        assert off(sentence) == [], sentence


def test_suggested_questions_verdicts_and_the_rewritten_claim_are_not_checked():
    text = "站不住：它不是超市而是印钞机｜费用没算\n\n## 改过的说法\n它一年赚 99 亿。\n\n## 接着问\n- 它贵在哪里？"
    assert _review(text) == (text, [])


@pytest.mark.parametrize(
    "pieces",
    [
        # 12-23 回答 92：在书名中间断成两句，前半句改写过，后半句「》和《讣告》」还留在后面。
        ["看得最多的有《谁害怕中国模型？》和《讣告》[1]。", "前一篇讲芯片。"],
        ["他写完了。", "《为什么便宜？》讲的是进货。"],
        ["客人问“贵不贵？会不会涨？”", "店员说不会。"],
        ["他喊「太便宜了！」，又买了一箱[1]。", "第二天再来。"],
        ["会员费不退（开卡一年内除外。没用过的也算）。", "续费另说。"],
        ["少了一半的《书名？", "后面照样断。", "下一句。"],
    ],
)
def test_titles_and_quoted_speech_stay_in_one_sentence(pieces):
    line = "".join(pieces)
    assert [line[start:end] for start, end in quotes.sentences(line)] == pieces


def test_a_question_somebody_asked_is_not_a_rhetorical_one():
    assert _problems("看得最多的是《谁害怕中国模型？》[1]。") == []
    assert _problems("老人站在机器前面问“要按哪一个？”[1]") == []
    asked = "看得最多的是《谁害怕中国模型？》。"
    assert quotes.closest_sentence("看得最多的一篇是《谁害怕中国模型？》", f"开头。{asked}后面。")[1] == asked


def test_repair_replaces_only_the_flagged_sentences():
    table = "| | 甲 | 乙 |\n|---|---|---|\n| 会员 | 9999 万[3] | 5000 万 |"
    text = f"毛利率 11%[1]。费用率 13%[1]。\n\n{table}\n\n段永平早就买了[1]。"
    checked, issues = _review(text)
    assert checked == text and len(issues) == 3
    messages = quotes.repair_messages("讲懂开市客这门生意", checked, issues, PASSAGES)
    assert "数字 13% 在标的出处里找不到" in messages[1]["content"] and "运营费用率 9%" in messages[1]["content"]
    reply = '好的：{"1": "费用率 9%[1]。", "2": "会员 8140 万", "3": "", "9": "多出来的"}'
    fixes = quotes.parse_fixes(reply, len(issues))
    assert set(fixes) == {1, 2, 3}
    fixed, changed = quotes.apply_fixes(checked, issues, fixes)
    # 表格那一行改完少了竖线，不用；整句没根据的删掉。
    assert changed == 2 and "费用率 9%[1]。" in fixed and table in fixed and "早就买了" not in fixed


def test_a_repair_that_drops_a_sum_gets_it_back_while_its_number_stands():
    """12-23 回答 76：核对时式子丢了，2.83 亿就没了出处，下一步照资料改回了少写一位的 2803 万。"""
    was = "一家店一年收 2.83 亿美元[算：2520/891=2.83]，全球第一[1]。"
    _text, issues = quotes.review("开头。\n\n" + was + "\n\n后面。", PASSAGES, [])
    issue = {"line": 2, "start": 0, "end": len(was), "sentence": was}

    def repaired(new):
        return quotes.apply_fixes("开头。\n\n" + was + "\n\n后面。", [issue], {1: new})[0].split("\n")[2]

    assert issues == []
    assert repaired("开市客一家店一年收 2.83 亿美元，在全球排第一[1]。") == (
        "开市客一家店一年收 2.83 亿美元[算：2520/891=2.83]，在全球排第一[1]。"
    )
    # 数改了、式子换了写法的，照改好的来。
    for new in ("一家店一年收 46 亿美元，全球第一[1]。", "一家店一年收 2.83 亿美元[算：2520/891=2.828]，全球第一[1]。"):
        assert repaired(new) == new


def test_a_repair_never_prints_an_excuse():
    line = "| 开市客 | 99 | 12% |"
    issues = [{"line": 0, "start": 0, "end": len(line), "sentence": line, "refs": [], "problems": ["x"]}]
    assert quotes.apply_fixes(line, issues, {1: "| 开市客 | 出处未给出 | 12% |"}) == (line, 0)
    assert quotes.apply_fixes(line, issues, {1: "| 开市客 |  | 12% |"}) == ("| 开市客 |  | 12% |", 1)


@pytest.mark.parametrize("reply", ["", "没有 JSON", '{"1": ', '["1"]', '{"1": 3}'])
def test_unusable_repairs_change_nothing(reply):
    assert quotes.parse_fixes(reply, 3) == {}
    issues = [{"line": 0, "start": 0, "end": 3, "sentence": "原样。", "refs": [], "problems": ["x"]}]
    assert quotes.apply_fixes("原样。", issues, {}) == ("原样。", 0)


def test_long_runs_of_punctuation_do_not_hang_the_checks():
    text = "……" * 3000 + "。" * 3000 + "[" * 500 + "「" * 500
    quotes.settle(text, PASSAGES)
    quotes.tidy(text)
    _review(text)
