"""一家公司的报告读哪些原文。

问库的「讲懂一门生意」只找一遍、取 240 段，报告要讲到商业模式、几门具体的生意、对手、管理层和文化、估值，一遍找出来的
几乎都是讲怎么赚钱的。所以按 FACETS 一样一样找，每样有自己的份量，谁也挤不掉谁；最近一年的再单找一遍；
收了财报的公司，把它最近几年的利润表带上（ask_books）。几样找到同一段的只留一份，记着是哪几样找到的。

英文原文换成中文译文里的同一段，别人在评论区、截图里说的去掉，作者整段贴出来的 AI 报告不要（ask_gather 里的
in_chinese、_by_authors）。最后照时间排、编号，交给模型的就是这个编号。

只连库，不调模型。
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import date, timedelta

from researchlib import ask_books, ask_gather
from researchlib.retrieval import ASPECTS_KEY, BUSINESS, Budget, Passage
from researchlib.sources import OFFICIAL_KINDS
from researchlib.web.present import format_date
from researchlib.web.queries import Scope

# (哪一样, 拿去找的词, 拿去按意思找的那句)。{name} 是公司名。
FACETS: tuple[tuple[str, str, str], ...] = (
    ("商业模式", BUSINESS, "{name}的收入从哪几块来，钱从谁那里来，每一块占多少"),
    ("商业模式", "客户 为什么 买", "顾客为什么选{name}，为什么肯付钱，为什么一直留下来"),
    ("商业模式", "成本 费用 利润率", "{name}每卖出一份东西，成本、费用和利润各是多少，利润率为什么高或者低"),
    ("商业模式", "定价 价格 便宜", "{name}的价钱怎么定，为什么比别人便宜或者贵"),
    ("竞争", "护城河 对手 竞争", "{name}的护城河是什么，对手照着做为什么学不会"),
    ("竞争", "对手 输给 失败", "{name}和主要对手比差在哪里，在哪里输给了谁，为什么"),
    ("历史", "起步 创办 转折", "{name}怎么起步的，关键的几步是怎么走过来的"),
    ("增长", "增长 空间 新业务", "{name}的增长从哪里来，新业务做得怎么样，还有多大空间"),
    ("风险", "风险 威胁 监管", "什么会伤到{name}，最大的风险是什么"),
    ("管理层", "创始人 管理层 CEO", "{name}的创始人和管理层是什么样的人，怎么做决定"),
    ("文化", "企业文化 员工 价值观", "{name}的企业文化，怎么对员工、供应商和客户，能多赚的时候为什么没有多赚"),
    ("资本配置", "回购 分红 投资 现金", "{name}赚来的钱怎么花，回购、分红、收购和投资"),
    ("估值", "估值 市值 市盈率", "{name}现在值多少钱，估值贵不贵，作者买没买、为什么"),
)
FACET_BUDGET = Budget(36, 30000, 2)
# 最近一年单找一遍：交给模型的资料照时间排，最近的事要有份。
RECENT_DAYS = 365
RECENT_BUDGET = Budget(40, 32000, 2)
# 全部加起来最多这么多字（正文，不含前后文）。超了按每一样轮流取，谁也不被挤光。
MAX_CHARS = 360_000


@dataclass
class Material:
    """编好号的资料。items 和 ask._passage_dict 一个样子，另有 facets（哪几样找到它）。"""

    company: dict
    items: list[dict]
    books: list[dict] = field(default_factory=list)
    stats: dict = field(default_factory=dict)

    def by_number(self) -> dict[int, dict]:
        return {item["n"]: item for item in [*self.books, *self.items]}


def gather(conn, company: dict, sources, *, today: date, zone: str) -> Material:
    """这家公司的资料。sources 是启用的来源（含公司财报）。"""
    name = company["name_zh"]
    scope = Scope(source_ids=[source.id for source in sources], company_id=int(company["id"]))
    found: dict[tuple[int, int], Passage] = {}
    facets_of: dict[tuple[int, int], list[str]] = defaultdict(list)
    groups: list[list[tuple[int, int]]] = []
    counts: dict[str, int] = defaultdict(int)
    searches = [
        (facet, words, sentence.format(name=name), scope, FACET_BUDGET) for facet, words, sentence in FACETS
    ]
    searches.append(
        ("最近一年", BUSINESS, f"{name}最近一年的新情况", replace(scope, date_from=today - timedelta(days=RECENT_DAYS)),
         RECENT_BUDGET)
    )
    for facet, words, sentence, within, budget in searches:
        result = ask_gather._about_company(
            conn, name, words, within, sources, "deep", {ASPECTS_KEY: [sentence]}, budget,
        )
        passages = ask_gather._by_authors(conn, sources, ask_gather.in_chinese(conn, result.passages), inside=False)
        keys = []
        for passage in passages:
            key = (passage.article_id, passage.ord)
            found.setdefault(key, passage)
            if facet not in facets_of[key]:
                facets_of[key].append(facet)
            keys.append(key)
        groups.append(keys)
        counts[facet] += len(keys)
    chosen = _round_robin(groups, found, MAX_CHARS)
    official = {source.id for source in sources if source.kind in OFFICIAL_KINDS}
    books = ask_books.find(conn, [int(company["id"])], scope, sources)
    book_keys = {(passage.article_id, passage.ord) for passage in books}
    by_id = {source.id: source for source in sources}
    ordered = sorted(
        (found[key] for key in chosen if key not in book_keys),
        key=lambda p: (p.published_at is None, p.published_at, p.article_id, p.ord),
    )
    book_items = [_item(index, passage, by_id, zone, ["财报"]) for index, passage in enumerate(books, start=1)]
    items = [
        _item(index, passage, by_id, zone, facets_of[(passage.article_id, passage.ord)])
        for index, passage in enumerate(ordered, start=len(book_items) + 1)
    ]
    stats = {
        "searched": dict(counts),
        "passages": len(items),
        "chars": sum(len(item["text"]) for item in items),
        "books": len(book_items),
        "official": sum(1 for item in items if item["source_id"] in official),
        "authors": _authors(items),
    }
    return Material(company=company, items=items, books=book_items, stats=stats)


def _round_robin(groups: list[list[tuple[int, int]]], found: dict, limit: int) -> list[tuple[int, int]]:
    """每一样轮流取一段，取过的跳过，到 limit 个字为止。"""
    chosen: list[tuple[int, int]] = []
    seen: set[tuple[int, int]] = set()
    used = 0
    queues = [list(group) for group in groups]
    while any(queues):
        for queue in queues:
            while queue and queue[0] in seen:
                queue.pop(0)
            if not queue:
                continue
            key = queue.pop(0)
            size = len(found[key].body)
            if used + size > limit:
                return chosen
            seen.add(key)
            chosen.append(key)
            used += size
    return chosen


def _item(index: int, passage: Passage, by_id: dict, zone: str, facets: list[str]) -> dict:
    source = by_id.get(passage.source_id)
    return {
        "n": index,
        "article_id": passage.article_id,
        "ord": passage.ord,
        "lang": passage.lang,
        "title": passage.title,
        "heading": passage.heading,
        "text": passage.body,
        "before": passage.before,
        "after": passage.after,
        "source_id": passage.source_id,
        "source": source.name if source else passage.source_id,
        "author": source.author if source else "",
        "official": source is not None and source.kind in OFFICIAL_KINDS,
        "date": format_date(passage.published_at, zone),
        "url": passage.url,
        "books": passage.books,
        "facets": facets,
    }


def _authors(items: list[dict]) -> dict[str, int]:
    counts: dict[str, int] = defaultdict(int)
    for item in items:
        counts[item["author"]] += 1
    return dict(sorted(counts.items(), key=lambda pair: -pair[1]))


def heading(item: dict) -> str:
    """交给模型时每段资料的题头。"""
    head = f"[{item['n']}] 《{item['title']}》 {item['author']} · {item['date']}"
    if item.get("heading"):
        head += f" · 章节：{item['heading']}"
    return head


def block(item: dict, *, context: bool = True) -> str:
    body = item["text"]
    if context and item.get("before"):
        body = f"（上文）{item['before']}\n（这一段）{body}"
    if context and item.get("after"):
        body = f"{body}\n（下文）{item['after']}"
    return heading(item) + "\n" + body
