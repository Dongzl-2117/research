"""公司在两份财报之间自己登的公告（港股，登在披露易）→ 讲事情的那几段。

季度的销售（泡泡玛特、安踏、李宁）、盈利预告、分拆、买卖公司、给子公司融资、被查被罚、大股东减持、折旧改年限。财报
一季、半年才出一次，中间出的事，第一手的只有这几份。

先挑（``wanted``）：披露易给每份写了类别，标题说是哪件事；派息、发新股、开会、改章程这些手续不要，车企每月的交付量一年
十二份，也不要。再剪（``convert``）：一份多半一两页，头尾是套话（交易所免责、股份代号、依哪条规则刊发、请投资者审慎、
承董事会命、董事名单）。买卖公司的十几页，前面一份提要，从「绪言」起再讲一遍，留后面那份；先决条件、上市规则的涵义、释义
这几节不收，价钱、怎么估的值、为什么买、那家公司做什么的都留。留下的一个字不动。不调模型。
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import replace

from researchlib.filings import NotWanted, pdf
from researchlib.filings.article import Part, parse
from researchlib.filings.pdf import Block
from researchlib.filings.select import article_md, in_plain_chinese
from researchlib.filings.text import plain

# ---------------------------------------------------------------- 挑哪几份

# 披露易写的类别（换成简体以后）里有这几个字的才看。
_KINDS = re.compile(
    r"营运业绩最新情况|业务发展最新情况|内幕消息|盈利警告|分拆|主要交易|须予披露的交易|非常重大|澄清|诉讼|其他-杂项")
# 季报、年报另外收了；A+H 的公司把 A 股文件整份再登一遍；剩下的是手续。
_PAPERWORK = re.compile(
    r"海外监管公告|(?:季度|中期|末期)业绩|宪章文件|企业管治|审核委员会|股份(?:计划|奖励)|持续关连|配售|发行(?:可转换|债务)"
    r"|董事会召开|暂停办理|派息|分派|大会的结果")
# 类别看不出来、标题看得出的手续。每月交付量的标题里写着哪一月，「第二季度交付量展望更新」是改了预期，要。
_NOT_NEWS = re.compile(
    r"年\s?\d{1,2}\s?月.*交付|交付(?:更新|数据)|ESG|主要上市|[沪深]港通|没收未|自动股份购回|理财|金融服务|可换股债|可转债"
    r"|[转交]换率|财务报表|转移|书面批准|捐赠|委员会|董事会变[更动]|持续关连|[AD]股.{0,6}回购"
    r"|回购.{0,6}(?:[AD]股|股份)(?!计划)"
    r"|提质增效|刊发.*业绩|^(?:内幕消息)?[\s\-–]*采纳.{0,24}激励计划$"
    r"|超额配[股售]权|稳定价格|全流通|延迟(?:寄发|发送|刊发)")
# 换一把手的也要。类别只说「更换董事或重要行政职能」，换的是谁看标题。
_WHO = re.compile(r"更换行政总裁|更换董事或重要行政职能")
_HEAD = re.compile(
    r"(?:董事长|首席执行官|行政总裁).{0,4}(?:变更|辞任|离任|续约)|委任.{0,8}(?:董事长|首席执行官|行政总裁)")
# 披露易的标题过了这么长，又用「 - 」接着说第二件事的，只写头一件。正文的头一句拿来当标题，最多这么长。
LONG, LONGEST = 40, 56
# 标题开头说的是哪一类公告，不是哪件事。
_LABEL = re.compile(
    r"^(?:[\s\-–—:：]|自愿性?公告|内幕消息(?:公告)?|(?:须予披露的?|非常重大的?|主要|关连)(?:交易|收购事项|出售事项)(?:公告)?"
    r"|公告(?!之后))+")
# 只说依哪条规则登的，没说哪件事。
_NO_SUBJECT = re.compile(r"^根据.{0,24}上市规则.{0,30}(?:作出|刊发|发出)的?公告$")
# 标题里照规则写上去的字：「(1)有关……的须予披露交易及关连交易(2)……」。
_BY_RULE = re.compile(r"^(?:\(1\)\s*)?(?:有关)?|\s*\(2\).*$|[的之]?须予披露的?交易(?:及关[连联]交易)?")


def wanted(title: str, category: str) -> bool:
    """这一份说的是公司的事，不是手续，别处也没收。title、category 照披露易写的。"""
    kind, about = plain(category), plain(title)
    told = _KINDS.search(kind) or _WHO.search(kind) and _HEAD.search(about)
    return bool(told) and not _PAPERWORK.search(kind) and not _NOT_NEWS.search(about)


def subject(title: str) -> str:
    """标题说的是哪件事：「內幕消息公告 - 反壟斷調查行政處罰決定」→「反垄断调查行政处罚决定」。

    只写着「自願公告」「根據上市規則第13.10條作出的公告」的是空的。依规则加上去的「的须予披露交易及关连交易」不要；一份说两件
    事的，标题写头一件。
    """
    said = re.sub(r"\s+", " ", _LABEL.sub("", plain(title)))
    said = re.sub(r"(?<=[\u4e00-\u9fff\d]) (?=[\u4e00-\u9fff])", "", said)
    said = _BY_RULE.sub("", said.strip(" -–")).replace("香港联合交易所有限公司主板", "港交所主板")
    said = (said.partition(" - ")[0] if len(said) > LONG else said).strip(" -–")
    return "" if _NO_SUBJECT.search(said) else said


# ---------------------------------------------------------------- 剪掉套话

# 第一句话以前的：免责、同股不同权的提示、「在美国不构成要约」。公司名、注册地、股份代号不成句，另外认。
_FRONT = re.compile(
    r"^香港交易及结算所|对本公告[的之]内容概不负责|不同投票权|单一类别的股份"
    r"|^本公告(?:仅供参考|[^。]{0,12}不(?:会|构成)|的全部或部分内容不)|不得在美国(?:发售|出售)")
_SENTENCE = re.compile(r"[。！？：:；;]$")
# 签字的地方，从这里起不要：落款、日期、董事名单、照抄的英文新闻稿和估值师的报告。页脚的注释有时排在名单后面，注释要留。
_SIGNED = re.compile(
    r"^(?:承|奉)董事[会局]命|^代表董事[会局]|^于本公告[^。]{0,8}[日之](?![^。]*(?:所知|查询))[^。]{0,40}董事")
_NOTE = re.compile(r"^[¹²³\u2070-\u2079]")
# 名词解释排在最后，从这里起也不要。
_GLOSSARY = re.compile(r"释义|定义")
# 十几页的那种，前面一份提要，从这里起正文。
_FOREWORD = re.compile(r"绪言|引言|序言")
# 「本公告乃由某某公司（「本公司」）根据……条文自愿作出。」只看头一句：后面「本公告乃根据未经审核的数据作出」要留。
_PROCEDURE = re.compile(r"本公告(?:乃|是|由|根据|系).*(?:作出|刊发|刊登|发出|发布|发表|提供)")
# 一句一句看，这几样不要：请股东小心、董事查询过对方是独立第三方、谁放弃投票、依哪条规则要公告、词怎么解释、详情看哪里。
_ASIDE = re.compile(
    r"(?:股东|投资者).*(?:审慎|谨慎|小心)|征询.*专业.*意见"
    r"|董事.{0,30}所(?:深)?知.*(?:第三方|放弃投票)|(?:概无|没有)(?:董事|股东).*放弃投票"
    r"|上市规则》?第\s?[\d一二三四五六七八九十]+[A-Z]?[.章条]|(?:遵守|根据).{0,12}上市规则.*(?:规定|公告|条文)"
    r"|(?:公告|词汇|词语).*(?:相同|同样)的?[涵含]义"
    r"|(?:有关|更多).{0,12}详情.{0,8}请参阅本公告|(?:通讯稿|新闻稿).*(?:网站|网址).*(?:查阅|浏览)")
# 一段里有这几样，整段不要：「前瞻性陈述」和「不构成要约」的免责；谁是谁的普通合伙人，一层一层往上数。
_WHOLE = re.compile(r"前瞻性[”\"」]?陈述|公告[^。]{0,30}不构成[^。]*要约|普通合伙人.*普通合伙人", re.S)
# 讲这几样的小节不收：规则、交割的条件和手续、员工激励计划的条款、公司自己的介绍。
_LEGAL = re.compile(
    r"上市规则》?[^，。]{0,3}(?:涵义|含义|影响|规定)|先决条件|协议的条件$|安全港|前瞻性|严格遵守|汇率资料|^一般(?:事项|资料|信息)$"
    r"|^付款$|交割$|弥偿|^终止|暂停办理|过户登记|审核委员会意见"
    r"|激励计划[一二三]?$|激励的|股份(?:奖励|参与)计划|购股权计划|持股计划|^(?:目的|参与者|行使价|期权行使期|计划(?:期限|终止))$"
    r"|^(?:奖励|期权|股权)[^，。]{0,6}来源及|^购买.行使价$"
    r"|^关于[^，。]{1,12}$|^(?:有关)?本(?:公司|集团)(?:[之的]?资料)?$")
# 标题里写着这几个字的一定留：为什么做、价钱怎么定、有什么影响。
_WHY = re.compile(r"原因|理由|裨益|好处|基准|财务影响|所得款项")
# 「须待以下条件获达成后方可作实：」和它下面一条一条列着的。
_CONDITIONS = re.compile(r"条件[^。]{0,40}[：:]$")
_ITEM = re.compile(r"^(?:[（(][a-zA-Z\d]{1,4}[）)]|[•●o]\s)")


def told(blocks: Sequence[Block]) -> list[Block]:
    """讲事情的几块。标题都是一级，空了的标题不留。"""
    end = next((at for at, one in enumerate(blocks) if one.kind != "t" and _over(one.text.strip())), len(blocks))
    start = next((at for at, one in enumerate(blocks[:end]) if one.kind == "p" and _opens(one.text)), end)
    forewords = [at for at, one in enumerate(blocks[:end])
                 if at > start and one.kind == "h" and _FOREWORD.fullmatch(one.text.strip())]
    out: list[Block] = []
    dropping = listing = False
    for one in blocks[forewords[-1] + 1 if forewords else start:end]:
        if one.kind == "h":
            listing = False
            dropping = _LEGAL.search(one.text) is not None and not _WHY.search(one.text)
            if out and out[-1].kind == "h":
                out.pop()
            if not dropping:
                out.append(replace(one, level=2))
            continue
        if dropping:
            continue
        if one.kind == "p":
            listing = _CONDITIONS.search(one.text) is not None or listing and _ITEM.match(one.text) is not None
            if listing:
                continue
            text = _facts(one.text, first=not out)
            if not text:
                continue
            one = replace(one, text=text)
        out.append(one)
    if out and out[-1].kind == "h":
        out.pop()
    return out + [one for one in blocks[end:] if one.kind != "t" and _NOTE.match(one.text)]


def _facts(text: str, *, first: bool) -> str:
    """一段话去掉套话，剩下的一个字不动。"""
    if _WHOLE.search(text):
        return ""
    said = re.findall(r"[^。]+。?", text.strip())
    if first and said and _PROCEDURE.match(said[0]):
        said = said[1:]
    return "".join(one for one in said if not _ASIDE.search(one)).strip()


def _over(text: str) -> bool:
    return _SIGNED.match(text) is not None or _GLOSSARY.fullmatch(text) is not None


def _opens(text: str) -> bool:
    """头一句讲事情的话。"""
    text = text.strip()
    return _SENTENCE.search(text) is not None and len(text) >= 20 and not _FRONT.search(text)


def convert(source, url: str = "") -> tuple[str, int]:
    """一份公告 → (正文, 总页数)。"""
    filing = pdf.convert(source)
    kept = told(in_plain_chinese(filing))
    if not any(one.kind != "h" for one in kept):
        raise NotWanted("剪掉套话就没有字了")
    return article_md(kept, url), filing.pages


# ---------------------------------------------------------------- 叫什么名字

_DEFINED = re.compile(r"[（(](?:[“「\"]|连同|与其|统称|定义见)[^（）()]*(?:[（(][^（）()]*[）)][^（）()]*)*[）)]")
_ANNOUNCES = re.compile(
    r"^(?:[^，。]{0,24}?(?:本公司|董事会|集团|科技|公司))??(?:董事会)?(?:今[日天])?(?:谨此|欣然|兹)*"
    r"(?:宣布|公布|提及|注意到|关注到|获悉|知悉)[，：:]?")
# 「在符合相关法律法规以及……规则相关要求的前提下，」
_PROVIDED = re.compile(r"在(?:符合|遵守)[^，。]{0,60}前提下，")
# 头几句常常不说事：「兹提述本公司日期为某年某月某日的公告」「本公告之披露只与本集团某几个品牌之业务有关」。
# 「正如该公告所披露，……」整段在讲以前的事。
_NOT_YET = re.compile(r"^(?:兹提述|本公告之披露只)")
_BEFORE = re.compile(r"^正?如[^，]{1,40}披露，")
# 接在冒号后面的那一条，前面的编号标题里不写。
_BULLET = re.compile(r"[：:]\s*(?:[（(]\w{1,4}[）)]|[•●])\s*")
# 标题里不写的开头：公司自己、哪天（公告的日期已经写着）、谁来通知的（后面那句还说得出是谁的才去掉）。
_OPENING = re.compile(
    r"^(?:(?:本公司)?董事会获[^，]{2,40}通知，(?!其)|\w{2,12}有限公司(?=已)|本(?:公司|集团)|其"
    r"|于\d{4}年\d{1,2}月\d{1,2}日，?)")
# 一句话。停在冒号上的，把下面那一条接上。
_SAID = re.compile(r"[^。\n]+(?:(?<=[：:])\n[^。\n]+)?")


def lead(body_md: str) -> str:
    """头一句说事的话，去掉「（「本公司」）」这样的定义。"""
    return next(iter(_sentences(parse(body_md))), "")


def _sentences(parts: Sequence[Part]) -> list[str]:
    """一句一句的话，从头一句说事的起。"""
    texts = [_DEFINED.sub("", part.text.replace("\n", "")) for part in parts if part.kind == "p"]
    text = "\n".join([one for one in texts if not _BEFORE.match(one)] or texts)
    said = [one.replace("\n", "").strip() for one in _SAID.findall(text)]
    return said[next((at for at, one in enumerate(said) if not _NOT_YET.match(one)), 0):]


def titled(title: str, body_md: str) -> str:
    """披露易上只写着「自願公告」的，标题里补上正文头一句：「某某公告（2026年1月14日，收到……调查通知书）」。"""
    if "，" in title:
        return title
    said = _BULLET.sub("：", _PROVIDED.sub("", _ANNOUNCES.sub("", lead(body_md))))
    said = _OPENING.sub("", said).strip("，：；、 ")
    if len(said) > LONGEST:
        cut = said.rfind("，", 12, LONGEST)
        said = said[:cut if cut > 0 else LONGEST] + "……"
    return f"{title.removesuffix('）')}，{said}）" if said else title


def named(title: str, body_md: str) -> tuple[str, str]:
    """（标题，列表里摆在标题底下的那一句）。"""
    parts = parse(body_md)
    called = titled(title, body_md)
    return called, readable(_customers(parts) or _in_figures(_sentences(parts), called))


# 买卖公司、认购股份的，要紧的是多少钱。
_DEALS = re.compile(r"收购|出售|购置|认购|投资")
_PRICE = re.compile(r"\d[\d,.]*\s?(?:百万|亿|万)?(?:美|港|欧|日|韩)?元(?!/)|(?:美|港|欧)元\s?\d[\d,.]*\s?亿")
_PAID = re.compile(rf"(?:代价|对价|价格|总价|购买价|投资)[^。；]{{0,40}}?(?:{_PRICE.pattern})")
# 写着多少的：多少钱、百分之几、几位数、多少辆。
_HOW_MUCH = re.compile(rf"{_PRICE.pattern}|(?<![\d.])(?!100[%％])\d[\d,.]*\s?[%％]|\d[\d,.]*\s?万?辆|单位数")
# 换人的，要紧的是谁走了、谁来接。
_PEOPLE = re.compile(r"^[^股]*(?:董事长|董事会主席|行政总裁|首席执行官|辞任|委任|管理层变)[^股]*$")
_NEXT = re.compile(r"委任|任命|接任|出任|续任")
# 一个牌子、一个渠道一句的：「某某品牌产品之零售金额与2025年同期相比录得低单位数的正增长」。
_GREW = re.compile(r"录得.*(?:增长|下降|持平)")
_PERIOD = re.compile(r"^(?:截至)?20\d\d年[^，]{2,12}，")


def _in_figures(said: Sequence[str], title: str) -> str:
    """头一句说事的话；它没说多少的，接上后面头一句写着数的，两句放不下，或者头一句和标题说的一样，就只要后一句。几个牌子、
    几个渠道各一句的，同一期的都接上。"""
    first, *more = said or [""]
    if _GREW.search(first):
        when = found[0] if (found := _PERIOD.search(first)) else ""
        more = [one.removeprefix(when) for one in more[:4] if _GREW.search(one) and (
            one.startswith(when) or not _PERIOD.search(one))]
        return shortened("。".join(to_the_point(one) for one in (first, *more)))
    if _PEOPLE.search(title):
        lacks = [] if _NEXT.search(first) else [_NEXT]
    else:
        lacks = [_PAID] if _DEALS.search(title) and not _PRICE.search(first) else []
        lacks += [_HOW_MUCH] if not _HOW_MUCH.search(first) or first.endswith("更新") else []
    told = to_the_point(next((one for figures in lacks for one in more[:15] if figures.search(one)), ""))
    if told and first[-6:] in title:
        return shortened(told)
    both = "。".join(one for one in (to_the_point(first), told) if one)
    return both if len(both) <= FITS else shortened(told or both)


def _customers(parts: Sequence[Part]) -> str:
    """电信公司报客户数的那张表：各样多少户，这一期多了多少。本年累计的不念。"""
    table = next((part for part in parts if part.kind == "t"), None)
    if not table or not any("万户" in part.text for part in parts if part.kind == "p"):
        return ""
    under, told = next((part.text for part in parts if part.kind == "h"), ""), []
    for name, value in (row[:2] for row in table.rows if len(row) > 1):
        if not value:
            under = name
        elif "累计" not in name and re.fullmatch(r"-?[\d,.]+", value):
            count = float(value.replace(",", ""))
            told.append(f"{under if name.startswith('客户') else ''}{re.sub('[¹²³]', '', name)}"
                        + (f"{count / 1e4:.2f}亿户" if count >= 1e4 else f"{value}万户"))
    return "，".join(told)


# 那一句前面的：哪天，谁宣布，收到谁的告知函，照哪些资料评估的，为了什么，谁和谁订了哪几份协议。
_BEFORE_IT = re.compile(
    r"^(?:近日|近期|同日)，"
    r"|^于?20\d\d年\d{1,2}月\d{1,2}日(?:（[^（）]*）)?[－，：]"
    r"|^(?:(?!委员会)[^。；（）]|（[^（）]*）){0,100}?(?:宣布(?:，|(?=已))|谨此公[告布]，|谨此通知[^，。]{0,20}，)其?"
    r"|^[^，。；]{0,60}获悉，"
    r"|^[^，。；]{0,100}?(?:收到|注意到|关注到)[^。；]{0,100}?(?:《[^》]*(?:函|报告)》|报告|通知|报道)，"
    r"|^[^，。；]{0,20}董事会获[^，。；]{4,80}通知，"
    r"|^(?:根据|基于)[^，。；]*(?:评估|审阅|资料|认可|信心|[法》]第[^，。；]*条)，|^经[^，。；]{0,30}(?:测算|审查|批准)，"
    r"|^[^，。；]{2,30}(?:公司|集团)为[^，。；]{4,40}，(?=本?公司)"
    r"|^[^。；]{0,240}?(?:订立|签订|签署|达成)[^。；]*?据此(?:（[^（）]*）)?[，：]?")
# 夹在中间不用读的：「（含）」「（简历附后）」「（具体金额以实际投入为准）」，人民币后面又折成的美元。
_IN_PASSING = re.compile(
    r"（(?:含(?:本数)?|简历附后|作为[^（）]*方|按零售价值计算|包括但不限于[^（）]*|[^（）]*以[^（）]*为准|(?:纽交所|纳斯达克|香港联交所代号)[^（）]*)）"
    r"|(?<=元)（[约或]?[\d,.]+\s?(?:百万|亿)?美元）"
    r"|，任期自[^，。；]*$|^(?:全球|中国)[^，。；]{4,20}的(?:领导者|先驱及领跑者)|，中国年轻一代的[^，。；]*(?=，)|(?<=）)i+(?=至)")


def to_the_point(text: str) -> str:
    """从事情本身说起：公司页上一条只摆得下三五行，前面那些写着谁宣布、收到谁的函的不要。"""
    text = _IN_PASSING.sub("", text)
    while (rest := _BEFORE_IT.sub("", text, count=1)) != text and len(rest) >= 12:
        text = rest
    return text if re.search(r"\((?:ii|b|2)\)", text) else re.sub(r"^\([ia1]\)\s?|；及$", "", text)


# 底下那一句：不超过头一个数就整句放，长过它的断在后一个数以内的标点上。
FITS, AT_MOST = 200, 170


def shortened(text: str) -> str:
    """太长的断在标点上，不留半个括号。"""
    if len(text) <= FITS:
        return text
    at = max(text.rfind(mark, 40, AT_MOST) for mark in "；，。")
    kept = text[:at if at > 0 else AT_MOST]
    while kept.count("（") > kept.count("）"):
        kept = kept[:kept.rindex("（")]
    return kept.removesuffix("；及") + "……"


_MONEY = re.compile(r"(?<![\d.,])(\d[\d,]*(?:\.\d+)?)\s?(百万|千|万)?(美元|港元|港币|欧元|韩元|日元|元)(?!/)")
_EACH = {"百万": 1e6, "万": 1e4, "千": 1e3, None: 1.0}


def readable(text: str) -> str:
    """上亿的钱写成多少亿：「92,485,545,703.86元」「13,823.60百万元」→「924.86亿元」「138.24亿元」。不到一亿的照旧。"""
    def said(found: re.Match) -> str:
        value = float(found[1].replace(",", "")) * _EACH[found[2]]
        return f"{value / 1e8:,.2f}".rstrip("0").rstrip(".") + f"亿{found[3]}" if value >= 1e8 else found[0]

    return _MONEY.sub(said, text)
