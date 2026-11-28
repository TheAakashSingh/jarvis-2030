from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration. Secrets should be injected by the environment."""

    model_config = SettingsConfigDict(env_prefix="JARVIS_", extra="ignore")

    env: str = "development"
    log_level: str = "INFO"
    workspace: str = "/workspace"


settings = Settings()
