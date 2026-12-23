import re
from pathlib import Path
from types import SimpleNamespace

from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup

from researchlib.web.article_ask import ON_A_LINE
from researchlib.web.assets import asset_url
from researchlib.web.present import is_english

ROOT = Path(__file__).resolve().parents[2]
TEMPLATES = ROOT / "src" / "researchlib" / "web" / "templates"


def _env():
    env = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=select_autoescape(["html"]))
    env.globals["asset"] = asset_url  # 和 routes.TEMPLATES 一样
    env.tests["english"] = is_english
    return env


def test_home_recent_views_open_on_demand_with_attributed_judgment():
    html = _env().get_template("home.html").render(
        title="按天",
        canonical="https://investment.zldong.com/",
        public_host="investment.zldong.com",
        query="",
        nav="archive",
        sample_banner=False,
        sources=[],
        active_source="",
        stale=[],
        holdings=[
            {
                "id": 1,
                "name": "腾讯",
                "recent": 5,
                "stance": "positive", "stance_label": "看好",
                "author": "王小明", "date": "2024-10-19",
                "article_id": 9, "chunk": 0, "judgment": "视频号广告库存还能抬。",
            }
        ],
        days=[],
        day_scope="",
        empty="还没有文章。",
        page=1,
        pages=1,
        total=0,
        dated_days=0,
        undated=0,
    )
    assert '<details class="card holdings-now" aria-label="最近观点">' in html
    assert '<summary class="recent-views-toggle">' in html
    assert 'href="/companies">查看全部公司</a>' in html
    assert "research-recent-views-narrow" in html
    assert "腾讯" in html and "看好" in html and "近 30 天深入提及 5 篇" in html
    assert "王小明 · 2024-10-19" in html
    assert 'href="/articles/9?chunk=0">视频号广告库存还能抬。</a>' in html


class _NavSource:
    def __init__(self, source_id, name, timeline, kind="markdown"):
        self.id = source_id
        self.name = name
        self.timeline = timeline
        self.kind = kind


def test_sidebar_has_no_source_list():
    """来源和作者重合（8 个来源对应 7 个作者），侧栏不再单列来源。方伟两个来源在作者页切换，
    林文丰的飞书目录从作者页进，所以目录页亮「作者」，按来源筛的按天页亮「按天」。"""
    sources = [
        _NavSource("fangwei-mp", "方伟公众号", True),
        _NavSource("linwenfeng-feishu", "林文丰飞书", False, "feishu"),
    ]

    def sidebar(nav, active_source=""):
        html = _env().get_template("base.html").render(
            title="按天",
            canonical="https://investment.zldong.com/",
            public_host="investment.zldong.com",
            query="",
            nav=nav,
            sample_banner=False,
            active_source=active_source,
            sources=sources,
        )
        return html.split("<main", 1)[0]

    body = sidebar("archive", "fangwei-mp")
    assert ">来源<" not in body and ">内容<" not in body
    assert "/?source=" not in body and "/tree" not in body
    assert 'href="/" aria-current="page"' in body
    tree = sidebar("tree", "linwenfeng-feishu")
    assert 'href="/authors" aria-current="page"' in tree


STATIC = ROOT / "src" / "researchlib" / "web" / "static"


def _media_blocks(css, query):
    """按出现顺序取出每个 ``@media <query> {`` 块的内容，按花括号配对。"""
    head = "@media " + query + " {"
    blocks, pos = [], css.find(head)
    while pos >= 0:
        start = i = pos + len(head)
        depth = 1
        while depth:
            depth += {"{": 1, "}": -1}.get(css[i], 0)
            i += 1
        blocks.append(css[start:i - 1])
        pos = css.find(head, i)
    return blocks


def test_tablet_widths_get_a_side_rail_and_phones_keep_the_bottom_bar():
    """600 到 1023px（手机横屏、折叠屏展开、iPad 竖屏）导航在左边的图标栏，不再顶栏加底部栏。

    Zhilin 11-10 用折叠屏横屏看，网页宽约 954，以前到 1024 才有侧栏，上下两条占掉四分之一的高度。
    600 以下照旧底部栏；只有底部栏在的宽度，文章页底下的提问框才让到它上面。
    """
    css = (STATIC / "site.css").read_text(encoding="utf-8")
    rail = _media_blocks(css, "(min-width: 600px) and (max-width: 1023px)")
    assert ".mobile-bar, .tabbar { display: none; }" in rail[0]
    assert "display: flex" in rail[0].split("  .sidebar {", 1)[1].split("}", 1)[0]
    assert "translateY(calc(var(--theme-index, 1) * 100%))" in rail[0]
    assert not any("54px" in block for block in rail + _media_blocks(css, "(max-width: 1023px)"))
    ask = (STATIC / "article-ask.css").read_text(encoding="utf-8")
    [dock] = [block for block in _media_blocks(ask, "(max-width: 599px)") if ".dock" in block]
    assert ".dock { bottom: calc(66px + env(safe-area-inset-bottom)); }" in dock
    [wide] = _media_blocks(ask, "(min-width: 600px) and (max-width: 1023px)")
    assert ".dock { bottom: calc(18px + env(safe-area-inset-bottom)); }" in wide


def test_theme_thumb_position_comes_from_a_css_variable():
    """脚本只写第几个选项（--theme-index），滑块横着走还是竖着走由样式表定：图标栏里开关是竖的。"""
    base = (TEMPLATES / "base.html").read_text(encoding="utf-8")
    assert 'thumb.style.setProperty("--theme-index", String(index))' in base
    assert "translateX(" not in base
    thumb = (STATIC / "site.css").read_text(encoding="utf-8").split(".theme-thumb {", 1)[1].split("}", 1)[0]
    assert "transform: translateX(calc(var(--theme-index, 1) * 100%));" in thumb


def _search_page(**extra):
    context = dict(
        title="搜索 腾讯",
        canonical="https://investment.zldong.com/search?q=%E8%85%BE%E8%AE%AF",
        public_host="investment.zldong.com",
        query="腾讯",
        nav="search",
        sample_banner=False,
        sources=[],
        active_source="",
        source_counts=[{"id": "fangwei-mp", "name": "方伟公众号", "count": 3}],
        results=[],
        first_partial=None,
        total=0,
        total_all=3,
        filters={"author": "", "source": "", "company": None, "from": "", "to": ""},
        authors=["方伟", "乘风破浪"],
        has_filter=False,
        company=None,
        entity_companies=[],
        entity_authors=[],
        page=1,
        pages=1,
        base_query="q=%E8%85%BE%E8%AE%AF",
        page_query="q=%E8%85%BE%E8%AE%AF",
        clear_scope_query="q=%E8%85%BE%E8%AE%AF",
        ask_query="q=%E8%85%BE%E8%AE%AF",
    )
    context.update(extra)
    return _env().get_template("search.html").render(**context)


def test_source_tabs_say_how_many_are_listed():
    """词写全的篇数和真列出来的篇数取两边大的；选了一个来源，别的来源没数过就只写名字。"""
    from researchlib.web.routes import _source_tabs

    sources = [SimpleNamespace(id=name, name=name) for name in ("甲", "乙", "丙", "停用")]

    def tabs(full, listed, selected=""):
        rows, total = _source_tabs(sources, {"甲", "乙", "丙"}, full, listed, selected)
        return [row["count"] for row in rows], total

    # 整句话问的，没有一篇把词写全，列表里有 9 篇。
    assert tabs({}, {"甲": 7, "乙": 2}) == ([7, 2, 0], 9)
    # 常见词：词写全的比翻得到的多。
    assert tabs({"甲": 200, "乙": 30}, {"甲": 60, "乙": 8}) == ([200, 30, 0], 230)
    # 选了甲：整句话问的，别的来源只写名字；常见词照旧写全库的数。
    assert tabs({"乙": 1}, {"甲": 40}, "甲") == ([40, None, None], None)
    assert tabs({"甲": 200, "乙": 30}, {"甲": 90}, "甲") == ([200, 30, 0], 230)
    # 选了丙，只按意思找到一篇：别的来源词写全的数还是准的，照写，只有总数不写。
    assert tabs({"甲": 200, "乙": 30}, {"丙": 1}, "丙") == ([200, 30, 1], None)
    html = _search_page(
        active_source="甲", total_all=None,
        source_counts=[{"id": "甲", "name": "甲", "count": 40}, {"id": "乙", "name": "乙", "count": None}],
    )
    assert "<span>全部来源</span></a>" in html and "<span>乙</span></a>" in html
    assert '<span>甲</span><span class="num">40</span></a>' in html


def test_search_template_without_hits():
    html = _search_page()
    assert "investment.zldong.com" in html
    assert "research.zldong.com" not in html
    assert 'class="pills search-pills"' in html
    assert "没有找到" in html
    # 没有结果时不摆「让 AI 读这些结果」；按作者数命中的那一行 11-10 改版去掉了，来源标签上有篇数。
    assert "ask-card" not in html
    assert "author-facets" not in html
    assert '<span>作者、时间</span>' in html and "is-set" not in html


def test_search_results_carry_the_date_in_the_meta_line_and_offer_the_ask_card():
    """检索改版（Zhilin 11-10 选的）：搜索框是一个大圆角框，箭头收在框里；作者、时间收成框下的小标签，
    选了范围就写出来；「问 AI」改成一张卡片；结果的日期并进作者那一行，不要左边的日期栏。"""
    item = {
        "id": 7, "title": "腾讯的广告", "author": "方伟", "show_author": True, "source": "方伟公众号",
        "source_href": "/sources/fangwei-mp", "iso": "2026-11-01T08:00:00+08:00", "date": "2026-11-01",
        "snippet": "腾讯广告收入增长",
    }
    html = _search_page(
        results=[item],
        total=1,
        filters={"author": "方伟", "source": "", "company": None, "from": "2026-10-01", "to": ""},
        has_filter=True,
        clear_scope_query="q=%E8%85%BE%E8%AE%AF",
        ask_query="q=%E8%85%BE%E8%AE%AF&author=%E6%96%B9%E4%BC%9F&from=2026-10-01",
    )
    box = html.split('<div class="search-box">', 1)[1].split('<details class="search-filters"', 1)[0]
    assert 'id="q"' in box and 'type="submit" aria-label="搜索"' in box
    assert '<summary class="is-set">' in html
    assert "<span>方伟 · 2026-10-01 至 最近</span>" in html
    assert '<a href="/search?q=%E8%85%BE%E8%AE%AF">清除</a>' in html
    ask_href = "/ask?q=%E8%85%BE%E8%AE%AF&amp;author=%E6%96%B9%E4%BC%9F&amp;from=2026-10-01"
    assert f'<a class="ask-card" href="{ask_href}">' in html
    assert "用问库整理「腾讯」的观点" in html
    assert '<ol class="slots flat results">' in html
    assert "slot-time" not in html and "slot-rail" not in html
    meta = html.split('<header class="item-meta">', 1)[1].split("</header>", 1)[0]
    assert '<time class="item-date" datetime="2026-11-01T08:00:00+08:00">2026-11-01</time>' in meta


class _Source:
    id = "fangwei-mp"
    name = "方伟公众号"
    author = "方伟"
    description = "方伟微信公众号历史归档"
    timeline = True


class _SameNameSource:
    id = "chengfengpolang"
    name = "乘风破浪"
    author = "乘风破浪"
    description = "星球归档"
    timeline = True


def _byline(source, **extra):
    html = _env().get_template("article.html").render(
        title="Note",
        canonical="https://investment.zldong.com/articles/1",
        public_host="investment.zldong.com",
        query="",
        nav="archive",
        sample_banner=False,
        sources=[],
        active_source="",
        source=source,
        article={"id": 1, "title": "Note"},
        iso="2026-01-01",
        date="2026-01-01",
        time="12:00",
        body_language="original",
        body_html="<p>正文</p>",
        original_url="",
        siblings=[],
        **extra,
    )
    return html.split('class="byline"', 1)[1].split("</p>", 1)[0]


def test_article_byline_names_a_one_person_source_once():
    """来源名就是作者名（乘风破浪、孤独进化体、黑黑无常）时署名只写一次，和列表卡片一样。"""
    same = _byline(_SameNameSource())
    assert same.count("乘风破浪") == 1
    assert 'href="/?source=chengfengpolang"' in same
    assert same.count('aria-hidden="true">·</span>') == 1  # 名字 · 时间
    both = _byline(_Source())
    assert "方伟公众号" in both and 'href="/authors/%E6%96%B9%E4%BC%9F"' in both
    guest = _byline(_SameNameSource(), guest=True, poster_name="王小明")
    assert "发帖人 王小明" in guest and "不是乘风破浪的原创" in guest


def test_article_template_is_title_body_and_bilingual_tabs():
    html = _env().get_template("article.html").render(
        title="Note",
        canonical="https://investment.zldong.com/articles/1",
        public_host="investment.zldong.com",
        query="",
        nav="archive",
        sample_banner=False,
        sources=[],
        active_source="",
        source=_Source(),
        article={"id": 1, "title": "Note"},
        iso="2026-01-01",
        date="2026-01-01",
        time="12:00",
        relative="昨天",
        title_zh="笔记",
        body_language="pairs",
        has_translation=True,
        translation_complete=True,
        pairs=[{"en": "Hello", "zh": "你好", "anchor": "p-1"}],
        body_html=None,
        original_url="",
        siblings=[],
        quoted={"heading": "第一节", "body": "被引用的段落"},
    )
    assert 'class="lang-tabs"' in html and "正文 · 中英对照" not in html
    assert 'href="/articles/1/zh"' in html
    assert 'href="/articles/1/original"' in html
    assert "你好" in html
    assert "被引用的段落" in html
    assert "Note" in html
    assert html.index("<h1") < html.index('class="byline"')
    assert "方伟" in html
    assert "打开原文" not in html
    assert "问 AI：这篇讲了什么" not in html
    # 没有给「问这篇」的页面（停用的来源、短帖）：不出框，也不引脚本。
    assert '<form class="dock' not in html and "article-ask.js" not in html
    assert "<h2>来源</h2>" not in html
    assert "方伟微信公众号历史归档" not in html
    assert "AI 整合" not in html


def test_bilingual_template_hides_empty_english_on_leftover_zh():
    html = _env().get_template("article.html").render(
        title="Note",
        canonical="https://investment.zldong.com/articles/1",
        public_host="investment.zldong.com",
        query="",
        nav="archive",
        sample_banner=False,
        sources=[],
        active_source="",
        source=_Source(),
        article={"id": 1, "title": "Note"},
        iso="2026-01-01",
        date="2026-01-01",
        time="12:00",
        relative="昨天",
        title_zh="笔记",
        body_language="pairs",
        has_translation=True,
        translation_complete=True,
        pairs=[
            {"en": "Hello", "zh": "你好", "anchor": "p-1"},
            {"en": "", "zh": "多出来的译文。", "anchor": "p-2"},
            {"en": "", "zh": None, "anchor": None},
        ],
        body_html=None,
        original_url="",
        siblings=[],
        quoted=None,
    )
    assert html.count("bilingual-en") == 1
    assert html.count("bilingual-zh") == 2
    assert "多出来的译文。" in html
    assert 'id="p-2"' in html
    assert html.count("bilingual-pair") == 2


def _pairs_page(pairs, **extra):
    return _env().get_template("article.html").render(
        title="Note",
        canonical="https://investment.zldong.com/articles/1",
        public_host="investment.zldong.com",
        query="",
        nav="archive",
        sample_banner=False,
        sources=[],
        active_source="",
        source=_Source(),
        article={"id": 1, "title": "Note"},
        iso="2026-01-01",
        date="2026-01-01",
        time="",
        relative="",
        title_zh="",
        body_language="pairs",
        has_translation=True,
        translation_complete=True,
        pairs=pairs,
        body_html=None,
        original_url="",
        siblings=[],
        quoted=None,
        **extra,
    )


def test_bilingual_page_keeps_mapping_status_out_of_the_reader_text():
    """「旧译文未记录源段映射」这类话是维护用的：页面上不显示，状态写在 data 属性里。"""
    pairs = [{"en": "Hello", "zh": "你好", "anchor": "p-1"}]
    for status in ("legacy", "legacy-anchors", "mapped"):
        html = _pairs_page(pairs, pair_correspondence=status, pair_notice="")
        assert f'class="bilingual" data-correspondence="{status}">' in html
        assert "body-note" not in html
        for jargon in ("源段映射", "按结构对照", "核验", "锚点", "粗段"):
            assert jargon not in html


def test_bilingual_page_tells_the_reader_how_to_read_two_full_texts():
    """退成两份全文时只说怎么读；具体原因只进 data-note，不进正文。"""
    reason = "分段无法保真，以下保留完整原文和译文。"
    html = _pairs_page(
        [{"en": "Hello world.", "zh": None, "anchor": None}, {"en": "", "zh": "你好，世界。", "anchor": None}],
        pair_correspondence="unmapped",
        pair_notice=reason,
    )
    note = '<p class="body-note">这篇译文和原文没法逐段对上，下面先放完整原文，再放完整译文。</p>'
    assert html.count(note) == 1
    assert html.count(reason) == 1
    assert f'data-correspondence="unmapped" data-note="{reason}">' in html
    assert html.index(note) < html.index("Hello world.") < html.index("你好，世界。")


def test_day_template_lists_the_day_and_offers_to_ask():
    html = _env().get_template("day.html").render(
        title="10月19日",
        canonical="https://investment.zldong.com/days/2024-10-19",
        public_host="investment.zldong.com",
        query="",
        nav="archive",
        sample_banner=False,
        sources=[],
        active_source="",
        back_href="/",
        year=2024,
        weekday="星期六",
        label="10月19日",
        count=1,
        company=None,
        author_name="",
        prev_href="",
        next_href="/days/2024-10-20",
        written=None,
        asked={"slot_day": "2024-10-19", "author": '方"伟'},
        brief={
            "authors": 1,
            "companies": [{"id": 9, "name": "宁德时代"}],
            "sections": [
                {
                    "author": "方伟",
                    "count": 1,
                    "items": [
                        {
                            "id": 4,
                            "plain_title": "方伟知识星球短帖",
                            "iso": "2024-10-19T13:29:00+08:00",
                            "time": "13:29",
                            "blurb": "这篇短帖在讲宁德时代。",
                        }
                    ],
                }
            ],
        },
    )
    assert "日汇总" in html
    # 导读只在文章那一行出现一次，上面不再拿它冒充这一天的总结。
    assert html.count("这篇短帖在讲宁德时代。") == 1
    assert 'class="day-lead"' not in html
    # 按钮按下去才问：是一张要提交的表，不是打开就会问的链接。
    assert '<form action="/ask" method="post">' in html and 'name="form" value="day"' in html
    assert 'name="slot_day" value="2024-10-19"' in html and 'name="author" value="方&#34;伟"' in html
    assert "13:29" in html
    assert "AI 整合" not in html
    assert 'href="/days/2024-10-20"' in html


def test_article_page_offers_questions_only_when_the_page_has_them():
    """选中一句、或者在底下的框里写一句：按钮和框都在页面里，没有脚本时框照常交到问库。"""
    context = dict(
        title="Note", canonical="https://investment.zldong.com/articles/1", public_host="investment.zldong.com",
        query="", nav="archive", sample_banner=False, sources=[], active_source="", source=_Source(),
        article={"id": 1, "title": "Note"}, iso="2026-01-01", date="2026-01-01", time="12:00",
        body_language="original", body_html="<p>正文</p>", original_url="", siblings=[],
    )
    asked = {"id": 7, "kind": "line", "title": "这句说的是什么", "line": '他说"贵"', "beside": "",
             "text": "这句说的是什么：他说"}
    asks = {"rows": [{"text": "这篇讲的是什么道理？", "href": "/ask?article=1", "here": True},
                     {"text": "挑这篇的毛病", "href": "/ask?form=critique#f-critique"}],
            "asked": [asked], "buttons": ON_A_LINE}
    article = _env().get_template("article.html")
    page = article.render(asks=asks, **context)
    assert 'data-article="1"' in page and "article-ask.js" in page and "ask.css" in page
    assert '<a href="/ask?article=1" data-ask="这篇讲的是什么道理？">' in page
    assert '<a href="/ask?form=critique#f-critique"><span>挑这篇的毛病</span>' in page
    assert 'data-line="他说&#34;贵&#34;"' in page and '<a href="/ask/7">' in page
    tools = page.split('<div class="tools askp"', 1)[1].split("</div>", 1)[0]
    assert tools.split(">", 1)[0].endswith("hidden")
    assert re.findall(r'data-kind="(\w+)"', tools) == ["line", "before", "against", "here"]
    dock = page.split('<form class="dock askp"', 1)[1].split("</form>", 1)[0]
    assert 'action="/ask" method="post"' in dock and 'name="article" value="1"' in dock and "required" in dock
    # 停用的来源、短帖没有这一块。
    bare = article.render(**context)
    assert "article-ask.js" not in bare and '<form class="dock' not in bare


def test_reading_column_stays_680_and_nothing_sits_over_the_text():
    css = (STATIC / "site.css").read_text(encoding="utf-8")
    assert "--reading-column: 680px" in css and "font-size: 17px" in css and "line-height: 1.65" in css
    # 图按原尺寸、最多 680：不定死宽度，否则 48px 的小图标也放大成 680 宽。
    image_rule = css.split(
        ".shell:has(.reader-grid) .reader-grid .prose img,\n  .shell:has(.doc-read) .doc-read .prose img {", 1
    )[1].split("}", 1)[0]
    assert "max-width: calc(100% + 40px)" in image_rule and "translateX(-50%)" in image_rule
    assert not any(line.strip().startswith("width:") for line in image_rule.splitlines())
    # 右边放得下 300 宽的回答才排成两栏：正文 680，隔 44，回答 300。
    ask = (STATIC / "article-ask.css").read_text(encoding="utf-8")
    [wide] = _media_blocks(ask, "(min-width: 1160px)")
    assert "left: 724px; width: 300px" in wide and ".reading { position: relative; width: 1024px;" in ask


def test_english_titles_and_original_text_are_marked_lang_en():
    # 审核 F11：读屏按页面的 zh-CN 用中文语音读整篇英文。英文标题、英文原文页的正文标 lang="en"。
    assert is_english("Note") and is_english("The Aggregator's Dilemma")
    assert not is_english("腾讯 2025 年报") and not is_english("") and not is_english("2026")
    base = dict(
        canonical="https://investment.zldong.com/articles/1", public_host="investment.zldong.com", query="",
        nav="archive", sample_banner=False, sources=[], active_source="", source=_Source(),
        iso="2026-01-01", date="2026-01-01", time="12:00", relative="昨天", title_zh="", pairs=[],
        original_url="", siblings=[], quoted=None, translation_complete=True,
    )
    original = _env().get_template("article.html").render(
        title="Note", article={"id": 1, "title": "Note"}, body_language="original", has_translation=True,
        body_html=Markup("<p>Hello</p>"), **base,
    )
    assert '<h1 lang="en">Note</h1>' in original
    assert '<div class="prose with-toolbar" lang="en"><p>Hello</p></div>' in original
    chinese = _env().get_template("article.html").render(
        title="腾讯", article={"id": 2, "title": "腾讯"}, body_language="original", has_translation=False,
        body_html=Markup("<p>你好</p>"), **base,
    )
    assert "<h1>腾讯</h1>" in chinese and 'lang="en"' not in chinese


def test_reader_pages_do_not_tell_readers_to_check_logs_or_run_commands():
    # 审核 F9：页面上只放读者用得上的话，命令名、环境变量、「看日志」写进日志。
    for name in ("tree.html", "home.html", "ask.html", "_company_views.html"):
        text = (TEMPLATES / name).read_text(encoding="utf-8")
        for phrase in ("research-", "日志", "凭证", "EMBEDDING_", "<p class=\"empty\">没有。</p>"):
            assert phrase not in text, (name, phrase)
    app = (ROOT / "src/researchlib/web/app.py").read_text(encoding="utf-8")
    assert "请看服务日志" not in app
