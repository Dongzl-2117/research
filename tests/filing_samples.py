"""财报测试共用的样本：一家编出来的公司「示例雨伞」，各地财报里几种表的样子，和搭好的财报簿。数字都是编的。"""

from datetime import UTC, date, datetime

from researchlib.filings.books import Filing
from researchlib.filings.ledger import CASH, GROSS, NET, REVENUE, Period, Reader
from researchlib.filings.split import BUSINESS, REGION, Part, Split

NAME = "示例雨伞"

# 港股的季度公告：三个月的利润表，写着毛利，花出去的带括号。
HK_INCOME = ("财务资料 › 综合收益表", """（截至9月30日止三个月，人民币百万元）
收入：2026年 1,000；2025年 800
收入成本：2026年 (600)；2025年 (440)
毛利：2026年 400；2025年 360
销售及市场推广开支：2026年 (90)；2025年 (80)
研发开支：2026年 (120)；2025年 (60)
其他收益净额：2026年 10；2025年 8
经营盈利：2026年 200；2025年 228
分占联营公司盈利：2026年 5；2025年 2
所得税开支：2026年 (45)；2025年 (40)
期内盈利：2026年 160；2025年 190
下列人士应占：
本公司权益持有人：2026年 150；2025年 180
非控制性权益：2026年 10；2025年 10""")
# A 股的三季报：年初到现在的九个月，单位是元，没有毛利那一行，费用写成正的。
CN_INCOME = ("四、季度财务报表 › 合并利润表", """2026年1—9月
（人民币元）
一、营业总收入：2026年前三季度（1-9月） 3,000,000,000.00；2025年前三季度（1-9月） 2,500,000,000.00
其中：营业收入：2026年前三季度（1-9月） 2,950,000,000.00；2025年前三季度（1-9月） 2,460,000,000.00
利息收入：2026年前三季度（1-9月） 50,000,000.00；2025年前三季度（1-9月） 40,000,000.00
二、营业总成本：2026年前三季度（1-9月） 2,150,000,000.00；2025年前三季度（1-9月） 1,700,000,000.00
其中：营业成本：2026年前三季度（1-9月） 1,770,000,000.00；2025年前三季度（1-9月） 1,400,000,000.00
税金及附加：2026年前三季度（1-9月） 30,000,000.00；2025年前三季度（1-9月） 25,000,000.00
销售费用：2026年前三季度（1-9月） 300,000,000.00；2025年前三季度（1-9月） 230,000,000.00
财务费用：2026年前三季度（1-9月） 50,000,000.00；2025年前三季度（1-9月） 45,000,000.00
其中：利息费用：2026年前三季度（1-9月） 60,000,000.00；2025年前三季度（1-9月） 55,000,000.00
加：其他收益：2026年前三季度（1-9月） 20,000,000.00；2025年前三季度（1-9月） 10,000,000.00
三、营业利润（亏损以“－”号填列）：2026年前三季度（1-9月） 870,000,000.00；2025年前三季度（1-9月） 810,000,000.00
减：所得税费用：2026年前三季度（1-9月） 170,000,000.00；2025年前三季度（1-9月） 160,000,000.00
五、净利润（净亏损以“－”号填列）：2026年前三季度（1-9月） 700,000,000.00；2025年前三季度（1-9月） 650,000,000.00
1.归属于母公司股东的净利润：2026年前三季度（1-9月） 690,000,000.00；2025年前三季度（1-9月） 640,000,000.00
2.少数股东损益：2026年前三季度（1-9月） 10,000,000.00；2025年前三季度（1-9月） 10,000,000.00""")
# 美股的季报：一行英文配着中文。
US_INCOME = ("Financial Statements › Consolidated Statements of Income〔利润表〕", """\
（Three months ended September 30,; in millions〔百万美元〕）
Total revenue〔收入合计〕：2026年9月30日止三个月 $5,000；2025年9月30日止三个月 $4,000
Cost of revenue〔营业成本〕：2026年9月30日止三个月 2,000；2025年9月30日止三个月 1,500
Research and development〔研发费用〕：2026年9月30日止三个月 900；2025年9月30日止三个月 500
Income before taxes〔税前利润〕：2026年9月30日止三个月 2,100；2025年9月30日止三个月 2,000
Provision for income taxes〔所得税〕：2026年9月30日止三个月 300；2025年9月30日止三个月 400
Net income〔净利润〕：2026年9月30日止三个月 $1,800；2025年9月30日止三个月 $1,600""")

QUARTER = Period(date(2026, 9, 30), "Q", "hk", 2026, 3)
CN_QUARTER = Period(date(2026, 9, 30), "Q", "cn", 2026, 3)
US_QUARTER = Period(date(2026, 9, 30), "Q", "us", 2026, 3)
ANNUAL = Period(date(2025, 12, 31), "FY", "hk", 2025, 4)


def chunks(*parts: tuple[str, str]) -> list[dict]:
    return [{"ord": at, "heading": heading, "body": body} for at, (heading, body) in enumerate(parts)]


def reader(period: Period, *parts: tuple[str, str]) -> Reader:
    return Reader(chunks(*parts), period)


def series(at: int, *values: float | None) -> list:
    """这一期、上年同期、再上一年，亿元。at 是第几段。"""
    return [None if value is None else (value * 1e8, at, None) for value in values]


def filing(
    number: int, title: str, end: date, span: str = "Q", *, published: date | None = None, figures: dict | None = None,
    splits: tuple[Split, ...] = (), currency: str = "CNY", market: str = "hk", **more,
) -> Filing:
    """一份认好了的财报。figures：{哪一样: {几个月: series(...)}}。"""
    when = published or end
    return Filing(
        number, f"{NAME}{title}", 7, Period.of(f"{NAME}{title}", end, span, market),
        datetime(when.year, when.month, when.day, 8, tzinfo=UTC), "https://example.com/filing.pdf", currency,
        figures or {}, splits, **more)


def quarter(number: int, end: date, sold: tuple, net: tuple, **more) -> Filing:
    """一份季报：单季的收入、净利润（亿元），各写今年去年的。"""
    name = "一二三四"[(end.month + 2) // 3 - 1]
    return filing(number, f"{end.year}年第{name}季度业绩公告", end, figures={
        REVENUE: {3: series(1, *sold)}, NET: {3: series(2, *net)}}, **more)


def annual(number: int, year: int, sold: tuple, net: tuple, gross: tuple = (), cash: tuple = (), **more) -> Filing:
    """一份年报，亿元，从这一年往前写。"""
    figures = {REVENUE: {12: series(1, *sold)}, NET: {12: series(2, *net)}}
    figures |= {GROSS: {12: series(3, *gross)}} if gross else {}
    figures |= {CASH: {12: series(4, *cash)}} if cash else {}
    return filing(
        number, f"{year}年年度报告", date(year, 12, 31), "FY", published=date(year + 1, 3, 20), figures=figures, **more)


def split(*parts: tuple[str, float, float], by: str = BUSINESS, months: int = 3) -> Split:
    """（哪一块, 这一期, 上年同期），亿元。"""
    return Split(by, months, sum(now for _, now, _ in parts) * 1e8, tuple(
        Part(name, now * 1e8, at, last * 1e8, (now / last - 1) * 100 if last else None)
        for at, (name, now, last) in enumerate(parts, 10)))


def regions(*parts: tuple[str, float, float]) -> Split:
    return split(*parts, by=REGION)
