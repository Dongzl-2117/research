"""方伟星球：空标题和被省略号截断的标题收成一句完整的话。"""

from pathlib import Path

from markupsafe import Markup

from researchlib.ingest.parse import header_topic_id, parse_archive
from researchlib.textutil import argumentative_excerpt, drop_export_stub
from researchlib.web.routes import _repair_zsxq_titles
from researchlib.zsxq_title import (
    shorten_long_title,
    stored_zsxq_title,
    strip_narrator,
    title_needs_ai,
    title_needs_repair,
    zsxq_display_title,
)

FULL = "大模型生意的护城河在哪里，明确还不是一个能够回答的话题"
BODY = FULL + "。\n\n作者没有写出为什么现在答不了。\n"
TRUNCATED = "大模型生意的护城河在哪里，明确…"
DIGEST = (
    "方伟认为，大模型生意的护城河在哪里，明确还不是一个能够回答的话题。"
    "正文只给出这一判断，没有说明依据。"
)


def test_complete_sentence_replaces_trailing_ellipsis():
    title = zsxq_display_title(TRUNCATED, body=BODY, when="2024-10-19")
    assert title == FULL
    assert not title.endswith(("…", "..."))
    assert len(title) <= 40
    assert "无标题" not in title


def test_ascii_ellipsis_and_blank_title_use_the_first_sentence():
    assert zsxq_display_title("护城河暂时说不清...", body=BODY) == FULL
    assert zsxq_display_title("   ", body=BODY) == FULL
    assert zsxq_display_title("无标题", body=BODY) == FULL
    assert zsxq_display_title("未命名", body=BODY) == FULL


def test_fragmented_body_keeps_the_title_stem_over_a_digest():
    """去掉省略号后还是一句可用的原标题，不用摘要把后半句补回来。"""
    title = zsxq_display_title(TRUNCATED, body=TRUNCATED, summary=DIGEST, when="2024-10-19")
    assert title == "大模型生意的护城河在哪里"
    assert not title.startswith("方伟")
    assert not title.endswith(("…", "...", "。"))
    # 原标题本身没有可用句时，摘要的判断句仍然可以当标题。
    assert zsxq_display_title("…", body="…", summary=DIGEST) == FULL


def test_image_post_uses_ocr_before_a_date_fallback():
    ocr = "茅台批价这一周没动，渠道仍在观望，短期不宜提价。"
    title = zsxq_display_title("（见图）", body="（见图）\n", ocr=ocr, when="2024-10-19")
    assert title == "茅台批价这一周没动，渠道仍在观望，短期不宜提价"
    assert "读者帖" not in title


def test_image_post_title_stops_at_the_end_of_a_message():
    """图片里的字一条消息一段（段间空一行）。段尾没有句号也不把下一个人说的话接进标题。"""
    ocr = "王小明：茅台批价这一周没动，渠道仍在观望\n\n方伟：短期不宜提价，先看中秋备货"
    title = zsxq_display_title("（见图）", body="（见图）\n", ocr=ocr, when="2024-10-19")
    assert "方伟" not in title and "短期不宜提价" not in title
    # 说话人是群友的昵称，不进标题。
    assert title == "茅台批价这一周没动，渠道仍在观望"
    # 句号在引号里面的算收了句，不再补一个。
    quoted = "王小明：他说「批价这一周没动，渠道仍在观望。」\n\n方伟：短期不宜提价"
    title = zsxq_display_title("（见图）", body="（见图）\n", ocr=quoted, when="2024-10-19")
    assert "。」。" not in title and "短期不宜提价" not in title


def test_thin_post_falls_back_to_date_and_snippet():
    title = zsxq_display_title("", body="正文。\n", when="2024-11-28")
    assert title == "2024-11-28 正文"
    assert not title.endswith(("…", "..."))
    assert zsxq_display_title("", body="", when="2024-11-28") == "2024-11-28 短帖"
    assert zsxq_display_title("", body="", when="") == "短帖"


def test_long_sentence_stops_on_a_clause_without_ellipsis():
    sentence = FULL + "，因为账上还没有拆开的利润表可以拿来核对收入质量"
    title = zsxq_display_title("…", body=sentence + "。\n")
    assert len(title) <= 40
    assert not title.endswith(("…", "...", "，"))
    assert title.startswith("大模型生意的护城河在哪里")


def test_usable_title_is_left_alone():
    assert title_needs_repair("茅台短帖") is False
    assert zsxq_display_title("茅台短帖", body=BODY) == "茅台短帖"
    assert stored_zsxq_title("茅台短帖", BODY) is None
    assert stored_zsxq_title(TRUNCATED, BODY) == FULL
    assert stored_zsxq_title("（见图）", "（见图）\n") is None
    # 正文也是半截时，入库写成去掉省略号的主干，不再把「…」写进库。
    assert stored_zsxq_title(TRUNCATED, TRUNCATED) == "大模型生意的护城河在哪里"


class _Conn:
    def __init__(self, rows):
        self.rows = rows

    def execute(self, _sql, _params):
        return self

    def fetchall(self):
        return self.rows


def test_cards_repair_fangwei_titles_and_leave_other_sources():
    fangwei = {
        "id": 7,
        "source_id": "fangwei-zsxq",
        "plain_title": TRUNCATED,
        "title": Markup(TRUNCATED),
        "summary": "",
        "date": "2024-10-19",
    }
    other = {
        "id": 8,
        "source_id": "fangwei-mp",
        "plain_title": TRUNCATED,
        "title": TRUNCATED,
        "summary": "",
        "body_text": BODY,
        "date": "2024-10-19",
    }
    _repair_zsxq_titles(_Conn([{"id": 7, "body_text": BODY, "ocr_text": ""}]), [fangwei, other])
    assert fangwei["title"] == FULL
    assert fangwei["plain_title"] == FULL
    assert not isinstance(fangwei["title"], Markup)
    assert other["title"] == TRUNCATED


def test_card_without_body_uses_digest_sentence():
    card = {
        "id": 9,
        "source_id": "fangwei-zsxq",
        "plain_title": "",
        "title": "",
        "summary": DIGEST,
        "date": "2024-10-19",
    }
    _repair_zsxq_titles(_Conn([{"id": 9, "body_text": TRUNCATED, "ocr_text": ""}]), [card])
    assert card["plain_title"] == FULL
    assert not card["title"].endswith("…")


# 14885：库内标题是带中文引号的「图片」，正文空，摘要只说明没正文，料在 OCR。
PICTURE = "「图片」"
PICTURE_NOTE = "正文为空，标题仅为「图片」。"
PICTURE_OCR = "烟蒂股这轮又被翻出来了，中概互联网的现金流比故事好看。\n后面接着聊自由现金流。\n"
PICTURE_TITLE = "烟蒂股这轮又被翻出来了，中概互联网的现金流比故事好看"

# 14865：标题以省略号结尾；正文是归档头加半截标题；摘要是完整句；OCR 是另一则配售新闻。
XIAOMI = "跟去年小米的剧本总是似曾相识+\n..."
XIAOMI_BODY = """# 帖子

- 作者：方伟
- 时间：2025-11-13 23:07 (UTC+8)
- 类型：talk
- 点赞 2 · 评论 1 · 阅读人数 608

跟去年小米的剧本总是似曾相识+
...
似曾相识 巴菲特
"""
XIAOMI_DIGEST = "方伟认为，今年小米的走势和去年的剧本很像。"


def _no_ellipsis(title: str) -> None:
    assert title
    assert not title.startswith(("…", "...", "⋯", "．．．"))
    assert not title.endswith(("…", "...", "⋯", "．．．"))
    assert "…" not in title and "..." not in title


def test_quoted_placeholders_need_repair_and_use_ocr():
    assert title_needs_repair("「图片」")
    assert title_needs_repair("「见图」")
    assert title_needs_repair("「 图片 」")
    assert title_needs_repair("“无标题”")
    assert title_needs_repair("『未命名』")
    assert title_needs_repair("《图片》")
    assert title_needs_repair("「茅台批价」") is False
    # 原标题中间的停顿不是截断，不用改写。
    assert title_needs_repair("他说……然后停了") is False
    assert zsxq_display_title("他说……然后停了", body="另一句完整的话在正文里。") == "他说……然后停了"
    title = zsxq_display_title(PICTURE, body="", summary=PICTURE_NOTE, ocr=PICTURE_OCR, when="2024-10-19")
    assert title == PICTURE_TITLE
    _no_ellipsis(title)
    assert "正文为空" not in title
    assert zsxq_display_title("「见图」", body="（见图）\n", ocr=PICTURE_OCR) == PICTURE_TITLE
    card = {
        "id": 14885,
        "source_id": "fangwei-zsxq",
        "plain_title": PICTURE,
        "title": PICTURE,
        "summary": PICTURE_NOTE,
        "body_text": "",
        "date": "2024-10-19",
    }
    _repair_zsxq_titles(_Conn([{"id": 14885, "body_text": "", "ocr_text": PICTURE_OCR}]), [card])
    assert card["title"] == PICTURE_TITLE
    assert card["plain_title"] == PICTURE_TITLE


# 线上脏摘要：空语音套话，或在复述「这篇没写什么」。不能压过图片里的判断，也不能压过原标题主干。
DIRTY_DUAN = "（没有段永平本人的话）"
DIRTY_XIAOMI = "作者开篇判断与去年小米剧本似曾相识，文中未给对照机制。"
XIAOMI_STEM = "跟去年小米的剧本总是似曾相识"


def test_narration_summary_is_not_a_title():
    assert title_needs_repair(DIRTY_DUAN)
    assert title_needs_repair("没有段永平本人的话")
    assert title_needs_repair("没有他本人的话。")
    picture = zsxq_display_title(PICTURE, body="", summary=DIRTY_DUAN, ocr=PICTURE_OCR, when="2024-10-19")
    assert picture == PICTURE_TITLE
    assert "段永平" not in picture
    assert picture != "图片"
    # 套话写进标题栏时也要让开，用图片里的第一句。
    assert zsxq_display_title(DIRTY_DUAN, body="", summary=DIRTY_DUAN, ocr=PICTURE_OCR) == PICTURE_TITLE
    for summary in (
        "正文几乎只有半截标题，看不出判断。",
        "文中未给对照机制。",
        "作者开篇判断与去年的剧本相似。",
        "没有作者本人的话",
        "（没有他本人的话）",
    ):
        got = zsxq_display_title("「图片」", body="（见图）\n", summary=summary, ocr=PICTURE_OCR)
        assert got == PICTURE_TITLE, summary
    card = {
        "id": 14885,
        "source_id": "fangwei-zsxq",
        "plain_title": PICTURE,
        "title": PICTURE,
        "summary": DIRTY_DUAN,
        "date": "2024-10-19",
    }
    _repair_zsxq_titles(_Conn([{"id": 14885, "body_text": "", "ocr_text": PICTURE_OCR}]), [card])
    assert card["title"] == PICTURE_TITLE
    assert "段永平" not in card["plain_title"]


# 14865 线上 h1 曾被这句无关配售截图盖住。
LIVE_OCR = "智谱完成约314.1亿港元配售，资金主要用于基座模型研发、算力基建"


def test_14865_stem_beats_dirty_summary_and_unrelated_ocr():
    """原标题有省略号，摘要是复述或配售截图那句，OCR 也是配售：仍用原标题主干。"""
    assert title_needs_repair(XIAOMI)
    title = zsxq_display_title(
        XIAOMI,
        body=XIAOMI_BODY,
        summary=DIRTY_XIAOMI,
        ocr=LIVE_OCR,
        when="2025-11-13",
    )
    assert title == XIAOMI_STEM
    _no_ellipsis(title)
    assert "智谱" not in title
    assert "配售" not in title
    assert "作者开篇" not in title
    assert "巴菲特" not in title
    # 摘要被重写成截图那句时，也不能盖过原标题。
    assert zsxq_display_title(XIAOMI, body=XIAOMI_BODY, summary=LIVE_OCR, ocr=LIVE_OCR) == XIAOMI_STEM
    assert zsxq_display_title(XIAOMI, body=XIAOMI_BODY, summary=XIAOMI_DIGEST, ocr=LIVE_OCR) == XIAOMI_STEM
    glued = zsxq_display_title(XIAOMI, body="...\n似曾相识 巴菲特\n", summary=LIVE_OCR, ocr=LIVE_OCR)
    assert glued == XIAOMI_STEM
    card = {
        "id": 14865,
        "source_id": "fangwei-zsxq",
        "plain_title": XIAOMI,
        "title": XIAOMI,
        "summary": DIRTY_XIAOMI,
        "date": "2025-11-13",
    }
    _repair_zsxq_titles(
        _Conn([{"id": 14865, "body_text": XIAOMI_BODY, "ocr_text": LIVE_OCR}]),
        [card],
    )
    assert card["title"] == XIAOMI_STEM
    assert card["plain_title"] == XIAOMI_STEM
    # 「图片」这种占位仍然读图片里的字，不退回配售以外的空标题。
    picture = zsxq_display_title("「图片」", body="", summary=DIRTY_XIAOMI, ocr=LIVE_OCR)
    assert picture == LIVE_OCR
    assert picture != XIAOMI_STEM


def test_ellipsis_tucked_before_a_closing_quote_still_needs_repair():
    assert title_needs_repair("护城河在哪里…」")
    assert title_needs_repair("护城河在哪里...")
    title = zsxq_display_title("护城河在哪里…」", body="护城河在哪里…」")
    assert title == "护城河在哪里"
    assert not title.endswith(("…", "」", "..."))
    assert stored_zsxq_title("茅…", "茅…", summary="正文几乎只有半截。", ocr="茅台批价这一周没动，渠道仍在观望。") == (
        "茅台批价这一周没动，渠道仍在观望"
    )


def test_zsxq_import_stores_a_complete_sentence(tmp_path: Path):
    (tmp_path / "md").mkdir()
    (tmp_path / "raw").mkdir()
    (tmp_path / "md" / "888888.md").write_text(BODY, encoding="utf-8")
    (tmp_path / "raw" / "888888.json").write_text(
        '{"topic_id": 888888, "create_time": "2024-10-19T05:29:00+00:00", "title": "大模型生意的护城河在哪里，明确…"}',
        encoding="utf-8",
    )
    docs, errors, _files, _images = parse_archive(tmp_path, tmp_path / "work", id_mode="zsxq")
    assert errors == []
    assert docs[0].title == FULL
    assert not docs[0].title.endswith("…")


def test_zsxq_import_stores_a_stem_when_the_body_is_also_cut(tmp_path: Path):
    """新抓的帖若正文也是半截，标题不再以省略号入库。"""
    (tmp_path / "md").mkdir()
    (tmp_path / "raw").mkdir()
    (tmp_path / "md" / "888889.md").write_text(TRUNCATED + "\n", encoding="utf-8")
    (tmp_path / "raw" / "888889.json").write_text(
        '{"topic_id": 888889, "create_time": "2024-10-19T05:29:00+00:00", "title": "大模型生意的护城河在哪里，明确…"}',
        encoding="utf-8",
    )
    docs, errors, _files, _images = parse_archive(tmp_path, tmp_path / "work", id_mode="zsxq")
    assert errors == []
    assert docs[0].title == "大模型生意的护城河在哪里"
    assert not docs[0].title.endswith("…")
    assert not title_needs_repair(docs[0].title)


# 星球接口给的标题只截正文开头十几个字，不带省略号（线上「……持有60.6」「……把钱交给」这类）。
CUT_TITLE = "公司通过 B 类股持有60.6"
CUT_SENTENCE = "公司通过 B 类股持有60.6% 投票权，还要再发一类没有投票权的股票"
CUT_BODY = CUT_SENTENCE + "。\n\n后面一段讲资本开支。\n"
ARCHIVE_HEADER = """- 作者：方伟Rey
- 时间：2026-10-19 18:28 (UTC+8)
- 类型：talk
- 点赞 5 · 评论 0 · 阅读人数 616
- topic_id：`12345678901234567` · 原链接：https://wx.zsxq.com/topic/12345678901234567
"""


def test_api_title_cut_mid_sentence_is_completed_from_the_body():
    # 只看标题看不出截断，要对着正文。
    assert title_needs_repair(CUT_TITLE) is False
    assert title_needs_repair(CUT_TITLE, CUT_BODY)
    assert zsxq_display_title(CUT_TITLE, body=CUT_BODY) == CUT_SENTENCE
    assert stored_zsxq_title(CUT_TITLE, CUT_BODY) == CUT_SENTENCE
    # 正文开头先重复一遍标题（导出的标题行），或者标题行带着「...」，都看下一行。
    assert zsxq_display_title(CUT_TITLE, body=f"# {CUT_TITLE}\n\n{CUT_BODY}") == CUT_SENTENCE
    assert zsxq_display_title(CUT_TITLE, body=f"{CUT_TITLE}...\n\n{CUT_BODY}") == CUT_SENTENCE
    # 中间隔着归档头也认得出。
    assert stored_zsxq_title(CUT_TITLE, f"# {CUT_TITLE}\n\n{ARCHIVE_HEADER}\n{CUT_BODY}") == CUT_SENTENCE
    # 问句补全后留着问号；太长的句子和别处一样收在逗号处。
    question = "请教一下，跳出行业来看，什么是好的商业模式？\n"
    assert zsxq_display_title("请教一下，跳出行业来看", body=question) == "请教一下，跳出行业来看，什么是好的商业模式？"
    long = "看估值时一定要把回购算进去，" + "因为同样的钱在低估值时能买回更多股份，留下来的股东更受益。"
    title = zsxq_display_title("看估值时一定要把回购算", body=long)
    assert title == "看估值时一定要把回购算进去，因为同样的钱在低估值时能买回更多股份"
    assert len(title) <= 40


def test_title_that_ends_where_the_body_breaks_is_left_alone():
    # 正文在标题这里就断句了，或者标题自己占一行：标题是完整的。
    assert title_needs_repair("瑞幸的门店是比较多的", "瑞幸的门店是比较多的。\n\n![](chat.png)\n") is False
    assert title_needs_repair("企业文化", "# 企业文化\n\n很多人问企业文化怎么看。\n") is False
    assert title_needs_repair("问：怎么看短剧侵占游戏时长？", "问：怎么看短剧侵占游戏时长？\n分享个数据\n") is False
    # 正文不从标题开始，或者标题太短，都不当截断。
    assert title_needs_repair("门店扩张", "今天说说门店扩张，还在继续。\n") is False
    assert title_needs_repair("茅台", "茅台批价这一周没动。\n") is False
    assert zsxq_display_title("瑞幸的门店是比较多的", body="瑞幸的门店是比较多的。\n") == "瑞幸的门店是比较多的"
    assert stored_zsxq_title("企业文化", "# 企业文化\n\n很多人问企业文化怎么看。\n") is None


SPOKEN = "王小明：\n\n大模型训练经历了不同阶段，多次重构，架构化繁为简，更注重训练数据的质量。\n\n后面一段讲算力。\n"
SPOKEN_CUT = "王小明： 大模型训练经历了不"
SPOKEN_TITLE = "王小明：大模型训练经历了不同阶段，多次重构，架构化繁为简，更注重训练数据的质量"


def test_api_title_cut_across_a_line_break_is_completed():
    """星球接口先把开头几行用空格接起来再截，标题跨行（线上 23954「……经历了不」、13778「……目前全网最」）。"""
    assert title_needs_repair(SPOKEN_CUT) is False
    assert title_needs_repair(SPOKEN_CUT, SPOKEN)
    # 和同一行里的半句一样对着正文补，不打 flash。
    assert title_needs_ai(SPOKEN_CUT) is False
    # 全角冒号后面不像接口那样多一个空格（线上 23954「……： 混元……」）；没有标点的两行照旧隔一个空格。
    assert zsxq_display_title(SPOKEN_CUT, body=SPOKEN) == SPOKEN_TITLE
    # 导出的标题行带着「...」、中间隔着归档头，照样接得上。
    exported = f"# 王小明：  大模型训练经历了不...\n\n{ARCHIVE_HEADER}\n{SPOKEN}"
    assert stored_zsxq_title(SPOKEN_CUT, exported) == SPOKEN_TITLE
    lines = "拼多多这个广告创意\n目前全网最佳\n\n![](a.jpg)\n"
    assert zsxq_display_title("拼多多这个广告创意 目前全网最", body=lines) == "拼多多这个广告创意 目前全网最佳"
    stop = "瑞幸的门店是比较多的。\n我们看看下一步怎么走\n"
    assert zsxq_display_title("瑞幸的门店是比较多的。 我们看", body=stop) == "瑞幸的门店是比较多的"
    # 标题正好收在行尾，或者下一行接不上，都不是截断。
    whole = "构建系统，而非目标\n这个观点有意思\n下一段\n"
    assert title_needs_repair("构建系统，而非目标 这个观点有意思", whole) is False
    assert title_needs_repair("拼多多的护城河 在哪里", "拼多多的护城河\n规模效应是第一位的。\n") is False


QA_FILLER = (
    "# 问：Rey，为什么说餐饮的供应链很难做出差异化\n\n"
    "## 提问（王小明 → 方伟Rey）\n\nRey，为什么说餐饮的供应链很难做出差异化\n\n"
    "## 回答（方伟Rey）\n\n下图\n\n![](../../images/a.jpg)\n"
)
QA_ASKED = "问：Rey，为什么说餐饮的供应链很难做出差异化"


def test_filler_titles_are_placeholders():
    """「下图」「如下：」这种垫话和「见图」一样是占位：线上 23982 问答帖的标题是回答开头的「下图」。"""
    for filler in ("下图", "如下：", "看图。", "「上图」"):
        assert title_needs_repair(filler), filler
        assert title_needs_ai(filler), filler
        assert zsxq_display_title(filler, body=QA_FILLER) == QA_ASKED
    assert stored_zsxq_title("下图", QA_FILLER) == QA_ASKED
    # 只是以这几个字开头的真标题不动。
    assert title_needs_repair("下图是关键") is False


def test_placeholder_heading_is_not_glued_onto_the_next_sentence():
    """导出的标题行「「图片」」和下一句粘成「「图片」 虽然……」（线上 23834）：抽句子时跳过占位行，已经粘上的要重取。"""
    body = "# 「图片」\n\n虽然不进资产负债表，但会不会体现在利润表里？\n\n![](../../images/a.jpg)\n"
    asked = "虽然不进资产负债表，但会不会体现在利润表里？"
    assert stored_zsxq_title("「图片」", body) == asked
    glued = "「图片」 虽然不进资产负债表，但会不会体现在利润表里"
    assert title_needs_repair(glued)
    assert title_needs_ai(glued) is False
    assert zsxq_display_title(glued, body=body) == asked
    assert stored_zsxq_title(glued, body) == asked
    # 只是说到图片的真标题不动。
    assert title_needs_repair("“图片”里的世界") is False


def test_archive_header_never_becomes_a_title():
    """线上 14885：图片帖入库时把归档头读成了标题「「图片」 - 作者：方伟Rey - 时间：2026-10-19 18」。"""
    body = f"# 「图片」\n\n{ARCHIVE_HEADER}\n![](../../images/a.jpg)\n"
    assert stored_zsxq_title("「图片」", body) is None
    assert zsxq_display_title("「图片」", body=body, ocr=PICTURE_OCR) == PICTURE_TITLE
    # 库里已经是这种标题的：切掉混进来的归档头，按前面的原标题重新取。
    junk = "「图片」 - 作者：方伟Rey - 时间：2026-10-19 18"
    assert title_needs_repair(junk)
    assert zsxq_display_title(junk, body=body, ocr=PICTURE_OCR) == PICTURE_TITLE
    asked = "问：10PE的蜜雪，是否足够有吸引力了 - 作者：王小明 - 时间"
    assert title_needs_repair(asked)
    assert stored_zsxq_title(asked, "问：10PE的蜜雪，是否足够有吸引力了？\n") == "问：10PE的蜜雪，是否足够有吸引力了"
    # 标题里正常的「 - 」不算。
    assert title_needs_repair("估值 - 时间是朋友") is False


def test_zsxq_import_completes_a_cut_api_title(tmp_path: Path):
    (tmp_path / "md").mkdir()
    (tmp_path / "raw").mkdir()
    (tmp_path / "md" / "12345678901234567.md").write_text(
        f"# {CUT_TITLE}\n\n{ARCHIVE_HEADER}\n{CUT_BODY}", encoding="utf-8"
    )
    (tmp_path / "raw" / "12345678901234567.json").write_text(
        '{"topic_id": 12345678901234567, "create_time": "2026-10-19T10:28:00+00:00", "title": "' + CUT_TITLE + '"}',
        encoding="utf-8",
    )
    docs, errors, _files, _images = parse_archive(tmp_path, tmp_path / "work", id_mode="zsxq")
    assert errors == []
    assert docs[0].title == CUT_SENTENCE


def test_zsxq_import_completes_line_spanning_and_filler_api_titles(tmp_path: Path):
    """按话题号重导时用的是接口标题：跨行截断的补成整句，问答帖的「下图」换成提问。"""
    (tmp_path / "md").mkdir()
    (tmp_path / "raw").mkdir()
    for topic_id, title, body in (
        ("12345678901234561", SPOKEN_CUT, f"# 王小明：  大模型训练经历了不...\n\n{SPOKEN}"),
        ("12345678901234562", "下图", QA_FILLER),
    ):
        (tmp_path / "md" / f"{topic_id}.md").write_text(body, encoding="utf-8")
        (tmp_path / "raw" / f"{topic_id}.json").write_text(
            '{"topic_id": ' + topic_id + ', "create_time": "2026-10-19T10:28:00+00:00", "title": "' + title + '"}',
            encoding="utf-8",
        )
    docs, errors, _files, _images = parse_archive(tmp_path, tmp_path / "work", id_mode="zsxq")
    assert errors == []
    assert {doc.external_id: doc.title for doc in docs} == {
        "12345678901234561": SPOKEN_TITLE,
        "12345678901234562": QA_ASKED,
    }


def test_zsxq_import_keeps_the_archive_header_out_of_the_title(tmp_path: Path):
    """10 月 20 日以前的导入没读到 raw/：标题只能从 md 取，话题号从归档头取。"""
    (tmp_path / "md").mkdir()
    (tmp_path / "md" / "2026-10-19_图片.md").write_text(
        f"# 「图片」\n\n{ARCHIVE_HEADER}\n![](../../images/a.jpg)\n", encoding="utf-8"
    )
    docs, errors, _files, _images = parse_archive(tmp_path, tmp_path / "work", id_mode="zsxq")
    assert errors == []
    assert docs[0].title == "「图片」"
    assert docs[0].external_id == "2026-10-19_图片"
    assert docs[0].raw_meta["topic_id"] == "12345678901234567"


def test_header_topic_id_reads_only_the_archive_header():
    assert header_topic_id(ARCHIVE_HEADER) == "12345678901234567"
    assert header_topic_id("topic_id: 765432198") == "765432198"
    assert header_topic_id("正文里没有话题号。") is None
    # 正文很靠后才提到的话题号不算。
    assert header_topic_id("正文。" * 1000 + "topic_id：`12345678901234567`") is None


def test_ai_only_for_shells_placeholders_not_mid_sentence_cuts():
    assert title_needs_ai("泡泡玛特：")
    assert title_needs_ai("无标题")
    assert title_needs_ai("护城河…")
    assert title_needs_ai("")
    # 识图前写成的空壳导读。旧正则对不上「没有可读文字」，回写会跳过。
    shell = "正文除标题「图片」外没有可读文字，无法提炼作者的核心判断及其依据"
    assert title_needs_ai(shell)
    assert title_needs_repair(shell)
    assert title_needs_ai("本文正文为空")
    assert title_needs_ai("本文正文为空，除标题《关于携程与Booking》外没有任何内容")
    assert title_needs_ai("关于携程与Booking") is False
    assert title_needs_repair("关于携程与Booking") is False
    assert title_needs_ai("正文为空洞的口号") is False
    # 错字只抛光，不起题。
    assert title_needs_ai("AI算力是一个很新都东西") is False
    # 半句截断对着正文补，不打 flash。
    assert title_needs_ai("YouTube的护城河类型是平") is False
    assert title_needs_repair(
        "YouTube的护城河类型是平",
        "YouTube的护城河类型是平台网络效应，Netflix只是规模效应。\n",
    )


def test_company_shell_colon_titles_need_repair():
    assert title_needs_repair("泡泡玛特：")
    assert title_needs_repair("西部矿业：")
    assert title_needs_repair("看数：")
    assert title_needs_repair("YouTube的护城河类型是平", "YouTube的护城河类型是平台网络效应，Netflix只是规模效应。\n")
    # 完整句不以冒号壳论。
    assert title_needs_repair("茅台短帖") is False
    # 有摘要时确定性规则也能收成一句（不靠 flash）。
    digest = "方伟认为泡泡玛特下跌是自身问题，不是名创或行业竞争抢份额。"
    title = zsxq_display_title("泡泡玛特：", body="泡泡玛特：", summary=digest)
    assert "泡泡玛特" in title
    assert not title.endswith(("：", ":"))
    assert not title_needs_repair(title)


def test_obvious_title_typos_are_polished():
    from researchlib.textutil import fix_obvious_typos
    from researchlib.zsxq_title import polish_title_typos

    raw = "AI算力是一个很新都东西"
    assert polish_title_typos(raw) == fix_obvious_typos(raw) == "AI算力是一个很新的东西"
    # 标题模块不另维护错字表，共享表里的另一条也要生效。
    assert polish_title_typos("存在运用杠杆的好处") == "存在运营杠杆的好处"
    assert title_needs_repair(raw)
    assert title_needs_ai(raw) is False
    assert zsxq_display_title(raw, body="问：星主好\n") == "AI算力是一个很新的东西"
    assert stored_zsxq_title(raw, "问：星主好\n") == "AI算力是一个很新的东西"
    # 错字若同时是正文半句，仍补全那一句，再走同一张表。
    cut = "存在运用杠杆的好"
    body = "存在运用杠杆的好处很多，毛利率会上去。\n"
    done = "存在运营杠杆的好处很多，毛利率会上去"
    assert zsxq_display_title(cut, body=body) == done
    assert stored_zsxq_title(cut, body) == done


# 23984：库内标题停在「有两...」，正文第一句已经写完，而且不到 40 字。
# 正文那句开头的前引号要到后面几段才收，标题里只剩前一半，去掉。
STORY_STORED = "“这个故事我琢磨了很多年，有两..."
STORY_SENTENCE = "这个故事我琢磨了很多年，有两点感触很深"
STORY_BODY = (
    "# “这个故事我琢磨了很多年，有两...\n\n"
    "“这个故事我琢磨了很多年，有两点感触很深：\n"
    "第一，巴菲特当时是认真思考过的，无疑在心里权衡赔率与得失。\n"
)


def test_ellipsis_mid_phrase_completes_from_the_body_sentence():
    """省略号停在「有两」时，用正文里那句完整的话，不收成「有两」或逗号前的半句。"""
    assert title_needs_repair(STORY_STORED)
    # 分句以冒号收尾不是「泡泡玛特：」那种壳。
    assert title_needs_repair(STORY_SENTENCE + "：") is False
    title = zsxq_display_title(STORY_STORED, body=STORY_BODY)
    assert title == STORY_SENTENCE
    assert len(title) <= 40
    assert not title.endswith(("…", "...", "有两", "："))
    assert "第一" not in title
    assert stored_zsxq_title(STORY_STORED, STORY_BODY) == STORY_SENTENCE
    # 正文也只有半截时，收到上一个逗号，不把没写完的「有两点感触很深但是…」留着。
    cut = "这个故事我琢磨了很多年，有两点感触很深但是后面还没写完..."
    assert zsxq_display_title(cut, body=cut) == "这个故事我琢磨了很多年"
    assert "有两点感" not in zsxq_display_title(cut, body=cut)


# 24002：库内标题被截断，话题壳重复，后面粘着评论列表的界面。
LIVE_24002 = "泡泡玛特： 泡泡玛特： 评论（1） - 王小明（2026-10-28 09"


def test_comment_list_ui_crumbs_need_repair_and_ai():
    """评论（N）、半角括号、名字加被截断的钟点，都要修。只剩话题壳时才打 flash。"""
    assert title_needs_repair(LIVE_24002)
    assert title_needs_ai(LIVE_24002)
    ascii_variant = "泡泡玛特： 泡泡玛特： 评论(1) - 王小明(2026-10-28 09:12)"
    assert title_needs_repair(ascii_variant)
    assert title_needs_ai(ascii_variant)
    glued = "西部矿业：西部矿业：评论（3）-李四（2026-10-27 19"
    assert title_needs_repair(glued)
    assert title_needs_ai(glued)
    # 评论条数被截掉了，重复的话题壳仍贴着评论者。
    author_only = "泡泡玛特： 泡泡玛特： - 王小明（2026-10-28 09"
    assert title_needs_repair(author_only)
    assert title_needs_ai(author_only)
    shown = zsxq_display_title(LIVE_24002, body="泡泡玛特：\n", when="2026-10-28")
    assert "王小明" not in shown
    assert "评论（" not in shown and "评论(" not in shown
    assert stored_zsxq_title(LIVE_24002, "泡泡玛特：\n") is None


def test_comment_ui_tail_strips_when_a_clean_stem_remains():
    """残屑前面还有一句，就切掉，不改用正文里的另一句，也不打 flash。"""
    raw = "茅台批价这一周没动 评论（2） - 王小明（2026-10-28 10:01）"
    body = "另一句完全不同的判断写在正文里，渠道仍在观望。\n"
    assert title_needs_repair(raw)
    assert title_needs_ai(raw) is False
    assert zsxq_display_title(raw, body=body) == "茅台批价这一周没动"
    assert stored_zsxq_title(raw, body) == "茅台批价这一周没动"
    ascii_stem = "渠道仍在观望 评论(1) - 李四(2026-10-28 10:01)"
    assert title_needs_repair(ascii_stem)
    assert title_needs_ai(ascii_stem) is False
    assert zsxq_display_title(ascii_stem, body=body) == "渠道仍在观望"


def test_comment_word_in_a_real_title_is_left_alone():
    """只是提到评论，或括号里不是评论列表的钟点，不动。"""
    kept = (
        "怎么看评论区里的分歧",
        "评论不等于观点",
        "他在评论里补充了茅台批价",
        "他在评论（1）里补充了看法",
        "点赞 2 · 评论 1 · 阅读人数 608",
        "复盘 - 王小明（2024年报要点）",
        "估值 - 时间是朋友",
        "估值 - 时间是朋友（2026-10-28）",
        "巴菲特致股东信（2026-10-28）",
        "这篇评论（精选）不算界面",
    )
    for title in kept:
        assert title_needs_repair(title) is False, title
        assert title_needs_ai(title) is False, title
        assert zsxq_display_title(title, body="另一句完全不同的正文在这里。") == title
    assert zsxq_display_title("", body="怎么看评论区里的分歧，渠道还在观望。\n") == "怎么看评论区里的分歧，渠道还在观望"


def test_comment_ui_title_can_still_use_a_real_sentence():
    """壳上粘着残屑时，摘要或图片里的完整句仍能当标题，残屑本身不能。"""
    digest = "方伟认为泡泡玛特下跌是自身问题，不是名创抢份额。"
    from_digest = zsxq_display_title(LIVE_24002, body="泡泡玛特：\n", summary=digest)
    assert from_digest == "泡泡玛特下跌是自身问题，不是名创抢份额"
    assert "王小明" not in from_digest
    ocr = (
        "泡泡玛特： 泡泡玛特： 评论（1） - 王小明（2026-10-28 09:00）\n"
        "泡泡玛特下跌是自身问题，不是名创抢份额。\n"
    )
    from_ocr = zsxq_display_title(LIVE_24002, body="泡泡玛特：\n", ocr=ocr)
    assert from_ocr == "泡泡玛特下跌是自身问题，不是名创抢份额"
    assert stored_zsxq_title(LIVE_24002, "泡泡玛特：\n", ocr=ocr) == from_ocr


def test_truncated_heading_is_not_repeated_under_the_repaired_title():
    from researchlib.textutil import strip_duplicate_title

    shown = strip_duplicate_title(STORY_BODY, STORY_SENTENCE)
    assert "有两..." not in shown
    assert shown.lstrip().startswith("“" + STORY_SENTENCE)
    other = "# 茅台批价这一周没动\n\n正文。\n"
    assert strip_duplicate_title(other, STORY_SENTENCE) == other
    # 23989：页面标题去掉了落单的前引号，标题行还带着，也算同一行。
    lonely = "# “估值越低，同样的钱能买回的股份越多，对留下来的股东越有利\n\n正文。\n"
    assert strip_duplicate_title(lonely, "估值越低，同样的钱能买回的股份越多，对留下来的股东越有利").strip() == "正文。"
    # 配得上对的符号不算落单，去掉以后不一样就是两回事。
    paired = "# 《穷查理宝典》读后感\n\n正文。\n"
    assert strip_duplicate_title(paired, "穷查理宝典读后感") == paired


def test_lonely_quote_marks_are_dropped():
    """截出来的句子只剩前引号（23989）：去掉落单的那个，原标题照用，不打 flash。"""
    title = "“估值越低，同样的钱能买回的股份越多，对留下来的股东越有利"
    body = title + "。巴菲特一直说，作为长期股东，你应该希望自己持有的公司股价长期低迷。\n"
    assert title_needs_repair(title)
    assert not title_needs_ai(title)
    fixed = zsxq_display_title(title, body=body)
    assert fixed == "估值越低，同样的钱能买回的股份越多，对留下来的股东越有利"
    assert stored_zsxq_title(title, body) == fixed
    # 配得上对的不动，开头的编号也不算落单。
    for kept in ("《金融时报》说的「护城河」还在", "1）估值的三个误区", "一）先看现金流"):
        assert not title_needs_repair(kept), kept
        assert zsxq_display_title(kept) == kept
    # 夹在一对引号中间落单的，只去掉那一个。
    assert zsxq_display_title("「腾讯“说的护城河」还在") == "「腾讯说的护城河」还在"
    # 长句收在逗号处，后引号落在后半句里：前引号也去掉。
    quoted = "“估值越低，同样的钱能买回的股份越多，对留下来的股东越有利，管理层应该在低位多回购”，这是今天的结论。\n"
    assert "“" not in zsxq_display_title("", body=quoted)


def test_other_zsxq_sources_repair_titles_on_cards():
    """乘风破浪也是星球：卡片上带省略号的标题照样补。按来源的 kind 认，不写死来源 id。"""
    from researchlib.zsxq_title import repairs_source

    assert repairs_source("fangwei-zsxq")
    assert repairs_source("chengfengpolang", "zsxq")
    assert not repairs_source("chengfengpolang")
    assert not repairs_source("fangwei-mp", "wechat_mp")
    # 1250：正文第一行就是去掉省略号的标题，用这一行，不换成正文第一句。
    body = (
        "Temu：值得重视的关税利好\n"
        "中美这次国事访问后达成的对等降税安排，主要是针对几类商品：小家电、玩具、节庆装饰品等。\n"
    )
    card = {
        "id": 1250,
        "source_id": "chengfengpolang",
        "source_kind": "zsxq",
        "plain_title": "Temu：值得重视的关税利好 ...",
        "title": "Temu：值得重视的关税利好 ...",
        "summary": "",
        "date": "2026-09-27",
    }
    _repair_zsxq_titles(_Conn([{"id": 1250, "body_text": body, "ocr_text": ""}]), [card])
    assert card["plain_title"] == "Temu：值得重视的关税利好"
    assert stored_zsxq_title("Temu：值得重视的关税利好 ...", body) == "Temu：值得重视的关税利好"
    # 正文里没有这一行时照旧：截断的半句不当标题。
    assert zsxq_display_title("Temu：值得重视的关税利好 ...", body=body.split("\n", 1)[1]) != (
        "Temu：值得重视的关税利好"
    )


def test_leading_dateline_is_not_the_whole_title():
    """1273：导出标题是正文开头的日期「2026年9月1日」。句子太长要在逗号处收，以前只剩这个日期。"""
    body = (
        "- 作者：王小明\n"
        "- 时间：2026-09-01 18:57 (UTC+8)\n\n"
        "2026年9月1日，瑞幸咖啡宣布其董事会已批准将股票回购计划的规模从$3亿扩大至$5亿，"
        "并在2027年4月前新增授权金额2亿美元。该计划于2026年4月启动，为期12个月。\n"
        "#瑞幸咖啡#\n"
    )
    assert title_needs_repair("2026年9月1日", body)
    fixed = zsxq_display_title("2026年9月1日", body=body, when="2026-09-01")
    assert fixed == "瑞幸咖啡宣布其董事会已批准将股票回购计划的规模从$3亿扩大至$5亿"
    assert stored_zsxq_title("2026年9月1日", body) == fixed
    iso = zsxq_display_title("", body="2026-09-01，瑞幸宣布扩大回购，市场反应平淡。\n")
    assert iso == "瑞幸宣布扩大回购，市场反应平淡"
    # 日期是句子主语、或去掉日期只剩一两个字的，不动。
    assert zsxq_display_title("", body="2026年9月1日是个转折点，市场从此不一样了。\n").startswith("2026年9月1日")
    assert zsxq_display_title("9月1日", body="9月1日，大涨。\n") == "9月1日，大涨"


def test_news_dateline_and_source_are_not_the_whole_title():
    """13364：转发的新闻第一句太长，收在逗号处时标题只剩「IT之家 5 月 11 日消息，Tech 星球报道称」。"""
    body = (
        "IT之家 5 月 11 日消息，Tech 星球报道称，拼多多旗下的快递代收业务已正式定名为“拼多多驿站”，"
        "支持 24 小时自助取件和送货上门。\n\n快递行业的竞争会更激烈。\n"
    )
    whole = "拼多多旗下的快递代收业务已正式定名为“拼多多驿站”"
    lead = "IT之家 5 月 11 日消息，Tech 星球报道称"
    assert zsxq_display_title("", body=body) == whole
    assert title_needs_repair(lead, body)
    assert zsxq_display_title(lead, body=body) == whole
    assert stored_zsxq_title(lead, body) == whole
    # 接口标题截在前引号前面：补全时引号和空格照正文留着。
    cut = "IT之家 5 月 11 日消息，Tech 星球报道称，拼多多旗下的快递代收业务已正式定名为"
    assert zsxq_display_title(cut, body=body) == whole
    for sentence, plain in (
        ("财联社10月30日电，拼多多三季度营收增长放缓。\n", "拼多多三季度营收增长放缓"),
        ("新华社北京10月30日电，快递业务量同比增长两成。\n", "快递业务量同比增长两成"),
        ("据彭博社报道，苹果明年推出折叠屏手机。\n", "苹果明年推出折叠屏手机"),
        ("据报道，拼多多计划扩大欧洲业务。\n", "拼多多计划扩大欧洲业务"),
        ("华尔街日报报道称：英伟达的新芯片推迟发货。\n", "英伟达的新芯片推迟发货"),
    ):
        assert zsxq_display_title("", body=sentence) == plain, sentence
    # 「电话会」「报道说明」是句子本身，不是电头。
    for sentence in ("10月30日电话会上，管理层说利润率会回升。\n", "这篇报道说明市场情绪很差。\n"):
        assert zsxq_display_title("", body=sentence) == sentence.strip().rstrip("。"), sentence


# 24007、24012、14885：纯图帖的标题是摘要或 flash 写的转述句。卡片上本来就写着作者，引子去掉。
WEST_MINING = "方伟判断西部矿业安全边际远逊2002年中石油，资源股应按存量矿定价"


def test_narrator_lead_is_dropped_from_titles():
    assert title_needs_repair(WEST_MINING)
    # 去掉引子就能用，不打 flash。
    assert title_needs_ai(WEST_MINING) is False
    plain = "西部矿业安全边际远逊2002年中石油，资源股应按存量矿定价"
    assert zsxq_display_title(WEST_MINING, body="西部矿业：\n") == plain
    assert stored_zsxq_title(WEST_MINING, "西部矿业：\n") == plain
    assert zsxq_display_title("作者以十年期国债1.8%为背景，主张用十年视角看19倍PE") == "用十年视角看19倍PE"
    assert zsxq_display_title("作者借巴菲特的话判断，用户愿意多付的钱就是产品力") == "用户愿意多付的钱就是产品力"
    assert zsxq_display_title("作者认为，泡泡玛特下跌是自身问题") == "泡泡玛特下跌是自身问题"
    # 句子本身用到「作者」「方伟」的不算引子；去掉引子后不够一句话的也不动。
    for title in ("作者认为的好公司要有护城河", "方伟说过的十年视角", "方伟认为很好", "作者答：茅台还能拿"):
        assert title_needs_repair(title) is False, title
        assert zsxq_display_title(title) == title


def test_long_digest_sentence_is_not_cut_inside_a_list():
    """摘要那句太长要收时，不收在顿号处，免得剩下「……护城河；资本开支」半截列表。"""
    summary = (
        "作者判断，辨真假问题只看5年、10年后的长期现金流是否动摇护城河；"
        "资本开支、高管离职、诉讼、货物被截等不伤护城河结构性，都是噪音。"
    )
    title = zsxq_display_title("「图片」", body="", summary=summary)
    assert title == "辨真假问题只看5年、10年后的长期现金流是否动摇护城河"
    # 只有顿号可收时仍收在顿号处。
    head = "宁德时代、比亚迪、特斯拉、蔚来汽车、小鹏汽车、理想汽车、零跑汽车、小米汽车"
    assert zsxq_display_title("…", body=head + "、问界、极氪的价格战\n") == head


def test_comma_cut_does_not_stop_on_a_dangling_word_or_inside_a_comma_list():
    """句子太长收在逗号上时，不停在「而且」这种几个字的尾巴上（24021），也不停在拿逗号列举的半截上（24017）。"""
    tail = "一年就算赚到100亿，也要维持30年才能赚回3000亿的市值，而且，赚到的钱还得全部分红回购，不能再投资\n"
    cut = "一年就算赚到100亿，也要维持30年才能赚回3000亿的市值，而且"
    assert zsxq_display_title(cut, body=tail) == "一年就算赚到100亿，也要维持30年才能赚回3000亿的市值"
    asked = "哪有那么多业务不及预期的理由呢，为了找理由而找理由"
    listing = asked + "，怎么会有人不知道电脑，手机，平板都会因为成本上涨而下滑呢。\n"
    assert zsxq_display_title("", body=listing) == asked
    # 后面一段是另起的一句、最后一段也够长，照旧收在最后一个逗号上。
    moat = "拼多多的护城河在于规模和效率，供应链上越做越深，商家越来越离不开这个平台"
    assert zsxq_display_title("", body=moat + "，后面还要看海外。\n") == moat


# 问答帖以前入库的检索文字：「## 提问（…）」「## 回答（…）」去掉了井号，只剩一行字。网友名字用虚构的。
QA_TEXT = (
    "问：Rey哥，请教一下怎么加群呀\n\n提问（王小明 → 方伟Rey）\n\nRey哥，请教一下怎么加群呀\n\n"
    "回答（方伟Rey）\n\n后面进来的都是在星球补了差价进去的，群里讨论互动更及时一些。\n"
)
QA_GLUED = "问：Rey哥，请教一下怎么加群呀 提问（王小明 → 方伟Rey） Rey哥"


def test_qa_scaffold_and_asker_name_stay_out_of_titles():
    """「提问（网友 → 方伟Rey）」不和上一行的「问：」、下一行的提问拼成一句；已经拼进去的要重取，不打 flash。"""
    assert zsxq_display_title("", body=QA_TEXT) == "问：Rey哥，请教一下怎么加群呀"
    # 现在的检索文字（迁移 027 改过的也是）只剩「提问」「回答」两个字一行，照样当断句。
    plain = QA_TEXT.replace("提问（王小明 → 方伟Rey）", "提问").replace("回答（方伟Rey）", "回答")
    assert zsxq_display_title("", body=plain) == "问：Rey哥，请教一下怎么加群呀"
    assert zsxq_display_title("下图", body=plain) == "问：Rey哥，请教一下怎么加群呀"
    markdown = QA_TEXT.replace("提问（", "## 提问（").replace("回答（", "## 回答（")
    assert zsxq_display_title("", body="# " + markdown) == "问：Rey哥，请教一下怎么加群呀"
    assert title_needs_repair(QA_GLUED)
    assert title_needs_ai(QA_GLUED) is False
    assert zsxq_display_title(QA_GLUED, body=QA_TEXT) == "问：Rey哥，请教一下怎么加群呀"
    assert stored_zsxq_title(QA_GLUED, QA_TEXT) == "问：Rey哥，请教一下怎么加群呀"
    # 只有提问那一行开头：跳过它和「方总您好！」这种客套，取下一句。
    opener = "提问（李四 → 方伟Rey） 方总您好！"
    text = "提问（李四 → 方伟Rey）\n\n方总您好！想请教一下游戏公司的护城河是什么？\n\n回答（方伟Rey）\n\n先看留存。\n"
    assert zsxq_display_title(opener, body=text) == "想请教一下游戏公司的护城河是什么？"
    # 句子里只是说到提问、回答的不算。
    for title in ("提问比回答更难", "关于提问（续）"):
        assert title_needs_repair(title) is False, title


def test_leading_reader_mention_stays_out_of_titles():
    """星主开头点名回复的网友（23514「@某网友 我后面会写……」）：昵称不进标题，剩下的那句照用，不打 flash。"""
    mention = "@王小明 我后面会写一篇更细的来分析一下这个财报"
    body = f"# {mention}\n\n- 作者：方伟Rey\n- 时间：2026-08-21 11:24\n\n{mention}\n\n![](../../images/a.jpg)\n"
    assert title_needs_repair(mention)
    assert title_needs_ai(mention) is False
    assert zsxq_display_title(mention, body=body) == "我后面会写一篇更细的来分析一下这个财报"
    assert stored_zsxq_title(mention, body) == "我后面会写一篇更细的来分析一下这个财报"
    # 接口截的半句：去掉昵称后照样对着正文补全（正文那行的昵称一起去掉才对得上）。
    long_body = "@王小明 我后面会写一篇更细的来分析一下这个财报，今天先说两句。泡泡玛特最值钱的是IP。\n"
    assert zsxq_display_title("@王小明 我后面会写一篇更", body=long_body) == (
        "我后面会写一篇更细的来分析一下这个财报，今天先说两句"
    )
    assert zsxq_display_title("回复@李四：茅台的护城河在品牌和渠道") == "茅台的护城河在品牌和渠道"
    assert zsxq_display_title("@王小明 @李四 两位说的都对，护城河要看十年") == "两位说的都对，护城河要看十年"
    # 标题只剩昵称：用正文下一句；正文也只有昵称，宁可用日期兜底也不把昵称当标题。
    rest = "泡泡玛特最值钱的是无形的IP资产，资产轻所以ROE高"
    assert zsxq_display_title("@王小明", body=f"@王小明\n\n{rest}。\n") == rest
    assert zsxq_display_title("@价值投资的小明", body="@价值投资的小明\n", when="2026-08-21") == "2026-08-21 短帖"
    # 句子中间提到的、邮箱，不算点名。
    for title in ("谢谢 @王小明 的提问，护城河要看十年", "abc@example.com 是我的邮箱"):
        assert title_needs_repair(title) is False, title
        assert zsxq_display_title(title) == title


def test_comment_section_heading_is_not_glued_into_a_title():
    """只有图的帖：「## 评论里的回复」和下一行「读者问：」不粘成「评论里的回复 读者问」（23860）。
    读者的话不是作者的，作者的回复离开问题也看不懂，都不当标题：线上有三十来篇把读者的评论挂成了方伟的标题。"""
    asked = "分众传媒可以当做一种能对抗通胀同时有5%收益的债券"
    body = f"「图片」\n\n评论里的回复\n\n读者问：{asked}\n\n作者答：应该会被绝大多数公司好\n"
    markdown = "# 「图片」\n\n![](../../images/a.jpg)\n\n## " + body.split("\n\n", 1)[1]
    digest = "方伟认为分众有线下的局部垄断，但广告预算跟着景气走，不能当债券看。"
    for text in (body, markdown):
        assert zsxq_display_title("「图片」", body=text, when="2026-10-28") == "2026-10-28 短帖"
        assert zsxq_display_title("「图片」", body=text, summary=digest) == (
            "分众有线下的局部垄断，但广告预算跟着景气走，不能当债券看"
        )
    glued = "评论里的回复 读者问"
    assert title_needs_repair(glued)
    assert title_needs_ai(glued)
    assert zsxq_display_title(glued, body=body, summary=digest).startswith("分众有线下的局部垄断")
    assert stored_zsxq_title(glued, body) is None
    # 前面还有一句可用的话：只切掉小标题，不打 flash。
    assert zsxq_display_title("茅台的护城河在品牌 评论里的回复 读者问", body=body) == "茅台的护城河在品牌"
    assert title_needs_ai("茅台的护城河在品牌 评论里的回复 读者问") is False
    # 句子里只是说到「评论里的回复」的不算。
    for title in ("我在评论里的回复说过护城河", "评论里的回复说过护城河要看十年"):
        assert title_needs_repair(title) is False, title


def test_first_paragraph_used_as_title_is_cut_to_its_first_sentence():
    """20404：雪球短帖没有标题，导入时拿正文第一段当标题，一百多字。只收正文正是从它开始的长标题。"""
    paragraph = (
        "盲盒对潮玩公司真正的贡献不是创造了几十亿的营收，而是让全世界看到了潮玩IP的价值和公司运营IP的能力。"
        "这真正意义上让公司有能力拿到各大顶级商圈的黄金点位。"
    )
    body = paragraph + "\n\n第二段接着讲门店。\n"
    assert shorten_long_title(paragraph, body) == "盲盒对潮玩公司真正的贡献不是创造了几十亿的营收"
    # 第一句就短于 40 字的整句用上。
    short_first = "周转率是单品思维，毛利额是品类结构思维。对货架电商来说，以爆款为核心会让平台越来越像大卖场。"
    assert shorten_long_title(short_first, short_first) == "周转率是单品思维，毛利额是品类结构思维"
    # 40 个字里没有能收的逗号时，往后多看几个字收在整句上。以前收在第一个逗号，标题只剩「正如你所知道的」。
    no_comma = (
        "正如你所知道的，沃伦·巴菲特（Warren Buffett）在过去六十年里通过伯克希尔哈撒韦公司创造了惊人的复合回报。"
        "他的办法人人都能学。"
    )
    assert shorten_long_title(no_comma, no_comma) == (
        "正如你所知道的，沃伦·巴菲特（Warren Buffett）在过去六十年里通过伯克希尔哈撒韦公司创造了惊人的复合回报"
    )
    # 正文不是从标题开始的长标题（飞书文档名）、英文标题、不到 40 字的标题都不动。
    doc = "硬折扣零售基于用户需求的货品筛选与匹配，实现高的性价比（低价无需以牺牲质量为代价）、周转、ROE 和用户信任"
    assert shorten_long_title(doc, "这份文档先讲选品。") == doc
    english = "Microsoft Earnings, Copilot and Azure, Bing and the Chatbot Opportunity"
    assert shorten_long_title(english, english + " More text.") == english
    assert shorten_long_title("增长是无关紧要的特质", "增长是无关紧要的特质，正文。") == "增长是无关紧要的特质"


# 星球老帖的检索文字开头多一行导出时截的标题「前十几个字...」，下一行才是正文（线上 13364、11911、11319）。
STUB_BODY = (
    "某某网 5 月 11 日消息...\n"
    "某某网 5 月 11 日消息，某某科技报道称，拼多多旗下的快递代收业务已正式定名为“拼多多驿站”，"
    "支持 24 小时全天自助取件以及送货上门。\n"
    "拼多多的团队风格，要么不做，一做就是疾风暴雨。"
)


def test_export_stub_line_does_not_block_the_title_repair():
    """标题后来补得比导出的那一行长，正文第一行还是「某某网 5 月 11 日消息...」：
    以前对不上正文，标题一直停在电头上。"""
    title = "某某网 5 月 11 日消息，某某科技报道称"
    assert drop_export_stub(STUB_BODY).startswith("某某网 5 月 11 日消息，某某科技报道称，拼多多")
    assert title_needs_repair(title, STUB_BODY)
    assert zsxq_display_title(title, body=STUB_BODY) == "拼多多旗下的快递代收业务已正式定名为“拼多多驿站”"
    half = "上月超跌的都慢慢回来了，三年后你们再看，就知道好公司与烂公司，拉长周期看"
    body = f"上月超跌的都慢慢回来了，三年...\n{half}会有什么样的结果\n"
    assert zsxq_display_title(half, body=body) == "上月超跌的都慢慢回来了，三年后你们再看，就知道好公司与烂公司"
    # 不是导出行的不去：没有省略号、下一行不是从它开始、只剩两三个字。
    for text in ("我觉得...\n其实不是这样的", "前面一句。\n前面一句。还有", "腾讯...\n腾讯的游戏"):
        assert drop_export_stub(text) == text


def test_card_excerpt_skips_the_stub_and_the_comment_section():
    card = {
        "id": 11911,
        "source_id": "fangwei-zsxq",
        "plain_title": "我的观点类似，肯定会有第二波",
        "title": "我的观点类似，肯定会有第二波",
        "summary": "",
        "date": "2025-05-12",
        "body_text": (
            "我的观点类似，肯定会有第二波...\n我的观点类似，肯定会有第二波，不用害怕没有上车机会\n"
            "评论里的回复\n读者问：如果再有第二波机会怎么办\n作者答：会有的"
        ),
        "excerpt": "... 不用害怕没有上车机会 评论里的回复 读者问：如果再有第二波机会怎么办",
    }
    _repair_zsxq_titles(_Conn([{"id": 11911, "body_text": card["body_text"], "ocr_text": ""}]), [card])
    assert card["title"] == "我的观点类似，肯定会有第二波，不用害怕没有上车机会"
    # 标题已经是整句，后面只有评论区：摘录空着，不再摘读者的提问。
    assert card["excerpt"] == ""
    # 按原标题取的摘录也不以「...」开头、不读到评论区里去。
    assert argumentative_excerpt(card["body_text"], title="我的观点类似，肯定会有第二波") == "不用害怕没有上车机会"
    # 标题是第一句中间的分句：摘录从标题后面接着取，不把标题再摘一遍。
    title = "拼多多旗下的快递代收业务已正式定名为“拼多多驿站”"
    assert argumentative_excerpt(STUB_BODY, title=title) == "支持 24 小时全天自助取件以及送货上门。"
    # 正文只有标题那一句：摘录空着，不留一个「。」。
    only = "在你们看来是批评，在我个人看来...\n在你们看来是批评，在我个人看来是褒奖。"
    assert argumentative_excerpt(only, title="在你们看来是批评，在我个人看来是褒奖") == ""
    # 标题后面紧跟的点是小数的一部分：不当标点去掉，1.5 不摘成 5。
    decimal = argumentative_excerpt("某某公司营收增长到 1.5 万亿，利润创了新高。", title="某某公司营收增长到 1")
    assert not decimal.startswith("5")


def test_chat_record_stamp_line_is_not_a_title():
    """图里转发的聊天记录，每条上面一行是「昵称 时间」：不拿来当标题（23680），已经写进库的也重取。"""
    first = "飞天茅台 线上 1800 元，线下 2000 元，批发价 1169 元"
    ocr = f"- 王小明2026-02-13 18:23\n{first}。\n\n李四：直销能收回多少利润？"
    summary = "方伟以线上1800元、线下2000元、批发价1169元为信号，推演直销收回中间利润。"
    stored = "- 王小明2026-02-13 18"
    assert title_needs_repair(stored)
    assert title_needs_repair("王小明 2026/2/13 9:05")
    assert not title_needs_repair("2026-02-13 茅台批价")
    shown = zsxq_display_title(stored, body="茅台：", summary=summary, ocr=ocr)
    assert shown == "方伟以线上1800元、线下2000元、批发价1169元为信号"
    # 识完图、还没写摘要时补标题：跳过「昵称 时间」那一行，也不和下一行粘成一句。
    assert stored_zsxq_title("茅台：", "茅台：", ocr=ocr, when="2026-02-13") == first
    assert zsxq_display_title(stored, body="茅台：", ocr=ocr) == first


def test_mini_program_share_link_is_not_a_title():
    """微信小程序卡片复制出来只剩一串地址（24027「#小程序://雪球/…」）：当占位，从正文和评论里星主那句起题。"""
    stored = "#小程序://雪球/AbCd1234XyZ"
    body = (
        f"{stored}\n\n"
        "评论（1）\n"
        "方伟Rey（2026-10-31 09:26）\n"
        "某某公司：生意够硬，安全边际却不算厚 $某某公司(01234)$ 我看了一段时间了。我把年报...\n"
    )
    assert title_needs_repair(stored)
    assert title_needs_ai(stored)
    # 评论头「方伟Rey（2026-10-31 09:26）」也不当标题：去掉地址以后下一行就是它，以前会截成「方伟Rey2026-10-31 09」。
    assert zsxq_display_title(stored, body=body, when="2026-10-31") == "某某公司：生意够硬"
    # 评论里的话只在页面上顶着用，不写进库：等摘要和图片里的字有了再起题。
    assert stored_zsxq_title(stored, body, when="2026-10-31") is None
    # 只有地址和图、也没有摘要：日期兜底，不再把地址当标题。
    assert zsxq_display_title(stored, body=stored + "\n", when="2026-10-31") == "2026-10-31 短帖"
    # 夹在句子里的地址，抽句子时拿掉；标题里带着地址的也重取。
    inline = "看这篇 #小程序://雪球/AbCd1234XyZ 腾讯的广告加载率还有空间。\n"
    assert "小程序" not in zsxq_display_title("图片", body=inline)
    glued = "#小程序://雪球/AbCd1234XyZ 腾讯的广告"
    assert title_needs_repair(glued)
    assert zsxq_display_title(glued, body="腾讯的广告加载率还有空间。\n") == "腾讯的广告加载率还有空间"
    # 卡片摘录也跳过只有地址的那一行。
    assert argumentative_excerpt(f"{stored}\n\n这家公司的生意够硬。") == "这家公司的生意够硬。"


GAME_SUMMARY = "作者借一位玩家的体验说明：持续付费来自皮肤的外观、多元玩法和朋友组队，赛季更新维持新鲜感。"


GAME_BODY = (
    "跟一位玩了十年的游戏玩家聊天：\n"
    "1.从15年开始玩，累计投入三四万\n"
    "2.主要是买皮肤，皮肤没有功能加成，就是看着好看\n"
    "3.每周玩十几个小时，主要是和朋友组队\n"
    "……\n"
)


def test_sentence_before_a_list_is_not_a_topic_shell():
    """「跟一位玩了十年的游戏玩家聊天：」下面是 1. 2. 3.：这是一句引出下文的话，不是「泡泡玛特：」那种话题壳。

    以前当成壳，正文末尾又有「……」，整段都不拿来起题：卡片成了「2026-10-31 短帖」，
    文章页从摘要里取，又只去掉了「作者借……说」，成了「明：……」（24030）。
    """
    stored = "跟一位玩了十年的游戏玩家聊天：..."
    body = GAME_BODY
    expected = "跟一位玩了十年的游戏玩家聊天"
    assert title_needs_repair(expected + "：") is False
    assert zsxq_display_title(stored, body=body, when="2026-10-31") == expected
    assert zsxq_display_title(stored, body=body, summary=GAME_SUMMARY, when="2026-10-31") == expected
    assert stored_zsxq_title(stored, body, summary=GAME_SUMMARY) == expected
    # 公司名、话题名照旧是壳。
    assert title_needs_repair("华润万象生活：")
    assert title_needs_repair("看数：")


def test_narrator_lead_does_not_split_shuoming():
    """摘要开头「作者借……说明：」整个是引子，去掉后留下判断本身；不再只去掉到「说」，剩下「明：……」。"""
    title = zsxq_display_title("图片", body="", summary=GAME_SUMMARY)
    assert title == "持续付费来自皮肤的外观、多元玩法和朋友组队，赛季更新维持新鲜感"
    assert strip_narrator("作者说，茅台的渠道库存在降") == "茅台的渠道库存在降"
    assert strip_narrator("作者说明：本文只谈渠道库存") == "本文只谈渠道库存"
    # 「说法」「说是」是句子本身，不是「作者说，」。
    assert strip_narrator("作者说法很多，核心是渠道库存") == "作者说法很多，核心是渠道库存"
    assert strip_narrator("作者说是渠道库存的问题") == "作者说是渠道库存的问题"


def test_leftover_of_the_old_narrator_cut_is_taken_again():
    """#206 以前截剩的「明：……」已经写进了库（24030）：文章页、卡片和 research-repair-zsxq 都认出来重取。"""
    stored = "明：持续付费来自皮肤的外观、多元玩法和朋友组队，赛季更新维持新鲜感"
    assert title_needs_repair(stored)
    # 原标题已经被盖掉；正文是一句引子加列表，抽不出整句：取摘要去掉引子以后的判断本身。
    judged = "持续付费来自皮肤的外观、多元玩法和朋友组队，赛季更新维持新鲜感"
    assert zsxq_display_title(stored, body=GAME_BODY, summary=GAME_SUMMARY, when="2026-10-31") == judged
    assert stored_zsxq_title(stored, GAME_BODY, summary=GAME_SUMMARY) == judged
    # 正文有能用的整句就用正文的。
    plain = "皮肤是这款游戏最赚钱的地方。\n"
    assert zsxq_display_title(stored, body=plain, summary=GAME_SUMMARY) == "皮肤是这款游戏最赚钱的地方"
    # 正文里本来就以这几个字开头的句子照用。
    for title in ("明天再写这家公司", "是的，逻辑没有变", "法国的奢侈品牌", "服务业的提价权", "话题索引"):
        assert not title_needs_repair(title), title


# 23834 的样子：方伟只发了几张图，正文除了导出的「「图片」」只有评论区，两条评论都是读者的。
READER_ONLY = (
    "「图片」\n\n"
    "评论（2）\n"
    "王小明（2026-02-02 21:57）\n"
    " 虽然不体现在资产负债表，但是这块业务的现金流很好。\n"
    "李四（2026-02-02 22:10）\n"
    " 同意。\n"
)
SCREENSHOT = "方伟：我已经抽了15元了，一杯咖啡钱有了。腾讯是要用自己的社交流量把元宝推上去。"


def test_reader_comment_is_not_a_title():
    """只有图的帖，以前拿读者的评论起题：标题成了「王小明（2026-02-02 21:57） 虽然不体现在资产负债表」，
    文章页的评论区早就不显示这条。读者的评论不拿来起题，用图片里的字、摘要或日期。"""
    title = zsxq_display_title("「图片」", body=READER_ONLY, ocr=SCREENSHOT, when="2026-02-01")
    assert "资产负债表" not in title and "同意" not in title and "王小明" not in title
    assert title == "我已经抽了15元了，一杯咖啡钱有了"
    assert zsxq_display_title("「图片」", body=READER_ONLY, when="2026-02-01") == "2026-02-01 短帖"
    # Markdown 原文（导入时）也一样：「## 评论（2）」「- **王小明**（时间）」。
    md = "「图片」\n\n## 评论（1）\n\n- **王小明**（2026-02-02 21:57）\n  虽然不体现在资产负债表。\n"
    assert stored_zsxq_title("「图片」", md, when="2026-02-01") is None
    # 星主自己的评论照旧能起题（24027）；乘风破浪按它自己的星主认。
    host = READER_ONLY + "方伟Rey（2026-02-02 22:30）\n 现金流好不等于估值便宜。\n"
    assert zsxq_display_title("「图片」", body=host, when="2026-02-01") == "现金流好不等于估值便宜"
    other = READER_ONLY.replace("王小明", "郑立涛")
    owners = ("乘风破浪", "郑立涛")
    assert "资产负债表" in zsxq_display_title("「图片」", body=other, when="2026-02-01", owners=owners)
    assert "资产负债表" not in zsxq_display_title("「图片」", body=other, when="2026-02-01")


def test_stored_comment_title_and_emoji_need_repair():
    # 库里已经写进去的评论标题（网名加评论时间开头）要重取，打 flash；正文里只是写着日期的标题不算。
    stored = "王小明（2026-02-02 21:57） 虽然不体现在资产负债表"
    assert title_needs_repair(stored) and title_needs_ai(stored)
    retitled = zsxq_display_title(stored, body=READER_ONLY, ocr=SCREENSHOT, when="2026-02-01")
    assert retitled == "我已经抽了15元了，一杯咖啡钱有了"
    assert not title_needs_repair("腾讯财报（2026-02-02）超预期")
    # 只有表情或标点的标题（23855「😃」）是占位。
    for wordless in ("😃", "？？？", "👍👍"):
        assert title_needs_repair(wordless) and title_needs_ai(wordless), wordless
    assert zsxq_display_title("😃", body="😃\n", when="2026-02-07") == "2026-02-07 短帖"


# 线上 27157：转发的头条链接，接口标题是网址的开头。
LINK = "https://m.example.com/article/7718204524376211983/"
LINK_BODY = (
    "# https://m.examp...\n\n"
    f"[{LINK}...]({LINK}?app=news_article&category_new=__all__&module_name=iOS_tt_others)\n\n"
    "如果某某公司拿不出来，他融资还是蛮有压力了，三家你追我赶，持续两三年了，每次觉得某个会掉队，三个月后就会回来\n"
)


def test_link_is_never_a_title():
    """抽句子时断在网址的「?」上，标题成了「app=newsarticle&categorynew=all&modulena」，一长串不折行，把首页撑宽。"""
    said = "如果某某公司拿不出来，他融资还是蛮有压力了，三家你追我赶，持续两三年了"
    for title in (
        "https://m.examp...",
        "https://m.example.com/article/77182045",
        f"[{LINK}]htt",
        f"[{LINK}]",
        "app=newsarticle&categorynew=all&modulena",
        "from=fromcopylink",
        "https",
    ):
        assert title_needs_repair(title), title
        assert title_needs_ai(title), title
        assert zsxq_display_title(title, body=LINK_BODY) == said, title
        assert stored_zsxq_title(title, LINK_BODY) == said, title
    # 只转了一条链接、一个字没写：用摘要，没有就用日期。「正文只有一条链接」这种说明不当标题。
    bare = f"# https://m.examp...\n\n[{LINK}]({LINK})\n"
    digest = "买股票就是买公司的一部分，和创业是一回事。"
    assert zsxq_display_title("https://m.examp...", body=bare, summary=digest) == digest.rstrip("。")
    for note in ("原文正文只有一条短链接，没有任何文字论述。", "提供的正文仅有标题链接、作者和日期，未附文章。"):
        assert zsxq_display_title("https://m.examp...", body=bare, summary=note, when="2024-12-13") == "2024-12-13 短帖"
    assert stored_zsxq_title("https://m.examp...", bare) is None


def test_words_beside_a_link_are_kept():
    """自己写了字的，留下字、去掉网址。句子里只是提到一个域名的不动。"""
    video = "https://v.example.com/iP784eF8/"
    # 网址前面的话（冒号是引出网址的，一起去掉）。
    letter = "某某公司创始人股东信"
    body = f"# {letter}：https...\n\n{letter}：[{LINK}...]({LINK}?from=from_copylink)\n"
    assert zsxq_display_title(f"{letter}：https...", body=body) == letter
    assert zsxq_display_title("from=fromcopylink", body=body) == letter
    # 以前存进库的，末尾带着半截网址。
    letter = "绿光派对深度拆解"
    for scrap in (f"{letter} {video}", f"{letter} https", f"{letter}https", f"{letter}  htt"):
        assert title_needs_repair(scrap), scrap
        assert zsxq_display_title(scrap, body=f"{letter}\n\n[{video}]({video})\n") == letter, scrap
    # 链接的字就是那篇文章的标题，自成一句，不和下一行粘在一起。
    shared = "上限400亿，某某公司抛出史上最大单笔回购方案"
    body = f"# {LINK[:15]}...\n\n[{shared}]({LINK})\n\n标普500强也包括了人家回购分红的股东回报强，风格是统一的\n"
    assert zsxq_display_title(LINK[:15] + "...", body=body) == shared
    # 链接的字里再套一层方括号。
    guide = "如何从0做到年收入500万美元的盈利（分步指南）[译] | 某某的分享"
    nested = f"# {guide[:16]}...\n\n[{guide}]({LINK})\n"
    assert zsxq_display_title(f"{guide[:16]}...", body=nested) == guide
    # 网址后面自动带出来的页面标题，不和前面自己写的粘在一起。
    story = "某某外卖地推实录：商户抢驻，订单冷清"
    body = f"{story}[{LINK}...]({LINK}) 某某外卖地推实录:商户抢驻,订单冷清 - 今日头条\n"
    assert zsxq_display_title("某某外卖地推实录：商户抢驻，订...", body=body) == story
    for title in ("真正牛的不是某某模型，ai.com，前者已经很火了", "Amazon.com 的飞轮", "E = mc2 这个式子"):
        assert title_needs_repair(title) is False, title
        assert zsxq_display_title(title, body=title + "。后面还有一段话。") == title


def test_title_said_twice_is_said_once():
    """导出的标题行和正文第一行是同一句，下面全是图：以前粘成「关于携程的护城河：关于携程的护城河」（23284）。"""
    for topic in ("关于携程的护城河", "如何实现十年四倍", "对谷歌还想不明白", "王宁做了很多年线下", "拼多多的增量"):
        body = f"# {topic}：\n\n{topic}：\n\n![](../../images/a.jpg)\n![](../../images/b.jpg)\n"
        digest = "方伟认为护城河在供应链和履约，不在补贴。"
        assert stored_zsxq_title(f"{topic}：", body) == topic
        for stored in (f"{topic}：{topic}", f"{topic}： {topic}：", f"{topic}："):
            assert title_needs_repair(stored, body), stored
            assert zsxq_display_title(stored, body=body, summary=digest) == topic, stored
        assert title_needs_repair(topic, body) is False
        # 下面还有作者自己的评论，也用他起的题。
        commented = body + "\n## 评论（1）\n\n- **方伟Rey**（2026-08-04 10:41）\n  另一件事，说的是某某公司的库存。\n"
        assert zsxq_display_title(f"{topic}：", body=commented) == topic
    # 光是一个名字、没说完的半句，照旧用摘要补。
    for shell in ("泡泡玛特", "华润万象生活", "美团的BD强在"):
        body = f"# {shell}：\n\n{shell}：\n\n![](../../images/a.jpg)\n"
        assert stored_zsxq_title(f"{shell}：", body) is None, shell
        shown = zsxq_display_title(f"{shell}：{shell}", body=body, summary="方伟认为下跌是自身的问题，不是行业竞争。")
        assert shown == "下跌是自身的问题，不是行业竞争", shell
    # 后一遍接着往下说的不算写了两遍。
    assert title_needs_repair("泡泡玛特：泡泡玛特的海外门店") is False


def test_topic_tag_alone_is_not_a_title():
    """乘风破浪的帖子常常只有一个话题标签和一张图：标签只是个名字，有摘要就用摘要。"""
    body = "# #某某公司\n\n#某某公司#\n\n![](../../images/a.jpg)\n"
    digest = "用户满意度高是护城河的来源"
    for stored in ("#某某公司 #某某公司#", "#某某公司#", "#某某公司"):
        assert title_needs_repair(stored), stored
        assert zsxq_display_title(stored, body=body, summary=f"{digest}。") == digest
        assert zsxq_display_title(stored, body=body, when="2025-09-15") == "2025-09-15 某某公司", stored
    assert title_needs_repair("#某某公司# 三季报出来了，收入比预期好") is False


def test_long_sentence_is_not_cut_to_its_opening_words():
    """第一句超过 40 个字、只有开头一个逗号的，以前收在那个逗号上，标题只剩「根据2018年年报」「当没有人接盘的时候」。"""
    report = "根据2018年年报，某某公司的应收账款从期初的10.57亿元增长到期末的24.07亿元"
    assert zsxq_display_title("", body=f"{report}，其中一半是关联方。") == report
    buyer = "当没有人接盘的时候，现在很多房产的价格都只是一个挂在中介橱窗里谁也不会按它成交的数字而已"
    assert zsxq_display_title("", body=f"{buyer}，有价无市。") == buyer
    # 往后也找不到停顿时照旧切在 40 个字，不切开数字和英文词。
    ratio = "某某标注净利润率预期30.71%和Family of Apps经营利润率预期43.06%以及" + "后面一直没有停顿" * 6
    title = zsxq_display_title("", body=ratio)
    assert title == "某某标注净利润率预期30.71%和Family of Apps经营利润率预期"


def test_attachment_name_can_be_a_title():
    """只发了一个附件的帖子用文件名，不把「附件： 📎 […」和文件地址当标题（7287）。"""
    name = "某某公司IPO招股书2025年10月28日"
    body = f"# 「文件」\n\n**附件：**\n- 📎 [{name}.pdf](../../files/58_%E9%B8%A3.pdf) (6.4 MB)\n"
    text = f"「文件」\n\n附件：\n📎 {name}.pdf (6.4 MB)"
    for stored in ("「文件」", "附件： 📎 [某某公司IPO招股书2025年10月28日.pdf]../."):
        assert title_needs_repair(stored), stored
        assert zsxq_display_title(stored, body=body) == name
        assert zsxq_display_title(stored, body=text) == name
    said = "蛮不错的估值分析"
    assert title_needs_repair(said, f"# {said}\n\n{said}\n" + body.split("\n", 1)[1]) is False


def test_title_cut_inside_a_book_title_is_completed():
    """标题截在书名号里，落单的那个符号去掉以后对不上正文，就一直是半句（27155、4076）。"""
    pairs = (
        ("巴菲特去世，阿贝尔撰文悼念全", "巴菲特去世，阿贝尔撰文悼念（全文）"),
        ("读书笔记之巴菲特和查理·芒格", "读书笔记之《巴菲特和查理·芒格内部讲话》"),
    )
    for stored, full in pairs:
        body = f"{full}\n\n后面是正文。\n"
        assert title_needs_repair(stored, body), stored
        assert zsxq_display_title(stored, body=body) == full
        assert title_needs_repair(full, body) is False
    # 只是没写书名号、后面没有字的不动。
    assert title_needs_repair("可以先看正路这一本书", "可以先看《正路》这一本书\n") is False


def test_title_from_a_comment_header_needs_repair():
    """拿评论起的题：开头是点赞数、只剩钟点的评论头，或者名字后面写着回复谁。"""
    for title in (
        "👍1 我是前某某公司的，整体能力是更好的",
        "（2026-07-11 19:13） 大模型和鞋业是不同的",
        "会员的门槛有多高 - KS.小明 回复 李四2025-10-",
    ):
        assert title_needs_repair(title), title
    digest = "作者的核心判断是：鞋业和大模型不能简单类比。"
    assert zsxq_display_title("👍1 我是前某某公司的，整体能力是更好的", body="「图片」\n", summary=digest) == (
        "鞋业和大模型不能简单类比"
    )
