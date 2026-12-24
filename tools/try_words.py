"""临时：一句话按哪几个词去找，改前改后各跑一遍，只印变了的。合并前删掉。run 存哪里 清单… | cmp 旧 新"""
import json
import sys
from pathlib import Path


def run(out: str, *lists: str) -> None:
    from researchlib import db, retrieval
    from researchlib.config import Settings
    from researchlib.mentions import load_company_rows
    from researchlib.sources import enabled_sources, load_sources

    settings = Settings.from_env()
    sources = enabled_sources(load_sources(settings.sources_path))
    got = {}
    with db.connect(settings) as conn:
        db.ensure_search_session(conn)
        conn.execute("SET default_transaction_read_only = on")
        conn.commit()
        companies = load_company_rows(conn)
        for name in lists:
            for asked in Path(__file__).with_name(name).read_text().split("\n"):
                if not asked.strip():
                    continue
                query = retrieval.analyze(conn, asked, sources, company_rows=companies, literal=True)
                got[asked] = [
                    ("＊" if term.kind == "company" else "") + f"{term.text} {term.df}" for term in query.terms]
                conn.commit()
    Path(out).write_text(json.dumps(got, ensure_ascii=False))


def cmp(was: str, now: str) -> None:
    old, new = (json.loads(Path(path).read_text()) for path in (was, now))
    changed = [asked for asked in new if old[asked] != new[asked]]
    print("一共", len(new), "变了", len(changed))
    for asked in changed:
        print(f"{asked}：{'、'.join(old[asked])} → {'、'.join(new[asked])}")
    lost = []
    for asked in new:
        rest = asked.lower()
        if any(term.startswith("＊") for term in new[asked]):
            continue
        for term in sorted((term.rsplit(" ", 1)[0].lower() for term in new[asked]), key=len, reverse=True):
            rest = rest.replace(term, "·")
        if rest.strip("· "):
            lost.append(f"{asked}[{rest}]")
    print("改后还丢字的", len(lost), " ".join(lost))


if __name__ == "__main__":
    {"run": run, "cmp": cmp}[sys.argv[1]](*sys.argv[2:])
