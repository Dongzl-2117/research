"""摘要里「原文没有给出理由」这类半句拿掉：读者要看的是写了什么，不是没写什么。

一两句话的帖子没有理由、数据、风险可写，模型凑不够要点，就写「原文没有说明为什么会这样」「作者没有讨论风险和验证指标」。
正式库七千多篇摘要里有六百多处（12-26 数的），几乎都在正文不到三百字的短帖上。它们挂在原文上面，比原文还长；要点又拿去
找原文（statements），问「风险」会找到「原文没有讨论风险」的那篇。

只拿掉一整个半句，从「原文没有……」到句号，剩下的一字不改；整句都是的拿掉整句。下面这些留着：

- 交代话是谁说的、作者自己没有表态：「原文没写出处」「方伟没有写自己的看法」。拿掉了会以为是作者的判断。
- 「原文没有……」后面还接着讲了别的事，或者前面是「虽然……」「……以后」，拿掉就接不上。
- 说的是公司、管理层没有给出什么：那是原文写到的事。
- 「作者未确认该消息是否属实」：前面那句是真是假，读者要知道。
"""

from __future__ import annotations

import re

# 引号、书名号、括号里的字不看：「把这一未反应当作机会」「（作者未具名）」都不是在说原文没写什么。
_QUOTED = re.compile(r"“[^”]*”|「[^」]*」|『[^』]*』|《[^》]*》|\"[^\"]*\"|（[^（）]*）")
_SENTENCE = re.compile(r"[^。！？]+[。！？]*")
_CLAUSE = re.compile(r"[^，；]+[，；]?")
_NOT = r"(?:并没有|没有|并未|尚未|均未|未|没)"
_NO = re.compile(_NOT)
# 半句开头的连接词。
_LINK = re.compile(
    r"但是?|不过|只是|然而|而且?|并且?|且|同时|另外|此外|因此|所以|至于[^，；]{1,16}?(?=原文|正文|文中|作者)")
_EXCEPT = re.compile(r"除[^，；]{1,40}?外")
# 主语：说的是这篇东西，或者写它的人。
_TEXT = r"原文|正文|全文|文中|文章|本文|该文|这篇(?:文章|帖子)?|帖子|截图|图片|图[中里]|评论区?|作者"
# 主语和「没有」中间只许隔着这些：「原文里也没有」「作者对此并没有」「原文就护城河没有」。
_BETWEEN = re.compile(r"[里中内]|的?(?:其余|其他)部分|及|也|都|均|同样|另|并|仍|还|则|对|就|为此|本身|自己|只|在|除")
_TELL = re.compile(
    r"说明|说清|说出|给|展开|写|解释|论证|谈|涉及|提供|列出|提到|提及|提出|交代|讨论|披露|阐述|量化|点明|分析|指出|标注|注明|"
    r"延伸|引申|形成|作出|做出|展示|显示|补充|包含|支撑")
# 后面跟着的几个半句还是同一回事：「也未提供数据」「因此无法核验」。
_ALSO = re.compile(rf"(?:也|亦|更|又|都|均|并)?就?(?:{_NOT}|无从|无法|不能|难以)|因此|所以|故|从而|这")
_WHOSE = re.compile(r"出处|(?:自己|他|她|本人)的(?:看法|观点|判断|答案|想法|态度)")
# 「凭什么这么判断，原文没有交代」：前面那半句问的就是没交代的事，一起拿掉。
_BARE = re.compile(rf"{_NOT}(?:进一步|具体|再|另外)?(?:说明|给出|展开|写明|写出|写|解释|交代|提及|提到)$")
_ASKED = re.compile(r"为什么|凭什么|为何|如何|怎么|是什么|多少|哪[些个家]|理由|原因|依据|机制|细节|能否|是否")
# 剩下半句话的开头，不成句：「由于正文不完整」「对如何避开这一点」「因此」「就可见正文而言」「标题里的加盟费」。
_HANGING = re.compile(
    r"(?:由于|因为|对于|关于|如果|若)[^是]*$|对.*?(?:是否|能否|如何|怎么|为什么)|(?:因此|所以|但|不过|另外|此外)$"
    r"|.*(?:而言|来说|来看)$|标题[中里]的[^是有写提说]*$")
# 前面是「虽然……」「……以后」的，拿掉后面就接不上。
_NEEDS_MORE = re.compile(r"虽|尽管|[后时]$")
_REACH = 20  # 主语到「没有」最多隔几个字
_NEAR = 14  # 「没有」后面几个字以内要说到「给出」「说明」
# 「原文只给出这一判断」：前面已经写了是什么判断，跟「没有展开」是一回事。
_ONLY_THIS = re.compile(
    r"[里中内]?(?:也|都)?[只仅](?:给出|给|提出|列出|留下|下了?|作出|做出|写了?|有|是|为|重复|停留在)了?"
    r"(?:上述|这|该|此|标题|结论|一句|判断)[^图表□]*$")


def _about_the_text(clause: str, who: re.Pattern) -> str:
    """这半句的主语是「原文」「作者」的，给主语后面的字；别的给空的。"""
    for lead in (_LINK, _EXCEPT, _LINK):
        found = lead.match(clause)
        clause = clause[found.end() :].lstrip("，") if found else clause
    subject = who.match(clause)
    return clause[subject.end() :] if subject else ""


def _not_told(rest: str) -> bool:
    """「没有给出……」「未展开……」。"""
    no = _NO.search(rest)
    if not no or no.start() > _REACH or (no.start() and not _BETWEEN.match(rest)):
        return False
    return bool(_TELL.search(rest[no.end() : no.end() + _NEAR]))


def _says_nothing(clause: str, who: re.Pattern) -> bool:
    """这半句说的是不是「原文没有写什么」。"""
    return _not_told(_about_the_text(clause, who))


def trim(text: str, names: tuple[str, ...] = ()) -> str:
    """拿掉只说原文没写什么的半句。names：页面上写的作者名，「方伟没有给出理由」也算。整段都是这种话的，交回空的。"""
    who = re.compile("|".join([_TEXT, *(re.escape(name) for name in names if name)]))
    masked = _QUOTED.sub(lambda found: "□" * len(found[0]), text)
    kept: list[str] = []
    for sentence in _SENTENCE.finditer(masked):
        start, end = sentence.span()
        clauses = [(start + one.start(), one[0].strip("，；。！？ ")) for one in _CLAUSE.finditer(sentence[0])]
        first = next((
            n for n, (_at, one) in enumerate(clauses)
            if _says_nothing(one, who)
            or (_ONLY_THIS.match(_about_the_text(one, who)) and n + 1 < len(clauses) and _not_told(clauses[n + 1][1]))
        ), None)
        if (
            first is None
            or "：" in clauses[first][1]
            or _WHOSE.search(text[clauses[first][0] : end])
            or not all(_says_nothing(one, who) or _ALSO.match(one) for _at, one in clauses[first + 1 :])
            or (first and _NEEDS_MORE.search(clauses[first - 1][1]))
        ):
            kept.append(text[start:end])
            continue
        if first:
            before, comma = clauses[first - 1][1], masked[clauses[first][0] - 1] == "，"
            asked = _BARE.search(clauses[first][1]) and _ASKED.search(before) and len(before) <= _REACH
            if _EXCEPT.fullmatch(before) or (comma and (_HANGING.match(before) or asked)):
                first -= 1
        rest = text[start : clauses[first][0]].rstrip("，； ")
        if rest.strip():
            kept.append(rest + "。")
    return "".join(kept).strip()
