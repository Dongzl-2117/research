"""作者的「原话」其实是他在文章里引来的：注明引自哪里，不算成他说的。

Ben Thompson 常先整段引一段彭博、《华尔街日报》或者别人的文章，再说自己的看法。存下来给模型读的正文里看不出哪几段是
引的，它挑来当原话的英文句子，8,559 句里有 225 句是别人写的（12-25 在正式库里数的，出处逐条读过），公司页上全摆在
他名下。

``body_md`` 里引用的段落以「>」开头，出处写在前一段的最后一句：「From [Bloomberg](https://…):」。他也常引自己以前写的，
那里写着「I wrote」，或者链接指回他自己的文章，或者同一句在他别的文章的正文里找得到，这些照旧是他的话。那一句没有链接的
只写「文中引用」：整段里更早的链接多半说的是别的事。
"""

from __future__ import annotations

import re

UNNAMED = "文中引用"
SHORTEST = 6

_LINK_TO = re.compile(r"\]\([^()\s]*(?:\([^()\s]*\)[^()\s]*)*\)")
_NOT_LETTERS = re.compile(r"[\W_]+")
# 链接：(显示的字, 网站)。指到他自己文章的有时写成「../2019/….md」，网站那一格是空的。
_LINK = re.compile(r"\[([^\]]+)\]\((?:https?://([^/)\s]+)|[^)\s]*\.md\b)")
# 「M.G. Siegler」「Mark D. Mill」里的点不是句号。
_SENTENCE = re.compile(r"(?<=[.!?])(?<!\b[A-Z]\.)[\"”’)]*\s+(?=[A-Z\[*“\"])")
_WROTE = re.compile(
    r"\bI(?:[’']ve|[’']d| have| had)?\s+(?:\w+\s+){0,2}(?:wrote|written|said|argued|noted|explained|made|laid|described"
    r"|put|observed|concluded|asked|predicted|posited|declared)\b|\bmy (?:own |previous |original |earlier )?"
    r"(?:Daily |Weekly )?(?:Update|Article|conclusions?|piece|post)\b", re.I
)
# 链接上的字是报纸、网站或者那篇文章的名字：几个大写开头的词。「On his blog」「February 2021 Update」不是，写网址。
_WORD = r"[A-Z][\w’'.&-]*"
_NAME = re.compile(rf"(?:(?:From|According to|the)\s+)*({_WORD}(?:\s+(?:of|the|and|&|{_WORD})){{0,4}})")
# 一句里有几个链接时，字上写着「谁的文章」「谁写的」的那个是出处。
_PIECE = re.compile(r"\b(?:take|post|piece|article|column|essay|report|wrote|writes)\b", re.I)
# 链接上的字不是名字的，照网站写它平常叫什么，同一家报纸不一会儿叫 Bloomberg 一会儿叫 bloomberg.com。只收引得多的；
# 光是放文件的地方（财报新闻稿、判决书的原件）说不出是谁的，写空的。
_SITES = {
    "bloomberg.com": "Bloomberg", "nytimes.com": "New York Times", "wsj.com": "Wall Street Journal",
    "theverge.com": "The Verge", "ft.com": "Financial Times", "reuters.com": "Reuters", "techcrunch.com": "TechCrunch",
    "theinformation.com": "The Information", "recode.net": "Recode", "washingtonpost.com": "Washington Post",
    "vox.com": "Vox", "cnbc.com": "CNBC", "newyorker.com": "The New Yorker", "fortune.com": "Fortune",
    "wired.com": "Wired", "zdnet.com": "ZDNet", "buzzfeed.com": "BuzzFeed", "businessinsider.com": "Business Insider",
    "businessweek.com": "Businessweek", "theatlantic.com": "The Atlantic", "theguardian.com": "The Guardian",
    "variety.com": "Variety", "cnet.com": "CNET", "arstechnica.com": "Ars Technica", "forbes.com": "Forbes",
    "seekingalpha.com": "Seeking Alpha", "daringfireball.net": "Daring Fireball", "sixcolors.com": "Six Colors",
    "wikipedia.org": "Wikipedia", "twitter.com": "Twitter", "x.com": "X", "facebook.com": "Facebook",
    "youtube.com": "YouTube", "youtu.be": "YouTube", "linkedin.com": "LinkedIn", "medium.com": "Medium",
    **dict.fromkeys((
        "q4cdn.com", "cloudfront.net", "shareholder.com", "courtlistener.com", "officeapps.live.com", "archive.org",
        "scribd.com", "documentcloud.org", "amazonaws.com", "dropbox.com"), ""),
}
# 别人写来的，说的是他的文章：「A reader writes with regards to my …」「… in response to my piece」。
_TO_HIM = re.compile(r"\b(?:regards?|respon(?:se|ds?|ded)|reply|replied)\s+to\s+my\b", re.I)


def letters(text: str) -> str:
    """只剩字母、汉字和数字，不分大小写。链接的地址去掉，显示的字留着。"""
    return _NOT_LETTERS.sub("", _LINK_TO.sub("]", str(text or ""))).lower()


def blocks(body_md: str) -> list[tuple[str, str]]:
    """正文里整段引用的，一处一对：（引用的字, 引用前面那一段）。"""
    found, block, before = [], [], ""
    for line in [*(body_md or "").split("\n"), ""]:
        if line.lstrip().startswith(">"):
            block.append(line)
            continue
        if block and line.strip():
            found.append(("\n".join(block), before))
            block = []
        if line.strip():
            before = line.strip()
    if block:
        found.append(("\n".join(block), before))
    return found


def credit(quote: str, body_md: str, source_id: str) -> str | None:
    """这句原话引自哪里：「文中引自 Bloomberg」，看不出的写「文中引用」。作者引自己的是空串；不在引用里的是 None。"""
    wanted = letters(quote)
    if len(wanted) < SHORTEST:
        return None
    before = next((before for text, before in blocks(body_md) if wanted in letters(text)), None)
    return None if before is None else source_of(before, source_id)


def source_of(before: str, source_id: str) -> str:
    """整段引用的一处引自哪里，照它前面那一段看。作者引自己的是空串。"""
    last = _SENTENCE.split(before)[-1]
    links = _LINK.findall(last)
    others = [link for link in links if link[1] and source_id not in link[1].lower()]
    his = _WROTE.search(last) and not _TO_HIM.search(last)
    if others and not (his and len(links) > len(others)):
        return _source(*([link for link in others if _PIECE.search(link[0])] or others)[-1])
    if (links or _WROTE.search(before)) and not _TO_HIM.search(last):
        # 他登过的采访：引来的多半是受访的人说的。
        return UNNAMED if re.search(r"\binterview", before, re.I) else ""
    return UNNAMED


def _source(shown: str, site: str) -> str:
    """报纸、网站的名字照写，那篇文章、那本书的名字加书名号，都认不出的写网址。拉丁字母前面空一格。"""
    name, site = re.sub(r"[’']s$", "", shown.strip("*_ ")), re.sub(r"^www\.", "", site.lower())
    named = _NAME.fullmatch(name)
    if not named or len(name) > 40:
        usual = next((usual for host, usual in _SITES.items() if f".{site}".endswith(f".{host}")), site)
        return f"文中引自 {usual}" if usual else UNNAMED
    short = re.sub(r"^The ", "", named[1])
    initials, host = "".join(word[0] for word in short.split()).lower(), max(site.split("."), key=len)
    its_own = letters(short) in letters(site) or host in letters(short) or (len(initials) > 1 and initials in site)
    return f"文中引自 {named[1]}" if its_own else f"文中引自《{named[1]}》"


def written_before(conn, quote: str, source_id: str, article_id: int) -> bool:
    """同一句在同一位作者别的文章里，是他自己写在正文里的。"""
    wanted = letters(quote)
    rows = conn.execute(
        "SELECT body_md FROM articles WHERE source_id = %s AND id <> %s AND strpos(body_text, %s) > 0 LIMIT 8",
        (source_id, article_id, quote.strip()),
    ).fetchall()
    return any(
        wanted in letters("\n".join(line for line in row["body_md"].split("\n") if not line.lstrip().startswith(">")))
        for row in rows
    )


def label(conn, quote: str, article: dict) -> str:
    """页面上写在原话后面的那几个字；作者自己说的是空串。article 要有 id、source_id、body_md。"""
    shown = credit(quote, article["body_md"], article["source_id"])
    return "" if not shown or written_before(conn, quote, article["source_id"], article["id"]) else shown
