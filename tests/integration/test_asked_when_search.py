"""问题里写了日子的（「王小明昨天说了什么」），搜索页只在那几天里找，时间那一栏照着填好。"""

from dataclasses import asdict, replace
from datetime import UTC, date, datetime
from html import unescape
from re import findall, search, sub

import pytest
import yaml
from fastapi.testclient import TestClient

from researchlib import ask_forms, ask_gather
from researchlib.ingest.model import ParsedDoc
from researchlib.ingest.store import store_documents
from researchlib.sources import Source, sync_sources
from researchlib.web import ask_pages, search_pages
from researchlib.web.app import create_app
from researchlib.web.queries import Scope

# 星期四
TODAY = date(2026, 1, 22)
ARTICLES = [
    ("a", "old", 5, "旧札记", "昨天去看了一家门店。这个月生意一般，回购的事等上周的数字出来再说。"),
    ("a", "store", 14, "门店札记", "门店开在城郊，租金便宜，省下来的钱让给会员，会员才肯年年续费。"),
    ("a", "stock", 21, "库存札记", "库存周转快，占用的钱就少，同样的本钱一年能多赚几轮。"),
    ("b", "road", 21, "运费札记", "运费占得多的货，仓库离客人越近越划算，所以先开城里的仓。"),
    ("b", "card", 15, "会员卡札记", "会员卡卖得出去，是因为门店里的货确实便宜，不是因为卡好看。"),
]


@pytest.fixture
def client(conn, settings, tmp_path, monkeypatch):
    sources = [Source("days-a", "甲札记", "王小明", "markdown", True, timeline=True),
               Source("days-b", "乙札记", "李小红", "markdown", True, timeline=True)]
    path = tmp_path / "days-sources.yaml"
    path.write_text(yaml.safe_dump({"sources": [asdict(one) for one in sources]}, allow_unicode=True))
    sync_sources(conn, sources)
    for which, key, day, title, body in ARTICLES:
        source = sources["ab".index(which)]
        store_documents(conn, source=source, docs=[ParsedDoc(
            key, title, datetime(2026, 1, day, 4, tzinfo=UTC), body, {"format": "markdown"}, [],
        )], data_dir=settings.data_dir, archive_files=1, images_in_archive=0, errors=[])
    conn.commit()
    monkeypatch.setattr(search_pages, "today_here", lambda settings: TODAY)
    with TestClient(create_app(replace(settings, sources_path=path))) as client:
        yield client


def _titles(page: str) -> list[str]:
    """列出来的是哪几篇，按先后。"""
    names = {title for *_rest, title, _body in ARTICLES}
    listed = sub(r"</?mark[^>]*>", "", page.split('class="count"')[-1])
    return list(dict.fromkeys(name for name in findall(r"[\u4e00-\u9fff]+札记", listed) if name in names))


def _picked(page: str) -> str:
    """时间那一栏选着哪一项。"""
    return search(r'<select name="when".*?<option value="[^"]*" selected>([^<]*)</option>', page)[1]


def test_what_was_written_yesterday_is_listed(client):
    page = client.get("/search", params={"q": "昨天讲了什么"}).text
    # 以前拿「昨天」两个字去搜，出来的是写着「昨天」的旧文章。
    assert set(_titles(page)) == {"库存札记", "运费札记"} and "2 篇</span>" in page
    assert _picked(page) == "2026-01-21" and 'name="said" value="2026-01-21..2026-01-21"' in page
    assert 'href="/days/2026-01-21">1 月 21 日汇总</a>' in page
    # 两个日期框收着：选「自己选日期」才打开。
    assert '<div class="dates" hidden>' in page and '<option value="pick">自定义日期</option>' in page
    one = client.get("/search", params={"q": "王小明昨天说了什么"}).text
    assert _titles(one) == ["库存札记"] and 'href="/days/2026-01-21?author=' in one
    week = client.get("/search", params={"q": "上周写了哪些文章"}).text
    assert _titles(week) == ["会员卡札记", "门店札记"] and _picked(week) == "2026-01-12 至 2026-01-18"
    assert "/days/" not in week
    # 只问最近的，不圈日子，从新到旧。
    latest = client.get("/search", params={"q": "最近讲了什么"}).text
    assert len(_titles(latest)) == 5 and _titles(latest)[-1] == "旧札记" and _picked(latest) == "不限时间"


def test_a_question_with_days_looks_only_there(client):
    page = client.get("/search", params={"q": "上周怎么说门店的"}).text
    assert set(_titles(page)) == {"门店札记", "会员卡札记"} and _picked(page) == "2026-01-12 至 2026-01-18"
    assert "段原文" in page
    # 读者在那一栏改成不限时间的，照他选的；「上周」两个字照样不拿去搜。
    said = {"said": "2026-01-12..2026-01-18"}
    free = client.get("/search", params={"q": "上周怎么说门店的", "when": "", **said}).text
    assert "旧札记" in _titles(free) and _picked(free) == "不限时间" and 'name="said"' not in free
    chosen = client.get("/search", params={"q": "上周怎么说门店的", "from": "2026-01-01", "to": "2026-01-10", **said})
    assert _titles(chosen.text) == ["旧札记"] and _picked(chosen.text) == "2026-01-01 至 2026-01-10"
    # 换了一句话问，那一栏还是从上一句读来的：跟着新的一句走。
    fresh = {"when": "2026-01-12..2026-01-18", **said}
    assert _picked(client.get("/search", params={"q": "门店", **fresh}).text) == "不限时间"
    assert _picked(client.get("/search", params={"q": "昨天讲了什么", **fresh}).text) == "2026-01-21"
    # 别的页面点过来，带着日期的，照带来的。
    carried = client.get("/search", params={"q": "昨天讲了什么", "from": "2026-01-15", "to": "2026-01-15"}).text
    assert _titles(carried) == ["会员卡札记"]


def test_asking_the_ai_reads_only_those_days(client, monkeypatch):
    """直接在问 AI 那一页写「上周」，和从搜索页带过来一样，只读那几天的。"""
    asked = []
    monkeypatch.setattr(ask_pages, "start", lambda _conn, _settings, _question, scope, _sources, **_more: (
        asked.append((str(scope.date_from or ""), str(scope.date_to or ""))) or {"id": None, "error": "问满了"}))
    for more in ({}, {"when": "2026-01-12..2026-01-18", "said": "2026-01-12..2026-01-18"}, {"when": "2026-01-21.."}):
        client.post("/ask", data={"q": "上周怎么说门店的", **more})
    assert asked == [("2026-01-12", "2026-01-18")] * 2 + [("2026-01-21", "")]


def test_nothing_in_those_days_looks_at_other_times(client, monkeypatch):
    page = client.get("/search", params={"q": "王小明昨天怎么说门店的"}).text
    assert "王小明 2026-01-21 没有提到该主题的内容，以下为其他时间的结果" in page and "门店札记" in _titles(page)
    assert _picked(page) == "不限时间" and 'name="said"' not in page
    # 时间没有圈着了，不叫读者换成全库；按文章看的一样。
    assert "搜索全库" not in page
    cards = client.get("/search", params={"q": "王小明昨天怎么说门店的", "view": "article"}).text
    assert "没有提到该主题的内容" in cards and "门店札记" in _titles(cards)
    none = client.get("/search", params={"q": "今天讲了什么"}).text
    assert "2026-01-22 没有文章，以下为最近的文章" in none and len(_titles(none)) == 5
    assert 'action="/ask"' not in none
    # 翻到第二页照样不限时间，不会又去找今天的。
    monkeypatch.setattr(search_pages, "PAGE_SIZE", 2)
    first = client.get("/search", params={"q": "今天讲了什么"}).text
    second = client.get(unescape(search(r'href="(/search[^"]*page=2)"', first)[1])).text
    assert _titles(second) == ["会员卡札记", "门店札记"] and "没有文章" not in second


def test_asking_the_ai_about_one_day_is_the_form_of_that_day(conn, client):
    from researchlib.web.routes import active_sources

    class _Request:
        app = client.app

    sources = active_sources(_Request, conn)
    ids = [source.id for source in sources]
    that_day = Scope(source_ids=ids, date_from=date(2026, 1, 21), date_to=date(2026, 1, 21))
    form = ask_gather.recognise(conn, "昨天讲了什么", that_day, sources)
    assert form["id"] == "day" and ask_forms.day(form) == date(2026, 1, 21)
    for question, scope in [("王小明昨天说了什么", that_day), ("昨天讲了什么", Scope(source_ids=ids))]:
        assert ask_gather.recognise(conn, question, scope, sources)["id"] == "free"
    # 交给 AI 读的，日子两个字也不拿去找。
    free = ask_gather.recognise(conn, "王小明昨天说了什么", that_day, sources)
    found = ask_gather.gather(conn, free, that_day, sources, purpose="deep")
    assert {passage.title for passage in found.passages} == {"库存札记"}
