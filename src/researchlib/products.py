"""哪样东西是哪家公司的：问「山姆为什么赚钱」「淘宝闪购」，没写公司名，讲它的在沃尔玛、阿里巴巴的财报里。

只给公司自己的话那一段用（retrieval.in_its_words），作者的段落照旧按读者写的那个名字找（brands）。公司表里登记成别名的
（微信、iPhone、Temu）问到它就是问到了那家公司，不收在这里，另记在 ALIASES。

「、」隔开两样，「=」连着同一样的几种叫法，括号里的是公司在文件里的写法，读者不这么问，只拿来找：阿里巴巴写「云智能集团」。
只收那家公司的财报里写到过几次的；平常当别的字用的不收：「仰望」「小象」「有道」。加完搜一遍，读摆出来的那一段。
"""

from __future__ import annotations

import re

from researchlib import brands

OWNED = """
腾讯：QQ、企业微信、腾讯云（云业务）、王者荣耀、和平精英、三角洲行动、混元、WorkBuddy、元宝
腾讯：腾讯视频（长视频、视频付费会员）、微信小店
阿里巴巴：淘宝=淘天（客户管理、中国零售商业）、天猫（客户管理、中国零售商业）、饿了么=淘宝闪购、盒马=盒马鲜生、菜鸟
阿里巴巴：阿里云（云智能、云和AI、Alibaba Cloud、Cloud Intelligence）、高德=高德地图、闲鱼、速卖通=AliExpress、Lazada
阿里巴巴：钉钉、优酷、飞猪、88VIP、千问=通义千问=Qwen、平头哥
美团：大众点评、小象超市=小象生鲜、Keeta、美团闪购（闪购）、美团优选、拼好饭、神抢手
京东：京喜、七鲜=七鲜超市、达达、Joybuy
百度：萝卜快跑（Apollo Go）、文心一言=文心大模型（文心）、爱奇艺、昆仑芯、百度智能云（智能云）
网易：网易云音乐（云音乐）、网易有道（有道）、网易严选（严选）、梦幻西游、大话西游、蛋仔派对、逆水寒、燕云十六声
网易：第五人格、漫威争锋=Marvel Rivals、网易新闻、网易邮箱、有道词典笔（词典笔）
小米：米家、SU7、YU7、红米=Redmi、玄戒、MiMo
快手：可灵=Kling
哔哩哔哩：三国：谋定天下=谋定天下=三谋（三国）
小鹏汽车：MONA
蔚来：乐道、神玑、ES8、L90、L80
农夫山泉：茶π、水溶C100（C100）、农夫果园、炭仌、绿瓶水
泡泡玛特：Molly、Skullpanda、星星人、THE MONSTERS、DIMOO、CRYBABY、Hirono
安踏体育：安踏品牌=安踏主品牌（安踏）、FILA=斐乐、迪桑特=Descente、可隆=Kolon、亚玛芬=Amer Sports、狼爪=Jack Wolfskin
安踏体育：始祖鸟=Arc'teryx（Amer Sports、亚玛芬）、萨洛蒙=Salomon（Amer Sports、亚玛芬）
海尔智家：卡萨帝=Casarte、GE Appliances=GEA
美的集团：库卡=KUKA、COLMO、小天鹅、华凌、安得智联、威灵、科陆电子、万东医疗
格力电器：晶弘
携程：去哪儿、天巡=Skyscanner、Trip.Biz
贝壳：链家、德佑、圣都、省心租、贝好家
拼多多：多多买菜（Duo Duo Grocery）
立讯精密：莱尼=Leoni
顺丰控股：鄂州机场=鄂州枢纽
比亚迪：腾势、方程豹、刀片电池、天神之眼、兆瓦闪充（闪充）
宁德时代：麒麟电池、神行电池、骁遥电池=骁遥、巧克力换电（换电）
科大讯飞：讯飞星火（星火）
伊利股份：金典、安慕希、金领冠、巧乐兹
五粮液：普五（第八代五粮液）、尖庄、五粮春、五粮醇
泸州老窖：国窖1573=国窖
贵州茅台：茅台酒=飞天茅台、i茅台、王子酒
苹果：App Store=AppStore、AirPods、Apple Watch、iPad、Vision Pro、Apple Pay、Mac=MacBook、AppleCare
苹果：Apple TV、Apple Music
微软：Azure=微软云（智能云、Intelligent Cloud）、LinkedIn=领英、GitHub、Xbox、Copilot、Windows
微软：Microsoft 365=Office 365（Office）、Dynamics 365、Game Pass=XGP
微软：动视暴雪=动视=Activision Blizzard、Bing=必应
谷歌：YouTube=油管、谷歌云=Google Cloud=GCP、Waymo、Gemini、TPU、Google Play
谷歌：AI Mode=AI 模式、AI Overviews=AI 概览、Google One、Google Maps=谷歌地图、Chrome
谷歌：AdMob、AdSense、Wiz、Universal Cart
Meta：Instagram、WhatsApp、Reels、Threads、Reality Labs、Messenger、Llama、Muse、Quest=Meta Quest、Ray-Ban=雷朋
亚马逊：AWS=亚马逊云=Amazon Web Services、Prime会员=Amazon Prime（Prime）、FBA（亚马逊物流）
英伟达：CUDA、NVLink、GeForce、Vera Rubin=Rubin、Blackwell、InfiniBand、Spectrum-X、Mellanox
特斯拉：FSD、Optimus=擎天柱、Cybertruck、Megapack、Powerwall、Solar Roof
特斯拉：Model Y、Model 3、Model S、Model X、Cybercab
台积电：CoWoS（先进封装）
高通：骁龙=Snapdragon
超威半导体：EPYC=霄龙、MI300（Instinct）、锐龙=Ryzen、Helios、ROCm、赛灵思=Xilinx
英特尔：至强=Xeon、Mobileye、酷睿=Core Ultra、18A、14A
博通：VMware
沃尔玛：山姆=山姆会员店=山姆会员商店=Sam's Club（Sam's）、Flipkart、Walmart+、VIZIO
耐克：耐克品牌（NIKE Brand）、匡威=Converse、Jordan品牌=Jordan Brand（Jordan）
星巴克：星享俱乐部=Starbucks Rewards、星礼卡=Starbucks Card
可口可乐：雪碧=Sprite、芬达=Fanta、Costa=咖世家、零度可乐=Coke Zero=零糖可乐（Coca-Cola Zero Sugar、零糖）
可口可乐：fairlife、BODYARMOR
迪士尼：Disney+、ESPN、Hulu、漫威=Marvel、皮克斯=Pixar、疯狂动物城=Zootopia、星球大战=Star Wars、Fubo
奈飞：怪奇物语=Stranger Things、猎魔女团=KPop Demon Hunters、鱿鱼游戏=Squid Game
伯克希尔：GEICO=盖可、BNSF、PacifiCorp、Clayton Homes=克莱顿房屋、喜诗糖果=喜诗=See's Candies
伯克希尔：路博润=Lubrizol、精密铸件=Precision Castparts、NetJets、金霸王=Duracell、OxyChem、冰雪皇后=Dairy Queen
伯克希尔：本杰明摩尔=Benjamin Moore、伊斯卡=Iscar（IMC）、鲜果布衣=Fruit of the Loom、Forest River、HomeServices
"""


def _read(listed: str) -> dict[str, tuple[str, list[str]]]:
    """名字（小写的） → （哪家公司的，几种叫法和文件里的写法）。"""
    known = {}
    for line in listed.strip().split("\n"):
        company, _, things = line.partition("：")
        for thing in re.split(r"、(?![^（]*）)", things):
            asked, _, filed = thing.rstrip("）").partition("（")
            names = asked.split("=")
            known |= {name.lower(): (company, [*names, *filter(None, filed.split("、"))]) for name in names}
    return known


_KNOWN = _read(OWNED)
_ANY = re.compile("|".join(
    (r"(?<![a-z0-9])" if name[0].isascii() else "") + re.escape(name) + (r"(?![a-z0-9])" if name[-1].isascii() else "")
    for name in sorted(_KNOWN, key=len, reverse=True)))


# 公司表里登记成公司别名、其实是一样产品的（小写）。「Google」「招行」是公司的另一个叫法，不算。问「微信收入」，拿整个
# 腾讯收了多少来答，读者会当成微信的。
ALIASES = frozenset(("视频号", "微信", "wechat", "东方树叶", "labubu", "拉布布", "temu", "iphone", "问界"))


def outside(name: str) -> list[str]:
    """整个就是牌子名单里的一家公司、一个牌子（「华为」「OpenAI」），给出名单里的几种写法。"""
    found = brands.named(name)
    return found[0][2] if [one[:2] for one in found] == [(0, len(name))] else []


_BRANDS = frozenset(name for name in _KNOWN if outside(name))


def known(name: str) -> bool:
    """整个就是一样产品的名字。"""
    return name.lower() in _KNOWN


def _astride(text: str, at: int, company: str) -> bool:
    """at 这个字还在公司的名字里：「小米家电」是小米的家电，不是米家。"""
    return company in text[max(0, at - len(company) + 1):at + len(company) - 1]


def named(text: str) -> list[tuple[int, int, str, list[str]]]:
    """text 里写到的产品：从哪到哪，是哪家公司的，几种叫法。

    牌子名单里也有的，照它看旁边的字：「供应链家电」里没有「链家」。
    """
    text, seen = text.lower(), brands.named(text)
    found = []
    for match in _ANY.finditer(text):
        start, end = match.span()
        if _astride(text, start, _KNOWN[match[0]][0].lower()):
            continue
        if match[0] not in _BRANDS or any(at <= start and end <= to for at, to, _names in seen):
            found.append((start, end, *_KNOWN[match[0]]))
    return found
