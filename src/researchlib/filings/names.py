"""美股财报里各块业务、各个地区的英文名，配上中文。只管页面上怎么写，库里存的、找原文用的都是原名。

一家一家读着配的：说得出卖什么的写卖什么，照字面译了看不懂的不照字面（Client 是 PC 芯片）。没配的照原文写。
"""

from __future__ import annotations

import re

_BUSINESS = {
    "advertising": "广告",
    "other revenue": "其他收入",
    "reality labs": "Reality Labs（头显和眼镜）",
    # 亚马逊
    "online stores": "线上自营",
    "physical stores": "实体店",
    "third-party seller services": "第三方卖家服务",
    "advertising services": "广告",
    "subscription services": "会员订阅",
    "aws": "AWS 云",
    # 伯克希尔
    "insurance premiums earned": "保费",
    "sales and service revenues": "制造、零售和服务",
    "leasing revenues": "租赁",
    "interest, dividend and other investment income": "利息、股息等投资收入",
    "railroad transportation revenues": "铁路运输",
    "utility and energy operating revenues": "公用事业和能源",
    "utilities and energy operating revenues": "公用事业和能源",
    "service revenues and other income": "服务及其他",
    # 博通、台积电、高通、英特尔、超威半导体、英伟达、阿斯麦
    "semiconductor solutions": "半导体",
    "infrastructure software": "基础设施软件",
    "high performance computing": "高性能计算（含 AI）",
    "smartphone": "智能手机",
    "internet of things": "物联网",
    "automotive": "汽车",
    "digital consumer electronics": "消费电子",
    "equipment and services": "芯片和设备",
    "licensing": "专利许可",
    "intel products ccg": "PC 芯片",
    "intel products ccpg": "PC 和端侧芯片",
    "intel products dcai": "数据中心和 AI",
    "intel foundry": "代工",
    "intersegment eliminations": "分部间抵销",
    "data center": "数据中心",
    "client": "PC 芯片",
    "embedded": "嵌入式芯片",
    "compute": "数据中心：计算芯片",
    "networking": "数据中心：网络设备",
    "professional visualization": "专业图形",
    "oem and other": "代工厂及其他",
    "hyperscale": "数据中心：几家云巨头",
    "ai clouds, industrial, & enterprise": "数据中心：AI 云、工业和企业",
    "edge computing": "边缘计算（游戏、汽车、机器人）",
    "net system sales": "光刻机等设备",
    "net service and field option sales": "装机后的服务和升级",
    # 开市客、沃尔玛、星巴克、耐克、露露乐蒙
    "foods and sundries": "食品和杂货",
    "non-foods": "非食品",
    "fresh foods": "生鲜",
    "warehouse ancillary and other businesses": "加油站、药房等附属业务",
    "walmart u.s.": "沃尔玛美国",
    "walmart international": "沃尔玛国际",
    "sam's club u.s.": "山姆会员店（美国）",
    "company-operated coffeehouses": "自营店",
    "company-operated stores": "自营店",
    "licensed coffeehouses": "授权店",
    "licensed stores": "授权店",
    "footwear": "鞋",
    "apparel": "服装",
    "equipment": "运动装备",
    "global brand divisions": "全球品牌部门",
    "converse": "匡威",
    "women's apparel": "女装",
    "men's apparel": "男装",
    "accessories and other categories": "配饰及其他",
    # 微软
    "azure": "Azure 云",
    "microsoft 365 cloud": "Microsoft 365 云",
    "productivity and server licensing": "办公和服务器软件许可",
    "search and advertising": "搜索和广告",
    "search advertising": "搜索广告",
    "search and news advertising": "搜索和新闻广告",
    "gaming": "游戏",
    "industry solutions": "行业方案",
    "windows oem and devices": "Windows 预装和设备",
    "windows and devices": "Windows 和设备",
    "frontier and support services": "前沿和支持服务",
    "server products and cloud services": "服务器产品和云（含 Azure）",
    "microsoft 365 commercial products and cloud services": "Microsoft 365 商业版",
    "microsoft 365 consumer products and cloud services": "Microsoft 365 个人版",
    "linkedin": "领英",
    "dynamics products and cloud services": "Dynamics 企业管理软件",
    "enterprise and partner services": "企业和伙伴服务",
    # 拼多多
    "online marketing services and others": "广告（网络营销服务）及其他",
    "transaction services": "交易服务（佣金，含 Temu）",
    "merchandise sales": "商品销售",
    # 摩根大通
    "consumer & community banking": "个人和社区银行",
    "commercial & investment bank": "商业和投资银行",
    "asset & wealth management": "资产和财富管理",
    "net interest income": "净利息收入",
    "noninterest revenue": "非利息收入",
    "investment banking fees": "投行手续费",
    "principal transactions": "自营交易",
    "lending- and deposit-related fees": "存贷款手续费",
    "asset management fees": "资产管理费",
    "commissions and other fees": "佣金及其他手续费",
    "investment securities gains/(losses)": "证券投资损益",
    "mortgage fees and related income": "按揭手续费",
    "card income": "信用卡",
    "other income": "其他收入",
    # 特斯拉
    "automotive sales": "卖车",
    "automotive regulatory credits": "碳积分",
    "automotive leasing": "汽车租赁",
    "energy generation and storage": "发电和储能",
    "energy generation and storage segment revenue": "发电和储能",
    "services and other": "服务及其他",
    # 苹果、谷歌
    "wearables, home and accessories": "可穿戴、家居和配件",
    "services": "服务",
    "google search & other": "谷歌搜索及其他",
    "youtube ads": "YouTube 广告",
    "google network": "广告联盟",
    "google subscriptions, platforms, and devices": "订阅、平台和设备",
    "google cloud": "谷歌云",
    "other bets": "其他押注（Waymo 等）",
    "hedging gains (losses)": "套期损益",
    # 迪士尼
    "entertainment": "影视娱乐",
    "sports": "体育（ESPN）",
    "experiences": "乐园、邮轮和周边",
    "eliminations": "分部间抵销",
}
_REGION = {
    "united states": "美国",
    "u.s. operations": "美国",
    "non-u.s. operations": "美国以外",
    "united states and canada": "美国和加拿大",
    "united states and canada (ucan)": "美国和加拿大",
    "north america": "北美",
    "americas": "美洲",
    "other americas": "美洲其他",
    "latin america": "拉美",
    "latin america (latam)": "拉美",
    "europe": "欧洲",
    "emea": "欧洲、中东和非洲",
    "europe, middle east, and africa (emea)": "欧洲、中东和非洲",
    "europe, middle east & africa": "欧洲、中东和非洲",
    "europe, the middle east and africa": "欧洲、中东和非洲",
    "asia-pacific": "亚太",
    "asia pacific": "亚太",
    "apac": "亚太",
    "asia-pacific (apac)": "亚太",
    "asia pacific & latin america": "亚太和拉美",
    "rest of asia pacific": "亚太其他",
    "rest of asia": "亚洲其他",
    "greater china": "大中华区",
    "china": "中国",
    "china mainland": "中国大陆",
    "china (including hong kong)": "中国（含香港）",
    "hong kong sar, taiwan, and macau sar": "港澳台",
    "taiwan": "台湾",
    "japan": "日本",
    "south korea": "韩国",
    "singapore": "新加坡",
    "germany": "德国",
    "netherlands": "荷兰",
    "united kingdom": "英国",
    "canada": "加拿大",
    "mexico": "墨西哥",
    "international": "国际",
    "other international": "其他国家和地区",
    "other countries": "其他国家和地区",
    "other foreign": "其他国家和地区",
    "other regions": "其他地区",
    "other geographic areas": "其他地区",
    "rest of world": "其他国家和地区",
    "bottling investments": "装瓶投资",
    "corporate": "总部",
}
# 利润表上的行名，英文财报里没配上中文的（配上的写着「Research and development〔研发费用〕」）。
_ITEM = {
    "amortization of acquisition-related intangible assets": "无形资产摊销",
    "amortization of intangible assets": "无形资产摊销",
    "compensation expense": "薪酬",
    "cost of sales and services": "销售和服务成本",
    "cost of services": "服务成本",
    "demand creation expense": "品牌营销费用",
    "equity method earnings": "权益法投资收益",
    "income tax benefit": "所得税",
    "provision for taxes": "所得税",
    "insurance losses and loss adjustment expenses": "保险赔付",
    "interest expense, net": "利息净支出",
    "interest, net": "利息净支出",
    "interest income and other, net": "利息和其他收入",
    "interest and other income": "利息和其他收入",
    "investment gains": "投资损益",
    "investment and other income, net": "投资和其他收入",
    "net gain resulting from divestiture of certain operations": "出售业务的收益",
    "operating overhead expense": "运营管理费用",
    "other income, net": "其他收支净额",
    "other expense, net": "其他收支净额",
    "other and losses": "其他损益",
    "other operating charges": "其他经营费用",
    "product and distribution costs": "产品和配送成本",
    "professional and outside services": "外部服务费",
    "provision for credit losses": "信用损失准备",
    "research and development costs": "研发费用",
    "restructuring and impairment charges": "重组和减值",
    "restructuring and impairments": "重组和减值",
    "sales, general and administrative": "销售、一般及行政费用",
    "store operating expenses": "门店运营费用",
    "technology, communications and equipment expense": "技术和设备费用",
}
_EITHER = {"other": "其他", "others": "其他", "all other": "其他"}
_CHINESE = {**_BUSINESS, **_REGION, **_EITHER}
_HAN = re.compile(r"[一-鿿]")
_MARKS = re.compile(r"[®™]")


def chinese(name: str) -> str:
    """页面上怎么写这一块：英文的配中文，中文的照原文（制表符「╱」换成斜杠）。没配过的英文名也照原文。"""
    plain = _MARKS.sub("", name).replace("╱", "/").strip()
    return plain if _HAN.search(plain) else _CHINESE.get(plain.casefold(), plain)


_GLOSS = re.compile(r"〔([^〔〕]+)〕$")
# 「其他收益╱（亏损）净额」是「其他收益」，「其他（亏损）╱收益－净额」也是。
_ASIDE = re.compile(r"[（(][^（）()]*[）)]|[⁽⁾¹²³⁴*]")
_LOSS_FIRST = re.compile(r"[（(](?:亏损|损失|支出|开支|费用)[）)]\s?[╱/]")
_NET_OF = re.compile(r"[，,－-]?(?:净额|净值)$")


def item(name: str) -> str:
    """利润表上的一项，页面上怎么写：配着中文的用中文，去掉括注和「净额」。"""
    if gloss := _GLOSS.search(name):
        return gloss[1]
    plain = re.sub(r"\s+", " ", _ASIDE.sub("", _LOSS_FIRST.sub("", name))).replace("╱", "/").strip(" /")
    if not _HAN.search(plain):
        return _ITEM.get(plain.casefold(), plain)
    plain = re.sub("/+", "/", _NET_OF.sub("", plain)).strip("/ ")
    plain = re.sub(r"^由(.+?)所致的(?=利得|收益)", r"\1", plain)
    plain = re.sub(r"^按公允价值计(?:量且其变动计)?入(?:当期)?损益[的之]", "", plain).replace("之公允价值", "公允价值")
    return re.sub("(?:投资)?的投资收益$", "投资收益", plain)
