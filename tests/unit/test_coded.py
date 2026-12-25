"""字母、数字、汉字挨着写的：型号、「00 后」、「600 块」，读者打的和文章里写的空格不一样。"""

import re

from researchlib import coded


def _said(text):
    return [(text[start:end], ways) for start, end, ways in coded.named(text)]


def test_a_model_is_the_same_one_joined_spaced_or_hyphenated():
    assert _said("iPhone17卖得好吗") == [("iPhone17", ["iPhone17", "iPhone 17", "iPhone-17"])]
    assert _said("iphone 17 成本") == [("iphone 17", ["iphone 17", "iphone-17", "iphone17"])]
    assert _said("GPT-5 千问") == [("GPT-5", ["GPT-5", "GPT 5", "GPT5"])]
    assert _said("Model Y为什么卖得好") == [("Model Y", ["Model Y", "ModelY"])]
    assert _said("ModelY和model 3") == [
        ("ModelY", ["ModelY", "Model Y"]), ("model 3", ["model 3", "model-3", "model3"])]
    for text in ("GPT-4o", "Gemini 2.5", "iPhone 16e", "Windows 11", "iPhoneX", "iPhone 17 年底"):
        assert len(_said(text)) == 1, text


def test_amounts_years_and_initials_are_not_models():
    for text in (
        "OpenAI 100 亿美元", "SHEIN 90%", "iPhone 10 亿用户", "iPhone 10 年", "OpenAI 1,000", "Costco 2025", "CES2025",
        "PE 15 倍", "Top 10", "腾讯 Q3", "FY26", "S&P 500", "Google I/O", "Costco A 股", "in 3 years", "What a day",
        "YouTube", "U.S.",
    ):
        assert coded.named(text) == [], text


def test_a_number_after_a_chinese_name_is_a_model():
    def said(text, name):
        return [(text[start:end], ways) for start, end, ways in coded.named(text, [(0, len(name))])]

    assert said("小米17多少钱", "小米") == [("小米17", ["小米17", "小米 17"])]
    assert said("领克 03 和 Model 3", "领克")[0] == ("领克 03", ["领克 03", "领克03"])
    assert said("茅台1935成本", "茅台") == [("茅台1935", ["茅台1935", "茅台 1935"])]
    assert said("苹果17卖得好吗", "苹果") == [("苹果17", ["苹果17", "苹果 17", "iPhone 17", "iPhone17"])]
    # 说的是多少、哪一年；三位以上的数自己就能找。
    for text in (
        "小米 8 月交付", "小米15倍市盈率", "小米 2025", "小米 25 财年", "小米17.5%", "小米 6 号员工", "小米 300",
    ):
        assert said(text, "小米") == [], text
    found = re.compile(coded.evidence(["小米8", "小米 8"]))
    assert found.search("魅族 Note2、小米8，下一次") and not found.search("据小米 8 月 25 日发布的财报")


def test_what_the_library_writes_decides_whether_it_is_a_model():
    def told(ways, text):
        return re.search(coded.evidence(ways), text) is not None

    phone = _said("iphone17")[0][1]
    assert told(phone, "今年的 iPhone 17 卖得不错") and told(phone, "iPhone-17，")
    # 连着写的照一个词找得到，不用这一套；后面跟着单位的写的是多少；英文里没有大写的不是名字。
    assert not told(phone, "iPhone17") and not told(phone, "iPhone 170") and not told(phone, "iPhone 17 亿部")
    store = _said("Costco 900")[0][1]
    assert not told(store, "Costco 900 多家店") and not told(store, "Costco 900 million")
    assert not told(_said("these 3")[0][1], "of these 3 things")
    car = _said("model y")[0][1]
    assert told(car, "特斯拉 Model Y 降价") and not told(car, "model yes")


def test_what_was_typed_is_put_the_way_it_is_looked_up():
    for typed, meant in (
        ("DeepSeekV4", "DeepSeek V4"), ("Kimi-K2", "Kimi K2"), ("iPhone17Pro值得买吗", "iPhone17 Pro值得买吗"),
        ("腾讯 600 块还能买吗", "腾讯 600块还能买吗"), ("00 后怎么花钱", "00后怎么花钱"), ("A 股", "A股"),
        ("4S 店", "4S店"),
    ):
        assert coded.tidied(typed) == meant
    for typed in ("macOS26", "iPhone 17", "OpenAI 和 Meta", "GPT-5", "护城河", "腾讯 600 还能买吗", "Costco A 类店"):
        assert coded.tidied(typed) == typed
    assert coded.ways("00后") == ["00后", "00 后"] and coded.ways("护城河") == ["护城河"]
    assert coded.ways("R1", "DeepSeek R1 成本") == ["R1", "DeepSeek-R1"] and coded.ways("L9", "理想L9") == ["L9"]
    # 多少倍，用汉字写的和用数字写的是一回事。
    assert coded.ways("十倍股") == ["十倍股", "10倍股", "10 倍股"]
    assert coded.ways("100倍股") == ["100倍股", "100 倍股", "百倍股"] and coded.ways("20倍")[-1] == "二十倍"


def test_a_number_and_its_unit_are_taken_out_whole():
    def taken(text):
        return [match[0] for match in coded.WHOLE.finditer(text)]

    for text, whole in (
        ("1000亿利润", ["1000亿"]), ("3万亿美元市值", ["3万亿美元"]), ("1.5万亿", ["1.5万亿"]),
        ("一年100万辆", ["100万"]), ("20倍市盈率贵吗", ["20倍"]), ("腾讯600块要不要卖", ["600块"]),
        ("C端和B端的区别", ["C端", "B端"]), ("4S店为什么难做", ["4S店"]), ("GB200和HBM4", ["GB200", "HBM4"]),
    ):
        assert taken(text) == whole, text
    # 店、辆这些留给后面的词：「300家店」要的是「家店」。
    for text in ("CES2025", "2025年", "300家店", "3倍", "GPT-5", "A股东", "8月", "OpenAI"):
        assert taken(text) == [], text


def test_a_quarter_of_a_year_is_the_same_one_however_it_is_written():
    ways = {}
    for typed in ("25Q3", "2025Q3", "2025 Q3", "25 年 Q3", "2025年三季度", "2025年第三季度", "2025年3季度"):
        text = f"拼多多{typed}利润"
        ((start, end, ways[typed]),) = coded.quarters(text)
        assert text[start:end] == ways[typed][0] == typed and coded.reported_in(text) == {2025}
        assert {"25Q3", "2025Q3", "2025年三季度", "2025 年第三季度"} <= set(ways[typed]), typed
        # 几种写法合在一个 tsquery 里，找一次。
        assert len({coded.one_lookup(way) for way in ways[typed]}) == 1
    # 第四季度的业绩第二年才发；前面的数不是年份的不算。
    assert coded.reported_in("苹果2025年四季度") == {2025, 2026}
    for text in ("iPhone 17 三季度销量", "iPhone 17 Q3", "2025年前三季度", "腾讯三季度", "S25Q3", "2025年"):
        assert coded.quarters(text) == [] and coded.reported_in(text) == set() and coded.one_lookup(text) == "", text


def test_a_number_inside_a_longer_one_does_not_count():
    def times(form, text):
        return len(re.findall(coded.bounded(form, re.escape(form)), text))

    assert times("600块", "600块的腾讯，1600块的茅台，1,600块") == 1
    assert times("AI", "AI 和 OpenAI，AI公司") == 2 and times("双11", "双11，双110") == 1
    assert times("定价权", "有定价权的公司，定价权在谁手里") == 2
    # 「Q3」前面能连着年份，别的不行。
    assert times("Q3", "拼多多25Q3，2026Q3，Q3 简评，AQ3，125Q3") == 3 and times("25Q3", "25Q3，2025Q3") == 1


def test_a_stock_code_is_the_company():
    companies = [
        {"name_zh": "甲公司", "ticker": "00700.HK", "aliases": ["0700.HK", "700.HK", "甲"]},
        {"name_zh": "乙公司", "ticker": "600519.SH", "aliases": None},
        {"name_zh": "丙公司", "ticker": "02015.HK", "aliases": ["2015.HK"]},
        {"name_zh": "丁公司", "ticker": None, "aliases": ["09992.HK", "9992.HK"]},
    ]
    for typed, said in {
        "00700": "甲公司", "0700 护城河": "甲公司 护城河", "600519怎么样": "乙公司怎么样", "sh600519": "乙公司",
        "HK 09992": "丁公司", "600519 股价": "乙公司 股价", "9992 和 600519 哪个好": "丁公司 和 乙公司 哪个好",
        "02015 毛利率": "丙公司 毛利率",
        # 哪一年、多少钱、多少家，没有这个代码的，和写全了的，照旧
        "2015 毛利率": "2015 毛利率", "9992 元": "9992 元", "0700 家店": "0700 家店", "000001": "000001",
        "9992.HK": "9992.HK", "Model 9992": "Model 9992", "净利润9992": "净利润9992",
    }.items():
        assert coded.listed(typed, companies) == said, typed
