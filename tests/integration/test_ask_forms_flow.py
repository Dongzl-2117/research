"""问库的几种现成问法：真实数据库、合成资料、假模型。找哪些原文、怎么交给模型、写完怎么核对和改。"""

import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from researchlib import ask as ask_module
from researchlib import ask_forms, ask_gather, ask_quotes
from researchlib.ingest.model import ParsedDoc
from researchlib.ingest.store import store_documents
from researchlib.llm import LLMError
from researchlib.sources import enabled_sources, load_sources
from researchlib.web.app import create_app
from researchlib.web.queries import Scope

SHANGHAI = ZoneInfo("Asia/Shanghai")
START = datetime(2024, 1, 10, 9, 0, tzinfo=SHANGHAI)


def _store(conn, settings, source_id, name, body, *, day=0, title=""):
    source = next(item for item in load_sources(settings.sources_path) if item.id == source_id)
    doc = ParsedDoc(
        external_id=f"{source_id}/{name}", title=title or name, published_at=START + timedelta(days=day),
        body_md=body, raw_meta={}, image_refs=[],
    )
    report = store_documents(
        conn, source=source, docs=[doc], data_dir=settings.data_dir, archive_files=1, images_in_archive=0, errors=[],
    )
    assert not report.errors, report.errors
    return conn.execute(
        "SELECT id FROM articles WHERE external_id = %s", (doc.external_id,)
    ).fetchone()["id"]


def _sources(settings):
    return enabled_sources(load_sources(settings.sources_path))


def _scope(settings, **extra):
    return Scope(source_ids=[source.id for source in _sources(settings)], **extra)


class Model:
    """按系统提示分得出是哪一步：扩词、摘录、写、改。每一步的回话可以换。"""

    def __init__(self):
        self.calls: list[tuple[str, str, str]] = []
        self.draft = "写好了[1]。"
        self.fixes: str | Exception = "{}"
        self.extract = lambda text: f"方伟 2024-01-10：摘了一条[{re.search(r'^\[(\d+)\]', text, re.M)[1]}]"

    def __call__(self, _settings, messages, **_kwargs):
        system, text = messages[0]["content"], messages[1]["content"]
        step = {ask_module.EXPAND_PROMPT: "expand", ask_quotes.REPAIR: "repair"}.get(system)
        if step is None:
            step = "extract" if "做摘录" in system else "write"
        self.calls.append((step, system, text))
        if step == "expand":
            return '{"要点": ["仓储店一共卖多少种商品"]}', "synthetic"
        if step == "extract":
            return self.extract(text), "synthetic"
        if step == "repair":
            if isinstance(self.fixes, Exception):
                raise self.fixes
            return self.fixes, "synthetic"
        return self.draft, "synthetic"

    def steps(self):
        return [step for step, _system, _text in self.calls]

    def text(self, step):
        return next(text for name, _system, text in self.calls if name == step)


@pytest.fixture
def model(monkeypatch):
    fake = Model()
    monkeypatch.setattr(ask_module, "llm_configured", lambda _settings: True)
    monkeypatch.setattr(ask_module, "chat", fake)
    return fake


COSTCO = (
    "开市客的毛利率只有 11%，运营费用率 9%，差额就是利润。会员费一年收 46 亿美元，几乎全是利润。\n\n"
    "开市客一家店只放 3800 种商品，每种商品的采购量是同行的几十倍，供应商愿意给最低价。"
)


def test_explain_reads_writes_and_corrects_in_one_go(conn, settings, model):
    _store(conn, settings, "fangwei-mp", "costco", COSTCO, title="仓储店的账")
    model.draft = (
        "开市客毛利率 11%[1「开市客的毛利率只有11%运营费用率9%」]，会员费一年 46 亿美元[1]。"
        "一家店放 5200 种商品[1]。\n\n## 接着问\n- 会员费还能涨多少"
    )
    model.fixes = '{"1": "一家店放 3800 种商品[1]。"}'
    with TestClient(create_app(settings)) as client:
        made = client.post("/api/v1/ask", json={"form": "explain", "slots": {"company": "开市客"}}).json()
        saved = client.get(f"/api/v1/answers/{made['id']}").json()
        page = client.get(f"/ask/{made['id']}").text
        history = client.get("/ask").text
    assert saved["question"] == "讲懂开市客这门生意" and saved["status"] == "done"
    assert saved["scope"]["form"] == {"id": "explain", "slots": {"company": "开市客"}}
    assert model.steps() == ["expand", "write", "repair"]
    # 固定要找的几个方面告诉扩词那一步，不让它重复写。
    assert "开市客的护城河是什么" in model.text("expand")
    assert "今天是 20" in model.text("write") and "方伟（2024-01-10 到 2024-01-10）" in model.text("write")
    # 原话换成库里的原字，错的数改对了，核对的结果记在 stats。
    assert "[1「开市客的毛利率只有 11%，运营费用率 9%」]" in saved["answer"]
    assert "3800 种" in saved["answer"] and "5200" not in saved["answer"]
    assert saved["checks"] == [] and saved["stats"]["form"] == "explain"
    assert saved["stats"]["quotes"]["kept"] == 1
    assert saved["stats"]["repair"] == {"found": 1, "changed": 1, "left": []}
    assert saved["citations"][0]["cited"] is True
    # 旧的回答页也看得：标记只剩编号。
    assert "「开市客的毛利率" not in saved["answer_html"] and 'href="#c-1"' in saved["answer_html"]
    assert "3800 种" in page and "需要回原文核对" not in page
    assert "讲懂开市客这门生意" in history


def test_a_failed_repair_keeps_the_draft_and_records_what_is_left(conn, settings, model):
    _store(conn, settings, "fangwei-mp", "costco", COSTCO)
    model.draft = "开市客一家店放 5200 种商品[1]。"
    model.fixes = LLMError("合成模型故障")
    with TestClient(create_app(settings)) as client:
        made = client.post("/api/v1/ask", json={
            "form": "explain", "slots": {"company": "开市客"}, "unlisted": True, "wait": True,
        }).json()
        assert "讲懂开市客" not in client.get("/ask").text
    assert made["status"] == "done" and made["answer"] == model.draft
    assert made["checks"] == [{"sentence": model.draft, "refs": [1], "problems": ["数字 5200 在标的出处里找不到"]}]
    assert made["stats"]["repair"]["found"] == 1 and made["stats"]["repair"]["changed"] == 0


def test_long_material_is_read_in_batches_and_the_most_used_passage_comes_in_full(conn, settings, model, monkeypatch):
    for index in range(6):
        _store(conn, settings, "fangwei-mp", f"costco-{index}", f"第 {index} 年。" + COSTCO * 3, day=index * 40)
    monkeypatch.setattr(ask_module, "BATCH_CHARS", 700)
    monkeypatch.setattr(ask_module, "SINGLE_CALL_CHARS", 1500)
    failed: list[str] = []

    def extract(text):
        if not failed:
            failed.append(text)
            raise LLMError("合成的一批失败")
        numbers = re.findall(r"^\[(\d+)\]", text, re.M)
        return "\n".join(f"方伟 2024-01-10：会员费几乎全是利润[{number}]" for number in numbers)

    model.extract = extract
    model.draft = "会员费几乎全是利润[2]。"
    with TestClient(create_app(settings)) as client:
        made = client.post(
            "/api/v1/ask", json={"form": "explain", "slots": {"company": "开市客"}, "wait": True},
        ).json()
    assert made["status"] == "done", made
    systems = {step: system for step, system, _text in model.calls}
    assert systems["extract"].startswith("你在读一批资料") and "题目是「讲懂开市客这门生意」" in systems["extract"]
    written = model.text("write")
    assert "资料分批读过了" in written and "附上全文" in written and "采购量是同行的几十倍" in written
    assert len(written) <= 1500 and len(made["stats"]["failed_batches"]) == 1
    # 哪一批没读到只记在 stats，不叫模型写进文章。
    assert "读取失败" not in written


def test_change_covers_every_article_of_that_author_in_order(conn, settings, model):
    ids = [
        _store(
            conn, settings, "fangwei-zsxq" if index % 2 else "fangwei-mp", f"pdd-{index}", day=index * 30,
            title=f"第 {index} 次谈拼多多",
            body=f"拼多多的看法第 {index} 次更新：市盈率 {10 + index} 倍。" + "拼多多的低价来自供应链效率。" * 5,
        )
        for index in range(9)
    ]
    other = _store(conn, settings, "latepost", "pdd-other", "拼多多的看法，另一位作者写的市盈率 99 倍。" * 5, day=3)
    form = ask_forms.clean("change", {"author": "方伟", "company": "拼多多"})
    found = ask_gather.gather(conn, form, _scope(settings), _sources(settings), purpose="deep")
    assert {passage.article_id for passage in found.passages} == set(ids) and other not in ids
    assert found.outline == [
        f"{(START + timedelta(days=index * 30)).date()} 《第 {index} 次谈拼多多》" for index in range(9)
    ]
    # 份量很小时也隔着取，头尾都在。
    few = ask_gather.evenly(ids, 3)
    assert few == [ids[0], ids[4], ids[8]] and ask_gather.evenly(ids, 1) == [ids[8]] and ask_gather.evenly(ids, 0) == []
    with TestClient(create_app(settings)) as client:
        made = client.post("/api/v1/ask", json={**{"form": form["id"], "slots": form["slots"]}, "wait": True}).json()
    dates = [item["date"] for item in made["citations"]]
    assert dates == sorted(dates) and made["question"] == "方伟对拼多多的看法怎么变的"
    assert "一共 9 篇" in model.text("write") and "《第 8 次谈拼多多》" in model.text("write")


def test_compare_keeps_both_companies_when_one_is_written_about_far_more(conn, settings):
    for index in range(30):
        _store(conn, settings, "fangwei-mp", f"pdd-{index}", day=index,
               body=f"拼多多靠广告赚钱，第 {index} 份笔记。" + f"拼多多的商业模式第 {index} 条：商家竞价买流量。" * 6)
    small = _store(conn, settings, "latepost", "wmt", day=50,
                   body="沃尔玛靠门店赚钱，商业模式是薄利多销，一年收入 6500 亿美元。" * 3)
    both = _store(conn, settings, "latepost", "both", day=60,
                  body="拼多多和沃尔玛的差别：一个没有门店，一个有上万家门店。" * 3)
    form = ask_forms.clean("compare", {"a": "拼多多", "b": "沃尔玛"})
    for purpose in ("display", "fast", "deep"):
        found = ask_gather.gather(conn, form, _scope(settings), _sources(settings), purpose=purpose)
        ids = [passage.article_id for passage in found.passages]
        assert {small, both} <= set(ids[:12]), purpose
        assert len({(p.article_id, p.ord) for p in found.passages}) == len(found.passages)
        assert {company["name_zh"] for company in found.companies} == {"拼多多", "沃尔玛"}


def test_debate_gives_every_author_a_turn(conn, settings):
    for index in range(40):
        _store(conn, settings, "fangwei-mp", f"ai-{index}", day=index,
               body=f"数据中心的投资第 {index} 次估算：折旧会压低利润。" + f"数据中心投资太多，第 {index} 条理由。" * 5)
    late = _store(conn, settings, "latepost", "ai", "数据中心的投资不算多，客户已经签了三年的合同。" * 4, day=3)
    form = ask_forms.clean("debate", {"topic": "数据中心的投资是不是太多"})
    found = ask_gather.gather(conn, form, _scope(settings), _sources(settings), purpose="fast")
    assert late in [passage.article_id for passage in found.passages[:3]]


def test_questions_on_a_sentence_look_elsewhere_and_skip_reposts(conn, settings, model):
    line = "拼多多不自己囤货，是因为囤货要压资金，还要自己判断卖什么。"
    around = "这一段讲平台和自营的差别。" * 6
    home = _store(conn, settings, "fangwei-mp", "home", f"{around}{line}{around}", day=30, title="平台和自营")
    repost = _store(conn, settings, "heiheiwuchang", "repost", day=31,
                    body=f"转发一段。{line}说得好。" + "后面是别的内容。" * 9)
    earlier = _store(conn, settings, "fangwei-zsxq", "earlier", day=1, title="早先的说法",
                     body="拼多多不囤货，资金周转快，早就这么看。" * 20)
    other = _store(conn, settings, "latepost", "other", day=40,
                   body="拼多多已经开始自营囤货，仓库里压着品牌商的库存。" * 5)
    sources, scope = _sources(settings), _scope(settings, article_id=home)

    def found(form_id):
        form = ask_forms.clean(form_id, {"line": line})
        ask_gather.check(form, scope, sources)
        got = ask_gather.gather(conn, form, scope, sources, purpose="fast")
        return {passage.article_id for passage in got.passages}

    assert found("line") == {home}
    assert found("before") == {earlier}
    assert found("against") == {other} and repost != other
    with TestClient(create_app(settings)) as client:
        made = client.post("/api/v1/ask", json={
            "form": "before", "slots": {"line": line}, "article": home, "wait": True,
        }).json()
        assert made["status"] == "done" and made["scope"]["article_id"] == home
        # 文章页的问法不点名就是快答，不扩词。
        assert made["stats"]["llm"]["depth"] == "fast" and model.steps() == ["write"]
        assert "选中的那句出自《平台和自营》，方伟，2024-02-09" in model.text("write")
        # 「问过的」只列读者自己打的问题。
        assert "他以前也这么说吗" not in client.get(f"/articles/{home}").text


def test_english_passages_are_handed_over_in_their_chinese_translation(conn, settings):
    filler = "The company sells many things to many people in many places. " * 12
    body = "\n\n".join([filler + f"Part {n}." for n in range(9)] + [
        "Costco keeps gross margin near 11% and earns membership fees of $4.6 billion. " * 6
    ])
    article = _store(conn, settings, "stratechery", "costco-en", body, title="Costco Economics")
    originals = conn.execute(
        "SELECT ord, body FROM article_chunks WHERE article_id = %s AND ord < 10000 ORDER BY ord", (article,)
    ).fetchall()
    wanted = next(row["ord"] for row in originals if "11%" in row["body"])
    current = conn.execute("SELECT content_hash FROM articles WHERE id = %s", (article,)).fetchone()["content_hash"]
    conn.execute(
        "INSERT INTO article_translations(article_id,content_hash,title_zh,body_html,body_text,complete)"
        " VALUES(%s,%s,'开市客的账','<p>译文</p>','译文',true)", (article, current),
    )
    zh = ["这家公司在很多地方卖很多东西。"] * 5 + ["Costco 的毛利率在 11% 左右，会员费 46 亿美元。", "后面一段。"]
    for ord_, text in enumerate(zh):
        conn.execute(
            "INSERT INTO article_chunks(article_id,ord,heading,body,lang,anchor) VALUES(%s,%s,'',%s,'zh',%s)",
            (article, 10000 + ord_, text, f"p-{ord_ + 1}"),
        )
    conn.commit()
    form = ask_forms.clean("explain", {"company": "开市客"})
    found = ask_gather.gather(conn, form, _scope(settings), _sources(settings), purpose="deep")
    keys = [(passage.ord, passage.lang) for passage in found.passages]
    assert (10005, "zh") in keys and all(lang == "zh" for _ord, lang in keys) and len(keys) == len(set(keys))
    assert wanted < 10000
    hit = next(passage for passage in found.passages if passage.ord == 10005)
    assert hit.title == "开市客的账" and hit.url.endswith("?chunk=10005#p-6")


def test_an_unknown_company_is_searched_as_one_name(conn, settings):
    target = _store(conn, settings, "latepost", "noodle", "好面馆的商业模式是中央厨房加小店，一碗面赚三块钱。" * 4)
    _store(conn, settings, "latepost", "noise", "面馆很多，好的商业模式不多，赚钱很难。" * 4)
    form = ask_forms.clean("explain", {"company": "好面馆"})
    found = ask_gather.gather(conn, form, _scope(settings), _sources(settings), purpose="deep")
    assert {passage.article_id for passage in found.passages} == {target}


def test_preview_shows_what_would_be_read_without_asking_the_model(conn, settings, model):
    _store(conn, settings, "fangwei-mp", "costco", COSTCO)
    with TestClient(create_app(settings)) as client:
        seen = client.post("/api/v1/ask", json={
            "form": "explain", "slots": {"company": "开市客"}, "preview": True,
        }).json()
        free = client.post("/api/v1/ask", json={"question": "开市客的毛利率", "preview": True}).json()
    assert seen["id"] is None and seen["status"] == "preview" and seen["citations"] and "方伟" in seen["about"]
    assert free["citations"] and free["about"] == ""
    assert model.calls == [] and conn.execute("SELECT count(*) AS n FROM llm_answers").fetchone()["n"] == 0


@pytest.mark.parametrize(("body", "said"), [
    ({"form": "nope", "slots": {}}, "没有这种问法"),
    ({"form": "explain", "slots": {}}, "还没填公司"),
    ({"form": "line", "slots": {"line": "一句话"}}, "带上 article"),
    ({"form": "explain", "slots": {"company": "开市客"}, "article": 1}, "不能只问一篇"),
    ({"form": "change", "slots": {"author": "王小明", "company": "开市客"}}, "有这几位"),
])
def test_requests_that_do_not_fit_the_form_are_refused(conn, settings, model, body, said):
    with TestClient(create_app(settings)) as client:
        refused = client.post("/api/v1/ask", json=body)
    assert refused.status_code == 400 and said in refused.json()["error"]["message"]
    assert model.calls == []


def test_retry_keeps_the_form(conn, settings, model):
    _store(conn, settings, "fangwei-mp", "costco", COSTCO)
    good, model.draft = model.draft, ""
    with TestClient(create_app(settings)) as client:
        made = client.post("/api/v1/ask", json={"form": "explain", "slots": {"company": "开市客"}}).json()
        assert client.get(f"/api/v1/answers/{made['id']}").json()["status"] == "error"
        model.draft = good
        client.post(f"/ask/{made['id']}/retry", follow_redirects=False)
        saved = client.get(f"/api/v1/answers/{made['id']}").json()
    assert saved["status"] == "done" and saved["stats"]["form"] == "explain" and saved["answer"] == good
