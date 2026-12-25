"""搜索结果、AI 整理里，作者整段引来的话写明引自哪里，引出它的那一句也摆出来。报纸、句子都是编的。"""

import pytest
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from researchlib import ask, ask_forms, cited, quote_blocks
from researchlib.translate.provenance import receipt, source_manifest
from researchlib.web.app import create_app

LEAD = "来自《晨伞报》："
QUOTE = "制伞商的销量只有预期的一半，因为大家一下雨就待在家里，车站里的伞也卖不动。" * 4
CALL = "首席执行官在电话会上说："
SAID = "我们把车站的铺面退掉了一大半，租金省下来，便利店里的伞反而多卖了三成。" * 4
OWN = "所以卖伞这门生意靠的是铺面离雨近，谁的伞离出站口最近，谁就赚得到钱。" * 4
ENGLISH = f"""From the [Morning Umbrella](https://www.morning-umbrella.com/1):

> {"Umbrella makers sold half as many units as expected, since people stay at home when it rains. " * 4}

That is not the whole story. The chief executive said on the call:

> {"We gave up more than half of the shops in stations, and sold a third more in convenience stores. " * 4}

{"So this business is about being close to the rain, and whoever is nearest to the exit makes the money. " * 4}"""


def _receipt() -> dict:
    """和译制时签的一样的回执：叶子段拆开存，外面那层引用只在原文快照里（translate/provenance.py）。"""
    first, quote, call, said, own = (part.lstrip("> ") for part in ENGLISH.split("\n\n"))
    link = '<a href="https://www.morning-umbrella.com/1">{}</a>'
    english = [f"From the {link.format('Morning Umbrella')}:", quote, call, said, own]
    chinese = [f"来自{link.format('《晨伞报》')}：", QUOTE, f"事情没这么简单。{CALL}", SAID, OWN]
    pages = [
        "".join(f"<blockquote><p>{text}</p></blockquote>" if at in (1, 3) else f"<p>{text}</p>"
                for at, text in enumerate(side))
        for side in (english, chinese)
    ]
    return receipt(source_manifest(pages[0]), pages[1])


@pytest.fixture
def article(conn) -> int:
    """一篇英文文章，译文切成三段：引晨伞报的（前面那一句切在上一段里）、引首席执行官的、他自己说的。"""
    number = conn.execute(
        "INSERT INTO articles (source_id, external_id, content_hash, title, published_at, body_md, body_text)"
        " VALUES ('stratechery', 'umbrella', 'umbrella', 'Umbrella Earnings', '2026-03-01 12:00+08', %s, %s)"
        " RETURNING id", (ENGLISH, ENGLISH)).fetchone()["id"]
    conn.execute(
        "INSERT INTO article_translations (article_id, content_hash, body_html, body_text, complete, provenance)"
        " VALUES (%s, 'umbrella', '', '', true, %s)", (number, Jsonb(_receipt())))
    for ord_, body in enumerate((QUOTE, f"事情没这么简单。{CALL}\n{SAID}", OWN)):
        conn.execute("INSERT INTO article_chunks (article_id, ord, body, lang) VALUES (%s, %s, %s, 'zh')",
                     (number, 10000 + ord_, body))
    conn.commit()
    assert quote_blocks.refresh(conn) == (1, 2)
    assert quote_blocks.refresh(conn) == (0, 0)
    return number


def _items(page: str) -> list[str]:
    return page.split('<li class="said"')[1:]


def _one(settings, query: str, text: str) -> str:
    with TestClient(create_app(settings)) as client:
        page = client.get("/search", params={"q": query}).text
    return next(item for item in _items(page) if text[:12] in item)


def test_a_quoted_passage_says_who_it_is_from(settings, article):
    item = _one(settings, "制伞商 销量 预期", QUOTE)
    assert ">Ben Thompson</a><span>文中引自 Morning Umbrella</span>" in item
    # 前面那一句切在上一段里：添在引用的前面。
    words = item.split('<div class="words">', 1)[1]
    assert words.startswith(f"<p>{LEAD}</p><blockquote><p>")


def test_the_line_that_leads_in_is_opened_where_it_is(settings, article):
    item = _one(settings, "便利店里的伞 多卖", SAID)
    assert "<span>文中引自业绩电话会</span>" in item
    words = item.split('<div class="words">', 1)[1]
    assert words.index(CALL) < words.index("<blockquote>") < words.index("我们把车站的铺面")
    assert item.count(CALL) == 1


def test_his_own_words_are_left_alone(settings, article):
    item = _one(settings, "卖伞这门生意 铺面离雨近", OWN)
    assert "文中" not in item and "<blockquote>" not in item


def test_an_answer_says_it_too(conn, settings, article):
    citation = {
        "n": 1, "article_id": article, "ord": 10000, "source_id": "stratechery", "title": "Umbrella Earnings",
        "author": "Ben Thompson", "date": "2026-03-01", "heading": "", "text": QUOTE, "cited": True,
        "url": f"/articles/{article}?chunk=10000"}
    cut = QUOTE[: len(QUOTE) // 4]
    arranged = {"lead": "下雨大家就待在家里，伞卖不动[1]。",
                "groups": [{"title": "伞为什么卖不动", "cuts": [{"n": 1, "text": cut, "key": cut[:12], "zh": ""}]}]}
    scope = {"form": ask_forms.clean("free", {"question": "伞为什么卖不动"}), "source_ids": ["stratechery"]}
    made = conn.execute(
        "INSERT INTO llm_answers (question, scope, answer, citations, model, status, stats)"
        " VALUES ('伞为什么卖不动', %s, '编的', %s, 'synthetic', 'done', %s) RETURNING id",
        (Jsonb(scope), Jsonb([citation]), Jsonb({
            "version": ask_forms.VERSION, "arranged": arranged,
            "llm": {"provider": settings.llm_provider, "effort": "high"}})),
    ).fetchone()["id"]
    conn.commit()
    with TestClient(create_app(settings)) as client:
        [item] = _items(client.get(f"/ask/{made}").text)
    assert "<span>文中引自 Morning Umbrella</span>" in item and f"<p>{LEAD}</p><blockquote>" in item


def test_the_ai_reads_who_said_it(conn, article):
    """交给 AI 的资料里，引来的几行行首写明引自哪里；补上前后文，前后文里引来的也认得出。"""
    item = {"article_id": article, "before": "", "text": OWN, "after": ""}
    ask._mark_quoted(conn, [item])
    assert item["quoted"] == [] and ask._with_marks(item, "text") == OWN
    item["before"] = f"{QUOTE}\n事情没这么简单。{CALL}\n{SAID}"
    ask._mark_quoted(conn, [item])
    assert [one["from"] for one in item["quoted"]] == ["文中引自 Morning Umbrella", "文中引自业绩电话会"]
    told = ask._with_marks(item, "before").split("\n")
    assert told == [f"〔文中引自 Morning Umbrella〕{QUOTE}", f"事情没这么简单。{CALL}", f"〔文中引自业绩电话会〕{SAID}"]
    assert ask._with_marks(item, "text") == OWN


def test_the_api_says_which_lines_are_quoted(settings, article):
    with TestClient(create_app(settings)) as client:
        for level in ("chunk", "passage"):
            found = client.get("/api/v1/search", params={"q": "便利店里的伞 多卖", "level": level}).json()["passages"]
            said = next(one for one in found if SAID in one["text"])
            assert {"from": "文中引自业绩电话会", "starts": SAID[:quote_blocks.STARTS]} in said["quoted"], level
            assert not any(one["starts"] in CALL for one in said["quoted"]) and said["author"] == "Ben Thompson"
            assert all(one["quoted"] == [] for one in found if one["text"] == OWN)


HIS = "Umbrella makers make all of their money in the week before a storm."


@pytest.mark.parametrize(("title", "day", "body", "his"), [
    ("Umbrella Week", "2026-01-05", f"So it goes. {HIS}2 Nobody looks at the price.", True),
    # 归档导出时一条引文写两遍，后一遍没有「>」：不是他写的。
    ("Umbrella Week", "2026-01-05", f"From the paper.\n\n> {HIS}\n\n{HIS}\n\nSo it goes.", False),
    # 引用的格式丢了，只剩停在冒号上的那一句。
    ("Umbrella Week", "2026-01-05", f"From the paper:\n\n{HIS}\n\nSo it goes.", False),
    # 采访里受访的人说的；登得比这篇晚的。
    ("An Interview with Mary Nelson About Umbrellas", "2026-01-05", HIS, False),
    ("Umbrella Week", "2026-04-05", HIS, False),
])
def test_it_is_his_when_he_wrote_it_himself_before(conn, article, title, day, body, his):
    """同一句他更早在正文里写过，链接指到哪里都是他引自己的话：搜索页和公司页上的「原话」同一个认法。"""
    lead = "From the [Morning Umbrella](https://www.morning-umbrella.com/2):"
    ids = [
        conn.execute(
            "INSERT INTO articles (source_id, external_id, content_hash, title, published_at, body_md, body_text)"
            " VALUES ('stratechery', %s, %s, %s, %s, %s, %s) RETURNING id",
            (name, name, name, when, text, text)).fetchone()["id"]
        for name, when, text in ((title, day, body), ("Rain", "2026-03-02", f"{lead}\n\n> {HIS}"))
    ]
    page = (f'<p>From the <a href="https://www.morning-umbrella.com/2">Morning Umbrella</a>:</p>'
            f"<blockquote><p>{HIS}</p></blockquote>")
    conn.execute(
        "INSERT INTO article_translations (article_id, content_hash, body_html, body_text, complete, provenance)"
        " VALUES (%s, 'Rain', '', '', true, %s)", (ids[1], Jsonb(receipt(source_manifest(page), page))))
    assert quote_blocks.refresh(conn) == (1, 0 if his else 1)
    [credit] = quote_blocks.marks(conn, [(ids[1], HIS)])
    label = "" if his else "文中引自 Morning Umbrella"
    assert [one["from"] for one in credit] == [label] * (not his)
    assert cited.label(conn, HIS, {"id": ids[1], "source_id": "stratechery", "body_md": f"{lead}\n\n> {HIS}"}) == label
