"""research-company-page：公司页新版内容。

    research-company-page --import 文件.json            # 写好的一份存进来（draft），不调模型
    research-company-page --import 文件.json --publish  # 存进来直接给页面用
    research-company-page --promote 12                  # 试写的第 12 份看过了，给页面用
    research-company-page --withdraw 12                 # 第 12 份不给页面用了，页面退回上一份或者原来的概览
    research-company-page --show 12                     # 把存着的第 12 份印成 JSON

退出码：0 做完了；1 没做成。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from researchlib.company_page import VERSION, store
from researchlib.config import Settings


def load(conn, path: Path, *, publish: bool) -> int:
    """存一份写好的。有出处在库里找不到就不存。"""
    page = json.loads(path.read_text(encoding="utf-8"))
    company = conn.execute("SELECT id, name_zh FROM companies WHERE id = %s", (page["company_id"],)).fetchone()
    if company is None:
        raise ValueError(f"公司 {page['company_id']} 不在公司表里")
    body = {"lead": page["lead"], "sections": page["sections"]}
    store.check(body)
    cited, lost = store.cite(conn, body)
    if lost:
        raise ValueError(f"有 {len(lost)} 处出处在库里找不到：{'、'.join(lost[:10])}")
    page_id = store.save(conn, int(company["id"]), VERSION, status="ok" if publish else "draft", body=body,
                         cited=cited, stats={"from": "手写"})
    print(f"{company['name_zh']}：存成第 {page_id} 份，出处 {len(cited)} 处，{'给页面用了' if publish else '试写的'}")
    return page_id


def main(argv: list[str] | None = None, settings: Settings | None = None) -> int:
    parser = argparse.ArgumentParser(description="公司页新版内容：存、看、换")
    parser.add_argument("--import", dest="files", action="append", type=Path, default=[], help="写好的 JSON，可重复")
    parser.add_argument("--publish", action="store_true", help="存进来直接给页面用")
    parser.add_argument("--promote", type=int, help="把试写的第几份给页面用")
    parser.add_argument("--withdraw", type=int, help="第几份不给页面用了")
    parser.add_argument("--show", type=int, help="把第几份印成 JSON")
    args = parser.parse_args(argv)
    if not args.files and args.promote is None and args.withdraw is None and args.show is None:
        parser.error("要给 --import、--promote、--withdraw、--show 里的一样")
    from researchlib.db import prepare

    conn = prepare(settings or Settings.from_env())
    try:
        if args.show is not None:
            row = store.get(conn, args.show)
            if row is None:
                print(f"没有第 {args.show} 份", file=sys.stderr)
                return 1
            print(json.dumps({"company_id": row["company_id"], "status": row["status"], **row["body"]},
                             ensure_ascii=False, indent=1))
            return 0
        for page_id, status in ((args.promote, "ok"), (args.withdraw, "draft")):
            if page_id is not None:
                if not store.set_status(conn, page_id, status):
                    print(f"第 {page_id} 份不存在或没写成", file=sys.stderr)
                    return 1
                print(f"第 {page_id} 份{'给页面用了' if status == 'ok' else '收回来了'}")
        for path in args.files:
            try:
                load(conn, path, publish=args.publish)
            except (ValueError, KeyError, TypeError) as exc:
                conn.rollback()
                print(f"{path}：{exc}", file=sys.stderr)
                return 1
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
