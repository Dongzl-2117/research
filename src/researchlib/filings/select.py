"""从整份财报里挑出值得进库的章节，写成文章的 Markdown。

一份 A 股年报约 27 万字，管理层讨论与分析占 11%，主要财务指标 1.4%，三张合并报表加几个关键附注约 3%；
剩下的是会计政策、公司治理、承诺事项、关联交易、母公司报表这类格式文字，每家每年几乎一样。
整份放进来，检索和问库会被它们淹掉。所以按标题挑：标题认得出的留或去，认不出的跟着它上一级走。

规则都写在标题上，和公司无关。先把繁体换成简体（``text.plain``），港股和 A 股共用一套写法。
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field, replace

from researchlib.filings.pdf import Block, Filing, Table, table_md
from researchlib.filings.text import plain

KEEP, DROP, STICKY = "keep", "drop", "sticky"  # sticky：整节都不要，里面的小标题认得出也不要

# ---------------------------------------------------------------- 标题的写法

_CN = "一二三四五六七八九十"
# 财务报表附注的大节。有的报告编号后面不写顿号：「四  合并财务报表项目附注」。
_NOTE_SECTION = (
    r"(?:(?:合并|母?公司)?财务报表(?:主要)?(?:项目)?(?:附注|注释)|(?:重要|主要)会计政策|税项[（(]?续?[)）]?$|公司(?:的)?基本情况"
    r"|(?:企业)?合并(?:范围|及合并)|在其他主体|分部(?:信息|报告)|关联方|股份支付|(?:承诺|或有)(?:及或有)?事项|资产负债表日后|金融工具"
    r"|公允价值(?:估计|的披露)|资本管理|母?公司财务报表|财务报表(?:的)?(?:编制基础|补充资料)|补充资料)")
_STYLES = (
    ("chapter", re.compile(rf"^第([{_CN}]+)[节章]\s*")),
    ("cn", re.compile(rf"^([{_CN}]{{1,3}})(?:[、．.]\s*|\s*(?={_NOTE_SECTION}))")),
    ("(cn)", re.compile(rf"^[(（]([{_CN}]{{1,3}})[)）]\s*")),
    ("n.n", re.compile(r"^(\d{1,2}(?:\.\d{1,2})+)[、．.\s]?\s*")),
    ("(n)", re.compile(r"^[(（](\d{1,2})[)）]\s*[.、]?\s*")),
    ("n)", re.compile(r"^(\d{1,2})[)）]\s*")),
    ("n", re.compile(r"^(\d{1,2})[、．.\s]\s*(?!\d)")),
    ("(a)", re.compile(r"^[(（]([a-z]{1,3})[)）]\s*", re.I)),
)


def _cn_number(text: str) -> int:
    tens, ten, ones = text.partition("十")
    if not ten:
        return _CN.index(text) + 1 if len(text) == 1 else 0
    return (_CN.index(tens) + 1 if tens else 1) * 10 + (_CN.index(ones) + 1 if ones else 0)


def style_of(title: str) -> tuple[str, int, str]:
    """(写法, 编号, 去掉编号的标题)。没有编号的写法是 plain、编号 0。"""
    for name, pattern in _STYLES:
        match = pattern.match(title)
        if match:
            mark = match.group(1)
            if name in ("chapter", "cn", "(cn)"):
                number = _cn_number(mark)
            elif mark.isdigit():
                number = int(mark)
            else:
                number = 0
            return name, number, title[match.end():].strip()
    return "plain", 0, title.strip()


# ---------------------------------------------------------------- 哪些要，哪些不要

# 三张合并报表：不管在哪一节里、上一级认没认出来都要。母公司单独的那几张不要（投资者看合并口径）。
_CONTINUED = r"[\s\-－—]*[（(]?续[)）]?"
_STATEMENTS = re.compile(
    r"^(?:(?:截至)?\d{4}年(?:(?:上?半年)?度?|(?:第?[一二三1-3]|前三)季度|\d{1,2}[-－–—至]\d{1,2}月|\d{1,2}月\d{1,2}日(?:止.{0,8}(?:期间|年度|个月))?)?)?"
    r"(?:(?:中期)?(?:简明|未经审核|未经审计)*)?(?:合并|综合)(?:及(?:母)?公司|及银行|及本行)?"
    rf"(?:资产负债表|财务状况表|利润表|损益表|收益表|全面收益表|损益及其他全面收益表|现金流量表)(?:{_CONTINUED})?$")

_EQUITY = re.compile(rf"[^表，。]{{0,32}}权益变动表(?:{_CONTINUED})?")  # 这一张不要，标题也得认出来

# 港股的写法多：「未经审计中期简明合并经营状况及全面（亏损）╱收益表」。附注的大标题也算。
_HK_STATEMENTS = re.compile(
    r"^(?:中期|简明|未经审核|未经审计)*(?:(?:合并|综合)(?:资产负债表|财务状况表|现金流量表|[^表]{0,12}?(?:利润|损益|收益|全面收入|亏损)[)）]?表)"
    rf"|(?:合并|综合)?(?:中期)?财务(?:报表|资料)附注)(?:{_CONTINUED})?$")

_ALWAYS_OUT = (
    r"(?:股东|所有者|股本)?权益变动表|^公司(?:资产负债表|利润表|现金流量表)|会计政策|会计估计|会计差错|编制基[础准]|编制及呈列|呈列基准|合并基准|综合基准|合规声明|准则.{0,6}修订|已颁布但|新订及|经修订|会计准则第"
    r"|审计报告|审计意见|关键审计事项|会计师|核数师|注册会计师|审阅报告|内部控制|备查文件"
    r"|关联(?:方|交易|人)|关连(?:方|交易|人)|股份支付|以股份为基础|购股权|认股权计划|股份奖励|受限制?股份|股份激励|激励份额|股权激励|股份计划|员工持股"
    r"|公允价值(?:计量(?!且)|的披露|层级|估计)|公平值(?:计量(?!且)|层级)|金融工具的?风险|(?:金融|财务)风险(?:管理|因素)|信[贷用]风险|流动性风险|利率风险"
    r"|释义|词汇|专用术语|前瞻性?(?:陈述|声明|资料)|免责|安全港|目录$|重要提示"
)

# 港交所的业绩公告本来就短，默认都要，去掉这些。
_HK_OUT = re.compile(
    _ALWAYS_OUT
    + r"|^一般资料|^公司资料|企业所得税$|利得税$|预[提扣](?:所得)?税|^支柱二|开曼|维尔京|处女群岛"
    r"|企业管治|管治守则|标准守则|证券交易的|审核委员会|审计委员会|工作范[围畴]|(?:刊登|刊发|登载).{0,16}(?:报告|年报|网站|业绩|公[布告])"
    r"|^母公司(?:资产负债表|利润表|现金流量表|所有者权益|股东权益)"
    r"|暂停办理|股份过户|记录日期|股东周年大会|股东(?:特别)?大会|致谢|^董事会(?:成员)?$|公众持股|优先购买|信息披露|不竞争"
    r"|所得款项|全球发售|首次公开发售|配售|募集资金|储备$|受限制?净资产"
    r"|电话会议|^关于|投资者关系|媒体|联络|联系(?:人|方式)|汇率|便利(?:折算|换算)|董事.{0,6}(?:变[动更]|简历|权益)|非.{2,8}会计准则财务(?:指标|计量)(?:的使用)?$"
    r"|对法律法规的合规|持续经营"
)
# 只有附注里那条不要，利润表里的行名照留。
_HK_EPS_NOTE = re.compile(r"每股(?:基本|摊薄|经调整)?(?:盈利|亏损|收益|溢利)$")
# 没有编号的标题接在一节不要的后面、又认不出来：多半还是那一节里的小标题或表头，跟着不要；这些认得出是新的一节。
_HK_IN = re.compile(
    r"摘要|概[要览]|回顾|展望|前景|策略|战略|业绩|业务|经营|营运|运营|分部|收[入益]|销售|成本|毛利|开支|费用|支出|利润|溢利|盈利|亏损|存货|应[收付]|现金|资金|资产|资本|借[款贷]|负债|贷款"
    r"|股息|分派|回购|购回|赎回|购买、出售|雇员|员工|人力资源|报告期(?:间)?后|期后|结算日后|产品|服务|地区|客户|门店|渠道|会员|研发|创新|投资|收购|出售|比较|致辞|报告书|主席|财务")

# A 股年报、半年报按「第几节」分。不在这里的节（公司治理、重要事项、股份变动、债券、财务报告……）默认不要，
# 里面的小标题合 _CN_IN 的才捡出来。
_CN_CHAPTER_IN = re.compile(
    r"管理层讨论|经营情况(?:的)?讨论|董事会报告|董事局报告|业务概要|业务回顾|经营(?:层)?讨论|致(?:全体)?股东|股东的?信|致辞|董事长的话")
_CN_IN = re.compile(
    r"主要(?:的)?会计数据|主要财务(?:指标|数据)|会计数据[及和与]财务指标|财务(?:指标)?摘要|财务概要|分季度|非经常性损益"
    r"|利润分配|现金分红|员工情况|股份回购|回购股份"
    # 合并财务报表项目注释里只要这几项：周转、预收、收入构成、费用构成、分部。
    r"|^应收账款$|^存货$|^预付款项$|^合同负债|^预收(?:款项|账款)$|^营业(?:总)?收入|^(?:销售|管理|研发|财务)费用$"
    r"|分部(?:信息|报告)|报告分部|^商誉$|^在建工程$|^投资收益$")
_CN_OUT = re.compile(
    r"接待(?:调研|投资者)|沟通、采访|募集资金|法律法规|行业政策(?!变化)|准则不适用|境内外会计准则|受限情况|受限的?资产|权利受限|市值管理|估值提升"
    r"|衍生品投资|证券投资|以公允价值计量|坏账准备|核销|计提|减值准备的|公司控制的结构化主体|控股股东|实际控制人|融资融券|限售"
    r"|制定、执行或调整|专项说明|未分配利润的用途|信用减值|税项$|股东(?:总数|数量|持股)|前(?:十|10)名(?:普通)?股东|战略投资者"
    r"|可收回金额|商誉所在资产组|(?:欠款|供应商|预付对象)方?归集的|培训计划|薪酬政策|劳务外包|退市风险")
_CN_STICKY = re.compile(
    _ALWAYS_OUT + r"|母公司|^公司财务报表|公司(?:的)?基本情况$|税项$|合并范围的变[更动]|在其他主体中的权益|政府补助$"
    r"|金融工具|承诺(?:及|事项|与)|或有事项|资产负债表日后|补充资料|公司治理报告|董事.{0,8}(?:情况|报酬|持股)|监事|高级管理人员")

# 没有「第几节」的报告（A+H 两地上市的银行、保险、能源公司）靠大标题分。
_BIG_IN = re.compile(
    _CN_CHAPTER_IN.pattern + r"|^(?:报告|财务|业绩)(?:摘要|概要|概览)$|经营(?:情况)?(?:概览|亮点)|综合(?:财务|经营)分析"
    r"|业务(?:经营)?分析|财务报表分析|^业务(?:概览|综述)$|^讨论与分析$|^董事长报告书?$"
    r"|资源量和储量|主要(?:运营产品|经营指标)|(?:计划|规划)[及和与]展望")
_BIG_OUT = re.compile(
    r"公司治理|企业管治|治理报告|重要事项|股份变动|债券|环境(?!电器)|社会责任|可持续发展|财务报告|财务报表(?!分析)|审计报告"
    r"|目录|释义|备查文件|公司简介(?![和及])|公司信息|优先股|荣誉|组织架构|机构名录")

# 这些报告的大标题常常不比小标题大：整行就是这几个词的才算大标题（「应付债券利息支出」里有「债券」，它是小标题）。
BIG_TITLE = re.compile(
    r"\d{0,4}年?(?:董事长|行长|总裁|主席)?致辞|董事长报告书?|(?:报告|财务|业绩|会计数据[及和与]财务指标)(?:摘要|概要|概览)|公司简介和主要财务指标"
    r"|(?:管理层|经营情况)?讨论与分析"
    r"|(?:公司(?:简介[和及与])?)?(?:业务|经营情况)(?:回顾|概览|概要)|(?:综合)?(?:财务|经营|业务)(?:报表)?分析|资源量和储量|主要(?:运营产品|经营指标)|\d{4}年?计划[及和与]展望"
    r"|(?:公司|企业)(?:治理|管治)(?:报告)?|治理报告|(?:其他)?重要事项|股份变动[及和与]股东情况|(?:公司)?债券(?:相关)?情况|环境[和与及]社会(?:责任)?|(?:企业)?社会责任(?:报告)?"
    r"|可持续发展(?:报告)?|财务报告|财务报表|审计报告|目录|释义|备查文件(?:目录)?|公司(?:简介|信息|荣誉)|优先股(?:相关)?情况|荣誉与?奖项|组织架构图?|机构名录|董事会报告书?")


_LISTING = re.compile(r"目[录次]")
STATEMENT = re.compile(rf"(?:资产负债表|财务状况表|利润表|损益表|收益表|现金流量表|权益变动表)(?:{_CONTINUED})?$")
_PERIOD_LINE = re.compile(
    r"(?:截至|于)?\d{4}年(?:度|\d{1,2}月\d{1,2}日|\d{1,2}[-－–—至]\d{1,2}月|第?[一二三四1-4]季度|半年度|上半年)?(?:止[^业绩公告]{0,12})?")
_CREDIT = re.compile(r"(?:数据|资料)?来源[:：]")

# 落款。美股港股两地上市的公司，公告开头先是一页落款，后面才是业绩新闻稿：落款之后从头算。
_SIGNED = re.compile(r"^承董事会命|^代表董事会|^香港[,，]?\s*\d{4}年|^\d{4}年\d{1,2}月\d{1,2}日$")


# A 股报告里「一、」下面是「（一）」，再下面是「1、」「（1）」。
_UNDER = {"cn": ("(cn)", "n", "n.n", "(n)", "n)", "(a)"), "(cn)": ("n", "n.n", "(n)", "n)", "(a)")}


@dataclass
class _Open:
    """正在里面的一级标题。"""

    style: str
    number: int
    title: str
    state: str
    level: int = 9
    block: Block | None = None
    shown: bool = False  # 标题写出来了没有


@dataclass
class Picked:
    blocks: list
    kept: int = 0      # 留下的字数
    total: int = 0     # 整份的字数
    titles: list = field(default_factory=list)  # [(留没留, 级别, 页, 标题, 字数)]，给人看的清单
    passed: set = field(default_factory=set)  # 不是标题也不是正文的几块：落款，又印了一遍的章名，目录页上的
    every: list = field(default_factory=list)  # 美股的整份，没留下的标着 left
    folds: tuple = ()  # 没留下的章节，折起来放在原位（folded.Fold）


def _size(block: Block) -> int:
    if block.kind == "t":
        return sum(len(c) for row in block.table.rows for c in row)
    return len(block.text)


def _equity_changes(block: Block) -> bool:
    """权益变动表的大标题居中印在表上面，读进了列名里（顺丰年报），没有标题可认：和写着标题的一样，不要。"""
    return block.kind == "t" and block.table.header_rows > 0 and any(
        "权益变动表" in cell for cell in block.table.rows[0][1:])


def _statement(title: str, market: str) -> bool:
    """报表、报表附注的大标题：不管在哪一节后面，都从这里重新开始。"""
    bare = re.sub(r"\s+", "", title)
    return bool(_STATEMENTS.match(bare) or market == "hk" and _HK_STATEMENTS.match(bare))


def _own_state(title: str, market: str, *, noted: bool) -> str | None:
    """标题自己说得清的：要、不要、整节不要。说不清返回 None，跟着上一级。noted：这个标题带编号。"""
    bare = re.sub(r"\s+", "", title)
    if _statement(title, market):
        return KEEP
    if market == "hk":
        return STICKY if _HK_OUT.search(bare) or noted and _HK_EPS_NOTE.search(bare) else None
    if _CN_STICKY.search(bare):
        return STICKY
    if _CN_OUT.search(bare):
        return DROP
    if _CN_IN.search(bare):
        return KEEP
    return None


def choose(blocks: list[Block], market: str, *, whole: bool) -> Picked:
    """按标题一路走下来，标出每一块留不留。whole：默认都要（港股公告、A 股季报）。"""
    heads = [(i, *style_of(b.text)) for i, b in enumerate(blocks) if b.kind == "h"]
    after = {i: heads[k + 1:] for k, (i, *_rest) in enumerate(heads)}
    default = KEEP if whole else DROP
    chapterless = not any(style == "chapter" for _i, style, _n, _t in heads)
    before = KEEP  # 上一个标题那一节留没留
    stack: list[_Open] = []
    chapter = _Open("chapter", 0, "", default)
    picked = Picked([])
    places: list[int] = []  # 留下的每一块原来是第几块
    parents: set[int] = set()  # 补写出来的上级标题，是留下的第几块
    series: dict[str, tuple[int, list[_Open]]] = {}  # 每种编号上一次数到几，那时挂在哪几级标题底下
    signed = -9
    shut: Block | None = None  # 正在里面的「独立核数师报告」「词汇」：里头比它小的标题，不管叫什么都不要
    # 公告里夹着一整本年报的（安踏）：最后一页又是公告自己的话，标题和头两页的印得一样
    outer = {b.look for b in blocks if b.kind == "h" and b.look and b.page <= 2}
    booked = False  # 报表开始了没有
    listed = 0  # 目录在第几页
    for index, block in enumerate(blocks):
        size = _size(block)
        picked.total += size
        if block.kind == "h" and (_CREDIT.match(block.text) or index - signed > 6 and _PERIOD_LINE.fullmatch(
                re.sub(r"\s+", "", block.text))):
            # 报表名底下加粗的「2025年1-12月」「于2025年12月31日」，图底下加粗的「资料来源：国家统计局」
            block = Block("p", block.page, block.text, last_page=block.last_page, at=block.at)
        if block.kind != "h":
            state = stack[-1].state if stack else chapter.state
            if state == KEEP and not _equity_changes(block):
                picked.blocks.append(block)
                places.append(index)
                picked.kept += size
            if picked.titles:
                picked.titles[-1][4] += size
            continue
        style, number, title = style_of(block.text)
        if block.page == listed:
            picked.passed.add(index)
            continue  # 目录里的「管理层讨论与分析」
        if _LISTING.fullmatch(title_only(title)):
            listed = block.page if market == "hk" else 0
        if _SIGNED.search(block.text):
            stack.clear()
            series.clear()
            chapter = _Open("chapter", 0, chapter.title, default if whole else chapter.state)
            before = KEEP
            signed = index
            picked.passed.add(index)
            continue
        if style == "plain" and index - signed <= 6 and re.fullmatch(r"[\u4e00-\u9fff]{2,4}|[A-Za-z .]{4,24}", title):
            signed = index  # 落款里的人名、职务
            picked.passed.add(index)
            continue
        if signed >= 0 and block.page > blocks[signed].page:
            signed = -9  # 翻过一页又有别的标题，落款完了：再往后四个字的「业绩概要」是标题，不是人名
        if shut is not None and block.look and not _statement(title, market) and (
                block.look.em < 0.9 * shut.look.em and block.look not in outer):
            before = STICKY
            picked.titles.append([False, block.level, block.page, block.text, 0])
            continue
        if block.look and not block.look.em:
            # 垫了底色的方块自己的名字（pdf._card）：「股东应占溢利」「研发投入」。它夹在一节中间，不管后面的小节留不留
            state = stack[-1].state if stack else chapter.state
            picked.titles.append([state == KEEP, block.level, block.page, block.text, 0])
            if state == KEEP:
                picked.blocks.append(block)
                places.append(index)
                picked.kept += size
            continue
        if style == "chapter" or style == "plain" and block.level == 2 and _big(title) or (
                # 工行的大标题带编号：「8.讨论与分析」。报表后面带编号的是附注：「1 公司简介」
                chapterless and not whole and (style == "plain" or style == "n" and not booked)
                and BIG_TITLE.fullmatch(title)):
            if re.sub(r"\s", "", title) == re.sub(r"\s", "", chapter.title):
                picked.passed.add(index)
                continue  # 每页页眉都印着的章名
            stack.clear()
            series.clear()
            chapter = _Open("chapter", number, title, _chapter_state(title, market, whole), block.level, block)
            state = chapter.state
            here = chapter
        else:
            if number and any(i.style == style and i.number == number and _same(i.title, title) for i in stack):
                picked.passed.add(index)
                continue  # 「(五) 合并财务报表项目注释（续）」：一节跨页，每页开头重印一遍节名
            restarted = False
            if style == "plain":
                _close_for_plain(stack, after[index], block.level)
            else:
                while stack and stack[-1].style == "plain" and (
                        stack[-1].level >= block.level or STATEMENT.search(stack[-1].title)):
                    # 「公司基本情况」后面的「一、主要财务数据」和它平级；报表后面的「（五）附注」不归报表管。
                    stack.pop()
                for depth, item in enumerate(stack):
                    if item.style == style:
                        restarted = 0 < number <= item.number
                        del stack[depth:]
                        break
                    if market == "cn" and item.style in _UNDER.get(style, ()):
                        del stack[depth:]  # 「1、」底下不会再分「一、」：大节的标题前面漏认了，从这里重来
                        break
                else:
                    # 「1. 一般资料」「2.1 编制基准」，2.2 里又有几个没编号的小标题，然后「3. 分部资料」：
                    # 它接着 1 往下数，和 1 平级，不归那几个小标题管。
                    count, over = series.get(style, (0, []))
                    if market == "hk" and count and count < number <= count + 2:
                        stack[:] = over
                    elif market == "cn" and style in series and style == "n.n" and stack and all(
                            item.style == "plain" for item in stack):
                        # 3.7.3 里的小标题「其他应收款坏账准备的提取情况」不要，后面的 3.7.4、3.8 接着 3.7.3 往下数，
                        # 不归那个小标题管（招行）
                        stack[:] = over
                if number or market == "cn" and style == "n.n":
                    series[style] = number, list(stack)
            above = stack[-1].state if stack else chapter.state
            own = _own_state(title, market, noted=style != "plain")
            if own is KEEP and _statement(title, market):
                state, booked = KEEP, True
                if market == "hk":
                    chapter = _Open("chapter", 0, "", default)  # 前面那一节「企业管治」到这里为止
            elif above == STICKY:
                state = STICKY
            elif restarted and market == "cn" and not whole and chapter.state != KEEP and not _KEY_TITLE.fullmatch(
                    title_only(title)):
                # 编号从头再来，中间那个大标题没认出来（多半是「母公司财务报表主要项目注释」）：
                # 分不清是合并口径还是母公司口径的数，不要。主要会计数据只有合并口径的。
                state = STICKY
            elif market == "hk" and own is None and style == "plain" and before == STICKY and not _HK_IN.search(title):
                state = STICKY
            else:
                state = own or above
            here = _Open(style, number, title, state, block.level, block)
            stack.append(here)
        if not (shut is not None and _same(shut.text, title)):  # 每页页首又印一遍的，小一号
            shut = block if market == "hk" and block.look and _SHUT.fullmatch(title_only(title)) else None
        before = state
        picked.titles.append([state == KEEP, block.level, block.page, block.text, 0])
        if state == KEEP:
            # 从不要的一节里捡出来的（财务报告里的存货、合并利润表）：上级标题一起写上，不然会挂到前面另一章底下。
            for item in (chapter, *stack) if market == "cn" and not whole else ():
                if item is not here and not item.shown and item.block is not None and item.style != "plain":
                    parents.add(len(picked.blocks))
                    picked.blocks.append(item.block)
                    places.append(index)
                    item.shown = True
            here.shown = True
            picked.blocks.append(block)
            places.append(index)
            picked.kept += size
    heading = 0
    for at, block in enumerate(picked.blocks):
        if block.kind == "p" and (_ticked_yes(block) or _SEE_ELSEWHERE.match(block.text.strip())):
            continue  # 「（四）行业经营性信息分析」「√适用 □不适用」「详见本节……」「食品行业经营性信息分析」
        above = picked.blocks[heading]
        if block.kind == above.kind == "h" and at > heading and (heading in parents or (
                places[at] - places[heading] == at - heading and (
                    above.page > 1 and (leads(above.text, block.text) or _printed_over(above, block))
                    or _ANNOUNCEMENT.search(above.text)))):
            picked.blocks[heading] = replace(above, leads=block.text)
        heading = at
    return picked


def _ticked_yes(block: Block) -> bool:
    bare = re.sub(r"\s+", "", block.text)
    return block.kind == "p" and bool(_NOT_APPLICABLE.match(bare)) and not _TICKED_NO.search(bare)


_SHUT = re.compile(r"(?:独立)?(?:核数师|审计师|审阅)报告|(?:技术)?词汇表?|释义")
_ANNOUNCEMENT = re.compile(r"业绩公[告布]$")  # 「……全年业绩公告」紧跟着「建议派发末期股息」，都是标题
RANK = {"chapter": 0, "cn": 1, "(cn)": 2, "n": 3, "n.n": 4, "(n)": 5, "n)": 6, "(a)": 7}
_SIGNATURE = re.compile(
    r"^(?:董事会|董事[会局]主席|董事长|行长|总裁|(?:财务|会计).{0,6}负责人|董事会秘书|公司秘书)$"
    r"|公司$|Inc\.?$|Limited$|Ltd\.?$|股份代号")


def leads(above: str, below: str) -> bool:
    """紧挨着的两个标题，上面那个是不是管着下面那个：「三、分部情况」「零售金融业务」是；「27. 商誉」「37. 预收款项」是
    平级的两条，27 下面的字没留下。"""
    a, _number, title = style_of(above)
    b = style_of(below)[0]
    if a in ("n", "n.n") and b == "n.n":  # 「3.2 利润表分析」「3.2.1 财务业绩摘要」；「4、其他情况」不管「2.2.8 股份」
        upper, lower = (re.match(r"[\d.]+", text)[0].rstrip(".") for text in (above, below))
        return lower.startswith(upper + ".")
    if "plain" not in (a, b):
        return RANK[a] < RANK[b]
    if a == "plain" and b in ("chapter", "cn"):
        return _big(title)
    return not _SIGNATURE.search(title)


def _printed_over(above: Block, below: Block) -> bool:
    """紧挨着的两个标题，上面那个印得更大，或者一样大、下面那个是斜体：「2026年上半年行业分析」「一、家电行业」。"""
    a, b = above.look, below.look
    if a is None or b is None or style_of(above.text)[0] != "plain" or _SIGNATURE.search(above.text):
        return False
    return a.bold >= b.bold and (a.em > 1.035 * b.em or a.em > b.em / 1.035 and b.slant and not a.slant)


def title_only(title: str) -> str:
    """去掉空格和末尾的「（续）」。"""
    return re.sub(f"{_CONTINUED}$", "", re.sub(r"\s", "", title))


def _same(a: str, b: str) -> bool:
    return title_only(a) == title_only(b)


def _big(title: str) -> bool:
    return bool(_BIG_IN.search(title) or _BIG_OUT.search(title))


def _chapter_state(title: str, market: str, whole: bool) -> str:
    if market == "hk" or whole:
        return _own_state(title, market, noted=False) or KEEP
    return KEEP if _BIG_IN.search(title) and not _BIG_OUT.search(title) else DROP


def _close_for_plain(stack: list[_Open], later, level: int) -> None:
    """没有编号的标题挂在谁下面：正在里面的那一条编号后面还有下一条（「2. 收益」之后还有「3.」，或者下一页又印一遍
    「2. 收益（续）」），它就是这一条里的小标题；没有下一条了，编号的那一串已经结束，它是新的一节。
    会计政策单成一节的（「重要会计政策信息」），比它小的标题都在它里面。"""
    while stack:
        item = stack[-1]
        if item.style != "plain":
            for _i, style, number, title in later:
                if style == item.style:
                    if number == item.number + 1 or number == item.number and _same(title, item.title):
                        return
                    break
                if style == "chapter":
                    break
        elif item.level < level and "会计政策" in item.title:
            return
        stack.pop()


# ---------------------------------------------------------------- 财务报表附注的写法

# 附注一条一条的标题有的没加粗，和正文一样大：「(9) 存货」「41、销售费用」。都是会计科目，认名字。
_NOTE_ITEM = re.compile(
    r"货币资金|(?:交易性|衍生|其他非流动)金融(?:资产|负债)(?:和衍生金融负债)?|[应预][收付](?:票据|账款|款项|款项融资|利息|股利|债券|职工薪酬)"
    r"|其他应[收付]款|应交税费|存货|合同(?:资产|负债)|(?:一年内到期的|其他)?(?:非)?流动(?:资产|负债)|其他流动(?:资产|负债)|(?:其他)?债权投资"
    r"|长期(?:应[收付]款|股权投资|待摊费用|借款|应付职工薪酬)|其他权益工具(?:投资)?|投资性房地产|固定资产|在建工程|使用权资产|无形资产|开发支出|商誉"
    r"|递延所得税(?:资产|负债)(?:[/、和及]递延所得税负债)?|短期借款|租赁负债|预计负债|递延收益|股本|实收资本|库存股|(?:资本|盈余)公积|专项储备"
    r"|其他综合收益|一般风险准备|未分配利润|营业(?:总)?收入(?:[和及、与/]营业(?:总)?成本)?|利息收入(?:和利息支出)?|税金及附加"
    r"|(?:销售|管理|研发|财务)费用|其他收益|投资收益|公允价值变动(?:收益|损益|损失)|(?:信用|资产)减值损失|资产处置(?:收益|损益|损失)"
    r"|营业外(?:收入|支出)|所得税费用|(?:基本)?每股收益|现金流量表(?:补充资料|项目(?:附注|注释)?)|外币货币性项目|费用按性质分类|分部(?:信息|报告)")
_NOTE_LEVEL = {"cn": 3, "(cn)": 4, "n": 4, "n)": 5, "(n)": 5}
# 「公司简介和主要财务指标」一节里几张要紧的表的名字，也有没加粗的
_KEY_TITLE = re.compile(
    r"(?:公司)?(?:近[二三两23]年的?)?(?:主要的?会计数据(?:[和及与]财务指标)?|主要财务(?:指标|数据))"
    r"|(?:20\d\d年)?分季度的?主要财务(?:数据|指标)|非经常性损益的?项目(?:[和及]金额)?|采用公允价值计量的项目")
_TOP_LINES = 6

# 整份、整节只在开头或者每页页眉说一次的单位：「（除特别注明外，金额单位为人民币千元）」「财务附注中报表的单位为：元」。
_SAID_ONCE = re.compile(
    r"(?:(?:除|如无|若无|未经).{0,14}?(?:注明|说明|指明|标明|指出|数据).{0,40}?|报表(?:及附注)?的单位为[:：]\s*)"
    r"((?:人民币|港币)?(?:百万|千|万|亿)?(?:元|美元|港元)(?:人民币)?)(?=为?单位|列示|列报|表示|呈列|计|[)）。，,]|\s*$)")
_MONEY = re.compile(r"元|港币|美元|人民币|RMB|USD|HK\$|US\$")
# 前面挨着数字的是一笔钱（行名里的「人民币20亿元」），没有说这张表的单位。
_SCALE = re.compile(r"(?<!\d)(?<!\d )[百千万亿](?:元|美元|港元|计)|百万(?=[，,）)\s]|$)|单位[:：]")
# 这两种行跟着后面那张表，每页都有也不是页眉。
_TABLE_LINE = re.compile(r"[（(]?(?:金额|货币)?单位[:：]|币种[:：]|[□☐√☑✓✔]")
# 单位前面的日期：「2026年6月30日 人民币千元」「2026年1-6月 人民币千元」「2025年度 人民币元」。
_OF_PERIOD = r"(?:(?:截至)?\d{4}年(?:度|[\d年月日至止个期间一二三四五六七八九十–—-]{1,24})\s*)"
_COUNTED = re.compile(r"[（(](?:人|股|辆|台|家|吨|件|个|名)[)）]|人数|股数|股份数|数目|数量|产量|销量|库存量")
# 数后面自己写着「元」的（「5,000,000美元」）不用另说单位。
_AN_AMOUNT = re.compile(r"\d{1,3}(?:,\d{3})++(?!\d|\s?(?:元|美元|港元|人民币元))")
_CURRENCY = re.compile(r"人民币|美元|港元|港币")
# 港股整节只说一次的：「（除另有说明外，所有金额均以人民币百万元为单位）」「表格金额以百万美元呈列（……除外）」。
_ALL_AMOUNTS = re.compile(
    r"(?:除[^。，（）()]{2,20}外，)?(?:所有|表内|表格|表中)的?金额均?[以按]"
    r"[^。，（）()]{0,8}(?:[百千]万?|亿)[^。，（）()]{0,10}(?:（[^。（）]*）)?")
# 单位写在表上面那句话的末尾：「下表载列了……明细（以千元计）：」「……列示如下（千元，每股数额除外）：」。
_UNIT_AT_END = re.compile(r"[（(]([^（）()]*(?<!\d)[百千万亿](?:元|美元|港元|计)[^（）()]*)[）)]\s?[:：]?$")
# 财务报表的附注到这里为止。
_NEXT_PART = re.compile(r"管理层(?:讨论|就|之)|业务回顾|财务回顾|企业管治|其他资料|主席报告")


def _once(text: str) -> str:
    match = _SAID_ONCE.search(text) if len(text) <= 400 else None
    if match is None:
        return ""
    return ("人民币" if match[1][0] in "百千万亿元" and "人民币" in text else "") + match[1]


def _says_unit(table: Table) -> bool:
    """这张表自己写了单位，或者列的是人数、股数。"""
    head, names, first = _words_of(table)
    return bool(_MONEY.search(f"{head} {names} {first}") or _COUNTED.search(f"{head} {names}"))


def _says_scale(table: Table) -> bool:
    """港股的列名常写着「人民币」「美元」，还要写明是千元还是百万元才算说清了。"""
    head, names, first = _words_of(table)
    return bool(_SCALE.search(f"{head} {names} {first}") or _COUNTED.search(f"{head} {names}"))


def _words_of(table: Table) -> tuple[str, str, str]:
    head = " ".join(cell for row in table.rows[: max(table.header_rows, 1)] for cell in row)
    names = " ".join(row[0] for row in table.rows if row)
    return head, names, " ".join(cell for row in table.rows[:3] for cell in row[1:])


def _has_amounts(table: Table) -> bool:
    """有没有要说单位的金额：有带千分位的数；数都不到一千的，看列名写没写币种（「人民币 50」其实是 50 百万元）。"""
    return any(_AN_AMOUNT.search(cell) for row in table.rows for cell in row[1:]) or bool(
        _CURRENCY.search(" ".join(cell for row in table.rows[:table.header_rows] for cell in row[1:])))


def with_page_units(blocks: list[Block], units: dict[int, str], market: str) -> list[Block]:
    """报表每一页的页首重印着「（以百万计，每股数据除外）」，跟着页眉一起去掉了（Filing.units）：
    写回这一页的表前面。表上自己写了千元、百万元的，数人数、门店的，不写。"""
    out: list[Block] = []
    for block in blocks:
        said = plain(units.get(block.page, "")).strip() if block.kind == "t" else ""
        if said and _has_amounts(block.table) and not (
                _says_unit(block.table) if market == "cn" else _says_scale(block.table)):
            above = out[-1].text.strip() if out and out[-1].kind != "t" else ""
            if not _is_unit(above):
                out.append(Block("p", block.page, said))
        out.append(block)
    return out


def _running_lines(blocks: list[Block]) -> set[int]:
    """附注每一页最上面都印着的几行：公司名、「财务报表附注」、「截至……止六个月期间」、单位、大节的名字。返回它们在第几块。"""
    tops: dict[int, list[int]] = {}
    for index, block in enumerate(blocks):
        tops.setdefault(block.page, []).append(index)
    pages: dict[str, int] = {}
    lines: dict[int, str] = {}
    for found in tops.values():
        for index in found[:_TOP_LINES]:
            block = blocks[index]
            if block.kind == "t" or len(block.text) > 45 or _TABLE_LINE.match(block.text.strip()):
                break
            lines[index] = re.sub(r"\d+", "#", title_only(block.text))
        for key in {lines[index] for index in found[:_TOP_LINES] if index in lines}:
            pages[key] = pages.get(key, 0) + 1
    need = max(8, 0.04 * len(tops))
    out: set[int] = set()
    for found in tops.values():
        for index in found[:_TOP_LINES]:
            if index not in lines or pages[lines[index]] < need:
                break
            out.add(index)
    return out


# 附注头一页的「财务报表附注」：下面那行「（金额单位：人民币百万元）」管着整个附注。
_NOTES_BEGIN = re.compile(r"(?:合并)?(?:财务)?报表(?:附注|注释)")
# 每页页首都印着的节名，头一次的留着，choose 靠它知道讲到哪一节：「重要会计政策信息」下面是「(A) 遵例声明」。
_RUNNING_SECTION = re.compile(r"附注|注释|会计政策|^(?:董事会|企业管治|管理层)")


def notes_ready(blocks: list[Block], market: str) -> list[Block]:
    """挑章节之前先收拾附注：每页重印的几行去掉，没加粗的标题认出来，整节只说一次的单位写到每张没写单位的表前面。"""
    running = _running_lines(blocks)
    says = _says_unit if market == "cn" else _says_scale
    printed: set[str] = set()
    out: list[Block] = []
    unit = ""    # 整节只说一次的
    direct = ""  # 这个标题下面，上一张表头顶写着的
    under = 0    # 单位下面隔着标题才是表的，那个标题的级别
    for index, block in enumerate(blocks):
        if block.kind == "t":
            above = out[-1].text.strip() if out and out[-1].kind != "t" else ""
            if _is_unit(above):
                direct = above
            elif _has_amounts(block.table) and not says(block.table):
                at_end = _UNIT_AT_END.search(above)
                if said := f"（{at_end[1]}）" if at_end else direct or unit:
                    out.append(Block("p", block.page, said))
            out.append(block)
            continue
        text = block.text.strip()
        style, _number, title = style_of(text)
        on_table = index + 1 < len(blocks) and blocks[index + 1].kind == "t"
        if block.kind == "h":
            # 「单位：千元」写在「资产负债表」「利润表」几个小标题前面的，这几张表都归它管
            if market == "cn" and style == "plain" and out and _is_unit(out[-1].text.strip()):
                under = block.level
            elif not (style == "plain" and block.level == under):
                direct, under = "", 0
        elif market == "cn" and not on_table and _tells_unit(block) and not _once(text):
            direct = text  # 和表中间隔着一句「注：……」
            if index and _NOTES_BEGIN.fullmatch(title_only(blocks[index - 1].text)):
                unit = _short_unit(text)
        if style == "chapter":
            unit = ""
        elif market == "cn" and len(text) <= 400 and (said := _once(text)):
            unit = f"金额单位：{said}"
        elif market == "hk" and block.kind == "h" and _NEXT_PART.search(text):
            unit = ""
        elif market == "hk" and len(text) <= 400 and not on_table and (said := _ALL_AMOUNTS.search(text)):
            unit = f"（{said.group()}）"
        name = title_only(title)
        section = style == "cn" and len(name) <= 24 and re.match(_NOTE_SECTION, name)
        if market == "hk" and on_table and _UNIT_HEAD.match(text):
            pass  # 每页都印着的单位，挨着表的留下
        elif index in running and style == "plain":  # 带编号的留着，choose 会认出「（续）」
            first = name not in printed and _RUNNING_SECTION.search(name)
            printed.add(name)
            if not first:
                continue
        if market == "cn" and block.kind == "p" and len(text) <= 40 and (
                section or style in _NOTE_LEVEL and _NOTE_ITEM.fullmatch(name)
                or _KEY_TITLE.fullmatch(name) and any(b.kind == "t" for b in blocks[index + 1:index + 4])):
            block = replace(block, kind="h", level=_NOTE_LEVEL.get(style, 4))
        out.append(block)
    return out


# ---------------------------------------------------------------- 收拾

_NOT_APPLICABLE = re.compile(r"^(?:[□☐√☑✓✔]\s*(?:适用|不适用|是|否)\s*)+$")
_ANSWER = re.compile(r"[□☐√☑✓✔]\s*(?:适用|是)\s*[□☐√☑✓✔]\s*(?:不适用|否)\s*$")
_TICKED_NO = re.compile(r"[√☑✓✔](?:不适用|否)")
_QUESTION_LINE = re.compile(r"[^。]{1,90}$")
_SEE_ELSEWHERE = re.compile(r"(?:具体|详情)?(?:内容|情况)?(?:请)?(?:详见|参见|参阅|请见)[^。；]{0,60}[。.]?$")
_EMPTY = re.compile(r"^(?:不适用|无|/|-|—)[。.]?$")
_HOW_MANY = re.compile(r"数[目量]$")  # 「库存股份数目」底下写着「无」：说的是没有库存股
# 「单位：元」「2026年6月30日 人民币千元」「人民币百万元，百分比除外」
_UNIT = re.compile(
    r"^[（(]?\s*(?:(?!.*[。；;])\S.{1,40}?\s+(?=单位[:：]))?(?:(?:金额|货币)?单位[:：]\s*\S.*"
    rf"|{_OF_PERIOD}?(?:除.{{2,20}}外[,，])?(?:金额)?(?:单位)?(?:均)?(?:以|为)?人民币(?:百万|千|亿|万)?元"
    r"(?:列示)?(?:[,，][^。,，]{2,16}除外)?|币种[:：].*)[)）]?$")
# 封面和落款：句子里碰巧带着这几个字的不算（「于泰国注册成立的集团实体须就……」「于本公告日期，本集团并无重大投资计划」）
_COVER = re.compile(
    r"对本公[告布].{0,6}内容.{0,4}概不负责|^本公[告布].{0,60}前瞻性(?:陈述|声明)|证券诉讼改革法"
    r"|^[（(]?于[^，。；：]{2,40}注册成立[^，。；：]{0,24}[)）]?$|^[（(]?股份代号|^[（(]以不同投票权控制|^承董事会命"
    r"|^香港[,，]\s*\d{4}年|^\*\s*仅供识别|^本公告(?:的|之)?中英文|^公司代码[:：]|^公司简称[:：]|^证券代码"
    r"|^编制单位[:：]\s*\S+$")
# 落款的董事名单：「于本公告日期，本公司董事为执行董事王小明先生、……」
_WHO_SITS = re.compile(
    r"^于?本公告(?:日期|之日)|^(?:[^，。；]{0,20}[，,])?[^，。；]{0,16}董事会(?:成员)?(?:包括|由).{0,30}执行董事")
_A_PERSON = re.compile(r"先生|女士|小姐|博士|教授")


_SHARE_CLASS = re.compile(r"(?:根据|透过|通过)不同投票权架构|单一类别的?股份|持有人(?:则)?每股可投")
# 第一页上的短行，公司名、日期、落款不要；一句话、带着数的、「• 移动客户数为10.09亿户」这样的要点、勾着的、
# 问审没审的留下
_SAYS_SOMETHING = re.compile(r"[。；;：:！!]$|[%％元□☐√☑✓✔]|^[•‧·●▪■◆–—-]\s*\S|^\d{1,2}\s*[.、．]\s*\D|是否|摘要$")
_FIRST_PART = re.compile(r"[一二三]\s*、|[（(][一二三][）)]")  # 「一、主要财务数据」往后是正文
# 里面可以再套一层括号：「（以百万计，每股股份（或美国存托股）资料除外，未经审计）」。
_UNIT_HEAD = re.compile(
    r"^[（(](?=.*(?:(?<!\d)[千万亿]港?元|千计|百万计|美元))(?:[^（）()]|[（(][^（）()]*+[)）])*+[)）]$"
    r"|^[（(].*金额以.*[)）]$")
_BY_THE_BOARD = re.compile(r"公司董事会$")  # 末尾的落款，加粗印的


# 翻了页又印一遍的小标题：「(b) 分部报告（续）」「(2) 按坏账准备计提方法分类披露 - 续」
_AGAIN = re.compile(r"(.{2,50}?)\s*+(?:[（(]\s?[续續]\s?[）)]|[-–—－]\s?[续續])[：:]?")


def tidy(blocks: list[Block]) -> list[Block]:
    """去掉「□适用 √不适用」、空标题、封面和落款；表前面那行「单位：元」写进表头。"""
    out: list[Block] = []
    names: set[str] = set()  # 前面写过的短行
    for block in blocks:
        if again := block.kind == "p" and _AGAIN.fullmatch(block.text.strip()):
            if re.sub(r"[\s：:]", "", again[1]) in names:
                continue
        if block.kind != "t" and len(block.text) <= 60:
            names.add(re.sub(r"[\s：:]", "", block.text))
        if block.kind == "h" and (_UNIT_HEAD.match(block.text.strip()) or _BY_THE_BOARD.search(block.text)):
            block = Block("p", block.page, block.text, last_page=block.last_page, at=block.at)
        if block.text.strip() == "股份代号" and block.page > 3:  # 封面以外的，是投资者信息里的一项
            out.append(block)
            continue
        if block.kind == "h" and _COVER.search(block.text):
            continue
        if block.kind == "p":
            text = block.text.strip()
            if ticked := _NOT_APPLICABLE.match(re.sub(r"\s+", "", text)):
                asked = out[-1] if out and out[-1].kind == "p" else None
                if asked and _TICKED_NO.search(ticked.group()) and _QUESTION_LINE.match(asked.text):
                    out.pop()  # 「……发生重大变动的详细说明 □适用 √不适用」：问的那一句也不要
                continue
            if ticked := _ANSWER.search(text):  # 问的那句和勾选印在同一行
                text = text[:ticked.start()].rstrip()
                if not text or _TICKED_NO.search(re.sub(r"\s+", "", ticked.group())) and _QUESTION_LINE.match(text):
                    continue
                block = replace(block, text=text)
            if _COVER.search(text) or _WHO_SITS.match(text) and _A_PERSON.search(text) or (
                    _SEE_ELSEWHERE.match(text)) or _EMPTY.match(text) and not (
                    out and out[-1].kind == "p" and _HOW_MANY.search(out[-1].text)):
                continue
            if block.page == 1 and (_SHARE_CLASS.search(text) or len(text) <= 40 and not (
                    _SAYS_SOMETHING.search(text) or any(b.kind == "h" and _FIRST_PART.match(b.text) for b in out))):
                continue  # 封面上折成几行的公司名、标题；同股不同权的提示
        elif block.kind == "t":
            if not any(any(row) for row in block.table.rows):
                continue
            unit = ""
            if out and _tells_unit(out[-1]):
                unit = _short_unit(out.pop().text)
            elif len(out) > 1 and out[-1].kind != "t" and _tells_unit(out[-2]) and _SMALL_NAME.fullmatch(out[-1].text):
                said = _short_unit(out[-2].text)  # 「单位：元」和表中间隔着「分行业情况」，那一行留着
                unit = "" if said in (block.table.rows[0][0] or "") else said  # 走第二遍时已经写上了
            block = Block("t", block.page, table=_captioned(block.table, unit), last_page=block.last_page, at=block.at)
        out.append(block)
    # 下面没有内容的标题：后面紧跟着同级或更高级的标题，或者已经到头。原件上就紧跟着小标题的大标题（leads）留着。
    kept: list[Block] = []
    for index, block in enumerate(out):
        if block.kind == "h":
            following = out[index + 1] if index + 1 < len(out) else None
            if following is None or following.kind == "h" and following.level <= block.level and (
                    following.text != block.leads):
                continue
        kept.append(block)
    return kept if len(kept) == len(out) else tidy(kept)


# 印在表上面的表名
_SMALL_NAME = re.compile(r"\s*(?:分.{1,6}情况|(?:合并)?(?:资产负债表|利润表|现金流量表)(?:项目)?)\s*")


def _tells_unit(block: Block) -> bool:
    return block.kind == "p" and len(block.text) <= 60 and _is_unit(block.text.strip())


def _is_unit(text: str) -> bool:
    return bool(_UNIT.match(text) or _UNIT_HEAD.match(text))


def _short_unit(text: str) -> str:
    """「单位：万元 币种：人民币」写成「人民币万元」，和港股公告的写法一样。"""
    text = re.sub(r"\s+", " ", re.sub(r"^[（(]|[)）]$", "", text.strip())).strip()
    text = re.sub(rf"^编制单位[:：].*?(?=\s单位[:：])|^{_OF_PERIOD}(?=人民币)", "", text).strip()
    both = re.fullmatch(r"(?:金额)?单位[:：]\s*([^\s,，]+)[\s,，]*币种[:：]\s*(\S+?)(?:\s*审计类型[:：]\S+)?", text)
    return f"{both[2]}{both[1]}" if both else text


_NOTE_CELL = re.compile(r"附注[一二三四五六七八九十]{0,3}(?:编号|号)?|注释")
_ONE_UNIT = re.compile(r"[（(]?(?:人民币)?(?:百万|千万|千|万|亿)?(?:元|美元|港元)(?:人民币)?[)）]?")
_UNIT_WORD = re.compile(r"^[（(]|元|百万|千计|万计|^人民币$|^未经审[核计]$|^经审[核计]$")
# 「同比变动 (%)」这样的列没有期间和单位，提取各列共有的词时不算它。
_CHANGE_CELL = re.compile(r"变动|增减|变化|同比|环比|[%％]")


def _shared(heads: list[list[str]]) -> tuple[int, int]:
    """各列表头开头几个词、结尾几个词是一样的：(开头几个, 结尾几个)。

    年份留在列里：单看「存货：2025年 5,472,839」这一行也要知道是哪一年的。结尾只收单位和审没审。
    """
    def same(position: int) -> bool:
        return len({head[position] for head in heads}) == 1

    shortest = min(len(head) for head in heads)
    lead = 0
    while lead + 1 < shortest and same(lead) and not re.search(r"\d{4}年|^截至$", heads[0][lead]):
        lead += 1
    trail = 0
    while lead + trail + 1 < shortest and same(-1 - trail) and _UNIT_WORD.search(heads[0][-1 - trail]):
        trail += 1
    return lead, trail


# 列名里说单位的一截：「（以百万计，百分比除外）」「（人民币千元， 股份及每股数据除外）」「所有金额以千计）」。
_UNIT_IN_NAME = re.compile(
    r"[（(][^（）()]*(?:[百千万亿](?:元|美元|港元|计)|单位[:：])[^（）()]*[)）]|^所有金额均?以[^（）()]{1,8}计[)）]")
# 只讲期间和币种的列名，去掉这些就空了。
_WHEN_AND_CURRENCY = re.compile(
    r"\d{4}年?|第[一二三四]季度|\d{1,2}月(?:\d{1,2}日)?|截至|(?:以下|下列)日期|[一二三六九十\d]{1,2}个?月|年度|期间|止|于"
    r"|人民币|美元|港元|未?经审[核计]|注\d|[（）()，,、\s⁰¹²³⁴-⁹⁽⁾]")


def _table_unit(cells: list[str]) -> tuple[str, list[str]]:
    """单位说的是整张表，却居中印在列名底下，落进了当中那一列：取出来，列名里不留。返回（单位, 各列的列名）。

    每一列都写着、说了「除……外」「所有金额」，或者各列只有期间和币种不同，才算说整张表。「股数（以千计）｜行使价」不算。
    """
    places = [i for i, cell in enumerate(cells) if _UNIT_IN_NAME.search(cell)]
    said = {re.sub(r"\s", "", _UNIT_IN_NAME.search(cells[i]).group()) for i in places}
    if len(said) != 1:
        return "", cells
    text = said.pop()
    rest = [_UNIT_IN_NAME.sub(" ", cell) for cell in cells]
    figures = [i for i, cell in enumerate(cells) if i and cell and not _CHANGE_CELL.search(rest[i])
               and not _NOTE_CELL.fullmatch(re.sub(r"\s", "", cell))]
    if not (places[0] == 0 or set(figures) <= set(places) or re.search(r"除.*外|所有金额", text)
            or all(not _WHEN_AND_CURRENCY.sub("", rest[i]) for i in figures)):
        return "", cells
    return re.sub(r"^[（(]|[)）]$", "", text), [" ".join(cell.split()) for cell in rest]


def _captioned(table: Table, unit: str) -> Table:
    """单位写进表头第一格；每一列都重复的「未经审核 截至下列日期止三个月 …… 人民币百万元」也提到那里，只写一遍。"""
    if not table.rows:
        return table
    rows = [list(r) for r in table.rows]
    if not table.header_rows:
        if not unit:
            return table
        rows.insert(0, [unit] + [""] * (len(rows[0]) - 1))
    else:
        inside, rows[0] = _table_unit(rows[0])
        said = [word for word in (unit, inside) if word]
        heads = [re.sub(r"(\d{4}年)\s+(?=\d{1,2}月)", r"\1", cell).split() for cell in rows[0]]
        columns = [i for i, head in enumerate(heads) if i and head and not _NOTE_CELL.fullmatch("".join(head))]
        dated = [i for i in columns if not _CHANGE_CELL.search(rows[0][i])]
        for picked in (columns, dated):
            if len(picked) < 2:
                continue
            lead, trail = _shared([heads[i] for i in picked])
            if not lead and not trail:
                continue
            first = heads[picked[0]]
            before, after = first[:lead], first[len(first) - trail:]
            if before and heads[0][:lead] == before:
                heads[0] = heads[0][lead:]  # 横跨整张表的那行大字，第一格里也有
                rows[0][0] = " ".join(heads[0])
            said = [re.sub(r"^[（(]([^（）()]*)[)）]$", r"\1", word) for word in before + after] + said
            for i in columns:
                head = heads[i]
                if before and len(head) > lead and head[:lead] == before:
                    head = head[lead:]
                if after and len(head) > trail and head[-trail:] == after:
                    head = head[:-trail]
                heads[i] = head
            break
        # 「2026年6月30日 人民币千元 （未经审核）」「2025年12月31日 人民币千元 （经审核）」：单位夹在中间，也只写一遍。
        units = [[word for word in heads[i] if _ONE_UNIT.fullmatch(word)] for i in dated]
        if len(dated) >= 2 and units[0] and units.count(units[0]) == len(units) and all(
                len(heads[i]) > len(units[0]) for i in dated):
            said += [re.sub(r"^[（(]|[)）]$", "", word) for word in units[0]]
            for i in dated:
                heads[i] = [word for word in heads[i] if word not in units[0]]
        for i in columns:
            rows[0][i] = " ".join(heads[i])
        if said:
            caption = "，".join(dict.fromkeys(said))
            rows[0][0] = f"{rows[0][0]}（{caption}）"
    return Table(rows, table.y0, table.y1, table.page, 1, table.edges, table.ruled, table.last_page)


# ---------------------------------------------------------------- 写成文章


# 深交所格式里的问句，答案常常就写在后面：「公司是否需要遵守特殊行业的披露要求 否」「重大变动的金额和原因：无」。
_QUESTION = re.compile(r"^公司是否需?要?遵守|[□☐√☑✓✔]\s*(?:适用|不适用|是|否)|[：:]\s*(?:[无無]|不[适適]用)$")


# 单位那一行印成两行的头一行：「（除股份、每股数据及美国存托股份数据外，」，下面是「所有金额以千计）」。
_OPEN_UNIT = re.compile(r"[（(][^）)]{1,60}$")


def in_plain_chinese(filing: Filing) -> list[Block]:
    """每一块的字换成简体、日期换成阿拉伯数字。没编号、带逗号的长句子不当标题（封面上加粗的公司说明），问句也不当。"""
    out = []
    sizes: Counter = Counter()
    for block in filing.blocks:
        if block.kind == "p" and block.look:
            sizes[block.look.em] += len(block.text)
    body = sizes.most_common(1)[0][0] if sizes else 0
    for index, block in enumerate(filing.blocks):
        if block.kind == "h" and style_of(block.text)[0] == "plain" and (
                len(block.text) > 14 and re.search(r"[，,]", block.text) or _QUESTION.search(block.text)) and not (
                # 「坚持扩大「多品牌强营运」的战略优势，追求高质量增长」：放大了印的一条，前面隔着封面
                body and block.page > 3 and block.look and block.look.em >= 1.4 * body and len(block.text) <= 40):
            block = replace(block, kind="p", level=0)
        if block.kind == "p" and len(block.text) <= 40:
            name = re.sub(r"\s+", "", plain(block.text))
            if _STATEMENTS.match(name) or _EQUITY.fullmatch(name) and any(
                    b.kind == "t" for b in filing.blocks[index + 1:index + 4]):
                block = replace(block, kind="h", level=3)  # 没加粗的报表名
        if block.kind == "t":
            rows = [[plain(cell) for cell in row] for row in block.table.rows]
            out.append(replace(block, table=replace(block.table, rows=rows)))
            continue
        text = plain(block.text)
        above = out[-1] if out and out[-1].kind != "t" and out[-1].page == block.page else None
        if above and _OPEN_UNIT.match(above.text) and _UNIT_HEAD.match(above.text + text):
            out[-1] = replace(above, kind="p", level=0, text=above.text + text)
        else:
            out.append(replace(block, text=text))
    return out


def page_mark(page: int, link: str) -> str:
    return f"[〔第 {page} 页〕]({link})" if link else f"〔第 {page} 页〕"


def article_md(blocks: list[Block], url: str = "", links: dict[int, str] | None = None) -> str:
    """每翻一页写一行页码，点开是官方原件的那一页。links 是网页原件每页各自的链接，PDF 都是「#page=几」。"""
    def mark(page: int) -> str:
        return page_mark(page, links.get(page, url) if links is not None else url and f"{url}#page={page}")

    parts: list[str] = []
    page = 0
    for block in blocks:
        if block.kind == "h":
            parts.append("#" * min(max(2, block.level), 6) + " " + re.sub(r"\s+", " ", block.text).strip())
            if block.page != page:
                page = block.page
                parts.append(mark(page))
            continue
        if block.page != page:
            page = block.page
            parts.append(mark(page))
        parts.append(table_md(block.table) if block.kind == "t" else _paragraph(block.text))
    return "\n\n".join(p for p in parts if p) + "\n"


def _paragraph(text: str) -> str:
    """段落写成一行，开头的井号、竖线换成全角：注脚「# 代表……」不是标题。"""
    text = re.sub(r"\s+", " ", text).strip()
    return {"#": "＃", "|": "｜"}.get(text[:1], text[:1]) + text[1:]
