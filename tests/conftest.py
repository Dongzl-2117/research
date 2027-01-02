from __future__ import annotations

import os
from pathlib import Path

import psycopg
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
PRODUCTION_SOURCES = ROOT / "config" / "sources.yaml"
# 正式配置停用了林文丰飞书。集成测试仍要测飞书导入、目录和阅读，所以夹具只在测试用来源表里打开这一项。
TEST_FEISHU_SOURCE = "linwenfeng-feishu"


def write_test_sources(dest: Path) -> Path:
    """从正式 sources.yaml 复制一份，只把飞书来源打开，给集成测试用。"""
    raw = yaml.safe_load(PRODUCTION_SOURCES.read_text(encoding="utf-8"))
    found = False
    for item in raw["sources"]:
        if item.get("id") == TEST_FEISHU_SOURCE:
            item["enabled"] = True
            found = True
    if not found:
        raise RuntimeError(f"{PRODUCTION_SOURCES} 里没有 {TEST_FEISHU_SOURCE}")
    dest.write_text(yaml.safe_dump(raw, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return dest


def _database_name(url: str) -> str:
    return url.rsplit("/", 1)[-1].split("?", 1)[0]


@pytest.fixture(autouse=True)
def _never_deepseek_peak(monkeypatch):
    """research-translate 按队列、按清单译时看真钟点避开 DeepSeek 高峰价时段。测试一律当作不在高峰，
    不然白天跑 CI 会一直等；要测高峰的用例自己再换掉 cli.deepseek_peak_until。"""
    from researchlib.translate import cli

    monkeypatch.setattr(cli, "deepseek_peak_until", lambda now: None)


@pytest.fixture(autouse=True)
def _never_fetch_filings(monkeypatch):
    """请 AI 读之前，问到的公司没有财报就去官方网站取。测试一律连不上外面；要测取的用例自己换掉 on_request.http_get。"""
    from researchlib.filings import on_request
    from researchlib.filings.crawl import DownloadError

    def offline(_url, _form=None, **_options):
        raise DownloadError("测试不连外网")

    monkeypatch.setattr(on_request, "http_get", offline)
    monkeypatch.setattr(on_request, "_FAILED", {})


@pytest.fixture(autouse=True)
def _never_reread():
    """搜索最后一步是小模型读过再排（researchlib.rerank）。测试一律不装它，量的是前面几步排出来的先后；要测重排的
    用例自己用 rerank.use_scorer 换一个。"""
    from researchlib import rerank

    rerank.use_scorer(None)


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
            "SOURCES_FILE": str(write_test_sources(tmp_path / "sources.yaml")),
            "BIND_HOST": "127.0.0.1",
            "BIND_PORT": "8088",
            "DISPLAY_TIMEZONE": "Asia/Shanghai",
        }
    )


@pytest.fixture
def conn(settings):
    from researchlib.db import prepare

    connection = prepare(settings)
    # 不挂在 articles 上的几张表也清掉：文章 id 会从 1 重新编号，上一轮留下的失败记录、论点、
    # 下载和识别结果会串到这一轮。
    connection.execute(
        "TRUNCATE articles, llm_answers, llm_failures, company_theses, company_theses_past, company_reports,"
        " company_page_news, company_pages,"
        " filing_chinese, filing_words, thesis_words, subject_words, image_fetches, image_texts, link_targets,"
        " linked_videos, filing_passages, filing_terms"
        " RESTART IDENTITY CASCADE"
    )
    connection.commit()
    # 检索的词频和块数缓存十分钟，是进程级的；每个测试换了一批文章，上一个测试的统计不能沿用。
    from researchlib.retrieval import reset_stats_cache

    reset_stats_cache()
    yield connection
    connection.close()
