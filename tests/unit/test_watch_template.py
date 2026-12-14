"""关注页（/watch）和星标：服务器输出的页面人人一样，加星只在读者浏览器里，脚本不往外发任何东西。"""

import re
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from jinja2 import Environment, FileSystemLoader, select_autoescape

from researchlib.web.assets import asset_url

ROOT = Path(__file__).resolve().parents[2]
WEB = ROOT / "src" / "researchlib" / "web"
SHANGHAI = ZoneInfo("Asia/Shanghai")


def _env():
    env = Environment(loader=FileSystemLoader(WEB / "templates"), autoescape=select_autoescape(["html"]))
    env.globals["asset"] = asset_url
    return env


def _card(article_id, stance, label, day, judgment, chunk=None):
    return {
        "article_id": article_id, "author": "王小明", "date": f"2026-11-{day:02d}", "stance": stance,
        "stance_label": label, "judgment": judgment, "title": f"第 {article_id} 篇", "chunk": chunk,
        "published_at": datetime(2026, 11, day, 9, tzinfo=SHANGHAI),
    }


def _page(board, changes):
    return _env().get_template("watch.html").render(
        title="关注", canonical="https://investment.zldong.com/watch", public_host="investment.zldong.com",
        query="", nav="companies", sample_banner=False, sources=[], active_source="",
        board=board, changes=changes, active_days=30, change_days=60, settled=2,
    )


def test_watch_page_shows_changes_and_active_companies_without_any_list():
    before = _card(3, "positive", "看好", 2, "广告加载率还能抬", chunk=4)
    after = _card(7, "negative", "看淡", 20, "广告加载率见顶了")
    change = {
        "company_id": 1, "company": {"id": 1, "name": "腾讯"}, "author": "王小明",
        "before": before, "after": after, "held": 3, "held_from": "2026-10-01",
    }
    board = [
        {
            "id": 1, "name": "腾讯", "ticker": "0700.HK", "deep": 4, "views": 2, "last": "2026-11-20",
            "last_iso": "2026-11-20T09:00:00+08:00", "latest": [after], "changes": [change],
            "falsifiers": [{"text": "视频号时长下滑", "view": after}],
        }
    ]
    html = _page(board, [change])
    assert "<h1>关注</h1>" in html and "持仓" not in html
    # 态度转向：作者、前后态度、两条判断各一行，都链到原文（原句核对上的跳到那一段）。
    section = html.split('id="changes"', 1)[1].split("</section>", 1)[0]
    assert "王小明" in section and "看好" in section and "看淡" in section
    assert 'href="/articles/3?chunk=4"' in section and 'href="/articles/7"' in section
    assert "广告加载率还能抬" in section and "广告加载率见顶了" in section
    assert "此前看好 <span class=\"num\">3</span> 次" in section
    # 近况：深入篇数、最近判断、推翻条件。
    assert 'data-company="1"' in html and "深入文章 <span class=\"num\">4</span> 篇" in html
    assert "视频号时长下滑" in html
    # 星标按钮服务器只输出没按下、藏着的那一种，页面上没有谁加了星的痕迹。
    buttons = re.findall(r"<button[^>]*data-star=[^>]*>", html)
    assert buttons and all('aria-pressed="false"' in b and " hidden" in b for b in buttons)
    assert "is-starred" not in html and 'aria-pressed="true"' not in html
    assert re.search(r'<script src="/static/watch\.js\?v=[0-9a-f]{12}" defer></script>', html)


def test_watch_page_empty_states():
    html = _page([], [])
    assert "近 60 天没有作者转向。" in html and "近 30 天没有公司被深入谈到。" in html


def test_company_page_and_list_link_to_watch_and_carry_a_hidden_star():
    company = (WEB / "templates" / "company.html").read_text(encoding="utf-8")
    assert '{% from "_star.html" import star %}' in company and "star(company.id, company.name_zh)" in company
    assert 'href="/watch"' in company and "asset('watch.js')" in company
    listing = (WEB / "templates" / "companies.html").read_text(encoding="utf-8")
    assert 'href="/watch"' in listing
    # 底部导航已有五项，手机上放不下第六项；关注页从公司列表和公司页进。
    base = (WEB / "templates" / "base.html").read_text(encoding="utf-8")
    assert 'href="/watch"' not in base


def test_watch_script_keeps_the_list_in_this_browser_only():
    js = (WEB / "static" / "watch.js").read_text(encoding="utf-8")
    assert 'var KEY = "research-watch"' in js
    assert "localStorage.getItem(KEY)" in js and "localStorage.setItem(KEY" in js
    # 名单不出浏览器：不发请求、不写 cookie、不改地址。
    for leak in ("fetch(", "XMLHttpRequest", "sendBeacon", "document.cookie", "location.", "history.", "WebSocket",
                 "EventSource", ".submit("):
        assert leak not in js, leak
    # localStorage 里的名字当文字写进页面，不当 HTML。
    assert "innerHTML" not in js and "insertAdjacentHTML" not in js and "textContent" in js
    # 读不了 localStorage（无痕窗口、关了网站数据）就不显示按钮。
    assert "if (!usable()) return;" in js and "button.hidden = false" in js


def test_star_buttons_stay_hidden_until_the_script_shows_them():
    css = (WEB / "static" / "site.css").read_text(encoding="utf-8")
    # .star-btn 写了 display，hidden 属性要另外压住，不然没有脚本时也露出一个按不动的按钮。
    assert ".star-btn[hidden] { display: none; }" in css
    star = (WEB / "templates" / "_star.html").read_text(encoding="utf-8")
    assert 'aria-pressed="false" hidden' in star
