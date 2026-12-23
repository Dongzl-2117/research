"""官方名录：按名字和代码找一家公司在哪里披露财报。名录是编的，不联网。"""

import json
import re
from urllib.parse import parse_qs, urlsplit

import pytest

from researchlib.filings.directory import (
    HKEX_STOCKS,
    SEARCH,
    SEC_TICKERS,
    Listed,
    alike,
    alike_en,
    by_ticker,
    fiscal_year_end,
    look_up,
    short_name,
)
from researchlib.filings.notices import ListingError


def _row(name: str, code: str, category: str = "A股", delisted: str = "false") -> dict:
    return {"zwjc": name, "code": code, "category": category, "delisted": delisted, "orgId": f"org{code}"}


CHINA = [
    _row("示例酒业", "600001"), _row("示例酒业", "09100", "港股"), _row("示例雪集团", "02999", "港股"),
    _row("示例电器A", "000901"), _row("示例小店-W", "09101", "港股"), _row("示例北交", "830001"),
    _row("示例退市", "600002", delisted="true"), _row("别家科技集团", "02998", "港股"),
    _row("示例酒业债", "175001", "债券"),
]
STOCKS = {"02999": 7001, "09100": 7002, "09101": 7003}
AMERICA = {
    "0": {"cik_str": 11, "ticker": "EXMP", "title": "EXAMPLE DEVICES INC"},
    "1": {"cik_str": 12, "ticker": "EXH-A", "title": "Example Holdings Corp /DE/"},
    "2": {"cik_str": 12, "ticker": "EXH-B", "title": "Example Holdings Corp /DE/"},
    "3": {"cik_str": 13, "ticker": "EXPG", "title": "EXAMPLE & GAMBLE Co"},
}


def _site(asked: list[str] | None = None):
    """三个网站的名录。巨潮按名字的一部分、代码的开头搜；披露易回的是包了一层函数名的 JSON。"""
    def get(url: str, form: dict | None) -> bytes:
        if asked is not None:
            asked.append(form["keyWord"] if form else url)
        if url == SEARCH:
            word = form["keyWord"]
            return json.dumps([row for row in CHINA if word in row["zwjc"] or row["code"].startswith(word)]).encode()
        if url.startswith(HKEX_STOCKS):
            code = parse_qs(urlsplit(url).query)["name"][0]
            found = [{"stockId": STOCKS[code], "code": code, "name": "示例"}] if code in STOCKS else []
            return f"callback({json.dumps({'more': '0', 'stockInfo': found})});\n".encode()
        assert url == SEC_TICKERS and form is None
        return json.dumps(AMERICA).encode()
    return get


def test_a_company_is_found_by_its_name():
    assert look_up(["示例电器"], "", "cn", "", _site()) == Listed("cn", "000901", "示例电器", "org000901")
    assert look_up(["示例小店"], "", "hk", "", _site()) == Listed("hk", "09101", "示例小店", "7003")
    # 两地上市的取 A 股：有季报，也更全
    assert look_up(["示例酒业"], "", "hk", "09100", _site()).market == "cn"


def test_the_code_the_model_remembers_counts_only_when_the_names_agree():
    """「蜜雪冰城」在交易所叫「蜜雪集团」，按代码才找得到；代码记错了，对上的是别家，不要。"""
    assert look_up(["示例雪冰城"], "", "hk", "2999", _site()) == Listed("hk", "02999", "示例雪集团", "7001")
    assert look_up(["示例雪冰城"], "", "hk", "02998", _site()) is None
    assert look_up(["示例雪冰城"], "", "hk", "", _site()) is None
    assert alike("示例雪集团", ["示例雪冰城"]) and not alike("别家科技集团", ["示例科技集团"])


@pytest.mark.parametrize("name, code", [("示例退市", "600002"), ("示例北交", "830001"), ("没有这家", "999999")])
def test_companies_without_filings_to_fetch_are_not_found(name, code):
    assert look_up([name], "", "cn", code, _site()) is None


def test_american_companies_are_matched_by_their_english_name():
    assert look_up(["示例电子"], "Example Devices, Inc.", "us", "EXMP", _site()) == (
        Listed("us", "EXMP", "EXAMPLE DEVICES INC", "11"))
    assert look_up(["示例宝"], "The Example & Gamble Company", "us", "WRONG", _site()).code == "EXPG"
    # 名字只写了开头：只有一家这样开头的才算
    assert look_up([], "Gamble", "us", "", _site()) is None
    assert look_up([], "Example Devices International Trading", "us", "", _site()) is None
    assert look_up([], "Example Holdings", "us", "", _site()).code == "EXH-A"
    # 几类股票是同一家，代码对得上的那一类优先
    assert look_up([], "Example Holdings Corporation", "us", "EXH.B", _site()).code == "EXH-B"
    assert look_up([], "Another Devices Inc", "us", "EXMP", _site()) is None
    assert look_up(["示例电子"], "", "us", "EXMP", _site()) is None
    assert alike_en("PROCTER & GAMBLE Co", "The Procter & Gamble Company")
    assert alike_en("Lowe's Companies, Inc.", "LOWES COMPANIES INC") and not alike_en("The Company Inc", "Group plc")


def test_a_company_already_in_the_table_is_found_by_its_ticker():
    get = _site()
    assert by_ticker("600001.SH", get) == Listed("cn", "600001", "示例酒业", "org600001")
    assert by_ticker("2999.HK", get) == Listed("hk", "02999", "", "7001")
    assert by_ticker("EXMP", get) == by_ticker("EXMP.US", get) == Listed("us", "EXMP", "EXAMPLE DEVICES INC", "11")
    assert by_ticker("EXH.B", get).code == "EXH-B"
    assert by_ticker("600009.SH", get) is None and by_ticker("08888.HK", get) is None and by_ticker("ZZZZ", get) is None
    asked: list[str] = []
    assert by_ticker("7203.T", _site(asked)) is None and by_ticker("005930.KS", _site(asked)) is None
    assert asked == []  # 日本、韩国上市的不去查


def test_the_ticker_kept_in_the_companies_table():
    """美股后面加「.US」：代码是 NOW、ALL 的，光写代码会把每篇英文文章都认成在写它。"""
    assert [Listed(market, code, "", "").ticker for market, code in (
        ("cn", "600001"), ("cn", "000901"), ("cn", "300001"), ("hk", "09101"), ("us", "NOW"))] == [
        "600001.SH", "000901.SZ", "300001.SZ", "09101.HK", "NOW.US"]


@pytest.mark.parametrize("name, expected", [
    ("示例集团-W", "示例集团"), ("示例Ａ", "示例"), ("*ST示例", "示例"), ("N示例", "示例"), ("示例-SW", "示例"),
    ("TCL科技", "TCL科技"), ("五 粮 液", "五粮液"), ("", ""),
])
def test_short_names_lose_the_marks_exchanges_add(name, expected):
    assert short_name(name) == expected


@pytest.mark.parametrize("said, month", [
    ("0926", 9), ("0131", 1), ("0201", 1), ("0102", 12), ("0531", 5), ("1231", 12), ("", 12), (None, 12)])
def test_the_month_a_fiscal_year_ends_in(said, month):
    def get(url: str, form: dict | None) -> bytes:
        assert re.fullmatch(r"https://data\.sec\.gov/submissions/CIK0000000011\.json", url)
        return json.dumps({"fiscalYearEnd": said}).encode()
    assert fiscal_year_end("11", get) == month


@pytest.mark.parametrize("market, payload", [("cn", b"<html>busy</html>"), ("cn", b"{}"), ("us", b"[]"), ("us", b"no")])
def test_a_page_that_is_not_the_directory_is_an_error(market, payload):
    with pytest.raises(ListingError):
        look_up(["示例酒业"], "Example Devices", market, "EXMP", lambda url, form: payload)
