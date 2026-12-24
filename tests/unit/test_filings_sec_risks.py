"""美股年报的风险因素：几十页里一条风险只留公司写的那一句。各家的印法拿编的公司照样写一遍，不联网。"""

import pytest

from researchlib.filings.convert import convert_web
from researchlib.filings.pdf import Block, Table
from researchlib.filings.sec_select import _each_risk

# 一条风险下面的解释，长短照真的来：都有好几句
WHY = ("We buy most of our motors from two suppliers. If either of them stopped shipping, we would need several "
       "quarters to qualify another one, and our sales would fall in the meantime. ")
SUPPLY = ("We depend on two suppliers for the motors in our machines, and losing either of them would stop our "
          "plants for several quarters.")
RIVALS = ("Our markets are crowded, and larger rivals with lower costs could cut their prices and take customers "
          "away from us.")
SEASON = ("Most of our sales fall in the fourth quarter, so one bad winter can spoil the results of the whole year for "
          "our company.")
PEOPLE = ("We may not be able to hire and keep the engineers who design our machines, who are few and wanted by every "
          "rival we have.")
TARIFF = ("New tariffs on parts made abroad could raise our costs faster than we can raise the prices that our "
          "customers pay for machines.")
CLOUD = ("Moving our software to the cloud may cost more and take longer than we have planned, and customers may not "
         "follow us there.")
RISKS = (SUPPLY, RIVALS, SEASON, PEOPLE, TARIFF, CLOUD)


def _p(text: str) -> str:
    return f'<p style="font-size:10pt">{text}</p>'


def _b(text: str, size: int = 10, slant: str = "") -> str:
    return f'<p style="font-size:{size}pt;font-weight:700;{slant}">{text}</p>'


def _said(*parts: str) -> list[str]:
    body = convert_web(f"<html><body>{''.join(parts)}</body></html>".encode(), whole=False).body_md
    return [line for line in body.split("\n") if line.strip()]


def _report(*chapter: str, form: str = "FORM 10-K") -> list[str]:
    """一份按 Item 排的年报，chapter 是「Item 1A. Risk Factors」底下的。返回转出来的风险因素那一章。"""
    said = _said(
        _b(form, 14), _b("Item 1. Business", 12), _p("We make machines that pack food, and we service them for years."),
        _b("Item 1A. Risk Factors", 12), *chapter, _b("Item 1B. Unresolved Staff Comments", 12), _p("None."),
        _b("Item 7. Management’s Discussion and Analysis of Financial Condition", 12),
        _p("Net sales rose because customers bought more machines than a year ago."))
    assert any("pack food" in line for line in said) and any("bought more machines" in line for line in said)
    assert not any(line == "None." for line in said)
    starts = [at for at, line in enumerate(said) if line.startswith("#") and "Risk Factors" in line]
    if not starts:
        return []
    ends = next(at for at, line in enumerate(said) if at > starts[0] and "Discussion and Analysis" in line)
    return said[starts[0] + 1:ends]


def _texts(said: list[str]) -> list[str]:
    return [line for line in said if not line.startswith(("#", "〔"))]


def test_one_line_is_kept_for_every_risk():
    said = _report(_p("The following factors could harm us, and you should read all of them with care. " + WHY),
                   *(part for risk in RISKS for part in (_b(risk), _p(WHY), _p(WHY))))
    assert _texts(said) == list(RISKS)


def test_a_risk_set_in_bold_at_the_start_of_its_paragraph():
    said = _report(*(f'<p style="font-size:10pt"><b>{risk}</b> {WHY}</p>' for risk in RISKS))
    assert _texts(said) == list(RISKS)


def test_headings_over_groups_of_risks_stay_and_those_inside_an_explanation_go():
    slanted = "font-style:italic"
    said = _report(
        _b("RISKS RELATED TO OUR OPERATIONS", 11), _b(SUPPLY), _p(WHY),
        _b("Prices of steel and copper", 10, slanted), _p(WHY), _b(RIVALS), _p(WHY), _b(SEASON), _p(WHY),
        _b("RISKS RELATED TO OUR PEOPLE", 11), _b(PEOPLE), _p(WHY), _b(TARIFF), _p(WHY), _b(CLOUD), _p(WHY))
    heads = [line.lstrip("# ") for line in said if line.startswith("#")]
    assert [head for head in heads if "RISKS RELATED" in head] == [
        "RISKS RELATED TO OUR OPERATIONS", "RISKS RELATED TO OUR PEOPLE"]
    assert not any("Prices of steel" in line for line in said)
    assert _texts(said) == list(RISKS)


def test_a_bare_title_takes_the_sentence_that_explains_it():
    """「We rely on others.」只是个题目，怎么伤到它写在后面那一句。"""
    said = _report(_b("We rely on a complex supply chain."), _p(WHY),
                   *(part for risk in RISKS[1:] for part in (_b(risk), _p(WHY))))
    assert _texts(said)[0] == "We rely on a complex supply chain. We buy most of our motors from two suppliers."


def test_risks_named_by_short_headings_keep_their_first_sentence():
    names = ("Our Suppliers Could Fail Us", "We Face Intense Competition", "Our Business Is Seasonal",
             "Hiring Is Hard", "Tariffs Could Hurt Us", "Our Move to the Cloud May Disappoint")
    said = _report(*(part for name, risk in zip(names, RISKS, strict=True)
                     for part in (_b(name, 11), _p(f"{risk} {WHY}"), _p(WHY))))
    assert _texts(said) == list(RISKS)
    assert [line.lstrip("# ") for line in said if line.startswith("#")] == list(names)


def test_risks_that_are_not_bold_are_lines_of_their_own_before_a_long_paragraph():
    said = _report(*(part for risk in RISKS for part in (f'<p style="font-size:10pt"><i>{risk}</i></p>', _p(WHY))))
    assert _texts(said) == list(RISKS)


def test_a_chapter_set_in_two_columns():
    """左右两栏读成了一张表（阿斯麦）：上面一格是题目，它下面那一格是解释。"""
    def page(left: str, right: str) -> Block:
        return Block("t", 1, table=Table([[left, right], [WHY * 2, WHY * 2]], 0, 0, 1, 0, (1, 2), False, 1))
    said = _each_risk([page(SUPPLY, RIVALS), page(SEASON, PEOPLE), page(TARIFF, CLOUD)])
    assert [block.text for block in said] == list(RISKS)


@pytest.mark.parametrize("group", [
    "Risk Factors Summary", "RISKS RELATED TO OWNERSHIP OF OUR COMMON STOCK", "Risks Related to Our ADSs",
    "Risks Related to Our Corporate Structure", "Cautionary Note on Forward-Looking Statements"])
def test_groups_that_are_not_about_the_business_are_left_out(group):
    """开头的提要和后面写的一样；持有股票的风险讲的不是生意。"""
    other = "The price of our stock may swing widely, and holders may not get back what they paid for it."
    said = _report(_b("RISKS RELATED TO OUR OPERATIONS", 11), *(part for risk in RISKS for part in (_b(risk), _p(WHY))),
                   _b(group, 11), _b(other), _p(WHY))
    assert _texts(said) == list(RISKS)
    assert not any(group in line for line in said)


def test_the_number_of_the_chapter_printed_on_every_page_does_not_break_it():
    """微软每页头上印一遍「Item 1A」，和下一行粘在一起会变成新的一章。"""
    said = _report(*(part for risk in RISKS for part in (_b("Item 1A", 12), _b(risk), _p(WHY))))
    assert _texts(said) == list(RISKS)


def test_a_quarterly_report_only_repeats_the_risks_of_the_year():
    parts = [part for risk in RISKS for part in (_b(risk), _p(WHY))]
    assert not _report(*parts, form="FORM 10-Q")
    assert _texts(_report(*parts, form="FORM 20-F")) == list(RISKS)


def test_a_report_without_item_numbers_ends_the_chapter_at_the_next_big_title():
    said = _said(
        _b("Annual Report on Form 20-F", 14), _b("Our business", 12), _p("We make machines that pack food."),
        _b("Risk factors", 12), *(part for risk in RISKS for part in (_b(risk), _p(WHY))),
        _b("Information security", 12), _p("Our security team watches the plants around the clock."))
    assert [line for line in said if line in RISKS] == list(RISKS)
    assert not any("security team" in line for line in said)


def test_risks_of_a_foreign_report_named_in_plain_type():
    """20-F 的 Item 3 里，「D. Risk Factors」有的没加粗。"""
    said = _said(
        _b("FORM 20-F", 14), _b("Item 3. Key Information", 12), _p("A. [Reserved]"), _p("D. Risk Factors"),
        *(part for risk in RISKS for part in (_b(risk), _p(WHY))),
        _b("Item 4. Information on the Company", 12), _p("We make machines that pack food for sale abroad."))
    assert [line for line in said if line in RISKS] == list(RISKS)
    assert any("pack food" in line for line in said)


@pytest.mark.parametrize("name", ["Item 1. Business Description", "Item 1. Description of the Business",
                                  "Item 1. Business and Properties", "Item 1. Business Overview"])
def test_other_names_of_the_business_chapter(name):
    """伯克希尔的那一章叫「Business Description」，从前没认出来，整章没收。"""
    said = _said(_b("FORM 10-K", 14), _b(name, 12), _p("Our railroad carries grain, coal and cars across the west."),
                 _b("Item 2. Properties", 12), _p("We own our head office."),
                 _b("Item 7. Management’s Discussion and Analysis", 12), _p("Freight volumes rose from a year ago."))
    assert any("carries grain" in line for line in said) and not any("head office" in line for line in said)
