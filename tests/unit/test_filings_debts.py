"""问有息负债的，摆资产负债表上的借款、债券几行。公司和数字都是编的。"""

import pytest

from researchlib.filings import debts, metric
from researchlib.filings.topic import TOLD, Told

GROUPS = [(1.0, list(metric.DEBT))]
SHEET = "四、季度财务报表 › 合并资产负债表"


def chunk(heading: str, *lines: str) -> dict:
    return {"ord": 0, "heading": heading, "body": "\n".join(lines)}


def sheet(*names: str, heading: str = SHEET) -> dict:
    """一张资产负债表：各行两期都有数，自己带着「：」的照原样。"""
    rows = (
        name if "：" in name else f"{name}：2026年 {at + 11}；2025年 {at + 21}" for at, name in enumerate(names))
    held, total = ("流动资产：", "货币资金：2026年 90；2025年 80"), "负债合计：2026年 700；2025年 600"
    return chunk(heading, "（人民币百万元）", *held, *rows, total)


def names(*chunks: dict) -> list[str]:
    return [line.cells.label for line in debts.rows(chunks)]


def test_every_borrowing_on_the_balance_sheet_in_its_order():
    assert names(sheet(
        "一年内到期的非流动资产", "应收票据", "债权投资", "流动负债：", "短期借款", "应付票据", "应付账款",
        "一年内到期的非流动负债", "其他流动负债", "长期借款", "应付债券", "其中：永续债", "租赁负债", "其他非流动负债",
    )) == ["短期借款", "一年内到期的非流动负债", "长期借款", "应付债券"]


@pytest.mark.parametrize("name", [
    "短期负债及长期负债的即期部分", "长期借款的即期部分", "长期借款流动部分", "可转换优先票据短期部分",
    "无担保优先票据", "长期可转换无担保优先票据", "长期可交换债券", "短期应付关联方贷款", "银行及其他借款",
    "计息借贷", "应付短期融资券", "向中央银行借款", "Commercial paper〔商业票据〕", "Term debt〔长期债务〕",
    "Loans and notes payable", "Convertible bonds, current portion", "Long-term bank loans", "Bonds payable",
    "Short-term borrowings and current portion of long-term debt",
    "Notes payable and other borrowings〔票据和其他借款〕",
    "Current portion of debt and finance leases〔短期债务〕",
])
def test_the_names_companies_give_what_they_owe(name):
    assert names(sheet("短期借款", name))[-1] == name


@pytest.mark.parametrize("name", [
    "应收票据及应收借款", "贷款和垫款", "发放贷款和垫款", "其他债权投资", "应付账款及应付票据",
    "贸易应付款项及应付票据", "递延所得税负债", "应付票据", "交易性金融负债", "吸收存款及同业存放",
    "Marketable debt securities〔可流通债券〕", "Loans receivable", "Notes and accounts receivable, net",
    "Long-term operating lease liabilities〔租赁负债〕", "Deferred revenue〔递延收入（合同负债）〕",
])
def test_what_is_lent_or_owed_to_suppliers_is_not_a_borrowing(name):
    assert names(sheet("短期借款", name)) == ["短期借款"]


def test_notes_payable_are_bonds_when_some_are_due_after_a_year():
    """开给供应商的承兑汇票只在流动负债里；非流动负债里也有的，是发出去的债券。"""
    both = sheet("流动负债：", "短期借款", "应付票据", "非流动负债：", "应付票据")
    assert names(both) == ["短期借款", "应付票据", "应付票据"]
    assert names(sheet("应付票据短期部分", "长期借款", "应付票据")) == ["应付票据短期部分", "长期借款", "应付票据"]


def test_a_company_without_borrowings_shows_its_leases():
    assert names(sheet("应付票据", "一年内到期的非流动负债", "租赁负债")) == ["一年内到期的非流动负债", "租赁负债"]
    assert names(sheet("经营租赁使用权资产", "应付账款")) == []


def test_a_row_without_an_amount_is_left_out():
    owed = sheet("短期借款", "向中央银行借款：2026年 -；2025年 -", "长期借款：2026年 –；2025年 5")
    assert names(owed) == ["短期借款", "长期借款"]


def test_a_bank_mostly_owes_its_depositors():
    owed = ["向中央银行借款", "同业和其他金融机构存放款项", "拆入资金", "卖出回购金融资产款", "客户存款", "应付债券"]
    assert names(sheet("存放中央银行款项", *owed, "租赁负债")) == owed


def test_only_the_consolidated_statement_counts_and_it_runs_over_the_page():
    note = chunk("财务报表附注 › 税项 › 资产负债表对账", "（人民币百万元）", "短期借款：2026年 1；2025年 2")
    parent = sheet("短期借款", heading="四、季度财务报表 › 母公司资产负债表")
    first = chunk(SHEET, "（人民币百万元）", "短期借款：2026年 11；2025年 21")
    rest = chunk(
        f"{SHEET}（续）", "（接上表：人民币百万元）",
        "应付债券：2026年 12；2025年 22", "负债合计：2026年 700；2025年 600")
    assert [(line.at, line.cells.label) for line in debts.rows([note, parent, first, rest])] == [
        (2, "短期借款"), (3, "应付债券")]
    assert names(note, chunk("现金流", "短期借款：2026年 1；2025年 2")) == []


def test_the_companys_own_total_comes_first():
    books = sheet("短期借款", "长期借款")

    def own(heading: str, *lines: str, score: float = TOLD) -> bool:
        """公司自己列的这一处（最像在讲它的是最后一行）照用，不换成资产负债表上的几行。"""
        return debts.instead([books, chunk(heading, *lines)], Told(1, lines[-1], score, False), why=False) is None

    assert own("债务情况", "有息负债总额：2026年 95；2025年 88")
    # 讲资金的那一节里几样都列了的（现金、票据、借款），看得更全。
    assert own(
        "流动资金及财务资源", "现金：2026年 5；2025年 6", "应付票据：2026年 3；2025年 4", "借款：2026年 7；2025年 8")
    # 分数低的那张表讲的是别的：哪几个项目变动超过三成。
    moved = "长期借款：2026年 12；2025年 22", "短期借款：2026年 11；2025年 21；变动原因 补充流动资金"
    assert not own("主要项目变动", *moved, score=1.0)


def test_why_it_changed_follows_the_rows():
    reason = "计息借贷较年初增加，主要由于我们提高了应收票据融资的使用。"
    books = sheet("短期借款", "长期借款")
    found = debts.instead([books, chunk("流动资金", reason)], Told(1, reason, 1.4, True), why=True)
    assert found.explained and found.score == TOLD
    assert [(at, line[:4]) for at, line in ((found.at, found.near), *found.more)] == [
        (0, "短期借款"), (0, "长期借款"), (1, "计息借贷")]
    plain = debts.instead([sheet("短期借款")], None, why=True)
    assert plain.more == () and not plain.explained


@pytest.mark.parametrize(("said", "is_debt"), [
    ("有息负债", True), ("债务", True), ("借款", True), ("长期债务", True), ("短期债务有多少", True),
    # 是另外的项目。
    ("债务重组收益", False), ("债务工具投资", False), ("净债务", False), ("短期借款", False), ("总负债", False),
])
def test_other_words_for_what_is_owed(said, is_debt):
    asked = [(1.0, forms) for _said, forms in metric.asked(said)]
    assert debts.asked(asked) is is_debt


def test_only_the_debt_is_asked_about():
    stock, owed = (1.0, ["存货"]), (1.0, ["总负债"])
    assert debts.asked(GROUPS) and not debts.asked([*GROUPS, stock]) and not debts.asked([owed])
