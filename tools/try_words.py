"""临时：一句话按哪几个词去找，改前改后各切一遍，只印变了的。合并前删掉。

PYTHONPATH=…/src python tools/try_words.py 清单…（titles 是文章标题里的短语，asked 是网站上问过的，别的是文件名）
"""
import importlib.util
import re
import sys
import time
from multiprocessing import Pool
from pathlib import Path

from researchlib import db, query_words, retrieval
from researchlib.company_seed import ALIAS_RULES
from researchlib.config import Settings
from researchlib.mentions import load_company_rows
from researchlib.sources import enabled_sources, load_sources
from researchlib.visibility import visible_sql

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("try_old", HERE / "try_old.py")
old_words = importlib.util.module_from_spec(spec)
sys.modules["try_old"] = old_words
spec.loader.exec_module(old_words)


def texts(conn, name: str) -> list[str]:
    if name == "asked":
        rows = conn.execute("SELECT DISTINCT question FROM llm_answers ORDER BY question").fetchall()
        return [row["question"].replace("\n", " ")[:80] for row in rows]
    if name != "titles":
        return [line for line in (HERE / name).read_text().split("\n") if line.strip()]
    where = visible_sql()
    rows = conn.execute(f"SELECT title FROM articles WHERE {where} ORDER BY md5(id::text)").fetchall()
    return list(dict.fromkeys(
        part for row in rows for part in re.findall(r"[\u3400-\u9fff]+", row["title"] or "") if 2 <= len(part) <= 8
    ))[:4000]


def read(asked: list[str]) -> list[tuple[str, str, str, str, str]]:
    settings = Settings.from_env()
    sources = enabled_sources(load_sources(settings.sources_path))
    found = []
    with db.connect(settings) as conn:
        db.ensure_search_session(conn)
        conn.execute("SET default_transaction_read_only = on")
        conn.commit()
        was = load_company_rows(conn)
        now = [{**row, "alias_rules": ALIAS_RULES.get(row["name_zh"], {})} for row in was]
        for text in asked:
            pair, left = [], ""
            for module, rows, by_line in (query_words, now, True), (query_words, now, False), (old_words, was, False):
                retrieval.query_words = module
                query_words.BY_LINE = by_line
                terms = retrieval.analyze(conn, text, sources, company_rows=rows, literal=True).terms
                conn.commit()
                pair.append("、".join(
                    f"{'＊' if term.kind == 'company' else ''}{term.text} {term.df}" for term in terms))
                if module is query_words and not any(term.kind == "company" for term in terms):
                    left = text.lower()
                    for term in sorted((term.text.lower() for term in terms), key=len, reverse=True):
                        left = left.replace(term, "·")
            found.append((text, pair[2], pair[1], left.strip("· "), pair[0]))
    return found


if __name__ == "__main__":
    began = time.time()
    with Pool(4) as pool:
        for name in sys.argv[1:]:
            with db.connect(Settings.from_env()) as conn:
                asked = texts(conn, name)
            parts = pool.map(read, [asked[at::4] for at in range(4)])
            found = sorted((row for part in parts for row in part), key=lambda row: asked.index(row[0]))
            changed = [row for row in found if row[1] != row[2]]
            print(f"== {name} 一共 {len(found)} 变了 {len(changed)}，{time.time() - began:.0f} 秒", flush=True)
            for text, was, now, _left, _line in changed:
                print(f"{text}：{was} → {now}")
            print("按行：")
            for text, _was, now, _left, line in found:
                if line != now:
                    print(f"{text}：{now} ⇒ {line}")
            lost = [f"{text}[{left}]" for text, _was, _now, left, _line in found if left]
            print("改后还丢字的", len(lost), " ".join(lost[:60]), flush=True)
