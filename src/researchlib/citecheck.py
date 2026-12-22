"""问库回答的引用核对。纯规则，不再调模型。

模型被要求每句带 [n]，但没人检查第 n 段里是不是真有这句话。这里逐句对一遍，对不上的列出来：

- 引用了不存在的编号；
- 句子里的数字（两位以上、带小数、百分比、倍数）在所引段落里找不到——数字是证据锚点，张冠李戴最伤；
- 引号里的话在所引段落里找不到；
- 句子点了某位作者的名，所引段落却都不是他写的；
- 句子写了具体日期，和所引段落的发布日期、正文都对不上；
- 和所引段落几乎没有一样的说法（引错了段）。

没有出处的陈述句也会提示。查出来的是「需要回原文核对」，不一定是错。
出处写在整句末尾时，前面用分号隔开的分句、行首加粗的小结都算这个出处的，照样核数字和引语；
小标题和「资料只覆盖了谁、哪几年」这类交代资料范围的话不要出处。以前这三种都报「这句没有标注出处」，
一篇回答 20 条提示里常有十七八条是它们，数字、引语对不上的真问题被挤到上限以外（11-27）。

回答每句开头带标签（【事实】【观点·作者】【推断】，见 ask.ANSWER_FORMAT）。标成【推断】的句子是模型从前面带出处的内容
推出来的，资料里没有人这样说过，可以不带出处：不报「这句没有标注出处」，分号接着写的后半句也算推断。
推断带了 [n] 的照常核数字、引语、作者和日期，只是不查「几乎没有一样的说法」（推断本来就换了说法）；
推断里写了数字却没带出处的，报「推断里的数字没有出处」，数字只能照抄带出处的原文。
标签本身不算句子里的说法：「【观点·方伟】」里的方伟照旧要和所引段落的作者对上。

所引段落是没译的英文原文时，中文句子和它字对字比不了：不查「几乎没有一样的说法」，中文引语也不按原文找；
数字照查，英文拼出来的数（forty-seven、two hundred）也算；换了单位的按数值比（4700 万 = 47 million，
32 亿 = $3.2 billion）。引语和原文只差「的」「了」这类虚字的不算对不上。

公司财报的表格按千元、百万元列数，单位只在表名里写一次，回答里换算成「28.3 亿元」：按表名里的单位换过去，
四舍五入到回答写的那一位相等就算对上（见 _filing_numbers）。
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from decimal import Decimal

from researchlib.financial_evidence import Number, numbers

_CLAIM = re.compile(r"[^。！？!?；;\n]+(?:[。！？!?；;]+)?(?:\s*\[\d{1,3}\])*")
_INLINE_QUOTE = re.compile(r'「[^「」\n]*」|“[^“”\n]*”|"[^"\n]*"')
_QUOTE_STOPS = "。！？!?；;"
_QUOTED_PUNCTUATION = str.maketrans(dict.fromkeys(_QUOTE_STOPS, " "))
_AFTER_QUOTE_REF = re.compile(r"[ \t]*\[\d{1,3}\]")
_REF = re.compile(r"\[(\d{1,3})\]")
# 月要在 1 到 12、日要在 1 到 31，两个分隔符要一样（或「年…月」）：以前「2024年34.0亿元」被读成 2024-34-00，
# 报「日期和所引段落对不上」，34.0 亿这个数反而没核。
_MONTH = r"(?:0?[1-9]|1[0-2])"
_DAY = r"(?:0?[1-9]|[12]\d|3[01])"
_YMD = (
    r"(?<!\d)(?P<year>\d{4})\s*(?:(?P<sep>[-/.])\s*(?P<month>M)\s*(?P=sep)|年\s*(?P<month_cn>M)\s*月)"
    r"\s*(?P<day>D)(?![\d.])\s*日?"
).replace("M", _MONTH).replace("D", _DAY)
_FULL_DATE = re.compile(_YMD)
# 「2026-03-18/09-01」「2025-07-30、10-27」：同一年里的几个日期，后面的省了年份。补全了再核对，
# 否则省掉年份的月和日被当成数字（「数字 09 不在所引段落里」）。后面跟着量级、单位的是数的范围，不算日期。
_DATE_LIST = re.compile(
    r"(?<!\d)(?P<year>\d{4})(?P<sep>[-.])\d{1,2}(?P=sep)\d{1,2}(?!\d)"
    r"(?P<rest>(?:\s*[/、，,和及与]\s*(?:0?[1-9]|1[0-2])(?P=sep)(?:0?[1-9]|[12]\d|3[01])(?!\d|\s*[%％‰万亿倍元个]))+)"
)
_SHORT_DAY = re.compile(r"(?<![\d.-])(\d{1,2})([-.])(\d{1,2})(?![\d.])")
_DATE_LIKE = re.compile(
    re.sub(r"\?P<\w+>", "?:", _YMD.replace("(?P=sep)", "[-/.]"))
    # 只写到月（「2025-04 至 2026-10」）：月份补零的才算，「2025-4」可能是数的范围。
    + r"|(?<![\d.])(?:19|20)\d{2}\s*[-/]\s*(?:0[1-9]|1[0-2])(?![\d.])"
    r"|(?<!\d)\d{4}\s*年(?:\s*\d{1,2}\s*月)?(?:\s*\d{1,2}\s*日)?"
    r"|(?<!\d)\d{1,2}\s*月\s*\d{1,2}\s*日"
    # 只写月份（「12月」）、两位年份（「24年」）：和所引段落的发布日期一起看，不当数字核。「24年代」不算。
    r"|(?<![\d.])(?:1[0-2]|0?[1-9])\s*月(?!\d)"
    r"|(?<![\d.])\d{2}\s*年(?![代\d])"
    r"|(?<![\dA-Za-z])(?:FY|Q|H)\d{1,4}"
    r"|(?<!\d)\d{2,4}\s*(?:财年|年度|季度|Q[1-4])"
)
# 回答分点写的序号（「10. 」「3、」「(2) 」）不是要核的数。
_LIST_MARK = re.compile(r"(?m)^\s*(?:[-*+]\s*)?(?:\d{1,3}[.、)）](?!\d)|[(（]\d{1,3}[)）])\s*")
_QUOTED = re.compile(r"「([^」]{4,})」|“([^”]{4,})”|\"([^\"]{4,})\"")
_KEEP = re.compile(r"[0-9A-Za-z一-鿿]+")
_CJK_RUN = re.compile(r"[一-鿿]+")
_FULLWIDTH = str.maketrans("０１２３４５６７８９．％", "0123456789.%")
# 太常见、不说明是不是同一件事的字对。
_COMMON_BIGRAMS = frozenset(
    {
        "认为", "表示", "指出", "提到", "觉得", "判断", "我们", "他们", "这个", "一个", "没有", "可以", "因为", "所以",
        "以及", "已经", "目前", "公司", "作者", "文章", "资料", "观点", "看法", "方面", "问题", "这是", "也是", "就是",
        "还是", "但是", "如果", "这些", "那些", "其中", "可能", "需要", "进行", "通过", "对于", "关于", "之后", "之前",
    }
)
MAX_FLAGS = 20
_CJK_CHAR = re.compile(r"[一-鿿]")
_LATIN_CHAR = re.compile(r"[A-Za-z]")
# 汉字占字母和汉字合计不到这个比例，算外文段落。
FOREIGN_CJK_SHARE = 0.3
# 引语里这些虚字多一个少一个不改意思，比对时去掉。
_PARTICLES = str.maketrans("", "", "的了地得之着")
_EN_SMALL = {
    word: value
    for value, word in enumerate(
        "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen"
        " sixteen seventeen eighteen nineteen".split()
    )
}
_EN_TENS = {
    word: 10 * value
    for value, word in enumerate("_ _ twenty thirty forty fifty sixty seventy eighty ninety".split())
    if word != "_"
}
_EN_SCALES = {"hundred": 100, "thousand": 10**3, "million": 10**6, "billion": 10**9, "trillion": 10**12}
_EN_WORD = "|".join(sorted([*_EN_SMALL, *_EN_TENS, *_EN_SCALES], key=len, reverse=True))
_EN_NUMBER = re.compile(rf"\b(?:{_EN_WORD})(?:[\s-]+(?:and[\s-]+)?(?:{_EN_WORD}))*\b", re.IGNORECASE)


def _plain(text: str) -> str:
    return "".join(_KEEP.findall((text or "").translate(_FULLWIDTH))).lower()


def _digits(text: str) -> str:
    """数字之间的千分位逗号去掉；空白收成一个空格，不删：「收入 100\n2024 年」删了空白就粘成 1002024。"""
    text = re.sub(r"(?<=\d)[,，](?=\d)", "", (text or "").translate(_FULLWIDTH))
    return re.sub(r"\s+", " ", text)


def _loose(text: str) -> str:
    return _plain(text).translate(_PARTICLES)


def _foreign(text: str) -> bool:
    """主要是外文（多半是没译的英文原文）。"""
    cjk = len(_CJK_CHAR.findall(text or ""))
    latin = len(_LATIN_CHAR.findall(text or ""))
    return latin > 0 and cjk < FOREIGN_CJK_SHARE * (cjk + latin)


def _english_numbers(text: str) -> list[str]:
    """英文里拼出来的数换成阿拉伯数字：forty-seven → 47，two hundred → 200，a/one million → 1000000。"""
    found: list[str] = []
    for match in _EN_NUMBER.finditer(text or ""):
        total = current = 0
        for word in re.split(r"[\s-]+", match.group(0).lower()):
            if word in _EN_SMALL:
                current += _EN_SMALL[word]
            elif word in _EN_TENS:
                current += _EN_TENS[word]
            elif word == "hundred":
                current = (current or 1) * 100
            elif word in _EN_SCALES:
                total += (current or 1) * _EN_SCALES[word]
                current = 0
        found.append(str(total + current))
    return found


def _bigrams(text: str) -> set[str]:
    found: set[str] = set()
    for run in _CJK_RUN.findall(text or ""):
        for index in range(len(run) - 1):
            pair = run[index : index + 2]
            if pair not in _COMMON_BIGRAMS:
                found.add(pair)
    return found


def split_claims(answer: str, *, include_uncited: bool = False) -> list[tuple[str, list[int]]]:
    """回答切成带出处的句子：[(句子, [n...])]。[n] 写在句号后面的也算这一句的。"""
    return [(text, refs) for text, refs, _start, _end in _claim_spans(answer, include_uncited=include_uncited)]


def _claim_spans(answer: str, *, include_uncited: bool = False) -> list[tuple[str, list[int], int, int]]:
    """split_claims 再带上每句在回答里的起止位置：[(句子, [n...], 起, 止)]。"""
    def mask_quote(match: re.Match) -> str:
        quote = match.group()
        masked = quote.translate(_QUOTED_PUNCTUATION)
        # 引语自己结束一句并紧跟 [n] 时，把分界放在闭引号后；「……。」说明……[n] 则是同一句。
        if quote[-2] in _QUOTE_STOPS and _AFTER_QUOTE_REF.match(match.string, match.end()):
            return masked[:-1] + "。"
        return masked

    # 只在等长副本上找分界，核对和分批摘录始终取回答原字。未闭合的引号不跨行吞掉后文。
    masked = _INLINE_QUOTE.sub(mask_quote, answer or "")
    claims: list[tuple[str, list[int], int, int]] = []
    for match in _CLAIM.finditer(masked):
        text = answer[match.start():match.end()].strip()
        refs = [int(item) for item in _REF.findall(text)]
        statement = text.rstrip("* ").strip()
        uncited = (
            include_uncited and len(_plain(statement)) >= 4
            and not statement.startswith(("#", "|", "`"))
            and not statement.endswith(("？", "?", "：", ":"))
            and statement.strip("。！! ") not in {"资料不足", "库里没有相关内容", "没有相关内容", "资料里没看到"}
        )
        if refs or uncited:
            claims.append((text, list(dict.fromkeys(refs)), match.start(), match.end()))
    return claims


_LIST_ITEM = re.compile(r"\s*(?:[-*+]\s+|\d{1,3}[.、)）]\s*|[(（]\d{1,3}[)）]\s*)")
# 句首的标签：【事实】【观点·方伟】【推断】。方括号、圆括号的写法也认，前后可以有加粗。
# 空白用占有量词（*+），一长串空白也不回溯（见 AGENTS.md「一条坏输入不能卡死」）。
_LABEL = re.compile(
    r"^\s*+(?:\*\*)?+\s*+[【\[（(](事实|观点|推断)(?:[·・:：\s]++([^】\]）)]{1,20}))?[】\]）)]\s*+(?:\*\*)?+\s*+"
)
LABELS = ("事实", "观点", "推断")


def _split_label(text: str) -> tuple[str, re.Match | None, str]:
    """(行首的列表符号, 句首标签, 标签后面的正文)。只认行首的列表符号，句中的「1.」不动。"""
    text = text or ""
    head = _LIST_ITEM.match(text)
    prefix = head.group(0) if head else ""
    rest = text[len(prefix):]
    match = _LABEL.match(rest)
    return prefix, match, rest[match.end():] if match else rest


def sentence_label(text: str) -> str:
    """句首标的是哪一类：「事实」「观点」「推断」，没标是空字符串。列表符号、行首加粗不算。"""
    _prefix, match, _rest = _split_label(text)
    return match.group(1) if match else ""


def _drop_label(text: str) -> str:
    """去掉句首标签，算「一样的说法」时不让「事实」「推断」这两个字凑数。作者名留在句子里照旧核。"""
    prefix, match, rest = _split_label(text)
    if not match:
        return text
    return f"{prefix}{match.group(2) or ''} {rest}"


_SENTENCE_END = "。！？!?"
_CLAUSE_END = "；;"
# 交代资料范围的话（提示词要求回答说明资料只覆盖了谁、哪几年、缺什么）：不带要核的数时不要出处。
_ABOUT_SOURCES = ("资料", "库里", "覆盖说明")


def _bold_lead(answer: str, text: str, end: int) -> bool:
    """行首加粗的小结（「**口径：……。** 方伟在……[6]」里加粗的那句）：整句在一对 ** 里，后面接着正文。"""
    body = _LIST_ITEM.sub("", text, count=1)
    if not body.startswith("**"):
        return False
    inner = body[2:]
    return inner.endswith("**") and "**" not in inner[:-2] or ("**" not in inner and answer[end:end + 2] == "**")


def _later_refs(answer: str, spans: list, index: int) -> list[int]:
    """没带出处的分句往后借：同一行里这句话说完以前（分号隔开的后半句，或加粗小结后面的正文）写的出处。"""
    text, _refs, _start, end = spans[index]
    if not (text.rstrip("* ").endswith(tuple(_CLAUSE_END)) or _bold_lead(answer, text, end)):
        return []
    for later, refs, start, later_end in spans[index + 1:]:
        if "\n" in answer[end:start]:
            break
        if refs:
            return refs
        if not later.rstrip("* ").endswith(tuple(_CLAUSE_END)):
            break
        end = later_end
    return []


def _about_sources(text: str) -> bool:
    """交代资料范围的话：以「资料」「库里」「覆盖说明」开头、不带要核的数字。"""
    statement = _LIST_ITEM.sub("", text, count=1).lstrip("* ")
    return statement.startswith(_ABOUT_SOURCES) and not any(True for _ in _claim_numbers(text))


def _needs_no_source(answer: str, text: str, start: int, end: int) -> bool:
    """没带出处也不用提示的：小标题（独占一行、不是列表项、没有句末标点）、加粗的小结。
    带着要核的数字的不算，照旧提示。"""
    if _bold_lead(answer, text, end):
        return True
    if any(True for _ in _claim_numbers(text)):
        return False
    statement = text.rstrip("* ").strip()
    line_start = answer.rfind("\n", 0, start) + 1
    line_end = answer.find("\n", end)
    line = answer[line_start: len(answer) if line_end < 0 else line_end].strip()
    whole_line = line == text
    return whole_line and not _LIST_ITEM.match(line) and not statement.endswith(tuple(_SENTENCE_END + _CLAUSE_END))


# 「13-14%」「13%-14%」「13%～14%」是同一个范围：前一个数补上百分号，中间的连接号不当负号。
# 回答和出处两边都这样读，否则一边写「13-14%」一边写「13%-14%」就报两个数都不在所引段落里。
_RANGE_LEFT = re.compile(r"(?<![\d.])(\d+(?:\.\d+)?)\s*[-–—~～至到]\s*(?=\d+(?:\.\d+)?\s*[%％])")
_RANGE_DASH = re.compile(r"(?<=[%％‰])\s*[-–—~～]\s*(?=\d)")
_KUAI = re.compile(r"(?<=\d)\s*块钱?")


def _same_reading(text: str) -> str:
    text = _RANGE_DASH.sub(" 到 ", _RANGE_LEFT.sub(r"\1% 到 ", text))
    return _KUAI.sub("元", text)


def _claim_numbers(text: str):
    body = _same_reading(_DATE_LIKE.sub(" ", _LIST_MARK.sub(" ", _REF.sub(" ", text))))
    for number in numbers(body):
        if number.label.isdigit():
            if len(number.label) < 2 or 1990 <= number.value <= 2039:
                continue
        yield number


def _evidence_numbers(text: str) -> set[tuple]:
    # 数位后面的 million 等留给量级解析；forty-seven million 等整体换算。
    def expand(match):
        token = match.group()
        prefix = text[max(0, match.start() - 5):match.start()]
        if token.lower() in _EN_SCALES and not re.search(r"\ba\s*$", prefix, re.I):
            return token
        return _english_numbers(token)[0]

    spelled = _EN_NUMBER.sub(expand, text)
    # 日期先原样读一遍（「2025-06-27」里的 27 照旧算出处里的数），再按范围的读法补一遍。
    return {(n.value, n.unit) for body in (spelled, _same_reading(spelled)) for n in numbers(body)}


# 上万的金额，中文里常省掉「元」（原文「稳定赚 100 亿」，回答写「100亿元」）：数值一样就算对上。
_BARE_AMOUNT_FROM = 10**4


# 财报的段落开头写着第几页（filings.article），表名单独占一行，写在括号里：「（截至6月30日止六个月，人民币千元）」。
_FILING_PAGE = re.compile(r"〔第 \d+ 页〕")
_FILING_UNIT = re.compile(
    r"(?P<scale>百万|千万|十亿|千|万|亿)?(?P<unit>美元|港元|港币|元)|以?(?P<count>百万|十亿|千|万)(?=计|股)")
_FILING_SCALE = {None: 1, "千": 10**3, "万": 10**4, "百万": 10**6, "千万": 10**7, "亿": 10**8, "十亿": 10**9}
_FILING_CURRENCY = {"美元": "USD", "港元": "HKD", "港币": "HKD"}
_PER_SHARE = re.compile(r"每[^，。；（）()]{0,12}元(?:/股)?")
_IN_BRACKETS = re.compile(r"[（(][^（）()]*[)）]")


def _filing_unit(text: str) -> tuple[int | None, str | None]:
    """「人民币千元」「百万美元」「以千计」：(乘几, 币种)，没写的是 None。"""
    scale = currency = None
    for match in _FILING_UNIT.finditer(text):
        word = match["scale"] or match["count"]
        if word and scale is None:
            scale = _FILING_SCALE[word]
        if match["unit"] and currency is None:
            currency = _FILING_CURRENCY.get(match["unit"], "元")
    return scale, currency


def _filing_numbers(text: str) -> set[tuple]:
    """财报段落里的数按表上写的单位换成整数金额：{(数值, 单位, "约")}，比对时允许四舍五入。

    表格一行是「收入：2025 人民币 247,795；2026 美元 40,498」：千元、百万元写在表名里，币种常写在列名里，
    行名的括号里另写了单位的（「基本每股收益（元/股）」）按行名。
    """
    if not _FILING_PAGE.search(text or ""):
        return set()
    found: set[tuple] = set()
    table: tuple[int | None, str | None] = (None, None)
    for line in text.split("\n"):
        if line.startswith("（") and line.endswith("）"):
            table = _filing_unit(_PER_SHARE.sub(" ", line))
            continue
        written = [number for number in numbers(line) if number.unit and not number.label[-1].isdigit()]
        found |= {(abs(number.value), number.unit, "约") for number in written}  # 「5.2亿元」「11%」自己写全了
        if "。" in line or not ("：" in line or "；" in line):  # 正文
            found |= {(abs(number.value), number.unit or "元", "约") for number in numbers(line)}
            if "。" in line:
                table = (None, None)
            continue
        first, *rest = line.split("；")
        label, _, first = first.rpartition("：")
        row = _filing_unit(" ".join(_IN_BRACKETS.findall(label)))
        if row[1] and not row[0]:
            row = (1, row[1])
        for cell in (first, *rest):
            name, _, value = cell.rpartition(" ")
            column = _filing_unit(name)
            scale = column[0] or row[0] or table[0] or 1
            currency = column[1] or row[1] or table[1] or "元"
            for number in numbers(value):
                if number.unit and not number.label[-1].isdigit():
                    continue
                found.add((abs(number.value) * scale, number.unit or currency, "约"))
                if "每" in label or "每" in name:  # 每股多少元不跟着千元、百万元走
                    found.add((abs(number.value), number.unit or currency, "约"))
                if "%" in cell or "％" in cell:  # 「比上年同期增减（%） 5.47」：百分号写在列名里
                    found.add((abs(number.value), "%", "约"))
    return found


def _rounds_to(number: Number, evidence: set[tuple]) -> bool:
    """财报里的数四舍五入到回答写的那一位，是不是这个数。「28.3亿元」的最后一位是 0.1 亿。"""
    match = re.search(r"\d+(?:\.(\d+))?\s*(万亿|亿|万|百万|千万|千)?", number.label)
    if match is None:
        return False
    step = Decimal({None: 1, "万亿": 10**12, **_FILING_SCALE}[match[2]]) / 10 ** len(match[1] or "")
    unit = "元" if number.unit == "CNY" else number.unit
    return any(
        len(item) == 3 and (not unit or unit == ("元" if item[1] == "CNY" else item[1]))
        and abs(item[0] - abs(number.value)) * 2 <= step
        for item in evidence
    )


def _supported(number: Number, evidence: set[tuple]) -> bool:
    if (number.value, number.unit) in evidence:
        return True
    if _rounds_to(number, evidence):
        return True
    # 仅允许常用的人民币/元两种写法，不把美元或港元当人民币。
    yuan = ("元", "CNY")
    if number.unit in yuan:
        if any((number.value, unit) in evidence for unit in yuan):
            return True
        return abs(number.value) >= _BARE_AMOUNT_FROM and (number.value, "") in evidence
    if not number.unit and abs(number.value) >= _BARE_AMOUNT_FROM:
        return any((number.value, unit) in evidence for unit in yuan)
    return False


def passage_numbers(item: dict) -> set[tuple]:
    """一条资料（日期、标题、章节、正文和前后文）里写着的数：{(数值, 单位)}。ask_quotes 逐句核对用。"""
    keys = ("date", "title", "heading", "before", "text", "after")
    found = _evidence_numbers("\n".join(str(item.get(key) or "") for key in keys))
    return found.union(*(_filing_numbers(str(item.get(key) or "")) for key in ("before", "text", "after")))


def unmatched_numbers(text: str, evidence: set[tuple]) -> list[Number]:
    """句子里要核的数（日期、年份、一位数不算）在 evidence 里找不到的那些。单位换算照 _supported 认。"""
    return [number for number in _claim_numbers(text) if not _supported(number, evidence)]


def _iso(match: re.Match) -> str:
    month = match["month"] or match["month_cn"]
    return f"{int(match['year']):04d}-{int(month):02d}-{int(match['day']):02d}"


def _expand_dates(text: str) -> str:
    """「2026-03-18/09-01」补成「2026-03-18/2026-09-01」，后面省了年份的日期按前一个的年份补。"""

    def full(match: re.Match) -> str:
        year = match.group("year")
        rest = _SHORT_DAY.sub(lambda day: f"{year}{day[2]}{day[1]}{day[2]}{day[3]}", match["rest"])
        return match.group(0)[: match.start("rest") - match.start()] + rest

    return _DATE_LIST.sub(full, text)


def check_claim(
    text: str,
    refs: list[int],
    citations: list[dict],
    authors: Iterable[str],
    *,
    question: str = "",
    inference: bool | None = None,
) -> list[str]:
    """question：读者问的话。回答把问题里的说法加上引号（「方伟说的“底线利润”」）是在指这个词，不是引原文。

    inference：这句是不是标了【推断】，不传就按句首标签认。推断不带出处不算问题，带了照常核数字、引语、
    作者和日期，只是不查「几乎没有一样的说法」。
    """
    if inference is None:
        inference = sentence_label(text) == "推断"
    text = _expand_dates(text)
    asked = _plain(question)
    if not refs:
        if inference:
            # 推断可以不带出处，但数字只能照抄带出处的原文：写了数又没出处，要回原文核。
            return [f"推断里的数字 {number.label} 没有出处" for number in _claim_numbers(text)]
        return ["这句没有标注出处"]
    problems: list[str] = []
    by_number = {int(item["n"]): item for item in citations if "n" in item}
    missing = [n for n in refs if n not in by_number]
    if missing:
        problems.append("引用了不存在的出处 " + "".join(f"[{n}]" for n in missing))
    unread = [n for n in refs if by_number.get(n, {}).get("read_failed")]
    if unread:
        problems.append("所引出处所在批次未读到 " + "".join(f"[{n}]" for n in unread))
    cited = [by_number[n] for n in refs if n in by_number and n not in unread]
    if not cited:
        return problems
    raw = "\n".join(
        f"{item.get('date') or ''}\n{item.get('title') or ''}\n{item.get('heading') or ''}\n{item.get('before') or ''}"
        f"\n{item.get('text') or ''}\n{item.get('after') or ''}"
        for item in cited
    )
    # 标题常是译好的中文，判断段落是不是外文只看章节和正文。
    foreign = _foreign(
        "\n".join(item.get(key) or "" for item in cited for key in ("heading", "before", "text", "after"))
    )
    digits = _digits(raw)
    evidence = _evidence_numbers(raw).union(*(passage_numbers(item) for item in cited))
    plain = _plain(raw)
    loose = _loose(raw)
    for number in _claim_numbers(text):
        if not _supported(number, evidence):
            if not number.unit and (number.value, "%") in evidence:
                problems.append(f"回答写作 {number.label}，出处中相同数值带百分号，请核对单位")
            else:
                problems.append(f"数字 {number.label} 不在所引段落里")
    for match in _QUOTED.finditer(text):
        quoted = next(group for group in match.groups() if group)
        if not _plain(quoted) or _plain(quoted) in plain or _loose(quoted) in loose or _plain(quoted) in asked:
            continue
        if foreign and not _foreign(quoted):
            # 英文原话译成了中文再加引号：字对字比不了，不算对不上。
            continue
        problems.append(f"引号里的「{quoted[:20]}」在所引段落里找不到")
    cited_authors = {item.get("author") or "" for item in cited}
    named = [name for name in authors if name and name in text]
    for name in named:
        # 飞书笔记一篇里常有几个人的话，「某某：」可能落在这段的前后文里。
        if name not in cited_authors and name not in raw:
            problems.append(f"所引段落不是{name}写的")
    cited_dates = {item.get("date") or "" for item in cited}
    for match in _FULL_DATE.finditer(text):
        wanted = _iso(match)
        if wanted in cited_dates:
            continue
        compact = wanted.replace("-", "")
        if compact in digits or _plain(match.group(0)) in plain:
            continue
        problems.append(f"日期 {wanted} 和所引段落对不上")
    stripped = _FULL_DATE.sub(" ", _REF.sub(" ", _drop_label(text)))
    for name in named:
        stripped = stripped.replace(name, " ")
    claim_pairs = _bigrams(stripped)
    if not inference and not foreign and len(claim_pairs) >= 6 and not (claim_pairs & _bigrams(raw)):
        problems.append("和所引段落几乎没有一样的说法")
    return problems


def _shown(text: str) -> str:
    """页面上列出的句子：去掉列表符号和 [n]。"""
    return re.sub(r"^\s*(?:[-*+]|\d+[.、)])\s*", "", _REF.sub("", text)).strip(" #*")


def check_answer(
    answer: str, citations: list[dict], authors: Iterable[str], *, question: str = ""
) -> list[dict]:
    """返回没核对上的句子：[{"sentence", "refs", "problems"}]。都对得上时是空列表。"""
    names = sorted({name for name in authors if name}, key=len, reverse=True)
    flags: list[dict] = []
    answer = answer or ""
    spans = _claim_spans(answer, include_uncited=True)
    # 交代资料范围的话用分号接着写的后半句（「资料只覆盖方伟；没有其他作者的看法。」）也不要出处：记着它在哪儿结束。
    about_sources_end = -1
    # 【推断】用分号接着写的后半句也是推断，同理记着上一句推断在哪儿结束。
    inference_end = -1
    for index, (text, refs, start, end) in enumerate(spans):
        label = sentence_label(text)
        inference = label == "推断" or (
            not label and inference_end >= 0 and "\n" not in answer[inference_end:start]
        )
        inference_end = end if inference and text.rstrip("* ").endswith(tuple(_CLAUSE_END)) else -1
        if not refs and inference:
            # 推断不往后借出处：后半句的出处是它自己的依据，不一定撑得住这句推论。
            problems = check_claim(text, [], citations or [], names, question=question, inference=True)
            if problems:
                flags.append({"sentence": _shown(text), "refs": [], "problems": problems})
                if len(flags) >= MAX_FLAGS:
                    break
            about_sources_end = -1
            continue
        if not refs:
            # 出处写在整句末尾的，前面的分句按它核；小标题、交代资料范围的话不提示。
            refs = _later_refs(answer, spans, index)
            if not refs:
                continued = (
                    about_sources_end >= 0 and "\n" not in answer[about_sources_end:start]
                    and not any(True for _ in _claim_numbers(text))
                )
                about = continued or _about_sources(text)
                if about or _needs_no_source(answer, text, start, end):
                    about_sources_end = end if about and text.rstrip("* ").endswith(tuple(_CLAUSE_END)) else -1
                    continue
        about_sources_end = -1
        problems = check_claim(text, refs, citations or [], names, question=question, inference=inference)
        if problems:
            flags.append({"sentence": _shown(text), "refs": refs, "problems": problems})
            if len(flags) >= MAX_FLAGS:
                break
    return flags


def label_counts(answer: str) -> dict[str, int]:
    """回答里各类句子各有几句：事实、观点、推断，没标签的算「未标」。小标题、交代资料范围的话不算。

    问库写完时记进 stats.labels，新旧提示词比的时候看推断占多少、有多少句没按要求标。
    """
    counts = {"事实": 0, "观点": 0, "推断": 0, "未标": 0}
    answer = answer or ""
    for text, refs, start, end in _claim_spans(answer, include_uncited=True):
        label = sentence_label(text)
        if not label and not refs and (_about_sources(text) or _needs_no_source(answer, text, start, end)):
            continue
        counts[label or "未标"] += 1
    return counts
