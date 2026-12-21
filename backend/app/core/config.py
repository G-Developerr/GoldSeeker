"""Application settings, read from environment variables (see .env.example).

Secrets are never hard-coded. In production the app refuses to start without an
encryption key and a session secret.
"""

from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="GOLDSEEKER_", env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    env: Literal["development", "test", "production"] = "development"
    database_url: str = "sqlite:///./goldseeker.db"

    # Base64 (urlsafe) encoded 32-byte keys. Comma separated: first key encrypts,
    # all keys decrypt (supports key rotation). Generate with scripts/generate_secrets.py
    encryption_keys: str = Field(default="", repr=False)

    session_ttl_hours: int = 12
    session_cookie_name: str = "gs_session"
    cookie_secure: bool = True

    login_max_failures: int = 5
    login_lockout_minutes: int = 15

    display_timezone: str = "Europe/Athens"
    research_interval_hours: int = 3

    cors_origins: str = "http://localhost:3000"

    @field_validator("research_interval_hours")
    @classmethod
    def _interval_positive(cls, v: int) -> int:
        if v < 1:
            raise ValueError("research_interval_hours must be >= 1")
        return v

    @property
    def is_production(self) -> bool:
        return self.env == "production"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
