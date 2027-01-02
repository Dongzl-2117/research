"""美股财报整份译成中文，思考开几档各要多少钱、译得差多少：同几截原文各译一遍，不写库。

    docker compose run --rm -T --no-deps app python - < tools/translate_compare/filings.py > ~/filings-compare.json

三种译法：off 关掉思考，low 低档，max 是站内译制用的档。提示词都用问库给财报配中文的那一份（ask_chinese.PROMPT），
一截一次请求。每截结果带着译文、用量、用时，和核数（ask_chinese.wrong）挑出来的毛病。一共约 2.5 万个字母，
非高峰价几美分。

后面加 `- 文章编号`，把这一份的正文整份译一遍：先问一次定好小标题、行名和公司自己的叫法，再关着思考译正文，一次
六千个字母；只写了数的金额先由程序配上单位；数、单位、科目对不上的段换低档重译，还不对再用最高档译一次。
最后用低档对着原文校对一遍，只改意思错了、读不通的段。
"""

from __future__ import annotations

import json
import re
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from researchlib.ask_chinese import PROMPT, wrong
from researchlib.config import Settings
from researchlib.db import connect
from researchlib.filings import glossary
from researchlib.llm_provider import DEEPSEEK_DEFAULT_BASE_URL, deepseek_api_key

# 文章编号、从哪个标题起、取几个字母。讲生意的、讲数的、附注里讲会计的都有。
PICKS = (
    (27583, "Business Strategies", 5000), (27461, "RESULTS OF OPERATIONS", 5000), (27467, "B.Business Overview", 5000),
    (27581, "Results of Operations", 5000), (27586, "Credit", 5000),
)
ARMS = {
    "off": {"thinking": {"type": "disabled"}, "temperature": 0.3},
    "low": {"thinking": {"type": "enabled"}, "reasoning_effort": "low"},
    "max": {"thinking": {"type": "enabled"}, "reasoning_effort": "max"},
}


def passages(body: str, heading: str, size: int) -> dict[str, str]:
    """从这个标题起的正文，一段一号。表格、标题、页码链接不算。"""
    start = re.search(rf"^#{{2,4}} {re.escape(heading)}\s*$", body, re.M)
    if start is None:
        raise SystemExit(f"没有这个标题：{heading}")
    found: dict[str, str] = {}
    for line in body[start.end():].split("\n"):
        line = line.strip()
        if len(line) < 40 or line[0] in "#|[":
            continue
        found[str(len(found) + 1)] = line
        if sum(map(len, found.values())) >= size:
            break
    return found


def translate(key: str, arm: str, texts: dict[str, str]) -> dict:
    payload = {
        "model": "deepseek-flash", "max_tokens": 65536, "response_format": {"type": "json_object"}, **ARMS[arm],
        "messages": [{"role": "system", "content": PROMPT},
                     {"role": "user", "content": json.dumps(texts, ensure_ascii=False)}],
    }
    request = urllib.request.Request(
        f"{DEEPSEEK_DEFAULT_BASE_URL}/chat/completions", data=json.dumps(payload).encode(),
        headers={"content-type": "application/json", "authorization": f"Bearer {key}"})
    began = time.monotonic()
    with urllib.request.urlopen(request, timeout=1200) as reply:
        answer = json.load(reply)
    chinese = json.loads(answer["choices"][0]["message"]["content"])
    return {
        "usage": answer["usage"], "seconds": round(time.monotonic() - began), "chinese": chinese,
        "wrong": {at: bad for at, text in texts.items() if (bad := wrong(text, str(chinese.get(at, ""))))},
    }


NAMES = """给一份公司财报定好中文叫法，后面分批翻译正文时照着用，前后才一致。读者是做投资的中文读者。

输入里 heads 是小标题，rows 是表格的行名，text 是正文开头。只交回一个 JSON 对象：
{"heads": {"英文": "中文"}, "rows": {"英文": "中文"}, "names": {"英文": "中文"}}

- heads、rows 每一条都要有，键照抄。「Item 1—Business」写「第1项 业务」。写着「(amounts in millions …)」的，标题里省掉。
  行名写财报里通行的说法。
- names 是正文里反复出现、不定下来就会译得前后不一的：它的店叫什么，业务、分部、会员等级、产品大类叫什么，最多 30 个。
  英文写小写单数（专有名词照原样）。有通行中文的用中文，没有的留英文。会计科目不用列。"""
RULES = """

这一回是同一份年报里接着的正文，一号是一段。另外几条：
- 下面「叫法」里有的词，照它写，前后一致。公司自己写「we」「the Company」的，写「我们」「公司」。
- gross margin 后面说涨跌几个基点、百分之几的是「毛利率」；后面跟着金额的是「毛利」：「positively impacted gross margin
  by $137〔百万美元〕」是「使毛利增加 1.37亿美元」。
- 42,300〔千〕 是 4,230万。「Executive members represented 42,300〔千〕 of total paid members」写「付费会员中有 4,230万
  是高级会员」。
- 去年、前年各一个数的，写清哪一年是哪个数。
- 读着要像中文写的：不写「这来自」「被……所抵消」「受到……的正面影响」，写「主要是」「但……拉低了」「……带来增长」。

叫法：
"""
REVIEW = """你是财报译稿的校对。输入里每一号是一段：「原文」是公司年报，「译文」是译好的中文。读者是做投资的中文读者，
照译文下判断。

逐段对着原文读，只挑两种：
- 意思错了：谁是谁的一部分、跟什么比、哪一年的、因和果、是不是否定说反了说混了；词选得让做投资的人理解成另一回事；
  漏了要紧的话。
- 中文读不通：一句话没说完，或者看了不知道在说什么。
说法不同、意思一样的不改，语气、标点不改。数、单位、〔〕的写法不用管，已经核过。「叫法」里有的词照它写。

只交回一个 JSON 对象，只写要改的：{"编号": {"错在哪": "一句话", "译文": "这一段改好的全文"}}。一处没有就交回 {}。

叫法：
"""
AGAIN = "\n\n这几段上一次的译文有错（{}）。对着原文重译，别的规矩照旧。"
# 前一个数以百万计，后面是每股多少：「$2,458 or $5.54 per share」。glossary.scaled 看见 per share 就不配了。
_BEFORE_A_SHARE = re.compile(r"(\$\d{1,3}(?:,\d{3})++)(?= or \$\d+\.\d\d per share)")
# 「$2,458」照抄成「2,458美元」：这一章以百万计，差一百万倍。
_NO_UNIT = re.compile(
    r"(?:\$\s?\d{1,3}(?:,\d{3})++(?![\d.]*\s?[万亿])|(?<![\d,.])\d{1,3}(?:,\d{3})++(?:\.\d+)?\s?美元)")
_POINTS = {word: str(at + 1) for at, word in enumerate(
    "one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen".split())}


def counted_points(text: str) -> str:
    """「one basis point」「an 11 basis point decrease」「thirteen」写成阿拉伯数字，核数用。"""
    text = re.sub(rf"\b({'|'.join(_POINTS)})(?= basis points?\b)", lambda found: _POINTS[found[1]], text)
    text = re.sub(r"\b(eleven|twelve|thirteen|fourteen|fifteen)\b", lambda found: _POINTS[found[1]], text)
    return re.sub(r"(\d) basis point\b", r"\1 basis points", text)


def prepared(body: str) -> tuple[dict[str, str], list[str], list[str], set[str]]:
    """(第几行 → 配好单位的一段, 小标题, 词表里没有的行名, 金额以百万千计的是哪几段)。"""
    texts: dict[str, str] = {}
    heads, rows, scaled = [], [], set()
    scale, thousands = "", None  # thousands：这一节以千计的表里的行名
    for at, line in enumerate(body.split("\n")):
        line = line.strip()
        if line.startswith("## "):
            scale, thousands = "", None
        if line.startswith("#"):
            heads.append(line.lstrip("# "))
        if line[:1] in ("#", "(") and (said := glossary.declared(line)):
            scale = said
        if line.startswith("|"):
            cells = [cell.strip() for cell in line.strip("|").split("|")]
            name = re.sub(r"〔[^〕]*〕", "", cells[0]).strip()
            if "以千计" in cells[0]:
                thousands = []
            elif thousands is not None and name:
                thousands.append(name.rstrip("¹²³⁴⁵"))
            if re.search("[A-Za-z]{2}", name) and not glossary.label_zh(name):
                rows.append(name)
            continue
        if line[:1] in ("", "#", "[") or not re.search("[A-Za-z]{3}", line):
            continue
        if scale:
            unit = glossary.unit_zh(f"in {scale}s", "$")
            line = _BEFORE_A_SHARE.sub(rf"\1〔{unit}〕", glossary.scaled(line, scale))
            scaled.add(str(at))
        for name in thousands or ():
            # 「represented 42,300, 38,700, and 35,400 of total paid members」：总数在以千计的表里，它的一部分也以千计。
            line = re.sub(rf"(?:\d{{1,3}}(?:,\d{{3}})+(?:,? and |, )?)+(?= of (?:the )?(?:total )?{re.escape(name)}\b)",
                          lambda found: re.sub(r"\d{1,3}(?:,\d{3})+", r"\g<0>〔千〕", found[0]), line, flags=re.I)
        texts[str(at)] = line
    return texts, list(dict.fromkeys(heads)), list(dict.fromkeys(rows)), scaled


def faults(text: str, chinese: str, terms: dict[str, str], in_scale: bool) -> list[str]:
    """这一段译文哪里不对：数、单位、科目的叫法。"""
    plain = re.sub(r"([\d,]+)〔千〕", lambda found: found[1] + ",000", text)
    bad = [one for one in wrong(counted_points(plain), chinese) if "是多少什么" not in one]
    if in_scale and (found := _NO_UNIT.search(chinese)):
        bad.append(f"{found[0]} 没写是多少万、多少亿")
    for english, zh in terms.items():
        if re.search(rf"\b{re.escape(english)}\b", text, re.I) and zh not in chinese:
            bad.append(f"{english} 要写成「{zh}」")
    if re.search(r"gross margin by \$", text) and "毛利率" in chinese:
        bad.append("gross margin 后面是金额，是「毛利」")
    return bad


# 译完再对着原文校对一遍的档：头一档改的算数，后面的只记下来比一比。
REVIEWERS = ("low", "max")
# 说错了意思就变了的几样，译文里一定要有这几个字。
TERMS = {"operating income": "经营利润", "net income": "净利润", "total revenue": "总收入"}
# 照网站词表的叫法，正文和表格才对得上。只告诉它，不拦。
CALLED = {"net sales": "净销售收入", "comparable sales": "同店销售", "SG&A": "销售及管理费用",
          "merchandise costs": "销售成本", "membership fees": "会员费收入",
          "dividends": "股息", "dividend rate": "每股股息"}


def ask(key: str, arm: str, system: str, given: dict, spent: list) -> dict:
    payload = {
        "model": "deepseek-flash", "max_tokens": 65536, "response_format": {"type": "json_object"}, **ARMS[arm],
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": json.dumps(given, ensure_ascii=False)}],
    }
    request = urllib.request.Request(
        f"{DEEPSEEK_DEFAULT_BASE_URL}/chat/completions", data=json.dumps(payload).encode(),
        headers={"content-type": "application/json", "authorization": f"Bearer {key}"})
    with urllib.request.urlopen(request, timeout=900) as reply:
        answer = json.load(reply)
    usage = answer["usage"]
    spent.append({"arm": arm, **{name: usage[name] for name in (
        "prompt_cache_hit_tokens", "prompt_cache_miss_tokens", "completion_tokens")}})
    return json.loads(answer["choices"][0]["message"]["content"])


def whole(key: str, article_id: int) -> None:
    """整份译一遍：先定叫法，再关着思考译，挑出毛病的换低档、最高档各重译一次，还不对的留着毛病交回。"""
    began = time.monotonic()
    with connect(Settings.from_env()) as conn:
        row = conn.execute("SELECT title, body_md FROM articles WHERE id = %s", (article_id,)).fetchone()
    texts, heads, rows, scaled = prepared(row["body_md"])
    spent: list[dict] = []
    opening = "\n".join(texts.values())
    names = ask(key, "low", NAMES, {"heads": heads, "rows": rows, "text": opening[:24000]}, spent)
    told = {**names.get("names", {}), **CALLED, **TERMS}
    told = "\n".join(f"- {english}：{zh}" for english, zh in told.items())
    system = PROMPT + RULES + told
    batches: list[dict[str, str]] = [{}]
    for at, text in texts.items():
        if sum(map(len, batches[-1].values())) > 6000:
            batches.append({})
        batches[-1][at] = text
    done: dict[str, str] = {}
    bad: dict[str, list[str]] = {}
    history = []
    with ThreadPoolExecutor(8) as pool:
        for reply in pool.map(lambda batch: ask(key, "off", system, batch, spent), batches):
            done |= {str(at): str(zh) for at, zh in reply.items()}
        for arm in ("low", "max", ""):
            bad = {at: found for at, text in texts.items()
                   if (found := faults(text, done.get(at, ""), TERMS, at in scaled))}
            history.append(bad)
            if not arm or not bad:
                break
            again = list(pool.map(lambda at, arm=arm, bad=bad: ask(
                key, arm, system + AGAIN.format("；".join(bad[at])), {at: texts[at]}, spent), bad))
            for at, reply in zip(list(bad), again, strict=True):
                redone = str(reply.get(at, ""))
                if len(faults(texts[at], redone, TERMS, at in scaled)) <= len(bad[at]):
                    done[at] = redone
        pairs: list[dict] = [{}]
        for at, text in texts.items():
            if sum(len(one["原文"]) for one in pairs[-1].values()) > 9000:
                pairs.append({})
            pairs[-1][at] = {"原文": text, "译文": done[at]}
        reviews = {arm: pool.map(lambda some, arm=arm: ask(key, arm, REVIEW + told, some, spent), pairs)
                   for arm in REVIEWERS}
        reviews = {arm: {at: one for reply in replies for at, one in reply.items() if isinstance(one, dict)}
                   for arm, replies in reviews.items()}
    drafted = dict(done)
    for at, one in reviews[REVIEWERS[0]].items():
        if at in texts and not faults(texts[at], str(one.get("译文", "")), TERMS, at in scaled):
            done[at] = one["译文"]
    json.dump({"id": article_id, "title": row["title"], "body": row["body_md"], "texts": texts, "chinese": done,
               "drafted": drafted, "reviews": reviews, "names": names,
               "history": history, "spent": spent}, sys.stdout, ensure_ascii=False)
    yuan = sum(one["prompt_cache_miss_tokens"] + 0.02 * one["prompt_cache_hit_tokens"] + 4 * one["completion_tokens"]
               for one in spent) / 1e6
    print(f"{len(texts)} 段，{len(spent)} 次请求，{yuan:.3f} 元，{time.monotonic() - began:.0f} 秒，"
          f"挑出毛病的段 {[len(one) for one in history]}，剩下 {bad}", file=sys.stderr)


def main() -> None:
    key = deepseek_api_key()
    if sys.argv[1:]:
        whole(key, int(sys.argv[1]))
        return
    given = []
    with connect(Settings.from_env()) as conn:
        for article_id, heading, size in PICKS:
            row = conn.execute("SELECT title, body_md FROM articles WHERE id = %s", (article_id,)).fetchone()
            given.append({"id": article_id, "title": row["title"], "texts": passages(row["body_md"], heading, size)})
    with ThreadPoolExecutor(len(PICKS) * len(ARMS)) as pool:
        asked = {(at, arm): pool.submit(translate, key, arm, one["texts"])
                 for at, one in enumerate(given) for arm in ARMS}
        for (at, arm), waiting in asked.items():
            try:
                given[at][arm] = waiting.result()
            except Exception as error:  # noqa: BLE001 一截没译成，别的照样交回
                given[at][arm] = {"error": str(error)}
            print(given[at]["id"], arm, given[at][arm].get("usage", given[at][arm]), file=sys.stderr)
    json.dump(given, sys.stdout, ensure_ascii=False)


if __name__ == "__main__":
    main()
