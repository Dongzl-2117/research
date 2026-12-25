"""港股招股书 → 讲生意的几章。

业绩公告只讲这一期卖了多少、赚了多少，公司怎么赚钱、对手是谁、行业多大，写在招股书的「行业概览」「业务」里，
有的开头还有创始人写给投资者的信。一本五六百页，只留这几章；牌照、诉讼、物业、保险、雇员这些小节不要，
表和图一张也不要：多半是上市前三年的数和产品标价，现在的看财报。不调模型。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace

import pypdfium2 as pdfium

from researchlib.filings import NotWanted, pdf
from researchlib.filings.article import parse
from researchlib.filings.pdf import Block
from researchlib.filings.select import article_md, in_plain_chinese, tidy
from researchlib.filings.text import plain

# 留哪几章：页眉上印的章名（换成简体、去掉空格以后）。
LETTER, MARKET, BUSINESS = "致投资者的信", "行业概览", "业务"
_CHAPTERS = (
    (LETTER, re.compile(r".{0,24}公开信")),
    (MARKET, re.compile(r"行业概览|(?:我们的)?市场机会")),
    (BUSINESS, re.compile(r"(?:我们的)?业务")),
)
_FOLIO = re.compile(r"[-—–\s\divxlcIVXLC.]+")


@dataclass(frozen=True)
class Chapter:
    name: str
    first: int  # 从 1 数的页码
    last: int


def _header(document: pdfium.PdfDocument, index: int) -> str:
    """这一页最上面印的那一行：章名。页码那一行不算。"""
    page = document[index]
    width, height = page.get_size()
    words = page.get_textpage()
    try:
        lines = words.get_text_bounded(0, height * 0.82, width, height).splitlines()
    finally:
        words.close()
        page.close()
    said = (re.sub(r"\s+", "", line) for line in lines)
    return plain(next((line for line in said if line and not _FOLIO.fullmatch(line)), ""))


def chapters(source) -> list[Chapter]:
    """要留的几章各从第几页到第几页。照页眉认，书签有的缺、有的不写页码。没有「业务」那一章的不是招股书。"""
    document = pdfium.PdfDocument(source)
    try:
        headers = [_header(document, index) for index in range(len(document))]
    finally:
        document.close()
    found: list[Chapter] = []
    for name, wanted in _CHAPTERS:
        pages = [number for number, header in enumerate(headers, 1) if wanted.fullmatch(header)]
        if pages:
            last = pages[0]
            while last + 1 in pages:
                last += 1
            found.append(Chapter(name, pages[0], last))
    if not any(chapter.name == BUSINESS and chapter.last - chapter.first >= 9 for chapter in found):
        raise NotWanted("没找到「业务」一章")
    return sorted(found, key=lambda chapter: chapter.first)


# 「业务」里不讲生意的小节：标题是这样的，到下一个别的标题为止都不要。
_NOT_BUSINESS = re.compile(
    r"知识产权|商标|专利|域名|版权|^(?:我们的)?(?:雇员|员工|人员)|工会|社会保险|公积金|^保险|物业|^设施$|租赁协议|土地|产权"
    r"|诉讼|仲裁|合规|(?:法律|行政)(?:和|及)?(?:法律|行政)?程序|调查$|牌照|许可证|许可及|批文|事先批准|证书|资质|认证"
    r"|环保|环境保护|^环境|维护地球|职业健康|健康(?:、|与|及)安全|安全生产|社会(?:责任|信用)|公益|慈善|救灾|救援"
    r"|脱贫|扶贫|乡村|弱势|残障|支持儿童|关怀社会|创造就业|工作机会|可持续发展|管治|公司治理|内部控制|内部监控|内控"
    r"|风险管理|投资管理|反贿赂|反腐|反洗钱|制裁|出口管制|奖项|荣誉|认可$|(?:数据|资料)(?:安全|隐私|私隐|保护)|隐私|私隐"
    r"|网络安全|资讯科技|信息系统|信息技术|前五大|五大(?:客户|供应商)|关[连联](?:人士|方)|季节性|不竞争|豁免|外判|外包|分包"
    r"|过往交易|近期发展|审[核计]委员会|资料来源|数据来源|董事确认|^该调查"
    r"|(?:艾瑞|IDC|欧睿|弗若斯特|沙利文|灼识).{0,6}报告|编制的报告")
# 图上的字、表的列名被当成了小标题：「黑龙江：4」「占总收益」「l散」。去掉这一行，底下的照旧。
_DEBRIS = re.compile(
    r"\d|^占|百分比$|^人民币|复合增长率$|期限$|背景$|^说明$|^范例$|^按.{1,16}(?:划分|计算|计的?)|计算的?）?$|^每位"
    r"|（[^）]{0,8}(?:亿|万|千|美|人民币)元?[^）]{0,4}）?$")
_BULLET = re.compile(r"^[‧•·●■◆\s]+")
# 不收的段落：来源和脚注，引出表和图的那一句，图上几截字拼成的一行。
_ASIDE = re.compile(
    r"(?:资料|数据)?来源[：:]|附?注[：:]|\(\d+\)|[*†‡¹²³⁴⁵⁶⁷⁸⁹]|\d{1,2}\s+(?:根据|基于|指|包括|按)|(?:以)?下(?:表|图)")
# 行业概览开头那一段：资料从哪里摘来，没有理由认为有虚假，保荐人没有核实过。
_DISCLAIMER = re.compile(
    r"理由(?:相信|认为).{0,60}(?:虚假|误导|不实|失实)|(?:保荐人|经办人|管理人).{0,200}(?:核实|核证|声明)")
# 一段话的最后一句引出下面的图表，图表不收，这一句也不留。
_LEADS_TO_A_CHART = re.compile(r"(?<=。)(?:以)?下(?:表|图)[^。]{0,90}[：:]$")
_SENTENCE = re.compile(r"[。！？；：:!?;”」]$|[；，](?:以?及|[和或]|和╱或)$|.{25,}[）)]$")
_SCRAPS = re.compile(r"[（(][^）)]{1,6}[）)]|\d{4}年|[\s\-–—至]")


# 「我们的优势」「我们的战略」底下一条一个标题，印得和它们一样大，到下一个「我们的……」「业务」「产品」为止。
_ITEMS_UNDER = re.compile(r"(?:我们的?)?(?:(?:核心)?竞争|核心)?优势|(?:我们的?)?(?:核心|增长|发展|业务)?[战策]略")
_NOT_AN_ITEM = re.compile(
    r"我们的?[^，、]{1,8}|[^，、]{0,6}(?:业务|管理)模式"
    r"|(?:主要)?(?:概[览况述]|业务|产品|服务|技术|平台|品牌)(?:[及和与].{1,6})?")
_MOST_ITEMS = 12


def _is_title(text: str) -> bool:
    if _DEBRIS.search(text):
        return False
    return len(re.findall("[一-鿿]", text)) >= 2 or re.fullmatch(r"[A-Z][A-Za-z&'’. ]{4,30}", text) is not None


def _reads(text: str, small: bool = False) -> bool:
    """是一段话，不是图上、表上的字，也不是免责声明。

    small：印得比正文小。短的是图注，或者表里一格的末一行（上半截跟着表走了：「频游戏IP。」）；
    中间隔着空的是并排的几格。长的脚注留着，里面有为什么。
    """
    if _ASIDE.match(text) and len(text) <= 120 or len(_SCRAPS.sub("", text)) < 6 or _DISCLAIMER.search(text):
        return False
    if small and (len(text) <= 60 or "  " in text):
        return False
    return len(text) > 60 or bool(_SENTENCE.search(text)) and "。 " not in text


def prune(blocks: list[Block]) -> list[Block]:
    """只留讲生意的小节里成句的话。小节的标题是第三级，优势、战略底下一条条的是第四级。"""
    out: list[Block] = []
    dropping = False
    items = 0  # 优势、战略底下还可能有几条
    for block in blocks:
        text = _BULLET.sub("", block.text).strip()
        if block.kind == "h":
            if _is_title(text):
                if _ITEMS_UNDER.fullmatch(text):
                    items = _MOST_ITEMS + 1
                elif _NOT_AN_ITEM.fullmatch(text):
                    items = 0
                under = 0 < items <= _MOST_ITEMS
                items = max(0, items - 1)
                dropping = bool(_NOT_BUSINESS.search(text))
                if not dropping:
                    out.append(replace(block, text=text, level=3 + under))
            continue
        if not dropping and block.kind == "p" and _reads(text, block.small):
            out.append(replace(block, text=_LEADS_TO_A_CHART.sub("", block.text)))
    return out


def convert(source, url: str = "") -> tuple[str, int]:
    """一本招股书 → (正文, 总页数)。"""
    kept = chapters(source)
    blocks: list[Block] = []
    pages = 0
    for chapter in kept:
        filing = pdf.convert(source, pages=range(chapter.first, chapter.last + 1))
        pages = filing.pages
        found = tidy(prune(in_plain_chinese(filing)))
        if found:
            title = replace(found[0], kind="h", text=chapter.name, level=2, bold=True, table=None)
            blocks += [title, *found]
    return article_md(blocks, url), pages


# 「我们是中国领先的……」：公司自己说它是谁。
_WHO = re.compile(r"[^。]*?(?:我们|本公司|公司)?(?:已经?成为|是)[^。]{10,}。")


def lead(body_md: str) -> str:
    """「业务」一章开头几段里，公司说自己是做什么的那一句。没有就用头一句。"""
    parts = parse(body_md)
    start = next((at for at, part in enumerate(parts) if part.kind == "h" and part.text == BUSINESS), 0)
    said = [part.text for part in parts[start:] if part.kind == "p"][:8]
    found = next((match[0] for text in said if (match := _WHO.match(text))), "")
    return found or next(iter(said), "").partition("。")[0]
