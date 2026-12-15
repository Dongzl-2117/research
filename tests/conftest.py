from __future__ import annotations

import os
from pathlib import Path

import psycopg
import pytest

ROOT = Path(__file__).resolve().parents[1]

# 测试用的站长口令，只在测试里用，长度够 owner.MIN_TOKEN_CHARS。
OWNER_TOKEN = "test-owner-token-0123456789abcdef0123456789"


def _database_name(url: str) -> str:
    return url.rsplit("/", 1)[-1].split("?", 1)[0]


@pytest.fixture(autouse=True)
def _never_deepseek_peak(monkeypatch):
    """research-translate 按队列、按清单译时看真钟点避开 DeepSeek 高峰价时段。测试一律当作不在高峰，
    不然白天跑 CI 会一直等；要测高峰的用例自己再换掉 cli.deepseek_peak_until。"""
    from researchlib.translate import cli

    monkeypatch.setattr(cli, "deepseek_peak_until", lambda now: None)


@pytest.fixture(scope="session")
def database_url() -> str:
    url = os.environ.get(
        "DATABASE_URL",
        "postgresql://research:research@127.0.0.1:5432/research_test",
    )
    # CI 设 REQUIRE_TEST_DB=1：连不上库就算失败。以前一律跳过，库那一步出点偏差（改了口令、库名），
    # 几百条集成测试全跳过，Tests 照样是绿的，合并的改动自动上线。
    give_up = pytest.fail if os.environ.get("REQUIRE_TEST_DB") == "1" else pytest.skip
    name = _database_name(url)
    if name != "research_test" and os.environ.get("ALLOW_TEST_DB") != "1":
        give_up(f"拒绝在数据库 {name} 上跑测试")
    try:
        conn = psycopg.connect(url, connect_timeout=3)
        conn.close()
    except Exception as exc:
        give_up(f"Postgres 不可用：{exc}")
    return url


@pytest.fixture
def settings(database_url, tmp_path):
    from researchlib.config import Settings

    return Settings.from_env(
        {
            "DATABASE_URL": database_url,
            "DATA_DIR": str(tmp_path / "data"),
            "PUBLIC_BASE_URL": "https://investment.zldong.com",
            "SOURCES_FILE": str(ROOT / "config" / "sources.yaml"),
            "BIND_HOST": "127.0.0.1",
            "BIND_PORT": "8088",
            "DISPLAY_TIMEZONE": "Asia/Shanghai",
            "RESEARCH_OWNER_TOKEN": OWNER_TOKEN,
        }
    )


@pytest.fixture
def owner_headers() -> dict[str, str]:
    """站长身份的请求头。改状态的路由（拆重复组、反馈、重新整合）没有它一律 403。"""
    return {"X-Research-Owner": OWNER_TOKEN}


@pytest.fixture
def conn(settings):
    from researchlib.db import prepare

    connection = prepare(settings)
    # 不挂在 articles 上的几张表也清掉：文章 id 会从 1 重新编号，上一轮留下的失败记录、论点、
    # 下载和识别结果会串到这一轮。
    connection.execute(
        "TRUNCATE articles, llm_answers, llm_failures, company_theses, image_fetches, image_texts"
        " RESTART IDENTITY CASCADE"
    )
    connection.commit()
    # 检索的词频和块数缓存十分钟，是进程级的；每个测试换了一批文章，上一个测试的统计不能沿用。
    from researchlib.retrieval import reset_stats_cache

    reset_stats_cache()
    yield connection
    connection.close()
