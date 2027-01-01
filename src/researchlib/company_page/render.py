"""把存着的一份公司页排成模板要的样子：段落里的出处换成小数字，每一块自己从 1 编起。只读表，不调模型。"""

from __future__ import annotations

from collections.abc import Mapping

from markupsafe import Markup, escape

from researchlib.company_page import store
from researchlib.web.present import format_date


class _Notes:
    """一块里的出处编号：同一个地址用同一个号。"""

    def __init__(self, places: Mapping[str, Mapping]):
        self.places = places
        self.numbers: dict[str, int] = {}

    def html(self, text: str) -> Markup:
        out, at = Markup(""), 0
        for match in store.LINK.finditer(text):
            words, url = match.groups()
            out += text[at:match.start()] + escape(words) + self._mark(url)
            at = match.end()
        return out + text[at:]

    def _mark(self, url: str) -> Markup:
        number = self.numbers.setdefault(url, len(self.numbers) + 1)
        place = self.places.get(url) or {"url": url, "title": ""}
        return Markup('\u2060<sup><a href="{}" title="{}">{}</a></sup>').format(
            place["url"], place["title"] or "看原文", number)


def _words(paras: list[str]) -> int:
    return sum(len(store.LINK.sub(r"\1", text)) for text in paras)


def _block(item: Mapping, places: Mapping, spare: str) -> dict:
    notes = _Notes(places)
    paras = [text for part in item["parts"] for text in part["paras"]]
    filings = item.get("filings") or []
    quotes = item.get("quotes") or []
    about = [f"{max(100, round(_words(paras), -2))} 字"]
    if filings:
        about.append(f"财报原文 {len(filings)} 处")
    if quotes:
        about.append(f"作者原文 {len(quotes)} 段")
    return {
        "key": item.get("key") or spare,
        "title": item["title"],
        "about": about,
        "preview": store.LINK.sub(r"\1", paras[0])[:220],
        "parts": [{"head": part.get("head") or "", "paras": [notes.html(text) for text in part["paras"]]}
                  for part in item["parts"]],
        "filings": [{**one, "href": _now(store.filing_url(one), places)} for one in filings],
        "quotes": [{**one, "href": _now(one["url"], places), "words": sum(map(len, one["paras"]))} for one in quotes],
    }


def _now(url: str, places: Mapping) -> str:
    return places[url]["url"] if url in places else url


def present(conn, row: Mapping, zone: str, *, authors: Mapping[str, Mapping], shelf: Mapping | None) -> dict:
    """页面要的一份。authors 是每位作者的态度图和条数（company_brief.author_briefs 的行），shelf 是财报账本的几年。"""
    body, places = row["body"], store.current(conn, row)
    sections = []
    for at, section in enumerate(body["sections"], start=1):
        kind = section["kind"]
        made = {"kind": kind, "title": section["title"], "id": f"s-{at}"}
        if kind == "blocks":
            made["items"] = [_block(item, places, f"s-{at}-{n}") for n, item in enumerate(section["items"], start=1)]
        elif kind == "voices":
            made["items"] = []
            for item in section["items"]:
                notes = _Notes(places)
                made["items"].append({"author": item["author"], "row": authors.get(item["author"]),
                                      "paras": [notes.html(text) for text in item["paras"]]})
        elif kind == "picks":
            made["items"] = section["items"]
        else:
            notes = _Notes(places)
            made["notes"] = [{"head": note["head"], "paras": [notes.html(text) for text in note["paras"]]}
                             for note in section.get("notes") or []]
            made["table"] = {key: section[key] for key in ("unit", "columns", "rows")} if section.get("rows") else None
            made["shelf"] = None if made["table"] else shelf
        sections.append(made)
    lead = _Notes(places)
    return {"id": row["id"], "lead": [lead.html(text) for text in body["lead"]], "sections": sections,
            "written": format_date(row["created_at"], zone)}
