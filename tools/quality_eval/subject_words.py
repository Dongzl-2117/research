"""把公司答的五样和几块大的业务（filings/on_subjects.py，表 subject_words）各家最近一份印出来，逐处读。只读，不调模型。

改了提示词，先 research-filings-words --only subjects --draft --company 京东 试挑，再拿它看挑得好不好：换成同行还成立
吗，不点开读得懂吗，答的是不是这一样。读过的加 --promote 摆上去。

    python tools/quality_eval/subject_words.py                # 全部公司
    python tools/quality_eval/subject_words.py 京东 --why     # 连没留下的几处、为什么不留
"""

from __future__ import annotations

import argparse

from researchlib.config import Settings
from researchlib.db import connect
from researchlib.filings.on_subjects import NAMES, TABLE, subject


def main() -> None:
    parser = argparse.ArgumentParser(description="印出各家存着的「公司答五样」")
    parser.add_argument("companies", nargs="*", help="公司中文名，不写的是全部")
    parser.add_argument("--why", action="store_true", help="连没留下的几处、为什么不留")
    args = parser.parse_args()
    with connect(Settings.from_env()) as conn:
        rows = conn.execute(
            f"""
            SELECT DISTINCT ON (c.id) c.name_zh, w.* FROM {TABLE} w JOIN companies c ON c.id = w.company_id
            WHERE cardinality(%(names)s::text[]) = 0 OR c.name_zh = ANY(%(names)s)
            ORDER BY c.id, w.created_at DESC, w.id DESC
            """,
            {"names": args.companies},
        ).fetchall()
    for row in rows:
        stats = row["stats"]
        print(f"\n==== {row['name_zh']}（{row['status']}，第 {row['version']} 版）")
        for wrong in stats.get("wrong") or ():
            print(f"  ! {wrong}")
        for at, name in enumerate(NAMES, start=1):
            points = stats.get("points") or []
            print(f"-- {name}：{points[at - 1] if at <= len(points) else ''}")
            for one in (one for one in row["words"] if subject(one["name"]) == name):
                print(f"   {one['article_id']}.{one['ord']} {one['title']}{one['name'][len(name):]}\n"
                      f"     {one['said']}")
                if one["zh"]:
                    print(f"     译：{one['zh']}")
            for one in (stats.get("left") or ()) if args.why else ():
                if one["about"] == at:
                    print(f"   没留{one['name'][len(name):]} {one['said']}\n"
                          f"     {one['why'] or one['learn'] or '没写为什么'}")


if __name__ == "__main__":
    main()
