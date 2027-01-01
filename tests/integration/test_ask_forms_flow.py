"""几种现成问法：真实数据库、合成资料、假模型。找哪些原文、怎么交给模型、排好以后怎么核对和改。"""

from dataclasses import replace
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

import arranging
from researchlib import ask as ask_module
from researchlib import ask_forms, ask_gather, ask_style, embeddings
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


@pytest.fixture
def model(monkeypatch):
    return arranging.use(monkeypatch)


COSTCO = (
    "开市客的毛利率只有 11%，运营费用率 9%，差额就是利润。会员费一年收 46 亿美元，几乎全是利润。\n\n"
    "开市客一家店只放 3800 种商品，每种商品的采购量是同行的几十倍，供应商愿意给最低价。"
)


RIVAL = "照着开市客的价钱卖的对手，进货价要高出三个点还多，卖一件亏一件。开市客不怕他们学，怕的是自己先涨价。"
ASKED = {"form": "explain", "slots": {"company": "开市客"}, "wait": True}


def _two_groups(lead: str):
    """两篇各取一处。lead 里的 {账}、{对手} 换成那两条资料的编号。"""

    def arrange(text):
        account = arranging.pick(text, "仓储店的账", "差额就是利润", "几乎全是利润", key="会员费一年收 46 亿美元")
        rival = arranging.pick(text, "对手的账", "卖一件亏一件", "怕的是自己先涨价")
        return arranging.page(
            ("差价刚够开店，利润在会员费里", [account]), ("对手学不来这个价钱", [rival]),
            lead=lead.replace("{账}", str(account["n"])).replace("{对手}", str(rival["n"])),
            steps=("钱从哪里来：会员费", "什么会动摇它：没有"),
        )

    return arrange


def test_the_authors_words_are_what_the_reader_gets(conn, settings, model):
    """读一遍、排好、从头看一遍、开头几句拿原文核对：页面上是原文，AI 写的只有开头两三句和小标题。"""
    _store(conn, settings, "fangwei-mp", "costco", COSTCO, title="仓储店的账")
    _store(conn, settings, "latepost", "rival", RIVAL, title="对手的账", day=9)
    model.expand = '{"要点": ["仓储店一共卖多少种商品"]}'
    model.arrange = _two_groups("会员费一年收 52 亿美元，几乎全是利润[{账}]。对手照这个价钱卖，卖一件亏一件[{对手}]。")
    model.repair = '{"1": "会员费一年收 46 亿美元，几乎全是利润[1]。"}'
    with TestClient(create_app(settings)) as client:
        made = client.post("/api/v1/ask", json={**ASKED, "wait": False}).json()
        saved = client.get(f"/api/v1/answers/{made['id']}").json()
        page = client.get(f"/ask/{made['id']}").text
        history = client.get("/ask/past").text
    assert saved["question"] == "讲懂开市客这门生意" and saved["status"] == "done"
    assert saved["scope"]["form"] == {"id": "explain", "slots": {"company": "开市客"}}
    assert model.steps() == ["expand", "arrange", "recheck", "repair"]
    # 固定要找的几个方面告诉扩词那一步，不让它重复写。
    assert "开市客的护城河是什么" in model.text("expand")
    given = model.text("arrange")
    assert "今天是 20" in given and "方伟（2024-01-10 到 2024-01-10）" in given and "1｜" in given
    # 原文一字不差；开头那句错的数照原文改对了，标的是下面第几处。
    first, second = saved["stats"]["arranged"]["groups"]
    [cut] = first["cuts"]
    assert cut["text"] == COSTCO.split("\n\n")[0] and cut["key"] == "会员费一年收 46 亿美元"
    assert second["title"] == "对手学不来这个价钱" and second["cuts"][0]["text"] == RIVAL
    lead = saved["stats"]["arranged"]["lead"]
    assert lead == "会员费一年收 46 亿美元，几乎全是利润[1]。对手照这个价钱卖，卖一件亏一件[2]。"
    assert saved["stats"]["repair"] == {"found": 1, "changed": 1, "removed": []} and saved["stats"]["recheck"] == {}
    assert saved["checks"] == [] and saved["stats"]["form"] == "explain" and "work" not in saved["stats"]
    # 哪一步没有讲到，看单子就知道是资料里没有，还是漏了。
    assert saved["stats"]["steps"] == ["钱从哪里来：会员费", "什么会动摇它：没有"]
    assert {item["title"] for item in saved["citations"] if item["cited"]} == {"仓储店的账", "对手的账"}
    # 接口里是同样的内容排成 Markdown，页面照样摆。
    assert "## 对手学不来这个价钱\n\n> 照着开市客的价钱卖的对手" in saved["answer"]
    assert "<mark>会员费一年收 46 亿美元</mark>" in page and "怕的是自己先涨价" in page and "52 亿" not in page
    assert "开市客的商业模式" in history


def test_an_opening_sentence_that_stays_wrong_is_left_out(conn, settings, model):
    _store(conn, settings, "fangwei-mp", "costco", COSTCO, title="仓储店的账")
    _store(conn, settings, "latepost", "rival", RIVAL, title="对手的账", day=9)
    model.arrange = _two_groups("会员费一年收 52 亿美元[{账}]。对手照这个价钱卖，卖一件亏一件[{对手}]。")
    model.repair = LLMError("合成模型故障")
    with TestClient(create_app(settings)) as client:
        made = client.post("/api/v1/ask", json={**ASKED, "unlisted": True}).json()
        assert "讲懂开市客" not in client.get("/ask/past").text
    assert made["status"] == "done" and made["checks"] == []
    assert made["stats"]["arranged"]["lead"] == "对手照这个价钱卖，卖一件亏一件[2]。"
    [gone] = made["stats"]["repair"]["removed"]
    assert gone["sentence"].startswith("会员费一年收 52 亿美元") and "52" in gone["wrong"][0]


def test_the_last_look_changes_the_page_only_as_far_as_the_sources_go(conn, settings, model):
    _store(conn, settings, "fangwei-mp", "costco", COSTCO, title="仓储店的账")
    _store(conn, settings, "latepost", "rival", RIVAL, title="对手的账", day=9)
    model.arrange = _two_groups("会员费几乎全是利润[{账}]。对手照这个价钱卖，卖一件亏一件[{对手}]。")
    model.recheck = (
        '{"titles": {"1": "利润在会员费里"}, "drop": {"2": "没讲为什么"}, "lead": "会员费几乎全是利润[1]。"}'
    )
    with TestClient(create_app(settings)) as client:
        made = client.post("/api/v1/ask", json=ASKED).json()
        # 给它看的是读者会看到的一页，前后各带几句。
        told = model.text("recheck")
        assert "小标题 1：差价刚够开店，利润在会员费里" in told and "●" in told and "采购量是同行的几十倍" in told
        assert "读者问的是「讲懂开市客这门生意」" in model.system("recheck")
        [group] = made["stats"]["arranged"]["groups"]
        assert group["title"] == "利润在会员费里" and made["stats"]["arranged"]["lead"] == "会员费几乎全是利润[1]。"
        assert set(made["stats"]["recheck"]) == {"titles", "drop", "lead"}
        # 没交回来、格式不对的，照排好的交，原因记下来。
        for reply, why in ((LLMError("合成模型故障"), "模型没交回来"), ("都挺好", "交回来的格式不对")):
            model.recheck = reply
            kept = client.post("/api/v1/ask", json=ASKED).json()
            assert kept["stats"]["recheck"] == {"why": why} and len(kept["stats"]["arranged"]["groups"]) == 2
        # 额度用完、只交回半截的，换最低一档的思考再看一遍。
        model.calls.clear()
        replies = ['{"titles": {"1": "利润在会', '{"titles": {"1": "利润在会员费里"}}']
        model.recheck = lambda _text: replies.pop(0)
        again = client.post("/api/v1/ask", json=ASKED).json()
        first, second = [chosen.llm_effort for step, chosen in model.used if step == "recheck"][-2:]
        assert model.steps().count("recheck") == 2 and again["stats"]["recheck_again"] is True
        assert first == "high" and second == "low"
        assert again["stats"]["arranged"]["groups"][0]["title"] == "利润在会员费里"
        # 快答不看第二遍。
        model.calls.clear()
        fast = client.post("/api/v1/ask", json={**ASKED, "depth": "fast"}).json()
    assert fast["status"] == "done" and model.steps() == ["expand", "arrange"] and "recheck" not in fast["stats"]


def _long_library(conn, settings, monkeypatch):
    """六篇，每篇一段讲开市客，后面跟着一大段讲选址、没写公司名字的。"""
    for index in range(6):
        body = f"第 {index} 年。" + COSTCO.replace("3800", str(3800 + index)) * 3
        after = f"第 {index} 年的门店选址。" + f"选址要看停车场和周围的住户，第 {index} 条经验。" * 24
        _store(conn, settings, "fangwei-mp", f"costco-{index}", f"{body}\n\n{after}", day=index * 40)
    monkeypatch.setattr(ask_module, "BATCH_CHARS", 1500)
    monkeypatch.setattr(ask_module, "SINGLE_CALL_CHARS", 3000)
    monkeypatch.setattr(ask_module, "ARRANGE_CHARS", 4500)


def test_long_material_is_read_in_batches_and_the_best_passages_come_in_full(conn, settings, model, monkeypatch):
    _long_library(conn, settings, monkeypatch)
    failed: list[str] = []

    def read(text):
        if not failed or text == failed[0]:
            failed.append(text)
            raise LLMError("合成的一批失败")
        return f"[{arranging.numbers(text)[0]}] 会员费怎么撑起利润"

    model.read = read
    with TestClient(create_app(settings)) as client:
        made = client.post("/api/v1/ask", json=ASKED).json()
        page = client.get(f"/ask/{made['id']}").text
    assert made["status"] == "done", made
    assert "他问的是「讲懂开市客这门生意」" in model.system("read") and "钱从谁" in model.system("read")
    given = model.text("arrange")
    assert "（挑它是因为：会员费怎么撑起利润）" in given and "采购量是同行的几十倍" in given
    assert len(given) <= ask_module.ARRANGE_CHARS + 600  # 多出来的是句子的编号和题头
    # 再读一遍还是失败的才算没读到。
    assert len(made["stats"]["failed_batches"]) == 1 and made["stats"]["batches"] > 1
    assert set(made["stats"]["failed_batches"]) <= set(made["stats"]["read_again"]) and failed.count(failed[0]) == 2
    # 交过去的几条前后文补长了，存下来的出处也是补长以后的：核对原话、读者点「前后文」都找得到。
    picks = made["stats"]["picks"]
    assert arranging.numbers(given) == picks and 1 < len(picks) < len(made["citations"])
    assert any("门店选址" in item["after"] for item in made["citations"] if item["n"] in picks)
    # 哪一批没读到不交给模型，页面上写一句。
    assert "没读到" not in given and "部分原文读取失败" in page


def test_what_is_told_about_one_side_is_read_together(conn, settings, model, monkeypatch):
    """讲员工的几段散在三年里：一样一批地读，它们在同一批里比；向量服务停着的，照旧按日期分批。"""
    if embeddings.column_type(conn) is None:
        pytest.skip("测试库没有 pgvector")

    def embed(texts):
        # 都在讲这家公司，差得不远；讲员工的偏一个方向，别的偏另一个方向。
        sides = [(0.3, 0.0) if "员工" in text else (0.0, 0.3) for text in texts]
        return [[1.0, *side, *[0.0] * (embeddings.DIM - 3)] for side in sides]

    embeddings.use_embedder(embed)
    try:
        staffed = (2, 9, 17)
        for index in range(21):
            told = f"开市客第 {index} 年给员工涨了工资" if index in staffed else f"开市客第 {index} 年的会员费"
            _store(conn, settings, "fangwei-mp", f"costco-{index}", day=index * 40,
                   body=f"{told}。" + f"{told}，这是第 {index} 条经验。" * 6)
        embeddings.backfill(conn)
        monkeypatch.setattr(ask_module, "BATCH_CHARS", 900)
        monkeypatch.setattr(ask_module, "SINGLE_CALL_CHARS", 3000)
        with TestClient(create_app(settings)) as client:
            made = client.post("/api/v1/ask", json=ASKED).json()
            read = [(system, text) for step, system, text in model.calls if step == "read"]
            model.calls.clear()
            embeddings.use_embedder(None)
            by_date = client.post("/api/v1/ask", json=ASKED).json()
    finally:
        embeddings.use_embedder(None)
    [(system, text)] = [(system, text) for system, text in read if "员工涨了工资" in text]
    assert "最可能讲到「管理层和员工怎么做事，文化健不健康」" in system
    assert all(f"第 {index} 年给员工涨了工资" in text for index in staffed)
    # 每一样一批，一条资料只读一遍。
    numbers = [number for _system, text in read for number in arranging.numbers(text)]
    assert made["stats"]["batches"] == len(read) >= 7 and sorted(numbers) == [i["n"] for i in made["citations"]]
    read = [(system, arranging.numbers(text)) for step, system, text in model.calls if step == "read"]
    assert by_date["stats"]["batches"] == len(read) and not any("最可能讲到" in system for system, _numbers in read)
    assert sorted(number for _system, batch in read for number in batch) == [i["n"] for i in by_date["citations"]]
    assert all(batch == list(range(batch[0], batch[-1] + 1)) for _system, batch in read)


def test_trials_swap_prompts_and_continue_from_an_earlier_reading(conn, settings, model, monkeypatch):
    _long_library(conn, settings, monkeypatch)
    asked = {**ASKED, "unlisted": True}
    gated = replace(settings, site_owner_email="owner@example.com")
    pick, arrange, recheck = (
        f"{text.split('。')[0]}。换一种说法：{{title}}"
        for text in (ask_style.SIFT, ask_style.ARRANGE, ask_style.RECHECK)
    )
    with TestClient(create_app(settings)) as client:
        refused = client.post("/api/v1/ask", json={**asked, "trial": {"arrange": arrange}})
        assert refused.status_code == 400 and "站长邮箱" in refused.json()["error"]["message"]
    with TestClient(create_app(gated), headers={"X-Site-Owner": "owner@example.com"}) as client:
        first = client.post("/api/v1/ask", json={**asked, "trial": {"pick": pick}}).json()
        reads = [system for step, system, _text in model.calls if step == "read"]
        assert reads and set(reads) == {pick.format(title="讲懂开市客这门生意")}
        work = first["stats"]["work"]
        assert '"groups"' in work["reply"] and len(work["notes"]) == len(reads) and "今天是 20" in work["about"]

        # 接着排：不扩词、不找原文、不分批读；recheck 给空的，不从头看。
        model.calls.clear()
        trial = {"arrange": arrange, "recheck": "", "reuse": first["id"]}
        second = client.post("/api/v1/ask", json={**asked, "trial": trial}).json()
        assert model.steps() == ["arrange"] and model.calls[0][1] == arrange.format(title="讲懂开市客这门生意")
        assert second["stats"]["trial"] == trial and second["stats"]["picks"] == first["stats"]["picks"]
        assert [item["n"] for item in second["citations"]] == [item["n"] for item in first["citations"]]
        # 换一种看法：只有从头看的那一步用它。
        model.calls.clear()
        client.post("/api/v1/ask", json={**asked, "trial": {"recheck": recheck, "reuse": second["id"]}})
        assert model.steps() == ["arrange", "recheck"]
        assert model.system("recheck") == recheck.format(title="讲懂开市客这门生意")

        # 不是同一个题目、没留底的，当场拒绝，不悄悄从头再跑一遍。
        model.calls.clear()
        other = client.post("/api/v1/ask", json={
            **asked, "slots": {"company": "拼多多"}, "trial": {"reuse": first["id"]},
        })
        listed = client.post("/api/v1/ask", json={**asked, "unlisted": False, "trial": {"reuse": first["id"]}})
        assert other.status_code == listed.status_code == 400 and model.calls == []
        assert "讲懂开市客" not in client.get("/ask/past").text


def test_a_trial_can_arrange_with_another_model(conn, settings, model, monkeypatch):
    """排和从头看换成点名的那个，用量另记；分批读照旧用平常的。"""
    _long_library(conn, settings, monkeypatch)
    asked = {**ASKED, "unlisted": True, "trial": {"model": "deepseek-v4-pro"}}
    gated = replace(settings, site_owner_email="owner@example.com")
    with TestClient(create_app(gated), headers={"X-Site-Owner": "owner@example.com"}) as client:
        other = client.post("/api/v1/ask", json={**asked, "model": "grok"})
        assert other.status_code == 400 and "DeepSeek" in other.json()["error"]["message"] and model.calls == []
        stats = client.post("/api/v1/ask", json={**asked, "model": "deepseek"}).json()["stats"]
    named = {step: {used.llm_model for called, used in model.used if called == step} for step in model.steps()}
    assert named == {
        **dict.fromkeys(("expand", "read"), {""}), **dict.fromkeys(("arrange", "recheck"), {"deepseek-v4-pro"}),
    }
    assert stats["trial"]["model"] == "deepseek-v4-pro" and stats["writer_usage"] == {"calls": 2}
    assert stats["usage"]["calls"] == model.steps().count("read")


def test_free_questions_are_arranged_the_same_way(conn, settings, model):
    article = _store(conn, settings, "fangwei-mp", "costco", COSTCO, title="仓储店的账")
    _store(conn, settings, "latepost", "other", "开市客的会员费一年比一年多。" * 5, day=3)
    question = "开市客的会员费为什么这么赚钱？"
    free = {"form": "free", "slots": {"question": question}, "wait": True}
    with TestClient(create_app(settings)) as client:
        made = client.post("/api/v1/ask", json=free).json()
        one = client.post("/api/v1/ask", json={**free, "article": article}).json()
    assert made["question"] == question and made["status"] == "done" and made["stats"]["form"] == "free"
    assert f"他问的是「{question}」" in model.system("arrange")
    assert {item["article_id"] for item in one["citations"]} == {article}


def test_nothing_in_the_library_is_said_plainly(conn, settings, model):
    """找到的原文读过一遍，没有一条讲到问的这件事。"""
    _store(conn, settings, "fangwei-mp", "costco", COSTCO)
    model.arrange = arranging.page()
    with TestClient(create_app(settings)) as client:
        made = client.post("/api/v1/ask", json=ASKED).json()
        page = client.get(f"/ask/{made['id']}").text
    assert made["status"] == "done" and made["answer"] == ask_module.NOTHING and model.steps()[-1] == "arrange"
    assert made["stats"]["arranged"] == {"lead": "", "groups": []} and not any(c["cited"] for c in made["citations"])
    assert '<li class="said"' in page


def test_context_grows_outwards_in_order_of_importance(conn, settings):
    parts = [f"第 {n} 段讲开市客的第 {n} 件事，" + f"细节{n}。" * 150 for n in range(7)]
    article = _store(conn, settings, "fangwei-mp", "long", "\n\n".join(parts))
    blocks = {row["ord"]: row["body"] for row in conn.execute(
        "SELECT ord, body FROM article_chunks WHERE article_id = %s ORDER BY ord", (article,)
    ).fetchall()}
    assert len(blocks) >= 6

    def item(ord_):
        return {"article_id": article, "ord": ord_, "text": blocks[ord_], "before": "旧的", "after": "旧的"}

    size = max(map(len, blocks.values()))
    # 地方够：先每条紧挨着的各一块，再往外一块；一块只给一次，挑中的那几块自己不重复给。
    first, second = item(1), item(5)
    ask_gather.widen(conn, _sources(settings), [first, second], size * 10)
    assert first["before"] == blocks[0] and first["after"] == f"{blocks[2]}\n{blocks[3]}"
    assert second["before"] == blocks[4] and second["after"].startswith(blocks[6])
    # 只够两块：排在前面的先补；放不下的去掉旧的前后文，不超字数。
    first, second = item(1), item(5)
    ask_gather.widen(conn, _sources(settings), [first, second], len(blocks[0]) + len(blocks[2]))
    assert (first["before"], first["after"]) == (blocks[0], blocks[2])
    assert (second["before"], second["after"]) == ("", "")


def test_recent_articles_get_their_own_places(conn, settings):
    today = datetime.now(SHANGHAI)
    for index in range(30):
        _store(conn, settings, "fangwei-mp", f"old-{index}", day=index,
               body=f"数据中心的投资第 {index} 次估算。" + f"数据中心投资回报的第 {index} 条理由，投资要看回报。" * 6)
    fresh = _store(conn, settings, "fangwei-mp", "fresh", day=(today - START).days - 20,
                   body="数据中心现在的钱花得值不值，要看客户签的合同。别的事情这里不谈。" * 2)
    form = ask_forms.clean("debate", {"topic": "数据中心的投资"})
    sources, scope = _sources(settings), _scope(settings)
    found = ask_gather.gather(conn, form, scope, sources, purpose="deep")
    assert fresh in [passage.article_id for passage in found.passages[:3]]
    # 读者自己选了日期的，新近从选的最后一天往前算；本来就只看新近的，不多找一遍。
    until = replace(scope, date_to=(START + timedelta(days=20)).date())
    found = ask_gather.gather(conn, form, until, sources, purpose="deep")
    assert found.passages and fresh not in {passage.article_id for passage in found.passages}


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
    assert "一共 9 篇" in model.text("arrange") and "《第 8 次谈拼多多》" in model.text("arrange")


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


def test_explaining_a_company_reads_only_what_names_it(conn, settings):
    """讲别家生意的段落也在讲怎么赚钱、管理层，按意思去找时总有一批挤进来，占着要读的份量。"""
    if embeddings.column_type(conn) is None:
        pytest.skip("测试库没有 pgvector")
    # 每段的意思都一样近：只剩写没写到这家公司来分。
    embeddings.use_embedder(lambda texts: [[1.0] + [0.0] * (embeddings.DIM - 1) for _text in texts])
    try:
        for index in range(8):
            _store(conn, settings, "fangwei-mp", f"other-{index}", day=index,
                   body=f"做生意第 {index} 条：商业模式怎么赚钱，管理层和企业文化最要紧。" * 4)
        named = _store(conn, settings, "latepost", "named", day=50, title="两家超市",
                       body="沃尔玛靠门店赚钱，商业模式是薄利多销，一年收入 6500 亿美元。" * 3)
        titled = _store(conn, settings, "latepost", "titled", day=60, title="沃尔玛的账",
                        body="这家公司把门店开到镇上，靠薄利多销赚钱，管理层从来不坐头等舱。" * 3)
        embeddings.backfill(conn)
        form = ask_forms.clean("explain", {"company": "沃尔玛"})
        for purpose in ("display", "deep"):
            found = ask_gather.gather(conn, form, _scope(settings), _sources(settings), purpose=purpose)
            assert {passage.article_id for passage in found.passages} == {named, titled}, purpose
    finally:
        embeddings.use_embedder(None)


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
        assert made["stats"]["llm"]["depth"] == "fast" and model.steps() == ["note"]
        assert "选中的那句出自《平台和自营》，方伟，2024-02-09" in model.text("note")
        # 摆回文章页上那一句旁边。
        assert f'data-id="{made["id"]}" data-kind="before"' in client.get(f"/articles/{home}").text
        # 别处一段都没找到的，直接说没谈过，不登记、不调模型。
        model.calls.clear()
        nobody = client.post("/api/v1/ask", json={
            "form": "against", "slots": {"line": "仓库"}, "article": home, "source": "fangwei-mp",
        }).json()
        assert nobody["id"] is None and nobody["error"] == "库里别的作者没有谈过这件事。" and not model.calls
        # 读到一半问一句：只看这一篇，模型知道正读到哪一段；题目就是问的那句。
        model.calls.clear()
        made = client.post("/api/v1/ask", json={
            "form": "here", "slots": {"question": "这是为什么？", "beside": line[:20]}, "article": home, "wait": True,
        }).json()
        assert made["question"] == "这是为什么？" and made["stats"]["llm"]["depth"] == "fast"
        assert {item["article_id"] for item in made["citations"]} == {home}
        told = model.text("note")
        assert "问的是《平台和自营》" in told and f"问的时候正读到这一段：「{line[:20]}」" in told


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
    assert free["citations"] and "方伟（2024-01-10 到 2024-01-10）" in free["about"]
    assert model.calls == [] and conn.execute("SELECT count(*) AS n FROM llm_answers").fetchone()["n"] == 0


@pytest.mark.parametrize(("question", "form"), [
    ("讲懂开市客这门生意", {"id": "explain", "slots": {"company": "开市客"}}),
    ("2024-01-10 讲了什么", {"id": "day", "slots": {"day": "2024 年 1 月 10 日"}}),
    ("开市客的毛利率怎么这么低", {"id": "free", "slots": {"question": "开市客的毛利率怎么这么低"}}),
    # 只是写得像：没有这位作者，照普通问题答。
    ("王小明对毛利率的观点变化", {"id": "free", "slots": {"question": "王小明对毛利率的观点变化"}}),
])
def test_a_plain_question_from_the_api_or_a_tool_is_arranged_the_same_way(conn, settings, model, question, form):
    _store(conn, settings, "fangwei-mp", "costco", COSTCO)
    call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "ask_library", "arguments": {"question": question}}}
    with TestClient(create_app(settings)) as client:
        asked = client.post("/api/v1/ask", json={"question": question}).json()
        steps = model.steps()
        tool = client.post("/api/mcp", json=call).json()["result"]["structuredContent"]
    assert asked["scope"]["form"] == tool["scope"]["form"] == form and asked["question"] == ask_forms.title(form)
    assert steps[-2:] == ["arrange", "recheck"]


def test_ai_callers_are_told_the_ready_made_questions(conn, settings):
    with TestClient(create_app(settings)) as client:
        told = client.get("/llms.txt").text
        listed = client.post("/api/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).json()
    tool = next(tool for tool in listed["result"]["tools"] if tool["name"] == "ask_library")
    for form_id in ask_forms.SPOKEN:
        assert ask_forms.sentence(form_id) in told and ask_forms.sentence(form_id) in tool["description"]
    assert "「讲懂〔公司〕这门生意」" in told and "form 是 compare，slots 要填 a、b" in told


@pytest.mark.parametrize(("body", "said"), [
    ({"form": "nope", "slots": {}}, "没有这种问法"),
    ({"form": "explain", "slots": {}}, "请填写公司"),
    ({"form": "line", "slots": {"line": "一句话"}}, "带上 article"),
    ({"form": "explain", "slots": {"company": "开市客"}, "article": 1}, "不能限定在一篇文章内"),
    ({"form": "change", "slots": {"author": "王小明", "company": "开市客"}}, "可选作者"),
])
def test_requests_that_do_not_fit_the_form_are_refused(conn, settings, model, body, said):
    with TestClient(create_app(settings)) as client:
        refused = client.post("/api/v1/ask", json=body)
    assert refused.status_code == 400 and said in refused.json()["error"]["message"]
    assert model.calls == []


def test_retry_keeps_the_form(conn, settings, model):
    _store(conn, settings, "fangwei-mp", "costco", COSTCO)
    good, model.arrange = model.arrange, LLMError("DeepSeek 余额不足")
    with TestClient(create_app(settings)) as client:
        made = client.post("/api/v1/ask", json={"form": "explain", "slots": {"company": "开市客"}}).json()
        failed = client.get(f"/api/v1/answers/{made['id']}").json()
        assert failed["status"] == "error" and failed["error"] == "DeepSeek 余额不足"
        model.arrange = good
        client.post(f"/ask/{made['id']}/retry", follow_redirects=False)
        saved = client.get(f"/api/v1/answers/{made['id']}").json()
    assert saved["status"] == "done" and saved["stats"]["form"] == "explain" and saved["stats"]["arranged"]["groups"]
