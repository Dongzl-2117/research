"""文章页、作者页上的提问入口：「问这篇」列哪几句，这一篇以前问过什么，作者页那个按钮问什么。只查库，不调模型。

- 选中一句再问（解释这句、以前也这么说吗、谁不同意），或者在下面的框里问一句，回答写在那一句旁边。
  问法在 ask_forms（line、before、against、here），脚本是 static/article-ask.js，每一条的内容从 /ask/{id}/note 取。
- 「问这篇」后几句要看全库的文章，点过去搜索页已经填好，读者看过再交。
"""

from __future__ import annotations

from datetime import datetime, timedelta
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from researchlib import ask_forms, theses
from researchlib.sources import OFFICIAL_KINDS, authored_sources
from researchlib.web import queries

# 选中一句时的三个按钮：问法、按钮上的字、回答上面的小标题。
ON_A_LINE = (
    ("line", "解释", "释义"),
    ("before", "历史观点", "历史观点"),
    ("against", "不同观点", "其他作者的观点"),
)
TITLES = {kind: title for kind, _label, title in ON_A_LINE}
WHOLE = "本文的核心观点和论据是什么？"
# 公司财报里没有谁的看法，问的是这一份里的数。
IN_A_FILING = ("收入和利润变化的原因是什么？", "哪些业务增长，哪些业务下滑？", "存货、应收账款和现金流有哪些变化？")
# 财报以外的文件（raw_meta.paper）各问什么。
_IN_THE_NEWS = ("公告的主要内容和原因是什么？", "对收入和利润有什么影响？")
IN_A_PAPER = {
    "annual": ("公司的收入来源和盈利方式是什么？", "主要竞争对手和公司的竞争优势是什么？", "未来的战略重点是什么？"),
    "prospectus": ("公司的收入来源和成本结构是什么？", "公司相对竞争对手的优势是什么？", "公司的长期目标是什么？"),
    "cash": ("经营活动收到的现金和投资花掉的现金各有多少？", "现金增加或减少的主要原因是什么？"),
    "update": _IN_THE_NEWS,
    "8-k": _IN_THE_NEWS,
    "relations": ("管理层如何解释利润和现金流的变化？", "投资者主要关注哪些问题，管理层如何回答？"),
    "call": ("管理层如何解释收入和利润的变化？",
             "分析师主要关注哪些问题，管理层如何回答？", "未来的资本配置计划是什么？"),
    "talk": ("受访者认为公司的竞争优势是什么？", "受访者提到的近期重点是什么？"),
}
# 同一位作者认真写过这家公司的有这么多篇，才看得出看法怎么变。
SEVERAL = 3
# 以前整篇问过的（没有落在哪一句上），边栏里最多列几条。
LISTED = 4
RECENT = "最近三个月的主要判断有哪些？"
RECENT_DAYS = 92
# 这么多天里发过文章的，才算还在写。
WRITING_DAYS = 31


def href(form: dict) -> str:
    """问 AI 那一页上那一句现成的问法，填好。"""
    slots = {f"slot_{name}": text for name, text in form["slots"].items()}
    return "/ask?" + urlencode({"form": form["id"], **slots})


def of_author(name: str, source: str, last: datetime | None, zone: str) -> dict | None:
    """作者页上的按钮：还在写的，问最近三个月的主要判断。按下去直接交（和按天那一页一样），这句话里没有可搜的词。

    停更了的没有这一句，旁边的框就能搜这位作者。
    """
    now = datetime.now(ZoneInfo(zone))
    if last is None or last < now - timedelta(days=WRITING_DAYS):
        return None
    since = str(now.date() - timedelta(days=RECENT_DAYS))
    fields = {"author": name, "from": since, "q": RECENT} | ({"source": source} if source else {})
    return {"text": "AI 整理近三个月观点", "fields": fields}


def panel(conn, article: dict, source, sources) -> dict:
    """文章页要的：「问这篇」的几句，和这一篇上问过的。"""
    official = source.kind in OFFICIAL_KINDS
    here = IN_A_PAPER.get((article["raw_meta"] or {}).get("paper"), IN_A_FILING) if official else (WHOLE,)
    rows = [
        {"text": question, "href": "/ask?" + urlencode({"article": article["id"], "q": question}), "here": True}
        for question in here
    ]
    # 几位作者写过，只数作者：公司自己的财报也算一位的话，只有一个人写过的公司会提示「几位作者在争什么」。
    written = [item.id for item in authored_sources(sources)]
    subject = None if official else queries.article_subject(conn, article["id"], written)
    if subject:
        if source.author and subject["by_author"] >= SEVERAL:
            form = {"id": "change", "slots": {"author": source.author, "company": subject["name"]}}
            rows.append({"text": ask_forms.heading(form), "href": href(form)})
        # 公司页的论点里真有两个人看法不同的才问；几位作者都写过不等于在争（Zhilin 12-25：「不要为了看空而看空」）。
        if subject["authors"] >= 2 and theses.disputed(conn, subject["id"]):
            form = {"id": "debate", "slots": {"topic": subject["name"]}}
            rows.append({"text": ask_forms.heading(form), "href": href(form)})
    return {"rows": rows, "asked": _asked(conn, article["id"]), "buttons": ON_A_LINE}


def _asked(conn, article_id: int) -> list[dict]:
    """问过的：落在哪一句上的写明那一句，脚本把它摆回去；对不上的、整篇问的留在边栏里当链接。"""
    out: list[dict] = []
    whole = 0
    for row in queries.article_answers(conn, article_id):
        form = ask_forms.stored({"form": row["form"]})
        kind = form["id"] if form else ""
        slots = form["slots"] if form else {}
        if kind in TITLES:
            item = {"title": TITLES[kind], "line": slots["line"], "text": f"{TITLES[kind]}：{slots['line']}"}
        else:
            whole += 1
            if whole > LISTED and not slots.get("beside"):
                continue
            item = {"title": row["question"], "line": "", "text": row["question"]}
            kind = kind if kind == "here" else ""
        out.append({"id": row["id"], "kind": kind, "beside": slots.get("beside", ""), **item})
    return out
