"""公司页「主要论点」夜里自己更新：新判断并进现有的几条，没变的不动，换下来的那一版能退回。"""

import json
from datetime import UTC, datetime, timedelta

import pytest

from researchlib import health, theses, theses_spend
from researchlib.filings import FORMAT, on_theses
from researchlib.filings.library import store
from researchlib.ingest.model import ParsedDoc
from researchlib.ingest.store import store_documents
from researchlib.llm import EMPTY_CONTENT_MAX_TOKENS, EmptyReply, LLMError
from researchlib.mentions import CompanyMatcher, load_company_rows
from researchlib.sources import load_sources
from researchlib.views import PROMPT_VERSION

NOW = datetime.now(UTC)
COMPANY = "贵州茅台"
OLD = {
    "o1": ("fangwei-mp", 60, "positive", "茅台的提价权来自供不应求，出厂价低于批价"),
    "o2": ("gudujinhuati", 55, "positive", "茅台有提价权，渠道利润厚，提出厂价没人不接"),
    "o3": ("fangwei-mp", 50, "positive", "直销渠道越做越大，i茅台把利润收回公司"),
    "o4": ("gudujinhuati", 45, "positive", "直销占比抬高，渠道的利润回到茅台手里"),
}
NEW = {
    "n1": ("fangwei-mp", 5, "negative", "批价跌破出厂价，茅台的提价权没有了"),
    "n2": ("gudujinhuati", 4, "positive", "年轻人少喝酒，茅台的消费场景在变窄"),
    "n3": ("fangwei-mp", 3, "positive", "年轻人的消费场景里没有茅台，要靠老客户"),
}


def _add(conn, settings, rows: dict) -> dict[str, int]:
    """存几篇文章，每篇一条判断。交回编号。"""
    sources = {source.id: source for source in load_sources(settings.sources_path)}
    company = _company(conn)["id"]
    ids = {}
    for name, (source, days_ago, stance, judgment) in rows.items():
        doc = ParsedDoc(external_id=name, title=f"随手记 {name}", published_at=NOW - timedelta(days=days_ago),
                        body_md=f"{judgment}。这是今天想到的一点。\n", raw_meta={}, image_refs=[])
        store_documents(conn, source=sources[source], docs=[doc], data_dir=settings.data_dir, archive_files=1,
                        images_in_archive=0, errors=[])
        row = conn.execute("SELECT id, content_hash FROM articles WHERE external_id = %s", (name,)).fetchone()
        conn.execute(
            "INSERT INTO company_views (article_id, company_id, content_hash, prompt_version, judgment, stance, quote,"
            " about, created_at) VALUES (%s, %s, %s, %s, %s, %s, %s, true, %s)",
            (row["id"], company, row["content_hash"], PROMPT_VERSION, judgment, stance, judgment,
             NOW - timedelta(days=days_ago)),
        )
        ids[name] = row["id"]
    conn.commit()
    return ids


def _company(conn):
    return conn.execute("SELECT id, name_zh FROM companies WHERE name_zh = %s", (COMPANY,)).fetchone()


def _answer(monkeypatch, *items) -> list[str]:
    """模型交回 items。返回一个单子，里面是每次问它的话。"""
    asked = []

    def chat(_settings, messages, **_options):
        asked.append(messages[-1]["content"])
        return json.dumps({"theses": items}, ensure_ascii=False), "test-model"

    monkeypatch.setattr(theses, "chat", chat)
    return asked


def _sources(ids, **sides):
    return [{"id": f"v{ids[name]}", "side": side} for side, names in sides.items() for name in names]


@pytest.fixture
def mapped(conn, settings, monkeypatch):
    """上次归过两条论点，满四周了，后来又多了三条新判断。"""
    ids = _add(conn, settings, OLD)
    by_id = {source.id: source for source in load_sources(settings.sources_path)}
    _answer(
        monkeypatch,
        {"title": "茅台握着提价权", "judgment": "供不应求，出厂价低于批价，茅台有提价权",
         "sources": _sources(ids, support=["o1", "o2"])},
        {"title": "直销把渠道利润收回来", "judgment": "直销渠道越做越大，利润回到公司",
         "sources": _sources(ids, support=["o3", "o4"])},
    )
    assert theses.build(conn, settings, _company(conn), by_id) == 2
    conn.execute("UPDATE company_theses SET created_at = %s", (NOW - timedelta(days=30),))
    conn.commit()
    return ids, by_id


def test_only_companies_with_news_after_four_weeks_are_updated(conn, settings, mapped):
    _ids, by_id = mapped
    company = _company(conn)["id"]
    news = lambda: theses.news(conn, company, by_id, settings)  # noqa: E731
    assert news() == 0  # 满四周了，没有新判断
    fewer = {name: NEW[name] for name in ("n1", "n2")}
    _add(conn, settings, fewer)
    assert news() == 0  # 新判断不够三条
    _add(conn, settings, {"n3": NEW["n3"]})
    assert news() == 3
    # 旧文章的判断重抽过一遍，不算新的。
    written = "UPDATE company_views SET created_at = now() - make_interval(days => %s) WHERE judgment = %s"
    conn.execute(written, (31, NEW["n1"][3]))
    conn.execute(written, (0, OLD["o1"][3]))
    assert news() == 0
    conn.rollback()
    conn.execute("UPDATE company_theses SET created_at = now() - interval '20 days'")
    assert news() == 0  # 归完还没满四周


def test_news_goes_into_the_theses_and_the_rest_stays_word_for_word(conn, settings, mapped, monkeypatch):
    ids, by_id = mapped
    before = theses.stored(conn, _company(conn)["id"])["theses"]
    ids |= _add(conn, settings, NEW)
    asked = _answer(
        monkeypatch,
        {"no": 1, "judgment": "批价跌破出厂价，茅台的提价权在变弱", "disagreement": f"v{ids['o1']} 认为提价权还在；"
         f"v{ids['n1']} 认为没有了", "sources": _sources(ids, oppose=["n1"])},
        {"title": "年轻人的消费场景里没有茅台", "judgment": "年轻人少喝酒，茅台的消费场景变窄",
         "sources": _sources(ids, support=["n2", "n3"])},
        {"no": 9, "judgment": "没有这个编号的不要", "sources": _sources(ids, support=["n1"])},
        {"no": 2, "judgment": "直销把利润都收回来了，没引新文章的改写不要", "sources": _sources(ids, support=["o3"])},
    )
    assert theses.update(conn, settings, _company(conn), by_id) == 3
    # 问的时候：新的标着「新」，上次的几条带着编号和引过的文章。
    assert f"新 [v{ids['n1']}]" in asked[0] and f"\n[v{ids['o1']}]" in f"\n{asked[0]}" and "3 条是新的" in asked[0]
    assert "1. 茅台握着提价权" in asked[0] and f"support：v{ids['o3']}、v{ids['o4']}" in asked[0]
    row = theses.stored(conn, _company(conn)["id"])
    price, direct, young = row["theses"]
    assert (price["title"], price["judgment"]) == ("茅台握着提价权", "批价跌破出厂价，茅台的提价权在变弱")
    assert (price["for"], price["against"]) == ([ids["o1"], ids["o2"]], [ids["n1"]]) and price["disagreement"]
    assert direct == before[1]
    assert young["title"] == "年轻人的消费场景里没有茅台" and young["for"] == [ids["n2"], ids["n3"]]
    assert datetime.now(UTC) - row["created_at"] < timedelta(minutes=5)
    # 退回上一版，再退就没有了。
    assert theses.put_back(conn, _company(conn)["id"])
    row = theses.stored(conn, _company(conn)["id"])
    assert row["theses"] == before and datetime.now(UTC) - row["created_at"] > timedelta(days=29)
    assert not theses.put_back(conn, _company(conn)["id"])


def test_what_no_longer_holds_is_rewritten_down_to_the_title(conn, settings, mapped, monkeypatch):
    """说的事不是那样了：标题也换；争的事有了结果，那句分歧撤掉；判断改了，上次引过的几篇站哪边跟着改。"""
    ids, by_id = mapped
    company = _company(conn)
    old = theses.stored(conn, company["id"])["theses"]
    dispute = f"v{ids['o1']} 认为提价权还在，因为供不应求；v{ids['o2']} 认为提价权不稳，因为渠道囤货"
    disputed = {**old[0], "for": [ids["o1"]], "against": [ids["o2"]], "disagreement": dispute}
    conn.execute("UPDATE company_theses SET theses = %s WHERE company_id = %s",
                 (json.dumps([disputed, old[1]]), company["id"]))
    conn.commit()
    ids |= _add(conn, settings, NEW)
    long = "早年供不应求，出厂价低于批价；" * 25
    _answer(monkeypatch, {
        "no": 1, "title": "茅台的提价权没有了", "judgment": "批价跌破出厂价，茅台的提价权没有了", "settled": True,
        "changes": f"{long}2026 年批价跌破了出厂价", "sources": _sources(ids, support=["n1", "o2"], oppose=["o1"])})
    assert theses.update(conn, settings, company, by_id) == 2
    price, direct = theses.stored(conn, company["id"])["theses"]
    assert price["title"] == "茅台的提价权没有了" and price["disagreement"] == ""
    assert (price["for"], price["against"]) == ([ids["n1"], ids["o2"]], [ids["o1"]])
    assert 250 < len(price["changes"]) <= 300 and price["changes"].endswith("批价。")  # 太长的截在一句写完的地方
    assert direct == old[1]


def _company_words(conn, company_id: int) -> dict | None:
    return conn.execute(
        "SELECT * FROM thesis_words WHERE company_id = %s ORDER BY id DESC LIMIT 1", (company_id,)).fetchone()


def test_what_the_company_announced_is_shown_and_corrects_a_stale_claim(conn, settings, mapped, monkeypatch):
    ids, by_id = mapped
    company = _company(conn)
    _add(conn, settings, NEW)
    asked = _answer(monkeypatch, {"no": 1, "company": True,
                                  "judgment": "出厂价 2026 年 11 月起涨到 1,500 元，茅台有提价权",
                                  "changes": "贵州茅台 2026 年 11 月公告写涨到 1,500 元"})
    theses.update(conn, settings, company, by_id)
    assert "公司自己登的" not in asked[0]  # 库里没有它的公告、财报：照旧，也不许单凭公司的话改
    assert "1,500" not in json.dumps(theses.stored(conn, company["id"])["theses"], ensure_ascii=False)
    for name, days, title, lead in (
        ("a1", 10, "贵州茅台公告（2026年11月1日，飞天茅台出厂价涨到 1,500 元）", "原来是 1,169 元。"),
        ("a2", 12, "贵州茅台公告（2026年10月30日）", "还没写上标题的。"),
        ("a3", 300, "贵州茅台公告（2026年1月5日，换了董事长）", "早过半年的。"),
    ):
        store(conn, "company-disclosures", CompanyMatcher(load_company_rows(conn)), external_id=name, title=title,
              published_at=NOW - timedelta(days=days), body_md=f"{lead}正文没有带给它的一句。",
              meta={"format": FORMAT, "paper": "update", "company": COMPANY, "lead": lead, "url": "https://example.org/a"})
    conn.commit()
    theses.update(conn, settings, company, by_id)
    told = asked[1].split("公司自己登的：\n")[1]
    assert "出厂价涨到 1,500 元）：原来是 1,169 元" in told and told.count("\n") == 0
    now = theses.stored(conn, company["id"])["theses"]
    assert "1,500" in now[0]["judgment"] and now[0]["for"] == [ids["o1"], ids["o2"]]


def test_what_the_company_said_goes_when_the_claim_above_it_changes(conn, settings, mapped, monkeypatch):
    ids, by_id = mapped
    company = _company(conn)
    names = [one["title"] for one in theses.stored(conn, company["id"])["theses"]]
    matched = ("INSERT INTO thesis_words (company_id, version, filings, theses, words, stats)"
               " VALUES (%s, 1, '{7}', %s, %s, %s)")
    words = json.dumps([{"name": name, "said": f"{name}，公司这么说。"} for name in names])
    conn.execute(matched, (company["id"], names, words, json.dumps({"kept": ["头一条", "第二条"], "left": []})))
    ids |= _add(conn, settings, NEW)
    # 只添了新引的文章，说法没变：配着的不动。
    _answer(monkeypatch, {"no": 1, "sources": _sources(ids, oppose=["n1"])})
    before = _company_words(conn, company["id"])
    theses.update(conn, settings, company, by_id)
    assert _company_words(conn, company["id"]) == before
    # 判断改了：这一条拿掉，等着重配；另一条照旧，原来那一行也留着。
    conn.execute("UPDATE company_theses SET created_at = %s", (NOW - timedelta(days=30),))
    weaker = {"no": 1, "judgment": "批价跌破出厂价，茅台的提价权在变弱", "sources": _sources(ids, oppose=["n1"])}
    _answer(monkeypatch, weaker)
    theses.update(conn, settings, company, by_id)
    now = _company_words(conn, company["id"])
    assert now["id"] > before["id"] and (now["theses"], now["stats"]["kept"]) == ([names[1]], ["第二条"])
    assert [one["name"] for one in now["words"]] == [names[1]]
    # 退回上一版，说法又变了一次。
    conn.execute(matched, (company["id"], names, words, "{}"))
    conn.commit()
    assert theses.put_back(conn, company["id"]) and _company_words(conn, company["id"])["theses"] == [names[1]]


def test_nothing_new_to_say_changes_nothing(conn, settings, mapped, monkeypatch):
    ids, by_id = mapped
    before = theses.stored(conn, _company(conn)["id"])["theses"]
    _add(conn, settings, NEW)
    _answer(monkeypatch)
    assert theses.update(conn, settings, _company(conn), by_id) == 2
    assert theses.stored(conn, _company(conn)["id"])["theses"] == before
    # 看过一遍了，四周以内不再问。
    assert theses.news(conn, _company(conn)["id"], by_id, settings) == 0


def _spoiled(what: str, ids: dict[str, int]):
    """一次花了钱、却用不上的回答。"""
    def chat(_settings, _messages, *, usage, exact_max_tokens, **_options):
        assert exact_max_tokens == EMPTY_CONTENT_MAX_TOKENS  # 有上限，到了也不加长了再问一次
        usage.update(prompt=1000, completion=exact_max_tokens)
        if what == "空的":
            raise EmptyReply("接口返回的正文为空")
        if what == "没写完":
            return '{"theses": [{"no": 1, "judgment": "批价跌破出厂', "test-model"
        # 第一条换了个和谁都对不上的说法，引着的几篇都对不上字，这一条就没了。
        gone = {"no": 1, "title": "甲乙丙丁", "judgment": "戊己庚辛", "mechanism": "壬癸子丑",
                "sources": _sources(ids, support=["n1"])}
        return json.dumps({"theses": [gone]}, ensure_ascii=False), "test-model"
    return chat


@pytest.mark.parametrize("what", ["空的", "没写完", "少了一条"])
def test_a_spoiled_answer_leaves_the_old_theses_and_waits_a_week(conn, settings, mapped, monkeypatch, capsys, what):
    ids, by_id = mapped
    company = _company(conn)
    before = theses.stored(conn, company["id"])
    ids |= _add(conn, settings, NEW)
    monkeypatch.setattr(theses, "chat", _spoiled(what, ids))
    monkeypatch.setattr(theses.Settings, "from_env", classmethod(lambda _cls: settings))
    monkeypatch.setattr(theses, "ensure_oauth", lambda _settings: None)
    monkeypatch.setattr(theses_spend, "deepseek_peak_until", lambda _moment: None)
    assert theses.main(["--refresh", "--limit", "3"]) == 0
    assert "1 家没答好，旧的留着，下周再试" in capsys.readouterr().out
    assert theses.stored(conn, company["id"]) == before
    entry = next(one for one in health.summary(settings.data_dir, "Asia/Hong_Kong")["tasks"] if one["task"] == "theses")
    assert entry["failed"] == 1 and entry["spent_usd"] == theses_spend.spent(settings) == 0.0788
    # 六天以内不再问，满一周才再试。
    conn.execute("UPDATE llm_failures SET last_at = now() - interval '6 days'")
    assert theses.news(conn, company["id"], by_id, settings) == 0
    conn.execute("UPDATE llm_failures SET last_at = now() - interval '8 days'")
    assert theses.news(conn, company["id"], by_id, settings) == 3


@pytest.fixture
def night(conn, settings, mapped, monkeypatch):
    """夜里那一步，不调模型：交回做了哪几家的单子。每家花 made.cost 个输出 token。"""
    _add(conn, settings, NEW)
    others = conn.execute("SELECT id, name_zh FROM companies WHERE name_zh IN ('腾讯', '美团')").fetchall()
    chosen = [_company(conn), *others]

    class Made(list):
        cost = 0

    made = Made()

    def update(_conn, _settings, one, _ids, usage):
        made.append(one["name_zh"])
        usage.update(prompt=0, completion=made.cost)
        return 2

    monkeypatch.setattr(theses.Settings, "from_env", classmethod(lambda _cls: settings))
    monkeypatch.setattr(theses, "ensure_oauth", lambda _settings: None)
    monkeypatch.setattr(theses, "companies_with_views", lambda _conn, _ids: chosen)
    monkeypatch.setattr(theses, "update", update)
    monkeypatch.setattr(theses, "build", lambda *_args: pytest.fail("夜里不从头重算"))
    return made


def test_the_nightly_run_stops_at_its_limit(night, conn, monkeypatch, capsys):
    assert theses.main(["--refresh", "--limit", "3"]) == 0
    assert night == [COMPANY]  # 另外两家没有够数的判断
    assert "重算 1 家" in capsys.readouterr().out
    # 新判断多的先做，做不完的下次再说。
    counts = {COMPANY: 3, "腾讯": 9, "美团": 5}
    ids = {row["id"]: counts[row["name_zh"]] for row in conn.execute("SELECT id, name_zh FROM companies").fetchall()
           if row["name_zh"] in counts}
    monkeypatch.setattr(theses, "news", lambda _conn, company, *_rest: ids[company])
    night.clear()
    assert theses.main(["--refresh", "--limit", "2"]) == 0 and night == ["腾讯", "美团"]
    assert theses.main(["--back", COMPANY]) == 0 and "没有上一版" in capsys.readouterr().out


def test_the_nightly_run_stops_when_the_months_money_is_gone(night, settings, monkeypatch, capsys):
    monkeypatch.setattr(theses, "news", lambda *_args: 3)
    monkeypatch.setattr(theses_spend, "deepseek_peak_until", lambda _moment: None)
    night.cost = 800_000  # 0.48 美元：做完两家，剩下的不够第三家
    assert theses.main(["--refresh"]) == 0 and len(night) == 2
    assert "花了 0.96 美元，上限 1.00 美元；到上限了，还有 1 家等下个月" in capsys.readouterr().out
    entry = next(one for one in health.summary(settings.data_dir, "Asia/Hong_Kong")["tasks"] if one["task"] == "theses")
    assert (entry["state"], entry["spent_usd"], entry["limit_usd"], entry["waiting"]) == ("ok", 0.96, 1.0, 1)
    assert not health.notices(settings.data_dir, "Asia/Hong_Kong")  # 不用人修，不算出问题
    assert theses.main(["--refresh"]) == 0 and len(night) == 2  # 第二晚照样停着
    # 换了一个月，从头记起。
    health.write_status(settings.data_dir, "theses", True, month="2026-01", spent_usd=0.96)
    assert theses.main(["--refresh", "--limit", "1"]) == 0 and len(night) == 3


def test_the_nightly_run_asks_the_companys_words_right_after(night, conn, settings, monkeypatch):
    """论点存好了，说法变了的几条当场配「公司说」；花的钱记在同一笔里，没配成的也记。"""
    asked = []

    def handle(_conn, job, usage, *, settings, draft):
        asked.append((job["title"], draft))
        usage.update(prompt=1_000_000, completion=0)
        raise LLMError("模型这次没答好")

    monkeypatch.setattr(on_theses, "waiting", lambda _conn, names: [{"id": 1, "title": names[0]}])
    monkeypatch.setattr(on_theses, "handle", handle)
    monkeypatch.setattr(theses_spend, "deepseek_peak_until", lambda _moment: None)
    assert theses.main(["--refresh"]) == 0
    assert asked == [(COMPANY, False)] and theses_spend.spent(settings) == 0.15
