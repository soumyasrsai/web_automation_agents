"""Framework configuration loaded from environment variables and YAML."""
from __future__ import annotations
import os
from pathlib import Path
from typing import Optional
from dataclasses import dataclass, field


_BASE = Path(__file__).resolve().parents[3]   # repo root


@dataclass
class LLMConfig:
    provider: str = "anthropic"
    model: str = "claude-sonnet-4-6"
    fallback_model: str = "claude-haiku-4-5-20251001"
    max_tokens: int = 4096
    temperature: float = 0.0
    vision_max_tokens: int = 1024
    retry_attempts: int = 3
    retry_delay_s: float = 2.0
    timeout_s: float = 60.0


@dataclass
class RedisConfig:
    host: str = "localhost"
    port: int = 6379
    db: int = 0
    password: Optional[str] = None

    @property
    def url(self) -> str:
        if self.password:
            return f"redis://:{self.password}@{self.host}:{self.port}/{self.db}"
        return f"redis://{self.host}:{self.port}/{self.db}"


@dataclass
class DatabaseConfig:
    url: str = "postgresql+asyncpg://agentui:agentui@localhost:5432/agentui"
    pool_size: int = 10
    max_overflow: int = 20


@dataclass
class OmniParserConfig:
    api_url: str = "http://localhost:8000"
    enabled: bool = True
    confidence_threshold: float = 0.7
    cache_ttl_s: int = 30


@dataclass
class SecurityConfig:
    vault_type: str = "keyring"    # keyring | hashicorp | azure | env
    vault_url: str = ""
    vault_token: str = ""
    pii_redaction: bool = True
    screenshot_retention_days: int = 30


@dataclass
class WorkerConfig:
    count: int = int(os.getenv("WORKER_COUNT", "4"))
    max_web_workers: int = 10
    max_desktop_workers: int = 2
    max_sap_workers: int = 5
    max_email_workers: int = 20
    max_excel_workers: int = 10
    task_timeout_s: int = 3600
    heal_max_stages: int = 7
    heal_retry_delay_s: float = 2.0


@dataclass
class NotificationConfig:
    slack_webhook: str = ""
    slack_channel: str = "#agentui-alerts"
    teams_webhook: str = ""
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    alert_email_to: str = ""


@dataclass
class FrameworkConfig:
    llm: LLMConfig = field(default_factory=LLMConfig)
    redis: RedisConfig = field(default_factory=RedisConfig)
    database: DatabaseConfig = field(default_factory=DatabaseConfig)
    omniparser: OmniParserConfig = field(default_factory=OmniParserConfig)
    security: SecurityConfig = field(default_factory=SecurityConfig)
    worker: WorkerConfig = field(default_factory=WorkerConfig)
    notification: NotificationConfig = field(default_factory=NotificationConfig)

    # Paths
    screenshots_dir: Path = _BASE / "screenshots"
    kg_dir: Path = _BASE / "knowledge_graphs"
    task_templates_dir: Path = _BASE / "config" / "task_templates"
    logs_dir: Path = _BASE / "logs"

    environment: str = "development"   # development | staging | production
    debug: bool = False
    log_level: str = "INFO"


def load_config() -> FrameworkConfig:
    """Load config from environment variables, overriding dataclass defaults."""
    cfg = FrameworkConfig()

    # LLM
    if v := os.getenv("ANTHROPIC_API_KEY"):
        os.environ.setdefault("ANTHROPIC_API_KEY", v)
    if v := os.getenv("LLM_MODEL"):
        cfg.llm.model = v
    if v := os.getenv("LLM_MAX_TOKENS"):
        cfg.llm.max_tokens = int(v)

    # Redis
    if v := os.getenv("REDIS_HOST"):
        cfg.redis.host = v
    if v := os.getenv("REDIS_PORT"):
        cfg.redis.port = int(v)
    if v := os.getenv("REDIS_PASSWORD"):
        cfg.redis.password = v

    # Database
    if v := os.getenv("DATABASE_URL"):
        cfg.database.url = v

    # OmniParser
    if v := os.getenv("OMNIPARSER_URL"):
        cfg.omniparser.api_url = v

    # Security / Vault
    if v := os.getenv("VAULT_TYPE"):
        cfg.security.vault_type = v
    if v := os.getenv("VAULT_URL"):
        cfg.security.vault_url = v
    if v := os.getenv("VAULT_TOKEN"):
        cfg.security.vault_token = v

    # Notifications
    if v := os.getenv("SLACK_WEBHOOK"):
        cfg.notification.slack_webhook = v
    if v := os.getenv("TEAMS_WEBHOOK"):
        cfg.notification.teams_webhook = v
    if v := os.getenv("ALERT_EMAIL_TO"):
        cfg.notification.alert_email_to = v

    # Workers
    if v := os.getenv("MAX_WEB_WORKERS"):
        cfg.worker.max_web_workers = int(v)

    # Framework
    if v := os.getenv("ENVIRONMENT"):
        cfg.environment = v
    if v := os.getenv("DEBUG"):
        cfg.debug = v.lower() in ("1", "true", "yes")
    if v := os.getenv("LOG_LEVEL"):
        cfg.log_level = v.upper()

    # Ensure directories exist
    for d in (cfg.screenshots_dir, cfg.kg_dir, cfg.logs_dir):
        d.mkdir(parents=True, exist_ok=True)

    return cfg


# Module-level singleton — import and use directly
_config: Optional[FrameworkConfig] = None


def get_config() -> FrameworkConfig:
    global _config
    if _config is None:
        _config = load_config()
    return _config
