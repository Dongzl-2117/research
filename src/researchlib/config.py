"""环境与路径。默认域名是 investment.zldong.com。"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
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
    llm_timeout: float = float(LONG_LLM_TIMEOUT_S)
    # 同一个进程里同时在跑的 LLM 请求上限（问库分批、摘要、观点、论点、识图、译制加起来）。
    llm_concurrency: int = 8
    # 持仓和观察名单。仓库是公开的，名单放在仓库外的私有路径（PORTFOLIO_FILE），没有这个文件就当没有持仓。
    # 公开的页面、JSON、MCP 都不带它，只有带站长口令的请求才在公司接口里多一个 portfolio 字段。
    portfolio_path: Path | None = None
    # 首页断更提示。只看最近几天确实在做定时抓取的来源，抓取停着、只手动导归档时不会假警报。
    # 不想要时设 RESEARCH_STALE_BANNER=0。
    stale_banner_enabled: bool = True
    # 语义检索用的向量服务：OpenAI 兼容的 /embeddings（Mac mini 上默认是本机 Ollama 的 bge-m3）。
    # 不配 EMBEDDING_BASE_URL 就不做语义检索，检索照旧只走关键词。
    embedding_base_url: str = ""
    embedding_model: str = "bge-m3"
    embedding_api_key: str = ""
    embedding_timeout: float = 20.0

    # 网站实验需额外的服务端所有者认证；仅设开关不能绕过认证。默认不挂路由。
    experiments_enabled: bool = False
    experiments_snapshot: Path | None = None
    experiments_db: Path | None = None
    experiments_site_model: bool = False
    experiments_daily_pairs: int = 5

    # 站长口令（RESEARCH_OWNER_TOKEN）：改状态的接口（拆重复组、问库标注、重新整合）只认它，问库按次选模型也要它。
    # 少于 owner.MIN_TOKEN_CHARS 个字符按没配置算，那些接口一律 403。不进 repr，免得日志里带出来。
    owner_token: str = field(default="", repr=False)
    # 问库按 IP 限次时信不信 Cloudflare 填的 CF-Connecting-IP。只有应用端口只对本机开放、
    # 外面只能经 Cloudflare Tunnel 进来时才能设 1（docker-compose.yml 默认 1），见 docs/deploy.md「站长口令」。
    trust_cf_ip: bool = False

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
            stale_banner_enabled=environ.get("RESEARCH_STALE_BANNER", "1").strip() != "0",
            embedding_base_url=environ.get("EMBEDDING_BASE_URL", "").strip().rstrip("/"),
            embedding_model=environ.get("EMBEDDING_MODEL", "").strip() or "bge-m3",
            embedding_api_key=environ.get("EMBEDDING_API_KEY", "").strip(),
            embedding_timeout=float(environ.get("EMBEDDING_TIMEOUT_S", "20") or "20"),
            experiments_enabled=environ.get("RESEARCH_EXPERIMENTS_ENABLED", "0") == "1",
            experiments_snapshot=Path(environ["RESEARCH_EXPERIMENTS_SNAPSHOT"])
            if environ.get("RESEARCH_EXPERIMENTS_SNAPSHOT") else None,
            experiments_db=Path(environ["RESEARCH_EXPERIMENTS_DB"])
            if environ.get("RESEARCH_EXPERIMENTS_DB") else None,
            experiments_site_model=environ.get("RESEARCH_EXPERIMENTS_SITE_MODEL", "0") == "1",
            experiments_daily_pairs=int(environ.get("RESEARCH_EXPERIMENTS_DAILY_PAIRS", "5")),
            owner_token=environ.get("RESEARCH_OWNER_TOKEN", "").strip(),
            trust_cf_ip=environ.get("RESEARCH_TRUST_CF_IP", "0").strip() == "1",
        )

    @property
    def public_host(self) -> str:
        return self.public_base_url.removeprefix("https://").removeprefix("http://")
