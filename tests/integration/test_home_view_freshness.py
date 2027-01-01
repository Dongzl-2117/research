import re
from datetime import UTC, datetime

from fastapi.testclient import TestClient

from researchlib.views import PROMPT_VERSION
from researchlib.web.app import create_app


def _article(conn, key, views, *, now=("body-1", "ocr-1")):
    """一篇文章和它对几家公司的判断。判断都按 body-1、ocr-1 抽的，now 是文章现在的版本。"""
    article = conn.execute(
        """INSERT INTO articles (source_id, external_id, title, published_at, body_md, body_text,
                                 content_hash, ocr_hash)
           VALUES ('fangwei-mp', %s, '经营情况', %s, '当期销量', '当期销量', %s, %s) RETURNING id""",
        (key, datetime(2025, 3, 1, tzinfo=UTC), *now),
    ).fetchone()["id"]
    for company, stance in views:
        conn.execute(
            """INSERT INTO company_views (article_id, company_id, content_hash, ocr_hash,
                                          prompt_version, stance, judgment)
               VALUES (%s, %s, 'body-1', 'ocr-1', %s, %s, '销量仍在变化')""",
            (article, company, PROMPT_VERSION, stance),
        )
    return article


def _stances(html, article):
    card = next(part for part in html.split('<article class="item-card">') if f'href="/articles/{article}"' in part)
    return re.findall(r'href="/companies/(\d+)"[^>]*>[^<]*<span class="tag-stance stance-(\w+)"', card)


def test_home_cards_mark_only_current_stances(conn, settings):
    companies = [row["id"] for row in conn.execute("SELECT id FROM companies ORDER BY id LIMIT 10")]
    first, second = companies[:2]
    both = _article(conn, "both", [(first, "positive"), (second, "negative")])
    stale = [
        _article(conn, f"stale-{at}", [(first, "negative")], now=now)
        for at, now in enumerate([("body-2", "ocr-1"), ("body-1", "ocr-2"), ("body-1", "")])
    ]
    roundup = _article(conn, "roundup", [(company, "mixed") for company in companies])
    conn.commit()

    with TestClient(create_app(settings)) as client:
        html = client.get("/").text
    assert sorted(_stances(html, both)) == sorted([(str(first), "positive"), (str(second), "negative")])
    # 正文或识图改过、还没重抽的旧判断不上卡片。
    assert all(_stances(html, article) == [] for article in stale)
    # 一篇点评十家的，卡片上只列八家。
    assert len(_stances(html, roundup)) == 8
