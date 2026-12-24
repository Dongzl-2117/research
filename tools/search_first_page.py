"""搜索页第一页摆的是哪几段：改排序以前、以后各跑一遍，看换掉了哪几条。只读，不调模型，在 Mac mini 的容器里跑。

线上的代码（镜像里没有 tools/，从标准输入喂进去）：

    curl -fsS https://raw.githubusercontent.com/Dongzl-2117/research/main/tools/search_first_page.py |
        docker compose exec -T app python - 'Costco商业模式'

还没合的分支，源码放进容器的 /tmp 再指过去，线上在跑的不动；和线上的比，只印出变了的：

    docker compose exec -T app mkdir -p /tmp/try
    curl -fsS https://codeload.github.com/Dongzl-2117/research/tar.gz/refs/heads/分支名 |
        docker compose exec -T app tar xz -C /tmp/try --strip-components=1
    docker compose exec -T app sh -c 'cd /tmp/try/tools; f=quality_eval/queries.json
        python search_first_page.py --ids --file $f > /tmp/was
        PYTHONPATH=/tmp/try/src python search_first_page.py --ids --file $f > /tmp/now
        diff /tmp/was /tmp/now; rm -rf /tmp/try /tmp/was /tmp/now'

--ids 一个词一行，只写「文章.起始块号」，竖线后面是没写到问的那样东西的；不带就把每条先摆出来的几句也印出来。
--companies 公司表里每家的名字各搜一遍。
--ask 换成「让 AI 读完」会读的那些，按分数从高到低（模型补的同义词和几个方面不算在内）。
--articles 换成「按文章看」。
--without 来源编号：新加了一个来源，看它带进来哪几段（+）、挤掉哪几段（-）。
存在库里的（谈得多深、讲没讲机制）用的都是线上算好的，改了那几样的规则在这里看不出来。
"""

from __future__ import annotations

import argparse
import html
import json
import re
from pathlib import Path

from researchlib import db
from researchlib.ask_gather import gather
from researchlib.config import Settings
from researchlib.mentions import load_company_rows
from researchlib.retrieval import search_articles
from researchlib.sources import enabled_sources, load_sources
from researchlib.web import search_pages
from researchlib.web.queries import Scope


def by_article(conn, sources, words: str) -> list[dict]:
    """「按文章看」的第一页，字段和按段落的一样。"""
    found = search_articles(conn, words, Scope(source_ids=[source.id for source in sources]), sources)
    authors = {source.id: source.author for source in sources}
    return [
        {
            "url": f"/articles/{hit.article_id}?chunk={hit.passages[0].ord}", "author": authors[hit.source_id],
            "title": hit.title, "words": html.escape(hit.passages[0].body[:200]),
        }
        for hit in found.hits
    ]


def first_page(conn, settings, sources, words: str) -> list[dict]:
    """和网页同一条路排出来的第一页。改了 _passages 的参数，要拿新旧两版比时这里跟着改。"""
    scope = Scope(source_ids=[source.id for source in sources])
    page = search_pages._passages(conn, settings, sources, scope, {"q": words}, words, 1, False)
    return page["passages"] if page else []


def asked(conn, sources, words: str) -> list[dict]:
    """问库读的原文，先后按分数，字段和第一页的一样。"""
    form = {"id": "free", "slots": {"question": words}}
    found = gather(conn, form, Scope(source_ids=[source.id for source in sources]), sources, purpose="deep")
    authors = {source.id: source.author for source in sources}
    return [
        {
            "url": f"/articles/{passage.article_id}?chunk={passage.ord}", "author": authors[passage.source_id],
            "title": passage.title, "words": html.escape(passage.body[:200]),
        }
        for passage in found.passages
    ]


def place(passage: dict) -> str:
    found = re.search(r"/articles/(\d+)\?chunk=(\d+)", passage["url"])
    return f"{found[1]}.{found[2]}" if found else passage["url"]


def told(words) -> str:
    """先摆出来的几句，不带收着的，画线的写在【】里。"""
    # 配的中文（〔收入〕）写在收起来的话里头，也是 span，不先去掉，下一行会停在它那里，把后半句当成摆出来的。
    text = re.sub(r'<span class="gloss">[^<]*</span>', "", str(words))
    text = re.sub(r'<(p|span|tr|div) class="(?:[a-z]++ )*+rest".*?</\1>', "", text, flags=re.S)
    text = re.sub(r"<(/?)mark[^>]*>", lambda mark: "】" if mark[1] else "【", text)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text))).strip()


def changed(words: str, now: list[dict], before: list[dict]) -> None:
    """加进来的写它现在排第几，挤掉的写它原来排第几。"""
    had, has = {place(passage) for passage in before}, {place(passage) for passage in now}
    print(f"\n== {words}（{len(before)} 段换了 {len(had - has)} 段）")
    for sign, page, others in (("+", now, had), ("-", before, has)):
        for number, passage in enumerate(page, 1):
            if place(passage) not in others:
                print(f"{sign}{number:2d}. {place(passage)} {passage['author']}《{passage['title']}》")
                print("     " + told(passage["words"]))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("words", nargs="*", help="要搜的词，一个参数一次搜索")
    parser.add_argument("--file", type=Path, help="问题清单（tools/quality_eval/queries.json 的样子）")
    parser.add_argument("--companies", action="store_true", help="公司表里每家的名字各搜一遍")
    parser.add_argument("--ids", action="store_true", help="一个词一行，只写编号")
    parser.add_argument("--ask", action="store_true", help="问库会读的，不是第一页")
    parser.add_argument("--articles", action="store_true", help="按文章看的第一页")
    parser.add_argument("--without", default="", help="去掉这个来源再搜一遍，只印它带进来的和挤掉的")
    parser.add_argument("--top", type=int, default=10, help="印前几条")
    args = parser.parse_args()
    listed = [words for part in json.loads(args.file.read_text()).values() for words in part] if args.file else []
    settings = Settings.from_env()
    sources = enabled_sources(load_sources(settings.sources_path))
    with db.connect(settings) as conn:
        db.ensure_search_session(conn)
        conn.execute("SET default_transaction_read_only = on")
        if args.companies:
            listed += [row["name_zh"] for row in load_company_rows(conn)]
        conn.commit()

        def run(words: str, within) -> list[dict]:
            if args.articles:
                page = by_article(conn, within, words)
            else:
                page = asked(conn, within, words) if args.ask else first_page(conn, settings, within, words)
            conn.commit()
            return page[: args.top]

        for words in [*args.words, *listed]:
            page = run(words, sources)
            if args.without:
                changed(words, page, run(words, [source for source in sources if source.id != args.without]))
                continue
            if args.ids:
                about, aside = (
                    " ".join(place(passage) for passage in page if bool(passage.get("aside")) is apart)
                    for apart in (False, True)
                )
                print(f"{words}：{about}" + (f" | {aside}" if aside else ""))
                continue
            print(f"\n== {words}")
            for number, passage in enumerate(page, 1):
                print(f"{number:2d}. {place(passage)} {passage['author']}《{passage['title']}》")
                if passage.get("zh"):  # 英文的财报，网页上译文在前
                    print("    译文：" + " ".join(passage["zh"]))
                print("    " + told(passage["words"]))


if __name__ == "__main__":
    main()
