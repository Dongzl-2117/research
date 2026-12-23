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

--ids 一个词一行，只写「文章.起始块号」；不带就把每条先摆出来的几句也印出来。
存在库里的（谈得多深、讲没讲机制）用的都是线上算好的，改了那几样的规则在这里看不出来。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from researchlib import db
from researchlib.config import Settings
from researchlib.retrieval import search_fragments
from researchlib.sources import OFFICIAL_KINDS, enabled_sources, load_sources
from researchlib.web import search_pages
from researchlib.web.queries import Scope


def first_page(conn, sources, words: str) -> list:
    """照 search_pages._passages 的办法排好的第一页：[(片段, 先摆的几句)]。"""
    found = search_fragments(
        conn, words, Scope(source_ids=[source.id for source in sources]), sources, limit=search_pages.PAGE_SIZE
    )
    official = {source.id for source in sources if source.kind in OFFICIAL_KINDS}
    groups = found.query.snippet_groups()
    fragments = search_pages._own_words(conn, sources, found.fragments)
    laid = [(f, search_pages.excerpt(f, groups, filing=f.source_id in official)) for f in fragments]
    return search_pages._best_first(laid, official)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("words", nargs="*", help="要搜的词，一个参数一次搜索")
    parser.add_argument("--file", type=Path, help="问题清单（tools/quality_eval/queries.json 的样子）")
    parser.add_argument("--ids", action="store_true", help="一个词一行，只写编号")
    parser.add_argument("--top", type=int, default=10, help="印前几条")
    args = parser.parse_args()
    listed = [words for part in json.loads(args.file.read_text()).values() for words in part] if args.file else []
    settings = Settings.from_env()
    sources = enabled_sources(load_sources(settings.sources_path))
    with db.connect(settings) as conn:
        db.ensure_search_session(conn)
        conn.execute("SET default_transaction_read_only = on")
        conn.commit()
        for words in [*args.words, *listed]:
            page = first_page(conn, sources, words)[: args.top]
            conn.commit()
            if args.ids:
                print(f"{words}：" + " ".join(f"{f.article_id}.{f.first}" for f, _shown in page))
                continue
            print(f"\n== {words}")
            for number, (fragment, shown) in enumerate(page, 1):
                print(f"{number:2d}. {fragment.article_id}.{fragment.first} {fragment.score:.2f} 《{fragment.title}》")
                print("    " + shown.text.replace("\n", "\n    "))


if __name__ == "__main__":
    main()
