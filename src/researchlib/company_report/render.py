"""公司页「报告」一页要的东西：正文排成 HTML，出处的小数字直接链到原文那一段，一份目录，最后列出处。

只读表，不调模型。
"""

from __future__ import annotations

import html
import re

from markupsafe import Markup

from researchlib.company_report import store
from researchlib.company_report.write import polish
from researchlib.snippets import answer_html

_CITE_LINK = re.compile(r'<a class="cite" href="#c-(\d+)">')
_H2 = re.compile(r"<h2>(.*?)</h2>", re.S)
_TAGS = re.compile(r"<[^>]+>")


def present(conn, row: dict, zone: str) -> dict:
    """{"html", "toc", "sources", "written", "id"}。出处的文章重切过的，链到现在那一段（store.links）。"""
    from researchlib.web.present import format_date

    cited = store.links(conn, row)
    by_number = {str(item["n"]): item for item in cited}
    # 第 4 版以前写成的报告里有「。 下一句」这样的空格、混着“”：显示时统一。
    body = str(answer_html(polish(row["body"]), cited))

    def link(match: re.Match) -> str:
        item = by_number.get(match.group(1))
        if item is None:
            return match.group(0)
        label = f"{item['author']} {item['date']}《{item['title']}》"
        return f'<a class="cite" href="{html.escape(item["url"])}" title="{html.escape(label)}">'

    body = _CITE_LINK.sub(link, body)
    toc = []

    def anchor(match: re.Match) -> str:
        toc.append({"id": f"r-{len(toc) + 1}", "label": html.unescape(_TAGS.sub("", match.group(1))).strip()})
        return f'<h2 id="{toc[-1]["id"]}">{match.group(1)}</h2>'

    body = _H2.sub(anchor, body)
    return {
        "id": row["id"],
        "html": Markup(body),
        "toc": toc,
        "sources": cited,
        "written": format_date(row["created_at"], zone),
    }
