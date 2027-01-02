"""改了公司页「对着全库核」的做法以后，拿读过的改动重试一遍：改坏的不该再改，改对的应该还改。

只读，不存页面；要调模型，一句约 0.002 美元。考卷是一份 JSON，写核过的是第几份、里面第几处改坏了、第几处改对了：
    {"425": {"bad": [15, 17], "good": [7, 19]}}
第几处照那一份 work.check.applied 的先后，从 0 数。
    python tools/quality_eval/company_check_retry.py 考卷.json 结果.json --most 0.25
"""

import argparse
import json
import time
from datetime import datetime
from pathlib import Path

from researchlib import embeddings
from researchlib.company_page import crosscheck, material, store
from researchlib.company_page.aim import aim
from researchlib.company_page.write import Asker
from researchlib.config import Settings
from researchlib.db import prepare
from researchlib.filings import books
from researchlib.sources import enabled_sources, load_sources
from researchlib.textutil import SHANGHAI


def _bare(text: str) -> str:
    return "".join(crosscheck.REF.sub("", text).replace("\u2060", "").split())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--most", type=float, default=0.25, help="花到这么多美元就停")
    args = parser.parse_args()
    settings = Settings.from_env()
    zone = settings.display_timezone
    conn = prepare(settings)
    embeddings.configure(settings)
    sources = enabled_sources(load_sources(settings.sources_path))
    every, out, spent = crosscheck.sentences, {}, 0.0
    for page, marked in json.loads(args.cases.read_text(encoding="utf-8")).items():
        started = time.monotonic()
        after = store.get(conn, int(page))
        row = store.get(conn, after["stats"]["checked"]["from"])
        company_id = row["company_id"]
        name = conn.execute("SELECT name_zh FROM companies WHERE id = %s", (company_id,)).fetchone()["name_zh"]
        before = after["work"]["check"]["applied"]
        kind = {_bare(before[at]["old"]): label
                for label, chosen in marked.items() for at in chosen}
        crosscheck.sentences = lambda text, at, kind=kind: [
            one for one in every(text, at) if _bare(one.text) in kind]
        known = store.passages(conn, row["cited"], zone)
        body, known, _ = aim(row["body"], known, lambda keys: material.beside(conn, keys, zone))
        find = material.finder(conn, company_id, sources, zone)
        table = material.years_table(books.load(conn, company_id=company_id))
        conn.commit()
        asker = Asker(settings, print)
        done = crosscheck.check(asker.ask, name, body, known, find, today=datetime.now(SHANGHAI).date(), table=table)
        for fix in [*done["applied"], *done["refused"]]:
            fix["was"] = kind[_bare(fix["old"])]
        spent += asker.stats()["dollars"]
        out[name] = {"asked": done["asked"], "applied": done["applied"], "refused": done["refused"]}
        args.out.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
        told = "，".join(f"{label} {len(chosen)} 句改了 {sum(one['was'] == label for one in done['applied'])} 句"
                        for label, chosen in marked.items())
        print(f"{name}：找到 {done['asked']} 句；{told}；{time.monotonic() - started:.0f} 秒", flush=True)
        if spent >= args.most:
            print("花到上限，停", flush=True)
            break
    print(f"一共 {spent:.3f} 美元（非高峰价）")


if __name__ == "__main__":
    main()
