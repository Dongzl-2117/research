"""作者页上「问 AI」按钮带着什么去问库页。"""

from datetime import datetime, timedelta
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

from researchlib.web import article_ask

ZONE = "Asia/Shanghai"


def _asked(button):
    return {key: values[0] for key, values in parse_qs(urlsplit(button["href"]).query).items()}


def test_an_author_still_writing_is_asked_about_the_last_three_months():
    now = datetime.now(ZoneInfo(ZONE))
    button = article_ask.of_author("方伟", "fangwei-mp", now - timedelta(days=3), ZONE)
    since = str(now.date() - timedelta(days=article_ask.RECENT_DAYS))
    assert button["text"] == "问 AI：最近三个月的主要判断"
    assert _asked(button) == {"author": "方伟", "source": "fangwei-mp", "from": since, "q": article_ask.RECENT}


def test_an_author_who_stopped_is_only_picked_not_asked_about_recent_months():
    now = datetime.now(ZoneInfo(ZONE))
    for last in (now - timedelta(days=60), None):
        button = article_ask.of_author("孤独进化体", "", last, ZONE)
        assert button["text"] == "问 AI" and _asked(button) == {"author": "孤独进化体"}
