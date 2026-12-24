"""港股年报里讲生意的几章：公司自己写的业务、竞争、战略、客户和供应商、风险。

港股的业绩公告有报表和管理层讨论，没有这几章，它们写在三四个月以后发的年报里。一份年报两三百页，多半是报表附注、法规、
协议控制、公司治理，每家都差不多，不收。大章看 PDF 自带的书签（港交所的印刷商每份都做），一章里面看小标题：讲生意的留，
认不出的跟着它前面那个大一点的走。整章讲业务的写成「业务介绍」，一条一句列着的风险写成「风险因素」，和美股年报一样
（sec_select），搜的时候按同一套认。业绩公告里已经一字不差写着的段落不再收（fresh）。

规则都写在标题上，和公司无关。只看字，不调模型。
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import replace
from typing import NamedTuple

import pypdfium2 as pdfium

from researchlib.filings import NotWanted, business, pdf
from researchlib.filings.article import make_chunks, parse
from researchlib.filings.pdf import Block, Filing
from researchlib.filings.select import Picked, article_md, in_plain_chinese, tidy
from researchlib.filings.subjects import EARNING
from researchlib.filings.text import plain

KEEP, SOME, RISKS, DROP = "keep", "some", "risks", "drop"

# ---------------------------------------------------------------- 大章，看书签

_CHAPTER_IN = re.compile(
    r"^(?:主席|董事长)(?:的话|报告书?|致辞)|致(?:全体|各位)?(?:股东|投资者)|行政总裁的?(?:回顾|报告)"
    r"|^业务(?:$|概览|回顾|介绍)|战略|使命|^(?:公司|企业)简介$|^有关本公司的资料$")
# 里面讲生意的只有几节。照美国年报（20-F）译过来的几家，一份二十项全装在「第一部分」里。
_CHAPTER_SOME = re.compile(r"管理层讨论|董事会报告|风险因素|第一部分|关键资料|20-F")
_AS_FILED_IN_US = re.compile(r"第一部分|关键资料|20-F")
# 这几章里只有公司列的主要风险。
_CHAPTER_RISKS = re.compile(r"企业管治|风险(?:管理|委员会)")

# ---------------------------------------------------------------- 一章里的小标题

_NUMBER = re.compile(
    r"^(?:第[一二三四五六七八九十\d]+[章节项][：:.]?|[(（][一二三四五六七八九十A-Za-z\d]{1,4}[)）]|[一二三四五六七八九十]{1,3}、"
    r"|[A-Z][.．、]|\d{1,2}(?:\.\d{1,2})*[.、．]?(?!\d|年))")
_AGAIN = re.compile(r"[(（]?续[)）(（]?$")
# 从这里起都在讲生意，直到下面 _CLOSES 那样的一节。
_OPENS = re.compile(
    r"^有关(?:本)?公司的资料$|^公司(?:概览|简介|概况)$|^我们的|^(?:本集团的?|本公司的?|公司|集团)?业务(?:概览|概况|回顾|介绍|描述|综述|概要|概述)"
    r"|^(?:报告期间?(?:的)?)?业务回顾|致(?:全体|各位)?(?:股东|投资者)|股东的?(?:信|函)"
    r"|^(?:联席|集团)?(?:董事会)?主席(?:的话|报告书?|致辞|致词|函件)|^董事(?:长|会主席)(?:的话|报告书?|致辞|致词)"
    r"|(?:行政总裁|首席执行官|总裁)的?(?:报告|致辞|致词|回顾|函)")
# 只管自己这一节。
_TELLS = re.compile(
    r"(?<!投资)(?<!收购)(?:战略(?!投资|委员)|策略)|愿景|使命$|价值观|(?<!于)竞争(?!业务)|商业模式|盈利模式|业务模式|^主要业务$"
    r"|行业(?:概览|回顾|环境|格局|趋势|发展)|^市场(?:环境|概览|回顾|格局|机遇)|季节性"
    r"|(?:客户|供[应货]商)(?:及|和|与|、)(?:主要)?(?:客户|供[应货]商)|^主要(?:客户|供[应货]商)|^客户$|^供[应货]商$"
    r"|^(?:未来|业务|前景)?展望|^前景|原材料|供应链")
_NOT_STRATEGY = re.compile(r"风险管理|网络安全|信息安全")
_ITEM = re.compile(r"\s*(?:第\d+项|[A-D][.．、])")
# 从头到尾讲业务的一章，和 20-F 里的那一项。
BUSINESS, EACH_RISK = "业务介绍", "风险因素"
_WHOLE_BUSINESS = re.compile(r"^(?:有关(?:本)?公司的资料|业务(?:概览|介绍)?)$")
_CLOSES = re.compile(
    r"法规|监管|规管|许可|牌照|批文|合约安排|合同安排|可变利益|VIE|架构|《|经营业绩|经营成果|营运业绩|(?:营运|经营)[及和与]财务"
    r"|财务(?:回顾|状况|摘要|概要|表现|资料|信息|报表|分析|业绩)|(?:资产|负债|权益|损益|收益|流量)表|流动(?:资金|性)"
    r"|资本(?:资源|开支|承担|结构)|经营分部|分部(?:资料|信息)|董事会报告|董事[、及和的]|董事名单|董事会(?!主席)|高级管理"
    r"|管理层(?!讨论)|秘书|监事|(?:一般|其他)(?:资料|信息)|管治|公司治理|环境、社会|环境政策|ESG|可持续|社会责任|核数师|审计|附注"
    r"|释义|词汇|公司资料|公司信息|目录|前瞻|环保|法例|规例|购股|股份奖励|股份激励|股权激励|受限制股份|关连|关联|股东周年|股东大会|股息|税|所得款项"
    r"|上市规则|守则|会计|准则|存托|证券|不同投票权|不竞争|竞争业务|历史|历程|里程碑|荣誉|奖项|获奖|大事|诉讼|仲裁|程序"
    r"|(?:收入|成本|业绩)$|费用|开支|收支|利润|溢利|盈利|亏损|现金|合规|遵守")
_SKIPS = re.compile(
    r"风险|知识产权|专利|商标|保险$|^保险|物业|厂房|设施$|雇员|员工|人才|人力资源|薪酬|法律|投资|收购|资产(?:质押|抵押)|外汇|汇率|利率"
    r"|通货膨胀|通胀|债务|借款|借贷|或有|内部控制|内部监控|反贪|反腐|举报|隐私|(?:数据|信息|网络)安全|职业健康|承诺|慈善|公益|捐款|捐赠"
    r"|^图\d|第[IVX]+部|杠杆|负债|股本|债券|第\d+项|组织|股份|股权|权益|公众持股|优先认购|期后事项|后事项|审核委员会|储备")

# ---------------------------------------------------------------- 风险

# 公司自己列的提要，一条一句，后面几十页是一条条的解释：有提要的只收提要。
_SUMMARY = re.compile(r"^风险因素(?:概要|概述|摘要|汇总)")
_RISK_LIST = re.compile(r"(?:主要|重大)风险|可能面对的风险")
# 业绩公告里讲风险的小节（安踏）。「信用风险」「外汇风险」是报表附注里讲金融工具的。
_RISK_CHAPTER = re.compile(
    r"^#{2,6} [^\n]*(?<!信用)(?<!流动性)(?<!市场)(?<!利率)(?<!汇率)(?<!外汇)(?<!价格)(?<!资本)(?<!财务)风险$", re.M)
_ANSWERS = re.compile(r"应对|措施|纾减")
# 哪一家都一样的几组：公司架构、美国存托股、在中国经营、气候。
_NOT_THE_BUSINESS = re.compile(
    r"架构|存托|股份|普通股|证券|中国|司法管辖|合约安排|气候|可持续|社会责任|ESG|风险(?:管理|监督)|监控|委员会")
_IN_THE_NOTES = re.compile(r"财务|市场风险|投资")
_NAMED_RISK = re.compile(
    r"(?:\d{1,2}|[（(]\d{1,2}[)）]|[一二三四五六七八九十]{1,3})[.、．)]?\s*[^，。；：\d][^，。；：]{1,24}风险")
_BULLET = re.compile(r"[•‧●■▪·]")
_FEW_RISKS = 5  # 一条一句列着的，少说也有这么多条
_FEW_TITLED = 3  # 一条一个标题的，少说也有这么多个
_SEE = re.compile(r"[。；，]?(?:更多详情|有关详细信息|有关(?:更多)?详情|详情)[，,]?请?(?:参阅|参见|见)[^\n]*$")
# 只说写在别处的一句：「本集团的业务回顾载于本年报「业务」一节。」
_ELSEWHERE = re.compile(
    r"载(?:列)?[于在]|(?:参阅|参见|参照|参考|见)(?:本|上市文件|综合|合并|附注|第)|构成[^。]{0,12}一部分|^[^，]{0,20}投资控股$")
# 每份年报都有的一句：董事、联系人在大客户、供应商里没有权益。
_NO_INTEREST = re.compile(r"(?=.*董事)(?=.*(?:联系人|股东)).*(?:客户|供[应货]商).*权益")

# ---------------------------------------------------------------- 整理

_HAN = re.compile(r"[一-鿿]")
_LATIN = re.compile(r"[A-Za-z]")
_LIKE_TEXT = 6  # 这样认出来的小标题算第几级：比字号大的都低
_ENDS = tuple("。！？；：!?;:.)）”」")  # 上一段话说完了，下面这一行才可能是标题
# 中英文并排的标题：「SHARE CAPITAL 股本」。
_IN_CAPITALS = re.compile(r"^[A-Z][A-Z’'&,/ -]{6,}(?=[一-鿿])|(?<=[一-鿿])[A-Z][A-Z’'&,/ -]{6,}$")
# 称呼、开场白、落款、职务、脚注，不是正文。
_NOT_TEXT = re.compile(
    r"(?:尊敬的)?(?:各位|全体)?(?:股东|投资者)[^。]{0,10}[：:]|本人(?:谨|欣然)[^。]{0,60}(?:年报|报告|业绩)。?"
    r"|承(?:董事会|本公司)命|[^，。；：]{0,24}(?:主席|董事长|总裁|首席执行官|CEO|执行董事)|[^，。]{2,16}(?:先生|女士)"
    r"|(?:[^。]{0,24}[，, ])?\d{4}年\d{1,2}月\d{1,2}日|[*＊¹²³⁴-⁹].{0,60}")
# 单独一行、不长、没有标点的是小标题：蔚来的年报，小标题和正文印得一样。
_A_TITLE = re.compile(r"(?![•‧●■–—\-*＊†¹²³\d]|[被或及的为在于])[^，。；：、;:,！？]{2,24}(?<![.）)])")
_A_LABEL = re.compile(r"[^，。；：！？;:!?]{1,24}")
_LABELS = 4  # 一连这么多行，是图上的字
_REPEATED = 4  # 几页都印着的是页眉
_BRIEF = 9  # 表里的一格，比这长的是一句话
_ONE_MORE = 120  # 一节里大半的话公告里都有，剩下的段落有这么长的才留
_COPIED = 25  # 比这短的段落不拿去和业绩公告比，一节里只剩这么短的几截，是图上的字、签名，不留


class _Now(NamedTuple):
    """正在里面的一节：留不留，标题是第几级。"""

    state: str
    level: int


def convert(source, url: str = "") -> tuple[str, int]:
    """一份年报 → (正文, 总页数)。"""
    filing = pdf.convert(source)
    body, picked = article(filing, chapters(source), url)
    if not picked.kept:
        lost = len(filing.garbled_pages) > filing.pages // 2
        raise NotWanted("字库没带对照表，字取不出来" if lost else "里面没有讲生意的章节")
    return body, filing.pages


def lead(body_md: str) -> str:
    """文章列表里那一句：公司说自己是做什么的，没有就用头一句够长的话。"""
    chunks = [{"heading": one.heading, "body": one.text} for one in make_chunks(parse(body_md), chapters=True)]
    if said := business.told(chunks, EARNING):
        return said.lines[0]
    first = next((part for part in body_md.split("\n\n") if _worth(part) and not part.startswith(("|", "#"))), "")
    return first.partition("。")[0]


def chapters(source) -> list[tuple[str, int]]:
    """PDF 自带的书签，头两级：[(章名, 第几页)]，照先后。指不到哪一页的不算。"""
    document = pdfium.PdfDocument(source)
    try:
        found = [(mark.get_title(), mark.get_dest()) for mark in document.get_toc(max_depth=2)]
        return [(title.strip(), dest.get_index() + 1) for title, dest in found if dest and dest.get_index() is not None]
    finally:
        document.close()


def article(filing: Filing, marks: Sequence[tuple[str, int]], url: str = "") -> tuple[str, Picked]:
    """整份年报 → 只有讲生意的几章的 Markdown。marks 见 chapters。"""
    blocks = _titled(_without_drawings(_in_chinese(in_plain_chinese(filing))))
    picked = Picked([], total=sum(len(block.text) for block in blocks))
    picked.blocks = tidy([
        block for name, part in _named(_chosen(blocks, marks)) for block in _leveled(name, part)])
    picked.kept = sum(len(block.text) for block in picked.blocks)
    return article_md(picked.blocks, url), picked


def fresh(body_md: str, said: str) -> str:
    """去掉业绩公告（said）里已经一字不差写着的段落和表；公告里有讲风险的一章，年报里的风险也不要。
    底下只剩几个碎字的标题不留。"""
    told = _bare_text(said)
    if len(_RISK_CHAPTER.findall(said)) >= _FEW_TITLED:
        body_md = "\n\n".join(part for part in re.split(r"\n(?=## )", body_md) if "风险" not in part.split("\n", 1)[0])
    kept: list[str] = []
    heads: list[str] = []  # 还没写出来的标题，写到它底下的话才写
    page = on = ""  # 读到哪一页，写出来的是哪一页
    for head, parts in _sections(body_md):
        heads = [one for one in heads if _rank(one) < _rank(head)] + ([head] if head else [])
        left = [part for part in parts if _is_page(part) or not _told(part, told)]
        whole, new = (sum(len(_bare_text(part)) for part in some if not _is_page(part)) for some in (parts, left))
        if new < 0.5 * whole:  # 大半已经有了：剩下的短句是改了几个字的那几条，和「以下为重点表现：」
            left = [part for part in left if _is_page(part) or len(_bare_text(part)) >= _ONE_MORE]
        if not any(_worth(part) for part in left):
            page = next((part for part in reversed(parts) if _is_page(part)), page)
            continue
        kept += heads
        heads = []
        for part in left:
            if _is_page(part):
                page = part
                continue
            kept += ([page] if page != on else []) + [part]
            on = page
    return "\n\n".join(kept) + "\n" if kept else ""


def _sections(body_md: str) -> list[tuple[str, list[str]]]:
    """[(标题, 它底下、下一个标题以前的各段)]。"""
    found: list[tuple[str, list[str]]] = [("", [])]
    for part in body_md.strip().split("\n\n"):
        if _rank(part):
            found.append((part, []))
        else:
            found[-1][1].append(part)
    return found


def _rank(part: str) -> int:
    """标题是第几级，别的是 0。"""
    return len(part) - len(part.lstrip("#")) if part.startswith("#") else 0


def _is_page(part: str) -> bool:
    return part.startswith(("〔第 ", "[〔第 "))


def _worth(part: str) -> bool:
    """够一句话的段落，或者有两行以上写着字的表。页脚、图上的刻度排成的表不算。"""
    if _is_page(part):
        return False
    return len(_worded(part)) > 1 if part.startswith("|") else len(_bare_text(part)) >= _COPIED


def _told(part: str, told: str) -> bool:
    if part.startswith("|"):
        rows = _worded(part)
        return len(rows) < 2 or sum(_bare_text(row) in told for row in rows) >= 0.8 * len(rows)
    return len(bare := _bare_text(part)) >= _COPIED and bare in told


def _worded(table: str) -> list[str]:
    """表里头一格写着字、后面也有东西的那几行。"""
    rows = [[cell.strip() for cell in line.strip("|").split("|")] for line in table.splitlines()]
    return ["".join(row) for row in rows if _HAN.search(row[0]) and any(row[1:])]


def _bare_text(text: str) -> str:
    return re.sub(r"[\s|‧•·●■（）()“”「」\"',，。;；:：－—–-]", "", text)


def _bare(title: str) -> str:
    """去掉编号、「（续）」的标题。"""
    title = _AGAIN.sub("", re.sub(r"\s+", "", title))
    return (_NUMBER.sub("", title) or title).strip("：:‧•o–-—")


def _in_chinese(blocks: list[Block]) -> list[Block]:
    """中英文并排印的年报（农夫山泉、泡泡玛特），英文那一半不要，两栏串成一段的也不要：中文整段另有一份。"""
    english = [_share_of_latin(block.text) for block in blocks if block.kind == "p"]
    both = sum(share > 0.9 for share in english) > 0.2 * len(english)
    most = 0.5 if both else 0.9

    def chinese(block: Block) -> bool:
        if block.kind == "h" and both and not _HAN.search(block.text):
            return False
        return len(_LATIN.findall(block.text)) <= 12 or _share_of_latin(_IN_CAPITALS.sub("", block.text)) <= most

    return [block for block in blocks if block.kind == "t" or chinese(block)]


def _without_drawings(blocks: list[Block]) -> list[Block]:
    """图上的字不要：一连好几行都只有几个字，没有标点。"""
    kept: list[Block] = []
    run: list[Block] = []
    for block in blocks:
        if block.kind == "p" and _A_LABEL.fullmatch(block.text.strip()):
            run.append(block)
            continue
        kept += run if len(run) < _LABELS else []
        kept.append(block)
        run = []
    return kept + (run if len(run) < _LABELS else [])


def _share_of_latin(text: str) -> float:
    latin, han = len(_LATIN.findall(text)), len(_HAN.findall(text))
    return latin / (latin + han) if latin + han else 0.0


def _titled(blocks: list[Block]) -> list[Block]:
    """印得和正文一样的小标题认出来；每页都印着的章名只留头一回。"""
    out = []
    for at, block in enumerate(blocks):
        text = block.text.strip()
        if block.kind != "t" and (chinese := _IN_CAPITALS.sub("", text).strip()) != text:
            block = replace(block, text=chinese, kind="h" if _A_TITLE.fullmatch(chinese) else block.kind)
        elif block.kind == "p" and _ITEM.match(text) and _A_TITLE.fullmatch(text):  # 「B. 业务概述」，不看前后
            block = replace(block, kind="h", level=_LIKE_TEXT)
        elif block.kind == "p" and _A_TITLE.fullmatch(text) and _HAN.search(text) and "  " not in text and (
                at + 1 < len(blocks) and blocks[at + 1].kind == "p") and not _NOT_TEXT.fullmatch(text) and not (
                out and out[-1].kind == "p" and out[-1].text.rstrip()[-1:] not in _ENDS
                and not _A_LABEL.fullmatch(out[-1].text.strip())):
            block = replace(block, kind="h", level=_LIKE_TEXT)
        if block.kind == "h" and not block.level:
            block = replace(block, level=_LIKE_TEXT)
        out.append(block)
    pages = defaultdict(set)
    for block in out:
        if block.kind == "h":
            pages[_bare(block.text)].add(block.page)
    running = {name for name, on in pages.items()
               if len(on) >= _REPEATED and len(on) >= 0.4 * (max(on) - min(on) + 1)}
    seen: set[str] = set()
    kept = []
    for block in out:
        if block.kind == "h" and (name := _bare(block.text)) in running:
            if name in seen:
                continue
            seen.add(name)
        kept.append(block)
    return kept


def _chapter_state(name: str) -> str:
    """一个大章：整章留、里面有几节留、只留列出来的主要风险、整章不留。"""
    if _CHAPTER_IN.search(name):
        return KEEP
    if _CHAPTER_SOME.search(name):
        return SOME
    return RISKS if _CHAPTER_RISKS.search(name) else DROP


def _named(parts: list[tuple[str, list[Block]]]) -> list[tuple[str, list[Block]]]:
    """各部分写在哪个章名底下：整章讲业务的、一条一句的风险，两样的名字和美股年报一样。同名的并在一起。"""
    chapters: dict[str, list[Block]] = {}
    for name, part in parts:
        if "风险" in name:
            name, part = _risks(name, part)
        elif _WHOLE_BUSINESS.search(name) or _AS_FILED_IN_US.search(name):
            name = BUSINESS
        chapters.setdefault(name, []).extend(part)
    return list(chapters.items())


def _risks(name: str, part: list[Block]) -> tuple[str, list[Block]]:
    """公司列的主要风险，三种写法：一条一句；一条一个标题，头一段说怕什么，后面几段说怎么管（管的那几段不留）；
    一张表，一行一条。都不是的照原样。"""
    part = [one for block in part for one in _in_rows(block)]
    titled = [at for at, block in enumerate(part) if block.kind == "h" and "风险" in block.text]
    bullets = [block for block in part if block.kind == "p" and _BULLET.match(block.text)]
    if len(bullets) >= _FEW_RISKS and not any(block.kind == "h" and _ANSWERS.search(block.text) for block in part):
        return EACH_RISK, [block for block in part if block.kind == "h" or block in bullets]
    if len(titled) >= _FEW_TITLED:
        return name, [block for at in titled for block in part[at:at + 2] if at + 1 < len(part)]
    return name, part


def _in_rows(block: Block) -> list[Block]:
    """「战略风险 | 集团业务表现……的风险 | • • | 积极监察……」一行拆成标题和它的说明；后面怎么应对的几格不要。"""
    if block.kind != "t" or block.table is None:
        return [block]
    rows = [[cell.strip() for cell in row] for row in block.table.rows]
    if not all(len(row) > 1 and row[0].endswith("风险") and len(row[1]) > _BRIEF for row in rows if any(row)):
        return [block]
    return [one for row in rows if any(row) for one in (
        Block("h", block.page, row[0], _LIKE_TEXT), Block("p", block.page, row[1]))]


def _chosen(blocks: list[Block], marks: Sequence[tuple[str, int]]) -> list[tuple[str, list[Block]]]:
    """讲生意的那些块，一个大章一组：[(章名, 各块)]。marks 是书签：[(章名, 第几页)]。"""
    chapters = _starts(blocks, [(page, re.sub(r"\s+", "", plain(title))) for title, page in marks])
    listed = any(block.kind == "h" and _SUMMARY.search(_bare(block.text)) for block in blocks)
    kept: list[tuple[str, list[Block]]] = []
    at, name, whole = -1, "", SOME  # 第几章、章名、留不留；没有书签的整份看小标题
    lasting, now = _Now(DROP, 0), None  # 大的一节，它里面只管自己的一小节
    group = name  # 写在段落上的章名：列主要风险的那一节单成一章
    grouped: set[str] = set()  # 提要里说过的几组风险：再说一遍就是后面的解释了
    said: set[str] = set()
    for number, block in enumerate(blocks):
        while at + 1 < len(chapters) and chapters[at + 1][0] <= number:
            at += 1
            group = name = chapters[at][1]
            whole = _chapter_state(name)
            lasting, now = _Now(KEEP if whole == KEEP else DROP, 0), None
        in_risks = RISKS in ((now or lasting).state, lasting.state)
        if in_risks and block.kind == "p" and _NAMED_RISK.fullmatch(block.text.strip()):  # 「1. 市场竞争及创新风险」
            block = replace(block, kind="h", level=lasting.level + 1)
        if block.kind == "h":
            title = _bare(block.text)
            if name.endswith(title) or whole == KEEP and title in name:  # 「主席」「报告」印成两行的，也是章名
                continue
            if _SUMMARY.search(title) or not listed and _RISK_LIST.search(title) and whole != DROP and not (
                    _NOT_THE_BUSINESS.search(title) or _IN_THE_NOTES.search(title)):
                lasting, now, group = _Now(RISKS, block.level), None, title
                kept.append((group, []))
                continue
            if in_risks and "风险" in title and title not in grouped:  # 里面一组一组的，和生意有关的那几组才要
                grouped.add(title)
                now = _Now(DROP if _NOT_THE_BUSINESS.search(title) else RISKS, block.level)
            elif in_risks and (block.level > lasting.level or _ANSWERS.search(title)) and title not in grouped:
                pass
            else:
                if in_risks:
                    lasting, now, group = _Now(KEEP if whole == KEEP else DROP, 0), None, name
                if whole in (KEEP, SOME):
                    lasting, now = _next(title, block.level, lasting, now)
                    if _ITEM.match(block.text) and _OPENS.search(title):  # 「第4项 有关本公司的资料」「B. 业务概览」
                        continue
        if (state := (now or lasting).state) == DROP or block.kind == "p" and (
                _NOT_TEXT.fullmatch(block.text.strip()) or _only_points(block.text) or _NO_INTEREST.match(block.text)):
            continue
        if state == RISKS and block.kind == "p" and _SEE.search(block.text):
            block = replace(block, text=_SEE.sub("。", block.text))
        if block.kind == "p" and len(words := _bare_text(block.text)) >= _COPIED:
            if words in said:  # 摘要里写过一遍的（携程）
                continue
            said.add(words)
        if not kept or kept[-1][0] != group:
            kept.append((group, []))
        kept[-1][1].append(block)
    return [(group, part) for group, part in kept if any(block.kind != "h" for block in part)]


def _starts(blocks: Sequence[Block], chapters: Sequence[tuple[int, str]]) -> list[tuple[int, str]]:
    """每一章从第几块起：书签只说在哪一页，章名常常印在那一页中间，上面还是前一章的尾巴（京东）。"""
    pages = defaultdict(list)
    for at, block in enumerate(blocks):
        pages[block.page].append(at)
    out = []
    for page, name in chapters:
        on_page = pages[min((one for one in pages if one >= page), default=0)] or [len(blocks)]
        titled = (at for at in on_page if at < len(blocks) and blocks[at].kind == "h")
        out.append((next((at for at in titled if _bare(blocks[at].text) == _bare(name)), on_page[0]), name))
    return out


def _only_points(text: str) -> bool:
    """整段都在说写在别的哪一节。"""
    sentences = [part for part in re.split(r"[。；]", text) if part.strip()]
    return all(_ELSEWHERE.search(part) for part in sentences)


def _next(title: str, level: int, lasting: _Now, now: _Now | None) -> tuple[_Now, _Now | None]:
    """走到下一个小标题，还留不留。"""
    if _CLOSES.search(title):
        return _Now(DROP, level), None
    if _OPENS.search(title):
        return _Now(KEEP, level), None
    if _TELLS.search(title) and not _NOT_STRATEGY.search(title):
        return lasting, _Now(KEEP, level)
    if _SKIPS.search(title):
        return lasting, _Now(DROP, level)
    return lasting, now if now and level > now.level else None


def _leveled(name: str, blocks: list[Block]) -> list[Block]:
    """章名写成第二级标题，里面的小标题按大小从第三级排起，最多三级。多半印得和正文一样大的（蔚来），分不出大小，都算一级。"""
    heads = [block.level for block in blocks if block.kind == "h"]
    if heads.count(_LIKE_TEXT) > 0.8 * len(heads):
        blocks = [replace(block, level=_LIKE_TEXT) if block.kind == "h" else block for block in blocks]
        heads = [_LIKE_TEXT]
    sizes = sorted(set(heads))
    return [Block("h", blocks[0].page, name, 2), *(
        replace(block, level=3 + min(sizes.index(block.level), 2)) if block.kind == "h" else block for block in blocks)]
