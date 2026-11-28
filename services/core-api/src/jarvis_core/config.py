import ipaddress

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration. Secrets should be injected by the environment."""

    model_config = SettingsConfigDict(env_prefix="JARVIS_", extra="ignore", env_ignore_empty=True)

    env: str = "development"
    host: str = "127.0.0.1"
    port: int = 8000
    log_level: str = "INFO"
    workspace: str = "/workspace"
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "qwen2.5:3b"
    voice_model_size: str = "base"
    api_token: str | None = None
    database_url: str | None = None
    memory_db_path: str = "./data/jarvis.db"
    task_db_path: str = "./data/tasks.db"
    approval_db_path: str = "./data/approvals.db"
    emergency_stop_path: str = "./data/EMERGENCY_STOP"
    audit_db_path: str = "./data/audit.db"

    @model_validator(mode="after")
    def require_auth_for_non_loopback_binding(self) -> "Settings":
        host = self.host.strip("[]").lower()
        is_loopback = host == "localhost"
        try:
            is_loopback = is_loopback or ipaddress.ip_address(host).is_loopback
        except ValueError:
            pass
        if not is_loopback and not self.api_token:
            raise ValueError(
                "JARVIS_API_TOKEN is required when JARVIS_HOST is not loopback"
            )
        if self.api_token is not None and len(self.api_token) < 32:
            raise ValueError("JARVIS_API_TOKEN must contain at least 32 characters")
        return self


settings = Settings()
