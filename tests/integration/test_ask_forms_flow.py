"""问库的几种现成问法：真实数据库、合成资料、假模型。找哪些原文、怎么交给模型、写完怎么核对和改。"""

import re
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from researchlib import ask as ask_module
from researchlib import ask_forms, ask_gather, ask_quotes, ask_style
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
    """按系统提示分得出是哪一步：扩词、分批读、列提纲、写、请读者读、从头改、拿原文对一遍、改核不过的几句。
    每一步的回话可以换。"""

    ASKED = {"请读：": "reader", "稿子：": "edit", "文章：": "verify"}

    def __init__(self):
        self.calls: list[tuple[str, str, str]] = []
        self.named: list[tuple[str, str]] = []  # 每一步点名用哪个模型，没点名是空的
        self.draft = "写好了[1]。"
        self.plan: str | Exception = ""
        self.fixes: str | Exception = "{}"
        self.pick = lambda text: f"该读的\n[{re.search(r'^\[(\d+)\]', text, re.M)[1]}] 一年的账"
        # 没读过资料的读者，不另给就是都读得懂；拿原文对一遍的，不另给就是都对得上。
        # 要看了交过去的字再回话的，给一个函数。
        self.stuck: str | Exception | Callable[[str], str] = "{}"
        self.verdict: str | Exception | Callable[[str], str] = "{}"
        # 不另给就照初稿原样交回。
        self.edit = lambda text: re.search(r"稿子：\n\n(.*?)\n\n\n", text, re.S)[1]

    def __call__(self, settings, messages, *, usage=None, **_kwargs):
        system, text = messages[0]["content"], messages[1]["content"]
        step = {ask_module.EXPAND_PROMPT: "expand", ask_quotes.REPAIR: "repair"}.get(system)
        if step is None:
            step = "read" if "该读的" in system else self.ASKED.get(text[:3], "write")
            step = "plan" if "列提纲" in system[:20] else step
        self.calls.append((step, system, text))
        self.named.append((step, settings.llm_model))
        if usage is not None:
            usage["calls"] = usage.get("calls", 0) + 1
        if step == "expand":
            return '{"要点": ["仓储店一共卖多少种商品"]}', "synthetic"
        if step == "read":
            return self.pick(text), "synthetic"
        if step == "edit":
            return self.edit(text), "synthetic"
        if step in ("plan", "reader", "verify", "repair"):
            reply = {
                "plan": self.plan, "reader": self.stuck, "verify": self.verdict, "repair": self.fixes,
            }[step]
            if isinstance(reply, Exception):
                raise reply
            return reply(text) if callable(reply) else reply, "synthetic"
        return self.draft(text) if callable(self.draft) else self.draft, "synthetic"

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
    assert model.steps() == ["expand", "write", "reader", "edit", "verify", "repair"]
    # 固定要找的几个方面告诉扩词那一步，不让它重复写。
    assert "开市客的护城河是什么" in model.text("expand")
    assert "今天是 20" in model.text("write") and "方伟（2024-01-10 到 2024-01-10）" in model.text("write")
    # 原话换成库里的原字，错的数改对了，核对的结果记在 stats。
    assert "[1「开市客的毛利率只有 11%，运营费用率 9%」]" in saved["answer"]
    assert "3800 种" in saved["answer"] and "5200" not in saved["answer"]
    assert saved["checks"] == [] and saved["stats"]["form"] == "explain"
    assert saved["stats"]["quotes"]["kept"] == 1
    assert saved["stats"]["repair"] == {"found": 1, "changed": 1, "left": []}
    assert saved["stats"]["verify"] == {"sentences": 2, "parts": 1, "found": 0, "changed": [], "cleared": []}
    assert saved["stats"]["reader"] == {"stuck": []}
    # 底稿只有试写的留。
    assert saved["stats"]["edit"]["used"] is True and "work" not in saved["stats"]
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


def test_the_finished_article_is_checked_sentence_by_sentence_against_its_passages(conn, settings, model):
    body = COSTCO + "\n\n仓储店对大卖场的冲击，比对便利店大得多。"
    _store(conn, settings, "fangwei-mp", "costco", body, title="仓储店的账")
    model.draft = (
        "毛利率 11%，会员费一年 46 亿美元[1]。仓储店的冲击比便利店大[1]。一家店放 5200 种商品[1]。"
        "\n\n## 接着问\n- 会员费还能涨多少"
    )
    model.verdict = (
        '{"2": {"错": "资料比的是大卖场和便利店", "改": "仓储店对大卖场的冲击比对便利店大[1]。"},'
        ' "3": {"错": "资料是 3800 种", "改": "一家店放 3800 种商品[1]。"},'
        ' "1": {"错": "", "改": "毛利率 11%，会员费一年 460 亿美元[1]。"}}'
    )
    asked = {"form": "explain", "slots": {"company": "开市客"}, "wait": True}
    with TestClient(create_app(settings)) as client:
        made = client.post("/api/v1/ask", json=asked).json()
        # 给它的是编了号的整篇、规则查到的毛病和引到的原文，连着写那条资料的日期。
        told = model.text("verify")
        assert "<2> 仓储店的冲击比便利店大[1]。" in told and "比对便利店大得多" in told and "2024-01-10" in told
        assert "<3> 一家店放 5200 种商品[1]。（程序查到：数字 5200 在标的出处里找不到）" in told
        assert "<4>" not in told and "题目是「讲懂开市客这门生意」" in model.calls[-1][1]
        # 改对的两句放回去；改出一个资料里没有的数，不用。规则挑出来的它已经改好，不再另问一次。
        assert model.steps() == ["expand", "write", "reader", "edit", "verify"]
        assert made["answer"].startswith(
            "毛利率 11%，会员费一年 46 亿美元[1]。仓储店对大卖场的冲击比对便利店大[1]。一家店放 3800 种商品[1]。"
        )
        checked = made["stats"]["verify"]
        assert (checked["sentences"], checked["found"]) == (3, 3)
        assert [item["why"] for item in checked["changed"]] == ["资料比的是大卖场和便利店", "资料是 3800 种"]
        assert made["checks"] == [] and made["stats"]["repair"]["found"] == 1
        assert checked["cleared"] == []
        # 规则挑出来的，它对着资料说对得上：不改，不再问一次，也不列给读者。没挑出来的说了不算。
        model.verdict = '{"3": {"对得上": "[1] 写的是几十倍，差不多"}, "1": {"对得上": "[1] 写着"}}'
        model.calls.clear()
        fine = client.post("/api/v1/ask", json=asked).json()
        assert model.steps()[-1] == "verify" and "一家店放 5200 种商品[1]。" in fine["answer"]
        assert fine["stats"]["verify"]["cleared"] == [{
            "sentence": "一家店放 5200 种商品[1]。", "doubt": ["数字 5200 在标的出处里找不到"],
            "why": "[1] 写的是几十倍，差不多",
        }]
        assert fine["checks"] == [] and fine["stats"]["repair"] == {"found": 1, "changed": 0, "left": []}
        # 没交回来、格式不对的，照旧只按规则核对和改。
        model.fixes = '{"1": "一家店放 3800 种商品[1]。"}'
        for reply, why in ((LLMError("合成模型故障"), "模型没交回来"), ("都对得上", "交回来的格式不对")):
            model.verdict = reply
            model.calls.clear()
            kept = client.post("/api/v1/ask", json=asked).json()
            assert model.steps()[-2:] == ["verify", "repair"] and kept["stats"]["verify"] == {"why": why}
            assert "仓储店的冲击比便利店大[1]。一家店放 3800 种商品[1]。" in kept["answer"]
        # 一处出处都没标，没有东西可对，不问它：没见着资料，它会把整篇当成没有根据的删掉。
        model.draft, model.verdict = "会员费是利润的大头。", '{"1": ""}'
        model.calls.clear()
        bare = client.post("/api/v1/ask", json=asked).json()
        assert "verify" not in model.steps() and bare["answer"].startswith("会员费是利润的大头。")
        assert bare["stats"]["verify"]["parts"] == 0


def test_a_claim_with_the_wrong_citation_is_checked_against_the_passage_that_has_it(conn, settings, model):
    _store(conn, settings, "fangwei-mp", "costco", COSTCO, title="仓储店的账")
    chicken = "开市客的烤鸡一直卖 4.99 美元，亏本也不涨价，为的是让会员每个星期都来一趟。"
    _store(conn, settings, "fangwei-mp", "chicken", chicken, title="烤鸡的账")
    homes: dict[str, str] = {}

    def draft(text):
        homes.update((title, n) for n, title in re.findall(r"^\[(\d+)\] 《(.+?)》", text, re.M))
        return f"烤鸡亏本也不涨价，会员每个星期都来一趟[{homes['仓储店的账']}]。\n\n## 接着问\n- 会员费还能涨多少"

    def look(text):
        wrong, right = homes["仓储店的账"], homes["烤鸡的账"]
        assert f"都来一趟[{wrong}]。（也看第 {right} 条）" in text and f"[{right}] 《烤鸡的账》" in text
        return f'{{"1": {{"错": "写着这件事的是另一条", "改": "烤鸡亏本也不涨价，会员每个星期都来一趟[{right}]。"}}}}'

    model.draft, model.verdict = draft, look
    with TestClient(create_app(settings)) as client:
        made = client.post(
            "/api/v1/ask", json={"form": "explain", "slots": {"company": "开市客"}, "wait": True},
        ).json()
    assert made["answer"].startswith(f"烤鸡亏本也不涨价，会员每个星期都来一趟[{homes['烤鸡的账']}]。"), made
    assert [item["why"] for item in made["stats"]["verify"]["changed"]] == ["写着这件事的是另一条"]


def test_an_article_citing_a_lot_is_checked_in_parts_against_all_of_it(conn, settings, model, monkeypatch):
    _store(conn, settings, "fangwei-mp", "costco", COSTCO, title="仓储店的账")
    _store(conn, settings, "fangwei-mp", "chicken", "开市客的烤鸡一直卖 4.99 美元，亏本也不涨价。", title="烤鸡的账")
    monkeypatch.setattr(ask_module, "VERIFY_CHARS", 1)
    told: list[str] = []

    def draft(text):
        homes = {title: n for n, title in re.findall(r"^\[(\d+)\] 《(.+?)》", text, re.M)}
        return f"毛利率 11%[{homes['仓储店的账']}]。会员费是利润。\n\n烤鸡卖 5.99 美元[{homes['烤鸡的账']}]。"

    def look(text):
        told.append(text)
        if "这次只对第 1 到 2 句" in text:
            raise LLMError("合成的一份失败")
        # 别人那一份里的句子，改了也不用。
        fixed = "烤鸡卖 4.99 美元，亏本也不涨[1][2]。"
        return f'{{"1": {{"错": "多管的", "改": ""}}, "3": {{"错": "资料是 4.99", "改": "{fixed}"}}}}'

    model.draft, model.verdict = draft, look
    with TestClient(create_app(settings)) as client:
        made = client.post(
            "/api/v1/ask", json={"form": "explain", "slots": {"company": "开市客"}, "wait": True},
        ).json()
    assert model.steps()[-2:] == ["verify", "verify"] and len(told) == 2
    # 每一份都看得到整篇，资料只附自己那几句引到的。
    first, second = sorted(told, key=lambda text: "这次只对第 3 到 3 句" in text)
    assert all("<1> 毛利率 11%" in text and "<3> 烤鸡卖 5.99 美元" in text for text in told)
    assert "《仓储店的账》" in first and "《烤鸡的账》" not in first
    assert "《烤鸡的账》" in second and "《仓储店的账》" not in second
    assert made["answer"].startswith("毛利率 11%") and "烤鸡卖 4.99 美元，亏本也不涨" in made["answer"], made
    checked = made["stats"]["verify"]
    assert (checked["parts"], checked["found"], len(checked["changed"])) == (2, 1, 1)
    assert checked["missed"] == [{"from": 1, "to": 2, "why": "模型没交回来"}]


def test_where_a_newcomer_gets_stuck_goes_to_the_editor_with_passages_that_may_explain_it(conn, settings, model):
    _store(conn, settings, "fangwei-mp", "costco", COSTCO, title="仓储店的账")
    rival = "对手的进货价比开市客高出三个点还多，照着开市客的价钱卖，卖一件亏一件。"
    _store(conn, settings, "fangwei-mp", "rival", rival, title="对手的账")

    def draft(text):
        home = re.search(r"^\[(\d+)\] 《仓储店的账》", text, re.M)[1]
        return (
            f"开市客毛利率 11%，费用率 9%[{home}]。对手的进货价就不止开市客这点净利[{home}]。"
            "\n\n## 接着问\n- 会员费还能涨多少"
        )

    model.draft = draft
    model.stuck = '好的\n{"2": "对手的进货价和开市客的净利怎么放在一起比？照开市客的价钱卖会怎样？", "7": "没有这一句"}'
    seen: list[str] = []

    def edit(text):
        seen.append(text)
        other = re.search(r"^\[(\d+)\] 《对手的账》", text, re.M)[1]
        return f"开市客只剩两个点，对手的进货价高出三个点还多，照这个价钱卖，卖一件亏一件[{other}]。"

    model.edit = edit
    asked = {"form": "explain", "slots": {"company": "开市客"}, "wait": True}
    with TestClient(create_app(settings)) as client:
        made = client.post("/api/v1/ask", json=asked).json()
        # 读者只看得到文章：没有出处，没有资料，也没有「接着问」。
        read = model.text("reader")
        assert read == "请读：\n\n<1> 开市客毛利率 11%，费用率 9%。 <2> 对手的进货价就不止开市客这点净利。"
        # 改稿的人看得到卡在哪里，和初稿没引、可能讲清楚了这件事的那条。
        assert (
            "读者卡住的地方：\n\n- 「对手的进货价就不止开市客这点净利。」：对手的进货价和开市客的净利怎么放在一起比？"
        ) in seen[0]
        assert "卖一件亏一件" in seen[0] and "运营费用率 9%" in seen[0]
        assert made["answer"].startswith("开市客只剩两个点，对手的进货价高出三个点还多") and made["checks"] == []
        assert made["stats"]["reader"] == {"stuck": [{
            "sentence": "对手的进货价就不止开市客这点净利。",
            "why": "对手的进货价和开市客的净利怎么放在一起比？照开市客的价钱卖会怎样？",
        }]}
        # 没读成、格式不对的，照样改。
        model.edit = Model().edit
        for reply, why in ((LLMError("合成模型故障"), "模型没交回来"), ("都读得懂", "交回来的格式不对")):
            model.stuck = reply
            model.calls.clear()
            kept = client.post("/api/v1/ask", json=asked).json()
            assert model.steps()[-3:] == ["reader", "edit", "verify"] and kept["stats"]["reader"] == {"why": why}
            assert "读者卡住的地方" not in model.text("edit") and kept["stats"]["edit"]["used"] is True


def test_paragraphs_the_program_counts_go_to_the_editor_even_when_nothing_is_hard_to_read(conn, settings, model):
    _store(conn, settings, "fangwei-mp", "costco", COSTCO, title="仓储店的账")
    piled = "开市客的毛利率 11%，费用率 9%，" + "，".join(f"第 {n} 家店放 3800 种商品" for n in range(1, 6)) + "[1]。"
    kept = "每种商品的采购量是同行的几十倍，供应商愿意给最低价，省下来的钱留在货价里，会员第二年还来交费[1]。" * 2
    model.draft = f"{kept}\n\n## 商品\n\n{piled}"
    seen: list[str] = []

    def edit(text):
        seen.append(text)
        return model.draft.replace(piled, "开市客一家店只放 3800 种商品[1]。")

    model.edit = edit
    with TestClient(create_app(settings)) as client:
        made = client.post(
            "/api/v1/ask", json={"form": "explain", "slots": {"company": "开市客"}, "wait": True},
        ).json()
    assert "\n\n- 「开市客的毛利率 11%，费用率 9%" in seen[0] and "」：有 12 个数\n\n\n稿子引到的资料：" in seen[0]
    assert "读者卡住的地方" not in seen[0] and "一句一件事的几段" not in seen[0]
    kept = made["stats"]["edit"]
    assert kept["crowded"] == [1, 0] and kept["scattered"] == kept["repeated"] == kept["taxed"] == [0, 0]
    assert kept["used"] is True
    assert made["answer"].endswith("开市客一家店只放 3800 种商品[1]。")


def test_a_paragraph_the_editor_split_into_lines_is_put_back_together(conn, settings, model):
    _store(conn, settings, "fangwei-mp", "costco", COSTCO, title="仓储店的账")
    kept = "每种商品的采购量是同行的几十倍，供应商愿意给最低价，省下来的钱留在货价里，会员第二年还来交费[1]。" * 2
    said = ["开市客毛利率 11%[1]。", "费用率 9%[1]。", "会员费一年 46 亿美元，几乎全是利润[1]。"]
    model.draft = f"{kept}\n\n## 商品\n\n{''.join(said)}"
    model.edit = lambda _text: "\n\n".join([kept, "## 商品", *said])
    with TestClient(create_app(settings)) as client:
        made = client.post(
            "/api/v1/ask", json={"form": "explain", "slots": {"company": "开市客"}, "wait": True},
        ).json()
    assert made["answer"] == model.draft and made["stats"]["edit"]["used"] is True
    assert "mended" not in made["stats"]["edit"]


def _long_library(conn, settings, monkeypatch):
    """六篇，每篇一段讲开市客，后面跟着一大段讲选址、没写公司名字的。"""
    for index in range(6):
        body = f"第 {index} 年。" + COSTCO.replace("3800", str(3800 + index)) * 3
        after = f"第 {index} 年的门店选址。" + f"选址要看停车场和周围的住户，第 {index} 条经验。" * 24
        _store(conn, settings, "fangwei-mp", f"costco-{index}", f"{body}\n\n{after}", day=index * 40)
    monkeypatch.setattr(ask_module, "BATCH_CHARS", 1500)
    monkeypatch.setattr(ask_module, "SINGLE_CALL_CHARS", 3000)
    monkeypatch.setattr(ask_module, "WRITE_CHARS", 3000)


def test_long_material_is_read_in_batches_and_the_best_passages_come_in_full(conn, settings, model, monkeypatch):
    _long_library(conn, settings, monkeypatch)
    failed: list[str] = []

    def pick(text):
        if not failed:
            failed.append(text)
            raise LLMError("合成的一批失败")
        numbers = re.findall(r"^\[(\d+)\]", text, re.M)
        return (
            f"该读的\n[{numbers[0]}] 会员费怎么撑起利润\n用得上的事实\n- 方伟，2024 年：一家店的商品数[{numbers[-1]}]"
        )

    model.pick = pick
    model.draft = "会员费几乎全是利润[2]。"
    with TestClient(create_app(settings)) as client:
        made = client.post(
            "/api/v1/ask", json={"form": "explain", "slots": {"company": "开市客"}, "wait": True},
        ).json()
    assert made["status"] == "done", made
    systems = {step: system for step, system, _text in model.calls}
    assert systems["read"].startswith("你在读一批资料") and "题目是「讲懂开市客这门生意」" in systems["read"]
    assert "客人为什么来，为什么一直留下" in systems["read"]
    written = model.text("write")
    assert "已经挑过一遍" in written and "采购量是同行的几十倍" in written
    assert "（它讲清楚了：会员费怎么撑起利润）" in written and "一家店的商品数" in written
    assert len(written) <= 3000 and len(made["stats"]["failed_batches"]) == 1
    # 整段给的几条，前后文补长了，存下来的出处也是补长以后的：核对原话时找得到。
    picks = made["stats"]["picks"]
    given = [item for item in made["citations"] if item["n"] in picks["given"]]
    assert given and any("门店选址" in item["after"] for item in given)
    # 哪一批没读到只记在 stats，不叫模型写进文章。
    assert "读取失败" not in written


def test_the_draft_is_edited_against_the_passages_it_cites(conn, settings, model):
    _store(conn, settings, "fangwei-mp", "costco", COSTCO)
    model.draft = (
        "# 讲懂开市客这门生意\n\n毛利率 11%，费用率 9%，会员费 46 亿美元[1]。\n\n## 商品\n一家店放 3800 种商品[1]。"
        "\n\n## 接着问\n- 会员费还能涨多少"
    )
    seen = []

    def edit(text):
        seen.append(text)
        return ("毛利率 11%，扣掉费用几乎不剩，利润靠的是会员费[1]。\n\n## 商品\n一家店只放 3800 种商品，"
                "每种都买得多，进价就低[1]。")

    model.edit = edit
    asked = {"form": "explain", "slots": {"company": "开市客"}, "wait": True}
    with TestClient(create_app(settings)) as client:
        made = client.post("/api/v1/ask", json=asked).json()
        # 重写的题目去掉了；改的时候丢了「接着问」，照初稿补回来。
        assert made["answer"].startswith("毛利率 11%，扣掉费用几乎不剩")
        assert made["answer"].endswith("\n\n## 接着问\n- 会员费还能涨多少")
        assert made["stats"]["edit"]["used"] is True
        assert "稿子引到的资料" in seen[0] and "运营费用率 9%" in seen[0] and "# 讲懂" not in seen[0]
        # 改坏了的、没改成的，照初稿交。
        for reply in ("太短", LLMError("合成模型故障")):
            def broken(_text, reply=reply):
                if isinstance(reply, Exception):
                    raise reply
                return reply

            model.edit = broken
            kept = client.post("/api/v1/ask", json=asked).json()
            assert kept["answer"].startswith("毛利率 11%，费用率 9%") and kept["stats"]["edit"]["used"] is False
        # 快答不改第二遍。
        model.calls.clear()
        fast = client.post("/api/v1/ask", json={**asked, "depth": "fast"}).json()
    assert fast["status"] == "done" and model.steps() == ["expand", "write"]


def test_trials_swap_prompts_and_continue_from_an_earlier_reading(conn, settings, model, monkeypatch):
    _long_library(conn, settings, monkeypatch)
    model.draft = "会员费几乎全是利润[1]。"
    asked = {"form": "explain", "slots": {"company": "开市客"}, "unlisted": True, "wait": True}
    gated = replace(settings, site_owner_email="owner@example.com")
    with TestClient(create_app(settings)) as client:
        refused = client.post("/api/v1/ask", json={**asked, "trial": {"write": "换一种写法"}})
        assert refused.status_code == 400 and "站长邮箱" in refused.json()["error"]["message"]
    with TestClient(create_app(gated), headers={"X-Site-Owner": "owner@example.com"}) as client:
        first = client.post("/api/v1/ask", json={**asked, "trial": {"pick": "挑「该读的」：{title}"}}).json()
        reads = [system for step, system, _text in model.calls if step == "read"]
        assert reads and set(reads) == {"挑「该读的」：讲懂开市客这门生意"}
        work = first["stats"]["work"]
        assert work["draft"] == model.draft and len(work["notes"]) == len(reads) and "今天是 20" in work["about"]

        # 接着写：不扩词、不找原文、不分批读；plan、edit、verify 给空的，不列提纲、写完不改、不拿原文对。
        model.calls.clear()
        model.draft = "第二稿[1]。"
        trial = {"write": "换一种写法", "plan": "", "edit": "", "verify": "", "reuse": first["id"]}
        second = client.post("/api/v1/ask", json={**asked, "trial": trial}).json()
        assert model.steps() == ["write"] and model.calls[0][1] == "换一种写法"
        assert second["answer"] == "第二稿[1]。" and second["stats"]["trial"] == trial
        assert [item["n"] for item in second["citations"]] == [item["n"] for item in first["citations"]]

        # 连初稿也用上次的，只试写完以后的三步；reader 给空的，不请读者读。
        after = {"reader": "换一种读法", "edit": "换一种改法", "verify": "换一种核法"}
        for skipped in ((), ("reader",)):
            model.calls.clear()
            told = {step: "" if step in skipped else f"{text}：{{title}}" for step, text in after.items()}
            third = client.post(
                "/api/v1/ask", json={**asked, "trial": {**told, "reuse": second["id"], "draft": True}},
            ).json()
            assert [(step, system) for step, system, _text in model.calls] == [
                (step, f"{text}：讲懂开市客这门生意") for step, text in after.items() if step not in skipped
            ]
            assert third["answer"] == "第二稿[1]。" and third["model"] == "synthetic"

        # 不是同一个题目、没留底的，当场拒绝，不悄悄从头再跑一遍。
        model.calls.clear()
        other = client.post("/api/v1/ask", json={
            **asked, "slots": {"company": "拼多多"}, "trial": {"reuse": first["id"]},
        })
        listed = client.post("/api/v1/ask", json={**asked, "unlisted": False, "trial": {"reuse": first["id"]}})
        assert other.status_code == listed.status_code == 400 and model.calls == []
        assert "讲懂开市客" not in client.get("/ask").text


def test_a_trial_can_plan_before_writing(conn, settings, model, monkeypatch):
    """动笔以前先列提纲：写的人只拿到提纲和它用到的几条。没列成的照原来的材料写。"""
    _long_library(conn, settings, monkeypatch)
    monkeypatch.setattr(ask_module, "PLAN_LEAST", 2)
    asked = {
        "form": "explain", "slots": {"company": "开市客"}, "unlisted": True, "wait": True,
        "trial": {"plan": "列提纲：{title}\n{layout}", "sections": False, "reader": "", "edit": "", "verify": ""},
    }
    gated = replace(settings, site_owner_email="owner@example.com")

    def given() -> list[int]:
        return [int(number) for number in re.findall(r"^\[(\d+)\] 《", model.text("write"), re.M)]

    with TestClient(create_app(gated), headers={"X-Site-Owner": "owner@example.com"}) as client:
        model.plan = "主线：靠会员费\n## 会员费\n- 一年收 46 亿美元【2】；几乎全是利润[4]"
        made = client.post("/api/v1/ask", json=asked).json()
        steps = [step for step in model.steps() if step != "read"]
        assert steps == ["expand", "plan", "write"] and given() == [2, 4]
        _step, system, text = next(call for call in model.calls if call[0] == "plan")
        assert system == f"列提纲：讲懂开市客这门生意\n{ask_forms.LAYOUT_EXPLAIN}" and "它讲清楚了" in text
        assert "\n\n提纲：\n主线：靠会员费\n## 会员费\n- 一年收 46 亿美元[2]" in model.text("write")
        writing = next(system for step, system, _text in model.calls if step == "write")
        usual = ask_forms.write_prompt(ask_forms.clean("explain", asked["slots"]))
        assert writing == f"{usual}\n\n{ask_style.WITH_PLAN}"
        assert made["stats"]["plan"]["given"] == [2, 4] and "why" not in made["stats"]["plan"]

        # 上一次的提纲拿来接着写，不再列一遍。
        model.calls.clear()
        trial = {
            "outline": made["stats"]["plan"]["text"], "sections": False, "reuse": made["id"],
            "reader": "", "edit": "", "verify": "",
        }
        again = client.post("/api/v1/ask", json={**asked, "trial": trial}).json()
        assert model.steps() == ["write"] and given() == [2, 4]
        assert again["stats"]["plan"]["text"] == made["stats"]["plan"]["text"]

        for plan, why in (("只有一条[2]", "只用到 1 条资料"), (LLMError("没有额度"), "模型没交回来")):
            model.calls.clear()
            model.plan = plan
            made = client.post("/api/v1/ask", json=asked).json()
            assert made["status"] == "done" and made["stats"]["plan"]["why"] == why
            assert "提纲" not in model.text("write") and "它讲清楚了" in model.text("write") and len(given()) > 1


def test_long_articles_are_outlined_and_written_section_by_section(conn, settings, model, monkeypatch):
    """要分批读的长文章先列提纲，一节交给一个人写，只给它这一节用到的几条；拼起来照提纲的先后。
    有一节没写成的，照提纲一口气写。"""
    _long_library(conn, settings, monkeypatch)
    monkeypatch.setattr(ask_module, "PLAN_LEAST", 2)
    model.plan = (
        "主线：靠会员费\n开头：一年收多少[2]\n\n## 会员费\n- 一年收 46 亿美元[2]\n接下去：谁付这笔钱\n\n"
        "## 续费\n- 几乎全是利润[4]\n不讲的：创始人[3]"
    )
    asked = {"form": "explain", "slots": {"company": "开市客"}, "wait": True}

    def section(text):
        if "你写开头" in text:
            return "会员费一年收 46 亿美元[2]。\n\n## 会员费\n多写的一节[2]。"
        name = re.search(r"你写「(.+?)」这一节", text)[1]
        return f"## {name}\n\n{name}几乎全是利润[{4 if name == '续费' else 2}]。\n\n## 接着问\n- 一年涨多少"

    model.draft = section
    with TestClient(create_app(settings)) as client:
        made = client.post("/api/v1/ask", json=asked).json()
        steps = [step for step in model.steps() if step != "read"]
        assert steps == ["expand", "plan", "write", "write", "write", "reader", "edit", "verify"]
        planning = next(system for step, system, _text in model.calls if step == "plan")
        assert planning == ask_forms.plan_prompt(ask_forms.clean("explain", asked["slots"]))
        assert ask_forms.LAYOUT_EXPLAIN in planning and ask_style.OUTLINES["explain"] in planning
        writing = [text for step, _system, text in model.calls if step == "write"]
        shown = {
            re.search(r"你写(「.+?」|开头)", text)[1]: [int(n) for n in re.findall(r"^\[(\d+)\] 《", text, re.M)]
            for text in writing
        }
        assert shown == {"开头": [2, 4], "「会员费」": [2], "「续费」": [4]}
        assert all("提纲：\n主线：靠会员费" in text for text in writing)
        assert re.findall(r"^## (.+)$", made["answer"], re.M) == ["会员费", "续费", "接着问"]
        assert made["answer"].startswith("会员费一年收 46 亿美元[2]。\n\n## 会员费") and "多写的" not in made["answer"]
        plan = made["stats"]["plan"]
        assert [item["heading"] for item in plan["sections"]] == ["", "会员费", "续费"] and "whole" not in plan
        assert made["stats"]["usage"]["calls"] >= 4

        def fails(text):
            if "你写「续费」" in text:
                raise LLMError("没有额度")
            return section(text) if "你写" in text else "一口气写完的[2]。"

        model.calls.clear()
        model.draft = fails
        made = client.post("/api/v1/ask", json=asked).json()
        assert made["status"] == "done" and made["answer"] == "一口气写完的[2]。"
        assert made["stats"]["plan"]["whole"] == "「续费」没写成" and "sections" not in made["stats"]["plan"]


def test_a_trial_can_write_with_another_model(conn, settings, model, monkeypatch):
    """只有列提纲、写、改换成点名的那个，用量另记；读资料、请读者读、拿原文对照旧用平常的。"""
    _long_library(conn, settings, monkeypatch)
    monkeypatch.setattr(ask_module, "PLAN_LEAST", 2)
    model.plan = "## 会员费\n- 一年收 46 亿美元[2]；几乎全是利润[4]"
    asked = {
        "form": "explain", "slots": {"company": "开市客"}, "unlisted": True, "wait": True,
        "trial": {"plan": "列提纲：{title}", "model": "deepseek-v4-pro"},
    }
    gated = replace(settings, site_owner_email="owner@example.com")
    with TestClient(create_app(gated), headers={"X-Site-Owner": "owner@example.com"}) as client:
        other = client.post("/api/v1/ask", json={**asked, "model": "grok"})
        assert other.status_code == 400 and "DeepSeek" in other.json()["error"]["message"] and model.calls == []
        stats = client.post("/api/v1/ask", json={**asked, "model": "deepseek"}).json()["stats"]
        used = model.named[:]
        model.named.clear()
        only = {**asked, "model": "deepseek", "trial": {**asked["trial"], "model_for": ["plan"]}}
        planned = client.post("/api/v1/ask", json=only).json()["stats"]
    assert [step for step, name in model.named if name] == ["plan"] and planned["writer_usage"] == {"calls": 1}
    named = {step: {name for called, name in used if called == step} for step, _name in used}
    writing = ("plan", "write", "edit")
    assert named == {
        **dict.fromkeys(("expand", "read", "reader", "verify"), {""}), **dict.fromkeys(writing, {"deepseek-v4-pro"}),
    }
    assert stats["trial"]["model"] == "deepseek-v4-pro" and stats["writer_usage"] == {"calls": 3}
    assert stats["usage"]["calls"] == sum(step in ("read", "reader", "verify") for step, _name in used)


def test_free_questions_can_be_answered_as_an_article(conn, settings, model):
    article = _store(conn, settings, "fangwei-mp", "costco", COSTCO, title="仓储店的账")
    _store(conn, settings, "latepost", "other", "开市客的会员费一年比一年多。" * 5, day=3)
    question = "开市客的会员费为什么这么赚钱？"
    with TestClient(create_app(settings)) as client:
        made = client.post("/api/v1/ask", json={"form": "free", "slots": {"question": question}, "wait": True}).json()
        one = client.post("/api/v1/ask", json={
            "form": "free", "slots": {"question": question}, "article": article, "wait": True,
        }).json()
    assert made["question"] == question and made["status"] == "done" and made["stats"]["form"] == "free"
    systems = {step: system for step, system, _text in model.calls}
    assert "题目是读者自己打的一个问题" in systems["write"] and ask_style.EXAMPLES["free"] in systems["write"]
    assert {item["article_id"] for item in one["citations"]} == {article}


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
    ask_gather.widen(conn, [first, second], size * 10)
    assert first["before"] == blocks[0] and first["after"] == f"{blocks[2]}\n{blocks[3]}"
    assert second["before"] == blocks[4] and second["after"].startswith(blocks[6])
    # 只够两块：排在前面的先补；放不下的去掉旧的前后文，不超字数。
    first, second = item(1), item(5)
    ask_gather.widen(conn, [first, second], len(blocks[0]) + len(blocks[2]))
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
        told = model.text("write")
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
    ("王小明对毛利率的看法怎么变的", {"id": "free", "slots": {"question": "王小明对毛利率的看法怎么变的"}}),
])
def test_a_plain_question_from_the_api_or_a_tool_is_written_the_same_way(conn, settings, model, question, form):
    _store(conn, settings, "fangwei-mp", "costco", COSTCO)
    call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "ask_library", "arguments": {"question": question}}}
    with TestClient(create_app(settings)) as client:
        asked = client.post("/api/v1/ask", json={"question": question}).json()
        steps = model.steps()
        tool = client.post("/api/mcp", json=call).json()["result"]["structuredContent"]
    assert asked["scope"]["form"] == tool["scope"]["form"] == form and asked["question"] == ask_forms.title(form)
    assert steps[-4:] == ["write", "reader", "edit", "verify"]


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
