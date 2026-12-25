"""会员源里的跳转链接：只问往哪儿转，不跟过去；换成去向时库里有的在站内打开。"""

import http.server
import threading

import pytest

from researchlib import link_targets
from researchlib.mdlinks import MdIndex, link_markdown_articles, prepare_body_html

HERE = "https://stratechery.passport.online/c/AWone.first_part-1"
THERE = "https://stratechery.passport.online/c/AWtwo.second~part"
NEVER = "https://stratechery.passport.online/c/AWthree.third"


def test_links_are_found_once_in_markdown_and_html():
    body = f"See [one]({HERE}), [two]({THERE}) and [one again]({HERE}).\n\n![x](https://example.com/c/a.png)"
    page = f'<p>见<a href="{THERE}">第二处</a>。</p>'
    assert link_targets.links_in(body, page) == [HERE, THERE]
    assert link_targets.links_in("https://stratechery.passport.online/member/account", "") == []


@pytest.mark.parametrize("target, kept", [
    ("https://stratechery.com/2026/a-post/?access_token=abc&utm_source=x", "https://stratechery.com/2026/a-post/"),
    ("https://other.passport.online/member/episode/x?t=abc", "https://other.passport.online/member/episode/x"),
    ("https://example.com/blog?utm_source=x&id=7&utm_campaign=y#part", "https://example.com/blog?id=7#part"),
    ("https://notstratechery.com/a?t=1", "https://notstratechery.com/a?t=1"),
    ("mailto:someone@example.com", ""),
    ("/relative", ""),
    ("", ""),
])
def test_what_is_kept_of_the_address_it_leads_to(target, kept):
    assert link_targets.tidy(target) == kept


def test_it_reads_where_a_link_leads_without_going_there():
    asked = []

    class Site(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 名字是 http.server 定的
            asked.append(self.path)
            code, to = {"/c/moved": (302, "https://stratechery.com/2026/a-post/?utm_source=rss"), "/c/gone": (404, ""),
                        "/c/busy": (429, ""), "/c/stays": (200, ""), "/c/nowhere": (302, "")}[self.path]
            self.send_response(code)
            if to:
                self.send_header("Location", to)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    at = f"http://127.0.0.1:{server.server_port}/c/"
    try:
        answers = {name: link_targets.ask(at + name) for name in ("moved", "gone", "busy", "stays", "nowhere")}
    finally:
        server.shutdown()
        server.server_close()
    assert answers == {"moved": "https://stratechery.com/2026/a-post/", "gone": "", "busy": None, "stays": "",
                       "nowhere": ""}
    assert len(asked) == 5
    assert link_targets.ask(at + "closed") is None


def test_known_links_open_here_or_go_straight_there():
    """库里有的连到站内；别的网站直接去，不再过跳转；没问过的原样留着。"""
    index = MdIndex([{"id": 21013, "external_id": "2026/a-post"}],
                    targets={HERE: "https://stratechery.com/2026/a-post/", THERE: "https://example.com/a_(b)?x=1&y=2"})
    body = f"See [the post]({HERE}), [a report]({THERE}) and [unasked]({NEVER})."
    html = prepare_body_html(body, "Later", {}, None, index, "2026")
    assert 'href="/articles/21013"' in html and 'href="https://example.com/a_(b)?x=1&amp;y=2"' in html
    assert HERE not in html and THERE not in html and NEVER in html
    linked = link_markdown_articles(body, index, "2026", "https://investment.example")
    assert linked == ("See [the post](https://investment.example/articles/21013), [a report](https://example.com/a_(b)?x=1&y=2)"
                      f" and [unasked]({NEVER}).")
