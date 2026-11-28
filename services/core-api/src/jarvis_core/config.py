from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration. Secrets should be injected by the environment."""

    model_config = SettingsConfigDict(env_prefix="JARVIS_", extra="ignore")

    env: str = "development"
    host: str = "127.0.0.1"
    port: int = 8000
    log_level: str = "INFO"
    workspace: str = "/workspace"
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "qwen2.5:3b"
    voice_model_size: str = "base"
    database_url: str | None = None
    memory_db_path: str = "./data/jarvis.db"
    task_db_path: str = "./data/tasks.db"
    approval_db_path: str = "./data/approvals.db"
    emergency_stop_path: str = "./data/EMERGENCY_STOP"
    audit_db_path: str = "./data/audit.db"


settings = Settings()
