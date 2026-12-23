"""替身模型：请 AI 读完的每一步（ask.compose）都交回一份合规矩的答复，集成测试里接在 ask.chat 上，不花钱。

认得出是哪一步，记在 calls 里：expand 扩词、read 分批挑、arrange 排、recheck 从头看、repair 改核不过的句子、
note 文章页上写在句子旁边的几句、chinese 给英文原文配中文。每一步的答复都能换：给字符串、异常，或者看了交过去的字
再回话的函数。读之前先认问的是哪家公司（filings.on_request），那一步另外记在 asked 里，默认一家也没认出来。
"""

from __future__ import annotations

import json
import re

from researchlib import ask, ask_chinese, ask_quotes, ask_style
from researchlib.filings import on_request

NAME = "synthetic-model"
_OPENING = {
    name: text.split("。")[0]
    for name, text in (("read", ask_style.SIFT), ("arrange", ask_style.ARRANGE), ("recheck", ask_style.RECHECK))
}


def numbers(text: str) -> list[int]:
    """交过去的资料里有哪几条。"""
    return [int(number) for number in re.findall(r"^\[(\d+)\] ", text, re.M)]


def block(text: str, mark: str | int) -> tuple[int, list[str]]:
    """题头里写着 mark 的那一条，也可以直接给编号。返回（第几条，编了号的几句）。"""
    for piece in re.split(r"\n+(?=\[\d+\] )", text):
        head = re.match(r"\[(\d+)\] (.*)", piece)
        if head and (int(head[1]) == mark or (isinstance(mark, str) and mark in head[2])):
            return int(head[1]), re.findall(r"^\d+｜(.*)$", piece, re.M)
    raise AssertionError(f"资料里没有「{mark}」：{text[:300]}")


def pick(text: str, mark: str | int, first: str = "", last: str = "", key: str = "") -> dict:
    """排的那一步选的一处：题头里写着 mark 的那条，从写着 first 的那句到写着 last 的那句。"""
    number, said = block(text, mark)
    begin = next(index for index, sentence in enumerate(said, 1) if first in sentence)
    end = next((index for index, sentence in enumerate(said, 1) if last and last in sentence), begin)
    return {"n": number, "from": begin, "to": end, "key": key}


def page(*groups: tuple[str, list[dict]], lead: str = "", steps: tuple[str, ...] = ()) -> str:
    """排的那一步交回来的一页：一步一条过的单子、几组（小标题，选的几处）和开头几句。"""
    laid = [{"title": title, "picks": picks} for title, picks in groups]
    return json.dumps({"steps": steps, "groups": laid, "lead": lead}, ensure_ascii=False)


class Model:
    """不另给答复时：每批都挑、头三条各取一处、从头看过不用改。lead 是开头那一句，末尾标第一条资料。"""

    def __init__(self, lead: str = "原文把这件事讲清楚了"):
        self.calls: list[tuple[str, str, str]] = []
        self.used: list[tuple[str, object]] = []  # 每次调用用的设置：模型、档位
        self.asked: list[str] = []
        self.companies = '{"companies": []}'
        self.lead = lead
        self.expand = self.recheck = self.repair = self.chinese = "{}"
        self.read = lambda text: "\n".join(f"[{number}] 讲透了" for number in numbers(text))
        self.arrange = lambda text: page(
            ("讲得最清楚的几处", [{"n": number, "from": 1, "to": 1} for number in numbers(text)[:3]]),
            lead=f"{self.lead}[{numbers(text)[0]}]。",
        )
        self.note = "写好了[1]。"

    def __call__(self, settings, messages, *, usage=None, **_options):
        system, text = messages[0]["content"], messages[-1]["content"]
        if system == on_request.PROMPT:
            self.asked.append(text)
            return self.companies, NAME
        step = {ask.EXPAND_PROMPT: "expand", ask_quotes.REPAIR: "repair"}.get(system) or next(
            (name for name, said in _OPENING.items() if system.startswith(said)), "note"
        )
        step = "chinese" if system.startswith(ask_chinese.PROMPT) else step
        self.calls.append((step, system, text))
        self.used.append((step, settings))
        if usage is not None:
            usage["calls"] = usage.get("calls", 0) + 1
        reply = getattr(self, step)
        reply = reply(text) if callable(reply) else reply
        if isinstance(reply, Exception):
            raise reply
        return reply, NAME

    def steps(self) -> list[str]:
        return [step for step, _system, _text in self.calls]

    def system(self, step: str) -> str:
        return next(system for name, system, _text in self.calls if name == step)

    def text(self, step: str) -> str:
        return next(text for name, _system, text in self.calls if name == step)


def use(monkeypatch, **options) -> Model:
    """换上替身，当作模型已经配好。"""
    model = Model(**options)
    monkeypatch.setattr(ask, "llm_configured", lambda _settings: True)
    monkeypatch.setattr(ask, "chat", model)
    monkeypatch.setattr(ask_chinese, "chat", model)
    return model
