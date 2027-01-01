"""搜索按一段一段的原文列：一篇里专门讲这件事的那一段，在原处展开，标题连到起止块号，一篇多处给「本文另有 N 处」。"""

from dataclasses import asdict, replace
from datetime import UTC, datetime
from html import unescape
from re import findall, search
from urllib.parse import parse_qs, urlsplit

import yaml
from fastapi.testclient import TestClient

from researchlib import ask_forms, ask_gather, mechanism
from researchlib.ingest.model import ParsedDoc
from researchlib.ingest.store import store_documents
from researchlib.sources import Source, sync_sources
from researchlib.web.app import create_app
from researchlib.web.queries import Scope


def _setup(conn, settings, tmp_path):
    sources = [Source("frag-a", "虚构资料甲", "王小明", "markdown", True)]
    path = tmp_path / "frag-sources.yaml"
    path.write_text(yaml.safe_dump({"sources": [asdict(s) for s in sources]}, allow_unicode=True))
    sync_sources(conn, sources)
    conn.commit()
    return replace(settings, sources_path=path), sources[0]


def _store(conn, settings, source, key, title, body, day=1):
    store_documents(conn, source=source, docs=[ParsedDoc(
        key, title, datetime(2026, 1, day, tzinfo=UTC), body, {"format": "markdown"}, [],
    )], data_dir=settings.data_dir, archive_files=1, images_in_archive=0, errors=[])
    conn.commit()
    return conn.execute("SELECT id FROM articles WHERE external_id=%s", (key,)).fetchone()["id"]


def _section(name: str, topic: bool, count: int = 3) -> str:
    lines = [f"## {name}"]
    for index in range(count):
        if topic:
            # 每节用词不同，免得被当成同一段话的重复收掉。
            filler = "".join(f"{name}{index}之{n}要算清回报。" for n in range(20))
            lines.append(f"{name}第{index}段：资本配置看管理层把现金投到哪里，回购、分红还是并购。" + filler)
        else:
            lines.append(f"{name}第{index}段：这一节讲门店选址和客流，" + "和别的事情无关的内容。" * 30)
    return "\n\n".join(lines)


def test_passages_are_read_in_place_and_link_to_where_they_come_from(conn, settings, tmp_path):
    settings, source = _setup(conn, settings, tmp_path)
    body = "\n\n".join([
        _section("门店", False), _section("资本配置的三种做法", True), _section("客流", False),
        _section("回购的时机", True, 1), _section("选址", False), _section("并购的教训", True, 1),
        _section("杂谈", False), _section("分红政策", True, 1), _section("尾声", False),
    ])
    long_id = _store(conn, settings, source, "long", "投资札记汇编", body)
    _store(conn, settings, source, "short", "短帖", "资本配置要看回报率，管理层别乱花钱。", day=2)
    with TestClient(create_app(settings)) as client:
        assert "没有找到" not in client.get("/search").text
        page = client.get("/search", params={"q": "资本配置"}).text
        assert "段原文，来自 2 篇文章</span>" in page and ">按文章显示</a>" in page
        # 一条是一段原文：作者、日期，原文，出自哪一篇哪一节。标题连到文章里那几块，长的在原处展开。
        first = next(item for item in _said(page) if "的三种做法" in item)
        assert f'<a href="/articles/{long_id}?chunk=' in first and "&amp;to=" in first
        assert ">投资札记汇编</a></h2>" in first and "<span>资本配置的三种做法</span>" in first
        assert '<p class="rest">' in first and 'aria-expanded="false" data-closed="展开 ' in first
        assert "连着 " not in page and "语义相近" not in page
        assert 'src="/static/search.js?v=' in page
        # 一篇最多三条，其余收进「本文另有 N 处」，链到只在这篇里找。
        assert page.count(f'href="/articles/{long_id}?chunk=') <= 3
        assert "本文另有 1 处" in page and f"article={long_id}" in page
        # 只在这一篇里找：不封顶，默认按原文顺序，不列作者和时间。
        inside = client.get("/search", params={"q": "资本配置", "article": long_id}).text
        assert "搜索范围：《投资札记汇编》" in inside and ">按相关度排序</a>" in inside
        assert inside.count(f'href="/articles/{long_id}?chunk=') == 4 and "4 处</span>" in inside
        assert 'name="who"' not in inside and "本文另有" not in inside
        order = [inside.find(name) for name in ("的三种做法第", "回购的时机", "并购的教训", "分红政策")]
        assert order == sorted(order) and min(order) > 0
        # 换成全库再找，问的还是这一句。
        whole = unescape(search(r'<a href="([^"]+)">搜索全库</a>', inside)[1])
        assert parse_qs(urlsplit(whole).query) == {"q": ["资本配置"]}
        # 按文章看：一篇一张卡片。
        cards = client.get("/search", params={"q": "资本配置", "view": "article"}).text
        assert "2 篇完整匹配" in cards and ">按段落显示</a>" in cards and 'name="view" value="article"' in cards
        # 接口：level=passage。
        api = client.get("/api/v1/search", params={"q": "资本配置", "level": "passage"}).json()
        first = next(p for p in api["passages"] if p["article_id"] == long_id)
        assert first["from"] <= first["chunk"] <= first["to"] and "chunk=" in first["url"]
        assert api["articles"] == 2


def _said(page):
    return [part.split("</li>", 1)[0] for part in page.split('<li class="said"')[1:]]


def test_asking_the_ai_carries_the_question_and_the_range(conn, settings, tmp_path, monkeypatch):
    """「AI 整理」：同一句话、同一个范围带过去，摆进框里。打开哪一页都不交。"""
    from researchlib.web import ask_home, search_pages

    for module in (ask_home, search_pages):
        monkeypatch.setattr(module, "llm_configured", lambda _settings: True)
    settings, source = _setup(conn, settings, tmp_path)
    article = _store(conn, settings, source, "short", "短帖", "资本配置要看回报率，管理层别乱花钱。")

    def carried(**params):
        page = client.get("/search", params=params).text
        link = unescape(search(r'<a href="([^"]+)">AI 整理</a>', page)[1])
        asking = client.get(link).text
        assert "所有访客可见" in asking and f">{params['q']}</textarea>" in asking
        return {name: value for name, [value] in parse_qs(urlsplit(link).query).items()}

    with TestClient(create_app(settings)) as client:
        assert carried(q="资本配置") == {"q": "资本配置"}
        assert carried(q="资本配置", article=article) == {"q": "资本配置", "article": str(article)}
        assert carried(q="资本配置", who="author:王小明", when="2026-01-01..2026-12-31") == {
            "q": "资本配置", "author": "王小明", "from": "2026-01-01", "to": "2026-12-31"}
        # 没找到原文，没有可读的。
        nothing = client.get("/search", params={"q": "绝无此词xyz"}).text
        assert "AI 整理" not in nothing and '<form class="fetch"' not in nothing
    assert conn.execute("SELECT count(*) AS n FROM llm_answers").fetchone()["n"] == 0


def test_one_long_section_takes_one_card_and_a_paragraph_long_heading_is_left_out(conn, settings, tmp_path):
    settings, source = _setup(conn, settings, tmp_path)
    # 飞书笔记常把一整段话标成标题（库里最长 200 字）：不跟在文章名后面。
    sentence = "资本配置的要点" + "，先看回购再看分红最后看并购的回报" * 6
    body = "\n\n".join([
        _section("资本配置的三种做法", True, 16), _section("门店", False), _section(sentence, True, 1),
    ])
    article = _store(conn, settings, source, "sections", "投资札记汇编", body)
    with TestClient(create_app(settings)) as client:
        inside = client.get("/search", params={"q": "资本配置", "article": article}).text
        pieces = inside.count("<span>资本配置的三种做法</span>")
        assert pieces >= 2  # 这一节比 6 块长，被切成了几截
        page = client.get("/search", params={"q": "资本配置"}).text
        # 同一节只列一条，别的几截记进「本文另有 N 处」。
        assert page.count("<span>资本配置的三种做法</span>") == 1
        assert f"本文另有 {pieces - 1} 处" in page
        assert ">投资札记汇编</a>" in page and f"<span>{sentence}" not in page


def test_a_paragraph_quoted_in_two_articles_is_listed_once(conn, settings, tmp_path):
    """作者整段引自己写过的，两篇各译了一遍，字面对不上，意思和数字一样：只列一次。数字不同的照列。"""
    settings, source = _setup(conn, settings, tmp_path)
    one = ("资本配置这件事，难在忍住不花钱。这家公司账上躺着三百亿现金，股东年年催它做点什么，它宁可放着，"
           "等到便宜的时候一次买回百分之十的股份，回报比做任何一笔并购都高。")
    two = ("资本配置这件事，难就难在忍住不花钱。这家公司的账上躺着三百亿现金，股东每年都催它做点什么，它宁可先放着，"
           "等便宜的时候一次买回百分之十的股份，回报比做任何一笔收购都要高。")
    first = _store(conn, settings, source, "one", "旧文", one, day=1)
    again = _store(conn, settings, source, "two", "新文", two, day=2)
    other = _store(conn, settings, source, "three", "另一家", one.replace("三百亿", "五百亿"), day=3)
    with TestClient(create_app(settings)) as client:
        page = client.get("/search", params={"q": "资本配置"}).text
    listed = [int(found) for item in _said(page) for found in findall(r'href="/articles/(\d+)', item)[:1]]
    assert len(listed) == 2 and other in listed and listed != [first, again]


def test_an_ai_report_pasted_into_an_article_is_not_the_authors_words(conn, settings, tmp_path):
    """作者整段贴出来的 AI 研究报告，每句后面注着网址：全库里搜不列、不交给 AI；就在这一篇里找的照列。"""
    settings, source = _setup(conn, settings, tmp_path)
    told = "这份报告是 AI 写的，格式像模像样。我自己看资本配置，只问一句：多出来的现金有没有更好的去处。"
    line = "资本配置第{}节之{}说回购金额创下新高，分红也没有落下（macrumors.com）。"
    report = "\n\n".join("".join(line.format(index, n) for n in range(16)) for index in range(7))
    pasted = _store(conn, settings, source, "pasted", "试了试研究报告工具", f"{told}\n\n## 样例\n\n{report}", day=1)
    # 偶尔提到一个网址的，还是作者自己的话。
    shop = "网上卖货的那家公司（amazon.com）资本配置做得最好：赚来的钱先修仓库，再降价，最后才想到回购。"
    own = _store(conn, settings, source, "own", "怎么花赚来的钱", shop, day=2)
    with TestClient(create_app(settings)) as client:
        said = _said(client.get("/search", params={"q": "资本配置"}).text)
        inside = _said(client.get("/search", params={"q": "资本配置", "article": pasted}).text)
        cards = client.get("/search", params={"q": "资本配置", "view": "article"}).text
    listed = [int(found) for item in said for found in findall(r'href="/articles/(\d+)', item)[:1]]
    assert sorted(listed) == [pasted, own] and not any("macrumors" in item for item in said)
    assert any("macrumors" in item for item in inside)
    assert "macrumors" not in cards and "更好的去处" in cards and "先修仓库" in cards

    def read(article=None):
        scope = Scope(source_ids=[source.id], article_id=article)
        form = ask_forms.clean("free", {"question": "资本配置怎么做"})
        return " ".join(item.body for item in ask_gather.gather(conn, form, scope, [source], purpose="deep").passages)

    assert "macrumors" not in read() and "更好的去处" in read() and "先修仓库" in read()
    assert "macrumors" in read(pasted)


def test_an_article_that_only_borrows_the_companys_way_comes_after(conn, settings, tmp_path):
    """标题是「用某家的方式做另一件事」的访谈，通篇提某家也不是在讲它的生意。"""
    settings, source = _setup(conn, settings, tmp_path)
    borrowed = _store(conn, settings, source, "clinic", "对话某某医疗王小明：用 Costco 的方式开私立诊所", (
        "Costco 的商业模式给了我们启发，我们也想做诊所里的 Costco。Costco 的商业模式是少而精，我们只看最常见的几种病。"
        "Costco 收会员费，我们也收年费。Costco 的商业模式能不能搬到医疗，我们还在试。"
    ), day=2)
    about = _store(conn, settings, source, "club", "仓储会员店的账", (
        "Costco 的商业模式，利润主要在会员费里：货按接近成本的价钱卖，会员觉得划算，每年都续费。"
        "会员多了，单品的采购量就大，进价压得更低，便宜又让会员更愿意续费。"
    ), day=1)
    with TestClient(create_app(settings)) as client:
        page = client.get("/search", params={"q": "Costco商业模式"}).text
    listed = [int(found) for item in _said(page) for found in findall(r'href="/articles/(\d+)', item)[:1]]
    assert listed == [about, borrowed]


def test_a_bare_company_name_lists_the_business_before_the_news(conn, settings, tmp_path):
    """只写公司名，讲它怎么赚钱的排在句句带着公司名的新闻前面；写了「最近」的，要的就是新闻。"""
    settings, source = _setup(conn, settings, tmp_path)
    news = _store(conn, settings, source, "news", "Costco 换了财务主管", (
        "Costco 周三宣布换财务主管。Costco 说新主管一月到任，Costco 的老主管会留到春天。Costco 股价当天没有变化，"
        "Costco 也没有调整全年指引。分析师在电话会上问 Costco 会不会借机改会员政策，Costco 没有回答。"
    ), day=2)
    about = _store(conn, settings, source, "club", "仓储会员店的账", (
        "Costco 的利润主要在会员费里：货按接近成本的价钱卖，会员觉得划算，每年都续费。"
        "会员多了，Costco 单品的采购量就大，进价压得更低，便宜又让会员更愿意续费。"
        "别的超市学 Costco 降价，没有会员费垫着，亏不起。"
    ), day=1)
    conn.execute(
        "INSERT INTO chunk_mechanism (article_id, ord, chunk_hash, score, prompt_version)"
        f" SELECT c.article_id, c.ord, {mechanism.chunk_hash_sql('c')}, CASE c.article_id WHEN %s THEN 2 ELSE 0 END, %s"
        " FROM article_chunks c WHERE c.article_id = ANY(%s)",
        (about, mechanism.PROMPT_VERSION, [about, news]),
    )
    conn.commit()

    def listed(words):
        page = client.get("/search", params={"q": words}).text
        return [int(found) for item in _said(page) for found in findall(r'href="/articles/(\d+)', item)[:1]]

    def by_article(words):
        items = client.get("/api/v1/search", params={"q": words, "level": "article"}).json()["items"]
        return [item["id"] for item in items]

    with TestClient(create_app(settings)) as client:
        assert listed("Costco") == by_article("Costco") == [about, news]
        assert listed("Costco 最近") == by_article("Costco 最近") == [news, about]


def test_search_drilldown_keeps_date_source_author_and_selected_sort(conn, settings, tmp_path):
    settings, source = _setup(conn, settings, tmp_path)
    body = "\n\n".join(_section(f"章节{i}", i % 2 == 0) for i in range(8))
    article = _store(conn, settings, source, "scoped", "多处证据", body)
    filters = {"q": "资本配置", "from": "2026-01-01", "to": "2026-01-02",
               "source": source.id, "author": source.author}

    def linked_params(html, text):
        url = unescape(search(rf'<a href="([^"]+)">{text}</a>', html)[1])
        return {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}

    def hidden(html):
        form = html.split('<form class="find-head"', 1)[1].split("</form>", 1)[0]
        fields = findall(r'<input type="hidden" name="(\w+)" value="([^"]*)">', form)
        return {name: unescape(value) for name, value in fields}

    with TestClient(create_app(settings)) as client:
        start = client.get("/search", params=filters).text
        scoped = linked_params(start, r"本文另有 \d+ 处")
        assert scoped == {**filters, "article": str(article)}
        inside = client.get("/search", params=scoped).text
        scored = linked_params(inside, "按相关度排序")
        assert scored == {**scoped, "sort": "score"}
        inside = client.get("/search", params=scored).text
        assert linked_params(inside, "按原文顺序排序") == scoped
        # 在这一篇里换个词再找，范围和顺序都还在；换成全库只放开这一篇。
        assert hidden(inside) == {name: value for name, value in scored.items() if name != "q"}
        assert linked_params(inside, "搜索全库") == filters
        cards = linked_params(start, "按文章显示")
        assert cards == {**filters, "view": "article"}
        article_view = client.get("/search", params=cards).text
        assert linked_params(article_view, "按段落显示") == filters


def test_expired_search_page_returns_the_last_page_with_its_results(conn, settings, tmp_path, monkeypatch):
    from researchlib.web import search_pages

    settings, source = _setup(conn, settings, tmp_path)
    for i in (1, 2):
        _store(conn, settings, source, f"note-{i}", f"资本配置笔记{i}", f"资本配置和回购的不同方法{i}。", day=i)
    monkeypatch.setattr(search_pages, "PAGE_SIZE", 1)
    with TestClient(create_app(settings)) as client:
        for view, one in (("passage", '<li class="said"'), ("article", 'class="item-title"')):
            params = {"q": "资本配置", "view": view, "source": source.id, "page": "9"}
            page = client.get("/search", params=params)
            assert [item.status_code for item in page.history] == [303]
            assert dict(page.request.url.params) == {**params, "page": "2"}
            assert 'class="here num">2<' in page.text and page.text.count(one) == 1
            assert "没有找到" not in page.text
