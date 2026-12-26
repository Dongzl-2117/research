"""请 AI 读完：在库里多找一些原文，模型在后台分批读，挑出讲得最透的几处排好，每一处都是原文，开头两三句回答。

流程：
1. 页面交上来以后，立刻做一次检索，把相关原文段落存进 llm_answers（status=running）就回，不在一个请求里干等
   （Cloudflare 大约 100 秒就会断开）。搜索页上照样列着搜到的原文，最上面写走到哪一步，自己隔几秒来问。
   每次提问都落到一种问法（ask_forms）：点的是现成的问法、按天页或文章页上的按钮就是那一种，自己打的、接口和 MCP
   交来的一句话由 ask_gather.recognise 认。
2. 后台任务先让模型给问题里的词补同义说法（「护城河」→「壁垒」「竞争优势」），再列出回答要找的几个要点
   （每条一句话，各自按意思找一遍），用扩充后的词和要点重新检索，这次取得更多更全。
3. ``compose``：资料一次读不完就分批读（各批同时读），每批挑出最该读的几条；挑出来的整段再请模型选几处、按道理的
   先后排好，开头写两三句直接回答；排好以后从头看一遍，开头几句拿选中的原文核对。原文由程序照着句号抄（ask_arrange）。
   文章页上选中一句来问的（ask_forms.NOTE_FORMS）不排原文，一次写完几句话。
   读到第几批随时写进 llm_answers（stats.progress），页面轮询时先显示。
   提问时选了快答（``ask_model`` 的 depth=fast）就只取最相关的、一次读得完的那些，不分批、不从头看第二遍。
4. 写回 answer、citations、stats.arranged，status=done。出错时 status=error、清掉半截回答，页面上可以再来一遍。

没有可用的 LLM 凭证时只给原文段落，不存记录，也不在两个提供方之间自动切换。
默认是 Grok OAuth；``RESEARCH_LLM_PROVIDER=deepseek`` 时要 DeepSeek 的 key。
全站最近 24 小时问满 ASK_DAILY_LIMIT 次、或同时在整合的满 ASK_RUNNING_LIMIT 个时，也只给原文段落，
不存记录（见 over_quota）。文章页上选中一句来问的（ask_forms.NOTE_FORMS）、维护时试写的（unlisted）各另算次数；
前一种也另有两路写。
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import asdict, fields, replace
from datetime import date, datetime
from zoneinfo import ZoneInfo

from psycopg.types.json import Jsonb

from researchlib import (
    ask_arrange,
    ask_chinese,
    ask_filings,
    ask_forms,
    ask_gather,
    ask_picks,
    ask_quotes,
    ask_sources,
    ask_style,
    bylines,
    embeddings,
    quote_blocks,
    speakers,
)
from researchlib.ask_model import FAST_EFFORT, AskModel, default_choice, stored_choice
from researchlib.ask_model import apply as apply_model
from researchlib.citecheck import check_answer
from researchlib.config import Settings
from researchlib.filings import CALL, PROSPECTUS, RELATIONS, TALK, UPDATE, on_request, series, title_parts
from researchlib.filings.accounts import FIGURES
from researchlib.llm import EmptyReply, LLMError, LLMUnavailable, chat, llm_configured, missing_credential_text
from researchlib.retrieval import ASPECTS_KEY, MAX_ASPECTS, Retrieval, analyze, cited_numbers
from researchlib.sources import OFFICIAL_KINDS
from researchlib.web.present import format_date
from researchlib.web.queries import Scope

logger = logging.getLogger("researchlib.ask")

# 资料里有公司财报时接在说明后面。前一份给写在句子旁边的几种，后一份给挑原文、排原文的两步。
FILING_RULES = """

资料里作者写作「公司财报」的，是公司在交易所发布的财报原文，由程序转成文字：
- 数字当事实写，带上是哪家公司、哪一期、什么口径（季度、半年、全年，调整前后，重列）；
  公司对自己业务和前景的说法，写明是公司说的。
- 表格的单位写在表名的括号里（「人民币千元」「人民币百万元」）。换算成亿元按它算，保留一到两位小数；
  看不到单位的照抄原数。
- 作者的说法和财报的数对不上时，两边都写，各带出处。"""
# 资料里有英文财报（美股）时接这一条。
FILING_ENGLISH = (
    "\n- 英文财报里〔〕中的中文是程序配的对照词，只帮你读，不是公司写的，摘原话时去掉。跟在金额后面的是它的单位："
    "「$1,412〔百万美元〕」是 14.12 亿美元。")
_ENGLISH = re.compile(r"[A-Za-z]〔[一-鿿、]+〕")
# 财报以外的几种文件，资料里有哪一种就接哪一条（filings.series）。
_SPOKEN = (
    "\n- 《……业绩电话会》《……管理层访谈》是逐字稿。节名写的是谁来提问、问了什么，下面的话是公司管理层当面答的，"
    "写明是管理层说的，别写成提问的那位分析师说的。")
PAPER_RULES = {
    CALL: _SPOKEN,
    TALK: _SPOKEN,
    RELATIONS: "\n- 《……投资者问答》是公司答投资者的话，节名是问的那一句。",
    PROSPECTUS: "\n- 《……招股书》是上市那时候写的，里面的数、份额、对手都是那几年的，用到时写明是哪一年。",
    UPDATE: "\n- 《……公告》是公司在两份财报中间自己登的，说的是登出来那天的事，用到时写明是哪天。",
}
FILING_PICKS = """

资料里作者写作「公司财报」的，是公司在交易所发布的财报原文，由程序转成文字。公司自己讲清楚钱怎么赚来、为什么变了的
那几句可以选；从表格转来的一行行数字，读者读不出道理，不选。他问的就是哪个数的，取写着它的那几行，连着上年同期的。
对手是谁、凭什么赢、往哪走，公司说得具体的也可以选：点了对手的名，说了和别家不一样在哪里。公司写的风险，他问到风险、要挑毛病的才选，
选写明是哪一种、会怎么伤到它的。他问的就是这几样的，财报里说得最具体的那一处一定摆出来。
他问一个数为什么变，公司只报了数、没写原因的，照样取写着它的那几行，开头写明变了多少，财报没有写原因；表里写着
「主要原因」的，连它一起取。作者讲这一行、讲同行为什么这样变的，也可以选，开头说清楚讲的是同行。
写到公司对自己业务和前景的说法，写明是公司说的。
同一个意思，几位作者讲过的，选作者讲的；公司说出了作者没讲到的，接在作者那一处后面。英文财报页面上会配好中文，一页最多两处。
他问一个数为什么跌（为什么涨也一样），早先一份财报写着跌的原因，最近一份里它已经涨回来了的：两份各取一处，都是写着变了
多少、为什么变的那几句，不受「一页最多两处」管。开头第一句先说最近一季已经涨了、因为什么，再说早先哪一季为什么跌。
他没说哪个地区、哪块业务的，取讲整个公司的那一处（合并的，Consolidated）。只讲一个地区的，拿来说明原因可以，
不能当成整个公司的数。
「竞争激烈」「成本上涨会影响利润」「管理层会持续投入」这种哪家公司的财报里都有的话，不选。"""
# 从头看的那一步也要写，不然它嫌最近那一处「和问的反着」，删掉。
FILING_CHECK = """
同一家公司的两份财报，早先一份讲那个数为什么跌，最近一份说它已经涨了（或者反过来），两处都留着。"""
# 资料里带着公司自己的利润表时（ask_books）再接这一条：讲懂、放在一起比、挑毛病。
BOOKS_PICKS = """
题头写着「公司自己的利润表」的不受上面这几条管，也不算「只有数字」。它是从收入一行一行减到净利润的原表。
讲钱从哪里来的那一组，最后一处从这张表里取：挨着的几行，从收入取到减出来的那个利润（例如「经营利润」）为止，
让读者自己加减得出来，也看得见作者说的那笔钱占了多少。例如示例里青石洗衣还有这一条资料：
[23] 公司财报 · 2026-03-20 · 《青石洗衣2025年年度报告》 · 公司自己的利润表
1｜（单位：万元）
2｜营业收入：2025年 31,000；2024年 25,000
3｜门店房租、水电和机器：2025年 21,460；2024年 17,800
4｜修理队和总部：2025年 1,740；2024年 1,500
5｜经营利润：2025年 7,800；2024年 5,700
6｜所得税：2025年 1,950；2024年 1,425
7｜净利润：2025年 5,850；2024年 4,275
就在「省下两个店员的工资」那一组的 picks 最后加上 {"n": 23, "from": 2, "to": 5, "key": ""}。
一家公司整页只放一处；放在一起比的两家都有表，就各放一处，挨着放，取一样的几行。那一组讲的道理在表里一点都看不出来的
才不放。有全年的表就用全年的，季度的只在没有全年的时候用。
开头写到金额，用表里的，换算成亿元，写明是哪一年。作者文章里的约数和表里的对不上，信表里的。
开头说利润从哪里来，先拿这几行除一除：作者说赚的就是某一笔钱，表里它只占利润的一半，就写「一半的利润来自……」。"""
BOOKS_CHECK = """
从「公司自己的利润表」取的几行，是给同一组前面那处原文算账用的，不按「只有数字」去掉：
前面讲的道理在这几行里看得见就留着，一点都看不见的才去掉。
开头说利润从哪里来的那一句，拿这几行除一除：说成全靠某一笔钱，这里只占一半的，算说满了，改成占多少，写「一半」「三成」这样的约数。"""
# 问的就是财报这份文件的（ask_gather._with_filings），带的是它自己报的主要数字，换成这两条：先看这一期的账，再看
# 为什么变。
FIGURES_PICKS = """
他问的就是财报这份文件。题头写着「这一期的主要数字」的，是公司自己报的收入和利润。第一组第一处从里面取挨着的几行（写成句子的
取那几句，收入和利润分在两段里的各取一句，算一处），让读者先看到这一期收了多少、赚了多少、比上年同期变了多少，最多十行。
问一份的整页只放一处，问几份的一份最多一处。
别的几处都选讲为什么变的：公司自己说原因的那几句，作者怎么看这一期的那几段。
开头写到金额，用它的，换算成亿元，写明是哪一期，比上年同期多了还是少了。"""
FIGURES_CHECK = """
题头写着「这一期的主要数字」的，是他点名要看的那份财报报的收入和利润，留着，不算只有数字的。"""

# 资料里有采访时接在说明后面（题头的写法见 ask_sources.byline）。挑原文、排原文的两步多一条选谁的。
GUEST_RULES = """

资料里有采访。题头写「王小明（李四 访谈）」的，是李四去采访，说话的是受访的王小明；写「李四 访谈 王小明」的，
两个人的话都有，问话是李四的，回答是王小明的。交代是谁的看法，写说这句话的人：王小明讲自己公司凭什么赢，写「王小明说」，
不能写成李四的看法。"""
GUEST_PICKS = GUEST_RULES + """
题目点了李四的名，问李四怎么看的，选李四自己写的、自己说的，不选王小明说的。
没有点名的，受访的人把生意讲得透，照样选。"""
GUEST_CHECK = """
题头写「王小明（李四 访谈）」的，说话的是受访的王小明。开头、小标题把它写成李四的看法的，改成王小明说的。"""

# 资料里有作者整段引来的话时接在说明后面（行首的写法见 quote_blocks.noted）。
QUOTED_RULES = """

有的句子前面标着〔文中引自 Bloomberg〕〔文中引用〕：那是题头那位作者在文章里引来的别人的话，像媒体的报道、公司高管在
电话会上说的。是谁说的，多半写在它前面一句（「CFO 在电话会上说：」）。交代是谁的看法，写说这句话的人，
不能写成作者的看法。"""
QUOTED_PICKS = QUOTED_RULES + """
题目问作者怎么看的，选他自己写的那几句，不选他引来的。别的题目，引来的把生意讲得透，照样选，
前面写着是谁说的那一句一起选上。"""
QUOTED_CHECK = """
标着〔文中引自 Bloomberg〕〔文中引用〕的句子，是作者引来的别人的话。开头、小标题把它写成作者的看法的，
改成说这句话的人说的。"""

EXPAND_PROMPT = """你在帮一个投资研究库做检索。把用户问题里的检索词扩成库里文章可能用的别的说法，
再列出回答要在资料里找的要点。
只输出一个 JSON 对象，不要输出别的文字：
{"同义": {"原词": ["别的说法1", "别的说法2"]}, "补充": ["问题隐含但没写出来的关键词"], "要点": ["要找的内容，一句话"]}
要求：
- 「原词」只能从给出的检索词里选，每个原词最多 4 个别的说法，中文为主，必要时加英文。
- 「补充」最多 6 个，例如问题在问「低价电商」时补上具体公司名。每个词不超过 12 个字。
- 「要点」2～4 条，每条一句话、不超过 30 个字：完整回答这个问题，资料里要讲到哪几方面，用文章里会出现的说法写，
  例如问一家公司的商业模式，就写它靠什么收入、成本和费用怎么控制、凭什么比对手有优势。不写结论，不编数字。
- 不要解释。"""

def _env_count(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    return int(raw) if raw.isdigit() else default


# 一次交给模型的资料上限（字）。超过就分批摘录再汇总。
# 容器经 Colima 转发到 DeepSeek 时，请求体超过约 150KB（约 5 万汉字）会被断开；单次请求留在这以下。
SINGLE_CALL_CHARS = 40000
# 挑出来的几十条连前后文，一共给排的那一步这么多字。快答没有挑过，给到一次读得完为止。
ARRANGE_CHARS = 60_000
# 选中的几处原来没带前后文的，再补上给读者点开看，一共最多这么多字。
CONTEXT_CHARS = 12_000
BATCH_CHARS = 36000
# 同时写几篇。
WRITERS = 2
# 一篇分批读资料时几批同时读。以前经 mini 上 en1 TCP 转发，4 路并发 TLS 易触发 DECRYPTION_FAILED，默认只开 2 路：
# 240 段分 6 批要读 3 轮，每轮都要等最慢的那批想完（思考开到最深，一批一两分钟），整合要 8～9 分钟。
# 11-08 起识图在同一台机器上 20～40 路同时认、没有失败，llm.chat 碰上断线也会自己重发，所以默认 6 路，一轮读完。
# 问库用自己的一份并发上限（_MAP_SLOT），不占摘要、观点、识图共用的 RESEARCH_LLM_CONCURRENCY。可用 ASK_MAP_WORKERS 改。
# 同时写的两篇各有各的几路：12-24 以前合用 6 路，两篇十四批挤在一起，排队的时间也算进那三分钟，#107、#108 丢了三批。
MAP_WORKERS = max(1, int(os.environ.get("ASK_MAP_WORKERS", "6") or "6"))
_MAP_SLOT = threading.BoundedSemaphore(MAP_WORKERS * WRITERS)
# 分批摘录的三道限。12-14 Zhilin 同意「每批摘录加 token 上限和 3 分钟超时，超时按读取失败处理；
# 摘录降档，汇总保持高档」。
# 11-16 #32：六批里一批想了约 55 万 token，光摘录 23 分钟，整条 26.5 分钟；常态全读 6 到 9 分钟，慢在摘录加最深思考。
# ASK_MAP_EFFORT：摘录用的思考强度，只往低换、不往高换（选了 low 的照旧 low）；空串或那家没有这一档就不换。
# ASK_MAP_MAX_TOKENS：摘录一次最多输出多少 token（含思考）；正文被思考挤空时 llm.chat 自己加一次额度。0 不设。
# ASK_MAP_TIMEOUT_S：一批从开始读算起最多等多少秒，到点没交回的按读取失败处理，回答里照常注明哪批没读到。
# 到点的那次请求不会被掐断，在后台跑到 token 上限为止（钱照花，结果不用），所以上限和超时要一起设。0 不设。
# ASK_MAP_AGAIN_S：没读到的几批（超时、出错、编号全错）换最低一档的思考再读一遍，最多等多少秒，0 不再读。
# 要讲的分成几样的，一样一批（_by_step）：丢一批就是丢一样，#107 讲开市客，少的就是讲对手的那一样。
MAP_EFFORT = (os.environ.get("ASK_MAP_EFFORT", "high") or "").strip().lower()
MAP_MAX_TOKENS = _env_count("ASK_MAP_MAX_TOKENS", 32768)
MAP_TIMEOUT_S = _env_count("ASK_MAP_TIMEOUT_S", 180)
MAP_AGAIN_S = _env_count("ASK_MAP_AGAIN_S", 90)
# 排原文、写回答那一步最多输出多少 token（含思考）。最深思考平常三万到六万；12-23 有一次把 39 万全用来想，正文一个字
# 没写，等了 20 分钟报错。想到这个数还没写出来，就换摘录那一档再要一次（_asked）。
WRITE_MAX_TOKENS = 131072
# 从头看的那一步最多输出多少 token（含思考）。平常一万五到两万五；12-24「讲懂开市客」#116 想到 32768 被截断，
# 交回来半截 JSON，等于没看。
CHECK_MAX_TOKENS = 65536
# 一处都没选出来时的回答。
NOTHING = "库里没有谈到这件事。"
# 半截回答写回数据库的最短间隔（秒）。页面每 2 秒左右轮询一次。
PROGRESS_EVERY = 1.5
_JSON = re.compile(r"\{.*\}", re.S)

_executor = ThreadPoolExecutor(max_workers=WRITERS, thread_name_prefix="ask")
# 文章页上选中一句来问的几十秒就写完。和整篇的排在一起，前面两篇正在写的时候，读者选一句要等五分钟。
_note_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="ask-note")
_inline_lock = threading.Lock()
# 这个进程里排着队或正在整合的回答 id（审核 R3）：同一个 id 不交给后台两次，排队的也不会被 expire_stale_answers
# 当成卡住。这是进程级的调度表（和 _executor 一样），不是某一次请求的中间结果。
_active: set[int] = set()
_active_lock = threading.Lock()
# 页面提交问题时带的 request_id（审核 F2）：网页超时后重发同一个，按它认出已经登记过的，不再整合第二遍。
_REQUEST_ID = re.compile(r"^[A-Za-z0-9_-]{8,64}$")


# 问一次模型要跑几分钟（DeepSeek 最深思考 11-09 实测一次 0.14～0.29 美元；默认的 Grok OAuth 走订阅，额度没公布），
# 网站没设站长邮箱时不用登录，设了也只有一道邮箱门（site_gate），所以按全站限次数：
# 最近 24 小时最多登记 ASK_DAILY_LIMIT 次（默认 30，0 不限；10-21 到 11-09 问得最多的一天 21 次，多半是调试时的重试），
# 同时在整合的（含排队）最多 ASK_RUNNING_LIMIT 个（默认 4：后台两路在跑、两个在等；
# 再往后排的要等十几分钟；排着队的不会被 expire_stale_answers 当成卡住，见 _active）。
DAILY_LIMIT = _env_count("ASK_DAILY_LIMIT", 30)
RUNNING_LIMIT = _env_count("ASK_RUNNING_LIMIT", 4)
# 文章页上选中一句来问的，一次不到一美分，读一篇可能问好几句，次数另算。
NOTE_DAILY_LIMIT = _env_count("ASK_NOTE_DAILY_LIMIT", 100)
# 维护时试写的（unlisted），另算次数，不占读者的。12-22 夜里调写法试了二十几次，读者那天只剩七八次。
TRIAL_DAILY_LIMIT = _env_count("ASK_TRIAL_DAILY_LIMIT", 40)
# JSON 接口 wait=true 最多等这么久（秒）。Cloudflare 回源超过 100 秒就断开（524），调用方连回答编号都拿不到。
WAIT_SECONDS = 80


def _passage_dict(
    index: int, passage, sources_by_id: dict, zone: str, voice: tuple[str, bool] = ("", False), column: str = "",
) -> dict:
    """voice 是采访里谁说的（speakers.told_by），column 是另成一栏的那一栏的名字（bylines）。"""
    source = sources_by_id.get(passage.source_id)
    return {
        "n": index,
        "article_id": passage.article_id,
        "ord": passage.ord,
        "title": passage.title,
        "heading": passage.heading,
        "text": passage.body,
        "source_id": passage.source_id,
        "source": source.name if source else passage.source_id,
        "author": source.author if source else "",
        "column": column,
        # 受访的人说的写他是谁；alone 是这一段里作者没说话。
        "guest": voice[0],
        "alone": voice[1],
        "official": source is not None and source.kind in OFFICIAL_KINDS,
        "date": format_date(passage.published_at, zone),
        "url": passage.url,
        "lang": passage.lang,
        "matched": list(passage.matched or []),
        # 同一篇里紧挨着的上下文，只交给模型读，不单独编号。
        "before": passage.before,
        "after": passage.after,
        "semantic": passage.semantic_hit,
        "books": passage.books,
    }


def _said_by(passages: list[dict], guests: str, quoted: str) -> str:
    """资料里有采访的、有作者整段引来的话的，各接上一条：谁说的写谁。"""
    return "".join(
        rule for name, rule in (("guest", guests), ("quoted", quoted)) if any(item.get(name) for item in passages))


def _source_rules(passages: list[dict]) -> str:
    """资料里有公司财报、有采访、有引来的话时接在说明后面的几条，没有是空的。写在句子旁边的几种用。"""
    others = _said_by(passages, GUEST_RULES, QUOTED_RULES)
    filings = [item for item in passages if item.get("official")]
    if not filings:
        return others
    english = FILING_ENGLISH if any(_ENGLISH.search(item["text"]) for item in filings) else ""
    return others + FILING_RULES + english + _paper_rules(filings)


def _source_picks(passages: list[dict]) -> str:
    """同上，挑原文、排原文的两步用。"""
    others = _said_by(passages, GUEST_PICKS, QUOTED_PICKS)
    filings = [item for item in passages if item.get("official")]
    return others + (FILING_PICKS + _paper_rules(filings) if filings else "")


def _paper_rules(filings: list[dict]) -> str:
    kinds = {(series(item.get("title") or "") or ("", ""))[1] for item in filings}
    return "".join(dict.fromkeys(rule for kind, rule in PAPER_RULES.items() if kind in kinds))


def _passages(conn, found: Retrieval, sources, settings: Settings, *, chronological: bool = True) -> list[dict]:
    """编上号的资料，按时间排：前后变化、最近的数看得出来。登记时先列给读者看的按相关度排。"""
    sources_by_id = {source.id: source for source in sources}
    items = list(found.passages)
    if chronological:
        items.sort(key=lambda p: (p.published_at is None, p.published_at, p.article_id, p.ord))
    voices = speakers.told_by(conn, [(passage.article_id, [passage.body]) for passage in items], sources)
    columns = bylines.names(conn, [passage.article_id for passage in items])
    out = [
        _passage_dict(
            index, passage, sources_by_id, settings.display_timezone, voice, columns.get(passage.article_id, "")
        )
        for index, (passage, voice) in enumerate(zip(items, voices, strict=True), start=1)
    ]
    _mark_quoted(conn, out)
    return out


def _mark_quoted(conn, items: list[dict]) -> None:
    """哪几行是作者引来的（quote_blocks.marks），连前后文一起认。补过前后文的再认一遍。"""
    whole = ["\n".join(item[part] for part in ("before", "text", "after") if item.get(part)) for item in items]
    found = quote_blocks.marks(conn, [(item["article_id"], text) for item, text in zip(items, whole, strict=True)])
    for item, quoted in zip(items, found, strict=True):
        item["quoted"] = quoted


def _material(passages: list[dict]) -> str:
    blocks = []
    for item in passages:
        head = f"[{item['n']}] 《{item['title']}》 {ask_sources.byline(item)} · {item['source']} · {item['date']}"
        if item["heading"]:
            head += f" · 章节：{item['heading']}"
        before, body, after = (_with_marks(item, part) for part in ("before", "text", "after"))
        if before:
            body = f"（上文）{before}\n（命中段）{body}"
        if after:
            body = f"{body}\n（下文）{after}"
        blocks.append(head + "\n" + body)
    return "\n\n".join(blocks) if blocks else "（没有召回到资料）"


def _with_marks(item: dict, part: str) -> str:
    """这一条的正文或者前后文，作者引来的几行行首写明引自哪里。"""
    text = item.get(part) or ""
    if not (found := item.get("quoted")):
        return text
    return "\n".join(quote_blocks.noted(line, found) + line for line in text.split("\n"))


def _size(item: dict) -> int:
    return len(item["text"]) + len(item.get("before") or "") + len(item.get("after") or "") + 80


def _batches(passages: list[dict], limit: int) -> list[list[dict]]:
    """照原来的先后（日期）分，一批不超过 limit 个字。"""
    batches: list[list[dict]] = []
    current: list[dict] = []
    used = 0
    for item in passages:
        size = _size(item)
        if current and used + size > limit:
            batches.append(current)
            current, used = [], 0
        current.append(item)
        used += size
    if current:
        batches.append(current)
    return batches


def _by_step(
    passages: list[dict], limit: int, near: list[tuple[str, list[int]]],
) -> list[tuple[str, list[dict]]]:
    """一样一批：[(先挑哪一样, 资料)]。near 是 ask_gather.nearest，空的、剩下没分到的按日期分，先挑哪一样是空的。"""
    by_number = {item["n"]: item for item in passages}
    sizes = {number: _size(item) for number, item in by_number.items()}
    shares = ask_picks.shares([order for _step, order in near], sizes, limit)
    shared = {number for share in shares for number in share}
    rest = [item for item in passages if item["n"] not in shared]
    return [
        *((step, [by_number[number] for number in sorted(share)])
          for (step, _order), share in zip(near, shares, strict=True) if share),
        *(("", batch) for batch in _batches(rest, limit)),
    ]


def _map_settings(settings: Settings | None) -> Settings | None:
    """摘录用的 Settings：思考强度按 MAP_EFFORT 往低换，汇总那一步照旧用传进来的。"""
    from researchlib.ask_model import EFFORTS

    if settings is None:
        return settings
    order = EFFORTS.get(settings.llm_provider, ())
    if not MAP_EFFORT or MAP_EFFORT not in order:
        return settings
    current = settings.llm_effort or order[-1]
    if current in order and order.index(MAP_EFFORT) >= order.index(current):
        return settings
    return replace(settings, llm_effort=MAP_EFFORT)


def _lightest(settings: Settings | None) -> Settings | None:
    """最低一档的思考：没读到的那几批再读一遍时用。"""
    from researchlib.ask_model import EFFORTS

    order = EFFORTS.get(settings.llm_provider, ()) if settings is not None else ()
    return replace(settings, llm_effort=order[0]) if order else settings


def _read_batches(
    settings: Settings,
    batches: list[list[dict]],
    systems: list[str],
    lead: str,
    *,
    accept: Callable[[str, list[dict]], str | None],
    usage: dict,
    report: dict | None,
    tell: Callable[[dict], None],
) -> list[str | None]:
    """分批读资料，几批同时读，每批交回一份摘录。读了、没有相关内容的是「无」；没读到的（出错、超时、编号全错）换最低一档的
    思考再读一遍（MAP_AGAIN_S），还是没有的是 None。

    全部没读到才报错。systems 是每一批的说明，lead 是资料前面那几行（问题或题目）；accept 看交回来的能不能用，
    按上面三种交回。用掉的 token 加进 usage；report 记下分了几批、读了多久、哪几批超过时间、哪几批读了第二遍、最后还缺
    哪几批。
    """
    map_settings = _map_settings(settings)
    notes: list[str | None] = [None] * len(batches)
    timed_out: set[int] = set()

    def extract(index: int, chosen: Settings | None, began: dict[int, float]) -> tuple[str | None, dict]:
        began[index] = time.monotonic()
        spent: dict = {}
        try:
            text, _model = chat(
                chosen,
                [
                    {"role": "system", "content": systems[index]},
                    {"role": "user", "content": f"{lead}\n\n资料：\n{_material(batches[index])}"},
                ],
                usage=spent,
                slot=_MAP_SLOT,
                exact_max_tokens=MAP_MAX_TOKENS or None,
            )
        except LLMError as exc:
            logger.warning("分批摘录第 %s 批失败：%s", index + 1, exc)
            return None, spent
        return accept(text.strip(), batches[index]), spent

    def read(indexes: Iterable[int], chosen: Settings | None, limit: int) -> None:
        """读这几批，读到的放进 notes。等了 limit 秒还没交回来的不再等，0 是一直等。"""
        began: dict[int, float] = {}
        # 不用 with：with 退出时要等所有线程结束，超时的那批就白设了。到点的不再等，线程在后台自己收尾。
        pool = ThreadPoolExecutor(max_workers=MAP_WORKERS, thread_name_prefix="ask-map")
        try:
            futures = {pool.submit(extract, index, chosen, began): index for index in indexes}
            pending = set(futures)
            while pending:
                finished, pending = wait(pending, timeout=1.0, return_when=FIRST_COMPLETED)
                for future in finished:
                    notes[futures[future]], spent = future.result()
                    for name, value in spent.items():
                        usage[name] = usage.get(name, 0) + value
                    if notes[futures[future]] is not None:
                        done = sum(note is not None for note in notes)
                        tell({"stage": "reading", "done": done, "total": len(batches)})
                now = time.monotonic()
                late = {future for future in pending if limit and now - began.get(futures[future], now) > limit}
                pending -= late
                for index in sorted(futures[future] for future in late):
                    timed_out.add(index + 1)
                    logger.warning("分批摘录第 %s 批超过 %s 秒，不等了", index + 1, limit)
        finally:
            pool.shutdown(wait=False, cancel_futures=True)

    reading = time.monotonic()
    tell({"stage": "reading", "done": 0, "total": len(batches)})
    read(range(len(batches)), map_settings, MAP_TIMEOUT_S)
    missing = [index for index, note in enumerate(notes) if note is None]
    # 每一批都是出错的，多半是余额或者接口的事，再读一遍也一样。
    if missing and MAP_AGAIN_S and (timed_out or len(missing) < len(batches)):
        read(missing, _lightest(map_settings), MAP_AGAIN_S)
        if report is not None:
            report["read_again"] = [index + 1 for index in missing]
    failed = [index for index, excerpt in enumerate(notes, start=1) if excerpt is None]
    if report is not None:
        report["batches"] = len(batches)
        report["read_s"] = round(time.monotonic() - reading, 2)
        report["timed_out_batches"] = sorted(timed_out)
        report["map_effort"] = getattr(map_settings, "llm_effort", "") or ""
        report["failed_batches"] = failed
        report["unread_citations"] = [item["n"] for index in failed for item in batches[index - 1]]
    if batches and len(failed) == len(batches):
        extra = f"（其中 {len(timed_out)} 批超过 {MAP_TIMEOUT_S} 秒）" if timed_out else ""
        raise LLMError(f"分 {len(batches)} 批读资料，每一批都失败了{extra}")
    return notes


def _asked(settings: Settings, messages: list[dict], report: dict, **options) -> tuple[str, str]:
    """要一次回话，返回 (正文, 模型名)。思考把输出额度用完、正文一个字没有的，换低一档（MAP_EFFORT）再要一次，
    report["lighter"] 记下换到哪一档；已经是低档的照常报错。
    """
    try:
        return chat(settings, messages, **options)
    except EmptyReply:
        lighter = _map_settings(settings)
        if lighter is settings:
            raise
        logger.warning("思考把额度用完了，换 %s 档再要一次", lighter.llm_effort)
        report["lighter"] = lighter.llm_effort
        return chat(lighter, messages, **options)


def _write(
    settings: Settings, messages: list[dict], *, usage: dict, report: dict, tell: Callable[[dict], None], live: bool,
) -> tuple[str, str]:
    """一口气写完，返回 (回答, 模型名)。live 时边写边报。"""
    tell({"stage": "writing"})
    return _asked(
        settings, messages, report, usage=usage, exact_max_tokens=WRITE_MAX_TOKENS,
        on_text=(lambda text: tell({"stage": "writing", "text": text})) if live else None,
    )


def compose(
    settings: Settings,
    form: dict,
    passages: list[dict],
    authors: Iterable[str],
    report: dict,
    *,
    widen: Callable[[list[dict], int], None],
    nearest: Callable[[list[dict]], list[tuple[str, list[int]]]] = lambda _items: [],
    about: str = "",
    latest: Mapping[str, str] | None = None,
    fast: bool = False,
    trial: dict | None = None,
    earlier: dict | None = None,
    progress: Callable[[dict], None] | None = None,
) -> tuple[str, str]:
    """返回 (回答, 模型名)。文章页上那几种是写在句子旁边的几句话（_beside），别的是挑好、排好的原文（_arranged）。

    about 是附在题目后面的几行（今天的日期、资料里有谁、他写过的文章），见 ask_gather.about。
    widen(几条资料, 最多补多少字) 把它们的前后文补长，直接改 passages 里那几条。
    latest 是资料里几家公司最近的一份财报叫什么（ask_filings.newest）。
    nearest(几条资料) 是要讲的几样各最可能讲到它的是哪几条（ask_gather.nearest），没有就按日期分批读。
    trial、earlier 是试写用的：换掉几步的提示词、换个模型，接着用上一次分批读的结果（earlier_work）。
    progress 报进度：{"stage": "reading", "done", "total"}、{"stage": "arranging"}、{"stage": "checking"}；
    写在句子旁边的几种是 {"stage": "writing", "text": 写到一半的}。
    """
    report["usage"] = {}

    def tell(event: dict) -> None:
        if progress is not None:
            progress(event)

    if ask_forms.of(form).short:
        return _beside(settings, form, passages, authors, report, about=about, tell=tell, live=progress is not None)
    return _arranged(
        settings, form, passages, authors, report, widen=widen, nearest=nearest, about=about, latest=latest or {},
        fast=fast, trial=trial or {}, earlier=earlier or {}, tell=tell,
    )


def _beside(
    settings: Settings, form: dict, passages: list[dict], authors: Iterable[str], report: dict, *,
    about: str, tell: Callable[[dict], None], live: bool,
) -> tuple[str, str]:
    """文章页上选中一句来问的：资料一次给完，写几句话，按规则逐句核对，核不过的改一遍（_polish）。

    核对的程序自己出了错，写好的照样交，原因记在 report["unchecked"]。
    """
    question, usage = ask_forms.title(form), report["usage"]
    began = time.monotonic()
    messages = [
        {
            "role": "system",
            "content": ask_forms.write_prompt(form) + _source_rules(passages),
        },
        {"role": "user", "content": f"题目：{question}{about}\n\n资料：\n{_material(passages)}"},
    ]
    draft, model = _write(settings, messages, usage=usage, report=report, tell=tell, live=live)
    report["write_s"] = round(time.monotonic() - began, 2)
    report["work"] = {"about": about, "notes": None, "reply": draft}
    started = time.monotonic()
    answer = draft
    try:
        answer, report["quotes"] = ask_quotes.settle(draft, passages)
        answer = ask_quotes.tidy(answer, question)
        answer = _polish(
            settings, question, answer, passages, authors, ask_quotes.Evidence(passages), report, usage=usage, tell=tell
        )
    except Exception as exc:  # noqa: BLE001 - 核对的程序有错，不能把写好的丢掉
        logger.exception("写好以后的几步出错，交出错以前的那一稿")
        report["unchecked"] = f"{type(exc).__name__}: {exc}"[:200]
        answer = _unchecked(answer, passages, question)
    report["check_s"] = round(time.monotonic() - started, 2)
    return answer, model


def _arranged(
    settings: Settings, form: dict, passages: list[dict], authors: Iterable[str], report: dict, *,
    widen: Callable[[list[dict], int], None], nearest: Callable[[list[dict]], list[tuple[str, list[int]]]],
    about: str, latest: Mapping[str, str], fast: bool, trial: dict, earlier: dict, tell: Callable[[dict], None],
) -> tuple[str, str]:
    """从原文里挑出讲得最透的几处，按道理的先后排好，开头两三句直接回答（ask_arrange）。
    返回 (同样的内容排成 Markdown, 模型名)，页面照 report["arranged"] 排。

    1. 一次读不完的先分批读，每批挑出最该读的几条（ask_picks）。要讲的分成几样的，一样一批（_by_step）。
    2. 挑出来的整段给，前后文补长，请模型选、排、写开头（_picked_out）。
    3. 从头看一遍，开头几句拿选中的原文核对（_looked_over）。这一步出了错，照排好的交，原因记在 report["unchecked"]。
    """
    question = ask_forms.title(form)
    # 公司自己报的账不用挑，一定交给排的那一步。{编号: 哪家公司的}
    books = {item["n"]: (title_parts(item.get("title") or "") or [""])[0] for item in passages if item.get("books")}
    # 问的就是财报的，它报的主要数字；别的是利润表，一家只摆一处。
    figures = any(item.get("books") == FIGURES for item in passages)
    added = _source_picks(passages)
    notes = earlier.get("notes")
    if notes is None and sum(_size(item) for item in passages) > SINGLE_CALL_CHARS:
        reading = [item for item in passages if item["n"] not in books]
        batches = _by_step(reading, BATCH_CHARS, nearest(reading))
        notes = _read_batches(
            settings, [batch for _step, batch in batches],
            [ask_forms.pick_prompt(form, trial.get("pick") or ask_style.SIFT, first=step) + added
             for step, _batch in batches],
            f"题目：{question}", accept=ask_picks.checked, usage=report["usage"], report=report, tell=tell,
        )
    # 试写换了模型的，后面几步用它，用量另记：两个模型价钱不一样。
    usage = report["usage"]
    if trial.get("model"):
        settings, usage = replace(settings, llm_model=trial["model"]), report.setdefault("writer_usage", {})
    began = time.monotonic()
    tell({"stage": "arranging"})
    room = (SINGLE_CALL_CHARS if fast else ARRANGE_CHARS) - len(about)
    items, reasons = ask_arrange.candidates(notes, passages, room, widen=widen, by_author=form["id"] == "debate")
    by_number = {item["n"]: item for item in items}
    pages = {number: ask_arrange.paged(item) for number, item in by_number.items()}
    report["picks"] = list(by_number)
    report["work"] = {"about": about, "notes": notes, "reply": ""}
    arranged, model = ask_arrange.Arranged(), settings.llm_model or ""
    if items:
        prompt = ask_forms.arrange_prompt(form, trial["arrange"]) if trial.get("arrange") else (
            ask_forms.arrange_prompt(form))
        messages = [
            {"role": "system",
             "content": prompt + added + (FIGURES_PICKS if figures else BOOKS_PICKS if books else "")},
            {
                "role": "user",
                "content": f"题目：{question}{about}\n\n资料：\n{ask_arrange.material(items, pages, reasons)}",
            },
        ]
        arranged, model = _picked_out(settings, messages, pages, report, once={} if figures else books, usage=usage)
    report["write_s"] = round(time.monotonic() - began, 2)
    if arranged.groups:
        started = time.monotonic()
        tell({"stage": "checking"})
        recheck = "" if fast else ask_forms.recheck_prompt(form, trial.get("recheck", ask_style.RECHECK))
        if recheck and any(cut.n in books for cut in arranged.cuts):
            recheck += FIGURES_CHECK if figures else BOOKS_CHECK
        if recheck and ask_filings.paired(by_number[cut.n] for cut in arranged.cuts):
            recheck += FILING_CHECK
        if recheck:
            recheck += _said_by([by_number[cut.n] for cut in arranged.cuts], GUEST_CHECK, QUOTED_CHECK)
        try:
            _more_around(arranged, by_number, pages, widen)
            if recheck:
                arranged = _looked_over(settings, recheck, arranged, by_number, pages, report, usage=usage)
            arranged = _lead_checked(settings, question, arranged, by_number, pages, authors, report, usage=usage)
            arranged = _latest_said(arranged, by_number, latest)
            arranged = _in_chinese(settings, arranged, report, usage=usage)
        except Exception as exc:  # noqa: BLE001 - 核对的程序有错，不能把花了几分钟排好的丢掉
            logger.exception("排好以后的几步出错，照排好的交")
            report["unchecked"] = f"{type(exc).__name__}: {exc}"[:200]
        report["check_s"] = round(time.monotonic() - started, 2)
    report["arranged"] = ask_arrange.as_json(arranged)
    return ask_arrange.markdown(arranged, by_number, pages, ask_forms.of(form).nothing or NOTHING), model


def _picked_out(
    settings: Settings, messages: list[dict], pages: dict[int, ask_arrange.Page], report: dict, *,
    once: dict[int, str], usage: dict,
) -> tuple[ask_arrange.Arranged, str]:
    """请模型选几处、排好、写开头，返回 (照编号取出来的原文, 模型名)。交回来的读不出来，换低一档的思考再要一次。

    一组都没给是库里没讲到；给了却一处都对不上原文，和两次都读不出来一样报错，页面上可以再来一遍。
    """
    for chosen in (settings, _map_settings(settings)):
        reply, model = _asked(
            chosen, messages, report, usage=usage, exact_max_tokens=WRITE_MAX_TOKENS, json_object=True
        )
        report["work"]["reply"] = reply
        data = ask_arrange.parse(reply)
        if data is None:
            logger.warning("排原文那一步交回来的读不出来：%s", reply[:200])
            continue
        arranged = ask_arrange.settle(data, pages, once=once)
        report["steps"] = ask_arrange.ticked(data)
        if arranged.groups or not data["groups"]:
            return arranged, model
        logger.warning("排原文那一步选的都对不上原文：%s", reply[:200])
    raise LLMError("AI 交回来的对不上原文")


def _more_around(
    arranged: ask_arrange.Arranged, by_number: dict[int, dict], pages: dict[int, ask_arrange.Page],
    widen: Callable[[list[dict], int], None],
) -> None:
    """选中的几处，原来没放下前后文的补上：从头看的那一步、读者点「前后文」都要用。"""
    chosen = [by_number[number] for number in dict.fromkeys(cut.n for cut in arranged.cuts)]
    bare = [item for item in chosen if not item["before"] and not item["after"]]
    widen(bare, CONTEXT_CHARS)
    pages.update({item["n"]: ask_arrange.paged(item) for item in bare})


def _looked_over(
    settings: Settings, prompt: str, arranged: ask_arrange.Arranged, by_number: dict[int, dict],
    pages: dict[int, ask_arrange.Page], report: dict, *, usage: dict,
) -> ask_arrange.Arranged:
    """排好的一页请模型从头看一遍（ask_style.RECHECK），照它说的改。改了哪几样、没看成的原因在 report["recheck"]。

    想得太久、额度用完的只交回半截，读不出来：换最低一档的思考再看一遍（report["recheck_again"]）。
    """
    statements = {number for number, item in by_number.items() if item.get("books") and item["books"] != FIGURES}
    messages = [
        {"role": "system", "content": prompt},
        {"role": "user", "content": ask_arrange.proof(arranged, by_number, pages)},
    ]
    usual = _map_settings(settings)
    for chosen in (usual, _lightest(usual)):
        try:
            reply, _model = chat(chosen, messages, usage=usage, exact_max_tokens=CHECK_MAX_TOKENS, json_object=True)
        except (LLMError, LLMUnavailable) as exc:
            logger.warning("排好的没能从头看一遍，照原样交：%s", exc)
            report["recheck"] = {"why": "模型没交回来"}
            return arranged
        if (done := ask_arrange.corrected(arranged, reply, pages, books=statements)) is not None:
            arranged, report["recheck"] = done
            return arranged
        logger.warning("从头看的那一步交回来的读不出来：%s", reply[-200:])
        report["recheck_again"] = True
    report["recheck"] = {"why": "交回来的格式不对"}
    return arranged


def _lead_checked(
    settings: Settings, question: str, arranged: ask_arrange.Arranged, by_number: dict[int, dict],
    pages: dict[int, ask_arrange.Page], authors: Iterable[str], report: dict, *, usage: dict,
) -> ask_arrange.Arranged:
    """开头几句只拿选中的几处核对，改一遍还对不上的整句去掉，去掉的记在 report["repair"]["removed"]。"""
    found = ask_arrange.evidence(arranged, by_number, pages)
    lead = _polish(
        settings, question, arranged.lead, found, authors, ask_quotes.Evidence(found), report, usage=usage,
        tell=lambda _event: None,
    )
    repair = report["repair"]
    lead = ask_arrange.trusted(lead, repair["left"], arranged.cuts)
    repair["removed"] = [item for item in repair.pop("left") if item["wrong"]]
    return replace(arranged, lead=lead)


def _latest_said(
    arranged: ask_arrange.Arranged, by_number: Mapping[int, dict], latest: Mapping[str, str],
) -> ask_arrange.Arranged:
    """开头和小标题里写「最近一季」，标的却是早先一份财报的，换成那一份说的是哪一期（ask_filings）。"""
    places = {at: by_number[cut.n] for at, cut in enumerate(arranged.cuts, start=1)}
    groups = tuple(
        replace(group, title=ask_filings.told(group.title, [by_number[cut.n] for cut in group.cuts], latest))
        for group in arranged.groups)
    return replace(arranged, lead=ask_filings.dated(arranged.lead, places, latest), groups=groups)


def _in_chinese(
    settings: Settings, arranged: ask_arrange.Arranged, report: dict, *, usage: dict,
) -> ask_arrange.Arranged:
    """挑出来的英文原文（美股公司的财报）配一份中文。译几处、哪几处没成，记在 report["chinese"]。"""
    texts = {at: text for at, cut in enumerate(arranged.cuts, start=1) if (text := ask_chinese.english(cut.text))}
    if not texts:
        return arranged
    began = time.monotonic()
    chinese, told = ask_chinese.translated(settings, texts, usage)
    report["chinese"] = {**told, "seconds": round(time.monotonic() - began, 2)}
    return ask_arrange.with_chinese(arranged, chinese)


def _unchecked(text: str, passages: list[dict], question: str) -> str:
    """没核对完的稿子怎么交：原话照样换成库里的原字。连这一步也出错，原话和式子都不留，只留编号。"""
    try:
        return ask_quotes.tidy(ask_quotes.settle(text, passages)[0], question)
    except Exception:  # noqa: BLE001 - 同上
        logger.exception("原话也没核成，只留出处编号")
        return ask_quotes.numbered(text)


def _polish(
    settings: Settings, question: str, draft: str, passages: list[dict], authors: Iterable[str],
    evidence: ask_quotes.Evidence, report: dict, *, usage: dict, tell: Callable[[dict], None],
) -> str:
    """写好的初稿：原话换成库里的原字，文字收拾干净，按规则逐句核对；核不过的交给模型改一遍，再核一次。

    改这一遍出错不影响交稿：初稿照用，没改成的几句记在 report["repair"]["left"]。
    """
    names = list(authors)

    def check(text: str) -> tuple[str, list[dict]]:
        text, _counts = ask_quotes.settle(text, passages)
        text = ask_quotes.tidy(text, question)
        return ask_quotes.review(text, passages, names, given=question, evidence=evidence)

    answer, issues = check(draft)
    repair = {"found": len(issues), "changed": 0}
    if issues:
        tell({"stage": "checking", "text": answer})
        try:
            fixes, _model = chat(
                _map_settings(settings), ask_quotes.repair_messages(question, answer, issues, passages),
                usage=usage, exact_max_tokens=MAP_MAX_TOKENS or None, json_object=True,
            )
        except (LLMError, LLMUnavailable) as exc:
            logger.warning("核不过的句子没改成，照初稿交：%s", exc)
        else:
            answer, repair["changed"] = ask_quotes.apply_fixes(
                answer, issues, ask_quotes.parse_fixes(fixes, len(issues))
            )
    # 模型没补上的「方伟说。」由规则收掉，剩下的才算没改成。
    answer, issues = check(ask_quotes.drop_stubs(answer))
    repair["left"] = [
        {"sentence": ask_quotes.numbered(issue["sentence"]).strip()[:200], "refs": issue["refs"],
         "problems": issue["problems"], "wrong": issue["wrong"]}
        for issue in issues
    ]
    report["repair"] = repair
    return answer


def parse_expansions(text: str, terms: list[str]) -> dict[str, list[str]]:
    """模型给的同义词。只收给定检索词的同义词和少量补充词；格式不对就当没有。"""
    match = _JSON.search(text or "")
    if not match:
        return {}
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return {}
    if not isinstance(data, dict):
        return {}
    found: dict[str, list[str]] = {}
    synonyms = data.get("同义") or data.get("synonyms") or {}
    if isinstance(synonyms, dict):
        for original, alternatives in synonyms.items():
            if original not in terms or not isinstance(alternatives, list):
                continue
            clean = [str(item).strip() for item in alternatives if isinstance(item, str | int)]
            clean = [item for item in clean if 0 < len(item) <= 12 and item != original][:4]
            if clean:
                found[original] = clean
    extra = data.get("补充") or data.get("extra") or []
    if isinstance(extra, list):
        clean = [str(item).strip() for item in extra if isinstance(item, str)]
        clean = [item for item in clean if 0 < len(item) <= 12 and item not in terms][:6]
        if clean:
            found["__extra__"] = clean
    # 要点只拿来按意思找（每条算一个向量），不当检索词：见 retrieval.semantic_candidates。
    aspects = data.get("要点") or data.get("aspects") or []
    if isinstance(aspects, list):
        clean = [str(item).strip() for item in aspects if isinstance(item, str)]
        clean = [item for item in dict.fromkeys(clean) if 4 <= len(item) <= 40][:MAX_ASPECTS]
        if clean:
            found[ASPECTS_KEY] = clean
    return found


def expand_terms(settings: Settings, question: str, terms: list[str], note: str = "") -> dict[str, list[str]]:
    """note 接在问题后面：现成的问法告诉模型这一篇还要找哪几方面（ask_forms.expand_note）。"""
    if not terms and not note:
        return {}
    try:
        text, _model = chat(
            settings,
            [
                {"role": "system", "content": EXPAND_PROMPT},
                {"role": "user", "content": f"问题：{question}\n检索词：{'、'.join(terms)}{note}"},
            ],
            temperature=0.0,
        )
    except (LLMError, LLMUnavailable) as exc:
        logger.warning("同义词扩展失败，按原词检索：%s", exc)
        return {}
    return parse_expansions(text, terms)


def scope_json(scope: Scope, *, preset: bool = False) -> dict:
    data = asdict(scope)
    for key in ("date_from", "date_to"):
        if data[key] is not None:
            data[key] = data[key].isoformat()
    data["preset"] = preset
    return data


def scope_from_json(data: dict) -> Scope:
    names = {item.name for item in fields(Scope)}
    values = {key: value for key, value in (data or {}).items() if key in names}
    for key in ("date_from", "date_to"):
        if values.get(key):
            values[key] = date.fromisoformat(values[key])
    return Scope(**values)


def live_scope(scope: Scope, sources) -> Scope:
    """执行时把保存的来源和当时仍启用的来源求交。公司、日期、目录和文章条件不动。"""
    active = {source.id for source in sources}
    kept = [source_id for source_id in scope.source_ids if source_id in active]
    if kept == list(scope.source_ids):
        return scope
    return replace(scope, source_ids=kept)


def _detected(found: Retrieval) -> dict:
    return {
        "companies": [{"id": c["id"], "name": c["name_zh"]} for c in found.companies],
        "authors": found.authors,
    }


def _inline() -> bool:
    """测试进程里直接跑完，不另起线程。"""
    return "PYTEST_CURRENT_TEST" in os.environ or os.environ.get("RESEARCH_ASK_INLINE") == "1"


def _after(seconds) -> str:
    seconds = max(60.0, float(seconds or 0))
    if seconds < 3600:
        return f"约 {math.ceil(seconds / 60)} 分钟后"
    return f"约 {math.ceil(seconds / 3600)} 小时后"


def _pool(form: dict | None, *, unlisted: bool) -> str:
    """这一次算在哪一份次数里：试写（trial）、文章页上选中一句来问的（note）、别的（page）。"""
    if unlisted:
        return "trial"
    return "note" if form is not None and form["id"] in ask_forms.NOTE_FORMS else "page"


def over_quota(conn, *, pool: str = "page") -> str:
    """全站问库的次数满了就返回给人看的原因（不带句号），没满返回空字符串。pool 是哪一份次数（_pool），各算各的。

    先在调用方的事务里拿一把事务级的锁再数，数完紧接着登记：两个请求不会同时挤进最后一个名额。
    锁在调用方提交或回滚时放开。
    """
    conn.execute("SELECT pg_advisory_xact_lock(hashtext('llm_answers.quota'))")
    row = conn.execute(
        """
        SELECT count(*) FILTER (WHERE created_at > now() - interval '24 hours') AS day,
               count(*) FILTER (WHERE status = 'running') AS running,
               extract(epoch FROM min(created_at) FILTER (WHERE created_at > now() - interval '24 hours')
                                  + interval '24 hours' - now()) AS free_in
        FROM llm_answers
        WHERE CASE WHEN scope ->> 'unlisted' = 'true' THEN 'trial'
                   WHEN scope -> 'form' ->> 'id' = ANY(%s) THEN 'note'
                   ELSE 'page' END = %s
        """,
        (list(ask_forms.NOTE_FORMS), pool),
    ).fetchone()
    most, did = {
        "page": (DAILY_LIMIT, "问了"),
        "note": (NOTE_DAILY_LIMIT, "在文章里问了"),
        "trial": (TRIAL_DAILY_LIMIT, "试写了"),
    }[pool]
    if most and row["day"] >= most:
        return f"最近 24 小时全站已经{did} {row['day']} 次，到了每天 {most} 次的上限，{_after(row['free_in'])}能再问"
    if RUNNING_LIMIT and row["running"] >= RUNNING_LIMIT:
        return f"已经有 {row['running']} 个问题在写，等几分钟再问"
    return ""


def active_ids() -> list[int]:
    """这个进程里排着队或正在整合的回答 id。"""
    with _active_lock:
        return sorted(_active)


def _dispatch(settings: Settings, answer_id: int, *, note: bool = False) -> bool:
    """交给后台整合。这个 id 已经排着队或在整合就不再交，交回 False。note：文章页上选中一句来问的，走另外两路。"""
    with _active_lock:
        if answer_id in _active:
            return False
        _active.add(answer_id)
    try:
        (_note_executor if note else _executor).submit(_run_tracked, settings, answer_id)
    except BaseException:
        with _active_lock:
            _active.discard(answer_id)
        raise
    return True


def _run_tracked(settings: Settings, answer_id: int, **kwargs) -> None:
    """后台线程里整合一条，做完（成功、出错都算）从 _active 里拿掉。kwargs 原样交给 run_job。"""
    try:
        run_job(settings, answer_id, **kwargs)
    finally:
        with _active_lock:
            _active.discard(answer_id)


def clean_request_id(value) -> str:
    """页面带来的 request_id：只认 8 到 64 位的字母、数字、横线、下划线，别的当没带。"""
    text = str(value or "").strip()
    return text if _REQUEST_ID.match(text) else ""


def registered(conn, request_id: str) -> int | None:
    """同一个 request_id 一天里已经登记过的回答 id（页面超时后重发同一个问题）。"""
    if not request_id:
        return None
    row = conn.execute(
        "SELECT id FROM llm_answers WHERE stats ->> 'request_id' = %s AND created_at > now() - interval '1 day'"
        " ORDER BY id LIMIT 1",
        (request_id,),
    ).fetchone()
    return int(row["id"]) if row else None


# 同一个问题这么多天里读完过，再问就打开那一次的，要再来一遍由读者自己点。
REUSE_DAYS = 30


def _version(form: dict | None) -> int:
    """写法的版本，记进 stats.version。以前的回答没记，算 0。"""
    return ask_forms.VERSION if form is not None else 0


def written(
    conn, question: str, stored_scope: dict, choice: AskModel, *, since: int | None = None
) -> int | None:
    """同一个问题、同一个范围最近写好的（没有就是正在写的）那一条。有几批资料没读到的不算；这次要全读，只读了一部分的
    快答也不算。写法旧了的不算，除非给了 since：从那一版起的都算，先认现在这一版的。"""
    current = _version(stored_scope.get("form"))
    versions = [str(version) for version in range(current if since is None else min(since, current), current + 1)]
    row = conn.execute(
        """
        SELECT id FROM llm_answers
        WHERE question = %s AND scope = %s AND status IN ('done', 'running')
          AND created_at > now() - make_interval(days => %s)
          AND coalesce(stats ->> 'version', '0') = ANY (%s)
          AND coalesce(stats -> 'failed_batches', '[]') = '[]'
          AND (%s OR coalesce(stats -> 'llm' ->> 'depth', 'full') = 'full' OR stats -> 'read_all' = 'true')
        ORDER BY coalesce(stats ->> 'version', '0') = %s DESC, status = 'done' DESC, created_at DESC
        LIMIT 1
        """,
        (question, Jsonb(stored_scope), REUSE_DAYS, versions, choice.fast, str(current)),
    ).fetchone()
    return int(row["id"]) if row else None


def start(
    conn,
    settings: Settings,
    question: str,
    scope: Scope,
    sources,
    *,
    run_inline: bool | None = None,
    choice: AskModel | None = None,
    request_id: str = "",
    form: dict | None = None,
    unlisted: bool = False,
    trial: dict | None = None,
    reuse: bool = False,
) -> dict:
    """检索原文并登记一次整合。返回的 id 为 None 表示没交给模型（没配置、没召回到资料，或次数满了）。

    次数满了时 limited 为真，error 里写着什么时候能再问，召回的原文照样返回。
    ``choice`` 是这次选的模型和思考强度（``researchlib.ask_model``），不传按默认；记进 stats.llm。
    ``request_id`` 是页面给这一次提问起的编号：同一个编号已经登记过就不再登记，交回 {"id": 那一条, "duplicate": True}，
    调用方按 id 取现状（审核 F2：网页等 15 秒没回就让读者再问一次，同一问题整合两遍、花两份钱）。
    ``form`` 是现成的问法和填的字（``ask_forms.clean`` 核过的），题目由它拼出来，不看 question；记进 scope.form。
    没给的按那句话认（``ask_gather.recognise``）：网页、JSON 接口、MCP 问的都是同一套写法。
    ``unlisted`` 的不进「问过的」列表，记进 scope.unlisted（试写、调提示词时用）。
    ``trial`` 是试写换掉的提示词、接着写哪一条（``ask_forms.clean_trial`` 核过的），记进 stats.trial。
    ``reuse``：同一个问题、同一个范围最近写好过（或正在写）就不再登记，交回 {"id": 那一条, "reused": True}。
    """
    request_id = clean_request_id(request_id)
    existing = registered(conn, request_id)
    if existing is not None:
        conn.commit()
        return {"id": existing, "duplicate": True}
    choice = choice or default_choice(settings)
    chosen = apply_model(settings, choice)
    form = form or ask_gather.recognise(conn, question, scope, sources)
    question = ask_forms.title(form)
    found = ask_gather.gather(conn, form, scope, sources, purpose="display")
    stored_scope = {**scope_json(scope), "form": form}
    if unlisted:
        stored_scope["unlisted"] = True
    if reuse and (earlier := written(conn, question, stored_scope, choice)) is not None:
        conn.commit()
        return {"id": earlier, "reused": True}
    passages = _passages(conn, found, sources, settings, chronological=False)
    result = {
        "id": None,
        "question": question,
        "scope": stored_scope,
        "answer": "",
        "error": "",
        "status": "",
        "model": "",
        "citations": passages,
        "terms": found.terms,
        "detected": _detected(found),
        "llm": choice.as_display(),
    }
    # 一段都没有的，问的可能是没收录的上市公司，交给后台去取它的财报。
    if not passages and not on_request.worth_trying(conn, form, scope, sources):
        result["error"] = ask_forms.of(form).nothing or "没有找到相关的原文。换个问法，或者放宽作者、公司和日期。"
        return result
    if not llm_configured(chosen):
        # 页面上只说读者用得上的话（审核 F9）；缺哪家的凭证记进日志。
        logger.warning("问库没有可用的模型：%s", missing_credential_text(chosen))
        result["error"] = "这会儿问不了 AI，先看找到的原文。"
        return result
    note = form["id"] in ask_forms.NOTE_FORMS
    reason = over_quota(conn, pool=_pool(form, unlisted=unlisted))
    # 拿着名额锁再查一次：同一个 request_id 的两个请求同时到，第二个在这里认出第一个刚登记的。
    existing = registered(conn, request_id)
    if existing is not None:
        conn.commit()
        return {"id": existing, "duplicate": True}
    if reason:
        conn.commit()
        result["error"] = f"{reason}。先看找到的原文。"
        result["limited"] = True
        return result
    stats: dict = {"llm": choice.as_json(), "version": _version(form)}
    if request_id:
        stats["request_id"] = request_id
    if trial:
        stats["trial"] = trial
    row = conn.execute(
        """
        INSERT INTO llm_answers (question, scope, answer, citations, model, status, terms, stats)
        VALUES (%s, %s, '', %s, '', 'running', %s, %s)
        RETURNING id
        """,
        (question, Jsonb(result["scope"]), Jsonb(passages), Jsonb(found.terms), Jsonb(stats)),
    ).fetchone()
    conn.commit()
    result["id"] = row["id"]
    result["status"] = "running"
    inline = _inline() if run_inline is None else run_inline
    if inline:
        with _inline_lock:
            run_job(settings, row["id"], conn=conn)
    else:
        _dispatch(settings, row["id"], note=note)
    return result


def preview(conn, settings: Settings, question: str, form: dict | None, scope: Scope, sources, *, fast: bool) -> dict:
    """只看会交给模型哪些原文：不登记、不调模型（模型补的同义词和要点也就没有）。调检索时用。"""
    form = form or ask_gather.recognise(conn, question, scope, sources)
    found = _gathered(conn, form, scope, sources, fast=fast)
    passages = _passages(conn, found, sources, settings)
    about = ask_gather.about(conn, form, scope, found, passages, _today(settings))
    return {
        "id": None, "question": ask_forms.title(form), "status": "preview", "answer": "", "error": "",
        "citations": passages, "terms": found.terms, "detected": _detected(found), "about": about.strip(),
    }


def _gathered(conn, form: dict, scope: Scope, sources, *, fast: bool, expansions: dict | None = None) -> Retrieval:
    """后台交给模型的资料。快答和文章页的问法只取一次读得完的最相关的段落，不分批读。"""
    purpose = "fast" if fast or ask_forms.of(form).short else "deep"
    return ask_gather.gather(conn, form, scope, sources, purpose=purpose, expansions=expansions)


def _today(settings: Settings) -> str:
    return datetime.now(ZoneInfo(settings.display_timezone)).date().isoformat()


def earlier_work(conn, answer_id: int, form: dict) -> dict | None:
    """试写接着用的那一条：它的资料、题目后面的几行、分批读的结果。要是同一种问法、同样的填空，没留底的是 None。"""
    row = conn.execute(
        "SELECT scope, citations, terms, model, stats -> 'work' AS work FROM llm_answers WHERE id = %s", (answer_id,)
    ).fetchone()
    conn.commit()
    if row is None or not row["work"] or not row["citations"] or ask_forms.stored(row["scope"]) != form:
        return None
    passages = [
        {key: value for key, value in item.items() if key not in ("cited", "read_failed")} for item in row["citations"]
    ]
    return {**row["work"], "passages": passages, "terms": row["terms"], "model": row["model"]}


class _Progress:
    """整合进度写回 llm_answers：读到第几批记在 stats.progress，写出来的半截回答记在 answer，status 仍是 running。

    页面轮询时先显示半截回答和进度；updated_at 跟着动，也就不会被当成卡住（expire_stale_answers）。
    半截回答最多每 PROGRESS_EVERY 秒写一次。写库失败只记日志，不打断整合。
    """

    def __init__(self, conn, answer_id: int):
        self.conn = conn
        self.answer_id = answer_id
        self.written = 0.0
        self.state: dict = {}

    def __call__(self, event: dict) -> None:
        text = event.get("text")
        state = {key: value for key, value in event.items() if key != "text"}
        changed = state != self.state
        self.state = state
        now = time.monotonic()
        if text is None:
            if changed:
                self._write(None)
            return
        if text and not changed and now - self.written < PROGRESS_EVERY:
            return
        self._write(text)

    def _write(self, text: str | None) -> None:
        self.written = time.monotonic()
        try:
            if text is None:
                self.conn.execute(
                    "UPDATE llm_answers SET stats = coalesce(stats, '{}'::jsonb) || %s, updated_at = now()"
                    " WHERE id = %s AND status = 'running'",
                    (Jsonb({"progress": self.state}), self.answer_id),
                )
            else:
                self.conn.execute(
                    "UPDATE llm_answers SET answer = %s, stats = coalesce(stats, '{}'::jsonb) || %s,"
                    " updated_at = now() WHERE id = %s AND status = 'running'",
                    (text, Jsonb({"progress": self.state}), self.answer_id),
                )
            self.conn.commit()
        except Exception:  # noqa: BLE001 - 进度只是提前显示，写不进去不能让整合失败
            logger.warning("问库进度写回失败 %s", self.answer_id, exc_info=True)
            self.conn.rollback()


def run_job(settings: Settings, answer_id: int, *, conn=None) -> None:
    """后台整合。conn 不传时自己开连接。出错写进 error，不往外抛。"""
    from researchlib.db import connect, ensure_search_session
    from researchlib.sources import enabled_sources, load_sources

    own = conn is None
    if own:
        conn = connect(settings)
        ensure_search_session(conn)
    try:
        # 认领：还是 running 才整合（审核 R3）。排队时被标成出错（expire_stale_answers、服务重启）的不再跑，
        # 免得读者点了「再来一遍」以后同一条跑两遍、两份半截回答交替写同一行。
        row = conn.execute(
            "UPDATE llm_answers SET updated_at = now() WHERE id = %s AND status = 'running'"
            " RETURNING question, scope, stats",
            (answer_id,),
        ).fetchone()
        conn.commit()
        if row is None:
            return
        # 登记时选的模型和强度（再来一遍也沿用这一份）：扩词、分批读资料、挑和排都用它。
        choice = stored_choice(settings, row["stats"])
        settings = apply_model(settings, choice)
        stored = row["scope"] or {}
        sources = enabled_sources(load_sources(settings.sources_path))
        scope = live_scope(scope_from_json(stored), sources)
        form = ask_forms.stored(stored)
        if form is None:
            # 以前登记的、没写成的，点「再来一遍」照现在的做法来。
            asked = ask_forms.OLD_BUTTONS.get(row["question"], row["question"])
            form = ask_gather.recognise(conn, asked, scope, sources)
            stored = {**stored, "form": form}
        question = ask_forms.title(form)
        expansions: dict[str, list[str]] = {}
        started = time.monotonic()
        if not scope.source_ids:
            # 排队后全部来源都撤了：不扩词、不调用模型，也不再返回登记时看到的原文。
            conn.execute(
                """
                UPDATE llm_answers
                SET status = 'error', error = %s, citations = %s, updated_at = now()
                WHERE id = %s
                """,
                ("没有找到相关的原文。", Jsonb([]), answer_id),
            )
            conn.commit()
            return
        trial = (row["stats"] or {}).get("trial") or {}
        earlier = earlier_work(conn, trial["reuse"], form) if trial.get("reuse") else None
        progress = _Progress(conn, answer_id)
        # 问到的上市公司库里没有财报的，先去官方网站取来，和作者的文章一起找。认公司名用低档，一两句话的事。
        brought = {} if earlier is not None else on_request.bring(
            conn, replace(settings, llm_effort=FAST_EFFORT[settings.llm_provider]), form, scope, sources,
            say=progress, ask=chat,
        )
        if brought:
            progress({"stage": "finding"})
        if brought.get("saved") and form["id"] == "free":
            # 只写了一个名字的（「蜜雪冰城」），刚才公司表里没有它，这会儿认得了，按「讲懂它」来。
            form = ask_gather.recognise(conn, question, scope, sources)
            question, stored = ask_forms.title(form), {**stored, "form": form}
        fetched = time.monotonic()
        # 文章页和按天那一页的问法资料就在手边，不扩词；别的让模型补这个题目特有的几条要点。
        if earlier is None and (note := ask_forms.expand_note(form)):
            text = ask_gather.search_text(form)
            originals = [t.text for t in analyze(conn, text, sources).terms if t.kind == "word"]
            expansions = expand_terms(_map_settings(settings), question, originals, note)
        expanded = time.monotonic()
        found = None
        if earlier is not None:
            passages, terms = earlier["passages"], earlier["terms"]
        else:
            found = embeddings.patiently(
                lambda: _gathered(conn, form, scope, sources, fast=choice.fast, expansions=expansions))
            passages = _passages(conn, found, sources, settings)
            terms = found.terms
        retrieved = time.monotonic()
        if not passages:
            nothing = "没有找到相关的原文，也没取到它的财报。" if brought.get("failed") else "没有找到相关的原文。"
            conn.execute(
                """
                UPDATE llm_answers
                SET status = 'error', error = %s, citations = %s, stats = coalesce(stats, '{}'::jsonb) || %s,
                    updated_at = now()
                WHERE id = %s
                """,
                (nothing, Jsonb([]), Jsonb({"filings": brought} if brought else {}), answer_id),
            )
            conn.commit()
            return
        # 登记时的 40 段只是检索预览。第一段流式文字写入前，先按模型实际收到的顺序冻结编号。
        frozen = conn.execute(
            "UPDATE llm_answers SET question = %s, scope = %s, citations = %s, terms = %s, answer = '',"
            " updated_at = now() WHERE id = %s AND status = 'running'",
            (question, Jsonb(stored), Jsonb(passages), Jsonb(terms), answer_id),
        )
        conn.commit()
        if frozen.rowcount != 1:
            return
        report: dict = {}
        if earlier is not None:
            about = earlier["about"]
        else:
            about = ask_gather.about(conn, form, scope, found, passages, _today(settings))
        latest = ask_filings.newest(conn, passages)
        about = ask_filings.noted(about, latest)
        conn.commit()

        def widen(items: list[dict], extra_chars: int) -> None:
            ask_gather.widen(conn, sources, items, extra_chars, inside=scope.article_id is not None)
            _mark_quoted(conn, items)
            conn.commit()

        def nearest(items: list[dict]) -> list[tuple[str, list[int]]]:
            order = embeddings.patiently(lambda: ask_gather.nearest(conn, form, items))
            conn.commit()
            return order

        answer, model = compose(
            settings, form, passages, {source.author for source in sources}, report, widen=widen, nearest=nearest,
            about=about, latest=latest, fast=choice.fast, trial=trial, earlier=earlier, progress=progress,
        )
        if not (answer or "").strip():
            raise LLMError("模型返回了空回答")
        finished = time.monotonic()
        if arranged := report.get("arranged"):
            cited = {cut["n"] for group in arranged["groups"] for cut in group["cuts"]}
        else:
            cited = set(cited_numbers(answer, len(passages)))
        unread = set(report.get("unread_citations", []))
        for item in passages:
            if item["n"] in unread:
                item["read_failed"] = True
            item["cited"] = item["n"] in cited
        chars = sum(_size(item) for item in passages)
        # 各步耗时、读了多少资料、模型给的同义词：research-eval-feedback 用来看真实效果。
        stats = {
            "expand_s": round(expanded - fetched, 2),
            "retrieve_s": round(retrieved - expanded, 2),
            "synthesize_s": round(finished - retrieved, 2),
            "total_s": round(finished - started, 2),
            "passages": len(passages),
            "cited": len(cited),
            "chars": chars,
            "batches": report.get("batches", 1),
            "failed_batches": report.get("failed_batches", []),
            "timed_out_batches": report.get("timed_out_batches", []),
            "map_effort": report.get("map_effort", ""),
            "expansions": expansions,
            "llm": choice.as_json(),
            "version": ask_forms.VERSION,
            "form": form["id"],
        }
        # 排好的原文（ask_arrange.as_json）；原话几处照原样、几处挪了编号、几处退成普通出处；核不过几句、改了几句、
        # 还剩哪几句（_polish）；哪几条整段给了排的那一步，排之前一步一条过的单子；从头看的那一遍改了什么；
        # 核对的程序出了什么错（compose）。
        kept = ("arranged", "quotes", "repair", "picks", "steps", "recheck", "recheck_again", "unchecked", "chinese")
        stats.update({key: report[key] for key in kept if key in report})
        if brought:
            stats["filings"] = brought
        if stored.get("unlisted"):
            # 试写的留着底稿：分批读的结果、模型交回来的原样，下一次换了提示词可以接着排（earlier_work）。
            stats["work"] = report["work"]
        if choice.fast and scope.article_id is not None and found is not None and found.whole:
            # 快答只问一篇、整篇都读了：和全读读到的一样，页面上不再给「全读再答一遍」。
            stats["read_all"] = True
        # 页面提交时带的编号留着：写完以后再收到同一个编号的重发，照样认出是这一条。试写换了哪几段也留着。
        for key in ("request_id", "trial"):
            if (row["stats"] or {}).get(key):
                stats[key] = row["stats"][key]
        # 分批读资料、写回答各用了多久，各次调用的 token（含思考）加起来：看整合慢在哪一步。
        # 试写换了模型的，那几步的 token 单放一份（compose）。
        for key in ("read_s", "read_again", "write_s", "lighter", "check_s", "usage", "writer_usage"):
            if key in report:
                stats[key] = report[key]
        conn.execute(
            """
            UPDATE llm_answers
            SET answer = %s, citations = %s, model = %s, status = 'done', error = '', terms = %s, stats = %s,
                updated_at = now()
            WHERE id = %s
            """,
            (answer, Jsonb(passages), model, Jsonb(terms), Jsonb(stats), answer_id),
        )
        conn.commit()
    except Exception as exc:
        # 任何失败都要落到页面上，不能让任务悄悄消失。
        logger.exception("问库整合失败 %s", answer_id)
        conn.rollback()
        # 模型那边的原因（余额、限流、超时）照写；程序自己的错读者用不上，记进 stats.failure 给维护的人看。
        told = isinstance(exc, LLMError | LLMUnavailable)
        message = str(exc) if told else "程序出了错，没做成。可以再来一遍。"
        failure = {} if told else {"failure": f"{type(exc).__name__}: {exc}"[:300]}
        # 写到一半的回答不留：页面上只给「再来一遍」，不把没写完的当成回答。
        conn.execute(
            "UPDATE llm_answers SET status = 'error', error = %s, answer = '',"
            " stats = (coalesce(stats, '{}'::jsonb) - 'progress') || %s, updated_at = now() WHERE id = %s",
            (message[:500], Jsonb(failure), answer_id),
        )
        conn.commit()
    finally:
        if own:
            conn.close()


def retry(conn, settings: Settings, answer_id: int, *, run_inline: bool | None = None) -> bool:
    """出错的那次照现在的做法再来一遍。次数满了不重跑，把原因写进 error，页面上照旧留着「再来一遍」。"""
    asked = conn.execute("SELECT scope FROM llm_answers WHERE id = %s", (answer_id,)).fetchone()
    form = ask_forms.stored(asked["scope"]) if asked else None
    note = form is not None and form["id"] in ask_forms.NOTE_FORMS
    reason = over_quota(conn, pool=_pool(form, unlisted=bool(asked and (asked["scope"] or {}).get("unlisted"))))
    if reason:
        conn.execute(
            "UPDATE llm_answers SET error = %s, updated_at = now() WHERE id = %s AND status = 'error'",
            (f"{reason}。到时候再来一遍。", answer_id),
        )
        conn.commit()
        return False
    row = conn.execute(
        "UPDATE llm_answers SET status = 'running', error = '', answer = '',"
        " stats = (coalesce(stats, '{}'::jsonb) - 'progress' - 'failure') || %s, updated_at = now()"
        " WHERE id = %s AND status = 'error' RETURNING id",
        (Jsonb({"version": ask_forms.VERSION}), answer_id),
    ).fetchone()
    conn.commit()
    if row is None:
        return False
    inline = _inline() if run_inline is None else run_inline
    if inline:
        with _inline_lock:
            run_job(settings, answer_id, conn=conn)
    else:
        # 还排着队或在整合（以前被当成卡住、标成出错的那种）：状态已经改回 running，它跑完照常写回，不再交一份。
        _dispatch(settings, answer_id, note=note)
    return True


def mark_interrupted(conn) -> int:
    """进程重启时，上次没做完的标成出错，页面上可以再来一遍。"""
    rows = conn.execute(
        "UPDATE llm_answers SET status = 'error', error = '服务重启，做到一半断了。可以再来一遍。', answer = '',"
        " stats = coalesce(stats, '{}'::jsonb) - 'progress', updated_at = now()"
        " WHERE status = 'running' RETURNING id"
    ).fetchall()
    conn.commit()
    return len(rows)


def answer_checks(answer: str, citations: list[dict], sources, question: str, scope, stats) -> list[dict]:
    """没核对上的句子。按问法写的写完当场核过、改过一遍，这里取还对不上的几句；以前的回答、几个按钮带过来的问题现核。"""
    if ask_forms.stored(scope) is not None:
        left = ((stats or {}).get("repair") or {}).get("left") or []
        return [
            {"sentence": item["sentence"], "refs": item["refs"], "problems": wrong}
            for item in left if (wrong := item.get("wrong", item["problems"]))
        ]
    return check_answer(answer, citations, {source.author for source in sources}, question=question)


def ask(
    conn,
    settings: Settings,
    question: str,
    scope: Scope,
    sources,
    *,
    wait_s: float | None = None,
    choice: AskModel | None = None,
    request_id: str = "",
    form: dict | None = None,
    unlisted: bool = False,
    trial: dict | None = None,
) -> dict:
    """给 JSON 接口的 wait=true 用：登记后在后台整合，这里最多等 wait_s 秒（默认 WAIT_SECONDS）。

    写完了带回答和核对；没写完照样返回 id，status 仍是 running，answer 是写到一半的，调用方接着轮询
    /api/v1/answers/{id}。以前在请求里跑完整个整合（6 到 9 分钟），隔着 Cloudflare 一定断开，回答编号也丢了。
    测试进程里整合直接跑完（见 _inline），这里读一次就是结果。
    """
    result = start(
        conn, settings, question, scope, sources,
        choice=choice, request_id=request_id, form=form, unlisted=unlisted, trial=trial,
    )
    if result["id"] is None or result.get("duplicate"):
        return result
    deadline = time.monotonic() + (WAIT_SECONDS if wait_s is None else wait_s)
    while True:
        row = conn.execute(
            "SELECT answer, citations, model, status, error, terms, stats FROM llm_answers WHERE id = %s",
            (result["id"],),
        ).fetchone()
        # 等的时候不挂着事务；每次读都是另起的，看得到后台写进去的。
        conn.commit()
        if row is None or row["status"] != "running" or time.monotonic() >= deadline:
            break
        time.sleep(2)
    if row is None:
        return result
    checks = []
    if row["status"] == "done" and row["answer"]:
        checks = answer_checks(row["answer"], row["citations"] or [], sources, question, result["scope"], row["stats"])
    result.update(
        {
            "answer": row["answer"],
            "citations": row["citations"],
            "model": row["model"],
            "status": row["status"],
            "error": row["error"],
            "terms": row["terms"],
            "stats": row["stats"] or {},
            "checks": checks,
        }
    )
    return result
