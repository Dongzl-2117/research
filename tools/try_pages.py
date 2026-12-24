"""临时：第一页改前改后各跑一遍，只印变了的。合并前删掉。run 存哪里 | cmp 旧 新"""
import html
import json
import re
import sys
import time
from pathlib import Path


def run(out: str) -> None:
    from researchlib import db, embeddings, retrieval
    from researchlib.config import Settings
    from researchlib.sources import enabled_sources, load_sources
    from researchlib.web import search_pages
    from researchlib.web.queries import Scope

    settings = Settings.from_env()
    sources = enabled_sources(load_sources(settings.sources_path))
    scope = Scope(source_ids=[source.id for source in sources])
    got, paused = {}, []
    with db.connect(settings) as conn:
        db.ensure_search_session(conn)
        conn.execute("SET default_transaction_read_only = on")
        conn.commit()
        words = [line.strip() for line in Path(__file__).with_name("try_questions.txt").read_text().splitlines()]
        for asked in dict.fromkeys(word for word in words if word):
            terms = sorted(retrieval.analyze(conn, asked, sources, literal=True).terms, key=lambda term: -term.idf)
            for _again in range(4):
                time.sleep(max(0.0, embeddings._state.down_until - time.monotonic() + 0.2))
                begun = time.monotonic()
                page = search_pages._passages(conn, settings, sources, scope, {"q": asked}, asked, 1, False)
                conn.commit()
                # 向量服务这一次没答上来，比出来的差别是假的：歇完重来。
                if embeddings._state.down_until <= time.monotonic():
                    break
                paused.append(asked)
            took = time.monotonic() - begun
            listed = []
            for item in page["passages"] if page else []:
                # 收着的几句读者先看不到，不算。
                first = re.sub(
                    r'<(p|span|tr|div) class="(?:[a-z]+ )*rest".*?</\1>', " ", str(item["words"]), flags=re.S)
                text = html.unescape(re.sub(r"<[^>]+>", "", f"{item['title']} {item['heading']} {first}"))
                found = re.search(r"/articles/(\d+)\?chunk=(\d+)", item["url"])
                said = [any(form.lower() in text.lower() for form in term.forms) for term in terms]
                flag = "2" if all(said) else "1" if said and said[0] else "-" if any(said) else "0"
                rarest = max((term.idf for term in terms), default=0)
                named = all(has for term, has in zip(terms, said, strict=True) if term.idf >= rarest * 2 / 3)
                listed.append([
                    f"{found[1]}.{found[2]}" if found else item["url"], flag, bool(item.get("aside")), named])
            got[asked] = dict(
                page=listed, count=page["count"] if page else "", asides=page.get("asides", "") if page else "",
                idf=[f"{term.text}{term.idf:.1f}" for term in terms], time=took,
                note=page["semantic_note"] if page else "")
    Path(out).write_text(json.dumps(got, ensure_ascii=False))
    print("向量没答上来重来的", len(paused), paused[:5])


def cmp(was: str, now: str) -> None:
    old, new = (json.loads(Path(path).read_text()) for path in (was, now))
    same = 0

    def flags(page):
        out = "".join(("|" if aside else "") + flag for _place, flag, aside, _named in page)
        return re.sub(r"(?<!^)\|", "", out.replace("|", "<", 1)) if "|" in out else out

    def short(count, asides):
        others = re.search(r"下面 (\d+) 段", count + asides)
        if not others:
            return count.replace(" 段原文，出自 ", "/").replace(" 篇", "")
        named = re.match(r"\d+", count)
        return f"{named[0] if named else 0}+{others[1]} {'/'.join(re.findall('「(.+?)」', count + asides))}"

    for asked in new:
        a, b = old[asked], new[asked]
        if [x[0] for x in a["page"]] == [x[0] for x in b["page"]] and a["asides"] == b["asides"] and (
                a["count"] == b["count"]):
            same += 1
            continue
        print(f"{asked} {' '.join(b['idf'])}：{short(a['count'], a['asides'])} → {short(b['count'], b['asides'])}")
        print(f" {flags(a['page'])} {flags(b['page'])}")
        second = [x[0] for x in b["page"]][:8]
        if [x[0] for x in a["page"]][:8] != second:
            print(" " + " ".join(second))
    names = list(new)[:list(new).index("库存周转")]
    for kind, listed in (("公司名", names), ("普通词", [asked for asked in new if asked not in names])):
        for mark, got in (("旧", old), ("新", new)):
            pages = [got[asked]["page"] for asked in listed]
            print(kind, len(listed), mark, "混着没写到的", sum(not all(x[3] for x in page) for page in pages),
                  "前五段里有的", sum(not all(x[3] for x in page[:5]) for page in pages),
                  "一共几段", sum(not x[3] for page in pages for x in page), "/", sum(map(len, pages)),
                  "没另放一堆的", sum(not x[3] and not x[2] for page in pages for x in page))
    print("没变的", same, "/", len(new), "；连不上", sum(bool(x["note"]) for x in [*old.values(), *new.values()]))
    for name, got in (("旧", old), ("新", new)):
        times = sorted(x["time"] for x in got.values())
        print(name, "中位", round(times[len(times) // 2], 2), "九成", round(times[len(times) * 9 // 10], 2))


if __name__ == "__main__":
    {"run": run, "cmp": cmp}[sys.argv[1]](*sys.argv[2:])
