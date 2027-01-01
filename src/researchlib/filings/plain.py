"""大白话换成财报里的叫法。

读者问「赚了多少钱」「欠了多少债」「开了多少家店」「汽车卖了多少辆」，财报写的是净利润、有息负债、门店数量、交付量，没有一段
写着「赚了」。在财报里找之前先换过来（retrieval._filings_ahead），作者的文章照读者的原话找。
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping, Sequence

from researchlib.filings import metric
from researchlib.filings.accounts import TOTALS
from researchlib.filings.topic import HOW_MANY, VOLUME, Groups, mentions

_MANY = "(?:多少|几)"
_PACKED = "(?:[瓶双杯吨件箱盒罐桶袋斤片份套台部]|个(?![万亿月小年季]))"
_WARES = r"(?:[白啤黄]?酒|牛?奶|饮料|货|东西|产品|商品)(?![^\W_])"
_A_THING = (  # 「卖多少电池」的「电池」
    r"(?![万亿钱元块美股债人家次年个车倍]|保险|基金|理财|资产|业务|公司|部门|工厂|土地|合适|比较)(?=[^\W\d_]{1,8}(?![^\W_]))")
_MAKES = "(?:(?:生产|制造)出?|(?<![改打营建创塑构制])造出?|(?<=年)产)"
_YET = "(?:了?(?:吗|没有?|么))?"
_STILL = "(?:还在?|一直在?|仍然?在?|又)?"
# 「信用亏损」「累计亏损」说的不是这一期亏了多少。
_LOSS = r"(?<!信用|减值|累计|弥补|汇兑|兑换)(经营|营业|净)?亏损(?!合同|率)"
_SAID = tuple((re.compile(said), name) for said, name in (
    (rf"买(?:入|进)?了?{_MANY}钱?的?股票", "购买股票"),  # 伯克希尔
    (rf"卖(?:出|掉)?了?{_MANY}钱?的?股票", "出售股票"),
    (rf"(?:一共|总共|现在|目前)?(?:开了?|有)?{_MANY}[家间个](?:门店|店铺|专卖店|直营店|仓储店|店)", "门店数量"),
    # 现金够不够还债，看的是手上有多少、借了多少两样。
    (r"净(?:负债|债务)(?!率|比)|现金(?:减去?|扣除|和|与|跟|及)(?:有息)?(?:负债|债务|借款)"
     r"|(?:账上|手[里上头])?的?(?:现金|钱)(?:能不能|[多够]不[多够]|能|够|可以)*+(?:还[得清上起]?|偿还|覆盖)"
     r"(?:有息|短期|全部|所有)?(?:负债|债务?|欠债|借款)(?:吗|么)?", "净现金"),
    (rf"(?:账上|手[里上头])?还?有{_MANY}钱|钱[多够]不[多够]", "现金储备"),
    (rf"(?:还|一共|总共|现在)?欠(?:了|着|下)?(?:供应商|供货商|经销商|商家|上游)的?{_MANY}(?:钱|货款)",
     "应付账款"),
    (rf"(?:还|一共|总共|现在)?[欠借](?:了|着|下)?(?:银行|外面)?{_MANY}(?:钱|外?债)"
     r"|(?:负债|债务?|欠债|借款)(?:压力|负担)?[多重高大]不[多重高大]|债务(?:压力|负担|情况|状况|规模|水平)",
     "有息负债"),
    (rf"有{_MANY}负债(?!率)|(?<![息动同约赁融税延总净])负债(?:有|是)?{_MANY}", "总负债"),
    (rf"(?:交付|卖|售)(?:出去?|掉)?了?{_MANY}万?(?:辆(?:新?车|汽车|电动车)?|(?:新?车|汽车|电动车|新能源车)(?![险票位载厘型展]))"
     r"|(?<=车)[卖售](?:出去?|掉)?了?多少(?!\w)", "交付量"),
    (rf"(?:出货|卖|售)(?:出去?|掉)?了?{_MANY}万?(?:[台部](?:手机|(?![^\W\d_]))|手机)"
     r"|(?<=手机)[卖售](?:出去?|掉)?了?多少(?!\w)", "出货量"),
    # 「卖多少瓶酒」「卖多少双鞋」「卖多少电池」。酒厂卖的都是酒，不照「酒」找；照「奶」找，伊利只剩奶粉那一行。多少钱、
    # 多少股、多少资产的，不是销量。
    (rf"[卖售](?:出去?|掉)?了?{_MANY}[万亿]?(?:{_PACKED}(?:的?{_WARES})?|{_WARES})", "销量"),
    (rf"[卖售](?:出去?|掉)?了?多少{_A_THING}", "销量"),
    (rf"{_MAKES}了?{_MANY}[万亿]?(?:(?:辆(?:的?新?车|汽车|电动车)?|(?:新?车|汽车|电动车|新能源车)(?![险票位载厘型展]))"
     rf"|{_PACKED}(?:的?{_WARES})?|{_WARES})", "产量"),
    (rf"{_MAKES}了?多少{_A_THING}", "产量"),
    (rf"[卖销]了?{_MANY}钱|卖[得的](?:怎么样|如何|好吗|好不好)", "收入"),
    (rf"(?:分红|派息)(?:[分派]了?)?{_MANY}钱?|每股[分派]了?{_MANY}钱?", "分红"),
    (rf"回购(?:花?了)?{_MANY}(?:股票|股份|股|钱)?", "回购"),
    (rf"{_STILL}(?:[赚挣亏]不[赚挣亏]钱?|[赚挣亏](?:到|掉|损)?了?{_MANY}钱?|[赚挣亏]钱{_YET})", "利润"),
    (rf"{_STILL}(?:扭亏|盈利|亏损|[赚亏])了(?:吗|没有?|么)?|(?:还|一直|仍)在亏(?!损)|[还仍][赚亏][吗么不]", "利润"),
    # 亏损扩大就是利润下降。财报里那一行、那一句，盈利的时候和亏损的时候是同一处。
    (rf"{_LOSS}([^，。；？！\s]{{0,6}}?)(?:有所)?(?:扩大|增[加大]|加[大剧]|变大)|增亏", r"\1利润\2下降"),
    (rf"{_LOSS}([^，。；？！\s]{{0,6}}?)(?:有所)?(?:收窄|缩[小窄]|减少|降低|变[小窄])|减亏", r"\1利润\2上升"),
    (rf"{_STILL}{_LOSS}", r"\1利润"),
    (r"(?:什么时候|何时|哪一?年)?(?:开始)?扭亏(?:为盈)?的?", "利润"),
    (r"卖车", "汽车"),
    (rf"裁(?:掉|减)?了?{_MANY}(?:名|个)?(?:人|员工)", "裁员"),
    (r"(?:前[五5]|第一|最|(?<!五))大的?(?:[几一二两三五][个家])?客户(?!群)"
     rf"(?:有?是?(?:谁|哪[家些几]\w?)|占(?:比|到)?(?:{_MANY}|几成|多[大高])?)?", "前五名客户"),
    (rf"(?:有|一共|总共)*{_MANY}[个名位户]?股东|股东有?{_MANY}", "股东总数"),
    (r"理财(?:产品)?规模", "理财余额"),
    (rf"点位(?:有{_MANY}个?|数量?|规模)", "媒体数量"),
    (rf"罚(?:了|款)?(?:有)?{_MANY}钱?", "罚款"),
    (r"芯片法案(?:的?(?:补[贴助]|拨款|资金))?", "政府补助"),
    # 说下一期会怎样的那一节叫「业务展望」，港股公告里的「指引」是联交所、会计师公会的。「四季度指引」写在三季报里。
    (r"(?:(?:下一?个?|本|第?[一二三四]|全)(?:季度?|年度?|财年)|明年)?的?(?:业绩|业务|经营|收入|营收)?"
     r"(交付量?|毛利率|利润率?|资本开支)?的?(?:(?<!管治|监管|会计|操作|工作|合规|技术)指引|展望)", r"\1展望"),
    (r"(?<!共享|美团)单车(?:毛利率?|利润|盈利)", "汽车毛利率"),
    (r"手机的?(?:单价|均价|平均价格?)", "手机平均售价"),
    (r"高端机(?!型)", "高端手机"),
    (r"([45][gG])用户", r"\1客户"),  # 中国移动
    (r"抽成|抽佣|佣金率", "佣金"),
    (r"(?:海外|国外|境外)建厂", "海外工厂"),
    (r"固定资产的?投资(?:额|支出)?", "资本开支"),
    (r"(?:有息|带息|计息)(?:负债|债务)(?:率|占比)", "有息负债"),
    (r"塑料瓶", "PET"),
    (r"游戏流水", "游戏收入"),
    (rf"占(?:了|有|到)?{_MANY}的?(?=(?:市场)?份额)", ""),
    (rf"占(?:比|到)?(?:是|有)?(?:{_MANY}|几成|多[大高少])", "占比"),
    (rf"[投砸](?:入|资|进去)?了?{_MANY}钱?", "投入"),
))
# 问的是公司报的一个数：指标、收入和利润，还有几家店、卖了几辆、占几成、涨得多快。
_COUNTED = re.compile(
    "门店数|交付量|出货|销[售量]|产量|分红|派息|股息|回购|员工|雇员|库存|预收|日活|月活|用户数|会员数|付费|不良|拨备|坏账|产能|单量|订单|占比|份额"
    "|展望|同店|客单价|单价|售价|成交额|流水(?!线)|零售额|gmv|保费|浮存金|息差|存款|贷款|新业务价值|(?<![收取要交])会员费|续[费约]率|复购率"
    "|翻台率|渗透率|周转|增速|增长|多[少大高快]", re.I)


# 和一块业务一起问的：「直销占比多高」「流媒体赚钱了吗」「AI 投了多少钱」。
_SHARE = re.compile("占比|份额")
_SPENT = re.compile("投入")
_SOLD = (1.0, ("收入", "营收", "revenue", "net sales"))


def _things(groups: Groups) -> tuple[Groups, Groups, bool]:
    """问的是哪一块业务的几个词，问它哪个数的几个词，问没问占几成。"""
    kinds: dict[str, list] = {"thing": [], "number": [], "share": []}
    for group in groups:
        said = group[1][0]
        a_number = metric.named(said) or TOTALS.fullmatch(said) or _SPENT.fullmatch(said)
        kinds["share" if _SHARE.fullmatch(said) else "number" if a_number else "thing"].append(group)
    return kinds["thing"], kinds["number"], bool(kinds["share"])


def sold(groups: Groups) -> Groups:
    """问一块业务占几成的，改找它收入多少：茅台的表里，直销只写了卖了多少钱。不是问这个的是空的。"""
    things, numbers, share = _things(groups)
    return [*things, *(numbers or [_SOLD])] if things and share else []


def delivered(groups: Groups) -> Groups:
    """问销量的，改问交付量、出货量：蔚来、理想只写交付了多少，小米只写手机出货多少。问汽车的只找交付量，小米写的是「新车交付量
    达到……辆」。没写产了多少的，改问卖了多少：台积电写的是「We shipped …… wafers」。不是问这个的是空的。"""
    others = [group for group in groups if not VOLUME.fullmatch(group[1][0])]
    cars = [group for group in others if group[1][0] == "汽车"]
    asked = {group[1][0] for group in groups} - {group[1][0] for group in others}
    if not asked or not cars and not asked & {"销量", "产量"}:
        return []
    names = ("交付量", "delivered") if cars else ("交付量", "出货量", "shipment", "we shipped", "delivered")
    if "产量" in asked:
        names = ("销量", "销售量", "sold (units)", *names)
    return [*((weight, names) for weight, forms in groups if forms[0] in asked),
            *(group for group in others if group not in cars)]


def things(groups: Groups) -> Groups:
    """只留问的是哪一块业务。没问是哪一块的、没问它哪个数的，是空的。"""
    things, numbers, share = _things(groups)
    return things if numbers or share else []


_TELLING = 4.5  # 词有多少见（检索的权重）：「外卖」4.6、「骑手」5.8；「工厂」「收益」「投资」不到
# 说的是在做什么、做得怎么样，不是哪一样东西。
_DOING = re.compile("改革|转型|变革|恢复|复苏|扩张|布局|进展|进度|规划|计划|战略|策略|升级|推进|现状|近况|前景|自研")


def subject(groups: Groups) -> Groups:
    """「渠道改革」「自研芯片进展」，没有一句写全的，看它怎么讲渠道、芯片。没有 _DOING 那样的词，是空的。"""
    left = [group for group in groups if not _DOING.fullmatch(group[1][0])]
    return left if len(left) < len(groups) else []


def narrower(groups: Groups, text: str, filings: Iterable[Sequence[Mapping]]) -> Iterator[Groups]:
    """问的几个词没有一句写全的，少找一个，看它怎么讲剩下的那一样。text 是问题。

    先去掉这几份财报哪儿都没写过的（「骑手社保」的「社保」），再去掉最后一个（「外卖补贴」先找「外卖」）。剩下的要够要紧，
    不是到处都写的词。问哪个数、有多少的，少一个字就是另一个数，不找；问销量、产量的，少找的不能是它。
    """
    things, numbers, share = _things(groups)
    if numbers or share or any(HOW_MANY.fullmatch(group[1][0]) for group in groups):
        return
    asked = subject(things) or things
    bodies = [chunk["body"].casefold() for filing in filings for chunk in filing]
    wrote = [group for group in asked if any(mentions(body, group[1]) for body in bodies)]
    last = max(wrote, key=lambda group: text.casefold().find(group[1][0].casefold()), default=None)
    sold = [group for group in asked if VOLUME.fullmatch(group[1][0])]
    for fewer in (wrote, [group for group in wrote if group is not last]):
        weights = [weight for weight, _forms in fewer]
        if not all(group in fewer for group in sold):
            continue
        if 0 < len(fewer) < len(asked) and max(weights) >= _TELLING and sum(weights) * 2.2 >= sum(
                weight for weight, _forms in asked):
            yield fewer


def reported(text: str) -> str:
    """问题里的大白话换成财报里的叫法，别的字不动。"""
    for said, name in _SAID:
        text = said.sub(rf" {name} ", text)
    return text


# 「开市客为什么这么赚钱」「靠什么赚钱」问的是它的生意，不是哪一期赚了多少。
_HOW_IT_EARNS = re.compile("(?:为什么|为何|怎么|如何|[靠凭]的?是?什么)(?:[就还]|能|会|可以|[这那]么)*[赚挣]钱")


def asks_a_number(text: str) -> bool:
    """问的是公司在财报里报的一个数，或者它为什么变。"""
    text = reported(_HOW_IT_EARNS.sub("", text))
    return bool(metric.asked(text) or TOTALS.search(text) or _COUNTED.search(text))
