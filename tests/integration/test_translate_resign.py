"""不调模型重签（审核 T1、T3）和只有图的帖子不再占待译名额（审核 T7）。模型为固定替身。"""

import json

from test_translate_inventory import _article, _model

from researchlib.health import notices, read_status
from researchlib.translate import resign, service
from researchlib.translate.provenance import receipt, source_manifest


class _Borrowed:
    """命令行用完会关连接；测试的连接还要接着用，关的时候只回滚。"""

    def __init__(self, conn):
        self._conn = conn

    def __getattr__(self, name):
        return getattr(self._conn, name)

    def close(self):
        self._conn.rollback()


def _no_model(**_kwargs):
    raise AssertionError("重签不许调模型")


def _break_entities(conn, settings, article_id):
    """做出 11-11 那批的样子：译文和回执里 AT&T 存成「AT&T;」，回执照样签得上。"""
    row = conn.execute("SELECT * FROM articles WHERE id = %s", (article_id,)).fetchone()
    source, _hash = service._render_original(conn, row, settings.data_dir)
    manifest = source_manifest(source)
    stored = conn.execute("SELECT body_html FROM article_translations WHERE article_id = %s",
                          (article_id,)).fetchone()["body_html"]
    broken = stored.replace("第一段", "AT&T;第一段")
    proof = receipt(manifest, broken)
    conn.execute("UPDATE article_translations SET body_html = %s, provenance = %s WHERE article_id = %s",
                 (broken, json.dumps(proof), article_id))
    conn.commit()


def test_resign_repairs_stored_entities_without_the_model(conn, settings, monkeypatch):
    body = "<p>First paragraph 10 dollars about {name} and AT&amp;T.</p><p>Second paragraph 20 dollars.</p>"
    article = _article(conn, settings, "att", body=body)
    monkeypatch.setattr(service, "chat_json", _model)
    assert service.translate_article(conn, article, data_dir=settings.data_dir).status == "translated"
    _break_entities(conn, settings, article)
    monkeypatch.setattr(service, "chat_json", _no_model)
    assert resign.why(conn, article, settings) == "entities"
    conn.rollback()
    found = resign.run(conn, settings, say=lambda _text: None)
    assert found["resigned"] == [article] and found["needs-model"] == []
    row = conn.execute("SELECT body_html, provenance FROM article_translations WHERE article_id = %s",
                       (article,)).fetchone()
    assert "&T;" not in row["body_html"] and "AT&amp;T" in row["body_html"]
    assert resign.why(conn, article, settings) == ""
    chunks = conn.execute("SELECT string_agg(body, ' ') AS text FROM article_chunks"
                          " WHERE article_id = %s AND lang = 'zh'", (article,)).fetchone()["text"]
    assert "AT&T" in chunks and "AT&T;" not in chunks
    conn.rollback()
    # 再跑一遍什么都不用做。
    again = resign.run(conn, settings, say=lambda _text: None)
    assert again["resigned"] == [] and again["needs-model"] == []


def test_resign_reuses_segments_whose_receipt_wrote_br_self_closing(conn, settings, monkeypatch):
    """线上 22277：回执里的原文写着「<br />」，译制切出来的段是「<br>」，字一个没变。
    以前按段认不出这几段，只重签时当成要调模型，「AT&T;」一直修不掉。"""
    body = ("<p>First paragraph 10 dollars about {name} and AT&amp;T.<br />Second line of it.</p>"
            "<p>Second paragraph 20 dollars.</p>")
    article = _article(conn, settings, "brk", body=body)
    monkeypatch.setattr(service, "chat_json", _model)
    assert service.translate_article(conn, article, data_dir=settings.data_dir).status == "translated"
    _break_entities(conn, settings, article)
    proof = conn.execute("SELECT provenance FROM article_translations WHERE article_id = %s",
                         (article,)).fetchone()["provenance"]
    assert any("<br />" in item["source"] for item in proof["segments"])
    monkeypatch.setattr(service, "chat_json", _no_model)
    found = resign.run(conn, settings, ids=[article], say=lambda _text: None)
    assert found["resigned"] == [article] and found["needs-model"] == []
    stored = conn.execute("SELECT body_html FROM article_translations WHERE article_id = %s",
                          (article,)).fetchone()["body_html"]
    assert "&T;" not in stored and "AT&amp;T" in stored


def test_resign_lists_articles_that_need_the_model_and_status_reports_them(conn, settings, monkeypatch):
    article = _article(conn, settings, "changed")
    monkeypatch.setattr(service, "chat_json", _model)
    service.translate_article(conn, article, data_dir=settings.data_dir)
    # 回执里有段被当成标签吞掉了字：不能复用，要调模型，重签不写。
    row = conn.execute("SELECT * FROM articles WHERE id = %s", (article,)).fetchone()
    source, _hash = service._render_original(conn, row, settings.data_dir)
    stored = conn.execute("SELECT body_html FROM article_translations WHERE article_id = %s",
                          (article,)).fetchone()["body_html"]
    swallowed = stored.replace("第二段", "第二段<cost holds and margin>", 1)
    conn.execute("UPDATE article_translations SET body_html = %s, provenance = %s WHERE article_id = %s",
                 (swallowed, json.dumps(receipt(source_manifest(source), swallowed)), article))
    conn.commit()
    monkeypatch.setattr(service, "chat_json", _no_model)
    monkeypatch.setattr(resign.Settings, "from_env", staticmethod(lambda: settings))
    monkeypatch.setattr(resign, "connect", lambda _settings: _Borrowed(conn))
    assert resign.main(["--no-repair"]) == 0
    status = read_status(settings.data_dir, resign.TASK)
    assert status["ok"] is False and status["needsModel"] == [article]
    assert any("中英对照重签失败" in line for line in notices(settings.data_dir, "Asia/Shanghai"))
    unchanged = conn.execute("SELECT body_html FROM article_translations WHERE article_id = %s",
                             (article,)).fetchone()["body_html"]
    assert unchanged == swallowed


def _swallow_second_paragraph(conn, settings, article):
    """回执里第二段被当成标签吞掉了字：这一段不能复用，要调模型。"""
    row = conn.execute("SELECT * FROM articles WHERE id = %s", (article,)).fetchone()
    source, _hash = service._render_original(conn, row, settings.data_dir)
    stored = conn.execute("SELECT body_html FROM article_translations WHERE article_id = %s",
                          (article,)).fetchone()["body_html"]
    swallowed = stored.replace("第二段", "第二段<cost holds and margin>", 1)
    conn.execute("UPDATE article_translations SET body_html = %s, provenance = %s WHERE article_id = %s",
                 (swallowed, json.dumps(receipt(source_manifest(source), swallowed)), article))
    conn.commit()


def test_resign_repairs_articles_that_miss_a_few_segments(conn, settings, monkeypatch):
    """Zhilin 12-22：要调模型才补得上、只差几段的，夜间当场补，不再挂着等人批。只问没法复用的那一段。"""
    article = _article(conn, settings, "repairable")
    monkeypatch.setattr(service, "chat_json", _model)
    service.translate_article(conn, article, data_dir=settings.data_dir)
    _swallow_second_paragraph(conn, settings, article)
    asked = []

    def model(**kwargs):
        asked.append(len(kwargs["user"]["segments"]))
        return _model(**kwargs)

    monkeypatch.setattr(service, "chat_json", model)
    monkeypatch.setattr(resign.Settings, "from_env", staticmethod(lambda: settings))
    monkeypatch.setattr(resign, "connect", lambda _settings: _Borrowed(conn))
    assert resign.main([]) == 0
    assert asked == [1]
    status = read_status(settings.data_dir, resign.TASK)
    assert status["ok"] is True and status["repaired"] == [article] and status["needsModel"] == []
    stored = conn.execute("SELECT body_html FROM article_translations WHERE article_id = %s",
                          (article,)).fetchone()["body_html"]
    assert "cost holds" not in stored and "第二段20美元" in stored
    conn.rollback()
    assert resign.why(conn, article, settings) == ""


def test_resign_leaves_big_gaps_and_refused_articles_to_people(conn, settings, monkeypatch):
    """差得多的、同一份原文已经拒过两次的不自动补，照旧报出来；补译出错记进尝试，下一晚不重付钱。"""
    article = _article(conn, settings, "held")
    monkeypatch.setattr(service, "chat_json", _model)
    service.translate_article(conn, article, data_dir=settings.data_dir)
    _swallow_second_paragraph(conn, settings, article)
    monkeypatch.setattr(service, "chat_json", _no_model)
    quiet = {"say": lambda _text: None}
    assert resign.run(conn, settings, ids=[article], repair_segments=0, **quiet)["needs-model"] == [article]
    assert resign.run(conn, settings, ids=[article], repair_limit=0, **quiet)["needs-model"] == [article]
    # 模型这一下出错：记成没补好、记一次尝试；再出错一次就拒满两次，以后不再自动补。
    first = resign.run(conn, settings, ids=[article], **quiet)
    assert first["repair-failed"] == [article] and first["needs-model"] == []
    service._record_attempt(conn, article, "rejected", "untranslated:shape",
                            conn.execute("SELECT content_hash FROM articles WHERE id = %s",
                                         (article,)).fetchone()["content_hash"])
    conn.commit()
    again = resign.run(conn, settings, ids=[article], **quiet)
    assert again["needs-model"] == [article] and again["repair-failed"] == []


# 林文丰飞书的长文常这样开头：一串文件链接，链接的字就是网址。前 400 字几乎全是字母，正文是中文。
LINKS = "\n\n".join(
    f"资料{index}：https://example.feishu.cn/file/AbCdEfGhIjKlMnOpQrStUvWx{index}?from=from_copylink"
    for index in range(6)
)
CHINESE = "\n\n".join(
    f"第{index}节，产品经理要懂用户，App 做得越简单越好，用完即走，好的产品让人感觉不到它的存在。"
    "需求不是调研出来的，是对人性的理解，功能要删到不能再删，留下真正有用的那一点。"
    for index in range(12)
)


# 第二篇用另一段正文：几乎一样的两篇会被认成同一篇的重复，只留主版本。
OTHER = "\n\n".join(
    f"第{index}条，零售的核心是效率，库存周转越快，现金流越好，规模越大议价越强，成本越低，价格越有优势。"
    "会员制把利润放在会员费上，商品只赚很薄的差价，顾客因此愿意每年续费，这个循环越转越快。"
    for index in range(12)
)


def _chinese_article(conn, settings, name, text=CHINESE):
    article = _article(conn, settings, name, language=None, body=f"{LINKS}\n\n{text}\n\n结尾 {name}。")
    body = conn.execute("SELECT body_text FROM articles WHERE id = %s", (article,)).fetchone()["body_text"]
    assert not service.is_chinese(body), "开头一串链接，按前 400 字判成英文（8326 就是这样）"
    return article


def _stored_translation(conn, article, zh_text):
    """存一份「译文」，连译文检索块，像以前把这篇当英文译过一遍那样。"""
    html = "".join(f"<p>{line}</p>" for line in zh_text.split("\n\n") if line.strip())
    conn.execute(
        "INSERT INTO article_translations"
        " (article_id, content_hash, title_zh, body_html, body_text, complete, segments)"
        " SELECT id, content_hash, title, %s, %s, true, 1 FROM articles WHERE id = %s",
        (html, zh_text, article),
    )
    service.replace_translation_chunks(conn, article)
    conn.execute(
        "INSERT INTO chunk_mechanism (article_id, ord, chunk_hash, score, prompt_version)"
        " SELECT article_id, ord, 'x', 1, 1 FROM article_chunks WHERE article_id = %s AND lang = 'zh'",
        (article,),
    )
    conn.commit()


def _zh_chunks(conn, article):
    return conn.execute("SELECT count(*) AS n FROM article_chunks WHERE article_id = %s AND lang = 'zh'",
                        (article,)).fetchone()["n"]


def test_translate_skips_chinese_article_that_starts_with_links_and_queue_stops_taking_it(conn, settings, monkeypatch):
    article = _chinese_article(conn, settings, "links-only")
    assert article in service.list_pending_english(conn, limit=50)
    monkeypatch.setattr(service, "chat_json", _no_model)
    result = service.translate_article(conn, article, data_dir=settings.data_dir)
    assert result.status == "skipped" and result.reason == "already Chinese"
    meta = conn.execute("SELECT raw_meta FROM articles WHERE id = %s", (article,)).fetchone()["raw_meta"]
    assert meta["language"] == "zh"
    assert article not in service.list_pending_english(conn, limit=50)
    assert article not in service.list_pending_english(conn, limit=50, include_deferred=True)


def test_resign_removes_translation_of_chinese_article(conn, settings, monkeypatch):
    """12-22，8326：中文文章当成英文译过，「译文」照抄原文。夜间删掉译文、译文块和它们的打分，记成中文。"""
    article = _chinese_article(conn, settings, "zhang")
    _stored_translation(conn, article, CHINESE)
    assert _zh_chunks(conn, article) > 0
    monkeypatch.setattr(service, "chat_json", _no_model)
    dry = resign.run(conn, settings, dry_run=True, say=lambda _text: None)
    assert dry["chinese"] == [article] and dry["removed"] == []
    assert conn.execute("SELECT 1 FROM article_translations WHERE article_id = %s", (article,)).fetchone()
    conn.rollback()
    monkeypatch.setattr(resign.Settings, "from_env", staticmethod(lambda: settings))
    monkeypatch.setattr(resign, "connect", lambda _settings: _Borrowed(conn))
    assert resign.main([]) == 0
    status = read_status(settings.data_dir, resign.TASK)
    assert status["ok"] is True and status["removed"] == [article]
    assert conn.execute("SELECT 1 FROM article_translations WHERE article_id = %s", (article,)).fetchone() is None
    assert _zh_chunks(conn, article) == 0
    left = conn.execute("SELECT count(*) AS n FROM chunk_mechanism WHERE article_id = %s AND ord >= 10000",
                        (article,)).fetchone()["n"]
    assert left == 0
    meta = conn.execute("SELECT raw_meta FROM articles WHERE id = %s", (article,)).fetchone()["raw_meta"]
    assert meta["language"] == "zh"
    assert article not in service.list_pending_english(conn, limit=50)
    conn.rollback()
    # 再跑一遍什么都不用做。
    again = resign.run(conn, settings, say=lambda _text: None)
    assert again["removed"] == [] and again["chinese"] == []


def test_resign_keeps_translations_it_cannot_judge(conn, settings, monkeypatch):
    """中英夹杂、英文占多数的帖（24036：贴一段英文再点评），译文是正当的，不碰；
    整篇中文、译文却不像照抄原文的，不删，报出来等人看。"""
    quote = " ".join(["Costco keeps prices low because membership fees pay the bills and inventory turns fast."] * 12)
    mixed = _article(conn, settings, "mixed", language=None, body=f"这段讲得好。\n\n{quote}")
    _stored_translation(conn, mixed, "这段讲得好。\n\n" + "开市客靠会员费赚钱，价格压得低，库存周转快。" * 12)
    rewritten = _chinese_article(conn, settings, "rewritten")
    _stored_translation(conn, rewritten, "这是一段完全不同的中文，讲的是另一件事，和原文一个字都对不上。" * 20)
    monkeypatch.setattr(service, "chat_json", _no_model)
    monkeypatch.setattr(resign.Settings, "from_env", staticmethod(lambda: settings))
    monkeypatch.setattr(resign, "connect", lambda _settings: _Borrowed(conn))
    assert resign.main([]) == 0
    status = read_status(settings.data_dir, resign.TASK)
    assert status["ok"] is False and status["chinese"] == [rewritten] and status["removed"] == []
    assert any("中文文章带着译文" in line for line in notices(settings.data_dir, "Asia/Shanghai"))
    for article in (mixed, rewritten):
        assert conn.execute("SELECT 1 FROM article_translations WHERE article_id = %s", (article,)).fetchone()
    # 人看过、要留译文的，标成英文就不再报。
    conn.execute("UPDATE articles SET raw_meta = raw_meta || '{\"language\": \"en\"}' WHERE id = %s", (rewritten,))
    conn.commit()
    assert resign.run(conn, settings, say=lambda _text: None)["chinese"] == []


def test_image_only_posts_stop_taking_queue_slots(conn, settings, monkeypatch):
    only_images = _article(conn, settings, "pictures", body="![](https://example.com/{name}.png)")
    text = _article(conn, settings, "words")
    assert set(service.list_pending_english(conn, limit=10)) >= {only_images, text}
    monkeypatch.setattr(service, "chat_json", _no_model)
    result = service.translate_article(conn, only_images, data_dir=settings.data_dir)
    assert result.status == "skipped" and result.reason == "no translatable text"
    pending = service.list_pending_english(conn, limit=10)
    assert only_images not in pending and text in pending
    assert service.list_pending_english(conn, limit=10, include_deferred=True) == pending
    # 再跑一次不重复记。
    service.translate_article(conn, only_images, data_dir=settings.data_dir)
    n = conn.execute("SELECT count(*) AS n FROM translation_attempts WHERE article_id = %s AND status = 'no-text'",
                     (only_images,)).fetchone()["n"]
    assert n == 1


def test_boilerplate_image_comparison_runs_read_only(conn, settings):
    """审核 C7 的只读对照在真库上跑得通：没有重复图时什么都不列。"""
    from researchlib.boilerplate_images import compare

    _article(conn, settings, "plain")
    assert compare(conn, "stratechery") == []


def test_resign_removes_at_most_the_nightly_limit(conn, settings, monkeypatch):
    """一晚最多删 remove_limit 篇：判法出了岔子也只错这么多，多的报出来，下一晚接着删。"""
    first = _chinese_article(conn, settings, "first")
    second = _chinese_article(conn, settings, "second", OTHER)
    _stored_translation(conn, first, CHINESE)
    _stored_translation(conn, second, OTHER)
    monkeypatch.setattr(service, "chat_json", _no_model)
    found = resign.run(conn, settings, remove_limit=1, say=lambda _text: None)
    assert found["removed"] == [first] and found["chinese"] == [second]
    assert resign.run(conn, settings, remove_limit=1, say=lambda _text: None)["removed"] == [second]


def test_resign_leaves_disabled_sources_alone(conn, settings, monkeypatch):
    """停用的来源（林文丰飞书 12-22 停用）网站不显示、译制也跳过：重签不看、不报，误译也不删，库里的行留着。"""
    chinese = _chinese_article(conn, settings, "paused-zh")
    _stored_translation(conn, chinese, CHINESE)
    english = _article(conn, settings, "paused-en")
    monkeypatch.setattr(service, "chat_json", _model)
    service.translate_article(conn, english, data_dir=settings.data_dir)
    _swallow_second_paragraph(conn, settings, english)
    conn.execute("UPDATE sources SET enabled = false WHERE id = 'stratechery'")
    conn.commit()
    monkeypatch.setattr(service, "chat_json", _no_model)
    monkeypatch.setattr(resign.Settings, "from_env", staticmethod(lambda: settings))
    monkeypatch.setattr(resign, "connect", lambda _settings: _Borrowed(conn))
    assert resign.main([]) == 0
    status = read_status(settings.data_dir, resign.TASK)
    assert status["ok"] is True
    assert status["removed"] == [] and status["chinese"] == [] and status["needsModel"] == []
    assert conn.execute("SELECT 1 FROM article_translations WHERE article_id = %s", (chinese,)).fetchone()
    assert _zh_chunks(conn, chinese) > 0
    conn.rollback()
    assert resign.run(conn, settings, say=lambda _text: None)["checked"] == 0
    # 点名看也一样：译制交回 source disabled，跳过、不报、不花钱。
    named = resign.run(conn, settings, ids=[english], say=lambda _text: None)
    assert named["needs-model"] == [] and named["repair-failed"] == [] and named["repaired"] == []
