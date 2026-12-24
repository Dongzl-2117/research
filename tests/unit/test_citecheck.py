from researchlib.citecheck import check_answer, passage_numbers, sentence_label, split_claims, unmatched_numbers

CITATIONS = [
    {
        "n": 1,
        "title": "腾讯的广告库存",
        "heading": "广告",
        "text": "腾讯的广告加载率还在提升，视频号是新的库存，广告收入同比增长 21%。",
        "author": "方伟",
        "date": "2025-03-12",
    },
    {
        "n": 2,
        "title": "茅台批价",
        "heading": "",
        "text": "飞天茅台的批价回到 2,300 元附近，渠道库存大约 1.5 个月。",
        "author": "乘风破浪",
        "date": "2025-06-02",
    },
]
AUTHORS = ["方伟", "乘风破浪", "孤独进化体"]


def test_split_claims_keeps_refs_after_the_full_stop():
    claims = split_claims("方伟认为视频号是新库存[1]。乘风破浪看批价。[2]\n- 第三点没有出处。")
    assert claims == [("方伟认为视频号是新库存[1]。", [1]), ("乘风破浪看批价。[2]", [2])]


def test_a_faithful_answer_has_no_flags():
    answer = (
        "方伟在 2025-03-12 认为视频号是腾讯新的广告库存，广告收入增长 21%[1]。\n"
        "乘风破浪说飞天茅台批价在 2300 元附近，渠道库存约 1.5 个月[2]。"
    )
    assert check_answer(answer, CITATIONS, AUTHORS) == []


def test_wrong_numbers_authors_dates_and_refs_are_flagged():
    answer = (
        "方伟认为广告收入增长 35%[1]。\n"
        "方伟说飞天茅台批价在 2300 元附近[2]。\n"
        "乘风破浪在 2024-01-05 提到渠道库存约 1.5 个月[2]。\n"
        "苹果的定价权很强[3]。\n"
        "作者说「视频号已经超过朋友圈」[1]。\n"
        "美团外卖的骑手成本和补贴节奏都在变化[1]。"
    )
    flags = check_answer(answer, CITATIONS, AUTHORS)
    problems = [" ".join(flag["problems"]) for flag in flags]
    assert any("35%" in item for item in problems)
    assert any("不是方伟写的" in item for item in problems)
    assert any("2024-01-05" in item for item in problems)
    assert any("不存在的出处 [3]" in item for item in problems)
    assert any("引号里" in item for item in problems)
    assert any("几乎没有一样的说法" in item for item in problems)
    assert all("[" not in flag["sentence"] for flag in flags)


def test_years_quarters_and_small_counts_are_not_checked():
    answer = "2025 年 Q3 方伟提到 3 个变化：视频号是新的库存[1]。"
    assert check_answer(answer, CITATIONS, AUTHORS) == []


def test_decimal_numbers_with_year_like_length_do_not_crash():
    """95.2 长度是 4，旧逻辑会当成年份去 int() 直接炸。"""
    answer = "方伟提到批价大约 95.2 元，渠道库存约 1.5 个月[2]。"
    flags = check_answer(answer, CITATIONS, AUTHORS)
    problems = " ".join(" ".join(flag["problems"]) for flag in flags)
    # 95.2 不在出处里，应被标出；关键是不要 500。
    assert "95.2" in problems


ENGLISH = [
    {
        "n": 1,
        "title": "互补品的价格",
        "heading": "Aggregation",
        "text": (
            "Once again: demand for a product increases when the price of its complements decreases. "
            "The company sold forty-seven million units, and margins expanded to 31%."
        ),
        "author": "Ben Thompson",
        "date": "2024-05-06",
    },
]


def test_untranslated_english_passages_are_not_flagged_for_wording():
    """所引段落是没译的英文：中文转述和译成中文的引语字对字比不了，不算对不上。"""
    answer = (
        "互补品越便宜，需求越大[1]。\n"
        "作者的原话是「互补品价格下降时，产品需求上升」[1]。\n"
        "公司卖出 4700 万台，利润率升到 31%[1]。"
    )
    assert check_answer(answer, ENGLISH, ["Ben Thompson"]) == []


def test_english_passages_still_check_numbers_and_english_quotes():
    answer = (
        "公司卖出 5200 万台[1]。\n"
        "作者说「margins collapsed to 12%」[1]。\n"
        "作者说“demand for a product increases when the price of its complements decreases”[1]。"
    )
    flags = check_answer(answer, ENGLISH, ["Ben Thompson"])
    problems = [" ".join(flag["problems"]) for flag in flags]
    assert len(flags) == 2
    assert "数字 5200万 不在所引段落里" in problems[0]
    assert "数字 12% 不在所引段落里" in problems[1] and "引号里" in problems[1]


def test_spelled_out_english_numbers_match_digits():
    passage = [{**ENGLISH[0], "text": "They shipped forty-seven units, two hundred and five stores, a million users."}]
    answer = "卖了 47 台，开了 205 家店，有 1000000 个用户[1]。"
    assert check_answer(answer, passage, []) == []


def test_quotes_differing_only_in_particles_are_not_flagged():
    passage = [{**CITATIONS[0], "text": "开市客认为有限的选择会导致更高的销售额，这是它的新模式。"}]
    answer = "作者认为「有限选择会导致更高销售额」[1]。"
    assert check_answer(answer, passage, AUTHORS) == []
    rewritten = "作者认为「选择越少卖得越多」[1]。"
    flags = check_answer(rewritten, passage, AUTHORS)
    assert flags and "引号里" in " ".join(flags[0]["problems"])


def test_numbers_with_a_different_scale_are_compared_by_value():
    """英文写 $3.2 billion、47M，中文回答写 32 亿、4700 万：同一个数不算对不上，差了量级的照样标。"""
    passage = [{**ENGLISH[0], "text": "Revenue was $3.2 billion, up from $470M, with 1.5bn users and 250k stores."}]
    answer = "收入 32 亿美元，去年是 4.7 亿美元，用户 15 亿，门店 25 万家[1]。"
    assert check_answer(answer, passage, []) == []
    wrong = "收入 3.2 亿美元[1]。"
    flags = check_answer(wrong, passage, [])
    assert flags and "3.2亿" in flags[0]["problems"][0]
    # 中文段落里数和量级之间夹了字，照字面也算对上。
    chinese = [{**CITATIONS[0], "text": "视频号去年带来 4700多万 的广告收入，今年预计 3.2个亿。"}]
    assert check_answer("广告收入 4700 万，今年 3.2 亿[1]。", chinese, AUTHORS) == []


def test_dates_listed_without_repeating_the_year_are_checked_as_dates():
    """「2026-03-18/09-01」是同一年的两个日期：后一个补上年份按日期核对，月和日不当成数字。"""
    citations = [
        {"n": 1, "title": "开市客", "text": "它的模式是结构性的低成本。", "author": "方伟", "date": "2026-03-18"},
        {"n": 2, "title": "开市客", "text": "结构性的低成本，不靠差异化。", "author": "方伟", "date": "2026-09-01"},
    ]
    assert check_answer("方伟在 2026-03-18/09-01 都把它归为结构性的低成本[1][2]。", citations, AUTHORS) == []
    assert check_answer("方伟在 2026-03-18、09-01 都这么说[1][2]。", citations, AUTHORS) == []
    flags = check_answer("方伟在 2026-03-18/09-02 都把它归为结构性的低成本[1][2]。", citations, AUTHORS)
    assert flags[0]["problems"] == ["日期 2026-09-02 和所引段落对不上"]
    # 后面跟着量级、单位的是数的范围，照旧按数字查。
    flags = check_answer("方伟在 2026-03-18/10-20 亿元之间都这么说[1][2]。", citations, AUTHORS)
    assert "数字 10 不在所引段落里" in flags[0]["problems"]


def test_list_numbers_months_and_split_numbers_are_not_false_alarms():
    """分点序号、只写月份、两位年份不当数字核；原文里用换行隔开的两个数不粘在一起。"""
    body = "腾讯游戏收入增长很快，去年收入 100\n2024 年继续增长"
    cited = [{"n": 3, "author": "方伟", "date": "2024-12-05", "text": body}]
    assert check_answer("10. 方伟认为腾讯游戏收入增长很快[3]", cited, ["方伟"]) == []
    assert check_answer("（12）方伟认为腾讯游戏收入增长很快[3]", cited, ["方伟"]) == []
    assert check_answer("方伟在12月认为腾讯游戏收入增长很快[3]", cited, ["方伟"]) == []
    assert check_answer("方伟在24年认为腾讯游戏收入增长很快[3]", cited, ["方伟"]) == []
    assert check_answer("腾讯游戏去年收入为100[3]", cited, ["方伟"]) == []
    # 真的对不上照样报。
    flags = check_answer("腾讯游戏去年收入为120[3]", cited, ["方伟"])
    assert flags and "数字 120 不在所引段落里" in flags[0]["problems"]
    flags = check_answer("10. 腾讯游戏去年收入为1002024[3]", cited, ["方伟"])
    assert flags and "1002024" in flags[0]["problems"][0]


def test_parenthesized_financial_cells_have_the_reported_sign():
    # OCR 把表格按竖线分列；末列没有外侧竖线。带括号的金额与正文里的注释、附注号区别处理。
    table = "摊销调整 | (5,867) | （.82） | ($782)\n其他 (3) | 167 | .02 | 0"
    cited = [{"n": 1, "text": table}]
    for correct, wrong in [("−5,867", "+5,867"), ("−0.82", "+0.82"), ("−782美元", "+782美元")]:
        assert not check_answer(f"摊销调整为{correct}[1]。", cited, [])
        assert check_answer(f"摊销调整为{wrong}[1]。", cited, [])
    notes = [{"n": 1, "text": "当期利润（12万元）列在附注 (17)。脚注(19) | 备注文字"}]
    assert not check_answer("利润为12万元，见附注17和19[1]。", notes, [])
    assert check_answer("利润为−12万元[1]。", notes, [])
    edge = [{"n": 1, "text": "(3.75) | (+2.25) | (-1.25)\n(17)"}]
    assert not check_answer("各项为−3.75、+2.25、−1.25，见附注17[1]。", edge, [])


def test_note_numbers_in_tables_are_not_accounting_losses():
    for note in ("附注", "Note", "脚注编号"):
        cited = [{"n": 1, "text": note + " | (17)"}]
        assert not check_answer("见附注17[1]。", cited, [])
        assert check_answer("调整金额为−17[1]。", cited, [])
    cited = [{"n": 1, "text": "| 项目 | Note | 2025年金额 |\n|---|---|---|\n| 摊销调整 | (17) | (782) |"}]
    assert not check_answer("见附注17，当期摊销为−782[1]。", cited, [])
    assert check_answer("见附注17，当期摊销为+782[1]。", cited, [])


def test_financial_evidence_preserves_precision_units_and_direction():
    cases = [
        ("同比增长12%", "同比增长12倍"), ("毛利率为12%", "毛利率为12.5%"),
        ("同比增长12%", "同比下降12%"), ("现金流为+12.5%", "现金流为−12.5%"),
        ("毛利率提高12个百分点", "毛利率提高12%"), ("收入32亿美元", "收入32亿人民币"),
    ]
    for claim, source in cases:
        assert check_answer(claim + "[1]。", [{"n": 1, "text": source}], []), (claim, source)
    assert not check_answer("同比下降12%[1]。", [{"n": 1, "text": "同比为−12%"}], [])


def test_uncited_statement_is_flagged_separately_from_headings_and_no_evidence():
    flags = check_answer("## 交易情况\n资料不足。\n公司已经退市。", [], [])
    assert [(flag["sentence"], flag["refs"]) for flag in flags] == [("公司已经退市。", [])]


def test_basis_points_compare_as_points_and_currency_does_not_cross():
    for said in ("25基点", "25个基点", "0.25百分点", "25 basis points"):
        assert check_answer("毛利率提高0.25个百分点[1]。", [{"n": 1, "text": f"毛利率提高{said}。"}], []) == []
    assert check_answer("成本增加12元[1]。", [{"n": 1, "text": "成本增加12美元。"}], [])


def test_signed_amounts_and_single_digit_foreign_currency_are_evidence():
    cited = [{"n": 1, "text": "Free cash flow was -$3, compared with HKD 7 in the previous release."}]
    assert not check_answer("自由现金流为−3美元[1]。", cited, [])
    assert not check_answer("上次披露的现金流为7港元[1]。", cited, [])
    for wrong in ("$3", "€7", "7日元", "£7"):
        assert check_answer(f"现金流为{wrong}[1]。", cited, [])


def test_punctuation_inside_a_cited_quote_does_not_detach_its_numbers():
    citation = [{"n": 7, "text": "上半年营收同比下降3.7%；净利润下降13.7%。"}]
    for opening, closing in [("「", "」"), ("“", "”"), ('"', '"')]:
        statement = f"他引用{opening}上半年营收同比下降3.7%；净利润下降13.7%。{closing}说明业绩走势。[7]"
        assert split_claims(statement) == [(statement, [7])]
        assert check_answer(statement, citation, []) == []
        flags = check_answer(statement.replace("13.7%", "13.7"), citation, [])
        assert len(flags) == 1 and flags[0]["refs"] == [7]
        assert flags[0]["problems"] == ["回答写作 13.7，出处中相同数值带百分号，请核对单位"]


def test_final_punctuation_inside_a_quote_keeps_the_following_sentence_separate():
    one = "原文写「先看收入。再看利润！」[1]"
    two = "另一篇持不同意见。[2]"
    assert split_claims(one + " " + two) == [(one, [1]), (two, [2])]
    broken = "原文写「没有闭引号。"
    assert split_claims(broken + two, include_uncited=True) == [(broken, []), (two, [2])]


SHARED = [
    {
        "n": 1,
        "title": "硬折扣",
        "heading": "",
        "before": "王小明：硬折扣的核心目标是高周转。",
        "text": (
            "商品毛利率限制在13-14%以内，未来能不能稳定赚 100 亿，轻乳茶大约3块钱左右每杯，"
            "2024 年净利润 34.0 亿元。"
        ),
        "author": "李四",
        "date": "2026-04-07",
    }
]


def test_clauses_before_a_trailing_ref_are_checked_against_it():
    # 出处写在整句末尾：分号前面的分句、行首加粗的小结都按这个出处核，不报「没有标注出处」。
    answer = "- **口径：毛利率压得很低。** 商品毛利率限制在 13%-14% 以内；一年能不能稳定赚 100 亿元是底线[1]。"
    assert check_answer(answer, SHARED, ["李四"]) == []
    wrong = "商品毛利率限制在 20% 以内；一年能不能稳定赚 100 亿元是底线[1]。"
    assert [flag["problems"] for flag in check_answer(wrong, SHARED, ["李四"])] == [["数字 20% 不在所引段落里"]]


def test_headings_and_notes_about_coverage_need_no_source():
    answer = (
        "**一、会员费才是利润来源**\n"
        "- 商品毛利率限制在 13%-14% 以内[1]。\n"
        "**覆盖说明**：资料只覆盖李四本人，时间从 2025-04 到 2026-10；没有其他作者的独立评论。\n"
        "这说明低价靠的是周转。"
    )
    flags = check_answer(answer, SHARED, ["李四"])
    assert [flag["sentence"] for flag in flags] == ["这说明低价靠的是周转。"]
    # 交代资料范围的话带着要核的数，照旧提示。
    assert check_answer("资料里它一年赚 350 亿元。", SHARED, ["李四"])[0]["problems"] == ["这句没有标注出处"]


def test_ranges_spoken_units_and_omitted_yuan_read_the_same_on_both_sides():
    answer = "毛利率在 13%～14% 之间，轻乳茶原料约 3 元一杯，稳定利润看 100亿元[1]。"
    assert check_answer(answer, SHARED, ["李四"]) == []
    # 出处写的是别的币种、或者小数目碰巧同值，不算对上。
    dollars = [dict(SHARED[0], text="未来能不能稳定赚 100 亿美元，库存 5 个月。")]
    assert check_answer("稳定利润看 100亿元[1]。", dollars, ["李四"])[0]["problems"] == ["数字 100亿元 不在所引段落里"]
    assert check_answer("一杯卖 5元[1]。", dollars, ["李四"])[0]["problems"] == ["数字 5元 不在所引段落里"]


def test_an_amount_after_a_year_is_not_read_as_a_date():
    # 以前「2024年34.0亿元」被读成日期 2024-34-00，34.0 亿这个数反而没核。
    assert check_answer("李四说 2025年净利润130.8亿元[1]。", SHARED, ["李四"])[0]["problems"] == [
        "数字 130.8亿元 不在所引段落里"
    ]
    assert check_answer("李四说 2024年34.0亿元[1]。", SHARED, ["李四"]) == []
    assert check_answer("李四在 2026.4.7 说过，2024年34.0亿元[1]。", SHARED, ["李四"]) == []


def test_words_from_the_question_and_names_in_context_are_not_flagged():
    # 「王小明：」在这段的前文里，不报「所引段落不是王小明写的」；问题里的说法加引号不算引原文。
    answer = "王小明认为硬折扣的“第一原则”是高周转[1]。"
    problems = check_answer(answer, SHARED, ["李四", "王小明"])[0]["problems"]
    assert problems == ["引号里的「第一原则」在所引段落里找不到"]
    assert check_answer(answer, SHARED, ["李四", "王小明"], question="硬折扣的第一原则是什么？") == []


# 12-23 以前的回答每句开头的标签：【事实】【观点·作者】【推断】。
def test_inference_without_a_source_is_not_flagged_but_facts_still_are():
    answer = (
        "### 支持\n"
        "- 【观点·方伟】方伟在 2025-03-12 认为视频号是腾讯新的广告库存[1]。\n"
        "- 【推断】这说明广告收入的增长还没到头。\n"
        "- 【事实】飞天茅台的批价回到了高位。\n"
    )
    flags = check_answer(answer, CITATIONS, AUTHORS)
    assert [flag["sentence"] for flag in flags] == ["【事实】飞天茅台的批价回到了高位。"]
    assert flags[0]["problems"] == ["这句没有标注出处"]


def test_inference_label_variants_and_the_clause_after_a_semicolon():
    answer = (
        "**【推断】** 渠道的压力会先传到批价上；经销商会先减少进货。\n"
        "[推断] 库存周转会放慢。\n"
        "（推断）提价窗口可能推后。"
    )
    assert check_answer(answer, CITATIONS, AUTHORS) == []


def test_numbers_in_an_inference_are_still_checked():
    # 带了出处的推断照样核数字；只是换了说法不报「几乎没有一样的说法」。
    cited = "【推断】按 35% 的增速算，库存周转会继续放慢，经销商备货意愿下降[1]。"
    assert check_answer(cited, CITATIONS, AUTHORS)[0]["problems"] == ["数字 35% 不在所引段落里"]
    assert check_answer(cited.replace("35%", "21%"), CITATIONS, AUTHORS) == []
    # 不带出处的推断写了数，数字没处核，要回原文看。
    uncited = check_answer("【推断】明年批价会到 2,600 元。", CITATIONS, AUTHORS)
    assert uncited[0]["problems"] == ["推断里的数字 2600元 没有出处"]


def test_a_labeled_fact_with_unrelated_wording_is_still_flagged():
    answer = "【事实】苹果手机在印度的出货量大幅上升，供应链迁移加快[1]。"
    assert check_answer(answer, CITATIONS, AUTHORS)[0]["problems"] == ["和所引段落几乎没有一样的说法"]


def test_the_author_named_in_an_opinion_label_must_match_the_cited_passage():
    answer = "【观点·乘风破浪】视频号是新的广告库存[1]。"
    assert check_answer(answer, CITATIONS, AUTHORS)[0]["problems"] == ["所引段落不是乘风破浪写的"]


def test_labels_are_recognised_in_the_ways_the_model_wrote_them():
    assert sentence_label("- **【推断】**这说明……") == "推断"
    assert sentence_label("1. 【观点：方伟】……") == "观点"
    assert sentence_label("推断：没有括号的不算标签") == ""


# ---- 财报：表上按千元、百万元列数，答案里写成亿元 ----------------------------------------------

FILINGS = [
    {
        "n": 1,
        "title": "示例食品2026年中期业绩公告",
        "heading": "合并利润表",
        "text": (
            "〔第 12 页〕\n（截至6月30日止六个月，人民币千元）\n收入：2026年 2,830,123；2025年 2,512,004\n"
            "经营亏损：2026年 (112,340)；2025年 (98,765)\n存货周转天数（天）：2026年 201；2025年 83"
        ),
        "author": "公司财报",
        "date": "2026-08-20",
    },
    {
        "n": 2,
        "title": "示例科技2026年第三季度报告",
        "heading": "主要财务数据",
        "text": (
            "〔第 2 页〕\n（人民币元）\n营业收入：本报告期 129,131,041,234.56；本报告期比上年同期增减变动幅度(%) 5.47\n"
            "基本每股收益（元/股）：本报告期 1.23\n分部收入为人民币43,507百万元。"
        ),
        "author": "公司财报",
        "date": "2026-10-28",
    },
    {"n": 3, "title": "一篇文章", "heading": "", "text": "他说收入 2,830,123 左右，比去年好。", "author": "方伟",
     "date": "2026-08-20"},
]


def _problems(sentence: str) -> list[str]:
    return [problem for flag in check_answer(sentence, FILINGS, AUTHORS) for problem in flag["problems"]]


def test_filing_numbers_are_converted_by_the_unit_in_the_table_name():
    for sentence in (
        "【事实】2026年上半年收入 28.3 亿元，上年同期 25.1 亿元[1]。",
        "【事实】收入 28.30 亿元[1]。",
        "【事实】收入 2,830,123 千元[1]。",
        "【事实】经营亏损 1.12 亿元[1]。",
        "【事实】存货周转天数从 83 天升到 201 天[1]。",
        "【事实】第三季度营业收入 1,291.3 亿元，同比增长 5.5%[2]。",
        "【事实】基本每股收益 1.23 元[2]。",
        "【事实】分部收入 435.07 亿元，也就是约 435 亿元[2]。",
    ):
        assert _problems(sentence) == [], sentence


CURRENCIES = [
    {
        "n": 1, "title": "示例零售2026年第三季度业绩公告", "heading": "简明合并经营状况表", "author": "公司财报",
        "date": "2026-11-12",
        "text": (
            "〔第 20 页〕\n（以百万计，每股数据除外）\n"
            "净收入合计：2026年9月30日 人民币 309,593；2026年9月30日 美元 46,177\n"
            "每股基本净利润：2026年9月30日 人民币 1.52；2026年9月30日 美元 0.23\n"
            "长期美元应付票据的非流动部分：2026年9月30日 人民币 14,120\n"
            "2025年 人民币 299,059；2026年 人民币 309,593"
        ),
    },
    {
        "n": 2, "title": "示例汽车2026年第三季度业绩公告", "heading": "财务摘要", "author": "公司财报",
        "date": "2026-11-18",
        "text": "〔第 3 页〕\n（人民币十亿元）\n总收入：2026年 24.28；2025年 20.38；按年比 19.1%",
    },
]


def _currency_problems(sentence: str) -> list[str]:
    return [problem for flag in check_answer(sentence, CURRENCIES, AUTHORS) for problem in flag["problems"]]


def test_columns_in_two_currencies_share_the_scale_of_the_table():
    """千元、百万元写在表名里，币种写在列名里。行名里的「美元应付票据」不是单位。"""
    for sentence in (
        "【事实】第三季度净收入 3,095.9 亿元，约 461.8 亿美元[1]。",
        "【事实】每股基本净利润 1.52 元，约 0.23 美元[1]。",
        "【事实】长期美元票据 141.2 亿元[1]。",
        "【事实】收入从 2,990.6 亿元增加到 3,095.9 亿元[1]。",
        "【事实】第三季度总收入 242.8 亿元，同比增长 19.1%[2]。",
    ):
        assert _currency_problems(sentence) == [], sentence
    for sentence, number in (
        ("【事实】第三季度净收入 309.6 亿元[1]。", "309.6亿元"),
        ("【事实】第三季度净收入 3,095.9 亿美元[1]。", "3095.9亿美元"),
        ("【事实】长期美元票据 141.2 亿美元[1]。", "141.2亿美元"),
        ("【事实】第三季度总收入 24.28 亿元[2]。", "24.28亿元"),
    ):
        assert any(number in problem for problem in _currency_problems(sentence)), sentence


AMERICAN = [
    {
        "n": 1, "title": "示例电子2026财年第三季度报告（截至2026年6月）", "heading": "财务报表 › 利润表",
        "author": "公司财报", "date": "2026-07-31",
        "text": (
            "〔第 1 页〕\n（In millions, except per-share amounts〔百万美元〕）\n"
            "Total net sales〔净销售收入合计〕：2026年6月27日止三个月 5,900；2025年6月28日止三个月 5,263\n"
            "Diluted〔摊薄每股收益〕：2026年6月27日止三个月 $1.85；2025年6月28日止三个月 $1.57\n"
            "Gross margin percentage〔毛利率〕 was 47.5%, and inventories〔存货〕 fell to $4.1 billion in the quarter."
        ),
    },
    {
        "n": 2, "title": "示例商城2026年第三季度业绩公告", "heading": "业绩要点", "author": "公司财报",
        "date": "2026-11-19",
        "text": (
            "〔第 1 页〕\nTotal revenues〔收入〕 in the quarter were RMB118,021.4 million (US$¹16,621.0 million), "
            "an increase of 9% from the same quarter of 2025."
        ),
    },
    {
        "n": 3, "title": "示例仓储2026财年年度报告（截至2026年8月）", "heading": "会员费", "author": "公司财报",
        "date": "2026-10-07",
        "text": "〔第 26 页〕\n〔单位：百万美元〕\nMembership fees〔会员费收入〕：2026 $5,907；2025 $5,323",
    },
]


def _american_problems(sentence: str) -> list[str]:
    return [problem for flag in check_answer(sentence, AMERICAN, AUTHORS) for problem in flag["problems"]]


def test_filings_in_english():
    """美股：单位和行名后面配的中文写在〔〕里，正文写 million、billion，注的编号会夹在币种和数之间。"""
    for sentence in (
        "【事实】这个季度收入 59 亿美元，上年同期 52.6 亿美元[1]。",
        "【事实】摊薄每股收益 1.85 美元[1]。",
        "【事实】毛利率 47.5%，存货降到 41 亿美元[1]。",
        "【事实】收入 1,180 亿元，约 166 亿美元，同比增长 9%[2]。",
        "【事实】会员费收了 59.1 亿美元，上一年 53.2 亿美元[3]。",
        # 摘原话时配的中文带不带都对得上。
        "【事实】公司说「Gross margin percentage was 47.5%, and inventories fell to $4.1 billion」[1]。",
        "【事实】公司说「Gross margin percentage〔毛利率〕 was 47.5%」[1]。",
    ):
        assert _american_problems(sentence) == [], sentence
    for sentence, number in (
        ("【事实】这个季度收入 59 亿元[1]。", "59亿元"), ("【事实】存货降到 4.1 亿美元[1]。", "4.1亿美元"),
        ("【事实】收入约 166 亿元[2]。", "166亿元"),
    ):
        assert any(number in problem for problem in _american_problems(sentence)), sentence
    assert _american_problems("【事实】公司说「Gross margin percentage was very strong」[1]。")


def test_an_amount_in_the_text_is_read_by_the_unit_beside_it():
    """正文里只写了数的金额，单位配在后面：「to $1,412〔百万美元〕」。"""
    known = passage_numbers({"text": "〔第 21 页〕\nMembership fee revenue increased 6% to $1,412〔百万美元〕."})
    for right in ("会员费收入 14.12 亿美元", "会员费收入约 14.1 亿美元", "会员费收入涨了 6%"):
        assert unmatched_numbers(right, known) == []
    for wrong in ("会员费收入 1.412 亿美元", "会员费收入 1412 万美元", "会员费收入 14.12 亿元"):
        assert unmatched_numbers(wrong, known), wrong


def test_a_wrong_scale_or_digit_from_a_filing_is_still_flagged():
    for sentence, number in (
        ("【事实】收入 28.9 亿元[1]。", "28.9亿元"),
        ("【事实】收入 283 亿元[1]。", "283亿元"),
        ("【事实】收入 28.3 亿美元[1]。", "28.3亿美元"),
        ("【事实】分部收入 453 亿元[2]。", "453亿元"),
        # 作者文章里的数没有表名，不按财报的单位换。
        ("【事实】收入 28.3 亿元[3]。", "28.3亿元"),
    ):
        assert any(number in problem for problem in _problems(sentence)), sentence


def test_amounts_written_in_thousands_and_millions_are_read():
    from researchlib.financial_evidence import numbers

    def values(text: str) -> list[tuple]:
        return [(int(number.value), number.unit) for number in numbers(text)]

    assert values("收入人民币43,507百万元") == [(43_507_000_000, "元")]
    assert values("成本 2,830千元") == [(2_830_000, "元")]
    assert values("回购 12百万股")[0][0] == 12_000_000
    assert values("NT$989.92 billion，约 9,899.2 亿新台币") == [(989_920_000_000, "TWD")] * 2
    # 币种写在前面、后面又跟着「元」的，是前面那种钱。
    assert values("新台币9,899.2亿元，港币33百万元") == [(989_920_000_000, "TWD"), (33_000_000, "HKD")]
    # 后面跟的不是钱、股、人：不是数位。
    assert values("装机 50千瓦时")[0][0] == 50 and values("一亿像素、12百万像素")[-1][0] == 12
