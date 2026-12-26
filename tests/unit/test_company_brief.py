"""公司页概览和公司列表的归拢：按作者、按月数判断，画态度图，把论点文字里的内部编号换成读得懂的出处。"""

import re

from researchlib import company_brief as cb


def _view(article_id, date, stance, author="方伟", **extra):
    item = {
        "article_id": article_id,
        "title": f"第 {article_id} 篇",
        "author": author,
        "date": date,
        "stance": stance,
        "judgment": f"判断 {article_id}",
    }
    item.update(extra)
    return item


def test_month_axis_covers_at_least_a_year_and_at_most_two():
    # 只有近三个月有判断：横轴照样铺满一年，图上看得出前面是空的。
    recent = [_view(1, "2026-09-03", "positive"), _view(2, "2026-11-01", "negative")]
    axis = cb.month_axis(recent, "2026-11")
    assert axis[0] == "2025-12" and axis[-1] == "2026-11" and len(axis) == 12
    # 最早的判断在五年前：只画最近两年。
    old = [_view(1, "2021-03-03", "positive"), _view(2, "2026-11-01", "negative")]
    axis = cb.month_axis(old, "2026-11")
    assert axis[0] == "2024-12" and axis[-1] == "2026-11" and len(axis) == 24
    # 没有日期的（飞书文库）不决定横轴；一条带日期的都没有也给一年。
    assert len(cb.month_axis([_view(1, "日期不详", "positive")], "2026-11")) == 12


def test_stance_chart_draws_up_for_positive_and_down_for_negative():
    axis = ["2026-10", "2026-11"]
    items = [
        _view(1, "2026-10-02", "positive"),
        _view(2, "2026-10-09", "positive"),
        _view(3, "2026-11-02", "negative"),
        _view(4, "2026-11-05", "mixed"),
        _view(5, "2026-11-06", "neutral"),
        _view(6, "日期不详", "negative"),
    ]
    series = cb.monthly(items, axis)
    # 没日期的不进图；两面和中性在图上是同一段。
    assert series == [
        {"ym": "2026-10", "positive": 2, "mixed": 0, "negative": 0, "neutral": 0},
        {"ym": "2026-11", "positive": 0, "mixed": 1, "negative": 1, "neutral": 1},
    ]
    svg = cb.stance_chart(series)
    assert svg.count('class="bar-pos"') == 1 and svg.count('class="bar-neg"') == 1
    assert svg.count('class="bar-mid"') == 1
    assert "2026-10：看好 2" in svg and "2026-11：两面 1，看淡 1，中性 1" in svg
    base = float(svg.split('class="axis" x1="0" y1="', 1)[1].split('"', 1)[0])
    positive_y = float(svg.split('class="bar-pos"', 1)[1].split('y="', 1)[1].split('"', 1)[0])
    negative_y = float(svg.split('class="bar-neg"', 1)[1].split('y="', 1)[1].split('"', 1)[0])
    assert positive_y < base < negative_y
    assert cb.stance_chart([]) == ""
    # 条数和图一一对应：两面加中性合成中间一个数。
    tally = cb.stance_tally(cb.stance_counts(items))
    assert [(part["label"], part["count"]) for part in tally] == [("看好", 2), ("两面或中性", 2), ("看淡", 2)]


def test_author_briefs_gives_room_to_authors_who_still_talk_about_it():
    items = [
        _view(9, "2026-11-06", "mixed"),
        _view(8, "2026-10-20", "positive"),
        _view(7, "2026-10-15", "negative", author="李四"),
        _view(6, "2026-09-01", "positive"),
        _view(5, "2026-08-01", "positive"),
        _view(14, "2026-05-30", "positive", author="赵六"),
        _view(13, "2026-04-01", "positive", author="赵六"),
        _view(12, "2026-03-01", "mixed", author="赵六"),
        _view(11, "2026-02-01", "mixed", author="赵六"),
        _view(10, "2026-01-01", "mixed", author="赵六"),
        _view(4, "日期不详", "positive", author="王小明"),
        _view(3, "日期不详", "mixed", author="王小明"),
        _view(2, "日期不详", "positive", author="王小明"),
    ]
    axis = cb.month_axis(items, "2026-11")
    brief = cb.author_briefs(items, axis)
    # 李四只有一条，赵六半年没再说过，王小明的都没有日期：各占一行，写着一共几条、最近一次是哪天。
    assert [row["name"] for row in brief["main"]] == ["方伟"]
    assert [(row["name"], row["count"], row["last"]) for row in brief["minor"]] == [
        ("赵六", 5, "2026-05-30"), ("李四", 1, "2026-10-15"), ("王小明", 3, "")]
    fangwei, = brief["main"]
    assert fangwei["chart"].startswith("<svg") and brief["charted"] is True
    # 只有一位的多列一条。
    assert [item["article_id"] for item in fangwei["latest"]] == [9, 8, 6]
    assert (fangwei["first"], fangwei["last"], fangwei["count"]) == ("2026-08-01", "2026-11-06", 4)
    assert brief["total"] == 13
    # 赵六这个月又说了一条：两位各占一段，说得多的在前，一人两条。
    both = cb.author_briefs([_view(15, "2026-11-20", "negative", author="赵六"), *items], axis)
    assert [(row["name"], [item["article_id"] for item in row["latest"]]) for row in both["main"]] == [
        ("赵六", [15, 14]), ("方伟", [9, 8])]
    # 谁都半年没再说过：判断多的照样各占一段；没有日期的不画图。
    quiet = cb.author_briefs([item for item in items if item["author"] in ("赵六", "王小明")], axis)
    assert [(row["name"], bool(row["chart"])) for row in quiet["main"]] == [("赵六", True), ("王小明", False)]
    assert (quiet["main"][1]["first"], quiet["main"][1]["last"]) == ("", "")
    # 谁都不够三条：每位都占一段，都不画图，图例也不用出。
    two = [_view(1, "2026-11-01", "mixed"), _view(2, "2026-10-01", "mixed", author="李四")]
    few = cb.author_briefs(two, ["2026-11"])
    assert [row["name"] for row in few["main"]] == ["方伟", "李四"] and few["minor"] == []
    assert few["charted"] is False and all(row["chart"] == "" for row in few["main"])


def test_name_refs_turns_internal_ids_into_author_and_date():
    by_article = {
        460: _view(460, "2026-08-30", "negative", title="腾讯的战略 <AI>"),
        473: _view(473, "2026-09-16", "negative"),
        88: _view(88, "日期不详", "positive", author="王小明"),
    }
    # 前面没提作者：写作者加日期，连到那篇。标题进 title 属性时要转义。
    html = str(cb.name_refs("但v460认为投入是在赌，v473认为利润杯水车薪。", by_article))
    assert '<a class="ref" href="/articles/460" title="腾讯的战略 &lt;AI&gt;">方伟 2026-08-30</a>认为投入是在赌' in html
    assert ">方伟 2026-09-16</a>认为利润杯水车薪" in html
    # 前面紧挨着这位作者的名字，或者在括号里：只写日期，名字不说两遍。
    html = str(cb.name_refs("方伟在v460称回报存疑（v473、v460），王小明另有看法（v88）", by_article))
    assert "方伟在<a" in html and ">2026-08-30</a>称回报存疑" in html
    assert "（<a" in html and ">2026-09-16</a>、<a" in html
    assert '<a class="ref" href="/articles/88" title="第 88 篇">原文</a>' in html
    # 括号里的、几个连着写的：这一句刚提过这位作者的只写日期，没提过、换成「有观点」了的写上名字。
    def shown(text):
        return re.sub(r"<[^>]+>", "", str(cb.name_refs(text, by_article)))

    assert shown("仍有观点认为值（v460、v473、v88）") == "仍有观点认为值（方伟 2026-08-30、2026-09-16、王小明）"
    assert shown("方伟认为贵（v473）。后来变了（v460）") == "方伟认为贵（2026-09-16）。后来变了（方伟 2026-08-30）"
    assert shown("方伟认为贵（v473），也说过稳（v460）") == "方伟认为贵（2026-09-16），也说过稳（2026-08-30）"
    assert shown("方伟认为贵，也有观点说值（v460）") == "方伟认为贵，也有观点说值（方伟 2026-08-30）"
    assert shown("方伟说贵，王小明说值（v460）") == "方伟说贵，王小明说值（方伟 2026-08-30）"
    assert shown("v460、v473 认为贵，v88和v460 认为值") == (
        "方伟 2026-08-30、2026-09-16 认为贵，王小明和方伟 2026-08-30 认为值"
    )
    # 编号后面又写了名字的，名字也只留链接里那一个；写的是别人就照留。
    html = str(cb.name_refs("v460 方伟认为投入是在赌；v473 王小明转述说回报存疑", by_article))
    assert ">方伟 2026-08-30</a>认为投入是在赌" in html and ">方伟 2026-09-16</a> 王小明转述说" in html
    # 时间线上找不到的编号不给链接；别的字照样转义；像 v2 这样夹在英文里的不动。
    html = str(cb.name_refs("随后又说稳定（v999）<b>，iPhone v12x 和 Rev3 不算", by_article))
    assert "（另一篇）&lt;b&gt;" in html and "v12x" in html and "Rev3" in html
    # 产品的版本照原样写；英文名字的作者后面跟着的编号，时间线上有的照样换。
    kept = "FSD V12/V14 出来以后，DeepSeek V3、FSD v12 和 v12.5 都变了"
    assert str(cb.name_refs(kept, by_article)) == kept
    html = str(cb.name_refs("DeepSeek v88 认为还早", by_article))
    assert "DeepSeek <a" in html and ">王小明</a> 认为还早" in html
    # 原话开头的编号拆出来当出处。
    lines = cb.evidence_lines(["v473：AI 的利润相对开支是杯水车薪。", "没有编号的一句。", "v460："], by_article)
    assert [str(line["text"]) for line in lines] == ["AI 的利润相对开支是杯水车薪。", "没有编号的一句。"]
    assert ">方伟 2026-09-16</a>" in str(lines[0]["source"]) and lines[1]["source"] is None


def test_overview_shapes_theses_for_the_page():
    items = [_view(3, "2026-11-01", "positive"), _view(2, "2026-10-01", "negative"), _view(1, "日期不详", "mixed")]
    theses = [
        {
            "key": "t1",
            "title": "广告库存还能抬",
            "judgment": "广告库存还能抬",
            "mechanism": "加载率低",
            "evidence": ["v3：还能抬。"],
            "changes": "",
            "disagreement": "v2认为已经见顶",
            "articles": [3, 2, 1],
        }
    ]
    page = cb.overview(items, theses, 7, "2026-11")
    thesis = page["theses"][0]
    # 判断和标题一字不差的只写标题；最近一次说到它是哪天；链到只看这条论点的判断。
    assert thesis["judgment"] == "" and thesis["latest"] == "2026-11-01"
    assert thesis["href"] == "/companies/7?tab=views&thesis=t1"
    assert ">方伟 2026-10-01</a>认为已经见顶" in str(thesis["disagreement"])
    assert page["brief"]["main"][0]["href"] == "/companies/7?tab=views&author=%E6%96%B9%E4%BC%9F"


def test_the_page_names_a_change_of_mind():
    """两边都是同一位作者的不叫「分歧」，叫「前后说法不一」；下面那句「方伟前后说法不一」就不再说第二遍。"""
    from researchlib.web.routes import TEMPLATES

    items = [_view(3, "2026-11-01", "positive"), _view(2, "2026-10-01", "negative")]
    side = {"count": 1, "authors": [("方伟", 1)]}
    thesis = {
        "key": "t1", "title": "广告库存还能抬", "judgment": "加载率低，广告库存还能抬", "mechanism": "", "changes": "",
        "evidence": [], "disagreement": "v2认为已经见顶；v3认为还能抬", "articles": [3, 2], "sources": [],
        "for": side, "against": side, "mixed": {"count": 0, "authors": []},
    }

    def lines(changed_mind, shifted):
        page = cb.overview(items, [{**thesis, "changed_mind": changed_mind, "shifted": shifted}], 7, "2026-11")
        html = TEMPLATES.env.get_template("_company_overview.html").render(brief={}, theses=page["theses"])
        return re.findall(r'class="argue-split"><b>(.+?)</b>', html), re.findall(r'class="argue-shift">(.+?)<', html)

    assert lines("方伟", ["方伟"]) == (["前后说法不一"], [])
    assert lines("方伟", ["方伟", "李四"]) == (["前后说法不一"], ["李四前后说法不一"])
    assert lines("", ["方伟"]) == (["分歧"], ["方伟前后说法不一"])


def test_judgments_filters_by_author_stance_and_thesis():
    items = [
        _view(6, "2026-11-06", "mixed"),
        _view(5, "2026-11-01", "negative", author="李四"),
        _view(4, "2026-10-20", "positive"),
        _view(3, "2026-10-02", "negative"),
        _view(2, "日期不详", "positive", author="李四"),
    ]
    theses = [{"key": "t1", "title": "论点一", "articles": [5, 3]}]
    everything = cb.judgments(items, theses, 7)
    assert [group["label"] for group in everything["groups"]] == ["2026 年 11 月", "2026 年 10 月", "日期不详"]
    assert [(row["label"], row["count"]) for row in everything["authors"]] == [
        ("全部作者", 5), ("方伟", 3), ("李四", 2),
    ]
    assert [(row["label"], row["count"]) for row in everything["stances"]] == [
        ("全部", 5), ("看好", 2), ("两面", 1), ("看淡", 2),
    ]
    assert everything["thesis"] is None and everything["total"] == 5
    # 每个筛选项上的数按另一项当前的选择算。
    negative = cb.judgments(items, theses, 7, stance="negative")
    assert [item["article_id"] for item in negative["items"]] == [5, 3]
    assert [(row["label"], row["count"]) for row in negative["authors"]] == [("全部作者", 2), ("方伟", 1), ("李四", 1)]
    assert negative["authors"][1]["href"] == "/companies/7?tab=views&author=%E6%96%B9%E4%BC%9F&stance=negative"
    one = cb.judgments(items, theses, 7, author="李四", stance="negative")
    assert [item["article_id"] for item in one["items"]] == [5]
    assert [(row["label"], row["count"], row["current"]) for row in one["stances"]] == [
        ("全部", 2, False), ("看好", 1, False), ("看淡", 1, True),
    ]
    # 只看一条论点；去掉论点时作者和态度的选择留着。认不得的态度、论点当作没选。
    scoped = cb.judgments(items, theses, 7, thesis_key="t1", author="方伟")
    assert [item["article_id"] for item in scoped["items"]] == [3]
    clear = "/companies/7?tab=views&author=%E6%96%B9%E4%BC%9F"
    assert scoped["thesis"] == {"key": "t1", "title": "论点一", "clear": clear}
    assert cb.judgments(items, theses, 7, stance="x", thesis_key="t9")["total"] == 5
    # 翻页：第一页不带 vpage，页码出界收到最后一页。
    paged = cb.judgments(items, theses, 7, page=9, size=2)
    assert (paged["page"], paged["pages"]) == (3, 3) and [item["article_id"] for item in paged["items"]] == [2]
    assert paged["prev"] == "/companies/7?tab=views&vpage=2" and paged["next"] == ""
    assert cb.judgments(items, theses, 7, page=2, size=2)["prev"] == "/companies/7?tab=views"


def test_index_marks_tabs_and_links():
    rows = [
        {"company_id": 1, "stance": "positive", "date": "2026-11-01"},
        {"company_id": 1, "stance": "neutral", "date": "2024-01-01"},
        {"company_id": 2, "stance": "negative", "date": "日期不详"},
    ]
    marks = cb.index_marks(rows, "2026-11")
    assert marks[1]["count"] == 2
    assert [(part["label"], part["count"]) for part in marks[1]["tally"]] == [
        ("看好", 1), ("两面", 0), ("看淡", 0), ("中性", 1),
    ]
    # 小图只画近一年：两年前那条和没日期的不进图，条数照算。
    assert marks[1]["chart"].count('class="bar-pos"') == 1 and 'class="bar-mid"' not in marks[1]["chart"]
    assert [part["count"] for part in marks[2]["tally"]] == [0, 0, 1, 0] and 'class="bar-neg"' not in marks[2]["chart"]
    # 一条判断都没有的公司不分页。
    assert cb.tabs(7, 0, 12) == []
    assert [(tab["key"], tab["count"], tab["href"]) for tab in cb.tabs(7, 3, 12)] == [
        ("overview", None, "/companies/7"),
        ("views", 3, "/companies/7?tab=views"),
        ("articles", 12, "/companies/7?tab=articles"),
    ]
    assert cb.company_href(7, "overview", author="") == "/companies/7"


def test_a_company_with_filings_has_an_overview_even_if_nobody_judged_it():
    def labels(*totals, **more):
        return [(tab["label"], tab["count"]) for tab in cb.tabs(7, *totals, **more)]

    assert labels(3, 12, 5) == [("概览", None), ("判断", 3), ("文章", 12), ("财报", 5)]
    # 只被一带而过的，「文章」后面不写 0；没有文章提到的，没有这一栏。
    assert labels(0, 0, 5, mentioned=2) == [("概览", None), ("文章", None), ("财报", 5)]
    assert labels(0, 0, 5) == [("概览", None), ("财报", 5)]


def test_decorate_views_links_to_the_quoted_passage():
    items = [
        _view(1, "2026-11-01", "positive", chunk=3, anchor="p-3", quote="原句", mechanism=""),
        _view(2, "2026-11-01", "positive", chunk=None, anchor="", quote="判断 2", mechanism=""),
    ]
    cb.decorate_views(items, lambda quote, judgment: quote == judgment)
    assert items[0]["href"] == "/articles/1?chunk=3#p-3" and items[0]["detail"] is True
    # 原句和判断是同一句、别的也没有：这一行不做成可展开的。
    assert items[1]["href"] == "/articles/2" and items[1]["quote_repeats"] is True and items[1]["detail"] is False


def test_the_latest_ones_do_not_reach_back_for_years():
    """上一条在八年前的，不为了凑够两条摆在一起；这段时间里一条都没有的，照列最近两条。"""
    old = [_view(2, "2018-06-01", "positive"), _view(1, "2018-05-01", "positive")]
    items = [_view(3, "2026-11-06", "mixed"), *old]
    axis = cb.month_axis(items, "2026-11")
    assert [item["article_id"] for item in cb.author_briefs(items, axis)["main"][0]["latest"]] == [3]
    assert [item["article_id"] for item in cb.author_briefs(old, axis)["main"][0]["latest"]] == [2, 1]


def test_judgments_that_explain_the_business_follow_the_theses():
    """讲清生意怎么运转、还没归进论点的列在论点后面。归进去的、下面作者那里摆着的、一年以前的、没下判断的都不列。"""
    items = [
        _view(20, "2026-11-20", "positive", author="李四", mechanism_score=2),
        _view(9, "2026-11-06", "mixed", mechanism_score=2),
        _view(8, "2026-11-01", "positive"),
        _view(7, "2026-10-20", "positive", mechanism_score=1),
        _view(6, "2026-09-01", "positive", mechanism_score=2, judgment="作者认为，补货一个月一次"),
        _view(5, "2026-08-01", "neutral", mechanism_score=2),
        _view(4, "2026-07-01", "positive", mechanism_score=2),
        _view(3, "2026-06-01", "positive", mechanism_score=2),
        _view(2, "2026-05-01", "positive", mechanism_score=2),
        _view(1, "2025-06-01", "positive", mechanism_score=2),
    ]
    thesis = {"key": "t1", "title": "补货快", "articles": [4]}

    def loose(items):
        return [item["article_id"] for item in cb.overview(items, [thesis], 7, "2026-11")["loose"]]

    # 9、8、7 在作者那里；一位作者最多两条。李四一共就一条，下面占一行，已经写着了。
    assert loose(items) == [6, 3]
    page = cb.overview(items, [thesis], 7, "2026-11")
    assert page["loose"][0]["said"] == "补货一个月一次" and page["mechanism"] == 8
    # 采访里别人说的，「作者」不一定是他，照原样。
    guest = {**items[4], "via": "方伟", "author": "王小明"}
    assert cb.said(guest)["said"] == "作者认为，补货一个月一次"


def test_the_newest_judgment_is_named_at_the_top():
    """目录里「最近」那一行：近半年里下了判断的最新一条。只带月日，不是今年的写全；半年没人说过的没有这一行。"""
    def newest(*items, last="2026-11"):
        return cb.overview(list(items), [], 7, last)["newest"]

    latest = newest(_view(3, "2026-11-20", "neutral"), _view(2, "2026-11-06", "mixed"), _view(1, "2026-10-01", "mixed"))
    assert (latest["article_id"], latest["when"], latest["said"]) == (2, "11-06", "判断 2")
    assert newest(_view(2, "2026-12-30", "mixed"), last="2027-01")["when"] == "2026-12-30"
    assert newest(_view(2, "2026-05-30", "mixed")) is None and newest(_view(2, "日期不详", "mixed")) is None


def test_theses_read_from_how_it_earns_to_what_it_is_worth():
    """归论点的模型交回来的先后没有讲究：先摆怎么赚钱，再摆凭什么守得住，在变的随后，估值放最后。"""
    titles = [
        "新品会冲垮老店的生意", "三十倍PE已经不便宜", "渠道的壁垒正在被侵蚀", "门店网络别人难以复制", "利润主要靠抽成",
        "海外的店开得很快",
    ]
    ordered = [thesis["title"] for thesis in cb.in_reading_order([{"title": title} for title in titles])]
    assert ordered == [
        "利润主要靠抽成", "门店网络别人难以复制",
        "新品会冲垮老店的生意", "渠道的壁垒正在被侵蚀", "海外的店开得很快",  # 认不准的和在变的照原来的先后
        "三十倍PE已经不便宜",
    ]


def test_wordings_that_decide_where_a_thesis_goes():
    """拿一条认不准的（留在中间）比：排到它前面、后面，还是和它一样留在中间。"""
    middle = "海外的店开得很快"

    def place(title):
        after = cb.in_reading_order([{"title": middle}, {"title": title}])
        before = cb.in_reading_order([{"title": title}, {"title": middle}])
        return "前" if after[0]["title"] == title else "后" if before[0]["title"] == middle else "中"

    for title, where in (
        ("未来十年还是靠规模优势", "前"),  # 「未来」说的不是没有
        ("CAPEX 高了反而难以复制", "前"), ("PE 降下来了", "后"),  # 字母里夹着的 PE 不是市盈率
        ("靠早餐赚钱，正餐负责引流", "前"), ("会员店赚的是会费", "前"), ("老顾客懒得换一家", "前"),
        ("对手追上来，护城河变浅", "中"), ("跌了一半，还是不够便宜", "后"),
    ):
        assert place(title) == where, title


def test_judgments_can_show_only_those_that_explain_the_business():
    items = [
        _view(3, "2026-11-06", "positive", mechanism_score=2),
        _view(2, "2026-11-01", "negative", mechanism_score=0),
        _view(1, "2026-10-01", "negative", mechanism_score=2, author="李四"),
    ]
    block = cb.judgments(items, [], 7, mechanism=True)
    assert [item["article_id"] for item in block["items"]] == [3, 1]
    assert block["mechanism"]["current"] is True and block["mechanism"]["count"] == 2
    assert "mech" not in block["mechanism"]["href"]
    # 其他筛选带着「只看讲机制的」走。
    assert all("mech=1" in item["href"] for item in block["stances"])
    plain = cb.judgments(items, [], 7)
    assert plain["total"] == 3 and plain["mechanism"]["href"] == "/companies/7?tab=views&mech=1"
    # 「只看讲机制的」的数字跟着当前作者、态度走，和点进去的条数一样。
    lisi = cb.judgments(items, [], 7, author="李四")
    assert lisi["mechanism"]["count"] == 1
    assert cb.judgments(items, [], 7, author="李四", mechanism=True)["total"] == 1
    assert cb.judgments(items, [], 7, stance="negative")["mechanism"]["count"] == 1
    assert cb.judgments(items, [], 7, stance="positive", author="李四")["mechanism"]["count"] == 0


def test_framework_links_and_reading_list():
    links = cb.framework_links(7, "拼多多")
    from urllib.parse import parse_qs, urlsplit

    assert [link["label"] for link in links] == list(cb.FRAMEWORK)
    query = parse_qs(urlsplit(links[0]["href"]).query)
    assert query == {"company": ["7"], "q": ["拼多多 商业模式"]}
    rows = [{"id": n, "author": author} for n, author in enumerate(["甲", "甲", "甲", "乙", "丙", "丙", "丁", "戊"])]
    assert [row["id"] for row in cb.reading_list(rows)] == [0, 1, 3, 4, 5, 6]


def test_company_regex_matches_names_with_word_boundaries():
    import re

    from researchlib.web.queries import company_regex

    pattern = company_regex(
        {"name_zh": "腾讯", "name_en": "Tencent", "ticker": "00700.HK", "aliases": ["视频号", "WeChat", "Q"]}
    )
    # 和 Postgres 的 ~* 同样不分大小写；这几种写法 Python 的 re 和 ARE 一样。
    found = re.compile(pattern, re.IGNORECASE)
    assert found.search("Tencent's ads") and found.search("tencent") and found.search("讲视频号的广告")
    assert found.search("港股 00700.HK 收盘")
    assert not found.search("Tencentville") and not found.search("00700xHK") and not found.search("Q3 营收")
    assert company_regex({"name_zh": "", "aliases": []}) == ""
