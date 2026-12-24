"""出处那一行里写这一段在财报的哪一节：英文的小标题换成中文，讲哪个地区、哪一季的看得出来。"""

import pytest

from researchlib.filings.breadcrumb import innermost
from researchlib.web.passages import HEADING_CHARS, heading

HEAD = "管理层讨论与分析 › "


@pytest.mark.parametrize(("english", "chinese"), [
    ("GROSS MARGIN〔毛利〕 › THIRD QUARTER OF FISCAL 2026 COMPARED TO THIRD QUARTER OF FISCAL 2025",
     "毛利 › 第三季度比上年同期"),
    ("NORTH AMERICA › FIRST NINE MONTHS OF FISCAL 2026 COMPARED TO FIRST NINE MONTHS OF FISCAL 2025",
     "北美 › 前九个月比上年同期"),
    ("Europe, Middle East & Africa › Fiscal 2026 Compared to Fiscal 2025", "欧洲、中东和非洲 › 全年比上年"),
    ("Three Months Ended October 2, 2026 versus Three Months Ended September 26, 2025", "这一季比上年同期"),
    ("Year ended December 31, 2025 compared to year ended December 31, 2024", "全年比上年"),
    ("Third quarter and first nine months 2026 vs. 2025", "第三季度和前九个月比上年同期"),
    ("CURRENT SIX-MONTH PERIOD RESULTS COMPARED TO PRIOR-YEAR SIX-MONTH PERIOD", "前六个月比上年同期"),
    ("For the two quarters ended March 29, 2026, compared with the two quarters ended March 30, 2025",
     "前六个月比上年同期"),
    ("Note 11. Stockholders’ Equity〔股东权益〕", "附注11 股东权益"),
    ("Factors Impacting Our Business", "影响业务的因素"),
    ("B. Liquidity and Capital Resources", "流动性和资金来源"), ("(2) Operating segments", "分部"),
])
def test_what_an_english_section_is_about_is_told_in_chinese(english, chinese):
    """写最里面两层：一层是哪一样、哪个地区，一层是哪一期。只有一层的，前面那一章也写着。"""
    assert innermost(HEAD + english, HEADING_CHARS) == (chinese if " › " in chinese else HEAD + chinese)


@pytest.mark.parametrize("name", [
    "Laundry Shops", "Q3 2026 vs. Q2 2026", "2026 vs. 2024", "Shop Results - 2026 vs. 2025",
    "Quarter ended June 30, 2026 compared to nine months ended June 30, 2025", "（二）主营业务分析",
])
def test_other_sections_stay_as_filed(name):
    assert innermost(name, HEADING_CHARS) == name


def test_only_the_two_innermost_levels_are_shown():
    long = "OVERVIEW〔概况〕 › FACTORS IMPACTING OUR LAUNDRY SHOPS"
    title = "青石洗衣2026财年年度报告"
    assert innermost(HEAD + long, HEADING_CHARS) == "概况 › FACTORS IMPACTING OUR LAUNDRY SHOPS"
    assert heading(HEAD + long, title, filing=True) == "概况 › FACTORS IMPACTING OUR LAUNDRY SHOPS"
    assert heading("七、合并财务报表项目注释 › 57、所得税费用 › (1) 所得税费用表", title, filing=True) == (
        "57、所得税费用 › (1) 所得税费用表")
    # 两层加起来写不下的，只写最里面一层；一层就写不下的不写。
    assert heading("一" * 30 + " › " + "二" * 20, title, filing=True) == "二" * 20
    assert heading("一" * 41, title, filing=True) == ""
    # 不是财报的照旧：太长的不写。
    assert heading(HEAD + long, title) == ""
