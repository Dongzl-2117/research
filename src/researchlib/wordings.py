"""一样东西库里有几种叫法，读者只会打其中一种：打「安卓」，写「Android」的也要找到。

各位作者各写各的，两种都写的段落很少：8,345 段中文里写「安卓」的 55 段、写「Android」的 45 段，都写的 4 段；
「市盈率」183 段、「PE」118 段，都写的 25 段；「定价权」85 段、「提价权」76 段，都写的 9 段。只按读者打的那种找，
另一半当成没写到，排在后面或者找不到。

只收说的就是同一样东西的，收进来之前都在库里抽着读过。意思相近、不是一回事的不收：「电动车」和「新能源车」，「仓位」和
「持仓」，「抽成」和「佣金」，「PS」是市销率也是附言，「Call」多半是电话会。动词不收：「买」换成「买入」去找，顺口写到的
挤到了前面（query_words.SOLD）。
"""

from __future__ import annotations

import re

from researchlib import coded

SAME: tuple[tuple[str, ...], ...] = (
    ("安卓", "Android"),
    ("人工智能", "AI"),
    ("大模型", "大语言模型", "LLM"),
    ("智能体", "Agent"),
    ("自动驾驶", "智能驾驶", "无人驾驶", "智驾"),
    ("无人出租车", "机器人出租车", "Robotaxi"),
    ("电动车", "电动汽车"),
    ("个人电脑", "PC"),
    ("虚拟现实", "VR"),
    ("增强现实", "AR"),
    ("云计算", "云服务"),
    ("应用商店", "App Store"),
    ("聚合器", "聚合者"),
    ("市盈率", "PE", "P/E"),
    ("市净率", "PB", "P/B"),
    ("净资产收益率", "ROE"),
    ("资本回报率", "ROIC"),
    ("每股收益", "每股盈利", "每股利润", "EPS"),
    ("自由现金流", "净现金流", "FCF"),
    ("净利率", "净利润率"),
    ("资本开支", "资本支出", "Capex"),
    ("分红", "股息", "派息"),
    ("看跌期权", "Put"),
    ("市场份额", "市占率", "市场占有率"),
    ("定价权", "提价权", "提价能力"),
    ("规模效应", "规模经济"),
    ("转换成本", "切换成本"),
    ("颠覆式创新", "颠覆性创新", "破坏性创新"),
    ("供给侧", "供给端"),
    ("需求侧", "需求端"),
    ("日活", "日活跃用户", "日活跃用户数", "DAU"),
    ("月活", "月活跃用户", "月活跃用户数", "MAU"),
    ("使用时长", "用户时长"),
    ("粘性", "黏性"),
    ("获客成本", "CAC"),
    ("生命周期价值", "LTV"),
    ("直播带货", "直播电商"),
    ("骑手", "外卖员", "外卖小哥"),
    ("双十一", "双11"),
    ("双十二", "双12"),
    ("一季度", "Q1", "1季度"),
    ("二季度", "Q2", "2季度"),
    ("三季度", "Q3", "3季度"),
    ("四季度", "Q4", "4季度"),
)
# 外号：第一个是外号，后面是别人平常的写法。打外号的，照平常的写法也找；反过来不换，「App Store 抽成」拆成两个词找，
# 写着「App Store 从中抽成」的也算。
NICKNAMES: tuple[tuple[str, ...], ...] = (
    ("苹果税", "苹果抽成", "苹果的抽成", "App Store 抽成", "App Store 的抽成", "App Store 佣金", "应用商店抽成",
     "应用商店佣金", "30%抽成", "30%的抽成", "30%的佣金", "抽成30%", "抽取30%"),
)


def _ways(names: tuple[str, ...]) -> list[str]:
    """「双11」「双 11」空不空格都算。"""
    return [way for name in names for way in coded.ways(name)]


_NAMES = {name.lower(): ways for ways in map(_ways, SAME) for name in ways}
_NAMES |= {names[0].lower(): _ways(names) for names in NICKNAMES}
# 后面跟着这些字的是别的词：「智能体验」「节日活动」「云服务器」。
_CUT = {"智能体": "验系育", "日活": "动跃", "月活": "动跃", "云服务": "器"}


def _pattern(name: str) -> str:
    """英文的按词找，「OpenAI」里的 AI、「PEG」里的 PE 不算；「分红率」「股息率」是另一回事。"""
    if name.isascii():
        return rf"(?<![A-Za-z0-9]){re.escape(name)}(?![A-Za-z0-9])"
    return rf"{name}(?![率{_CUT.get(name, '')}])"


_NAMED = re.compile("|".join(_pattern(name) for name in sorted(_NAMES, key=len, reverse=True)), re.IGNORECASE)


def named(text: str) -> list[tuple[int, int, list[str]]]:
    """text 里写到的有几种叫法的东西：从哪到哪，几种叫法，读者写的那种在最前。"""
    found = []
    for match in _NAMED.finditer(text):
        names = _NAMES[match[0].lower()]
        said = next(name for name in names if name.lower() == match[0].lower())
        # 写着「日活跃用户」就写着「日活」：长的不另列，免得一处数成两处。
        rest = [name for name in names if name != said and not any(o != name and o in name for o in names)]
        found.append((match.start(), match.end(), [said, *rest]))
    return found
