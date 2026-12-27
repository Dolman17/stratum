"""Runtime configuration. Secrets are read from files (``*_FILE``) so they never sit in compose files."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

SECRET_FIELDS = (
    "database_password",
    "master_key",
    "google_client_secret",
    "dropbox_client_secret",
    "microsoft_client_secret",
    "anthropic_api_key",
    "openai_api_key",
)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="STRATUM_", extra="ignore")

    environment: Literal["production", "development", "test"] = "production"
    database_url: str = "postgresql+psycopg://stratum@localhost:5432/stratum"
    database_password: SecretStr | None = None
    # For each process. The API, each worker and the scheduler have a pool of their own: see "Database connections" in docs/OPERATIONS.md.
    database_pool_size: int = Field(8, ge=1, le=100)
    database_max_overflow: int = Field(8, ge=0, le=100)
    # Shorter than a health check or a page's patience, so a busy moment ends in a clear answer and not a queue of waiting requests.
    database_pool_timeout_seconds: float = Field(5, gt=0, le=60)
    database_connect_timeout_seconds: int = Field(5, ge=2, le=60)
    # For requests only. Jobs have no such limit.
    database_statement_timeout_seconds: int = Field(60, ge=0)
    database_idle_transaction_seconds: int = Field(120, ge=0)
    database_slow_hold_seconds: float = Field(10, gt=0)
    # System health: how often each process reports, and when the use of its pool is called elevated or high.
    api_health_url: str = ""  # Where the scheduler checks the API, for example http://api:8000/api/v1/health
    monitor_interval_seconds: int = Field(15, ge=5, le=300)
    pool_elevated_percent: int = Field(60, ge=1, le=100)
    pool_high_percent: int = Field(85, ge=1, le=100)
    redis_url: str = "redis://localhost:6379/0"
    public_url: str = "https://localhost"
    cors_origins: list[str] = Field(default_factory=lambda: ["tauri://localhost", "http://tauri.localhost"])
    log_level: str = "INFO"

    data_dir: Path = Path("/var/lib/stratum")
    master_key: SecretStr | None = None
    master_key_id: str = "k1"
    # Previous keys kept for decryption after rotation: "id:base64,id:base64"
    retired_keys: SecretStr | None = None

    session_idle_minutes: int = 60
    session_absolute_hours: int = 12
    desktop_access_minutes: int = 15
    desktop_refresh_days: int = 14
    login_max_failures: int = 5
    login_lock_minutes: int = 15
    require_mfa: bool = True

    max_upload_bytes: int = 200 * 1024 * 1024
    max_recording_bytes: int = 4 * 1024 * 1024 * 1024
    recording_chunk_bytes: int = 4 * 1024 * 1024
    min_free_disk_bytes: int = 5 * 1024 * 1024 * 1024
    extraction_timeout_seconds: int = 120
    converter_url: str | None = None
    clamav_host: str | None = None
    clamav_port: int = 3310
    # required: files stay quarantined until scanned. optional: usable, but labelled as not scanned.
    malware_scan: Literal["required", "optional"] = "required"

    ollama_url: str = "http://localhost:11434"
    embedding_model: str = "bge-m3"
    embedding_dimensions: int = 1024
    ai_timeout_seconds: int = 600
    whisper_model: str = "small"
    whisper_model_dir: Path | None = None
    gpu_enabled: bool = False
    gpu_lease_seconds: int = 90
    gpu_contention_mib: int = 1500

    google_client_id: str | None = None
    google_client_secret: SecretStr | None = None
    dropbox_client_id: str | None = None
    dropbox_client_secret: SecretStr | None = None
    microsoft_client_id: str | None = None
    microsoft_client_secret: SecretStr | None = None
    microsoft_tenant: str = "organizations"
    anthropic_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None

    backup_dir: Path = Path("/var/backups/stratum")
    offhost_backup_dir: Path | None = None
    # Real client data stays disabled until the owner records governance sign-off in Settings.
    timezone: str = "Europe/London"

    @model_validator(mode="before")
    @classmethod
    def _load_secret_files(cls, values: dict) -> dict:
        import os

        for name in SECRET_FIELDS + ("retired_keys",):
            path = os.environ.get(f"STRATUM_{name.upper()}_FILE")
            if path and not values.get(name) and Path(path).is_file():
                content = Path(path).read_text().strip()
                if content:
                    values[name] = content
        return values

    def require_ready(self) -> None:
        """Refuse to start a production service that would be insecure."""
        if self.environment != "production":
            return
        if not self.public_url.startswith("https://"):
            raise RuntimeError("STRATUM_PUBLIC_URL must be an https address in production")
        if self.master_key is None or not self.master_key.get_secret_value():
            raise RuntimeError("The master key file is missing. See docs/OPERATIONS.md")
        if not self.require_mfa:
            raise RuntimeError("Two-step verification cannot be turned off in production")

    @property
    def sqlalchemy_url(self) -> str:
        from sqlalchemy.engine import make_url

        url = make_url(self.database_url)
        if self.database_password and not url.password:
            url = url.set(password=self.database_password.get_secret_value())
        return url.render_as_string(hide_password=False)

    @property
    def secure_cookies(self) -> bool:
        return self.public_url.startswith("https://")


@lru_cache
def get_settings() -> Settings:
    return Settings()
