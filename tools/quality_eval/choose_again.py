"""「公司自述」「公司说」、搜索里公司答的五样，只重跑定稿那一步：拿库里存着的那十来处候选再问一次，看这回留哪几处。只
印，不存。

改了定稿的说明（in_their_words、on_theses、on_subjects 里的 CHOOSE，NEWER）先拿它比。海选每一遍摘出来的都不一样，整
家重挑一遍，看不出变的是哪一步；这里候选是同一批，也只花整家重挑的三分之一，一家约一美分。● 是摆着的，★ 是这回留的。

    python tools/quality_eval/choose_again.py 英特尔 台积电           # 公司自述
    python tools/quality_eval/choose_again.py --theses 美团 宁德时代  # 论点下面的「公司说」
    python tools/quality_eval/choose_again.py --subjects 比亚迪       # 搜索里答的五样；几块业务一直留着，不比
    python tools/quality_eval/choose_again.py --dry-run 英特尔        # 只列候选，不调模型
"""

from __future__ import annotations

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from operator import itemgetter

from researchlib import theses as thesis_map
from researchlib.config import Settings
from researchlib.db import connect
from researchlib.filings import in_their_words, on_subjects, on_theses
from researchlib.web.present import day_key


def offered(conn, settings: Settings, company: str, on_page: str) -> tuple[dict, list[str], list[dict]]:
    """（摆着的那份, 那几件事或者那几条看法, 挂在下面的几处）。存着的没记文章和日期，照原话重新找到它在哪一份。旧的排在
    前面：靠摆在前头占不到便宜。"""
    company_id = conn.execute("SELECT id FROM companies WHERE name_zh = %s", (company,)).fetchone()["id"]
    row = in_their_words.latest(conn, company_id, table=on_page)
    if on_page == on_theses.TABLE:
        now = thesis_map.stored(conn, company_id)
        if on_theses.titles(now) != row["theses"]:
            raise SystemExit(f"{company}的论点变了，先 research-filings-words --only theses 配过再比")
        heads = on_theses._views(now)
    elif on_page == on_subjects.TABLE:
        heads = [f"## {name}：{asked}" for name, asked in on_subjects.ASKED.items()]
    else:
        heads = [f"## {point}" for point in row["stats"]["points"]]
    # 摆着的有的已经换成后来那几份里的话（renewed）。
    passages = [*in_their_words.of_company(conn, company_id), *in_their_words.since_the_year(conn, company_id)]
    dates = {one.filing.id: day_key(one.filing.published_at, settings.display_timezone) for one in passages}
    words = []
    for was, one in [*((True, one) for one in row["words"]), *((False, one) for one in row["stats"].get("left", ()))]:
        if on_page == on_subjects.TABLE and on_subjects.subject(one["name"]) == on_subjects.PARTS:
            continue
        found = in_their_words.checked(
            json.dumps({"words": [{"name": one["name"] or "无", "say": one["said"]}]}, ensure_ascii=False), passages)
        if not found.words:
            print(f"! {company}：现在读的几份里没有这一句：{one['said'][:80]}")
            continue
        [new] = found.words
        words.append({**new, "name": one["name"], "about": one["about"], "date": dates[new["article_id"]], "was": was,
                      "by_hand": one.get("by_hand")})
    return row, heads, sorted(words, key=itemgetter("about", "date"))


def main() -> None:
    parser = argparse.ArgumentParser(description="拿存着的候选只重跑定稿那一步（调模型，不存）")
    parser.add_argument("companies", nargs="+", help="公司中文名")
    which = parser.add_mutually_exclusive_group()
    which.add_argument("--theses", action="store_true", help="看论点下面的「公司说」，不写是「公司自述」")
    which.add_argument("--subjects", action="store_true", help="看搜索里公司答的五样")
    parser.add_argument("--dry-run", action="store_true", help="只列候选，不调模型")
    args = parser.parse_args()
    settings = Settings.from_env()
    part = on_theses if args.theses else on_subjects if args.subjects else in_their_words
    line = itemgetter("said") if args.theses else in_their_words.titled
    with connect(settings) as conn:
        asked = [(name, *offered(conn, settings, name, part.TABLE)) for name in args.companies]

    def again(one: tuple) -> tuple[list[dict], dict, dict]:
        company, row, heads, words = one
        usage: dict = {}
        if args.subjects:
            shown, found = [(one, "") for one in words if one["was"]], [one for one in words if not one["was"]]
            return *on_subjects.settle(settings, company, row, shown, found, usage, again=True), usage
        return *in_their_words.choose(settings, part.CHOOSE, company, heads, words, usage, line), usage

    with ThreadPoolExecutor(8) as pool:
        answers = [([], {}, {})] * len(asked) if args.dry_run else list(pool.map(again, asked))
    for (company, _row, heads, words), (kept, why, usage) in zip(asked, answers, strict=True):
        print(f"\n==== {company}：{len(words)} 处，摆着 {sum(one['was'] for one in words)} 处，这回留 {len(kept)} 处 "
              f"{json.dumps(usage)}")
        said = {one["said"]: f"★ {learn}" for one, learn in zip(kept, why.get("kept", ()), strict=True)}
        said |= {one["said"]: one["why"] for one in why.get("left", ())}
        for at, head in enumerate(heads, start=1):
            print(head)
            for one in words:
                if one["about"] == at:
                    print(f" {'●' if one['was'] else '○'} {in_their_words._dated(one)}{line(one)}\n"
                          f"     {said.get(one['said'], '')}")


if __name__ == "__main__":
    main()
