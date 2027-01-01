"""生成搜索页、问 AI 的几页、以前写成的文章和一篇文章页，给 tools/ask_pages_smoke.cjs 在浏览器里验收。

不连库、不调模型。页面用真的模板、真的排版（readable、ask_arrange、ask_layout）和真的进度（ask_wait），只有资料和回答是编的。
"""

from __future__ import annotations

import argparse
import shutil
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace

from markupsafe import Markup

from researchlib import ask_arrange, ask_forms, ask_layout, ask_wait
from researchlib.web import made
from researchlib.web.article_ask import ON_A_LINE, WHOLE
from researchlib.web.ask_home import EXAMPLES, KINDS, TOPICS
from researchlib.web.routes import templates
from researchlib.web.search_pages import _periods, excerpt, said, who_wrote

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


def result(kind: str, answer: str, status: str) -> dict:
    """以前写成的一篇，和 ask_pages._answer 拼的一样。"""
    form = {"id": kind, "slots": FORMS[kind]}
    shown, title = passages(), ask_forms.title(form)
    layout = ask_layout.build(answer, shown, form).as_dict() if answer else None
    return {
        "id": 7, "status": status, "kind": kind, "title": title, "heading": ask_layout.heading(form, title),
        "scope": "只看合成作者甲", "error": "合成的出错原因。可以再来一遍。" if status == "error" else "",
        "can_retry": status == "error", "layout": layout, "long": status == "done",
        "next": [{"text": text, "href": "/search"} for text in (layout or {}).get("next", [])],
        "passages": 3, "articles": 3, "checks": [{"sentence": "合成的一句。", "problems": ["数字对不上"]}],
        "date": "2026-12-23", "model": "合成模型", "resend": {}, "nonce": "0" * 16, "same": {},
    }


# AI 挑好、排好的一页：三组，有长有短，有一处是财报里的几行。
TABLE = (
    "〔第 12 页〕\n（截至8月30日止年度，百万美元）\n商品收入：2026年 297,247；2025年 269,912\n"
    "会员费收入：2026年 5,907；2025年 5,323\n经营利润：2026年 11,685；2025年 10,383"
)
ASIDE = "".join(f"第{n}家店开在城郊，停车场很大，周末排队的人多，货架直接放在地上。" for n in range(6))


def picked(status: str = "done", *, whole: bool = False, **more) -> dict:
    """「AI 整理」那一块，和 made.block 拼的一样。"""
    items = [
        {"n": 1, "text": f"{ASIDE}{LONG}{ASIDE}", "title": "讲会员费的一篇"},
        {"n": 2, "text": SAID[1] + "，别人进价高，照这个价卖就亏。", "title": "讲四千种货的一篇"},
        {"n": 3, "text": TABLE, "title": "合成公司2026财年年度报告（截至2026年8月）", "author": "公司财报",
         "official": True, "heading": "管理层讨论与分析 › GROSS MARGIN〔毛利〕 › FISCAL 2026 COMPARED TO FISCAL 2025"},
        {"n": 4, "text": f"{ASIDE}{SAID[2]}，年费收得多了才扛得住。", "title": "标题特别长的一篇，" * 5},
    ]
    items = [{"author": "合成作者甲", "date": "2026-11-01", "heading": "", "before": "", "after": "",
              "url": f"/articles/{item['n']}?chunk=0", **item} for item in items]
    texts = [(LONG, "商品本身几乎按成本价卖"), (items[1]["text"], ""),
             ("会员费收入：2026年 5,907；2025年 5,323\n经营利润：2026年 11,685；2025年 10,383", ""),
             (f"{SAID[2]}，年费收得多了才扛得住。", "")]
    cuts = [ask_arrange.Cut(item["n"], *text) for item, text in zip(items, texts, strict=True)]
    lead = "合成公司的货几乎按成本价卖，赚的是会员费[1][3]。一种货的量够大，进价才压得下来[2]。新店先亏三年[4]。"
    shown = [
        {"number": at, **made._picked(item, cut, ask_arrange.told(lead, at))}
        for at, (item, cut) in enumerate(zip(items, cuts, strict=True), 1)
    ]
    for one in shown:
        one["words"] = made.words(one["shown"])
    groups = [
        {"title": "利润在会员费里", "items": [shown[0], shown[2]]},
        {"title": "货少，进价才压得下来", "items": [shown[1]]}, {"title": "", "items": [shown[3]]},
    ]
    done = {
        "lead": made._lead(lead, "" if whole else "/ask/7"), "picked": 4, "read": 240, "articles": 95,
        "groups": groups if whole else [], "model": "合成模型 · 想得最深", "found_href": "/search?q=1",
        "nonce": "3" * 16, "resend": {"q": "合成公司怎么赚钱"}, "same": {"depth": "full"}, "full": {"depth": "full"},
        "missed": False, "partial": False,
    }
    return {
        "id": 7, "status": status, "whole": whole, "title": "合成公司怎么赚钱", "error": "", "can_retry": False,
        "wait": None, "lead": "", "groups": [], "picked": 0, "nothing": "", "date": "2026-12-23",
    } | (done if status == "done" else {}) | more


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
    SimpleNamespace(id="one", author="合成作者甲", name="合成来源甲", kind="markdown"),
    SimpleNamespace(id="two", author="合成作者甲", name="合成来源乙", kind="wechat_mp"),
    SimpleNamespace(id="three", author="Synthetic Writer", name="Synthetic Letter", kind="markdown"),
]


# 采访：第 3 段是受访的人说的，第 5 段连作者的提问也摆出来了。
VOICES = {3: ("Mary Nelson、Li Si", True), 5: ("王小明", False)}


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
            article_id=number, text=text, peak=SimpleNamespace(body=text), more=more,
            heading="合成小节" if more else "",
            quotes=None, near="", aside=False, said="", zh=(), url=f"/articles/{number}?chunk=0",
            published_at=datetime(2026, 11, number, tzinfo=UTC),
        )
        shown = excerpt(fragment, GROUPS)
        voice = VOICES.get(number, ("", False))
        out.append(said(fragment, shown, title, WRITERS[writer], "Asia/Shanghai", voice, more="/search?article=2"))
    return out


def generate(output: Path) -> None:
    shutil.copytree(ROOT / "src/researchlib/web/static", output / "static", dirs_exist_ok=True)
    env = templates().env
    base = {
        "nav": "search", "canonical": "http://127.0.0.1/search", "public_host": "127.0.0.1", "query": "", "sources": [],
        "sample_banner": False, "site_gated": True, "find_href": "/search", "ask_href": "/ask",
        "panel": {"more": True, "days": [
            {"day": day, "rows": [
                {"href": f"/ask/{n}", "title": f"合成问题之{n}，问得很长的一句话摆不下", "on": n == 7, "note": ""}
                for n in numbers]}
            for day, numbers in (("今天", (9, 8)), ("昨天", (7, 6, 5)), ("12 月 20 日", range(4, 0, -1)))]},
    }

    def write(name: str, template: str, **context) -> None:
        (output / name).write_text(env.get_template(template).render({**base, **context}), encoding="utf-8")

    past = [{"href": f"/ask/{n}", "title": f"合成问题之{n}", "scope": "只看合成作者甲" if n % 2 else "",
             "date": "2026-12-23", "said": LONG} for n in range(1, 5)]
    info = dict.fromkeys(("author", "source", "company", "from", "to"), "")
    search = dict(
        title="搜索", problem="", llm_ready=True, subject="", whole_href="/search", one_article=False, kept={},
        when=_periods(date(2026, 12, 23), info), dates=info, passages=[], results=[],
        who_href="/search?q=1", when_href="/search?q=1",
    )
    models = [{"value": "", "label": "合成模型"}, {"value": "deepseek:high", "label": "合成模型，想得深"}]
    home = dict(
        **search, who=who_wrote(WRITERS, {}, info), kinds=KINDS, models=models, minutes=5,
        form_authors=["合成作者甲", "合成作者乙"],
        companies=["合成公司", "另一家"], topics=TOPICS, nonce="1" * 16, picked="",
    )
    forms = {name: dict(slots) for name, slots in EXAMPLES.items()}
    write("search.html", "search.html", **{**search, "who": home["who"]})
    write("home.html", "ask.html", **home, forms=forms)
    write("home-explain.html", "ask.html", **{**home, "picked": "explain"}, forms=forms)
    # 从一家公司的页面点过来：和谁比空着，等读者填。
    write("home-company.html", "ask.html", **{
        **home, "picked": "compare", "kept": {"company": 1}, "subject": "写到合成公司的文章"},
          forms={**forms, "compare": {"a": "合成公司", "b": ""}})
    found = {
        **search, "query": "合成公司怎么赚钱", "who": who_wrote(WRITERS, {"one": 3, "two": 5, "three": 1}, info),
        "view": "passage", "passages": founds(), "count": "9 段原文，出自 9 篇",
        "switch": {"text": "按文章看", "href": "/search?view=article"},
        "places": [{"text": "合成公司公司页", "href": "/companies/1"}], "page": 1, "pages": 1, "page_href": "?page=",
    }
    write("found.html", "search.html", **found)
    # 重新搜一次，新收进来的资料把次序换了。
    write("found-moved.html", "search.html", **{**found, "passages": found["passages"][::-1]})
    write("past.html", "ask_past.html", title="问过的", past=past, newer=0, older=2)
    shown = passages()
    write(
        "passages.html", "ask_passages.html", title="读过的原文", used=shown[:2], rest=shown[2:], terms=["续费率"],
        missing=[], feedback_error="",
        result={"id": 7, "title": "讲懂合成公司这门生意", "status": "done", "arranged": True},
    )
    for kind, answer in ANSWERS.items():
        write(f"{kind}.html", "answer.html", title=kind, result=result(kind, answer, "done"))
    write("error.html", "answer.html", title="出错", result=result("explain", "", "error"))
    # 交出去以后：分批读，从头再看一遍，好了。search.js 逐个取 /ask/7/part；没交成的（次数满了）写在框上面。
    stages = [{"stage": "reading", "done": 2, "total": 5}, {"stage": "checking"}]
    blocks = [
        picked("running", wait=ask_wait.progress(
            {"stats": {"progress": stage}, "citations": [{}] * 240}, ask_wait.TYPICAL["full"]))
        for stage in stages
    ]
    for number, block in enumerate([*blocks, picked()]):
        write(f"made-{number}.html", "_made.html", made=block)
    refused = {"problem": "今天问满了，3 小时后能再问。先看找到的原文。", "query": "合成公司怎么赚钱"}
    write("refused.html", "ask.html", **{**home, **refused, "passages": found["passages"]}, forms=forms)
    answered = {"asked": "只看合成作者甲", "scope_fields": {}, "llm_ready": True, "nonce": "2" * 16}
    write("made-running.html", "ask_made.html", **answered, passages=found["passages"], made=blocks[0])
    broken = picked("error", error="合成的出错原因。可以再来一遍。", can_retry=True)
    write("made-error.html", "ask_made.html", **answered, passages=found["passages"], made=broken)
    write("made.html", "ask_made.html", **answered, made=picked(whole=True))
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


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    generate(parser.parse_args().output)
