"""搜索页最后一步：小模型把问题和每条先摆的几句放在一起读过，在这一页里再排一遍。真实数据库、合成资料、假的小模型。"""

import re
from datetime import UTC, datetime, timedelta
from html import unescape
from itertools import groupby

import pytest
from fastapi.testclient import TestClient

from researchlib import mechanism, rerank
from researchlib.ingest.model import ParsedDoc
from researchlib.ingest.store import store_documents
from researchlib.sources import load_sources
from researchlib.web.app import create_app

ASKED = "仓储会员店为什么赚钱"
# 几篇各有各的写法，免得被当成同一段话收掉。
LITERAL = "仓储会员店为什么赚钱？仓储会员店赚钱的事，会员店自己不肯说，会员店门口排队的人也说不清为什么。"
ANSWER = (
    "仓储会员店不靠货价赚钱。货按接近成本的价钱卖，利润几乎全在会员费里：会员越多，单品的采购量越大，"
    "进价越低，便宜又让人愿意续费，店越滚越大。"
)
ASIDE = "上周去了一趟仓储会员店，停车场很大，烤鸡卖得很快，赚钱的人和省钱的人都在排队，周末别去。"


class Reader:
    """假的小模型：读到的话里写着哪个词就给几分，没写的 0 分。asked 记下它读到的问题。"""

    def __init__(self, **marks: float | None) -> None:
        self.marks, self.asked = marks, []

    def __call__(self, question, passages, _within=None):
        self.asked.append(question)
        got = [next((mark for word, mark in self.marks.items() if word in text), 0.0) for text in passages]
        return lambda: got


@pytest.fixture()
def library(conn, settings):
    """返回（存一篇的函数，打开搜索页、按先后列出是哪几篇的函数，按段落、按文章看的都行）。"""
    source = next(item for item in load_sources(settings.sources_path) if item.id == "fangwei-mp")

    def store(key, body, day=datetime(2026, 1, 5, tzinfo=UTC)):
        store_documents(conn, source=source, docs=[ParsedDoc(
            key, "随手记", day, body, {"format": "markdown"}, [],
        )], data_dir=settings.data_dir, archive_files=1, images_in_archive=0, errors=[])
        conn.commit()
        return conn.execute("SELECT id FROM articles WHERE external_id=%s", (key,)).fetchone()["id"]

    with TestClient(create_app(settings)) as client:
        rerank.use_scorer(None)

        def search(words=ASKED, **more):
            page = client.get("/search", params={"q": words, **more})
            assert page.status_code == 200
            shown = re.findall(r'<li class="said[^"]*">.*?href="/articles/(\d+)\?', page.text, flags=re.S)
            search.page = unescape(page.text)
            return list(map(int, shown or re.findall(r'<h3 class="item-title"><a href="/articles/(\d+)', page.text)))

        yield store, search


def test_the_page_follows_what_the_model_read(library):
    store, search = library
    literal, answer, aside = store("literal", LITERAL), store("answer", ANSWER), store("aside", ASIDE)
    assert search() == [answer, literal, aside]
    reader = Reader(停车场=5.0, 会员费=-2.0)
    rerank.use_scorer(reader)
    assert search() == [aside, literal, answer]
    assert set(reader.asked) == {ASKED}
    # 机器忙、没读完的那段留在原来的位置，读完的两段照样排。
    rerank.use_scorer(Reader(停车场=None, 会员费=-2.0))
    assert search() == [literal, answer, aside]
    rerank.use_scorer(reader)
    # 只在一篇里找的，要的是每一处，不读。
    reader.asked.clear()
    assert search(article=str(answer)) and not reader.asked


def test_the_article_cards_follow_it_too(library):
    """按文章看：每篇最像的那一段答得上的往前排。写全了的一直在只写到一部分的前面。"""
    store, search = library
    literal, answer, aside = store("literal", LITERAL), store("answer", ANSWER), store("aside", ASIDE)
    partly = store("partly", "仓储会员店的停车场总是满的，去之前先看看时间。")
    first = search(view="article")
    assert first[-1] == partly and sorted(first) == sorted([literal, answer, aside, partly])
    reader = Reader(停车场=5.0, 会员费=-2.0)
    rerank.use_scorer(reader)
    assert search(view="article") == [aside, literal, answer, partly]
    assert set(reader.asked) == {ASKED}
    # 机器忙、没读完的那一篇留在原来的位置。
    rerank.use_scorer(Reader(停车场=None, 会员费=-9.0))
    left = search(view="article")
    assert left.index(aside) == first.index(aside) and left[-1] == partly
    # 没有要找的词，一天里的文章照时间列，不读。
    reader.asked.clear()
    rerank.use_scorer(reader)
    assert len(search("1月5日讲了什么")) == 4 and not reader.asked


def test_asked_about_today_an_old_answer_has_to_be_much_better(library):
    store, search = library
    today = datetime.now(UTC)
    old = store("old", "仓储会员店这一年开得慢了，老店的客人倒是没少，会员费照收，赚钱不成问题。",
                today - timedelta(days=3000))
    new = store("new", "今年仓储会员店又开了二十家，续费的人比去年多，赚钱比去年容易。", today - timedelta(days=30))
    rerank.use_scorer(Reader(老店=2.0, 续费=1.0))
    assert search("仓储会员店为什么赚钱") == [old, new]
    assert search("仓储会员店还能不能赚钱") == [new, old]
    assert search("仓储会员店为什么赚钱", view="article") == [old, new]
    assert search("仓储会员店还能不能赚钱", view="article") == [new, old]
    # 答得好得多的，旧的也在前面。
    rerank.use_scorer(Reader(老店=5.0, 续费=1.0))
    assert search("仓储会员店还能不能赚钱") == [old, new]


def test_how_much_a_company_earns_is_read_as_a_sentence_and_the_figures_can_lead(library, conn):
    """「美团一年赚多少钱」照「美团 利润」两个词找，给小模型读的是一句话。光报数的那一段，不被讲道理的压在后面。"""
    store, search = library
    why = store("why", "美团的利润是从密里来的：同一片街区单子越多，骑手一趟带的越多，每一单摊下来的路费就越少。")
    figures = store("figures", "美团去年净利润 138 亿元，前年亏了 67 亿元，今年前三个季度又亏了回去。")
    for article, mark in ((why, 2), (figures, 0)):
        conn.execute(
            "INSERT INTO chunk_mechanism (article_id, ord, chunk_hash, score, prompt_version)"
            f" SELECT c.article_id, c.ord, {mechanism.chunk_hash_sql('c')}, %s, %s FROM article_chunks c"
            " WHERE c.article_id = %s", (mark, mechanism.PROMPT_VERSION, article))
    conn.commit()
    reader = Reader(净利润=3.0)
    rerank.use_scorer(reader)
    assert search("美团一年赚多少钱") == [figures, why] and set(reader.asked) == {"美团一年的净利润是多少"}
    assert search("美团的利润为什么涨") == [why, figures]
    # 只写了公司名的，读的还是补上「怎么赚钱」的那一句。
    reader.asked.clear()
    assert search("美团") and set(reader.asked) == {"美团 商业模式 怎么赚钱"}


def test_only_a_persons_name_asks_how_they_do_business(library):
    """只写了一个人名字的，字面上找的还是名字，给小模型读的是他怎么做生意、怎么投资。以前读的就是那三个字，排在前面的
    常常是句句带着名字的新闻。"""
    store, search = library
    news = store("news", "段永平出席了昨天的活动，段永平和主持人握手，段永平没有接受采访，十点钟散了场。")
    way = store("way", "段永平说买股票就是买公司，看不懂就不买，便宜也不买，拿得住是因为想清楚了十年以后。")
    reader = Reader(看不懂=3.0)
    rerank.use_scorer(reader)
    for text in ("段永平", "段永平怎么看", "步步高的老板"):
        reader.asked.clear()
        assert search(text) == [way, news] and set(reader.asked) == {"段永平怎么做生意、怎么投资"}, text
    # 还问了别的，照写的问。
    for text in ("段永平是谁", "段永平最近"):
        reader.asked.clear()
        assert search(text) and set(reader.asked) == {text}


def test_only_a_trades_name_asks_how_it_makes_money(library):
    """只写了一个行业的：字面上只找这个行业，「行业」两个字不拿去找；给小模型读的是这门生意怎么赚钱。"""
    store, search = library
    store("news", "奶茶店昨天上了两款新口味，奶茶杯子换了颜色，奶茶店门口有人排队拍照。")
    way = store("way", "奶茶一杯卖十五块，原料三块，房租和人工占去一半，开得密了才摊得薄，所以都靠加盟的人出钱开店。")
    other = store("other", "这个行业的人都说今年难，行业里能活下来的没几家，行业大会上谁也不说话。")
    reader = Reader(原料=3.0)
    rerank.use_scorer(reader)
    things = (
        "杯盖", "吸管", "冰块", "茶叶", "牛奶", "珍珠", "糖浆", "纸袋", "招牌", "吧台", "水池", "冰箱", "收银机",
        "围裙", "菜单", "贴纸", "椅子", "灯箱", "风扇", "地垫")
    for n, thing in enumerate(things):
        store(f"more{n}", f"奶茶店里的{thing}坏了，老板打电话叫人来修，等了{n + 1}天。")
    for text in ("奶茶行业", "奶茶", "奶茶这门生意怎么样"):
        reader.asked.clear()
        found = search(text)
        assert found[0] == way and other not in found and set(reader.asked) == {"奶茶这门生意怎么赚钱"}, text
    # 还问了别的，写到它的太少的，照写的问。
    store("pot", "火锅店的底料是工厂送来的，后厨只剩洗菜和切肉。")
    for text, asked in (("奶茶店为什么排队", "奶茶店为什么排队"), ("火锅行业", "火锅")):
        reader.asked.clear()
        assert search(text) and set(reader.asked) == {asked}


def test_asked_what_a_boss_did_his_company_counts_as_him(library):
    """「李书福为什么收购沃尔沃」：讲这笔收购的多半只写「吉利」。问他怎么看的，还是要写着他。"""
    store, search = library
    nobody = store("nobody", "收购沃尔沃那几年，都说收购沃尔沃是蛇吞象，花了多少钱说法不一。")
    firm = store("firm", "吉利收购沃尔沃，是因为平台和零件能合在一起用，每辆车便宜了一成，八年回了本。")
    assert search("李书福为什么收购沃尔沃") == [firm, nobody]
    assert search("李书福怎么看收购沃尔沃") == [nobody, firm]


def test_asked_what_someone_thinks_of_a_company_their_own_words_come_first(library):
    """「段永平怎么看……」：别人说的，小模型给的分再高也排在写到段永平的后面。没问他的照分数。"""
    store, search = library
    others = store("others", "小米手机的毛利一直不高，靠的是走量，店开到县城里去了，配件和家电再补一点。")
    his = store("his", "段永平说小米手机赢在周转快，毛利薄一点没关系，东西便宜，人就一直来。")
    rerank.use_scorer(Reader(走量=9.0))
    assert search("段永平怎么看小米手机的毛利和走量") == [his, others]
    assert search("小米手机的毛利和走量") == [others, his]


def test_the_place_the_model_likes_best_in_the_passage_is_the_one_shown(library):
    """先摆哪几句按写到的词和讲没讲道理挑。小模型把整段读过，说开头排队那几句更答得上，就先摆那几句，原来的收着，
    一个字不少。"""
    store, search = library
    queue = (
        "有人说仓储会员店赚钱，是因为门口排队的人多。周末要等一个小时才进得去，停车场绕了三圈，推车的人比买菜的人多，"
        "烤鸡十分钟就卖空一炉，抱着纸箱出来的都说下个月还来，保安说从早上九点就是这样。"
    )
    walk = "进门右手边是电视，左手边是轮胎，往里走才是吃的，试吃的摊子前面站着三排人，孩子在冰柜边上跑。" * 4
    article = store("long", f"{queue}\n\n{walk}\n\n{ANSWER}")

    def seen() -> str:
        """先摆出来的字。收着的也在页面上，一段不少。"""
        assert search() == [article]
        whole, shown = (re.sub(r"<[^>]+>", "", page) for page in (
            search.page, re.sub(r'<(p|span) class="rest">.*?</\1>', "", search.page, flags=re.S)))
        assert all(text[:20] in whole for text in (queue, walk, ANSWER))
        return shown

    assert "单品的采购量越大" in seen() and "停车场" not in seen()
    rerank.use_scorer(Reader(停车场=3.0))
    assert "单品的采购量越大" not in seen() and "停车场绕了三圈" in seen()


def test_asked_what_the_author_thinks_only_the_matter_is_left_of_the_question(library):
    """他自己写的段落里不会写自己的名字：范围收到他名下以后，小模型读的问题里不带名字和「怎么看」。排除的词也不带。
    段永平不是哪个来源的作者，名字留着：答得上的那段里会写到他。"""
    store, search = library
    store("answer", ANSWER)
    store("quoted", "段永平说仓储会员店赚钱靠的是少赚：东西便宜，人就一直来，赚钱是后面的事。")
    reader = Reader()
    rerank.use_scorer(reader)
    search("方伟怎么看仓储会员店赚钱 -茅台")
    search("段永平怎么看仓储会员店赚钱")
    search("方伟对仓储会员店赚钱的看法")
    assert [asked for asked, _ in groupby(reader.asked)] == [
        "仓储会员店赚钱", "段永平怎么看仓储会员店赚钱", "仓储会员店赚钱"]
