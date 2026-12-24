"""公司自己说下一期会是多少的那几行。公司和数字都是编的。"""

import pytest

from researchlib.filings import guidance
from researchlib.filings.topic import TOLD, named


def groups(*words: str):
    return named([(1.0, [word]) for word in words])


def told(body: str, *others: str, heading: str = "业绩摘要", asked=("展望",)):
    chunks = [{"heading": "业务回顾及展望", "body": "展望未来，我们将继续投入研发。"},
              *({"heading": heading, "body": part} for part in (body, *others))]
    found = guidance.told(chunks, groups(*asked))
    return found and [line for _at, line in found.more]


def test_every_line_of_it_with_the_period_in_front():
    ahead = "于2026年第四季度，本公司预计："
    cars = "• 车辆交付量为11,000至12,000辆，同比增长0.7%至5.3%。"
    sales = "• 收入总额为人民币31亿元（4亿美元）至人民币33亿元。"
    said = "该业绩展望反映本公司的当前看法，可能发生变动。"
    assert told("\n".join((ahead, cars, sales, said)), heading="业务展望") == [ahead, cars, sales]
    found = guidance.told([{"heading": "业务展望", "body": "\n".join((ahead, cars, sales))}], groups("交付", "展望"))
    assert (found.at, found.near, found.score) == (0, ahead, TOLD)


def test_in_english():
    ahead = "Based on the current outlook, management expects the performance for the fourth quarter to be as follows:"
    lines = ("• Revenue〔收入〕 is expected to be between US$5.3 billion and US$5.4 billion;",
             "• Gross profit〔毛利〕 margin is expected to be between 65% and 67%;")
    assert told("\n".join((ahead, *lines))) == [ahead, *lines]
    whole = "• We expect Q4 2026 total net sales between €4.2 billion and €5.2 billion, and a margin around 57%"
    assert told(f"• Q3 total net sales of €3.7 billion, gross margin of 57.5%\n{whole}") == [whole]


def test_a_section_of_its_own():
    """标题就是「Guidance」的，接着的几段都算，只写了一个大约数的也算。"""
    sales = "• Net sales are expected to be between $24.0 billion and $24.7 billion, or to grow between 12% and 16%."
    spent = "• We continue to expect 2026 cash capital expenditures to be approximately $22 billion."
    rest = "• This guidance assumes that no additional business acquisitions are concluded."
    assert told(sales, f"{spent}\n{rest}", heading="Guidance〔展望〕") == [sales, spent]


@pytest.mark.parametrize("line", [
    "根据行业联盟的预测，全球动力电池出货量预计由2020年的158GWh增至2029年的900GWh。",
    "预计市场规模将保持稳健增长，公司产品的收入占比由20%提升至30%。",
    "工程预期于2025年至2027年完成，收入不受影响。",
    "收入由2025年的人民币28亿元增至人民币30亿元。",
    "We expect that from time to time the prices of our plans may change and revenue may grow.",
])
def test_what_is_not_the_companys_own_number_for_next_time(line):
    assert told(line) is None


def test_only_when_that_is_what_is_asked():
    assert guidance.asked(groups("展望")) and guidance.asked(groups("交付", "展望"))
    assert not guidance.asked(groups("交付"))
    # 还问了哪一样的，得有它：没给毛利率的指引。
    ahead, cars = "于第四季度，本公司预计：", "• 交付量为11,000至12,000辆。"
    assert told(f"{ahead}\n{cars}", asked=("交付", "展望")) == [ahead, cars]
    assert told(f"{ahead}\n{cars}", asked=("毛利率", "展望")) is None
