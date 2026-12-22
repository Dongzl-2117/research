"""财报正文读回一块块：切段、网页、标出引用的那几行、列表里那一句。公司和数字都是编的。"""

import pytest

from researchlib.chunks import MAX_CHARS
from researchlib.filings.article import lead, make_chunks, parse, plain_text, spots_of, table_lines, to_html

URL = "https://example.invalid/a.pdf"
BODY = f"""## 财务摘要

[〔第 1 页〕]({URL}#page=1)

期内收入为人民币 20 亿元，同比增长 10%。

| （人民币千元） | 附注 | 2025年 | 2024年 |
| --- | --- | --- | --- |
| 流动资产： |  |  |  |
| 存货 | 16 | 5,472,839 | 1,524,521 |
| 应收账款 | 17 | 82 | (7) |
| 合计 |  | 5,472,921 | 1,524,514 |

### 门店

[〔第 2 页〕]({URL}#page=2)

期末门店 120 家。
"""


def test_a_row_is_written_as_a_sentence_that_says_which_year():
    table = next(part for part in parse(BODY) if part.kind == "t")
    assert table.text == "人民币千元" and table.page == 1
    assert [line for _row, line in table_lines(table)] == [
        "流动资产：", "存货：2025年 5,472,839；2024年 1,524,521", "应收账款：2025年 82；2024年 (7)",
        "合计：2025年 5,472,921；2024年 1,524,514"]


def test_column_names_repeated_inside_a_table_take_over():
    body = "\n".join([
        "| 项目 | 营业收入 | 营业成本 |", "| --- | --- | --- |", "| 甲产品 | 20 | 10 |",
        "| 分地区 | 2025年末 | 2024年末 |", "| 华东 | 5 | 4 |"])
    assert [line for _row, line in table_lines(parse(body)[0])] == [
        "甲产品：营业收入 20；营业成本 10", "华东：2025年末 5；2024年末 4"]


def test_the_note_column_and_the_audit_label_stay_out_of_the_sentence():
    body = "\n".join([
        "| （人民币千元） | 附注七 | 2026年6月30日 （未经审核） | 2025年12月31日 (经审计) |",
        "| --- | --- | --- | --- |", "| 存货 | 16 | 6,101 | 5,472 |"])
    part = parse(body)[0]
    assert [line for _row, line in table_lines(part)] == ["存货：2026年6月30日 6,101；2025年12月31日 5,472"]
    assert "（未经审核）" in to_html([part])  # 网页的表头照原件
    # 附注那一列一个编号也没有时，「附注」两个字并进了旁边的列名。
    empty = parse("| | 截至2026年6月30日 附注 |\n| --- | --- |\n| 总负债 | 46,800 |")[0]
    assert [line for _row, line in table_lines(empty)] == ["总负债：截至2026年6月30日 46,800"]


def test_chunks_carry_page_section_and_unit():
    first, second = make_chunks(parse(BODY))
    assert first.heading == "财务摘要"
    assert first.text.split("\n") == [
        "〔第 1 页〕", "期内收入为人民币 20 亿元，同比增长 10%。", "（人民币千元）", "流动资产：",
        "存货：2025年 5,472,839；2024年 1,524,521", "应收账款：2025年 82；2024年 (7)",
        "合计：2025年 5,472,921；2024年 1,524,514"]
    assert (second.heading, second.text) == ("财务摘要 › 门店", "〔第 2 页〕\n期末门店 120 家。")


def long_table(rows: int) -> str:
    lines = ["| 项目（人民币千元） | 2025年 | 2024年 |", "| --- | --- | --- |", "| 非流动资产 |  |  |"]
    lines += [f"| 第{i}号资产 | {i},472,839 | {i},524,521 |" for i in range(1, rows)]
    return f"## 资产\n\n[〔第 8 页〕]({URL}#page=8)\n\n" + "\n".join(lines) + "\n"


def test_a_long_table_says_what_it_is_in_every_passage():
    chunks = make_chunks(parse(long_table(80)))
    assert len(chunks) > 3
    assert all(chunk.text.startswith("〔第 8 页〕\n（") for chunk in chunks)
    assert all(len(chunk.text) < MAX_CHARS + 200 for chunk in chunks)
    assert chunks[1].text.split("\n")[1] == "（接上表：人民币千元，“非流动资产”之下）"
    # 每一行都在，而且只写一次
    rows = [line for chunk in chunks for line in chunk.text.split("\n") if line.startswith("第")]
    assert len(rows) == len(set(rows)) == 79


def test_quoted_passage_marks_exactly_its_rows():
    parts = parse(long_table(80))
    chunks = make_chunks(parts)
    html = to_html(parts, spots_of(parts, [chunks[1].text]))
    assert html.count('<tr class="is-quoted">') == len(chunks[1].spots)
    assert 'class="is-quoted"' not in to_html(parts, spots_of(parts, ["库里没有的一段"]))


def test_page_escapes_what_the_filing_says():
    html = to_html(parse(BODY.replace("门店", "<script>门店</script>")))
    assert "<script>" not in html and "&lt;script&gt;门店" in html
    assert f'<a href="{URL}#page=2" target="_blank" rel="noopener noreferrer"' in html
    assert '<td class="num">(7)</td>' in html
    assert "javascript:" not in to_html(parse("[〔第 3 页〕](javascript:alert(1))\n\n正文。"))


def test_plain_text_has_no_page_marks_or_bars():
    text = plain_text(parse(BODY))
    assert "〔第" not in text and "|" not in text
    assert "存货：2025年 5,472,839；2024年 1,524,521" in text


# ---- 列表里那一句 ----------------------------------------------------------------------------


def sentence_of(*paragraphs: str) -> str:
    return lead(parse("\n\n".join(paragraphs)))


def test_the_preview_is_the_first_line_about_the_companys_own_money():
    assert sentence_of(
        "本公告由示例控股有限公司作出。",
        "据行业机构统计，全球市场收入规模达到 3,000 亿元，同比增长 5%。",
        "• 报告期内，本集团实现收入人民币 20 亿元，同比增长 10%；毛利率 45%。",
    ) == "报告期内，本集团实现收入人民币 20 亿元，同比增长 10%。"


def test_a_filing_with_only_tables_shows_the_revenue_row():
    table = "\n".join([
        "| 项目（人民币元） | 本报告期 | 上年同期 |", "| --- | --- | --- |",
        "| 营业收入 | 200 | 100 |", "| 营业成本 | 9 | 8 |"])
    assert sentence_of("示例股份有限公司", table) == "营业收入：本报告期 200；上年同期 100（人民币元）"


@pytest.mark.parametrize("text", ["", "示例股份有限公司", "本公司董事会保证公告内容真实。"])
def test_no_preview_is_better_than_boilerplate(text):
    assert sentence_of(text) == ""


def test_a_long_preview_is_cut():
    said = sentence_of("期内收入增长 10%，" + "主要由于海外门店增加，" * 30 + "并且毛利率改善。")
    assert len(said) == 180 and said.endswith("…")
