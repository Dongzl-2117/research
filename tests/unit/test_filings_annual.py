"""港股年报只留讲生意的几章。公司、数字和句子都是编的。"""

import io

import pypdfium2 as pdfium
import pytest

from researchlib.filings import NotWanted, annual
from researchlib.filings.pdf import Block, Filing, Table

SELLS = "我们在地铁站里开咖啡馆，自己烘豆，一杯卖十二元，收入多数来自早上八点到九点这一个小时。"
RIVALS = "我们与青石咖啡、绿叶咖啡等连锁品牌以及便利店竞争，它们的门店比我们多，早高峰的位置也占得比我们早。"
RULES = "在中国经营餐饮须取得食品经营许可证，有效期五年，期满前三十个工作日申请延续，逾期须重新办理。"
MARKS = [("主席报告", 2), ("董事会报告", 4), ("独立核数师报告", 9)]


def head(text: str, page: int, level: int = 3) -> Block:
    return Block("h", page, text, level, last_page=page)


def para(text: str, page: int) -> Block:
    return Block("p", page, text, last_page=page)


def grid(page: int, *rows) -> Block:
    table = Table([list(row) for row in rows], 0, 0, 1, 1, (1, 2), False, page)
    return Block("t", page, table=table, last_page=page)


def picked(marks, *blocks) -> list[str]:
    """留下的几章，页码那一行不算。"""
    body, _picked = annual.article(Filing(12, list(blocks)), marks, "https://example.org/r.pdf")
    return [part for part in body.strip().split("\n\n") if not part.startswith("[〔")]


def test_only_what_tells_about_the_business_is_kept():
    """主席报告整章留；董事会报告里只留主要业务、客户和供应商这几节；报表、核数师报告不留。"""
    letter = "各位股东：我们今年关掉了三十家不赚钱的店，把省下来的钱投在烘焙厂，单杯成本比去年低了一成。"
    clients = "本集团前五大客户占总收入不足百分之五，前五大供应商占采购额的百分之三十一，都是合作十年以上的豆农。"
    assert picked(
        MARKS,
        para("样本咖啡有限公司二零二五年年报，股份代号九九九九，在开曼群岛注册成立的有限公司。", 1),
        head("主席报告", 2), para(letter, 2),
        head("董事会报告", 4), head("主要业务", 4), para(SELLS, 4),
        head("购股权计划", 5), para("本公司于二零二零年采纳购股权计划，有效期十年，至今授出一千万份。", 5),
        head("主要客户及供应商", 6), para(clients, 6),
        para("概无董事、彼等的联系人或任何股东于本集团五大客户或供应商中拥有任何权益。", 6),
        head("独立核数师报告", 9), head("主要业务", 9), para("本公司为投资控股公司，业务载于综合财务报表附注一。", 9),
    ) == ["## 主席报告", letter, "## 董事会报告", "### 主要业务", SELLS, "### 主要客户及供应商", clients]


def test_a_report_translated_from_the_american_one_keeps_two_of_its_items():
    """照 20-F 译的一份装在「第一部分」里：业务概览写成「业务介绍」，风险因素概要一条一句，后面一条条的解释不要。"""
    risks = [f"• 倘第{at}家烘焙厂停产，我们一半的门店当天就没有豆可用。" for at in "一二三四五"]
    explained = "我们只有五家烘焙厂，其中两家在同一个园区。任何一家停产，都可能令门店停业、顾客流失，且未必能很快恢复。"
    assert picked(
        [("第一部分", 2)],
        head("第一部分", 2, 2), head("第3项关键资料", 2), head("风险因素概要", 2, 4), *(para(one, 2) for one in risks),
        head("风险因素", 3, 4), head("与我们的业务有关的风险", 3, 5), para(explained, 3),
        head("第4项有关本公司的资料", 5), head("A. 本公司历史与发展", 5, 4),
        para("我们于二零一二年在上海注册成立，二零一五年设立香港附属公司，二零一九年在境外上市。", 5),
        head("B. 业务概览", 6, 4), para(SELLS, 6), head("竞争", 7, 5), para(RIVALS, 7),
        head("法规", 8, 5), para(RULES, 8), head("C. 组织架构", 9, 4), para("下图列示我们的公司架构和各附属公司。", 9),
    ) == ["## 风险因素", *risks, "## 业务介绍", SELLS, "### 竞争", RIVALS]


def test_a_chapter_starts_at_its_own_title():
    """书签只说在哪一页，那一页上面还是前一章的尾巴。"""
    tail = "于年结日后，本集团并无任何须予披露的重大期后事项，亦无任何重大诉讼尚未了结。"
    assert picked(
        [("其他资料", 1), ("业务概览", 2)],
        head("其他资料", 1), para(tail, 1), para(tail.replace("年结日", "报告日"), 2),
        head("业务概览", 2), para(SELLS, 2)) == ["## 业务介绍", SELLS]


def test_risks_are_kept_without_what_the_company_does_about_them():
    """一条一个标题的，留说怕什么的头一段；一张表的，留风险和说明两格。"""
    names = ["食品安全风险", "豆价风险", "选址风险"]
    fears = {name: f"倘在{name.removesuffix('风险')}上出了差错，顾客会改去别家，多半不会再回来买我们的咖啡。"
             for name in names}
    said = [block for name in names for block in (
        head(name, 3, 5), para(fears[name], 3), para("本集团已设立专门小组，每季度检查一次，并向董事会汇报结果。", 3))]
    kept = ["## 主要风险", *(line for name in names for line in (f"### {name}", fears[name]))]
    assert picked([("企业管治报告", 2)], head("主要风险", 3, 4), *said, head("内部监控", 4, 4),
                  para("董事会每年检讨一次内部监控制度，认为行之有效。", 4)) == kept
    table = grid(3, *((name, fears[name], "• 每季度检查一次") for name in names))
    assert picked([("企业管治报告", 2)], head("主要风险", 3, 4), table) == kept


def test_what_the_results_announcement_says_is_not_kept_again():
    announced = "咖啡馆的早高峰收入同比增长一成二，主要因为新开的两百家门店都在换乘站，早上排队的人更多。"
    body = f"## 主席报告\n\n[〔第 2 页〕](https://e.org/r.pdf#page=2)\n\n{announced}\n\n### 展望\n\n{SELLS}\n"
    left = annual.fresh(body, f"## 业务回顾\n\n{announced}\n")
    assert left == f"## 主席报告\n\n### 展望\n\n[〔第 2 页〕](https://e.org/r.pdf#page=2)\n\n{SELLS}\n"
    assert annual.fresh(body, "") == body
    assert annual.fresh(body, f"{announced}\n\n{SELLS}") == ""  # 都写过了
    # 一节里大半都写过：剩下的短句是引子，和改了几个字的那几条。
    assert annual.fresh(f"## 主席报告\n\n{announced}\n\n以下是我们今年在门店上做的几件事，一件一件说给各位股东听：\n",
                        announced) == ""


def test_the_announcement_that_lists_the_risks_spares_the_report_from_doing_so():
    listed = "\n\n".join(f"### {name}风险\n\n倘{name}出错，顾客会改去别家。" for name in ("食品安全", "豆价", "选址"))
    fear = "倘出现食品安全事故，出事的门店须停业整顿，附近几家的顾客也未必会再回来。"
    body = f"## 业务介绍\n\n{SELLS}\n\n## 主要风险\n\n### 食品安全风险\n\n{fear}\n"
    assert annual.fresh(body, listed) == f"## 业务介绍\n\n{SELLS}\n"
    # 报表附注里的信用风险、外汇风险说的是金融工具，不算。
    notes = "\n\n".join(f"### {name}风险\n\n本集团定期检讨。" for name in ("信用", "外汇", "利率"))
    assert annual.fresh(body, notes) == body


def test_the_line_in_the_list_says_what_the_company_does():
    opening = "过去一年，天气比往年冷，门口排队的人少了一些，但每个人买得更多了。"
    does = "我们主要从事咖啡豆烘焙和连锁咖啡馆的经营，在四十个城市有门店。"
    assert annual.lead(f"## 主席报告\n\n{opening}\n\n## 业务介绍\n\n{does}\n") == does
    assert annual.lead(f"## 主席报告\n\n{opening}\n") == opening.rstrip("。")


def _with_bookmarks(*marks: tuple[str, int], pages: int) -> bytes:
    """一份空白的 PDF，带书签。"""
    first, items = 3 + pages, []
    for at, (title, page) in enumerate(marks):
        near = "".join(f" /{key} {first + 1 + to} 0 R" for key, to in (("Prev", at - 1), ("Next", at + 1))
                       if 0 <= to < len(marks))
        items.append(f"<< /Title <{('\ufeff' + title).encode('utf-16-be').hex()}> /Parent {first} 0 R"
                     f" /Dest [{2 + page} 0 R /Fit]{near} >>")
    kids = " ".join(f"{3 + at} 0 R" for at in range(pages))
    objects = [
        f"<< /Type /Catalog /Pages 2 0 R /Outlines {first} 0 R >>",
        f"<< /Type /Pages /Count {pages} /Kids [{kids}] >>",
        *["<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] >>"] * pages,
        f"<< /Type /Outlines /First {first + 1} 0 R /Last {first + len(marks)} 0 R /Count {len(marks)} >>", *items]
    out, at = b"%PDF-1.7\n", []
    for number, text in enumerate(objects, 1):
        at.append(len(out))
        out += f"{number} 0 obj\n{text}\nendobj\n".encode()
    table = "".join(f"{place:010} 00000 n \n" for place in at)
    return out + (f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n{table}trailer\n"
                  f"<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{len(out)}\n%%EOF").encode()


def test_chapters_are_read_from_the_bookmarks():
    marks = [("主席報告", 1), ("董事會報告", 3)]
    assert annual.chapters(_with_bookmarks(*marks, pages=3)) == marks


def test_a_report_without_such_chapters_is_put_aside():
    blank = pdfium.PdfDocument.new()
    blank.new_page(595, 842)
    out = io.BytesIO()
    blank.save(out)
    with pytest.raises(NotWanted, match="没有讲生意的章节"):
        annual.convert(out.getvalue())
