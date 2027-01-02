"""主要 A 股、港股、美股和未上市的公司种子。

同一别名只能属于一家公司。过短或容易撞进普通词的别名不收，
例如不用单独的「平安」「理想」「药明」。规则见 docs/mentions.md。
"""

from __future__ import annotations

import re
from typing import NamedTuple


class CompanySeed(NamedTuple):
    ticker: str | None
    name_zh: str
    name_en: str
    market: str
    aliases: tuple[str, ...]


def _company(
    ticker: str | None,
    name_zh: str,
    name_en: str,
    market: str,
    *aliases: str,
) -> CompanySeed:
    variants = list(aliases)
    for code in (ticker, *aliases):
        if code and re.fullmatch(r"[0-9]{1,5}\.HK", code):
            number = int(code[:-3])
            variants.extend([f"{number}.HK", f"{number:04d}.HK", f"{number:05d}.HK"])
    return CompanySeed(ticker, name_zh, name_en, market, tuple(dict.fromkeys(a for a in variants if a != ticker)))


SEEDS: tuple[CompanySeed, ...] = (
    # 持仓和观察的公司补了业务名，讲 Temu、Labubu、视频号、微信的文章也算提到这家公司。
    # 「微信」会收；公众号模板里的「微信扫一扫」等由 mentions.scrub_publisher_noise 滤掉。
    _company("00700.HK", "腾讯", "Tencent", "HK", "腾讯控股", "TCEHY", "0700.HK", "视频号", "微信", "WeChat"),
    _company("09988.HK", "阿里巴巴", "Alibaba", "HK", "阿里", "BABA"),
    _company("03690.HK", "美团", "Meituan", "HK", "美团点评"),
    _company("09618.HK", "京东", "JD.com", "HK", "京东集团", "JD"),
    _company("09888.HK", "百度", "Baidu", "HK", "BIDU"),
    _company("09999.HK", "网易", "NetEase", "HK", "NTES"),
    _company("01810.HK", "小米", "Xiaomi", "HK", "小米集团"),
    _company("01024.HK", "快手", "Kuaishou", "HK"),
    _company("09626.HK", "哔哩哔哩", "Bilibili", "HK", "B站", "BILI"),
    _company("09868.HK", "小鹏汽车", "XPeng", "HK", "小鹏", "XPEV"),
    _company("09866.HK", "蔚来", "NIO", "HK"),
    _company("02015.HK", "理想汽车", "Li Auto", "HK", "LI"),
    _company("09633.HK", "农夫山泉", "Nongfu Spring", "HK", "东方树叶"),
    _company("09992.HK", "泡泡玛特", "Pop Mart", "HK", "POPMART", "Labubu", "拉布布"),
    _company("02020.HK", "安踏体育", "Anta", "HK", "安踏"),
    _company("02331.HK", "李宁", "Li Ning", "HK"),
    _company("06690.HK", "海尔智家", "Haier", "HK", "海尔"),
    _company("00388.HK", "香港交易所", "HKEX", "HK", "港交所"),
    _company("00941.HK", "中国移动", "China Mobile", "HK"),
    _company("02269.HK", "药明生物", "WuXi Biologics", "HK"),
    _company("09926.HK", "康方生物", "Akeso", "HK", "Akeso Biopharma"),
    _company("01801.HK", "信达生物", "Innovent", "HK"),
    _company("09961.HK", "携程", "Trip.com", "HK", "携程集团", "TCOM"),
    _company("02423.HK", "贝壳", "Beike", "HK", "贝壳找房", "BEKE"),
    _company("PDD", "拼多多", "Pinduoduo", "US", "PDD Holdings", "Temu"),
    _company(None, "字节跳动", "ByteDance", "PRIVATE", "字节"),
    _company("AAPL", "苹果", "Apple", "US", "苹果公司", "iPhone"),
    _company("AMZN", "亚马逊", "Amazon", "US"),
    _company("MSFT", "微软", "Microsoft", "US"),
    _company("GOOGL", "谷歌", "Alphabet", "US", "Google", "GOOG"),
    _company("META", "Meta", "Meta Platforms", "US", "Facebook", "脸书"),
    _company("NVDA", "英伟达", "NVIDIA", "US"),
    _company("TSLA", "特斯拉", "Tesla", "US"),
    _company("TSM", "台积电", "TSMC", "US"),
    _company("AMD", "超威半导体", "AMD", "US"),
    _company("AVGO", "博通", "Broadcom", "US"),
    _company("ASML", "阿斯麦", "ASML", "US"),
    _company("QCOM", "高通", "Qualcomm", "US"),
    _company("INTC", "英特尔", "Intel", "US"),
    _company("NFLX", "奈飞", "Netflix", "US"),
    _company("JPM", "摩根大通", "JPMorgan", "US"),
    _company("BRK.B", "伯克希尔", "Berkshire", "US", "BRK.B"),
    _company("COST", "开市客", "Costco", "US", "好市多"),
    _company("KO", "可口可乐", "Coca-Cola", "US"),
    _company("DIS", "迪士尼", "Disney", "US"),
    _company("NKE", "耐克", "Nike", "US"),
    _company("SBUX", "星巴克", "Starbucks", "US"),
    _company("WMT", "沃尔玛", "Walmart", "US"),
    _company("LLY", "礼来", "Lilly", "US", "Eli Lilly"),
    _company("UNH", "联合健康", "UnitedHealth", "US"),
    _company("600519.SH", "贵州茅台", "Kweichow Moutai", "A", "茅台"),
    _company("000858.SZ", "五粮液", "Wuliangye", "A"),
    _company("000568.SZ", "泸州老窖", "Luzhou Laojiao", "A"),
    _company("600809.SH", "山西汾酒", "Shanxi Fenjiu", "A", "汾酒"),
    _company("601318.SH", "中国平安", "Ping An", "A", "平安保险", "02318.HK"),
    _company("000001.SZ", "平安银行", "Ping An Bank", "A"),
    _company("600036.SH", "招商银行", "China Merchants Bank", "A", "招行"),
    _company("601398.SH", "工商银行", "ICBC", "A", "工行", "01398.HK"),
    _company("601288.SH", "农业银行", "Agricultural Bank of China", "A", "农行", "01288.HK"),
    _company("601988.SH", "中国银行", "Bank of China", "A", "03988.HK"),
    _company("601166.SH", "兴业银行", "Industrial Bank", "A"),
    _company("600030.SH", "中信证券", "CITIC Securities", "A"),
    _company("300059.SZ", "东方财富", "East Money", "A"),
    _company("600900.SH", "长江电力", "China Yangtze Power", "A"),
    _company("601899.SH", "紫金矿业", "Zijin Mining", "A", "紫金"),
    _company("601088.SH", "中国神华", "China Shenhua", "A", "神华"),
    _company("600028.SH", "中国石化", "Sinopec", "A", "中石化", "中国石油化工", "00386.HK"),
    _company("601857.SH", "中国石油", "PetroChina", "A", "中石油", "00857.HK"),
    _company("600938.SH", "中国海油", "CNOOC", "A", "中海油", "00883.HK"),
    _company("002594.SZ", "比亚迪", "BYD", "A", "01211.HK"),
    _company("300750.SZ", "宁德时代", "CATL", "A"),
    _company("601012.SH", "隆基绿能", "LONGi", "A", "隆基股份", "隆基"),
    _company("002475.SZ", "立讯精密", "Luxshare", "A", "立讯"),
    _company("002371.SZ", "北方华创", "NAURA", "A"),
    _company("688981.SH", "中芯国际", "SMIC", "A", "中芯", "00981.HK"),
    _company("688041.SH", "海光信息", "Hygon", "A", "海光"),
    _company("603986.SH", "兆易创新", "GigaDevice", "A", "兆易"),
    _company("002230.SZ", "科大讯飞", "iFlytek", "A", "讯飞"),
    _company("000333.SZ", "美的集团", "Midea", "A", "美的", "00300.HK"),
    _company("000651.SZ", "格力电器", "Gree", "A", "格力"),
    _company("600276.SH", "恒瑞医药", "Hengrui", "A", "恒瑞"),
    _company("603259.SH", "药明康德", "WuXi AppTec", "A", "02359.HK"),
    _company("300760.SZ", "迈瑞医疗", "Mindray", "A", "迈瑞"),
    _company("300015.SZ", "爱尔眼科", "Aier", "A"),
    _company("601888.SH", "中国中免", "China Tourism Group Duty Free", "A", "中免"),
    _company("002714.SZ", "牧原股份", "Muyuan", "A", "牧原"),
    _company("600887.SH", "伊利股份", "Yili", "A", "伊利"),
    _company("002352.SZ", "顺丰控股", "SF Holding", "A", "顺丰"),
    _company("002415.SZ", "海康威视", "Hikvision", "A", "海康"),
    _company("000725.SZ", "京东方", "BOE", "A"),
    _company("002027.SZ", "分众传媒", "Focus Media", "A", "分众"),
    _company("300274.SZ", "阳光电源", "Sungrow", "A"),
    _company("601127.SH", "赛力斯", "Seres", "A", "问界"),
    _company("002460.SZ", "赣锋锂业", "Ganfeng Lithium", "A", "赣锋"),
    _company("300014.SZ", "亿纬锂能", "EVE Energy", "A", "亿纬"),
    # 2027-01-01 按 tools/company_gaps.py 数出来的补（收哪些、不收哪些见 docs/mentions.md「2027-01-01 补的公司」）。
    # 代码是平常英文词的美股写成「SHOP.US」，不然每篇写着 shop、spot、race 的英文文章都会挂上。
    _company(None, "华为", "Huawei", "PRIVATE"),
    _company(None, "OpenAI", "OpenAI", "PRIVATE", "ChatGPT"),
    _company("ANT.US", "Anthropic", "Anthropic", "US", "Claude"),
    _company(None, "DeepSeek", "DeepSeek", "PRIVATE", "深度求索"),
    _company(None, "月之暗面", "Moonshot AI", "PRIVATE", "Kimi"),
    _company("02513.HK", "智谱", "Zhipu", "HK", "智谱AI", "智谱华章"),
    _company("00100.HK", "MiniMax", "MiniMax", "HK", "稀宇科技"),
    _company(None, "Manus", "Manus", "PRIVATE"),
    _company("SPCX", "SpaceX", "SpaceX", "US"),
    _company("DIDIY", "滴滴", "DiDi", "US", "滴滴出行", "滴滴打车"),
    _company("UBER", "Uber", "Uber", "US", "优步"),
    _company(None, "小红书", "Xiaohongshu", "PRIVATE", "RedNote"),
    _company("02390.HK", "知乎", "Zhihu", "HK", "ZH.US"),
    _company("09898.HK", "微博", "Weibo", "HK", "新浪微博", "WB.US"),
    _company("00625.HK", "SHEIN", "SHEIN", "HK", "希音"),
    _company("VIPS.US", "唯品会", "Vipshop", "US"),
    _company("01797.HK", "东方甄选", "East Buy", "HK"),
    _company("06051.HK", "有赞", "Youzan", "HK"),
    _company(None, "蚂蚁集团", "Ant Group", "PRIVATE", "蚂蚁金服", "蚂蚁"),
    _company("ABNB", "Airbnb", "Airbnb", "US", "爱彼迎"),
    _company("SPOT.US", "Spotify", "Spotify", "US"),
    _company("SHOP.US", "Shopify", "Shopify", "US"),
    _company(None, "Stripe", "Stripe", "PRIVATE"),
    _company("FIG.US", "Figma", "Figma", "US"),
    _company("ORCL", "甲骨文", "Oracle", "US"),
    _company("IBM", "IBM", "IBM", "US"),
    _company("ARM.US", "Arm", "Arm", "US", "ARM", "安谋"),
    _company("MU.US", "美光科技", "Micron", "US", "美光"),
    _company(None, "三星电子", "Samsung", "OTHER", "三星"),
    _company(None, "软银", "SoftBank", "OTHER"),
    _company(None, "任天堂", "Nintendo", "OTHER"),
    _company("09660.HK", "地平线", "Horizon Robotics", "HK", "地平线机器人"),
    _company("02525.HK", "禾赛科技", "Hesai", "HK", "禾赛", "HSAI"),
    _company("688836.SH", "宇树科技", "Unitree", "A", "宇树"),
    _company(None, "大疆", "DJI", "PRIVATE", "大疆创新"),
    _company("688775.SH", "影石创新", "Insta360", "A", "影石"),
    _company("300866.SZ", "安克创新", "Anker", "A", "安克", "00668.HK"),
    _company(None, "追觅科技", "Dreame", "PRIVATE", "追觅"),
    _company(None, "荣耀", "HONOR", "PRIVATE", "荣耀手机"),
    _company(None, "OPPO", "OPPO", "PRIVATE"),
    _company(None, "vivo", "vivo", "PRIVATE"),
    _company("00175.HK", "吉利汽车", "Geely", "HK", "吉利", "吉利集团", "吉利控股"),
    _company("09863.HK", "零跑汽车", "Leapmotor", "HK", "零跑"),
    _company("09973.HK", "奇瑞汽车", "Chery", "HK", "奇瑞"),
    _company("601238.SH", "广汽集团", "GAC", "A", "广汽", "02238.HK"),
    _company("600104.SH", "上汽集团", "SAIC", "A", "上汽"),
    _company("TM.US", "丰田", "Toyota", "US", "丰田汽车"),
    _company(None, "大众汽车", "Volkswagen", "OTHER", "大众集团", "上汽大众", "大众中国"),
    _company(None, "宝马", "BMW", "OTHER", "宝马集团"),
    _company(None, "奔驰", "Mercedes-Benz", "OTHER", "梅赛德斯", "Mercedes"),
    _company(None, "保时捷", "Porsche", "OTHER"),
    _company("RACE.US", "法拉利", "Ferrari", "US"),
    _company("LKNCY", "瑞幸咖啡", "Luckin", "US", "瑞幸", "Luckin Coffee"),
    _company(None, "库迪咖啡", "Cotti", "PRIVATE", "库迪", "Cotti Coffee"),
    _company("02097.HK", "蜜雪冰城", "MIXUE", "HK", "蜜雪集团", "蜜雪"),
    _company("01364.HK", "古茗", "Guming", "HK"),
    _company(None, "喜茶", "HEYTEA", "PRIVATE"),
    _company("CHA.US", "霸王茶姬", "CHAGEE", "US", "茶姬"),
    _company("MCD", "麦当劳", "McDonald's", "US", "金拱门"),
    _company("09987.HK", "百胜中国", "Yum China", "HK", "百胜", "YUMC"),
    _company("06862.HK", "海底捞", "Haidilao", "HK"),
    _company(None, "元气森林", "Genki Forest", "PRIVATE"),
    _company("605499.SH", "东鹏饮料", "Eastroc Beverage", "A", "东鹏特饮", "东鹏", "09980.HK"),
    _company(None, "娃哈哈", "Wahaha", "PRIVATE", "哇哈哈"),
    _company("09896.HK", "名创优品", "MINISO", "HK", "名创", "MNSO"),
    _company("06181.HK", "老铺黄金", "Laopu Gold", "HK", "老铺"),
    _company(None, "优衣库", "UNIQLO", "OTHER", "迅销", "Fast Retailing"),
    _company("LULU.US", "lululemon", "lululemon", "US", "露露乐蒙"),
    _company(None, "爱马仕", "Hermès", "OTHER"),
    _company("YSG", "逸仙电商", "Yatsen", "US", "逸仙", "完美日记"),
    _company("02145.HK", "上美股份", "Chicmax", "HK", "韩束"),
    _company("601933.SH", "永辉超市", "Yonghui", "A", "永辉"),
    _company(None, "胖东来", "Pangdonglai", "PRIVATE"),
    _company(None, "奥乐齐", "ALDI", "PRIVATE", "阿尔迪"),
    _company("01768.HK", "鸣鸣很忙", "Busy Ming", "HK", "零食很忙", "赵一鸣零食"),
    _company("02411.HK", "百果园", "Pagoda", "HK"),
    _company("01519.HK", "极兔速递", "J&T Express", "HK", "极兔"),
    _company("ATAT", "亚朵", "Atour", "US", "亚朵集团"),
    _company("01179.HK", "华住集团", "H World", "HK", "华住", "HTHT"),
    _company("000002.SZ", "万科", "Vanke", "A", "万科A", "02202.HK", "万科地产"),
    _company(None, "恒大", "Evergrande", "PRIVATE", "中国恒大", "恒大集团", "恒大地产"),
)


# 常见的姓，后面跟着一个公司名的是人名：「王小米」「王海光」。「张、周、何、高、许、于、方」不收：「一张小米门店的照片」
# 「上周小米」「为何小米」「提高小米」「也许小米」「关于小米」「官方小米」说的都是公司。
_SURNAMES = "王李刘陈杨赵吴徐孙郭梁宋唐冯邓曹董袁潘蒋蔡"

# 有歧义的别名。问题里的公司名只受 exclude 约束；文章里还要看 needs 和 conflicts。
# exclude：落在这些写法里的命中不算（正则），例如「烟台苹果」「中美的关系」「中国银行业」。
# needs：这个别名要有佐证词（或这家公司的其他写法）在同一篇里才算。
# conflicts：给了的话，只有同一篇里出现这些词（说明可能在讲别的东西）时才要佐证；
#   没给就一律要佐证。「苹果」只在讲水果、农产品的文章里要求佐证，讲苹果公司的短帖不受影响。
ALIAS_RULES: dict[str, dict] = {
    "苹果": {
        "needs": {
            "苹果": [
                "iPhone", "iPad", "iOS", "macOS", "Mac", "MacBook", "iMac", "AirPods", "Vision Pro", "App Store",
                "Apple Watch", "iCloud", "Siri", "库克", "乔布斯", "苹果手机", "苹果链", "果链", "苹果产业链",
                "苹果供应链", "苹果生态", "苹果税", "智能手机", "高端手机", "手机业务", "手机市场", "手机销量",
                "手机出货", "手机厂商", "手机行业", "手机品牌", "平板电脑", "应用商店", "富士康", "鸿海", "立讯",
            ],
        },
        "conflicts": {
            "苹果": [
                "水果", "果农", "果园", "鲜果", "果品", "农产品", "农副产品", "生鲜", "产区", "种植", "亩产", "农户",
                "收购价", "一斤", "每斤", "元/斤", "公斤", "红富士", "冰糖心", "橙子", "脐橙", "柑橘", "香蕉", "梨子",
                "猕猴桃", "葡萄", "草莓", "西瓜",
            ],
        },
        # 只排除明确是水果的写法。「苹果收购」「苹果园区」「苹果核心」这类是公司，不能排除。
        "exclude": [
            r"(?:烟台|阿克苏|洛川|静宁|栖霞|昭通|盐源|天水|延安|陕西|山东|新疆|甘肃|红富士|富士|嘎啦|蛇果|丑|冰糖心|糖心"
            r"|有机|新鲜|一斤|斤|一箱|筐|吃|削|啃|摘)苹果",
            r"17\.5\s*[°度]?\s*苹果",
            r"苹果(?:汁|醋|树|派|味|酱|脆片|罐头|种植|产区|果农|丰收|滞销|苗)",
            r"苹果园(?!区)",
            r"苹果核(?!心)",
        ],
    },
    "贵州茅台": {
        "exclude": [r"茅台(?:镇|机场|学院|县)"],
    },
    "美的集团": {
        # 单独的「美的」在不谈家电的文章里多半是形容词，一律要佐证。
        "needs": {
            "美的": [
                "空调", "家电", "冰箱", "洗衣机", "小天鹅", "库卡", "KUKA", "方洪波", "何享健", "美的置业", "美的电器",
                "白电", "格力", "海尔", "暖通",
            ],
        },
        # 「中美的」「欧美的」「完美的」「最美的」「沙特阿美的」里都有「美的」。「很多美的产品」「格力和美的」照算。
        "exclude": [
            r"(?:中|欧|日|英|北|南|全|阿|拉|赴|留|旅|访|完|最|很|更|太|真|甜|优|精|华|柔|唯|审|健|俊|秀|丰|鲜|肥|甘|娇"
            r"|凄|赞|绝|貌|爱|臭|选|两全其|物|媲|房利)美的",
            r"(?<![中美])国美的",
            r"丑小天鹅",
        ],
    },
    "字节跳动": {
        "needs": {
            "字节": [
                "抖音", "TikTok", "今日头条", "头条", "飞书", "豆包", "火山引擎", "张一鸣", "梁汝波", "西瓜视频",
                "Pico", "剪映", "巨量引擎", "红果",
            ],
        },
        "conflicts": {
            "字节": [
                "字节码", "内存", "编码", "字符", "比特", "二进制", "数据类型", "千字节", "兆字节", "指针", "编译",
            ],
        },
        # 只排除计算机里的「字节」。「很多字节跳动的员工」整词是字节跳动，不受影响。
        "exclude": [
            r"\d\s*字节", r"字节(?:码|数|流|序|对齐|长度)", r"(?:千|兆|吉|个|多|单|双|四|八)字节",
            # 分享出来的一条链接、标题末尾的网站名、贴出来的一段豆包的回答，不是在讲抖音、今日头条、豆包。
            r"打开抖音", r"(?:抖音|今日头条)(?:短视频|视频|短|文章)?链接", r"[-—_|｜]\s?今日头条", r"豆包[:：]",
            r"红果(?:汁|树|茶|干|罐头)",
        ],
    },
    "小米": {
        "needs": {
            "小米": [
                "雷军", "小米手机", "小米汽车", "小米之家", "米家", "Redmi", "红米", "MIUI", "澎湃OS", "SU7", "YU7",
                "智能手机", "手机业务", "手机市场", "手机销量", "手机出货", "手机厂商", "手机品牌", "IoT", "生态链",
                "米粉",
            ],
        },
        "conflicts": {
            "小米": ["粥", "杂粮", "粮食", "五谷", "食谱", "谷子", "小米辣", "小米椒"],
        },
        # 「主播王小米」是人名。
        "exclude": [
            r"小米(?:粥|辣|椒|饭|稀饭|酒)", r"(?:黄|熬)小米", r"小米加步枪", rf"[{_SURNAMES}]小米",
            r"[玉大黄糯江虾]米家", r"红米(?:饭|肠|粥|酒)",
        ],
    },
    "贝壳": {
        "needs": {
            "贝壳": [
                "链家", "彭永东", "左晖", "经纪人", "房产经纪", "二手房", "新房", "房产中介", "中介", "租赁", "房源",
                "家装",
            ],
        },
        "conflicts": {
            "贝壳": ["海边", "沙滩", "海滩", "海洋", "贝类", "珍珠", "化石", "软体动物", "海螺"],
        },
        "exclude": [r"贝壳(?:类|粉|饰|画)", r"(?:捡|海|拾)贝壳"],
    },
    "海光信息": {
        # 「上海光大」「珠海光库」「威海光威」「青海光伏」「红海光缆」里都有「海光」；「王海光」是人名。
        "exclude": [r"[上珠威青南东北渤黄红四沿大临内跨]海光", rf"[{_SURNAMES}]海光"],
    },
    "中国移动": {
        # 「中国移动互联网」「中国移动支付」说的是中国的移动互联网，不是中国移动这家公司。
        "exclude": [r"中国移动(?:互联网|支付|游戏|电商|广告|应用|端|视频|办公|医疗|社交|设备)"],
    },
    "伊利股份": {
        # 伊利诺伊州、伊利亚（人名）、伊利湖。
        "exclude": [r"伊利(?:诺伊|诺斯|亚|湖|里亚)"],
    },
    "紫金矿业": {
        "exclude": [r"紫金(?:山|港|农商|保险|财险|县|街|城|阁)", r"华泰紫金"],
    },
    "阿里巴巴": {
        # 产品名撞上的：高德纳、高德康是人名，「提高德国的关税」「板上钉钉」「钉钉子」「普通义务教育」。
        "exclude": [
            r"阿里(?:山|地区|郎)", r"·阿里|阿里·", r"高德(?:红外|置地|纳|康|拉特)", r"[提最新创更崇]高德",
            r"夸克(?:网盘|粒子|模型|胶子)", r"板上钉钉", r"钉钉子", r"普通义",
        ],
    },
    "亚马逊": {
        "exclude": [r"亚马逊(?:雨林|河|流域|森林|地区|丛林)"],
    },
    "中国银行": {
        # 「中国银行业」「中国银行保险监督管理委员会」「中国银行间市场」「中国银行体系」「中国银行股」不是中国银行。
        # 「中国银行股份有限公司」「中国银行股价」照算。
        "exclude": [r"中国银行(?:业|保险|间|体系|系统)", r"中国银行股(?![份价东票息权])"],
    },
    "中国石油": {
        # 中国石化的全称「中国石油化工」由中国石化的别名接住（同一位置取最长）。
        # 「中国石油需求」「中国石油进口」说的是中国的石油。
        "exclude": [
            r"中国石油(?:大学|和化学|学会|需求|消费|进口|出口|产量|储备|供应|安全|市场|对外依存|库存|价格)",
        ],
    },
    # 下面这些中文短名嵌在别的词里（审核 V7，2026-11-14 用真实种子跑出来的误伤）。每条只排除明确不是这家公司的写法。
    "高通": {
        # 「高通胀」「高通量」「提高通过率」「步步高通过」。
        "exclude": [r"高通(?:胀|量|缩|道|过|货|铁)", r"(?:提|步步|抬)高通"],
    },
    "工商银行": {
        # 「代工行业」「化工行业」「员工行为」「复工行动」里的「工行」。「工行业绩」「工行业务」照算。
        "exclude": [
            r"(?:化|军|轻|重|手|施|加|员|复|开|停|分|木|美|电|竣|职|打|用|童|罢|怠|赶|完|收|劳|代|零|人|返|理)工行",
            r"工行业(?![绩务])",
        ],
    },
    "中芯国际": {
        # 「其中芯片」「集中芯片」。「其中芯国际」照算。
        "exclude": [r"[其集当之从空]中芯(?!国际)"],
    },
    "京东": {
        # 「南京东路」「北京东五环」「北京东南五环」「北京东单」；英文的 JD Vance。
        "exclude": [
            r"[南北]京东(?:路|站|街|[一二三四五六]环|郊|城|区|部|侧|边|面|门|大街|南|北|单|直门|四(?![季个大家]))",
            r"JD\s+Vance",
        ],
    },
    "京东方": {
        # 「北京东方雨虹」「北京东方红」：北京 + 东方。「北京京东方」照算。
        "exclude": [r"北京东方"],
    },
    "美团": {
        # 「完美团队」「北美团队」「中美团队」。
        "exclude": [r"完美团", r"[北南欧中]美团队", r"小象(?:牙|鼻)"],
    },
    "快手": {
        # 「很快手机就」「欢快手中」；「可灵活调整」不是可灵。
        "exclude": [r"[很欢尽]快手[机中里上头]", r"可灵(?:活|敏|巧|验|动|性|通)"],
    },
    "格力电器": {
        # 「产品力和价格力」「人格力量」「扎克伯格力主」。
        "exclude": [r"[价人性伯]格力(?!电器)"],
    },
    "隆基绿能": {
        # 「埃隆基本上」「梅隆基金会」。
        "exclude": [r"[埃梅]隆基(?!绿能|股份)"],
    },
    "李宁": {
        # 前面写着职务的是同名的人。创始人李宁还是这家公司的。
        "exclude": [r"(?:副总裁|总监|经理|记者|编辑)李宁"],
    },
    "兴业银行": {
        "exclude": [r"法国兴业银行"],
    },
    "中国中免": {
        # 「其中免费」「集中免除」。
        "exclude": [r"[其集之当]中免"],
    },
    "百度": {
        # 「几百度电」「数百度的高温」。「上百度搜」照算。
        "exclude": [r"(?:几|数|[一二三四五六七八九两])百度(?!搜|地图|网盘|贴吧|文库|百科|知道|一下)"],
    },
    "分众传媒": {
        # 「细分众多」「部分众筹」「充分众」。
        "exclude": [r"[细区划部充十万百千成过]分众"],
    },
    "招商银行": {
        # 「招行业人才」。「招行业绩」「招行业务」照算。
        "exclude": [r"招行业(?!绩|务)"],
    },
    "中国神华": {
        # 「精神华丽」。
        "exclude": [r"精神华"],
    },
    "特斯拉": {
        "exclude": [r"Nikola\s+Tesla"],
    },
    "中国石化": {
        "exclude": [r"中国石化联合会"],
    },
    # 下面三家没有歧义的简称，排除的是和产品名（PRODUCTS）撞上的写法。
    "腾讯": {
        "exclude": [r"[金银]元宝", r"元宝(?:山|枫|湾)"],
    },
    "沃尔玛": {
        # 「山姆大叔」；「山姆·奥特曼」「山姆奥特曼」是人名。
        "exclude": [r"山姆大叔", r"山姆\s?[·•・‧]", r"山姆\s?[奥阿][特尔]"],
    },
    "比亚迪": {
        # 「奔腾势头」。
        "exclude": [r"[奔升飞欢沸蒸热]腾势"],
    },
    # 2027-01-01 补的公司。两个字的名字和旁边的字凑成别的词的，多半是从搜索那张名单（brands.MIXED）搬来的。
    "华为": {
        "exclude": [r"升华为", r"华为(?:人民|难)"],
    },
    "Anthropic": {
        # 人名：克劳德·莫奈、香农。
        "exclude": [r"(?:Jean[- ]|Van )Claude", r"Claude (?:Shannon|Monet|Debussy|Lemieux)"],
    },
    "滴滴": {
        "exclude": [r"点滴滴", r"滴滴答", r"滴滴滴+"],
    },
    "微博": {
        # 发在微博上的一句话，不是在讲微博这门生意。
        "exclude": [
            r"(?:发|条|其|的|个人|官方|在|转发|刷|开通)微博(?!的|广告|收入|财报|用户|股价|公司)",
            r"微博(?:上|账号|称|表示|发文|发布|发帖|截图|链接|网友|认证|正文|热搜)", r"@\S{1,12}微博",
        ],
    },
    "小红书": {
        "exclude": [r"小红书(?:号|账号|链接|截图|同名)", r"来自小红书|来源[:：]\s?小红书"],
    },
    "有赞": {
        "exclude": [r"[没只所还国]有赞", r"有赞[助同赏美扬许叹誉]"],
    },
    "蚂蚁集团": {
        "needs": {
            "蚂蚁": [
                "支付宝", "花呗", "借呗", "余额宝", "芝麻信用", "网商银行", "阿里", "井贤栋", "韩歆毅", "灵波", "阿福",
            ],
        },
        "exclude": [r"蚂蚁(?:搬家|上树|窝|森林|庄园|军团|雄兵)", r"[只群小白红]蚂蚁"],
    },
    "甲骨文": {
        "exclude": [r"甲骨文(?:字|研究|发现|出土|里的|中的|拓片)", r"殷墟甲骨文", r"Oracle of (?:Omaha|Delphi)"],
    },
    "三星电子": {
        "exclude": [
            r"三星(?:堆|级|酒店|餐厅|推荐|好评|米其林)", r"(?:米其林|福禄寿|林)三星",
        ],
    },
    "地平线": {
        # 「海平线」「地平线上」是景色。
        "needs": {
            "地平线": [
                "余凯", "征程", "智驾", "智能驾驶", "自动驾驶", "辅助驾驶", "芯片", "车企", "Mobileye", "Momenta",
                "现金流量表",  # 单取出来的那张表，正文里没有别的词
            ],
        },
        "exclude": [r"地平线(?:上|以[上下]|之[上下]|尽头)", r"(?:在|出)地平线"],
    },
    "大疆": {
        "exclude": [r"[扩最]大疆(?:域|土|界)", r"大疆(?:域|土|界)"],
    },
    "安克创新": {
        "exclude": [r"安克(?:雷|拉)"],
    },
    "荣耀": {
        # 库里的「荣耀」一半是「王者荣耀」，再就是平常说的光荣。
        "needs": {
            "荣耀": [
                "赵明", "李健", "华为", "小米", "OPPO", "vivo", "智能手机", "手机厂商", "手机品牌", "折叠屏", "MagicOS",
            ],
        },
        "exclude": [
            r"(?:王者|者)荣耀",
                r"(?:的|是|为|份|种|无上|最高|至高|集体|家族|历史|国家|民族|群体的)荣耀(?!手机|终端|Magic)",
            r"荣耀(?:感|时刻|战区|之|归|勋章|和尊严)",
        ],
    },
    "vivo": {
        "exclude": [r"(?i:\b(?:in|ex) vivo)"],
    },
    "吉利汽车": {
        "exclude": [
            r"[英安不大]吉利", r"吉利(?:丁|德|服|数|亚|斯|的(?:数字|日子|话))", r"[图讨]个?吉利",
        ],
    },
    "广汽集团": {
        # 「推广汽车」；合资公司的名字里带着，讲的是那个牌子。
        "exclude": [r"推广汽"],
    },
    "上汽集团": {
        "exclude": [r"[以加用向路网线市车马送装跟赶坐]上汽(?!集团)", r"上汽通用五菱"],
    },
    "大众汽车": {
        "exclude": [r"大众汽车(?:消费|市场(?!份额))"],
    },
    "宝马": {
        "exclude": [r"(?:香车|良驹|汗血|珠)宝马"],
    },
    "奔驰": {
        "exclude": [r"(?:风驰电掣|飞速|纵横|疾速|策马|列车|自由)奔驰", r"奔驰(?:在|的(?:骏马|列车|马))"],
    },
    "古茗": {"exclude": [r"蒙古茗"]},
    "喜茶": {"exclude": [r"[欢惊恭]喜茶"]},
    "海底捞": {"exclude": [r"海底捞(?:针|月|起|上来|出)"]},
    "东鹏饮料": {"exclude": [r"东鹏(?:控股|瓷砖|陶瓷|洁具|合立)"]},
    "名创优品": {"exclude": [r"[一万几]名创", r"名创(?:业|始|作|造)"]},
    "老铺黄金": {"exclude": [r"老铺子", r"百年老铺(?!黄金)"]},
    "逸仙电商": {"exclude": [r"孙逸仙", r"逸仙路"]},
    "永辉超市": {"exclude": [rf"[{_SURNAMES}]永辉"]},
    "百胜中国": {"exclude": [r"战百胜", r"百胜(?:智能|客)"]},
    "美光科技": {"exclude": [r"[精完优]美光", r"美光(?:滑|线)"]},
    "极兔速递": {"exclude": [r"积极兔"]},
    "华住集团": {"exclude": [r"[中万]华住(?!集团)"]},
    "恒大": {"exclude": [r"永恒大"]},
    "月之暗面": {"exclude": [r"(?i:Kimi (?:Raikkonen|Räikkönen|Antonelli))"]},
}


MARKETS = frozenset({"A", "HK", "US", "OTHER", "PRIVATE"})
MARKET_LABELS = {
    "A": "A股",
    "HK": "港股",
    "US": "美股",
    "OTHER": "其他市场",
    "PRIVATE": "未上市",
}

# 产品和子公司的名字。只写「抖音」、没写「字节跳动」的文章，标题里写着或者通篇在讲，也算在讲字节跳动
# （mentions.document_mentions）；读问题时不认，问「抖音」不等于问字节跳动。随 ALIAS_RULES 一起写进公司表。
# 只收公司自己的，参股的不收（支付宝是蚂蚁的，不挂在阿里下面；始祖鸟是亚玛芬的）。平常当别的字用的不收
# （「上网搜一搜」），或者在 exclude 里写明哪种写法不算。
PRODUCTS: dict[str, tuple[str, ...]] = {
    "腾讯": ("王者荣耀", "和平精英", "元宝", "混元", "QQ音乐", "QQ 音乐", "QQ空间"),
    "阿里巴巴": (
        "淘宝", "天猫", "淘天", "闲鱼", "饿了么", "盒马", "高德", "钉钉", "夸克", "飞猪", "千问", "通义", "Qwen",
        "平头哥", "Lazada", "速卖通", "AliExpress", "优酷", "淘特", "聚划算", "菜鸟网络", "菜鸟驿站", "菜鸟裹裹",
    ),
    "美团": ("大众点评", "小象超市", "小象", "快乐猴", "Keeta"),
    "京东": ("七鲜", "京喜"),
    "百度": ("萝卜快跑", "文心一言", "文心大模型"),
    "网易": ("蛋仔派对", "逆水寒"),
    "小米": ("红米", "Redmi", "米家", "SU7", "YU7"),
    "快手": ("可灵",),
    "蔚来": ("乐道汽车", "乐道L60", "乐道 L60", "乐道L90", "乐道 L90"),
    "理想汽车": (
        "理想同学", "理想ONE", "理想 ONE", "理想MEGA", "理想 MEGA", "理想L6", "理想 L6", "理想L7", "理想 L7", "理想L8",
        "理想 L8", "理想L9", "理想 L9", "理想i6", "理想 i6", "理想i8", "理想 i8",
    ),
    "比亚迪": ("腾势", "方程豹", "仰望U8", "仰望 U8"),
    "安踏体育": ("FILA", "斐乐"),
    "海尔智家": ("卡萨帝",),
    "美的集团": ("小天鹅", "库卡", "COLMO"),
    "伊利股份": ("安慕希", "金典", "优酸乳"),
    "携程": ("去哪儿网", "去哪儿旅行", "Skyscanner"),
    "贝壳": ("链家",),
    "拼多多": ("多多买菜", "拼夕夕"),
    "字节跳动": (
        "抖音", "TikTok", "今日头条", "飞书", "豆包", "番茄小说", "番茄免费小说", "红果短剧", "红果", "剪映", "CapCut",
        "火山引擎", "巨量引擎", "即梦", "Seedance", "西瓜视频", "懂车帝", "抖店", "抖省省", "汽水音乐", "PICO", "Trae",
    ),
    "苹果": ("iPad", "AirPods", "MacBook", "Vision Pro", "App Store", "AppStore", "Siri"),
    "亚马逊": ("AWS", "Alexa", "Kindle", "Prime Video"),
    "微软": ("Azure", "LinkedIn", "领英", "Xbox", "Copilot"),
    "谷歌": ("YouTube", "Gemini", "Waymo", "DeepMind", "NotebookLM", "TPU"),
    "Meta": ("Instagram", "WhatsApp", "Reels", "Oculus", "Llama"),
    "特斯拉": ("FSD", "Optimus", "Cybertruck", "Model Y", "Model 3", "Model S", "Model X"),
    "英伟达": ("CUDA",),
    "伯克希尔": ("GEICO", "BNSF", "喜诗糖果"),
    "开市客": ("柯克兰", "Kirkland Signature"),
    "沃尔玛": ("山姆", "Sam's Club"),
    "可口可乐": ("雪碧", "美汁源"),
    "迪士尼": ("ESPN", "Hulu", "皮克斯", "漫威"),
    "礼来": ("替尔泊肟", "穆峰达", "Mounjaro", "Zepbound"),
    "康方生物": ("依沃西",),
    "信达生物": ("玛仕度肽", "信迪利单抗"),
    "华为": ("鸿蒙智行", "昇腾", "海思", "麒麟芯片", "乾崑", "尊界", "智界", "享界", "尚界", "Mate 60", "Mate XT"),
    "OpenAI": ("Sora", "GPT-4o", "GPT-4", "GPT-5"),
    "SpaceX": ("星链", "Starlink", "xAI", "Grok"),
    "蚂蚁集团": ("支付宝", "Alipay", "花呗"),
    "名创优品": ("TOP TOY", "TOPTOY"),
    "百胜中国": ("肯德基", "KFC", "必胜客"),
    "吉利汽车": ("极氪", "领克"),
    "广汽集团": ("埃安", "传祺"),
    "上汽集团": ("智己",),
    "任天堂": ("Nintendo Switch",),
    "逸仙电商": ("小奥汀", "科兰黎"),
    "鸣鸣很忙": ("赵一鸣",),
}


def alias_rules(name_zh: str) -> dict:
    """写进公司表 alias_rules 的一整份：歧义规则加上产品名。"""
    rules = dict(ALIAS_RULES.get(name_zh, {}))
    if name_zh in PRODUCTS:
        rules["products"] = list(PRODUCTS[name_zh])
    return rules
