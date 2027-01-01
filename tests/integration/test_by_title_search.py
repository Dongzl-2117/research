"""照着标题来搜的，框下面直接给那一篇；光写股票代码的，当成公司名来搜。"""

from dataclasses import asdict, replace
from datetime import UTC, datetime
from html import unescape
from re import findall, sub

import pytest
import yaml
from fastapi.testclient import TestClient

from researchlib.ingest.model import ParsedDoc
from researchlib.ingest.store import store_documents
from researchlib.sources import Source, sync_sources
from researchlib.web.app import create_app

ARTICLES = [
    ("a", "hotel", "酒店定价的三个误区", "房间卖不掉就作废，越临近入住越该降价，常客却记得最低的那个数。", {}),
    # 整篇是图，没写几个字
    ("a", "comic", "李四的硬核训练法，年过半百还要跑", "（看图）", {}),
    ("a", "hidden", "酒店定价的三个误区（读者问）", "酒店定价怎么看？", {"hidden": True}),
    # 同一个标题，另一处只贴了一句
    ("a", "again", "酒店定价的三个误区", "昨天那篇发在公众号了。", {}),
    ("b", "notes", "酒店定价的三个误区读后", "酒店把定价权交给平台，自己只剩下床。", {}),
    ("b", "moutai", "一季度随记", "贵州茅台的直营店多了，经销商手里的差价就少了，提价的好处留在公司。", {}),
    ("b", "screen", "行情截图", "600519 11:59 成交量 38.29 万 成交额 76.57 亿", {}),
]


@pytest.fixture
def site(conn, settings, tmp_path):
    sources = [Source("title-a", "甲札记", "王小明", "markdown", True, timeline=True),
               Source("title-b", "乙札记", "李小红", "markdown", True, timeline=True)]
    path = tmp_path / "title-sources.yaml"
    path.write_text(yaml.safe_dump({"sources": [asdict(one) for one in sources]}, allow_unicode=True))
    sync_sources(conn, sources)
    for day, (which, key, title, body, extra) in enumerate(ARTICLES, 1):
        store_documents(conn, source=sources["ab".index(which)], docs=[ParsedDoc(
            key, title, datetime(2026, 1, day, 4, tzinfo=UTC), body, {"format": "markdown", **extra}, [],
        )], data_dir=settings.data_dir, archive_files=1, images_in_archive=0, errors=[])
    conn.commit()
    with TestClient(create_app(replace(settings, sources_path=path))) as client:
        yield client


def _titled(page: str) -> list[str]:
    """框下面给的是哪几篇。"""
    lines = findall(r'<p class="titled">(.*?)</p>', page)
    return [unescape(sub(r"<[^>]+>", "", line.split("</a>")[0])).strip("《》") for line in lines]


def _first(page: str) -> list[str]:
    """最上面几样是哪几篇：单列的标题，和头三段原文出自哪一篇。已经在头三段里的，不再单列一遍。"""
    return _titled(page) + [unescape(one) for one in findall(r'<h2 class="from"><a [^>]*>(.*?)</a>', page)[:3]]


def test_a_title_leads_straight_to_that_article(site, conn):
    def offered(q: str, only_titled: bool = False, **more) -> list[str]:
        response = site.get("/search", params={"q": q, **more})
        assert response.status_code == 200
        return (_titled if only_titled else _first)(response.text)

    ids = {row["external_id"]: row["id"] for row in conn.execute("SELECT external_id, id FROM articles")}
    page = site.get("/search", params={"q": "酒店定价的三个误区"}).text
    assert {"酒店定价的三个误区", "酒店定价的三个误区读后"} <= set(_first(page))
    assert not set(_titled(page)) & set(_first(page)[len(_titled(page)):]) and f'href="/articles/{ids["hotel"]}' in page
    assert "酒店定价的三个误区" in offered("酒店定价误区")
    # 一段原文也找不到的，也给得出是哪一篇
    page = site.get("/search", params={"q": "李四 硬核训练"}).text
    assert set(_first(page)) == {"李四的硬核训练法，年过半百还要跑"} and f'href="/articles/{ids["comic"]}' in page
    # 选了作者的，只在他的里面找；按文章看也一样
    assert offered("酒店定价误区", author="李小红")[0] == "酒店定价的三个误区读后"
    assert offered("酒店定价误区", view="article", only_titled=True)[0] == "酒店定价的三个误区"
    # 问事情的、只写了公司名的，不给
    for asked in ("酒店为什么临近入住反而降价", "贵州茅台", "定价"):
        assert offered(asked, only_titled=True) == [], asked


def test_a_stock_code_finds_the_company(site):
    page = site.get("/search", params={"q": "600519 直营"}).text
    results = page.split('class="count"')[-1]
    assert "贵州茅台公司页" in page and "一季度随记" in results and "行情截图" not in results
