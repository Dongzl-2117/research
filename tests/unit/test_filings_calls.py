"""业绩电话会、投行大会的逐字稿：谁在说话、哪一段是问、哪一句当小标题。公司、人、话都是编的。"""

import io
from datetime import date

import pytest

from researchlib.filings import NotWanted
from researchlib.filings.calls import convert, gist, held, lead, markdown, speakers, split, turns

GREETING = "Good day, and welcome to the Example Toys third quarter call. All lines have been placed on mute."
FIRST = "Our first question comes from Mary Major with Example Bank. Please go ahead."
SECOND = "The next question is from Paul Minor with Sample Securities. Your line is open."
HOST = "Hello and welcome. With me today is Jane Doe. After her remarks we will open the call for questions."
OPENING = ("Thank you all for joining. Revenue grew because more shoppers came back to our stores, and the vending "
           "machines paid for themselves within six months. We opened forty stores in the quarter and closed two.")
WHY = "Why did gross margin fall in the vending business this quarter?"
FREIGHT = "Freight. We flew in the holiday toys because the ships were late, and that cost us two points of margin."
STORES = "How many stores do you plan to open in Europe next year?"
FORTY = "About forty. Rents are lower than at home, so a store there pays back in nine months instead of twelve."


def said(*texts: str) -> str:
    return markdown(split(turns((False, text) for text in texts)))


def titles(body: str) -> list[str]:
    return [line for line in body.split("\n") if line.startswith("#")]


def scene(*texts: str) -> str:
    """开头照例是话务员、主持的投资者关系负责人，管理层接着讲。"""
    return said("Presentation", "Operator", GREETING, "Pat Poe", "Vice President, Investor Relations", HOST, *texts)


CEO = "Chief Executive Officer, Example Toys"
ASKED = [
    "## Prepared remarks", "### Jane Doe, Chief Executive Officer, Example Toys", "## Questions and answers",
    f"### Mary Major (Example Bank): {WHY}", f"### Paul Minor (Sample Securities): {STORES}"]


def test_names_on_their_own_line_with_the_title_below():
    body = scene(
        "Jane Doe", CEO, OPENING, "Question and Answer", "Operator", FIRST, "Mary Major",
        "Example Bank - Analyst", WHY, "Jane Doe", CEO, FREIGHT, "Operator", SECOND, "Paul Minor",
        "Sample Securities - Analyst", STORES, "Jane Doe", CEO, FORTY)
    assert titles(body) == ASKED
    assert f"**Mary Major:** {WHY}" in body and f"**Jane Doe:** {FREIGHT}" in body
    assert not any(word in body for word in ("placed on mute", "Please go ahead", "Hello and welcome"))


def test_names_followed_by_a_colon():
    body = said(
        f"Operator: {GREETING}", f"Pat Poe, Head of Investor Relations: {HOST}", f"Jane Doe, {CEO}: {OPENING}",
        f"Operator: {FIRST}", f"Mary Major (Example Bank): {WHY}", f"Jane Doe, {CEO}: {FREIGHT}",
        f"Operator: {SECOND}", f"Paul Minor (Sample Securities): {STORES}", f"Jane Doe, {CEO}: {FORTY}")
    assert titles(body) == ASKED


def test_names_in_capitals_split_over_a_column():
    """名字在左边一栏折成两行，说的话在右边：转出来头一行是名，下一行是姓。话务员叫的是全名。"""
    body = said(
        f"OPERATOR: {GREETING}", f"PAT POE: {HOST}", f"JANE DOE: {OPENING}", f"OPERATOR: {FIRST}",
        "MARY Why did gross margin fall", "MAJOR: in the vending business this quarter?",
        f"JANE DOE: {FREIGHT}", f"OPERATOR: {SECOND}", f"PAUL MINOR: {STORES}", f"JANE DOE: {FORTY}")
    assert titles(body)[2:] == ASKED[2:]


def test_a_mark_at_the_end_of_the_line_tells_who_asks():
    """FactSet 在职务那一行的末尾印 Q、A。空格丢光了的职务照样认得出来。"""
    body = scene(
        "Jane Doe", CEO, OPENING, "QUESTION AND ANSWER SECTION", "Operator", FIRST, "Mary Major",
        "Analyst, Example Bank Q", WHY, "Jane Doe", f"{CEO} A", FREIGHT, "Sam Roe",
        "ExecutiveVicePresident&ChiefFinancialOfficer,ExampleToys,Inc. A",
        "And that freight bill will not come back next year.", "Operator", SECOND, "Paul Minor",
        "Analyst, Sample Securities Q", STORES, "Jane Doe", f"{CEO} A", FORTY)
    assert titles(body) == ASKED
    assert "**Sam Roe:** And that freight bill" in body


def test_the_next_speaker_on_the_same_line():
    """前一位说完没换行，下一位的名字跟在同一段里。"""
    body = said(
        f"OPERATOR: {GREETING} PAT POE: {HOST}", f"JANE DOE: {OPENING}",
        f"OPERATOR: {FIRST} MARY MAJOR: {WHY} JANE DOE: {FREIGHT}",
        f"OPERATOR: {SECOND} PAUL MINOR: {STORES} JANE DOE: {FORTY}")
    assert titles(body)[2:] == ASKED[2:] and f"**Jane Doe:** {FREIGHT}" in body


def test_what_is_printed_on_every_page_is_left_out():
    body = scene(
        "Jane Doe", CEO, OPENING, "Copyright © 2026 Example Data", "Operator", FIRST, "Mary Major",
        "Example Bank - Analyst", "Why did gross margin fall in the vending", "1-877-FACTSET", "7",
        "business this quarter?", "Jane Doe", CEO, "[Begin Video]", FREIGHT, "Operator", SECOND, "Paul Minor",
        "Sample Securities - Analyst", STORES, "Jane Doe", CEO, FORTY, "Disclaimer",
        "The information herein is not advice.")
    assert WHY in body  # 夹在中间的页脚拿掉以后，断成两截的一句接回来
    assert not any(word in body for word in ("Copyright", "FACTSET", "Video", "not advice"))


TALK = (
    "Alex Host – Example Bank", "Good morning, everyone. I cover toys here. Jane, thanks for coming.",
    "What brought shoppers back to your stores this year?", "Jane Doe – Example Toys, CEO", OPENING,
    "Alex Host – Example Bank", "How so?", "Jane Doe – Example Toys, CEO", "The machines are cheap to run.",
    "Alex Host – Example Bank", WHY, "Jane Doe – Example Toys, CEO", FREIGHT,
    "Alex Host – Example Bank", STORES, "Jane Doe – Example Toys, CEO", FORTY)


def test_an_interview_has_one_section_per_question():
    """投行大会上一个人从头问到尾，没有话务员，稿子上也没写他是主持人。随口追一句的，留在上一节里。"""
    body = said(*TALK)
    assert titles(body) == [
        "## Questions and answers", "### What brought shoppers back to your stores this year?", f"### {WHY}",
        f"### {STORES}"]
    assert "**Alex Host:** How so?" in body and "**Jane Doe:** The machines are cheap to run." in body


def test_who_asks_and_who_answers():
    """挑公司自己的话的时候，来提问的人说的不要，他追问的几句也不要。"""
    body = scene(
        "Jane Doe", CEO, OPENING, "Operator", FIRST, "Mary Major", "Example Bank - Analyst", WHY, "Jane Doe", CEO,
        FREIGHT, "Mary Major", "Example Bank - Analyst", "Will that freight bill come back next year?", "Jane Doe",
        CEO, "No.", "Operator", SECOND, "Paul Minor", "Sample Securities - Analyst", STORES, "Jane Doe", CEO, FORTY)
    assert speakers(body) == {"Mary Major": True, "Jane Doe": False, "Paul Minor": True}
    assert speakers(said(*TALK)) == {"Alex Host": True, "Jane Doe": False}


def test_a_title_is_a_question_that_can_be_read_alone():
    assert gist(["Hi, thanks for taking my question. Congrats on the quarter. Can you talk about that?",
                 "And then, how should we think about inventory turning slower at the Osaka warehouse?"]) == (
        "How should we think about inventory turning slower at the Osaka warehouse?")
    # 念的免责声明里也有「any」，不是问题。
    assert gist(["Any forward-looking statements made today are based on assumptions as of today."]) == ""
    long = gist(["How do you weigh " + "opening stores in Europe against " * 9 + "buying back shares?"])
    assert len(long) <= 175 and long.endswith(" …")


def test_reading_out_the_disclaimer_is_not_a_title():
    body = said("Alex Host – Example Bank", "Okay, ready? Any forward-looking statements are based on assumptions as "
                "of today, and the company undertakes no obligations to update them.", *TALK[3:])
    assert titles(body)[:2] == ["## Questions and answers", "### Questions and answers"]


def test_a_speech_without_questions_is_refused():
    with pytest.raises(NotWanted):
        convert(io.BytesIO(pdf("Jane Doe", CEO, *[OPENING[:90]] * 8)))


def test_the_list_shows_the_first_questions_without_who_asked():
    call = scene("Jane Doe", CEO, OPENING, "Operator", FIRST, "Mary Major", "Example Bank - Analyst", WHY, "Jane Doe",
                 CEO, FREIGHT, "Operator", SECOND, "Paul Minor", "Sample Securities - Analyst", STORES, "Jane Doe", CEO,
                 FORTY)
    assert lead(call) == f"{WHY} {STORES}"
    assert lead(said(*TALK)) == f"What brought shoppers back to your stores this year? {WHY} {STORES}"


def pdf(*lines: str, made: str = "20261103090000Z") -> bytes:
    """一页的小 PDF：一行一行往下排。没写 xref，pdfium 自己补。"""
    shown = " ".join(f"({line.replace('(', chr(92) + '(').replace(')', chr(92) + ')')}) Tj T*" for line in lines)
    drawn = f"BT /F1 9 Tf 20 TL 40 800 Td {shown} ET"
    objects = (
        "<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R"
        " /Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(drawn)} >>\nstream\n{drawn}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>", f"<< /CreationDate (D:{made}) >>")
    body = "".join(f"{number} 0 obj\n{one}\nendobj\n" for number, one in enumerate(objects, 1))
    return f"%PDF-1.4\n{body}trailer << /Root 1 0 R /Info 6 0 R /Size 7 >>\n%%EOF".encode()


@pytest.mark.parametrize("line, day", [
    ("Example Toys Q3 2026 Earnings Call, October 28, 2026", date(2026, 10, 28)),
    ("28-Oct-2026", date(2026, 10, 28)),
    ("Example Toys Q3 2026 Earnings Call", date(2026, 11, 3))])  # 没写哪天的，用做成 PDF 那天
def test_which_day_it_was(line, day):
    assert held(io.BytesIO(pdf(line))) == day
