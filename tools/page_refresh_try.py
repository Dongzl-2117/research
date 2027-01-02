"""试「只改受影响的几句」：把在用的一页里引了某天以后资料的句子拿掉，当成那天的老页面，再拿那天以后的资料去补。

拿掉的句子就是考卷：从头写的时候觉得该写进去的。只读，不存页面；要调模型。
    python tools/page_refresh_try.py 美团 2026-09-01 [--sift low] [--only-sift] [--near 6] > 结果.json
"""

import argparse
import copy
import json
import sys
import time
from datetime import UTC, datetime

from researchlib import embeddings
from researchlib.company_page import edit, material, news, refresh, store, write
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
    parser.add_argument("company")
    parser.add_argument("since")
    parser.add_argument("--sift", default="low")
    parser.add_argument("--amend", default="high")
    parser.add_argument("--near", type=int, default=refresh.NEAREST)
    parser.add_argument("--only-sift", action="store_true")
    args = parser.parse_args()
    write.EFFORT.update(sift=args.sift, amend=args.amend)
    refresh.NEAREST = args.near
    settings = Settings.from_env()
    zone = settings.display_timezone
    conn = prepare(settings)
    embeddings.configure(settings)
    sources = enabled_sources(load_sources(settings.sources_path))
    company = conn.execute("SELECT * FROM companies WHERE name_zh = %s", (args.company,)).fetchone()
    since = datetime.fromisoformat(args.since).replace(tzinfo=SHANGHAI).astimezone(UTC)
    row = store.latest(conn, company["id"])
    sources_of = store.passages(conn, row["cited"], zone)
    late = {one["id"] for one in conn.execute(
        "SELECT id FROM articles WHERE id = ANY(%s) AND published_at > %s",
        (list({one["article_id"] for one in row["cited"]}), since))}
    body, gone = strip(row["body"], late)
    ids = news.articles(conn, company["id"], sources, since=since, by="published_at")
    items = [*news.passages(conn, company, sources, ids, zone),
             *news.papers(conn, company, zone, since=since, by="published_at")]
    table = material.years_table(books.load(conn, company_id=company["id"]))
    hands = edit.by_hand(conn, company["id"])
    conn.commit()
    asker = write.Asker(settings, lambda text: print(text, file=sys.stderr))
    page = refresh.lay_out(body, sources_of)
    started = time.monotonic()
    asked = refresh.pair(company["name_zh"], items, page.lines, embeddings.embed_texts)
    lined = time.monotonic() - started
    found = refresh.sift(asker.ask, asked)
    out = {"company": company["name_zh"], "page": row["id"], "late": len(late), "gone": gone, "articles": len(ids),
           "items": len(items), "asked": [{"article_id": one.item["article_id"], "ord": one.item["ord"],
                                           "title": one.item["title"], "chars": len(one.item["text"]),
                                           **found.get(at, {})} for at, one in enumerate(asked)],
           "sift_cost": asker.stats()["dollars"], "embed_s": round(lined, 1)}
    if not args.only_sift:
        before = ["".join(paras[at] for paras, at, _ in refresh.slots(page.body))]
        done = refresh.amend(asker.ask, company["name_zh"], page,
                             [{**asked[at].item, **one} for at, one in sorted(found.items())],
                             today=datetime.now(SHANGHAI).date(), table=table, by_hand=hands)
        out.update(done=done, before=len(before[0]), after=sum(len(p[a]) for p, a, _ in refresh.slots(page.body)),
                   refs={n: f"{one['article_id']}#{one['ord']} {one['date']} {one['author']}"
                         for n, one in page.numbered.items.items()},
                   body=page.body)
        store.check(page.body)
    out["stats"] = asker.stats()
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
