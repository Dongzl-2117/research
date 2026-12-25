"""「公司自述」「公司说」、搜索里答的五样，只重跑「对着后来的几份再看一遍」那一步（in_their_words.renewed）。只印，不存。

改了那一步的说明（RENEW）先拿它比：摆着的是同一批，看得出这回认出哪几处过时、换成了哪一句。✗ 是认为过时的，○ 是对过、没
变的，· 是最新一份里的、不用对。--before 是看那个时候摆着的，
拿手工换过的那几处当考题：12-25 晚上换下来的四十几处，19:05 以前都还摆着。一家一样一到两美分。

    python tools/quality_eval/later_words.py 英特尔 美团                             # 公司自述
    python tools/quality_eval/later_words.py --only subjects --before 2026-12-25T19:05 美团
    python tools/quality_eval/later_words.py --dry-run 英特尔                        # 只列读哪几份、问哪几处，不调模型
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from zoneinfo import ZoneInfo

from researchlib.config import Settings
from researchlib.db import connect
from researchlib.filings import books, in_their_words, on_subjects, on_theses
from researchlib.filings.in_their_words import Passage
from researchlib.web.present import day_key

PARTS = {"words": in_their_words, "theses": on_theses, "subjects": on_subjects}


def shown_then(conn, table: str, company_id: int, before: datetime | None, zone: str) -> list[dict]:
    """那个时候摆着的几处。#606 以前存的没记哪天出的，补上。"""
    row = conn.execute(
        f"SELECT words FROM {table} WHERE company_id = %s AND status = 'ok' AND created_at < coalesce(%s, now())"
        " ORDER BY created_at DESC, id DESC LIMIT 1", (company_id, before)).fetchone()
    words = row["words"] if row else []
    ids = [one["article_id"] for one in words]
    dates = {one.id: day_key(one.published_at, zone)
             for load in (books.load, books.papers) for one in load(conn, article_ids=ids)}
    return [{**one, "date": dates[one["article_id"]]} for one in words if one["article_id"] in dates]


def main() -> None:
    parser = argparse.ArgumentParser(description="摆着的几处，对着后来的几份再看一遍（调模型，不存）")
    parser.add_argument("companies", nargs="+", help="公司中文名")
    parser.add_argument("--only", choices=list(PARTS), default="words", help="看哪一样，不写是公司自述")
    parser.add_argument("--before", help="看这个时候（北京时间，2026-12-25T19:05）摆着的，不写是现在的")
    parser.add_argument("--dry-run", action="store_true", help="只列读哪几份、问哪几处，不调模型")
    args = parser.parse_args()
    settings, part = Settings.from_env(), PARTS[args.only]
    zone = settings.display_timezone
    before = datetime.fromisoformat(args.before).replace(tzinfo=ZoneInfo(zone)) if args.before else None
    asked: list[tuple[str, list[dict], list[Passage]]] = []
    with connect(settings) as conn:
        for name in args.companies:
            company_id = conn.execute("SELECT id FROM companies WHERE name_zh = %s", (name,)).fetchone()["id"]
            asked.append((name, shown_then(conn, part.TABLE, company_id, before, zone),
                          in_their_words.since_the_year(conn, company_id)))

    def again(one: tuple[str, list[dict], list[Passage]]) -> tuple[list[dict], dict, list[str], dict]:
        usage: dict = {}
        return *in_their_words.renewed(
            settings, one[0], one[1], {}, one[2], usage, called=part.CALLED, retitle=part is in_their_words), usage

    with ThreadPoolExecutor(8) as pool:
        answers = [(words, {}, [], {}) for _name, words, _after in asked] if args.dry_run else pool.map(again, asked)
        for (name, words, after), (now, why, wrong, usage) in zip(asked, answers, strict=True):
            size = Counter()
            for one in after:
                size[f"{one.filing.title}（{day_key(one.filing.published_at, zone)}）"] += len(one.text)
            print(f"\n==== {name}：摆着 {len(words)} 处 {json.dumps(usage)}\n后来的："
                  f"{'、'.join(f'{one} {many:,} 字' for one, many in size.items()) or '没有'}")
            left = {one["said"]: one for one in why.get("left", ())}
            look = {one["said"]: one["look"] for one in why.get("looked", ())}
            fresh = {one["said"]: one for one in now}
            for one in words:
                was = left.get(one["said"])
                print(f" {'✗' if was else '○' if one['said'] in look else '·'} "
                      f"{in_their_words._dated(one)}【{one['name']}】{one['said']}")
                if look.get(one["said"]):
                    print(f"     {look[one['said']]}")
                if was and was["now"]:
                    new = fresh[was["now"]]
                    print(f"   → {in_their_words._dated(new)}【{new['name']}】{new['said']}")
            for one in wrong:
                print(f" ! {one}")


if __name__ == "__main__":
    main()
