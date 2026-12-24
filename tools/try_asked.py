"""临时：问话里认出来问的是哪样东西。一，拿名字套几种问法，看认全了没有；二，平常的问题里标了哪些。合并前删掉。

PYTHONPATH=…/src python tools/try_asked.py names:清单 清单…
"""
import sys
import time
from multiprocessing import Pool
from pathlib import Path

from researchlib import db, retrieval
from researchlib.config import Settings
from researchlib.mentions import load_company_rows
from researchlib.sources import enabled_sources, load_sources

HERE = Path(__file__).resolve().parent
FORMS = ("{}怎么赚钱", "为什么{}关店", "{}的护城河是什么", "{}和星巴克有什么区别")


def texts(conn, name):
    if name == "asked":
        rows = conn.execute("SELECT DISTINCT question FROM llm_answers ORDER BY question").fetchall()
        return [row["question"].replace("\n", " ")[:80] for row in rows]
    return [line.split("=")[0].strip() for line in (HERE / name).read_text().split("\n") if line.strip()]


def read(given):
    settings = Settings.from_env()
    sources = enabled_sources(load_sources(settings.sources_path))
    out = []
    with db.connect(settings) as conn:
        db.ensure_search_session(conn)
        conn.execute("SET default_transaction_read_only = on")
        conn.commit()
        rows = load_company_rows(conn)
        for text in given:
            query = retrieval.analyze(conn, text, sources, company_rows=rows, literal=True)
            conn.commit()
            named = [(term.text, term.df) for term in query.terms if term.named]
            others = [(term.text, term.df) for term in query.terms if not term.named and not term.aside and term.kind == "word"]
            out.append((text, bool(query.companies or query.authors), named, others))
    return out


def run(pool, given):
    place = {text: at for at, text in enumerate(given)}
    found = [one for part in pool.map(read, [given[at::4] for at in range(4)]) for one in part]
    return sorted(found, key=lambda one: place[one[0]])


if __name__ == "__main__":
    began = time.time()
    with db.connect(Settings.from_env()) as conn:
        lists = {name: list(dict.fromkeys(texts(conn, name.removeprefix("names:")))) for name in sys.argv[1:]}
    with Pool(4) as pool:
        for key, given in lists.items():
            if not key.startswith("names:"):
                print(f"== {key} {len(given)}")
                for text, known, named, others in run(pool, given):
                    if named:
                        told = " ".join(f"【{word}】{df}" for word, df in named)
                        rest = " ".join(f"{word}{df}" for word, df in others)
                        print(f"{'＊' if known else ''}{text} | {told} {rest}")
                continue
            bare = {text: (known, named, others) for text, known, named, others in run(pool, given)}
            free = [name for name in given if not bare[name][0]]
            print(f"== {key} {len(given)}，不在公司表里的 {len(free)}")
            missed = {}
            for form in FORMS:
                for text, _known, named, others in run(pool, [form.format(name) for name in free]):
                    name = next(one for one in free if form.format(one) == text)
                    left = name.lower()
                    for word, _df in named:
                        left = left.replace(word.lower(), "")
                    if left.strip(" ·-"):
                        missed.setdefault(name, []).append((form, named, others, left))
            for name, lost in missed.items():
                form, named, others, left = lost[0]
                told = " ".join(f"【{word}】{df}" for word, df in named)
                rest = " ".join(f"{word}{df}" for word, df in others)
                print(f"{name} {len(lost)}/{len(FORMS)} 剩「{left}」 {told} {rest}")
            print(f"认全的 {len(free) - len(missed)}，没认全的 {len(missed)}")
    print(f"{time.time() - began:.0f} 秒")
