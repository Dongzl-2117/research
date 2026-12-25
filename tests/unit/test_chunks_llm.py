from pathlib import Path

import pytest

from researchlib.chunks import MAX_CHARS, make_chunks, make_chunks_from_html, ocr_chunks
from researchlib.digest import parse_digest
from researchlib.llm import LLMError
from researchlib.mentions import CompanyMatcher
from researchlib.retrieval import cited_numbers
from researchlib.snippets import answer_html, mention_sentence, mention_snippet, mention_spans

ROOT = Path(__file__).resolve().parents[2]


def test_chunks_follow_sections_and_stay_bounded():
    body = "# 标题\n\n开头一段。\n\n## 第一节\n\n" + "腾讯的游戏业务。" * 200 + "\n\n## 第二节\n\n短的一节。\n"
    chunks = make_chunks("标题", body)
    assert chunks[0] == ("", "开头一段。")
    assert {heading for heading, _ in chunks[1:-1]} == {"第一节"}
    assert chunks[-1] == ("第二节", "短的一节。")
    assert all(len(text) <= MAX_CHARS for _, text in chunks)


def test_a_long_table_from_an_image_keeps_one_row_per_line_across_chunks():
    """识图交回的一张表长过一块时，切开以后每块里仍是一行一条记录。

    以前长段按换行切开时把换行吃掉了，接回去几行粘成一行（「收入11 | 某公司」），数字挨着上一行的字，
    问库读到的像是上一行的数。
    """
    rows = [["排名", "公司", "收入"]] + [
        [str(index), f"某公司{index}", "约 310 亿：" + " ".join(["票房 -91.91 亿"] * 6)] for index in range(1, 16)
    ]
    units = {"v": 1, "kind": "table", "blocks": [{"type": "table", "rows": rows}]}
    chunks = ocr_chunks([("a" * 64, "", units)])
    assert len(chunks) > 1
    assert all(len(text) <= MAX_CHARS for _anchor, text in chunks)
    assert [line for _anchor, text in chunks for line in text.split("\n")] == [" | ".join(row) for row in rows]


def test_long_translated_lines_split_at_line_breaks_stay_separate_words():
    """译文里用 <br> 隔开的长段切块时，行和行之间留着换行，英文的两行不会粘成一个词。"""
    lines = [f"Line {index} ends here" + " word" * 30 for index in range(12)]
    chunks = make_chunks_from_html("<p>" + "<br>".join(lines) + "</p>")
    assert len(chunks) > 1
    assert [line for _heading, text, _anchor in chunks for line in text.split("\n")] == lines


def test_a_link_or_a_bold_word_leaves_no_spaces_behind():
    """夹在一句话里的链接、加粗，去掉标签以后两边不多出空格。格子、脚注号照旧隔开，引用里的两段各占一行。"""
    chunks = make_chunks_from_html(
        '<h3>软件<em>免费</em>的道理</h3><p>软件是<a href="https://example.com">免费</a>的，来自<strong>某报</strong>：</p>'
        "<blockquote><p>一台卖<b>1500</b>美元。</p><p>毛利率高了10%<sup>2</sup>。</p></blockquote>"
        "<table><tr><td>收入</td><td>12</td></tr><tr><td>利润</td><td>3</td></tr></table>")
    assert [(heading, text.split("\n")) for heading, text, _anchor in chunks] == [("软件免费的道理", [
        "软件是免费的，来自某报：", "一台卖1500美元。", "毛利率高了10% 2 。", "收入 12", "利润 3"])]


def test_long_english_is_cut_after_a_sentence_and_never_inside_a_word():
    """英文没有「。」。以前过了一块就在第 800 个字上切，「launch at scale in t」「he second quarter」分在两段。"""
    said = ("We opened 120 stores in the U.S. Midwest this quarter. Dr. Doe asked why margins fell 2.5% in the "
            "quarter; the answer is freight. “We will not raise prices.” That is still the plan. ")
    whole = (said * 12).strip()
    texts = [text for _, text in make_chunks("Example call", whole)]
    assert len(texts) > 1 and all(len(text) <= MAX_CHARS for text in texts)
    assert " ".join(text.strip() for text in texts) == whole
    # 停在句号、分号后面；「U.S.」「Dr.」后面不算一句完了。
    assert all(text.rstrip().endswith((".", ".”", ";")) for text in texts)
    assert not any(text.rstrip().endswith(("U.S.", "Dr.")) for text in texts)
    # 一句就比一块长的，退到前面的空格。
    endless = " ".join(["and the capacity that customers have already committed to"] * 40) + "."
    texts = [text for _, text in make_chunks("Example call", endless)]
    assert len(texts) > 1 and " ".join(text.strip() for text in texts) == endless
    # 中文照旧在句号后面切，网址这种没有空格的照切。
    link = "https://example.org/" + "a" * 1200
    assert "".join(text for _, text in make_chunks("标题", link)) == link


def test_chunks_strip_frontmatter_and_empty_body():
    assert make_chunks("t", "---\ndate: 2024-01-01\n---\n") == []
    assert make_chunks("t", "---\ndate: 2024-01-01\n---\n正文") == [("", "正文")]


def test_qa_headings_drop_the_asker_name():
    """星球问答的「提问（网友 → 方伟Rey）」「回答（方伟Rey）」当章节名时不带网友的昵称。没有这对标题的不动。"""
    body = "# 问：怎么看茅台\n\n## 提问（王小明 → 方伟Rey）\n\n怎么看茅台？\n\n## 回答（方伟Rey）\n\n先看批价。\n"
    assert make_chunks("问：怎么看茅台", body) == [("提问", "怎么看茅台？"), ("回答", "先看批价。")]
    notes = "## 回答（续）\n\n上回没说完的。\n"
    assert make_chunks("笔记", notes) == [("回答（续）", "上回没说完的。")]


def test_digest_prompt_is_a_guide_not_advice():
    from researchlib.digest import PROMPT

    assert "不要给出投资建议" in PROMPT
    assert "该不该买" in PROMPT
    assert "目标价" in PROMPT
    assert "AI 整合" not in PROMPT


def test_parse_digest_takes_json_inside_prose():
    data = parse_digest('好的：\n{"summary": "看好", "points": ["一", ""], "tags": ["白酒"]}')
    assert data == {"summary": "看好", "points": ["一"], "tags": ["白酒"]}
    with pytest.raises(LLMError):
        parse_digest("没有 JSON")


def test_parse_digest_ignores_text_after_the_object():
    """对象后面又写了一段带花括号的话：取第一个完整的对象（以前整段解析，报 Extra data）。"""
    reply = '{"summary": "看好", "points": [], "tags": []}\n{"note": "补充"}'
    assert parse_digest(reply)["summary"] == "看好"


def test_parse_digest_drops_tags_that_spilled_into_the_points():
    """模型交回的 JSON 串了行，标签那一项写进了要点（12-25 抽 811 篇有 3 篇）：从那里切断。"""
    spilled = r'{"summary": "看好", "points": ["一", "加息。\".], \"tags\": [\"白酒", "消费"], "tags": []}'
    assert parse_digest(spilled)["points"] == ["一", "加息。"]
    whole = r'{"summary": "看好", "points": ["一", "tags\":[\"白酒", "消费"], "tags": []}'
    assert parse_digest(whole)["points"] == ["一"]
    closing = r'''{"summary": "看好", "points": ["他说“加息”", "加息。\"]'"], "tags": []}'''
    assert parse_digest(closing)["points"] == ["他说“加息”", "加息。"]
    assert parse_digest('{"summary": "看好", "points": ["给 tags 起名", "二"]}')["points"] == ["给 tags 起名", "二"]


def test_parse_digest_repairs_unescaped_quotes():
    """字符串里的英文双引号没转义（12-09 夜间 10 篇都是这样）：补上转义再读，引号照原样留在字里。"""
    reply = '{"summary": "他说"护城河"很深，"Mellanox"那笔收购最关键", "points": ["看"规模"效应"], "tags": []}'
    data = parse_digest(reply)
    assert data["summary"] == '他说"护城河"很深，"Mellanox"那笔收购最关键'
    assert data["points"] == ['看"规模"效应']
    # 真坏了的（括号没配上）照常报解析失败，不硬凑。
    with pytest.raises(LLMError, match="JSON 解析失败"):
        parse_digest('{"summary": "看好", "points": [1, 2}')


def test_cited_numbers_ignore_out_of_range():
    assert cited_numbers("结论 [2][1]，另见 [2] 和 [9]", 3) == [2, 1]


def test_answer_html_escapes_and_links_citations():
    html = str(answer_html("看好 <script>x</script> [1]"))
    assert "<script>" not in html
    assert '<a class="cite" href="#c-1"><span class="cite-mark">[</span>1<span class="cite-mark">]</span></a>' in html


def test_mention_snippet_takes_the_sentence():
    # 提及原句：从命中所在那句的句首取到句末，不从半句、半个词开始。
    text = "前面很多字。" * 30 + "宁德时代的毛利率还在往上走，储能占比也在提高。" + "后面。" * 30
    start = text.index("宁德时代")
    snippet = str(mention_snippet(text, [(start, start + 4, 1)], radius=40))
    assert snippet == "<mark>宁德时代</mark>的毛利率还在往上走，储能占比也在提高。"
    # 句子比 radius 长：在 radius 处截，带省略号。
    text = "前面很多字" * 30 + "宁德时代的毛利率" + "后面" * 30
    start = text.index("宁德时代")
    snippet = str(mention_snippet(text, [(start, start + 4, 1)], radius=10))
    assert "<mark>宁德时代</mark>" in snippet
    assert snippet.startswith("…") and snippet.endswith("…")


def test_mention_sentence_for_the_api():
    english = "Apple grew services. Tencent keeps compounding in games while ads recover. Next one here."
    start = english.index("Tencent")
    assert mention_sentence(english, [(start, start + 7, 1)]) == (
        "Tencent keeps compounding in games while ads recover."
    )
    # 没有句末可停：前后在 radius 处截，英文不截在半个词上。
    words = "word " * 40 + "Tencent" + " more" * 40
    start = words.index("Tencent")
    sentence = mention_sentence(words, [(start, start + 7, 1)], radius=32)
    assert sentence.startswith("…word ") and sentence.endswith(" more…")
    # 提及在一行很短的话题行上（「-拼多多」）：接着取到下一句，不只给这一行。
    topic = "-拼多多\n提问了一个很糟糕的问题，对于渠道而言，拼单不是关键。后面还有很多话。"
    assert mention_sentence(topic, [(1, 4, 1)]) == "-拼多多 提问了一个很糟糕的问题，对于渠道而言，拼单不是关键。"
    assert mention_sentence("", [(0, 1, 1)]) == "" and mention_sentence("拼多多", []) == ""


def test_mention_spans_fall_back_to_image_text():
    matcher = CompanyMatcher([{"id": 7, "name_zh": "拼多多", "name_en": "PDD", "aliases": []}])
    text, spans = mention_spans(matcher, "美团", "「图片」", "")
    assert spans == []
    text, spans = mention_spans(matcher, "美团", "「图片」", "拼多多的百亿补贴还在，美团的外卖守住了")
    assert spans and text[spans[0][0] : spans[0][1]] == "拼多多"
    # 正文里有提及时只看正文。
    text, spans = mention_spans(matcher, "", "拼多多三季度的广告收入", "图里也写着拼多多")
    assert text == "拼多多三季度的广告收入" and spans[0][:2] == (0, 3)


def test_startup_does_not_run_digest():
    app = (ROOT / "src/researchlib/web/app.py").read_text(encoding="utf-8")
    db = (ROOT / "src/researchlib/db.py").read_text(encoding="utf-8")
    assert "researchlib.digest" not in app
    assert "digest_article" not in app
    assert "digest_article" not in db
    assert "backfill_missing_chunks" in db
    assert "research-digest" not in (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "research-digest" not in (ROOT / "docker-compose.yml").read_text(encoding="utf-8")


def test_answer_html_starts_a_list_right_after_a_paragraph():
    # 模型常在小标题下一行直接写列表、不隔空行；以前整节排成一段，中间夹着「 - 」。
    answer = "**一、利润来源**\n- 会员费是主利润 [1]\n- 商品端接近成本价\n\n**二、低价**\n1. 低毛利\n2. 低费用"
    html = str(answer_html(answer))
    assert html.count("<ul>") == 1 and html.count("<ol>") == 1 and html.count("<li>") == 4
    assert "<p><strong>一、利润来源</strong></p>" in html and " - " not in html
    # 紧凑的列表不因此变成一项一段；有续行的列表、代码块、不从 1 数起的行照旧。
    assert "<li><p>" not in html
    assert str(answer_html("- 甲\n  续行\n- 乙")).count("<li>") == 2
    assert "<li>" not in str(answer_html("```\n标题\n- 代码里的\n```"))
    assert "<li>" not in str(answer_html("2015 年的事\n2015. 那年开了第一家店"))
