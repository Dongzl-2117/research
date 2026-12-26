"""A 股公司在两份财报之间自己登的公告（登在巨潮）→ 讲事情的那几段。

茅台提价、分众收购新潮被附的条件、比亚迪被美国列进名单、隆基预亏的原因，都只有公告里有原话；伊利一季度、三季度液体乳、
奶粉各卖了多少，季报上也没有，另登一页。港股的在 ``updates``，收什么、叫什么名字是一样的，两边的格式不一样，规矩分开写。

先挑（``wanted``）：巨潮的类别分不出哪份说事，看标题。业绩预告、季度的经营数据、提价和被查这类重大事项、买卖公司、签大单、
大股东增减持和回购的打算、换一把手的收；手续、别人写的、登过的事走到哪一步的不收。再剪（``told``）：从「保证内容真实」那句
以后起，到「特此公告」为止。审议程序、风险提示、对方公司是谁、合同里的违约和生效这几节不要；回购、增减持的打算，前面的提要
把多少钱、什么价、多久说完了，只留提要。留下的一个字不动。
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import replace
from itertools import pairwise

from researchlib.filings import NotWanted, ledger, pdf
from researchlib.filings.article import Part, parse
from researchlib.filings.pdf import Block
from researchlib.filings.select import article_md, in_plain_chinese
from researchlib.filings.text import plain
from researchlib.filings.updates import AT_MOST, FITS, readable, to_the_point

# ---------------------------------------------------------------- 挑哪几份

_EVENTS = re.compile(
    r"业绩(?:预[告亏盈增减]|快报)|经营数据|生产经营情况"
    r"|重大事项公告|自愿公告$|留置|立案|处罚|调查|诉讼|仲裁|澄清|反垄断"
    r"|会计估计变更的公告|会计差错更正"
    r"|(?:季度|1-9月)计提.{0,12}减值|计提长期股权投资"
    r"|收购|出售|转让|受让|认购|置换|分拆|合资|引入.{0,8}投资者|增资|投资建设|投资设立|出资设立"
    r"|框架协议|合作协议|投资协议|合同书|购买资产协议|中标|定点|商标许可"
    r"|(?:控股股东|大股东|5%以上股东|集团有限公司|^股东).{0,14}(?:增持|减持).{0,12}(?:计划|预披露)"
    r"|回购.{0,14}方案的公告|回购股份的预案"
    r"|(?:董事长|行长|总经理|总裁|首席执行官).{0,14}(?:辞职|辞任|离任|变更|选举|聘任|更换|核准|人选)"
    r"|聘任.{0,8}(?:总经理|总裁)")
_PAPERWORK = re.compile(
    # 别人写的，和写给监管看的
    r"法律意见|核查|独立董事|述职|审计|内部控制|评估|估值|意见书|公告书|(?<!回购)(?<!回购股份)报告书|保荐|自查报告|评级|回函|报告$"
    # 开会、改制度
    r"|股东(?:大)?会|董事会(?!秘书).{0,20}(?:决议|说明|意见)|监事|会议资料|章程|规则|细则|制度|办法|履行法定程序|的说明$"
    r"|(?<!回购股份的)预案$|声明与承诺|候选人声明|承诺|说明会|不存在"
    # 借钱、发股票、给员工分股票
    r"|担保|质押|解除限售|激励计划|员工持股(?!平台)|持股计划|限制性股票|股票期权|归属|行权|注销|薪酬|募集资金|募投|债券|票据"
    r"|融资券|转债|优先股|REIT|特定对象|询价转让|配售新?\s?H\s?股|发行\s?H\s?股|境外上市外资股"
    r"|H\s?股.{0,16}(?:上市|备案|招股|价格|回购)|H股公告|港股公告|套期保值|理财|授信|外汇|资产池|基金|专业投资机构|财务资助"
    # 登过的事走到哪一步
    r"|进展|完成|完毕|结果|触及|被动|内部转让|内部协议转让|自愿性|提示性公告|(?:调整|变更).{0,20}回购|工商变更|注册资本"
    # 剩下的
    r"|日常关联|(?:采购框架|框架协议暨关联)|关联方拟|会计师|债权人|前十名|分公司|停牌|异常波动|ESG|摘要|英文|投资者关系"
    r"|副总裁|副行长|副总经理|副董事长|董事长提议|董事长增持")


def wanted(title: str) -> bool:
    """这一份说的是公司的事，不是手续，别处也没收。"""
    said = plain(title)
    return bool(_EVENTS.search(said)) and not _PAPERWORK.search(said)


_FULL_NAME = re.compile(r"^[^关与对向收出签拟，、《]{2,28}有限公司")
_SUFFIX = re.compile(r"(?:股份|责任)?有限(?:责任)?公司")
# 只说是哪一类公告，没说哪件事。
_NO_SUBJECT = frozenset(("重大事项", "自愿", "中标"))


def subject(title: str, name: str) -> str:
    """标题说的是哪件事：「贵州茅台2026年第三季度主要经营数据公告」→「2026年第三季度主要经营数据」。

    只写着「重大事项公告」「自愿公告」的是空的。name 是公司的简称。
    """
    said = _FULL_NAME.sub("", plain(title).strip()).removeprefix(name).strip(" ：:")
    said = re.sub(r"^(?:公司)?关于", "", said)
    said = re.sub(r"暨关联(?:（连）)?交易|暨回购(?:股份)?报告书", "", said)
    said = _SUFFIX.sub("", re.sub(r"的?(?:公告|预案)$", "", said))
    return "" if said in _NO_SUBJECT else said


# ---------------------------------------------------------------- 剪掉套话

_PLEDGE = re.compile(r"保证.{0,60}(?:虚假记载|提供的信息一致)")
_OVER = re.compile(r"^(?:特此公告|备查文件|报备文件)")
_SIGNED = re.compile(r"^[^：，。]{0,40}(?:股份有限公司|集团)\s*董\s*事\s*会")
_DATED = re.compile(r"^[二\d][〇○零一二三四五六七八九十\d]{3}年\S{1,3}月\S{1,3}日$")
# 回购、增减持的打算：前面几条提要就是全部，后面是测算和手续。
_PLAN = re.compile(r"回购|(?:增持|减持|转让股份).{0,12}(?:计划|预披露)")
_SUMMARY = re.compile(r"^(?:重要(?:内容)?提示|特别(?:风险)?提示)[：:]?$")
# 正文「一、」前面常有一段交代：「某某公司（以下简称……）于某日召开董事会，审议通过了……，具体情况如下：」
_FOREWORD = re.compile(r"^根据《|召开.{0,60}会议|审议通过|如下[：:]$")

# 各级编号，越往后越小。
_STYLES = (
    re.compile(r"^[一二三四五六七八九十]+、"),
    re.compile(r"^[（(][一二三四五六七八九十]+[）)]"),
    re.compile(r"^\d{1,2}[、.．](?!\d)"),
    re.compile(r"^[（(]\d{1,2}[）)]"),
    re.compile(r"^\d{1,2}[）)]"),
)
_ENDS = re.compile(r"[。；：:！？”」）)…]$")
# 「回购价格：不超过……」，一条说一样。
_ITEM = re.compile(r"^[^，：:]{2,14}[：:]")
_MARKED = re.compile(r"^(?:[●•■①-⑳]|[（(]\w{1,3}[）)]|\d{1,2}(?:\.\d)?[、.．）)]?\D|单位|注|[一二三四五六七八九十]+、)")

# 这几节不要：手续、风险提示、对方是谁、合同里家家一样的条款、怎么算减值的会计政策。
_LEGAL = re.compile(
    r"审议|审批|决策程序|履行.{0,8}程序|(?:备查|报备)文件|风险提示|风险分析|风险$|独立董事|审计委员会|监事会|中介机构|保荐|会计师"
    r"|董事会.{0,12}(?:意见|说明)|其他(?:相关|情况)?(?:说明|事项|条款|约定|信息)|(?:^|[、）)])其他$|相关说明|特别事项|相关.{0,4}承诺"
    r"|失信|授权|信息披露|内部监控|历史关联交易|累计已发生|12个月|交易对方|合作(?:对)?方的?基本情况|协议对方|增资方的?基本情况|订约方"
    r"|(?:协议|合同)(?:主体|各方|双方|签署方)|释义|涵义|权属|权利义务|主要权利|不可抗力|违约责任|争议解决|生效|税费|费用的承担|清偿"
    r"|工商变更|交割(?!日)|过渡期|限售期|减持价格|滚存|股票种类|发行(?:方式|对象)|债务处理|先决条件|公司治理|股东权利|优先购买权"
    r"|履约承诺|变更、解除|终止情形|估值假设|方法(?:的选择|说明)|可比公司的选择|定价合理性|计提.{0,14}(?:方法|依据|标准)(?:[和及].{2,4})?$")
# 标题里写着这几个字的一定留。
_WHY = re.compile(r"原因|目的|影响|必要性|背景|金额")
# 公司登记的那几项，一家一样。
_REGISTRY = re.compile(
    r"^(?:\d+[、.．]|[（(]\d+[）)])?(?:统一社会信用代码|商业登记号|法人号码|(?:主要)?(?:注册|办公)?(?:住所|地址|地点|地)"
    r"|(?:企业|公司|单位)?(?:类型|性质)|法定代表人|执行事务合伙人|成立(?:日期|时间)|经营期限|营业期限|登记机关|邮政编码"
    r"|(?:主营业务/)?经营范围|主要经营场所|(?:关系|关联关系)(?:说明)?|类似交易情况|公司编号|[AH港]?股(?:票|份)?代码)[：:]")
_REGISTRY_TABLE = re.compile(r"统一社会信用代码|法定代表人|执行事务合伙人|注册地址|□")
_ASIDE = re.compile(
    r"敬请.*投资者|(?:投资者|股东).*(?:谨慎|理性|注意).*(?:投资|决策|风险)|履行.{0,16}信息披露义务|及时披露"
    r"|具体内容详见|详情请?见|公告编号|(?:指定|选定).{0,12}(?:信息披露|媒体|报刊)"
    r"|不构成.{0,60}(?:重大资产重组|关联交易)|(?:无需|尚需|需).{0,20}(?:提交|经).{0,20}(?:股东(?:大)?会|董事会).{0,12}(?:审议|批准)|回避表决"
    r"|失信被执行人|表决结果|票(?:同意|赞成)|(?:同意|赞成)\s?\d+\s?票|授权.{0,24}(?:办理|全权)"
    r"|不存在(?:产权|任何)?.{0,40}关联关系|权属清晰|妨碍权属|(?:签字|盖章|公章).{0,40}生效|法律效力|税费.{0,30}承担"
    r"|工商变更登记(?:手续)?(?:办理)?完[成毕]之日|配合办理.{0,20}工商变更|(?:派息|派发股利).{0,40}除权"
    r"|业绩.{0,30}未经注册会计师审计|独立董事专门会议|^根据《.*构成关联交易$")
# 「于某月某日召开董事会，审议通过了《……》，现将有关事项公告如下：」
_MEETING = re.compile(
    r"审议(?:并)?通过[^，。]{0,80}(?:议案》?|事项)[^，。]{0,6}[，。]?(?:(?:现将.*|具体)(?:公告|情况|说明)如下[：:。]?)?$")
_AS_FOLLOWS = re.compile(
    r"^(?:(?:[^，。]{2,28}公司(?:（[^（）]*）)?)?(?:根据|按照).{0,160}(?:规定|要求|指引)[^，]{0,4}，)?(?:公司)?现(?:将|就).*(?:公告|说明|披露)如下[：:。]?$")
# 合同这一节多半是几条摘要；长过这么多的是整份抄下来的，价钱和影响前后另有两节讲，不要。
_CONTRACT = re.compile(r"(?:协议|合同).{0,12}(?:内容|条款)")
_COPIED = 3000
# 提要里说风险的句子。
_RISK = re.compile(r"风险|不确定")


def told(blocks: Sequence[Block]) -> list[Block]:
    """讲事情的几块。"""
    blocks = _whole(blocks)
    pledged = [at for at, one in enumerate(blocks[:16], 1) if one.kind != "t" and _PLEDGE.search(one.text)]
    start = max(pledged, default=0)
    ends = (at for at, one in enumerate(blocks) if at >= start and one.kind != "t" and _over(blocks, at))
    summary, body = _split(blocks[start:next(ends, len(blocks))])
    if _PLAN.search("".join(one.text for one in blocks[:start])):  # 标题长的印成两行，折在「股份」和「计划」中间
        short = [one for one in _facts(summary) if not _RISK.search(one.text)]
        if any(re.search(r"\d", one.text) for one in short):
            return short
    return _no_copied(_facts(body)) or _facts(summary)


def _over(blocks: Sequence[Block], at: int) -> bool:
    """「特此公告」、落款：公司名和日期各占一行。"""
    text = blocks[at].text.strip()
    return bool(_OVER.match(text) or _SIGNED.match(text) or at + 1 < len(blocks) and text.endswith("有限公司")
                and _DATED.match(re.sub(r"\s", "", blocks[at + 1].text)))


def _split(blocks: list[Block]) -> tuple[list[Block], list[Block]]:
    """（提要，正文）。提要自己也分「一、二、」的，正文从第二个「一、」起。"""
    if not blocks or not _SUMMARY.match(blocks[0].text.strip()):
        return [], blocks
    at = next((at for at, one in enumerate(blocks) if at > 1 and one.text.startswith("一、")), len(blocks))
    if at == len(blocks):
        return blocks[1:], []
    while at > 2 and blocks[at - 1].kind == "p" and _FOREWORD.search(blocks[at - 1].text):
        at -= 1
    return blocks[1:at], blocks[at:]


def _whole(blocks: Sequence[Block]) -> list[Block]:
    """按编号定标题是几级，折断的一句接回去。

    「（四）收费标准：……」印得再粗也是正文，「一、交易概述」印得和正文一样也是标题；「1、」「（1）」开头的短句，底下有字的才算
    标题，一条挨一条的是列着的几样东西。
    """
    out: list[Block] = []
    above = 2
    for at, one in enumerate(blocks):
        text = one.text.strip()
        if one.kind == "t" or not text:
            out.append(one)
            continue
        style = next((n for n, pattern in enumerate(_STYLES) if pattern.match(text)), None)
        after = next((later for later in blocks[at + 1:at + 2]), None)
        short = len(text) <= 40 and not re.search(r"[。；，]|[：:].", text)
        if style is None:
            titled = one.kind == "h" and short
            level = above + 1
        else:
            listed = after is not None and after.kind != "t" and _STYLES[style].match(after.text.strip())
            titled = short and (style < 2 or not listed and not text.endswith(("：", ":")))
            level = above = style + 2 if titled else above
        if titled:
            out.append(replace(one, kind="h", level=min(level, 6)))
        elif out and out[-1].kind == "p" and len(out[-1].text) >= 20 and not _ENDS.search(out[-1].text) \
                and not _MARKED.match(text) and not _ITEM.match(text):
            out[-1] = replace(out[-1], text=out[-1].text + text)
        else:
            out.append(replace(one, kind="p"))
    return out


def _facts(blocks: Sequence[Block]) -> list[Block]:
    """去掉不要的小节、表和句子，空了的标题不留。"""
    out: list[Block] = []
    dropping = 0
    for one in blocks:
        if one.kind == "h":
            if dropping and one.level > dropping:
                continue
            dropping = one.level if _LEGAL.search(one.text) and not _WHY.search(one.text) else 0
            while out and out[-1].kind == "h" and out[-1].level >= one.level:
                out.pop()
            if not dropping:
                out.append(one)
        elif dropping:
            continue
        elif one.kind == "t":
            if not _REGISTRY_TABLE.search("\n".join("\t".join(row) for row in one.table.rows)):
                out.append(one)
        elif text := _said(one.text):
            out.append(replace(one, text=text))
    while out and out[-1].kind == "h":
        out.pop()
    return out


def _no_copied(blocks: list[Block]) -> list[Block]:
    """整份抄下来的合同不要。"""
    starts = [at for at, one in enumerate(blocks) if one.kind == "h" and one.level == 2] + [len(blocks)]
    copied = [(start, end) for start, end in pairwise(starts) if _CONTRACT.search(blocks[start].text)
              and sum(len(one.text) for one in blocks[start:end]) > _COPIED]
    return [one for at, one in enumerate(blocks) if not any(start <= at < end for start, end in copied)]


def _said(text: str) -> str:
    """一段话去掉套话，剩下的一个字不动。"""
    if _REGISTRY.match(re.sub(r"\s", "", text)):
        return ""
    said = re.findall(r"[^。]+。?", text.strip())
    return "".join(one for one in said if not any(
        pattern.search(one.strip("。 ")) for pattern in (_ASIDE, _MEETING, _AS_FOLLOWS))).strip()


def convert(source, url: str = "") -> tuple[str, int]:
    """一份公告 → (正文, 总页数)。"""
    filing = pdf.convert(source)
    kept = told(in_plain_chinese(filing))
    if not any(one.kind != "h" for one in kept):
        raise NotWanted("剪掉套话就没有字了")
    return article_md(kept, url), filing.pages


# ---------------------------------------------------------------- 叫什么名字，底下写哪一句

# 「（以下简称“公司”）」「（9858.HK，简称“某某牧业”）」「（某某 Limited，以下亦称“目标股权”）」
_DEFINED = re.compile(
    r"[（(](?:[“「\"]|连同|与其|(?:[^（）()]|[（(][^（）()]*[）)])*(?:简称|合称|统称|亦称|下称))(?:[^（）()]|[（(][^（）()]*[）)])*[）)]")
_NUMBER = re.compile(r"^(?:[●•■①-⑳]|[（(]\w{1,3}[）)]|\d{1,2}[、.．）)](?!\d)|[一二三四五六七八九十]+、)\s*")
_TAIL = re.compile(
    r"[，,](?:具体(?:情况|内容|方案|明细)?|(?:有关|主要)(?:情况|内容))如下$|，(?:具体|最终)[^，]{0,60}为准$"
    r"|，(?:减持|增持|回购)期间，?如.*$|，协议自签署之日起.*$")
# 不说事的句子：单位、哪一期、是哪一类预告、「具体情况如下」。
_NOTHING = re.compile(
    r"^(?:[（(]?(?:除特别说明|单位|币种)|注\d?[：:]|业绩预告(?:期间|时间)|预计的?(?:经营)?业绩|业绩预告情况|自愿性|预计净利润为)"
    r"|^20\d\d年[\d年月日\s至\-–—~～]+$|^[^，]*如下$")
# 说了等于没说的：对经营没有影响、不损害股东、照哪条规则算关联交易、假设怎样、感谢离任的人、还要办的手续、把标题念一遍。
_HOLLOW = re.compile(
    r"不存在(?:损害|重大争议|减值)|不(?:会|影响)[^，]{0,60}(?:影响|经营|变[更化])|构成关联|关联(?:关系)?情形|交易类别|指引第|会计准则第"
    r"|(?:规定|准则)$|衷心感谢|按法定程序|不确定性|^(?:假设|若|上述|同时，若)|执行$|影响金额将|有[利助]于|优势将|公告《[^》]{20,}》$")
# 标题说的是做了什么。
_ACTS = re.compile(
    r"收购|出售|转让|受让|认购|置换|分拆|增资|引入|投资建设|设立|签订|签署|中标|定点|终止|计提|离任|辞职|选举|聘任|变更|核准|更正|许可|调查|诉讼"
    r"|留置|处罚|批准")
# 哪份公告都有的词，拿来比句子没有用。
_COMMON = re.compile(r"(?:全资|控股|参股|境外)*子?公司|股份|股权|集团|有限|部分|相关|关于|本次|暨|以及")
_EARNS = re.compile(r"(?:实现|预计).{0,40}(?:净利润|净亏损|亏损).{0,24}\d[\d,.]*\s?(?:亿|百?万)?元")
_TAKES = re.compile(r"(?:实现|预计).{0,40}收入.{0,24}\d[\d,.]*\s?(?:亿|百?万)?元")
_SPENDS = re.compile(r"(?:金额|总额|资金|不低于|不少于|不超过).{0,60}\d\s?[万亿]?元(?!/)")
_SHARES = re.compile(r"不(?:超过|低于|少于).{0,12}\d[\d,.]*\s?万?股")
_AMOUNT = re.compile(r"\d[\d,.]*\s?(?:[百千]?[万亿]*(?:美|港|欧|日)?元|%|％|GWh)")
_MONEY_SAID = re.compile(r"\d[\d,.]*\s?(?:百万|[百千]?[万亿])?(?:美|港|欧|韩)?元(?!/)")
# 花了多少钱、作价多少的那句。
_PAID = re.compile(
    r"(?:对价|价款|交易(?:价格|金额)|认购总价|增资(?:总额|金额)|投资(?:总额|金额|约)|总投资|减值(?:准备|损失)|注册资本(?:为)?人民币)[^，。；]{0,24}?"
    r"\d[\d,.]*\s?(?:百万|亿|万)?(?:美|港|欧)?元(?!/)|按照?\d[\d,.]*\s?(?:亿|万)元的(?:价格|对价)|收费比例为\d[\d.]*%")
# 开头说照哪份文件、为了什么的，从说谁做什么的那一截写起。
_PREAMBLE = re.compile(r"^(?:根据|按照|依据|为|基于|鉴于|据此|但?受|经(?!财务)|综合考虑)")
_SUBJECT = re.compile(
    r"^(?:近日|同日|于?20\d\d年|本?公司|董事会|同意|将由|[^，]{2,30}(?:有限公司|集团)|拟|[^，]{2,12}(?:计划|拟|将))")
_PASSED = re.compile(r"^.*?审议(?:并)?通过了?《[^》]*》(?:等[^，]*)?，(?:同意)?")
# 标题里另外不写的开头：什么时候，公司自己。
_OPENING = re.compile(
    r"^(?:近日|近期|(?:本?公司)?自?20\d\d年\d{1,2}月\d{1,2}日[^，]{0,4}起?|本?公司自[^，]*起|经[^，]*"
    r"|[^，。]{0,24}?(?:公司|集团)(?:注意到|关注到|获悉|公告))，|^[^，。]{2,24}?股份有限公司(?=全资|控股|子公司|下属)")
_LONGEST = 56


def named(title: str, body_md: str) -> tuple[str, str]:
    """（标题，底下写的那一句）。

    那一句说的是标题那件事，尽量带着数：业绩是归属于股东的净利润，经营数据是各样卖了多少，回购是花多少钱，别的是正文里和标题
    说到一处的一句，没说多少钱的后面接上说钱的那句。标题上只写着「重大事项公告」的，把正文头一句补进标题。
    """
    parts = parse(body_md)
    about = title.partition("，")[2].removesuffix("）")
    said = [text for text in _sentences(parts) if not _NOTHING.search(text)]
    if not about:
        first = _direct(next(iter(said), ""))
        return (f"{title.removesuffix('）')}，{_short(first)}）" if first else title), readable(to_the_point(first))
    if re.search(r"业绩(?:预|快报)", about):
        found = _results(said, about) or _forecast(parts, "预计" if "预" in about else "")
    elif "经营数据" in about:
        found = _sales(parts)
    elif _PLAN.search(about):
        found = next((text for pattern in (_SPENDS, _SHARES) for text in said if pattern.search(text)), "")
    elif "会计" in about:
        found = next((text for text in said if re.search(r"调整|拟对|变更为", text)), "")
        found += f"。{restated}" if (restated := _restated(parts)) else ""
    else:
        found = ""
    return title, readable(_cut(_direct(found), about) if found else _about(said, about))


def _sentences(parts: Sequence[Part]) -> list[str]:
    """正文里一句一句的话，不带编号和「（以下简称……）」。"""
    out = []
    for part in parts:
        if part.kind == "p":
            text = _NUMBER.sub("", _DEFINED.sub("", part.text.replace("\n", "")).strip())
            out += [_TAIL.sub("", one.strip(" ：:，")) for one in text.split("。")]
    return [one if "”" in one else one.lstrip("“") for one in out if one]


def _results(said: Sequence[str], about: str) -> str:
    """写着赚了多少的头一句，没有就是收了多少。标题说的是全年的，不拿只讲第四季度的那句。"""
    fits = [text for text in said if "季度" in about or "季度" not in text]
    return next((text for pattern in (_EARNS, _TAKES) for text in fits if pattern.search(text)), "")


def _pairs(text: str) -> set[str]:
    """两个两个的字，不跨过标点和哪份都有的词。"""
    return {one + two for run in re.findall(r"\w+", _COMMON.sub(" ", text)) for one, two in pairwise(run)}


def _about(said: Sequence[str], about: str) -> str:
    """和标题说到一处的一句：标题里的字两个两个地数，说到的多，说了做什么，写着多少钱，排得靠前。把标题又念一遍的往后放。

    里面没有钱数的，后面接上写着作价多少的那句；附了条件才批的，接上哪样不得超过多少。
    """
    texts = [_direct(text) for text in said]
    told = [text for text in texts if not _ITEM.match(text) and not _HOLLOW.search(text)] or texts
    if not told:
        return ""
    wanted, acts = _pairs(about), set(_ACTS.findall(about))

    def near(at: int) -> float:
        text = told[at]
        return (len(wanted & _pairs(text)) / max(len(wanted), 1) + 0.3 * any(act in text for act in acts)
                + 0.15 * bool(_AMOUNT.search(text)) + 0.2 * bool(_PAID.search(text)) + 0.05 * ("拟" in text)
                - 0.3 * (len(_pairs(text) - wanted) < 10) - 0.3 * bool(_PREAMBLE.match(text)) - 0.02 * at)

    best = _cut(told[max(range(min(len(told), 12)), key=near)], about)
    if "限制性条件" in about and (limit := next((one for one in texts if re.search(r"不得超过.*\d", one)), "")):
        return f"{best}。{limit}"
    if _MONEY_SAID.search(best) or not acts:
        return best
    price = to_the_point(next((text for text in texts if _PAID.search(text) and not _HOLLOW.search(text)), ""))
    if len(best) + len(price) > 130 and price:
        price = next(part for part in re.split("[，；]", price) if _PAID.search(part))
    return f"{best.removesuffix('……')}{'……' if best.endswith('……') else '。'}{price}" if price else best


def _direct(text: str) -> str:
    """不要开头的「为了……」「根据……」「董事会审议通过了《……》，同意」。"""
    text = _PASSED.sub("", text) if len(_PASSED.sub("", text)) >= 12 else text
    if _PREAMBLE.match(text):
        parts = text.split("，")
        at = next((at for at, part in enumerate(parts) if at and _SUBJECT.match(part)), 0)
        text = "，".join(parts[at:]).removeprefix("同意").removeprefix("将由").removeprefix("因此")
    return text


def _cut(text: str, about: str) -> str:
    """从事情本身说起，太长的断在标点上，标题说的那件事要还在里面。"""
    text = to_the_point(text)
    if len(text) <= FITS:
        return text
    at = max(text.rfind(mark, 40, AT_MOST) for mark in "；，。")
    acts = _ACTS.findall(about)
    if acts and not any(act in text[:at] for act in acts):
        if start := min((found for act in acts if (found := text.find(act)) >= 0), default=0):
            return _cut(text[max(text.rfind(mark, 0, start) for mark in "，；") + 1:], about)
    return text[:at if at > 0 else AT_MOST] + ("……" if at < len(text) else "")


def _short(text: str) -> str:
    """放进标题的一句，太长的断在逗号、顿号上。"""
    while (cut := _OPENING.sub("", text)) != text and cut:
        text = cut
    if len(text) <= _LONGEST:
        return text
    at = max(text.rfind(mark, 12, _LONGEST) for mark in "，、")
    return text[:at if at > 0 else _LONGEST] + "……"


def _tables(parts: Sequence[Part]) -> list[tuple[Part, float, str]]:
    """每张表，它的数是几元一个（「单位：万元」写在表前面一行），它上面那个标题。"""
    out, size, above = [], 0.0, ""
    for part in parts:
        if part.kind == "h":
            above = part.text
        elif part.kind == "p" and "单位" in part.text:
            size = ledger.unit("", part.text)
        elif part.kind == "t":
            out.append((part, ledger.unit("", part.text) or size, above))
    return out


def _worth(text: str, size: float) -> str:
    """没写单位的数，按 size 元一个写成多少元。"""
    return re.sub(r"(?<![\d.])\d[\d,]*(?:\.\d+)?(?![\d%％,.]|万元)",
                  lambda found: f"{float(found[0].replace(',', '')) * size:.2f}元", text) if size else text


# 格子里和数写在一起的字：「盈利：人民币」。
_BESIDE = re.compile(r"人民币|盈利|亏损(?=[：:]?\s*-)|[：:\s]")


def _forecast(parts: Sequence[Part], label: str) -> str:
    """业绩表里归属于股东的净利润：这一期多少（多少到多少），涨跌多少，上年同期多少。"""
    for table, size, _above in _tables(parts):
        rows = [row for row in table.rows if "归属于" in row[0] and "净利润" in row[0] and "扣除" not in row[0]]
        last = next((at for at, name in enumerate(table.columns) if "上年同期" in name), 0)
        if not rows or not last:
            continue
        cells = [_BESIDE.sub("", "".join(row[1:last])) for row in rows]
        said = [text if re.search("[%％]", text) else _worth(text, size) for text in cells if text]
        grown = [at for at, name in enumerate(table.columns) if at > last and "增减" in name]
        said += [f"同比{row[at]}%" for row in rows for at in grown]
        before = _worth(_BESIDE.sub("", rows[0][last]), size)
        return "，".join([f"{label}{rows[0][0]}{said[0]}", *said[1:], *([f"上年同期{before}"] if before else [])])
    return ""


def _restated(parts: Sequence[Part]) -> str:
    """差错更正：最后一张利润表（日子最长的那一期）里，收入和归属于股东的净利润原来写多少，改成了多少。"""
    when, told = "", ""
    for part in parts:
        if part.kind == "h" and (period := re.search(r"20\d\d年[^，。]{0,6}(?=合并)", part.text)):
            when = re.sub("年第?三季度", "年前三季度", period[0])
        columns = [next((at for at, name in enumerate(part.columns) if re.search(which, name)), 0)
                   for which in ("原列报|(?:更正|调整|重述)前", "(?:更正|调整|重述)后")] if part.kind == "t" else [0, 0]
        if not all(columns):
            continue
        size = ledger.unit("", part.text) or next(size for table, size, _above in _tables(parts) if table is part)
        rows = [next((row for row in part.rows if re.search(which, row[0])), None)
                for which in ("营业收入", "归属于母?(?:公司|上市公司).*净利润")]
        changed = [f"{name}{_worth(row[columns[0]], size)}改为{_worth(row[columns[1]], size)}"
                   for name, row in zip(("营业收入", "归属于股东的净利润"), rows, strict=True) if row]
        told = f"{when}：{'，'.join(changed)}" if changed else told
    return told


def _sales(parts: Sequence[Part]) -> str:
    """头一张表：各种产品、各个渠道卖了多少。一行就是全部的，一格一格念；一样一行的，念这一期那一列。"""
    for table, size, above in _tables(parts):
        if not size or not table.rows:
            continue
        if len(table.rows) == 1:
            head, *values = table.rows[0]
            cells = [(name.split()[-1], value) for name, value in zip(table.columns[1:], values, strict=False)]
        else:
            cells = [(row[0], row[1]) for row in table.rows if not re.search(r"合\s*计", row[0])]
            what = re.search(r"\w*收入(?=按)", re.sub(r"[（(].*?[）)]", "", above))
            head = table.columns[1] + (what[0] if what else "")
        sold = [f"{name}{_worth(value, size)}" for name, value in cells if re.search(r"\d", value)]
        return f"{head}：{'，'.join(sold)}"
    return ""
