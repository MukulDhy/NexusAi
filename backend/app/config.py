"""Application settings, loaded from environment variables (prefix NEXUS_) or a .env file.

Startup fails fast with a clear message when a required value is missing or invalid,
instead of failing later inside a request.
"""

from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = BACKEND_DIR.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="NEXUS_",
        env_file=(str(REPO_DIR / ".env"), str(BACKEND_DIR / ".env")),
        extra="ignore",
    )

    env: str = Field(default="development", pattern="^(development|test|production)$")
    database_url: str = "postgresql+psycopg://nexus:nexus_dev_password@localhost:55432/nexus"

    # Development only: run a private local PostgreSQL if database_url is unreachable at startup.
    auto_local_db: bool = True
    local_db_port: int = 55433

    # 32+ char secret used to derive the key that encrypts data-source credentials at rest
    # and to sign nothing else. MUST be overridden in production.
    secret_key: str = "dev-only-insecure-secret-key-change-me-0123456789"
    public_app_url: str = "http://localhost:5173"
    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]

    session_ttl_hours: int = 24 * 14
    session_cookie_name: str = "nexus_session"
    cookie_secure: bool = False

    storage_dir: Path = BACKEND_DIR / "storage"
    max_upload_mb: int = 25

    # --- Demo customer database (synthetic e-commerce data) ---
    demo_database_host: str = "localhost"
    demo_database_port: int = 55432
    demo_database_name: str = "nexus_demo"
    demo_admin_user: str = "nexus"
    demo_admin_password: str = "nexus_dev_password"
    demo_readonly_user: str = "nexus_readonly"
    demo_readonly_password: str = "readonly_dev_password"

    # --- Mail: "console" stores mail in the outbox table and logs it; "smtp" sends it ---
    mailer: str = Field(default="console", pattern="^(console|smtp)$")
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = "NexusAI <no-reply@nexusai.local>"

    # --- AI providers (pluggable; none is enabled unless configured) ---
    # Each entry is enabled when its key (or base URL for local servers) is present.
    anthropic_api_key: str = ""
    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    # Any OpenAI-compatible server (Ollama, vLLM, LM Studio, Groq, Together, ...)
    compat_base_url: str = ""
    compat_api_key: str = ""
    compat_models: list[str] = []
    # Default model per task "<provider>:<model>", e.g. "anthropic:claude-haiku-5-5".
    # Workspaces can override these in AI settings.
    model_fast: str = ""
    model_smart: str = ""
    # Embeddings: "hash" (offline, lexical feature-hashing), "openai:<model>", "compat:<model>"
    embedding_model: str = "hash"
    llm_timeout_s: float = 60.0
    # Users add their own provider keys in Settings → AI keys. Ollama needs a server address; when this is on,
    # a user can point it at any http(s) address the API server can reach. Turn off on shared deployments
    # where the API server can reach internal services that users must not probe.
    ai_allow_custom_base_urls: bool = True

    # --- Web research (optional) ---
    search_provider: str = Field(default="", pattern="^(|tavily|brave|searxng)$")
    tavily_api_key: str = ""
    brave_api_key: str = ""
    searxng_url: str = ""

    # --- Query guard rails ---
    sql_statement_timeout_ms: int = 15000
    sql_max_rows: int = 5000
    sql_repair_attempts: int = 2

    # --- Rate limiting (per user, per minute) ---
    rate_limit_per_minute: int = 120
    # Unauthenticated auth endpoints (login/register/forgot-password), per client IP per minute
    auth_rate_limit_per_minute: int = 20
    run_worker_in_process: bool = True

    # --- Observability ---
    # Prometheus endpoint GET /metrics. Off by default (404). When on, send `Authorization: Bearer <metrics_token>`
    # (if a token is set) or sign in as a platform administrator.
    metrics_enabled: bool = False
    metrics_token: str = ""
    # Recent server log lines kept in memory for the platform-admin Logs tab.
    log_buffer_size: int = Field(default=2000, ge=100, le=50000)

    @field_validator("secret_key")
    @classmethod
    def _secret_len(cls, v: str) -> str:
        if len(v) < 32:
            raise ValueError("NEXUS_SECRET_KEY must be at least 32 characters")
        return v

    @property
    def is_production(self) -> bool:
        return self.env == "production"

    def check_production_safety(self) -> None:
        if self.is_production:
            if self.secret_key.startswith("dev-only"):
                raise RuntimeError("Refusing to start: set NEXUS_SECRET_KEY for production.")
            if not self.cookie_secure:
                raise RuntimeError("Refusing to start: NEXUS_COOKIE_SECURE must be true in production.")


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    s.check_production_safety()
    return s
