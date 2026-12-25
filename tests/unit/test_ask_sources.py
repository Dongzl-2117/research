"""正文里一处出处点开看到什么（ask_sources）。财报的表是编的，格式照 filings 存进库里的样子。"""

import pytest

from researchlib import ask_layout, ask_sources

TITLE = "某公司2025年全年业绩公告"
FIRST = {
    "n": 3, "official": True, "title": TITLE, "author": "公司财报", "date": "2026-03-25", "url": "/articles/9?chunk=4",
    "text": "〔第 2 页〕\n（截至12月31日止年度，人民币千元）\n收益：2025年 37,120,000；2024年 13,038,000\n"
            "销售成本：2025年 (10,360,000)；2024年 (4,330,000)\n毛利：2025年 26,760,000；2024年 8,708,000",
}
SECOND = {
    **FIRST, "n": 4, "url": "/articles/9?chunk=5",
    "text": "〔第 2 页〕\n（接上表：截至12月31日止年度，人民币千元）\n"
            "所得税开支：2025年 (4,020,000)；2024年 (1,060,000)\n年内溢利：2025年 13,010,000；2024年 3,310,000\n"
            "以下应占溢利：\n2025年 13,010,000；2024年 3,310,000",
}


def _cells(said, before="", items=(FIRST, SECOND)):
    return {n: found["rows"] for n, found in ask_sources.filing_cells(said, before or said, list(items)).items()}


def test_the_cells_behind_a_sentence_are_found_in_the_units_people_write():
    # 表上是千元，正文写亿元。一个数一格，照表上的先后，出自哪一段记在那一段下面。
    assert _cells("2025 年净赚 130.1 亿元，收了 371.2 亿元，做货花掉 103.6 亿元") == {
        3: ["收益：2025年 37,120,000", "销售成本：2025年 (10,360,000)"], 4: ["年内溢利：2025年 13,010,000"]}
    # 同一行的两年写在一起。
    assert _cells("收入从 2024 年的 130 亿元涨到 371 亿元") == {3: ["收益：2025年 37,120,000；2024年 13,038,000"]}
    # 表里没写的数不硬凑。
    assert _cells("毛利率 72%，开了 500 家店") == {}


@pytest.mark.parametrize(("before", "cell"), [
    ("2025 年收了 371 亿元，净赚 130 亿元", {4: ["年内溢利：2025年 13,010,000"]}),
    ("2025 年净赚更多，2024 年收了 130 亿元", {3: ["收益：2024年 13,038,000"]}),
])
def test_when_two_cells_round_to_the_same_number_the_year_just_mentioned_decides(before, cell):
    # 2024 年的收入 130.4 亿和 2025 年的利润 130.1 亿，写成「130 亿元」是一样的。
    assert _cells("130 亿元", before) == cell


def test_columns_with_their_own_currency_and_rows_that_name_their_own_unit():
    american = {**FIRST, "text": "〔第 9 页〕\n（以百万计，每股数据除外）\n"
                                 "收入：截至3月31日止年度 2026 人民币 1,023,670；截至3月31日止年度 2026 美元 148,401"}
    assert _cells("一年收 10237 亿元", items=[american]) == {3: ["收入：截至3月31日止年度 2026 人民币 1,023,670"]}
    assert _cells("一年收 1484 亿美元", items=[american]) == {3: ["收入：截至3月31日止年度 2026 美元 148,401"]}
    plain = {**FIRST, "text": "每股收益（元/股）：2025年 5.66；2024年 5.10"}
    assert ask_sources.filing_cells("每股赚 5.66 元", "", [plain]) == {
        3: {"rows": ["每股收益（元/股）：2025年 5.66"], "unit": ""}}


def test_an_interview_names_whoever_is_speaking():
    item = {"title": "对话王小明", "author": "晚点LatePost", "date": "2026-05-03"}
    assert ask_sources.origin(item) == "晚点LatePost · 2026-05-03"
    assert ask_sources.origin({**item, "guest": "王小明", "alone": True}) == "王小明（晚点LatePost 访谈） · 2026-05-03"
    assert ask_sources.origin({**item, "guest": "王小明", "alone": False}) == "晚点LatePost 访谈 王小明 · 2026-05-03"


def test_an_english_table_names_its_unit_in_chinese():
    english = {**FIRST, "text": "〔第 1 页〕\n（In millions, except per-share amounts〔百万美元〕）\n"
                                "Net sales〔净销售收入〕：2026年6月27日止三个月 5,900；2025年6月28日止三个月 5,263"}
    assert ask_sources.filing_cells("一个季度收了 59 亿美元", "", [english]) == {
        3: {"rows": ["Net sales〔净销售收入〕：2026年6月27日止三个月 5,900"], "unit": "百万美元"}}


def test_where_it_comes_from_names_the_report_the_page_and_the_unit():
    assert ask_sources.origin(FIRST, unit="人民币千元") == f"《{TITLE}》第 2 页 · 人民币千元"
    # 「公司财报」看不出是哪一家哪一年的，财报总写标题。
    assert ask_sources.origin(FIRST) == f"《{TITLE}》第 2 页"
    article = {"title": "算账", "author": "方伟", "date": "2026-06-16", "text": "正文。"}
    assert ask_sources.origin(article) == "方伟 · 2026-06-16"
    assert ask_sources.origin(article, titled=True) == "《算账》 · 方伟 · 2026-06-16"


def test_a_filing_quotes_its_sentences_and_never_a_caption_or_another_row():
    words = {**FIRST, "text": f"{FIRST['text']}\n收入增加，主要由于海外门店增加和新产品卖得好。"}
    assert ask_sources.closest("收入增加靠的是海外门店", words) == "收入增加，主要由于海外门店增加和新产品卖得好。"
    assert ask_sources.closest("截至12月31日止年度", FIRST) == ask_sources.closest("毛利", FIRST) == ""


def _page(answer, items=(FIRST, SECOND)):
    return ask_layout.build(answer, list(items), {"id": "explain", "slots": {"company": "某公司"}})


def test_on_the_page_each_report_shows_its_own_cells_and_links_to_the_page_they_are_on():
    lead = str(_page("2025 年收了 371.2 亿元，净赚 130.1 亿元[3][4]。").lead)
    for url, row in ((4, "收益：2025年 37,120,000"), (5, "年内溢利：2025年 13,010,000")):
        assert (f'<a href="/articles/9?chunk={url}"><span class="say rows"><span>{row}</span></span>'
                f"<small>《{TITLE}》第 2 页 · 人民币千元</small></a>") in lead
    # 正文写的是算出来的数，看旁边那个式子用了哪几格。
    share = str(_page("每收 100 元净剩 35 元[4][算：130.1/371.2=0.35]。").lead)
    assert "<span>年内溢利：2025年 13,010,000</span>" in share and "130.1 ÷ 371.2 = 0.35" in share


def test_in_a_table_the_unit_and_the_year_come_from_the_header():
    rows = "| 净赚（亿元） | 2024 年 | 2025 年 |\n| --- | --- | --- |\n| 某公司 | 33[4] | 130[3][4] |"
    html = str(_page(f"某公司卖玩具。\n\n## 几年的账\n\n{rows}").sections[0].html)
    assert "<span>年内溢利：2024年 3,310,000</span>" in html and "<span>年内溢利：2025年 13,010,000</span>" in html
    assert "收益：2024年" not in html
