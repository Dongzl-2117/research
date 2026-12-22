"""财报 PDF 转文字：靠对齐排的表、框线表、断行接段落、跨页跨栏、页眉页脚。

版面用造出来的字拼（每个字的位置自己给），不放真财报。最后一条用 pypdfium2 现写一份小 PDF，从文件走一遍。
"""

import io

import pypdfium2 as pdfium
import pypdfium2.raw as raw
import pytest

from researchlib.filings.pdf import (
    Block,
    Char,
    Page,
    convert,
    garbled,
    grid_tables,
    line_pitch,
    paragraphs,
    right_edge,
    spaced_tables,
    table_md,
    to_lines,
    two_columns,
    zones,
)
from researchlib.filings.pdf import _drop_furniture as drop_furniture
from researchlib.filings.pdf import _join_pages as join_pages
from researchlib.filings.pdf import _join_tables as join_tables
from researchlib.filings.pdf import _zone_blocks as zone_blocks

EM = 10.0


def width_of(text: str, em: float = EM) -> float:
    return sum(em * (1.0 if ord(c) > 0x2E80 else 0.5) for c in text)


def chars(text: str, x: float, base: float, *, em: float = EM, bold: bool = False, right: float | None = None) -> list:
    """从 x 开始排一截字；给了 right 就靠右排到那里。汉字占一个字号宽，数字、字母占半个。"""
    if right is not None:
        x = right - width_of(text, em)
    out = []
    for c in text:
        w = width_of(c, em)
        out.append(Char(c, x, x + w, base - 0.9 * em, base + 0.2 * em, base, 1.1 * em, x + w / 2, em, bold))
        x += w
    return out


def row(base: float, label: str, *values: str, rights=(300, 400), x: float = 50, bold: bool = False) -> list:
    out = chars(label, x, base, bold=bold)
    for value, right in zip(values, rights, strict=False):
        out += chars(value, 0, base, right=right, bold=bold)
    return out


def tables_in(found: list) -> list:
    return [item for item in found if not hasattr(item, "segs")]


def page_of(found: list, *, hlines=(), vlines=(), number: int = 1) -> Page:
    return Page(number, 595, 842, found, list(hlines), list(vlines), list(hlines))


# ---- 靠对齐排的表 ----------------------------------------------------------------------------


def test_numbers_lined_up_on_the_right_become_columns():
    found = (row(100, "", "2025年", "2024年") + row(120, "收入", "5,472,839", "1,524,521")
             + row(140, "存货", "82", "(7)"))
    tables = tables_in(spaced_tables(to_lines(found, 3), 50, 400, []))
    assert len(tables) == 1
    assert tables[0].rows == [["", "2025年", "2024年"], ["收入", "5,472,839", "1,524,521"], ["存货", "82", "(7)"]]
    assert tables[0].header_rows == 1 and tables[0].page == 3


def test_a_heading_over_a_rule_covers_the_columns_under_it():
    """「截至6月30日止六个月」下面画着一条横线，横线盖着两列，两列的表头都带上它。"""
    found = (chars("截至6月30日止六个月", 0, 80, right=370) + row(100, "", "2026年", "2025年")
             + row(120, "收入", "200", "100") + row(140, "成本", "90", "50"))
    rules = [(83.0, 262.0, 400.0)]
    table = tables_in(spaced_tables(to_lines(found), 50, 400, rules))[0]
    assert table.rows[0] == ["", "截至6月30日止六个月 2026年", "截至6月30日止六个月 2025年"]


def test_a_label_folded_onto_two_lines_is_one_row():
    found = (row(100, "", "2025年", "2024年") + row(120, "物业、厂房", "10", "20")
             + chars("按公允价值计入损益的金融资产及", 50, 140) + row(152, "其他投资", "30", "40"))
    table = tables_in(spaced_tables(to_lines(found), 50, 400, []))[0]
    assert ["按公允价值计入损益的金融资产及其他投资", "30", "40"] in table.rows


def test_two_rows_printed_very_close_stay_two_rows():
    """行距比字框还小：下一行的字压在上一行下面，不并进同一行。"""
    found = row(100.0, "收入", "200", "100") + row(102.4, "成本", "90", "50")
    texts = [line.text for line in to_lines(found)]
    assert texts == ["收入  200  100", "成本  90  50"]


def test_figures_glued_together_are_cut_at_the_unit():
    lines = to_lines(chars("毛利率", 50, 100) + chars("12.3%4.5%", 200, 100))
    assert [seg.text for seg in lines[0].segs] == ["毛利率", "12.3%", "4.5%"]


def test_a_raised_note_mark_is_not_read_as_part_of_the_number():
    found = chars("1,234", 200, 100) + chars("2", 225, 96, em=6)
    assert to_lines(found)[0].text == "1,234²"


# ---- 有框线的表 ------------------------------------------------------------------------------


def _box(rows: int, columns: tuple[float, ...], top: float = 90, height: float = 20):
    hlines = [(top + i * height, columns[0], columns[-1]) for i in range(rows + 1)]
    vlines = [(x, top, top + rows * height) for x in columns]
    return hlines, vlines


def test_ruled_table_follows_its_lines():
    hlines, vlines = _box(3, (50, 200, 300, 400))
    found = []
    for i, cells in enumerate([("项目", "2025年", "2024年"), ("收入", "20", "10"), ("成本", "9", "5")]):
        for text, x in zip(cells, (55, 205, 305), strict=True):
            found += chars(text, x, 105 + 20 * i)
    tables, used = grid_tables(page_of(found, hlines=hlines, vlines=vlines))
    assert len(tables) == 1
    assert tables[0].rows == [["项目", "2025年", "2024年"], ["收入", "20", "10"], ["成本", "9", "5"]]
    assert tables[0].ruled and tables[0].header_rows == 1
    assert len(used) == len(found)


def test_a_statement_with_only_upright_lines_is_left_to_alignment():
    """只画竖线、没有横线：一整列的数都落在一格里，不能当成一格。"""
    hlines, vlines = _box(1, (50, 200, 300, 400), height=200)
    found = []
    for i in range(8):
        for text, x in (("项目名", 55), (f"{i + 1},234", 205), (f"{i + 1},567", 305)):
            found += chars(text, x, 105 + 20 * i)
    assert grid_tables(page_of(found, hlines=hlines, vlines=vlines)) == ([], set())


# ---- 断行接成段落 ----------------------------------------------------------------------------

SENTENCE = "本期收入增长主要来自海外门店数目增加以及同店销售改善带动整体毛利率有所上升"


def _prose(texts: list[str], *, pitch: float, x: float = 50) -> list:
    return to_lines([c for i, text in enumerate(texts) for c in chars(text, x, 100 + i * pitch)])


def _joined(lines, **kwargs) -> list[str]:
    left, right = min(line.x0 for line in lines), max(line.x1 for line in lines)
    return [block.text for block in paragraphs(lines, left, right_edge(lines, left, right), EM, **kwargs)]


def test_lines_of_one_sentence_are_joined_and_a_full_stop_ends_it():
    texts = [SENTENCE[:30], SENTENCE[6:36], SENTENCE[:12] + "。", SENTENCE[3:33], SENTENCE[1:20] + "。"]
    assert _joined(_prose(texts, pitch=15)) == ["".join(texts[:3]), "".join(texts[3:])]


def test_loose_line_spacing_does_not_cut_a_sentence():
    """有的年报行距是字高的两倍半：写满的一行、话没说完、下一行顶着左边，照样是同一段。"""
    texts = [SENTENCE[:30], SENTENCE[6:36], SENTENCE[2:32], SENTENCE[:10] + "。"]
    lines = _prose(texts, pitch=27)
    assert line_pitch([(None, None, lines)]) > 2.5
    assert _joined(lines) == ["".join(texts)]


def test_a_line_broken_early_for_a_long_number_goes_on():
    """下一行开头的「1,234,567.89」放不下才换的行，那一行短了一截，也不是一段的末尾。"""
    texts = [SENTENCE[:30], SENTENCE[:24], "1,234,567.89元" + SENTENCE[:23], SENTENCE[:8] + "。"]
    assert _joined(_prose(texts, pitch=15)) == ["".join(texts)]


def test_one_wide_line_does_not_move_the_right_edge():
    """只有一行特别靠外（页眉、旁注）：别的行照样算写满了。"""
    lines = _prose([SENTENCE[:36], SENTENCE[:28], SENTENCE[4:32], SENTENCE[2:30], SENTENCE[:9] + "。"], pitch=15)
    assert right_edge(lines, 50, 50 + 36 * EM) == pytest.approx(50 + 28 * EM)


def test_headings_over_a_table_are_not_joined():
    """只有表格的页没有写满的行：报表名、单位、带编号的小标题各是各的。"""
    page = page_of(
        chars("示例控股股份有限公司", 50, 60, bold=True) + chars("2026年6月30日合并资产负债表", 50, 75)
        + chars("(除特别注明外，金额单位为人民币千元)", 50, 90) + row(120, "", "2025年", "2024年", rights=(420, 540))
        + row(140, "存货", "5,472,839", "1,524,521", rights=(420, 540))
        + chars("五、合并财务报表主要项目注释（续）", 50, 200, bold=True)
        + chars("45.营业收入和营业成本", 50, 215, bold=True)
        + row(240, "主营业务", "33,172", "36,624", rights=(420, 540)))
    blocks = zone_blocks(page, [], to_lines(page.chars, 1), EM, 2.1)
    assert [block.text for block in blocks if block.kind != "t"] == [
        "示例控股股份有限公司", "2026年6月30日合并资产负债表", "(除特别注明外，金额单位为人民币千元)",
        "五、合并财务报表主要项目注释（续）", "45.营业收入和营业成本"]


def test_an_item_mark_starts_a_new_paragraph():
    texts = [SENTENCE[:30], "• " + SENTENCE[:12] + "。", "• " + SENTENCE[5:20] + "。"]
    assert _joined(_prose(texts, pitch=15)) == texts


def test_a_paragraph_goes_on_over_the_page_and_past_a_footnote():
    """上一页最后是脚注（字小一号），正文没说完的那段接到下一页开头。"""
    blocks = [
        Block("p", 1, SENTENCE, last_page=1, full=True),
        Block("p", 1, "¹ 不包括联营公司", last_page=1, small=True),
        Block("p", 2, "并且带动现金流改善。", last_page=2),
        Block("p", 2, "另起一段。", last_page=2),
    ]
    joined = join_pages(blocks)
    assert [block.text for block in joined] == [SENTENCE + "并且带动现金流改善。", "¹ 不包括联营公司", "另起一段。"]
    assert joined[0].page == 1 and joined[0].last_page == 2


def test_a_finished_paragraph_or_a_new_item_is_not_glued_to_the_next_page():
    first = Block("p", 1, SENTENCE + "。", last_page=1, full=True)
    assert len(join_pages([first, Block("p", 2, "下一段。", last_page=2)])) == 2
    first = Block("p", 1, SENTENCE, last_page=1, full=True)
    assert len(join_pages([first, Block("p", 2, "(2) 另一条。", last_page=2)])) == 2


def test_a_table_goes_on_over_the_page_without_its_repeated_header():
    def table(page: int, *lines) -> object:
        found = row(100, "", "2025年", "2024年")
        for i, (label, *values) in enumerate(lines):
            found += row(120 + 20 * i, label, *values)
        return tables_in(spaced_tables(to_lines(found, page), 50, 400, []))[0]

    first = table(1, ("收入", "200", "100"), ("成本", "90", "50"))
    second = table(2, ("毛利", "110", "50"), ("税", "9", "8"))
    assert join_tables(first, second)
    assert [line[0] for line in first.rows] == ["", "收入", "成本", "毛利", "税"]
    assert table_md(first).split("\n")[:3] == ["|  | 2025年 | 2024年 |", "| --- | --- | --- |", "| 收入 | 200 | 100 |"]


# ---- 一页的杂事 ------------------------------------------------------------------------------


def test_running_heads_and_page_numbers_are_dropped():
    class Report:
        def __init__(self):
            from collections import Counter

            self.dropped = Counter()

    loaded = []
    for number in range(1, 7):
        found = chars("示例控股有限公司", 50, 30) + chars(SENTENCE[:number + 10], 50, 400)
        found += chars(str(number), 290, 820)
        loaded.append((page_of(found, number=number), [], to_lines(found, number)))
    report = Report()
    drop_furniture(loaded, report)
    assert [[line.text for line in lines] for _page, _tables, lines in loaded] == [
        [SENTENCE[:number + 10]] for number in range(1, 7)]
    assert report.dropped


def test_a_page_whose_font_has_no_character_map_is_reported():
    assert garbled(chars("ᔂᔃᔄᔅᔆᔇ" * 5, 50, 100))
    assert not garbled(chars(SENTENCE, 50, 100))


def _two_column_page() -> list:
    left, right = [], []
    for i in range(10):
        left += chars(SENTENCE[i:i + 22], 50, 100 + 15 * i)
        right += chars(SENTENCE[i + 5:i + 27], 300, 100 + 15 * i)
    return left + right


def test_a_two_column_page_reads_the_left_column_first():
    found = _two_column_page()
    assert two_columns(found, [])
    parts = zones(found, [], [])
    assert len(parts) == 2
    assert max(c.x1 for c in parts[0]) < 300 <= min(c.x0 for c in parts[1])


def test_a_statement_is_not_taken_for_two_columns():
    found = []
    for i in range(12):
        found += row(100 + 15 * i, f"第{i}项资产", f"{i}23,456", f"{i}65,432")
    assert not two_columns(found, [])


# ---- 从文件走一遍 ----------------------------------------------------------------------------


def _pdf(pages: list[list[tuple[str, float, float]]]) -> bytes:
    document = pdfium.PdfDocument.new()
    for texts in pages:
        page = document.new_page(595, 842)
        for text, x, top in texts:
            obj = raw.FPDFPageObj_NewTextObj(document.raw, b"Helvetica", 10.0)
            encoded = (text + "\x00").encode("utf-16-le")
            buffer = (raw.FPDF_WCHAR * (len(encoded) // 2)).from_buffer_copy(encoded)
            raw.FPDFText_SetText(obj, buffer)
            raw.FPDFPageObj_Transform(obj, 1, 0, 0, 1, x, 842 - top)
            raw.FPDFPage_InsertObject(page.raw, obj)
        page.gen_content()
    out = io.BytesIO()
    document.save(out)
    document.close()
    return out.getvalue()


def test_a_real_pdf_file_goes_all_the_way():
    filing = convert(_pdf([
        [("Condensed statement of income", 50, 60), ("2026", 300, 100), ("2025", 400, 100),
         ("Revenue", 50, 120), ("4,321", 298, 120), ("1,234", 398, 120),
         ("Cost of sales", 50, 140), ("2,100", 298, 140), ("1,000", 398, 140)],
        [],
    ]))
    assert filing.pages == 2 and filing.blank_pages == [2]
    tables = [block.table for block in filing.blocks if block.kind == "t"]
    assert tables[0].rows[1:] == [["Revenue", "4,321", "1,234"], ["Cost of sales", "2,100", "1,000"]]
