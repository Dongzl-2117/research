"""公司页「主要论点」的分歧写着「某某认为……」，底下摆的是他正好在说这件事的那一句。人和话都是编的。"""

import json
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from researchlib import claim_quotes, rerank, speakers
from researchlib import theses as theses_mod
from researchlib import views as views_mod
from researchlib.ingest.model import ParsedDoc
from researchlib.ingest.store import store_documents
from researchlib.sources import load_sources
from researchlib.web.app import create_app

CHAT = """腾讯的两位产品负责人谈广告。

晚点：腾讯的广告还能涨价吗？

王小明：腾讯的广告今年做得不错。

王小明：腾讯的广告涨价，加载率还有一倍空间。

晚点：视频号呢？

李四：腾讯的广告涨价不难，视频号还有很多空位。

晚点：最难的一件事是什么？

王小明：说服客户。

李四：我同意小明的说法。

王小明：就这样。

李四：谢谢。"""
OURS = """腾讯的广告团队换了负责人。

> 腾讯的广告涨价，客户一个都不会走。

客户的原话是：“腾讯的广告涨价我就走，一天都不多待。”

- 作者：腾讯的广告涨价

腾讯的广告涨价已经到头了，加载率接近上限。广告团队今年很忙。"""
ENGLISH = ["The ads team moved to a new floor.", "Tencent cannot raise ad prices again, because the slots are full."]
CHINESE = ["广告团队搬了一层楼。", "腾讯的广告涨价涨不动了，因为位置已经卖满。"]


@pytest.fixture
def small_model():
    """假的小模型：说涨价的给高分，说得越具体越高。"""
    def scorer(_question, passages, _within):
        return lambda: [5.0 + ("加载率" in one or "视频号" in one) if "涨价" in one else -3.0 for one in passages]
    rerank.use_scorer(scorer)
    yield
    rerank.use_scorer(None)


def _view(conn, article: int, company: int, judgment: str, quote: str) -> None:
    conn.execute(
        "INSERT INTO company_views (article_id, company_id, content_hash, prompt_version, judgment, stance, quote,"
        " chunk_ord) SELECT id, %s, content_hash, %s, %s, 'mixed', %s, 0 FROM articles WHERE id = %s",
        (company, views_mod.PROMPT_VERSION, judgment, quote, article),
    )


@pytest.fixture
def told(conn, settings):
    """腾讯的一条分歧：晚点采访里李四说还能涨，方伟和一篇英文文章说涨不动。"""
    sources = {source.id: source for source in load_sources(settings.sources_path)}
    company = conn.execute("SELECT id, name_zh FROM companies WHERE name_zh = '腾讯'").fetchone()
    ids = []
    for source, title, body in (("latepost", "对话腾讯广告：谁还在涨价", CHAT), ("fangwei-mp", "腾讯的广告", OURS)):
        doc = ParsedDoc(external_id=f"told-{source}", title=title, body_md=body, raw_meta={}, image_refs=[],
                        published_at=datetime(2026, 5, 3, 9, 0, tzinfo=ZoneInfo("Asia/Shanghai")))
        store_documents(conn, source=sources[source], docs=[doc], data_dir=settings.data_dir, archive_files=1,
                        images_in_archive=0, errors=[])
        ids.append(conn.execute("SELECT id FROM articles WHERE external_id = %s", (doc.external_id,)).fetchone()["id"])
    chat, ours = ids
    english = " ".join(ENGLISH)
    abroad = conn.execute(
        "INSERT INTO articles (source_id, external_id, content_hash, title, published_at, body_md, body_text)"
        " VALUES ('stratechery', 'told', 'told', 'Tencent Ads', '2026-05-04 12:00+08', %s, %s) RETURNING id",
        (english, english),
    ).fetchone()["id"]
    conn.execute("INSERT INTO article_chunks (article_id, ord, body) VALUES (%s, 0, %s)", (abroad, english))
    segments = [{"source": f"<p>{english}</p>", "target": f"<p>{''.join(CHINESE)}</p>"}]
    conn.execute(
        "INSERT INTO article_translations (article_id, content_hash, body_html, body_text, complete, provenance)"
        " VALUES (%s, 'hash', '', '', true, %s)", (abroad, json.dumps({"segments": segments})),
    )
    _view(conn, chat, company["id"], "腾讯的广告还能涨价，视频号空位很多", "我同意小明的说法")
    conn.execute("UPDATE company_views SET speaker = '李四', speaker_version = %s", (speakers.VERSION,))
    _view(conn, ours, company["id"], "腾讯的广告涨价到头，加载率接近上限", "腾讯的广告团队换了负责人。")
    _view(conn, abroad, company["id"], "腾讯的广告涨价涨不动，位置已经卖满", ENGLISH[0])
    thesis = {
        "title": "腾讯的广告还能涨价", "judgment": "腾讯的广告涨价还有空间",
        "mechanism": "视频号空位很多，加载率不到上限",
        "disagreement": f"v{chat}（李四）认为腾讯的广告还能涨价，因为视频号有空位；"
                        f"v{ours}（方伟）、v{abroad}认为涨不动",
        "for": [chat], "against": [ours, abroad], "mixed": [],
    }
    conn.execute(
        "INSERT INTO company_theses (company_id, views_hash, prompt_version, theses) VALUES (%s, 'x', %s, %s)",
        (company["id"], theses_mod.PROMPT_VERSION, json.dumps([thesis])),
    )
    conn.commit()
    return company, chat, ours, abroad


def _evidence(settings, company: int) -> str:
    with TestClient(create_app(settings)) as client:
        page = client.get(f"/companies/{company}").text
    return page.split('class="argue-evidence"', 1)[1].split("</ul>", 1)[0]


def test_the_sentence_about_the_claim_is_shown_under_it(told, conn, settings, small_model, capsys):
    company, chat, ours, abroad = told
    command = ["--quotes", "--company", "腾讯"]
    assert "腾讯的广告团队换了负责人" in _evidence(settings, company["id"])

    # 先看不存。
    assert theses_mod.main([*command, "--show"]) == 0
    printed = capsys.readouterr().out
    assert "换了 3 句（没存）" in printed and "said" not in theses_mod.stored(conn, company["id"])["theses"][0]
    conn.commit()
    assert theses_mod.main(command) == 0
    conn.commit()
    said = theses_mod.stored(conn, company["id"])["theses"][0]["said"]
    # 采访里只挑李四说的；整段引用的、引号里客户说的、登记作者的那一行都不要。
    assert said == {
        str(chat): ["腾讯的广告涨价不难，视频号还有很多空位。", ""],
        str(ours): ["腾讯的广告涨价已经到头了，加载率接近上限。", ""],
        str(abroad): [ENGLISH[1], CHINESE[1]],
    }
    shown = _evidence(settings, company["id"])
    assert all(line in shown for line in ("腾讯的广告涨价不难，视频号还有很多空位。", "加载率接近上限。", CHINESE[1]))
    assert f'<small class="said-en" lang="en">{ENGLISH[1]}</small>' in shown
    assert "换了负责人" not in shown and "搬了一层楼" not in shown

    # 再跑一遍还是这几句。
    capsys.readouterr()
    assert theses_mod.main(command) == 0
    conn.commit()
    assert theses_mod.stored(conn, company["id"])["theses"][0]["said"] == said

    # 分歧那句话没了，不认同的两位照那句话挑的不摆，也不再替他们挑；认同的李四照论点挑，还是这一句。
    conn.execute("UPDATE company_theses SET theses = jsonb_set(theses, '{0,disagreement}', '\"\"')")
    conn.commit()
    shown = _evidence(settings, company["id"])
    assert "视频号还有很多空位。" in shown and CHINESE[1] not in shown and "加载率接近上限。" not in shown
    capsys.readouterr()
    assert theses_mod.main(command) == 0
    conn.commit()
    assert theses_mod.stored(conn, company["id"])["theses"][0]["said"] == {str(chat): said[str(chat)]}
    assert "换了 1 句" in capsys.readouterr().out


def test_a_quote_about_something_else_gives_way_without_a_disagreement(told, conn, settings, small_model):
    """没写分歧的论点，摆着的原话讲的是别的事，也换；已经在说这件事的不动，没有够像的不硬摆。"""
    company, chat, ours, abroad = told
    conn.execute(
        "UPDATE company_theses SET theses = jsonb_set(jsonb_set(jsonb_set(theses, '{0,disagreement}', '\"\"'),"
        " '{0,for}', %s), '{0,against}', '[]')", (json.dumps([chat, ours, abroad]),))
    conn.commit()
    before = _evidence(settings, company["id"])
    assert "腾讯的广告团队换了负责人" in before and "加载率接近上限。" not in before
    sources = {source.id: source for source in load_sources(settings.sources_path)}
    changed = {one["ref"]: one for one in theses_mod.find_quotes(conn, settings, company, sources)}
    assert changed[ours]["now"] == "腾讯的广告团队换了负责人。" and changed[ours]["claim"] == "腾讯的广告涨价还有空间"
    assert set(changed) == {chat, ours, abroad}
    after = _evidence(settings, company["id"])
    assert all(line in after for line in ("加载率接近上限。", "视频号还有很多空位。", CHINESE[1]))
    assert "换了负责人" not in after

    # 摆着的那句已经在说这件事：不换。挑不出够像的：照旧。
    conn.execute("UPDATE company_views SET quote = %s WHERE article_id = %s", (changed[ours]["quote"], ours))
    conn.commit()
    assert ours not in {one["ref"] for one in theses_mod.find_quotes(conn, settings, company, sources)}
    rerank.use_scorer(lambda _question, passages, _within: lambda: [4.0 if "涨价" in one else -3.0 for one in passages])
    assert theses_mod.find_quotes(conn, settings, company, sources) == []


def test_the_same_sentence_is_not_shown_twice_under_one_argument(told, conn, settings, small_model):
    """同一个人把一句话写进了两篇：另一篇已经摆着的，这一篇不再摆一遍。"""
    _company, chat, ours, _abroad = told
    same, other = "腾讯的广告涨价已经到头了，加载率接近上限。", "腾讯的广告团队换了负责人。"
    views = [{"article_id": ref, "speaker": "", "author": ""} for ref in (chat, ours)]
    thesis = {"title": "腾讯的广告涨价到头了", "for": [chat, ours],
              "evidence": [f"v{chat}：{same}", f"v{ours}：{other}"]}
    assert claim_quotes.find(conn, settings, [thesis], views) == []
    thesis["evidence"] = [f"v{ours}：{other}"]
    assert [one["quote"] for one in claim_quotes.find(conn, settings, [thesis], views) if one["ref"] == ours] == [same]


def test_quotes_stay_as_they_are_without_the_small_model(told, conn, settings):
    company, *_ = told
    sources = {source.id: source for source in load_sources(settings.sources_path)}
    assert theses_mod.find_quotes(conn, settings, company, sources) == []
    assert "said" not in theses_mod.stored(conn, company["id"])["theses"][0]


def test_new_arguments_get_their_sentences_right_away(told, conn, settings, small_model, monkeypatch):
    company, chat, ours, abroad = told
    raw = theses_mod.stored(conn, company["id"])["theses"]
    monkeypatch.setattr(theses_mod, "MIN_VIEWS", 3)
    monkeypatch.setattr(theses_mod, "chat", lambda *_args, **_kwargs: (json.dumps({"theses": raw}), "grok-test"))
    sources = {source.id: source for source in load_sources(settings.sources_path)}
    assert theses_mod.build(conn, settings, company, sources) == 1
    assert set(theses_mod.stored(conn, company["id"])["theses"][0]["said"]) == {str(chat), str(ours), str(abroad)}
    assert claim_quotes.claims(raw[0]["disagreement"])[abroad] == "涨不动"


def test_an_update_leaves_the_sentences_already_picked(told, conn, settings, small_model, monkeypatch):
    """夜里更新一条论点：要替它说的话没变的几篇，早先挑的留着（有的是人挑的）；分歧里说法改了的那一篇重挑。"""
    company, chat, ours, abroad = told
    before = theses_mod.stored(conn, company["id"])["theses"][0]
    by_hand = {str(ref): ["照原文手挑的一句。", ""] for ref in (chat, ours, abroad)}
    conn.execute("UPDATE company_theses SET theses = %s WHERE company_id = %s",
                 (json.dumps([{**before, "said": by_hand}]), company["id"]))
    conn.commit()
    changed = {"no": 1, "sources": [{"id": f"v{chat}", "side": "support"}],
               "disagreement": before["disagreement"].replace(
                   f"、v{abroad}认为涨不动", f"认为涨不动；v{abroad} 认为位置卖满了，腾讯的广告涨价涨不动")}
    monkeypatch.setattr(theses_mod, "fresh", lambda _row, _views: {chat})
    monkeypatch.setattr(theses_mod, "chat", lambda *_args, **_kwargs: (json.dumps({"theses": [changed]}), "grok-test"))
    sources = {source.id: source for source in load_sources(settings.sources_path)}
    assert theses_mod.update(conn, settings, company, sources) == 1
    said = theses_mod.stored(conn, company["id"])["theses"][0]["said"]
    assert said == {**by_hand, str(abroad): [ENGLISH[1], CHINESE[1]]}


def test_what_others_wrote_in_a_posted_picture_is_not_picked(conn, settings, small_model):
    """他贴的图里别人的文章、网友说的，说得再像也不挑；他自己在图里说的可以挑。"""
    company = conn.execute("SELECT id FROM companies WHERE name_zh = '腾讯'").fetchone()["id"]
    owner = conn.execute("SELECT author FROM sources WHERE id = 'fangwei-zsxq'").fetchone()["author"]
    body = "腾讯今年的广告团队很忙。"
    page, reader = "腾讯的广告涨价，加载率还有一倍空间。", "腾讯的广告涨价，视频号最有空间。"
    his = "腾讯的广告涨价要等明年。"
    post = conn.execute(
        "INSERT INTO articles (source_id, external_id, content_hash, title, published_at, body_md, body_text)"
        " VALUES ('fangwei-zsxq', 'posted', 'posted', '随手记', '2026-05-05 12:00+08', %s, %s) RETURNING id",
        (body, body),
    ).fetchone()["id"]
    blocks = [{"type": "text", "text": page}, {"type": "message", "speaker": "王小明", "text": reader},
              {"type": "message", "speaker": owner, "text": his}]
    conn.execute("INSERT INTO article_images (article_id, source_id, original_ref, storage_path, content_hash)"
                 " VALUES (%s, 'fangwei-zsxq', 'a.png', 'a.png', 'posted-1')", (post,))
    conn.execute("INSERT INTO image_texts (content_hash, engine, text, units) VALUES ('posted-1', 'test', '', %s)",
                 (json.dumps({"kind": "chat", "blocks": blocks}),))
    conn.execute(
        "INSERT INTO article_chunks (article_id, ord, body, lang) VALUES (%s, 0, %s, ''), (%s, 20000, %s, 'ocr')",
        (post, body, post, f"{page}\n王小明：{reader}\n{owner}：{his}"))
    _view(conn, post, company, "腾讯的广告涨价要等明年", body)
    thesis = {"title": "腾讯的广告还能涨价", "disagreement": f"v{post} 认为腾讯的广告涨价要等明年",
              "evidence": [f"v{post}：{body}"]}
    views = [{"article_id": post, "speaker": "", "author": owner}]
    changed = claim_quotes.find(conn, settings, [thesis], views)
    assert [one["quote"] for one in changed] == [his] and thesis["said"] == {str(post): [his, ""]}
