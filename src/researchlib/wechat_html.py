"""公众号文章页（或极致了返回的正文 HTML）转成归档用的 Markdown。

原文页 mp.weixin.qq.com/s?… 的正文在 ``<div id="js_content">`` 里：一层层 section、span 包着 p，
图片是懒加载的 ``<img data-src=…>``。这里按出现顺序取文字和图片：段落、标题、列表项、引用、表格行各成一段，
``<br>`` 也断成两段；加粗留成 ``**…**``，链接留成 ``[文字](地址)``；脚本、样式、音视频卡片不要。
图片留公众号图床的地址，入库后由 ``research-fetch-images`` 下载到本地。

有的页面没有这一块，或者它是空的，正文写在脚本里，见 ``_from_script``：图片消息（几张图配一段话，晚点的
「小数据」就是），和分享别的号一篇文章的那种。
"""

from __future__ import annotations

import re
from collections import Counter
from html import unescape
from html.parser import HTMLParser

_BLOCK = frozenset(
    {
        "p",
        "div",
        "section",
        "article",
        "header",
        "footer",
        "center",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "li",
        "ul",
        "ol",
        "blockquote",
        "figure",
        "figcaption",
        "table",
        "tr",
        "pre",
        "dl",
        "dt",
        "dd",
        "hr",
    }
)
# 这些标签连里面的东西一起不要：脚本、样式，和公众号的音频、视频、小程序卡片。
_SKIP = frozenset(
    {"script", "style", "noscript", "template", "svg", "iframe", "mpvoice", "mpvideo", "qqmusic", "mp-miniprogram"}
)
_VOID = frozenset(
    {"img", "br", "hr", "input", "meta", "link", "source", "wbr", "area", "base", "col", "embed", "param", "track"}
)
_HEADING = {"h1": "## ", "h2": "## ", "h3": "### ", "h4": "#### ", "h5": "#### ", "h6": "#### "}
_INVISIBLE = re.compile(r"[​-‍⁠﻿]")
_SPACES = re.compile(r"[ \t\r\f\v 　]+")
_EMPTY_BOLD = re.compile(r"\*\*(\s*)\*\*")
_BOLD = re.compile(r"\*\*(\s*)(.+?)(\s*)\*\*")
# 源码里标签之间的换行缩进会在两个汉字中间留下空格，去掉。
_CJK = r"[　-〿一-鿿＀-￯]"
_CJK_GAP = re.compile(rf"(?<={_CJK}) (?={_CJK})")
# 正文写在脚本里的页面：字在 content_noencode 里，图片消息的图列在 picture_page_info_list 里，都是 JS 的写法。
_PICTURE_LIST = "picture_page_info_list: ["
_SCRIPT_TEXT = re.compile(r"\bcontent_noencode\s*+:\s*+('(?:[^'\\]|\\.)*+')", re.S)
_JS_TOKEN = re.compile(r"""'(?:[^'\\]|\\.)*+'|"(?:[^"\\]|\\.)*+"|[\[\]{}]|\b\w++(?=\s*+:)""", re.S)
_JS_ESCAPE = re.compile(r"\\(?:x([0-9a-fA-F]{2})|u([0-9a-fA-F]{4})|(.))", re.S)
_JS_LETTERS = {"n": "\n", "r": "\r", "t": "\t"}
# <br> 记成这个字符，和源码里的换行（当空格）分开。
_BREAK = "\x00"
_FRAGMENT_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]*")
_HIDDEN = re.compile(r"display\s*:\s*none", re.I)
# 原文页上正文后面的区块。万一正文里有标签没闭合、层数对不上，读到这些也停下，不把二维码、推荐读进来。
_AFTER_CONTENT = frozenset(
    {"js_pc_qr_code", "content_bottom_area", "js_article_bottom_bar", "js_bottom_ad_area", "js_sponsor_ad_area"}
)

# 原文页上没有正文时，页面上的说法 → 原因。
_UNAVAILABLE = (
    ("该内容已被发布者删除", "原文已删除"),
    ("此内容因违规无法查看", "原文因违规无法查看"),
    ("此内容被多人投诉", "原文被投诉，无法查看"),
    ("该公众号已迁移", "公众号已迁移"),
    ("环境异常", "微信要求验证（环境异常）"),
    ("完成验证后即可继续访问", "微信要求验证"),
)


class _Converter(HTMLParser):
    def __init__(self, root_id: str | None, *, index_fragments: bool = False) -> None:
        super().__init__(convert_charrefs=True)
        self.root_id = root_id
        self.active = root_id is None
        self.found = root_id is None
        self.depth = 0
        self.done = False
        self.skip = 0
        self.blocks: list[str] = []
        self.parts: list[str] = []
        self.heading = ""
        self.lists: list[list] = []
        self.quote = 0
        self.links: list[tuple[int, str]] = []
        self.images: list[str] = []
        self.cells = 0
        self.index_fragments = index_fragments
        self.targets: Counter[str] = Counter()
        self.references: set[str] = set()
        self.anchors: dict[str, str] = {}

    # 标签 ------------------------------------------------------------------

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self.done:
            return
        values = {key: (value or "") for key, value in attrs}
        if not self.active:
            if self.root_id and values.get("id") == self.root_id:
                self.active = True
                self.found = True
                self.depth = 0 if tag in _VOID else 1
            return
        if self.root_id and values.get("id") in _AFTER_CONTENT:
            self._flush()
            self.done = True
            return
        if self.root_id and tag not in _VOID:
            self.depth += 1
        if self.skip:
            if tag not in _VOID:
                self.skip += 1
            return
        if tag in _SKIP or (tag not in _VOID and _HIDDEN.search(values.get("style", ""))):
            self.skip = 1
            return
        if tag == "br":
            self.parts.append(_BREAK)
        elif tag == "img":
            self._image(values)
        elif tag in _BLOCK:
            self._flush()
            if tag in _HEADING:
                self.heading = _HEADING[tag]
            elif tag in ("ul", "ol"):
                self.lists.append([tag, 0])
            elif tag == "li" and self.lists:
                self.lists[-1][1] += 1
            elif tag == "blockquote":
                self.quote += 1
            elif tag == "tr":
                self.cells = 0
        elif tag in ("td", "th"):
            if self.cells:
                self.parts.append(" | ")
            self.cells += 1
        elif tag in ("strong", "b"):
            self.parts.append("**")
        elif tag == "a":
            self.links.append((len(self.parts), values.get("href", "")))

        if self.index_fragments or self.anchors:
            names = {values.get("id", "")}
            if tag == "a":
                names.add(values.get("name", ""))
                href = values.get("href", "").strip()
                if self.index_fragments and href.startswith("#"):
                    self.references.add(href[1:])
            for name in sorted(names):
                if self.index_fragments and _FRAGMENT_NAME.fullmatch(name):
                    self.targets[name] += 1
                if name in self.anchors:
                    self.parts.append(self.anchors[name])

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        # <br/>、<img …/>：没有结束标签，不算进层数。
        if tag in _VOID:
            self.handle_starttag(tag, attrs)
            return
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        if self.done or not self.active:
            return
        if self.root_id and tag not in _VOID:
            self.depth -= 1
            if self.depth <= 0:
                self._flush()
                self.done = True
                return
        if self.skip:
            if tag not in _VOID:
                self.skip -= 1
            return
        if tag in ("strong", "b"):
            self.parts.append("**")
        elif tag == "a":
            self._close_link()
        elif tag in _BLOCK:
            self._flush()
            if tag in _HEADING:
                self.heading = ""
            elif tag in ("ul", "ol") and self.lists:
                self.lists.pop()
            elif tag == "blockquote" and self.quote:
                self.quote -= 1

    def handle_data(self, data: str) -> None:
        if not self.active or self.done or self.skip:
            return
        if "\n" in data and not data.strip():
            # 标签之间排版用的换行缩进，不是文字里的空格。
            return
        self.parts.append(data.replace("\r", " ").replace("\n", " "))

    # 内容 ------------------------------------------------------------------

    def _image(self, values: dict[str, str]) -> None:
        url = _image_url(values.get("data-src") or values.get("src") or "")
        if not url:
            return
        self._flush()
        self.images.append(url)
        self.blocks.append(f"{'> ' * self.quote}![]({url})")

    def _close_link(self) -> None:
        if not self.links:
            return
        start, href = self.links.pop()
        text = _clean_line("".join(self.parts[start:]))
        href = href.strip()
        if href.startswith("#") and href[1:] in self.anchors:
            href = "#archive-" + href[1:]
        elif not href.startswith(("http://", "https://")):
            return
        if (
            text
            and _BREAK not in "".join(self.parts[start:])
            and "](" not in text
            and text != href
        ):
            self.parts[start:] = [f"[{text.replace('[', '［').replace(']', '］')}]({href})"]

    def _flush(self, *, final: bool = False) -> None:
        if not self.parts:
            return
        # <li id="…"><p>、<a name="…"></a><h4>：锚点跟到第一段正文，不产生空的列表项或标题。
        if self.anchors and not final and all(not part.strip() or part in self.anchors.values() for part in self.parts):
            return
        text = "".join(self.parts)
        self.parts = []
        self.links = []
        lines = [_clean_line(line) for line in text.split(_BREAK)]
        lines = [line for line in lines if line]
        if not lines:
            return
        prefix = "> " * self.quote
        for index, line in enumerate(lines):
            if self.heading:
                line = self.heading + line.replace("**", "")
            elif index == 0 and self.lists:
                kind, count = self.lists[-1]
                line = (f"{count or 1}. " if kind == "ol" else "- ") + line
            self.blocks.append(prefix + line)

    def finish(self) -> tuple[str, list[str]]:
        self.close()
        self._flush(final=True)
        blocks: list[str] = []
        for block in self.blocks:
            if blocks and blocks[-1] == block and block.startswith("!["):
                continue
            blocks.append(block)
        return "\n\n".join(blocks).strip(), self.images


def _image_url(url: str) -> str:
    """图片地址补全成 https；内嵌的（data:）、认不出的返回空串。"""
    url = url.strip()
    if url.startswith("//"):
        url = "https:" + url
    elif url.startswith("http://mmbiz."):
        url = "https://" + url[len("http://") :]
    return url if url.startswith(("http://", "https://")) else ""


def _clean_line(text: str) -> str:
    text = _INVISIBLE.sub("", text)
    text = _SPACES.sub(" ", text).strip()
    text = _CJK_GAP.sub("", text)
    text = text.replace("****", "")
    text = _EMPTY_BOLD.sub(lambda match: match.group(1), text)
    if text.count("**") % 2:
        # 加粗跨了段落：这一段的开头或结尾只剩半个标记，整段不加粗。
        text = text.replace("**", "")
    text = _BOLD.sub(lambda match: f"{match.group(1)}**{match.group(2)}**{match.group(3)}", text)
    text = text.strip()
    if text.strip("*").strip() == "":
        return ""
    return text


def html_to_markdown(
    html: str, *, root_id: str | None = None, keep_fragment_links: bool = False,
) -> tuple[str, list[str]]:
    """HTML → (Markdown, 按顺序的图片地址)。给了 root_id 时只转那个元素里面的部分。

    转完按阅读页同一套规则接上被切到下一段开头的句读、拼回拆开的年份。
    已经入库的文章不改原文，打开时 ``present_article_text`` 再收一次。
    """
    from researchlib.present_text import rejoin_broken_paragraphs

    parser = _Converter(root_id, index_fragments=keep_fragment_links and "#" in (html or ""))
    parser.feed(html or "")
    markdown, images = parser.finish()
    if parser.index_fragments:
        # 先按同样的正文/可见性规则找目标，避免同名、隐藏、缺失目标产生可点击的空跳转。
        unique = {name for name in parser.references if parser.targets[name] == 1}
        if unique:
            parser = _Converter(root_id)
            parser.anchors = {name: f'<span id="archive-{name}"></span>' for name in unique}
            parser.feed(html or "")
            markdown, images = parser.finish()
    if root_id and not parser.found:
        return "", []
    return rejoin_broken_paragraphs(markdown), images


def _js_text(literal: str) -> str:
    """JS 源码里带引号的一段字：去掉引号，还原 \\x26、\\u4e2d、\\n 这些写法。"""

    def plain(match: re.Match) -> str:
        code = match.group(1) or match.group(2)
        return chr(int(code, 16)) if code else _JS_LETTERS.get(match.group(3), match.group(3))

    return _JS_ESCAPE.sub(plain, literal[1:-1])


def _picture_urls(page_html: str) -> list[str]:
    """图片消息的图，按先后。每张图自己的 cdn_url 在第二层；再往里的几个是带水印的那份和分享封面，不要。"""
    start = page_html.find(_PICTURE_LIST)
    if start < 0:
        return []
    urls: list[str] = []
    depth, key = 0, ""
    for token in _JS_TOKEN.finditer(page_html, start + len(_PICTURE_LIST) - 1):
        text = token.group()
        if text in "[{":
            depth += 1
        elif text in "]}":
            depth -= 1
            if not depth:
                break
        elif text[0] not in "'\"":
            key = text
        elif depth == 2 and key == "cdn_url":
            url = _image_url(unescape(_js_text(text)))
            if url and url not in urls:
                urls.append(url)
    return urls


def _from_script(page_html: str) -> tuple[str, list[str]]:
    """页面上没有正文那一块时，从脚本里取。

    整篇的 HTML 照常转。图片消息只有一段话和一列图：微信里图在上面横着翻，这里一张张往下排，先放字，才不用划过
    几屏图去找字。没有图的不算：纯视频的页面也有这么一段话。
    """
    found = _SCRIPT_TEXT.search(page_html)
    text = _js_text(found.group(1)) if found else ""
    if re.search(r"<(?:p|section|div)\b", text, re.I):
        return html_to_markdown(text)
    images = _picture_urls(page_html)
    if not images:
        return "", []
    body, _inline = html_to_markdown(text.replace("\r\n", "\n").replace("\n", "<br>"))
    return "\n\n".join([*([body] if body else []), *(f"![]({url})" for url in images)]), images


def page_markdown(page_html: str) -> tuple[str, list[str]]:
    """原文页的正文（#js_content）；这一块没有或者是空的，从脚本里取。都没有时返回空串。"""
    body, images = html_to_markdown(page_html, root_id="js_content")
    return (body, images) if body else _from_script(page_html or "")


def dajiala_markdown(content: str) -> tuple[str, list[str]]:
    """极致了 article_detail（mode=1）的正文。有的类型把换行写成字面上的反斜杠 n。"""
    text = (content or "").replace("\\r\\n", "<br>").replace("\\n", "<br>")
    return html_to_markdown(text)


def unavailable_reason(page_html: str) -> str:
    """原文页上没有正文时的原因（删除、违规、要验证）；认不出就说「原文页没有正文」。"""
    for marker, reason in _UNAVAILABLE:
        if marker in (page_html or ""):
            return reason
    return "原文页没有正文"


_META_TITLE = re.compile(r"""<meta\s+property=["']og:title["']\s+content=["']([^"']*)["']""", re.I)


def page_title(page_html: str) -> str:
    match = _META_TITLE.search(page_html or "")
    return unescape(match.group(1)).strip() if match else ""
