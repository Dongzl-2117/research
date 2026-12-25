"""AI 整理挑出来的原文里，英文的配一份中文（页面上中文在上，英文原文小一号跟在下面）。

作者写的英文文章库里都有译文，挑的就是译文。公司财报是官方文件，一个字不改地入库：美股公司的、拼多多的都是英文，
12-24 在正式网站上问 lululemon，九处原文全是英文的一条条，Zhilin 看过样子选了「中文在上，英文小字在下」。这里只译
摆在页面上的那几处，和回答一起存下来，打开页面不调模型。

译文里的每个金额、百分数都要在那一处原文里找得到，原文有几个，译文也要有几个（wrong）；对不上的请它重译一次，
还不对就只摆英文。
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable, Collection, Mapping
from dataclasses import replace

from researchlib import ask_quotes
from researchlib.ask_model import FAST_EFFORT
from researchlib.citecheck import unmatched_numbers
from researchlib.config import Settings
from researchlib.filings import glossary, short_names, told
from researchlib.llm import LLMError, LLMUnavailable, chat
from researchlib.translate.language import is_chinese

logger = logging.getLogger(__name__)

PROMPT = """把公司财报里的几处英文原文译成简体中文，给做投资的中文读者对着原文看。

输入是 {"1": "第一处原文", "2": "……"}。只交回一个 JSON 对象，编号照旧，值是那一处的译文，别的话不写。

- 先弄懂这几句在说什么，再用平常的中文说出来。长句拆短，不照英文的语序，不写「由……所驱动」「在……方面」这类翻译腔。
- 一句不漏，不解释，不评论，原文没有的话不写。原文分几行，译文就分几行，行首的「•」「–」照留。
- 数字一个不差，写成中文的习惯：$1.3 billion 是 13亿美元，$85.5 million 是 8,550万美元，RMB108,900.6 million 是
  人民币1,089.006亿元，150 basis points 是 1.5个百分点。
- 金额后面跟着〔百万美元〕〔人民币千元〕的，单位就是它：$1,412〔百万美元〕是 14.12亿美元，RMB672,020〔人民币千元〕是
  人民币6.7202亿元。
- 金额后面没写 million、billion，也没有〔〕的，照抄「$27,335」，不换算，也不猜单位。别的数也一样：「represented 43,500
  of total paid members」写「占 43,500」，不添「人」「家」，它那张表多半以千为单位。
- 日期写成 2026年9月30日，fiscal 2026 是 2026财年，third quarter 是第三季度。
- 大概的数写成平常的说法：mid-70s 是「75%左右」，low 30s 是「30%出头」，high teens 是「接近20%」，mid-single digits
  是「5%左右」，low double digits 是「10%出头」。
- 〔〕里的中文是前面那个词的通行说法，照着用，译文里不再写〔〕。公司有通行中文名的用中文名，产品名留英文。
- 财报的行话译成它说的那件事，不照字面：constant dollar、constant currency 是「剔除汇率影响」；occupancy cost 是
  「门店的租金和物业费」；markdown 是「打折」；deleverage 是「收入跑不赢固定费用，费用率上去了」，leverage 反过来，是
  「收入摊薄了固定费用」；comparable sales 是「同店销售」；headwind、tailwind 是「拖累」「帮助」；SG&A 是「销售和管理
  费用」；refranchise 是「把自营的卖给加盟的那一方」；incidence-based pricing 是「价格跟着对方的售价走」。
- 列成几条的，行尾的「; and」只写「；」，不译成「以及」。

例。原文：
The increase in gross margin〔毛利率〕 was primarily due to a net increase of 240 basis points in product margin:
• a net increase of 110 basis points primarily from lower freight costs, partially offset by higher markdowns; and
• 20 basis points of leverage on occupancy costs; and
译文：
毛利率上升，主要是因为产品毛利率净增2.4个百分点：
• 运费下降，抵掉多打的折扣以后，净增1.1个百分点；
• 收入多了，摊薄了门店的租金和物业费，贡献0.2个百分点；"""
# 只摘一两句的，指代在上文里（translated 的 beside）。说明里写一句「上文说明白了的写出来」不管用，照旧译成「这个数就是底
# 部」；让它先写下指什么、再译，低档思考也认得出说的是毛利率（12-25 十二家公司三种译法各译一遍对着读的）。写下了、译文里
# 没用上的，程序看得出来（_left_out）。
REFERS = """

这一回每一处是 {"上文": "……", "原文": "……"}，有的还带着「译稿」。上文是原文前面挨着的话，方括号里是那一节的标题，电话
会上就是分析师问的那句。译稿是译全文的人译的那几段，他读过前后文：原文里的 it、that number 指什么、名字怎么写，照译稿。
只译「原文」，上文和译稿里多出来的话、多出来的数不写进译文；读者只看得到译文。

每一处交回 {"指": {"原文里的词": "它说的那样东西"}, "译文": "……"}。先写「指」：原文里的 it、its、they、that business、
this number、the quarter、here 说的是哪样东西，没写明的主语、地方、哪一季是什么，对着上文和译稿一个一个写出来，后面只写
那样东西的名字；原文自己说明白了的不写，上文也没说的不猜，都明白就写 {}。再写「译文」：「指」里写出来的换进译文，不留
「其」「这个数」「这项业务」「这个季度」，别的照旧。例：
{"上文": "[Pat Doe (Acme Securities): Is ad load in Europe near a ceiling?] We watch ad load closely.", "原文":
"What we have today is our peak, and its users tell us so."}
{"指": {"What we have today": "欧洲现在的广告加载量", "its users": "欧洲的用户"},
"译文": "我们在欧洲现在的广告加载量就是最高点，那里的用户也是这么说的。"}"""
NO_REPLY = "模型没交回来"
AGAIN = "\n\n这几处上一次的译文有错（{}）。重译，原文里的每个数都写出来，数值不变。"

# 英文的词不到这么多，是表格里的一行、一个小标题。
LEAST_WORDS = 8
_WORD = re.compile(r"[A-Za-z]{2,}")
# 两边各有几个要紧的数：钱、百分数、基点。
_SOURCE_NUMBER = re.compile(
    r"[$€£¥]\s?\d[\d,.]*+|\d[\d,.]*+\s?(?:%|basis points|percentage points|million|billion)", re.I)
_GLOSS = re.compile(r"〔[^〕]*+〕")
_CHINESE_NUMBER = re.compile(r"[$€£¥]\s?\d[\d,.]*+|\d[\d,.]*+\s?(?:[%％]|个?百分点|个?基点|[万亿元美]|港)")
_HAN = re.compile("[\u4e00-\u9fff]")
# 漏译的英文词是整个小写的，产品名（EPYC、iPhone）、网址（NIKE.com）和 app 不是。
_LEFT_OVER = re.compile(r"(?<![A-Za-z.])(?!apps?\b)[a-z]{3,}(?![A-Za-z]|\.[a-z])", re.A)
# 原文只写了数、没写是多少什么的：「represented 43,500 and 39,700 of total paid members」。它说的那张表以千为单位，译文
# 添上「人」就差了一千倍。口头说的约数（over 2,000）是多少就是多少。
_BARE = re.compile(
    r"(?<![$€£¥\d.,])(?<!\bover )(?<!\bthan )(?<!\bnearly )(?<!\balmost )(\d{1,3}(?:,\d{3})++)"
    r"(?=(?: (?:and|or) \d{1,3}(?:,\d{3})++)?(?: (?:of|in|for|as|at)\b|\s*(?:[.,;)](?!\d)|$)))", re.M)
_COUNTED = r"\s?[多余]?[人名家个间套辆台部位]"
_UP_TO_TEN = ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten")
# 电话会上给指引常这么说：「mid-70s」「low to mid-teens」「high single digits」。低、中、高各是那十个数里的哪几个。
_ROUGH = re.compile(
    r"\b(low|mid|high|upper)(?:er)?+[- ](?:to[- ](low|mid|high|upper)(?:er)?+[- ])?+"
    r"(?:(\d)0'?s|(teens|double[- ]digits?)|single[- ]digits?)\b", re.I)
_WITHIN = {"low": (0, 3), "mid": (4, 6), "high": (7, 10), "upper": (7, 10)}
# 口头说的「four points」是 4 个百分点，「half a billion」是 5 亿，「two and a half billion」是 25 亿，「a couple of
# points」是 2 个百分点。别的（two billion）核数的认得。
_COUNT = r"(?=(?:(?:percentage|basis) )?(?:point|hundred|thousand|million|billion|trillion)s?\b)"
_COUPLE = re.compile(rf"\b(?:a )?couple (?:of )?{_COUNT}", re.I)
_HALF = re.compile(
    rf"\b(?:(\d+|{'|'.join(_UP_TO_TEN)}) and )?(?:a )?(half|quarter)[- ](?:of )?(?:an? )?{_COUNT}", re.I)
_PARTS = {"half": 0.5, "quarter": 0.25}
# 译文里照旧写「我们」「你」的，不用写成是谁。
_SPEAKERS = frozenset(("we", "our", "us", "ours", "i", "my", "me", "you", "your"))
_POINTS = re.compile(r"(\ban?)?(?<!basis)[- ](?:full )?(?:percentage )?points?\b", re.I)


def english(text: str) -> str:
    """这一处里要配中文的几行：成句的英文。表格的行配着中文的科目名，不用译。没有是空的。"""
    said = "\n".join(line for line in text.split("\n") if told(line))
    return said if len(_WORD.findall(said)) >= LEAST_WORDS and not is_chinese(glossary.as_filed(said)) else ""


def _in_chinese(text: str) -> bool:
    """译成了中文。一句里全是产品名的，字母比汉字多，看有没有漏译的词。"""
    return is_chinese(text) or len(_HAN.findall(text)) >= 4 and not _LEFT_OVER.search(text)


def wrong(source: str, chinese: str, *, whole: bool = True) -> list[str]:
    """译文哪里不对：原文里找不到的数，少了几个数，添了原文没写的「人」「家」，不是中文。没有不对的是空的。

    whole 是假的：说好只写要紧的，少几个数不算。
    """
    source = glossary.as_filed(glossary.spelled_out(source))
    if not _in_chinese(chinese):
        return ["没有译成中文"]
    evidence = ask_quotes.Evidence([{"n": 1, "text": _in_figures(source)}])
    made_up = [
        number.label for number in unmatched_numbers(chinese, set())
        if not evidence.has(number, chinese, [1])
    ]
    fewer = len(_SOURCE_NUMBER.findall(source)) - len(_CHINESE_NUMBER.findall(chinese)) if whole else 0
    counted = [number for number in _BARE.findall(source) if re.search(re.escape(number) + _COUNTED, chinese)]
    return [
        *(f"原文里没有 {label}" for label in made_up), *(f"原文没写 {number} 是多少什么" for number in counted),
        *([f"少写了 {fewer} 个数"] if fewer > 0 else [])]


def _in_figures(source: str) -> str:
    """电话会上口头说的数替它写成数字，译成「75%左右」「4个百分点」「5亿」的才对得上：原文说的是「mid-70s」、
    「four points」、「half a billion」。"""
    def with_part(found: re.Match) -> str:
        whole = (found[1] or "0").lower()
        return f"{int(_UP_TO_TEN.index(whole) + 1 if whole in _UP_TO_TEN else whole) + _PARTS[found[2].lower()]} "

    said = _HALF.sub(with_part, _COUPLE.sub("two ", source))
    said = _POINTS.sub(lambda found: f"{'one' if found[1] else ''} percentage points", said)
    rough: list[int] = []
    for first, last, tens, teens in _ROUGH.findall(source):
        base = 10 * int(tens or bool(teens))
        rough += [base, *range(base + _WITHIN[first.lower()][0], base + _WITHIN[(last or first).lower()][1] + 1)]
    return " ".join([said, *(f"{number}%" for number in rough if number)])


def _left_out(refers: Mapping, chinese: str) -> list[str]:
    """「指」里写明白了、译文里没写出来的那几样：两个字两个字地看，一半以上不在译文里就算没写。"""
    said = "".join(chinese.split()).lower()

    def told(thing: str) -> bool:
        pairs = {thing[at:at + 2] for at in range(max(1, len(thing) - 1))}
        return 2 * sum(pair in said for pair in pairs) >= len(pairs)

    return [thing for word, thing in refers.items()
            if isinstance(thing, str) and word.lower() not in _SPEAKERS and not told("".join(thing.split()).lower())]


def _asked(
    settings: Settings, texts: Mapping[int, str], note: str, usage: dict,
    beside: Mapping[int, Mapping[str, str]] | None,
) -> tuple[dict[int, str], dict[int, Mapping]]:
    """各处的译文，和各处的「指」（给了上文的才有）。"""
    given = {str(at): text if beside is None else {**beside.get(at, {}), "原文": text} for at, text in texts.items()}
    reply, _model = chat(
        settings,
        [
            {"role": "system", "content": PROMPT + note},
            {"role": "user", "content": json.dumps(given, ensure_ascii=False)},
        ],
        usage=usage, json_object=True,
    )
    data = _object(reply)
    told = {at: value if isinstance(value := data.get(str(at)), dict) else {"译文": value} for at in texts}
    return (
        {at: _GLOSS.sub("", value["译文"]).strip() for at, value in told.items() if isinstance(value.get("译文"), str)},
        {at: value["指"] for at, value in told.items() if isinstance(value.get("指"), dict)})


def _object(reply: str) -> dict:
    """交回来的 JSON。译文分几行，行与行之间的换行要留着，先照原样读。"""
    try:
        data = json.loads(reply)
    except ValueError:
        data = ask_quotes.reply_object(reply)
    return data if isinstance(data, dict) else {}


def _to_mend(source: str, chinese: str, names: Mapping[str, str], refers: Mapping) -> list[str]:
    """数都对得上、照样能用，再译一次多半更好的：夹着没译的词，「指」里写了的没写进译文。"""
    words = [*_LEFT_OVER.findall(chinese), *short_names.bare(names, source, chinese)]
    things = _left_out(refers, chinese)
    return [*([f"夹着没译的 {'、'.join(words)}"] if words else []),
            *([f"没写出说的是「{'」「'.join(things)}」"] if things else [])]


def translated(
    settings: Settings, texts: Mapping[int, str], usage: dict, *, about: str = "", shorter: Collection[int] = (),
    also: Callable[[int, str], list[str]] = lambda _at, _chinese: [], patient: bool = False,
    names: Mapping[str, str] | None = None, beside: Mapping[int, Mapping[str, str]] | None = None,
) -> tuple[dict[int, str], dict]:
    """texts 是 {页面上第几处: 要译的几行}。返回 (对得上的译文, 记进 stats 的：要译几处、译成几处、没成的为什么)。

    用快答那一档思考：几处短句，几秒到十几秒译完。模型那边出错就当没译（NO_REPLY），回答照样交。about 接在说明后面：
    这几处摆在哪、说的是什么（公司页概览上的见 filings.in_chinese）；shorter 是 about 里说好只写要紧的那几处；also 看
    第几处的译文还有什么不对，和 wrong 一起算。patient 是没人等着的：模型那边出错再问一次；译文里夹着小写英文词的（「在
    新 technology 推出的那年」）也重译一次，还夹着的是名字（lululemon），照用；重译的反而不对，用第一次的。names 是公司
    自己起的简称和全称（short_names.own），照抄了没写是什么的，一样重译一次。beside 是第几处的上文、译稿，原文里的「it」
    「that number」指什么在那里（REFERS），认出来了、没写进译文的，也重译一次。
    """
    names = names or {}
    about += (REFERS if beside is not None else "") + short_names.note(names)
    light = replace(settings, llm_effort=FAST_EFFORT.get(settings.llm_provider, settings.llm_effort))
    done: dict[int, str] = {}
    usable: dict[int, str] = {}
    problems: dict[int, list[str]] = {}
    for tried in range(2):
        left = {at: text for at, text in texts.items() if at not in done}
        if not left:
            break
        again = "；".join(
            f"第 {at} 处{'、'.join(why)}" for at, why in problems.items() if at in left and why != [NO_REPLY])
        try:
            found, refers = _asked(light, left, about + (AGAIN.format(again) if again else ""), usage, beside)
        except (LLMError, LLMUnavailable) as exc:
            logger.warning("挑出来的英文没译成：%s", exc)
            problems |= {at: [NO_REPLY] for at in left}
            if not patient:
                break
            continue
        for at, text in left.items():
            if why := wrong(text, found.get(at, ""), whole=at not in shorter) or also(at, found[at]):
                problems[at] = why
            elif patient and not tried and (why := _to_mend(text, found[at], names, refers.get(at, {}))):
                problems[at], usable[at] = why, found[at]
            else:
                done[at] = found[at]
    done = usable | done
    failed = {str(at): why for at, why in problems.items() if at not in done}
    return done, {"asked": len(texts), "done": len(done), **({"wrong": failed} if failed else {})}
