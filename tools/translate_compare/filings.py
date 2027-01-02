"""美股财报整份译成中文，思考开几档各要多少钱、译得差多少：同几截原文各译一遍，不写库。

    docker compose run --rm -T --no-deps app python - < tools/translate_compare/filings.py > ~/filings-compare.json

三种译法：off 关掉思考，low 低档，max 是站内译制用的档。提示词都用问库给财报配中文的那一份（ask_chinese.PROMPT），
一截一次请求。每截结果带着译文、用量、用时，和核数（ask_chinese.wrong）挑出来的毛病。一共约 2.5 万个字母，
非高峰价几美分。

后面加 `- 文章编号`，把这一份的正文整份译一遍（表格、标题不译）：先关着思考译，一次六千个字母；只写了数的金额先由程序
配上单位；核数挑出毛病的段再用低档重译一次。开市客一份年报约 1 美分。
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


def whole(key: str, article_id: int) -> None:
    """整份译一遍：段按先后编号，毛病和两道各自的用量一起交回。"""
    with connect(Settings.from_env()) as conn:
        row = conn.execute("SELECT title, body_md FROM articles WHERE id = %s", (article_id,)).fetchone()
    batches: list[dict[str, str]] = [{}]
    scale = ""
    for at, line in enumerate(row["body_md"].split("\n")):
        line = line.strip()
        if line.startswith("## "):
            scale = ""
        if (said := glossary.declared(line)) and line[:1] in "#(":
            scale = said
        if line[:1] in ("", "#", "|", "[") or not re.search("[A-Za-z]{3}", line):
            continue
        if sum(map(len, batches[-1].values())) > 6000:
            batches.append({})
        batches[-1][str(at)] = glossary.scaled(line, scale) if scale else line
    with ThreadPoolExecutor(8) as pool:
        first = list(pool.map(lambda texts: translate(key, "off", texts), batches))
        again = [{at: text for at, text in texts.items() if at in reply["wrong"]}
                 for texts, reply in zip(batches, first, strict=True)]
        second = list(pool.map(lambda texts: translate(key, "low", texts), [texts for texts in again if texts]))
    json.dump({"id": article_id, "title": row["title"], "body": row["body_md"], "batches": batches, "first": first,
               "second": second}, sys.stdout, ensure_ascii=False)
    for name, replies in (("off", first), ("low", second)):
        print(name, len(replies), "次，毛病", sum(len(reply["wrong"]) for reply in replies), {
            count: sum(reply["usage"][count] for reply in replies)
            for count in ("prompt_cache_hit_tokens", "prompt_cache_miss_tokens", "completion_tokens")}, file=sys.stderr)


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
