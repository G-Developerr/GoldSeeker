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
    # "Remember me on this computer": a longer session the owner chooses at login.
    remember_me_days: int = 30
    session_cookie_name: str = "gs_session"
    cookie_secure: bool = True

    login_max_failures: int = 5
    login_lockout_minutes: int = 15

    display_timezone: str = "Europe/Athens"
    research_interval_hours: int = 3

    cors_origins: str = "http://localhost:3000"

    # --- Research engine (Phase 2) ---
    # Free CoinGecko Demo key (optional; works without, with stricter limits).
    coingecko_api_key: str = Field(default="", repr=False)
    research_universe_pages: int = 1  # x250 assets by market cap
    research_max_deep_analysis: int = 40
    research_max_candidates: int = 10
    # In-process scheduler that starts a cycle every `research_interval_hours`.
    research_scheduler_enabled: bool = True
    # After each cycle: refresh news and the fundamentals of the candidates (free sources).
    research_enrich_after_cycle: bool = True

    # Encrypted backups (Phase 7). Empty = "backups" next to the SQLite file, else ./backups.
    # The owner can pick another folder in the app (Security page).
    backup_dir: str = ""

    # Built static dashboard to serve from this process (desktop app). Empty = API only.
    frontend_dir: str = ""

    # Desktop app only: its data folder and port. When set, the server answers only to programs on
    # this computer and, if the owner turns it on, to their own devices (services/remote.py).
    desktop_data_dir: str = ""
    desktop_port: int = 0

    # Where the owner's requests go as issues, only when they press send (services/improvements.py).
    improvements_repo: str = "G-Developerr/GoldSeeker"
    # Where the finished installers are (services/updates.py). Nothing else is ever read from there.
    updates_repo: str = "G-Developerr/GoldSeeker-Updates"

    # The owner's private repository with the locked copy for the phone (services/phone_link.py), and the
    # public page with the program for it. The page holds no data.
    phone_data_repo: str = "G-Developerr/GoldSeeker-Data"
    phone_page: str = "https://g-developerr.github.io/GoldSeeker-iPhone/"

    # --- Local AI (free). Empty model = AI narratives disabled. ---
    ollama_url: str = "http://localhost:11434"
    ollama_model: str = ""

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
