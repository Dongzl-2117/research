"""临时：问话里少见的词是由哪几截并起来的、第一页写没写着它。合并前删掉。

PYTHONPATH=…/src python tools/try_terms.py 清单…
"""
import sys
import time
from multiprocessing import Pool
from pathlib import Path

from researchlib import db, query_words, retrieval
from researchlib.company_seed import ALIAS_RULES
from researchlib.config import Settings
from researchlib.mentions import load_company_rows
from researchlib.retrieval import Scope
from researchlib.sources import enabled_sources, load_sources

HERE = Path(__file__).resolve().parent
RARE = 150


def texts(conn, name):
    if name == "asked":
        rows = conn.execute("SELECT DISTINCT question FROM llm_answers ORDER BY question").fetchall()
        return [row["question"].replace("\n", " ")[:80] for row in rows]
    return [line.split("=")[0] for line in (HERE / name).read_text().split("\n") if line.strip()]


def read(asked):
    settings = Settings.from_env()
    sources = enabled_sources(load_sources(settings.sources_path))
    scope = Scope(source_ids=[source.id for source in sources])
    calls, words = [], query_words.words
    counts = {}

    def recorded(pieces, written, *given, **more):
        found = words(pieces, written, *given, **more)
        calls.append((list(pieces), found, {piece.text: written(piece.text) for piece in pieces}))
        return found

    query_words.words = recorded
    out = []
    with db.connect(settings) as conn:
        db.ensure_search_session(conn)
        conn.execute("SET default_transaction_read_only = on")
        conn.commit()
        rows = [{**row, "alias_rules": ALIAS_RULES.get(row["name_zh"], {})} for row in load_company_rows(conn)]
        total, _ = retrieval._corpus_stats(conn)
        for text in asked:
            calls.clear()
            query = retrieval.analyze(conn, text, sources, company_rows=rows, literal=True)
            conn.commit()
            made = {}
            for pieces, found, seen in calls:
                counts.update(seen)
                for token in found:
                    for left in range(len(pieces)):
                        for right in range(left + 1, len(pieces) + 1):
                            if "".join(piece.text for piece in pieces[left:right]) == token:
                                made.setdefault(token, pieces[left:right])
            terms = [term for term in query.terms if term.kind == "word" and not term.aside and term.group >= 0]
            rare = [term for term in terms if term.df <= RARE and not term.person]
            if not rare:
                continue
            said = []
            for term in terms:
                parts = made.get(term.text, [])
                how = "" if len(parts) < 2 else "(" + " ".join(
                    f"{part.text}/{part.kind}{'' if part.single else counts.get(part.text, '')}" for part in parts) + ")"
                said.append(f"{term.text}{how}{term.df}")
            where = ""
            shown = retrieval.search_fragments(conn, text, scope, sources, limit=20)
            conn.commit()
            for term in rare:
                marks = "".join(
                    "●" if term.text in fragment.text or term.text in (fragment.title or "") else "○"
                    for fragment in shown.fragments)
                where += f" {term.text}{marks[:10]}{marks.count('●')}"
            company = "＊" if query.companies else ""
            out.append(f"{company}{text} | {' '.join(said)} |{where}")
    return out


if __name__ == "__main__":
    began = time.time()
    settings = Settings.from_env()
    with db.connect(settings) as conn:
        given = list(dict.fromkeys(text for name in sys.argv[1:] for text in texts(conn, name)))
    with Pool(4) as pool:
        lines = [line for part in pool.map(read, [given[at::4] for at in range(4)]) for line in part]
    place = {text: at for at, text in enumerate(given)}
    lines.sort(key=lambda line: place.get(line.split(" | ")[0].lstrip("＊"), 0))
    print("\n".join(lines))
    print(f"{len(given)} 个问法，{len(lines)} 个有少见的词，{time.time() - began:.0f} 秒")
