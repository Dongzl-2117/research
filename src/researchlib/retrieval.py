"""检索：关键词检索页、问库和 JSON 接口共用的一套召回与打分。

问题先拆开：公司用别名认（不靠分词，「看拼多多」不会被切成「看拼 / 多多」），作者按名字认，
引号里的是必须出现的短语，减号开头的是排除词。剩下的文字交给 zhparser 切词，按词性去掉代词、
助词、连词、介词这些虚词，再去掉问句套话（怎么看、哪些、观点……）。

每个词按它在全库段落块里出现的块数算 IDF。很常见的词（「公司」「数据」）只参与打分，不拿来召回，
所以库再大，召回也只碰少数段落。

召回走全文索引，几路合并：全部词都命中、任一词命中、问到的公司所在文章里含这些词的段落；
只问一家公司、没有别的词时，按年份分层取这家公司的段落；什么词都没有时取范围内各篇的开头。

打分是 BM25 乘覆盖率（问题里的词组命中得越全越好），再加公司命中深度、标题和相邻词组；
问「最近」时按时间加权，问到某一年时偏向那一年。挑选时每篇封顶几段、低于榜首一定比例的不要；
梳理类问题按年份轮流取，「哪些作者」类按作者轮流取，避免全挤在一两篇里。
"""

from __future__ import annotations

import hashlib
import math
import re
import time
from collections import Counter, defaultdict, deque
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from functools import cached_property, partial, reduce
from itertools import accumulate, chain, islice, pairwise, tee
from operator import itemgetter
from os.path import commonprefix
from zoneinfo import ZoneInfo

from researchlib import (
    ask_quotes,
    brands,
    coded,
    deeds,
    embeddings,
    industries,
    people,
    products,
    query_words,
    readable,
    statements,
    wordings,
)
from researchlib.chunks import OCR_ORD_BASE, TRANSLATION_ORD_BASE, chunk_url, current_chunk_sql
from researchlib.filings import (
    ANNUAL,
    CALL,
    PROSPECTUS,
    QUESTION,
    RELATIONS,
    TALK,
    UPDATE,
    announced,
    books,
    business,
    calls,
    debts,
    free_cash,
    guidance,
    has_sentence,
    in_their_words,
    mix,
    movers,
    net_cash,
    on_subjects,
    on_theses,
    payout,
    plain,
    ratios,
    regions,
    results,
    sentence,
    series,
    title_parts,
)
from researchlib.filings import row as filing_row
from researchlib.filings.accounts import TOTALS
from researchlib.filings.asked import (
    OUTSIDE_WORDS,
    Asked,
    apart,
    asked,
    asks_why,
    by_name,
    by_year,
    how_it_went,
    mentioned,
    news,
    opening,
    paper,
    spelled_out,
    up_to_now,
    whose,
    yearly,
)
from researchlib.filings.chapter import LOOSELY, described, introducing
from researchlib.filings.glossary import as_filed
from researchlib.filings.split import BUSINESS as BY_BUSINESS
from researchlib.filings.subjects import EARNING, RISKS, RIVALS, Subject
from researchlib.filings.that_time import Window, window
from researchlib.filings.topic import (
    CAUSE,
    TOLD,
    Groups,
    Told,
    about,
    answering,
    around,
    as_one,
    listed,
    metrics,
    named,
    numbers,
    reports,
    telling,
    turned,
    under,
    written,
)
from researchlib.financial_evidence import numeric_signature
from researchlib.mentions import (
    CompanyMatcher,
    CompanyRows,
    Exclusion,
    Letters,
    NameFinder,
    company_rules,
    iter_alias_specs,
    load_company_rows,
    title_subject,
)
from researchlib.own_words import OwnWords, without_reports
from researchlib.pool import beside
from researchlib.query_words import KEEP_TYPES
from researchlib.sources import OFFICIAL_KINDS, REPORT_KINDS
from researchlib.translate.language import is_chinese
from researchlib.web.queries import LatelyFiled, Scope, scope_clause

# 问句里常见、对召回没有帮助的词。词性过滤之后剩下的套话在这里去掉。
STOPWORDS = frozenset(
    {
        "什么", "怎么", "怎么样", "怎么看", "如何", "哪些", "哪个", "哪位", "为什么", "是否", "有没有", "能否",
        "看法", "观点", "认为", "看待", "觉得", "判断", "讨论", "讨论过", "提到", "提过", "说过", "讲过", "谈到",
        "谈过", "写过", "最近", "近期", "最新", "目前", "现在", "如今", "时候", "东西", "事情",
        "这个", "那个", "这些", "那些", "他们",
        "我们", "你们", "一下", "一些", "以及", "还是", "可以", "应该", "关于", "对于", "有关", "相关", "文章",
        "作者", "库里", "资料", "内容", "出处", "梳理", "汇总", "总结", "整合", "介绍", "分析", "问题", "情况",
        "怎样", "多少", "意味着", "还有", "各位", "分别", "主要", "核心", "本地", "每条", "条带", "一般", "大家",
        "公司", "这家公司", "一家", "请问", "不见得",
        "今天", "昨天", "一天", "当天", "这周", "本周", "这几天", "这段时间", "这一天",
        "说了", "讲了", "写了", "的事",
        # 词典里有这几个词，问句里是「能不能」加一个动词：「麦当劳为什么能开这么多店」搜「能开」，出来的头一条讲海底捞。
        "能开", "能来", "能进", "能想", "能比", "能带", "能达", "得开",
        # 问话里的虚词。
        "怎么办", "怎么回事", "这句话", "老是", "总是", "才能", "还要", "还好", "做得",
        "是在", "也就是", "就是", "只是", "正是", "而是",
        # 招呼人的话：「方伟讲讲美团」「有没有人聊过海底捞」「拼多多财报解读」「讲开市客的段落」。
        "讲讲", "说说", "聊聊", "谈谈", "看看", "想想", "问问", "听听", "试试", "聊过", "聊到", "解读", "简介", "概述",
        "概况", "科普", "点评", "综述", "段落", "回事",
        # 「理想还有戏吗」「小鹏还行吗」「茅台和五粮液谁强」「为什么都去做本地生活了」「影响有多大」「定投有没有用」。
        "有戏", "没戏", "还行", "谁强", "的钱", "是从", "没什么", "干什么", "都去", "去做", "来做", "只能",
        "不在", "又是", "多大", "有多大", "有用",
        *query_words.AFTER,
    }
)
# 中文输入法打出来的全角字母、数字（「ｉＰｈｏｎｅ」「２０２５」）换成平常的，不然一段也找不到。
_HALF_WIDTH = {code: code - 0xFEE0 for low, high in ("０９", "ＡＺ", "ａｚ") for code in range(ord(low), ord(high) + 1)}
EN_STOPWORDS = frozenset(
    {"the", "and", "for", "with", "what", "how", "why", "about", "does", "did", "are", "was", "is", "of", "to", "in"}
)
# 大写的不算：「IT 行业」「On 昂跑」。
EN_SAID = frozenset(
    ("tell", "me", "explain", "so", "do", "can", "could", "would", "will", "should", "you", "your", "it", "its", "an",
     "on", "by", "or", "be", "been", "this", "that", "there", "from", "at", "as", "has", "have", "had", "their", "they",
     "which", "who", "when", "where", "my", "we", "our", "if", "than"))
RECENT_WORDS = ("最近", "近期", "最新", "目前", "现在", "这周", "本周", "今年", "如今", "这段时间")
TIMELINE_WORDS = (
    "梳理", "变化", "演变", "历史", "时间线", "按时间", "历年", "这些年", "一直", "前后", "脉络", "怎么变",
)
AUTHOR_INTENT = ("哪些作者", "哪位作者", "各位作者", "哪几位")
# 「谁看好拼多多」「谁写过茅台」问的是哪位作者；「竞争对手是谁」「赚的是谁的钱」「两家谁的护城河更深」「谁说了算」不是。
_WHO_SAYS = re.compile(
    r"谁(?=[^，。？?\s]{0,6}?(?:看[好空多淡]|怎么看|看法|观点|写|谈|聊|讲|说(?!了算|服)|提[到过起]|推荐|关注|认为|觉得|评价|分析|研究"
    r"|重仓))")

K1 = 1.2
B = 0.4
CANDIDATES = 1500
DF_TTL_S = 600.0
# 认一句话里的词，最多去库里数这么多截（一截 1 到 15 毫秒）。
WRITTEN_LOOKUPS = 40
# 一字不差的不到这么多块，才按开头的字找（_usable_forms）：多找一二成，「A股」一次搜索要多花 0.4 秒。
ENOUGH_WRITTEN = 200


@dataclass(frozen=True)
class ScoreParameters:
    """按请求传入的评分参数；默认值与现有线上公式一致，不修改模块全局变量。"""

    k1: float = K1
    b: float = B
    title_tf: float = 0.5
    title_bonus: float = 0.3
    phrase_bonus: float = 0.5
    coverage_power: float = 2.0

    def __post_init__(self):
        ranges = {
            "k1": (0.1, 3.0), "b": (0.0, 1.0), "title_tf": (0.0, 2.0),
            "title_bonus": (0.0, 2.0), "phrase_bonus": (0.0, 2.0), "coverage_power": (0.5, 4.0),
        }
        for name, (low, high) in ranges.items():
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
                raise ValueError(f"{name} 必须在 {low}～{high} 之间")


@dataclass(frozen=True)
class ScoreContext:
    """评分所需的只读资料，可连同候选冻结到离线实验；时间也可冻结。"""

    avgdl: float
    company_rows: list[dict]
    depths: list[dict]
    deep_names: dict[int, list[str]]
    as_of: datetime | None = None
    # 每篇原文有几块（块号 0 起连续，按最大块号算）。标题的说明力随文章变长递减，见 title_reach。
    # 离线实验冻结的旧上下文没有它，当作短文、不打折。
    sizes: dict[int, int] = field(default_factory=dict)
    # 候选块讲没讲生意本身的分（chunk_mechanism，0、1、2），只收正文没改过、按现在的提示词打的。没打过的不在里面。
    mechanism: dict[tuple[int, int], int] = field(default_factory=dict)


@dataclass(frozen=True)
class Budget:
    passages: int
    chars: int
    per_article: int


BUDGETS = {
    # 问库页上马上列出的「相关原文」
    "display": Budget(40, 36000, 2),
    # 交给模型一次读完
    "llm": Budget(80, 64000, 3),
    # 资料太多时分批读（map-reduce）
    "deep": Budget(240, 180000, 2),
    # 问库快答：只取一次请求读得完的。正文 26000 字，加三成前后文和每段的题头，不超过 ask.SINGLE_CALL_CHARS。
    "fast": Budget(40, 26000, 2),
    # JSON 接口 level=chunk 的默认份量
    "api": Budget(20, 16000, 3),
}


@dataclass
class Term:
    text: str
    kind: str  # word | company | phrase | expansion
    group: int
    forms: list[str] = field(default_factory=list)
    weight: float = 1.0
    company_id: int | None = None
    df: int = 0
    idf: float = 0.0
    # 够少见，才拿来召回。很常见的词只参与打分。
    selective: bool = True
    person: bool = False  # 人名（people），forms 是这个人的几种叫法
    named: bool = False  # 问话里问的那样东西，公司表里没有的：写着它的段落先摆（_told_apart）
    half: str = ""  # 几个虚字带一个实字的（「能赚」「太高」），有多要紧看这个实字（query_words.half_of）
    said: str = ""  # 读者连着旁边的字是怎么写的（「买股票」「一门生意」），段落里也这么写的加分（query_words.as_said）
    said_idf: float = 0.0
    aside: bool = False  # 只用来排先后，写没写到都算写全了（_wanted）
    firms: tuple[str, ...] = ()  # 问这个人做了什么的，写着他管的公司也算写到了他（query_words.what_he_did）


@dataclass(frozen=True)
class Papers:
    """点名要看的财报以外的那种文件（「美团招股书」「英伟达电话会 毛利率」）。"""

    name: str  # 问题里怎么叫它的
    asked: Asked
    articles: list[dict]  # 是哪几份，新的在前


@dataclass
class Query:
    raw: str
    terms: list[Term]
    companies: list[dict]
    authors: list[str]
    excludes: list[str]
    pairs: list[tuple[str, str]]
    years: list[int]
    recent: bool
    overview: bool
    timeline: bool
    author_intent: bool
    bare: bool = False  # 除了公司名、牌子、作者名，别的有意思的字一个没写；「苹果税」「茅台贵吗」不是
    whole: bool = False  # 一个能找的词都没有，整句照意思找：「什么是好公司」「怎么判断一家公司」
    papers: Papers | None = None  # 点名要看的那几份，检索页和问库先认好（_papers_wanted）
    within: frozenset[int] = frozenset()  # 只在别的名字里写到的公司：「阿里云」的阿里巴巴
    today: bool = False  # 问的是眼下、往后的事（query_words.on_today），写了「最近」的也是
    number: bool = False  # 问的是一个数（query_words.a_number）
    sentence: str = ""  # 按意思找、给小模型读的是另一句（query_words.in_figures），空的照 raw
    trades: deeds.Asked | None = None  # 问一个人自己买了、卖了、拿着什么，或者为什么没有（deeds）
    that_time: Window | None = None  # 问公司哪一期的数，写那一期的文章是什么时候登的，检索页先认好（_that_time）

    @property
    def content_terms(self) -> list[Term]:
        return [term for term in self.terms if term.kind in ("word", "phrase", "expansion")]

    def highlight_terms(self) -> list[str]:
        found: list[str] = []
        for term in self.terms:
            for form in term.forms or [term.text]:
                if form and form not in found:
                    found.append(form)
        return found

    def snippet_groups(self, *, filing: bool = False) -> list[tuple[float, list[str]]]:
        """检索页摆摘录窗口用：每个词组一项，(权重, 各种写法)。权重和打分一样按少见程度，公司名比「商业」「模式」重。

        filing：摆的是公司财报。段段讲的都是它自己，公司名不算（写的是产品的留着：「微信广告」），不然问「李宁库存压力大
        吗」，摆出来的是写着「李宁YOUNG」、讲品牌营销的几句。
        """
        others = filing and any(term.kind != "company" for term in self.terms)
        groups: dict[int, tuple[float, list[str]]] = {}
        for term in self.terms:
            names = term.forms or [term.text]
            if others and term.kind == "company":
                names = [name for name in names if name and self._product(name, term.company_id)]
            if term.group < 0 or not names:
                continue
            weight, forms = groups.get(term.group, (0.0, []))
            forms = forms + [form for form in names if form and form not in forms]
            groups[term.group] = (max(weight, term.idf * term.weight), forms)
        return list(about([*groups.values()]) if filing else groups.values())

    def _product(self, name: str, company_id: int | None) -> bool:
        """问题里写的是这家公司的这个产品。"""
        return name.casefold() in self.raw.casefold() and any(
            _product(name, company) for company in self.companies if int(company["id"]) == company_id)


@dataclass
class Passage:
    article_id: int
    ord: int
    heading: str
    body: str
    title: str
    source_id: str
    published_at: object
    score: float = 0.0
    matched: list[str] = field(default_factory=list)
    coverage: float = 0.0
    # 'zh' 是英文文章的中文译文块；anchor 是对照页上那一段的锚点。
    lang: str = ""
    anchor: str = ""
    # 语义相近的程度（0～1，按和问题的相似度折算，见 semantic_scores）。0 表示没有向量或按意思不相关。
    semantic: float = 0.0
    # 正文里没写全搜索词、靠语义检索进来的段落。页面上标「语义相关」。
    semantic_hit: bool = False
    # 这段有向量、算过和问题的相似度（semantic 为 0 表示按意思不相关，不是没算）。
    measured: bool = False
    # 交给模型时补上的前后文（同一篇相邻的块）。引用和链接仍落在这一块上。
    before: str = ""
    after: str = ""
    # 问题点到的公司里，这段写到了哪几家（公司 id，按问题里的顺序）。只问几家公司时按它轮流取，见 select。
    companies: list[int] = field(default_factory=list)
    # 这段讲没讲生意本身（research-mechanism 打的 0、1、2）；没打过是 None。
    mechanism: int | None = None
    # 公司自己报的账，一定交给模型。写着是哪一种（filings.accounts 的 STATEMENT、FIGURES），别的段落是空的。
    books: str = ""
    # 问题点了公司，这段没写到它，所在的文章也不是专门讲它的（score_rows）。
    aside: bool = False

    @property
    def url(self) -> str:
        return chunk_url(self.article_id, self.ord, self.anchor)


@dataclass
class Retrieval:
    passages: list[Passage]
    companies: list[dict]
    authors: list[str]
    scope: Scope
    terms: list[str] = field(default_factory=list)
    query: Query | None = None
    candidates: int = 0
    # 只问一篇或一个目录时：这篇的章节标题、或目录下各篇的标题。模型据此知道自己看到的是哪一部分。
    outline: list[str] = field(default_factory=list)
    outline_label: str = ""
    # 只问一篇时：这篇一共多少字、交给模型的是不是全文。
    whole: bool = True


@dataclass
class ArticleHit:
    article_id: int
    title: str
    source_id: str
    published_at: object
    score: float
    full: bool
    passages: list[Passage]
    # 正文没写全搜索词，靠语义检索排进「全部命中」的。
    semantic: bool = False
    # 这篇没摘的备选段落（前面的卡片没摘过的），按分数排。页面上摘录一字不差时换用，见 _fresh_first。
    spare: list[Passage] = field(default_factory=list)
    asked: bool = False  # 一个人自己说买卖的（_own_trades）：固定在最前面，不和别的比


@dataclass
class SearchResult:
    total: int  # 全部词组都命中的文章数（精确计数）
    partial: int  # 候选里只命中一部分、但相关度够的文章数
    hits: list[ArticleHit]  # 这一页
    terms: list[str]  # 用来高亮的词
    query: Query | None
    counts: dict[str, int]  # 按来源分的全部命中篇数
    available: int = 0  # 能翻到的篇数（全部命中排在前，部分命中在后）
    semantic: int = 0  # 词没写全、按意思排进前面那一档的篇数（标「语义相关」），不算进 total
    scope: Scope | None = None  # counts 是在这个范围里数的（问题里点了作者时比页面选的窄）
    listed: dict[str, int] = field(default_factory=dict)  # 各来源排在前面那一档的篇数：全部命中加语义相关
    by_words: bool = False  # 该按意思找的，这一次没找成（向量服务没答上来）
    asked: str = ""  # 问的是哪件事（_meant），搜索页拿它和原文一起给小模型读
    trades: int = 0  # 最前面几篇是他自己说买卖的（_own_trades）


_QUOTE = re.compile(r'"([^"]+)"|“([^”]+)”|「([^」]+)」|『([^』]+)』')
# 排除词：空格（或单行问题的开头）后面紧跟减号，减号后面紧跟汉字或字母。「利润 -30%」「A -> B」「-- 游戏」不算，
# 多行问题里行首的「-腾讯」是列表符，也不算。引号包着的 -"词组" 先认（_QUOTED_EXCLUDE），整个词组当排除词。
_EXCLUDE = re.compile(r"(?:^|(?<=[ \t\u3000]))[-－](?=[A-Za-z\u3400-\u9fff])([^\s]+)")
_EXCLUDE_LINES = re.compile(r"(?<=[ \t\u3000])[-－](?=[A-Za-z\u3400-\u9fff])([^\s]+)")
_QUOTED_EXCLUDE = re.compile(r'(?:^|(?<=\s))[-－](?:"([^"]+)"|“([^”]+)”|「([^」]+)」|『([^』]+)』)')
_YEAR = re.compile(r"(?<!\d)(20\d{2})(?!\d)")
_LATIN_WORD = re.compile(r"^(?=[^A-Za-z]*[A-Za-z])[A-Za-z0-9][A-Za-z0-9.+\-]*$")
_CJK = re.compile(r"[㐀-鿿]")
_SPLITTER = "，"
# 换成逗号的那个名字，用「和」连着的另一样东西。
_BESIDE_A_NAME = re.compile(rf"{_SPLITTER}[和与跟、/]|[和与跟、/]{_SPLITTER}")
# 文章指代必须直接处在比较句尾结构中，不能把日本文化、脚本文件里的「本文」当指代。
_ARTICLE_COMPARISON = re.compile(
    r"(?P<reference>当前(?:这篇(?:文章)?|(?:的)?文章)|这篇(?:文章)?|本篇(?:文章)?|本文)"
    r"(?:\s*的?\s*(?:核心)?(?:判断|观点|看法|结论|说法|论点|分析))?\s*"
    r"(?P<request>有(?:何|什么|哪些)(?:不同|差异|区别|异同)|(?:对比|比较)(?:一下)?)[？?。!！\s]*$"
)


def _article_comparison_spans(text: str, author_names: list[str]) -> list[tuple[int, int]]:
    """只掩去确认的指代和比较请求原坐标，词内同形文字及引号外的真实主题不动。"""
    match = _ARTICLE_COMPARISON.search(text)
    if match is None or not any(name in text for name in author_names):
        return []
    before = text[:match.start("reference")]
    if before and not (before[-1].isspace() or before[-1] in "，,；;。.!！？?：:、（(["):
        # 无空白的中文指代须有明确的「作者／观点 + 与／和／跟／同」边界。
        # 「日本文」「合同本文」即使紧挨比较请求，也不能从词内截掉「本文」。
        join = re.search(r"(?:与|和|跟|同)\s*$", before)
        left = before[:join.start()].rstrip() if join else ""
        subjects = [*author_names, *(name + "的" for name in author_names),
                    "判断", "观点", "看法", "结论", "说法", "论点", "分析"]
        if join is None or not any(left.endswith(subject) for subject in subjects):
            return []
    return [match.span("reference"), match.span("request")]


# 两个字的简称（「晚点」）也是平常的词：前面没有别的字，后面空着，或者接着问看法、问写了什么的，才是在点作者的名。
_BEFORE_NAME = r"(?<![^\s，。？！、：,?!:])"
_AFTER_NAME = (
    r"(?=\s|$|(?:最近|以前|之前)?(?:是)?(?:怎么|怎样|如何|咋)(?:看|说|写|讲|想|理解|评价|报道)|写|报道|采访"
    r"|(?:对[^\s，。？！]{1,12})?的?(?:看法|观点|评价|文章|报道|采访))"
)


def _in_full(text: str, sources) -> str:
    """作者的简称换成全名：「Thompson 怎么看 Meta」和「Ben Thompson 怎么看 Meta」问的是一回事。引号里的、排除的不动。"""
    called = {
        name.casefold(): source.author
        for source in sources for name in (source.author, *getattr(source, "called", ())) if name
    }
    if not called:
        return text

    def named(name: str) -> str:
        if len(name) == 2:
            return _BEFORE_NAME + re.escape(name) + _AFTER_NAME
        # 拉丁字母的名字要是一整个词，「Ben Thompsonss」不算。
        return (r"(?<![A-Za-z0-9])" if name[0].isascii() else "") + re.escape(name) + (
            r"(?![A-Za-z0-9])" if name[-1].isascii() else "")

    kept = [match.span() for pattern in (_QUOTED_EXCLUDE, _QUOTE, _EXCLUDE) for match in pattern.finditer(text)]

    def full(match: re.Match) -> str:
        aside = any(start < match.end() and match.start() < end for start, end in kept)
        return match[0] if aside else called[match[0].casefold()]

    either = "|".join(named(name) for name in sorted(called, key=len, reverse=True))
    return re.sub(either, full, text, flags=re.IGNORECASE)


def _is_cjk(text: str) -> bool:
    return bool(_CJK.search(text or ""))


# —— 全库统计：块数、平均长度、各词出现的块数。缓存几分钟，库变了自己会过期。——

_stats_cache: dict[str, tuple[float, float]] = {}
_df_cache: dict[str, tuple[int, float]] = {}
_common_cache: dict[str, tuple[dict[str, int], float]] = {}
# 写法 → 交给全文索引的 tsquery 文本（去掉了切词补出来的子词）。分词参数固定，进程里缓存着就行。
_tsq_cache: dict[str, str] = {}
# 上面两个按查询词增长：网站公开、进程不重启就一直涨。超过这么多条整个清空再攒（重算一个词几毫秒）。
CACHE_MAX_ENTRIES = 20000


def _cache_put(cache: dict, key, value) -> None:
    if key not in cache and len(cache) >= CACHE_MAX_ENTRIES:
        cache.clear()
    cache[key] = value


# 块数在这以下时精确统计（几十毫秒）；更大的库用表的估计行数加抽样的平均长度，不再全表扫一遍。
EXACT_STATS_BELOW = 50000
STATS_SAMPLE_ROWS = 20000


def use_sampled_lexeme_df(estimate: int) -> bool:
    """大库才用 ANALYZE 的词频。小库块数是实数，词频也必须实数。

    导入过程中 autovacuum 可能先 ANALYZE 到一半：词频是当时的比例，pg_class.reltuples
    也还是当时的行数，再乘起来就比现在的实数小一截。块数用实数、词频用这个过期比例，
    IDF 会漂，同一份语料的检索排序能差出十几篇。
    """
    return estimate >= EXACT_STATS_BELOW


def _corpus_stats(conn) -> tuple[int, float]:
    now = time.monotonic()
    cached = _stats_cache.get("corpus")
    if cached and now - cached[1] < DF_TTL_S:
        total, avgdl = _stats_cache["corpus_values"]
        return int(total), avgdl
    row = conn.execute("SELECT reltuples::bigint AS n FROM pg_class WHERE oid = 'article_chunks'::regclass").fetchone()
    estimate = int(row["n"] or 0) if row else 0
    exact = not use_sampled_lexeme_df(estimate)
    if exact:
        row = conn.execute(
            "SELECT count(*) AS n, coalesce(avg(length(body)), 500) AS avgdl FROM article_chunks"
        ).fetchone()
        total = int(row["n"])
        avgdl = float(row["avgdl"] or 500)
    else:
        # BM25 只用平均长度做归一化，抽两万行左右估就够了；REPEATABLE 让同一时刻的结果稳定。
        percent = max(0.5, min(100.0, STATS_SAMPLE_ROWS * 100 / estimate))
        row = conn.execute(
            f"SELECT coalesce(avg(length(body)), 500) AS avgdl FROM article_chunks"
            f" TABLESAMPLE SYSTEM ({percent:.3f}) REPEATABLE (7)"
        ).fetchone()
        total = estimate
        avgdl = float(row["avgdl"] or 500)
    _stats_cache["corpus"] = (float(total), now)
    _stats_cache["corpus_values"] = (float(total), avgdl)
    _stats_cache["corpus_exact"] = exact
    return total, avgdl


def reset_stats_cache() -> None:
    _stats_cache.clear()
    _df_cache.clear()
    _common_cache.clear()


_TSQ_CHAIN = re.compile(r"\s*(<->|<\d+>)\s*")
_TSQ_LEXEME = re.compile(r"^'((?:[^']|'')*)'$")


def _quote_lexeme(word: str) -> str:
    return "'" + word.replace("'", "''") + "'"


def reduce_phrase(tsquery_text: str) -> str:
    """phraseto_tsquery 的结果里，去掉 zhparser 给长词补出来的子词。

    multi_short / seg_with_duality 打开后，「护城河」切成 '护城河' <-> '护城'。索引里两者总是挨着出现，
    所以只查 '护城河' 结果一样，但短语要回表核对位置（逐行解压 tsvector），单个词条全文索引就能直接答。
    只处理「词 <-> 词 <-> …」这种简单的链；词条被前一个词条包含、又不相同，就去掉，距离照原样累加。
    子词总跟在长词后面，排在前面的是另一个词：「线上线下」是 '线' <-> '上线' <-> '下'，去掉「线」就找到「上线下」去了。
    """
    text = (tsquery_text or "").strip()
    if not text:
        return ""
    parts = _TSQ_CHAIN.split(text)
    lexemes, operators = parts[0::2], parts[1::2]
    words = []
    for lexeme in lexemes:
        match = _TSQ_LEXEME.match(lexeme.strip())
        if match is None:
            return text  # 有 & | ! 或括号，不是简单的链，原样用
        words.append(match.group(1).replace("''", "'"))
    if len(words) == 1:
        return text
    positions = [0]
    for operator in operators:
        positions.append(positions[-1] + (1 if operator == "<->" else int(operator[1:-1])))
    kept: list[tuple[int, str]] = []
    for index, word in enumerate(words):
        if index and word != words[index - 1] and word in words[index - 1]:
            continue
        kept.append((positions[index], word))
    if not kept:
        return text
    out = _quote_lexeme(kept[0][1])
    previous = kept[0][0]
    for position, word in kept[1:]:
        gap = position - previous
        out += (" <-> " if gap == 1 else f" <{gap}> ") + _quote_lexeme(word)
        previous = position
    return out


def single_lexeme(tsquery_text: str) -> str | None:
    """tsquery 只有一个词条时返回这个词条。"""
    match = _TSQ_LEXEME.match((tsquery_text or "").strip())
    return match.group(1).replace("''", "'") if match else None


def _form_tsquery_sql(forms: list[str], params: dict, prefix: str) -> str:
    parts, asked = [], set()
    for index, form in enumerate(forms):
        key = f"{prefix}_{index}"
        reduced = _tsq_cache.get(form)
        if reduced in asked:
            continue  # 「600块」和「600 块」切出来一样，找一次就行
        if reduced:
            asked.add(reduced)
            params[key] = reduced
            parts.append(f"%({key})s::tsquery")
        else:
            params[key] = form
            parts.append(f"phraseto_tsquery('chinese', %({key})s)")
    return "(" + " || ".join(parts) + ")" if parts else ""


def _common_lexemes(conn) -> dict[str, int]:
    """全库最常见的那几百个词条各出现在多少块里，从 ANALYZE 的统计信息里读，不用数。

    常见词正是数起来最慢的（几万块逐个过）；没有统计信息（新库还没 ANALYZE）时返回空，退回去数。
    只在大库使用。小库见 use_sampled_lexeme_df。
    """
    now = time.monotonic()
    cached = _common_cache.get("chunks")
    if cached and now - cached[1] < DF_TTL_S:
        return cached[0]
    rows = conn.execute(
        """
        SELECT e.elem, e.freq, c.reltuples
        FROM pg_stats s
        JOIN pg_class c ON c.oid = 'article_chunks'::regclass
        CROSS JOIN LATERAL unnest(
          s.most_common_elems::text::text[],
          s.most_common_elem_freqs[1:cardinality(s.most_common_elems::text::text[])]
        ) AS e(elem, freq)
        WHERE s.schemaname = current_schema() AND s.tablename = 'article_chunks' AND s.attname = 'search_tsv'
        """
    ).fetchall()
    found = {
        row["elem"]: int(round(float(row["freq"]) * float(row["reltuples"])))
        for row in rows
        if row["reltuples"] and float(row["reltuples"]) > 0
    }
    _common_cache["chunks"] = (found, now)
    return found


def _document_frequency(conn, term: Term, total: int) -> int:
    key = term.kind + ":" + "|".join(term.forms)
    now = time.monotonic()
    cached = _df_cache.get(key)
    if cached and now - cached[1] < DF_TTL_S:
        return cached[0]
    # 小库的块数是实数。词频也实数，避免乘上导入中途 ANALYZE 留下的过期比例。
    _corpus_stats(conn)
    if len(term.forms) == 1 and not _stats_cache.get("corpus_exact"):
        lexeme = single_lexeme(_tsq_cache.get(term.forms[0], ""))
        if lexeme is not None:
            common = _common_lexemes(conn)
            if lexeme in common:
                found = min(max(total, 1), common[lexeme])
                _cache_put(_df_cache, key, (found, now))
                return found
    params: dict = {}
    tsq = _form_tsquery_sql(term.forms, params, "df")
    # 封顶计数：超过库的四分之一就不再数下去，IDF 已经很低，精确值不影响排序。
    cap = max(20000, total // 4)
    params["cap"] = cap
    row = conn.execute(
        f"SELECT count(*) AS n FROM (SELECT 1 FROM article_chunks WHERE search_tsv @@ {tsq} LIMIT %(cap)s) s",
        params,
    ).fetchone()
    found = int(row["n"])
    _cache_put(_df_cache, key, (found, now))
    return found


def _usable_forms(conn, forms: list[str]) -> list[str]:
    """去掉切词后为空的写法（纯标点之类），否则 phraseto_tsquery 会得到空查询。顺手记下精简后的 tsquery。"""
    usable = []
    for form in forms:
        cached = _tsq_cache.get(form)
        if cached is not None:
            if cached:
                usable.append(form)
            continue
        row = conn.execute(
            "SELECT numnode(q) AS n, q::text AS t FROM phraseto_tsquery('chinese', %s) AS q", (form,)
        ).fetchone()
        if int(row["n"] or 0) > 0:
            reduced = coded.one_lookup(form) or reduce_phrase(row["t"])
            if coded.ONE_AFTER.search(form) and _written_less_than(conn, reduced, ENOUGH_WRITTEN):
                reduced += ":*"  # 「600 块」要找到「600 块的时候」：索引里跟在 600 后面的是「块的」，按开头的字对
            _cache_put(_tsq_cache, form, reduced)
            usable.append(form)
        else:
            _cache_put(_tsq_cache, form, "")
    return usable


def _written_less_than(conn, tsquery: str, least: int) -> bool:
    row = conn.execute(
        "SELECT count(*) AS n FROM (SELECT 1 FROM article_chunks WHERE search_tsv @@ %s::tsquery LIMIT %s) AS found",
        (tsquery, least),
    ).fetchone()
    return int(row["n"]) < least


def _selective_limit(total: int) -> int:
    """出现在多少块以内的词才拿来召回。小库全收；大库按 6% 算，最多六万块，召回成本有上限。"""
    return min(max(3000, int(total * 0.06)), 60000)


def _fill_stats(conn, terms: list[Term]) -> list[Term]:
    total, _avgdl = _corpus_stats(conn)
    kept = []
    for term in terms:
        term.forms = _usable_forms(conn, term.forms or [term.text])
        if not term.forms:
            continue
        df = _document_frequency(conn, term, total)
        term.df = df
        term.idf = _idf(total, max(df, _written(conn, term.half, total)) if term.half else df)
        if term.said:
            term.said_idf = _idf(total, _written(conn, term.said, total))
        term.selective = df <= _selective_limit(total)
        kept.append(term)
    return kept


def _idf(total: int, df: int) -> float:
    return math.log(1 + (max(total, 1) - df + 0.5) / (df + 0.5))


# —— 读懂问题 ——


def _segment(conn, text: str) -> list[tuple[str, str]]:
    """读问题用的切词：每个字、每个词各一项，带它自己的词性，按原文顺序、互不重叠（迁移 043 的 query_tokens）。

    索引那边开着 seg_with_duality：相邻的单字两两拼成二元组，词性记的是后一个字的。读问题不能照着它筛，
    「底和顶」会成「底和」（连词）「和顶」（动词），前一个当虚词丢掉、只剩「和顶」。这里拿到的是没拼过的单字。
    """
    if not text.strip():
        return []
    rows = conn.execute("SELECT token, alias FROM query_tokens(%s)", (text,)).fetchall()
    return [(row["token"], row["alias"]) for row in rows]


def _searchable(piece: query_words.Piece) -> bool:
    """切出来的一截能不能单独拿去找。"""
    if coded.WHOLE.fullmatch(piece.text) or re.match(r"\d{3}", piece.text) and piece.kind == "m":
        return True  # 「100 亿」「20 倍」「A 股」；「3 个」要和旁边的连着写才要
    if len(piece.text) < 2:
        return False
    if _LATIN_WORD.match(piece.text):  # 不看词性：「理想L9」的 L9、「M5芯片」的 M5，词典标成助词
        return piece.text.lower() not in EN_STOPWORDS and piece.text not in EN_SAID
    if piece.kind not in KEEP_TYPES:
        return False
    if _is_cjk(piece.text):
        return piece.text not in STOPWORDS
    return piece.text.isdigit() and len(piece.text) > 2 and not _YEAR.fullmatch(piece.text)


def _written(conn, text: str, total: int) -> int:
    """库里多少块连着写了这几个字。写「十倍股」的也算写了「10倍股」。"""
    forms = _usable_forms(conn, coded.ways(text))
    return _document_frequency(conn, Term(text, "word", 0, forms=forms), total) if forms else 0


def _models(conn, text: str, matcher) -> list[tuple[int, int, list[str]]]:
    """text 里写到的型号（coded.named），库里也当型号写过的才算。matcher 认公司名：「小米 17」。"""
    names = [span[:2] for span in [*brands.named(text), *(matcher.spans(text) if matcher else [])]]
    return [span for span in coded.named(text, names) if _is_a_model(conn, span[2])]


def _is_a_model(conn, ways: list[str]) -> bool:
    key = "model:" + ways[0].lower()
    now = time.monotonic()
    cached = _df_cache.get(key)
    if cached is None or now - cached[1] >= DF_TTL_S:
        params = {"told": coded.evidence(ways)}
        tsq = _form_tsquery_sql(_usable_forms(conn, ways), params, "model")
        params["least"] = query_words.LEAST
        row = conn.execute(
            "SELECT count(*) AS n FROM (SELECT 1 FROM article_chunks"
            f" WHERE search_tsv @@ {tsq} AND body ~ %(told)s LIMIT %(least)s) AS found", params,
        ).fetchone()
        cached = (int(row["n"]), now)
        _cache_put(_df_cache, key, cached)
    return cached[0] >= query_words.LEAST


def _called(conn, matcher, text: str) -> list[tuple[int, int, list[str]]]:
    """text 里写到的牌子（brands）和型号，叠在一处的留长的：「Claude 4」里有「Claude」。"""
    found: list[tuple[int, int, list[str]]] = []
    for span in sorted([*brands.named(text), *_models(conn, text, matcher)], key=lambda span: (span[0], -span[1])):
        if not found or span[0] >= found[-1][1]:
            found.append(span)
    return found


def _cut(conn, text: str) -> list[query_words.Piece]:
    pieces: list[query_words.Piece] = []
    end = 0  # 上一截在 text 里结束的位置
    for whole in [*coded.WHOLE.finditer(text), None]:
        stop = whole.start() if whole else len(text)
        for token, kind in _segment(conn, text[end:stop]):
            token = token.strip()
            start = text.find(token, end, stop) if token else -1
            if start < 0:
                continue
            end = start + len(token)
            pieces.append(query_words.Piece(token, query_words.KINDS.get(token, kind), start, end))
        if whole:
            pieces.append(query_words.Piece(whole[0], "m" if whole[0][0].isdigit() else "n", *whole.span()))
            end = whole.end()
    return pieces


def _one_more(conn, text: str, masked: str, names: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """text 里哪几个名字后面那个字跟着名字走，连它从哪到哪（query_words.one_more）。masked 是名字都换成逗号的。"""
    if not any(_is_cjk(masked[end:end + 1]) for _start, end in names):
        return []
    total, _avgdl = _corpus_stats(conn)
    pieces = _cut(conn, masked)
    found = []
    for start, end in names:
        at = next((at for at, piece in enumerate(pieces) if piece.start == end), None)
        if at is None:
            continue
        after = [pieces[at], *(piece for piece in pieces[at + 1:at + 2] if piece.start == pieces[at].end)]
        name = query_words.Piece(text[start:end], "n", start, end)
        if query_words.one_more(
            name, after, lambda part: _written(conn, part, total), lambda part: _cut(conn, part), max(total, 1),
        ):
            found.append((start, end + 1))
    return found


def _entries(conn, words: list[str]) -> set[str]:
    """哪几个是词典里的词：整个切成一截的。"""
    rows = conn.execute(
        "SELECT word FROM unnest(%s::text[]) word WHERE (SELECT count(*) FROM query_tokens(word)) = 1", (words,)
    )
    return {row["word"] for row in rows}


def _pieces(conn, text: str) -> list[query_words.Piece]:
    """切词，再把切错了地方的挪回来（query_words.recut）。"""
    pieces = _cut(conn, text)
    crossings = query_words.crossings(pieces)
    total, _avgdl = _corpus_stats(conn)
    return query_words.recut(
        pieces, lambda part: _written(conn, part, total), _entries(conn, crossings) if crossings else set(),
        lambda part: _cut(conn, part), max(total, 1),
    )


def _content_tokens(
    conn, pieces: list[query_words.Piece], *, alone: bool, named: bool = False, filed: bool = False,
) -> tuple[list[str], list[str]]:
    """（要拿去找的几个词, 其中问的是哪几样东西）。"""
    if not pieces:
        return [], []
    total, _avgdl = _corpus_stats(conn)
    counts: dict[str, int] = {}

    def written(part: str) -> int:
        if part not in counts:
            # 一句话最多问这么多次；再多就当没见过，照字面找。
            counts[part] = _written(conn, part, total) if len(counts) < WRITTEN_LOOKUPS else 0
        return counts[part]

    def skipped(part: str) -> bool:
        return part in RECENT_WORDS or bool(_YEAR.fullmatch(part))

    found = query_words.words(
        pieces, written, max(total, 1), searchable=_searchable, alone=alone, named=named, filed=filed, skipped=skipped,
    )
    tokens = [token for token in found if token not in STOPWORDS]
    # 同一句里长词包着的短词（「护城河」和另一处的「护城」）只留长的。
    tokens = [t for t in tokens if not any(t != other and t in other for other in tokens)]
    names = [] if filed else query_words.named(pieces, tokens, skipped)
    # 「OpenAI 的关系」有时切成「关」「系」：词典里有这个词，不是一个名字。
    known = _entries(conn, names) if names else set()
    return tokens, [name for name in names if name not in known]


def _whitespace_pieces(text: str, name_spans=()) -> list[tuple[str, bool]]:
    """按空白切开，跳过登记全名内部的空白。返回 (片段, 是否和前一段是「或」的关系)。"""
    pieces: list[tuple[str, bool]] = []
    join_next = False
    start = 0
    for separator in re.finditer(r"\s+|$", text):
        if any(left < separator.start() < right for left, right in name_spans):
            continue
        piece = text[start:separator.start()]
        start = separator.end()
        if not piece:
            continue
        if piece in ("or", "OR", "|", "或"):
            join_next = bool(pieces)
            continue
        pieces.append((piece, join_next))
        join_next = False
    return pieces


def analyze(
    conn,
    question: str,
    sources,
    *,
    company_rows: list[dict] | None = None,
    expansions: dict[str, list[str]] | None = None,
    literal: bool = False,
    topical: bool = False,
    his: bool = False,
) -> Query:
    """把问题拆成公司、作者、短语、排除词和检索词。expansions 是模型给的同义词：{原词: [同义词]}。

    his：只在一位作者写的里面找，「最近买了什么」问的就是他。
    literal：一个能找的词都没有时（「酒」「公司」「怎么看」）照字面整截去找，搜索页用。
    topical：说得出在问什么的（「酒」「什么是好公司」）才这样，问库用。「总结一下最近的观点」「帮我总结」「2025 年写了
    什么」说不出，要的是范围里各篇的开头。
    """
    # 地址栏里的 %00 会变成 NUL 字符，Postgres 的文字不收，切词那一步就报错（检索页、问库都走这里）。
    raw = (question or "").replace("\x00", " ").translate(_HALF_WIDTH).strip()[:500]
    if not _QUOTE.search(raw):
        raw = people.in_charge(query_words.rejoined(query_words.unwrapped(coded.tidied(raw))))
        raw = industries.only(raw) or raw  # 「咖啡行业」要找的是「咖啡」，段落里写没写「行业」不要紧
    raw = _in_full(raw, sources)
    rows = company_rows if company_rows is not None else load_company_rows(conn)
    matcher = cached_matcher("aho", rows) if rows else None
    typed, sentence = raw, ""
    if matcher and not any(aside.search(raw) for aside in (_QUOTED_EXCLUDE, _QUOTE, _EXCLUDE)):
        raw = brands.unnicked(coded.listed(raw, rows))
        raw = typed = spelled_out(raw, [span[:2] for span in matcher.spans(raw)],
                                  [[row["name_zh"], *(row["aliases"] or [])] for row in rows], brands.LINES)
        raw = typed = how_it_went(raw, [span[:2] for span in matcher.spans(raw)])
        raw = typed = query_words.but(
            raw, [span[:2] for span in [*matcher.spans(raw), *brands.named(raw)]],
            [span[:2] for span in people.named(raw)])
        raw = typed = query_words.earning(raw, {span[1] for span in [*matcher.spans(raw), *brands.named(raw)]})
        # 问的是一家公司、一单、一家店赚多少。「段永平在网易上赚了多少」照打的找。
        if (matcher.spans(raw) or brands.named(raw) or wordings.named(raw)) and not people.named(raw):
            raw, sentence = query_words.in_figures(raw)
    text = raw
    excludes: list[str] = []
    for match in _QUOTED_EXCLUDE.finditer(text):
        phrase = next(group for group in match.groups() if group).strip()
        if phrase and phrase not in excludes:
            excludes.append(phrase)
    text = _QUOTED_EXCLUDE.sub(" ", text)
    phrases: list[str] = []
    for match in _QUOTE.finditer(text):
        phrase = next(group for group in match.groups() if group)
        if phrase.strip() and phrase.strip() not in phrases:
            phrases.append(phrase.strip())
    text = _QUOTE.sub(" ", text)
    exclude_pattern = _EXCLUDE_LINES if "\n" in raw else _EXCLUDE
    for match in exclude_pattern.finditer(text):
        if match.group(1) and match.group(1) not in excludes:
            excludes.append(match.group(1))
    text = exclude_pattern.sub(" ", text)
    # 「方伟怎么看好公司」当「方伟 好公司」切，「最近一季云收入」当「云收入」切。
    text = query_words.THIS_QUARTER.sub(" ", query_words.LOOKS.sub(" ", text))
    # 问两样东西有什么不一样的，读者写的是哪个词；None 是没问。
    differs: list[str] | None = None
    if query_words.VERSUS.search(text):
        text, differs = query_words.VERSUS.sub(" ", text), []
    years = sorted({int(year) for year in _YEAR.findall(text)} | coded.reported_in(text))

    by_id = {int(row["id"]): row for row in rows}
    # 「上市公司财报造假」里的「公司财报」不是在点那个来源。
    author_names = sorted({
        source.author for source in sources if source.author and getattr(source, "kind", "") not in OFFICIAL_KINDS
    }, key=len, reverse=True)
    comparison_spans = _article_comparison_spans(text, author_names)

    terms: list[Term] = []
    companies: list[dict] = []
    authors: list[str] = []
    pairs: list[tuple[str, str]] = []
    alone: set[int] = set()  # 单独写到名字的公司
    for index, phrase in enumerate(phrases):
        terms.append(Term(phrase, "phrase", index, forms=[phrase], weight=1.3))
    # 每个词自成一组（组与组之间是「且」）；用 or 连起来的片段并成一组（组内是「或」）。
    next_group = len(phrases)
    piece_group = -1
    piece_cursor = 0
    bare = not phrases
    told = bool(query_words.ON_COMPANIES.search(raw))  # 说没说出来在问什么
    # 先在整句标出跨空格的名字，避免把 Ping An Bank 拆成普通词或错认成 Ping An。
    name_spans = [
        match.span() for name in author_names if " " in name
        for match in re.finditer(r"(?<![A-Za-z0-9])" + re.escape(name) + r"(?![A-Za-z0-9])", text)
    ]
    name_spans.extend(
        (start, end) for start, end, _ in [
            *people.named(text), *_called(conn, matcher, text), *coded.quarters(text), *wordings.named(text)]
        if " " in text[start:end])
    if matcher and " " in text:
        name_spans.extend((start, end) for start, end, _ in matcher.spans(text) if " " in text[start:end])
    for piece, joined in _whitespace_pieces(text, name_spans):
        piece_start = text.index(piece, piece_cursor)
        piece_cursor = piece_start + len(piece)
        shared = piece_group if joined and piece_group >= 0 else None
        masked = piece
        # 先按原坐标拿掉句尾指代和比较请求，长度不变，后面的公司坐标仍然对准原文。
        for start, end in comparison_spans:
            low, high = max(0, start - piece_start), min(len(piece), end - piece_start)
            if low < high:
                masked = masked[:low] + " " * (high - low) + masked[high:]
        found: list[tuple[str, str, list[str], int | None]] = []  # (文字, 类型, 写法, 公司 id)
        # 认出来的名字、说法写在哪，从哪到哪。拿掉的都换成一样长的逗号，坐标一直对准 piece。
        things: list[tuple[int, int, str]] = []
        names_at: list[tuple[int, int]] = []  # 其中哪几处是公司、牌子
        if matcher is not None:
            # 「iPhone 17」「小米 17」问的是这一款，不是出它的那家公司。
            models = [range(start, end) for start, end, _names in _models(conn, piece, matcher)]
            spans = sorted((
                span for span in matcher.spans(piece)
                if not any(span[0] in model and span[1] - span[0] < len(model) for model in models)
            ), key=lambda span: span[0])
            wider = [
                range(start, end) for start, end, _names in [*brands.named(piece), *wordings.named(piece)]]
            for start, end, company_id in spans:
                row = by_id[company_id]
                if all(int(c["id"]) != company_id for c in companies):
                    companies.append(dict(row))
                if all(t.company_id != company_id for t in terms) and all(f[3] != company_id for f in found):
                    found.append((row["name_zh"], "company", [a for a, _fold in iter_alias_specs(row)], company_id))
                if any(start in name and end - start < len(name) for name in wider):
                    continue  # 「阿里云」「苹果税」整个是一样东西，下面照整个找
                alone.add(company_id)
                things.append((start, end, row["name_zh"]))
                names_at.append((start, end))
                masked = masked[:start] + _SPLITTER * (end - start) + masked[end:]
        for name in author_names:
            if name in masked:
                if name not in authors:
                    authors.append(name)
                masked = masked.replace(name, _SPLITTER * len(name))
        # 人名按这个人的几种叫法找：搜「段永平」，写「阿段」的也要（people）。
        persons = people.named(masked)
        for _start, _end, names in persons:
            bare, told = False, True
            if not any(names[0] in forms for forms in [*(t.forms for t in terms), *(f[2] for f in found)]):
                found.append((names[0], "person", names, None))
        for start, end, _names in persons:
            masked = masked[:start] + _SPLITTER * (end - start) + masked[end:]
        # 公司表里没有的公司、牌子照名单整个去找（brands）：「得物」在词典里是两个单字，「海螺水泥」是两个词。型号也是
        # （coded）：「iPhone 17」「Model Y」拆开就只剩「iPhone」「Model」。
        # 一样东西的几种叫法一起找：搜「安卓」，写「Android」的也要（wordings），「25Q3」和「2025年三季度」也是。
        for kind, called in (
            ("name", partial(_called, conn, matcher)), ("word", coded.quarters), ("word", wordings.named),
        ):
            for start, end, names in called(masked):
                bare, told = bare and kind == "name", True
                if not any(names[0] in forms for forms in [*(t.forms for t in terms), *(f[2] for f in found)]):
                    found.append((names[0], kind, names, None))
                things.append((start, end, names[0]))
                names_at.extend([(start, end)] if kind == "name" else [])
                masked = masked[:start] + _SPLITTER * (end - start) + masked[end:]
        # 名字带着一个字的（「微信群」「比亚迪秦」）也是另一样东西；「茅台酒」「腾讯系」说的还是它，那个字不拿去找。
        own = False
        for start, end in _one_more(conn, piece, masked, names_at):
            thing = piece[start:end]
            bare, told = False, True
            masked = masked[:start] + _SPLITTER * (end - start) + masked[end:]
            if thing[-1] in query_words.OWN:
                own = True
                continue
            if all(thing not in t.forms for t in terms):
                found.append((thing, "word", [thing], None))
            things.append((start, end, thing))
        masked = re.sub(f"{_SPLITTER}{{2,}}", _SPLITTER, masked)
        if not comparison_spans:
            masked, versus = query_words.compared(masked)
            if versus is not None:
                differs = [*(differs or []), *versus]
                bare, told = False, True
        whole = masked == piece
        masked = apart(query_words.asked(masked, alone=whole))
        rest = _pieces(conn, masked)
        # 「副品牌要不要做」「菜卖得贵不贵」是问话，不是一个名字。
        named = whole and masked == piece and not query_words.ASKS.search(piece)
        tokens, names = _content_tokens(conn, rest, alone=whole, named=named, filed=mentioned(raw))
        if (terms or found) and query_words.asks(piece) and not _BESIDE_A_NAME.search(masked):
            names = []  # 「通达系 为什么赚钱」「估值 多少算贵」：问的是前面那一截。「瑞幸和某某怎么比」问的是两家
        # 整句就是一个说法的（「越跌越卖」）照原样找。
        # 「卖一辆车」「卖 AI」卖的是货，不是股票。
        goods = [piece[start:end] for start, end, _name in things if (start, end) not in names_at]
        sells = (tokens != [masked.strip()] and query_words.sells(rest, masked)
                 and not any(re.search(rf"卖\s?{re.escape(thing)}", piece) for thing in goods))
        if sells:
            tokens, names = _content_tokens(conn, [part for part in rest if part.text != "卖"], alone=False)
        told = told or any(query_words.says_what(part) and part.text not in STOPWORDS for part in rest)
        if own or any(query_words.means_something(part) and part.text not in STOPWORDS for part in rest):
            bare = False
            # 「茅台酒」「阿里系公司」：没剩下能单独找的词。库里这么写过的，整截去找。
            if not tokens and not whole and _written(conn, piece, _corpus_stats(conn)[0]) >= query_words.LEAST:
                tokens = [piece]
        spelled = [
            (token, [way for form in query_words.spelled(token) for way in coded.ways(form, text)]) for token in tokens]
        for token, forms in [*([("卖", query_words.SOLD)] if sells else []), *spelled]:
            if not any(t.text == token and t.kind == "word" for t in terms):
                found.append((token, "name" if token in names else "word", list(forms), None))
        for first, second in zip(tokens, tokens[1:], strict=False):
            if first + second in masked:
                pairs.append((first, second))
        for start, end, name in things:
            pairs.extend((token, name) for token in tokens if piece.endswith(token, 0, start))
            pairs.extend((name, token) for token in tokens if piece.startswith(token, end))
            pairs.extend((name, other) for follows, _end, other in things if follows == end and other != name)
        for text_, kind, forms, company_id in found:
            if shared is not None:
                group = shared
            else:
                group = next_group
                next_group += 1
            weight = 1.5 if kind == "company" else 1.0
            person = kind == "person"
            mine = text_ in tokens
            terms.append(Term(text_, "word" if person or kind == "name" else kind, group, forms=forms, weight=weight,
                              company_id=company_id, person=person, named=person or kind == "name",
                              half=query_words.half_of(rest, text_) if mine else "",
                              said=query_words.as_said(rest, text_) if mine else ""))
        if found:
            piece_group = shared if shared is not None else next_group - len(found)
    if differs is not None:
        # 光写着「区别」两个字的，就找这两个字。
        others = terms or authors
        differs += query_words.DIFFERS if others else ()
        weight, aside = DIFFERS_WEIGHT if others else 1.0, bool(terms)
        terms.extend(
            Term(word, "word", next_group, forms=[word], weight=weight, aside=aside) for word in dict.fromkeys(differs))
    recent = any(word in raw for word in RECENT_WORDS)
    timeline = any(word in raw for word in TIMELINE_WORDS)
    trades = None if phrases or excludes else _trades(raw, authors, matcher, his=his)
    if trades and trades.wants != "not":  # 整句问的就是这件事，写着「加仓」「建仓」的都算。问为什么没有的，照常找道理
        kept = [term for term in terms if term.kind == "company" or term.person or term.named]
        ways = deeds.OFTEN[trades.kind]
        word = next((term.text for term in terms if term not in kept), ways[0])
        terms = [*kept, Term(word, "word", next_group, forms=[word, *ways])]
        pairs, bare, told = [], False, True
    if topical and told and not (recent or timeline or years):
        literal = True
    # 「方伟怎么看酒」在他写的里面找「酒」。「方伟最近在聊什么」「方伟 今天」要的是他的文章，按时间列。
    whole = literal and not terms and (not authors or told and not (recent or timeline or years))
    if whole:
        terms = [
            Term(piece, "word", group, forms=[piece])
            for group, (piece, _joined) in enumerate(
                _whitespace_pieces(without_authors(text, authors) if authors else text))
        ]
    if expansions:
        next_group = max([t.group for t in terms] + [-1]) + 1
        for original, alternatives in expansions.items():
            base = next((t for t in terms if t.text == original), None)
            for alternative in alternatives[:4]:
                alternative = (alternative or "").strip()
                if not alternative or len(alternative) > 20 or any(alternative in (t.forms or [t.text]) for t in terms):
                    continue
                if base is not None:
                    terms.append(Term(
                        alternative, "expansion", base.group, forms=[alternative], weight=0.7, aside=base.aside))
                else:
                    # 模型补充的新词：单独成组，只加分，不计入覆盖率。
                    terms.append(Term(alternative, "expansion", -1 - next_group, forms=[alternative], weight=0.4))
                    next_group += 1

    if query_words.what_he_did(people.without(raw)):
        terms = [replace(term, firms=people.runs(term.forms)) if term.person else term for term in terms]
    terms = _fill_stats(conn, terms)
    # 「逐字稿」照字面找得到，是一样东西；「什么是好公司」有人原样写过，也还是一句问话。
    whole = whole and (query_words.asks(raw) or not any(term.df for term in terms))
    # 问题很长时只留信息量最大的十几个词，避免把整句话都拿去召回。
    originals = [t for t in terms if t.kind != "expansion"]
    if len(originals) > 12:
        keep = {id(t) for t in sorted(originals, key=lambda t: t.idf, reverse=True)[:12]}
        terms = [t for t in terms if t.kind == "expansion" or id(t) in keep]
    content = [t for t in terms if t.kind in ("word", "phrase")]
    author_intent = any(word in raw for word in AUTHOR_INTENT) or _WHO_SAYS.search(raw) is not None
    return Query(
        raw=raw,
        terms=terms,
        companies=companies,
        authors=authors,
        excludes=excludes,
        pairs=pairs,
        years=years,
        recent=recent,
        overview=not content,
        timeline=timeline,
        author_intent=author_intent,
        bare=bare,
        whole=whole,
        within=frozenset(int(company["id"]) for company in companies) - alone,
        today=recent or query_words.on_today(typed, named=bool(companies) or any(term.named for term in terms)),
        trades=trades,
        number=query_words.a_number(typed),
        sentence="" if sentence == raw else sentence,
    )


def _trades(raw: str, authors: Sequence[str], matcher, *, his: bool) -> deeds.Asked | None:
    """这句话是不是在问一个人自己买了、卖了、拿着什么（deeds.asked）。his：没写是谁的，问的是这位作者。"""
    marks = [(start, end, deeds.WHO) for start, end, _names in people.named(raw)]
    marks += [(*found.span(), deeds.WHO) for name in authors for found in re.finditer(re.escape(name), raw)]
    marks += [(start, end, deeds.THING) for start, end, _company in (matcher.spans(raw) if matcher else ())]
    text, at = "", 0
    for start, end, mark in sorted(marks, key=lambda one: (one[0], -one[1])):
        if start >= at:
            text, at = text + raw[at:start] + mark, end
    text += raw[at:]
    return deeds.asked(deeds.WHO + text if his and deeds.WHO not in text else text)


def preset_query(query: Query) -> Query:
    """预设问题（公司页、作者页的「问 AI」）没有检索词，只看范围。"""
    return replace(query, terms=[t for t in query.terms if t.kind == "company"], pairs=[], overview=True, timeline=True)


# —— 召回 ——


# 译文块的标题用中文标题（有的话），打分时的标题上下文和页面上显示的都是中文。
_SELECT_COLUMNS = """
c.article_id, c.ord, c.heading, c.body, c.lang, c.anchor,
CASE WHEN c.lang = 'zh' THEN coalesce(
  nullif((SELECT tr.title_zh FROM article_translations tr WHERE tr.article_id = c.article_id
          AND tr.content_hash=a.content_hash), ''), a.title
) ELSE a.title END AS title,
a.source_id, a.published_at
"""


def _article_match(tsq: str, *, ocr: bool = False) -> str:
    """文章级的全文命中：原文的标题和正文，加上中文译文的标题和正文。

    写成几个子查询的并集，各自都能走 GIN 索引；写成 OR EXISTS 会退化成逐行过滤，库大了很慢。
    末尾的 IS TRUE 不能省：有它，命中的文章先算成一张哈希表，每篇只查一次表。没有它，规划器把这一条改写成连接，
    范围小的时候（只找公司财报、一个小来源、几天的文章）挑嵌套循环，每篇都把命中「广告」的几千篇重找一遍：
    12-23 财报进到一百多份，常见词的搜索从半秒变成四到六秒。
    ocr：再算上图片里的字（lang = 'ocr' 的检索块）。只在截图里写了这个词的星球帖，结果里列着，
    数篇数时也要数到（「送货上门」结果 55 篇，来源计数只数到 16 篇）。
    """
    parts = [
        f"SELECT ai.id FROM articles ai WHERE ai.search_tsv @@ {tsq}",
        f"SELECT tq.article_id FROM article_translations tq JOIN articles ta ON ta.id=tq.article_id"
        f" WHERE tq.content_hash=ta.content_hash AND tq.search_tsv @@ {tsq}",
    ]
    if ocr:
        parts.append(f"SELECT oc.article_id FROM article_chunks oc WHERE oc.lang = 'ocr' AND oc.search_tsv @@ {tsq}")
    return f"(a.id IN ({' UNION ALL '.join(parts)})) IS TRUE"


def _prefer_translation(rows: list[dict], phrases: list[str] | None = None) -> list[dict]:
    """保留逐块证据；同篇有中文不能授权丢掉英文或OCR，重复片段由选择器处理。"""
    return rows


def _phrases(query: Query) -> list[str]:
    return [term.forms[0] for term in query.terms if term.kind == "phrase" and term.forms]


def _wanted(query: Query) -> Query:
    """要写到的词：拿去找段落的、算这篇写没写全的，都只看它们。

    「区别、不同」只排先后：两家都写到的段落本来就找得到，顺口写了「不同」的有几千段，找出来再排要多花半秒。
    别的一个词也没有的（光写着「区别」），照旧看它。
    """
    kept = [term for term in query.terms if not term.aside]
    return replace(query, terms=kept) if kept else query


def _group_tsquery(query: Query, params: dict, *, only_selective: bool, operator: str, prefix: str) -> str:
    by_group: dict[int, list[Term]] = defaultdict(list)
    for term in query.terms:
        if term.group < 0:
            continue
        by_group[term.group].append(term)
    parts = []
    for group, terms in sorted(by_group.items()):
        if only_selective and not any(term.selective for term in terms):
            continue
        forms = [form for term in terms for form in term.forms]
        sql = _form_tsquery_sql(forms, params, f"{prefix}{group}")
        if sql:
            parts.append(sql)
    if not parts:
        return ""
    return "(" + f" {operator} ".join(parts) + ")"


# 一路召回最多拿这么多索引命中来排名。常见词在大库里可能命中几十万块，不封顶就会拖慢。
FTS_POOL = 20000


def _fts_keys(conn, scope: Scope, tsq: str, params: dict, limit: int, *, company_ids: list[int] | None = None):
    """一路全文召回，只取 (文章, 块号)。正文等各路合并去重后再一次取回。"""
    where, scope_params = scope_clause(scope)
    extra = ""
    if company_ids:
        params["fts_companies"] = company_ids
        extra = (
            " AND EXISTS (SELECT 1 FROM article_mentions fm WHERE fm.article_id = a.id"
            " AND fm.company_id = ANY(%(fts_companies)s))"
        )
    params.update(scope_params)
    params["fts_limit"] = limit
    params["fts_pool"] = FTS_POOL
    rows = conn.execute(
        f"""
        SELECT pool.article_id, pool.ord
        FROM (
          SELECT c.article_id, c.ord, c.search_tsv, a.published_at
          FROM article_chunks c
          JOIN articles a ON a.id = c.article_id
          WHERE {where} AND {current_chunk_sql()} AND c.search_tsv @@ {tsq}{extra}
          LIMIT %(fts_pool)s
        ) pool
        ORDER BY ts_rank_cd(pool.search_tsv, {tsq}) DESC, pool.published_at DESC NULLS LAST
        LIMIT %(fts_limit)s
        """,
        params,
    ).fetchall()
    return [(row["article_id"], row["ord"]) for row in rows]


def _title_keys(conn, query: Query, scope: Scope, limit: int) -> list[tuple[int, int]]:
    """标题命中的文章。段落块不含标题，只按块召回会漏掉「标题写了、正文没写」的文章，这里取它们的第一块。

    文章级全部命中的都算（顺带接住词散在不同段落里的文章），标题里就有全部词组的排前面，其余按时间新的在前。
    标题单独有索引（title_tsv），判断标题命中很便宜；以前按整篇的 ts_rank 排，常见词能命中几万篇，
    逐篇解压整篇的 tsvector，库大了很慢。
    """
    params: dict = {}
    words = Query(**{**query.__dict__, "terms": [t for t in query.terms if t.kind != "company"]})
    tsq = _group_tsquery(words, params, only_selective=False, operator="&&", prefix="title") if words.terms else ""
    company_ids = [t.company_id for t in query.terms if t.kind == "company" and t.company_id is not None]
    where, scope_params = scope_clause(scope)
    params.update(scope_params)
    params["title_limit"] = limit
    conditions = [where]
    for index, company_id in enumerate(company_ids):
        params[f"title_company_{index}"] = company_id
        conditions.append(
            "EXISTS (SELECT 1 FROM article_mentions tm WHERE tm.article_id = a.id"
            f" AND tm.company_id = %(title_company_{index})s AND tm.depth = 'title')"
        )
    if tsq:
        conditions.append(_article_match(tsq))
        title_hit = (
            f"(a.title_tsv @@ {tsq} OR a.id IN"
            f" (SELECT tt.article_id FROM article_translations tt JOIN articles ta ON ta.id=tt.article_id"
            f" WHERE tt.content_hash=ta.content_hash AND tt.title_tsv @@ {tsq}))"
        )
        order = f"{title_hit} DESC, a.published_at DESC NULLS LAST, a.id DESC"
    elif company_ids:
        order = "a.published_at DESC NULLS LAST"
    else:
        return []
    params["zh_first"] = TRANSLATION_ORD_BASE
    rows = conn.execute(
        f"""
        SELECT a.id,
               CASE WHEN EXISTS (
                 SELECT 1 FROM article_chunks zc WHERE zc.article_id = a.id AND zc.ord = %(zh_first)s
                   AND {current_chunk_sql('zc')}
               ) THEN %(zh_first)s ELSE 0 END AS first_ord
        FROM articles a
        WHERE {' AND '.join(conditions)}
        ORDER BY {order}
        LIMIT %(title_limit)s
        """,
        params,
    ).fetchall()
    # 有中文译文的英文文章取译文的第一块。
    return [(row["id"], row["first_ord"]) for row in rows]


def titled(conn, query: Query, scope: Scope, limit: int = 50) -> list[dict]:
    """标题里写齐了问的这几个词的文章，新的在前。英文文章的中文标题也算。"""
    params: dict = {"titled_limit": limit}
    words = replace(query, terms=[term for term in _wanted(query).terms if term.kind != "company"])
    tsq = _group_tsquery(words, params, only_selective=False, operator="&&", prefix="titled")
    where, scope_params = scope_clause(scope)
    params.update(scope_params)
    conditions = [where]
    for index, company_id in enumerate(dict.fromkeys(int(company["id"]) for company in query.companies)):
        params[f"titled_company_{index}"] = company_id
        conditions.append(
            "a.id IN (SELECT tm.article_id FROM article_mentions tm"
            f" WHERE tm.company_id = %(titled_company_{index})s AND tm.depth = 'title')")
    if tsq:
        conditions.append(
            f"a.id IN (SELECT tw.id FROM articles tw WHERE tw.title_tsv @@ {tsq}"
            f" UNION ALL SELECT tt.article_id FROM article_translations tt WHERE tt.title_tsv @@ {tsq})")
    if len(conditions) == 1:
        return []
    return conn.execute(
        f"""
        SELECT a.id, a.source_id, a.title, a.published_at, pg_column_size(a.body_text) AS size,
               coalesce(zh.title_zh, '') AS title_zh
        FROM articles a
        LEFT JOIN article_translations zh ON zh.article_id = a.id AND zh.content_hash = a.content_hash
        WHERE {' AND '.join(conditions)}
        ORDER BY a.published_at DESC NULLS LAST, a.id DESC
        LIMIT %(titled_limit)s
        """,
        params,
    ).fetchall()


def _rows_for_keys(conn, keys: list[tuple[int, int]]) -> list[dict]:
    if not keys:
        return []
    return conn.execute(
        f"""
        SELECT {_SELECT_COLUMNS}
        FROM unnest(%s::bigint[], %s::int[]) AS k(article_id, ord)
        JOIN article_chunks c ON c.article_id = k.article_id AND c.ord = k.ord
        JOIN articles a ON a.id = c.article_id
        WHERE {current_chunk_sql()}
        """,
        ([key[0] for key in keys], [key[1] for key in keys]),
    ).fetchall()


def _company_rows(conn, company: dict, scope: Scope, per_year: int):
    """只问公司时的召回：这家公司真正被谈到的段落，按年份分层，深入提及优先。

    先只看深入提及（标题、全文、单节）的文章；不够一百块再把一带而过的也算上。
    段落里有没有这家公司走全文索引预筛，打分时再用别名逐字核对。
    """
    forms = [text for text, _ in iter_alias_specs(company)]
    params: dict = {}
    tsq = _form_tsquery_sql(_usable_forms(conn, forms), params, "co")
    if not tsq:
        return []
    # 问题里的公司是召回目标，页面显式选择的公司仍是边界，两者取交集。
    where, scope_params = scope_clause(scope)
    params.update(scope_params)
    params.update({"company": int(company["id"]), "per_year": per_year})
    found: list[dict] = []
    for depth_filter in ("AND m.depth <> 'passing'", ""):
        found = conn.execute(
            f"""
            SELECT * FROM (
              SELECT {_SELECT_COLUMNS}, m.depth,
                     row_number() OVER (
                       PARTITION BY date_part('year', a.published_at AT TIME ZONE 'Asia/Shanghai')
                       ORDER BY (m.depth = 'passing'), m.hit_count DESC, a.published_at DESC, c.ord
                     ) AS rn
              FROM article_mentions m
              JOIN articles a ON a.id = m.article_id
              JOIN article_chunks c ON c.article_id = a.id
              WHERE m.company_id = %(company)s {depth_filter} AND {where}
                AND {current_chunk_sql()} AND c.search_tsv @@ {tsq}
            ) ranked
            WHERE rn <= %(per_year)s
            """,
            params,
        ).fetchall()
        if len(found) >= 100:
            break
    return found


def _leading_rows(conn, scope: Scope, limit: int):
    """从最近的文章取首段、结尾及首个图片文字块；每路按 (article_id, ord) 主键定位。"""
    where, params = scope_clause(scope)
    params.update(lead_limit=limit, zh_first=TRANSLATION_ORD_BASE, ocr_first=OCR_ORD_BASE)
    # 各语言的最后一块按该篇主键倒序取一条，避免为了找文末扫描全范围内所有长文。
    return conn.execute(
        f"""
        SELECT {_SELECT_COLUMNS}, pick.weight AS overview_weight
        FROM (
            SELECT a.id, a.title, a.published_at, a.source_id, a.content_hash
            FROM articles a
            WHERE {where} AND EXISTS (SELECT 1 FROM article_chunks c WHERE c.article_id=a.id AND {current_chunk_sql()})
            ORDER BY a.published_at DESC NULLS LAST, a.id DESC LIMIT %(lead_limit)s
        ) a
        CROSS JOIN LATERAL (
            SELECT ord, max(weight) AS weight
            FROM (
                VALUES (0, 1.0), (1, 0.5), (%(zh_first)s::int, 1.0),
                       (%(zh_first)s::int + 1, 0.5), (%(ocr_first)s::int, 1.0),
                       ((SELECT z.ord FROM article_chunks z WHERE z.article_id=a.id AND z.ord < %(zh_first)s
                           ORDER BY z.ord DESC LIMIT 1), 0.9),
                       ((SELECT z.ord FROM article_chunks z WHERE z.article_id=a.id
                           AND z.ord >= %(zh_first)s AND z.ord < %(ocr_first)s ORDER BY z.ord DESC LIMIT 1), 0.9)
            ) positions(ord, weight)
            WHERE ord IS NOT NULL GROUP BY ord
        ) pick
        JOIN article_chunks c ON c.article_id=a.id AND c.ord=pick.ord
        WHERE {current_chunk_sql()}
        ORDER BY a.published_at DESC NULLS LAST, a.id DESC, c.ord
        LIMIT %(lead_limit)s
        """,
        params,
    ).fetchall()


def _article_rows(conn, scope: Scope):
    """只问这一篇：按原文顺序整篇给。英文文章有译文时给译文。"""
    where, params = scope_clause(scope)
    rows = conn.execute(
        f"""
        SELECT {_SELECT_COLUMNS}
        FROM article_chunks c
        JOIN articles a ON a.id = c.article_id
        WHERE {where} AND {current_chunk_sql()}
        ORDER BY c.ord
        """,
        params,
    ).fetchall()
    return _prefer_translation(list(rows))


def _candidates(conn, query: Query, scope: Scope, limit: int = CANDIDATES, *, enough: int | None = None) -> list[dict]:
    """几路召回合并。enough：前两路已经召回这么多块时，不再用「任一少见词」撒网。"""
    found: dict[tuple[int, int], dict] = {}
    keys: list[tuple[int, int]] = []
    seen: set[tuple[int, int]] = set()

    def add_keys(items):
        for key in items:
            if key not in seen:
                seen.add(key)
                keys.append(key)

    def add_rows(rows):
        for row in rows:
            key = (row["article_id"], row["ord"])
            if key not in found:
                found[key] = dict(row)
                seen.add(key)

    only_companies = not query.content_terms
    query = _wanted(query)
    groups = {t.group for t in query.terms if t.group >= 0}
    word_terms = query.content_terms
    company_ids = [t.company_id for t in query.terms if t.kind == "company" and t.company_id is not None]
    if scope.company_id is not None and scope.company_id not in company_ids:
        company_ids.append(scope.company_id)
    enough = enough if enough is not None else limit

    if query.terms:
        # 1) 全部词组都命中：最相关的一批，单独保证进候选。
        if len(groups) >= 2:
            params: dict = {}
            tsq = _group_tsquery(query, params, only_selective=False, operator="&&", prefix="and")
            if tsq:
                add_keys(_fts_keys(conn, scope, tsq, params, limit))
        # 2) 问到了公司又有别的词：只在提到这家公司的文章里找含这些词的段落。
        if company_ids and word_terms:
            params = {}
            forms = [form for term in word_terms for form in term.forms]
            tsq = _form_tsquery_sql(forms, params, "cw")
            if tsq:
                add_keys(_fts_keys(conn, scope, tsq, params, limit, company_ids=company_ids))
        # 3) 任一少见词命中。很常见的词不在这里召回，只参与打分。前两路已经够多就不再撒网。
        # 3) 标题命中的文章：段落里不一定再写一遍，按文章取第一块。
        add_keys(_title_keys(conn, query, scope, min(limit, 300)))
        # 4) 任一少见词命中。很常见的词不在这里召回，只参与打分。前几路已经够多就不再撒网。
        if len(keys) < enough:
            params = {}
            tsq = _group_tsquery(query, params, only_selective=True, operator="||", prefix="or")
            if not tsq and len(keys) < 200:
                # 全是常见词、全部命中的又不多：退回用最少见的那个词，至少能召回。
                rare = sorted(query.terms, key=lambda t: t.df)[:1]
                forms = [form for term in rare for form in term.forms]
                tsq = _form_tsquery_sql(forms, params, "rare")
            if tsq:
                add_keys(_fts_keys(conn, scope, tsq, params, limit))
        add_rows(_rows_for_keys(conn, keys))
    if only_companies:
        companies = [t for t in query.terms if t.kind == "company"]
        targets = [{"id": t.company_id, **_company_lookup(query, t.company_id)} for t in companies]
        if scope.company_id is not None and all(t["id"] != scope.company_id for t in targets):
            row = conn.execute(
                "SELECT id, ticker, name_zh, name_en, market, aliases, alias_rules FROM companies WHERE id = %s",
                (scope.company_id,),
            ).fetchone()
            if row:
                targets.append(dict(row))
        for company in targets[:3]:
            add_rows(_company_rows(conn, company, scope, per_year=60))
        if targets:
            title_query = replace(query, terms=[t for t in query.terms if t.kind == "company"])
            title_keys = [key for key in _title_keys(conn, title_query, scope, 200) if key not in seen]
            add_rows(_rows_for_keys(conn, title_keys))
        if not targets:
            add_rows(_leading_rows(conn, scope, 600))
    return _prefer_translation(list(found.values()), _phrases(query))


# 公司财报这一边只取文章四分之一的候选、一半的近邻：它最多占结果的一半，多取的只是白打分。检索页一次取 2,000 块，
# 四分之一还是太多，所以每一路另有上限；已经有 FILED_ENOUGH 块就不再用「任一少见词」撒网，捞上来的多是别家财报里
# 顺带提了一句的。
FILED_CANDIDATES = 4
FILED_NEIGHBOURS = 2
FILED_MOST = 240
# 没点公司、没问哪一年时，只在这么多天以内的财报里找：一家最近的年报一定在里面。
FILED_LATELY = timedelta(days=400)
FILED_ENOUGH = 150


def _apart(scope: Scope, official: frozenset[str]) -> list[Scope]:
    """范围里既有作者的文章又有公司财报时，拆成（文章, 财报）两份各找各的；只有一种、或者只在一篇里找时原样。"""
    filed = [source_id for source_id in scope.source_ids if source_id in official]
    if not filed or len(filed) == len(scope.source_ids) or scope.article_id is not None:
        return [scope]
    written = [source_id for source_id in scope.source_ids if source_id not in official]
    return [replace(scope, source_ids=written), replace(scope, source_ids=filed)]


def _filed_lately(conn, query: Query, scope: Scope, parts: list[Scope]) -> list[Scope]:
    """没点公司、没问哪一年、也不是问来龙去脉的，财报只找近一年多的：一家收了五年年报，同一节年年写得差不多，老的
    占了名额，别家就进不来；按意思找还要把每一段的距离算一遍，段数多一倍就慢一倍。

    招股书、逐字稿、公告不受影响：招股书一家就一份。离哪天算起：库里最新的一份财报，不看今天几号。
    parts 是 _apart 拆出来的，第一份是文章，不动。
    """
    if len(parts) < 2 or query.years or query.timeline or query.that_time or scope.date_from or scope.date_to:
        return parts
    if query.companies or scope.company_id is not None:
        return parts
    found = conn.execute(
        "SELECT a.source_id, max(a.published_at) AS at FROM articles a JOIN sources s ON s.id = a.source_id"
        " WHERE s.kind = 'filing' AND a.source_id = ANY(%s) GROUP BY a.source_id", (parts[1].source_ids,),
    ).fetchone()
    if found is None or found["at"] is None:
        return parts
    since = {"filings": found["source_id"], "filed_from": found["at"] - FILED_LATELY}
    return [parts[0], *(LatelyFiled(**vars(part), **since) for part in parts[1:])]


def _candidates_apart(conn, query: Query, scope: Scope, official: frozenset[str], *, limit: int, enough: int):
    """文章和财报分开召回，谁也不占谁的名额。一起找时，问「腾讯2026年第三季度收入和利润是多少」，财报段段写着这几个词，
    原来交给模型的 80 段文章里有 43 段连候选都进不去。"""
    written, *filed = _filed_lately(conn, query, scope, _apart(scope, official))
    beyond = [
        beside(conn, lambda other, part=part: _candidates(
            other, _inside(query), part, limit=min(limit // FILED_CANDIDATES, FILED_MOST),
            enough=min(enough // FILED_CANDIDATES, FILED_ENOUGH)))
        for part in filed
    ]
    rows = _candidates(conn, query, written, limit=limit, enough=enough)
    for found in beyond:
        rows += found()
    return rows


def _outside(query: Query, term: Term) -> bool:
    """「财报」「年报」是别人的叫法，财报正文里不写。点名要的那种文件（「招股书」「投资者问答」）也是。"""
    return term.kind == "word" and (
        any(word in term.text for word in OUTSIDE_WORDS)
        or query.papers is not None and term.text.casefold() in query.papers.name.casefold())


def _names_a_part(query: Query) -> bool:
    """有没有能在财报里找的词。「阿里巴巴财报 云」没有：单个字搜不了。"""
    return any(term.kind in ("word", "phrase") and not _outside(query, term) for term in query.terms)


def _inside(query: Query) -> Query:
    """在财报里找时的检索词。要求写到「财报」，一段都算不上写全。只剩这种词的照原样。"""
    if not _names_a_part(query):
        return query
    return replace(query, terms=[term for term in query.terms if not _outside(query, term)])


def uncollected(conn, query: Query, official: frozenset[str]) -> str:
    """要的是财报、库里又没有的那一家：「申洲国际年报 毛利率」公司表里没有它，「工商银行年报 净息差」没收它的财报。

    不是这样问的，是空的。
    """
    if not official or query.authors or query.author_intent:
        return ""
    if not query.companies:
        return whose(
            query.raw, [term.text for term in query.terms if term.kind == "word" and not _outside(query, term)])
    if not mentioned(query.raw):
        return ""
    # 财报只挂在发它的那一家下面。
    held = conn.execute(
        "SELECT EXISTS (SELECT 1 FROM article_mentions m JOIN articles a ON a.id = m.article_id"
        " WHERE m.company_id = ANY(%s) AND a.source_id = ANY(%s)) AS held",
        ([int(company["id"]) for company in query.companies], sorted(official)),
    ).fetchone()["held"]
    return "" if held else query.companies[0]["name_zh"]


# 搜的就是财报（「拼多多 财报」）：最前面列这么多份，正好一年的。
FILINGS_FIRST = 4
# 点名要看招股书、投资者问答、逐字稿的：最前面摆这么多份；还问了里面哪一块的，一共往前翻这么多份找（宁德时代一年有二十来
# 份投资者问答，一份三五段）。从头摆的，这么多字以内的招呼不算开头。
PAPERS_FIRST, PAPERS_READ, GREETING = 3, 40, 100
# 问一个地方怎么样的（「耐克财报 中国」），讲它的那一句到这个分，就不拿按地区分收入的表来换；后一个是整节讲的就是它的。
SAID, SAID_THERE = 1.5, 1.35


def asked_filings(
    conn, query: Query, scope: Scope, official: frozenset[str], company_rows: list[dict], *,
    papers: Collection[str] = (),
) -> tuple[Asked | None, list[dict]]:
    """问的是哪几份财报：（怎么问的, 这几篇，新的在前）。没点公司、没提到财报、问作者怎么看的，是 (None, [])。
    papers：财报以外的哪几样文件（filings.series 的后一项）也要；没写要哪几样的，财报里还没有的那一季，公司自己登的公告
    也算（up_to_now）。点名要看招股书这些的（query.papers），就是那几份。"""
    if query.papers:
        return query.papers.asked, query.papers.articles
    ids, within = _whose(query, scope, official)
    said = _said(query, company_rows)
    found = asked(said, _today()) if ids and not query.author_intent else None
    if found is None:
        return None, []
    held = _filings_of(conn, ids, within, papers=papers or (UPDATE,))
    fit = [article for article in held if found.fits(article["title"])]
    return found, fit if papers else up_to_now(fit, said, found)


_RETAIL = frozenset(("流水", "零售流水", "零售额"))


def _that_time(
    conn, query: Query, scope: Scope, official: frozenset[str], company_rows: list[dict],
) -> Window | None:
    """问的是公司哪一期的数、哪一份财报：写那一期的文章是什么时候登的（filings.that_time）。没问这个的是 None。"""
    ids = [int(company["id"]) for company in query.companies] or ([scope.company_id] if scope.company_id else [])
    if not ids or query.author_intent:
        return None
    said = _said(query, company_rows)
    found = asked(said, _today()) or (asked(f"{said} 财报", _today()) if plain.asks_a_number(said) else None)
    if found is None or not found.timely:
        return None
    filed: dict[int, list[tuple[str, date]]] = {number: [] for number in ids}
    for row in conn.execute(
        """
        SELECT m.company_id, a.title, a.raw_meta->>'period_end' AS ended
        FROM articles a JOIN article_mentions m ON m.article_id = a.id AND m.company_id = ANY(%s)
        WHERE a.source_id = ANY(%s) AND a.raw_meta->>'period_end' IS NOT NULL
        ORDER BY a.raw_meta->>'period_end' DESC, a.id DESC
        """,
        (ids, sorted(official)),
    ):
        filed[row["company_id"]].append((row["title"], date.fromisoformat(row["ended"])))
    each = [one for held in filed.values() if (one := window(found, held, _today()))]
    return reduce(Window.joined, each) if each else None


def _whose(query: Query, scope: Scope, official: frozenset[str]) -> tuple[list[int], Scope]:
    """问的是哪几家公司，在公司自己的哪些文件里找。没点公司、点了作者、只在一篇里找的，是空的。"""
    ids = [int(company["id"]) for company in query.companies] or ([scope.company_id] if scope.company_id else [])
    within = sorted(official.intersection(scope.source_ids))
    if not within or query.authors or scope.article_id or scope.tree_id:
        ids = []
    return ids, replace(scope, source_ids=within)


def _said(query: Query, company_rows: list[dict], of: Collection[int] | None = None) -> str:
    """公司名（of：只有这几家的）换成空格的问题，「赚了多少钱」换成「利润」。「怎么赚钱」「哪块业务最赚钱」问的是生意，换了
    就成了要看这一期赚了多少，不换。"""
    said = _unnamed(query.raw, company_rows, of)
    if business.asked(said) or mix.mentioned(said):
        return said
    return _unnamed(plain.reported(query.raw), company_rows, of)


def _today() -> date:
    return datetime.now(ZoneInfo("Asia/Shanghai")).date()


# 管理层当面答的几种。点名要的那一种这家公司没有，看另外两种。
ANSWERED = (CALL, RELATIONS, TALK)
_PROGRESS = timedelta(days=550)  # 没点名要看问答的，只摆这么久以内答的


def _papers_wanted(
    conn, query: Query, scope: Scope, official: frozenset[str], company_rows: list[dict],
) -> Papers | None:
    """点名要看财报以外的哪一种文件：是这家公司的哪几份。没点名的、这家公司没有的是 None，照旧。

    文件里不写自己叫什么，照字面找，「美团招股书」先出来的五段都是作者在讲别家的招股书（12-25 在线上看到的）。写了
    哪一年的只要那一年的，招股书只有一份，不看年份。问答的标题上没有哪一季，写了「三季度」也照列。
    「高通电话会 苹果」问的是高通怎么说苹果：写在后面的那家不找它的文件，它的名字是问里面哪一块。
    """
    ids, within = _whose(query, scope, official)
    found = paper(_said(query, company_rows), _today()) if ids else None
    if found is None:
        return None
    before = cached_matcher("aho", company_rows).spans(query.raw.partition(found.name)[0])
    if whose := {company_id for _start, _end, company_id in before}.intersection(ids):
        ids, found = sorted(whose), paper(_said(query, company_rows, whose), _today())
    kinds = (found.kind, *(kind for kind in ANSWERED if found.kind in ANSWERED and kind != found.kind))
    held: dict[str, list[dict]] = defaultdict(list)
    for article in _filings_of(conn, ids, within, papers=kinds):
        held[series(article["title"])[1]].append(article)
    own = next((held[kind] for kind in kinds if held[kind]), [])
    if found.kind != PROSPECTUS and found.asked.years:
        own = [article for article in own if found.asked.years.intersection(title_parts(article["title"])[1])]
    month = f"年{found.asked.month}月" if found.asked.month else ""
    exact = [article for article in own if found.asked.fits(article["title"]) and month in article["title"]]
    return Papers(found.name, found.asked, exact or own) if own else None


def _unnamed(text: str, company_rows: list[dict], of: Collection[int] | None = None) -> str:
    """公司名（of：只有这几家的）换成一样长的空格。又写了它的产品（「腾讯财报 视频号」「苹果年报 iPhone」），产品留着：
    问的是它。"""
    rows = {int(row["id"]): row for row in company_rows}
    spans = [
        (start, end, company_id, _product(text[start:end], rows[company_id]))
        for start, end, company_id in cached_matcher("aho", company_rows).spans(text)
        if of is None or company_id in of
    ]
    called = {company_id for _start, _end, company_id, product in spans if not product}
    for start, end, company_id, product in spans:
        if not (product and company_id in called):
            text = text[:start] + " " * (end - start) + text[end:]
    return text


def _product(said: str, company: dict) -> bool:
    """这个别名是它的产品，不是公司的另一个叫法、股票代码。"""
    said = said.casefold()
    names = [(company[key] or "").casefold() for key in ("name_zh", "name_en")]
    written = next((alias for alias in company["aliases"] or [] if alias.casefold() == said), said)
    return not written.isupper() and not any(name and (said in name or name in said) for name in names)


def _filings_of(conn, company_ids: list[int], scope: Scope, *, papers: Collection[str] = ()) -> list[dict]:
    """这几家公司的财报，新的在前；A 股常在同一天发年报和一季报，一季报在前。papers 见 asked_filings。"""
    where, params = scope_clause(scope)
    rows = conn.execute(
        f"""
        SELECT a.id, a.title, a.published_at FROM articles a
        WHERE {where} AND EXISTS (
          SELECT 1 FROM article_mentions m WHERE m.article_id = a.id AND m.company_id = ANY(%(filed_by)s)
        )
        ORDER BY a.published_at::date DESC, a.raw_meta->>'period_end' DESC NULLS FIRST, a.published_at DESC, a.id DESC
        """,
        {**params, "filed_by": company_ids},
    )
    return [row for row in rows if (series(row["title"]) or ("", ""))[1] in {"", *papers}]


def _chunks_of(conn, articles: Iterable[dict]) -> dict[int, list[dict]]:
    """这几篇的各段，按先后：{文章: 各段}，先后照 articles。"""
    chunks: dict[int, list[dict]] = {article["id"]: [] for article in articles}
    for row in conn.execute(
        f"""
        SELECT {_SELECT_COLUMNS}
        FROM article_chunks c
        JOIN articles a ON a.id = c.article_id
        WHERE c.article_id = ANY(%s) AND {current_chunk_sql()}
        ORDER BY c.ord
        """,
        (list(chunks),),
    ):
        chunks[row["article_id"]].append(row)
    return chunks


# 一份财报里公司自己讲的：（它的各段, 问的几样各讲在哪）。
CompanyTold = tuple[list[dict], list[business.Said]]
# 一年一个样的，上市那年怎么说的不摆：小鹏2021年「几乎所有产品均在中国销售」，美团2018年的新业务是打车和单车。
_FADES = re.compile("价格|自动驾驶|智驾|智能驾驶|海外|国际|出海|新业务|(?<![a-z])ai(?![a-z])|人工智能|大模型", re.I)
# 财报以外，公司还在哪里讲它的生意。投资者问答是一问一答，照规则挑不出哪一句是在讲生意，不算。
TOLD_IN = (ANNUAL, PROSPECTUS)
# 模型挑好存着的原话（filings.in_their_words、on_subjects）还摘自哪几种。
QUOTED_FROM = (*TOLD_IN, RELATIONS, CALL, TALK)


@dataclass(frozen=True)
class _BusinessAsked:
    """问公司自己在财报里怎么讲生意的：问了哪几样，还问了什么（things，一样几种叫法），看它的哪几份文件（新的在前）。"""

    found: Asked
    articles: list[dict]
    companies: Sequence[dict]
    subjects: Sequence[Subject]
    things: Sequence[Sequence[str]]


def _asks_business(
    conn, query: Query, scope: Scope, official: frozenset[str], company_rows: list[dict],
) -> _BusinessAsked | None:
    """问的是不是怎么赚钱、对手是谁、凭什么赢、往哪走、有什么风险（filings.business）。没问这些、没提财报的是 None。"""
    said = _unnamed(query.raw, company_rows)
    subjects = business.asked(said)
    if not subjects or plain.asks_a_number(rest := _besides(said, subjects)):
        return None
    found, articles = asked_filings(conn, query, scope, official, company_rows, papers=QUOTED_FROM)
    if found is None or found.around:
        return None
    return _BusinessAsked(
        found, articles, _whom(query, scope, company_rows), subjects,
        [forms for _weight, forms in _part(query, _in_both(rest, found.part))])


def _whom(query: Query, scope: Scope, company_rows: list[dict]) -> Sequence[dict]:
    """问的是哪几家：写出来的几家；没写的，是正看着的那一家（公司页上的搜索）。"""
    return query.companies or [row for row in company_rows if int(row["id"]) == scope.company_id]


def told_by_company(
    conn, query: Query, scope: Scope, official: frozenset[str], company_rows: list[dict],
) -> list[CompanyTold]:
    """问的是怎么赚钱、对手是谁这些的：公司在财报、年报、招股书里自己讲的，照规则找，一份一项。没问这些的、哪一份都没讲的
    是空的。

    照字面找，找到的是报表里沾边的一行。
    """
    asks = _asks_business(conn, query, scope, official, company_rows)
    if asks is None:
        return []
    found, articles = asks.found, asks.articles
    if found.dated or found.several:
        reports = found.reading([article for article in articles if not series(article["title"])[1]], FILINGS_FIRST)
    else:
        reports = _annual_too(articles)
    return _tell(conn, articles, reports, asks.companies, asks.subjects, asks.things, several=found.several)


def picked_by_company(
    conn, query: Query, scope: Scope, official: frozenset[str], company_rows: list[dict],
) -> list[Fragment]:
    """同 told_by_company，给的是模型通读财报、替这几样挑好存着的原话（filings.on_subjects）：一份文件一段，英文的配着
    中文。没挑过的公司、问的几样在点名的那几份里没挑全的，没有它的，照规则找；要好几年的，哪家的都没有。
    """
    asks = _asks_business(conn, query, scope, official, company_rows)
    if asks is None or asks.found.several:
        return []
    named, wanted = {article["id"] for article in asks.articles}, {subject.name for subject in asks.subjects}
    words: list[dict] = []
    for company in asks.companies:
        own = [one for one in _picked(conn, company, asks.subjects, asks.things) or () if one["article_id"] in named]
        words += own if {one["name"] for one in own} == wanted else ()
    return _quoted(conn, words, asks.articles)


def told_of(
    conn, companies: Sequence[dict], subjects: Sequence[Subject], scope: Scope, official: frozenset[str],
    things: Sequence[Sequence[str]] = (), papers: Collection[str] = TOLD_IN,
) -> list[CompanyTold]:
    """这几家公司在财报和 papers 这几样文件里自己讲这几样的，一份一项。things 是还问了的几样东西，没提到它们的不要。"""
    articles = _papers_of(conn, companies, scope, official, papers) if subjects else []
    return _tell(conn, articles, _annual_too(articles), companies, subjects, things, strictly=True) if articles else []


def picked_of(
    conn, company: dict, subjects: Sequence[Subject], scope: Scope, official: frozenset[str], *, parts: bool = False,
) -> tuple[list[Fragment], Sequence[Subject]]:
    """同 told_of，给的是模型挑好存着的原话（filings.on_subjects），一份文件一段；再给还值得照规则找的几样。
    parts：几块大的业务各是门什么生意的，也要。

    没挑过的公司，几样都照规则找。通读过、没有像样的那几样不用再找：找到的多半是口号，「风险」是哪家都会写的几条。
    """
    names = {subject.name for subject in subjects} | ({on_subjects.PARTS} if parts else set())
    words = on_subjects.of(conn, int(company["id"]), names)
    if words is None:
        return [], subjects
    answered = {one["name"] for one in words}
    return (_quoted(conn, words, _papers_of(conn, [company], scope, official, QUOTED_FROM)) if words else [],
            [subject for subject in subjects if subject.name in answered])


def _papers_of(
    conn, companies: Sequence[dict], scope: Scope, official: frozenset[str], papers: Collection[str] = (),
) -> list[dict]:
    """这几家公司的财报和 papers 这几样文件，新的在前。"""
    within = sorted(official.intersection(scope.source_ids))
    if not companies or not within or scope.article_id or scope.tree_id:
        return []
    ids = [int(company["id"]) for company in companies]
    return _filings_of(conn, ids, replace(scope, source_ids=within), papers=papers)


def in_its_words(conn, query: Query, scope: Scope, official: frozenset[str]) -> list[Fragment] | None:
    """公司自己的那一两段：问的是它登过的一件事（「沃尔玛新 CEO 是谁」），给那份公告（_announced）；
    别的照 _on_its_business。"""
    return _announced(conn, query, scope, official) or _on_its_business(conn, query, scope, official)


def _announced(conn, query: Query, scope: Scope, official: frozenset[str]) -> list[Fragment]:
    """问公司登过的一件事的，写着它的那份公告，从说这件事的那一句摆起，最多一段。怎么认见 filings/announced.py。

    写了两家的（「英伟达入股英特尔」），两家的公告都看，标题里得写着另一家，先问到的一家在前。
    """
    if query.authors or query.author_intent or query.papers or query.that_time:
        return []
    company_rows = load_company_rows(conn)
    if not (query.companies or products.named(query.raw)):
        # 「英伟达CEO辞职」读成了黄仁勋（people.RUN_BY），「库克什么时候退休」没写公司：照原话，补上公司名再读一遍。
        said = query.sentence or query.raw
        of = next((company for who, company in announced.OF.items() if who in said), "")
        query = analyze(conn, f"{of} {said}".strip(), (), company_rows=company_rows, literal=True)
    asks = _whose_part(query, company_rows)
    if not 1 <= len(asks) <= 2:
        return []
    for ask in asks:
        company = ask.companies[0]
        one = replace(query, companies=[company] if len(asks) == 1 else query.companies)
        said = _unnamed(query.raw, company_rows, {int(company["id"])})
        part = next(iter(_by_product(ask, company_rows)), "") if len(asks) == 1 else ""
        papers = [paper for paper in _papers_of(conn, [company], scope, official, (UPDATE,))
                  if series(paper["title"])[1] == UPDATE]
        if not papers:
            continue
        leads = {row["id"]: row["lead"] for row in conn.execute(
            "SELECT id, raw_meta->>'lead' AS lead FROM articles WHERE id = ANY(%s)", ([one["id"] for one in papers],))}
        papers = [{**paper, "lead": leads.get(paper["id"])} for paper in papers]
        called = [forms for *_place, forms in [*products.named(said), *brands.named(said)]]
        groups = [[*forms, *(name for names in called if forms[0] in names for name in names)]
                  for _weight, forms in _part(one, said)]
        if not (found := announced.find(said, groups, papers, part=part)):
            continue
        rows = _chunks_of(conn, [{"id": found.id}])[found.id]
        rows = [row for row in rows if row["lang"] == "zh"] or rows
        at, near = announced.sentence(rows, found)
        if near:
            return [_ahead([rows[at]], near=near, score=TOLD, leads=found.leads)]
    return []


def _on_its_business(
    conn, query: Query, scope: Scope, official: frozenset[str], *, again: bool = True,
) -> list[Fragment] | None:
    """没提「财报」，问一家公司怎么赚钱、对手是谁、凭什么赢、往哪走、有什么风险的（「茅台的护城河」）：它自己讲这个的那几句，
    一份文件拼成一段。问怎么赚钱的，后面再给一段它按业务分的收入那几行；问收入构成的，只给那几行。

    模型通读过它的财报、挑好存着的先用（filings.on_subjects），这几样都没有像样的就不摆，是 None：照规则找到的多半是口号
    （茅台的「战略」：「围绕世界级白酒领军企业的战略定位」）。还没挑过的，照规则找。

    两三家拿来比的（_side_by_side），问一家能不能追上另一家的（_race），一家给一段，照问的先后；只有几家都没有像样的才是
    None。写的是一家公司的产品（「山姆为什么赚钱」），给它讲这样东西的那一段（_whose_part）。光写着公司名、产品名的，问两家
    有什么区别的（_in_general），给它讲怎么赚钱的那一处：读者头一样想知道的是它做什么生意。产品没有这样一处的，给专讲它的
    那一节。

    没问这些、点了作者、还问了别的又没讲到的、只有空话的，是空的。写的是英文、没配中文的不给，一大段英文夹在中文里
    读不下去。不进排序，摆在哪由搜索页定。

    写成一句话问一块业务的（「迪士尼为什么要造这么多邮轮」），照原话找不到、找到的只是顺带写到它（passing），就照「迪士尼
    邮轮」再找一遍（again）。还是没有、问的是一个数的（「小米 毛利率」），给最近的财报里报它的那一处（_the_number）。
    """
    if query.authors or query.author_intent or not (query.companies or products.named(query.raw)):
        return []
    company_rows = load_company_rows(conn)
    asks, general = _whose_part(query, company_rows), _in_general(query.raw, company_rows)
    if raced := _race(query.raw, company_rows) if len(asks) == 2 else []:
        each = [(_on_its_business(conn, analyze(conn, ask, (), company_rows=company_rows), scope, official, again=False)
                 for ask in tries) for tries in raced]
        return [own[0] for tries in each if (own := next(filter(None, tries), None))]
    if len(asks) != 1:
        rest = _unnamed(query.raw, company_rows)
        subjects = business.asked(rest)
        compared = len(asks) <= OFFICIAL_ON_A_PAGE and _side_by_side(query.raw, subjects, company_rows)
        if len(asks) == 2 and not subjects and not _COMPARES.search(rest) and (
                general or not compared or _BETWEEN.search(rest)):
            both = [one.companies[0] for one in asks]
            if told := _of_each_other(
                    conn, both, company_rows, scope, official, bare=general, deal=sentence.on_a_deal(rest)):
                return told
        if not compared:
            return []
        if not (subjects or general):  # 「英伟达 台积电 CoWoS」去掉台积电的，英伟达那边什么也没问
            asks = [one for one in asks if not _in_general(one.raw, company_rows)]
        each = [_on_its_business(conn, one, scope, official) for one in asks]
        return None if each and all(own is None for own in each) else [own[0] for own in each if own]
    query = asks[0]
    said = _unnamed(query.raw, company_rows)
    own = _one_answers(conn, query, said, scope, official, general=general, product=_by_product(query, company_rows))
    # 「Meta 除了广告还有什么收入」要的是一块一块的，报总收入的那一句答不上。
    number = again and plain.asks_a_number(said) and not sentence.asks_price(said) and not (
        mix.mentioned(said) and not mix.besides(said).strip())
    if number and own == [] and (query.that_time or query.number):
        # 说了是哪一期的、问多少的，要的就是那个数，先找它：「微软上一季云增长多少」，讲云怎么赚钱的那一处答不上。
        own = [replace(one, leads=not one.loosely and not _in_america(one, query.raw))
               for one in _the_number(conn, query, said, scope, official, company_rows)]
    if again and (own == [] or own and own[0].passing):
        for things in _things_in(conn, query, said, company_rows):
            shortly = analyze(conn, f"{query.companies[0]['name_zh']} {things}", (), company_rows=company_rows)
            found = [one for one in _on_its_business(conn, shortly, scope, official, again=False) or ()
                     if business.answers(said, things, _first_shown(one))]
            if not found and sentence.on_a_deal(said.replace(things, " ")):
                # 「英伟达投资OpenAI」：专讲 OpenAI 的那一处说的是它买多少算力，写着入股的是讲对外投资的那一处。
                found = _kept_about(conn, query.companies[0], named([(1.0, [things])], things), things,
                                    _papers_of(conn, query.companies, scope, official, QUOTED_FROM), deals=True)
            if found and not found[0].passing:
                return found
            own = own or found
    if number and own == []:
        own = _the_number(conn, query, said, scope, official, company_rows)
    if again and own == [] and (fee := business.fee(said)):  # 「美团抽成多少」没报这个数，说了是谁付、按什么付
        own = _kept_about(conn, query.companies[0], named([(1.0, [fee])], fee), said,
                          _papers_of(conn, query.companies, scope, official, QUOTED_FROM))
    # 公司没报这个数的（「李宁服装利润」），它的文件往后放，作者写的在前。还问了为什么、说明什么的不算：答案不是一个数。
    return None if number and own == [] and not (asks_why(said) or _MEANS.search(said)) else own


_MEANS = re.compile("(?:说明|意味|代表|反映)[了着]?(?:什么|啥)")


def _in_america(one: Fragment, asked: str) -> bool:
    """那一处只讲问的这样产品在美国的生意（「Sam's Club U.S.」），问题（asked）没说美国：中文读者问「山姆一年赚多少」，
    多半想知道中国的山姆。"""
    names = [name for *_place, forms in products.named(asked) for name in forms]
    return "美国" not in asked and any(f"{name} U.S." in text for name in names for text in (one.heading, one.text))


def _first_shown(fragment: Fragment) -> str:
    """搜索页先摆出来的那几句，中文的。"""
    text = "".join(fragment.zh or fragment.quotes or ())
    return text or fragment.text[max(fragment.text.find(fragment.near), 0):][:readable.SHOWN]


def _things_in(conn, query: Query, said: str, company_rows: list[dict]) -> list[str]:
    """said 这句话里问的是这家公司的哪几样东西，写成关键词（sentence.things）。

    点名要看哪种文件的（「美团招股书里怎么讲支付」）不用：先摆的是那份文件。问一样东西为什么变少的（「会员为什么减少」）
    也不用：它是怎么回事说得再清楚，也没说为什么。只写了产品名的（「Temu 还能走多远」），那个名字算公司的叫法，不在 said
    里，没有别的可找时就找它。
    """
    if (query.papers or any(word in query.raw for word in OUTSIDE_WORDS)
            or asks_why(said) and movers.asked_way(said) < 0 and not sentence.asks_price(said)):
        return []
    company, matcher, cut = query.companies[0], cached_matcher("aho", company_rows), ""
    for start, end, *_whose in products.named(query.raw):  # 「腾讯视频怎么样」去掉公司名剩「视频」，会找到视频号
        cut = said if said[start:end].strip() not in ("", query.raw[start:end]) else cut
        said = said[:start] + query.raw[start:end] + said[end:]
    owned = [(start, end) for start, end, *_whose in products.named(said)]
    ours = [(start, end) for start, end in [*owned, *(
        (start, end) for start, end, _company in matcher.spans(said)
        if not any(at <= start and end <= to for at, to in owned))]
            if said[end:end + 1] not in query_words.SORTS or said[end:end + 2] == "业务"]  # 「淘宝店怎么起步」问的是店
    subject = [found.span() for one in business.asked(said) if one != EARNING for found in one.asked.finditer(said)]
    names = [one["name"].partition("：")[2]
             for one in on_subjects.of(conn, int(company["id"]), {on_subjects.PARTS}) or ()]
    pieces, called = _segment(conn, said), _by_product(query, company_rows)
    outside = [span[:2] for span in brands.named(said)]
    if found := sentence.things(said, pieces, names, ours, subject, outside, product=bool(called)):
        # 「阿里云的竞争对手」：公司讲对手的那一处写的是「云计算」。
        return found + (sentence.things(cut, _segment(conn, cut), names, (), subject)[:1] if cut and subject else [])
    return called[:1] if sentence.asks(said, pieces) else []


def _by_product(query: Query, company_rows: list[dict]) -> list[str]:
    """问的这家公司写成了它的哪样产品（「视频号怎么赚钱」）：公司表里，产品名登记成了公司的别名。"""
    company = query.companies[0]
    return [query.raw[start:end] for start, end, number in cached_matcher("aho", company_rows).spans(query.raw)
            if number == company["id"] and _product(query.raw[start:end], company)]


def _one_answers(
    conn, query: Query, said: str, scope: Scope, official: frozenset[str], *, general: bool,
    product: Sequence[str] = (),
) -> list[Fragment] | None:
    """只问一家公司的（in_its_words）。said 是去掉公司名以后问的那几个字，和问题一样长；product 是这家公司写成了它的
    哪样产品（_by_product）。"""
    subjects = business.asked(said)
    if mix.mentioned(said) and not mix.besides(said).strip():
        return _money_from(conn, _papers_of(conn, query.companies, scope, official), asked=True)
    if plain.asks_a_number(rest := _besides(said, subjects)):
        # 问的是财报里报的一个数（「星巴克 员工」「摩根大通 净利息收入」）：挑好存着的原话里有专讲它的一处才摆。
        # 「Azure 增长」问的是增长，讲 Azure 按什么收钱的答不上。
        return _under_its_name(conn, query, rest, said, _papers_of(conn, query.companies, scope, official, QUOTED_FROM))
    if product and (general or subjects == (EARNING,) and not rest.strip()):
        # 「视频号怎么赚钱」：替它单挑过一处的（「业务：视频号、搜一搜」）用那一处，没有的照整家公司答。
        things = [forms for _weight, forms in _part(query, product[0])]
        part = [one for one in on_subjects.of_part(conn, int(query.companies[0]["id"]), things)
                if on_subjects.nearness(one["name"], things) == 0 and not business.on_change(one["zh"] or one["said"])]
        if own := _quoted(conn, part, _papers_of(conn, query.companies, scope, official, QUOTED_FROM))[:1]:
            return own
    if general:
        things = [[query.raw[start:end], *forms] for start, end, _owner, forms in products.named(query.raw)]
        words = [one for one in _picked(conn, query.companies[0], (EARNING,), things) or ()
                 if not in_their_words.moved(one["said"])]
        if (own := _how_it_earns(conn, query, words, scope, official, things, clear=True)[:1]) or not things:
            return own
    if not subjects:
        return _its_section(conn, query, said, scope, official, general=general)
    groups = _which_business(_part(query, rest))
    things = [forms for _weight, forms in groups]
    words = _picked(conn, query.companies[0], subjects, things)
    if subjects == (EARNING,):
        out = _how_it_earns(conn, query, words or (), scope, official, things)
    else:
        out = _quoted(conn, words, _papers_of(conn, query.companies, scope, official, QUOTED_FROM)) if words else []
        if not out and words != []:
            # 还没挑过的公司，「为什么赚钱」问了两样，钱怎么来的照样先看「公司自述」：开市客的年报是英文的，照规则一句都
            # 找不到。
            out = _how_it_earns(conn, query, (), scope, official, things) if EARNING in subjects else []
            others = [subject for subject in subjects if subject != EARNING]
            out += _told_in_chinese(conn, query, others, scope, official, things)
    if EARNING in subjects and not things:
        out += _money_from(conn, _papers_of(conn, query.companies, scope, official))
    if things and not out and subjects == (EARNING,) and not business.asks_a_fee(said):
        # 「阿里云怎么赚钱」没有一处说按什么收的，「公司自述」里讲阿里云的那一处说的是客户为什么没法拿它比价。替别的几样
        # 挑的不拿来顶：爱奇艺写到的只有「对手」那一处。
        papers = _papers_of(conn, query.companies, scope, official, QUOTED_FROM)
        out = _kept_about(conn, query.companies[0], groups, said, papers, tables=(in_their_words.TABLE,))
    return None if words == [] and not out else out


def _whose_part(query: Query, company_rows: list[dict]) -> list[Query]:
    """问的是哪几家公司的，一家一个问题，照问的先后，别家的名字和产品拿掉。写了产品的（products）：没写公司名的，问的就是
    那家公司；切成几个词的并成一样，照文件里的几种写法找。"""
    rows = {row["name_zh"]: row for row in company_rows}
    owned = [(start, end, rows[company], forms) for start, end, company, forms in products.named(query.raw)
             if company in rows]
    if not owned:
        return [replace(query, companies=[company]) for company in query.companies]
    named = {int(company["id"]): company for company in query.companies}
    spans = [(start, end, named[number]) for start, end, number in cached_matcher("aho", company_rows).spans(query.raw)
             if number in named and not any(at <= start and end <= to for at, to, *_rest in owned)]
    spans += [(start, end, company) for start, end, company, _forms in owned]
    asks, spans = [], sorted(spans, key=lambda one: one[:2])
    for company in {int(company["id"]): company for _start, _end, company in spans}.values():
        raw, terms = query.raw, query.terms
        for start, end, other in spans:
            if other["id"] != company["id"]:
                terms = [term for term in terms if not start <= query.raw.casefold().find(term.text.casefold()) < end]
                raw = raw[:start] + " " * (end - start) + raw[end:]
        for start, end, owner, forms in owned:
            if owner["id"] == company["id"]:
                inside = [term for term in terms if start <= raw.casefold().find(term.text.casefold()) < end]
                one = next((term for term in inside if term.kind != "company"), None) or Term("", "word", len(terms))
                terms = [*(term for term in terms if term not in inside or term.kind == "company"),
                         replace(one, text=raw[start:end], forms=[raw[start:end], *forms])]
        asks.append(replace(query, raw=raw, terms=terms, companies=[company]))
    return asks


def _in_general(text: str, company_rows: list[dict]) -> bool:
    """只写了公司名、产品名，或者拿它们来比，没指明问哪一样（business.in_general）。"""
    rest = text
    for start, end, *_owner in products.named(text):
        rest = rest[:start] + " " * (end - start) + rest[end:]
    return business.in_general(_in_both(rest, _unnamed(text, company_rows)))


# 两个公司名中间的字，说的是拿它们来比。\0 是问的那一样（_side_by_side）。
_JOINED = re.compile(
    r"[\s、，,/]*+(?:和|与|跟|对比|比|vs\.?|pk)?+[\s、，,/]*+"
    r"|的?+\0++\s*+(?:和|与|跟|对比|比|vs\.?|pk|[、，,/])\s*+", re.I)


def _side_by_side(text: str, subjects: Sequence[Subject], company_rows: list[dict]) -> bool:
    """几家公司是拿来比的：「京东和拼多多的护城河」「茅台 五粮液 战略」「茅台的护城河比五粮液深吗」「微软的云和谷歌的
    云」。「腾讯投资京东的战略」不是；「拼多多为什么能赢京东」归 _race。
    """
    for subject in subjects:
        text = subject.asked.sub(lambda match: "\0" * len(match[0]), text)
    spans = [(start, end) for start, end, *_company in products.named(text)]
    spans += [(start, end) for start, end, _company in cached_matcher("aho", company_rows).spans(text)
              if not any(at <= start and end <= to for at, to in spans)]
    spans.sort()
    rest = text[spans[-1][1]:] if spans else ""

    def joined(between: str) -> bool:
        # 「微软的云和谷歌的云谁更强」，问的那一样每个名字后面都写了一遍。
        again = len(commonprefix([between, rest]))
        return _JOINED.fullmatch(between[again:] if between[:again].strip(" 的") else between) is not None

    return all(joined(text[end:start]) for (_start, end), (start, _end) in pairwise(spans))


# 拿两家来比的：「京东和拼多多有什么区别」「谁更便宜」「英伟达为什么能打败英特尔」。
_BEATS = "(?:追上|赶上|追平|赶超|超过|超越|打败|打赢|打过|赢过?|干掉|抢走|取代|替代|颠覆|撼动)"
_COMPARES = re.compile(f"区别|差[别距]|差异|不同|不一样|对比|比|谁|哪[个家]|更|vs|pk|{_BEATS}", re.I)
# 两个名字并着写，问的是它们之间的来往：「京东和腾讯什么关系」。「英特尔和台积电的代工」「两家的供应链」是拿来比的。
_BETWEEN = re.compile("关系|合作|来往|往来|依赖|绑定|离[得不]?开|[入持]股")
# 拿别家打比方，没在讲它：「门店按类似苹果店的标准装修」。
_LIKE = re.compile(r"(?:类似|像|如同|堪比|对标)[\s“]*+$")


def _of_each_other(
    conn, companies: Sequence[dict], company_rows: list[dict], scope: Scope, official: frozenset[str], *, bare: bool,
    deal: bool = False,
) -> list[Fragment]:
    """两家之间的事（「立讯精密 苹果」「高通离开苹果还行吗」）：挑好存着的原话里，一家讲到另一家的那一处，一家最多一处。

    小标题就写着另一家的先用，再是头一句就讲到它的，再是点到别家最少的：一串客户里数到它的，不如专门讲它的。替「对手」挑的
    不拿，它只说了是对手。bare：只写了两家的名字，可能是拿来比的，后面才顺带提到另一家的不算。deal：问谁买下、入股了谁的，
    只要写明了的（sentence.tells_a_deal）。
    """
    matcher, out = cached_matcher("aho", company_rows), []

    def named(text: str) -> set[int]:
        return {number for start, _end, number in matcher.spans(text) if not _LIKE.search(text, 0, start)}

    for company, other in (companies, reversed(companies)):
        told = []
        for table in (on_subjects.TABLE, in_their_words.TABLE):
            for one in (in_their_words.latest(conn, int(company["id"]), table=table) or {"words": ()})["words"]:
                text = one["zh"] or one["said"]
                first = re.split("[。！？]|……", text.lstrip("…"), maxsplit=1)[0]
                every = named(f"{one['name']}。{text}")
                late = 0 if other["id"] in named(one["name"]) else 1 if other["id"] in named(first) else 2
                if one["name"] != RIVALS.name and other["id"] in every and not (bare and late == 2) and (
                        not deal or sentence.tells_a_deal(text)):
                    told.append((late, len(every), one))
        if told:
            best = min(told, key=itemgetter(0, 1))[2]
            out += _quoted(conn, [best], _papers_of(conn, [company], scope, official, QUOTED_FROM))
    return out


# 「AMD 能追上英伟达吗」「携程会被美团取代吗」「李宁比得过安踏吗」：两个名字中间的字，后一个名字后面的字。
_MAY = "(?:为什么|为何|凭什么|到底|究竟|未来|以后|还|真的?|什么时候|有(?:没有)?(?:机会|可能)|可[以能]|不?[能会])"
_MAY_BEAT = re.compile(
    rf"(?:{_MAY}++(?:(?P<beats>{_BEATS})[掉了]?|被)|{_MAY}*+(?P<can>[追赶打赢比拼]得[过上赢了]))\s*+$")
_BEATEN = re.compile(rf"\s*+(?P<beats>{_BEATS})?[掉了]?[\s吗么呢吧嘛啊？?]*+")


def _race(text: str, company_rows: list[dict]) -> list[list[str]]:
    """问一家能不能追上、会不会被另一家取代的，两家各照什么去找（先找到的算）：它凭什么赢，没有就看它怎么讲这一块。

    「小米汽车能追上特斯拉吗」比的是汽车，写在前一家后面：后一家先看凭什么。问的是一个数的（「特斯拉的销量会超过比亚迪吗」）
    不是。
    """
    owned = [(start, end) for start, end, *_company in products.named(text)]
    spans = sorted([*owned, *((start, end) for start, end, _company in cached_matcher("aho", company_rows).spans(text)
                              if not any(at <= start and end <= to for at, to in owned))])
    if len(spans) != 2 or text[:spans[0][0]].strip():
        return []
    (start, end), (other, to) = spans
    may, after = _MAY_BEAT.search(text[end:other]), _BEATEN.fullmatch(text, to)
    if not may or not after or bool(may["beats"] or may["can"]) == bool(after["beats"]):
        return []
    one, two, thing = text[start:end], text[other:to], text[end:end + may.start()].strip(" 的")
    if len(thing) > 6 or plain.asks_a_number(thing):
        return []
    wins = "的护城河"
    return [[f"{one} {thing}{wins}", f"{one} {thing}", f"{one}{wins}"] if thing else [f"{one}{wins}", one],
            [f"{two}{wins}", *([f"{two} {thing}"] if thing else []), two]]


def _its_section(
    conn, query: Query, said: str, scope: Scope, official: frozenset[str], *, general: bool = False,
) -> list[Fragment]:
    """「京东 物流」「美团的配送网络」：公司自己专讲它的那一节，从头摆起（_about_it）。

    先看港股年报讲业务的几章，再看最近一份财报、最近一份年报，都没有的看招股书；一年一个样的（_FADES）不看招股书。没什么
    可看的（business.empty）、英文的不要。都没有的，看挑好存着的（_kept_about）、投资者问到时怎么答的（_when_asked）。
    """
    groups = _part(query, said)
    if not groups or asks_why(said):
        return []
    articles = _papers_of(conn, query.companies, scope, official, TOLD_IN)
    reports, annual, founding = (
        [article for article in articles if series(article["title"])[1] == kind] for kind in ("", *TOLD_IN))
    latest = [*reports[:1], *(article for article in reports[1:] if yearly(article["title"]))][:2]
    papers = [*annual[:1], *latest, *(() if _FADES.search(said) else founding)]
    own = _about_it(filter(None, _chunks_of(conn, papers).values()), groups, said)
    own = [one for one in own if is_chinese(as_filed(one.peak.body)) and not business.empty(
        one.peak.body, one.near, founding=series(one.title)[1] == PROSPECTUS)]
    if own and series(own[0].title)[1] != PROSPECTUS:
        return own
    every = _papers_of(conn, query.companies, scope, official, QUOTED_FROM)
    groups = _which_business(groups)
    if own:
        # 招股书是上市那年写的：替这一块业务专门挑过的（「业务：酒旅、到店」），用挑的那一处。
        return _under_its_name(conn, query, said, said, every) or own
    kept = _kept_about(conn, query.companies[0], groups, said, every)
    if general or kept and not kept[0].passing:
        return kept
    return _when_asked(conn, groups, said, every) or kept


def _which_business(groups: Groups) -> Groups:
    """「高通的汽车业务」问的就是汽车：挑好存着的小标题写「业务：汽车」，原话里、分析师问的那句里不一定再写一遍「业务」。"""
    return [one for one in groups if "业务" not in one[1]] or groups


def _when_asked(conn, groups: Groups, said: str, papers: Iterable[dict]) -> list[Fragment]:
    """投资者、分析师问的就是它（「宁德时代 固态电池」）：公司最近一次是怎么答的，一段。

    只看 _PROGRESS 以内的：答的多半是眼下的进展，2024 年说的「匈牙利工厂预计明年投产」早就变了。空话、英文的不要。
    """
    since = _today() - _PROGRESS
    filings = _said_in(conn, [one for one in papers if series(one["title"])[1] in ANSWERED
                              and one["published_at"].date() >= since][:PAPERS_READ])
    groups = as_one(groups, said, filings)
    for rows in filings:
        if (told := answering(rows, groups, surely=True)) and is_chinese(
                as_filed(body := rows[told.at]["body"])) and not business.empty(body, told.near):
            return [_ahead([rows[told.at]], near=told.near, score=TOLD, answer=True)]
    return []


def _the_number(
    conn, query: Query, said: str, scope: Scope, official: frozenset[str], company_rows: list[dict],
) -> list[Fragment]:
    """问的是公司报的一个数（「小米 毛利率」）：最近的财报里报它的那一处（_reported_in）。

    问一整年的（「京东一年赚多少」），先看最近的年报：三季报那张表头一列是一个季度。年报里没报的，再看最近的那一份。
    """
    company = query.companies[0]
    if any(name.casefold() in products.ALIASES for name in _by_product(query, company_rows)):
        # 「视频号收入」照「腾讯 视频号收入」找：光写产品名，那个名字算公司的，找来的是整个腾讯收了多少。
        query = replace(query, raw=f"{company['name_zh']} {query.raw}")
        said = _unnamed(query.raw, company_rows)
    year: list[Fragment] = []
    cut = by_year(said)
    if cut or by_year(query.sentence):  # 「一年赚多少」已经换成「利润」的（query_words.in_figures），看原来那句
        if cut:  # 剩下的字重新切词：「阿里云一年收入」切出来的有「云一年」
            raw = query.raw
            for start, end in reversed(cut):
                raw = raw[:start] + raw[end:]
            asks = _whose_part(analyze(conn, raw, (), company_rows=company_rows, literal=True), company_rows)
            query = next((one for one in asks if one.companies[0]["id"] == company["id"]), query)
            said = _unnamed(query.raw, company_rows)
        year = _reported_in("年报", conn, query, said, scope, official, company_rows)
        if year and not year[0].loosely:
            return year
    return _reported_in("财报", conn, query, said, scope, official, company_rows) or year


# 「Meta 其他业务赚了多少」没有一处叫「其他业务」，按剩下的「业务」「利润」找，来的是整个公司赚了多少。写的就是它的，
# 一上来就说：「所有其他：(3,366)」「Other Bets operating loss」。
_THE_REST = re.compile("(?:其[他它余]|别)的?业务")
_REST_FIRST = re.compile(r"[\W\d]*(?:所有|all )?(?:其[他它余]|other)", re.I)


def _reported_in(
    paper: str, conn, query: Query, said: str, scope: Scope, official: frozenset[str], company_rows: list[dict],
) -> list[Fragment]:
    """就是搜「小米财报 毛利率」（paper 是「财报」）的头一段。

    作者写到的数多半是前两年的。先摆出来的几句里得写着问的这个数：百度、网易只报营业成本，拿它顶毛利率，读者还得自己算。
    美团写着成本占收入 67.4%，减一下就是，摆，不占头一段。问为什么变的，得写着原因。没配中文的英文句子不摆，表格的行名
    配着中文，摆。
    """
    this = query.companies[0]["id"]
    found = asked(f"{said} {paper}", _today())
    part = _part(query, found.part if found else said)
    if part and all(forms[0] == "数量" for _weight, forms in part) and plain.reported(said) == said:
        return []  # 「伊利一年收多少奶」只认出「多少」，找来的是研发人员的数量
    others = {number for _start, _end, number in cached_matcher("aho", company_rows).spans(query.raw)} - {this}
    named = replace(query, raw=f"{_unnamed(query.raw, company_rows, others)} {paper}")
    ahead, within = _filings_ahead(conn, named, scope, official, company_rows, alone=False)
    own = next(iter(ahead), None)
    if own is None:
        return []
    lines = own.quotes or (own.near,)
    if _THE_REST.search(said) and not any(map(_REST_FIRST.match, lines)):
        return []
    if not is_chinese(as_filed(own.peak.body)) and not all(filing_row(line.rstrip("；")) for line in lines):
        # 英文的只摆报了这个数的那一句，后面几句读者不一定看。少找了一样的，报的是另一个数：「山姆会员续费率」没写
        # 续费率，剩下的「山姆会员」找来的是会员费收入。
        groups = own.groups or part
        if within and (own.loosely or own.score < TOLD or not all(reports(line, groups, said) for line in lines)):
            return []
        own = replace(own, quotes=lines, near="")
    if asks_why(query.raw):
        return [own] if any(CAUSE.search(line) for line in lines) else []
    if not within:  # 只问收入、利润的，摆的是主要数字
        return [own]
    told = [line.casefold() for line in lines if any(map(str.isdigit, line))]
    # 「阿里云毛利率多少」没报，找来的是讲它收入的一句；「iPhone 利润」没报，找来的是 iPhone 卖了多少。
    named_so = [forms for _weight, forms in (numbers(part) if own.loosely else metrics(part))]
    named_so += [forms for _weight, forms in part if own.loosely and TOTALS.fullmatch(forms[0])]
    if not told or not named_so and own.score < TOLD:
        return []
    if all(any(form.casefold() in line for form in forms for line in told) for forms in named_so):
        return [own]
    return [replace(own, loosely=True)] if results.instead(part) and any(map(results.shares_out, lines)) else []


def _under_its_name(conn, query: Query, thing: str, said: str, papers: Iterable[dict]) -> list[Fragment]:
    """挑好存着的几块业务里，小标题和问的那样东西（thing）一字不差的，一段。「净利息收入」切成了两个词，还是一样东西。"""
    name = "".join(thing.split())
    groups = [one for one in _part(query, thing) if name.casefold() in map(str.casefold, one[1])]
    return _kept_about(conn, query.companies[0], groups or [(1.0, [name])], said, papers,
                       tables=(on_subjects.TABLE,), called=True)


def _kept_about(
    conn, company: Mapping, groups: Groups, said: str, papers: Iterable[dict], *, moves: bool = True,
    tables: Sequence[str] = (on_subjects.TABLE, in_their_words.TABLE, on_theses.TABLE),
    called: bool = False, deals: bool = False,
) -> list[Fragment]:
    """这家公司挑好存着的原话里，讲问的那样东西的，一段，最多两处。papers 是可以摘自哪几份文件，said 是问的那几个字。
    讲哪一项收入、利润多了少了多少的，有别的就不用；moves 为假是一处也不要，后面跟着的就是数。called 是只要小标题就叫它
    的（「业务：员工」），deals 是只要写明了买下、持有的（sentence.tells_a_deal）。

    有三处存着：替怎么赚钱这五样和几块大的业务挑的、公司页的「公司自述」、论点下面的「公司说」。都是模型通读财报挑出来、逐字
    核过的，英文的配着中文：美股年报没有中文的小节可摆，靠的是这几处。讲风险的不拿，没问风险。

    问的是一样产品（products）、一笔收的钱（「美团的佣金」）、外面的一家公司（「英伟达 海力士」），没有一处在讲它的，
    给公司讲怎么赚钱、讲别的业务、讲对手时写到它的那一处，标着 passing：有别的就不用。外面的公司照牌子名单认大小写：
    「start-ups」没写到 UPS。
    """
    things = [forms for _weight, forms in groups]
    if fee := business.fee(said):  # 「特许权使用费」切成了「特许权」「使用费」
        things = [next((forms for forms in things if forms[:1] == [fee]), [fee]),
                  *(forms for forms in things if forms and forms[0] not in fee)]
    outside = [names for forms in things if forms and (names := products.outside(forms[0]))]
    product = bool(fee or outside) or any(products.known(forms[0]) for forms in things if forms)
    articles = {article["id"]: article for article in papers
                if not (_FADES.search(said) and series(article["title"])[1] == PROSPECTUS)}
    after = {on_subjects.PARTS: 5, RIVALS.name: 6}  # 替别的一块业务挑的、讲对手的，也写到了它：放后面
    # 只是顺带写到的，问的是产品名才算（「和平精英」，替「游戏」挑的那一处写着它）：再往后，替一块业务挑的在前。
    in_passing = {on_subjects.PARTS: 7, EARNING.name: 9, RIVALS.name: 10}
    kept: list[tuple[tuple[int, ...], dict]] = []
    for table in tables:
        row = in_their_words.latest(conn, int(company["id"]), table=table) or {"words": ()}
        for one in row["words"]:
            # 先用替这一块业务挑的（「业务：云」），再用「公司自述」里小标题写着它的；论点的标题是作者的看法，不看。
            near, text = on_subjects.nearness(one["name"], things), f"{one['zh'] or ''} {one['said']}"
            titled = table == in_their_words.TABLE and business.mentions(one["name"], things)
            at, moved = business.opens_with(one["zh"] or one["said"], things), in_their_words.moved(one["said"])
            # 「阿里云 涨价」：替「涨价」挑的那一处，写着阿里云。没有一处一上来就在讲它的，才用。
            rest = [forms for forms in things if on_subjects.nearness(one["name"], [forms]) == 3]
            partly = 0 < len(rest) < len(things) and business.mentions(text, rest) and all(
                products.known(forms[0]) if forms in rest else sentence.on_price(forms[0]) for forms in things if forms)
            about = near < 3 or titled or partly or at is not None
            written = product and not about and business.mentions(text, things) and all(
                any(brands.counter(name)(text, text.lower()) for name in names) for names in outside)
            if one["article_id"] in articles and one["name"] != RISKS.name and (
                    near == 0 if called else about or written) and (moves or not moved) and (
                    not deals or sentence.tells_a_deal(text)):
                if near == 2 and at is not None:
                    near = 1  # 「业务：EUV光刻机」，原话一上来就在讲 EUV
                part = on_subjects.subject(one["name"])
                level = (in_passing.get(part, 8) if written else near if near < 3 or titled
                         else after.get(part, 4) if at is not None else 6)
                # 几处都就叫它的，名字头一个写的是它、原话一上来就在讲它的在前。
                first = (on_subjects.nth(one["name"], things), at is None) if near == 0 else ()
                kept.append(((level, moved, *first, at or 0), one))
    kept.sort(key=lambda one: one[0])
    best = [one for (level, *_rest), one in kept if level < min(in_passing.values())]
    passing = not best
    best = best or [one for _order, one in kept[:1]]
    also = [one for one in best[1:] if one["article_id"] == best[0]["article_id"] and one["said"] != best[0]["said"]]
    shown = [*best[:1], *also[:1]]
    # 两处都只是写到了它的，照原文的先后。
    ranked = any(on_subjects.subject(one["name"]) in after for one in shown)
    return [replace(one, passing=passing)
            for one in _quoted(conn, shown, list(articles.values()), as_written=not ranked)[:1]]


def _told_in_chinese(
    conn, query: Query, subjects: Sequence[Subject], scope: Scope, official: frozenset[str],
    things: Sequence[Sequence[str]],
) -> list[Fragment]:
    """照规则在财报、年报里找到的那几句（told_of），一段；空话和英文的不要。招股书只在问怎么赚钱时看（lasting）。"""
    papers = TOLD_IN if all(subject.lasting for subject in subjects) else (ANNUAL,)
    told = told_of(conn, query.companies, subjects, scope, official, things, papers)
    if told and any(one.answers for one in told[0][1]) and is_chinese(
            as_filed("".join(line for one in told[0][1] for line in one.lines))):
        return [_in_its_words(*told[0])]
    return []


def _how_it_earns(
    conn, query: Query, picked: Sequence[Mapping], scope: Scope, official: frozenset[str],
    things: Sequence[Sequence[str]], *, clear: bool = False,
) -> list[Fragment]:
    """它自己讲钱怎么来的，讲得最明白的一处。clear：只要说了谁付钱、按什么收的，都没说就没有。

    先看替这一问挑好的几处（picked）：说了谁付钱、按什么收的，就用它们。没说的，看公司页「公司自述」挑好的几处
    （filings.in_their_words）：几处照「钱怎么来在最前」排，头一处说了的，比照规则找的清楚，英文的还配着中文。都没说的，用
    picked，再照规则找；「公司自述」的第二处常常只讲其中一块业务，都没有了才用。还问了哪一块业务的（things），看讲到它的那
    一处；问的就是怎么赚钱，替别的事挑的（beside）放在照规则找的后面：「美团外卖怎么赚钱」，外卖大战打得怎么样答不上来。
    问整家公司的，手挑的（by_hand）算说清楚了：读过才挑的，分众讲的是电梯里天天遇得到的人，里面没有「收取」这类词。
    """
    def charged(one: Mapping) -> bool:
        return business.charges(one["zh"] or one["said"], things)

    row = in_their_words.latest(conn, int(query.companies[0]["id"])) or {"words": ()}
    words = [one if charged(one) else None for one in row["words"]]
    best, second = (words, []) if things else (words[:1], words[1:2])
    articles = _papers_of(conn, query.companies, scope, official, QUOTED_FROM) if any(words) or picked else []
    straight = [one for one in picked if clear or charged(one) or not one.get("beside")]
    clearly = any(charged(one) or not things and one.get("by_hand") for one in straight)
    return (clearly and _quoted(conn, straight, articles)
            or _chosen(conn, filter(None, best), articles)
            or not clear and (_quoted(conn, straight, articles)
                              or _told_in_chinese(conn, query, (EARNING,), scope, official, things)
                              or _quoted(conn, picked, articles)
                              or _chosen(conn, filter(None, second), articles)) or [])


def _chosen(conn, words: Iterable[Mapping], articles: Sequence[dict]) -> list[Fragment]:
    """公司自述的几处里，头一处在这几份文件（articles）里找得到原文的，一段。"""
    return next((found for one in words if (found := _quoted(conn, [one], articles))), [])


def _picked(
    conn, company: dict, subjects: Iterable[Subject], things: Sequence[Sequence[str]] = (),
) -> list[dict] | None:
    """模型通读这家公司的财报、替这几样挑好存着的几处（filings.on_subjects）；通读过、这几样都没有像样的，是空的。

    没挑过的公司是 None。还问了哪一块业务的（things），只要讲到它的，都没讲到也是 None；问这一块怎么赚钱
    （「微软的云怎么赚钱」），替它挑的那一处（「业务：云」）答的就是这个，排在最前；小标题不就叫它的、数整家公司各项收入时写到它的
    （business.adds_up），标着 beside。
    """
    company_id, names = int(company["id"]), {subject.name for subject in subjects}
    words = on_subjects.of(conn, company_id, names)
    if words is None or not things:
        return words
    part = on_subjects.of_part(conn, company_id, things) if EARNING.name in names else ()
    return [*({**one, "name": EARNING.name, "beside": on_subjects.nearness(one["name"], things) > 0} for one in part),
            *({**one, "beside": business.adds_up(one["zh"] or one["said"], things)} for one in words
              if business.mentions(f"{one['said']}{one['zh']}", things))] or None


def _quoted(
    conn, words: Sequence[Mapping], articles: Sequence[dict], *, as_written: bool = False,
) -> list[Fragment]:
    """挑好存着的几处原话，照它们现在写在哪一段拼起来，一份文件一段，排在头一处的那份在前，一段里也是排在前面的先摆：讲得
    最明白的一处，先看到的、点开落到的都是它；as_written 是照原文的先后。没配中文的英文不要；文件不在 articles 里的、
    文件里找不到了的也不要。英文的两处抄了同一句的，只摆头一处：各有各的译文，摆两处就是同一句说两遍。"""
    own: list[Mapping] = []
    for one in words:
        again = one["zh"] and any(each["article_id"] == one["article_id"]
                                  and on_subjects.repeats(one["said"], each["said"]) for each in own)
        if not again and (one["zh"] or is_chinese(one["said"])):  # 译文里英文牌子多的也是中文
            own.append(one)
    words = own
    ids = {one["article_id"] for one in words}
    chunks = _chunks_of(conn, [article for article in articles if article["id"] in ids])
    found: dict[int, dict[int, list[tuple[int, list[str], str]]]] = defaultdict(lambda: defaultdict(list))
    for one in words:
        rows = chunks.get(one["article_id"], ())
        # 财报重转过的，这几句可能挪到了别的段。
        order = sorted(range(len(rows)), key=lambda at: rows[at]["ord"] != one["ord"])
        for at in order:
            if ask_quotes.find_say(one["said"], as_filed(rows[at]["body"])):
                said = [line for line in in_their_words.noted_in(one["said"], rows[at]["body"]).split("……") if line]
                chinese = in_their_words.neat({"text": one["said"], "zh": one["zh"]})["zh"].strip("…")
                found[one["article_id"]][at].append((rows[at]["body"].find(said[0]), said, chinese))
                break
    out = []
    for id_, places in found.items():
        if as_written:
            places = {at: sorted(here) for at, here in sorted(places.items())}
        told = [(at, said, zh) for at, here in places.items() for _where, said, zh in here]
        fragment = _from_sections(chunks[id_], [(at, line) for at, said, _zh in told for line in said])
        out.append(replace(fragment, zh=tuple(zh for _at, _said, zh in told if zh)))
    return out


def _money_from(conn, articles: Sequence[dict], *, asked: bool = False) -> list[Fragment]:
    """收入从哪几块业务来的那几行（filings.mix），一家一段：最近一份分开讲了的财报。articles 新的在前。asked：问的就是
    有哪几块。最近这一年多的都没分开讲的就不给：三年前的收入构成答不了现在怎么赚钱。"""
    reports = [article for article in articles if not series(article["title"])[1]]
    newest: dict[str, datetime] = {}
    for article in reports:
        newest.setdefault(title_parts(article["title"])[0], article["published_at"])
    reports = [article for article in reports
               if newest[title_parts(article["title"])[0]] - article["published_at"] <= FILED_LATELY]
    splits = {one.id: split for one in books.load(conn, article_ids=[article["id"] for article in reports])
              if mix.tells(split := one.split(BY_BUSINESS), asked=asked)}
    out: dict[str, Fragment] = {}
    for article in reports:
        name = title_parts(article["title"])[0]
        if name in out or article["id"] not in splits:
            continue
        rows = _chunks_of(conn, [article])[article["id"]]
        if told := mix.told(rows, splits[article["id"]]):
            out[name] = _from_sections(rows, told, table=True)
    return [*out.values()]


def _tell(
    conn, articles: Sequence[dict], reports: Sequence[dict], companies: Sequence[dict], subjects: Sequence[Subject],
    things: Sequence[Sequence[str]] = (), *, several: bool = False, strictly: bool = False,
) -> list[CompanyTold]:
    """articles 是几家公司的财报、年报、招股书，新的在前；财报只看 reports 这几份。一家挑讲得最全的一份，多半是年报；
    要好几年的（several），讲了的都要。招股书讲的是上市那时候，别的都没讲才看它。things：还问了的几样东西，一样几种叫法；一句都
    没提到它们的，看它平常怎么讲，strictly 就不要了。"""
    seen: set[tuple[str, str]] = set()
    recent, founding = [], []
    for article in articles:
        which = series(article["title"])
        if not which[1] and article in reports or which[1] == ANNUAL and which not in seen:
            recent.append(article)
        elif which[1] == PROSPECTUS:
            founding.append(article)
        seen.add(which)
    chunks, out = _chunks_of(conn, [*recent, *founding]), {}
    for name in dict.fromkeys(title_parts(article["title"])[0] for article in [*recent, *founding]):
        company = next((row for row in companies if name in (row["name_zh"], row["name_en"])), None)
        names = [name] if company is None else [
            name, company["name_en"] or "",
            *(alias for alias in company["aliases"] or [] if not _product(alias, company))]
        its = [[rows for article in some if title_parts(article["title"])[0] == name
                and (rows := chunks[article["id"]])] for some in (recent, founding)]
        # 「英伟达 数据中心 竞争对手」，没有一句提到数据中心的，看它怎么讲对手。
        wanted = (things,) if strictly or not things else (things, ())
        tries = [(filings, mentioning) for mentioning in wanted for filings in its]
        for subject in subjects:
            for filings, mentioning in tries:
                if any(told := [business.told(rows, subject, names, mentioning) for rows in filings]):
                    break
            else:
                continue
            best = business.fullest(told)
            for at, one in enumerate(told):
                if one and (at == best or several):
                    out.setdefault(filings[at][0]["article_id"], (filings[at], []))[1].append(one)
    return [*out.values()]


def _annual_too(articles: list[dict]) -> list[dict]:
    """每家最近的几份财报（articles 新的在前），一定有最近的那份年报。一共不超过 FILINGS_FIRST 份。"""
    articles = [article for article in articles if not series(article["title"])[1]]
    names = dict.fromkeys(title_parts(article["title"])[0] for article in articles)
    each = max(1, FILINGS_FIRST // max(1, len(names)))
    out = []
    for name in names:
        own = [article for article in articles if title_parts(article["title"])[0] == name]
        annual = next((article for article in own if yearly(article["title"])), None)
        latest = own[:each]
        out += [*latest[:-1], annual] if annual and annual not in latest else latest
    return out[:FILINGS_FIRST]


def _latest_few(articles: Iterable[dict]) -> list[dict]:
    """最前面的 FILINGS_FIRST 份财报（articles 新的在前），和夹在它们前面、中间的公告。

    公告短，不占份数：中国移动三季报、中报旁边各有一份公告，四份里算上它们，写着政企收入的年报就轮不到。
    """
    out, reports = [], 0
    for article in articles:
        reports += series(article["title"])[1] != UPDATE
        if reports > FILINGS_FIRST:
            break
        out.append(article)
    return out


def _filings_ahead(
    conn, query: Query, scope: Scope, official: frozenset[str], company_rows: list[dict], *, alone: bool,
    papers: int = PAPERS_FIRST,
) -> tuple[list[Fragment], bool]:
    """搜索结果最前面摆哪几份财报，一份一段；还有：是不是只要里面的一块（同一份里别处写到的，下面照列）。

    搜的就是财报这份文件的，或者只搜了公司名、作者一篇都没写过它的（alone），先给看它报收入和利润的那几行。问到里面哪一块
    的（「茅台年报 直销」），给公司自己讲它的那几句（filings.topic）；最近那一份没讲的，往前找到讲了的，都没讲的不摆。
    有一节专讲那门生意的（「京东财报 物流」），先摆那一节（_about_it）；美股年报那一节是英文，先摆挑好存着、配好中文的
    那一处（_kept_about）。问怎么赚钱、对手是谁这些的，摆它自己讲生意的那几句：模型挑好存着的先用（picked_by_company），没有的
    照规则找（told_by_company）。点名要看招股书、投资者问答这些的，摆那几份（_papers_ahead），最多 papers 份。
    """
    told = picked_by_company(conn, query, scope, official, company_rows)
    answered = {series(own.title)[0] for own in told}
    if not told or len(query.companies) > len(answered):
        told += [_in_its_words(rows, said) for rows, said in told_by_company(conn, query, scope, official, company_rows)
                 if series(rows[0]["title"])[0] not in answered]
    if told := [*told, *_where_from(conn, query, scope, official, company_rows)]:
        return told, True
    if (said := plain.reported(query.raw)) != query.raw:  # 「赚了多少钱」照「利润」找
        again = analyze(conn, said, (), company_rows=company_rows, literal=True)
        query = replace(again, authors=query.authors, papers=query.papers)
    found, articles = asked_filings(conn, query, scope, official, company_rows)
    if found is None and alone:
        within = replace(scope, source_ids=sorted(official.intersection(scope.source_ids)))
        articles = _filings_of(conn, [int(company["id"]) for company in query.companies], within)
    groups = _part(query, found.part) if found and not found.whole else ()
    if found and found.around and groups:
        return [], False
    if query.papers and articles:
        return _papers_ahead(conn, query, found, articles, groups, company_rows, papers), bool(groups)
    wanted = articles if found is None or found.every else found.reading(articles, FILINGS_FIRST)
    if not groups:
        wanted = _and_the_report(wanted, articles)
    elif {forms[0] for _weight, forms in groups} <= _RETAIL and (
            told_early := [article for article in articles if series(article["title"])[1]]):
        wanted, groups = found.reading(told_early, FILINGS_FIRST), ()  # 公告从头到尾讲的就是流水，一个牌子一句
    # 问里面哪一块的，最近那一份没好好讲，再往前找。说了哪一期的只看那一期的另一份：美国、香港都上市的，全年业绩发两份，
    # 理想汽车后发的那一份没写经营现金流。
    periods = {title_parts(article["title"]) for article in wanted}
    earlier = [article for article in articles if article not in wanted
               and (not found.dated or title_parts(article["title"]) in periods)] if groups else []
    every = _chunks_of(conn, _latest_few([*wanted, *earlier]))
    if not groups:
        return [_opening(rows, longer=found is not None and found.longer) for rows in every.values() if rows], False
    # 年报的风险因素里什么都提一句（耐克「预测错了需求，经营利润率会下降」）：别处一句都没有的，才看它。
    risks, chunks = ({at: [row for row in rows if business.all_risks(row) is only] for at, rows in every.items()}
                     for only in (True, False))

    def fewer(groups: Groups, figure: bool = True) -> list[_Read]:
        told = _lately(query, found, groups, chunks.values(), len(wanted)) if groups else []
        return [one for one in told if one.score >= TOLD and (not figure or _with_number(one.shown))]

    ahead = _lately(query, found, groups, chunks.values(), len(wanted))
    if all(one.score < TOLD for one in ahead):  # 「腾讯财报 游戏占多少」，腾讯没说占几成，说了收入多少
        ahead = fewer(plain.sold(groups)) or fewer(plain.delivered(groups)) or ahead
    loosely = not ahead
    # 「阿里巴巴财报 云毛利率」，没报这个数的，看它怎么讲这块业务。
    ahead = ahead or fewer(plain.things(groups))
    # 「格力财报 渠道改革」，看它怎么讲渠道；「京东财报 外卖补贴」，没有一句写了补贴，看它怎么讲外卖。
    if not ahead and (some := plain.subject(groups)):
        ahead = _lately(query, found, some, chunks.values(), len(wanted))
    narrower = plain.narrower(groups, query.raw, chunks.values())
    ahead = ahead or next(filter(None, (fewer(some, figure=False) for some in narrower)), [])
    if not ahead and not metrics(groups) and not regions.asked(found.part):  # 「台积电年报 客户集中度」
        ahead = _lately(query, found, groups, risks.values(), len(wanted))
    if not ahead and (results.names(groups) or 0 < len(metrics(groups)) < len(groups)):
        # 「京东财报 收入 毛利率」：毛利率哪一份都没写，收入每份都报。
        return [_opening(chunks[article["id"]]) for article in wanted if chunks.get(article["id"])], True
    shown = [replace(one.shown, loosely=loosely) for one in ahead]
    if groups and not asks_why(query.raw) and not plain.asks_a_number(_unnamed(query.raw, company_rows)):
        # 「京东财报 物流」，先看它怎么讲这门生意，再看这一期的数。港股讲业务的几章在年报里，业绩公告里没有。
        _found, articles = asked_filings(conn, query, scope, official, company_rows, papers=(ANNUAL,))
        annual = _chunks_of(conn, [article for article in articles if series(article["title"])[1]][:FILINGS_FIRST])
        own = _about_it(filter(None, [*annual.values(), *every.values()]), groups, found.part)
        # 没有这样一节的、那一节是英文的（美股年报），先看挑好存着、配好中文的几处里哪一处在讲它。
        chinese = {series(one.title)[0] for one in own if is_chinese(as_filed(one.peak.body))}
        own = [*(one for company in _whom(query, scope, company_rows) if company["name_zh"] not in chinese
                 for one in _kept_about(conn, company, groups, found.part, articles, moves=False)), *own]
        # 「最新一季财报 游戏」，两年前那一份里讲游戏的，说的是另一回事。
        own = [one for one in own if query.that_time is None or query.that_time.years_off(one.published_at) <= 1]
        if own:
            now, shown = [had for one, had in zip(ahead, shown, strict=True) if one.score >= TOLD], []
            for one in (*now, *own) if found.latest else (*own, *now):  # 「最新一季财报 游戏」先看这一期的
                if all((one.article_id, one.peak.ord) != (had.article_id, had.peak.ord) for had in shown):
                    shown.append(one)
    return shown, True


def _about_it(papers: Iterable[list[dict]], groups: Groups, said: str) -> list[Fragment]:
    """专讲问的那样东西的一节，从头摆起（filings.chapter），一家一段。papers 是年报、财报、招股书，一份一项各段，先看的
    在前：有一份一上来就讲到它的就用，没有的取小标题是它的。said 是问的那几个字。"""
    out: dict[str, tuple[bool, Fragment]] = {}
    for rows in papers:
        company = series(rows[0]["title"])[0]
        if company in out and out[company][0]:
            continue
        told = described(rows, as_one(groups, said, [rows]), company)
        # 只有小标题是它、一屏里没提它的，还尽是漂亮话，不算讲了：安踏「多品牌」底下是「未来三十年，我们的目标……」。
        if told and (told.score > LOOSELY or company not in out and not business.empty(
                rows[told.at]["body"], told.near)):
            out[company] = told.score > LOOSELY, _ahead([rows[told.at]], near=told.near, score=TOLD)
    return [own for _surely, own in out.values()]


def _papers_ahead(
    conn, query: Query, found: Asked, articles: list[dict], groups: Groups, company_rows: list[dict], most: int,
) -> list[Fragment]:
    """点名要的那几份（_papers_wanted）最前面摆哪几段，一份一段，最多 most 段。articles 新的在前。

    没问里面哪一块的，招股书摆它说自己做什么、钱怎么来的那几句，别的各摆开头。问了的（groups），摆讲它的那几句，几份都讲了
    的给最近几份：管理层每次答的不一样。都没好好讲的，给最沾边的一段。
    """
    if not groups:
        wanted = (articles if found.every else found.reading(articles, FILINGS_FIRST))[:FILINGS_FIRST]
        if told := _tell(conn, wanted, [], query.companies or company_rows, [EARNING]):
            return [_in_its_words(rows, said) for rows, said in told]
        return [_ahead([next((row for row in rows if len(row["body"]) >= GREETING), rows[0])], quotes=())
                for rows in _said_in(conn, wanted)]
    filings = _said_in(conn, articles[:PAPERS_READ])
    groups = as_one(groups, found.part, filings)
    told, weak = [], []
    for rows, one in zip(filings, _tellings(query, found, groups, filings), strict=False):  # 问指引的只看最近两份
        company, kind = series(rows[0]["title"])
        if kind == PROSPECTUS and (own := introducing(rows, groups, company)):
            told.append(_ahead([rows[own.at]], near=own.near, score=TOLD))
        elif one and one.score >= TOLD:
            told.append(one.shown)
        elif shown := _answered(rows, groups, one):
            told.append(shown)
        elif one:
            weak.append(one)
        if len(told) == most:
            break
    return told or [one.shown for one in weak[:1]]


def _answered(rows: list[dict], groups: Groups, one: _Read | None) -> Fragment | None:
    """一份问答里没有哪一句好好讲它（one 是最沾边的），有人问的就是它：那一问是怎么答的（topic.answering）。

    投资者问答是整理过的，从头摆起；逐字稿先绕一圈再说正题，答的时候提到了它的，还从那一句摆起。
    """
    kind = series(rows[0]["title"])[1]
    if kind not in ANSWERED or not (told := answering(rows, groups)):
        return None
    if kind != RELATIONS and one and one.shown.peak.heading == rows[told.at]["heading"]:
        return one.shown
    return _ahead([rows[told.at]], near=told.near, score=TOLD)


def _said_in(conn, articles: list[dict]) -> list[list[dict]]:
    """这几份的各段，一份一项，只留公司的人说的：逐字稿里分析师问的、投资者问答里抄一遍的问题不要。译了中文的看中文。"""
    chunks = _chunks_of(conn, articles)
    spoken = [article["id"] for article in articles if series(article["title"])[1] in (CALL, TALK)]
    asks = {row["id"]: calls.speakers(row["body_md"]) for row in conn.execute(
        "SELECT id, body_md FROM articles WHERE id = ANY(%s)", (spoken,))} if spoken else {}
    out = []
    for number, rows in chunks.items():
        rows = [row for row in rows if row["lang"] == "zh"] or rows
        if number in asks:
            rows = [{**row, "body": "\n".join(said)} for row, said in calls.by_company(rows, asks[number])]
        else:
            rows = [{**row, "body": "\n".join(
                line for line in row["body"].split("\n") if not line.startswith(QUESTION))} for row in rows]
        if rows:
            out.append(rows)
    return out


def _where_from(
    conn, query: Query, scope: Scope, official: frozenset[str], company_rows: list[dict],
) -> list[Fragment]:
    """问怎么赚钱、收入构成的（「腾讯财报 收入构成」）：按业务分的收入那几行，一家一段。没问这些、还问了别的是空的。"""
    said = _unnamed(query.raw, company_rows)
    earning = EARNING in business.asked(said)
    if not earning and not mix.mentioned(said):
        return []
    found, articles = asked_filings(conn, query, scope, official, company_rows)
    if found is None or found.around:
        return []
    rest = _in_both(_besides(said, [EARNING] if earning else []), found.part)
    return [] if rest.strip() and (not earning or _part(query, rest)) else _money_from(conn, articles)


def _besides(said: str, subjects: Sequence[Subject]) -> str:
    """去掉问怎么赚钱这几样（subjects）、问收入构成的那几个字，还问了什么，和 said 一样长。"""
    rest = business.besides(said, subjects)
    return _in_both(rest, mix.besides(said)) if mix.mentioned(said) else rest


def _in_both(one: str, other: str) -> str:
    """one、other 是同一个问题各去掉了几个字、换成空格的，一样长：两边都还在的那几个字。"""
    return "".join(said if left.strip() else " " for said, left in zip(one, other, strict=True))


def _lately(query: Query, found: Asked, groups: Groups, filings: Iterable[list[dict]], wanted: int) -> list[_Read]:
    """最近的 wanted 份财报（filings 从近到远）里讲问的这一块的那几段；没好好讲的，往前找到讲了的。"""
    told = _tellings(query, found, groups, filings)
    ahead = [one for one in islice(told, wanted) if one]
    before, again = tee(one for one in told if one)  # 前几份用得着了才看，一份份往前，找到就停
    if all(one.score < TOLD for one in ahead):
        if one := next((one for one in before if one.score >= TOLD), None) or next(again, None):
            ahead = sorted([*ahead, one], key=lambda one: one.score < TOLD)[:1]
    if not any(one.full and one.way >= 0 for one in ahead):
        ahead = _further(ahead, (one for one in again if one.score >= TOLD), _way_asked(query))
    return ahead


@dataclass
class _Read:
    """一份财报里讲问的这一块的那一段。score：有多像在讲它。way：问的是涨还是跌的（_way_asked），它说的是同一边是 1，
    另一边是 -1；没问的、看不出来的是 0。read 给出 shown（摆出来的那一段）和 full（问的都答了，问为什么的讲了原因），
    用到了才看：问利润为什么变，要把整份财报翻一遍。"""

    score: float
    read: Callable[[], tuple[Fragment, bool]]
    way: int = 0

    @cached_property
    def _all(self) -> tuple[Fragment, bool]:
        return self.read()

    @property
    def shown(self) -> Fragment:
        return self._all[0]

    @property
    def full(self) -> bool:
        return self._all[1]


def _way_asked(query: Query) -> int:
    """问的是为什么涨（1）还是为什么跌（-1）。没问是哪一边的是 0。"""
    return movers.asked_way(query.raw) if asks_why(query.raw) else 0


def _further(ahead: list[_Read], earlier: Iterable[_Read], asked: int) -> list[_Read]:
    """最近那一份没答全的，往前找一份答全了的接着摆。earlier 是往前几份，从近到远，用到了才看。

    A 股的一季报、三季报只有几张表：数给最近的，原因给往前最近一份说了的。占几成也一样：比亚迪的半年报只列境内、境外各
    多少，占比写在年报里。问「耐克毛利率为什么下降」，最近一季其实涨了：先摆往前找到的、写了为什么降的那一份，再摆最近的。
    """
    first, short = None, not any(one.full for one in ahead)
    for one in earlier:
        if one.way > 0 and one.full:
            return [one, *ahead] if any(other.way < 0 for other in ahead) else [*ahead, one]
        if short and first is None and one.full:
            first = one
        if first and not asked:
            break
    return [*ahead, first] if first else ahead


_LONE = re.compile("^的(?=[\u4e00-\u9fff]$)|^年(?=[销产]量$)")  # 「比亚迪2025年销量」切出来的是「年销量」


def _part(query: Query, part: str) -> Groups:
    """在财报里找哪几个词，带上财报里的叫法。part 是问题里说哪一块的那几个字（Asked.part）。

    产品名（「腾讯财报 视频号」）算公司的别名，一个字的词（「阿里巴巴财报 云」「谷歌财报 云收入」）搜不了，「内容」平时
    是套话（「奈飞年报 内容支出」里不是），都不在检索词里，照样要找。「有多少员工」和「员工数量」是一回事。
    """
    text, left = query.raw.casefold(), part.casefold()

    def asked_for(term: Term) -> bool:
        at = text.find(term.text.casefold())
        return term.kind in ("word", "phrase") and not term.aside and not _outside(query, term) and (
            at < 0 or bool(left[at:at + len(term.text)].strip()))

    groups = replace(query, terms=[term for term in query.terms if asked_for(term)]).snippet_groups()
    # 「阿里巴巴的云」：一个字单独搜不了文章，带着前面的「的」去找（query_words.run_token）；公司自己写的是「云业务」。
    groups = [(weight, [_LONE.sub("", form) for form in forms]) for weight, forms in groups]
    known = {form.casefold() for _weight, forms in groups for form in forms}
    others = _others(query, left)
    more = {form.casefold() for term in query.terms if term.kind == "company" for form in term.forms if len(form) > 1}
    more = {word for word in more if word in left and not any(word in names for names in others)} | {
        word for word in left.split() if len(word) == 1 and _is_cjk(word) and word in text.split()}
    more |= {word for word in ("内容", "云") if word in left and not any(word in form for form in known)}
    if re.search(r"(?:多少|几)(?![钱倍年月天点]|\W|$)", text):  # 「有多少员工」「开了多少家门店」
        more.add("数量")
    most = max((weight for weight, _forms in groups), default=1.0)
    added = [*others, *([word] for word in sorted(more - known))]
    if "汽车" in left and "汽车" not in known:  # 「理想汽车财报 汽车毛利率」，它自己写「车辆毛利率」
        added.append(["汽车", "车辆"])
    return about(named([*groups, *((most, forms) for forms in added)], left))


def _others(query: Query, left: str) -> list[list[str]]:
    """「高通电话会 苹果」：问一家公司怎么说另一家，那家的几种叫法。left 是问题里说哪一块的那几个字，小写的。"""
    told = []
    for company in query.companies:
        names = [name.casefold() for name in (company["name_zh"], company["name_en"], *(company["aliases"] or []))
                 if name and not _product(name, company)]
        if any(name in left for name in names):
            told.append(names)
    return told


def _listed(query: Query, part: str, rows: list[dict], groups: Groups, left_out: Collection[str] = (),
            instead: Groups = ()) -> Groups:
    """读者照着这份财报的表写了一项的名字（「其他应收款」），照这个名字找，不切成几个词。rows 是它的各段，left_out 是
    不找的几个词，instead 是换成了哪几个词去找。"""
    names, left = listed(rows, query.raw, part)
    if not names:
        return groups
    most = max((weight for weight, _forms in groups), default=1.0)
    # 没有再问别的，就只找这个名字：「外汇换算差异」里的「差异」还带出了「区别」「不同」。「有多少短期借款」不是数个数。
    others = [group for group in _part(query, left) if group[1][0] not in {"数量", *left_out}] if left.strip() else []
    return about([*instead, *((most, forms) for forms in names), *others])


def _and_the_report(wanted: list[dict], articles: list[dict]) -> list[dict]:
    """公告只有几个数，后面接着摆它前面最近的那份财报。articles 新的在前。"""
    out: list[dict] = []
    for article in wanted:
        company, kind = series(article["title"])
        report = next((one for one in articles if series(one["title"]) == (company, "")), None) if kind else None
        out += [one for one in (article, report) if one is not None and one not in out]
    return out


def _opening(rows: list[dict], *, longer: bool = False) -> Fragment:
    """一份财报先给看它报收入和利润的那几行，公告是头几句报了数的。rows 是它的各段，按先后。"""
    told = (news if series(rows[0]["title"])[1] == UPDATE else opening)(rows, longer=longer)
    return _ahead(rows[told.at[0] : told.at[-1] + 1], quotes=told.lines)


def _tellings(query: Query, found: Asked, groups: Groups, filings: Iterable[list[dict]]) -> Iterator[_Read | None]:
    """一份份财报（filings，从近到远，每份是它的各段）里讲问的这一块的那一段（_telling），用到哪一份才看哪一份。

    问派息率、毛利率，哪一份都没报的，改找派了多少、营业成本多少，不替公司算。
    """
    filings, why, asked = list(filings), asks_why(query.raw), _way_asked(query)
    # 「核心本地商业收入占比」没报占比，少找它一样（plain.sold）：照表里的名字重新切词的时候，不再把它找回来。
    # 「iPhone 销量」改找出货量（plain.delivered）的，出货量要一直带着：只剩「iPhone」，找来的是它卖了多少钱。
    before, kept = _part(query, found.part), [forms[0] for _weight, forms in groups]
    left_out = {forms[0] for _weight, forms in before if not any(forms[0] in one for one in kept)}
    instead = [(weight, forms) for weight, forms in groups if not any(set(forms) & set(one) for _weight, one in before)]
    told = (_telling(rows, _listed(query, found.part, rows, groups, left_out, instead), found, why, asked)
            for rows in filings)
    if paid := payout.instead(groups):
        return _or_else(told, lambda one: "%" in one.near, (_telling(rows, paid, found, why) for rows in filings))
    if free_cash.asked(groups):
        said = (one if one and _with_number(one.shown) else None for one in told)
        return _or_else(said, bool, (_free_cash(rows, found, why) for rows in filings))
    if debts.asked(groups):
        return (_owed(rows, groups, found, why) for rows in filings)
    if net_cash.asked(groups):
        return (one if one and one.score >= TOLD else _held_and_owed(rows, found)
                for rows, one in zip(filings, told, strict=True))
    if guidance.asked(groups):  # 再往前的，说的那一期已经报过了
        return _or_else((_guided(rows, groups) for rows in filings[:2]), bool, told)
    if ratio := ratios.asked(groups):
        return (_rating(rows, ratio, groups, one, found, why) for rows, one in zip(filings, told, strict=True))
    if costs := results.instead(groups):
        return _or_else(
            told, lambda one: one.score >= TOLD or results.MARGIN.search(one.near),
            (_costing(rows, costs, found, why, asked) for rows in filings))
    return told


def _with_number(shown: Fragment) -> bool:
    """说了是多少。「风险包括……可用的流动资金和自由现金流……」没说。"""
    return any(map(str.isdigit, "".join(shown.quotes or (shown.near,))))


def _or_else(
    told: Iterator[_Read | None], reported: Callable[[Fragment], object], other: Iterable[_Read | None],
) -> Iterator[_Read | None]:
    """told 里有一份报了问的那个数（reported），就是 told；一份都没报的是 other，other 也都没有的还是 told。"""
    read = []
    for one in told:
        read.append(one)
        if one and reported(one.shown):
            return chain(read, told)
    other, passed = iter(other), []
    for one in other:
        passed.append(one)
        if one:
            return chain(passed, other)
    return iter(read)


def _telling(rows: list[dict], groups: Groups, found: Asked, why: bool, asked: int = 0) -> _Read | None:
    """一份财报里讲问的这一块的那一段，从最像在讲它的那一句看起；还有：问的是不是都答了（问为什么的说了原因，问占几成的
    写着几成）。没讲的是 None。

    问的是哪个地方的（「苹果年报 海外」「比亚迪财报 海外收入占比」），公司多半只有一张按地区分收入的表，字面上找不到。
    问各个地区、占几成的给表；问海外怎么样的，没有一句好好讲它时给表。1.4 分的里面，有报美国有多少员工、多少门店的；
    整节讲的就是这个地方的，低一点也行。
    """
    where, names = regions.asked(found.part), results.names(groups)
    told = whole = None
    if names:  # 「各地区收入为什么下降」也是：地区不在这几个词里，在 where 里
        groups = [(groups[0][0], names)]
        whole = results.reported(rows, names, longer=found.longer, why=why)
        if asked and whole and whole.way() * asked <= 0 and (net := results.net(names)):
            # 问「利润为什么跌」，经营利润涨了，跌的是净利润。没说涨跌的还是讲经营利润：那里写着生意怎么了。
            last = results.reported(rows, net, longer=found.longer, why=why)
            whole = last if last and last.way() * asked > 0 else whole
        told = whole and whole.total
    if not names or told is None and metrics(groups):  # 利润表认不出所得税是哪一行的
        told = telling(rows, groups, longer=found.longer, why=why)
    # 表里的一行，不如按地区分的那张表：泡泡玛特「中国内地：零售店……」只是中国的一条渠道。
    one_row = told is not None and (cells := filing_row(told.near.rstrip("；"))) is not None and bool(cells.values)
    # 问亚马逊北美收入，有一句只说涨了 6%，表里写着是多少。问涨了多少的，那一句正好。
    only_grew = told is not None and where is not None and where.sales and not _A_CHANGE.search(
        found.part) and _MONEY.search(told.near) is None
    if where and not (told and not names and not one_row and not only_grew and (
            told.explained or told.score >= SAID and not where.spread) and where.covered(around(rows, told))):
        own = [] if where.spread or where.sales else [row for row in rows if where.titled(row["heading"] or "")]
        here = telling(own, groups, longer=found.longer) if own else None
        if here and here.score >= SAID_THERE:
            rows, told, names, whole = own, here, (), None
        elif (split := regions.telling(rows, where)) and (split.table or not only_grew):
            shown = {"quotes": split.lines, "table": True} if split.table else {
                "near": split.lines[0], "groups": groups}
            full = not why and (split.shares or not where.share)
            return _Read(TOLD, lambda: (_ahead(rows[split.at[0] : split.at[-1] + 1], score=TOLD, **shown), full))
    if told is None:
        return None
    if not asked:
        way = 0
    elif names:
        way = asked * (whole.way() if whole else results.way(rows, told, names))
    else:
        way = asked * movers.way(rows, told, [forms for _weight, forms in written(groups, rows[told.at]["body"])])

    def read() -> tuple[Fragment, bool]:
        every = whole.told() if whole else told
        return _connected(rows, every) if every.more else _ahead(
            [rows[every.at]], near=every.near, under=under(rows[every.at]["body"], every.near, groups),
            score=every.score, groups=groups), every.explained or not why

    return _Read(told.score, read, way)


_A_CHANGE = re.compile("[增涨跌降]|同比|变化|多快")
_MONEY = re.compile(  # 是多少，不是多了多少：「increased $1.5 billion, or 6%」不算
    r"(?<!increased )(?<!decreased )(?<!grew )(?<!declined )(?<!by )(?<!\()[$¥€]\s?\d"
    r"|(?<![$¥€\d.,])\d[\d,.]*+\s?(?:[百千万亿]|[bm]illion)")


def _costing(
    rows: list[dict], costs: Sequence[Sequence[str]], found: Asked, why: bool, asked: int,
) -> _Read | None:
    """没报毛利率的，一份财报里讲营业成本、毛利的那一段（results.instead）。"""
    told = results.costing(rows, costs, longer=found.longer, why=why)
    return told and _Read(told.score, lambda: (_connected(rows, told), told.explained or not why),
                          asked and asked * results.margin_way(told))


def _free_cash(rows: list[dict], found: Asked, why: bool) -> _Read | None:
    """没报自由现金流的，一份财报里算它用的两样（free_cash.instead）。"""
    told = free_cash.instead(rows, longer=found.longer, why=why)
    return told and _Read(told.score, lambda: (
        _connected(rows, told, table=True), bool(told.more) and (told.explained or not why)))


def _rated(ratio: str, told: _Read, why: bool) -> bool:
    """这一段报了整个公司的净利率、负债率是多少；问为什么的，讲了原因也算。英特尔只报了产品那一块的经营利润率，不算。"""
    return told.score >= TOLD and (
        ratios.told(ratio, "\n".join(told.shown.quotes or (told.shown.near,))) or why and told.full)


def _rating(
    rows: list[dict], ratio: str, groups: Groups, one: _Read | None, found: Asked, why: bool,
) -> _Read | None:
    """问净利率、负债率这些的，一份财报里公司自己报的（one）。没报的摆算它用的几行（ratios.instead），前几份里报了的，
    接着摆那一份。报了、没说为什么变的（A 股的净资产收益率是表里的一行），接着摆其中一样为什么变。"""
    if not one or not _rated(ratio, one, why):
        made = ratios.instead(rows, ratio, longer=found.longer, why=why)
        return made and _Read(made.score, lambda: (_connected(rows, made, table=True), made.explained))
    if one.full or not (said := telling(rows, groups, longer=found.longer)) or not (
            because := ratios.because(rows, ratio, longer=found.longer)):
        return one
    return _Read(one.score, lambda: (_connected(rows, said._replace(more=because), table=True), True), one.way)


def _owed(rows: list[dict], groups: Groups, found: Asked, why: bool) -> _Read | None:
    """问有息负债的，一份财报里欠在哪几处、各多少（debts）。公司自己加了总的给那一句。"""
    said = telling(rows, groups, longer=found.longer, why=why)
    if told := debts.instead(rows, said, why=why):
        return _Read(told.score, lambda: (_connected(rows, told, table=True), told.explained or not why))
    return said and _Read(said.score, lambda: (
        _ahead([rows[said.at]], near=said.near, score=said.score, groups=groups), said.explained or not why))


def _held_and_owed(rows: list[dict], found: Asked) -> _Read | None:
    """没报净现金的，一份财报里手上有多少、借了多少（net_cash）。前几份里报了的，接着摆那一份。"""
    told = net_cash.instead(rows, longer=found.longer)
    return told and _Read(told.score, lambda: (_connected(rows, told, table=True), told.explained))


def _guided(rows: list[dict], groups: Groups) -> _Read | None:
    """问指引、展望的，一份财报里公司自己说下一期会是多少的那几行（guidance）。"""
    told = guidance.told(rows, groups)
    return told and _Read(told.score, lambda: (_connected(rows, told), True))


def _connected(rows: list[dict], told: Told, *, table: bool = False) -> Fragment:
    """整个公司的那个数先摆，接着是它为什么变的几句（Told.more）。只拿写着这几句的几段，隔着的不要。

    接着摆的有三行以上是利润表上的（经营利润、净利润两行和中间的几行），已经是一张小表，不用再带上挨着的（table）；里面有
    它自己那一行的，照表里的先后。
    """
    itself = any(at == told.at and told.near in line for at, line in told.more)
    said = told.more if itself else [(told.at, told.near), *told.more]
    return _ahead(
        [rows[at] for at in dict.fromkeys(at for at, _line in said)],
        quotes=tuple(dict.fromkeys(line for _at, line in said)),
        table=table or sum(cells is not None and not cells.reasoned for cells in (
            filing_row(line) for _at, line in told.more)) > 2, score=told.score)


def _in_its_words(rows: list[dict], said: Sequence[business.Said]) -> Fragment:
    """公司自己讲生意的那几句。rows 是这份财报的各段。"""
    return _from_sections(rows, sorted(
        (pair for one in said for pair in zip(one.at, one.lines, strict=True)), key=lambda pair: pair[0]))


def _from_sections(rows: list[dict], told: Iterable[tuple[int, str]], **shown) -> Fragment:
    """一份财报里隔开的几句、几行，拼成一段。told 是（第几段, 那一句），先摆的在前。在不同的小节里的，每段前面写上是哪一
    节：「若违反相关规定，可能会产生不利影响」，不知道是讲哪一种风险的，读不懂。"""
    lines: dict[int, list[str]] = defaultdict(list)
    for at, line in told:
        lines[at].append(line)
    within, names = _sections([(rows[at]["heading"] or "").split(" › ") for at in lines])
    blocks = [{**rows[at], "body": f"{name}\n{rows[at]['body']}"} if name else rows[at]
              for at, name in zip(lines, names, strict=True)]
    quotes = [line for name, own in zip(names, lines.values(), strict=True) for line in (name, *own) if line]
    return replace(_ahead(blocks, quotes=tuple(dict.fromkeys(quotes)), score=TOLD, **shown), heading=within)


def _sections(paths: list[list[str]]) -> tuple[str, list[str]]:
    """几段的标题（一级一级的）：（共同在哪一节下面, 每段前面写哪个小标题）。和前一段在同一节里的不用再写。"""
    above = len(commonprefix(paths))
    own = [path[above:] for path in paths]
    below = len(commonprefix([path[::-1] for path in own]))
    own = [path[:len(path) - below] for path in own]
    # 最后一级就分得开的，只写最后一级。
    last = {tuple(path[-1:]) for path in own}
    names = [" › ".join(path[-1:] if len(last) == len({*map(tuple, own)}) else path) for path in own]
    return " › ".join(paths[0][:above]), [
        "" if at and own[at] == own[at - 1] else name for at, name in enumerate(names)]


def _ahead(rows: list[dict], *, score: float = 0.0, **shown) -> Fragment:
    blocks = [_passage_from_row(row) for row in rows]
    peak = blocks[0]
    return Fragment(
        peak.article_id, peak.title, peak.source_id, peak.published_at, peak.heading or "", peak.lang, peak, blocks,
        score, False, asked=True, **shown,
    )


# —— 语义召回 ——

# 向量这一路取多少块。问到公司时，大部分名额给提到这家公司的文章，少数留给没点名但谈的是同一件事的。
# 交给模型的份量更大时（问库后台 240 段），按份量放大，不然按意思相关、字面没写全的段落进不来。
VECTOR_POOL = 120
VECTOR_OPEN_POOL = 40
# 检索页列的是文章，一篇有一块对得上就够，向量这一路多取一些。
SEARCH_VECTOR_POOL = 240
# 语义分：问题和段落的余弦相似度，以第二近的那块为满分线（一块近乎照抄问题的段落不会把别的都压下去；
# 但不低于最近那块减去带宽），差出 SEMANTIC_BAND 以内的线性给 1～0 分，再远的 0 分。
# 不按名次截断：以前只有前 60 名有分，库到二十万块以后，关键词召回到的段落几乎全是 0 分，排序和摘录又退回只看字面。
# 带宽是余弦的单位，跟着向量模型走。bge-m3 上实测（20 个问题、1100 多段，交叉编码器打相关分）：
# 比第二近低 0.05 以内的段落 87% 相关，低 0.1～0.125 的 62%，低 0.175～0.2 的 40%，低 0.225 以上的不到 10%。
SEMANTIC_BAND = 0.2
# 问库时模型补的要点：放在 expansions 的这个键下；最多用几条，每条取多少块近邻，语义分打几折
# （要点是模型的话，不如问题本身可靠）。
ASPECTS_KEY = "__aspects__"
MAX_ASPECTS = 4
ASPECT_POOL = 60
ASPECT_WEIGHT = 0.85


# 先用 HNSW 索引取这么多倍的近邻，再按范围过滤。留下的不够数，但照这个比例再取四倍就够的，再走一次索引（一次最多
# ANN_MOST 块）；还不够才逐块算距离。
ANN_OVERFETCH = 4
ANN_MOST = 4000


def _vector_filter(scope: Scope, company_ids: list[int] | None) -> tuple[str, dict]:
    where, params = scope_clause(scope)
    if company_ids:
        params["vec_companies"] = company_ids
        where += (
            " AND EXISTS (SELECT 1 FROM article_mentions vm WHERE vm.article_id = a.id"
            " AND vm.company_id = ANY(%(vec_companies)s))"
        )
    return where, params


def _nearest(conn, kind: str, vector: str, pool: int, model: str, skipped: list[str]) -> list[dict]:
    """全库按索引取最近的 pool 块，不管在不在范围里；skipped 是不要的来源。"""
    embeddings.tune_search(conn, pool)
    skip = "AND e.article_id NOT IN (SELECT f.id FROM articles f WHERE f.source_id = ANY(%(ann_skip)s))"
    # 这一句一定要走 HNSW 索引。估价和「整表扫一遍再排」差得不远，加上跳过财报的条件、一次取 960 块时会翻过去，
    # 二十毫秒变成四百多毫秒。关掉排序，先后就只能由索引给；库里没有这个索引时照旧扫一遍再排。
    conn.execute("SET LOCAL enable_sort = off")
    near = conn.execute(
        f"""
        SELECT e.article_id, e.ord, e.text_hash, 1 - (e.embedding <=> %(qv)s::{kind}) AS sim
        FROM chunk_embeddings e
        WHERE e.model=%(embedding_model)s {skip if skipped else ""}
        ORDER BY e.embedding <=> %(qv)s::{kind}
        LIMIT %(ann_pool)s
        """,
        {"qv": vector, "ann_pool": pool, 'embedding_model': model, "ann_skip": skipped},
    ).fetchall()
    conn.execute("SET LOCAL enable_sort = on")
    return near


def _vector_keys(conn, kind: str, vector: str, scope: Scope, limit: int, *, company_ids: list[int] | None = None,
                 model: str | None = None, official: frozenset[str] = frozenset()):
    """范围内和问题最相近的块。

    范围条件不和按距离排序写进同一条查询：HNSW 索引是近似的，带着范围条件走索引会漏；不走索引又要把范围内
    全部向量的距离算一遍，全库 10 万块要 0.5 秒，库越大越慢。（以前文章表的「可见」条件没有统计信息，规划器
    估成只剩 1 篇，总是选后一种；迁移 036 补上了。）所以分两步：先只在向量表上按索引取一批近邻，再查这些文章
    在不在范围里。过滤后不够数（范围很窄：某位作者、某段日期、提到某家公司的文章）再逐块精确算，见下面的写法。
    只问一篇、一个目录或者只在公司财报里找时直接逐块算。official 是公司财报这类来源：范围里没有它们时，取近邻就跳过
    它们的块。问财务的句子近邻里多半是财报，不跳过，剩下的文章不够数，又要退回去把全库算一遍。
    """
    where, params = _vector_filter(scope, company_ids)
    params['embedding_model'] = embeddings.model_name() if model is None else model
    skipped = sorted(official.difference(scope.source_ids))
    if scope.article_id is None and scope.tree_id is None and not official.issuperset(scope.source_ids):
        pool = limit * ANN_OVERFETCH
        while True:
            near = _nearest(conn, kind, vector, pool, params['embedding_model'], skipped)
            allowed = {
                (row['article_id'], row['ord']): row['text_hash']
                for row in conn.execute(
                    f"SELECT x.article_id, x.ord, x.text_hash"
                    " FROM unnest(%(ann_ids)s::bigint[],%(ann_ords)s::int[]) AS k(article_id,ord)"
                    f" CROSS JOIN LATERAL ({_one_embedding_sql('e.text_hash', where)}) x",
                    {**params, 'ann_ids': [row['article_id'] for row in near],
                     'ann_ords': [row['ord'] for row in near]},
                ).fetchall()
            }
            kept = sorted((row for row in near if (row['article_id'], row['ord']) in allowed
                           and row['text_hash'] == allowed[(row['article_id'], row['ord'])]),
                          key=lambda row: -float(row['sim']))
            if len(kept) >= limit:
                return {(row["article_id"], row["ord"]): float(row["sim"]) for row in kept[:limit]}
            # 有的问题近邻里一多半是停用来源和不展示的短帖（「管理层 企业文化」取 960 块，留下的不到 240），范围其实是
            # 全库：退回去逐块算要把二十万块都算一遍，0.6 秒；再走一次索引只要几十毫秒。范围真窄的留下的极少，不白走；
            # 只看提到某家公司的文章时，那几百篇逐块算也就三十毫秒，不必再走。
            if (company_ids or len(near) < pool or len(kept) * ANN_OVERFETCH < limit
                    or pool * ANN_OVERFETCH > ANN_MOST):
                break
            pool *= ANN_OVERFETCH
    params["qv"] = vector
    # 逐块算距离时，向量是不是这块现在的字（md5）只核排在前面的：以前写在条件里，范围内每一块都要读出整段字
    # 算一遍 md5，提到 Costco 的文章有五万块时这一步要六七百毫秒，算距离本身只要五六十毫秒。是不是旧译文的块
    # （current_chunk_sql）同样只核排在前面的，不为它给每一块去翻一次段落表。先按距离取两倍，
    # 核过的够数就停，不够再多取。取到的和每块都核一遍一样：核不过的块本来就不要，排序不变。
    # 先挑出范围内的文章，再逐篇按索引取它们的向量（LATERAL 加 OFFSET 0，规划器不能改连接顺序）。不这样写，
    # 规划器把向量表和段落块表按两列连接估成实际的五倍多，常常整张向量表扫一遍、每块回段落块表查一次：
    # 一个来源几百篇时要六百毫秒，逐篇取二十毫秒。排序的是子查询算出的距离，也用不上 HNSW 索引（近似的，
    # 加上范围条件会漏），这一步要的是范围内精确的最近。
    fetch = max(2 * limit, 64)
    while True:
        rows = conn.execute(
            f"""
            SELECT k.article_id, k.ord, 1 - k.dist AS sim,
                   {current_chunk_sql()} AND {embeddings.fresh_embedding_sql('k')} AS fresh
            FROM (
                SELECT x.article_id, x.ord, x.text_hash, x.dist
                FROM articles a
                CROSS JOIN LATERAL (
                    SELECT e.article_id, e.ord, e.text_hash, e.embedding <=> %(qv)s::{kind} AS dist
                    FROM chunk_embeddings e
                    WHERE e.article_id = a.id AND e.model=%(embedding_model)s
                    OFFSET 0
                ) x
                WHERE {where}
                ORDER BY x.dist
                LIMIT %(vec_fetch)s
            ) k
            LEFT JOIN article_chunks c ON c.article_id=k.article_id AND c.ord=k.ord
            LEFT JOIN articles a ON a.id = k.article_id
            ORDER BY k.dist
            """,
            {**params, "vec_fetch": fetch},
        ).fetchall()
        fresh = [row for row in rows if row["fresh"]]
        if len(fresh) >= limit or len(rows) < fetch:
            return {(row["article_id"], row["ord"]): float(row["sim"]) for row in fresh[:limit]}
        fetch *= 4


def semantic_candidates(
    conn, query: Query, scope: Scope, rows: list[dict], *, pool: int = VECTOR_POOL,
    aspects: list[str] | None = None, aspect_limit: int = MAX_ASPECTS,
    drop: Callable[[dict], bool] | None = None, official: frozenset[str] = frozenset(),
    near: Callable[[], dict[tuple[int, int], float]] | None = None,
) -> tuple[list[dict], dict[tuple[int, int], float] | None]:
    """向量这一路：补上关键词没召回到的段落，再给全部候选算语义分。near 是同样的问题、范围、pool 已经查着的
    nearest_passages。

    aspects：问库时模型补的「要点」（一个好回答该覆盖的几个方面，各写成一句话）。每条要点自己算一次向量、
    取一批近邻，语义分按要点各自折算后打 ASPECT_WEIGHT 折，和问题本身的取大。问题很短（「costco 商业模式」）
    时，讲会员费、讲低毛利的段落离问题本身都不算最近，按要点找才进得来。

    没配向量服务、库里没有向量表、服务连不上时原样返回，语义分是 None：这一次只按字面找了，页面上说一声
    （embeddings.status_note 的 missed）。
    """
    kind = embeddings.ready(conn)
    if kind is None:
        return rows, None
    model = embeddings.model_name()
    vector = embeddings.query_vector(query.raw)
    if vector is None:
        return rows, None
    if embeddings.model_name() != model:
        return rows, None
    company_ids = _companies_asked(query)
    aspect_texts = [text for text in dict.fromkeys((aspects or [])[:aspect_limit]) if text and text != query.raw]
    extra = [(text, embeddings.query_vector(text)) for text in aspect_texts]
    try:
        with conn.transaction():
            sims = _vector_lookup(conn, kind, embeddings.literal(vector), query, scope, rows, pool, company_ids,
                                  model=model, official=official, near=near)
            aspect_sims = [
                _vector_lookup(conn, kind, embeddings.literal(other), query, scope, rows, ASPECT_POOL, company_ids,
                               model=model, official=official)
                for _text, other in extra if other is not None
            ]
    except Exception as exc:  # 向量这一路出错不能拖垮检索：退回只用关键词。
        embeddings.logger.warning("语义召回失败，只用关键词：%s", exc)
        return rows, None
    if embeddings.model_name() != model:
        return rows, None
    have = {(row["article_id"], row["ord"]): row for row in rows}
    found_keys = list(dict.fromkeys([*sims, *(key for found in aspect_sims for key in found)]))
    fetched = {(row["article_id"], row["ord"]): dict(row)
               for row in _rows_for_keys(conn, [key for key in found_keys if key not in have])}
    # 正文几乎没字的块（只有链接、图片文件名），向量就是文章标题和章节标题的向量：标题和问题沾边，它就排在最前，
    # 还会把满分线抬高、把别的块都压下去，卡片和交给模型的原文却只有一串文件名。
    # 这样的块不算语义分（当没算过），关键词照常算。
    known = {key: row for key, row in {**have, **fetched}.items() if not thin_text(row)
             and not (drop is not None and drop(row))}
    sims = {key: sim for key, sim in sims.items() if key in known}
    aspect_sims = [{key: sim for key, sim in found.items() if key in known} for found in aspect_sims]
    filed = {key for key, row in known.items() if row["source_id"] in official}
    scores = _scores_apart(sims, filed)
    for found in aspect_sims:
        for key, value in _scores_apart(found, filed).items():
            scores[key] = max(scores.get(key, 0.0), ASPECT_WEIGHT * value)
    rows = list(rows) + [row for key, row in fetched.items() if scores.get(key, 0.0) > 0]
    return _prefer_translation(rows, _phrases(query)), scores


# 算「正文有没有字」时不算的：链接、图片和附件的文件名，截图的默认名（飞书导出的「截屏2025-06-08 19.36.10.png」、
# 「Screenshot 2024-06-17 at 16.18.55.png」，Stratechery 的「Screen Shot 2017-06-01 at 7.40.43 PM」）。
_NOT_TEXT = re.compile(
    r"https?://\S+|www\.\S+"
    r"|(?:Screen ?Shot|Screenshot|截屏|屏幕截图)\s*\d{4}-\d{1,2}-\d{1,2}(?:\s*at)?\s*\d{1,2}[.:]\d{2}[.:]\d{2}"
    r"(?:\s*[AP]M)?(?:\s*\(\d+\))?(?:\.[A-Za-z]{3,4})?"
    r"|[\w\-.%()（）]+\.(?:png|jpe?g|gif|webp|svg|bmp|heic|pdf|mp4|mov)\b",
    re.IGNORECASE,
)
# _NOT_TEXT 能命中的，正文里一定有下面这些字样之一（转小写后比）。大部分段落一个都没有，就不跑那条正则：
# 它在 Python 里每段要几十微秒，检索一次要对几千个候选段落各算一遍。
_NOT_TEXT_MARKERS = (
    "http", "www.", "screen", "截屏", "屏幕截图",
    ".png", ".jp", ".gif", ".webp", ".svg", ".bmp", ".heic", ".pdf", ".mp4", ".mov",
)
# 忽略大小写时和 ASCII 字母算同一个、转小写后却不是 ASCII 的几个字母（长 s、无点 i、带点 I、开尔文符号）。
# 正文里有它们时照旧跑正则，结果和不加这一步完全一样。
_CASEFOLD_ODD = ("ſ", "ı", "İ", "K")


def _drop_not_text(body: str) -> str:
    """等于 _NOT_TEXT.sub(" ", body)，只是没有那些字样时直接返回原文。"""
    lowered = body.lower()
    if any(marker in lowered for marker in _NOT_TEXT_MARKERS) or any(odd in body for odd in _CASEFOLD_ODD):
        return _NOT_TEXT.sub(" ", body)
    return body


# 汉字按字、英文按词数；数字和单个字母不算（截图名里的日期时刻、「0」这种残留）。
_TEXT_UNIT = re.compile(r"[一-鿿]|[A-Za-z]{2,}")
# 正文去掉上面这些以后不到这么多个字就算没字。
THIN_TEXT_UNITS = 5


def thin_text(row: dict) -> bool:
    """只看正文：章节标题是同一节各块共用的，有的导出把一整段话放进了章节标题，正文只剩图片文件名。"""
    return _body_features(row.get("body") or "")[1]


def _thin(text: str) -> bool:
    """去掉链接和文件名以后的正文不到 THIN_TEXT_UNITS 个字。数到够数就停，不用把整段数完。"""
    count = 0
    for _ in _TEXT_UNIT.finditer(text):
        count += 1
        if count >= THIN_TEXT_UNITS:
            return False
    return True


# —— 段落本身的信息量 ——
# 太短的段落写不下多少东西：一句话的帖子、只剩标题的块、聊天里的一句感叹。BM25 的长度归一本来就偏向短文本，
# 短到只剩问题里那几个词的块，关键词分和语义分都接近满分：线上搜「网络效应」，前十张卡片有三张正文只有一行字
# （「网络效应护城河」），盲评都是 0 分。正文不到这么多字的段落，分数乘 √(字数 / SUBSTANCE_UNITS)：
# 100 字乘 0.71，25 字乘 0.35。24 个问题盲评的 509 段里（2 有料、1 一般、0 没料），不到 60 字的 19 段没有一段
# 「有料」，平均 0.58 分；60～120 字的 30 段平均 1.40，120～200 字的 53 段 1.49，200 字以上的 407 段 1.69。
SUBSTANCE_UNITS = 200
# 英文一个词约合 1.6 个汉字：库里 Stratechery 的中英对照，37 篇译文汉字数和原文词数之比的中位数。
EN_WORD_UNITS = 1.6
# AI 研究报告导出的段落，句末带着一串「(12)」「(13)」引用编号，或者连写成「21212121」：多半是汇编来的定义和
# 常识复述。盲评的 509 段里这样的 11 段，10 段是「一般」。三处以上引用编号、或两处连写编号的段落再乘这个数。
CITED_SUMMARY = 0.8
_EN_WORD = re.compile(r"[A-Za-z]{2,}")
# 跟在句子后面的半角括号编号：「至关重要 (12)。」。全角的「（1）」是列点，表格里的「(245) |」是负数，都不算。
_CITATION = re.compile(
    r"(?<=[一-鿿。；，、”）A-Za-z0-9])\s?\(\d{1,3}(?:\s*[,，-]\s*\d{1,3})*\)(?=\s*(?:[。；，,.;：:\n]|$))"
)
_CITATION_RUN = re.compile(r"(?<!\d)(\d{2})\1{3,}(?!\d)")
# 连写编号至少八位数字连着：没有八位连着的数字就不用跑带回溯引用的 _CITATION_RUN。
_EIGHT_DIGITS = re.compile(r"\d{8}")


def substance(body: str) -> float:
    """段落本身信息量的系数，约 0.13～1：太短的打折（SUBSTANCE_UNITS），像 AI 汇编报告的再打折（CITED_SUMMARY）。

    只看正文，链接和文件名不算字，和 thin_text 一样不看章节标题。
    """
    return _body_features(body or "")[0]


def _units(text: str, enough: float = float("inf")) -> float:
    """多少个字：汉字按字，英文一个词折成 EN_WORD_UNITS 个。光汉字就到 enough 的，英文词不再数。"""
    cjk = len(_CJK.findall(text))
    return cjk if cjk >= enough else cjk + EN_WORD_UNITS * len(_EN_WORD.findall(text))


def _substance(text: str) -> float:
    factor = min(1.0, max(_units(text, SUBSTANCE_UNITS), THIN_TEXT_UNITS) / SUBSTANCE_UNITS) ** 0.5
    # 两种编号都要半角括号或八位连着的数字，没有就不用跑那两条慢正则。
    if ("(" in text and len(_CITATION.findall(text)) >= 3) or (
        _EIGHT_DIGITS.search(text) is not None and len(_CITATION_RUN.findall(text)) >= 2
    ):
        factor *= CITED_SUMMARY
    return factor


# 一段正文的（信息量系数，是不是没字）只跟正文有关。检索一次要给几千个候选段落各算一遍，以前每段一百多微秒，
# 几千段就是半秒多，常常是整次检索里最慢的一步。同一段正文算过就记下来，下次检索直接用。
# 键是正文连同长度算出的 hash，不存正文本身，全库二十多万段也只占几十 MB；超过上限整个清空重来。
_FEATURES: dict[int, tuple[float, bool]] = {}
FEATURES_LIMIT = 400_000


def _body_features(body: str) -> tuple[float, bool]:
    key = hash((len(body), body))
    found = _FEATURES.get(key)
    if found is None:
        text = _drop_not_text(body)
        found = (_substance(text), _thin(text))
        if len(_FEATURES) >= FEATURES_LIMIT:
            _FEATURES.clear()
        _FEATURES[key] = found
    return found


def nearest_passages(
    conn, query: Query, scope: Scope, *, pool: int, official: frozenset[str] = frozenset(),
) -> dict[tuple[int, int], float]:
    """范围里离问题最近的段落和相似度。不用等按词找的那几条查完，可以先查着，再交给 semantic_candidates。"""
    kind, vector = embeddings.ready(conn), embeddings.query_vector(query.raw)
    if kind is None or vector is None:
        return {}
    return _near_keys(conn, kind, embeddings.literal(vector), query, scope, pool, _companies_asked(query),
                      model=embeddings.model_name(), official=official)


def _companies_asked(query: Query) -> list[int]:
    return [term.company_id for term in query.terms if term.kind == "company" and term.company_id is not None]


def _near_keys(conn, kind: str, literal: str, query: Query, scope: Scope, pool: int, company_ids: list[int], *,
               model: str, official: frozenset[str]) -> dict[tuple[int, int], float]:
    written, *filed = _filed_lately(conn, query, scope, _apart(scope, official))

    def look(other, within: Scope, most: int, companies: list[int] | None = None):
        return _vector_keys(other, kind, literal, within, most, company_ids=companies, model=model, official=official)

    # 几处谁也不等谁，同时找。点了公司就只看这家自己的财报：别家财报里同一节写得几乎一样。
    asked = company_ids or None
    reports = [beside(conn, partial(look, within=part, most=pool // FILED_NEIGHBOURS, companies=asked))
               for part in filed]
    unnamed = beside(conn, partial(look, within=written, most=VECTOR_OPEN_POOL)) if asked else dict
    sims = look(conn, written, pool, asked)
    for key, sim in unnamed().items():
        sims.setdefault(key, sim)
    for report in reports:
        sims.update(report())
    return sims


def _vector_lookup(conn, kind: str, literal: str, query: Query, scope: Scope, rows: list[dict], pool: int,
                   company_ids: list[int], *, model: str | None = None, official: frozenset[str] = frozenset(),
                   near: Callable[[], dict[tuple[int, int], float]] | None = None):
    """最近的段落，加上 rows 里每一段的相似度。near 是已经查着的 nearest_passages。"""
    model = embeddings.model_name() if model is None else model
    sims = near() if near else _near_keys(
        conn, kind, literal, query, scope, pool, company_ids, model=model, official=official)
    have = {(row["article_id"], row["ord"]) for row in rows}
    missing = [key for key in have if key not in sims]
    if missing:
        for row in conn.execute(
            f"""
            SELECT x.article_id, x.ord, x.sim
            FROM unnest(%(ids)s::bigint[], %(ords)s::int[]) AS k(article_id, ord)
            CROSS JOIN LATERAL ({_one_embedding_sql(f"1 - (e.embedding <=> %(qv)s::{kind}) AS sim")}) x
            """,
            {'qv': literal, 'ids': [key[0] for key in missing], 'ords': [key[1] for key in missing],
             'embedding_model': model},
        ).fetchall():
            sims[(row["article_id"], row["ord"])] = float(row["sim"])
    return sims


def _one_embedding_sql(columns: str, extra: str = "") -> str:
    """外层 unnest 出来的一个（文章, 块号）k 对应的向量行：这块是现行的，向量按现在的字算（current_embedding_sql），
    再加 extra（检索范围）。放进 CROSS JOIN LATERAL，加 OFFSET 0 不让规划器拆开重排，每个键都按主键直接找到那一行。
    写成普通连接时，规划器常常只拿文章号去查向量表的主键、再逐行比块号：长文一篇几百块，两三千个候选要翻
    一百多万行，四五百毫秒。"""
    return (
        f"SELECT e.article_id, e.ord, {columns}"
        " FROM chunk_embeddings e"
        " JOIN article_chunks c ON c.article_id = e.article_id AND c.ord = e.ord"
        " JOIN articles a ON a.id = e.article_id"
        f" WHERE e.article_id = k.article_id AND e.ord = k.ord AND {embeddings.current_embedding_sql()}"
        f"{' AND ' + extra if extra else ''}"
        " OFFSET 0"
    )


def semantic_scores(sims: dict[tuple[int, int], float]) -> dict[tuple[int, int], float]:
    """相似度换成 0～1 的语义分：和离问题第二近的那块比，差得越少分越高，差出 SEMANTIC_BAND 的为 0。

    每块都按自己的相似度给分，不按名次截断；以最近的块为准，不看绝对值（不同问题、不同模型的尺度不一样）。
    """
    if not sims:
        return {}
    top = sorted(sims.values(), reverse=True)[:2]
    # 满分线取第二近的那块，但不低于最近那块减去带宽：范围很窄、只有一块真正相近时，别的块不会跟着沾光。
    floor = max(top[-1], top[0] - SEMANTIC_BAND) - SEMANTIC_BAND
    # 差得太远的记 0 分（不是没有）：有向量、按意思不相关，挑选时据此把只沾了一两个词的段落筛掉。
    return {key: max(0.0, min(1.0, (sim - floor) / SEMANTIC_BAND)) for key, sim in sims.items()}


def _scores_apart(sims: dict[tuple[int, int], float], filed: set[tuple[int, int]]) -> dict[tuple[int, int], float]:
    """作者文章的语义分只和作者文章比，和库里没有财报时一样。filed 是财报的块，它们和全部一起比。

    财报里一句「存货周转天数从 123 天增加到 201 天」比谁都贴近问题，拿它定满分线，文章的分会整体矮一截，
    够不着门槛的就从结果里消失了。
    """
    scores = semantic_scores({key: sim for key, sim in sims.items() if key not in filed})
    if filed:
        together = semantic_scores(sims)
        scores.update((key, together[key]) for key in filed & sims.keys())
    return scores


def _company_lookup(query: Query, company_id: int | None) -> dict:
    for company in query.companies:
        if int(company["id"]) == company_id:
            return company
    return {}


# —— 打分 ——


class FocusMatcher:
    """只数问到的那几家公司。打分要对几千个候选段落计数，逐字走自动机太慢，这里用预编译正则。

    规则和 CompanyMatcher 一致：中文按字面、同一位置取最长；英文按词边界，短写法区分大小写。
    """

    def __init__(self, companies: list[dict]):
        # 名字 → 哪家公司，和它的排除写法（「烟台苹果」「中美的」里的命中不算，和 CompanyMatcher 同一套）。
        self._lookup: dict[str, tuple[int, Exclusion | None]] = {}
        chinese: list[str] = []
        folded: list[str] = []
        sensitive: list[str] = []
        for company in companies:
            exclude = Exclusion.of(company)
            for text, casefold in iter_alias_specs(company):
                (chinese if _is_cjk(text) else folded if casefold else sensitive).append(text)
                key = text.casefold() if casefold and not _is_cjk(text) else text
                able = exclude if exclude is not None and exclude.may_cover(text) else None
                self._lookup[key] = int(company["id"]), able
        self._names = NameFinder(chinese, folded, sensitive)

    def count(self, text: str) -> dict[int, int]:
        """text 里写到哪几家公司、各几次。"""
        found = self._names.chinese(text), self._names.folded(text), self._names.sensitive(text)
        return self._tally([text], text, found)[0]

    def counts(self, texts: Sequence[str], joined: Letters) -> list[dict[int, int]]:
        """几千段各数一遍，和逐段 count 一样。joined 是这几千段用换行接成的一长串（名字里没有换行，不会有一处跨着
        两段）：一次找完，再按位置分回各段。"""
        return self._tally(texts, joined.text, self._names.at_once(joined))

    def _tally(
        self, texts: Sequence[str], joined: str, found: tuple[Iterator[tuple[int, int]], ...],
    ) -> list[dict[int, int]]:
        out: list[dict[int, int]] = [{} for _ in texts]
        ends = list(accumulate(len(text) + 1 for text in texts))
        lookup = self._lookup.get
        for spans, read_as in zip(found, (str, str.casefold, str), strict=True):
            row, begin, stop = -1, 0, 0
            for start, end in spans:
                while start >= stop:
                    row, begin, stop = row + 1, stop, ends[row + 1]
                known = lookup(read_as(joined[start:end]))
                if known is None:
                    continue
                company_id, exclude = known
                if exclude is None or not exclude.covers(texts[row], start - begin, end - begin):
                    counts = out[row]
                    counts[company_id] = counts.get(company_id, 0) + 1
        return out


_matcher_cache: dict[tuple, object] = {}


def cached_matcher(kind: str, rows: list[dict]):
    """公司表不常变，匹配器按公司表内容缓存，不必每次检索都重建。"""
    key = (kind, (rows if isinstance(rows, CompanyRows) else CompanyRows(rows)).read_as)
    found = _matcher_cache.get(key)
    if found is None:
        if len(_matcher_cache) > 64:
            _matcher_cache.clear()
        found = CompanyMatcher(rows) if kind == "aho" else FocusMatcher(rows)
        _matcher_cache[key] = found
    return found


_LATIN = re.compile(r"[A-Za-z0-9]")


def _form_counter(form: str):
    """返回一个计数函数。中文按字面数，写着字母、数字的不分大小写，那一头要到词边界（coded.bounded）。"""
    lower = form.lower()
    if not _LATIN.search(form):
        return lambda text, _lowered: text.count(form)
    pattern = re.compile(coded.bounded(lower, re.escape(lower)))
    return lambda _text, lowered: len(pattern.findall(lowered)) if lower in lowered else 0


def _counters(term: Term) -> list[tuple[str, Callable[[str, str], int]]]:
    """这个词的每种写法，和数一段话里写了它几次的函数。人名套在别人名字里的（people.around）、牌子和旁边的字凑成别的词的
    （brands.MIXED）不算。"""
    def apart(form: str):
        count, longer = _form_counter(form), [_form_counter(name) for name in people.around(form)]
        return lambda text, lowered: count(text, lowered) - sum(other(text, lowered) for other in longer)

    forms = [form for form in term.forms if form]
    if term.person:
        return [(form, apart(form)) for form in forms]
    # 写着「瑞幸咖啡」就写着「瑞幸」，写着「DeepSeek-R1」就写着「R1」，一处不数成两处。「2025Q3」不是写着「25Q3」。
    counts = [(form, (brands.counter if term.named else _form_counter)(form)) for form in forms]
    return [(form, count) for form, count in counts if not any(
        len(other) < len(form) and has(form, form.lower()) for other, has in counts)]


_REGEX_SPECIAL = re.compile(r"([\\^$.|?*+()\[\]{}])")


def _literal_sql(form: str, column: str, params: dict, key: str) -> str:
    """SQL 里「这段文字原样含有 form」，和 _form_counter 同一个口径。"""
    if not _LATIN.search(form):
        params[key] = form
        return f"strpos({column}, %({key})s) > 0"
    params[key] = coded.bounded(form, _REGEX_SPECIAL.sub(r"\\\1", form))
    return f"({column}) ~* %({key})s"


def _count(text: str, lowered: str, form: str) -> int:
    return _form_counter(form)(text, lowered) if form else 0


def _age_days(published, *, now: datetime | None = None) -> float | None:
    if published is None:
        return None
    if isinstance(published, datetime):
        moment = published if published.tzinfo else published.replace(tzinfo=UTC)
        return max(0.0, ((now or datetime.now(UTC)) - moment).total_seconds() / 86400)
    return None


def _year_of(published) -> int | None:
    if isinstance(published, datetime):
        return published.year
    return None


def score_context(conn, query: Query, rows: list[dict], scope: Scope, company_rows=None) -> ScoreContext:
    """只装载评分上下文；不迁移、写库、配置向量服务或调用模型。"""
    _total, avgdl = _corpus_stats(conn)
    focus_ids = [t.company_id for t in query.terms if t.kind == "company" and t.company_id is not None]
    if scope.company_id is not None and scope.company_id not in focus_ids:
        focus_ids.append(scope.company_id)
    companies = company_rows if company_rows is not None else (load_company_rows(conn) if focus_ids else [])
    deep_names: dict[int, list[str]] = {}
    if query.overview and not focus_ids and rows:
        for item in conn.execute(
            """
            SELECT m.article_id, c.name_zh, c.name_en, c.aliases
            FROM article_mentions m JOIN companies c ON c.id = m.company_id
            WHERE m.article_id = ANY(%s) AND m.depth <> 'passing'
            """, (sorted({row["article_id"] for row in rows}),),
        ).fetchall():
            names = [item["name_zh"], item["name_en"], *(item["aliases"] or [])]
            deep_names.setdefault(item["article_id"], []).extend(n for n in names if n and len(n) >= 2)
    depths = []
    if focus_ids and rows:
        depths = conn.execute(
            "SELECT article_id, company_id, depth FROM article_mentions"
            " WHERE article_id = ANY(%s) AND company_id = ANY(%s)",
            (sorted({row["article_id"] for row in rows}), focus_ids),
        ).fetchall()
    sizes: dict[int, int] = {}
    if rows and TITLE_REACH_CHUNKS:
        # 一篇一次索引探查（主键上的最大块号），不数几千块的长文。
        sizes = {
            item["article_id"]: item["n"]
            for item in conn.execute(
                """
                SELECT k.article_id, m.top + 1 AS n
                FROM unnest(%s::bigint[]) AS k(article_id)
                CROSS JOIN LATERAL (
                  SELECT max(c.ord) AS top FROM article_chunks c
                  WHERE c.article_id = k.article_id AND c.ord < %s OFFSET 0
                ) m
                WHERE m.top IS NOT NULL
                """,
                (sorted({row["article_id"] for row in rows}), TRANSLATION_ORD_BASE),
            ).fetchall()
        }
    mechanism = mechanism_scores(conn, rows) if rows and not query.overview else {}
    return ScoreContext(avgdl, companies, depths, deep_names, sizes=sizes, mechanism=mechanism)


def mechanism_scores(conn, rows: list[dict]) -> dict[tuple[int, int], int]:
    """候选块在 chunk_mechanism 里的分。指纹在这里按候选的正文算（和 mechanism.chunk_hash_sql 同一个式子），
    不在 SQL 里对几万块算 md5；对不上（打分以后重切过）或提示词版本旧的当没打过。"""
    from researchlib.mechanism import PROMPT_VERSION

    keys = sorted({(int(row["article_id"]), int(row["ord"])) for row in rows})
    found = conn.execute(
        """
        SELECT m.article_id, m.ord, m.score, m.chunk_hash
        FROM unnest(%s::bigint[], %s::integer[]) AS k(article_id, ord)
        JOIN chunk_mechanism m ON m.article_id = k.article_id AND m.ord = k.ord
        WHERE m.prompt_version = %s
        """,
        ([k[0] for k in keys], [k[1] for k in keys], PROMPT_VERSION),
    ).fetchall()
    stored = {(item["article_id"], item["ord"]): (item["score"], item["chunk_hash"]) for item in found}
    out: dict[tuple[int, int], int] = {}
    for row in rows:
        key = (int(row["article_id"]), int(row["ord"]))
        if key not in stored or key in out:
            continue
        text = (row.get("heading") or "") + "\n" + (row.get("body") or "")
        if hashlib.md5(text.encode("utf-8")).hexdigest() == stored[key][1]:
            out[key] = int(stored[key][0])
    return out


# 规则 2（设计 3.7）：标题写到的词算进每一段，是因为短文的标题说的就是每一段在讲什么；几十万字的汇编，
# 标题只是个文件名。12 块（约 6,000 字）以内照旧，再长按 12 / 块数递减。0 关掉这条。
TITLE_REACH_CHUNKS = 12


def title_reach(context: ScoreContext, article_id: int) -> float:
    """这篇的标题对每一段还有几成说明力（0～1）。"""
    size = context.sizes.get(article_id, 0)
    if not TITLE_REACH_CHUNKS or size <= TITLE_REACH_CHUNKS:
        return 1.0
    return TITLE_REACH_CHUNKS / size


# 问题点了公司时，这段写到的公司里问到的那几家占多少（按次数）。占一半以上是在讲它；占得少，多半是在讲
# 别家、顺带提到它（「商业模式比人强」讲小米和茅台，提了三次 Costco）。标题写着它的文章，只和标题写着的别家比：
# 那种文章正文常不再点名（「腾讯投资研究」里的一节只写产品名），可是「对拼多多是 Costco+Disney 的思考」里有一段
# 讲的全是迪士尼。标题只拿它打比方、讲的又不是公司表里的哪一家（「用 Costco 的方式开诊所」），段里只数得出
# Costco，讲的还是那家诊所。通篇深入（whole）不能当豁免：一篇写到九家公司，九家都可能记成 whole（文章 90）。
# 系数从 FOCUS_SHARE_FLOOR（一次都没占）线性升到 1（占到 FOCUS_SHARE）。1 关掉这条。
FOCUS_SHARE = 0.5
FOCUS_SHARE_FLOOR = 0.4


def focus_share_factor(
    focus_hits: int, all_counts: Mapping[int, int], focus_ids: Collection[int], *,
    titled: Collection[int] = (), compared: bool = False,
) -> float:
    """titled 是标题在讲的公司，compared 是标题只拿问到的公司打比方。"""
    if FOCUS_SHARE_FLOOR >= 1:
        return 1.0
    rivals = {cid: count for cid, count in all_counts.items() if cid not in focus_ids}
    if any(cid in titled for cid in focus_ids):
        rivals = {cid: count for cid, count in rivals.items() if cid in titled}
    elif compared and not titled and not rivals:
        return FOCUS_SHARE_FLOOR
    others = sum(rivals.values())
    total = focus_hits + others
    if total <= 0:
        return 1.0
    share = focus_hits / total
    if share >= FOCUS_SHARE:
        return 1.0
    return FOCUS_SHARE_FLOOR + (1 - FOCUS_SHARE_FLOOR) * share / FOCUS_SHARE


def _any_of(forms: Collection[str]) -> str:
    """正则里「写成其中哪一种都算」，和 _form_counter 同一个口径。"""
    return "|".join(coded.bounded(form, re.escape(form)) for form in sorted(forms, key=len, reverse=True))


def _beside(query: Query) -> list[tuple[re.Pattern, float]]:
    """问题里挨着写的两个词（「供给侧」「创新」）：段落里也这么挨着写的认法，两个词加起来有多少见。

    写成别的叫法的（「供给端创新」）也算，英文和中文之间空不空一格不管。认法是对着转成小写的段落写的。
    """
    terms = {term.text: term for term in reversed(query.terms)}
    found = [(re.compile(re.escape(term.said.lower())), term.said_idf) for term in query.terms if term.said]
    for pair in dict.fromkeys(query.pairs):
        first, second = (
            _any_of([form.lower() for form in (terms[text].forms if text in terms else [text])]) for text in pair)
        both = re.compile(rf"(?:{first})(?:(?<=[a-z0-9])\s|\s(?=[a-z0-9]))?(?:{second})")
        found.append((both, sum(terms[text].idf for text in pair if text in terms)))
    return found


def _acts_on(query: Query) -> re.Pattern | None:
    """问的是对谁做什么的（「为什么卖美团」「看好腾讯」「学习段永平」）：这个词紧挨着写在名字前面。

    段落里也挨着写的，说的才是这件事；讲闪购「能卖掉的商品」的段落里，「卖掉」和「美团」各写各的。
    """
    names = [form for term in query.terms if term.kind == "company" or term.person for form in term.forms if form]
    if not names:
        return None
    whom = _any_of(names)
    acts = [
        re.escape(form) for term in query.terms if term.kind == "word" and not term.person
        if re.search(rf"{re.escape(term.text)}[了过掉出]?\s*(?:{whom})", query.raw, re.I) for form in term.forms if form
    ]
    return re.compile(rf"(?:{'|'.join(acts)})[了过]?\s*(?:{whom})", re.I) if acts else None


def _newest_first(row: dict) -> tuple:
    when = row.get("published_at")
    return when is None, -when.timestamp() if when else 0.0, -int(row["article_id"]), int(row["ord"])


def score_rows(
    conn,
    query: Query,
    rows: list[dict],
    *,
    scope: Scope,
    company_rows: list[dict] | None = None,
    semantic: dict[tuple[int, int], float] | None = None,
    parameters: ScoreParameters | None = None,
    context: ScoreContext | None = None,
    official: frozenset[str] = frozenset(),
):
    """semantic：{(文章, 块号): 语义分 0～1}。有它时关键词分和语义分按 LEXICAL_WEIGHT 融合，见 fuse_semantic。

    official 是公司财报这类来源，它们另乘 filing_factor。
    """
    # 分一样的，新写的在前。数据库交回来的先后随执行计划变，照着它摆，同一个问题翻到第二页，第一页摆过的又出来一遍。
    rows = sorted(rows, key=_newest_first)
    context = context or score_context(conn, query, rows, scope, company_rows)
    params = parameters or ScoreParameters()
    avgdl = context.avgdl
    focus_ids = [t.company_id for t in query.terms if t.kind == "company" and t.company_id is not None]
    if scope.company_id is not None and scope.company_id not in focus_ids:
        focus_ids.append(scope.company_id)
    focus_rows = [row for row in context.company_rows if int(row["id"]) in focus_ids]
    matcher = cached_matcher("focus", focus_rows) if focus_ids else None
    guarded = {int(row["id"]) for row in focus_rows if company_rules(row).get("needs")}
    commonest = min((t.idf for t in query.terms if t.kind == "company" and t.company_id in focus_ids), default=0.0)
    # 数这段里写到的所有公司，看问到的那家是不是主角（focus_share_factor）。
    others_matcher = (
        cached_matcher("focus", context.company_rows)
        if focus_ids and not query.overview and FOCUS_SHARE_FLOOR < 1 else None
    )
    titled: dict[int, set[int]] = {}  # 这篇的标题在讲哪几家公司
    headlines: dict[str, tuple[str, dict[int, int], bool]] = {}  # 标题 → 讲的是什么，写到问的哪几家，是不是只拿它打比方
    persons = [(id(t), people.spoken(t.forms)) for t in query.terms if t.person]
    firms = [(name, _form_counter(name)) for t in query.terms for name in t.firms]
    things_named = {id(t) for t in query.terms if t.named and not t.person}
    deep_names = context.deep_names
    counters = {
        id(term): _counters(term) for term in query.terms if term.kind != "company"
    }
    depths = {(item["article_id"], item["company_id"]): item["depth"] for item in context.depths}

    group_weight: dict[int, float] = {}
    for term in query.terms:
        if term.group < 0 or term.kind == "expansion":
            continue
        group_weight[term.group] = max(group_weight.get(term.group, 0.0), term.idf * term.weight)
    total_weight = sum(group_weight.values())
    phrases = [t for t in query.terms if t.kind == "phrase"]

    def _about(speech: str) -> bool:
        """这几句话写没写到问的别的词。只问了人名的不算：他随口说的什么都成了「在说这件事」。"""
        low = speech.lower()
        return bool(matcher is not None and matcher.count(speech)) or any(
            counter(speech, low) for term in query.terms if not term.person and term.kind in ("word", "phrase")
            for _form, counter in counters[id(term)]
        )

    # 点了公司，问的就是它的生意；没点的，看意思最近的段落在讲什么。
    factors = (
        MECHANISM_FACTOR if focus_ids or not semantic
        else mechanism_factors(rows, semantic, context.mechanism, official)
    )
    acts = _acts_on(query)
    beside = _beside(query)
    newest = _newest_filings(rows, official) if official else {}
    filed_terms = _inside(query).terms if official else query.terms
    filed_weight = sum(group_weight.get(group, 0.0) for group in {term.group for term in filed_terms})
    tables = bool(focus_ids) and not asks_why(query.raw)
    # 财报里只写着「上升」的一句，讲的可能是排名：没写到问的那样东西（财报里的叫法也算），「上升」「下降」不算写到。
    turns = {term.group for term in filed_terms if official and term.kind != "company" and turned(term.text)}
    said = named(query.snippet_groups(filing=True)) if turns else []
    things = [form.casefold() for _weight, forms in said for form in forms]
    passages: list[Passage] = []
    multipliers: list[float] = []
    texts = [(row.get("heading") or "") + "\n" + (row.get("body") or "") for row in rows]
    joined = Letters("\n".join(texts) if matcher is not None else "")
    asked_in = matcher.counts(texts, joined) if matcher is not None else [{} for _ in rows]
    written_in = others_matcher.counts(texts, joined) if others_matcher is not None else [{} for _ in rows]
    for row, text, company_hits, every in zip(rows, texts, asked_in, written_in, strict=True):
        heading = row.get("heading") or ""
        body = row.get("body") or ""
        lowered = text.lower()
        if any(_count(text, lowered, word) for word in query.excludes):
            continue
        if any(counters[id(phrase)][0][1](text, lowered) == 0 for phrase in phrases):
            continue
        dl = max(len(text), 1)
        norm = params.k1 * (1 - params.b + params.b * dl / max(avgdl, 1))
        title = row.get("title") or ""
        title_lowered = title.lower()
        if title not in headlines:
            # 标题里只拿它打比方的（「用 Costco 的方式开诊所」），不算标题写到它。
            subject = title_subject(title)
            there = matcher.count(subject) if matcher is not None and title else {}
            headlines[title] = (
                subject, there, matcher is not None and subject != title and not there and bool(matcher.count(title)))
        subject, there, compared = headlines[title]
        title_companies = dict(there)
        reach = title_reach(context, row["article_id"])
        for company_id in guarded:
            if (row["article_id"], company_id) not in depths:
                company_hits.pop(company_id, None)
                title_companies.pop(company_id, None)
        filed = title_parts(title) if row["source_id"] in official else None
        if others_matcher is not None and row["article_id"] not in titled:
            titled[row["article_id"]] = set(others_matcher.count(subject)) | {
                cid for cid in focus_ids if depths.get((row["article_id"], cid)) == "title" and not compared
            }
        # 标题列了好几家（「聊茅台、拼多多、苹果」），这一段写的是其中别的一家：标题里那个名字说的不是这一段。
        elsewhere = bool(
            title_companies and not any(company_hits.values()) and len(titled.get(row["article_id"], ())) > 1
            and titled[row["article_id"]].difference(focus_ids).intersection(every)
        )
        if elsewhere:
            title_companies = {}
        if filed is not None:
            # 财报段段讲的都是发它的那家，正文只写「本集团」「我们」：当作写到了一次。
            company_hits = {**dict.fromkeys(title_companies, 1), **company_hits}
        astray = turns if filed is not None and not any(thing in lowered for thing in things) else ()
        score = 0.0
        met: set[int] = set()  # 问到的人、牌子里，这段或者标题写到了的
        matched_groups: set[int] = set()
        title_groups: set[int] = set()  # 只在标题里出现、这段正文没写的词组，覆盖率只算一半
        matched: list[str] = []
        rarest = 0.0  # 写到的词里（公司名、人名不算）最少见的那个
        for term in query.terms if filed is None else filed_terms:
            if term.group in astray:
                continue
            if term.kind == "company":
                tf = company_hits.get(term.company_id, 0)
                title_tf = title_companies.get(term.company_id, 0)
                found_forms = [form for form in term.forms if form and (form in text or form.lower() in lowered)]
            else:
                found_forms = []
                tf = 0
                title_tf = 0
                for form, counter in counters[id(term)]:
                    n = counter(text, lowered)
                    if n:
                        tf += n
                        found_forms.append(form)
                    title_tf += counter(title, title_lowered) if title else 0
            # 人名写到就是写到，不数几次：他自己说的话里，名字多半只在开头或者落款出现一次。
            if term.person:
                tf, title_tf = min(tf, 1), min(title_tf, 1)
            # 标题写到的词，算进这篇每一段的上下文：标题是「腾讯专文」，正文不必句句写腾讯。
            effective_tf = tf + reach * params.title_tf * min(title_tf, 2)
            if effective_tf <= 0:
                continue
            if term.person or term.named:
                met.add(id(term))
            elif term.kind != "company":
                rarest = max(rarest, term.idf)
            score += term.weight * term.idf * effective_tf * (params.k1 + 1) / (effective_tf + norm)
            if title_tf:
                score += reach * params.title_bonus * term.idf * term.weight
            if term.group >= 0:
                if tf > 0:
                    matched_groups.add(term.group)
                else:
                    title_groups.add(term.group)
            matched.extend(found_forms)
        asked_weight = total_weight if filed is None else filed_weight
        if asked_weight > 0:
            own = sum(group_weight[g] for g in matched_groups if g in group_weight)
            from_title = sum(group_weight[g] for g in title_groups - matched_groups if g in group_weight)
            coverage = (own + 0.5 * from_title) / asked_weight
        else:
            coverage = 1.0
        score += params.phrase_bonus * sum(idf for both, idf in beside if both.search(lowered))
        score *= 0.1 + 0.9 * coverage**params.coverage_power

        # 公司：段落里确实谈到了这家公司才算；整篇深入谈的文章再加一点。
        anchor = 1.0
        aside = False
        covered: list[int] = []
        if focus_ids:
            # 文章开头那块正文没再点名、标题点了的，也算写到了这家。
            leading = row["ord"] == _ord_range(row["ord"])[0]
            per_company = {
                cid: company_hits.get(cid, 0) or (1 if leading and title_companies.get(cid) else 0)
                for cid in focus_ids
            }
            covered = [cid for cid in focus_ids if per_company[cid]]
            hits = sum(per_company.values())
            # 问题点了公司，这段没写到它、所在文章也不是专门谈它的（标题或全文深入）：按意思再像，
            # 谈的多半是别家的同类事，排在谈这家公司的段落后面。整篇谈它的文章里没再点名的段落不算。
            if hits == 0 and scope.company_id is None and not met & things_named and (elsewhere or not any(
                depths.get((row["article_id"], cid)) in ("title", "whole") for cid in focus_ids
            )):
                anchor = UNANCHORED
                # 写到了问的别的词、比这家公司还少见的（「英伟达 CUDA」只写了 CUDA），说的还是这件事。
                aside = rarest < commonest
            if query.overview:
                if hits == 0:
                    continue
                # 每家各算各的：这段写到它几次（取对数），乘这篇谈它有多深。只点一家时和以前一样；
                # 点了几家时，一段里顺带列了一串公司名的不会因为总次数多排到前面。
                score = sum(
                    math.log1p(count)
                    * _OVERVIEW_DEPTH[_DEPTH_RANK.get(depths.get((row["article_id"], cid), "passing"), 3)]
                    for cid, count in per_company.items()
                    if count
                )
                coverage = 1.0
            elif hits == 0 and scope.company_id is not None:
                score *= 0.3
            if hits:
                best = min(
                    (_DEPTH_RANK.get(depths.get((row["article_id"], cid), "passing"), 3) for cid in focus_ids),
                    default=3,
                )
                score *= (1.15, 1.1, 1.05, 0.7)[best]
                if others_matcher is not None:
                    anchor *= focus_share_factor(
                        hits, every, focus_ids,
                        titled=titled[row["article_id"]], compared=compared,
                    )
        elif query.overview:
            # 只有作者或日期范围：开头那块最能代表全文；谈到具体公司的段落比套话更有信息量。
            score = float(row.get('overview_weight') or (1.0 / (1 + row['ord'] - _ord_range(row['ord'])[0])))
            if any(name in text for name in deep_names.get(row["article_id"], ())):
                score *= 1.8
            coverage = 1.0
        # 问题点了公司表里没有的牌子（brands）、点了人，也一样：这段和标题都没写到的往后排，他本人在说这件事的往前。
        # 问「阿里云」的，只写到阿里巴巴不算写到。
        his = False
        his_firms = [name for name, count in firms if count(text, lowered) or count(title, title_lowered)]
        matched.extend(his_firms)
        if things_named and not met and query.within.issuperset(covered) or persons and not his_firms and not any(
            person in met for person, _words in persons
        ):
            anchor *= UNANCHORED
        elif persons:
            speech = "\n".join(words(text) for person, words in persons if person in met)
            his = bool(speech) and _about(speech)
            anchor *= SPEAKING if his else 1.0
        if acts is not None and filed is None and acts.search(text):
            anchor *= ACTING
        key = (row["article_id"], row["ord"])
        mechanism = context.mechanism.get(key)
        measured = bool(semantic) and not query.overview and key in semantic
        sem = semantic.get(key, 0.0) if measured else 0.0
        if score <= 0 and sem <= 0:
            continue
        # 段落本身写了多少东西：关键词分和语义分都只管「谈没谈到」，一行字的帖子也能拿满分。
        mult = anchor * (1.0 if filed is not None and _states_a_figure(body) else substance(body))
        if not query.overview:
            # 名人语录在打分时多半算没讲生意。问的就是他怎么说，他说这件事的话不打那个对折。
            mult *= factors.get(None if his and mechanism == 0 else mechanism, 1.0)
        age = _age_days(row.get("published_at"), now=context.as_of)
        lately = RECENT if query.recent else TODAY if query.today else None
        then = query.that_time if filed is None else None
        if then is not None:
            mult *= THAT_TIME if then.covers(row.get("published_at"), text) else OTHER_TIMES
        elif lately and age is not None:
            oldest, newer, days = lately
            mult *= oldest + newer * math.exp(-age / days)
        if filed is not None:
            mult *= filing_factor(query, body, row.get("published_at"), newest.get(series(title)), tables=tables)
        if query.years and then is None:
            # 财报按报告期算年份：2025 年的年报是 2026 年 3 月发的。
            years = filed[1] if filed is not None else (_year_of(row.get("published_at")),)
            if years != (None,):
                mult *= 1.6 if any(year in query.years for year in years) else 0.6
        multipliers.append(mult)
        passages.append(
            Passage(
                article_id=row["article_id"],
                ord=row["ord"],
                heading=heading,
                body=body,
                title=title,
                source_id=row["source_id"],
                published_at=row.get("published_at"),
                score=score,
                matched=list(dict.fromkeys(matched)),
                coverage=coverage,
                lang=row.get("lang") or "",
                anchor=row.get("anchor") or "",
                semantic=sem,
                measured=measured,
                companies=covered,
                mechanism=mechanism,
                aside=aside,
            )
        )
    return fuse_semantic(passages, multipliers, official, full=total_weight)


def _newest_filings(rows: list[dict], official: frozenset[str]) -> dict[tuple[str, str], datetime]:
    """候选里每家公司最近一份财报是哪天发的。招股书和招股书比、问答和问答比：招股书就一份，不因为后来出了财报往后压。"""
    newest: dict[tuple[str, str], datetime] = {}
    for row in rows:
        filed = series(row.get("title") or "") if row["source_id"] in official else None
        published = row.get("published_at")
        if filed is not None and published is not None:
            newest[filed] = max(published, newest.get(filed, published))
    return newest


_FIGURE = re.compile(
    r"\d\s?(?:[%％倍天]|个百分点|(?:百万|十亿|[千万亿])?(?:人民币|美|港)?(?:元|币)|(?:m|b)illion\b)")


def _states_a_figure(body: str) -> bool:
    """财报里带数的一句话：「本公司收入从人民币 13,876.3 百万元增长到 17,172.9 百万元，同比增长 23.8%。」

    短段落打折（substance）是为一句话的帖子、只剩标题的块定的。财报的这种短句就是答案，不打折；
    不然问「上半年收入是多少」，它排在同一份公告的二十几张分地区、分渠道的小表后面。
    """
    return has_sentence(body) and _FIGURE.search(body) is not None


# A 股利润表底下照例写着的一句，什么都没讲。
_SAME_CONTROL = re.compile(r"本期发生同一控制下企业合并的，[^。]*。")


def filing_factor(query: Query, body: str, published, newest, *, tables: bool) -> float:
    """财报段落另乘的系数。

    同一家公司每期财报的同一节几乎一样，只有数不同，字面和意思分不出先后：搜「泡泡玛特 存货周转天数」，2020 到
    2024 年的都排在 2026 年中报前面。没问哪一年、也不是问来龙去脉时，离最近一期越远的压得越低。
    没点公司的、问为什么的（「科大讯飞利润为什么低」），问的是道理（tables 是 False）：一张只有数字的表压一半，和「没讲
    机制」的文章段落（MECHANISM_FACTOR）一样。表格一行写成一句，不带句号；带说明的段落才有。1.6 万段里，表格 88%
    没有句号，说明文字只有 4% 没有。
    """
    factor = 1.0
    if published is not None and newest is not None and not query.years and not query.timeline:
        factor *= 0.6 + 0.4 * math.exp(-max((newest - published).days, 0) / 400)
    if not tables and not has_sentence(_SAME_CONTROL.sub("", body)):
        factor *= 0.5
    return factor


# 讲没讲生意本身（chunk_mechanism 的 0、1、2）乘到段落分上；没打过的块按 None。
# 没讲的（新闻、财报数字、只提一句、闲聊）压一半，讲到一些的略往后，主体在讲机制或原因的不动。模型分得清
# 讲没讲、分不清深浅，所以主要靠 0 档往后压。没打过的按「讲到一些」算，不当成没讲：有译文的英文原文块本来就
# 不打分，林文丰飞书的长文、晚点的新文章还有没打完的，按 0 算会把它们整批压下去（11-20 的 6 题里变差的那一题
# 就是这样）。Zhilin 11-27 在卡片上选的；改回全是 1 就回到只记录、不改排序。概览类问题不乘（score_rows）。
MECHANISM_FACTOR: dict[int | None, float] = {0: 0.5, 1: 0.9, 2: 1.0, None: 0.9}
# 意思最近的这么多段里，没在讲生意的占到 EASE_FROM，那道对折开始放松；占到 EASE_FULL，和讲到一些的一样。
NEAREST = 30
EASE_FROM, EASE_FULL = 0.3, 0.65


def mechanism_factors(
    rows: list[dict], semantic: dict[tuple[int, int], float], mechanism: dict[tuple[int, int], int],
    official: frozenset[str] = frozenset(),
) -> dict[int | None, float]:
    """MECHANISM_FACTOR，「没在讲生意」那道对折看问的是什么。

    问怎么投资、怎么做人的（「什么时候该卖」「本分」「能力圈」），答得最好的本来就没在讲哪门生意：意思最近的三十段里
    六成以上打的是 0 分。照样对折，段永平、芒格讲什么时候卖的几段，就排在碰巧写着「卖」字的收房、退货条款后面。
    问生意的（「加盟为什么赚钱」「网络效应」），三十段里 0 分的只有几段，和以前一样。
    """
    written = ((row["article_id"], row["ord"]) for row in rows if row["source_id"] not in official)
    near = sorted((key for key in written if key in semantic), key=lambda key: (-semantic[key], key))[:NEAREST]
    share = sum(mechanism.get(key) == 0 for key in near) / len(near) if near else 0.0
    ease = min(max((share - EASE_FROM) / (EASE_FULL - EASE_FROM), 0.0), 1.0)
    return {**MECHANISM_FACTOR, 0: MECHANISM_FACTOR[0] + ease * (MECHANISM_FACTOR[1] - MECHANISM_FACTOR[0])}


# 关键词分和语义分的融合权重。同一批样本里，按融合分重排的 NDCG@15：只看关键词 0.85，权重 0.4～0.65 都在
# 0.915～0.926 之间，0.8 掉到 0.90。评判用的交叉编码器本身偏字面（讲网络效应却没写这四个字的段落只给 0.2），
# 取这一段里偏语义的一头。
LEXICAL_WEIGHT = 0.5
# 语义分到这个数，就当作「把问题谈到了」，挑选时不因为没写全搜索词被筛掉。
SEMANTIC_STRONG = 0.6
# 问题点了公司或者人、这段和所在文章都没谈到时，整段的分打这个折。
UNANCHORED = 0.5
# 问题点了人、这段里他本人在说问到的这件事，整段的分乘这个数：搜「段永平 苹果」，他自己怎么说苹果排在别人转述的前面。
SPEAKING = 1.2
# 问的是对谁做什么、这段里这个词也挨着他的名字写的（_acts_on），整段的分乘这个数。
ACTING = 1.2
# 问「最近」的，和问「还卖得动吗」这种眼下的事的（Query.today），旧文章往后排：很久以前登的打几折，今天登的多多少，
# 过多少天多出来的只剩三成七。
RECENT = (0.55, 0.9, 400)
TODAY = (0.8, 0.35, 900)
# 问公司哪一期的数的（Query.that_time），写那一期的文章多乘多少，别的时候写的打几折：「三季度赚了多少」，2022 年写三季度
# 的那一段字字都对得上，说的是另一年。
THAT_TIME, OTHER_TIMES = 1.6, 0.6
# 问两样东西有什么不一样的，「区别、不同、差别、不一样」这一组词的分量。把两家放在一起讲的，常常一个字不提「不同」，
# 别处顺口写着「不同」的倒很多：算足（1）时「开市客和山姆」第一页丢掉讲毛利、会员费差在哪里的三段；不到 0.1，
# 「茅台和五粮液」当面问当面答的那段掉到第八。10 组对比的问法、五种分量在正式库上逐段读过，这个数最好。
DIFFERS_WEIGHT = 0.5


def fuse_semantic(
    passages: list[Passage], multipliers: list[float], official: frozenset[str] = frozenset(), *, full: float = 0.0,
) -> list[Passage]:
    """关键词分按候选里的最高分归一，和语义分加权，再乘回时间加权。分数尺度保持和只用关键词时相近。

    没有语义分时原样返回（只乘时间加权）。靠语义进来的段落覆盖率按语义分算，挑选时不会因为没写全词被筛掉。
    最高分只看作者的文章：拿财报的当尺子，两样分的比重会变，文章之间的先后跟着变。只有财报时才看财报的。
    full 是每个搜索词都写到一次该得的分，最高分不到它的按它归一：一段都没写全时，拿碰上一半的当满分，等于当它写全了。
    搜「护城河变窄」，讲轮胎变窄的一段碰上了少见的「变窄」，以前就排到第二，讲护城河的反而在后面。
    """
    if not any(p.semantic > 0 for p in passages):
        for passage, mult in zip(passages, multipliers, strict=True):
            passage.score *= mult
        return passages
    top = max((p.score for p in passages if p.source_id not in official), default=0.0)
    top = max(top or max(p.score for p in passages), full) or 1.0
    for passage, mult in zip(passages, multipliers, strict=True):
        lexical = passage.score / top
        passage.score = mult * top * (LEXICAL_WEIGHT * lexical + (1 - LEXICAL_WEIGHT) * passage.semantic)
        passage.semantic_hit = passage.semantic >= SEMANTIC_STRONG and passage.coverage < 0.99
        passage.coverage = max(passage.coverage, passage.semantic)
    return passages


_DEPTH_RANK = {"title": 0, "whole": 1, "section": 2, "passing": 3}
# 只问公司时，按这篇谈这家公司的深度（标题、全文、单节、一带而过）给的倍数。
_OVERVIEW_DEPTH = (1.6, 1.4, 1.15, 0.5)


def _passage_from_row(row: dict) -> Passage:
    return Passage(
        article_id=row["article_id"],
        ord=row["ord"],
        heading=row["heading"],
        body=row["body"],
        title=row["title"],
        source_id=row["source_id"],
        published_at=row["published_at"],
        lang=row.get("lang") or "",
        anchor=row.get("anchor") or "",
    )


# —— 挑选 ——


def _interleave(ranked: list[Passage], key, share=None) -> list[Passage]:
    """按 key 分组，各组轮流取；组内保持原来的先后，组按各自最高分排。share(组名) 是这一组每轮取几段，默认 1。"""
    buckets: dict[object, list[Passage]] = defaultdict(list)
    for passage in ranked:
        buckets[key(passage)].append(passage)
    order = sorted(buckets, key=lambda name: max(p.score for p in buckets[name]), reverse=True)
    queues = [(iter(buckets[name]), share(name) if share else 1) for name in order]
    interleaved: list[Passage] = []
    while queues:
        alive = []
        for queue, size in queues:
            taken = 0
            for passage in queue:
                interleaved.append(passage)
                taken += 1
                if taken >= size:
                    break
            if taken >= size:
                alive.append((queue, size))
        queues = alive
    return interleaved


def _bucket_key(passage: Passage, query: Query, sources_by_id: dict) -> object:
    if query.author_intent:
        source = sources_by_id.get(passage.source_id)
        return source.author if source else passage.source_id
    return _year_of(passage.published_at) or 0


# 一篇长文里有很多段都高度相关时（几十万字的研究），每篇 2～3 段的封顶会把它最有料的部分挡在外面。
# 这样的文章封顶放宽到 LONG_ARTICLE_FACTOR 倍；短文照旧。
LONG_ARTICLE_STRONG = 4
LONG_ARTICLE_FACTOR = 3


def article_caps(ranked: list[Passage], per_article: int) -> dict[int, int]:
    """每篇最多取几段。榜首一半分以上的段落，一篇里有 LONG_ARTICLE_STRONG 段以上，就多给名额。"""
    if not ranked:
        return {}
    top = max(p.score for p in ranked)
    strong: dict[int, int] = defaultdict(int)
    for passage in ranked:
        if passage.score >= top * 0.5:
            strong[passage.article_id] += 1
    return {
        article_id: min(per_article * LONG_ARTICLE_FACTOR, max(per_article, count))
        for article_id, count in strong.items()
        if count >= LONG_ARTICLE_STRONG
    }


# 公司财报和作者的文章一起搜时，财报最多占几成。问具体一家公司的事，多半要它的数，给一半；没点公司的问的是道理
# （「商誉减值」「存货跌价」），只给两成。12-22 拿 13,205 篇文章加 215 份财报量过：不设上限时，搜「存货跌价」前 10 条
# 有 8 条是各家财报里同一张跌价准备表，交给模型的 80 段里有 75 段。
OFFICIAL_SHARE = 0.2
OFFICIAL_SHARE_ASKED = 0.5
# 没说要看财报的搜索，一页里公司自己的文件最多几份，一份一段。招股书、投资者问答进库以后（12-25），搜「顺丰 时效件」，
# 第 2 到第 11 条连着十段都是历次问答里说「护城河不断加深」的话，作者讲顺丰的排到第 12 条往后。
OFFICIAL_ON_A_PAGE = 3


def official_ids(sources) -> frozenset[str]:
    """哪些来源是公司财报这类官方文件。"""
    return frozenset(source.id for source in sources if getattr(source, "kind", "") in OFFICIAL_KINDS)


def report_ids(sources) -> frozenset[str]:
    """哪些来源是财报：一期一份，招股书、投资者问答不算。"""
    return frozenset(source.id for source in sources if getattr(source, "kind", "") in REPORT_KINDS)


def official_share(query: Query, scope: Scope | None = None) -> float:
    asked = query.companies or (scope is not None and scope.company_id is not None)
    return OFFICIAL_SHARE_ASKED if asked else OFFICIAL_SHARE


def _views_only(scope: Scope, query: Query, official: frozenset[str]) -> Scope:
    """只问大家怎么看一家公司、某一天在聊什么，或者问哪几位作者：要的是作者的看法，不找财报。

    财报里几乎段段写着公司名，不收窄会占掉「每年取几段」的名额：问茅台时，交给模型的文章段落从 143 段掉到 51 段。
    没点公司、整句照意思找的（「怎么判断一家公司」）问的是道理，财报也不找：以前交给模型的 238 段里有 48 段是
    可口可乐、摩根大通这些公司的财报，占三成的字。
    读者只在财报里找、或者就在这一份财报里找时照旧。
    """
    written = [source_id for source_id in scope.source_ids if source_id not in official]
    views = query.overview or query.author_intent or query.whole and scope.company_id is None
    if not written or scope.article_id is not None or not views:
        return scope
    return replace(scope, source_ids=written)


def _where_to_look(conn, query: Query, scope: Scope, official: frozenset[str]) -> tuple[Scope, bool]:
    """按 _views_only 收窄的范围，和要的那家公司的财报是不是库里没有。"""
    within = _views_only(scope, query, official)
    # 要的是一家公司的财报，库里没有：别家的再像也不是它的，不拿来顶。只在财报里找的照旧。
    lacking = within is scope and len(_apart(scope, official)) > 1 and uncollected(conn, query, official) != ""
    return _apart(scope, official)[0] if lacking else within, lacking


def _viewed(
    conn, query: Query, scope: Scope, official: frozenset[str], looking: tuple[Scope, bool] | None = None, *,
    limit: int, enough: int,
) -> tuple[Scope, list[dict]]:
    """收窄了范围再召回，返回（实际找的范围, 召回的块）。looking 是算好的 _where_to_look。

    只写了一家公司的名字、作者又一篇都没写过它的，财报也找：问库里问到才现取财报的公司（filings.on_request）就是这样。
    """
    within, lacking = looking or _where_to_look(conn, query, scope, official)
    rows = _candidates_apart(conn, query, within, official, limit=limit, enough=enough)
    if not rows and within is not scope and not lacking and query.companies and not query.author_intent:
        return scope, _candidates_apart(conn, query, scope, official, limit=limit, enough=enough)
    return within, rows


def hold_back(items: list, official: frozenset[str], share: float) -> list:
    """检索页的一串结果里，任何一页的财报都不超过 share：多出来的往后挪，不丢，各自的先后不变。"""
    filings = [item for item in items if item.source_id in official]
    if not filings or len(filings) == len(items):
        return items
    rank = {id(item): place for place, item in enumerate(items)}
    waiting, authored = deque(filings), deque(item for item in items if item.source_id not in official)
    placed: list = []
    while waiting and authored:
        shown = len(filings) - len(waiting)
        early = rank[id(waiting[0])] < rank[id(authored[0])]
        room = shown <= share * len(placed)  # 两成就是每 5 条最多 1 条
        placed.append((waiting if early and room else authored).popleft())
    return placed + list(authored) + list(waiting)


def _past_threshold(
    ranked: list[Passage], ratio: float, enough: int, official: frozenset[str] = frozenset(),
) -> list[Passage]:
    """挑选前的门槛。ranked 按分数从高到低。

    低于榜首一定比例的不要。按意思和问题不沾边（算过相似度、在带宽以外）、字面上也没写全的段落不要：多半只是碰上
    一两个常见词，交给模型的资料少一批噪音，分批读的批数也少；没算到向量的段落不受影响。全部词组都命中的段落已经有
    enough 段时，只命中一半以下的就不要了，免得用噪音填满名额。

    作者的文章只和作者的文章比：财报里一张表就写全了搜索词，拿它当榜首、算进「已经有 enough 段」，会把原来能给的
    文章挤到门槛以下。财报除了自己比，还要过全部结果的榜首那一关。
    """
    if not ranked:
        return ranked
    floor = ranked[0].score * ratio
    filings = [p for p in ranked if p.source_id in official]
    if filings and len(filings) < len(ranked):
        authored = [p for p in ranked if p.source_id not in official]
        kept = {id(p) for p in _past_threshold(authored, ratio, enough)}
        kept |= {id(p) for p in _past_threshold(filings, ratio, enough) if p.score >= floor}
        return [p for p in ranked if id(p) in kept]
    ranked = [p for p in ranked if p.score >= floor]
    if any(p.semantic > 0 for p in ranked):
        ranked = [p for p in ranked if not (p.measured and p.semantic <= 0 and p.coverage < 0.99)]
    if sum(1 for p in ranked if p.coverage >= 0.99) >= enough:
        ranked = [p for p in ranked if p.coverage >= 0.5]
    return ranked


def select(
    passages: list[Passage], query: Query, budget: Budget, sources_by_id: dict | None = None,
    *, min_score_ratio: float = 0.12, scope: Scope | None = None,
) -> list[Passage]:
    if isinstance(min_score_ratio, bool) or not 0 <= min_score_ratio <= 0.5:
        raise ValueError("min_score_ratio 必须在 0～0.5 之间")
    ranked = sorted(passages, key=lambda p: (p.score, p.published_at is not None, p.published_at), reverse=True)
    if not ranked:
        return []
    official = official_ids((sources_by_id or {}).values())
    if not query.overview:
        ranked = _past_threshold(ranked, min_score_ratio, max(10, budget.passages // 4), official)
    mixed = any(p.source_id not in official for p in ranked)
    filings_left = int(budget.passages * official_share(query, scope)) if mixed else budget.passages
    # 梳理类按年份摊开，「哪些作者」按作者摊开；问「最近」时不摊年份，免得把旧文章顶上来。
    spread = query.author_intent or ((query.overview or query.timeline) and not query.recent)
    if spread:
        ranked = _interleave(ranked, lambda passage: _bucket_key(passage, query, sources_by_id or {}))
    if query.overview and len(query.companies) >= 2:
        # 只问几家公司（「美的和格力怎么比」）：同时写到几家的、只写到其中一家的轮流取，每一类里仍按年份摊开。
        # 不然被写得最多的那家占满名额：本地副本上「腾讯和网易」交给问库的 240 段里网易只有 3 段。
        # 写到几家的一轮取几段，每家露面的次数大致相同，同时谈到两家的比较段落占一半。
        ranked = _interleave(
            ranked, lambda passage: tuple(passage.companies), share=lambda covered: max(1, len(covered))
        )
    picked: list[Passage] = []
    per: dict[int, int] = {}
    caps = article_caps(ranked, budget.per_article)
    copies = _EvidenceCopies()
    used = 0
    for passage in ranked:
        if per.get(passage.article_id, 0) >= caps.get(passage.article_id, budget.per_article):
            continue
        if picked and used + len(passage.body) > budget.chars:
            continue
        if passage.source_id in official and not filings_left:
            continue
        # 同一段话出现在两篇里（整段引用、没认出来的转发、抄进几篇笔记的同一份资料）只给一次，不占两个名额。
        # 只差开头结尾几个字的也算（Stratechery 几篇里重复的那段引文，后面跟着的链接字样不一样）：
        # 这段八成的字已经在前面挑中的段落里，就不要了。
        if copies.already_seen(passage.body):
            continue
        per[passage.article_id] = per.get(passage.article_id, 0) + 1
        filings_left -= passage.source_id in official
        used += len(passage.body)
        picked.append(passage)
        if len(picked) >= budget.passages:
            break
    return picked


_TEXT_KEY = re.compile(r"[0-9A-Za-z一-鿿]+")
# 一段的字有这么多已经在前面挑中的段落里，就算重复。本地副本上问库后台的 240 段里，一段整个包含在另一段里、
# 或八成相同的约占 3%，「aggregation theory」占两成多。
REPEAT_SHARE = 0.8
# 按 50 个字一片比：同一段话（抄过去、转发、引文）连着几十个字都一样；只是用了几句相同的套话、
# 前后顺序不同的两段，50 个字的片很少对得上，不算重复。切成 10 个字一片时，检索评测语料里用同一批句式拼成的
# 相关段落被当成重复丢掉，召回率掉了一半以上。
_SHINGLE = 50


def _text_key(body: str) -> str:
    text = "".join(_TEXT_KEY.findall(body or "")).lower()
    return text if len(text) >= 30 else ""


def _shingles(key: str) -> set[str]:
    """归一后的正文按 _SHINGLE 个字一片切开，每个起点一片，全留。

    以前按 hash 留四分之一的片：Python 的字符串 hash 每次启动都不一样，同一个问题重启前后交给模型的段落会不同；
    短段落的片少，留下哪几片全凭运气，测试 400 个 PYTHONHASHSEED 里有 22 个对不上。全留就是准确的重合比例。
    """
    if not key:
        return set()
    return {key[i : i + _SHINGLE] for i in range(len(key) - _SHINGLE + 1)}


class _EvidenceCopies:
    """只与数字、单位及涨跌方向一致的证据去重；不同数据的相同模板不能互相盖掉。"""

    def __init__(self):
        self.keys: set[tuple] = set()
        self.covered: dict[tuple, set[str]] = defaultdict(set)
        # 不管写着哪些数，收过的字。字都没见过的不必去认数，认数比比字慢得多；先放在 _unread，用得上了再认。
        self._texts: set[str] = set()
        self._pieces: set[str] = set()
        self._unread: list[tuple[str, str, set[str]]] = []

    def already_seen(self, body: str) -> bool:
        key = _text_key(body)
        if not key:
            return False
        pieces = _shingles(key)
        if key in self._texts or self._covers(pieces, self._pieces):
            for text, known, parts in self._unread:
                facts = numeric_signature(text)
                self.keys.add((known, facts))
                self.covered[facts].update(parts)
            self._unread.clear()
            facts = numeric_signature(body)
            if (key, facts) in self.keys or self._covers(pieces, self.covered[facts]):
                return True
        self._texts.add(key)
        self._pieces.update(pieces)
        self._unread.append((body, key, pieces))
        return False

    @staticmethod
    def _covers(pieces: set[str], seen: set[str]) -> bool:
        return len(pieces) >= 4 and len(pieces & seen) >= REPEAT_SHARE * len(pieces)


def _distinct_passages(items: list[Passage], limit: int) -> list[Passage]:
    """按分数顺序取前几块，和已取的块一字不差、或整块包含在里面（反过来也算）的跳过。"""
    kept: list[Passage] = []
    keys: list[tuple[str, tuple]] = []
    for passage in items:
        key = _text_key(passage.body)
        facts = numeric_signature(passage.body)
        if key and any(facts == prior and (key in other or other in key) for other, prior in keys):
            continue
        kept.append(passage)
        if key:
            keys.append((key, facts))
        if len(kept) >= limit:
            break
    return kept


def _scope_for_question(scope: Scope, query: Query, sources) -> Scope:
    """显式「只问这篇」保持读者选定的文章。没指定文章时，问题里的作者才收窄来源。"""
    if scope.article_id is not None or not query.authors or not scope.source_ids:
        return scope
    narrowed = [source.id for source in sources if source.author in query.authors and source.id in scope.source_ids]
    return replace(scope, source_ids=narrowed)


def retrieve(
    conn,
    question: str,
    scope: Scope,
    sources,
    *,
    purpose: str = "llm",
    preset: bool = False,
    expansions: dict[str, list[str]] | None = None,
    limit: int | None = None,
    budget: Budget | None = None,
    aspect_limit: int = MAX_ASPECTS,
    by_author: bool = False,
    narrow: bool = True,
    drop: Callable[[dict], bool] | None = None,
) -> Retrieval:
    """sources 是已启用来源，用来从问题里认作者。scope 是页面或接口给的显式范围。

    后面五个给问库的几种问法用（ask_gather）：budget 自己定份量（只问一篇时，超过它的按问题在这一篇里挑）；
    aspect_limit 多找几个方面；by_author 按作者轮流取；narrow=False 时句子里写到作者名字也不只找这位作者的（读者
    拿来挑毛病的那句话里常有）；drop 说不要的段落不进候选（拿一句原文去别处找时，这句自己和它的转载分数最高，会把
    别的都压到门槛以下）。
    """
    set_by_caller = budget is not None
    budget = budget or BUDGETS.get(purpose, BUDGETS["llm"])
    if limit:
        budget = Budget(limit, max(budget.chars, limit * 900), budget.per_article)
    company_rows = load_company_rows(conn)
    # 模型补的要点不是检索词，只拿来按意思找（见 semantic_candidates），不进 analyze。
    aspects = [str(text) for text in (expansions or {}).get(ASPECTS_KEY) or [] if str(text).strip()]
    words = {key: value for key, value in (expansions or {}).items() if key != ASPECTS_KEY} or None
    # 只问一篇、一个目录的，没有词能找（「为什么贵」）就从头读。
    whole_library = scope.article_id is None and scope.tree_id is None
    query = analyze(
        conn, question, sources, company_rows=company_rows, expansions=words, topical=whole_library)
    # 明确的按日概览仍按日期取文章；内容词零命中不能据此改成概览。
    if (scope.date_from or scope.date_to) and re.fullmatch(
        r"(?:这一天|当天|这天)(?:大家)?(?:都)?在聊(?:什么|啥)[？?。!！\s]*", query.raw
    ):
        query = preset_query(query)
    # 语义检索只用在有具体内容的问题上：「汇总这一天」「帮我总结」这类没有可比的语义。
    semantic_ok = not preset and any(t.kind in ("word", "phrase") for t in query.terms)
    semantic_only = semantic_ok and not any(t.df > 0 for t in query.terms if t.kind in ('word', 'phrase'))
    if preset:
        query = preset_query(query)
    else:
        # 问库是自然语言：库里一次都没出现过的词（「在聊」之类）对召回没用，还会让覆盖率永远凑不满。
        kept = [t for t in query.terms if t.kind != "word" or t.df > 0]
        if len(kept) != len(query.terms):
            content = [t for t in kept if t.kind in ("word", "phrase")]
            if content or not semantic_ok:
                query = replace(query, terms=kept, overview=not content)
    if by_author:
        query = replace(query, author_intent=True)
    # 只认出一家公司名的，和检索页一样按意思排：AI 读的就是读者搜到的那些。几家的照旧按公司轮流取（select）。
    sought = _about_business(query, scope) if not preset and len(query.companies) == 1 else query
    semantic_ok = semantic_ok or sought is not query
    effective = _scope_for_question(scope, query, sources) if narrow else scope
    meant = _meant(sought, scope, effective)
    sources_by_id = {source.id: source for source in sources}
    if scope.article_id is not None:
        return _retrieve_article(
            conn, query, effective, budget, purpose=purpose, semantic_ok=semantic_ok, aspects=aspects,
            strict=set_by_caller,
        )
    if scope.tree_id is not None:
        # 一个目录下往往就几篇长文：每篇封顶放宽，不然最长那篇只能进两三段。
        budget = replace(budget, per_article=max(budget.per_article, TREE_PER_ARTICLE))
    official = official_ids(sources)
    per_channel = min(CANDIDATES, max(400, budget.passages * 8))
    if semantic_ok and not sought.overview and embeddings.ready(conn):
        # 问题（和要点）的向量在后台先算，和下面关键词召回的几条 SQL 同时进行。
        for text in [meant.raw, *aspects[:aspect_limit]]:
            embeddings.prefetch_query_vector(text)
    effective, rows = _viewed(
        conn, query, effective, official, limit=per_channel, enough=budget.passages * 6)
    if semantic_only:
        # 正文块词频不包含文章标题；只保留实际命中内容词的标题证据，不保留公司概览。
        rows = [row for row in rows if any(
            _count(row.get('title') or '', (row.get('title') or '').lower(), form)
            for term in query.terms if term.kind in {'word', 'phrase'} for form in term.forms if form
        )]
    if drop is not None:
        rows = [row for row in rows if not drop(row)]
    semantic: dict[tuple[int, int], float] | None = {}
    if semantic_ok and not sought.overview:
        rows, semantic = semantic_candidates(
            conn, meant, effective, rows, pool=max(VECTOR_POOL, budget.passages), aspects=aspects,
            aspect_limit=aspect_limit, drop=drop, official=official,
        )
    rows = without_reports(conn, rows)
    scored = score_rows(
        conn, sought, rows, scope=effective, company_rows=company_rows, semantic=semantic, official=official,
    )
    picked = select(scored, sought, budget, sources_by_id, scope=effective)
    # 具体内容在当前范围没有词汇或语义证据时，保持无证据。
    # 概览意图已在 analyze / preset_query 中确定，不能因召回为空而丢掉问题里的内容条件。
    if purpose in CONTEXT_PURPOSES:
        # 快答的资料要一次读完：只问一个目录时前后文也按全库的比例给，不多占。
        wide = scope.tree_id is not None and purpose != "fast"
        extra = budget.chars * (TREE_CONTEXT_SHARE if wide else CONTEXT_SHARE)
        attach_context(conn, picked, int(extra), span=2 if scope.tree_id is not None else 1)
    found = Retrieval(picked, query.companies, query.authors, effective, query.highlight_terms(), query, len(rows))
    if scope.tree_id is not None:
        found.outline = tree_titles(conn, effective)
        found.outline_label = "这个目录下的文章"
    return found


# 交给模型的用途才补前后文；检索页和「相关原文」列表只给命中的那一块。
CONTEXT_PURPOSES = frozenset({"llm", "deep", "fast"})
# 全库提问时，前后文最多再占预算的这么多；只问一篇或一个目录时多给。
CONTEXT_SHARE = 0.3
TREE_CONTEXT_SHARE = 0.6
TREE_PER_ARTICLE = 12
# 只问一篇：全文在这个字数以内就整篇给，超过就按问题定位。
CHAR_BUDGET_ARTICLE = 60000
# 快答只问一篇：这个字数以内整篇给（加上每块的题头仍然一次读得完），超过就按问题定位、连前后文一共这么多字。
FAST_ARTICLE_CHARS = 30000
# 只问一篇时页面上「相关原文」最多列这么多块。交给模型的不按块数截，只按字数。
DISPLAY_ARTICLE_CHUNKS = 40
# 只问一篇又没有具体问题（「概括这篇」）、后台分批读时，最多读这么多字，按原文顺序。
DEEP_ARTICLE_CHARS = 240000
# 只问一篇时按问题定位：命中的块先占这个比例的预算，剩下的给前后文。
ARTICLE_PICK_SHARE = 0.5


def _retrieve_article(
    conn, query: Query, scope: Scope, budget: Budget, *, purpose: str, semantic_ok: bool,
    aspects: list[str] | None = None, strict: bool = False,
) -> Retrieval:
    """只问这一篇。短文整篇按原文顺序给；长文按问题在这篇里检索，命中的块连同前后文按原文顺序给，再附上章节目录。

    strict：就按 budget 给，装不下就算长文。不然多少算长文按用途定。
    """
    rows = _article_rows(conn, scope)
    total = sum(len(r["body"]) for r in rows)
    outline = list(dict.fromkeys(r["heading"] for r in rows if r.get("heading")))
    terms = query.highlight_terms()

    def in_order(limit_chars: int, limit_count: int | None) -> list[Passage]:
        picked: list[Passage] = []
        used = 0
        for r in rows:
            if picked and ((limit_count and len(picked) >= limit_count) or used + len(r["body"]) > limit_chars):
                break
            used += len(r["body"])
            picked.append(_passage_from_row(r))
        return picked

    def result(picked: list[Passage], whole: bool) -> Retrieval:
        found = Retrieval(picked, query.companies, query.authors, scope, terms, query, len(rows), whole=whole)
        if not whole:
            found.outline = outline
            found.outline_label = "这篇的章节"
        return found

    # 页面列表才按块数截。交给模型的以前也截在 40 块（两万多字），两万到六万字的文章后半篇模型读不到，
    # 还被当成全文、不附章节目录，问到后半篇的内容就答「没有」。
    count = None if purpose in CONTEXT_PURPOSES else DISPLAY_ARTICLE_CHUNKS
    whole_chars = budget.chars if strict else FAST_ARTICLE_CHARS if purpose == "fast" else CHAR_BUDGET_ARTICLE
    if total <= whole_chars and not (strict and len(rows) > budget.passages):
        picked = in_order(whole_chars, count)
        return result(picked, len(picked) == len(rows))
    if query.overview:
        # 没有具体问题：后台分批读时按原文顺序读到上限，页面上先列开头；快答只读开头一次读得完的那些，附章节目录。
        if purpose == "deep":
            picked = in_order(DEEP_ARTICLE_CHARS, None)
        else:
            picked = in_order(whole_chars, count)
        return result(picked, len(picked) == len(rows))
    candidates = _candidates(conn, query, scope, limit=2000, enough=2000)
    semantic: dict[tuple[int, int], float] | None = {}
    if semantic_ok:
        candidates, semantic = semantic_candidates(
            conn, query, scope, candidates, pool=max(VECTOR_POOL, budget.passages), aspects=aspects,
        )
    scored = score_rows(conn, query, candidates, scope=scope, semantic=semantic)
    chars = whole_chars if strict or purpose == "fast" else max(budget.chars, CHAR_BUDGET_ARTICLE)
    local = Budget(budget.passages, int(chars * ARTICLE_PICK_SHARE), budget.passages)
    picked = select(scored, query, local, {})
    if not picked:
        # 具体问题没有定位到证据。把开头当成命中会向侧栏送出最多 40 段无关材料并启动整合。
        return result([], False)
    if purpose in CONTEXT_PURPOSES:
        attach_context(conn, picked, chars - sum(len(p.body) for p in picked), span=2)
    picked.sort(key=lambda p: p.ord)
    return result(picked, False)


def attach_context(conn, picked: list[Passage], extra_chars: int, *, span: int = 1) -> int:
    """给挑中的段落补上同一篇前后各 span 块，按相关度从高到低补，直到用完 extra_chars。

    相邻的块本身也被挑中了就不重复补。原文块、译文块、图片文字块各自只和同类相邻。返回补了多少字。
    """
    if not picked or extra_chars <= 0:
        return 0
    chosen = {(p.article_id, p.ord) for p in picked}
    wanted: dict[tuple[int, int], None] = {}
    for passage in picked:
        low, high = _ord_range(passage.ord)
        for step in range(1, span + 1):
            for ord_ in (passage.ord - step, passage.ord + step):
                if low <= ord_ < high and (passage.article_id, ord_) not in chosen:
                    wanted[(passage.article_id, ord_)] = None
    if not wanted:
        return 0
    bodies = {
        (row["article_id"], row["ord"]): row["body"]
        for row in conn.execute(
            f"""
            SELECT c.article_id, c.ord, c.body
            FROM unnest(%s::bigint[], %s::int[]) AS k(article_id, ord)
            JOIN article_chunks c ON c.article_id = k.article_id AND c.ord = k.ord
            JOIN articles a ON a.id=c.article_id
            WHERE {current_chunk_sql()}
            """,
            ([key[0] for key in wanted], [key[1] for key in wanted]),
        ).fetchall()
    }
    used = 0
    taken: set[tuple[int, int]] = set()
    for passage in picked:
        before: list[str] = []
        after: list[str] = []
        for step in range(1, span + 1):
            for ord_, side in ((passage.ord - step, before), (passage.ord + step, after)):
                key = (passage.article_id, ord_)
                body = bodies.get(key)
                if not body or key in taken:
                    continue
                if used + len(body) > extra_chars:
                    break
                taken.add(key)
                used += len(body)
                side.append(body)
        passage.before = "\n".join(reversed(before))
        passage.after = "\n".join(after)
        if used >= extra_chars:
            break
    return used


def _ord_range(ord_: int) -> tuple[int, int]:
    if ord_ >= OCR_ORD_BASE:
        return OCR_ORD_BASE, 10**9
    if ord_ >= TRANSLATION_ORD_BASE:
        return TRANSLATION_ORD_BASE, OCR_ORD_BASE
    return 0, TRANSLATION_ORD_BASE


def tree_titles(conn, scope: Scope, limit: int = 200) -> list[str]:
    """目录下各篇的标题，按目录次序。"""
    where, params = scope_clause(scope)
    params["tree_limit"] = limit
    rows = conn.execute(
        f"""
        SELECT a.title
        FROM articles a
        LEFT JOIN doc_tree t ON t.article_id = a.id
        WHERE {where}
        ORDER BY (a.id = %(scope_tree)s) DESC, t.ord NULLS LAST, a.id
        LIMIT %(tree_limit)s
        """,
        params,
    ).fetchall()
    return [row["title"] for row in rows if row["title"]]




# —— 检索页：按文章聚合 ——


def _full_match_tsquery(query: Query, params: dict) -> str:
    return _group_tsquery(query, params, only_selective=False, operator="&&", prefix="full")


def rank_articles(
    scored: list[Passage], query: Query, company_rows: list[dict], official: frozenset[str] = frozenset(),
) -> list[ArticleHit]:
    """文章聚合规则与线上检索共用；离线实验不复制另一套排序。"""
    by_article: dict[int, list[Passage]] = defaultdict(list)
    for passage in scored:
        by_article[passage.article_id].append(passage)
    wanted = _wanted(query)
    groups = {t.group for t in wanted.terms if t.group >= 0}
    filed_groups = {t.group for t in _inside(wanted).terms if t.group >= 0}
    company_groups = {t.group for t in query.terms if t.group >= 0 and t.kind == "company"}
    titles = {p.article_id: p.title for p in scored}
    asked = {t.company_id for t in query.terms if t.kind == "company"}
    title_matcher = cached_matcher("focus", [row for row in company_rows if int(row["id"]) in asked]) if asked else None
    hits: list[ArticleHit] = []
    for article_id, items in by_article.items():
        items.sort(key=lambda p: p.score, reverse=True)
        title = titles.get(article_id, "")
        matched_groups = set()
        for term in query.terms:
            if term.group < 0:
                continue
            if any(form in p.matched for p in items for form in term.forms):
                matched_groups.add(term.group)
            elif _title_mentions(term, title, title_matcher):
                matched_groups.add(term.group)
        full = (filed_groups if items[0].source_id in official else groups) <= matched_groups
        # 词没写全、但语义上就是在谈这件事的（「costco 商业模式」→ 讲会员费和低毛利的段落），
        # 问到的公司又确实提到了，也排进前面那一档，页面上标「语义相关」。
        by_meaning = (
            not full
            and company_groups <= matched_groups
            and max(p.semantic for p in items) >= SEMANTIC_STRONG
        )
        # 同一篇里重复的段落只算一次、只摘一次：Stratechery 的引文在正文里又以普通段落出现一遍，
        # 两块一字不差，页面上的两段片段就是同一段话。多留几段备选，见 _fresh_first。
        shown = _distinct_passages(items, CARD_CHOICES)
        score = shown[0].score + 0.3 * sum(p.score for p in shown[1:3])
        first = shown[0]
        hits.append(
            ArticleHit(
                article_id, title, first.source_id, first.published_at, score, full or by_meaning, shown,
                semantic=by_meaning,
            )
        )
    full_hits = sorted((h for h in hits if h.full), key=lambda h: h.score, reverse=True)
    partial_hits = sorted((h for h in hits if not h.full), key=lambda h: h.score, reverse=True)
    if partial_hits:
        best = partial_hits[0].score
        partial_hits = [h for h in partial_hits if h.score >= best * 0.2]
    shown_keys: set[tuple] = set()
    return _fresh_first(full_hits, shown_keys) + _fresh_first(partial_hits, shown_keys)


# 每篇留几段备选：前面的卡片已经摘过的段落，后面的卡片换一段摘。卡片上最多摘两段。
CARD_CHOICES = 6
CARD_PASSAGES = 2


def _fresh_first(hits: list[ArticleHit], shown_keys: set[tuple]) -> list[ArticleHit]:
    """同一段话原样出现在好几篇里，结果页上只摘一次。

    林文丰飞书里同一份资料抄进了几篇笔记，Stratechery 几篇文章里重复同一段引文：本地副本 20 万块正文里
    有 1.8 万块和别的文章一字不差。以前搜「Costco 商业模式」，前三张卡片摘的是同一段话。
    后面的卡片改摘这篇里别的、前面没摘过的段落；这篇命中的段落全是前面摘过的，卡片挪到这一档最后。
    shown_keys 记着已经摘过的段落，跨档沿用。

    这里只认整块一字不差的。两块不一样、页面上截出来的摘录却一样的（相邻两块重叠的那几句、同一段话前后
    多了几个字），由页面按显示出来的字再比一次，换用 spare 里的段落。
    """
    fresh_hits: list[ArticleHit] = []
    repeats: list[ArticleHit] = []
    def identity(passage: Passage):
        key = _text_key(passage.body)
        return (key, numeric_signature(passage.body)) if key else None

    for hit in hits:
        fresh = [p for p in hit.passages if identity(p) not in shown_keys]
        if fresh:
            hit.passages, hit.spare = fresh[:CARD_PASSAGES], fresh[CARD_PASSAGES:]
            fresh_hits.append(hit)
            shown_keys.update(key for p in hit.passages if (key := identity(p)))
        else:
            hit.passages = hit.passages[:CARD_PASSAGES]
            repeats.append(hit)
    return fresh_hits + repeats


def search_articles(
    conn, text: str, scope: Scope, sources, *, limit: int = 20, offset: int = 0, everything: bool = False,
    early: Callable[[Query, str, list[ArticleHit]], None] | None = None,
) -> SearchResult:
    """关键词检索：全部词都命中的文章排前面，其后是只命中一部分的。每篇带最相关的两段原文。

    everything：没有要找的词，这个范围里的都列，新的在前（「昨天讲了什么」）。
    early：这一页定下来就叫一声（切好的词, 交给小模型的问题, 这几篇），各来源的篇数接着数。"""
    company_rows = load_company_rows(conn)
    query = analyze(conn, text, sources, company_rows=company_rows, literal=True, his=_one_author(scope, sources))
    effective = _scope_for_question(scope, query, sources)
    if not query.terms:
        if query.authors or everything:
            return _author_listing(conn, query, effective, limit, offset)
        return SearchResult(0, 0, [], [], query, {})
    official = official_ids(sources)
    query.papers = _papers_wanted(conn, query, effective, official, company_rows)
    query.that_time = _that_time(conn, query, effective, official, company_rows)
    sought = _about_business(query, effective)
    meant = _meant(sought, scope, effective)
    if not sought.overview and embeddings.ready(conn):
        # 问题的向量在后台先算，和下面关键词召回的几条 SQL 同时进行。
        embeddings.prefetch_query_vector(meant.raw)
    # within 是实际找的范围，各来源篇数照旧按读者选的范围数。
    within, rows = _viewed(conn, query, effective, official, limit=2000, enough=2000)
    semantic: dict[tuple[int, int], float] | None = {}
    if not sought.overview:
        rows, semantic = semantic_candidates(
            conn, meant, within, rows, pool=SEARCH_VECTOR_POOL, official=official,
        )
    if effective.article_id is None:
        rows = without_reports(conn, rows)
    scored = score_rows(
        conn, sought, rows, scope=effective, company_rows=company_rows, semantic=semantic, official=official,
    )
    ordered = rank_articles(scored, sought, company_rows, official)
    share = official_share(query, effective) if filings_wanted(query, effective, official) else OFFICIAL_SHARE
    ahead, _within = _filings_ahead(
        conn, query, effective, official, company_rows, alone=query.overview and within is effective)
    top = max((hit.score for hit in ordered), default=1.0)
    own = _own_trades(conn, sources, query, effective, company_rows)
    first = [
        # 卡片上只摘得下一小段，从他说买卖的那一句摘起。
        ArticleHit(one.article_id, one.title, one.source_id, one.published_at, top, True, [
            replace(one.peak, body=one.near + one.peak.body.partition(one.near)[2])], asked=True)
        for one in own
    ] + [
        ArticleHit(filing.article_id, filing.title, filing.source_id, filing.published_at, top, True, [filing.peak])
        for filing in ahead
    ]
    shown = {hit.article_id for hit in first}
    ordered = [hit for hit in ordered if hit.article_id not in shown]
    full_hits = first + hold_back([h for h in ordered if h.full], official, share)
    partial_hits = hold_back([h for h in ordered if not h.full], official, share)
    ordered = full_hits + partial_hits
    if early:
        early(query, meant.raw, ordered[offset : offset + limit])
    counts = full_match_counts(conn, query, effective)
    # 文章级索引要全部词落在同一处（原文、译文或同一张图）：词分在正文和截图里的那篇数不到，
    # 列表里却算全部命中。按来源取两边大的，总数就是来源计数之和，上下两个数对得上。
    # 语义相关的排在全部命中那一档，但词没写全，不数，另报。
    by_meaning = sum(1 for hit in full_hits if hit.semantic)
    listed: dict[str, int] = defaultdict(int)
    for hit in full_hits:
        if not hit.semantic:
            listed[hit.source_id] += 1
    for source_id, number in listed.items():
        counts[source_id] = max(counts.get(source_id, 0), number)
    total = sum(counts.values())
    return SearchResult(
        total=total,
        partial=len(partial_hits),
        hits=ordered[offset : offset + limit],
        terms=query.highlight_terms(),
        query=query,
        counts=counts,
        available=len(ordered),
        semantic=by_meaning,
        scope=effective,
        listed=dict(Counter(counts) + Counter(hit.source_id for hit in full_hits if hit.semantic)),
        by_words=semantic is None,
        asked=meant.raw,
        trades=len(own),
    )


def _title_mentions(term: Term, title: str, matcher: FocusMatcher | None) -> bool:
    """标题里写没写到这个词组。和数段落时同一套规则：公司按别名数，英文按词边界。

    以前按子串找：「COST」（开市客的代码）算进了标题「The Cost of AI」，「DIS」算进了「Disruption」，
    没提这家公司的文章被当成问到的公司已经命中，排进前面那一档、标「语义相关」。
    """
    if not title:
        return False
    if term.kind == "company":
        return matcher is not None and matcher.count(title_subject(title)).get(term.company_id, 0) > 0
    lowered = title.lower()
    return any(_count(title, lowered, form) for form in term.forms if form)


def full_match_counts(conn, query: Query, scope: Scope) -> dict[str, int]:
    """全部词组都命中的文章数，按来源分。用文章级全文索引，库再大也只是一次索引交集。

    有引号或排除词时分两步：先照上面那样把候选文章算成一张小表，再逐篇翻它自己的块核对。两步写死，不交给
    规划器排：这几个条件连写在一条 WHERE 里时，一万多篇的库上它有时把文章级索引那一路放进嵌套循环的内层，
    每个候选各查一遍（「"广告加载率" -腾讯」3 到 5 秒）；有时又拿整张块表做哈希连接，每块正文都过一遍
    （「Apple -回购」1.7 秒）。见 docs/retrieval.md「引号和排除词的篇数」。
    """
    query = _wanted(query)
    params: dict = {}
    word_groups = Query(**{**query.__dict__, "terms": [t for t in query.terms if t.kind != "company"]})
    tsq = _full_match_tsquery(word_groups, params) if word_groups.terms else ""
    company_ids = [t.company_id for t in query.terms if t.kind == "company" and t.company_id is not None]
    where, scope_params = scope_clause(scope)
    params.update(scope_params)
    conditions = [where]
    checks: list[str] = []
    if tsq:
        conditions.append(_article_match(tsq, ocr=True))
    for index, company_id in enumerate(company_ids):
        params[f"cnt_company_{index}"] = company_id
        conditions.append(
            f"EXISTS (SELECT 1 FROM article_mentions cm WHERE cm.article_id = a.id"
            f" AND cm.company_id = %(cnt_company_{index})s)"
        )
    # 数精确引文时，逐字命中和不含排除词必须同时落在一个仍有效的块上。
    # 否则会拿被排除的「ROE:」和另一块只有「ROE」的释义拼成一次命中。
    # 子查询末尾的 OFFSET 0 不让规划器把它拉平成连接：每个候选只按主键翻自己的块，翻到一块合格的就停。
    # 块里有没有这几个词写成函数 ts_match_vq，不写 @@：写 @@ 时规划器会给每个候选各扫一遍块的全文索引
    # （「"毛利率"」2,541 个候选各扫出 9,683 块，4.4 秒）。
    chunk_text = "coalesce(xc.heading, '') || chr(10) || xc.body"
    eligible = ["xc.article_id = a.id", current_chunk_sql("xc")]
    for index, word in enumerate(query.excludes):
        literal = _literal_sql(word, chunk_text, params, f"cnt_exclude_{index}")
        eligible.append(f"NOT ({literal})")
    passage_sql = "SELECT 1 FROM article_chunks xc WHERE " + " AND ".join(eligible)
    for index, phrase in enumerate(_phrases(query)):
        words = _form_tsquery_sql([phrase], params, f"cnt_quote_words_{index}")
        literal = _literal_sql(phrase, chunk_text, params, f"cnt_quote_{index}")
        checks.append(f"EXISTS ({passage_sql} AND ts_match_vq(xc.search_tsv, {words}) AND {literal} OFFSET 0)")
    if query.excludes and query.terms:
        by_group: dict[int, list[str]] = defaultdict(list)
        company_groups: set[int] = set()
        for term in query.terms:
            if term.group >= 0 and term.kind != "phrase":
                by_group[term.group].extend(form for form in term.forms if form)
                if term.kind == "company":
                    company_groups.add(term.group)
        for group, forms in sorted(by_group.items()):
            if not forms:
                continue
            if group in company_groups:
                # 公司别名按字面找（和段落里数公司同一个口径），切词不一定切得出短别名。
                # 这一篇已由 article_mentions 筛过，只在它自己的块里找。
                written = " OR ".join(
                    _literal_sql(form, chunk_text, params, f"cnt_clean_{group}_{index}")
                    for index, form in enumerate(forms)
                )
                words_match = f"({written})"
            else:
                words_match = f"ts_match_vq(xc.search_tsv, {_form_tsquery_sql(forms, params, f'cnt_clean_{group}')})"
            titled = " OR ".join(
                _literal_sql(form, "coalesce(a.title, '')", params, f"cnt_title_{group}_{index}")
                for index, form in enumerate(forms)
            )
            checks.append(f"EXISTS ({passage_sql} AND (({titled}) OR {words_match}) OFFSET 0)")
    if not tsq and not company_ids:
        return {}
    found = f"FROM articles a WHERE {' AND '.join(conditions)}"
    if checks:
        sql = (
            f"WITH found AS MATERIALIZED (SELECT a.id, a.source_id, a.title, a.content_hash {found})"
            f" SELECT a.source_id, count(*) AS n FROM found a WHERE {' AND '.join(checks)} GROUP BY a.source_id"
        )
    else:
        sql = f"SELECT a.source_id, count(*) AS n {found} GROUP BY a.source_id"
    rows = conn.execute(sql, params).fetchall()
    return {row["source_id"]: int(row["n"]) for row in rows}


def _author_listing(conn, query: Query, scope: Scope, limit: int, offset: int) -> SearchResult:
    where, params = scope_clause(scope)
    params.update({"limit": limit, "offset": offset})
    rows = conn.execute(
        f"""
        SELECT a.id, a.title, a.source_id, a.published_at
        FROM articles a WHERE {where}
        ORDER BY a.published_at DESC NULLS LAST, a.id DESC
        LIMIT %(limit)s OFFSET %(offset)s
        """,
        params,
    ).fetchall()
    total = conn.execute(f"SELECT count(*) AS n FROM articles a WHERE {where}", scope_clause(scope)[1]).fetchone()
    hits = [ArticleHit(r["id"], r["title"], r["source_id"], r["published_at"], 0.0, True, []) for r in rows]
    counts = {}
    for row in conn.execute(
        f"SELECT a.source_id, count(*) AS n FROM articles a WHERE {where} GROUP BY a.source_id", scope_clause(scope)[1]
    ).fetchall():
        counts[row["source_id"]] = int(row["n"])
    return SearchResult(int(total["n"]), 0, hits, [], query, counts, available=int(total["n"]))


# [12]，和几种问法的回答里带着原话的 [12「……」]（ask_quotes）。
_CITE = re.compile(r"\[(\d{1,3})(?=\]|「)")


def cited_numbers(answer: str, count: int) -> list[int]:
    found: list[int] = []
    for match in _CITE.finditer(answer or ""):
        number = int(match.group(1))
        if 1 <= number <= count and number not in found:
            found.append(number)
    return found


# —— 按片段列（检索页默认）————————————————————————————————————————————————
# 检索结果的单位从文章改成片段：同一篇里相邻、都相关、同一个章节标题下的一串块。读者要的是专门讲这件事的
# 那部分内容，点了直接到那里（设计见 docs/retrieval.md「检索按片段列」）。打分和段落接口同一套（score_rows），
# 片段的分就用峰值块的分，排序和 level=chunk 一致。「连着讲的加分」盲评过、留出题变差，没上（docs/retrieval.md
# 「检索排序规则的盲评（2026-11-16）」）。

FRAGMENT_SEEDS = 150  # 最多拿这么多块当种子拼片段
FRAGMENT_MAX_BLOCKS = 6
FRAGMENT_KEEP = 0.5  # 相邻的块不低于这一串峰值的这么多，才并进来
FRAGMENT_PER_ARTICLE = 3  # 一篇在列表里最多几个片段，其余收进「这篇还有 N 处」


@dataclass
class Fragment:
    article_id: int
    title: str
    source_id: str
    published_at: object
    heading: str
    lang: str
    peak: Passage
    # 按块号顺序；中间夹着的弱块（不在候选里）也在，score 为 0。只有 _connected 拼的不挨着，也不按块号。
    blocks: list[Passage]
    score: float
    semantic_hit: bool
    more: int = 0  # 这篇还有几处（只在它在列表里的最后一个片段上给）
    # 点名要的那份财报（_filings_ahead）、一个人自己说买卖的话（_own_trades）：固定在最前面，不和别的比分数。
    asked: bool = False
    quotes: tuple[str, ...] | None = None  # 先摆这几行原话，空的从头摆；None 是按搜的词挑
    table: bool = False  # quotes 就是一整张小表，不用再带上挨着的几行
    near: str = ""  # 从这一句看起，groups 是在里面找的词；空的照常从分最高的那一块里挑
    under: tuple[str, ...] = ()  # near 是表格的一行，它归在哪几行下面（topic.under），一起摆
    groups: Groups = ()
    zh: tuple[str, ...] = ()  # quotes 是英文的，配的中文，一条一行
    aside: bool = False  # 没写到问的那样东西（FragmentResult.lacking），只是意思相近
    beyond: bool = False  # 公司自己的文件摆够了几段以后多出来的（_few_official），排在写到它的那几段最后
    said: str = ""  # 靠哪一句短句找来的（_told_elsewhere），空的是直接找到的
    answer: bool = False  # 投资者正好问的就是它，公司答的（_when_asked）
    passing: bool = False  # 公司讲别的业务时写到了问的那样产品（_kept_about），有别的就不用
    leads: bool = False  # 问的就是这个数（_the_number），摆在第一段
    loosely: bool = False  # 问的几样财报没写全，少找了一样（_filings_ahead）

    @property
    def first(self) -> int:
        return self.blocks[0].ord

    @property
    def last(self) -> int:
        """从 first 起挨着的最后一块：阅读页上标出来的是 first 到 last。"""
        return next(
            (one.ord for one, after in pairwise(self.blocks) if after.ord != one.ord + 1), self.blocks[-1].ord)

    @property
    def chars(self) -> int:
        return sum(len(block.body or "") for block in self.blocks)

    @property
    def text(self) -> str:
        return "\n".join(block.body or "" for block in self.blocks)

    @property
    def url(self) -> str:
        return chunk_url(self.article_id, self.first, self.blocks[0].anchor, self.last)


@dataclass
class FragmentResult:
    fragments: list[Fragment]  # 这一页
    total: int  # 列表里一共几个片段（每篇封顶以后）
    articles: int  # 来自几篇
    terms: list[str]
    query: Query | None
    counts: dict[str, int]  # 按来源分的全部命中篇数（来源分面照旧按文章数）
    scope: Scope | None = None
    article_total: int = 0  # 只在一篇里找时：这篇里一共几处
    listed: dict[str, int] = field(default_factory=dict)  # 列表里的片段（aside 的不算）来自各来源的几篇
    asked: str = ""  # 问的是哪件事（_meant），搜索页拿它和原文一起给小模型读
    lacking: str = ""  # 列表末尾那几段（aside）没写到的是什么，都写到了是空的
    partly: tuple[str, ...] = ()  # 那几段里只写着它的哪几个词（_partly）
    others: int = 0  # 列表末尾有几段是这样的
    by_words: bool = False  # 该按意思找的，这一次没找成（向量服务没答上来）
    told: int = 0  # 第一页最后多摆了几段（_told_elsewhere），total 里算着
    trades: int = 0  # 最前面几段是他自己说买卖的（_own_trades），total 里算着


def _lang_group(ord_: int) -> int:
    return _ord_range(ord_)[0]


def filter_passages(scored: list[Passage], query: Query, official: frozenset[str] = frozenset()) -> list[Passage]:
    """和 select 同一套门槛（_past_threshold）。"""
    ranked = sorted(scored, key=lambda p: p.score, reverse=True)
    return ranked if query.overview else _past_threshold(ranked, 0.12, 10, official)


# 译文最高的一块有原文最高那块的几成分，就用译文。
TRANSLATED_ENOUGH = 0.5


def _one_language(passages: list[Passage]) -> list[Passage]:
    """一篇只用一种语言的片段：英文文章原文块和译文块都召回时用译文，图片文字块另算。

    以前哪种分高用哪种。人名的英文写法也找（people.CALLED）以后，写着「Musk」的原文和写着「马斯克」的译文分差不多，
    碰巧原文高一点，摆出来的就是一页英文。译文没写到问的那几个字的（搜「Aggregation Theory」，译文里是「聚合理论」）
    照旧用原文。
    """
    best: dict[tuple[int, int], float] = defaultdict(float)
    for passage in passages:
        key = passage.article_id, _lang_group(passage.ord)
        best[key] = max(best[key], passage.score)

    def used(article_id: int) -> int:
        translated = best.get((article_id, TRANSLATION_ORD_BASE), 0.0)
        return TRANSLATION_ORD_BASE if translated > best.get((article_id, 0), 0.0) * TRANSLATED_ENOUGH else 0

    return [p for p in passages if _lang_group(p.ord) in (OCR_ORD_BASE, used(p.article_id))]


def build_fragments(passages: list[Passage], gap_rows: dict[tuple[int, int], dict] | None = None) -> list[Fragment]:
    """把同一篇里相邻、都相关、同一个章节标题下的块拼成片段，按峰值分排。

    从分最高的块起，往两边接：下一块在候选里、同一语言段、同一章节标题、分数不低于峰值一半就接上；
    隔一块（那块不在候选里或分低）再接一块也行，中间那块的字一并放进片段（gap_rows 给它的正文）。最多 6 块。
    """
    gap_rows = gap_rows or {}
    by_article: dict[int, dict[int, Passage]] = defaultdict(dict)
    for passage in passages:
        by_article[passage.article_id][passage.ord] = passage
    used: set[tuple[int, int]] = set()
    fragments: list[Fragment] = []
    for peak in sorted(passages, key=lambda p: p.score, reverse=True):
        if (peak.article_id, peak.ord) in used:
            continue
        blocks = by_article[peak.article_id]
        group = _lang_group(peak.ord)
        keep = peak.score * FRAGMENT_KEEP

        def fits(ord_: int, peak=peak, blocks=blocks, group=group, keep=keep) -> bool:
            other = blocks.get(ord_)
            # 图片文字块一张图一块，不和别的图拼。
            return (other is not None and group != OCR_ORD_BASE and (peak.article_id, ord_) not in used
                    and _lang_group(ord_) == group
                    and other.heading == peak.heading and other.score >= keep)

        def filler(ord_: int, peak=peak, group=group) -> Passage | None:
            if _lang_group(ord_) != group or (peak.article_id, ord_) in used:
                return None
            row = gap_rows.get((peak.article_id, ord_))
            if row is None or (row.get("heading") or "") != (peak.heading or ""):
                return None
            filled = _passage_from_row(row)
            filled.score = 0.0
            return filled

        run: dict[int, Passage] = {peak.ord: peak}
        for step in (1, -1):
            edge = peak.ord
            while len(run) < FRAGMENT_MAX_BLOCKS:
                nxt = edge + step
                if fits(nxt):
                    run[nxt] = blocks[nxt]
                    edge = nxt
                    continue
                skip = nxt + step
                if len(run) + 2 <= FRAGMENT_MAX_BLOCKS and fits(skip):
                    middle = blocks.get(nxt)
                    if (middle is None or middle.heading != peak.heading or (peak.article_id, nxt) in used
                            or _lang_group(nxt) != group):
                        middle = filler(nxt)
                    if middle is not None:
                        run[nxt] = middle
                        run[skip] = blocks[skip]
                        edge = skip
                        continue
                break
        ordered = [run[key] for key in sorted(run)]
        used.update((peak.article_id, block.ord) for block in ordered)
        fragments.append(Fragment(
            peak.article_id, peak.title, peak.source_id, peak.published_at, peak.heading or "", peak.lang, peak,
            ordered, peak.score, bool(peak.semantic_hit),
        ))
    return fragments


def _gap_keys(passages: list[Passage]) -> list[tuple[int, int]]:
    """候选里隔一块的两块之间那一块（同一篇、同一语言段）：拼片段时要它的正文。"""
    have = {(p.article_id, p.ord) for p in passages}
    keys = set()
    for article_id, ord_ in have:
        middle = ord_ + 1
        if (article_id, ord_ + 2) in have and (article_id, middle) not in have and \
                _lang_group(middle) == _lang_group(ord_):
            keys.add((article_id, middle))
    return sorted(keys)


def _distinct_fragments(fragments: list[Fragment]) -> list[Fragment]:
    """同一段话在几篇里（抄进几篇笔记的同一份资料、引文）只列一次：和前面列过的八成以上重合就不要。"""
    kept: list[Fragment] = []
    copies = _EvidenceCopies()
    for fragment in fragments:
        if not copies.already_seen(fragment.text):
            kept.append(fragment)
    return kept


def seeded_only(fragments: list[Fragment], seed_keys: set[tuple[int, int]]) -> list[Fragment]:
    """只留峰值块是种子的片段。种子旁边补进来、没接上任何种子的块不单独列出，
    不然总数、篇数会把前 150 块以外恰好挨着种子的块算进去，别的前 150 块以外的又不算，口径不一。"""
    return [f for f in fragments if (f.article_id, f.peak.ord) in seed_keys]


def _section_runs(fragments: list[Fragment]) -> dict[int, int]:
    """同一篇、同一章节、块号首尾相接的片段算同一段话：返回 id(片段) → 这段话的编号。

    一节比 6 块长时被切成几个片段（FRAGMENT_MAX_BLOCKS），以前各占一条：搜「Costco商业模式」，
    同一篇笔记的同一节（块 272 到 293）在前 11 条里出了三张标题一样的卡片。图片文字块一张图一块，不算相接。
    """
    runs: dict[int, int] = {}
    by_article: dict[int, list[Fragment]] = defaultdict(list)
    for fragment in fragments:
        by_article[fragment.article_id].append(fragment)
    for group in by_article.values():
        previous: Fragment | None = None
        for fragment in sorted(group, key=lambda f: f.first):
            joined = (
                previous is not None and fragment.first <= previous.last + 1
                and fragment.heading == previous.heading
                and _lang_group(fragment.first) == _lang_group(previous.last) != OCR_ORD_BASE
            )
            runs[id(fragment)] = runs[id(previous)] if joined else len(runs)
            previous = fragment
    return runs


def cap_per_article(
    fragments: list[Fragment], per_article: int = FRAGMENT_PER_ARTICLE, once: Collection[str] = (),
) -> list[Fragment]:
    """每篇最多 per_article 个片段（once 这几个来源的只要一个），各自按分数排位；多出来的数记在它在列表里的最后一个
    片段上。同一段话被切开的几截只列分最高的一截，其余也记进「这篇还有 N 处」。"""
    listed: list[Fragment] = []
    shown: dict[int, list[Fragment]] = defaultdict(list)
    extra: dict[int, int] = defaultdict(int)
    runs = _section_runs(fragments)
    listed_runs: set[int] = set()
    for fragment in fragments:
        run = runs[id(fragment)]
        most = 1 if fragment.source_id in once else per_article
        if run not in listed_runs and len(shown[fragment.article_id]) < most:
            shown[fragment.article_id].append(fragment)
            listed.append(fragment)
            listed_runs.add(run)
        else:
            extra[fragment.article_id] += 1
    for article_id, more in extra.items():
        shown[article_id][-1].more = more
    return listed


# 截图里作者没开口、都是别人在说的（群友、转发的帖子、豆包的回答），排序时打的折。问的就是说话的那个人时不打。
BORROWED_SHARE = 0.6
# 去掉别人说的以后，作者自己的话不到这么多个字的不列：聊天截图里只剩一句「对的」，没有东西可读。
OWN_LEAST = 20


def _own_first(
    conn, sources, query: Query, fragments: list[Fragment], *, inside: bool = False,
) -> list[Fragment]:
    """每一段只留作者自己说的（OwnWords），整段都是别人说的不列；按留下来的字重新算信息量，再按分数排。

    分数是照整块字算的：一张聊天截图里别人说了两百字，作者只回了一句「对的」，搜「酒店」也排得进第一页。
    """
    own = OwnWords(conn, sources, [block for fragment in fragments for block in fragment.blocks], inside=inside)
    kept: list[Fragment] = []
    for fragment in fragments:
        blocks = [
            replace(block, body=body) for block in fragment.blocks if (body := own(block, block.body or "")).strip()
        ]
        if not blocks:
            continue
        peak = next((block for block in blocks if block.ord == fragment.peak.ord), blocks[0])
        mine = replace(fragment, blocks=blocks, peak=peak)
        share = 1.0
        if mine.text != fragment.text:
            if _units(mine.text) < OWN_LEAST:
                continue
            share = _substance(mine.text) / _substance(fragment.text)
        if (names := own.borrowed(peak, peak.body or "")) and not any(name in query.raw for name in names):
            share *= BORROWED_SHARE
        kept.append(replace(mine, score=fragment.score * share))
    return sorted(kept, key=lambda fragment: -fragment.score)


# 没写到问的那样东西、只是意思相近的段落，连写到它的一起最多这么多段，正好一页。写到它的够一页就一段也不列。
ASIDE_UP_TO = 20
# 名字拆成几个词去找的，少见程度不到最少见那个词的这么多的，写没写着都不看：「股份」「食品」到处都是，写着「洋河」
# 「安井」就算写到；「重庆」和「啤酒」差不多常见，「海螺」多半是另一样东西，两个都得有。
TELLING = 2 / 3
# 最多凭两个词认。要三个词都写着的，少写一个的常常一样好：搜「光伏产能过剩」，讲得最清楚的那段摆的是产能和需求两个数，
# 没写「过剩」。三个以上的，写着一个就不分。
TOLD_BY = 2


def _only_asked(query: Query) -> str:
    """问的就是一样东西（公司表里没有的名字、一个词），没写别的话：是什么。「好利来」「方伟怎么看好利来」都是「好利来」。"""
    name = " ".join(without_authors(query.raw, query.authors).split()).strip("「」『』“”\"")
    rest = name
    for form in sorted({form for term in query.terms for form in term.forms}, key=len, reverse=True):
        rest = rest.replace(form, "")
    # 一个词都切不出来的问话（「什么是好公司」）整句照字面找，找的也是它自己，看不出还写了别的。
    return "" if rest.strip() or query_words.ASKS.search(name) else name


@dataclass(frozen=True)
class _Part:
    """问的那样东西拆成几个词去找，其中一个。telling：写着它才算写到了那样东西。"""

    text: str
    telling: bool
    counters: list[tuple[str, Callable[[str, str], int]]]

    def written(self, block: Passage) -> bool:
        """这一块或者标题写着它。"""
        return any(form in block.matched or count(block.title, block.title.lower()) for form, count in self.counters)


def _parts(query: Query) -> list[_Part]:
    terms = [term for term in query.terms if term.group >= 0 and not term.aside]
    rarest = max((term.idf for term in terms), default=0.0)
    return [_Part(term.text, term.idf >= rarest * TELLING, _counters(term)) for term in terms]


def _asked_about(query: Query) -> list[_Part]:
    """一句问话里问的那样东西（Term.named），写着它才算写到了，别的词写没写着都行：「好利来为什么关店」是「好利来」。

    没写别的话的见 _only_asked，不在这里。一起问到了公司的，人名不算：「芒格为什么喜欢开市客」要的是写到开市客的。
    """
    if _only_asked(query):
        return []
    return [
        _Part(term.text, True, [*_counters(term), *((name, _form_counter(name)) for name in term.firms)])
        for term in query.terms if term.named and not (term.person and query.companies)
    ]


def names_him(query: Query) -> Callable[[Fragment], bool] | None:
    """问一个人怎么看的（「董明珠怎么看小米」）：标题、小标题和这几块写没写到他。问的不是这个，是 None。

    只问眼光：「雷军为什么造车」，没写到他的那几段照样讲得出小米为什么造车。
    """
    if not query_words.VIEWED.search(query.raw):
        return None
    ways = [count for term in query.terms if term.person for _form, count in _counters(term)]

    def named(fragment: Fragment) -> bool:
        seen = "\n".join((fragment.title, fragment.heading or "", fragment.text))
        lowered = seen.lower()
        return any(count(seen, lowered) for count in ways)

    return named if ways else None


def _asked_first(query: Query, scored: list[Passage], kept: list[Passage]) -> list[Passage]:
    """写着问的那样东西的排在最前，门槛挡掉的也捡回来。拼片段只拿前面 FRAGMENT_SEEDS 块：问「外婆家为什么衰落」，库里
    写到外婆家的 17 段，照分数排，头一段在第 107。一起问到了公司的（「山姆和开市客」），捡回来以后照分数排：写到公司的
    段落也是要找的。"""
    asked = _asked_about(query)
    told = {id(p) for p in scored if any(part.written(p) for part in asked)} if asked else set()
    if not told:
        return kept
    ranked = sorted(scored, key=lambda p: p.score, reverse=True)
    if query.companies:
        told.update(map(id, kept))
        return [p for p in ranked if id(p) in told]
    return [p for p in ranked if id(p) in told] + [p for p in kept if id(p) not in told]


# 两样东西中间的空格；「Elon Musk」中间的不是。
_APART = re.compile(r"(?<=[\u3400-\u9fff]) | (?=[\u3400-\u9fff])")


def _told_by(name: str, parts: list[_Part]) -> str:
    """凭哪几个字认的，写明的就是哪几个字：「洋河股份」是「洋河」，「药店 集采」是「药店和集采」。"""
    for part in parts:
        if not part.telling:
            name = name.replace(part.text, " ")
    *others, last = _APART.split(" ".join(name.split()))
    return "、".join(others) + "和" + last if others else last


def _told_apart(
    query: Query, fragments: list[Fragment], scored: list[Passage], counts: Callable[[], dict[str, int]],
) -> tuple[list[Fragment], list[Fragment], str]:
    """（写到问的那样东西的, 没写到的, 那样东西是什么）。不用分的，第二样是空的。counts 是各来源有几篇写全了，用到才数。

    写得少的时候才有没写到的：搜「药明生物」，全库只有一段写到它，后面跟着的二十几段都在泛泛地讲商业模式；搜公司表里
    没有的「好利来」，两段写到它，后面一百多段是别的；「海螺水泥」拆成两个词去找，第一页 20 段里只有 2 段两个都写着。
    问「好利来为什么关店」也一样，写到好利来的先摆，讲别家关店的在后面。
    同一节里紧挨着写到它的那一块，接着说的还是它，算写到。
    """
    asked = _asked_about(query)
    name = "或".join([
        *(company["name_zh"] for company in query.companies), *(part.text for part in asked)]) or _only_asked(query)
    parts = [] if query.companies else asked or _parts(query)
    telling = [part for part in parts if part.telling]
    many = bool(asked) or len(telling) > TOLD_BY
    if not name:
        return fragments, [], ""

    def mentions(*blocks: Passage) -> bool:
        if query.companies:
            return any(not block.aside for block in blocks)
        return (any if many else all)(any(map(part.written, blocks)) for part in telling)

    beside = {
        (p.article_id, p.ord + step, p.heading)
        for p in scored if (p.companies or p.matched) and mentions(p) for step in (-1, 1)
    }
    about: list[Fragment] = []
    rest: list[Fragment] = []
    for fragment in fragments:
        # 夹在中间补上的块没算过分，不看它。
        found = [block for block in fragment.blocks if block.score > 0]
        told = not found or mentions(*found) or any(
            (block.article_id, block.ord, block.heading) in beside for block in found)
        (about if told else rest).append(fragment)
    if asked and not query.companies:
        if len(about) >= ASIDE_UP_TO:
            return [*about, *rest], [], ""
        if not about and any(map(mentions, scored)):  # 写到它的那几段另有缘故没摆（截图里是别人说的），不敢说没有
            return fragments, [], ""
    elif not query.companies and (
        # 写到它的够一页了，不用分。一段都没认出来、全文索引却说有的，不敢说没有；拆成几个词的，索引说的是几个词都在
        # 这一篇的哪个地方，不是写着这个名字。
        len(about) >= ASIDE_UP_TO or about and many or not about and len(parts) == 1 and any(counts().values())
    ):
        # 一个词的先后照旧，没写着它的是按意思找来的。拆成几个词的，只写到「集团」的排在写到「公牛」的后面。
        return ([*about, *rest] if len(parts) > 1 and not many else fragments), [], ""
    name = _told_by(name, parts) if len(parts) > 1 and not asked else name
    return about, [replace(fragment, aside=True) for fragment in rest], name


def filings_wanted(query: Query, scope: Scope, official: frozenset[str], said=mentioned) -> bool:
    """说了要看财报、招股书这些的（said 是怎么算说了），或者只在公司自己的文件里找。"""
    return query.papers is not None or said(query.raw) or official.issuperset(scope.source_ids)


def _few_official(
    query: Query, scope: Scope, fragments: list[Fragment], official: frozenset[str], company_rows: list[dict],
) -> list[Fragment]:
    """写到问的那样东西的各段怎么列：每篇封顶，公司自己的文件（财报、年报、招股书、投资者问答）隔开。

    没说要看财报的，来看的是作者怎么讲：公司的文件一份一段，只留分最高的几份，别的排到最后（beyond）。问对手、战略、风险、
    凭什么赢的，招股书也排到最后：那是上市时候说的，公司现在怎么说另有一段（in_its_words）。问哪一期的（Query.that_time），
    别的几期的文件也排到最后：「小米2026Q3业绩」问的是三季度做得怎么样，不是点名要看财报。公告一家只留一份：连着几季的
    写法一样，占满了就看不到财报。

    点名要看哪一期财报的（「腾讯最新一季财报 游戏」），前后几季、去年同期的照列，差一年以上的排到最后。
    """
    then = query.that_time
    if filings_wanted(query, scope, official, said=by_name):
        near, far = [], []
        for fragment in cap_per_article(fragments):
            old = then is not None and fragment.source_id in official and then.years_off(fragment.published_at) > 1
            (far if old else near).append(fragment)
        near = hold_back(near, official, official_share(query, scope))
        return [*near, *(replace(fragment, beyond=True) for fragment in far)]
    lasting = all(subject.lasting for subject in business.asked(_unnamed(query.raw, company_rows)))
    listed, later, announced, room = [], [], set(), OFFICIAL_ON_A_PAGE
    for fragment in cap_per_article(fragments, once=official):
        kind = series(fragment.title) or ("", "")
        if fragment.source_id not in official:
            listed.append(fragment)
        elif room and kind not in announced and (lasting or kind[1] != PROSPECTUS) and (
                then is None or then.covers(fragment.published_at, fragment.text)):
            listed.append(fragment)
            room -= 1
            announced |= {kind} if kind[1] == UPDATE else set()
        else:
            later.append(replace(fragment, beyond=True))
    return [*hold_back(listed, official, OFFICIAL_SHARE), *later]


def _partly(query: Query, aside: list[Fragment], by_words: bool = False) -> tuple[str, ...]:
    """没写到「海螺水泥」的那几段里，写着「海螺」还是「水泥」。「中国飞鹤」的「中国」到处都是，不提；只按字面找的
    那一次（by_words），那几段就是凭它找来的，也提。"""
    blocks = [block for fragment in aside for block in fragment.blocks]
    return tuple(
        part.text for part in ([] if query.companies or _asked_about(query) else _parts(query))
        if (part.telling or by_words) and any(map(part.written, blocks)))


# 公司名后面补上的几个字：讲懂一门生意（ask_gather），和检索页上只写了公司名的。
BUSINESS = "商业模式 怎么赚钱"
# 只写了一个人名字的，后面补上的几个字。
HIS_WAY = "怎么做生意、怎么投资"
# 只写了一个行业的（industries）。
THIS_TRADE = "这门生意怎么赚钱"


def _about_business(query: Query, scope: Scope) -> Query:
    """只认出公司名的搜法按意思排：框里只写了公司名的，按「这家公司 + 怎么赚钱」；还写了别的字的，按那句话。

    按概览排的是谁写到它的次数多：搜「腾讯」「英伟达」，前十条里大半是句句带着公司名的新闻。读者要的是讲这门生意的
    段落（Zhilin 11-17：「关注生意本身」）。字面上仍只看公司名，「商业模式」写没写不算。「茅台贵吗」的「贵」单独
    找不了，意思还在。写了「最近」「历年」、哪一年的，问的是那段时间的事；只在一篇里找的，要的是每一处：都照旧。
    公司表里没有的（brands），写到它的够摆一页才这样；不够的照它的名字找意思相近的，摆在后面。

    只写了一个人名字的（「段永平」「芒格怎么看」），按「这个人 + 怎么做生意、怎么投资」；只写了一个行业的（「咖啡」），
    按「咖啡这门生意怎么赚钱」，写到它的也要够摆一页。字面上都仍只看名字。
    """
    person, trade = _only_a_person(query), industries.only(query.raw)
    if trade and any(term.df < ASIDE_UP_TO for term in query.terms):
        trade = ""
    known = person or trade or query.overview and query.companies or query.bare and any(
        term.named and term.df >= ASIDE_UP_TO for term in query.terms)
    if not known or query.recent or query.timeline or query.years or scope.article_id:
        return query
    if person or trade:
        return replace(query, raw=f"{person}{HIS_WAY}" if person else f"{trade}{THIS_TRADE}")
    return replace(query, raw=f"{query.raw} {BUSINESS}" if query.bare else query.raw, overview=False)


def _only_a_person(query: Query) -> str:
    """只写了一个人的名字，或者只问他怎么看的，是谁；别的是空的。「张小龙是谁」问的是他的来历。"""
    if len(query.terms) != 1 or not query.terms[0].person:
        return ""
    return "" if _says_more(query_words.VIEWED.sub(" ", people.without(query.raw))) else query.terms[0].text


def _meant(query: Query, scope: Scope, chosen: Scope) -> Query:
    """拿去算向量、给小模型读（rerank.py）的问题：它们只管这句话和一段原文对不对得上，raw 里只留问的是哪件事。

    排除的词拿掉。只在这位作者名下找的（chosen），名字和「怎么看」拿掉：方伟自己写的段落里不会写「方伟」，留着这几个字，
    写着「方伟怎么看」的就排到讲得出道理的前面；「晚点怎么看好利来」按意思找来的是晚点的招聘启事。拿掉以后只剩一家
    公司的，和只搜公司名一样，问它的商业模式。
    """
    text = _EXCLUDE.sub(" ", _QUOTED_EXCLUDE.sub(" ", query.sentence or query.raw))
    if chosen is not scope:  # 问题里点了作者（_scope_for_question）
        text = without_authors(text, query.authors)
        if BUSINESS not in text and query.companies and not _besides_companies(query, text):
            text = f"{text} {BUSINESS}"
    return replace(query, raw=" ".join(text.split()) or query.raw)


def without_authors(text: str, authors: list[str]) -> str:
    """拿掉作者的名字和「怎么看」：「方伟怎么看小米」「方伟对小米的看法」都剩「小米」。"""
    for name in authors:
        text = re.sub(re.escape(name) + r"(?:对于?(?![比冲标照])|关于)?", " ", text)
    return query_words.VIEWED.sub(" ", text)


def _besides_companies(query: Query, text: str) -> bool:
    """拿掉公司名以后，还写了别的没有。"""
    names = {form for term in query.terms if term.kind == "company" for form in term.forms}
    for name in sorted(names, key=len, reverse=True):
        text = re.sub(re.escape(name), " ", text, flags=re.IGNORECASE)
    return _says_more(text)


def _says_more(text: str) -> bool:
    """拿掉名字以后，除了虚字还写了别的没有。"""
    return any(char.isalnum() and char not in "的对吗呢啊吧嘛么了" for char in text)


# 第一页最多多摆几段靠短句找来的。小模型多读一段要多花百分之一秒多；12 段比 8 段，395 个问法里只多换了一题的前五段。
TOLD_ELSEWHERE = 8


def _must_name(query: Query) -> tuple[list[Term], set[int]]:
    """问的是哪家公司、哪样东西。"""
    asked = [term for term in query.terms
             if term.kind == "company" or term.named and not (term.person and query.companies)]
    return asked, {term.company_id for term in asked if term.company_id is not None}


def _near_said(conn, query: Query, meant: str, scope: Scope) -> dict[tuple[int, int], statements.Told]:
    """AI 读文章时写下的短句，离问题最近的几句落到哪几段原文（statements），近的在前。"""
    kind = embeddings.ready(conn)
    vector = embeddings.query_vector(meant) if kind else None
    if vector is None or not statements.ready(conn):
        return {}
    where, params = _vector_filter(scope, sorted(_must_name(query)[1]))
    try:
        with conn.transaction():
            return statements.nearest(conn, kind, embeddings.literal(vector), where, params, embeddings.model_name())
    except Exception as exc:  # 这几段没找成，第一页照原来的摆。
        embeddings.logger.warning("靠短句没找成：%s", exc)
        return {}


def _told_elsewhere(
    conn, sources, query: Query, found: dict[tuple[int, int], statements.Told], page: list[Fragment],
) -> list[Fragment]:
    """第一页（page）没摆，短句却说中了问题的几段原文（found，_near_said 找的）。

    作者换了一种说法讲的，按词、按意思都排不上来，它的分没法和别的比：接在第一页最后，先后等小模型读过再定。问的是哪家公司、
    哪样东西，原文或者短句得写着它。
    """
    asked, companies = _must_name(query)
    counts = [count for term in asked for _form, count in _counters(term)]

    def about(row: dict, told: statements.Told) -> bool:
        text = "\n".join((row["title"] or "", row["heading"] or "", row["body"], told.said))
        return not asked or told.kind == "view" and told.n in companies or any(
            count(text, text.lower()) for count in counts)

    placed: dict[int, list[Fragment]] = defaultdict(list)
    for fragment in page:
        placed[fragment.article_id].append(fragment)

    def fits(article_id: int, ord_: int) -> bool:
        """这一块还没摆，这一篇也没摆够；一篇只用一种语言，图片文字不算。"""
        return len(placed[article_id]) < FRAGMENT_PER_ARTICLE and not any(
            one.first <= ord_ <= one.last or len({_lang_group(one.first), _lang_group(ord_)} - {OCR_ORD_BASE}) > 1
            for one in placed[article_id])

    rows = {(row["article_id"], row["ord"]): row
            for row in _rows_for_keys(conn, [key for key in found if fits(*key)]) if not thin_text(row)}
    marks = mechanism_scores(conn, list(rows.values()))
    more = []
    for key, told in found.items():
        if key in rows and about(rows[key], told):
            one = replace(_passage_from_row(rows[key]), mechanism=marks.get(key))
            more.append(Fragment(
                one.article_id, one.title, one.source_id, one.published_at, one.heading or "", one.lang, one, [one],
                score=0.0, semantic_hit=True, said=told.said))
    out: list[Fragment] = []
    for fragment in _distinct_fragments([*page, *_own_first(conn, sources, query, more)]):
        if fragment.said and fits(fragment.article_id, fragment.first):
            placed[fragment.article_id].append(fragment)
            out.append(fragment)
    return out[:TOLD_ELSEWHERE]


# 问一个人自己买卖、拿着什么的，写到这些词的最多看新近这么多块，最前面最多摆这么多段。
TRADES_READ, TRADES_FIRST = 1500, 40


def _one_author(scope: Scope, sources) -> bool:
    """只在一位作者写的里面找。"""
    return len({source.author for source in sources if source.id in scope.source_ids}) == 1


def _own_trades(conn, sources, query: Query, scope: Scope, company_rows: list[dict]) -> list[Fragment]:
    """「方伟最近买了什么」：他自己说买卖的那几段（deeds），一篇一段，新的在前，先摆说到的那一句。

    问到一家公司的（「方伟有没有买小米」），说没买、卖了的也算。"""
    asked, companies = query.trades, [term for term in query.terms if term.kind == "company"]
    if not asked or scope.article_id is not None or asked.wants == "not" and not companies:
        return []
    names = next((term.forms for term in query.terms if term.person), [])
    trades = deeds.Trades(
        asked, cached_matcher("aho", company_rows).spans, tuple(names),
        frozenset(term.company_id for term in companies if term.company_id is not None))
    where, params = scope_clause(
        replace(scope, source_ids=[one for one in scope.source_ids if one not in official_ids(sources)]))
    ways = deeds.words(asked.kind, about_one=bool(companies))
    said = f"c.search_tsv @@ {_form_tsquery_sql(ways, params, 'deed')}"
    near = [f"c.search_tsv @@ {_form_tsquery_sql(names, params, 'who')}"] if names else []
    if companies:
        said = f"({said} OR c.body ~ %(undone)s)"
        params["undone"] = deeds.UNDONE
        forms = [form for term in companies for form in term.forms]
        params["about"] = [f"%{form}%" for form in forms]
        near.append(
            f"(c.search_tsv @@ {_form_tsquery_sql(forms, params, 'firm')} OR c.article_id = ANY(ARRAY("
            f"SELECT a.id FROM articles a WHERE {where} AND a.title ILIKE ANY(%(about)s))))")
    # 先挑出范围内提到这个人、这家公司的块，再取出来看说没说买卖：一起写，全库提到谷歌的两万多块都要读出来看一遍。
    rows = conn.execute(
        f"""
        WITH near AS MATERIALIZED (
            SELECT c.article_id, c.ord
            FROM article_chunks c
            JOIN articles a ON a.id = c.article_id
            WHERE {where} AND {current_chunk_sql()} AND {" AND ".join(near or [said])}
        )
        SELECT one.*
        FROM near
        CROSS JOIN LATERAL (
            SELECT {_SELECT_COLUMNS}
            FROM article_chunks c
            JOIN articles a ON a.id = c.article_id
            WHERE c.article_id = near.article_id AND c.ord = near.ord AND {said if near else "TRUE"}
            OFFSET 0
        ) one
        ORDER BY one.published_at DESC NULLS LAST, one.article_id DESC, one.ord
        LIMIT %(most)s
        """,
        {**params, "most": TRADES_READ},
    ).fetchall()
    authors = {source.id: source.author for source in sources}

    def told(block: Passage, text: str) -> tuple[int, str]:
        if block.ord >= OCR_ORD_BASE:
            # 图片里的「我」是截图里的人，写明是作者在说的才算他；「方伟：[deleted]：我……」是他贴的别人的话。
            text = deeds.without_strangers(text if names else people.spoken((authors[block.source_id],))(text))
        return trades.told(text, block.title or "")

    found = [block for block in map(_passage_from_row, rows) if told(block, block.body or "")[1]]
    own = OwnWords(conn, sources, found)
    listed = [(rank, one, replace(block, body=text)) for block in found
              if (text := own(block, block.body or "")) for rank, one in [told(block, text)] if one]
    listed.sort(key=lambda one: (
        -one[0], -deeds.when(one[1], one[2].published_at).toordinal(), -one[2].article_id, one[2].ord))
    groups = [(1.0, ways), *((1.0, term.forms) for term in companies)]
    out: dict[int, Fragment] = {}
    before: set[str] = set()
    for _rank, one, block in listed:
        key = re.sub(r"\W", "", one)[:24]  # 他常把写过的一句再引一遍
        if block.article_id not in out and key not in before:
            before.add(key)
            out[block.article_id] = Fragment(
                block.article_id, block.title, block.source_id, block.published_at, block.heading or "", block.lang,
                block, [block], score=0.0, semantic_hit=False, asked=True, near=one, groups=groups)
    return list(out.values())[:TRADES_FIRST]


def search_fragments(
    conn, text: str, scope: Scope, sources, *, limit: int = 20, offset: int = 0, by_position: bool = False,
    told: bool = False, early: Callable[[Query, str, list[Fragment]], None] | None = None,
) -> FragmentResult:
    """检索页默认：按片段列。只在一篇里找（scope.article_id）时不封顶，by_position 按原文顺序排。

    told：第一页最后多摆几段靠短句找来的（_told_elsewhere）。
    early：第一页定下来就叫一声（切好的词, 交给小模型的问题, 这几段），剩下的接着查，不用等全查完才开始读。"""
    company_rows = load_company_rows(conn)
    query = analyze(conn, text, sources, company_rows=company_rows, literal=True, his=_one_author(scope, sources))
    effective = _scope_for_question(scope, query, sources)
    if not query.terms:
        return FragmentResult([], 0, 0, [], query, {}, effective)
    official = official_ids(sources)
    query.papers = _papers_wanted(conn, query, effective, official, company_rows)
    query.that_time = _that_time(conn, query, effective, official, company_rows)
    sought = _about_business(query, effective)
    meant = _meant(sought, scope, effective)
    # 各来源的篇数、离问题最近的段落和短句，都不用等按词找的那几条查完：另外几条连接上同时查。
    counts = beside(conn, lambda other: full_match_counts(other, query, effective))
    # within 是实际找的范围，各来源篇数照旧按读者选的范围数。
    looking = guess, _lacking = _where_to_look(conn, query, effective, official)
    near = near_said = None
    # 问哪一年、最近的，要看什么时候说的，短句不管时间。
    dated = query.years or query.recent or query.that_time
    told = told and effective.article_id is None and not (dated or filings_wanted(query, effective, official))
    if not sought.overview and embeddings.ready(conn):
        embeddings.prefetch_query_vector(meant.raw)
        near = beside(conn, lambda other: nearest_passages(
            other, meant, guess, pool=SEARCH_VECTOR_POOL, official=official))
        if told:
            near_said = beside(conn, lambda other: _near_said(other, query, meant.raw, guess))
    within, rows = _viewed(conn, query, effective, official, looking, limit=2000, enough=2000)
    if within is not guess:
        near = near_said = None
    semantic: dict[tuple[int, int], float] | None = {}
    if not sought.overview:
        rows, semantic = semantic_candidates(
            conn, meant, within, rows, pool=SEARCH_VECTOR_POOL, official=official, near=near,
        )
    scored = score_rows(
        conn, sought, rows, scope=effective, company_rows=company_rows, semantic=semantic, official=official,
    )
    kept = _one_language(_asked_first(query, scored, filter_passages(scored, sought, official)))
    seeds = kept[:FRAGMENT_SEEDS] if effective.article_id is None else kept
    seed_keys = {(p.article_id, p.ord) for p in seeds}
    if len(kept) > len(seeds):
        # 种子以外的块只用来接在种子旁边，不单独成片段（拼完只留峰值是种子的，见 seeded_only）。
        near = {(p.article_id, p.ord + d) for p in seeds for d in (-2, -1, 1, 2)}
        seeds = seeds + [p for p in kept[len(seeds):] if (p.article_id, p.ord) in near and
                         (p.article_id, p.ord) not in seed_keys]
    gaps = {(row["article_id"], row["ord"]): row for row in _rows_for_keys(conn, _gap_keys(seeds))}
    fragments = _distinct_fragments(seeded_only(build_fragments(seeds, gaps), seed_keys))
    fragments = _own_first(conn, sources, query, fragments, inside=effective.article_id is not None)
    lacking, extra, own = "", [], []
    if effective.article_id is not None:
        listed = sorted(fragments, key=lambda f: f.first) if by_position else fragments
        article_total = len(listed)
    else:
        about, aside, lacking = _told_apart(query, fragments, scored, counts)
        listed = _few_official(query, effective, about, official, company_rows)
        ahead, part = _filings_ahead(
            conn, query, effective, official, company_rows, alone=query.overview and within is effective)
        shown = {filing.article_id: {block.ord for block in filing.blocks} for filing in ahead}
        listed = ahead + [
            fragment for fragment in listed if fragment.article_id not in shown
            or part and not shown[fragment.article_id].intersection(range(fragment.first, fragment.last + 1))
        ]
        # 只写了公司名的，没写到它的一段也不要：剩下的意思就是「商业模式」这几个字，找来的谁家都能用。公司的文件没写到
        # 问的那样东西的也不要，除非说了要看财报，或者别的什么都没有。
        if sought is query:
            already = {fragment.article_id for fragment in listed}
            aside = [fragment for fragment in cap_per_article(aside) if fragment.article_id not in already]
            if not filings_wanted(query, effective, official):
                authored = [fragment for fragment in aside if fragment.source_id not in official]
                aside = authored if listed else authored or aside
            listed += aside[:max(0, ASIDE_UP_TO - len(listed))]
        own = _own_trades(conn, sources, query, effective, company_rows)
        already = {(fragment.article_id, fragment.first) for fragment in own}
        listed = own + [fragment for fragment in listed if already.isdisjoint(
            (block.article_id, block.ord) for block in fragment.blocks)]
        article_total = 0
        if early and not offset:
            early(query, meant.raw, listed[:limit])
        # 第一页摆到了没写到它的，写到它的就都摆出来了。
        if told and semantic and not any(fragment.aside for fragment in listed[:limit]):
            said = near_said() if near_said else _near_said(conn, query, meant.raw, within)
            extra = _told_elsewhere(conn, sources, query, said, listed[:limit])
            taken = {(one.article_id, one.first) for one in extra}
            listed[limit:] = extra + [
                one for one in listed[limit:]
                if taken.isdisjoint((block.article_id, block.ord) for block in one.blocks)]
    article_sources = {f.article_id: f.source_id for f in listed}
    start = offset and offset + len(extra)
    return FragmentResult(
        fragments=listed[start : offset + len(extra) + limit],
        total=len(listed),
        articles=len(article_sources),
        terms=query.highlight_terms(),
        query=query,
        counts=counts(),
        scope=effective,
        article_total=article_total,
        listed=dict(Counter({f.article_id: f.source_id for f in listed if not f.aside}.values())),
        asked=meant.raw,
        lacking=lacking if any(fragment.aside for fragment in listed) else "",
        partly=_partly(query, [fragment for fragment in listed if fragment.aside], semantic is None),
        others=sum(fragment.aside for fragment in listed),
        by_words=semantic is None,
        told=len(extra),
        trades=len(own),
    )
