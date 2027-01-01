"""「方伟最近买了什么」「段永平的持仓」：搜索页先列这个人自己说买卖的那几段，新的在前（deeds、retrieval._own_trades）。"""

import re
from datetime import UTC, datetime
from html import unescape

import pytest
from fastapi.testclient import TestClient

from researchlib import ask_gather, rerank
from researchlib.ingest.model import ParsedDoc
from researchlib.ingest.store import store_documents
from researchlib.sources import load_sources
from researchlib.web.app import create_app
from researchlib.web.queries import Scope

ARTICLES = [
    ("fangwei-mp", "oil", 20, "天冷", "我最近买了一瓶正骨水，买了以后擦了两天，脚就不疼了，早知道早点买。"),
    ("fangwei-mp", "pdd", 12, "聊聊电商", "便宜的东西总有人要。\n\n我上周又加仓了拼多多，跌的时候没人愿意聊它。"),
    ("fangwei-mp", "moutai", 8, "一瓶酒", "我 1400 块的时候买了一手贵州茅台，图个开心。"),
    ("fangwei-mp", "held", 15, "睡得着", "腾讯是我的第一大仓位，跌了也睡得着。"),
    ("fangwei-mp", "about", 18, "听来的", "朋友买了泡泡玛特，问我最近买了什么，我说年轻人喜欢买什么我不懂。"),
    ("fangwei-mp", "duan", 10, "他在做什么", "前几天看到阿段加仓了贵州茅台，还把神华卖了。"),
    ("fangwei-mp", "speaker", 19, "买了个音箱", "我买了小米的音箱，小米的音箱比我想的好，小米的手机我也买过两台。"),
    ("fangwei-mp", "refused", 6, "看得懂和买得下", "我虽然看得懂小米，但我并不持有小米，它还没好到让我愿意付这个价。"),
    ("latepost", "other", 22, "饮料", "段永平最近买了两箱可乐，说喝着开心，问他买了什么牌子，他笑笑。"),
]


@pytest.fixture()
def search(conn, settings):
    """打开搜索页，按先后给出列的是哪几篇（ARTICLES 里的第二栏）；整页的字留在 search.page。"""
    sources = {source.id: source for source in load_sources(settings.sources_path)}
    for source, key, day, title, body in ARTICLES:
        store_documents(conn, source=sources[source], docs=[ParsedDoc(
            key, title, datetime(2026, 1, day, 4, tzinfo=UTC), body, {"format": "markdown"}, [],
        )], data_dir=settings.data_dir, archive_files=1, images_in_archive=0, errors=[])
    conn.commit()
    keys = {row["id"]: row["external_id"] for row in conn.execute("SELECT id, external_id FROM articles")}
    with TestClient(create_app(settings)) as client:
        rerank.use_scorer(None)

        def opened(question: str, **more) -> list[str]:
            page = client.get("/search", params={"q": question, **more})
            assert page.status_code == 200
            opened.page = re.sub(r"</?mark[^>]*>", "", unescape(page.text))
            shown = re.findall(r'<li class="said[^"]*">.*?href="/articles/(\d+)\?', page.text, flags=re.S)
            cards = re.findall(r'<h3 class="item-title"><a href="/articles/(\d+)', page.text)
            return [keys[int(one)] for one in shown or cards]

        yield opened


def test_what_he_bought_is_listed_from_his_own_words(search):
    listed = search("方伟最近买了什么")
    # 以前头一条是买正骨水。先是说买了哪家的，新的在前，再是说拿着哪家的；别的照旧排在后面。
    assert listed[:3] == ["pdd", "moutai", "held"] and "oil" in listed[3:]
    assert "优先显示方伟买入、持有的 3 段，最新在前" in search.page
    assert search("方伟的持仓")[:3] == ["held", "pdd", "moutai"]
    assert "优先显示方伟持有、买入的 3 段，最新在前" in search.page
    assert search("方伟什么时候买的茅台")[0] == "moutai"
    assert "优先显示提到方伟是否买入贵州茅台的 1 段，含日期的在前" in search.page
    # 选了作者，不写是谁的，问的就是他。
    assert search("最近买了什么", author="方伟")[:3] == ["pdd", "moutai", "held"]


def test_saying_he_did_not_buy_that_company_is_the_answer(search):
    # 以前头一条是他买音箱。
    assert search("方伟有没有买小米")[0] == "refused"
    assert "优先显示提到方伟是否买入小米的 1 段，最新在前" in search.page
    assert search("方伟为什么不买小米")[0] == "refused" and "优先显示提到方伟未买入小米的 1 段" in search.page
    assert search("方伟为什么不买小米", view="article")[0] == "refused" and "未买入小米的 1 篇" in search.page
    # 没有这样的话，照旧。
    search("方伟为什么不买拼多多")
    assert "优先显示" not in search.page


def test_a_person_written_about_is_found_by_any_of_his_names(search):
    assert search("段永平最近买了什么")[0] == "duan" and "优先显示段永平买入、持有的 1 段" in search.page
    assert search("段永平卖了什么")[0] == "duan" and "优先显示段永平卖出的 1 段" in search.page


def test_other_questions_are_listed_as_before(search):
    for question in ("方伟为什么加仓拼多多", "方伟怎么看拼多多", "最近买了什么"):
        search(question)
        assert "优先显示" not in search.page, question


def test_the_article_cards_begin_with_them_too(search):
    assert search("方伟最近买了什么", view="article")[:3] == ["pdd", "moutai", "held"]
    assert "优先显示方伟买入、持有的 3 篇，最新在前" in search.page
    # 卡片上摘的是他说买卖的那一句。
    assert "我上周又加仓了拼多多" in search.page and "我 1400 块的时候买了一手贵州茅台" in search.page
    assert search("最近买了什么", view="article", author="方伟")[0] == "pdd"


def test_the_model_does_not_move_them(search):
    class Reader:
        read: list[str] = []

        def __call__(self, _question, passages, _within=None):
            self.read.extend(passages)
            return lambda: [9.0 if "正骨水" in text else 0.0 for text in passages]

    rerank.use_scorer(Reader())
    for view in ("", "article"):
        assert search("方伟最近买了什么", view=view)[:4] == ["pdd", "moutai", "held", "oil"]
    assert not any("拼多多" in text for text in Reader.read)


def test_the_ai_reads_them_first(search, conn, settings):
    sources = load_sources(settings.sources_path)
    scope = Scope(source_ids=[source.id for source in sources])
    form = ask_gather.recognise(conn, "方伟最近买了什么", scope, sources)
    found = ask_gather.gather(conn, form, scope, sources, purpose="deep")
    assert [passage.title for passage in found.passages[:3]] == ["聊聊电商", "一瓶酒", "睡得着"]
