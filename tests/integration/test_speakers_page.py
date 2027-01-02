"""采访里受访的人说的话，公司页上写他的名字，不记在登采访的作者名下。人和话都是编的。"""

import json
import re
from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from researchlib import digest as digest_mod
from researchlib import speakers
from researchlib import theses as theses_mod
from researchlib import views as views_mod
from researchlib.config import Settings
from researchlib.ingest.model import ParsedDoc
from researchlib.ingest.store import store_documents
from researchlib.sources import load_sources
from researchlib.web.app import create_app

SHANGHAI = ZoneInfo("Asia/Shanghai")
CHAT = """腾讯的两位产品负责人谈广告。

晚点：腾讯的广告还能涨价吗？

王小明：腾讯的广告加载率接近上限，再涨价客户就走了。

我们内部已经不把涨价当办法。

晚点：视频号呢？

李四：腾讯的视频号是新的库存，还有很多空位没有卖。

晚点：腾讯最难的一件事是说服客户。

王小明：腾讯明年会把更多位置交给算法来卖。

李四：我同意小明的说法。

王小明：就这样。

李四：谢谢。"""
WALL = "腾讯的广告加载率接近上限，再涨价客户就走了"
STOCK = "腾讯的视频号是新的库存，还有很多空位没有卖"
ASKED = "腾讯最难的一件事是说服客户"


def _company(conn, name: str = "腾讯") -> int:
    return conn.execute("SELECT id FROM companies WHERE name_zh = %s", (name,)).fetchone()["id"]


def _store(conn, settings: Settings, source_id: str, external_id: str, title: str, day: int, body: str) -> dict:
    sources = {source.id: source for source in load_sources(settings.sources_path)}
    doc = ParsedDoc(external_id=external_id, title=title, published_at=datetime(2026, 5, day, 9, 0, tzinfo=SHANGHAI),
                    body_md=body, raw_meta={}, image_refs=[])
    store_documents(conn, source=sources[source_id], docs=[doc], data_dir=settings.data_dir, archive_files=1,
                    images_in_archive=0, errors=[])
    return conn.execute(
        "SELECT id, title, body_text, content_hash, published_at, source_id FROM articles WHERE external_id = %s",
        (external_id,),
    ).fetchone()


def _view(conn, article: int, company: int, judgment: str, stance: str, quote: str, angles=()) -> None:
    """以前抽的一条：还没认过是谁说的。"""
    conn.execute(
        "INSERT INTO company_views (article_id, company_id, content_hash, prompt_version, judgment, stance, quote,"
        " chunk_ord, angles) SELECT id, %s, content_hash, %s, %s, %s, %s, 0, %s FROM articles WHERE id = %s",
        (company, views_mod.PROMPT_VERSION, judgment, stance, quote, json.dumps(list(angles)), article),
    )


def _angles() -> list[dict]:
    return [
        {"judgment": "作者说视频号是新的库存", "stance": "positive", "quote": STOCK},
        {"judgment": "作者认为说服客户最难", "stance": "neutral", "quote": ASKED},
        {"judgment": "作者说明年交给算法来卖", "stance": "neutral", "quote": "腾讯明年会把更多位置交给算法来卖"},
    ]


def test_a_new_interview_is_filed_under_whoever_said_it(conn, settings, monkeypatch):
    """抽判断的当场就认：头一条是王小明说的，同篇别的判断里李四说的、记者说的各写各的。"""
    company = _company(conn)
    article = _store(conn, settings, "latepost", "chat-1", "对话腾讯广告：谁还在涨价", 3, CHAT)
    # 段首标的名字模型偶尔照抄回来：理由里的留下名字，原句里的整个去掉。
    reply = {"judgment": "作者认为腾讯的广告加载率接近上限", "mechanism": "〔王小明〕说再涨价客户就走",
             "stance": "负面", "risks": [], "falsifiers": [], "metrics": ["作者说先看加载率"],
             "quote": f"〔王小明〕{WALL}", "angles": _angles()}
    answer = json.dumps({"腾讯": reply}, ensure_ascii=False)
    asked = []

    def chat(_settings, messages, **_kwargs):
        asked.append(messages[1]["content"])
        return answer, "grok-test"

    monkeypatch.setattr(views_mod, "chat", chat)
    views_mod.extract_article(conn, settings, article, "晚点LatePost", [{"id": company, "name_zh": "腾讯"}])
    conn.commit()
    row = conn.execute("SELECT * FROM company_views WHERE article_id = %s", (article["id"],)).fetchone()
    note, text = asked[0].split("正文：", 1)
    assert "开口的有王小明、李四和晚点LatePost" in note and "\n〔王小明〕我们内部已经不把涨价当办法。" in text
    assert row["quote"].startswith(WALL)
    assert (row["speaker"], row["speaker_version"]) == ("王小明", speakers.VERSION)
    assert [angle.get("speaker") for angle in row["angles"]] == ["李四", "", None]
    # 判断照模型写的存着，换名字只在显示的时候。
    assert row["judgment"] == "作者认为腾讯的广告加载率接近上限"
    # 不用再补。
    assert speakers.refresh(conn, speakers.interviews(settings)) == (0, 0)

    ours = _store(conn, settings, "fangwei-mp", "own-1", "腾讯的广告", 4, "腾讯的广告还有提价空间，这是我的看法。")
    _view(conn, ours["id"], company, "腾讯的广告还有提价空间", "positive", "腾讯的广告还有提价空间")
    conn.commit()
    with TestClient(create_app(settings)) as client:
        base = f"/companies/{company}"
        page = client.get(base, params={"tab": "views"}).text
        assert '<span class="jrow-author">王小明</span>' in page and "晚点LatePost 访谈 · 对话腾讯广告" in page
        assert "王小明认为腾讯的广告加载率接近上限" in page and "王小明说再涨价客户就走" in page
        assert "<li>王小明说先看加载率</li>" in page
        others = page.split("同篇其他判断", 1)[1].split("</dl>", 1)[0]
        assert "<li>李四说视频号是新的库存" in others and "<li>晚点LatePost认为说服客户最难" in others
        assert "<li>王小明说明年交给算法来卖" in others
        # 受访的人合成一个筛选项，只有「判断」按它筛；没有这个人的地址照旧 404。
        assert "<span>受访的人</span>" in page and '<span class="jrow-author">晚点LatePost</span>' not in page
        guests = client.get(base, params={"tab": "views", "author": speakers.GUESTS}).text.split('id="views"', 1)[1]
        assert "王小明认为腾讯的广告加载率接近上限" in guests and "腾讯的广告还有提价空间" not in guests
        assert client.get(base, params={"tab": "articles", "author": speakers.GUESTS}).status_code == 200
        assert client.get(base, params={"tab": "views", "author": "赵六"}).status_code == 404
        # 概览上合成一行，写着最近这条是谁说的。
        overview = client.get(base).text
        assert '<span class="brief-minor-name">受访的人</span>' in overview
        assert "王小明认为腾讯的广告加载率接近上限" in overview

        address = f"/api/v1/companies/{company}/views"
        saved = client.get(address).json()["views"]
        assert [(view["author"], view["via"]) for view in saved] == [("方伟", ""), ("王小明", "晚点LatePost")]
        for name in ("王小明", speakers.GUESTS):
            assert [view["article_id"] for view in client.get(address, params={"author": name}).json()["views"]] == [
                article["id"]]
        assert client.get(address, params={"author": "晚点LatePost"}).json()["views"] == []
        # 文章页「同一阵子别人怎么看」。
        beside = client.get(f"/articles/{ours['id']}").text
        assert "<span>王小明（晚点LatePost 访谈）</span>" in beside


def test_the_summary_of_an_interview_says_who_said_it(conn, settings, monkeypatch):
    asked = []
    answer = json.dumps({"summary": "〔王小明〕说广告位置接近上限。", "points": [], "tags": []}, ensure_ascii=False)

    def chat(_settings, messages, **_kwargs):
        asked.append(messages[1]["content"])
        return answer, "grok-test"

    monkeypatch.setattr(digest_mod, "chat", chat)
    chat_row = _store(conn, settings, "latepost", "chat-1", "对话腾讯广告：谁还在涨价", 3, CHAT)
    news = _store(conn, settings, "latepost", "news-1", "腾讯调整广告团队", 5, "腾讯的广告团队换了负责人，不是头一次。")
    for row in (chat_row, news):
        assert digest_mod.digest_article(conn, settings, row, "晚点LatePost")["summary"].startswith(
            "王小明说" if row is chat_row else "〔王小明〕说")
    assert "开口的有王小明、李四和晚点LatePost" in asked[0] and "\n〔王小明〕我们内部已经不把涨价当办法。" in asked[0]
    assert "采访" not in asked[1] and "〔" not in asked[1]


def test_older_judgments_are_named_once_in_the_background(conn, settings, capsys, monkeypatch):
    company = _company(conn)
    chat = _store(conn, settings, "latepost", "chat-1", "对话腾讯广告：谁还在涨价", 3, CHAT)
    _view(conn, chat["id"], company, "作者认为腾讯的广告加载率接近上限", "negative", WALL, _angles())
    news = _store(conn, settings, "latepost", "news-1", "腾讯调整广告团队", 5, "腾讯的广告团队换了负责人，不是头一次。")
    _view(conn, news["id"], company, "腾讯的广告团队又换了负责人", "neutral", "腾讯的广告团队换了负责人")
    # 别的来源里段首的「王小明：」是转贴，不认。
    pasted = _store(conn, settings, "fangwei-mp", "own-1", "转几句话", 6, CHAT.replace("晚点：", "提问："))
    _view(conn, pasted["id"], company, "腾讯的广告加载率接近上限", "negative", WALL)
    conn.commit()

    assert speakers.main(["--show", str(chat["id"])]) == 0
    assert "腾讯  王小明" in capsys.readouterr().out
    assert speakers.refresh(conn, speakers.interviews(settings)) == (2, 1)
    assert speakers.refresh(conn, speakers.interviews(settings)) == (0, 0)
    rows = conn.execute("SELECT speaker, speaker_version FROM company_views ORDER BY article_id").fetchall()
    assert [tuple(row.values()) for row in rows] == [("王小明", 1), ("", 1), ("", 0)]

    # 认法改了（版本加一）全部重认：以前记错的改过来。
    conn.execute("UPDATE company_views SET speaker = '赵六' WHERE article_id = %s", (chat["id"],))
    conn.commit()
    monkeypatch.setattr(speakers, "VERSION", speakers.VERSION + 1)
    assert speakers.main([]) == 0
    assert "看了 2 条判断，1 条是受访的人说的" in capsys.readouterr().out
    row = conn.execute("SELECT * FROM company_views WHERE article_id = %s", (chat["id"],)).fetchone()
    assert row["speaker"] == "王小明" and [angle.get("speaker") for angle in row["angles"]] == ["李四", "", None]
    assert speakers.main([]) == 0
    assert "没有要补的" in capsys.readouterr().out


def test_two_guests_disagreeing_is_not_one_author_changing_his_mind(conn, settings):
    """三篇采访里两个人说法相反，以前都算晚点的，论点写成「晚点LatePost 前后说法不一」。"""
    company = _company(conn)
    title = "腾讯的广告还能涨价"
    answers = [
        ("王小明", "腾讯的广告还能涨价，位置供不应求", "positive"),
        ("王小明", "腾讯的广告明年还能涨价，客户排着队", "positive"),
        ("李四", "腾讯的广告不能再涨价，客户已经在走", "negative"),
    ]
    refs = []
    for number, (name, said, stance) in enumerate(answers, 1):
        body = "\n\n".join(f"晚点：第{turn}个问题？\n\n{name}：第{turn}个回答。{said if turn == 2 else ''}"
                           for turn in range(1, 5))
        article = _store(conn, settings, "latepost", f"chat-{number}", f"对话{name}", number, body)
        _view(conn, article["id"], company, f"作者认为{said}", stance, said)
        refs.append(article["id"])
    thesis = {"title": title, "judgment": title, "mechanism": "广告位置供不应求", "for": refs[:2], "against": refs[2:],
              "mixed": [], "disagreement": f"v{refs[0]} 认为还能涨价；v{refs[2]} 认为客户已经在走"}
    conn.execute(
        "INSERT INTO company_theses (company_id, views_hash, prompt_version, theses) VALUES (%s, 'x', %s, %s)",
        (company, theses_mod.PROMPT_VERSION, json.dumps([thesis])),
    )
    conn.commit()
    with TestClient(create_app(settings)) as client:
        before = client.get(f"/companies/{company}").text.split('id="theses"', 1)[1]
        assert "<b>前后说法不一</b>" in before
        speakers.refresh(conn, speakers.interviews(settings))
        page = client.get(f"/companies/{company}").text.split('id="theses"', 1)[1]
        assert "<b>分歧</b>" in page and "前后说法不一" not in page
        sides = re.findall('<b>(认同|不认同)</b><span class="nobr">([^ <]+)', page)
        assert sides == [("认同", "王小明"), ("不认同", "李四")]
        assert "晚点LatePost" not in page.split("</summary>", 1)[0]
    # 归论点时交给模型的那几行也写受访的人；判断照存着的算指纹，认完名字不等于论点过期。
    by_id = {source.id: source for source in load_sources(settings.sources_path)}
    found = theses_mod.views_for(conn, company, by_id, settings)
    lines, _used = theses_mod.build_input(found)
    assert "李四 看淡：李四认为腾讯的广告不能再涨价" in lines and "作者认为" not in lines
    assert all(view["judgment"].startswith("作者认为") for view in found)
