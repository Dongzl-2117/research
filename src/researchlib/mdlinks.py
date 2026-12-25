"""飞书导出的相对 .md 链接。

正文里大量 `[标题](标题__token.md)`。渲染后浏览器把它接到 `/articles/<当前 id>/` 后面，
路由只接受数字 id，于是 422。这里在 `render_body` 之后、`stamp_paragraph_ids` 之前，
按同一来源的 external_id 改成 `/articles/<id>`。对不上的去掉链接，留下文字和「未收录」。

external_id 是归档里的相对路径（飞书是 `docs/<文件名>.md`）。文件名对不上时，再用
`__token` 后缀做唯一匹配。http(s)、站内绝对路径和 `#锚点` 不动。

Stratechery 的 external_id 是 frontmatter 里的 `2015/aggregation-theory`，不带 `.md`；正文里指向
别篇的链接是相对这一篇所在目录（`raw_meta.parent`，比如 `2016`）写的 `../2015/aggregation-theory.md`。
按目录接上、去掉 `../` 和 `.md` 再找，库里有的就连到那一篇。以前一律标「未收录」。

写着完整网址的也认（`MdIndex.page`）：Stratechery 的归档只把导出时收着的几篇写成相对链接，公众号文章互相引的全是
微信的地址。库里有那一篇的，点开就在站内看，有译文、摘要和旁边的问法；没有的照旧去原来的网站。
Stratechery 会员源里写的是它自己的跳转地址，先换成问到的去向（`link_targets.py`），再照上面的认。
"""

from __future__ import annotations

import html as html_lib
import posixpath
import re
from collections.abc import Sequence

from markupsafe import escape

from researchlib import link_targets
from researchlib.article_layout import mark_unavailable_tables, readable_headings
from researchlib.render import canonical_body_html
from researchlib.translate.pair import stamp_paragraph_ids
from researchlib.wechat_crawl import SN, own_sn

_FENCE = re.compile(r"```.*?```", re.S)
_MD_LINK = re.compile(r"(?<!!)\[(?:[^\[\]]*)\]\(\s*<?([^)\s>]+)>?")
_REF_DEF = re.compile(r"(?m)^[ \t]{0,3}\[[^\]]+\]:[ \t]*<?([^\s>]+)>?")
_HTML_HREF = re.compile(r"""(?i)\bhref\s*=\s*["']([^"']+)["']""")
_A_TAG = re.compile(r"<a\b([^>]*)>(.*?)</a>", re.I | re.S)
_HREF_ATTR = re.compile(r"""\bhref\s*=\s*(["'])(.*?)\1""", re.I | re.S)
_TOKEN = re.compile(r"__([A-Za-z0-9]{4,})$")
_MD_SUFFIX = re.compile(r"\.(?:md|markdown)$", re.I)
_TAG = re.compile(r"<[^>]+>")
# 完整网址里认得出是哪一篇的两种：Stratechery 的「年/名字」就是 external_id；公众号文章认 sn，写在归档头里。
_OWN_PAGE = re.compile(r"https?://(?:www\.)?stratechery\.com/(\d{4}/[\w-]+)/?(?:[?#].*)?", re.I | re.S)
_WECHAT_PAGE = re.compile(r"https?://mp\.weixin\.qq\.com/s\?[^\s\"'<>)]*?\bsn=([0-9a-f]{32})", re.I)
# 归档头里的 sn 在正文开头这么多个字里（12-25 数过，3,810 篇都在前 200 个字）。多取一倍，查一次晚点就慢一倍。
_HEAD_CHARS = 500


def filename_token(name: str) -> str | None:
    base = (name or "").rsplit("/", 1)[-1]
    base = re.sub(r"\.(?:md|markdown)$", "", base, flags=re.I)
    match = _TOKEN.search(base)
    return match.group(1) if match else None


def relative_md_path(href: str) -> str | None:
    """相对 .md 路径。http(s)、`//`、`/`、`#` 开头的返回 None。"""
    raw = html_lib.unescape((href or "").strip())
    if not raw or raw.startswith(("#", "/", "?")):
        return None
    lowered = raw.lower()
    if lowered.startswith(("http://", "https://", "mailto:", "javascript:", "//", "data:")):
        return None
    path = raw.split("#", 1)[0].split("?", 1)[0].strip().strip("<>")
    path = path.replace("\\", "/")
    while path.startswith("./"):
        path = path[2:]
    if not path.lower().endswith((".md", ".markdown")):
        return None
    return path


def relative_md_hrefs(html: str) -> list[str]:
    """渲染结果里仍指向相对 .md 的 href。回归测试用。"""
    found = []
    for _quote, href in _HREF_ATTR.findall(html or ""):
        if relative_md_path(href) is not None:
            found.append(href)
    return found


def iter_link_targets(text: str) -> list[str]:
    """Markdown / HTML 里的链接目标，按出现顺序。代码块里的不算。"""
    cleaned = _FENCE.sub(" ", text or "")
    found: list[tuple[int, str]] = []
    for pattern in (_MD_LINK, _REF_DEF, _HTML_HREF):
        for match in pattern.finditer(cleaned):
            href = match.group(1).strip()
            if href:
                found.append((match.start(), href))
    found.sort(key=lambda item: item[0])
    return [href for _pos, href in found]


def _unique(ids: list[int]) -> int | None:
    found = list(dict.fromkeys(ids))
    if len(found) == 1:
        return found[0]
    return None


class MdIndex:
    """同一来源的 external_id → 文章 id。by_sn：公众号文章的 sn → 文章 id。targets：会员源的跳转地址 → 它去的网址。"""

    def __init__(self, rows, by_sn: dict[str, int] | None = None, targets: dict[str, str] | None = None) -> None:
        self.by_sn = by_sn or {}
        self.targets = targets or {}
        self.by_external: dict[str, int] = {}
        self.by_name: dict[str, list[int]] = {}
        self.by_token: dict[str, list[int]] = {}
        self.by_token_fold: dict[str, list[int]] = {}
        # 去掉 .md 以后的路径和文件名：external_id 不带 .md、链接带 .md 的（Stratechery）也对得上。
        self.by_stem: dict[str, list[int]] = {}
        self.by_stem_name: dict[str, list[int]] = {}
        for row in rows:
            external_id = str(row["external_id"])
            article_id = int(row["id"])
            self.by_external.setdefault(external_id, article_id)
            name = external_id.rsplit("/", 1)[-1]
            self.by_name.setdefault(name.casefold(), []).append(article_id)
            stem = _MD_SUFFIX.sub("", external_id)
            self.by_stem.setdefault(stem, []).append(article_id)
            self.by_stem_name.setdefault(stem.rsplit("/", 1)[-1].casefold(), []).append(article_id)
            token = filename_token(name)
            if token:
                self.by_token.setdefault(token, []).append(article_id)
                self.by_token_fold.setdefault(token.casefold(), []).append(article_id)

    def landing(self, href: str) -> str:
        """跳转地址换成它去的网址，别的原样交回。"""
        return self.targets.get(href.strip(), href)

    def page(self, href: str) -> int | None:
        """完整网址写的是库里的哪一篇。"""
        href = html_lib.unescape((href or "").strip())
        if match := _OWN_PAGE.fullmatch(href):
            return self.by_external.get(match[1].lower())
        if match := _WECHAT_PAGE.match(href):
            return self.by_sn.get(match[1].lower())
        return None

    def resolve(self, href: str, parent: str = "") -> int | None:
        target = relative_md_path(href)
        if not target:
            return None
        name = target.rsplit("/", 1)[-1]
        parent = (parent or "").strip("/")
        candidates: list[str] = []

        def add(value: str) -> None:
            value = value.strip("/")
            if value and value not in candidates:
                candidates.append(value)

        add(target)
        add(name)
        if parent:
            add(f"{parent}/{name}")
            if not target.startswith(parent + "/"):
                add(f"{parent}/{target}")
        for key in candidates:
            found = self.by_external.get(key)
            if found is not None:
                return found
        by_name = _unique(self.by_name.get(name.casefold(), []))
        if by_name is not None:
            return by_name
        # 「../2015/aggregation-theory.md」接在这一篇的目录「2016」后面是「2015/aggregation-theory.md」。
        joined = posixpath.normpath(posixpath.join(parent, target))
        while joined.startswith("../"):
            joined = joined[3:]
        for key in (joined, target):
            by_stem = _unique(self.by_stem.get(_MD_SUFFIX.sub("", key), []))
            if by_stem is not None:
                return by_stem
        by_stem_name = _unique(self.by_stem_name.get(_MD_SUFFIX.sub("", name).casefold(), []))
        if by_stem_name is not None:
            return by_stem_name
        token = filename_token(name)
        if not token:
            return None
        exact = _unique(self.by_token.get(token, []))
        if exact is not None:
            return exact
        return _unique(self.by_token_fold.get(token.casefold(), []))


def load_md_index(conn, source_id: str) -> MdIndex:
    rows = conn.execute(
        """
        SELECT id, external_id
        FROM articles
        WHERE source_id = %s AND duplicate_of IS NULL
        """,
        (source_id,),
    ).fetchall()
    return MdIndex(rows)


def index_for(conn, source_id: str, *texts: str) -> MdIndex | None:
    """改这几段正文里的链接要用的索引。没有指向别篇的链接就不查库，交回 None。"""
    targets = link_targets.known(conn, link_targets.links_in(*texts))
    text = "\n".join([*texts, *targets.values()]).lower()
    index = load_md_index(conn, source_id) if ".md" in text or "stratechery.com/" in text else None
    if targets:
        index = index or MdIndex([])
        index.targets = targets
    # 归档头里写着这一篇自己的地址，不算。
    named = {*_WECHAT_PAGE.findall(text)} - {own_sn(one[:_HEAD_CHARS]) for one in texts}
    if not named:
        return index
    rows = conn.execute(
        "SELECT id, left(body_md, %s) AS head FROM articles WHERE source_id = %s AND duplicate_of IS NULL"
        " AND substring(left(body_md, %s) FROM %s) = ANY(%s)",
        (_HEAD_CHARS, source_id, _HEAD_CHARS, SN.pattern, sorted(named)),
    ).fetchall()
    index = index or MdIndex([])
    index.by_sn = {sn: row["id"] for row in rows if (sn := own_sn(row["head"])) in named}
    return index


def rewrite_relative_md_links(html: str, index: MdIndex, parent: str = "") -> str:
    """把指向库里别篇的 `<a href>` 改成文章页。对不上的，相对 .md 留下文字、标「未收录」，完整网址不动。"""

    def replace(match: re.Match[str]) -> str:
        attrs, inner = match.group(1), match.group(2)
        href_match = _HREF_ATTR.search(attrs)
        if href_match is None:
            return match.group(0)
        href = index.landing(href_match.group(2))
        relative = relative_md_path(href) is not None
        article_id = index.resolve(href, parent) if relative else index.page(href)
        if article_id is None and not relative:
            if href == href_match.group(2):
                return match.group(0)
            direct = _HREF_ATTR.sub(lambda _: f'href="{escape(href)}"', attrs, count=1)
            return f"<a{direct}>{inner}</a>"
        if article_id is None:
            label = _TAG.sub("", inner).strip()
            if not label:
                name = (relative_md_path(href) or "").rsplit("/", 1)[-1]
                label = str(escape(name))
                return f'{label}<span class="doc-missing">未收录</span>'
            return f'{inner}<span class="doc-missing">未收录</span>'
        new_attrs = _HREF_ATTR.sub(f'href="/articles/{article_id}"', attrs, count=1)
        return f"<a{new_attrs}>{inner}</a>"

    return _A_TAG.sub(replace, html)


# 接口给的 markdown 里的链接：[文字](地址) 或 [文字](<带空格的地址>)，可以带 "标题"。图片（前面有「!」）不算。
_MD_INLINE_LINK = re.compile(r"""(?<!!)\[([^\[\]]*)\]\(\s*(?:<([^<>\n]+)>|([^)\s<>]+))(?:\s+"[^"\n]*")?\s*\)""")
_MD_FENCED = re.compile(r"(```.*?```|~~~.*?~~~)", re.S)


# 飞书导出把附件写成带回形针的文件名；本站目前只导入文章和图片。
_FEISHU_PDF_REF = re.compile(r"(?:\.\./assets/[A-Za-z0-9]+\.pdf|feishu-asset://[A-Za-z0-9]+)", re.I)
_PDF_NOTE = "（本站未提供附件）"
_MD_CODE_OR_LINK = re.compile(
    r"^(?P<fence>`{3,}|~{3,})[^\n]*\n[\s\S]*?^(?P=fence)[ \t]*(?=\n|$)"
    r"|(?<!`)(?P<ticks>`+)(?!`)[^\n]*?(?<!`)(?P=ticks)(?!`)"
    r"|(?<![!\\])\[(?P<label>📎[^\]\n]+?\.pdf)\]\((?P<ref>[^()\s]+)\)",
    re.I | re.M,
)


def mark_feishu_pdf_markdown(md: str) -> str:
    """把指向飞书导出目录的 PDF 附件标为不可用，保留文件名和代码中的原样示例。"""
    if "📎" not in md:
        return md

    def replace(match: re.Match[str]) -> str:
        ref = match["ref"]
        return match["label"] + _PDF_NOTE if ref and _FEISHU_PDF_REF.fullmatch(ref) else match[0]

    return _MD_CODE_OR_LINK.sub(replace, md)


def mark_feishu_pdf_html(document: str) -> str:
    """在阅读页最终排版后处理，不改变译文映射使用的原文或引用定位。"""
    if "📎" not in document:
        return document

    def replace(match: re.Match[str]) -> str:
        attrs, inner = match.groups()
        label = _TAG.sub("", inner).strip()
        if not (label.startswith("📎") and label.lower().endswith(".pdf")):
            return match[0]
        href = _HREF_ATTR.search(attrs)
        # sanitize_html 会去掉 feishu-asset:// 的 href，只剩没有目标的 <a>。
        if href and not _FEISHU_PDF_REF.fullmatch(href.group(2)):
            return match[0]
        kept_attrs = _HREF_ATTR.sub("", attrs, count=1).rstrip()
        return f'<span{kept_attrs}>{inner}</span><span class="doc-missing">{_PDF_NOTE}</span>'

    return _A_TAG.sub(replace, document)


def link_markdown_articles(md: str, index: MdIndex, parent: str, base: str) -> str:
    """接口给的 markdown：指向库里别篇的链接换成站内文章的完整地址。相对 .md 的，库里没有就去掉链接、留下文字。

    和文章页同一套找法（``MdIndex.resolve``），读接口的拿到的链接点得开。代码块里的不动。
    """

    def replace(match: re.Match[str]) -> str:
        text, written = match.group(1), match.group(2) or match.group(3)
        href = index.landing(written)
        relative = relative_md_path(href) is not None
        article_id = index.resolve(href, parent) if relative else index.page(href)
        if article_id is None:
            return text if relative else match.group(0).replace(written, href)
        return f"[{text}]({base}/articles/{article_id})"

    pieces = _MD_FENCED.split(md or "")
    return "".join(piece if number % 2 else _MD_INLINE_LINK.sub(replace, piece) for number, piece in enumerate(pieces))


def finish_html(html: str, index: MdIndex | None, parent: str = "") -> str:
    """渲染之后、段落编号之前：先改指向库里别篇的链接，再盖 p-id。"""
    if html and (index or ".md" in html.lower()):
        html = rewrite_relative_md_links(html, index or MdIndex([]), parent)
    return stamp_paragraph_ids(mark_unavailable_tables(readable_headings(html)))


def prepare_body_html(
    body_md: str,
    title: str,
    mapping: dict[str, str],
    fmt: str | None,
    index: MdIndex | None,
    parent: str = "",
    *,
    owners: Sequence[str] = (),
) -> str:
    """owners：评论区只留这些名字（来源作者），见 zsxq_comments.source_owners。"""
    rendered = canonical_body_html(body_md, title, mapping, fmt, owners=owners)
    return finish_html(rendered, index, parent)
