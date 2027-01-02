"""试「只改受影响的几句」：把在用的一页里引了某天以后资料的句子拿掉，当成那天的老页面，再拿那天以后的资料去补。

拿掉的句子就是考卷：从头写的时候觉得该写进去的。只读，不存页面；要调模型。
    python tools/page_refresh_try.py 2026-09-01 [美团 …] [--sift low] [--only-sift] [--near 6] > 结果.jsonl
"""

import argparse
import copy
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

from researchlib import embeddings
from researchlib.company_page import edit, keep_up, material, news, refresh, store, write
from researchlib.company_page.crosscheck import SENTENCE
from researchlib.config import Settings
from researchlib.db import prepare
from researchlib.filings import books
from researchlib.sources import enabled_sources, load_sources
from researchlib.textutil import SHANGHAI


def strip(body, late: set[int]):
    """(老页面, 拿掉的句子)。"""
    body, gone = copy.deepcopy(body), []
    for paras, at, label in refresh.slots(body):
        kept = []
        for one in SENTENCE.findall(paras[at]):
            cited = {spot[0] for _, url in store.LINK.findall(one) if (spot := store.spot(url))}
            if cited & late:
                gone.append({"label": label, "text": store.LINK.sub(r"\1", one), "cited": sorted(cited & late)})
            else:
                kept.append(one)
        paras[at] = "".join(kept)
    body["lead"] = [one for one in body["lead"] if one] or ["（开头）"]
    for section in body["sections"]:
        if section["kind"] == "picks":
            for group in section["items"]:
                group["articles"] = [one for one in group["articles"] if one["article_id"] not in late]
            section["items"] = [one for one in section["items"] if one["articles"]]
        elif section["kind"] == "blocks":
            for item in section["items"]:
                for part in item["parts"]:
                    part["paras"] = [one for one in part["paras"] if one.strip()]
                item["parts"] = [one for one in item["parts"] if one["paras"]]
            section["items"] = [one for one in section["items"] if one["parts"]]
        else:
            rows = section["items"] if section["kind"] == "voices" else section["notes"]
            for one in rows:
                one["paras"] = [text for text in one["paras"] if text.strip()]
            rows[:] = [one for one in rows if one["paras"]]
    body["sections"] = [one for one in body["sections"] if one.get("items") or one.get("notes")]
    return body, gone


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("since")
    parser.add_argument("companies", nargs="*", help="不写就是那天以后有新资料的全部公司")
    parser.add_argument("--sift", default=write.EFFORT["sift"])
    parser.add_argument("--amend", default=write.EFFORT["amend"])
    parser.add_argument("--review", default=write.EFFORT["review"])
    parser.add_argument("--near", type=int, default=refresh.NEAREST)
    parser.add_argument("--only-sift", action="store_true")
    parser.add_argument("--skip", action="append", default=[])
    args = parser.parse_args()
    write.EFFORT.update(sift=args.sift, amend=args.amend, review=args.review)
    refresh.NEAREST = args.near
    settings = Settings.from_env()
    zone, today = settings.display_timezone, datetime.now(SHANGHAI).date()
    conn = prepare(settings)
    embeddings.configure(settings)
    sources = enabled_sources(load_sources(settings.sources_path))
    since = datetime.fromisoformat(args.since).replace(tzinfo=SHANGHAI).astimezone(UTC)
    jobs, asked = [], []
    started = time.monotonic()
    for company in conn.execute("SELECT * FROM companies ORDER BY id").fetchall():
        name = company["name_zh"]
        row = store.latest(conn, company["id"])
        if not row or name in args.skip or args.companies and name not in args.companies:
            continue
        ids = news.articles(conn, company["id"], sources, since=since, by="published_at")
        items = [*news.passages(conn, company, sources, ids, zone),
                 *news.papers(conn, company, zone, since=since, by="published_at")]
        if not items:
            continue
        late = {one["id"] for one in conn.execute(
            "SELECT id FROM articles WHERE id = ANY(%s) AND published_at > %s",
            (list({one["article_id"] for one in row["cited"]}), since))}
        body, gone = strip(row["body"], late)
        page = refresh.lay_out(body, store.passages(conn, row["cited"], zone))
        mine = refresh.pair(name, items, page.lines, _patient)
        jobs.append({"name": name, "page": page, "gone": gone, "row": row, "articles": len(ids), "at": len(asked),
                     "many": len(mine), "table": material.years_table(books.load(conn, company_id=company["id"])),
                     "hands": edit.by_hand(conn, company["id"]),
                     "authors": keep_up.writers(conn, company["id"], sources)})
        asked += mine
        conn.commit()
    lined = time.monotonic() - started
    sifter = write.Asker(settings, lambda text: print(text, file=sys.stderr, flush=True))
    found = refresh.sift(sifter.ask, asked)
    head = {"companies": len(jobs), "passages": len(asked), "chosen": len(found), "gather_s": round(lined, 1),
            "sift": sifter.stats(), "wall_s": round(time.monotonic() - started, 1)}
    print(json.dumps(head, ensure_ascii=False), flush=True)

    def work(job: dict) -> dict:
        span = range(job["at"], job["at"] + job["many"])
        fresh = [asked[at].item for at in span if at in found]
        out = {"company": job["name"], "page": job["row"]["id"], "gone": job["gone"], "articles": job["articles"],
               "asked": [{"from": _from(asked[at].item), "title": asked[at].item["title"],
                          "text": asked[at].item["text"], **found.get(at, {})} for at in span]}
        if args.only_sift or not fresh:
            return out
        page, asker = job["page"], write.Asker(settings, lambda text: print(text, file=sys.stderr, flush=True))
        out["before"] = sum(len(paras[at]) for paras, at, _ in refresh.slots(page.body))
        out["done"] = refresh.amend(asker.ask, job["name"], page, fresh, today=today, table=job["table"],
                                    by_hand=job["hands"], authors=job["authors"])
        out.update(after=sum(len(paras[at]) for paras, at, _ in refresh.slots(page.body)), body=page.body,
                   stats=asker.stats())
        store.check(page.body)
        return out

    with ThreadPoolExecutor(max_workers=8) as pool:
        for out in pool.map(work, jobs):
            print(json.dumps(out, ensure_ascii=False), flush=True)


def _patient(texts: list[str]) -> list[list[float]]:
    """别的线程也在用向量服务，忙的时候等一等。"""
    for wait in (5, 15, 30, 60):
        try:
            return embeddings.embed_texts(texts)
        except embeddings.EmbeddingError:
            time.sleep(wait)
    return embeddings.embed_texts(texts)


def _from(item: dict) -> str:
    return f"{item['article_id']}#{item['ord']} {item['date']} {item['author']}"


if __name__ == "__main__":
    main()
