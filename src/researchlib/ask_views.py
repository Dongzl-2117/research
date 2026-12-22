"""问库的「已整理的判断」：问到公司时，把库里已经整理好的判断（company_views）和论点（company_theses）
压成一小段背景，跟原文资料一起交给模型。

这些判断是夜间任务请模型从原文里抽出来的概括，不是原文，所以只当背景、不能当出处：
- 每条判断编成 V1、V2……，不用 [n]，回答里也不许写 V 编号；
- 判断的原句正好在这次的资料里（同一篇、同一块，原句核对过），标「见资料 [n]」；只有同一篇的别的段落在资料里，
  标「同篇资料 [n]」，模型要在原文里核到了才能写；这篇根本不在资料里的标「本次资料没有原文」，不许写进正文。
这样模型能顺着整理好的判断去找原文、补上漏掉的作者和反方，回答里每句的出处仍然只落在原文段落上，
引用核对（citecheck）和 [n] 的链接都照旧。

只读库、不调模型。整段有字数上限（VIEWS_BLOCK_CHARS），算在一次读完的资料上限（ask.SINGLE_CALL_CHARS）里面，
放不下就少放几条旧的，不会因为它把一次读完的问题变成分批读。分批读的问题只在最后汇总那一步带上。
build_block 是纯函数，单元测试不连库；load_companies 读库。
"""

from __future__ import annotations

import os
from dataclasses import replace

# 整段（含开头的用法说明）最多这么多字。
VIEWS_BLOCK_CHARS = 6000
# 剩下的地方不到这么多字就整段不放：只放得下一两条，帮不上忙。
VIEWS_MIN_CHARS = 1500
# 每家公司最多放几条判断（最近的在前）、几条论点，最多几家公司。
VIEWS_PER_COMPANY = 8
THESES_PER_COMPANY = 4
MAX_COMPANIES = 3
JUDGMENT_CHARS = 160
ITEM_CHARS = 60
ITEMS_PER_FIELD = 2
THESIS_TITLE_CHARS = 50

def enabled() -> bool:
    """ASK_VIEWS=0 时不放这一段（比较带不带它的回答时用），默认放。改了重启应用。"""
    return os.environ.get("ASK_VIEWS", "1").strip() != "0"


HEADER = """已整理的判断（背景，不是资料，不能当出处）：
下面是库里事先从文章中整理出的判断和论点，是模型写的概括，不是原文。用法：
1. 只拿来找方向：核对回答有没有漏掉哪位作者、哪个反方、哪条推翻条件或要盯的指标。
   回答里的每个事实和观点仍要出自资料原文，标资料的 [n]。
2. 「见资料 [n]」：这条判断的原句在第 n 条资料里，到那条资料里核对后引 [n]。
   「同篇资料 [n]」：同一篇文章的另一段在资料里，判断本身要在资料原文里核到才能写。
   不要写 V 编号，也不要写成 [V1]。
3. 「本次资料没有原文」的判断不要写进回答正文；最多在结尾用一句以「库里」开头的话，
   说明还有几条、哪一年的判断这次没读到原文，不复述内容。
4. 论点后面的篇数是整理时按每篇自己的态度分的，只说明库里看法的分布，不能当出处。"""


def _cut(text: str, limit: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _items(values) -> list[str]:
    found = [_cut(value, ITEM_CHARS) for value in (values or []) if str(value or "").strip()]
    return found[:ITEMS_PER_FIELD]


def _newest_first(views: list[dict]) -> list[dict]:
    """新的在前；没有日期的排最后。同一时刻按文章 id 从大到小。"""
    return sorted(
        views,
        key=lambda view: (view.get("published_at") is not None, view.get("published_at") or 0, view["article_id"]),
        reverse=True,
    )


def _passage_index(passages: list[dict]) -> tuple[dict, dict]:
    """(文章 id, 块号) → 资料编号；文章 id → 这篇在资料里编号最小的一条。译文块的块号和原文不是一套，只按文章认。"""
    exact: dict[tuple[int, int], int] = {}
    article: dict[int, int] = {}
    for item in passages:
        n, article_id = int(item["n"]), int(item["article_id"])
        article[article_id] = min(n, article.get(article_id, n))
        if item.get("lang") != "zh" and item.get("ord") is not None:
            exact.setdefault((article_id, int(item["ord"])), n)
    return exact, article


def _link(view: dict, exact: dict, article: dict) -> tuple[str, str]:
    """(这条判断对上资料的方式, 写在行尾的说明)。方式：exact、article、none。"""
    chunk = view.get("chunk")
    if chunk is not None and (int(view["article_id"]), int(chunk)) in exact:
        return "exact", f"见资料 [{exact[(int(view['article_id']), int(chunk))]}]"
    if int(view["article_id"]) in article:
        return "article", f"同篇资料 [{article[int(view['article_id'])]}]"
    return "none", "本次资料没有原文"


def _view_line(label: str, view: dict, note: str) -> str:
    head = " · ".join(part for part in (label, view.get("author") or "", view.get("date") or "") if part)
    stance = view.get("stance_label") or ""
    text = f"{head} · {stance}：" if stance else f"{head}："
    text += _cut(view.get("judgment") or "", JUDGMENT_CHARS)
    extra = []
    falsifiers = _items(view.get("falsifiers"))
    if falsifiers:
        extra.append("推翻条件：" + "；".join(falsifiers))
    metrics = _items(view.get("metrics"))
    if metrics:
        extra.append("要盯：" + "；".join(metrics))
    if extra:
        text += "（" + "。".join(extra) + "）"
    return f"{text} · {note}"


def _thesis_line(thesis: dict) -> str:
    counts = [
        f"{name} {thesis.get(key) or 0} 篇"
        for key, name in (("for", "支持"), ("against", "反对"), ("mixed", "两面"))
        if thesis.get(key)
    ]
    title = _cut(thesis.get("title") or "", THESIS_TITLE_CHARS)
    return f"论点：「{title}」" + ("，" + "、".join(counts) if counts else "")


def build_block(companies: list[dict], passages: list[dict], limit: int = VIEWS_BLOCK_CHARS) -> tuple[str, dict]:
    """拼「已整理的判断」这一段。返回 (文字, 统计)；放不下任何一条时返回 ("", {})。

    companies：[{"name", "views": [...], "theses": [...]}]，按要放的先后排（点了的公司在前）。
    每条判断：article_id、chunk（原句核对过的块号，没有就 None）、judgment、stance_label、falsifiers、metrics、
    author、date、published_at（排序用）。每条论点：title 和 for、against、mixed 的篇数。
    passages：交给模型的原文资料（ask._passages 的结果），用来把判断对到资料编号上。

    挑法：先放论点，再按「每家第 1 新的、每家第 2 新的……」轮流放判断，整段超过 limit 的那条和这家更旧的都不放。
    排法：按公司分组，组里先论点、后判断，判断新的在前；V 编号按出现顺序从 1 数起。
    """
    exact, article = _passage_index(passages)
    groups = []
    for company in companies[:MAX_COMPANIES]:
        theses = [t for t in company.get("theses") or [] if str(t.get("title") or "").strip()][:THESES_PER_COMPANY]
        views = [v for v in _newest_first(company.get("views") or []) if str(v.get("judgment") or "").strip()]
        groups.append({"name": company.get("name") or "", "theses": theses, "views": views[:VIEWS_PER_COMPANY]})

    chosen: list[set] = [set() for _ in groups]

    def render() -> tuple[str, dict]:
        lines = [HEADER]
        info = {"companies": 0, "views": 0, "theses": 0, "exact": 0, "article": 0, "none": 0}
        number = 0
        for index, group in enumerate(groups):
            picked = chosen[index]
            body = [_thesis_line(t) for i, t in enumerate(group["theses"]) if ("t", i) in picked]
            info["theses"] += len(body)
            for i, view in enumerate(group["views"]):
                if ("v", i) not in picked:
                    continue
                number += 1
                kind, note = _link(view, exact, article)
                info[kind] += 1
                body.append(_view_line(f"V{number}", view, note))
            if body:
                info["companies"] += 1
                lines.append("")
                lines.append(f"【{group['name']}】")
                lines.extend(body)
        info["views"] = number
        return "\n".join(lines), info

    order = [(index, ("t", i)) for index, group in enumerate(groups) for i in range(len(group["theses"]))]
    depth = max((len(group["views"]) for group in groups), default=0)
    order += [(index, ("v", i)) for i in range(depth) for index, group in enumerate(groups) if i < len(group["views"])]
    full: set[tuple[int, str]] = set()
    for index, key in order:
        if (index, key[0]) in full:
            continue
        chosen[index].add(key)
        if len(render()[0]) > limit:
            chosen[index].discard(key)
            # 判断按新到旧放：这条放不下，这家更旧的也不放，免得跳过新的放旧的。
            full.add((index, key[0]))
    text, info = render()
    if not info["views"] and not info["theses"]:
        return "", {}
    info["chars"] = len(text)
    return text, info


def company_ids_for(scope, found) -> list[int]:
    """这次问到的公司：点了的公司在前，再按问题里出现的顺序。只问一篇、一个目录时不放（问的是这篇讲了什么）。"""
    if getattr(scope, "article_id", None) is not None or getattr(scope, "tree_id", None) is not None:
        return []
    ids: list[int] = []
    if scope.company_id is not None:
        ids.append(int(scope.company_id))
    for company in getattr(found, "companies", None) or []:
        if int(company["id"]) not in ids:
            ids.append(int(company["id"]))
    return ids[:MAX_COMPANIES]


def load_companies(conn, company_ids: list[int], scope, sources_by_id: dict, settings) -> list[dict]:
    """读库：每家公司最近 VIEWS_PER_COMPANY 条判断（只在这次的范围里：来源、日期、网站上看得见的），
    和存下的论点按同一范围数的支持、反对、两面篇数。口径和公司页时间线一样（views.REAL_VIEW_SQL）。"""
    from researchlib.theses import stored
    from researchlib.views import REAL_VIEW_SQL, STANCE_LABELS, _verified_chunk
    from researchlib.web.present import format_date
    from researchlib.web.queries import scope_clause

    if not company_ids:
        return []
    where, params = scope_clause(replace(scope, company_id=None, article_id=None, tree_id=None))
    names = {
        int(row["id"]): row["name_zh"]
        for row in conn.execute("SELECT id, name_zh FROM companies WHERE id = ANY(%s)", (list(company_ids),))
    }
    found: list[dict] = []
    for company_id in company_ids:
        if company_id not in names:
            continue
        # 先只取这家公司的判断（company_id 上有索引，最多几千行），再连文章、按时间取最近几条，最后只给这几条连块。
        # 两个 MATERIALIZED 把顺序钉死：不让计划器改成按发布时间扫全库文章再逐篇找这家公司的判断。
        rows = conn.execute(
            f"""
            WITH mine AS MATERIALIZED (
              SELECT v.article_id, v.judgment, v.stance, v.falsifiers, v.metrics, v.quote, v.chunk_ord
              FROM company_views v
              WHERE v.company_id = %(view_company)s AND {REAL_VIEW_SQL}
            ), recent AS MATERIALIZED (
              SELECT v.*, a.published_at, a.source_id
              FROM mine v JOIN articles a ON a.id = v.article_id
              WHERE {where}
              ORDER BY a.published_at DESC NULLS LAST, a.id DESC
              LIMIT %(view_limit)s
            )
            SELECT r.*, c.body AS chunk_body
            FROM recent r
            LEFT JOIN LATERAL (
              SELECT c.body FROM article_chunks c
              WHERE c.article_id = r.article_id AND c.ord = r.chunk_ord AND c.lang IN ('', 'ocr')
              LIMIT 1 OFFSET 0
            ) c ON true
            ORDER BY r.published_at DESC NULLS LAST, r.article_id DESC
            """,
            {**params, "view_company": company_id, "view_limit": VIEWS_PER_COMPANY},
        ).fetchall()
        views = []
        for row in rows:
            source = sources_by_id.get(row["source_id"])
            views.append(
                {
                    "article_id": row["article_id"],
                    # 原句在连着的那一块里核对得上，才认这个块号；重切过、对不上的只按文章认。
                    "chunk": _verified_chunk(row),
                    "judgment": row["judgment"],
                    "stance_label": STANCE_LABELS.get(row["stance"] or "", ""),
                    "falsifiers": list(row["falsifiers"] or []),
                    "metrics": list(row["metrics"] or []),
                    "author": source.author if source else row["source_id"],
                    "date": format_date(row["published_at"], settings.display_timezone),
                    "published_at": row["published_at"],
                }
            )
        theses = []
        saved = stored(conn, company_id)
        if saved and saved.get("theses"):
            # 论点里记的是文章 id。只数这次范围里看得见、下了判断的那些篇（按作者问时只数这位作者的）。
            visible = {
                int(row["article_id"])
                for row in conn.execute(
                    f"""
                    WITH mine AS MATERIALIZED (
                      SELECT v.article_id FROM company_views v
                      WHERE v.company_id = %(view_company)s AND {REAL_VIEW_SQL}
                    )
                    SELECT v.article_id FROM mine v JOIN articles a ON a.id = v.article_id WHERE {where}
                    """,
                    {**params, "view_company": company_id},
                )
            }
            for thesis in saved["theses"] or []:
                counts = {
                    side: len({int(ref) for ref in thesis.get(side) or [] if str(ref).isdigit()} & visible)
                    for side in ("for", "against", "mixed")
                }
                if any(counts.values()):
                    theses.append({"title": thesis.get("title") or "", **counts})
        found.append({"id": company_id, "name": names[company_id], "views": views, "theses": theses})
    return found
