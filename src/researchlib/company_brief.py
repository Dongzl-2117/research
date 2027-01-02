"""公司页「概览」和公司列表用的归拢：把观点时间线按作者、按月数出来，画成态度图。

只计数和排版，不调模型，不写库。输入是 ``views.timeline`` 的结果（新的在前），每条至少有
``author``、``date``（``YYYY-MM-DD`` 或「日期不详」）、``stance``。

态度图是按月的分向柱：看好画在基线上面，看淡画在下面，两面和中性合成中间一段、跨在基线上。
方向和颜色说的是同一件事，分不清红绿也读得出；具体条数写在图下面的文字里。
"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Sequence
from datetime import date
from html import escape
from itertools import zip_longest
from urllib.parse import urlencode

from markupsafe import Markup

from researchlib import speakers

STANCE_KEYS = ("positive", "mixed", "negative", "neutral")
STANCE_WORDS = {"positive": "看好", "mixed": "两面", "negative": "看淡", "neutral": "中性"}
# 图上最少画一年，最多两年：再早的判断照样算进条数，只是不画。
AXIS_LEAST = 12
AXIS_MOST = 24
INDEX_MONTHS = 12
# 概览里一位作者列几条最近的判断，只有一位时多列一条；判断不到 MAJOR 条、或者 LATELY 个月里没再说过的作者只占一行。
LEAD = 2
SOLO_LEAD = 3
MAJOR = 3
LATELY = 6
MAIN_AUTHORS = 4
# 讲清生意怎么运转（原句那段机制分是 2）、又还没归进论点的判断，列在论点后面：近 LOOSE_MONTHS 个月里最新的几条，
# 一位作者最多 LOOSE_PER_AUTHOR 条。归进论点的那些，论点底下已经有它的原话和出处。
LOOSE_LEAD = 3
LOOSE_PER_AUTHOR = 2
LOOSE_MONTHS = 12
# 「判断」一页多少条。一条一行，比以前整张卡片摊开时的 20 条多放一倍。
PAGE_SIZE = 40
STANCE_FILTERS = (("positive", "看好"), ("mixed", "两面"), ("negative", "看淡"), ("neutral", "中性"))


def month_of(item: dict) -> str:
    """这条判断的月份 ``YYYY-MM``；没有日期（飞书文库）返回空串。"""
    date = str(item.get("date") or "")
    return date[:7] if date[:4].isdigit() and len(date) >= 7 else ""


def _back(ym: str, count: int) -> str:
    total = int(ym[:4]) * 12 + int(ym[5:7]) - 1 - count
    return f"{total // 12:04d}-{total % 12 + 1:02d}"


def _next(ym: str) -> str:
    return _back(ym, -1)


def month_axis(items: list[dict], last: str, *, least: int = AXIS_LEAST, most: int = AXIS_MOST) -> list[str]:
    """态度图的横轴：从最早一条带日期的判断那个月到 last（当前月），至少 least 个月，最多 most 个月。"""
    months = [month for month in (month_of(item) for item in items) if month and month <= last]
    start = max(min(months), _back(last, most - 1)) if months else last
    start = min(start, _back(last, least - 1))
    axis = []
    current = start
    while current <= last and len(axis) < most:
        axis.append(current)
        current = _next(current)
    return axis


def stance_counts(items: list[dict]) -> dict[str, int]:
    counts = dict.fromkeys(STANCE_KEYS, 0)
    for item in items:
        stance = item.get("stance") or ""
        if stance in counts:
            counts[stance] += 1
    return counts


def stance_tally(counts: dict[str, int]) -> list[dict]:
    """和态度图一一对应的三个数：看好、两面或中性、看淡。图上中间那段是两面加中性，这里也合在一起。"""
    middle = counts.get("mixed", 0) + counts.get("neutral", 0)
    return [
        {"key": "positive", "label": "看好", "short": "看好", "count": counts.get("positive", 0)},
        {"key": "mixed", "label": "两面或中性", "short": "两面", "count": middle},
        {"key": "negative", "label": "看淡", "short": "看淡", "count": counts.get("negative", 0)},
    ]


def monthly(items: list[dict], axis: list[str]) -> list[dict]:
    """按横轴数每个月各种态度的条数。不在横轴里的（太早的、没日期的）不进图。"""
    series = {ym: {"ym": ym, **dict.fromkeys(STANCE_KEYS, 0)} for ym in axis}
    for item in items:
        row = series.get(month_of(item))
        stance = item.get("stance") or ""
        if row is not None and stance in STANCE_KEYS:
            row[stance] += 1
    return [series[ym] for ym in axis]


def chart_peaks(groups: list[list[dict]]) -> tuple[float, float]:
    """几张图共用的上下高度：(基线以上最高, 基线以下最高)，单位是条。并排的几位作者才比得出谁说得多。"""
    up = down = 0.0
    for series in groups:
        for row in series:
            middle = (row["mixed"] + row["neutral"]) / 2
            up = max(up, row["positive"] + middle)
            down = max(down, row["negative"] + middle)
    return up, down


def _tip(row: dict) -> str:
    parts = [f"{STANCE_WORDS[key]} {row[key]}" for key in STANCE_KEYS if row[key]]
    return f"{row['ym']}：" + ("，".join(parts) if parts else "没有判断")


def stance_chart(
    series: list[dict],
    *,
    peaks: tuple[float, float] | None = None,
    height: int = 64,
    slot: int = 12,
    bar: int = 8,
    label: str = "",
) -> str:
    """按月的分向柱。SVG 横向拉伸填满容器，柱宽跟着变，高度不变；月份另用 HTML 标在图下。"""
    if not series:
        return ""
    up, down = peaks if peaks is not None else chart_peaks([series])
    total = up + down
    width = len(series) * slot
    pad = 2
    plot = height - pad * 2
    # 全是看好时基线贴底，全是看淡时贴顶；什么都没有时放中间。
    base = pad + (plot * up / total if total else plot / 2)
    unit = plot / total if total else 0.0
    name = escape(label or "按月的判断：向上看好，向下看淡")
    parts = [
        f'<svg class="stance-chart" viewBox="0 0 {width} {height}" preserveAspectRatio="none" role="img" '
        f'aria-label="{name}">',
        f'<line class="axis" x1="0" y1="{base:.1f}" x2="{width}" y2="{base:.1f}"/>',
    ]
    for index, row in enumerate(series):
        x = index * slot + (slot - bar) / 2
        middle = (row["mixed"] + row["neutral"]) * unit
        positive = row["positive"] * unit
        negative = row["negative"] * unit
        parts.append(f"<g><title>{escape(_tip(row))}</title>")
        parts.append(f'<rect class="hit" x="{index * slot}" y="0" width="{slot}" height="{height}"/>')
        # 段和段之间留 1px 底色，叠在一起也分得开。
        gap = 1.0
        if middle:
            parts.append(
                f'<rect class="bar-mid" x="{x:.1f}" y="{base - middle / 2:.1f}" width="{bar}" '
                f'height="{max(middle, 1.5):.1f}"/>'
            )
        if positive:
            top = base - middle / 2 - positive
            parts.append(
                f'<rect class="bar-pos" x="{x:.1f}" y="{top:.1f}" width="{bar}" '
                f'height="{max(positive - (gap if middle else 0), 1.5):.1f}"/>'
            )
        if negative:
            top = base + middle / 2 + (gap if middle else 0)
            parts.append(
                f'<rect class="bar-neg" x="{x:.1f}" y="{top:.1f}" width="{bar}" '
                f'height="{max(negative - (gap if middle else 0), 1.5):.1f}"/>'
            )
        parts.append("</g>")
    parts.append("</svg>")
    return "".join(parts)


def axis_ticks(axis: list[str]) -> list[dict]:
    """图下的月份：第一个月、每年一月、最后一个月的位置（百分比）。挨得太近的让给后一个。"""
    if not axis:
        return []
    ticks: list[dict] = []
    count = len(axis)
    for index, ym in enumerate(axis):
        edge = index in (0, count - 1)
        if not edge and not ym.endswith("-01"):
            continue
        left = round((index + 0.5) / count * 100, 2)
        label = f"{ym[:4]}年{int(ym[5:7])}月" if index == 0 or ym.endswith("-01") else f"{int(ym[5:7])}月"
        if ticks and left - ticks[-1]["left"] < 16:
            if index == count - 1 and len(ticks) > 1:
                ticks.pop()
            else:
                continue
        ticks.append({"label": label, "left": left})
    return ticks


def _lately(own: list[dict], lead: int, window: set[str]) -> list[dict]:
    """最近几条。跨度大的不凑数：上一条还在八年前的，只列图上这段时间里的；这段时间里一条都没有的照列。"""
    newest = own[:lead]
    return [item for item in newest if month_of(item) in window] or newest


def author_briefs(
    items: list[dict], axis: list[str], *, lead: int = LEAD, major: int = MAJOR, cap: int = MAIN_AUTHORS
) -> dict:
    """概览「作者观点」：近半年还在说的作者各占一段（态度图、各态度条数、最近几条判断），别的一位一行。

    图上这段时间里说得多的排前面。判断不到 major 条的、半年没再说过的只占一行，写明最近一次是哪天：腾讯的 Thompson 停在
    2020 年，占着一大段会让人当成现在的看法。一位都不到时，判断多的照样各占一段。
    带日期的判断在图上这段时间里不到 major 条的不画图：一两根柱子读不出走向，条数写在字里就够了。
    返回 {"main": [...], "minor": [...], "total": 条数, "ticks": 横轴刻度, "charted": 有没有画图}；
    main 里的图共用一个高度。采访里别人说的不算在作者名下，合成一行「受访的人」，前面写上名字；
    不画图，几个人的看法连不成走向。另成一栏的（``bylines``）也只占一行：写公司多是说好，画出来的走向说明不了什么。
    """
    by_author: dict[str, list[dict]] = {}
    for item in items:
        by_author.setdefault(speakers.group(item), []).append(item)
    window, lately = set(axis), set(axis[-LATELY:])
    rows = []
    for name, own in by_author.items():
        dated = sorted(item["date"] for item in own if month_of(item))
        counts = stance_counts(own)
        rows.append(
            {
                "name": name,
                "count": len(own),
                "recent": sum(1 for item in own if month_of(item) in window),
                "counts": counts,
                "tally": [part for part in stance_tally(counts) if part["count"]],
                "first": dated[0] if dated else "",
                "last": dated[-1] if dated else "",
                "series": monthly(own, axis),
                "latest": _lately(own, lead, window),
            }
        )
    rows.sort(key=lambda row: (-row["recent"], -row["count"], row["name"]))
    aside = {speakers.GUESTS, *(speakers.group(item) for item in items if item.get("column"))}
    authors = [row for row in rows if row["name"] not in aside] or rows
    often = [row for row in authors if row["count"] >= major]
    main = ([row for row in often if row["last"][:7] in lately] or often or authors)[:cap]
    if len(main) == 1:
        main[0]["latest"] = _lately(by_author[main[0]["name"]], SOLO_LEAD, window)
    chosen = {row["name"] for row in main}
    minor = [row for row in rows if row["name"] not in chosen]
    drawn = [row for row in main if row["recent"] >= major and row["name"] not in aside]
    peaks = chart_peaks([row["series"] for row in drawn])
    for row in main:
        row["chart"] = ""
    for row in drawn:
        row["chart"] = stance_chart(row["series"], peaks=peaks, label=f"{row['name']}按月的判断：向上看好，向下看淡")
    return {
        "main": main,
        "minor": minor,
        "total": len(items),
        "ticks": axis_ticks(axis),
        "charted": bool(drawn),
    }


def loose_views(items: list[dict], theses: list[dict], brief: dict, axis: list[str]) -> list[dict]:
    """讲清生意怎么运转、还没归进哪条论点的判断，新的在前。「作者观点」里已经摆着的不再列。

    作者名下最近几条常年是事件评论，讲生意的被挤掉，所以另列；归进论点的由论点说，这里只补论点还没收的。
    """
    sorted_in = {ref for thesis in theses for ref in thesis.get("articles") or []}
    shown = {id(item) for row in brief["main"] for item in row["latest"]}
    recent = set(axis[-LOOSE_MONTHS:])
    main = {row["name"] for row in brief["main"]}
    picked: list[dict] = []
    per: dict[str, int] = {}
    for item in items:
        name = speakers.group(item)
        if (
            item.get("mechanism_score") != 2
            or item.get("stance") == "neutral"
            or month_of(item) not in recent
            or item["article_id"] in sorted_in
            or id(item) in shown
            or name not in main
            or per.get(name, 0) >= LOOSE_PER_AUTHOR
        ):
            continue
        per[name] = per.get(name, 0) + 1
        picked.append(item)
        if len(picked) >= LOOSE_LEAD:
            break
    return picked


# 论点照读的先后排（``in_reading_order``），只看标题。认不准的留在中间、照原来的先后，排错了也只是先后不同。
# 估值、回报、分红：放最后，知道是什么生意才谈得上贵不贵。
_PRICED = re.compile(r"估值|市值|市盈率|(?<![A-Za-z])PE(?![A-Za-z])|回报|年化|收益|分红|回购|股东|好价格|不够便宜|跑赢")
# 怎么赚钱、是什么生意：放最前。
_EARNS = re.compile(
    r"变现|印钞机|收租|抽成|佣金|最赚钱|赚取|赚的是|赚辛苦钱|靠.{1,8}赚钱|只卖|利润核心|利润的来源|主导.*利润"
    r"|(?:利润|业绩|收入)高度依赖|是.*(?:公司|生意|操盘手)$")
# 凭什么守得住：排第二。
_HOLDS = re.compile(
    r"护城河|壁垒|垄断|独占|优势|取胜|守住|心智|粘性|定价权|提价权|溢价|第一选择|最擅长|站稳脚跟|做出最好"
    r"|不需再投入|难以复制|难以替代|难撼动|难效仿|学不会|懒得|没人能|无人能|靠.*实现")
# 说的是它没有、守不住、正在被人拿走：是在变的事，留在中间。
_SHAKEN = re.compile(
    r"没有|不是|不足|不够|不再|不垄断|缺少|难有|未(?!来)|失去|侵蚀|动摇|颠覆|削弱|变浅|弱于|限制|守不住|难以维持|难以收回|变成|风险")


def in_reading_order(theses: list[dict]) -> list[dict]:
    """论点的先后：怎么赚钱，凭什么守得住，在变的是什么，最后是估值和回报。同一类里照归论点时的先后。

    归论点的模型交回来的先后没有讲究：谷歌头一条是「AI搜索会颠覆搜索引擎广告模式」，「搜索广告依然是谷歌的印钞机」排在
    最后，从上往下读要读完才知道它靠什么赚钱。
    """
    def rank(thesis: dict) -> int:
        title = thesis.get("title") or ""
        if _PRICED.search(title):
            return 3
        if _SHAKEN.search(title):
            return 2
        return 0 if _EARNS.search(title) else 1 if _HOLDS.search(title) else 2

    return sorted(theses, key=rank)


def month_groups(items: list[dict]) -> list[dict]:
    """判断列表按月分组，顺序不动（新的在前）。没日期的归到「日期不详」。"""
    groups: list[dict] = []
    for item in items:
        key = month_of(item)
        if not groups or groups[-1]["key"] != key:
            label = f"{key[:4]} 年 {int(key[5:7])} 月" if key else "日期不详"
            groups.append({"key": key, "label": label, "items": []})
        groups[-1]["items"].append(item)
    return groups


def has_detail(item: dict) -> bool:
    """这条判断点开有没有东西看：理由、风险、推翻条件、验证指标、原句。都没有就不做成可展开的。"""
    return bool(
        item.get("angles")
        or item.get("mechanism")
        or item.get("risks")
        or item.get("falsifiers")
        or item.get("metrics")
        or (item.get("quote") and not item.get("quote_repeats"))
    )


def index_marks(rows: list[dict], last: str, *, months: int = INDEX_MONTHS) -> dict[int, dict]:
    """公司列表上每家公司的一格：各态度条数、近 months 个月的小图。

    rows：[{company_id, stance, month, n}]，哪个月（那个月 1 号，没有日期的是空的）各有几条（``views.list_marks``）。
    小图各家各自定高，只看自己的起伏。
    """
    axis = [_back(last, offset) for offset in range(months - 1, -1, -1)]
    counts: dict[int, dict[str, int]] = {}
    series: dict[int, dict[str, dict]] = {}
    for row in rows:
        company_id, stance = int(row["company_id"]), row["stance"]
        if company_id not in counts:
            counts[company_id] = dict.fromkeys(STANCE_KEYS, 0)
            series[company_id] = {ym: {"ym": ym, **counts[company_id]} for ym in axis}
        counts[company_id][stance] += row["n"]
        if row["month"] and (shown := series[company_id].get(f"{row['month']:%Y-%m}")):
            shown[stance] += row["n"]
    return {
        company_id: {
            "count": sum(own.values()),
            "tally": [{"key": key, "label": label, "count": own[key]} for key, label in STANCE_FILTERS],
            "chart": stance_chart(
                list(series[company_id].values()), height=26, slot=7, bar=5, label="近一年按月的判断"),
        }
        for company_id, own in counts.items()
    }


def index_start(last: str, *, months: int = INDEX_MONTHS) -> date:
    """列表上的小图从哪个月画起：那个月 1 号。last 是当前月（``YYYY-MM``）。"""
    return date.fromisoformat(_back(last, months - 1) + "-01")


# —— 页面上下文：公司页三页各自要的东西。路由只管取数，怎么归拢在这里，预览和测试也用同一份 ——


def company_href(company_id: int, tab: str = "", **params) -> str:
    """公司页的地址。概览是默认页，不带 tab；空的参数不写。"""
    query = [("tab", tab)] if tab and tab != "overview" else []
    query += [(key, value) for key, value in params.items() if value not in ("", None)]
    return f"/companies/{company_id}" + (f"?{urlencode(query)}" if query else "")


def decorate_views(items: list[dict], repeats) -> list[dict]:
    """给每条判断挂上原文地址（对得上原句就落到那一段）、摘句是不是在重复判断、点开有没有东西看。

    repeats 是 ``views.quote_repeats``，从外面传进来，这个模块就不用连数据库那一串依赖。
    """
    for item in items:
        href = f"/articles/{item['article_id']}"
        if item.get("chunk") is not None:
            href += f"?chunk={item['chunk']}" + (f"#{item['anchor']}" if item.get("anchor") else "")
        item["href"] = href
        item["quote_repeats"] = repeats(item.get("quote") or "", item.get("judgment") or "")
        item["detail"] = has_detail(item)
    return items


# 归拢论点时观点按「[v文章编号]」喂给模型，模型常把这个编号原样写进分歧、变化和原话里（「v460认为……」）。
# 编号一律是小写的 v 加整数；「DeepSeek V3」「FSD V12/V14」「v12.5」是产品的版本，照原样写。
VIEW_REF = re.compile(r"(?<![A-Za-z0-9])v(\d{1,9})(?![A-Za-z0-9]|\.\d)")
# 「FSD v12」：编号前面紧挨着英文名字。
AFTER_LATIN = re.compile(r"[A-Za-z0-9] ?$")
EVIDENCE_REF = re.compile(r"^\s*[\[［【(（]?[vV](\d{1,9})[\]］】)）]?\s*[：:，,]?\s*")
REF_FILLERS = " 在于和与、的"
REF_JOINER = re.compile(r"\s*(?:[、，,/]|和|与|及)\s*")
SENTENCE_BREAK = re.compile(r"[。；;！？\n]")
SOMEONE = re.compile("观点|有人|多篇|多人")


def _ref_label(view: dict, *, bare: bool) -> str:
    """一处「v460」换成的字：作者加日期；bare 是名字刚写过，只写日期。"""
    dated = bool(month_of(view))
    author = view.get("author") or ""
    if bare or not author:
        return view["date"] if dated else "原文"
    return f"{author} {view['date']}" if dated else author


def _ref_link(view: dict, *, bare: bool) -> str:
    title = escape(view.get("title") or "", quote=True)
    label = escape(_ref_label(view, bare=bare))
    return f'<a class="ref" href="/articles/{int(view["article_id"])}" title="{title}">{label}</a>'


def _just_named(seen: str, author: str, authors: Collection[str]) -> bool:
    """正在写的这一句里，最近提到的作者是不是这一位，后面又没有换成「也有观点」「有人」。"""
    sentence = SENTENCE_BREAK.split(seen)[-1]
    at, _length, name = max(
        ((sentence.rfind(name), len(name), name) for name in authors if name in sentence), default=(0, 0, "")
    )
    return name == author and not SOMEONE.search(sentence, at)


def name_refs(text: str, by_article: dict[int, dict]) -> Markup:
    """论点文字里的「v460」换成读得懂的出处：作者和日期，连到那篇文章。

    前面紧挨着这位作者的名字（「方伟v533承认」「方伟在v709称」）时只写日期。括号里的（「（v112、v314）」）和几个连着
    写的，这一句里刚提过这位作者的也只写日期，没提过就写上名字：「仍有观点认为……（v26289）」要看得出是谁说的。
    后面紧跟着名字的（「v533 方伟认为」）那个名字不再写，免得说两遍。时间线上找不到的编号（那条观点后来没了）
    写成「另一篇」，不给链接；找不到、前面又紧挨着英文名字的是产品的版本（「FSD v12」），不动。其余文字照样转义。
    """
    text = str(text or "")
    authors = {str(view["author"]) for view in by_article.values() if view.get("author")}
    out: list[str] = []
    seen = ""  # 读者看到的字，写到这里为止
    cursor = 0
    after_ref = False
    for match in VIEW_REF.finditer(text):
        before = text[cursor : match.start()]
        out.append(escape(before))
        seen += before
        cursor = match.end()
        view = by_article.get(int(match.group(1)))
        if view is None:
            plain = match.group(0) if AFTER_LATIN.search(text[: match.start()]) else "另一篇"
            out.append(plain)
            seen += plain
            after_ref = False
            continue
        author = view.get("author") or "\0"
        named = text[: match.start()].rstrip(REF_FILLERS).endswith(author)
        grouped = before.endswith(("（", "(")) or (after_ref and REF_JOINER.fullmatch(before) is not None)
        bare = named or (grouped and _just_named(seen, author, authors))
        out.append(_ref_link(view, bare=bare))
        seen += _ref_label(view, bare=bare)
        after_ref = True
        # 「v460 方伟认为」：名字链接里已经有了，后面那个不再写。
        rest = text[match.end() :].lstrip()
        if not named and rest.startswith(author):
            cursor = len(text) - len(rest) + len(author)
    out.append(escape(text[cursor:]))
    return Markup("".join(out))


def evidence_lines(
    lines: list[str], by_article: dict[int, dict], chinese: Sequence[str] = (), quoted: Sequence[str] = ()
) -> list[dict]:
    """论点的原话：开头的「v460：」拆出来当出处，页面上写在原话后面。

    chinese：英文原话在译文里的那一句；quoted：作者引别人的，引自哪里。都和 lines 一条对一条（``theses.present``），
    没有的是空串。
    """
    shaped = []
    for line, zh, cited in zip_longest(lines or [], chinese or [], quoted or [], fillvalue=""):
        line = str(line or "")
        match = EVIDENCE_REF.match(line)
        view = by_article.get(int(match.group(1))) if match else None
        body = line[match.end() :] if match else line
        if not body.strip():
            continue
        shaped.append(
            {
                "text": body,
                "zh": zh,
                "quoted": cited,
                "source": Markup(_ref_link(view, bare=False)) if view else None,
            }
        )
    return shaped


SELF = re.compile(r"^作者认为[，,：:]?\s*")


def said(item: dict) -> dict:
    """名字已经写在前面的地方，判断开头的「作者认为」不再写。采访里别人说的不动：那里的「作者」不一定是他。"""
    text = item.get("judgment") or ""
    return {**item, "said": text if item.get("via") else SELF.sub("", text) or text}


def pointed(thesis: dict) -> set[int]:
    """论点的几段话里点到的观点编号（「v460」）：链接上悬停要写那一篇的标题。"""
    texts = [thesis.get(key) or "" for key in ("judgment", "mechanism", "changes", "disagreement")]
    found = {int(ref) for text in texts for ref in VIEW_REF.findall(text)}
    return found | {int(match.group(1)) for line in thesis.get("evidence") or []
                    if (match := EVIDENCE_REF.match(str(line or "")))}


def overview(
    items: list[dict], theses: list[dict], company_id: int, last: str,
    *, dress: Callable[[list[dict]], object] = len,
) -> dict:
    """概览：主要论点、还没归进论点的几条、作者观点。theses 是 ``theses.present`` 的结果。

    dress 收拾要摆出来的几条（补标题、挂原文地址），就地改；不给就用原样的。
    返回 {"brief": 各位作者, "theses": 论点, "loose": 还没归进论点的, "mechanism": 讲机制的一共几条}。
    """
    axis = month_axis(items, last)
    brief = author_briefs(items, axis)
    loose = loose_views(items, theses, brief, axis)
    refs = set().union(*map(pointed, theses))
    dress([item for row in brief["main"] + brief["minor"] for item in row["latest"]] + loose
         + [item for item in items if item["article_id"] in refs])
    for row in brief["main"] + brief["minor"]:
        row["href"] = company_href(company_id, "views", author=row["name"])
        row["latest"] = [said(item) for item in row["latest"]]
    by_article = {item["article_id"]: item for item in items}
    shaped = []
    for thesis in theses:
        dates = [
            by_article[ref]["date"]
            for ref in thesis.get("articles") or []
            if ref in by_article and month_of(by_article[ref])
        ]
        judgment = thesis.get("judgment") or ""
        shaped.append(
            {
                **thesis,
                # 判断和标题一字不差的只写标题。
                "judgment": name_refs(judgment, by_article) if judgment != thesis.get("title") else "",
                "mechanism": name_refs(thesis.get("mechanism") or "", by_article),
                "changes": name_refs(thesis.get("changes") or "", by_article),
                "disagreement": name_refs(thesis.get("disagreement") or "", by_article),
                "evidence": evidence_lines(
                    thesis.get("evidence") or [], by_article, thesis.get("evidence_zh") or (),
                    thesis.get("evidence_from") or ()),
                "latest": max(dates) if dates else "",
                "href": company_href(company_id, "views", thesis=thesis["key"]),
            }
        )
    return {
        "brief": brief,
        "theses": shaped,
        "loose": [said(item) for item in loose],
        "mechanism": sum(1 for item in items if item.get("mechanism_score") == 2),
    }


def judgments(
    items: list[dict],
    theses: list[dict],
    company_id: int,
    *,
    author: str = "",
    stance: str = "",
    thesis_key: str = "",
    mechanism: bool = False,
    page: int = 1,
    size: int = PAGE_SIZE,
) -> dict:
    """「判断」一页：按作者、态度、论点筛，按月分组。每个筛选项上的数字都按另外几项当前的选择算。

    mechanism：只看讲机制的（原句那段机制分是 2）。
    """
    thesis = next((item for item in theses if item["key"] == thesis_key), None)
    scoped = items
    if thesis is not None:
        wanted = set(thesis.get("articles") or [])
        scoped = [item for item in items if item["article_id"] in wanted]
    known = {key for key, _label in STANCE_FILTERS}
    stance = stance if stance in known else ""
    # 「只看讲机制的」上的数字也按当前的作者、态度算，点进去看到的条数和它一样。
    mechanism_total = sum(
        1
        for item in scoped
        if item.get("mechanism_score") == 2
        and (not author or speakers.group(item) == author)
        and (not stance or item.get("stance") == stance)
    )
    if mechanism:
        scoped = [item for item in scoped if item.get("mechanism_score") == 2]
    by_stance = [item for item in scoped if not stance or item.get("stance") == stance]
    by_author = [item for item in scoped if not author or speakers.group(item) == author]
    chosen = [item for item in by_author if not stance or item.get("stance") == stance]
    keep = {"thesis": thesis["key"] if thesis else "", "mech": "1" if mechanism else ""}

    def href(**params) -> str:
        return company_href(company_id, "views", **{**keep, **params})

    names: dict[str, int] = {}
    for item in by_stance:
        names[speakers.group(item)] = names.get(speakers.group(item), 0) + 1
    if author and author not in names:
        names[author] = 0
    authors = [{"label": "全部作者", "count": len(by_stance), "href": href(stance=stance), "current": not author}]
    for name, count in sorted(names.items(), key=lambda pair: (-pair[1], pair[0])):
        authors.append(
            {"label": name, "count": count, "href": href(author=name, stance=stance), "current": author == name}
        )
    counts = stance_counts(by_author)
    stances = [{"label": "全部", "count": len(by_author), "href": href(author=author), "current": not stance}]
    for key, label in STANCE_FILTERS:
        if counts[key] or stance == key:
            link = href(author=author, stance=key)
            stances.append({"label": label, "count": counts[key], "href": link, "current": stance == key})
    pages = max(1, -(-len(chosen) // size))
    page = min(max(1, page), pages)
    shown = chosen[(page - 1) * size : page * size]
    scope = None
    mechanism_pill = {
        "count": mechanism_total,
        "current": mechanism,
        "href": company_href(
            company_id, "views", thesis=keep["thesis"], author=author, stance=stance, mech="" if mechanism else "1"
        ),
    }
    if thesis_key:
        clear = company_href(company_id, "views", author=author, stance=stance, mech=keep["mech"])
        scope = {"key": thesis_key, "title": thesis["title"] if thesis else "", "clear": clear}
    return {
        "groups": month_groups(shown),
        "items": shown,
        "authors": authors,
        "stances": stances,
        "thesis": scope,
        "mechanism": mechanism_pill,
        "author": author,
        "stance": stance,
        "page": page,
        "pages": pages,
        "prev": href(author=author, stance=stance, vpage=page - 1 if page > 2 else "") if page > 1 else "",
        "next": href(author=author, stance=stance, vpage=page + 1) if page < pages else "",
        "total": len(chosen),
    }


# 公司页顶上按框架检索的几个词：点了就是检索页「公司名 + 这个词」，范围限在提到它的文章里。
# 不放「风险」：没人认真讲过它有什么问题的公司，点进去全是顺带提到这个词的段落。想查的自己搜。
FRAMEWORK = ("商业模式", "护城河", "成本结构", "管理层", "企业文化", "估值")


def framework_links(company_id: int, name: str) -> list[dict]:
    return [
        {"label": word, "href": "/search?" + urlencode({"company": company_id, "q": f"{name} {word}"})}
        for word in FRAMEWORK
    ]


# 「先读这几篇」：一位作者最多几篇，一共几篇。
READING_PER_AUTHOR = 2
READING_LEAD = 6


def reading_list(rows: list[dict], *, per_author: int = READING_PER_AUTHOR, lead: int = READING_LEAD) -> list[dict]:
    """rows 已按讲机制的段落数从多到少排（``queries.company_reading``），每行带 author。每位作者只取前几篇。"""
    picked: list[dict] = []
    per: dict[str, int] = {}
    for row in rows:
        author = row.get("author") or ""
        if per.get(author, 0) >= per_author:
            continue
        per[author] = per.get(author, 0) + 1
        picked.append(row)
        if len(picked) >= lead:
            break
    return picked


def tabs(
    company_id: int, views_total: int, articles_total: int, filings_total: int = 0, *, mentioned: int = 0,
    report: bool = False, page: bool = False,
) -> list[dict]:
    """公司页顶上几页。articles_total 是深入谈它的文章，mentioned 连一带而过的也算。

    没有判断的没有「判断」，连财报也没收的没有「概览」；没收财报的没有「财报」；收了财报、没有文章提到的没有「文章」。
    写好了报告的公司，「报告」排第一、是不带 tab 的默认页，概览要写明 ?tab=overview。只剩一页就不分。
    """
    found = [
        ("report", "报告", None, report),
        ("overview", "概览", None, views_total or filings_total or page),
        ("views", "判断", views_total, views_total),
        ("articles", "文章", articles_total or None, articles_total or mentioned or not filings_total),
        ("filings", "财报", filings_total, filings_total),
    ]
    shown = [
        {"key": key, "label": label, "count": count, "href": _tab_href(company_id, key, report)}
        for key, label, count, wanted in found if wanted
    ]
    return shown if len(shown) > 1 else []


def _tab_href(company_id: int, key: str, report: bool) -> str:
    """有报告时不带 tab 的地址开报告，概览要写明。"""
    if key == "report":
        return company_href(company_id)
    if key == "overview" and report:
        return company_href(company_id) + "?tab=overview"
    return company_href(company_id, key)
