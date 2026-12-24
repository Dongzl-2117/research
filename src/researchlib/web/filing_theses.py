"""论点下面配一行财报：它说的那件事，财报里现成的那个数。

论点是作者们的判断归成的。读到「提价权最强」「储能是增长最快的主业」，接着要问的是数对不对得上，这里按标题去认：

- 说到哪块业务的，那块占收入几成、比上年同期多了少了多少、毛利率；说出海的，海外占几成；美国公司说到中国的，中国占几成；
- 说提价权、毛利的，几年的毛利率；说资本开支、现金流、利润、增长的，几年的数；说见底、逐季的，最近几个单季的收入。

标题没说到这些，但说的是护城河、盈利、估值这类整家公司的事，再看那句判断里说没说。配错比不配更糟，拿不准的不配：重了
「零售」「实体」这种字，算不上说的是一回事。一条论点最多一行，几条都用得上同一个数的，标题里说到的先拿。

只排库里存好的数，不调模型。拿正式网站上 66 家的 208 条论点逐条读过。
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from researchlib.filings import books
from researchlib.filings.books import Filing
from researchlib.filings.ledger import CAPEX, CASH, NET, REVENUE
from researchlib.filings.names import chinese
from researchlib.filings.split import BUSINESS, REGION, Part, Split
from researchlib.web.filing_brief import LABELS, REST, UNITS, grown, number, part_row, passage, rate, together

MARGIN = "margin"
YEARS = 3  # 几年的数，加上今年到现在
QUARTERS = 4
# 分部之间互相卖的占到收入这么多，「占收入几成」就说不准了：英特尔的代工，大半是替自家产品做的。
INSIDE = 0.1

# 掉了这么多（%）又没写原因的，多半是卖掉了、改了口径，不摆：星巴克把中国的店转成了合资。
GONE = -40

# 说到这些，拿哪一样来对。
_ITEMS = (
    (CAPEX, re.compile("资本(?:性)?(?:开支|支出)|capex", re.I)),
    (MARGIN, re.compile("毛利|利润率|[定提]价权|(?<!估值)溢价|超额利润|盈利能力")),
    (CASH, re.compile("现金流(?!可)|现金撑|缺钱|烧钱")),
    (NET, re.compile(
        "净利润|(?:利润|盈利|业绩)(?:负)?(?:增长|下滑|下降|承压)|负利润|单?季度盈利|扭亏|转亏|亏损")),
    (REVENUE, re.compile(
        "增长(?:韧性|放缓|乏力|缺|逻辑|到头)|增速放缓|增量|高增长|需求(?:放缓|疲软)|营收(?:增长|下滑)")),
)
# 说的是其中一块生意的，整家公司的收入、净利润对不上它：「快手电商增长乏力」。
_ONE_OF_THEM = re.compile("电商|外卖|直播")
_BY_QUARTER = re.compile("见底|触底|逐季|拐点|最艰难|最坏|失速")
# 标题说的是整家公司的事，才往那句判断里找。
_WHOLE = re.compile("护城河|溢价|盈利|利润|业绩|财务|提价|分红|股息|估值|阵痛")
_ABROAD = re.compile("海外|境外|出海|全球化|国际化")
_HOME = re.compile(r"中国|内地|大陆|国内|境内|\bchina\b|united states|美国", re.I)
_NOT_HOME = re.compile("除|以外|港澳台(?!地区)|其他")
_CHINA = re.compile(r"中国|中华|\bchina\b", re.I)
_ALL_ON_ONE = re.compile("单一|集中度|过度依赖|严重依赖")
# 说的是一回事的两种叫法，换成财报里的那种。
_CALLED = (("广告", "营销服务"), ("闪购", "即时零售"))
# 一块业务的名字里，重了也算不上说的是一回事的字。
_COMMON = re.compile(
    r"业务|产品|服务|收入|相关|其[他它]|创新|分部|板块|核心|平台|技术|科技|智能|消费|生活|企业|解决方案|系统|零售|实体|投资"
    r"|品牌|商品|市场|客户|用户|渠道|全球|及|与|和|等|的|[、，,/（）()·×&]|\bAI\b|\band\b", re.I)
_CLOUD = re.compile(r"云(?!音乐|鲸)|\bcloud\b", re.I)


def match(theses: Sequence[dict], filings: Sequence[Filing], company: str) -> None:
    """给每条论点配上财报里的那个数，放在 thesis["filing"]，原地加。"""
    if not filings:
        return
    used = set()
    for read in (by_title, by_judgment):
        for thesis in theses:
            if thesis.get("filing"):
                continue
            found = read(filings, thesis["title"] or "", thesis["judgment"] or "", company)
            if found and found["text"] not in used:
                used.add(found["text"])
                thesis["filing"] = found


def by_title(filings: Sequence[Filing], title: str, _judgment: str, company: str) -> dict | None:
    if _ABROAD.search(title):
        return _abroad(filings)
    if _CHINA.search(title) and filings[0].currency != "CNY":
        return _in_china(filings)
    if found := _on_part(filings, title, company) or _on_whole(filings, title):
        return found
    return _quarters(filings) or _over_years(filings, NET) if _BY_QUARTER.search(title) else None


def by_judgment(filings: Sequence[Filing], title: str, judgment: str, _company: str) -> dict | None:
    return _on_whole(filings, judgment) if _WHOLE.search(title) else None


# —— 说到哪一块的 ——


def _on_part(filings: Sequence[Filing], title: str, company: str) -> dict | None:
    if (newest := _newest(filings, BUSINESS)) is None:
        return None
    filing, one = newest
    parts = [part for part in one.parts if part.value > 0 and not REST.match(part.name)]
    if not parts:
        return None
    if _ALL_ON_ONE.search(title):
        return _part_line(filing, one, [max(parts, key=lambda part: part.value)])
    title += "".join(written for said, written in _CALLED if said in title)
    shared = {part: _shared(chinese(part.name), title, company) for part in parts}
    best = max(parts, key=lambda part: shared[part])
    return _part_line(filing, one, [best]) if shared[best] >= 2 else None


def _newest(filings: Sequence[Filing], by: str) -> tuple[Filing, Split] | None:
    return next(((filing, one) for filing in filings if (one := filing.split(by))), None)


def _shared(name: str, title: str, company: str) -> int:
    """这块业务的名字和标题连着重了几个字。公司自己的名字不算：「京东物流」里的京东。都说到云的，算说的是云业务。"""
    if name in title:
        return len(name)
    longest = 2 if _CLOUD.search(name) and _CLOUD.search(title) else 0
    for word in _COMMON.split(name):
        for start in range(len(word)):
            for end in range(start + max(2, longest + 1), len(word) + 1):
                run = word[start:end]
                if run in title and run not in company and (len(run) >= 3 or not run.isascii()):
                    longest = len(run)
    return longest


def _abroad(filings: Sequence[Filing]) -> dict | None:
    """海外占几成、和去年比。公司按地区分了的才有。"""
    if (newest := _newest(filings, REGION)) is None:
        return None
    filing, one = newest
    home = [part for part in one.parts if _HOME.search(part.name) and not _NOT_HOME.search(part.name)]
    away = [part for part in one.parts if part not in home and part.value > 0]
    return _part_line(filing, one, away, "海外") if home and away else None


def _in_china(filings: Sequence[Filing]) -> dict | None:
    """外国公司的中国那一块占几成。"""
    if (newest := _newest(filings, REGION)) is None:
        return None
    filing, one = newest
    part = next((part for part in one.parts if _CHINA.search(part.name) and not _NOT_HOME.search(part.name)), None)
    return _part_line(filing, one, [part]) if part and part.value > 0 else None


def _part_line(filing: Filing, one: Split, parts: Sequence[Part], name: str = "") -> dict | None:
    row = part_row(filing, one, parts[0]) if len(parts) == 1 else together(filing, one, parts)
    if len(parts) == 1 and parts[0].grew is not None and parts[0].grew <= GONE and not row["why"]:
        return None
    inside = -sum(part.value for part in one.parts if part.value < 0) > one.whole * INSIDE
    size = f"收入 {row['amount']}（含卖给自家别的部门的）" if inside else f"占收入 {row['share']}"
    told = [f"{name or row['name']}{size}", *([f"同比 {row['grew']}"] if row["grew"] else []),
            *([f"毛利率 {row['margin']}"] if row["margin"] else [])]
    return {"text": "，".join(told), "when": books.period_name(filing, one.months), "href": row["href"]}


# —— 说整家公司的 ——


def _on_whole(filings: Sequence[Filing], said: str) -> dict | None:
    for item, pattern in _ITEMS:
        if item in (REVENUE, NET) and _ONE_OF_THEM.search(said):
            continue
        if pattern.search(said) and (found := _over_years(filings, item)):
            return found
    return None


def _over_years(filings: Sequence[Filing], item: str) -> dict | None:
    """最近三个财年，和今年到现在。"""
    years = [year for year in (books.latest(filings), *books.yearly(filings, YEARS)) if year][::-1]
    cells = [(year, year.figures.get("gross" if item == MARGIN else item)) for year in years]
    cells = [(year, cell) for year, cell in cells if cell]
    unit = ""
    if item == MARGIN:
        label, told = "毛利率", [(year, cell, rate(year.margin)) for year, cell in cells if year.margin is not None]
    elif item == REVENUE or item == NET and all(cell.value > 0 for _, cell in cells):
        label, told = f"{LABELS[item]}同比", [(year, cell, grown(cell)) for year, cell in cells if grown(cell)]
    else:
        label, values = LABELS[item], [cell.value / 1e8 for _, cell in cells]
        spent = [year.figures.get(CAPEX) for year, _ in cells]
        if item == CASH and all(spent):  # 说现金流的，问的是投完还剩不剩
            label, values = "经营现金流减资本开支", [
                value - less.value / 1e8 for value, less in zip(values, spent, strict=True)]
        most = max(map(abs, values), default=0)
        digits = 0 if most >= 100 else 1 if most >= 10 else 2
        told = [(year, cell, number(value, digits)) for (year, cell), value in zip(cells, values, strict=True)]
        unit = f" 亿{UNITS.get(cells[-1][0].currency, '')}" if cells else ""
    if len(told) < 2:
        return None
    cell = told[-1][1]
    return {"text": f"{label} {_chain([(year.name, text) for year, _, text in told])}{unit}", "when": "",
            "href": passage(cell.article_id, cell.at)}


def _quarters(filings: Sequence[Filing]) -> dict | None:
    """最近四个单季的收入同比。"""
    found: dict = {}
    for one in filings:
        if (cell := one.cell(REVENUE, 3)) and grown(cell):
            found.setdefault(one.end, (one, cell))
    last = [found[end] for end in sorted(found)[-QUARTERS:]]
    if len(last) < 3:
        return None
    filing, cell = last[-1]
    return {"text": f"收入同比 {_chain([(books.period_name(one, 3), grown(cell)) for one, cell in last])}", "when": "",
            "href": passage(filing.id, cell.at)}


def _chain(told: Sequence[tuple[str, str]]) -> str:
    return " → ".join(f"{when} {text}" for when, text in told)
