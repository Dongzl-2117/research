"""问题里点了哪个人，库里怎么称呼这个人，一段话是不是他本人在说。

方伟写段永平一半时候写「阿段」（757 块，写全名的 720 块），巴菲特常写「老巴」；贝佐斯、贝索斯是两种译法，阿尔特曼
有三种。译文常留着英文名：写到苏姿丰的 164 块里 114 块只写「Lisa Su」，写到皮查伊的 338 块里 145 块只写「Pichai」。只按
读者打的那几个字找，剩下的都找不到。收进来之前都在库里抽查过，指的就是这个人：「大道」还是「大道至简」，「老黄」还是
「老黄历」「老黄牛」，「佩奇」还是小猪佩奇，「一鸣」还是「赵一鸣零食」，「沈亚」写到的都是「沈亚楠」，「张勇」有阿里和
海底捞两位，都不收。
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable

CALLED: tuple[tuple[str, ...], ...] = (
    ("段永平", "阿段", "段总", "大道无形我有型"),
    ("巴菲特", "老巴", "巴老", "Buffett"),
    ("芒格", "Munger"),
    ("贝索斯", "贝佐斯", "Bezos"),
    ("扎克伯格", "小扎", "Zuckerberg"),
    ("阿尔特曼", "奥尔特曼", "奥特曼", "Altman"),
    ("帕伯莱", "帕布莱", "Pabrai"),
    ("马化腾", "小马哥"),
    ("雷军", "雷总"),
    ("刘强东", "东哥"),
    ("王兴", "兴哥"),
    ("马斯克", "Musk"),
    ("黄仁勋", "Jensen Huang"),
    ("乔布斯", "Steve Jobs"),
    ("库克", "Tim Cook"),
    ("特努斯", "Ternus"),
    ("纳德拉", "Nadella"),
    ("鲍尔默", "Ballmer"),
    ("盖茨", "Bill Gates"),
    ("皮查伊", "皮柴", "Pichai"),
    ("哈萨比斯", "Hassabis"),
    ("贾西", "Jassy"),
    ("桑德伯格", "Sandberg"),
    ("阿莫代", "阿莫迪", "Amodei", "Dario"),
    ("哈斯廷斯", "黑斯廷斯", "Hastings"),
    ("萨兰多斯", "Sarandos"),
    ("艾格", "伊格尔", "Iger"),
    ("多尔西", "Dorsey"),
    ("卡兰尼克", "Kalanick"),
    ("科斯罗萨西", "Khosrowshahi"),
    ("切斯基", "Chesky"),
    ("埃里森", "Ellison"),
    ("苏姿丰", "Lisa Su", "苏妈"),
    ("基辛格", "Gelsinger"),
    ("克里斯坦森", "Christensen"),
    ("彼得·林奇", "彼得林奇", "Peter Lynch"),  # 单写「林奇」的 48 段里 35 段是别人，不收
    ("霍华德·马克斯", "霍华德·马克思", "霍华德马克斯", "霍华德马克思", "Howard Marks"),
    ("格鲁夫", "葛洛夫", "Andy Grove"),
    ("蒂尔", "Thiel"),
    ("斯皮格尔", "Spiegel"),
    ("贝尼奥夫", "Benioff"),
    ("丹尼尔·埃克", "Daniel Ek"),
    ("苏茨克维", "Sutskever"),
    ("杨立昆", "LeCun"),
    ("辛顿", "Hinton"),
    ("陈航", "无招"),
    ("肖弘", "肖宏"),
)
# 只有一种叫法的。点了名就要写到这个人，按意思像不算（retrieval.UNANCHORED）。库里写到二十五块以上的数过一遍、看过前后
# 写着什么（12-26）；「于东来」「山姆·沃尔顿」这样词典里没有整个名字的，写到得少也收。
KNOWN: tuple[str, ...] = (
    "李想", "张一鸣", "李斌", "何小鹏", "黄峥", "马云", "蒋凡", "王宁", "余承东", "吴泳铭", "孙正义", "王传福", "李录",
    "李彦宏", "王慧文", "曾毓群", "刘炽平", "张小龙", "格雷厄姆", "陈睿", "王莆中", "任正非", "蔡崇信", "叶国富",
    "程一笑", "梁汝波", "李佳琦", "王兴兴", "汪滔", "宿华", "程维", "张忠谋", "魏哲家", "俞敏洪", "杨植麟", "梁文锋",
    "丁世忠", "丁磊", "钟睒睒", "方洪波", "董明珠", "梁建章", "舒尔茨", "左晖", "彭永东",
    # 投资的、写书的
    "但斌", "林园", "张坤", "沈南鹏", "朱啸虎", "刘芹", "戴雨森", "索罗斯", "塔勒布", "达利欧", "德鲁肯米勒", "费雪",
    "邓普顿", "德鲁克", "熊彼特", "吴晓波", "韦尔奇", "沃尔顿", "李嘉诚", "王石", "柳传志", "杨元庆", "许家印",
    # 开店、做牌子的
    "于东来", "罗永浩", "董宇辉", "唐彬森", "王云安", "张红超", "张红甫", "张俊杰", "聂云宸", "贾国龙", "陆正耀",
    "郭谨一", "柳井正", "许仰天", "侯毅", "梁昌霖", "徐正", "张旭豪", "李杰", "陈向东", "张邦鑫", "侯建彬",
    # 互联网公司的
    "逍遥子", "彭蕾", "戴珊", "俞永福", "吴泽明", "韩歆毅", "周靖人", "徐雷", "许冉", "陈磊", "赵佳臻", "张楠",
    "张利东", "朱文佳", "谢欣", "谭待", "周受资", "任宇昕", "柳青", "李树斌", "夏一平", "李学凌", "李旎", "龚宇",
    "周源", "周鸿祎", "傅盛", "赵长鹏", "吴忌寒",
    # 做模型、芯片、机器人的
    "李开复", "陆奇", "李飞飞", "王小川", "闫俊杰", "唐杰", "姚顺雨", "林俊旸", "袁进辉", "方汉", "周亚辉", "沈抖",
    "余凯", "楼天城", "彭军", "曹旭东", "许华哲", "陈立武", "刘德音", "张汝京",
    # 造车、造手机的
    "朱江明", "魏建军", "李书福", "尹同跃", "张兴海", "秦力洪", "沈亚楠", "马东辉", "范皓宇", "贾鹏", "王凤英",
    "吴新宙", "李一帆", "卢伟冰", "徐直军", "陈明永", "刘作虎", "刘靖康", "昌敬",
)
# 说哪家公司的老板，多半是在问谁（in_charge）：创始人、老板、CEO、董事长都是这一位。后面写的是例外，空着的照读者打的字
# 找：两个人一起创办的，老板和 CEO 不是一个人、CEO 库里又很少写到的，换了人不久、前后两位都写得多的（苹果）。
# 看的是库里写到「英伟达 CEO」说的是谁，不看现在谁在任：黄仁勋 2026 年 11 月辞了职，写到的仍然几乎都是他。
RUN_BY: tuple[tuple[str, str, dict[str, str]], ...] = (
    ("美团", "王兴", {}),
    ("腾讯", "马化腾", {}),
    ("微信", "张小龙", {"老板": "", "CEO": "", "董事长": ""}),
    ("阿里巴巴|阿里", "马云", {"CEO": "吴泳铭", "董事长": "蔡崇信"}),
    ("拼多多|PDD", "黄峥", {"CEO": "", "董事长": ""}),
    ("京东", "刘强东", {"CEO": ""}),
    ("字节跳动|字节", "张一鸣", {"CEO": "梁汝波", "董事长": ""}),
    ("抖音", "张一鸣", {"CEO": "", "董事长": ""}),
    ("快手", "程一笑", {"创始人": ""}),
    ("百度", "李彦宏", {}),
    ("网易", "丁磊", {}),
    ("B站|哔哩哔哩", "陈睿", {"创始人": ""}),
    ("滴滴", "程维", {}),
    ("携程", "梁建章", {"CEO": ""}),
    ("贝壳|链家", "左晖", {"老板": "", "CEO": "彭永东", "董事长": "彭永东"}),
    ("小米", "雷军", {}),
    ("华为", "任正非", {"董事长": ""}),
    ("大疆", "汪滔", {}),
    ("宇树", "王兴兴", {}),
    ("步步高", "段永平", {"CEO": "", "董事长": ""}),
    ("理想", "李想", {}),
    ("蔚来", "李斌", {}),
    ("小鹏", "何小鹏", {}),
    ("比亚迪", "王传福", {}),
    ("宁德时代", "曾毓群", {}),
    ("美的", "方洪波", {"创始人": "", "老板": ""}),
    ("格力", "董明珠", {"创始人": ""}),
    ("泡泡玛特", "王宁", {}),
    ("名创优品", "叶国富", {}),
    ("安踏", "丁世忠", {"CEO": ""}),
    ("农夫山泉", "钟睒睒", {}),
    ("新东方", "俞敏洪", {"CEO": ""}),
    ("月之暗面|Kimi", "杨植麟", {}),
    ("深度求索|DeepSeek", "梁文锋", {}),
    ("台积电|TSMC", "魏哲家", {"创始人": "张忠谋"}),
    ("英伟达|NVIDIA", "黄仁勋", {}),
    ("AMD", "苏姿丰", {"创始人": ""}),
    ("特斯拉|SpaceX|xAI", "马斯克", {"董事长": ""}),
    ("Meta|Facebook|脸书", "扎克伯格", {}),
    ("OpenAI", "阿尔特曼", {"董事长": ""}),
    ("Anthropic", "阿莫代", {"董事长": ""}),
    ("谷歌|Google", "皮查伊", {"创始人": "", "董事长": ""}),
    ("微软", "纳德拉", {"创始人": "盖茨"}),
    ("苹果", "", {"创始人": "乔布斯"}),
    ("亚马逊", "贝索斯", {"CEO": "贾西"}),
    ("奈飞|Netflix", "", {"创始人": "哈斯廷斯"}),
    ("星巴克", "", {"创始人": "舒尔茨"}),
    ("软银", "孙正义", {}),
    ("古茗", "王云安", {}),
    ("蜜雪冰城|蜜雪", "", {"创始人": "张红超", "CEO": "张红甫"}),
    ("霸王茶姬", "张俊杰", {}),
    ("喜茶", "聂云宸", {}),
    ("瑞幸", "", {"创始人": "陆正耀", "CEO": "郭谨一"}),
    ("库迪", "陆正耀", {"CEO": "", "董事长": ""}),
    ("元气森林", "唐彬森", {}),
    ("胖东来", "于东来", {}),
    ("西贝", "贾国龙", {}),
    ("盒马", "侯毅", {"CEO": ""}),
    ("叮咚买菜|叮咚", "梁昌霖", {}),
    ("每日优鲜", "徐正", {}),
    ("饿了么", "", {"创始人": "张旭豪"}),
    ("极兔", "李杰", {}),
    ("Shein|希音", "许仰天", {}),
    ("优衣库|迅销", "柳井正", {}),
    ("沃尔玛", "", {"创始人": "沃尔顿"}),
    ("交个朋友|锤子科技", "罗永浩", {"CEO": "", "董事长": ""}),
    ("东方甄选", "俞敏洪", {"创始人": ""}),
    ("高途", "陈向东", {}),
    ("好未来", "张邦鑫", {}),
    ("作业帮", "侯建彬", {}),
    ("零跑", "朱江明", {}),
    ("长城", "魏建军", {}),
    ("吉利", "李书福", {"CEO": ""}),
    ("奇瑞", "尹同跃", {"创始人": "", "CEO": ""}),
    ("赛力斯", "张兴海", {"CEO": ""}),
    ("影石", "刘靖康", {}),
    ("石头科技", "昌敬", {}),
    ("OPPO", "陈明永", {}),
    ("联想", "杨元庆", {"创始人": "柳传志"}),
    ("飞书", "谢欣", {"创始人": "", "董事长": ""}),
    ("钉钉", "陈航", {"CEO": "", "董事长": ""}),
    ("爱奇艺", "龚宇", {}),
    ("知乎", "周源", {}),
    ("猎豹移动|猎豹", "傅盛", {}),
    ("奇虎|360", "周鸿祎", {}),
    ("恒大", "许家印", {}),
    ("红杉中国", "沈南鹏", {"CEO": "", "董事长": ""}),
    ("橡树资本", "霍华德·马克斯", {"CEO": ""}),
    ("伯克希尔", "巴菲特", {"创始人": "", "CEO": ""}),
    ("币安", "赵长鹏", {"CEO": "", "董事长": ""}),
    ("比特大陆", "吴忌寒", {}),
    ("MiniMax|稀宇", "闫俊杰", {}),
    ("零一万物", "李开复", {}),
    ("百川智能|百川", "王小川", {}),
    ("智谱", "", {"创始人": "唐杰"}),
    ("Manus", "肖弘", {"董事长": ""}),
    ("地平线", "余凯", {}),
    ("Momenta", "曹旭东", {}),
    ("小马智行", "彭军", {"创始人": ""}),
    ("中芯国际", "", {"创始人": "张汝京"}),
    ("甲骨文|Oracle", "埃里森", {"CEO": ""}),
    ("爱彼迎|Airbnb", "切斯基", {"董事长": ""}),
    ("优步|Uber", "", {"创始人": "卡兰尼克"}),
    ("Snap|Snapchat", "斯皮格尔", {"董事长": ""}),
    ("Salesforce", "贝尼奥夫", {}),
    ("Spotify", "丹尼尔·埃克", {}),
)
# 也是别的东西的名字，读者只打这几个字时照打的找：「奥特曼 卡牌」问的是动画。搜「阿尔特曼」时照样带上它。
SHARED = frozenset({"奥特曼"})

# 读者连名带姓写的，前面那几个字也算在人名里：「沃伦·巴菲特」「Jeff Bezos」。
_GIVEN = (
    r"(?:(?:沃伦|查理|杰夫|马克|萨姆|山姆|埃隆|蒂姆|史蒂夫|比尔|萨提亚|本杰明|桑达尔|约翰|安迪|里德|泰德|鲍勃|杰克|特拉维斯"
    r"|达拉|德米斯|谢丽尔|达里奥|拉里|克莱顿|帕特|布莱恩|霍华德|彼得|乔治|纳西姆|瑞|斯坦利|菲利普|约瑟夫|伊利亚|伊尔亚|杰弗里"
    r"|埃文|伊万|Warren|Charlie|Jeff|Mark|Sam|Elon|Satya|Sundar|John|Andy|Reed|Ted|Bob|Jack|Travis|Dara|Demis|Sheryl|Larry"
    r"|Clayton|Pat|Brian|Peter|George|Ilya|Evan|Marc|Yann|Geoffrey)\s?[·・•]?\s?)?"
)
# 「大陆奇瑞」「园林园艺」里碰巧连着写的，不是人名。
_SPELLED = {"陆奇": r"(?<!大)陆奇", "林园": r"(?<![园森])林园"}
_NAMES = {name.lower(): names for names in (*CALLED, *((name,) for name in KNOWN)) for name in names
          if name not in SHARED}
_ANY = "|".join(_SPELLED.get(name, re.escape(name)) for name in sorted(_NAMES, key=len, reverse=True))
_NAMED = re.compile(rf"(?<![A-Za-z]){_GIVEN}({_ANY})(?![A-Za-z])", re.IGNORECASE)
# 读者怎么说一家公司管事的那个人。「联合创始人」不止一位，「前 CEO」「老板娘」「老板电器」不是。
_ROLES = {
    "创始人": r"创始人|创办人|创立者|创办者", "老板": r"大?老板(?!娘|电器)|掌门人|掌舵人|当家人|一把手",
    "CEO": r"CEO|首席执行官", "董事长": r"董事长|董事会主席",
}
_RUNS = {firm.lower(): (who, apart) for firms, who, apart in RUN_BY for firm in firms.split("|")}
# 「理想的老板」多半在说什么样的老板好；「完美的 CEO」里有「美的」，「何小鹏 CEO」里有「小鹏」。
_FIRM = {"理想": r"理想(?!\s?的)", "美的": r"(?<![\u4e00-\u9fff])美的", "小鹏": r"(?<!何)小鹏"}
_IN_CHARGE = re.compile(
    "(?P<firm>" + "|".join(
        _FIRM.get(firm, rf"(?<![a-z]){firm}(?![a-z])" if firm.isascii() else firm)
        for firm in sorted(_RUNS, key=len, reverse=True))
    + r")(?:公司|集团|汽车|科技)?\s?的?\s?"
    + f"(?:{'|'.join(f'(?P<{role}>{ways})' for role, ways in _ROLES.items())})"
    + rf"(?:[兼、/\s]{{0,2}}(?:{'|'.join(_ROLES.values())}))*+", re.IGNORECASE)
# 后面跟着这些字的，说的可能是另一个人（「小米创始人林斌」）、几个人（「创始人团队」），或者换人这件事，照打的找。
_ANOTHER = re.compile(
    r"\s?(?:[李王张刘陈杨黄赵吴周徐孙马朱胡郭何高林罗郑梁谢宋唐许韩冯邓曹彭曾肖田董袁潘蒋蔡余杜叶程苏魏吕丁任沈姚卢姜崔钟谭陆"
    r"汪范金石廖贾夏方白邹孟熊秦邱江尹薛闫段雷侯龙史陶黎贺顾毛郝龚邵万钱严武戴莫孔汤洪穆]"
    r"|们|之一|团队|模式|精神|制|级|换|更[换替]|变更|人选|候选|接班|继任|交接)")
_WHO_IS = re.compile(r"谁是|[是有]谁|[哪几]一?位|叫什么|哪个人|哪些人")


def in_charge(text: str) -> str:
    """没写名字、只说哪家公司的老板的，换成这个人：「美团的老板怎么看竞争」照「王兴怎么看竞争」找。

    写他怎么想的段落多半只写名字：换以前头五段没有一段是王兴说的，直接搜「王兴怎么看竞争」五段都是。名字跟在后面的
    （「泡泡玛特创始人王宁怎么看 IP」）只留名字。问老板是谁的不换。
    """
    def name(found: re.Match) -> str:
        rest = text[found.end():]
        if _NAMED.match(rest.lstrip()):
            return ""
        who, apart = _RUNS[found["firm"].lower()]
        who = apart.get(next(role for role in _ROLES if found[role]), who)
        return who if who and not _ANOTHER.match(rest) else found[0]

    return text if _WHO_IS.search(text) else _IN_CHARGE.sub(name, text)


def without(text: str) -> str:
    """拿掉人名还剩什么。"""
    for start, end, _names in reversed(named(text)):
        text = f"{text[:start]} {text[end:]}"
    return text


# 段落里光写这几个字的，说的常常是别的：「理想的状态」「联想到」「360 度」。写全了才算写到这家公司。
_IN_FULL = {"理想": "理想汽车", "美的": "美的集团", "长城": "长城汽车", "联想": "联想集团", "360": "360 公司"}


def runs(names: Iterable[str]) -> tuple[str, ...]:
    """names 是一个人的几种叫法，他管着哪几家公司（RUN_BY），段落里怎么写的都在里面；不知道的是空的。"""
    known = set(names)
    return tuple(_IN_FULL.get(firm, firm) for firms, who, apart in RUN_BY
                 if known.intersection((who, *apart.values())) for firm in firms.split("|"))


def around(name: str) -> list[str]:
    """名字里套着 name 的别人：「王兴兴」里有「王兴」，说的是宇树的创始人。"""
    return [other for names in dict.fromkeys(_NAMES.values()) if name not in names for other in names if name in other]


def named(text: str) -> list[tuple[int, int, list[str]]]:
    """text 里写到的人：从哪到哪，这个人的几种叫法，读者写的那种在最前。"""
    found = []
    for match in _NAMED.finditer(text):
        names = _NAMES[match.group(1).lower()]
        said = next(name for name in names if name.lower() == match.group(1).lower())
        found.append((match.start(), match.end(), [said, *(name for name in names if name != said)]))
    return found


# 他说的话往后（往前）最多看这么多字。
SPOKEN = 400
# 换了人开口：另起一行，几个字以后是冒号。「（2）做不出差异化：」这样的列点不算。
_NEXT = re.compile(r"\n(?![（(\d])[^\n：:，。]{1,12}[：:]")


def either(names: Iterable[str]) -> str:
    """这个人的几种叫法，写成正则里的一组。"""
    return "|".join(re.escape(name) for name in sorted(names, key=len, reverse=True))


def signed(names: Iterable[str], text: str) -> list[str]:
    """落款是他的引语：「……”——沃伦·巴菲特」前面引号里的。"""
    below = re.finditer(rf"[—–-]{{1,3}}\s?[^\s—–\-，。；：]{{0,8}}(?:{either(names)})", text, re.IGNORECASE)
    return [_quoted(text[max(0, match.start() - SPOKEN) : match.start()]) for match in below]


def spoken(names: Iterable[str]) -> Callable[[str], str]:
    """一段话里他本人说的那几截：「段永平：」「阿段认为」后面的，「……”——沃伦·巴菲特」前面引号里的。"""
    names = tuple(names)
    says = re.compile(rf"(?:{either(names)})\s?(?:[:：]|说|认为|觉得|回答|回复|表示|评价)", re.IGNORECASE)

    def words(text: str) -> str:
        found = []
        for match in says.finditer(text):
            rest = text[match.end() : match.end() + SPOKEN]
            other = _NEXT.search(rest)
            found.append(rest[: other.start()] if other else rest)
        return "\n".join([*found, *signed(names, text)])

    return words


def _quoted(before: str) -> str:
    """落款前面引号里的话。引号里还套着引号的，取最外面那一对。没有引号的不算。"""
    depth = 0
    for at in range(len(before) - 1, -1, -1):
        if before[at] in "”」":
            depth += 1
        elif before[at] in "“「":
            depth -= 1
            if depth <= 0:
                return before[at:]
        elif not depth and before[at].strip() and before[at] not in ".…。":
            break
    return ""
