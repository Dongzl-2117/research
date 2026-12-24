"""临时：分支的代码在正式库上排出来的前 8 段，重排前、重排后各一行，只写编号；再量重排多花多少。看完就删。"""

import logging
import statistics
import sys
import time
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from search_first_page import first_page, place

from researchlib import db, rerank
from researchlib.config import Settings
from researchlib.sources import enabled_sources, load_sources


class Late(logging.Handler):
    said: list[str] = []

    def emit(self, record):
        self.said.append(record.getMessage())


def main() -> None:
    asked = [line.strip() for line in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines() if line.strip()]
    logging.getLogger("researchlib.rerank").addHandler(Late())
    settings = Settings.from_env()
    sources = enabled_sources(load_sources(settings.sources_path))
    reader = rerank.load()
    if reader is None:
        raise SystemExit(f"模型装不上：{Late.said}")
    spent = {"头一次": [], "不重排": [], "重排": []}
    read = []

    def noted(question, passages):
        read.append((question, len(passages)))
        return reader(question, passages)

    def search(conn, words, kind, scorer):
        rerank.use_scorer(scorer)
        reader._known.clear()
        began = time.perf_counter()
        page = first_page(conn, settings, sources, words)
        spent[kind].append(time.perf_counter() - began)
        conn.commit()
        return " ".join(place(passage) for passage in page[:8])

    with db.connect(settings) as conn:
        db.ensure_search_session(conn)
        conn.execute("SET default_transaction_read_only = on")
        conn.commit()
        first_page(conn, settings, sources, "开市客")
        conn.commit()
        for number, words in enumerate(asked):
            search(conn, words, "头一次", noted)
            before = search(conn, words, "不重排", None)
            after = search(conn, words, "重排", noted)
            said = f" 读「{read[-1][0]}」" if read and read[-1][0] != words else ""
            line = f"{number} {before} / {after}{said}"
            print(line, f"|{zlib.crc32(line.encode()) % 9973}", flush=True)
    for kind, took in spent.items():
        ranked = sorted(took)
        print(f"{kind}：中位 {statistics.median(took):.2f} 秒，九成以内 {ranked[int(len(ranked) * 0.9)]:.2f}，"
              f"最慢 {ranked[-1]:.2f}")
    more = [slow - fast for fast, slow in zip(spent["不重排"], spent["重排"], strict=True)]
    print(f"重排多花：中位 {statistics.median(more):.2f} 秒，最多 {max(more):.2f}；一次读 "
          f"{statistics.median(count for _question, count in read):.0f} 段；没读完 {len(Late.said)} 次")


if __name__ == "__main__":
    main()
