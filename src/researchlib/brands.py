"""公司表里没有、问得到的公司和牌子。

问到它们，写着这个名字的段落先摆，没写到的放在后面、写明几段（retrieval._told_apart）。词典里没有的（「得物」切成两个
单字，「海螺水泥」切成两个词）整个去找。公司表管的是有公司页、抽判断的那些，加一家要 Zhilin 定；这里只管搜索，不出现
在页面上，见到新的就往里加。

「、」隔开两家，「=」连着同一家的几种叫法：打「优衣库」，写「UNIQLO」的也算写到。平常当别的字用的不收：「统一」「一条」
「在行」「得到」「浪潮」，收全名（「统一企业」）。名字和旁边的字凑成别的词的（「觉得物流」里有「得物」，「荣耀」一半是
「王者荣耀」），把旁边那个字写进 MIXED。加完在正式库上跑 tools/brand_counts.py，看写了多少段、旁边常是哪些字。
"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection
from functools import lru_cache

LISTED = """
咖啡、茶饮：瑞幸=瑞幸咖啡=Luckin、库迪=库迪咖啡=Cotti、Manner=MANNER、幸运咖、Tims=天好咖啡、Costa=咖世家、Seesaw
挪瓦咖啡=NOWWA、皮爷=Peet's、蓝瓶=蓝瓶咖啡=Blue Bottle、肯悦=KCOFFEE、太平洋咖啡、三顿半、雀巢=Nestlé=Nestle
蜜雪=蜜雪冰城=蜜雪集团、喜茶=HEYTEA、奈雪=奈雪的茶、霸王茶姬=茶姬=CHAGEE、古茗、茶百道、沪上阿姨、茶颜悦色
书亦=书亦烧仙草、益禾堂、甜啦啦、爷爷不泡茶、茉莉奶白、茉酸奶、柠季、乐乐茶、贡茶、丘大叔、阿嬷手作、林里柠檬茶=LINLEE
野人先生、八马茶业=八马、小罐茶、香飘飘、永璞
餐饮：海底捞、呷哺=呷哺呷哺、湊湊=凑凑、巴奴=巴奴火锅=巴奴毛肚火锅、怂火锅、捞王、小龙坎、蜀大侠、朱光玉、楠火锅
小肥羊、西贝=西贝莜面村=西北莜面村、太二=太二酸菜鱼、九毛九、绿茶餐厅=绿茶集团、外婆家、新白鹿、小菜园、费大厨、老乡鸡
乡村基、大米先生、真功夫、永和大王、华莱士、塔斯汀、麦当劳=McDonald's=金拱门、肯德基=KFC、必胜客=Pizza Hut
百胜=百胜中国=Yum China、汉堡王=Burger King、达美乐=达势股份=Domino's、塔可钟=塔可贝尔=Taco Bell、赛百味、德克士
萨莉亚、味千=味千拉面、吉野家、寿司郎、和府捞面=和府、遇见小面、陈香贵、马记永、张拉拉、五爷拌面、杨国福、张亮麻辣烫
喜家德、袁记云饺=袁记、熊大爷、吉祥馄饨、巴比食品=巴比馒头、木屋烧烤、很久以前烧烤、米村拌饭、农耕记、南城香、田老师
兰湘子、辣可可、蛙来哒、八合里、九锅一堂、王婆大虾、文和友、俏江南、小南国、全聚德、同庆楼、广州酒家、鲍师傅、泸溪河
墨茉=墨茉点心局、虎头局、好利来、原麦山丘、幸福西饼、面包新语=BreadTalk、85度C、巴黎贝甜、诺心、Chipotle、Shake Shack
蜀海=蜀海供应链、特海国际、颐海国际=颐海、锅圈=锅圈食汇、正新鸡排=正新、绝味=绝味鸭脖=绝味食品、周黑鸭、煌上煌
紫燕百味鸡=紫燕食品、曹氏鸭脖、王小卤、新荣记、喜姐炸串
零食、食品：良品铺子、三只松鼠、来伊份、百草味、盐津铺子、卫龙=卫龙美味、洽洽=洽洽食品、劲仔=劲仔食品、有友食品
甘源食品=甘源、麻辣王子、好想来=万辰集团=万辰生物=万辰、鸣鸣很忙=零食很忙、赵一鸣=赵一鸣零食、桃李面包、达利食品=达利园
盼盼=盼盼食品、旺旺、徐福记、今麦郎、康师傅、统一企业=统一中国=统一饮料=统一方便面、白象=白象方便面=白象食品、莫小仙、自嗨锅、空刻、拉面说
阿宽=阿宽食品、双汇=双汇发展、金锣、雨润、金龙鱼=益海嘉里、鲁花、福临门、中粮=中粮集团、海天=海天味业、李锦记
千禾=千禾味业、中炬高新=厨邦、恒顺醋业、涪陵榨菜=乌江榨菜、老干妈、吉香居、饭扫光、川娃子、天味食品、安井=安井食品
三全食品=三全、思念食品、湾仔码头、千味央厨、安琪酵母、妙可蓝多、百吉福、喜诗糖果=喜诗=See's、箭牌=Wrigley、玛氏
亿滋=亿滋国际=Mondelez、奥利奥=Oreo、费列罗=Ferrero、哈根达斯=Häagen-Dazs、钟薛高、卡夫亨氏=卡夫=亨氏=Kraft Heinz
联合利华=Unilever、不二家、五芳斋、金沙河、十月稻田、好欢螺、螺霸王、卤味觉醒、单身粮、新希望=新希望六和
温氏=温氏股份、正邦=正邦科技、双童
乳品：蒙牛=蒙牛乳业、光明乳业、君乐宝、飞鹤=中国飞鹤、新乳业、三元股份=三元食品、认养一头牛、简爱酸奶=朴诚乳业
卡士酸奶、乐纯、特仑苏、安慕希、金典、贝因美、合生元、澳优、惠氏、美赞臣、爱他美、雅培=Abbott、达能=Danone、三鹿
饮料、水：元气森林、娃哈哈=哇哈哈、怡宝=华润饮料=华润怡宝、百岁山=景田、王老吉、加多宝、和其正、东鹏=东鹏特饮=东鹏饮料
红牛=Red Bull、乐虎、怪物饮料=怪兽饮料=魔爪=Monster Beverage、百事=百事可乐=PepsiCo=Pepsi、脉动、三得利=Suntory
果子熟了、椰树、IF椰子水、六个核桃=养元饮品、承德露露=露露杏仁露、汇源=汇源果汁、李子园、恒大冰泉、依云=Evian
巴黎水=Perrier、补水啦、冰峰、北冰洋、味全
酒：洋河=洋河股份=洋河大曲、郎酒=青花郎、习酒、国台酒=国台酒业、珍酒=珍酒李渡、剑南春、舍得酒业=舍得酒=沱牌、水井坊
酒鬼酒、今世缘、古井贡酒=古井=古井贡、口子窖、迎驾贡酒、金种子、金徽酒、西凤=西凤酒、董酒、老白干、牛栏山=顺鑫农业
红星二锅头、江小白、梅见、会稽山、古越龙山、国窖=国窖1573、青岛啤酒=青啤、华润啤酒=雪花啤酒、燕京啤酒、重庆啤酒
珠江啤酒、乌苏=乌苏啤酒、泰山原浆、百威=百威亚太=百威英博=Budweiser、喜力=Heineken、嘉士伯=Carlsberg、张裕
帝亚吉欧=Diageo、保乐力加=Pernod Ricard、人头马=Rémy Martin、轩尼诗=Hennessy、锐澳=百润股份、光良、酒小二、歪马送酒
超市、商店：山姆=山姆会员店=Sam's Club=Sam's、盒马=盒马鲜生=盒马NB=超盒算、胖东来、永辉=永辉超市、大润发=高鑫零售
家乐福=Carrefour、物美、麦德龙、奥乐齐=ALDI=阿尔迪、Lidl=历德、乔氏超市=Trader Joe's、全食超市=全食=Whole Foods
克罗格=Kroger、塔吉特=Target、凯马特=Kmart、西尔斯=Sears、7-Eleven=7-11=711、罗森=Lawson、美宜佳=美宜家、便利蜂
全家便利店=FamilyMart、伊藤洋华堂、永旺=AEON、唐吉诃德、钱大妈、百果园、叮咚买菜=叮咚、朴朴=朴朴超市、每日优鲜
小象超市、小象生鲜、七鲜=七鲜超市、快乐猴、多多买菜、淘菜菜、兴盛优选、十荟团、多点Dmall=多点数智、华润万家、步步高、大悦城
万象城=华润万象生活、万达=万达集团=万达商管、太古里、太古汇、太古地产、银泰=银泰百货=银泰商业、王府井集团
百联=百联集团、SKP、苏宁=苏宁易购、国美=国美电器、百思买=Best Buy、家得宝=Home Depot、劳氏=Lowe's、宜家=IKEA
名创优品=名创=MINISO、TOP TOY=TOPTOY、无印良品=MUJI、迪卡侬=Decathlon、屈臣氏、丝芙兰=Sephora、孩子王、爱婴室、大参林
益丰药房=益丰、老百姓大药房、一心堂、叮当快药=叮当健康、比优特、派特鲜生、Dollar General、Dollar Tree、TJX
梅西百货=Macy's、诺德斯特龙=Nordstrom、Barnes & Noble=巴诺书店、Bed Bath & Beyond、Wayfair、红旗连锁
三福=三福时尚=三福百货
电商、本地生活：淘宝=淘天=淘天集团、天猫=Tmall、1688、闲鱼、淘特、速卖通=AliExpress、Lazada=来赞达、Shopee=虾皮
SHEIN=希音、Shopify、eBay、Etsy、Flipkart、Coupang=酷澎、MercadoLibre=美客多=Mercado Libre、Tokopedia、敦煌网、唯品会
得物、小红书=RedNote、蘑菇街、美丽说、当当=当当网、聚美优品、趣头条、考拉海购、京喜、群接龙、快团团、新拼姆、寺库
一淘网、转转、爱回收=万物新生、识货App、有赞、微盟=微盟集团、饿了么=淘宝闪购、大众点评、拼好饭、抖省省、闪送
达达=达达集团、蜂鸟配送=蜂鸟即配、货拉拉=Lalamove、快狗打车、满帮=满帮集团、58同城、安居客、链家、自如、我爱我家、德佑
贝好家、好好住、Instacart、DoorDash、Deliveroo、iFood、Keeta、Uber Eats、Zillow、Opendoor、Craigslist、Grubhub
乐天=Rakuten、多抓鱼、红布林、橙心优选=橙心、美菜=美菜网、贝贝网、百姓网、赛维时代
出行、旅游：滴滴=滴滴出行=滴滴打车=DiDi、花小猪、高德=高德地图、哈啰=哈啰出行=哈罗单车=哈罗、青桔、曹操出行、T3出行
如祺出行、享道出行、嘀嗒=嘀嗒出行、神州租车、一嗨租车、Uber=优步、Lyft、Grab、Gojek、萝卜快跑、小马智行=Pony.ai
文远知行=WeRide、Waymo、Cruise、同程=同程旅行=同程艺龙、去哪儿网=Qunar、途牛、飞猪、马蜂窝、途家、Klook=客路
Airbnb=爱彼迎、Booking.com=Booking=Booking Holdings=缤客、Expedia、OYO、华住=华住集团、汉庭、全季、亚朵=亚朵集团
首旅如家=首旅酒店=首旅=如家酒店、如家、锦江酒店=锦江、万豪=Marriott、希尔顿=Hilton、洲际酒店=IHG、凯悦=Hyatt、雅高=Accor
香格里拉、阿那亚、宋城演艺=宋城、中国国航、南方航空、东方航空=中国东航、海南航空=海航集团、春秋航空、吉祥航空
国泰航空、美联航=United Airlines、西南航空=Southwest Airlines、上海机场、首汽约车、神州优车、运满满、货车帮
达美航空=达美=Delta Air Lines、阿联酋航空、尚客优
快递、物流：中通=中通快递、圆通=圆通速递、申通=申通快递、韵达=韵达股份、极兔=极兔速递、百世=百世快递
德邦=德邦快递=德邦股份、菜鸟=菜鸟网络、壹米滴答、安能物流、跨越速运、UPS、FedEx=联邦快递、DHL、马士基=Maersk、中远海控
USPS、丰巢、UU跑腿、九识=九识智能、新石器无人车、丰网
互联网、内容：抖音=Douyin、TikTok、今日头条、西瓜视频、番茄小说、红果=红果短剧、剪映=CapCut、豆包、即梦、飞书=Lark
火山引擎、微博=新浪微博=Weibo、知乎、豆瓣、虎扑、陌陌=挚文集团、探探、Soul、虎牙、斗鱼、爱奇艺、优酷、芒果TV=芒果超媒
喜马拉雅、荔枝FM、小宇宙、QQ音乐、酷狗、阅文集团=阅文、七猫=七猫小说、掌阅、搜狐、新浪、奇虎360=三六零、猎豹移动、迅雷
欢聚时代=欢聚集团=YY、美图=美图公司、美图秀秀、美篇、糖豆、WPS=金山办公、金山云、石墨文档、印象笔记=Evernote、企查查
天眼查、作业帮、猿辅导=猿力教育、好未来=学而思、新东方=新东方教育、东方甄选、与辉同行、高途=跟谁学、VIPKID、51Talk
掌门教育、中公教育、华图=华图教育、粉笔科技=粉笔公考、量子之歌、混沌大学、樊登读书=樊登、十点读书、BOSS直聘、智联招聘
猎聘、前程无忧、领英=LinkedIn、脉脉、乐视、米未、光线传媒、横店影视、万达电影、博纳影业、无忧传媒、谦寻
三只羊=疯狂小杨哥、遥望科技、交个朋友、如涵控股=如涵、蓝色光标、新潮传媒、小鹅通、华与华、起点中文网、唱吧、影视飓风
美腕、拉勾=拉勾网、火花思维、编程猫
国外互联网、媒体：YouTube、Instagram、WhatsApp、Snapchat=Snap、Twitter=推特、Reddit、Pinterest、LINE、Kakao、Naver
Telegram、Signal、Discord、Tumblr、Tinder=Match Group、Skype、Zoom、Clubhouse、Foursquare、Yelp、Substack、BuzzFeed
Vox Media、Axios、The Athletic、纽约时报=New York Times、华盛顿邮报=Washington Post、华尔街日报=Wall Street Journal
经济学人=The Economist、彭博=Bloomberg、财新、雅虎=Yahoo、AOL、Spotify、SoundCloud、Pandora、Tidal、Roku、Hulu
HBO=HBO Max、ESPN、派拉蒙=Paramount、维亚康姆=Viacom、华纳=华纳兄弟=时代华纳=Time Warner=Warner Bros=WarnerMedia
康卡斯特=Comcast、福克斯=21st Century Fox、皮克斯=Pixar、米高梅=MGM、Peloton、GoPro、WeWork、Quibi、Dropbox
Automattic=WordPress、Mozilla=Firefox、DuckDuckGo、GeoCities、Napster、黑莓=BlackBerry、Theranos、Netscape=网景、AT&T
Verizon、T-Mobile、Sprint、DirecTV、Dish Network、Charter Communications、Sling TV、Twitch、Patreon、Vimeo、Periscope
Tubi、德国电信=Deutsche Telekom、康泰纳仕=Condé Nast
AI：OpenAI=ChatGPT、Anthropic=Claude、Gemini、xAI=Grok、Midjourney、Perplexity、Mistral、Cohere、Hugging Face
Scale AI、Cursor、Windsurf、Replit、GitHub Copilot、Character.AI、DeepSeek=深度求索、Kimi=月之暗面、智谱=智谱AI
MiniMax、阶跃星辰=阶跃、百川智能、零一万物、千问=通义千问=通义=Qwen、混元、文心一言=文心大模型、可灵=Kling、Sora
Seedance、Manus、昆仑万维、商汤=商汤科技=SenseTime、旷视=旷视科技、依图、云从科技、第四范式、面壁智能、无问芯穹
硅基流动、生数科技、爱诗科技=爱诗=PixVerse、西湖心辰、猫箱、幻方=幻方量化、宇树=宇树科技=Unitree、智元=智元机器人=AgiBot
银河通用、星海图、逐际动力、星动纪元、众擎=众擎机器人、千寻智能、自变量机器人、它石智航、优必选=UBTECH
傅利叶=傅利叶智能、云深处、波士顿动力=Boston Dynamics、Figure AI、Anduril、Palantir、CoreWeave、Cerebras、Groq
亚马逊云=亚马逊云科技=AWS=Amazon Web Services、微软云=Azure、谷歌云=Google Cloud=GCP、阿里云=Alibaba Cloud
腾讯云=Tencent Cloud、华为云=Huawei Cloud、百度智能云=百度云、Databricks、Snowflake、Stability AI、Runway、Pika
HeyGen、ElevenLabs、Suno、Lovable、Inflection AI
Adept AI、SambaNova、光年之外、极壳=极壳科技
芯片、电子：华为=Huawei、海思=华为海思、昇腾、中兴=中兴通讯=ZTE、三星=三星电子=Samsung、SK海力士=海力士=SK hynix=Hynix
美光=美光科技=Micron、铠侠=Kioxia、闪迪=SanDisk、西部数据=Western Digital、希捷=Seagate、长江存储
长鑫=长鑫存储=长鑫科技、联发科=MediaTek、联电=联华电子、格芯=GlobalFoundries、华虹=华虹半导体、寒武纪、壁仞=壁仞科技
摩尔线程、沐曦、燧原=燧原科技、昆仑芯、平头哥、地平线=地平线机器人、黑芝麻智能、紫光=紫光集团=紫光展锐=紫光国微
豪威=韦尔股份=豪威集团=OmniVision、中微公司、拓荆科技=拓荆、盛美上海=盛美半导体、澜起科技、江波龙、晶合集成、盛合晶微
嘉立创、爱芯元智、泛林=泛林集团=Lam Research、应用材料=Applied Materials、东京电子=Tokyo Electron、新思科技=Synopsys
Cadence、Arm=ARM=安谋、德州仪器=Texas Instruments、英飞凌=Infineon、意法半导体=STMicroelectronics、恩智浦=NXP
瑞萨=Renesas、日月光、富士康=鸿海=鸿海精密=Foxconn、工业富联、和硕、纬创、广达=广达电脑、蓝思=蓝思科技、歌尔=歌尔股份
舜宇光学=舜宇、瑞声科技、鹏鼎控股、领益智造、华勤技术=华勤、龙旗科技、闻泰科技=闻泰、中际旭创=旭创、新易盛、天孚通信
光迅科技、Lumentum、Coherent、源杰科技、剑桥科技、胜宏科技=胜宏、沪电股份、深南电路、生益科技、长飞光纤=长飞、亨通光电
中天科技、大族激光=大族数控、Supermicro=超微电脑、IBM、思科=Cisco、甲骨文=Oracle、惠普=HP=Hewlett-Packard=HPE
戴尔=Dell、联想=联想集团=Lenovo、华硕=ASUS、宏碁=Acer、佳能=Canon、尼康=Nikon、柯达=Kodak、富士胶片=Fujifilm
索尼=Sony、松下=Panasonic、东芝=Toshiba、日立=Hitachi、夏普、飞利浦=Philips、西门子=Siemens、博世=Bosch、ABB
施耐德=施耐德电气、霍尼韦尔=Honeywell、基恩士=Keyence、发那科=FANUC、通用电气=General Electric=GE、3M、诺基亚=Nokia
爱立信=Ericsson、摩托罗拉=Motorola、HTC、Oculus、PICO、Magic Leap、XREAL、Rokid、雷鸟创新=雷鸟、长电科技、通富微电
士兰微、华润微、三安光电、汇顶科技、瑞芯微、全志科技、思瑞浦、思特威、格科微、恒玄科技=恒玄、翱捷科技、龙芯中科、天数智芯
瀚博半导体、展锐、沪硅产业、江丰电子、南大光电、安集科技、芯源微、纳芯微、惠科=HKC、维信诺、TCL华星、欧菲光、东山精密
康宁=Corning、京瓷=Kyocera、村田=村田制作所=Murata、理光=Ricoh、库卡=KUKA、比特大陆
手机、家电、消费电子：OPPO、vivo、荣耀=荣耀手机、一加=一加手机=OnePlus、真我=realme、魅族=Meizu、传音=传音控股、努比亚
锤子科技=锤子手机、小天才、读书郎、大疆=大疆创新=DJI、影石=影石创新=Insta360、安克=安克创新=Anker、倍思=Baseus
绿联=绿联科技、罗马仕、漫步者、韶音、罗技=Logitech、雷蛇=Razer、海信=海信集团=Hisense、TCL=TCL科技、创维=Skyworth
长虹=四川长虹、奥克斯、小天鹅、老板电器、方太、华帝、万和电气、苏泊尔、九阳=九阳股份、小熊电器、飞科=飞科电器、倍轻松
追觅=追觅科技=Dreame、石头科技=Roborock、科沃斯=Ecovacs、添可、云鲸、徕芬、戴森=Dyson、usmile=笑容加、极米=极米科技
坚果投影、博世西门子、惠而浦=Whirlpool、三菱=三菱电机=三菱商事=Mitsubishi、拓竹=拓竹科技=Bambu Lab、创想三维=Creality
萤石网络=萤石、大华股份、宇视、新华三=H3C、Sonos、Fitbit、Nest
汽车：吉利=吉利汽车=吉利集团=Geely、极氪=Zeekr、领克、奇瑞=奇瑞汽车=Chery、长城汽车=长城汽车股份=GWM、魏牌
坦克300、长安汽车、深蓝汽车、阿维塔、上汽=上汽集团、智己=智己汽车、荣威、广汽=广汽集团、埃安=广汽埃安
一汽=一汽集团=一汽大众、东风汽车=东风集团、东风日产、岚图=岚图汽车、北汽=北汽集团、极狐=极狐汽车、江淮=江淮汽车
江铃=江铃汽车、五菱=上汽通用五菱、零跑=零跑汽车=Leapmotor、哪吒汽车、威马=威马汽车、高合=高合汽车、飞凡=飞凡汽车
合众汽车、鸿蒙智行、智界、享界、尊界、尚界、乐道=乐道汽车、萤火虫汽车、腾势、方程豹、仰望汽车、极星=Polestar
法拉第未来=Faraday Future、Rivian、Lucid、菲斯克=Fisker、丰田=Toyota、本田=Honda、日产=日产汽车=Nissan、铃木=Suzuki
马自达=Mazda、斯巴鲁=Subaru、雷克萨斯=Lexus、现代汽车=Hyundai、起亚=Kia、大众汽车=大众集团=上汽大众=Volkswagen
奥迪=Audi、宝马=BMW、奔驰=梅赛德斯=Mercedes、保时捷=Porsche、法拉利=Ferrari、兰博基尼=Lamborghini、宾利=Bentley
劳斯莱斯=Rolls-Royce、沃尔沃=Volvo、福特=福特汽车=Ford、通用汽车=General Motors=GM、别克、克莱斯勒=Chrysler=Stellantis
雷诺=Renault、捷豹路虎=捷豹=路虎、哈雷=Harley-Davidson、小牛电动、九号公司=九号电动车、雅迪、爱玛电动车、台铃
福耀=福耀玻璃、德赛西威、经纬恒润、拓普集团=拓普、均胜电子=均胜、三花智控=三花、博腾、禾赛=禾赛科技=Hesai
速腾=速腾聚创=RoboSense、图达通、Momenta、元戎启行、轻舟智航、毫末智行、图森未来=图森、卓驭、引望、Mobileye
途虎养车=途虎、瓜子二手车=车好多、优信=优信二手车、标致=Peugeot、雪铁龙=Citroën、菲亚特=Fiat、戴姆勒=Daimler
舍弗勒=Schaeffler、宝沃、集度=集度汽车=极越=极越汽车、极石=极石汽车、佑驾创新、大搜车
新能源、电力、材料：国轩高科、中创新航、欣旺达、蜂巢能源、孚能科技=孚能、远景能源=远景科技、海辰储能、宁德
特来电=特锐德、星星充电、能链=能链智电、奥动新能源=奥动、通威=通威股份、天合光能、晶科能源=晶科、晶澳=晶澳科技
协鑫=协鑫科技、大全能源、爱旭=爱旭股份、福莱特、信义光能、固德威、锦浪科技、德业股份、金风科技、明阳智能、天齐锂业
华友钴业、恩捷股份、璞泰来、德方纳米、湖南裕能、贝特瑞、天赐材料、星源材质、中国广核=中广核、中国核电、三峡能源
国投电力、华能水电、川投能源、华能国际、国电电力、华润电力、中国中车=中车、洛阳钼业=洛钼、江西铜业、赤峰黄金、山东黄金
招金矿业、西部矿业、北方稀土、中国铝业、云铝股份、神火股份、陕西煤业、兖矿能源、山煤国际、华阳股份、宝丰能源
万华化学、恒力石化、荣盛石化、桐昆股份、卫星化学、龙佰集团、云天化、盐湖股份、东方雨虹、三棵树、立邦、多乐士
海螺水泥=海螺集团、西部水泥、埃克森美孚=ExxonMobil=Exxon、雪佛龙=Chevron、壳牌、西方石油=OXY=Occidental
沙特阿美=Aramco、三一重工=三一集团、徐工=徐工机械、中联重科、潍柴=潍柴动力、恒立液压、汇川技术=汇川、埃斯顿、绿的谐波
先导智能、双环传动、五洲新春、柯力传感、中控技术、上海电气、东方电气、卡特彼勒=Caterpillar、波音=Boeing、空客=Airbus、中国船舶
SpaceX、星链=Starlink、蓝色起源=Blue Origin、洛克希德=Lockheed Martin、蓝箭航天、AST SpaceMobile、阿特斯、TCL中环
捷佳伟创、迈为股份、容百科技、宝钢=宝钢股份=宝武=中国宝武
医药、医疗：诺和诺德=Novo Nordisk、辉瑞=Pfizer、默沙东=Merck、强生=Johnson & Johnson、罗氏=Roche、诺华=Novartis
拜耳=Bayer、赛诺菲=Sanofi、阿斯利康=AstraZeneca、艾伯维=AbbVie、安进=Amgen、吉利德=Gilead、再生元=Regeneron
葛兰素史克=葛兰素=GSK、Moderna、BioNTech、直觉外科=Intuitive Surgical、美敦力=Medtronic、波士顿科学=Boston Scientific
因美纳=Illumina、百济神州=百济=BeiGene、君实生物、复宏汉霖、荣昌生物、诺诚健华、再鼎医药、和黄医药、传奇生物
石药集团=石药、中国生物制药=正大天晴、翰森制药=翰森、三生制药、康龙化成、凯莱英、昭衍新药、泰格医药、长春高新
通化东宝、甘李药业、智飞生物、万泰生物、康希诺、科兴=科兴生物、沃森生物、华大基因、金域医学、迪安诊断、华测检测
联影=联影医疗、微创医疗、乐普医疗、鱼跃医疗、怡和嘉业、美亚光电、爱博医疗、欧普康视、兴齐眼药、昊海生科、爱美客
华熙生物、巨子生物=可复美、贝泰妮=薇诺娜、敷尔佳、普瑞眼科、华厦眼科、通策医疗、美年健康=美年、爱康国宾
国药=国药集团=国药控股、华东医药、华润三九、云南白药、片仔癀、同仁堂、东阿阿胶、江中药业、济川药业、以岭药业=以岭、步长制药
天士力、太极集团、白云山医药=广药集团、康泰生物、科伦药业、复星医药=复星=复星国际、三诺生物、百利天恒
稳健医疗=全棉时代、我武生物、普利制药、新氧、更美App、平安好医生=平安健康、春雨医生、丁香园、微医
美妆、个护：珀莱雅、花西子、完美日记=逸仙电商=逸仙、毛戈平、橘朵、酵色、韩束=上美股份、自然堂、百雀羚、丸美=丸美股份
上海家化、林清轩、润百颜、夸迪、欧莱雅=L'Oréal=L'Oreal、雅诗兰黛=Estée Lauder=Estee Lauder、兰蔻=Lancôme=Lancome
资生堂=Shiseido、修丽可=SkinCeuticals、理肤泉、科颜氏=Kiehl's、赫莲娜、海蓝之谜=La Mer、祖玛珑、欧舒丹、观夏、闻献
宝洁=P&G=Procter & Gamble、高露洁=Colgate、护舒宝、维达、中顺洁柔=洁柔、恒安=恒安国际=恒安集团、百亚股份、蓝月亮、立白
纳爱斯、冷酸灵、参半、达尔肤、Babycare、贝亲、谭木匠、心相印
服装、奢侈品：LVMH、路易威登=Louis Vuitton=LV、爱马仕=Hermès=Hermes、香奈儿=Chanel、古驰=Gucci、开云集团=开云=Kering
迪奥=Dior、普拉达=Prada、博柏利=巴宝莉=Burberry、宝格丽=Bulgari、卡地亚=Cartier=历峰=历峰集团=Richemont
蒂芙尼=Tiffany、劳力士=Rolex、欧米茄、斯沃琪=Swatch、Moncler=盟可睐、加拿大鹅=Canada Goose、蔻驰、优衣库=UNIQLO=迅销
ZARA=Inditex、H&M、Gap=GAP、江南布衣、太平鸟、海澜之家、七匹狼、九牧王、比音勒芬、森马=森马服饰、波司登、鸭鸭、雅鹿
蕉内、蕉下、Ubras、阿迪达斯=阿迪=Adidas、彪马=Puma、锐步=Reebok、安德玛=Under Armour、lululemon=露露乐蒙
昂跑=On Running、HOKA、亚瑟士=ASICS、索康尼=Saucony、新百伦=New Balance、斯凯奇=Skechers、Crocs=卡骆驰、匡威=Converse
FILA=斐乐、特步、361度、匹克、鸿星尔克、滔搏=滔博、始祖鸟=Arc'teryx、亚玛芬=亚玛芬体育=Amer Sports、萨洛蒙=Salomon
迪桑特=Descente、可隆=Kolon、凯乐石、伯希和、探路者、Patagonia=巴塔哥尼亚、The North Face、Vans、百丽=百丽时尚
老铺黄金=老铺、周大福、周生生、周大生、老凤祥、六福珠宝、潮宏基、曼卡龙、梦金园、迪阿股份、YKK
梵克雅宝=Van Cleef & Arpels、杜嘉班纳=Dolce & Gabbana、绫致=绫致时装
家居、日用：欧派家居=欧派、索菲亚家居、尚品宅配、顾家家居、敏华控股=芝华士、慕思、喜临门家居、林氏家居=林氏木业
源氏木语、居然之家、红星美凯龙、九牧卫浴、公牛=公牛集团、晨光文具=晨光股份、得力集团=得力文具、致欧科技=致欧=致欧家居
乐歌、酷家乐=群核科技、泰普尔、特百惠=Tupperware、膳魔师、双立人、铜师傅、卡罗特、悦刻=雾芯科技
玩具、游戏、文娱：乐高=LEGO、万代=万代南梦宫=Bandai、孩之宝=Hasbro、美泰=Mattel、芭比=Barbie、三丽鸥=Sanrio
宝可梦=Pokémon=Pokemon、Jellycat、52TOYS、布鲁可、卡游、奥飞娱乐=奥飞、奇梦岛、阜博集团=阜博、米哈游=miHoYo
莉莉丝=Lilith、叠纸=叠纸游戏、鹰角=鹰角网络、点点互动=世纪华通、三七互娱、完美世界、巨人网络、恺英网络、吉比特
心动公司=心动网络、TapTap、盛大网络=盛大游戏=盛大文学、IGG、任天堂=Nintendo、Switch=Nintendo Switch
动视暴雪=Activision、暴雪=Blizzard、EA=Electronic Arts、育碧=Ubisoft、Take-Two、Roblox、Epic Games=Epic、Unity
Steam=Valve、Xbox、PlayStation、Zynga、King Digital、Niantic、Nexon、世嘉=Sega、科乐美=Konami、王者荣耀、和平精英
原神、黑神话=黑神话悟空、三角洲行动、梦幻西游、永劫无间、无畏契约=Valorant、洛克王国、我的世界=Minecraft
英雄联盟=League of Legends、Riot Games、环球音乐=Universal Music、华谊兄弟=华谊、游族网络=游族
金融：高盛=Goldman Sachs、摩根士丹利=大摩=Morgan Stanley、花旗=花旗银行=Citigroup=Citi、美国银行=Bank of America
富国银行=Wells Fargo、汇丰=HSBC、渣打=渣打银行=Standard Chartered、友邦=友邦保险=AIA、保诚=Prudential
贝莱德=BlackRock、先锋领航=Vanguard、桥水=桥水基金=Bridgewater、黑石=黑石集团=Blackstone、KKR、凯雷=Carlyle
红杉=红杉资本=红杉中国=Sequoia、高瓴=高瓴资本、软银=SoftBank、a16z=Andreessen Horowitz、Y Combinator
老虎环球=Tiger Global、今日资本、金沙江创投、经纬创投=经纬中国、源码资本、IDG资本、柏基=Baillie Gifford、景林=景林资产
易方达、汇添富、东方港湾、东方红资产、嘉信理财=嘉信=Charles Schwab、盈透=盈透证券=Interactive Brokers、Robinhood
富途=富途控股=富途证券=Futu、老虎证券、长桥证券=长桥、指南针股份、中金=中金公司、华泰证券、中信建投
国泰君安=国泰海通、中信银行、交通银行、建设银行、邮储银行=邮储、民生银行、浦发银行、光大银行、宁波银行、南京银行、江苏银行
杭州银行、成都银行、微众银行、网商银行、中银香港、恒生银行、中国人寿、中国太保、中国人保=人保财险、新华保险
泰康=泰康保险=泰康人寿、众安=众安在线=众安保险、慧择、水滴公司=水滴筹、陆金所=陆控、奇富科技=奇富=360数科、乐信
拍拍贷=信也科技、宜人贷、度小满、支付宝=Alipay、蚂蚁=蚂蚁集团=蚂蚁金服、PayPal=贝宝、Stripe、Square、Visa
万事达=万事达卡=Mastercard、美国运通=American Express=Amex、银联、拉卡拉、轻松筹、Affirm、Klarna、Afterpay、Adyen
SoFi、Nubank、LendingClub=Lending Club、Coinbase、币安=Binance、FTX、Circle、Plaid、GEICO=盖可
前进保险=Progressive Insurance、FICO、穆迪=Moody's、标普全球=S&P Global、长期资本管理=LTCM、瑞银=瑞银集团=UBS
瑞士信贷=瑞信=Credit Suisse、巴克莱=Barclays
地产：万科=万科地产、碧桂园、恒大=恒大集团、融创=融创中国、保利发展=保利地产=保利、龙湖=龙湖集团、绿城=绿城中国
华润置地、中海地产、金地集团、招商蛇口、新城控股、旭辉=旭辉集团、世茂=世茂集团、滨江集团、顺驰、龙湖天街
新鸿基=新鸿基地产、恒隆=恒隆地产=恒隆广场、恒基地产=恒基兆业、长实集团=长江实业、领展=领展房产基金、复星旅文、豫园股份
蛋壳公寓=蛋壳
企业服务、软件：Slack、Salesforce=赛富时、SAP、Adobe、ServiceNow、Workday、Atlassian、Notion、Figma、Canva、Asana
Airtable、Twilio、Zendesk、HubSpot、DocuSign、Box、Cloudflare、CrowdStrike、Datadog、MongoDB、VMware、Red Hat、GitHub
GitLab、Docker、Vercel、AppLovin、The Trade Desk、Criteo、钉钉、用友=用友网络、金蝶、深信服、奇安信、明源云、北森
声网、汇量科技=Mobvista、优刻得、四维图新、瓴羊、Accenture=埃森哲、麦肯锡=McKinsey、艾瑞咨询、QuestMobile
企业集团、其他：丹纳赫=Danaher、均瑶、中信集团、招商局、华润集团=华润、复星集团、德隆、三株=三株口服液
虎鲸文娱=阿里影业、中文在线、新华文轩、科赫集团=科赫=Koch Industries、正大集团=卜蜂、丝宝集团、美国铝业=Alcoa
雷神公司=Raytheon、铂爵旅拍、海马体、乐摩吧、怪兽充电、街电、小电科技、来电科技、友宝、优剪、日食记、李子柒、礼物说
"""

# 前面、后面是方括号里的字的，不是这家：「觉得物流」「承保利润」「表达能力」。要写词的用「|」隔开：「工银瑞信」。
MIXED = """
[觉使获取懂值记难显变舍赢求]得物、[稳满响顺停妥叮亚便直应]当当[然]、中通[过常胀信讯知道用缩俗话宵往向]
[不相协认共]同程[度]、[表伟雷传到抵转高发瑞触]达能[力源够否]、[承确担核中]保利[率润益协]、[者]荣耀、[吴]永辉、[时]尚界
[李]迅雷[不]、雷诺[兹烟数]、[兹]别克[斯]、[真修纠改校]正新[增]、[经]纬创、[拦]路虎、[特]卡夫[卡]、[小黑玉]米未[来]
[邓]德隆、[巨]大摩[擦托]、[拼]凑凑[合热]、[极亿]飞科[技学]、[梅]森马、[中]华帝[国]、[力]欧派[对]、[林]匹克[球威]
[不打公拨劈展]开云、[赛]博世、[坦]尼康、罗森[布伯塔斯海菲沃]、铃木[敏禅大俊一]、高德[纳森曼]、奥迪[尼]、戴尔[·]
[位截地]图森[破]、百事[通哀俱]、[廉植购宠食人动]物美[价]、[中美全外各韩法英德宁]国美[元国团术好联]、花旗[舰参]
联想[到起]、[日均今当每]日产[量能值出业]、[放轻宽马]松下[来]、[日]本田、[新蓝]思科、[精完优]美光[滑线]、[航太架时]空客
[金]融创[新业]、[上口宣流]传音、[入]夏普[比率值]、[挡火]箭牌、[带率]领英[伟特]、[互关串并苏]联电[脑子视商影力池动话机]
[忧誉坏疑褒贬怒负过]参半、黑石[榴头]、[前下出上入]海思、[完安]全季[度节]、[分共]享界、[拒]绝味[道]、[贯]长虹
[证图此出本家文盟读全]书亦、[打团兜圈流运好周反扭]转转[化变会正移向让折悠发账身机]、[中美跨外全各德]国药[准]
[付来用放洒换张各控缩刃]自如[何地]、起亚[马洲太]、[最更康较]佳能[力效源]、[秋世孙千百数]万代[理价码]、锦江[区]
[提最更较]高合[规作同法理格成计金并]、[上前中入出南渤]海信[息用号]、[学练自实复]习酒[店后]、[回恢修重反]复星[期星]
[芳秋]百世[纪]、[哥办]公牛[队]、[迅加快高急]速腾[讯飞空出挪]、[明卫行零]星链[路接]、双汇[率集]
[日利收效权鼎]益丰[富厚收]、[立随]即梦[想境幻]、紫光[阁灯线]、豪威[尔士]、[大金]桥水[电]
[大公观民群听受]众安[全排心装徽]、[纳]德邦[证国]、[合严规价资性]格芯[片]、[即今次当生往节]日立[法秋场]
[增成延特见生]长飞[轮速快]、[多三思运纤]维达[尔到]、和硕[士博大]、[互关]联影[响视像]、[利使费家适]用友[好]
可隆[重]、[推增深]广达[到]、[下试钻勘]探探[针路底风索讨]、诺华[为]、[清中]华硕[士博]、[广]泛林
[优典莱美高]雅高[级]、[打绿点卡银]卡游[戏]、[地对买卖南双官后前东西北一我三]方太[多平阳空]、[普交南]通威[胁力]
[轻]盈透、[建成独国确设]立白[名]、[香]蕉内、[智不功只产才]能链[接条路上]、[风口酒美一香]味全[面球部新]、[折]叠纸
[在长前富]途牛、优信[号息用任]、汇源[头]、[确担承]保诚[实]、[娱音快欢]乐信[息号用]、科兴[趣起]、晶科[技]
[批查参审订]阅文[章件档本字献]、[音娱快]乐视、[音快娱]乐歌[词曲手唱]、[津]乐道、[音娱可快欢]乐高[管]
[英安不大]吉利[斯亚德服数]、[造]福耀、[北]极星、[美更]好未来、阶跃[式性]、[增加最变]强生、[永]恒大、红果[子]
安克[雷拉]、[手]中兴、[以加用向]上汽、[任]一汽、[推]广汽、步步高[升]、[上板]钉钉[子]、[林]三星[堆级]、[点]滴滴[答]
山姆[·]、[其手]中金[融额属钱牌价]、[其]中粮、[其]中车、[红土]豆包、[应业全值]链家、[情]脉脉、[周]三全、八马[力]
[南北]宋城、[精]美图[片]、新氧[化]、可灵[活]、[统唯第之周万]一加[一仑盟成上工入息价大快强热]
[公平长西保治币]安进[行步入一]、[升]华为、红杉[树]、[中万]华住、[购外]汇丰[富厚]、[上出下入]海天[瑞空生然国一盛下]
江淮[河地流]、[没只所还国]有赞[助同赏美扬许]、[晶椭]圆通[滑]、[便适美商]宜家[宜]、[比例诸]如家[电居具庭用长里中人务族]
[内]蒙牛、[战]百胜、[理]财新[规]、[一万几]名创[业始作造]、[捅]马蜂窝、[命人经]脉动、倍思[维考]、糖豆[人]
[台伟]达达[主尼到成]、[淳质纯简]朴朴[实素]、老铺[子]、洽洽[相是只]、[普精]通义[务乌]、[发扩拓]展锐[减利]
[管治处打料受]理光[刻伏学线源]、[普优实]惠科[技学]、[安健]康宁[静]、[快音欢娱]乐天[派知真堂性然]、[第前十]三福[特建州利音]
[密稠收征采召筹云汇聚专]集度、[顺]丰网[点络]、[导引招]致欧[洲盟元美]、[精完优唯华中]美菜[品单肴式系刀色]、[精完优]美腕[表带]
[小显轻细]微医[院疗学药保]、[农乡新渔]村田[地间野园头]、[得长很真更]标致、[歌起来们]唱吧、[仓车水]库卡[车片]
[威|百|工银]瑞信[托]、[家|江苏]统一企业、[皇|能]统一中国[以]、[鸡鸭]蛋壳、[积]极越
[到抵触直可传]达美[乐国元金食团]、[三安完健]全食[品物材谱]、[中欧]美年[达度轻终底会报]、[旅]游族、[热喜]爱诗[歌词集]
[孙]逸仙、哈罗[德公]、以岭[南]
"""

# 小写的是平常的词：box、target、visa（签证）。一段话里大小写一字不差才算写到。
CASED = frozenset("""
Affirm ARM Arm Booking Box Cadence Canon Circle Clubhouse Cohere Coherent Converse Cruise Cursor Discord EA Epic Fiat
Ford GAP Gap GE GM Grab Grok HP Lark LINE Lovable Lucid MANNER Manner Micron Nest Notion Oracle Paramount Plaid Runway
Signal Slack Snap Soul Sprint Square Steam Stripe Switch Target Telegram Tidal Unity UPS Valve Vanguard Vans Visa
Workday Zoom
""".split())

# 一家公司的云，作者和公司自己多半拆成两截说：前面写着腾讯，后面说「云服务」「金融与云」。写全「腾讯云」的有
# 176 段，这么说的有 277 段。
CLOUD_OF = {
    "阿里云": "阿里|Alibaba", "腾讯云": "腾讯|Tencent", "华为云": "华为|Huawei", "百度云": "百度|Baidu",
    "微软云": "微软|Microsoft", "谷歌云": "谷歌|Google|Alphabet", "亚马逊云": "亚马逊|Amazon",
}
CLOUD = (
    "云业务", "云服务", "云计算", "云智能", "云厂商", "云巨头", "云基础设施", "云收入", "云营收", "云部门",
    "公有云", "公共云", "金融与云", "金融和云",
    "cloud business", "cloud computing", "cloud services", "cloud revenue", "public cloud",
)
# 「阿里云业务」说的是阿里的，不算说到腾讯的。
_NOT_NAMED = "".join(f"(?<!{name}(?=云))" for name in "阿里 腾讯 华为 百度 微软 谷歌 马逊".split())
_CLOUD = re.compile(f"{_NOT_NAMED}(?:{'|'.join(CLOUD)})", re.I)

LINES = [
    item.split("=") for line in LISTED.strip().split("\n") for item in re.sub(r"^[^：]+：", "", line).split("、")]
_CALLED = {name: names for names in LINES for name in names}
_HEADS: dict[str, list[str]] = {}  # 头两个字 → 这么开头的名字，长的在前
for _name in sorted(_CALLED, key=len, reverse=True):
    _HEADS.setdefault(_name[:2].lower(), []).append(_name)
_BESIDE = {
    name: (before, after)
    for before, name, after in re.findall(r"(?:\[([^\]]+)\])?([^\[\]、\n]+)(?:\[([^\]]+)\])?", MIXED)
}
_EDGE = re.compile(r"(?<=[\u3400-\u9fff])(?=[A-Za-z0-9])|(?<=[A-Za-z0-9])(?=[\u3400-\u9fff])")
# 落款不算写到它：「资料来源：QuestMobile」「题图来源：大疆」。
_NOT_A_CREDIT = "".join(f"(?<!来源{colon}{space})" for colon in "：:" for space in ("", " "))
# 问话里挨着别的英文词的：「close the gap」「product line」。
_IN_ENGLISH = re.compile(r"[A-Za-z]\s?$"), re.compile(r"\s?[A-Za-z]")


@lru_cache(maxsize=4096)
def _pattern(name: str) -> re.Pattern:
    """英文的按词找，中英文之间空不空格都算（「BOSS 直聘」），弯的撇号也算（「Sam’s Club」）。"""
    before, after = _BESIDE.get(name, ("", ""))
    pattern = " ?".join(re.escape(part) for part in _EDGE.split(name)).replace("'", "['’]")
    before = _none_of("?<!", before) or (r"(?<![A-Za-z0-9])" if name[0].isascii() else "")
    after = _none_of("?!", after) or (r"(?![A-Za-z0-9])" if name[-1].isascii() else "")
    return re.compile(_NOT_A_CREDIT + before + pattern + after, 0 if name in CASED else re.IGNORECASE)


def _none_of(look: str, beside: str) -> str:
    """MIXED 方括号里的，写成正则里的「旁边没有这些」：一个个字，或者用「|」隔开的几个词。"""
    if "|" in beside:
        return "".join(f"({look}{re.escape(word)})" for word in beside.split("|"))
    return f"({look}[{beside}])" if beside else ""


def named(text: str) -> list[tuple[int, int, list[str]]]:
    """text 里写到的公司和牌子：从哪到哪，几种叫法，读者写的那种在最前。"""
    found, at = [], 0
    while at < len(text) - 1:
        for name in _HEADS.get(text[at:at + 2].lower(), ()):
            end = _whole(text, at, name)
            if end:
                names = _CALLED[name]
                rest = [n for n in names if n != name and not any(o != n and o in n for o in names)]
                found.append((at, end, [name, *rest]))
                at = end
                break
        else:
            at += 1
    return found


def _whole(text: str, at: int, name: str) -> int:
    """text 从 at 起写的是不是 name，是就给出写到哪儿。"""
    match = _pattern(name).match(text, at)
    if match or name not in CASED:
        return match.end() if match else 0
    # 问话里大小写常常随手打：「slack 为什么打不过 teams」。
    end = at + len(name)
    loose = text[at:end].lower() == name.lower() and not re.match("[A-Za-z0-9]", text[end:])
    left, right = _IN_ENGLISH
    return end if loose and not left.search(text[:at]) and not right.match(text[end:]) else 0


def cloud(names: Collection[str]) -> Callable[[str, str], list[str]] | None:
    """names 是一家公司的云的，给一个函数：标题或者这一段写着这家公司，这一段又说到云，给出是怎么说的。

    不是云的是 None。
    """
    owner = next((CLOUD_OF[one] for name in names for one in _CALLED.get(name, ()) if one in CLOUD_OF), None)
    if owner is None:
        return None
    whose = re.compile(owner, re.I)

    def said(title: str, text: str) -> list[str]:
        found = list(dict.fromkeys(match.lower() for match in _CLOUD.findall(text)))
        return found if found and (whose.search(title) or whose.search(text)) else []

    return said


def counter(name: str) -> Callable[[str, str], int]:
    """数一段话里写了 name 几次，给它原文和转成小写的原文。"""
    pattern = _pattern(name)
    # 一次搜索要数几千段，十段里九段没有：先看头几个字在不在，快二十倍。
    head = re.split("['’]", _EDGE.split(name)[0])[0].lower()
    return lambda text, lowered: len(pattern.findall(text)) if head in lowered else 0
