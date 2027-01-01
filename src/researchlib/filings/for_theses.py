"""夜里更新「主要论点」时，公司自己登的带上哪几行（``theses.update``）。

作者的文章看不到的，论点就一直停在作者最后写到的那天：公司登了收购完成、提价、换人，出了新一季的财报，论点里还写着早先的
数。12-26 照公司登的手改过 60 条。给模型的只有已经剪好的几句，不带财报正文：近半年的公告各一行（标题，底下那一句），
最近一份财报的收入和净利润，还有页面上正摆在那条论点底下的「公司说」。一家多一两千 token。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date, timedelta

from researchlib.filings import UPDATE, books, on_theses
from researchlib.filings.in_their_words import latest

RECENT, MOST = timedelta(days=183), 12
LINE = 220


def lines(conn, company: Mapping, theses: Sequence[Mapping], zone: str, today: date) -> list[str]:
    """一件一行，写明哪天登的、哪一份里说的。没有的交回空的。"""
    from researchlib.web import filing_brief
    from researchlib.web.present import day_key

    company_id = int(company["id"])
    found = []
    for paper in books.papers(conn, company_id=company_id):
        day = day_key(paper.published_at, zone)
        # 标题还只是「腾讯公告（2026年11月12日）」的，没写说的是什么事（headlines）。
        if f"{UPDATE}（" in paper.title and "，" in paper.title and day >= (today - RECENT).isoformat():
            found.append(f"{day} {paper.title}：{paper.lead}"[:LINE].rstrip("："))
    found = found[:MOST]
    filings = books.load(conn, company_id=company_id)
    if filings and (grew := filing_brief.results(filings[0])):
        found.append(f"{day_key(filings[0].published_at, zone)} {filings[0].title}：{grew}")
    row = latest(conn, company_id, table=on_theses.TABLE)
    numbers = {one["title"]: number for number, one in enumerate(theses, start=1)}
    for one in (row or {"words": ()})["words"]:
        if number := numbers.get(one["name"]):
            said = (one.get("zh") or one["said"])[:LINE]
            found.append(f"第 {number} 条底下摆着的，出自{one.get('title', '财报')}：{said}")
    return found
