"""在别的机器上搭一个像线上的小库：量页面、看执行计划、比改前改后用。只读线上，不花钱。

行数、元数据、判断、提及全和线上一样，查询计划才一样；占地方的只带一小份：正文只留开头两千字，抽到的文章（--articles
篇，一半有译文）和 --companies 这几家判断引的段落留全文。问答记录、设置、向量不带。

    python tools/sample_db.py dump /data/tmp/sample.tar.xz
    DATABASE_URL=… python tools/sample_db.py load sample.tar.xz     # 先跑过 db.prepare 的空库

文章原文是别人的：文件放在临时目录，不进仓库，用完删掉。
"""

from __future__ import annotations

import argparse
import io
import os
import tarfile

import psycopg

# 整张带走的。别的表（问答、设置、失败记录、改动留底、向量）不带。
WHOLE = ("sources", "companies", "article_mentions", "company_views", "article_digests", "company_theses",
         "company_pages", "company_reports", "thesis_words", "filing_words", "filing_ledger", "quote_chinese",
         "quote_blocks", "filing_chinese", "doc_tree", "linked_videos", "article_files")
# 抽到的文章才带的。
PICKED = ("article_translations", "article_images", "article_chunks", "chunk_mechanism", "link_targets")
SHORT = 2000


def _columns(conn, table: str) -> list[str]:
    return [name for (name,) in conn.execute(
        "SELECT attname FROM pg_attribute WHERE attrelid = %s::regclass AND attnum > 0 AND NOT attisdropped"
        " AND attgenerated = '' ORDER BY attnum", (table,))]


def dump(path: str, articles: int, companies: list[int]) -> None:
    with psycopg.connect(os.environ["DATABASE_URL"], options="-c default_transaction_read_only=on -c jit=off") as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        picked = [row[0] for row in conn.execute(
            "(SELECT article_id FROM article_translations WHERE lang = 'zh' ORDER BY md5(article_id::text) LIMIT %(n)s)"
            " UNION (SELECT id FROM articles WHERE raw_meta->>'hidden' IS NULL AND length(body_md) < 200000"
            " ORDER BY md5(id::text) LIMIT %(n)s) UNION SELECT unnest(%(more)s::bigint[])",
            {"n": articles // 2, "more": [22209]})]
        with tarfile.open(path, "w:xz", preset=3) as out:
            for table in (*WHOLE, "articles", *PICKED):
                names = _columns(conn, table)
                shown = ", ".join(
                    f"CASE WHEN id = ANY(ARRAY{picked}) THEN {name} ELSE left({name}, {SHORT}) END"
                    if table == "articles" and name in ("body_md", "body_text", "ocr_text") else name for name in names)
                where = ""
                if table in ("article_chunks", "chunk_mechanism"):
                    where = (f" t WHERE article_id = ANY(ARRAY{picked}) OR EXISTS (SELECT 1 FROM company_views v"
                             f" WHERE v.article_id = t.article_id AND v.chunk_ord = t.ord"
                             f" AND v.company_id = ANY(ARRAY{companies}))")
                elif table in PICKED and "article_id" in names:
                    where = f" WHERE article_id = ANY(ARRAY{picked})"
                held = io.BytesIO()
                with conn.cursor().copy(f"COPY (SELECT {shown} FROM {table}{where}) TO STDOUT") as rows:
                    for part in rows:
                        held.write(part)
                info = tarfile.TarInfo(f"{table}|{','.join(names)}")
                info.size = held.tell()
                held.seek(0)
                out.addfile(info, held)
                print(f"{table:22s} {info.size / 1e6:8.1f} MB", flush=True)
    print(f"{path}  {os.path.getsize(path) / 1e6:.1f} MB，抽到 {len(picked)} 篇")


def load(path: str) -> None:
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn, tarfile.open(path) as held:
        for name in ("punctuation_ignore", "seg_with_duality", "multi_short"):
            conn.execute(f"SET zhparser.{name} = on")
        conn.execute("SET session_replication_role = replica")
        for info in held:
            table, names = info.name.split("|")
            conn.execute(f"DELETE FROM {table}")
            with conn.cursor().copy(f"COPY {table} ({names}) FROM STDIN") as rows:
                rows.write(held.extractfile(info).read())
        conn.commit()
        conn.autocommit = True
        conn.execute("VACUUM ANALYZE")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("what", choices=("dump", "load"))
    parser.add_argument("path")
    parser.add_argument("--articles", type=int, default=240)
    parser.add_argument("--companies", type=int, nargs="*", default=[28, 23])
    args = parser.parse_args()
    if args.what == "dump":
        dump(args.path, args.articles, args.companies)
    else:
        load(args.path)


if __name__ == "__main__":
    main()
