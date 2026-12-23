"""作者页上那个按钮请 AI 挑什么。"""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from researchlib.web import article_ask

ZONE = "Asia/Shanghai"


def test_an_author_still_writing_is_asked_about_the_last_three_months():
    now = datetime.now(ZoneInfo(ZONE))
    button = article_ask.of_author("方伟", "fangwei-mp", now - timedelta(days=3), ZONE)
    since = str(now.date() - timedelta(days=article_ask.RECENT_DAYS))
    assert button["text"] == "让 AI 挑出最近三个月的主要判断"
    assert button["fields"] == {"author": "方伟", "source": "fangwei-mp", "from": since, "q": article_ask.RECENT}
    assert "source" not in article_ask.of_author("方伟", "", now, ZONE)["fields"]


def test_an_author_who_stopped_has_no_recent_months_to_ask_about():
    """旁边的框就能搜这位作者，不再另摆一个去处一样的按钮。"""
    now = datetime.now(ZoneInfo(ZONE))
    for last in (now - timedelta(days=60), None):
        assert article_ask.of_author("孤独进化体", "", last, ZONE) is None
