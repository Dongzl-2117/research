"""环境与路径。默认域名是 investment.zldong.com。"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from researchlib.grok import LONG_LLM_TIMEOUT_S, grok_concurrency, long_timeout_s
from researchlib.llm_provider import (
    GROK_DEFAULT_BASE_URL,
    llm_base_url,
    llm_provider,
)

LOCAL_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})
DEFAULT_PUBLIC_BASE_URL = "https://investment.zldong.com"
DEFAULT_BIND_PORT = 8088


def load_dotenv(path: Path) -> None:
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip("'\""))


def assert_bind_allowed(host: str, allow_nonlocal: bool) -> None:
    if host in LOCAL_HOSTS:
        return
    if allow_nonlocal:
        return
    raise SystemExit(
        f"拒绝监听 {host}。本服务只应绑在本机回环地址。"
        "容器里如需 0.0.0.0，请同时设置 ALLOW_NONLOCAL_BIND=1，"
        "并由 docker 只把端口发布到 127.0.0.1。"
    )


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _existing_or_repo(rel: str) -> Path:
    cwd_path = Path.cwd() / rel
    if cwd_path.exists():
        return cwd_path
    return _repo_root() / rel


@dataclass(frozen=True)
class Settings:
    database_url: str
    data_dir: Path
    public_base_url: str
    bind_host: str
    bind_port: int
    allow_nonlocal_bind: bool
    sources_path: Path
    display_timezone: str
    page_size: int = 20
    days_per_page: int = 14
    # 问库、摘要、观点、论点、译制、识图都走 OpenAI 兼容的 chat/completions。
    # RESEARCH_LLM_PROVIDER=grok|deepseek，默认 grok。见 researchlib/llm_provider.py。
    # Grok 强度在 researchlib.grok，DeepSeek 强度在 researchlib.deepseek。不读 API key 的字段不进 Settings。
    llm_provider: str = "grok"
    llm_base_url: str = GROK_DEFAULT_BASE_URL
    # 思考强度。空着就是这一家的全站默认（researchlib.grok / researchlib.deepseek）；
    # 只有问库按次选档时由 researchlib.ask_model 换成一份带档位的 Settings 往下传。
    llm_effort: str = ""
    # DeepSeek 换一个模型。空着就是 DEEPSEEK_MODEL；只有问库试写时用（ask_forms.TRIAL_MODELS）。
    llm_model: str = ""
    llm_timeout: float = float(LONG_LLM_TIMEOUT_S)
    # 同一个进程里同时在跑的 LLM 请求上限（问库分批、摘要、观点、论点、识图、译制加起来）。
    llm_concurrency: int = 8
    # 持仓和观察名单。没有这个文件就当没有持仓。
    portfolio_path: Path | None = None
    # 收哪些公司的财报（research-crawl-filings）。
    filings_path: Path | None = None
    # 查美股财报时报给美国证监会的联系邮箱，空着就不查美股。只写在 .env，别用登录本站的那个。
    sec_contact_email: str = ""
    # 首页断更提示。只看最近几天确实在做定时抓取的来源，抓取停着、只手动导归档时不会假警报。
    # 不想要时设 RESEARCH_STALE_BANNER=0。
    stale_banner_enabled: bool = True
    # 语义检索用的向量服务：OpenAI 兼容的 /embeddings（Mac mini 上默认是本机 Ollama 的 bge-m3）。
    # 不配 EMBEDDING_BASE_URL 就不做语义检索，检索照旧只走关键词。
    embedding_base_url: str = ""
    embedding_model: str = "bge-m3"
    embedding_api_key: str = ""
    embedding_timeout: float = 20.0
    # 站长邮箱：设了就整站要先输这个邮箱才能看（researchlib/web/site_gate.py），空着谁都能看。只写在 .env。
    site_owner_email: str = ""

    # 网站实验需额外的服务端所有者认证；仅设开关不能绕过认证。默认不挂路由。
    experiments_enabled: bool = False
    experiments_snapshot: Path | None = None
    experiments_db: Path | None = None
    experiments_site_model: bool = False
    experiments_daily_pairs: int = 5

    @staticmethod
    def from_env(environ: dict[str, str] | None = None) -> Settings:
        if environ is None:
            load_dotenv(Path.cwd() / ".env")
            environ = dict(os.environ)
        data_dir = Path(environ.get("DATA_DIR", "data"))
        if not data_dir.is_absolute():
            data_dir = Path.cwd() / data_dir
        sources = environ.get("SOURCES_FILE")
        provider = llm_provider(environ)
        return Settings(
            database_url=environ.get(
                "DATABASE_URL",
                "postgresql://research:research@127.0.0.1:5432/research",
            ),
            data_dir=data_dir,
            public_base_url=environ.get("PUBLIC_BASE_URL", DEFAULT_PUBLIC_BASE_URL).rstrip("/"),
            bind_host=environ.get("BIND_HOST", "127.0.0.1"),
            bind_port=int(environ.get("BIND_PORT", str(DEFAULT_BIND_PORT))),
            allow_nonlocal_bind=environ.get("ALLOW_NONLOCAL_BIND", "0") == "1",
            sources_path=Path(sources) if sources else _existing_or_repo("config/sources.yaml"),
            display_timezone=environ.get("DISPLAY_TIMEZONE", "Asia/Shanghai"),
            page_size=int(environ.get("PAGE_SIZE", "20")),
            days_per_page=max(1, int(environ.get("DAYS_PER_PAGE", "14"))),
            llm_provider=provider,
            llm_base_url=llm_base_url(environ),
            llm_timeout=long_timeout_s(environ),
            llm_concurrency=grok_concurrency(environ),
            portfolio_path=(
                Path(environ["PORTFOLIO_FILE"])
                if environ.get("PORTFOLIO_FILE")
                else _existing_or_repo("config/portfolio.yaml")
            ),
            filings_path=(
                Path(environ["FILINGS_FILE"])
                if environ.get("FILINGS_FILE")
                else _existing_or_repo("config/filings.yaml")
            ),
            sec_contact_email=environ.get("SEC_CONTACT_EMAIL", "").strip(),
            stale_banner_enabled=environ.get("RESEARCH_STALE_BANNER", "1").strip() != "0",
            embedding_base_url=environ.get("EMBEDDING_BASE_URL", "").strip().rstrip("/"),
            embedding_model=environ.get("EMBEDDING_MODEL", "").strip() or "bge-m3",
            embedding_api_key=environ.get("EMBEDDING_API_KEY", "").strip(),
            embedding_timeout=float(environ.get("EMBEDDING_TIMEOUT_S", "20") or "20"),
            site_owner_email=environ.get("SITE_OWNER_EMAIL", "").strip().lower(),
            experiments_enabled=environ.get("RESEARCH_EXPERIMENTS_ENABLED", "0") == "1",
            experiments_snapshot=Path(environ["RESEARCH_EXPERIMENTS_SNAPSHOT"])
            if environ.get("RESEARCH_EXPERIMENTS_SNAPSHOT") else None,
            experiments_db=Path(environ["RESEARCH_EXPERIMENTS_DB"])
            if environ.get("RESEARCH_EXPERIMENTS_DB") else None,
            experiments_site_model=environ.get("RESEARCH_EXPERIMENTS_SITE_MODEL", "0") == "1",
            experiments_daily_pairs=int(environ.get("RESEARCH_EXPERIMENTS_DAILY_PAIRS", "5")),

        )

    @property
    def public_host(self) -> str:
        return self.public_base_url.removeprefix("https://").removeprefix("http://")
