"""知识星球的展示标题（方伟星球、乘风破浪，以及以后接进来的 kind: zsxq 来源）。

星球导出经常没有标题，或者把第一句截成「……」。卡片、文章页和重新导入时用这里的规则：

- 正文里有完整的第一句（问句也算）就用它，去掉句号，一般不超过 40 字。
  太长要收在逗号上时，最后一段只有几个字（「……，而且」）、或者收在拿逗号列举的半截上
  （「……不知道pc，手机，各类消费电子」），再往前收一个逗号。40 个字里没有能收的地方，或者收在那里只剩
  「根据2018年年报」「当没有人接盘的时候」这种没说到正题的开头，就往后看到第一个停顿，最多 60 个字。
- 库内标题去掉省略号后还是一句可用的话，优先于摘要，也优先于图片里的字。
- 复述摘要不能当标题。句子里出现「正文几乎」「文中未给」「作者开篇判断」，或「没有段永平本人的话」，就丢掉。
- 摘要和 flash 起的题常带转述的引子（「作者认为」「方伟判断，」「作者以国债利率为背景，主张」），
  卡片上本来就写着作者，引子去掉，留下判断本身。去掉后不够一句话的不动。
- 转发新闻的帖子，第一句开头的电头和出处（「IT之家 5 月 11 日消息，」「据彭博社报道，」「Tech 星球报道称，」）
  同样去掉：卡片上有日期，出处在正文里。不去掉的话句子太长收在逗号处，标题只剩电头。
- 图片里的字只在标题是「图片」、空标题，或去掉省略号后没有可用原句时才用，不用无关的配售截图。
  图片里的字一段一段排好，段与段之间空一行（一条消息一段），段尾没收句的当句号：两个人说的话不粘成一句当标题。
  消息前面的说话人（多是群友的昵称）不进标题。
- 还不够，就用日期加几个字。
- 标题不能空着，不能以「…」或「...」开头或结尾，也不用「无标题」「图片」这类占位（带引号、书名号同样算）。
  「下图」「如下：」这种引出图片的垫话也算占位。整行只是占位的（导出的标题行「「图片」」）不拿来抽句子，
  不然会和下一句粘成「「图片」 补充一句……」；已经粘上的重取。
  微信小程序卡片复制出来的地址（「#小程序://雪球/…」）也是占位，夹在句子里的抽句子时拿掉。
- 星球接口给的标题只是正文开头的十几个字，不带省略号。正文从这几个字开始、又没在这里断句，就补全成那一句。
  接口先把开头几行用空格接起来再截，标题会跨行，这时把这几行接起来补全。
- 标题以省略号收尾时，先去掉省略号再和正文对齐。正文里那一句不超过 40 字就整句用上；
  正文也是半截时，收到上一个逗号，不把「有两」这种没写完的半截留在标题上。
- 归档头（「- 作者：… - 时间：…」）混进标题的，重新取。
- 开头点名回复的网友（「@王小明 我后面会写一篇更细的……」）去掉，昵称是网友的，不进标题。
  昵称后面要跟空格或冒号才认，「@王小明我觉得」分不出昵称在哪断，不动。
- 评论区里的一问一答（「读者问：」「作者答：」）不拿来起题：读者的话不是作者的，作者的回复离开问题看不懂。
  以前有三十来篇只有图的帖子把读者的评论挂成了标题。作者自己写的评论只在页面上现用，不写进库。
- 问答帖导出的小标题「提问（网友 → 方伟Rey）」「回答（方伟Rey）」不是帖子的话，括号里是网友的昵称：
  抽句子时当成断句，不和「问：…」那行、下面的提问拼成一句。已经拼进标题的（10315）重新取。
- 公司名/话题名加冒号的壳标题（「泡泡玛特：」「西部矿业：」）也要补。
  完整分句以冒号收尾（「有两点感触很深：」）不是这种壳；冒号前超过 10 个字、引出下面 1. 2. 3. 的一句话
  （「跟一位王者十年的游戏玩家聊天：」）也不是，去掉冒号照用。
- 评论列表的界面残屑要修：「评论（1）」「评论(1)」，「 - 王小明（2026-10-28 09」这种名字加钟点，
  「评论里的回复」那一节的小标题，以及重复的「话题：」壳贴在评论头上。前面还剩一句可用的话就切掉残屑；
  只剩壳才起题。正文里只是提到「评论」的不算。抽句子时这些小标题当断句，「读者问：」「作者答：」一行一句。
- 网址不是帖子的话：标题里的、正文里的都去掉，带字的链接（「[主动下线调价助手背后……](https://…)」）留下字。
  不去掉的话，抽句子时会断在网址的「?」上，标题成了「app=newsarticle&categorynew=all&modulena」（27157）。
  只转了一条链接、一个字没写的，用摘要、图片里的字或日期。
- 同一句写了两遍的只用一遍：导出的标题行和正文第一行都是「关于携程的护城河：」，下面全是图，
  以前两行粘成「关于携程的护城河：关于携程的护城河」（23284）。这种六个字以上、带着「的」「关于」「如何」的一行
  是作者自己起的题，去掉冒号就用它，不换成摘要；「泡泡玛特：」这种光是一个名字的照旧补。
- 只有一个话题标签的（「#拼多多#」）和「泡泡玛特：」一样只是个名字，要补。附件用文件名（「📎 ……招股书.pdf」），
  不带扩展名和文件地址。「正文只有一条短链接」这种说明没有正文的话不当标题。
- 明显错字走 textutil.fix_obvious_typos（与 present_text.polish_display_text 同一张表），
  不在这里另维护，不改观点和口语。
- 引号、书名号、括号配不上对的（截出来的句子只剩前引号「“估值越低，…越有利」）要补：
  只差这一个符号就去掉它，原标题照用；从正文收出来的句子里落单的符号也去掉。
  开头「1）」「一）」这种编号的半个括号本来就单用，不算。

读者帖的「读者帖」标在作者行，不写进标题。

别的来源也有拿正文第一段当标题的（雪球黑黑无常的短帖），由 shorten_long_title 收成第一句。
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from researchlib.boilerplate import strip_meta
from researchlib.textutil import (
    _EDGE_ELLIPSIS,
    _TRAILING_ELLIPSIS,
    ELLIPSIS_RUN,
    MARK_PAIRS,
    argumentative_excerpt,
    balance_marks,
    drop_export_stub,
    fix_obvious_typos,
    lonely_marks,
)
from researchlib.wechat_dialogue import split_speaker
from researchlib.zsxq_comments import drop_guest_comments_text

FANGWEI_ZSXQ = "fangwei-zsxq"
TITLE_LIMIT = 40

# 写法和原因见 textutil.ELLIPSIS_RUN（占有量词，不回溯，审核 I1）。
_ELLIPSIS_END = re.compile(_TRAILING_ELLIPSIS)
_HEADING = re.compile(r"^#{1,6}\s+", re.M)
# 问答导出的小标题「提问（网友 → 方伟Rey）」「回答（方伟Rey）」：括号里是网友的昵称，不是帖子的话。
# 抽句子时当成断句，不和上一行的「问：…」、下一行的提问拼成一句；已经拼进标题的要重取。
# 检索文字（body_text）里这两行只剩「提问」「回答」，单独成行的也一样。
_QA_LINE = re.compile(r"^[ \t]*(?:#{1,6}[ \t]+)?(?:提问|回答)[ \t]*(?:[（(][^（）()\n]+[）)])?[ \t]*$", re.M)
_QA_ASKER = re.compile(r"提问\s*[（(][^（）()]*(?:→|->)[^（）()]*[）)]")
# 评论区的小标题（「## 评论里的回复」「## 评论（3）」）不是帖子的话，「读者问：」「作者答：」这种一行是一句。
# 不当断句的话，只有图的帖会把小标题和下一行粘成「评论里的回复 读者问」（23860）。
_COMMENT_SECTION = re.compile(r"^[ \t]*(?:#{1,6}[ \t]+)?评论(?:里的回复|[ \t]*[（(]\d+[）)])[ \t]*$", re.M)
_LABELED_LINE = re.compile(r"(?m)^([ \t]*(?:读者问|作者答|网友|方伟)[ \t]*[：:].*?[^。！？!?\s])[ \t]*$")
# 评论区里的一问一答。读者的话不是作者的，作者的回复离开问题也看不懂（23353「新年快乐呀方总！」「哈哈新年快乐」），
# 都不拿来起题。
_REPLY_LINE = re.compile(r"(?m)^[ \t]*(?:读者问|作者答|网友)[ \t]*[：:].*$")
_IMAGE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_MARKUP = re.compile(r"[*_`]+")
_BULLET = re.compile(r"(?m)^[ \t]*[-•·][ \t]+")
# 图里转发的聊天记录，每条上面一行是「昵称 2026-02-13 18:23」：不是帖子的话，昵称多半还是网友的。
# 以前拿它当了标题，冒号处一截成了「- 王小明2026-02-13 18」，写进库以后再也不补。
_STAMP = r"\d{4}[-/.]\d{1,2}[-/.]\d{1,2}[ \t]*\d{1,2}(?:[:：]\d{2}){0,2}[ \t]*"
_STAMP_TAIL = re.compile(_STAMP + r"$")
# 评论区每条上面也有一行「- **方伟Rey**（2026-10-31 09:26）」，钟点外面包着括号。
# 只有一个小程序地址的帖子（24027），去掉地址以后下一句就是这行，以前会截成「方伟Rey2026-10-31 09」。
_STAMP_LINE = re.compile(r"(?m)^[^\n]{0,30}?" + _STAMP + r"[)）]?[ \t]*(?:\n|$)")
# 转述的引子：「作者认为」「方伟判断，」「作者以国债利率为背景，主张」「作者借段永平的话判断，」。
# 「方伟说过的」「作者认为的」是句子本身，不是引子。
# 「说」后面是「明」「服」「法」「话」「是」时是一个词，不是「作者说，」：摘要写「作者借一位玩家的体验说明：……」，
# 以前只去掉「作者借……说」，标题成了「明：持续付费和高频游玩……」（24030）。「说明」整个算引子。
_NARRATOR_LEAD = (
    r"(?:方伟|作者|星主|笔者)"
    r"(?:(?:以|借|从)[^，,。；;！？!?]{1,30}?(?:[，,]\s*)?)?"
    r"(?:认为|觉得|判断|指出|提到|说明|说(?![明服法话是])|表示|写道|主张|强调"
    r"|的(?:核心|主要)?(?:判断|观点|看法|结论)是)(?![过的了得])"
    r"[，,：:\s]*"
)
_NARRATOR = re.compile("^" + _NARRATOR_LEAD)
# 星主在帖子开头点名回复的网友：「@王小明 我后面会写……」「回复@李四：……」。
_MENTION_NAME = r"(?:回复\s*)?@[^\s@，,。！？!?：:；;、（）()「」“”]{1,24}"
_MENTION = _MENTION_NAME + r"(?:[ \t\u3000\xa0]+|[：:][ \t\u3000\xa0]*)"
_MENTION_LEAD = re.compile(rf"^(?:{_MENTION})+")
# 整个标题只剩被点名的昵称：帖子的话在下面几行或图里。
_MENTION_ONLY = re.compile(rf"^(?:{_MENTION})*{_MENTION_NAME}$")
_MENTION_LINE = re.compile(rf"(?m)^[ \t]*(?:{_MENTION})+")
# 转发的新闻开头的电头和出处：「IT之家 5 月 11 日消息，」「财联社10月30日电，」「据彭博社报道，」「Tech 星球报道称，」。
_MEDIA = r"[0-9A-Za-z一-鿿·&\- ]{1,16}?"
_NEWS_LEAD = (
    rf"(?:{_MEDIA}\s*)?(?:20\d{{2}}\s*年\s*)?\d{{1,2}}\s*月\s*\d{{1,2}}\s*日\s*"
    r"(?:[上下]午|早间|晚间|凌晨)?\s*(?:消息|电|讯)\s*[，,]\s*"
    rf"|据\s*(?:{_MEDIA}\s*)?(?:报道|消息)(?:称|说)?\s*[，,：:]\s*"
    rf"|{_MEDIA}\s*报道(?:称|说)\s*[，,：:]\s*"
)
_LEAD = re.compile(
    r"^(?:"
    + _NARRATOR_LEAD
    + rf"|(?:{_MENTION})+"
    + r"|这篇(?:文章|短帖)?(?:认为|在讲|讨论|说的是|写的是)[，,：:\s]*"
    r"|(?:读者问|作者答|作者补充|方伟|网友)\s*[：:]\s*"
    # 「2026年9月1日，瑞幸咖啡宣布……」开头的日期是电头，卡片上本来就有日期。不去掉的话，
    # 句子太长要在逗号处收时，标题只剩「2026年9月1日」（乘风破浪 1273）。
    r"|(?:(?:20\d{2}\s*年\s*)?\d{1,2}\s*月\s*\d{1,2}\s*日|20\d{2}[-./]\d{1,2}[-./]\d{1,2})\s*[，,]\s*"
    # 新闻的电头和出处同理：不去掉的话标题只剩「IT之家 5 月 11 日消息，Tech 星球报道称」（13364）。
    + "|"
    + _NEWS_LEAD
    + r")"
)
_SPAM = re.compile(r"扫码|二维码|长按识别|加微信|优惠券")
_FILLER = re.compile(
    r"^(?:大家好|各位好|早上好|晚上好|分享一下|转一下|如题|同上|呵呵+|哈哈+|嗯+|这个|就是|如下|见图|看图|上图|下图)"
    r"[，,。！？!?：:\s]*$"
)
_DANGLING = re.compile(r"[，,；;]\s*([^，,；;]{0,3})$")
_CJK = re.compile(r"[一-鿿]")
_MEANINGFUL = re.compile(r"[0-9A-Za-z一-鿿]")
_PLACEHOLDER = frozenset({"无标题", "未命名", "无题", "暂无标题", "图片", "见图", "短帖", "文件", "附件"})
# 微信里分享的小程序卡片，复制出来只剩一串地址「#小程序://雪球/Xm9H4vXxNcEEgAF」，不是帖子的话。
# 整个标题只是这串地址的（24027）算占位；夹在句子里的，抽句子时拿掉。
_SHARE = re.compile(r"#?小程序://[^\s。！？!?，,|｜]+")
_SHARE_ONLY = re.compile(r"(?:#?小程序://[^\s。！？!?，,|｜]+\s*)+")
# 附件那几行：「附件：」是导出加的小标题，「📎 高瓴消费合伙人李岳观点.pdf (0.5 MB)」只取文件名，自成一句（1636）。
_ATTACHMENT_HEAD = re.compile(r"(?m)^[ \t]*\**附件\**[ \t]*[：:]\**[ \t]*$")
_ATTACHMENT = re.compile(
    r"(?m)^[ \t]*(?:[-•·][ \t]+)?📎[ \t]*\[?([^\[\]\n]+?)\.[A-Za-z][A-Za-z0-9]{1,4}(?=[\]\s]|$)[^\n]*$"
)
# 带字的链接「[字](https://…)」；网址本身，连同导出时截断的「https://xueqiu....」「https:/...」「https...」。
_LINK = re.compile(r"\[((?:[^\[\]\n]++|\[[^\[\]\n]*+\])*+)\]\(\s*<?https?://[^)\n]*\)", re.I)
_URL_TEXT = (
    r"https?(?:://[^\s，。；！？、：（）()「」『』《》【】\[\]<>“”\"]*+(?:…++)?|:?/{0,2}(?:\.{3,}+|…++|$))"
)
_URL = re.compile(_URL_TEXT, re.I | re.M)
# 「亚马逊贝佐斯股东信：https://…」：冒号是引出网址的，跟着网址一起去掉。前面不到六个字的（「泡泡玛特：」）留着，
# 照旧按只有一个名字的壳补。
_URL_AT_END = re.compile(r"(?m)(?<=[^\s：:]{6})[ \t]*[：:][ \t]*(?:" + _URL_TEXT + r")[ \t]*$", re.I)
# 网址拿掉以后的位置（\0）：后面跟着标点、收尾括号的不留空；前面有话、后面也有话的断成两句。
_URL_EDGE = re.compile(r"\s*\0\s*(?=[，。；！？、）)」』》】\]])")
_URL_GAP = re.compile(r"(?<=[^\s，。；！？、：:（(「『《【\[\0])\s*\0[\s\0]*(?=\S)")
# 库里已经写进去的：断在「?」后面的一截网址（「from=fromcopylink」），和「[https://…](https」去掉括号后剩的「htt」。
_QUERY = re.compile(r"[\w.%~+\-]+=[\w.%~+\-=&/]*", re.A)
_URL_SCRAP = re.compile(r"(?:^|(?<=[^\s\d])\s+)h(?:t(?:t(?:ps?)?)?)?$", re.I)
# 「「图片」 虽然不体现在资产负债表……」：导出的占位标题行和下一句粘成了一个标题（23834）。
_PLACEHOLDER_LEAD = re.compile(r"^[「『“\"]\s*(?:图片|文件|见图|无标题|未命名|无题|暂无标题)\s*[」』”\"]\s+\S")
_DATE_ONLY = re.compile(r"\d{4}-\d{2}-\d{2}(?:\s+短帖)?")
# #206 以前引子只去掉到「说」，摘要里「作者借……说明：持续付费……」剩下「明：持续付费……」，
# 补标题时写进了库（24030）。现在的引子规则不会再这样截，库里已经有的认出来重取。
_SHUO_LEFTOVER = re.compile(r"^[明服法话是][：:]")
_BREAKS = "，,；;、：:"
# 省略号在开头、结尾或句子中间，都是截断，不是一句完整的话。
_CUT = re.compile(r"…+|⋯+|‥+|\.{3,}|．{3,}|。{2,}")
_EDGE_CUT = _EDGE_ELLIPSIS
# 只认开头的省略号。正文同一行「前半...后半」要把后半接回去，不能整行跳过。
_LEADING_CUT = re.compile(r"^" + ELLIPSIS_RUN + "++")
_DATE_FALLBACK = re.compile(r"^(?:\d{4}-\d{2}-\d{2}\s+)?短帖$")
# 以前入库补标题时读到了归档头那几行，标题成了「「图片」 - 作者：方伟Rey - 时间：2026-10-19 18」。
_ARCHIVE_META = re.compile(r"(?:^|\s)-\s*(?:作者|时间|类型|topic_id)\s*[：:]")
_SENTENCE_STOP = "。！？!?；;"
_PARAGRAPH_BREAK = re.compile(r"\n[ \t]*\n+")
_PARAGRAPH_CLOSERS = "」』”’）)】》\"'"
# 全角标点自带空白，跨行接回时后面不再加空格。
_FULLWIDTH_END = re.compile(r"[，。、：；！？）」』》】]$")
_SPACES = re.compile(r"\s+")
_MISSING_NOTE = re.compile(
    r"正文(?:为空(?!洞)|没有内容|没有实质|缺失|只有|仅有|只提供|仅提供|未能获取|没能取到|没有取到)|标题仅为|只是一张图|没有可摘的正文"
)
# 摘要在复述「这篇写了什么、没写什么」，不是帖子自己的那句话。
_NARRATION = re.compile(
    r"正文几乎|文中未给|作者开篇判断|没有(?:段永平|作者|他|星主)?本人的话|没有段永平的话"
)
# 识图之前写成的空壳：标题和导读是同一句「没有可读文字 / 正文为空」。
# 「正文为空洞…」这种真标题不要算进去。
_EMPTY_SHELL = re.compile(
    r"没有可读文字"
    r"|无法提炼"
    r"|没有可供概括"
    r"|没有任何(?:实质)?内容"
    r"|正文除标题"
    r"|除标题[^。\n]{0,40}外没有"
    r"|(?:本文|原文)?正文为空(?!洞)"
)
_MARKS = re.compile("[" + re.escape("".join(MARK_PAIRS) + "".join(MARK_PAIRS.values())) + "]")
_WRAP = re.compile(r"[\s（）()【】\[\]〔〕〈〉《》<>「」『』“”‘’\"'`＂＇。！？!?…·]+")
_STOP = frozenset("的是了在和与也就都而及或被把对从到这那你我他她它中")
# 「泡泡玛特：」「西部矿业：」：整标题以中文/ASCII 冒号收尾的壳。
_SHELL_COLON = re.compile(r"^.+[：:]\s*$")
# 冒号前超过这么多字就不当壳。
_SHELL_MAX = 10
# 六个字以上、带着这些字的，是作者自己起的题（「关于携程的护城河」「对谷歌还想不明白」），不是一个名字。
# 「美的集团」「饿了么」这种名字没有六个字，「华润万象生活」没有这些字。
_PHRASE_MIN = 6
_PHRASE_WORD = re.compile(r"[的对与和是了还不]|关于|如何|怎么|怎样|什么|这个")
# 停在这些字上的是没说完的半句（「美团的BD强在：」），不当题。
_PHRASE_OPEN = re.compile(r"(?:[的在是有为和与把对从到给比]|如下|以下|包括)$")
# 同一句写了两遍：「关于携程的护城河：关于携程的护城河」「#51Talk（COE）#51Talk（COE）#」。
# 后一遍要写完就停（冒号、空格或结尾），「泡泡玛特：泡泡玛特的海外……」不算。
# 只有一个话题标签（「#拼多多#」），和「泡泡玛特：」一样只是个名字；整句在括号里的（「（需要墙）」）是旁白。
_TAG_ONLY = re.compile(r"^[#＃][^#＃\s]{1,24}[#＃]?$")
_ASIDE = re.compile(r"^[（(][^（）()]*[）)]$")
_TWICE = re.compile(r"^(.{4,24}?)[：:][ \t]*(?=\1(?:[：:\s]|$))|^[#＃](.{2,24}?)[ \t]*(?=[#＃]\2[#＃]*$)")
# 评论列表粘进标题。分隔符之后才算界面，避免「在评论（1）里」这种正文。
# 名字后面要有钟点，或者日期被截在字符串末尾；「（2026-10-28）」只有日期且括号已闭上，不算。
_UI_EDGE = r"\s：:|｜·•，,。！？!?#）)"
_UI_BEFORE = rf"(?:^|(?<=[{_UI_EDGE}]))"
_COMMENT_COUNT = re.compile(
    _UI_BEFORE + r"#{0,6}\s*评论\s*[（(]\s*\d{1,4}\s*[）)]"
    r"|评论\s*[（(]\s*\d{1,4}\s*[）)](?=\s*[-–—－]\s*[0-9A-Za-z\u4e00-\u9fff])"
    # 「评论里的回复」那一节的小标题（23860「评论里的回复 读者问」）。
    + r"|" + _UI_BEFORE + r"#{0,6}\s*评论里的回复(?=\s|$|[：:])"
)
_COMMENT_STAMP = (
    r"(?:20\d{2}(?:-\d{1,2}){0,2}-?(?:[ T]\d{1,2}(?:[:：]\d{2}){0,2})?\s*$"
    r"|20\d{2}-\d{1,2}-\d{1,2}[ T]\d{1,2}(?:[:：]\d{2}){0,2}\s*[)）])"
)
_COMMENT_AUTHOR = re.compile(
    _UI_BEFORE + r"[-–—－]\s*(?:\*\*|__)?\s*"
    # 「 - 王小明 回复 李四（2025-10-20 16:04」：回复别人的评论，名字写两个（11015）。
    r"(?:[0-9A-Za-z\u4e00-\u9fff·._]{1,16}\s*(?:\*\*|__)?\s*[（(]"
    r"|[^\s（()）]{1,16}\s*回复\s*[^\s（()）]{1,16}?\s*(?:\*\*|__)?\s*[（(]?)"
    r"\s*" + _COMMENT_STAMP
)
# 标题一开头就是评论头「王小明（2026-02-02 21:57）」：拿评论起的题（23834）。网名后面是评论时间，要有钟点；
# 网名里可能有表情和符号，只排除括号和断句的标点。
_COMMENT_HEAD = re.compile(
    r"^\s*(?:\*\*|__)?\s*[^\n（()）。！？!?，,：:；;]{1,16}?\s*(?:\*\*|__)?\s*"
    r"[（(]\s*20\d{2}-\d{1,2}-\d{1,2}[ T]\d{1,2}[:：]\d{2}(?:[:：]\d{2})?\s*[)）]"
)
# 标题一开头是评论的点赞数（「👍1 盲盒模式应该是……」）或只剩钟点的评论头（「（2026-07-11 19:13） 大模型和……」）：
# 也是拿评论起的题，多半还是读者的。
_COMMENT_LEAD = re.compile(
    r"^\s*(?:👍\s*\d+\s|[（(]\s*20\d{2}-\d{1,2}-\d{1,2}[ T]\d{1,2}[:：]\d{2}(?:[:：]\d{2})?\s*[)）])"
)
# 「泡泡玛特： 泡泡玛特：」重复的话题壳。后面还粘着评论头时，不把重复本身当成一句标题。
_DUP_LEAD = re.compile(r"^(.{1,16}?)[：:]\s*(?:\1[：:]\s*)+")


def repairs_source(source_id: str, kind: str = "") -> bool:
    """标题按这里的规则补：方伟星球，以及别的 kind 是 zsxq 的来源（乘风破浪）。

    识图后的标题重排（followups）只传 source_id，仍只排方伟星球。
    """
    return source_id == FANGWEI_ZSXQ or kind == "zsxq"


def is_empty_shell(title: str) -> bool:
    """导读在正文还是空的时候写成的元标题。

    24012 的库内标题就是这一句：正文除标题「图片」外没有可读文字，无法提炼作者的核心判断及其依据。
    旧的占位表和「正文为空」正则对不上「没有可读文字」，回写会把它当成已经起好的题。
    """
    return _EMPTY_SHELL.search(title or "") is not None


def _comment_list_ui(title: str) -> bool:
    """标题里粘了评论列表的界面：``评论（1）`` / ``评论(1)``，或 `` - 王小明（2026-10-28``。"""
    text = title or ""
    patterns = (_COMMENT_COUNT, _COMMENT_AUTHOR, _COMMENT_HEAD, _COMMENT_LEAD)
    return any(pattern.search(text) is not None for pattern in patterns)


def _comment_ui_stem(title: str) -> str | None:
    """残屑前面的那段。没有残屑时返回 None，残屑就在开头时返回空串。"""
    text = title or ""
    starts: list[int] = []
    for pattern in (_COMMENT_COUNT, _COMMENT_AUTHOR, _COMMENT_HEAD, _COMMENT_LEAD):
        match = pattern.search(text)
        if match:
            starts.append(match.start())
    if not starts:
        return None
    return text[: min(starts)]


def title_needs_repair(title: str, body: str = "") -> bool:
    """空标题、占位（含「图片」这种带引号的）、复述套话、转述的引子、开头点名的网友（「@王小明 」）、
    空壳导读、纯话题号、带省略号，公司名/话题名冒号壳，明显错字，归档头，评论列表的界面残屑，
    问答导出的「提问（网友 → 方伟Rey）」，带网址的，同一句写了两遍的，或引号、括号落单。

    句子里只是提到「评论」的不算。给了正文时，标题是正文第一句开头截下的半句也算（见 cut_from_body）。
    """
    text = (title or "").strip()
    if _comment_list_ui(text):
        return True
    if not text or _placeholder(text) or _narration(text) or is_empty_shell(text) or _EDGE_CUT.search(text):
        return True
    if _wordless(text):
        return True
    if strip_narrator(text) != text:
        return True
    if _mention_led(text):
        return True
    if _QA_ASKER.search(text):
        return True
    if _PLACEHOLDER_LEAD.match(text) or _SHUO_LEFTOVER.match(text):
        return True
    if _SHARE.search(text) or _without_links(text) != text:
        return True
    if _TWICE.match(text) or _TAG_ONLY.match(text) or _missing_note(text) or "📎" in text:
        return True
    if _shell_colon(text):
        return True
    if polish_title_typos(text) != text:
        return True
    if re.fullmatch(r"\d{5,}", text):
        return True
    if _DATE_ONLY.fullmatch(text):
        return True
    if _ARCHIVE_META.search(text) or _STAMP_TAIL.search(text):
        return True
    if lonely_marks(text):
        return True
    return bool(body) and cut_from_body(text, body)


def title_needs_ai(title: str) -> bool:
    """空/占位/复述套话/空壳导读/省略号截断/冒号壳/归档头，以及切不干净的评论残屑，才打 flash。

    残屑前面还剩一句可用的标题时，只把残屑切掉，不打 flash。
    星球接口半句截断（对着正文能补全的）仍走确定性规则，避免存量几千篇全打 LLM。
    只是错字也只抛光，不起题。引号、括号落单只去掉那个符号，也不起题。
    """
    text = (title or "").strip()
    if _comment_list_ui(text):
        return not bool(_clean_comment_stem(text))
    if not text or _placeholder(text) or _narration(text) or is_empty_shell(text) or _EDGE_CUT.search(text):
        return True
    if _wordless(text) or not _without_links(text) or _TAG_ONLY.match(_said_once(text)) or _missing_note(text):
        return True
    if _shell_colon(text):
        return True
    if re.fullmatch(r"\d{5,}", text):
        return True
    if _DATE_ONLY.fullmatch(text):
        return True
    if _ARCHIVE_META.search(text):
        return True
    return False


def _wordless(text: str) -> bool:
    """标题里一个字也没有，只有表情或标点（23855 的「😃」）。"""
    return _MEANINGFUL.search(text or "") is None


def _mention_led(text: str) -> bool:
    return bool(_MENTION_LEAD.match(text) or _MENTION_ONLY.match(text))


def strip_narrator(title: str) -> str:
    """去掉开头转述的引子（「作者认为」「方伟判断，」）。剩下的不够一句话时原样返回。

    不进 title_needs_ai：引子去掉就是能用的标题，不用再打 flash。
    """
    text = (title or "").strip()
    match = _NARRATOR.match(text)
    if not match:
        return text
    rest = text[match.end() :].strip()
    if len(_CJK.findall(rest)) < 4 and len(_MEANINGFUL.findall(rest)) < 8:
        return text
    return rest


def polish_title_typos(title: str) -> str:
    """改正标题里的明显错字。替换表在 textutil.fix_obvious_typos，与展示层共用。"""
    return fix_obvious_typos(title or "")


def _shell_colon(title: str) -> bool:
    """整标题以冒号收尾的壳：「泡泡玛特：」「看数：」。

    中间有逗号或句号的是完整分句（「有两点感触很深：」），不是话题名。
    没有停顿、又长过公司名的，也不当壳。
    """
    text = (title or "").strip()
    if not text or not _SHELL_COLON.match(text):
        return False
    stem = text.rstrip("：:").strip()
    if not stem:
        return True
    if any(char in stem for char in "。！？!?，,；;"):
        return False
    # 公司名、话题名不长（「泡泡玛特」「西部矿业」「看数」）。十几个字的是一句引出下文的话：
    # 「跟一位王者十年的游戏玩家聊天：」下面是 1. 2. 3.，以前当成壳，标题换成了「2026-10-31 短帖」（24030）。
    if len(stem) > _SHELL_MAX:
        return False
    return len(text) <= TITLE_LIMIT


def _duplicate_topic_shell(text: str) -> bool:
    """「泡泡玛特： 泡泡玛特」或带结尾冒号的重复话题壳。不是「问：怎么看茅台」。"""
    parts = [re.sub(r"\s+", "", part) for part in re.split(r"[：:]", text or "") if part.strip()]
    if len(parts) < 2:
        return False
    head = parts[0]
    if not head or len(head) > 16 or any(char in head for char in "。！？!?，,；;"):
        return False
    return all(part == head for part in parts)


def _topic_shell_label(text: str) -> str:
    """重复的话题壳收成一个「泡泡玛特：」，好让后面的图片文字还能对上公司。不是壳就返回空串。"""
    raw = re.sub(r"\s+", " ", text or "").strip().rstrip(" \t-–—－|｜·•")
    if not raw or not (_duplicate_topic_shell(raw) or _shell_colon(raw)):
        return ""
    part = re.split(r"[：:]", raw, maxsplit=1)[0].strip()
    if not part or len(part) > 16 or any(char in part for char in "。！？!?，,；;"):
        return ""
    return part + "："


def _tidy_clause_colon(text: str) -> str:
    """完整分句末尾的冒号拿掉。话题壳（「泡泡玛特：」）留着，交给补全。"""
    polished = polish_title_typos(text or "")
    if polished.endswith(("：", ":")) and not _shell_colon(polished):
        clipped = polished.rstrip("：:").strip()
        if clipped:
            return clipped
    return polished


def _without_archive_meta(title: str) -> str:
    """混进标题的归档头（「 - 作者：… - 时间：…」）切掉，留下前面的原标题。"""
    match = _ARCHIVE_META.search(title)
    return title[: match.start()].strip() if match else title


def _drop_links(text: str) -> str:
    """正文里的链接留下字，网址去掉。带链接的一行自成一句，网址前后的话也各是一句：不断句的话，那篇文章的标题会和
    下一行粘成「……回购方案 标普500强也包括了」（8021），自己写的和网址后面自动带出来的页面标题也会粘在一起（10350）。
    """
    if "http" not in (text or "").lower():
        return text or ""
    lines = []
    for line in text.split("\n"):
        cleaned = _LINK.sub(lambda match: "\0" if _URL.match(match.group(1).strip()) else match.group(1), line)
        cleaned = _URL.sub("\0", _URL_AT_END.sub("", cleaned))
        if cleaned != line:
            cleaned = _URL_GAP.sub("。", _URL_EDGE.sub("", cleaned)).replace("\0", " ").rstrip()
            if _MEANINGFUL.search(cleaned) and cleaned[-1] not in _SENTENCE_STOP:
                cleaned += "。"
        lines.append(cleaned)
    return "\n".join(lines)


def _without_links(title: str) -> str:
    """标题去掉网址以后剩下的话。整个就是网址，或者是断在「?」后面的一截网址的，返回空串。没有网址原样返回。"""
    text = (title or "").strip()
    if _QUERY.fullmatch(text):
        return ""
    cleaned = _drop_links(text)
    if cleaned != text:
        cleaned = re.sub(r"\s+", " ", cleaned.replace("[ ]", " ")).strip(" []").rstrip("。")
    return _URL_SCRAP.sub("", cleaned)


def _said_once(text: str) -> str:
    """「关于携程的护城河：关于携程的护城河」收成一遍，留后一遍（后面可能还接着话）。"""
    match = _TWICE.match(text or "")
    if not match:
        return text or ""
    kept = text[match.end() :].strip()
    topic = match.group(1)
    if topic and kept.rstrip("：: ") == topic and not _own_phrase(topic):
        # 「泡泡玛特：泡泡玛特」光是一个名字：收成「泡泡玛特：」，照旧按壳补。
        return topic + "："
    return kept


def _drop_repeated_lines(text: str) -> str:
    """挨着的两行是同一句的（导出的标题行和正文第一行），只留后一行，免得粘成一句。"""
    kept: list[str] = []
    previous = ""
    for line in (text or "").splitlines():
        flat = _SPACES.sub("", _plain(line)).strip("#＃")
        if flat and flat == previous:
            while not kept[-1].strip():
                kept.pop()
            kept.pop()
        if flat:
            previous = flat
        kept.append(line)
    return "\n".join(kept)


def _split_comments(body: str) -> tuple[str, str, str]:
    """帖子自己的话、评论区的小标题、评论区。没有评论区时后两样是空的。"""
    match = _COMMENT_SECTION.search(body or "")
    if not match:
        return body or "", "", ""
    return body[: match.start()], match.group(0), body[match.end() :]


def _own_phrase(stem: str) -> bool:
    """冒号前这几个字是作者自己起的题（「关于携程的护城河」），不是光一个名字，也不是没说完的半句。"""
    return len(stem) >= _PHRASE_MIN and bool(_PHRASE_WORD.search(stem)) and not _PHRASE_OPEN.search(stem)


def _own_topic(body: str) -> str:
    """帖子自己只写了一行「关于携程的护城河：」、下面全是图的，那一行就是作者起的题，去掉冒号照用。

    评论区不算帖子的话。光是一个名字的（「泡泡玛特：」「华润万象生活：」）不算，见 _PHRASE_WORD。
    """
    own, _, _ = _split_comments(body)
    lines = [line.strip() for line in _plain(own).splitlines() if _MEANINGFUL.search(line)]
    if len(lines) != 1 or not lines[0].endswith(("：", ":")):
        return ""
    stem = lines[0].rstrip("：: ").strip()
    if not _own_phrase(stem) or not _ok(stem):
        return ""
    fitted = _fit(stem)
    return "" if title_needs_repair(fitted) else fitted


def _cut_line(title: str, body: str) -> str:
    """正文里标题截自的那一行。正文开头不是这几个字，或者这几个字后面就断句了，返回空串。

    标题自己带的省略号先去掉再对齐，否则「有两...」对不上正文里的「有两点」。
    星球接口先把开头几行用空格接起来再截，标题会跨行（23954「……： 混元大模型经历了不」）：
    这时返回接起来的那几行。
    """
    head = _SPACES.sub("", _MARKUP.sub("", _strip_ellipsis(title or "")))
    if len(head) < 4:
        return ""
    lines = [line for line in _plain(drop_export_stub(strip_meta(body or ""))).splitlines() if _SPACES.sub("", line)]
    for index, line in enumerate(lines):
        flat = _SPACES.sub("", line)
        if not flat.startswith(head):
            return _spanning_cut(head, lines[index:]) or _unmarked_cut(head, line)
        rest = flat[len(head) :]
        if not rest or (not rest.strip("：:") and _own_phrase(head)):
            # 标题自己那一行（标题行和标题一样，或者只差收尾的冒号）：看下一行。
            continue
        peeled = _LEADING_CUT.sub("", rest, count=1)
        if peeled != rest:
            # 导出的标题行「前十几个字...」。后面没字就看下一行；同一行还接着后半句就接上。
            # 没有省略号时不剥引号：标题正好截在「定名为」后面，正文下一个字是前引号「“拼多多驿站”」。
            peeled = peeled.lstrip("）)】]」』\"'“”‘’》> ")
            if not peeled:
                continue
            if peeled[0] in _SENTENCE_STOP:
                return ""
            return head + peeled
        return "" if rest[0] in _SENTENCE_STOP else line
    return ""


def _unmarked_cut(head: str, line: str) -> str:
    """标题截在引号、括号中间，落单的那个符号后来去掉了，和正文就差这几个符号：

    「巴菲特去世，阿贝尔撰文悼念（全...」存成了「……悼念全」，正文是「……悼念（全文）」（27155）。
    不看引号、括号再对一遍，还是正文那一句开头的半截就交回那一行。
    """
    bare = _MARKS.sub("", head)
    flat = _MARKS.sub("", _SPACES.sub("", line))
    # 导出只截前十几个字。更长的是这里收过的标题，不再补。
    if not 8 <= len(bare) <= 20 or bare != head or not flat.startswith(bare):
        return ""
    rest = flat[len(bare) :]
    return line if rest and rest[0] not in _SENTENCE_STOP else ""


def _spanning_cut(head: str, lines: list[str]) -> str:
    """标题跨行：前几行整行都在标题里，最后一行只截了开头。

    线上 23954「……： 混元大模型经历了不」截自说话人那一行和下一行「混元大模型经历了不同阶段，……」；
    13778「美团短剧这个创意 目前全网最」截自两行「美团短剧这个创意」「目前全网最佳」。
    标题正好收在行尾、或者收在句号上的不算截断。
    接回去时上一行收在全角标点上（「……：」）直接接，不像接口那样隔一个空格；别的照接口隔一个空格。
    """
    taken: list[str] = []
    remaining = head
    for line in lines[:4]:
        flat = _SPACES.sub("", line)
        if len(flat) < len(remaining) and remaining.startswith(flat):
            taken.append(line.strip())
            remaining = remaining[len(flat) :]
            continue
        if not taken or not flat.startswith(remaining):
            return ""
        rest = flat[len(remaining) :]
        if not rest or rest[0] in _SENTENCE_STOP:
            return ""
        return _join_lines([*taken, line.strip()])
    return ""


def _join_lines(lines: list[str]) -> str:
    joined = lines[0]
    for line in lines[1:]:
        joined += ("" if _FULLWIDTH_END.search(joined) else " ") + line
    return joined


def cut_from_body(title: str, body: str) -> bool:
    """标题是正文第一句开头截下的半句：星球接口的标题只截前十几个字，不带省略号。"""
    return bool(_cut_line(title, body))


def _completed_from_body(title: str, body: str) -> str:
    """把截断的标题补成它截自的那一句；太长时和别处一样收在逗号处。"""
    line = _cut_line(title, body)
    if not line:
        return ""
    # 问号、叹号和别处一样留着；句号、分号不留。
    sentence = re.match(f"[^{_SENTENCE_STOP}]*[{_SENTENCE_STOP}]?", line).group(0).rstrip("；;")
    fitted = _fit(_prepare(sentence))
    if not fitted or not _ok(fitted) or _contains_cut(fitted):
        return ""
    # 正文那句可能还带着错字。先按共享表抛光，再判断还要不要重抽，
    # 否则「存在运用杠杆」这类替换会把补全挡掉。
    polished = polish_title_typos(fitted)
    if not polished or title_needs_repair(polished):
        return ""
    return polished


def _headline_line(title: str, body: str) -> str:
    """原标题去掉末尾省略号后，在正文里自成一行：那一行就是完整的标题，省略号是导出时加的。

    乘风破浪 1250 的标题是「Temu：值得重视的关税利好 ...」，正文第一行就是「Temu：值得重视的关税利好」。
    不认这一行，标题会换成正文第一句，帖子自己起的标题反而丢了。
    """
    if not _ELLIPSIS_END.search(title or ""):
        return ""
    stem = _strip_ellipsis(title)
    head = _SPACES.sub("", _MARKUP.sub("", stem))
    if len(head) < 4:
        return ""
    if not any(_SPACES.sub("", line) == head for line in _plain(body).splitlines()):
        return ""
    # 和 _salvage_stored 一样，导出粘在末尾的「+」不要。
    fitted = _fit(_prepare(stem).rstrip("+＋").strip())
    if not fitted or not _ok(fitted) or title_needs_repair(fitted):
        return ""
    return fitted


def shorten_long_title(title: str, body: str) -> str:
    """整段正文当了标题的，收成第一句：雪球黑黑无常的短帖没有标题，导入时拿正文第一段当标题，
    最长三百多字（20404）。所有来源都适用，只认长过 TITLE_LIMIT、正文又正是从它开始的；
    公众号标题、飞书文档名不是正文开头那一段，不动。太长时和别处一样收在逗号处。
    """
    text = (title or "").strip()
    # 英文标题（Stratechery）本来就常过 40 个字母，不按这条收。
    if len(text) <= TITLE_LIMIT or not _CJK.search(text):
        return text
    head = _SPACES.sub("", _MARKUP.sub("", text))
    if not _SPACES.sub("", _MARKUP.sub("", drop_export_stub(body or "")[: len(text) * 3])).startswith(head):
        return text
    sentence = re.match(f"[^{_SENTENCE_STOP}]*[{_SENTENCE_STOP}]?", text).group(0).rstrip("；;")
    prepared = _prepare(sentence)
    fitted = _fit(prepared)
    rest = prepared[len(fitted) :].lstrip() if prepared.startswith(fitted) else ""
    if rest and rest[0] not in _BREAKS + _SENTENCE_STOP:
        # 40 个字里没有能收的逗号，_fit 硬切在半个词上（「……在过去六十年里通过伯」）：收在第一个逗号。
        clause = re.split(f"[{_BREAKS}]", prepared, maxsplit=1)[0].strip()
        if _ok(clause) and len(clause) <= TITLE_LIMIT:
            fitted = clause
    return fitted if _ok(fitted) else text


def zsxq_display_title(
    title: str,
    *,
    body: str = "",
    summary: str = "",
    ocr: str = "",
    when: str = "",
    owners: Sequence[str] = (),
) -> str:
    """给卡片和文章页用的标题。原标题能用就原样返回。

    owners：来源作者在评论里用的名字（zsxq_comments.source_owners），不给时按方伟。评论区里别人的评论
    不拿来起题。
    """
    stored = _without_archive_meta((title or "").strip())
    # 开头点名的网友昵称不是帖子的话。正文那几行在 _plain 里一样去掉，半句标题还对得上正文。
    stored = "" if _MENTION_ONLY.match(stored) else _MENTION_LEAD.sub("", stored).strip()
    linked, stored = stored, _said_once(_without_links(stored))
    if stored != linked and _ok(stored) and not title_needs_repair(stored):
        # 去掉网址（或者写重的那一遍）就是一句整话，不用再对着正文补。
        return polish_title_typos(stored)
    # 正文开头的归档头（作者、时间、点赞数）和导出时截的标题行「前十几个字...」不是帖子的话，不拿来当标题。
    body = _drop_repeated_lines(drop_guest_comments_text(drop_export_stub(strip_meta(body or "")), owners))
    # 评论残屑前面还有一句可用的话：切掉残屑，不用正文换一句。
    clean = _clean_comment_stem(stored)
    if clean:
        return _tidy_clause_colon(clean)
    if _comment_list_ui(stored):
        stored = _topic_shell_label(_comment_ui_stem(stored) or "")
    if stored and not title_needs_repair(stored, body):
        return _tidy_clause_colon(stored)
    # 只是错字：抛光后就能用，不必从正文重抽一句盖掉原标题。
    # 原标题是正文半句时不在这里返回：共享错字表一改前缀，就对不上正文。
    polished = polish_title_typos(stored)
    if (
        polished != stored
        and polished
        and not title_needs_repair(polished)
        and not cut_from_body(stored, body)
    ):
        return polished
    # 只是落单了一个引号、括号：去掉那个符号，原标题照用。原标题是正文半句时照旧补全成整句。
    balanced = balance_marks(polished)
    if (
        balanced != polished
        and _ok(balanced)
        and not title_needs_repair(balanced, body)
        and not cut_from_body(stored, body)
    ):
        return _tidy_clause_colon(balanced)
    completed = _completed_from_body(stored, body)
    if completed:
        return polish_title_typos(completed)
    headline = _headline_line(stored, body)
    if headline:
        return polish_title_typos(headline)
    topic = _own_topic(body)
    if topic:
        return polish_title_typos(topic)
    own, _, comments = _split_comments(body)
    for sentence in _candidates(own):
        return polish_title_typos(sentence)
    # 去掉省略号后还是一句可用的原标题，优先于摘要和图片里的字。
    stem = _salvage_stored(stored)
    if stem:
        return polish_title_typos(stem)
    for sentence in _candidates(summary):
        return polish_title_typos(sentence)
    ocr = _closed_paragraphs(ocr)
    if _ocr_allowed(stored):
        anchors = _topic_anchors(stored)
        for sentence in _candidates(ocr):
            # 有帖子主题时，图片里的另一则新闻对不上就不拿来当标题。
            if not anchors or _overlaps(sentence, anchors):
                return polish_title_typos(sentence)
    for sentence in _candidates(_REPLY_LINE.sub("", comments)):
        return polish_title_typos(sentence)
    snippet = _short_snippet(own) or _short_snippet(summary)
    if _ocr_allowed(stored):
        snippet = snippet or _short_snippet(ocr)
    date = _date_prefix(when)
    if date and snippet:
        fitted = _fit(f"{date} {snippet}")
        if fitted:
            return polish_title_typos(fitted)
    if snippet:
        return polish_title_typos(snippet)
    if date:
        return f"{date} 短帖"
    return "短帖"


def stored_zsxq_title(
    title: str,
    body: str,
    *,
    summary: str = "",
    ocr: str = "",
    when: str = "",
    owners: Sequence[str] = (),
) -> str | None:
    """导入和回写时要写进库的标题。规则和页面上的 `zsxq_display_title` 是同一套。

    日期加「短帖」这种兜底不写入：下次打开页面还可以用摘要或图片里的字补。
    原标题本来就能用时返回 None。去掉省略号后还剩一句主干，也会写回去，避免库里继续以「…」结尾。
    """
    raw = (title or "").strip()
    if not title_needs_repair(title, body):
        return None
    # 只是错字：直接抛光写回，不必重抽一句。半句截断仍走下面的补全。
    polished = polish_title_typos(raw)
    if (
        polished != raw
        and polished
        and not title_needs_repair(polished)
        and not cut_from_body(raw, body)
    ):
        return polished
    # 评论区里的话不写进库：导入时还没有摘要和图片里的字，抽出来的是一句和帖子不相干的回复，
    # 写进去就是一句通顺的标题，后面再也补不回来（23478「阿里的情况：」差点成了一句说腾讯的话）。
    own, _, _ = _split_comments(body or "")
    repaired = zsxq_display_title(
        title or "",
        body=own,
        summary=summary or "",
        ocr=ocr or "",
        when=when or "",
        owners=owners,
    )
    if not repaired or repaired == raw:
        return None
    if title_needs_repair(repaired) or _DATE_FALLBACK.fullmatch(repaired):
        return None
    return repaired


def title_material(text: str) -> bool:
    """这段文字里有没有能拿来起题的话。只有占位、网址、一个话题标签或「泡泡玛特：」这种名字的不算：
    拿这种去问模型，不是编一个标题，就是答不出来、每次抓取都再问一遍。"""
    lines = (line.strip() for line in _plain(_drop_placeholder_lines(text)).splitlines())
    return any(
        _MEANINGFUL.search(line) and not (_placeholder(line) or _TAG_ONLY.match(line) or _shell_colon(line))
        for line in lines
    )


def _drop_cut_stubs(text: str) -> str:
    """去掉「前半句...」这种标题行，免得它和下面的完整句粘成一段，整段因为省略号被丢掉。"""
    lines = (text or "").splitlines()
    flats = [_SPACES.sub("", _plain(line)) for line in lines]
    drop: set[int] = set()
    for index, line in enumerate(lines):
        if not _contains_cut(line):
            continue
        stem = _SPACES.sub("", _strip_ellipsis(_plain(line)))
        if len(stem) < 4:
            continue
        for later in flats[index + 1 : index + 6]:
            if later.startswith(stem) and len(later) > len(stem):
                drop.add(index)
                break
    if not drop:
        return text or ""
    return "\n".join(line for index, line in enumerate(lines) if index not in drop)


def _drop_placeholder_lines(text: str) -> str:
    """整行只是「「图片」」「下图」这种占位的不拿来抽句子：导出的标题行会和下一句粘成「「图片」 补充一句……」。"""
    lines = (text or "").splitlines()
    return "\n".join(line for line in lines if not _placeholder(_HEADING.sub("", line)))


def _closed_paragraphs(text: str) -> str:
    """图片里的字（``ocr.compose_ocr_text``）段与段之间空一行，一条消息、一段字各是一段。段尾没收句的补个句号，
    抽句子时就停在段尾，不把下一个人说的话接上来。句号在引号、括号里面的（「……。」）算收了句。

    一条消息写成「说话人：正文」，标题只用正文：说话人多是截图里群友的昵称，和「方伟：」「网友：」一样不进标题。
    """
    parts = [_speech(part.strip()) for part in _PARAGRAPH_BREAK.split(text or "") if part.strip()]
    return "\n\n".join(part if _closed(part) else part + "。" for part in parts if part)


def _speech(paragraph: str) -> str:
    split = split_speaker(paragraph, names=True)
    return split[1].strip() if split else paragraph


def _closed(paragraph: str) -> bool:
    inner = paragraph.rstrip(_PARAGRAPH_CLOSERS)
    return bool(inner) and inner[-1] in _SENTENCE_STOP + "…"


def _candidates(text: str) -> list[str]:
    """从一段文字里按顺序抽出能当标题的完整句。

    带省略号的半截、「正文为空」和复述摘要（正文几乎、文中未给、作者开篇判断、没有本人的话）丢掉。
    """
    found: list[str] = []
    for raw in _iter_raw(_drop_placeholder_lines(_drop_cut_stubs(text))):
        if _spammy(raw) or _contains_cut(raw) or _missing_note(raw) or _narration(raw):
            continue
        prepared = _prepare(raw)
        if _dangling(prepared):
            prepared = _clip_dangling(prepared)
        if (
            not prepared
            or _contains_cut(prepared)
            or _missing_note(prepared)
            or _narration(prepared)
            or not _ok(prepared)
        ):
            continue
        fitted = _fit(prepared)
        if (
            not fitted
            or _contains_cut(fitted)
            or _placeholder(fitted)
            or _narration(fitted)
            or _comment_list_ui(fitted)
        ):
            continue
        found.append(fitted)
    return found


def _iter_raw(text: str):
    remaining = _plain(text)
    seen: set[str] = set()
    for _ in range(4):
        raw = argumentative_excerpt(remaining, limit=800)
        if not raw or raw in seen:
            return
        seen.add(raw)
        yield raw
        if raw not in remaining:
            return
        remaining = remaining.replace(raw, "\n", 1)


def _plain(text: str) -> str:
    cleaned = _QA_LINE.sub("。", text or "")
    cleaned = _COMMENT_SECTION.sub("。", cleaned)
    cleaned = _LABELED_LINE.sub(r"\1。", cleaned)
    cleaned = _ATTACHMENT.sub(r"\1。", _ATTACHMENT_HEAD.sub("", cleaned))
    cleaned = _drop_links(_IMAGE.sub(" ", cleaned))
    cleaned = _SHARE.sub(" ", cleaned)
    cleaned = _HEADING.sub("", cleaned)
    cleaned = _STAMP_LINE.sub("", cleaned)
    cleaned = _BULLET.sub("", cleaned)
    cleaned = _MARKUP.sub("", cleaned)
    return _MENTION_LINE.sub("", cleaned)


def _prepare(sentence: str) -> str:
    current = sentence.strip()
    # 引子可以连着几层：「方伟：IT之家 5 月 11 日消息，Tech 星球报道称，……」。
    for _ in range(3):
        match = _LEAD.match(current)
        if not match:
            break
        rest = current[match.end() :].strip()
        if len(_CJK.findall(rest)) < 4 and len(_MEANINGFUL.findall(rest)) < 8:
            break
        current = rest
    current = _said_once(_strip_ellipsis(current).strip().rstrip("。."))
    if _comment_list_ui(current):
        current = _excise_comment_ui(current)
        if not current:
            return ""
    if current.endswith(("：", ":")) and not _shell_colon(current):
        current = current.rstrip("：:").strip()
    return re.sub(r"\s+", " ", current).strip()


def _ocr_allowed(title: str) -> bool:
    """图片里的字补给空标题、占位、被省略号截断、以及没有汉字的标题。

    正文和摘要都抽不出一句时才用到。原标题去掉省略号后还剩主干的，不会走到这里。
    """
    text = (title or "").strip()
    if title_needs_repair(text):
        return True
    return _CJK.search(text) is None


def _topic_anchors(title: str) -> set[str]:
    """半截标题里的三字片段。占位标题没有主题，图片里的字可以单独当标题。"""
    stem = re.sub(r"[\s+＋]+", "", _strip_ellipsis(title or ""))
    # 占位、复述套话和聊天记录的「昵称 时间」没有帖子主题，图片里的字可以单独当标题。
    if not stem or _placeholder(stem) or _narration(stem) or _STAMP_TAIL.search(title or ""):
        return set()
    chars = "".join(_CJK.findall(stem))
    if len(chars) < 4:
        return set()
    anchors = set()
    for index in range(len(chars) - 2):
        gram = chars[index : index + 3]
        if sum(char in _STOP for char in gram) >= 2:
            continue
        anchors.add(gram)
    return anchors


def _overlaps(sentence: str, anchors: set[str]) -> bool:
    if not anchors:
        return True
    hay = "".join(_CJK.findall(sentence))
    return any(anchor in hay for anchor in anchors)


def _clip_ellipsis_tail(title: str, stem: str) -> str:
    """省略号说明后面没写完。半截收到上一个逗号，不留「有两点感」这种半个词。

    没有逗号（「护城河在哪里…」）就留去掉省略号的主干。本来就没有省略号的，仍只剪逗号后不到四个字的尾巴。
    """
    text = (stem or "").strip()
    if not text:
        return ""
    if not _EDGE_CUT.search(title or ""):
        return _clip_dangling(text) if _dangling(text) else text
    cut = max(text.rfind(char) for char in "，,；;")
    if cut >= 8:
        return text[:cut].strip()
    return _clip_dangling(text) if _dangling(text) else text


def _salvage_stored(title: str) -> str:
    """原标题去掉末尾省略号后，还剩一句不带截断符的话，才拿来兜底。"""
    if _placeholder(title):
        return ""
    stem = _prepare(_strip_ellipsis(title)).rstrip("+＋").strip()
    if _contains_cut(stem):
        return ""
    clipped = polish_title_typos(_fit(_clip_ellipsis_tail(title, stem)))
    if clipped and _ok(clipped) and not _contains_cut(clipped) and not title_needs_repair(clipped):
        return clipped
    return ""


def _short_snippet(text: str) -> str:
    if _narration(text):
        return ""
    raw = argumentative_excerpt(_plain(_drop_placeholder_lines(text)), limit=80)
    if _narration(raw) or _missing_note(raw):
        return ""
    piece = _prepare(raw)
    piece = _clip_dangling(piece) if _dangling(piece) else piece
    if _TAG_ONLY.match(piece):
        piece = piece.strip("#＃")
    if (
        not piece
        or _comment_list_ui(piece)
        or _placeholder(piece)
        or _spammy(piece)
        or _FILLER.match(piece)
        or _mention_led(piece)
        or _contains_cut(raw)
        or _contains_cut(piece)
        or _narration(piece)
    ):
        return ""
    if len(_CJK.findall(piece)) < 2 and len(_MEANINGFUL.findall(piece)) < 4:
        return ""
    fitted = _fit(piece)
    if not fitted or _contains_cut(fitted):
        return ""
    return balance_marks(fitted[:18])


def _fit(text: str) -> str:
    cleaned = re.sub(r"\s+", " ", text).strip()
    cleaned = _strip_ellipsis(cleaned).strip().rstrip("。.")
    cleaned = cleaned.strip("，,；;、 ")
    if not cleaned:
        return ""
    if len(cleaned) <= TITLE_LIMIT:
        return balance_marks(_strip_ellipsis(cleaned).strip())
    window = cleaned[:TITLE_LIMIT]
    # 顿号是列举，收在那里会剩下半截列表（14885「……护城河；资本开支」）。有逗号、分号就收在那里。
    cut = _last_break(window, "，,；;：:")
    if cut < 8:
        cut = _last_break(window, "、")
    else:
        cut = _settled_cut(cleaned, cut)
    if cut >= 8 and _DATE_WORDS.sub("", window[:cut]) and not _LEAD_IN.fullmatch(window[:cut]):
        fitted = window[:cut].strip()
    else:
        fitted = _next_clause(cleaned) or _whole_words(cleaned)
    # 收在逗号处时，后引号常常落在后半句里。
    return balance_marks(_strip_ellipsis(fitted).strip())


# 40 个字里没有能收的地方时，往后最多再看这么多字。
_STRETCH = 20
# 只有「在……中」「根据……」「如果……」这一截的，话还没说到。
_LEAD_IN = re.compile(
    r"(?:在|当|对于|根据|据|随着|如果|假如|若|虽然|尽管|因为|由于|为了|除了|自从|经过|通过|按照)[^，,；;：:。！？!?]*"
)
_WORD_CHAR = re.compile(r"[0-9A-Za-z.%]")


def _next_clause(text: str) -> str:
    """收到 40 字以后的第一个停顿（最多再往后 20 个字）：多出几个字，比切在半句上好。"""
    for index in range(TITLE_LIMIT, min(len(text), TITLE_LIMIT + _STRETCH)):
        if text[index] in "，,；;：:" + _SENTENCE_STOP:
            return text[:index].strip()
    return text if len(text) <= TITLE_LIMIT + _STRETCH else ""


def _whole_words(text: str) -> str:
    """硬切在 40 个字，不切开数字和英文词（23213「……利润率预期43.06%」切成了「……预期43」）。"""
    end = TITLE_LIMIT
    if end < len(text) and _WORD_CHAR.match(text[end]):
        while end > TITLE_LIMIT // 2 and _WORD_CHAR.match(text[end - 1]):
            end -= 1
    return text[:end].rstrip(_BREAKS + " ").strip()


# 收在逗号上只剩年月日的（「2020-2021年，美国政府通过……」），不收在那里。
_DATE_WORDS = re.compile(r"[\d\s年月日号时分季度上下半初末底至到\-–—~～./、：:，,]")
# 收在逗号上也会停在半截：最后一段只有几个字（24021「……3000亿，而且」），
# 或者逗号后面又是几个字一段再接逗号，是拿逗号列举（24017「……不知道pc，手机，各类消费电子」）。
# 后面那段是「而且」「当然」这种接下文的词时是另起一句，不算列举。
_SHORT_PIECE = 4
_SHORT_ITEM = re.compile(r"([^，,；;：:、。！？!?\s]{1,4})[，,、]")
_CONNECTIVES = frozenset(
    {"而且", "并且", "但是", "可是", "不过", "所以", "因此", "因为", "然后", "或者", "以及", "还有", "另外",
     "同时", "甚至", "比如", "例如", "其实", "如果", "虽然", "即使", "当然", "总之", "首先", "其次", "最后"}
)


def _settled_cut(text: str, cut: int) -> int:
    """cut 是收标题的那个逗号。会停在半截时往前挪一个逗号，前面不够 8 个字就不挪。"""
    while True:
        previous = _last_break(text[:cut], "，,；;：:")
        if previous < 8:
            return cut
        item = _SHORT_ITEM.match(text, cut + 1)
        listing = item is not None and item.group(1) not in _CONNECTIVES
        if len(text[previous + 1 : cut].strip()) > _SHORT_PIECE and not listing:
            return cut
        cut = previous


def _last_break(window: str, marks: str) -> int:
    """window 里第 8 个字以后最后一个停顿的位置，没有就是 -1。"""
    cut = -1
    for index, char in enumerate(window):
        if char in marks and index >= 8:
            cut = index
    return cut


def unwrap_title(text: str) -> str:
    """去掉包住整行的引号、书名号，再去掉落单的符号。

    「《穷查理宝典》读后感」开头的书名号配得上对，是标题的一部分，留着。
    """
    current = (text or "").strip().strip("\"'‘’ ")
    while len(current) >= 2 and MARK_PAIRS.get(current[0]) == current[-1] and not lonely_marks(current[1:-1]):
        current = current[1:-1].strip().strip("\"'‘’ ")
    return balance_marks(current)


def _ok(text: str) -> bool:
    if (
        not text
        or _comment_list_ui(text)
        or _placeholder(text)
        or _narration(text)
        or _spammy(text)
        or _FILLER.match(text)
    ):
        return False
    if _shell_colon(text) or _mention_led(text) or _TAG_ONLY.match(text) or _ASIDE.match(text):
        return False
    if _contains_cut(text) or _STAMP_TAIL.search(text):
        return False
    if re.fullmatch(r"[\d\s:：./\-年月日时分秒]+", text):
        return False
    cjk = len(_CJK.findall(text))
    meaningful = len(_MEANINGFUL.findall(text))
    return cjk >= 4 or meaningful >= 8


def _dangling(text: str) -> bool:
    return _DANGLING.search(text or "") is not None


def _clip_dangling(text: str) -> str:
    match = _DANGLING.search(text or "")
    if match and match.start() >= 4:
        return text[: match.start()].strip()
    return (text or "").strip()


def _usable_comment_stem(prefix: str) -> str:
    """残屑前面的这段能当标题才返回。重复的话题壳、空壳、半截都不要。"""
    stem = re.sub(r"\s+", " ", prefix or "").strip().rstrip(" \t-–—－|｜·•")
    if not stem or _duplicate_topic_shell(stem) or _shell_colon(stem) or _comment_list_ui(stem):
        return ""
    if _dangling(stem):
        stem = _clip_dangling(stem)
    fitted = _fit(polish_title_typos(stem))
    if (
        not fitted
        or _comment_list_ui(fitted)
        or _duplicate_topic_shell(fitted)
        or _shell_colon(fitted)
        or not _ok(fitted)
        or is_empty_shell(fitted)
        or title_needs_repair(fitted)
    ):
        return ""
    return fitted


def _clean_comment_stem(title: str) -> str:
    """标题带评论残屑、且前面还剩一句可用的话时，返回那一句。否则返回空串。"""
    if not _comment_list_ui(title):
        return ""
    return _usable_comment_stem(_comment_ui_stem(title) or "")


def _excise_comment_ui(text: str) -> str:
    """从一句里拿掉评论列表残屑。

    前面已经是一句可用的标题，就只留前面。否则删掉残屑，重复的话题壳也拿掉，留下后面的句子。
    """
    current = text or ""
    for _ in range(3):
        if not _comment_list_ui(current):
            return current.strip()
        usable = _usable_comment_stem(_comment_ui_stem(current) or "")
        if usable:
            return usable
        cleaned = current
        for pattern in (_COMMENT_HEAD, _COMMENT_LEAD, _COMMENT_AUTHOR, _COMMENT_COUNT):
            cleaned = pattern.sub(" ", cleaned)
        cleaned = re.sub(r"\s+", " ", cleaned).strip().rstrip(" \t-–—－|｜·•")
        match = _DUP_LEAD.match(cleaned)
        if match:
            cleaned = cleaned[match.end() :].strip()
        if cleaned == current.strip():
            return ""
        current = cleaned
    return "" if _comment_list_ui(current) else current.strip()


def _placeholder(text: str) -> bool:
    """「图片」、『见图』、（无标题）和裸的「图片」都是占位。

    「下图」「如下：」这种引出图片的垫话也是：问答帖按话题号重导时，接口标题取的是回答开头，
    线上 23982 的标题就成了「下图」。
    """
    bare = _WRAP.sub("", text or "")
    if bare in _PLACEHOLDER or _FILLER.match(bare) is not None:
        return True
    return _SHARE_ONLY.fullmatch((text or "").strip()) is not None


def _missing_note(text: str) -> bool:
    return _MISSING_NOTE.search(text or "") is not None or is_empty_shell(text)


def _narration(text: str) -> bool:
    """复述摘要：在说这篇没有什么，不是帖子里的那句判断。"""
    return _NARRATION.search(text or "") is not None


def _contains_cut(text: str) -> bool:
    return _CUT.search(text or "") is not None


def _spammy(text: str) -> bool:
    return _SPAM.search(text or "") is not None


def _strip_ellipsis(text: str) -> str:
    return _ELLIPSIS_END.sub("", text or "").strip()


def _date_prefix(when: str) -> str:
    text = (when or "").strip()
    if not text or text == "日期不详":
        return ""
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return text
    return ""
