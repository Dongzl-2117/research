"""公告的标题，和公司页、文章列表里摆在标题底下的那一句（research-filings-headlines）。

一份问一次模型：说的是哪件事，写进标题的括号里，「某某公告（2026年12月4日，发 130 亿美元可转债）」；底下那一句写多少钱、
什么条件、谁走谁来。美股的原文是英文，好些份连题目都没有，入库的时候标题只有哪家公司、哪一天（papers.find_eight_k）；
港股、A 股的先摆官方的题目和程序从正文里摘的一句（``updates.named``）：「认购及授予回购权之更新」看不出是什么事。

写着哪一季、哪一年的（业绩预告、经营数据、运营状况），是哪一期、哪一种由程序照官方的题目写在前面（``issue``）：「2026年
半年度业绩预告：亏 34 亿到 38 亿元」。搜「某某三季度业绩」靠它认（asked.period、asked.up_to_now）。

写好的存在 raw_meta.headline，重转的时候接着用（``put_on``）。数要在原文里找得到（``made_up``），标题不能长、不能写「宣
布」；不合格的把毛病告诉它重写一次，再不行这一份照旧，隔几天再试（llm_failures 的 headline）。

    research-filings-headlines               # 还没有中文标题的都写
    research-filings-headlines --dry-run     # 只列有哪几份，不调模型
    research-filings-headlines --show --article-id 30001   # 重写一遍给人看，不存：改了提示词先看几份

每晚查完公告以后跑（scripts/crawl-filings.sh），排在译正文前面：标题换了，译文也要重认一遍。一份 0.2 到 0.3 美分。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import replace

from researchlib import ask_chinese, citecheck, llm_batch, people
from researchlib.ask_model import FAST_EFFORT
from researchlib.config import Settings
from researchlib.db import prepare
from researchlib.failures import clear_failure, cooling_sql
from researchlib.filings.library import store
from researchlib.filings.papers import EIGHT_K, UPDATE
from researchlib.llm import LLMError, chat, llm_configured
from researchlib.mentions import CompanyMatcher, load_company_rows
from researchlib.visibility import visible_sql

KIND = "headline"
LOCK = "researchlib.filing_headline"
LIMIT = 200
# 给模型看的原文最多这么多个字母。最长的一份一万八千。
MOST = 24_000
# 标题、底下那一句多长：一个汉字算 1，字母、数字、空格算半个。手机上一行二十来个字，那一句摆五行。
TITLE, SAID = (4, 26), (24, 125)

PROMPT = """下面是{company}登在美国证监会的一份公告。给它写一个中文标题，再写一句话，摆在公司页的公告列表里。读者是做
投资的中国人，扫一眼就要知道出了什么事、多大的事。只写公告里写着的，不评论，不猜。

title：说的是哪件事。
- 写谁做了什么，不超过 24 个汉字（两个字母或者两个数字算一个）。有一个最要紧的数就带上：花多少钱买、发多少股、裁多
  少人。
- 页面上已经写着公司的名字和日子：不写「{company}」，不写哪天、第几季度，不写「宣布」「公告」「关于」，不加句号、括号、
  引号。
- 说了几件事的，写最要紧的那一件。每季都有的（派息、资本支出）和不常有的（入股别家、建厂、换人、打官司）一起说的，不
  常有的要写进标题；给自己的子公司增资是左手倒右手、升几个副总裁是平常事，都不进标题；两件差不多大的（又发优先股、又远期卖股），两件都写。

said：接在标题后面读的一两句话，60 到 110 个汉字。
- 标题里写过的不再写。从事情本身说起：什么价、占多少、什么时候、什么条件，谁走、谁接、从哪天起。最要紧的数写在前面，
  后半截在手机上看不到。
- 分清楚是还在谈、签了协议、还是已经做完了；没交割的写预计什么时候完成、还要等谁批准。
- 像讲给朋友听那样写整句：「因个人原因，2026 年 12 月 31 日离任」。不写「获任」「复任」「逾」「该」「尚待」「惯常」。
- 金融、法律的行话写它管什么用：at-the-market program 是「在市场上陆续卖股」，capped call 是「另买了封顶期权，股价到
  多少以前不摊薄」，shareholder litigation 是「股东告它」。
- 公司夸自己的话、为什么说这是好事，都不写；利息几时付、顾问解聘、股票卖给哪类机构这种手续也不写。讲人的，履历只写最
  说明问题的一两处。

两处都要：
- 数照着原文，换成中文的写法，不自己加减：$105 billion 是「1,050 亿美元」，$416 million 是「4.16 亿美元」，25 million
  shares 是「2,500 万股」，4.25 GW 是「4.25 吉瓦」。位数多的留四位：US$40,926.70 million 是「409.3 亿美元」，
  $622.91875 是「622.92 美元」。
- 用平常的说法：董事长、CEO、CFO、COO、董事会、回购、可转债、认股权证、限制性股票、每股收益、晶圆厂。
- 有通行中文名的人和公司写中文名，没有的照抄英文，人写全名，不音译。{names}
- 不写「公司」「本集团」当主语，能省就省；不写「旨在」「助力」「赋能」「标志着」。

例。原文：Acme to Acquire Globex … each Globex share will be exchanged for $31.50 in cash … a total equity value of
approximately $4.2 billion … expected to close in the first half of 2028, subject to regulatory approval … Globex, a
maker of warehouse robots, had 2026 revenue of $610 million …
{{"title": "42 亿美元现金收购 Globex",
"said": "每股付 31.50 美元现金。Globex 做仓库机器人，2026 年收入 6.1 亿美元。预计 2028 年上半年完成，要等监管批准。"}}

例。原文：Jane Roe has been elected Chief Executive Officer, effective March 1, 2028, succeeding John Doe, who will
become executive chair … Ms. Roe, 52, has led the company's cloud business since 2021 …
{{"title": "Jane Roe 接任 CEO，John Doe 改当执行董事长",
"said": "2028 年 3 月 1 日交接。Jane Roe 52 岁，2021 年起管云业务。"}}

例。原文：Approved the distribution of a $0.75 per share cash dividend, ex-dividend date March 9, 2028 … Approved
capital appropriations of approximately $4,126.70 million for capacity expansion and fab construction … Approved an
investment of no more than $200 million in Initech’s preferred stock …
{{"title": "批准 41.27 亿美元资本支出，入股 Initech",
"said": "买 Initech 的优先股，最多 2 亿美元。资本支出用来扩产、盖厂房。每股派 0.75 美元，2028 年 3 月 9 日除息。"}}

只交回一个 JSON 对象，两个键：title、said。"""
CHINESE = """下面是{company}按上市规则登的一份公告。给它写一个标题，再写一句话，摆在公司页的公告列表里。读者是做投资的
人，扫一眼就要知道出了什么事、多大的事。只写公告里写着的，不评论，不猜。

title：说的是哪件事。{issue}
- 写谁做了什么，不超过 24 个汉字（两个字母或者两个数字算一个）。有一个最要紧的数就带上：花多少钱买、发多少股、赚多少。
- 页面上已经写着公司的名字和日子：不写「{company}」，不写哪天，不写「宣布」「公告」「关于」，不加句号、括号、引号。
- 官方的题目说得绕的，照它办的事写：「认购及授予回购权之更新」是「可灵再融资，某某基金投 14 亿元」。说了几件事的，写最
  要紧的那一件。

said：接在标题后面读的一两句话，40 到 110 个汉字。
- 标题里写过的不再写。从事情本身说起：什么价、占多少、什么时候、什么条件，谁走、谁接、为什么。最要紧的数写在前面，后半
  截在手机上看不到。
- 业绩预告、快报、经营数据：写上一年同期是多少、差多少，公告自己说的原因挑最要紧的一两样，再写扣掉一次性的赚多少。写明
  是哪一年（「比 2026 年同期的」），不写「去年」「上年」。
- 买卖公司、投资：对方做什么的、作价、买完占多少。分清楚是还在谈、签了协议、还是已经做完了。
- 像讲给朋友听那样写整句，句子里有主语有动词：「外卖竞争激烈，补贴加了」。不写「录得」「按年」「同比」「该」「逾」「截
  至」「归属于上市公司股东的净利润」「旨在」「助力」「赋能」。
- 公司夸自己的话、手续、风险提示都不写。

两处都要：
- 数照着原文，上亿的写成多少亿，留两位小数：873,000 万元是「87.3 亿元」，23,300 百万元是「233 亿元」，1,222,663 千元是
  「12.23 亿元」。不自己加减。「中单位数」「低单位数」照写。
- 扣除非经常性损益写「扣掉一次性的」，归属于股东的净利润写「赚」或者「亏」。

例。原文：单位：万元 … 归属于上市公司股东的净利润：本报告期 873,000–920,000；上年同期 462,385；比上年同期增长
88.80%-98.97% … 主要系上年同期基数较低及旺季核心产品动销回暖所致 … （前面已经写着「2027年半年度业绩预告：」）
{{"title": "赚 87.3 亿到 92 亿元",
"said": "比 2026 年同期的 46.24 亿元多 88.80% 到 98.97%。同期的基数低；旺季主要产品卖得动了。"}}

例。原文：关于收购某某科技 100% 股权 … 代价为人民币 35.00 亿元 … 某某科技主要从事仓库机器人的研发 … 尚须取得监管批准 …
{{"title": "35 亿元收购某某科技全部股权", "said": "它做仓库机器人。协议签了，还要等监管批准。"}}

只交回一个 JSON 对象，两个键：title、said。"""
ISSUED = "标题前面程序已经写上「{issue}」，你接着写，不重复是哪一期、哪一种；数是从年初累计的，写上「1 到 9 月」。"
AGAIN = "\n\n上一次交回的有毛病：{wrong}。改好重新交，别的规矩照旧。"

# people.CALLED 里没有的，只在美股公告里见得到。
_NAMES = {
    "C.C. Wei": "魏哲家", "C. C. Wei": "魏哲家", "Lip-Bu Tan": "陈立武", "Greg Abel": "阿贝尔", "Lei Chen": "陈磊",
    "Jiazhen Zhao": "赵佳臻",
}
_HAN = r"[\u4e00-\u9fff]"
# 汉字和字母、数字中间空一格，上千的数带逗号，和别处的字一样；标题里拿空格断开的两截，换成逗号。
_CLOSE = re.compile(rf"(?<={_HAN})(?=[A-Za-z\d$€£¥])|(?<=[A-Za-z\d%])(?={_HAN})")
_APART = re.compile(rf"(?<={_HAN})\s+(?={_HAN})")
_THOUSANDS = re.compile(r"(?<![\d,.])\d{4,}(?=\s?多?\s?(?:[万亿元股份人家个名座]|[美欧日港]元|英镑))")
_LONG = re.compile(r"\d\d\.\d{3,}")
_NOT_IN_TITLE = re.compile(r"宣布|公告|[（）()「」《》。；]|20\d\d(?:财年|年)第[一二三四]季")


def named(body: str) -> dict[str, str]:
    """原文里写到的、有通行中文名的人：{Jensen Huang: 黄仁勋}。"""
    known = {alias: called[0] for called in people.CALLED for alias in called if alias.isascii()} | _NAMES
    return {name: chinese for name, chinese in known.items() if re.search(rf"\b{re.escape(name)}\b", body)}


def width(text: str) -> float:
    return sum(0.5 if letter.isascii() else 1 for letter in text)


# 官方的题目里写的是哪一期、哪一种。
_ISSUE = re.compile(
    r"(20\d\d年(?:前三季度|第?[首一二三四]季度|半?年?度|1-\d{1,2}月))(?:及(?:上半年|全年))?[之的]?"
    r"(?:(计提)|(?:主要)?(经营数据)|(业绩(?:预[告增减亏盈]|快报)|盈利预[告警]|客户数据)|最新|(?=：))|^(?:正面)?(盈利预[告警]|盈[警喜])")


def issue(name: str) -> str:
    """标题里排在前面的是哪一期、哪一种：「2026年半年度业绩预告：」。不是定期登的是空的。"""
    if not (found := _ISSUE.search(name)):
        return ""
    when, losses, sales, other, early = found.groups()
    return f"{when or ''}{'计提减值' if losses else sales or other or early or ''}："


def made_up(body: str, told: str, day: object = None) -> list[str]:
    """中文的公告：told 里有哪几个数是正文里没有的。表头写着「单位：万元」的，格子里的数折成亿再对。"""
    left = citecheck.unmatched_numbers(told, citecheck.passage_numbers({"text": body, "date": day}))
    if not left or not _UNITS.search(body):
        return [number.label for number in left]
    cells = [float(number.replace(",", "")) for number in _CELL.findall(body)]
    known = {f"{cell / size:.{places}f}" for cell in cells for size in (1e8, 1e5, 1e4, 1e2, 1) for places in (0, 1, 2)}
    return [number.label for number in left if re.sub(r"[^\d.]", "", number.label) not in known]


_UNITS = re.compile(r"单位[^\n。]{0,14}[元户]")
_CELL = re.compile(r"\d[\d,]*\.?\d*")


def problems(company: str, body: str, title: str, said: str, *, chinese: bool = False) -> tuple[list[str], list[str]]:
    """（非改不可的，写得不好的）。数在原文里找不到、不是中文的非改不可；长了短了、写了公司名的，重写一次还那样就算了。"""
    told = f"{title}。{said}"
    must = [f"原文里没有 {number}" for number in made_up(body, told)] if chinese else ask_chinese.wrong(
        body, told, whole=False)
    if not title or not said:
        must.append("title、said 两样都要写")
    if found := _NOT_IN_TITLE.search(title):
        must.append(f"title 里不要写「{found[0]}」")
    better = []
    if company in title:
        better.append(f"title 里不用写「{company}」")
    for name, text, (least, most) in (("title", title, TITLE), ("said", said, SAID)):
        if width(text) > most:
            better.append(f"{name} 有 {width(text):.0f} 个字，太长，不超过 {most - 2}")
        elif width(text) < least:
            better.append(f"{name} 太短，没说清楚")
        if found := _LONG.search(text):
            better.append(f"{name} 里的「{found[0]}」位数太多，小数最多留两位")
    return must, better


def ask(settings: Settings, company: str, body: str, usage: dict, *, called: str | None = None) -> dict[str, str]:
    """问一次，有毛病的再问一次。两次都有非改不可的毛病，抛 ``LLMError``。called：港股、A 股的公告官方叫什么。"""
    if called is None:
        names = "、".join(f"{name} 是{chinese}" for name, chinese in named(body).items())
        prompt = PROMPT.format(company=company, names=f"这一份里 {names}。" if names else "")
    else:
        before = issue(called)
        prompt = CHINESE.format(company=company, issue=ISSUED.format(issue=before) if before else "")
        body = f"官方的题目：{called}\n\n{body}"
    light = replace(settings, llm_effort=FAST_EFFORT.get(settings.llm_provider, settings.llm_effort))
    note = ""
    for last in (False, True):
        reply, _model = chat(light, [
            {"role": "system", "content": prompt + note}, {"role": "user", "content": body[:MOST]},
        ], usage=usage, json_object=True)
        found = _read(reply)
        must, better = problems(company, body, **found, chinese=called is not None)
        if not must and (last or not better):
            return found
        note = AGAIN.format(wrong="；".join((*must, *better)))
    raise LLMError("；".join(must))


def _read(reply: str) -> dict[str, str]:
    try:
        data = json.loads(reply)
    except ValueError:
        data = {}
    data = data if isinstance(data, dict) else {}
    title, said = (" ".join(_CLOSE.sub(" ", str(data.get(name) or "")).split()) for name in ("title", "said"))
    title, said = (_THOUSANDS.sub(lambda found: f"{int(found[0]):,}", text) for text in (title, said))
    title, said = _APART.sub("，", title), _APART.sub("", said)
    return {"title": title.rstrip("。"), "said": f"{said.rstrip('。')}。" if said else ""}


def put_on(title: str, meta: dict, headline: Mapping[str, str] | None) -> tuple[str, dict]:
    """标题的括号里写上是哪件事，换下官方的题目；列表里摆写好的那一句。还没写过的照旧。"""
    if not headline:
        return title, meta
    found = _DATED.match(title)
    day, called = found.groups() if found else (title.removesuffix("）"), "")
    return (f"{day}，{issue(called)}{headline['title']}）",
            {**meta, "lead": headline["said"], "headline": dict(headline)})


_DATED = re.compile(r"^(.*?（20\d\d年\d+月\d+日)，?(.*)）$", re.S)


def save(conn, article_id: int, headline: Mapping[str, str], matcher: CompanyMatcher | None = None) -> str:
    """换上写好的标题，返回新标题。不提交。"""
    row = conn.execute(
        "SELECT source_id, external_id, title, published_at, body_md, raw_meta FROM articles WHERE id = %s FOR UPDATE",
        (article_id,)).fetchone()
    title, meta = put_on(row["title"], row["raw_meta"], headline)
    store(conn, row["source_id"], matcher or CompanyMatcher(load_company_rows(conn)), external_id=row["external_id"],
          title=title, published_at=row["published_at"], body_md=row["body_md"], meta=meta)
    return title


def waiting(conn, limit: int, only: Sequence[int] = ()) -> list[dict]:
    """标题还没写的，新登的在前。only：点名要重写的这几份。"""
    chosen = "a.id = ANY(%s)" if only else f"a.raw_meta -> 'headline' IS NULL AND {cooling_sql(KIND, 'a.id')}"
    return conn.execute(
        f"""
        SELECT a.id, a.title, a.body_md, a.raw_meta ->> 'company' AS company, a.raw_meta ->> 'paper' AS paper
        FROM articles a JOIN sources s ON s.id = a.source_id AND s.enabled
        WHERE a.raw_meta ->> 'paper' IN ('{EIGHT_K}', '{UPDATE}') AND {visible_sql("a")} AND {chosen}
        ORDER BY a.published_at DESC, a.id DESC LIMIT %s
        """,
        (*([list(only)] if only else []), limit)).fetchall()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="给公告写标题和列表里那一句（调模型，一份 0.2 到 0.3 美分）")
    parser.add_argument("--limit", type=int, default=LIMIT, help=f"一次最多写几份，默认 {LIMIT}")
    parser.add_argument("--article-id", type=int, action="append", default=[], help="点名重写这一份，可重复")
    parser.add_argument("--dry-run", action="store_true", help="只列有哪几份，不调模型")
    parser.add_argument("--show", action="store_true", help="只印不存：改了提示词先看几份")
    llm_batch.add_arguments(parser, "写")
    args = parser.parse_args(argv)
    llm_batch.check_arguments(args)
    settings = Settings.from_env()
    conn = prepare(settings)
    try:
        jobs = waiting(conn, max(args.limit, 0), args.article_id)
        matcher = CompanyMatcher(load_company_rows(conn))
    finally:
        conn.close()
    print(f"{len(jobs)} 份公告{'要重写' if args.article_id else '还没写标题'}")
    if args.dry_run or not jobs:
        for job in jobs:
            print(f"{job['id']} {job['title']}")
        return 0
    if not llm_configured(settings):
        print("没有可用的模型凭证，先照旧")
        return 0

    def handle(conn, job: dict, usage: dict) -> str:
        conn.commit()  # 等模型的时候不占着事务
        called = None if job["paper"] == EIGHT_K else (_DATED.match(job["title"]) or ["", "", job["title"]])[2]
        found = ask(settings, job["company"], job["body_md"], usage, called=called)
        if not args.show:
            save(conn, job["id"], found, matcher)
            clear_failure(conn, KIND, job["id"])
            conn.commit()
        return f"{found['title']} ｜ {found['said']}"

    workers, off_peak = llm_batch.resolve(settings, args, "写")
    report = llm_batch.run(settings, jobs, handle, kind=KIND, lock_name=LOCK, verb="写", workers=workers,
                           off_peak=off_peak, record_failures=not args.show)
    print(f"写好 {report['done']} 份，没写成 {report['failed']} 份{llm_batch.tail(report, '写')}")
    return llm_batch.exit_code(report, "写", fail_empty=args.fail_empty)


if __name__ == "__main__":
    sys.exit(main())
