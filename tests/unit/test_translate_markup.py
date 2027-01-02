"""对照页自己的 HTML 解析器和标准库逐个事件一样（researchlib.translate.markup）。"""

from html.parser import HTMLParser

import pytest

from researchlib.translate import segments
from researchlib.translate.markup import Markup, plain_markup

PLAIN = [
    '<p id="p-1">Tom &amp; Jerry, 5&nbsp;%, it&#39;s &#x4e2d; <a href="https://a.example/?x=1&amp;y=2">link</a>.</p>',
    '<blockquote>\n<p>one<br>two<br/>three<br /></p></blockquote >tail &amp; more &nbsp; end',
    '<IMG SRC="a.png" alt=""><video controls poster="x>y.png"></video><td rowspan="2">1,234</td>',
    "<ol reversed start=\"3\"><li value=\"5\">a</li></ol>未收尾<p>x",
    "", "只有字", "&lt;script&gt;",
]
ODD = [
    "<p class='single'>a</p>", "<p>a & b</p>", "<p>AT&T</p>", "<!-- note --><p>a</p>", "<p>a</p", "3 < 5 <b>x</b>",
    '<script>if (a < b) { "<p>" }</script><p>a</p>', "<p>&nbsp</p>", "<a href=plain>x</a>", "<p>&#39</p>",
    '<a href="x"title="y">z</a>', "<textarea><p>a</p></textarea>", "</p x>", "<my:tag>a</my:tag>",
    "<!DOCTYPE html><p>a",
]


def _events(base: type[HTMLParser], text: str, *, charrefs: bool) -> list[tuple]:
    seen: list[tuple] = []

    class Record(base):
        def handle_starttag(self, tag, attrs):
            seen.append(("start", tag, tuple(attrs), self.get_starttag_text()))

        def handle_startendtag(self, tag, attrs):
            seen.append(("startend", tag, tuple(attrs), self.get_starttag_text()))

        def handle_endtag(self, tag):
            seen.append(("end", tag))

        def handle_data(self, data):
            seen.append(("data", data))

        def handle_entityref(self, name):
            seen.append(("entity", name))

        def handle_charref(self, name):
            seen.append(("char", name))

        def handle_comment(self, data):
            seen.append(("comment", data))

    parser = Record(convert_charrefs=charrefs)
    parser.feed(text)
    parser.close()
    return seen


@pytest.mark.parametrize("charrefs", [True, False])
@pytest.mark.parametrize("text", PLAIN + ODD)
def test_same_events_as_the_standard_library(text, charrefs):
    assert _events(Markup, text, charrefs=charrefs) == _events(HTMLParser, text, charrefs=charrefs)


def test_plain_markup_is_read_in_one_pass_and_the_rest_is_left_to_the_library():
    assert all(plain_markup(text) for text in PLAIN)
    assert not any(plain_markup(text) for text in ODD)


@pytest.mark.parametrize("text", PLAIN)
def test_the_tree_is_the_same_either_way(text, monkeypatch):
    def shape(node):
        if isinstance(node, segments._Tx):
            return node.data
        return node.name, node.start, node.void, [shape(child) for child in node.children]

    def tree():
        parser = segments._FragmentParser()
        parser.feed(text)
        parser.close()
        return shape(parser.root)

    fast = tree()
    monkeypatch.setattr(segments, "plain_markup", lambda _text: False)
    monkeypatch.setattr("researchlib.translate.markup.plain_markup", lambda _text: False)
    assert tree() == fast


def test_a_long_run_of_broken_tags_does_not_stall():
    assert not plain_markup("<a" + ' x="1"' * 20000 + "<")
    assert not plain_markup("<p " * 20000)
