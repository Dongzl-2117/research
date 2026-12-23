"""旧回答引的一段话，文章重切以后在哪几块（chunks._holding）。"""

from researchlib.chunks import _holding, _written

STOCK = "宁德时代的库存正在下降，经销商手里的货从三个月降到一个月。"
CARS = "接下来要看新车卖得怎么样，上半年交付的车里有四成用的是它家的电芯。"
PRICE = "| 磷酸铁锂 | 每瓦时四毛五 | 比年初低一成 |\n| 三元 | 每瓦时六毛 | 比年初低两成 |"
OTHER = "产能方面，匈牙利的厂明年投产，福建的厂先停了两条线检修。"


def _now(text, was, *bodies):
    return _holding(text, was, {at: _written(body) for at, body in enumerate(bodies)})


def test_a_passage_that_moved_is_found_whole():
    assert _now(STOCK, 0, OTHER, CARS, STOCK) == (2, 2)
    # 同一段话在文章里写了两遍，取离原来近的那一处。
    assert _now(STOCK, 4, STOCK, OTHER, OTHER, STOCK, OTHER) == (3, 3)


def test_a_passage_cut_in_two_is_marked_on_both_sides_of_the_cut():
    assert _now(STOCK + CARS, 0, OTHER, STOCK, CARS) == (1, 2)
    # 和别的段落并成了一块。
    assert _now(STOCK, 2, OTHER + STOCK, CARS) == (0, 0)
    # 紧挨着的那一块没有它的话，不带上。
    assert _now(STOCK + CARS, 0, OTHER, STOCK + CARS + OTHER, OTHER) == (1, 1)


def test_a_table_laid_out_another_way_is_still_the_same_table():
    assert _now(PRICE, 0, OTHER, PRICE.replace("|", " ").replace("四毛五", "四毛五（含税）")) == (1, 1)


def test_a_filing_table_with_its_columns_renamed_is_found_by_its_figures():
    names = ("Three Months Ended June 27, 2026 Amount", "Three Months Ended June 27, 2026 % of Net Revenue")
    lines = [("Cost of sales", "7,041", "56.2%"), ("Research and development", "3,195", "25.5%"),
             ("Operating income", "1,318", "10.5%")]
    was = "\n".join(f"{label}：{names[0]} {money}；{names[1]} {share}" for label, money, share in lines)
    now = "\n".join(f"{label}：2026年6月27日止三个月 {money}；2026年6月27日止三个月 占收入% {share}"
                    for label, money, share in lines)
    other = now.replace("7,041", "8,205").replace("3,195", "3,377").replace("1,318", "1,206").replace("10.5", "9.1")
    assert _now(was, 2, OTHER, now, other) == (1, 1)
    # 只对得上年份的不算。
    assert _now("2026年和2025年都在降价。", 0, "2025年开了新厂，2026年投产。", CARS) is None


def test_a_passage_that_is_gone_is_not_guessed():
    assert _now(STOCK, 0, OTHER, CARS, PRICE) is None
    assert _now(STOCK, 0) is None
    assert _now("库存在降。", 1, "库存在降。", OTHER) == (0, 0)
