"""没放进正文的章节：折起来放在原来的地方，一个字不少。公司、数字都是编的。"""

import json
import re
from dataclasses import asdict

from researchlib.filings import convert
from researchlib.filings.article import parse
from researchlib.filings.folded import Fold, folds
from researchlib.filings.page import contents, fold_html, fold_name, pages_of, to_html
from researchlib.filings.pdf import Block, Filing, Look, Table
from researchlib.filings.ranks import filing_article
from researchlib.filings.select import article_md

BODY = "本集团于报告期内的业务保持平稳，管理层会继续留意市场的变化，并按需要调整开店的节奏。"


def head(text, level=2, *, page=2, left=False, em=0.0):
    return Block("h", page, text, level, left=left, look=Look(em, True, False, 0, False) if em else None)


def say(text=BODY, *, page=2, left=False):
    return Block("p", page, text, left=left)


def folded(*blocks):
    return folds(blocks, list, article_md)


def names(found):
    return [[text for _at, _level, text in fold.titles] for fold in found]


def rows(found) -> list[dict]:
    """``filing_folds`` 里的行，照 ``queries.filing_folds`` 读出来的样子。"""
    return [{**asdict(fold), "ord": number, "titles": [list(title) for title in fold.titles],
             "opening": fold.body_md[:300]} for number, fold in enumerate(found)]


def test_what_is_left_out_is_folded_where_it_stood():
    found = folded(head("业务回顾"), say(), head("企业管治报告", page=3, left=True), say(page=3, left=True),
                   say(page=5, left=True), head("财务回顾", page=6), say(page=6))
    assert names(found) == [["企业管治报告"]]
    assert (found[0].after, found[0].first_page, found[0].last_page) == (2, 3, 5)  # 接在「业务回顾」和它那一段后面
    assert found[0].body_md.count(BODY) == 2 and "业务回顾" not in found[0].body_md
    assert folded(head("业务回顾"), say()) == ()


def test_one_chapter_to_a_line():
    """挨着的几章没留，一章一行；几个小节在一起的合成一行。"""
    def left(text, level, body=BODY):
        return [head(text, level, left=True), say(body, left=True)]

    chapters = folded(say(), *left("企业管治报告", 2), *left("董事会构成", 3), *left("风险管理报告", 2, BODY * 12))
    assert names(chapters) == [["企业管治报告"], ["风险管理报告"]]
    sections = folded(say(), *left("股份计划", 3), *left("足够公众持股量", 3), *left("释义", 2), *left("附录", 3))
    assert names(sections) == [["股份计划", "足够公众持股量"], ["释义"]]


def test_chapters_of_a_sentence_or_two_share_a_line():
    """「矿山安全」「高管薪酬」底下各一句「不适用」：并成一行，不然一长串，点开都只有一句。"""
    long = say(BODY * 12, left=True)
    found = folded(
        say(), head("风险因素全文", left=True), long, head("矿山安全", left=True), say("不适用。", left=True),
        head("高管薪酬", left=True), say("见股东大会通函。", left=True), head("附件目录", left=True), long)
    assert names(found) == [["风险因素全文"], ["矿山安全", "高管薪酬"], ["附件目录"]]


def test_a_word_or_two_and_empty_titles_are_not_listed():
    assert folded(say(), say("本报告未经审计。", left=True), head("附录", left=True)) == ()


def test_a_report_loses_nothing():
    """正文加上折着的，就是整份：年报里没留的「企业管治报告」放回两章中间。"""
    filing = Filing(9, [
        head("管理层讨论与分析", em=18), say("本年收入为人民币12亿元，同比增长8%，主要由于门店增加。"),
        head("企业管治报告", em=18, page=3), say("董事会由五名董事组成。" + BODY, page=3),
        head("财务报表", em=18, page=5), head("合并利润表", em=14, page=5),
        Block("t", 5, table=Table([["", "2025年"], ["收入", "1,200"]], 0, 0, 5, 1))])
    text, picked = filing_article(filing, "cn", whole=False)
    assert "董事会由五名董事组成" not in text and "同比增长8%" in text
    assert names(picked.folds) == [["企业管治报告"]] and "董事会由五名董事组成" in picked.folds[0].body_md
    before = [part for part in parse(text) if part.kind != "page"][:picked.folds[0].after]
    assert [part.text for part in before if part.kind == "h"] == ["管理层讨论与分析"]


def test_an_american_report_loses_nothing_either():
    """风险因素正文里一条只留一句，全文折在这几句后面；「Item 9A」没留，折在它原来的位置。"""
    why = "If one of them stopped shipping, we would need several quarters to qualify another, and sales would fall. "
    risks = [f"We depend on {part} that few suppliers make, and losing one of them would stop our plants for quarters."
             for part in ("motors", "belts", "sensors", "valves", "bearings", "pumps")]

    def head(text):
        return f'<p style="font-size:12pt;font-weight:700">{text}</p>'

    def say(text, weight=400):
        return f'<p style="font-size:10pt;font-weight:{weight}">{text}</p>'

    page = "".join((
        head("FORM 10-K"), head("Item 1. Business"), say("We make machines that pack food, and we service them."),
        head("Item 1A. Risk Factors"), *(say(risk, 700) + say(why * 2) for risk in risks),
        head("Item 7. Management’s Discussion and Analysis of Financial Condition"),
        say("Net sales rose because customers bought more machines than a year ago."),
        head("Item 9A. Controls and Procedures"), say("Our officers judged that the controls worked. " * 2)))
    result = convert.convert_web(f"<html><body>{page}</body></html>".encode(), whole=False)
    assert why[:40] not in result.body_md and "controls worked" not in result.body_md
    risk, controls = result.folds
    assert "Risk Factors" in risk.titles[0][2] and risk.body_md.count(why[:40]) == 12
    assert "Controls and Procedures" in controls.titles[0][2] and "controls worked" in controls.body_md
    kept = [part for part in parse(result.body_md) if part.kind != "page"]
    assert kept[risk.after - 1].text == risks[-1] and controls.after == len(kept)


def test_folds_survive_the_trip_between_processes(monkeypatch):
    fold = Fold(2, 3, 5, ((0, 2, "企业管治报告"), (4, 2, "风险管理报告")), 88, "## 企业管治报告\n\n说明。")
    sent = json.loads(json.dumps(asdict(convert.Result("正文" * 400, 9, (), 1.0, (9, 0, 0, 0), folds=(fold,)))))
    monkeypatch.setattr(convert, "isolated", lambda *_args, **_options: sent)
    monkeypatch.setattr(convert, "problem", lambda _result: "")
    assert convert.run(b"%PDF", "hk", whole=True).folds == (fold,)


# ---- 阅读页 ----------------------------------------------------------------------------------

REPORT = (head("业务回顾"), head("线下门店", 3), say(), head("企业管治报告", page=3, left=True), say(page=3, left=True),
          head("董事会构成", 3, page=4, left=True), say(page=4, left=True), head("财务回顾", page=6), say(page=6),
          head("（a）准则", 4, page=7, left=True), say(page=7, left=True), head("（b）租赁", 4, page=7, left=True),
          say(page=8, left=True))


def test_the_page_shows_one_line_in_the_old_place():
    parts, found = parse(article_md([block for block in REPORT if not block.left])), rows(folded(*REPORT))
    html = to_html(parts, folds=found, base="/articles/7/folded/")
    order = [html.index(text) for text in (">线下门店<", 'id="f0"', ">财务回顾<", 'id="f1"')]
    assert order == sorted(order)
    assert "企业管治报告" in html and "第 3–4 页" in html and "董事会构成" not in html  # 里面的点开才取
    assert html.count('data-from="/articles/7/folded/0"') == 1 and "（a）准则，等 2 节" in html


def test_the_contents_list_what_is_folded_in_its_place():
    parts, found = parse(article_md([block for block in REPORT if not block.left])), rows(folded(*REPORT))
    listed = contents(parts, found)
    assert [(item.depth, item.text, item.fold) for item in listed] == [
        (1, "业务回顾", -1), (2, "线下门店", -1), (1, "企业管治报告", 0), (1, "财务回顾", -1),
        (3, "（a）准则，等 2 项", 1)]
    html = to_html(parts, folds=found)
    assert [item.anchor for item in listed if item.fold >= 0] == ["f0-s0", "f1-s0"]
    assert all(f'id="{item.anchor}"' in html for item in listed if item.fold < 0)


def test_an_opened_chapter_is_set_like_the_rest():
    parts, found = parse(article_md([block for block in REPORT if not block.left])), folded(*REPORT)
    inside = fold_html(parts, 0, parse(found[0].body_md))
    assert re.findall(r'<(h\d)[^>]* id="([^"]+)"', inside) == [("h2", "f0-s0"), ("h3", "f0-s3")]
    assert 'class="is-named" id="f0-s0"' in inside  # 和折着的那一行一样的标题，在原位打开时不重印
    assert "is-named" not in fold_html(parts, 1, parse(found[1].body_md))  # 那一行写的是「等 2 节」


def test_a_piece_without_a_title_goes_by_its_first_words():
    def name(*blocks):
        return fold_name(rows(folded(*blocks))[0])

    said = "董事会各董事已与本公司订立服务合同或委任书，为期三年，可以提前三个月书面通知终止，不需要付赔偿。"
    assert name(say(said, left=True)) == "董事会各董事已与本公司订立服务合同或委任书……"
    grid = Table([["", "2025年"], *([f"第{n}项", "1,200"] for n in range(9))], 0, 0, 2, 1)
    assert name(Block("t", 2, table=grid, left=True)) == "一张表"
    assert pages_of({"first_page": 5, "last_page": 5}) == "第 5 页"
