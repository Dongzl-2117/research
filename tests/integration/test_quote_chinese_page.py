"""公司页上作者的英文原话配中文：从译文回执里配好存着，判断和概览两页都是中文在上、英文小字在下。句子都是编的。"""

import json

from fastapi.testclient import TestClient

from researchlib import quote_chinese as qc
from researchlib import theses as theses_mod
from researchlib import views as views_mod
from researchlib.config import Settings
from researchlib.web.app import create_app

FEWER = "Fewer items mean larger orders, and larger orders mean lower prices."
RIVAL = "Its rival sells forty thousand."
NOBODY = "Nobody else runs a store this way."
BODY = f"The store sells four thousand items. {RIVAL} {FEWER} {NOBODY}"
SOURCE = f"<p>{BODY}</p>"
TARGET = "<p>这家店只卖四千种商品。对手卖四万种。品种少，每一样的订单就大，进价就低。别人都不这么开店。</p>"


def _english_article(conn, number: int, *, translated: bool = True) -> int:
    article = conn.execute(
        "INSERT INTO articles (source_id, external_id, content_hash, title, published_at, body_md, body_text)"
        " VALUES ('stratechery', %s, %s, %s, %s, %s, %s) RETURNING id",
        (f"quote-{number}", f"hash-{number}", f"Fewer Items {number}", f"2026-03-0{number} 12:00+08", BODY, BODY),
    ).fetchone()["id"]
    conn.execute("INSERT INTO article_chunks (article_id, ord, body) VALUES (%s, 0, %s)", (article, BODY))
    if translated:
        _translate(conn, article, TARGET)
    return article


def _translate(conn, article: int, target: str) -> None:
    conn.execute(
        "INSERT INTO article_translations (article_id, content_hash, body_html, body_text, complete, provenance)"
        " VALUES (%s, 'hash', %s, '', true, %s) ON CONFLICT (article_id) DO UPDATE SET"
        " provenance = EXCLUDED.provenance, updated_at = clock_timestamp()",
        (article, target, json.dumps({"segments": [{"source": SOURCE, "target": target}]})),
    )


def _view(conn, article: int, company: int, judgment: str, quote: str, angles=()) -> None:
    conn.execute(
        "INSERT INTO company_views (article_id, company_id, content_hash, prompt_version, judgment, stance, quote,"
        " chunk_ord, angles) SELECT id, %s, content_hash, %s, %s, 'positive', %s, 0, %s FROM articles WHERE id = %s",
        (company, views_mod.PROMPT_VERSION, judgment, quote, json.dumps(list(angles)), article),
    )


def test_english_quotes_get_the_chinese_sentence_above_them(conn, settings: Settings):
    company = conn.execute("SELECT id FROM companies WHERE name_zh = '腾讯'").fetchone()["id"]
    first, second, bare = (_english_article(conn, 1), _english_article(conn, 2),
                           _english_article(conn, 3, translated=False))
    # 存着的原话多了个空格，页面上按文章里的写法摆，照样认得出是同一句。
    angle = {"judgment": "腾讯的对手品种多十倍", "quote": RIVAL.replace("sells", "sells "), "stance": "neutral"}
    _view(conn, first, company, "腾讯靠品种少压低进价", FEWER, [angle])
    _view(conn, second, company, "腾讯的品种少，进价就低", "The store sells four thousand items.")
    _view(conn, bare, company, "没有第二家店像腾讯这样靠品种少压进价", NOBODY)
    thesis = {"title": "腾讯靠品种少压低进价", "judgment": "腾讯的品种少，进价就低", "mechanism": "品种少，订单就大",
              "for": [first, second, bare], "against": [], "mixed": []}
    conn.execute(
        "INSERT INTO company_theses (company_id, views_hash, prompt_version, theses) VALUES (%s, 'x', %s, %s)",
        (company, theses_mod.PROMPT_VERSION, json.dumps([thesis])),
    )
    conn.commit()

    # 没有译文的那一篇不算在内。
    assert qc.refresh(conn) == (3, 3)
    assert qc.refresh(conn) == (0, 0)

    with TestClient(create_app(settings)) as client:
        page = client.get(f"/companies/{company}", params={"tab": "views"}).text
        assert f'品种少，每一样的订单就大，进价就低。<small class="said-en" lang="en">{FEWER}</small>' in page
        assert f'对手卖四万种。<small class="said-en" lang="en">{RIVAL}</small>' in page
        # 没有译文的照旧只有英文。
        assert f">{NOBODY}</a>" in page
        # 论点是中文写的，英文原话照它的中文对上：中文、出处、英文小字。没有中文的对不上，不摆。
        overview = client.get(f"/companies/{company}").text
        evidence = overview.split('class="argue-evidence"', 1)[1].split("</ul>", 1)[0]
        assert evidence.index("进价就低。") < evidence.index("argue-from") < evidence.index(f'lang="en">{FEWER}')
        assert NOBODY not in evidence
        saved = client.get(f"/api/v1/companies/{company}/views").json()
        assert [view.get("quote_zh", "") for view in saved["views"]] == ["", "这家店只卖四千种商品。",
                                                                         "品种少，每一样的订单就大，进价就低。"]
        assert saved["theses"][0]["evidence_zh"][0] == "品种少，每一样的订单就大，进价就低。"

    # 译文后来换过的重对一遍。
    _translate(conn, first, TARGET.replace("品种少，每一样的订单就大，进价就低。", "东西少，单子就大，价钱就低。"))
    conn.commit()
    assert qc.refresh(conn) == (2, 2)
    stored = {row["chinese"] for row in conn.execute("SELECT chinese FROM quote_chinese").fetchall()}
    assert "东西少，单子就大，价钱就低。" in stored


def test_a_quote_that_is_not_in_the_translated_text_is_not_tried_every_night(conn, settings: Settings):
    company = conn.execute("SELECT id FROM companies WHERE name_zh = '腾讯'").fetchone()["id"]
    article = _english_article(conn, 1)
    _view(conn, article, company, "腾讯的货架很长", "The shelves are long and full of sofas.")
    conn.commit()
    assert qc.refresh(conn) == (1, 0)
    assert qc.refresh(conn) == (0, 0)
    views = [{"article_id": article, "quote": "The shelves are long and full of sofas.", "angles": []}]
    qc.pair(conn, views)
    assert "quote_zh" not in views[0]


def test_what_the_author_quotes_from_others_says_where_it_comes_from(conn, settings: Settings):
    """他整段引来的，页面上写引自哪里；引自己以前写过的，还是他的话。"""
    company = conn.execute("SELECT id FROM companies WHERE name_zh = '腾讯'").fetchone()["id"]
    older, news, bare = (_english_article(conn, 1), _english_article(conn, 2),
                         _english_article(conn, 3, translated=False))
    quoting = f"From the [Morning Shelf](https://morning-shelf.com/a):\n\n> {RIVAL}\n\nAlso relevant:\n\n> {FEWER}\n"
    conn.execute("UPDATE articles SET body_md = %s WHERE id = %s", (quoting, news))
    # 品种少的那一句，他以前的文章里自己写过。
    for article, own in ((older, FEWER), (bare, NOBODY)):
        conn.execute("UPDATE articles SET body_md = %s, body_text = %s WHERE id = %s", (own, own, article))
    _view(conn, older, company, "腾讯的品种少，进价就低", FEWER)
    _view(conn, news, company, "腾讯的对手品种多十倍", RIVAL,
          [{"judgment": "腾讯的品种少，进价就低", "quote": FEWER, "stance": "neutral"}])
    _view(conn, bare, company, "没有第二家店像腾讯这样靠品种少压进价", NOBODY)
    thesis = {"title": "腾讯的对手品种多十倍", "judgment": "腾讯的对手卖四万种",
              "mechanism": "品种少，每一样的订单就大，进价就低",
              "for": [news, older, bare], "against": [], "mixed": []}
    conn.execute(
        "INSERT INTO company_theses (company_id, views_hash, prompt_version, theses) VALUES (%s, 'x', %s, %s)",
        (company, theses_mod.PROMPT_VERSION, json.dumps([thesis])),
    )
    conn.commit()
    assert qc.refresh(conn) == (3, 3)
    with TestClient(create_app(settings)) as client:
        page = client.get(f"/companies/{company}", params={"tab": "views"}).text
        assert f'lang="en">{RIVAL}</small><small class="said-from">文中引自 Morning Shelf</small>' in page
        assert page.count("said-from") == 1
        saved = client.get(f"/api/v1/companies/{company}/views").json()
        assert [view.get("quote_from", "") for view in saved["views"]] == ["", "文中引自 Morning Shelf", ""]
        # 论点底下，他自己说的在前，引来的在后。
        argued = saved["theses"][0]
        assert argued["evidence_from"] == ["", "文中引自 Morning Shelf"] and RIVAL in argued["evidence"][1]
        overview = client.get(f"/companies/{company}").text
        assert "</a> · 文中引自 Morning Shelf</span>" in overview


def test_words_in_a_picture_say_who_said_them(conn, settings: Settings):
    """帖子里贴的图：别人说的写明是谁，书页、文章写「图片里的字」；他自己在聊天里说的，还是他的话。"""
    company = conn.execute("SELECT id FROM companies WHERE name_zh = '腾讯'").fetchone()["id"]
    source, owner = conn.execute(
        "SELECT id, author FROM sources WHERE id = 'fangwei-zsxq'").fetchone().values()
    theirs, page, his = "我决定把腾讯全部卖掉，换成对面那家", "腾讯的进价比同行低一成", "腾讯的品种少，订单就大"
    body = "这个人多半还是亏钱的路子"
    article = conn.execute(
        "INSERT INTO articles (source_id, external_id, content_hash, title, published_at, body_md, body_text)"
        " VALUES (%s, 'pictured', 'pictured', '随手记', '2026-03-04 12:00+08', %s, %s) RETURNING id",
        (source, body, body),
    ).fetchone()["id"]
    blocks = [{"type": "message", "speaker": "王小明", "text": theirs},
              {"type": "message", "speaker": owner, "text": his}, {"type": "text", "text": page}]
    conn.execute(
        "INSERT INTO article_images (article_id, source_id, original_ref, storage_path, content_hash)"
        " VALUES (%s, %s, 'a.png', 'a.png', 'picture-1')", (article, source))
    conn.execute(
        "INSERT INTO image_texts (content_hash, engine, text, units) VALUES ('picture-1', 'test', '', %s)",
        (json.dumps({"kind": "chat", "blocks": blocks}),))
    conn.execute(
        "INSERT INTO article_chunks (article_id, ord, body, lang) VALUES (%s, 0, %s, ''), (%s, 20000, %s, 'ocr')",
        (article, body, article, f"王小明：{theirs}\n方伟：{his}\n{page}"))
    _view(conn, article, company, "图里的王小明说他卖掉了腾讯", theirs,
          [{"judgment": "腾讯进价低", "quote": page, "stance": "positive"},
           {"judgment": "腾讯靠品种少拿到大订单", "quote": his, "stance": "positive"},
           {"judgment": "这种做法多半亏钱", "quote": body, "stance": "negative"}])
    conn.execute("UPDATE company_views SET chunk_ord = 20000 WHERE article_id = %s", (article,))
    conn.commit()

    assert qc.refresh(conn) == (3, 0)
    assert qc.refresh(conn) == (0, 0)
    with TestClient(create_app(settings)) as client:
        page_text = client.get(f"/companies/{company}", params={"tab": "views"}).text
        assert f'{theirs}<small class="said-from">图片里「王小明」说的</small>' in page_text
        assert f'{page}<small class="said-from">图片里的字</small>' in page_text
        assert page_text.count("said-from") == 2
        view = client.get(f"/api/v1/companies/{company}/views").json()["views"][0]
        assert view["quote_from"] == "图片里「王小明」说的"
        assert [angle.get("quote_from", "") for angle in view["angles"]] == ["图片里的字", "", ""]
