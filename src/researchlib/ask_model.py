"""问库每次提问可以选模型和思考强度。

全站的提供方和强度由 ``RESEARCH_LLM_PROVIDER`` 和 ``researchlib.grok`` / ``researchlib.deepseek`` 定，
译制、识图、摘要、观点、论点照旧走那一组。问库（侧栏问库、文章页问这篇、JSON 接口）在输入框里多一个菜单：
选了哪家、哪一档，就用 ``apply`` 换出一份 ``Settings`` 往下传（``llm_provider``、``llm_base_url``、
``llm_effort``），扩词、分批读资料、写回答三处都用它。选择记在 ``llm_answers.stats.llm``，
「重新整合」沿用这一份，不会悄悄换回默认。

只有带站长口令的请求能选（web/owner.py）；别的请求不管选了什么都按 ``anonymous_choice``：全站那一家、最低档、快答。

不选就是默认：全站那一家，强度用 ``DEFAULT_EFFORT``。没有凭证的那一家不列出来；
请求里点名了没凭证的那家，照常报「没有可用的 X 凭证」，不自动换另一家。

菜单里还有一项「读多少」（``depth``，11-27）：默认 ``full``，后台取最多 240 段、分批读完再写；
``fast``（快答）只取最相关的、一次请求读得完的那些（``retrieval.BUDGETS["fast"]``），不分批。
慢在分批读（#32 六批里最慢的一批想了 23 分钟），快答省的是这一步，思考强度不跟着降：两样各选各的。
没选过就是 ``full``，记下来的值里只有快答才带 ``depth``，以前的回答都是全读。
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from researchlib.config import Settings
from researchlib.deepseek import DEEPSEEK_EFFORTS, deepseek_model
from researchlib.grok import GROK_EFFORTS, GROK_MODEL_ID
from researchlib.llm_provider import PROVIDER_DEEPSEEK, PROVIDER_GROK, provider_base_url, provider_label

EFFORTS = {PROVIDER_GROK: GROK_EFFORTS, PROVIDER_DEEPSEEK: DEEPSEEK_EFFORTS}
# 问库默认用各家的最高档（Zhilin 11-09 定问库保持最深思考，不为提速降强度；11-10 换 Grok 后在卡片上再确认 xhigh）。
# 别的调用方不受影响：Grok 全站仍是 high，见 researchlib.grok。
DEFAULT_EFFORT = {PROVIDER_GROK: "xhigh", PROVIDER_DEEPSEEK: "max"}
EFFORT_LABELS = {"low": "低", "medium": "中", "high": "高", "xhigh": "最高", "max": "最高"}
PROVIDER_ORDER = (PROVIDER_GROK, PROVIDER_DEEPSEEK)
# 读多少资料。full：后台取最多 240 段，一次读不完就分批读、再汇总；fast：只取一次读得完的最相关的那些。
DEPTH_FULL = "full"
DEPTH_FAST = "fast"
DEPTHS = (DEPTH_FULL, DEPTH_FAST)
DEPTH_LABELS = {DEPTH_FULL: "全读", DEPTH_FAST: "快答"}
DEPTH_NOTES = {DEPTH_FULL: "最多 240 段，分批读", DEPTH_FAST: "最相关的约 40 段"}


@dataclass(frozen=True)
class AskModel:
    provider: str
    effort: str
    depth: str = DEPTH_FULL

    @property
    def effort_label(self) -> str:
        return EFFORT_LABELS.get(self.effort, self.effort)

    @property
    def fast(self) -> bool:
        return self.depth == DEPTH_FAST

    @property
    def label(self) -> str:
        """菜单上显示的那几个字，比如「Grok · 最高」；快答再带上「 · 快答」。"""
        text = f"{provider_label(self.provider)} · {self.effort_label}"
        return f"{text} · {DEPTH_LABELS[DEPTH_FAST]}" if self.fast else text

    def as_json(self) -> dict:
        """记进 stats.llm 的值。全读不写 depth：以前的回答都是全读，新旧记录读法一样。"""
        data = {"provider": self.provider, "effort": self.effort}
        if self.fast:
            data["depth"] = DEPTH_FAST
        return data

    def as_display(self) -> dict:
        """接口里带出去的：记下的值，加上给人看的叫法。"""
        return {**self.as_json(), "label": self.label, "effort_label": self.effort_label}


def default_choice(settings: Settings) -> AskModel:
    provider = settings.llm_provider if settings.llm_provider in EFFORTS else PROVIDER_GROK
    return AskModel(provider, DEFAULT_EFFORT[provider])


def anonymous_choice(settings: Settings) -> AskModel:
    """没带站长口令的提问一律用的那一档：全站那一家、最低的思考档、快答。请求里选了什么都不认（审核：匿名能自选最贵的）。"""
    provider = default_choice(settings).provider
    return AskModel(provider, EFFORTS[provider][0], DEPTH_FAST)


def parse_choice(
    settings: Settings, model: object = None, effort: object = None, depth: object = None
) -> AskModel:
    """请求里的 model / effort / depth。都空就是默认；只给一部分时其余取默认。不认识的值抛 ValueError。"""
    model_text = str(model or "").strip().lower()
    effort_text = str(effort or "").strip().lower()
    depth_text = str(depth or "").strip().lower() or DEPTH_FULL
    base = default_choice(settings)
    provider = model_text or base.provider
    if provider not in EFFORTS:
        raise ValueError(f"model 只能是 {' 或 '.join(PROVIDER_ORDER)}")
    allowed = EFFORTS[provider]
    chosen = effort_text or DEFAULT_EFFORT[provider]
    if chosen not in allowed:
        raise ValueError(f"{provider_label(provider)} 的 effort 只能是 {'、'.join(allowed)}")
    if depth_text not in DEPTHS:
        raise ValueError(f"depth 只能是 {' 或 '.join(DEPTHS)}")
    return AskModel(provider, chosen, depth_text)


def recorded_choice(settings: Settings, stats: object) -> AskModel | None:
    """``llm_answers.stats.llm`` 里记的选择。以前的回答没记（或记的值现在不认了）回 None，页面上就不写档位。"""
    saved = stats.get("llm") if isinstance(stats, dict) else None
    if not isinstance(saved, dict) or not saved.get("provider"):
        return None
    try:
        return parse_choice(settings, saved.get("provider"), saved.get("effort"), saved.get("depth"))
    except ValueError:
        return None


def stored_choice(settings: Settings, stats: object) -> AskModel:
    """重新整合用：记了就沿用，没记就按默认。"""
    return recorded_choice(settings, stats) or default_choice(settings)


def form_choice(settings: Settings, model: object, effort: object, depth: object = None) -> AskModel:
    """没脚本时表单提交的选择：档位和模型对不上（换了模型、档位还是上一家的）就用这家的默认档，模型也不认就全按默认。

    读多少单独认：不认识的值按全读。
    """
    depth_text = str(depth or "").strip().lower()
    kept = depth_text if depth_text in DEPTHS else DEPTH_FULL
    for candidate in ((model, effort), (model, None)):
        try:
            return parse_choice(settings, *candidate, kept)
        except ValueError:
            continue
    return replace(default_choice(settings), depth=kept)


def apply(settings: Settings, choice: AskModel) -> Settings:
    """换成选的那家、那一档。llm.chat、llm_configured、missing_credential_text、active_model_id 都跟着它走。"""
    return replace(
        settings,
        llm_provider=choice.provider,
        llm_base_url=provider_base_url(choice.provider),
        llm_effort=choice.effort,
    )


def model_id(provider: str) -> str:
    if provider == PROVIDER_GROK:
        return GROK_MODEL_ID
    try:
        return deepseek_model()
    except RuntimeError:
        return "deepseek-flash"


def anonymous_menu(settings: Settings) -> dict:
    """没带站长口令时的菜单：只有固定的那一档（anonymous_choice），locked 为真，页面上写明为什么不能选。"""
    choice = anonymous_choice(settings)
    provider = {
        "id": choice.provider,
        "label": provider_label(choice.provider),
        "model": model_id(choice.provider),
        "default_effort": choice.effort,
        "efforts": [{"id": choice.effort, "label": EFFORT_LABELS[choice.effort]}],
    }
    depths = [{"id": DEPTH_FAST, "label": DEPTH_LABELS[DEPTH_FAST], "note": DEPTH_NOTES[DEPTH_FAST]}]
    return {
        "default": choice.as_json(),
        "default_label": choice.label,
        "providers": [provider],
        "depths": depths,
        "locked": True,
    }


def menu(settings: Settings) -> dict:
    """输入框里那个菜单要的东西：有凭证的几家、各家的档位、默认选哪个。"""
    from researchlib.llm import llm_configured

    default = default_choice(settings)
    providers = []
    for provider in PROVIDER_ORDER:
        candidate = apply(settings, AskModel(provider, DEFAULT_EFFORT[provider]))
        if provider != default.provider and not llm_configured(candidate):
            continue
        providers.append(
            {
                "id": provider,
                "label": provider_label(provider),
                "model": model_id(provider),
                "default_effort": DEFAULT_EFFORT[provider],
                "efforts": [{"id": item, "label": EFFORT_LABELS[item]} for item in EFFORTS[provider]],
            }
        )
    depths = [{"id": item, "label": DEPTH_LABELS[item], "note": DEPTH_NOTES[item]} for item in DEPTHS]
    return {"default": default.as_json(), "default_label": default.label, "providers": providers, "depths": depths}
