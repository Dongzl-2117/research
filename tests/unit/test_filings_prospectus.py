"""招股书只留讲生意的几章。公司和数字都是编的。"""

from dataclasses import replace

import pytest

from researchlib.filings import NotWanted, prospectus
from researchlib.filings.pdf import Block, Filing, Table
from researchlib.filings.prospectus import Chapter, chapters, prune


def head(text: str) -> Block:
    return Block("h", 1, text, 3, last_page=1)


def para(text: str) -> Block:
    return Block("p", 1, text, last_page=1)


def grid(*rows) -> Block:
    return Block("t", 1, table=Table([list(row) for row in rows], 0, 0, 1, 1, (1, 2), False, 1), last_page=1)


def kept(*blocks) -> list[str]:
    return [block.text for block in prune(list(blocks))]


SAID = "我们向商家收取佣金，订单越密，每一单分摊的配送成本越低。"


def test_sections_about_running_the_company_are_left_out():
    """牌照、诉讼、雇员这些小节从标题到底下的话都不要，后面讲生意的接着收。"""
    assert kept(head("盈利路径"), para(SAID), head("知识产权"), para("我们拥有三百项专利，均已登记。"),
                head("法律诉讼及合规"), para("我们没有重大诉讼。"), head("我们的雇员"), para("我们有两万名雇员。"),
                head("竞争"), para("主要对手比我们早四年进入这个市场。")) == [
        "盈利路径", SAID, "竞争", "主要对手比我们早四年进入这个市场。"]


@pytest.mark.parametrize("title", ["竞争环境", "电池租赁", "IP授权许可", "我们的价值观", "企业文化", "研发", "定价"])
def test_words_that_only_look_like_those_sections_stay(title):
    assert kept(head(title), para(SAID)) == [title, SAID]


def test_tables_and_words_printed_on_pictures_are_left_out():
    assert kept(
        head("我们的门店"), para(SAID), grid(["", "2017年", "2018年"], ["收入", "158", "514"]),
        head("黑龙江：4"), head("占总收益"), head("l散"), para("零售店"),
        para("（估计） （估计） （估计）"), para("2015年 2019年（实际）"),
        para("造商提供零部件。 零部件以制造汽车。 提供售后服务。"),
        para("下表载列所示期间按渠道划分的收入明细："), para("资料来源：某某咨询报告"),
        para("12 根据某某数据，按交易额计算。"),
        para("门店多开在一二线城市的商场里。")) == ["我们的门店", SAID, "门店多开在一二线城市的商场里。"]


def test_small_print_that_is_not_a_footnote_is_left_out():
    """印得比正文小的短句是图注，或者表里一格的末一行，上半截跟着表走了。讲为什么的脚注留着。"""
    row = "样本公司  25.5%  一家总部位于样本市的雨伞制造商，在全国经营八百家门店，自有三个品牌。" * 2
    why = ("(3) 同店销售下降，主要因为2020年上半年雨水少，临街的门店客流少了四成；开在商场和地铁站里的门店没有受影响，"
           "全年仍有增长。按月计算的同店销售只计入开业满十二个月的门店，暂停营业超过三十天的月份不计。"
           "加盟店由加盟商自行定价，销售额按我们向加盟商供货的金额计入，和直营店的口径不同，两者不宜直接相比。")
    small = [replace(para(text), small=True) for text in ("频游戏IP。", "拆封前无人知晓盒中款式。", row, why)]
    assert kept(head("我们的门店"), para(SAID), *small, para("频游戏IP。")) == ["我们的门店", SAID, why, "频游戏IP。"]


@pytest.mark.parametrize("end", ["；及", "；以及", "；和", "，和╱或", "；或"])
def test_the_last_but_one_item_of_a_list_stays(end):
    """一串条目里倒数第二条以「；及」收尾，和别的几条一样是一句话。"""
    items = ["门店越密，补货越省；", f"会员每月来四次{end}", "下雨天由门店送到家。"]
    assert kept(head("我们的门店"), *map(para, items)) == ["我们的门店", *items]


def test_the_line_that_leads_to_a_chart_goes_with_the_chart():
    assert kept(head("我们的门店"), para(f"{SAID}下表载列所示期间按渠道划分的收入明细：")) == ["我们的门店", SAID]
    # 说的就是图上的事，不是引子。
    assert kept(head("我们的门店"), para(f"{SAID}下图可见门店集中在一二线城市。")) == [
        "我们的门店", f"{SAID}下图可见门店集中在一二线城市。"]


@pytest.mark.parametrize("after", ["我们的平台", "业务", "产品", "我们产品", "我们的品牌及产品", "业务模式"])
def test_what_is_listed_under_strengths_and_strategy_belongs_to_them(after):
    """「我们的优势」底下一条一个标题，印得一样大：放到它下面一级，到下一个大一点的小节为止。"""
    titles = ["概览", "我们的优势", "我们的创始团队专注未来、执著坚持", "最密的配送网络",
              "增长战略", "开更多的店", after, "定价"]
    levels = [block.level for block in prune([block for title in titles for block in (head(title), para(SAID))])
              if block.kind == "h"]
    assert levels == [3, 3, 4, 4, 3, 4, 3, 3]


def test_the_disclaimer_that_opens_the_market_chapter_is_left_out():
    market = "我们有理由相信，雨伞行业还会再长十年：雨季越来越长。"
    assert kept(
        para("本节所载若干资料摘录自样本咨询的报告。我们并无理由相信该等资料属虚假或具误导成分。"),
        para("我们、联席保荐人、联席牵头经办人并无对有关资料进行独立核实，亦无对其准确性发表任何声明。"),
        para(market)) == [market]


def test_a_label_on_a_picture_does_not_end_the_section_being_left_out():
    assert kept(head("物业"), head("北京：35"), para("我们在北京租用三十五处物业，用作门店。")) == []


def _headers(monkeypatch, headers: list[str]) -> None:
    class Document:
        def __init__(self, source):
            pass

        def __len__(self):
            return len(headers)

        def close(self):
            pass

    monkeypatch.setattr(prospectus.pdfium, "PdfDocument", Document)
    monkeypatch.setattr(prospectus, "_header", lambda document, index: headers[index])


def test_chapters_are_found_by_the_line_on_top_of_each_page(monkeypatch):
    """书签有的缺、有的不写页码，照页眉认。「业务」要连着十页以上，目录里那一行不算。"""
    _headers(monkeypatch, ["重要提示", *["来自董事长的公开信"] * 2, "风险因素", *["行业概览"] * 2, "监管环境",
                           *["业务"] * 12, "财务资料", "业务"])
    assert chapters("a.pdf") == [Chapter("致投资者的信", 2, 3), Chapter("行业概览", 5, 6), Chapter("业务", 8, 19)]


def test_an_application_form_is_refused(monkeypatch):
    _headers(monkeypatch, ["申请表格", "申请表格", "业务"])
    with pytest.raises(NotWanted):
        chapters("a.pdf")


def test_each_chapter_is_converted_on_its_own_pages(monkeypatch):
    """页码照整本数，点开是原件那一页。"""
    asked = []

    def convert(source, pages):
        asked.append((pages[0], pages[-1]))
        first = pages[0]
        return Filing(600, [Block("h", first, "概覽", 3, last_page=first),
                            Block("p", first, "我們向商家收取佣金，訂單越密成本越低。", last_page=first)])

    kept_chapters = [Chapter("行业概览", 128, 139), Chapter("业务", 189, 257)]
    monkeypatch.setattr(prospectus, "chapters", lambda source: kept_chapters)
    monkeypatch.setattr(prospectus.pdf, "convert", convert)
    text, pages = prospectus.convert("a.pdf", "https://example.org/a.pdf")
    assert asked == [(128, 139), (189, 257)] and pages == 600
    assert text.startswith("## 行业概览\n") and "\n## 业务\n" in text and "### 概览" in text
    assert "我们向商家收取佣金，订单越密成本越低。" in text
    assert "https://example.org/a.pdf#page=189" in text


def test_the_line_in_lists_is_what_the_company_says_it_is():
    text = ("## 行业概览\n\n根据样本报告，中国是全球最大的雨伞市场。\n\n## 业务\n\n### 我们的使命\n\n"
            "让每个人出门都有伞。\n\n### 概览\n\n我们是中国最大的共享雨伞公司。我们在三百个城市有伞。\n")
    assert prospectus.lead(text) == "我们是中国最大的共享雨伞公司。"
    assert prospectus.lead("## 业务\n\n让每个人出门都有伞。生意不大。\n") == "让每个人出门都有伞"
