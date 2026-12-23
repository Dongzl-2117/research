"""生成搜索页、AI 回答几页和一篇文章页的合成页面，给 tools/ask_pages_smoke.cjs 在浏览器里验收。不连库、不调模型。

页面用真的模板、真的排版（ask_layout）和真的进度（ask_wait），只有资料和回答是编的。
"""

from __future__ import annotations

import argparse
import shutil
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace

from markupsafe import Markup

from researchlib import ask_forms, ask_layout, ask_wait
from researchlib.web.article_ask import ON_A_LINE, WHOLE
from researchlib.web.ask_home import EXAMPLES, TOPICS
from researchlib.web.routes import templates
from researchlib.web.search_pages import _periods, _who, said

ROOT = Path(__file__).resolve().parents[1]
FORMS = {
    "explain": {"company": "合成公司"},
    "compare": {"a": "合成公司", "b": "另一家"},
    "change": {"author": "合成作者甲", "company": "合成公司"},
    "debate": {"topic": "合成话题"},
    "critique": {"claim": "服务别人学不会，这就是护城河。"},
}
SAID = [
    "续费率到了九成，广告投放可以一直压着不涨", "每家店只放四千种货，单品的采购量才压得住供应商",
    "新店头三年都在亏",
]
LONG = "会员费占了利润的大头，商品本身几乎按成本价卖，所以客人每次来都觉得占了便宜，第二年接着交费。"
BODY = "\n\n".join(
    f"## 第{index}部分\n\n{LONG}[1「{SAID[0]}」]{LONG}[2]算下来每单能省[算：100*0.14=14]块钱。\n\n"
    f"{LONG}[3]{LONG}[2「{SAID[1]}」]"
    for index in range(1, 6)
)
RING = (
    "| 一圈 | 做到什么样 | 收的钱 |\n| --- | --- | --- |\n| 低加价 | 毛利率 11%，别处至少 25%[1] | |\n"
    "| 会员省到钱 | 平均一年省三百多美元[2] | |\n| 续费 | 续费率 92% 到 93%[1] | 年费从这里收，相当于销售额的 2%[2] |\n"
    "| 单品销量 | 四千种货分两千多亿美元[2] | |\n| 进价 | 供应商给最低价[3] | |\n"
    "| 回到开头 | 进价省下来的钱再让给会员[3] | |"
)
SPLIT = (
    "| 每卖 100 美元 | 进货 | 店面、工资和运费 | 利息、汇兑和别的净支出 | 剩下 |\n| --- | --- | --- | --- | --- |\n"
    "| 合成公司 | 88[1] | 9 | 1 | 2[算：11-9=2] |\n| 另一家 | 75 | 21 | | 4 |\n| 刚开业的一家 | 80 | 34 | | -14 |"
)
SHOPS = (
    "| 门店（家） | 1996 年 | 2016 年 | 2020 年 | 2024 年 | 2026 年 |\n| --- | --- | --- | --- | --- | --- |\n"
    "| 合成公司 | | | 1[1] | 5 | 7 |\n| 另一家 | 1 | 15 | 30[2] | 48 | 70 多 |"
)
NEXT = "\n\n## 接着问\n- 讲懂另一家这门生意\n- 合成公司的续费率还能涨多少\n- 新店为什么要亏三年\n"
ANSWERS = {
    "explain": f"{LONG}[1]\n\n{RING}\n\n{BODY}\n\n## 账\n\n{LONG}\n\n{SPLIT}\n\n## 门店\n\n{SHOPS}{NEXT}",
    "compare": (
        f"{LONG}[1]\n\n| | 合成公司 | 另一家 |\n| --- | --- | --- |\n| 利润从哪里来 | 会员费[1] | 商品差价[2] |\n"
        f"| 一家店几种货 | 4000 种[2] | 20000 种[3] |\n\n{BODY}{NEXT}"
    ),
    "change": (
        f"{LONG}[1]\n\n| 时间 | 在想的事 | 当时的做法 | 当时的估值 |\n| --- | --- | --- | --- |\n"
        "| 2025 年 1 月到 6 月 | 看不懂需求 | 没买 | 从 100 倍跌到 50 倍 |\n"
        "| 2026 年 1 月到 3 月 | 想通了 | 建仓 | 13 倍 |\n\n"
        f"{BODY}\n\n## 现在的判断\n\n{LONG}[1]{NEXT}"
    ),
    "debate": (
        f"{LONG}[1]\n\n## 钱花得值不值\n\n{LONG}\n\n### 合成作者甲\n\n{LONG}[1「{SAID[0]}」]\n\n"
        f"### 合成作者乙\n\n{LONG}[2]\n\n---\n\n{LONG}\n\n## 现在的分歧\n\n{LONG}[3]{NEXT}"
    ),
    "critique": (
        f"站得住：服务别人学不会\n站不住：这就是护城河｜护城河在翻台率上\n\n{LONG}[1]\n\n{BODY}\n\n"
        f"## 改过的说法\n\n{LONG}[2]{NEXT}"
    ),
}


def passages() -> list[dict]:
    return [
        {"n": n, "article_id": 8 + n, "ord": 0, "title": f"合成研究之{n}", "author": "合成作者" + "甲乙丙"[n - 1],
         "date": f"2026-1{n - 1}-01", "heading": "", "text": f"前面一句。{said}。后面一句。", "before": "", "after": "",
         "url": f"/articles/{8 + n}?chunk=0", "cited": True, "key": f"{8 + n}:0:" + "a" * 32, "marked": n == 2}
        for n, said in enumerate(SAID, start=1)
    ]


def result(kind: str, answer: str, status: str, stats: dict | None = None) -> dict:
    form = {"id": kind, "slots": FORMS[kind]}
    shown, title = passages(), ask_forms.title(form)
    row = {"answer": answer, "citations": shown, "stats": stats or {}}
    wait = None
    if status == "running":
        wait = ask_wait.progress(row, ask_wait.TYPICAL["full"])
        if not answer:
            wait["glimpses"] = ask_wait.glimpses(shown, [], 0)
    layout = ask_layout.build(answer, shown, form).as_dict() if answer else None
    return {
        "id": 7, "status": status, "kind": kind, "title": title, "heading": ask_layout.heading(form, title),
        "scope": "只看合成作者甲", "error": "合成的出错原因。可以重写。" if status == "error" else "",
        "can_retry": status == "error", "layout": layout, "wait": wait,
        "next": [{"text": text, "href": "/ask"} for text in (layout or {}).get("next", [])],
        "passages": 3, "articles": 3, "failed": 0, "checks": [{"sentence": "合成的一句。", "problems": ["数字对不上"]}],
        "date": "2026-12-23", "model": "合成模型", "again": False, "partial": False, "resend": {}, "nonce": "0" * 16,
        "same": {}, "full": {},
    }


# 文章页：选中的那句跨着一个加粗，后面还有一长段。
PICKED = "每卖出一单只赚两块钱，所以要靠会员费补回来，"
ARTICLE = "".join(
    f"<p>第{index}段。{LONG}</p>" if index != 4 else
    f"<p>前面半句。每卖出一单<strong>只赚两块钱</strong>，所以要靠会员费补回来，{LONG}</p>"
    for index in range(1, 25)
)


def article(**context) -> dict:
    asked = [
        {"id": 21, "kind": "against", "title": "别人怎么看", "line": PICKED, "beside": "", "text": "别人怎么看"},
        {"id": 22, "kind": "here", "title": "会员费能涨吗？", "line": "", "beside": "第9段。会员费占了利润的大头",
         "text": "会员费能涨吗？"},
        {"id": 23, "kind": "line", "title": "这句说的是什么", "line": "后来改掉了的一句话。", "beside": "",
         "text": "这句说的是什么：后来改掉了的一句话。"},
        {"id": 24, "kind": "", "title": "以前问的", "line": "", "beside": "", "text": "以前问的"},
        {"id": 20, "kind": "line", "title": "这句说的是什么", "line": PICKED, "beside": "", "text": "这句说的是什么"},
    ]
    rows = [{"text": WHOLE, "href": "/ask?article=1", "here": True}, {"text": "挑这篇的毛病", "href": "/ask"}]
    return {
        "title": "合成文章", "article": {"id": 1, "title": "合成文章", "duplicate_of": None},
        "source": SimpleNamespace(id="synthetic", author="合成作者甲", name="合成来源", timeline=False),
        "date": "2026-12-01", "iso": "2026-12-01",
        "asks": {"rows": rows, "asked": asked, "buttons": ON_A_LINE}, **context,
    }


# 搜索页上的几段原文：短的一眼看完，长的中间一句最要紧（前后都收着），英文的，几十个字的长标题。
GROUPS = [(1.0, ("合成公司",)), (0.5, ("赚钱",))]
KEY = "合成公司赚钱靠会员费，因为商品按成本价卖，会员才愿意每年续费。"
FILLER = "第{}家店开在城郊，停车场很大，周末排队的人多，货架直接放在地上。"
WRITERS = [
    SimpleNamespace(id="one", author="合成作者甲", name="合成来源甲"),
    SimpleNamespace(id="two", author="合成作者甲", name="合成来源乙"),
    SimpleNamespace(id="three", author="Synthetic Writer", name="Synthetic Letter"),
]


def founds() -> list[dict]:
    around = ["".join(FILLER.format(f"{k}{n}") for n in range(8)) for k in (1, 2)]
    english = "The parking lot is large and the lines are long on weekends. " * 9
    texts = [
        ("短的一篇", KEY, 0, 0), ("长的一篇", f"{around[0]}\n\n{KEY}\n\n{around[1]}", 1, 3),
        ("A long letter about 合成公司 membership economics", english + KEY + english, 2, 0),
        ("标题特别长的一篇，" * 6, around[0], 0, 0), *((f"后面第 {n} 篇", KEY + around[0], 1, 0) for n in range(5)),
    ]
    out = []
    for number, (title, text, writer, more) in enumerate(texts, 1):
        fragment = SimpleNamespace(
            text=text, peak=SimpleNamespace(body=text), heading="合成小节" if more else "", more=more,
            url=f"/articles/{number}?chunk=0", published_at=datetime(2026, 11, number, tzinfo=UTC),
        )
        out.append(said(fragment, title, WRITERS[writer], GROUPS, "Asia/Shanghai", more="/search?article=2"))
    return out


def generate(output: Path) -> None:
    shutil.copytree(ROOT / "src/researchlib/web/static", output / "static", dirs_exist_ok=True)
    env = templates().env
    base = {
        "nav": "search", "canonical": "http://127.0.0.1/search", "public_host": "127.0.0.1", "query": "", "sources": [],
        "sample_banner": False, "site_gated": True,
    }

    def write(name: str, template: str, **context) -> None:
        (output / name).write_text(env.get_template(template).render({**base, **context}), encoding="utf-8")

    past = [{"href": f"/ask/{n}", "title": f"合成问题之{n}", "scope": "只看合成作者甲" if n % 2 else "",
             "date": "2026-12-23", "said": LONG} for n in range(1, 5)]
    info = dict.fromkeys(("author", "source", "company", "from", "to"), "")
    search = dict(
        title="搜索", problem="", problem_at="", subject="", whole_href="/search", one_article=False, kept={},
        when=_periods(date(2026, 12, 23), info), dates=info, passages=[], results=[],
    )
    home = dict(
        **search, who=_who(WRITERS, {}, info), llm_ready=True, form_authors=["合成作者甲", "合成作者乙"],
        companies=["合成公司", "另一家"], topics=TOPICS, past=past, nonce="1" * 16,
    )
    forms = {name: dict(slots) for name, slots in EXAMPLES.items()}
    write("home.html", "search.html", **home, forms=forms)
    # 从一家公司的页面点过来：和谁比空着，等读者填。
    write("home-company.html", "search.html", **{**home, "kept": {"company": 1}, "subject": "写到合成公司的文章"},
          forms={**forms, "compare": {"a": "合成公司", "b": ""}})
    models = [{"value": "", "label": "合成模型"}, {"value": "deepseek:high", "label": "合成模型，想得深"}]
    found = {
        **search, "query": "合成公司怎么赚钱", "who": _who(WRITERS, {"one": 3, "two": 5, "three": 1}, info),
        "view": "passage", "passages": founds(), "count": "9 段原文，出自 9 篇",
        "switch": {"text": "按文章看", "href": "/search?view=article"},
        "places": [{"text": "合成公司公司页", "href": "/companies/1"}], "page": 1, "pages": 1, "page_href": "?page=",
        "offer": {"ready": True, "models": models, "nonce": "2" * 16, "fields": {"q": "合成公司怎么赚钱"}},
    }
    write("found.html", "search.html", **found)
    # 重新搜一次，新收进来的资料把次序换了。
    write("found-moved.html", "search.html", **{**found, "passages": found["passages"][::-1]})
    write("past.html", "ask_past.html", title="问过的", past=past, newer=0, older=2)
    shown = passages()
    write(
        "passages.html", "ask_passages.html", title="用到的原文", used=shown[:2], rest=shown[2:], terms=["续费率"],
        missing=[], feedback_error="", result={"id": 7, "title": "讲懂合成公司这门生意", "status": "done"},
    )
    for kind, answer in ANSWERS.items():
        write(f"{kind}.html", "answer.html", title=kind, result=result(kind, answer, "done"))
    write("error.html", "answer.html", title="出错", result=result("explain", "", "error"))
    # 写的过程：还在读，写了三节，写了五节，写好了。ask.js 逐个取 /ask/7/part。
    writing, full = {"progress": {"stage": "writing"}}, ANSWERS["explain"]
    steps = [
        ("", "running", {"progress": {"stage": "reading", "done": 2, "total": 5}}),
        (full[: full.index("## 第4部分")], "running", writing),
        (full[: full.index("## 接着问")], "running", writing),
        (full, "done", None),
    ]
    write("article.html", "article.html", **article(body_language="zh", body_html=Markup(ARTICLE)))
    pairs = [
        {"en": Markup(f"<p>Paragraph {n} about membership fees and thin margins.</p>"),
         "zh": Markup(f"<p>第{n}段。{LONG}</p>"), "anchor": f"p-{n}"}
        for n in range(1, 13)
    ]
    write("article-pairs.html", "article.html", **article(
        body_language="pairs", has_translation=True, translation_complete=True, pairs=pairs))
    note = {"id": 31, "body": "", "wait": "正在写", "error": "", "can_retry": False}
    said = ask_layout.beside(f"{SAID[2]}[3]。\n\n他算过这笔账[1「{SAID[0]}」]，{LONG}", passages(), "a31-")
    write("note-running.html", "_note.html", note=note)
    write("note-done.html", "_note.html", note={**note, "wait": "", "body": said})
    write("note-error.html", "_note.html", note={**note, "wait": "", "error": "合成的出错原因。", "can_retry": True})
    write("running.html", "answer.html", title="正在写：讲懂合成公司这门生意", result=result("explain", *steps[0]))
    for number, step in enumerate(steps):
        write(f"part-{number}.html", "_answer.html", title="", result=result("explain", *step))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    generate(parser.parse_args().output)
