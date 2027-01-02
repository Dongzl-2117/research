"""有序源段与译段回执。数量相同不是语义校验；这里只验证身份、事实锚点和保真。"""

from __future__ import annotations

import difflib
import hashlib
import html
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass

from researchlib.htmlentities import repair_entities
from researchlib.translate.markup import Markup
from researchlib.translate.numbers import digits_hide_scale_change, hard_fact_counts, same_numeric_facts
from researchlib.translate.segments import (
    _LATIN,
    Segment,
    iter_segments,
    rewrite_segments,
    splice_segments,
    split_sentence_paragraphs,
    top_level_blocks,
    unknown_elements,
)

SCHEMA_VERSION = 1
CLEANER_VERSION = 1
SEGMENTER_VERSION = 1
# 原文怎么清洗、怎么切段。回执上记的和这里不一样，回执就作废：页面分开展示，旧段也不复用。
PIPELINE = {"cleaner": CLEANER_VERSION, "segmenter": SEGMENTER_VERSION}
# 译制提示词第几版，记在回执的 prompt_versions 里，不进 PIPELINE：换提示词不改原文怎么切，
# 已经签过的回执照样逐段对照。11-09 以前的回执把它写在 pipeline 里（"prompt": 2），比对时不看这一项。
# 只有上一份回执是这一版提示词译的，再译时才直接复用没变的段（service.translate_article）。
# 2：11-09 以前。3：讲中文怎么写（不夹破折号、长句拆短、习语按意思译、全文一种叫法），见 docs/translate.md「提示词」。
PROMPT_VERSION = 3
# 只给失败重试用，不写进回执。改数字或链接还原规则时加一，旧拒绝才会重新进队列。
# 不要放进 PIPELINE：那会把已经核对过的译文整篇标成不兼容。
# 3：下一季度不是 Q1；财季、中文数字、6/10、up from 和可移动的四位年份按同一事实放行。
# 4：``November, 2014`` 就是 2014年11月；twice 是两次；原文没写个数时，多出来的「两种 / 第一步」可以不计入。
# 5：金额尾零相同；900多万是 900 万；钟点带上午/下午，没写的只和上午相容；
# 周、月、天、小时分开记，可以挪到金额前面；比例两端之间不能再夹别的数字。
# 6：a week、糟糕的一周、过去一周、week-old、各一周和 8 天是同一段时间；
# couple/few/几周可以写成两周，写明 two 不能收成几。每月、每年的标价不是「每 X 美元就有 Y 美元」。
# 7：数字对不上的段不再让整篇作废：同一批里这几段补译一次，还对不上就照样写入，记进回执的 number_review。
# 数字和同一批另一段原文正好一致（串段）仍整批重译。版本 6 及以前因数字被拒的文章重新进队列。
# 8：长段按句切开会丢掉或多出链接（句末紧贴的空锚点、链接文字里的缩写名）时整段不切。
# 这类文章以前在 materialize 就拒收（materialize-content），现在能译，重新进队列。
# 9：一段出错不再让整篇作废。身份、链接、占位符一直对不上或串段的那几段先放英文，序号记进回执的
# untranslated，别的段照常入库（complete 为假）；请求断线时已经译好的段也先存下。
# 下次只补这几段：原文没变的段按原文身份（reuse_key）复用已有译文，不再重译。
# 10：判串段时，另一段的数这一段原文里全都有（两段都写 January 2007、只有 F1 这种夹在词里的数）
# 就不拿来比，免得把「一千」「第二天」这种译法判成串段、整段先放英文。因此先放英文的段重新进队列。
ALIGNMENT_VERSION = 10
# 只从一串空白的开头试：从中间每个位置都试一遍，一长串空白就是平方级。
_PARA_ID = re.compile(r'(?<!\s)\s++id="p-\d+"')
_SRC_PARA_ATTR = re.compile(r'(?<!\s)\s++data-src-para="\d+"')
# 空元素的两种写法：回执里存的原文写「<br />」，译制切出来的段写「<br>」。不认成一样，带换行的段永远复用不上。
# 只用一个量词，末尾的空白和斜杠在替换函数里去掉：一长串空白也是线性的。
_VOID_TAG = re.compile(r"<(area|base|br|col|embed|hr|img|input|link|meta|source|track|wbr)\b([^<>]*+)>", re.IGNORECASE)


def _void_open(match: re.Match[str]) -> str:
    rest = match.group(2)
    if rest.endswith("/"):
        rest = rest[:-1].rstrip()
    return f"<{match.group(1)}{rest}>"

_TAG = re.compile(r"<[^>]*>")
_NUMBER = re.compile(r"(?<![A-Za-z0-9_])[-−+]?\d[\d,]*(?:\.\d+)?(?:%|％)?")


class AlignmentError(RuntimeError):
    """拒绝覆盖好版本；错误码不带原文、地址或模型响应。"""

    def __init__(self, code: str):
        self.code = code
        super().__init__(f"translation alignment: {code}")


def digest(value: object) -> str:
    raw = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def canonical_html(value: str) -> str:
    """去掉页面临时锚点；不忽略链接、数字、出现次数或标签层级。"""
    value = _PARA_ID.sub("", value or "").strip()
    # Markdown 在相邻块之间补的换行不是源内容；行内标签间的空格和代码原样保留。
    blocks = r"p|h[1-6]|blockquote|li|ul|ol|dl|dt|dd|table|thead|tbody|tr|pre|figure|div"
    return re.sub(rf"(</(?:{blocks})>)[ \t\r\n]+(?=<(?:{blocks})\b)", r"\1", value)


class Resources(Markup):
    def __init__(self, value: str):
        super().__init__(convert_charrefs=True)
        self.links: list[str] = []
        self.media: list[tuple] = []
        self.codes: list[str] = []
        self.code_depth = 0
        self.code: list[str] = []
        self.text: list[str] = []
        self.feed(value)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "a":
            self.links.append(attrs.get("href", ""))
        if tag in {"img", "source", "track", "video"}:
            self.media.append((tag, tuple(sorted((k, v) for k, v in attrs.items() if k != "id"))))
        if tag in {"pre", "code"}:
            if not self.code_depth:
                self.code = []
            self.code_depth += 1

    def handle_endtag(self, tag):
        if tag in {"pre", "code"} and self.code_depth:
            self.code_depth -= 1
            if not self.code_depth:
                self.codes.append("".join(self.code))

    def handle_data(self, data):
        if self.code_depth:
            self.code.append(data)
        else:
            self.text.append(data)


def numeric_anchors(value: str) -> list[str]:
    facts = Resources(value)
    return [m.group().replace(",", "").replace("−", "-").replace("％", "%")
            for m in _NUMBER.finditer(" ".join(facts.text))]


def positional_numbers_conflict(sources: Sequence[str], targets: Sequence[str]) -> bool:
    """等长叶子仍不能硬配的两种数字情况。

    同一批数字换了段落，或过半段落的数字列表对不上，说明位置不可信。
    少数段落把 300,000 写成 30万、把 69.1 写成 691、把 100% 写成百分之百，
    全集已经不同，这是译法，不能因此把整页退成两列。
    """
    from collections import Counter

    if len(sources) != len(targets):
        return True
    left = [tuple(numeric_anchors(item)) for item in sources]
    right = [tuple(numeric_anchors(item)) for item in targets]
    if left == right or not left:
        return False
    tokens = Counter(anchor for row in left for anchor in row)
    if tokens and tokens == Counter(anchor for row in right for anchor in row):
        return True
    mismatches = sum(en != zh for en, zh in zip(left, right, strict=True))
    return mismatches * 2 > len(left)


def _resource_hrefs(facts: Resources) -> list[str]:
    """没有地址的书签（旧文 ``<a name>``）不是资料链接。"""
    return [href for href in facts.links if href]


def structure_problem(source: str, target: str) -> str | None:
    """链接、图片、代码和占位符逐段、带重数比较，不能拿别处的资源抵消。

    这几样少一个，这段就没法原位写回，译文整批重来。
    """
    before, after = Resources(source), Resources(target)
    if _resource_hrefs(before) != _resource_hrefs(after):
        return "links"
    if before.media != after.media:
        return "media"
    if before.codes != after.codes:
        return "code"
    if re.search(r"⟦\d+⟧", target):
        return "placeholder"
    return None


# 成句英文里常见的小写虚词。人名列表、书名、产品名凑不够这么多。
_FUNCTION_WORDS = frozenset(
    "the a an of to and or but in on at by for from with as that this these those it its is are was were be been"
    " has have had not which who what when while if than so we you they he she our their his her my your will"
    " would can could should".split()
)
_ENGLISH_WORD = re.compile(r"[A-Za-z][A-Za-z'’]*")
_HAN = re.compile(r"[㐀-鿿豈-﫿]")


# 正文里照抄的网址（脚注里的出处、「Sources include: http://……」）。网址里的 the、of、and 拼不成句子。
_URL = re.compile(r"(?:[A-Za-z][A-Za-z0-9+.-]*://|www\.)\S+")


def _prose(value: str) -> str:
    """一段显示出来的字，去掉照抄的网址。"""
    return _URL.sub(" ", " ".join(Resources(value).text))


def untranslated_english(source: str, target: str) -> bool:
    """这一段交回来的还是英文，其实没译。

    原文得是成句的英文：至少 12 个英文词，其中至少 3 个是小写的虚词（the、of、which……）。
    人名列表、书名、产品名凑不够，模型原样留着不算没译。译文里英文字母还有原文的一半以上、
    汉字不到原文字母数的 5%，就是把英文交了回来；只把「MA：」换成「马克：」、后面整段照抄英文的也算。
    译得太短（漏了内容）不归这里管。网址不算词：脚注里一串出处网址，模型照原样留着也不算没译
    （11-14 补串段时 22089 三条这样的脚注被当成交回英文，单独重译两次还是网址，先放了英文）。
    11-11 全库抽查：模型把下一段的中文一起写进这一段，下一段原样交回英文，以前的核对都放行了。
    """
    words = _ENGLISH_WORD.findall(_prose(source))
    if len(words) < 12 or sum(word in _FUNCTION_WORDS for word in words) < 3:
        return False
    letters = sum(len(word) for word in words)
    shown = _prose(target)
    kept = sum(len(word) for word in _ENGLISH_WORD.findall(shown))
    return kept >= letters * 0.5 and len(_HAN.findall(shown)) < letters * 0.05


# 一次请求最多送几段（service.TRANSLATE_BATCH_MAX_SEGMENTS）。译文整体错开只会发生在同一次回答里，
# 比两段中文、圈出要重译的范围都按这个跨度。
COPY_SPAN = 12
# 一段的中文整段写进了相近一段时，被包含的那段至少这么多汉字（一整句）才算。11-14 线上对照页里，
# 小标题、术语、对话里重说一遍的短语最长 13 个汉字，多带了一段的导语最短 17 个。
SWALLOWED_HAN = 16
# 一段英文有这么多比例的词按顺序出现在另一段英文里，就当成同一段话：中文一样或包含都是对的。
SAME_WORDS = 0.9
_WORD = re.compile(r"[^\W_]+")


def _bare(value: str) -> str:
    """一段显示出来的字，去掉标签、标点和空白，不分大小写。比两段是不是同一段话用。"""
    return re.sub(r"[\W_]+", "", html.unescape(_TAG.sub("", value or ""))).casefold()


def _words(value: str) -> list[str]:
    """一段显示出来的词，不分大小写。"""
    return _WORD.findall(html.unescape(_TAG.sub(" ", value or "")).casefold())


def _within(short: list[str], long: list[str]) -> bool:
    """``short`` 的词有 ``SAME_WORDS`` 以上按顺序出现在 ``long`` 里。"""
    if not short:
        return True
    matcher = difflib.SequenceMatcher(None, short, long, autojunk=False)
    return sum(block.size for block in matcher.get_matching_blocks()) >= len(short) * SAME_WORDS


def copied_targets(sources: Sequence[str], targets: Sequence[str], *, span: int = COPY_SPAN) -> list[int]:
    """相隔不到 ``span`` 段的两段，一段的中文整段又出现在另一段的中文里，英文却对不上：返回这几段的位置。

    两种都是模型把一段的中文写到了别的段，数字、结构、交回英文的核对都看不出来：

    - 整体错开一格：一段的中文没了，后面几段各拿了下一段的中文，到某一段又对上，它和前一段写成了
      同一段话（11-11 21938 引的 Andreessen 那几句）。两段中文一字不差。
    - 多带了一段：这一段的中文前面或后面多写了相邻一段的整段中文，相邻那段自己的中文也在
      （11-14 线上对照页里十来篇：22537、22999 下一段的中文开头先写了一遍导语；22384 一段多写了后面那段，
      后面几段跟着错开）。一段的中文是另一段中文的一部分。

    整段比，去掉标签、标点和空白，不分大小写。两段中文一样时，不到 8 个汉字的（「是的。」这类）不算；
    一段中文包含另一段时，被包含的那段要有 ``SWALLOWED_HAN`` 个汉字以上：小标题、术语、插话本来就常出现在
    别的段里（「先有鸡还是先有蛋」「使用的目的和性质」「以苹果一贯的方式」）。
    英文也对得上的不算：两段中文一样时，一段英文包含另一段（同一段话又引一遍、前面多了说话人；目录里的
    小标题和正文里大小写、连字符不同的同一个小标题）；一段中文包含另一段时，长的那段英文也包含短的那段
    （作者自己把前面那句又引了一遍）。包含不必一字不差：短的那段英文九成以上的词（``SAME_WORDS``）按顺序
    出现在长的那段里就算，同一句话又引一遍时换了一个词（Such / The）、口语里重说一遍（love / like）、
    多打了一个词，中文本来就该一样。错开一格的两段英文是不同的话，词对得上的不到两成；Andreessen 那几句
    句式一样、只换了词，也只对上八成。
    原文本来就写着这段中文的也不算：中文文章里先引一句英文、下一段作者自己写了中文译文（8505 引的名言，
    下一段是「中文：“Unlearning（破除旧学）并非遗忘……”」），那一段照原文交回，自然包含上一段译出来的中文。
    一段的中文包含另一段时看长的那段原文；两段中文一样时看哪一段原文都行。
    """
    bare_sources = [_bare(item) for item in sources]
    bare_targets = [_bare(item) for item in targets]
    words: dict[int, list[str]] = {}

    def same(short: int, long: int) -> bool:
        if bare_sources[short] in bare_sources[long]:
            return True
        for index in (short, long):
            if index not in words:
                words[index] = _words(sources[index])
        return _within(words[short], words[long])

    found: set[int] = set()
    for inner, target in enumerate(bare_targets):
        han = len(_HAN.findall(target))
        if han < 8:
            continue
        for outer in range(max(0, inner - span + 1), min(len(bare_targets), inner + span)):
            other = bare_targets[outer]
            if outer == inner or target not in other:
                continue
            if target != other and han < SWALLOWED_HAN:
                continue
            if target in bare_sources[outer] or (target == other and target in bare_sources[inner]):
                continue
            if same(inner, outer) or (target == other and same(outer, inner)):
                continue
            found.update((inner, outer))
    return sorted(found)


def _to_translate(item: object) -> bool:
    """回执里这一段是不是要译的段：原文去掉标签后有拉丁字母，和 segments.translatable_blocks 同一条。
    分批、相邻都只数这些段，原文就是中文、不用译的段不算。"""
    if not isinstance(item, dict):
        return False
    source, target = item.get("source"), item.get("target")
    return isinstance(source, str) and isinstance(target, str) and bool(_LATIN.search(_TAG.sub("", source)))


def numbers_agree(source: str, target: str) -> bool:
    """数字按事实原序保留。

    字符级相同通常直接过，避免把版本号约成小数。两边数字串一样但数量级不同
    （10 billion 写成 10亿）仍然是另一个数。数字串不同才走日期、单位和财季的等值。
    """
    if numeric_anchors(source) == numeric_anchors(target):
        return not digits_hide_scale_change(source, target)
    return same_numeric_facts(source, target)


def leaf_problem(source: str, target: str) -> str | None:
    """结构和数字一起核对。

    译制写入不再因为一段数字对不上整篇作废（见 ``receipt`` 和 ``misplaced_slot``）。
    旧粗段按句展开（``anchored_legacy_reflow``）没有回执，只能拿数字确认对应，仍用这一条。
    """
    problem = structure_problem(source, target)
    if problem:
        return problem
    return None if numbers_agree(source, target) else "numbers"


def misplaced_slot(sources: Sequence[str], targets: Sequence[str], flagged: Sequence[int]) -> int | None:
    """数字没对上的一段，若和同一批另一段原文的数字正好一致，就是串段，不是译法不同。

    返回第一个串段的下标，没有返回 None。另一段原文没有必须对上的数字时不拿来比，
    免得「都没有数字」互相对上。另一段的数这一段原文里全都有时也不拿来比：两段都写着
    January 2007，或者那一段只有 F1 这种夹在词里的数，译文对上它，同样可能只是这一段
    把 the next day 写成「第二天」、把 a thousand 写成「一千」，数字分不出是不是串了段，
    交给待核（number_review）。只有译文对上的那一段带着这一段没有的数，才算串段。「最近几个月」
    「几年」这种约数哪一段都写，也不拿来比：这一段的 in the coming months 译成「未来几个月」是对的。
    """
    from collections import Counter

    if not flagged:
        return None
    hard = [Counter({fact: count for fact, count in hard_fact_counts(source).items() if "~" not in fact[1]})
            for source in sources]
    for index in flagged:
        own = Counter(numeric_anchors(sources[index]))
        if own and own == Counter(numeric_anchors(targets[index])):
            # 数字还是这一段自己的，只是换了先后（「在20个国家有1000名员工」）。
            continue
        for other, source in enumerate(sources):
            if other == index or not hard[other] or not (hard[other] - hard[index]):
                continue
            if numbers_agree(source, targets[index]):
                return index
    return None


def materialize(value: str) -> str:
    """把虚拟 br／长句叶子落成实际节点，保留非译内容和容器，读写共用。"""
    return materialized(value)[0]


def materialized(value: str) -> tuple[str, list[Segment]]:
    """（materialize 的结果, 它切出来的叶子段）。"""
    entries, result = rewrite_segments(value, lambda _index, own: own) if value.strip() else ([], value)
    settled = iter_segments(result)
    if len(settled) != len(entries):
        raise AlignmentError("materialize-count")
    # 只容许空白格式变化；代码、资源以及文字顺序／重数必须都在。
    before, after = Resources(value), Resources(result)
    def plain(text):
        return "".join(html.unescape(_TAG.sub("", text)).split())
    if plain(value) != plain(result) or (before.links, before.media, before.codes) != (
        after.links, after.media, after.codes
    ):
        raise AlignmentError("materialize-content")
    return result, settled


def pipeline_matches(recorded: object) -> bool:
    """回执上记的清洗、切段版本和现在一样。11-09 以前的回执多记一项 prompt，不算在内。"""
    if not isinstance(recorded, dict):
        return False
    return {key: value for key, value in recorded.items() if key != "prompt"} == PIPELINE


def prompt_versions(provenance: dict | None) -> list[int]:
    """回执里的段是按第几版提示词译的（复用过旧段的回执不止一版）。没有回执的旧稿返回空。"""
    if not isinstance(provenance, dict):
        return []
    found = provenance.get("prompt_versions")
    if found is None:
        pipeline = provenance.get("pipeline")
        legacy = pipeline.get("prompt") if isinstance(pipeline, dict) else None
        found = [] if legacy is None else [legacy]
    try:
        return sorted({int(item) for item in found})
    except (TypeError, ValueError):
        return []


def source_manifest(source: str, *, pipeline: dict | None = None) -> dict:
    """``pipeline`` 只在核对旧回执时传：指纹按回执自己记的那份流水线算。"""
    pipeline = dict(PIPELINE if pipeline is None else pipeline)
    source = canonical_html(materialize(source))
    entries = []
    for top, block in enumerate(top_level_blocks(source)):
        for local, segment in enumerate(iter_segments(block)):
            ordinal = len(entries)
            source_hash = digest(canonical_html(segment.html))
            entries.append({
                "id": f"s-{ordinal}-{source_hash[:16]}", "ordinal": ordinal, "path": [top, local],
                "source_hash": source_hash, "source": segment.html,
            })
    return {
        "schema": SCHEMA_VERSION, "pipeline": pipeline, "source_snapshot": source,
        "source_fingerprint": digest({"pipeline": pipeline, "source": source, "segments": entries}),
        "segments": entries,
    }


def _skeleton(value: str) -> str:
    return canonical_html(rewrite_segments(value, lambda index, _own: f"<p>TXSLOT{index}</p>")[1])


def shape_problem(manifest: dict, translated: str, targets: list[Segment] | None = None) -> str | None:
    """写回以后槽位数和外壳是不是还和原文一样。不一样返回 ``receipt-count`` 或 ``receipt-skeleton``。

    targets 是译文切出来的叶子段，已经切过的给它，不再切一遍。"""
    if len(iter_segments(translated) if targets is None else targets) != len(manifest["segments"]):
        return "receipt-count"
    if _skeleton(manifest["source_snapshot"]) != _skeleton(translated):
        return "receipt-skeleton"
    return None


def _signed_segments(manifest: dict, translated: str) -> list[dict]:
    """槽位数、外壳和每个槽位的资源都对上了，返回回执里逐段的那一份；对不上抛 AlignmentError。"""
    targets = iter_segments(translated)
    problem = shape_problem(manifest, translated, targets)
    if problem:
        raise AlignmentError(problem)
    entries = []
    for source, target in zip(manifest["segments"], targets, strict=True):
        problem = structure_problem(source["source"], target.html)
        if problem:
            raise AlignmentError(f"slot-{source['ordinal']}-{problem}")
        entries.append({**source, "target": target.html, "target_hash": digest(canonical_html(target.html))})
    return entries


def receipt(
    manifest: dict, translated: str, *, model: str = "", untranslated: Sequence[int] = (),
    prompts: Sequence[int] = (), segment_prompts: dict[int, int | None] | None = None,
) -> dict:
    """每个槽位的资源和完整外壳都通过，才签发可持久化回执。

    数字对不上的槽位照签，序号记进 ``number_review``。``untranslated`` 是这次没译出来、
    先放英文的槽位序号（那一段的 target 就是原文）。``prompts`` 是这篇里的段用过哪几版提示词，
    不传就是现在这一版。``segment_prompts`` 是每个槽位按第几版提示词译的（序号 → 版本，不知道的写 None），
    记成和 ``segments`` 一样长的 ``segment_prompts``：整篇重译被打断时，下次只重译旧版的段（审核 T2）。
    ``verify`` 这几项都不比较：数字规则以后再改、补译了哪几段、换了提示词，
    已经入库的回执都不会因此变成不兼容、整页退成两栏。
    """
    entries = _signed_segments(manifest, translated)
    gaps = sorted(set(untranslated))
    review = [entry["ordinal"] for entry in entries
              if entry["ordinal"] not in gaps and not numbers_agree(entry["source"], entry["target"])]
    signed = {**manifest, "segments": entries, "target_hash": digest(canonical_html(translated)), "model": model,
              "semantic_status": "not-reviewed", "number_review": review, "untranslated": gaps,
              "prompt_versions": sorted({int(item) for item in prompts} or {PROMPT_VERSION})}
    if segment_prompts is not None:
        signed["segment_prompts"] = [
            None if entry["ordinal"] in gaps or segment_prompts.get(entry["ordinal"]) is None
            else int(segment_prompts[entry["ordinal"]])
            for entry in entries
        ]
    return signed


def untranslated_slots(provenance: dict | None) -> list[int]:
    """回执里没译出来、先放英文的槽位序号。没有回执或旧回执返回空。"""
    if not isinstance(provenance, dict):
        return []
    try:
        return sorted({int(item) for item in provenance.get("untranslated") or []})
    except (TypeError, ValueError):
        return []


def reuse_key(segment: str) -> str:
    """一段原文的身份，按它复用已有译文。

    和回执里的 ``source_hash`` 一样看整段 HTML（字、链接、图片、代码、标签），只是不看
    ``data-src-para`` 的编号：编号从全文开头数，前面多切出或少切出一段，后面每段的编号都变，原文其实没变。
    空元素写成 ``<br />`` 还是 ``<br>`` 也不看：回执里的原文是 ``<br />``，``translatable_blocks`` 切出来的是 ``<br>``，
    带换行的段字一个没变也认不出来，每次再译都重问模型，只重签时被当成要调模型（线上 22277 因此一直留着「AT&T;」）。
    """
    return digest(canonical_html(_VOID_TAG.sub(_void_open, _SRC_PARA_ATTR.sub("", segment or ""))))


def segment_prompts(provenance: dict | None) -> dict[int, int | None]:
    """回执里每个槽位按第几版提示词译的。回执逐段记了的照记的；没记、整篇只用过一版的就是那一版；
    没记又混着几版的（11-14 以前整篇重译被打断、或个别段退回旧译文的）不知道，记 None。"""
    if not isinstance(provenance, dict):
        return {}
    entries = provenance.get("segments") or []
    found = provenance.get("segment_prompts")
    versions = prompt_versions(provenance)
    fallback = versions[0] if len(versions) == 1 else None
    recorded = isinstance(found, list) and len(found) == len(entries)
    result: dict[int, int | None] = {}
    for position, item in enumerate(entries):
        try:
            ordinal = int(item["ordinal"])
            value = found[position] if recorded else fallback
            result[ordinal] = None if value is None else int(value)
        except (KeyError, TypeError, ValueError):
            continue
    return result


def stale_prompt(provenance: dict | None) -> bool:
    """回执里还有不是现在这一版提示词译的段（或者混着几版、分不清是哪几段）。没回执的旧稿不算，另归 legacy。"""
    versions = prompt_versions(provenance)
    return bool(versions) and versions != [PROMPT_VERSION]


def reusable_targets(provenance: dict | None) -> dict[str, list[str]]:
    """``reusable_segments`` 只要译文、不要提示词版本。"""
    return {key: [target for target, _prompt in found] for key, found in reusable_segments(provenance).items()}


def reusable_segments(provenance: dict | None) -> dict[str, list[tuple[str, int | None]]]:
    """回执里能原样再用的译文段，按 ``reuse_key`` 分组，组里保持原文里的先后。

    只收这一版清洗、切段签的回执里、自己校验值对得上、资源和原文一致的段；没译出来先放英文的段
    （``untranslated``）不收，串段的那一片也不收：交回英文、其实没译的段和它前后各一段，
    相近两段英文不同、中文一样的段和它前后各 ``COPY_SPAN - 1`` 段（都只数要译的段）。没有回执的旧稿返回空，
    只能整篇重译。每段带上它是第几版提示词译的（``segment_prompts``）：直接用还是只在重译失败时退回用，由译制决定。
    存下来的「&T;」这种认不得的实体（以前解析器补了分号，页面显示「AT&T;」）改回 ``&amp;T``；原文写着
    ``&lt;…&gt;``、译文里却被当成标签吞掉一截字的段（多出原文没有的、不是 HTML 元素的标签）不收，要重译（审核 T1）。
    """
    if not isinstance(provenance, dict):
        return {}
    if provenance.get("schema") != SCHEMA_VERSION or not pipeline_matches(provenance.get("pipeline")):
        return {}
    skip = set(untranslated_slots(provenance))
    entries = provenance.get("segments") or []
    # 交回英文、其实没译的段（echoed_slots）多半是旁边一段把它的中文一起写了：这一段和前后各一段都不复用，
    # 再译时三段一起重译，中文不会一句写两遍。英文不同、中文一样的段（copied_slots）是同一次回答里的译文
    # 整体错开了，从哪一段开始错看不出来：一次回答最多 COPY_SPAN 段，它前后各 COPY_SPAN - 1 段都不复用。
    # 相邻按要译的段数，原文就是中文、不用译的段不算。
    echoed = set(echoed_slots(provenance))
    copied = set(copied_slots(provenance))
    order = [position for position, item in enumerate(entries) if _to_translate(item)]
    near: set[int] = set()
    for rank, position in enumerate(order):
        try:
            ordinal = int(entries[position]["ordinal"])
        except (KeyError, TypeError, ValueError):
            continue
        radius = COPY_SPAN - 1 if ordinal in copied else 1 if ordinal in echoed else 0
        if radius:
            near.update(order[max(0, rank - radius) : rank + radius + 1])
    prompts = segment_prompts(provenance)
    found: dict[str, list[tuple[str, int | None]]] = {}
    for position, item in enumerate(entries):
        try:
            ordinal = int(item["ordinal"])
            if ordinal in skip or position in near:
                continue
            source, target = item["source"], item["target"]
            if (digest(canonical_html(source)) != item["source_hash"]
                    or digest(canonical_html(target)) != item["target_hash"]
                    or structure_problem(source, target)
                    or set(unknown_elements(target)) - set(unknown_elements(source))):
                continue
        except (KeyError, TypeError, ValueError):
            continue
        found.setdefault(reuse_key(source), []).append(
            (repair_entities(target, source), prompts.get(ordinal))
        )
    return found


def echoed_slots(provenance: dict | None) -> list[int]:
    """回执里交回英文、其实没译的槽位序号（``untranslated_english``）。先放英文的段（untranslated）本来就记着，不算。"""
    if not isinstance(provenance, dict):
        return []
    gaps = set(untranslated_slots(provenance))
    found = []
    for item in provenance.get("segments") or []:
        try:
            ordinal = int(item["ordinal"])
            if ordinal not in gaps and untranslated_english(item["source"], item["target"]):
                found.append(ordinal)
        except (KeyError, TypeError, ValueError):
            continue
    return found


def copied_slots(provenance: dict | None) -> list[int]:
    """回执里相隔不到 COPY_SPAN 段（只数要译的段）、英文不同中文却一字不差的槽位序号（``copied_targets``）。"""
    if not isinstance(provenance, dict):
        return []
    entries = [item for item in provenance.get("segments") or [] if _to_translate(item)]
    found = []
    for position in copied_targets([item["source"] for item in entries], [item["target"] for item in entries]):
        try:
            found.append(int(entries[position]["ordinal"]))
        except (KeyError, TypeError, ValueError):
            continue
    return found


def unverified_numbers(provenance: dict | None) -> list[int]:
    """按现在的数字规则重算回执里数字没对上的槽位序号。没有回执的旧稿返回空。没译出来的段不算。"""
    if not isinstance(provenance, dict):
        return []
    found = []
    gaps = set(untranslated_slots(provenance))
    for item in provenance.get("segments") or []:
        try:
            if int(item["ordinal"]) not in gaps and not numbers_agree(item["source"], item["target"]):
                found.append(int(item["ordinal"]))
        except (KeyError, TypeError, ValueError):
            continue
    return found


@dataclass(frozen=True)
class MappingState:
    status: str
    reason: str = ""


def verify(source: str, translated: str, provenance: dict | None) -> MappingState:
    if provenance is None or provenance == {}:
        return MappingState("legacy", "missing-provenance")
    if not isinstance(provenance, dict):
        return MappingState("incompatible", "invalid-receipt")
    if provenance.get("schema") != SCHEMA_VERSION or not pipeline_matches(provenance.get("pipeline")):
        return MappingState("incompatible", "pipeline-version")
    try:
        # 指纹按回执自己记的流水线算：11-09 以前签的回执，pipeline 里多一项 prompt。
        current = source_manifest(source, pipeline=provenance["pipeline"])
        if current["source_fingerprint"] != provenance.get("source_fingerprint"):
            return MappingState("incompatible", "source-fingerprint")
        # 只重签逐段那一份，不重核数字：number_review 本来就不比（见 receipt），文章页每次打开都走这里，
        # 6 万字的 Stratechery 每段数字重核一遍要 0.46 秒，算完就扔。
        if (_signed_segments(current, translated) != provenance.get("segments")
                or digest(canonical_html(translated)) != provenance.get("target_hash")):
            return MappingState("incompatible", "target-receipt")
    except (AlignmentError, TypeError, KeyError, ValueError):
        return MappingState("incompatible", "invalid-receipt")
    return MappingState("mapped")


def reconstruction(source: str, provenance: dict) -> str | None:
    """只生成候选，不写库；必须能恢复到原回执的完整目标校验值。"""
    try:
        candidate = splice_segments(provenance["source_snapshot"], {
            item["ordinal"]: item["target"] for item in provenance["segments"]
        })
        if verify(source, candidate, provenance).status == "mapped":
            return candidate
    except (KeyError, TypeError, AlignmentError):
        pass
    return None


def anchored_legacy_reflow(source: str, translated: str) -> tuple[str, str] | None:
    """旧粗段可无损按句展开时，用逐段有序唯一的数字／资料锚点核对，不签发回执。"""
    before = (materialize(source), materialize(translated))
    candidates = tuple(materialize(split_sentence_paragraphs(value)) for value in before)
    left, right = (iter_segments(value) for value in candidates)
    if len(left) <= 1 or len(left) != len(right):
        return None
    anchors = []
    for en, zh in zip(left, right, strict=True):
        facts = Resources(en.html)
        key = (tuple(numeric_anchors(en.html)), tuple(facts.links))
        if not any(key) or leaf_problem(en.html, zh.html):
            return None
        anchors.append(key)
    if len(set(anchors)) != len(anchors):
        return None
    for old, new in zip(before, candidates, strict=True):
        old_facts, new_facts = Resources(old), Resources(new)
        def plain(value):
            return re.sub(r"\s+", "", html.unescape(_TAG.sub("", value)))
        if (plain(old) != plain(new)
                or (old_facts.links, old_facts.media, old_facts.codes)
                != (new_facts.links, new_facts.media, new_facts.codes)):
            return None
    return candidates
