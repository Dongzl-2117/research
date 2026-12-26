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
    ("line", "解释这句", "这句说的是什么"),
    ("before", "以前也这么说吗", "以前怎么说"),
    ("against", "谁不同意", "别人怎么看"),
)
TITLES = {kind: title for kind, _label, title in ON_A_LINE}
WHOLE = "这篇讲的是什么道理？"
# 公司财报里没有谁的看法，问的是这一份里的数。
IN_A_FILING = ("收入和利润为什么变化？", "哪块业务在增长、哪块在下滑？", "存货、应收款和现金流有什么变化？")
# 财报以外的文件（raw_meta.paper）各问什么。
_IN_THE_NEWS = ("这件事是什么，为什么这么做？", "对收入和利润有什么影响？")
IN_A_PAPER = {
    "annual": ("它靠什么赚钱？", "它说对手是谁，自己凭什么赢？", "它往后打算怎么走？"),
    "prospectus": ("它靠什么赚钱，成本花在哪里？", "它说自己凭什么比对手强？", "它想做成一家什么样的公司？"),
    "update": _IN_THE_NEWS,
    "8-k": _IN_THE_NEWS,
    "relations": ("管理层怎么解释利润和现金流的变化？", "投资者问得最多的是什么，管理层怎么答？"),
    "call": ("管理层说收入和利润为什么变？", "分析师追问得最多的是什么，管理层怎么答？", "接下来钱打算花在哪？"),
    "talk": ("他说这门生意靠什么赢？", "他说接下来最要紧的是什么？"),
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
    """搜索页上那一句现成的问法，填好。"""
    slots = {f"slot_{name}": text for name, text in form["slots"].items()}
    return "/search?" + urlencode({"form": form["id"], **slots}) + f"#f-{form['id']}"


def of_author(name: str, source: str, last: datetime | None, zone: str) -> dict | None:
    """作者页上的按钮：还在写的，问最近三个月的主要判断。按下去直接交（和按天那一页一样），这句话里没有可搜的词。

    停更了的没有这一句，旁边的框就能搜这位作者。
    """
    now = datetime.now(ZoneInfo(zone))
    if last is None or last < now - timedelta(days=WRITING_DAYS):
        return None
    since = str(now.date() - timedelta(days=RECENT_DAYS))
    fields = {"author": name, "from": since, "q": RECENT} | ({"source": source} if source else {})
    return {"text": "让 AI 挑出最近三个月的主要判断", "fields": fields}


def panel(conn, article: dict, source, sources) -> dict:
    """文章页要的：「问这篇」的几句，和这一篇上问过的。"""
    official = source.kind in OFFICIAL_KINDS
    here = IN_A_PAPER.get((article["raw_meta"] or {}).get("paper"), IN_A_FILING) if official else (WHOLE,)
    rows = [
        {"text": question, "href": "/search?" + urlencode({"article": article["id"], "q": question}), "here": True}
        for question in here
    ]
    # 几位作者写过，只数作者：公司自己的财报也算一位的话，只有一个人写过的公司会提示「几位作者在争什么」。
    written = [item.id for item in authored_sources(sources)]
    subject = None if official else queries.article_subject(conn, article["id"], written)
    if subject:
        if source.author and subject["by_author"] >= SEVERAL:
            form = {"id": "change", "slots": {"author": source.author, "company": subject["name"]}}
            rows.append({"text": ask_forms.title(form), "href": href(form)})
        # 公司页的论点里真有两个人看法不同的才问；几位作者都写过不等于在争（Zhilin 12-25：「不要为了看空而看空」）。
        if subject["authors"] >= 2 and theses.disputed(conn, subject["id"]):
            form = {"id": "debate", "slots": {"topic": subject["name"]}}
            rows.append({"text": ask_forms.title(form), "href": href(form)})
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
