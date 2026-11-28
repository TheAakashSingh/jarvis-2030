import ipaddress
import re

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

MIN_TOKEN_LENGTH = 32
PRINCIPAL_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:@-]{0,63}$")
RESERVED_PRINCIPALS = frozenset({"anonymous", "jarvis-core", "system"})


class Settings(BaseSettings):
    """Runtime configuration. Secrets should be injected by the environment."""

    model_config = SettingsConfigDict(env_prefix="JARVIS_", extra="ignore", env_ignore_empty=True)

    env: str = "development"
    host: str = "127.0.0.1"
    port: int = 8000
    log_level: str = "INFO"
    workspace: str = "/workspace"
    # Chat model backend: "ollama" (local, default), "gemini" or "deepseek".
    # Gemini and DeepSeek send prompts to that provider; Ollama keeps them local.
    model_provider: str = "ollama"
    # Loopback DevTools endpoint of a Chrome started with --remote-debugging-port (optional).
    chrome_devtools_url: str | None = None
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-2.5-flash"
    deepseek_api_key: str | None = None
    deepseek_model: str = "deepseek-flash"
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "qwen2.5:3b"
    voice_model_size: str = "base"

    # Authentication is mandatory: the API refuses to start without api_token.
    api_token: str | None = None
    api_principal: str = "local-api"
    # Separate, stronger credential for approvals, emergency stop and worker routes.
    admin_token: str | None = None
    admin_principal: str = "local-admin"

    # Abuse limits. All are per process; see docs/SECURITY.md for the trade-offs.
    rate_limit_requests: int = 120
    rate_limit_window_seconds: int = 60
    auth_failure_limit: int = 10
    auth_failure_window_seconds: int = 60
    max_json_body_bytes: int = 1_000_000
    max_audio_body_bytes: int = 5_000_000

    # Voice. Audio is never retained; there is deliberately no setting to turn retention on.
    voice_enabled: bool = True
    voice_max_sessions_per_principal: int = 2
    voice_max_utterance_seconds: int = 60
    voice_idle_timeout_seconds: int = 30
    voice_partial_interval_seconds: float = 2.0
    voice_max_chunk_bytes: int = 64000
    voice_wake_word_enabled: bool = False
    voice_wake_word_model: str = "hey_jarvis"
    voice_wake_word_threshold: float = 0.5
    voice_tts_engine: str = "none"  # "none" or "piper"
    voice_piper_voice_path: str | None = None
    voice_tts_max_chars: int = 1000

    # Task runtime. The embedded worker is opt-in so tests and tooling never race it.
    local_worker_enabled: bool = False
    worker_id: str = "local-worker"
    worker_poll_seconds: float = 1.0
    worker_lease_seconds: int = 30
    worker_retry_base_seconds: float = 1.0
    planner: str = "rule-based"  # "rule-based", "ollama" or "gemini"

    # Sandboxed workers (Docker). Off by default; browser tools also need allowed domains and
    # git push needs allowed remote names, so each capability is opt-in and fails closed.
    sandbox_enabled: bool = False
    sandbox_dir: str = "./data/sandbox"
    evidence_dir: str = "./data/evidence"
    code_worker_image: str = "jarvis-code-worker:local"
    browser_worker_image: str = "jarvis-browser-worker:local"
    sandbox_timeout_seconds: int = 120
    sandbox_memory_mb: int = 1024
    sandbox_cpus: float = 1.0
    sandbox_pids: int = 512
    sandbox_max_disk_mb: int = 200
    sandbox_max_copy_mb: int = 100
    browser_allowed_domains: str = ""  # comma list: example.com, *.example.org
    browser_allow_http: bool = False
    git_push_remotes: str = ""  # comma list of remote names that git.push may use
    git_author_name: str = "JARVIS 2030"
    git_author_email: str = "jarvis@localhost"

    # Desktop control (screen capture and input). Off by default; even when on, every action
    # needs an exact approval plus an active admin-created grant (see desktop.py).
    desktop_enabled: bool = False
    desktop_max_grant_seconds: int = 900
    desktop_max_actions_per_minute: int = 30

    # Remote workers (mutual TLS, signed envelopes). A separate listener, off by default.
    remote_workers_enabled: bool = False
    remote_host: str = "127.0.0.1"
    remote_port: int = 8443
    remote_tls_cert: str | None = None
    remote_tls_key: str | None = None
    remote_client_ca: str | None = None
    remote_signing_key_path: str = "./data/remote_signing.key"
    remote_db_path: str = "./data/remote_workers.db"
    remote_stale_seconds: int = 90

    database_url: str | None = None
    memory_db_path: str = "./data/jarvis.db"
    task_db_path: str = "./data/tasks.db"
    approval_db_path: str = "./data/approvals.db"
    emergency_stop_path: str = "./data/EMERGENCY_STOP"
    audit_db_path: str = "./data/audit.db"
    conversation_db_path: str = "./data/conversations.db"
    # Memory lifecycle. TTLs are seconds; 0 keeps the class until it is deleted.
    memory_session_ttl_seconds: int = 24 * 3600
    memory_standard_ttl_seconds: int = 365 * 24 * 3600
    memory_long_term_ttl_seconds: int = 0
    memory_purge_interval_seconds: int = 300  # 0 disables the background purge
    # urlsafe-base64 32-byte key; without it sensitive memories are refused.
    memory_encryption_key: str | None = None
    # Semantic retrieval is off until the evaluation harness passes at startup.
    semantic_retrieval: bool = False
    chat_max_context_chars: int = 12000
    chat_max_response_chars: int = 20000

    @model_validator(mode="after")
    def validate_security_settings(self) -> "Settings":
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
        for name, value in (
            ("JARVIS_API_TOKEN", self.api_token),
            ("JARVIS_ADMIN_TOKEN", self.admin_token),
        ):
            if value is not None and len(value) < MIN_TOKEN_LENGTH:
                raise ValueError(f"{name} must contain at least {MIN_TOKEN_LENGTH} characters")
        if self.admin_token is not None and self.admin_token == self.api_token:
            raise ValueError("JARVIS_ADMIN_TOKEN must differ from JARVIS_API_TOKEN")
        for name, principal in (
            ("JARVIS_API_PRINCIPAL", self.api_principal),
            ("JARVIS_ADMIN_PRINCIPAL", self.admin_principal),
        ):
            reserved = principal.lower() in RESERVED_PRINCIPALS
            if reserved or not PRINCIPAL_PATTERN.fullmatch(principal):
                raise ValueError(
                    f"{name} must be 1-64 characters of [A-Za-z0-9._:@-] and not a reserved name"
                )
        if self.api_principal == self.admin_principal:
            raise ValueError("JARVIS_API_PRINCIPAL and JARVIS_ADMIN_PRINCIPAL must differ")
        if self.memory_encryption_key is not None:
            from jarvis_core.memory import MemoryCipher

            MemoryCipher.from_key(self.memory_encryption_key)  # raises ValueError if invalid
        for name, ttl in (
            ("JARVIS_MEMORY_SESSION_TTL_SECONDS", self.memory_session_ttl_seconds),
            ("JARVIS_MEMORY_STANDARD_TTL_SECONDS", self.memory_standard_ttl_seconds),
            ("JARVIS_MEMORY_LONG_TERM_TTL_SECONDS", self.memory_long_term_ttl_seconds),
            ("JARVIS_MEMORY_PURGE_INTERVAL_SECONDS", self.memory_purge_interval_seconds),
        ):
            if ttl < 0:
                raise ValueError(f"{name} must not be negative")
        if self.voice_tts_engine not in {"none", "piper"}:
            raise ValueError("JARVIS_VOICE_TTS_ENGINE must be 'none' or 'piper'")
        if not 0.0 < self.voice_wake_word_threshold <= 1.0:
            raise ValueError("JARVIS_VOICE_WAKE_WORD_THRESHOLD must be in (0, 1]")
        for name, number in (
            ("JARVIS_VOICE_MAX_SESSIONS_PER_PRINCIPAL", self.voice_max_sessions_per_principal),
            ("JARVIS_VOICE_MAX_UTTERANCE_SECONDS", self.voice_max_utterance_seconds),
            ("JARVIS_VOICE_IDLE_TIMEOUT_SECONDS", self.voice_idle_timeout_seconds),
            ("JARVIS_VOICE_MAX_CHUNK_BYTES", self.voice_max_chunk_bytes),
            ("JARVIS_VOICE_TTS_MAX_CHARS", self.voice_tts_max_chars),
        ):
            if number < 1:
                raise ValueError(f"{name} must be positive")
        for name, amount in (
            ("JARVIS_SANDBOX_TIMEOUT_SECONDS", self.sandbox_timeout_seconds),
            ("JARVIS_SANDBOX_MEMORY_MB", self.sandbox_memory_mb),
            ("JARVIS_SANDBOX_PIDS", self.sandbox_pids),
            ("JARVIS_SANDBOX_MAX_DISK_MB", self.sandbox_max_disk_mb),
            ("JARVIS_SANDBOX_MAX_COPY_MB", self.sandbox_max_copy_mb),
        ):
            if amount < 1:
                raise ValueError(f"{name} must be positive")
        if self.remote_workers_enabled and not (
            self.remote_tls_cert and self.remote_tls_key and self.remote_client_ca
        ):
            raise ValueError(
                "JARVIS_REMOTE_TLS_CERT, JARVIS_REMOTE_TLS_KEY and JARVIS_REMOTE_CLIENT_CA "
                "are required when remote workers are enabled"
            )
        if not 1 <= self.remote_port <= 65535 or self.remote_stale_seconds < 5:
            raise ValueError("JARVIS_REMOTE_PORT or JARVIS_REMOTE_STALE_SECONDS is out of range")
        if self.model_provider not in {"ollama", "gemini", "deepseek"}:
            raise ValueError("JARVIS_MODEL_PROVIDER must be 'ollama', 'gemini' or 'deepseek'")
        if self.model_provider == "gemini" and not self.gemini_api_key:
            raise ValueError("JARVIS_GEMINI_API_KEY is required when JARVIS_MODEL_PROVIDER=gemini")
        if self.model_provider == "deepseek" and not self.deepseek_api_key:
            raise ValueError(
                "JARVIS_DEEPSEEK_API_KEY is required when JARVIS_MODEL_PROVIDER=deepseek")
        if self.desktop_max_grant_seconds < 1 or self.desktop_max_actions_per_minute < 1:
            raise ValueError("JARVIS_DESKTOP_* limits must be positive")
        if self.sandbox_cpus <= 0:
            raise ValueError("JARVIS_SANDBOX_CPUS must be positive")
        if self.planner not in {"rule-based", "ollama", "gemini"}:
            raise ValueError("JARVIS_PLANNER must be 'rule-based', 'ollama' or 'gemini'")
        if self.planner == "gemini" and not self.gemini_api_key:
            raise ValueError("JARVIS_GEMINI_API_KEY is required when JARVIS_PLANNER=gemini")
        if not PRINCIPAL_PATTERN.fullmatch(self.worker_id):
            raise ValueError("JARVIS_WORKER_ID must be 1-64 characters of [A-Za-z0-9._:@-]")
        if not 5 <= self.worker_lease_seconds <= 300:
            raise ValueError("JARVIS_WORKER_LEASE_SECONDS must be between 5 and 300")
        for name, number in (
            ("JARVIS_RATE_LIMIT_REQUESTS", self.rate_limit_requests),
            ("JARVIS_RATE_LIMIT_WINDOW_SECONDS", self.rate_limit_window_seconds),
            ("JARVIS_AUTH_FAILURE_LIMIT", self.auth_failure_limit),
            ("JARVIS_AUTH_FAILURE_WINDOW_SECONDS", self.auth_failure_window_seconds),
            ("JARVIS_MAX_JSON_BODY_BYTES", self.max_json_body_bytes),
            ("JARVIS_MAX_AUDIO_BODY_BYTES", self.max_audio_body_bytes),
            ("JARVIS_CHAT_MAX_CONTEXT_CHARS", self.chat_max_context_chars),
            ("JARVIS_CHAT_MAX_RESPONSE_CHARS", self.chat_max_response_chars),
        ):
            if number < 1:
                raise ValueError(f"{name} must be positive")
        return self


settings = Settings()
