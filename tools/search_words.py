"""一句话按哪几个词去找：一个问题一行，每个词后面是它在库里有多少块。只读，不调模型，在 Mac mini 的容器里跑。

词典里没有的词靠数库里的块认（researchlib/query_words.py），本机的库小、认不出来，要在正式库上看：

    curl -fsS https://raw.githubusercontent.com/Dongzl-2117/research/main/tools/search_words.py |
        docker compose exec -T app python - --why 能力圈 反内卷

--why 把数过的几截和各有多少块也印出来，末尾是这一句认词花的时间。
还没合的分支和线上的比，做法见 tools/search_first_page.py 开头，把那里的脚本换成这一个。
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from researchlib import db, retrieval
from researchlib.config import Settings
from researchlib.mentions import load_company_rows
from researchlib.sources import enabled_sources, load_sources


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("words", nargs="*", help="要搜的词，一个参数一次搜索")
    parser.add_argument("--file", type=Path, help="问题清单（tools/quality_eval/queries.json 的样子）")
    parser.add_argument("--why", action="store_true", help="印出数过的几截和花的时间")
    args = parser.parse_args()
    listed = [words for part in json.loads(args.file.read_text()).values() for words in part] if args.file else []
    settings = Settings.from_env()
    sources = enabled_sources(load_sources(settings.sources_path))
    with db.connect(settings) as conn:
        db.ensure_search_session(conn)
        conn.execute("SET default_transaction_read_only = on")
        conn.commit()
        companies = load_company_rows(conn)
        for words in [*args.words, *listed]:
            retrieval.reset_stats_cache()
            began = time.perf_counter()
            query = retrieval.analyze(conn, words, sources, company_rows=companies, literal=True)
            spent = (time.perf_counter() - began) * 1000
            conn.commit()
            print(f"{words}：" + " ".join(f"{term.text}（{term.df}）" for term in query.terms))
            if args.why:
                counted = [f"{key.partition(':')[2]} {found}" for key, (found, _at) in retrieval._df_cache.items()]
                print(f"    {'，'.join(counted)}；{spent:.0f} 毫秒")


if __name__ == "__main__":
    main()
