"""导读是替读者省时间的：不到原文一半长才摆。"""

from researchlib.web.routes import _shown_digest

SUMMARY = "样" * 60
POINTS = ["本" * 20, "咖" * 20, "啡" * 20]


def _digest(reading, pictured=0, summary=SUMMARY, points=POINTS):
    return {"summary": summary, "points": points, "reading": reading, "pictured": pictured}


def test_a_post_shorter_than_twice_the_summary_speaks_for_itself():
    assert _shown_digest(_digest(reading=119), limit=6) == ("", [])
    assert _shown_digest(_digest(reading=0), limit=6) == ("", [])
    assert _shown_digest(None, limit=6) == ("", [])


def test_a_middling_post_gets_only_the_summary():
    assert _shown_digest(_digest(reading=120), limit=6) == (SUMMARY, [])
    assert _shown_digest(_digest(reading=239), limit=6) == (SUMMARY, [])


def test_a_long_article_gets_the_points_too():
    assert _shown_digest(_digest(reading=240), limit=6) == (SUMMARY, POINTS)
    # 卡片只摆两条，算的也是两条。
    assert _shown_digest(_digest(reading=200), limit=2) == (SUMMARY, POINTS[:2])


def test_words_in_a_picture_count_twice():
    """一句话配一张满是字的图：图在手机上要点开放大了看，导读替读者省的时间更多。"""
    assert _shown_digest(_digest(reading=20, pictured=50), limit=6) == (SUMMARY, [])
    assert _shown_digest(_digest(reading=20, pictured=110), limit=6) == (SUMMARY, POINTS)
