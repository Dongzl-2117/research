"""美股公司在两份财报中间登的 8-K、6-K：挑哪几份、剪掉哪些套话。公司、人和数都是编的。"""

import pytest

from researchlib.filings import NotWanted, updates_us


@pytest.mark.parametrize("form, items, opened", [
    ("8-K", "5.02,9.01", True),
    ("8-K", "1.01,2.03", True),
    ("8-K", "7.01,9.01", True),
    ("6-K", "", True),
    # 业绩、发债、投票结果、更正版。
    ("8-K", "2.02,9.01", False),
    ("8-K", "5.07", False),
    ("8-K/A", "5.02", False),
    ("10-Q", "", False),
])
def test_the_directory_says_which_ones_to_open(form, items, opened):
    assert updates_us.worth_opening(form, items) is opened


def web(*lines: str) -> bytes:
    """一页网页：「# 」开头的是一行黑体小标题，「| 」开头的是一行表格。"""
    rows = {"# ": "<p><b>{}</b></p>", "| ": "<table><tr><td>{}</td></tr></table>"}
    return ("<html><body>" + "".join(
        rows[line[:2]].format(line[2:].replace(" | ", "</td><td>")) if line[:2] in rows else f"<p>{line}</p>"
        for line in lines) + "</body></html>").encode()


COVER = ("UNITED STATES SECURITIES AND EXCHANGE COMMISSION", "FORM 8-K", "CURRENT REPORT",
         "Acme Corporation", "Indicate by check mark whether the registrant is an emerging growth company.")
SIGNED = ("# SIGNATURE", "Pursuant to the requirements of the Securities Exchange Act of 1934, the registrant has duly "
          "caused this report to be signed.", "/s/ Mary Major", "Corporate Secretary")


def filed(*lines: str, **exhibits: tuple[str, ...]) -> updates_us.Filed:
    """一份 8-K：封面、条目、签名，后面接着附件（ex1 是附件 99.1）。"""
    page = web(*COVER, *lines, *SIGNED)
    for name, text in exhibits.items():
        page += updates_us.seam(f"99.{name[2:]}") + web(*text)
    return updates_us.split(page)


def told(*lines: str, **exhibits: tuple[str, ...]) -> str:
    return updates_us.markdown(*updates_us.told(filed(*lines, **exhibits)))


SEE_IT = "A copy of the press release is attached hereto as Exhibit 99.1 and is incorporated herein by reference."
RELEASE = (
    "Exhibit 99.1", "FOR IMMEDIATE RELEASE", "# Acme to Acquire Globex for $4.2 Billion",
    "SPRINGFIELD, Ill. — March 3, 2027 — Acme Corporation (NYSE: ACME) today announced that it has agreed to buy "
    "Globex, a maker of warehouse robots, for $31.50 a share in cash. Goldstar Partners is serving as financial "
    "advisor to Acme.",
    "“Our customers have asked for robots that can lift a pallet,” said Jane Roe, chief executive officer of Acme. The "
    "company will hold a conference call at 8:30 a.m. ET today to discuss the transaction.",
    "# About Acme", "Acme makes conveyor belts in 14 countries.",
    "# Forward-Looking Statements", "This release contains forward-looking statements within the meaning of the law.",
    "# Media Contact", "press@example.com")


def test_items_and_exhibits_are_taken_apart():
    one = filed("# Item 8.01. Other Events.", f"On March 3, 2027, Acme agreed to buy Globex. {SEE_IT}",
                "# Item 9.01. Financial Statements and Exhibits.", "(d) Exhibits", ex1=RELEASE)
    assert list(one.items) == ["8.01", "9.01"] and one.titles["8.01"] == "Other Events"
    assert [block.text for block in one.items["9.01"]] == ["(d) Exhibits"]  # 签名那一块不在里面
    assert list(one.exhibits) == ["99.1"] and not one.said


def test_a_page_whose_items_cannot_be_read_is_not_taken_for_paperwork():
    """网页换了样子，一条也认不出来：要报出来，不能当成不是大事悄悄不收。"""
    with pytest.raises(ValueError, match="一条也没认出来"):
        filed("On March 3, 2027, Acme agreed to buy Globex.")


def test_a_press_release_is_kept_from_its_headline_to_the_boilerplate():
    body = told("# Item 8.01 Other Events", f"On March 3, 2027, Acme issued a press release. {SEE_IT}", ex1=RELEASE)
    assert body == (
        "## Acme to Acquire Globex for $4.2 Billion\n\n"
        "SPRINGFIELD, Ill. — March 3, 2027 — Acme Corporation (NYSE: ACME) today announced that it has agreed to buy "
        "Globex, a maker of warehouse robots, for $31.50 a share in cash.\n\n"
        "“Our customers have asked for robots that can lift a pallet,” said Jane Roe, chief executive officer of "
        "Acme.\n")
    assert updates_us.lead(body) == "Acme to Acquire Globex for $4.2 Billion"


def test_conditions_the_release_leaves_out_are_added_from_the_filing():
    """新闻稿只说谈成了；多少股、什么价、买满多少才给，只写在主文件里。写过的不再写一遍。"""
    body = told(
        "# Item 1.01. Entry into a Material Definitive Agreement.",
        "On March 3, 2027, Acme Corporation agreed to buy Globex, a maker of warehouse robots, for $31.50 a share in "
        "cash.",
        "Acme will pay Globex a termination fee of $180 million if regulators have not approved the merger by June 30, "
        "2028. The foregoing description is qualified in its entirety by reference to the agreement, which is "
        "attached as Exhibit 2.1.",
        "# Item 7.01. Regulation FD Disclosure.", SEE_IT, ex1=RELEASE)
    assert body.endswith(
        "## Entry into a Material Definitive Agreement\n\nAcme will pay Globex a termination fee of $180 million if "
        "regulators have not approved the merger by June 30, 2028.\n")
    assert body.count("$31.50") == 1


def test_when_a_deal_will_close_is_kept_with_its_conditions():
    """什么时候完成，常和「以惯常的交割条件为前提」写在一句里；只讲条件的那一句照旧不要。"""
    body = told(
        "# Item 1.01. Entry into a Material Definitive Agreement.",
        "On March 3, 2027, Acme Corporation agreed to buy Globex, a maker of warehouse robots, for $31.50 a share in "
        "cash. The transaction is expected to close in the first half of 2028, subject to the satisfaction of "
        "customary closing conditions, including receipt of regulatory approvals. The merger agreement contains "
        "customary representations and warranties.")
    assert body.endswith("in cash. The transaction is expected to close in the first half of 2028, subject to the "
                         "satisfaction of customary closing conditions, including receipt of regulatory approvals.\n")


PEOPLE = "# Item 5.02. Departure of Directors or Certain Officers; Appointment of Certain Officers."
OTHER = "# Item 8.01. Other Events."


def test_who_leaves_and_who_comes_is_kept_without_the_pay():
    body = told(
        PEOPLE,
        "On March 3, 2027, John Doe, Chief Financial Officer of Acme, notified the company that he will retire on "
        "June 30, 2027. Mary Major, 51, Senior Vice President, Finance, will succeed him.",
        "Ms. Major will receive an annual base salary of $800,000 and a target bonus of 125% of her base salary.",
        "There are no family relationships between Ms. Major and any director of the company.")
    assert body == (
        "On March 3, 2027, John Doe, Chief Financial Officer of Acme, notified the company that he will retire on "
        "June 30, 2027. Mary Major, 51, Senior Vice President, Finance, will succeed him.\n")
    assert updates_us.lead(body).endswith("will retire on June 30, 2027.")


@pytest.mark.parametrize("lines", [
    # 进董事会、换会计主管、发奖金、走手续：每家每年都有。
    (PEOPLE, "On March 3, 2027, the Board of Directors of Acme elected Mary Major to serve as a member of the Board."),
    (PEOPLE, "On March 3, 2027, Mary Major was appointed Chief Accounting Officer of Acme, succeeding John Doe."),
    (PEOPLE, "On March 3, 2027, the Compensation Committee approved the 2027 bonus plan for the Chief Executive "
             "Officer."),
    (OTHER, "On March 3, 2027, Acme issued $2 billion aggregate principal amount of its 4.50% notes due 2037."),
    (OTHER, "On March 3, 2027, the Board declared a quarterly cash dividend of $0.40 per share."),
    (OTHER, "Acme will be meeting with investors. The slides are attached as Exhibit 99.1."),
])
def test_paperwork_is_not_kept(lines):
    with pytest.raises(NotWanted):
        told(*lines)


@pytest.mark.parametrize("item, line", [
    ("# Item 2.05. Costs Associated with Exit or Disposal Activities.",
     "On March 3, 2027, Acme decided to close 40 of its 900 stores and expects charges of about $120 million, of which "
     "$70 million will be paid in cash."),
    (OTHER, "On March 3, 2027, the Board authorized the repurchase of an additional $5 billion of common stock and "
            "declared a quarterly dividend of $0.40 per share."),
    (OTHER, "On March 3, 2027, Acme priced its $3 billion equity capital raise, made up of common stock and "
            "convertible preferred stock."),
    (OTHER, "On March 3, 2027, the government told Acme that a license is required to sell its robots abroad. Acme "
            "expects charges of up to $600 million for inventory and purchase commitments."),
    ("# Item 3.01. Notice of Delisting or Transfer of Listing.",
     "On March 3, 2027, Acme told the NYSE that it will move its listing to Nasdaq."),
])
def test_what_happened_to_the_business_is_kept(item, line):
    assert told(item, line) == f"{line}\n"


def test_a_founder_who_will_not_stand_again_is_news():
    line = ("On March 3, 2027, Jane Roe informed the company that she will not stand for re-election as a director. "
            "Ms. Roe will remain chairwoman of the Board until the annual meeting.")
    assert told(PEOPLE, line) == f"{line}\n"


def foreign(*lines: str, **exhibits: tuple[str, ...]) -> updates_us.Filed:
    page = web("FORM 6-K", "REPORT OF FOREIGN PRIVATE ISSUER", "Form 20-F ☒ Form 40-F ☐", *lines, *SIGNED)
    for name, text in exhibits.items():
        page += updates_us.seam(f"99.{name[2:]}") + web(*text)
    return updates_us.split(page)


FAB = ("# Acme Foundry to Build Its Third Plant in Ohio",
       "HSINCHU, Taiwan, R.O.C., March 3, 2027 – Acme Foundry today announced that it will spend about US$22 billion "
       "on a new plant in Ohio, which will employ 2,000 people and start production in 2029. The plant will make "
       "chips for cars and phones, and customers have already booked half of its capacity for the first three years.")


def test_a_foreign_company_is_judged_by_its_headline():
    title, blocks = updates_us.told(foreign(*FAB))
    assert title == "Acme Foundry to Build Its Third Plant in Ohio" and "US$22 billion" in blocks[0].text
    monthly = ("# Acme Foundry February 2027 Revenue Report", FAB[1])
    with pytest.raises(NotWanted):
        updates_us.told(foreign(*monthly))


def test_a_release_set_as_one_paragraph_is_taken_apart():
    """整页是一段：抬头、题目、正文连着。"""
    page = ("Acme Bank 1 Main Street, Springfield News release: IMMEDIATE RELEASE Acme Bank Names Mary Major Chief "
            "Financial Officer. Springfield, March 3, 2027 – Acme Bank (NYSE: ACBK) today announced that Mary Major "
            "will succeed John Doe as Chief Financial Officer after the results for the first quarter of 2028 are "
            "published. Acme Bank (NYSE: ACBK) is a leading financial services firm based in Springfield.")
    body = told(PEOPLE, f"On March 3, 2027, Acme Bank made a leadership change. {SEE_IT}", ex1=(page,))
    assert body == (
        "## Acme Bank Names Mary Major Chief Financial Officer\n\nSpringfield, March 3, 2027 – Acme Bank (NYSE: ACBK) "
        "today announced that Mary Major will succeed John Doe as Chief Financial Officer after the results for the "
        "first quarter of 2028 are published.\n")


def test_points_become_a_list():
    body = told("# Item 8.01. Other Events.",
                "On March 3, 2027, Acme told employees how the new organization will work from the first of April:",
                "• The robots group and the belts group will report to Jane Roe.",
                "• Regional sales teams in 14 countries will be merged into three.")
    assert body.endswith("- The robots group and the belts group will report to Jane Roe.\n"
                         "- Regional sales teams in 14 countries will be merged into three.\n")


def test_the_line_under_the_title_skips_section_names():
    body = "### Appointment of Mary Major\n\nMary Major, 51, will run Acme. She joined in 2009.\n"
    assert updates_us.lead(body) == "Mary Major, 51, will run Acme."
    assert updates_us.lead(f"{'word ' * 200}.").endswith("…")
