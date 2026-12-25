"""业绩电话会、投行大会的逐字稿：谁在说话、哪一段是问、哪一句当小标题。公司、人、话都是编的。"""

import io
from datetime import date

import pypdfium2 as pdfium
import pytest

from researchlib.filings import NotWanted
from researchlib.filings.calls import (
    _Printed,
    by_company,
    convert,
    gist,
    held,
    lead,
    markdown,
    speakers,
    split,
    turns,
)
from researchlib.filings.pdf import Block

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
    assert "**Sam Roe, Executive Vice President & Chief Financial Officer, Example Toys, Inc.:** And that" in body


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


VENDING = "Example Toys, Inc. - Group GM for Vending (Machines), and Stores"
BROUGHT = "What brought shoppers back to your stores this year?"


def test_the_label_fills_the_line_and_the_answer_follows():
    """LSEG 记的：名字、公司、职务占满一行，说的话接在同一段里。头一页的名单上，名字和公司中间没有横线。"""
    body = said(
        "CORPORATE PARTICIPANTS", f"Jane Doe {VENDING}", "CONFERENCE CALL PARTICIPANTS",
        "Alex Host Example Bank Inc. - Analyst", "PRESENTATION", f"Alex Host - Example Bank Inc. - Analyst {BROUGHT}",
        f"Jane Doe - {VENDING} {OPENING}", "Alex Host - Example Bank Inc. - Analyst", WHY,
        f"Jane Doe - {VENDING} {FREIGHT}", "Alex Host - Example Bank Inc. - Analyst", STORES,
        f"Jane Doe - {VENDING} {FORTY}")
    assert titles(body) == ["## Questions and answers", f"### {BROUGHT}", f"### {WHY}", f"### {STORES}"]
    # 头一次开口写上职务，后面只写名字。
    assert f"**Jane Doe, {VENDING}:** {OPENING}" in body and f"**Jane Doe:** {FREIGHT}" in body


def test_first_names_in_capitals_without_a_colon():
    """左边一栏只印名，没有冒号，全名在头一页的名单上。别的大写词开头的（「AI Agents …」）不是人。"""
    body = said(
        "Jane Doe Example Toys – Chief Executive Officer", "Alex Host Example Bank – Analyst", "PRESENTATION",
        "ALEX Good morning. I cover toys here.", "JANE Thank you for having me.", f"ALEX {BROUGHT}", f"JANE {OPENING}",
        "AI Agents run the tills now.", f"ALEX {WHY}", f"JANE {FREIGHT}",
        f"ALEX {STORES}", f"JANE {FORTY}", "ALEX When do the new machines arrive from Osaka?", "JANE In the spring.")
    assert titles(body)[:3] == ["## Questions and answers", f"### {BROUGHT}", f"### {WHY}"]  # 打招呼不单立一章
    assert f"**Alex Host:** {WHY}" in body and f"**Jane Doe:** {FREIGHT}" in body
    assert "\n\nAI Agents run the tills now.\n" in body


CFO = "Chief Financial Officer, Example Toys"
MACHINES = "Will the vending machines be sold to other shops, and what would you charge for one?"
OSAKA = "When do the new machines arrive from Osaka?"


def test_the_reader_of_written_questions_answers_some_himself():
    """财务长替分析师念写来的问题，有的自己答，答完接着念下一位：一位一节，他答的算他说的，不算提问的。"""
    own = (f"I'll take that one. {FORTY} We only sign where the landlord pays for the fitting out, and we close a "
           "store that has not paid back within eighteen months.")
    adds = "I would add one thing. How do we know that freight will not come back? The ships for next year are booked."
    body = scene(
        "Sam Roe", CFO, "Thank you, Pat. Before we jump into the questions, Jane, would you like to open with any "
        "remarks?", "Jane Doe", CEO, OPENING,
        "Sam Roe", CFO, "Our first question comes from Mary Major at Example Bank, who asked, why did gross margin "
        "fall in the vending business this quarter?", "Jane Doe", CEO, FREIGHT, "Sam Roe", CFO, adds, "Jane Doe", CEO,
        "Right.", "Sam Roe", CFO, "The next question comes from Paul Minor at Sample & Co., who asks, how many stores "
        "do you plan to open in Europe next year?", f"{own} Our next question is from Ann Poe at J.P.",
        f"Morgan. {MACHINES}",
        "Jane Doe", CEO, "We have no plan to sell them.",
        "Sam Roe", CFO, f"Our final question comes from Mary Major at Example Bank. {OSAKA}", "Jane Doe", CEO,
        "In the spring.")
    assert titles(body) == [
        *ASKED[:3], f"### Mary Major (Example Bank): {WHY}", f"### Paul Minor (Sample & Co): {STORES}",
        f"### Ann Poe (J.P. Morgan): {MACHINES}", f"### Mary Major (Example Bank): {OSAKA}"]
    assert f"**Mary Major:** {WHY}" in body and f"**Paul Minor:** {STORES}" in body
    assert f"**Sam Roe:** {own}\n" in body and f"**Sam Roe:** {adds}\n" in body
    assert speakers(body) == {
        "Mary Major": True, "Jane Doe": False, "Paul Minor": True, "Sam Roe": False, "Ann Poe": True}


def test_every_question_read_out_has_its_own_section():
    """主持人只念不答。没带问号的那一句也是一位分析师问的；散场的话不是问题。"""
    reads = ("Pat Poe", "Vice President, Investor Relations")
    europe = "As you look at Europe over the next five years, should investors expect stores in Portugal."
    body = scene(
        "Jane Doe", CEO, OPENING, *reads, f"Our first question comes from Mary Major of Example Bank. {WHY}",
        "Jane Doe", CEO, FREIGHT, *reads, f"Our next question comes from Paul Minor of Sample Securities. {europe}",
        "Jane Doe", CEO, FORTY, *reads, f"We have another question from Ann Poe of Sample Trust. {STORES}",
        "Jane Doe", CEO, FORTY, *reads, f"The next one is a question from Ann Poe of Sample Trust. {MACHINES}",
        "Jane Doe", CEO, "We have no plan to sell them.", *reads,
        f"The last question comes from Mary Major of Example Bank. {OSAKA}", "Jane Doe", CEO, "In the spring.", *reads,
        "I want to thank everybody for joining us, and we will see you next quarter.")
    assert titles(body) == [
        *ASKED[:3], f"### Mary Major (Example Bank): {WHY}", f"### Paul Minor (Sample Securities): {europe}",
        f"### Ann Poe (Sample Trust): {STORES}", f"### Ann Poe (Sample Trust): {MACHINES}",
        f"### Mary Major (Example Bank): {OSAKA}"]
    assert "**Pat Poe:** Our first question comes from Mary Major" in body  # 他一句没答，念的照旧写他念的
    assert "thank everybody" not in body


def test_the_clock_can_stand_in_the_middle_of_a_paragraph():
    body = said(
        f"[0:10] Alex Host: {BROUGHT}", f"[0:30] Jane Doe: {OPENING}",
        f"[2:10] Alex Host: {WHY} [2:20] Jane Doe: {FREIGHT} [3:10] Alex Host: {STORES} [3:20] Jane Doe: {FORTY}",
        f"[1:02:10] Alex Host: {OSAKA}", "[1:02:20] Jane Doe: In the spring.")
    assert titles(body)[1:] == [f"### {BROUGHT}", f"### {WHY}", f"### {STORES}", f"### {OSAKA}"]
    assert f"**Jane Doe:** {FREIGHT}" in body and "[" not in body


def test_a_short_sentence_is_not_a_name():
    """「Go Red Sox.」下面一行正好是下一位的名字和职务：不是一个叫 Go Red Sox. 的人。"""
    body = said(
        *TALK[:-1], f"{FORTY} That is all for", "Alex Host – Example Bank", "Go Blue Whales.",
        "Jane Doe – Example Toys, CEO", "I would say go Red Foxes.")
    assert "Go Blue Whales.:**" not in body and "I would say go Red Foxes." in body


def test_who_asks_and_who_answers():
    """挑公司自己的话的时候，来提问的人说的不要，他追问的几句也不要。"""
    body = scene(
        "Jane Doe", CEO, OPENING, "Operator", FIRST, "Mary Major", "Example Bank - Analyst", WHY, "Jane Doe", CEO,
        FREIGHT, "Mary Major", "Example Bank - Analyst", "Will that freight bill come back next year?", "Jane Doe",
        CEO, "No.", "Operator", SECOND, "Paul Minor", "Sample Securities - Analyst", STORES, "Jane Doe", CEO, FORTY)
    assert speakers(body) == {"Mary Major": True, "Jane Doe": False, "Paul Minor": True}
    assert speakers(said(*TALK)) == {"Alex Host": True, "Jane Doe, Example Toys, CEO": False, "Jane Doe": False}


def test_a_title_is_a_question_that_can_be_read_alone():
    assert gist(["Hi, thanks for taking my question. Congrats on the quarter. Can you talk about that?",
                 "And then, how should we think about inventory turning slower at the Osaka warehouse?"]) == (
        "How should we think about inventory turning slower at the Osaka warehouse?")
    # 念的免责声明里也有「any」，不是问题。
    assert gist(["Any forward-looking statements made today are based on assumptions as of today."]) == ""
    # 只说有个问题的，排在问句后面。
    assert gist(["We have another question from Mary Major of Example Bank.", "What do you charge?"]) == (
        "What do you charge?")
    # 整句在引号里、写着是谁问的。
    assert gist([f"Mary asks, “{WHY}”"]) == gist([f"“{WHY}” Mary asks."]) == WHY
    long = gist(["How do you weigh " + "opening stores in Europe against " * 9 + "buying back shares?"])
    assert len(long) <= 175 and long.endswith(" …")


def test_reading_out_the_disclaimer_is_not_a_title():
    body = said("Alex Host – Example Bank", "Okay, ready? Some comments Ms. Doe may make today could be considered "
                "forward looking. These statements involve risks and uncertainties. Any forward-looking statements are "
                "based on assumptions as of today, and the company undertakes no obligations to update them.",
                *TALK[3:])
    assert titles(body)[:2] == ["## Questions and answers", f"### {WHY}"]
    assert "Okay, ready?" in body


def test_a_speech_without_questions_is_refused():
    with pytest.raises(NotWanted):
        convert(io.BytesIO(pdf("Jane Doe", CEO, *[OPENING[:90]] * 8)))


def test_the_list_shows_the_first_questions_without_who_asked():
    call = scene("Jane Doe", CEO, OPENING, "Operator", FIRST, "Mary Major", "Example Bank - Analyst", WHY, "Jane Doe",
                 CEO, FREIGHT, "Operator", SECOND, "Paul Minor", "Sample Securities - Analyst", STORES, "Jane Doe", CEO,
                 FORTY)
    assert lead(call) == f"{WHY} {STORES}"
    assert lead(said(*TALK)) == f"What brought shoppers back to your stores this year? {WHY} {STORES}"


def test_only_what_the_company_says_is_left():
    """分析师问的那几句抄出来，看着就是公司说的。长的一问、一答切成几段，后面几段没有名字，接着算同一个人的。"""
    asks = {"Mary Major": True, "Jane Doe": False}
    question = f"Mary Major (Example Bank): {WHY}"
    rows = [
        {"heading": "Jane Doe, CEO", "lang": None, "body": OPENING},
        {"heading": question, "lang": None, "body": "Mary Major: Thanks for taking my question."},
        {"heading": question, "lang": None, "body": f"And one more. {WHY}\nJane Doe: {FREIGHT}"},
        {"heading": question, "lang": None, "body": FORTY},
        # 太短、并在一起的几节，节名写在正文里；译文里名字也译了，冒号是全角的。
        {"heading": question, "lang": None, "body": f"{question}\nMary Major: Hi.\nJane Doe: {FORTY}"},
        {"heading": "玛丽·梅杰（示例银行）：毛利率为什么下降？", "lang": "zh",
         "body": "玛丽·梅杰： 谢谢。毛利率为什么下降？\n简·多伊： 运费。节日的玩具是空运来的。"},
    ]
    assert [said for _row, said in by_company(rows, asks)] == [
        [OPENING], [FREIGHT], [FORTY], [FORTY], ["简·多伊： 运费。节日的玩具是空运来的。"]]
    assert [said for _row, said in by_company(rows, asks, named=True)][1:4] == [
        [f"Jane Doe: {FREIGHT}"], [FORTY], [f"Jane Doe: {FORTY}"]]


def test_who_answers_first_with_the_role_beside_the_name_is_the_company():
    """前面没介绍过的，头一次开口连着职务，照样认得出不再是主持人在说。职务里自己带括号的、译文里的也是。"""
    body = said(*TALK)
    opening = "\n".join(body.split("\n\n")[2:5]).replace("**", "")
    role = "President (Europe)"
    asks = {**speakers(body), f"John Roe, {role}": False}
    rows = [
        {"heading": TALK[2], "lang": None, "body": opening},
        {"heading": STORES, "lang": None, "body": f"Alex Host: {STORES}\nJohn Roe, {role}: {FORTY}"},
        {"heading": "亚历克斯·霍斯特（示例银行）：毛利率为什么下降？", "lang": "zh", "body": "\n".join((
            "亚历克斯·霍斯特： 谢谢。", "第一，我想问：为什么？",
            "简·多伊，首席执行官： 运费。节日的玩具是空运来的。"))},
    ]
    assert [said for _row, said in by_company(rows, asks)] == [
        [OPENING], [FORTY], ["简·多伊，首席执行官： 运费。节日的玩具是空运来的。"]]


def test_a_translated_call_still_tells_who_is_speaking():
    """译文里名字后面的冒号是全角的，多半不空格。名字没译的照名单认，译了的看小标题、看报没报职务；「我有两个问题：」
    不是报名字，接着算同一个人的。"""
    asks = {"Mary Major": True, "Paul Minor": True, "Jane Doe": False, "John Q. Roe": False}

    def left(heading: str, *said: str) -> list[str]:
        rows = [{"heading": heading, "lang": "zh", "body": "\n".join(said)}]
        return [line for _row, lines in by_company(rows, asks) for line in lines]

    assert left("毛利率为什么下降？", "Mary Major：谢谢。", "我有两个问题：", "为什么下降？", "Jane Doe：运费。",
                "Mary Major：没了？", "Roe：还有关税。") == ["运费。", "Roe：还有关税。"]
    asked = "玛丽·梅杰（示例银行）：毛利率为什么下降？"
    answer = ["简·多伊：运费。", "我们是这样想的：", "先备货。"]
    assert left(asked, "玛丽·梅杰：谢谢。", "最后，你们的首席财务官说：", "会好的。", *answer) == answer
    # 头一次开口报了职务的，后面只写名字也认得。
    chief, later = "多伊，示例玩具公司首席执行官：运费。", "多伊：明年会好。"
    again = ("玛丽·梅杰：明年呢？", "多伊，我想问的是：", "会不会好？")
    assert left(asked, "玛丽·梅杰：谢谢。", chief, *again, later) == [chief, later]
    # 几节太短、并成一段的，后一节的节名写在正文里。
    assert left(asked, chief, "Paul Minor（样本证券）：门店呢？", later) == [chief, later]


def test_the_one_whose_question_is_read_out_is_not_the_company():
    """主持人替分析师念写来的问题：问的人没开过口，名字只在小标题里。几节并成一段，节名写在正文里的，照样不是公司说的。"""
    body = "\n\n".join(("## 问答", f"### Pat Lee (Example Bank): {WHY}", f"**Alex Host:** Pat asks: {WHY}",
                       f"**Jane Doe:** {FREIGHT}"))
    asks = speakers(body)
    assert asks == {"Pat Lee": True, "Alex Host": True, "Jane Doe": False}
    merged = f"Pat Lee (Example Bank): {WHY}\nAlex Host: Pat asks. {WHY}\nJane Doe: {FREIGHT}"
    rows = [{"heading": STORES, "lang": None, "body": f"Jane Doe: {FORTY}\n{merged}"}]
    assert [said for _row, said in by_company(rows, asks)] == [[FORTY, FREIGHT]]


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


def test_the_spaces_come_from_the_line_that_matches_furthest():
    """每次开口都印一遍名字和职务，开头一样的有好几处：照接着说的话也对得上的那一处补空格。"""
    document = pdfium.PdfDocument(pdf("Jane Doe - Example Toys, Inc. - CEO Thank you.",
                                      "Jane Doe - Example Toys, Inc. - CEO No, freight will fall."))
    glued = Block("p", 1, "JaneDoe-ExampleToys,Inc.-CEO No,freightwillfall.", last_page=1)
    assert _Printed(document).spaced(glued) == "Jane Doe - Example Toys, Inc. - CEO No, freight will fall."


@pytest.mark.parametrize("line, day", [
    ("Example Toys Q3 2026 Earnings Call, October 28, 2026", date(2026, 10, 28)),
    ("28-Oct-2026", date(2026, 10, 28)),
    ("Example Toys Q3 2026 Earnings Call", date(2026, 11, 3))])  # 没写哪天的，用做成 PDF 那天
def test_which_day_it_was(line, day):
    assert held(io.BytesIO(pdf(line))) == day
