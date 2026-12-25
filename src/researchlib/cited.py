"""作者的「原话」其实是他在文章里引来的：注明引自哪里，不算成他说的。

Ben Thompson 常先整段引一段彭博、《华尔街日报》或者别人的文章，再说自己的看法。存下来给模型读的正文里看不出哪几段是
引的，它挑来当原话的英文句子，8,559 句里有 225 句是别人写的（12-25 在正式库里数的，出处逐条读过），公司页上全摆在
他名下。

``body_md`` 里引用的段落以「>」开头，出处写在前一段的最后一句：「From [Bloomberg](https://…):」。那一句没有链接的只写
「文中引用」：整段里更早的链接多半说的是别的事。

他也常引自己以前写的（12-25 在云端的副本里数，12,082 处里两成多），那些照旧是他的话。认的办法按可靠的先后：

- 同样的话在他更早的文章里，是他自己写在正文里的（``own_words``、``written_before``）。这一条最准，别的线索都让着它。
- 那一句的链接指到别人那里：是别人的。
- 那一句说「I wrote …」：是他自己的，那篇多半没收进库。「I asked …」「… in an interview」引出来的是对方的回答，不算。

只有链接指回他自己文章的看不出。前面几条都对不上的 200 处逐条读过，四分之三是别人说的：受访的人、电话会上的高管、
来信的读者。
"""

from __future__ import annotations

import re

from researchlib.web_export import is_web_export, join_web_export_lines

UNNAMED = "文中引用"
SHORTEST = 6
# 一句话少于这么多个字母，看不出是谁写的：「Of course.」谁都会说。
TELLING = 20

_LINK_TO = re.compile(r"\]\([^()\s]*(?:\([^()\s]*\)[^()\s]*)*\)")
_NOT_LETTERS = re.compile(r"[\W_]+")
# 链接：(显示的字, 网站)，图片不算。指到他自己文章的有时写成「../2019/….md」，网站那一格是空的。
_LINK = re.compile(r"(?<!!)\[([^\]]+)\]\((?:https?://([^/)\s]+)|[^)\s]*\.md\b)")
# 2026 年夏天起，订阅来的文章里链接都先过这个网站，指到哪里看不出，出处只能照链接上的字认。
_TRACKED = "passport.online"
# 「M.G. Siegler」「Mark D. Mill」里的点不是句号。
_SENTENCE = re.compile(r"(?<=[.!?])(?<!\b[A-Z]\.)[\"”’)]*\s+(?=[A-Z\[*“\"])")
# 「I wrote」「I’ve previously explained」「my Article」。「The piece I linked above noted」不是他写的。
_WROTE = re.compile(
    r"\bI(?:[’']ve|[’']d)?\s+(?:(?:have|had|also|already|first|just|once|then|even|only|long|myself|\w+ly)\s+){0,3}"
    r"(?:wrote|written|said|argued|noted|explained|made|laid|described|observed|concluded|predicted|posited|declared)\b"
    r"|\bmy (?:own |previous |original |earlier )?(?:Daily |Weekly )?(?:Update|Article|conclusions?|piece|post)\b", re.I
)
# 「As I noted, Cook said:」：在说话的是别人。「I wrote a post that explained …」「… and concluded」还是他。
_SAID = re.compile(
    r"(?<!\bthat )(?<!\bwhich )(?<!\band )\b(?:said|says|told|wrote|writes|noted|notes|argued|argues|explained|explains"
    r"|answered|replied|responded|added|adds|posted|concluded|concludes|stated|states|continued|continues)\b", re.I
)
_CLAUSE = re.compile(r"[;—–]\s")
# 他去问来的，和别人写来说他文章的：「I asked …」「A reader writes with regards to my …」「… in response to my piece」。
_ANSWERED = re.compile(
    r"\b(?:asked|interview(?:ed|s)?)\b|\b(?:regards?|respon(?:se|ds?|ded)|reply|replied)\s+to\s+my\b", re.I
)
# 停在冒号上的，后面是引来的。冒号后面可以有收尾的星号、一个脚注号。
COLON = re.compile(r"[:：]\W*\d{0,2}\W*$")
# 列表里的一条、加粗开头的一段、小标题。
_LISTED = re.compile(r"\s*(?:[-*#]|\d+[.)]\s)")
# 一句一句拆开，冒号后面接着说的也拆；用空格拼回去，一个字不少。
_APART = re.compile(r"(?:(?<=[.!?:])|(?<=[.!?:][\"”’)]))\s+")
# 正文里夹着引号的一句：多半是别人说的，不算他自己写的。几段连着引的，前几段末尾没有收尾的引号。
INLINE = re.compile(r"“[^”\n]{20,}”?")
# 采访不算他自己写的文章：受访的人说的话，在那里也是平常的一段。
NOT_INTERVIEW = r"a.title !~* '\m(interviews?|conversation with)\M'"
# 链接上的字是报纸、网站或者那篇文章的名字：几个大写开头的词。「On his blog」「February 2021 Update」不是，写网址。
_WORD = r"[A-Z][\w’'.&-]*"
_NAME = re.compile(rf"(?:(?:From|According to|Here[’']s|the)\s+)*({_WORD}(?:\s+(?:of|the|and|&|{_WORD})){{0,4}})")
# 一句里有几个链接时，字上写着「谁的文章」「谁写的」的那个是出处。
_PIECE = re.compile(r"\b(?:take|post|piece|article|column|essay|report|wrote|writes)\b", re.I)
# 公司自己说的、交的，写是哪一种，不写登在哪个网站：「CFO said on [the earnings call](https://seekingalpha.com/…)」。
_SPOKEN = {
    "业绩电话会": r"\b(?:earnings|conference|investors?|analysts?) (?:call|interview)\b|\bthe call\b",
    "致股东的信": r"\b(?:share(?:holder|owner)s?|investors?)\b.*\bletter\b|\bletter to (?:share|invest)",
    "招股书": r"\b[SF]-1\b|\bprospectus\b",
}
# 这两样公司自己的网站上也登：认得出是哪家的网站就写网址，写得更清楚。
_POSTED = {
    "财报": r"\b10-[KQ]\b|\bannual report\b|\bearnings (?:release|report|statement)\b",
    "新闻稿": r"\bpress release\b",
}
# 网站平常叫什么，同一家报纸不一会儿叫 Bloomberg 一会儿叫 bloomberg.com。只收引得多的；Seeking Alpha 登的都是电话会的
# 记录；光是放文件的地方（财报新闻稿、判决书的原件）说不出是谁的，写空的。
_SITES = {
    "bloomberg.com": "Bloomberg", "nytimes.com": "New York Times", "wsj.com": "Wall Street Journal",
    "theverge.com": "The Verge", "ft.com": "Financial Times", "reuters.com": "Reuters", "techcrunch.com": "TechCrunch",
    "theinformation.com": "The Information", "recode.net": "Recode", "washingtonpost.com": "Washington Post",
    "vox.com": "Vox", "cnbc.com": "CNBC", "newyorker.com": "The New Yorker", "fortune.com": "Fortune",
    "wired.com": "Wired", "zdnet.com": "ZDNet", "buzzfeed.com": "BuzzFeed", "businessinsider.com": "Business Insider",
    "businessweek.com": "Businessweek", "theatlantic.com": "The Atlantic", "theguardian.com": "The Guardian",
    "variety.com": "Variety", "cnet.com": "CNET", "arstechnica.com": "Ars Technica", "forbes.com": "Forbes",
    "theathletic.com": "The Athletic", "daringfireball.net": "Daring Fireball", "sixcolors.com": "Six Colors",
    "wikipedia.org": "Wikipedia", "twitter.com": "Twitter", "x.com": "X", "facebook.com": "Facebook",
    "youtube.com": "YouTube", "youtu.be": "YouTube", "linkedin.com": "LinkedIn", "medium.com": "Medium",
    "seekingalpha.com": "业绩电话会",
    "axios.com": "Axios", "qz.com": "Quartz", "politico.com": "Politico", "platformer.news": "Platformer",
    "9to5mac.com": "9to5Mac", "gigaom.com": "GigaOm", "hbr.org": "Harvard Business Review", "engadget.com": "Engadget",
    **dict.fromkeys((
        "q4cdn.com", "cloudfront.net", "shareholder.com", "corporate-ir.net", "courtlistener.com", "archive.org",
        "officeapps.live.com", "scribd.com", "documentcloud.org", "amazonaws.com", "dropbox.com", "docs.google.com",
    ), ""),
}


def letters(text: str) -> str:
    """只剩字母、汉字和数字，不分大小写。链接的地址去掉，显示的字留着。"""
    return _NOT_LETTERS.sub("", _LINK_TO.sub("]", str(text or ""))).lower()


# 常引的报纸、网站：{只剩字母: 平常的叫法}。
_USUAL = {letters(usual).removeprefix("the"): usual for usual in _SITES.values() if usual.isascii() and usual}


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
    """整段引用的一处引自哪里，照它前面那一段看。那一句说了是作者自己写的，空串。"""
    last = _SENTENCE.split(before)[-1]
    links = [(shown.strip("*_ "), site.lower()) for shown, site in _LINK.findall(last)]
    others = [link for link in links if link[1] and source_id not in link[1] and _TRACKED not in link[1]]
    if others:
        return _from(_source(*([link for link in others if _PIECE.search(link[0])] or others)[-1]))
    if _his(last):
        return ""
    tracked = [_tracked(shown, last) for shown, site in links if _TRACKED in site]
    return _from(next(filter(None, reversed(tracked)), "") or _kind(_LINK_TO.sub("]", last), _SPOKEN))


def _from(name: str) -> str:
    """拉丁字母前面空一格。"""
    return f"文中引自{' ' * name[0].isascii()}{name}" if name else UNNAMED


def _his(last: str) -> bool:
    """这一句说下面是他自己写的：停在冒号上，最后半句里最后在说话的是「I」。"""
    clause = _CLAUSE.split(_LINK_TO.sub("]", last))[-1]
    wrote = [found.end() for found in _WROTE.finditer(clause)]
    return bool(wrote and COLON.search(last) and not _ANSWERED.search(last) and not _SAID.search(clause, wrote[-1]))


def _kind(text: str, kinds: dict[str, str]) -> str:
    return next((kind for kind, words in kinds.items() if re.search(words, text, re.I)), "")


def _known(name: str) -> str:
    """常引的报纸、网站平常的叫法：「The Wall Street Journal」是 Wall Street Journal。不认得的是空串。"""
    return _USUAL.get(letters(name).removeprefix("the"), "")


def _source(shown: str, site: str) -> str:
    """链接上的字、指到的网站，写成引自哪里。报纸、网站写平常的叫法，文章、书的名字加书名号，都不是的写网址。空的是看不出。"""
    name, site = re.sub(r"[’']s$", "", shown), re.sub(r"^www\.", "", site)
    usual = next((usual for host, usual in _SITES.items() if f".{site}".endswith(f".{host}")), None)
    if kind := _kind(name, _SPOKEN) or usual == "" and _kind(name, _POSTED):
        return kind
    named = _NAME.fullmatch(name)
    if known := named and _known(named[1]) or usual:
        return known
    if usual is None and (not named or len(name) > 40):
        return site
    if not named:
        return ""
    short = re.sub(r"^The ", "", named[1])
    initials, host = "".join(word[0] for word in short.split()).lower(), max(site.split("."), key=len)
    its_own = letters(short) in letters(site) or host in letters(short) or (len(initials) > 1 and initials in site)
    return named[1] if its_own else f"《{named[1]}》"


def _tracked(shown: str, last: str) -> str:
    """看不出指到哪里的链接，照上面的字认：「this New York Times article」，「From [MacStories]」。"""
    named = _NAME.fullmatch(re.sub(r"[’']s$", "", shown))
    if named and re.search(rf"\b(?:from|at|on|by|via)\s+(?:the\s+)?\[\W*{re.escape(shown)}", last, re.I):
        return _known(named[1]) or named[1]
    said = next((usual for usual in _USUAL.values() if re.search(rf"\b{re.escape(usual)}\b", shown)), "")
    return _kind(shown, _SPOKEN | _POSTED) or said


def own_words(body_md: str) -> str:
    """作者自己写在正文里的几段。引来的不要，看着像他写的这几种也不要：

    - 同一篇里引来的话，不带「>」又写了一遍：归档导出时一条引文写两份（``nested_copies``）。12-25 在正式库上把别人的话
      当成他写过的，多半是这么来的。
    - 停在冒号上的一句，后面那一段：2026 年有些文章的引用格式丢了。列表、加粗开头的几条是他自己分的，留着。
    - 列表里的一条导出时写成一行，夹在里面的引文也在这一行里：一句一句比，引来的那几句去掉。
    - 夹在引号里的一句。
    """
    lines = (join_web_export_lines(body_md) if is_web_export(body_md) else body_md).split("\n")
    # 不带格式的那一份碰到链接、加粗就断行，一段接成一长串才比得上。
    quoted = "".join(letters(line) for line in lines if line.lstrip().startswith(">"))
    kept, led = [], False
    for line in filter(str.strip, lines):
        if not line.lstrip().startswith(">") and (not led or _LISTED.match(line)) and letters(line) not in quoted:
            his = (one for one in _APART.split(line) if len(said := letters(one)) < TELLING or said not in quoted)
            kept.append(INLINE.sub("", " ".join(his)))
        led = bool(COLON.search(line)) and not _LISTED.match(line)
    return "\n".join(kept)


def written_before(conn, quote: str, source_id: str, article_id: int) -> bool:
    """同一句在同一位作者更早的文章里，是他自己写在正文里的。"""
    wanted = letters(INLINE.sub("", quote))
    if len(wanted) < SHORTEST:
        return False
    rows = conn.execute(
        "SELECT a.body_md FROM articles a JOIN articles here ON here.id = %s"
        " AND a.published_at < here.published_at + interval '1 day'"
        f" WHERE a.source_id = %s AND a.id <> here.id AND {NOT_INTERVIEW} AND strpos(a.body_text, %s) > 0"
        " ORDER BY a.published_at LIMIT 8",
        (article_id, source_id, quote.strip()),
    ).fetchall()
    return any(wanted in letters(own_words(row["body_md"])) for row in rows)


def label(conn, quote: str, article: dict) -> str:
    """页面上写在原话后面的那几个字；作者自己说的是空串。article 要有 id、source_id、body_md。"""
    shown = credit(quote, article["body_md"], article["source_id"])
    return "" if not shown or written_before(conn, quote, article["source_id"], article["id"]) else shown
