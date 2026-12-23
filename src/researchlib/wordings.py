"""一样东西库里有几种叫法，读者只会打其中一种：打「安卓」，写「Android」的也要找到。

各位作者各写各的，两种都写的段落很少：一万段里写「安卓」的 55 段、写「Android」的 45 段，都写的 4 段；「市盈率」183 段、
「PE」110 段；「定价权」85 段、「提价权」76 段。只按读者打的那种找，另一半当成没写到，排在后面或者找不到。

只收说的就是同一样东西的，收进来之前都在库里抽着读过。意思相近、不是一回事的不收：「电动车」和「新能源车」，「仓位」和
「持仓」，「抽成」和「佣金」，「PS」是市销率也是附言，「Call」多半是电话会。动词不收：「买」换成「买入」去找，顺口写到的
挤到了前面（query_words.SOLD）。
"""

from __future__ import annotations

import re
from typing import NamedTuple

SAME: tuple[tuple[str, ...], ...] = (
    ("安卓", "Android"),
    ("人工智能", "AI"),
    ("大模型", "大语言模型", "LLM"),
    ("智能体", "Agent"),
    ("自动驾驶", "智能|驾驶", "无人|驾驶", "智驾"),
    ("无人|出租车", "机器人|出租车", "Robotaxi"),
    ("电动车", "电动汽车"),
    ("个人电脑", "PC"),
    ("虚拟现实", "VR"),
    ("增强|现实", "AR"),
    ("云计算", "云服务"),
    ("应用|商店", "App Store"),
    ("聚合器", "聚合者"),
    ("市盈率", "PE", "P/E"),
    ("市净率", "PB", "P/B"),
    ("净资产|收益率", "ROE"),
    ("资本|回报率", "ROIC"),
    ("投资|回报率", "ROI"),
    ("每股收益", "每股盈利", "EPS"),
    ("自由|现金流", "FCF"),
    ("净利率", "净利润率"),
    ("资本|开支", "资本|支出", "Capex"),
    ("分红", "股息", "派息"),
    ("看跌|期权", "Put"),
    ("市场|份额", "市占率", "市场占有率"),
    ("定价权", "提价权", "提价|能力"),
    ("规模|效应", "规模|经济"),
    ("转换|成本", "切换|成本"),
    ("颠覆式创新", "颠覆性|创新", "破坏性|创新"),
    ("供给侧", "供给端"),
    ("需求侧", "需求端"),
    ("日活", "日活跃用户", "日活跃用户数", "DAU"),
    ("月活", "月活跃用户", "月活跃用户数", "MAU"),
    ("使用|时长", "用户|时长"),
    ("粘性", "黏性"),
    ("获客|成本", "CAC"),
    ("生命周期|价值", "LTV"),
    ("直播|带货", "直播|电商"),
    ("骑手", "外卖员", "外卖小哥"),
    ("库存|周转", "存货|周转"),
)
_NAMES = {name.replace("|", "").lower(): (name, same) for same in SAME for name in same}
# 后面跟着这些字的是别的词：「智能体验」「节日活动」「云服务器」。
_CUT = {"智能体": "验系育", "日活": "动跃", "月活": "动跃", "云服务": "器"}


def _pattern(name: str) -> str:
    """英文的按词找，「OpenAI」里的 AI、「PEG」里的 PE 不算；「分红率」「股息率」是另一回事。"""
    if name.isascii():
        return rf"(?<![A-Za-z0-9]){re.escape(name)}(?![A-Za-z0-9])"
    return rf"{name}(?![率{_CUT.get(name, '')}])"


_NAMED = re.compile("|".join(_pattern(name) for name in sorted(_NAMES, key=len, reverse=True)), re.IGNORECASE)


class Said(NamedTuple):
    """问题里写到的一样东西：从哪到哪；读者写的那种叫法，拆成哪几个词找（多半就是它自己）；别的叫法。"""

    start: int
    end: int
    parts: list[str]
    others: list[str]


def named(text: str) -> list[Said]:
    found = []
    for match in _NAMED.finditer(text):
        typed, same = _NAMES[match[0].lower()]
        names = [name.replace("|", "") for name in same]
        # 写着「日活跃用户」就写着「日活」：长的不另列，免得一处数成两处。
        others = [name for name, marked in zip(names, same, strict=True)
                  if marked != typed and not any(other != name and other in name for other in names)]
        found.append(Said(match.start(), match.end(), typed.split("|"), others))
    return found
