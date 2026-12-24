"""问题里用简称点作者：「Thompson 怎么看」「晚点怎么看」和写全名是一回事。"""

from __future__ import annotations

from pathlib import Path

import pytest

from researchlib.retrieval import _in_full
from researchlib.sources import enabled_sources, load_sources

SOURCES = enabled_sources(load_sources(Path(__file__).resolve().parents[2] / "config" / "sources.yaml"))


@pytest.mark.parametrize(("asked", "full"), [
    ("Thompson 怎么看 Meta", "Ben Thompson 怎么看 Meta"),
    ("thompson怎么看苹果", "Ben Thompson怎么看苹果"),
    ("ben thompson 聚合理论", "Ben Thompson 聚合理论"),
    ("本·汤普森的聚合理论", "Ben Thompson的聚合理论"),
    ("Stratechery 苹果", "Ben Thompson 苹果"),
    ("晚点怎么看小米", "晚点LatePost怎么看小米"),
    ("晚点对小米的看法", "晚点LatePost对小米的看法"),
    ("小米 晚点", "小米 晚点LatePost"),
    ("晚点 LatePost 写过什么", "晚点LatePost 写过什么"),
])
def test_a_short_name_is_written_out(asked, full):
    assert _in_full(asked, SOURCES) == full


@pytest.mark.parametrize("asked", [
    "Ben Thompson 怎么看 Meta", "晚点LatePost 小米", "方伟怎么看茅台",
    # 「晚点」也是平常的词。
    "飞机晚点怎么赔", "晚点再买行不行", "航班晚点",
    # 引号里的照原样找，排除的照原样排除，别的词里带着这几个字母的不算。
    '"Thompson" 聚合理论', "「晚点」 小米", "聚合理论 -Thompson", "Thompsons 怎么看",
])
def test_everything_else_stays_as_typed(asked):
    assert _in_full(asked, SOURCES) == asked
