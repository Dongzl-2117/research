"""几种问法各去找哪些原文（ask_forms）。

读者自己打的问题（free）按那句话找一遍就够；现成的问法知道自己要写什么，所以找得更有方向：

- explain、critique：按固定的（或模型补的）几个方面各找一遍，一篇里多取几段。explain 另外单找一遍新近的。
- compare：两家各找一遍，再找同时谈到两家的，三份合起来，谁也不会把对方挤掉。
- explain、compare、critique：收了财报的公司，把它自己的利润表带上（ask_books）。按相关度找，财报里排在前面的是
  各地区收入、成本明细这类段落，利润表本身进不来，一笔账只好从作者文章里的约数凑。公司在财报里自己讲生意、对手、
  长处、战略的那几节也带上，讲风险的只有挑毛病才带（_with_words）。
- change：先列出这位作者写过这家公司的全部文章，再保证每篇至少有一段。只按相关度取，前几十名会漏掉转折和
  后来的结论（样稿第一稿就因此把转折的月份写错过）。
- debate：按作者轮流取，一半留给新近的：要写到各人现在怎么看。公司财报没有立场，这里不找它，change 里也不能选它；
  别的问法照样用它的数。
- free：问的是财报这份文件的（「分析一下拼多多最近的财报」），把那一份读全，最多占一半的份量，点名招股书、投资者问答、
  电话会的一样；问公司报的一个数、没提财报的，公司讲它的那一段也读；问怎么赚钱、对手是谁的，读公司自己讲这个的那几节
  （_with_filings）。
- day：这一天的几篇整篇给，再拿每一篇的要点去更早的文章里找：同一位作者从前怎么说，别的作者怎么看。
- line、here：这篇文章本身。before、against：拿选中的那句去别处找，去掉这篇自己和转载。

英文原文有中文译文的，换成译文里的同一段再交给模型：读者点开看到的、旁边摆的原话都是中文。
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import replace
from datetime import date, datetime, timedelta
from itertools import chain, islice, zip_longest
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from researchlib import ask_books, ask_forms, asked_when, embeddings, products
from researchlib.ask_quotes import sentences, squash
from researchlib.chunks import OCR_ORD_BASE, TRANSLATION_ORD_BASE, current_chunk_sql
from researchlib.filings import RELATIONS, UPDATE, plain, series, title_parts
from researchlib.filings import row as cells_in
from researchlib.filings.accounts import FIGURES, figures
from researchlib.filings.subjects import EARNING, RISKS, RIVALS, STRENGTHS, SUBJECTS, Subject
from researchlib.mentions import iter_alias_specs, load_company_rows
from researchlib.own_words import OwnWords
from researchlib.retrieval import (
    _SELECT_COLUMNS,
    ASPECTS_KEY,
    BUDGETS,
    BUSINESS,
    CONTEXT_PURPOSES,
    CONTEXT_SHARE,
    Budget,
    CompanyTold,
    Passage,
    Query,
    Retrieval,
    _article_rows,
    _EvidenceCopies,
    _filings_ahead,
    _form_tsquery_sql,
    _ord_range,
    _own_trades,
    _papers_wanted,
    _passage_from_row,
    _usable_forms,
    asked_filings,
    attach_context,
    cached_matcher,
    in_its_words,
    mechanism_scores,
    official_ids,
    picked_by_company,
    picked_of,
    retrieve,
    told_by_company,
    told_of,
)
from researchlib.sources import authored_sources, called, timeline_sources
from researchlib.web.queries import Scope, scope_clause

# 固定的方面加上模型补的几条，一共最多按意思找这么多遍。
ASPECT_LIMIT = 14
# 一篇最多取几段。写到这家公司的文章不多、凑不满一半名额时，放宽再找一遍。
PER_ARTICLE = 4
PER_ARTICLE_WIDE = 14
# 这位作者写过的文章清单最多列这么多行，隔着取。清单和资料一起占写文章那一步的地方，只为看出时间上有没有缺一段。
LISTED = 60
# 新近的另找一遍，往前看这么多天。只按相关度取，库里十年的文章会把最近几个月的几篇挤掉：12-23 量「Meta 的 AI 投入」，
# 方伟和 Thompson 最近一次谈它的两篇都没排进 240 段。
RECENT_DAYS = 300
# 问的是好几期财报的，最多读这么多份。
FILINGS_READ = 4
# 点名要的是招股书、投资者问答、逐字稿的，讲他问的那一块的最多带这么多段，一份一段：管理层每次答的不一样。
PAPERS_TOLD = 10
# A 股的一季报、三季报只有几张表：写成句子的不到这么多字。357 份里 A 股季报多半在一千五以下，别的几乎都在两千以上。
TABLES_ONLY = 2000
_QUARTER = re.compile(r"第[一三]季度报告$")
_SENTENCE = re.compile(r"。|[a-z]\.(?:\s|$)")
# 公司在财报里自己讲生意的（filings.business），一样最多读几段，一家一共最多几段。
EACH_SUBJECT, EACH_COMPANY = 3, 10
# 美股年报开头这一章有几十页，讲公司做什么，数和原因都在后面几章（filings.glossary）。
BUSINESS_CHAPTER = "业务介绍"
# 按天的那一页：这一天的几篇整篇给，最多占这么多，别的留给更早的。
DAY_SHARE = 0.7
# 一天里拿来往前找的最多几篇（字多的先来），每篇往前找几条，一篇文章只取一条。
DAY_ARTICLES = 12
EARLIER_EACH = Budget(6, 6000, 1)
# 快答和文章页的问法要一次读完：正文、前后文加每段的题头不超过这么多字（ask.SINGLE_CALL_CHARS 留一点余地）。
FAST_CHARS = 38000
HEAD_CHARS = 80


def check(form: dict, scope: Scope, sources) -> None:
    """填的内容和范围对不对得上。不对抛 ValueError（中文，直接给人看）。"""
    if ask_forms.of(form).article:
        if scope.article_id is None:
            raise ValueError("这种问法要在一篇文章里用，请求里带上 article")
    elif scope.article_id is not None and form["id"] != "free":
        raise ValueError("该模板需要检索全库，不能限定在一篇文章内")
    if form["id"] == "change":
        names = sorted({source.author for source in authored_sources(sources) if source.author})
        if form["slots"]["author"] not in names:
            raise ValueError(f"库内没有{form['slots']['author']}的文章，可选作者：{'、'.join(names)}")


def recognise(conn, question: str, scope: Scope, sources) -> dict:
    """自己打的（或者接口交来的）一句话按哪种问法写：正好是搜索页上某一句现成的问法，按那一种；只写了一家公司的名字，
    是要讲懂它（explain）；别的都是 free。"""
    form = ask_forms.match(question)
    if form is None and _is_company(conn, question):
        form = ask_forms.clean("explain", {"company": question})
    if form is None and _on_one_day(question, scope, sources):
        form = ask_forms.clean("day", {"day": scope.date_from.isoformat()})
    if form is not None:
        try:
            check(form, scope, sources)
            return form
        except ValueError:
            pass  # 只是写得像，范围或作者对不上：照普通问题答。
    return ask_forms.clean("free", {"question": question})


def _on_one_day(question: str, scope: Scope, sources) -> bool:
    """「昨天讲了什么」，没点是谁的。是哪一天看范围：搜索页照这句话填好了。"""
    if scope.date_from is None or scope.date_from != scope.date_to:
        return False
    when = asked_when.read(question, scope.date_to, called(sources))
    return when is not None and when.everything and not when.authors


def _besides_days(text: str, scope: Scope, sources) -> str:
    """范围就是问题里写的那几天了，日子这几个字不拿去找。"""
    if scope.date_from is None and scope.date_to is None:
        return text
    when = asked_when.read(text, scope.date_to or date.today(), called(sources))
    return text if when is None else " ".join(when.authors) if when.everything else when.rest


def _is_company(conn, text: str) -> bool:
    """这几个字正好是公司表里一家的名字（「开市客」「Costco」）。"""
    text = text.strip()
    if not 2 <= len(text) <= ask_forms.NAME_CHARS:
        return False
    rows = load_company_rows(conn)
    spans = cached_matcher("aho", rows).spans(text) if rows else []
    return any(span[0] == 0 and span[1] == len(text) for span in spans)


# 公司名后面跟着找的几个词，讲生意的见 retrieval.BUSINESS。
DIFFERENCE = "对比 差别"
OPINION = "看法 估值"


def search_text(form: dict) -> str:
    """主要拿这句去找，模型也按它补同义词。"""
    slots = form["slots"]
    if form["id"] == "explain":
        return f"{slots['company']} {BUSINESS}"
    if form["id"] == "compare":
        return f"{slots['a']} 和 {slots['b']} {BUSINESS} {DIFFERENCE}"
    if form["id"] == "change":
        return f"{slots['company']} {OPINION}"
    return next(iter(slots.values()))


def gather(conn, form: dict, scope: Scope, sources, *, purpose: str, expansions: dict | None = None) -> Retrieval:
    """这种问法的原文。purpose 同 retrieval.BUDGETS：display 是登记时先列的，deep 交给模型，fast 一次读得完。"""
    find = {
        "explain": _explain, "compare": _compare, "change": _change, "debate": _debate, "critique": _critique,
        "free": _free, "day": _day, "line": _line, "here": _line, "before": _before, "against": _against,
    }[form["id"]]
    found = find(conn, form, scope, sources, purpose, expansions or {})
    found.passages = in_chinese(conn, found.passages)
    if find is not _line:
        # 读者停在一篇文章里问的，截图里别人说的话也可能正是问的那句，照原样。
        found.passages = _by_authors(conn, sources, found.passages, inside=scope.article_id is not None)
    if purpose == "fast":
        found.passages = _fit(found.passages, FAST_CHARS)
    return found


def _by_authors(conn, sources, passages: list[Passage], *, inside: bool) -> list[Passage]:
    """去掉别人在评论区、聊天截图里说的，作者贴出来的 AI 报告（OwnWords），一句都不剩的不要。"""
    own = OwnWords(conn, sources, passages, inside=inside)
    for passage in passages:
        passage.body = own(passage, passage.body)
        passage.before, passage.after = (
            "" if own.reported(passage, step) else own(passage, text)
            for text, step in ((passage.before, -1), (passage.after, 1))
        )
    return [passage for passage in passages if passage.body.strip()]


def _budget(purpose: str, share: float = 1.0) -> Budget:
    whole = BUDGETS[purpose]
    return Budget(max(6, int(whole.passages * share)), int(whole.chars * share), PER_ARTICLE)


def _search(conn, text, scope, sources, purpose, expansions, budget: Budget, **options) -> Retrieval:
    options = {"aspect_limit": ASPECT_LIMIT, "narrow": False, **options}
    found = retrieve(conn, text, scope, sources, purpose=purpose, expansions=expansions, budget=budget, **options)
    if purpose != "display" and len(found.passages) < budget.passages // 2:
        wide = replace(budget, per_article=PER_ARTICLE_WIDE)
        found = retrieve(conn, text, scope, sources, purpose=purpose, expansions=expansions, budget=wide, **options)
    return found


def _about_company(conn, name, words, scope, sources, purpose, expansions, budget: Budget) -> Retrieval:
    """谈这家公司这几件事的段落。库里写到它、却一个词都对不上的，只按公司找。"""
    found = _search(
        conn, f"{name} {words}", scope, sources, purpose, expansions, budget, drop=_never_named(conn, name))
    return found if found.passages else _search(conn, name, scope, sources, purpose, expansions, budget)


def _never_named(conn, name: str) -> Callable[[dict], bool] | None:
    """这一段、它的标题都没写到这家公司的不要。

    按「怎么赚钱」「管理层」这些方面去找，讲别家生意的段落总有一批挤进来：12-23 数过，「讲懂开市客」读的 239 段里有
    70 段没写到开市客，讲的是 Docker、泡泡玛特、云计算。不认识的公司，名字是必须原样出现的短语（_known），不用再拦。
    """
    rows = load_company_rows(conn)
    matcher = cached_matcher("aho", rows) if rows else None
    asked = {company_id for _start, _end, company_id in matcher.spans(name)} if matcher is not None else set()
    if not asked:
        return None

    def missing(row: dict) -> bool:
        text = "\n".join((row.get("title") or "", row.get("heading") or "", row.get("body") or ""))
        return asked.isdisjoint(matcher.count(text))

    return missing


def _with_aspects(form: dict, expansions: dict, name: str = "") -> dict:
    """固定的方面排在前面，模型补的跟在后面。"""
    return {**expansions, ASPECTS_KEY: [*ask_forms.aspects(form, name), *(expansions.get(ASPECTS_KEY) or [])]}


def _known(conn, name: str) -> str:
    """公司表里认得的照写；不认得的加引号，整个名字当一个词找，免得切成几个常见字。"""
    rows = load_company_rows(conn)
    matcher = cached_matcher("aho", rows) if rows else None
    if (matcher is not None and matcher.spans(name)) or re.search(r'["“”「」『』]', name):
        return name
    return f"「{name}」"


def _recent_too(search: Callable[[Scope], Retrieval], scope: Scope, purpose: str, *, every: int) -> Retrieval:
    """不限时间找一遍，新近的再单找一遍，合起来：不限时间的每取 every 段，新近的取一段。登记时先列的不多找这一遍。"""
    last = scope.date_to or datetime.now(ZoneInfo("Asia/Shanghai")).date()
    since = last - timedelta(days=RECENT_DAYS)
    found = search(scope)
    if purpose == "display" or (scope.date_from or date.min) >= since:
        return found
    recent = search(replace(scope, date_from=since))
    groups = [found.passages[start::every] for start in range(every)]
    return replace(found, passages=_merge([*groups, recent.passages], purpose))


def _with_books(
    conn, passages: list[Passage], companies: Iterable[dict], scope: Scope, sources, purpose: str,
) -> list[Passage]:
    """这几家公司自己的利润表（ask_books）排在最前面，一定带上：最近一份全年的，比它新的季报、中报也带。

    登记时先列的不多找这一遍。
    """
    if purpose == "display":
        return passages
    books = ask_books.find(conn, [int(company["id"]) for company in companies], scope, sources, years=1)
    return _merge([[*books, *passages]], purpose) if books else passages


def _in_their_words(told: Iterable[CompanyTold]) -> list[Passage]:
    """公司在财报里自己讲生意的那几节：每一样取最像在讲它的几段，照原来的先后。"""
    out: list[Passage] = []
    for rows, said in told:
        nearest = chain.from_iterable(zip_longest(*(one.section[:EACH_SUBJECT] for one in said)))
        places = dict.fromkeys(at for at in nearest if at is not None)
        out += [_passage_from_row(rows[at]) for at in sorted(islice(places, EACH_COMPANY))]
    return out


def _with_words(
    conn, passages: list[Passage], companies: list[dict], subjects: Sequence[Subject], scope: Scope, sources,
    purpose: str, *, parts: bool = False,
) -> list[Passage]:
    """这几家公司在财报里自己怎么讲这几样的，排在最前面，一定带上：模型挑好存着的原话写在的那几段（picked_of）先读，照规则
    找的（told_of）补到一家 EACH_COMPANY 段；通读过、没有像样的那几样不补，不为了讲全去凑一条风险。parts：几块大的业务各
    是门什么生意的，也读。登记时先列的不多找这一遍。

    按相关度找，进来的多半是报表：12-25 看「讲懂泡泡玛特」读的 238 段，财报有 17 段，全是收入、成本的明细。
    """
    if purpose == "display":
        return passages
    own: list[Passage] = []
    for company in companies:
        within = (scope, official_ids(sources))
        fragments, rest = picked_of(conn, company, subjects, *within, parts=parts)
        picked = [passage for fragment in fragments for passage in fragment.blocks]
        told = _in_their_words(told_of(conn, [company], rest, *within))
        own += [*picked, *told[:max(0, EACH_COMPANY - len(picked))]]
    return _merge([[*own, *passages]], purpose) if own else passages


def _own_words(conn, query: Query, within: tuple) -> list[Passage]:
    """读者自己打的问题问到生意的，公司自己讲它的那几段：挑好存着的原话写在的先读，照规则找的跟着。没问这些的是空的。"""
    picked = [passage for fragment in picked_by_company(conn, query, *within) for passage in fragment.blocks]
    return [*picked, *_in_their_words(told_by_company(conn, query, *within))]


# 讲懂一门生意，读公司自己讲的这几样。年报里的风险什么都提一句，没有哪一条说得出生意真伤在哪里，不占位置。
EXPLAINED = tuple(subject for subject in SUBJECTS if subject is not RISKS)


def _explain(conn, form, scope, sources, purpose, expansions) -> Retrieval:
    company, wanted = _known(conn, form["slots"]["company"]), _with_aspects(form, expansions)
    found = _recent_too(
        lambda within: _about_company(
            conn, company, BUSINESS, within, sources, purpose, wanted, _budget(purpose),
        ),
        scope, purpose, every=3,
    )
    found.passages = _with_words(
        conn, found.passages, found.companies[:1], EXPLAINED, scope, sources, purpose, parts=True)
    found.passages = _with_books(conn, found.passages, found.companies[:1], scope, sources, purpose)
    return found


def _compare(conn, form, scope, sources, purpose, expansions) -> Retrieval:
    names = [form["slots"]["a"], form["slots"]["b"]]
    known = [_known(conn, name) for name in names]
    found = [_search(
        conn, f"{known[0]} 和 {known[1]} {DIFFERENCE}", scope, sources, purpose, expansions, _budget(purpose, 0.25),
    )]
    for name, text in zip(names, known, strict=True):
        found.append(_about_company(
            conn, text, BUSINESS, scope, sources, purpose, _with_aspects(form, expansions, name),
            _budget(purpose, 0.375),
        ))
    passages = _merge([item.passages for item in found], purpose)
    both = [company for item in found[1:] for company in item.companies[:1]]
    passages = _with_words(conn, passages, both, (EARNING, STRENGTHS, RIVALS), scope, sources, purpose)
    merged = replace(found[0], passages=_with_books(conn, passages, both, scope, sources, purpose))
    merged.companies = list({company["id"]: company for item in found for company in item.companies}.values())
    merged.terms = list(dict.fromkeys(term for item in found for term in item.terms))
    return merged


def _debate(conn, form, scope, sources, purpose, expansions) -> Retrieval:
    # 话题里点了作者的（「方伟和林文丰怎么看拼多多」）只找这几位的。公司财报没有立场，不算一方。
    scope = _only(scope, authored_sources(sources))
    text, wanted = search_text(form), _with_aspects(form, expansions)
    return _recent_too(
        lambda within: _search(
            conn, text, within, sources, purpose, wanted, _budget(purpose), by_author=True, narrow=True,
        ),
        scope, purpose, every=1,
    )


def _critique(conn, form, scope, sources, purpose, expansions) -> Retrieval:
    found = _search(conn, search_text(form), scope, sources, purpose, expansions, _budget(purpose))
    found.passages = _with_words(
        conn, found.passages, found.companies[:2], (RISKS, RIVALS), scope, sources, purpose,
    )
    found.passages = _with_books(conn, found.passages, found.companies[:2], scope, sources, purpose)
    return found


def _free(conn, form, scope, sources, purpose, expansions) -> Retrieval:
    text = _besides_days(search_text(form), scope, sources)
    found = retrieve(conn, text, scope, sources, purpose=purpose, expansions=expansions)
    if purpose != "display":
        found.passages = _with_filings(conn, text, found, scope, sources, purpose, expansions)
        # 「方伟最近买了什么」：搜索页最前面摆的那几段，他自己说买卖的，一定读到。
        trades = _own_trades(conn, sources, found.query, found.scope, load_company_rows(conn))
        if trades:
            told = [passage for fragment in trades for passage in fragment.blocks]
            found.passages = _merge([[*told, *found.passages]], purpose)
    return found


def _with_filings(
    conn, text: str, found: Retrieval, scope: Scope, sources, purpose: str, expansions: dict,
) -> list[Passage]:
    """问的是财报这份文件的，把它排在最前面读，最多占一半的份量，几份的平分。

    按相关度找，一份财报最多进来两三段。12-23 在线上问「分析一下拼多多最近的财报」，读的 238 段里财报只有 18 段，散在
    九期里，最近那一期只有两段。点名招股书、投资者问答、电话会的（「宁德时代投资者问答里怎么讲储能」）也这样读。
    """
    within = (scope, official_ids(sources), load_company_rows(conn))
    query = replace(found.query, papers=_papers_wanted(conn, found.query, *within))
    asked, articles = asked_filings(conn, query, *within)
    if not articles:
        told = _reported(conn, query, within)
        return _merge([[*told, *found.passages]], purpose) if told else found.passages
    # 问里面哪一块的，搜索页最前面摆的那一段一定读到：最近那一份没讲分红的，它在前面那一份里。
    first = _own_words(conn, query, within)
    if not first and not asked.whole:
        ahead, _part = _filings_ahead(conn, query, *within, alone=False, papers=PAPERS_TOLD)
        first = [passage for fragment in ahead for passage in fragment.blocks]
    if query.papers:  # 里面没有报表。一次投资者问答、一份公告只有三五段，读最近几份的
        answers = series(articles[0]["title"])[1] in (RELATIONS, UPDATE)
        asked = replace(asked, totals=False, several=asked.several or answers)
    reading = asked.reading(articles, FILINGS_READ)
    rows = {article["id"]: _article_rows(conn, replace(scope, article_id=article["id"])) for article in reading}
    if query.papers:  # 逐字稿译好了的，整份只读中文
        rows = {number: [row for row in its if row["lang"] == "zh"] or its for number, its in rows.items()}
    others = [article for article in articles if article not in reading]
    if not (asked.dated or asked.several):
        # 只有几张表的，生意怎么样、为什么变都没有写：它前面最近的一份半年报、年报也读。
        fuller = {article["id"]: _fuller(article, articles) for article in reading
                  if _told(rows[article["id"]]) < TABLES_ONLY}
        if any(fuller.values()):
            reading, others = [one for article in reading for one in (article, *fuller.get(article["id"], []))], []
    count, chars = BUDGETS[purpose].passages // 2, BUDGETS[purpose].chars // 2
    enough = chars // 3
    own: list[Passage] = []
    while reading:
        article, *reading = reading
        left = 1 + len(reading)
        share = Budget(count // left, chars // left, count // left)  # 前面几份没用完的，留给后面的
        this = replace(scope, article_id=article["id"])
        part = _read_filing(
            conn, "" if asked.whole else text, rows.get(article["id"]) or _article_rows(conn, this), this, sources,
            purpose, expansions, share, totals=asked.totals)
        count -= len(part)
        chars -= sum(_length(passage) for passage in part)
        own += part
        if not reading and others and sum(_length(passage) for passage in own) < enough:
            reading, others = others[:1], []
    return _merge([[*own, *first, *found.passages]], purpose)


def _reported(conn, query: Query, within: tuple) -> list[Passage]:
    """没说要看财报，问的是公司报的一个数、它为什么变（「特斯拉的毛利率为什么下降」）：搜「特斯拉财报 毛利率为什么下降」
    先摆的那一段也读。按相关度找，排在前面的是作者的文章；12-24 在线上试了 60 个这样的问题，14 个没读到这一段。
    问的是它怎么赚钱、对手是谁的，读它自己讲这个的那几节。写的是一样产品的（「山姆为什么赚钱」）、问它的一块业务的（「京东的
    物流怎么样」）、问两家有什么区别的，读搜索页摆的那一两段。
    """
    shown = [passage for fragment in in_its_words(conn, query, *within[:2]) or () for passage in fragment.blocks]
    number = plain.asks_a_number(query.raw)
    if shown and products.named(query.raw) and not number:
        return shown
    named = replace(query, raw=f"{query.raw} 财报")
    if told := _own_words(conn, named, within):
        return told
    if not number:
        return shown
    # 「阿里云最近增长怎么样」：报的数在前，它自己怎么讲这块业务的跟着。
    ahead, _part = _filings_ahead(conn, named, *within, alone=False)
    return [*(passage for fragment in ahead for passage in fragment.blocks), *shown]


def _told(rows: list[dict]) -> int:
    """写成句子的有多少字，表格的行不算，行末写着的为什么变算。"""
    lines = (line for row in rows for line in row["body"].split("\n") if _SENTENCE.search(line))
    return sum(len(cells.why if (cells := cells_in(line)) and cells.values else line) for line in lines)


def _fuller(article: dict, articles: list[dict]) -> list[dict]:
    """同一家的，它前面最近的一份半年报、年报。articles 新的在前。"""
    company = title_parts(article["title"])[0]
    before = articles[articles.index(article) + 1 :]
    return [
        other for other in before if title_parts(other["title"])[0] == company and not _QUARTER.search(other["title"])
    ][:1]


def _read_filing(
    conn, text: str, rows: list[dict], scope: Scope, sources, purpose, expansions, share: Budget, *, totals: bool,
) -> list[Passage]:
    """这一份财报（rows 是它的各段）。装得下的整份给；装不下的按问题挑，没问具体哪一块的（text 是空的）从头读，业务介绍
    放到最后。

    要先看这一期收了多少、赚了多少的（totals），报主要数字的那一段先占好地方、标上 books：排的那一步一定拿得到。
    """
    books = {rows[number]["ord"] for told in figures(rows) for number in told.at} if totals else set()
    if len(rows) > share.passages or sum(len(row["body"]) for row in rows) > share.chars:
        if text:
            first = [row for row in rows if row["ord"] in books]
            left = Budget(
                share.passages - len(first), share.chars - sum(len(row["body"]) for row in first), share.per_article)
            found = retrieve(conn, text, scope, sources, purpose=purpose, expansions=expansions, budget=left)
            if found.passages:
                asked = [passage for passage in found.passages if passage.ord not in books]
                return sorted([*_marked(first, books), *asked], key=lambda passage: passage.ord)
        kept, used = [], 0
        for row in sorted(
            rows, key=lambda row: (row["ord"] not in books, (row["heading"] or "").startswith(BUSINESS_CHAPTER)),
        ):
            used += len(row["body"])
            if len(kept) == share.passages or used > share.chars:
                break
            kept.append(row)
        rows = sorted(kept, key=lambda row: row["ord"])
    return _marked(rows, books)


def _marked(rows: list[dict], books: set[int]) -> list[Passage]:
    return [replace(_passage_from_row(row), books=FIGURES if row["ord"] in books else "") for row in rows]


def _length(passage: Passage) -> int:
    return len(passage.body) + len(passage.before) + len(passage.after)


# —— 这一天讲了什么 ——


def _day(conn, form, scope, sources, purpose, expansions) -> Retrieval:
    """这一天的几篇和按天那一页列的一样；往前找时，不进按天的来源（飞书文库）也找。公司财报两处都不要。"""
    asked = ask_forms.day(form)
    written = authored_sources(sources)
    scope = _only(scope, written)
    today = replace(_only(scope, timeline_sources(written)), date_from=asked, date_to=asked)
    rows = published(conn, today)
    whole = [
        [_passage_from_row(block) for block in _article_rows(conn, replace(today, article_id=row["id"]))]
        for row in rows
    ]
    passages = _merge(whole, purpose, share=DAY_SHARE)
    if rows and purpose != "display":
        before = replace(scope, date_from=None, date_to=asked - timedelta(days=1))
        longest = sorted(rows, key=lambda row: -row["chars"])[:DAY_ARTICLES]
        earlier = [
            _search(
                conn, _gist(row), before, sources, purpose, {ASPECTS_KEY: row["points"] or []}, EARLIER_EACH,
                by_author=True,
            ).passages
            for row in longest
        ]
        passages = _merge([[*passages, *_merge(earlier, purpose)]], purpose)
    names = {source.id: source.author or source.name for source in sources}
    found = Retrieval(passages, [], [], today)
    found.outline = [f"{names[row['source_id']]}《{row['title']}》" for row in rows]
    found.outline_label = f"这一天（{asked.isoformat()}）的文章，一共 {len(rows)} 篇"
    return found


def _gist(row: dict) -> str:
    """拿去更早的文章里找的话：这一篇的摘要，没写摘要的取开头第一句。整段开头拿去找，词太杂，对不上。"""
    first = row["opening"].strip().split("\n", 1)[0]
    return row["summary"] or next((first[start:end] for start, end in sentences(first)), row["title"])


def published(conn, scope: Scope) -> list[dict]:
    """这个范围里的文章，按发表先后，带着摘要、要点和开头。"""
    where, params = scope_clause(scope)
    return conn.execute(
        f"""
        SELECT a.id, a.source_id, length(a.body_text) AS chars, left(a.body_text, 200) AS opening, d.summary, d.points,
               coalesce(nullif((SELECT tr.title_zh FROM article_translations tr
                                WHERE tr.article_id = a.id AND tr.content_hash = a.content_hash), ''), a.title) AS title
        FROM articles a
        LEFT JOIN article_digests d ON d.article_id = a.id
        WHERE {where} AND a.published_at IS NOT NULL
        ORDER BY a.published_at, a.id
        """,
        params,
    ).fetchall()


# —— 看法怎么变的 ——


def _change(conn, form, scope, sources, purpose, expansions) -> Retrieval:
    author, company = form["slots"]["author"], form["slots"]["company"]
    own = [source.id for source in sources if source.author == author and source.id in scope.source_ids]
    narrowed = replace(scope, source_ids=own)
    if not own:
        return Retrieval([], [], [author], narrowed)
    whole = BUDGETS[purpose]
    found = _about_company(
        conn, _known(conn, company), OPINION, narrowed, sources, purpose, _with_aspects(form, expansions),
        _budget(purpose, 0.625),
    )
    found.authors = [author]
    if not found.companies:
        return found
    articles = written_about(conn, int(found.companies[0]["id"]), narrowed)
    covered = {passage.article_id for passage in found.passages}
    extra = one_each(
        conn, found.companies[0],
        evenly([row for row in articles if row["id"] not in covered], whole.passages - len(found.passages)),
    )
    if purpose in CONTEXT_PURPOSES:
        attach_context(conn, extra, int(whole.chars * CONTEXT_SHARE * 0.375))
    found.passages = _merge([found.passages, extra], purpose)
    found.outline = [f"{row['day'] or '没有日期'} 《{row['title']}》" for row in evenly(articles, LISTED)]
    found.outline_label = f"{author}写到{company}的文章，按日期排，一共 {len(articles)} 篇"
    return found


def written_about(conn, company_id: int, scope: Scope) -> list[dict]:
    """这个范围里谈到这家公司的文章，按日期先后。一带而过的不列；谈得深的不到五篇时才都列上。"""
    where, params = scope_clause(scope)
    rows = conn.execute(
        f"""
        SELECT a.id, a.published_at, m.depth,
               to_char(a.published_at AT TIME ZONE 'Asia/Shanghai', 'YYYY-MM-DD') AS day,
               coalesce(nullif((SELECT tr.title_zh FROM article_translations tr
                                WHERE tr.article_id = a.id AND tr.content_hash = a.content_hash), ''), a.title) AS title
        FROM article_mentions m
        JOIN articles a ON a.id = m.article_id
        WHERE m.company_id = %(about_company)s AND {where}
        ORDER BY a.published_at NULLS FIRST, a.id
        """,
        {**params, "about_company": company_id},
    ).fetchall()
    deep = [row for row in rows if row["depth"] != "passing"]
    return deep if len(deep) >= 5 else rows


def evenly(rows: list, limit: int) -> list:
    """太多时隔着取，头尾都留，时间上不缺一段。"""
    if limit <= 0:
        return []
    if len(rows) <= limit:
        return list(rows)
    if limit == 1:
        return [rows[-1]]
    step = (len(rows) - 1) / (limit - 1)
    return [rows[round(index * step)] for index in range(limit)]


def one_each(conn, company: dict, rows: list[dict]) -> list[Passage]:
    """每篇取一段：写到这家公司的段落里，先要讲机制的，再要提得多的。"""
    if not rows:
        return []
    params: dict = {"ids": [row["id"] for row in rows]}
    forms = _usable_forms(conn, [text for text, _fold in iter_alias_specs(company)])
    query = _form_tsquery_sql(forms, params, "each")
    if not query:
        return []
    chunks = conn.execute(
        f"""
        SELECT {_SELECT_COLUMNS}
        FROM unnest(%(ids)s::bigint[]) AS k(article_id)
        JOIN articles a ON a.id = k.article_id
        CROSS JOIN LATERAL (
          SELECT * FROM article_chunks c
          WHERE c.article_id = a.id AND ts_match_vq(c.search_tsv, {query}) AND {current_chunk_sql()}
          ORDER BY c.ord LIMIT 12 OFFSET 0
        ) c
        """,
        params,
    ).fetchall()
    scores = mechanism_scores(conn, chunks) if chunks else {}
    names = [form.casefold() for form in forms]
    best: dict[int, tuple[tuple, dict]] = {}
    for row in chunks:
        body = (row["body"] or "").casefold()
        rank = (
            len(body) >= 60, scores.get((row["article_id"], row["ord"]), 1),
            min(6, sum(body.count(name) for name in names)), -row["ord"],
        )
        if row["article_id"] not in best or rank > best[row["article_id"]][0]:
            best[row["article_id"]] = (rank, row)
    return [_passage_from_row(row) for _rank, row in best.values()]


# —— 文章页：选中一句再问 ——


def _line(conn, form, scope, sources, purpose, expansions) -> Retrieval:
    # 三万字以内的整篇给，更长的按这一句在篇里找（retrieval._retrieve_article）。
    found = retrieve(conn, search_text(form), scope, sources, purpose=purpose, expansions=expansions)
    if any(passage.lang == "zh" for passage in found.passages):
        # 有译文的只给译文，不然同一段话中英文各来一遍。
        found.passages = [passage for passage in found.passages if passage.lang]
    return found


def _before(conn, form, scope, sources, purpose, expansions) -> Retrieval:
    return _elsewhere(conn, form, scope, sources, purpose, expansions, same_author=True)


def _against(conn, form, scope, sources, purpose, expansions) -> Retrieval:
    return _elsewhere(conn, form, scope, sources, purpose, expansions, same_author=False)


def _elsewhere(conn, form, scope, sources, purpose, expansions, *, same_author: bool) -> Retrieval:
    row = conn.execute("SELECT source_id FROM articles WHERE id = %s", (scope.article_id,)).fetchone()
    author = next((source.author for source in sources if row and source.id == row["source_id"]), None)
    kept = [
        source.id for source in sources
        if author and source.id in scope.source_ids and (source.author == author) == same_author
    ]
    wide = replace(scope, article_id=None, tree_id=None, source_ids=kept)
    if not kept:
        return Retrieval([], [], [], wide)
    line = squash(form["slots"]["line"])

    def same(row: dict) -> bool:
        # 这篇自己不算；同一篇在公众号和星球各发一次的、整段转发的，里面有一模一样的这句，也不算。
        return row["article_id"] == scope.article_id or line in squash(row["body"])

    return _search(
        conn, search_text(form), wide, sources, purpose, expansions, replace(_budget(purpose), per_article=2),
        by_author=not same_author, drop=same,
    )


# —— 合并、换译文、截字数 ——


def _only(scope: Scope, sources: Iterable) -> Scope:
    """只在这几个来源里找。"""
    kept = {source.id for source in sources}
    return replace(scope, source_ids=[source_id for source_id in scope.source_ids if source_id in kept])


def _merge(groups: list[list[Passage]], purpose: str, *, share: float = 1.0) -> list[Passage]:
    """几份合起来：同一段只留一次，内容几乎一样的也只留一次，几份轮流取到份量的上限（的几成）为止。"""
    budget = _budget(purpose, share)
    queues = [iter(group) for group in groups]
    seen: set[tuple[int, int]] = set()
    copies = _EvidenceCopies()
    merged: list[Passage] = []
    used = 0
    while queues:
        alive = []
        for queue in queues:
            passage = next(queue, None)
            if passage is None:
                continue
            alive.append(queue)
            key = (passage.article_id, passage.ord)
            if key in seen or len(merged) >= budget.passages or used + len(passage.body) > budget.chars:
                continue
            seen.add(key)
            if copies.already_seen(passage.body):
                continue
            used += len(passage.body)
            merged.append(passage)
        queues = alive
    return merged


def _fit(passages: list[Passage], limit: int) -> list[Passage]:
    """超过字数时先从排在后面的段落去掉前后文，还不够再去掉段落。"""

    def size(passage: Passage) -> int:
        return _length(passage) + HEAD_CHARS

    total = sum(size(passage) for passage in passages)
    for passage in reversed(passages):
        if total <= limit:
            break
        total -= len(passage.before) + len(passage.after)
        passage.before = passage.after = ""
    kept = list(passages)
    while len(kept) > 1 and total > limit:
        total -= size(kept.pop())
    return kept


def widen(conn, sources, items: list[dict], extra_chars: int, *, span: int = 2, inside: bool = False) -> None:
    """整段读的几条（ask._passage_dict），前后文换成更长的：先给每条紧挨着的各一块，还有地方再各往外一块。

    items 按要紧的先后排，一共补不超过 extra_chars 个字。原来的前后文先去掉；中间隔着一块没放进去的，更远的也不放。
    紧挨着的那块是别人在评论区、截图里说的（OwnWords），也到此为止。inside 是只问一篇的。
    """
    chosen = {(item["article_id"], item["ord"]) for item in items}
    wanted: list[tuple[int, str, tuple[int, int]]] = []
    for step in range(1, span + 1):
        for index, item in enumerate(items):
            low, high = _ord_range(item["ord"])
            for side, ord_ in (("before", item["ord"] - step), ("after", item["ord"] + step)):
                if low <= ord_ < high:
                    wanted.append((index, side, (item["article_id"], ord_)))
    keys = list(dict.fromkeys(key for _index, _side, key in wanted if key not in chosen))
    rows = conn.execute(
        f"""
        SELECT c.article_id, a.source_id, c.ord, c.lang, c.heading, c.body
        FROM unnest(%s::bigint[], %s::int[]) AS k(article_id, ord)
        JOIN article_chunks c ON c.article_id = k.article_id AND c.ord = k.ord
        JOIN articles a ON a.id = c.article_id
        WHERE {current_chunk_sql()}
        """,
        ([key[0] for key in keys], [key[1] for key in keys]),
    ).fetchall() if keys else []
    blocks = [SimpleNamespace(**row) for row in rows]
    own = OwnWords(conn, sources, blocks, inside=inside)
    bodies = {(block.article_id, block.ord): own(block, block.body) for block in blocks}
    for item in items:
        item["before"] = item["after"] = ""
    closed: set[tuple[int, str]] = set()
    for index, side, key in wanted:
        body = bodies.pop(key, "")
        if (index, side) in closed or not body or len(body) > extra_chars:
            closed.add((index, side))
            continue
        extra_chars -= len(body)
        pieces = [body, items[index][side]] if side == "before" else [items[index][side], body]
        items[index][side] = "\n".join(piece for piece in pieces if piece)


def nearest(conn, form: dict, items: list[dict]) -> list[tuple[str, list[int]]]:
    """一样一批地读用（Form.by_step）：要讲的几样，各和每条资料比一比意思，返回 [(哪一样, 资料的编号，最像的在前)]。

    还没算向量的资料哪一样里都没有。问法不分样、向量服务停着的，是空的。
    """
    kind = embeddings.ready(conn) if ask_forms.of(form).by_step else None
    if kind is None:
        return []
    model = embeddings.model_name()
    found = []
    for step, sentences_ in ask_forms.step_sentences(form):
        vectors = [embeddings.query_vector(sentence) for sentence in sentences_]
        if None in vectors:
            return []
        rows = conn.execute(
            f"""
            SELECT k.n
            FROM unnest(%s::bigint[], %s::int[], %s::int[]) AS k(article_id, ord, n)
            JOIN chunk_embeddings e ON e.article_id = k.article_id AND e.ord = k.ord AND e.model = %s
            ORDER BY {" + ".join([f"(e.embedding <=> %s::{kind})"] * len(vectors))}, k.n
            """,
            ([item["article_id"] for item in items], [item["ord"] for item in items], [item["n"] for item in items],
             model, *map(embeddings.literal, vectors)),
        ).fetchall()
        found.append((step, [row["n"] for row in rows]))
    return found


_LATIN_OR_NUMBER = re.compile(r"[A-Za-z][A-Za-z0-9&.\-]{2,}|\d+(?:\.\d+)?")


def in_chinese(conn, passages: list[Passage]) -> list[Passage]:
    """英文原文段落换成中文译文里的同一段。译文和原文各切各的块，按位置估出是哪一块，再看附近哪块的数字、专名
    对得上最多。没译的照旧给英文。换过以后和已有的译文段撞上的只留一段。"""
    wanted = sorted({p.article_id for p in passages if not p.lang and p.ord < TRANSLATION_ORD_BASE})
    if not wanted:
        return passages
    blocks: dict[int, list[dict]] = defaultdict(list)
    for row in conn.execute(
        f"""
        SELECT {_SELECT_COLUMNS},
               (SELECT max(e.ord) + 1 FROM article_chunks e
                WHERE e.article_id = c.article_id AND e.ord < {TRANSLATION_ORD_BASE}) AS originals
        FROM article_chunks c JOIN articles a ON a.id = c.article_id
        WHERE c.article_id = ANY(%s) AND c.ord >= {TRANSLATION_ORD_BASE} AND c.ord < {OCR_ORD_BASE}
          AND {current_chunk_sql()}
        ORDER BY c.article_id, c.ord
        """,
        (wanted,),
    ).fetchall():
        blocks[row["article_id"]].append(row)
    seen = {(p.article_id, p.ord) for p in passages if p.lang == "zh"}
    out: list[Passage] = []
    for passage in passages:
        translated = blocks.get(passage.article_id)
        if passage.lang or not translated:
            out.append(passage)
            continue
        index = _same_place(passage, translated)
        chosen = _passage_from_row(translated[index])
        key = (chosen.article_id, chosen.ord)
        if key in seen:
            continue
        seen.add(key)
        if passage.before or passage.after:
            # 位置是估的：前后各带一块，讲的那件事多半落在这三块里。
            chosen.before = translated[index - 1]["body"] if index else ""
            chosen.after = translated[index + 1]["body"] if index + 1 < len(translated) else ""
        out.append(replace(
            chosen, score=passage.score, matched=passage.matched, coverage=passage.coverage,
            companies=passage.companies, mechanism=passage.mechanism,
        ))
    return out


def _same_place(passage: Passage, translated: list[dict]) -> int:
    originals = max(int(translated[0]["originals"] or 1), passage.ord + 1)
    centre = min(len(translated) - 1, int((passage.ord + 0.5) * len(translated) / originals))
    marks = set(_LATIN_OR_NUMBER.findall(passage.body))

    def rank(index: int) -> tuple[int, int]:
        return len(marks & set(_LATIN_OR_NUMBER.findall(translated[index]["body"]))), -abs(index - centre)

    return max(range(max(0, centre - 2), min(len(translated), centre + 3)), key=rank)


# —— 附在题目后面、说明资料来历的几行 ——


def about(conn, form: dict, scope: Scope, found: Retrieval, passages: Iterable[dict], today: str) -> str:
    """给写文章的模型看：今天的日期、资料里有哪几位作者、问的是哪篇、读到哪一段、这位作者写过的全部文章。"""
    lines = [f"今天是 {today}。"]
    if ask_forms.of(form).article:
        article, beside = _article_head(conn, scope.article_id), form["slots"].get("beside")
        if article:
            lines.append(f"{'问的是' if form['id'] == 'here' else '选中的那句出自'}{article}。")
        if beside:
            lines.append(f"问的时候正读到这一段：「{beside}」。问题里的「这」「他」多半指它附近的事；和它无关就不用管。")
    elif form["id"] in ("change", "day"):
        if found.outline:
            lines.append(f"{found.outline_label}：\n" + "\n".join(f"- {text}" for text in found.outline))
    else:
        days: dict[str, list[str]] = defaultdict(list)
        for item in passages:
            if item.get("author") and item.get("date"):
                days[item.get("column") or item["author"]].append(item["date"])
        told = "、".join(
            f"{name}（{min(dates)} 到 {max(dates)}）"
            for name, dates in sorted(days.items(), key=lambda pair: -len(pair[1]))
        )
        if told:
            lines.append(f"资料里的作者和日期：{told}。")
        if form["id"] == "free" and found.outline:
            # 只问一篇长文、一个目录，资料是从里面挑的几段：让模型知道全貌。
            shown = "\n".join(f"- {text[:60]}" for text in evenly(found.outline, LISTED))
            lines.append(f"资料是按问题从里面挑的几段，{found.outline_label or '全部内容'}如下：\n{shown}")
    return "\n\n" + "\n".join(lines)


def _article_head(conn, article_id: int | None) -> str:
    row = conn.execute(
        """
        SELECT coalesce(nullif(a.byline, ''), s.author) AS author,
               to_char(a.published_at AT TIME ZONE 'Asia/Shanghai', 'YYYY-MM-DD') AS day,
               coalesce(nullif((SELECT tr.title_zh FROM article_translations tr
                                WHERE tr.article_id = a.id AND tr.content_hash = a.content_hash), ''), a.title) AS title
        FROM articles a JOIN sources s ON s.id = a.source_id WHERE a.id = %s
        """,
        (article_id,),
    ).fetchone()
    return f"《{row['title']}》，{row['author']}，{row['day'] or '没有日期'}" if row else ""
