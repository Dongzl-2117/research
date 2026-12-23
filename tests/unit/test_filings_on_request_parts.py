"""现取财报里不用数据库的几步：模型说的公司怎么认、取哪几份、新添的公司叫什么。"""

import json
from datetime import UTC, date, datetime, timedelta

import pytest

from researchlib import ask_wait
from researchlib.filings.directory import Listed
from researchlib.filings.notices import HALF, QUARTER, YEAR, Company, Notice, release_candidates, release_pattern
from researchlib.filings.on_request import Asked, _name, _whole, newest, parse
from researchlib.mentions import CompanyMatcher

QUESTION = "示例雪城和 Example Devices 谁更赚钱"
SNOW = {"written": "示例雪城", "name": "示例雪城", "english": "Example Snow", "brand": "Exsnow", "market": "港股",
        "code": "02999", "ordinary": []}


def _said(*companies) -> str:
    return json.dumps({"companies": list(companies)}, ensure_ascii=False)


def test_the_reply_names_companies_written_in_the_question():
    devices = {**SNOW, "written": "example devices", "name": "示例设备", "market": "美 股", "code": "EXMP",
               "ordinary": ["Example"]}
    snow, other = parse(f"好的：\n```json\n{_said(SNOW, devices)}\n```", QUESTION)
    assert snow == Asked("示例雪城", None, "示例雪城", "Example Snow", "Exsnow", "hk", "02999", ())
    assert (other.name, other.market, other.ordinary) == ("示例设备", "us", ("Example",))


@pytest.mark.parametrize("reply", [
    "", "没有公司", "[]", '{"companies": null}', '{"companies": ["示例雪城"]}',
    _said({**SNOW, "written": "示例酒业"}),  # 问题里没有写
    _said({**SNOW, "written": ""}), _said({**SNOW, "market": "没上市"}), _said({**SNOW, "market": "别处"}),
])
def test_replies_that_name_nothing_to_fetch(reply):
    assert parse(reply, QUESTION) == []


def _notice(end: date, span: str, *, title: str = "", days: int = 30) -> Notice:
    at = datetime.combine(end + timedelta(days=days), datetime.min.time(), UTC)
    company = Company("示例", "hk", "02999", "1", date(2024, 1, 1))
    return Notice(company, end, span, title or f"示例{end}业绩公告", "公告", at, "u")


def test_the_last_whole_year_and_the_newest_after_it():
    whole, half = _notice(date(2025, 12, 31), YEAR, days=80), _notice(date(2026, 6, 30), HALF)
    before, third = _notice(date(2025, 6, 30), HALF), _notice(date(2026, 9, 30), QUARTER)
    assert newest([before, half, whole, third]) == [whole, third]
    assert newest([before, whole]) == [whole]
    assert newest([before, half]) == [half]  # 刚上市，还没有出过全年的
    assert newest([]) == []
    # 第四季度那一份公告里写着全年的业绩。
    fourth = _notice(date(2025, 12, 31), QUARTER, title="示例2025年第四季度及全年业绩公告")
    assert newest([before, fourth, half]) == [fourth, half]


def test_the_name_of_a_company_added_to_the_table():
    asked = Asked("示例雪城", None, "雪城", "Example Snow Group", "Exsnow", "hk", "02999")
    assert _name(asked, Listed("hk", "02999", "示例雪集团", "1")) == "示例雪集团"
    robot = Asked("示例机器人", None, "机器人", market="cn", ordinary=("机器人",))
    assert _name(robot, Listed("cn", "300001", "机器人", "1")) == "示例机器人"
    assert _name(Asked("机器人", None, "机器人", ordinary=("机器人",)), Listed("cn", "300001", "机器人", "1")) == ""
    # 美股名录上只有英文全名：中文里有叫法的用中文，没有的用平时的英文叫法。
    america = Listed("us", "EXPG", "EXAMPLE & GAMBLE Co", "1")
    assert _name(Asked("示例宝", None, "E&G", "Example & Gamble", "E&G"), america) == "示例宝"
    assert _name(Asked("Example & Gamble", None, "E&G", "Example & Gamble", "E&G"), america) == "E&G"


def test_only_the_whole_name_counts_as_a_company_in_the_table():
    matcher = CompanyMatcher([
        {"id": 7, "ticker": "09100.HK", "name_zh": "示例电商", "name_en": "", "market": "HK", "aliases": ["示商"],
         "alias_rules": None}])
    assert _whole(matcher, "示例电商") == _whole(matcher, " 示商 ") == _whole(matcher, "示例电商集团") == 7
    assert _whole(matcher, "示例电商物流") is None and _whole(matcher, "别的示例电商") is None


def test_which_press_releases_to_open_first():
    """没有季报的外国公司：只看四个月内够大的 6-K，目录里写着季末日期的在前，剩下的先看大的。"""
    def row(form, reported, on, name, size):
        return {"accessionNumber": "0000000001-26-000001", "filingDate": on, "reportDate": reported,
                "acceptanceDateTime": f"{on}T20:05:00.000Z", "form": form, "size": size, "primaryDocument": name}
    rows = [
        row("6-K", "2026-11-19", "2026-11-19", "big.htm", 900_000),
        row("6-K", "2026-09-30", "2026-11-18", "q3.htm", 400_000),
        row("6-K", "2026-11-02", "2026-11-02", "small.htm", 9_000),
        row("6-K", "2026-06-30", "2026-07-20", "old.htm", 900_000),
        row("20-F", "2025-12-31", "2026-11-01", "annual.htm", 900_000),
        row("6-K", "2026-11-19", "2026-11-19", "a.pdf", 900_000),
    ]
    recent = {key: [one[key] for one in rows] for key in rows[0]}
    page = json.dumps({"filings": {"recent": recent, "files": []}}).encode()
    company = Company("示例", "us", "EXMP", "1", date(2026, 1, 1))
    found = release_candidates(company, lambda _url, _form: page, date(2026, 12, 23))
    assert [notice.url.rsplit("/", 1)[-1] for notice in found] == ["q3.htm", "big.htm"]
    assert release_pattern("tm2628441d1_6k.htm") == r"^tm\d+d\d+_\d+k\.htm$"


def test_the_waiting_line_names_the_companies():
    usual = {"find": 20.0, "read": 80.0, "write": 60.0, "check": 20.0}
    state = {"stats": {"progress": {"stage": "fetching", "companies": ["示例雪城", "示例酒业"]}}, "citations": []}
    now = ask_wait.progress(state, usual)
    assert now["text"].startswith("库里还没有示例雪城、示例酒业的财报，正在去官方网站取")
    assert now["part"] == 4 and now["minutes"] == 4  # 平时三分钟，去取的半分钟另加
