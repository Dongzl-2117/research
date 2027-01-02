"""出处对准：话写在隔壁那一段的，改标隔壁那一段；两段都沾边的不动。"""

from researchlib.company_page.aim import aim

TEXTS = {
    3: "店里的货一年换八次，供应商的钱六十天才付。",
    4: "王小明说，他最怕的是店长不敢开口要货，所以每周都去仓库站一天。",
    5: "会员费占了利润的七成，商品几乎按成本卖。",
    8: "这一季的同店收入比去年多 17.5%，店长们拿到了奖金。",
    9: "同店收入同比增长的主因是新开的仓库离店更近，送货更勤。另有 1,200 个新供应商进场。",
}


def _passage(at: int, article: int = 7) -> dict:
    return {"article_id": article, "ord": at, "title": "仓库", "date": "2026-01-01", "text": TEXTS[at]}


def _aim(para: str, *cited: int):
    body = {"lead": ["开头。"], "sections": [{"kind": "blocks", "title": "公司分析", "items": [
        {"key": "moat", "title": "护城河", "parts": [{"head": "", "paras": [para]}]}]}]}
    sources = {f"/articles/7?chunk={at}": _passage(at) for at in cited}
    done, known, moves = aim(body, sources, lambda keys: {(7, at): _passage(at) for at in TEXTS})
    assert body["sections"][0]["items"][0]["parts"][0]["paras"] == [para]  # 原来的一份不动
    return done["sections"][0]["items"][0]["parts"][0]["paras"][0], known, moves


def test_a_line_written_in_the_next_passage_points_there():
    said, known, moves = _aim(
        "货一年换八次[](/articles/7?chunk=3)，店长不敢开口要货是王小明最怕的[](/articles/7?chunk=3)。", 3)
    assert said == "货一年换八次[](/articles/7?chunk=3)，店长不敢开口要货是王小明最怕的[](/articles/7?chunk=4)。"
    assert "/articles/7?chunk=4" in known and len(moves) == 1


def test_a_line_in_its_own_words_stays():
    para = "它靠压低加价率留住顾客[](/articles/7?chunk=3)。"
    assert _aim(para, 3)[0] == para


def test_a_passage_already_cited_is_not_cited_twice():
    para = "会员费占利润七成，商品按成本卖[](/articles/7?chunk=4)[](/articles/7?chunk=5)。"
    assert _aim(para, 4, 5)[0] == para


def test_an_address_that_now_holds_another_passage_is_left_alone():
    """文章重切过：页面上的 chunk=4 现在是第 5 段，别把第 4 段认成它。"""
    para = "会员费占利润七成[](/articles/7?chunk=4)，店长不敢开口要货是王小明最怕的[](/articles/7?chunk=3)。"
    body = {"lead": [para], "sections": []}
    sources = {"/articles/7?chunk=4": _passage(5), "/articles/7?chunk=3": _passage(3)}
    done, _, moves = aim(body, sources, lambda keys: {(7, at): _passage(at) for at in TEXTS})
    assert done["lead"] == [para] and moves == []


def test_the_passage_with_the_figure_is_not_given_up():
    """隔壁那一段词更像，可 17.5% 只写在标着的这一段里。"""
    para = "同店收入同比增长 17.5%，主因是新开的仓库离店更近、送货更勤[](/articles/7?chunk=8)。"
    assert _aim(para, 8)[0] == para


def test_a_line_with_figures_from_both_passages_points_to_both():
    para = "同店收入多 17.5%，主因是新开的仓库离店更近、送货更勤，1200 个新供应商进场[](/articles/7?chunk=8)。"
    said, _, moves = _aim(para, 8)
    assert said.endswith("[](/articles/7?chunk=8)[](/articles/7?chunk=9)。") and len(moves) == 1
