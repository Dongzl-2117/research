"""公司写得少的时候：第一页先摆写到它的，没写到的不混在里面。真实数据库、合成资料、假向量。"""

import re
from dataclasses import asdict, replace
from datetime import UTC, datetime
from html import unescape

import pytest
import yaml
from fastapi.testclient import TestClient

from researchlib import embeddings, rerank
from researchlib.companies import seed_companies
from researchlib.ingest.model import ParsedDoc
from researchlib.ingest.store import store_documents
from researchlib.retrieval import reset_stats_cache
from researchlib.sources import Source, sync_sources
from researchlib.web.app import create_app

SOURCES = [Source("thin-a", "虚构资料甲", "王小明", "markdown", True),
           Source("thin-b", "虚构资料乙", "李四", "markdown", True)]
# 泛泛讲生意的，谁都没点名：按意思找，和「某家公司 商业模式 怎么赚钱」最像的就是它们。
GENERAL = [
    "好的商业模式是顾客自己回来，护城河在习惯里。提价以后人没有走，说明离开的麻烦比多付的钱大。",
    "看一门生意先看它靠什么赚钱：卖一次的靠新客人，天天要用的靠老客人，后一种的护城河深得多。",
    "商业模式差的公司越努力越累，订单多了设备也要多，赚的钱全投回厂房，护城河一直没有长出来。",
]
OTHERS = [
    "会员费这种生意，钱先收进来，货按成本卖，会员一年比一年多，护城河就一年比一年深。",
    "加盟店的商业模式是把设备和原料卖给店主，总部旱涝保收，店主赚不赚钱要看客流，关店潮来了才见真章。",
    "平台生意的护城河在两头都离不开它，商家多了买家才来，买家多了商家才肯留，后来的人补贴也撬不动。",
]
NAMED = [
    "药明生物替药厂做研发和生产，药厂把工艺交给它以后很少换人，换一家要重新报批，这就是它的护城河。",
    "药明生物的反应器先建好再等订单，订单没来的那几年折旧照提，赚钱要看产能用掉几成。",
]


ALSO: tuple[str, ...] = ()


def _topics(texts):
    """两类话题各数几次当向量：讲生意的，点名的。真的向量也这样，讲的事像不像比写没写名字要紧得多。"""
    groups = ((("商业模式", "护城河", "赚钱", "生意"), 1.0), (("药明生物", "青石洗衣"), 0.3))
    out = []
    for text in texts:
        vector = [0.0] * embeddings.DIM
        for index, (words, share) in enumerate(groups):
            vector[index] = share * sum(text.count(word) for word in words)
        vector[0] += sum(text.count(word) for word in ALSO)
        vector[-1] = 0.3
        out.append(vector)
    return out


@pytest.fixture()
def search(conn, settings, tmp_path):
    """王小明写到药明生物两处，李四一处都没写；两人各写几段泛泛的生意经。返回打开搜索页、列出原文的函数。"""
    if embeddings.column_type(conn) is None:
        pytest.skip("测试库没有 pgvector")
    path = tmp_path / "thin-sources.yaml"
    path.write_text(yaml.safe_dump({"sources": [asdict(one) for one in SOURCES]}, allow_unicode=True))
    sync_sources(conn, SOURCES)
    seed_companies(conn)
    embeddings.use_embedder(_topics)
    for source, texts in zip(SOURCES, ([*NAMED, *GENERAL], OTHERS), strict=True):
        store_documents(conn, source=source, docs=[
            ParsedDoc(f"{source.id}-{n}", f"随手记第 {n} 篇", datetime(2026, 1, 1 + n, tzinfo=UTC), text,
                      {"format": "markdown"}, []) for n, text in enumerate(texts)
        ], data_dir=settings.data_dir, archive_files=len(texts), images_in_archive=0, errors=[])
    conn.commit()
    embeddings.backfill(conn)
    reset_stats_cache()
    with TestClient(create_app(replace(settings, sources_path=path))) as client:
        rerank.use_scorer(None)

        def look(words, **more):
            page = client.get("/search", params={"q": words, **more})
            assert page.status_code == 200
            return unescape(page.text)

        look.api = lambda words: client.get("/api/v1/search", params={"q": words, "level": "passage"}).json()
        yield look
        rerank.use_scorer(None)
    embeddings.use_embedder(None)


def _lists(page):
    """页面上几张单子，各是哪几段（每段拿掉标签的原文）。"""
    return [
        [re.sub(r"<[^>]+>", "", item) for item in re.findall(r'<li class="said.*?</li>', block, flags=re.S)]
        for block in re.findall(r'<ol class="founds">.*?</ol>', page, flags=re.S)
    ]


def test_a_bare_name_lists_only_what_mentions_it(search):
    listed = _lists(search("药明生物"))
    assert len(listed) == 1 and len(listed[0]) == 2
    assert all("药明生物" in text for text in listed[0])


def test_what_mentions_it_comes_first_and_the_rest_is_set_apart(search):
    page = search("药明生物的护城河是什么")
    named, rest = _lists(page)
    assert len(named) == 2 and all("药明生物" in text for text in named)
    assert len(rest) == 6 and not any("药明生物" in text for text in rest)
    assert "2 段原文写到药明生物</span>" in page
    assert page.index("2 段原文写到") < page.index("下面 6 段没写到药明生物，只是意思相近") < page.index("会员费")
    # 小模型再看好没写到的那几段，也越不过写到的。
    rerank.use_scorer(
        lambda _question, passages, _within: lambda: [0.0 if "药明生物" in text else 9.0 for text in passages])
    assert all("药明生物" in text for text in _lists(search("药明生物的护城河是什么"))[0])
    found = search.api("药明生物的护城河是什么")
    assert found["lacking"] == "药明生物"
    assert [item["aside"] for item in found["passages"]] == [False] * 2 + [True] * 6


def test_an_author_who_never_wrote_about_it_leads_to_the_others(search):
    page = search("李四怎么看药明生物")
    assert not _lists(page) and "没有找到「李四怎么看药明生物」。" in page
    assert '<a href="/search?q=%E8%8D%AF%E6%98%8E%E7%94%9F%E7%89%A9">看别人怎么说</a>' in page
    page = search("李四怎么看药明生物的护城河")
    assert len(_lists(page)) == 1 and "李四没有一段写到药明生物，下面 3 段是意思相近的" in page
    assert ">看别人怎么说</a>" in page
    # 按来源筛出来的，换成全库。
    page = search("药明生物的护城河", source="thin-b")
    assert "没有一段写到药明生物，下面 3 段是意思相近的" in page and ">换成全库再找</a>" in page


def test_the_author_is_left_out_of_what_is_searched_by_meaning(search):
    """他自己写的段落里不会写自己的名字，写着的是招聘启事、别人对他的专访：「晚点怎么看好利来」按意思找来的就是这些。
    排除的词也不带，不然找来的正好是不要的那些。"""
    read = []
    embeddings.use_embedder(lambda texts: read.extend(texts) or _topics(texts))
    for more in ({}, {"view": "article"}):
        search("李四怎么看青石洗衣", **more)
        search("李四对药明生物的护城河的看法 -茅台", **more)
        # 段永平不是哪个来源的作者，写他怎么说的段落里有他的名字，留着。
        search("段永平怎么看护城河", **more)
        # 来源已经筛成他的，问题里又写了他的名字。
        search("李四怎么看水洗店", source="thin-b", **more)
        assert read == ["青石洗衣", "药明生物的护城河", "段永平怎么看护城河", "水洗店"], more
        read.clear()
        embeddings.use_embedder(lambda texts: read.extend(texts) or _topics(texts))


def test_a_name_the_company_table_does_not_know_is_told_the_same_way(search, monkeypatch):
    page = search("李四怎么看青石洗衣")
    assert "李四没有一段写到青石洗衣，下面 3 段是意思相近的" in page and len(_lists(page)) == 1
    assert '<a href="/search?q=%E9%9D%92%E7%9F%B3%E6%B4%97%E8%A1%A3">看别人怎么说</a>' in page
    # 只有一段写到「加盟」：它在最前面，字面没写到的跟在后面。
    monkeypatch.setitem(_topics.__globals__, "ALSO", ("加盟",))
    named, rest = _lists(page := search("加盟"))
    assert len(named) == 1 and "加盟店" in named[0] and "1 段原文写到加盟</span>" in page
    assert len(rest) == 7 and f"下面 {len(rest)} 段没写到加盟，只是意思相近" in page
    # 问的是一句话，不是一个名字：先后、写法照旧。
    page = search("加盟的店主赚不赚钱")
    assert len(_lists(page)) == 1 and "段原文，出自" in page


def test_a_name_cut_in_two_puts_what_has_both_halves_first(search, conn, settings, monkeypatch):
    """「青石洗衣」切成「青石」「洗衣」两个词去找：只写着「洗衣」的说的是别家，以前混在一起、还报「几段原文」。"""
    monkeypatch.setitem(_topics.__globals__, "ALSO", ("青石", "洗衣"))
    store_documents(conn, source=SOURCES[1], docs=[
        ParsedDoc(f"half-{n}", f"街边记第 {n} 篇", datetime(2026, 2, 1 + n, tzinfo=UTC), text,
                  {"format": "markdown"}, []) for n, text in enumerate((
                      "洗衣这门生意的护城河在位置，洗衣机谁都买得到，洗衣店赚钱靠的是走路五分钟以内的老客人。",
                      "街口的青石洗衣把取送做成了包月，客人不用再跑一趟，这家店赚钱靠的是续费，换一家反而麻烦。",
                      "青石铺的路冬天滑，摆摊的生意就少一半，来赶集的人宁可绕到下一个路口去买菜，路面干了才回来。",
                  ))
    ], data_dir=settings.data_dir, archive_files=3, images_in_archive=0, errors=[])
    conn.commit()
    embeddings.backfill(conn)
    reset_stats_cache()
    named, rest = _lists(page := search("青石洗衣"))
    assert len(named) == 1 and "街口的青石洗衣" in named[0] and "1 段原文写到青石洗衣</span>" in page
    assert f"下面 {len(rest)} 段只写到「青石」或「洗衣」，或者只是意思相近" in page
    assert any("洗衣这门生意" in text for text in rest)
    found = search.api("青石洗衣")
    assert found["lacking"] == "青石洗衣" and [item["aside"] for item in found["passages"]].count(False) == 1
    # 按意思找没用上的那一次，剩下的都是凭其中一个词找来的。
    embeddings.use_embedder(None)
    named, rest = _lists(page := search("青石洗衣"))
    assert len(named) == len(rest) == 1 and "下面 1 段只写到「洗衣」</span>" in page


def test_a_brand_the_company_table_does_not_know_leads_the_answer(search, conn, settings):
    """「得物为什么赚钱」以前按整句的意思排，写到得物的几段埋在讲别家怎么赚钱的后面；切成单字的「得物」还会找到「觉得物流」。"""
    store_documents(conn, source=SOURCES[1], docs=[
        ParsedDoc(f"brand-{n}", f"逛街记第 {n} 篇", datetime(2026, 2, 1 + n, tzinfo=UTC), text,
                  {"format": "markdown"}, []) for n, text in enumerate((
                      "鞋子先寄到得物的仓库验过真假再发出去，买的人图个放心，卖的人多等三天，手续费就是这么来的。",
                      "我觉得物流这门生意赚钱靠的是装得满，护城河在线路密，车跑空一趟，商业模式再好也白搭。",
                      "优衣库的货架常年是那几十样，一样卖几百万件，布料先谈好价，所以便宜也不亏，这就是它的护城河。",
                  ))
    ], data_dir=settings.data_dir, archive_files=3, images_in_archive=0, errors=[])
    conn.commit()
    embeddings.backfill(conn)
    reset_stats_cache()
    named, rest = _lists(page := search("得物为什么赚钱"))
    assert len(named) == 1 and "得物的仓库" in named[0] and "1 段原文写到得物</span>" in page
    assert any("觉得物流" in text for text in rest) and f"下面 {len(rest)} 段没写到得物，只是意思相近" in page
    # 写成别的叫法的也算写到。
    named, _rest = _lists(search("UNIQLO 为什么便宜"))
    assert len(named) == 1 and "优衣库" in named[0]
    # 和公司表里的一起问，写到哪家的都算。
    named, rest = _lists(page := search("药明生物和得物哪个赚钱"))
    assert len(named) == 3 and all("药明生物" in text or "得物的仓库" in text for text in named)
    assert "3 段原文写到药明生物或得物</span>" in page and not any("药明生物" in text for text in rest)
