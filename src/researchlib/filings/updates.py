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
from researchlib.filings.article import parse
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
    r"|董事会召开|暂停办理|派息|分派")
# 类别看不出来、标题看得出的手续。每月交付量的标题里写着哪一月，「第二季度交付量展望更新」是改了预期，要。
_NOT_NEWS = re.compile(
    r"年\s?\d{1,2}\s?月.*交付|交付(?:更新|数据)|ESG|主要上市|[沪深]港通|没收未|自动股份购回|理财|金融服务|可换股债|可转债"
    r"|[转交]换率|财务报表|转移|书面批准|捐赠|委员会|董事会变[更动]|持续关连|[AD]股.{0,6}回购"
    r"|回购.{0,6}(?:[AD]股|股份)(?!计划)"
    r"|提质增效|刊发.*业绩|^(?:内幕消息)?[\s\-–]*采纳.{0,24}激励计划$")
# 披露易的标题过了这么长，又用「 - 」接着说第二件事的，只写头一件。正文的头一句拿来当标题，最多这么长。
LONG, LONGEST = 40, 56
# 标题开头说的是哪一类公告，不是哪件事。
_LABEL = re.compile(
    r"^(?:[\s\-–—:：]|自愿性?公告|内幕消息(?:公告)?|(?:须予披露的?|非常重大的?|主要|关连)(?:交易|收购事项|出售事项)(?:公告)?"
    r"|公告(?!之后))+")
# 标题里照规则写上去的字：「(1)有关……的须予披露交易及关连交易(2)……」。
_BY_RULE = re.compile(r"^(?:\(1\)\s*)?(?:有关)?|\s*\(2\).*$|[的之]?须予披露的?交易(?:及关[连联]交易)?")


def wanted(title: str, category: str) -> bool:
    """这一份说的是公司的事，不是手续，别处也没收。title、category 照披露易写的。"""
    kind, about = plain(category), plain(title)
    return bool(_KINDS.search(kind)) and not _PAPERWORK.search(kind) and not _NOT_NEWS.search(about)


def subject(title: str) -> str:
    """标题说的是哪件事：「內幕消息公告 - 反壟斷調查行政處罰決定」→「反垄断调查行政处罚决定」。

    只写着「自願公告」的是空的。依规则加上去的「的须予披露交易及关连交易」不要；一份说两件事的，标题写头一件。
    """
    said = re.sub(r"\s+", " ", _LABEL.sub("", plain(title)))
    said = re.sub(r"(?<=[\u4e00-\u9fff\d]) (?=[\u4e00-\u9fff])", "", said)
    said = _BY_RULE.sub("", said.strip(" -–")).replace("香港联合交易所有限公司主板", "港交所主板")
    return (said.partition(" - ")[0] if len(said) > LONG else said).strip(" -–")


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
    r"(?:宣布|公布|注意到|关注到|获悉|知悉)[，：:]?")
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
    parts = [_DEFINED.sub("", part.text.replace("\n", "")) for part in parse(body_md) if part.kind == "p"]
    text = "\n".join([one for one in parts if not _BEFORE.match(one)] or parts)
    said = [one.replace("\n", "").strip() for one in _SAID.findall(text)]
    return next((one for one in said if not _NOT_YET.match(one)), said[0] if said else "")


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
